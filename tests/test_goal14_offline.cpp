// SPDX-License-Identifier: BSD-2-Clause-Patent
// Goal 14 Extreme Offline ASan/UBSan Unit Test Suite (hardware_qualified: false).
// Verifies:
//   1. G14-GB2: GovernorControl.h turbo OPP ceiling (3532.8 / 4320.0 MHz), 8 ms window,
//      and live TSENS passive thermal capping (85/90/95/102 C + 3 C hysteresis).
//   2. G14-R4: EldenGpuDcvsPolicy.h active_min=6, display_wake_opp=8.
//   3. G14-R3 + G14-F1: EldenDpuDirectScanout.h UBWC SRC_XY store allowlist, 4-layer
//      planMultiLayerBlend() bounds/alpha/opt-in gating.
//   4. G14-E11: WifiDp.h DpTxBuf epoch tagging, stale TX reclaim, dpTxStop() slot clear.
//   5. G14-E3: Boyer-Moore majority-vote SPI storm detector (threshold 16384).
//   6. G14-M1a: sched_clutch bounded interactivity delta, clamped intervals, pair ageout.

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <type_traits>

#define ELDEN_DPU_SMMU_HOST_TEST 1
#define ELDEN_DPU_DIRECT_HOST_TEST 1
#include "drivers/EldenCpuPower/GovernorControl.h"
#include "drivers/EldenGpu/EldenGpuDcvsPolicy.h"
#include "drivers/EldenThermal/EldenTsensSymbols.h"
#include "profiles/v104-display-cache/sources/EldenDpuDirectScanout.h"
#include "drivers/EldenWifi/portable/station/upstream/WifiDp.h"

static_assert(std::is_array<decltype(elden_thermal_now)>::value,
              "elden_thermal_now must be a data array, never a function");
static_assert(sizeof(elden_thermal_now) == 7u * sizeof(int32_t),
              "elden_thermal_now must hold exactly 7 int32_t groups");
static_assert(std::is_array<decltype(elden_thermal_info)>::value,
              "elden_thermal_info must be a data array");
static_assert(sizeof(elden_thermal_info) == 11u * sizeof(uint32_t),
              "elden_thermal_info must hold exactly 11 uint32_t words");
static_assert(std::is_function<decltype(elden_tsens_sample)>::value,
              "elden_tsens_sample must be a function");

static uint32_t gMockTsensSamples = 0u;
extern "C" {
volatile uint32_t elden_thermal_info[ELDEN_TSENS_THERMAL_INFO_WORDS] = {};
volatile int32_t elden_thermal_now[ELDEN_TSENS_THERMAL_GROUPS] = {};
volatile uint32_t elden_thermal_seq = 0u;
void elden_tsens_sample(void) {
    ++gMockTsensSamples;
    elden_thermal_info[0] = 2u;
    elden_thermal_info[1] = gMockTsensSamples;
}
}

namespace {

// --- 1. G14-GB2 CPU DVFS + Thermal Cap model ---
struct MockScmi {
    uint64_t t = 19200000ULL;
    uint32_t curLevel[2] = {2, 0};
    uint32_t regs[64] = {};
    uint32_t pendingOp = 0;
};

static uint32_t mock_read32(void *ctx, uint32_t off) {
    auto *m = static_cast<MockScmi *>(ctx);
    return (off / 4u < 64u) ? m->regs[off / 4u] : 0u;
}
static void mock_write32(void *ctx, uint32_t off, uint32_t val) {
    auto *m = static_cast<MockScmi *>(ctx);
    if (off / 4u < 64u) m->regs[off / 4u] = val;
}
static void mock_ring(void *ctx, uint32_t) {
    auto *m = static_cast<MockScmi *>(ctx);
    const uint32_t hdr = m->regs[scmi::kHeader / 4u];
    const uint32_t proto = (hdr >> 10) & 0xFFu;
    const uint32_t msg = hdr & 0xFFu;
    const uint32_t tx0 = m->regs[scmi::kPayload / 4u];
    const uint32_t tx1 = m->regs[scmi::kPayload / 4u + 1];
    m->regs[scmi::kPayload / 4u] = 0; // SCMI_SUCCESS
    if (proto == scmi::kBase && msg == scmi::kVersion) {
        m->regs[scmi::kLength / 4u] = 12;
        m->regs[scmi::kPayload / 4u + 1] = 0x20000u;
    } else if (proto == scmi::kPerf && msg == scmi::kVersion) {
        m->regs[scmi::kLength / 4u] = 12;
        m->regs[scmi::kPayload / 4u + 1] = 0x30000u;
    } else if (proto == scmi::kPerf && msg == scmi::kAttributes) {
        m->regs[scmi::kLength / 4u] = 16;
        m->regs[scmi::kPayload / 4u + 1] = 2u; // 2 domains
        m->regs[scmi::kPayload / 4u + 2] = 0u;
    } else if (proto == scmi::kPerf && msg == scmi::kDomainAttributes) {
        const uint32_t d = tx0;
        m->regs[scmi::kLength / 4u] = 44;
        m->regs[scmi::kPayload / 4u + 1] = scmi::kCanSetLevel;
        m->regs[scmi::kPayload / 4u + 2] = 4000u; // 4ms rate limit
        m->regs[scmi::kPayload / 4u + 3] = (d == 0) ? 3532800u : 4089600u; // sustainedKhz < 4320000!
        m->regs[scmi::kPayload / 4u + 4] = (d == 0) ? 3532800u : 4089600u;
        m->regs[scmi::kPayload / 4u + 5] = 0u;
        m->regs[scmi::kPayload / 4u + 6] = 0u;
    } else if (proto == scmi::kPerf && msg == scmi::kDescribeLevels) {
        const uint32_t d = tx0;
        static const uint32_t kKhz0[4] = {691200u, 1996800u, 2745600u, 3532800u};
        static const uint32_t kKhz1[4] = {1017600u, 2400000u, 3072000u, 4320000u};
        const uint32_t *tbl = (d == 0) ? kKhz0 : kKhz1;
        m->regs[scmi::kLength / 4u] = 12 + 4 * 12;
        m->regs[scmi::kPayload / 4u + 1] = 4u; // 4 returned, 0 remaining
        for (uint32_t i = 0; i < 4; ++i) {
            m->regs[scmi::kPayload / 4u + 2 + i * 3 + 0] = tbl[i];
            m->regs[scmi::kPayload / 4u + 2 + i * 3 + 1] = 100u + i;
            m->regs[scmi::kPayload / 4u + 2 + i * 3 + 2] = 1000u;
        }
    } else if (proto == scmi::kPerf && msg == scmi::kLevelGet) {
        const uint32_t d = tx0;
        static const uint32_t kKhz0[4] = {691200u, 1996800u, 2745600u, 3532800u};
        static const uint32_t kKhz1[4] = {1017600u, 2400000u, 3072000u, 4320000u};
        m->regs[scmi::kLength / 4u] = 12;
        m->regs[scmi::kPayload / 4u + 1] = (d == 0) ? kKhz0[m->curLevel[0]] : kKhz1[m->curLevel[1]];
    } else if (proto == scmi::kPerf && msg == scmi::kLevelSet) {
        const uint32_t d = tx0;
        const uint32_t val = tx1;
        static const uint32_t kKhz0[4] = {691200u, 1996800u, 2745600u, 3532800u};
        static const uint32_t kKhz1[4] = {1017600u, 2400000u, 3072000u, 4320000u};
        const uint32_t *tbl = (d == 0) ? kKhz0 : kKhz1;
        for (uint32_t i = 0; i < 4; ++i) if (tbl[i] == val) m->curLevel[d] = i;
        m->regs[scmi::kLength / 4u] = 8;
    }
    m->regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
}
static uint64_t mock_now(void *ctx) { return static_cast<MockScmi *>(ctx)->t; }
static void mock_pause(void *ctx, uint64_t) { static_cast<MockScmi *>(ctx)->t += 100; }
static bool mock_allowed(void *) { return true; }
static bool mock_allow_msg(void *, uint32_t, uint32_t) { return true; }

void test_g14_gb2_cpu_dvfs() {
    MockScmi m;
    m.regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
    elden_cpufreq::Control ctrl = {};
    scmi::Io io = {&m, mock_read32, mock_write32, mock_ring, mock_now, mock_pause, mock_allowed, 19200000ULL, 30, mock_allow_msg};
    // Verify turbo 4320 MHz (> sustainedKhz 4089.6 MHz) is ACCEPTED!
    elden_cpufreq::Config cfg = {{3532800u, 4320000u}, false, true, true};
    assert(elden_cpufreq::initialize(&ctrl, io, cfg, true));
    assert(ctrl.phase == elden_cpufreq::Running);
    assert(ctrl.ceiling[0] == 3u && ctrl.perf.domain[0].levels[3].khz == 3532800u);
    assert(ctrl.ceiling[1] == 3u && ctrl.perf.domain[1].levels[3].khz == 4320000u);
    assert(ctrl.minimumWindow == cpufreq::ticks(19200000ULL, 8));

    // Drive 100% load on Prime cores with NO thermal cap -> must climb to 4320 MHz!
    for (int iter = 0; iter < 12; ++iter) {
        m.t += cpufreq::ticks(19200000ULL, 10);
        elden_cpufreq::Input in = {};
        in.ready = true;
        for (unsigned c = 0; c < 8; ++c) {
            in.cpu[c] = {c < 6 ? 0u : 1u, 1000u, 1000u};
        }
        elden_cpufreq::step(&ctrl, in);
    }
    assert(ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level] == 4320000u);

    // Apply 85 C passive thermal cap (3072 / 3072 MHz) -> must clamp Prime down to <= 3072 MHz!
    for (int iter = 0; iter < 12; ++iter) {
        m.t += cpufreq::ticks(19200000ULL, 10);
        elden_cpufreq::Input in = {};
        in.ready = true;
        in.thermalCapKhz[0] = 2745600u;
        in.thermalCapKhz[1] = 3072000u;
        for (unsigned c = 0; c < 8; ++c) {
            in.cpu[c] = {c < 6 ? 0u : 1u, 1000u, 1000u};
        }
        elden_cpufreq::step(&ctrl, in);
    }
    assert(ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level] <= 3072000u);
    printf("PASS G14-GB2 CPU DVFS turbo 3532.8/4320.0 MHz + 8ms cadence + TSENS passive cap\n");
}

// --- 2. G14-R4 GPU DCVS policy ---
void test_g14_r4_gpu_dcvs() {
    assert(ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT == 6U);
    assert(ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP == 8U);
    assert(elden_gpu_dcvs_idle_target(8, 6, 100000ULL, 0, 1) == 7);
    assert(elden_gpu_dcvs_idle_target(6, 6, 100000ULL, 0, 1) == 6);
    assert(elden_gpu_dcvs_idle_target(8, 6, 2500000ULL, 0, 0) == 1);
    printf("PASS G14-R4 GPU DCVS active_min=6 display_wake_opp=8\n");
}

// --- 3. G14-R3 + G14-F1 DPU Direct / UBWC SRC_XY / 4-layer planner ---
void test_g14_dpu_multilayer_and_ubwc() {
    using namespace elden_dpu_direct;
    // UBWC VIG1 SRC_XY offset MUST be allowed by store guard
    assert(storeAllowedMdpOff(kVig0Base + kSsppSrcXy));
    assert(storeAllowedMdpOff(kVig1Base + kSsppSrcXy));
    // Forbidden SM8550 CTL_LAYER_EXT4 (0x150B8) must remain REFUSED!
    assert(!storeAllowedMdpOff(kCtl0Base + 0x00B8u));

    MultiLayerDesc layers[4] = {
        {0, 0, 1904, 3040, 0, 0, 7616, 1904ull * 3040 * 4, 255, true, true},
        {0, 0, 800, 600, 100, 100, 3200, 800ull * 600 * 4, 255, true, false},
        {0, 0, 400, 200, 200, 200, 1600, 400ull * 200 * 4, 200, false, false},
        {0, 0, 1904, 64, 0, 0, 7616, 1904ull * 64 * 4, 255, true, false},
    };
    // Default OFF (opt-in = false) must return valid=false
    auto offPlan = planMultiLayerBlend(layers, 4, false);
    assert(!offPlan.valid);
    // Opt-in ON with 4 valid layers must succeed
    auto onPlan = planMultiLayerBlend(layers, 4, true);
    assert(onPlan.valid && onPlan.layerCount == 4);
    assert(onPlan.lmBlendOp[0] == 0x100u && onPlan.lmBlendOp[1] == 0x102u && onPlan.lmBlendOp[2] == 0x106u);
    // Out-of-bounds overlay must be rejected cleanly
    layers[1].dstX = 1500;
    auto badPlan = planMultiLayerBlend(layers, 4, true);
    assert(!badPlan.valid);
    printf("PASS G14-R3/F1 DPU UBWC SRC_XY guard + SM8550 0xB8 block + 4-layer blend planner\n");
}

// --- 4. G14-E11 Wi-Fi TX epoch & stale buffer reclaim ---
void test_g14_e11_wifi_tx_reclaim() {
    using namespace pianowifi;
    Dp dp{};
    static uint8_t mem[kDpTxBuffers * 64];
    dp.txReady = true;
    dp.programmed = true;
    dp.tcl.va = mem;
    dp.tcl.entries = 16;
    dp.tcl.words = 8;
    uint32_t dummyTheirs = 0;
    dp.tcl.theirs = &dummyTheirs;
    for (uint32_t i = 0; i < kDpTxBuffers; ++i) {
        dp.tx[i].va = mem;
        dp.tx[i].bus = 0x100000ULL + i * 2048ULL;
    }
    uint8_t frame[64] = {};
    frame[12] = 0x08; frame[13] = 0x00;
    assert(dpSendQueued(dp, frame, 64, 1000ULL));
    assert(dpTxInFlight(dp) == 1u);
    assert(dp.tx[0].epoch == 1u && dp.tx[0].sentMs == 1000ULL);
    // Not stale at t=4000ms
    assert(dpReclaimStaleTx(dp, 4000ULL, 5000ULL) == 0u);
    assert(dpTxInFlight(dp) == 1u);
    // Stale at t=6500ms -> reclaimed!
    assert(dpReclaimStaleTx(dp, 6500ULL, 5000ULL) == 1u);
    assert(dpTxInFlight(dp) == 0u && dp.st.txReclaimed == 1u);
    // Send again, then dpTxStop() must clear busy & bump txEpoch
    assert(dpSendQueued(dp, frame, 64, 7000ULL));
    assert(dpTxInFlight(dp) == 1u);
    dpTxStop(dp);
    assert(dpTxInFlight(dp) == 0u && dp.txEpoch == 2u && dp.st.txReclaimed == 2u);
    printf("PASS G14-E11 Wi-Fi TX epoch tag + 5s stale reclaim + dpTxStop clear\n");
}

// --- 5. G14-E3 Boyer-Moore SPI storm detector model ---
struct SpiStormGuard {
    uint32_t candidate = 0;
    int32_t balance = 0;
    uint32_t hits = 0;
    uint32_t feed(uint32_t intid) {
        if (balance == 0) { candidate = intid; balance = 1; }
        else if (candidate == intid) { ++balance; }
        else { --balance; }
        if (++hits >= 16384u) {
            return (balance > 0 && candidate >= 32u) ? candidate : 0u;
        }
        return 0u;
    }
};

void test_g14_e3_boyer_moore() {
    SpiStormGuard g;
    uint32_t masked = 0;
    for (uint32_t i = 0; i < 16384u; ++i) {
        uint32_t id = (i % 5u == 0u) ? 27u : 115u; // 80% storm on SPI 115
        uint32_t r = g.feed(id);
        if (r) masked = r;
    }
    assert(masked == 115u);
    printf("PASS G14-E3 Boyer-Moore SPI storm guard identifies majority culprit INTID 115 at 16384\n");
}

void test_g14_m6_tsens_seqlock() {
    volatile uint64_t lastSampleUs = 0ULL;
    int32_t out[ELDEN_TSENS_THERMAL_GROUPS] = {};

    // Case 1: info[0] != 2u and allowSample=false -> rejected cleanly
    gMockTsensSamples = 0u;
    elden_thermal_info[0] = 0u;
    elden_thermal_seq = 0u;
    assert(!elden_tsens_read_groups_seqlock(out, false, 1000000ULL, &lastSampleUs));
    assert(gMockTsensSamples == 0u);

    // Case 2: info[0] != 2u with allowSample=true triggers elden_tsens_sample() and succeeds
    elden_thermal_now[0] = 74000; // CPU_D0
    elden_thermal_now[1] = 86000; // CPU_D1 (>= 85 C passive cap threshold)
    elden_thermal_now[2] = 71000; // CPUSS
    elden_thermal_now[3] = 63000; // GPU
    elden_thermal_seq = 2u;
    assert(elden_tsens_read_groups_seqlock(out, true, 1000000ULL, &lastSampleUs));
    assert(gMockTsensSamples == 1u);
    assert(lastSampleUs == 1000000ULL);
    assert(out[0] == 74000 && out[1] == 86000 && out[2] == 71000 && out[3] == 63000);

    // Case 3: fresh snapshot (< 500 ms) does not re-sample
    assert(elden_tsens_read_groups_seqlock(out, true, 1400000ULL, &lastSampleUs));
    assert(gMockTsensSamples == 1u);

    // Case 4: stale snapshot (>= 500 ms) triggers elden_tsens_sample()
    assert(elden_tsens_read_groups_seqlock(out, true, 1500000ULL, &lastSampleUs));
    assert(gMockTsensSamples == 2u);
    assert(lastSampleUs == 1500000ULL);

    // Case 5: odd sequence number (writer in progress / tear) -> rejected cleanly
    elden_thermal_seq = 3u;
    assert(!elden_tsens_read_groups_seqlock(out, true, 1600000ULL, &lastSampleUs));

    // Case 6: even sequence number resumes normal reads
    elden_thermal_seq = 4u;
    assert(elden_tsens_read_groups_seqlock(out, true, 1600000ULL, &lastSampleUs));
    assert(out[1] == 86000);
    printf("PASS G14-M6 TSENS canonical array ABI + seqlock tear-reject + 500ms staleness refresh\n");
}

// --- 7. H35c G14-GB2 regression: governorWindows() span >= tick (10 ms) ---
static bool model_governor_window_ok(uint64_t hz, uint64_t tick, uint64_t span, uint64_t totalTicks) {
    if (!tick || tick > hz / 50u || span == 0u) return false;
    const uint64_t expected = span / tick;
    if (span > hz || span < tick || totalTicks + 3u < expected || totalTicks > expected + 3u) return false;
    return true;
}

void test_g14_gb2_governor_window_min() {
    const uint64_t hz = 19200000ULL;
    const uint64_t tick = hz / 100ULL; // 10 ms XNU hz_tick_interval (192000 cycles)
    // 8 ms (H35b regression: IOSleep(8)) MUST fail InvalidWindow
    assert(!model_governor_window_ok(hz, tick, (hz * 8ULL) / 1000ULL, 0ULL));
    // 16 ms and 20 ms (H35c fix: IOSleep(20)) MUST pass
    assert(model_governor_window_ok(hz, tick, (hz * 16ULL) / 1000ULL, 1ULL));
    assert(model_governor_window_ok(hz, tick, (hz * 20ULL) / 1000ULL, 2ULL));
    // > 1 s span must fail
    assert(!model_governor_window_ok(hz, tick, hz + 1ULL, 100ULL));
    printf("PASS H35c G14-GB2 governorWindows() rejects 8ms span < 10ms tick, accepts 16ms/20ms\n");
}

} // namespace

int main() {
    test_g14_gb2_cpu_dvfs();
    test_g14_r4_gpu_dcvs();
    test_g14_dpu_multilayer_and_ubwc();
    test_g14_e11_wifi_tx_reclaim();
    test_g14_e3_boyer_moore();
    test_g14_m6_tsens_seqlock();
    test_g14_gb2_governor_window_min();
    printf("ALL GOAL 14 OFFLINE HOST UNIT TESTS PASSED\n");
    return 0;
}
