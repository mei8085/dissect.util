import io, sys, zlib, random
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

random.seed(2)
data = bytes(random.randrange(256) for _ in range(300000))
comp = zlib.compress(data, 1)
print(f"plain={len(data)} comp={len(comp)}")

# Drain ALL buffered input: read far enough that prepend is fully consumed and fh at EOF-ish
fh = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh.read(200000)   # decompress a large logical span in 512-aligned fills
print(f"state: raw pos={fh._fh.tell()}/{len(comp)}, _zlib_offset={fh._zlib_offset}, prepend={len(fh._zlib_prepend)} off={fh._zlib_prepend_offset}, eof={fh._zlib.eof}")

# Now corrupt: seek underlying fh backwards while decompressor still mid-stream
fh._fh.seek(100)
fh.seek(250000)
try:
    got = fh.read(64)
    print(f"[desync] correct? {got == data[250000:250064]}")
    if got != data[250000:250064]:
        print("  -> confirmed: bytes diverge, no exception raised (silent)")
except zlib.error as e:
    print(f"[desync] zlib.error raised: {e}")

# Also demonstrate the normal contract still holds when fh untouched
fh2 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
assert fh2.readoffset(250000, 64) == data[250000:250064]
print("[ok] untouched control case matches")
