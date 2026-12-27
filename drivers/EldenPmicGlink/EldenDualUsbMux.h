/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.1D: Pure PD data-mux switching on TLMM GPIO 29 (NO OPLUS ChargeLevers,
 * NO WCD9390, NO GPIO 61) + UCSI -9 mV voltage jitter deduplication.
 */
#ifndef ELDEN_DUAL_USB_MUX_H
#define ELDEN_DUAL_USB_MUX_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_DUAL_USB_MUX_GPIO         29U
#define ELDEN_DUAL_USB_MUX_ALT_MASK     0x3cU
#define ELDEN_DUAL_USB_MUX_ISLAND_MASK  0x1800U
#define ELDEN_DUAL_USB_MUX_ISLAND_VAL   0x0800U
#define ELDEN_DUAL_USB_MUX_OE_BIT       0x200U
#define ELDEN_UCSI_DEDUP_MV             9U

typedef struct {
    void *ctx;
    uint32_t (*read_ctl)(void *ctx);
    uint32_t (*read_io)(void *ctx);
    void (*write_ctl)(void *ctx, uint32_t val);
    void (*write_io)(void *ctx, uint32_t val);
    void (*sleep_ms)(void *ctx, uint32_t ms);
} EldenDualUsbMuxIo;

typedef struct {
    bool     valid;
    uint32_t last_mv;
    uint32_t last_rdo;
    uint8_t  last_connected;
    uint8_t  last_power_mode;
} EldenUcsiDedup;

/* Returns 1 on verified switch, 0 if refused/invalid. */
int elden_dual_usb_select_mux(const EldenDualUsbMuxIo *io, uint32_t port_id);

/* Returns true if notification should be forwarded, false if suppressed as <= 9 mV jitter. */
bool elden_ucsi_voltage_dedup(EldenUcsiDedup *d, uint32_t mv, uint32_t rdo,
                              uint8_t connected, uint8_t power_mode);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DUAL_USB_MUX_H */
