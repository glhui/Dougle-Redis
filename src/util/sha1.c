#include "util/sha1.h"

#include <string.h>

static void sha1_transform(uint32_t state[5], const unsigned char block[SHA1_BLOCK_LEN]) {
    uint32_t w[80];

    for (size_t i = 0; i < 16; i++) {
        const size_t j = i * 4U;
        w[i] = ((uint32_t)block[j] << 24U) | ((uint32_t)block[j + 1U] << 16U) |
               ((uint32_t)block[j + 2U] << 8U) | (uint32_t)block[j + 3U];
    }
    for (int i = 16; i < 80; i++) {
        const uint32_t x = w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16];
        w[i] = (x << 1U) | (x >> 31U);
    }

    uint32_t a = state[0];
    uint32_t b = state[1];
    uint32_t c = state[2];
    uint32_t d = state[3];
    uint32_t e = state[4];

    for (int i = 0; i < 80; i++) {
        const uint32_t f = i < 20   ? ((b & c) | ((~b) & d))
                           : i < 40 ? (b ^ c ^ d)
                           : i < 60 ? ((b & c) | (b & d) | (c & d))
                                    : (b ^ c ^ d);
        const uint32_t k = i < 20   ? 0x5A827999U
                           : i < 40 ? 0x6ED9EBA1U
                           : i < 60 ? 0x8F1BBCDCU
                                    : 0xCA62C1D6U;
        const uint32_t temp = ((a << 5U) | (a >> 27U)) + f + e + k + w[i];
        e = d;
        d = c;
        c = (b << 30U) | (b >> 2U);
        b = a;
        a = temp;
    }

    state[0] += a;
    state[1] += b;
    state[2] += c;
    state[3] += d;
    state[4] += e;
}

void sha1_init(Sha1Context *ctx) {
    memset(ctx, 0, sizeof(*ctx));
    ctx->state[0] = 0x67452301U;
    ctx->state[1] = 0xEFCDAB89U;
    ctx->state[2] = 0x98BADCFEU;
    ctx->state[3] = 0x10325476U;
    ctx->state[4] = 0xC3D2E1F0U;
}

void sha1_update(Sha1Context *ctx, const unsigned char *data, uint32_t len) {
    if (len == 0) {
        return;
    }

    const uint32_t offset = (ctx->count[0] >> 3U) & 63U;
    const uint32_t old_low = ctx->count[0];

    ctx->count[0] += len << 3U;
    if (ctx->count[0] < old_low) {
        ctx->count[1]++;
    }
    ctx->count[1] += len >> 29U;

    uint32_t processed = 0;
    if (offset != 0) {
        const uint32_t space = SHA1_BLOCK_LEN - offset;
        if (len < space) {
            memcpy(&ctx->buffer[offset], data, len);
            return;
        }
        memcpy(&ctx->buffer[offset], data, space);
        sha1_transform(ctx->state, ctx->buffer);
        processed = space;
    }

    while (len - processed >= SHA1_BLOCK_LEN) {
        sha1_transform(ctx->state, data + processed);
        processed += SHA1_BLOCK_LEN;
    }

    if (processed < len) {
        memcpy(ctx->buffer, data + processed, len - processed);
    }
}

void sha1_final(Sha1Context *ctx, unsigned char digest[SHA1_DIGEST_LEN]) {
    unsigned char final_count[8];

    final_count[0] = (unsigned char)(ctx->count[1] >> 24U);
    final_count[1] = (unsigned char)(ctx->count[1] >> 16U);
    final_count[2] = (unsigned char)(ctx->count[1] >> 8U);
    final_count[3] = (unsigned char)(ctx->count[1]);
    final_count[4] = (unsigned char)(ctx->count[0] >> 24U);
    final_count[5] = (unsigned char)(ctx->count[0] >> 16U);
    final_count[6] = (unsigned char)(ctx->count[0] >> 8U);
    final_count[7] = (unsigned char)(ctx->count[0]);

    uint32_t offset = (ctx->count[0] >> 3U) & 63U;
    ctx->buffer[offset++] = 0x80;
    if (offset > 56) {
        while (offset < SHA1_BLOCK_LEN) {
            ctx->buffer[offset++] = 0;
        }
        sha1_transform(ctx->state, ctx->buffer);
        offset = 0;
    }
    while (offset < 56) {
        ctx->buffer[offset++] = 0;
    }
    memcpy(&ctx->buffer[56], final_count, 8);
    sha1_transform(ctx->state, ctx->buffer);

    for (size_t i = 0; i < 5; i++) {
        const size_t j = i * 4U;
        digest[j] = (unsigned char)(ctx->state[i] >> 24U);
        digest[j + 1U] = (unsigned char)(ctx->state[i] >> 16U);
        digest[j + 2U] = (unsigned char)(ctx->state[i] >> 8U);
        digest[j + 3U] = (unsigned char)(ctx->state[i]);
    }
    memset(ctx, 0, sizeof(*ctx));
}
