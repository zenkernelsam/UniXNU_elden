/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Multi-source read-only ThermalLevel fusion + safe IOPM warning gating
 * (ported from UniXNU-sheng PR #171 711e354, adapted for SM8750 4-controller TSENS).
 */
#ifndef ELDEN_TSENS_LEVEL_H
#define ELDEN_TSENS_LEVEL_H
#include "EldenTsensProbe.h"

enum {
    ELDEN_LEVEL_SEL_COUNT = 0,
    ELDEN_LEVEL_SEL_KEYS = 1,
    ELDEN_LEVEL_SEL_VALUES = 2,
    ELDEN_LEVEL_SEL_WRITE = 3,
    ELDEN_LEVEL_SELECTORS = 4,
    ELDEN_LEVEL_SLOTS = 15,
    ELDEN_LEVEL_ARRAY_BYTES = 4 * ELDEN_LEVEL_SLOTS,
    ELDEN_LEVEL_WRITE_BYTES = 88,
    ELDEN_LEVEL_WRITE_PAIRS = 5,
    ELDEN_LEVEL_KEYS = 1
};
#define ELDEN_LEVEL_KEY_MTPL 0x6d54504cu /* 'mTPL' */
#define ELDEN_LEVEL_ENTITLEMENT "com.apple.private.smcsensor.user-access"

enum {
    ELDEN_LEVEL_NOMINAL = 0,
    ELDEN_LEVEL_MODERATE = 1,
    ELDEN_LEVEL_HEAVY = 2,
    ELDEN_LEVEL_TRAPPING = 3,
    ELDEN_LEVEL_SLEEPING = 4
};

enum {
    ELDEN_LEVEL_INPUTS = 3,
    ELDEN_LEVEL_TRIPS = 3,
    ELDEN_LEVEL_STALE_ROUNDS = 3
};

struct elden_thermal_trip {
    int32_t mc;
    int32_t hysteresis_mc;
};

static const uint8_t elden_level_input_group[ELDEN_LEVEL_INPUTS] = {
    ELDEN_THERMAL_GROUP_CPU_D0,
    ELDEN_THERMAL_GROUP_CPU_D1,
    ELDEN_THERMAL_GROUP_GPU
};

static const struct elden_thermal_trip elden_cpu_trips[ELDEN_LEVEL_TRIPS] = {
    {90000, 2000}, {95000, 2000}, {105000, 1000}
};
static const struct elden_thermal_trip elden_gpu_trips[ELDEN_LEVEL_TRIPS] = {
    {85000, 1000}, {90000, 1000}, {105000, 1000}
};
static const struct elden_thermal_trip elden_cpuss_trips[ELDEN_LEVEL_TRIPS] = {
    {85000, 2000}, {92000, 2000}, {105000, 1000}
};
static const struct elden_thermal_trip elden_other_trips[ELDEN_LEVEL_TRIPS] = {
    {75000, 2000}, {85000, 2000}, {100000, 1000}
};
static const struct elden_thermal_trip elden_batt_trips[ELDEN_LEVEL_TRIPS] = {
    {43000, 1000}, {46000, 1000}, {49000, 1000}
};

enum {
    ELDEN_LEVEL_SOC_CRIT_MC = 108000,
    ELDEN_LEVEL_SOC_CRIT_RESUME_MC = 100000,
    ELDEN_LEVEL_BATT_CRIT_MC = 52000,
    ELDEN_LEVEL_BATT_CRIT_RESUME_MC = 48000
};
#define ELDEN_LEVEL_CRIT_HOLD_NS 3000000000ULL

static inline const struct elden_thermal_trip *elden_level_trips_of(unsigned input) {
    return elden_level_input_group[input] == ELDEN_THERMAL_GROUP_GPU ? elden_gpu_trips : elden_cpu_trips;
}

static inline unsigned elden_level_input(unsigned crossed, int32_t mc, const struct elden_thermal_trip *trips) {
    unsigned level = 0;
    if (mc == ELDEN_THERMAL_NONE) return 0;
    for (unsigned t = 0; t < ELDEN_LEVEL_TRIPS; ++t) {
        const int32_t threshold = crossed > t ? trips[t].mc - trips[t].hysteresis_mc : trips[t].mc;
        if (mc < threshold) break;
        level = t + 1;
    }
    return level;
}

/* Safe IOPM warning mapping: NOMINAL/MODERATE/HEAVY stay 0 (kIOPMThermalLevelNormal)
 * to avoid spurious ThermalTrap popups; only TRAPPING (100) and SLEEPING (110) warn. */
static inline uint32_t elden_level_iopm_warning(unsigned level) {
    switch (level) {
    case ELDEN_LEVEL_TRAPPING: return 100u;
    case ELDEN_LEVEL_SLEEPING: return 110u;
    default: return 0u;
    }
}

struct elden_thermal_level_state {
    uint8_t crossed[ELDEN_LEVEL_INPUTS];
    int32_t mc[ELDEN_LEVEL_INPUTS];
    uint8_t level, highest;
    uint32_t rounds, changes;
    uint32_t last_samples, same_samples, stale;
};

struct elden_thermal_level_ext_state {
    uint8_t cpuss_crossed;
    uint8_t other_crossed;
    uint8_t batt_crossed;
    uint8_t crit_active;
    uint8_t sleeping;
    int32_t cpuss_mc;
    int32_t other_mc;
    int32_t batt_mc;
    int32_t chg_level;
    uint64_t crit_since_ns;
};

struct elden_thermal_level_ext_input {
    int32_t batt_centi_c;
    int batt_valid;
    int32_t chg_thermal_level;
    int chg_valid;
    uint64_t now_ns;
};

static inline void elden_level_init(struct elden_thermal_level_state *s) {
    for (unsigned i = 0; i < ELDEN_LEVEL_INPUTS; ++i) {
        s->crossed[i] = 0;
        s->mc[i] = ELDEN_THERMAL_NONE;
    }
    s->level = s->highest = 0;
    s->rounds = s->changes = s->last_samples = s->same_samples = s->stale = 0;
}

static inline void elden_level_ext_init(struct elden_thermal_level_ext_state *ext) {
    ext->cpuss_crossed = ext->other_crossed = ext->batt_crossed = 0;
    ext->crit_active = ext->sleeping = 0;
    ext->cpuss_mc = ext->other_mc = ext->batt_mc = ELDEN_THERMAL_NONE;
    ext->chg_level = -1;
    ext->crit_since_ns = 0ull;
}

static inline unsigned elden_level_step(struct elden_thermal_level_state *s,
                                        const int32_t groups[ELDEN_THERMAL_GROUPS],
                                        int sampled, uint32_t samples) {
    if (s->rounds && samples == s->last_samples) {
        if (s->same_samples < ELDEN_LEVEL_STALE_ROUNDS) s->same_samples++;
    } else {
        s->same_samples = 0;
    }
    s->last_samples = samples;
    const int usable = sampled && s->same_samples < ELDEN_LEVEL_STALE_ROUNDS;
    unsigned level = 0;
    for (unsigned i = 0; i < ELDEN_LEVEL_INPUTS; ++i) {
        if (usable) {
            const int32_t mc = groups[elden_level_input_group[i]];
            s->mc[i] = mc;
            s->crossed[i] = (uint8_t)elden_level_input(s->crossed[i], mc, elden_level_trips_of(i));
        } else {
            /* R8-PWR-01: Fail-closed on TSENS stall — preserve active thermal trips instead of clearing to NOMINAL. */
            s->mc[i] = ELDEN_THERMAL_NONE;
            if (s->rounds == 0u) s->crossed[i] = 0u;
        }
        if (s->crossed[i] > level) level = s->crossed[i];
    }
    if (!usable) s->stale++;
    if (level != s->level) s->changes++;
    if (level > s->highest) s->highest = (uint8_t)level;
    s->level = (uint8_t)level;
    s->rounds++;
    return level;
}

static inline unsigned elden_level_step_ext(struct elden_thermal_level_state *s,
                                            struct elden_thermal_level_ext_state *ext,
                                            const int32_t groups[ELDEN_THERMAL_GROUPS],
                                            int sampled, uint32_t samples,
                                            const struct elden_thermal_level_ext_input *in) {
    const uint8_t prev_level = s->level;
    const uint32_t prev_changes = s->changes;
    unsigned level = elden_level_step(s, groups, sampled, samples);
    const int tsens_usable = sampled && s->same_samples < ELDEN_LEVEL_STALE_ROUNDS;

    const int32_t cpuss_mc = tsens_usable ? groups[ELDEN_THERMAL_GROUP_CPUSS] : ELDEN_THERMAL_NONE;
    const int32_t other_mc = tsens_usable ? groups[ELDEN_THERMAL_GROUP_OTHER] : ELDEN_THERMAL_NONE;
    ext->cpuss_mc = cpuss_mc;
    ext->other_mc = other_mc;
    if (tsens_usable) {
        ext->cpuss_crossed = (uint8_t)elden_level_input(ext->cpuss_crossed, cpuss_mc, elden_cpuss_trips);
        ext->other_crossed = (uint8_t)elden_level_input(ext->other_crossed, other_mc, elden_other_trips);
    } else if (s->rounds <= 1u) {
        ext->cpuss_crossed = 0u;
        ext->other_crossed = 0u;
    }
    if (ext->cpuss_crossed > level) level = ext->cpuss_crossed;
    if (ext->other_crossed > level) level = ext->other_crossed;

    int32_t batt_mc = ELDEN_THERMAL_NONE;
    if (in && in->batt_valid && in->batt_centi_c > -4000) {
        /* X-03: Clamp >= 90.0 C readings to 90000 mC (fail-closed batt_crit=1) instead of dropping. */
        batt_mc = (in->batt_centi_c >= 9000) ? 90000 : (in->batt_centi_c * 10);
    }
    ext->batt_mc = batt_mc;
    if (batt_mc != ELDEN_THERMAL_NONE) {
        ext->batt_crossed = (uint8_t)elden_level_input(ext->batt_crossed, batt_mc, elden_batt_trips);
    } else if (s->rounds <= 1u) {
        ext->batt_crossed = 0u;
    }
    if (ext->batt_crossed > level) level = ext->batt_crossed;

    if (in && in->chg_valid && in->chg_thermal_level >= 0 && in->chg_thermal_level <= 10) {
        ext->chg_level = in->chg_thermal_level;
        unsigned chg_lvl = 0;
        if (in->chg_thermal_level >= 3) chg_lvl = ELDEN_LEVEL_TRAPPING;
        else if (in->chg_thermal_level >= 2) chg_lvl = ELDEN_LEVEL_HEAVY;
        else if (in->chg_thermal_level >= 1) chg_lvl = ELDEN_LEVEL_MODERATE;
        if (chg_lvl > level) level = chg_lvl;
    } else {
        ext->chg_level = -1;
    }

    int32_t soc_max_mc = ELDEN_THERMAL_NONE;
    if (tsens_usable) {
        const uint8_t soc_groups[5] = {
            ELDEN_THERMAL_GROUP_CPU_D0,
            ELDEN_THERMAL_GROUP_CPU_D1,
            ELDEN_THERMAL_GROUP_CPUSS,
            ELDEN_THERMAL_GROUP_GPU,
            ELDEN_THERMAL_GROUP_OTHER
        };
        for (unsigned i = 0; i < 5; ++i) {
            const int32_t mc = groups[soc_groups[i]];
            if (mc != ELDEN_THERMAL_NONE && (soc_max_mc == ELDEN_THERMAL_NONE || mc > soc_max_mc))
                soc_max_mc = mc;
        }
    }

    const int soc_crit = soc_max_mc != ELDEN_THERMAL_NONE && soc_max_mc >= ELDEN_LEVEL_SOC_CRIT_MC;
    const int batt_crit = batt_mc != ELDEN_THERMAL_NONE && batt_mc >= ELDEN_LEVEL_BATT_CRIT_MC;
    /* R8-PWR-01: Never treat stalled/missing TSENS or missing hot battery telemetry as safe to exit SLEEPING. */
    const int soc_safe = tsens_usable && soc_max_mc != ELDEN_THERMAL_NONE && soc_max_mc < ELDEN_LEVEL_SOC_CRIT_RESUME_MC;
    const int batt_safe = (batt_mc != ELDEN_THERMAL_NONE)
        ? (batt_mc < ELDEN_LEVEL_BATT_CRIT_RESUME_MC)
        : (ext->batt_crossed == 0u);
    const uint64_t now_ns = in ? in->now_ns : 0ull;

    if (soc_crit || batt_crit) {
        if (!ext->crit_active) {
            ext->crit_active = 1u;
            ext->crit_since_ns = now_ns;
        } else if (now_ns >= ext->crit_since_ns && (now_ns - ext->crit_since_ns) >= ELDEN_LEVEL_CRIT_HOLD_NS) {
            ext->sleeping = 1u;
        }
    } else if (!ext->sleeping) {
        ext->crit_active = 0u;
        ext->crit_since_ns = 0ull;
    } else if (soc_safe && batt_safe) {
        ext->sleeping = 0u;
        ext->crit_active = 0u;
        ext->crit_since_ns = 0ull;
    }

    if (ext->sleeping && level < ELDEN_LEVEL_SLEEPING) level = ELDEN_LEVEL_SLEEPING;

    s->level = (uint8_t)level;
    if (level > s->highest) s->highest = (uint8_t)level;
    s->changes = prev_changes + (level != prev_level ? 1u : 0u);
    return level;
}

/* Goal 16.2A (G16.2-CPU-01): Pure-scalar PressureFilter (3s fair enter / 1s deep-fair / 5s exit).
 * Hardware throttling remains 0-ms immediate at 85 C; TRAPPING/SLEEPING escalate immediately (0 ms). */
#define ELDEN_PRESSURE_FAIR_ENTER_MS      3000ULL
#define ELDEN_PRESSURE_DEEP_FAIR_ENTER_MS 1000ULL
#define ELDEN_PRESSURE_STAGE_EXIT_MS      5000ULL
#define ELDEN_PRESSURE_DEEP_FAIR_PCT      85U

struct elden_pressure_filter {
    uint8_t published;
    uint8_t pending;
    uint8_t pending_stage;
    uint64_t pending_since_ms;
};

static inline void elden_pressure_filter_init(struct elden_pressure_filter *f) {
    if (!f) return;
    f->published = ELDEN_LEVEL_NOMINAL;
    f->pending = 0u;
    f->pending_stage = ELDEN_LEVEL_NOMINAL;
    f->pending_since_ms = 0ULL;
}

static inline uint8_t elden_pressure_filter_update(struct elden_pressure_filter *f,
                                                   uint8_t raw_stage,
                                                   uint32_t raw_speed_limit_pct,
                                                   int xo_passive,
                                                   uint64_t now_ms,
                                                   uint32_t *out_speed_limit_pct) {
    if (!f) {
        if (out_speed_limit_pct) *out_speed_limit_pct = raw_speed_limit_pct;
        return raw_stage;
    }
    if (raw_stage >= ELDEN_LEVEL_TRAPPING && raw_stage > f->published) {
        f->published = raw_stage;
        f->pending = 0u;
        if (out_speed_limit_pct) *out_speed_limit_pct = raw_speed_limit_pct;
        return f->published;
    }
    if (raw_stage == f->published) {
        f->pending = 0u;
    } else if (raw_stage > f->published) {
        const uint64_t dwell_ms = (xo_passive || raw_speed_limit_pct <= ELDEN_PRESSURE_DEEP_FAIR_PCT)
            ? ELDEN_PRESSURE_DEEP_FAIR_ENTER_MS : ELDEN_PRESSURE_FAIR_ENTER_MS;
        if (!f->pending || f->pending_stage != raw_stage || now_ms < f->pending_since_ms) {
            f->pending = 1u;
            f->pending_stage = raw_stage;
            f->pending_since_ms = now_ms;
        } else if (now_ms - f->pending_since_ms >= dwell_ms) {
            f->published = raw_stage;
            f->pending = 0u;
        }
    } else {
        if (!f->pending || f->pending_stage >= f->published || now_ms < f->pending_since_ms) {
            f->pending = 1u;
            f->pending_stage = raw_stage;
            f->pending_since_ms = now_ms;
        } else {
            f->pending_stage = raw_stage;
            if (now_ms - f->pending_since_ms >= ELDEN_PRESSURE_STAGE_EXIT_MS) {
                f->published = raw_stage;
                f->pending = 0u;
            }
        }
    }
    if (out_speed_limit_pct) {
        *out_speed_limit_pct = (f->published == ELDEN_LEVEL_NOMINAL) ? 100u : raw_speed_limit_pct;
    }
    return f->published;
}
#endif
