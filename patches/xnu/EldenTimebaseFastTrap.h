/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 14.2-Perf-A: EL0 mach_absolute_time / mach_continuous_time fast-trap contract.
 * Adapted from onepluspad-2pro-macos arm64-el0-timebase-fasttrap.patch for TB322FC / SM8750P.
 * Strictly uses ISB + CNTVCT_EL0 (NEVER CNTVCTSS_EL0, which traps under Gunyah EL2). */
#ifndef ELDEN_TIMEBASE_FASTTRAP_H
#define ELDEN_TIMEBASE_FASTTRAP_H

#define ELDEN_FASTTRAP_ESR_SVC64_SWI80    0x56000080ULL
#define ELDEN_FASTTRAP_MACH_ABSTIME_NEG   3
#define ELDEN_FASTTRAP_MACH_CONTTIME_NEG  4
#define ELDEN_FASTTRAP_KDEBUG_TRACE_BIT   0U
#define ELDEN_FASTTRAP_KDEMIT_DISABLE     0U
#define ELDEN_FASTTRAP_KDEMIT_TYPEFILTER  2U
#define ELDEN_FASTTRAP_KDBG_SYNC_ARM_CSC  0x0103U
#define ELDEN_FASTTRAP_KDBG_SYNC_ARM_BYTE (ELDEN_FASTTRAP_KDBG_SYNC_ARM_CSC >> 3)
#define ELDEN_FASTTRAP_KDBG_SYNC_ARM_BIT  (ELDEN_FASTTRAP_KDBG_SYNC_ARM_CSC & 7U)

#ifndef __ASSEMBLER__
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    EldenFastTrapFallback = 0,
    EldenFastTrapScale1to1 = 1,
    EldenFastTrapScale5to4 = 2,
} EldenFastTrapMode;

static inline bool elden_fasttrap_kdebug_traced(uint32_t kdebug_en,
                                                uint32_t kdc_emit,
                                                const uint8_t *typefilter)
{
    if ((kdebug_en & (1U << ELDEN_FASTTRAP_KDEBUG_TRACE_BIT)) == 0U) {
        return false;
    }
    if (kdc_emit == ELDEN_FASTTRAP_KDEMIT_DISABLE) {
        return false;
    }
    if (kdc_emit != ELDEN_FASTTRAP_KDEMIT_TYPEFILTER || typefilter == NULL) {
        return true;
    }
    return (typefilter[ELDEN_FASTTRAP_KDBG_SYNC_ARM_BYTE] &
            (uint8_t)(1U << ELDEN_FASTTRAP_KDBG_SYNC_ARM_BIT)) != 0U;
}

static inline EldenFastTrapMode elden_fasttrap_classify(uint64_t esr_el1,
                                                        int32_t w16,
                                                        bool allow_conttime,
                                                        uint32_t kdebug_en,
                                                        uint32_t kdc_emit,
                                                        const uint8_t *typefilter,
                                                        uint32_t tb_validation,
                                                        uint32_t pending_ast,
                                                        uint32_t scale_num,
                                                        uint32_t scale_den)
{
    const bool hit_abs = (w16 == -ELDEN_FASTTRAP_MACH_ABSTIME_NEG);
    const bool hit_cont = allow_conttime && (w16 == -ELDEN_FASTTRAP_MACH_CONTTIME_NEG);
    if (!hit_abs && !hit_cont) {
        return EldenFastTrapFallback;
    }
    if (esr_el1 != ELDEN_FASTTRAP_ESR_SVC64_SWI80) {
        return EldenFastTrapFallback;
    }
    if (elden_fasttrap_kdebug_traced(kdebug_en, kdc_emit, typefilter) ||
        tb_validation != 0U || pending_ast != 0U) {
        return EldenFastTrapFallback;
    }
    if (scale_num == scale_den && scale_den != 0U) {
        return EldenFastTrapScale1to1;
    }
    if (scale_num == 5U && scale_den == 4U) {
        return EldenFastTrapScale5to4;
    }
    return EldenFastTrapFallback;
}

/* Exact 5/4 shift-add (24 MHz over 19.2 MHz): counter + (counter >> 2) matches
 * (counter / 4) * 5 + ((counter % 4) * 5) / 4 bit-for-bit across uint64_t. */
static inline uint64_t elden_fasttrap_scale(uint64_t counter,
                                            uint32_t num,
                                            uint32_t den,
                                            uint64_t cpu_base_timebase)
{
    uint64_t scaled = counter;
    if (num == 5U && den == 4U) {
        scaled = counter + (counter >> 2);
    } else if (den != 0U && num != den) {
        const uint64_t n = num, d = den;
        scaled = (counter / d) * n + ((counter % d) * n) / d;
    }
    return scaled + cpu_base_timebase;
}

#ifdef __cplusplus
}
#endif
#endif /* !__ASSEMBLER__ */
#endif /* ELDEN_TIMEBASE_FASTTRAP_H */
