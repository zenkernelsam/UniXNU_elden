/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Aw86937StopGuard.h"

int elden_aw86937_validate_stop_write(uint8_t reg, uint8_t val) {
    /* PLAYCFG4=2 is AW86927-only and strictly forbidden on AW86937. */
    if (reg == ELDEN_AW86937_REG_GO && val == ELDEN_AW86937_FORBIDDEN_PLAYCFG4_STOP) {
        return EldenAwGuardErrBadArg;
    }
    return EldenAwGuardOk;
}

uint32_t elden_aw86937_clamp_bst_mv(uint32_t requested_mv, bool *clamped) {
    if (requested_mv > ELDEN_AW86937_MAX_BST_MV) {
        if (clamped) *clamped = true;
        return ELDEN_AW86937_MAX_BST_MV;
    }
    if (clamped) *clamped = false;
    return requested_mv;
}

int elden_aw86937_stop_safe(const EldenAw86937GuardIo *io, uint32_t max_polls) {
    if (!io || !io->read_reg || !io->write_reg) return EldenAwGuardErrBadArg;
    if (max_polls == 0U) max_polls = 10U;

    uint8_t old = 0;
    if (io->read_reg(io->ctx, ELDEN_AW86937_REG_PLAYCFG3, &old) != 0) {
        return EldenAwGuardErrIo;
    }
    uint8_t wanted = (uint8_t)((old & ~ELDEN_AW86937_PLAYCFG3_MODE_MASK) | ELDEN_AW86937_STOP_MODE);
    if (io->write_reg(io->ctx, ELDEN_AW86937_REG_PLAYCFG3, wanted) != 0) {
        return EldenAwGuardErrIo;
    }
    /* Mandatory readback before GO=1 so a failed mode write can never replay. */
    uint8_t verify = 0;
    if (io->read_reg(io->ctx, ELDEN_AW86937_REG_PLAYCFG3, &verify) != 0) {
        return EldenAwGuardErrIo;
    }
    if ((verify & ELDEN_AW86937_PLAYCFG3_MODE_MASK) != ELDEN_AW86937_STOP_MODE) {
        return EldenAwGuardErrIo;
    }
    if (elden_aw86937_validate_stop_write(ELDEN_AW86937_REG_GO, 1U) != 0) {
        return EldenAwGuardErrBadArg;
    }
    if (io->write_reg(io->ctx, ELDEN_AW86937_REG_GO, 1U) != 0) {
        return EldenAwGuardErrIo;
    }
    for (uint32_t i = 0; i < max_polls; ++i) {
        uint8_t state = 0;
        if (io->read_reg(io->ctx, ELDEN_AW86937_REG_GLBRD5, &state) != 0) {
            return EldenAwGuardErrIo;
        }
        if ((state & ELDEN_AW86937_GLBRD5_STATE_MASK) == 0U) {
            return EldenAwGuardOk;
        }
        if (io->sleep_ms) io->sleep_ms(io->ctx, 1U);
    }
    return EldenAwGuardErrTimeout;
}

void elden_aw86937_wdt_start(EldenAw86937Wdt *wdt, uint32_t now_ms) {
    if (!wdt || wdt->hard_latched) return;
    wdt->start_ms = now_ms;
    wdt->active = true;
    wdt->soft_tripped = false;
}

void elden_aw86937_wdt_stop(EldenAw86937Wdt *wdt) {
    if (!wdt) return;
    wdt->active = false;
    wdt->soft_tripped = false;
}

int elden_aw86937_wdt_tick(EldenAw86937Wdt *wdt, uint32_t now_ms) {
    if (!wdt) return EldenAwGuardErrBadArg;
    if (wdt->hard_latched) return EldenAwGuardHardStop;
    if (!wdt->active) return EldenAwGuardOk;
    uint32_t elapsed = (uint32_t)(now_ms - wdt->start_ms);
    if (elapsed >= ELDEN_AW86937_WDT_HARD_MS) {
        wdt->hard_latched = true;
        wdt->soft_tripped = true;
        wdt->active = false;
        return EldenAwGuardHardStop;
    }
    if (elapsed >= ELDEN_AW86937_WDT_NOMINAL_MS) {
        wdt->soft_tripped = true;
        return EldenAwGuardSoftStop;
    }
    return EldenAwGuardOk;
}
