/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Read-only SM8750 TSENS v2 temperature sampler (tsens0..tsens3).
 * Maps ONLY TM & SROT windows and performs zero register writes.
 */
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include "EldenTsensProbe.h"
#include "EldenTsensSymbols.h"

extern "C" {
void elden_usb_log_putc(char);
/* [0] stage (0=off,1=mapped,2=sampled,0x10+n=map error), [1] samples,
 * [2] enabled, [3..6] SROT versions, [7..10] SROT ctrl words */
volatile uint32_t elden_thermal_info[11];
volatile int32_t elden_thermal_mc[ELDEN_TSENS_CONTROLLERS][ELDEN_TSENS_SENSORS];
volatile uint32_t elden_thermal_over[ELDEN_TSENS_CONTROLLERS];
volatile int32_t elden_thermal_now[ELDEN_THERMAL_GROUPS];
volatile int32_t elden_thermal_peak[ELDEN_THERMAL_GROUPS];
/* R2-THM-03: Seqlock around elden_thermal_now[0..6] so cross-group reads never tear. */
volatile uint32_t elden_thermal_seq;
void elden_tsens_probe(void);
void elden_tsens_sample(void);
}

namespace {
struct Window {
    IOMemoryMap *map;
    volatile uint32_t *va;
};
Window gTm[ELDEN_TSENS_CONTROLLERS], gSrot[ELDEN_TSENS_CONTROLLERS];
uint32_t gCtrl[ELDEN_TSENS_CONTROLLERS];
bool gReady;
volatile uint8_t gBusy;
volatile uint64_t gLastSampleNs;

void report(const char *fmt, ...) {
    char buf[256];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    for (const char *p = buf; *p; ++p) elden_usb_log_putc(*p);
}

bool mapWindow(Window &w, uint64_t base) {
    IODeviceMemory *memory = IODeviceMemory::withRange(base, ELDEN_TSENS_WINDOW);
    w.map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (memory) memory->release();
    w.va = w.map ? reinterpret_cast<volatile uint32_t *>(w.map->getVirtualAddress()) : nullptr;
    return w.va != nullptr;
}

uint32_t rd(const Window &w, uint32_t reg) {
    uint32_t v = w.va[reg / 4u];
    __asm__ volatile("dsb sy" ::: "memory");
    return v;
}

void sampleTemperatures() {
    int32_t mc[ELDEN_TSENS_CONTROLLERS][ELDEN_TSENS_SENSORS];
    for (unsigned c = 0; c < ELDEN_TSENS_CONTROLLERS; ++c) {
        uint32_t upper = 0, critical = 0;
        const unsigned n = elden_tsens_sensor_count[c];
        for (unsigned s = 0; s < ELDEN_TSENS_SENSORS; ++s) {
            mc[c][s] = ELDEN_THERMAL_NONE;
            if (s < n && elden_tsens_sensor_enabled(gCtrl[c], s)) {
                uint32_t status[ELDEN_TSENS_READ_TRIES];
                unsigned reads = 0;
                do {
                    status[reads] = rd(gTm[c], ELDEN_TSENS_TM_STATUS + 4u * s);
                } while (!(status[reads++] & ELDEN_TSENS_STATUS_VALID) && reads < ELDEN_TSENS_READ_TRIES);
                int32_t value = ELDEN_THERMAL_NONE;
                if (elden_tsens_pick(status, reads, &value)) mc[c][s] = value;
                const uint32_t flags = (status[reads - 1] >> ELDEN_TSENS_STATUS_FLAGS_SHIFT) & ELDEN_TSENS_STATUS_FLAGS_MASK;
                if (flags & 4u) upper |= 1u << s;
                if (flags & 0x18u) critical |= 1u << s;
            }
            elden_thermal_mc[c][s] = mc[c][s];
        }
        elden_thermal_over[c] = upper | (critical << 16);
    }
    int32_t now[ELDEN_THERMAL_GROUPS];
    elden_tsens_groups(mc, now);
    const uint32_t seq = __atomic_load_n(&elden_thermal_seq, __ATOMIC_RELAXED);
    __atomic_store_n(&elden_thermal_seq, seq + 1u, __ATOMIC_RELEASE);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    for (unsigned g = 0; g < ELDEN_THERMAL_GROUPS; ++g) {
        elden_thermal_now[g] = now[g];
        if (now[g] != ELDEN_THERMAL_NONE &&
            (elden_thermal_peak[g] == ELDEN_THERMAL_NONE || now[g] > elden_thermal_peak[g])) {
            elden_thermal_peak[g] = now[g];
        }
    }
    __atomic_store_n(&elden_thermal_seq, seq + 2u, __ATOMIC_RELEASE);
}
} // namespace

extern "C" void elden_tsens_probe(void) {
    if (gReady || elden_thermal_info[0]) return;
    unsigned enable = 1u;
    PE_parse_boot_argn("elden-tsens", &enable, sizeof(enable));
    elden_thermal_info[2] = enable;
    if (enable == 0u) return;
    for (unsigned g = 0; g < ELDEN_THERMAL_GROUPS; ++g) {
        elden_thermal_now[g] = elden_thermal_peak[g] = ELDEN_THERMAL_NONE;
    }
    for (unsigned c = 0; c < ELDEN_TSENS_CONTROLLERS; ++c) {
        if (!mapWindow(gTm[c], elden_tsens_tm_base[c])) {
            elden_thermal_info[0] = 0x10u + c;
            return;
        }
        if (!mapWindow(gSrot[c], elden_tsens_srot_base[c])) {
            elden_thermal_info[0] = 0x14u + c;
            return;
        }
        elden_thermal_info[3 + c] = rd(gSrot[c], ELDEN_TSENS_SROT_VERSION);
        gCtrl[c] = rd(gSrot[c], ELDEN_TSENS_SROT_CTRL);
        elden_thermal_info[7 + c] = gCtrl[c];
    }
    gReady = true;
    elden_thermal_info[0] = 1u;
    elden_tsens_sample();
    report("\nELDEN_TSENS ready stage=%u ctrl=%x/%x/%x/%x cpu_d0=%d cpu_d1=%d gpu=%d writes=0\n",
           elden_thermal_info[0], gCtrl[0], gCtrl[1], gCtrl[2], gCtrl[3],
           elden_thermal_now[ELDEN_THERMAL_GROUP_CPU_D0],
           elden_thermal_now[ELDEN_THERMAL_GROUP_CPU_D1],
           elden_thermal_now[ELDEN_THERMAL_GROUP_GPU]);
}

extern "C" void elden_tsens_sample(void) {
    if (!gReady) return;
    /* C-14: 100 ms cache window + <=5x IOSleep(1) on gBusy contention (no IODelay spin). */
    uint64_t nowNs = 0ULL;
    absolutetime_to_nanoseconds(mach_absolute_time(), &nowNs);
    const uint64_t lastNs = __atomic_load_n(&gLastSampleNs, __ATOMIC_ACQUIRE);
    if (elden_thermal_info[0] == 2u && lastNs != 0ULL && nowNs >= lastNs && (nowNs - lastNs) < 100000000ULL) {
        return;
    }
    unsigned waited = 0u;
    while (__atomic_exchange_n(&gBusy, 1u, __ATOMIC_ACQ_REL)) {
        if (elden_thermal_info[0] == 2u) {
            const uint64_t freshNs = __atomic_load_n(&gLastSampleNs, __ATOMIC_ACQUIRE);
            absolutetime_to_nanoseconds(mach_absolute_time(), &nowNs);
            if (freshNs != 0ULL && nowNs >= freshNs && (nowNs - freshNs) < 100000000ULL) return;
        }
        if (++waited > 5u) return;
        IOSleep(1);
    }
    absolutetime_to_nanoseconds(mach_absolute_time(), &nowNs);
    const uint64_t prevNs = __atomic_load_n(&gLastSampleNs, __ATOMIC_ACQUIRE);
    if (elden_thermal_info[0] == 2u && prevNs != 0ULL && nowNs >= prevNs && (nowNs - prevNs) < 100000000ULL) {
        __atomic_store_n(&gBusy, 0u, __ATOMIC_RELEASE);
        return;
    }
    sampleTemperatures();
    __atomic_store_n(&gLastSampleNs, nowNs, __ATOMIC_RELEASE);
    elden_thermal_info[0] = 2u;
    elden_thermal_info[1] = elden_thermal_info[1] + 1u;
    __atomic_store_n(&gBusy, 0u, __ATOMIC_RELEASE);
}
