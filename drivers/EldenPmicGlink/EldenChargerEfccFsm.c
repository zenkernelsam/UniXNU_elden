/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenChargerEfccFsm.h"
#include <stddef.h>

void elden_bypass_arbitrate(bool efcc_requested, bool charge_ctrl_requested, EldenBypassArbitration *out) {
    if (out == NULL) return;
    if (efcc_requested && charge_ctrl_requested) {
        out->active_path        = EldenBypassPathEfccProp10;
        out->reason             = EldenBypassArbConflictPreferEfcc;
        out->efcc_active        = true;
        out->charge_ctrl_active = false;
        out->conflict_detected  = true;
    } else if (efcc_requested) {
        out->active_path        = EldenBypassPathEfccProp10;
        out->reason             = EldenBypassArbOnlyEfcc;
        out->efcc_active        = true;
        out->charge_ctrl_active = false;
        out->conflict_detected  = false;
    } else if (charge_ctrl_requested) {
        out->active_path        = EldenBypassPathChargeCtrl28;
        out->reason             = EldenBypassArbOnlyChargeCtrl;
        out->efcc_active        = false;
        out->charge_ctrl_active = true;
        out->conflict_detected  = false;
    } else {
        out->active_path        = EldenBypassPathNone;
        out->reason             = EldenBypassArbNone;
        out->efcc_active        = false;
        out->charge_ctrl_active = false;
        out->conflict_detected  = false;
    }
}

void elden_chg_fsm_init(EldenChargerEfccFsm *f, bool efcc_enabled, uint8_t stop_pct, uint8_t resume_pct) {
    if (f == NULL) return;
    f->efcc_enabled           = efcc_enabled;
    f->glink_up               = false;
    f->wls_online             = false;
    f->long_usb_online        = false;
    f->bypass_active          = false;
    f->sticky_inhibit         = false;
    f->hyst_stopped           = false;
    f->restore_fcc_pending    = false;
    f->restore_prop28_pending = false;
    f->soc_stop_pct           = (stop_pct >= ELDEN_CHG_MIN_SOC_PCT && stop_pct <= 100U) ? stop_pct : 60U;
    uint8_t clamped_resume    = (resume_pct >= ELDEN_CHG_MIN_SOC_PCT) ? resume_pct : ELDEN_CHG_MIN_SOC_PCT;
    f->soc_resume_pct         = (clamped_resume < f->soc_stop_pct) ? clamped_resume : f->soc_stop_pct;
    f->current_fcc_ua         = ELDEN_CHG_RESTORE_MAX_UA;
    f->writes_count           = 0U;
    f->restores_count         = 0U;
    f->refused_count          = 0U;
    f->last_fault_mask        = 0U;
}

bool elden_chg_fcc_step_valid(uint32_t ua) {
    return ua == ELDEN_CHG_BYPASS_0_UA || ua == ELDEN_CHG_BYPASS_50MA_UA ||
           ua == ELDEN_CHG_BYPASS_100MA_UA || ua == ELDEN_CHG_RESTORE_MAX_UA;
}

void elden_chg_fsm_ack_restore_fcc(EldenChargerEfccFsm *f) {
    if (f == NULL) return;
    f->restore_fcc_pending = false;
    f->current_fcc_ua      = ELDEN_CHG_RESTORE_MAX_UA;
    f->bypass_active       = false;
    f->sticky_inhibit      = false;
}

void elden_chg_fsm_ack_restore_prop28(EldenChargerEfccFsm *f) {
    if (f == NULL) return;
    f->restore_prop28_pending = false;
}

static uint32_t elden_chg_fault_mask(const EldenChargerEvent *ev) {
    uint32_t mask = 0U;
    if (!ev->glink_up) mask |= ELDEN_CHG_FAULT_GLINK;
    if (!ev->wls_online) mask |= ELDEN_CHG_FAULT_WLS;
    if (ev->cmd_timeout) mask |= ELDEN_CHG_FAULT_CMD_TIMEOUT;
    if (ev->watchdog_timeout) mask |= ELDEN_CHG_FAULT_WDT_TIMEOUT;
    if (ev->temp_mc < ELDEN_CHG_TEMP_MIN_MC || ev->temp_mc >= ELDEN_CHG_TEMP_LIMIT_MC) {
        mask |= ELDEN_CHG_FAULT_TEMP;
    }
    if (ev->min_cell_mv < ELDEN_CHG_MIN_CELL_MV || ev->min_cell_mv > ELDEN_CHG_MAX_CELL_MV) {
        mask |= ELDEN_CHG_FAULT_CELL_VOLT;
    }
    if (ev->cell_delta_mv > ELDEN_CHG_MAX_CELL_DELTA_MV) {
        mask |= ELDEN_CHG_FAULT_CELL_DELTA;
    }
    if (ev->soc_pct < ELDEN_CHG_MIN_SOC_PCT) {
        mask |= ELDEN_CHG_FAULT_LOW_SOC;
    }
    return mask;
}

EldenChgAction elden_chg_fsm_step(EldenChargerEfccFsm *f, const EldenChargerEvent *ev, uint32_t *out_ua) {
    if (out_ua != NULL) *out_ua = ELDEN_CHG_RESTORE_MAX_UA;
    if (f == NULL || ev == NULL) return EldenChgActionRefused;

    f->glink_up        = ev->glink_up;
    f->wls_online      = ev->wls_online;
    f->long_usb_online = ev->long_usb_online;

    /* Rule 1: efcc=0 is 100% read-only under ALL events (writes_count == 0 forever) */
    if (!f->efcc_enabled) {
        return EldenChgActionNone;
    }

    /* Rule 5: Dual-port anti-spoof redline (reject any 900 mA / i_sdp bypass attempt) */
    if (ev->request_spoof_900ma) {
        f->refused_count++;
        return EldenChgActionRefused;
    }

    /* Rule 3: Fault / disconnect / overtemp / cold / low-cell / delta / low-SOC / timeout
     * forces immediate 13 A + SET prop=28=1 fail-safe restore and clears sticky inhibit. */
    uint32_t fault_mask = elden_chg_fault_mask(ev);
    f->last_fault_mask = fault_mask;
    if (fault_mask != 0U) {
        if (f->bypass_active || f->sticky_inhibit ||
            f->current_fcc_ua != ELDEN_CHG_RESTORE_MAX_UA ||
            f->restore_fcc_pending) {
            f->bypass_active          = false;
            f->sticky_inhibit         = false;
            f->hyst_stopped           = false;
            f->current_fcc_ua         = ELDEN_CHG_RESTORE_MAX_UA;
            f->restore_fcc_pending    = true;
            f->restore_prop28_pending = true;
            f->writes_count++;
            f->restores_count++;
            if (out_ua != NULL) *out_ua = ELDEN_CHG_RESTORE_MAX_UA;
            return EldenChgActionRestore13A;
        }
        return EldenChgActionNone;
    }

    /* Keep retrying 13 A restore after GLINK recovery until ADSP ACKs ret==0 */
    if (f->restore_fcc_pending) {
        f->current_fcc_ua = ELDEN_CHG_RESTORE_MAX_UA;
        f->bypass_active  = false;
        f->sticky_inhibit = false;
        f->writes_count++;
        f->restores_count++;
        if (out_ua != NULL) *out_ua = ELDEN_CHG_RESTORE_MAX_UA;
        return EldenChgActionRestore13A;
    }

    /* Rule 4: Hysteresis stop/resume charging (works for both single short-edge PD and dual-port) */
    if (!f->hyst_stopped && ev->soc_pct >= f->soc_stop_pct) {
        f->hyst_stopped = true;
    } else if (f->hyst_stopped && ev->soc_pct <= f->soc_resume_pct) {
        f->hyst_stopped = false;
    }

    uint32_t target_ua = f->hyst_stopped ? ELDEN_CHG_BYPASS_0_UA : ev->requested_fcc_ua;
    if (!elden_chg_fcc_step_valid(target_ua)) {
        f->refused_count++;
        return EldenChgActionRefused;
    }

    if (target_ua == f->current_fcc_ua) {
        return EldenChgActionNone;
    }

    f->current_fcc_ua = target_ua;
    f->bypass_active  = (target_ua != ELDEN_CHG_RESTORE_MAX_UA);
    f->sticky_inhibit = (target_ua == ELDEN_CHG_BYPASS_0_UA);
    f->writes_count++;
    if (out_ua != NULL) *out_ua = target_ua;
    return (target_ua == ELDEN_CHG_RESTORE_MAX_UA) ? EldenChgActionRestore13A : EldenChgActionWriteProp10;
}
