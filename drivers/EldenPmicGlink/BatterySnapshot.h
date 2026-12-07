/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include "ChargePoll.h"
#ifdef __cplusplus
extern "C" {
#endif

/* Profile 1 is the stock Lenovo scalar interface: capacity in 0.01%,
 * aggregate voltage/current/charge in uV/uA/uAh, temperature in 0.01 C.
 * It must be qualified against OEM Android before publishing to powerd.
 * The vendor FG1/FG2 scalars are deliberately not converted by this profile.
 */
typedef struct {
    uint32_t profile;
    int current_multiplier; /* +1 raw charging-positive; -1 raw discharge-positive */
    uint32_t max_age_ms;
} EldenBatteryContract;

enum EldenBatteryOptional {
    EldenBatteryCounterKnown=1u<<0, EldenBatteryFullKnown=1u<<1,
    EldenBatteryDesignKnown=1u<<2, EldenBatteryCyclesKnown=1u<<3,
    EldenBatteryTimeKnown=1u<<4, EldenBatteryHealthKnown=1u<<5
};
typedef struct {
    uint32_t epoch, cycle, optional;
    int percent, voltage_mv, current_ma, temperature_centi_c;
    int remaining_mah, full_mah, design_mah, cycles, time_remaining_min, health;
    bool present, external, charging_enabled, input_suspended;
    /* Input remains usable while the battery is held at a protection limit
     * or bypass is selected. Battery permission is a separate decision. */
    bool external_charge_capable;
    bool charging, fully_charged, warn, critical;
} EldenBatterySnapshot;

enum {
    EldenBatteryOk=0, EldenBatteryArgument=-1, EldenBatteryUnqualified=-2,
    EldenBatteryStale=-3, EldenBatteryMissing=-4, EldenBatteryInvalid=-5,
    EldenBatterySettling=-6
};
/* Single complete poll cycle, no averaging of the two differently sized cells.
 * Failure leaves out unchanged, so callers cannot publish an invented zero SOC.
 */
int elden_battery_snapshot(const EldenChargeRawSnapshot *raw,
    const EldenBatteryContract *contract, uint64_t age_ms, EldenBatterySnapshot *out);
typedef struct {
    uint32_t epoch,last_cycle;
    unsigned confirmations;
    EldenBatterySnapshot previous;
} EldenBatteryGate;
void elden_battery_gate_reset(EldenBatteryGate *gate);
/* TB322FC's first complete firmware replies can still contain the aggregate
 * defaults 50%/4V/4A/25C. Require independent gauge agreement and two fresh
 * coherent cycles before publishing. Gauges are never averaged/substituted. */
int elden_battery_gate_update(EldenBatteryGate *gate,const EldenChargeRawSnapshot *raw,
    const EldenBatteryContract *contract,uint64_t age_ms,EldenBatterySnapshot *out);

/* Read-only AC plug/unplug & transient 1->0 PD dropout debounce (UniXNU-sheng PR #174).
 * Holds confirmed AC=1 across transient 1->0 dropouts until 2 spaced confirmations
 * (>= 350 ms apart) unless UCSI explicitly reports port disconnect. Zero PMIC writes. */
enum {
    ELDEN_AC_DEBOUNCE_CONFIRMS = 2u,
    ELDEN_AC_DEBOUNCE_MIN_STEP_MS = 350u,
    ELDEN_AC_DEBOUNCE_STEP_MS = 500u
};
enum {
    EldenAcDebounceUnknown = 0,
    EldenAcDebounceStable = 1,
    EldenAcDebouncePending = 2
};
typedef struct {
    int known;
    int effective;
    unsigned confirms;
    int drop_pending;
    uint64_t drop_start_ms;
    uint64_t last_confirm_ms;
} EldenAcDebounce;
void elden_ac_debounce_init(EldenAcDebounce *d);
int elden_ac_debounce(EldenAcDebounce *d,int external_known,int raw_external,
                      int ucsi_disconnected,uint64_t now_ms,int *effective_out);
#ifdef __cplusplus
}
#endif
