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

static inline uint64_t sds_load_unsigned(const char *buffer, unsigned char type) {
    const size_t width = sds_type_width(type);
    uint64_t value = 0;
    for (size_t i = 0; i < width; i++) {
        value |= (uint64_t)(unsigned char)buffer[i] << (8 * i);
    }
    return value;
}

typedef struct SdsHeaderField {
    unsigned char type;
    uint64_t value;
} SdsHeaderField;

static inline void sds_store_unsigned(char *buffer, SdsHeaderField field) {
    const size_t width = sds_type_width(field.type);
    for (size_t i = 0; i < width; i++) {
        buffer[i] = (char)(unsigned char)((field.value >> (8 * i)) & 0xffU);
    }
}

static inline size_t sds_len(const Sds s) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        return (size_t)((unsigned)flags >> (unsigned)SDS_TYPE_BITS);
    }
    size_t width = sds_type_width(type);
    return (size_t)sds_load_unsigned(s - 2 * width - 1, type);
}

static inline size_t sds_allocated(const Sds s) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        return (size_t)((unsigned)flags >> (unsigned)SDS_TYPE_BITS);
    }
    size_t width = sds_type_width(type);
    return (size_t)sds_load_unsigned(s - width - 1, type);
}

static inline size_t sds_available(const Sds s) {
    return sds_allocated(s) - sds_len(s);
}

static inline void sds_set_len(Sds s, size_t new_len) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        s[-1] = (char)(unsigned char)((unsigned)SDS_TYPE_5 |
                                      ((unsigned)new_len << (unsigned)SDS_TYPE_BITS));
        return;
    }
    size_t width = sds_type_width(type);
    sds_store_unsigned(s - 2 * width - 1,
                       (SdsHeaderField){.type = type, .value = (uint64_t)new_len});
}

static inline void sds_add_len(Sds s, size_t increment) {
    sds_set_len(s, sds_len(s) + increment);
}

static inline void sds_set_allocated(Sds s, size_t new_len) {
    unsigned char flags = (unsigned char)s[-1];
    unsigned char type = sds_type_of(flags);
    if (type == SDS_TYPE_5) {
        return;
    }
    size_t width = sds_type_width(type);
    sds_store_unsigned(s - width - 1, (SdsHeaderField){.type = type, .value = (uint64_t)new_len});
}

Sds sds_new_len(const void *initial_data, size_t initial_len);
Sds sds_new_uninitialized(size_t initial_len);
Sds sds_new(const char *initial_data);
Sds sds_empty(void);
Sds sds_duplicate(const Sds s);
void sds_free(Sds s);

void sds_clear(Sds s);
Sds sds_make_room_for(Sds s, size_t additional_len);
void sds_increment_len(Sds s, ptrdiff_t increment);

Sds sds_concatenate_len(Sds s, const void *text, size_t text_len);
Sds sds_concatenate(Sds s, const char *text);
Sds sds_copy_len(Sds s, const char *text, size_t text_len);
Sds sds_copy(Sds s, const char *text);

#endif
