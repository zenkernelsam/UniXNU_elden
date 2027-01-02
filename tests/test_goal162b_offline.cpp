// SPDX-License-Identifier: BSD-2-Clause-Patent
// Goal 16.2B (Wave 16.2B) pure-offline ASan/UBSan + source-contract test suite:
//   - WriteBooster.h: runtime-only SET_FLAG {0x0e,0x0f,0x10}, default disabled
//   - UfsDeliverPool.h: Dekker wake-coalescing + read-only MCQ cap decode
//   - EldenPeriodEstimator.c: rejects non-monotonic / idle-gap > 2x nominal
//   - EldenDisplay165HzPacing.c: stale target_ns does not corrupt VSync phase lock
//   - ChargePolicy.c: zero op=0x61 SET emissions (fails closed)
//   - EldenWifiR159Keepalive.c: clean-room ath12k #12 11d completion guard
//   - Source contracts: NativeSource.py, WifiDp.h, Station.cpp, StationOemEapolCritical.py,
//     MhiRuntime.inc, Net17Source.py, SharedNativeSource.py, BridgeSource.py, UartPlatform.c,
//     NativeHost.cpp, aw86927.c, NativeLegacyDisplay.cpp.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>

#include "drivers/EldenUfsQueue/WriteBooster.h"
#include "drivers/EldenUfsQueue/UfsDeliverPool.h"
#include "drivers/EldenFramebuffer/EldenPeriodEstimator.h"
#include "drivers/EldenFramebuffer/EldenDisplay165HzPacing.h"
#include "drivers/EldenPmicGlink/ChargePolicy.h"
#include "drivers/EldenWifi/EldenWifiR159Keepalive.h"

static void test_writebooster_and_deliverpool() {
    assert(ufsWbFlagAllowed(0x0eU));
    assert(ufsWbFlagAllowed(0x0fU));
    assert(ufsWbFlagAllowed(0x10U));
    assert(!ufsWbFlagAllowed(0x0dU));
    assert(!ufsWbFlagAllowed(0x11U));
    UfsWbReport r;
    ufsWbConfigure(r, UfsWbMode::Disabled,
                   [](uint8_t *, uint32_t, uint32_t *) { assert(false); return 0; },
                   [](uint8_t, uint32_t *) { assert(false); return 0; },
                   [](uint8_t, uint32_t *) { assert(false); return 0; },
                   [](uint8_t) { assert(false); return 0; });
    assert(r.state == kUfsWbStateDisabled);
    assert(r.flagsSetCount == 0U);

    UfsDeliverPool pool;
    pool.reset(4U);
    struct FakePort {
        unsigned wakes = 0;
        void wakeOne() { ++wakes; }
        void wakeAll() { ++wakes; }
    } fp;
    assert(pool.notify(fp, 2U) == 2U);
    assert(fp.wakes == 2U);
    __atomic_store_n(&pool.active, 2U, __ATOMIC_SEQ_CST);
    assert(pool.notify(fp, 2U) == 0U); // coalesced
    assert(pool.wakesCoalesced == 1ULL);
    UfsMcqCapInfo mcq = ufsDecodeMcqCap(0x4180001fU, 0x00100707U, 0U);
    assert(mcq.mcqs && mcq.lsdbSupported && !mcq.mcqActive && mcq.sdbSlots == 32U && mcq.mcqMaxQueues == 8U);
    std::printf("PASS WriteBooster.h + UfsDeliverPool.h\n");
}

static void test_period_estimator_and_pacing() {
    const uint64_t nom = ELDEN_DISP_PERIOD_NS_165HZ;
    EldenPeriodEstimator est = {};
    elden_period_est_init(&est, nom);
    assert(elden_period_est_push(&est, 100000000ULL) == nom);
    assert(elden_period_est_push(&est, 100000000ULL + nom) == nom);
    // Non-monotonic timestamp ignored
    assert(elden_period_est_push(&est, 100000000ULL) == nom);
    assert(est.count == 2U);
    // Long idle gap (> 2x nominal) resets window instead of polluting average
    const uint32_t beforeClamps = est.outlier_clamps;
    assert(elden_period_est_push(&est, 100000000ULL + nom * 10ULL) == nom);
    assert(est.outlier_clamps == beforeClamps + 1U);
    assert(est.count == 1U);

    EldenDisplayPacer p = {};
    assert(elden_disp_pacer_init(&p, 165U, 100000000ULL) == 0);
    // Stale target (> 4 frames old) must NOT trigger bogus latch-up reset
    (void)elden_disp_pacer_next_deadline(&p, 100000000ULL + nom * 20ULL, 100000000ULL);
    (void)elden_disp_pacer_next_deadline(&p, 100000000ULL + nom * 21ULL, 100000000ULL);
    assert(p.latchup_resets == 0U);
    // Two consecutive genuinely fresh late frames DO reset
    const uint64_t freshLate = 100000000ULL + nom * 22ULL;
    (void)elden_disp_pacer_next_deadline(&p, freshLate, freshLate - nom * 2ULL);
    (void)elden_disp_pacer_next_deadline(&p, freshLate + nom, freshLate - nom);
    assert(p.latchup_resets == 1U);
    std::printf("PASS EldenPeriodEstimator + EldenDisplay165HzPacing\n");
}

static void test_charge_policy_no_0x61() {
    EldenChargePolicy cp;
    elden_charge_policy_init(&cp);
    elden_charge_policy_link(&cp, true);
    uint8_t msg[24] = {};
    // Read-only GET 0x60 still works
    assert(elden_charge_policy_next(&cp, true, msg) == 24);
    assert(msg[8] == 0x60U);
    // Force SetWindow / SetEnable phases: MUST fail closed without emitting 0x61
    cp.pending = false;
    cp.phase = EldenPolicySetWindow;
    assert(elden_charge_policy_next(&cp, true, msg) == -1);
    assert(cp.phase == EldenPolicyFailed);
    cp.pending = false;
    cp.phase = EldenPolicySetEnable;
    assert(elden_charge_policy_next(&cp, true, msg) == -1);
    assert(cp.phase == EldenPolicyFailed);
    std::printf("PASS ChargePolicy zero op=0x61 SET emissions\n");
}

static void test_wifi_11d_guard() {
    EldenWifi11dGuard g;
    elden_wifi_11d_init(&g);
    assert(!elden_wifi_11d_should_wait(&g));
    __atomic_store_n(&g.state, (uint32_t)EldenWifi11dRunning, __ATOMIC_RELEASE);
    assert(elden_wifi_11d_should_wait(&g));
    elden_wifi_11d_complete(&g, true);
    assert(!elden_wifi_11d_should_wait(&g));
    assert(g.completed_drops == 1U);
    assert(g.state == (uint32_t)EldenWifi11dDropped);
    std::printf("PASS EldenWifi11dGuard (ath12k #12 clean-room)\n");
}

static std::string read_text(const char *path) {
    std::ifstream in(path);
    assert(in.good());
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

static void test_phase2_source_contracts() {
    const auto ufs = read_text("drivers/EldenUfsQueue/NativeSource.py");
    assert(ufs.find("gSlotGeom[slot].bit") != std::string::npos);
    assert(ufs.find("gUfsCoherentTblDma->release()") != std::string::npos);
    assert(ufs.find("__atomic_load_n(&gUfsProbing") != std::string::npos);

    const auto dp = read_text("drivers/EldenWifi/portable/station/upstream/WifiDp.h");
    assert(dp.find("#define ELDEN_WIFI_TX_RING_SIZE 512U") != std::string::npos);
    assert(dp.find("kDpTxBuffers = ELDEN_WIFI_TX_RING_SIZE - 1U") != std::string::npos);
    assert(dp.find("dpTclSpaceCached") != std::string::npos);
    assert(dp.find("dp.txFree[--dp.txFreeTop]") != std::string::npos);

    const auto sta = read_text("drivers/EldenWifi/portable/station/Station.cpp");
    assert(sta.find("arm_ring(dp.txComp,false,saved_dp_vec,32u,1000u);") != std::string::npos);
    assert(sta.find("arm_ring(dp.reo,false,saved_dp_vec,64u,500u);") != std::string::npos);
    assert(sta.find("dpSendQueued(dp,f->bytes,len,now)") != std::string::npos);

    const auto eap = read_text("drivers/EldenWifi/portable/station/StationOemEapolCritical.py");
    assert(eap.find("txAge[kDpTxBuffers]") != std::string::npos);
    assert(eap.find("bytes>=18u?") != std::string::npos);

    const auto mhi = read_text("drivers/EldenPcie/MhiRuntime.inc");
    assert(mhi.find("sw_tx_kicks") != std::string::npos);
    assert(mhi.find("tx_kicks=%u") != std::string::npos);

    const auto net17 = read_text("drivers/EldenWifi/net/Net17Source.py");
    assert(net17.find("else if (!wasPower) { nw_wifi_power(1); }") != std::string::npos);

    const auto sh = read_text("drivers/EldenWifi/SharedNativeSource.py");
    assert(sh.find("uint64_t wlan_deadline=now_us(nullptr)+9000000;") != std::string::npos);

    const auto br = read_text("drivers/EldenBluetooth/BridgeSource.py");
    assert(br.find("cc2035") == std::string::npos);

    const auto uart = read_text("drivers/EldenBluetooth/UartPlatform.c");
    assert(uart.find("if(!done)(void)fail(u,EldenWcnUartTimeout,true);") != std::string::npos);
    assert(uart.find("if(!done)return fail(u,EldenWcnUartTimeout,true);") != std::string::npos);

    const auto nh = read_text("drivers/EldenBluetooth/NativeHost.cpp");
    assert(nh.find("THREAD_ABORTSAFE") != std::string::npos);
    assert(nh.find("__atomic_compare_exchange_n(&gEldenBtHost") != std::string::npos);

    const auto aw = read_text("drivers/EldenHaptics/upstream/aw86927.c");
    assert(aw.find("#define AW8693X_PLAYCFG3_AUTO_BST_MASK\t\tBIT(4)") != std::string::npos);

    const auto disp = read_text("profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp");
    assert(disp.find("validatedEffSurf[8]") != std::string::npos);
    assert(disp.find("EffSurfGuard") != std::string::npos);
    assert(disp.find("elden_dpu_panel_scanout_stopped") != std::string::npos);

    /* G16.1-UX-02 + Wave 1 P0 soft-keyboard restore contracts */
    const auto armdt = read_text("drivers/EldenRtc/upstream/ArmDTPlatform.cpp");
    assert(armdt.find("scArg == 14u") != std::string::npos);
    assert(armdt.find("stVal = (scArg == 14u) ? 2732u : 2388u;") != std::string::npos);
    assert(armdt.find("elden-dyn-dispmode") != std::string::npos);
    assert(armdt.find("elden-app-variant") != std::string::npos);
    assert(armdt.find("elden-thin-bezel") != std::string::npos);

    const auto ld_src = read_text("userland/laninstalld/elden_laninstalld.c");
    assert(ld_src.find("ok=1 buffered_bytes=0 vm.swapin_iotier_boost=%d") != std::string::npos);
    assert(ld_src.find("strcmp(target, \"/kthreads\") == 0") != std::string::npos);
    assert(ld_src.find("kFlavorThreadId64Info = 15") != std::string::npos);
    assert(ld_src.find("kFlavorListThreadIds = 28") != std::string::npos);
    assert(armdt.find("subtype=%u") != std::string::npos);
    assert(armdt.find("\"H14G\"") != std::string::npos);

    const auto wdp = read_text("patches/xnu/EldenWatchdogPolicy.inc");
    assert(wdp.find("ipad13,4-v9") != std::string::npos);
    assert(wdp.find(":st%u") != std::string::npos);
    assert(wdp.find("char want_model[64]") != std::string::npos);
    assert(wdp.find("char prev_model[64]") != std::string::npos);
    std::printf("PASS all Goal 16.2B + G16.1-UX-02 source contracts\n");
}

static void test_p0_stageb_source_contracts() {
    /* P0-1: BatteryRuntime.cpp must NOT clear temperatureCache on transient hold (if(rc)),
     * while elden_battery_runtime_unavailable() MUST still clear it on true link loss. */
    const auto bat = read_text("drivers/EldenPmicGlink/BatteryRuntime.cpp");
    const auto updPos = bat.find("extern \"C\" void elden_battery_runtime_update(");
    const auto unavPos = bat.find("extern \"C\" void elden_battery_runtime_unavailable(");
    assert(updPos != std::string::npos && unavPos != std::string::npos && updPos < unavPos);
    const auto holdStart = bat.find("if(rc){", updPos);
    const auto holdEnd = bat.find("report(text);return;", holdStart);
    assert(holdStart != std::string::npos && holdEnd != std::string::npos && holdEnd < unavPos);
    const auto holdBlock = bat.substr(holdStart, holdEnd - holdStart);
    assert(holdBlock.find("cacheTemperature(nullptr,0)") == std::string::npos);
    const auto unavBlock = bat.substr(unavPos);
    assert(unavBlock.find("cacheTemperature(nullptr,0)") != std::string::npos);

    /* P0-2: XNU fullscreen pager patch in patches/xnu/elden-screen-class-21h461.patch */
    const auto scp = read_text("patches/xnu/elden-screen-class-21h461.patch");
    assert(scp.find("0x1cfa46000ULL") != std::string::npos);
    assert(scp.find("0x19b2000ULL") != std::string::npos);
    assert(scp.find("0x19b23d4ULL") != std::string::npos);
    assert(scp.find("0xf1, 0x6d, 0xce, 0xf8") != std::string::npos);
    assert(scp.find("0xf4, 0x0a, 0x00, 0x34") != std::string::npos);
    assert(scp.find("0x17ffffd2u") != std::string::npos);
    assert(scp.find("ELDEN_SB_FULLSCREEN") != std::string::npos);
    assert(scp.find("elden-sb-fullscreen") != std::string::npos);

    /* P0-3: Packaging script must be StageB-based with zero H39c base hardcoding */
    const auto pkg = read_text("scripts/build_and_package_stage7_fullstack_g162ab_110g.py");
    assert(pkg.find("stage7-fullstack-h39c-110g") == std::string::npos);
    assert(pkg.find("com.apple.iokit.IOHIDEventDriver") != std::string::npos);
    assert(pkg.find("0xfffffff005ab4ae0") != std::string::npos);
    assert(pkg.find("0xfffffff004aaecfc") != std::string::npos);
    assert(pkg.find("mac-address-wifi0") != std::string::npos);
    assert(pkg.find("ELDEN_SB_FULLSCREEN") != std::string::npos);
    std::printf("PASS all P0 StageB source contracts\n");
}

static void test_wave1_offline_contracts() {
    /* W1-A: ScmiGuardScope + exact source contracts (live GovernorControl.h is exercised
     * with generated EldenCpuFreqPolicy.h by tools/test_cpu_governor.py). */
    const auto rt8 = read_text("drivers/EldenCpuPower/RuntimeFull8Core.inc");
    assert(rt8.find("governorControl.scmiGuard = elden_psci_inhibit_cl5;") != std::string::npos);
    assert(rt8.find("ScmiCl5Guard scmiGuard;\n                    elden_cpufreq::step(") == std::string::npos);

    const auto gov_h = read_text("drivers/EldenCpuPower/GovernorControl.h");
    assert(gov_h.find("void (*scmiGuard)(int delta) = nullptr;") != std::string::npos);
    assert(gov_h.find("struct ScmiGuardScope {") != std::string::npos);
    assert(gov_h.find("ScmiGuardScope guard(c);") != std::string::npos);

    const auto tr = read_text("drivers/EldenPcie/TransportNativeRuntime.inc");
    assert(tr.find("__atomic_store_n(&c->transport_wake,1u,__ATOMIC_RELEASE);") != std::string::npos);
    assert(tr.find("__atomic_exchange_n(&c->transport_wake,1u,__ATOMIC_ACQ_REL)==0u") == std::string::npos);

    const auto mhi = read_text("drivers/EldenPcie/MhiRuntime.inc");
    assert(mhi.find("__atomic_store_n(&c->transport_wake,0u,__ATOMIC_RELEASE);") == std::string::npos);
    assert(mhi.find("elden-wifi-pcie") != std::string::npos);

    const auto pmic = read_text("drivers/EldenPmicGlink/PmicClient.cpp");
    assert(pmic.find("5500u:3000u") != std::string::npos);
    assert(pmic.find("elden-pmic") != std::string::npos);

    const auto gpu = read_text("drivers/EldenGpu/RuntimeSource.py");
    assert(gpu.find("if(streak>=3u)") != std::string::npos);
    assert(gpu.find("mbIdleStreak") != std::string::npos);

    const auto vid = read_text("drivers/EldenVideo/PianoVideo.cpp");
    assert(vid.find("(q >= 400u) ? 32u") != std::string::npos);

    const auto hap = read_text("drivers/EldenHaptics/Native.cpp");
    assert(hap.find("screenOff?250:50") != std::string::npos);

    const auto nh = read_text("drivers/EldenBluetooth/NativeHost.cpp");
    assert(nh.find("R1-BT-04") != std::string::npos);
    assert(nh.find("bt_active_win") != std::string::npos);

    /* W1-B: Non-essential launchd storm daemons disabled, core daemons stay enabled */
    const auto wdp = read_text("patches/xnu/EldenWatchdogPolicy.inc");
    const auto ps = wdp.find("policy_unported_prefs_safe[]");
    const auto pe = wdp.find("policy_unported_prefs_safe_audiomxd[]");
    assert(ps != std::string::npos && pe != std::string::npos && ps < pe);
    const auto safe_block = wdp.substr(ps, pe - ps);
    for (const char *k : {"com.apple.backupd", "com.apple.backupd-helper", "com.apple.fitcored",
                          "com.apple.fitnesscoachingd", "com.apple.homeenergyd"}) {
        assert(safe_block.find(k) != std::string::npos);
    }
    for (const char *keep : {"com.apple.locationd", "com.apple.bluetoothd",
                             "com.apple.sharingd", "com.apple.nearbyd"}) {
        assert(safe_block.find(keep) == std::string::npos);
    }
    assert(wdp.find("elden_smoba_metal_cache_clean_g162") == std::string::npos);
    assert(wdp.find("elden_smoba_metal_ctx") == std::string::npos);
    assert(wdp.find("(audiomxd_en ? 15u : 16u) : 15u") != std::string::npos);
    const auto lpol = read_text("scripts/h36b_launchd_policy.py");
    assert(lpol.find("com.apple.backupd.plist") != std::string::npos);
    assert(lpol.find("com.apple.mobileaccessoryupdater.plist") != std::string::npos);

    /* W1-C / Wave A: Dual-VSync HW anchor protection + non-busy touchNotify + MM0 forced wake + boot-args */
    const auto disp = read_text("profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp");
    assert(disp.find("vsyncLastHwIrqAbs") != std::string::npos);
    assert(disp.find("if(gopVsyncPll)vsyncPllAnchor=doneAbs;") == std::string::npos);
    assert(disp.find("elden_period_est_push(&dispPeriodEst,estInputNs)") != std::string::npos);
    assert(disp.find("gopT104LocklessFence ? 10000u : 2000u") != std::string::npos);

    const auto mm0 = read_text("profiles/v104-display-cache/sources/EldenDpuMm0Vote.h");
    assert(mm0.find("if (gMm0.lastAbVote != 0u) return;") == std::string::npos);
    assert(mm0.find("voteKBps(scanoutAvgKBps(kVtotal120, kBaseHz), kMm0PeakKBps, true);") != std::string::npos);

    const auto sp = read_text("drivers/EldenHidDelivery/SourcePatch.py");
    assert(sp.find("IOSleep(2)") != std::string::npos);
    assert(sp.find("IODelay(100)") == std::string::npos);
    assert(sp.find("IOSleep(8)") == std::string::npos);

    const auto pkg = read_text("scripts/build_and_package_stage7_fullstack_g162ab_110g.py");
    assert(pkg.find("R1-BT-04") != std::string::npos);
    assert(pkg.find("ELDEN_BT_CLK_GATE") != std::string::npos);
    assert(pkg.find("'NativeHidInput.late.o': new_hid_o") != std::string::npos);
    assert(pkg.find("elden-touch-fast=1") != std::string::npos);
    assert(pkg.find("elden-touch-latch=1") != std::string::npos);
    assert(pkg.find("ensure_args(old_args, ('elden-wifi-aspm=0', 'elden-thermal-profile=0'))") != std::string::npos);

    /* Wave B: stale validated[8] slot reclaim, userland #<tid> kthread lookup, /stack & /signal & HID fix */
    assert(disp.find("ELDEN_DISPLAY validated_reclaim") != std::string::npos);
    assert(disp.find("const OriginalLegacySwapRequest *pending=pendingSwapRequest();") != std::string::npos);
    const auto uit = read_text("patches/xnu/EldenBootUiTraceProbe.c");
    assert(uit.find("thread->thread_id != target_tid") != std::string::npos);
    const auto lan = read_text("userland/laninstalld/elden_laninstalld.c");
    assert(lan.find("strcmp(target, \"/stack\")") != std::string::npos);
    assert(lan.find("strcmp(target, \"/signal\")") != std::string::npos);
    assert(lan.find("if (g_iokit_h && (!g_hid_client || !g_hid_dispatch || !g_hid_finger))") != std::string::npos);

    /* Wave C1 offline contracts */
    const auto nvt_rt = read_text("drivers/EldenNvt36536/Runtime.cpp");
    assert(nvt_rt.find("(tl_state.armed&&irq==0u)") != std::string::npos);
    const auto dcvs_h = read_text("drivers/EldenGpu/EldenGpuDcvsPolicy.h");
    assert(dcvs_h.find("filter_at_ns") != std::string::npos);
    const auto dscan = read_text("profiles/v104-display-cache/sources/EldenDpuDirectScanout.h");
    assert(dscan.find("isrInFlight") != std::string::npos);
    const auto dvfp = read_text("profiles/v104-display-cache/sources/EldenDpuDarkVfp.h");
    assert(dvfp.find("gDarkVfpLock") != std::string::npos);
    const auto hglue = read_text("scripts/driver-patches/EldenHidGlue.cpp");
    assert(hglue.find("publishLock") != std::string::npos);
    const auto acb = read_text("drivers/EldenAppleIdCompat/EldenAppCodeBlob.h");
    assert(acb.find("memset((void *)memory, 0, allocation);") != std::string::npos);
    std::printf("PASS all Wave 1 (W1-A/B/C) + Wave C1 offline contracts\n");
}

int main() {
    test_writebooster_and_deliverpool();
    test_period_estimator_and_pacing();
    test_charge_policy_no_0x61();
    test_wifi_11d_guard();
    test_phase2_source_contracts();
    test_p0_stageb_source_contracts();
    test_wave1_offline_contracts();
    std::printf("ALL GOAL 16.2B OFFLINE TESTS PASS\n");
    return 0;
}
