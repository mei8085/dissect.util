import io, sys, zlib
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

data = bytes((i*3) % 256 for i in range(8192))
comp = zlib.compress(data)
container = b"JUNK-PREFIX" * 5 + comp + b"TRAILING"
offset = 50

base = io.BytesIO(container)
rs = stream.RangeStream(base, offset, len(comp))
chunk = rs.read(20)
print("RangeStream first 20 == comp[:20]?", chunk == comp[:20])
print("raw bytes:", chunk[:8].hex(), "expected:", comp[:8].hex())

# Plain relative fh using BufferedStream
base2 = io.BytesIO(container)
bs = stream.BufferedStream(base2, offset=offset, size=len(comp))
print("BufferedStream first 20 == comp[:20]?", bs.read(20) == comp[:20])

# What does a fresh RangeStream return when read repeatedly (AlignedStream position semantics)?
base3 = io.BytesIO(container)
rs3 = stream.RangeStream(base3, offset, len(comp))
a = rs3.read(10); b = rs3.read(10)
print("sequential RangeStream reads concatenate correctly?", a + b == comp[:20])
