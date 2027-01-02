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

#define ELDEN_GPU_DCVS_TUNE_DEFAULT          1U   /* G12-DCVS single source of truth: default-ON (elden-gpu-dcvs-tune=0 fuse) */
#define ELDEN_GPU_IDLE_FILTER_DEFAULT        1U   /* G16.2-PWR-01: skip sustained UI/DDR 5333MHz votes on isolated idle display frames */
#define ELDEN_GPU_QUIET_THERM_AMUX           0x14bU /* TB322FC pmk8550_quiet_therm (skin-therm) */
#define ELDEN_GPU_DCVS_DISPLAY_TOP_DEFAULT   0U   /* db44dde: no unconditional top on display-bound */
#define ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT    6U   /* G14-R4: 165Hz landscape compositing active render floor OPP 6 */
#define ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP      8U   /* G14-R4: display-wait wake target OPP 8 (660 MHz + high DDR BW) */
#define ELDEN_GPU_DCVS_TOP_BUSY_PCT          85U  /* cef3848: 85% vs legacy 75% */
#define ELDEN_GPU_DCVS_TARGET_BUSY_PERMILLE  850U
#define ELDEN_GPU_DCVS_COLD_FLOOR_MS_DEFAULT 45000U
#define ELDEN_GPU_DCVS_COLD_FLOOR_OPP        8U
#define ELDEN_GPU_DCVS_SCANOUT_BW_FLOOR_IDX  3U   /* >= 2.78 GB/s scanout floor (SM8750 idx 3 = 6.07 GB/s) */
#define ELDEN_GPU_RENDER_LEASE_MS_DEFAULT    1000U /* G13-02: 1000ms lease cures 250ms cliff */
#define ELDEN_GPU_DCVS_DISPLAY_WAIT_HOLD_US  1000000ULL /* G13-02: zus12873 display-wait hold window */
#define ELDEN_GPU_DCVS_IDLE_STEP_QUIET_US    800000ULL  /* G13-02: stepped ramp-down starts at 800ms */
#define ELDEN_GPU_DCVS_DEEP_IDLE_QUIET_US    2000000ULL /* G13-02: OPP 1 only after 2.0s true quiet */
#define ELDEN_GPU_THERMAL_HYST_MC            2000
#define ELDEN_GPU_THERMAL_NONE               INT32_MIN

/*
 * G13-02: Stepped idle ramp-down policy replacing the 800ms single-step cliff to OPP 1.
 * - If display is actively waiting (recent_display_wait) or within cold-boot floor: hold >= eff_min.
 * - Between 800ms and 2000ms quiet: step down smoothly by at most 2 OPPs per 500ms tick (floor 3).
 * - Only after >= 2000ms true quiet (no submits, no display wait): descend cleanly to OPP 1.
 */
static inline uint32_t elden_gpu_dcvs_idle_target(uint32_t cur,
                                                  uint32_t eff_min,
                                                  uint64_t quiet_us,
                                                  int in_cold_floor,
                                                  int recent_display_wait)
{
    const uint32_t floor_active = eff_min >= 1U ? eff_min : 1U;
    if (in_cold_floor || recent_display_wait) {
        return (cur > floor_active) ? (cur - 1U) : floor_active;
    }
    if (quiet_us < ELDEN_GPU_DCVS_IDLE_STEP_QUIET_US) {
        return cur >= 1U ? cur : floor_active;
    }
    if (quiet_us < ELDEN_GPU_DCVS_DEEP_IDLE_QUIET_US) {
        const uint32_t soft_floor = (floor_active >= 3U) ? 3U : floor_active;
        if (cur > soft_floor + 2U) return cur - 2U;
        if (cur > soft_floor) return soft_floor;
        return cur >= 1U ? cur : soft_floor;
    }
    return 1U;
}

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
        const int32_t t1 = (st->stage >= 1U) ? (85000 - ELDEN_GPU_THERMAL_HYST_MC) : 85000;
        const int32_t t2 = (st->stage >= 2U) ? (92000 - ELDEN_GPU_THERMAL_HYST_MC) : 92000;
        const int32_t t3 = (st->stage >= 3U) ? (96000 - ELDEN_GPU_THERMAL_HYST_MC) : 96000;
        if (gpu_mc >= t3) st->stage = 3U;
        else if (gpu_mc >= t2) st->stage = 2U;
        else if (gpu_mc >= t1) st->stage = 1U;
        else st->stage = 0U;

        /* G12-DCVS: smooth Stage 1->2->3 thermal curve (for top=14: 12 -> 8 -> 4, no 12->4 cliff). */
        if (st->stage == 1U) {
            const uint32_t s1 = (top_level > 2U) ? (top_level - 2U) : 1U;
            if (cap > s1) cap = s1;
        } else if (st->stage == 2U) {
            const uint32_t s2 = (top_level >= 10U) ? 8U : ((top_level > 3U) ? (top_level - 3U) : 1U);
            if (cap > s2) cap = s2;
        } else if (st->stage >= 3U && cap > 4U) {
            cap = (top_level >= 4U) ? 4U : cap;
        }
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

/*
 * Wave 49-Sprint 2 (W49-A2): TB322FC / SM8750 Adreno 830 14-Step OPP Table (160..1100 MHz),
 * Piano A830R3bThermal 100 ms Silicon Ladder + Halt Guard, and A830Bind Limit Attribution.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Backwards-compatible additive API; default-OFF policy (ELDEN_GPU_DCVS_TUNE_DEFAULT=0U) unchanged.
 */
#define ELDEN_GPU_OPP_COUNT                  14U
#define ELDEN_GPU_OPP_DISPLAY_FLOOR_KHZ      550000U   /* >= 550 MHz -> level 7 (607 MHz) */
#define ELDEN_GPU_OPP_DISPLAY_FLOOR_DDR_KBPS 10687500U
#define ELDEN_GPU_R3B_PERIOD_NS              100000000ULL  /* 100 ms guard period */
#define ELDEN_GPU_R3B_LEASE_NS               1000000000ULL /* G13-02: 1000 ms nominal lease window (cures 250ms cliff) */
#define ELDEN_GPU_R3B_LEASE_SOFT_MAX_NS      2000000000ULL /* G12-DCVS: <=2s scheduling jitter soft-rearms if cool */
#define ELDEN_GPU_R3B_DOWN_WINDOW_NS         500000000ULL  /* 500 ms per step-down */
#define ELDEN_GPU_R3B_UP_DWELL_NS            2000000000ULL /* 2 s cool dwell per step-up */
#define ELDEN_GPU_R3B_SOFT_DECI              950           /* 95.0 C Android tj_cfg soft ladder */
#define ELDEN_GPU_R3B_COOL_DECI              900           /* 90.0 C cool release threshold */
#define ELDEN_GPU_R3B_HARD_DECI              1000          /* 100.0 C raw hard exit -> cap=1 */
#define ELDEN_GPU_R3B_HALT_DECI              1020          /* 102.0 C unconditional halt */
#define ELDEN_GPU_R3B_SKIN25_ON_MC           25000
#define ELDEN_GPU_R3B_SKIN25_OFF_MC          23000
#define ELDEN_GPU_R3B_SKIN45_ON_MC           45000
#define ELDEN_GPU_R3B_SKIN45_OFF_MC          42000
#define ELDEN_GPU_R3B_XO_ON_MC               78000
#define ELDEN_GPU_R3B_XO_OFF_MC              70000
#define ELDEN_GPU_R3B_XO_HARD_MC             90000
#define ELDEN_GPU_R3B_SKIN25_LEVEL           13U           /* 1050 MHz */
#define ELDEN_GPU_R3B_SKIN45_LEVEL           9U            /* 734 MHz */

static inline uint32_t elden_gpu_opp_mhz(uint32_t level)
{
    static const uint16_t kOppMhz[ELDEN_GPU_OPP_COUNT + 1U] = {
        0U, 160U, 222U, 342U, 389U, 443U, 525U, 607U,
        660U, 734U, 832U, 900U, 967U, 1050U, 1100U
    };
    if (level > ELDEN_GPU_OPP_COUNT) {
        return kOppMhz[ELDEN_GPU_OPP_COUNT];
    }
    return (uint32_t)kOppMhz[level];
}

enum elden_gpu_r3b_cause {
    ELDEN_GPU_R3B_CAUSE_NONE = 0U,
    ELDEN_GPU_R3B_CAUSE_LADDER = 1U,
    ELDEN_GPU_R3B_CAUSE_SKIN25 = 2U,
    ELDEN_GPU_R3B_CAUSE_SKIN45 = 3U,
    ELDEN_GPU_R3B_CAUSE_XO = 4U,
    ELDEN_GPU_R3B_CAUSE_SKIN_UNKNOWN = 5U,
    ELDEN_GPU_R3B_CAUSE_HARD = 6U,
    ELDEN_GPU_R3B_CAUSE_SKINBAND = 7U
};

struct elden_gpu_r3b_thermal_state {
    uint8_t top;          /* qualified top GMU level (7..14) */
    uint8_t step;         /* current silicon ladder level (3..top) */
    uint8_t cap;          /* effective guard cap (1..top) */
    uint8_t cause;        /* enum elden_gpu_r3b_cause */
    uint8_t skin_cap;     /* skin/XO ceiling (9, 13, or 14) */
    uint8_t entry_rounds; /* consecutive healthy rounds before ready */
    uint8_t ready;        /* 1 once >=2 healthy rounds below softDeci */
    uint8_t healthy;      /* 1 when GPU TSENS + lease are valid */
    uint8_t halt;         /* 1 when raw >= 102.0 C (unconditional) */
    uint8_t filter_valid;
    uint8_t skin25;
    uint8_t skin45;
    uint8_t xo_hot;
    int32_t raw_deci;
    int32_t filter16;
    uint64_t last_ns;
    uint64_t down_at_ns;
    uint64_t cool_since_ns;
    uint64_t filter_at_ns;
};

static inline void elden_gpu_r3b_init(struct elden_gpu_r3b_thermal_state *st, uint8_t top_level)
{
    if (!st) {
        return;
    }
    *st = (struct elden_gpu_r3b_thermal_state){0};
    st->top = (top_level >= 3U && top_level <= ELDEN_GPU_OPP_COUNT) ? top_level : 7U;
    /* R2-THM-01: Start silicon thermal ladder unthrottled at st->top (not OPP 3) so cool
     * boots do not stall at 342 MHz; hot TSENS still steps down / hard-clamps cleanly. */
    st->step = st->top;
    st->cap = st->top;
    st->skin_cap = ELDEN_GPU_OPP_COUNT;
    st->raw_deci = -400;
}

/* Advance timestamps across system suspend so wake does not trip the 250 ms lease. */
static inline void elden_gpu_r3b_resume_after(struct elden_gpu_r3b_thermal_state *st,
                                              uint64_t now_ns,
                                              uint64_t asleep_ns)
{
    if (!st || !asleep_ns || now_ns < asleep_ns) {
        return;
    }
    const uint64_t at = now_ns - asleep_ns;
    if (st->last_ns && st->last_ns <= at) st->last_ns += asleep_ns;
    if (st->down_at_ns && st->down_at_ns <= at) st->down_at_ns += asleep_ns;
    if (st->cool_since_ns && st->cool_since_ns <= at) st->cool_since_ns += asleep_ns;
    if (st->filter_at_ns && st->filter_at_ns <= at) st->filter_at_ns += asleep_ns;
}

static inline uint8_t elden_gpu_r3b_thermal_tick(struct elden_gpu_r3b_thermal_state *st,
                                                 uint64_t now_ns,
                                                 int32_t gpu_raw_deci,
                                                 int gpu_usable,
                                                 int running,
                                                 int skin_valid,
                                                 int32_t skin_mc,
                                                 int xo_valid,
                                                 int32_t xo_mc)
{
    if (!st) {
        return 1U;
    }
    const uint64_t gap = (st->last_ns && now_ns >= st->last_ns) ? (now_ns - st->last_ns) : 0ULL;
    const int temp_ok = gpu_usable && (gpu_raw_deci >= -400) && (gpu_raw_deci <= 1250);
    /* G16A-R3b: When silicon TSENS is valid and < 85.0 C (gpuMc < 85000), soft-rearm
     * across transient scheduling/idle gaps instead of cliff-clamping to OPP 1 (160 MHz).
     * Keep hard-clamp when !temp_ok or >= 85.0 C with stale lease (> 1s). */
    const int soft_rearm = (st->last_ns && now_ns >= st->last_ns &&
                            gap > ELDEN_GPU_R3B_LEASE_NS &&
                            temp_ok && gpu_raw_deci < 850);
    const int lease_ok = (!st->last_ns || (now_ns >= st->last_ns && gap <= ELDEN_GPU_R3B_LEASE_NS) || soft_rearm);
    st->raw_deci = temp_ok ? gpu_raw_deci : -400;
    st->halt = (temp_ok && gpu_raw_deci >= ELDEN_GPU_R3B_HALT_DECI) ? 1U : 0U;
    st->healthy = (temp_ok && lease_ok) ? 1U : 0U;

    int xo_hard = 0;
    if (skin_valid) {
        if (skin_mc >= ELDEN_GPU_R3B_SKIN25_ON_MC) st->skin25 = 1U;
        else if (skin_mc < ELDEN_GPU_R3B_SKIN25_OFF_MC) st->skin25 = 0U;
        if (skin_mc >= ELDEN_GPU_R3B_SKIN45_ON_MC) st->skin45 = 1U;
        else if (skin_mc < ELDEN_GPU_R3B_SKIN45_OFF_MC) st->skin45 = 0U;
    }
    if (xo_valid) {
        if (xo_mc >= ELDEN_GPU_R3B_XO_ON_MC) st->xo_hot = 1U;
        else if (xo_mc < ELDEN_GPU_R3B_XO_OFF_MC) st->xo_hot = 0U;
        xo_hard = (xo_mc >= ELDEN_GPU_R3B_XO_HARD_MC);
    }
    if (skin_valid && xo_valid) {
        st->skin_cap = (st->skin45 || st->xo_hot) ? ELDEN_GPU_R3B_SKIN45_LEVEL
                     : (st->skin25 ? ELDEN_GPU_R3B_SKIN25_LEVEL : ELDEN_GPU_OPP_COUNT);
    } else if (skin_valid) {
        st->skin_cap = st->skin45 ? ELDEN_GPU_R3B_SKIN45_LEVEL
                     : (st->skin25 ? ELDEN_GPU_R3B_SKIN25_LEVEL : ELDEN_GPU_OPP_COUNT);
    } else if (xo_valid) {
        st->skin_cap = st->xo_hot ? ELDEN_GPU_R3B_SKIN45_LEVEL : ELDEN_GPU_OPP_COUNT;
    } else {
        /* R2-THM-01: When skin & XO sensors are unavailable (skin_valid=0, xo_valid=0),
         * rely on live die TSENS instead of capping skin_cap down to SKIN45_LEVEL. */
        st->skin_cap = ELDEN_GPU_OPP_COUNT;
    }

    const int entry = st->healthy && (st->raw_deci < ELDEN_GPU_R3B_SOFT_DECI) && !xo_hard;
    if (!entry) {
        st->entry_rounds = 0U;
    } else if (st->entry_rounds < 2U) {
        st->entry_rounds++;
    }
    st->ready = (entry && st->entry_rounds >= 2U) ? 1U : 0U;

    if (temp_ok && (!st->filter_at_ns || (now_ns >= st->filter_at_ns && now_ns - st->filter_at_ns >= ELDEN_GPU_R3B_PERIOD_NS))) {
        if (!st->filter_valid) {
            st->filter16 = st->raw_deci * 16;
            st->filter_valid = 1U;
        } else {
            st->filter16 += (st->raw_deci * 16 - st->filter16) / 4;
        }
        st->filter_at_ns = now_ns;
    }

    /* R2-THM-01: Decouple missing skin/XO sensors from die TSENS ladder climb eligibility;
     * only block step-up when a valid skin/XO sensor actually reports hot or die TSENS is hot. */
    const int skin_xo_block = (skin_valid && st->skin45) || (xo_valid && (st->xo_hot || xo_hard));
    if (!running || !st->healthy || skin_xo_block ||
        st->raw_deci >= ELDEN_GPU_R3B_SOFT_DECI || st->filter16 > ELDEN_GPU_R3B_COOL_DECI * 16) {
        st->cool_since_ns = 0ULL;
    } else if (!st->cool_since_ns) {
        st->cool_since_ns = now_ns;
    } else if (now_ns >= st->cool_since_ns && now_ns - st->cool_since_ns >= ELDEN_GPU_R3B_UP_DWELL_NS && st->step < st->top) {
        st->step++;
        st->cool_since_ns = now_ns;
    }

    if (running && st->healthy &&
        (st->raw_deci >= ELDEN_GPU_R3B_SOFT_DECI || st->filter16 >= ELDEN_GPU_R3B_SOFT_DECI * 16) &&
        (!st->down_at_ns || (now_ns >= st->down_at_ns && now_ns - st->down_at_ns >= ELDEN_GPU_R3B_DOWN_WINDOW_NS))) {
        if (st->step > 3U) {
            st->step--;
        }
        st->down_at_ns = now_ns;
    }

    const int hard = (!st->healthy || st->raw_deci >= ELDEN_GPU_R3B_HARD_DECI || xo_hard);
    uint8_t cap = hard ? 1U : st->step;
    if (!hard && st->skin_cap < cap) {
        cap = st->skin_cap;
    }
    st->cap = cap;
    if (hard) {
        st->cause = ELDEN_GPU_R3B_CAUSE_HARD;
    } else if (st->skin_cap < st->step && st->skin_cap < st->top) {
        st->cause = (skin_valid && st->skin45) ? ELDEN_GPU_R3B_CAUSE_SKIN45
                  : (xo_valid && st->xo_hot) ? ELDEN_GPU_R3B_CAUSE_XO
                  : (skin_valid && st->skin25) ? ELDEN_GPU_R3B_CAUSE_SKIN25
                  : ELDEN_GPU_R3B_CAUSE_SKIN_UNKNOWN;
    } else if (st->step < st->top) {
        st->cause = ELDEN_GPU_R3B_CAUSE_LADDER;
    } else {
        st->cause = ELDEN_GPU_R3B_CAUSE_NONE;
    }
    st->last_ns = now_ns;
    return st->cap;
}

struct elden_gpu_bind_in {
    uint8_t voted;
    uint8_t cap;
    uint8_t top;
    uint8_t guard_cap;
    uint8_t guard_step;
    uint8_t guard_cause;
    uint8_t latched;
    uint8_t opened;
    uint8_t high;
    uint8_t external;
    const char *external_name;
    uint8_t knob;
    uint8_t boost;
};

static inline const char *elden_gpu_bind_name(const struct elden_gpu_bind_in *in)
{
    static const char *const kCauses[8] = {
        "top", "ladder", "skin25", "skin45", "xo", "skin-unknown", "hard", "skinband"
    };
    if (!in || !in->cap) {
        return "none";
    }
    const uint8_t cap = in->cap;
    if (in->guard_cap == cap || in->latched) {
        if (in->guard_cause == ELDEN_GPU_R3B_CAUSE_HARD || in->latched) {
            return in->opened ? "hard" : "startup";
        }
        if (!in->high && in->guard_step > cap) {
            return in->opened ? "hard" : "permit";
        }
    }
    if (in->external && in->external == cap) {
        return in->external_name ? in->external_name : "ceiling";
    }
    if (in->guard_cap == cap && in->guard_step == cap && cap < in->top) {
        return kCauses[in->guard_cause <= 7U ? in->guard_cause : 0U];
    }
    if (in->knob == cap && cap < in->top) {
        return "knob";
    }
    if (in->boost && in->boost == cap) {
        return "boostcap";
    }
    return (cap >= in->top) ? "top" : "other";
}

static inline const char *elden_gpu_bind_why(const struct elden_gpu_bind_in *in)
{
    if (!in) {
        return "none";
    }
    return (in->voted && in->voted < in->cap) ? "demand" : elden_gpu_bind_name(in);
}

/*
 * G12-DCVS: Pure-scalar GPU duty-cycle estimator replacing the broken `submits/60` proxy.
 * Uses real accumulated GPU active microseconds within the sampling window, plus an
 * outstanding-work saturation floor (heavy 3D frames have few submits/500ms at ~100% GPU load).
 */
static inline uint32_t elden_gpu_dcvs_estimate_busy_pct(uint64_t active_us,
                                                        uint64_t window_us,
                                                        uint32_t submits,
                                                        uint32_t outstanding)
{
    uint32_t duty_pct = 0U;
    if (window_us > 0ULL) {
        if (active_us >= window_us) {
            duty_pct = 100U;
        } else {
            duty_pct = (uint32_t)((active_us * 100ULL) / window_us);
        }
    }
    /* Heavy 3D/compute frames in-flight across a tick represent sustained GPU utilization. */
    if (outstanding && duty_pct < 90U) {
        duty_pct = 90U;
    }
    /* Fallback when only submit timestamps are available without active-span accumulation. */
    if (duty_pct == 0U && submits > 0U) {
        const uint32_t sub_pct = (submits >= 20U) ? 100U : (submits * 5U);
        if (sub_pct > duty_pct) {
            duty_pct = sub_pct;
        }
    }
    return (duty_pct > 100U) ? 100U : duty_pct;
}

/*
 * G12-DCVS: DDR bandwidth selector allowing high-OPP scaling above boot `init_bw`
 * up to `bw_count - 1`, while enforcing >= 2.78 GB/s scanout floor (idx >= 3 on SM8750)
 * whenever the display is active.
 */
static inline uint32_t elden_gpu_dcvs_select_bw(uint32_t want_opp,
                                                uint32_t eff_min,
                                                uint32_t top_opp,
                                                uint32_t init_bw,
                                                uint32_t bw_count,
                                                int display_active)
{
    if (bw_count <= 1U) {
        return 0U;
    }
    const uint32_t top_bw = bw_count - 1U;
    const uint32_t floor_bw = (top_bw >= ELDEN_GPU_DCVS_SCANOUT_BW_FLOOR_IDX)
                            ? ELDEN_GPU_DCVS_SCANOUT_BW_FLOOR_IDX : top_bw;
    const uint32_t safe_init = (init_bw <= top_bw) ? init_bw : top_bw;
    uint32_t bw = safe_init;
    if (want_opp >= top_opp || (top_opp >= 10U && want_opp >= 10U)) {
        bw = top_bw;
    } else if (want_opp >= 8U) {
        const uint32_t high_bw = (top_bw > 1U) ? (top_bw - 1U) : top_bw;
        bw = (high_bw > safe_init) ? high_bw : safe_init;
    } else if (want_opp >= eff_min) {
        bw = (safe_init >= floor_bw) ? safe_init : floor_bw;
    } else {
        bw = display_active ? floor_bw : (top_bw > 1U ? 1U : top_bw);
    }
    if (display_active && bw < floor_bw) {
        bw = floor_bw;
    }
    if (bw > top_bw) {
        bw = top_bw;
    }
    return bw;
}

static inline uint32_t elden_gpu_dcvs_select_bw_ex(uint32_t want_opp,
                                                   uint32_t eff_min,
                                                   uint32_t top_opp,
                                                   uint32_t init_bw,
                                                   uint32_t bw_count,
                                                   int display_active,
                                                   int isolated_idle)
{
    uint32_t bw = elden_gpu_dcvs_select_bw(want_opp, eff_min, top_opp, init_bw, bw_count, display_active);
    if (isolated_idle && bw_count > 1U) {
        const uint32_t top_bw = bw_count - 1U;
        const uint32_t floor_bw = (top_bw >= ELDEN_GPU_DCVS_SCANOUT_BW_FLOOR_IDX)
                                ? ELDEN_GPU_DCVS_SCANOUT_BW_FLOOR_IDX : top_bw;
        if (display_active && bw > floor_bw) bw = floor_bw;
        else if (!display_active && bw > 1U) bw = 1U;
    }
    return bw;
}

/*
 * G16.2-PWR-01: Pure-scalar isolated-frame detector (adapted from Baldur R177i gpu_idle_filter).
 * Returns 1 when a display-wait frame is isolated (no recent submit burst, no backlog, not heavy)
 * so DCVS avoids pinning high OPP and DDR 5333 MHz on idle 165 Hz display keepalives.
 */
static inline int elden_gpu_isolated_frame(uint64_t *last_disp_us,
                                           uint64_t now_us,
                                           uint32_t submits,
                                           uint32_t outstanding,
                                           int heavy)
{
    if (!last_disp_us) return 0;
    const uint64_t prev = *last_disp_us;
    *last_disp_us = now_us;
    if (heavy || outstanding || submits > 1U) return 0;
    if (!prev || now_us < prev) return 1;
    /* Isolated if separated by >= 50 ms from prior display/render frame. */
    return ((now_us - prev) >= 50000ULL) ? 1 : 0;
}

/*
 * Goal 14.2-Perf-B: Baldur gpu_ui_floor_ex recalibrated to SM8750 Adreno 830 14-OPP table.
 * Replaces fixed A840 MHz constants with explicit SM8750 OPP table lookup (display floor,
 * AC interactive floor, wake floor, peak OPP) and 64 ms battery quiet expiration.
 */
struct elden_gpu_ui_window {
    uint64_t last_submit_ns;
    uint64_t ui_until_ns;
    uint64_t wake_until_ns;
    uint64_t peak_until_ns;
    uint64_t display_until_ns;
    uint32_t streak;
};
static inline uint32_t elden_gpu_ui_floor_sm8750(struct elden_gpu_ui_window *ui,
                                                 const uint32_t *mhz_table,
                                                 uint32_t top_level,
                                                 uint64_t now_ns,
                                                 uint32_t kicks,
                                                 uint32_t submitted,
                                                 uint32_t depth,
                                                 uint64_t head_ns,
                                                 int heavy,
                                                 int on_battery)
{
    if (!ui || !mhz_table || top_level < 1U) return 0U;
    const uint64_t kGapNs = 90000000ULL;
    const uint64_t kUiHoldNs = 250000000ULL;
    const uint64_t kWakeNs = 120000000ULL;
    const uint64_t kDispHoldNs = 500000000ULL;
    const uint64_t kBattQuietNs = 64000000ULL;
    const uint32_t peak_hz = mhz_table[top_level];
    const uint32_t ui_hz = mhz_table[(top_level >= 8U) ? 8U : top_level];
    const uint32_t wake_hz = mhz_table[(top_level >= 6U) ? 6U : top_level];
    const uint32_t ac_disp_hz = mhz_table[(top_level >= 6U) ? 6U : top_level];
    const uint32_t ac_idle_hz = mhz_table[(top_level >= 5U) ? 5U : top_level];

    if (submitted) {
        const int sparse = ((kicks & 4U) != 0U) && submitted <= 2U && depth <= 1U && !heavy;
        const int repeat = ui->last_submit_ns && now_ns >= ui->last_submit_ns &&
                           (now_ns - ui->last_submit_ns <= kGapNs) &&
                           ((kicks & 8U) == 0U) && !sparse;
        if (!repeat) ui->streak = 0U;
        const uint32_t add = (submitted < 3U) ? submitted : 3U;
        ui->streak = (ui->streak + add > 3U) ? 3U : (ui->streak + add);
        const int light_start = on_battery && !depth && !heavy &&
                                now_ns >= ui->ui_until_ns && now_ns >= ui->peak_until_ns &&
                                now_ns >= ui->last_submit_ns &&
                                (now_ns - ui->last_submit_ns < 100000000ULL);
        if (repeat && ui->streak >= (light_start ? 3U : 2U)) {
            ui->ui_until_ns = now_ns + kUiHoldNs;
        }
        ui->last_submit_ns = now_ns;
        ui->wake_until_ns = now_ns + kWakeNs;
    }
    if ((kicks & 3U) != 0U) { /* TOUCH | DISPLAY */
        ui->ui_until_ns = now_ns + kUiHoldNs;
        ui->display_until_ns = now_ns + kDispHoldNs;
    }
    const int backlog = depth > ((kicks & 8U) ? 2U : 1U);
    if (heavy || backlog || head_ns >= 5500000ULL) {
        ui->peak_until_ns = now_ns + kWakeNs;
    }
    if (now_ns < ui->peak_until_ns) return peak_hz;
    if (on_battery && !depth && now_ns < ui->ui_until_ns &&
        now_ns >= ui->last_submit_ns &&
        now_ns - ui->last_submit_ns >= kBattQuietNs &&
        (ui->ui_until_ns - now_ns) <= (kUiHoldNs - kBattQuietNs)) {
        ui->ui_until_ns = 0ULL;
    }
    if (now_ns < ui->ui_until_ns) return ui_hz;
    if (now_ns < ui->wake_until_ns) return wake_hz;
    if (!on_battery) return (now_ns < ui->display_until_ns) ? ac_disp_hz : ac_idle_hz;
    return 0U;
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_GPU_DCVS_POLICY_H */
