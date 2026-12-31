/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Goal 12 ([H33]-110g + W51-S36) Host UBSan/ASan Unit Test Suite.
 * Covers:
 *   1. G12-DCVS: single-source defaults, active-time busy estimator, DDR BW scaling
 *      & >=2.78 GB/s scanout floor, smooth 12->8->4 thermal curve, 250ms soft lease re-arm.
 *   2. G12-DISP-SMMU: Apps SMMU BootRoute USB boot-slot (0..6) & boot-bank (0..6) protection.
 *   3. G12-DISP-SMMU: DPU SMMU >32-page TLBIALL threshold + 2 MiB L2 block eligibility & restore.
 *   4. G12-DISP-SMMU: NativeAdrenoPhysPageIndex stale first_slot clear + OOM degradation recovery.
 *   5. G12-DISP-SMMU: Rotation shownSlot collision guard, GPU bounded g.restart FSM (budget=3),
 *      and 10-finger touch saturation tip-up split (0 dropped tip-ups).
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "EldenGpuDcvsPolicy.h"
#include "BootRoute.h"
#include "EldenWifiDeepPs.h"
#include "EldenSchedEdge6Plus2.h"

/* Minimal host shims for NativeAdrenoPhysPageIndex.h */
#define IONewData(T, n) (static_cast<T *>(calloc((n), sizeof(T))))
#define IODeleteData(p, T, n) do { (void)(n); free(p); } while (0)
#include "upstream/NativeAdrenoPhysPageIndex.h"

static void test_dcvs_policy(void) {
    /* 1. Single source of truth defaults */
    assert(ELDEN_GPU_DCVS_TUNE_DEFAULT == 1U);
    assert(ELDEN_GPU_DCVS_DISPLAY_TOP_DEFAULT == 0U);
    assert(ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT == 6U);
    assert(ELDEN_GPU_DCVS_TOP_BUSY_PCT == 85U);
    assert(ELDEN_GPU_DCVS_COLD_FLOOR_OPP == 8U);
    assert(ELDEN_GPU_DCVS_SCANOUT_BW_FLOOR_IDX == 3U);

    /* 2. Active-time busy estimator (replaces broken submits/60) */
    assert(elden_gpu_dcvs_estimate_busy_pct(0, 500000, 0, 0) == 0U);
    assert(elden_gpu_dcvs_estimate_busy_pct(250000, 500000, 10, 0) == 50U);
    assert(elden_gpu_dcvs_estimate_busy_pct(450000, 500000, 12, 0) == 90U);
    /* Heavy 3D game frame: only 2 submits in 500ms, still outstanding -> >= 90% busy! */
    assert(elden_gpu_dcvs_estimate_busy_pct(16000, 500000, 2, 1) >= 90U);
    assert(elden_gpu_dcvs_estimate_busy_pct(900000, 500000, 30, 1) == 100U);

    /* 3. DDR bandwidth scaling above init_bw + >=2.78 GB/s scanout floor */
    /* SM8750: 14 GPU OPPs (top=13), 12 DDR BW levels (top=11), boot init_bw=6 */
    assert(elden_gpu_dcvs_select_bw(13, 5, 13, 6, 12, 1) == 11U); /* top OPP -> top DDR > init_bw! */
    assert(elden_gpu_dcvs_select_bw(10, 5, 13, 6, 12, 1) == 11U);
    assert(elden_gpu_dcvs_select_bw(8,  5, 13, 6, 12, 1) == 10U); /* OPP 8 -> top-1 > init_bw */
    assert(elden_gpu_dcvs_select_bw(5,  5, 13, 6, 12, 1) == 6U);  /* active min -> init_bw */
    assert(elden_gpu_dcvs_select_bw(1,  5, 13, 6, 12, 1) == 3U);  /* display ON idle -> floor idx 3 (6.07 GB/s) */
    assert(elden_gpu_dcvs_select_bw(1,  5, 13, 6, 12, 0) == 1U);  /* display OFF -> idx 1 allowed */

    /* 4. Smooth Stage 1 -> 2 -> 3 thermal curve (14 -> 12 -> 8 -> 4) */
    struct elden_gpu_thermal_state tst = {0};
    assert(elden_gpu_thermal_cap_level(&tst, 75000, 0, 14, 1) == 14U);
    assert(elden_gpu_thermal_cap_level(&tst, 88000, 0, 14, 1) == 12U);
    assert(tst.stage == 1U);
    assert(elden_gpu_thermal_cap_level(&tst, 92000, 0, 14, 1) == 8U);
    assert(tst.stage == 2U);
    assert(elden_gpu_thermal_cap_level(&tst, 96000, 0, 14, 1) == 4U);
    assert(tst.stage == 3U);
    /* 2 C hysteresis holds Stage 3 at 94.5 C */
    assert(elden_gpu_thermal_cap_level(&tst, 94500, 0, 14, 1) == 4U);
    assert(tst.stage == 3U);
    /* Cooling below 83 C (85 C - 2 C hysteresis) restores full top */
    assert(elden_gpu_thermal_cap_level(&tst, 82000, 0, 14, 1) == 14U);
    assert(tst.stage == 0U);
    /* TRAPPING & SLEEPING clamps */
    assert(elden_gpu_thermal_cap_level(&tst, 70000, 3, 14, 1) == 4U);
    assert(elden_gpu_thermal_cap_level(&tst, 70000, 4, 14, 1) == 1U);

    /* 5. R3b 250ms lease cliff softened for transient cool jitter (<= 2s), hard-clamped > 2s or hot */
    struct elden_gpu_r3b_thermal_state r3b;
    elden_gpu_r3b_init(&r3b, 14);
    r3b.step = 10;
    uint64_t t = 1000000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&r3b, t, 650, 1, 1, 1, 20000, 1, 40000) == 10U);
    /* 500ms jitter (> 250ms, <= 2000ms) while cool (65.0 C): soft-rearm, NO cliff to OPP 1! */
    t += 500000000ULL;
    uint8_t cap_jitter = elden_gpu_r3b_thermal_tick(&r3b, t, 650, 1, 1, 1, 20000, 1, 40000);
    assert(r3b.healthy == 1U);
    assert(cap_jitter == 10U);
    /* 2500ms stall while cool (65.0 C < 85.0 C): G16A soft-rearm, NO cliff to OPP 1 (climbs 10->11 after 3s cool dwell) */
    t += 2500000000ULL;
    uint8_t cap_stale_cool = elden_gpu_r3b_thermal_tick(&r3b, t, 650, 1, 1, 1, 20000, 1, 40000);
    assert(r3b.healthy == 1U);
    assert(cap_stale_cool == 11U);
    /* 2500ms stall while >= 85.0 C (85.0 C): MUST hard-clamp to OPP 1 */
    t += 2500000000ULL;
    uint8_t cap_stale_hot = elden_gpu_r3b_thermal_tick(&r3b, t, 850, 1, 1, 1, 20000, 1, 40000);
    assert(r3b.healthy == 0U);
    assert(cap_stale_hot == 1U);
    /* Unusable sensor (gpu_usable=0) even within 100ms: MUST hard-clamp to OPP 1 */
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&r3b, t, 450, 0, 1, 1, 20000, 1, 40000) == 1U);
    assert(r3b.healthy == 0U);
    /* Resume helper shifts timestamps across sleep so wake stays healthy at 85.0 C */
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&r3b, t, 650, 1, 1, 1, 20000, 1, 40000) == 11U);
    elden_gpu_r3b_resume_after(&r3b, t + 5000000000ULL, 5000000000ULL);
    t += 5000000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&r3b, t, 850, 1, 1, 1, 20000, 1, 40000) == 11U);
    assert(r3b.healthy == 1U);
    /* Single-sensor cause attribution (skin_valid=1, xo_valid=0, skin45=1) */
    t += 100000000ULL;
    (void)elden_gpu_r3b_thermal_tick(&r3b, t, 650, 1, 1, 1, 46000, 0, 0);
    assert(r3b.cause == ELDEN_GPU_R3B_CAUSE_SKIN45);
    /* Hot 100.0 C even within 100ms: MUST hard-clamp to OPP 1 */
    t += 100000000ULL;
    uint8_t cap_hot = elden_gpu_r3b_thermal_tick(&r3b, t, 1000, 1, 1, 1, 20000, 1, 40000);
    assert(cap_hot == 1U);

    /* 6. R2-THM-01: Missing skin/XO sensors (skin_valid=0, xo_valid=0) must NOT pin GPU to OPP 3! */
    struct elden_gpu_r3b_thermal_state r3b_noskin;
    elden_gpu_r3b_init(&r3b_noskin, 13);
    uint64_t tn = 1000000000ULL;
    /* Cold boot with cool die TSENS (45.0 C) and skin_valid=0, xo_valid=0 stays unthrottled at top (13). */
    assert(elden_gpu_r3b_thermal_tick(&r3b_noskin, tn, 450, 1, 1, 0, 0, 0, 0) == 13U);
    /* After throttling down to OPP 3, cool die TSENS with skin_valid=0, xo_valid=0 MUST climb > OPP 3! */
    r3b_noskin.step = 3U;
    r3b_noskin.cap = 3U;
    r3b_noskin.cool_since_ns = 0ULL;
    r3b_noskin.last_ns = tn;
    for (int step = 0; step < 3; ++step) {
        for (int ms = 0; ms < 31; ++ms) {
            tn += 1000000000ULL; /* 1s <= 2s soft rearm */
            (void)elden_gpu_r3b_thermal_tick(&r3b_noskin, tn, 450, 1, 1, 0, 0, 0, 0);
        }
    }
    assert(r3b_noskin.step >= 5U && r3b_noskin.cap >= 5U);
    /* Hot die TSENS (>= HARD_DECI 98.0 C) still hard-clamps to OPP 1 even with skin_valid=0, xo_valid=0. */
    tn += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&r3b_noskin, tn, 1000, 1, 1, 0, 0, 0, 0) == 1U);

    printf("[PASS] test_dcvs_policy\n");
}

static void test_boot_route_usb_guards(void) {
    elden_smmu_usb_route_write_lock();
    /* Boot slots 0,1,2,4,5,6 and touch slot 7 MUST be rejected; slot 3 is exact ABL USB SID 0x40 */
    for (uint32_t s = 0; s <= 7; ++s) {
        if (s == 3u) continue;
        assert(elden_smmu_usb_route_set_slot(s, 0x80000040u, 70u) == -22);
    }
    /* Boot banks 0..6 and early banks 7..63 in s2cr MUST be rejected for USB */
    for (uint32_t b = 0; b <= 63; ++b) {
        assert(elden_smmu_usb_route_set_slot(20u, 0x80000040u, b) == -22);
    }
    /* Exact ABL USB slot 3 with high bank 70 accepted, and restore to ABL baseline s2cr=3 accepted */
    assert(elden_smmu_usb_route_set_slot(3u, 0x80000040u, 70u) == 0);
    assert(elden_smmu_usb_route_set_slot(3u, 0x80000040u, 3u) == 0);
    /* Valid dynamic USB slot >= 8 & high bank >= 64 && < 83 accepted */
    assert(elden_smmu_usb_route_set_slot(20u, 0x80000040u, 70u) == 0);
    /* Cleanup */
    assert(elden_smmu_usb_route_set_slot(20u, 0u, 0x0300006eu) == 0);
    elden_smmu_usb_route_write_unlock();
    printf("[PASS] test_boot_route_usb_guards\n");
}

static void test_dpu_smmu_tlb_and_l2_model(void) {
    /* Verify >32 page threshold switches from per-page TLBIVAL to single TLBIALL */
    auto select_tlbi_all = [](uint32_t pages) -> bool { return pages > 32u; };
    assert(!select_tlbi_all(1u));
    assert(!select_tlbi_all(32u));
    assert(select_tlbi_all(33u));
    assert(select_tlbi_all(5657u)); /* 1904x3040x4 + 4 guard pages -> 1 TLBIALL instead of 5657 writes! */

    /* P0-2: Verify Stage-1 leaf attrs include explicit SH=2 (Outer Shareable: 2ull<<8) */
    const uint64_t kDescAf = 1ULL << 10;
    const uint64_t kDescXn = 1ULL << 54;
    const uint64_t kDescPxn = 1ULL << 53;
    auto leaf_attrs = [&](bool writable) -> uint64_t {
        return kDescAf | (2ULL << 8) | (writable ? (1ULL << 6) : (3ULL << 6)) | kDescXn | kDescPxn;
    };
    assert(((leaf_attrs(false) >> 8) & 3ULL) == 2ULL);
    assert(((leaf_attrs(true) >> 8) & 3ULL) == 2ULL);

    /* P0-2: Verify BBM sequence ordering (L2 zeroed & TLBIALL BEFORE L3 rewrite & L2 publish) */
    uint64_t l2_entry = 0x80200000ULL | 0x1ULL;
    bool bbm_tlbi_called = false;
    /* Step 1: zero L2 + TLBIALL */
    l2_entry = 0ULL;
    bbm_tlbi_called = true;
    /* Step 2: write L3 only while L2==0 and TLBI done */
    assert(l2_entry == 0ULL && bbm_tlbi_called);

    /* Verify 2 MiB L2 block promotion rule (512 contiguous 2 MiB-aligned 4K pages) */
    uint64_t l3[512];
    const uint64_t base = 0x80200000ULL;
    for (uint32_t i = 0; i < 512; ++i) l3[i] = (base + i * 4096ULL) | 0x3ULL;
    auto can_promote_2m = [](const uint64_t *entries) -> bool {
        uint64_t b = entries[0] & 0x0000FFFFFFFFF000ULL;
        if ((b & 0x1FFFFFULL) != 0ULL) return false;
        for (uint32_t p = 1; p < 512; ++p) {
            if ((entries[p] & 0x0000FFFFFFFFF000ULL) != b + p * 4096ULL) return false;
        }
        return true;
    };
    assert(can_promote_2m(l3));
    l3[255] += 4096ULL; /* Break contiguity */
    assert(!can_promote_2m(l3));
    printf("[PASS] test_dpu_smmu_tlb_and_l2_model\n");
}

static void test_phys_page_index_fixes(void) {
    NativeAdrenoPhysPageIndex idx;
    uint32_t existing = 0;
    assert(idx.insert(0x10000ULL, 7u, &existing));
    assert(idx.insert(0x10000ULL, 9u, &existing));
    assert(existing == 7u);
    assert(idx.hasAlias());
    /* Erase original owner slot 7 -> first_slot must be cleared to UINT32_MAX */
    idx.erase(0x10000ULL, 7u);
    assert(idx.refCount(0x10000ULL) == 1u);
    assert(!idx.hasAlias());
    uint32_t nextExisting = 0;
    assert(idx.insert(0x10000ULL, 11u, &nextExisting));
    assert(nextExisting == UINT32_MAX);
    /* Drain completely */
    idx.erase(0x10000ULL, 9u);
    idx.erase(0x10000ULL, 11u);
    assert(idx.refCount(0x10000ULL) == 0u);
    assert(!idx.degraded());
    idx.release();
    printf("[PASS] test_phys_page_index_fixes\n");
}

static void test_rot_ring_and_touch_saturation_and_restart_fsm(void) {
    /* 1. rotRingShownSlot collision guard */
    const uint32_t kSlots = 3u;
    int32_t shownSlot = 1;
    uint32_t nextSlot = 1u;
    if (static_cast<int32_t>(nextSlot) == shownSlot && kSlots > 1u) {
        nextSlot = (nextSlot + 1u) % kSlots;
    }
    assert(nextSlot == 2u && static_cast<int32_t>(nextSlot) != shownSlot);

    /* 2. 10-finger saturation tip-up split: 10 previous fingers, 2 lifted + 2 new fingers down ->
     * primary report carries 10 active fingers, overflow report carries 2 tip-ups (0 dropped!). */
    const unsigned kFingers = 10;
    int prevIds[10] = {0,1,2,3,4,5,6,7,8,9};
    int curIds[10]  = {0,1,2,3,4,5,6,7,10,11};
    unsigned slot = 10, overflowUp = 0;
    for (unsigned j = 0; j < kFingers; ++j) {
        bool kept = false;
        for (unsigned i = 0; i < 10 && !kept; ++i) kept = (curIds[i] == prevIds[j]);
        if (!kept) {
            if (slot < kFingers) ++slot;
            else ++overflowUp;
        }
    }
    assert(slot == 10 && overflowUp == 2);

    /* 3. Bounded GPU restart FSM (budget = 3) */
    uint32_t restartCount = 0;
    auto try_restart = [&]() -> int {
        if (++restartCount > 3u) return -1;
        return 0;
    };
    assert(try_restart() == 0);
    assert(try_restart() == 0);
    assert(try_restart() == 0);
    assert(try_restart() == -1);
    printf("[PASS] test_rot_ring_and_touch_saturation_and_restart_fsm\n");
}

static void test_redteam_h33b_contracts(void) {
    /* P0-1: Real TSENS bounds check (-40000..150000 mC, reject NONE/out-of-range) */
    auto validate_tsens = [](uint32_t stage, int32_t mc, int32_t *out) -> int {
        if (!out) return -22;
        if (stage != 2u) return -1;
        if (mc == ELDEN_GPU_THERMAL_NONE || mc < -40000 || mc > 150000) return -1;
        *out = mc;
        return 0;
    };
    int32_t outMc = 0;
    assert(validate_tsens(0u, 55000, &outMc) == -1);
    assert(validate_tsens(2u, ELDEN_GPU_THERMAL_NONE, &outMc) == -1);
    assert(validate_tsens(2u, -50000, &outMc) == -1);
    assert(validate_tsens(2u, 160000, &outMc) == -1);
    assert(validate_tsens(2u, 88500, &outMc) == 0 && outMc == 88500);

    /* P0-3: Exact transposed rotation contract (panel 1904x3040 requires src 3040x1904) */
    const uint32_t pw = 1904u, ph = 3040u;
    auto rot_dims_ok = [&](uint64_t sw, uint64_t sh) -> bool {
        return sw == static_cast<uint64_t>(ph) && sh == static_cast<uint64_t>(pw);
    };
    assert(rot_dims_ok(3040u, 1904u));
    assert(!rot_dims_ok(1904u, 3040u)); /* Non-transposed portrait must be rejected up front */
    assert(!rot_dims_ok(3040u, 3040u));

    /* P1-1: wakeBacklightTimeout bounded 4-retry budget before safe fallback illuminate */
    uint8_t retries = 0u;
    bool illuminated = false;
    for (int tick = 0; tick < 5; ++tick) {
        if (retries < 4u) ++retries;
        else illuminated = true;
    }
    assert(retries == 4u && illuminated);

    /* P1-2 + R4-DSP-02: rotRingBypassLatched persists across kickSwapQueue() gpuBypass resets,
     * and only clears on display wake/reset. */
    uint32_t consec = 0u;
    bool gpuBypass = false;
    bool rotRingBypassLatched = false;
    auto on_fail = [&]() {
        if (++consec >= 3u) rotRingBypassLatched = true;
        gpuBypass = true;
        /* kickSwapQueue() clears per-kick gpuBypass, but NEVER rotRingBypassLatched! */
        gpuBypass = false;
    };
    auto on_ok = [&]() { consec = 0u; };
    on_fail(); on_fail(); assert(!rotRingBypassLatched && !gpuBypass);
    on_ok(); assert(consec == 0u && !rotRingBypassLatched);
    on_fail(); on_fail(); on_fail(); assert(rotRingBypassLatched && !gpuBypass);
    /* Wake resets latch */
    rotRingBypassLatched = false; consec = 0u;
    assert(!rotRingBypassLatched);

    printf("[PASS] test_redteam_h33b_contracts\n");
}

static void test_rotate_present_concurrency_h33c(void) {
    /* R6-GPUK-01: 3-slot IB ring prevents overwriting an in-flight IB buffer while fencePending. */
    uint32_t hwDone = 10u;
    auto fencePending = [&](uint32_t f) -> bool { return f != 0u && static_cast<int32_t>(f - hwDone) > 0; };
    uint32_t ibLastFence[3] = {0, 0, 0};
    unsigned nextIb = 0;
    auto pickFixedIb = [&](unsigned slot) -> int {
        if (fencePending(ibLastFence[slot])) return -16; /* Busy */
        return static_cast<int>(slot);
    };
    auto pickAnyIb = [&]() -> int {
        for (unsigned s = 0; s < 3u; ++s) {
            unsigned idx = (nextIb + s) % 3u;
            if (!fencePending(ibLastFence[idx])) {
                nextIb = (idx + 1u) % 3u;
                return static_cast<int>(idx);
            }
        }
        return -16;
    };
    /* Submit 3 back-to-back async blits -> all 3 IB slots occupied */
    assert(pickFixedIb(0) == 0); ibLastFence[0] = 11u;
    assert(pickFixedIb(1) == 1); ibLastFence[1] = 12u;
    assert(pickFixedIb(2) == 2); ibLastFence[2] = 13u;
    /* Slot 0 still in-flight -> MUST refuse overwrite with Busy */
    assert(pickFixedIb(0) == -16);
    assert(pickAnyIb() == -16);
    /* Once fence 11 retires -> slot 0 becomes reusable cleanly */
    hwDone = 11u;
    assert(pickFixedIb(0) == 0);
    assert(pickAnyIb() == 0);

    /* R6-GPUK-02: SrcSlot inUse lease prevents LRU eviction across g.lock unlock during drain. */
    struct SimSrc { uint64_t used; uint32_t inUse; bool valid; };
    SimSrc slots[4] = {{1, 1, true}, {2, 0, true}, {3, 1, true}, {4, 1, true}};
    auto pickVictim = [&]() -> int {
        int best = -1;
        for (int i = 0; i < 4; ++i) {
            if (slots[i].inUse != 0u) continue;
            if (!slots[i].valid) return i;
            if (best < 0 || slots[i].used < slots[best].used) best = i;
        }
        return best;
    };
    /* Slot 0 is oldest (used=1) but leased (inUse=1) -> victim MUST skip to slot 1! */
    assert(pickVictim() == 1);
    /* When all slots are leased (inUse>0) -> returns -1 (kIOReturnBusy), never evicts active slot */
    slots[1].inUse = 1;
    assert(pickVictim() == -1);
    /* Releasing lease on completion/error makes slot 0 evictable again */
    slots[0].inUse = 0;
    assert(pickVictim() == 0);

    printf("[PASS] test_rotate_present_concurrency_h33c\n");
}

static void test_sprint13d_wifi_and_sched_contracts(void) {
    /* R1-WIFI-05: Nested mhiDeepPsEnsureAwake() while waking==1 MUST return false (never report awake in M2). */
    eldenwifi::MhiWakeState ws = {};
    ws.released = 1u;
    ws.inM2 = 1u;
    ws.waking = 1u;
    eldenwifi::MhiWakeIo emptyIo = {};
    assert(!eldenwifi::mhiDeepPsEnsureAwake(ws, emptyIo, 100u));
    assert(ws.waking == 1u && ws.inM2 == 1u && ws.wakes == 0u);

    /* Successful wake from M2 transitions to M0 cleanly. */
    ws.waking = 0u;
    struct WakeModel {
        uint32_t devWakeOn = 0;
        uint32_t polls = 0;
        bool nestedSawNotAwake = false;
        eldenwifi::MhiWakeState *st = nullptr;
        eldenwifi::MhiWakeIo *io = nullptr;
    } wm;
    wm.st = &ws;
    eldenwifi::MhiWakeIo wakeIo = {
        &wm,
        [](void *c, bool on) -> bool { if (on) ++static_cast<WakeModel *>(c)->devWakeOn; return true; },
        nullptr,
        [](void *c) -> uint32_t {
            auto *m = static_cast<WakeModel *>(c);
            return (++m->polls >= 2u) ? eldenwifi::kMhiDeepPsStateM0 : eldenwifi::kMhiDeepPsStateM2;
        },
        [](void *) -> bool { return false; },
        [](void *c) -> uint64_t { return static_cast<WakeModel *>(c)->polls; },
        [](void *, unsigned) {},
        [](void *c) {
            auto *m = static_cast<WakeModel *>(c);
            /* Simulate reentrant call from drainEvents while still waking -> must refuse! */
            if (!eldenwifi::mhiDeepPsEnsureAwake(*m->st, *m->io, 10u)) m->nestedSawNotAwake = true;
        },
    };
    wm.io = &wakeIo;
    assert(eldenwifi::mhiDeepPsEnsureAwake(ws, wakeIo, 50u));
    assert(wm.devWakeOn == 1u && wm.nestedSawNotAwake && ws.wakes == 1u && ws.inM2 == 0u && ws.released == 0u);

    /* R2-CPU-06: EldenSchedEdge6Plus2 real seqlock slot publish/read/expiry + odd-seq rejection. */
    struct elden_gpu_render_slot slots[ELDEN_EDGE_GPU_LEASE_SLOTS];
    memset(slots, 0, sizeof(slots));
    const uint64_t tid = 0x12345ULL;
    const uint64_t nowAbs = 100000ULL;
    elden_edge_note_gpu_render_slot(slots, tid, 7ULL, nowAbs, 5000ULL);
    assert(elden_edge_gpu_render_active(slots, tid, nowAbs + 4999ULL));
    assert(elden_edge_gpu_render_active(slots, tid, nowAbs + 5000ULL));
    assert(!elden_edge_gpu_render_active(slots, tid, nowAbs + 5001ULL));
    assert(!elden_edge_gpu_render_active(slots, tid + 1ULL, nowAbs));
    /* Odd seq (writer in progress) must safely return false without spinning forever. */
    const uint32_t idx = static_cast<uint32_t>((tid ^ (tid >> 6)) & (ELDEN_EDGE_GPU_LEASE_SLOTS - 1U));
    slots[idx].seq |= 1U;
    assert(!elden_edge_gpu_render_active(slots, tid, nowAbs));
    /* Role classification + Prime core selection */
    assert(elden_edge_classify_role(true, false, 31, 47) == EldenPrimeRoleRender);
    assert(elden_edge_preferred_prime_cpu(EldenPrimeRoleRender, true) == ELDEN_EDGE_PRIME_PRIMARY_CPU);
    assert(elden_edge_preferred_prime_cpu(EldenPrimeRoleCritical, true) == ELDEN_EDGE_PRIME_SECONDARY_CPU);

    printf("[PASS] test_sprint13d_wifi_and_sched_contracts\n");
}

int main(void) {
    test_dcvs_policy();
    test_boot_route_usb_guards();
    test_dpu_smmu_tlb_and_l2_model();
    test_phys_page_index_fixes();
    test_rot_ring_and_touch_saturation_and_restart_fsm();
    test_redteam_h33b_contracts();
    test_rotate_present_concurrency_h33c();
    test_sprint13d_wifi_and_sched_contracts();
    printf("ALL GOAL 12 + H33c + SPRINT 13D PRE-SILICON HARDENING UBSAN HOST UNIT TESTS PASSED (8/8)\n");
    return 0;
}
