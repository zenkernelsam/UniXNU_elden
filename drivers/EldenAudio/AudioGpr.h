/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) ADSP AudioReach Stage 3:
 * Pure-Scalar GPRv2 / GLINK ("adsp_apps") Packet Codec & Command Builders.
 *
 * Scope & Hardware Safety Law:
 *   - Pure memory-frame serialization, deserialization, bounds checking, and
 *     response status verification only (0 MMIO, 0 I2C, 0 dynamic allocation).
 *   - Pure scalar ARM64 C11 (-ffreestanding -mgeneral-regs-only, 0 FP/SIMD,
 *     0 __DATA,__mod_init_func).
 *   - Low-4GiB CDSP audio carveout enforced: 0x9da00000..0x9ea00000 (16 MiB)
 *     with SMMU bypass stream index 1 in bits [63:32] (Wave 36-r3 CB0 bypass).
 *   - Targets Elden SECONDARY_MI2S_RX (I2S Sink 0x0700100A, 48 kHz/16-bit/2ch),
 *     NOT xiaomipad8pro TDM endpoints.
 */
#ifndef ELDEN_AUDIO_GPR_H
#define ELDEN_AUDIO_GPR_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* GPRv2 wire header & GLINK "adsp_apps" intent bounds. */
#define ELDEN_GPR_HEADER_BYTES             24u
#define ELDEN_GPR_HEADER_WORDS             6u
#define ELDEN_GPR_VERSION                  0u
#define ELDEN_GPR_MAX_PACKET               512u
#define ELDEN_GPR_MAX_PAYLOAD              (ELDEN_GPR_MAX_PACKET - ELDEN_GPR_HEADER_BYTES)

/* GPR domains (SM8550/SM8750 hardware-verified wire values). */
#define ELDEN_GPR_DOMAIN_MODEM             1u
#define ELDEN_GPR_DOMAIN_ADSP              2u
#define ELDEN_GPR_DOMAIN_APPS              3u
#define ELDEN_GPR_DOMAIN_MAX               15u

/* Static DSP service instance IDs (destination ports). */
#define ELDEN_GPR_IID_APM                  1u
#define ELDEN_GPR_IID_PRM                  2u

/* Application GPR source port sets (Set 0 is SM8750 default). */
enum {
    EldenGprPortSetSm8750 = 0,
    EldenGprPortSetSheng  = 1,
    EldenGprPortSetSun    = 2,
    ELDEN_GPR_PORT_SET_COUNT = 3
};

typedef struct {
    uint32_t apm_port;
    uint32_t prm_port;
    uint32_t data_port;
} EldenGprPortSet;

/* Core GPR / APM / PRM / SHMEM opcodes. */
#define ELDEN_GPR_OP_BASIC_RESULT          0x02001005u
#define ELDEN_GPR_OP_APM_GET_SPF_STATE     0x01001021u
#define ELDEN_GPR_OP_APM_SPF_STATE         0x02001007u

#define ELDEN_GPR_OP_GRAPH_OPEN            0x01001000u
#define ELDEN_GPR_OP_GRAPH_PREPARE         0x01001001u
#define ELDEN_GPR_OP_GRAPH_START           0x01001002u
#define ELDEN_GPR_OP_GRAPH_STOP            0x01001003u
#define ELDEN_GPR_OP_GRAPH_CLOSE           0x01001004u
#define ELDEN_GPR_OP_SET_CFG               0x01001006u
#define ELDEN_GPR_OP_GET_CFG               0x01001007u
#define ELDEN_GPR_OP_RSP_GET_CFG           0x02001000u

#define ELDEN_GPR_OP_MEM_MAP               0x0100100Cu
#define ELDEN_GPR_OP_MEM_UNMAP             0x0100100Du
#define ELDEN_GPR_OP_MEM_MAP_DONE          0x02001001u

#define ELDEN_GPR_OP_WR_SHMEM_DATA_V2      0x0400100Au
#define ELDEN_GPR_OP_WR_SHMEM_DONE_V2      0x05001004u
#define ELDEN_GPR_OP_RD_SHMEM_DATA_V2      0x0400100Bu
#define ELDEN_GPR_OP_RD_SHMEM_DONE_V2      0x05001005u
#define ELDEN_GPR_OP_EOS_RENDERED          0x05001001u
#define ELDEN_GPR_RD_DONE_V2_BYTES         56u

#define ELDEN_GPR_OP_PRM_REQUEST           0x0100100Fu
#define ELDEN_GPR_OP_PRM_RELEASE           0x01001010u
#define ELDEN_GPR_OP_PRM_REQUEST_DONE      0x02001002u
#define ELDEN_GPR_OP_PRM_RELEASE_DONE      0x02001003u

/* AudioReach parameter & module constants shared with GPR builders. */
#define ELDEN_GPR_PARAM_SG_LIST            0x08001005u
#define ELDEN_GPR_PARAM_HW_EP_MF           0x08001017u
#define ELDEN_GPR_PARAM_FRAME_SIZE_FACTOR  0x08001018u
#define ELDEN_GPR_PARAM_I2S_INTF           0x08001019u
#define ELDEN_GPR_PARAM_PRM_CLOCK          0x0800102Cu
#define ELDEN_GPR_PARAM_PRM_HW_CORE        0x08001032u

/* PRM clock & hardware core IDs for TB322FC SECONDARY_MI2S_RX. */
#define ELDEN_PRM_CLK_SEC_MI2S_IBIT        0x00000102u
#define ELDEN_PRM_CLK_TX_CORE_MCLK         0x0000030Cu
#define ELDEN_PRM_CLK_ATTR_COUPLE_NO       1u
#define ELDEN_PRM_HW_CORE_MACRO            1u
#define ELDEN_PRM_HW_CORE_DCODEC           2u

/* Forbidden xiaomipad8pro TDM clock ID (rejected by Elden guardrails). */
#define ELDEN_PRM_CLK_FORBIDDEN_SEC_TDM    0x00000202u

/* Low-4GiB CDSP Audio Carveout contract (mirrors EldenDspMemory.h). */
#ifndef ELDEN_DSP_MEMORY_AUDIO
#define ELDEN_DSP_MEMORY_AUDIO             0x9da00000ull
#define ELDEN_DSP_MEMORY_AUDIO_BYTES       0x01000000ull
#define ELDEN_DSP_MEMORY_AUDIO_END         (ELDEN_DSP_MEMORY_AUDIO + ELDEN_DSP_MEMORY_AUDIO_BYTES)
#define ELDEN_DSP_PAGE_ALIGN_BYTES         0x00004000ull
#define ELDEN_DSP_DMA_LIMIT_4G             0x100000000ull
#define ELDEN_DSP_DMA_STREAM_INDEX         1ull
#endif

/* Decode / encode error codes. */
enum {
    EldenGprOk            = 0,
    EldenGprErrNull       = -1,
    EldenGprErrShort      = -2,
    EldenGprErrBadVersion = -3,
    EldenGprErrBadHeader  = -4,
    EldenGprErrBadSize    = -5,
    EldenGprErrTooLarge   = -6,
    EldenGprErrBadDomain  = -7,
    EldenGprErrBadArg     = -8
};

typedef struct {
    uint32_t       version;
    uint32_t       header_bytes;
    uint32_t       size;
    uint32_t       dst_domain;
    uint32_t       src_domain;
    uint32_t       src_port;
    uint32_t       dst_port;
    uint32_t       token;
    uint32_t       opcode;
    const uint8_t *payload;
    uint32_t       payload_bytes;
} EldenGprPacket;

/* Parsed response classification. */
enum {
    EldenGprRspBad         = -1,
    EldenGprRspUnknown     = 0,
    EldenGprRspBasicResult = 1,
    EldenGprRspSpfState    = 2,
    EldenGprRspMemMapDone  = 3,
    EldenGprRspWriteDone   = 4,
    EldenGprRspReadDone    = 5,
    EldenGprRspPrmDone     = 6,
    EldenGprRspGetCfgDone  = 7
};

typedef struct {
    int      kind;
    uint32_t opcode;
    uint32_t token;
    uint32_t src_port;
    uint32_t dst_port;
    uint32_t src_domain;
    uint32_t dst_domain;
    uint32_t result_opcode;
    uint32_t status;
    uint32_t handle;
    uint64_t address;
    uint32_t data_bytes;
    uint64_t timestamp;
    uint32_t flags;
    uint32_t num_frames;
    uint32_t md_status;
    uint64_t md_address;
    uint32_t md_handle;
    uint32_t md_bytes;
    uint32_t payload_bytes;
} EldenGprResponse;

/* SPF readiness probe state machine. */
enum {
    EldenSpfStateIdle    = 0,
    EldenSpfStateWaiting = 1,
    EldenSpfStateReady   = 2,
    EldenSpfStateGaveUp  = 3
};

enum {
    EldenSpfEvIgnored  = 0,
    EldenSpfEvNotReady = 1,
    EldenSpfEvReady    = 2,
    EldenSpfEvError    = 3,
    EldenSpfEvDone     = 4
};

typedef struct {
    uint32_t port;
    uint32_t token;
    uint32_t state;
    uint32_t queries;
    uint32_t max_queries;
    uint32_t answers;
    uint32_t errors;
    uint32_t timeouts;
    uint32_t ignored;
    uint32_t last_status;
    uint32_t last_opcode;
} EldenGprSpfProbe;

/* Bounded single-producer/single-consumer RX packet inbox (no allocation). */
#define ELDEN_GPR_INBOX_SLOTS 16u

typedef struct {
    uint8_t  slots[ELDEN_GPR_INBOX_SLOTS][ELDEN_GPR_MAX_PACKET];
    uint32_t lengths[ELDEN_GPR_INBOX_SLOTS];
    uint32_t head;
    uint32_t tail;
    uint32_t dropped;
    uint32_t too_long;
    uint32_t taken;
} EldenGprInbox;

/* I2S Sink interface configuration parameters (SECONDARY_MI2S_RX). */
typedef struct {
    uint32_t lpaif_type;  /* 0 = LPAIF */
    uint32_t intf_idx;    /* 1 = Secondary MI2S */
    uint16_t sd_line;     /* 2 = SD1 (gpio124) */
    uint16_t ws_src;      /* 1 = Internal WS (SoC master) */
    uint32_t sample_rate; /* 48000 Hz */
    uint16_t bit_width;   /* 16 bit */
    uint16_t channels;    /* 2 stereo */
} EldenGprI2sSinkCfg;

/* Port-set lookup (returns NULL if set_id is out of range). */
const EldenGprPortSet *elden_gpr_port_set(int set_id);

/* Pure-scalar IEEE 802.3 CRC32 (poly 0xEDB88320) for frame integrity checks. */
uint32_t elden_gpr_crc32(const uint8_t *data, uint32_t length);
bool     elden_gpr_frame_verify_crc32(const uint8_t *frame, uint32_t length, uint32_t expected_crc);

/* Validate & encode 32-bit CDSP audio carveout PA with SMMU stream index 1. */
int elden_gpr_dsp_addr(uint64_t phys, uint32_t bytes, uint32_t stream_id, uint64_t *out_dsp_addr);

/* Core GPRv2 24-byte header encode & decode. */
uint32_t elden_gpr_encode(uint8_t *out, uint32_t capacity, const EldenGprPacket *pkt,
                          const void *payload, uint32_t payload_bytes);
int      elden_gpr_decode(const uint8_t *in, uint32_t length, EldenGprPacket *out_pkt);
int      elden_gpr_basic_result(const EldenGprPacket *pkt, uint32_t *out_opcode, uint32_t *out_status);

/* APM / PRM / SHMEM / I2S_SINK command builders (return packet bytes, or 0 on error). */
uint32_t elden_gpr_build_spf_query(uint8_t *out, uint32_t capacity, uint32_t src_port, uint32_t token);
uint32_t elden_gpr_build_graph_cmd(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                   uint32_t token, uint32_t opcode, uint32_t subgraph_id);
uint32_t elden_gpr_build_mem_map(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                 uint32_t token, uint64_t phys_addr, uint32_t bytes, uint32_t stream_id);
uint32_t elden_gpr_build_mem_unmap(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                   uint32_t token, uint32_t mem_handle);
uint32_t elden_gpr_build_wr_shmem(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                  uint32_t dst_shmem_iid, uint32_t token,
                                  uint64_t dsp_addr, uint32_t mem_handle, uint32_t bytes);
uint32_t elden_gpr_build_rd_shmem(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                  uint32_t dst_shmem_iid, uint32_t token,
                                  uint64_t dsp_addr, uint32_t mem_handle, uint32_t bytes);
uint32_t elden_gpr_build_prm_clock(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                   uint32_t token, uint32_t clock_id, uint32_t hz, uint32_t attribute);
uint32_t elden_gpr_build_prm_vote(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                  uint32_t token, uint32_t hw_core_id, bool enable);
uint32_t elden_gpr_build_i2s_sink_cfg(uint8_t *out, uint32_t capacity, uint32_t src_port,
                                      uint32_t token, uint32_t i2s_iid, const EldenGprI2sSinkCfg *cfg);

/* Response parser & status validator. */
int  elden_gpr_parse_response(const uint8_t *in, uint32_t length, EldenGprResponse *out_rsp);
bool elden_gpr_response_is_ok(const EldenGprResponse *rsp, uint32_t expected_token);

/* SPF probe helpers. */
void     elden_gpr_spf_init(EldenGprSpfProbe *probe, uint32_t src_port, uint32_t max_queries);
uint32_t elden_gpr_spf_next(EldenGprSpfProbe *probe, uint8_t out[ELDEN_GPR_HEADER_BYTES]);
int      elden_gpr_spf_receive(EldenGprSpfProbe *probe, const uint8_t *data, uint32_t length);
int      elden_gpr_spf_timeout(EldenGprSpfProbe *probe);

/* Bounded RX inbox helpers. */
void     elden_gpr_inbox_init(EldenGprInbox *inbox);
int      elden_gpr_inbox_put(EldenGprInbox *inbox, const uint8_t *data, uint32_t length);
uint32_t elden_gpr_inbox_get(EldenGprInbox *inbox, uint8_t *out, uint32_t capacity);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AUDIO_GPR_H */
