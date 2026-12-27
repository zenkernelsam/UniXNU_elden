/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1C: Pure-scalar C11 Giantec GT9764 VCM autofocus state machine
 * (ported from UniXNU-xiaomipad8pro-lenzhang Gt9764.h: init {0x02,0x00},{0x02,0x02},
 * {0x06,0x40},{0x07,0x73}, coarse-128 / fine-32 scan, bounded step-16 park to 0,
 * uncertain-position readback before park).
 */
#ifndef ELDEN_GT9764_FOCUS_H
#define ELDEN_GT9764_FOCUS_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_GT9764_PARK_LIMIT_US  750000U
#define ELDEN_GT9764_DAC_MAX        1023U
#define ELDEN_GT9764_DAC_UNKNOWN    0xFFFFFFFFU
#define ELDEN_GT9764_COARSE_STEP    128U
#define ELDEN_GT9764_FINE_STEP      32U
#define ELDEN_GT9764_PARK_STEP      16U

typedef enum {
    EldenGt9764Off          = 0,
    EldenGt9764Unavailable  = 1,
    EldenGt9764Initializing = 2,
    EldenGt9764Ready        = 3,
    EldenGt9764Moving       = 4,
    EldenGt9764Scanning     = 5,
    EldenGt9764Failed       = 6,
} EldenGt9764State;

typedef struct {
    void *ctx;
    int (*write_bytes)(void *ctx, const uint8_t *buf, uint32_t len);
    int (*read_position)(void *ctx, uint32_t *out_pos);
} EldenGt9764Io;

typedef struct {
    EldenGt9764State state;
    uint32_t position;
    uint32_t target;
    uint32_t original;
    uint32_t best;
    uint32_t best_score;
    uint32_t scan_step;
    uint32_t scan_end;
    uint64_t next_us;
    uint32_t init_idx;
    bool     stopping;
    bool     park;
    bool     stopped;
    bool     position_uncertain;
    bool     readback_used;
} EldenGt9764Focus;

void elden_gt9764_init(EldenGt9764Focus *f, bool powered);
bool elden_gt9764_request(EldenGt9764Focus *f, uint32_t target_or_scan);
void elden_gt9764_score(EldenGt9764Focus *f, uint32_t contrast);
void elden_gt9764_stop(EldenGt9764Focus *f, bool park);
int elden_gt9764_step(EldenGt9764Focus *f, const EldenGt9764Io *io, uint64_t now_us);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_GT9764_FOCUS_H */
