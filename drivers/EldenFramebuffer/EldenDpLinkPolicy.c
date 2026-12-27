/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: Pure-scalar SM8750P External DP Link Policy & VESA DSC 1.2 PPS/SDP math. */
#include "EldenDpLinkPolicy.h"

void elden_dp_link_reset(EldenDpLinkState *st, bool hpd_high) {
    if (!st) return;
    __builtin_memset(st, 0, sizeof(*st));
    st->hpd_high = hpd_high;
}

static bool lane_nibble_ok(uint8_t status, bool upper) {
    uint8_t n = upper ? (uint8_t)((status >> 4) & 0x0FU) : (uint8_t)(status & 0x0FU);
    /* CR_DONE (0x1) | CHANNEL_EQ_DONE (0x2) | SYMBOL_LOCKED (0x4) == 0x7 */
    return (n & 0x07U) == 0x07U;
}

EldenDpLinkVerdict elden_dp_link_debounce(EldenDpLinkState *st,
                                          bool hpd_high,
                                          bool dpcd_read_ok,
                                          const uint8_t dpcd_200_207[8],
                                          uint32_t lane_count) {
    if (!st) return ELDEN_DP_LINK_TEARDOWN_HPD;
    st->hpd_high = hpd_high;
    if (!hpd_high) {
        st->consecutive_misses = ELDEN_DP_LINK_LOSS_LIMIT;
        return ELDEN_DP_LINK_TEARDOWN_HPD;
    }
    bool link_ok = dpcd_read_ok && (dpcd_200_207 != NULL) && (lane_count == 1U || lane_count == 2U || lane_count == 4U);
    if (link_ok) {
        if (!lane_nibble_ok(dpcd_200_207[2], false)) link_ok = false;
        if (lane_count >= 2U && !lane_nibble_ok(dpcd_200_207[2], true)) link_ok = false;
        if (lane_count == 4U) {
            if (!lane_nibble_ok(dpcd_200_207[3], false) || !lane_nibble_ok(dpcd_200_207[3], true)) {
                link_ok = false;
            }
        }
        /* DPCD 0x204 bit 0: INTERLANE_ALIGN_DONE */
        if ((dpcd_200_207[4] & 0x01U) == 0U) link_ok = false;
    }
    if (link_ok) {
        st->consecutive_misses = 0U;
        return ELDEN_DP_LINK_OK;
    }
    if (st->consecutive_misses < ELDEN_DP_LINK_LOSS_LIMIT) {
        st->consecutive_misses++;
    }
    return (st->consecutive_misses >= ELDEN_DP_LINK_LOSS_LIMIT)
        ? ELDEN_DP_LINK_TEARDOWN_LOSS
        : ELDEN_DP_LINK_PAUSE_DEBOUNCE;
}

bool elden_dp_ctl1_flush_ready(uint32_t ctl1_flush_reg) {
    return ctl1_flush_reg == 0U;
}

bool elden_dp_needs_disconnected_cleanup(uint32_t owners, uint32_t intf0_mux) {
    return (owners == 0U) && ((intf0_mux & 0x0FU) == 0x0FU);
}

uint32_t elden_dp_handoff_early_line(uint32_t lead_lines) {
    if (lead_lines > 32U) return ELDEN_DP_HANDOFF_MAX_LINE;
    return (lead_lines > 1U) ? ((lead_lines - 1U) / 2U) : 0U;
}

bool elden_dp_handoff_should_cut_pattern(uint32_t prev_frame,
                                         uint32_t cur_frame,
                                         uint32_t cur_line,
                                         uint32_t lead_lines) {
    if (cur_frame == prev_frame) return false;
    return cur_line <= elden_dp_handoff_early_line(lead_lines);
}

bool elden_dp_handoff_record_sync(EldenDpLinkState *st,
                                  uint32_t cur_frame,
                                  uint8_t dpcd_205) {
    if (!st) return false;
    if ((dpcd_205 & 0x01U) == 0U) return st->handoff_complete;
    if (st->handoff_sync_frames == 0U || cur_frame != st->last_sync_frame) {
        st->last_sync_frame = cur_frame;
        if (st->handoff_sync_frames < ELDEN_DP_SYNC_MIN_FRAMES) {
            st->handoff_sync_frames++;
        }
    }
    if (st->handoff_sync_frames >= ELDEN_DP_SYNC_MIN_FRAMES) {
        st->handoff_complete = true;
    }
    return st->handoff_complete;
}

/* VESA DP 1.4 SDP header ECC byte (Hamming(8,4)-style parity across 24 header bits). */
uint8_t elden_dp_sdp_parity(uint8_t b0, uint8_t b1, uint8_t b2) {
    const uint32_t v = (uint32_t)b0 | ((uint32_t)b1 << 8) | ((uint32_t)b2 << 16);
    uint8_t ecc = 0U;
    for (uint32_t bit = 0U; bit < 24U; ++bit) {
        if ((v & (1U << bit)) != 0U) {
            /* Standard polynomial parity mask matching DP SDP HB/PB parity table */
            static const uint8_t kMask[24] = {
                0x0FU, 0x17U, 0x1BU, 0x1DU, 0x1EU, 0x27U, 0x2BU, 0x2DU,
                0x2EU, 0x33U, 0x35U, 0x36U, 0x39U, 0x3AU, 0x3CU, 0x47U,
                0x4BU, 0x4DU, 0x4EU, 0x53U, 0x55U, 0x56U, 0x59U, 0x5AU
            };
            ecc ^= kMask[bit];
        }
    }
    return ecc;
}

static void put_be16(uint8_t *dst, uint16_t v) {
    dst[0] = (uint8_t)((v >> 8) & 0xFFU);
    dst[1] = (uint8_t)(v & 0xFFU);
}

/* VESA DSC 1.2 PPS builder for 8 bpc / 8.0 bpp RGB 4:4:4 (generalized width/height/slice). */
bool elden_dp_dsc_build_pps_8bpc_8bpp(uint16_t width,
                                      uint16_t height,
                                      uint16_t slice_width,
                                      uint16_t slice_height,
                                      uint8_t out_pps[128]) {
    if (!out_pps || width == 0U || height == 0U || slice_width == 0U || slice_height == 0U) {
        return false;
    }
    if ((width % slice_width) != 0U || (height % slice_height) != 0U) {
        return false;
    }
    __builtin_memset(out_pps, 0, 128U);
    out_pps[0] = 0x12U; /* DSC 1.2 */
    out_pps[3] = 0x81U; /* bpc=8 [7:4], linebuf_depth=9 [3:0] (9 - 8 = 1) */
    out_pps[4] = 0x10U; /* convert_rgb=1 (bit 4), bits_per_pixel[9:8]=0 */
    out_pps[5] = 0x80U; /* bits_per_pixel[7:0] = 128 (8.0 bpp in 1/16 units) */
    put_be16(&out_pps[6], height);
    put_be16(&out_pps[8], width);
    put_be16(&out_pps[10], slice_height);
    put_be16(&out_pps[12], slice_width);
    put_be16(&out_pps[14], slice_width); /* chunk_size = ceil(slice_width * bpp / 8) */
    put_be16(&out_pps[16], 512U);        /* initial_xmit_delay */
    put_be16(&out_pps[18], 32U);         /* initial_dec_delay (populated conservatively) */
    out_pps[21] = 32U;                   /* initial_scale_value */
    put_be16(&out_pps[22], 2048U);       /* scale_increment_interval */
    put_be16(&out_pps[24], 15U);         /* scale_decrement_interval */
    out_pps[27] = 12U;                   /* first_line_bpg_offset */
    put_be16(&out_pps[28], 1024U);       /* nfl_bpg_offset */
    put_be16(&out_pps[30], 1024U);       /* slice_bpg_offset */
    put_be16(&out_pps[32], 6144U);       /* initial_offset */
    put_be16(&out_pps[34], 4336U);       /* final_offset */
    out_pps[36] = 3U;                    /* flatness_min_qp */
    out_pps[37] = 12U;                   /* flatness_max_qp */
    put_be16(&out_pps[38], 8192U);       /* rc_model_size */
    out_pps[40] = 6U;                    /* rc_edge_factor */
    out_pps[41] = 11U;                   /* rc_quant_incr_limit0 */
    out_pps[42] = 11U;                   /* rc_quant_incr_limit1 */
    out_pps[43] = 0x33U;                 /* rc_tgt_offset hi/lo */
    return true;
}

void elden_dp_dsc_pack_sdp(const uint8_t pps[128], uint8_t out_hdr[4], uint8_t out_payload[128]) {
    if (!pps || !out_hdr || !out_payload) return;
    out_hdr[0] = 0x00U; /* HB0: secondary data ID */
    out_hdr[1] = 0x10U; /* HB1: VESA DSC PPS SDP type */
    out_hdr[2] = 0x7FU; /* HB2: 128-byte payload (length - 1) */
    out_hdr[3] = elden_dp_sdp_parity(out_hdr[0], out_hdr[1], out_hdr[2]);
    __builtin_memcpy(out_payload, pps, 128U);
}
