/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: UFS AHIT screen-state transition guard & AST_PREEMPTION helper. */
#include "EldenUfsAh8Screen.h"

bool elden_ufs_ah8_target_ahit(bool host_enabled,
                               bool host_idle,
                               EldenUfsAh8Mode mode,
                               uint32_t *out_ahit) {
    if (!out_ahit) return false;
    if (mode == ELDEN_UFS_AH8_STOP) {
        *out_ahit = ELDEN_UFS_AHIT_DISABLED;
        return true;
    }
    if (!host_enabled || !host_idle) return false;
    if (mode == ELDEN_UFS_AH8_SCREEN_OFF) {
        *out_ahit = ELDEN_UFS_AHIT_SCREEN_OFF_10MS;
        return true;
    }
    if (mode == ELDEN_UFS_AH8_SCREEN_ON) {
        *out_ahit = ELDEN_UFS_AHIT_SCREEN_ON_150MS;
        return true;
    }
    return false;
}

bool elden_ufs_wait_should_sleep(uint64_t elapsed_ns,
                                 uint64_t spin_budget_ns,
                                 bool ast_preemption_pending) {
    if (ast_preemption_pending) return true;
    return elapsed_ns >= spin_budget_ns;
}
