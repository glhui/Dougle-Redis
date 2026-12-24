#include "ds/sds.h"

#include <assert.h>
#include <limits.h>
#include <string.h>

#include "ds/sdsalloc.h"

static unsigned char sds_required_type(size_t string_size) {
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

static Sds sds_create(size_t initial_len) {
    unsigned char type = sds_required_type(initial_len);
    if (type == SDS_TYPE_5 && initial_len == 0) {
        type = SDS_TYPE_8;
    }
    const size_t width = sds_type_width(type);
    const size_t header_len = 2 * width + 1;
    if (initial_len > SIZE_MAX - header_len - 1) {
        return NULL;
    }
    char *header = s_malloc(header_len + initial_len + 1);
    if (header == NULL) {
        return NULL;
    }
    Sds s = header + header_len;
    s[-1] = (char)(unsigned char)type;
    sds_set_len(s, initial_len);
    sds_set_allocated(s, initial_len);
    return s;
}

Sds sds_new_len(const void *initial_data, size_t initial_len) {
    Sds s = sds_create(initial_len);
    if (s == NULL) {
        return NULL;
    }
    if (initial_data == NULL) {
        memset(s, 0, initial_len + 1);
    } else {
        if (initial_len != 0) {
            memcpy(s, initial_data, initial_len);
        }
        s[initial_len] = '\0';
    }
    return s;
}

Sds sds_new_uninitialized(size_t initial_len) {
    Sds s = sds_create(initial_len);
    if (s == NULL) {
        return NULL;
    }
    s[initial_len] = '\0';
    return s;
}

Sds sds_new(const char *initial_data) {
    const size_t initial_len = initial_data == NULL ? 0 : strlen(initial_data);
    return sds_new_len(initial_data, initial_len);
}

Sds sds_empty(void) {
    return sds_new_len("", 0);
}

Sds sds_duplicate(const Sds s) {
    return sds_new_len(s, sds_len(s));
}

void sds_free(Sds s) {
    if (s == NULL) {
        return;
    }
    s_free(s - sds_header_size(s));
}

void sds_clear(Sds s) {
    sds_set_len(s, 0);
    s[0] = '\0';
}

Sds sds_make_room_for(Sds s, size_t additional_len) {
    if (sds_available(s) >= additional_len) {
        return s;
    }
    const size_t len = sds_len(s);
    const size_t required_len = len + additional_len;
    if (required_len < len) {
        return NULL;
    }
    size_t new_len = required_len;
    if (new_len < SDS_MAX_PREALLOCATION) {
        new_len *= 2;
    } else {
        if (new_len > SIZE_MAX - SDS_MAX_PREALLOCATION) {
            return NULL;
        }
        new_len += SDS_MAX_PREALLOCATION;
    }
    const unsigned char old_type = sds_type_of((unsigned char)s[-1]);
    unsigned char type = sds_required_type(new_len);
    if (type == SDS_TYPE_5) {
        type = SDS_TYPE_8;
    }
    const size_t old_header_len = 2 * sds_type_width(old_type) + 1;
    const size_t header_len = 2 * sds_type_width(type) + 1;
    if (new_len > SIZE_MAX - header_len - 1) {
        return NULL;
    }
    char *header = s - old_header_len;
    if (type == old_type) {
        char *new_header = s_realloc(header, header_len + new_len + 1);
        if (new_header == NULL) {
            return NULL;
        }
        s = new_header + header_len;
        sds_set_allocated(s, new_len);
    } else {
        char *new_header = s_malloc(header_len + new_len + 1);
        if (new_header == NULL) {
            return NULL;
        }
        memcpy(new_header + header_len, s, len + 1);
        s_free(header);
        s = new_header + header_len;
        s[-1] = (char)(unsigned char)type;
        sds_set_len(s, len);
        sds_set_allocated(s, new_len);
    }
    return s;
}

void sds_increment_len(Sds s, ptrdiff_t increment) {
    size_t len = sds_len(s);
    if (increment >= 0) {
        const size_t added = (size_t)increment;
        assert(added <= sds_available(s));
        len += added;
    } else {
        const size_t subtracted = (size_t)(-(increment + 1)) + 1;
        assert(len >= subtracted);
        len -= subtracted;
    }
    sds_set_len(s, len);
    s[len] = '\0';
}

Sds sds_concatenate_len(Sds s, const void *text, size_t text_len) {
    const size_t current_len = sds_len(s);
    s = sds_make_room_for(s, text_len);
    if (s == NULL) {
        return NULL;
    }
    if (text_len != 0) {
        memcpy(s + current_len, text, text_len);
    }
    sds_set_len(s, current_len + text_len);
    s[current_len + text_len] = '\0';
    return s;
}

Sds sds_concatenate(Sds s, const char *text) {
    return sds_concatenate_len(s, text, strlen(text));
}

Sds sds_copy_len(Sds s, const char *text, size_t text_len) {
    if (sds_allocated(s) < text_len) {
        s = sds_make_room_for(s, text_len - sds_len(s));
        if (s == NULL) {
            return NULL;
        }
    }
    if (text_len != 0) {
        memcpy(s, text, text_len);
    }
    s[text_len] = '\0';
    sds_set_len(s, text_len);
    return s;
}

Sds sds_copy(Sds s, const char *text) {
    return sds_copy_len(s, text, strlen(text));
}
