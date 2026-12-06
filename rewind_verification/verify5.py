import io, sys, zlib, random
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

random.seed(1)
data = bytes(random.randrange(256) for _ in range(200000))
comp = zlib.compress(data, 1)   # low compression -> large compressed payload
print(f"plain={len(data)} comp={len(comp)}")

fh = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh.read(2000)
print(f"after read(2000): raw fh pos={fh._fh.tell()}, _zlib_offset={fh._zlib_offset}, prepend={len(fh._zlib_prepend)}")
raw_pos_before = fh._fh.tell()

# Now move the underlying fh position backwards while decompressor still needs input later
fh._fh.seek(0)
# Seek forward in logical space beyond the decompressor anchor
fh.seek(5000)
try:
    got = fh.read(100)
    ok = got == data[5000:5100]
    print(f"[interfere-big] correct? {ok}")
    if not ok:
        print("  -> desync confirmed: logical bytes no longer match plaintext")
except zlib.error as e:
    print(f"[interfere-big] zlib.error: {e}")

# cleaner: use a fh that records seek calls; demonstrate _rewind's requirement
class Tracking(io.BytesIO):
    def __init__(self, *a, **k):
        super().__init__(*a, **k); self.seek_calls = []
    def seek(self, off, whence=io.SEEK_SET):
        self.seek_calls.append((off, whence))
        return super().seek(off, whence)

t = Tracking(comp)
g = stream.ZlibStream(t, size=len(data), align=512)
g.read(3000)
n_before = len(t.seek_calls)
g.seek(0); g.read(10)   # cross-block rewind
rewind_seeks = t.seek_calls[n_before:]
print(f"[rewind] seeks issued by _rewind: {rewind_seeks}  (hardcoded absolute seek(0))")

# show no index/map exists: grep-style proof by attributes
attrs = [a for a in vars(g).keys()]
print(f"[state] instance attributes: {sorted(attrs)}")
