/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for Wave 28e-1 EldenChargerEfccFsm (AG-22). */
#include "EldenChargerEfccFsm.h"
#include <assert.h>
#include <stdio.h>

static uint32_t xorshift32(uint32_t *state) {
    uint32_t x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return x;
}

int main(void) {
    EldenChargerEfccFsm f;
    uint32_t out_ua = 0;

    /* 0. Mutual-exclusion arbiter truth table */
    EldenBypassArbitration arb;
    elden_bypass_arbitrate(false, false, &arb);
    assert(arb.active_path == EldenBypassPathNone && !arb.efcc_active && !arb.charge_ctrl_active && !arb.conflict_detected);
    elden_bypass_arbitrate(true, false, &arb);
    assert(arb.active_path == EldenBypassPathEfccProp10 && arb.efcc_active && !arb.charge_ctrl_active && !arb.conflict_detected);
    elden_bypass_arbitrate(false, true, &arb);
    assert(arb.active_path == EldenBypassPathChargeCtrl28 && !arb.efcc_active && arb.charge_ctrl_active && !arb.conflict_detected);
    elden_bypass_arbitrate(true, true, &arb);
    assert(arb.active_path == EldenBypassPathEfccProp10 && arb.efcc_active && !arb.charge_ctrl_active &&
           arb.conflict_detected && arb.reason == EldenBypassArbConflictPreferEfcc);

    /* 1. efcc=0 default read-only invariant: 10,000 randomized events -> 0 writes */
    elden_chg_fsm_init(&f, false, 60, 55);
    uint32_t rng = 0x28E1C0DEu;
    const uint32_t steps[4] = {
        ELDEN_CHG_BYPASS_0_UA,
        ELDEN_CHG_BYPASS_50MA_UA,
        ELDEN_CHG_BYPASS_100MA_UA,
        ELDEN_CHG_RESTORE_MAX_UA,
    };
    for (int i = 0; i < 10000; ++i) {
        uint32_t r = xorshift32(&rng);
        EldenChargerEvent ev = {
            .glink_up            = (r & 1u) != 0,
            .wls_online          = (r & 2u) != 0,
            .long_usb_online     = (r & 4u) != 0,
            .cmd_timeout         = (r & 8u) != 0,
            .watchdog_timeout    = (r & 32u) != 0,
            .request_spoof_900ma = (r & 16u) != 0,
            .temp_mc             = 5000 + (int32_t)((r >> 8) % 45000u),
            .soc_pct             = (uint8_t)((r >> 16) % 101u),
            .min_cell_mv         = 3300u + ((r >> 20) % 1300u),
            .cell_delta_mv       = (r >> 22) % 300u,
            .requested_fcc_ua    = steps[(r >> 24) & 3u],
        };
        EldenChgAction act = elden_chg_fsm_step(&f, &ev, &out_ua);
        assert(act == EldenChgActionNone);
        assert(f.writes_count == 0u);
        assert(f.restores_count == 0u);
        assert(!f.bypass_active);
        assert(!f.sticky_inhibit);
    }

    /* 2. efcc=1 valid bypass stepping + anti-spoof + fault restore + hysteresis */
    elden_chg_fsm_init(&f, true, 60, 55);
    EldenChargerEvent ev = {
        .glink_up = true,
        .wls_online = true,
        .long_usb_online = true,
        .cmd_timeout = false,
        .watchdog_timeout = false,
        .request_spoof_900ma = true,
        .temp_mc = 31000,
        .soc_pct = 50,
        .min_cell_mv = 3742,
        .cell_delta_mv = 10,
        .requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA,
    };
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRefused);
    assert(f.refused_count == 1u && f.writes_count == 0u);

    ev.request_spoof_900ma = false;
    ev.requested_fcc_ua = 12345u; /* invalid step */
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRefused);
    assert(f.refused_count == 2u && f.writes_count == 0u);

    /* Step 0 -> 50 mA -> 100 mA */
    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 0u && f.bypass_active && f.sticky_inhibit);

    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_50MA_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 50000u && f.bypass_active && !f.sticky_inhibit);

    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_100MA_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 100000u && f.bypass_active);

    /* Fault (GLINK down) forces immediate 13 A + SET28=1 pending restore until ACKed */
    ev.glink_up = false;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && !f.bypass_active && !f.sticky_inhibit);
    assert(f.restore_fcc_pending && f.restore_prop28_pending && (f.last_fault_mask & ELDEN_CHG_FAULT_GLINK));
    assert(f.restores_count == 1u);
    /* GLINK reconnect still re-emits Restore13A until real ACK */
    ev.glink_up = true;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA);
    elden_chg_fsm_ack_restore_fcc(&f);
    elden_chg_fsm_ack_restore_prop28(&f);
    assert(!f.restore_fcc_pending && !f.restore_prop28_pending);

    /* Verify every single safety fault triggers 13A + SET28=1 restore */
    for (unsigned kind = 0; kind < 7; ++kind) {
        EldenChargerEvent fev = ev;
        fev.requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA;
        assert(elden_chg_fsm_step(&f, &fev, &out_ua) == EldenChgActionWriteProp10);
        uint32_t expected_bit = 0;
        switch (kind) {
        case 0: fev.wls_online = false; expected_bit = ELDEN_CHG_FAULT_WLS; break;
        case 1: fev.cmd_timeout = true; expected_bit = ELDEN_CHG_FAULT_CMD_TIMEOUT; break;
        case 2: fev.watchdog_timeout = true; expected_bit = ELDEN_CHG_FAULT_WDT_TIMEOUT; break;
        case 3: fev.temp_mc = ELDEN_CHG_TEMP_LIMIT_MC; expected_bit = ELDEN_CHG_FAULT_TEMP; break;
        case 4: fev.temp_mc = ELDEN_CHG_TEMP_MIN_MC - 1; expected_bit = ELDEN_CHG_FAULT_TEMP; break;
        case 5: fev.min_cell_mv = 3499; expected_bit = ELDEN_CHG_FAULT_CELL_VOLT; break;
        case 6: fev.cell_delta_mv = 201; expected_bit = ELDEN_CHG_FAULT_CELL_DELTA; break;
        }
        assert(elden_chg_fsm_step(&f, &fev, &out_ua) == EldenChgActionRestore13A);
        assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && f.restore_fcc_pending && f.restore_prop28_pending);
        assert((f.last_fault_mask & expected_bit) != 0);
        elden_chg_fsm_ack_restore_fcc(&f);
        elden_chg_fsm_ack_restore_prop28(&f);
    }

    /* Low SOC (<10%) also triggers unconditional restore */
    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    ev.soc_pct = 9;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert((f.last_fault_mask & ELDEN_CHG_FAULT_LOW_SOC) != 0);
    elden_chg_fsm_ack_restore_fcc(&f);
    elden_chg_fsm_ack_restore_prop28(&f);

    /* Short-edge single-port PD (long_usb_online=false) with efcc-stop=20, efcc-resume=15 */
    elden_chg_fsm_init(&f, true, 20, 15);
    assert(f.soc_stop_pct == 20 && f.soc_resume_pct == 15);
    ev.long_usb_online = false;
    ev.wls_online = true;
    ev.temp_mc = 32000;
    ev.min_cell_mv = 3742;
    ev.cell_delta_mv = 15;
    ev.requested_fcc_ua = ELDEN_CHG_RESTORE_MAX_UA;
    ev.soc_pct = 32;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 0u && f.hyst_stopped && f.bypass_active);
    ev.soc_pct = 18;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionNone);
    assert(f.hyst_stopped && f.current_fcc_ua == 0u);
    ev.soc_pct = 15;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && !f.hyst_stopped);

    /* Hysteresis stop at 60%, hold at 58%, resume at 55% */
    elden_chg_fsm_init(&f, true, 60, 55);
    ev.soc_pct = 60;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 0u && f.hyst_stopped);
    ev.soc_pct = 58;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionNone);
    assert(f.hyst_stopped && f.current_fcc_ua == 0u);
    ev.soc_pct = 55;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && !f.hyst_stopped);

    printf("ALL WAVE 28E-1 / H35E CHARGER EFCC FSM HOST UNIT TESTS PASSED\n");
    return 0;
}
