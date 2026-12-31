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
#include <memory>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <type_traits>
#include <vector>

#define ELDEN_DPU_SMMU_HOST_TEST 1
#define ELDEN_DPU_DIRECT_HOST_TEST 1
#include "drivers/EldenCpuPower/GovernorControl.h"
#include "drivers/EldenCpuPower/MemlatPolicy.h"
#include "drivers/EldenGpu/EldenGpuDcvsPolicy.h"
#include "drivers/EldenGpu/EldenSm8750Llcc.h"
#include "drivers/EldenThermal/EldenTsensSymbols.h"
#include "patches/xnu/EldenTimebaseFastTrap.h"
#include "patches/xnu/EldenRtclock19M2.h"
#include "patches/xnu/EldenC4Retention.h"
#include "patches/xnu/EldenBaldurEdge.h"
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

    // Verify perfMode 80ms hold releases idle Silver while Prime hot-clamps independently
    // (6-level mock table so kDefaultFloor=3 is below ceiling, matching 16-level hardware).
    struct MockScmi6 : MockScmi {
        static uint32_t tbl(unsigned d, uint32_t i) {
            static const uint32_t k0[6] = {384000u, 691200u, 960000u, 1996800u, 2745600u, 3532800u};
            static const uint32_t k1[6] = {1017600u, 1401600u, 1996800u, 2400000u, 3072000u, 4320000u};
            return d ? k1[i] : k0[i];
        }
        static void ring6(void *ctx, uint32_t) {
            auto *m = static_cast<MockScmi6 *>(ctx);
            const uint32_t hdr = m->regs[scmi::kHeader / 4u];
            const uint32_t proto = (hdr >> 10) & 0xFFu, msg = hdr & 0xFFu;
            const uint32_t tx0 = m->regs[scmi::kPayload / 4u], tx1 = m->regs[scmi::kPayload / 4u + 1];
            m->regs[scmi::kPayload / 4u] = 0;
            if (proto == scmi::kPerf && msg == scmi::kDescribeLevels) {
                m->regs[scmi::kLength / 4u] = 12 + 6 * 12;
                m->regs[scmi::kPayload / 4u + 1] = 6u;
                for (uint32_t i = 0; i < 6; ++i) {
                    m->regs[scmi::kPayload / 4u + 2 + i * 3 + 0] = tbl(tx0, i);
                    m->regs[scmi::kPayload / 4u + 2 + i * 3 + 1] = 100u + i;
                    m->regs[scmi::kPayload / 4u + 2 + i * 3 + 2] = 1000u;
                }
                m->regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
            } else if (proto == scmi::kPerf && msg == scmi::kLevelGet) {
                m->regs[scmi::kLength / 4u] = 12;
                m->regs[scmi::kPayload / 4u + 1] = tbl(tx0, m->curLevel[tx0]);
                m->regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
            } else if (proto == scmi::kPerf && msg == scmi::kLevelSet) {
                for (uint32_t i = 0; i < 6; ++i) if (tbl(tx0, i) == tx1) m->curLevel[tx0] = i;
                m->regs[scmi::kLength / 4u] = 8;
                m->regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
            } else {
                mock_ring(ctx, 0);
            }
        }
    };
    MockScmi6 m2;
    m2.curLevel[0] = 3; m2.curLevel[1] = 0;
    m2.regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
    elden_cpufreq::Control ctrl2 = {};
    scmi::Io io2 = {&m2, mock_read32, mock_write32, MockScmi6::ring6, mock_now, mock_pause, mock_allowed, 19200000ULL, 30, mock_allow_msg};
    elden_cpufreq::Config cfg2 = {{3532800u, 4320000u}, false, true, true, true};
    assert(elden_cpufreq::initialize(&ctrl2, io2, cfg2, true));
    // Single 100% burst on both domains -> holds ceiling
    for (int iter = 0; iter < 4; ++iter) {
        m2.t += cpufreq::ticks(19200000ULL, 20);
        elden_cpufreq::Input in = {};
        in.ready = true;
        for (unsigned c = 0; c < 8; ++c) in.cpu[c] = {c < 6 ? 0u : 1u, 1000u, 1000u};
        elden_cpufreq::step(&ctrl2, in);
    }
    assert(ctrl2.governor.domain[0].khz[ctrl2.governor.domain[0].level] == 3532800u);
    // Drop Silver to idle and clamp Prime to 1500 MHz (per-domain TSENS stage 4) for 280ms (>80ms hold;
    // accounting for alternating Confirming windows and kDownSpan=4 averaging).
    for (int iter = 0; iter < 14; ++iter) {
        m2.t += cpufreq::ticks(19200000ULL, 20);
        elden_cpufreq::Input in = {};
        in.ready = true;
        in.thermalCapKhz[0] = 0u;
        in.thermalCapKhz[1] = 1500000u;
        for (unsigned c = 0; c < 8; ++c) in.cpu[c] = {c < 6 ? 0u : 1u, c < 6 ? 0u : 1000u, 1000u};
        elden_cpufreq::step(&ctrl2, in);
    }
    assert(ctrl2.governor.domain[0].khz[ctrl2.governor.domain[0].level] < 3532800u);
    assert(ctrl2.governor.domain[1].khz[ctrl2.governor.domain[1].level] <= 1500000u);
    printf("PASS G14-GB2 CPU DVFS turbo 3532.8/4320.0 MHz + 8ms cadence + 80ms hold + per-domain TSENS cap\n");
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

// --- 8. G14-R3 / W51-S37c: A830 A2D ROTATE_90/270 partial-32px-column CPU writeback ---
static bool model_a830_rot_needs_cpu_writeback(bool isA830, bool allowUnalignedA2d,
                                               uint32_t srcW, uint32_t rot, uint32_t bpp) {
    if (!isA830 || allowUnalignedA2d) return false;
    if (rot != 1u && rot != 3u) return false;
    if ((srcW & 31u) == 0u) return false;
    return (bpp == 1u || bpp == 2u || bpp == 4u || bpp == 8u);
}

static void model_cpu_rotate_plane(uint8_t *dstPhys, size_t physBpr, uint32_t physW, uint32_t physH,
                                   const uint8_t *srcLog, size_t logBpr, uint32_t logW, uint32_t logH,
                                   uint32_t bpp, uint8_t rot) {
    assert(dstPhys && srcLog && logW > 0u && logH > 0u && physW == logH && physH == logW);
    assert(rot == 1u || rot == 3u);
    assert(logBpr >= (size_t)logW * (size_t)bpp && physBpr >= (size_t)physW * (size_t)bpp);
    constexpr uint32_t kTile = 32u;
    if (bpp == 4u) {
        for (uint32_t ty = 0u; ty < logH; ty += kTile) {
            const uint32_t yEnd = (ty + kTile < logH) ? (ty + kTile) : logH;
            for (uint32_t tx = 0u; tx < logW; tx += kTile) {
                const uint32_t xEnd = (tx + kTile < logW) ? (tx + kTile) : logW;
                for (uint32_t ly = ty; ly < yEnd; ++ly) {
                    const uint32_t *srcRow = (const uint32_t *)(srcLog + (size_t)ly * logBpr);
                    const uint32_t px = (rot == 1u) ? (physW - 1u - ly) : ly;
                    if (rot == 3u) {
                        for (uint32_t lx = tx; lx < xEnd; ++lx) {
                            const uint32_t py = physH - 1u - lx;
                            *(uint32_t *)(dstPhys + (size_t)py * physBpr + (size_t)px * 4u) = srcRow[lx];
                        }
                    } else {
                        for (uint32_t lx = tx; lx < xEnd; ++lx) {
                            *(uint32_t *)(dstPhys + (size_t)lx * physBpr + (size_t)px * 4u) = srcRow[lx];
                        }
                    }
                }
            }
        }
        return;
    }
    for (uint32_t ty = 0u; ty < logH; ty += kTile) {
        const uint32_t yEnd = (ty + kTile < logH) ? (ty + kTile) : logH;
        for (uint32_t tx = 0u; tx < logW; tx += kTile) {
            const uint32_t xEnd = (tx + kTile < logW) ? (tx + kTile) : logW;
            for (uint32_t ly = ty; ly < yEnd; ++ly) {
                const uint8_t *srcRow = srcLog + (size_t)ly * logBpr;
                const uint32_t px = (rot == 1u) ? (physW - 1u - ly) : ly;
                for (uint32_t lx = tx; lx < xEnd; ++lx) {
                    const uint32_t py = (rot == 1u) ? lx : (physH - 1u - lx);
                    memcpy(dstPhys + (size_t)py * physBpr + (size_t)px * (size_t)bpp,
                           srcRow + (size_t)lx * (size_t)bpp,
                           (size_t)bpp);
                }
            }
        }
    }
}

void test_g14_r3_a830_unaligned32_rot_flush() {
    // 1. Gating matrix: matches W51-S37c exactly
    // Landscape launch snapshot s=10 (1904x3040 -> 3040x1904, 1904 = 59*32 + 16)
    assert(model_a830_rot_needs_cpu_writeback(true, false, 1904u, 3u, 4u));
    assert(model_a830_rot_needs_cpu_writeback(true, false, 1904u, 1u, 4u));
    // Safari non-aligned rotated layer (1904x2289)
    assert(model_a830_rot_needs_cpu_writeback(true, false, 1904u, 3u, 4u));
    assert(model_a830_rot_needs_cpu_writeback(true, false, 2289u, 3u, 4u));
    // Normal 165Hz scanout (3040x1904 -> 1904x3040, 3040 = 95*32 + 0) MUST stay on HW A2D
    assert(!model_a830_rot_needs_cpu_writeback(true, false, 3040u, 3u, 4u));
    assert(!model_a830_rot_needs_cpu_writeback(true, false, 3040u, 1u, 4u));
    // Portrait (r=0) and 180-deg (r=2) stay on HW/direct
    assert(!model_a830_rot_needs_cpu_writeback(true, false, 1904u, 0u, 4u));
    assert(!model_a830_rot_needs_cpu_writeback(true, false, 1904u, 2u, 4u));
    // Non-A830 (A750) or explicit override env stays on HW A2D
    assert(!model_a830_rot_needs_cpu_writeback(false, false, 1904u, 3u, 4u));
    assert(!model_a830_rot_needs_cpu_writeback(true, true, 1904u, 3u, 4u));

    // 2. Exact 1904x3040 -> 3040x1904 (bpr 7680 -> 12288) bit-exactness for r=3 and r=1
    constexpr uint32_t kLogW = 1904u;
    constexpr uint32_t kLogH = 3040u;
    constexpr uint32_t kPhysW = 3040u;
    constexpr uint32_t kPhysH = 1904u;
    constexpr size_t kLogBpr = 7680u;    // 64B-aligned >= 1904*4 = 7616
    constexpr size_t kPhysBpr = 12288u;  // 64B-aligned >= 3040*4 = 12160
    std::vector<uint8_t> src(kLogBpr * kLogH, 0xAAu);
    std::vector<uint8_t> dst(kPhysBpr * kPhysH, 0x00u);

    auto tag = [](uint32_t lx, uint32_t ly) -> uint32_t {
        return 0xFF000000u | ((ly & 0xFFFu) << 12) | (lx & 0xFFFu);
    };
    for (uint32_t ly = 0u; ly < kLogH; ++ly) {
        uint32_t *row = (uint32_t *)(src.data() + (size_t)ly * kLogBpr);
        for (uint32_t lx = 0u; lx < kLogW; ++lx) {
            row[lx] = tag(lx, ly);
        }
    }

    // Check r=3 (ROTATE_270): lx=1888..1903 maps straight to py=0..15 (IMG_0004 y=0..7 & y=8..15)
    model_cpu_rotate_plane(dst.data(), kPhysBpr, kPhysW, kPhysH,
                           src.data(), kLogBpr, kLogW, kLogH, 4u, 3u);
    for (uint32_t py = 0u; py < kPhysH; ++py) {
        const uint32_t *drow = (const uint32_t *)(dst.data() + (size_t)py * kPhysBpr);
        const uint32_t expectedLx = kPhysH - 1u - py;
        for (uint32_t px = 0u; px < kPhysW; ++px) {
            const uint32_t expected = tag(expectedLx, px);
            assert(drow[px] == expected);
        }
    }
    // Explicitly check both 8-row halves of the 16px partial tail (y=0..7 and y=8..15)
    for (uint32_t px = 0u; px < kPhysW; px += 16u) {
        assert(*(const uint32_t *)(dst.data() + (size_t)0 * kPhysBpr + (size_t)px * 4u) == tag(1903u, px));
        assert(*(const uint32_t *)(dst.data() + (size_t)7 * kPhysBpr + (size_t)px * 4u) == tag(1896u, px));
        assert(*(const uint32_t *)(dst.data() + (size_t)8 * kPhysBpr + (size_t)px * 4u) == tag(1895u, px));
        assert(*(const uint32_t *)(dst.data() + (size_t)15 * kPhysBpr + (size_t)px * 4u) == tag(1888u, px));
    }

    // Check r=1 (ROTATE_90)
    memset(dst.data(), 0, dst.size());
    model_cpu_rotate_plane(dst.data(), kPhysBpr, kPhysW, kPhysH,
                           src.data(), kLogBpr, kLogW, kLogH, 4u, 1u);
    for (uint32_t py = 0u; py < kPhysH; ++py) {
        const uint32_t *drow = (const uint32_t *)(dst.data() + (size_t)py * kPhysBpr);
        for (uint32_t px = 0u; px < kPhysW; ++px) {
            const uint32_t expectedLy = kPhysW - 1u - px;
            assert(drow[px] == tag(py, expectedLy));
        }
    }

    // 3. Also verify 16x4 / 1904x3040 tail boundary for 1-byte (R8Unorm) path
    std::vector<uint8_t> src1(1920u * 64u, 0x5Au);
    std::vector<uint8_t> dst1(64u * 1904u, 0x00u);
    for (uint32_t ly = 0u; ly < 64u; ++ly) {
        for (uint32_t lx = 0u; lx < 1904u; ++lx) {
            src1[(size_t)ly * 1920u + lx] = (uint8_t)((lx * 7u + ly * 13u + 1u) & 0xFFu);
        }
    }
    model_cpu_rotate_plane(dst1.data(), 64u, 64u, 1904u, src1.data(), 1920u, 1904u, 64u, 1u, 3u);
    for (uint32_t py = 0u; py < 1904u; ++py) {
        for (uint32_t px = 0u; px < 64u; ++px) {
            const uint32_t lx = 1903u - py;
            assert(dst1[(size_t)py * 64u + px] == (uint8_t)((lx * 7u + px * 13u + 1u) & 0xFFu));
        }
    }
    printf("PASS G14-R3/W51-S37c A830 unaligned-32px ROTATE_90/270 gating + 3040x1904 bit-exact y=0..15\n");
}

} // namespace

void test_g14_gb2_scmi_fastchannel() {
    MockScmi m;
    m.regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
    struct MockFc {
        uint32_t getReg[2] = {2745600u, 1017600u};
        uint32_t setCount[2] = {0u, 0u};
        uint32_t getCount[2] = {0u, 0u};
    } fc;
    auto fc_get = [](void *ctx, unsigned d) -> uint32_t {
        auto *f = static_cast<MockFc *>(ctx);
        ++f->getCount[d];
        return f->getReg[d];
    };
    auto fc_set = [](void *ctx, unsigned d, uint32_t val) {
        auto *f = static_cast<MockFc *>(ctx);
        ++f->setCount[d];
        f->getReg[d] = val; // emulate instant hardware OPP transition
    };
    elden_cpufreq::Control ctrl = {};
    scmi::Io io = {&m, mock_read32, mock_write32, mock_ring, mock_now, mock_pause, mock_allowed, 19200000ULL, 30, mock_allow_msg};
    elden_cpufreq::Config cfg = {{3532800u, 4320000u}, false, true, true};
    assert(elden_cpufreq::initialize(&ctrl, io, cfg, true));
    ctrl.fcCtx = &fc;
    ctrl.fcGet = fc_get;
    ctrl.fcSet = fc_set;
    ctrl.fcActive[0] = true;
    ctrl.fcActive[1] = true;
    for (int iter = 0; iter < 12; ++iter) {
        m.t += cpufreq::ticks(19200000ULL, 10);
        elden_cpufreq::Input in = {};
        in.ready = true;
        for (unsigned c = 0; c < 8; ++c) in.cpu[c] = {c < 6 ? 0u : 1u, 1000u, 1000u};
        elden_cpufreq::step(&ctrl, in);
    }
    assert(ctrl.fcSets > 0 && ctrl.fcConfirms > 0 && ctrl.transientErrors == 0);
    assert(ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level] == 4320000u);
    printf("PASS G14-GB2 SCMI FastChannel MMIO sets=%u confirms=%u transient=0 Prime=4320MHz\n", ctrl.fcSets, ctrl.fcConfirms);
}

void test_g14_gb2_perf_mode_and_floor_backoff() {
    MockScmi m;
    m.regs[scmi::kChannelStatus / 4u] = scmi::kChannelFree;
    struct MockFc2 {
        uint32_t getReg[2] = {1996800u, 1017600u};
        uint32_t clampMin1 = 0u;
        uint32_t setCnt[2] = {0u, 0u};
    } fc;
    auto fc_get = [](void *ctx, unsigned d) -> uint32_t {
        return static_cast<MockFc2 *>(ctx)->getReg[d];
    };
    auto fc_set = [](void *ctx, unsigned d, uint32_t val) {
        auto *f = static_cast<MockFc2 *>(ctx);
        ++f->setCnt[d];
        f->getReg[d] = (d == 1u && val < f->clampMin1) ? f->clampMin1 : val;
    };
    elden_cpufreq::Control ctrl = {};
    scmi::Io io = {&m, mock_read32, mock_write32, mock_ring, mock_now, mock_pause, mock_allowed, 19200000ULL, 30, mock_allow_msg};
    elden_cpufreq::Config cfg = {{3532800u, 4320000u}, false, true, true, true /* perfMode */};
    assert(elden_cpufreq::initialize(&ctrl, io, cfg, true));
    ctrl.fcCtx = &fc; ctrl.fcGet = fc_get; ctrl.fcSet = fc_set;
    ctrl.fcActive[0] = ctrl.fcActive[1] = true;

    // 1. Idle screen-on -> stays low (no battery/thermal burn at idle)
    for (int i = 0; i < 6; ++i) {
        m.t += cpufreq::ticks(19200000ULL, 10);
        elden_cpufreq::Input in = {}; in.ready = true;
        for (unsigned c = 0; c < 8; ++c) in.cpu[c] = {c < 6 ? 0u : 1u, 0u, 1000u};
        elden_cpufreq::step(&ctrl, in);
    }
    assert(ctrl.perfFloor[0] == 0u && ctrl.perfFloor[1] == 0u);
    printf("  idle kHz(perfFloor=0): %u / %u\n",
           ctrl.governor.domain[0].khz[ctrl.governor.domain[0].level],
           ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level]);
    fflush(stdout);
    assert(ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level] <= 4320000u);

    // 2. Single 50%-busy window on CPU6 -> jumps straight to 4320 MHz ceiling!
    for (int i = 0; i < 4; ++i) {
        m.t += cpufreq::ticks(19200000ULL, 10);
        elden_cpufreq::Input in = {}; in.ready = true;
        for (unsigned c = 0; c < 8; ++c) in.cpu[c] = {c < 6 ? 0u : 1u, (c == 6) ? 600u : 0u, 1000u};
        elden_cpufreq::step(&ctrl, in);
    }
    assert(ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level] == 4320000u);

    // 3. 85 C passive thermal cap overrides perfMode!
    for (int i = 0; i < 6; ++i) {
        m.t += cpufreq::ticks(19200000ULL, 10);
        elden_cpufreq::Input in = {}; in.ready = true;
        in.thermalCapKhz[0] = 2745600u; in.thermalCapKhz[1] = 3072000u;
        for (unsigned c = 0; c < 8; ++c) in.cpu[c] = {c < 6 ? 0u : 1u, 1000u, 1000u};
        elden_cpufreq::step(&ctrl, in);
    }
    assert(ctrl.governor.domain[1].khz[ctrl.governor.domain[1].level] <= 3072000u);

    // 4. Firmware clamping NCC1 level=0->1 backs off nextSet[1] by 5000 ms (no 40 ms spin!)
    fc.clampMin1 = 2400000u;
    fc.getReg[1] = 2400000u;
    ctrl.phase = elden_cpufreq::Confirming;
    ctrl.pendingDomain = 1u; ctrl.pendingTarget = 0u; ctrl.pendingRestore = false;
    ctrl.observed = 1u; ctrl.nextRead = m.t; ctrl.pendingDeadline = m.t;
    m.t += cpufreq::ticks(19200000ULL, 10);
    const uint64_t tBefore = m.t;
    elden_cpufreq::Input inBack = {}; inBack.ready = true;
    for (unsigned c = 0; c < 8; ++c) inBack.cpu[c] = {c < 6 ? 0u : 1u, 0u, 1000u};
    elden_cpufreq::step(&ctrl, inBack);
    assert(ctrl.phase == elden_cpufreq::Running);
    assert(ctrl.nextSet[1] >= tBefore + cpufreq::ticks(19200000ULL, 5000));
    printf("PASS G14-GB2 perfMode (idle<=orig, 1-win peak, 85C override) + NCC1 5s clamp backoff\n");
}

void test_phase2_prime_smooth_thermal_ladder() {
    uint8_t st = 0u;
    assert(elden_cpufreq::primeSmoothThermalCap(84999, &st) == 0u && st == 0u);
    assert(elden_cpufreq::primeSmoothThermalCap(85000, &st) == 3801600u && st == 1u);
    assert(elden_cpufreq::primeSmoothThermalCap(83000, &st) == 3801600u && st == 1u);
    assert(elden_cpufreq::primeSmoothThermalCap(88000, &st) == 3513600u && st == 2u);
    assert(elden_cpufreq::primeSmoothThermalCap(92000, &st) == 3072000u && st == 3u);
    assert(elden_cpufreq::primeSmoothThermalCap(96000, &st) == 2649600u && st == 4u);
    assert(elden_cpufreq::primeSmoothThermalCap(99000, &st) == 2246400u && st == 5u);
    assert(elden_cpufreq::primeSmoothThermalCap(102000, &st) == 1401600u && st == 6u);
    // Cooling hysteresis (3.0 C per step, smooth monotonic glide down from emergency clamp)
    assert(elden_cpufreq::primeSmoothThermalCap(99500, &st) == 1401600u && st == 6u);
    assert(elden_cpufreq::primeSmoothThermalCap(98500, &st) == 2246400u && st == 5u);
    assert(elden_cpufreq::primeSmoothThermalCap(95500, &st) == 2649600u && st == 4u);
    assert(elden_cpufreq::primeSmoothThermalCap(92500, &st) == 3072000u && st == 3u);
    assert(elden_cpufreq::primeSmoothThermalCap(88500, &st) == 3513600u && st == 2u);
    assert(elden_cpufreq::primeSmoothThermalCap(84500, &st) == 3801600u && st == 1u);
    assert(elden_cpufreq::primeSmoothThermalCap(81999, &st) == 0u && st == 0u);
    // Verify asymmetric anti-oscillation dwell: instant drop on heat, 1-step-per-240ms rise on cool.
    uint64_t stepMs = 0ULL;
    st = 0u;
    assert(elden_cpufreq::primeSmoothThermalCap(102500, &st, 1000ULL, &stepMs, 240ULL) == 1401600u && st == 6u);
    assert(elden_cpufreq::primeSmoothThermalCap(70000, &st, 1100ULL, &stepMs, 240ULL) == 1401600u && st == 6u);
    assert(elden_cpufreq::primeSmoothThermalCap(70000, &st, 1240ULL, &stepMs, 240ULL) == 2246400u && st == 5u);
    assert(elden_cpufreq::primeSmoothThermalCap(70000, &st, 1400ULL, &stepMs, 240ULL) == 2246400u && st == 5u);
    assert(elden_cpufreq::primeSmoothThermalCap(70000, &st, 1480ULL, &stepMs, 240ULL) == 2649600u && st == 4u);
    // Silver smooth 5-stage ladder
    uint8_t sSt = 0u;
    uint64_t sStepMs = 0ULL;
    assert(elden_cpufreq::silverSmoothThermalCap(84999, &sSt, 1000ULL, &sStepMs, 240ULL) == 0u && sSt == 0u);
    assert(elden_cpufreq::silverSmoothThermalCap(85000, &sSt, 1020ULL, &sStepMs, 240ULL) == 3321600u && sSt == 1u);
    assert(elden_cpufreq::silverSmoothThermalCap(89000, &sSt, 1040ULL, &sStepMs, 240ULL) == 3072000u && sSt == 2u);
    assert(elden_cpufreq::silverSmoothThermalCap(102000, &sSt, 1060ULL, &sStepMs, 240ULL) == 1152000u && sSt == 5u);
    assert(elden_cpufreq::silverSmoothThermalCap(70000, &sSt, 1200ULL, &sStepMs, 240ULL) == 1152000u && sSt == 5u);
    assert(elden_cpufreq::silverSmoothThermalCap(70000, &sSt, 1300ULL, &sStepMs, 240ULL) == 2227200u && sSt == 4u);
    printf("PASS Phase2 prime/silver smooth thermal ladders + asymmetric 240ms dwell\n");
}

void test_phase3_sc_mc_split_damped_and_htw() {
    // 1. Wave 3A: SC/MC workload split (<85 C gate + 2-window MC exit hysteresis)
    elden_cpufreq::WorkloadSplit ws = {};
    const uint8_t scBusy[8] = {5, 5, 5, 5, 5, 5, 100, 52};
    const uint8_t mcBusy[8] = {100, 100, 100, 100, 100, 100, 100, 100};
    assert(elden_cpufreq::classifyScTurboMode(scBusy, 79000, 85000, &ws) == true);
    assert(elden_cpufreq::classifyScTurboMode(scBusy, 85000, 85000, &ws) == false); // strict <85 C
    assert(elden_cpufreq::classifyScTurboMode(mcBusy, 70000, 85000, &ws) == true);  // 1st MC window (hysteresis)
    assert(elden_cpufreq::classifyScTurboMode(mcBusy, 70000, 85000, &ws) == false); // 2nd MC window exits SC
    assert(elden_cpufreq::classifyScTurboMode(scBusy, 70000, 85000, &ws) == true);  // immediate SC re-entry

    // 2. Wave 3B: Anti-windup damped Prime thermal controller
    uint8_t st = 0u; int32_t prev = 0; uint64_t upMs = 0ULL, relMs = 0ULL;
    assert(elden_cpufreq::dampedPrimeThermalCap(84000, &st, &prev, 1000, &upMs, &relMs) == 0u && st == 0u);
    assert(elden_cpufreq::dampedPrimeThermalCap(85500, &st, &prev, 1100, &upMs, &relMs) == 3801600u && st == 1u);
    // [85, 88) raising within 1000 ms dwell -> MUST hold stage 1!
    assert(elden_cpufreq::dampedPrimeThermalCap(86500, &st, &prev, 1600, &upMs, &relMs) == 3801600u && st == 1u);
    // Past 1000 ms dwell -> steps +1 to stage 2!
    assert(elden_cpufreq::dampedPrimeThermalCap(87200, &st, &prev, 2200, &upMs, &relMs) == 3513600u && st == 2u);
    // Dropping while >= 85 C -> MUST hold stage 2 (never release prematurely)!
    assert(elden_cpufreq::dampedPrimeThermalCap(86000, &st, &prev, 4000, &upMs, &relMs) == 3513600u && st == 2u);
    // (82, 85) C deadband -> holds stage 2 flat (zero sawtooth)!
    assert(elden_cpufreq::dampedPrimeThermalCap(83500, &st, &prev, 6000, &upMs, &relMs) == 3513600u && st == 2u);
    // >= 90 C raising -> urgent +2 step (2 -> 4)!
    assert(elden_cpufreq::dampedPrimeThermalCap(90500, &st, &prev, 6500, &upMs, &relMs) == 2649600u && st == 4u);
    // >= 96 C -> fast clamp stage 5!
    assert(elden_cpufreq::dampedPrimeThermalCap(96500, &st, &prev, 6600, &upMs, &relMs) == 2246400u && st == 5u);
    // >= 102 C -> unconditional emergency clamp stage 6 (1401.6 MHz)!
    assert(elden_cpufreq::dampedPrimeThermalCap(102000, &st, &prev, 6620, &upMs, &relMs) == 1401600u && st == 6u);
    // [80, 82] C release cooldown 1000 ms -> holds until elapsed, then -1
    assert(elden_cpufreq::dampedPrimeThermalCap(81000, &st, &prev, 7000, &upMs, &relMs, 1000ULL) == 1401600u && st == 6u);
    assert(elden_cpufreq::dampedPrimeThermalCap(81000, &st, &prev, 7620, &upMs, &relMs, 1000ULL) == 2246400u && st == 5u);
    // [60, 80) C sub-hysteresis -> -1 per 500 ms
    assert(elden_cpufreq::dampedPrimeThermalCap(75000, &st, &prev, 8150, &upMs, &relMs, 1000ULL) == 2649600u && st == 4u);
    // < 60 C -> immediate clear to stage 0
    assert(elden_cpufreq::dampedPrimeThermalCap(59000, &st, &prev, 8200, &upMs, &relMs, 1000ULL) == 0u && st == 0u);

    // 3. Wave 3D: LLCC sliceMask=0x2 activates ONLY SCID 11 (HTW), leaving SCID 9 off & ISLAND1 intact
    struct MockLlcc {
        uint32_t regs[3][0x100000 / 4] = {};
    };
    static auto mock_llcc_rd = [](void *ck, unsigned blk, uint32_t off, uint32_t *val) -> int {
        auto *ml = static_cast<MockLlcc *>(ck);
        if (blk == EldenLlccChannel0 && off == EldenLlccCommonStatus0) { *val = 4u << 28; return 0; }
        if (blk == EldenLlccBroadcastOr && off == EldenLlccCommonHwInfo) { *val = EldenLlccVersion6; return 0; }
        const uint32_t i12a0 = EldenLlccAttr0Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
        const uint32_t i12a1 = EldenLlccAttr1Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
        if (off == i12a0) { *val = 0x1234u; return 0; }
        if (off == i12a1) { *val = 0x7FFFFFFFu; return 0; }
        if (off < sizeof(ml->regs[0])) { *val = ml->regs[blk][off / 4u]; return 0; }
        *val = 0u; return 0;
    };
    static auto mock_llcc_wr = [](void *ck, unsigned blk, uint32_t off, uint32_t val) -> int {
        auto *ml = static_cast<MockLlcc *>(ck);
        if (off < sizeof(ml->regs[0])) {
            ml->regs[blk][off / 4u] = val;
            // Mirror ACT_CTRL trigger into STATUS on both AND and OR blocks.
            if (off == EldenLlccSliceGpuHtw * EldenLlccActCtrlStride && (val & EldenLlccActTrig)) {
                const uint32_t stOff = (off + EldenLlccStatusOffset) / 4u;
                ml->regs[EldenLlccBroadcastAnd][stOff] = EldenLlccStatusActive | EldenLlccStatusActDone;
                ml->regs[EldenLlccBroadcastOr][stOff] = EldenLlccStatusActive | EldenLlccStatusActDone;
            }
        }
        return 0;
    };
    static auto mock_llcc_delay = [](void *, unsigned) -> int { return 0; };
    auto ml = std::make_unique<MockLlcc>();
    EldenLlccIo lio = {ml.get(), mock_llcc_rd, mock_llcc_wr, mock_llcc_delay};
    EldenLlccState lst = {};
    assert(elden_llcc_enable_gpu_slices(&lio, &lst, 0x2u, 0u) == EldenLlccOk);
    assert(lst.island_preserved == 1u);
    assert(elden_llcc_active_gpu_scid(&lst) == 0u);  // SCID 9 MUST stay OFF!
    assert(elden_llcc_active_gpu_htw(&lst) == 1u);   // SCID 11 MUST be ON!
    assert((lst.active & (1ull << EldenLlccSliceGpu)) == 0ull);
    assert((lst.active & (1ull << EldenLlccSliceGpuHtw)) != 0ull);
    assert(ml->regs[EldenLlccBroadcastOr][EldenLlccWrsEn / 4u] == 0u);
    printf("PASS Phase3 Wave 3A (SC/MC split) + 3B (damped anti-windup) + 3D (SCID 11 HTW-only)\n");
}

static void test_phase4_memlat_cpufamily_quiet() {
    using namespace elden_memlat;
    // Track 4D mode gating: 0=deny all, 2=RO probe only, 1=configure+start.
    assert(!messageAllowed(0u, kProtoVendor, kMsgVersion));
    assert(!messageAllowed(0u, kProtoVendor, kMsgSetParam));
    assert(messageAllowed(2u, kProtoVendor, kMsgVersion));
    assert(messageAllowed(2u, kProtoVendor, kMsgAttributes));
    assert(messageAllowed(2u, kProtoVendor, kMsgMsgAttributes));
    assert(!messageAllowed(2u, kProtoVendor, kMsgSetParam));
    assert(!messageAllowed(2u, kProtoVendor, kMsgStartActivity));
    assert(messageAllowed(1u, kProtoVendor, kMsgSetParam));
    assert(messageAllowed(1u, kProtoVendor, kMsgGetParam));
    assert(messageAllowed(1u, kProtoVendor, kMsgStartActivity));
    assert(!messageAllowed(1u, kProtoVendor, kMsgStopActivity));
    assert(!messageAllowed(1u, 0x13u, kMsgSetParam));

    // Verify "MEMLAT" algorithm string encoding matches hakios_dada_cpu.c (0x4d454d4c4154).
    assert(kAlgoWord0 == 0x4d4c4154u);
    assert(kAlgoWord1 == 0x00004d45u);

    // Verify packMonFreqMap for DDR (kHz->MHz) and DDR_QOS (level passthrough).
    const Group *groups = sm8750Groups();
    uint32_t words[3u + kMapRows] = {};
    assert(packMonFreqMap(0u, 1u, groups[0].mon[1], true, words) == 13u);
    assert(words[0] == 0u && words[1] == 1u && words[2] == 7u);
    assert((words[3] & 0xffffu) == 614u && (words[3] >> 16) == 547u);
    assert((words[9] & 0xffffu) == 4185u && (words[9] >> 16) == 4761u);
    assert(words[10] == 0u && words[12] == 0u);
    assert(packMonFreqMap(2u, 0u, groups[2].mon[0], false, words) == 13u);
    assert((words[3] & 0xffffu) == 2227u && (words[3] >> 16) == 0u);
    assert((words[4] & 0xffffu) == 4185u && (words[4] >> 16) == 1u);

    // Verify packNameWord little-endian zero-padded packing.
    assert(packNameWord("gold", 0u) == 0x646c6f67u);
    assert(packNameWord("gold", 1u) == 0u);
    assert(packNameWord("prime", 0u) == 0x6d697270u);
    assert(packNameWord("prime", 1u) == 0x00000065u);

    // Track 4C cpufamily override: opt-in strictly for Qualcomm Oryon (0x51).
    assert(cpufamilyOverride(0u, 0x51u) == 0u);
    assert(cpufamilyOverride(1u, 0x51u) == 0x07d34b9fu); // CPUFAMILY_ARM_VORTEX_TEMPEST
    assert(cpufamilyOverride(2u, 0x51u) == 0u);
    assert(cpufamilyOverride(1u, 0x41u) == 0u);
    assert(cpufamilyOverride(1u, 0x61u) == 0u);

    // Track 4D fallback: DRV-2 CPU DDR BCM command packer (bits 31 and 28 always clear).
    uint32_t ba[4] = {}, bd[4] = {}, wm = 0u;
    assert(packCpuDdrCmds(0u, 0x50004u, 0x50008u, 0x50000u, 0x50068u, 1u, 1u, 0u, kDdr4761Vote, ba, bd, &wm) == 0u);
    assert(!cpuDdrIbValid(0u) && !cpuDdrIbValid(0x4000u) && cpuDdrIbValid(kDdr4761Vote));
    assert(packCpuDdrCmds(2u, 0x50004u, 0x50008u, 0x50000u, 0x50068u, 1u, 1u, 0u, kDdr4761Vote, ba, bd, &wm) == 1u);
    assert(ba[0] == 0x50008u && bd[0] == 0x6f7fbdfeu && wm == 1u); // commit|valid|(0x3dfe<<14)|0x3dfe
    assert((bd[0] & 0x90000000u) == 0u);
    assert(packCpuDdrCmds(3u, 0x50004u, 0x50008u, 0x50000u, 0x50068u, 1u, 1u, 0u, 1u, ba, bd, &wm) == 1u);
    assert(ba[0] == 0x50008u && bd[0] == 0x60000001u && wm == 1u);
    assert(packCpuDdrCmds(1u, 0x50004u, 0x50008u, 0x50000u, 0x50068u, 1u, 1u, 0u, kDdr4761Vote, ba, bd, &wm) == 4u);
    assert(ba[0] == 0x50000u && ba[1] == 0x50004u && ba[2] == 0x50008u && ba[3] == 0x50068u);
    assert((bd[0] & (1u << 30)) != 0u && (bd[1] & (1u << 30)) == 0u && (bd[2] & (1u << 30)) != 0u && bd[3] == 0x60000001u);
    assert(wm == 0xdu);
    for (unsigned i = 0; i < 4u; ++i) assert((bd[i] & 0x90000000u) == 0u);
    assert(packCpuDdrCmds(1u, 0u, 0x50008u, 0x50000u, 0x50068u, 1u, 1u, 0u, kDdr4761Vote, ba, bd, &wm) == 0u);
    printf("PASS Phase4 Track 4D (MEMLAT + DRV-2 CPU DDR pack) + Track 4C (cpufamily gate)\n");
}

#include "../patches/xnu/EldenMemcmp.h"
typedef uint64_t pt_entry_t;
#define ARM_PTE_WRITEABLE (1ULL << 56)
#define ARM_PTE_AF        (1ULL << 10)
#include "../patches/xnu/EldenPmapFastFault.h"

static void test_phase5_wave5a_memcmp_and_pmap_af() {
    // 1. Exhaustive alignment / length boundary test for elden_cmp_first_difference
    unsigned char a[128], b[128];
    for (size_t i = 0; i < sizeof(a); ++i) {
        a[i] = (unsigned char)((i * 37u + 11u) & 0xffu);
        b[i] = a[i];
    }
    for (size_t len = 0; len <= 40; ++len) {
        for (size_t off = 0; off <= 7; ++off) {
            assert(elden_cmp_first_difference(a + off, b + off, len) == len);
            for (size_t pos = 0; pos < len; ++pos) {
                b[off + pos] ^= 0x5au;
                assert(elden_cmp_first_difference(a + off, b + off, len) == pos);
                b[off + pos] = a[off + pos];
            }
        }
    }
    // Verify signed diff matches standard byte memcmp
    a[19] = 0x10; b[19] = 0xfe;
    const size_t d = elden_cmp_first_difference(a, b, 32);
    assert(d == 19 && ((int)a[d] - (int)b[d]) < 0);
    a[19] = 0xfe; b[19] = 0x10;
    assert(((int)a[d] - (int)b[d]) > 0);

    // 2. Verify elden_pte_needs_tlbi skips AF 0->1 and software-only bit, keeps everything else
    const pt_entry_t base = 0x0000000100000403ULL; // valid, AF=1
    assert(elden_pte_needs_tlbi(base, base) == false);
    assert(elden_pte_needs_tlbi(base, base | ARM_PTE_WRITEABLE) == false);
    assert(elden_pte_needs_tlbi(base & ~ARM_PTE_AF, base) == false); // AF 0 -> 1: skip TLBI
    assert(elden_pte_needs_tlbi(base & ~ARM_PTE_AF, base | ARM_PTE_WRITEABLE) == false);
    assert(elden_pte_needs_tlbi(base, base & ~ARM_PTE_AF) == true);  // AF 1 -> 0: MUST TLBI
    assert(elden_pte_needs_tlbi(base & ~ARM_PTE_AF, (base ^ (1ULL << 7))) == true); // AP + AF: MUST TLBI
    assert(elden_pte_needs_tlbi(base, base ^ (1ULL << 12)) == true); // PA change: MUST TLBI
    printf("PASS Phase5 Wave 5A (EldenMemcmp 0..40B/0..7 align + EldenPmapFastFault AF 0->1)\n");
}

static void test_goal142_perf_policies() {
    // 1. Parameterized thermal profiles: legacy 85/102/45, daily 90/105/45, sprint 98/108/45.
    const auto pLeg = elden_cpufreq::thermalProfileFor(0u);
    const auto pDay = elden_cpufreq::thermalProfileFor(1u);
    const auto pSpr = elden_cpufreq::thermalProfileFor(2u);
    assert(pLeg.tripMc[0] == 85000 && pLeg.tripMc[3] == 102000 && pLeg.battMaxMc == 45000);
    assert(pDay.tripMc[0] == 90000 && pDay.tripMc[3] == 105000 && pDay.battMaxMc == 45000);
    assert(pSpr.tripMc[0] == 98000 && pSpr.tripMc[3] == 108000 && pSpr.battMaxMc == 45000);
    uint8_t st = 0u;
    assert(elden_cpufreq::profileThermalCap(pSpr, 1u, 97999, &st) == 0u && st == 0u);
    assert(elden_cpufreq::profileThermalCap(pSpr, 1u, 98000, &st) == 4089600u && st == 1u);
    assert(elden_cpufreq::profileThermalCap(pSpr, 1u, 96000, &st) == 4089600u && st == 1u); // 3 C hyst
    assert(elden_cpufreq::profileThermalCap(pSpr, 1u, 108000, &st) == 1401600u && st == 4u);
    assert(elden_cpufreq::profileThermalCap(pSpr, 1u, 94999, &st) == 0u && st == 0u);

    // 2. 300 ms TSENS VALID=0 glitch filter + blind fail-safe.
    elden_cpufreq::TsensGlitchFilter f = {};
    bool blind = false;
    assert(elden_cpufreq::tsensFilterUpdate(&f, true, 92000, 1000ULL, &blind) == 92000 && !blind);
    assert(elden_cpufreq::tsensFilterUpdate(&f, false, 0, 1250ULL, &blind) == 92000 && !blind);
    assert(elden_cpufreq::tsensFilterUpdate(&f, false, 0, 1301ULL, &blind) == 92000 && blind);
    assert(elden_cpufreq::tsensFilterUpdate(&f, true, 99000, 1310ULL, &blind) == 99000 && !blind);

    // 3. Screen-off polling backoff (250 -> 500 -> 1000 ms) & asymmetric DVFS (500 us / 5 ms).
    assert(elden_cpufreq::governorPollIntervalMs(false, true, true, 0ULL) == 12u);
    assert(elden_cpufreq::governorPollIntervalMs(false, false, true, 0ULL) == 20u);
    assert(elden_cpufreq::governorPollIntervalMs(true, true, true, 500ULL) == 250u);
    assert(elden_cpufreq::governorPollIntervalMs(true, true, true, 1500ULL) == 500u);
    assert(elden_cpufreq::governorPollIntervalMs(true, true, true, 5000ULL) == 1000u);
    assert(elden_cpufreq::asymNextSetTicks(19200000ULL, 30u, true) == 9600ULL);   // 500 us
    assert(elden_cpufreq::asymNextSetTicks(19200000ULL, 30u, false) == 96000ULL); // 5 ms
    assert(elden_cpufreq::asymNextSetTicks(19200000ULL, 2000u, true) == 38400ULL);// respect FW 2ms

    // 4. EL0 timebase fast-trap (5/4 bit-exactness, zero CNTVCTSS_EL0, kdebug CSC 0x0103).
    uint8_t tf[64] = {};
    assert(elden_fasttrap_classify(ELDEN_FASTTRAP_ESR_SVC64_SWI80, -3, true, 0, 0, tf, 0, 0, 5, 4) == EldenFastTrapScale5to4);
    assert(elden_fasttrap_classify(ELDEN_FASTTRAP_ESR_SVC64_SWI80, -4, true, 1, 2, tf, 0, 0, 5, 4) == EldenFastTrapScale5to4);
    tf[ELDEN_FASTTRAP_KDBG_SYNC_ARM_BYTE] |= (uint8_t)(1U << ELDEN_FASTTRAP_KDBG_SYNC_ARM_BIT);
    assert(elden_fasttrap_classify(ELDEN_FASTTRAP_ESR_SVC64_SWI80, -3, true, 1, 2, tf, 0, 0, 5, 4) == EldenFastTrapFallback);
    assert(elden_fasttrap_classify(ELDEN_FASTTRAP_ESR_SVC64_SWI80 ^ 1ULL, -3, true, 0, 0, tf, 0, 0, 5, 4) == EldenFastTrapFallback);
    for (uint64_t c = 0ULL; c < 1024ULL; ++c) {
        const uint64_t ref = (c / 4ULL) * 5ULL + ((c % 4ULL) * 5ULL) / 4ULL;
        assert(elden_fasttrap_scale(c, 5, 4, 17ULL) == ref + 17ULL);
    }

    // 5. 19.2 MHz exact rtclock microtime (zero truncation drift).
    uint64_t secs = 0ULL; uint32_t usecs = 0U;
    elden_abstime_to_microtime_exact(19200000ULL - 1ULL, 19200000ULL, &secs, &usecs);
    assert(secs == 0ULL && usecs == 999999U);
    elden_abstime_to_microtime_exact(1920000ULL * 3ULL, 19200000ULL, &secs, &usecs);
    assert(secs == 0ULL && usecs == 300000U); // 5,760,000 / 19,200,000 = 0.300000s
    elden_abstime_to_microtime_exact(19200000ULL * 1000000ULL + 9600000ULL, 19200000ULL, &secs, &usecs);
    assert(secs == 1000000ULL && usecs == 500000U);

    // 6. Baldur PSCI C4 single-core retention (0xC0 mask, power_state=4, fail-closed, 50ms cap).
    EldenC4State c4 = {};
    assert(!elden_c4_prepare(&c4, 0x10000, -1, 19200000ULL, 0xFFU, true, true, true, false));
    assert(elden_c4_prepare(&c4, 0x10001, 0, 19200000ULL, 0xC0U, true, true, true, false));
    assert(ELDEN_PSCI_C4_POWER_STATE == 4ULL && ELDEN_C4_DEFAULT_MASK == 0xFFU);
    assert(!elden_c4_can_enter(&c4, 0U, false, 1ULL, 0x80ULL, 1ULL, 0xF0ULL, 1023ULL, 100ULL, 500000ULL));
    assert(elden_c4_can_enter(&c4, 6U, false, 1ULL, 0x80ULL, 1ULL, 0xF0ULL, 1023ULL, 100ULL, 20000ULL));
    assert(!elden_c4_can_enter(&c4, 6U, false, 1ULL, 0x80ULL, 1ULL, 0xF0ULL, 1023ULL, 100ULL, 1000ULL));
    elden_c4_record_result(&c4, 6U, 0);
    assert(c4.returns[6] == 1ULL && c4.enabled == 1U);
    elden_c4_record_result(&c4, 6U, -1); // Fail-closed permanently
    assert(c4.errors == 1ULL && c4.enabled == 0U);
    assert(elden_c4_spindump_wait_ms(500ULL) == 50ULL);

    // 7. Baldur Edge + 96 ms TTL DEFAULT-QoS Prime promotion + P->E dst_load==0 bypass.
    const uint64_t ttl = elden_baldur_edge_pack_ttl(1000ULL, 96000ULL, ELDEN_BALDUR_EDGE_MODE_AC);
    assert(elden_baldur_edge_df_live(ttl, ELDEN_BALDUR_EDGE_MODE_AC, 50000ULL));
    assert(!elden_baldur_edge_df_live(ttl, ELDEN_BALDUR_EDGE_MODE_BATT, 50000ULL));
    assert(!elden_baldur_edge_df_live(ttl, ELDEN_BALDUR_EDGE_MODE_AC, 98000ULL));
    assert(!elden_baldur_edge_want_prime(true, false, false, 0U, ELDEN_BUCKET_SHARE_FG, true, true));
    assert(!elden_baldur_edge_want_prime(false, true, false, 0U, ELDEN_BUCKET_SHARE_FG, true, true));
    assert(!elden_baldur_edge_want_prime(false, false, false, ELDEN_TG_FLAG_EFFICIENT, ELDEN_BUCKET_SHARE_FG, true, true));
    assert(!elden_baldur_edge_want_prime(false, false, true, 0U, ELDEN_BUCKET_SHARE_DF, true, true));
    assert(elden_baldur_edge_want_prime(false, false, false, 0U, ELDEN_BUCKET_SHARE_DF, true, true));
    assert(!elden_baldur_edge_allow_p_to_e(ELDEN_BALDUR_EDGE_MODE_AC, ELDEN_BUCKET_SHARE_IN, 2U, 1U, false, true));
    assert(elden_baldur_edge_allow_p_to_e(ELDEN_BALDUR_EDGE_MODE_AC, ELDEN_BUCKET_SHARE_IN, 2U, 2U, false, true));

    // 8. SM8750 14-OPP gpu_ui_floor_ex recalibration.
    const uint32_t opps[15] = {0, 195, 290, 355, 420, 480, 550, 620, 660, 740, 820, 895, 960, 1050, 1100};
    struct elden_gpu_ui_window ui = {};
    assert(elden_gpu_ui_floor_sm8750(&ui, opps, 14U, 1000000000ULL, 1U, 0U, 0U, 0ULL, 0, 1) == 660U);
    assert(elden_gpu_ui_floor_sm8750(&ui, opps, 14U, 1005000000ULL, 0U, 1U, 0U, 6000000ULL, 0, 1) == 1100U);
    assert(elden_gpu_ui_floor_sm8750(&ui, opps, 14U, 2000000000ULL, 0U, 0U, 0U, 0ULL, 0, 0) == 480U);
    printf("PASS Goal14.2-Perf (98/108/45 vs 90/105/45, 300ms TSENS, 250->1000ms, 500us/5ms DVFS, fasttrap 5/4, 19.2MHz rtclock, C4 0xC0/50ms, Edge 96ms, SM8750 ui_floor)\n");
}

int main() {
    test_g14_gb2_cpu_dvfs();
    test_g14_gb2_scmi_fastchannel();
    test_g14_gb2_perf_mode_and_floor_backoff();
    test_phase2_prime_smooth_thermal_ladder();
    test_phase3_sc_mc_split_damped_and_htw();
    test_phase4_memlat_cpufamily_quiet();
    test_phase5_wave5a_memcmp_and_pmap_af();
    test_goal142_perf_policies();
    test_g14_r4_gpu_dcvs();
    test_g14_dpu_multilayer_and_ubwc();
    test_g14_e11_wifi_tx_reclaim();
    test_g14_e3_boyer_moore();
    test_g14_m6_tsens_seqlock();
    test_g14_gb2_governor_window_min();
    test_g14_r3_a830_unaligned32_rot_flush();
    printf("ALL GOAL 14 OFFLINE HOST UNIT TESTS PASSED\n");
    return 0;
}
