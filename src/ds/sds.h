#ifndef SDS_H
#define SDS_H

#include <stddef.h>
#include <stdint.h>

typedef char *Sds;

enum { SDS_TYPE_5 = 0, SDS_TYPE_8 = 1, SDS_TYPE_16 = 2, SDS_TYPE_32 = 3, SDS_TYPE_64 = 4 };

enum { SDS_TYPE_MASK = 7, SDS_TYPE_BITS = 3 };

enum { SDS_MAX_PREALLOCATION = 1024 * 1024 };

static inline unsigned char sds_type_of(unsigned char flags) {
    return (unsigned char)((unsigned)flags & (unsigned)SDS_TYPE_MASK);
}

static inline size_t sds_type_width(unsigned char type) {
    switch (sds_type_of(type)) {
    case SDS_TYPE_8:
        return 1;
    case SDS_TYPE_16:
        return 2;
    case SDS_TYPE_32:
        return 4;
    case SDS_TYPE_64:
        return 8;
    default:
        return 0;
    }
}

static inline size_t sds_header_size(const Sds s) {
    return 2 * sds_type_width((unsigned char)s[-1]) + 1;
}

static inline uint64_t sds_load_unsigned(const char *p, size_t width) {
    uint64_t value = 0;
    for (size_t i = 0; i < width; i++) {
        value |= (uint64_t)(unsigned char)p[i] << (8 * i);
    }
    return value;
}

// NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
static inline void sds_store_unsigned(char *p, size_t width, uint64_t value) {
    for (size_t i = 0; i < width; i++) {
        p[i] = (char)(unsigned char)((value >> (8 * i)) & 0xffU);
    }
}

static inline size_t sdslen(const Sds s) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        return (size_t)((unsigned)flags >> (unsigned)SDS_TYPE_BITS);
    }
    size_t width = sds_type_width(type);
    return (size_t)sds_load_unsigned(s - 2 * width - 1, width);
}

static inline size_t sdsalloc(const Sds s) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        return (size_t)((unsigned)flags >> (unsigned)SDS_TYPE_BITS);
    }
    size_t width = sds_type_width(type);
    return (size_t)sds_load_unsigned(s - width - 1, width);
}

static inline size_t sdsavail(const Sds s) {
    return sdsalloc(s) - sdslen(s);
}

static inline void sdssetlen(Sds s, size_t newlen) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        s[-1] = (char)(unsigned char)((unsigned)SDS_TYPE_5 |
                                      ((unsigned)newlen << (unsigned)SDS_TYPE_BITS));
        return;
    }
    size_t width = sds_type_width(type);
    sds_store_unsigned(s - 2 * width - 1, width, (uint64_t)newlen);
}

static inline void sdsinclen(Sds s, size_t inc) {
    sdssetlen(s, sdslen(s) + inc);
}

static inline void sdssetalloc(Sds s, size_t newlen) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        return;
    }
    size_t width = sds_type_width(type);
    sds_store_unsigned(s - width - 1, width, (uint64_t)newlen);
}

Sds sdsnewlen(const void *init, size_t initlen);
Sds sdsnew_uninitialized(size_t initlen);
Sds sdsnew(const char *init);
Sds sdsempty(void);
Sds sdsdup(const Sds s);
void sdsfree(Sds s);

void sdsclear(Sds s);
Sds sdsMakeRoomFor(Sds s, size_t addlen); // NOLINT(readability-identifier-naming)
void sdsIncrLen(Sds s, ptrdiff_t incr);   // NOLINT(readability-identifier-naming)

Sds sdscatlen(Sds s, const void *t, size_t len);
Sds sdscat(Sds s, const char *t);
Sds sdscpylen(Sds s, const char *t, size_t len);
Sds sdscpy(Sds s, const char *t);

#endif
