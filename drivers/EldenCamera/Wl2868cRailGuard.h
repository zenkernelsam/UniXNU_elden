/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1C: WL2868C camera regulator hwLock & ldof1 ON-only guard.
 * - Rejects any register access when hwLock is not held (-16 EBUSY).
 * - Once ldof1 (LDO6/AVDD/shared rail bit index 5) is enabled, rejects disable (-1 EPERM).
 * - All other LDOs remain strictly ref-counted.
 */
#ifndef ELDEN_WL2868C_RAIL_GUARD_H
#define ELDEN_WL2868C_RAIL_GUARD_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_WL2868C_LDO_COUNT     7U
#define ELDEN_WL2868C_LDOF1_INDEX   0U /* First camera rail: ON-only invariant */

enum {
    EldenWlGuardOk       = 0,
    EldenWlGuardErrPerm  = -1,
    EldenWlGuardErrBusy  = -16,
    EldenWlGuardErrArg   = -22,
};

typedef struct {
    bool     hw_locked;
    bool     ldof1_latched_on;
    uint32_t refcount[ELDEN_WL2868C_LDO_COUNT];
    uint8_t  enable_mask;
} EldenWl2868cRailGuard;

void elden_wl2868c_guard_init(EldenWl2868cRailGuard *g);
int elden_wl2868c_guard_lock(EldenWl2868cRailGuard *g);
int elden_wl2868c_guard_unlock(EldenWl2868cRailGuard *g);
int elden_wl2868c_guard_check_access(const EldenWl2868cRailGuard *g);
int elden_wl2868c_guard_rail_set(EldenWl2868cRailGuard *g, uint32_t ldo_idx, bool on);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_WL2868C_RAIL_GUARD_H */
