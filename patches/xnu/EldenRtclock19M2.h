/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 14.2-Perf-A: Exact 19.2 MHz absolutetime_to_microtime() helper.
 * Adapted from UniXNU-baldur 0004-baldur-19m2-rtclock-microtime.patch.
 * Eliminates rtclock_usec_divisor (19 vs 19.2) truncation drift & negative APFS tx_flush. */
#ifndef ELDEN_RTCLOCK_19M2_H
#define ELDEN_RTCLOCK_19M2_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

static inline void elden_abstime_to_microtime_exact(uint64_t abstime,
                                                    uint64_t sec_divisor,
                                                    uint64_t *out_secs,
                                                    uint32_t *out_usecs)
{
    if (!out_secs || !out_usecs) {
        return;
    }
    if (sec_divisor == 0ULL) {
        *out_secs = 0ULL;
        *out_usecs = 0U;
        return;
    }
    const uint64_t secs = abstime / sec_divisor;
    const uint64_t rem = abstime - secs * sec_divisor;
    *out_secs = secs;
    if (sec_divisor <= UINT64_MAX / 1000000ULL) {
        *out_usecs = (uint32_t)((rem * 1000000ULL) / sec_divisor);
    } else {
        /* Safe fallback for extreme divisors without emitting ___udivti3. */
        const uint64_t scaled_d = sec_divisor / 1000ULL;
        const uint64_t step = scaled_d ? (rem / scaled_d) : 0ULL;
        *out_usecs = (uint32_t)((step <= 999ULL) ? (step * 1000ULL) : 999999U);
    }
}

#ifdef __cplusplus
}
#endif
#endif /* ELDEN_RTCLOCK_19M2_H */
