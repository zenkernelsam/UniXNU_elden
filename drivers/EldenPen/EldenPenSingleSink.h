/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef ELDEN_PEN_SINGLE_SINK_H
#define ELDEN_PEN_SINGLE_SINK_H
#include <stddef.h>
#include <stdint.h>
#include "PenReport.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Single built-in digitizer Report 3 stylus sink contract (Wave 38 / Wave 29b):
 * - Reuses the single built-in 0x0D/0x04 Touch Screen IOHIDDevice (no second
 *   EldenPenHid IOHIDDevice, no 0x01/0x06 keyboard collection).
 * - Packed 64-bit stylus payload passed across elden_pen_set_sink():
 *     bits  0..14 : x (0..32767)
 *     bits 15..29 : y (0..32767)
 *     bits 30..42 : pressure (0..8191)
 *     bits 43..49 : tilt_x (-60..60, 7-bit two's complement)
 *     bits 50..56 : tilt_y (-60..60, 7-bit two's complement)
 *     bit  57     : tip (0/1)
 *     bit  58     : barrel (buttons & 1)
 *     bit  59     : in_range (0/1)
 *     bit  60     : invert (0; reserved)
 *     bit  61     : eraser (0; reserved)
 *     bit  62     : secondary barrel ((buttons >> 1) & 1)
 */
enum {
    EldenPenSingleContactId = 11, /* Strictly > 10 (1-based fingers) and < 31 (backboardd limit) */
    EldenPenSingleTouchReportBytes = 62,
    EldenPenSingleStylusBytes = 10,
    EldenPenSinglePoseBytes = 8,
    EldenPenSingleReportBytes = 80,
    EldenPenSinglePressureScale = 1000,
};

typedef int (*EldenPenSingleSinkFn)(void *context, uint64_t packed);

void elden_pen_set_sink(EldenPenSingleSinkFn fn, void *context);

static inline int elden_pen_pack_single_digitizer(const EldenPenFrame *f, uint16_t max_pressure, uint64_t *out) {
    if (!f || !out || (max_pressure != 4095 && max_pressure != 8191)) return EldenPenArgument;
    if (f->kind != EldenPenCoordinate && f->kind != EldenPenLeave) return EldenPenUnsupported;
    if (f->x > 32767 || f->y > 32767 || f->pressure > max_pressure ||
        f->tilt_x < -60 || f->tilt_x > 60 || f->tilt_y < -60 || f->tilt_y > 60 ||
        f->tip > 1 || f->in_range > 1 || f->buttons > 3 || f->tip != (f->pressure != 0) ||
        (f->tip && !f->in_range) ||
        (f->kind == EldenPenLeave && (f->tip || f->in_range || f->buttons))) {
        return EldenPenRange;
    }
    if (f->kind == EldenPenLeave) {
        *out = 0ULL;
        return 0;
    }
    uint64_t v = 0ULL;
    v |= (uint64_t)(f->x & 0x7fffU);
    v |= (uint64_t)(f->y & 0x7fffU) << 15;
    v |= (uint64_t)(f->pressure & 0x1fffU) << 30;
    v |= (uint64_t)((uint8_t)f->tilt_x & 0x7fU) << 43;
    v |= (uint64_t)((uint8_t)f->tilt_y & 0x7fU) << 50;
    v |= (uint64_t)(f->tip & 1U) << 57;
    v |= (uint64_t)(f->buttons & 1U) << 58;
    v |= (uint64_t)(f->in_range & 1U) << 59;
    v |= (uint64_t)((f->buttons >> 1) & 1U) << 62;
    *out = v;
    return 0;
}

static inline uint8_t elden_pen_unpack_flags(uint64_t v) {
    const unsigned tip = (unsigned)((v >> 57) & 1U);
    const unsigned barrel = (unsigned)((v >> 58) & 1U);
    const unsigned range = (unsigned)((v >> 59) & 1U);
    const unsigned invert = (unsigned)((v >> 60) & 1U);
    const unsigned eraser = (unsigned)((v >> 61) & 1U);
    return (uint8_t)((tip && !eraser ? 1U : 0U) | (barrel ? 2U : 0U) |
                     (invert && range ? 4U : 0U) | (tip && eraser ? 8U : 0U) |
                     (range ? 16U : 0U));
}

static inline void elden_pen_put_stylus_report3(uint8_t dst[EldenPenSingleStylusBytes], uint64_t v) {
    if (v == 0ULL) {
        for (unsigned i = 0; i < EldenPenSingleStylusBytes; ++i) dst[i] = 0;
        return;
    }
    const unsigned x = (unsigned)(v & 0x7fffU);
    const unsigned y = (unsigned)((v >> 15) & 0x7fffU);
    const unsigned p = (unsigned)((v >> 30) & 0x1fffU);
    const int tx = ((int)((v >> 43) & 0x7fU) << 25) >> 25;
    const int ty = ((int)((v >> 50) & 0x7fU) << 25) >> 25;
    dst[0] = elden_pen_unpack_flags(v);
    dst[1] = (uint8_t)EldenPenSingleContactId;
    dst[2] = (uint8_t)x;
    dst[3] = (uint8_t)(x >> 8);
    dst[4] = (uint8_t)y;
    dst[5] = (uint8_t)(y >> 8);
    dst[6] = (uint8_t)p;
    dst[7] = (uint8_t)(p >> 8);
    dst[8] = (uint8_t)(int8_t)tx;
    dst[9] = (uint8_t)(int8_t)ty;
}

static inline void elden_pen_put_pose_report3(uint8_t dst[EldenPenSinglePoseBytes], uint64_t v) {
    if (v == 0ULL || !((v >> 59) & 1U)) {
        for (unsigned i = 0; i < EldenPenSinglePoseBytes; ++i) dst[i] = 0;
        return;
    }
    const unsigned x = (unsigned)(v & 0x7fffU);
    const unsigned y = (unsigned)((v >> 15) & 0x7fffU);
    const int tx = ((int)((v >> 43) & 0x7fU) << 25) >> 25;
    const int ty = ((int)((v >> 50) & 0x7fU) << 25) >> 25;
    dst[0] = 0xe7U;
    dst[1] = 0x01U;
    dst[2] = (uint8_t)(int8_t)tx;
    dst[3] = (uint8_t)(int8_t)ty;
    dst[4] = (uint8_t)x;
    dst[5] = (uint8_t)(x >> 8);
    dst[6] = (uint8_t)y;
    dst[7] = (uint8_t)(y >> 8);
}
#ifdef __cplusplus
}
#endif
#endif
