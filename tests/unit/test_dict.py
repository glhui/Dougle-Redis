import ctypes
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class DictValue(ctypes.Union):
    _fields_ = [
        ("val", ctypes.c_void_p),
        ("u64", ctypes.c_uint64),
        ("s64", ctypes.c_int64),
        ("d", ctypes.c_double),
    ]


class DictEntry(ctypes.Structure):
    pass


DictEntry._fields_ = [
    ("key", ctypes.c_void_p),
    ("v", DictValue),
    ("next", ctypes.POINTER(DictEntry)),
]


class DictType(ctypes.Structure):
    _fields_ = [
        ("hash_function", ctypes.c_void_p),
        ("key_dup", ctypes.c_void_p),
        ("val_dup", ctypes.c_void_p),
        ("key_compare", ctypes.c_void_p),
        ("key_destructor", ctypes.c_void_p),
        ("val_destructor", ctypes.c_void_p),
    ]


class DictHT(ctypes.Structure):
    _fields_ = [
        ("table", ctypes.POINTER(ctypes.POINTER(DictEntry))),
        ("size", ctypes.c_ulong),
        ("sizemask", ctypes.c_ulong),
        ("used", ctypes.c_ulong),
    ]


class Dict(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.POINTER(DictType)),
        ("privdata", ctypes.c_void_p),
        ("ht", DictHT * 2),
        ("rehashidx", ctypes.c_long),
        ("iterators", ctypes.c_ulong),
    ]


class DictIterator(ctypes.Structure):
    _fields_ = [
        ("d", ctypes.POINTER(Dict)),
        ("index", ctypes.c_long),
        ("table", ctypes.c_int),
        ("safe", ctypes.c_int),
        ("entry", ctypes.POINTER(DictEntry)),
        ("next_entry", ctypes.POINTER(DictEntry)),
        ("fingerprint", ctypes.c_longlong),
    ]


HASH_CB = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_void_p)
COMPARE_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
DUP_CB = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
DTOR_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
EMPTY_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
SCAN_FN = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(DictEntry))
BUCKET_FN = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(DictEntry)))


@HASH_CB
def _hash_ptr(key):
    return ((key or 0) * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF


@HASH_CB
def _hash_identity(key):
    return (key or 0) & 0xFFFFFFFFFFFFFFFF


def _addr(callback):
    if callback is None:
        return None
    return ctypes.cast(callback, ctypes.c_void_p).value


def _make_type(
    hash_callback,
    key_dup=None,
    val_dup=None,
    key_compare=None,
    key_destructor=None,
    val_destructor=None,
):
    return DictType(
        _addr(hash_callback),
        _addr(key_dup),
        _addr(val_dup),
        _addr(key_compare),
        _addr(key_destructor),
        _addr(val_destructor),
    )


_DEFAULT_TYPE = _make_type(_hash_ptr)
_KEEP_ALIVE = []


def _load_lib():
    path = os.environ.get("DOUGLE_TEST_LIB") or os.path.join(ROOT, "build", "libdougle_test.so")
    lib = ctypes.CDLL(path)
    entry = ctypes.POINTER(DictEntry)
    entry_ref = ctypes.POINTER(entry)
    symbols = {
        "dict_create": ([ctypes.POINTER(DictType), ctypes.c_void_p], ctypes.POINTER(Dict)),
        "dict_release": ([ctypes.POINTER(Dict)], None),
        "dict_empty": ([ctypes.POINTER(Dict), ctypes.c_void_p], None),
        "dict_expand": ([ctypes.POINTER(Dict), ctypes.c_ulong], ctypes.c_int),
        "dict_resize": ([ctypes.POINTER(Dict)], ctypes.c_int),
        "dict_find": ([ctypes.POINTER(Dict), ctypes.c_void_p], entry),
        "dict_fetch_value": ([ctypes.POINTER(Dict), ctypes.c_void_p], ctypes.c_void_p),
        "dict_get_hash": ([ctypes.POINTER(Dict), ctypes.c_void_p], ctypes.c_uint64),
        "dict_find_entry_ref_by_ptr_and_hash": (
            [ctypes.POINTER(Dict), ctypes.c_void_p, ctypes.c_uint64],
            entry_ref,
        ),
        "dict_add": ([ctypes.POINTER(Dict), ctypes.c_void_p, ctypes.c_void_p], ctypes.c_int),
        "dict_add_raw": (
            [ctypes.POINTER(Dict), ctypes.c_void_p, entry_ref],
            entry,
        ),
        "dict_add_or_find": ([ctypes.POINTER(Dict), ctypes.c_void_p], entry),
        "dict_replace": (
            [ctypes.POINTER(Dict), ctypes.c_void_p, ctypes.c_void_p],
            ctypes.c_int,
        ),
        "dict_delete": ([ctypes.POINTER(Dict), ctypes.c_void_p], ctypes.c_int),
        "dict_unlink": ([ctypes.POINTER(Dict), ctypes.c_void_p], entry),
        "dict_free_unlinked_entry": ([ctypes.POINTER(Dict), entry], None),
        "dict_get_iterator": ([ctypes.POINTER(Dict)], ctypes.POINTER(DictIterator)),
        "dict_get_safe_iterator": ([ctypes.POINTER(Dict)], ctypes.POINTER(DictIterator)),
        "dict_next": ([ctypes.POINTER(DictIterator)], entry),
        "dict_release_iterator": ([ctypes.POINTER(DictIterator)], None),
        "dict_get_random_key": ([ctypes.POINTER(Dict)], entry),
        "dict_get_some_keys": (
            [ctypes.POINTER(Dict), entry_ref, ctypes.c_uint],
            ctypes.c_uint,
        ),
        "dict_scan": (
            [
                ctypes.POINTER(Dict),
                ctypes.c_ulong,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ],
            ctypes.c_ulong,
        ),
        "dict_rehash": ([ctypes.POINTER(Dict), ctypes.c_int], ctypes.c_int),
        "dict_rehash_milliseconds": ([ctypes.POINTER(Dict), ctypes.c_int], ctypes.c_int),
        "dict_enable_resize": ([], None),
        "dict_disable_resize": ([], None),
        "dict_gen_hash_function": ([ctypes.c_void_p, ctypes.c_int], ctypes.c_uint64),
        "dict_gen_case_hash_function": ([ctypes.c_void_p, ctypes.c_int], ctypes.c_uint64),
        "dict_set_hash_function_seed": ([ctypes.POINTER(ctypes.c_uint8)], None),
        "dict_get_hash_function_seed": ([], ctypes.POINTER(ctypes.c_uint8)),
        "dict_get_stats": (
            [ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(Dict)],
            None,
        ),
        "siphash": (
            [
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_ubyte),
            ],
            ctypes.c_uint64,
        ),
        "siphash_nocase": (
            [
                ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_ubyte),
            ],
            ctypes.c_uint64,
        ),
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


@pytest.fixture(autouse=True)
def _guard():
    if _MISSING:
        pytest.fail(f"libdougle_test.so missing dict symbols: {', '.join(_MISSING)}")
    seed_ptr = lib.dict_get_hash_function_seed()
    original_seed = ctypes.string_at(seed_ptr, 16)
    yield
    restored = (ctypes.c_uint8 * 16)(*original_seed)
    lib.dict_set_hash_function_seed(ctypes.cast(restored, ctypes.POINTER(ctypes.c_uint8)))
    lib.dict_enable_resize()


def _new(dtype=None):
    table_type = _DEFAULT_TYPE if dtype is None else dtype
    _KEEP_ALIVE.append(table_type)
    d = lib.dict_create(ctypes.byref(table_type), None)
    assert d
    return d


def _size(d):
    return d.contents.ht[0].used + d.contents.ht[1].used


def _rehashing(d):
    return d.contents.rehashidx != -1


def _drain_rehash(d):
    for _ in range(10000):
        if not _rehashing(d):
            return
        lib.dict_rehash(d, 8)
    raise AssertionError("rehashing did not complete")


def _add_key(d, key, val=0):
    assert lib.dict_add(d, key, val) == 0


def _iter_entries(d, safe=False):
    iterator = lib.dict_get_safe_iterator(d) if safe else lib.dict_get_iterator(d)
    assert iterator
    keys = []
    try:
        while True:
            entry = lib.dict_next(iterator)
            if not entry:
                break
            keys.append(entry.contents.key)
    finally:
        lib.dict_release_iterator(iterator)
    return keys


def _set_seed(seed_bytes):
    seed = (ctypes.c_uint8 * 16).from_buffer_copy(seed_bytes)
    lib.dict_set_hash_function_seed(ctypes.cast(seed, ctypes.POINTER(ctypes.c_uint8)))


def _input_buffer(data):
    if not data:
        return None
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    _KEEP_ALIVE.append(buf)
    return buf


def test_create_release_memory_accounting():
    before = lib.zmalloc_used_memory()
    d = _new()
    try:
        assert lib.zmalloc_used_memory() >= before + ctypes.sizeof(Dict)
        assert _size(d) == 0
        assert d.contents.rehashidx == -1
        assert d.contents.ht[0].size == 0
        assert d.contents.ht[1].size == 0
        assert d.contents.iterators == 0
        assert not d.contents.ht[0].table
    finally:
        lib.dict_release(d)
    assert lib.zmalloc_used_memory() == before


def test_add_find_fetch_delete_duplicates():
    before = lib.zmalloc_used_memory()
    d = _new()
    key1 = 0x101
    key2 = 0x102
    val1 = 0xA01
    val2 = 0xA02
    try:
        assert not lib.dict_find(d, key1)
        assert lib.dict_fetch_value(d, key1) is None
        assert lib.dict_add(d, key1, val1) == 0
        assert lib.dict_add(d, key1, val2) == 1
        assert lib.dict_fetch_value(d, key1) == val1
        found = lib.dict_find(d, key1)
        assert found
        assert found.contents.key == key1
        assert found.contents.v.val == val1
        assert _size(d) == 1
        assert lib.dict_get_hash(d, key1) == _hash_ptr(key1)
        ref = lib.dict_find_entry_ref_by_ptr_and_hash(d, key1, lib.dict_get_hash(d, key1))
        assert ref
        assert ref.contents.contents.key == key1
        assert ref.contents.contents.v.val == val1
        assert not lib.dict_find_entry_ref_by_ptr_and_hash(d, key2, 0xFFFFFFFF)
        assert lib.dict_add(d, key2, val2) == 0
        assert lib.dict_delete(d, key1) == 0
        assert lib.dict_fetch_value(d, key1) is None
        assert lib.dict_delete(d, key1) == 1
        assert _size(d) == 1
    finally:
        lib.dict_release(d)
    assert lib.zmalloc_used_memory() == before


def test_add_raw_add_or_find_existing():
    d = _new()
    key1 = 0x201
    key2 = 0x202
    key3 = 0x203
    val1 = 0xB01
    try:
        existing = ctypes.POINTER(DictEntry)()
        entry = lib.dict_add_raw(d, key1, ctypes.byref(existing))
        assert entry, "first_entry"
        entry.contents.v.val = val1
        duplicate = lib.dict_add_raw(d, key1, ctypes.byref(existing))
        assert not duplicate, "duplicate_returned"
        assert existing, "existing_after_duplicate"
        assert existing.contents.key == key1, "existing_key"
        assert existing.contents.v.val == val1, "existing_val"
        second = lib.dict_add_raw(d, key2, None)
        assert second, "second_add"
        second.contents.v.val = val1 + 1
        assert not lib.dict_add_raw(d, key2, None), "second_duplicate"
        found1 = lib.dict_find(d, key1)
        assert found1, "find_key1_before_add_or_find"
        assert lib.dict_fetch_value(d, key1) == val1, "fetch_key1_before_add_or_find"
        held = lib.dict_add_or_find(d, key1)
        assert held, "held_add_or_find"
        assert (
            ctypes.cast(held, ctypes.c_void_p).value == ctypes.cast(existing, ctypes.c_void_p).value
        ), "held_addr"
        created = lib.dict_add_or_find(d, key3)
        assert created, "created_add_or_find"
        assert created.contents.key == key3
        created.contents.v.val = val1 + 2
        assert lib.dict_fetch_value(d, key3) == val1 + 2
        assert _size(d) == 3
    finally:
        lib.dict_release(d)


def test_replace_frees_old_value():
    freed_values = []

    @DTOR_CB
    def value_dtor(privdata, obj):
        freed_values.append(obj)

    dtype = _make_type(_hash_ptr, val_destructor=value_dtor)
    d = _new(dtype)
    key1 = 0x301
    key2 = 0x302
    try:
        assert lib.dict_replace(d, key1, 0xC01) == 1
        assert freed_values == []
        assert lib.dict_replace(d, key1, 0xC02) == 0
        assert freed_values == [0xC01]
        assert lib.dict_fetch_value(d, key1) == 0xC02
        assert lib.dict_replace(d, key2, 0xC03) == 1
        assert freed_values == [0xC01]
        assert lib.dict_delete(d, key1) == 0
        assert freed_values == [0xC01, 0xC02]
    finally:
        lib.dict_release(d)
    assert sorted(freed_values) == [0xC01, 0xC02, 0xC03]


def test_unlink_and_free_unlinked_entry():
    freed_keys = []
    freed_values = []

    @DTOR_CB
    def key_dtor(privdata, obj):
        freed_keys.append(obj)

    @DTOR_CB
    def value_dtor(privdata, obj):
        freed_values.append(obj)

    dtype = _make_type(_hash_ptr, key_destructor=key_dtor, val_destructor=value_dtor)
    d = _new(dtype)
    key1 = 0x401
    key2 = 0x402
    try:
        _add_key(d, key1, 0xD01)
        _add_key(d, key2, 0xD02)
        unlinked = lib.dict_unlink(d, key1)
        assert unlinked
        assert unlinked.contents.key == key1
        assert unlinked.contents.v.val == 0xD01
        assert freed_keys == []
        assert freed_values == []
        assert _size(d) == 1
        assert not lib.dict_unlink(d, key1)
        lib.dict_free_unlinked_entry(d, unlinked)
        assert freed_keys == [key1]
        assert freed_values == [0xD01]
        lib.dict_free_unlinked_entry(d, None)
        assert len(freed_keys) == 1
        assert lib.dict_delete(d, key2) == 0
        assert freed_keys == [key1, key2]
        assert freed_values == [0xD01, 0xD02]
    finally:
        lib.dict_release(d)
    assert len(freed_keys) == 2


def test_empty_frees_both_tables_and_calls_callback():
    freed_keys = []
    freed_values = []
    progress_calls = []

    @DTOR_CB
    def key_dtor(privdata, obj):
        freed_keys.append(obj)

    @DTOR_CB
    def value_dtor(privdata, obj):
        freed_values.append(obj)

    @EMPTY_CB
    def progress(privdata):
        progress_calls.append(privdata)

    dtype = _make_type(_hash_identity, key_destructor=key_dtor, val_destructor=value_dtor)
    d = _new(dtype)
    try:
        for i in range(1, 7):
            _add_key(d, i, 0xE00 + i)
        assert _size(d) == 6
        used_with_entries = lib.zmalloc_used_memory()
        lib.dict_empty(d, _addr(progress))
        assert sorted(freed_keys) == list(range(1, 7))
        assert len(freed_values) == 6
        assert progress_calls
        assert _size(d) == 0
        assert d.contents.ht[0].size == 0
        assert d.contents.ht[1].size == 0
        assert not d.contents.ht[0].table
        assert not d.contents.ht[1].table
        assert not _rehashing(d)
        assert lib.zmalloc_used_memory() < used_with_entries
        lib.dict_empty(d, None)
        assert len(freed_keys) == 6
    finally:
        lib.dict_release(d)
    assert len(freed_keys) == 6


def test_expand_initial_power_of_two_and_errors():
    d = _new()
    try:
        assert lib.dict_expand(d, 1) == 0
        assert d.contents.ht[0].size == 4
        assert d.contents.ht[0].sizemask == 3
        assert d.contents.ht[0].used == 0
        assert not _rehashing(d)
    finally:
        lib.dict_release(d)

    d2 = _new(_make_type(_hash_identity))
    try:
        for key in (1, 2, 3, 4):
            _add_key(d2, key, 0xF00 + key)
        _add_key(d2, 5, 0xF05)
        assert _rehashing(d2)
        assert lib.dict_expand(d2, 64) == 1
        _drain_rehash(d2)
        assert lib.dict_expand(d2, 1) == 1
        assert lib.dict_expand(d2, 9) == 0
        assert _rehashing(d2)
        assert d2.contents.ht[1].size == 16
    finally:
        lib.dict_release(d2)


def test_resize_disable_enable_and_shrink():
    d = _new(_make_type(_hash_identity))
    try:
        for key in range(1, 21):
            _add_key(d, key, 0x1100 + key)
        _drain_rehash(d)
        for key in range(1, 19):
            assert lib.dict_delete(d, key) == 0
        _drain_rehash(d)
        assert _size(d) == 2
        assert d.contents.ht[0].size > 4
        lib.dict_disable_resize()
        try:
            assert lib.dict_resize(d) == 1
        finally:
            lib.dict_enable_resize()
        assert lib.dict_resize(d) == 0
        assert _rehashing(d)
        assert d.contents.ht[1].size == 4
        _drain_rehash(d)
        assert d.contents.ht[0].size == 4
        assert _size(d) == 2
        assert lib.dict_fetch_value(d, 19) == 0x1100 + 19
        assert lib.dict_fetch_value(d, 20) == 0x1100 + 20
    finally:
        lib.dict_release(d)


def test_rehash_progress_and_auto_pause():
    d = _new(_make_type(_hash_identity))
    try:
        for key in (1, 2, 3, 4):
            _add_key(d, key, 0x1200 + key)
        _add_key(d, 5, 0x1205)
        assert _rehashing(d)
        assert d.contents.rehashidx == 0
        assert lib.dict_rehash(d, 1) == 1
        assert d.contents.rehashidx == 1
        assert d.contents.ht[0].used == 3
        safe = lib.dict_get_safe_iterator(d)
        assert safe
        first = lib.dict_next(safe)
        assert first
        assert d.contents.iterators == 1
        index_before = d.contents.rehashidx
        assert lib.dict_find(d, 5)
        assert d.contents.rehashidx == index_before
        lib.dict_release_iterator(safe)
        assert d.contents.iterators == 0
        assert lib.dict_find(d, 5)
        assert not _rehashing(d) or d.contents.rehashidx > index_before
        assert lib.dict_rehash(d, 100) == 0
        assert not _rehashing(d)
        assert d.contents.ht[0].size == 8
        assert d.contents.ht[0].used == 5
        assert d.contents.ht[1].size == 0
        for key in (1, 2, 3, 4, 5):
            assert lib.dict_fetch_value(d, key) == 0x1200 + key
    finally:
        lib.dict_release(d)


def test_rehash_empty_bucket_visit_budget():
    far_key = 777

    @HASH_CB
    def sparse_hash(key):
        if key == far_key:
            return 900
        return 0

    d = _new(_make_type(sparse_hash))
    try:
        assert lib.dict_expand(d, 1024) == 0
        assert d.contents.ht[0].size == 1024
        _add_key(d, far_key, 0x1300)
        assert not _rehashing(d)
        assert lib.dict_expand(d, 2048) == 0
        assert _rehashing(d)
        assert lib.dict_rehash(d, 1) == 1
        skipped = d.contents.rehashidx
        assert 0 < skipped <= 10
        assert d.contents.ht[0].used == 1
        assert lib.dict_rehash(d, 100) == 0
        assert not _rehashing(d)
        assert d.contents.ht[0].size == 2048
        assert d.contents.ht[0].used == 1
        assert lib.dict_fetch_value(d, far_key) == 0x1300
    finally:
        lib.dict_release(d)


def test_rehash_milliseconds_contract():
    d = _new(_make_type(_hash_identity))
    try:
        keys = list(range(1, 31))
        for key in keys:
            _add_key(d, key, 0x1400 + key)
        _drain_rehash(d)
        assert lib.dict_expand(d, 256) == 0
        assert _rehashing(d)
        elapsed = lib.dict_rehash_milliseconds(d, 5)
        assert isinstance(elapsed, int)
        assert elapsed >= 0
        for _ in range(1000):
            if not _rehashing(d):
                break
            lib.dict_rehash_milliseconds(d, 1)
        assert not _rehashing(d)
        for key in keys:
            assert lib.dict_fetch_value(d, key) == 0x1400 + key
        assert lib.dict_rehash_milliseconds(d, 0) == 0
    finally:
        lib.dict_release(d)


def test_iterators_cover_tables_and_release_state():
    d = _new(_make_type(_hash_identity))
    try:
        keys = list(range(1, 51))
        for key in keys:
            _add_key(d, key, 0x1500 + key)
        _drain_rehash(d)
        assert lib.dict_expand(d, d.contents.ht[0].size * 2) == 0
        assert _rehashing(d)
        unsafe_keys = _iter_entries(d, safe=False)
        assert sorted(unsafe_keys) == keys
        assert d.contents.iterators == 0
        safe = lib.dict_get_safe_iterator(d)
        assert safe
        collected = []
        try:
            while True:
                entry = lib.dict_next(safe)
                if not entry:
                    break
                if not collected:
                    assert d.contents.iterators == 1
                collected.append(entry.contents.key)
        finally:
            lib.dict_release_iterator(safe)
        assert sorted(collected) == keys
        assert d.contents.iterators == 0
        empty = _new()
        try:
            unarmed = lib.dict_get_iterator(empty)
            lib.dict_release_iterator(unarmed)
            keys_empty = _iter_entries(empty, safe=True)
            assert keys_empty == []
            assert empty.contents.iterators == 0
        finally:
            lib.dict_release(empty)
    finally:
        lib.dict_release(d)


def test_random_and_some_keys():
    empty = _new()
    try:
        assert not lib.dict_get_random_key(empty)
        assert lib.dict_get_some_keys(empty, None, 0) == 0
        assert lib.dict_get_some_keys(empty, None, 5) == 0
    finally:
        lib.dict_release(empty)

    d = _new(_make_type(_hash_identity))
    keys = list(range(1, 81))
    try:
        for key in keys:
            _add_key(d, key, 0x1600 + key)
        key_set = set(keys)
        for _ in range(120):
            entry = lib.dict_get_random_key(d)
            assert entry
            assert entry.contents.key in key_set
        assert lib.dict_get_some_keys(d, None, 0) == 0
        result = (ctypes.POINTER(DictEntry) * 7)()
        got = lib.dict_get_some_keys(d, result, 7)
        assert 0 <= got <= 7
        for i in range(got):
            entry = result[i]
            assert entry
            assert entry.contents.key in key_set
    finally:
        lib.dict_release(d)


def test_scan_stable_and_during_rehash():
    d = _new(_make_type(_hash_identity))
    keys = set(range(1, 61))
    scanned = []
    bucket_calls = []

    @SCAN_FN
    def scan_cb(privdata, entry):
        scanned.append(entry.contents.key)

    @BUCKET_FN
    def bucket_cb(privdata, bucketref):
        bucket_calls.append(bool(bucketref))

    try:
        for key in keys:
            _add_key(d, key, 0x1700 + key)
        _drain_rehash(d)
        cursor = 0
        for _ in range(10000):
            cursor = lib.dict_scan(d, cursor, _addr(scan_cb), _addr(bucket_cb), None)
            if cursor == 0:
                break
        assert cursor == 0
        assert set(scanned) == keys
        assert bucket_calls
        assert all(bucket_calls)

        assert lib.dict_expand(d, d.contents.ht[0].size * 2) == 0
        assert _rehashing(d)
        scanned.clear()
        cursor = 0
        for step in range(10000):
            cursor = lib.dict_scan(d, cursor, _addr(scan_cb), None, None)
            if step % 2 == 0 and _rehashing(d):
                lib.dict_rehash(d, 1)
            if cursor == 0:
                break
        assert cursor == 0
        assert keys <= set(scanned)
    finally:
        lib.dict_release(d)

    empty = _new()
    try:
        assert lib.dict_scan(empty, 0, None, None, None) == 0
    finally:
        lib.dict_release(empty)


def test_stats_output_and_truncation():
    before = lib.zmalloc_used_memory()
    d = _new(_make_type(_hash_identity))
    try:
        for key in range(1, 13):
            _add_key(d, key, 0x1800 + key)
        assert lib.zmalloc_used_memory() > before
        _drain_rehash(d)
        buf = ctypes.create_string_buffer(8192)
        lib.dict_get_stats(ctypes.cast(buf, ctypes.c_void_p), len(buf), d)
        text = buf.value.decode()
        assert "Hash table 0 stats (main hash table):" in text
        assert "table size:" in text
        assert "number of elements: 12" in text
        assert "different slots:" in text
        assert "max chain length:" in text
        assert "avg chain length (counted):" in text
        assert "avg chain length (computed):" in text
        assert "Chain length distribution:" in text

        _drain_rehash(d)
        assert lib.dict_expand(d, d.contents.ht[0].size * 2) == 0
        assert _rehashing(d)
        rehash_buf = ctypes.create_string_buffer(16384)
        lib.dict_get_stats(ctypes.cast(rehash_buf, ctypes.c_void_p), len(rehash_buf), d)
        rehash_text = rehash_buf.value.decode()
        assert "Hash table 0 stats" in rehash_text
        assert "Hash table 1 stats (rehashing target):" in rehash_text

        small = (ctypes.c_char * 16)()
        lib.dict_get_stats(small, 16, d)
        raw = bytes(small)
        assert b"\x00" in raw
        assert raw.index(0) <= 15
        lib.dict_get_stats(None, 0, d)
        lib.dict_get_stats(ctypes.cast(small, ctypes.c_void_p), 0, d)
    finally:
        lib.dict_release(d)
    assert lib.zmalloc_used_memory() == before


def test_hash_functions_seed_and_zero_length():
    seed_ptr = lib.dict_get_hash_function_seed()
    original = ctypes.string_at(seed_ptr, 16)
    assert len(original) == 16

    hello_buf = ctypes.create_string_buffer(b"hello", 6)
    upper_buf = ctypes.create_string_buffer(b"HeLLo", 6)
    binary_buf = (ctypes.c_ubyte * 7)(0, 1, 2, 255, 4, 5, 0)
    hello_addr = ctypes.addressof(hello_buf)
    upper_addr = ctypes.addressof(upper_buf)
    binary_addr = ctypes.addressof(binary_buf)

    seed_a = (ctypes.c_uint8 * 16)(*range(16))
    seed_b = (ctypes.c_uint8 * 16)(*range(16, 32))
    lib.dict_set_hash_function_seed(ctypes.cast(seed_a, ctypes.POINTER(ctypes.c_uint8)))
    assert ctypes.string_at(lib.dict_get_hash_function_seed(), 16) == bytes(range(16))
    hash_hello_a = lib.dict_gen_hash_function(hello_addr, 5)
    assert hash_hello_a == lib.dict_gen_hash_function(hello_addr, 5)
    assert lib.dict_gen_case_hash_function(upper_addr, 5) == lib.dict_gen_hash_function(
        hello_addr, 5
    )
    assert lib.dict_gen_hash_function(upper_addr, 5) != hash_hello_a
    hash_binary_full = lib.dict_gen_hash_function(binary_addr, 7)
    assert hash_binary_full == lib.dict_gen_hash_function(binary_addr, 7)
    assert hash_binary_full != lib.dict_gen_hash_function(binary_addr, 3)

    seed_a[0] = 0xFF
    assert lib.dict_gen_hash_function(hello_addr, 5) == hash_hello_a
    lib.dict_set_hash_function_seed(ctypes.cast(seed_b, ctypes.POINTER(ctypes.c_uint8)))
    assert lib.dict_gen_hash_function(hello_addr, 5) != hash_hello_a

    empty_normal = lib.dict_gen_hash_function(None, 0)
    empty_case = lib.dict_gen_case_hash_function(None, 0)
    assert empty_normal == empty_case
    assert empty_normal == lib.dict_gen_hash_function(None, 0)


def test_mod_hash_03_seed_zero_before_first_set():
    child = (
        "import ctypes, sys\n"
        "lib = ctypes.CDLL(sys.argv[1])\n"
        "lib.dict_get_hash_function_seed.restype = ctypes.POINTER(ctypes.c_uint8)\n"
        "seed = lib.dict_get_hash_function_seed()\n"
        "sys.exit(0 if ctypes.string_at(seed, 16) == bytes(16) else 1)\n"
    )
    lib_path = os.environ.get("DOUGLE_TEST_LIB") or os.path.join(ROOT, "build", "libdougle_test.so")
    result = subprocess.run(
        [sys.executable, "-c", child, lib_path],
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0


def test_mod_hash_03_seed_internal_storage_pointer():
    first = ctypes.cast(lib.dict_get_hash_function_seed(), ctypes.c_void_p).value
    again = ctypes.cast(lib.dict_get_hash_function_seed(), ctypes.c_void_p).value
    assert first == again

    pattern = bytes(range(0x40, 0x50))
    _set_seed(pattern)
    after_set = ctypes.cast(lib.dict_get_hash_function_seed(), ctypes.c_void_p).value
    assert after_set == first
    assert ctypes.string_at(lib.dict_get_hash_function_seed(), 16) == pattern


def test_mod_hash_01_02_delegates_to_siphash_module():
    corpus = (
        b"",
        b"hello world",
        b"HELLO world",
        b"a\x00b",
        b"\x00" * 9,
        bytes(range(256)),
        bytes(range(255, -1, -1)),
    )
    seeds = (
        bytes(16),
        bytes(range(16)),
        b"1234567812345678",
        b"\xff" * 16,
        bytes(range(0x80, 0x90)),
    )
    for seed in seeds:
        _set_seed(seed)
        key_ptr = lib.dict_get_hash_function_seed()
        for data in corpus:
            data_buf = _input_buffer(data)
            data_addr = ctypes.addressof(data_buf) if data_buf else None
            expected = lib.siphash(data_buf, len(data), key_ptr)
            assert lib.dict_gen_hash_function(data_addr, len(data)) == expected
            expected_nocase = lib.siphash_nocase(data_buf, len(data), key_ptr)
            assert lib.dict_gen_case_hash_function(data_addr, len(data)) == expected_nocase


def test_mod_hash_05_06_golden_vectors():
    lower_addr = ctypes.addressof(_input_buffer(b"hello world"))
    upper_addr = ctypes.addressof(_input_buffer(b"HELLO world"))

    _set_seed(b"1234567812345678")
    kb_lower = lib.dict_gen_hash_function(lower_addr, 11)
    assert kb_lower == 0x89CB5E38DAE0F000
    assert lib.dict_gen_case_hash_function(upper_addr, 11) == 0x89CB5E38DAE0F000
    kb_upper = lib.dict_gen_hash_function(upper_addr, 11)
    assert kb_upper == 0x43EF12F6E85055DC
    assert kb_upper != kb_lower

    _set_seed(bytes(range(16)))
    ka_lower = lib.dict_gen_hash_function(lower_addr, 11)
    assert ka_lower == 0xB91B8E97A1658E27
    assert ka_lower != kb_lower


def test_mod_hash_04_determinism_binary_safety_length():
    _set_seed(bytes(range(0x10, 0x20)))
    payload = b"ab\x00\x00cd\x00\xff"
    base_addr = ctypes.addressof(_input_buffer(payload))
    expected = lib.dict_gen_hash_function(base_addr, 8)
    for _ in range(5):
        assert lib.dict_gen_hash_function(base_addr, 8) == expected
    assert lib.dict_gen_case_hash_function(base_addr, 8) == expected

    for pos in range(8):
        variant = bytearray(payload)
        variant[pos] ^= 0x01
        variant_addr = ctypes.addressof(_input_buffer(bytes(variant)))
        assert lib.dict_gen_hash_function(variant_addr, 8) != expected

    by_length = {lib.dict_gen_hash_function(base_addr, length) for length in range(9)}
    assert len(by_length) == 9


def test_mod_hash_07_zero_length_null_and_pointer_agree():
    probe_addr = ctypes.addressof(_input_buffer(b"12345678"))
    empty_values = set()
    for seed in (bytes(16), bytes(range(16)), b"1234567812345678", b"\xff" * 16):
        _set_seed(seed)
        via_null = lib.dict_gen_hash_function(None, 0)
        via_pointer = lib.dict_gen_hash_function(probe_addr, 0)
        assert via_null == via_pointer
        assert via_null == lib.dict_gen_hash_function(None, 0)
        case_null = lib.dict_gen_case_hash_function(None, 0)
        case_pointer = lib.dict_gen_case_hash_function(probe_addr, 0)
        assert case_null == case_pointer == via_null
        empty_values.add(via_null)
    assert len(empty_values) == 4


def test_mod_hash_09_time_grows_with_length():
    payload = os.urandom(1 << 20)
    buf_addr = ctypes.addressof(_input_buffer(payload))
    seed_buf = (ctypes.c_uint8 * 16).from_buffer_copy(bytes(range(16)))
    seed_ptr = ctypes.cast(seed_buf, ctypes.POINTER(ctypes.c_uint8))
    lib.dict_set_hash_function_seed(seed_ptr)

    def best_time(length, repeats=3):
        best = None
        for _ in range(repeats):
            started = time.perf_counter()
            lib.dict_gen_hash_function(buf_addr, length)
            elapsed = time.perf_counter() - started
            if best is None or elapsed < best:
                best = elapsed
        return best

    lib.dict_gen_hash_function(buf_addr, 1 << 12)
    small = best_time(1 << 12)
    medium = best_time(1 << 16)
    large = best_time(1 << 20)
    assert small < medium < large
    assert large >= 8 * small

    started = time.perf_counter()
    for _ in range(512):
        lib.dict_set_hash_function_seed(seed_ptr)
        lib.dict_get_hash_function_seed()
    assert time.perf_counter() - started < 1.0


def test_zero_key_compare_and_dup_callbacks():
    compare_calls = []
    key_dup_calls = []
    val_dup_calls = []
    key1 = 0x901
    key2 = 0x902
    key3 = 0x903

    @HASH_CB
    def constant_hash(key):
        return 0

    @COMPARE_CB
    def compare_keys(privdata, first, second):
        compare_calls.append((privdata, first, second))
        return int(
            (first == key1 and second == key2)
            or (first == key2 and second == key1)
            or first == second
        )

    @DUP_CB
    def key_dup(privdata, key):
        key_dup_calls.append(key)
        return key

    @DUP_CB
    def val_dup(privdata, val):
        val_dup_calls.append(val)
        return val

    dtype = _make_type(
        constant_hash,
        key_dup=key_dup,
        val_dup=val_dup,
        key_compare=compare_keys,
    )
    d = _new(dtype)
    try:
        _add_key(d, key1, 0x1901)
        assert key_dup_calls == [key1]
        assert val_dup_calls == [0x1901]
        assert lib.dict_fetch_value(d, key2) == 0x1901
        assert compare_calls
        assert lib.dict_add(d, key2, 0x1902) == 1
        assert key_dup_calls == [key1]
        assert val_dup_calls == [0x1901]
        assert lib.dict_replace(d, key2, 0x1903) == 0
        assert val_dup_calls == [0x1901, 0x1903]
        assert lib.dict_fetch_value(d, key1) == 0x1903
        assert lib.dict_replace(d, key3, 0x1904) == 1
        assert key_dup_calls == [key1, key3]
        assert val_dup_calls == [0x1901, 0x1903, 0x1904]
        assert _size(d) == 2
    finally:
        lib.dict_release(d)
