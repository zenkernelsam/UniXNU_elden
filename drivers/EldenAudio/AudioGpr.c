/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) ADSP AudioReach Stage 3:
 * Pure-Scalar GPRv2 / GLINK ("adsp_apps") Packet Codec & Command Builders.
 *
 * Zero MMIO, zero I2C, zero dynamic allocation, zero FP/SIMD.
 */
#include "AudioGpr.h"

#define ELDEN_GPR_CMD_HEADER_BYTES   16u
#define ELDEN_GPR_PARAM_HEADER_BYTES 16u
#define ELDEN_GPR_DATA_FMT_FIXED     1u

typedef struct {
    uint8_t *buf;
    uint32_t len;
    uint32_t cap;
    bool     overflow;
} GprWriter;

static void put_le8(GprWriter *w, uint32_t v)
{
    if (w->len + 1u > w->cap) {
        w->overflow = true;
        return;
    }
    w->buf[w->len++] = (uint8_t)(v & 0xffu);
}

static void put_le16(GprWriter *w, uint32_t v)
{
    put_le8(w, v);
    put_le8(w, v >> 8);
}

static void put_le32(GprWriter *w, uint32_t v)
{
    put_le16(w, v);
    put_le16(w, v >> 16);
}

static void patch_le32(GprWriter *w, uint32_t offset, uint32_t v)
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

static void pad_to(GprWriter *w, uint32_t target)
{
    while (!w->overflow && w->len < target) {
        put_le8(w, 0u);
    }
}

static uint32_t align8(uint32_t v)
{
    return (v + 7u) & ~7u;
}

static uint32_t read_le32(const uint8_t *p)
{
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static void write_le32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
    p[2] = (uint8_t)((v >> 16) & 0xffu);
    p[3] = (uint8_t)((v >> 24) & 0xffu);
}

static void zero_bytes(void *ptr, size_t n)
{
    uint8_t *b = (uint8_t *)ptr;
    for (size_t i = 0; i < n; ++i) {
        b[i] = 0u;
    }
}

static void gpr_begin(GprWriter *w, uint8_t *out, uint32_t capacity,
                      uint32_t src_port, uint32_t dst_port,
                      uint32_t token, uint32_t opcode)
{
    w->buf = out;
    w->len = 0u;
    w->cap = (capacity < ELDEN_GPR_MAX_PACKET) ? capacity : ELDEN_GPR_MAX_PACKET;
    w->overflow = (out == NULL || capacity < ELDEN_GPR_HEADER_BYTES);
    if (w->overflow) {
        return;
    }
    put_le32(w, 0u);
    put_le32(w, (ELDEN_GPR_DOMAIN_ADSP & 0xffu) | ((ELDEN_GPR_DOMAIN_APPS & 0xffu) << 8));
    put_le32(w, src_port);
    put_le32(w, dst_port);
    put_le32(w, token);
    put_le32(w, opcode);
}

static uint32_t gpr_finish(GprWriter *w)
{
    if (w->overflow || w->len < ELDEN_GPR_HEADER_BYTES || w->len > ELDEN_GPR_MAX_PACKET) {
        return 0u;
    }
    uint32_t w0 = (ELDEN_GPR_VERSION & 0xfu) |
                  ((ELDEN_GPR_HEADER_WORDS & 0xfu) << 4) |
                  (w->len << 8);
    patch_le32(w, 0u, w0);
    return w->overflow ? 0u : w->len;
}

static uint32_t cmd_begin(GprWriter *w)
{
    uint32_t at = w->len;
    put_le32(w, 0u);
    put_le32(w, 0u);
    put_le32(w, 0u);
    put_le32(w, 0u);
    return at;
}

static void cmd_end(GprWriter *w, uint32_t cmd_at)
{
    if (w->overflow || w->len < cmd_at + ELDEN_GPR_CMD_HEADER_BYTES) {
        w->overflow = true;
        return;
    }
    patch_le32(w, cmd_at + 12u, w->len - cmd_at - ELDEN_GPR_CMD_HEADER_BYTES);
}

static uint32_t param_begin(GprWriter *w, uint32_t iid, uint32_t param_id)
{
    uint32_t at = w->len;
    put_le32(w, iid);
    put_le32(w, param_id);
    put_le32(w, 0u);
    put_le32(w, 0u);
    return at;
}

static void param_end_aligned8(GprWriter *w, uint32_t param_at)
{
    if (w->overflow || w->len < param_at + ELDEN_GPR_PARAM_HEADER_BYTES) {
        w->overflow = true;
        return;
    }
    pad_to(w, param_at + align8(w->len - param_at));
    if (!w->overflow) {
        patch_le32(w, param_at + 8u, w->len - param_at - ELDEN_GPR_PARAM_HEADER_BYTES);
    }
}

static void param_end_exact(GprWriter *w, uint32_t param_at)
{
    if (w->overflow || w->len < param_at + ELDEN_GPR_PARAM_HEADER_BYTES) {
        w->overflow = true;
        return;
    }
    patch_le32(w, param_at + 8u, w->len - param_at - ELDEN_GPR_PARAM_HEADER_BYTES);
}

const EldenGprPortSet *elden_gpr_port_set(int set_id)
{
    static const EldenGprPortSet kPortSets[ELDEN_GPR_PORT_SET_COUNT] = {
        { 1u,      2u, 0x10000000u }, /* Set 0: SM8750 / Ubuntu default */
        { 0x2001u, 2u, 0x00002001u }, /* Set 1: UniXNU-sheng SM8550 */
        { 3u,      7u, 0x10000000u }, /* Set 2: SunUEFI fallback */
    };
    if (set_id < 0 || set_id >= ELDEN_GPR_PORT_SET_COUNT) {
        return NULL;
    }
    return &kPortSets[set_id];
}

uint32_t elden_gpr_crc32(const uint8_t *data, uint32_t length)
{
    if (data == NULL && length > 0u) {
        return 0u;
    }
    uint32_t crc = 0xffffffffu;
    for (uint32_t i = 0u; i < length; ++i) {
        crc ^= (uint32_t)data[i];
        for (uint32_t bit = 0u; bit < 8u; ++bit) {
            uint32_t mask = (uint32_t)(-(int32_t)(crc & 1u));
            crc = (crc >> 1) ^ (0xedb88320u & mask);
        }
    }
    return ~crc;
}

bool elden_gpr_frame_verify_crc32(const uint8_t *frame, uint32_t length, uint32_t expected_crc)
{
    if (frame == NULL || length < ELDEN_GPR_HEADER_BYTES || length > ELDEN_GPR_MAX_PACKET) {
        return false;
    }
    return elden_gpr_crc32(frame, length) == expected_crc;
}

int elden_gpr_dsp_addr(uint64_t phys, uint32_t bytes, uint32_t stream_id, uint64_t *out_dsp_addr)
{
    if (out_dsp_addr == NULL || bytes == 0u) {
        return EldenGprErrBadArg;
    }
    if (stream_id != (uint32_t)ELDEN_DSP_DMA_STREAM_INDEX) {
        return EldenGprErrBadArg;
    }
    if ((phys & (ELDEN_DSP_PAGE_ALIGN_BYTES - 1ull)) != 0ull) {
        return EldenGprErrBadArg;
    }
    if (phys > UINT64_MAX - (uint64_t)bytes) {
        return EldenGprErrBadArg;
    }
    uint64_t end = phys + (uint64_t)bytes;
    if (end > ELDEN_DSP_DMA_LIMIT_4G) {
        return EldenGprErrBadArg;
    }
    if (phys < ELDEN_DSP_MEMORY_AUDIO || end > ELDEN_DSP_MEMORY_AUDIO_END) {
        return EldenGprErrBadArg;
    }
    *out_dsp_addr = ((uint64_t)(stream_id & 0xfu) << 32) | (phys & 0xffffffffull);
    return EldenGprOk;
}

uint32_t elden_gpr_encode(uint8_t *out, uint32_t capacity, const EldenGprPacket *pkt,
                          const void *payload, uint32_t payload_bytes)
{
    if (out == NULL || pkt == NULL) {
        return 0u;
    }
    if (payload_bytes > ELDEN_GPR_MAX_PAYLOAD) {
        return 0u;
    }
    if (payload_bytes > 0u && payload == NULL) {
        return 0u;
    }
    if (pkt->dst_domain == 0u || pkt->dst_domain > ELDEN_GPR_DOMAIN_MAX ||
        pkt->src_domain == 0u || pkt->src_domain > ELDEN_GPR_DOMAIN_MAX) {
        return 0u;
    }
    uint32_t total_size = ELDEN_GPR_HEADER_BYTES + payload_bytes;
    if (total_size > capacity || total_size > ELDEN_GPR_MAX_PACKET) {
        return 0u;
    }
    uint32_t w0 = (ELDEN_GPR_VERSION & 0xfu) |
                  ((ELDEN_GPR_HEADER_WORDS & 0xfu) << 4) |
                  (total_size << 8);
    uint32_t w1 = (pkt->dst_domain & 0xffu) | ((pkt->src_domain & 0xffu) << 8);
    write_le32(out + 0u, w0);
    write_le32(out + 4u, w1);
    write_le32(out + 8u, pkt->src_port);
    write_le32(out + 12u, pkt->dst_port);
    write_le32(out + 16u, pkt->token);
    write_le32(out + 20u, pkt->opcode);
    const uint8_t *src = (const uint8_t *)payload;
    for (uint32_t i = 0u; i < payload_bytes; ++i) {
        out[ELDEN_GPR_HEADER_BYTES + i] = src[i];
    }
    return total_size;
}

int elden_gpr_decode(const uint8_t *in, uint32_t length, EldenGprPacket *out_pkt)
{
    if (in == NULL || out_pkt == NULL) {
        return EldenGprErrNull;
    }
    zero_bytes(out_pkt, sizeof(*out_pkt));
    if (length < ELDEN_GPR_HEADER_BYTES) {
        return EldenGprErrShort;
    }
    uint32_t w0 = read_le32(in + 0u);
    uint32_t w1 = read_le32(in + 4u);
    uint32_t version = w0 & 0xfu;
    uint32_t hdr_bytes = ((w0 >> 4) & 0xfu) * 4u;
    uint32_t total_size = w0 >> 8;
    if (version != ELDEN_GPR_VERSION) {
        return EldenGprErrBadVersion;
    }
    if (hdr_bytes < ELDEN_GPR_HEADER_BYTES) {
        return EldenGprErrBadHeader;
    }
    if (total_size > ELDEN_GPR_MAX_PACKET) {
        return EldenGprErrTooLarge;
    }
    if (total_size < hdr_bytes || total_size > length) {
        return EldenGprErrBadSize;
    }
    uint32_t dst_domain = w1 & 0xffu;
    uint32_t src_domain = (w1 >> 8) & 0xffu;
    if (dst_domain == 0u || dst_domain > ELDEN_GPR_DOMAIN_MAX ||
        src_domain == 0u || src_domain > ELDEN_GPR_DOMAIN_MAX) {
        return EldenGprErrBadDomain;
    }
    out_pkt->version = version;
    out_pkt->header_bytes = hdr_bytes;
    out_pkt->size = total_size;
    out_pkt->dst_domain = dst_domain;
    out_pkt->src_domain = src_domain;
    out_pkt->src_port = read_le32(in + 8u);
    out_pkt->dst_port = read_le32(in + 12u);
    out_pkt->token = read_le32(in + 16u);
    out_pkt->opcode = read_le32(in + 20u);
    out_pkt->payload = in + hdr_bytes;
    out_pkt->payload_bytes = total_size - hdr_bytes;
    return EldenGprOk;
}

int elden_gpr_basic_result(const EldenGprPacket *pkt, uint32_t *out_opcode, uint32_t *out_status)
{
    if (pkt == NULL || out_opcode == NULL || out_status == NULL) {
        return EldenGprErrNull;
    }
    if (pkt->opcode != ELDEN_GPR_OP_BASIC_RESULT || pkt->payload == NULL || pkt->payload_bytes < 8u) {
        return EldenGprErrBadArg;
    }
    *out_opcode = read_le32(pkt->payload + 0u);
    *out_status = read_le32(pkt->payload + 4u);
    return EldenGprOk;
}

uint32_t elden_gpr_build_spf_query(uint8_t *out, uint32_t capacity, uint32_t src_port, uint32_t token)
{
    if (src_port == 0u) {
        return 0u;
    }
    EldenGprPacket pkt;
    zero_bytes(&pkt, sizeof(pkt));
    pkt.dst_domain = ELDEN_GPR_DOMAIN_ADSP;
    pkt.src_domain = ELDEN_GPR_DOMAIN_APPS;
    pkt.src_port = src_port;
    pkt.dst_port = ELDEN_GPR_IID_APM;
    pkt.token = token;
    pkt.opcode = ELDEN_GPR_OP_APM_GET_SPF_STATE;
    return elden_gpr_encode(out, capacity, &pkt, NULL, 0u);
}

uint32_t elden_gpr_build_graph_cmd(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                   uint32_t token, uint32_t opcode, uint32_t subgraph_id)
{
    if (src_port == 0u || subgraph_id == 0u) {
        return 0u;
    }
    if (opcode != ELDEN_GPR_OP_GRAPH_PREPARE &&
        opcode != ELDEN_GPR_OP_GRAPH_START &&
        opcode != ELDEN_GPR_OP_GRAPH_STOP &&
        opcode != ELDEN_GPR_OP_GRAPH_CLOSE) {
        return 0u;
    }
    GprWriter w;
    gpr_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_APM, token, opcode);
    uint32_t cmd = cmd_begin(&w);
    uint32_t at = param_begin(&w, ELDEN_GPR_IID_APM, ELDEN_GPR_PARAM_SG_LIST);
    put_le32(&w, 1u);
    put_le32(&w, subgraph_id);
    param_end_aligned8(&w, at);
    cmd_end(&w, cmd);
    return gpr_finish(&w);
}

uint32_t elden_gpr_build_mem_map(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                 uint32_t token, uint64_t phys_addr, uint32_t bytes, uint32_t stream_id)
{
    if (src_port == 0u || bytes == 0u || bytes > 0xfffff000u) {
        return 0u;
    }
    uint64_t dsp_addr = 0ull;
    if (elden_gpr_dsp_addr(phys_addr, bytes, stream_id, &dsp_addr) != EldenGprOk) {
        return 0u;
    }
    uint32_t aligned_bytes = (bytes + 4095u) & ~4095u;
    GprWriter w;
    gpr_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_APM, token, ELDEN_GPR_OP_MEM_MAP);
    /* Shared 8-byte-aligned 4 KiB pool (3), 1 region, flags=0. */
    put_le16(&w, 3u);
    put_le16(&w, 1u);
    put_le32(&w, 0u);
    put_le32(&w, (uint32_t)(dsp_addr & 0xffffffffull));
    put_le32(&w, (uint32_t)(dsp_addr >> 32));
    put_le32(&w, aligned_bytes);
    pad_to(&w, w.len + ELDEN_GPR_CMD_HEADER_BYTES);
    return gpr_finish(&w);
}

uint32_t elden_gpr_build_mem_unmap(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                   uint32_t token, uint32_t mem_handle)
{
    if (src_port == 0u || mem_handle == 0u) {
        return 0u;
    }
    GprWriter w;
    gpr_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_APM, token, ELDEN_GPR_OP_MEM_UNMAP);
    put_le32(&w, mem_handle);
    pad_to(&w, w.len + ELDEN_GPR_CMD_HEADER_BYTES);
    return gpr_finish(&w);
}

static bool dsp_addr_in_audio_slice(uint64_t dsp_addr, uint32_t bytes)
{
    if (bytes == 0u) {
        return false;
    }
    uint32_t sid = (uint32_t)(dsp_addr >> 32);
    uint64_t pa32 = dsp_addr & 0xffffffffull;
    if (sid != (uint32_t)ELDEN_DSP_DMA_STREAM_INDEX) {
        return false;
    }
    if (pa32 > UINT64_MAX - (uint64_t)bytes) {
        return false;
    }
    uint64_t end = pa32 + (uint64_t)bytes;
    return pa32 >= ELDEN_DSP_MEMORY_AUDIO && end <= ELDEN_DSP_MEMORY_AUDIO_END;
}

uint32_t elden_gpr_build_wr_shmem(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                  uint32_t dst_shmem_iid, uint32_t token,
                                  uint64_t dsp_addr, uint32_t mem_handle, uint32_t bytes)
{
    if (src_port == 0u || dst_shmem_iid == 0u || mem_handle == 0u || !dsp_addr_in_audio_slice(dsp_addr, bytes)) {
        return 0u;
    }
    GprWriter w;
    gpr_begin(&w, out, capacity, src_port, dst_shmem_iid, token, ELDEN_GPR_OP_WR_SHMEM_DATA_V2);
    put_le32(&w, (uint32_t)(dsp_addr & 0xffffffffull));
    put_le32(&w, (uint32_t)(dsp_addr >> 32));
    put_le32(&w, mem_handle);
    put_le32(&w, bytes);
    /* Timestamp (0), flags (0), metadata (0). */
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    return gpr_finish(&w);
}

uint32_t elden_gpr_build_rd_shmem(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                  uint32_t dst_shmem_iid, uint32_t token,
                                  uint64_t dsp_addr, uint32_t mem_handle, uint32_t bytes)
{
    if (src_port == 0u || dst_shmem_iid == 0u || mem_handle == 0u || !dsp_addr_in_audio_slice(dsp_addr, bytes)) {
        return 0u;
    }
    GprWriter w;
    gpr_begin(&w, out, capacity, src_port, dst_shmem_iid, token, ELDEN_GPR_OP_RD_SHMEM_DATA_V2);
    put_le32(&w, (uint32_t)(dsp_addr & 0xffffffffull));
    put_le32(&w, (uint32_t)(dsp_addr >> 32));
    put_le32(&w, mem_handle);
    put_le32(&w, bytes);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    put_le32(&w, 0u);
    return gpr_finish(&w);
}

uint32_t elden_gpr_build_prm_clock(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                   uint32_t token, uint32_t clock_id, uint32_t hz, uint32_t attribute)
{
    if (src_port == 0u || clock_id == 0u || clock_id == ELDEN_PRM_CLK_FORBIDDEN_SEC_TDM) {
        return 0u;
    }
    GprWriter w;
    uint32_t opcode = (hz != 0u) ? ELDEN_GPR_OP_PRM_REQUEST : ELDEN_GPR_OP_PRM_RELEASE;
    gpr_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_PRM, token, opcode);
    uint32_t cmd = cmd_begin(&w);
    uint32_t at = param_begin(&w, ELDEN_GPR_IID_PRM, ELDEN_GPR_PARAM_PRM_CLOCK);
    put_le32(&w, 1u);
    put_le32(&w, clock_id);
    if (hz != 0u) {
        put_le32(&w, hz);
        put_le32(&w, attribute);
        put_le32(&w, 0u); /* default root */
    }
    param_end_exact(&w, at);
    cmd_end(&w, cmd);
    return gpr_finish(&w);
}

uint32_t elden_gpr_build_prm_vote(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                  uint32_t token, uint32_t hw_core_id, bool enable)
{
    if (src_port == 0u || (hw_core_id != ELDEN_PRM_HW_CORE_MACRO && hw_core_id != ELDEN_PRM_HW_CORE_DCODEC)) {
        return 0u;
    }
    GprWriter w;
    uint32_t opcode = enable ? ELDEN_GPR_OP_PRM_REQUEST : ELDEN_GPR_OP_PRM_RELEASE;
    gpr_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_PRM, token, opcode);
    uint32_t cmd = cmd_begin(&w);
    uint32_t at = param_begin(&w, ELDEN_GPR_IID_PRM, ELDEN_GPR_PARAM_PRM_HW_CORE);
    put_le32(&w, hw_core_id);
    param_end_exact(&w, at);
    cmd_end(&w, cmd);
    return gpr_finish(&w);
}

uint32_t elden_gpr_build_i2s_sink_cfg(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                      uint32_t token, uint32_t i2s_iid, const EldenGprI2sSinkCfg *cfg)
{
    if (src_port == 0u || i2s_iid == 0u || cfg == NULL) {
        return 0u;
    }
    /* Enforce TB322FC SECONDARY_MI2S_RX 48 kHz / 16-bit / Stereo contract. */
    if (cfg->lpaif_type != 0u || cfg->intf_idx != 1u || cfg->sd_line != 2u || cfg->ws_src != 1u) {
        return 0u;
    }
    if (cfg->sample_rate != 48000u || cfg->bit_width != 16u || cfg->channels != 2u) {
        return 0u;
    }
    GprWriter w;
    gpr_begin(&w, out, capacity, src_port, ELDEN_GPR_IID_APM, token, ELDEN_GPR_OP_SET_CFG);
    uint32_t cmd = cmd_begin(&w);

    uint32_t at = param_begin(&w, i2s_iid, ELDEN_GPR_PARAM_I2S_INTF);
    put_le32(&w, cfg->lpaif_type);
    put_le32(&w, cfg->intf_idx);
    put_le16(&w, cfg->sd_line);
    put_le16(&w, cfg->ws_src);
    param_end_aligned8(&w, at);

    at = param_begin(&w, i2s_iid, ELDEN_GPR_PARAM_HW_EP_MF);
    put_le32(&w, cfg->sample_rate);
    put_le16(&w, cfg->bit_width);
    put_le16(&w, cfg->channels);
    put_le32(&w, ELDEN_GPR_DATA_FMT_FIXED);
    param_end_aligned8(&w, at);

    at = param_begin(&w, i2s_iid, ELDEN_GPR_PARAM_FRAME_SIZE_FACTOR);
    put_le32(&w, 1u);
    param_end_aligned8(&w, at);

    cmd_end(&w, cmd);
    return gpr_finish(&w);
}

int elden_gpr_parse_response(const uint8_t *in, uint32_t length, EldenGprResponse *out_rsp)
{
    if (out_rsp == NULL) {
        return EldenGprRspBad;
    }
    zero_bytes(out_rsp, sizeof(*out_rsp));
    out_rsp->kind = EldenGprRspBad;

    EldenGprPacket pkt;
    if (elden_gpr_decode(in, length, &pkt) != EldenGprOk) {
        return EldenGprRspBad;
    }
    out_rsp->opcode = pkt.opcode;
    out_rsp->token = pkt.token;
    out_rsp->src_port = pkt.src_port;
    out_rsp->dst_port = pkt.dst_port;
    out_rsp->src_domain = pkt.src_domain;
    out_rsp->dst_domain = pkt.dst_domain;
    out_rsp->payload_bytes = pkt.payload_bytes;

    const uint8_t *d = pkt.payload;
    switch (pkt.opcode) {
    case ELDEN_GPR_OP_BASIC_RESULT:
        if (pkt.payload_bytes < 8u) {
            return EldenGprRspBad;
        }
        out_rsp->result_opcode = read_le32(d + 0u);
        out_rsp->status = read_le32(d + 4u);
        out_rsp->kind = EldenGprRspBasicResult;
        return EldenGprRspBasicResult;

    case ELDEN_GPR_OP_APM_SPF_STATE:
        if (pkt.payload_bytes < 4u) {
            return EldenGprRspBad;
        }
        out_rsp->status = read_le32(d + 0u);
        out_rsp->kind = EldenGprRspSpfState;
        return EldenGprRspSpfState;

    case ELDEN_GPR_OP_MEM_MAP_DONE:
        if (pkt.payload_bytes < 4u) {
            return EldenGprRspBad;
        }
        out_rsp->handle = read_le32(d + 0u);
        out_rsp->kind = EldenGprRspMemMapDone;
        return EldenGprRspMemMapDone;

    case ELDEN_GPR_OP_RSP_GET_CFG:
        if (pkt.payload_bytes < 4u) {
            return EldenGprRspBad;
        }
        out_rsp->status = read_le32(d + 0u);
        out_rsp->kind = EldenGprRspGetCfgDone;
        return EldenGprRspGetCfgDone;

    case ELDEN_GPR_OP_PRM_REQUEST_DONE:
    case ELDEN_GPR_OP_PRM_RELEASE_DONE:
        if (pkt.payload_bytes < 4u) {
            return EldenGprRspBad;
        }
        out_rsp->status = read_le32(d + (pkt.payload_bytes >= 8u ? 4u : 0u));
        out_rsp->kind = EldenGprRspPrmDone;
        return EldenGprRspPrmDone;

    case ELDEN_GPR_OP_WR_SHMEM_DONE_V2:
        if (pkt.payload_bytes < 16u) {
            return EldenGprRspBad;
        }
        out_rsp->address = (uint64_t)read_le32(d + 0u) | ((uint64_t)read_le32(d + 4u) << 32);
        out_rsp->handle = read_le32(d + 8u);
        out_rsp->status = read_le32(d + 12u);
        out_rsp->kind = EldenGprRspWriteDone;
        return EldenGprRspWriteDone;

    case ELDEN_GPR_OP_RD_SHMEM_DONE_V2:
        /* SPF RD_SH_MEM_EP V2: 56 bytes (14 words), timestamp at +20 (no offset word). */
        if (pkt.payload_bytes < ELDEN_GPR_RD_DONE_V2_BYTES) {
            return EldenGprRspBad;
        }
        out_rsp->status = read_le32(d + 0u);
        out_rsp->address = (uint64_t)read_le32(d + 4u) | ((uint64_t)read_le32(d + 8u) << 32);
        out_rsp->handle = read_le32(d + 12u);
        out_rsp->data_bytes = read_le32(d + 16u);
        out_rsp->timestamp = (uint64_t)read_le32(d + 20u) | ((uint64_t)read_le32(d + 24u) << 32);
        out_rsp->flags = read_le32(d + 28u);
        out_rsp->num_frames = read_le32(d + 32u);
        out_rsp->md_status = read_le32(d + 36u);
        out_rsp->md_address = (uint64_t)read_le32(d + 40u) | ((uint64_t)read_le32(d + 44u) << 32);
        out_rsp->md_handle = read_le32(d + 48u);
        out_rsp->md_bytes = read_le32(d + 52u);
        out_rsp->kind = EldenGprRspReadDone;
        return EldenGprRspReadDone;

    default:
        out_rsp->kind = EldenGprRspUnknown;
        return EldenGprRspUnknown;
    }
}

bool elden_gpr_response_is_ok(const EldenGprResponse *rsp, uint32_t expected_token)
{
    if (rsp == NULL || rsp->kind <= 0 || rsp->token != expected_token) {
        return false;
    }
    switch (rsp->kind) {
    case EldenGprRspBasicResult:
    case EldenGprRspPrmDone:
    case EldenGprRspGetCfgDone:
    case EldenGprRspWriteDone:
    case EldenGprRspReadDone:
        return rsp->status == 0u;
    case EldenGprRspSpfState:
        return rsp->status == 1u;
    case EldenGprRspMemMapDone:
        return rsp->handle != 0u;
    default:
        return false;
    }
}

void elden_gpr_spf_init(EldenGprSpfProbe *probe, uint32_t src_port, uint32_t max_queries)
{
    if (probe == NULL) {
        return;
    }
    zero_bytes(probe, sizeof(*probe));
    probe->port = src_port;
    probe->max_queries = max_queries;
    probe->state = EldenSpfStateIdle;
}

uint32_t elden_gpr_spf_next(EldenGprSpfProbe *probe, uint8_t out[ELDEN_GPR_HEADER_BYTES])
{
    if (probe == NULL || out == NULL) {
        return 0u;
    }
    if (probe->state != EldenSpfStateIdle || probe->queries >= probe->max_queries || probe->port == 0u) {
        return 0u;
    }
    uint32_t next_token = probe->token + 1u;
    uint32_t n = elden_gpr_build_spf_query(out, ELDEN_GPR_HEADER_BYTES, probe->port, next_token);
    if (n == 0u) {
        return 0u;
    }
    probe->token = next_token;
    probe->queries++;
    probe->state = EldenSpfStateWaiting;
    return n;
}

static int spf_retry_or_stop(EldenGprSpfProbe *probe)
{
    if (probe->queries >= probe->max_queries) {
        probe->state = EldenSpfStateGaveUp;
        return EldenSpfEvDone;
    }
    probe->state = EldenSpfStateIdle;
    return EldenSpfEvNotReady;
}

int elden_gpr_spf_receive(EldenGprSpfProbe *probe, const uint8_t *data, uint32_t length)
{
    if (probe == NULL) {
        return EldenSpfEvIgnored;
    }
    EldenGprPacket pkt;
    if (elden_gpr_decode(data, length, &pkt) != EldenGprOk ||
        pkt.dst_port != probe->port ||
        pkt.src_domain != ELDEN_GPR_DOMAIN_ADSP) {
        probe->ignored++;
        return EldenSpfEvIgnored;
    }
    probe->last_opcode = pkt.opcode;
    if (probe->state != EldenSpfStateWaiting || pkt.token != probe->token) {
        probe->ignored++;
        return EldenSpfEvIgnored;
    }
    if (pkt.opcode == ELDEN_GPR_OP_APM_SPF_STATE && pkt.payload_bytes >= 4u) {
        probe->answers++;
        probe->last_status = read_le32(pkt.payload);
        if (probe->last_status == 1u) {
            probe->state = EldenSpfStateReady;
            return EldenSpfEvReady;
        }
        return spf_retry_or_stop(probe);
    }
    uint32_t res_op = 0u, res_st = 0u;
    if (elden_gpr_basic_result(&pkt, &res_op, &res_st) == EldenGprOk &&
        res_op == ELDEN_GPR_OP_APM_GET_SPF_STATE) {
        probe->errors++;
        probe->last_status = res_st;
        (void)spf_retry_or_stop(probe);
        return EldenSpfEvError;
    }
    probe->ignored++;
    return EldenSpfEvIgnored;
}

int elden_gpr_spf_timeout(EldenGprSpfProbe *probe)
{
    if (probe == NULL || probe->state != EldenSpfStateWaiting) {
        return EldenSpfEvIgnored;
    }
    probe->timeouts++;
    return (spf_retry_or_stop(probe) == EldenSpfEvDone) ? EldenSpfEvDone : EldenSpfEvIgnored;
}

void elden_gpr_inbox_init(EldenGprInbox *inbox)
{
    if (inbox == NULL) {
        return;
    }
    zero_bytes(inbox, sizeof(*inbox));
}

int elden_gpr_inbox_put(EldenGprInbox *inbox, const uint8_t *data, uint32_t length)
{
    if (inbox == NULL || data == NULL || length == 0u) {
        return EldenGprErrBadArg;
    }
    if (length > ELDEN_GPR_MAX_PACKET) {
        inbox->too_long++;
        return EldenGprErrTooLarge;
    }
    uint32_t next_head = (inbox->head + 1u) % ELDEN_GPR_INBOX_SLOTS;
    if (next_head == inbox->tail) {
        inbox->dropped++;
        return EldenGprErrBadSize;
    }
    for (uint32_t i = 0u; i < length; ++i) {
        inbox->slots[inbox->head][i] = data[i];
    }
    inbox->lengths[inbox->head] = length;
    inbox->head = next_head;
    return EldenGprOk;
}

uint32_t elden_gpr_inbox_get(EldenGprInbox *inbox, uint8_t *out, uint32_t capacity)
{
    if (inbox == NULL || out == NULL || inbox->head == inbox->tail) {
        return 0u;
    }
    uint32_t len = inbox->lengths[inbox->tail];
    if (len > capacity) {
        return 0u;
    }
    for (uint32_t i = 0u; i < len; ++i) {
        out[i] = inbox->slots[inbox->tail][i];
    }
    inbox->tail = (inbox->tail + 1u) % ELDEN_GPR_INBOX_SLOTS;
    inbox->taken++;
    return len;
}
