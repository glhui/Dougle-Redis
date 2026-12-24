#include "util/endianconv.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum ProbeConfig { PROBE_RANDOM_ROUNDS = 64, GUARD_BYTES = 8, SENTINEL = 0xa5 };

static const unsigned char s_fixed_rounds[][8] = {
    {0x34, 0x12, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00},
    {0x78, 0x56, 0x34, 0x12, 0xff, 0xff, 0xff, 0xff},
    {0xef, 0xcd, 0xab, 0x89, 0x67, 0x45, 0x23, 0x01},
    {0x01, 0x23, 0x45, 0x67, 0x89, 0xab, 0xcd, 0xef},
    {0x00, 0xff, 0x00, 0xff, 0x00, 0x00, 0x00, 0x00},
};

static unsigned int rng_next(unsigned int *state) {
    *state = *state * 1103515245u + 12345u;
    return (*state >> 16u) & 0x7fffffffu;
}

static int host_is_big_endian(void) {
    const uint16_t one = 1;
    unsigned char first = 0;
    memcpy(&first, &one, 1);
    return first == 0;
}

static void print_bytes(const unsigned char *b, size_t n) {
    size_t i;
    for (i = 0; i < n; i++) {
        printf("%02x", b[i]);
    }
}

static void emit_le16(const unsigned char *b) {
    printf("le16 ");
    print_bytes(b, 2);
    printf(" %u\n", (unsigned)le16_load(b));
}

static void emit_le32(const unsigned char *b) {
    printf("le32 ");
    print_bytes(b, 4);
    printf(" %u\n", (unsigned)le32_load(b));
}

static void emit_le64(const unsigned char *b) {
    printf("le64 ");
    print_bytes(b, 8);
    printf(" %llu\n", (unsigned long long)le64_load(b));
}

static void emit_be64_load(const unsigned char *b) {
    printf("be64load ");
    print_bytes(b, 8);
    printf(" %llu\n", (unsigned long long)be64_load(b));
}

static void emit_be64_store(uint64_t v) {
    unsigned char out[8];
    be64_store(out, v);
    printf("be64store %016llx ", (unsigned long long)v);
    print_bytes(out, 8);
    printf("\n");
}

static void emit_memrev_ifbe16(const unsigned char *in) {
    unsigned char buf[2];
    memcpy(buf, in, 2);
    memrev16ifbe(buf);
    printf("memifbe16 ");
    print_bytes(in, 2);
    printf(" ");
    print_bytes(buf, 2);
    printf("\n");
}

static void emit_memrev_ifbe32(const unsigned char *in) {
    unsigned char buf[4];
    memcpy(buf, in, 4);
    memrev32ifbe(buf);
    printf("memifbe32 ");
    print_bytes(in, 4);
    printf(" ");
    print_bytes(buf, 4);
    printf("\n");
}

static void emit_memrev_ifbe64(const unsigned char *in) {
    unsigned char buf[8];
    memcpy(buf, in, 8);
    memrev64ifbe(buf);
    printf("memifbe64 ");
    print_bytes(in, 8);
    printf(" ");
    print_bytes(buf, 8);
    printf("\n");
}

static void emit_intrev_ifbe16(uint16_t v) {
    printf("ifbe16 %u %u\n", (unsigned)v, (unsigned)intrev16ifbe(v));
}

static void emit_intrev_ifbe32(uint32_t v) {
    printf("ifbe32 %u %u\n", (unsigned)v, (unsigned)intrev32ifbe(v));
}

static void emit_intrev_ifbe64(uint64_t v) {
    printf("ifbe64 %llu %llu\n", (unsigned long long)v, (unsigned long long)intrev64ifbe(v));
}

static void emit_hton_ntoh(uint64_t v) {
    const uint64_t roundtrip = ntohu64(htonu64(v));
    printf("hton %llu %llu\n", (unsigned long long)v, (unsigned long long)htonu64(v));
    printf("ntoh %llu %llu\n", (unsigned long long)v, (unsigned long long)ntohu64(v));
    printf("htonntoh %llu %llu\n", (unsigned long long)v, (unsigned long long)roundtrip);
}

static void emit_round(const unsigned char b[8]) {
    uint16_t v16;
    uint32_t v32;
    uint64_t v64;
    emit_le16(b);
    emit_le32(b);
    emit_le64(b);
    emit_be64_load(b);
    memcpy(&v16, b, 2);
    memcpy(&v32, b, 4);
    memcpy(&v64, b, 8);
    emit_be64_store(v64);
    emit_memrev_ifbe16(b);
    emit_memrev_ifbe32(b);
    emit_memrev_ifbe64(b);
    emit_intrev_ifbe16(v16);
    emit_intrev_ifbe32(v32);
    emit_intrev_ifbe64(v64);
    emit_hton_ntoh(v64);
}

static int check_be64_store_bounds(void) {
    unsigned char buf[GUARD_BYTES * 2 + 8];
    size_t i;
    memset(buf, SENTINEL, sizeof(buf));
    be64_store(buf + GUARD_BYTES, (uint64_t)0x0123456789abcdef);
    for (i = 0; i < sizeof(buf); i++) {
        if (i >= GUARD_BYTES && i < GUARD_BYTES + 8) {
            continue;
        }
        if (buf[i] != SENTINEL) {
            return 1;
        }
    }
    if (buf[GUARD_BYTES] != 0x01 || buf[GUARD_BYTES + 7] != 0xef) {
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    unsigned int state = 1;
    size_t round;
    if (argc > 1) {
        state = (unsigned int)strtoul(argv[1], NULL, 10);
    }
    printf("hostendian %s\n", host_is_big_endian() ? "big" : "little");
    for (round = 0; round < sizeof(s_fixed_rounds) / sizeof(s_fixed_rounds[0]); round++) {
        emit_round(s_fixed_rounds[round]);
    }
    emit_be64_store((uint64_t)0x0123456789abcdef);
    for (round = 0; round < PROBE_RANDOM_ROUNDS; round++) {
        unsigned char b[8];
        unsigned int i;
        for (i = 0; i < 8; i++) {
            b[i] = (unsigned char)(rng_next(&state) & 0xffu);
        }
        emit_round(b);
    }
    if (check_be64_store_bounds() != 0) {
        fprintf(stderr, "FAIL: be64_store touched bytes outside its 8-byte window\n");
        return 1;
    }
    printf("guard be64store ok\n");
    return 0;
}
