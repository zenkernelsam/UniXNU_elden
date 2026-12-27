/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1D: 2K60 DP Alt Mode admission gate (elden-dp-mode=6, Pitfall #50).
 * Enforces panel_lock_held==false so DP memory reserve/clean never blocks 165 Hz flips.
 */
#ifndef ELDEN_DP_ALTMODE_GATE_H
#define ELDEN_DP_ALTMODE_GATE_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_DP_ALTMODE_REQUIRED   6U
#define ELDEN_DP_MAX_WIDTH          2560U
#define ELDEN_DP_MAX_HEIGHT         1440U
#define ELDEN_DP_MAX_HZ             60U
#define ELDEN_DP_MAX_PCLK_KHZ       250000U

enum {
    EldenDpOk           = 0,
    EldenDpErrArg       = -22,
    EldenDpErrDisabled  = -1,
    EldenDpErrLockHeld  = -16, /* Pitfall #50: never hold panel lock during DP ops */
    EldenDpErrModeLimit = -95,
    EldenDpErrAsleep    = -11,
};

typedef struct {
    uint32_t dp_mode;
    uint32_t width;
    uint32_t height;
    uint32_t hz;
    uint32_t pclk_khz;
    bool     panel_lock_held;
    bool     in_s2idle;
} EldenDpAltModeReq;

int elden_dp_altmode_admit(const EldenDpAltModeReq *req);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DP_ALTMODE_GATE_H */
