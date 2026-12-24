import ctypes
import os
import random
import time

import pytest

_PATTERN_BLOCK = bytes((i * 37 + 11) % 256 for i in range(256))


def _lib_path():
    override = os.environ.get("DOUGLE_TEST_LIB")
    if override:
        return override
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "build", "libdougle_test.so")


def _load_lib():
    lib = ctypes.CDLL(_lib_path())
    missing = []
    if hasattr(lib, "crc16"):
        lib.crc16.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.crc16.restype = ctypes.c_uint16
    else:
        missing.append("crc16")
    zmalloc_used = getattr(lib, "zmalloc_used_memory", None)
    if zmalloc_used is not None:
        zmalloc_used.argtypes = []
        zmalloc_used.restype = ctypes.c_size_t
    return lib, missing, zmalloc_used


lib, _MISSING, _zmalloc_used_memory = _load_lib()


@pytest.fixture(autouse=True)
def _symbol_guard():
    if _MISSING:
        pytest.fail("libdougle_test.so missing crc16 symbol: " + ", ".join(_MISSING))


def _build_table():
    table = []
    for value in range(256):
        crc = value << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
        table.append(crc)
    return table


_TABLE = _build_table()


def _reference(data):
    crc = 0
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


def _pattern(length):
    repeats = (length + len(_PATTERN_BLOCK) - 1) // len(_PATTERN_BLOCK)
    return (_PATTERN_BLOCK * repeats)[:length]


def _crc16(data, length=None):
    if length is None:
        length = len(data)
    if isinstance(data, ctypes.Array):
        return lib.crc16(ctypes.cast(data, ctypes.c_char_p), length)
    return lib.crc16(data, length)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"123456789", 0x31C3),
        (b"A", 0x58E5),
        (b"\xff", 0x1EF0),
        (b"a\x00b", 0xE0BF),
        (b"a", 0x7C87),
    ],
)
def test_contract_vectors(data, expected):
    assert _crc16(data) == expected


def test_embedded_nul_result_differs_from_prefix():
    full = _crc16(b"a\x00b")
    prefix = _crc16(b"a")
    assert full == 0xE0BF
    assert prefix == 0x7C87
    assert full != prefix


@pytest.mark.parametrize(
    "length",
    [0, -1, -2, -100, -2147483648],
)
def test_non_positive_length_returns_zero(length):
    assert _crc16(b"123456789", length) == 0x0000
    assert _crc16(None, length) == 0x0000


def test_single_byte_values_are_unsigned():
    for value in range(256):
        data = bytes((value,))
        assert _crc16(data) == _reference(data), f"byte value 0x{value:02x}"


def test_high_bit_bytes_match_reference():
    payload = bytes(0x80 + (index % 0x80) for index in range(513))
    assert _crc16(payload) == _reference(payload)


@pytest.mark.parametrize(
    "payload",
    [
        b"\x00",
        b"\x00" * 17,
        b"\x00abc",
        b"ab\x00cd",
        b"ab\x00",
        b"\x00\x00\x00\x00",
        bytes(range(256)) + b"\x00\xff\x00",
    ],
)
def test_embedded_nul_bytes_participate(payload):
    assert _crc16(payload) == _reference(payload)


def test_trailing_nul_changes_result():
    assert _crc16(b"ab") == _reference(b"ab")
    assert _crc16(b"ab\x00") == _reference(b"ab\x00")
    assert _crc16(b"ab") != _crc16(b"ab\x00")


def test_random_inputs_match_reference():
    rng = random.Random(0xC3C1)
    for length in [0, 1, 2, 8, 9, 15, 16, 17, 63, 64, 65, 255, 256, 257, 511, 512]:
        payload = bytes(rng.randrange(256) for _ in range(length))
        assert _crc16(payload) == _reference(payload), f"length {length}"
    for _ in range(32):
        length = rng.randrange(0, 800)
        payload = bytes(rng.randrange(256) for _ in range(length))
        first = _crc16(payload)
        assert first == _reference(payload)
        assert _crc16(payload) == first


@pytest.mark.parametrize(
    "length",
    [0, 1, 9, 255, 256, 1000, 65536, 262144],
)
def test_pattern_inputs_match_reference(length):
    payload = _pattern(length)
    assert _crc16(payload) == _reference(payload)


def test_interleaved_calls_are_independent():
    rng = random.Random(0x1DEA)
    inputs = []
    for _ in range(8):
        length = rng.randrange(0, 200)
        inputs.append(bytes(rng.randrange(256) for _ in range(length)))
    expected = [_reference(payload) for payload in inputs]
    for _ in range(3):
        order = list(range(len(inputs)))
        rng.shuffle(order)
        for index in order:
            assert _crc16(inputs[index]) == expected[index]
    assert [_crc16(payload) for payload in inputs] == expected


def test_input_buffer_not_modified():
    payload = _pattern(700)
    buf = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
    value = _crc16(buf)
    assert bytes(buf) == payload
    assert value == _reference(payload)


def test_input_span_with_canary_bytes():
    payload = _pattern(300)
    backing = (ctypes.c_ubyte * (len(payload) + 4)).from_buffer_copy(
        b"\xde\xad" + payload + b"\xbe\xef"
    )
    ptr = ctypes.cast(ctypes.addressof(backing) + 2, ctypes.c_char_p)
    value = lib.crc16(ptr, len(payload))
    assert value == _reference(payload)
    assert bytes(backing) == b"\xde\xad" + payload + b"\xbe\xef"


def test_result_tracks_current_buffer_content():
    payload = _pattern(129)
    flipped = bytes(byte ^ 0xFF for byte in payload)
    buf = (ctypes.c_ubyte * len(payload)).from_buffer_copy(payload)
    assert _crc16(buf) == _reference(payload)
    for index in range(len(buf)):
        buf[index] ^= 0xFF
    assert _crc16(buf) == _reference(flipped)
    for index in range(len(buf)):
        buf[index] ^= 0xFF
    assert _crc16(buf) == _reference(payload)


def test_no_zmalloc_activity_for_large_inputs():
    if _zmalloc_used_memory is None:
        pytest.skip("zmalloc_used_memory symbol unavailable")
    small = _pattern(1024)
    large = _pattern(2 * 1024 * 1024)
    larger = _pattern(4 * 1024 * 1024)
    before = _zmalloc_used_memory()
    small_value = _crc16(small)
    during = _zmalloc_used_memory()
    large_value = _crc16(large)
    after_large = _zmalloc_used_memory()
    larger_value = _crc16(larger)
    after_larger = _zmalloc_used_memory()
    assert small_value == _reference(small)
    assert during == before
    assert after_large == before
    assert after_larger == before
    assert large_value == _crc16(large)
    assert larger_value == _crc16(larger)
    assert larger_value != large_value


def _best_crc_time(data, runs=5):
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    ptr = ctypes.cast(buf, ctypes.c_char_p)
    best = float("inf")
    for _ in range(runs):
        start = time.perf_counter()
        lib.crc16(ptr, len(data))
        elapsed = time.perf_counter() - start
        best = min(best, elapsed)
    return best


def test_time_grows_linearly_with_length():
    small = _pattern(128 * 1024)
    large = _pattern(2 * 1024 * 1024)
    small_time = _best_crc_time(small)
    large_time = _best_crc_time(large)
    assert large_time <= small_time * 80 + 0.02
    assert large_time >= small_time * 2
