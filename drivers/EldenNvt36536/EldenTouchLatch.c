/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: NT36536 GPIO 162 falling-edge RAW latch (SM8750P / TB322FC). */
#include "EldenTouchLatch.h"

bool elden_touch_latch_arm(EldenTouchLatchState *st, const EldenTouchLatchIo *io) {
    if (!st || !io || !io->read32 || !io->write32) return false;
    if (st->disabled_stuck) {
        st->latch_refused++;
        return false;
    }
    const uint32_t old_cfg = io->read32(io->ctx, ELDEN_TOUCH_LATCH_INTR_CFG_OFF);
    /* Refuse if summary IRQ (bit 0) or PDC wakeup (bit 7) is currently armed. */
    if ((old_cfg & ELDEN_TOUCH_LATCH_FORBIDDEN_BITS) != 0U) {
        st->latch_refused++;
        return false;
    }
    const uint32_t want = elden_touch_latch_cfg_value(old_cfg);
    io->write32(io->ctx, ELDEN_TOUCH_LATCH_INTR_CFG_OFF, want);
    const uint32_t rb = io->read32(io->ctx, ELDEN_TOUCH_LATCH_INTR_CFG_OFF);
    if ((rb & ELDEN_TOUCH_LATCH_CFG_MASK) != ELDEN_TOUCH_LATCH_CFG_FALLING) {
        /* Roll back immediately if readback does not match. */
        io->write32(io->ctx, ELDEN_TOUCH_LATCH_INTR_CFG_OFF, old_cfg);
        st->latch_refused++;
        return false;
    }
    /* Clear any stale edge before starting the active streaming loop. */
    io->write32(io->ctx, ELDEN_TOUCH_LATCH_INTR_STS_OFF, 0U);
    st->saved_intr_cfg = old_cfg;
    st->armed = true;
    st->edge_pending = false;
    st->empty_edges = 0U;
    return true;
}

void elden_touch_latch_restore(EldenTouchLatchState *st, const EldenTouchLatchIo *io) {
    if (!st || !st->armed) return;
    if (io && io->write32) {
        io->write32(io->ctx, ELDEN_TOUCH_LATCH_INTR_CFG_OFF, st->saved_intr_cfg);
        io->write32(io->ctx, ELDEN_TOUCH_LATCH_INTR_STS_OFF, 0U);
    }
    st->armed = false;
    st->edge_pending = false;
    st->empty_edges = 0U;
}

bool elden_touch_latch_take_edge(EldenTouchLatchState *st, const EldenTouchLatchIo *io) {
    if (!st || !st->armed || !io || !io->read32 || !io->write32) return false;
    const uint32_t sts = io->read32(io->ctx, ELDEN_TOUCH_LATCH_INTR_STS_OFF);
    if ((sts & 1U) == 0U) return false;
    /* Clear BEFORE SPI read so an edge arriving mid-SPI stays latched. */
    io->write32(io->ctx, ELDEN_TOUCH_LATCH_INTR_STS_OFF, 0U);
    st->latch_wakes++;
    st->edge_pending = true;
    return true;
}

bool elden_touch_latch_note_read(EldenTouchLatchState *st,
                                 const EldenTouchLatchIo *io,
                                 bool had_data) {
    if (!st || !st->armed) return false;
    if (had_data) {
        st->empty_edges = 0U;
        st->edge_pending = false;
        return true;
    }
    if (!st->edge_pending) {
        /* Idle poll without a latched falling edge must not trip stuck-latch fallback. */
        return true;
    }
    st->edge_pending = false;
    st->empty_edges++;
    if (st->empty_edges >= ELDEN_TOUCH_STUCK_EMPTY_LIMIT) {
        elden_touch_latch_restore(st, io);
        st->disabled_stuck = true;
        return false;
    }
    return true;
}
