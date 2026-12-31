/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for Wave 30b AG-12 sched_clutch 8-core DF starvation cap. */
#include "EldenSchedClutchPolicy.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* 8-core SM8750 cap = 16 */
    assert(elden_sched_clutch_capped_load(0u, ELDEN_SM8750_CPU_COUNT) == 0u);
    assert(elden_sched_clutch_capped_load(8u, ELDEN_SM8750_CPU_COUNT) == 8u);
    assert(elden_sched_clutch_capped_load(16u, ELDEN_SM8750_CPU_COUNT) == 16u);
    assert(elden_sched_clutch_capped_load(64u, ELDEN_SM8750_CPU_COUNT) == 16u);
    /* Fallback when cpu_count == 0 -> cap = 2 */
    assert(elden_sched_clutch_capped_load(10u, 0u) == 2u);
    /* Critical interactivity floors (aligned with XNU TH_BUCKET_* / EldenBaldurEdge.h) */
    assert(EldenBucketFixpri == 0 && EldenBucketFG == 1 && EldenBucketIN == 2 &&
           EldenBucketDF == 3 && EldenBucketUT == 4 && EldenBucketBG == 5);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketFG, true, 3u) == 12u);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketIN, true, 3u) == 10u);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketDF, true, 3u) == 8u);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketDF, false, 3u) == 3u);
    assert(elden_idle_resume_use_local_tlb_flush(true));
    assert(!elden_idle_resume_use_local_tlb_flush(false));
    /* Wave 2 G14-GB2: single-pset Prime-first (CPU 6..7 = 0xC0) selector tests */
    assert(elden_sched_clutch_choose_prime_idle(0xFFULL, true, 0) == 6);
    assert(elden_sched_clutch_choose_prime_idle(0xFFULL, true, 7) == 7);
    assert(elden_sched_clutch_choose_prime_idle(0xFFULL, true, 6) == 6);
    assert(elden_sched_clutch_choose_prime_idle(0xBFULL, true, 6) == 7);
    assert(elden_sched_clutch_choose_prime_idle(0x3FULL, true, 0) == -1);
    assert(elden_sched_clutch_choose_prime_idle(0xFFULL, false, 0) == -1);
    assert(elden_sched_clutch_choose_prime_idle(0x00ULL, true, 6) == -1);
    assert(elden_sched_clutch_choose_prime_idle(0x40ULL, true, 99) == 6);
    assert(!elden_sched_clutch_avoid_silver_for_prime(0, 0u, true, 0xC0ULL));
    assert(!elden_sched_clutch_avoid_silver_for_prime(1, 0u, true, 0xC0ULL));
    assert(elden_sched_clutch_avoid_silver_for_prime(2, 0u, true, 0x40ULL));
    assert(elden_sched_clutch_avoid_silver_for_prime(2, 5u, true, 0x80ULL));
    assert(!elden_sched_clutch_avoid_silver_for_prime(2, 6u, true, 0x80ULL));
    assert(!elden_sched_clutch_avoid_silver_for_prime(2, 0u, false, 0xC0ULL));
    assert(!elden_sched_clutch_avoid_silver_for_prime(2, 0u, true, 0x3FULL));
    printf("ALL WAVE 30B SCHED_CLUTCH POLICY HOST UNIT TESTS PASSED\n");
    return 0;
}
