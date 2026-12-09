// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 47 Pack #39: Pure-scalar coordination & screen-off backoff helpers for
// Lenovo Y700 Elden (TB322FC / SM8750) physical Power/Volume buttons.
//
// Hardware mapping (read-only SPMI v7.2 INT_RT_STS 0x10 only, 0 PMIC writes):
//   - Power:       PMK8550 SID 0 pon_hlos@1300 (PPID 0x013) INT_RT_STS bit 7 (active-high)
//   - Volume Down: PMK8550 SID 0 pon_hlos@1300 (PPID 0x013) INT_RT_STS bit 6 (active-high)
//   - Volume Up:   PM8550  SID 1 pinctrl@8800 gpio6 (PPID 0x18D) INT_RT_STS bit 0 (active-low)
//
// Safety invariants:
//   - Default-OFF behind boot-arg elden-phys-btn=0 (+0 B boot-args).
//   - Pure scalar ARM64: 0 FP/SIMD, 0 OSObject subclass, 0 __DATA,__mod_init_func.
//   - Zero charging PMIC touches; zero reentrancy conflict with EldenNvt36536 DT2W
//     or elden_hid_request_power().
#pragma once

#include <stdbool.h>
#include <stdint.h>

static constexpr unsigned kEldenPhysBtnDefault = 1u; // Wave 48-S1 promoted default-ON (elden-phys-btn=0 fuse)
static constexpr uint32_t kEldenPhysBtnMaskValid = 0x0eu;
static constexpr uint32_t kEldenPhysBtnReportPower = (1u << 1);
static constexpr uint32_t kEldenPhysBtnReportVolUp = (1u << 2);
static constexpr uint32_t kEldenPhysBtnReportVolDown = (1u << 3);

static constexpr unsigned kEldenPhysBtnActivePollMs = 20u;
static constexpr unsigned kEldenPhysBtnSleepPollMs = 80u;

struct EldenPhysBtnCoordState {
    uint32_t v2Enabled;
    uint32_t physMask;
    uint32_t virtMask;
    uint32_t lastDispatchedMask;
    uint32_t lastPollWasSleep;
    uint32_t sleepPolls;
    uint32_t snapBacks;
    uint32_t dt2wSuppressed;
    uint32_t virtConflictSkipped;
    uint32_t mergedDispatches;
};

static inline uint32_t elden_phys_btn_compute_merged(uint32_t physMask, uint32_t virtMask) {
    return (physMask | virtMask) & kEldenPhysBtnMaskValid;
}

static inline unsigned elden_phys_btn_next_poll_ms(
    bool v2Enabled,
    bool screenOff,
    uint32_t stableMask,
    unsigned candidateTicks,
    uint32_t rawMask
) {
    if (!v2Enabled || !screenOff) {
        return kEldenPhysBtnActivePollMs;
    }
    if ((stableMask & kEldenPhysBtnMaskValid) != 0u ||
        candidateTicks != 0u ||
        (rawMask & kEldenPhysBtnMaskValid) != 0u) {
        return kEldenPhysBtnActivePollMs;
    }
    return kEldenPhysBtnSleepPollMs;
}

static inline bool elden_phys_btn_should_stamp_wake(
    bool v2Enabled,
    uint32_t oldStableMask,
    uint32_t newStableMask,
    uint32_t screenOffState
) {
    if (!v2Enabled) {
        return false;
    }
    if ((screenOffState & 1u) == 0u) {
        return false;
    }
    const bool wasDown = (oldStableMask & kEldenPhysBtnReportPower) != 0u;
    const bool isDown = (newStableMask & kEldenPhysBtnReportPower) != 0u;
    return (!wasDown && isDown);
}

static inline bool elden_phys_btn_allow_dt2w_wake(bool v2Enabled, uint32_t physMask) {
    if (!v2Enabled) {
        return true;
    }
    return (physMask & kEldenPhysBtnReportPower) == 0u;
}
