/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Null PCM Transport + Welded -30 dB Mute Gate
 * and Stage 1-2 Pure-Scalar Helpers.
 *
 * Compiled with -mgeneral-regs-only: 0 FP/SIMD, 0 __DATA,__mod_init_func.
 * Every output period passes through elden_audio_gate_process_frame() under
 * elden_audio_default_locked_policy() (audio_out=0, attended_unlock=false,
 * hw_pa_ready=false, 0 AW88461 I2C writes).
 */
#include "AudioPcm.h"

static EldenPcmNullStats gNullStats;
static EldenAudioGate    gNullGate;
static bool              gNullGateReady;

static void ensure_null_gate_init(void) {
    if (!gNullGateReady) {
        EldenAudioGatePolicy pol = elden_audio_default_locked_policy();
        /* Enforce unattended hardware mute red line unconditionally. */
        pol.audio_out_enabled = 0u;
        pol.attended_unlock = false;
        pol.enforce_minus30db = true;
        pol.hw_pa_ready = false;
        (void)elden_audio_gate_init(&gNullGate, &pol);
        gNullStats.volume_percent = 100;
        gNullStats.master_mute = 1;
        gNullStats.input_level_percent = 100;
        gNullStats.input_mute = 1;
        gNullStats.audio_out_enabled = gNullGate.policy.audio_out_enabled;
        gNullStats.hw_pa_ready = gNullGate.policy.hw_pa_ready ? 1u : 0u;
        gNullStats.i2c_writes = 0u;
        gNullGateReady = true;
    }
}

void elden_pcm_null_reset(void) {
    uint8_t *p = (uint8_t *)&gNullStats;
    for (size_t i = 0u; i < sizeof(gNullStats); ++i) {
        p[i] = 0u;
    }
    gNullGateReady = false;
    ensure_null_gate_init();
}

static void null_running(void *context, int output, int input) {
    (void)context;
    ensure_null_gate_init();
    if (output && !gNullStats.output_running) {
        gNullStats.output_starts++;
    }
    if (input && !gNullStats.input_running) {
        gNullStats.input_starts++;
    }
    gNullStats.output_running = output ? 1 : 0;
    gNullStats.input_running = input ? 1 : 0;
}

/*
 * Mandatory hardware-mute hot path:
 * Every stereo output period is routed through elden_audio_gate_process_frame()
 * into a stack-local safe buffer. Because audio_out_enabled == 0 and
 * attended_unlock == false, the gate unconditionally zeroes safe_buf and
 * returns EldenAudioErrLocked (out_n == 0). The null transport then discards
 * safe_buf with 0 MMIO, 0 GPR, and 0 AW88461 I2C writes.
 */
static uint32_t null_play(void *context, const int16_t *stereo, uint32_t frames) {
    (void)context;
    ensure_null_gate_init();
    if (frames == 0u) {
        return 0u;
    }

    int16_t safe_buf[ELDEN_AUDIO_MAX_PERIOD_FRAMES * ELDEN_AUDIO_OUTPUT_CHANNELS];
    int16_t zero_in[ELDEN_AUDIO_MAX_PERIOD_FRAMES * ELDEN_AUDIO_OUTPUT_CHANNELS];
    uint32_t remaining = frames;
    uint32_t offset_frames = 0u;

    if (stereo == NULL) {
        for (size_t i = 0u; i < (size_t)(ELDEN_AUDIO_MAX_PERIOD_FRAMES * ELDEN_AUDIO_OUTPUT_CHANNELS); ++i) {
            zero_in[i] = 0;
        }
    }

    while (remaining > 0u) {
        uint32_t chunk_frames = remaining > ELDEN_AUDIO_MAX_PERIOD_FRAMES
                              ? ELDEN_AUDIO_MAX_PERIOD_FRAMES
                              : remaining;
        size_t chunk_samples = (size_t)chunk_frames * (size_t)ELDEN_AUDIO_OUTPUT_CHANNELS;
        const int16_t *in_ptr = (stereo != NULL)
                              ? (stereo + ((size_t)offset_frames * (size_t)ELDEN_AUDIO_OUTPUT_CHANNELS))
                              : zero_in;
        size_t out_n = 0u;
        int rc = elden_audio_gate_process_frame(&gNullGate, in_ptr, chunk_samples, safe_buf, &out_n);
        if (rc == EldenAudioErrLocked || rc == EldenAudioErrMuted || rc == EldenAudioErrDcFault) {
            gNullStats.gate_locked_calls++;
        } else if (rc != EldenAudioOk) {
            gNullStats.gate_errors++;
        }
        /* Redundant defense-in-depth verification: Stage 2 MUST remain silent. */
        if (out_n == 0u) {
            gNullStats.zeroed_samples += (uint64_t)chunk_samples;
        }
        offset_frames += chunk_frames;
        remaining -= chunk_frames;
    }

    gNullStats.played_frames += (uint64_t)frames;
    gNullStats.audio_out_enabled = gNullGate.policy.audio_out_enabled;
    gNullStats.hw_pa_ready = gNullGate.policy.hw_pa_ready ? 1u : 0u;
    return frames;
}

static uint32_t null_capture(void *context, int16_t *mono, uint32_t frames) {
    (void)context;
    ensure_null_gate_init();
    if (mono != NULL) {
        for (uint32_t i = 0u; i < frames; ++i) {
            mono[i] = 0;
        }
    }
    return 0u;
}

static void null_control(void *context, int volume_percent, int mute) {
    (void)context;
    ensure_null_gate_init();
    if (volume_percent >= 0 && volume_percent <= 100) {
        gNullStats.volume_percent = volume_percent;
    }
    if (mute >= 0) {
        gNullStats.master_mute = mute ? 1 : 0;
    }
    /* Never unlocks audio_out_enabled or writes AW88461 I2C. */
}

static void null_input_control(void *context, int level_percent, int mute) {
    (void)context;
    ensure_null_gate_init();
    if (level_percent >= 0 && level_percent <= 100) {
        gNullStats.input_level_percent = level_percent;
    }
    if (mute >= 0) {
        gNullStats.input_mute = mute ? 1 : 0;
    }
}

static const EldenPcmTransport kEldenNullTransport = {
    "elden-null-muted",
    NULL,
    0u,
    0u,
    null_running,
    null_play,
    null_capture,
    null_control,
    null_input_control
};

const EldenPcmTransport *elden_pcm_null(void) {
    ensure_null_gate_init();
    return &kEldenNullTransport;
}

void elden_pcm_null_stats(EldenPcmNullStats *out) {
    if (out == NULL) {
        return;
    }
    ensure_null_gate_init();
    *out = gNullStats;
}

const EldenAudioGate *elden_pcm_null_gate(void) {
    ensure_null_gate_init();
    return &gNullGate;
}

uint32_t elden_audio_parse_stage(uint32_t raw_boot_arg) {
    if (raw_boot_arg == ELDEN_AUDIO_STAGE_OFF) {
        return ELDEN_AUDIO_STAGE_OFF;
    }
    if (raw_boot_arg > ELDEN_AUDIO_STAGE_MAX_P01) {
        return ELDEN_AUDIO_STAGE_MAX_P01;
    }
    return raw_boot_arg;
}

int elden_audio_stage1_survey(const EldenSmmuAdspBypassStatus *smmu_status,
                              uint32_t requested_stage,
                              EldenAudioStage1Report *out) {
    if (out == NULL) {
        return EldenAudioErrBadArg;
    }
    uint8_t *raw = (uint8_t *)out;
    for (size_t i = 0u; i < sizeof(*out); ++i) {
        raw[i] = 0u;
    }

    ensure_null_gate_init();
    out->stage_requested = requested_stage;
    out->stage_effective = elden_audio_parse_stage(requested_stage);
    out->carveout_valid = elden_dsp_memory_layout_valid();
    out->audio_carveout_pa = ELDEN_DSP_MEMORY_AUDIO;
    out->play_slice_pa = ELDEN_DSP_MEMORY_AUDIO_PLAY;
    out->cap_slice_pa = ELDEN_DSP_MEMORY_AUDIO_CAP;
    out->play_dma_addr = ELDEN_DSP_PA_WITH_SID(ELDEN_DSP_MEMORY_AUDIO_PLAY);
    out->cap_dma_addr = ELDEN_DSP_PA_WITH_SID(ELDEN_DSP_MEMORY_AUDIO_CAP);

    if (smmu_status != NULL) {
        out->smmu_adsp_ready = elden_dsp_smmu_adsp_ready(smmu_status);
        out->smmu_adsp_ok = smmu_status->ok;
        out->smmu_adsp_fail_mask = smmu_status->fail_mask;
        out->smmu_adsp_error = smmu_status->error;
    } else {
        out->smmu_adsp_ready = false;
        out->smmu_adsp_ok = 0u;
        out->smmu_adsp_fail_mask = 0xFu;
        out->smmu_adsp_error = -19;
    }

    out->gate_locked = !elden_audio_gate_is_armed(&gNullGate) &&
                       gNullGate.policy.audio_out_enabled == 0u &&
                       gNullGate.policy.enforce_minus30db &&
                       !gNullGate.policy.hw_pa_ready;
    out->audio_out_enabled = gNullGate.policy.audio_out_enabled;
    out->pa_max_gain_mb = gNullGate.policy.effective_pa_gain_mb;
    out->pa_atten_half_db = gNullGate.policy.effective_pa_atten_half_db;
    out->i2c_writes = 0u;

    if (!out->carveout_valid || !out->gate_locked) {
        return EldenAudioErrLocked;
    }
    return EldenAudioOk;
}

uint64_t elden_audio_frames_to_ns(uint64_t frames) {
    uint64_t seconds = frames / (uint64_t)ELDEN_AUDIO_RATE;
    uint64_t remainder = frames % (uint64_t)ELDEN_AUDIO_RATE;
    return seconds * 1000000000ull + (remainder * 1000000000ull) / (uint64_t)ELDEN_AUDIO_RATE;
}

static uint32_t ring_segment(uint32_t at, uint32_t count, uint32_t ring_frames) {
    uint32_t room = ring_frames - at;
    return count < room ? count : room;
}

void elden_audio_copy_to_ring(int16_t *ring, uint32_t ring_frames, uint64_t frame,
                              const int16_t *src, uint32_t count, uint32_t channels) {
    if (ring == NULL || src == NULL || ring_frames == 0u || channels == 0u) {
        return;
    }
    uint32_t at = (uint32_t)(frame % (uint64_t)ring_frames);
    uint32_t done = 0u;
    while (done < count) {
        uint32_t n = ring_segment(at, count - done, ring_frames);
        for (uint32_t i = 0u; i < n; ++i) {
            for (uint32_t c = 0u; c < channels; ++c) {
                ring[(at + i) * channels + c] = src[(done + i) * channels + c];
            }
        }
        done += n;
        at = 0u;
    }
}

void elden_audio_copy_from_ring(int16_t *dst, const int16_t *ring, uint32_t ring_frames,
                                uint64_t frame, uint32_t count, uint32_t channels) {
    if (dst == NULL || ring == NULL || ring_frames == 0u || channels == 0u) {
        return;
    }
    uint32_t at = (uint32_t)(frame % (uint64_t)ring_frames);
    uint32_t done = 0u;
    while (done < count) {
        uint32_t n = ring_segment(at, count - done, ring_frames);
        for (uint32_t i = 0u; i < n; ++i) {
            for (uint32_t c = 0u; c < channels; ++c) {
                dst[(done + i) * channels + c] = ring[(at + i) * channels + c];
            }
        }
        done += n;
        at = 0u;
    }
}

void elden_audio_zero_ring(int16_t *ring, uint32_t ring_frames, uint64_t frame,
                           uint32_t count, uint32_t channels) {
    if (ring == NULL || ring_frames == 0u || channels == 0u) {
        return;
    }
    uint32_t at = (uint32_t)(frame % (uint64_t)ring_frames);
    uint32_t done = 0u;
    while (done < count) {
        uint32_t n = ring_segment(at, count - done, ring_frames);
        for (uint32_t i = 0u; i < n; ++i) {
            for (uint32_t c = 0u; c < channels; ++c) {
                ring[(at + i) * channels + c] = 0;
            }
        }
        done += n;
        at = 0u;
    }
}

int elden_audio_control_decode_scalar(uint32_t control_id, uint64_t raw) {
    if (control_id == ELDEN_AUDIO_CTRL_ID_VOLUME) {
        return raw <= 100ull ? (int)raw : -1;
    }
    if (control_id == ELDEN_AUDIO_CTRL_ID_MUTE) {
        return raw <= 1ull ? (int)raw : -1;
    }
    return -1;
}
