"""Contract tests for util/pqsort (specs/pqsort.md, MOD-01..MOD-24)."""

import ctypes
import math
import os
import random

import pytest

LIB_ENV = "DOUGLE_TEST_LIB"
_UNIT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_UNIT_DIR))
DEFAULT_LIB = os.path.join(_REPO_ROOT, "build", "libdougle_test.so")

CMP_PROTO = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
GUARD = bytes((0xA5, 0x5A, 0xC3, 0x3C, 0x81, 0x18, 0xE7, 0x7E))
SIZE_MAX = (1 << (ctypes.sizeof(ctypes.c_size_t) * 8)) - 1

_OVERRIDE = os.environ.get(LIB_ENV)
LIB_PATH = _OVERRIDE or DEFAULT_LIB
if not os.path.exists(LIB_PATH):
    if _OVERRIDE:
        raise FileNotFoundError(f"{LIB_ENV} path does not exist: {LIB_PATH}")
    pytest.skip("pqsort test library not available", allow_module_level=True)

PQ = ctypes.CDLL(LIB_PATH, use_errno=True)
PQ.pqsort.argtypes = (
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.c_size_t,
    CMP_PROTO,
    ctypes.c_size_t,
    ctypes.c_size_t,
)
PQ.pqsort.restype = None


def _diag(mod, scenario, expected, actual):
    return f"DIAG: {mod}; scenario={scenario}; expected={expected}; actual={actual}"


def random_values(seed, n, span):
    rng = random.Random(seed)
    return [rng.randrange(span) for _ in range(n)]


def value_elements(values, es):
    return [v.to_bytes(es, "little") for v in values]


def byte_elements(seed, n, es):
    rng = random.Random(seed)
    return [bytes(rng.randrange(256) for _ in range(es)) for _ in range(n)]


def key_prefix2(e):
    return e[:2]


def key_reversed(e):
    return e[::-1]


def make_bytewise_cmp(es, stats=None, probe=None):
    def cmp(a, b):
        if stats is not None:
            stats["calls"] += 1
        if probe is not None:
            probe.append((a, b))
        x = ctypes.string_at(a, es)
        y = ctypes.string_at(b, es)
        if x < y:
            return -1
        if x > y:
            return 1
        return 0

    return CMP_PROTO(cmp)


def make_key_cmp(es, key, stats=None):
    def cmp(a, b):
        if stats is not None:
            stats["calls"] += 1
        x = key(ctypes.string_at(a, es))
        y = key(ctypes.string_at(b, es))
        if x < y:
            return -1
        if x > y:
            return 1
        return 0

    return CMP_PROTO(cmp)


def make_inconsistent_cmp(es, kind, seed=0x0A0A):
    rng = random.Random(seed)

    def cmp(a, b):
        if kind == "always_pos":
            return 1
        if kind == "flip_sign":
            x = ctypes.string_at(a, es)
            y = ctypes.string_at(b, es)
            if x < y:
                return 1
            if x > y:
                return -1
            return 0
        return rng.choice((-1, 1))

    return CMP_PROTO(cmp)


def build_guarded(elements, lead=0):
    head = GUARD * 2
    payload = b"".join(elements)
    data = head + bytes(lead) + payload + head
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    base = len(head) + lead
    end = base + len(payload)
    return buf, base, end, data


def run_pqsort(elements, lrange, rrange, es=None, cmp=None, lead=0):
    if es is None:
        es = len(elements[0])
    buf, base, end, data = build_guarded(elements, lead)
    ptr = ctypes.cast(ctypes.byref(buf, base), ctypes.c_void_p)
    cmp_obj = cmp if cmp is not None else make_bytewise_cmp(es)
    PQ.pqsort(ptr, len(elements), es, cmp_obj, lrange, rrange)
    out = bytes(buf)
    guards_intact = out[:base] == data[:base] and out[end:] == data[end:]
    elems_out = [out[base + i * es : base + (i + 1) * es] for i in range(len(elements))]
    return elems_out, guards_intact


def check_sort_contract(elems_in, elems_out, lrange, rrange, scenario):
    n = len(elems_in)
    oracle = sorted(elems_in)
    got = sorted(elems_out)
    bad = next((i for i in range(n) if got[i] != oracle[i]), None)
    assert bad is None, _diag(
        "MOD-01",
        scenario,
        f"output is a permutation of the {n} input elements",
        f"multiset differs at index {bad}: got={got[bad].hex()} want={oracle[bad].hex()}",
    )
    for i in range(lrange, rrange + 1):
        assert elems_out[i] == oracle[i], _diag(
            "MOD-02",
            scenario,
            f"a[{i}] == full ascending sort element {oracle[i].hex()}",
            f"a[{i}] == {elems_out[i].hex()}",
        )
    if lrange > 0:
        left_max = max(elems_out[:lrange])
        win_min = min(elems_out[lrange : rrange + 1])
        assert left_max <= win_min, _diag(
            "MOD-03",
            scenario,
            f"left_max={left_max.hex()} <= win_min={win_min.hex()}",
            f"left_max={left_max.hex()} > win_min={win_min.hex()}",
        )
    if rrange < n - 1:
        right_min = min(elems_out[rrange + 1 :])
        win_max = max(elems_out[lrange : rrange + 1])
        assert right_min >= win_max, _diag(
            "MOD-04",
            scenario,
            f"right_min={right_min.hex()} >= win_max={win_max.hex()}",
            f"right_min={right_min.hex()} < win_max={win_max.hex()}",
        )


def check_by_key_contract(elems_in, elems_out, lrange, rrange, key, scenario):
    n = len(elems_in)
    oracle_elems = sorted(elems_in)
    got_elems = sorted(elems_out)
    bad_elem = next((i for i in range(n) if got_elems[i] != oracle_elems[i]), None)
    assert bad_elem is None, _diag(
        "MOD-01",
        scenario,
        f"element multiset preserved (n={n})",
        f"payload multiset differs at index {bad_elem}: "
        f"got={got_elems[bad_elem].hex()} want={oracle_elems[bad_elem].hex()}",
    )
    oracle_keys = sorted(key(e) for e in elems_in)
    out_keys = [key(e) for e in elems_out]
    got_keys = sorted(out_keys)
    bad_key = next((i for i in range(n) if got_keys[i] != oracle_keys[i]), None)
    assert bad_key is None, _diag(
        "MOD-01",
        scenario,
        f"key multiset preserved (n={n})",
        f"key multiset differs at index {bad_key}",
    )
    for i in range(lrange, rrange + 1):
        assert out_keys[i] == oracle_keys[i], _diag(
            "MOD-02",
            scenario,
            f"key(a[{i}]) == {oracle_keys[i].hex()}",
            f"key(a[{i}]) == {out_keys[i].hex()}",
        )
    if lrange > 0:
        left_max = max(out_keys[:lrange])
        win_min = min(out_keys[lrange : rrange + 1])
        assert left_max <= win_min, _diag(
            "MOD-03",
            scenario,
            f"left key max={left_max.hex()} <= window key min={win_min.hex()}",
            f"left key max={left_max.hex()} > window key min={win_min.hex()}",
        )
    if rrange < n - 1:
        right_min = min(out_keys[rrange + 1 :])
        win_max = max(out_keys[lrange : rrange + 1])
        assert right_min >= win_max, _diag(
            "MOD-04",
            scenario,
            f"right key min={right_min.hex()} >= window key max={win_max.hex()}",
            f"right key min={right_min.hex()} < window key max={win_max.hex()}",
        )


def window_cases(n):
    if n < 2:
        return [(0, 0)]
    return sorted(
        {
            (0, n - 1),
            (0, 0),
            (n - 1, n - 1),
            (n // 2, n // 2),
            (0, min(3, n - 1)),
            (max(n - 4, 0), n - 1),
            (n // 4, n // 2),
            (n // 3, min(n // 3 + max(1, n // 6), n - 1)),
        }
    )


def corpus_cases():
    return [
        ("golden 4,6,1,5,2,3 es=4", value_elements([4, 6, 1, 5, 2, 3], 4)),
        ("two elements 9,3 es=2", value_elements([9, 3], 2)),
        ("duplicates 2,1,2 es=8", value_elements([2, 1, 2], 8)),
        ("single 42 es=3", value_elements([42], 3)),
        ("random seed=0x401 span=8 es=4", value_elements(random_values(0x401, 40, 8), 4)),
        ("all equal 7 es=4", value_elements([7] * 16, 4)),
        ("ascending 0..23 es=2", value_elements(list(range(24)), 2)),
        ("descending 24..1 es=2", value_elements(list(range(24, 0, -1)), 2)),
        ("random seed=0x402 span=8 es=1", value_elements(random_values(0x402, 33, 8), 1)),
        ("random seed=0x403 span=5 es=13", value_elements(random_values(0x403, 61, 5), 13)),
        ("random bytes seed=0x404 es=3", byte_elements(0x404, 37, 3)),
        ("random bytes seed=0x405 es=7", byte_elements(0x405, 25, 7)),
        ("random bytes seed=0x406 es=5", byte_elements(0x406, 9, 5)),
        ("all zero bytes es=5", [bytes(5)] * 9),
    ]


def test_mod01_permutation_preserved():
    for name, elements in corpus_cases():
        n = len(elements)
        es = len(elements[0])
        oracle = sorted(elements)
        for lrange, rrange in window_cases(n):
            tag = f"input={name}; n={n} es={es} lrange={lrange} rrange={rrange}"
            out, guards = run_pqsort(elements, lrange, rrange)
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the n*es array unchanged",
                "guard or lead bytes modified",
            )
            got = sorted(out)
            bad = next((i for i in range(n) if got[i] != oracle[i]), None)
            assert bad is None, _diag(
                "MOD-01",
                tag,
                f"output is a permutation of the {n} input elements",
                f"multiset differs at index {bad}: got={got[bad].hex()} want={oracle[bad].hex()}",
            )


def test_mod02_window_positions_match_full_sort():
    for name, elements in corpus_cases():
        n = len(elements)
        es = len(elements[0])
        for lrange, rrange in window_cases(n):
            tag = f"input={name}; n={n} es={es} lrange={lrange} rrange={rrange}"
            out, guards = run_pqsort(elements, lrange, rrange)
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the array unchanged",
                "guard or lead bytes modified",
            )
            check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod03_left_side_not_greater_than_window():
    cases = (
        ("duplicates 3,1,3,0,3,2,1 es=4", value_elements([3, 1, 3, 0, 3, 2, 1], 4), 2, 4),
        ("random seed=0x303 span=9 es=4", value_elements(random_values(0x303, 45, 9), 4), 10, 30),
        ("random bytes seed=0x304 es=3", byte_elements(0x304, 32, 3), 5, 11),
    )
    for name, elements, lrange, rrange in cases:
        n = len(elements)
        es = len(elements[0])
        tag = f"input={name}; n={n} es={es} lrange={lrange} rrange={rrange}"
        out, guards = run_pqsort(elements, lrange, rrange)
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        left_max = max(out[:lrange])
        win_min = min(out[lrange : rrange + 1])
        assert left_max <= win_min, _diag(
            "MOD-03",
            tag,
            f"left_max={left_max.hex()} <= win_min={win_min.hex()}",
            f"left_max={left_max.hex()} > win_min={win_min.hex()}",
        )
        check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod04_right_side_not_less_than_window():
    cases = (
        ("duplicates 3,1,3,0,3,2,1 es=4", value_elements([3, 1, 3, 0, 3, 2, 1], 4), 2, 4),
        ("random seed=0x414 span=9 es=4", value_elements(random_values(0x414, 45, 9), 4), 10, 30),
        ("random bytes seed=0x415 es=3", byte_elements(0x415, 32, 3), 5, 11),
    )
    for name, elements, lrange, rrange in cases:
        n = len(elements)
        es = len(elements[0])
        tag = f"input={name}; n={n} es={es} lrange={lrange} rrange={rrange}"
        out, guards = run_pqsort(elements, lrange, rrange)
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        right_min = min(out[rrange + 1 :])
        win_max = max(out[lrange : rrange + 1])
        assert right_min >= win_max, _diag(
            "MOD-04",
            tag,
            f"right_min={right_min.hex()} >= win_max={win_max.hex()}",
            f"right_min={right_min.hex()} < win_max={win_max.hex()}",
        )
        check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod05_outside_regions_side_and_multiset():
    for name, elements in corpus_cases():
        if len(set(elements)) != len(elements):
            continue
        n = len(elements)
        es = len(elements[0])
        oracle = sorted(elements)
        for lrange, rrange in window_cases(n):
            if lrange == 0 and rrange == n - 1:
                continue
            tag = (
                f"input={name}; n={n} es={es} "
                f"lrange={lrange} rrange={rrange} (duplicate-free input)"
            )
            out, guards = run_pqsort(elements, lrange, rrange)
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the array unchanged",
                "guard or lead bytes modified",
            )
            check_sort_contract(elements, out, lrange, rrange, tag)
            if lrange > 0:
                left = sorted(out[:lrange])
                want_left = oracle[:lrange]
                bad_left = next((i for i in range(lrange) if left[i] != want_left[i]), None)
                assert bad_left is None, _diag(
                    "MOD-05",
                    tag,
                    f"left region holds the {lrange} smallest elements",
                    f"left multiset differs at index {bad_left}: "
                    f"got={left[bad_left].hex()} want={want_left[bad_left].hex()}",
                )
            if rrange < n - 1:
                right = sorted(out[rrange + 1 :])
                want_right = oracle[rrange + 1 :]
                bad_right = next((i for i in range(len(right)) if right[i] != want_right[i]), None)
                assert bad_right is None, _diag(
                    "MOD-05",
                    tag,
                    f"right region holds the {len(right)} largest elements",
                    f"right multiset differs at index {bad_right}: "
                    f"got={right[bad_right].hex()} want={want_right[bad_right].hex()}",
                )


def test_mod06_full_range_sorts_everything():
    cases = (
        ("ascending 0..23 es=2", value_elements(list(range(24)), 2)),
        ("descending 24..1 es=2", value_elements(list(range(24, 0, -1)), 2)),
        ("all equal 7 es=4", value_elements([7] * 16, 4)),
        ("random seed=0x601 span=8 es=4", value_elements(random_values(0x601, 40, 8), 4)),
        ("random bytes seed=0x602 es=3", byte_elements(0x602, 37, 3)),
        ("single 42 es=3", value_elements([42], 3)),
        ("golden 4,6,1,5,2,3 es=4", value_elements([4, 6, 1, 5, 2, 3], 4)),
    )
    for name, elements in cases:
        n = len(elements)
        es = len(elements[0])
        oracle = sorted(elements)
        tag = f"input={name}; n={n} es={es} lrange=0 rrange={n - 1} (full range)"
        out, guards = run_pqsort(elements, 0, n - 1)
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        bad = next((i for i in range(n) if out[i] != oracle[i]), None)
        assert bad is None, _diag(
            "MOD-06",
            tag,
            "array equals the full ascending sort (non-decreasing under cmp)",
            f"mismatch at index {bad}: got={out[bad].hex()} want={oracle[bad].hex()}",
        )


def test_mod07_single_order_statistic():
    scenarios = (
        ("random seed=0x701 span=10 es=4", value_elements(random_values(0x701, 97, 10), 4)),
        ("descending 30..1 es=4", value_elements(list(range(30, 0, -1)), 4)),
        ("duplicates 5,5,5,1,5,2 es=4", value_elements([5, 5, 5, 1, 5, 2], 4)),
    )
    for name, elements in scenarios:
        n = len(elements)
        es = len(elements[0])
        oracle = sorted(elements)
        for k in (0, 1, n // 2, n - 2, n - 1):
            tag = f"input={name}; n={n} es={es} k={k} (lrange=rrange={k})"
            out, guards = run_pqsort(elements, k, k)
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the array unchanged",
                "guard or lead bytes modified",
            )
            assert out[k] == oracle[k], _diag(
                "MOD-07",
                tag,
                f"a[{k}] == {oracle[k].hex()} (the k+1 smallest element)",
                f"a[{k}] == {out[k].hex()}",
            )
            check_sort_contract(elements, out, k, k, tag)


def test_mod08_golden_example():
    elements = value_elements([4, 6, 1, 5, 2, 3], 4)
    tag = "input=golden 4,6,1,5,2,3 n=6 es=4; lrange=2 rrange=3"
    out, guards = run_pqsort(elements, 2, 3)
    assert guards, _diag(
        "MOD-17",
        tag,
        "bytes outside the array unchanged",
        "guard or lead bytes modified",
    )
    as_int = [int.from_bytes(e, "little") for e in out]
    assert as_int[2] == 3, _diag("MOD-08", tag, "a[2] == 3", f"a[2] == {as_int[2]}")
    assert as_int[3] == 4, _diag("MOD-08", tag, "a[3] == 4", f"a[3] == {as_int[3]}")
    assert sorted(as_int[:2]) == [1, 2], _diag(
        "MOD-08",
        tag,
        "left side multiset == [1, 2]",
        f"left side multiset == {sorted(as_int[:2])}",
    )
    assert sorted(as_int[4:]) == [5, 6], _diag(
        "MOD-08",
        tag,
        "right side multiset == [5, 6]",
        f"right side multiset == {sorted(as_int[4:])}",
    )
    check_sort_contract(elements, out, 2, 3, tag)


def test_mod09_equal_keys_arrangement_free():
    rng = random.Random(0x909)
    mixed = []
    for i in range(33):
        prefix = rng.randrange(6).to_bytes(2, "little")
        mixed.append(prefix + (i + 1).to_bytes(2, "little"))
    uniform = [b"\x07\x00" + (i + 1).to_bytes(2, "little") for i in range(12)]
    cmp = make_key_cmp(4, key_prefix2)
    suites = (
        (
            "33 elements with 6 distinct 2-byte keys, distinct payloads",
            mixed,
            ((5, 20), (0, 32), (12, 12), (0, 8), (25, 32)),
        ),
        (
            "12 elements all sharing one 2-byte key, distinct payloads",
            uniform,
            ((0, 11), (3, 8), (5, 5)),
        ),
    )
    for name, elements, windows in suites:
        n = len(elements)
        for lrange, rrange in windows:
            tag = f"input={name} es=4 key=first 2 bytes; n={n} lrange={lrange} rrange={rrange}"
            out, guards = run_pqsort(elements, lrange, rrange, cmp=cmp)
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the array unchanged",
                "guard or lead bytes modified",
            )
            check_by_key_contract(elements, out, lrange, rrange, key_prefix2, tag)


def test_mod10_inconsistent_cmp_stays_within_array():
    cases = (
        ("random bytes seed=0xA01 n=16 es=4", byte_elements(0xA01, 16, 4), 0, 15),
        ("random bytes seed=0xA02 n=9 es=3", byte_elements(0xA02, 9, 3), 2, 6),
    )
    for kind in ("always_pos", "flip_sign", "random_sign"):
        for name, elements, lrange, rrange in cases:
            tag = f"input={name}; inconsistent cmp kind={kind}; lrange={lrange} rrange={rrange}"
            bad_cmp = make_inconsistent_cmp(len(elements[0]), kind)
            _, guards = run_pqsort(elements, lrange, rrange, cmp=bad_cmp)
            assert guards, _diag(
                "MOD-10",
                tag,
                "no read/write outside the n*es bytes even with an inconsistent cmp",
                "guard or lead bytes modified",
            )


def test_mod11_cmp_args_point_to_elements():
    configs = (
        (byte_elements(0xB01, 33, 5), 3, 4, 28, "random bytes seed=0xB01 n=33 es=5 lead=3"),
        (byte_elements(0xB02, 25, 2), 1, 0, 24, "random bytes seed=0xB02 n=25 es=2 lead=1"),
    )
    for elements, lead, lrange, rrange, name in configs:
        es = len(elements[0])
        n = len(elements)
        probe = []
        buf, base, end, data = build_guarded(elements, lead)
        ptr = ctypes.cast(ctypes.byref(buf, base), ctypes.c_void_p)
        arr_addr = ctypes.addressof(buf) + base
        probe_cmp = make_bytewise_cmp(es, probe=probe)
        PQ.pqsort(ptr, n, es, probe_cmp, lrange, rrange)
        tag = f"input={name}; lrange={lrange} rrange={rrange}"
        raw = bytes(buf)
        assert raw[:base] == data[:base], _diag(
            "MOD-17",
            tag,
            "leading guard and lead bytes unchanged",
            "leading bytes modified",
        )
        assert raw[end:] == data[end:], _diag(
            "MOD-17",
            tag,
            "trailing guard bytes unchanged",
            "trailing bytes modified",
        )
        assert probe, _diag(
            "MOD-11",
            tag,
            "cmp invoked at least once (order info comes only from cmp)",
            "cmp never invoked",
        )
        for call_no, (pa, pb) in enumerate(probe):
            offset_a = None if pa is None else pa - arr_addr
            offset_b = None if pb is None else pb - arr_addr
            for side, p, offset in (("first", pa, offset_a), ("second", pb, offset_b)):
                ok = offset is not None and 0 <= offset < end - base and offset % es == 0
                assert ok, _diag(
                    "MOD-11",
                    tag,
                    f"cmp arg #{call_no} ({side}) points to an array element: "
                    f"offset in [0, {end - base}), multiple of es={es}",
                    f"offset={offset} raw_arg={p} array_base={arr_addr} "
                    f"pair_offsets=({offset_a}, {offset_b})",
                )
        elems_out = [raw[base + i * es : base + (i + 1) * es] for i in range(n)]
        check_sort_contract(elements, elems_out, lrange, rrange, tag)


def test_mod11_order_info_only_from_cmp():
    elements = byte_elements(0xB03, 29, 3)
    es = len(elements[0])
    rev_cmp = make_key_cmp(es, key_reversed)
    for lrange, rrange in ((0, 28), (7, 21), (12, 12)):
        tag = (
            f"input=random bytes seed=0xB03 n=29 es=3, cmp orders by reversed bytes; "
            f"lrange={lrange} rrange={rrange}"
        )
        out, guards = run_pqsort(elements, lrange, rrange, cmp=rev_cmp)
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        check_by_key_contract(elements, out, lrange, rrange, key_reversed, tag)


def test_mod13_arbitrary_bit_patterns_move_as_whole_elements():
    cases = (
        (
            "zero-laden es=3 patterns",
            [
                b"\x00\x00\x00",
                b"\x00\x01\x00",
                b"\xff\x00\x00",
                b"\x00\xff\x00",
                b"\x00\x00\xff",
                b"\x01\x00\x00",
                b"\x00\x00\x01",
                b"\x7f\x00\x80",
            ],
        ),
        ("all zero bytes es=5", [bytes(5)] * 9),
        (
            "byte sweep es=3",
            [bytes((b, (b * 7) % 256, (b * 13) % 256)) for b in range(0, 256, 8)],
        ),
        ("random bytes seed=0xC04 es=13", byte_elements(0xC04, 41, 13)),
        (
            "wide zero-padded values es=8",
            value_elements(
                [0, 1, 255, 256, 65535, 65536, 1 << 32, (1 << 32) - 1, 1 << 40, 7, 8, 9],
                8,
            ),
        ),
    )
    for name, elements in cases:
        n = len(elements)
        es = len(elements[0])
        want = sorted(elements)
        for lrange, rrange in window_cases(n):
            tag = f"input={name} n={n}; es={es} lrange={lrange} rrange={rrange}"
            out, guards = run_pqsort(elements, lrange, rrange)
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the array unchanged",
                "guard or lead bytes modified",
            )
            got = sorted(out)
            bad = next((i for i in range(n) if got[i] != want[i]), None)
            assert bad is None, _diag(
                "MOD-13",
                tag,
                "elements with arbitrary bit patterns preserved as whole es-byte copies",
                f"element bytes differ at sorted index {bad}: "
                f"got={got[bad].hex()} want={want[bad].hex()}",
            )
            check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod14_arbitrary_es_and_misaligned_base():
    for es in (1, 2, 3, 5, 7, 8, 13, 16):
        elements = byte_elements(0xD00 + es, 17, es)
        for lead in (0, 1, 3, 7, 11):
            for lrange, rrange in ((0, 16), (3, 9), (16, 16), (0, 0)):
                tag = (
                    f"input=random bytes seed={0xD00 + es:#x} n=17 es={es} lead={lead}; "
                    f"lrange={lrange} rrange={rrange}"
                )
                out, guards = run_pqsort(elements, lrange, rrange, es=es, lead=lead)
                assert guards, _diag(
                    "MOD-14",
                    tag,
                    f"es={es} with base misaligned by lead={lead}: "
                    "no bytes outside the n*es array touched",
                    "guard or lead bytes modified",
                )
                check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod15_empty_array_is_noop():
    ranges = ((0, 0), (3, 1), (0, SIZE_MAX), (SIZE_MAX, SIZE_MAX), (2, 7))
    for lrange, rrange in ranges:
        stats = {"calls": 0}
        tag = f"input=n=0 a=NULL es=4; lrange={lrange} rrange={rrange}"
        PQ.pqsort(None, 0, 4, make_bytewise_cmp(4, stats=stats), lrange, rrange)
        assert stats["calls"] == 0, _diag(
            "MOD-15",
            tag,
            "0 cmp calls for n=0",
            f"{stats['calls']} cmp calls",
        )
    for lrange, rrange in ranges:
        stats = {"calls": 0}
        tag = f"input=n=0 a=guarded buffer es=5 lead=2; lrange={lrange} rrange={rrange}"
        sort_cmp = make_bytewise_cmp(5, stats=stats)
        _, guards = run_pqsort([], lrange, rrange, es=5, cmp=sort_cmp, lead=2)
        assert guards, _diag(
            "MOD-15",
            tag,
            "n=0 call leaves every buffer byte unchanged",
            "bytes outside the empty array modified",
        )
        assert stats["calls"] == 0, _diag(
            "MOD-15",
            tag,
            "0 cmp calls for n=0",
            f"{stats['calls']} cmp calls",
        )


def test_mod17_memory_access_bounded_to_array():
    for name, elements in corpus_cases():
        n = len(elements)
        es = len(elements[0])
        for lrange, rrange in ((0, n - 1), (n // 4, n // 2), (n - 1, n - 1)):
            for lead in (0, 1, 3):
                tag = f"input={name}; n={n} es={es} lead={lead}; lrange={lrange} rrange={rrange}"
                _, guards = run_pqsort(elements, lrange, rrange, es=es, lead=lead)
                assert guards, _diag(
                    "MOD-17",
                    tag,
                    "all reads/writes confined to the n*es bytes at a",
                    "guard or lead bytes modified",
                )


def test_mod18_void_no_errno_and_normal_return():
    elements = value_elements(random_values(0xF01, 48, 16), 4)
    n = len(elements)
    sort_cmp = make_bytewise_cmp(4)
    for lrange, rrange in ((0, n - 1), (10, 25), (7, 7)):
        for sentinel in (0, 42):
            tag = (
                f"input=random seed=0xF01 span=16 es=4; n={n} "
                f"lrange={lrange} rrange={rrange}; errno sentinel={sentinel}"
            )
            ctypes.set_errno(sentinel)
            out, guards = run_pqsort(elements, lrange, rrange, cmp=sort_cmp)
            got_errno = ctypes.get_errno()
            assert got_errno == sentinel, _diag(
                "MOD-18",
                tag,
                f"errno preserved at {sentinel} (void call sets no errno)",
                f"errno == {got_errno}",
            )
            assert guards, _diag(
                "MOD-17",
                tag,
                "bytes outside the array unchanged",
                "guard or lead bytes modified",
            )
            check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod19_no_state_across_calls():
    elements = value_elements(random_values(0x19A, 50, 64), 4)
    other = value_elements(random_values(0x19B, 37, 9), 4)
    junk = byte_elements(0x19C, 12, 4)
    n = len(elements)
    oracle = sorted(elements)
    tag_full = "input=random seed=0x19A span=64 es=4; n=50 lrange=0 rrange=49 (full range)"
    out1, guards1 = run_pqsort(elements, 0, n - 1)
    assert guards1, _diag(
        "MOD-17",
        tag_full,
        "bytes outside the array unchanged",
        "guard or lead bytes modified",
    )
    bad1 = next((i for i in range(n) if out1[i] != oracle[i]), None)
    assert bad1 is None, _diag(
        "MOD-19",
        tag_full,
        "first call output == full ascending sort",
        f"mismatch at index {bad1}: got={out1[bad1].hex()} want={oracle[bad1].hex()}",
    )
    run_pqsort(junk, 0, 11, cmp=make_inconsistent_cmp(4, "flip_sign"))
    stats = {"calls": 0}
    PQ.pqsort(None, 0, 4, make_bytewise_cmp(4, stats=stats), 3, 1)
    run_pqsort(other, 40, 2)
    run_pqsort(other, 4, 20)
    out2, guards2 = run_pqsort(elements, 0, n - 1)
    assert guards2, _diag(
        "MOD-17",
        tag_full,
        "bytes outside the array unchanged",
        "guard or lead bytes modified",
    )
    bad2 = next((i for i in range(n) if out2[i] != oracle[i]), None)
    assert bad2 is None, _diag(
        "MOD-19",
        tag_full,
        "repeat call after unrelated calls == full ascending sort (no cross-call state)",
        f"mismatch at index {bad2}: got={out2[bad2].hex()} want={oracle[bad2].hex()}",
    )
    lrange, rrange = 12, 31
    tag_win = (
        f"input=random seed=0x19A span=64 es=4; n={n} "
        f"lrange={lrange} rrange={rrange} (window after unrelated calls)"
    )
    out3, guards3 = run_pqsort(elements, lrange, rrange)
    assert guards3, _diag(
        "MOD-17",
        tag_win,
        "bytes outside the array unchanged",
        "guard or lead bytes modified",
    )
    check_sort_contract(elements, out3, lrange, rrange, tag_win)


def test_mod20_cmp_calls_full_range():
    random_cases = (
        (0x20A, 256, 1024),
        (0x20B, 256, 4),
        (0x20C, 512, 64),
    )
    for seed, size, span in random_cases:
        stats = {"calls": 0}
        elements = value_elements(random_values(seed, size, span), 4)
        sort_cmp = make_bytewise_cmp(4, stats=stats)
        out, guards = run_pqsort(elements, 0, size - 1, cmp=sort_cmp)
        tag = (
            f"input=random seed={seed:#x} span={span} es=4; n={size} "
            f"lrange=0 rrange={size - 1} (full range)"
        )
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        bound = 8 * size * math.log2(size) + 64
        assert stats["calls"] <= bound, _diag(
            "MOD-20",
            tag,
            f"cmp calls <= {bound:.0f} (O(n log n) expectation, 8*n*log2 n + 64)",
            f"cmp calls == {stats['calls']}",
        )
        check_sort_contract(elements, out, 0, size - 1, tag)
    n = 256
    adversarial = (
        ("ascending 0..255", value_elements(list(range(n)), 4)),
        ("descending 255..0", value_elements(list(range(255, -1, -1)), 4)),
        (
            "organ pipe 0..127..0",
            value_elements(list(range(128)) + list(range(127, -1, -1)), 4),
        ),
        ("all equal 9", value_elements([9] * n, 4)),
        ("alternating low/high", value_elements([i % 2 * 1000 + i for i in range(n)], 4)),
    )
    for name, elements in adversarial:
        stats = {"calls": 0}
        sort_cmp = make_bytewise_cmp(4, stats=stats)
        out, guards = run_pqsort(elements, 0, n - 1, cmp=sort_cmp)
        tag = f"input={name} es=4; n={n} lrange=0 rrange={n - 1} (full range)"
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        bound = n * n + 16
        assert stats["calls"] <= bound, _diag(
            "MOD-20",
            tag,
            f"cmp calls <= {bound} (O(n^2) worst-case allowance, n^2 + 16)",
            f"cmp calls == {stats['calls']}",
        )
        check_sort_contract(elements, out, 0, n - 1, tag)


def test_mod21_cmp_calls_partial_window():
    n = 255
    elements = value_elements(random_values(0x21A, n, 512), 4)
    oracle = sorted(elements)
    for k in (0, 127, 254):
        stats = {"calls": 0}
        sort_cmp = make_bytewise_cmp(4, stats=stats)
        out, guards = run_pqsort(elements, k, k, cmp=sort_cmp)
        tag = f"input=random seed=0x21A span=512 es=4; n={n} lrange={k} rrange={k} (w=1 selection)"
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        assert out[k] == oracle[k], _diag(
            "MOD-07",
            tag,
            f"a[{k}] == {oracle[k].hex()} (the k+1 smallest element)",
            f"a[{k}] == {out[k].hex()}",
        )
        bound = 8 * n + 64
        assert stats["calls"] <= bound, _diag(
            "MOD-21",
            tag,
            f"cmp calls <= {bound} (O(n) expectation for w=1, 8n + 64)",
            f"cmp calls == {stats['calls']}",
        )
    for lrange, rrange in ((100, 132), (0, 32)):
        w = rrange - lrange + 1
        stats = {"calls": 0}
        sort_cmp = make_bytewise_cmp(4, stats=stats)
        out, guards = run_pqsort(elements, lrange, rrange, cmp=sort_cmp)
        tag = (
            f"input=random seed=0x21A span=512 es=4; n={n} lrange={lrange} rrange={rrange} (w={w})"
        )
        assert guards, _diag(
            "MOD-17",
            tag,
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        bound = 8 * n + 8 * w * math.log2(n) + 128
        assert stats["calls"] <= bound, _diag(
            "MOD-21",
            tag,
            f"cmp calls <= {bound:.0f} (O(n + w log n) expectation, 8n + 8w log2 n + 128)",
            f"cmp calls == {stats['calls']}",
        )
        check_sort_contract(elements, out, lrange, rrange, tag)


def test_mod23_invalid_range_is_immediate_noop():
    elements = byte_elements(0x23A, 17, 6)
    n = len(elements)
    es = len(elements[0])
    invalid = (
        (3, 1),
        (n - 1, 0),
        (n, n),
        (n, SIZE_MAX),
        (0, n),
        (0, SIZE_MAX),
        (2, n + 3),
        (9, 4),
        (SIZE_MAX, SIZE_MAX),
    )
    for lrange, rrange in invalid:
        stats = {"calls": 0}
        tag = (
            f"input=random bytes seed=0x23A n={n} es={es} lead=1; "
            f"lrange={lrange} rrange={rrange} (invalid range)"
        )
        sort_cmp = make_bytewise_cmp(es, stats=stats)
        out, guards = run_pqsort(elements, lrange, rrange, es=es, cmp=sort_cmp, lead=1)
        assert out == elements, _diag(
            "MOD-23",
            tag,
            "elements bit-identical to pre-call state",
            "element bytes modified by invalid-range call",
        )
        assert guards, _diag(
            "MOD-23",
            tag,
            "bytes around the array bit-identical to pre-call state",
            "guard or lead bytes modified",
        )
        assert stats["calls"] == 0, _diag(
            "MOD-23",
            tag,
            "0 cmp calls for an invalid range",
            f"{stats['calls']} cmp calls",
        )


def test_mod24_outside_arrangement_not_required():
    elements = value_elements(random_values(0x24A, 40, 16), 4)
    n = len(elements)
    for lrange, rrange in ((6, 15), (0, n - 1), (20, 20)):
        base_tag = f"input=random seed=0x24A span=16 es=4; n={n} lrange={lrange} rrange={rrange}"
        out1, guards1 = run_pqsort(elements, lrange, rrange)
        out2, guards2 = run_pqsort(elements, lrange, rrange)
        assert guards1, _diag(
            "MOD-17",
            f"{base_tag}; run=1",
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        assert guards2, _diag(
            "MOD-17",
            f"{base_tag}; run=2",
            "bytes outside the array unchanged",
            "guard or lead bytes modified",
        )
        assert out1[lrange : rrange + 1] == out2[lrange : rrange + 1], _diag(
            "MOD-24",
            f"{base_tag}; runs 1 and 2",
            "window slice identical across independent runs (window is determined)",
            "window slices differ between runs",
        )
        check_sort_contract(elements, out1, lrange, rrange, f"{base_tag}; run=1")
        check_sort_contract(elements, out2, lrange, rrange, f"{base_tag}; run=2")
