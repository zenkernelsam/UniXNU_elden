/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenS2IdlePolicy.h"

uint32_t elden_s2idle_select_psci_state(const EldenS2IdleContext *ctx) {
    if (!ctx || !ctx->in_s2idle) {
        /* Runtime idle invariant: NEVER allow CL5 or SS3 outside s2idle. */
        return ELDEN_PSCI_STATE_C4;
    }
    if (!ctx->allow_cluster_off_req) {
        return ELDEN_PSCI_STATE_C4;
    }
    if (ctx->llcc_island_ready &&
        ctx->vtotal_restored &&
        ctx->rpmh_bcm_withdrawn &&
        ctx->soccp_d3 &&
        ctx->xo_voted_off &&
        ctx->ipcc_drained &&
        ctx->wl2868c_zeroleak &&
        ctx->dpu_intf1_blanked) {
        return ELDEN_PSCI_STATE_SS3;
    }
    if (ctx->vtotal_restored && ctx->dpu_intf1_blanked && ctx->wl2868c_zeroleak) {
        return ELDEN_PSCI_STATE_CL5;
    }
    return ELDEN_PSCI_STATE_C4;
}

bool elden_s2idle_touch_poll_safe(uint32_t poll_ms) {
    return poll_ms > 0U && poll_ms <= ELDEN_TOUCH_MAX_SCREEN_OFF_POLL_MS;
}
