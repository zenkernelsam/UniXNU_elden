/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 47 Pack #40 (PLAN A8): Y700 Elden (SM8750 Adreno 830) Pure-Scalar GPU DCVS Policy.
 * Incorporates UniXNU-sheng PR #177 high-yield anti-top-pinning tunings:
 *   - db44dde: gpu-dcvs-display-top=0 (display-bound/VSync no longer pins kGpuTop)
 *   - f1fb88d: gpu-dcvs-active-min=3 (active rendering floor OPP 3)
 *   - cef3848: kGpuTop busy threshold 75% -> 85% (targetBusyPermille = 850)
 *   - Read-only 2 C hysteresis GPU thermal cap (88/92/96 C) + TRAPPING/SLEEPING clamp
 *
 * Strictly default-OFF via `elden-gpu-dcvs-tune=0` (+0 B boot-args).
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_GPU_DCVS_POLICY_H
#define ELDEN_GPU_DCVS_POLICY_H

#include <limits.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_GPU_DCVS_TUNE_DEFAULT          0U   /* default-OFF (+0 B boot-args) */
#define ELDEN_GPU_DCVS_DISPLAY_TOP_DEFAULT   0U   /* db44dde: no unconditional top on display-bound */
#define ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT    3U   /* f1fb88d: active render floor OPP 3 */
#define ELDEN_GPU_DCVS_TOP_BUSY_PCT          85U  /* cef3848: 85% vs legacy 75% */
#define ELDEN_GPU_DCVS_TARGET_BUSY_PERMILLE  850U
#define ELDEN_GPU_THERMAL_HYST_MC            2000
#define ELDEN_GPU_THERMAL_NONE               INT32_MIN

struct elden_gpu_thermal_state {
    uint8_t stage; /* 0: nominal, 1: >=88C, 2: >=92C, 3: >=96C */
};

struct elden_gpu_dcvs_decision {
    uint32_t want;
    uint32_t reason; /* 1=top, 2=need/active_min, 3=down/thermal, 4=idle, 5=touch, 6=wake, 7=floor */
    uint32_t down;
    uint8_t rested;
};

static inline uint32_t elden_gpu_level_for_mhz(const uint32_t *mhz_table,
                                               uint32_t top_level,
                                               uint64_t target_mhz)
{
    if (!mhz_table || top_level < 1U) {
        return 1U;
    }
    for (uint32_t lvl = 1U; lvl <= top_level; ++lvl) {
        if ((uint64_t)mhz_table[lvl] >= target_mhz) {
            return lvl;
        }
    }
    return top_level;
}

/*
 * Read-only 3-step 2 C hysteresis GPU thermal ceiling (88/92/96 C),
 * plus unconditional TRAPPING (level 3) and SLEEPING (level 4) hard clamps.
 * Zero PMIC/UCSI/charger writes.
 */
static inline uint32_t elden_gpu_thermal_cap_level(struct elden_gpu_thermal_state *st,
                                                   int32_t gpu_mc,
                                                   uint32_t pressure_level,
                                                   uint32_t top_level,
                                                   int thermal_cap_enabled)
{
    uint32_t cap = top_level ? top_level : 1U;
    if (st && thermal_cap_enabled && gpu_mc != ELDEN_GPU_THERMAL_NONE) {
        const int32_t t1 = (st->stage >= 1U) ? (88000 - ELDEN_GPU_THERMAL_HYST_MC) : 88000;
        const int32_t t2 = (st->stage >= 2U) ? (92000 - ELDEN_GPU_THERMAL_HYST_MC) : 92000;
        const int32_t t3 = (st->stage >= 3U) ? (96000 - ELDEN_GPU_THERMAL_HYST_MC) : 96000;
        if (gpu_mc >= t3) st->stage = 3U;
        else if (gpu_mc >= t2) st->stage = 2U;
        else if (gpu_mc >= t1) st->stage = 1U;
        else st->stage = 0U;

        if (st->stage == 1U && cap > 7U) cap = (top_level > 1U) ? (top_level - 1U) : 1U;
        else if (st->stage == 2U && cap > 6U) cap = (top_level > 2U) ? (top_level - 2U) : 1U;
        else if (st->stage >= 3U && cap > 4U) cap = (top_level >= 4U) ? 4U : cap;
    }
    if (pressure_level >= 4U) {
        return 1U; /* SLEEPING: hard clamp to OPP 1 */
    }
    if (pressure_level == 3U && cap > 4U) {
        cap = (top_level >= 4U) ? 4U : cap; /* TRAPPING: hard clamp to <= OPP 4 */
    }
    return cap ? cap : 1U;
}

static inline struct elden_gpu_dcvs_decision elden_gpu_dcvs_decide(
    const uint32_t *mhz_table,
    uint32_t top_level,
    uint32_t cur,
    uint32_t floor_lvl,
    uint32_t active_floor,
    uint32_t thermal_cap,
    uint32_t down,
    uint32_t hold,
    uint64_t sum_busy,
    uint64_t sum_ns,
    uint64_t run_ns,
    uint64_t peak_mhz,
    uint64_t quiet_ns,
    int light_active,
    int span_active,
    int display_bound,
    int display_top_enabled,
    int touch_boost,
    int wake_boost,
    uint32_t top_busy_pct)
{
    struct elden_gpu_dcvs_decision out = {cur, 0U, down, 0U};
    const uint32_t pct = (top_busy_pct >= 50U && top_busy_pct <= 99U)
                       ? top_busy_pct : ELDEN_GPU_DCVS_TOP_BUSY_PCT;
    uint32_t eff_active_min = (active_floor >= ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT)
                            ? active_floor : ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT;
    if (top_level >= 1U && eff_active_min > top_level) {
        eff_active_min = top_level;
    }

    if (sum_ns && (sum_busy * 100ULL > sum_ns * (uint64_t)pct ||
                   run_ns >= 32000000ULL ||
                   (display_top_enabled && display_bound))) {
        out.want = top_level;
        out.reason = 1U;
    } else {
        const uint32_t need_lvl = elden_gpu_level_for_mhz(
            mhz_table, top_level, (peak_mhz * 115ULL) / 100ULL);
        if (need_lvl > cur) {
            out.want = need_lvl;
            out.reason = 2U;
        } else if (light_active || span_active) {
            const uint32_t min_active = light_active ? eff_active_min : floor_lvl;
            if (cur < min_active) {
                out.want = min_active;
                out.reason = 2U;
            } else if (cur > min_active && mhz_table && cur <= top_level &&
                       peak_mhz * 100ULL <= (uint64_t)mhz_table[cur - 1U] * (uint64_t)pct) {
                out.down = down + 1U;
                if (out.down >= 4U + hold) {
                    out.want = cur - 1U;
                    out.reason = 3U;
                }
            } else {
                out.down = 0U;
            }
        } else if (quiet_ns >= 400000000ULL) {
            out.want = floor_lvl;
            out.reason = 4U;
            out.rested = 1U;
        }
    }

    if (touch_boost) {
        out.want = top_level;
        out.reason = 5U;
    } else if (wake_boost && mhz_table && cur <= top_level) {
        const uint64_t wake_mhz = ((uint64_t)mhz_table[cur] * 2ULL > 578ULL)
                                ? ((uint64_t)mhz_table[cur] * 2ULL) : 578ULL;
        const uint32_t wake_lvl = elden_gpu_level_for_mhz(mhz_table, top_level, wake_mhz);
        if (out.want < wake_lvl) {
            out.want = wake_lvl;
            out.reason = 6U;
        }
    }

    if (out.want < floor_lvl) {
        out.want = floor_lvl;
        out.reason = 7U;
    }
    if (thermal_cap >= 1U && out.want > thermal_cap) {
        out.want = thermal_cap;
        out.reason = 3U;
    }
    return out;
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_GPU_DCVS_POLICY_H */
