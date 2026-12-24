"""Contract tests for util/endianconv (specs/endianconv.md, MOD-01..MOD-33)."""

import ctypes
import gc
import os
import random
import subprocess
import sys

import pytest

MASK16 = 0xFFFF
MASK32 = 0xFFFFFFFF
MASK64 = 0xFFFFFFFFFFFFFFFF
HOST = sys.byteorder
PROBE_SEED = 0x1EC0

LIB_ENV = "DOUGLE_TEST_LIB"
_UNIT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_UNIT_DIR))
DEFAULT_LIB = os.path.join(_REPO_ROOT, "build", "libdougle_test.so")
PROBE_SRC = os.path.join(_UNIT_DIR, "endianconv_probe.c")
SRC_DIR = os.path.join(_REPO_ROOT, "src")


def _lib_path():
    override = os.environ.get(LIB_ENV)
    if override:
        return override
    return DEFAULT_LIB


LIB_PATH = _lib_path()
if not os.path.exists(LIB_PATH):
    if os.environ.get(LIB_ENV):
        raise FileNotFoundError(f"{LIB_ENV} path does not exist: {LIB_PATH}")
    pytest.skip("endianconv test library not available", allow_module_level=True)

EC = ctypes.CDLL(LIB_PATH)
EC.memrev16.argtypes = (ctypes.POINTER(ctypes.c_ubyte),)
EC.memrev16.restype = None
EC.memrev32.argtypes = (ctypes.POINTER(ctypes.c_ubyte),)
EC.memrev32.restype = None
EC.memrev64.argtypes = (ctypes.POINTER(ctypes.c_ubyte),)
EC.memrev64.restype = None
EC.intrev16.argtypes = (ctypes.c_uint16,)
EC.intrev16.restype = ctypes.c_uint16
EC.intrev32.argtypes = (ctypes.c_uint32,)
EC.intrev32.restype = ctypes.c_uint32
EC.intrev64.argtypes = (ctypes.c_uint64,)
EC.intrev64.restype = ctypes.c_uint64

MEMREV_BY_LEN = {2: EC.memrev16, 4: EC.memrev32, 8: EC.memrev64}


class ProbeRun:
    def __init__(self, exe, stdout, rows):
        self.exe = exe
        self.stdout = stdout
        self.rows = rows


def make_buf(data):
    return (ctypes.c_ubyte * len(data)).from_buffer_copy(data)


def memrev_apply(n, data):
    buf = make_buf(data)
    MEMREV_BY_LEN[n](buf)
    return bytes(buf)


def random_bytes(seed, size):
    rng = random.Random(seed)
    return bytes(rng.randrange(256) for _ in range(size))


def rss_kib():
    with open("/proc/self/status", encoding="ascii") as status:
        for line in status:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise OSError("VmRSS entry not found in /proc/self/status")


def _build_probe(out_dir):
    exe = os.path.join(out_dir, "endianconv_probe")
    cmd = [
        "cc",
        "-std=c11",
        "-Wall",
        "-W",
        "-O1",
        "-g",
        "-I" + SRC_DIR,
        "-o",
        exe,
        PROBE_SRC,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return exe


def _run_probe(exe, seed):
    return subprocess.run([exe, str(seed)], capture_output=True, text=True, timeout=120)


def _parse_rows(stdout):
    rows = {}
    for line in stdout.splitlines():
        parts = line.split()
        if parts:
            rows.setdefault(parts[0], []).append(tuple(parts[1:]))
    return rows


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    exe = _build_probe(str(tmp_path_factory.mktemp("endianconv")))
    res = _run_probe(exe, PROBE_SEED)
    assert res.returncode == 0, res.stderr
    rows = _parse_rows(res.stdout)
    assert rows["hostendian"] == [(HOST,)]
    return ProbeRun(exe, res.stdout, rows)


def test_mod01_memrev16_swaps_bytes():
    corpus = (b"\x12\x34", b"\x00\xff", b"\xff\x00", b"\xab\xba", random_bytes(0x101, 2))
    for data in corpus:
        out = memrev_apply(2, data)
        assert out[0] == data[1]
        assert out[1] == data[0]
        assert out == data[::-1]


def test_mod02_memrev32_swaps_pairs():
    corpus = (
        b"\x12\x34\x56\x78",
        b"\x00\x00\x00\x00",
        b"\xff\x00\x11\x00",
        random_bytes(0x102, 4),
    )
    for data in corpus:
        out = memrev_apply(4, data)
        assert (out[0], out[1], out[2], out[3]) == (data[3], data[2], data[1], data[0])


def test_mod03_memrev64_full_reverse():
    corpus = (
        b"\x01\x23\x45\x67\x89\xab\xcd\xef",
        bytes(8),
        b"\xff" * 8,
        random_bytes(0x103, 8),
    )
    for data in corpus:
        assert memrev_apply(8, data) == data[::-1]


def test_mod04_memrev_limited_to_n_bytes():
    guard = bytes((0xA5, 0x5A)) * 8
    offset = len(guard)
    for n in (2, 4, 8):
        payload = random_bytes(0x104 + n, n)
        data = guard + payload + guard
        buf = make_buf(data)
        ptr = ctypes.cast(ctypes.byref(buf, offset), ctypes.POINTER(ctypes.c_ubyte))
        MEMREV_BY_LEN[n](ptr)
        out = bytes(buf)
        assert out[:offset] == guard
        assert out[offset : offset + n] == payload[::-1]
        assert out[offset + n :] == guard


def test_mod05_memrev_double_apply_restores():
    for n in (2, 4, 8):
        data = random_bytes(0x105 + n, n + 16)
        buf = make_buf(data)
        MEMREV_BY_LEN[n](buf)
        MEMREV_BY_LEN[n](buf)
        assert bytes(buf) == data


def test_mod06_intrev16_golden():
    assert EC.intrev16(0x1234) == 0x3412
    assert EC.intrev16(0xFF00) == 0x00FF
    assert EC.intrev16(0) == 0
    assert EC.intrev16(MASK16) == MASK16


def test_mod07_intrev32_golden():
    assert EC.intrev32(0x12345678) == 0x78563412
    assert EC.intrev32(0x000000FF) == 0xFF000000
    assert EC.intrev32(0) == 0
    assert EC.intrev32(MASK32) == MASK32


def test_mod08_intrev64_golden():
    assert EC.intrev64(0x0123456789ABCDEF) == 0xEFCDAB8967452301
    assert EC.intrev64(0x00000000000000FF) == 0xFF00000000000000
    assert EC.intrev64(0) == 0
    assert EC.intrev64(MASK64) == MASK64


def test_mod09_intrev_pure_without_state():
    v16, v32, v64 = 0xABCD, 0xDEADBEEF, 0xFEDCBA9876543210
    first = (EC.intrev16(v16), EC.intrev32(v32), EC.intrev64(v64))
    for _ in range(8):
        assert (EC.intrev16(v16), EC.intrev32(v32), EC.intrev64(v64)) == first
    scratch = make_buf(bytes(range(16)))
    EC.memrev64(scratch)
    EC.memrev16(scratch)
    EC.intrev32(0)
    assert (EC.intrev16(v16), EC.intrev32(v32), EC.intrev64(v64)) == first
    assert (v16, v32, v64) == (0xABCD, 0xDEADBEEF, 0xFEDCBA9876543210)


def test_mod10_intrev_involution():
    rng = random.Random(0x10A)
    for _ in range(64):
        v16 = rng.randrange(1 << 16)
        v32 = rng.randrange(1 << 32)
        v64 = rng.getrandbits(64)
        assert EC.intrev16(EC.intrev16(v16)) == v16
        assert EC.intrev32(EC.intrev32(v32)) == v32
        assert EC.intrev64(EC.intrev64(v64)) == v64
    for v in (0, 1, MASK16, 0x00FF, 0xFF00):
        assert EC.intrev16(EC.intrev16(v)) == v


def test_mod11_arbitrary_bit_patterns():
    for data in (
        bytes(2),
        b"\xff" * 2,
        bytes(4),
        b"\xff" * 4,
        bytes(8),
        b"\xff" * 8,
        b"\x00\xff\x00\xff",
    ):
        assert memrev_apply(len(data), data) == data[::-1]
    nul_heavy = bytes(0x00 if i % 2 == 0 else (i * 31) & 0xFF for i in range(8))
    assert memrev_apply(8, nul_heavy) == nul_heavy[::-1]
    assert EC.intrev16(0x0000) == 0x0000
    assert EC.intrev16(0xFFFF) == 0xFFFF
    assert EC.intrev64(0) == 0
    assert EC.intrev64(MASK64) == MASK64


def test_mod12_unaligned_addresses():
    data = random_bytes(0x10C, 24)
    for offset in (1, 3, 5, 7, 9):
        for n in (2, 4, 8):
            buf = make_buf(data)
            ptr = ctypes.cast(ctypes.byref(buf, offset), ctypes.POINTER(ctypes.c_ubyte))
            MEMREV_BY_LEN[n](ptr)
            out = bytes(buf)
            assert out[:offset] == data[:offset]
            assert out[offset : offset + n] == data[offset : offset + n][::-1]
            assert out[offset + n :] == data[offset + n :]


def test_mod13_no_failure_path_legal_inputs():
    for v in (0, 1, 0x1234, MASK16):
        out = EC.intrev16(v)
        assert isinstance(out, int)
        assert 0 <= out <= MASK16
    for v in (0, 1, 0x12345678, MASK32):
        out = EC.intrev32(v)
        assert isinstance(out, int)
        assert 0 <= out <= MASK32
    for v in (0, 1, 0x0123456789ABCDEF, MASK64):
        out = EC.intrev64(v)
        assert isinstance(out, int)
        assert 0 <= out <= MASK64
    data = random_bytes(0x10D, 8)
    assert memrev_apply(8, data) == data[::-1]


@pytest.mark.skipif(not os.path.exists("/proc/self/status"), reason="requires /proc")
def test_mod14_no_heap_retention():
    buf = make_buf(bytes(range(8)))
    gc.collect()
    baseline = rss_kib()
    for _ in range(1 << 16):
        EC.memrev64(buf)
        EC.intrev64(0x0123456789ABCDEF)
        EC.memrev16(buf)
        EC.intrev16(0x1234)
    gc.collect()
    assert rss_kib() - baseline < 8192


def test_mod15_constant_access_profile():
    data = random_bytes(0x10F, 8)
    outcomes = {memrev_apply(8, data) for _ in range(16)}
    assert len(outcomes) == 1
    EC.memrev16(make_buf(b"\x01\x02"))
    EC.intrev64(0)
    outcomes.add(memrev_apply(8, data))
    assert len(outcomes) == 1
    v = 0x0F0E0D0C0B0A0908
    assert {EC.intrev64(v) for _ in range(16)} == {EC.intrev64(v)}


def test_mod17_le_be_interpretation(probe):
    for in_hex, out in probe.rows["le16"]:
        assert int.from_bytes(bytes.fromhex(in_hex), "little") == int(out)
    for in_hex, out in probe.rows["le32"]:
        assert int.from_bytes(bytes.fromhex(in_hex), "little") == int(out)
    for in_hex, out in probe.rows["le64"]:
        assert int.from_bytes(bytes.fromhex(in_hex), "little") == int(out)
    for in_hex, out in probe.rows["be64load"]:
        assert int.from_bytes(bytes.fromhex(in_hex), "big") == int(out)
    for in_hex, out_hex in probe.rows["be64store"]:
        assert bytes.fromhex(out_hex) == int(in_hex, 16).to_bytes(8, "big")


def test_mod18_output_depends_only_on_input(probe):
    again = _run_probe(probe.exe, PROBE_SEED)
    assert again.returncode == 0, again.stderr
    assert again.stdout == probe.stdout


def test_mod19_le16_golden(probe):
    assert ("3412", str(0x1234)) in probe.rows["le16"]


def test_mod20_le32_golden(probe):
    assert ("78563412", str(0x12345678)) in probe.rows["le32"]


def test_mod21_le64_golden(probe):
    assert ("efcdab8967452301", str(0x0123456789ABCDEF)) in probe.rows["le64"]


def test_mod22_be64_load_golden(probe):
    assert ("0123456789abcdef", str(0x0123456789ABCDEF)) in probe.rows["be64load"]


def test_mod23_be64_store_golden(probe):
    assert ("0123456789abcdef", "0123456789abcdef") in probe.rows["be64store"]


def test_mod24_be64_store_limited(probe):
    assert probe.rows["guard"] == [("be64store", "ok")]


@pytest.mark.skipif(HOST != "little", reason="host is not little-endian")
def test_mod25_intrev_ifbe_identity_on_little(probe):
    for tag in ("ifbe16", "ifbe32", "ifbe64"):
        for in_val, out in probe.rows[tag]:
            assert int(out) == int(in_val)


@pytest.mark.skipif(HOST != "little", reason="host is not little-endian")
def test_mod26_memrev_ifbe_noop_on_little(probe):
    for tag in ("memifbe16", "memifbe32", "memifbe64"):
        for in_hex, out_hex in probe.rows[tag]:
            assert out_hex == in_hex


@pytest.mark.skipif(HOST != "big", reason="big-endian clause; covered by equivalence otherwise")
def test_mod27_ifbe_matches_memrev_on_big_endian(probe):
    for in_val, out in probe.rows["ifbe16"]:
        assert int(out) == EC.intrev16(int(in_val))
    for in_val, out in probe.rows["ifbe32"]:
        assert int(out) == EC.intrev32(int(in_val))
    for in_val, out in probe.rows["ifbe64"]:
        assert int(out) == EC.intrev64(int(in_val))
    for in_hex, out_hex in probe.rows["memifbe16"]:
        buf = make_buf(bytes.fromhex(in_hex))
        EC.memrev16(buf)
        assert bytes.fromhex(out_hex) == bytes(buf)
    for in_hex, out_hex in probe.rows["memifbe32"]:
        buf = make_buf(bytes.fromhex(in_hex))
        EC.memrev32(buf)
        assert bytes.fromhex(out_hex) == bytes(buf)
    for in_hex, out_hex in probe.rows["memifbe64"]:
        buf = make_buf(bytes.fromhex(in_hex))
        EC.memrev64(buf)
        assert bytes.fromhex(out_hex) == bytes(buf)


def test_mod28_intrev_ifbe_host_equivalence(probe):
    for in_val, out in probe.rows["ifbe16"]:
        v = int(in_val)
        assert int(out) == int.from_bytes(v.to_bytes(2, HOST), "little")
    for in_val, out in probe.rows["ifbe32"]:
        v = int(in_val)
        assert int(out) == int.from_bytes(v.to_bytes(4, HOST), "little")
    for in_val, out in probe.rows["ifbe64"]:
        v = int(in_val)
        assert int(out) == int.from_bytes(v.to_bytes(8, HOST), "little")


def test_mod29_memrev_ifbe_host_equivalence(probe):
    for tag, width in (("memifbe16", 2), ("memifbe32", 4), ("memifbe64", 8)):
        for in_hex, out_hex in probe.rows[tag]:
            expect = int.from_bytes(bytes.fromhex(in_hex), "little").to_bytes(width, HOST)
            assert bytes.fromhex(out_hex) == expect


@pytest.mark.skipif(HOST != "little", reason="host is not little-endian")
def test_mod30_hton_ntoh_match_intrev64_on_little(probe):
    for in_val, out in probe.rows["hton"]:
        assert int(out) == EC.intrev64(int(in_val))
    for in_val, out in probe.rows["ntoh"]:
        assert int(out) == EC.intrev64(int(in_val))


@pytest.mark.skipif(HOST != "big", reason="host is not big-endian")
def test_mod31_hton_ntoh_identity_on_big(probe):
    for in_val, out in probe.rows["hton"] + probe.rows["ntoh"]:
        assert int(out) == int(in_val)


def test_mod32_ntoh_hton_roundtrip(probe):
    for in_val, out in probe.rows["htonntoh"]:
        assert int(out) == int(in_val)


def test_mod33_hton_ntoh_load_store_equivalence(probe):
    for in_val, out in probe.rows["hton"]:
        v = int(in_val)
        assert int(out) == int.from_bytes(v.to_bytes(8, HOST), "big")
    for in_val, out in probe.rows["ntoh"]:
        v = int(in_val)
        assert int(out) == int.from_bytes(v.to_bytes(8, "big"), HOST)
