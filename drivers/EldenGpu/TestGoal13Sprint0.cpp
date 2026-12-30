// SPDX-License-Identifier: BSD-2-Clause-Patent
// Goal 13 Extreme Sprint 13.0 host ASan/UBSan verification suite:
//   - EldenGpuDcvsPolicy.h (1000ms lease, stepped idle ramp-down, display-wait hold, thermal hysteresis)
//   - EldenSm8750Llcc.h (SM8750 6 MiB GPU LLCC SCID 9/11 + ISLAND1 SCID 12 safety fence)
//   - EldenDpuDirectScanout.h (DPU 12.0 UBWC 5.0 3-word MDSS allowlist, MDSS+0x150=4, geometry bounds)
//   - NativeLatchSchedule.h (2-Stage PLL scheduling + 120Hz/165Hz latch-up escape)
#define ELDEN_DPU_SMMU_HOST_TEST 1
#define ELDEN_DPU_DIRECT_HOST_TEST 1
#define ELDEN_DPU_UBWC_REG_HOST_TEST 1

#include "EldenGpuDcvsPolicy.h"
#include "EldenSm8750Llcc.h"
#include "../../profiles/v104-display-cache/sources/EldenDpuDirectScanout.h"
#include "../../profiles/v104-display-cache/sources/EldenDpuUbwcRegistry.h"
#include "../../profiles/v104-display-cache/sources/NativeLatchSchedule.h"
#include "../../profiles/v104-display-cache/sources/NativeScanReturn.h"
#include "../../profiles/v104-display-cache/sources/NativeSnapshotPin.h"
#include "../../profiles/v104-display-cache/sources/NativeTimedPresent.h"

#include <cassert>
#include <cstdio>
#include <cstring>
#include <unordered_map>

namespace {

// ---------------------------------------------------------------------------
// 1. G13-02 GPU DCVS Policy (lease=1000ms + stepped idle ramp-down)
// ---------------------------------------------------------------------------
void test_dcvs_policy() {
    static_assert(ELDEN_GPU_DCVS_TUNE_DEFAULT == 1U, "DCVS tune default must be ON");
    static_assert(ELDEN_GPU_RENDER_LEASE_MS_DEFAULT == 1000U, "G13-02 lease must be 1000ms");
    static_assert(ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT == 6U, "G14-R4 active min OPP must be 6");
    static_assert(ELDEN_GPU_DCVS_IDLE_STEP_QUIET_US == 800000ULL, "step starts at 800ms");
    static_assert(ELDEN_GPU_DCVS_DEEP_IDLE_QUIET_US == 2000000ULL, "OPP 1 only after 2.0s");

    // During cold floor or recent display wait, hold >= eff_min and step slowly (-1 max)
    assert(elden_gpu_dcvs_idle_target(10u, 5u, 1500000ull, 1, 0) == 9u);
    assert(elden_gpu_dcvs_idle_target(5u, 5u, 2500000ull, 0, 1) == 5u);
    assert(elden_gpu_dcvs_idle_target(4u, 5u, 2500000ull, 0, 1) == 5u);

    // < 800ms quiet: hold current OPP
    assert(elden_gpu_dcvs_idle_target(10u, 5u, 799999ull, 0, 0) == 10u);

    // 800ms..1999ms quiet: stepped ramp-down by at most 2 OPPs per tick, soft floor 3
    assert(elden_gpu_dcvs_idle_target(10u, 5u, 800000ull, 0, 0) == 8u);
    assert(elden_gpu_dcvs_idle_target(8u, 5u, 1300000ull, 0, 0) == 6u);
    assert(elden_gpu_dcvs_idle_target(6u, 5u, 1800000ull, 0, 0) == 4u);
    assert(elden_gpu_dcvs_idle_target(4u, 5u, 1999999ull, 0, 0) == 3u);
    assert(elden_gpu_dcvs_idle_target(3u, 5u, 1999999ull, 0, 0) == 3u);

    // >= 2000ms true quiet without display wait: cleanly drop to OPP 1
    assert(elden_gpu_dcvs_idle_target(3u, 5u, 2000000ull, 0, 0) == 1u);
    assert(elden_gpu_dcvs_idle_target(10u, 5u, 2500000ull, 0, 0) == 1u);

    // Thermal 2C hysteresis curve (85/92/96 C in EldenGpuDcvsPolicy.h:106-108)
    struct elden_gpu_thermal_state th = {0};
    assert(elden_gpu_thermal_cap_level(&th, 84999, 0u, 14u, 1) == 14u);
    assert(elden_gpu_thermal_cap_level(&th, 85000, 0u, 14u, 1) == 12u);
    assert(elden_gpu_thermal_cap_level(&th, 83500, 0u, 14u, 1) == 12u); // hysteresis holds stage 1
    assert(elden_gpu_thermal_cap_level(&th, 82999, 0u, 14u, 1) == 14u); // drops back to 0
    assert(elden_gpu_thermal_cap_level(&th, 92000, 0u, 14u, 1) == 8u);
    assert(elden_gpu_thermal_cap_level(&th, 96000, 0u, 14u, 1) == 4u);

    std::printf("[PASS] test_dcvs_policy\n");
}

// ---------------------------------------------------------------------------
// 2. G13-02 SM8750 6 MiB GPU LLCC + ISLAND1 SCID 12 Safety Fence
// ---------------------------------------------------------------------------
struct MockLlcc {
    std::unordered_map<uint64_t, uint32_t> regs;
    bool mutateIslandOnGpuWrite = false;
    bool corruptReadbackSlice9 = false;
    bool failActPollSlice11 = false;
    uint32_t delays = 0;

    static uint64_t key(unsigned block, uint32_t off) {
        return (static_cast<uint64_t>(block) << 32) | off;
    }

    void seedSm8750Default() {
        regs.clear();
        regs[key(EldenLlccBroadcastOr, EldenLlccCommonHwInfo)] = 0x06000001u;
        regs[key(EldenLlccChannel0, EldenLlccCommonStatus0)] = (4u << 28); // 4 banks
        // ISLAND1 SCID 12 live firmware attributes
        const uint32_t iAttr0 = EldenLlccAttr0Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
        const uint32_t iAttr1 = EldenLlccAttr1Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
        const uint32_t iStat  = EldenLlccSliceIsland1 * EldenLlccActCtrlStride + EldenLlccStatusOffset;
        regs[key(EldenLlccBroadcastOr, iAttr0)] = 0x7FFFFFFFu;
        regs[key(EldenLlccBroadcastOr, iAttr1)] = 0x00000000u;
        regs[key(EldenLlccBroadcastOr, iStat)]  = EldenLlccStatusActive;
    }
};

int mockLlccRead32(void *cookie, unsigned block, uint32_t off, uint32_t *val) {
    auto *m = static_cast<MockLlcc *>(cookie);
    auto it = m->regs.find(MockLlcc::key(block, off));
    *val = (it != m->regs.end()) ? it->second : 0u;
    return 0;
}

int mockLlccWrite32(void *cookie, unsigned block, uint32_t off, uint32_t val) {
    auto *m = static_cast<MockLlcc *>(cookie);
    if (m->corruptReadbackSlice9 &&
        off == (EldenLlccAttr3Base + EldenLlccAttrStride * EldenLlccSliceGpu)) {
        m->regs[MockLlcc::key(block, off)] = val ^ 1u;
        return 0;
    }
    m->regs[MockLlcc::key(block, off)] = val;

    if (m->mutateIslandOnGpuWrite &&
        off == (EldenLlccAttr1Base + EldenLlccAttrStride * EldenLlccSliceGpu)) {
        const uint32_t iAttr0 = EldenLlccAttr0Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
        m->regs[MockLlcc::key(EldenLlccBroadcastOr, iAttr0)] = 0x00000000u; // simulate ISLAND1 corruption
    }

    // Handle activate trigger on BroadcastOr ctrl register
    if (block == EldenLlccBroadcastOr && (off % EldenLlccActCtrlStride) == 0u &&
        (val & EldenLlccActTrig) != 0u) {
        const uint32_t slice = off / EldenLlccActCtrlStride;
        const uint32_t status = off + EldenLlccStatusOffset;
        if (!(m->failActPollSlice11 && slice == EldenLlccSliceGpuHtw)) {
            m->regs[MockLlcc::key(EldenLlccBroadcastAnd, status)] =
                EldenLlccStatusActive | EldenLlccStatusActDone;
            m->regs[MockLlcc::key(EldenLlccBroadcastOr, status)] =
                EldenLlccStatusActive | EldenLlccStatusActDone;
        }
    }
    return 0;
}

int mockLlccDelayUs(void *cookie, unsigned us) {
    auto *m = static_cast<MockLlcc *>(cookie);
    m->delays += us;
    return 0;
}

void test_sm8750_llcc() {
    // 2a. Nominal SM8750 4-bank 6 MiB GPU LLCC enablement
    MockLlcc mock;
    mock.seedSm8750Default();
    EldenLlccIo io = {&mock, mockLlccRead32, mockLlccWrite32, mockLlccDelayUs};
    EldenLlccState st{};
    assert(elden_llcc_enable_gpu(&io, &st) == EldenLlccOk);
    assert(st.probed == 1u && st.banks == 4u);
    assert(st.island_preserved == 1u);
    assert(st.island_attr0_before == 0x7FFFFFFFu && st.island_attr0_after == 0x7FFFFFFFu);
    assert(elden_llcc_active_gpu_scid(&st) == EldenLlccSliceGpu);
    assert((st.active & (1ull << EldenLlccSliceGpu)) != 0ull);
    assert((st.active & (1ull << EldenLlccSliceGpuHtw)) != 0ull);

    // Verify exact SM8750 register math from GOAL-13-SSOT:
    // SCID 9 (5632 KiB / 4 banks / 64B = 0x5800), SCID 11 (512 KiB / 4 banks / 64B = 0x800)
    const uint32_t s9Attr3  = EldenLlccAttr3Base + EldenLlccAttrStride * EldenLlccSliceGpu;
    const uint32_t s11Attr3 = EldenLlccAttr3Base + EldenLlccAttrStride * EldenLlccSliceGpuHtw;
    assert(mock.regs[MockLlcc::key(EldenLlccBroadcastOr, s9Attr3)] == 0x00005800u);
    assert(mock.regs[MockLlcc::key(EldenLlccBroadcastOr, s11Attr3)] == 0x00000800u);
    assert((mock.regs[MockLlcc::key(EldenLlccBroadcastOr, EldenLlccWrsEn)] & (1u << 9)) != 0u);
    assert((mock.regs[MockLlcc::key(EldenLlccBroadcastOr, EldenLlccWrsCacheableEn)] & (1u << 9)) != 0u);
    assert((mock.regs[MockLlcc::key(EldenLlccBroadcastOr, EldenLlccWrsEn)] & (1u << 11)) == 0u);

    // 2b. Fence 1 negative test: if ISLAND1 SCID 12 mutates, must abort GPU SCID 9 tagging!
    MockLlcc mockIsland;
    mockIsland.seedSm8750Default();
    mockIsland.mutateIslandOnGpuWrite = true;
    EldenLlccIo ioIsland = {&mockIsland, mockLlccRead32, mockLlccWrite32, mockLlccDelayUs};
    EldenLlccState stIsland{};
    assert(elden_llcc_enable_gpu(&ioIsland, &stIsland) == EldenLlccIslandFault);
    assert(stIsland.island_preserved == 0u);
    assert(elden_llcc_active_gpu_scid(&stIsland) == 0u);

    // 2c. Readback mismatch negative test: abandons SCID 9 without touching SCID 12
    MockLlcc mockRb;
    mockRb.seedSm8750Default();
    mockRb.corruptReadbackSlice9 = true;
    EldenLlccIo ioRb = {&mockRb, mockLlccRead32, mockLlccWrite32, mockLlccDelayUs};
    EldenLlccState stRb{};
    assert(elden_llcc_enable_gpu(&ioRb, &stRb) == EldenLlccReadback);
    assert((stRb.abandoned & (1ull << EldenLlccSliceGpu)) != 0ull);
    assert(elden_llcc_active_gpu_scid(&stRb) == 0u);
    assert(stRb.island_preserved == 1u);

    // 2d. Reject direct attempts to mutate SCID 12
    EldenLlccSliceConfig badCfg = {EldenLlccSliceIsland1, 512u, 1u, 1u, 0xFFFFFFFFu, 0u, 0u, 0u};
    assert(elden_llcc_activate_slice(&io, &st, &badCfg) == EldenLlccArgument);

    // 2e. Verify GBIF SCACHE constants match SM8750 Adreno 830 spec
    static_assert(EldenA830GbifScacheCntl0Reg == 0x03C01u, "GBIF_SCACHE_CNTL0");
    static_assert(EldenA830GbifScacheCntl1Reg == 0x03C02u, "GBIF_SCACHE_CNTL1");
    static_assert(EldenA830GbifScacheCntl0Scid9 == 0x02492500u, "GBIF_SCACHE_CNTL0 SCID9");
    static_assert(EldenA830GbifScacheCntl1Scid9 == 0x09249249u, "GBIF_SCACHE_CNTL1 SCID9");

    std::printf("[PASS] test_sm8750_llcc\n");
}

// ---------------------------------------------------------------------------
// 3. G13-02 DPU 12.0 UBWC 5.0 Read-Only Scanout Guards & Geometry
// ---------------------------------------------------------------------------
void test_dpu_ubwc5() {
    using namespace elden_dpu_direct;
    // Exact SM8750 DPU 12.0 UBWC 5.0 constants (NEVER DPU 9.0's 2!)
    static_assert(kMdssUbwcStatic == 0x144u, "MDSS+0x144");
    static_assert(kMdssUbwcCtrl2 == 0x150u, "MDSS+0x150");
    static_assert(kMdssUbwcPredMode == 0x154u, "MDSS+0x154");
    static_assert(kMdssUbwcStaticVal == 0x103Eu, "UBWC_STATIC=0x103e");
    static_assert(kMdssUbwcCtrl2Val == 4u, "DPU 12.0 UBWC_CTRL_2 MUST be 4 (not 2!)");
    static_assert(kMdssUbwcPredVal == 1u, "UBWC_PREDICTION_MODE=1");
    static_assert(kUbwcFetchConfig == 0x000C0087u, "HBB=16 fetch config");
    static_assert(kUbwcStaticCtrl == 0xC0000000u, "SSPP UBWC static");

    // Strict 3-word MDSS top allowlist
    assert(isMdssWord(0x144u));
    assert(isMdssWord(0x150u));
    assert(isMdssWord(0x154u));
    assert(!isMdssWord(0x000u));
    assert(!isMdssWord(0x010u));
    assert(!isMdssWord(0x148u));
    assert(!isMdssWord(0x158u));

    // VIG0/VIG1 SSPP UBWC offsets allowed, unrelated MDP offsets rejected
    assert(storeAllowedMdpOff(kVig0Base + kSsppSrc2Addr));
    assert(storeAllowedMdpOff(kVig1Base + kSsppOpMode));
    assert(storeAllowedMdpOff(kVig0Base + kSsppUbwcStatic));
    assert(storeAllowedMdpOff(kVig1Base + kSsppCdpCntl));
    assert(!storeAllowedMdpOff(0x00000000u));
    assert(!storeAllowedMdpOff(kVig0Base + 0x1FCu));

    // Valid Y700 1904x3040 RGBA8888 UBWC 5.0 geometry:
    // rowBytes = 7680 (align256(1904*4=7616) = 7680)
    // flagsRowBytes = 128 (align64(ceil(1904/16)=119) = 128)
    // flagsBytes = align4096(ceil(3040/4)*128 = 760*128 = 97280) = 98304 (0x18000)
    // totalBytes = 98304 + 3040*7680 = 23,445,504 <= kMaxFrameBytes (24,117,248)
    assert(eligibleUbwcSurface(1904u, 3040u, 7680u, 128u, 98304ull, 98304ull, 23445504ull));
    // Reject wrong dimensions, unaligned strides, unaligned pixelOffset, or Bank 2 overflow
    assert(!eligibleUbwcSurface(3040u, 1904u, 7680u, 128u, 98304ull, 98304ull, 23445504ull));
    assert(!eligibleUbwcSurface(1904u, 3040u, 7616u, 128u, 98304ull, 98304ull, 23445504ull)); // not 256B aligned
    assert(!eligibleUbwcSurface(1904u, 3040u, 7680u, 120u, 98304ull, 98304ull, 23445504ull)); // not 64B aligned
    assert(!eligibleUbwcSurface(1904u, 3040u, 7680u, 128u, 98304ull, 98304ull + 16ull, 23445520ull)); // not 4K aligned
    assert(!eligibleUbwcSurface(1904u, 3040u, 7680u, 128u, 98304ull, 98304ull, 23445503ull)); // allocation too small
    assert(!eligibleUbwcSurface(1904u, 3040u, 12288u, 128u, 98304ull, 98304ull, 40000000ull)); // exceeds kMaxFrameBytes

    std::printf("[PASS] test_dpu_ubwc5\n");
}

// ---------------------------------------------------------------------------
// 4. G13-02 NativeLatchSchedule 2-Stage PLL + 120Hz/165Hz Latch-Up Escape
// ---------------------------------------------------------------------------
void test_latch_schedule() {
    using namespace native_latch;
    // 120Hz at 19.2 MHz timebase: period = 160,000 ticks (~8.333ms), lead=5760 (300us), poll=2880 (150us)
    constexpr uint64_t P = 160000ull;
    Config cfg = {true, true, P, 5760ull, 2880ull};
    uint64_t anchor = 1000000ull;

    // Initial flip early in frame -> Stage 1 coarse sleep to nextVblank - 300us
    Plan p1 = planArm(cfg, anchor, anchor + 20000ull, true);
    assert(p1.mode == Mode::CoarseWakeAt && p1.coarseWake);
    assert(p1.deadline == anchor + P - 5760ull);

    // Post-wake (initial == false) -> Stage 2 fine 150us poll
    Plan p2 = planArm(cfg, anchor, anchor + P - 5760ull, false);
    assert(p2.mode == Mode::FineWakeAt && !p2.coarseWake);

    // Coarse overshoot self-heals by resetting anchor = 0
    bool cw = true;
    uint64_t a = anchor;
    assert(finishLatch(true, false, false, anchor + P + 100ull, a, cw) == LatchOutcome::CoarseOvershoot);
    assert(a == 0ull && !cw);

    // Latch-up escape: target stamped 0.85 periods past nextEdge triggers EscapeLatchup
    const uint64_t now = anchor + 30000ull;
    const uint64_t nextEdge = anchor + P;
    assert(evaluateLatchupEscape(nextEdge + (P * 85ull) / 100ull, now, anchor, P) ==
           LatchupVerdict::EscapeLatchup);
    // Normal target right on nextEdge does NOT escape
    assert(evaluateLatchupEscape(nextEdge, now, anchor, P) == LatchupVerdict::Normal);
    // Explicit future target (>= nextEdge + P) is respected (Normal)
    assert(evaluateLatchupEscape(nextEdge + P, now, anchor, P) == LatchupVerdict::Normal);
    // Stale anchor (> 2 periods old) stays Normal
    assert(evaluateLatchupEscape(anchor + 5ull * P + (P * 85ull) / 100ull,
                                 anchor + 4ull * P, anchor, P) == LatchupVerdict::Normal);

    std::printf("[PASS] test_latch_schedule\n");
}

// ---------------------------------------------------------------------------
// 5. G2-DPU-02/03/04: GOP helpers, 64-slot UBWC 5.0 registry, flip guard
// ---------------------------------------------------------------------------
void test_g2_dpu_helpers() {
    // G2-DPU-02: NativeScanReturn
    native_display::ScanReturn sr;
    sr.reset();
    int pA = 1, pB = 2, pC = 3;
    sr.taken(10u, &pA);
    assert(sr.retired(10u) == nullptr);
    assert(sr.lastShown() == &pA);
    sr.taken(11u, native_display::ScanReturn::kUnchanged);
    assert(sr.retired(11u) == nullptr);
    assert(sr.lastShown() == &pA);
    sr.taken(12u, &pB);
    assert(sr.peekRetired(12u) == &pA);
    assert(sr.retired(12u) == &pA);
    assert(sr.back(&pA) && !sr.back(&pB));
    sr.taken(13u, &pA);
    assert(!sr.back(&pA));
    assert(sr.retired(13u) == &pB);
    assert(sr.lastShown() == &pA && !sr.back(&pC));

    // G2-DPU-02: NativeSnapshotPin
    native_display::SnapshotPin sp;
    int req1 = 7;
    assert(!sp.active());
    assert(sp.begin(1, &pA));
    assert(sp.isPinnedSlot(1) && !sp.isPinnedSlot(0));
    assert(sp.deferRetireIfNeeded(&req1, 12345ull, 1, 2, &pA));
    assert(sp.hasDeferredRetire());
    assert(sp.deferFallbackKickIfActive());
    auto rel = sp.end();
    assert(rel.retireRequest == &req1 && rel.retireTime == 12345ull && rel.rekick);
    assert(!sp.active());

    // G2-DPU-02: NativeTimedPresent latch-up break
    native_timed_present::Clock clk{};
    clk.nowAbsolute = 1000000ull;
    clk.nowContinuous = 1000000ull;
    clk.lastFrameEnd = 900000ull;
    clk.period = 160000ull;
    clk.horizon = 19200000ull;
    clk.accepted = 950000ull;
    clk.phasedOrdinary = false;
    clk.periodCalibrated = true;
    const uint64_t nextEdge = clk.lastFrameEnd + clk.period;
    assert(native_timed_present::decide(nextEdge + (clk.period * 7ull) / 8ull, clk) ==
           native_timed_present::Decision::LatchupBroken);
    assert(native_timed_present::decide(nextEdge + clk.period, clk) ==
           native_timed_present::Decision::Early);

    // G2-DPU-03: 64-slot UBWC 5.0 registry (MDSS+0x150 MUST be 4!)
    static_assert(elden_dpu_ubwc::kMdssUbwcCtrl2Dpu12 == 4u, "UBWC 5.0 DPU 12.0");
    static_assert(elden_dpu_ubwc::kMaxEntries == 64u, "64-slot fixed registry");
    elden_dpu_ubwc::Registry reg;
    reg.reset();
    int comp1 = 1, comp2 = 2;
    bool added = false;
    // Direct entry refcounting
    assert(reg.store(0x10000000ull, nullptr, 23445504u, 98304u, 7680u, 128u, &added) && !added);
    assert(reg.store(0x10000000ull, nullptr, 23445504u, 98304u, 7680u, 128u, &added) && !added);
    assert(reg.count() == 1u);
    assert(reg.clearSurface(0x10000000ull) && reg.count() == 1u);
    assert(reg.clearSurface(0x10000000ull) && reg.count() == 0u);
    // Companion uniqueness & lookup
    assert(reg.store(0x20000000ull, &comp1, 23445504u, 98304u, 7680u, 128u, &added) && added);
    assert(!reg.store(0x20001000ull, &comp1, 23445504u, 98304u, 7680u, 128u, &added) && !added);
    assert(!reg.store(0x20000000ull, &comp2, 23445504u, 98304u, 7680u, 128u, &added) && !added);
    assert(reg.companionMatches(0x20000000ull, &comp1, true));
    assert(!reg.companionMatches(0x20000000ull, &comp2, true));
    void *foundComp = nullptr;
    uint32_t tb = 0u, po = 0u, pp = 0u, fp = 0u;
    assert(reg.lookup(0x20000000ull, &foundComp, &tb, &po, &pp, &fp));
    assert(foundComp == &comp1 && tb == 23445504u && po == 98304u && pp == 7680u && fp == 128u);
    assert(!reg.clearSurface(0x20000000ull)); // companion entry not cleared by direct release
    assert(reg.clearByCompanion(&comp1) && reg.count() == 0u);
    // Fill to 64 slots, reject 65th (never evict active entry)
    for (uint32_t i = 0u; i < elden_dpu_ubwc::kMaxEntries; ++i) {
        assert(reg.store(0x30000000ull + uint64_t(i) * 0x1000ull, nullptr, 23445504u, 98304u, 7680u, 128u));
    }
    assert(reg.count() == 64u);
    assert(!reg.store(0x40000000ull, nullptr, 23445504u, 98304u, 7680u, 128u));
    // Reject bad alignment/bounds
    assert(!reg.store(0x50000001ull, nullptr, 23445504u, 98304u, 7680u, 128u));
    assert(!reg.store(0x50000000ull, nullptr, 23445504u, 98304u, 7616u, 128u));
    reg.setScanoutSlot(0u, 0x20000000ull);
    assert(reg.isScanoutSurface(0x20000000ull) && !reg.isScanoutSurface(0x20001000ull));

    // G2-DPU-04: BaldurDpScanout VSync latch hazard window
    assert(elden_dpu_direct::lineInUnsafeWindow(0u, 3120u));
    assert(elden_dpu_direct::lineInUnsafeWindow(7u, 3120u));
    assert(!elden_dpu_direct::lineInUnsafeWindow(8u, 3120u));
    assert(!elden_dpu_direct::lineInUnsafeWindow(3095u, 3120u));
    assert(elden_dpu_direct::lineInUnsafeWindow(3096u, 3120u));
    assert(elden_dpu_direct::lineInUnsafeWindow(3119u, 3120u));
    assert(!elden_dpu_direct::lineInUnsafeWindow(0u, 0u));

    std::printf("[PASS] test_g2_dpu_helpers\n");
}

} // namespace

int main() {
    test_dcvs_policy();
    test_sm8750_llcc();
    test_dpu_ubwc5();
    test_latch_schedule();
    test_g2_dpu_helpers();
    std::printf("ALL Goal 13 Sprint 13.0 host ASan/UBSan tests PASSED\n");
    return 0;
}
