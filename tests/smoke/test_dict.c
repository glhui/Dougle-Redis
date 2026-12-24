#include "ds/dict.h"
#include "memory/zmalloc.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

enum SmokeConfig { KEY_COUNT = 12, LIVE_KEYS = 10, EXPAND_SIZE = 128, SCAN_LIMIT = 10000 };

struct ScanState {
    unsigned long entries;
    unsigned long buckets;
};

static int fail(const char *detail) {
    fprintf(stderr, "FAIL: dict smoke: %s\n", detail);
    return 1;
}

static uint64_t hash_key(const void *key) {
    uintptr_t v = (uintptr_t)key;
    return (uint64_t)v * 11400714819323198485ull;
}

static void scan_entry_cb(void *privdata, const DictEntry *entry) {
    struct ScanState *state = (struct ScanState *)privdata;
    (void)entry;
    state->entries++;
}

static void scan_bucket_cb(void *privdata, DictEntry **bucketref) {
    struct ScanState *state = (struct ScanState *)privdata;
    (void)bucketref;
    state->buckets++;
}

static int check_remaining_keys(Dict *d, int *keys, int *vals) {
    int i;
    for (i = 0; i < KEY_COUNT; i++) {
        if (i == 1 || i == 2 || i >= LIVE_KEYS)
            continue;
        int expected = i;
        if (i == 0)
            expected = 10;
        if (i == 10)
            expected = 11;
        if (dict_fetch_value(d, &keys[i]) != &vals[expected])
            return fail("stored value mismatch");
    }
    return 0;
}

int main(void) {
    size_t baseline = zmalloc_used_memory();
    DictType type = {hash_key, NULL, NULL, NULL, NULL, NULL};
    int keys[KEY_COUNT];
    int vals[KEY_COUNT];
    DictEntry *some[3];
    unsigned long remaining;
    int i;

    for (i = 0; i < KEY_COUNT; i++) {
        keys[i] = i + 1;
        vals[i] = 100 + i;
    }

    Dict *d = dict_create(&type, NULL);
    if (d == NULL)
        return fail("dict_create returned NULL");
    if (dict_size(d) != 0 || dict_slots(d) != 0 || dict_is_rehashing(d))
        return fail("fresh dict state");
    if (dict_find(d, &keys[0]) != NULL || dict_fetch_value(d, &keys[0]) != NULL)
        return fail("empty lookup");

    for (i = 0; i < LIVE_KEYS; i++) {
        if (dict_add(d, &keys[i], &vals[i]) != DICT_OK)
            return fail("dict_add failed");
    }
    if (dict_add(d, &keys[0], &vals[0]) != DICT_ERR)
        return fail("duplicate dict_add did not fail");
    if (dict_size(d) != LIVE_KEYS)
        return fail("unexpected dict size after adds");

    for (i = 0; i < LIVE_KEYS; i++) {
        DictEntry *entry = dict_find(d, &keys[i]);
        if (entry == NULL)
            return fail("dict_find missed key");
        if (dict_get_key(entry) != &keys[i] || dict_get_val(entry) != &vals[i])
            return fail("entry payload mismatch");
        if (dict_get_hash(d, &keys[i]) != hash_key(&keys[i]))
            return fail("dict_get_hash mismatch");
    }

    if (dict_replace(d, &keys[0], &vals[10]) != 0)
        return fail("replace existing returned new");
    if (dict_replace(d, &keys[10], &vals[11]) != 1)
        return fail("replace new did not return inserted");
    if (dict_fetch_value(d, &keys[0]) != &vals[10])
        return fail("replace value mismatch");
    if (dict_delete(d, &keys[1]) != 0 || dict_delete(d, &keys[1]) != 1)
        return fail("delete result mismatch");
    DictEntry *unlinked = dict_unlink(d, &keys[2]);
    if (unlinked == NULL || dict_find(d, &keys[2]) != NULL)
        return fail("unlink did not remove key");
    dict_free_unlinked_entry(d, unlinked);
    if (dict_size(d) != 9)
        return fail("unexpected dict size after deletes");
    if (check_remaining_keys(d, keys, vals))
        return 1;

    if (dict_expand(d, EXPAND_SIZE) != DICT_OK)
        return fail("dict_expand failed");
    for (i = 0; i < 1000 && dict_is_rehashing(d); i++)
        (void)dict_rehash(d, 100);
    if (dict_is_rehashing(d) || dict_slots(d) != EXPAND_SIZE)
        return fail("rehash did not complete");
    if (check_remaining_keys(d, keys, vals))
        return 1;

    remaining = 0;
    DictIterator *iter = dict_get_safe_iterator(d);
    if (iter == NULL)
        return fail("safe iterator allocation failed");
    while (dict_next(iter) != NULL)
        remaining++;
    dict_release_iterator(iter);
    if (remaining != dict_size(d))
        return fail("iterator count mismatch");

    DictEntry *random = dict_get_random_key(d);
    if (random == NULL || dict_find(d, dict_get_key(random)) == NULL)
        return fail("random key invalid");
    unsigned int some_count = dict_get_some_keys(d, some, 3);
    if (some_count > 3)
        return fail("some keys count overflow");
    for (i = 0; (unsigned int)i < some_count; i++) {
        if (some[i] == NULL || dict_find(d, dict_get_key(some[i])) == NULL)
            return fail("some keys entry invalid");
    }

    struct ScanState state = {0, 0};
    unsigned long cursor = 0;
    for (i = 0; i < SCAN_LIMIT; i++) {
        cursor = dict_scan(d, cursor, scan_entry_cb, scan_bucket_cb, &state);
        if (cursor == 0)
            break;
    }
    if (cursor != 0 || state.entries != dict_size(d) || state.buckets == 0)
        return fail("scan coverage mismatch");

    char stats[4096];
    memset(stats, 0, sizeof(stats));
    dict_get_stats(stats, sizeof(stats), d);
    if (strstr(stats, "Hash table 0 stats") == NULL)
        return fail("stats output missing header");

    uint8_t saved_seed[16];
    uint8_t new_seed[16];
    uint8_t *seed_ptr = dict_get_hash_function_seed();
    if (seed_ptr == NULL)
        return fail("hash seed pointer is NULL");
    memcpy(saved_seed, seed_ptr, sizeof(saved_seed));
    for (i = 0; i < 16; i++)
        new_seed[i] = (uint8_t)(i + 1);
    dict_set_hash_function_seed(new_seed);
    uint64_t lower_hash = dict_gen_hash_function("hello", 5);
    if (lower_hash != dict_gen_hash_function("hello", 5))
        return fail("hash function not deterministic");
    if (dict_gen_case_hash_function((const unsigned char *)"HeLLo", 5) != lower_hash)
        return fail("case hash mismatch");
    if (dict_gen_hash_function("HeLLo", 5) == lower_hash)
        return fail("case-sensitive hash collision");
    dict_set_hash_function_seed(saved_seed);

    dict_release(d);
    if (zmalloc_used_memory() != baseline)
        return fail("dict memory accounting leak");
    printf("PASS dict smoke\n");
    return 0;
}
