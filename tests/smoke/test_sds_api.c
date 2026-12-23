#include "ds/sds.h"
#include "memory/zmalloc.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum SdsLimits {
    ONE_MB = 1024 * 1024,
    TWO_MB = 2 * 1024 * 1024,
    FUZZ_ROUNDS = 5000,
    FUZZ_MAX_MODEL = 131072
};

const char *s_tag = "";

static int fail(const char *detail) {
    fprintf(stderr, "FAIL: %s: %s\n", s_tag, detail);
    return 1;
}

struct Expected {
    const unsigned char *data;
    size_t len;
};

static struct Expected expected_from(const void *data, const size_t len) {
    struct Expected exp;
    exp.data = (const unsigned char *)data;
    exp.len = len;
    return exp;
}

static struct Expected expected_text(const char *text) {
    return expected_from(text, strlen(text));
}

static int expect_sds(const char *s, const struct Expected exp) {
    if (s == NULL) {
        return fail("sds is NULL");
    }
    if (exp.len > 0 && memcmp(s, exp.data, exp.len) != 0) {
        return fail("content mismatch");
    }
    if (s[exp.len] != '\0') {
        return fail("missing NUL terminator");
    }
    return 0;
}

static size_t type_capacity(const unsigned char type) {
    const size_t width = sds_type_width(type);
    if (width == 0) {
        return 31;
    }
    if (width >= sizeof(size_t)) {
        return SIZE_MAX;
    }
    return ((size_t)1 << (8 * width)) - 1;
}

static int expect_header(Sds s) {
    const unsigned char flags = (unsigned char)s[-1];
    const unsigned char type = sds_type_of(flags);
    const size_t len = sdslen(s);
    const size_t alloc = sdsalloc(s);
    const char *problem = NULL;

    if (type > SDS_TYPE_64) {
        problem = "type out of range";
    } else if (sds_header_size(s) != 2 * sds_type_width(type) + 1) {
        problem = "header size mismatch";
    } else if (alloc < len) {
        problem = "alloc smaller than len";
    } else if (sdsavail(s) != alloc - len) {
        problem = "avail mismatch";
    } else if (s[len] != '\0') {
        problem = "missing terminator";
    } else if (alloc > type_capacity(type)) {
        problem = "alloc exceeds type capacity";
    } else if (type == SDS_TYPE_5 && len != (size_t)((unsigned)flags >> (unsigned)SDS_TYPE_BITS)) {
        problem = "type5 length mismatch";
    }
    if (problem == NULL) {
        return 0;
    }
    fprintf(stderr, "FAIL: %s: len=%zu alloc=%zu type=%u: %s\n", s_tag, len, alloc, (unsigned)type,
            problem);
    return 1;
}

static int check_memory(const size_t baseline) {
    const size_t got = zmalloc_used_memory();
    if (got != baseline) {
        fprintf(stderr, "FAIL: %s: used_memory=%zu expected=%zu\n", s_tag, got, baseline);
        return 1;
    }
    return 0;
}

static unsigned int rng_next(unsigned int *state) {
    *state = *state * 1103515245u + 12345u;
    return (*state >> 16u) & 0x7fffffffu;
}

struct Pattern {
    unsigned char *buf;
    size_t len;
    unsigned int seed;
};

static void fill_pattern(const struct Pattern pat) {
    unsigned int state = pat.seed;
    size_t i;
    for (i = 0; i < pat.len; i++) {
        pat.buf[i] = (unsigned char)(rng_next(&state) & 0xffu);
    }
}

static int test_create_thresholds(void) {
    const size_t sizes[] = {0, 1, 31, 32, 255, 256, 65535, 65536};
    const size_t count = sizeof(sizes) / sizeof(sizes[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char *buf = malloc(65536);
    size_t i;
    if (buf == NULL) {
        return fail("harness malloc failed");
    }
    s_tag = "create_thresholds";
    fill_pattern((struct Pattern){.buf = buf, .len = 65536, .seed = 1u});
    for (i = 0; i < count; i++) {
        const size_t n = sizes[i];
        const size_t used_before = zmalloc_used_memory();
        char *s = sdsnewlen(buf, n);
        if (expect_sds(s, expected_from(buf, n))) {
            sdsfree(s);
            free(buf);
            return 1;
        }
        if (zmalloc_used_memory() < used_before + n + 1) {
            sdsfree(s);
            free(buf);
            return fail("allocation smaller than content");
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            free(buf);
            return 1;
        }
    }
    free(buf);
    return 0;
}

static int test_create_large(void) {
    const size_t sizes[] = {(size_t)ONE_MB - 1, (size_t)ONE_MB, (size_t)ONE_MB + 1, (size_t)TWO_MB};
    const size_t count = sizeof(sizes) / sizeof(sizes[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char *buf = malloc((size_t)TWO_MB);
    size_t i;
    if (buf == NULL) {
        return fail("harness malloc failed");
    }
    s_tag = "create_large";
    fill_pattern((struct Pattern){.buf = buf, .len = (size_t)TWO_MB, .seed = 2u});
    for (i = 0; i < count; i++) {
        const size_t n = sizes[i];
        const size_t used_before = zmalloc_used_memory();
        char *s = sdsnewlen(buf, n);
        if (expect_sds(s, expected_from(buf, n))) {
            sdsfree(s);
            free(buf);
            return 1;
        }
        if (zmalloc_used_memory() < used_before + n + 1) {
            sdsfree(s);
            free(buf);
            return fail("allocation smaller than content");
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            free(buf);
            return 1;
        }
    }
    free(buf);
    return 0;
}

static int test_binary_safety(void) {
    const unsigned char raw[] = {'a', 0x00, 'b', 0x00, 0xff};
    const unsigned char tail[] = {0x00, 0xfe, 0x00};
    unsigned char expect_buf[32];
    const size_t baseline = zmalloc_used_memory();
    char *s;
    s_tag = "binary_safety";
    memset(expect_buf, 0, sizeof(expect_buf));
    memcpy(expect_buf, raw, sizeof(raw));
    s = sdsnewlen(raw, sizeof(raw));
    if (expect_sds(s, expected_from(expect_buf, sizeof(raw)))) {
        sdsfree(s);
        return 1;
    }
    s = sdscatlen(s, tail, sizeof(tail));
    memcpy(expect_buf + sizeof(raw), tail, sizeof(tail));
    if (expect_sds(s, expected_from(expect_buf, sizeof(raw) + sizeof(tail)))) {
        sdsfree(s);
        return 1;
    }
    s = sdscat(s, "X");
    expect_buf[sizeof(raw) + sizeof(tail)] = 'X';
    if (expect_sds(s, expected_from(expect_buf, sizeof(raw) + sizeof(tail) + 1))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_new_family(void) {
    const size_t baseline = zmalloc_used_memory();
    char *s;
    s_tag = "new_family";
    s = sdsnew(NULL);
    if (expect_sds(s, expected_text(""))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    s = sdsnew("");
    if (expect_sds(s, expected_text(""))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    s = sdsnew("hello");
    if (expect_sds(s, expected_text("hello"))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    s = sdsnew("h\xc3\xa9llo");
    if (expect_sds(s, expected_text("h\xc3\xa9llo"))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    s = sdsempty();
    if (expect_sds(s, expected_text(""))) {
        sdsfree(s);
        return 1;
    }
    s = sdscat(s, "ab");
    if (expect_sds(s, expected_text("ab"))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    s = sdsnew("ab\0cd");
    if (expect_sds(s, expected_text("ab"))) {
        sdsfree(s);
        return 1;
    }
    s = sdscat(s, "Z");
    if (expect_sds(s, expected_text("abZ"))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_dup_independent(void) {
    const unsigned char data[] = {'x', 0x00, 'y', 0x00, 0xff, 'z'};
    unsigned char base_model[32];
    unsigned char copy_model[32];
    const size_t base_len = sizeof(data);
    const size_t copy_len = sizeof(data) + 1;
    const size_t baseline = zmalloc_used_memory();
    char *base;
    char *copy;
    char *empty;
    char *empty_copy;
    s_tag = "dup_independent";
    memcpy(base_model, data, base_len);
    memcpy(copy_model, data, base_len);
    copy_model[base_len] = 'C';
    base = sdsnewlen(data, base_len);
    copy = sdsdup(base);
    if (expect_sds(base, expected_from(base_model, base_len)) ||
        expect_sds(copy, expected_from(copy_model, base_len))) {
        sdsfree(base);
        sdsfree(copy);
        return 1;
    }
    copy = sdscat(copy, "C");
    if (expect_sds(base, expected_from(base_model, base_len)) ||
        expect_sds(copy, expected_from(copy_model, copy_len))) {
        sdsfree(base);
        sdsfree(copy);
        return 1;
    }
    base_model[base_len] = 'B';
    base = sdscat(base, "B");
    if (expect_sds(base, expected_from(base_model, base_len + 1)) ||
        expect_sds(copy, expected_from(copy_model, copy_len))) {
        sdsfree(base);
        sdsfree(copy);
        return 1;
    }
    sdsfree(base);
    sdsfree(copy);
    empty = sdsempty();
    empty_copy = sdsdup(empty);
    if (expect_sds(empty_copy, expected_text(""))) {
        sdsfree(empty);
        sdsfree(empty_copy);
        return 1;
    }
    sdsfree(empty);
    sdsfree(empty_copy);
    return check_memory(baseline);
}

static int test_uninitialized(void) {
    const size_t sizes[] = {0, 1, 31, 32, 256, 70000};
    const size_t count = sizeof(sizes) / sizeof(sizes[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char *pattern = malloc(70000);
    unsigned char *model = malloc(70008);
    size_t i;
    if (pattern == NULL || model == NULL) {
        free(pattern);
        free(model);
        return fail("harness malloc failed");
    }
    s_tag = "uninitialized";
    fill_pattern((struct Pattern){.buf = pattern, .len = 70000, .seed = 3u});
    for (i = 0; i < count; i++) {
        const size_t n = sizes[i];
        char *s = sdsnew_uninitialized(n);
        if (s == NULL || s[n] != '\0') {
            sdsfree(s);
            free(pattern);
            free(model);
            return fail("uninitialized string contract violated");
        }
        if (n > 0) {
            memcpy(s, pattern, n);
        }
        memcpy(model, pattern, n);
        strcpy((char *)(model + n), "tail");
        s = sdscat(s, "tail");
        if (expect_sds(s, expected_from(model, n + 4))) {
            sdsfree(s);
            free(pattern);
            free(model);
            return 1;
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            free(pattern);
            free(model);
            return 1;
        }
    }
    free(pattern);
    free(model);
    return 0;
}

static int test_sdsclear(void) {
    const unsigned char data[] = {0x10, 0x00, 0x20, 0x00, 0x30};
    const size_t baseline = zmalloc_used_memory();
    char *s;
    size_t used_before;
    s_tag = "sdsclear";
    s = sdsnewlen(data, sizeof(data));
    if (s == NULL) {
        return fail("sdsnewlen failed");
    }
    used_before = zmalloc_used_memory();
    sdsclear(s);
    if (s[0] != '\0') {
        sdsfree(s);
        return fail("not empty after clear");
    }
    if (zmalloc_used_memory() != used_before) {
        sdsfree(s);
        return fail("clear changed allocation");
    }
    s = sdscat(s, "after");
    if (expect_sds(s, expected_text("after"))) {
        sdsfree(s);
        return 1;
    }
    sdsclear(s);
    if (s[0] != '\0') {
        sdsfree(s);
        return fail("not empty after second clear");
    }
    sdsfree(s);
    s = sdsempty();
    if (s == NULL) {
        return fail("sdsempty failed");
    }
    sdsclear(s);
    if (s[0] != '\0') {
        sdsfree(s);
        return fail("empty clear not terminated");
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_make_room_noop(void) {
    const size_t baseline = zmalloc_used_memory();
    char *s;
    char *same;
    size_t used_before;
    s_tag = "make_room_noop";
    s = sdsnewlen("abc", 3);
    if (s == NULL) {
        return fail("sdsnewlen failed");
    }
    used_before = zmalloc_used_memory();
    same = sdsMakeRoomFor(s, 0);
    if (same != s || zmalloc_used_memory() != used_before) {
        sdsfree(same);
        return fail("addlen=0 changed allocation");
    }
    if (expect_sds(same, expected_text("abc"))) {
        sdsfree(same);
        return 1;
    }
    s = sdsMakeRoomFor(same, 10);
    if (s == NULL) {
        return fail("make_room failed");
    }
    used_before = zmalloc_used_memory();
    same = sdsMakeRoomFor(s, 5);
    if (same != s || zmalloc_used_memory() != used_before) {
        sdsfree(same);
        return fail("sufficient room reallocated");
    }
    if (expect_sds(same, expected_text("abc"))) {
        sdsfree(same);
        return 1;
    }
    sdsfree(same);
    return check_memory(baseline);
}

struct ProbeSpec {
    const unsigned char *data;
    size_t len;
    size_t add;
};

struct GrowthCase {
    size_t len;
    size_t add;
    size_t alloc;
};

static int probe_grew(const struct ProbeSpec *spec, const size_t probe) {
    char *s = sdsnewlen(spec->data, spec->len);
    char *made;
    size_t used_before;
    char *next;
    int grew = 0;
    if (s == NULL) {
        return -1;
    }
    made = sdsMakeRoomFor(s, spec->add);
    if (made == NULL) {
        sdsfree(s);
        return -1;
    }
    used_before = zmalloc_used_memory();
    next = sdsMakeRoomFor(made, probe);
    if (next == NULL) {
        sdsfree(made);
        return -1;
    }
    if (next != made || zmalloc_used_memory() != used_before) {
        grew = 1;
    }
    sdsfree(next);
    return grew;
}

static int measure_avail(const struct ProbeSpec *spec, size_t *result) {
    size_t lo = 0;
    size_t hi = 1;
    int r = probe_grew(spec, hi);
    while (r == 0) {
        lo = hi;
        if (hi > ((size_t)1u << 40u)) {
            return -1;
        }
        hi *= 2;
        r = probe_grew(spec, hi);
    }
    if (r < 0) {
        return -1;
    }
    while (hi - lo > 1) {
        const size_t mid = lo + (hi - lo) / 2;
        r = probe_grew(spec, mid);
        if (r < 0) {
            return -1;
        }
        if (r == 0) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    *result = lo;
    return 0;
}

static int test_growth_policy(void) {
    const struct GrowthCase cases[] = {
        {0, 16, 32},
        {3, 10, 26},
        {31, 1, 64},
        {255, 1, 512},
        {1000, 3000, 8000},
        {0, (size_t)ONE_MB - 1, ((size_t)ONE_MB - 1) * 2},
        {0, (size_t)ONE_MB, (size_t)TWO_MB},
        {0, (size_t)ONE_MB + 1, (size_t)ONE_MB + 1 + (size_t)ONE_MB},
        {100, (size_t)TWO_MB, (size_t)TWO_MB + 100 + (size_t)ONE_MB},
    };
    const size_t count = sizeof(cases) / sizeof(cases[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char *buf = malloc(1000);
    size_t i;
    if (buf == NULL) {
        return fail("harness malloc failed");
    }
    fill_pattern((struct Pattern){.buf = buf, .len = 1000, .seed = 4u});
    s_tag = "growth_policy";
    for (i = 0; i < count; i++) {
        struct ProbeSpec spec;
        size_t avail = 0;
        spec.data = buf;
        spec.len = cases[i].len;
        spec.add = cases[i].add;
        if (measure_avail(&spec, &avail)) {
            free(buf);
            return fail("measure_avail failed");
        }
        if (avail != cases[i].alloc - cases[i].len) {
            fprintf(stderr, "FAIL: %s: len=%zu add=%zu avail=%zu expected=%zu\n", s_tag,
                    cases[i].len, cases[i].add, avail, cases[i].alloc - cases[i].len);
            free(buf);
            return 1;
        }
        if (check_memory(baseline)) {
            free(buf);
            return 1;
        }
    }
    free(buf);
    return 0;
}

static int test_make_room_thresholds(void) {
    const size_t boundaries[] = {31, 32, 255, 256, 65535, 65536};
    const size_t count = sizeof(boundaries) / sizeof(boundaries[0]);
    const size_t baseline = zmalloc_used_memory();
    const size_t max_len = 65536 + 37;
    unsigned char *buf = malloc(65536);
    unsigned char *model = malloc(max_len);
    unsigned char extra[37];
    size_t i;
    if (buf == NULL || model == NULL) {
        free(buf);
        free(model);
        return fail("harness malloc failed");
    }
    s_tag = "make_room_thresholds";
    fill_pattern((struct Pattern){.buf = buf, .len = 65536, .seed = 5u});
    fill_pattern((struct Pattern){.buf = extra, .len = sizeof(extra), .seed = 7u});
    for (i = 0; i < count; i++) {
        const size_t b = boundaries[i];
        char *s = sdsnewlen(buf, b);
        if (expect_sds(s, expected_from(buf, b))) {
            sdsfree(s);
            free(buf);
            free(model);
            return 1;
        }
        s = sdsMakeRoomFor(s, sizeof(extra));
        if (s == NULL) {
            free(buf);
            free(model);
            return fail("make_room failed");
        }
        if (expect_sds(s, expected_from(buf, b))) {
            sdsfree(s);
            free(buf);
            free(model);
            return 1;
        }
        memcpy(s + b, extra, sizeof(extra));
        memcpy(model, buf, b);
        memcpy(model + b, extra, sizeof(extra));
        sdsIncrLen(s, (ptrdiff_t)sizeof(extra));
        if (expect_sds(s, expected_from(model, b + sizeof(extra)))) {
            sdsfree(s);
            free(buf);
            free(model);
            return 1;
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            free(buf);
            free(model);
            return 1;
        }
    }
    free(buf);
    free(model);
    return 0;
}

static int test_incr_len(void) {
    const unsigned char data[] = {'a', 0x00, 'b', 'c', 'd'};
    const unsigned char ext[] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88};
    unsigned char model[64];
    const size_t baseline = zmalloc_used_memory();
    char *s;
    s_tag = "incr_len";
    memcpy(model, data, sizeof(data));
    s = sdsnewlen(data, sizeof(data));
    s = sdsMakeRoomFor(s, 16);
    if (s == NULL) {
        return fail("make_room failed");
    }
    memcpy(s + sizeof(data), ext, 8);
    memcpy(model + sizeof(data), ext, 8);
    sdsIncrLen(s, 8);
    if (expect_sds(s, expected_from(model, 13))) {
        sdsfree(s);
        return 1;
    }
    memcpy(s + 13, ext + 5, 3);
    memcpy(model + 13, ext + 5, 3);
    sdsIncrLen(s, 3);
    if (expect_sds(s, expected_from(model, 16))) {
        sdsfree(s);
        return 1;
    }
    sdsIncrLen(s, 0);
    if (expect_sds(s, expected_from(model, 16))) {
        sdsfree(s);
        return 1;
    }
    sdsIncrLen(s, -5);
    if (expect_sds(s, expected_from(model, 11))) {
        sdsfree(s);
        return 1;
    }
    sdsIncrLen(s, -11);
    if (s[0] != '\0') {
        sdsfree(s);
        return fail("shrink to zero not terminated");
    }
    sdsIncrLen(s, 4);
    if (s[4] != '\0') {
        sdsfree(s);
        return fail("regrow inside capacity not terminated");
    }
    sdsIncrLen(s, -4);
    s = sdscat(s, "new");
    if (expect_sds(s, expected_text("new"))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_incr_len_large(void) {
    const size_t base_len = 5000;
    const size_t extra_len = 500;
    unsigned char *base = malloc(base_len);
    unsigned char *extra = malloc(extra_len);
    unsigned char *model = malloc(base_len + extra_len);
    const size_t baseline = zmalloc_used_memory();
    char *s;
    if (base == NULL || extra == NULL || model == NULL) {
        free(base);
        free(extra);
        free(model);
        return fail("harness malloc failed");
    }
    s_tag = "incr_len_large";
    fill_pattern((struct Pattern){.buf = base, .len = base_len, .seed = 8u});
    fill_pattern((struct Pattern){.buf = extra, .len = extra_len, .seed = 9u});
    memcpy(model, base, base_len);
    memcpy(model + base_len, extra, extra_len);
    s = sdsnewlen(base, base_len);
    s = sdsMakeRoomFor(s, extra_len);
    if (s == NULL) {
        free(base);
        free(extra);
        free(model);
        return fail("make_room failed");
    }
    memcpy(s + base_len, extra, extra_len);
    sdsIncrLen(s, (ptrdiff_t)extra_len);
    if (expect_sds(s, expected_from(model, base_len + extra_len))) {
        sdsfree(s);
        free(base);
        free(extra);
        free(model);
        return 1;
    }
    sdsIncrLen(s, -2000);
    if (expect_sds(s, expected_from(model, base_len + extra_len - 2000))) {
        sdsfree(s);
        free(base);
        free(extra);
        free(model);
        return 1;
    }
    sdsIncrLen(s, -3500);
    if (s[0] != '\0') {
        sdsfree(s);
        free(base);
        free(extra);
        free(model);
        return fail("large shrink to zero not terminated");
    }
    s = sdscat(s, "tail");
    if (expect_sds(s, expected_text("tail"))) {
        sdsfree(s);
        free(base);
        free(extra);
        free(model);
        return 1;
    }
    sdsfree(s);
    free(base);
    free(extra);
    free(model);
    return check_memory(baseline);
}

static int test_cat_ops(void) {
    const size_t boundaries[] = {31, 32, 255, 256, 65535, 65536};
    const size_t count = sizeof(boundaries) / sizeof(boundaries[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char *model = malloc(65538);
    unsigned char *payload = malloc(4096);
    char *s;
    size_t used_before;
    size_t i;
    if (model == NULL || payload == NULL) {
        free(model);
        free(payload);
        return fail("harness malloc failed");
    }
    s_tag = "cat_ops";
    s = sdsempty();
    if (s == NULL) {
        free(model);
        free(payload);
        return fail("sdsempty failed");
    }
    s = sdscat(s, "hello");
    if (expect_sds(s, expected_text("hello"))) {
        sdsfree(s);
        free(model);
        free(payload);
        return 1;
    }
    used_before = zmalloc_used_memory();
    s = sdscatlen(s, "ignored", 0);
    if (s == NULL || expect_sds(s, expected_text("hello")) ||
        zmalloc_used_memory() != used_before) {
        sdsfree(s);
        free(model);
        free(payload);
        return fail("catlen len=0 changed state");
    }
    s = sdscat(s, "");
    if (s == NULL || expect_sds(s, expected_text("hello")) ||
        zmalloc_used_memory() != used_before) {
        sdsfree(s);
        free(model);
        free(payload);
        return fail("cat empty changed state");
    }
    sdsfree(s);
    fill_pattern((struct Pattern){.buf = payload, .len = 4096, .seed = 10u});
    for (i = 0; i < count; i++) {
        const size_t b = boundaries[i];
        const size_t init_len = b - 1;
        fill_pattern(
            (struct Pattern){.buf = model, .len = init_len, .seed = (unsigned int)(i + 11u)});
        s = sdsnewlen(model, init_len);
        s = sdscat(s, "a");
        model[init_len] = 'a';
        if (s == NULL || expect_sds(s, expected_from(model, init_len + 1))) {
            sdsfree(s);
            free(model);
            free(payload);
            return fail("cat across threshold failed");
        }
        s = sdscat(s, "b");
        model[init_len + 1] = 'b';
        if (s == NULL || expect_sds(s, expected_from(model, init_len + 2))) {
            sdsfree(s);
            free(model);
            free(payload);
            return fail("cat across threshold failed");
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            free(model);
            free(payload);
            return 1;
        }
    }
    s = sdsnewlen("prefix", 6);
    s = sdscatlen(s, payload, 4096);
    strcpy((char *)model, "prefix");
    memcpy(model + 6, payload, 4096);
    if (s == NULL || expect_sds(s, expected_from(model, 4102))) {
        sdsfree(s);
        free(model);
        free(payload);
        return fail("binary cat failed");
    }
    sdsfree(s);
    free(model);
    free(payload);
    return check_memory(baseline);
}

static int test_cpy_ops(void) {
    const unsigned char binary[] = {0x00, 0x01, 0x00, 0xff, 0x42};
    const size_t baseline = zmalloc_used_memory();
    char *s;
    size_t used_before;
    s_tag = "cpy_ops";
    s = sdsnew("hello world");
    if (s == NULL) {
        return fail("sdsnew failed");
    }
    used_before = zmalloc_used_memory();
    s = sdscpy(s, "short");
    if (s == NULL || expect_sds(s, expected_text("short")) ||
        zmalloc_used_memory() != used_before) {
        sdsfree(s);
        return fail("shorter sdscpy changed allocation");
    }
    s = sdscpy(s, "much longer replacement string than before");
    if (s == NULL || expect_sds(s, expected_text("much longer replacement string than before"))) {
        sdsfree(s);
        return 1;
    }
    s = sdscpylen(s, (const char *)binary, sizeof(binary));
    if (s == NULL || expect_sds(s, expected_from(binary, sizeof(binary)))) {
        sdsfree(s);
        return 1;
    }
    s = sdscpylen(s, (const char *)binary, 0);
    if (s == NULL || expect_sds(s, expected_text(""))) {
        sdsfree(s);
        return 1;
    }
    s = sdscpy(s, "");
    if (s == NULL || expect_sds(s, expected_text(""))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    s = sdsnew("abcdef");
    s = sdscpy(s, "ABCDEF");
    if (s == NULL || expect_sds(s, expected_text("ABCDEF"))) {
        sdsfree(s);
        return 1;
    }
    sdsfree(s);
    return check_memory(baseline);
}

struct TypeCase {
    size_t len;
    unsigned char type;
};

static int test_header_layout(void) {
    const struct TypeCase cases[] = {
        {0, SDS_TYPE_8},    {1, SDS_TYPE_5},      {15, SDS_TYPE_5},
        {31, SDS_TYPE_5},   {32, SDS_TYPE_8},     {255, SDS_TYPE_8},
        {256, SDS_TYPE_16}, {65535, SDS_TYPE_16}, {65536, SDS_TYPE_32},
    };
    const size_t count = sizeof(cases) / sizeof(cases[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char *buf = malloc(65536);
    size_t i;
    if (buf == NULL) {
        return fail("harness malloc failed");
    }
    s_tag = "header_layout";
    fill_pattern((struct Pattern){.buf = buf, .len = 65536, .seed = 12u});
    if (sds_type_width(SDS_TYPE_5) != 0 || sds_type_width(SDS_TYPE_8) != 1 ||
        sds_type_width(SDS_TYPE_16) != 2 || sds_type_width(SDS_TYPE_32) != 4 ||
        sds_type_width(SDS_TYPE_64) != 8) {
        free(buf);
        return fail("type width mismatch");
    }
    if (sds_type_of((unsigned char)((unsigned)SDS_TYPE_16 | 0xa0u)) != SDS_TYPE_16) {
        free(buf);
        return fail("type mask mismatch");
    }
    for (i = 0; i < count; i++) {
        const size_t n = cases[i].len;
        const unsigned char expected = cases[i].type;
        char *s = sdsnewlen(buf, n);
        unsigned char actual;
        if (s == NULL) {
            free(buf);
            return fail("sdsnewlen failed");
        }
        actual = sds_type_of((unsigned char)s[-1]);
        if (actual != expected || expect_header(s) || sdslen(s) != n || sdsalloc(s) != n ||
            sdsavail(s) != 0 || sds_header_size(s) != 2 * sds_type_width(expected) + 1) {
            fprintf(stderr, "FAIL: %s: len=%zu type=%u expected=%u\n", s_tag, n, (unsigned)actual,
                    (unsigned)expected);
            sdsfree(s);
            free(buf);
            return 1;
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            free(buf);
            return 1;
        }
    }
    free(buf);
    return 0;
}

static int test_header_after_ops(void) {
    const size_t baseline = zmalloc_used_memory();
    char *s;
    s_tag = "header_after_ops";
    s = sdsnewlen("abc", 3);
    if (s == NULL || expect_header(s)) {
        sdsfree(s);
        return 1;
    }
    s = sdsMakeRoomFor(s, 100);
    if (s == NULL || expect_header(s) || sdsavail(s) < 100) {
        sdsfree(s);
        return fail("make_room did not reserve room");
    }
    if (memcmp(s, "abc", 3) != 0 || s[3] != '\0') {
        sdsfree(s);
        return fail("make_room lost content");
    }
    sdsIncrLen(s, 5);
    if (expect_header(s) || sdslen(s) != 8) {
        sdsfree(s);
        return fail("incr_len header mismatch");
    }
    s = sdscat(s, "tail");
    if (s == NULL || expect_header(s)) {
        sdsfree(s);
        return 1;
    }
    s = sdscpy(s, "x");
    if (s == NULL || expect_header(s) || sdslen(s) != 1) {
        sdsfree(s);
        return fail("cpy header mismatch");
    }
    sdsclear(s);
    if (expect_header(s) || sdslen(s) != 0 || s[0] != '\0') {
        sdsfree(s);
        return fail("clear header mismatch");
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_type5_growth(void) {
    const size_t baseline = zmalloc_used_memory();
    char *s;
    s_tag = "type5_growth";
    s = sdsnewlen("hello", 5);
    if (s == NULL) {
        return fail("sdsnewlen failed");
    }
    if (sds_type_of((unsigned char)s[-1]) != SDS_TYPE_5 || sdslen(s) != 5 || sdsavail(s) != 0) {
        sdsfree(s);
        return fail("short string is not type5");
    }
    s = sdsMakeRoomFor(s, 10);
    if (s == NULL || expect_header(s) || sdsavail(s) < 10) {
        sdsfree(s);
        return fail("type5 growth did not reserve room");
    }
    if (memcmp(s, "hello", 5) != 0 || s[5] != '\0') {
        sdsfree(s);
        return fail("type5 growth lost content");
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_newlen_null_zero_fill(void) {
    const size_t sizes[] = {0, 1, 37, 300, 70000};
    const size_t count = sizeof(sizes) / sizeof(sizes[0]);
    const size_t baseline = zmalloc_used_memory();
    unsigned char zeros[100];
    size_t i;
    size_t j;
    memset(zeros, 0, sizeof(zeros));
    s_tag = "newlen_null_zero_fill";
    for (i = 0; i < count; i++) {
        const size_t n = sizes[i];
        char *s = sdsnewlen(NULL, n);
        if (s == NULL) {
            return fail("sdsnewlen failed");
        }
        if (sdslen(s) != n || expect_header(s)) {
            sdsfree(s);
            return 1;
        }
        for (j = 0; j < n; j++) {
            if (s[j] != '\0') {
                sdsfree(s);
                return fail("payload not zero filled");
            }
        }
        s = sdscatlen(s, zeros, sizeof(zeros));
        if (s == NULL || sdslen(s) != n + sizeof(zeros) || expect_header(s)) {
            sdsfree(s);
            return fail("zero cat mismatch");
        }
        for (j = 0; j < n + sizeof(zeros); j++) {
            if (s[j] != '\0') {
                sdsfree(s);
                return fail("zero cat content mismatch");
            }
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            return 1;
        }
    }
    return 0;
}

static int test_uninitialized_header(void) {
    const size_t sizes[] = {0, 1, 31, 32, 255, 256, 65535, 65536};
    const size_t count = sizeof(sizes) / sizeof(sizes[0]);
    const size_t baseline = zmalloc_used_memory();
    size_t i;
    s_tag = "uninitialized_header";
    for (i = 0; i < count; i++) {
        const size_t n = sizes[i];
        char *s = sdsnew_uninitialized(n);
        if (s == NULL) {
            return fail("sdsnew_uninitialized failed");
        }
        if (sdslen(s) != n || sdsalloc(s) < n || s[n] != '\0' || expect_header(s)) {
            sdsfree(s);
            return fail("uninitialized header contract violated");
        }
        sdsfree(s);
        if (check_memory(baseline)) {
            return 1;
        }
    }
    return 0;
}

static int test_clear_preserves_alloc(void) {
    unsigned char data[300];
    const size_t baseline = zmalloc_used_memory();
    char *s;
    size_t alloc_before;
    s_tag = "clear_preserves_alloc";
    fill_pattern((struct Pattern){.buf = data, .len = sizeof(data), .seed = 13u});
    s = sdsnewlen(data, sizeof(data));
    if (s == NULL) {
        return fail("sdsnewlen failed");
    }
    alloc_before = sdsalloc(s);
    sdsclear(s);
    if (sdslen(s) != 0 || sdsalloc(s) != alloc_before || s[0] != '\0' || expect_header(s)) {
        sdsfree(s);
        return fail("clear changed capacity");
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_free_null(void) {
    s_tag = "free_null";
    sdsfree(NULL);
    return 0;
}

static int test_make_room_exact_boundary(void) {
    const size_t baseline = zmalloc_used_memory();
    char *s;
    char *same;
    char *grown;
    size_t avail;
    s_tag = "make_room_exact_boundary";
    s = sdsnewlen("abc", 3);
    if (s == NULL) {
        return fail("sdsnewlen failed");
    }
    s = sdsMakeRoomFor(s, 10);
    if (s == NULL) {
        return fail("make_room failed");
    }
    avail = sdsavail(s);
    same = sdsMakeRoomFor(s, avail);
    if (same != s) {
        sdsfree(same);
        return fail("exact avail reallocated");
    }
    grown = sdsMakeRoomFor(s, avail + 1);
    if (grown == s) {
        sdsfree(grown);
        return fail("avail+1 did not grow");
    }
    if (expect_header(grown) || memcmp(grown, "abc", 3) != 0 || grown[3] != '\0') {
        sdsfree(grown);
        return 1;
    }
    sdsfree(grown);
    return check_memory(baseline);
}

static int test_incr_len_full_capacity(void) {
    const size_t baseline = zmalloc_used_memory();
    char *s;
    size_t avail;
    size_t i;
    s_tag = "incr_len_full_capacity";
    s = sdsnewlen("abc", 3);
    if (s == NULL) {
        return fail("sdsnewlen failed");
    }
    s = sdsMakeRoomFor(s, 5);
    if (s == NULL) {
        return fail("make_room failed");
    }
    avail = sdsavail(s);
    if (avail == 0) {
        sdsfree(s);
        return fail("no room reserved");
    }
    for (i = 0; i < avail; i++) {
        s[3 + i] = (char)(unsigned char)(i & 0xffu);
    }
    sdsIncrLen(s, (ptrdiff_t)avail);
    if (expect_header(s) || sdsavail(s) != 0 || sdslen(s) != sdsalloc(s)) {
        sdsfree(s);
        return fail("full capacity header mismatch");
    }
    if (s[sdslen(s)] != '\0') {
        sdsfree(s);
        return fail("full capacity not terminated");
    }
    sdsIncrLen(s, -(ptrdiff_t)sdslen(s));
    if (expect_header(s) || sdslen(s) != 0 || s[0] != '\0') {
        sdsfree(s);
        return fail("right trim to zero mismatch");
    }
    sdsfree(s);
    return check_memory(baseline);
}

static int test_fuzz(const unsigned int seed) {
    const size_t baseline = zmalloc_used_memory();
    unsigned char *model = malloc(FUZZ_MAX_MODEL);
    unsigned char chunk[512];
    unsigned int state = seed;
    size_t model_len = 0;
    char *cur;
    int round;
    if (model == NULL) {
        return fail("harness malloc failed");
    }
    s_tag = "fuzz";
    cur = sdsempty();
    if (cur == NULL) {
        free(model);
        return fail("sdsempty failed");
    }
    for (round = 0; round < FUZZ_ROUNDS; round++) {
        const unsigned int op = rng_next(&state) % 7u;
        if (model_len + 512 > FUZZ_MAX_MODEL && op != 3u) {
            sdsclear(cur);
            model_len = 0;
        }
        switch (op) {
        case 0: {
            const size_t n = (size_t)(rng_next(&state) % 201u);
            fill_pattern((struct Pattern){.buf = chunk, .len = n, .seed = rng_next(&state)});
            cur = sdscatlen(cur, chunk, n);
            if (cur == NULL) {
                free(model);
                return fail("sdscatlen returned NULL");
            }
            memcpy(model + model_len, chunk, n);
            model_len += n;
            break;
        }
        case 1: {
            const size_t n = (size_t)(rng_next(&state) % 201u);
            fill_pattern((struct Pattern){.buf = chunk, .len = n, .seed = rng_next(&state)});
            cur = sdscpylen(cur, (const char *)chunk, n);
            if (cur == NULL) {
                free(model);
                return fail("sdscpylen returned NULL");
            }
            memcpy(model, chunk, n);
            model_len = n;
            break;
        }
        case 2:
            sdsclear(cur);
            model_len = 0;
            break;
        case 3: {
            const size_t add = (size_t)(rng_next(&state) % 301u);
            if (model_len + add <= FUZZ_MAX_MODEL) {
                cur = sdsMakeRoomFor(cur, add);
                if (cur == NULL) {
                    free(model);
                    return fail("make_room returned NULL");
                }
                fill_pattern((struct Pattern){.buf = chunk, .len = add, .seed = rng_next(&state)});
                memcpy(cur + model_len, chunk, add);
                memcpy(model + model_len, chunk, add);
                model_len += add;
                sdsIncrLen(cur, (ptrdiff_t)add);
            }
            break;
        }
        case 4: {
            if (model_len > 0) {
                size_t k = (size_t)(rng_next(&state) % 101u) + 1u;
                if (k > model_len) {
                    k = model_len;
                }
                sdsIncrLen(cur, -(ptrdiff_t)k);
                model_len -= k;
            }
            break;
        }
        case 5: {
            char *copy = sdsdup(cur);
            if (expect_sds(copy, expected_from(model, model_len))) {
                sdsfree(copy);
                sdsfree(cur);
                free(model);
                return 1;
            }
            sdsfree(copy);
            break;
        }
        default:
            cur = sdsMakeRoomFor(cur, 0);
            if (cur == NULL) {
                free(model);
                return fail("make_room(0) returned NULL");
            }
            break;
        }
        if (expect_sds(cur, expected_from(model, model_len))) {
            sdsfree(cur);
            free(model);
            return 1;
        }
    }
    sdsfree(cur);
    free(model);
    return check_memory(baseline);
}

int main(int argc, char **argv) {
    unsigned int seed = 20261223u;
    if (argc > 1) {
        char *end = NULL;
        const unsigned long parsed = strtoul(argv[1], &end, 10);
        if (end == argv[1]) {
            fprintf(stderr, "FAIL: invalid seed\n");
            return 1;
        }
        seed = (unsigned int)parsed;
    }
    if (test_create_thresholds()) {
        return 1;
    }
    if (test_create_large()) {
        return 1;
    }
    if (test_binary_safety()) {
        return 1;
    }
    if (test_new_family()) {
        return 1;
    }
    if (test_dup_independent()) {
        return 1;
    }
    if (test_uninitialized()) {
        return 1;
    }
    if (test_sdsclear()) {
        return 1;
    }
    if (test_make_room_noop()) {
        return 1;
    }
    if (test_make_room_thresholds()) {
        return 1;
    }
    if (test_growth_policy()) {
        return 1;
    }
    if (test_incr_len()) {
        return 1;
    }
    if (test_incr_len_large()) {
        return 1;
    }
    if (test_cat_ops()) {
        return 1;
    }
    if (test_cpy_ops()) {
        return 1;
    }
    if (test_header_layout()) {
        return 1;
    }
    if (test_header_after_ops()) {
        return 1;
    }
    if (test_type5_growth()) {
        return 1;
    }
    if (test_newlen_null_zero_fill()) {
        return 1;
    }
    if (test_uninitialized_header()) {
        return 1;
    }
    if (test_clear_preserves_alloc()) {
        return 1;
    }
    if (test_free_null()) {
        return 1;
    }
    if (test_make_room_exact_boundary()) {
        return 1;
    }
    if (test_incr_len_full_capacity()) {
        return 1;
    }
    if (test_fuzz(seed)) {
        return 1;
    }
    printf("PASS sds api (seed=%u)\n", seed);
    return 0;
}
