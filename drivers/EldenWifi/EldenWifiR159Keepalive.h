/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2 (Wi-Fi R159 — SM8750P / TB322FC):
 *   1. Atomic zero-copy TX mbuf ownership tracker (gTxOwned / gTxBadLen) for nw_wifi_tx_packet().
 *   2. DHCP Option 3 (Router / Default Gateway) parser from IPv4 UDP port 67->68 ACK frames.
 *   3. 25 s 42-byte Ethernet+ARP gateway keepalive probe builder.
 */
#ifndef ELDEN_WIFI_R159_KEEPALIVE_H
#define ELDEN_WIFI_R159_KEEPALIVE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_WIFI_ARP_KEEPALIVE_MS 25000ULL
#define ELDEN_WIFI_ARP_FRAME_BYTES  42U

typedef struct {
    volatile uint32_t tx_owned;
    volatile uint32_t tx_bad_len;
    volatile uint32_t gateway_ip4_be; /* network byte order */
    uint64_t          last_keepalive_ms;
    uint32_t          keepalive_sent;
} EldenWifiR159State;

void elden_wifi_r159_init(EldenWifiR159State *st);
bool elden_wifi_r159_tx_acquire(EldenWifiR159State *st, size_t len, size_t max_len);
void elden_wifi_r159_tx_release(EldenWifiR159State *st);
bool elden_wifi_r159_tx_drained(const EldenWifiR159State *st);

/* Parses Ethernet+IPv4+UDP+BOOTP/DHCP Option 3 (Router) into st->gateway_ip4_be. */
bool elden_wifi_r159_note_dhcp_frame(EldenWifiR159State *st, const uint8_t *eth, size_t len);

/* Builds a 42-byte broadcast ARP Request probe for the learned gateway every 25 s.
 * Returns ELDEN_WIFI_ARP_FRAME_BYTES when emitted, 0 otherwise. */
size_t elden_wifi_r159_maybe_build_arp(EldenWifiR159State *st,
                                       bool sta_up,
                                       bool scanning,
                                       bool enabled,
                                       uint64_t now_ms,
                                       const uint8_t src_mac[6],
                                       uint32_t src_ip4_be,
                                       uint8_t out_frame[ELDEN_WIFI_ARP_FRAME_BYTES]);

/* Clean-room Goal 16.2B (ath12k #12 spec, ZERO GPL-2.0 code):
 * Tracks 11d regulatory scan state so callers only wait when state == RUNNING
 * and release immediately on DROP or FALLBACK. */
typedef enum {
    EldenWifi11dIdle = 0,
    EldenWifi11dRunning = 1,
    EldenWifi11dComplete = 2,
    EldenWifi11dDropped = 3,
} EldenWifi11dState;

typedef struct {
    volatile uint32_t state;
    volatile uint32_t completed_drops;
} EldenWifi11dGuard;

void elden_wifi_11d_init(EldenWifi11dGuard *g);
bool elden_wifi_11d_should_wait(const EldenWifi11dGuard *g);
void elden_wifi_11d_complete(EldenWifi11dGuard *g, bool dropped_or_fallback);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_WIFI_R159_KEEPALIVE_H */
