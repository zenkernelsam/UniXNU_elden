/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Read-only SM8750 TSENS v2 temperature sensors (sm8750.dtsi tsens0..tsens3).
 * Zero register writes, zero interrupts taken; pure-scalar ARM64 arithmetic.
 */
#ifndef ELDEN_TSENS_PROBE_H
#define ELDEN_TSENS_PROBE_H
#include <stdint.h>
#ifdef KERNEL
#include <libkern/libkern.h>
#else
#include <stdio.h>
#endif

enum {
    ELDEN_TSENS_CONTROLLERS = 4,
    ELDEN_TSENS_SENSORS = 16,
    ELDEN_TSENS_TM_STATUS = 0xa0,
    ELDEN_TSENS_STATUS_TEMP_MASK = 0xfff,
    ELDEN_TSENS_STATUS_VALID = 1u << 21,
    ELDEN_TSENS_STATUS_FLAGS_SHIFT = 16,
    ELDEN_TSENS_STATUS_FLAGS_MASK = 0x1f,
    ELDEN_TSENS_SROT_VERSION = 0x0,
    ELDEN_TSENS_SROT_CTRL = 0x4,
    ELDEN_TSENS_CTRL_ENABLE = 1u << 0,
    ELDEN_TSENS_CTRL_SENSOR_SHIFT = 3,
    ELDEN_TSENS_WINDOW = 0x1000,
    ELDEN_TSENS_READ_TRIES = 3,
    ELDEN_THERMAL_NONE = INT32_MIN
};

/* sm8750.dtsi tsens0..tsens3 TM & SROT physical bases and sensor counts. */
static const uint64_t elden_tsens_tm_base[ELDEN_TSENS_CONTROLLERS] = {
    0x0c228000ULL, 0x0c229000ULL, 0x0c22a000ULL, 0x0c22b000ULL
};
static const uint64_t elden_tsens_srot_base[ELDEN_TSENS_CONTROLLERS] = {
    0x0c222000ULL, 0x0c223000ULL, 0x0c224000ULL, 0x0c225000ULL
};
static const uint8_t elden_tsens_sensor_count[ELDEN_TSENS_CONTROLLERS] = {
    15, 7, 16, 9
};

enum {
    ELDEN_THERMAL_GROUP_CPU_D0 = 0,
    ELDEN_THERMAL_GROUP_CPU_D1,
    ELDEN_THERMAL_GROUP_CPUSS,
    ELDEN_THERMAL_GROUP_GPU,
    ELDEN_THERMAL_GROUP_MODEM,
    ELDEN_THERMAL_GROUP_OTHER,
    ELDEN_THERMAL_GROUP_UNUSED,
    ELDEN_THERMAL_GROUPS
};

static const char *const elden_thermal_group_name[ELDEN_THERMAL_GROUPS] = {
    "cpu-d0", "cpu-d1", "cpuss", "gpu", "modem", "other", "unused"
};

#define ETG(x) ELDEN_THERMAL_GROUP_##x
static const uint8_t elden_tsens_group_of[ELDEN_TSENS_CONTROLLERS][ELDEN_TSENS_SENSORS] = {
    /* tsens0 (15): aoss0, cpu-0-0..5 (2 each), cpuss-0-0..1 */
    {ETG(OTHER), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0),
     ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPU_D0), ETG(CPUSS), ETG(CPUSS), ETG(UNUSED)},
    /* tsens1 (7): aoss1, cpu-1-0..1 (2 each), cpuss-1-0..1 */
    {ETG(OTHER), ETG(CPU_D1), ETG(CPU_D1), ETG(CPU_D1), ETG(CPU_D1), ETG(CPUSS), ETG(CPUSS), ETG(UNUSED),
     ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED)},
    /* tsens2 (16): aoss2, gpuss0..7, modem0..3, camera0..1, video */
    {ETG(OTHER), ETG(GPU), ETG(GPU), ETG(GPU), ETG(GPU), ETG(GPU), ETG(GPU), ETG(GPU),
     ETG(GPU), ETG(MODEM), ETG(MODEM), ETG(MODEM), ETG(MODEM), ETG(OTHER), ETG(OTHER), ETG(OTHER)},
    /* tsens3 (9): aoss3, nsphvx0..2, nsphmx0..3, ddr */
    {ETG(OTHER), ETG(OTHER), ETG(OTHER), ETG(OTHER), ETG(OTHER), ETG(OTHER), ETG(OTHER), ETG(OTHER),
     ETG(OTHER), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED), ETG(UNUSED)}
};
#undef ETG

static inline int32_t elden_tsens_status_mc(uint32_t status) {
    const uint32_t field = status & ELDEN_TSENS_STATUS_TEMP_MASK;
    const int32_t tenths = (field & 0x800u) ? (int32_t)field - 0x1000 : (int32_t)field;
    return tenths * 100;
}

static inline int elden_tsens_pick(const uint32_t *status, unsigned reads, int32_t *mc) {
    for (unsigned i = 0; i < reads; ++i) {
        /* R2-THM-02: Reject 0xFFFFFFFF bus-error/unclocked read sentinel even though bit 21 is set. */
        if (status[i] == 0xffffffffu) continue;
        if (status[i] & ELDEN_TSENS_STATUS_VALID) {
            *mc = elden_tsens_status_mc(status[i]);
            return 1;
        }
    }
    for (unsigned i = 1; i < reads; ++i) {
        const uint32_t cur = status[i];
        const uint32_t prev = status[i - 1];
        const uint32_t f = cur & ELDEN_TSENS_STATUS_TEMP_MASK;
        /* R2-THM-02: When VALID==0, reject sentinel values (0x000, 0xfff, 0xFFFFFFFF). */
        if (cur == 0xffffffffu || prev == 0xffffffffu || f == 0x000u || f == 0xfffu) continue;
        if (f == (prev & ELDEN_TSENS_STATUS_TEMP_MASK)) {
            *mc = elden_tsens_status_mc(cur);
            return 1;
        }
    }
    return 0;
}

static inline int elden_tsens_sensor_enabled(uint32_t ctrl, unsigned sensor) {
    return (ctrl & ELDEN_TSENS_CTRL_ENABLE) && ((ctrl >> (ELDEN_TSENS_CTRL_SENSOR_SHIFT + sensor)) & 1u);
}

static inline void elden_tsens_groups(const int32_t mc[ELDEN_TSENS_CONTROLLERS][ELDEN_TSENS_SENSORS],
                                      int32_t out[ELDEN_THERMAL_GROUPS]) {
    for (unsigned g = 0; g < ELDEN_THERMAL_GROUPS; ++g) out[g] = ELDEN_THERMAL_NONE;
    for (unsigned c = 0; c < ELDEN_TSENS_CONTROLLERS; ++c) {
        const unsigned n = elden_tsens_sensor_count[c];
        for (unsigned s = 0; s < n; ++s) {
            const unsigned g = elden_tsens_group_of[c][s];
            if (mc[c][s] != ELDEN_THERMAL_NONE && (out[g] == ELDEN_THERMAL_NONE || mc[c][s] > out[g]))
                out[g] = mc[c][s];
        }
    }
}
#endif
