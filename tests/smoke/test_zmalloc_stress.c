#include "memory/zmalloc.h"

#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum StressConfig {
    SINGLE_ROUNDS = 4000,
    THREAD_COUNT = 4,
    SERIAL_ROUNDS = 800,
    CONTENTION_ROUNDS = 1200,
    MAX_LIVE_BLOCKS = 128,
    OOM_EXIT_CODE = 42
};

static pthread_mutex_t s_gate_mutex = PTHREAD_MUTEX_INITIALIZER;
static size_t s_expected_delta = 0;
static int s_oom_fd = -1;
static size_t s_oom_size = 0;
static int s_oom_calls = 0;
static jmp_buf s_oom_jmp;

static unsigned int rng_next(unsigned int *state) {
    *state = *state * 1103515245u + 12345u;
    return (*state >> 16u) & 0x7fffffffu;
}

static int check_memory(const char *ctx, size_t expected) {
    size_t got = zmalloc_used_memory();
    if (got != expected) {
        fprintf(stderr, "FAIL: %s: used_memory=%zu expected=%zu\n", ctx, got, expected);
        return 1;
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

static int verify_usable(const void *ptr, const size_t usable, unsigned char pat, const char *ctx) {
    const unsigned char *b = (const unsigned char *)ptr;
    size_t j;
    for (j = 0; j < usable; j++) {
        if (b[j] != pat) {
            fprintf(stderr, "FAIL: %s at offset %zu\n", ctx, j);
            return 1;
        }
    }
    return 0;
}

struct Block {
    void *ptr;
    size_t size;
    size_t usable;
    unsigned char pat;
};

static int stress_random_alloc_free(unsigned int seed) {
    size_t before = zmalloc_used_memory();
    size_t expected = before;
    struct Block *blocks;
    size_t cap = MAX_LIVE_BLOCKS;
    size_t count = 0;
    size_t i;
    int round;
    unsigned int state = seed;

    blocks = (struct Block *)malloc(cap * sizeof(*blocks));
    if (blocks == NULL) {
        fprintf(stderr, "FAIL: harness malloc\n");
        return 1;
    }

    for (round = 0; round < SINGLE_ROUNDS; round++) {
        unsigned int op = rng_next(&state) % 3u;
        if ((op == 0u || count == 0) && count < cap) {
            size_t size = (size_t)(rng_next(&state) % 4096u) + 1u;
            unsigned char pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p = zmalloc(size);
            size_t usable;
            if (p == NULL) {
                fprintf(stderr, "FAIL: zmalloc returned NULL\n");
                free(blocks);
                return 1;
            }
            usable = zmalloc_size(p);
            if (usable < size) {
                fprintf(stderr, "FAIL: zmalloc_size < requested\n");
                free(blocks);
                return 1;
            }
            fill_usable(p, usable, pat);
            blocks[count].ptr = p;
            blocks[count].size = size;
            blocks[count].usable = usable;
            blocks[count].pat = pat;
            count++;
            expected += usable;
            if (check_memory("after zmalloc", expected)) {
                free(blocks);
                return 1;
            }
        } else if (op == 1u && count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct Block blk = blocks[idx];
            if (verify_usable(blk.ptr, blk.usable, blk.pat, "usable bytes before zfree")) {
                free(blocks);
                return 1;
            }
            blocks[idx] = blocks[count - 1];
            count--;
            expected -= blk.usable;
            zfree(blk.ptr);
            if (check_memory("after zfree", expected)) {
                free(blocks);
                return 1;
            }
        } else if (count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct Block blk = blocks[idx];
            size_t new_size = (size_t)(rng_next(&state) % 8192u) + 1u;
            size_t keep = blk.size < new_size ? blk.size : new_size;
            unsigned char new_pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p2;
            size_t new_usable;
            if (verify_usable(blk.ptr, blk.usable, blk.pat, "usable bytes before zrealloc")) {
                free(blocks);
                return 1;
            }
            expected -= blk.usable;
            p2 = zrealloc(blk.ptr, new_size);
            if (p2 == NULL) {
                fprintf(stderr, "FAIL: zrealloc returned NULL\n");
                free(blocks);
                return 1;
            }
            new_usable = zmalloc_size(p2);
            if (new_usable < new_size) {
                fprintf(stderr, "FAIL: zmalloc_size < requested after zrealloc\n");
                free(blocks);
                return 1;
            }
            if (verify_usable(p2, keep, blk.pat, "zrealloc preserved prefix")) {
                free(blocks);
                return 1;
            }
            fill_usable(p2, new_usable, new_pat);
            blocks[idx].ptr = p2;
            blocks[idx].size = new_size;
            blocks[idx].usable = new_usable;
            blocks[idx].pat = new_pat;
            expected += new_usable;
            if (check_memory("after zrealloc", expected)) {
                free(blocks);
                return 1;
            }
        }

        if (count == cap) {
            struct Block *nb;
            size_t ncap = cap * 2;
            nb = (struct Block *)realloc(blocks, ncap * sizeof(*blocks));
            if (nb == NULL) {
                fprintf(stderr, "FAIL: harness realloc\n");
                free(blocks);
                return 1;
            }
            blocks = nb;
            cap = ncap;
        }
    }

    for (i = 0; i < count; i++) {
        if (verify_usable(blocks[i].ptr, blocks[i].usable, blocks[i].pat, "final usable bytes")) {
            free(blocks);
            return 1;
        }
        expected -= blocks[i].usable;
        zfree(blocks[i].ptr);
    }
    free(blocks);

    if (check_memory("after freeing all", before))
        return 1;
    if (expected != before) {
        fprintf(stderr, "FAIL: expected accounting drift\n");
        return 1;
    }
    return 0;
}

static int stress_random_zcalloc_zstrdup(unsigned int seed) {
    size_t before = zmalloc_used_memory();
    unsigned int state = seed;
    size_t i;

    for (i = 0; i < 500; i++) {
        size_t n = (size_t)(rng_next(&state) % 2048u) + 1u;
        void *p = zcalloc(n);
        size_t usable;
        if (p == NULL) {
            fprintf(stderr, "FAIL: zcalloc returned NULL\n");
            return 1;
        }
        usable = zmalloc_size(p);
        if (usable < n || verify_usable(p, usable, 0, "zcalloc usable not zeroed")) {
            zfree(p);
            return 1;
        }
        zfree(p);
        if (zmalloc_used_memory() != before) {
            fprintf(stderr, "FAIL: used_memory not restored after zcalloc\n");
            return 1;
        }
    }

    for (i = 0; i < 200; i++) {
        size_t n = (size_t)(rng_next(&state) % 1024u);
        size_t j;
        char *src = (char *)malloc(n + 1);
        char *dup;
        if (src == NULL) {
            fprintf(stderr, "FAIL: harness malloc\n");
            return 1;
        }
        for (j = 0; j < n; j++)
            src[j] = (char)('a' + (rng_next(&state) % 23u));
        src[n] = '\0';
        dup = zstrdup(src);
        if (dup == NULL) {
            fprintf(stderr, "FAIL: zstrdup returned NULL\n");
            free(src);
            return 1;
        }
        if (strcmp(dup, src) != 0 || zmalloc_size(dup) < n + 1) {
            fprintf(stderr, "FAIL: zstrdup mismatch\n");
            zfree(dup);
            free(src);
            return 1;
        }
        zfree(dup);
        free(src);
        if (zmalloc_used_memory() != before) {
            fprintf(stderr, "FAIL: used_memory not restored after zstrdup\n");
            return 1;
        }
    }

    if (zstrdup(NULL) != NULL) {
        fprintf(stderr, "FAIL: zstrdup(NULL) should return NULL\n");
        return 1;
    }
    return 0;
}

struct ThreadArg {
    unsigned int seed;
    size_t base_memory;
    pthread_mutex_t *gate;
    struct Block *live;
    size_t live_count;
    int failed;
};

static void *thread_serialized(void *arg) {
    struct ThreadArg *ta = (struct ThreadArg *)arg;
    unsigned int state = ta->seed;
    struct Block blocks[MAX_LIVE_BLOCKS];
    size_t count = 0;
    int round;

    for (round = 0; round < SERIAL_ROUNDS && !ta->failed; round++) {
        unsigned int op = rng_next(&state) % 3u;
        pthread_mutex_lock(ta->gate);
        if ((op == 0u || count == 0) && count < MAX_LIVE_BLOCKS) {
            size_t size = (size_t)(rng_next(&state) % 2048u) + 1u;
            unsigned char pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p = zmalloc(size);
            size_t usable;
            if (p == NULL) {
                fprintf(stderr, "FAIL: threaded zmalloc returned NULL\n");
                ta->failed = 1;
            } else {
                usable = zmalloc_size(p);
                if (usable < size) {
                    fprintf(stderr, "FAIL: threaded zmalloc_size < requested\n");
                    ta->failed = 1;
                } else {
                    fill_usable(p, usable, pat);
                    blocks[count].ptr = p;
                    blocks[count].size = size;
                    blocks[count].usable = usable;
                    blocks[count].pat = pat;
                    count++;
                    s_expected_delta += usable;
                    if (check_memory("threaded after zmalloc", ta->base_memory + s_expected_delta))
                        ta->failed = 1;
                }
            }
        } else if (op == 1u && count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct Block blk = blocks[idx];
            if (verify_usable(blk.ptr, blk.usable, blk.pat, "threaded usable before zfree"))
                ta->failed = 1;
            blocks[idx] = blocks[count - 1];
            count--;
            s_expected_delta -= blk.usable;
            zfree(blk.ptr);
            if (check_memory("threaded after zfree", ta->base_memory + s_expected_delta))
                ta->failed = 1;
        } else if (count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct Block blk = blocks[idx];
            size_t new_size = (size_t)(rng_next(&state) % 4096u) + 1u;
            size_t keep = blk.size < new_size ? blk.size : new_size;
            unsigned char new_pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p2;
            size_t new_usable;
            if (verify_usable(blk.ptr, blk.usable, blk.pat, "threaded usable before zrealloc")) {
                ta->failed = 1;
            } else {
                s_expected_delta -= blk.usable;
                p2 = zrealloc(blk.ptr, new_size);
                if (p2 == NULL) {
                    fprintf(stderr, "FAIL: threaded zrealloc returned NULL\n");
                    ta->failed = 1;
                } else {
                    new_usable = zmalloc_size(p2);
                    if (new_usable < new_size ||
                        verify_usable(p2, keep, blk.pat, "threaded zrealloc prefix")) {
                        fprintf(stderr, "FAIL: threaded zrealloc contract\n");
                        ta->failed = 1;
                    } else {
                        fill_usable(p2, new_usable, new_pat);
                        blocks[idx].ptr = p2;
                        blocks[idx].size = new_size;
                        blocks[idx].usable = new_usable;
                        blocks[idx].pat = new_pat;
                        s_expected_delta += new_usable;
                        if (check_memory("threaded after zrealloc",
                                         ta->base_memory + s_expected_delta))
                            ta->failed = 1;
                    }
                }
            }
        }
        pthread_mutex_unlock(ta->gate);
    }

    pthread_mutex_lock(ta->gate);
    while (count > 0) {
        count--;
        s_expected_delta -= blocks[count].usable;
        zfree(blocks[count].ptr);
    }
    pthread_mutex_unlock(ta->gate);
    return NULL;
}

static void *thread_contention(void *arg) {
    struct ThreadArg *ta = (struct ThreadArg *)arg;
    unsigned int state = ta->seed;
    struct Block blocks[MAX_LIVE_BLOCKS];
    size_t count = 0;
    int round;

    for (round = 0; round < CONTENTION_ROUNDS && !ta->failed; round++) {
        unsigned int op = rng_next(&state) % 4u;
        if ((op == 0u || count == 0) && count < MAX_LIVE_BLOCKS) {
            size_t size = (size_t)(rng_next(&state) % 2048u) + 1u;
            unsigned char pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p = zmalloc(size);
            size_t usable;
            if (p == NULL) {
                fprintf(stderr, "FAIL: contention zmalloc returned NULL\n");
                ta->failed = 1;
                break;
            }
            usable = zmalloc_size(p);
            if (usable < size) {
                fprintf(stderr, "FAIL: contention zmalloc_size < requested\n");
                ta->failed = 1;
                break;
            }
            fill_usable(p, usable, pat);
            blocks[count].ptr = p;
            blocks[count].size = size;
            blocks[count].usable = usable;
            blocks[count].pat = pat;
            count++;
        } else if (op == 1u && count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct Block blk = blocks[idx];
            if (verify_usable(blk.ptr, blk.usable, blk.pat, "contention usable before zfree")) {
                ta->failed = 1;
                break;
            }
            blocks[idx] = blocks[count - 1];
            count--;
            zfree(blk.ptr);
        } else if (op == 2u && count > 0) {
            size_t idx = (size_t)(rng_next(&state) % (unsigned int)count);
            struct Block blk = blocks[idx];
            size_t new_size = (size_t)(rng_next(&state) % 4096u) + 1u;
            size_t keep = blk.size < new_size ? blk.size : new_size;
            unsigned char new_pat = (unsigned char)(rng_next(&state) & 0xffu);
            void *p2;
            size_t new_usable;
            if (verify_usable(blk.ptr, blk.usable, blk.pat, "contention usable before zrealloc")) {
                ta->failed = 1;
                break;
            }
            p2 = zrealloc(blk.ptr, new_size);
            if (p2 == NULL) {
                fprintf(stderr, "FAIL: contention zrealloc returned NULL\n");
                ta->failed = 1;
                break;
            }
            new_usable = zmalloc_size(p2);
            if (new_usable < new_size ||
                verify_usable(p2, keep, blk.pat, "contention zrealloc prefix")) {
                fprintf(stderr, "FAIL: contention zrealloc contract\n");
                ta->failed = 1;
                break;
            }
            fill_usable(p2, new_usable, new_pat);
            blocks[idx].ptr = p2;
            blocks[idx].size = new_size;
            blocks[idx].usable = new_usable;
            blocks[idx].pat = new_pat;
        } else {
            size_t n = (size_t)(rng_next(&state) % 1024u) + 1u;
            void *p = zcalloc(n);
            size_t usable;
            if (p == NULL) {
                fprintf(stderr, "FAIL: contention zcalloc returned NULL\n");
                ta->failed = 1;
                break;
            }
            usable = zmalloc_size(p);
            if (usable < n || verify_usable(p, usable, 0, "contention zcalloc zeroed")) {
                zfree(p);
                ta->failed = 1;
                break;
            }
            if (count == MAX_LIVE_BLOCKS) {
                zfree(p);
            } else {
                blocks[count].ptr = p;
                blocks[count].size = n;
                blocks[count].usable = usable;
                blocks[count].pat = 0;
                count++;
            }
        }
    }

    ta->live = (struct Block *)malloc(MAX_LIVE_BLOCKS * sizeof(*blocks));
    if (ta->live == NULL) {
        fprintf(stderr, "FAIL: harness malloc for live list\n");
        ta->failed = 1;
        return NULL;
    }
    memcpy(ta->live, blocks, count * sizeof(*blocks));
    ta->live_count = count;
    return NULL;
}

static int stress_multithread(unsigned int seed) {
    pthread_t threads[THREAD_COUNT];
    struct ThreadArg args[THREAD_COUNT];
    size_t baseline;
    size_t total_live = 0;
    int i;
    int j;
    int failed = 0;

    baseline = zmalloc_used_memory();
    s_expected_delta = 0;

    for (i = 0; i < THREAD_COUNT; i++) {
        args[i].seed = seed + (unsigned int)(i + 1) * 2654435761u;
        args[i].base_memory = baseline;
        args[i].gate = &s_gate_mutex;
        args[i].live = NULL;
        args[i].live_count = 0;
        args[i].failed = 0;
        if (pthread_create(&threads[i], NULL, thread_serialized, &args[i]) != 0) {
            fprintf(stderr, "FAIL: pthread_create serialized\n");
            return 1;
        }
    }
    for (i = 0; i < THREAD_COUNT; i++)
        pthread_join(threads[i], NULL);
    for (i = 0; i < THREAD_COUNT; i++)
        if (args[i].failed)
            failed = 1;
    if (failed || check_memory("threaded serialized final", baseline) || s_expected_delta != 0)
        return 1;

    for (i = 0; i < THREAD_COUNT; i++) {
        args[i].seed = seed + (unsigned int)(i + 7) * 2246822519u;
        args[i].live = NULL;
        args[i].live_count = 0;
        args[i].failed = 0;
        if (pthread_create(&threads[i], NULL, thread_contention, &args[i]) != 0) {
            fprintf(stderr, "FAIL: pthread_create contention\n");
            return 1;
        }
    }
    for (i = 0; i < THREAD_COUNT; i++)
        pthread_join(threads[i], NULL);
    for (i = 0; i < THREAD_COUNT; i++)
        if (args[i].failed)
            failed = 1;

    for (i = 0; i < THREAD_COUNT; i++) {
        if (args[i].live == NULL)
            continue;
        for (j = 0; j < (int)args[i].live_count; j++) {
            total_live += args[i].live[j].usable;
            if (verify_usable(args[i].live[j].ptr, args[i].live[j].usable, args[i].live[j].pat,
                              "contention final usable")) {
                failed = 1;
            }
        }
    }
    if (failed)
        return 1;
    if (check_memory("threaded contention final", baseline + total_live))
        return 1;

    for (i = 0; i < THREAD_COUNT; i++) {
        if (args[i].live == NULL)
            continue;
        for (j = 0; j < (int)args[i].live_count; j++)
            zfree(args[i].live[j].ptr);
        free(args[i].live);
    }
    return check_memory("threaded contention after free", baseline);
}

static void oom_pipe_handler(size_t size) {
    ssize_t n = write(s_oom_fd, &size, sizeof(size));
    if (n < 0)
        _exit(1);
    _exit(OOM_EXIT_CODE);
}

static void oom_longjmp_handler(size_t size) {
    s_oom_size = size;
    s_oom_calls++;
    longjmp(s_oom_jmp, 1);
}

static void trigger_zmalloc(size_t size) {
    (void)zmalloc(size);
}

static void trigger_zcalloc(size_t size) {
    (void)zcalloc(size);
}

static int check_oom_pipe(void (*trigger)(size_t)) {
    int fds[2];
    pid_t pid;
    size_t reported = 0;
    int status = 0;
    ssize_t n;

    if (pipe(fds) != 0) {
        fprintf(stderr, "FAIL: pipe\n");
        return 1;
    }
    pid = fork();
    if (pid < 0) {
        fprintf(stderr, "FAIL: fork\n");
        close(fds[0]);
        close(fds[1]);
        return 1;
    }
    if (pid == 0) {
        alarm(10);
        close(fds[0]);
        s_oom_fd = fds[1];
        zmalloc_set_oom_handler(oom_pipe_handler);
        trigger((size_t)-1);
        _exit(0);
    }
    close(fds[1]);
    n = read(fds[0], &reported, sizeof(reported));
    close(fds[0]);
    waitpid(pid, &status, 0);
    if (n != (ssize_t)sizeof(reported) || !WIFEXITED(status) ||
        WEXITSTATUS(status) != OOM_EXIT_CODE || reported != (size_t)-1) {
        fprintf(stderr, "FAIL: custom OOM handler size/exit mismatch\n");
        return 1;
    }
    return 0;
}

static int check_oom_default_abort(void) {
    pid_t pid = fork();
    int status = 0;
    if (pid < 0) {
        fprintf(stderr, "FAIL: fork\n");
        return 1;
    }
    if (pid == 0) {
        alarm(10);
        (void)zmalloc((size_t)-1);
        _exit(0);
    }
    waitpid(pid, &status, 0);
    if (!WIFSIGNALED(status) || WTERMSIG(status) != SIGABRT) {
        fprintf(stderr, "FAIL: default OOM handler did not abort\n");
        return 1;
    }
    return 0;
}

static int check_oom_realloc_preserves(void) {
    pid_t pid = fork();
    int status = 0;
    if (pid < 0) {
        fprintf(stderr, "FAIL: fork\n");
        return 1;
    }
    if (pid == 0) {
        size_t before = zmalloc_used_memory();
        unsigned char *p = (unsigned char *)zmalloc(64);
        size_t i;
        alarm(10);
        if (p == NULL)
            _exit(1);
        for (i = 0; i < 64; i++)
            p[i] = (unsigned char)(i + 1);
        s_oom_calls = 0;
        s_oom_size = 0;
        zmalloc_set_oom_handler(oom_longjmp_handler);
        if (setjmp(s_oom_jmp) == 0) {
            (void)zrealloc(p, (size_t)-1);
            _exit(2);
        }
        if (s_oom_calls != 1 || s_oom_size != (size_t)-1)
            _exit(3);
        for (i = 0; i < 64; i++) {
            if (p[i] != (unsigned char)(i + 1))
                _exit(4);
        }
        if (zmalloc_size(p) < 64)
            _exit(5);
        zfree(p);
        if (zmalloc_used_memory() != before)
            _exit(6);
        _exit(0);
    }
    waitpid(pid, &status, 0);
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        fprintf(stderr, "FAIL: zrealloc OOM did not preserve original (code=%d)\n",
                WIFEXITED(status) ? WEXITSTATUS(status) : -1);
        return 1;
    }
    return 0;
}

static int stress_oom_handlers(void) {
    if (check_oom_default_abort())
        return 1;
    if (check_oom_pipe(trigger_zmalloc))
        return 1;
    if (check_oom_pipe(trigger_zcalloc))
        return 1;
    if (check_oom_realloc_preserves())
        return 1;
    return 0;
}

int main(int argc, char **argv) {
    unsigned int seed = ((unsigned int)time(NULL)) ^ ((unsigned int)getpid());
    if (argc > 1) {
        char *end = NULL;
        unsigned long parsed = strtoul(argv[1], &end, 10);
        if (end == argv[1]) {
            fprintf(stderr, "FAIL: invalid seed\n");
            return 1;
        }
        seed = (unsigned int)parsed;
    }

    if (stress_random_alloc_free(seed))
        return 1;
    if (stress_random_zcalloc_zstrdup(seed + 1u))
        return 1;
    if (stress_multithread(seed + 2u))
        return 1;
    if (stress_oom_handlers())
        return 1;
    printf("PASS zmalloc stress (seed=%u)\n", seed);
    return 0;
}
