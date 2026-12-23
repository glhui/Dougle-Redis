#include "memory/zmalloc.h"

#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

enum ProbeConfig {
    PROBE_ROUNDS = 3000,
    PROBE_THREADS = 2,
    PROBE_THREAD_ROUNDS = 600,
    PROBE_OOM_EXIT = 42
};

static int s_oom_fd = -1;

static unsigned int rng_next(unsigned int *state) {
    *state = *state * 1103515245u + 12345u;
    return (*state >> 16u) & 0x7fffffffu;
}

static int check_usable(const void *ptr, const size_t usable, unsigned char pat) {
    const unsigned char *b = (const unsigned char *)ptr;
    size_t j;
    for (j = 0; j < usable; j++) {
        if (b[j] != pat) {
            fprintf(stderr, "FAIL: sanitizer probe usable mismatch at %zu\n", j);
            return 1;
        }
    }
    return 0;
}

static int fill_usable(void *ptr, const size_t usable, unsigned char pat) {
    unsigned char *b = (unsigned char *)ptr;
    size_t j;
    for (j = 0; j < usable; j++)
        b[j] = pat;
    return 0;
}

struct ProbeBlock {
    void *ptr;
    size_t usable;
    unsigned char pat;
};

static int probe_serial(unsigned int seed) {
    size_t before = zmalloc_used_memory();
    size_t expected = before;
    struct ProbeBlock live[64];
    size_t count = 0;
    unsigned int state = seed;
    int round;

    for (round = 0; round < PROBE_ROUNDS; round++) {
        unsigned int op = rng_next(&state) % 4u;
        if ((op == 0u || count == 0) && count < 64) {
            size_t size = (size_t)(rng_next(&state) % 4096u) + 1u;
            unsigned char pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p = zmalloc(size);
            size_t usable;
            if (p == NULL)
                return 1;
            usable = zmalloc_size(p);
            if (usable < size)
                return 1;
            fill_usable(p, usable, pat);
            live[count].ptr = p;
            live[count].usable = usable;
            live[count].pat = pat;
            count++;
            expected += usable;
        } else if (op == 1u && count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct ProbeBlock blk = live[idx];
            if (check_usable(blk.ptr, blk.usable, blk.pat))
                return 1;
            live[idx] = live[count - 1];
            count--;
            expected -= blk.usable;
            zfree(blk.ptr);
        } else if (op == 2u && count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct ProbeBlock blk = live[idx];
            size_t new_size = (size_t)(rng_next(&state) % 8192u) + 1u;
            size_t keep = blk.usable < new_size ? blk.usable : new_size;
            unsigned char new_pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p2;
            size_t new_usable;
            if (check_usable(blk.ptr, blk.usable, blk.pat))
                return 1;
            expected -= blk.usable;
            p2 = zrealloc(blk.ptr, new_size);
            if (p2 == NULL)
                return 1;
            new_usable = zmalloc_size(p2);
            if (new_usable < new_size)
                return 1;
            if (check_usable(p2, keep, blk.pat))
                return 1;
            fill_usable(p2, new_usable, new_pat);
            live[idx].ptr = p2;
            live[idx].usable = new_usable;
            live[idx].pat = new_pat;
            expected += new_usable;
        } else {
            size_t n = (size_t)(rng_next(&state) % 2048u) + 1u;
            size_t j;
            char *src = (char *)malloc(n + 1);
            char *dup;
            void *z = zcalloc(n);
            size_t zusable;
            if (src == NULL || z == NULL) {
                free(src);
                return 1;
            }
            for (j = 0; j < n; j++)
                src[j] = (char)('a' + (rng_next(&state) % 23u));
            src[n] = '\0';
            dup = zstrdup(src);
            if (dup == NULL || strcmp(dup, src) != 0) {
                free(src);
                zfree(z);
                zfree(dup);
                return 1;
            }
            zusable = zmalloc_size(z);
            if (zusable < n || check_usable(z, zusable, 0)) {
                free(src);
                zfree(z);
                zfree(dup);
                return 1;
            }
            zfree(z);
            zfree(dup);
            free(src);
        }
        if (zmalloc_used_memory() != expected)
            return 1;
    }

    while (count > 0) {
        count--;
        if (check_usable(live[count].ptr, live[count].usable, live[count].pat))
            return 1;
        expected -= live[count].usable;
        zfree(live[count].ptr);
    }
    return zmalloc_used_memory() == before ? 0 : 1;
}

struct ProbeThreadArg {
    unsigned int seed;
    int failed;
};

static void *probe_thread(void *arg) {
    struct ProbeThreadArg *ta = (struct ProbeThreadArg *)arg;
    unsigned int state = ta->seed;
    struct ProbeBlock live[32];
    size_t count = 0;
    int round;

    for (round = 0; round < PROBE_THREAD_ROUNDS && !ta->failed; round++) {
        unsigned int op = rng_next(&state) % 2u;
        if ((op == 0u || count == 0) && count < 32) {
            size_t size = (size_t)(rng_next(&state) % 2048u) + 1u;
            unsigned char pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p = zmalloc(size);
            size_t usable;
            if (p == NULL) {
                ta->failed = 1;
                break;
            }
            usable = zmalloc_size(p);
            if (usable < size) {
                ta->failed = 1;
                break;
            }
            fill_usable(p, usable, pat);
            live[count].ptr = p;
            live[count].usable = usable;
            live[count].pat = pat;
            count++;
        } else if (count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct ProbeBlock blk = live[idx];
            if (check_usable(blk.ptr, blk.usable, blk.pat)) {
                ta->failed = 1;
                break;
            }
            live[idx] = live[count - 1];
            count--;
            zfree(blk.ptr);
        }
    }

    while (count > 0) {
        count--;
        if (check_usable(live[count].ptr, live[count].usable, live[count].pat))
            ta->failed = 1;
        zfree(live[count].ptr);
    }
    return NULL;
}

static int probe_threaded(unsigned int seed) {
    pthread_t threads[PROBE_THREADS];
    struct ProbeThreadArg args[PROBE_THREADS];
    size_t before = zmalloc_used_memory();
    int i;
    int failed = 0;

    for (i = 0; i < PROBE_THREADS; i++) {
        args[i].seed = seed + (unsigned int)(i + 1) * 2654435761u;
        args[i].failed = 0;
        if (pthread_create(&threads[i], NULL, probe_thread, &args[i]) != 0)
            return 1;
    }
    for (i = 0; i < PROBE_THREADS; i++)
        pthread_join(threads[i], NULL);
    for (i = 0; i < PROBE_THREADS; i++)
        if (args[i].failed)
            failed = 1;
    if (failed)
        return 1;
    return zmalloc_used_memory() == before ? 0 : 1;
}

static int probe_oob(void) {
    unsigned char *b = (unsigned char *)zmalloc(16);
    size_t usable;
    if (b == NULL)
        return 0;
    usable = zmalloc_size(b);
    *(b + usable) = 0x5a;
    zfree(b);
    return 0;
}

static void probe_oom_handler(size_t size) {
    ssize_t n = write(s_oom_fd, &size, sizeof(size));
    if (n < 0)
        _exit(1);
    _exit(PROBE_OOM_EXIT);
}

static int probe_oom(void) {
    int fds[2];
    pid_t pid;
    size_t reported = 0;
    int status = 0;
    ssize_t n;

    if (pipe(fds) != 0)
        return 1;
    pid = fork();
    if (pid < 0) {
        close(fds[0]);
        close(fds[1]);
        return 1;
    }
    if (pid == 0) {
        alarm(10);
        close(fds[0]);
        s_oom_fd = fds[1];
        zmalloc_set_oom_handler(probe_oom_handler);
        (void)zmalloc((size_t)-1);
        _exit(0);
    }
    close(fds[1]);
    n = read(fds[0], &reported, sizeof(reported));
    close(fds[0]);
    waitpid(pid, &status, 0);
    return n == (ssize_t)sizeof(reported) && WIFEXITED(status) &&
                   WEXITSTATUS(status) == PROBE_OOM_EXIT && reported == (size_t)-1
               ? 0
               : 1;
}

int main(int argc, char **argv) {
    unsigned int seed;
    if (argc < 2)
        return 1;
    if (strcmp(argv[1], "--oob-probe") == 0)
        return probe_oob();
    if (strcmp(argv[1], "--oom-probe") == 0)
        return probe_oom();
    seed = (unsigned int)strtoul(argv[1], NULL, 10);
    if (probe_serial(seed))
        return 1;
    if (probe_threaded(seed + 1u))
        return 1;
    printf("PASS sanitizer probe (seed=%u)\n", seed);
    return 0;
}
