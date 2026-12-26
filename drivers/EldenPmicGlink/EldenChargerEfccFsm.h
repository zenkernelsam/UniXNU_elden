/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-22 (Wave 28e): Unified LinkSource + PdHighIclSource Charger efcc=1 Gate FSM.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 *
 * Hard safety invariants:
 *   1. efcc=0 (default): 100% read-only (SET=0 / writes=0 under ALL events).
 *   2. True bypass (0x31 prop=10) allowed ONLY when efcc==1 && wls_online && temp_mc < 42000 && glink_up,
 *      stepping strictly through {0, 50000, 100000, 13000000} uA.
 *   3. Any fault (GLINK down, timeout, temp >= 42000 mC, short-edge unplug) forces immediate
 *      write-back of 13000000 uA + StepChgJeit restore + sticky state clear.
 *   4. Hysteresis stop/resume charging (40-60% and 80% bands) without oscillation.
 *   5. Dual-port concurrent anti-spoof: rejects any attempt to spoof 900 mA or bypass i_sdp=500 mA.
 */
#ifndef ELDEN_CHARGER_EFCC_FSM_H
#define ELDEN_CHARGER_EFCC_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_CHG_TEMP_MIN_MC        10000   /* 10.0 C */
#define ELDEN_CHG_TEMP_LIMIT_MC      42000   /* 42.0 C */
#define ELDEN_CHG_MIN_CELL_MV        3500U   /* 3.50 V */
#define ELDEN_CHG_MAX_CELL_MV        4500U   /* 4.50 V */
#define ELDEN_CHG_MAX_CELL_DELTA_MV  200U    /* 200 mV dual-cell delta guard */
#define ELDEN_CHG_MIN_SOC_PCT        10U     /* 10% SOC floor */
#define ELDEN_CHG_BYPASS_0_UA        0U
#define ELDEN_CHG_BYPASS_50MA_UA     50000U
#define ELDEN_CHG_BYPASS_100MA_UA    100000U
#define ELDEN_CHG_RESTORE_MAX_UA     13000000U /* 13 A: restores StepChgJeit ownership */

#define ELDEN_CHG_FAULT_GLINK        (1U << 0)
#define ELDEN_CHG_FAULT_WLS          (1U << 1)
#define ELDEN_CHG_FAULT_CMD_TIMEOUT  (1U << 2)
#define ELDEN_CHG_FAULT_WDT_TIMEOUT  (1U << 3)
#define ELDEN_CHG_FAULT_TEMP         (1U << 4)
#define ELDEN_CHG_FAULT_CELL_VOLT    (1U << 5)
#define ELDEN_CHG_FAULT_CELL_DELTA   (1U << 6)
#define ELDEN_CHG_FAULT_LOW_SOC      (1U << 7)

typedef enum {
    EldenBypassPathNone         = 0,
    EldenBypassPathEfccProp10   = 1,
    EldenBypassPathChargeCtrl28 = 2,
} EldenBypassPath;

typedef enum {
    EldenBypassArbNone               = 0,
    EldenBypassArbOnlyEfcc           = 1,
    EldenBypassArbOnlyChargeCtrl     = 2,
    EldenBypassArbConflictPreferEfcc = 3,
} EldenBypassArbReason;

typedef struct {
    EldenBypassPath      active_path;
    EldenBypassArbReason reason;
    bool                 efcc_active;
    bool                 charge_ctrl_active;
    bool                 conflict_detected;
} EldenBypassArbitration;

typedef enum {
    EldenChgActionNone          = 0,
    EldenChgActionWriteProp10   = 1,
    EldenChgActionRestore13A    = 2,
    EldenChgActionRefused       = 3,
} EldenChgAction;

typedef struct {
    bool     efcc_enabled;
    bool     glink_up;
    bool     wls_online;       /* Short-edge PD online */
    bool     long_usb_online;  /* Long-edge host USB online */
    bool     bypass_active;
    bool     sticky_inhibit;
    bool     hyst_stopped;
    bool     restore_fcc_pending;
    bool     restore_prop28_pending;
    uint8_t  soc_stop_pct;     /* e.g. 20, 60 or 80 */
    uint8_t  soc_resume_pct;   /* e.g. 15, 55 or 75 */
    uint32_t current_fcc_ua;
    uint32_t writes_count;
    uint32_t restores_count;
    uint32_t refused_count;
    uint32_t last_fault_mask;
} EldenChargerEfccFsm;

typedef struct {
    bool     glink_up;
    bool     wls_online;
    bool     long_usb_online;
    bool     cmd_timeout;
    bool     watchdog_timeout;
    bool     request_spoof_900ma;
    int32_t  temp_mc;
    uint8_t  soc_pct;
    uint32_t min_cell_mv;      /* Minimum of aggregate/FG1/FG2 cell voltage in mV */
    uint32_t cell_delta_mv;    /* Maximum pairwise |FG1-FG2|, |FG1-V|, |FG2-V| in mV */
    uint32_t requested_fcc_ua; /* 0, 50000, 100000, or 13000000 */
} EldenChargerEvent;

void elden_bypass_arbitrate(bool efcc_requested, bool charge_ctrl_requested, EldenBypassArbitration *out);
void elden_chg_fsm_init(EldenChargerEfccFsm *f, bool efcc_enabled, uint8_t stop_pct, uint8_t resume_pct);
bool elden_chg_fcc_step_valid(uint32_t ua);
EldenChgAction elden_chg_fsm_step(EldenChargerEfccFsm *f, const EldenChargerEvent *ev, uint32_t *out_ua);
void elden_chg_fsm_ack_restore_fcc(EldenChargerEfccFsm *f);
void elden_chg_fsm_ack_restore_prop28(EldenChargerEfccFsm *f);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_CHARGER_EFCC_FSM_H */
