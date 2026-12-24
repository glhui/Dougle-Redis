#include "ds/adlist.h"
#include "memory/zmalloc.h"

#include <malloc.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

enum ProbeConfig {
    PROBE_PASS = 0,
    PROBE_FAIL = 1,
    PROBE_INTERNAL = 2,
    PROBE_ARENA_BYTES = 64 * 1024,
    PROBE_ARENA_ALIGN = 16,
    PROBE_VALUE_HEAD = 0x5A01,
    PROBE_VALUE_TAIL = 0x5A02,
    PROBE_VALUE_NEW = 0x5A03,
    PROBE_ITER_V0 = 0x5B01,
    PROBE_ITER_V1 = 0x5B02,
    PROBE_ITER_V2 = 0x5B03,
    PROBE_DUP_V0 = 0x5C01,
    PROBE_DUP_V1 = 0x5C02,
    PROBE_DUP_V2 = 0x5C03,
    PROBE_HOOK_TAG = 0x100000,
    PROBE_FREED_MAX = 16,
    PROBE_SCN_ADD_INSERT = 0,
    PROBE_SCN_CREATE_FAIL = 1,
    PROBE_SCN_ITER_FAIL = 2,
    PROBE_SCN_DUP_HEADER_FAIL = 3,
    PROBE_SCN_DUP_NODE_HOOKED = 4,
    PROBE_SCN_DUP_NODE_SHARED = 5,
    PROBE_SCN_DUP_NODE_NOFREE = 6,
    PROBE_SCN_LAST = 6,
    PROBE_FAIL_OFF = 0,
    PROBE_FAIL_ALL = 1,
    PROBE_FAIL_NODE_COUNTDOWN = 2
};

struct ProbeReport {
    unsigned long scenario;
    unsigned long op_nonnull[3];
    unsigned long list_len;
    unsigned long values[3];
    unsigned long link_errors;
    unsigned long freed_count;
    unsigned long freed_copied;
    unsigned long freed_orphan;
    unsigned long freed_shared;
    unsigned long iter_cached_ok;
    unsigned long iter_direction_ok;
    unsigned long iter_drain_len;
    unsigned long iter_drain_value;
    unsigned long used_before;
    unsigned long used_after;
};

struct ArenaHeader {
    size_t size;
};

union ArenaStorage {
    unsigned char bytes[PROBE_ARENA_BYTES];
    long double aligned;
};

static union ArenaStorage s_arena;

static size_t s_arena_used;

static int s_fail_mode;

static unsigned long s_node_successes;

static int s_child_pid;

static int s_report_fd;

static List *s_parent_list;

static unsigned long s_freed_values[PROBE_FREED_MAX];

static unsigned long s_freed_count;

static void probe_oom_returning(size_t size) {
    (void)size;
}

static void *probe_arena_alloc(const size_t size) {
    size_t base;
    unsigned char *block;

    if (s_fail_mode == PROBE_FAIL_ALL)
        return NULL;
    if (s_fail_mode == PROBE_FAIL_NODE_COUNTDOWN && size == sizeof(ListNode)) {
        if (s_node_successes == 0) {
            s_fail_mode = PROBE_FAIL_OFF;
            return NULL;
        }
        s_node_successes--;
    }
    base = (s_arena_used + PROBE_ARENA_ALIGN - 1) / PROBE_ARENA_ALIGN * PROBE_ARENA_ALIGN;
    if (base > PROBE_ARENA_BYTES - PROBE_ARENA_ALIGN)
        return NULL;
    if (size > PROBE_ARENA_BYTES - base - PROBE_ARENA_ALIGN)
        return NULL;
    block = s_arena.bytes + base + PROBE_ARENA_ALIGN;
    ((struct ArenaHeader *)(void *)(s_arena.bytes + base))->size = size;
    s_arena_used = base + PROBE_ARENA_ALIGN + size;
    return block;
}

static size_t probe_arena_size(const void *ptr) {
    const unsigned char *block = ptr;
    const struct ArenaHeader *header;

    if (ptr == NULL)
        return 0;
    header = (const struct ArenaHeader *)(const void *)(block - PROBE_ARENA_ALIGN);
    return header->size;
}

void *malloc(size_t size) {
    return probe_arena_alloc(size);
}

void free(void *ptr) {
    (void)ptr;
}

// NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
void *calloc(size_t nmemb, size_t size) {
    void *ptr;
    size_t total;

    if (nmemb != 0 && size > SIZE_MAX / nmemb)
        return NULL;
    total = nmemb * size;
    ptr = probe_arena_alloc(total);
    if (ptr != NULL)
        memset(ptr, 0, total);
    return ptr;
}

void *realloc(void *ptr, size_t size) {
    void *fresh;
    size_t old_size;

    if (ptr == NULL)
        return probe_arena_alloc(size);
    if (size == 0)
        return NULL;
    old_size = probe_arena_size(ptr);
    if (size <= old_size)
        return ptr;
    fresh = probe_arena_alloc(size);
    if (fresh == NULL)
        return NULL;
    memcpy(fresh, ptr, old_size);
    return fresh;
}

size_t malloc_usable_size(void *ptr) {
    return probe_arena_size(ptr);
}

static void *probe_dup_hook(void *value) {
    return (void *)(uintptr_t)((uintptr_t)value + PROBE_HOOK_TAG);
}

static void probe_free_hook(void *value) {
    if (s_freed_count < PROBE_FREED_MAX)
        s_freed_values[s_freed_count] = (unsigned long)(uintptr_t)value;
    s_freed_count++;
}

static void probe_send_report(const struct ProbeReport *report) {
    if (write(s_report_fd, report, sizeof(*report)) != (ssize_t)sizeof(*report))
        _exit(PROBE_INTERNAL);
}

static void probe_record_list_state(struct ProbeReport *report, const List *list) {
    const ListNode *node = list_get_first_node(list);
    const ListNode *previous = NULL;
    unsigned long walked = 0;

    report->list_len = list_length(list);
    while (node != NULL && walked < 3 && walked < report->list_len + 2) {
        report->values[walked] = (unsigned long)(uintptr_t)list_get_node_value(node);
        if (list_get_previous_node(node) != previous)
            report->link_errors |= 2;
        previous = node;
        node = list_get_next_node(node);
        walked++;
    }
    if (walked != report->list_len)
        report->link_errors |= 4;
    if (previous != list_get_last_node(list))
        report->link_errors |= 8;
    if (previous != NULL && list_get_next_node(previous) != NULL)
        report->link_errors |= 16;
}

static void probe_classify_freed(struct ProbeReport *report, const unsigned long copied) {
    unsigned long i;

    report->freed_count = s_freed_count;
    for (i = 0; i < s_freed_count && i < PROBE_FREED_MAX; i++) {
        const unsigned long value = s_freed_values[i];
        if (value >= PROBE_DUP_V0 + PROBE_HOOK_TAG && value <= PROBE_DUP_V2 + PROBE_HOOK_TAG) {
            const unsigned long source = value - PROBE_HOOK_TAG - PROBE_DUP_V0;
            if (source < copied)
                report->freed_copied++;
            else if (source == copied)
                report->freed_orphan++;
        } else if (value >= PROBE_DUP_V0 && value <= PROBE_DUP_V2) {
            report->freed_shared++;
        }
    }
}

static int probe_add_insert_matches(const struct ProbeReport *report) {
    if (report->op_nonnull[0] != 0 || report->op_nonnull[1] != 0 || report->op_nonnull[2] != 0)
        return 0;
    if (report->list_len != 2)
        return 0;
    if (report->values[0] != PROBE_VALUE_HEAD || report->values[1] != PROBE_VALUE_TAIL)
        return 0;
    return report->link_errors == 0;
}

static int probe_scenario_add_insert(List *list) {
    struct ProbeReport report;
    ListNode *tail;
    void *node_value = (void *)(uintptr_t)PROBE_VALUE_NEW;

    memset(&report, 0, sizeof(report));
    report.scenario = PROBE_SCN_ADD_INSERT;
    report.used_before = zmalloc_used_memory();
    s_fail_mode = PROBE_FAIL_ALL;
    report.op_nonnull[0] = list_add_node_to_head(list, node_value) != NULL;
    report.op_nonnull[1] = list_add_node_to_tail(list, node_value) != NULL;
    tail = list_get_last_node(list);
    if (tail != NULL) {
        report.op_nonnull[2] = list_insert_node(list, tail, node_value, 1) != NULL;
    } else {
        report.link_errors |= 32;
    }
    report.used_after = zmalloc_used_memory();
    probe_record_list_state(&report, list);
    probe_send_report(&report);
    if (probe_add_insert_matches(&report))
        return PROBE_PASS;
    return PROBE_FAIL;
}

static int probe_scenario_create(void) {
    struct ProbeReport report;

    memset(&report, 0, sizeof(report));
    report.scenario = PROBE_SCN_CREATE_FAIL;
    report.used_before = zmalloc_used_memory();
    s_fail_mode = PROBE_FAIL_ALL;
    report.op_nonnull[0] = list_create() != NULL;
    report.used_after = zmalloc_used_memory();
    probe_send_report(&report);
    return PROBE_PASS;
}

static int probe_scenario_iterator(void) {
    struct ProbeReport report;
    List *list;
    ListIterator *existing;
    const ListNode *expected_next;
    const ListNode *node;

    memset(&report, 0, sizeof(report));
    report.scenario = PROBE_SCN_ITER_FAIL;
    list = list_create();
    if (list == NULL)
        _exit(PROBE_INTERNAL);
    if (list_add_node_to_tail(list, (void *)(uintptr_t)PROBE_ITER_V0) == NULL)
        _exit(PROBE_INTERNAL);
    if (list_add_node_to_tail(list, (void *)(uintptr_t)PROBE_ITER_V1) == NULL)
        _exit(PROBE_INTERNAL);
    if (list_add_node_to_tail(list, (void *)(uintptr_t)PROBE_ITER_V2) == NULL)
        _exit(PROBE_INTERNAL);
    existing = list_get_iterator(list, LIST_START_HEAD);
    if (existing == NULL)
        _exit(PROBE_INTERNAL);
    if (list_iterator_next(existing) == NULL)
        _exit(PROBE_INTERNAL);
    if (list_iterator_next(existing) == NULL)
        _exit(PROBE_INTERNAL);
    expected_next = list_index(list, 2);
    if (expected_next == NULL)
        _exit(PROBE_INTERNAL);
    report.used_before = zmalloc_used_memory();
    s_fail_mode = PROBE_FAIL_ALL;
    report.op_nonnull[0] = list_get_iterator(list, LIST_START_TAIL) != NULL;
    report.used_after = zmalloc_used_memory();
    report.iter_cached_ok = existing->next == expected_next;
    report.iter_direction_ok = existing->direction == LIST_START_HEAD;
    node = list_iterator_next(existing);
    while (node != NULL) {
        report.iter_drain_value = (unsigned long)(uintptr_t)list_get_node_value(node);
        report.iter_drain_len++;
        node = list_iterator_next(existing);
    }
    probe_record_list_state(&report, list);
    probe_send_report(&report);
    return PROBE_PASS;
}

static List *probe_build_dup_list(const int scenario) {
    List *list;
    unsigned long i;

    list = list_create();
    if (list == NULL)
        _exit(PROBE_INTERNAL);
    if (scenario == PROBE_SCN_DUP_NODE_HOOKED || scenario == PROBE_SCN_DUP_NODE_NOFREE)
        list_set_duplicate(list, probe_dup_hook);
    if (scenario == PROBE_SCN_DUP_NODE_HOOKED || scenario == PROBE_SCN_DUP_NODE_SHARED)
        list_set_free(list, probe_free_hook);
    for (i = 0; i < 3; i++) {
        if (list_add_node_to_tail(list, (void *)(uintptr_t)(PROBE_DUP_V0 + i)) == NULL)
            _exit(PROBE_INTERNAL);
    }
    return list;
}

static int probe_scenario_dup_header(void) {
    struct ProbeReport report;
    List *list;

    memset(&report, 0, sizeof(report));
    report.scenario = PROBE_SCN_DUP_HEADER_FAIL;
    list = probe_build_dup_list(PROBE_SCN_DUP_HEADER_FAIL);
    report.used_before = zmalloc_used_memory();
    s_fail_mode = PROBE_FAIL_ALL;
    report.op_nonnull[0] = list_duplicate(list) != NULL;
    report.used_after = zmalloc_used_memory();
    probe_record_list_state(&report, list);
    probe_send_report(&report);
    return PROBE_PASS;
}

static int probe_scenario_dup_node(const int scenario) {
    struct ProbeReport report;
    List *list;
    const unsigned long copied = s_node_successes;

    memset(&report, 0, sizeof(report));
    report.scenario = (unsigned long)scenario;
    list = probe_build_dup_list(scenario);
    s_freed_count = 0;
    report.used_before = zmalloc_used_memory();
    s_fail_mode = PROBE_FAIL_NODE_COUNTDOWN;
    report.op_nonnull[0] = list_duplicate(list) != NULL;
    report.used_after = zmalloc_used_memory();
    probe_classify_freed(&report, copied);
    probe_record_list_state(&report, list);
    probe_send_report(&report);
    return PROBE_PASS;
}

static void probe_child_run(const int scenario) {
    int exit_code;

    switch (scenario) {
    case PROBE_SCN_ADD_INSERT:
        exit_code = probe_scenario_add_insert(s_parent_list);
        break;
    case PROBE_SCN_CREATE_FAIL:
        exit_code = probe_scenario_create();
        break;
    case PROBE_SCN_ITER_FAIL:
        exit_code = probe_scenario_iterator();
        break;
    case PROBE_SCN_DUP_HEADER_FAIL:
        exit_code = probe_scenario_dup_header();
        break;
    case PROBE_SCN_DUP_NODE_HOOKED:
    case PROBE_SCN_DUP_NODE_SHARED:
    case PROBE_SCN_DUP_NODE_NOFREE:
        exit_code = probe_scenario_dup_node(scenario);
        break;
    default:
        exit_code = PROBE_INTERNAL;
        break;
    }
    _exit(exit_code);
}

static void probe_print_report(const struct ProbeReport *report) {
    printf("scenario=%lu\n", report->scenario);
    printf("op0_nonnull=%lu\n", report->op_nonnull[0]);
    printf("op1_nonnull=%lu\n", report->op_nonnull[1]);
    printf("op2_nonnull=%lu\n", report->op_nonnull[2]);
    printf("list_len=%lu\n", report->list_len);
    printf("value0=%lu\n", report->values[0]);
    printf("value1=%lu\n", report->values[1]);
    printf("value2=%lu\n", report->values[2]);
    printf("link_errors=%lu\n", report->link_errors);
    printf("freed_count=%lu\n", report->freed_count);
    printf("freed_copied=%lu\n", report->freed_copied);
    printf("freed_orphan=%lu\n", report->freed_orphan);
    printf("freed_shared=%lu\n", report->freed_shared);
    printf("iter_cached_ok=%lu\n", report->iter_cached_ok);
    printf("iter_direction_ok=%lu\n", report->iter_direction_ok);
    printf("iter_drain_len=%lu\n", report->iter_drain_len);
    printf("iter_drain_value=%lu\n", report->iter_drain_value);
    printf("used_before=%lu\n", report->used_before);
    printf("used_after=%lu\n", report->used_after);
}

static int probe_parent(const int report_fd) {
    struct ProbeReport report;
    int status;
    ssize_t got;

    memset(&report, 0, sizeof(report));
    if (waitpid(s_child_pid, &status, 0) != s_child_pid)
        return PROBE_INTERNAL;
    got = read(report_fd, &report, sizeof(report));
    close(report_fd);
    if (got != (ssize_t)sizeof(report)) {
        printf("report_bytes=%zd\n", got);
    } else {
        probe_print_report(&report);
    }
    if (!WIFEXITED(status)) {
        printf("child_signal=%d\n", WTERMSIG(status));
        return PROBE_FAIL;
    }
    printf("child_exit=%d\n", WEXITSTATUS(status));
    if (WEXITSTATUS(status) != PROBE_PASS)
        return PROBE_FAIL;
    return PROBE_PASS;
}

int main(int argc, char **argv) {
    int scenario = PROBE_SCN_ADD_INSERT;
    int fds[2];

    s_node_successes = 1;
    if (argc > 1) {
        char *end = NULL;
        const long parsed = strtol(argv[1], &end, 10);
        if (end == argv[1] || *end != '\0')
            return PROBE_INTERNAL;
        scenario = (int)parsed;
    }
    if (argc > 2) {
        char *end = NULL;
        const long parsed = strtol(argv[2], &end, 10);
        if (end == argv[2] || *end != '\0' || parsed < 0)
            return PROBE_INTERNAL;
        s_node_successes = (unsigned long)parsed;
    }
    if (scenario < PROBE_SCN_ADD_INSERT || scenario > PROBE_SCN_LAST)
        return PROBE_INTERNAL;
    if (scenario == PROBE_SCN_ADD_INSERT) {
        s_parent_list = list_create();
        if (s_parent_list == NULL)
            return PROBE_INTERNAL;
        if (list_add_node_to_head(s_parent_list, (void *)(uintptr_t)PROBE_VALUE_HEAD) == NULL)
            return PROBE_INTERNAL;
        if (list_add_node_to_tail(s_parent_list, (void *)(uintptr_t)PROBE_VALUE_TAIL) == NULL)
            return PROBE_INTERNAL;
    }
    if (pipe(fds) != 0)
        return PROBE_INTERNAL;
    s_child_pid = fork();
    if (s_child_pid < 0)
        return PROBE_INTERNAL;
    if (s_child_pid == 0) {
        close(fds[0]);
        s_report_fd = fds[1];
        zmalloc_set_oom_handler(probe_oom_returning);
        probe_child_run(scenario);
    }
    close(fds[1]);
    if (s_parent_list != NULL)
        list_release(s_parent_list);
    return probe_parent(fds[0]);
}
