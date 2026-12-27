/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1C: Pure-scalar C11 watchdog & gain-cap contract for dual AW88461
 * speaker PAs (default -20 dB, hard cap -12 dB, 50 ms fault poll, 200 ms stall mute).
 * Never enables audio output on its own; elden-audio=0 stays locked by default.
 */
#ifndef ELDEN_AUDIO_PA_WATCHDOG_H
#define ELDEN_AUDIO_PA_WATCHDOG_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_AW88461_DEFAULT_GAIN_MB   (-2000) /* -20.0 dB */
#define ELDEN_AW88461_HARD_CAP_MB       (-1200) /* -12.0 dB hard cap */
#define ELDEN_AW88461_MIN_GAIN_MB       (-9600) /* -96.0 dB mute floor */
#define ELDEN_AW88461_FAULT_POLL_MS     50U
#define ELDEN_AW88461_STALL_MUTE_MS     200U

enum {
    EldenPaWdtOk           = 0,
    EldenPaWdtErrBadArg    = -22,
    EldenPaWdtErrFaultMute = -5,
    EldenPaWdtErrStallMute = -110,
};

typedef struct {
    int32_t  gain_mb;
    uint32_t last_poll_ms;
    uint32_t last_pcm_progress_ms;
    uint64_t last_pcm_frames;
    uint32_t last_fault_mask;
    uint32_t fault_trips;
    uint32_t stall_trips;
    bool     muted;
    bool     fault_latched;
    bool     stall_latched;
    bool     initialized;
} EldenAudioPaWatchdog;

int32_t elden_aw88461_clamp_gain_mb(int32_t requested_mb, bool *clamped);
int elden_aw88461_wdt_init(EldenAudioPaWatchdog *w, int32_t requested_gain_mb, uint32_t now_ms);
int elden_aw88461_wdt_set_gain(EldenAudioPaWatchdog *w, int32_t requested_mb, bool *clamped);
bool elden_aw88461_wdt_poll_due(const EldenAudioPaWatchdog *w, uint32_t now_ms);
int elden_aw88461_wdt_record_poll(EldenAudioPaWatchdog *w, uint32_t now_ms, uint32_t fault_mask);
int elden_aw88461_wdt_tick_pcm(EldenAudioPaWatchdog *w, uint32_t now_ms, uint64_t pcm_frames, bool streaming);
void elden_aw88461_wdt_reset_muted(EldenAudioPaWatchdog *w, uint32_t now_ms);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AUDIO_PA_WATCHDOG_H */
