"""verify9: _rewind() hardcodes fh.seek(0), so fh position 0 must be the zlib stream start.

A pre-positioned BytesIO whose logical 0 is not the zlib header breaks even the first
read, because __init__ -> _rewind() physically seeks it back to absolute 0.
Expected result: zlib.error "incorrect header check".
"""
import io
import sys
import zlib

sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

data = bytes((i * 3) % 256 for i in range(8192))
comp = zlib.compress(data)
container = b"JUNK-PREFIX" * 5 + comp + b"TRAILING"
offset = 50

# Case 1: pre-positioned fh; construction's _rewind() already drags it back to 0
fh = io.BytesIO(container)
fh.seek(offset)
zs = stream.ZlibStream(fh, size=len(data), align=512)
try:
    zs.read(100)
except zlib.error as e:
    print(f"[prepositioned-fh] first read raises as expected: {e}")
else:
    raise AssertionError("pre-positioned fh unexpectedly accepted")

# Case 2: fh whose byte 0 is one junk byte before the real stream
fh2 = io.BytesIO(b"X" + comp)
z2 = stream.ZlibStream(fh2, size=len(data), align=512)  # no error yet: decompression is lazy
try:
    z2.read(10)
except zlib.error as e:
    print(f"[junk-at-zero] error is deferred to first read, as expected: {e}")
else:
    raise AssertionError("junk-prefixed fh unexpectedly accepted")

# Control: zero-based fh, including a cross-block rewind, stays byte-identical
zs3 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
assert zs3.read(2000) == data[:2000]
zs3.seek(0)
assert zs3.read(100) == data[:100]
print("[zero-based] rewind from logical 2000 back to 0 correct")
