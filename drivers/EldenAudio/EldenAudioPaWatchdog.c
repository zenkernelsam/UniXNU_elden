/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenAudioPaWatchdog.h"

int32_t elden_aw88461_clamp_gain_mb(int32_t requested_mb, bool *clamped) {
    bool did_clamp = false;
    int32_t eff = requested_mb;
    if (eff > ELDEN_AW88461_HARD_CAP_MB) {
        eff = ELDEN_AW88461_HARD_CAP_MB;
        did_clamp = true;
    } else if (eff < ELDEN_AW88461_MIN_GAIN_MB) {
        eff = ELDEN_AW88461_MIN_GAIN_MB;
        did_clamp = true;
    }
    if (clamped) *clamped = did_clamp;
    return eff;
}

int elden_aw88461_wdt_init(EldenAudioPaWatchdog *w, int32_t requested_gain_mb, uint32_t now_ms) {
    if (!w) return EldenPaWdtErrBadArg;
    int32_t g = requested_gain_mb == 0 ? ELDEN_AW88461_DEFAULT_GAIN_MB : requested_gain_mb;
    w->gain_mb = elden_aw88461_clamp_gain_mb(g, (bool *)0);
    w->last_poll_ms = now_ms;
    w->last_pcm_progress_ms = now_ms;
    w->last_pcm_frames = 0;
    w->last_fault_mask = 0;
    w->fault_trips = 0;
    w->stall_trips = 0;
    w->muted = true; /* Default muted until explicit guarded unmute */
    w->fault_latched = false;
    w->stall_latched = false;
    w->initialized = true;
    return EldenPaWdtOk;
}

int elden_aw88461_wdt_set_gain(EldenAudioPaWatchdog *w, int32_t requested_mb, bool *clamped) {
    if (!w || !w->initialized) return EldenPaWdtErrBadArg;
    w->gain_mb = elden_aw88461_clamp_gain_mb(requested_mb, clamped);
    return EldenPaWdtOk;
}

bool elden_aw88461_wdt_poll_due(const EldenAudioPaWatchdog *w, uint32_t now_ms) {
    if (!w || !w->initialized) return false;
    return (uint32_t)(now_ms - w->last_poll_ms) >= ELDEN_AW88461_FAULT_POLL_MS;
}

int elden_aw88461_wdt_record_poll(EldenAudioPaWatchdog *w, uint32_t now_ms, uint32_t fault_mask) {
    if (!w || !w->initialized) return EldenPaWdtErrBadArg;
    w->last_poll_ms = now_ms;
    w->last_fault_mask = fault_mask;
    if (fault_mask != 0U) {
        w->muted = true;
        w->fault_latched = true;
        w->fault_trips++;
        return EldenPaWdtErrFaultMute;
    }
    return w->fault_latched ? EldenPaWdtErrFaultMute : EldenPaWdtOk;
}

int elden_aw88461_wdt_tick_pcm(EldenAudioPaWatchdog *w, uint32_t now_ms, uint64_t pcm_frames, bool streaming) {
    if (!w || !w->initialized) return EldenPaWdtErrBadArg;
    if (w->fault_latched) {
        w->muted = true;
        return EldenPaWdtErrFaultMute;
    }
    if (!streaming) {
        w->last_pcm_progress_ms = now_ms;
        w->last_pcm_frames = pcm_frames;
        return EldenPaWdtOk;
    }
    if (pcm_frames > w->last_pcm_frames) {
        w->last_pcm_frames = pcm_frames;
        w->last_pcm_progress_ms = now_ms;
        return w->stall_latched ? EldenPaWdtErrStallMute : EldenPaWdtOk;
    }
    if ((uint32_t)(now_ms - w->last_pcm_progress_ms) >= ELDEN_AW88461_STALL_MUTE_MS) {
        if (!w->stall_latched) w->stall_trips++;
        w->stall_latched = true;
        w->muted = true;
        return EldenPaWdtErrStallMute;
    }
    return w->stall_latched ? EldenPaWdtErrStallMute : EldenPaWdtOk;
}

void elden_aw88461_wdt_reset_muted(EldenAudioPaWatchdog *w, uint32_t now_ms) {
    if (!w || !w->initialized) return;
    w->muted = true;
    w->fault_latched = false;
    w->stall_latched = false;
    w->last_fault_mask = 0;
    w->last_poll_ms = now_ms;
    w->last_pcm_progress_ms = now_ms;
}
