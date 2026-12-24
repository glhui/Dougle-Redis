#include "memory/zmalloc.h"
#include "util/crc16.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum SmokeConfig {
    LARGE_BYTES = 1024 * 1024,
    INTERLEAVE_A_BYTES = 1000,
    INTERLEAVE_B_BYTES = 617,
    REFRESH_BYTES = 333
};

static const char *s_tag = "";

struct Pattern {
    unsigned char *buf;
    size_t len;
    unsigned int seed;
};

static int fail(const char *detail) {
    fprintf(stderr, "FAIL: %s: %s\n", s_tag, detail);
    return 1;
}

static unsigned int rng_next(unsigned int *state) {
    *state = *state * 1103515245u + 12345u;
    return (*state >> 16u) & 0x7fffffffu;
}

static void fill_pattern(const struct Pattern pat) {
    unsigned int state = pat.seed;
    size_t i;
    for (i = 0; i < pat.len; i++) {
        pat.buf[i] = (unsigned char)(rng_next(&state) & 0xffu);
    }
}

static int check_crc(const unsigned char *data, const size_t len, const unsigned expected) {
    const uint16_t got = crc16((const char *)data, (int)len);
    if (got != (uint16_t)expected) {
        fprintf(stderr, "FAIL: %s: len=%zu got=0x%04x expected=0x%04x\n", s_tag, len, (unsigned)got,
                (unsigned)expected);
        return 1;
    }
    return 0;
}

static int test_contract_vectors(void) {
    const unsigned char check[] = {'1', '2', '3', '4', '5', '6', '7', '8', '9'};
    const unsigned char upper_a[] = {'A'};
    const unsigned char high_ff[] = {0xff};
    const unsigned char tagged[] = {0x61, 0x00, 0x62};
    const unsigned char lower_a[] = {0x61};
    s_tag = "contract_vectors";
    if (check_crc(check, sizeof(check), 0x31C3)) {
        return 1;
    }
    if (check_crc(upper_a, sizeof(upper_a), 0x58E5)) {
        return 1;
    }
    if (check_crc(high_ff, sizeof(high_ff), 0x1EF0)) {
        return 1;
    }
    if (check_crc(tagged, sizeof(tagged), 0xE0BF)) {
        return 1;
    }
    if (check_crc(lower_a, sizeof(lower_a), 0x7C87)) {
        return 1;
    }
    if (crc16((const char *)tagged, 3) == crc16((const char *)lower_a, 1)) {
        return fail("embedded NUL input collapsed to prefix");
    }
    return 0;
}

static int test_unsigned_high_bytes(void) {
    const unsigned char values[] = {0x00, 0x01, 0x41, 0x7f, 0x80, 0xfe, 0xff};
    const unsigned expected[] = {0x0000, 0x1021, 0x58E5, 0x8F78, 0x9188, 0x0ED1, 0x1EF0};
    const unsigned char high[] = {0x80, 0x81, 0xfe, 0xff, 0xc3, 0xa5};
    const size_t count = sizeof(values) / sizeof(values[0]);
    size_t i;
    s_tag = "unsigned_high_bytes";
    for (i = 0; i < count; i++) {
        if (check_crc(&values[i], 1, expected[i])) {
            return 1;
        }
    }
    if (check_crc(high, sizeof(high), 0x089D)) {
        return 1;
    }
    return 0;
}

static int test_binary_safety(void) {
    const unsigned char binary[] = {0x61, 0x00, 0x62, 0x00, 0xff, 0x00, 0x41, 0x80, 0x7f, 0x00};
    const unsigned char ab[] = {0x61, 0x62};
    const unsigned char ab_nul[] = {0x61, 0x62, 0x00};
    const unsigned char lead_nul[] = {0x00, 0x78, 0x00, 0x79};
    s_tag = "binary_safety";
    if (check_crc(binary, sizeof(binary), 0x49E6)) {
        return 1;
    }
    if (check_crc(ab, sizeof(ab), 0x74FF)) {
        return 1;
    }
    if (check_crc(ab_nul, sizeof(ab_nul), 0xC113)) {
        return 1;
    }
    if (crc16((const char *)ab, 2) == crc16((const char *)ab_nul, 3)) {
        return fail("trailing NUL ignored");
    }
    if (check_crc(lead_nul, sizeof(lead_nul), 0x9E17)) {
        return 1;
    }
    return 0;
}

static int test_len_non_positive(void) {
    const unsigned char check[] = {'1', '2', '3', '4', '5', '6', '7', '8', '9'};
    s_tag = "len_non_positive";
    if (crc16(NULL, 0) != 0x0000) {
        return fail("null buf with zero len not zero");
    }
    if (crc16(NULL, -1) != 0x0000) {
        return fail("null buf with negative len not zero");
    }
    if (crc16(NULL, -1000) != 0x0000) {
        return fail("null buf with large negative len not zero");
    }
    if (crc16((const char *)check, 0) != 0x0000) {
        return fail("valid buf with zero len not zero");
    }
    if (crc16((const char *)check, -7) != 0x0000) {
        return fail("valid buf with negative len not zero");
    }
    return 0;
}

static int test_determinism_interleaving(void) {
    unsigned char buf_a[INTERLEAVE_A_BYTES];
    unsigned char buf_b[INTERLEAVE_B_BYTES];
    int round;
    s_tag = "determinism_interleaving";
    fill_pattern((struct Pattern){.buf = buf_a, .len = sizeof(buf_a), .seed = 20261224u});
    fill_pattern((struct Pattern){.buf = buf_b, .len = sizeof(buf_b), .seed = 424242u});
    for (round = 0; round < 4; round++) {
        if (check_crc(buf_a, sizeof(buf_a), 0x1534)) {
            return 1;
        }
        if (check_crc(buf_b, sizeof(buf_b), 0xAC74)) {
            return 1;
        }
        if (check_crc(buf_a, sizeof(buf_a), 0x1534)) {
            return 1;
        }
    }
    return 0;
}

static int test_input_unchanged(void) {
    unsigned char buf[INTERLEAVE_A_BYTES];
    unsigned char model[INTERLEAVE_A_BYTES];
    s_tag = "input_unchanged";
    fill_pattern((struct Pattern){.buf = buf, .len = sizeof(buf), .seed = 20261224u});
    fill_pattern((struct Pattern){.buf = model, .len = sizeof(model), .seed = 20261224u});
    if (check_crc(buf, sizeof(buf), 0x1534)) {
        return 1;
    }
    if (memcmp(buf, model, sizeof(buf)) != 0) {
        return fail("input buffer modified");
    }
    return 0;
}

static int test_fresh_read_each_call(void) {
    unsigned char buf[REFRESH_BYTES];
    size_t i;
    s_tag = "fresh_read_each_call";
    fill_pattern((struct Pattern){.buf = buf, .len = sizeof(buf), .seed = 999u});
    if (check_crc(buf, sizeof(buf), 0xBFF6)) {
        return 1;
    }
    for (i = 0; i < sizeof(buf); i++) {
        buf[i] = (unsigned char)(buf[i] ^ 0xffu);
    }
    if (check_crc(buf, sizeof(buf), 0xE19E)) {
        return 1;
    }
    for (i = 0; i < sizeof(buf); i++) {
        buf[i] = (unsigned char)(buf[i] ^ 0xffu);
    }
    if (check_crc(buf, sizeof(buf), 0xBFF6)) {
        return 1;
    }
    return 0;
}

static int test_large_input_and_memory(void) {
    const size_t baseline = zmalloc_used_memory();
    unsigned char *buf = malloc((size_t)LARGE_BYTES);
    s_tag = "large_input_and_memory";
    if (buf == NULL) {
        return fail("harness malloc failed");
    }
    fill_pattern((struct Pattern){.buf = buf, .len = (size_t)LARGE_BYTES, .seed = 777u});
    if (check_crc(buf, (size_t)LARGE_BYTES, 0x92CF)) {
        free(buf);
        return 1;
    }
    if (zmalloc_used_memory() != baseline) {
        free(buf);
        return fail("zmalloc used memory changed across crc16");
    }
    if (check_crc(buf, (size_t)LARGE_BYTES, 0x92CF)) {
        free(buf);
        return 1;
    }
    free(buf);
    return 0;
}

int main(void) {
    if (test_contract_vectors()) {
        return 1;
    }
    if (test_unsigned_high_bytes()) {
        return 1;
    }
    if (test_binary_safety()) {
        return 1;
    }
    if (test_len_non_positive()) {
        return 1;
    }
    if (test_determinism_interleaving()) {
        return 1;
    }
    if (test_input_unchanged()) {
        return 1;
    }
    if (test_fresh_read_each_call()) {
        return 1;
    }
    if (test_large_input_and_memory()) {
        return 1;
    }
    printf("PASS crc16 smoke\n");
    return 0;
}
