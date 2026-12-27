/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: Wi-Fi/BT R159 + R169b pure-scalar guard helpers. */
#include "EldenBtR159Guard.h"

bool elden_bt_is_le_adv_report(const uint8_t *frame, size_t len) {
    if (!frame || len < 4U) return false;
    /* HCI Event (0x04), LE Meta Event (0x3E), subevent 0x02 (Adv) or 0x0D (Ext Adv) */
    return frame[0] == 0x04U && frame[1] == 0x3EU && (frame[3] == 0x02U || frame[3] == 0x0DU);
}

bool elden_bt_rx_admit(size_t free_bytes, const uint8_t *frame, size_t len) {
    if (!frame || len == 0U || len > ELDEN_BT_RX_FIFO_BYTES) return false;
    if (free_bytes < len) return false;
    if (elden_bt_is_le_adv_report(frame, len)) {
        if (len > ELDEN_BT_RX_FIFO_BYTES - ELDEN_BT_RX_RESERVE_BYTES) return false;
        return free_bytes >= (ELDEN_BT_RX_RESERVE_BYTES + len);
    }
    return true;
}

uint8_t elden_bt_apply_le_event_mask_b5(uint8_t orig_b5, uint32_t mask_mode) {
    if (mask_mode == 2U) {
        /* R169b: only OR bit 12 (0x10 = byte5 bit 4), NEVER force bit 9 (0x02). */
        return (uint8_t)(orig_b5 | 0x10U);
    }
    return orig_b5;
}

bool elden_bt_cold_stagger_ready(bool wifi_present,
                                 uint32_t wifi_stage,
                                 bool wifi_terminal,
                                 uint64_t elapsed_ms) {
    if (!wifi_present) return true;
    if (elapsed_ms >= ELDEN_BT_COLD_STAGGER_MS) return true;
    return wifi_terminal || (wifi_stage >= ELDEN_BT_WIFI_READY_STAGE);
}
