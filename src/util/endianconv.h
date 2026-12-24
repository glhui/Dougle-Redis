#ifndef ENDIANCONV_H
#define ENDIANCONV_H

#include <stdint.h>
#include <string.h>

void memrev16(void *p);
void memrev32(void *p);
void memrev64(void *p);
uint16_t intrev16(uint16_t v);
uint32_t intrev32(uint32_t v);
uint64_t intrev64(uint64_t v);

static inline uint16_t le16_load(const unsigned char *b) {
    return (uint16_t)((uint16_t)b[0] | ((uint16_t)b[1] << 8));
}

static inline uint32_t le32_load(const unsigned char *b) {
    return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

static inline uint64_t le64_load(const unsigned char *b) {
    return (uint64_t)b[0] | ((uint64_t)b[1] << 8) | ((uint64_t)b[2] << 16) |
           ((uint64_t)b[3] << 24) | ((uint64_t)b[4] << 32) | ((uint64_t)b[5] << 40) |
           ((uint64_t)b[6] << 48) | ((uint64_t)b[7] << 56);
}

static inline uint64_t be64_load(const unsigned char *b) {
    return ((uint64_t)b[0] << 56) | ((uint64_t)b[1] << 48) | ((uint64_t)b[2] << 40) |
           ((uint64_t)b[3] << 32) | ((uint64_t)b[4] << 24) | ((uint64_t)b[5] << 16) |
           ((uint64_t)b[6] << 8) | (uint64_t)b[7];
}

static inline void be64_store(unsigned char *b, uint64_t v) {
    b[0] = (unsigned char)(v >> 56);
    b[1] = (unsigned char)(v >> 48);
    b[2] = (unsigned char)(v >> 40);
    b[3] = (unsigned char)(v >> 32);
    b[4] = (unsigned char)(v >> 24);
    b[5] = (unsigned char)(v >> 16);
    b[6] = (unsigned char)(v >> 8);
    b[7] = (unsigned char)v;
}

static inline void memrev16ifbe(void *p) {
    uint16_t v = le16_load(p);
    memcpy(p, &v, 2);
}

static inline void memrev32ifbe(void *p) {
    uint32_t v = le32_load(p);
    memcpy(p, &v, 4);
}

static inline void memrev64ifbe(void *p) {
    uint64_t v = le64_load(p);
    memcpy(p, &v, 8);
}

static inline uint16_t intrev16ifbe(uint16_t v) {
    unsigned char b[2];
    memcpy(b, &v, 2);
    return le16_load(b);
}

static inline uint32_t intrev32ifbe(uint32_t v) {
    unsigned char b[4];
    memcpy(b, &v, 4);
    return le32_load(b);
}

static inline uint64_t intrev64ifbe(uint64_t v) {
    unsigned char b[8];
    memcpy(b, &v, 8);
    return le64_load(b);
}

static inline uint64_t htonu64(uint64_t v) {
    unsigned char b[8];
    memcpy(b, &v, 8);
    return be64_load(b);
}

static inline uint64_t ntohu64(uint64_t v) {
    unsigned char b[8];
    uint64_t host;
    be64_store(b, v);
    memcpy(&host, b, 8);
    return host;
}

#endif
