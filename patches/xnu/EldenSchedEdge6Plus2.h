/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 47 Pack #40 (PLAN A8): Y700 Elden (SM8750 6x Oryon-M + 2x Oryon-L, 21H461)
 * Pure-Scalar Dual-Cluster sched_edge Role & 250 ms GPU Render Lease Policy.
 *
 * Strictly SM8750 6+2 (CPU 0..5 Oryon-M d0, CPU 6..7 Oryon-L d1 mask 0xC0U).
 * Never copies 3-cluster masks (0xBFu / 0x9Fu) or charger PMIC/UCSI writes.
 * Coexists cleanly with EldenSchedClutchPolicy.h (Wave 30b/30s2).
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_SCHED_EDGE_6PLUS2_H
#define ELDEN_SCHED_EDGE_6PLUS2_H

#include <stdbool.h>
#include <stdint.h>
#include "EldenSchedClutchPolicy.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_EDGE_SILVER_START_CPU     0U
#define ELDEN_EDGE_SILVER_END_CPU       5U
#define ELDEN_EDGE_PRIME_PRIMARY_CPU    6U
#define ELDEN_EDGE_PRIME_SECONDARY_CPU  7U
#define ELDEN_EDGE_PRIME_CPU_MASK       0xC0U
#define ELDEN_EDGE_GPU_LEASE_SLOTS      64U
#define ELDEN_EDGE_GPU_LEASE_MS         250ULL

typedef enum {
    EldenPrimeRoleBg       = 0, /* DF / UT / BG / idle -> stay on 6x Oryon-M */
    EldenPrimeRoleFg       = 1, /* FG / IN -> P-preferred, E-spill allowed */
    EldenPrimeRoleCritical = 2, /* THREAD_GROUP_FLAGS_CRITICAL (WindowServer) -> sibling Prime or P */
    EldenPrimeRoleRender   = 3, /* Active 250ms GPU render thread -> Prime bound_runq */
} EldenPrimeRole;

struct elden_gpu_render_slot {
    uint64_t tid;
    uint64_t tg_id;
    uint64_t expire_abs;
    uint32_t seq;
};

static inline bool elden_edge_is_prime_cpu(uint32_t cpu_id)
{
    return (cpu_id == ELDEN_EDGE_PRIME_PRIMARY_CPU ||
            cpu_id == ELDEN_EDGE_PRIME_SECONDARY_CPU);
}

static inline bool elden_edge_is_silver_cpu(uint32_t cpu_id)
{
    return cpu_id <= ELDEN_EDGE_SILVER_END_CPU;
}

/*
 * 21H461 sched_edge E-cluster/P-cluster bucket routing:
 *   - UT (3) / BG (4) prefer Oryon-M (E-cluster)
 *   - FG (0) / IN (1) / DF (2) prefer Oryon-L (P-cluster) when AMP is active
 */
static inline bool elden_edge_bucket_prefers_p(uint32_t sched_bucket)
{
    return sched_bucket <= (uint32_t)EldenBucketDF;
}

/*
 * Prevent FG/IN UI buckets (< DF) from migrating or being stolen down to Oryon-M.
 */
static inline bool elden_edge_ui_bucket_stays_on_p(bool dst_is_e_cluster,
                                                   uint32_t sched_bucket)
{
    return dst_is_e_cluster && (sched_bucket < (uint32_t)EldenBucketDF);
}

/*
 * Classify thread role for 6+2 scheduling:
 *   role 3: active GPU render lease hit
 *   role 2: critical thread group (WindowServer / compositor)
 *   role 1: foreground/interactive priority (sched_pri >= basepri_fg)
 *   role 0: background / utility / default
 */
static inline EldenPrimeRole elden_edge_classify_role(bool gpu_lease_active,
                                                      bool tg_critical,
                                                      int sched_pri,
                                                      int basepri_fg)
{
    if (gpu_lease_active) {
        return EldenPrimeRoleRender;
    }
    if (tg_critical) {
        return EldenPrimeRoleCritical;
    }
    if (sched_pri >= basepri_fg) {
        return EldenPrimeRoleFg;
    }
    return EldenPrimeRoleBg;
}

/*
 * Lock-free seq-lock slot update called from EldenGpu submit ioctl hook.
 */
static inline void elden_edge_note_gpu_render_slot(struct elden_gpu_render_slot *slots,
                                                   uint64_t tid,
                                                   uint64_t tg_id,
                                                   uint64_t now_abs,
                                                   uint64_t lease_abs)
{
    if (!slots || !tid) {
        return;
    }
    const uint32_t idx = (uint32_t)((tid ^ (tid >> 6)) & (ELDEN_EDGE_GPU_LEASE_SLOTS - 1U));
    struct elden_gpu_render_slot *s = &slots[idx];
    uint32_t seq = __atomic_load_n(&s->seq, __ATOMIC_RELAXED);
    bool claimed = false;
    for (unsigned spin = 0; spin < 64U; ++spin) {
        if (seq & 1U) {
#if defined(__aarch64__)
            __asm__ volatile("yield" ::: "memory");
#endif
            seq = __atomic_load_n(&s->seq, __ATOMIC_RELAXED);
            continue;
        }
        if (__atomic_compare_exchange_n(&s->seq, &seq, seq + 1U, false,
                                        __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) {
            claimed = true;
            break;
        }
    }
    if (!claimed) {
        return;
    }
    /* R2-CPU-06: Full fence prevents payload stores from hoisting ahead of odd seq on ARM64. */
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    s->tid = tid;
    s->tg_id = tg_id;
    s->expire_abs = now_abs + lease_abs;
    __atomic_store_n(&s->seq, seq + 2U, __ATOMIC_RELEASE);
}

static inline bool elden_edge_gpu_render_active(const struct elden_gpu_render_slot *slots,
                                                uint64_t tid,
                                                uint64_t now_abs)
{
    if (!slots || !tid) {
        return false;
    }
    const uint32_t idx = (uint32_t)((tid ^ (tid >> 6)) & (ELDEN_EDGE_GPU_LEASE_SLOTS - 1U));
    const struct elden_gpu_render_slot *s = &slots[idx];
    for (unsigned attempt = 0; attempt < 2U; ++attempt) {
        const uint32_t s0 = __atomic_load_n(&s->seq, __ATOMIC_ACQUIRE);
        if (s0 & 1U) {
#if defined(__aarch64__)
            __asm__ volatile("yield" ::: "memory");
#endif
            continue;
        }
        const uint64_t slot_tid = s->tid;
        const uint64_t expire = s->expire_abs;
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        const uint32_t s1 = __atomic_load_n(&s->seq, __ATOMIC_ACQUIRE);
        if (s0 == s1) {
            return (slot_tid == tid) && (now_abs <= expire);
        }
#if defined(__aarch64__)
        __asm__ volatile("yield" ::: "memory");
#endif
    }
    return false;
}

/*
 * Select target Prime CPU on 6+2:
 *   - role 3 (GPU render): primary Prime CPU 6
 *   - role 2 (WindowServer/critical): sibling Prime CPU 7 when CPU 6 holds active render
 */
static inline uint32_t elden_edge_preferred_prime_cpu(EldenPrimeRole role,
                                                      bool render_active_on_primary)
{
    if (role == EldenPrimeRoleRender) {
        return ELDEN_EDGE_PRIME_PRIMARY_CPU;
    }
    if (role == EldenPrimeRoleCritical && render_active_on_primary) {
        return ELDEN_EDGE_PRIME_SECONDARY_CPU;
    }
    return ELDEN_EDGE_PRIME_PRIMARY_CPU;
}

/*
 * When ep_bg_keep is enabled and a GPU render lease is active, block idle
 * Oryon-L Prime cores from stealing UT/BG work off Oryon-M.
 */
static inline bool elden_edge_allow_p_steal_from_e(bool ep_bg_keep,
                                                   bool any_gpu_render_active,
                                                   uint32_t sched_bucket)
{
    if (ep_bg_keep && any_gpu_render_active && sched_bucket >= (uint32_t)EldenBucketUT) {
        return false;
    }
    return true;
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_SCHED_EDGE_6PLUS2_H */
