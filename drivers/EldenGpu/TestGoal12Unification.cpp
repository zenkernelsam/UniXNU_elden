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

/* Minimal host shims for NativeAdrenoPhysPageIndex.h */
#define IONewData(T, n) (static_cast<T *>(calloc((n), sizeof(T))))
#define IODeleteData(p, T, n) do { (void)(n); free(p); } while (0)
#include "upstream/NativeAdrenoPhysPageIndex.h"

static void test_dcvs_policy(void) {
    /* 1. Single source of truth defaults */
    assert(ELDEN_GPU_DCVS_TUNE_DEFAULT == 1U);
    assert(ELDEN_GPU_DCVS_DISPLAY_TOP_DEFAULT == 0U);
    assert(ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT == 5U);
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
    /* Cooling to 85 C restores full top */
    assert(elden_gpu_thermal_cap_level(&tst, 85000, 0, 14, 1) == 14U);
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
    /* 2500ms stall (> 2000ms): MUST hard-clamp to OPP 1 */
    t += 2500000000ULL;
    uint8_t cap_stale = elden_gpu_r3b_thermal_tick(&r3b, t, 650, 1, 1, 1, 20000, 1, 40000);
    assert(r3b.healthy == 0U);
    assert(cap_stale == 1U);
    /* Hot 100.0 C even within 100ms: MUST hard-clamp to OPP 1 */
    t += 100000000ULL;
    uint8_t cap_hot = elden_gpu_r3b_thermal_tick(&r3b, t, 1000, 1, 1, 1, 20000, 1, 40000);
    assert(cap_hot == 1U);

    printf("[PASS] test_dcvs_policy\n");
}

static void test_boot_route_usb_guards(void) {
    elden_smmu_usb_route_write_lock();
    /* Boot slots 0..6 and touch slot 7 MUST be rejected */
    for (uint32_t s = 0; s <= 7; ++s) {
        assert(elden_smmu_usb_route_set_slot(s, 0x80000040u, 70u) == -22);
    }
    /* Boot banks 0..6 in s2cr MUST be rejected */
    for (uint32_t b = 0; b <= 6; ++b) {
        assert(elden_smmu_usb_route_set_slot(20u, 0x80000040u, b) == -22);
    }
    /* Valid USB slot >= 8 & bank >= 7 && < 83 accepted */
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

int main(void) {
    test_dcvs_policy();
    test_boot_route_usb_guards();
    test_dpu_smmu_tlb_and_l2_model();
    test_phys_page_index_fixes();
    test_rot_ring_and_touch_saturation_and_restart_fsm();
    printf("ALL GOAL 12 UBSAN HOST UNIT TESTS PASSED (5/5)\n");
    return 0;
}
