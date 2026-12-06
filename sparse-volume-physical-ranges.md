# 稀疏卷的逻辑→物理区段映射分析（RunlistStream）

分析对象：`dissect/util/stream.py` 中的 `RunlistStream`（第 371–461 行）及其基类
`AlignedStream`（第 14–214 行）。该组合是"离线卷"场景的核心：文件系统（NTFS、ext4 等）
把文件数据描述为 runlist（区段列表），`RunlistStream` 负责把逻辑字节偏移映射到底层
卷镜像的物理偏移，稀疏洞（sparse run）则完全不触盘、由实现合成填充值。

## 1. 数据结构与映射算法

### 1.1 runlist 与簇大小

- `runlist: list[tuple[int, int]]`，元素为 `(block_offset, block_count)`，单位是**块/簇**
  （`block_size` 字节，对应卷簇大小）。`block_offset is None` 表示稀疏洞
  （`stream.py:376-377`）。
- `size` 是流的逻辑大小，**可以小于 runlist 覆盖的总块数 × block_size**，用于容纳
  最后一个不足整簇的边界（slack space，见 docstring `stream.py:383`）。

### 1.2 逻辑→物理映射

`runlist` setter（`stream.py:407-419`）预计算每个 run 的逻辑起始块号前缀和
`_runlist_offsets`（跳过 0，仅供 `bisect_right` 定位）。读取时（`_read`，
`stream.py:421-461`）：

```
逻辑块号   block_offset_logical = offset // block_size
run 索引   run_idx = bisect_right(_runlist_offsets, block_offset_logical)   # :426
run 内位移 run_pos = offset - run_block_pos * block_size                    # :440
物理偏移   physical = run_block_offset * block_size + run_pos               # :454
单次读取量 read_count = min(size - offset, run_remaining, length)           # :448
```

即：**逻辑字节落在哪个物理区段，完全由 runlist 的顺序前缀和与簇大小决定**；
`_runlist_offsets` 只是逻辑块号的累计边界，物理位置只来自 run 自己的
`block_offset`。

### 1.3 三类区段的来源

| 区段类型 | 判定 | 字节来源 | 是否触盘 |
|---|---|---|---|
| 实际数据区 | `run_block_offset` 为整数 | `self._fh.seek(物理偏移); self._fh.read()`（`:454-455`） | 是 |
| 稀疏洞 | `run_block_offset is None` | **Python 合成** `b"\x00" * read_count`（`:451-452`） | **否** |
| 末尾不足整簇 | `size` 截断 | `read_count = min(size - offset, ...)`（`:448`）截掉簇尾 slack | 截掉部分不读 |

**填充值来源**：稀疏洞的零字节不是从卷镜像读出的，而是 `stream.py:452` 现场构造的
`b"\x00" * read_count`。因此证据报告中稀疏洞对应的"内容"不是采集到的磁盘数据，
其哈希只是等长零串的哈希；把它当作"已采集内容"即为错误归属。

### 1.4 末尾不足整簇的边界

- `size` 小于 runlist 总覆盖时，最后一个簇只暴露 `size % block_size` 字节，簇内剩余
  slack 被 `min(size - offset, ...)` 截断，不会从流中读出（但物理上仍占用该簇）。
- 反向情况：`size` **大于** runlist 总覆盖时，`_read` 在 `run_idx >= runlist_len`
  （`:431-433`）或 `run_remaining < 0`（`:445-446`）处 `break`，返回**短读**，
  不补零。调用方若按 `size` 预期长度解释结果，会把缺失尾部误当成内容。

### 1.5 AlignedStream 对齐层的影响

`align` 默认等于 `block_size`（`:390`）。非对齐读先经 `_fill_buf` 按对齐块整块填充
缓冲（`:99-107`），再从缓冲切片。对稀疏洞而言，缓冲里同样是合成零；对跨界读
（洞→数据边界），`_read` 的 while 循环逐 run 拼接（`:430-459`），边界两侧来源不同
但对外表现为连续字节流——**逐字节归属信息在拼接后丢失**，报告侧必须按 runlist
重新切分才能正确标注来源。

### 1.6 嵌套解包（归属风险点）

构造函数中 `if isinstance(fh, RunlistStream): self._fh = fh._fh`（`:392-395`）会把
内层流**解包**为原始卷句柄，外层 runlist 的块偏移直接作用于底层卷。这要求外层
runlist 已经是卷绝对簇号（NTFS 等场景的正确用法）；若调用方本意是"相对内层逻辑
空间再映射一层"，内层 runlist 会被静默绕过，物理归属整体错位，且无任何报错。

## 2. 核对结果（可复现）

以下核对在本仓库工作区用 `python3` 直接运行（块大小取 4 字节便于观察；底层"磁盘"
每个物理块 N 填充字节 `[N]*4`，因此返回的每个字节都直接暴露其物理来源块号）。

runlist = `[(2, 2), (None, 3), (9, 2), (None, 1)]`，`size=30`，`block_size=4`
（逻辑 8 块 = 32 字节，size 截掉最后 2 字节 slack）。

### 核对 1：全量读的逻辑→物理归属

```
逻辑块0 (字节 0-3)  : 02020202   ← 物理块2
逻辑块1 (字节 4-7)  : 03030303   ← 物理块3
逻辑块2 (字节 8-11) : 00000000   ← 稀疏洞（合成零）
逻辑块3 (字节12-15) : 00000000   ← 稀疏洞
逻辑块4 (字节16-19) : 00000000   ← 稀疏洞
逻辑块5 (字节20-23) : 09090909   ← 物理块9（注意物理不连续：块3之后跳到块9）
逻辑块6 (字节24-27) : 0a0a0a0a   ← 物理块10
逻辑块7 (字节28-29) : 0000       ← 稀疏洞，仅 2 字节（size=30 截断）
总长度 30，符合 size；runlist 覆盖的 32 字节中末尾 2 字节 slack 不暴露。
```

### 核对 2：稀疏洞不触盘（物理出处证据）

用记录 seek 的包装句柄重放核对 1：底层句柄收到的物理偏移只有 `[8, 36]`
（即物理块 2 和块 9 的起始字节）。洞的"假想物理位置"（若按逻辑顺序推算会落在
字节 16–27）**从未被 seek/read**。→ 任何把洞映射到具体物理区段的报告都是错的。

### 核对 3：填充值来源判定（投毒实验）

把底层缓冲整体替换为 `0xAA` 后重读：

- 数据区字节 `02020202 03030303` → `aaaaaaaa aaaaaaaa`（证明来自磁盘）；
- 洞字节（逻辑 8–19）前后均为 `00…00`，**不受磁盘内容影响**（证明来自
  `stream.py:452` 的合成零）。

→ 判定某段是否为采集内容的可靠方法：改动底层镜像对应位置，输出不变即为合成填充。

### 核对 4：末尾不足整簇

- 稀疏尾簇：`size=30` 时逻辑块 7 只返回 2 字节，EOF 后 `read(1)` 返回 `b""`。
- 数据尾簇：runlist `[(5, 3)]`（12 字节）、`size=10` → 返回
  `05050505 06060606 0707`，物理块 7 的后 2 字节（slack）被 `stream.py:448`
  的 `min(size - offset, ...)` 截留，不进入流。

### 核对 5：size 大于 runlist 覆盖 → 短读不补零

runlist `[(1, 2)]`（8 字节）、`size=20`：请求 20 字节，实得 8 字节
`01010101 02020202`，**尾部不补零**。下游若按声明 size 解释，会把不存在的
12 字节误记为内容（或把短读误记为采集失败之外的别的东西）。

### 核对 6：跨洞→数据边界的非对齐读

`seek(6); read(16)` → `0303 0000000000000000000000 0909`：前 2 字节来自物理块 3，
中间 12 字节为合成零，最后 2 字节来自物理块 9。单次 read 内混合三种归属，
拼接后边界不可见——报告必须按 runlist 边界（逻辑块 1/2、4/5）切分标注。

### 核对 7：嵌套 RunlistStream 解包

内层 `RunlistStream(disk, [(3,2)], 8, 4)`，外层 `RunlistStream(inner, [(0,2)], 8, 4)`：

- `outer._fh is inner._fh` 为 `True`（被解包为原始 disk）；
- 外层读出 `00000000 01010101`（物理块 0/1），**内层 runlist `(3,2)` 被绕过**。

→ 嵌套时若外层 runlist 不是卷绝对簇号，物理归属静默错位。核对方法：断言
`outer._fh is inner._fh` 并抽查首块内容是否落在外层 runlist 声明的物理块上。

## 3. 防错误归属的核对清单

1. **哈希归属**：对报告中的每个逻辑区段，先按 runlist 判定类型；稀疏洞的哈希
   必然等于等长零串哈希（如 SHA-256 的 `xf`-known 零值），不得标注为"采集自
   物理偏移 X"。
2. **触盘审计**：用 seek 记录包装（核对 2）重放采集，稀疏洞对应的任何物理偏移
   都不应出现；出现了说明 runlist 类型标注错误。
3. **投毒对照**：修改镜像中疑似洞对应的物理位置，输出不变 → 合成填充；输出变化
   → 真实数据区（核对 3）。
4. **边界核算**：`ceil(size / block_size)` 与 `sum(block_count)` 比较：
   - `size` 小 → 末簇 slack 被截留（核对 4），报告中物理占用簇数仍应按 runlist 计；
   - `size` 大 → 存在短读风险（核对 5），实际产出字节数 `< size` 即为信号。
5. **嵌套检查**：存在 `RunlistStream(RunlistStream(...))` 结构时，确认外层 runlist
   为卷绝对簇号（核对 7）。
