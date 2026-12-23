#ifndef SDSALLOC_H
#define SDSALLOC_H

#include "memory/zmalloc.h"

static inline void *s_malloc(size_t size) {
    return zmalloc(size);
}

static inline void *s_realloc(void *ptr, size_t size) {
    return zrealloc(ptr, size);
}

static inline void s_free(void *ptr) {
    zfree(ptr);
}

#endif
