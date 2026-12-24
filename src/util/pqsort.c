#include "util/pqsort.h"

#include <stdint.h>
#include <string.h>

static void swapfunc(unsigned char *a, unsigned char *b, size_t n) {
    if (n % sizeof(unsigned long) == 0 &&
        ((uintptr_t)a | (uintptr_t)b) % sizeof(unsigned long) == 0) {
        for (; n > 0; n -= sizeof(unsigned long)) {
            unsigned long va;
            unsigned long vb;
            memcpy(&va, a, sizeof(va));
            memcpy(&vb, b, sizeof(vb));
            memcpy(a, &vb, sizeof(vb));
            memcpy(b, &va, sizeof(va));
            a += sizeof(va);
            b += sizeof(va);
        }
        return;
    }
    for (; n > 0; n--) {
        unsigned char t = *a;
        *a = *b;
        *b = t;
        a++;
        b++;
    }
}

static unsigned char *elem_at(unsigned char *base, size_t i, size_t es) {
    return base + i * es;
}

static void swap_elem(unsigned char *base, size_t i, size_t j, size_t es) {
    swapfunc(elem_at(base, i, es), elem_at(base, j, es), es);
}

static size_t med3_at(unsigned char *base, size_t x, size_t y, size_t z, size_t es,
                      int (*cmp)(const void *, const void *)) {
    unsigned char *ex = elem_at(base, x, es);
    unsigned char *ey = elem_at(base, y, es);
    unsigned char *ez = elem_at(base, z, es);
    if (cmp(ex, ey) < 0) {
        return cmp(ey, ez) < 0 ? y : (cmp(ex, ez) < 0 ? z : x);
    }
    return cmp(ey, ez) > 0 ? y : (cmp(ex, ez) > 0 ? z : x);
}

void pqsort(void *a, size_t n, size_t es, int (*cmp)(const void *, const void *), size_t lrange,
            size_t rrange) {
    unsigned char *base = a;
    size_t i, j, lt, gt, nl, ne, ng;
    int cmp_result;

    if (n == 0 || lrange > rrange || lrange >= n || rrange >= n) {
        return;
    }

    if (n < 7) {
        for (i = 1; i < n; i++) {
            for (j = i; j > 0 && cmp(elem_at(base, j - 1, es), elem_at(base, j, es)) > 0; j--) {
                swap_elem(base, j - 1, j, es);
            }
        }
        return;
    }

    i = med3_at(base, 0, n / 2, n - 1, es, cmp);
    swap_elem(base, 0, i, es);

    /* 三路分区：主元在 [0]，扫描期间 [1,lt) < 主元、[lt,i) == 主元、(gt,n) > 主元、[i,gt] 未定 */
    lt = 1;
    i = 1;
    gt = n - 1;
    while (i <= gt) {
        cmp_result = cmp(elem_at(base, i, es), elem_at(base, 0, es));
        if (cmp_result < 0) {
            swap_elem(base, lt, i, es);
            lt++;
            i++;
        } else if (cmp_result > 0) {
            swap_elem(base, i, gt, es);
            gt--;
        } else {
            i++;
        }
    }
    swap_elem(base, 0, lt - 1, es);

    nl = lt - 1;
    ne = gt - lt + 2;
    ng = n - 1 - gt;

    /* 分区后 [0,nl) 全部小于主元，[nl,nl+ne) 全部等于主元且已最终就位，[nl+ne,n) 全部大于主元；
       只递归与窗口 [lrange,rrange] 相交的子区间，落入中段的窗口部分无需再排。 */
    if (rrange < nl) {
        pqsort(base, nl, es, cmp, lrange, rrange);
    } else if (lrange >= nl + ne) {
        pqsort(elem_at(base, nl + ne, es), ng, es, cmp, lrange - nl - ne, rrange - nl - ne);
    } else {
        if (lrange < nl) {
            pqsort(base, nl, es, cmp, lrange, nl - 1);
        }
        if (rrange >= nl + ne) {
            pqsort(elem_at(base, nl + ne, es), ng, es, cmp, 0, rrange - nl - ne);
        }
    }
}
