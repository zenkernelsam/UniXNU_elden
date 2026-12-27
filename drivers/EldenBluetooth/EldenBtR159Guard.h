/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2 (Wi-Fi/BT R159 + R169b — SM8750P / TB322FC adapted):
 *   1. 64 KiB BSS FIFO / 16 KiB RX reserve LE-advertising drop guard (0x04 0x3E <len> 0x02|0x0D).
 *   2. R169b LE_Set_Event_Mask (0x2001) policy: narrows forced bit 9 (0x02) -> bit 12 (0x10).
 *   3. Bounded Wi-Fi cold-boot stagger (wait for nw_wifi_stats.stage >= 4 or deadline).
 */
#ifndef ELDEN_BT_R159_GUARD_H
#define ELDEN_BT_R159_GUARD_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_BT_RX_FIFO_BYTES     65536U
#define ELDEN_BT_RX_RESERVE_BYTES  16384U
#define ELDEN_BT_COLD_STAGGER_MS   4500U
#define ELDEN_BT_WIFI_READY_STAGE  4U

/* Returns true if frame is an HCI LE Advertising Report / Extended Adv Report. */
bool elden_bt_is_le_adv_report(const uint8_t *frame, size_t len);

/* Returns true if frame should be admitted into the RX ring (drops LE adv when free < 16 KiB + len). */
bool elden_bt_rx_admit(size_t free_bytes, const uint8_t *frame, size_t len);

/* R169b LE_Set_Event_Mask (0x2001) byte-5 policy:
 *   mask_mode == 2 (R169b safe): only OR bit 12 (0x10), do NOT force bit 9 (0x02).
 *   mask_mode == 0: pass through unchanged. */
uint8_t elden_bt_apply_le_event_mask_b5(uint8_t orig_b5, uint32_t mask_mode);

/* Returns true when BT cold boot may acquire WCN7861 (Wi-Fi ready, terminal, or stagger expired). */
bool elden_bt_cold_stagger_ready(bool wifi_present,
                                 uint32_t wifi_stage,
                                 bool wifi_terminal,
                                 uint64_t elapsed_ms);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_BT_R159_GUARD_H */
