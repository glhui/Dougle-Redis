"""Contract tests for util/siphash (specs/siphash.md, MOD-01..MOD-25)."""

import ctypes
import gc
import os
import random
import time

import pytest

MASK64 = 0xFFFFFFFFFFFFFFFF

LIB_ENV = "DOUGLE_TEST_LIB"
_UNIT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_UNIT_DIR))
DEFAULT_LIB = os.path.join(_REPO_ROOT, "build", "libdougle_test.so")

KSTD = bytes(range(16))
KB = b"1234567812345678"
KUP = b"ABCDEFGHIJKLMNOP"

GOLDEN = (
    (b"", KSTD, 0xCEA28B51565C12E2),
    (b"\x00", KSTD, 0x94AAF38C34CE7BA6),
    (bytes(range(8)), KSTD, 0x606845B4D093AF74),
    (bytes(range(9)), KSTD, 0xE304E78271C74A56),
    (bytes(range(15)), KSTD, 0xEC8F61BC1C8966A6),
    (bytes(range(16)), KSTD, 0x1311F4DFE747A751),
    (bytes((0x61, 0x00, 0x62)), KSTD, 0xD7437ECAEC0CA996),
    (b"hello world", KB, 0x89CB5E38DAE0F000),
    (b"HELLO world", KB, 0x43EF12F6E85055DC),
    (b"hello world", KSTD, 0xB91B8E97A1658E27),
    (b"12345678", KB, 0x78CC62C50B80D386),
)


def _lib_path():
    override = os.environ.get(LIB_ENV)
    if override:
        return override
    return DEFAULT_LIB


LIB_PATH = _lib_path()
if not os.path.exists(LIB_PATH):
    if os.environ.get(LIB_ENV):
        raise FileNotFoundError(f"{LIB_ENV} path does not exist: {LIB_PATH}")
    pytest.skip("siphash test library not available", allow_module_level=True)

LIB = ctypes.CDLL(LIB_PATH)
_MISSING = [name for name in ("siphash", "siphash_nocase") if not hasattr(LIB, name)]
for _name in ("siphash", "siphash_nocase"):
    if hasattr(LIB, _name):
        _fn = getattr(LIB, _name)
        _fn.argtypes = (
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_ubyte),
        )
        _fn.restype = ctypes.c_uint64

_ZMALLOC_USED_MEMORY = getattr(LIB, "zmalloc_used_memory", None)
if _ZMALLOC_USED_MEMORY is not None:
    _ZMALLOC_USED_MEMORY.argtypes = []
    _ZMALLOC_USED_MEMORY.restype = ctypes.c_size_t


@pytest.fixture(autouse=True)
def _symbol_guard():
    if _MISSING:
        pytest.fail("libdougle_test.so missing siphash symbols: " + ", ".join(_MISSING))


def _buf(data):
    if data:
        return (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return None


def siphash(data, key):
    return LIB.siphash(_buf(data), len(data), _buf(key))


def siphash_nocase(data, key):
    return LIB.siphash_nocase(_buf(data), len(data), _buf(key))


def _rotl64(x, b):
    return ((x << b) | (x >> (64 - b))) & MASK64


def _sipround(v0, v1, v2, v3):
    v0 = (v0 + v1) & MASK64
    v1 = _rotl64(v1, 13) ^ v0
    v0 = _rotl64(v0, 32)
    v2 = (v2 + v3) & MASK64
    v3 = _rotl64(v3, 16) ^ v2
    v0 = (v0 + v3) & MASK64
    v3 = _rotl64(v3, 21) ^ v0
    v2 = (v2 + v1) & MASK64
    v1 = _rotl64(v1, 17) ^ v2
    v2 = _rotl64(v2, 32)
    return v0, v1, v2, v3


def siphash_ref(data, key):
    # SipHash-1-2 exactly as the contract's golden values pin it: one round per
    # 8-byte block, then v3^=b, one round, v0^=b, v2^=0xff, two final rounds.
    k0 = int.from_bytes(key[:8], "little")
    k1 = int.from_bytes(key[8:16], "little")
    v0 = 0x736F6D6570736575 ^ k0
    v1 = 0x646F72616E646F6D ^ k1
    v2 = 0x6C7967656E657261 ^ k0
    v3 = 0x7465646279746573 ^ k1
    offset = 0
    while offset + 8 <= len(data):
        m = int.from_bytes(data[offset : offset + 8], "little")
        v3 ^= m
        v0, v1, v2, v3 = _sipround(v0, v1, v2, v3)
        v0 ^= m
        offset += 8
    b = (len(data) << 56) & MASK64
    for i in range(len(data) & 7):
        b |= data[offset + i] << (8 * i)
    v3 ^= b
    v0, v1, v2, v3 = _sipround(v0, v1, v2, v3)
    v0 ^= b
    v2 ^= 0xFF
    v0, v1, v2, v3 = _sipround(v0, v1, v2, v3)
    v0, v1, v2, v3 = _sipround(v0, v1, v2, v3)
    return v0 ^ v1 ^ v2 ^ v3


def fold_case(data):
    return bytes(byte + 0x20 if 0x41 <= byte <= 0x5A else byte for byte in data)


def siphash_nocase_ref(data, key):
    return siphash_ref(fold_case(data), key)


def rss_kib():
    with open("/proc/self/status", encoding="ascii") as status:
        for line in status:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise OSError("VmRSS entry not found in /proc/self/status")


def test_oracle_matches_contract_vectors():
    for data, key, expected in GOLDEN:
        assert siphash_ref(data, key) == expected


def test_mod01_pure_function_without_cross_call_state():
    corpus = (
        (b"", KSTD),
        (b"hello world", KB),
        (bytes(range(9)), KSTD),
        (b"\x00" * 7, KUP),
    )
    for data, key in corpus:
        results = {siphash(data, key) for _ in range(5)}
        assert len(results) == 1
        results = {siphash_nocase(data, key) for _ in range(5)}
        assert len(results) == 1
    first = siphash(b"hello world", KB)
    siphash(b"HELLO world", KB)
    siphash_nocase(b"HELLO world", KB)
    siphash(bytes(range(256)), bytes(16))
    siphash_nocase(b"a\x00b", KSTD)
    assert siphash(b"hello world", KB) == first
    assert first == siphash_ref(b"hello world", KB)


def test_mod02_in_and_key_buffers_are_read_only():
    data = bytearray(range(256))
    data[100] = 0x00
    key = bytearray(range(16))
    in_buf = (ctypes.c_ubyte * len(data)).from_buffer(data)
    key_buf = (ctypes.c_ubyte * len(key)).from_buffer(key)
    data_snapshot = bytes(data)
    key_snapshot = bytes(key)
    LIB.siphash(in_buf, len(data), key_buf)
    LIB.siphash_nocase(in_buf, len(data), key_buf)
    assert bytes(data) == data_snapshot
    assert bytes(key) == key_snapshot


def test_mod02_no_pointer_retention_or_address_dependence():
    data = bytes(range(64))
    expected = siphash(data, KSTD)
    separate = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    assert LIB.siphash(separate, len(data), _buf(KSTD)) == expected
    for _ in range(3):
        temp = (ctypes.c_ubyte * 32).from_buffer_copy(bytes(range(32)))
        value = LIB.siphash(temp, 32, _buf(KSTD))
        del temp
        gc.collect()
        fresh = (ctypes.c_ubyte * 32).from_buffer_copy(bytes(range(32)))
        assert LIB.siphash(fresh, 32, _buf(KSTD)) == value


def test_mod03_all_sixteen_key_bytes_participate():
    base = siphash(b"", KSTD)
    for pos in range(16):
        key = bytearray(KSTD)
        key[pos] ^= 0x01
        key = bytes(key)
        value = siphash(b"", key)
        assert value == siphash_ref(b"", key)
        assert value != base
    keys = (KSTD, KB, KUP, bytes(16), b"\xff" * 16)
    values = [siphash(b"", key) for key in keys]
    assert len(set(values)) == len(keys)
    for key, value in zip(keys, values, strict=True):
        assert value == siphash_ref(b"", key)


def test_mod03_key_halves_use_little_endian_assembly():
    data = bytes((i * 37 + 5) & 0xFF for i in range(23))
    first_half = bytes(range(0x80, 0x88)) + KSTD[8:]
    second_half = KSTD[:8] + bytes(range(0x80, 0x88))
    for key in (first_half, second_half):
        value = siphash(data, key)
        assert value == siphash_ref(data, key)
        assert value != siphash(data, KSTD)
    half_reversed = bytes(reversed(KSTD[:8])) + bytes(reversed(KSTD[8:]))
    value = siphash(b"", half_reversed)
    assert value == siphash_ref(b"", half_reversed)
    assert value != siphash(b"", KSTD)


def test_mod04_binary_safety_and_length_participation():
    nul_heavy = bytes(0x00 if index % 3 == 0 else (index * 7) & 0xFF for index in range(512))
    corpus = (bytes(range(256)), nul_heavy, b"a\x00b", b"\x00", b"\x00" * 9)
    for data in corpus:
        assert siphash(data, KSTD) == siphash_ref(data, KSTD)
    prefixed = (b"ab", b"ab\x00", b"ab\x00\x00")
    values = {siphash(data, KSTD) for data in prefixed}
    assert len(values) == len(prefixed)
    zero_runs = {siphash(b"\x00" * length, KSTD) for length in range(5)}
    assert len(zero_runs) == 5
    assert siphash(b"a\x00b", KSTD) != siphash(b"a\x00c", KSTD)
    assert siphash(b"\x00" * 9, KSTD) != siphash(b"\x00" * 100, KSTD)


def test_mod05_nocase_folds_only_ascii_uppercase():
    for byte in range(256):
        raw = bytes((byte,))
        value = siphash_nocase(raw, KSTD)
        assert value == siphash_nocase_ref(raw, KSTD)
        if 0x41 <= byte <= 0x5A:
            assert value == siphash(bytes((byte + 0x20,)), KSTD)
            assert value != siphash(raw, KSTD)
        else:
            assert value == siphash(raw, KSTD)


def test_mod05_nocase_does_not_fold_the_key():
    data = b"1234"
    assert siphash_nocase(data, KUP) == siphash(data, KUP)
    assert siphash_nocase(data, KUP) == siphash_ref(data, KUP)
    assert siphash(data, KUP) != siphash(data, fold_case(KUP))
    assert siphash(b"", KUP) == siphash_ref(b"", KUP)
    assert siphash_nocase(b"", KUP) == siphash(b"", KUP)


def test_mod05_nocase_mixed_case_inputs():
    expected = siphash_ref(b"hello world", KB)
    for text in (b"hello world", b"HELLO world", b"HeLLo WORld", b"hElLo wOrLd"):
        assert siphash_nocase(text, KB) == expected
    assert siphash_nocase(b"HELLO WORLD", KB) == expected
    probe = b"he!llo[world}"
    assert siphash_nocase(probe, KSTD) == siphash(probe, KSTD)


def test_mod06_zero_length_accepts_null_input():
    probe = (ctypes.c_ubyte * 8).from_buffer_copy(b"12345678")
    for key in (KSTD, KB, KUP):
        key_buf = _buf(key)
        via_null = LIB.siphash(None, 0, key_buf)
        via_pointer = LIB.siphash(probe, 0, key_buf)
        assert via_null == via_pointer
        assert via_null == siphash_ref(b"", key)
        nocase_null = LIB.siphash_nocase(None, 0, key_buf)
        nocase_pointer = LIB.siphash_nocase(probe, 0, key_buf)
        assert nocase_null == nocase_pointer == via_null
    assert LIB.siphash(None, 0, _buf(KSTD)) == 0xCEA28B51565C12E2


def test_mod08_nocase_equals_plain_for_empty_input():
    for key in (KSTD, KB, KUP, bytes(16), b"\xff" * 16):
        expected = siphash_ref(b"", key)
        assert siphash_nocase(b"", key) == expected
        assert siphash(b"", key) == expected
        key_buf = _buf(key)
        assert LIB.siphash_nocase(None, 0, key_buf) == LIB.siphash(None, 0, key_buf)


def test_mod09_empty_input_kstd():
    assert siphash(b"", KSTD) == 0xCEA28B51565C12E2
    assert LIB.siphash(None, 0, _buf(KSTD)) == 0xCEA28B51565C12E2


def test_mod10_single_zero_byte_kstd():
    assert siphash(b"\x00", KSTD) == 0x94AAF38C34CE7BA6


def test_mod11_one_full_block_kstd():
    assert siphash(bytes(range(8)), KSTD) == 0x606845B4D093AF74


def test_mod12_block_plus_one_byte_tail_kstd():
    assert siphash(bytes(range(9)), KSTD) == 0xE304E78271C74A56


def test_mod13_block_plus_seven_byte_tail_kstd():
    assert siphash(bytes(range(15)), KSTD) == 0xEC8F61BC1C8966A6


def test_mod14_two_full_blocks_kstd():
    assert siphash(bytes(range(16)), KSTD) == 0x1311F4DFE747A751


def test_mod15_embedded_nul_input_kstd():
    assert siphash(bytes((0x61, 0x00, 0x62)), KSTD) == 0xD7437ECAEC0CA996


def test_mod16_hello_world_kb():
    assert siphash(b"hello world", KB) == 0x89CB5E38DAE0F000


def test_mod17_nocase_case_insensitive_hello_world():
    expected = 0x89CB5E38DAE0F000
    assert siphash_nocase(b"hello world", KB) == expected
    assert siphash_nocase(b"HELLO world", KB) == expected


def test_mod18_plain_hash_is_case_sensitive():
    value = siphash(b"HELLO world", KB)
    assert value == 0x43EF12F6E85055DC
    assert value != siphash(b"hello world", KB)


def test_mod19_same_input_different_key():
    value = siphash(b"hello world", KSTD)
    assert value == 0xB91B8E97A1658E27
    assert value != siphash(b"hello world", KB)


def test_mod20_functions_agree_without_uppercase():
    assert siphash(b"12345678", KB) == 0x78CC62C50B80D386
    assert siphash_nocase(b"12345678", KB) == 0x78CC62C50B80D386


def test_mod21_no_heap_allocation_or_growth():
    buffers = [
        (ctypes.c_ubyte * size).from_buffer_copy(os.urandom(size))
        for size in (1 << 20, 1 << 23, 1 << 25)
    ]
    key_buf = _buf(KSTD)
    if _ZMALLOC_USED_MEMORY is not None:
        before = _ZMALLOC_USED_MEMORY()
        for buf in buffers:
            for _ in range(4):
                LIB.siphash(buf, len(buf), key_buf)
                LIB.siphash_nocase(buf, len(buf), key_buf)
        assert _ZMALLOC_USED_MEMORY() == before
    if os.path.exists("/proc/self/status"):
        gc.collect()
        baseline = rss_kib()
        for buf in buffers:
            for _ in range(4):
                LIB.siphash(buf, len(buf), key_buf)
                LIB.siphash_nocase(buf, len(buf), key_buf)
        gc.collect()
        assert rss_kib() - baseline < 8192


def best_call_time(buf, size, repeats=3):
    best = None
    for _ in range(repeats):
        start = time.perf_counter()
        LIB.siphash(buf, size, _buf(KSTD))
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


def test_mod22_time_grows_linearly_with_length():
    buf = (ctypes.c_ubyte * (1 << 23)).from_buffer_copy(os.urandom(1 << 23))
    LIB.siphash(buf, 1 << 20, _buf(KSTD))
    small = best_call_time(buf, 1 << 20)
    large = best_call_time(buf, 1 << 23)
    assert 3.0 <= large / small <= 24.0


def test_mod23_no_failure_path_always_returns_uint64():
    rng = random.Random(0x23C)
    keys = (
        KSTD,
        KB,
        KUP,
        bytes(16),
        b"\xff" * 16,
        bytes(rng.randrange(256) for _ in range(16)),
    )
    lengths = list(range(18)) + [23, 31, 32, 63, 64, 100, 127, 128, 255, 256, 1000]
    for length in lengths:
        data = bytes(rng.randrange(256) for _ in range(length))
        for key in keys:
            value = siphash(data, key)
            assert isinstance(value, int)
            assert 0 <= value <= MASK64
            assert value == siphash_ref(data, key)
            folded = siphash_nocase(data, key)
            assert isinstance(folded, int)
            assert 0 <= folded <= MASK64
            assert folded == siphash_nocase_ref(data, key)


def test_mod24_values_match_explicit_little_endian_reference():
    # The reference assembles key and message words little-endian by hand; the
    # contract's golden values pin that assembly, so agreement here is the
    # canonical host-independent result, not an artifact of the host's order.
    rng = random.Random(0x24D)
    for _ in range(24):
        data = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 48)))
        key = bytes(rng.randrange(256) for _ in range(16))
        assert siphash(data, key) == siphash_ref(data, key)
        assert siphash_nocase(data, key) == siphash_nocase_ref(data, key)
    assert siphash(b"", KSTD) == 0xCEA28B51565C12E2
    assert siphash(bytes(range(8)), KSTD) == 0x606845B4D093AF74


def _elf64_defined_dynamic_symbols(path):
    # Minimal ELF64 little-endian .dynsym walk: section headers, then symbol
    # tables of type SHT_DYNSYM (11), keeping entries with st_shndx != 0.
    try:
        with open(path, "rb") as fh:
            blob = fh.read()
    except OSError:
        return None
    if len(blob) < 64 or blob[:4] != b"\x7fELF" or blob[4] != 2 or blob[5] != 1:
        return None
    e_shoff = int.from_bytes(blob[0x28:0x30], "little")
    e_shentsize = int.from_bytes(blob[0x3A:0x3C], "little")
    e_shnum = int.from_bytes(blob[0x3C:0x3E], "little")
    if e_shoff == 0 or e_shentsize < 64 or e_shnum == 0:
        return None
    sections = []
    for index in range(e_shnum):
        base = e_shoff + index * e_shentsize
        if base + 64 > len(blob):
            return None
        sections.append(
            (
                int.from_bytes(blob[base + 4 : base + 8], "little"),
                int.from_bytes(blob[base + 0x18 : base + 0x20], "little"),
                int.from_bytes(blob[base + 0x20 : base + 0x28], "little"),
                int.from_bytes(blob[base + 0x28 : base + 0x2C], "little"),
            )
        )
    names = set()
    for sh_type, sh_offset, sh_size, sh_link in sections:
        if sh_type != 11:
            continue
        if sh_link >= len(sections):
            return None
        str_offset = sections[sh_link][1]
        for entry in range(sh_size // 24):
            sym = blob[sh_offset + entry * 24 : sh_offset + entry * 24 + 24]
            if len(sym) < 24:
                return None
            if int.from_bytes(sym[6:8], "little") == 0:
                continue
            start = str_offset + int.from_bytes(sym[0:4], "little")
            if start >= len(blob):
                continue
            end = blob.find(b"\x00", start)
            if end < 0:
                end = len(blob)
            names.add(blob[start:end].decode("ascii", "replace"))
    return names


def test_mod25_only_siphash_and_nocase_are_public():
    assert hasattr(LIB, "siphash")
    assert hasattr(LIB, "siphash_nocase")
    symbols = _elf64_defined_dynamic_symbols(LIB_PATH)
    if symbols is None:
        pytest.skip("cannot enumerate dynamic symbols of the test library")
    exported = sorted(name for name in symbols if name.startswith("siphash"))
    assert exported == ["siphash", "siphash_nocase"]
