#ifndef PQSORT_H
#define PQSORT_H

#include <stddef.h>

void pqsort(void *a, size_t n, size_t es, int (*cmp)(const void *, const void *), size_t lrange,
            size_t rrange);

#endif
