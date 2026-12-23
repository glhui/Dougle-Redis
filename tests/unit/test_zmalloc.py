import ctypes
import os
import random

import pytest


def _load_lib():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "build", "libdougle_test.so")
    lib = ctypes.CDLL(path)
    lib.zmalloc.argtypes = [ctypes.c_size_t]
    lib.zmalloc.restype = ctypes.c_void_p
    lib.zcalloc.argtypes = [ctypes.c_size_t]
    lib.zcalloc.restype = ctypes.c_void_p
    lib.zrealloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    lib.zrealloc.restype = ctypes.c_void_p
    lib.zfree.argtypes = [ctypes.c_void_p]
    lib.zfree.restype = None
    lib.zmalloc_size.argtypes = [ctypes.c_void_p]
    lib.zmalloc_size.restype = ctypes.c_size_t
    lib.zstrdup.argtypes = [ctypes.c_char_p]
    lib.zstrdup.restype = ctypes.c_void_p
    lib.zmalloc_used_memory.argtypes = []
    lib.zmalloc_used_memory.restype = ctypes.c_size_t
    return lib


lib = _load_lib()


def _buf(ptr, size):
    return (ctypes.c_ubyte * size).from_address(ptr)


def test_zmalloc_basic():
    before = lib.zmalloc_used_memory()
    p = lib.zmalloc(32)
    assert p != 0
    assert lib.zmalloc_size(p) >= 32
    assert lib.zmalloc_used_memory() >= before + 32
    lib.zfree(p)
    assert lib.zmalloc_used_memory() == before


def test_zmalloc_zero_size():
    before = lib.zmalloc_used_memory()
    p = lib.zmalloc(0)
    assert p != 0
    assert lib.zmalloc_size(p) < ctypes.c_size_t(-1).value
    lib.zfree(p)
    assert lib.zmalloc_used_memory() == before


def test_zcalloc_zeroed():
    n = 257
    p = lib.zcalloc(n)
    assert p != 0
    usable = lib.zmalloc_size(p)
    assert usable >= n
    data = _buf(p, usable)
    assert all(data[i] == 0 for i in range(usable))
    lib.zfree(p)


def test_zcalloc_zero_size():
    before = lib.zmalloc_used_memory()
    p = lib.zcalloc(0)
    assert p != 0
    lib.zfree(p)
    assert lib.zmalloc_used_memory() == before


def test_zrealloc_null_ptr():
    before = lib.zmalloc_used_memory()
    p = lib.zrealloc(None, 64)
    assert p != 0
    assert lib.zmalloc_size(p) >= 64
    data = _buf(p, 64)
    data[0] = ord("x")
    data[63] = ord("y")
    assert data[0] == ord("x")
    assert data[63] == ord("y")
    lib.zfree(p)
    assert lib.zmalloc_used_memory() == before


def test_zrealloc_zero_size():
    before = lib.zmalloc_used_memory()
    p = lib.zmalloc(32)
    q = lib.zrealloc(p, 0)
    assert q != 0
    lib.zfree(q)
    assert lib.zmalloc_used_memory() == before


def test_zrealloc_grow_shrink_preserves():
    before = lib.zmalloc_used_memory()
    p = lib.zmalloc(32)
    data = _buf(p, 32)
    for i in range(32):
        data[i] = i
    p = lib.zrealloc(p, 128)
    assert p != 0
    data = _buf(p, 128)
    assert all(data[i] == i for i in range(32))
    p = lib.zrealloc(p, 16)
    assert p != 0
    data = _buf(p, 16)
    assert all(data[i] == i for i in range(16))
    lib.zfree(p)
    assert lib.zmalloc_used_memory() == before


def test_zfree_null():
    before = lib.zmalloc_used_memory()
    lib.zfree(None)
    assert lib.zmalloc_used_memory() == before


def test_zstrdup():
    s = b"hello, redis"
    p = lib.zstrdup(s)
    assert p != 0
    data = _buf(p, len(s) + 1)
    assert bytes(data[: len(s) + 1]) == s + b"\x00"
    assert lib.zmalloc_size(p) >= len(s) + 1
    lib.zfree(p)


def test_zstrdup_empty():
    p = lib.zstrdup(b"")
    assert p != 0
    data = _buf(p, 1)
    assert data[0] == 0
    lib.zfree(p)


def test_zstrdup_long():
    n = 1024 * 128
    src = bytes((ord("a") + (i % 23)) for i in range(n))
    p = lib.zstrdup(src)
    assert p != 0
    data = _buf(p, n + 1)
    assert bytes(data[:n]) == src
    assert data[n] == 0
    lib.zfree(p)


def test_zstrdup_null():
    p = lib.zstrdup(None)
    # ctypes maps a NULL pointer to None when restype is c_void_p
    assert p is None


def test_used_memory_accounting():
    before = lib.zmalloc_used_memory()
    a = lib.zmalloc(100)
    after_a = lib.zmalloc_used_memory()
    b = lib.zmalloc(200)
    after_b = lib.zmalloc_used_memory()
    assert after_a >= before + 100
    assert after_b >= after_a + 200
    lib.zfree(a)
    assert lib.zmalloc_used_memory() >= before + 200
    lib.zfree(b)
    assert lib.zmalloc_used_memory() == before


def test_used_memory_no_underflow():
    before = lib.zmalloc_used_memory()
    p = lib.zmalloc(64)
    lib.zfree(p)
    assert lib.zmalloc_used_memory() == before


def test_zmalloc_size_alignment_sanity():
    sizes = [1, 2, 7, 8, 15, 16, 17, 31, 32, 48, 63, 64, 255, 256, 1024]
    for sz in sizes:
        p = lib.zmalloc(sz)
        usable = lib.zmalloc_size(p)
        assert usable >= sz
        data = _buf(p, usable)
        for i in range(usable):
            data[i] = 0xA5
        data[sz - 1] = 0x5A
        if sz == 1:
            assert data[0] == 0x5A
        else:
            assert data[0] == 0xA5
            assert data[sz - 1] == 0x5A
        assert all(data[i] == 0xA5 for i in range(sz, usable))
        lib.zfree(p)


@pytest.mark.parametrize(
    "seed",
    [1, 20261223, random.SystemRandom().randrange(1, 2**31 - 1)],
)
def test_random_alloc_free_used_memory(seed):
    rng = random.Random(seed)
    before = lib.zmalloc_used_memory()
    live = []

    for _ in range(2000):
        op = rng.randrange(3)
        if op == 0 or not live:
            size = rng.randint(1, 4096)
            p = lib.zmalloc(size)
            assert p != 0
            usable = lib.zmalloc_size(p)
            assert usable >= size
            pat = rng.randrange(256)
            data = _buf(p, usable)
            for i in range(usable):
                data[i] = pat
            live.append((p, usable, pat, size))
        elif op == 1:
            idx = rng.randrange(len(live))
            p, usable, pat, _ = live.pop(idx)
            data = _buf(p, usable)
            assert all(data[i] == pat for i in range(usable))
            lib.zfree(p)
        else:
            idx = rng.randrange(len(live))
            p, usable, pat, size = live.pop(idx)
            new_size = rng.randint(1, 8192)
            keep = min(size, new_size)
            data = _buf(p, keep)
            before_copy = bytes(data[:keep])
            p2 = lib.zrealloc(p, new_size)
            assert p2 != 0
            data2 = _buf(p2, keep)
            assert bytes(data2[:keep]) == before_copy
            usable2 = lib.zmalloc_size(p2)
            assert usable2 >= new_size
            fill = rng.randrange(256)
            buf2 = _buf(p2, usable2)
            for i in range(usable2):
                buf2[i] = fill
            live.append((p2, usable2, fill, new_size))

    for p, usable, pat, _ in live:
        data = _buf(p, usable)
        assert all(data[i] == pat for i in range(usable))
        lib.zfree(p)

    assert lib.zmalloc_used_memory() == before
