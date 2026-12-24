#include "util/crc16.h"

uint16_t crc16(const char *buf, int len) {
    uint32_t crc = 0;
    for (int i = 0; i < len; i++) {
        crc ^= (uint32_t)(uint8_t)buf[i] << 8u;
        for (int bit = 0; bit < 8; bit++) {
            crc <<= 1u;
            if (crc & 0x10000u) {
                crc = (crc ^ 0x1021u) & 0xFFFFu;
            }
        }
    }
    return (uint16_t)crc;
}
