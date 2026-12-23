#include "memory/zmalloc.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <malloc.h>

static size_t s_used_memory = 0;
static pthread_mutex_t s_used_memory_mutex = PTHREAD_MUTEX_INITIALIZER;

static void zmalloc_default_oom(size_t size) {
    fprintf(stderr, "zmalloc: Out of memory trying to allocate %zu bytes\n", size);
    fflush(stderr);
    abort();
}

static void (*s_zmalloc_oom_handler)(size_t) = zmalloc_default_oom;

static void zmalloc_update_used_memory(long long delta) {
    pthread_mutex_lock(&s_used_memory_mutex);
    if (delta >= 0) {
        s_used_memory += (size_t)delta;
    } else {
        size_t sub = (size_t)(-delta);
        if (s_used_memory >= sub) {
            s_used_memory -= sub;
        } else {
            s_used_memory = 0;
        }
    }
    pthread_mutex_unlock(&s_used_memory_mutex);
}

static size_t zmalloc_usable_size(const void *ptr) {
    return malloc_usable_size((void *)ptr);
}

void *zmalloc(size_t size) {
    void *ptr = malloc(size);
    if (ptr == NULL && size == 0) {
        ptr = malloc(1);
    }
    if (ptr == NULL) {
        s_zmalloc_oom_handler(size);
        return NULL;
    }
    zmalloc_update_used_memory((long long)zmalloc_usable_size(ptr));
    return ptr;
}

void *zcalloc(size_t size) {
    void *ptr = calloc(1, size);
    if (ptr == NULL && size == 0) {
        ptr = calloc(1, 1);
    }
    if (ptr == NULL) {
        s_zmalloc_oom_handler(size);
        return NULL;
    }
    zmalloc_update_used_memory((long long)zmalloc_usable_size(ptr));
    return ptr;
}

void *zrealloc(void *ptr, size_t size) {
    size_t oldsize;
    void *newptr;

    if (ptr == NULL) {
        return zmalloc(size);
    }
    if (size == 0) {
        zfree(ptr);
        return zmalloc(0);
    }
    oldsize = zmalloc_usable_size(ptr);
    newptr = realloc(ptr, size);
    if (newptr == NULL) {
        s_zmalloc_oom_handler(size);
        return NULL;
    }
    zmalloc_update_used_memory((long long)zmalloc_usable_size(newptr) - (long long)oldsize);
    return newptr;
}

void zfree(void *ptr) {
    size_t oldsize;

    if (ptr == NULL) {
        return;
    }
    oldsize = zmalloc_usable_size(ptr);
    zmalloc_update_used_memory(-((long long)oldsize));
    free(ptr);
}

size_t zmalloc_size(void *ptr) {
    if (ptr == NULL) {
        return 0;
    }
    return zmalloc_usable_size(ptr);
}

char *zstrdup(const char *s) {
    size_t len;
    char *p;

    if (s == NULL) {
        return NULL;
    }
    len = strlen(s) + 1;
    p = zmalloc(len);
    memcpy(p, s, len);
    return p;
}

size_t zmalloc_used_memory(void) {
    size_t um;

    pthread_mutex_lock(&s_used_memory_mutex);
    um = s_used_memory;
    pthread_mutex_unlock(&s_used_memory_mutex);
    return um;
}

void zmalloc_set_oom_handler(void (*oom_handler)(size_t)) {
    s_zmalloc_oom_handler = oom_handler;
}
