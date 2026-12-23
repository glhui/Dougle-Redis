#include "ds/sds.h"

#include <assert.h>
#include <limits.h>
#include <string.h>

#include "ds/sdsalloc.h"

static unsigned char sds_req_type(size_t string_size) {
    if (string_size < 32) {
        return SDS_TYPE_5;
    }
    if (string_size < 256) {
        return SDS_TYPE_8;
    }
    if (string_size < 65536) {
        return SDS_TYPE_16;
    }
    if (string_size <= UINT32_MAX) {
        return SDS_TYPE_32;
    }
    return SDS_TYPE_64;
}

// NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
static void sds_set_header(Sds s, unsigned char type, size_t len, size_t alloc) {
    const size_t width = sds_type_width(type);
    if (type == SDS_TYPE_5) {
        s[-1] = (char)(unsigned char)((unsigned)SDS_TYPE_5 |
                                      ((unsigned)len << (unsigned)SDS_TYPE_BITS));
        return;
    }
    s[-1] = (char)(unsigned char)type;
    sds_store_unsigned(s - 2 * width - 1, width, (uint64_t)len);
    sds_store_unsigned(s - width - 1, width, (uint64_t)alloc);
}

static Sds sds_create(size_t initlen) {
    unsigned char type = sds_req_type(initlen);
    if (type == SDS_TYPE_5 && initlen == 0) {
        type = SDS_TYPE_8;
    }
    const size_t width = sds_type_width(type);
    const size_t hdrlen = 2 * width + 1;
    if (initlen > SIZE_MAX - hdrlen - 1) {
        return NULL;
    }
    char *sh = s_malloc(hdrlen + initlen + 1);
    if (sh == NULL) {
        return NULL;
    }
    Sds s = sh + hdrlen;
    sds_set_header(s, type, initlen, initlen);
    return s;
}

Sds sdsnewlen(const void *init, size_t initlen) {
    Sds s = sds_create(initlen);
    if (s == NULL) {
        return NULL;
    }
    if (init == NULL) {
        memset(s, 0, initlen + 1);
    } else {
        if (initlen != 0) {
            memcpy(s, init, initlen);
        }
        s[initlen] = '\0';
    }
    return s;
}

Sds sdsnew_uninitialized(size_t initlen) {
    Sds s = sds_create(initlen);
    if (s == NULL) {
        return NULL;
    }
    s[initlen] = '\0';
    return s;
}

Sds sdsnew(const char *init) {
    const size_t initlen = init == NULL ? 0 : strlen(init);
    return sdsnewlen(init, initlen);
}

Sds sdsempty(void) {
    return sdsnewlen("", 0);
}

Sds sdsdup(const Sds s) {
    return sdsnewlen(s, sdslen(s));
}

void sdsfree(Sds s) {
    if (s == NULL) {
        return;
    }
    s_free(s - sds_header_size(s));
}

void sdsclear(Sds s) {
    sdssetlen(s, 0);
    s[0] = '\0';
}

Sds sdsMakeRoomFor(Sds s, size_t addlen) { // NOLINT(readability-identifier-naming)
    if (sdsavail(s) >= addlen) {
        return s;
    }
    const size_t len = sdslen(s);
    const size_t reqlen = len + addlen;
    if (reqlen < len) {
        return NULL;
    }
    size_t newlen = reqlen;
    if (newlen < SDS_MAX_PREALLOCATION) {
        newlen *= 2;
    } else {
        if (newlen > SIZE_MAX - SDS_MAX_PREALLOCATION) {
            return NULL;
        }
        newlen += SDS_MAX_PREALLOCATION;
    }
    const unsigned char oldtype = sds_type_of((unsigned char)s[-1]);
    unsigned char type = sds_req_type(newlen);
    if (type == SDS_TYPE_5) {
        type = SDS_TYPE_8;
    }
    const size_t oldhdrlen = 2 * sds_type_width(oldtype) + 1;
    const size_t hdrlen = 2 * sds_type_width(type) + 1;
    if (newlen > SIZE_MAX - hdrlen - 1) {
        return NULL;
    }
    char *sh = s - oldhdrlen;
    if (type == oldtype) {
        char *newsh = s_realloc(sh, hdrlen + newlen + 1);
        if (newsh == NULL) {
            return NULL;
        }
        s = newsh + hdrlen;
        sdssetalloc(s, newlen);
    } else {
        char *newsh = s_malloc(hdrlen + newlen + 1);
        if (newsh == NULL) {
            return NULL;
        }
        memcpy(newsh + hdrlen, s, len + 1);
        s_free(sh);
        s = newsh + hdrlen;
        sds_set_header(s, type, len, newlen);
    }
    return s;
}

void sdsIncrLen(Sds s, ptrdiff_t incr) { // NOLINT(readability-identifier-naming)
    size_t len = sdslen(s);
    if (incr >= 0) {
        const size_t add = (size_t)incr;
        assert(add <= sdsavail(s));
        len += add;
    } else {
        const size_t sub = (size_t)(-(incr + 1)) + 1;
        assert(len >= sub);
        len -= sub;
    }
    sdssetlen(s, len);
    s[len] = '\0';
}

Sds sdscatlen(Sds s, const void *t, size_t len) {
    const size_t curlen = sdslen(s);
    s = sdsMakeRoomFor(s, len);
    if (s == NULL) {
        return NULL;
    }
    if (len != 0) {
        memcpy(s + curlen, t, len);
    }
    sdssetlen(s, curlen + len);
    s[curlen + len] = '\0';
    return s;
}

Sds sdscat(Sds s, const char *t) {
    return sdscatlen(s, t, strlen(t));
}

Sds sdscpylen(Sds s, const char *t, size_t len) {
    if (sdsalloc(s) < len) {
        s = sdsMakeRoomFor(s, len - sdslen(s));
        if (s == NULL) {
            return NULL;
        }
    }
    if (len != 0) {
        memcpy(s, t, len);
    }
    s[len] = '\0';
    sdssetlen(s, len);
    return s;
}

Sds sdscpy(Sds s, const char *t) {
    return sdscpylen(s, t, strlen(t));
}
