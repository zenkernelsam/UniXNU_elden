/* SPDX-License-Identifier: MIT */
/*
 * Adapted from UniXNU-sheng/package/BootSpringBoardProfile.h for Y700-Elden (SM8750 / 21H461 / Wave 45s2).
 * Opt-in ARM64 PMUv3 EL0 INST_RETIRED (0x08) + CPU_CYCLES (0x11) reader.
 * Pure scalar ARM64, zero FP/SIMD, safe weak exception fixup hook for osfmk/arm64/sleh.c.
 */
#ifndef ELDEN_SPRINGBOARD_PMU_H
#define ELDEN_SPRINGBOARD_PMU_H
#include <stdint.h>
#include <stdbool.h>
#include <arm/thread.h>

enum {
    EldenPmuReady  = 1,
    EldenPmuAbsent = 2,
    EldenPmuTrap   = 3,
    EldenPmuBusy   = 4,
    EldenPmuEvents = 5,
    EldenPmuLost   = 6
};

extern unsigned elden_pmu_access(unsigned setup, uint32_t values[2]);
extern const char elden_pmu_begin[], elden_pmu_end[], elden_pmu_trapped[];
extern bool elden_pmu_sleh_fixup(arm_saved_state_t *state);

#if defined(ELDEN_PMU_IMPL)
__asm__(
".text\n.p2align 2\n.globl _elden_pmu_access\n_elden_pmu_access:\n"
"  bti c\n"
"_elden_pmu_begin:\n"
"  cbz w0, 1f\n"
"  mrs x2, ID_AA64DFR0_EL1\n  ubfx x2, x2, #8, #4\n"
"  cbz x2, 2f\n  cmp x2, #15\n  b.eq 2f\n"
"  mrs x3, PMCR_EL0\n  ubfx x2, x3, #11, #5\n  cmp x2, #2\n  b.lo 5f\n"
"  mrs x2, PMCEID0_EL0\n  tbz x2, #8, 5f\n  tbz x2, #17, 5f\n"
"  mrs x2, PMCNTENSET_EL0\n  cbnz x2, 4f\n"
"  mrs x2, PMINTENSET_EL1\n  tst x2, #3\n  b.ne 4f\n"
"  mov x4, #0x80000000\n  orr x5, x4, #8\n  msr PMEVTYPER0_EL0, x5\n"
"  add x5, x4, #17\n  msr PMEVTYPER1_EL0, x5\n  isb\n"
"  mov x2, #3\n  msr PMCNTENSET_EL0, x2\n"
"  bic x3, x3, #6\n  orr x3, x3, #1\n  msr PMCR_EL0, x3\n  isb\n"
"1: mrs x2, PMCR_EL0\n  tbz x2, #0, 6f\n"
"  mrs x2, PMCNTENSET_EL0\n  and x2, x2, #3\n  cmp x2, #3\n  b.ne 6f\n"
"  mov x4, #0x80000000\n  add x5, x4, #8\n  mrs x2, PMEVTYPER0_EL0\n  cmp x2, x5\n  b.ne 6f\n"
"  add x5, x4, #17\n  mrs x2, PMEVTYPER1_EL0\n  cmp x2, x5\n  b.ne 6f\n"
"  mrs x2, PMEVCNTR0_EL0\n  mrs x3, PMEVCNTR1_EL0\n"
"_elden_pmu_end:\n  stp w2, w3, [x1]\n  mov w0, #1\n  ret\n"
"2: mov w0, #2\n  ret\n"
"_elden_pmu_trapped:\n  mov w0, #3\n  ret\n"
"4: mov w0, #4\n  ret\n"
"5: mov w0, #5\n  ret\n"
"6: mov w0, #6\n  ret\n");

bool elden_pmu_sleh_fixup(arm_saved_state_t *state)
{
    uintptr_t pc = (uintptr_t)get_saved_state_pc(state);
    if (pc < (uintptr_t)elden_pmu_begin || pc >= (uintptr_t)elden_pmu_end) {
        return false;
    }
    set_saved_state_pc(state, (register_t)(uintptr_t)elden_pmu_trapped);
    return true;
}
#endif

static inline unsigned elden_pmu_read_cpu(unsigned cpu, uint32_t values[2])
{
    static unsigned status[8];
    if (cpu >= 8u) return EldenPmuAbsent;
    unsigned prior = status[cpu];
    if (!prior || prior == EldenPmuReady || prior == EldenPmuLost) {
        status[cpu] = elden_pmu_access(prior != EldenPmuReady, values);
    }
    return status[cpu];
}

#endif /* ELDEN_SPRINGBOARD_PMU_H */
