#include "util/siphash.h"

struct SipState {
    uint64_t v[4];
};

static uint64_t rotl64(uint64_t x, unsigned b) {
    return (x << b) | (x >> (64 - b));
}

static uint8_t lower_ascii(uint8_t c) {
    if (c >= 0x41 && c <= 0x5a) {
        return (uint8_t)(c + 0x20);
    }
    return c;
}

static uint64_t load_le64(const uint8_t *p, int nocase) {
    uint64_t w = 0;
    for (size_t i = 0; i < 8; i++) {
        uint8_t c = p[i];
        if (nocase) {
            c = lower_ascii(c);
        }
        w |= (uint64_t)c << (8 * i);
    }
    return w;
}

static void sipround(struct SipState *st) {
    st->v[0] += st->v[1];
    st->v[1] = rotl64(st->v[1], 13);
    st->v[1] ^= st->v[0];
    st->v[0] = rotl64(st->v[0], 32);
    st->v[2] += st->v[3];
    st->v[3] = rotl64(st->v[3], 16);
    st->v[3] ^= st->v[2];
    st->v[0] += st->v[3];
    st->v[3] = rotl64(st->v[3], 21);
    st->v[3] ^= st->v[0];
    st->v[2] += st->v[1];
    st->v[1] = rotl64(st->v[1], 17);
    st->v[1] ^= st->v[2];
    st->v[2] = rotl64(st->v[2], 32);
}

/* SipHash 1-2：每个完整块压缩 1 轮、终结 2 轮；key 与输入均按小端装配为 64 位字。 */
static uint64_t siphash_core(const uint8_t *in, size_t inlen, const uint8_t *k, int nocase) {
    const uint64_t k0 = load_le64(k, 0);
    const uint64_t k1 = load_le64(k + 8, 0);
    struct SipState st;
    uint64_t b = (uint64_t)inlen << 56u;
    size_t off = 0;

    st.v[0] = k0 ^ 0x736f6d6570736575u;
    st.v[1] = k1 ^ 0x646f72616e646f6du;
    st.v[2] = k0 ^ 0x6c7967656e657261u;
    st.v[3] = k1 ^ 0x7465646279746573u;

    while (inlen - off >= 8) {
        const uint64_t m = load_le64(in + off, nocase);
        st.v[3] ^= m;
        sipround(&st);
        st.v[0] ^= m;
        off += 8;
    }

    for (size_t i = 0; i < inlen - off; i++) {
        uint8_t c = in[off + i];
        if (nocase) {
            c = lower_ascii(c);
        }
        b |= (uint64_t)c << (8 * i);
    }

    st.v[3] ^= b;
    sipround(&st);
    st.v[0] ^= b;

    st.v[2] ^= 0xffu;
    sipround(&st);
    sipround(&st);

    return st.v[0] ^ st.v[1] ^ st.v[2] ^ st.v[3];
}

uint64_t siphash(const uint8_t *in, size_t inlen, const uint8_t *k) {
    return siphash_core(in, inlen, k, 0);
}

uint64_t siphash_nocase(const uint8_t *in, size_t inlen, const uint8_t *k) {
    return siphash_core(in, inlen, k, 1);
}
