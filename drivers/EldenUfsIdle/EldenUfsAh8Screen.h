/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2 (UFS 4.x — SM8750P / TB322FC adapted):
 *   Screen-state Auto-Hibern8 (AHIT) policy guard + AST_PREEMPTION early-sleep helper.
 *
 * Strictly excludes:
 *   - UFSHCI 4.0 MCQ MMIO (0x300+ MEMCFG / SQ / CQ)
 *   - SM8850P GCC UFS CBCR offsets (GccUfs.h)
 *   - Unverified WFE on SM8750P Oryon (requires CNTKCTL_EL1.EVNTEN proof first)
 *   - BaldurBootUpdate.h write path (Elden UFS is strictly read-only)
 *   - TransferPoll.h changes (already stricter & SHA-pinned by IdleSource.py)
 */
#ifndef ELDEN_UFS_AH8_SCREEN_H
#define ELDEN_UFS_AH8_SCREEN_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_UFS_AHIT_REG_OFF        0x18U
#define ELDEN_UFS_AHIT_DISABLED       0x0000U
#define ELDEN_UFS_AHIT_SCREEN_OFF_10MS 0x0C0AU /* 10 ms Auto-Hibern8 while screen off */
#define ELDEN_UFS_AHIT_SCREEN_ON_150MS 0x0C96U /* 150 ms Auto-Hibern8 while screen on */

typedef enum {
    ELDEN_UFS_AH8_STOP = 0,
    ELDEN_UFS_AH8_SCREEN_ON = 1,
    ELDEN_UFS_AH8_SCREEN_OFF = 2
} EldenUfsAh8Mode;

/* Compute target AHIT register value for the requested mode.
 * Returns false if not enabled/idle (caller must hold host lock). */
bool elden_ufs_ah8_target_ahit(bool host_enabled,
                               bool host_idle,
                               EldenUfsAh8Mode mode,
                               uint32_t *out_ahit);

/* Safe hybrid spin decision: bail early to sleep if AST_PREEMPTION is pending.
 * Never uses WFE unless evnten_verified is explicitly true. */
bool elden_ufs_wait_should_sleep(uint64_t elapsed_ns,
                                 uint64_t spin_budget_ns,
                                 bool ast_preemption_pending);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_UFS_AH8_SCREEN_H */
