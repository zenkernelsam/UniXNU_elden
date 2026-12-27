/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Gt9764Focus.h"

static uint32_t udist(uint32_t a, uint32_t b) { return a > b ? (a - b) : (b - a); }

static int gt9764_write_dac(const EldenGt9764Io *io, uint32_t pos) {
    if (pos > ELDEN_GT9764_DAC_MAX) pos = ELDEN_GT9764_DAC_MAX;
    uint8_t msg[3] = {0x03U, (uint8_t)((pos >> 8) & 0x03U), (uint8_t)(pos & 0xFFU)};
    return io->write_bytes(io->ctx, msg, 3U);
}

void elden_gt9764_init(EldenGt9764Focus *f, bool powered) {
    if (!f) return;
    f->state = powered ? EldenGt9764Initializing : EldenGt9764Unavailable;
    f->position = ELDEN_GT9764_DAC_UNKNOWN;
    f->target = 0U;
    f->original = 0U;
    f->best = 0U;
    f->best_score = 0U;
    f->scan_step = ELDEN_GT9764_COARSE_STEP;
    f->scan_end = ELDEN_GT9764_DAC_MAX;
    f->next_us = 0U;
    f->init_idx = 0U;
    f->stopping = false;
    f->park = false;
    f->stopped = false;
    f->position_uncertain = false;
    f->readback_used = false;
}

bool elden_gt9764_request(EldenGt9764Focus *f, uint32_t target_or_scan) {
    if (!f) return false;
    if (f->state != EldenGt9764Ready && f->state != EldenGt9764Moving && f->state != EldenGt9764Scanning) {
        return false;
    }
    if (target_or_scan == UINT32_MAX) { /* scan sentinel */
        f->state = EldenGt9764Scanning;
        f->original = (f->position <= ELDEN_GT9764_DAC_MAX) ? f->position : 0U;
        f->best = f->original;
        f->best_score = 0U;
        f->scan_step = ELDEN_GT9764_COARSE_STEP;
        f->scan_end = ELDEN_GT9764_DAC_MAX;
        f->target = 0U;
        return true;
    }
    if (target_or_scan > ELDEN_GT9764_DAC_MAX) return false;
    f->state = EldenGt9764Moving;
    f->target = target_or_scan;
    return true;
}

void elden_gt9764_score(EldenGt9764Focus *f, uint32_t contrast) {
    if (!f || f->state != EldenGt9764Scanning) return;
    if (contrast > f->best_score ||
        (contrast == f->best_score && udist(f->position, f->original) < udist(f->best, f->original))) {
        f->best = f->position;
        f->best_score = contrast;
    }
    if (f->position < f->scan_end) {
        uint32_t next = f->position + f->scan_step;
        f->target = next < f->scan_end ? next : f->scan_end;
    } else if (f->scan_step == ELDEN_GT9764_COARSE_STEP) {
        f->scan_step = ELDEN_GT9764_FINE_STEP;
        f->target = f->best > ELDEN_GT9764_COARSE_STEP ? (f->best - ELDEN_GT9764_COARSE_STEP) : 0U;
        uint32_t end = f->best + ELDEN_GT9764_COARSE_STEP;
        f->scan_end = end < ELDEN_GT9764_DAC_MAX ? end : ELDEN_GT9764_DAC_MAX;
    } else {
        f->state = EldenGt9764Moving;
        f->target = f->best;
    }
}

void elden_gt9764_stop(EldenGt9764Focus *f, bool park) {
    if (!f) return;
    f->stopping = true;
    f->park = park;
}

int elden_gt9764_step(EldenGt9764Focus *f, const EldenGt9764Io *io, uint64_t now_us) {
    static const uint8_t kInit[4][2] = {{0x02U, 0x00U}, {0x02U, 0x02U}, {0x06U, 0x40U}, {0x07U, 0x73U}};
    if (!f || !io || !io->write_bytes) return -22;
    if (f->stopped) return 0;

    if (f->stopping) {
        if (f->park && f->position_uncertain && !f->readback_used && io->read_position) {
            f->readback_used = true;
            f->position_uncertain = false;
            uint32_t pos = ELDEN_GT9764_DAC_UNKNOWN;
            if (io->read_position(io->ctx, &pos) == 0 && pos <= ELDEN_GT9764_DAC_MAX) {
                f->position = pos;
                f->next_us = now_us + 7000U;
                return 0;
            }
        }
        if (!f->park || f->position == ELDEN_GT9764_DAC_UNKNOWN) {
            f->stopped = true;
            return 0;
        }
        if (now_us < f->next_us) return 0;
        if (f->position == 0U) {
            f->stopped = true;
            return 0;
        }
        uint32_t next = f->position > ELDEN_GT9764_PARK_STEP ? (f->position - ELDEN_GT9764_PARK_STEP) : 0U;
        int rc = gt9764_write_dac(io, next);
        if (rc != 0) {
            f->position_uncertain = true;
            f->state = EldenGt9764Failed;
            return rc;
        }
        f->position = next;
        f->next_us = now_us + 7000U;
        if (next == 0U) f->stopped = true;
        return 0;
    }

    if (now_us < f->next_us) return 0;

    if (f->state == EldenGt9764Initializing) {
        if (f->init_idx < 4U) {
            int rc = io->write_bytes(io->ctx, kInit[f->init_idx], 2U);
            if (rc != 0) { f->state = EldenGt9764Failed; return rc; }
            f->init_idx++;
            f->next_us = now_us + (f->init_idx > 1U ? 100U : 0U);
        } else if (f->init_idx == 4U) {
            int rc = gt9764_write_dac(io, 0U);
            if (rc != 0) { f->state = EldenGt9764Failed; f->position_uncertain = true; return rc; }
            f->position = 0U;
            f->init_idx++;
            f->next_us = now_us + 7000U;
        } else {
            f->state = EldenGt9764Ready;
        }
        return 0;
    }

    if (f->state == EldenGt9764Moving || f->state == EldenGt9764Scanning) {
        if (f->target != f->position) {
            int rc = gt9764_write_dac(io, f->target);
            if (rc != 0) {
                f->state = EldenGt9764Failed;
                f->position_uncertain = true;
                return rc;
            }
            f->position = f->target;
            f->next_us = now_us + 20000U;
        } else if (f->state == EldenGt9764Moving) {
            f->state = EldenGt9764Ready;
        }
    }
    return 0;
}
