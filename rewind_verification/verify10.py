import io, sys, zlib, hashlib
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

# Final: the full "investigator" workflow + reproducible byte-consistency criterion
data = (b"EVIDENCE-HEAD|" * 500) + bytes(range(256)) * 40 + (b"EVIDENCE-TAIL|" * 500)
comp = zlib.compress(data, 7)
zs = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)

# 1) look at back first
assert zs.readoffset(len(data)-1000, 1000) == data[-1000:]
# 2) rewind to front
assert zs.readoffset(0, 1000) == data[:1000]
# 3) jump middle, mix directions
for off in (777, 333, 9000, 12, 5000):
    assert zs.readoffset(off, 257) == data[off:off+257]
# 4) whole-stream hash invariant under any access order
zs.seek(0)
assert hashlib.sha256(zs.read()).digest() == hashlib.sha256(data).digest()
print("[ok] full investigator workflow byte-identical")

# align env var
import os
os.environ["DISSECT_STREAM_BUFFER_SIZE"] = "128"
import importlib
import dissect.util.stream as st
importlib.reload(st)
print("STREAM_BUFFER_SIZE from env =", st.STREAM_BUFFER_SIZE)
