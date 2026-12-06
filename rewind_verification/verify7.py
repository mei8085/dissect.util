"""verify7: a RangeStream/BufferedStream backend is incompatible with ZlibStream.

AlignedStream subclasses drive reads via absolute (offset, length) _read calls that
seek the underlying fh on every aligned fill, rather than maintaining a monotonic
sequential consume cursor. ZlibStream needs the latter. Expected result: the very
first decompression raises zlib.error because the bytes fed in are not the zlib header.
"""
import io
import sys
import zlib

sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

data = bytes((i * 3) % 256 for i in range(8192))
comp = zlib.compress(data)

# zlib stream embedded at a NONZERO physical offset inside a container (common evidence layout)
container = b"JUNK-PREFIX" * 5 + comp + b"TRAILING"
offset = 50

base = io.BytesIO(container)
rs = stream.RangeStream(base, offset, len(comp))  # its logical 0 == physical 50

zs = stream.ZlibStream(rs, size=len(data), align=512)
try:
    zs.read(100)
except zlib.error as e:
    print(f"[range-backend] first read raises as expected: {e}")
else:
    raise AssertionError("RangeStream backend unexpectedly accepted by ZlibStream")

# Same failure mode with BufferedStream
base2 = io.BytesIO(container)
bs = stream.BufferedStream(base2, offset=offset, size=len(comp))
zs2 = stream.ZlibStream(bs, size=len(data), align=512)
try:
    zs2.read(100)
except zlib.error as e:
    print(f"[buffered-backend] first read raises as expected: {e}")
else:
    raise AssertionError("BufferedStream backend unexpectedly accepted by ZlibStream")

# Control: the extracted, zero-based slice works perfectly and survives rewind
zs3 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
assert zs3.read(100) == data[:100]
zs3.seek(0)
assert zs3.read(100) == data[:100]
print("[zero-based] extracted-slice backend correct before and after rewind")
