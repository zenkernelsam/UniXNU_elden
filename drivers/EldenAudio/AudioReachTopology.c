/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) ADSP AudioReach Stage 3:
 * SECONDARY_MI2S_RX (0x0700100A, 48 kHz / 16-bit / Stereo) Mute-Gated
 * Playback & Capture Topology Protocol Layer.
 *
 * Zero MMIO, zero I2C, zero dynamic allocation, pure scalar ARM64 C11.
 */
#include "AudioReachTopology.h"

#define AR_CMD_HEADER_BYTES        16u
#define AR_PARAM_HEADER_BYTES      16u

#define AR_PARAM_CONTAINER_CONFIG  0x08001000u
#define AR_PARAM_SG_CONFIG         0x08001001u
#define AR_PARAM_MODULE_LIST       0x08001002u
#define AR_PARAM_MODULE_PROP       0x08001003u
#define AR_PARAM_MODULE_CONN       0x08001004u
#define AR_PARAM_PCM_OUTPUT        0x08001008u
#define AR_PARAM_MEDIA_FORMAT      0x0800100Cu

#define AR_PROP_SG_PERF            0x0800100Eu
#define AR_PROP_SG_DIRECTION       0x0800100Fu
#define AR_PROP_SG_SCENARIO        0x08001010u
#define AR_PROP_CONT_CAPS          0x08001011u
#define AR_PROP_CONT_POS           0x08001012u
#define AR_PROP_CONT_STACK         0x08001013u
#define AR_PROP_CONT_DOMAIN        0x08001014u
#define AR_PROP_PORT_INFO          0x08001015u

#define AR_CONTAINER_GC            0x0B001001u
#define AR_MEDIA_PCM               0x09001000u
#define AR_DATA_FMT_FIXED_POINT    1u
#define AR_PERF_LOW_LATENCY        2u
#define AR_DIR_TX                  1u
#define AR_DIR_RX                  2u
#define AR_SCENARIO_PLAYBACK       1u
#define AR_SCENARIO_RECORD         2u
#define AR_POS_STREAM              1u
#define AR_POS_GLOBAL_DEV          4u
#define AR_DOMAIN_ADSP             2u
#define AR_STACK_BYTES             8192u
#define AR_INTERLEAVED             1u
#define AR_DEINTERLEAVED_UNPACKED  3u

typedef struct {
    uint8_t *buf;
    uint32_t len;
    uint32_t cap;
    bool     overflow;
} ArWriter;

typedef struct {
    uint32_t id;
    uint32_t perf;
    uint32_t direction;
    uint32_t scenario;
} ArSgSpec;

typedef struct {
    uint32_t id;
    uint32_t position;
} ArContSpec;

typedef struct {
    uint32_t module_id;
    uint32_t iid;
    uint32_t inputs;
    uint32_t outputs;
} ArModSpec;

typedef struct {
    uint32_t from_iid;
    uint32_t to_iid;
} ArLinkSpec;

static void put8(ArWriter *w, uint32_t v)
{
    if (w->len + 1u > w->cap) {
        w->overflow = true;
        return;
    }
    w->buf[w->len++] = (uint8_t)(v & 0xffu);
}

static void put16(ArWriter *w, uint32_t v)
{
    put8(w, v);
    put8(w, v >> 8);
}

static void put32(ArWriter *w, uint32_t v)
{
    put16(w, v);
    put16(w, v >> 16);
}

static void set32(ArWriter *w, uint32_t offset, uint32_t v)
{
    if (w->overflow || offset + 4u > w->len) {
        w->overflow = true;
        return;
    }
    w->buf[offset + 0u] = (uint8_t)(v & 0xffu);
    w->buf[offset + 1u] = (uint8_t)((v >> 8) & 0xffu);
    w->buf[offset + 2u] = (uint8_t)((v >> 16) & 0xffu);
    w->buf[offset + 3u] = (uint8_t)((v >> 24) & 0xffu);
}

static void pad_to(ArWriter *w, uint32_t target)
{
    while (!w->overflow && w->len < target) {
        put8(w, 0u);
    }
}

static uint32_t align8(uint32_t v)
{
    return (v + 7u) & ~7u;
}

static void ar_begin(ArWriter *w, uint8_t *out, uint32_t capacity,
                     uint32_t src_port, uint32_t dst_port,
                     uint32_t token, uint32_t opcode)
{
    w->buf = out;
    w->len = 0u;
    w->cap = (capacity < ELDEN_GPR_MAX_PACKET) ? capacity : ELDEN_GPR_MAX_PACKET;
    w->overflow = (out == NULL || capacity < ELDEN_GPR_HEADER_BYTES || src_port == 0u);
    if (w->overflow) {
        return;
    }
    put32(w, 0u);
    put32(w, (ELDEN_GPR_DOMAIN_ADSP & 0xffu) | ((ELDEN_GPR_DOMAIN_APPS & 0xffu) << 8));
    put32(w, src_port);
    put32(w, dst_port);
    put32(w, token);
    put32(w, opcode);
}

static uint32_t ar_finish(ArWriter *w)
{
    if (w->overflow || w->len < ELDEN_GPR_HEADER_BYTES || w->len > ELDEN_GPR_MAX_PACKET) {
        return 0u;
    }
    uint32_t w0 = (ELDEN_GPR_VERSION & 0xfu) |
                  ((ELDEN_GPR_HEADER_WORDS & 0xfu) << 4) |
                  (w->len << 8);
    set32(w, 0u, w0);
    return w->overflow ? 0u : w->len;
}

static uint32_t ar_cmd_start(ArWriter *w)
{
    uint32_t at = w->len;
    put32(w, 0u);
    put32(w, 0u);
    put32(w, 0u);
    put32(w, 0u);
    return at;
}

static void ar_cmd_end(ArWriter *w, uint32_t cmd_at)
{
    if (w->overflow || w->len < cmd_at + AR_CMD_HEADER_BYTES) {
        w->overflow = true;
        return;
    }
    set32(w, cmd_at + 12u, w->len - cmd_at - AR_CMD_HEADER_BYTES);
}

static uint32_t ar_param_start(ArWriter *w, uint32_t iid, uint32_t param_id)
{
    uint32_t at = w->len;
    put32(w, iid);
    put32(w, param_id);
    put32(w, 0u);
    put32(w, 0u);
    return at;
}

static void ar_param_end(ArWriter *w, uint32_t param_at)
{
    if (w->overflow || w->len < param_at + AR_PARAM_HEADER_BYTES) {
        w->overflow = true;
        return;
    }
    pad_to(w, param_at + align8(w->len - param_at));
    if (!w->overflow) {
        set32(w, param_at + 8u, w->len - param_at - AR_PARAM_HEADER_BYTES);
    }
}

static uint32_t build_graph_open(uint8_t *out, uint32_t capacity,
                                 uint32_t src_port, uint32_t token,
                                 const ArSgSpec *sg, const ArContSpec *cont,
                                 const ArModSpec *mods, uint32_t mod_count,
                                 const ArLinkSpec *links, uint32_t link_count)
{
    ArWriter w;
    ar_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_APM, token, ELDEN_GPR_OP_GRAPH_OPEN);
    uint32_t cmd = ar_cmd_start(&w);

    uint32_t at = ar_param_start(&w, ELDEN_GPR_IID_APM, AR_PARAM_SG_CONFIG);
    put32(&w, 1u);
    put32(&w, sg->id);
    put32(&w, 3u);
    put32(&w, AR_PROP_SG_PERF);      put32(&w, 4u); put32(&w, sg->perf);
    put32(&w, AR_PROP_SG_DIRECTION); put32(&w, 4u); put32(&w, sg->direction);
    put32(&w, AR_PROP_SG_SCENARIO);  put32(&w, 4u); put32(&w, sg->scenario);
    ar_param_end(&w, at);

    at = ar_param_start(&w, ELDEN_GPR_IID_APM, AR_PARAM_CONTAINER_CONFIG);
    put32(&w, 1u);
    put32(&w, cont->id);
    put32(&w, 4u);
    put32(&w, AR_PROP_CONT_CAPS);   put32(&w, 8u); put32(&w, 1u); put32(&w, AR_CONTAINER_GC);
    put32(&w, AR_PROP_CONT_POS);    put32(&w, 4u); put32(&w, cont->position);
    put32(&w, AR_PROP_CONT_STACK);  put32(&w, 4u); put32(&w, AR_STACK_BYTES);
    put32(&w, AR_PROP_CONT_DOMAIN); put32(&w, 4u); put32(&w, AR_DOMAIN_ADSP);
    ar_param_end(&w, at);

    at = ar_param_start(&w, ELDEN_GPR_IID_APM, AR_PARAM_MODULE_LIST);
    put32(&w, 1u);
    put32(&w, sg->id);
    put32(&w, cont->id);
    put32(&w, mod_count);
    for (uint32_t i = 0u; i < mod_count; ++i) {
        put32(&w, mods[i].module_id);
        put32(&w, mods[i].iid);
    }
    ar_param_end(&w, at);

    at = ar_param_start(&w, ELDEN_GPR_IID_APM, AR_PARAM_MODULE_PROP);
    put32(&w, mod_count);
    for (uint32_t i = 0u; i < mod_count; ++i) {
        put32(&w, mods[i].iid);
        put32(&w, 1u);
        put32(&w, AR_PROP_PORT_INFO);
        put32(&w, 8u);
        put32(&w, mods[i].inputs);
        put32(&w, mods[i].outputs);
    }
    ar_param_end(&w, at);

    at = ar_param_start(&w, ELDEN_GPR_IID_APM, AR_PARAM_MODULE_CONN);
    put32(&w, link_count);
    for (uint32_t i = 0u; i < link_count; ++i) {
        /* Enforce SM8750 rule: output port = 1 (never 0), input port = 2. */
        put32(&w, links[i].from_iid);
        put32(&w, ELDEN_AR_PORT_OUT);
        put32(&w, links[i].to_iid);
        put32(&w, ELDEN_AR_PORT_IN);
    }
    ar_param_end(&w, at);

    ar_cmd_end(&w, cmd);
    return ar_finish(&w);
}

static void write_pcm_output_param(ArWriter *w, uint32_t iid,
                                   uint16_t bits, uint16_t channels,
                                   uint32_t interleaving)
{
    uint32_t at = ar_param_start(w, iid, AR_PARAM_PCM_OUTPUT);
    put32(w, AR_DATA_FMT_FIXED_POINT);
    put32(w, AR_MEDIA_PCM);
    put32(w, (16u + (uint32_t)channels + 3u) & ~3u);
    put16(w, bits);
    put16(w, 1u);
    put16(w, bits);
    put16(w, (uint32_t)bits - 1u);
    put16(w, 1u);
    put16(w, interleaving);
    put16(w, 0u);
    put16(w, channels);
    for (uint16_t ch = 0u; ch < channels; ++ch) {
        put8(w, (uint32_t)ch + 1u); /* FL=1, FR=2 */
    }
    ar_param_end(w, at);
}

void elden_ar_default_silent_config(EldenAudioTopologyConfig *cfg)
{
    if (cfg == NULL) {
        return;
    }
    cfg->endpoint_mod_id       = ELDEN_AR_MOD_I2S_SINK;
    cfg->lpaif_type            = ELDEN_AR_I2S_LPAIF;
    cfg->i2s_intf_idx          = ELDEN_AR_I2S_SECONDARY;
    cfg->i2s_sd_line           = ELDEN_AR_I2S_SD1;
    cfg->i2s_ws_src            = ELDEN_AR_I2S_WS_INTERNAL;
    cfg->sample_rate           = ELDEN_AR_SAMPLE_RATE_HZ;
    cfg->bit_width             = ELDEN_AR_BIT_WIDTH;
    cfg->channels              = ELDEN_AR_CHANNELS_STEREO;
    cfg->prm_clk_id            = ELDEN_PRM_CLK_SEC_MI2S_IBIT;
    cfg->prm_clk_hz            = ELDEN_AR_SEC_MI2S_BCLK_HZ;
    cfg->prm_clk_attr          = ELDEN_PRM_CLK_ATTR_COUPLE_NO;
    cfg->dma_phys_base         = ELDEN_AR_PLAY_PHYS_BASE;
    cfg->dma_bytes             = ELDEN_AR_PLAY_SLICE_BYTES;
    cfg->dma_stream_id         = (uint32_t)ELDEN_DSP_DMA_STREAM_INDEX;
    cfg->audio_out_enabled     = 0u;
    cfg->attended_unlock       = false;
    cfg->hw_pa_ready           = false;
    cfg->pa_gain_mb            = ELDEN_AUDIO_PA_MAX_GAIN_MB;
    cfg->pa_i2c_writes_allowed = 0u;
    cfg->haptics_max_gain[0]   = 0u;
    cfg->haptics_max_gain[1]   = 0u;
}

int elden_ar_validate_config(const EldenAudioTopologyConfig *cfg)
{
    if (cfg == NULL) {
        return EldenArErrNull;
    }
    /* 1. Explicitly reject xiaomipad8pro TDM endpoint or TDM clock. */
    if (cfg->endpoint_mod_id == ELDEN_AR_MOD_FORBIDDEN_TDM_SINK ||
        cfg->prm_clk_id == ELDEN_PRM_CLK_FORBIDDEN_SEC_TDM) {
        return EldenArErrForbiddenTdm;
    }
    /* 2. Enforce TB322FC SECONDARY_MI2S_RX I2S Sink 0x0700100A. */
    if (cfg->endpoint_mod_id != ELDEN_AR_MOD_I2S_SINK ||
        cfg->lpaif_type != ELDEN_AR_I2S_LPAIF ||
        cfg->i2s_intf_idx != ELDEN_AR_I2S_SECONDARY ||
        cfg->i2s_sd_line != ELDEN_AR_I2S_SD1 ||
        cfg->i2s_ws_src != ELDEN_AR_I2S_WS_INTERNAL) {
        return EldenArErrBadEndpoint;
    }
    /* 3. Enforce 48 kHz / 16-bit / Stereo format. */
    if (cfg->sample_rate != ELDEN_AR_SAMPLE_RATE_HZ ||
        cfg->bit_width != ELDEN_AR_BIT_WIDTH ||
        cfg->channels != ELDEN_AR_CHANNELS_STEREO) {
        return EldenArErrBadFormat;
    }
    /* 4. Enforce PRM SECONDARY_MI2S_IBIT clock (0x102, 1.536 MHz, COUPLE_NO=1). */
    if (cfg->prm_clk_id != ELDEN_PRM_CLK_SEC_MI2S_IBIT ||
        cfg->prm_clk_hz != ELDEN_AR_SEC_MI2S_BCLK_HZ ||
        cfg->prm_clk_attr != ELDEN_PRM_CLK_ATTR_COUPLE_NO) {
        return EldenArErrBadClock;
    }
    /* 5. Enforce 0x9da00000..0x9ea00000 low-4GiB CDSP Audio Carveout + SID=1. */
    uint64_t dsp_addr = 0ull;
    if (elden_gpr_dsp_addr(cfg->dma_phys_base, cfg->dma_bytes, cfg->dma_stream_id, &dsp_addr) != EldenGprOk) {
        return EldenArErrBadDma;
    }
    /* 6. Hardware safety red lines: audio_out=0, -30 dB ceiling, 0 AW88461 I2C, haptics [0,0]. */
    if (cfg->audio_out_enabled != 0u || cfg->attended_unlock) {
        return EldenArErrAudioOutNotMuted;
    }
    if (cfg->pa_gain_mb > ELDEN_AUDIO_PA_MAX_GAIN_MB || cfg->pa_gain_mb < ELDEN_AUDIO_PA_MIN_GAIN_MB) {
        return EldenArErrGainOverLimit;
    }
    if (cfg->hw_pa_ready || cfg->pa_i2c_writes_allowed != 0u) {
        return EldenArErrPaUnauthorized;
    }
    if (cfg->haptics_max_gain[0] != 0u || cfg->haptics_max_gain[1] != 0u) {
        return EldenArErrHapticsNotLocked;
    }
    return EldenArOk;
}

int elden_ar_init_safety_gate(const EldenAudioTopologyConfig *cfg, EldenAudioGate *gate)
{
    if (gate == NULL) {
        return EldenArErrNull;
    }
    int rc = elden_ar_validate_config(cfg);
    if (rc != EldenArOk) {
        return rc;
    }
    EldenAudioGatePolicy pol = elden_audio_default_locked_policy();
    pol.audio_out_enabled = 0u;
    pol.attended_unlock = false;
    pol.enforce_minus30db = true;
    pol.hw_pa_ready = false;
    pol.requested_pa_gain_mb = cfg->pa_gain_mb;
    if (elden_audio_gate_init(gate, &pol) != EldenAudioOk) {
        return EldenArErrEncodeFailed;
    }
    return EldenArOk;
}

uint32_t elden_ar_build_prm_sec_mi2s_clk(uint8_t *out, uint32_t capacity,
                                         uint32_t src_port, uint32_t token,
                                         const EldenAudioTopologyConfig *cfg, bool enable)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    return elden_gpr_build_prm_clock(out, capacity, src_port, token,
                                     cfg->prm_clk_id,
                                     enable ? cfg->prm_clk_hz : 0u,
                                     cfg->prm_clk_attr);
}

uint32_t elden_ar_build_open_speaker_device(uint8_t *out, uint32_t capacity,
                                            uint32_t src_port, uint32_t token,
                                            const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    static const ArSgSpec kSg = {
        ELDEN_AR_SG_SPEAKER, AR_PERF_LOW_LATENCY, AR_DIR_TX, AR_SCENARIO_PLAYBACK
    };
    static const ArContSpec kCont = {
        ELDEN_AR_SG_SPEAKER, AR_POS_STREAM
    };
    static const ArModSpec kMods[] = {
        { ELDEN_AR_MOD_I2S_SINK, ELDEN_AR_IID_SPK_I2S, 1u, 0u }
    };
    return build_graph_open(out, capacity, src_port, token, &kSg, &kCont, kMods, 1u, NULL, 0u);
}

uint32_t elden_ar_build_config_speaker_device(uint8_t *out, uint32_t capacity,
                                              uint32_t src_port, uint32_t token,
                                              const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    EldenGprI2sSinkCfg i2s_cfg;
    i2s_cfg.lpaif_type  = cfg->lpaif_type;
    i2s_cfg.intf_idx    = cfg->i2s_intf_idx;
    i2s_cfg.sd_line     = cfg->i2s_sd_line;
    i2s_cfg.ws_src      = cfg->i2s_ws_src;
    i2s_cfg.sample_rate = cfg->sample_rate;
    i2s_cfg.bit_width   = cfg->bit_width;
    i2s_cfg.channels    = cfg->channels;
    return elden_gpr_build_i2s_sink_cfg(out, capacity, src_port, token, ELDEN_AR_IID_SPK_I2S, &i2s_cfg);
}

uint32_t elden_ar_build_open_playback_stream(uint8_t *out, uint32_t capacity,
                                             uint32_t src_port, uint32_t token,
                                             const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    static const ArSgSpec kSg = {
        ELDEN_AR_SG_PLAY, AR_PERF_LOW_LATENCY, AR_DIR_RX, AR_SCENARIO_PLAYBACK
    };
    static const ArContSpec kCont = {
        ELDEN_AR_SG_PLAY, AR_POS_STREAM
    };
    static const ArModSpec kMods[] = {
        { ELDEN_AR_MOD_WR_SHMEM, ELDEN_AR_IID_PLAY_SHMEM, 0u, 1u },
        { ELDEN_AR_MOD_PCM_DEC,  ELDEN_AR_IID_PLAY_DEC,   1u, 1u },
        { ELDEN_AR_MOD_PCM_CNV,  ELDEN_AR_IID_PLAY_CNV,   1u, 1u }
    };
    static const ArLinkSpec kLinks[] = {
        { ELDEN_AR_IID_PLAY_SHMEM, ELDEN_AR_IID_PLAY_DEC },
        { ELDEN_AR_IID_PLAY_DEC,   ELDEN_AR_IID_PLAY_CNV },
        { ELDEN_AR_IID_PLAY_CNV,   ELDEN_AR_IID_SPK_I2S  }
    };
    return build_graph_open(out, capacity, src_port, token, &kSg, &kCont, kMods, 3u, kLinks, 3u);
}

uint32_t elden_ar_build_config_playback_stream(uint8_t *out, uint32_t capacity,
                                               uint32_t src_port, uint32_t token,
                                               const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    ArWriter w;
    ar_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_APM, token, ELDEN_GPR_OP_SET_CFG);
    uint32_t cmd = ar_cmd_start(&w);
    write_pcm_output_param(&w, ELDEN_AR_IID_PLAY_DEC, cfg->bit_width, cfg->channels, AR_INTERLEAVED);
    write_pcm_output_param(&w, ELDEN_AR_IID_PLAY_CNV, cfg->bit_width, cfg->channels, AR_DEINTERLEAVED_UNPACKED);
    ar_cmd_end(&w, cmd);
    return ar_finish(&w);
}

uint32_t elden_ar_build_config_playback_shmem(uint8_t *out, uint32_t capacity,
                                              uint32_t src_port, uint32_t token,
                                              const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    ArWriter w;
    ar_begin(&w, out, capacity, src_port, ELDEN_AR_IID_PLAY_SHMEM, token, ELDEN_GPR_OP_SET_CFG);
    uint32_t cmd = ar_cmd_start(&w);
    uint32_t at = ar_param_start(&w, ELDEN_AR_IID_PLAY_SHMEM, AR_PARAM_MEDIA_FORMAT);
    uint32_t body = align8(12u + 16u + (uint32_t)cfg->channels);
    put32(&w, AR_DATA_FMT_FIXED_POINT);
    put32(&w, AR_MEDIA_PCM);
    put32(&w, body + AR_PARAM_HEADER_BYTES - 12u);
    put32(&w, cfg->sample_rate);
    put16(&w, cfg->bit_width);
    put16(&w, 1u);
    put16(&w, cfg->bit_width);
    put16(&w, (uint32_t)cfg->bit_width - 1u);
    put16(&w, 1u);
    put16(&w, cfg->channels);
    for (uint16_t ch = 0u; ch < cfg->channels; ++ch) {
        put8(&w, (uint32_t)ch + 1u);
    }
    ar_param_end(&w, at);
    ar_cmd_end(&w, cmd);
    return ar_finish(&w);
}

uint32_t elden_ar_build_open_mic_device(uint8_t *out, uint32_t capacity,
                                        uint32_t src_port, uint32_t token,
                                        const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    static const ArSgSpec kSg = {
        ELDEN_AR_SG_MIC, AR_PERF_LOW_LATENCY, AR_DIR_TX, AR_SCENARIO_RECORD
    };
    static const ArContSpec kCont = {
        ELDEN_AR_SG_MIC, AR_POS_GLOBAL_DEV
    };
    static const ArModSpec kMods[] = {
        { ELDEN_AR_MOD_CODEC_DMA_SOURCE, ELDEN_AR_IID_MIC_DMA, 0u, 1u }
    };
    return build_graph_open(out, capacity, src_port, token, &kSg, &kCont, kMods, 1u, NULL, 0u);
}

uint32_t elden_ar_build_open_capture_stream(uint8_t *out, uint32_t capacity,
                                            uint32_t src_port, uint32_t token,
                                            const EldenAudioTopologyConfig *cfg)
{
    if (elden_ar_validate_config(cfg) != EldenArOk) {
        return 0u;
    }
    static const ArSgSpec kSg = {
        ELDEN_AR_SG_CAPTURE, AR_PERF_LOW_LATENCY, AR_DIR_TX, AR_SCENARIO_RECORD
    };
    static const ArContSpec kCont = {
        ELDEN_AR_SG_CAPTURE, AR_POS_GLOBAL_DEV
    };
    static const ArModSpec kMods[] = {
        { ELDEN_AR_MOD_PCM_CNV,  ELDEN_AR_IID_CAP_CNV,   1u, 1u },
        { ELDEN_AR_MOD_PCM_ENC,  ELDEN_AR_IID_CAP_ENC,   1u, 1u },
        { ELDEN_AR_MOD_RD_SHMEM, ELDEN_AR_IID_CAP_SHMEM, 1u, 0u }
    };
    static const ArLinkSpec kLinks[] = {
        { ELDEN_AR_IID_MIC_DMA, ELDEN_AR_IID_CAP_CNV   },
        { ELDEN_AR_IID_CAP_CNV, ELDEN_AR_IID_CAP_ENC   },
        { ELDEN_AR_IID_CAP_ENC, ELDEN_AR_IID_CAP_SHMEM }
    };
    return build_graph_open(out, capacity, src_port, token, &kSg, &kCont, kMods, 3u, kLinks, 3u);
}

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
                                   uint32_t *out_gpr_len)
{
    if (out_gpr_len != NULL) {
        *out_gpr_len = 0u;
    }
    if (cfg == NULL || gate == NULL || in_pcm == NULL || out_safe_pcm == NULL ||
        out_gpr_pkt == NULL || out_gpr_len == NULL || sample_count == 0u) {
        return EldenArErrNull;
    }
    int rc = elden_ar_validate_config(cfg);
    if (rc != EldenArOk) {
        return rc;
    }
    if (elden_audio_gate_is_armed(gate)) {
        return EldenArErrAudioOutNotMuted;
    }
    if (sample_count > (size_t)(UINT32_MAX / 2u)) {
        return EldenArErrBadDma;
    }
    uint32_t period_bytes = (uint32_t)(sample_count * 2u);
    if (period_offset_bytes > cfg->dma_bytes || period_bytes > cfg->dma_bytes - period_offset_bytes) {
        return EldenArErrBadDma;
    }

    /* Pass through unbypassable EldenAudioSafetyGate (must remain locked & zeroed). */
    size_t produced = 0u;
    int gate_rc = elden_audio_gate_process_frame(gate, in_pcm, sample_count, out_safe_pcm, &produced);
    if (gate_rc != EldenAudioErrLocked || produced != 0u) {
        return EldenArErrAudioOutNotMuted;
    }

    /* Fail-closed second-layer verification: every single sample MUST be 0. */
    for (size_t i = 0u; i < sample_count; ++i) {
        if (out_safe_pcm[i] != 0) {
            return EldenArErrNonZeroLeak;
        }
    }

    uint64_t base_dsp_addr = 0ull;
    if (elden_gpr_dsp_addr(cfg->dma_phys_base, cfg->dma_bytes, cfg->dma_stream_id, &base_dsp_addr) != EldenGprOk) {
        return EldenArErrBadDma;
    }
    uint64_t period_dsp_addr = base_dsp_addr + (uint64_t)period_offset_bytes;
    uint32_t pkt_len = elden_gpr_build_wr_shmem(out_gpr_pkt, gpr_capacity, src_port,
                                                ELDEN_AR_IID_PLAY_SHMEM, token,
                                                period_dsp_addr, mem_handle, period_bytes);
    if (pkt_len == 0u) {
        return EldenArErrEncodeFailed;
    }
    *out_gpr_len = pkt_len;
    return EldenArOk;
}
