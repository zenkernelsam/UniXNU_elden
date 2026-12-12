/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host C11 unit test suite for Wave 40 Patch #03:
 *   - AudioGpr.{h,c} (GPRv2 codec, endianness, CRC32, bounds, APM/PRM/SHMEM/I2S)
 *   - AudioReachTopology.{h,c} (Elden SECONDARY_MI2S_RX 0x0700100A, 0x9da00000
 *     CDSP carveout, -30 dB & audio_out=0 hard lock, 0 AW88461 I2C, haptics [0,0])
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "AudioGpr.h"
#include "AudioReachTopology.h"
#include "EldenAudioSafetyGate.h"

static unsigned g_checks = 0u;
static unsigned g_failures = 0u;

#define CHECK(cond) do { \
    g_checks++; \
    if (!(cond)) { \
        g_failures++; \
        fprintf(stderr, "FAIL [%s:%d]: %s\n", __FILE__, __LINE__, #cond); \
    } \
} while (0)

static uint32_t rd_le32(const uint8_t *p)
{
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static uint16_t rd_le16(const uint8_t *p)
{
    return (uint16_t)((uint32_t)p[0] | ((uint32_t)p[1] << 8));
}

static void wr_le32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
    p[2] = (uint8_t)((v >> 16) & 0xffu);
    p[3] = (uint8_t)((v >> 24) & 0xffu);
}

/* Search for a 32-bit little-endian word pattern inside a byte slice. */
static int find_le32_seq(const uint8_t *buf, uint32_t len, const uint32_t *seq, uint32_t count)
{
    if (count == 0u || len < count * 4u) {
        return -1;
    }
    for (uint32_t off = 0u; off + count * 4u <= len; off += 4u) {
        int match = 1;
        for (uint32_t i = 0u; i < count; ++i) {
            if (rd_le32(buf + off + i * 4u) != seq[i]) {
                match = 0;
                break;
            }
        }
        if (match) {
            return (int)off;
        }
    }
    return -1;
}

static void test_gpr_endianness_and_roundtrip(void)
{
    uint8_t buf[ELDEN_GPR_MAX_PACKET];
    const uint8_t payload[8] = { 0x11u, 0x22u, 0x33u, 0x44u, 0xaau, 0xbbu, 0xccu, 0xddu };
    EldenGprPacket in_pkt;
    memset(&in_pkt, 0, sizeof(in_pkt));
    in_pkt.dst_domain = ELDEN_GPR_DOMAIN_ADSP;
    in_pkt.src_domain = ELDEN_GPR_DOMAIN_APPS;
    in_pkt.src_port   = 0x10000000u;
    in_pkt.dst_port   = ELDEN_AR_IID_PLAY_SHMEM;
    in_pkt.token      = 0x12345678u;
    in_pkt.opcode     = ELDEN_GPR_OP_WR_SHMEM_DATA_V2;

    uint32_t n = elden_gpr_encode(buf, sizeof(buf), &in_pkt, payload, (uint32_t)sizeof(payload));
    CHECK(n == 32u);

    /* Verify exact little-endian wire layout. */
    CHECK(buf[0] == 0x60u); /* version=0 (3:0), hdr_words=6 (7:4) */
    CHECK(buf[1] == 0x20u && buf[2] == 0x00u && buf[3] == 0x00u); /* size=32 in bits 31:8 */
    CHECK(buf[4] == ELDEN_GPR_DOMAIN_ADSP);
    CHECK(buf[5] == ELDEN_GPR_DOMAIN_APPS);
    CHECK(buf[6] == 0x00u && buf[7] == 0x00u);
    CHECK(rd_le32(buf + 8u)  == 0x10000000u);
    CHECK(rd_le32(buf + 12u) == ELDEN_AR_IID_PLAY_SHMEM);
    CHECK(rd_le32(buf + 16u) == 0x12345678u);
    CHECK(rd_le32(buf + 20u) == ELDEN_GPR_OP_WR_SHMEM_DATA_V2);
    CHECK(memcmp(buf + 24u, payload, sizeof(payload)) == 0);

    EldenGprPacket dec;
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk);
    CHECK(dec.version == ELDEN_GPR_VERSION);
    CHECK(dec.header_bytes == ELDEN_GPR_HEADER_BYTES);
    CHECK(dec.size == 32u);
    CHECK(dec.dst_domain == ELDEN_GPR_DOMAIN_ADSP);
    CHECK(dec.src_domain == ELDEN_GPR_DOMAIN_APPS);
    CHECK(dec.src_port == 0x10000000u);
    CHECK(dec.dst_port == ELDEN_AR_IID_PLAY_SHMEM);
    CHECK(dec.token == 0x12345678u);
    CHECK(dec.opcode == ELDEN_GPR_OP_WR_SHMEM_DATA_V2);
    CHECK(dec.payload_bytes == 8u);
    CHECK(memcmp(dec.payload, payload, 8u) == 0);

    /* Port-set lookup sanity. */
    const EldenGprPortSet *ps0 = elden_gpr_port_set(EldenGprPortSetSm8750);
    const EldenGprPortSet *ps1 = elden_gpr_port_set(EldenGprPortSetSheng);
    const EldenGprPortSet *ps2 = elden_gpr_port_set(EldenGprPortSetSun);
    CHECK(ps0 != NULL && ps0->apm_port == 1u && ps0->prm_port == 2u && ps0->data_port == 0x10000000u);
    CHECK(ps1 != NULL && ps1->apm_port == 0x2001u && ps1->prm_port == 2u);
    CHECK(ps2 != NULL && ps2->apm_port == 3u && ps2->prm_port == 7u);
    CHECK(elden_gpr_port_set(-1) == NULL);
    CHECK(elden_gpr_port_set(ELDEN_GPR_PORT_SET_COUNT) == NULL);
}

static void test_gpr_crc32_and_bounds(void)
{
    /* Standard IEEE 802.3 CRC32 test vector: "123456789" -> 0xCBF43926. */
    const uint8_t vec[9] = { '1','2','3','4','5','6','7','8','9' };
    CHECK(elden_gpr_crc32(vec, 9u) == 0xcbf43926u);

    uint8_t frame[ELDEN_GPR_MAX_PACKET];
    uint32_t n = elden_gpr_build_spf_query(frame, sizeof(frame), 1u, 42u);
    CHECK(n == ELDEN_GPR_HEADER_BYTES);
    uint32_t crc = elden_gpr_crc32(frame, n);
    CHECK(elden_gpr_frame_verify_crc32(frame, n, crc));

    /* Single-bit corruption MUST fail CRC check. */
    frame[17] ^= 0x01u;
    CHECK(!elden_gpr_frame_verify_crc32(frame, n, crc));
    frame[17] ^= 0x01u;
    CHECK(elden_gpr_frame_verify_crc32(frame, n, crc));
    CHECK(!elden_gpr_frame_verify_crc32(frame, 10u, crc));
    CHECK(!elden_gpr_frame_verify_crc32(NULL, n, crc));

    /* Bounds & malformed header rejections. */
    EldenGprPacket pkt;
    CHECK(elden_gpr_decode(NULL, 24u, &pkt) == EldenGprErrNull);
    CHECK(elden_gpr_decode(frame, 24u, NULL) == EldenGprErrNull);
    CHECK(elden_gpr_decode(frame, 23u, &pkt) == EldenGprErrShort);

    /* Bad version. */
    uint8_t bad[64];
    memcpy(bad, frame, n);
    bad[0] = (uint8_t)((bad[0] & 0xf0u) | 1u);
    CHECK(elden_gpr_decode(bad, n, &pkt) == EldenGprErrBadVersion);

    /* Header words < 6 (e.g. 5 words = 20 B). */
    memcpy(bad, frame, n);
    bad[0] = (uint8_t)(5u << 4);
    CHECK(elden_gpr_decode(bad, n, &pkt) == EldenGprErrBadHeader);

    /* Declared size > received length. */
    memcpy(bad, frame, n);
    wr_le32(bad, (6u << 4) | (64u << 8));
    CHECK(elden_gpr_decode(bad, 24u, &pkt) == EldenGprErrBadSize);

    /* Declared size < header_bytes. */
    memcpy(bad, frame, n);
    wr_le32(bad, (6u << 4) | (16u << 8));
    CHECK(elden_gpr_decode(bad, 24u, &pkt) == EldenGprErrBadSize);

    /* Declared size > ELDEN_GPR_MAX_PACKET (512). */
    memcpy(bad, frame, n);
    wr_le32(bad, (6u << 4) | (520u << 8));
    CHECK(elden_gpr_decode(bad, sizeof(bad), &pkt) == EldenGprErrTooLarge);

    /* Invalid domain 0 or > 15. */
    memcpy(bad, frame, n);
    bad[4] = 0u;
    CHECK(elden_gpr_decode(bad, n, &pkt) == EldenGprErrBadDomain);
    bad[4] = 16u;
    CHECK(elden_gpr_decode(bad, n, &pkt) == EldenGprErrBadDomain);

    /* Encode boundary rejections. */
    EldenGprPacket good;
    memset(&good, 0, sizeof(good));
    good.dst_domain = ELDEN_GPR_DOMAIN_ADSP;
    good.src_domain = ELDEN_GPR_DOMAIN_APPS;
    good.src_port = 1u;
    good.dst_port = 1u;
    uint8_t big_payload[ELDEN_GPR_MAX_PACKET];
    memset(big_payload, 0x55, sizeof(big_payload));
    CHECK(elden_gpr_encode(frame, 20u, &good, NULL, 0u) == 0u);
    CHECK(elden_gpr_encode(frame, sizeof(frame), &good, big_payload, ELDEN_GPR_MAX_PAYLOAD + 1u) == 0u);
    CHECK(elden_gpr_encode(frame, sizeof(frame), &good, NULL, 4u) == 0u);
    CHECK(elden_gpr_encode(frame, sizeof(frame), &good, big_payload, ELDEN_GPR_MAX_PAYLOAD) == ELDEN_GPR_MAX_PACKET);
}

static void test_gpr_commands_and_responses(void)
{
    uint8_t buf[ELDEN_GPR_MAX_PACKET];
    EldenGprPacket dec;
    EldenGprResponse rsp;

    /* 1. MEM_MAP + MEM_UNMAP with 0x9da00000 CDSP carveout + SID=1. */
    uint32_t n = elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 100u, 0x9da00000ull, 65536u, 1u);
    CHECK(n == 24u + 20u + 16u);
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk);
    CHECK(dec.opcode == ELDEN_GPR_OP_MEM_MAP);
    CHECK(rd_le32(dec.payload + 8u)  == 0x9da00000u);
    CHECK(rd_le32(dec.payload + 12u) == 1u); /* SID=1 in bits [63:32] */
    CHECK(rd_le32(dec.payload + 16u) == 65536u);

    /* Reject carveout violations: sensors slice (0x9d200000), >4GiB, unaligned, SID!=1. */
    CHECK(elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 101u, 0x9d200000ull, 65536u, 1u) == 0u);
    CHECK(elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 102u, 0x100000000ull, 65536u, 1u) == 0u);
    CHECK(elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 103u, 0x9da01000ull, 65536u, 1u) == 0u);
    CHECK(elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 104u, 0x9da00000ull, 65536u, 0u) == 0u);
    CHECK(elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 105u, 0x9da00000ull, 65536u, 2u) == 0u);
    CHECK(elden_gpr_build_mem_map(buf, sizeof(buf), 1u, 106u, 0x9e9fc000ull, 65536u, 1u) == 0u);

    n = elden_gpr_build_mem_unmap(buf, sizeof(buf), 1u, 107u, 0x55aa1234u);
    CHECK(n == 24u + 4u + 16u);
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk && dec.opcode == ELDEN_GPR_OP_MEM_UNMAP);
    CHECK(rd_le32(dec.payload) == 0x55aa1234u);
    CHECK(elden_gpr_build_mem_unmap(buf, sizeof(buf), 1u, 108u, 0u) == 0u);

    /* 2. WR_SH_MEM_EP & RD_SH_MEM_EP commands. */
    uint64_t play_dsp = 0ull, cap_dsp = 0ull;
    CHECK(elden_gpr_dsp_addr(0x9da00000ull, 65536u, 1u, &play_dsp) == EldenGprOk);
    CHECK(play_dsp == 0x19da00000ull);
    CHECK(elden_gpr_dsp_addr(0x9da10000ull, 65536u, 1u, &cap_dsp) == EldenGprOk);
    CHECK(cap_dsp == 0x19da10000ull);

    n = elden_gpr_build_wr_shmem(buf, sizeof(buf), 0x10000000u, ELDEN_AR_IID_PLAY_SHMEM, 200u, play_dsp, 0x77u, 1920u);
    CHECK(n == 24u + 44u);
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk);
    CHECK(dec.opcode == ELDEN_GPR_OP_WR_SHMEM_DATA_V2 && dec.dst_port == ELDEN_AR_IID_PLAY_SHMEM);
    CHECK(rd_le32(dec.payload + 0u) == 0x9da00000u && rd_le32(dec.payload + 4u) == 1u);
    CHECK(rd_le32(dec.payload + 8u) == 0x77u && rd_le32(dec.payload + 12u) == 1920u);

    n = elden_gpr_build_rd_shmem(buf, sizeof(buf), 0x10000000u, ELDEN_AR_IID_CAP_SHMEM, 201u, cap_dsp, 0x88u, 960u);
    CHECK(n == 24u + 32u);
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk);
    CHECK(dec.opcode == ELDEN_GPR_OP_RD_SHMEM_DATA_V2 && dec.dst_port == ELDEN_AR_IID_CAP_SHMEM);
    CHECK(rd_le32(dec.payload + 0u) == 0x9da10000u && rd_le32(dec.payload + 4u) == 1u);
    CHECK(rd_le32(dec.payload + 8u) == 0x88u && rd_le32(dec.payload + 12u) == 960u);

    /* Reject RD/WR with missing SID=1 or outside audio carveout. */
    CHECK(elden_gpr_build_wr_shmem(buf, sizeof(buf), 0x10000000u, ELDEN_AR_IID_PLAY_SHMEM, 202u, 0x9da00000ull, 0x77u, 1920u) == 0u);
    CHECK(elden_gpr_build_rd_shmem(buf, sizeof(buf), 0x10000000u, ELDEN_AR_IID_CAP_SHMEM, 203u, 0x19d200000ull, 0x88u, 960u) == 0u);

    /* 3. PRM clock & vote (reject TDM 0x202!). */
    CHECK(elden_gpr_build_prm_clock(buf, sizeof(buf), 2u, 300u, ELDEN_PRM_CLK_FORBIDDEN_SEC_TDM, 6144000u, 1u) == 0u);
    n = elden_gpr_build_prm_clock(buf, sizeof(buf), 2u, 301u, ELDEN_PRM_CLK_SEC_MI2S_IBIT, 1536000u, 1u);
    CHECK(n == 24u + 16u + 16u + 20u);
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk && dec.opcode == ELDEN_GPR_OP_PRM_REQUEST);
    CHECK(rd_le32(buf + 60u) == ELDEN_PRM_CLK_SEC_MI2S_IBIT && rd_le32(buf + 64u) == 1536000u);

    n = elden_gpr_build_prm_clock(buf, sizeof(buf), 2u, 302u, ELDEN_PRM_CLK_SEC_MI2S_IBIT, 0u, 1u);
    CHECK(n == 24u + 16u + 16u + 8u);
    CHECK(elden_gpr_decode(buf, n, &dec) == EldenGprOk && dec.opcode == ELDEN_GPR_OP_PRM_RELEASE);

    n = elden_gpr_build_prm_vote(buf, sizeof(buf), 2u, 303u, ELDEN_PRM_HW_CORE_MACRO, true);
    CHECK(n == 24u + 16u + 16u + 4u);
    CHECK(elden_gpr_build_prm_vote(buf, sizeof(buf), 2u, 304u, 99u, true) == 0u);

    /* 4. Response parsing & status validation for all reply opcodes. */
    EldenGprPacket rp;
    memset(&rp, 0, sizeof(rp));
    rp.dst_domain = ELDEN_GPR_DOMAIN_APPS;
    rp.src_domain = ELDEN_GPR_DOMAIN_ADSP;
    rp.src_port = ELDEN_GPR_IID_APM;
    rp.dst_port = 1u;
    rp.token = 500u;

    /* BASIC_RESULT ok & error. */
    uint8_t pl[64];
    memset(pl, 0, sizeof(pl));
    rp.opcode = ELDEN_GPR_OP_BASIC_RESULT;
    wr_le32(pl + 0u, ELDEN_GPR_OP_GRAPH_OPEN);
    wr_le32(pl + 4u, 0u);
    n = elden_gpr_encode(buf, sizeof(buf), &rp, pl, 8u);
    CHECK(elden_gpr_parse_response(buf, n, &rsp) == EldenGprRspBasicResult);
    CHECK(elden_gpr_response_is_ok(&rsp, 500u));
    CHECK(!elden_gpr_response_is_ok(&rsp, 501u));
    wr_le32(pl + 4u, 1u); /* non-zero status */
    n = elden_gpr_encode(buf, sizeof(buf), &rp, pl, 8u);
    CHECK(elden_gpr_parse_response(buf, n, &rsp) == EldenGprRspBasicResult);
    CHECK(!elden_gpr_response_is_ok(&rsp, 500u));

    /* MEM_MAP_DONE. */
    rp.opcode = ELDEN_GPR_OP_MEM_MAP_DONE;
    wr_le32(pl + 0u, 0x1234u);
    n = elden_gpr_encode(buf, sizeof(buf), &rp, pl, 4u);
    CHECK(elden_gpr_parse_response(buf, n, &rsp) == EldenGprRspMemMapDone);
    CHECK(rsp.handle == 0x1234u && elden_gpr_response_is_ok(&rsp, 500u));

    /* WRITE_DONE. */
    rp.opcode = ELDEN_GPR_OP_WR_SHMEM_DONE_V2;
    wr_le32(pl + 0u, 0x9da00000u);
    wr_le32(pl + 4u, 1u);
    wr_le32(pl + 8u, 0x1234u);
    wr_le32(pl + 12u, 0u);
    n = elden_gpr_encode(buf, sizeof(buf), &rp, pl, 16u);
    CHECK(elden_gpr_parse_response(buf, n, &rsp) == EldenGprRspWriteDone);
    CHECK(rsp.address == 0x19da00000ull && rsp.handle == 0x1234u && elden_gpr_response_is_ok(&rsp, 500u));

    /* READ_DONE V2 (56 bytes, timestamp at +20). */
    rp.opcode = ELDEN_GPR_OP_RD_SHMEM_DONE_V2;
    memset(pl, 0, sizeof(pl));
    wr_le32(pl + 0u, 0u);           /* status */
    wr_le32(pl + 4u, 0x9da10000u);  /* addr lo */
    wr_le32(pl + 8u, 1u);           /* addr hi */
    wr_le32(pl + 12u, 0x5678u);     /* handle */
    wr_le32(pl + 16u, 960u);        /* data_bytes */
    wr_le32(pl + 20u, 0x11223344u); /* timestamp lo */
    wr_le32(pl + 24u, 0x00000005u); /* timestamp hi */
    wr_le32(pl + 28u, 0x80000000u); /* flags */
    wr_le32(pl + 32u, 480u);        /* num_frames */
    n = elden_gpr_encode(buf, sizeof(buf), &rp, pl, ELDEN_GPR_RD_DONE_V2_BYTES);
    CHECK(elden_gpr_parse_response(buf, n, &rsp) == EldenGprRspReadDone);
    CHECK(rsp.address == 0x19da10000ull && rsp.data_bytes == 960u);
    CHECK(rsp.timestamp == 0x0000000511223344ull && rsp.num_frames == 480u);
    CHECK(elden_gpr_response_is_ok(&rsp, 500u));
    /* Short READ_DONE (< 56 B) must be rejected. */
    n = elden_gpr_encode(buf, sizeof(buf), &rp, pl, 24u);
    CHECK(elden_gpr_parse_response(buf, n, &rsp) == EldenGprRspBad);
}

static void test_spf_probe_and_inbox(void)
{
    EldenGprSpfProbe probe;
    uint8_t q[ELDEN_GPR_HEADER_BYTES];
    uint8_t rx[64];
    uint8_t pl[8];
    elden_gpr_spf_init(&probe, 1u, 3u);

    CHECK(elden_gpr_spf_next(&probe, q) == ELDEN_GPR_HEADER_BYTES);
    CHECK(probe.state == EldenSpfStateWaiting && probe.queries == 1u && probe.token == 1u);
    CHECK(elden_gpr_spf_next(&probe, q) == 0u); /* one in flight */

    /* Not-ready reply -> idle for retry. */
    EldenGprPacket rp;
    memset(&rp, 0, sizeof(rp));
    rp.dst_domain = ELDEN_GPR_DOMAIN_APPS;
    rp.src_domain = ELDEN_GPR_DOMAIN_ADSP;
    rp.src_port = ELDEN_GPR_IID_APM;
    rp.dst_port = 1u;
    rp.token = 1u;
    rp.opcode = ELDEN_GPR_OP_APM_SPF_STATE;
    wr_le32(pl, 0u);
    uint32_t rn = elden_gpr_encode(rx, sizeof(rx), &rp, pl, 4u);
    CHECK(elden_gpr_spf_receive(&probe, rx, rn) == EldenSpfEvNotReady);
    CHECK(probe.state == EldenSpfStateIdle);

    /* Timeout on query #2. */
    CHECK(elden_gpr_spf_next(&probe, q) == ELDEN_GPR_HEADER_BYTES);
    CHECK(elden_gpr_spf_timeout(&probe) == EldenSpfEvIgnored);
    CHECK(probe.timeouts == 1u && probe.state == EldenSpfStateIdle);

    /* Ready on query #3. */
    CHECK(elden_gpr_spf_next(&probe, q) == ELDEN_GPR_HEADER_BYTES);
    rp.token = 3u;
    wr_le32(pl, 1u);
    rn = elden_gpr_encode(rx, sizeof(rx), &rp, pl, 4u);
    CHECK(elden_gpr_spf_receive(&probe, rx, rn) == EldenSpfEvReady);
    CHECK(probe.state == EldenSpfStateReady && probe.answers == 2u);
    CHECK(elden_gpr_spf_next(&probe, q) == 0u);

    /* Inbox bounded ring tests. */
    EldenGprInbox inbox;
    elden_gpr_inbox_init(&inbox);
    CHECK(elden_gpr_inbox_put(&inbox, rx, ELDEN_GPR_MAX_PACKET + 1u) == EldenGprErrTooLarge);
    CHECK(inbox.too_long == 1u);
    for (uint32_t i = 0u; i < ELDEN_GPR_INBOX_SLOTS - 1u; ++i) {
        CHECK(elden_gpr_inbox_put(&inbox, q, ELDEN_GPR_HEADER_BYTES) == EldenGprOk);
    }
    CHECK(elden_gpr_inbox_put(&inbox, q, ELDEN_GPR_HEADER_BYTES) == EldenGprErrBadSize);
    CHECK(inbox.dropped == 1u);
    uint8_t out_pkt[ELDEN_GPR_MAX_PACKET];
    CHECK(elden_gpr_inbox_get(&inbox, out_pkt, sizeof(out_pkt)) == ELDEN_GPR_HEADER_BYTES);
    CHECK(inbox.taken == 1u);
}

static void test_topology_i2s_and_safety_redlines(void)
{
    EldenAudioTopologyConfig cfg;
    elden_ar_default_silent_config(&cfg);
    CHECK(elden_ar_validate_config(&cfg) == EldenArOk);

    /* 1. Reject xiaomipad8pro TDM sink (0x0700100E) and TDM clock (0x202). */
    EldenAudioTopologyConfig bad = cfg;
    bad.endpoint_mod_id = ELDEN_AR_MOD_FORBIDDEN_TDM_SINK;
    CHECK(elden_ar_validate_config(&bad) == EldenArErrForbiddenTdm);

    bad = cfg;
    bad.prm_clk_id = ELDEN_PRM_CLK_FORBIDDEN_SEC_TDM;
    CHECK(elden_ar_validate_config(&bad) == EldenArErrForbiddenTdm);

    /* 2. Reject wrong I2S endpoint, sample rate, bit width, channels, clock. */
    bad = cfg; bad.i2s_intf_idx = 0u; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadEndpoint);
    bad = cfg; bad.sample_rate = 44100u; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadFormat);
    bad = cfg; bad.bit_width = 32u; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadFormat);
    bad = cfg; bad.channels = 4u; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadFormat);
    bad = cfg; bad.prm_clk_hz = 6144000u; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadClock);

    /* 3. Reject DMA carveout violations. */
    bad = cfg; bad.dma_phys_base = 0x9d200000ull; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadDma);
    bad = cfg; bad.dma_phys_base = 0x100000000ull; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadDma);
    bad = cfg; bad.dma_stream_id = 0u; CHECK(elden_ar_validate_config(&bad) == EldenArErrBadDma);

    /* 4. Reject hardware safety red-line violations. */
    bad = cfg; bad.audio_out_enabled = 1u; CHECK(elden_ar_validate_config(&bad) == EldenArErrAudioOutNotMuted);
    bad = cfg; bad.attended_unlock = true; CHECK(elden_ar_validate_config(&bad) == EldenArErrAudioOutNotMuted);
    bad = cfg; bad.pa_gain_mb = -2999; CHECK(elden_ar_validate_config(&bad) == EldenArErrGainOverLimit);
    bad = cfg; bad.pa_gain_mb = 0; CHECK(elden_ar_validate_config(&bad) == EldenArErrGainOverLimit);
    bad = cfg; bad.hw_pa_ready = true; CHECK(elden_ar_validate_config(&bad) == EldenArErrPaUnauthorized);
    bad = cfg; bad.pa_i2c_writes_allowed = 1u; CHECK(elden_ar_validate_config(&bad) == EldenArErrPaUnauthorized);
    bad = cfg; bad.haptics_max_gain[0] = 1u; CHECK(elden_ar_validate_config(&bad) == EldenArErrHapticsNotLocked);
    bad = cfg; bad.haptics_max_gain[1] = 1u; CHECK(elden_ar_validate_config(&bad) == EldenArErrHapticsNotLocked);

    /* Ensure invalid config refuses to build ANY GPR packet. */
    uint8_t pkt[ELDEN_GPR_MAX_PACKET];
    bad = cfg;
    bad.audio_out_enabled = 1u;
    CHECK(elden_ar_build_open_speaker_device(pkt, sizeof(pkt), 1u, 10u, &bad) == 0u);
    CHECK(elden_ar_build_config_speaker_device(pkt, sizeof(pkt), 1u, 11u, &bad) == 0u);
    CHECK(elden_ar_build_open_playback_stream(pkt, sizeof(pkt), 1u, 12u, &bad) == 0u);
    CHECK(elden_ar_build_prm_sec_mi2s_clk(pkt, sizeof(pkt), 2u, 13u, &bad, true) == 0u);

    /* 5. Verify canonical SECONDARY_MI2S_RX topology packets. */
    uint32_t n = elden_ar_build_open_speaker_device(pkt, sizeof(pkt), 1u, 20u, &cfg);
    CHECK(n > ELDEN_GPR_HEADER_BYTES && n <= ELDEN_GPR_MAX_PACKET);
    const uint32_t i2s_mod_pair[2] = { ELDEN_AR_MOD_I2S_SINK, ELDEN_AR_IID_SPK_I2S };
    CHECK(find_le32_seq(pkt, n, i2s_mod_pair, 2u) >= 0);
    const uint32_t tdm_mod[1] = { ELDEN_AR_MOD_FORBIDDEN_TDM_SINK };
    CHECK(find_le32_seq(pkt, n, tdm_mod, 1u) < 0);

    n = elden_ar_build_config_speaker_device(pkt, sizeof(pkt), 1u, 21u, &cfg);
    CHECK(n > ELDEN_GPR_HEADER_BYTES && n <= ELDEN_GPR_MAX_PACKET);
    const uint32_t i2s_param_hdr[2] = { ELDEN_AR_IID_SPK_I2S, ELDEN_GPR_PARAM_I2S_INTF };
    int i2s_off = find_le32_seq(pkt, n, i2s_param_hdr, 2u);
    CHECK(i2s_off >= 0);
    if (i2s_off >= 0) {
        CHECK(rd_le32(pkt + i2s_off + 16u) == ELDEN_AR_I2S_LPAIF);
        CHECK(rd_le32(pkt + i2s_off + 20u) == ELDEN_AR_I2S_SECONDARY);
        CHECK(rd_le16(pkt + i2s_off + 24u) == ELDEN_AR_I2S_SD1);
        CHECK(rd_le16(pkt + i2s_off + 26u) == ELDEN_AR_I2S_WS_INTERNAL);
    }

    /* Verify playback stream open: WR_SHMEM -> PCM_DEC uses output port 1 (NOT 0!). */
    n = elden_ar_build_open_playback_stream(pkt, sizeof(pkt), 1u, 22u, &cfg);
    CHECK(n > ELDEN_GPR_HEADER_BYTES && n <= ELDEN_GPR_MAX_PACKET);
    const uint32_t wr_to_dec_link[4] = {
        ELDEN_AR_IID_PLAY_SHMEM, ELDEN_AR_PORT_OUT, ELDEN_AR_IID_PLAY_DEC, ELDEN_AR_PORT_IN
    };
    const uint32_t cnv_to_i2s_link[4] = {
        ELDEN_AR_IID_PLAY_CNV, ELDEN_AR_PORT_OUT, ELDEN_AR_IID_SPK_I2S, ELDEN_AR_PORT_IN
    };
    CHECK(find_le32_seq(pkt, n, wr_to_dec_link, 4u) >= 0);
    CHECK(find_le32_seq(pkt, n, cnv_to_i2s_link, 4u) >= 0);

    CHECK(elden_ar_build_config_playback_stream(pkt, sizeof(pkt), 1u, 23u, &cfg) > ELDEN_GPR_HEADER_BYTES);
    CHECK(elden_ar_build_config_playback_shmem(pkt, sizeof(pkt), 1u, 24u, &cfg) > ELDEN_GPR_HEADER_BYTES);
    CHECK(elden_ar_build_open_mic_device(pkt, sizeof(pkt), 1u, 25u, &cfg) > ELDEN_GPR_HEADER_BYTES);
    CHECK(elden_ar_build_open_capture_stream(pkt, sizeof(pkt), 1u, 26u, &cfg) > ELDEN_GPR_HEADER_BYTES);

    /* Verify PRM SEC_MI2S_IBIT clock enable & release. */
    n = elden_ar_build_prm_sec_mi2s_clk(pkt, sizeof(pkt), 2u, 27u, &cfg, true);
    CHECK(n == 24u + 16u + 16u + 20u);
    CHECK(rd_le32(pkt + 60u) == ELDEN_PRM_CLK_SEC_MI2S_IBIT && rd_le32(pkt + 64u) == ELDEN_AR_SEC_MI2S_BCLK_HZ);
    n = elden_ar_build_prm_sec_mi2s_clk(pkt, sizeof(pkt), 2u, 28u, &cfg, false);
    CHECK(n == 24u + 16u + 16u + 8u);
}

static void test_mute_gated_silent_period_serializer(void)
{
    EldenAudioTopologyConfig cfg;
    elden_ar_default_silent_config(&cfg);

    EldenAudioGate gate;
    CHECK(elden_ar_init_safety_gate(&cfg, &gate) == EldenArOk);
    CHECK(!elden_audio_gate_is_armed(&gate));
    CHECK(gate.policy.audio_out_enabled == 0u);
    CHECK(gate.policy.effective_pa_gain_mb <= ELDEN_AUDIO_PA_MAX_GAIN_MB);
    CHECK(gate.policy.effective_pa_atten_half_db >= ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB);

    /* Full-scale stimulus including INT16_MIN & INT16_MAX MUST be 100% zeroed. */
    int16_t in_pcm[ELDEN_AR_PERIOD_SAMPLES_10MS];
    int16_t out_pcm[ELDEN_AR_PERIOD_SAMPLES_10MS];
    for (size_t i = 0u; i < ELDEN_AR_PERIOD_SAMPLES_10MS; ++i) {
        in_pcm[i] = (i % 3u == 0u) ? INT16_MIN : ((i % 3u == 1u) ? INT16_MAX : (int16_t)(i * 37u));
        out_pcm[i] = 12345;
    }

    uint8_t gpr_pkt[ELDEN_GPR_MAX_PACKET];
    uint32_t gpr_len = 0u;
    int rc = elden_ar_prepare_silent_period(&cfg, &gate, in_pcm, ELDEN_AR_PERIOD_SAMPLES_10MS,
                                            out_pcm, 0x10000000u, 900u, 0x42u, 0u,
                                            gpr_pkt, sizeof(gpr_pkt), &gpr_len);
    CHECK(rc == EldenArOk);
    CHECK(gpr_len == 24u + 44u);

    int nonzero = 0;
    for (size_t i = 0u; i < ELDEN_AR_PERIOD_SAMPLES_10MS; ++i) {
        if (out_pcm[i] != 0) {
            nonzero++;
        }
    }
    CHECK(nonzero == 0);

    EldenGprPacket dec;
    CHECK(elden_gpr_decode(gpr_pkt, gpr_len, &dec) == EldenGprOk);
    CHECK(dec.opcode == ELDEN_GPR_OP_WR_SHMEM_DATA_V2);
    CHECK(rd_le32(dec.payload + 0u) == 0x9da00000u);
    CHECK(rd_le32(dec.payload + 4u) == 1u);
    CHECK(rd_le32(dec.payload + 8u) == 0x42u);
    CHECK(rd_le32(dec.payload + 12u) == ELDEN_AR_PERIOD_BYTES_10MS);

    /* An armed (unlocked) gate MUST be rejected by Stage 3 mute-gated serializer. */
    EldenAudioGate armed_gate;
    EldenAudioGatePolicy unlocked = elden_audio_default_locked_policy();
    unlocked.audio_out_enabled = 1u;
    unlocked.attended_unlock = true;
    CHECK(elden_audio_gate_init(&armed_gate, &unlocked) == EldenAudioOk);
    CHECK(elden_audio_gate_is_armed(&armed_gate));
    rc = elden_ar_prepare_silent_period(&cfg, &armed_gate, in_pcm, ELDEN_AR_PERIOD_SAMPLES_10MS,
                                        out_pcm, 0x10000000u, 901u, 0x42u, 0u,
                                        gpr_pkt, sizeof(gpr_pkt), &gpr_len);
    CHECK(rc == EldenArErrAudioOutNotMuted && gpr_len == 0u);

    /* Out-of-bounds period offset MUST be rejected. */
    rc = elden_ar_prepare_silent_period(&cfg, &gate, in_pcm, ELDEN_AR_PERIOD_SAMPLES_10MS,
                                        out_pcm, 0x10000000u, 902u, 0x42u, ELDEN_AR_PLAY_SLICE_BYTES,
                                        gpr_pkt, sizeof(gpr_pkt), &gpr_len);
    CHECK(rc == EldenArErrBadDma && gpr_len == 0u);
}

int main(void)
{
    test_gpr_endianness_and_roundtrip();
    test_gpr_crc32_and_bounds();
    test_gpr_commands_and_responses();
    test_spf_probe_and_inbox();
    test_topology_i2s_and_safety_redlines();
    test_mute_gated_silent_period_serializer();

    printf("TestEldenAudioStage3Gpr: %u/%u checks PASSED (%u failed)\n",
           g_checks - g_failures, g_checks, g_failures);
    return g_failures == 0u ? EXIT_SUCCESS : EXIT_FAILURE;
}
