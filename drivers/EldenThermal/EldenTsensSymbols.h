/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Canonical extern "C" ABI for SM8750 TSENS v2 shared symbols.
 * Include this header in both the strong definer (EldenTsensProbe.cpp) and
 * weak consumers (with ELDEN_TSENS_SYM_ATTR set to __attribute__((weak_import)))
 * so function-vs-data symbol mismatches fail at compile time.
 */
#ifndef ELDEN_TSENS_SYMBOLS_H
#define ELDEN_TSENS_SYMBOLS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifndef ELDEN_TSENS_SYM_ATTR
#define ELDEN_TSENS_SYM_ATTR
#endif

enum {
    ELDEN_TSENS_THERMAL_GROUPS = 7,
    ELDEN_TSENS_THERMAL_INFO_WORDS = 11,
    ELDEN_TSENS_THERMAL_NONE = INT32_MIN
};

#ifdef __cplusplus
extern "C" {
#endif

extern volatile uint32_t elden_thermal_info[ELDEN_TSENS_THERMAL_INFO_WORDS] ELDEN_TSENS_SYM_ATTR;
extern volatile int32_t elden_thermal_now[ELDEN_TSENS_THERMAL_GROUPS] ELDEN_TSENS_SYM_ATTR;
extern volatile uint32_t elden_thermal_seq ELDEN_TSENS_SYM_ATTR;
extern void elden_tsens_sample(void) ELDEN_TSENS_SYM_ATTR;

#ifdef __cplusplus
}
#endif

/* Tear-free seqlock snapshot of elden_thermal_now[0..6].
 * Returns true when out[0..6] holds a consistent snapshot from a sampled TSENS
 * state (info[0] == 2u). When allowSample is true and info[0] != 2u or the
 * last sample timestamp is >= maxAgeUs stale (default 500 ms; or moved backwards),
 * triggers elden_tsens_sample() before snapshotting.
 */
static inline bool elden_tsens_read_groups_seqlock(
    int32_t out[ELDEN_TSENS_THERMAL_GROUPS],
    bool allowSample,
    uint64_t nowUs,
    volatile uint64_t *lastSampleUs,
    uint64_t maxAgeUs = 500000ULL) {
    const volatile uint32_t *tinfo = elden_thermal_info;
    const volatile int32_t *tnow = elden_thermal_now;
    if (!out || !tinfo || !tnow) return false;

    if (allowSample) {
        const uint64_t lastUs = lastSampleUs
            ? __atomic_load_n(lastSampleUs, __ATOMIC_ACQUIRE)
            : 0ULL;
        const bool stale = (tinfo[0] != 2u) || !lastUs || (nowUs < lastUs) ||
                           ((nowUs - lastUs) >= maxAgeUs);
        if (stale) {
            void (*tsample)(void) = elden_tsens_sample;
            if (tsample) tsample();
            if (tinfo[0] != 2u) return false;
            if (lastSampleUs) __atomic_store_n(lastSampleUs, nowUs, __ATOMIC_RELEASE);
        }
    } else if (tinfo[0] != 2u) {
        return false;
    }

    const volatile uint32_t *tseq = &elden_thermal_seq;
    if (tseq != NULL) {
        for (unsigned attempt = 0; attempt < 8u; ++attempt) {
            const uint32_t s0 = __atomic_load_n(tseq, __ATOMIC_ACQUIRE);
            if (s0 & 1u) continue;
            for (unsigned g = 0; g < ELDEN_TSENS_THERMAL_GROUPS; ++g) {
                out[g] = tnow[g];
            }
            __atomic_thread_fence(__ATOMIC_ACQUIRE);
            const uint32_t s1 = __atomic_load_n(tseq, __ATOMIC_ACQUIRE);
            if (s0 == s1) return true;
        }
        return false;
    }

    for (unsigned g = 0; g < ELDEN_TSENS_THERMAL_GROUPS; ++g) {
        out[g] = tnow[g];
    }
    return true;
}

#endif
