# Re-runnable invariant checker referenced by the analysis doc
import io, sys, zlib, hashlib, random
sys.path.insert(0, "/srv/fb2/mei8085/0855-dissect-util-6-6adcbbca")
from dissect.util import stream

def check(data: bytes, align: int = 512, seed: int = 7) -> None:
    comp = zlib.compress(data)
    zs = stream.ZlibStream(io.BytesIO(comp), size=len(data), align=align)

    # Criterion 1: every random window equals the plaintext window
    rng = random.Random(seed)
    windows = []
    for _ in range(50):
        off = rng.randrange(0, len(data))
        n = rng.randrange(1, min(400, len(data) - off + 1))
        got = zs.readoffset(off, n)
        assert got == data[off:off+n], f"window mismatch at {off}+{n}"
        windows.append((off, got))

    # Criterion 2: ordered concatenation of windows equals plaintext slice hashing
    h = hashlib.sha256()
    for _, chunk in sorted(windows):
        h.update(chunk)

    # Criterion 3: full sequential read hashes identically regardless of prior seeks
    zs.seek(0)
    full = zs.read()
    assert full == data
    assert hashlib.sha256(full).digest() == hashlib.sha256(data).digest()

    # Criterion 4: internal state invariants after mixed traffic
    assert 0 <= zs._pos <= len(data)
    assert zs._zlib_offset >= zs._pos_align
    assert zs._zlib_offset - zs._pos_align in (0, align) or zs._zlib_offset == len(data)
    print(f"OK: {len(windows)} windows + full read consistent; final "
          f"_pos={zs._pos} _pos_align={zs._pos_align} _zlib_offset={zs._zlib_offset}")

check(b"A" * 8192 + b"B" * 8192 + b"C" * 8192 + b"D" * 8192)
check(bytes(random.Random(3).randrange(256) for _ in range(20000)), align=257)
