// SPDX-License-Identifier: BSD-2-Clause-Patent
// Goal 16.2A gap-closure regression tests:
//   - EldenGpuDcvsPolicy.h: elden_gpu_isolated_frame() & elden_gpu_dcvs_select_bw_ex()
//   - EldenTsensLevel.h: elden_pressure_filter_update() (3s/1s/5s + immediate TRAPPING/SLEEPING)
//   - EldenAdcResources.h: PMK8550 VADC 0x14b quiet-therm / 0x144 ap-therm
//   - EldenBaldurEdge.h: elden_baldur_edge_df_refresh() (96 ms expiring TTL)
//   - Net17Source.py contract: trafficLog & elden_wifi_net_pump gated on gStopping & elden_screen_off_state
//   - EldenDpuRefresh165.h contract: sparseActivity() 96-edge initial / 125ms sparse / 250ms active
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <sstream>
#include <string>

#include "drivers/EldenGpu/EldenGpuDcvsPolicy.h"
#include "drivers/EldenThermal/EldenTsensLevel.h"
#include "soc/sm8750/include/EldenAdcResources.h"
#include "patches/xnu/EldenBaldurEdge.h"

static void test_gpu_idle_filter() {
    uint64_t lastDisp = 0ULL;
    // First idle frame (prev==0) is treated as isolated and records timestamp.
    assert(elden_gpu_isolated_frame(&lastDisp, 1000000ULL, 0u, 0u, 0) == 1);
    // Rapid back-to-back frame (16 ms < 50 ms) is NOT isolated.
    assert(elden_gpu_isolated_frame(&lastDisp, 1016000ULL, 0u, 0u, 0) == 0);
    // Idle gap (>= 50 ms) IS isolated.
    assert(elden_gpu_isolated_frame(&lastDisp, 1070000ULL, 0u, 0u, 0) == 1);
    // Active submit burst or outstanding work must never be classified as isolated.
    assert(elden_gpu_isolated_frame(&lastDisp, 2000000ULL, 2u, 0u, 0) == 0);
    assert(elden_gpu_isolated_frame(&lastDisp, 2500000ULL, 0u, 1u, 0) == 0);
    assert(elden_gpu_isolated_frame(&lastDisp, 3000000ULL, 0u, 0u, 1) == 0);
    // BW selection under isolated idle caps DDR below top_bw.
    const unsigned topBw = elden_gpu_dcvs_select_bw_ex(8u, 1u, 8u, 0u, 12u, 1, 0);
    const unsigned idleBw = elden_gpu_dcvs_select_bw_ex(8u, 1u, 8u, 0u, 12u, 1, 1);
    assert(topBw > 0u);
    assert(idleBw <= topBw);
    assert(ELDEN_GPU_QUIET_THERM_AMUX == 0x14bu);
    assert(ELDEN_GPU_IDLE_FILTER_DEFAULT == 1u);
    std::printf("PASS gpu_idle_filter (topBw=%u idleBw=%u)\n", topBw, idleBw);
}

static void test_pressure_filter_and_adc() {
    assert(ELDEN_ADC_QUIET_THERM_SID == 0u);
    assert(ELDEN_ADC_QUIET_THERM_AMUX == 0x14bu);
    assert(ELDEN_ADC_AP_THERM_SID == 1u);
    assert(ELDEN_ADC_AP_THERM_AMUX == 0x144u);

    struct elden_pressure_filter f = {};
    elden_pressure_filter_init(&f);
    unsigned pct = 0u;
    // Nominal holds immediately
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_NOMINAL, 100u, 0, 1000ULL, &pct) == ELDEN_LEVEL_NOMINAL);
    assert(pct == 100u);
    // Mild MODERATE escalation (speed_limit > 85%) requires 3000 ms dwell
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_MODERATE, 90u, 0, 1100ULL, &pct) == ELDEN_LEVEL_NOMINAL);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_MODERATE, 90u, 0, 4099ULL, &pct) == ELDEN_LEVEL_NOMINAL);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_MODERATE, 90u, 0, 4100ULL, &pct) == ELDEN_LEVEL_MODERATE);
    // Recovery requires 5000 ms dwell
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_NOMINAL, 100u, 0, 8000ULL, &pct) == ELDEN_LEVEL_MODERATE);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_NOMINAL, 100u, 0, 12999ULL, &pct) == ELDEN_LEVEL_MODERATE);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_NOMINAL, 100u, 0, 13000ULL, &pct) == ELDEN_LEVEL_NOMINAL);
    // Deep fair (<= 85% or xo_passive) enters in 1000 ms
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_HEAVY, 50u, 0, 14000ULL, &pct) == ELDEN_LEVEL_NOMINAL);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_HEAVY, 50u, 0, 14999ULL, &pct) == ELDEN_LEVEL_NOMINAL);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_HEAVY, 50u, 0, 15000ULL, &pct) == ELDEN_LEVEL_HEAVY);
    // TRAPPING / SLEEPING escalate IMMEDIATELY (0 ms dwell)
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_TRAPPING, 15u, 0, 15001ULL, &pct) == ELDEN_LEVEL_TRAPPING);
    assert(elden_pressure_filter_update(&f, ELDEN_LEVEL_SLEEPING, 5u, 0, 15002ULL, &pct) == ELDEN_LEVEL_SLEEPING);
    std::printf("PASS pressure_filter (3s/1s/5s + 0ms TRAPPING/SLEEPING) + VADC 0x14b/0x144\n");
}

static void test_baldur_edge_df_refresh() {
    uint64_t slot = 0ULL;
    elden_baldur_edge_df_refresh(&slot, 1000ULL, 96000ULL, ELDEN_BALDUR_EDGE_MODE_AC, 1u);
    assert(elden_baldur_edge_df_live(slot, ELDEN_BALDUR_EDGE_MODE_AC, 50000ULL));
    assert(!elden_baldur_edge_df_live(slot, ELDEN_BALDUR_EDGE_MODE_BATT, 50000ULL));
    assert(!elden_baldur_edge_df_live(slot, ELDEN_BALDUR_EDGE_MODE_AC, 97001ULL));
    // Mask 0 clears slot
    elden_baldur_edge_df_refresh(&slot, 1000ULL, 96000ULL, ELDEN_BALDUR_EDGE_MODE_AC, 0u);
    assert(slot == 0ULL);
    assert(!elden_baldur_edge_df_live(slot, ELDEN_BALDUR_EDGE_MODE_AC, 1001ULL));
    std::printf("PASS baldur_edge_df_refresh (96ms TTL + mode mask)\n");
}

static std::string read_text(const char *path) {
    std::ifstream in(path);
    assert(in.good());
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

static void test_source_contracts() {
    const std::string net17 = read_text("drivers/EldenWifi/net/Net17Source.py");
    assert(net17.find("elden_screen_off_state") != std::string::npos);
    assert(net17.find("if(!gIf||__atomic_load_n(&gStopping,__ATOMIC_ACQUIRE))return;") != std::string::npos);
    assert(net17.find("if(screenOff||__atomic_load_n(&gStopping,__ATOMIC_ACQUIRE))return;") != std::string::npos);

    const std::string cpuPatch = read_text("patches/xnu/07-g162a-oryon-wfi-ttbr-clean.patch");
    assert(cpuPatch.find("elden-idle-flush") != std::string::npos);
    assert(cpuPatch.find("CleanPoC_DcacheRegion_Force") != std::string::npos);

    const std::string dpu = read_text("profiles/v104-display-cache/sources/EldenDpuRefresh165.h");
    assert(dpu.find("sparseActivity(") != std::string::npos);
    assert(dpu.find("vsyncActivityIdleFrames(") != std::string::npos);
    assert(dpu.find("return 96u;") != std::string::npos);
    std::printf("PASS source contracts (Net17 screen-off, cpu.c patch, sparseActivity)\n");
}

int main() {
    test_gpu_idle_filter();
    test_pressure_filter_and_adc();
    test_baldur_edge_df_refresh();
    test_source_contracts();
    std::printf("ALL GOAL 16.2A GAP-CLOSURE TESTS PASS\n");
    return 0;
}
