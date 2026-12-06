import io, sys, zlib
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

data = bytes((i * 7) % 256 for i in range(8192))
comp = zlib.compress(data)

# E3: interfere so that a FRESH decompressor input is needed -> corruption visible
fh = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh.read(2000)                      # _zlib_offset == 2048 (aligned fill overshoots)
fh._fh.seek(0)                     # rewind raw fh; now a forward read needs new input
fh.seek(3000)                      # same aligned block? 3000//512=5 vs 2000//512=3 -> new block
# read triggers _seek_zlib(3000): 3000 > _zlib_offset 2048 -> continue decompressing,
# but underlying fh now at 0 -> decompressor fed stream-start bytes
try:
    got = fh.read(100)
    ok = got == data[3000:3100]
    print(f"[interfere3] correct? {ok}  (got {len(got)} bytes)")
    if not ok:
        print("             -> silent corruption confirmed: zlib state + raw position desync")
except zlib.error as e:
    print(f"[interfere3] zlib.error: {e}  (corruption may also surface as exception)")

# prepend boundary math: emulate _read_fh split
class Fake:
    def __init__(self, prepend, tail):
        self.p = prepend; self.tail = tail; self.off = 0; self.fh_reads = []
    def read(self, n):
        self.fh_reads.append(n); return self.tail[:n]

# gzip default behavior detail
gz = zlib.compress(data, wbits=31)
g = stream.ZlibStream(io.BytesIO(gz), size=len(data), align=512)
try:
    b = g.read(10)
    print(f"[gzip-default] read returns {b!r} (no exception at read; silently empty)")
except zlib.error as e:
    print(f"[gzip-default] raises on read: {e}")

# wbits=-15 raw deflate
raw = zlib.compress(data)[2:-4]  # strip zlib header/adler32 -> raw deflate (wbits=-15)
g2 = stream.ZlibStream(io.BytesIO(raw), size=len(data), align=512, wbits=-15)
print(f"[raw-deflate] match={g2.read(500) == data[:500]}")

# verify prepend arithmetic explicitly against the source formula
p = b"PREPENDDATA"
tail = b"TAIL"
f = io.BytesIO(tail)
s = stream.ZlibStream.__new__(stream.ZlibStream)
s._fh = f; s._zlib_prepend = p; s._zlib_prepend_offset = 3
# case 1: fully inside prepend
r1 = stream.ZlibStream._read_fh(s, 4)
print(f"[prepend] inside: {r1} == b'PEND'? {r1 == b'PEND'}, new offset={s._zlib_prepend_offset}")
# case 2: spans boundary; formula: p[off:] + fh.read(length - len(p) + off)
s._zlib_prepend_offset = 7
r2 = stream.ZlibStream._read_fh(s, 6)
expect = p[7:] + tail[:6 - len(p) + 7]
print(f"[prepend] spanning: {r2} expected {expect} match={r2 == expect}; prepend_offset now {s._zlib_prepend_offset}")

# thread-safety: same lock guards seek+read (reentrancy of threading.Lock?)
import threading
print(f"[lock] reentrant? {fh._lock._is_owned() if hasattr(fh._lock,'_is_owned') else 'n/a'}")
