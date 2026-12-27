/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenDualUsbMux.h"

int elden_dual_usb_select_mux(const EldenDualUsbMuxIo *io, uint32_t port_id) {
    if (!io || !io->read_ctl || !io->read_io || !io->write_ctl || !io->write_io) return 0;
    if (port_id != 1U && port_id != 2U) return 0;

    uint32_t ctl = io->read_ctl(io->ctx);
    /* Refuse alternate-function or island-owned pins. */
    if ((ctl & ELDEN_DUAL_USB_MUX_ALT_MASK) != 0U) return 0;
    if ((ctl & ELDEN_DUAL_USB_MUX_ISLAND_MASK) == ELDEN_DUAL_USB_MUX_ISLAND_VAL) return 0;

    uint32_t level = (port_id - 1U) << 1; /* C1 -> 0 (LOW), C2 -> 2 (HIGH) */
    if ((ctl & ELDEN_DUAL_USB_MUX_OE_BIT) != 0U && (io->read_io(io->ctx) & 2U) == level) {
        return 1;
    }
    io->write_io(io->ctx, level);
    io->write_ctl(io->ctx, ctl | ELDEN_DUAL_USB_MUX_OE_BIT);
    if (io->sleep_ms) io->sleep_ms(io->ctx, 10U);

    uint32_t ctl_after = io->read_ctl(io->ctx);
    uint32_t io_after = io->read_io(io->ctx);
    return ((ctl_after & (ELDEN_DUAL_USB_MUX_OE_BIT | ELDEN_DUAL_USB_MUX_ALT_MASK)) ==
            ELDEN_DUAL_USB_MUX_OE_BIT) && ((io_after & 2U) == level) ? 1 : 0;
}

bool elden_ucsi_voltage_dedup(EldenUcsiDedup *d, uint32_t mv, uint32_t rdo,
                              uint8_t connected, uint8_t power_mode) {
    if (!d) return true;
    if (d->valid &&
        d->last_connected == connected &&
        d->last_power_mode == power_mode &&
        d->last_rdo == rdo) {
        uint32_t diff = (mv >= d->last_mv) ? (mv - d->last_mv) : (d->last_mv - mv);
        if (diff <= ELDEN_UCSI_DEDUP_MV) {
            return false;
        }
    }
    d->valid = true;
    d->last_mv = mv;
    d->last_rdo = rdo;
    d->last_connected = connected;
    d->last_power_mode = power_mode;
    return true;
}
