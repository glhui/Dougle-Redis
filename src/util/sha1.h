#ifndef SHA1_H
#define SHA1_H

#include <stdint.h>

enum { SHA1_DIGEST_LEN = 20, SHA1_BLOCK_LEN = 64 };

typedef struct Sha1Context {
    uint32_t state[5];
    uint32_t count[2];
    unsigned char buffer[SHA1_BLOCK_LEN];
} Sha1Context;

void sha1_init(Sha1Context *ctx);
void sha1_update(Sha1Context *ctx, const unsigned char *data, uint32_t len);
void sha1_final(Sha1Context *ctx, unsigned char digest[SHA1_DIGEST_LEN]);

#endif
