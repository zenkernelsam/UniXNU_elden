/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-12 (Wave 30b): Y700 Elden (SM8750 8-core Oryon / xnu-10063.141.1)
 * sched_clutch Boot DF Starvation Cap & 16-bit ASID / Local TLB Flush Policy.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_SCHED_CLUTCH_POLICY_H
#define ELDEN_SCHED_CLUTCH_POLICY_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_HAS_16BIT_ASID                1U
#define ELDEN_SM8750_CPU_COUNT              8U
#define ELDEN_SM8750_PRIME_MASK             0xC0ULL /* CPU 6..7 Oryon-L 4.32 GHz */
#define ELDEN_SM8750_SILVER_MASK            0x3FULL /* CPU 0..5 Oryon-M 3.53 GHz */
#define ELDEN_CLUTCH_CRITICAL_FLOOR_FG      12U
#define ELDEN_CLUTCH_CRITICAL_FLOOR_IN      10U
#define ELDEN_CLUTCH_CRITICAL_FLOOR_DF      8U

/* Aligned with 21H461 XNU TH_BUCKET_* and EldenBaldurEdge.h (single source of truth). */
typedef enum {
    EldenBucketFixpri = 0,
    EldenBucketFG = 1,
    EldenBucketIN = 2,
    EldenBucketDF = 3,
    EldenBucketUT = 4,
    EldenBucketBG = 5,
} EldenClutchBucket;

/*
 * Caps pending ageout bucket_load to 2 * pset_cpu_count (per-pset, multi-cluster safe),
 * preventing boot concurrency storms from stretching Default(DF) ageout past 123 ms.
 */
static inline uint32_t elden_sched_clutch_capped_load(uint32_t raw_load, uint32_t pset_cpu_count) {
    uint32_t cpus = (pset_cpu_count > 0U) ? pset_cpu_count : 1U;
    uint32_t cap = cpus * 2U;
    return (raw_load > cap) ? cap : raw_load;
}

static inline uint32_t elden_sched_clutch_apply_critical_floor(EldenClutchBucket bucket,
                                                               bool tg_critical,
                                                               uint32_t score) {
    if (!tg_critical) {
        return score;
    }
    uint32_t floor_val = 0U;
    if (bucket == EldenBucketFG) floor_val = ELDEN_CLUTCH_CRITICAL_FLOOR_FG;
    else if (bucket == EldenBucketIN) floor_val = ELDEN_CLUTCH_CRITICAL_FLOOR_IN;
    else if (bucket == EldenBucketDF) floor_val = ELDEN_CLUTCH_CRITICAL_FLOOR_DF;
    return (score < floor_val) ? floor_val : score;
}

static inline bool elden_idle_resume_use_local_tlb_flush(bool has_16bit_asid) {
    return has_16bit_asid;
}

/*
 * Opt-in SM8750 6+2 single-pset Prime-first idle CPU selector (elden-prime-first=1/2).
 * eligible=true for non-RT unbound FIXPRI/FG/IN/DF threads (th_sched_bucket <= TH_BUCKET_SHARE_DF).
 * Keeps hint_cpu if it is already an idle Prime core to preserve L1/L2 locality;
 * otherwise selects CPU 6 then CPU 7, or returns -1 to fall through to choose_processor().
 */
static inline int elden_sched_clutch_choose_prime_idle(uint64_t idle_primary_map,
                                                       bool eligible,
                                                       int hint_cpu) {
    if (!eligible) {
        return -1;
    }
    const uint64_t prime_idle = idle_primary_map & ELDEN_SM8750_PRIME_MASK;
    if (prime_idle == 0ULL) {
        return -1;
    }
    if (hint_cpu >= 6 && hint_cpu <= 7 && (prime_idle & (1ULL << (unsigned)hint_cpu)) != 0ULL) {
        return hint_cpu;
    }
    if ((prime_idle & (1ULL << 6U)) != 0ULL) {
        return 6;
    }
    if ((prime_idle & (1ULL << 7U)) != 0ULL) {
        return 7;
    }
    return -1;
}

/*
 * Opt-in mode 2: when a non-RT unbound FG/IN/DF thread is currently running on a Silver core
 * (CPU 0..5) and a Prime core (CPU 6..7) is idle, request preemption so it re-dispatches to Prime.
 */
static inline bool elden_sched_clutch_avoid_silver_for_prime(int mode,
                                                             uint32_t cur_cpu_id,
                                                             bool eligible,
                                                             uint64_t idle_primary_map) {
    if (mode < 2 || !eligible || cur_cpu_id > 5U) {
        return false;
    }
    return (idle_primary_map & ELDEN_SM8750_PRIME_MASK) != 0ULL;
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_SCHED_CLUTCH_POLICY_H */
