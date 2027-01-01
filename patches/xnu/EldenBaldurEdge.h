/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 14.2-Perf-A: Selective Baldur Edge + 96 ms TTL DEFAULT-QoS Prime promotion contract.
 * Adapted from UniXNU-baldur 0018-baldur-edge.patch & 0022-baldur-edge-default-prime.patch
 * for SM8750P 6+2 (CPU 0..5 Oryon-M, CPU 6..7 Oryon-L) on 21H461 sched_clutch.c. */
#ifndef ELDEN_BALDUR_EDGE_H
#define ELDEN_BALDUR_EDGE_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_BALDUR_EDGE_TTL_MS      96ULL
#define ELDEN_BALDUR_EDGE_MODE_AC     1U
#define ELDEN_BALDUR_EDGE_MODE_BATT   2U
#define ELDEN_BALDUR_EDGE_MODE_LEGACY 3U

/* Thread group IDs / buckets matching 21H461 XNU ABI (verified symbolically). */
#define ELDEN_TG_FLAG_EFFICIENT   (1U << 2)
#define ELDEN_TG_FLAG_CRITICAL    (1U << 4)
#define ELDEN_TG_FLAG_UI_APP      (1U << 6)
#define ELDEN_TG_FLAG_GAME_MODE   (1U << 8)

#define ELDEN_BUCKET_FIXPRI       0U
#define ELDEN_BUCKET_SHARE_FG     1U
#define ELDEN_BUCKET_SHARE_IN     2U
#define ELDEN_BUCKET_SHARE_DF     3U
#define ELDEN_BUCKET_SHARE_UT     4U
#define ELDEN_BUCKET_SHARE_BG     5U

/* Packs expiring absolute deadline with mode in bits [1:0]. */
static inline uint64_t elden_baldur_edge_pack_ttl(uint64_t now_abs,
                                                  uint64_t ttl_abs,
                                                  uint32_t mode)
{
    const uint64_t deadline = (now_abs + ttl_abs) & ~3ULL;
    return deadline | (uint64_t)(mode & 3U);
}

static inline bool elden_baldur_edge_df_live(uint64_t packed_until,
                                             uint32_t active_mode,
                                             uint64_t now_abs)
{
    if (active_mode != ELDEN_BALDUR_EDGE_MODE_AC && active_mode != ELDEN_BALDUR_EDGE_MODE_BATT) {
        return false;
    }
    return ((uint32_t)(packed_until & 3ULL) == active_mode) &&
           ((packed_until & ~3ULL) > now_abs);
}

/* Goal 16.2A (0022-baldur-edge-default-prime.patch): atomically extend or clear
 * the expiring 96 ms DEFAULT-QoS Prime promotion deadline for the current mode. */
static inline void elden_baldur_edge_df_refresh(uint64_t *slot,
                                                uint64_t now_abs,
                                                uint64_t ttl_abs,
                                                uint32_t mode,
                                                uint32_t edge_df_mask)
{
    if (!slot) return;
    const bool allow = (mode == ELDEN_BALDUR_EDGE_MODE_AC && (edge_df_mask & 1U) != 0U) ||
                       (mode == ELDEN_BALDUR_EDGE_MODE_BATT && (edge_df_mask & 2U) != 0U);
    const uint64_t next = allow ? elden_baldur_edge_pack_ttl(now_abs, ttl_abs, mode) : 0ULL;
    __atomic_store_n(slot, next, __ATOMIC_RELEASE);
}

/* Returns true if a non-kernel thread may prefer Prime CPU 6..7.
 * Strictly keeps EFFICIENT/BACKGROUND/VM/IO_STORAGE/non-critical SYSTEM on 6x Silver. */
static inline bool elden_baldur_edge_want_prime(bool is_kernel_task,
                                                bool is_bg_vm_io,
                                                bool is_system_tg,
                                                uint32_t tg_flags,
                                                uint32_t bucket,
                                                bool fixpri_enabled,
                                                bool df_ttl_live)
{
    if (is_kernel_task || is_bg_vm_io) return false;
    if ((tg_flags & ELDEN_TG_FLAG_EFFICIENT) != 0U) return false;
    const bool fixpri = (bucket == ELDEN_BUCKET_FIXPRI) && fixpri_enabled;
    const bool crit_ok = !is_system_tg || fixpri || ((tg_flags & ELDEN_TG_FLAG_CRITICAL) != 0U);
    if (!crit_ok) return false;
    if (fixpri || bucket == ELDEN_BUCKET_SHARE_FG || bucket == ELDEN_BUCKET_SHARE_IN) {
        return true;
    }
    const bool ui_crit = (tg_flags & (ELDEN_TG_FLAG_CRITICAL | ELDEN_TG_FLAG_UI_APP | ELDEN_TG_FLAG_GAME_MODE)) != 0U;
    if (bucket == ELDEN_BUCKET_SHARE_DF && (ui_crit || df_ttl_live)) {
        return true;
    }
    return false;
}

/* P->E dst_load==0 bypass (0018-baldur-edge.patch): prevents idle small cores from
 * dragging interactive/UI/DF work off Prime until Prime runnable depth saturates p_cap. */
static inline bool elden_baldur_edge_allow_p_to_e(uint32_t mode,
                                                  uint32_t bucket,
                                                  uint32_t p_cap,
                                                  uint32_t p_depth,
                                                  bool shared_rsrc,
                                                  bool is_rec)
{
    if (!is_rec) return false;
    if (bucket > ELDEN_BUCKET_SHARE_DF) return true;
    if (mode != ELDEN_BALDUR_EDGE_MODE_AC && mode != ELDEN_BALDUR_EDGE_MODE_BATT) return true;
    const uint32_t thresh = (mode == ELDEN_BALDUR_EDGE_MODE_BATT) ? (p_cap + 1U) : p_cap;
    if (bucket == ELDEN_BUCKET_SHARE_IN && !shared_rsrc) {
        return p_depth >= p_cap;
    }
    return p_depth > thresh;
}

#ifdef __cplusplus
}
#endif
#endif /* ELDEN_BALDUR_EDGE_H */
