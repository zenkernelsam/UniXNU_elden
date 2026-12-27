// SPDX-License-Identifier: GPL-2.0-only
/*
 * 8-byte word-wide first-difference helper for osfmk/device/subrs.c memcmp/bcmp on arm64.
 * Ported from ios-on-switch-lmao kernel/switch/include/switch/memcmp.h (Goal 14 Phase 5 Wave 5A).
 * Loads only bytes inside [0, n) of both buffers (8-byte steps, then one overlapping tail load
 * ending at n; byte loop only for n < 8). Returns the index of the first differing byte, or n.
 */
#ifndef ELDEN_MEMCMP_H
#define ELDEN_MEMCMP_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
    "EldenMemcmp requires little-endian byte order");
#else
_Static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
    "EldenMemcmp requires little-endian byte order");
#endif

static inline __attribute__((always_inline)) uint64_t
elden_cmp_load64(const unsigned char *p)
{
    uint64_t v;

    __builtin_memcpy(&v, p, sizeof(v));
    return v;
}

static inline __attribute__((always_inline)) size_t
elden_cmp_first_difference(const unsigned char *a, const unsigned char *b, size_t n)
{
    size_t i = 0;

    if (n < 8) {
        while (i < n && a[i] == b[i]) {
            i++;
        }
        return i;
    }
    for (; n - i >= 8; i += 8) {
        const uint64_t d = elden_cmp_load64(a + i) ^ elden_cmp_load64(b + i);

        if (d != 0) {
            return i + ((size_t)__builtin_ctzll(d) >> 3);
        }
    }
    if (i < n) {
        const uint64_t d = elden_cmp_load64(a + n - 8) ^ elden_cmp_load64(b + n - 8);

        if (d != 0) {
            return n - 8 + ((size_t)__builtin_ctzll(d) >> 3);
        }
    }
    return n;
}

#endif /* ELDEN_MEMCMP_H */
