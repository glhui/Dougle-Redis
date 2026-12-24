import ctypes
import hashlib
import os
import random
import time

import pytest

_PATTERN_BLOCK = bytes((i * 37 + 11) % 256 for i in range(256))


class Sha1Context(ctypes.Structure):
    _fields_ = [
        ("state", ctypes.c_uint32 * 5),
        ("count", ctypes.c_uint32 * 2),
        ("buffer", ctypes.c_ubyte * 64),
    ]


def _lib_path():
    override = os.environ.get("DOUGLE_TEST_LIB")
    if override:
        return override
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "build", "libdougle_test.so")


def _load_lib():
    lib = ctypes.CDLL(_lib_path())
    symbols = {
        "sha1_init": ([ctypes.POINTER(Sha1Context)], None),
        "sha1_update": (
            [ctypes.POINTER(Sha1Context), ctypes.c_void_p, ctypes.c_uint32],
            None,
        ),
        "sha1_final": ([ctypes.POINTER(Sha1Context), ctypes.c_void_p], None),
    }
    missing = []
    for name, (argtypes, restype) in symbols.items():
        if not hasattr(lib, name):
            missing.append(name)
            continue
        fn = getattr(lib, name)
        fn.argtypes = argtypes
        fn.restype = restype
    zmalloc_used = getattr(lib, "zmalloc_used_memory", None)
    if zmalloc_used is not None:
        zmalloc_used.argtypes = []
        zmalloc_used.restype = ctypes.c_size_t
    return lib, missing, zmalloc_used


lib, _MISSING, _zmalloc_used_memory = _load_lib()


@pytest.fixture(autouse=True)
def _symbol_guard():
    if _MISSING:
        pytest.fail("libdougle_test.so missing SHA1 symbols: " + ", ".join(_MISSING))


def _pattern(length):
    repeats = (length + len(_PATTERN_BLOCK) - 1) // len(_PATTERN_BLOCK)
    return (_PATTERN_BLOCK * repeats)[:length]


def _update(ctx, data, length=None):
    if data is None:
        lib.sha1_update(ctypes.byref(ctx), None, 0 if length is None else length)
        return
    if isinstance(data, bytes):
        buf = ctypes.c_char_p(data)
    else:
        buf = data
    if length is None:
        length = len(data)
    ptr = ctypes.cast(buf, ctypes.c_void_p)
    lib.sha1_update(ctypes.byref(ctx), ptr, length)


def _update_ptr(ctx, address, length):
    lib.sha1_update(ctypes.byref(ctx), ctypes.c_void_p(address), length)


def _finish(ctx, extra=0):
    total = 20 + extra
    buf = (ctypes.c_ubyte * total)()
    ctypes.memset(buf, 0xA5, total)
    lib.sha1_final(ctypes.byref(ctx), ctypes.cast(buf, ctypes.c_void_p))
    return bytes(buf[:20]), bytes(buf[20:])


def _context_bytes(ctx):
    return ctypes.string_at(ctypes.addressof(ctx), ctypes.sizeof(ctx))


def _sha1_chunks(chunks):
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    for chunk in chunks:
        _update(ctx, chunk)
    digest, tail = _finish(ctx, 16)
    assert tail == b"\xa5" * 16
    assert _context_bytes(ctx) == b"\x00" * ctypes.sizeof(ctx)
    return digest


def _best_update_time(data, runs=5):
    ctx = Sha1Context()
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    best = float("inf")
    for _ in range(runs):
        lib.sha1_init(ctypes.byref(ctx))
        start = time.perf_counter()
        _update(ctx, buf, len(data))
        _finish(ctx)
        elapsed = time.perf_counter() - start
        if elapsed < best:
            best = elapsed
    return best


def _best_final_time(data, rounds=16, runs=3):
    best = float("inf")
    for _ in range(runs):
        contexts = []
        for _ in range(rounds):
            ctx = Sha1Context()
            lib.sha1_init(ctypes.byref(ctx))
            _update(ctx, data)
            contexts.append(ctx)
        out = (ctypes.c_ubyte * 20)()
        for ctx in contexts:
            start = time.perf_counter()
            lib.sha1_final(ctypes.byref(ctx), ctypes.cast(out, ctypes.c_void_p))
            elapsed = time.perf_counter() - start
            if elapsed < best:
                best = elapsed
    return best


def _best_init_final_cycle_time(count, runs=5):
    ctx = Sha1Context()
    out = (ctypes.c_ubyte * 20)()
    out_ptr = ctypes.cast(out, ctypes.c_void_p)
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        for _ in range(count):
            lib.sha1_init(ctypes.byref(ctx))
            lib.sha1_final(ctypes.byref(ctx), out_ptr)
        elapsed = time.perf_counter() - start
        if elapsed < best:
            best = elapsed
    return best


def test_empty_message_context_clear_and_digest_guard():
    ctx = Sha1Context()
    ctypes.memset(ctypes.addressof(ctx), 0x5A, ctypes.sizeof(ctx))
    lib.sha1_init(ctypes.byref(ctx))
    digest, tail = _finish(ctx, 24)
    assert digest != b"\xa5" * 20
    assert digest == bytes.fromhex("da39a3ee5e6b4b0d3255bfef95601890afd80709")
    assert tail == b"\xa5" * 24
    assert _context_bytes(ctx) == b"\x00" * ctypes.sizeof(ctx)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (b"abc", "a9993e364706816aba3e25717850c26c9cd0d89d"),
        (
            b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
            "84983e441c3bd26ebaae4aa1f95129e5e54670f1",
        ),
    ],
)
def test_known_vectors(message, expected):
    assert _sha1_chunks([message]) == bytes.fromhex(expected)


def test_million_a_vector():
    expected = bytes.fromhex("34aa973cd4c4daa4f61eeb2bdbad27316534016f")
    assert _sha1_chunks([b"a" * 1_000_000]) == expected


def test_two_segment_abc_vector():
    assert _sha1_chunks([b"ab", b"c"]) == bytes.fromhex("a9993e364706816aba3e25717850c26c9cd0d89d")


def test_reinit_discards_previous_message():
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, b"discarded-prefix" * 7)
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, b"abc")
    digest, tail = _finish(ctx)
    assert digest == bytes.fromhex("a9993e364706816aba3e25717850c26c9cd0d89d")
    assert tail == b""
    assert _context_bytes(ctx) == b"\x00" * ctypes.sizeof(ctx)


def test_reuse_after_final_requires_and_works_with_init():
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, b"abc")
    first, _ = _finish(ctx)
    assert first == bytes.fromhex("a9993e364706816aba3e25717850c26c9cd0d89d")
    assert _context_bytes(ctx) == b"\x00" * ctypes.sizeof(ctx)
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, b"hello")
    second, _ = _finish(ctx)
    assert second == hashlib.sha1(b"hello").digest()
    assert _context_bytes(ctx) == b"\x00" * ctypes.sizeof(ctx)


def test_update_zero_length_is_noop():
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, b"\x00prefix\xff")
    snapshot = _context_bytes(ctx)
    _update(ctx, b"", 0)
    assert _context_bytes(ctx) == snapshot
    _update(ctx, b"ignored", 0)
    assert _context_bytes(ctx) == snapshot
    scratch = (ctypes.c_ubyte * 8)(*range(8))
    _update(ctx, scratch, 0)
    assert _context_bytes(ctx) == snapshot
    _update(ctx, None, 0)
    assert _context_bytes(ctx) == snapshot
    digest, _ = _finish(ctx)
    assert digest == hashlib.sha1(b"\x00prefix\xff").digest()


def test_binary_safety_and_no_pointer_retention():
    payload = bytes(range(256)) + b"\x00\x00\xff\x00\x7f\x00"
    mutable = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, mutable, len(payload))
    ctypes.memset(mutable, 0xFF, len(payload))
    tail_data = b"\x00tail\x00"
    _update(ctx, tail_data)
    digest, _ = _finish(ctx)
    assert digest == hashlib.sha1(payload + tail_data).digest()


@pytest.mark.parametrize(
    "payload",
    [
        b"\x00",
        b"\x00\x00\x00",
        b"\xff\x00\xfe",
        b"prefix\x00suffix\xff\x00",
        bytes(range(256)),
    ],
)
def test_binary_inputs_match_hashlib(payload):
    assert _sha1_chunks([payload]) == hashlib.sha1(payload).digest()


@pytest.mark.parametrize(
    "length",
    [0, 1, 54, 55, 56, 57, 62, 63, 64, 65, 119, 120, 121, 127, 128, 129, 255, 256, 257, 1000],
)
def test_padding_boundaries_match_hashlib(length):
    payload = _pattern(length)
    assert _sha1_chunks([payload]) == hashlib.sha1(payload).digest()


def test_incremental_single_byte_and_empty_chunks():
    payload = _pattern(300) + b"\x00\xff" * 13
    expected = hashlib.sha1(payload).digest()
    chunks = []
    for byte in payload:
        chunks.append(bytes([byte]))
        if len(chunks) % 37 == 0:
            chunks.append(b"")
    assert _sha1_chunks(chunks) == expected


def test_incremental_splits_at_boundaries():
    payload = _pattern(513)
    expected = hashlib.sha1(payload).digest()
    cuts = [0, 1, 55, 56, 63, 64, 65, 119, 120, 127, 128, 129, 255, 256, 257, 511, 512]
    for cut in cuts:
        assert _sha1_chunks([b"", payload[:cut], b"", payload[cut:], b""]) == expected
    for cut_a in (0, 7, 55, 64, 120, 300):
        for cut_b in (cut_a, cut_a + 1, 56, 64, 128, 400):
            if cut_b < cut_a or cut_b > len(payload):
                continue
            chunks = [payload[:cut_a], payload[cut_a:cut_b], payload[cut_b:]]
            assert _sha1_chunks(chunks) == expected


def test_random_splits_differential():
    rng = random.Random(0x5A17)
    for _ in range(24):
        if rng.random() < 0.25:
            length = rng.choice([0, 1, 55, 56, 63, 64, 65, 119, 120, 128])
        else:
            length = rng.randrange(0, 700)
        payload = bytes(rng.randrange(256) for _ in range(length))
        chunks = []
        pos = 0
        while pos < length:
            if rng.random() < 0.2:
                chunks.append(b"")
            step = rng.randrange(1, min(97, length - pos) + 1)
            chunks.append(payload[pos : pos + step])
            pos += step
        if rng.random() < 0.3 or not chunks:
            chunks.append(b"")
        if rng.random() < 0.3:
            chunks.append(b"")
        assert _sha1_chunks(chunks) == hashlib.sha1(payload).digest()


def test_update_respects_length_and_pointer_offset():
    data = _pattern(90)
    backing = (ctypes.c_ubyte * (len(data) + 16)).from_buffer_copy(data + b"\xee" * 16)
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, backing, len(data))
    digest, _ = _finish(ctx)
    assert digest == hashlib.sha1(data).digest()
    lib.sha1_init(ctypes.byref(ctx))
    offset = 11
    span = 45
    _update_ptr(ctx, ctypes.addressof(backing) + offset, span)
    digest, _ = _finish(ctx)
    assert digest == hashlib.sha1(data[offset : offset + span]).digest()


def test_interleaved_contexts_are_independent():
    left_data = _pattern(257)
    right_data = bytes((i * 53 + 7) % 256 for i in range(333))
    left = Sha1Context()
    right = Sha1Context()
    lib.sha1_init(ctypes.byref(left))
    lib.sha1_init(ctypes.byref(right))
    for pos in range(0, max(len(left_data), len(right_data)), 17):
        _update(left, left_data[pos : pos + 17])
        _update(right, right_data[pos : pos + 17])
    left_digest, _ = _finish(left)
    assert _context_bytes(left) == b"\x00" * ctypes.sizeof(left)
    assert _context_bytes(right) != b"\x00" * ctypes.sizeof(right)
    _update(right, b"\x00more")
    right_digest, _ = _finish(right)
    assert left_digest == hashlib.sha1(left_data).digest()
    assert right_digest == hashlib.sha1(right_data + b"\x00more").digest()
    assert _context_bytes(right) == b"\x00" * ctypes.sizeof(right)


def test_no_zmalloc_allocation_or_growth_with_large_input():
    if _zmalloc_used_memory is None:
        pytest.skip("zmalloc_used_memory symbol unavailable")
    payload = _pattern(2 * 1024 * 1024)
    ctx = Sha1Context()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, b"seed")
    before = _zmalloc_used_memory()
    lib.sha1_init(ctypes.byref(ctx))
    _update(ctx, payload)
    during = _zmalloc_used_memory()
    digest, _ = _finish(ctx)
    after = _zmalloc_used_memory()
    assert during == before
    assert after == before
    assert digest == hashlib.sha1(payload).digest()


def test_update_linear_and_init_final_constant_time():
    small = _pattern(128 * 1024)
    large = _pattern(2 * 1024 * 1024)
    small_time = _best_update_time(small)
    large_time = _best_update_time(large)
    assert large_time <= small_time * 80 + 0.02
    small_final = _best_final_time(small)
    large_final = _best_final_time(large)
    assert large_final <= small_final * 40 + 0.005
    init_small = _best_init_final_cycle_time(500)
    init_large = _best_init_final_cycle_time(5000)
    assert init_large <= init_small * 40 + 0.005
