/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 16 Sprint 16B Host Regression Tests (ASan/UBSan). */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "EldenCpuFreqPolicy.h"
#include "GovernorControl.h"
#include "EldenSchedClutchPolicy.h"
#include "EldenBaldurEdge.h"
#include "EldenC4Retention.h"

static void test_opp_table_real(void) {
    static const uint32_t kRealSilver[] = {
        384000u, 556800u, 748800u, 960000u, 1152000u, 1363200u, 1555200u, 1785600u,
        1996800u, 2227200u, 2400000u, 2745600u, 2918400u, 3072000u, 3321600u, 3532800u
    };
    static const uint32_t kRealPrime[] = {
        1017600u, 1209600u, 1401600u, 1689600u, 1958400u, 2246400u, 2438400u, 2649600u,
        2841600u, 3072000u, 3283200u, 3513600u, 3801600u, 4089600u, 4204800u, 4320000u
    };
    auto in_table = [](uint32_t v, const uint32_t *t, size_t n) {
        if (v == 0u) return true;
        for (size_t i = 0; i < n; ++i) if (t[i] == v) return true;
        return false;
    };
    for (uint32_t pid = 0; pid <= 2u; ++pid) {
        auto p = elden_cpufreq::thermalProfileFor(pid);
        assert(p.battMaxMc == 45000);
        for (size_t s = 0; s < 5; ++s) {
            assert(in_table(p.stageCapKhz[0][s], kRealSilver, sizeof(kRealSilver)/sizeof(kRealSilver[0])));
            assert(in_table(p.stageCapKhz[1][s], kRealPrime, sizeof(kRealPrime)/sizeof(kRealPrime[0])));
        }
    }
}

static void test_c3_c4_c5_policy(void) {
    scmi::Perf perf = {};
    perf.domains = 2;
    static const uint32_t kS[16] = {
        384000u, 556800u, 748800u, 960000u, 1152000u, 1363200u, 1555200u, 1785600u,
        1996800u, 2227200u, 2400000u, 2745600u, 2918400u, 3072000u, 3321600u, 3532800u
    };
    static const uint32_t kP[16] = {
        1017600u, 1209600u, 1401600u, 1689600u, 1958400u, 2246400u, 2438400u, 2649600u,
        2841600u, 3072000u, 3283200u, 3513600u, 3801600u, 4089600u, 4204800u, 4320000u
    };
    for (unsigned i = 0; i < 16; ++i) {
        perf.domain[0].levels[i] = {kS[i], i, 0};
        perf.domain[1].levels[i] = {kP[i], i, 0};
    }
    perf.domain[0].count = 16;
    perf.domain[1].count = 16;
    uint32_t orig[2] = {8, 8};
    const uint64_t hz = 19200000ULL;
    cpufreq::Governor g = {};
    cpufreq::governorInit(&g, perf, 0, orig, hz, 1000000ULL);
    g.domain[0].rateLimit = cpufreq::ticks(hz, 200);
    g.domain[0].level = 10;
    g.domain[0].changed = 1000000ULL;

    cpufreq::CpuWindow cpus[8] = {};
    for (unsigned c = 0; c < 8; ++c) cpus[c] = {c < 6 ? 0u : 1u, 384000ULL, 384000ULL};
    uint32_t target[2] = {};

    /* C3: touch frame MUST NOT lift heat cap */
    cpufreq::governorStep(&g, 1000000ULL + cpufreq::ticks(hz, 20), cpus, 8, 1, 0, cpufreq::kGpuHeatLimiting, target);
    assert(g.capped == true);

    /* C5: upscale bypasses rateLimit immediately */
    cpufreq::governorStep(&g, 1000000ULL + cpufreq::ticks(hz, 40), cpus, 8, 2, 0, 0, target);
    assert(target[0] > g.domain[0].level);

    /* C4: dropping preserves lower bitmap; raising clears it */
    g.domain[0].level = 10;
    g.domain[0].lower = 0x7u;
    cpufreq::governorSet(&g, 0, 8, 2000000ULL);
    assert(g.domain[0].lower == 0x7u);
    cpufreq::governorSet(&g, 0, 9, 3000000ULL);
    assert(g.domain[0].lower == 0u);
}

static void test_sched_bucket_alignment(void) {
    assert((uint32_t)EldenBucketFixpri == ELDEN_BUCKET_FIXPRI);
    assert((uint32_t)EldenBucketFG == ELDEN_BUCKET_SHARE_FG);
    assert((uint32_t)EldenBucketIN == ELDEN_BUCKET_SHARE_IN);
    assert((uint32_t)EldenBucketDF == ELDEN_BUCKET_SHARE_DF);
    assert((uint32_t)EldenBucketUT == ELDEN_BUCKET_SHARE_UT);
    assert((uint32_t)EldenBucketBG == ELDEN_BUCKET_SHARE_BG);
}

static void test_c4_all_8_cores(void) {
    assert(ELDEN_C4_DEFAULT_MASK == 0xFFU);
    assert(ELDEN_PSCI_C4_POWER_STATE == 4ULL);
    struct EldenC4State st;
    assert(elden_c4_prepare(&st, 0x10001, 0, 19200000ULL, ELDEN_C4_DEFAULT_MASK, true, true, true, false));
}

int main(void) {
    test_opp_table_real();
    test_c3_c4_c5_policy();
    test_sched_bucket_alignment();
    test_c4_all_8_cores();
    printf("GOAL 16B REGRESSIONS PASS (4/4)\n");
    return 0;
}
