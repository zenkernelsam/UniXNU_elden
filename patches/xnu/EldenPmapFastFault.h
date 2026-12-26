// SPDX-License-Identifier: GPL-2.0-only
/*
 * Skip redundant TLB invalidations in arm_clear_fast_fault when the only
 * hardware-visible PTE transition is ARM_PTE_AF 0 -> 1.
 * Ported from ios-on-switch-lmao kernel/switch/include/switch/pmap.h (Goal 14 Phase 5 Wave 5A).
 * Per Arm ARM (DDI 0487), no TLB may cache an entry that generates an Access Flag fault.
 */
#ifndef ELDEN_PMAP_FAST_FAULT_H
#define ELDEN_PMAP_FAST_FAULT_H

#include <stdbool.h>

static inline bool
elden_pte_needs_tlbi(pt_entry_t old_pte, pt_entry_t new_pte)
{
    const pt_entry_t changed = (old_pte ^ new_pte) & ~ARM_PTE_WRITEABLE;

    return changed != 0 && (changed != ARM_PTE_AF || (old_pte & ARM_PTE_AF) != 0);
}

#endif /* ELDEN_PMAP_FAST_FAULT_H */
