#ifndef DICT_H
#define DICT_H

#include <stddef.h>
#include <stdint.h>

enum { DICT_OK = 0, DICT_ERR = 1 };

enum { DICT_HT_INITIAL_SIZE = 4 };

typedef struct DictEntry {
    void *key;

    union {
        void *val;
        uint64_t u64;
        int64_t s64;
        double d;
    } v;
    struct DictEntry *next;
} DictEntry;

typedef struct DictType {
    uint64_t (*hash_function)(const void *key);
    void *(*key_dup)(void *privdata, const void *key);
    void *(*val_dup)(void *privdata, const void *obj);
    int (*key_compare)(void *privdata, const void *key1, const void *key2);
    void (*key_destructor)(void *privdata, void *key);
    void (*val_destructor)(void *privdata, void *obj);
} DictType;

typedef struct DictHT {
    DictEntry **table;
    unsigned long size;
    unsigned long sizemask;
    unsigned long used;
} DictHT;

typedef struct Dict {
    DictType *type;
    void *privdata;
    DictHT ht[2];
    long rehashidx;
    unsigned long iterators;
} Dict;

typedef struct DictIterator {
    Dict *d;
    long index;
    int table;
    int safe;
    DictEntry *entry;
    DictEntry *next_entry;
    long long fingerprint;
} DictIterator;

typedef void (*DictScanFunction)(void *privdata, const DictEntry *de);
typedef void (*DictScanBucketFunction)(void *privdata, DictEntry **bucketref);

static inline unsigned long dict_size(const Dict *d) {
    return d->ht[0].used + d->ht[1].used;
}

static inline unsigned long dict_slots(const Dict *d) {
    return d->ht[0].size + d->ht[1].size;
}

static inline int dict_is_rehashing(const Dict *d) {
    return d->rehashidx != -1;
}

static inline void *dict_get_key(const DictEntry *he) {
    return he->key;
}

static inline void *dict_get_val(const DictEntry *he) {
    return he->v.val;
}

static inline uint64_t dict_get_u64(const DictEntry *he) {
    return he->v.u64;
}

static inline int64_t dict_get_s64(const DictEntry *he) {
    return he->v.s64;
}

static inline double dict_get_double(const DictEntry *he) {
    return he->v.d;
}

static inline void dict_set_u64(DictEntry *he, uint64_t val) {
    he->v.u64 = val;
}

static inline void dict_set_s64(DictEntry *he, int64_t val) {
    he->v.s64 = val;
}

static inline void dict_set_double(DictEntry *he, double val) {
    he->v.d = val;
}

static inline uint64_t dict_hash_key(const Dict *d, const void *key) {
    return d->type->hash_function(key);
}

// NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
static inline int dict_compare_keys(const Dict *d, const void *key1, const void *key2) {
    if (d->type->key_compare != NULL) {
        return d->type->key_compare(d->privdata, key1, key2);
    }
    return key1 == key2;
}

static inline void dict_free_key(const Dict *d, DictEntry *he) {
    if (d->type->key_destructor != NULL) {
        d->type->key_destructor(d->privdata, he->key);
    }
}

static inline void dict_set_key(const Dict *d, DictEntry *he, void *key) {
    if (d->type->key_dup != NULL) {
        he->key = d->type->key_dup(d->privdata, key);
    } else {
        he->key = key;
    }
}

static inline void dict_free_val(const Dict *d, DictEntry *he) {
    if (d->type->val_destructor != NULL) {
        d->type->val_destructor(d->privdata, he->v.val);
    }
}

static inline void dict_set_val(const Dict *d, DictEntry *he, void *val) {
    if (d->type->val_dup != NULL) {
        he->v.val = d->type->val_dup(d->privdata, val);
    } else {
        he->v.val = val;
    }
}

Dict *dict_create(DictType *type, void *privdata);

void dict_release(Dict *d);

void dict_empty(Dict *d, void (*callback)(void *privdata));

int dict_expand(Dict *d, unsigned long size);

int dict_resize(Dict *d);

DictEntry *dict_find(Dict *d, const void *key);

void *dict_fetch_value(Dict *d, const void *key);

uint64_t dict_get_hash(Dict *d, const void *key);

DictEntry **dict_find_entry_ref_by_ptr_and_hash(Dict *d, const void *oldptr, uint64_t hash);

int dict_add(Dict *d, void *key, void *val);

DictEntry *dict_add_raw(Dict *d, void *key, DictEntry **existing);

DictEntry *dict_add_or_find(Dict *d, void *key);

int dict_replace(Dict *d, void *key, void *val);

int dict_delete(Dict *d, const void *key);

DictEntry *dict_unlink(Dict *d, const void *key);

void dict_free_unlinked_entry(Dict *d, DictEntry *he);

DictIterator *dict_get_iterator(Dict *d);

DictIterator *dict_get_safe_iterator(Dict *d);

DictEntry *dict_next(DictIterator *iter);

void dict_release_iterator(DictIterator *iter);

DictEntry *dict_get_random_key(Dict *d);

unsigned int dict_get_some_keys(Dict *d, DictEntry **des, unsigned int count);

unsigned long dict_scan(Dict *d, unsigned long cursor, DictScanFunction fn,
                        DictScanBucketFunction bucketfn, void *privdata);

int dict_rehash(Dict *d, int n);

int dict_rehash_milliseconds(Dict *d, int ms);

void dict_enable_resize(void);

void dict_disable_resize(void);

uint64_t dict_gen_hash_function(const void *key, int len);

uint64_t dict_gen_case_hash_function(const unsigned char *buf, int len);

void dict_set_hash_function_seed(uint8_t *seed);

uint8_t *dict_get_hash_function_seed(void);

void dict_get_stats(char *buf, size_t bufsize, Dict *d);

#endif
