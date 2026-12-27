#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include "EldenAudioPaWatchdog.h"

int main(void) {
    EldenAudioPaWatchdog w;
    bool clamped = false;

    /* Default gain 0 sentinel selects -20 dB and starts muted */
    assert(elden_aw88461_wdt_init(&w, 0, 1000) == EldenPaWdtOk);
    assert(w.gain_mb == -2000 && w.muted && !w.fault_latched && !w.stall_latched);

    /* Hard cap -12 dB enforces clamp on 0, +6 dB, INT32_MAX */
    assert(elden_aw88461_clamp_gain_mb(-2000, &clamped) == -2000 && !clamped);
    assert(elden_aw88461_clamp_gain_mb(-1200, &clamped) == -1200 && !clamped);
    assert(elden_aw88461_clamp_gain_mb(-1199, &clamped) == -1200 && clamped);
    assert(elden_aw88461_clamp_gain_mb(0, &clamped) == -1200 && clamped);
    assert(elden_aw88461_clamp_gain_mb(INT_MAX, &clamped) == -1200 && clamped);
    assert(elden_aw88461_clamp_gain_mb(-12000, &clamped) == -9600 && clamped);

    assert(elden_aw88461_wdt_set_gain(&w, 600, &clamped) == EldenPaWdtOk);
    assert(w.gain_mb == -1200 && clamped);

    /* 50 ms fault poll cadence */
    assert(!elden_aw88461_wdt_poll_due(&w, 1049));
    assert(elden_aw88461_wdt_poll_due(&w, 1050));
    assert(elden_aw88461_wdt_record_poll(&w, 1050, 0) == EldenPaWdtOk);
    assert(!elden_aw88461_wdt_poll_due(&w, 1099));
    assert(elden_aw88461_wdt_poll_due(&w, 1100));

    /* 200 ms PCM stall auto-mute latch */
    w.muted = false;
    assert(elden_aw88461_wdt_tick_pcm(&w, 1100, 480, true) == EldenPaWdtOk);
    assert(elden_aw88461_wdt_tick_pcm(&w, 1299, 480, true) == EldenPaWdtOk);
    assert(!w.muted);
    assert(elden_aw88461_wdt_tick_pcm(&w, 1300, 480, true) == EldenPaWdtErrStallMute);
    assert(w.muted && w.stall_latched && w.stall_trips == 1);
    /* Still latched even if frames resume */
    assert(elden_aw88461_wdt_tick_pcm(&w, 1350, 960, true) == EldenPaWdtErrStallMute);

    /* Explicit reset keeps muted until hardware confirmed ready */
    elden_aw88461_wdt_reset_muted(&w, 1400);
    assert(w.muted && !w.stall_latched && !w.fault_latched);

    /* Fault register non-zero latches immediate mute */
    w.muted = false;
    assert(elden_aw88461_wdt_record_poll(&w, 1450, 0x04U) == EldenPaWdtErrFaultMute);
    assert(w.muted && w.fault_latched && w.fault_trips == 1);
    assert(elden_aw88461_wdt_record_poll(&w, 1500, 0x00U) == EldenPaWdtErrFaultMute);
    assert(elden_aw88461_wdt_tick_pcm(&w, 1510, 2000, true) == EldenPaWdtErrFaultMute);

    /* Null checks */
    assert(elden_aw88461_wdt_init(NULL, 0, 0) == EldenPaWdtErrBadArg);
    assert(elden_aw88461_wdt_record_poll(NULL, 0, 0) == EldenPaWdtErrBadArg);
    assert(elden_aw88461_wdt_tick_pcm(NULL, 0, 0, true) == EldenPaWdtErrBadArg);

    puts("PASS: TestEldenAudioPaWatchdog");
    return 0;
}
