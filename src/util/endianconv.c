#include "util/endianconv.h"

void memrev16(void *p) {
    unsigned char *b = p;
    unsigned char t = b[0];
    b[0] = b[1];
    b[1] = t;
}

void memrev32(void *p) {
    unsigned char *b = p;
    unsigned char t = b[0];
    b[0] = b[3];
    b[3] = t;
    t = b[1];
    b[1] = b[2];
    b[2] = t;
}

void memrev64(void *p) {
    unsigned char *b = p;
    unsigned char t = b[0];
    b[0] = b[7];
    b[7] = t;
    t = b[1];
    b[1] = b[6];
    b[6] = t;
    t = b[2];
    b[2] = b[5];
    b[5] = t;
    t = b[3];
    b[3] = b[4];
    b[4] = t;
}

uint16_t intrev16(uint16_t v) {
    return (uint16_t)((((uint32_t)v & 0x00ffu) << 8u) | (((uint32_t)v & 0xff00u) >> 8u));
}

uint32_t intrev32(uint32_t v) {
    return ((v & 0x000000ffu) << 24u) | ((v & 0x0000ff00u) << 8u) | ((v & 0x00ff0000u) >> 8u) |
           ((v & 0xff000000u) >> 24u);
}

uint64_t intrev64(uint64_t v) {
    return ((v & 0x00000000000000ffu) << 56u) | ((v & 0x000000000000ff00u) << 40u) |
           ((v & 0x0000000000ff0000u) << 24u) | ((v & 0x00000000ff000000u) << 8u) |
           ((v & 0x000000ff00000000u) >> 8u) | ((v & 0x0000ff0000000000u) >> 24u) |
           ((v & 0x00ff000000000000u) >> 40u) | ((v & 0xff00000000000000u) >> 56u);
}
