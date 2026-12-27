/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1D: Strict s2idle-only CX/DDR collapse policy.
 * Runtime idle ALWAYS stays at single-core retention C4 (allow_cluster_off=0).
 * CL5 (0x01000054) and SS3 (0x0200c354) are strictly forbidden outside s2idle.
 */
#ifndef ELDEN_S2IDLE_POLICY_H
#define ELDEN_S2IDLE_POLICY_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_PSCI_STATE_C4                 0x00000004U
#define ELDEN_PSCI_STATE_CL5                0x01000054U
#define ELDEN_PSCI_STATE_SS3                0x0200c354U
#define ELDEN_TOUCH_MAX_SCREEN_OFF_POLL_MS  30U

typedef struct {
    bool     in_s2idle;
    bool     allow_cluster_off_req; /* Ignored when !in_s2idle */
    bool     llcc_island_ready;
    bool     vtotal_restored;
    bool     rpmh_bcm_withdrawn;
    bool     soccp_d3;
    bool     xo_voted_off;
    bool     ipcc_drained;
    bool     wl2868c_zeroleak;
    bool     dpu_intf1_blanked;
    uint32_t touch_poll_ms;
} EldenS2IdleContext;

uint32_t elden_s2idle_select_psci_state(const EldenS2IdleContext *ctx);
bool elden_s2idle_touch_poll_safe(uint32_t poll_ms);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_S2IDLE_POLICY_H */
