/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2: SM8750P (DPU 12.0 / TB322FC) External DP Link Policy &
 * VESA DSC 1.2 PPS/SDP Pure-Scalar Math.
 *
 * Strictly uses SM8750P DPU 12.0 / DPTX0 / DISP_CC constants verified from
 * sm8750.dtsi and PianoDp/DpHw.h. ZERO SM8850P / DPU 13.0 MMIO offsets
 * (NO MDSS 0x09800000, NO PP_4/5, NO DSC 0x184000, NO DISP_CC 0x09BA2000).
 */
#ifndef ELDEN_DP_LINK_POLICY_H
#define ELDEN_DP_LINK_POLICY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* SM8750P (DPU 12.0) Verified Physical Bases */
#define ELDEN_DPU12_MDSS_BASE       0x0AE00000U
#define ELDEN_DPU12_MDP_BASE        0x0AE01000U
#define ELDEN_DPU12_MDP_SIZE        0x00093000U
#define ELDEN_DPU12_DISPCC_BASE     0x0AF00000U
#define ELDEN_DPU12_DPTX0_AHB_BASE  0x0AF54000U
#define ELDEN_DPU12_DPTX0_AUX_BASE  0x0AF54200U
#define ELDEN_DPU12_DPTX0_LINK_BASE 0x0AF55000U
#define ELDEN_DPU12_DPTX0_P0_BASE   0x0AF56000U
#define ELDEN_DPU12_DPTX0_P1_BASE   0x0AF57000U
#define ELDEN_DPU12_QMP_COMBO_BASE  0x088E8000U

/* DPU 12.0 Sub-block Offsets relative to ELDEN_DPU12_MDP_BASE */
#define ELDEN_DPU12_CTL1_OFF        0x00016000U
#define ELDEN_DPU12_INTF0_OFF       0x00034000U
#define ELDEN_DPU12_DSC_BASE_OFF    0x00080000U
#define ELDEN_DPU12_DSC_STRIDE      0x00001000U

/* DPU 12.0 CTL / INTF sub-offsets (matched across DPU 12/13) */
#define ELDEN_DPU12_CTL_FLUSH       0x0018U
#define ELDEN_DPU12_CTL_START       0x001CU
#define ELDEN_DPU12_CTL_DSC_ACTIVE  0x00E8U
#define ELDEN_DPU12_CTL_DSC_FLUSH   0x0104U
#define ELDEN_DPU12_CTL_FLUSH_DSC   (1U << 22)
#define ELDEN_DPU12_INTF_CFG2_DSC_WIDE 0x1011U

/* VESA DPCD Standard Offsets */
#define ELDEN_DPCD_FEC_CONFIG       0x0120U
#define ELDEN_DPCD_DSC_ENABLE       0x0160U
#define ELDEN_DPCD_LANE0_1_STATUS   0x0202U
#define ELDEN_DPCD_LANE2_3_STATUS   0x0203U
#define ELDEN_DPCD_LANE_ALIGN_STS   0x0204U
#define ELDEN_DPCD_SINK_STATUS      0x0205U
#define ELDEN_DPCD_FEC_STATUS       0x0280U
#define ELDEN_DP_MAINLINK_FEC_EN    (1U << 18)

/* R40-R47 Link-loss debounce & P0->INTF0 handoff thresholds */
#define ELDEN_DP_LINK_LOSS_LIMIT    3U
#define ELDEN_DP_HANDOFF_MAX_LINE   16U
#define ELDEN_DP_SYNC_MIN_FRAMES    2U
#define ELDEN_DP_FLUSH_TIMEOUT_MS   50U

typedef enum {
    ELDEN_DP_LINK_OK = 0,
    ELDEN_DP_LINK_PAUSE_DEBOUNCE = 1,
    ELDEN_DP_LINK_TEARDOWN_LOSS = 2,
    ELDEN_DP_LINK_TEARDOWN_HPD = 3
} EldenDpLinkVerdict;

typedef struct {
    uint32_t consecutive_misses;
    bool     hpd_high;
    uint32_t handoff_sync_frames;
    uint32_t last_sync_frame;
    bool     handoff_complete;
    bool     cold_retrain_attempted;
} EldenDpLinkState;

void elden_dp_link_reset(EldenDpLinkState *st, bool hpd_high);

/* 3-consecutive DPCD 0x200..0x207 link-loss debounce. Immediate teardown on HPD-low. */
EldenDpLinkVerdict elden_dp_link_debounce(EldenDpLinkState *st,
                                          bool hpd_high,
                                          bool dpcd_read_ok,
                                          const uint8_t dpcd_200_207[8],
                                          uint32_t lane_count);

/* Pre-flip / teardown CTL1 FLUSH == 0 verification. */
bool elden_dp_ctl1_flush_ready(uint32_t ctl1_flush_reg);
bool elden_dp_needs_disconnected_cleanup(uint32_t owners, uint32_t intf0_mux);

/* P0 -> INTF0 line 0..16 handoff helper. */
uint32_t elden_dp_handoff_early_line(uint32_t lead_lines);
bool elden_dp_handoff_should_cut_pattern(uint32_t prev_frame,
                                         uint32_t cur_frame,
                                         uint32_t cur_line,
                                         uint32_t lead_lines);
/* Requires 2 positive DPCD 0x205 bit 0 samples on 2 distinct INTF0 frames. */
bool elden_dp_handoff_record_sync(EldenDpLinkState *st,
                                  uint32_t cur_frame,
                                  uint8_t dpcd_205);

/* Pure VESA DSC 1.2 PPS/SDP math (no SoC MMIO). */
uint8_t elden_dp_sdp_parity(uint8_t b0, uint8_t b1, uint8_t b2);
bool elden_dp_dsc_build_pps_8bpc_8bpp(uint16_t width,
                                      uint16_t height,
                                      uint16_t slice_width,
                                      uint16_t slice_height,
                                      uint8_t out_pps[128]);
void elden_dp_dsc_pack_sdp(const uint8_t pps[128], uint8_t out_hdr[4], uint8_t out_payload[128]);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DP_LINK_POLICY_H */
