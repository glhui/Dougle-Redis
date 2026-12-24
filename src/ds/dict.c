#include "ds/dict.h"

#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "memory/zmalloc.h"
#include "util/siphash.h"

static int s_can_resize = 1;
static unsigned int s_force_resize_ratio = 5;
static uint8_t s_hash_function_seed[16];

static void dict_ht_reset(DictHT *ht) {
    ht->table = NULL;
    ht->size = 0;
    ht->sizemask = 0;
    ht->used = 0;
}

static unsigned long dict_next_power(unsigned long size) {
    unsigned long i = DICT_HT_INITIAL_SIZE;
    if (size >= (unsigned long)LONG_MAX) {
        return (unsigned long)LONG_MAX + 1UL;
    }
    while (i < size) {
        i *= 2;
    }
    return i;
}

static void dict_rehash_step(Dict *d) {
    if (d->iterators == 0) {
        dict_rehash(d, 1);
    }
}

static long long dict_mstime(void) {
    struct timespec ts;
    if (timespec_get(&ts, TIME_UTC) != TIME_UTC) {
        return 0;
    }
    return (long long)ts.tv_sec * 1000LL + (long long)(ts.tv_nsec / 1000000L);
}

static long long dict_fingerprint(const Dict *d) {
    const long long integers[6] = {
        (long long)(intptr_t)d->ht[0].table, (long long)d->ht[0].size, (long long)d->ht[0].used,
        (long long)(intptr_t)d->ht[1].table, (long long)d->ht[1].size, (long long)d->ht[1].used,
    };
    uint64_t hash = 0;
    for (int j = 0; j < 6; j++) {
        hash += (uint64_t)integers[j];
        hash = (~hash) + (hash << 21U);
        hash ^= hash >> 24U;
        hash = (hash + (hash << 3U)) + (hash << 8U);
        hash ^= hash >> 14U;
        hash = (hash + (hash << 2U)) + (hash << 4U);
        hash ^= hash >> 28U;
        hash = hash + (hash << 31U);
    }
    return (long long)hash;
}

static unsigned long dict_reverse_bits(unsigned long v) {
    unsigned long s = (unsigned long)(CHAR_BIT * sizeof(v));
    unsigned long mask = ~0UL;
    while ((s >>= 1U) > 0) {
        mask ^= mask << s;
        v = ((v >> s) & mask) | ((v << s) & ~mask);
    }
    return v;
}

static int dict_ht_clear(Dict *d, DictHT *ht, void (*callback)(void *privdata)) {
    for (unsigned long i = 0; i < ht->size && ht->used > 0; i++) {
        if (callback != NULL && (i & 65535UL) == 0) {
            callback(d->privdata);
        }
        DictEntry *he = ht->table[i];
        while (he != NULL) {
            DictEntry *next_he = he->next;
            dict_free_key(d, he);
            dict_free_val(d, he);
            zfree(he);
            ht->used--;
            he = next_he;
        }
    }
    zfree((void *)ht->table);
    dict_ht_reset(ht);
    return DICT_OK;
}

static int dict_expand_if_needed(Dict *d) {
    if (dict_is_rehashing(d)) {
        return DICT_OK;
    }
    if (d->ht[0].size == 0) {
        return dict_expand(d, DICT_HT_INITIAL_SIZE);
    }
    if (d->ht[0].used >= d->ht[0].size &&
        (s_can_resize != 0 ||
         d->ht[0].used / d->ht[0].size > (unsigned long)s_force_resize_ratio)) {
        return dict_expand(d, d->ht[0].used * 2);
    }
    return DICT_OK;
}

static long dict_key_index(Dict *d, const void *key, uint64_t hash, DictEntry **existing) {
    if (existing != NULL) {
        *existing = NULL;
    }
    if (dict_expand_if_needed(d) == DICT_ERR) {
        return -1;
    }
    unsigned long idx = hash & d->ht[0].sizemask;
    for (int table = 0; table <= 1; table++) {
        idx = hash & d->ht[table].sizemask;
        DictEntry *he = d->ht[table].table[idx];
        while (he != NULL) {
            if (key == he->key || dict_compare_keys(d, key, he->key)) {
                if (existing != NULL) {
                    *existing = he;
                }
                return -1;
            }
            he = he->next;
        }
        if (!dict_is_rehashing(d)) {
            break;
        }
    }
    return (long)idx;
}

static int dict_generic_delete(Dict *d, const void *key, int nofree, DictEntry **deleted) {
    if (deleted != NULL) {
        *deleted = NULL;
    }
    if (dict_size(d) == 0) {
        return DICT_ERR;
    }
    if (dict_is_rehashing(d)) {
        dict_rehash_step(d);
    }
    const uint64_t h = dict_hash_key(d, key);
    for (int table = 0; table <= 1; table++) {
        const unsigned long idx = h & d->ht[table].sizemask;
        DictEntry *he = d->ht[table].table[idx];
        DictEntry *prev_he = NULL;
        while (he != NULL) {
            if (key == he->key || dict_compare_keys(d, key, he->key)) {
                if (prev_he != NULL) {
                    prev_he->next = he->next;
                } else {
                    d->ht[table].table[idx] = he->next;
                }
                d->ht[table].used--;
                if (nofree != 0) {
                    if (deleted != NULL) {
                        *deleted = he;
                    }
                } else {
                    dict_free_key(d, he);
                    dict_free_val(d, he);
                    zfree(he);
                }
                return DICT_OK;
            }
            prev_he = he;
            he = he->next;
        }
        if (!dict_is_rehashing(d)) {
            break;
        }
    }
    return DICT_ERR;
}

static size_t dict_stats_ht(char *buf, size_t bufsize, const DictHT *ht, int table_id) {
    if (bufsize == 0 || ht->size == 0) {
        return 0;
    }
    unsigned long slots = 0;
    unsigned long max_chain = 0;
    for (unsigned long i = 0; i < ht->size; i++) {
        unsigned long chain = 0;
        for (const DictEntry *he = ht->table[i]; he != NULL; he = he->next) {
            chain++;
        }
        if (chain > 0) {
            slots++;
            if (chain > max_chain) {
                max_chain = chain;
            }
        }
    }

    const double avg_counted = slots > 0 ? (double)ht->used / (double)slots : 0.0;
    const double avg_computed = ht->size > 0 ? (double)ht->used / (double)ht->size : 0.0;

    int written = snprintf(buf, bufsize,
                           "Hash table %d stats (%s):\n"
                           " table size: %lu\n"
                           " number of elements: %lu\n"
                           " different slots: %lu\n"
                           " max chain length: %lu\n"
                           " avg chain length (counted): %.2f\n"
                           " avg chain length (computed): %.2f\n"
                           " Chain length distribution:\n",
                           table_id, table_id == 0 ? "main hash table" : "rehashing target",
                           ht->size, ht->used, slots, max_chain, avg_counted, avg_computed);
    if (written < 0) {
        buf[0] = '\0';
        return 0;
    }
    size_t used = (size_t)written;
    if (used >= bufsize) {
        return bufsize - 1;
    }
    if (max_chain == 0) {
        return used;
    }

    unsigned long *histogram = zcalloc((size_t)(max_chain + 1) * sizeof(unsigned long));
    for (unsigned long i = 0; i < ht->size; i++) {
        unsigned long chain = 0;
        for (const DictEntry *he = ht->table[i]; he != NULL; he = he->next) {
            chain++;
        }
        if (chain > 0) {
            histogram[chain]++;
        }
    }

    for (unsigned long length = 1; length <= max_chain; length++) {
        if (histogram[length] == 0) {
            continue;
        }
        const double pct = slots > 0 ? (double)histogram[length] / (double)slots * 100.0 : 0.0;
        written = snprintf(buf + used, bufsize - used, "   %lu: %lu (%.2f%%)\n", length,
                           histogram[length], pct);
        if (written < 0) {
            break;
        }
        const size_t add = (size_t)written;
        if (add >= bufsize - used) {
            used = bufsize - 1;
            break;
        }
        used += add;
    }
    zfree(histogram);
    return used;
}

Dict *dict_create(DictType *type, void *privdata) {
    Dict *d = zmalloc(sizeof(*d));
    d->type = type;
    d->privdata = privdata;
    d->rehashidx = -1;
    d->iterators = 0;
    dict_ht_reset(&d->ht[0]);
    dict_ht_reset(&d->ht[1]);
    return d;
}

void dict_release(Dict *d) {
    dict_empty(d, NULL);
    zfree(d);
}

void dict_empty(Dict *d, void (*callback)(void *privdata)) {
    dict_ht_clear(d, &d->ht[0], callback);
    dict_ht_clear(d, &d->ht[1], callback);
    d->rehashidx = -1;
}

int dict_expand(Dict *d, unsigned long size) {
    if (dict_is_rehashing(d) || d->ht[0].used > size) {
        return DICT_ERR;
    }
    const unsigned long real_size = dict_next_power(size);
    if (real_size == d->ht[0].size) {
        return DICT_ERR;
    }
    DictHT n;
    n.size = real_size;
    n.sizemask = real_size - 1;
    n.table = (DictEntry **)zcalloc(real_size * sizeof(DictEntry *));
    n.used = 0;
    if (d->ht[0].table == NULL) {
        d->ht[0] = n;
        return DICT_OK;
    }
    d->ht[1] = n;
    d->rehashidx = 0;
    return DICT_OK;
}

int dict_resize(Dict *d) {
    if (s_can_resize == 0 || dict_is_rehashing(d)) {
        return DICT_ERR;
    }
    unsigned long minimal = d->ht[0].used;
    if (minimal < DICT_HT_INITIAL_SIZE) {
        minimal = DICT_HT_INITIAL_SIZE;
    }
    return dict_expand(d, minimal);
}

DictEntry *dict_find(Dict *d, const void *key) {
    if (dict_size(d) == 0) {
        return NULL;
    }
    if (dict_is_rehashing(d)) {
        dict_rehash_step(d);
    }
    const uint64_t h = dict_hash_key(d, key);
    for (int table = 0; table <= 1; table++) {
        const unsigned long idx = h & d->ht[table].sizemask;
        DictEntry *he = d->ht[table].table[idx];
        while (he != NULL) {
            if (key == he->key || dict_compare_keys(d, key, he->key)) {
                return he;
            }
            he = he->next;
        }
        if (!dict_is_rehashing(d)) {
            return NULL;
        }
    }
    return NULL;
}

void *dict_fetch_value(Dict *d, const void *key) {
    DictEntry *he = dict_find(d, key);
    if (he == NULL) {
        return NULL;
    }
    return he->v.val;
}

uint64_t dict_get_hash(Dict *d, const void *key) {
    return dict_hash_key(d, key);
}

DictEntry **dict_find_entry_ref_by_ptr_and_hash(Dict *d, const void *oldptr, uint64_t hash) {
    if (dict_size(d) == 0) {
        return NULL;
    }
    for (int table = 0; table <= 1; table++) {
        const unsigned long idx = hash & d->ht[table].sizemask;
        DictEntry **ref = &d->ht[table].table[idx];
        while (*ref != NULL) {
            if (oldptr == (*ref)->key || dict_compare_keys(d, oldptr, (*ref)->key)) {
                return ref;
            }
            ref = &(*ref)->next;
        }
        if (!dict_is_rehashing(d)) {
            break;
        }
    }
    return NULL;
}

// NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
int dict_add(Dict *d, void *key, void *val) {
    DictEntry *entry = dict_add_raw(d, key, NULL);
    if (entry == NULL) {
        return DICT_ERR;
    }
    dict_set_val(d, entry, val);
    return DICT_OK;
}

DictEntry *dict_add_raw(Dict *d, void *key, DictEntry **existing) {
    if (dict_is_rehashing(d)) {
        dict_rehash_step(d);
    }
    const long index = dict_key_index(d, key, dict_hash_key(d, key), existing);
    if (index == -1) {
        return NULL;
    }
    DictHT *ht = dict_is_rehashing(d) ? &d->ht[1] : &d->ht[0];
    DictEntry *entry = zmalloc(sizeof(*entry));
    entry->next = ht->table[index];
    ht->table[index] = entry;
    ht->used++;
    dict_set_key(d, entry, key);
    return entry;
}

DictEntry *dict_add_or_find(Dict *d, void *key) {
    DictEntry *existing = NULL;
    DictEntry *entry = dict_add_raw(d, key, &existing);
    return entry != NULL ? entry : existing;
}

// NOLINTNEXTLINE(bugprone-easily-swappable-parameters)
int dict_replace(Dict *d, void *key, void *val) {
    DictEntry *existing = NULL;
    DictEntry *entry = dict_add_raw(d, key, &existing);
    if (entry != NULL) {
        dict_set_val(d, entry, val);
        return 1;
    }
    DictEntry auxentry = *existing;
    dict_set_val(d, existing, val);
    dict_free_val(d, &auxentry);
    return 0;
}

int dict_delete(Dict *d, const void *key) {
    return dict_generic_delete(d, key, 0, NULL);
}

DictEntry *dict_unlink(Dict *d, const void *key) {
    DictEntry *deleted = NULL;
    dict_generic_delete(d, key, 1, &deleted);
    return deleted;
}

void dict_free_unlinked_entry(Dict *d, DictEntry *he) {
    if (he == NULL) {
        return;
    }
    dict_free_key(d, he);
    dict_free_val(d, he);
    zfree(he);
}

DictIterator *dict_get_iterator(Dict *d) {
    DictIterator *iter = zmalloc(sizeof(*iter));
    iter->d = d;
    iter->table = 0;
    iter->index = -1;
    iter->safe = 0;
    iter->entry = NULL;
    iter->next_entry = NULL;
    iter->fingerprint = 0;
    return iter;
}

DictIterator *dict_get_safe_iterator(Dict *d) {
    DictIterator *iter = dict_get_iterator(d);
    iter->safe = 1;
    return iter;
}

DictEntry *dict_next(DictIterator *iter) {
    while (1) {
        if (iter->entry == NULL) {
            DictHT *ht = &iter->d->ht[iter->table];
            if (iter->index == -1 && iter->table == 0) {
                if (iter->safe != 0) {
                    iter->d->iterators++;
                } else {
                    iter->fingerprint = dict_fingerprint(iter->d);
                }
            }
            iter->index++;
            if ((unsigned long)iter->index >= ht->size) {
                if (dict_is_rehashing(iter->d) && iter->table == 0) {
                    iter->table++;
                    iter->index = 0;
                    ht = &iter->d->ht[1];
                } else {
                    break;
                }
            }
            iter->entry = ht->table[(unsigned long)iter->index];
        } else {
            iter->entry = iter->next_entry;
        }
        if (iter->entry != NULL) {
            iter->next_entry = iter->entry->next;
            return iter->entry;
        }
    }
    return NULL;
}

void dict_release_iterator(DictIterator *iter) {
    if (!(iter->index == -1 && iter->table == 0)) {
        if (iter->safe != 0) {
            iter->d->iterators--;
        } else {
            assert(iter->fingerprint == dict_fingerprint(iter->d));
        }
    }
    zfree(iter);
}

DictEntry *dict_get_random_key(Dict *d) {
    if (dict_size(d) == 0) {
        return NULL;
    }
    if (dict_is_rehashing(d)) {
        dict_rehash_step(d);
    }
    DictEntry *he = NULL;
    if (dict_is_rehashing(d)) {
        const unsigned long span = dict_slots(d) - (unsigned long)d->rehashidx;
        do {
            const unsigned long h = (unsigned long)d->rehashidx + ((unsigned long)rand() % span);
            if (h >= d->ht[0].size) {
                he = d->ht[1].table[h - d->ht[0].size];
            } else {
                he = d->ht[0].table[h];
            }
        } while (he == NULL);
    } else {
        do {
            const unsigned long h = (unsigned long)rand() & d->ht[0].sizemask;
            he = d->ht[0].table[h];
        } while (he == NULL);
    }

    unsigned long listlen = 0;
    DictEntry *orighe = he;
    while (he != NULL) {
        he = he->next;
        listlen++;
    }
    unsigned long listele = (unsigned long)rand() % listlen;
    he = orighe;
    while (listele > 0) {
        he = he->next;
        listele--;
    }
    return he;
}

unsigned int dict_get_some_keys(Dict *d, DictEntry **des, unsigned int count) {
    if (dict_size(d) < count) {
        count = (unsigned int)dict_size(d);
    }
    unsigned long maxsteps = (unsigned long)count * 10UL;
    for (unsigned int k = 0; k < count; k++) {
        if (dict_is_rehashing(d)) {
            dict_rehash_step(d);
        } else {
            break;
        }
    }

    const unsigned long tables = dict_is_rehashing(d) ? 2UL : 1UL;
    unsigned long maxsizemask = d->ht[0].sizemask;
    if (tables > 1 && maxsizemask < d->ht[1].sizemask) {
        maxsizemask = d->ht[1].sizemask;
    }

    unsigned long i = (unsigned long)rand() & maxsizemask;
    unsigned long emptylen = 0;
    unsigned long stored = 0;
    while (stored < count && maxsteps > 0) {
        maxsteps--;
        for (unsigned long j = 0; j < tables; j++) {
            if (i >= d->ht[j].size) {
                continue;
            }
            DictEntry *he = d->ht[j].table[i];
            if (he == NULL) {
                emptylen++;
                if (emptylen >= 5 && emptylen > count) {
                    i = (unsigned long)rand() & maxsizemask;
                    emptylen = 0;
                }
            } else {
                emptylen = 0;
                while (he != NULL) {
                    des[stored] = he;
                    he = he->next;
                    stored++;
                    if (stored == count) {
                        return (unsigned int)stored;
                    }
                }
            }
        }
        i = (i + 1) & maxsizemask;
    }
    return (unsigned int)stored;
}

unsigned long dict_scan(Dict *d, unsigned long cursor, DictScanFunction fn,
                        DictScanBucketFunction bucketfn, void *privdata) {
    if (dict_size(d) == 0) {
        return 0;
    }
    if (!dict_is_rehashing(d)) {
        DictHT *t0 = &d->ht[0];
        const unsigned long m0 = t0->sizemask;
        if (bucketfn != NULL) {
            bucketfn(privdata, &t0->table[cursor & m0]);
        }
        const DictEntry *de = t0->table[cursor & m0];
        while (de != NULL) {
            const DictEntry *next = de->next;
            fn(privdata, de);
            de = next;
        }
        cursor |= ~m0;
        cursor = dict_reverse_bits(cursor);
        cursor++;
        cursor = dict_reverse_bits(cursor);
    } else {
        DictHT *t0 = &d->ht[0];
        DictHT *t1 = &d->ht[1];
        if (t0->size > t1->size) {
            t0 = &d->ht[1];
            t1 = &d->ht[0];
        }
        const unsigned long m0 = t0->sizemask;
        const unsigned long m1 = t1->sizemask;
        if (bucketfn != NULL) {
            bucketfn(privdata, &t0->table[cursor & m0]);
        }
        const DictEntry *de = t0->table[cursor & m0];
        while (de != NULL) {
            const DictEntry *next = de->next;
            fn(privdata, de);
            de = next;
        }
        do {
            if (bucketfn != NULL) {
                bucketfn(privdata, &t1->table[cursor & m1]);
            }
            de = t1->table[cursor & m1];
            while (de != NULL) {
                const DictEntry *next = de->next;
                fn(privdata, de);
                de = next;
            }
            cursor |= ~m1;
            cursor = dict_reverse_bits(cursor);
            cursor++;
            cursor = dict_reverse_bits(cursor);
        } while ((cursor & (m0 ^ m1)) != 0);
    }
    return cursor;
}

int dict_rehash(Dict *d, int n) {
    int empty_visits = n * 10;
    if (!dict_is_rehashing(d)) {
        return 0;
    }
    while (n > 0 && d->ht[0].used != 0) {
        n--;
        while (d->ht[0].table[(unsigned long)d->rehashidx] == NULL) {
            d->rehashidx++;
            empty_visits--;
            if (empty_visits == 0) {
                return 1;
            }
        }
        DictEntry *de = d->ht[0].table[(unsigned long)d->rehashidx];
        while (de != NULL) {
            DictEntry *next_de = de->next;
            const uint64_t h = dict_hash_key(d, de->key) & d->ht[1].sizemask;
            de->next = d->ht[1].table[h];
            d->ht[1].table[h] = de;
            d->ht[0].used--;
            d->ht[1].used++;
            de = next_de;
        }
        d->ht[0].table[(unsigned long)d->rehashidx] = NULL;
        d->rehashidx++;
    }
    if (d->ht[0].used == 0) {
        zfree((void *)d->ht[0].table);
        d->ht[0] = d->ht[1];
        dict_ht_reset(&d->ht[1]);
        d->rehashidx = -1;
        return 0;
    }
    return 1;
}

int dict_rehash_milliseconds(Dict *d, int ms) {
    const long long start = dict_mstime();
    int rehashes = 0;
    while (dict_rehash(d, 100) != 0) {
        rehashes += 100;
        if (dict_mstime() - start > ms) {
            break;
        }
    }
    return rehashes;
}

void dict_enable_resize(void) {
    s_can_resize = 1;
}

void dict_disable_resize(void) {
    s_can_resize = 0;
}

uint64_t dict_gen_hash_function(const void *key, int len) {
    return siphash((const uint8_t *)key, (size_t)len, dict_get_hash_function_seed());
}

uint64_t dict_gen_case_hash_function(const unsigned char *buf, int len) {
    return siphash_nocase(buf, (size_t)len, dict_get_hash_function_seed());
}

void dict_set_hash_function_seed(uint8_t *seed) {
    memcpy(s_hash_function_seed, seed, sizeof(s_hash_function_seed));
}

uint8_t *dict_get_hash_function_seed(void) {
    return s_hash_function_seed;
}

void dict_get_stats(char *buf, size_t bufsize, Dict *d) {
    if (buf == NULL || bufsize == 0) {
        return;
    }
    buf[0] = '\0';
    size_t used = dict_stats_ht(buf, bufsize, &d->ht[0], 0);
    if (used < bufsize - 1) {
        used += dict_stats_ht(buf + used, bufsize - used, &d->ht[1], 1);
    }
    (void)used;
}
