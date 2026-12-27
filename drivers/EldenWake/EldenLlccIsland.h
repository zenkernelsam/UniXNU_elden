/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1D: Pure-scalar C11 port of SM8750 LLCC ISLAND1 (SCID 12) check & program.
 * Registers from onepluspad-2pro-macos Sm8750LlccIsland.h:
 *   OR  view: 0x26800000, AND view: 0x26c00000, Channel 0: 0x24800000
 *   SCID 12:  ATTR0=0x41300 (0x7fffffff), ATTR1=0x41308 (0), ATTR2=0x41310 (0x7100),
 *             ATTR3=0x41314 (attr3For(banks)=31744 for 4 banks), TRP_STATUS=0xc004.
 */
#ifndef ELDEN_LLCC_ISLAND_H
#define ELDEN_LLCC_ISLAND_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_LLCC_OR_PHYS          UINT64_C(0x26800000)
#define ELDEN_LLCC_AND_PHYS         UINT64_C(0x26c00000)
#define ELDEN_LLCC_CH0_PHYS         UINT64_C(0x24800000)
#define ELDEN_LLCC_SCID_ISLAND1     12U
#define ELDEN_LLCC_ATTR0_OFF        0x41300U
#define ELDEN_LLCC_ATTR1_OFF        0x41308U
#define ELDEN_LLCC_ATTR2_OFF        0x41310U
#define ELDEN_LLCC_ATTR3_OFF        0x41314U
#define ELDEN_LLCC_HW_INFO_OFF      0x64000U
#define ELDEN_LLCC_STATUS0_OFF      0x6400cU
#define ELDEN_LLCC_TRP_STATUS_OFF   0x0c004U
#define ELDEN_LLCC_RESERVED_WAYS    0x7fffffffU
#define ELDEN_LLCC_BONUS_WAYS       0U
#define ELDEN_LLCC_VERSION6         0x06000000U
#define ELDEN_LLCC_TRP_ACTIVE       1U
#define ELDEN_LLCC_MAX_CAP_KIB      7936U
#define ELDEN_LLCC_PRIORITY         7U
#define ELDEN_LLCC_ATTR2_WANT       ((1U << 8) | (ELDEN_LLCC_PRIORITY << 12)) /* 0x7100 */

typedef enum {
    EldenLlccBlockOr  = 0,
    EldenLlccBlockAnd = 1,
    EldenLlccBlockCh0 = 2,
} EldenLlccBlock;

typedef enum {
    EldenLlccStateUnknown       = 0,
    EldenLlccStateNotAccessible = 1,
    EldenLlccStateNotReserved   = 2,
    EldenLlccStateReserved      = 3,
} EldenLlccState;

typedef enum {
    EldenLlccOutcomeAlreadyReserved = 0,
    EldenLlccOutcomeProgrammed      = 1,
    EldenLlccOutcomeRefusedAccess   = 2,
    EldenLlccOutcomeRefusedActive   = 3,
    EldenLlccOutcomeRefusedBanks    = 4,
    EldenLlccOutcomeReadbackFailed  = 5,
} EldenLlccOutcome;

typedef struct {
    void *ctx;
    bool (*read32)(void *ctx, EldenLlccBlock block, uint32_t offset, uint32_t *val);
    bool (*write32)(void *ctx, EldenLlccBlock block, uint32_t offset, uint32_t val);
} EldenLlccIo;

typedef struct {
    bool     ok;
    uint32_t hw_info;
    uint32_t attr[4];
    uint32_t status;
} EldenLlccReading;

typedef struct {
    EldenLlccOutcome outcome;
    EldenLlccReading before;
    EldenLlccReading after;
    uint32_t banks;
    uint32_t and_attr0;
    uint32_t writes;
    bool     wrote_attr2;
    bool     wrote_attr3;
    bool     restored;
    uint32_t bad_offset;
    uint32_t bad_value;
    uint32_t bad_expect;
} EldenLlccProgram;

uint32_t elden_llcc_attr3_for_banks(uint32_t banks);
EldenLlccState elden_llcc_island_judge(const EldenLlccReading *r);
EldenLlccReading elden_llcc_island_read(const EldenLlccIo *io);
bool elden_llcc_island_ready(const EldenLlccIo *io);
EldenLlccProgram elden_llcc_island_program(const EldenLlccIo *io);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_LLCC_ISLAND_H */
