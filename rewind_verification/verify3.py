import io, sys, zlib
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

data = bytes((i * 7) % 256 for i in range(8192))
comp = zlib.compress(data)

# --- E2. interference WITHOUT subsequent rewind: corrupts forward reads ---
fh = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh.read(2000)                      # decompressor established mid-stream
fh._fh.seek(0)                     # investigator rewinds underlying fh only
try:
    got = fh.read(100)
    print(f"[interfere2] output correct after raw fh seek? {got == data[2000:2100]}")
    if got != data[2000:2100]:
        print("             -> silent corruption: decompressor receives bytes from stream start")
except Exception as e:
    print(f"[interfere2] raised {type(e).__name__}: {e}")

# --- H. truncated stream: _seek_zlib break on empty read -> short read, no error ---
trunc = comp[:len(comp)//2]
fh2 = stream.ZlibStream(io.BytesIO(trunc), size=len(data), align=512)
fh2.seek(7000)
got = fh2.read(100)
print(f"[trunc] seek beyond recoverable point: got {len(got)} bytes (no exception); tell={fh2.tell()}, _zlib_offset={fh2._zlib_offset}")

# --- I. seek beyond declared size: AlignedStream layer clamps reads to b"" ---
fh3 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh3.seek(len(data) + 999)
print(f"[overshoot] seek past size: tell={fh3.tell()}, read(10)={fh3.read(10)!r}")

# --- J. SEEK_CUR / SEEK_END handling and locking ---
fh4 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh4.seek(100); fh4.seek(50, io.SEEK_CUR)
assert fh4.tell() == 150
fh4.seek(-100, io.SEEK_END)
assert fh4.tell() == len(data) - 100
print(f"[ok] SEEK_CUR/SEEK_END; lock is {type(fh4._lock).__name__}")
try:
    fh4.seek(0, 42)
except OSError as e:
    print(f"[ok] invalid whence -> {type(e).__name__}: {e}")

# --- K. invariant table: positions after a mixed read/seek sequence ---
fh5 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
def snap(tag):
    print(f"{tag:28s} _pos={fh5._pos:5d} _pos_align={fh5._pos_align:5d} _zlib_offset={fh5._zlib_offset:5d} buf={len(fh5._buf) if fh5._buf else 0}")
fh5.read(700);   snap("read(700)")
fh5.read(400);   snap("read(400)")
fh5.seek(300);   snap("seek(300) back-in-block")
fh5.read(50);    snap("read(50)")
fh5.seek(4000);  snap("seek(4000) forward")
fh5.read(10);    snap("read(10)")
fh5.seek(0);     snap("seek(0) back")
fh5.read(10);    snap("read(10) replayed")

# --- L. _read_zlib length<0 -> readall recursion guard (readall uses maxsize) ---
fh6 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
import sys as _sys
assert fh6._read_zlib(_sys.maxsize)[:100] == data[:100]
print("[ok] _read_zlib(maxsize) works; _read_zlib(-1) routes to readall")

# --- M. buffer invalidation on alignment boundary change ---
fh7 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
fh7.read(10)
assert fh7._buf is not None and len(fh7._buf) == 512
fh7.seek(512)
print(f"[buf] after seek into next aligned block: _buf is None? {fh7._buf is None}")
