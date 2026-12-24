#ifndef SIPHASH_H
#define SIPHASH_H

#include <stddef.h>
#include <stdint.h>

uint64_t siphash(const uint8_t *in, size_t inlen, const uint8_t *k);

uint64_t siphash_nocase(const uint8_t *in, size_t inlen, const uint8_t *k);

#endif
