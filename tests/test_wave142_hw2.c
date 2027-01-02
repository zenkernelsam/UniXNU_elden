/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2 Comprehensive Host Unit Test Suite (ASan/UBSan).
 * Covers every SM8750P-adapted Baldur display/DP/peripheral/spindump/tooling guard.
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "drivers/EldenFramebuffer/EldenDpLinkPolicy.h"
#include "drivers/EldenWake/EldenDbgSyncGuard.h"
#include "drivers/EldenNvt36536/EldenTouchLatch.h"
#include "drivers/EldenUfsIdle/EldenUfsAh8Screen.h"
#include "drivers/EldenBluetooth/EldenBtR159Guard.h"
#include "drivers/EldenWifi/EldenWifiR159Keepalive.h"
#include "drivers/EldenMic/Wcd9395MicCapture.h"
#include "drivers/EldenCamera/EldenCamSensorTables.h"
#include "drivers/EldenGpu/EldenNativeOnce.h"

/* Exact replicas of the r49-r51 helpers in NativeLegacyDisplay.cpp */
static inline int elden_iomfb_layer_ready_t(uint32_t update, uint32_t ready) {
    return ((ready & ~update) == 0u) &&
           ((ready & ~0x80000000u) == (update & ~0x80000000u));
}
static inline int elden_iomfb_bg_only_t(uint32_t update, uint32_t ready, uint32_t bg) {
    return update == 0x80000000u && ready == 0x80000000u && bg == 0xff000000u;
}
static inline int elden_iomfb_black_letterbox_ok_t(uint32_t update, uint32_t ready, uint32_t bg) {
    return update == 0x80000001u && bg == 0xff000000u && ((ready & ~0x80000001u) == 0u);
}

static void test_iomfb_completion_mask(void) {
    assert(elden_iomfb_layer_ready_t(0x80000007u, 0x80000007u));
    assert(!elden_iomfb_layer_ready_t(0x80000007u, 0x80000006u));
    assert(!elden_iomfb_layer_ready_t(0x80000001u, 0x80000003u));
    assert(elden_iomfb_layer_ready_t(1u, 1u));
    assert(elden_iomfb_bg_only_t(0x80000000u, 0x80000000u, 0xff000000u));
    assert(!elden_iomfb_bg_only_t(0x80000000u, 0x80000000u, 0x00000000u));
    assert(elden_iomfb_black_letterbox_ok_t(0x80000001u, 0x80000000u, 0xff000000u));
    assert(elden_iomfb_black_letterbox_ok_t(0x80000001u, 0x80000001u, 0xff000000u));
    assert(!elden_iomfb_black_letterbox_ok_t(0x80000001u, 0x80000003u, 0xff000000u));
    printf("PASS IOMFB r49-r51 completion-mask & bg_only\n");
}

static void test_dp_link_policy(void) {
    /* Verify SM8750P DPU 12.0 constants (NEVER SM8850P/DPU 13.0) */
    assert(ELDEN_DPU12_MDSS_BASE == 0x0AE00000U);
    assert(ELDEN_DPU12_MDP_BASE == 0x0AE01000U);
    assert(ELDEN_DPU12_DISPCC_BASE == 0x0AF00000U);
    assert(ELDEN_DPU12_DPTX0_AHB_BASE == 0x0AF54000U);
    assert(ELDEN_DPU12_CTL1_OFF == 0x00016000U);
    assert(ELDEN_DPU12_INTF0_OFF == 0x00034000U);
    assert(ELDEN_DPU12_DSC_BASE_OFF == 0x00080000U);

    EldenDpLinkState st;
    elden_dp_link_reset(&st, true);
    uint8_t good[8] = { 0, 0, 0x77, 0x77, 0x01, 0x01, 0, 0 };
    uint8_t bad[8]  = { 0, 0, 0x71, 0x77, 0x01, 0x00, 0, 0 };
    assert(elden_dp_link_debounce(&st, true, true, good, 4) == ELDEN_DP_LINK_OK);
    assert(elden_dp_link_debounce(&st, true, true, bad, 4) == ELDEN_DP_LINK_PAUSE_DEBOUNCE);
    assert(elden_dp_link_debounce(&st, true, true, bad, 4) == ELDEN_DP_LINK_PAUSE_DEBOUNCE);
    assert(elden_dp_link_debounce(&st, true, true, good, 4) == ELDEN_DP_LINK_OK);
    assert(st.consecutive_misses == 0U);
    assert(elden_dp_link_debounce(&st, true, true, bad, 4) == ELDEN_DP_LINK_PAUSE_DEBOUNCE);
    assert(elden_dp_link_debounce(&st, true, false, NULL, 4) == ELDEN_DP_LINK_PAUSE_DEBOUNCE);
    assert(elden_dp_link_debounce(&st, true, true, bad, 4) == ELDEN_DP_LINK_TEARDOWN_LOSS);
    assert(elden_dp_link_debounce(&st, false, true, good, 4) == ELDEN_DP_LINK_TEARDOWN_HPD);

    assert(elden_dp_ctl1_flush_ready(0U));
    assert(!elden_dp_ctl1_flush_ready(0x00040000U));
    assert(elden_dp_needs_disconnected_cleanup(0U, 0x0FU));
    assert(!elden_dp_needs_disconnected_cleanup(1U, 0x0FU));

    assert(elden_dp_handoff_early_line(64U) == 16U);
    assert(elden_dp_handoff_early_line(20U) == 9U);
    assert(!elden_dp_handoff_should_cut_pattern(5U, 5U, 2U, 64U));
    assert(elden_dp_handoff_should_cut_pattern(5U, 6U, 16U, 64U));
    assert(!elden_dp_handoff_should_cut_pattern(5U, 6U, 17U, 64U));

    elden_dp_link_reset(&st, true);
    assert(!elden_dp_handoff_record_sync(&st, 10U, 0x01U));
    assert(!elden_dp_handoff_record_sync(&st, 10U, 0x01U)); /* same frame doesn't double-count */
    assert(elden_dp_handoff_record_sync(&st, 11U, 0x01U));  /* 2 distinct frames -> complete */

    uint8_t pps[128], hdr[4], payload[128];
    assert(!elden_dp_dsc_build_pps_8bpc_8bpp(2560U, 1440U, 0U, 16U, pps));
    assert(!elden_dp_dsc_build_pps_8bpc_8bpp(2560U, 1440U, 700U, 16U, pps));
    assert(elden_dp_dsc_build_pps_8bpc_8bpp(3840U, 2160U, 1920U, 108U, pps));
    assert(pps[0] == 0x12U && pps[5] == 0x80U);
    elden_dp_dsc_pack_sdp(pps, hdr, payload);
    assert(hdr[1] == 0x10U && hdr[2] == 0x7FU);
    assert(memcmp(pps, payload, 128U) == 0);
    printf("PASS EldenDpLinkPolicy (SM8750P DPU 12.0 + R40-R47 + VESA DSC PPS/SDP)\n");
}

typedef struct {
    EldenDbgSyncState *dbg;
    uint64_t now_us;
    uint32_t sends;
    uint32_t wake_on_send;
} MockDbgCtx;

static uint64_t mock_dbg_now(void *p) {
    MockDbgCtx *c = (MockDbgCtx *)p;
    c->now_us += 500ULL;
    return c->now_us;
}
static void mock_dbg_send(void *p, uint32_t mask) {
    MockDbgCtx *c = (MockDbgCtx *)p;
    c->sends++;
    if (c->wake_on_send > 0U && c->sends >= c->wake_on_send) {
        c->dbg->deep_idle_mask &= ~mask;
    }
}

static void test_dbg_sync_guard(void) {
    EldenDbgSyncState st;
    memset(&st, 0, sizeof(st));
    volatile uint32_t kdp = 0U;
    assert(elden_dbg_sync_enter_deep(&st, 3U, &kdp));
    assert(elden_dbg_sync_enter_deep(&st, 5U, &kdp));
    assert((st.deep_idle_mask & ((1U << 3) | (1U << 5))) == ((1U << 3) | (1U << 5)));
    kdp = 1U;
    assert(!elden_dbg_sync_enter_deep(&st, 4U, &kdp));
    assert(st.dbg_skip == 1ULL);
    assert((st.deep_idle_mask & (1U << 4)) == 0U);

    MockDbgCtx ctx = { &st, 0ULL, 0U, 2U };
    EldenDbgSyncOps ops = { &ctx, mock_dbg_now, mock_dbg_send, NULL };
    assert(elden_dbg_sync_prewake(&st, 0U, &ops) == 0U);
    assert(st.dbg_wake == 1ULL && st.dbg_to == 0ULL && ctx.sends == 2U);

    /* Timeout cap test (50 ms / 2 ms resend <= 25 resends) */
    kdp = 0U;
    assert(elden_dbg_sync_enter_deep(&st, 7U, &kdp));
    MockDbgCtx to_ctx = { &st, 0ULL, 0U, 0U };
    EldenDbgSyncOps to_ops = { &to_ctx, mock_dbg_now, mock_dbg_send, NULL };
    assert(elden_dbg_sync_prewake(&st, 0U, &to_ops) == (1U << 7));
    assert(st.dbg_to == 1ULL && to_ctx.sends <= ELDEN_DBG_SYNC_MAX_RESENDS + 1U);
    elden_dbg_sync_exit_deep(&st, 7U);
    assert(st.deep_idle_mask == 0U);
    printf("PASS EldenDbgSyncGuard (TOCTOU + 50ms/2ms pre-wake)\n");
}

typedef struct {
    uint32_t cfg;
    uint32_t sts;
    uint32_t writes;
} MockLatchCtx;

static uint32_t mock_latch_rd(void *p, uint32_t off) {
    MockLatchCtx *c = (MockLatchCtx *)p;
    return (off == ELDEN_TOUCH_LATCH_INTR_CFG_OFF) ? c->cfg : c->sts;
}
static void mock_latch_wr(void *p, uint32_t off, uint32_t val) {
    MockLatchCtx *c = (MockLatchCtx *)p;
    c->writes++;
    if (off == ELDEN_TOUCH_LATCH_INTR_CFG_OFF) c->cfg = val;
    else c->sts = val;
}

static void test_touch_latch(void) {
    assert(ELDEN_TOUCH_LATCH_GPIO == 162U);
    assert(ELDEN_TOUCH_LATCH_CFG_FALLING == 0x18U);
    assert(elden_touch_cap_screen_off_ms(100U) == 30U);
    assert(elden_touch_cap_screen_off_ms(0U) == 30U);
    assert(elden_touch_cap_screen_off_ms(16U) == 16U);

    MockLatchCtx mc = { 0x00000201U, 1U, 0U }; /* summary IRQ bit 0 set -> refuse */
    EldenTouchLatchIo io = { &mc, mock_latch_rd, mock_latch_wr };
    EldenTouchLatchState st;
    memset(&st, 0, sizeof(st));
    assert(!elden_touch_latch_arm(&st, &io));
    assert(st.latch_refused == 1U);

    mc.cfg = 0x00000280U; /* PDC wakeup bit 7 set -> refuse */
    assert(!elden_touch_latch_arm(&st, &io));
    assert(st.latch_refused == 2U);

    mc.cfg = 0x00000200U; /* clean GPIO input */
    assert(elden_touch_latch_arm(&st, &io));
    assert(mc.cfg == 0x00000218U && mc.sts == 0U);
    assert(!elden_touch_latch_take_edge(&st, &io));
    mc.sts = 1U;
    assert(elden_touch_latch_take_edge(&st, &io));
    assert(mc.sts == 0U && st.latch_wakes == 1U);

    /* Restore preserves exact original cfg for EldenWake DT2W */
    elden_touch_latch_restore(&st, &io);
    assert(!st.armed && mc.cfg == 0x00000200U);

    assert(sizeof(EldenTouchLatchState) == 20U);
    /* Idle polls without a latched falling edge must NOT disarm the latch. */
    assert(elden_touch_latch_arm(&st, &io));
    for (uint32_t i = 0U; i < 200U; ++i) assert(elden_touch_latch_note_read(&st, &io, false));
    assert(st.armed && !st.disabled_stuck && st.empty_edges == 0U && mc.cfg == 0x00000218U);

    /* Stuck-latch fallback after 64 consecutive latched-edge + empty-read pairs. */
    for (uint32_t i = 0U; i < 63U; ++i) {
        mc.sts = 1U;
        assert(elden_touch_latch_take_edge(&st, &io));
        assert(elden_touch_latch_note_read(&st, &io, false));
    }
    mc.sts = 1U;
    assert(elden_touch_latch_take_edge(&st, &io));
    assert(!elden_touch_latch_note_read(&st, &io, false));
    assert(st.disabled_stuck && !st.armed && mc.cfg == 0x00000200U);
    printf("PASS EldenTouchLatch (GPIO 162 falling 0x18 + <=30ms + DT2W restore + idle-safe)\n");
}

static void test_ufs_ah8_screen(void) {
    uint32_t ahit = 0xFFFFFFFFU;
    assert(elden_ufs_ah8_target_ahit(false, false, ELDEN_UFS_AH8_STOP, &ahit) && ahit == 0U);
    assert(!elden_ufs_ah8_target_ahit(false, true, ELDEN_UFS_AH8_SCREEN_OFF, &ahit));
    assert(!elden_ufs_ah8_target_ahit(true, false, ELDEN_UFS_AH8_SCREEN_OFF, &ahit));
    assert(elden_ufs_ah8_target_ahit(true, true, ELDEN_UFS_AH8_SCREEN_OFF, &ahit) && ahit == 0x0C0AU);
    assert(elden_ufs_ah8_target_ahit(true, true, ELDEN_UFS_AH8_SCREEN_ON, &ahit) && ahit == 0x0C96U);
    assert(elden_ufs_wait_should_sleep(1000ULL, 200000ULL, true));
    assert(!elden_ufs_wait_should_sleep(1000ULL, 200000ULL, false));
    assert(elden_ufs_wait_should_sleep(200000ULL, 200000ULL, false));
    printf("PASS EldenUfsAh8Screen (0x0C0A/0x0C96 + AST_PREEMPTION)\n");
}

static void test_wifi_bt_r159(void) {
    uint8_t adv[8] = { 0x04, 0x3E, 0x05, 0x02, 0, 0, 0, 0 };
    uint8_t ext[8] = { 0x04, 0x3E, 0x05, 0x0D, 0, 0, 0, 0 };
    uint8_t cmd[8] = { 0x04, 0x0E, 0x04, 0x01, 0, 0, 0, 0 };
    assert(elden_bt_is_le_adv_report(adv, sizeof(adv)));
    assert(elden_bt_is_le_adv_report(ext, sizeof(ext)));
    assert(!elden_bt_is_le_adv_report(cmd, sizeof(cmd)));
    assert(!elden_bt_rx_admit(16384U, adv, sizeof(adv)));
    assert(elden_bt_rx_admit(16384U + sizeof(adv), adv, sizeof(adv)));
    assert(elden_bt_rx_admit(64U, cmd, sizeof(cmd)));
    assert(elden_bt_apply_le_event_mask_b5(0x00U, 2U) == 0x10U); /* bit 12 only, bit 9=0 */
    assert(elden_bt_apply_le_event_mask_b5(0x01U, 0U) == 0x01U);
    assert(elden_bt_cold_stagger_ready(false, 0U, false, 0ULL));
    assert(!elden_bt_cold_stagger_ready(true, 2U, false, 1000ULL));
    assert(elden_bt_cold_stagger_ready(true, 4U, false, 1000ULL));
    assert(elden_bt_cold_stagger_ready(true, 0U, false, 4500ULL));

    EldenWifiR159State ws;
    elden_wifi_r159_init(&ws);
    assert(elden_wifi_r159_tx_drained(&ws));
    assert(!elden_wifi_r159_tx_acquire(&ws, 0U, 1514U) && ws.tx_bad_len == 1U);
    assert(elden_wifi_r159_tx_acquire(&ws, 64U, 1514U) && !elden_wifi_r159_tx_drained(&ws));
    elden_wifi_r159_tx_release(&ws);
    assert(elden_wifi_r159_tx_drained(&ws));

    uint8_t dhcp[320];
    memset(dhcp, 0, sizeof(dhcp));
    dhcp[12] = 0x08; dhcp[13] = 0x00; /* IPv4 */
    dhcp[14] = 0x45; dhcp[23] = 17;   /* IHL=20, UDP */
    dhcp[34] = 0; dhcp[35] = 67;      /* src port 67 */
    dhcp[36] = 0; dhcp[37] = 68;      /* dst port 68 */
    dhcp[42] = 2;                     /* BOOTREPLY */
    dhcp[42 + 236] = 99; dhcp[42 + 237] = 130; dhcp[42 + 238] = 83; dhcp[42 + 239] = 99;
    dhcp[42 + 240] = 3; dhcp[42 + 241] = 4; /* Option 3: 192.168.68.1 */
    dhcp[42 + 242] = 192; dhcp[42 + 243] = 168; dhcp[42 + 244] = 68; dhcp[42 + 245] = 1;
    dhcp[42 + 246] = 255;
    assert(elden_wifi_r159_note_dhcp_frame(&ws, dhcp, sizeof(dhcp)));

    uint8_t mac[6] = { 0x02, 0x11, 0x22, 0x33, 0x44, 0x55 };
    uint8_t arp[ELDEN_WIFI_ARP_FRAME_BYTES];
    uint32_t src_ip = 0x4544A8C0U; /* 192.168.68.69 LE */
    assert(elden_wifi_r159_maybe_build_arp(&ws, false, false, true, 1000ULL, mac, src_ip, arp) == 0U);
    assert(elden_wifi_r159_maybe_build_arp(&ws, true, false, true, 1000ULL, mac, src_ip, arp) == 42U);
    assert(arp[12] == 0x08 && arp[13] == 0x06 && arp[38] == 192 && arp[41] == 1);
    assert(elden_wifi_r159_maybe_build_arp(&ws, true, false, true, 20000ULL, mac, src_ip, arp) == 0U);
    assert(elden_wifi_r159_maybe_build_arp(&ws, true, false, true, 26000ULL, mac, src_ip, arp) == 42U);
    printf("PASS EldenBtR159Guard + EldenWifiR159Keepalive\n");
}

static void test_mic_and_camera_tables(void) {
    assert(ELDEN_MIC_CAPTURE_WCD_RST_GPIO == 101U);
    uint32_t cnt = 0U;
    const EldenMicRegPair *tbl = elden_mic_dec_tuning_table(&cnt);
    assert(tbl != NULL && cnt == 10U && tbl[7].value == 0x84U);
    assert(elden_mic_dec_reg_addr(1U, 0x1CU) == 0x06AE089CU);

    EldenMicHpfState hs;
    uint32_t startup = 0U, restored = 0U;
    elden_mic_hpf_begin(&hs, 0x00000005U, 1000ULL, &startup);
    assert(startup == 0x00000045U);
    assert(!elden_mic_hpf_poll_settle(&hs, 1299ULL, &restored));
    assert(elden_mic_hpf_poll_settle(&hs, 1300ULL, &restored) && restored == 0x00000005U);
    assert(!elden_mic_hpf_poll_settle(&hs, 2000ULL, &restored));

    assert(elden_audio_hal_gain_to_hw_pct(0, true, 80U) == 80U);
    assert(elden_audio_hal_gain_to_hw_pct(-1200, true, 80U) == 80U);
    assert(elden_audio_hal_gain_to_hw_pct(-3000, true, 80U) == 40U);
    assert(elden_audio_hal_gain_to_hw_pct(-6000, true, 80U) == 0U);
    assert(elden_audio_hal_gain_to_hw_pct(-600, false, 80U) == 72U);

    assert(ELDEN_S5KJNS_INIT_COUNT == 325U);
    assert(ELDEN_GC08A8_INIT_COUNT == 438U);
    uint32_t f12 = 0U;
    for (uint32_t i = 0U; i < ELDEN_S5KJNS_INIT_COUNT; ++i) {
        if (kEldenS5kjnsFullInit[i].reg == 0x6F12U) {
            assert(kEldenS5kjnsFullInit[i].no_auto_inc == 1U);
            f12++;
        }
    }
    assert(f12 == 175U);
    printf("PASS Wcd9395MicCapture (GPIO 101 + 300ms HPF + R169b) + EldenCamSensorTables (325/438)\n");
}

typedef struct {
    EldenNativeOnceMeta meta;
    uint8_t content[ELDEN_NATIVE_ONCE_LEN];
    int wrote_sync;
} MockOnceCtx;

static bool mock_once_meta(void *p, EldenNativeOnceMeta *out) { *out = ((MockOnceCtx *)p)->meta; return true; }
static bool mock_once_read(void *p, uint8_t b[ELDEN_NATIVE_ONCE_LEN]) { memcpy(b, ((MockOnceCtx *)p)->content, 8U); return true; }
static bool mock_once_write(void *p, const uint8_t b[ELDEN_NATIVE_ONCE_LEN]) {
    MockOnceCtx *c = (MockOnceCtx *)p;
    memcpy(c->content, b, 8U);
    c->wrote_sync = 1;
    return true;
}

static void test_native_once(void) {
    MockOnceCtx c = { { true, false, 0U, 0600U, 1U, 8ULL }, { 'n','a','t','i','v','e','1','\n' }, 0 };
    EldenNativeOnceIo io = { &c, mock_once_meta, mock_once_read, mock_once_write };
    assert(elden_native_once_consume(&io));
    assert(c.wrote_sync == 1 && memcmp(c.content, "native0\n", 8U) == 0);
    assert(!elden_native_once_consume(&io)); /* already consumed */

    c.meta.mode = 0620U; /* group-writable -> reject */
    memcpy(c.content, "native1\n", 8U);
    c.wrote_sync = 0;
    assert(!elden_native_once_consume(&io) && c.wrote_sync == 0);

    c.meta.mode = 0600U;
    c.meta.is_symlink = true;
    assert(!elden_native_once_consume(&io) && c.wrote_sync == 0);
    printf("PASS EldenNativeOnce (IO_SYNC consume-before-activate)\n");
}

int main(void) {
    test_iomfb_completion_mask();
    test_dp_link_policy();
    test_dbg_sync_guard();
    test_touch_latch();
    test_ufs_ah8_screen();
    test_wifi_bt_r159();
    test_mic_and_camera_tables();
    test_native_once();
    printf("ALL WAVE 14.2-HW-2 OFFLINE TESTS PASSED\n");
    return 0;
}
