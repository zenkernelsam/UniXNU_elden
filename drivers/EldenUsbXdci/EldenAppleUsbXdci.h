/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Y700-Elden (SM8750 / 21H461) Device-only AppleUSBXDCI (eusb=apple) C ABI. */
#pragma once
#include <stdint.h>

#define ELDEN_XDCI_DEFAULT_TIMEOUT_SEC    120u
#define ELDEN_XDCI_MIN_TIMEOUT_SEC        5u
#define ELDEN_XDCI_MAX_TIMEOUT_SEC        600u
#define ELDEN_XDCI_DEFAULT_AUTO_DELAY_SEC 15u

#ifdef __cplusplus
extern "C" {
#endif

int elden_usb_xdci_handoff(uint32_t timeout_sec);
void elden_usb_cdc_resume_after_xdci(void) __attribute__((weak_import));
extern volatile uint32_t elden_xdci_stats[24];

#ifdef __cplusplus
}
#endif
