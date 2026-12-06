# 压缩证据流的“先看后段、再回前段”实现分析

分析对象：`dissect/util/stream.py` 中的 `ZlibStream`（继承自 `AlignedStream`，stream.py:582-671）。
它是本仓库中唯一的压缩流封装，底层依赖 Python 标准库 `zlib.decompressobj`。
本文所有结论均可用文末的复算脚本独立重放验证（Python 3.12，纯标准库 + 本仓库代码）。

---

## 1. 使用场景与结论速览

调查员需要在一个 zlib 压缩流上随机取证：先 `readoffset(3000, 500)` 看后段，
再 `seek(0)` 回前段，同时保证“逻辑偏移 = 解压后明文中的字节位置”始终一致。

`ZlibStream` 给出的答案是**两层状态 + 惰性全量重放**：

- 对使用者暴露的是解压后的**逻辑字节空间**，`seek/tell/read` 的单位全部是明文偏移，与普通文件一致；
- zlib 解压是有状态、不可反向的，因此**不存在“压缩位置 ↔ 明文位置”的双向索引**，回退只能把解压上下文整体重置、从压缩流第 0 字节重新顺序解到目标位置；
- 重置不是在 `seek()` 时发生，而是**惰性地推迟到下一次 `_read()`**；
- 一个对齐块（`align`，默认 `io.DEFAULT_BUFFER_SIZE`，可由环境变量 `DISSECT_STREAM_BUFFER_SIZE` 覆盖）内的回退不触发重放，由 `AlignedStream` 的单块缓存 `_buf` 直接服务——这就是“有限窗口回读”。

实测代价（25 KB 明文、512 字节对齐，详见第 7 节脚本输出）：

| 操作 | 额外压缩字节读取 | 是否重置解压器 |
|---|---|---|
| 同一块内回退（如 3000→2900） | 0 | 否 |
| 跨块回退（如任意位置→0） | 重新读取整个压缩流 | 是 |
| 向前跳到未解压区域（如 0→15000） | 顺序解完全部中间字节 | 否（但同样要付出解码成本） |

---

## 2. 两层状态模型

### 2.1 `AlignedStream` 层（公开语义层，stream.py:38-47）

| 字段 | 含义 |
|---|---|
| `_pos` | 当前逻辑（明文）读位置，`tell()` 直接返回它 |
| `_pos_align` | `_pos` 向下按 `align` 取整后的块起点 |
| `_buf` | 至多一个对齐块的解压后明文凭据（`_read(_pos_align, align)` 的结果） |
| `size` | 声明的明文长度，可为 `None`（长度未知） |
| `_lock` | `threading.Lock`，串行化所有 `seek/read` |

`_set_pos()`（stream.py:85-93）是缓存有效性的唯一裁决点：当新位置的对齐块起点
`pos - pos % align` 与当前 `_pos_align` 不同时，立即 `self._buf = None`。
因此 **`_buf` 只在单个 `align` 窗口内有效**，这正是“有限窗口”的边界。

### 2.2 `ZlibStream` 层（解压引擎层，stream.py:593-600）

| 字段 | 含义 |
|---|---|
| `_zlib` | `zlib.decompressobj(**_zlib_args)`，有状态的解压上下文 |
| `_zlib_offset` | 解压器**已经产出**的明文累计字节数（解压锚点） |
| `_zlib_prepend` | 上一轮 `decompress(buf, max_len)` 因输出限额未消耗的压缩输入（`unconsumed_tail`） |
| `_zlib_prepend_offset` | 在 prepend 缓冲中的读游标；`None` 表示当前没有待消费的 prepend |
| `_fh` | 底层压缩字节文件对象 |
| `_zlib_args` | 透传给 `decompressobj` 的参数（如 `wbits=31` 解 gzip、`wbits=-15` 解 raw deflate） |

### 2.3 三层位置的相互约束

任意时刻成立的不变量：

1. `_pos_align <= _pos < _pos_align + align`（最后一块可短于 `align`）；
2. 除“刚 `seek` 完尚未读”的瞬间外，`_zlib_offset >= _pos_align`：解压锚点必须覆盖当前块起点；
3. `_zlib_offset` 永远是**单调不减**的，唯一能让它变小的路径是 `_rewind()` 归零后重新增长；
4. `_buf is not None` 时，其内容等于明文区间 `[_pos_align, _pos_align + len(_buf))`，
   且 `len(_buf) <= align`；
5. 底层 `_fh` 的物理位置与 `_pos`/`_zlib_offset` **没有固定函数关系**（见第 4 节）。

实测状态快照（8192 字节明文、512 对齐）：

```
read(700)               _pos= 700  _pos_align= 512  _zlib_offset=1024  buf=512
read(400)               _pos=1100  _pos_align=1024  _zlib_offset=1536  buf=512
seek(300) 跨块回退      _pos= 300  _pos_align=   0  _zlib_offset=1536  buf=0   ← 锚点不动（惰性）
read(50)                _pos= 350  _pos_align=   0  _zlib_offset= 512  buf=512 ← 惰性重放发生
seek(4000) 向前跳       _pos=4000  _pos_align=3584  _zlib_offset= 512  buf=0   ← seek 零成本
read(10)                _pos=4010  _pos_align=3584  _zlib_offset=4096  buf=512
seek(0)                 _pos=   0  _pos_align=   0  _zlib_offset=4096  buf=0   ← 重置仍未发生
read(10) 重放后         _pos=  10  _pos_align=   0  _zlib_offset= 512  buf=512
```

---

## 3. 回退（rewind）的完整机制

### 3.1 触发判定：只看明文锚点，不看物理位置

`_seek_zlib(offset)`（stream.py:612-619）：

```python
if offset < self._zlib_offset:
    self._rewind()
while self._zlib_offset < offset:
    read_size = min(offset - self._zlib_offset, self.align)
    if self._read_zlib(read_size) == b"":
        break
```

- 判定变量是**解压器产出锚点 `_zlib_offset`**，与底层文件位置完全无关；
- 回退条件是严格小于；目标等于锚点时什么都不做；
- 重放按 `align` 粒度逐块推进，直到锚点追上目标；
- 若压缩流提前耗尽（截断流），`_read_zlib` 返回 `b""` 后 `break`，
  锚点停在实际能解出的位置，**不抛异常**，随后的 `read` 只返回短数据或空数据
  （实测：声明 8192 字节、压缩流截半后 `seek(7000)` 静默得到 0 字节）。

### 3.2 `_rewind()` 的四个动作（stream.py:605-610）

```python
self._fh.seek(0)
self._zlib = zlib.decompressobj(**self._zlib_args)
self._zlib_offset = 0
self._zlib_prepend = b""
self._zlib_prepend_offset = None
```

即：底层流物理归零 → 丢弃旧解压器、新建同参数解压器 → 明文锚点归零 → 清空遗留输入。
四个状态必须同时复位，少一个都会破坏第 5 节的字节一致性。

### 3.3 惰性求值：`seek()` 本身不解压

公开的 `seek()`（继承自 `AlignedStream`，stream.py:57-67）只做两件事：
计算新位置、调用 `_set_pos()` 更新 `_pos/_pos_align` 并按块边界失效 `_buf`。
它**完全不触碰 `_zlib`**。实测 `seek(123)` 后解压器对象身份不变、`_zlib_offset` 不变；
真正的重置发生在下一次 `read()` 走到 `ZlibStream._read()`（stream.py:657-659）时。

含义：连续多次 `seek` 不会重复付出重放成本，成本在“最终落点的第一次读”一次性支付。

### 3.4 有限窗口回读为什么免费

`AlignedStream.read()`（stream.py:109-172）在 `_pos != _pos_align` 时先 `_fill_buf()`
把整个对齐块解压进 `_buf`，未对齐部分直接对 `_buf` 切片。块内回退（例如读完 400 后
`seek(300)`，两者同属块 `[0,512)`）时：`_pos_align` 不变 → `_buf` 保留 →
`_seek_zlib` 发现 `_zlib_offset >= offset` → 无 I/O、无解压。
注意块归属按 `align` 整除判定：700 属于块 `[512,1024)`、300 属于块 `[0,512)`，
二者之间回退仍是跨块重放；同理 2900 与 3000 同属块 `[2560,3072)`，该窗口内移动免费。

实测同块回退的额外压缩读取为 **0 字节、0 次 read 调用**；跨块回退为**整个压缩流重读一遍**。

---

## 4. 底层流位置与逻辑偏移为何不能互相换算

### 4.1 三个游标各走各的

- 逻辑偏移（`_pos`、`_zlib_offset`）计量**明文产出字节**；
- `_fh.tell()` 计量**已从压缩流取出的字节**；
- 两者之间隔着压缩率（随内容变化）、`decompress()` 的输出限额、以及 prepend 缓冲。

高压缩比数据下，逻辑位置走到 3010 时整个 48 字节压缩流可能已被读完；
低压缩比数据下，逻辑 2048 处可能只消费了 9735/200071 压缩字节且还有 7680 字节
挂在 prepend 里。任何静态公式都无法从一个推出另一个。

### 4.2 prepend 机制：输出限额造成的“压缩输入回读窗口”

`_read_zlib()`（stream.py:634-655）每次以 `io.DEFAULT_BUFFER_SIZE` 块取压缩输入，
却用 `self._zlib.decompress(buf, length)` 限制本轮明文产出。当 `length` 小于该输入
能产出的明文时，zlib 把没吃完的压缩字节放进 `unconsumed_tail`，代码将其转存为
`_zlib_prepend` 并把游标置 0。

`_read_fh(length)`（stream.py:621-632）随后在“遗留压缩字节”和底层文件之间拼接：

- 完全落在 prepend 内：只推进 `_zlib_prepend_offset`，不碰 `_fh`；
- 跨越边界：返回 `prepend[off:] + fh.read(length - len(prepend) + off)`，
  并把 prepend 游标清空（`None`），之后恢复直读 `_fh`。

实测边界算术：prepend=`b"PREPENDDATA"`、游标 7、请求 6 字节 →
`b"DAT" + fh.read(4)` = `b"DATATA"`，与源码公式逐项一致。
这意味着**底层文件位置在 prepend 存活期间是停滞的**——逻辑上“回读”的其实是
内存中的遗留压缩字节，而非物理介质。

### 4.3 没有任何块映射 / 检查点结构

实例属性只有：`_buf, _fh, _lock, _pos, _pos_align, _zlib, _zlib_args,
_zlib_offset, _zlib_prepend, _zlib_prepend_offset, align, size`。
不存在“明文块起点 → 压缩字节偏移”的索引表，也没有解压器快照。
因此 O(1) 随机定位在结构上就不可能，回退成本恒为 O(目标偏移) 的重解码，
最坏情况是 O(整个流)。

---

## 5. 字节一致性的可复算判据

设原始明文为 `P`（长度 `L`），压缩字节 `C = zlib.compress(P)`，
`Z = ZlibStream(BytesIO(C), size=L, align=A)`。以下判据任何人都可用独立脚本复算：

### 判据 1：窗口逐字节相等（最强、最直接）

对任意 `0 <= o < L`、`n >= 0`：

```
Z.readoffset(o, n) == P[o : o + n]
```

在随机选取的 50 个窗口（含跨块、块内、首尾、长度 1..400）上全部成立才算通过。

### 判据 2：哈希不变量（与访问顺序无关）

无论之前做过什么 `seek/read` 组合：

```
Z.seek(0); sha256(Z.read()) == sha256(P)
```

实测先读后段、再回前段、再随机跳转后，顺序全读哈希与明文哈希完全一致。

### 判据 3：重放确定性（rewind 幂等）

对同一 `(o, n)`，在流的任意历史状态下重复调用 `readoffset(o, n)`，
返回值必须逐字节相同。其成立依赖 `_rewind()` 把第 3.2 节的四个状态全部复位，
且 `decompressobj` 对同一压缩输入流的输出是确定性的。

### 判据 4：内部状态不变量

任意读写序列之后：

```
0 <= _pos <= L
_pos - (_pos % align) == _pos_align
_zlib_offset >= _pos_align          （seek 后、读前的惰性瞬间除外）
_buf is None 或 len(_buf) <= align 且 _buf == P[_pos_align : _pos_align + len(_buf)]
```

### 判据 5：压缩输入守恒

解压器生命周期内，喂入 `decompress()` 的压缩字节流（prepend 按其游标拼接后）
必须等于 `C` 的一个前缀；`_rewind()` 之后该序列重新从 `C[0]` 开始。
等价地，可在包装 `_fh.read` 计数后验证：任意一次完整重放读取的压缩字节总数
等于“压缩流中实际被解到该明文位置所需的前缀长度”，且 prepend 中的字节
不会被重复喂入解压器。

可直接运行的复算脚本随本文一同提供：仓库根目录的
`compressed_stream_rewind_check.py`（判据 1、2、4 的自动化版本，
以 `python3 -I compressed_stream_rewind_check.py` 运行），其逻辑也可原样复制进
独立取证工作目录。

---

## 6. 无法从公开接口推断、只能读源码得知的行为

以下均已通过实验确认，且类的 docstring（stream.py:583-591）与方法签名都未声明：

1. **`seek()` 是惰性的，解压重置发生在下一次读。** 公开接口只承诺返回新位置，
   无法看出 `seek(0)` 本身零 I/O、成本被推迟；也无法看出多次 seek 只付一次重放费。

2. **回退一律全量重放，与回退距离无关。** 从 10000 回 9999（恰好跨块）和回 0
   一样要重建解压器并从压缩流第 0 字节解起；没有“就近恢复”。是否触发重置的分水岭
   是 `_zlib_offset`（解压锚点）与目标偏移的比较，而不是 `_pos`。

3. **`align` 同时决定三件事，不止是缓冲大小。** 它既是 `_buf` 的窗口、
   `_seek_zlib` 重放的步进长度，也间接决定 `decompress(..., max_length)` 的限额，
   从而影响 prepend 出现频率与内存占用。改 `align` 会改变性能曲线，不改变输出字节。

4. **`_rewind()` 硬编码 `fh.seek(0)`，隐含“fh 的 0 就是 zlib 流起点”的契约。**
   类型标注只写了 `fh: BinaryIO`。若压缩流位于容器文件的非零物理偏移：
   - 构造函数本身就调用 `_rewind()`，预置偏移的裸 `BytesIO` 会在第一次读时
     因读到前缀垃圾而报 `zlib.error: incorrect header check`；
   - 用 `RangeStream`/`BufferedStream` 等本仓库的 AlignedStream 子类做后端同样不可行：
     它们的 `read` 由对齐层按“绝对明文 offset”反复 `seek + read` 驱动（见
     `RangeStream._read`，stream.py:246-249），每次都跳回块起点、不维护顺序消费游标，
     而 `ZlibStream` 需要的是严格顺序、单调消费的 `read(n)` 语义；实测其第一次
     `_read_fh` 取回的就是容器前缀而非 zlib 头部，直接解出错误字节/抛异常。
     正确做法是先把压缩段切出来放进独立的 0 起点文件对象。

5. **外部直接操作 `_fh` 会造成静默或显式损坏，且无任何防护。** 解压器状态与物理位置
   的同步完全由类内部维护。重定位底层 fh 后继续读，症状取决于数据：可能立刻抛
   `zlib.error`（实测 `invalid stored block lengths`），也可能解压器接受错位字节而
   **静默返回与明文不符的数据**。接口层面没有报错信号，只能用第 5 节判据 1/2 复核。

6. **`size` 不被校验，且 `read()` 与 `readall()` 对它的处理互相矛盾。**
   - 声明 `size` 小于真实明文：`read()`/`read(-1)` 被 `AlignedStream` 钳制，只给
     `size` 字节；但 `readall()`（stream.py:661-671）绕过钳制、循环 `_read_zlib(maxsize)`
     到 EOF，返回**全部真实明文**。
   - 声明 `size` 大于真实明文：`seek` 可以越过实际数据，`read` 返回 `b""` 而不报错。
   - `size=None` 时走 `read()` 的特殊分支（stream.py:122-133），先吐出当前 `_buf`
     剩余再 `_read(_, -1)` 读到 EOF，路径与已知大小完全不同。

7. **gzip/raw deflate 的支持只靠 `**kwargs` 透传，默认参数解不了 gzip。**
   docstring 称“raw zlib streams”，但默认 `decompressobj()` 期望带 zlib 头部的流；
   对 gzip 数据（`wbits=31` 压缩）不加参数会在**第一次读时**（不是构造时）抛
   `incorrect header check`。`wbits=-15` 可解 raw deflate，这些只能从 kwargs 的
   传递路径推断，签名里没有任何提示。

8. **截断/损坏流不产生 EOF 异常，只产生短读。** `_seek_zlib` 的 `break` 把锚点
   钉在可恢复位置，取证时“读到空字节”可能意味着证据流被截断，必须结合
   `_zlib.eof`、`unused_data` 等解压器属性另行判断，而这些属性类内完全不暴露。

9. **`peek(n)` 会推进解压锚点，尽管它承诺不推进逻辑位置。** 它内部 `read(n)` 后
   仅用 `_set_pos` 恢复 `_pos`，`_zlib_offset` 已经增加、`_fh` 已被消费；
   随后的回退判定因此可能与直觉不同（peek 过的区域再回跳不一定触发重放）。

10. **线程安全粒度是实例级 `Lock`，且不可重入。** `seek` 与 `read` 各自整体持锁；
    跨多个实例共享同一个 `_fh` 没有任何保护（结合第 5 点会互相破坏位置）。

11. **`io.DEFAULT_BUFFER_SIZE` 在两个角色中被读取的时机不同。** `_read_zlib` 每次
    循环动态引用模块属性作为压缩输入块大小（测试用 `patch("io.DEFAULT_BUFFER_SIZE", 8)`
    验证此动态性），而 `align` 在构造时固化。monkeypatch 标准库属性会改变线上行为，
    这一点从接口完全不可见。

---

## 7. 复算实验与证据

全部实验脚本随仓库提供，位于 `rewind_verification/`（外加根目录的
`compressed_stream_rewind_check.py`），均以 `python3 -I <script>` 独立运行，
当前环境（Python 3.12.3，标准库 zlib）下 10 个脚本全部退出码 0：

| 实验 | 验证内容 | 观测结果 |
|---|---|---|
| `verify.py` | 后段→前段工作流、状态快照、随机窗口、重放成本计数 | 40 个随机窗口全对；同块回退 0 额外字节，跨块回退重读全流 |
| `verify2.py` | prepend 触发、惰性重置、size 钳制分歧、gzip wbits、前跳成本 | 55 次 prepend 激活；seek 时解压器身份不变；readall 绕过 size |
| `verify3.py` | 截断流短读、越界 seek、状态不变量、缓存失效 | 截断后静默 0 字节；跨块即 `_buf=None` |
| `verify4.py` | `_read_fh` 边界公式、gzip 默认报错、raw deflate | 公式输出 `b"DATATA"` 与手工推导一致 |
| `verify5.py` | 重放时底层 fh 的 seek 记录、实例属性清单 | `_rewind` 发出硬编码 `seek(0, SEEK_SET)`；无块映射结构 |
| `verify6.py` | 外部干扰 `_fh` 的损坏形态 | drain 后重定位 fh 触发 `zlib.error: invalid stored block lengths` |
| `verify7.py` | AlignedStream 子类做后端的不兼容性 | Range/Buffered 后端首读即 `incorrect header check`（断言该异常） |
| `verify8.py` | Range/Buffered 后端取回字节的对照 | 取回容器前缀 `5245...` 而非 zlib 头 `789c...` |
| `verify9.py` | 非零物理偏移与 `seek(0)` 隐式契约 | 预置偏移 fh 首读即报错，且错误惰性推迟到读时（断言该异常） |
| `verify10.py` | 完整取证工作流与哈希不变量 | 后段→前段→随机跳转后全流 sha256 与明文一致 |
| `../compressed_stream_rewind_check.py` | 第 5 节判据 1/2/4 自动化 | 两组数据、50 窗口/组全部通过 |

关键实测数据（25000 字节随机+重复明文，20088 字节压缩流，align=512）：

```
[lazy] seek(123): obj replaced? False  _zlib_offset still=1024 (reset deferred)
[lazy] after read:  new obj? True     _zlib_offset=512
[size] read() with size=1000 returns 1000 bytes (clamped)
[size] readall() ignores size: returns 25000 of 25000 real bytes
[fwd]  forward seek 0->15000: seek 时 0 压缩读取；读时累计拉取 20088 字节
[cost] intra-block rewind: extra reads=0 ；cross-block rewind: 重读整个压缩流
```

---

## 8. 取证使用建议（基于上述约束）

1. **把压缩段物理解耦成独立的 0 起点 BytesIO/临时文件**再交给 `ZlibStream`，
   不要直接包装 `RangeStream`，也不要在包装后触碰底层 fh。
2. **访问模式上尽量顺序化、把回退限制在同一 `align` 窗口内**；需要反复随机定位
   且流很大时，应在应用层自建“明文偏移→已解压块”的缓存，因为类内不提供检查点。
3. **不要信任 `size` 声明**：证据完整性以判据 2 的全流哈希为准；短读、空读要
   显式对照解压器 EOF 状态判断是否截断。
4. **gzip 证据显式传 `wbits=31`**，raw deflate 传 `wbits=-15`，并在取证记录中
   固定该参数——它决定解压器重建方式，属于证据链的一部分。
5. **每个线程/每个取证游标使用独立实例与独立底层 fh**，避免共享位置状态。
