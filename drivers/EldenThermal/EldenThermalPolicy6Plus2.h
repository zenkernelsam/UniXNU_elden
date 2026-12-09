/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 38: Y700 Elden (SM8750 6x Oryon-M + 2x Oryon-L) Pure-Scalar
 * Dual-Cluster Thermal & SCMI DVFS Policy.
 *
 * Hardware Safety Redlines:
 *   - ZERO PMIC / charger / UCSI writes; ZERO XM_PROP_SMART_CHG.
 *   - ZERO 3-cluster SM8550 masks (no 0xBFu / 0x9Fu A710 parking).
 *   - Pure scalar C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_THERMAL_POLICY_6PLUS2_H
#define ELDEN_THERMAL_POLICY_6PLUS2_H

#include <stdint.h>
#include "EldenTsensLevel.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_6PLUS2_SILVER_MASK       0x3FU  /* CPU 0..5: 6x Oryon-M (SCMI d0) */
#define ELDEN_6PLUS2_PRIME_MASK        0xC0U  /* CPU 6..7: 2x Oryon-L (SCMI d1) */
#define ELDEN_6PLUS2_ALL_CORES_MASK    0xFFU

#define ELDEN_D0_NORMAL_CAP_KHZ        2745600U
#define ELDEN_D1_NORMAL_CAP_KHZ        3072000U
#define ELDEN_D0_SPIN_FLOOR_KHZ        768000U
#define ELDEN_D0_FRAME_CAP_KHZ         2188800U
#define ELDEN_D0_FRAME_TIGHT_KHZ       1843200U
#define ELDEN_D0_FRAME_SEVERE_KHZ      1459200U

/*
 * Per-domain thermal ceiling percentage (1..100%) for SM8750 6+2:
 *   domain 0 = 6x Oryon-M (Silver): sheds earlier (90/94/98 C -> 89/83/73%)
 *   domain 1 = 2x Oryon-L (Prime):  protected until 100..107 C (100% -> 65%)
 *   TRAPPING (level 3) and SLEEPING (level 4) override both domains safely.
 */
static inline uint32_t elden_6plus2_thermal_domain_cap_pct(
    unsigned domain,
    int32_t domain_mc,
    int32_t prime_hot_mc,
    uint32_t pressure_level,
    int silver_shed_enabled)
{
    if (pressure_level >= ELDEN_LEVEL_SLEEPING) {
        return (domain == 0U) ? 28U : 50U;
    }
    if (pressure_level == ELDEN_LEVEL_TRAPPING) {
        return (domain == 0U) ? 35U : 65U;
    }
    if (domain == 0U) {
        if (!silver_shed_enabled) {
            return 100U;
        }
        const int32_t eff = (prime_hot_mc != ELDEN_THERMAL_NONE && prime_hot_mc > domain_mc + 4000)
                          ? (prime_hot_mc - 4000) : domain_mc;
        if (eff == ELDEN_THERMAL_NONE) {
            return 100U;
        }
        if (eff >= 98000) return 73U;
        if (eff >= 94000) return 83U;
        if (eff >= 90000) return 89U;
        return 100U;
    }
    if (domain == 1U) {
        if (domain_mc == ELDEN_THERMAL_NONE || domain_mc < 100000) {
            return 100U;
        }
        if (domain_mc >= 107000) {
            return 65U;
        }
        /* Linear ramp 100 C .. 107 C -> 100% .. 65% */
        const int32_t over = domain_mc - 100000;
        const uint32_t drop = (uint32_t)((over * 35) / 7000);
        return (drop >= 35U) ? 65U : (100U - drop);
    }
    return 100U;
}

/*
 * Silver (d0, 6x Oryon-M) framing efficiency ceiling during active GPU rendering.
 * Keeps d0 in its sweet spot so thermal headroom is reserved for GPU + 2x Oryon-L,
 * while never dropping below ELDEN_D0_SPIN_FLOOR_KHZ (768 MHz).
 */
static inline uint32_t elden_6plus2_d0_framing_cap_khz(
    uint32_t d0_max_khz,
    int framing_active,
    uint32_t d1_busy_pm,
    int d1_throttled,
    int d1_severe_throttle,
    uint32_t silver_floor_khz)
{
    const uint32_t floor_khz = (silver_floor_khz >= ELDEN_D0_SPIN_FLOOR_KHZ)
                             ? silver_floor_khz : ELDEN_D0_SPIN_FLOOR_KHZ;
    uint32_t cap = d0_max_khz ? d0_max_khz : ELDEN_D0_NORMAL_CAP_KHZ;
    if (!framing_active || d1_busy_pm < 500U) {
        return cap;
    }
    uint32_t target = ELDEN_D0_FRAME_CAP_KHZ;
    if (d1_severe_throttle) {
        target = ELDEN_D0_FRAME_SEVERE_KHZ;
    } else if (d1_throttled) {
        target = ELDEN_D0_FRAME_TIGHT_KHZ;
    }
    if (target < floor_khz) {
        target = floor_khz;
    }
    return (target < cap) ? target : cap;
}

/*
 * Combined SCMI domain ceiling in kHz for EldenCpuPower (d0=Oryon-M, d1=Oryon-L).
 * Applies thermal domain pct + optional GPU framing Silver-shed, clamped to [floor, normal_cap].
 */
static inline uint32_t elden_6plus2_effective_cap_khz(
    unsigned domain,
    uint32_t sustained_khz,
    int32_t domain_mc,
    int32_t prime_hot_mc,
    uint32_t pressure_level,
    int framing_active,
    uint32_t d1_busy_pm,
    int d1_throttled,
    int d1_severe_throttle,
    int silver_shed_enabled)
{
    const uint32_t normal_cap = (domain == 0U) ? ELDEN_D0_NORMAL_CAP_KHZ : ELDEN_D1_NORMAL_CAP_KHZ;
    uint32_t base = (sustained_khz && sustained_khz < normal_cap) ? sustained_khz : normal_cap;
    const uint32_t pct = elden_6plus2_thermal_domain_cap_pct(
        domain, domain_mc, prime_hot_mc, pressure_level, silver_shed_enabled);
    uint32_t cap = (uint32_t)(((uint64_t)base * pct) / 100ULL);

    if (domain == 0U && silver_shed_enabled) {
        const uint32_t frame_cap = elden_6plus2_d0_framing_cap_khz(
            base, framing_active, d1_busy_pm, d1_throttled, d1_severe_throttle, ELDEN_D0_SPIN_FLOOR_KHZ);
        if (frame_cap < cap) {
            cap = frame_cap;
        }
        if (cap < ELDEN_D0_SPIN_FLOOR_KHZ) {
            cap = ELDEN_D0_SPIN_FLOOR_KHZ;
        }
    }
    return cap;
}

/*
 * 6+2 Recommended Core Mask (for sched_perfcontrol_update_recommended_cores):
 *   - Never uses SM8550 0xBFu / 0x9Fu masks.
 *   - Always keeps 2x Oryon-L Prime cores (bits 6..7 = 0xC0u) online.
 *   - Under TRAPPING/SLEEPING or disabled shed: returns 0xFFu (all 8 cores).
 *   - When explicit Silver thermal core-shed is enabled under sustained Prime pressure:
 *     stage 1 -> 0xF3u (park CPU 2..3, keep 4x Oryon-M + 2x Oryon-L)
 *     stage 2 -> 0xC3u (park CPU 2..5, keep 2x Oryon-M + 2x Oryon-L)
 */
static inline uint32_t elden_6plus2_recommended_cores(
    int core_shed_enabled,
    uint32_t shed_stage,
    uint32_t pressure_level)
{
    if (!core_shed_enabled || pressure_level >= ELDEN_LEVEL_TRAPPING || shed_stage == 0U) {
        return ELDEN_6PLUS2_ALL_CORES_MASK;
    }
    if (shed_stage == 1U) {
        return 0xF3U; /* 4x Oryon-M (0,1,4,5) + 2x Oryon-L (6,7) */
    }
    return 0xC3U;     /* 2x Oryon-M (0,1) + 2x Oryon-L (6,7) */
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_THERMAL_POLICY_6PLUS2_H */
