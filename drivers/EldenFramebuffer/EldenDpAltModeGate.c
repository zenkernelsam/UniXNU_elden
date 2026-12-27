/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenDpAltModeGate.h"

int elden_dp_altmode_admit(const EldenDpAltModeReq *req) {
    if (!req) return EldenDpErrArg;
    if (req->dp_mode != ELDEN_DP_ALTMODE_REQUIRED) return EldenDpErrDisabled;
    if (req->in_s2idle) return EldenDpErrAsleep;
    if (req->panel_lock_held) return EldenDpErrLockHeld;
    if (req->width == 0U || req->height == 0U || req->hz == 0U ||
        req->width > ELDEN_DP_MAX_WIDTH ||
        req->height > ELDEN_DP_MAX_HEIGHT ||
        req->hz > ELDEN_DP_MAX_HZ ||
        req->pclk_khz == 0U || req->pclk_khz > ELDEN_DP_MAX_PCLK_KHZ) {
        return EldenDpErrModeLimit;
    }
    return EldenDpOk;
}
