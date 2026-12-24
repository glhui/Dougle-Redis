#include "ds/sds.h"
#include "memory/zmalloc.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum ProbeConfig { PROBE_ROUNDS = 3000, PROBE_MAX_MODEL = 262144 };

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

static int verify_sds(const char *s, const unsigned char *model, const size_t len) {
    if (s == NULL) {
        fprintf(stderr, "FAIL: sds is NULL\n");
        return 1;
    }
    if (len > 0 && memcmp(s, model, len) != 0) {
        fprintf(stderr, "FAIL: content mismatch len=%zu\n", len);
        return 1;
    }
    if (s[len] != '\0') {
        fprintf(stderr, "FAIL: missing NUL terminator at %zu\n", len);
        return 1;
    }
    return 0;
}

static int probe_fuzz(const unsigned int seed) {
    const size_t baseline = zmalloc_used_memory();
    unsigned char *model = malloc(PROBE_MAX_MODEL);
    unsigned char chunk[1024];
    unsigned int state = seed;
    size_t model_len = 0;
    char *cur;
    int round;
    if (model == NULL) {
        return 1;
    }
    cur = sds_empty();
    if (cur == NULL) {
        free(model);
        return 1;
    }
    for (round = 0; round < PROBE_ROUNDS; round++) {
        const unsigned int op = rng_next(&state) % 7u;
        if (model_len + 1024 > PROBE_MAX_MODEL && op != 3u) {
            sds_clear(cur);
            model_len = 0;
        }
        switch (op) {
        case 0: {
            const size_t n = (size_t)(rng_next(&state) % 401u);
            fill_pattern((struct Pattern){.buf = chunk, .len = n, .seed = rng_next(&state)});
            cur = sds_concatenate_len(cur, chunk, n);
            if (cur == NULL) {
                free(model);
                return 1;
            }
            memcpy(model + model_len, chunk, n);
            model_len += n;
            break;
        }
        case 1: {
            const size_t n = (size_t)(rng_next(&state) % 401u);
            fill_pattern((struct Pattern){.buf = chunk, .len = n, .seed = rng_next(&state)});
            cur = sds_copy_len(cur, (const char *)chunk, n);
            if (cur == NULL) {
                free(model);
                return 1;
            }
            memcpy(model, chunk, n);
            model_len = n;
            break;
        }
        case 2:
            sds_clear(cur);
            model_len = 0;
            break;
        case 3: {
            const size_t add = (size_t)(rng_next(&state) % 601u);
            if (model_len + add <= PROBE_MAX_MODEL) {
                cur = sds_make_room_for(cur, add);
                if (cur == NULL) {
                    free(model);
                    return 1;
                }
                fill_pattern((struct Pattern){.buf = chunk, .len = add, .seed = rng_next(&state)});
                memcpy(cur + model_len, chunk, add);
                memcpy(model + model_len, chunk, add);
                model_len += add;
                sds_increment_len(cur, (ptrdiff_t)add);
            }
            break;
        }
        case 4: {
            if (model_len > 0) {
                size_t k = (size_t)(rng_next(&state) % 201u) + 1u;
                if (k > model_len) {
                    k = model_len;
                }
                sds_increment_len(cur, -(ptrdiff_t)k);
                model_len -= k;
            }
            break;
        }
        case 5: {
            char *copy = sds_duplicate(cur);
            if (verify_sds(copy, model, model_len)) {
                sds_free(copy);
                sds_free(cur);
                free(model);
                return 1;
            }
            sds_free(copy);
            break;
        }
        default:
            cur = sds_make_room_for(cur, 0);
            if (cur == NULL) {
                free(model);
                return 1;
            }
            break;
        }
        if (verify_sds(cur, model, model_len)) {
            sds_free(cur);
            free(model);
            return 1;
        }
    }
    sds_free(cur);
    free(model);
    return zmalloc_used_memory() == baseline ? 0 : 1;
}

static int probe_oob(void) {
    unsigned char *b = (unsigned char *)zmalloc(16);
    size_t usable;
    if (b == NULL) {
        return 0;
    }
    usable = zmalloc_size(b);
    *(b + usable) = 0x5a;
    zfree(b);
    return 0;
}

int main(int argc, char **argv) {
    unsigned int seed;
    if (argc < 2) {
        return 1;
    }
    if (strcmp(argv[1], "--oob-probe") == 0) {
        return probe_oob();
    }
    seed = (unsigned int)strtoul(argv[1], NULL, 10);
    if (probe_fuzz(seed)) {
        return 1;
    }
    printf("PASS sds sanitizer probe (seed=%u)\n", seed);
    return 0;
}
