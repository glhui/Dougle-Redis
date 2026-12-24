#include "util/crc64.h"

static const uint64_t s_crc64_poly = 0x95ac9329ac4bc9b5ULL;

uint64_t crc64(uint64_t crc, const unsigned char *s, uint64_t l) {
    for (uint64_t i = 0; i < l; i++) {
        crc ^= (uint64_t)s[i];
        for (int j = 0; j < 8; j++) {
            if (crc & 1ULL) {
                crc = (crc >> 1ULL) ^ s_crc64_poly;
            } else {
                crc >>= 1ULL;
            }
        }
    }
    return crc;
}
