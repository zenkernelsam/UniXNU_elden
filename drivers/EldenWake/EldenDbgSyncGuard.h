/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2: spindump/stackshot parked-CPU debugger sync guard.
 *
 * Addresses upstream `DebuggerXCallEnter>Debugger synch pending on cpu 3..7`
 * panic (12.5 ms XNU debug_ack_timeout) when CPUs are parked in deep PSCI
 * sleep states (> C4). Implements:
 *   1. TOCTOU-free atomic `deepIdleMask` mark + `mp_kdp_trap` re-check before
 *      entering any state deeper than C4.
 *   2. Bounded pre-wake SGI loop: 2 ms resend interval, 50 ms hard cap
 *      (<= 25 resends), recording dbg_wake / dbg_to / dbg_skip / dbg_most_us.
 *
 * Pure scalar C/C++, 0 FP/SIMD, host-testable under ASan/UBSan.
 */
#ifndef ELDEN_DBG_SYNC_GUARD_H
#define ELDEN_DBG_SYNC_GUARD_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_DBG_SYNC_CAP_US       50000ULL /* 50 ms hard cap */
#define ELDEN_DBG_SYNC_RESEND_US     2000ULL /* 2 ms SGI resend interval */
#define ELDEN_DBG_SYNC_MAX_RESENDS     25U

typedef struct {
    volatile uint32_t deep_idle_mask;
    volatile uint64_t dbg_wake;
    volatile uint64_t dbg_to;
    volatile uint64_t dbg_skip;
    volatile uint64_t dbg_most_us;
} EldenDbgSyncState;

typedef struct {
    void *ctx;
    uint64_t (*now_us)(void *ctx);
    void (*send_sgi_mask)(void *ctx, uint32_t target_mask);
    void (*pause_hint)(void *ctx);
} EldenDbgSyncOps;

static inline bool elden_dbg_sync_kdp_active(const volatile uint32_t *mp_kdp_trap_ptr) {
    return (mp_kdp_trap_ptr != NULL) &&
           (__atomic_load_n(mp_kdp_trap_ptr, __ATOMIC_ACQUIRE) != 0U);
}

/* Called on idle CPU before entering a state deeper than C4.
 * Returns false (abort deep idle -> stay in WFI/C4) if debugger trap is active. */
static inline bool elden_dbg_sync_enter_deep(EldenDbgSyncState *st,
                                             uint32_t cpu_slot,
                                             const volatile uint32_t *mp_kdp_trap_ptr) {
    if (!st || cpu_slot >= 32U) return false;
    if (elden_dbg_sync_kdp_active(mp_kdp_trap_ptr)) {
        __atomic_fetch_add(&st->dbg_skip, 1ULL, __ATOMIC_RELAXED);
        return false;
    }
    const uint32_t bit = 1U << cpu_slot;
    __atomic_fetch_or(&st->deep_idle_mask, bit, __ATOMIC_SEQ_CST);
    /* Re-check after publishing deep_idle_mask to close TOCTOU with signalCPU(). */
    if (elden_dbg_sync_kdp_active(mp_kdp_trap_ptr)) {
        __atomic_fetch_and(&st->deep_idle_mask, ~bit, __ATOMIC_SEQ_CST);
        __atomic_fetch_add(&st->dbg_skip, 1ULL, __ATOMIC_RELAXED);
        return false;
    }
    return true;
}

static inline void elden_dbg_sync_exit_deep(EldenDbgSyncState *st, uint32_t cpu_slot) {
    if (!st || cpu_slot >= 32U) return;
    __atomic_fetch_and(&st->deep_idle_mask, ~(1U << cpu_slot), __ATOMIC_SEQ_CST);
}

/* Called by signalCPU() when mp_kdp_trap != 0 before delivering debugger IPI.
 * Returns the residual still-parked mask (0 == all peers woke cleanly). */
static inline uint32_t elden_dbg_sync_prewake(EldenDbgSyncState *st,
                                              uint32_t self_slot,
                                              const EldenDbgSyncOps *ops) {
    if (!st || !ops || !ops->now_us || !ops->send_sgi_mask) return 0U;
    const uint32_t self_bit = (self_slot < 32U) ? (1U << self_slot) : 0U;
    uint32_t pending = __atomic_load_n(&st->deep_idle_mask, __ATOMIC_SEQ_CST) & ~self_bit;
    if (pending == 0U) return 0U;

    const uint64_t t0 = ops->now_us(ops->ctx);
    uint64_t last_send = t0;
    uint32_t resends = 0U;
    ops->send_sgi_mask(ops->ctx, pending);
    __atomic_fetch_add(&st->dbg_wake, 1ULL, __ATOMIC_RELAXED);

    for (;;) {
        pending = __atomic_load_n(&st->deep_idle_mask, __ATOMIC_SEQ_CST) & ~self_bit;
        if (pending == 0U) break;
        const uint64_t now = ops->now_us(ops->ctx);
        const uint64_t elapsed = (now >= t0) ? (now - t0) : 0ULL;
        if (elapsed >= ELDEN_DBG_SYNC_CAP_US) {
            __atomic_fetch_add(&st->dbg_to, 1ULL, __ATOMIC_RELAXED);
            break;
        }
        if ((now >= last_send) && (now - last_send >= ELDEN_DBG_SYNC_RESEND_US) &&
            resends < ELDEN_DBG_SYNC_MAX_RESENDS) {
            ops->send_sgi_mask(ops->ctx, pending);
            last_send = now;
            resends++;
        }
        if (ops->pause_hint) ops->pause_hint(ops->ctx);
    }

    const uint64_t t1 = ops->now_us(ops->ctx);
    const uint64_t dur = (t1 >= t0) ? (t1 - t0) : 0ULL;
    uint64_t prev_max = __atomic_load_n(&st->dbg_most_us, __ATOMIC_RELAXED);
    while (dur > prev_max &&
           !__atomic_compare_exchange_n(&st->dbg_most_us, &prev_max, dur,
                                        true, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
    }
    return pending;
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DBG_SYNC_GUARD_H */
