/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) ADSP AudioReach Stage 3:
 * SECONDARY_MI2S_RX (0x0700100A, 48 kHz / 16-bit / Stereo) Mute-Gated
 * Playback & Capture Topology Protocol Layer.
 *
 * Hardware Ground Truth (sm8750-lenovo-elden.dts + sm8750.dtsi):
 *   - Playback endpoint: SECONDARY_MI2S_RX (dai@12) -> I2S Sink 0x0700100A
 *     (LPAIF=0, Secondary=1, SD1=2 / gpio124, WS Internal=1, BCLK=1.536 MHz,
 *      PRM clock LPASS_CLK_ID_SEC_MI2S_IBIT=0x102, attribute COUPLE_NO=1).
 *   - Capture endpoint:  TX_CODEC_DMA_TX_3 -> CODEC_DMA_SOURCE 0x07001024
 *     (SG 0x4007 / IID 0x6070, capture stream SG 0x4003 / RD_SHMEM 0x6024).
 *   - Low-4GiB CDSP Audio Carveout: 0x9da00000..0x9ea00000 (16 MiB),
 *     +0 64 KiB playback / +64 KiB 64 KiB capture, SMMU bypass SID=1.
 *   - CRITICAL SM8750 ADSP RULE: WR_SHMEM output port ID MUST be 1 (port 0 is
 *     rejected by GRAPH_OPEN with status=1).
 *
 * Unbypassable Hardware Safety Red Lines:
 *   - Dual-layer -30 dB hard lock (PA gain <= -3000 mB, PCM >> 5 <= 1023).
 *   - Default mute: audio_out_enabled=0, attended_unlock=false, hw_pa_ready=false.
 *   - ZERO AW88461 I2C writes; haptics hard-locked max_gain=[0, 0].
 *   - Explicitly REJECTS xiaomipad8pro TDM Sink (0x0700100E) & TDM clock (0x202).
 */
#ifndef ELDEN_AUDIOREACH_TOPOLOGY_H
#define ELDEN_AUDIOREACH_TOPOLOGY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "AudioGpr.h"
#include "EldenAudioSafetyGate.h"

#ifdef __cplusplus
extern "C" {
#endif

/* AudioReach Module IDs for TB322FC (Elden). */
#define ELDEN_AR_MOD_WR_SHMEM             0x07001000u
#define ELDEN_AR_MOD_RD_SHMEM             0x07001001u
#define ELDEN_AR_MOD_PCM_CNV              0x07001003u
#define ELDEN_AR_MOD_PCM_ENC              0x07001004u
#define ELDEN_AR_MOD_PCM_DEC              0x07001005u
#define ELDEN_AR_MOD_I2S_SINK             0x0700100Au  /* SECONDARY_MI2S_RX */
#define ELDEN_AR_MOD_CODEC_DMA_SOURCE     0x07001024u  /* TX_CODEC_DMA_TX_3 */

/* Forbidden xiaomipad8pro TDM module ID (must be rejected on Elden). */
#define ELDEN_AR_MOD_FORBIDDEN_TDM_SINK   0x0700100Eu

/* Subgraph & Module Instance IDs (matching UniXNU-sheng & TB322FC topology). */
#define ELDEN_AR_SG_PLAY                  0x4001u
#define ELDEN_AR_SG_CAPTURE               0x4003u
#define ELDEN_AR_SG_SPEAKER               0x4005u
#define ELDEN_AR_SG_MIC                   0x4007u

#define ELDEN_AR_IID_PLAY_SHMEM           0x6001u
#define ELDEN_AR_IID_PLAY_DEC             0x6002u
#define ELDEN_AR_IID_PLAY_CNV             0x6003u
#define ELDEN_AR_IID_SPK_I2S              0x6051u

#define ELDEN_AR_IID_MIC_DMA              0x6070u
#define ELDEN_AR_IID_CAP_CNV              0x6022u
#define ELDEN_AR_IID_CAP_ENC              0x6023u
#define ELDEN_AR_IID_CAP_SHMEM            0x6024u

/* Graph connection ports: WR_SHMEM output port MUST be 1 on SM8750. */
#define ELDEN_AR_PORT_OUT                 1u
#define ELDEN_AR_PORT_IN                  2u

/* TB322FC SECONDARY_MI2S_RX fixed format & clock parameters. */
#define ELDEN_AR_I2S_LPAIF                0u
#define ELDEN_AR_I2S_SECONDARY            1u
#define ELDEN_AR_I2S_SD1                  2u
#define ELDEN_AR_I2S_WS_INTERNAL          1u
#define ELDEN_AR_SAMPLE_RATE_HZ           48000u
#define ELDEN_AR_BIT_WIDTH                16u
#define ELDEN_AR_CHANNELS_STEREO          2u
#define ELDEN_AR_SEC_MI2S_BCLK_HZ         1536000u /* 48000 * 16 * 2 */

/* Playback / Capture default carveout slices inside 0x9da00000 (16 MiB). */
#define ELDEN_AR_PLAY_PHYS_BASE           0x9da00000ull
#define ELDEN_AR_PLAY_SLICE_BYTES         0x00010000u /* 64 KiB */
#define ELDEN_AR_CAP_PHYS_BASE            0x9da10000ull
#define ELDEN_AR_CAP_SLICE_BYTES          0x00010000u /* 64 KiB */
#define ELDEN_AR_PERIOD_FRAMES_10MS       480u
#define ELDEN_AR_PERIOD_SAMPLES_10MS      (ELDEN_AR_PERIOD_FRAMES_10MS * ELDEN_AR_CHANNELS_STEREO)
#define ELDEN_AR_PERIOD_BYTES_10MS        (ELDEN_AR_PERIOD_SAMPLES_10MS * 2u) /* 1920 B */

/* Validation error codes (strictly non-zero on any policy/hardware violation). */
enum {
    EldenArOk                     = 0,
    EldenArErrNull                = -1,
    EldenArErrForbiddenTdm        = -2,
    EldenArErrBadEndpoint         = -3,
    EldenArErrBadFormat           = -4,
    EldenArErrBadClock            = -5,
    EldenArErrBadDma              = -6,
    EldenArErrAudioOutNotMuted    = -7,
    EldenArErrGainOverLimit       = -8,
    EldenArErrPaUnauthorized      = -9,
    EldenArErrHapticsNotLocked    = -10,
    EldenArErrNonZeroLeak         = -11,
    EldenArErrEncodeFailed        = -12
};

/* Complete Elden Stage 3 topology & safety-policy descriptor. */
typedef struct {
    /* Endpoint & I2S hardware contract */
    uint32_t endpoint_mod_id;       /* MUST be ELDEN_AR_MOD_I2S_SINK (0x0700100A) */
    uint32_t lpaif_type;            /* MUST be 0 (LPAIF) */
    uint32_t i2s_intf_idx;          /* MUST be 1 (SECONDARY_MI2S_RX) */
    uint16_t i2s_sd_line;           /* MUST be 2 (SD1 / gpio124) */
    uint16_t i2s_ws_src;            /* MUST be 1 (Internal WS) */
    uint32_t sample_rate;           /* MUST be 48000 Hz */
    uint16_t bit_width;             /* MUST be 16 bit */
    uint16_t channels;              /* MUST be 2 stereo */
    uint32_t prm_clk_id;            /* MUST be 0x102 (LPASS_CLK_ID_SEC_MI2S_IBIT) */
    uint32_t prm_clk_hz;            /* MUST be 1536000 Hz */
    uint32_t prm_clk_attr;          /* MUST be 1 (COUPLE_NO) */

    /* Low-4GiB CDSP Audio Carveout DMA contract */
    uint64_t dma_phys_base;         /* Inside [0x9da00000, 0x9ea00000), 16K aligned */
    uint32_t dma_bytes;             /* Non-zero, fits inside audio carveout */
    uint32_t dma_stream_id;         /* MUST be 1 (Wave 36-r3 SMMU CB0 bypass) */

    /* Unbypassable hardware safety red lines */
    uint8_t  audio_out_enabled;     /* MUST be 0 in Stage 3 mute-gated topology */
    bool     attended_unlock;       /* MUST be false */
    bool     hw_pa_ready;           /* MUST be false (AW88461 stays powered down) */
    int32_t  pa_gain_mb;            /* MUST be <= -3000 mB (-30.0 dB ceiling) */
    uint32_t pa_i2c_writes_allowed; /* MUST be 0 (0 AW88461 I2C writes) */
    uint8_t  haptics_max_gain[2];   /* MUST be {0, 0} */
} EldenAudioTopologyConfig;

/* Populate the canonical safe mute-gated Elden SECONDARY_MI2S_RX configuration. */
void elden_ar_default_silent_config(EldenAudioTopologyConfig *cfg);

/* Strictly validate endpoint, clock, DMA carveout, and -30 dB / mute / PA / haptics locks. */
int  elden_ar_validate_config(const EldenAudioTopologyConfig *cfg);

/* Initialize an EldenAudioGate bound to a validated silent topology config. */
int  elden_ar_init_safety_gate(const EldenAudioTopologyConfig *cfg, EldenAudioGate *gate);

/* Safe GPR topology builders (each calls elden_ar_validate_config first; returns 0 if rejected). */
uint32_t elden_ar_build_prm_sec_mi2s_clk(uint8_t *out, uint32_t capacity,
                                         uint32_t src_port, uint32_t token,
                                         const EldenAudioTopologyConfig *cfg, bool enable);
uint32_t elden_ar_build_open_speaker_device(uint8_t *out, uint32_t capacity,
                                            uint32_t src_port, uint32_t token,
                                            const EldenAudioTopologyConfig *cfg);
uint32_t elden_ar_build_config_speaker_device(uint8_t *out, uint32_t capacity,
                                              uint32_t src_port, uint32_t token,
                                              const EldenAudioTopologyConfig *cfg);
uint32_t elden_ar_build_open_playback_stream(uint8_t *out, uint32_t capacity,
                                             uint32_t src_port, uint32_t token,
                                             const EldenAudioTopologyConfig *cfg);
uint32_t elden_ar_build_config_playback_stream(uint8_t *out, uint32_t capacity,
                                               uint32_t src_port, uint32_t token,
                                               const EldenAudioTopologyConfig *cfg);
uint32_t elden_ar_build_config_playback_shmem(uint8_t *out, uint32_t capacity,
                                              uint32_t src_port, uint32_t token,
                                              const EldenAudioTopologyConfig *cfg);
uint32_t elden_ar_build_open_mic_device(uint8_t *out, uint32_t capacity,
                                        uint32_t src_port, uint32_t token,
                                        const EldenAudioTopologyConfig *cfg);
uint32_t elden_ar_build_open_capture_stream(uint8_t *out, uint32_t capacity,
                                            uint32_t src_port, uint32_t token,
                                            const EldenAudioTopologyConfig *cfg);

/*
 * Mute-gated playback period serializer:
 *   1. Re-validates cfg (must be muted, -30 dB locked, 0 I2C, valid I2S/DMA).
 *   2. Passes caller PCM16 samples through EldenAudioSafetyGate (audio_out=0 -> zeroed).
 *   3. Audits every output sample == 0 (fail-closed EldenArErrNonZeroLeak if violated).
 *   4. Encodes ELDEN_GPR_OP_WR_SHMEM_DATA_V2 targeting ELDEN_AR_IID_PLAY_SHMEM.
 */
int elden_ar_prepare_silent_period(const EldenAudioTopologyConfig *cfg,
                                   EldenAudioGate *gate,
                                   const int16_t *in_pcm,
                                   size_t sample_count,
                                   int16_t *out_safe_pcm,
                                   uint32_t src_port,
                                   uint32_t token,
                                   uint32_t mem_handle,
                                   uint32_t period_offset_bytes,
                                   uint8_t *out_gpr_pkt,
                                   uint32_t gpr_capacity,
                                   uint32_t *out_gpr_len);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AUDIOREACH_TOPOLOGY_H */
