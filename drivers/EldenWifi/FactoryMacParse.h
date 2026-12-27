/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Pure C/C++ parser for Intf0MacAddress=<12 hex or colon-separated hex>
 * in wlan_mac.bin. Never logs raw MAC bytes.
 */
#pragma once
#include <stddef.h>
#include <stdint.h>

static inline int elden_wifi_hex_nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* Returns 0 on success (valid unicast non-zero 6-byte MAC written to out),
 * or negative errno (-22 EINVAL) on malformed / zero / multicast input. */
static inline int elden_wifi_parse_factory_mac(const char *text, size_t len, uint8_t out[6]) {
    static const char key[] = "Intf0MacAddress=";
    const size_t key_len = sizeof(key) - 1u;
    if (!text || !out || len < key_len + 12u) return -22;

    size_t pos = 0;
    int found = 0;
    while (pos + key_len <= len) {
        int at_line_start = (pos == 0 || text[pos - 1] == '\n' || text[pos - 1] == '\r');
        if (at_line_start) {
            size_t k = 0;
            while (k < key_len && text[pos + k] == key[k]) ++k;
            if (k == key_len) {
                pos += key_len;
                found = 1;
                break;
            }
        }
        ++pos;
    }
    if (!found) return -22;

    uint8_t tmp[6] = {0, 0, 0, 0, 0, 0};
    int saw_sep = -1; /* -1 undecided, 0 compact, 1 colon */
    for (unsigned i = 0; i < 6u; ++i) {
        if (pos + 2u > len) return -22;
        int hi = elden_wifi_hex_nibble(text[pos]);
        int lo = elden_wifi_hex_nibble(text[pos + 1u]);
        if (hi < 0 || lo < 0) return -22;
        tmp[i] = (uint8_t)((hi << 4) | lo);
        pos += 2u;
        if (i < 5u) {
            if (pos < len && text[pos] == ':') {
                if (saw_sep == 0) return -22;
                saw_sep = 1;
                ++pos;
            } else {
                if (saw_sep == 1) return -22;
                saw_sep = 0;
            }
        }
    }
    /* Ensure value terminates cleanly (EOF, CR, LF, or ASCII whitespace). */
    if (pos < len && text[pos] != '\n' && text[pos] != '\r' && text[pos] != ' ' && text[pos] != '\t') {
        return -22;
    }
    /* Reject all-zero and multicast (LSB of octet 0 == 1) addresses. */
    uint8_t any = 0;
    for (unsigned i = 0; i < 6u; ++i) any |= tmp[i];
    if (any == 0u || (tmp[0] & 1u) != 0u) return -22;

    for (unsigned i = 0; i < 6u; ++i) out[i] = tmp[i];
    return 0;
}
