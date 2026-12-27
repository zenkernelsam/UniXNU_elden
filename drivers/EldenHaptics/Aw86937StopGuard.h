/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1C: AW86937 (AW8693x) safe STOP mode, boost voltage cap, and 60/100 ms WDT.
 * AW8693x rule: ALWAYS STOP via reg 0x08[1:0]=3 + verify + reg 0x09 (GO)=1.
 * NEVER write PLAYCFG4 (0x09) = 2 (AW86927-only).
 */
#ifndef ELDEN_AW86937_STOP_GUARD_H
#define ELDEN_AW86937_STOP_GUARD_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_AW86937_REG_PLAYCFG3          0x08U
#define ELDEN_AW86937_PLAYCFG3_MODE_MASK    0x03U
#define ELDEN_AW86937_STOP_MODE             0x03U
#define ELDEN_AW86937_REG_GO                0x09U /* PLAYCFG4 / GO register */
#define ELDEN_AW86937_FORBIDDEN_PLAYCFG4_STOP 0x02U
#define ELDEN_AW86937_REG_GLBRD5            0x3FU
#define ELDEN_AW86937_GLBRD5_STATE_MASK     0x0FU
#define ELDEN_AW86937_MAX_BST_MV            8500U
#define ELDEN_AW86937_WDT_NOMINAL_MS        60U
#define ELDEN_AW86937_WDT_HARD_MS           100U

enum {
    EldenAwGuardOk          = 0,
    EldenAwGuardErrBadArg   = -22,
    EldenAwGuardErrIo       = -5,
    EldenAwGuardErrTimeout  = -110,
    EldenAwGuardSoftStop    = 1,
    EldenAwGuardHardStop    = 2,
};

typedef struct {
    void *ctx;
    int (*read_reg)(void *ctx, uint8_t reg, uint8_t *val);
    int (*write_reg)(void *ctx, uint8_t reg, uint8_t val);
    void (*sleep_ms)(void *ctx, uint32_t ms);
} EldenAw86937GuardIo;

typedef struct {
    uint32_t start_ms;
    bool     active;
    bool     soft_tripped;
    bool     hard_latched;
} EldenAw86937Wdt;

int elden_aw86937_validate_stop_write(uint8_t reg, uint8_t val);
uint32_t elden_aw86937_clamp_bst_mv(uint32_t requested_mv, bool *clamped);
int elden_aw86937_stop_safe(const EldenAw86937GuardIo *io, uint32_t max_polls);
void elden_aw86937_wdt_start(EldenAw86937Wdt *wdt, uint32_t now_ms);
void elden_aw86937_wdt_stop(EldenAw86937Wdt *wdt);
int elden_aw86937_wdt_tick(EldenAw86937Wdt *wdt, uint32_t now_ms);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AW86937_STOP_GUARD_H */
