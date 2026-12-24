"""Contract tests for ds/adlist (specs/adlist.md).

ADLIST-01..ADLIST-19 cover the section 2 interface semantics, ADLIST-21..ADLIST-24
the numbered allocation-failure contracts via a compiled probe, and ADLIST-25 the
duplicate-hook failure rollback shared with the ADLIST-13 suite.
"""

import ctypes
import os
import random
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC_DIR = os.path.join(ROOT, "src")
PROBE_SRC = os.path.join(ROOT, "tests", "unit", "adlist_oom_probe.c")

LIST_START_HEAD = 0
LIST_START_TAIL = 1

PROBE_VALUE_HEAD = 0x5A01
PROBE_VALUE_TAIL = 0x5A02
PROBE_ITER_V0 = 0x5B01
PROBE_ITER_V1 = 0x5B02
PROBE_ITER_V2 = 0x5B03
PROBE_DUP_V0 = 0x5C01
PROBE_DUP_V1 = 0x5C02
PROBE_DUP_V2 = 0x5C03

PROBE_SCN_ADD_INSERT = 0
PROBE_SCN_CREATE_FAIL = 1
PROBE_SCN_ITER_FAIL = 2
PROBE_SCN_DUP_HEADER_FAIL = 3
PROBE_SCN_DUP_NODE_HOOKED = 4
PROBE_SCN_DUP_NODE_SHARED = 5
PROBE_SCN_DUP_NODE_NOFREE = 6

_PROBE_FIELDS = (
    "scenario",
    "op0_nonnull",
    "op1_nonnull",
    "op2_nonnull",
    "list_len",
    "value0",
    "value1",
    "value2",
    "link_errors",
    "freed_count",
    "freed_copied",
    "freed_orphan",
    "freed_shared",
    "iter_cached_ok",
    "iter_direction_ok",
    "iter_drain_len",
    "iter_drain_value",
    "used_before",
    "used_after",
)


class ListNode(ctypes.Structure):
    _fields_ = [
        ("previous", ctypes.c_void_p),
        ("next", ctypes.c_void_p),
        ("value", ctypes.c_void_p),
    ]


class ListIterator(ctypes.Structure):
    _fields_ = [
        ("next", ctypes.c_void_p),
        ("direction", ctypes.c_int),
    ]


class List(ctypes.Structure):
    _fields_ = [
        ("head", ctypes.c_void_p),
        ("tail", ctypes.c_void_p),
        ("duplicate", ctypes.c_void_p),
        ("free", ctypes.c_void_p),
        ("match", ctypes.c_void_p),
        ("len", ctypes.c_ulong),
    ]


DUP_CB = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)
FREE_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
MATCH_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

_KEEP_ALIVE = []


def _load_lib():
    path = os.environ.get("DOUGLE_TEST_LIB") or os.path.join(ROOT, "build", "libdougle_test.so")
    lib = ctypes.CDLL(path)
    symbols = {
        "list_create": ([], ctypes.POINTER(List)),
        "list_release": ([ctypes.POINTER(List)], None),
        "list_empty": ([ctypes.POINTER(List)], None),
        "list_add_node_to_head": ([ctypes.POINTER(List), ctypes.c_void_p], ctypes.POINTER(List)),
        "list_add_node_to_tail": ([ctypes.POINTER(List), ctypes.c_void_p], ctypes.POINTER(List)),
        "list_insert_node": (
            [ctypes.POINTER(List), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int],
            ctypes.POINTER(List),
        ),
        "list_delete_node": ([ctypes.POINTER(List), ctypes.c_void_p], None),
        "list_get_iterator": ([ctypes.POINTER(List), ctypes.c_int], ctypes.POINTER(ListIterator)),
        "list_iterator_next": ([ctypes.POINTER(ListIterator)], ctypes.c_void_p),
        "list_release_iterator": ([ctypes.POINTER(ListIterator)], None),
        "list_rewind": ([ctypes.POINTER(List), ctypes.POINTER(ListIterator)], None),
        "list_rewind_to_tail": ([ctypes.POINTER(List), ctypes.POINTER(ListIterator)], None),
        "list_duplicate": ([ctypes.POINTER(List)], ctypes.POINTER(List)),
        "list_search_key": ([ctypes.POINTER(List), ctypes.c_void_p], ctypes.c_void_p),
        "list_index": ([ctypes.POINTER(List), ctypes.c_long], ctypes.c_void_p),
        "list_rotate_tail_to_head": ([ctypes.POINTER(List)], None),
        "list_rotate_head_to_tail": ([ctypes.POINTER(List)], None),
        "list_join": ([ctypes.POINTER(List), ctypes.POINTER(List)], None),
        "zmalloc": ([ctypes.c_size_t], ctypes.c_void_p),
        "zfree": ([ctypes.c_void_p], None),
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
def _memory_guard():
    if _MISSING:
        pytest.fail(f"libdougle_test.so missing adlist symbols: {', '.join(_MISSING)}")
    before = lib.zmalloc_used_memory()
    yield
    after = lib.zmalloc_used_memory()
    assert after == before, (
        f"DIAG: ADLIST-19; input=autouse guard; expected used={before}; actual used={after}"
    )


def _addr(callback):
    return ctypes.cast(callback, ctypes.c_void_p).value


def _node(address):
    if address is None:
        return None
    return ctypes.cast(ctypes.c_void_p(address), ctypes.POINTER(ListNode))


def _brief(values, other):
    diff = None
    for index in range(min(len(values), len(other))):
        if values[index] != other[index]:
            diff = index
            break
    if diff is None and len(values) != len(other):
        diff = min(len(values), len(other))
    return f"len={len(values)} first4={values[:4]} first_diff={diff}"


def _sorted_values(values):
    return sorted(values, key=lambda item: (item is None, 0 if item is None else item))


def _walk(lst, from_head=True):
    values = []
    address = lst.contents.head if from_head else lst.contents.tail
    limit = min(lst.contents.len + 2, 4096)
    while address is not None and len(values) < limit:
        node = _node(address)
        values.append(node.contents.value)
        address = node.contents.next if from_head else node.contents.previous
    return values


def _addresses(lst):
    addresses = []
    address = lst.contents.head
    limit = min(lst.contents.len + 2, 4096)
    while address is not None and len(addresses) < limit:
        addresses.append(address)
        address = _node(address).contents.next
    return addresses


def _new_list():
    lst = lib.list_create()
    assert lst, "DIAG: ADLIST-01; input=fresh create; expected=non-NULL list; actual=NULL"
    return lst


def _expect_same_handle(result, lst, clause, scenario):
    got = ctypes.cast(result, ctypes.c_void_p).value
    want = ctypes.cast(lst, ctypes.c_void_p).value
    assert got == want, (
        f"DIAG: {clause}; input={scenario}; expected handle={want}; actual handle={got}"
    )


def _build(values, clause):
    lst = _new_list()
    for value in values:
        _expect_same_handle(
            lib.list_add_node_to_tail(lst, value), lst, "ADLIST-05", f"build {clause}"
        )
    return lst


def _expect_state(lst, expected, clause, scenario):
    got = _walk(lst)
    assert got == expected, (
        f"DIAG: {clause}; input={scenario}; direction=head-to-tail; "
        f"expected order {_brief(expected, got)}; actual order {_brief(got, expected)}"
    )
    rev_expected = list(reversed(expected))
    rev = _walk(lst, from_head=False)
    assert rev == rev_expected, (
        f"DIAG: {clause}; input={scenario}; direction=tail-to-head; "
        f"expected order {_brief(rev_expected, rev)}; actual order {_brief(rev, rev_expected)}"
    )
    assert lst.contents.len == len(expected), (
        f"DIAG: {clause}; input={scenario}; expected len={len(expected)}; "
        f"actual len={lst.contents.len}"
    )
    previous = None
    index = 0
    for address in _addresses(lst):
        node = _node(address)
        assert node.contents.previous == previous, (
            f"DIAG: {clause}; input={scenario}; node index={index}; "
            f"expected previous={previous}; actual previous={node.contents.previous}"
        )
        previous = address
        index += 1
    assert lst.contents.tail == previous, (
        f"DIAG: {clause}; input={scenario}; expected tail={previous}; "
        f"actual tail={lst.contents.tail}"
    )
    tail = _node(lst.contents.tail)
    tail_next = None if tail is None else tail.contents.next
    assert tail is None or tail.contents.next is None, (
        f"DIAG: {clause}; input={scenario}; expected tail.next=NULL; actual tail.next={tail_next}"
    )


def _drain_iterator(iterator):
    values = []
    while True:
        node = lib.list_iterator_next(iterator)
        if node is None:
            return values
        values.append(_node(node).contents.value)


def test_create_returns_empty_list():
    before = lib.zmalloc_used_memory()
    lst = _new_list()
    assert lst.contents.len == 0, (
        f"DIAG: ADLIST-01; input=fresh create; expected len=0; actual len={lst.contents.len}"
    )
    assert lst.contents.head is None, (
        f"DIAG: ADLIST-01; input=fresh create; expected head=NULL; actual head={lst.contents.head}"
    )
    assert lst.contents.tail is None, (
        f"DIAG: ADLIST-01; input=fresh create; expected tail=NULL; actual tail={lst.contents.tail}"
    )
    assert lst.contents.duplicate is None, (
        f"DIAG: ADLIST-01; input=fresh create; expected duplicate=NULL; "
        f"actual duplicate={lst.contents.duplicate}"
    )
    assert lst.contents.free is None, (
        f"DIAG: ADLIST-01; input=fresh create; expected free=NULL; actual free={lst.contents.free}"
    )
    assert lst.contents.match is None, (
        f"DIAG: ADLIST-01; input=fresh create; expected match=NULL; "
        f"actual match={lst.contents.match}"
    )
    after_create = lib.zmalloc_used_memory()
    need = before + ctypes.sizeof(List)
    assert after_create >= need, (
        f"DIAG: ADLIST-01/19; input=fresh create; expected used>={need}; actual used={after_create}"
    )
    lib.list_release(lst)
    assert lib.zmalloc_used_memory() == before, (
        f"DIAG: ADLIST-01/19; input=release after create; expected used={before}; "
        f"actual used={lib.zmalloc_used_memory()}"
    )


def test_empty_frees_values_and_keeps_header():
    freed = []

    @FREE_CB
    def free(value):
        freed.append(value)

    @DUP_CB
    def dup(value):
        return value

    @MATCH_CB
    def match(value, key):
        return 0

    _KEEP_ALIVE.extend((free, dup, match))
    values = [0x1201, 0x1202, 0x1203]
    lst = _new_list()
    lst.contents.duplicate = _addr(dup)
    lst.contents.free = _addr(free)
    lst.contents.match = _addr(match)
    try:
        for value in values:
            lib.list_add_node_to_tail(lst, value)
        lib.list_empty(lst)
        assert _sorted_values(freed) == _sorted_values(values), (
            f"DIAG: ADLIST-02; input=empty 3-node list with free hook; "
            f"expected freed={_sorted_values(values)}; actual freed={_sorted_values(freed)}"
        )
        assert lst.contents.len == 0, (
            f"DIAG: ADLIST-02; input=after list_empty; expected len=0; "
            f"actual len={lst.contents.len}"
        )
        assert lst.contents.head is None, (
            f"DIAG: ADLIST-02; input=after list_empty; expected head=NULL; "
            f"actual head={lst.contents.head}"
        )
        assert lst.contents.tail is None, (
            f"DIAG: ADLIST-02; input=after list_empty; expected tail=NULL; "
            f"actual tail={lst.contents.tail}"
        )
        assert lst.contents.duplicate == _addr(dup), (
            f"DIAG: ADLIST-02; input=header kept after empty; expected duplicate hook kept; "
            f"actual duplicate={lst.contents.duplicate}"
        )
        assert lst.contents.free == _addr(free), (
            f"DIAG: ADLIST-02; input=header kept after empty; expected free hook kept; "
            f"actual free={lst.contents.free}"
        )
        assert lst.contents.match == _addr(match), (
            f"DIAG: ADLIST-02; input=header kept after empty; expected match hook kept; "
            f"actual match={lst.contents.match}"
        )
        lib.list_empty(lst)
        assert len(freed) == len(values), (
            f"DIAG: ADLIST-02; input=second list_empty on empty list; "
            f"expected freed count={len(values)}; actual freed count={len(freed)}"
        )
        lib.list_add_node_to_tail(lst, 0x1299)
        _expect_state(lst, [0x1299], "ADLIST-02", "reuse list after empty")
    finally:
        lib.list_release(lst)
    assert _sorted_values(freed) == _sorted_values(values + [0x1299]), (
        f"DIAG: ADLIST-02; input=release after reuse; "
        f"expected freed={_sorted_values(values + [0x1299])}; actual freed={_sorted_values(freed)}"
    )

    no_hook = _new_list()
    try:
        lib.list_add_node_to_tail(no_hook, 0x12A1)
        lib.list_empty(no_hook)
        assert no_hook.contents.len == 0, (
            f"DIAG: ADLIST-02; input=empty without free hook; expected len=0; "
            f"actual len={no_hook.contents.len}"
        )
    finally:
        lib.list_release(no_hook)


def test_release_frees_values_and_list_memory():
    before = lib.zmalloc_used_memory()
    freed = []

    @FREE_CB
    def free(value):
        freed.append(value)

    _KEEP_ALIVE.append(free)
    values = [0x1301, 0x1302, 0x1303, 0x1304]
    lst = _new_list()
    lst.contents.free = _addr(free)
    for value in values:
        lib.list_add_node_to_head(lst, value)
    lib.list_release(lst)
    assert _sorted_values(freed) == _sorted_values(values), (
        f"DIAG: ADLIST-03; input=release 4-node list with free hook; "
        f"expected freed={_sorted_values(values)}; actual freed={_sorted_values(freed)}"
    )
    assert lib.zmalloc_used_memory() == before, (
        f"DIAG: ADLIST-03/19; input=release 4-node list; expected used={before}; "
        f"actual used={lib.zmalloc_used_memory()}"
    )
    empty = lib.list_create()
    lib.list_release(empty)
    assert lib.zmalloc_used_memory() == before, (
        f"DIAG: ADLIST-03/19; input=release empty list; expected used={before}; "
        f"actual used={lib.zmalloc_used_memory()}"
    )


def test_add_node_to_head_links_and_length():
    lst = _new_list()
    try:
        _expect_same_handle(
            lib.list_add_node_to_head(lst, 0x1401), lst, "ADLIST-04", "add head to empty list"
        )
        only = lst.contents.head
        assert lst.contents.len == 1, (
            f"DIAG: ADLIST-04; input=one add head; expected len=1; actual len={lst.contents.len}"
        )
        assert only == lst.contents.tail, (
            f"DIAG: ADLIST-04; input=one add head; expected head==tail={only}; "
            f"actual tail={lst.contents.tail}"
        )
        node = _node(only)
        assert node.contents.previous is None, (
            f"DIAG: ADLIST-04; input=one add head; expected prev=NULL; "
            f"actual prev={node.contents.previous}"
        )
        assert node.contents.next is None, (
            f"DIAG: ADLIST-04; input=one add head; expected next=NULL; "
            f"actual next={node.contents.next}"
        )
        assert node.contents.value == 0x1401, (
            f"DIAG: ADLIST-04; input=one add head; expected value=0x1401; "
            f"actual value={node.contents.value}"
        )
        _expect_same_handle(
            lib.list_add_node_to_head(lst, 0x1402), lst, "ADLIST-04", "second add head"
        )
        assert _node(lst.contents.head).contents.next == only, (
            f"DIAG: ADLIST-04; input=two add head; expected new head next={only}; "
            f"actual next={_node(lst.contents.head).contents.next}"
        )
        assert node.contents.previous == lst.contents.head, (
            f"DIAG: ADLIST-04; input=two add head; expected old node prev={lst.contents.head}; "
            f"actual prev={node.contents.previous}"
        )
        _expect_same_handle(
            lib.list_add_node_to_head(lst, 0x1403), lst, "ADLIST-04", "third add head"
        )
        _expect_state(lst, [0x1403, 0x1402, 0x1401], "ADLIST-04", "three add head ops")
        lib.list_add_node_to_head(lst, None)
        _expect_state(lst, [None, 0x1403, 0x1402, 0x1401], "ADLIST-04", "add head NULL value")
    finally:
        lib.list_release(lst)


def test_add_node_to_tail_links_and_length():
    lst = _new_list()
    try:
        _expect_same_handle(
            lib.list_add_node_to_tail(lst, 0x1501), lst, "ADLIST-05", "add tail to empty list"
        )
        only = lst.contents.tail
        assert lst.contents.len == 1, (
            f"DIAG: ADLIST-05; input=one add tail; expected len=1; actual len={lst.contents.len}"
        )
        assert only == lst.contents.head, (
            f"DIAG: ADLIST-05; input=one add tail; expected tail==head={only}; "
            f"actual head={lst.contents.head}"
        )
        node = _node(only)
        assert node.contents.previous is None, (
            f"DIAG: ADLIST-05; input=one add tail; expected prev=NULL; "
            f"actual prev={node.contents.previous}"
        )
        assert node.contents.next is None, (
            f"DIAG: ADLIST-05; input=one add tail; expected next=NULL; "
            f"actual next={node.contents.next}"
        )
        _expect_same_handle(
            lib.list_add_node_to_tail(lst, 0x1502), lst, "ADLIST-05", "second add tail"
        )
        assert _node(lst.contents.tail).contents.previous == only, (
            f"DIAG: ADLIST-05; input=two add tail; expected new tail prev={only}; "
            f"actual prev={_node(lst.contents.tail).contents.previous}"
        )
        _expect_same_handle(
            lib.list_add_node_to_tail(lst, 0x1503), lst, "ADLIST-05", "third add tail"
        )
        _expect_state(lst, [0x1501, 0x1502, 0x1503], "ADLIST-05", "three add tail ops")
        lib.list_add_node_to_tail(lst, None)
        _expect_state(lst, [0x1501, 0x1502, 0x1503, None], "ADLIST-05", "add tail NULL value")
    finally:
        lib.list_release(lst)


_INSERT_CASES = [
    ("after_head", [0x1601, 0x1602, 0x1603], 0, 1, [0x1601, 0x1699, 0x1602, 0x1603]),
    ("after_middle", [0x1601, 0x1602, 0x1603], 1, 1, [0x1601, 0x1602, 0x1699, 0x1603]),
    ("after_tail", [0x1601, 0x1602, 0x1603], 2, 1, [0x1601, 0x1602, 0x1603, 0x1699]),
    ("before_head", [0x1601, 0x1602, 0x1603], 0, 0, [0x1699, 0x1601, 0x1602, 0x1603]),
    ("before_middle", [0x1601, 0x1602, 0x1603], 1, 0, [0x1601, 0x1699, 0x1602, 0x1603]),
    ("before_tail", [0x1601, 0x1602, 0x1603], 2, 0, [0x1601, 0x1602, 0x1699, 0x1603]),
    ("after_only", [0x1601], 0, 1, [0x1601, 0x1699]),
    ("before_only", [0x1601], 0, 0, [0x1699, 0x1601]),
]


@pytest.mark.parametrize(("name", "base", "node_pos", "after", "expected"), _INSERT_CASES)
def test_insert_node_before_and_after(name, base, node_pos, after, expected):
    lst = _build(base, name)
    try:
        node = lib.list_index(lst, node_pos)
        assert node is not None, (
            f"DIAG: ADLIST-06; input={name}; pos={node_pos}; expected node; actual=NULL"
        )
        _expect_same_handle(
            lib.list_insert_node(lst, node, 0x1699, after),
            lst,
            "ADLIST-06",
            f"{name} pos={node_pos} after={after}",
        )
        _expect_state(lst, expected, "ADLIST-06", f"{name} pos={node_pos} after={after}")
    finally:
        lib.list_release(lst)


def test_delete_node_unlinks_and_frees():
    freed = []

    @FREE_CB
    def free(value):
        freed.append(value)

    _KEEP_ALIVE.append(free)
    lst = _new_list()
    lst.contents.free = _addr(free)
    try:
        for value in (0x1701, 0x1702, 0x1703, 0x1704):
            lib.list_add_node_to_tail(lst, value)
        middle = lib.list_index(lst, 1)
        assert middle is not None, (
            "DIAG: ADLIST-07; input=4-node list; lookup pos=1; expected node; actual=NULL"
        )
        lib.list_delete_node(lst, middle)
        assert freed == [0x1702], (
            f"DIAG: ADLIST-07; input=delete middle node; expected freed=[0x1702]; "
            f"actual freed={freed}"
        )
        _expect_state(lst, [0x1701, 0x1703, 0x1704], "ADLIST-07", "after delete middle")
        head_node = lib.list_index(lst, 0)
        lib.list_delete_node(lst, head_node)
        assert freed == [0x1702, 0x1701], (
            f"DIAG: ADLIST-07; input=delete head node; expected freed=[0x1702, 0x1701]; "
            f"actual freed={freed}"
        )
        _expect_state(lst, [0x1703, 0x1704], "ADLIST-07", "after delete head")
        assert _node(lst.contents.head).contents.previous is None, (
            f"DIAG: ADLIST-07; input=after delete head; expected new head prev=NULL; "
            f"actual prev={_node(lst.contents.head).contents.previous}"
        )
        tail_node = lib.list_index(lst, 1)
        lib.list_delete_node(lst, tail_node)
        assert freed == [0x1702, 0x1701, 0x1704], (
            f"DIAG: ADLIST-07; input=delete tail node; "
            f"expected freed=[0x1702, 0x1701, 0x1704]; actual freed={freed}"
        )
        _expect_state(lst, [0x1703], "ADLIST-07", "after delete tail")
        assert _node(lst.contents.tail).contents.next is None, (
            f"DIAG: ADLIST-07; input=after delete tail; expected new tail next=NULL; "
            f"actual next={_node(lst.contents.tail).contents.next}"
        )
        last = lib.list_index(lst, 0)
        lib.list_delete_node(lst, last)
        assert freed == [0x1702, 0x1701, 0x1704, 0x1703], (
            f"DIAG: ADLIST-07; input=delete only remaining node; "
            f"expected freed=[0x1702, 0x1701, 0x1704, 0x1703]; actual freed={freed}"
        )
        _expect_state(lst, [], "ADLIST-07", "after delete only remaining")
    finally:
        lib.list_release(lst)

    no_hook = _new_list()
    try:
        lib.list_add_node_to_tail(no_hook, 0x1791)
        lib.list_add_node_to_tail(no_hook, 0x1792)
        node = lib.list_index(no_hook, 0)
        lib.list_delete_node(no_hook, node)
        _expect_state(no_hook, [0x1792], "ADLIST-07", "delete without free hook")
    finally:
        lib.list_release(no_hook)


_OOM_PROBE_CONTRACTS = "ADLIST-08/21/22/23/24"


@pytest.fixture(scope="session")
def oom_probe(tmp_path_factory):
    exe = str(tmp_path_factory.mktemp("adlist_oom_probe") / "adlist_oom_probe")
    cmd = [
        "cc",
        "-std=c11",
        "-Wall",
        "-W",
        "-O1",
        "-g",
        "-I",
        SRC_DIR,
        "-DUSE_MALLOC_LIBC",
        "-o",
        exe,
        PROBE_SRC,
        os.path.join(SRC_DIR, "ds", "adlist.c"),
        os.path.join(SRC_DIR, "memory", "zmalloc_libc.c"),
        "-lm",
        "-lpthread",
        "-ldl",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == 0, (
        f"DIAG: {_OOM_PROBE_CONTRACTS}; input=oom probe build; "
        f"expected=exit 0; actual=exit {proc.returncode}"
    )
    return exe


def _oom_probe_report(probe_exe, scenario, node_successes, contract, base):
    argv = [probe_exe, str(scenario)]
    if node_successes is not None:
        argv.append(str(node_successes))
    result = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    fields = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key] = int(value)
    if "child_signal" in fields:
        pytest.fail(
            f"DIAG: {contract}; {base}; expected=ops complete without crash; "
            f"actual=child terminated by signal {fields['child_signal']}"
        )
    if fields.get("child_exit") == 2:
        pytest.fail(
            f"DIAG: {contract}; {base}; expected=probe setup ok; actual=probe internal error"
        )
    required = _PROBE_FIELDS + ("child_exit",)
    missing = [name for name in required if name not in fields]
    assert not missing, (
        f"DIAG: {contract}; {base}; expected report fields={required}; "
        f"actual missing={missing}; probe exit={result.returncode}"
    )
    return result, fields


def test_adlist08_oom_add_insert_returns_null_and_keeps_list(oom_probe):
    contract = "ADLIST-08"
    base = "input=allocation failure injected child; ops=add head, add tail, insert after tail"
    result, fields = _oom_probe_report(oom_probe, PROBE_SCN_ADD_INSERT, None, contract, base)
    for field, op in (
        ("op0_nonnull", "list_add_node_to_head"),
        ("op1_nonnull", "list_add_node_to_tail"),
        ("op2_nonnull", "list_insert_node after tail"),
    ):
        assert fields[field] == 0, (
            f"DIAG: {contract}; {base}; op={op}; expected=NULL return; "
            f"actual={'non-NULL' if fields[field] else 'NULL'}"
        )
    assert fields["list_len"] == 2, (
        f"DIAG: {contract}; {base}; op=list_length after failed adds; "
        f"expected=2; actual={fields['list_len']}"
    )
    assert fields["value0"] == PROBE_VALUE_HEAD, (
        f"DIAG: {contract}; {base}; op=head value after failed adds; "
        f"expected={hex(PROBE_VALUE_HEAD)}; actual={hex(fields['value0'])}"
    )
    assert fields["value1"] == PROBE_VALUE_TAIL, (
        f"DIAG: {contract}; {base}; op=tail value after failed adds; "
        f"expected={hex(PROBE_VALUE_TAIL)}; actual={hex(fields['value1'])}"
    )
    assert fields["link_errors"] == 0, (
        f"DIAG: {contract}; {base}; op=link integrity mask; expected=0; "
        f"actual={fields['link_errors']}"
    )
    assert fields["used_after"] == fields["used_before"], (
        f"DIAG: {contract}; {base}; op=used memory after failed adds; "
        f"expected used={fields['used_before']}; actual used={fields['used_after']}"
    )
    assert result.returncode == 0, (
        f"DIAG: {contract}; {base}; expected=probe exit 0; actual=exit {result.returncode}"
    )


def test_get_iterator_directions_and_empty_list():
    lst = _build([0x1A01, 0x1A02, 0x1A03], "iterator directions")
    try:
        it = lib.list_get_iterator(lst, LIST_START_HEAD)
        assert it, "DIAG: ADLIST-09; input=3 nodes LIST_START_HEAD; expected iterator; actual=NULL"
        assert it.contents.direction == LIST_START_HEAD, (
            f"DIAG: ADLIST-09; input=LIST_START_HEAD; expected direction={LIST_START_HEAD}; "
            f"actual direction={it.contents.direction}"
        )
        assert it.contents.next == lst.contents.head, (
            f"DIAG: ADLIST-09; input=LIST_START_HEAD; expected next=head {lst.contents.head}; "
            f"actual next={it.contents.next}"
        )
        values = _drain_iterator(it)
        assert values == [0x1A01, 0x1A02, 0x1A03], (
            f"DIAG: ADLIST-09; input=iterate from head; "
            f"expected=[0x1A01, 0x1A02, 0x1A03]; actual={values}"
        )
        lib.list_release_iterator(it)
        tail_it = lib.list_get_iterator(lst, LIST_START_TAIL)
        assert tail_it, (
            "DIAG: ADLIST-09; input=3 nodes LIST_START_TAIL; expected iterator; actual=NULL"
        )
        assert tail_it.contents.direction == LIST_START_TAIL, (
            f"DIAG: ADLIST-09; input=LIST_START_TAIL; expected direction={LIST_START_TAIL}; "
            f"actual direction={tail_it.contents.direction}"
        )
        assert tail_it.contents.next == lst.contents.tail, (
            f"DIAG: ADLIST-09; input=LIST_START_TAIL; expected next=tail {lst.contents.tail}; "
            f"actual next={tail_it.contents.next}"
        )
        rev = _drain_iterator(tail_it)
        assert rev == [0x1A03, 0x1A02, 0x1A01], (
            f"DIAG: ADLIST-09; input=iterate from tail; "
            f"expected=[0x1A03, 0x1A02, 0x1A01]; actual={rev}"
        )
        lib.list_release_iterator(tail_it)
    finally:
        lib.list_release(lst)
    empty = _new_list()
    try:
        for direction in (LIST_START_HEAD, LIST_START_TAIL):
            it = lib.list_get_iterator(empty, direction)
            assert it, (
                f"DIAG: ADLIST-09; input=empty list direction={direction}; "
                f"expected iterator; actual=NULL"
            )
            node = lib.list_iterator_next(it)
            assert node is None, (
                f"DIAG: ADLIST-09; input=empty list direction={direction}; expected=NULL; "
                f"actual={node}"
            )
            lib.list_release_iterator(it)
    finally:
        lib.list_release(empty)


def test_iterator_next_caches_and_allows_delete_current():
    lst = _build([0x1C01, 0x1C02, 0x1C03, 0x1C04], "delete current head direction")
    try:
        it = lib.list_get_iterator(lst, LIST_START_HEAD)
        first = lib.list_iterator_next(it)
        second = lib.list_index(lst, 1)
        assert first is not None, (
            "DIAG: ADLIST-10; input=head iterator first next; expected node; actual=NULL"
        )
        assert it.contents.next == second, (
            f"DIAG: ADLIST-10; input=head iterator after first next; "
            f"expected cached next={second}; actual cached next={it.contents.next}"
        )
        lib.list_delete_node(lst, first)
        rest = _drain_iterator(it)
        assert rest == [0x1C02, 0x1C03, 0x1C04], (
            f"DIAG: ADLIST-10; input=deleted current first node; "
            f"expected=[0x1C02, 0x1C03, 0x1C04]; actual={rest}"
        )
        lib.list_release_iterator(it)
        _expect_state(lst, [0x1C02, 0x1C03, 0x1C04], "ADLIST-10", "after delete current")
    finally:
        lib.list_release(lst)

    tail_list = _build([0x1C11, 0x1C12, 0x1C13, 0x1C14], "delete current tail direction")
    try:
        it = lib.list_get_iterator(tail_list, LIST_START_TAIL)
        last = lib.list_iterator_next(it)
        before_last = lib.list_index(tail_list, 2)
        assert last is not None, (
            "DIAG: ADLIST-10; input=tail iterator first next; expected node; actual=NULL"
        )
        assert it.contents.next == before_last, (
            f"DIAG: ADLIST-10; input=tail iterator after first next; "
            f"expected cached next={before_last}; actual cached next={it.contents.next}"
        )
        lib.list_delete_node(tail_list, last)
        rest = _drain_iterator(it)
        assert rest == [0x1C13, 0x1C12, 0x1C11], (
            f"DIAG: ADLIST-10; input=deleted current last node; "
            f"expected=[0x1C13, 0x1C12, 0x1C11]; actual={rest}"
        )
        lib.list_release_iterator(it)
        _expect_state(tail_list, [0x1C11, 0x1C12, 0x1C13], "ADLIST-10", "after delete current tail")
    finally:
        lib.list_release(tail_list)

    for direction, expected in (
        (LIST_START_HEAD, [0x1C21, 0x1C22, 0x1C23]),
        (LIST_START_TAIL, [0x1C23, 0x1C22, 0x1C21]),
    ):
        drain_list = _build([0x1C21, 0x1C22, 0x1C23], f"delete all direction={direction}")
        try:
            it = lib.list_get_iterator(drain_list, direction)
            seen = []
            while True:
                node = lib.list_iterator_next(it)
                if node is None:
                    break
                seen.append(_node(node).contents.value)
                lib.list_delete_node(drain_list, node)
            assert seen == expected, (
                f"DIAG: ADLIST-10; input=delete each current node direction={direction}; "
                f"expected={expected}; actual={seen}"
            )
            lib.list_release_iterator(it)
            _expect_state(drain_list, [], "ADLIST-10", f"delete all direction={direction}")
        finally:
            lib.list_release(drain_list)


def test_release_iterator_restores_memory_and_keeps_list_usable():
    before = lib.zmalloc_used_memory()
    lst = _build([0x1D01, 0x1D02], "iterator memory")
    try:
        level = lib.zmalloc_used_memory()
        it = lib.list_get_iterator(lst, LIST_START_HEAD)
        assert it, "DIAG: ADLIST-11; input=2-node list; expected iterator; actual=NULL"
        with_iter = lib.zmalloc_used_memory()
        need = level + ctypes.sizeof(ListIterator)
        assert with_iter >= need, (
            f"DIAG: ADLIST-11/19; input=iterator allocated; expected used>={need}; "
            f"actual used={with_iter}"
        )
        node = lib.list_iterator_next(it)
        assert node is not None, "DIAG: ADLIST-11; input=iterate once; expected node; actual=NULL"
        lib.list_release_iterator(it)
        assert lib.zmalloc_used_memory() == level, (
            f"DIAG: ADLIST-11/19; input=release iterator; expected used={level}; "
            f"actual used={lib.zmalloc_used_memory()}"
        )
        again = lib.list_get_iterator(lst, LIST_START_HEAD)
        values = _drain_iterator(again)
        assert values == [0x1D01, 0x1D02], (
            f"DIAG: ADLIST-11; input=list usable after iterator release; "
            f"expected=[0x1D01, 0x1D02]; actual={values}"
        )
        lib.list_release_iterator(again)
    finally:
        lib.list_release(lst)
    assert lib.zmalloc_used_memory() == before, (
        f"DIAG: ADLIST-11/19; input=full teardown; expected used={before}; "
        f"actual used={lib.zmalloc_used_memory()}"
    )


def test_rewind_and_rewind_to_tail():
    lst = _build([0x1E01, 0x1E02, 0x1E03], "rewind")
    try:
        it = ListIterator()
        lib.list_rewind(lst, ctypes.byref(it))
        assert it.direction == LIST_START_HEAD, (
            f"DIAG: ADLIST-12; input=list_rewind; expected direction={LIST_START_HEAD}; "
            f"actual direction={it.direction}"
        )
        assert it.next == lst.contents.head, (
            f"DIAG: ADLIST-12; input=list_rewind; expected next=head {lst.contents.head}; "
            f"actual next={it.next}"
        )
        first = lib.list_iterator_next(ctypes.byref(it))
        second = lib.list_iterator_next(ctypes.byref(it))
        first_value = None if first is None else _node(first).contents.value
        second_value = None if second is None else _node(second).contents.value
        assert first_value == 0x1E01, (
            f"DIAG: ADLIST-12; input=partial iterate first; expected=0x1E01; actual={first_value}"
        )
        assert second_value == 0x1E02, (
            f"DIAG: ADLIST-12; input=partial iterate second; expected=0x1E02; actual={second_value}"
        )
        lib.list_rewind(lst, ctypes.byref(it))
        assert it.next == lst.contents.head, (
            f"DIAG: ADLIST-12; input=rewind after partial iterate; "
            f"expected next=head {lst.contents.head}; actual next={it.next}"
        )
        values = _drain_iterator(ctypes.byref(it))
        assert values == [0x1E01, 0x1E02, 0x1E03], (
            f"DIAG: ADLIST-12; input=iterate after rewind; "
            f"expected=[0x1E01, 0x1E02, 0x1E03]; actual={values}"
        )
        lib.list_rewind_to_tail(lst, ctypes.byref(it))
        assert it.direction == LIST_START_TAIL, (
            f"DIAG: ADLIST-12; input=list_rewind_to_tail; "
            f"expected direction={LIST_START_TAIL}; actual direction={it.direction}"
        )
        assert it.next == lst.contents.tail, (
            f"DIAG: ADLIST-12; input=list_rewind_to_tail; expected next=tail "
            f"{lst.contents.tail}; actual next={it.next}"
        )
        rev = _drain_iterator(ctypes.byref(it))
        assert rev == [0x1E03, 0x1E02, 0x1E01], (
            f"DIAG: ADLIST-12; input=iterate after rewind_to_tail; "
            f"expected=[0x1E03, 0x1E02, 0x1E01]; actual={rev}"
        )
    finally:
        lib.list_release(lst)
    empty = _new_list()
    try:
        it = ListIterator()
        lib.list_rewind(empty, ctypes.byref(it))
        node = lib.list_iterator_next(ctypes.byref(it))
        assert node is None, (
            f"DIAG: ADLIST-12; input=rewind empty list; expected=NULL; actual={node}"
        )
        lib.list_rewind_to_tail(empty, ctypes.byref(it))
        assert it.direction == LIST_START_TAIL, (
            f"DIAG: ADLIST-12; input=rewind_to_tail empty list; "
            f"expected direction={LIST_START_TAIL}; actual direction={it.direction}"
        )
        node = lib.list_iterator_next(ctypes.byref(it))
        assert node is None, (
            f"DIAG: ADLIST-12; input=rewind_to_tail empty list; expected=NULL; actual={node}"
        )
    finally:
        lib.list_release(empty)


def test_duplicate_without_hook_copies_structure():
    values = [0x2001, 0x2002, 0x2003]
    lst = _build(values, "duplicate no hook")
    try:
        copy = lib.list_duplicate(lst)
        assert copy, "DIAG: ADLIST-13; input=3-node no hook; expected copy; actual=NULL"
        copy_addr = ctypes.cast(copy, ctypes.c_void_p).value
        orig_addr = ctypes.cast(lst, ctypes.c_void_p).value
        assert copy_addr != orig_addr, (
            f"DIAG: ADLIST-13; input=3-node no hook; expected distinct header; "
            f"actual same header={copy_addr}"
        )
        _expect_state(copy, values, "ADLIST-13", "copy of 3-node list without hook")
        for pos in range(len(values)):
            copy_addr = lib.list_index(copy, pos)
            orig_addr = lib.list_index(lst, pos)
            assert copy_addr != orig_addr, (
                f"DIAG: ADLIST-13; input=deep copy node pos={pos}; "
                f"expected distinct node; actual same address={copy_addr}"
            )
        _expect_state(lst, values, "ADLIST-13", "original after duplicate")
        lib.list_release(copy)
    finally:
        lib.list_release(lst)
    empty = _new_list()
    try:
        empty_copy = lib.list_duplicate(empty)
        assert empty_copy, "DIAG: ADLIST-13; input=empty list; expected copy; actual=NULL"
        assert empty_copy.contents.len == 0, (
            f"DIAG: ADLIST-13; input=empty list copy; expected len=0; "
            f"actual len={empty_copy.contents.len}"
        )
        lib.list_release(empty_copy)
    finally:
        lib.list_release(empty)


def test_duplicate_with_hook_and_hook_inheritance():
    values = [0x2011, 0x2012, 0x2013]
    dup_calls = []
    allocated = {}
    freed = []

    @DUP_CB
    def dup(value):
        if value is None:
            return None
        ptr = lib.zmalloc(8)
        allocated[ptr] = value
        dup_calls.append(value)
        return ptr

    @FREE_CB
    def free(value):
        freed.append(allocated.get(value, value))
        if value in allocated:
            lib.zfree(value)

    @MATCH_CB
    def match(value, key):
        return 0

    _KEEP_ALIVE.extend((dup, free, match))
    lst = _new_list()
    lst.contents.duplicate = _addr(dup)
    lst.contents.free = _addr(free)
    lst.contents.match = _addr(match)
    try:
        for value in values:
            lib.list_add_node_to_tail(lst, value)
        copy = lib.list_duplicate(lst)
        assert copy, "DIAG: ADLIST-13; input=3-node with dup hook; expected copy; actual=NULL"
        assert copy.contents.duplicate == _addr(dup), (
            f"DIAG: ADLIST-13; input=copy hook inheritance; expected duplicate hook "
            f"{_addr(dup)}; actual={copy.contents.duplicate}"
        )
        assert copy.contents.free == _addr(free), (
            f"DIAG: ADLIST-13; input=copy hook inheritance; expected free hook "
            f"{_addr(free)}; actual={copy.contents.free}"
        )
        assert copy.contents.match == _addr(match), (
            f"DIAG: ADLIST-13; input=copy hook inheritance; expected match hook "
            f"{_addr(match)}; actual={copy.contents.match}"
        )
        assert _sorted_values(dup_calls) == _sorted_values(values), (
            f"DIAG: ADLIST-13; input=dup hook calls; expected={_sorted_values(values)}; "
            f"actual={_sorted_values(dup_calls)}"
        )
        copy_values = _walk(copy)
        assert [allocated.get(ptr) for ptr in copy_values] == values, (
            f"DIAG: ADLIST-13; input=copy values via dup hook; expected={values}; "
            f"actual={[allocated.get(ptr) for ptr in copy_values]}"
        )
        _expect_state(lst, values, "ADLIST-13", "original after hook duplicate")
        lib.list_release(copy)
        assert _sorted_values(freed) == _sorted_values(values), (
            f"DIAG: ADLIST-13; input=release copy; expected freed={_sorted_values(values)}; "
            f"actual freed={_sorted_values(freed)}"
        )
    finally:
        lib.list_release(lst)
    assert _sorted_values(freed) == _sorted_values(values + values), (
        f"DIAG: ADLIST-13; input=release original; "
        f"expected freed={_sorted_values(values + values)}; actual freed={_sorted_values(freed)}"
    )


@pytest.mark.parametrize("fail_at", [0, 1, 2])
def test_duplicate_rollback_when_hook_fails(fail_at):
    values = [0x2021, 0x2022, 0x2023]
    fail_value = values[fail_at]
    allocated = {}
    freed = []

    @DUP_CB
    def dup(value):
        if value == fail_value:
            return None
        ptr = lib.zmalloc(8)
        allocated[ptr] = value
        return ptr

    @FREE_CB
    def free(value):
        freed.append(allocated.get(value, value))
        if value in allocated:
            lib.zfree(value)

    _KEEP_ALIVE.extend((dup, free))
    before = lib.zmalloc_used_memory()
    lst = _new_list()
    lst.contents.duplicate = _addr(dup)
    lst.contents.free = _addr(free)
    try:
        for value in values:
            lib.list_add_node_to_tail(lst, value)
        after_build = lib.zmalloc_used_memory()
        copy = lib.list_duplicate(lst)
        assert not copy, (
            f"DIAG: ADLIST-13/25; input=dup hook returns NULL at pos={fail_at}; expected=NULL; "
            f"actual=non-NULL handle={ctypes.cast(copy, ctypes.c_void_p).value}"
        )
        expected_freed = _sorted_values(values[:fail_at])
        assert _sorted_values(freed) == expected_freed, (
            f"DIAG: ADLIST-13/25; input=rollback after hook fail at pos={fail_at}; "
            f"expected freed={expected_freed}; actual freed={_sorted_values(freed)}"
        )
        assert lib.zmalloc_used_memory() == after_build, (
            f"DIAG: ADLIST-13/19; input=rollback leak check fail_at={fail_at}; "
            f"expected used={after_build}; actual used={lib.zmalloc_used_memory()}"
        )
        _expect_state(lst, values, "ADLIST-13", f"original intact after rollback fail_at={fail_at}")
    finally:
        lib.list_release(lst)
    assert lib.zmalloc_used_memory() == before, (
        f"DIAG: ADLIST-13/19; input=teardown after rollback fail_at={fail_at}; "
        f"expected used={before}; actual used={lib.zmalloc_used_memory()}"
    )


def test_search_key_pointer_compare_without_match():
    values = [0x2101, 0x2102, 0x2103]
    lst = _build(values, "search pointer compare")
    try:
        for pos, key in enumerate(values):
            node = lib.list_search_key(lst, key)
            expected_addr = _addresses(lst)[pos]
            assert node == expected_addr, (
                f"DIAG: ADLIST-14; input=no match hook; key={key}; expected node "
                f"{expected_addr}; actual={node}"
            )
        missing = lib.list_search_key(lst, 0x2199)
        assert missing is None, (
            f"DIAG: ADLIST-14; input=no match hook; key=0x2199 absent; expected=NULL; "
            f"actual={missing}"
        )
    finally:
        lib.list_release(lst)
    empty = _new_list()
    try:
        node = lib.list_search_key(empty, 0x2199)
        assert node is None, (
            f"DIAG: ADLIST-14; input=empty list; key=0x2199; expected=NULL; actual={node}"
        )
    finally:
        lib.list_release(empty)


def test_search_key_uses_match_hook():
    calls = []

    @MATCH_CB
    def match(value, key):
        calls.append((value, key))
        if value is None or key is None:
            return 0
        return 1 if value == key + 1 else 0

    _KEEP_ALIVE.append(match)
    values = [0x1F01, 0x1F03, 0x1F07]
    lst = _build(values, "search match hook")
    lst.contents.match = _addr(match)
    try:
        node = lib.list_search_key(lst, 0x1F02)
        assert node is not None, (
            "DIAG: ADLIST-14; input=match hook value=key+1; key=0x1F02; expected node; actual=NULL"
        )
        got = _node(node).contents.value
        assert got == 0x1F03, (
            f"DIAG: ADLIST-14; input=match hook; key=0x1F02; expected value=0x1F03; "
            f"actual value={got}"
        )
        assert calls, "DIAG: ADLIST-14; input=match hook set; expected match calls; actual=no calls"
        calls.clear()
        missing = lib.list_search_key(lst, 0x1F10)
        assert missing is None, (
            f"DIAG: ADLIST-14; input=match hook no value matches; key=0x1F10; "
            f"expected=NULL; actual={missing}"
        )
        assert len(calls) == len(values), (
            f"DIAG: ADLIST-14; input=match hook no value matches; key=0x1F10; "
            f"expected calls={len(values)}; actual calls={len(calls)}"
        )
        scanned = _sorted_values(a for a, _ in calls)
        assert scanned == _sorted_values(values), (
            f"DIAG: ADLIST-14; input=match hook scans all values; "
            f"expected={_sorted_values(values)}; actual={scanned}"
        )
    finally:
        lib.list_release(lst)


def test_index_forward_backward_and_out_of_range():
    values = [0x2201, 0x2202, 0x2203, 0x2204, 0x2205]
    lst = _build(values, "index")
    try:
        addrs = _addresses(lst)
        for index, pos in ((0, 0), (4, 4), (2, 2), (-1, 4), (-5, 0), (-3, 2)):
            node = lib.list_index(lst, index)
            assert node == addrs[pos], (
                f"DIAG: ADLIST-15; input=5-node list; index={index}; "
                f"expected node at pos={pos} value={values[pos]}; actual={node}"
            )
        for index in (5, 6, -6, -7):
            node = lib.list_index(lst, index)
            assert node is None, (
                f"DIAG: ADLIST-15; input=5-node list; index={index} out of range; "
                f"expected=NULL; actual={node}"
            )
    finally:
        lib.list_release(lst)
    single = _build([0x2211], "index single")
    try:
        only = _addresses(single)[0]
        for index in (0, -1):
            node = lib.list_index(single, index)
            assert node == only, (
                f"DIAG: ADLIST-15; input=1-node list; index={index}; "
                f"expected the only node; actual={node}"
            )
        for index in (1, -2):
            node = lib.list_index(single, index)
            assert node is None, (
                f"DIAG: ADLIST-15; input=1-node list; index={index} out of range; "
                f"expected=NULL; actual={node}"
            )
    finally:
        lib.list_release(single)
    empty = _new_list()
    try:
        for index in (0, -1, 1, -2):
            node = lib.list_index(empty, index)
            assert node is None, (
                f"DIAG: ADLIST-15; input=empty list; index={index}; expected=NULL; actual={node}"
            )
    finally:
        lib.list_release(empty)


def test_rotate_tail_to_head():
    lst = _build([0x2301, 0x2302, 0x2303], "rotate tail to head 3 nodes")
    try:
        old_tail = lst.contents.tail
        lib.list_rotate_tail_to_head(lst)
        assert lst.contents.head == old_tail, (
            f"DIAG: ADLIST-16; input=rotate tail to head on 3 nodes; "
            f"expected head=old tail {old_tail}; actual head={lst.contents.head}"
        )
        _expect_state(lst, [0x2303, 0x2301, 0x2302], "ADLIST-16", "rotate tail to head 3 nodes")
        lib.list_add_node_to_tail(lst, 0x2399)
        _expect_state(lst, [0x2303, 0x2301, 0x2302, 0x2399], "ADLIST-16", "add tail after rotate")
    finally:
        lib.list_release(lst)

    two = _build([0x23A1, 0x23A2], "rotate tail to head 2 nodes")
    try:
        lib.list_rotate_tail_to_head(two)
        _expect_state(two, [0x23A2, 0x23A1], "ADLIST-16", "rotate tail to head 2 nodes")
    finally:
        lib.list_release(two)

    single = _build([0x23B1], "rotate single node")
    try:
        head_before = single.contents.head
        lib.list_rotate_tail_to_head(single)
        assert single.contents.head == head_before, (
            f"DIAG: ADLIST-16; input=rotate single node; expected head unchanged "
            f"{head_before}; actual head={single.contents.head}"
        )
        _expect_state(single, [0x23B1], "ADLIST-16", "rotate single node")
    finally:
        lib.list_release(single)

    empty = _new_list()
    try:
        lib.list_rotate_tail_to_head(empty)
        assert empty.contents.len == 0, (
            f"DIAG: ADLIST-16; input=rotate empty list; expected len=0; "
            f"actual len={empty.contents.len}"
        )
        assert empty.contents.head is None, (
            f"DIAG: ADLIST-16; input=rotate empty list; expected head=NULL; "
            f"actual head={empty.contents.head}"
        )
    finally:
        lib.list_release(empty)


def test_rotate_head_to_tail():
    lst = _build([0x2401, 0x2402, 0x2403], "rotate head to tail 3 nodes")
    try:
        old_head = lst.contents.head
        lib.list_rotate_head_to_tail(lst)
        assert lst.contents.tail == old_head, (
            f"DIAG: ADLIST-17; input=rotate head to tail on 3 nodes; "
            f"expected tail=old head {old_head}; actual tail={lst.contents.tail}"
        )
        _expect_state(lst, [0x2402, 0x2403, 0x2401], "ADLIST-17", "rotate head to tail 3 nodes")
        lib.list_add_node_to_head(lst, 0x2499)
        _expect_state(lst, [0x2499, 0x2402, 0x2403, 0x2401], "ADLIST-17", "add head after rotate")
    finally:
        lib.list_release(lst)

    two = _build([0x24A1, 0x24A2], "rotate head to tail 2 nodes")
    try:
        lib.list_rotate_head_to_tail(two)
        _expect_state(two, [0x24A2, 0x24A1], "ADLIST-17", "rotate head to tail 2 nodes")
    finally:
        lib.list_release(two)

    single = _build([0x24B1], "rotate single node")
    try:
        tail_before = single.contents.tail
        lib.list_rotate_head_to_tail(single)
        assert single.contents.tail == tail_before, (
            f"DIAG: ADLIST-17; input=rotate single node; expected tail unchanged "
            f"{tail_before}; actual tail={single.contents.tail}"
        )
        _expect_state(single, [0x24B1], "ADLIST-17", "rotate single node")
    finally:
        lib.list_release(single)

    empty = _new_list()
    try:
        lib.list_rotate_head_to_tail(empty)
        assert empty.contents.len == 0, (
            f"DIAG: ADLIST-17; input=rotate empty list; expected len=0; "
            f"actual len={empty.contents.len}"
        )
        assert empty.contents.tail is None, (
            f"DIAG: ADLIST-17; input=rotate empty list; expected tail=NULL; "
            f"actual tail={empty.contents.tail}"
        )
    finally:
        lib.list_release(empty)


def test_join_splices_nodes_and_empties_other():
    main = _build([0x2501, 0x2502], "join main")
    other = _build([0x2503, 0x2504], "join other")
    main_addrs = _addresses(main)
    other_addrs = _addresses(other)
    try:
        lib.list_join(main, other)
        assert other.contents.len == 0, (
            f"DIAG: ADLIST-18; input=join 2-node into 2-node; expected other len=0; "
            f"actual other len={other.contents.len}"
        )
        assert other.contents.head is None, (
            f"DIAG: ADLIST-18; input=join 2-node into 2-node; expected other head=NULL; "
            f"actual other head={other.contents.head}"
        )
        assert other.contents.tail is None, (
            f"DIAG: ADLIST-18; input=join 2-node into 2-node; expected other tail=NULL; "
            f"actual other tail={other.contents.tail}"
        )
        _expect_state(main, [0x2501, 0x2502, 0x2503, 0x2504], "ADLIST-18", "join 2+2")
        spliced = _addresses(main)
        assert spliced[:2] == main_addrs, (
            f"DIAG: ADLIST-18; input=join 2+2; expected original addrs={main_addrs}; "
            f"actual first addrs={spliced[:2]}"
        )
        assert spliced[2:] == other_addrs, (
            f"DIAG: ADLIST-18; input=join 2+2; expected spliced addrs={other_addrs}; "
            f"actual tail addrs={spliced[2:]}"
        )
        lib.list_add_node_to_tail(other, 0x2599)
        _expect_state(other, [0x2599], "ADLIST-18", "other reusable after join")
    finally:
        lib.list_release(main)
        lib.list_release(other)

    with_empty_other = _build([0x25A1], "join empty other")
    empty_other = _new_list()
    try:
        lib.list_join(with_empty_other, empty_other)
        _expect_state(with_empty_other, [0x25A1], "ADLIST-18", "join with empty other")
        _expect_state(empty_other, [], "ADLIST-18", "empty other stays empty")
    finally:
        lib.list_release(with_empty_other)
        lib.list_release(empty_other)

    empty_main = _new_list()
    from_other = _build([0x25B1, 0x25B2], "join into empty main")
    try:
        lib.list_join(empty_main, from_other)
        _expect_state(empty_main, [0x25B1, 0x25B2], "ADLIST-18", "join into empty main")
        _expect_state(from_other, [], "ADLIST-18", "source emptied after join into empty main")
    finally:
        lib.list_release(empty_main)
        lib.list_release(from_other)

    both_empty_a = _new_list()
    both_empty_b = _new_list()
    try:
        lib.list_join(both_empty_a, both_empty_b)
        _expect_state(both_empty_a, [], "ADLIST-18", "join both empty target")
        _expect_state(both_empty_b, [], "ADLIST-18", "join both empty source")
    finally:
        lib.list_release(both_empty_a)
        lib.list_release(both_empty_b)


def test_join_then_release_frees_all_values():
    freed = []

    @FREE_CB
    def free(value):
        freed.append(value)

    _KEEP_ALIVE.append(free)
    main = _new_list()
    main.contents.free = _addr(free)
    other = _new_list()
    other.contents.free = _addr(free)
    for value in (0x2601, 0x2602):
        lib.list_add_node_to_tail(main, value)
    for value in (0x2603, 0x2604):
        lib.list_add_node_to_tail(other, value)
    lib.list_join(main, other)
    lib.list_release(other)
    assert _sorted_values(freed) == [], (
        f"DIAG: ADLIST-18; input=release emptied source; expected freed=[]; "
        f"actual freed={_sorted_values(freed)}"
    )
    lib.list_release(main)
    assert _sorted_values(freed) == _sorted_values([0x2601, 0x2602, 0x2603, 0x2604]), (
        f"DIAG: ADLIST-18; input=release joined list; "
        f"expected freed={_sorted_values([0x2601, 0x2602, 0x2603, 0x2604])}; "
        f"actual freed={_sorted_values(freed)}"
    )


def test_zmalloc_accounting_for_lifecycle():
    before = lib.zmalloc_used_memory()
    lst = _new_list()
    try:
        after_create = lib.zmalloc_used_memory()
        need = before + ctypes.sizeof(List)
        assert after_create >= need, (
            f"DIAG: ADLIST-19; input=create; expected used>={need}; actual used={after_create}"
        )
        for value in (0x2701, 0x2702, 0x2703):
            lib.list_add_node_to_tail(lst, value)
        after_add = lib.zmalloc_used_memory()
        need_nodes = after_create + 3 * ctypes.sizeof(ListNode)
        assert after_add >= need_nodes, (
            f"DIAG: ADLIST-19; input=3 add tail; expected used>={need_nodes}; "
            f"actual used={after_add}"
        )
        node = lib.list_index(lst, 1)
        lib.list_delete_node(lst, node)
        after_delete = lib.zmalloc_used_memory()
        assert after_delete < after_add, (
            f"DIAG: ADLIST-19; input=delete middle; expected used<{after_add}; "
            f"actual used={after_delete}"
        )
        floor = after_create + 2 * ctypes.sizeof(ListNode)
        assert after_delete >= floor, (
            f"DIAG: ADLIST-19; input=delete middle; expected used>={floor}; "
            f"actual used={after_delete}"
        )
        lib.list_empty(lst)
        assert lib.zmalloc_used_memory() == after_create, (
            f"DIAG: ADLIST-19; input=list_empty; expected used={after_create}; "
            f"actual used={lib.zmalloc_used_memory()}"
        )
    finally:
        lib.list_release(lst)
    assert lib.zmalloc_used_memory() == before, (
        f"DIAG: ADLIST-19; input=release; expected used={before}; "
        f"actual used={lib.zmalloc_used_memory()}"
    )


_RANDOM_CLAUSES = {
    0: "ADLIST-04",
    1: "ADLIST-05",
    2: "ADLIST-06",
    3: "ADLIST-07",
    4: "ADLIST-16",
    5: "ADLIST-17",
    6: "ADLIST-15",
    7: "ADLIST-14",
    8: "ADLIST-14",
    9: "ADLIST-02",
}


@pytest.mark.parametrize("seed", [1, 20261223, random.SystemRandom().randrange(1, 2**31 - 1)])
def test_random_model_mixed_operations(seed):
    rng = random.Random(seed)
    model = []
    freed = []
    removed = []
    next_value = 0x5000

    @FREE_CB
    def free(value):
        freed.append(value)

    _KEEP_ALIVE.append(free)
    lst = _new_list()
    lst.contents.free = _addr(free)
    try:
        for step in range(400):
            op = rng.randrange(10)
            clause = _RANDOM_CLAUSES[op]
            scenario = f"seed={seed} step={step} op={op} len={len(model)}"
            if op in (0, 1) and len(model) < 64:
                value = next_value
                next_value += 1
                if op == 0:
                    _expect_same_handle(
                        lib.list_add_node_to_head(lst, value), lst, "ADLIST-04", scenario
                    )
                    model.insert(0, value)
                else:
                    _expect_same_handle(
                        lib.list_add_node_to_tail(lst, value), lst, "ADLIST-05", scenario
                    )
                    model.append(value)
            elif op == 2 and 0 < len(model) < 64:
                node_pos = rng.randrange(len(model))
                value = next_value
                next_value += 1
                node = lib.list_index(lst, node_pos)
                assert node is not None, (
                    f"DIAG: ADLIST-15; input={scenario} lookup pos={node_pos}; "
                    f"expected node; actual=NULL"
                )
                after = rng.randrange(2)
                _expect_same_handle(
                    lib.list_insert_node(lst, node, value, after),
                    lst,
                    "ADLIST-06",
                    f"{scenario} pos={node_pos} after={after}",
                )
                model.insert(node_pos + after, value)
            elif op == 3 and len(model) > 0:
                del_pos = rng.randrange(len(model))
                node = lib.list_index(lst, del_pos)
                assert node is not None, (
                    f"DIAG: ADLIST-15; input={scenario} lookup pos={del_pos}; "
                    f"expected node; actual=NULL"
                )
                lib.list_delete_node(lst, node)
                removed.append(model.pop(del_pos))
            elif op == 4 and len(model) >= 2:
                lib.list_rotate_tail_to_head(lst)
                model.insert(0, model.pop())
            elif op == 5 and len(model) >= 2:
                lib.list_rotate_head_to_tail(lst)
                model.append(model.pop(0))
            elif op == 6:
                index = rng.randint(-len(model) - 2, len(model) + 2)
                node = lib.list_index(lst, index)
                if -len(model) <= index < len(model):
                    assert node is not None, (
                        f"DIAG: ADLIST-15; input={scenario} index={index}; "
                        f"expected node; actual=NULL"
                    )
                    got = _node(node).contents.value
                    assert got == model[index], (
                        f"DIAG: ADLIST-15; input={scenario} index={index}; "
                        f"expected={model[index]}; actual={got}"
                    )
                else:
                    assert node is None, (
                        f"DIAG: ADLIST-15; input={scenario} index={index} out of range; "
                        f"expected=NULL; actual={node}"
                    )
            elif op == 7 and len(model) > 0:
                key = model[rng.randrange(len(model))]
                node = lib.list_search_key(lst, key)
                assert node is not None, (
                    f"DIAG: ADLIST-14; input={scenario} key={key}; expected node; actual=NULL"
                )
                got = _node(node).contents.value
                assert got == key, (
                    f"DIAG: ADLIST-14; input={scenario} key={key}; expected={key}; actual={got}"
                )
            elif op == 8:
                key = 0x900000 + step
                node = lib.list_search_key(lst, key)
                assert node is None, (
                    f"DIAG: ADLIST-14; input={scenario} missing key={key}; "
                    f"expected=NULL; actual={node}"
                )
            elif op == 9 and len(model) > 0:
                lib.list_empty(lst)
                removed.extend(model)
                model = []
            _expect_state(lst, model, clause, scenario)
        while model:
            node = lib.list_index(lst, 0)
            lib.list_delete_node(lst, node)
            removed.append(model.pop(0))
        _expect_state(lst, [], "ADLIST-07", f"seed={seed} drained all nodes")
    finally:
        lib.list_release(lst)
    if _sorted_values(freed) != _sorted_values(removed):
        mismatch = _sorted_values(set(freed) ^ set(removed))
        pytest.fail(
            f"DIAG: ADLIST-07; input=seed={seed} teardown; "
            f"expected freed count={len(removed)}; actual freed count={len(freed)}; "
            f"first mismatch={mismatch[:4]}"
        )


def test_adlist21_create_allocation_failure_returns_null(oom_probe):
    contract = "ADLIST-21"
    base = "input=list_create with allocation failure injected"
    result, fields = _oom_probe_report(oom_probe, PROBE_SCN_CREATE_FAIL, None, contract, base)
    assert fields["op0_nonnull"] == 0, (
        f"DIAG: {contract}; {base}; op=list_create; expected=NULL return; "
        f"actual={'non-NULL' if fields['op0_nonnull'] else 'NULL'}"
    )
    assert fields["used_after"] == fields["used_before"], (
        f"DIAG: {contract}; {base}; op=used memory after failed create; "
        f"expected used={fields['used_before']}; actual used={fields['used_after']}"
    )
    assert result.returncode == 0, (
        f"DIAG: {contract}; {base}; expected=probe exit 0; actual=exit {result.returncode}"
    )


def test_adlist22_iterator_allocation_failure_keeps_state(oom_probe):
    contract = "ADLIST-22"
    base = (
        "input=list_get_iterator(LIST_START_TAIL) with allocation failure injected; "
        "list=3 nodes; existing LIST_START_HEAD iterator advanced twice"
    )
    result, fields = _oom_probe_report(oom_probe, PROBE_SCN_ITER_FAIL, None, contract, base)
    assert fields["op0_nonnull"] == 0, (
        f"DIAG: {contract}; {base}; op=list_get_iterator(LIST_START_TAIL); "
        f"expected=NULL return; actual={'non-NULL' if fields['op0_nonnull'] else 'NULL'}"
    )
    assert fields["iter_cached_ok"] == 1, (
        f"DIAG: {contract}; {base}; op=existing iterator cached next; "
        f"expected=third node unchanged; "
        f"actual={'unchanged' if fields['iter_cached_ok'] else 'changed'}"
    )
    assert fields["iter_direction_ok"] == 1, (
        f"DIAG: {contract}; {base}; op=existing iterator direction; "
        f"expected=LIST_START_HEAD unchanged; "
        f"actual={'unchanged' if fields['iter_direction_ok'] else 'changed'}"
    )
    assert fields["iter_drain_len"] == 1, (
        f"DIAG: {contract}; {base}; op=resume existing iterator; "
        f"expected remaining nodes=1; actual={fields['iter_drain_len']}"
    )
    assert fields["iter_drain_value"] == PROBE_ITER_V2, (
        f"DIAG: {contract}; {base}; op=resume existing iterator value; "
        f"expected={hex(PROBE_ITER_V2)}; actual={hex(fields['iter_drain_value'])}"
    )
    assert fields["list_len"] == 3, (
        f"DIAG: {contract}; {base}; op=list_length; expected=3; actual={fields['list_len']}"
    )
    for pos, expected in enumerate((PROBE_ITER_V0, PROBE_ITER_V1, PROBE_ITER_V2)):
        assert fields[f"value{pos}"] == expected, (
            f"DIAG: {contract}; {base}; op=original value pos={pos}; "
            f"expected={hex(expected)}; actual={hex(fields[f'value{pos}'])}"
        )
    assert fields["link_errors"] == 0, (
        f"DIAG: {contract}; {base}; op=link integrity mask; expected=0; "
        f"actual={fields['link_errors']}"
    )
    assert fields["used_after"] == fields["used_before"], (
        f"DIAG: {contract}; {base}; op=used memory after failed iterator; "
        f"expected used={fields['used_before']}; actual used={fields['used_after']}"
    )
    assert result.returncode == 0, (
        f"DIAG: {contract}; {base}; expected=probe exit 0; actual=exit {result.returncode}"
    )


def test_adlist23_duplicate_header_failure_keeps_original(oom_probe):
    contract = "ADLIST-23"
    base = (
        "input=list_duplicate with allocation failure injected at the first allocation; "
        "original=3 nodes without hooks"
    )
    result, fields = _oom_probe_report(oom_probe, PROBE_SCN_DUP_HEADER_FAIL, None, contract, base)
    assert fields["op0_nonnull"] == 0, (
        f"DIAG: {contract}; {base}; op=list_duplicate; expected=NULL return; "
        f"actual={'non-NULL' if fields['op0_nonnull'] else 'NULL'}"
    )
    assert fields["list_len"] == 3, (
        f"DIAG: {contract}; {base}; op=original list_length; expected=3; "
        f"actual={fields['list_len']}"
    )
    for pos, expected in enumerate((PROBE_DUP_V0, PROBE_DUP_V1, PROBE_DUP_V2)):
        assert fields[f"value{pos}"] == expected, (
            f"DIAG: {contract}; {base}; op=original value pos={pos}; "
            f"expected={hex(expected)}; actual={hex(fields[f'value{pos}'])}"
        )
    assert fields["link_errors"] == 0, (
        f"DIAG: {contract}; {base}; op=original link integrity mask; expected=0; "
        f"actual={fields['link_errors']}"
    )
    assert fields["used_after"] == fields["used_before"], (
        f"DIAG: {contract}; {base}; op=used memory after failed duplicate; "
        f"expected used={fields['used_before']}; actual used={fields['used_after']}"
    )
    assert result.returncode == 0, (
        f"DIAG: {contract}; {base}; expected=probe exit 0; actual=exit {result.returncode}"
    )


@pytest.mark.parametrize(
    ("name", "code", "node_successes"),
    [
        ("hooked", PROBE_SCN_DUP_NODE_HOOKED, 0),
        ("hooked", PROBE_SCN_DUP_NODE_HOOKED, 1),
        ("hooked", PROBE_SCN_DUP_NODE_HOOKED, 2),
        ("shared", PROBE_SCN_DUP_NODE_SHARED, 1),
        ("no-free-hook", PROBE_SCN_DUP_NODE_NOFREE, 1),
    ],
)
def test_adlist24_duplicate_node_failure_rolls_back(oom_probe, name, code, node_successes):
    contract = "ADLIST-24"
    base = (
        f"input=list_duplicate with node allocation failing after {node_successes} "
        f"successful node allocations; hooks={name}; original=3 nodes"
    )
    result, fields = _oom_probe_report(oom_probe, code, node_successes, contract, base)
    assert fields["op0_nonnull"] == 0, (
        f"DIAG: {contract}; {base}; op=list_duplicate; expected=NULL return; "
        f"actual={'non-NULL' if fields['op0_nonnull'] else 'NULL'}"
    )
    assert fields["list_len"] == 3, (
        f"DIAG: {contract}; {base}; op=original list_length; expected=3; "
        f"actual={fields['list_len']}"
    )
    for pos, expected in enumerate((PROBE_DUP_V0, PROBE_DUP_V1, PROBE_DUP_V2)):
        assert fields[f"value{pos}"] == expected, (
            f"DIAG: {contract}; {base}; op=original value pos={pos}; "
            f"expected={hex(expected)}; actual={hex(fields[f'value{pos}'])}"
        )
    assert fields["link_errors"] == 0, (
        f"DIAG: {contract}; {base}; op=original link integrity mask; expected=0; "
        f"actual={fields['link_errors']}"
    )
    assert fields["used_after"] == fields["used_before"], (
        f"DIAG: {contract}; {base}; op=used memory after rollback; "
        f"expected used={fields['used_before']}; actual used={fields['used_after']}"
    )
    if code == PROBE_SCN_DUP_NODE_HOOKED:
        assert fields["freed_copied"] == node_successes, (
            f"DIAG: {contract}; {base}; op=free hook on copied values; "
            f"expected calls={node_successes} (one per copied value); "
            f"actual={fields['freed_copied']}"
        )
        assert fields["freed_orphan"] == 1, (
            f"DIAG: {contract}; {base}; op=free hook on the orphan hook value; "
            f"expected calls=1 (exactly once for the just-duplicated value); "
            f"actual={fields['freed_orphan']}"
        )
        assert fields["freed_shared"] == 0, (
            f"DIAG: {contract}; {base}; op=free hook on original shared values; "
            f"expected calls=0; actual={fields['freed_shared']}"
        )
        assert fields["freed_count"] == node_successes + 1, (
            f"DIAG: {contract}; {base}; op=total free hook calls; "
            f"expected={node_successes + 1}; actual={fields['freed_count']}"
        )
    elif code == PROBE_SCN_DUP_NODE_SHARED:
        assert fields["freed_count"] == 0, (
            f"DIAG: {contract}; {base}; op=free hook calls during rollback; "
            f"expected=0 (shared values are not from the duplicate hook); "
            f"actual={fields['freed_count']}"
        )
        assert fields["freed_shared"] == 0, (
            f"DIAG: {contract}; {base}; op=free hook on shared original values; "
            f"expected calls=0; actual={fields['freed_shared']}"
        )
    assert result.returncode == 0, (
        f"DIAG: {contract}; {base}; expected=probe exit 0; actual=exit {result.returncode}"
    )
