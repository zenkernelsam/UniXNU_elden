/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 16.2A Batch 3 ASan/UBSan test for RtpStream.c pull() got > want rejection. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "drivers/EldenHaptics/RtpStream.h"

static uint64_t g_now_us = 0;
static int g_pull_ret = 0;

int elden_aw_rtp_prepare(EldenAwRtp *r, EldenAwChip *c, uint32_t rate_hz, uint8_t gain, uint32_t duration_us) {
    (void)rate_hz; (void)gain; (void)duration_us;
    r->chip = c;
    return 0;
}
int elden_aw_rtp_go(EldenAwRtp *r) {
    (void)r;
    return 0;
}
int elden_aw_rtp_status(EldenAwRtp *r, EldenAwRtpStatus *out) {
    (void)r;
    memset(out, 0, sizeof(*out));
    out->state = 8;
    out->almost_full = 0;
    out->done = 0;
    return 0;
}
int elden_aw_rtp_feed(EldenAwRtp *r, const int8_t *data, size_t bytes) {
    (void)r; (void)data; (void)bytes;
    return 0;
}
int elden_aw_rtp_stop(EldenAwRtp *r) {
    (void)r;
    return 0;
}
static int fake_admit(void *ctx, uint64_t id, int cleanup) {
    (void)ctx; (void)id; (void)cleanup;
    return 0;
}
static int fake_reserve(void *ctx, uint64_t id, uint32_t duration_us,
                        const uint64_t peak_squares[2], const uint32_t peak_on_frames[2]) {
    (void)ctx; (void)id; (void)duration_us; (void)peak_squares; (void)peak_on_frames;
    return 0;
}
static uint64_t fake_now(void *ctx) {
    (void)ctx;
    g_now_us += 100;
    return g_now_us;
}
static int fake_pull(void *ctx, unsigned motor, uint32_t offset, int8_t *out, size_t want) {
    (void)ctx; (void)motor; (void)offset; (void)out;
    return g_pull_ret ? g_pull_ret : (int)(want + 1);
}
static int fake_consumed(void *ctx, unsigned motor, uint32_t offset, size_t bytes) {
    (void)ctx; (void)motor; (void)offset; (void)bytes;
    return 0;
}

int main(void) {
    EldenRtpStream s;
    memset(&s, 0, sizeof(s));
    EldenRtpLimits lim;
    memset(&lim, 0, sizeof(lim));
    lim.mask = 1;
    lim.max_duration_us = 1000000;
    lim.max_service_gap_us = 10000;
    lim.measured_min_payload_bps = 100000;
    lim.window_frames = 2400;
    lim.max_sum_gain = 128;
    lim.max_gain[0] = 64;
    lim.max_sample[0] = 127;
    lim.max_window_squares[0] = 1000000;
    lim.max_window_on_frames[0] = 2400;

    EldenRtpIo io = {0};
    io.admit = fake_admit;
    io.reserve = fake_reserve;
    io.now_us = fake_now;
    EldenAwChip chip0 = {0};
    chip0.ready = 1;
    chip0.max_gain = 64;
    EldenAwChip *chips[2] = {&chip0, NULL};

    EldenRtpClip clip;
    memset(&clip, 0, sizeof(clip));
    clip.id = 1;
    clip.mask = 1;
    clip.rate_hz = 24000;
    clip.frames = 32; /* want=32 < 64 */
    clip.gain[0] = 10;
    clip.peak_squares[0] = 100;
    clip.source = (void *)1;
    clip.pull = fake_pull;
    clip.consumed = fake_consumed;

    assert(elden_rtp_stream_start(&s, chips, &io, &lim, &clip) == 0);
    g_pull_ret = 33; /* > want (32) */
    int rc = elden_rtp_stream_step(&s);
    assert(rc == -75);
    printf("PASS: RtpStream rejects got > want with rc=%d\n", rc);
    return 0;
}
