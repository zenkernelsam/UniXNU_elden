/* SPDX-License-Identifier: MIT */
/*
 * EldenKdpNet.c — Y700-Elden (SM8750 / iPadOS 21H461 / Wave 45s2) KDP-over-USB-CDC (KDPF v1)
 *
 * Pure scalar ARM64 (-mgeneral-regs-only):
 *   - 0 FP/SIMD, 0 __mod_init_func, 0 UCSI/SMMU/PMIC writes
 *   - Stack frames < 224 B (-fwarn-stack-size=512 clean)
 *   - Default-off: activated only when boot-arg `ekdp=1` is present
 *   - T80 self-recovery: `ekdp-reset=<sec>` (default 10s) auto-disarms stuck KDP RX
 *
 * Wire format (KDPF v1, unescaped binary framing over CDC byte stream):
 *   [0..3]  "KDPF"
 *   [4]     ver = 0x01
 *   [5]     flags = 0x00
 *   [6..7]  payload length (u16 LE, 1..1518)
 *   [8..11] zlib crc32 of payload (u32 LE)
 *   [12..]  raw Ethernet frame (14B Eth + 20B IPv4 + 8B UDP + KDP)
 */
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

/* Verified present in Wave 45s2 native.macho (3407085). */
struct kdp_ether_addr {
    uint8_t ether_addr_octet[6];
};
struct kdp_in_addr {
    uint32_t s_addr;
};

typedef void (*kdp_send_t)(void *pkt, unsigned int pkt_len);
typedef void (*kdp_receive_t)(void *pkt, unsigned int *pkt_len, unsigned int timeout);
typedef void (*kdp_link_t)(unsigned int up);
typedef void (*kdp_mode_t)(unsigned int active);

extern void kdp_register_send_receive(kdp_send_t send, kdp_receive_t receive) __attribute__((weak_import));
extern void kdp_register_link(kdp_link_t up, kdp_mode_t mode) __attribute__((weak_import));
extern void kdp_set_ip_and_mac_addresses(struct kdp_in_addr *ipaddr, struct kdp_ether_addr *macaddr) __attribute__((weak_import));
extern kdp_send_t kdp_en_send_pkt __attribute__((weak_import));
extern uint32_t z_crc32(uint32_t crc, const uint8_t *buf, uint32_t len) __attribute__((weak_import));
extern int PE_parse_boot_argn(const char *arg_string, void *arg_ptr, int max_len);
extern void IODelay(uint32_t microseconds);
extern uint64_t mach_absolute_time(void);
extern void absolutetime_to_nanoseconds(uint64_t abstime, uint64_t *result);

/* Glue hooks provided by EldenUsbDebugXnu.inc (pipe1 in Dual-CDC or pipe0 in single-CDC). */
extern void elden_usb_kdp_poll(void);
extern size_t elden_usb_kdp_tx_write(const void *data, size_t len);
extern size_t elden_usb_kdp_rx_read(void *out, size_t max_len);
extern uint32_t elden_usb_kdp_bus_gen(void);
extern int elden_usb_kdp_port_ready(void);

#define KDPF_MAGIC_0 'K'
#define KDPF_MAGIC_1 'D'
#define KDPF_MAGIC_2 'P'
#define KDPF_MAGIC_3 'F'
#define KDPF_VER     0x01u
#define KDPF_HDR_LEN 12u
#define KDPF_MAX_FRM 1518u

static struct {
    unsigned enabled;
    unsigned registered;
    unsigned reset_sec;
    unsigned rx_armed;
    uint32_t last_bus_gen;
    uint64_t last_rx_ns;
    uint8_t  hdr[KDPF_HDR_LEN];
    uint32_t hdr_pos;
    uint16_t want_len;
    uint32_t want_crc;
    uint8_t  frame[KDPF_MAX_FRM];
    uint32_t frame_pos;
    uint32_t tx_frames;
    uint32_t rx_frames;
    uint32_t crc_errors;
    uint32_t auto_resets;
} gEldenKdp;

/* Pure-scalar CRC32 fallback if _z_crc32 is unavailable. */
static uint32_t elden_crc32(const uint8_t *buf, uint32_t len)
{
    if (&z_crc32) {
        return z_crc32(0u, buf, len);
    }
    uint32_t crc = 0xffffffffu;
    for (uint32_t i = 0; i < len; ++i) {
        crc ^= buf[i];
        for (unsigned b = 0; b < 8u; ++b) {
            uint32_t mask = (uint32_t)-(int32_t)(crc & 1u);
            crc = (crc >> 1) ^ (0xedb88320u & mask);
        }
    }
    return ~crc;
}

static uint64_t elden_now_ns(void)
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns;
}

static void elden_kdp_parser_reset(void)
{
    gEldenKdp.hdr_pos = 0;
    gEldenKdp.want_len = 0;
    gEldenKdp.want_crc = 0;
    gEldenKdp.frame_pos = 0;
}

static void elden_kdp_tx(void *pkt, unsigned int pkt_len)
{
    if (!gEldenKdp.enabled || !pkt || pkt_len == 0 || pkt_len > KDPF_MAX_FRM) {
        return;
    }
    uint8_t hdr[KDPF_HDR_LEN];
    uint32_t crc = elden_crc32((const uint8_t *)pkt, pkt_len);
    hdr[0] = KDPF_MAGIC_0;
    hdr[1] = KDPF_MAGIC_1;
    hdr[2] = KDPF_MAGIC_2;
    hdr[3] = KDPF_MAGIC_3;
    hdr[4] = KDPF_VER;
    hdr[5] = 0u;
    hdr[6] = (uint8_t)(pkt_len & 0xffu);
    hdr[7] = (uint8_t)((pkt_len >> 8) & 0xffu);
    hdr[8] = (uint8_t)(crc & 0xffu);
    hdr[9] = (uint8_t)((crc >> 8) & 0xffu);
    hdr[10] = (uint8_t)((crc >> 16) & 0xffu);
    hdr[11] = (uint8_t)((crc >> 24) & 0xffu);

    const uint8_t *parts[2] = { hdr, (const uint8_t *)pkt };
    size_t lens[2] = { KDPF_HDR_LEN, (size_t)pkt_len };
    for (unsigned p = 0; p < 2u; ++p) {
        size_t sent = 0;
        unsigned spins = 0;
        while (sent < lens[p] && spins < 5000u) {
            elden_usb_kdp_poll();
            size_t n = elden_usb_kdp_tx_write(parts[p] + sent, lens[p] - sent);
            sent += n;
            if (sent < lens[p]) {
                IODelay(50);
                ++spins;
            }
        }
    }
    for (unsigned flush = 0; flush < 16u; ++flush) {
        elden_usb_kdp_poll();
        IODelay(50);
    }
    ++gEldenKdp.tx_frames;
}

static int elden_kdp_feed_byte(uint8_t b)
{
    if (gEldenKdp.want_len == 0) {
        if (gEldenKdp.hdr_pos == 0 && b != KDPF_MAGIC_0) return 0;
        if (gEldenKdp.hdr_pos == 1 && b != KDPF_MAGIC_1) {
            gEldenKdp.hdr_pos = (b == KDPF_MAGIC_0) ? 1u : 0u;
            return 0;
        }
        if (gEldenKdp.hdr_pos == 2 && b != KDPF_MAGIC_2) {
            gEldenKdp.hdr_pos = (b == KDPF_MAGIC_0) ? 1u : 0u;
            return 0;
        }
        if (gEldenKdp.hdr_pos == 3 && b != KDPF_MAGIC_3) {
            gEldenKdp.hdr_pos = (b == KDPF_MAGIC_0) ? 1u : 0u;
            return 0;
        }
        gEldenKdp.hdr[gEldenKdp.hdr_pos++] = b;
        if (gEldenKdp.hdr_pos < KDPF_HDR_LEN) {
            return 0;
        }
        uint8_t ver = gEldenKdp.hdr[4];
        uint16_t len = (uint16_t)gEldenKdp.hdr[6] | ((uint16_t)gEldenKdp.hdr[7] << 8);
        uint32_t crc = (uint32_t)gEldenKdp.hdr[8] |
                       ((uint32_t)gEldenKdp.hdr[9] << 8) |
                       ((uint32_t)gEldenKdp.hdr[10] << 16) |
                       ((uint32_t)gEldenKdp.hdr[11] << 24);
        if (ver != KDPF_VER || len == 0 || len > KDPF_MAX_FRM) {
            elden_kdp_parser_reset();
            return 0;
        }
        gEldenKdp.want_len = len;
        gEldenKdp.want_crc = crc;
        gEldenKdp.frame_pos = 0;
        return 0;
    }

    gEldenKdp.frame[gEldenKdp.frame_pos++] = b;
    if (gEldenKdp.frame_pos < gEldenKdp.want_len) {
        return 0;
    }

    uint32_t calc = elden_crc32(gEldenKdp.frame, gEldenKdp.want_len);
    if (calc != gEldenKdp.want_crc) {
        ++gEldenKdp.crc_errors;
        elden_kdp_parser_reset();
        return 0;
    }
    return 1;
}

static void elden_kdp_rx(void *pkt, unsigned int *pkt_len, unsigned int timeout_ms)
{
    if (!pkt || !pkt_len) return;
    *pkt_len = 0;
    if (!gEldenKdp.enabled) return;

    gEldenKdp.rx_armed = 1u;
    uint64_t start_ns = elden_now_ns();
    if (gEldenKdp.last_rx_ns == 0) {
        gEldenKdp.last_rx_ns = start_ns;
    }
    uint64_t deadline_ns = start_ns + (uint64_t)timeout_ms * 1000000ULL;

    for (;;) {
        uint32_t gen = elden_usb_kdp_bus_gen();
        if (gen != gEldenKdp.last_bus_gen) {
            gEldenKdp.last_bus_gen = gen;
            elden_kdp_parser_reset();
        }

        elden_usb_kdp_poll();

        uint8_t tmp[128];
        size_t n = elden_usb_kdp_rx_read(tmp, sizeof(tmp));
        for (size_t i = 0; i < n; ++i) {
            if (elden_kdp_feed_byte(tmp[i])) {
                uint16_t flen = gEldenKdp.want_len;
                uint8_t *dst = (uint8_t *)pkt;
                for (uint16_t k = 0; k < flen; ++k) {
                    dst[k] = gEldenKdp.frame[k];
                }
                *pkt_len = flen;
                ++gEldenKdp.rx_frames;
                gEldenKdp.last_rx_ns = elden_now_ns();
                elden_kdp_parser_reset();
                return;
            }
        }

        uint64_t now_ns = elden_now_ns();
        if (now_ns >= deadline_ns) {
            if (gEldenKdp.reset_sec > 0 &&
                (now_ns - gEldenKdp.last_rx_ns) >= (uint64_t)gEldenKdp.reset_sec * 1000000000ULL) {
                gEldenKdp.rx_armed = 0u;
                elden_kdp_parser_reset();
                ++gEldenKdp.auto_resets;
            }
            return;
        }
        IODelay(100);
    }
}

int elden_kdp_net_init(void)
{
    unsigned ekdp = 0;
    if (!PE_parse_boot_argn("ekdp", &ekdp, sizeof(ekdp)) || ekdp != 1u) {
        return 0; /* default-off */
    }
    if (!&kdp_register_send_receive || !&kdp_register_link ||
        !&kdp_set_ip_and_mac_addresses || !&kdp_en_send_pkt) {
        return -1;
    }

    unsigned reset_sec = 10u;
    PE_parse_boot_argn("ekdp-reset", &reset_sec, sizeof(reset_sec));
    gEldenKdp.reset_sec = reset_sec;
    gEldenKdp.last_bus_gen = elden_usb_kdp_bus_gen();
    gEldenKdp.last_rx_ns = 0;
    elden_kdp_parser_reset();

    kdp_register_link(NULL, NULL);
    kdp_register_send_receive(elden_kdp_tx, elden_kdp_rx);
    if (kdp_en_send_pkt != elden_kdp_tx) {
        return -2;
    }

    struct kdp_in_addr ip;
    ip.s_addr = 0x0200000au; /* 10.0.0.2 */
    struct kdp_ether_addr mac = {{ 0x02u, 0x42u, 0xacu, 0x11u, 0x00u, 0x02u }};
    kdp_set_ip_and_mac_addresses(&ip, &mac);

    gEldenKdp.enabled = 1u;
    gEldenKdp.registered = 1u;
    return 1;
}

int elden_kdp_net_active(void)
{
    return (int)gEldenKdp.registered;
}

void elden_kdp_net_stats(uint32_t *tx, uint32_t *rx, uint32_t *crc_err, uint32_t *resets)
{
    if (tx) *tx = gEldenKdp.tx_frames;
    if (rx) *rx = gEldenKdp.rx_frames;
    if (crc_err) *crc_err = gEldenKdp.crc_errors;
    if (resets) *resets = gEldenKdp.auto_resets;
}
