#include <assert.h>
#include <stdio.h>
#include "../drivers/EldenWake/EldenLlccIsland.h"
#include "../drivers/EldenWake/EldenS2IdlePolicy.h"
#include "../drivers/EldenPmicGlink/EldenDualUsbMux.h"
#include "../drivers/EldenFramebuffer/EldenDpAltModeGate.h"

typedef struct {
    uint32_t hw_info;
    uint32_t status0;
    uint32_t trp_status;
    uint32_t attr[4][4]; /* 4 banks x ATTR0..3 */
    bool     ignore_writes;
    uint32_t and_mask_fail;
} FakeLlcc;

static int attr_idx(uint32_t off) {
    if (off == ELDEN_LLCC_ATTR0_OFF) return 0;
    if (off == ELDEN_LLCC_ATTR1_OFF) return 1;
    if (off == ELDEN_LLCC_ATTR2_OFF) return 2;
    if (off == ELDEN_LLCC_ATTR3_OFF) return 3;
    return -1;
}

static bool llcc_read(void *ctx, EldenLlccBlock blk, uint32_t off, uint32_t *val) {
    FakeLlcc *f = (FakeLlcc *)ctx;
    if (blk == EldenLlccBlockCh0 && off == ELDEN_LLCC_STATUS0_OFF) {
        *val = f->status0;
        return true;
    }
    if (off == ELDEN_LLCC_HW_INFO_OFF) { *val = f->hw_info; return true; }
    if (off == ELDEN_LLCC_TRP_STATUS_OFF) { *val = f->trp_status; return true; }
    int idx = attr_idx(off);
    if (idx < 0) return false;
    if (blk == EldenLlccBlockOr) {
        uint32_t v = 0;
        for (int b = 0; b < 4; ++b) v |= f->attr[b][idx];
        *val = v;
        return true;
    }
    if (blk == EldenLlccBlockAnd) {
        uint32_t v = 0xffffffffU;
        for (int b = 0; b < 4; ++b) v &= f->attr[b][idx];
        if (idx == 0 && f->and_mask_fail) v &= ~f->and_mask_fail;
        *val = v;
        return true;
    }
    return false;
}

static bool llcc_write(void *ctx, EldenLlccBlock blk, uint32_t off, uint32_t val) {
    FakeLlcc *f = (FakeLlcc *)ctx;
    if (blk != EldenLlccBlockOr) return false;
    int idx = attr_idx(off);
    if (idx < 0) return false;
    if (!f->ignore_writes) {
        for (int b = 0; b < 4; ++b) f->attr[b][idx] = val;
    }
    return true;
}

typedef struct {
    uint32_t ctl;
    uint32_t io;
} FakeMux;

static uint32_t mux_rctl(void *c) { return ((FakeMux *)c)->ctl; }
static uint32_t mux_rio(void *c) { return ((FakeMux *)c)->io; }
static void mux_wctl(void *c, uint32_t v) { ((FakeMux *)c)->ctl = v; }
static void mux_wio(void *c, uint32_t v) { ((FakeMux *)c)->io = v; }
static void mux_sleep(void *c, uint32_t ms) { (void)c; (void)ms; }

int main(void) {
    /* 1. LLCC ISLAND1 4-bank model */
    assert(elden_llcc_attr3_for_banks(4U) == 31744U);
    FakeLlcc fl = {0};
    fl.hw_info = ELDEN_LLCC_VERSION6;
    fl.status0 = 4U << 28; /* 4 banks */
    for (int b = 0; b < 4; ++b) fl.attr[b][1] = 0x10U; /* bonus ways set */
    EldenLlccIo lio = {&fl, llcc_read, llcc_write};
    assert(!elden_llcc_island_ready(&lio));
    EldenLlccProgram pr = elden_llcc_island_program(&lio);
    assert(pr.outcome == EldenLlccOutcomeProgrammed && pr.banks == 4U);
    assert(pr.and_attr0 == ELDEN_LLCC_RESERVED_WAYS && pr.wrote_attr2 && pr.wrote_attr3);
    assert(elden_llcc_island_ready(&lio));
    /* Second call is already-reserved, 0 writes */
    EldenLlccProgram pr2 = elden_llcc_island_program(&lio);
    assert(pr2.outcome == EldenLlccOutcomeAlreadyReserved && pr2.writes == 0U);
    /* Active slice refused */
    fl.attr[0][1] = 1U;
    fl.trp_status = ELDEN_LLCC_TRP_ACTIVE;
    assert(elden_llcc_island_program(&lio).outcome == EldenLlccOutcomeRefusedActive);
    /* Readback failure restores original */
    fl.trp_status = 0U;
    fl.ignore_writes = true;
    EldenLlccProgram prf = elden_llcc_island_program(&lio);
    assert(prf.outcome == EldenLlccOutcomeReadbackFailed && prf.restored);

    /* 2. s2idle-only CX/DDR collapse policy */
    EldenS2IdleContext sc = {
        .in_s2idle = false,
        .allow_cluster_off_req = true,
        .llcc_island_ready = true,
        .vtotal_restored = true,
        .rpmh_bcm_withdrawn = true,
        .soccp_d3 = true,
        .xo_voted_off = true,
        .ipcc_drained = true,
        .wl2868c_zeroleak = true,
        .dpu_intf1_blanked = true,
    };
    /* Runtime idle MUST ALWAYS stay at C4 */
    assert(elden_s2idle_select_psci_state(&sc) == ELDEN_PSCI_STATE_C4);
    sc.in_s2idle = true;
    assert(elden_s2idle_select_psci_state(&sc) == ELDEN_PSCI_STATE_SS3);
    sc.llcc_island_ready = false;
    assert(elden_s2idle_select_psci_state(&sc) == ELDEN_PSCI_STATE_CL5);
    sc.vtotal_restored = false;
    assert(elden_s2idle_select_psci_state(&sc) == ELDEN_PSCI_STATE_C4);
    assert(elden_s2idle_touch_poll_safe(30U));
    assert(!elden_s2idle_touch_poll_safe(31U));
    assert(!elden_s2idle_touch_poll_safe(250U));

    /* 3. Dual USB GPIO 29 pure PD mux + UCSI -9 mV dedup */
    FakeMux fm = {0};
    EldenDualUsbMuxIo mio = {&fm, mux_rctl, mux_rio, mux_wctl, mux_wio, mux_sleep};
    assert(elden_dual_usb_select_mux(&mio, 2U) == 1 && (fm.io & 2U) == 2U && (fm.ctl & 0x200U));
    assert(elden_dual_usb_select_mux(&mio, 1U) == 1 && (fm.io & 2U) == 0U);
    assert(elden_dual_usb_select_mux(&mio, 3U) == 0);
    fm.ctl = 0x04U; /* alt func */
    assert(elden_dual_usb_select_mux(&mio, 1U) == 0);
    fm.ctl = 0x0800U; /* island-owned */
    assert(elden_dual_usb_select_mux(&mio, 1U) == 0);

    EldenUcsiDedup dd = {0};
    assert(elden_ucsi_voltage_dedup(&dd, 5000U, 0x1204b12cU, 1U, 3U));
    assert(!elden_ucsi_voltage_dedup(&dd, 5009U, 0x1204b12cU, 1U, 3U));
    assert(!elden_ucsi_voltage_dedup(&dd, 4991U, 0x1204b12cU, 1U, 3U));
    assert(elden_ucsi_voltage_dedup(&dd, 5010U, 0x1204b12cU, 1U, 3U));
    assert(elden_ucsi_voltage_dedup(&dd, 5010U, 0x2004b12cU, 1U, 3U));

    /* 4. 2K60 DP Alt Mode gate (Pitfall #50) */
    EldenDpAltModeReq dp = {6U, 2560U, 1440U, 60U, 241500U, false, false};
    assert(elden_dp_altmode_admit(&dp) == EldenDpOk);
    dp.panel_lock_held = true;
    assert(elden_dp_altmode_admit(&dp) == EldenDpErrLockHeld);
    dp.panel_lock_held = false;
    dp.dp_mode = 0U;
    assert(elden_dp_altmode_admit(&dp) == EldenDpErrDisabled);
    dp.dp_mode = 6U;
    dp.hz = 120U;
    assert(elden_dp_altmode_admit(&dp) == EldenDpErrModeLimit);
    dp.hz = 60U;
    dp.in_s2idle = true;
    assert(elden_dp_altmode_admit(&dp) == EldenDpErrAsleep);

    puts("PASS: test_wave141d_guards");
    return 0;
}
