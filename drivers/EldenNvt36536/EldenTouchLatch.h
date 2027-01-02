/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2 (NT36536 R166 — SM8750P / TB322FC adapted):
 *   TLMM GPIO 162 falling-edge RAW status latch (0x18).
 *
 * CRITICAL SM8750P DELTA vs Baldur (SM8850P):
 *   - Baldur uses GPIO 158 active-HIGH / rising-edge (0x16).
 *   - TB322FC (SM8750P) uses GPIO 162 active-LOW / falling-edge (0x18).
 *   - MUST restore saved INTR_CFG before EldenWake DT2W (Irq.c:37 -116 guard).
 *   - Screen-off polling MUST stay <= 30 ms (NEVER Baldur's 100 ms).
 */
#ifndef ELDEN_TOUCH_LATCH_H
#define ELDEN_TOUCH_LATCH_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_TOUCH_LATCH_GPIO         162U
#define ELDEN_TOUCH_LATCH_INTR_CFG_OFF 0x08U
#define ELDEN_TOUCH_LATCH_INTR_STS_OFF 0x0CU
/* RAW_STATUS_EN (0x10) | NEG_EDGE (0x08) | POLARITY=0 | INTR_ENABLE=0 */
#define ELDEN_TOUCH_LATCH_CFG_MASK     0x1FU
#define ELDEN_TOUCH_LATCH_CFG_FALLING  0x18U
/* Refuse if summary IRQ enable (bit 0) or PDC wakeup enable (bit 7) is armed. */
#define ELDEN_TOUCH_LATCH_FORBIDDEN_BITS 0x81U
/* Safe cap for screen-off polling & stuck-latch recovery */
#define ELDEN_TOUCH_SCREEN_OFF_MAX_MS  30U
#define ELDEN_TOUCH_STUCK_EMPTY_LIMIT  64U
#define ELDEN_TOUCH_DRAIN_PER_WAKE     4U

typedef struct {
    bool     armed;
    bool     disabled_stuck;
    bool     edge_pending;
    uint32_t saved_intr_cfg;
    uint32_t empty_edges;
    uint32_t latch_wakes;
    uint32_t latch_refused;
} EldenTouchLatchState;
#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L && !defined(__cplusplus)
_Static_assert(sizeof(EldenTouchLatchState) == 20U, "EldenTouchLatchState ABI size must remain 20 B");
#endif

typedef struct {
    void *ctx;
    uint32_t (*read32)(void *ctx, uint32_t off);
    void (*write32)(void *ctx, uint32_t off, uint32_t val);
} EldenTouchLatchIo;

static inline uint32_t elden_touch_latch_cfg_value(uint32_t old_cfg) {
    return (old_cfg & ~ELDEN_TOUCH_LATCH_CFG_MASK) | ELDEN_TOUCH_LATCH_CFG_FALLING;
}

static inline uint32_t elden_touch_cap_screen_off_ms(uint32_t requested_ms) {
    return (requested_ms == 0U || requested_ms > ELDEN_TOUCH_SCREEN_OFF_MAX_MS)
        ? ELDEN_TOUCH_SCREEN_OFF_MAX_MS
        : requested_ms;
}

bool elden_touch_latch_arm(EldenTouchLatchState *st, const EldenTouchLatchIo *io);
void elden_touch_latch_restore(EldenTouchLatchState *st, const EldenTouchLatchIo *io);
/* Returns true if a falling edge was latched; clears INTR_STS BEFORE caller reads SPI. */
bool elden_touch_latch_take_edge(EldenTouchLatchState *st, const EldenTouchLatchIo *io);
/* Track empty SPI reads after a latched edge; disables latch if stuck (>= 64). */
bool elden_touch_latch_note_read(EldenTouchLatchState *st,
                                 const EldenTouchLatchIo *io,
                                 bool had_data);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_TOUCH_LATCH_H */
