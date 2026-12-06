import io, os, sys, zlib, hashlib
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

# Build a compressed evidence stream with distinct, position-identifiable content
N = 4096
data = bytes((i // 256) % 256 for i in range(N))
comp = zlib.compress(data, 9)
print(f"plaintext len={len(data)}  compressed len={len(comp)}  ratio={len(data)/len(comp):.2f}")

# 1. read-back-first (later segment), then rewind to earlier segment
fh = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
tail = fh.readoffset(3000, 500)
assert tail == data[3000:3500], "tail mismatch"
print(f"[ok] read later segment [3000,3500), logical tell after readoffset={fh.tell()}")

# internal decompressor anchor advanced to 3500?
print(f"     _zlib_offset={fh._zlib_offset}  _pos={fh._pos}  _pos_align={fh._pos_align}")

# 2. rewind into an earlier block: forces full decompression reset + replay
fh.seek(100)
print(f"after seek(100): _zlib_offset={fh._zlib_offset} (unchanged until read), _pos={fh._pos}, _pos_align={fh._pos_align}")
head = fh.read(400)
assert head == data[100:500]
print(f"[ok] rewind read [100,500) matches; now _zlib_offset={fh._zlib_offset}")

# 3. intra-aligned-block backward seek: no reset, buffer served
fh.seek(300)
z_before = fh._zlib_offset
d_before = fh._zlib
b = fh.read(10)
assert b == data[300:310]
print(f"[ok] intra-block seek 300: decompressor reset? {d_before is not fh._zlib}  (False=no reset)")

# 4. cross-block backward seek: reset happens lazily on read
fh.seek(0)
print(f"after seek(0), before read: _zlib_offset={fh._zlib_offset}, fh pos={fh.tell()}")
b = fh.read(10)
assert b == data[0:10]
print(f"[ok] after read at 0: _zlib_offset={fh._zlib_offset} (full replay occurred on read)")

# 5. byte-consistency: hashing random access reads equals hashing plaintext
fh.seek(0)
h1 = hashlib.sha256()
import random
random.seed(7)
pos = 0
order = []
for _ in range(40):
    target = random.randrange(0, len(data))
    ln = random.randrange(1, 300)
    chunk = fh.readoffset(target, min(ln, len(data) - target))
    assert chunk == data[target:target + len(chunk)]
    h1.update(chunk)
    order.append((target, len(chunk)))
print(f"[ok] {len(order)} random-access reads all byte-identical to plaintext windows")

# sequential full read hash vs plaintext hash
fh.seek(0)
seq_hash = hashlib.sha256(fh.read()).hexdigest()
ref_hash = hashlib.sha256(data).hexdigest()
print(f"[{'ok' if seq_hash == ref_hash else 'FAIL'}] sequential hash == plaintext hash: {seq_hash == ref_hash}")

# 6. underlying fh position vs logical offset: no fixed relation
fh2 = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=512)
raw = fh2._fh
raw.seek(0, io.SEEK_END); comp_len = raw.tell()
fh2.readoffset(2048, 1)
print(f"after decompressing logical [0,2049): underlying fh pos={raw.tell()} / {comp_len}")
print(f"     _zlib_prepend={len(fh2._zlib_prepend)}B, prepend_offset={fh2._zlib_prepend_offset}, eof={fh2._zlib.eof}")

# 7. cost asymmetry: count raw reads during cross-block rewind vs intra-block
class CountingIO(io.BytesIO):
    def __init__(self, *a, **k):
        super().__init__(*a, **k); self.reads = 0; self.bytes_read = 0
    def read(self, n=-1):
        self.reads += 1
        r = super().read(n)
        self.bytes_read += len(r)
        return r

cio = CountingIO(comp)
fh3 = stream.ZlibStream(cio, size=len(data), align=512)
fh3.readoffset(3000, 10)
r1, b1 = cio.reads, cio.bytes_read
fh3.seek(2900); fh3.read(10)   # same aligned block (2900//512 == 3000//512? check)
r2, b2 = cio.reads, cio.bytes_read
fh3.seek(0); fh3.read(10)      # cross-block rewind -> full replay
r3, b3 = cio.reads, cio.bytes_read
print(f"[cost] reach 3010: raw reads={r1}, bytes={b1}")
print(f"[cost] intra-block rewind to 2900: extra reads={r2-r1}, extra bytes={b2-b1}")
print(f"[cost] cross-block rewind to 0: extra reads={r3-r2}, extra bytes={b3-b2} (full re-decompress)")
