/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 16.2B/C pure-offline ASan/UBSan tests:
 *   1. EldenUsbThermal/Policy.c returns EldenThermalHigh when mc > 130048 (>130.048 C).
 *   2. EldenAudioSafetyGate.c detects per-channel alternating stereo DC rails (+32767/-32767)
 *      and +-1 LSB jitter without cancellation, while keeping default locked policy silent.
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "drivers/EldenUsbThermal/Policy.h"
#include "drivers/EldenAudio/EldenAudioSafetyGate.h"

static void test_usb_thermal_overtemp(void) {
    assert(elden_usb_thermal_decision(1, true, 130049, false, 0) == EldenThermalHigh);
    assert(elden_usb_thermal_decision(2, true, 150000, true, 3000) == EldenThermalHigh);
    assert(elden_usb_thermal_decision(1, true, -40961, false, 0) == EldenThermalKeep);
    assert(elden_usb_thermal_decision(1, false, 150000, false, 0) == EldenThermalKeep);
    printf("[PASS] test_usb_thermal_overtemp\n");
}

static void test_audio_per_channel_dc_and_jitter(void) {
    EldenAudioGatePolicy def = elden_audio_default_locked_policy();
    assert(def.audio_out_enabled == 0U);
    assert(!def.attended_unlock);

    EldenAudioGate g;
    EldenAudioGatePolicy p = def;
    p.audio_out_enabled = 1U;
    p.attended_unlock = true;
    p.max_dc_run_samples = 64U;
    p.max_burst_frames = 4096U;

    /* 1. Alternating stereo full-scale rails (+32767, -32767) must trip DC fault (no L+R cancellation). */
    assert(elden_audio_gate_init(&g, &p) == EldenAudioOk);
    int16_t stereo_dc[64];
    int16_t out[64];
    size_t out_n = 0;
    for (size_t i = 0; i < 64; ++i) stereo_dc[i] = (i & 1U) ? -32767 : 32767;
    int rc = elden_audio_gate_process_frame(&g, stereo_dc, 64, out, &out_n);
    assert(rc == EldenAudioErrDcFault);
    assert(out_n == 0U);
    assert(g.stats.dc_fault_latched);

    /* 2. +-1 LSB jitter around 12000 (< 16384 mean limit) must still trip consecutive DC run per channel. */
    assert(elden_audio_gate_init(&g, &p) == EldenAudioOk);
    int16_t jitter[160];
    int16_t out_j[160];
    for (size_t i = 0; i < 160; ++i) {
        int16_t base = (i & 1U) ? -12000 : 12000;
        jitter[i] = (int16_t)(base + (((i >> 1) & 1U) ? 1 : 0));
    }
    rc = elden_audio_gate_process_frame(&g, jitter, 160, out_j, &out_n);
    assert(rc == EldenAudioErrDcFault);
    assert(out_n == 0U);
    assert(g.stats.dc_fault_latched);
    printf("[PASS] test_audio_per_channel_dc_and_jitter\n");
}

int main(void) {
    test_usb_thermal_overtemp();
    test_audio_per_channel_dc_and_jitter();
    printf("ALL GOAL 16.2B/C OFFLINE HOST TESTS PASSED\n");
    return 0;
}
