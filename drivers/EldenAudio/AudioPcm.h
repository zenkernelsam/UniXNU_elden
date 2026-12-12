/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Audio PCM Transport & Stage 1-2 Gating ABI.
 *
 * Design:
 *   - Default elden-audio=0: zero overhead (no allocation, no MMIO, no I2C, no GPR).
 *   - elden-audio=1: Stage 1 read-only survey (Wave 36 SMMU 4/4 + CDSP 0x9da00000
 *     WC slice contract + EldenAudioSafetyGate default locked policy).
 *   - elden-audio=2: Stage 2 Null-transport IOAudio2Device ("Speaker" stereo 48 kHz
 *     S16 + "Mic" mono 48 kHz S16) with elden_audio_gate_process_frame() welded
 *     unconditionally inside null_play() (forced mute: audio_out=0, -30 dB hard
 *     lock, 0 AW88461 I2C writes).
 *
 * Strictly pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_AUDIO_PCM_H
#define ELDEN_AUDIO_PCM_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "EldenAudioSafetyGate.h"
#include "EldenDspMemory.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Boot-arg elden-audio=N stage levels for Wave 40 Patch #01. */
enum {
    ELDEN_AUDIO_STAGE_OFF      = 0u, /* Default: 0 overhead, probe declines */
    ELDEN_AUDIO_STAGE_SURVEY   = 1u, /* Read-only SMMU 4/4 + carveout + gate survey */
    ELDEN_AUDIO_STAGE_NULL_DEV = 2u, /* Mute-gated IOAudio2Device on null transport */
    ELDEN_AUDIO_STAGE_MAX_P01  = 2u, /* Max stage implemented in Patch #01 */
};

/* IOAudio2 fixed geometry (48 kHz S16, 160 ms ring, 5 ms period). */
#define ELDEN_AUDIO_RATE                 48000u
#define ELDEN_AUDIO_PERIOD_FRAMES        240u   /* 5 ms @ 48 kHz */
#define ELDEN_AUDIO_MAX_PERIOD_FRAMES    480u   /* 10 ms max batch */
#define ELDEN_AUDIO_RING_FRAMES          (32u * ELDEN_AUDIO_PERIOD_FRAMES) /* 7680 frames (160 ms) */
#define ELDEN_AUDIO_ZERO_TIME_PERIOD     ELDEN_AUDIO_RING_FRAMES
#define ELDEN_AUDIO_ENGINE_LATENCY       ELDEN_AUDIO_PERIOD_FRAMES
#define ELDEN_AUDIO_SAFETY_OFFSET        (2u * ELDEN_AUDIO_PERIOD_FRAMES)  /* 480 frames (10 ms) */
#define ELDEN_AUDIO_OUTPUT_CHANNELS      2u
#define ELDEN_AUDIO_INPUT_CHANNELS       1u

/* IOAudio2 FourCC control constants (integer-only ABI). */
#define ELDEN_AUDIO_CTRL_BASE_LEVEL      0x6c65766cu /* 'levl' */
#define ELDEN_AUDIO_CTRL_CLASS_VOLUME    0x766c6d65u /* 'vlme' */
#define ELDEN_AUDIO_CTRL_BASE_TOGGLE     0x746f676cu /* 'togl' */
#define ELDEN_AUDIO_CTRL_CLASS_MUTE      0x6d757465u /* 'mute' */
#define ELDEN_AUDIO_CTRL_SCOPE_OUTPUT    0x6f757470u /* 'outp' */
#define ELDEN_AUDIO_CTRL_SCOPE_INPUT     0x696e7074u /* 'inpt' */
#define ELDEN_AUDIO_CTRL_ID_VOLUME       1u
#define ELDEN_AUDIO_CTRL_ID_MUTE         2u

typedef struct EldenPcmTransport {
    const char *name;
    void *context;
    uint32_t output_latency;
    uint32_t input_latency;
    void (*running)(void *context, int output, int input);
    uint32_t (*play)(void *context, const int16_t *stereo, uint32_t frames);
    uint32_t (*capture)(void *context, int16_t *mono, uint32_t frames);
    void (*control)(void *context, int volume_percent, int mute);
    void (*input_control)(void *context, int level_percent, int mute);
} EldenPcmTransport;

typedef struct {
    uint64_t played_frames;
    uint64_t captured_frames;
    uint64_t zeroed_samples;
    uint64_t gate_locked_calls;
    uint64_t gate_errors;
    uint32_t output_starts;
    uint32_t input_starts;
    int      output_running;
    int      input_running;
    int      volume_percent;
    int      master_mute;
    int      input_level_percent;
    int      input_mute;
    uint8_t  audio_out_enabled; /* Always 0 in Stage 1-2 unattended baseline */
    uint8_t  hw_pa_ready;       /* Always 0 (0 AW88461 I2C writes) */
    uint32_t i2c_writes;        /* Always 0 */
} EldenPcmNullStats;

typedef struct {
    uint32_t stage_requested;
    uint32_t stage_effective;
    bool     smmu_adsp_ready;
    uint32_t smmu_adsp_ok;
    uint32_t smmu_adsp_fail_mask;
    int      smmu_adsp_error;
    bool     carveout_valid;
    uint64_t audio_carveout_pa;
    uint64_t play_slice_pa;
    uint64_t cap_slice_pa;
    uint64_t play_dma_addr;
    uint64_t cap_dma_addr;
    bool     gate_locked;
    uint8_t  audio_out_enabled;
    int32_t  pa_max_gain_mb;
    uint8_t  pa_atten_half_db;
    uint32_t i2c_writes;
} EldenAudioStage1Report;

/* Parse raw elden-audio=N boot-arg into a safe Patch #01 stage (0, 1, or 2). */
uint32_t elden_audio_parse_stage(uint32_t raw_boot_arg);

/* Run Stage 1 read-only survey (0 MMIO, 0 I2C, 0 GPR). Returns 0 on healthy survey. */
int elden_audio_stage1_survey(const EldenSmmuAdspBypassStatus *smmu_status,
                              uint32_t requested_stage,
                              EldenAudioStage1Report *out);

/* Null PCM transport with welded EldenAudioSafetyGate (default locked mute). */
void elden_pcm_null_reset(void);
const EldenPcmTransport *elden_pcm_null(void);
void elden_pcm_null_stats(EldenPcmNullStats *out);
const EldenAudioGate *elden_pcm_null_gate(void);

/* Pure-scalar timing, ring, and integer control helpers (0 FP/SIMD). */
uint64_t elden_audio_frames_to_ns(uint64_t frames);
void elden_audio_copy_to_ring(int16_t *ring, uint32_t ring_frames, uint64_t frame,
                              const int16_t *src, uint32_t count, uint32_t channels);
void elden_audio_copy_from_ring(int16_t *dst, const int16_t *ring, uint32_t ring_frames,
                                uint64_t frame, uint32_t count, uint32_t channels);
void elden_audio_zero_ring(int16_t *ring, uint32_t ring_frames, uint64_t frame,
                           uint32_t count, uint32_t channels);
int elden_audio_control_decode_scalar(uint32_t control_id, uint64_t raw);

/* EldenAudioDevice.cpp entry points (IOKit kernel side). */
int elden_audio_devices_attach(const EldenPcmTransport *transport);
int elden_audio_devices_stage(void);
int elden_audio_boot_init(EldenSmmuShared *smmu_shared);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AUDIO_PCM_H */
