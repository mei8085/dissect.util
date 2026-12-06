# rewind_verification

`compressed-stream-rewind.md` 中所有结论的可复算实验。每个脚本自包含、只读标准库与
本仓库的 `dissect.util.stream`，不写入任何文件。

运行方式（在仓库根目录或本目录均可）：

```bash
for f in rewind_verification/verify*.py; do python3 -I "$f" || break; done
python3 -I compressed_stream_rewind_check.py
```

`-I` 以隔离模式运行，忽略当前目录与 `PYTHONPATH`，避免同名模块劫持；脚本内部用
绝对路径导入仓库代码。

| 脚本 | 对应文档章节 |
|---|---|
| `verify.py` | §1、§2.3、§3.4 工作流与成本计数 |
| `verify2.py` | §3.3 惰性重置、§4.2 prepend、§6-3/6/7 |
| `verify3.py` | §2.3 状态不变量、§3.1 截断短读、§6-8 |
| `verify4.py` | §4.2 `_read_fh` 边界公式 |
| `verify5.py` | §3.2 硬编码 seek(0)、§4.3 无块映射 |
| `verify6.py` | §6-5 外部干扰底层 fh |
| `verify7.py` | §6-4 AlignedStream 后端不兼容 |
| `verify8.py` | §6-4 后端取回字节对照（调试脚本） |
| `verify9.py` | §6-4 非零物理偏移隐式契约 |
| `verify10.py` | §5 哈希不变量端到端验证 |

注意：`verify7.py`、`verify9.py` 的“通过”条件是**如期抛出 `zlib.error`**，
脚本内部已用 try/except 断言，正常情况下退出码为 0。
