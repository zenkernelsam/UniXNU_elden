/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Wl2868cRailGuard.h"

void elden_wl2868c_guard_init(EldenWl2868cRailGuard *g) {
    if (!g) return;
    g->hw_locked = false;
    g->ldof1_latched_on = false;
    g->enable_mask = 0U;
    for (uint32_t i = 0; i < ELDEN_WL2868C_LDO_COUNT; ++i) g->refcount[i] = 0U;
}

int elden_wl2868c_guard_lock(EldenWl2868cRailGuard *g) {
    if (!g) return EldenWlGuardErrArg;
    if (g->hw_locked) return EldenWlGuardErrBusy;
    g->hw_locked = true;
    return EldenWlGuardOk;
}

int elden_wl2868c_guard_unlock(EldenWl2868cRailGuard *g) {
    if (!g) return EldenWlGuardErrArg;
    if (!g->hw_locked) return EldenWlGuardErrArg;
    g->hw_locked = false;
    return EldenWlGuardOk;
}

int elden_wl2868c_guard_check_access(const EldenWl2868cRailGuard *g) {
    if (!g) return EldenWlGuardErrArg;
    if (!g->hw_locked) return EldenWlGuardErrBusy;
    return EldenWlGuardOk;
}

int elden_wl2868c_guard_rail_set(EldenWl2868cRailGuard *g, uint32_t ldo_idx, bool on) {
    if (!g || ldo_idx >= ELDEN_WL2868C_LDO_COUNT) return EldenWlGuardErrArg;
    if (!g->hw_locked) return EldenWlGuardErrBusy;

    if (on) {
        g->refcount[ldo_idx]++;
        g->enable_mask |= (uint8_t)(1U << ldo_idx);
        if (ldo_idx == ELDEN_WL2868C_LDOF1_INDEX) g->ldof1_latched_on = true;
        return EldenWlGuardOk;
    }

    if (ldo_idx == ELDEN_WL2868C_LDOF1_INDEX && g->ldof1_latched_on) {
        return EldenWlGuardErrPerm;
    }
    if (g->refcount[ldo_idx] == 0U) return EldenWlGuardErrArg;
    g->refcount[ldo_idx]--;
    if (g->refcount[ldo_idx] == 0U) {
        g->enable_mask &= (uint8_t)~(1U << ldo_idx);
    }
    return EldenWlGuardOk;
}
