import io, sys, zlib, random
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

# Less compressible data -> compressed chunk large enough that unconsumed_tail occurs
random.seed(42)
data = bytes(random.randrange(256) for _ in range(20000))
data += b"A" * 5000  # mixed
comp = zlib.compress(data, 6)
print(f"plain={len(data)} compressed={len(comp)}")

# --- A. unconsumed_tail / prepend mechanism ---
fh = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
seen_prepend = 0
# read tiny pieces; at some point decompress(buf, small_len) must leave unconsumed_tail
for i in range(0, 2000, 37):
    chunk = fh.read(37)
    assert chunk == data[i:i+len(chunk)], (i, len(chunk))
    if fh._zlib_prepend:
        seen_prepend += 1
        # prepend must be consumed byte-identically before fh advances again
        assert fh._zlib_prepend_offset is not None
print(f"[ok] small reads match; times unconsumed_tail prepend active: {seen_prepend}")

# --- B. seek() is lazy: no decompressor work at seek time; cost paid on next _read ---
fh2 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh2.readoffset(10000, 10)
anchor = fh2._zlib_offset
obj = fh2._zlib
fh2.seek(123)
print(f"[lazy] seek(123): obj replaced? {fh2._zlib is not obj}  _zlib_offset still={fh2._zlib_offset} (reset deferred)")
assert fh2._zlib is obj and fh2._zlib_offset == anchor
_ = fh2.read(5)
print(f"[lazy] after read: new obj? {fh2._zlib is not obj}  _zlib_offset={fh2._zlib_offset}")
assert fh2._zlib is not obj

# --- C. size clamp: read() vs readall() ---
fh3 = stream.ZlibStream(io.BytesIO(comp), size=1000, align=512)  # declared smaller than real
r = fh3.read()
print(f"[size] read() with size=1000 returns {len(r)} bytes (clamped)")
assert len(r) == 1000
fh3.seek(0)
ra = fh3.readall()
print(f"[size] readall() ignores size: returns {len(ra)} of {len(data)} real bytes; match={ra == data}")
assert ra == data

# --- D. size=None (unknown size): read(-1) special path ---
fh4 = stream.ZlibStream(io.BytesIO(comp), size=None, align=512)
full = fh4.read()
print(f"[size=None] read(-1) returns {len(full)} bytes; match={full == data}")
assert full == data
# random seeks still work with unknown size
assert fh4.readoffset(777, 333) == data[777:1110]

# --- E. external interference with underlying fh corrupts output ---
fh5 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh5.read(100)
fh5._fh.seek(0)          # investigator touches the wrapped fh directly
fh5.seek(0)
try:
    bad = fh5.read(200)
    print(f"[interfere] direct fh seek(0) then rewind: output correct? {bad == data[:200]}")
except Exception as e:
    print(f"[interfere] direct fh manipulation raised {type(e).__name__}: {e}")

# --- F. wbits kwarg passthrough: gzip-wrapped stream ---
gz = zlib.compress(data, wbits=31)
fh6 = stream.ZlibStream(io.BytesIO(gz), size=len(data), align=512, wbits=31)
assert fh6.read(1234) == data[:1234]
print("[ok] gzip (wbits=31) decompression via kwargs passthrough")
try:
    stream.ZlibStream(io.BytesIO(gz), size=len(data), align=512)
    print("[note] default decompressor on gzip data did NOT raise at construction")
except zlib.error as e:
    print(f"[note] default decompressor rejects gzip: {e}")

# --- G. cross-block forward seek replay cost (no reset, but full sequential decode) ---
class CountingIO(io.BytesIO):
    def __init__(self, *a, **k):
        super().__init__(*a, **k); self.bytes_read = 0
    def read(self, n=-1):
        r = super().read(n); self.bytes_read += len(r); return r
cio = CountingIO(comp)
fh7 = stream.ZlibStream(cio, size=len(data), align=512)
fh7.seek(15000)
b_before = cio.bytes_read
got = fh7.read(10)
print(f"[fwd] forward seek 0->15000: zero raw reads at seek ({b_before}); read pulls {cio.bytes_read} compressed bytes total, match={got == data[15000:15010]}")
