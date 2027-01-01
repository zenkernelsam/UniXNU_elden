/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: Wi-Fi R159 atomic TX ownership + DHCP Option 3 + ARP keepalive. */
#include "EldenWifiR159Keepalive.h"

void elden_wifi_r159_init(EldenWifiR159State *st) {
    if (!st) return;
    __builtin_memset(st, 0, sizeof(*st));
}

bool elden_wifi_r159_tx_acquire(EldenWifiR159State *st, size_t len, size_t max_len) {
    if (!st) return false;
    if (len == 0U || len > max_len) {
        __atomic_fetch_add(&st->tx_bad_len, 1U, __ATOMIC_RELAXED);
        return false;
    }
    __atomic_fetch_add(&st->tx_owned, 1U, __ATOMIC_ACQ_REL);
    return true;
}

void elden_wifi_r159_tx_release(EldenWifiR159State *st) {
    if (!st) return;
    uint32_t cur = __atomic_load_n(&st->tx_owned, __ATOMIC_ACQUIRE);
    while (cur > 0U &&
           !__atomic_compare_exchange_n(&st->tx_owned, &cur, cur - 1U,
                                        true, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
    }
}

bool elden_wifi_r159_tx_drained(const EldenWifiR159State *st) {
    return st && (__atomic_load_n(&st->tx_owned, __ATOMIC_ACQUIRE) == 0U);
}

bool elden_wifi_r159_note_dhcp_frame(EldenWifiR159State *st, const uint8_t *eth, size_t len) {
    if (!st || !eth || len < 14U + 20U + 8U + 240U) return false;
    /* EtherType IPv4 (0x0800) */
    if (eth[12] != 0x08U || eth[13] != 0x00U) return false;
    const uint8_t *ip = eth + 14U;
    const size_t ihl = (size_t)(ip[0] & 0x0FU) * 4U;
    if ((ip[0] >> 4) != 4U || ihl < 20U || ip[9] != 17U /* UDP */) return false;
    if (len < 14U + ihl + 8U + 240U) return false;
    const uint8_t *udp = ip + ihl;
    const uint16_t src_port = (uint16_t)(((uint16_t)udp[0] << 8) | udp[1]);
    const uint16_t dst_port = (uint16_t)(((uint16_t)udp[2] << 8) | udp[3]);
    if (src_port != 67U || dst_port != 68U) return false;
    const uint8_t *bootp = udp + 8U;
    const size_t bootp_len = len - (14U + ihl + 8U);
    if (bootp[0] != 2U /* BOOTREPLY */) return false;
    /* DHCP magic cookie 99.130.83.99 at offset 236 */
    if (bootp[236] != 99U || bootp[237] != 130U || bootp[238] != 83U || bootp[239] != 99U) {
        return false;
    }
    size_t pos = 240U;
    while (pos < bootp_len) {
        const uint8_t opt = bootp[pos++];
        if (opt == 0U /* PAD */) continue;
        if (opt == 255U /* END */) break;
        if (pos >= bootp_len) break;
        const uint8_t olen = bootp[pos++];
        if (pos + olen > bootp_len) break;
        if (opt == 3U /* Router */ && olen >= 4U) {
            uint32_t gw = 0U;
            __builtin_memcpy(&gw, bootp + pos, 4U);
            if (gw != 0U) {
                __atomic_store_n(&st->gateway_ip4_be, gw, __ATOMIC_RELEASE);
                return true;
            }
        }
        pos += olen;
    }
    return false;
}

size_t elden_wifi_r159_maybe_build_arp(EldenWifiR159State *st,
                                       bool sta_up,
                                       bool scanning,
                                       bool enabled,
                                       uint64_t now_ms,
                                       const uint8_t src_mac[6],
                                       uint32_t src_ip4_be,
                                       uint8_t out_frame[ELDEN_WIFI_ARP_FRAME_BYTES]) {
    if (!st || !enabled || !sta_up || scanning || !src_mac || !out_frame || src_ip4_be == 0U) {
        return 0U;
    }
    const uint32_t gw = __atomic_load_n(&st->gateway_ip4_be, __ATOMIC_ACQUIRE);
    if (gw == 0U) return 0U;
    if (st->keepalive_sent > 0U &&
        (now_ms < st->last_keepalive_ms || (now_ms - st->last_keepalive_ms) < ELDEN_WIFI_ARP_KEEPALIVE_MS)) {
        return 0U;
    }
    __builtin_memset(out_frame, 0, ELDEN_WIFI_ARP_FRAME_BYTES);
    /* Ethernet header: dst=ff:ff:ff:ff:ff:ff, src=src_mac, ethertype=0x0806 */
    __builtin_memset(out_frame, 0xFF, 6U);
    __builtin_memcpy(out_frame + 6U, src_mac, 6U);
    out_frame[12] = 0x08U;
    out_frame[13] = 0x06U;
    /* ARP payload: Ethernet/IPv4 Request */
    out_frame[14] = 0x00U; out_frame[15] = 0x01U; /* HTYPE = Ethernet */
    out_frame[16] = 0x08U; out_frame[17] = 0x00U; /* PTYPE = IPv4 */
    out_frame[18] = 6U;    out_frame[19] = 4U;    /* HLEN=6, PLEN=4 */
    out_frame[20] = 0x00U; out_frame[21] = 0x01U; /* OPER = Request */
    __builtin_memcpy(out_frame + 22U, src_mac, 6U);
    __builtin_memcpy(out_frame + 28U, &src_ip4_be, 4U);
    /* THA stays 00:00:00:00:00:00 */
    __builtin_memcpy(out_frame + 38U, &gw, 4U);

    st->last_keepalive_ms = now_ms;
    st->keepalive_sent++;
    return ELDEN_WIFI_ARP_FRAME_BYTES;
}

void elden_wifi_11d_init(EldenWifi11dGuard *g) {
    if (!g) return;
    __atomic_store_n(&g->state, (uint32_t)EldenWifi11dIdle, __ATOMIC_RELEASE);
    __atomic_store_n(&g->completed_drops, 0U, __ATOMIC_RELEASE);
}

bool elden_wifi_11d_should_wait(const EldenWifi11dGuard *g) {
    return g && (__atomic_load_n(&g->state, __ATOMIC_ACQUIRE) == (uint32_t)EldenWifi11dRunning);
}

void elden_wifi_11d_complete(EldenWifi11dGuard *g, bool dropped_or_fallback) {
    if (!g) return;
    if (dropped_or_fallback) {
        __atomic_fetch_add(&g->completed_drops, 1U, __ATOMIC_RELAXED);
        __atomic_store_n(&g->state, (uint32_t)EldenWifi11dDropped, __ATOMIC_RELEASE);
    } else {
        __atomic_store_n(&g->state, (uint32_t)EldenWifi11dComplete, __ATOMIC_RELEASE);
    }
}
