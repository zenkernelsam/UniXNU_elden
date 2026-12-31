/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 14.2-Perf-A: Opt-in per-core PSCI C4 retention contract (SM8750P TB322FC).
 * Adapted from UniXNU-baldur 0021-baldur-c4.patch & BaldurArmCpu/ArmCpu.cpp.
 * Hard redlines:
 *   - Must verify PSCI_VERSION >= 1.0 and PSCI_FEATURES(0xc4000001) >= 0 first.
 *   - Strictly power_state=4ULL (single-core retention). NEVER CL5 / SS3 / cluster off.
 *   - Default mask 0xFFU (all 8 cores single-core retention; matches active libArmCpu.a kModeCore).
 *     Fail-closed permanently on any error.
 *   - Screen-off spindump sync cap: 50 ms max hold so sleep/quiesce never panics. */
#ifndef ELDEN_C4_RETENTION_H
#define ELDEN_C4_RETENTION_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_PSCI_VERSION_FN       0x84000000U
#define ELDEN_PSCI_FEATURES_FN      0x8400000AU
#define ELDEN_PSCI_CPU_SUSPEND_FN   0xC4000001ULL
#define ELDEN_PSCI_C4_POWER_STATE   4ULL        /* Single-core retention ONLY */
#define ELDEN_C4_DEFAULT_MASK       0xFFU       /* All 8 cores (Silver 0..5 + Prime 6..7) */
#define ELDEN_C4_MIN_RES_SILVER_US  560ULL
#define ELDEN_C4_MIN_RES_PRIME_US   686ULL
#define ELDEN_C4_SPINDUMP_CAP_MS    50ULL

struct EldenC4State {
    uint32_t ready;
    uint32_t enabled;
    uint32_t mask;
    int32_t  featuresRc;
    int32_t  lastError;
    uint64_t minTicks[2]; /* [0]=Silver 0..5, [1]=Prime 6..7 */
    uint64_t calls[8];
    uint64_t returns[8];
    uint64_t errors;
};

static inline bool elden_c4_prepare(struct EldenC4State *st,
                                    int32_t psci_version,
                                    int32_t psci_features_suspend,
                                    uint64_t counter_hz,
                                    uint32_t mask,
                                    bool boot_enable,
                                    bool gic_ready,
                                    bool ipi_is_sgi,
                                    bool spi_ipi)
{
    if (!st) return false;
    *st = (struct EldenC4State){};
    st->featuresRc = psci_features_suspend;
    if (!gic_ready || spi_ipi || !ipi_is_sgi || counter_hz == 0ULL) return false;
    if (psci_version < 0x10000 || psci_features_suspend < 0) return false;
    if (mask == 0U || (mask & ~0xFFU) != 0U) return false;
    st->mask = mask;
    st->minTicks[0] = (counter_hz * ELDEN_C4_MIN_RES_SILVER_US + 999999ULL) / 1000000ULL;
    st->minTicks[1] = (counter_hz * ELDEN_C4_MIN_RES_PRIME_US + 999999ULL) / 1000000ULL;
    st->ready = 1U;
    st->enabled = boot_enable ? 1U : 0U;
    return true;
}

static inline bool elden_c4_can_enter(const struct EldenC4State *st,
                                      uint32_t cpu,
                                      bool quiescing,
                                      uint64_t cntv_ctl,
                                      uint64_t daif,
                                      uint64_t igrpen1,
                                      uint64_t pmr,
                                      uint64_t hppir1,
                                      uint64_t now_ticks,
                                      uint64_t deadline_ticks)
{
    if (!st || !st->ready || !st->enabled || quiescing || cpu >= 8U) return false;
    if ((st->mask & (1U << cpu)) == 0U) return false;
    /* ENABLE=1, IMASK=0, ISTATUS=0; IRQ masked; GICv3 Grp1 active; no pending IRQ. */
    if ((cntv_ctl & 7ULL) != 1ULL || (daif & 0x80ULL) == 0ULL || (igrpen1 & 1ULL) == 0ULL ||
        (pmr & 0xFFULL) <= 0x80ULL || (hppir1 & 0xFFFFFFULL) != 1023ULL) {
        return false;
    }
    if (deadline_ticks <= now_ticks || deadline_ticks == UINT64_MAX) return false;
    return (deadline_ticks - now_ticks) >= st->minTicks[cpu >= 6U ? 1U : 0U];
}

/* Fail-closed completion handler: any non-zero PSCI return permanently disables C4. */
static inline void elden_c4_record_result(struct EldenC4State *st, uint32_t cpu, int32_t rc)
{
    if (!st || cpu >= 8U) return;
    ++st->calls[cpu];
    if (rc != 0) {
        st->lastError = rc;
        ++st->errors;
        st->enabled = 0U;
    } else {
        ++st->returns[cpu];
    }
}

/* Caps screen-off spindump sync waits so quiesce/sleep never triggers a watchdog panic. */
static inline uint64_t elden_c4_spindump_wait_ms(uint64_t requested_ms)
{
    return (requested_ms > ELDEN_C4_SPINDUMP_CAP_MS) ? ELDEN_C4_SPINDUMP_CAP_MS : requested_ms;
}

#ifdef __cplusplus
}
#endif
#endif /* ELDEN_C4_RETENTION_H */
