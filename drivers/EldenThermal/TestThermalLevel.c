/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenTsensLevel.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static unsigned checks;
#define CHECK(x) do { ++checks; assert(x); } while (0)

int main(void) {
    /* 1. Verify SM8750 TSENS status decoding & pick logic. */
    const uint32_t s_valid[3] = {ELDEN_TSENS_STATUS_VALID | 450u, 0, 0};
    int32_t mc = 0;
    CHECK(elden_tsens_pick(s_valid, 3, &mc) == 1 && mc == 45000);
    const uint32_t s_agree[3] = {300u, 320u, 320u};
    CHECK(elden_tsens_pick(s_agree, 3, &mc) == 1 && mc == 32000);
    /* R2-THM-02: Reject sentinel values (0x000, 0xfff, 0xFFFFFFFF) when VALID==0 (and 0xFFFFFFFF always). */
    const uint32_t s_zero[3] = {0x000u, 0x000u, 0x000u};
    CHECK(elden_tsens_pick(s_zero, 3, &mc) == 0);
    const uint32_t s_fff[3] = {0xfffu, 0xfffu, 0xfffu};
    CHECK(elden_tsens_pick(s_fff, 3, &mc) == 0);
    const uint32_t s_all1[3] = {0xffffffffu, 0xffffffffu, 0xffffffffu};
    CHECK(elden_tsens_pick(s_all1, 3, &mc) == 0);
    const uint32_t s_mixed[3] = {0xffffffffu, ELDEN_TSENS_STATUS_VALID | 415u, 0x000u};
    CHECK(elden_tsens_pick(s_mixed, 3, &mc) == 1 && mc == 41500);

    /* 2. Verify group aggregation across SM8750 4 controllers. */
    int32_t raw[ELDEN_TSENS_CONTROLLERS][ELDEN_TSENS_SENSORS];
    for (unsigned c = 0; c < ELDEN_TSENS_CONTROLLERS; ++c)
        for (unsigned s = 0; s < ELDEN_TSENS_SENSORS; ++s) raw[c][s] = ELDEN_THERMAL_NONE;
    raw[0][1] = 62000;   /* cpu-d0 */
    raw[1][1] = 68000;   /* cpu-d1 */
    raw[2][1] = 71000;   /* gpu */
    raw[3][8] = 55000;   /* ddr -> other */
    int32_t grp[ELDEN_THERMAL_GROUPS];
    elden_tsens_groups(raw, grp);
    CHECK(grp[ELDEN_THERMAL_GROUP_CPU_D0] == 62000);
    CHECK(grp[ELDEN_THERMAL_GROUP_CPU_D1] == 68000);
    CHECK(grp[ELDEN_THERMAL_GROUP_GPU] == 71000);
    CHECK(grp[ELDEN_THERMAL_GROUP_OTHER] == 55000);

    /* 3. Verify multi-source fusion + IOPM warning gating (no spurious popups). */
    struct elden_thermal_level_state st;
    struct elden_thermal_level_ext_state ext;
    elden_level_init(&st);
    elden_level_ext_init(&ext);
    struct elden_thermal_level_ext_input in = {3500, 1, 0, 0, 1000000000ULL};
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 1, &in) == ELDEN_LEVEL_NOMINAL);
    CHECK(elden_level_iopm_warning(st.level) == 0u);

    /* Moderate (GPU >= 85 C) & Heavy (GPU >= 90 C) keep IOPM warning at 0. */
    grp[ELDEN_THERMAL_GROUP_GPU] = 86000;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 2, &in) == ELDEN_LEVEL_MODERATE);
    CHECK(elden_level_iopm_warning(st.level) == 0u);
    grp[ELDEN_THERMAL_GROUP_GPU] = 91000;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 3, &in) == ELDEN_LEVEL_HEAVY);
    CHECK(elden_level_iopm_warning(st.level) == 0u);

    /* Battery >= 49 C raises TRAPPING (IOPM 100). */
    in.batt_centi_c = 4950;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 4, &in) == ELDEN_LEVEL_TRAPPING);
    CHECK(elden_level_iopm_warning(st.level) == 100u);

    /* R8-PWR-04: Monotonic 105 C TRAPPING < 108 C SLEEPING (no trip inversion). */
    in.batt_centi_c = 3500;
    grp[ELDEN_THERMAL_GROUP_GPU] = 70000;
    grp[ELDEN_THERMAL_GROUP_CPU_D1] = 105000;
    in.now_ns = 1500000000ULL;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 5, &in) == ELDEN_LEVEL_TRAPPING);
    CHECK(!ext.crit_active && !ext.sleeping);
    CHECK(elden_level_iopm_warning(st.level) == 100u);

    /* Sustained 3s critical (SoC >= 108 C) -> SLEEPING (IOPM 110). */
    grp[ELDEN_THERMAL_GROUP_CPU_D1] = 109000;
    in.now_ns = 2000000000ULL;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 6, &in) == ELDEN_LEVEL_TRAPPING);
    in.now_ns = 5500000000ULL;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 7, &in) == ELDEN_LEVEL_SLEEPING);
    CHECK(ext.sleeping == 1u);
    CHECK(elden_level_iopm_warning(st.level) == 110u);

    /* R8-PWR-01: TSENS stall (>=3 identical sample counts) MUST fail-closed and hold SLEEPING/IOPM 110. */
    for (unsigned stall = 0; stall < 5; ++stall) {
        in.now_ns += 1000000000ULL;
        CHECK(elden_level_step_ext(&st, &ext, grp, 1, 7, &in) == ELDEN_LEVEL_SLEEPING);
        CHECK(ext.sleeping == 1u);
        CHECK(elden_level_iopm_warning(st.level) == 110u);
    }
    CHECK(st.stale >= 3u);

    /* Fresh cool TSENS (< 100 C) + cool battery (< 48 C) exits SLEEPING cleanly. */
    grp[ELDEN_THERMAL_GROUP_CPU_D1] = 65000;
    in.batt_centi_c = 3600;
    in.now_ns += 1000000000ULL;
    CHECK(elden_level_step_ext(&st, &ext, grp, 1, 8, &in) == ELDEN_LEVEL_NOMINAL);
    CHECK(ext.sleeping == 0u);
    CHECK(elden_level_iopm_warning(st.level) == 0u);

    printf("PASS Elden thermal level: %u checks, SM8750 TSENS + R8-PWR-01 fail-closed + R8-PWR-04 monotonic trips\n", checks);
    return 0;
}
