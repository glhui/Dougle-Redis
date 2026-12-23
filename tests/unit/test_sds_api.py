import ctypes
import os
import random

import pytest

_PATTERN_BLOCK = bytes((i * 37 + 11) % 256 for i in range(256))


def _load_lib():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    path = os.path.join(root, "build", "libdougle_test.so")
    lib = ctypes.CDLL(path)
    symbols = {
        "sdsnewlen": ([ctypes.c_char_p, ctypes.c_size_t], ctypes.c_void_p),
        "sdsnew_uninitialized": ([ctypes.c_size_t], ctypes.c_void_p),
        "sdsnew": ([ctypes.c_char_p], ctypes.c_void_p),
        "sdsempty": ([], ctypes.c_void_p),
        "sdsdup": ([ctypes.c_void_p], ctypes.c_void_p),
        "sdsfree": ([ctypes.c_void_p], None),
        "sdsclear": ([ctypes.c_void_p], None),
        "sdsMakeRoomFor": ([ctypes.c_void_p, ctypes.c_size_t], ctypes.c_void_p),
        "sdsIncrLen": ([ctypes.c_void_p, ctypes.c_ssize_t], None),
        "sdscatlen": ([ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t], ctypes.c_void_p),
        "sdscat": ([ctypes.c_void_p, ctypes.c_char_p], ctypes.c_void_p),
        "sdscpylen": ([ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t], ctypes.c_void_p),
        "sdscpy": ([ctypes.c_void_p, ctypes.c_char_p], ctypes.c_void_p),
        "zmalloc_used_memory": ([], ctypes.c_size_t),
    }
    missing = []
    for name, (argtypes, restype) in symbols.items():
        if not hasattr(lib, name):
            missing.append(name)
            continue
        fn = getattr(lib, name)
        fn.argtypes = argtypes
        fn.restype = restype
    return lib, missing


lib, _MISSING = _load_lib()


def _pattern(length):
    repeats = (length + len(_PATTERN_BLOCK) - 1) // len(_PATTERN_BLOCK)
    return (_PATTERN_BLOCK * repeats)[:length]


def _expect_sds(ptr, data):
    assert ptr
    assert ctypes.string_at(ptr, len(data) + 1) == data + b"\x00"


def _read_one(ptr, offset):
    return ctypes.string_at(ptr + offset, 1)


_TYPE_WIDTH = {0: 0, 1: 1, 2: 2, 3: 4, 4: 8}


def _header(ptr):
    flags = ctypes.string_at(ptr - 1, 1)[0]
    type_ = flags & 7
    width = _TYPE_WIDTH[type_]
    if type_ == 0:
        return type_, flags >> 3, flags >> 3
    length = int.from_bytes(ctypes.string_at(ptr - 2 * width - 1, width), "little")
    alloc = int.from_bytes(ctypes.string_at(ptr - width - 1, width), "little")
    return type_, length, alloc


@pytest.fixture(autouse=True)
def _memory_guard():
    if _MISSING:
        pytest.fail(f"libdougle_test.so missing SDS symbols: {', '.join(_MISSING)}")
    before = lib.zmalloc_used_memory()
    yield
    assert lib.zmalloc_used_memory() == before


@pytest.mark.parametrize("length", [0, 1, 31, 32, 255, 256, 65535, 65536])
def test_sdsnewlen_thresholds(length):
    data = _pattern(length)
    before = lib.zmalloc_used_memory()
    s = lib.sdsnewlen(data, length)
    assert lib.zmalloc_used_memory() >= before + length + 1
    _expect_sds(s, data)
    lib.sdsfree(s)


@pytest.mark.parametrize(
    "length",
    [1024 * 1024 - 1, 1024 * 1024, 1024 * 1024 + 1, 2 * 1024 * 1024],
)
def test_sdsnewlen_large(length):
    data = _pattern(length)
    before = lib.zmalloc_used_memory()
    s = lib.sdsnewlen(data, length)
    assert lib.zmalloc_used_memory() >= before + length + 1
    _expect_sds(s, data)
    lib.sdsfree(s)


def test_sdsnewlen_null_init():
    s = lib.sdsnewlen(None, 0)
    _expect_sds(s, b"")
    lib.sdsfree(s)
    s = lib.sdsnewlen(None, 37)
    assert s
    assert _read_one(s, 37) == b"\x00"
    payload = _pattern(37)
    ctypes.memmove(s, payload, 37)
    s = lib.sdscat(s, b"tail")
    _expect_sds(s, payload + b"tail")
    lib.sdsfree(s)


def test_sdsnewlen_binary_and_catlen():
    data = b"a\x00b\x00\xff"
    tail = b"\x00\xfe\x00"
    s = lib.sdsnewlen(data, len(data))
    _expect_sds(s, data)
    s = lib.sdscatlen(s, tail, len(tail))
    _expect_sds(s, data + tail)
    s = lib.sdscat(s, b"X")
    _expect_sds(s, data + tail + b"X")
    lib.sdsfree(s)


def test_sdsnew_and_empty_variants():
    for value in (None, b""):
        s = lib.sdsnew(value)
        _expect_sds(s, b"")
        lib.sdsfree(s)
    text = "héllo".encode()
    s = lib.sdsnew(text)
    _expect_sds(s, text)
    lib.sdsfree(s)
    s = lib.sdsnew(b"ab\x00cd")
    _expect_sds(s, b"ab")
    s = lib.sdscat(s, b"Z")
    _expect_sds(s, b"abZ")
    lib.sdsfree(s)
    s = lib.sdsempty()
    _expect_sds(s, b"")
    s = lib.sdscat(s, b"abc")
    _expect_sds(s, b"abc")
    lib.sdsfree(s)


def test_sdsdup_binary_and_independent():
    data = b"x\x00y\x00\xffz"
    base = lib.sdsnewlen(data, len(data))
    copy = lib.sdsdup(base)
    _expect_sds(base, data)
    _expect_sds(copy, data)
    copy = lib.sdscat(copy, b"C")
    _expect_sds(base, data)
    _expect_sds(copy, data + b"C")
    base = lib.sdscat(base, b"B")
    _expect_sds(base, data + b"B")
    _expect_sds(copy, data + b"C")
    lib.sdsfree(base)
    lib.sdsfree(copy)
    empty = lib.sdsempty()
    empty_copy = lib.sdsdup(empty)
    _expect_sds(empty_copy, b"")
    lib.sdsfree(empty)
    lib.sdsfree(empty_copy)


def test_sdsfree_null():
    lib.sdsfree(None)


@pytest.mark.parametrize("length", [0, 1, 31, 32, 256, 70000])
def test_sdsnew_uninitialized(length):
    s = lib.sdsnew_uninitialized(length)
    assert s
    assert _read_one(s, length) == b"\x00"
    payload = _pattern(length)
    if length:
        ctypes.memmove(s, payload, length)
    s = lib.sdscat(s, b"tail")
    _expect_sds(s, payload + b"tail")
    lib.sdsfree(s)


def test_sdsclear_keeps_capacity():
    data = b"\x10\x00\x20\x00\x30"
    s = lib.sdsnewlen(data, len(data))
    used_before = lib.zmalloc_used_memory()
    lib.sdsclear(s)
    assert _read_one(s, 0) == b"\x00"
    assert lib.zmalloc_used_memory() == used_before
    s = lib.sdscat(s, b"after")
    _expect_sds(s, b"after")
    lib.sdsclear(s)
    assert _read_one(s, 0) == b"\x00"
    lib.sdsfree(s)
    empty = lib.sdsempty()
    lib.sdsclear(empty)
    assert _read_one(empty, 0) == b"\x00"
    lib.sdsfree(empty)


def test_make_room_noop_and_sufficient_room():
    s = lib.sdsnewlen(b"abc", 3)
    used_before = lib.zmalloc_used_memory()
    same = lib.sdsMakeRoomFor(s, 0)
    assert same == s
    assert lib.zmalloc_used_memory() == used_before
    _expect_sds(same, b"abc")
    grown = lib.sdsMakeRoomFor(same, 10)
    assert grown
    _expect_sds(grown, b"abc")
    used_before = lib.zmalloc_used_memory()
    again = lib.sdsMakeRoomFor(grown, 5)
    assert again == grown
    assert lib.zmalloc_used_memory() == used_before
    _expect_sds(again, b"abc")
    lib.sdsfree(again)


def test_make_room_grows_and_preserves():
    data = _pattern(123)
    extra = _pattern(77)
    s = lib.sdsnewlen(data, len(data))
    used_before = lib.zmalloc_used_memory()
    grown = lib.sdsMakeRoomFor(s, len(extra))
    assert grown
    assert lib.zmalloc_used_memory() > used_before
    _expect_sds(grown, data)
    ctypes.memmove(grown + len(data), extra, len(extra))
    lib.sdsIncrLen(grown, len(extra))
    _expect_sds(grown, data + extra)
    lib.sdsfree(grown)


def _probe_no_growth(data, add, probe):
    s = lib.sdsnewlen(data, len(data))
    assert s
    made = lib.sdsMakeRoomFor(s, add)
    assert made
    used_before = lib.zmalloc_used_memory()
    nxt = lib.sdsMakeRoomFor(made, probe)
    assert nxt
    grew = nxt != made or lib.zmalloc_used_memory() != used_before
    lib.sdsfree(nxt)
    return not grew


def _available_after_make_room(length, add):
    data = _pattern(length)
    lo, hi = 0, 1
    assert _probe_no_growth(data, add, 0)
    while _probe_no_growth(data, add, hi):
        lo = hi
        hi *= 2
        assert hi < 1 << 40
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _probe_no_growth(data, add, mid):
            lo = mid
        else:
            hi = mid
    return lo


@pytest.mark.parametrize(
    ("length", "add", "expected_alloc"),
    [
        (0, 16, 32),
        (3, 10, 26),
        (31, 1, 64),
        (255, 1, 512),
        (100, 300, 800),
        (0, 1024 * 1024 - 1, (1024 * 1024 - 1) * 2),
        (0, 1024 * 1024, 2 * 1024 * 1024),
        (0, 1024 * 1024 + 1, 2 * 1024 * 1024 + 1),
        (100, 2 * 1024 * 1024, 2 * 1024 * 1024 + 100 + 1024 * 1024),
    ],
)
def test_growth_policy(length, add, expected_alloc):
    assert _available_after_make_room(length, add) == expected_alloc - length


@pytest.mark.parametrize("boundary", [31, 32, 255, 256, 65535, 65536])
def test_make_room_across_type_thresholds(boundary):
    base = _pattern(boundary)
    extra = _pattern(37)
    s = lib.sdsnewlen(base, boundary)
    grown = lib.sdsMakeRoomFor(s, len(extra))
    assert grown
    _expect_sds(grown, base)
    ctypes.memmove(grown + boundary, extra, len(extra))
    lib.sdsIncrLen(grown, len(extra))
    _expect_sds(grown, base + extra)
    lib.sdsfree(grown)


def test_incr_len_grow_shrink():
    data = b"a\x00bcd"
    extra = bytes([0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88])
    s = lib.sdsnewlen(data, len(data))
    s = lib.sdsMakeRoomFor(s, 16)
    assert s
    ctypes.memmove(s + 5, extra, 8)
    lib.sdsIncrLen(s, 8)
    _expect_sds(s, data + extra)
    ctypes.memmove(s + 13, extra[5:], 3)
    lib.sdsIncrLen(s, 3)
    _expect_sds(s, data + extra + extra[5:])
    lib.sdsIncrLen(s, 0)
    _expect_sds(s, data + extra + extra[5:])
    lib.sdsIncrLen(s, -5)
    _expect_sds(s, (data + extra + extra[5:])[:-5])
    lib.sdsIncrLen(s, -11)
    assert _read_one(s, 0) == b"\x00"
    lib.sdsIncrLen(s, 4)
    assert _read_one(s, 4) == b"\x00"
    lib.sdsIncrLen(s, -4)
    s = lib.sdscat(s, b"new")
    _expect_sds(s, b"new")
    lib.sdsfree(s)


def test_incr_len_large_string():
    base = _pattern(5000)
    extra = _pattern(500)
    s = lib.sdsnewlen(base, 5000)
    s = lib.sdsMakeRoomFor(s, 500)
    assert s
    ctypes.memmove(s + 5000, extra, 500)
    lib.sdsIncrLen(s, 500)
    _expect_sds(s, base + extra)
    lib.sdsIncrLen(s, -2000)
    _expect_sds(s, (base + extra)[:3500])
    lib.sdsIncrLen(s, -3500)
    assert _read_one(s, 0) == b"\x00"
    s = lib.sdscat(s, b"tail")
    _expect_sds(s, b"tail")
    lib.sdsfree(s)


def test_cat_empty_binary_and_noop():
    s = lib.sdsempty()
    s = lib.sdscat(s, b"hello")
    _expect_sds(s, b"hello")
    used_before = lib.zmalloc_used_memory()
    s = lib.sdscatlen(s, b"ignored", 0)
    _expect_sds(s, b"hello")
    assert lib.zmalloc_used_memory() == used_before
    s = lib.sdscat(s, b"")
    _expect_sds(s, b"hello")
    assert lib.zmalloc_used_memory() == used_before
    lib.sdsfree(s)
    payload = bytes(range(256)) * 16
    s = lib.sdsnewlen(b"prefix", 6)
    s = lib.sdscatlen(s, payload, len(payload))
    _expect_sds(s, b"prefix" + payload)
    lib.sdsfree(s)


@pytest.mark.parametrize("boundary", [31, 32, 255, 256, 65535, 65536])
def test_cat_crosses_type_threshold(boundary):
    base = _pattern(boundary - 1)
    s = lib.sdsnewlen(base, len(base))
    s = lib.sdscat(s, b"a")
    _expect_sds(s, base + b"a")
    s = lib.sdscat(s, b"b")
    _expect_sds(s, base + b"ab")
    lib.sdsfree(s)


def test_cpy_shorter_preserves_capacity():
    s = lib.sdsnew(b"hello world")
    used_before = lib.zmalloc_used_memory()
    s = lib.sdscpy(s, b"short")
    _expect_sds(s, b"short")
    assert lib.zmalloc_used_memory() == used_before
    longer = b"much longer replacement string than before"
    s = lib.sdscpy(s, longer)
    _expect_sds(s, longer)
    lib.sdsfree(s)


def test_cpylen_binary_and_zero():
    s = lib.sdsnew(b"abcdef")
    s = lib.sdscpy(s, b"ABCDEF")
    _expect_sds(s, b"ABCDEF")
    binary = b"\x00\x01\x00\xff\x42"
    s = lib.sdscpylen(s, binary, len(binary))
    _expect_sds(s, binary)
    s = lib.sdscpylen(s, binary, 0)
    _expect_sds(s, b"")
    s = lib.sdscpy(s, b"")
    _expect_sds(s, b"")
    s = lib.sdscpylen(s, binary, 3)
    _expect_sds(s, binary[:3])
    lib.sdsfree(s)


@pytest.mark.parametrize(
    "seed",
    [1, 20261223, random.SystemRandom().randrange(1, 2**31 - 1)],
)
def test_random_operations(seed):
    rng = random.Random(seed)
    max_model = 131072
    model = bytearray()
    s = lib.sdsempty()
    for _ in range(2000):
        op = rng.randrange(7)
        if len(model) + 512 > max_model and op != 3:
            lib.sdsclear(s)
            model.clear()
        if op == 0:
            n = rng.randrange(201)
            chunk = bytes(rng.randrange(256) for _ in range(n))
            s = lib.sdscatlen(s, chunk, n)
            assert s
            model.extend(chunk)
        elif op == 1:
            n = rng.randrange(201)
            chunk = bytes(rng.randrange(256) for _ in range(n))
            s = lib.sdscpylen(s, chunk, n)
            assert s
            model[:] = chunk
        elif op == 2:
            lib.sdsclear(s)
            model.clear()
        elif op == 3:
            add = rng.randrange(301)
            if len(model) + add <= max_model:
                s = lib.sdsMakeRoomFor(s, add)
                assert s
                chunk = bytes(rng.randrange(256) for _ in range(add))
                ctypes.memmove(s + len(model), chunk, add)
                lib.sdsIncrLen(s, add)
                model.extend(chunk)
        elif op == 4:
            if model:
                k = min(rng.randrange(101) + 1, len(model))
                lib.sdsIncrLen(s, -k)
                del model[-k:]
        elif op == 5:
            copy = lib.sdsdup(s)
            _expect_sds(copy, bytes(model))
            lib.sdsfree(copy)
        else:
            s = lib.sdsMakeRoomFor(s, 0)
            assert s
        _expect_sds(s, bytes(model))
    lib.sdsfree(s)


@pytest.mark.parametrize(
    ("length", "expected_type"),
    [(0, 1), (1, 0), (15, 0), (31, 0), (32, 1), (255, 1), (256, 2), (65535, 2), (65536, 3)],
)
def test_header_type_boundaries(length, expected_type):
    s = lib.sdsnewlen(_pattern(length), length)
    assert _header(s)[0] == expected_type
    lib.sdsfree(s)


@pytest.mark.parametrize("length", [0, 1, 31, 32, 255, 256, 65535, 65536])
def test_header_fields_match_content(length):
    s = lib.sdsnewlen(_pattern(length), length)
    type_, got_len, alloc = _header(s)
    assert type_ in _TYPE_WIDTH
    assert got_len == length
    assert alloc == length
    assert ctypes.string_at(s + length, 1) == b"\x00"
    lib.sdsfree(s)


@pytest.mark.parametrize("length", [0, 1, 37, 300, 70000])
def test_sdsnewlen_null_zero_fills(length):
    s = lib.sdsnewlen(None, length)
    assert ctypes.string_at(s, length) == b"\x00" * length
    assert _header(s)[1] == length
    lib.sdsfree(s)


@pytest.mark.parametrize("length", [0, 1, 31, 32, 255, 256, 65535, 65536])
def test_uninitialized_header_fields(length):
    s = lib.sdsnew_uninitialized(length)
    type_, got_len, alloc = _header(s)
    assert type_ in _TYPE_WIDTH
    assert got_len == length
    assert alloc >= length
    assert ctypes.string_at(s + length, 1) == b"\x00"
    lib.sdsfree(s)


@pytest.mark.parametrize("length", [3, 300, 70000])
def test_sdsclear_preserves_alloc(length):
    s = lib.sdsnewlen(_pattern(length), length)
    used_before = lib.zmalloc_used_memory()
    type_before, _, alloc_before = _header(s)
    lib.sdsclear(s)
    type_, got_len, alloc_after = _header(s)
    assert type_ in _TYPE_WIDTH
    assert got_len == 0
    assert lib.zmalloc_used_memory() == used_before
    if type_before != 0:
        assert alloc_after == alloc_before
    assert ctypes.string_at(s, 1) == b"\x00"
    lib.sdsfree(s)


def test_make_room_header_model():
    s = lib.sdsnewlen(_pattern(100), 100)
    s = lib.sdsMakeRoomFor(s, 200)
    type_, got_len, alloc = _header(s)
    assert type_ in _TYPE_WIDTH
    assert got_len == 100
    assert alloc >= 300
    assert ctypes.string_at(s + 100, 1) == b"\x00"
    lib.sdsfree(s)


def test_incr_len_header_model():
    s = lib.sdsnewlen(b"abc", 3)
    s = lib.sdsMakeRoomFor(s, 16)
    type_, got_len, alloc = _header(s)
    assert type_ in _TYPE_WIDTH
    assert alloc > got_len
    room = alloc - got_len
    payload = _pattern(room)
    ctypes.memmove(s + got_len, payload, room)
    lib.sdsIncrLen(s, room)
    assert _header(s)[1] == alloc
    assert ctypes.string_at(s + alloc, 1) == b"\x00"
    lib.sdsIncrLen(s, -alloc)
    assert _header(s)[1] == 0
    assert ctypes.string_at(s, 1) == b"\x00"
    lib.sdsfree(s)
