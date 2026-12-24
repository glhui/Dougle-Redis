"""Contract tests for util/crc64 (specs/crc64.md, MOD-01..MOD-17)."""

import ctypes
import gc
import os
import random
import time

import pytest

MASK64 = 0xFFFFFFFFFFFFFFFF

# specs/crc64.md states the Jones polynomial 0xad93d23594c935a9 in normal
# (MSB-first) form with Reflected In/Out; this LSB-first reference oracle uses
# the mathematically equivalent 64-bit bit-reversal of that constant.
POLY_REFLECTED = 0x95AC9329AC4BC9B5

LIB_ENV = "DOUGLE_TEST_LIB"
_UNIT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_UNIT_DIR))
DEFAULT_LIB = os.path.join(_REPO_ROOT, "build", "libdougle_test.so")

SEEDS = (0, 1, 0x0123456789ABCDEF, 0xDEADBEEFCAFEBABE, MASK64)


def _lib_path():
    override = os.environ.get(LIB_ENV)
    if override:
        return override
    return DEFAULT_LIB


LIB_PATH = _lib_path()
if not os.path.exists(LIB_PATH):
    if os.environ.get(LIB_ENV):
        raise FileNotFoundError(f"{LIB_ENV} path does not exist: {LIB_PATH}")
    pytest.skip("crc64 test library not available", allow_module_level=True)

CRC64 = ctypes.CDLL(LIB_PATH)
CRC64.crc64.restype = ctypes.c_uint64
CRC64.crc64.argtypes = (
    ctypes.c_uint64,
    ctypes.POINTER(ctypes.c_ubyte),
    ctypes.c_uint64,
)


def crc64(crc, data):
    if data:
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    else:
        buf = None
    return CRC64.crc64(crc & MASK64, buf, len(data))


def crc64_ref(crc, data):
    crc &= MASK64
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ POLY_REFLECTED
            else:
                crc >>= 1
    return crc


def fold_chunks(chunks):
    crc = 0
    for chunk in chunks:
        crc = crc64(crc, chunk)
    return crc


def random_bytes(seed, size):
    rng = random.Random(seed)
    return bytes(rng.randrange(256) for _ in range(size))


def rss_kib():
    with open("/proc/self/status", encoding="ascii") as status:
        for line in status:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise OSError("VmRSS entry not found in /proc/self/status")


def best_call_time(buf, size, repeats=3):
    best = None
    for _ in range(repeats):
        start = time.perf_counter()
        CRC64.crc64(0, buf, size)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


def test_oracle_matches_contract_vectors():
    assert crc64_ref(0, b"123456789") == 0xE9C6D914C4B8D9CA
    assert crc64_ref(0, b"abc") == 0x4431BB39B27363A7
    assert crc64_ref(0, bytes((0x61, 0x00, 0x62))) == 0x32E5E4B95CB3E67B
    assert crc64_ref(0x0123456789ABCDEF, b"abc") == 0x51B1A1D08ABBAFF6
    assert crc64_ref(crc64_ref(0, b"12345"), b"6789") == 0xE9C6D914C4B8D9CA


def test_mod01_pure_function_without_cross_call_state():
    data = random_bytes(0x101, 128)
    for crc in (0, 0x1234567890ABCDEF):
        results = {crc64(crc, data) for _ in range(5)}
        assert len(results) == 1
    first = crc64(0, data)
    crc64(0, b"123456789")
    crc64(first, data[:16])
    crc64(0, bytes(64))
    assert crc64(0, data) == first
    assert crc64(0, bytes(data)) == first


def test_mod02_input_bytes_are_read_only():
    data = bytearray(random_bytes(0x202, 300))
    data[150] = 0x00
    snapshot = bytes(data)
    for crc in SEEDS:
        crc64(crc, data)
    assert bytes(data) == snapshot


def test_mod03_seed_is_used_verbatim():
    data = random_bytes(0x303, 64)
    for crc in SEEDS:
        assert crc64(crc, data) == crc64_ref(crc, data)


def test_mod04_zero_length_returns_crc():
    probe = (ctypes.c_ubyte * 9).from_buffer_copy(b"123456789")
    for crc in SEEDS:
        assert crc64(crc, b"") == crc
        assert CRC64.crc64(crc, probe, 0) == crc


def test_mod05_whole_input_crc_value():
    corpus = (
        b"",
        b"a",
        b"abc",
        b"123456789",
        bytes(16),
        bytes(range(256)),
        random_bytes(0x404, 1024),
    )
    for data in corpus:
        assert crc64(0, data) == crc64_ref(0, data)


def test_mod06_incremental_concatenation_equivalence():
    payloads = (
        b"",
        b"123456789",
        b"abc",
        bytes(range(256)),
        random_bytes(0x606, 1024),
    )
    for data in payloads:
        whole = crc64(0, data)
        for cut in range(len(data) + 1):
            assert fold_chunks((data[:cut], data[cut:])) == whole
    data = b"123456789"
    whole = crc64(0, data)
    for i in range(len(data) + 1):
        for j in range(i, len(data) + 1):
            assert fold_chunks((data[:i], data[i:j], data[j:])) == whole
    data = random_bytes(0x608, 2048)
    whole = crc64(0, data)
    rng = random.Random(0x607)
    cuts = sorted(rng.randrange(len(data) + 1) for _ in range(12))
    chunks = []
    start = 0
    for stop in cuts:
        chunks.append(data[start:stop])
        start = stop
    chunks.append(data[start:])
    assert fold_chunks(chunks) == whole


def test_mod07_binary_safety():
    assert crc64(0, bytes((0x61, 0x00, 0x62))) == 0x32E5E4B95CB3E67B
    all_bytes = bytes(range(256))
    assert crc64(0, all_bytes) == crc64_ref(0, all_bytes)
    nul_heavy = bytes(0x00 if index % 3 == 0 else (index * 7) & 0xFF for index in range(512))
    assert crc64(0, nul_heavy) == crc64_ref(0, nul_heavy)
    assert crc64(0, bytes(8)) == crc64_ref(0, bytes(8))
    assert crc64(0, bytes((0x00, 0x31))) == crc64_ref(0, bytes((0x00, 0x31)))


def test_mod08_check_value_123456789():
    assert crc64(0, b"123456789") == 0xE9C6D914C4B8D9CA


def test_mod09_check_value_abc():
    assert crc64(0, b"abc") == 0x4431BB39B27363A7


def test_mod10_check_value_embedded_nul():
    assert crc64(0, bytes((0x61, 0x00, 0x62))) == 0x32E5E4B95CB3E67B


def test_mod11_check_value_nonzero_seed():
    assert crc64(0x0123456789ABCDEF, b"abc") == 0x51B1A1D08ABBAFF6


def test_mod12_incremental_check_value():
    crc = crc64(0, b"12345")
    assert crc64(crc, b"6789") == 0xE9C6D914C4B8D9CA


@pytest.mark.skipif(not os.path.exists("/proc/self/status"), reason="requires /proc")
def test_mod13_no_retained_heap_growth():
    buffers = []
    for size in (1 << 20, 1 << 23, 1 << 25):
        buffers.append((ctypes.c_ubyte * size).from_buffer_copy(os.urandom(size)))
    gc.collect()
    baseline = rss_kib()
    for buf in buffers:
        for _ in range(4):
            CRC64.crc64(0, buf, len(buf))
    gc.collect()
    assert rss_kib() - baseline < 8192


def test_mod14_time_grows_linearly_with_length():
    buf = (ctypes.c_ubyte * (1 << 23)).from_buffer_copy(os.urandom(1 << 23))
    CRC64.crc64(0, buf, 1 << 20)
    small = best_call_time(buf, 1 << 20)
    large = best_call_time(buf, 1 << 23)
    assert 3.0 <= large / small <= 24.0


def test_mod15_no_failure_path_legal_inputs():
    cases = [
        (0, b""),
        (0, b"a"),
        (0, bytes(range(256))),
        (MASK64, random_bytes(0xF15, 4096)),
        (0x0123456789ABCDEF, b"abc"),
    ]
    for crc, data in cases:
        result = crc64(crc, data)
        assert isinstance(result, int)
        assert 0 <= result <= MASK64
    assert 0 <= CRC64.crc64(MASK64, None, 0) <= MASK64


def test_mod16_zero_length_null_pointer():
    for crc in SEEDS:
        assert CRC64.crc64(crc, None, 0) == crc
