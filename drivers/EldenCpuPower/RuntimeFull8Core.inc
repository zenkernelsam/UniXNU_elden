/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Continuous 8-core SM8750P SCMI load-aware DVFS governor (ecp=4 / mode 4).
 * G14-GB2 / G14-M6: Unlocks full NCC0 (CPU0-5 Silver) up to 3532.8 MHz and
 * NCC1 (CPU6-7 Prime) up to 4320.0 MHz in Daily Mode (no USB RPC requirement),
 * guarded by live TSENS 85 C passive thermal ceiling (with 3 C hysteresis)
 * and <= 45.0 C battery thermal cutoff. */
extern "C" volatile uint32_t elden_screen_off_state __attribute__((weak_import));
extern "C" volatile uint32_t elden_gpu_dcvs_last_busy __attribute__((weak_import));
extern "C" volatile uint32_t native_touch_count __attribute__((weak_import));
volatile uint32_t elden_key_event_seq = 0u;
volatile uint32_t elden_exec_launch_seq = 0u;
extern "C" void elden_cpu_governor_wake_touch(void) {
    thread_wakeup((event_t)&native_touch_seq);
}
extern "C" int32_t arm64_icache_pipt_state __attribute__((weak_import));
extern "C" void elden_psci_inhibit_cl5(int delta) __attribute__((weak_import));
#define ELDEN_TSENS_SYM_ATTR __attribute__((weak_import))
#include "EldenTsensSymbols.h"
#include "MemlatPolicy.h"
#include "Sm8750Rpmh.h"
#undef ELDEN_TSENS_SYM_ATTR
extern "C" int Sm8750RpmhWriteActive(const Sm8750RpmhIo *drv2, const Sm8750RpmhCmd *cmds, unsigned n,
    uint32_t wait_mask, Sm8750RpmhResult *result) __attribute__((weak_import));
struct ScmiCl5Guard {
    ScmiCl5Guard() { if (elden_psci_inhibit_cl5) elden_psci_inhibit_cl5(1); }
    ~ScmiCl5Guard() { if (elden_psci_inhibit_cl5) elden_psci_inhibit_cl5(-1); }
};
static uint32_t govPeakKhz[2], govMinKhz[2];
static uint8_t govThermalStage[2];
static int32_t govLastCpuMc[3];
static uint8_t govPerfMode;
static uint8_t govSilverSmooth = 1u;
static uint8_t govPrimeDamped = 1u;
static uint32_t govDampedRelMs = 1000u;
static uint8_t govScTurbo = 0u;
static uint32_t govMcCap1Khz = 3801600u;
static uint32_t govScTurboGateMc = 85000u;
static uint8_t govFastMode = 0u;
static uint8_t govQuietMode = 0u;
static uint8_t govThermalProfileId = 0u; /* 0=85/102 default base, 1=90/105 opt-in (Profile 2 removed) */
static uint8_t govAsymDvfs = 1u;         /* 1=500 us up / 5 ms down / 45 us all-idle */
static elden_cpufreq::TsensGlitchFilter govTsensFilter[2];
static uint64_t govScreenOffSinceMs = 0ULL;
static uint8_t govMemlatMode = 0u;
static uint32_t govMemlatIpm = 20000000u;
static uint32_t govTouchBurstMs = 180u;
static elden_cpufreq::TouchBurstState govTouchBurst;
static uint32_t govMemlatMs = 4u;
static bool govMemlatRunning = false;
static bool govMemlatOk[elden_memlat::kGroups];
static uint32_t govMemlatHw[elden_memlat::kGroups];
static uint8_t govCpuDdrMode = 0u;
static uint32_t govCpuDdrIb = elden_memlat::kDdr4761Vote;
static bool govCpuDdrActive = false;
static uint32_t govBcmAddr[5];
static uint8_t govBcmVcd[5];
static Sm8750RpmhResult govRpmhResult;
static uintptr_t govRpmhBase;
static uint32_t govPrimeDwellMs = 240u;
static uint64_t govThermalStepMs[2];
static uint64_t govDampedRelStepMs;
static int32_t govDampedPrevMc;
static elden_cpufreq::WorkloadSplit govWorkloadSplit;
static uint32_t govScTurboHits, govMcCapHits;
static uint8_t govLastBusyPct[8];
static uint32_t govLastProbeCpu, govLastProbeMhz;
static void governorDumpCpuIds(void) {
#if defined(__aarch64__)
    uint64_t midr=0, isar0=0, isar1=0, isar2=0, pfr0=0, pfr1=0;
    uint64_t mmfr0=0, mmfr1=0, mmfr2=0, ctr=0, sctlr=0, tcr=0, mair=0, actlr=0;
    __asm__ volatile("mrs %0, midr_el1" : "=r"(midr));
    __asm__ volatile("mrs %0, id_aa64isar0_el1" : "=r"(isar0));
    __asm__ volatile("mrs %0, id_aa64isar1_el1" : "=r"(isar1));
    __asm__ volatile("mrs %0, id_aa64isar2_el1" : "=r"(isar2));
    __asm__ volatile("mrs %0, id_aa64pfr0_el1" : "=r"(pfr0));
    __asm__ volatile("mrs %0, id_aa64pfr1_el1" : "=r"(pfr1));
    __asm__ volatile("mrs %0, id_aa64mmfr0_el1" : "=r"(mmfr0));
    __asm__ volatile("mrs %0, id_aa64mmfr1_el1" : "=r"(mmfr1));
    __asm__ volatile("mrs %0, id_aa64mmfr2_el1" : "=r"(mmfr2));
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    __asm__ volatile("mrs %0, sctlr_el1" : "=r"(sctlr));
    __asm__ volatile("mrs %0, tcr_el1" : "=r"(tcr));
    __asm__ volatile("mrs %0, mair_el1" : "=r"(mair));
    __asm__ volatile("mrs %0, actlr_el1" : "=r"(actlr));
    const int32_t pipt = (&arm64_icache_pipt_state != nullptr) ? arm64_icache_pipt_state : -99;
    report("\nELDEN_CPU_ID midr=0x%llx isar0=0x%llx isar1=0x%llx isar2=0x%llx pfr0=0x%llx pfr1=0x%llx\n",
        (unsigned long long)midr, (unsigned long long)isar0, (unsigned long long)isar1,
        (unsigned long long)isar2, (unsigned long long)pfr0, (unsigned long long)pfr1);
    report("\nELDEN_CPU_SYS mmfr0=0x%llx mmfr1=0x%llx mmfr2=0x%llx ctr=0x%llx sctlr=0x%llx tcr=0x%llx mair=0x%llx actlr=0x%llx pipt=%d\n",
        (unsigned long long)mmfr0, (unsigned long long)mmfr1, (unsigned long long)mmfr2,
        (unsigned long long)ctr, (unsigned long long)sctlr, (unsigned long long)tcr,
        (unsigned long long)mair, (unsigned long long)actlr, (int)pipt);
#endif
}
static void governorDumpDrv2BcamsReadOnly(void) {
    Window dbWin = {}, rscWin = {};
    if (!map(dbWin, 0x81C60000ULL, 0x20000u) || !map(rscWin, 0x16520000ULL, 0x10000u)) {
        if (dbWin.address) unmap(dbWin);
        if (rscWin.address) unmap(rscWin);
        report("\nELDEN_DRV2_BCM map-fail\n");
        return;
    }
    const uintptr_t dbBase = dbWin.address;
    const uint32_t magic = load(dbBase + 4u);
    static const char kNames[5][4] = { {'S','H','0',0}, {'S','H','1',0}, {'M','C','0',0}, {'A','C','V',0}, {'C','N','0',0} };
    uint32_t addrs[5] = {}, units[5] = {};
    uint16_t widths[5] = {};
    uint8_t vcds[5] = {};
    if (magic == 0x0C0330DBu) {
        for (unsigned s = 0; s < 8u; ++s) {
            const uint32_t hdrOff = 8u + s * 16u;
            const uint32_t h0 = load(dbBase + hdrOff);
            const uint32_t h1 = load(dbBase + hdrOff + 4u);
            const uint16_t slvId = (uint16_t)(h0 & 0xFFFFu);
            if (!slvId) break;
            if (slvId != 5u) continue;
            const uint32_t tableOff = 144u + ((h0 >> 16) & 0xFFFFu);
            const uint32_t dataOff = 144u + (h1 & 0xFFFFu);
            const uint32_t cnt = (h1 >> 16) & 0xFFFFu;
            for (unsigned e = 0; e < cnt; ++e) {
                const uint32_t eo = tableOff + e * 24u;
                if (eo + 24u > 0x20000u) break;
                const uint32_t w0 = load(dbBase + eo), w1 = load(dbBase + eo + 4u);
                const uint32_t addr = load(dbBase + eo + 16u);
                const uint32_t wAux = load(dbBase + eo + 20u);
                const uint32_t aLen = wAux & 0xFFFFu;
                const uint32_t aOff = dataOff + ((wAux >> 16) & 0xFFFFu);
                char nm[8];
                nm[0]=(char)(w0&0xff); nm[1]=(char)((w0>>8)&0xff); nm[2]=(char)((w0>>16)&0xff); nm[3]=(char)((w0>>24)&0xff);
                nm[4]=(char)(w1&0xff); nm[5]=(char)((w1>>8)&0xff); nm[6]=(char)((w1>>16)&0xff); nm[7]=(char)((w1>>24)&0xff);
                for (unsigned k = 0; k < 5u; ++k) {
                    if (nm[0]==kNames[k][0] && nm[1]==kNames[k][1] && nm[2]==kNames[k][2] && !nm[3] && !nm[4] && !nm[5] && !nm[6] && !nm[7]) {
                        addrs[k] = addr;
                        if (aLen >= 8u && aOff + 8u <= 0x20000u) {
                            units[k] = load(dbBase + aOff);
                            const uint32_t aux1 = load(dbBase + aOff + 4u);
                            widths[k] = (uint16_t)(aux1 & 0xFFFFu);
                            vcds[k] = (uint8_t)((aux1 >> 16) & 0xFFu);
                        }
                    }
                }
            }
        }
    }
    const uintptr_t rsc = rscWin.address;
    const uint32_t hw = load(rsc);
    const uint32_t major = (hw >> 16) & 0xFFu;
    const uint32_t ctrlOff = (major == 2u) ? 0x14u : 0x24u;
    const uint32_t msgOff = (major == 2u) ? 0x30u : 0x34u;
    const uint32_t stride = (major == 2u) ? 20u : 24u;
    for (unsigned k = 0; k < 5u; ++k) { govBcmAddr[k] = addrs[k]; govBcmVcd[k] = vcds[k]; }
    report("\nELDEN_DRV2_BCM magic=0x%x hw=0x%x SH0=0x%x(u=%u,w=%u,v=%u) SH1=0x%x(u=%u,w=%u,v=%u) MC0=0x%x(u=%u,w=%u,v=%u) ACV=0x%x(v=%u) CN0=0x%x\n",
        magic, hw, addrs[0], units[0], widths[0], vcds[0], addrs[1], units[1], widths[1], vcds[1],
        addrs[2], units[2], widths[2], vcds[2], addrs[3], vcds[3], addrs[4]);
    for (unsigned slot = 0; slot < 3u; ++slot) {
        const uint32_t b = 0xD00u + slot * 0x2A0u;
        const uint32_t ctl = load(rsc + b + ctrlOff);
        for (unsigned i = 0; i < 16u; ++i) {
            const uint32_t at = b + msgOff + i * stride;
            if (at + 12u > 0x10000u) break;
            const uint32_t addr = load(rsc + at + 4u);
            const uint32_t data = load(rsc + at + 8u);
            if (!addr) continue;
            for (unsigned k = 0; k < 5u; ++k) {
                if (addrs[k] && addr == addrs[k]) {
                    report("\nELDEN_DRV2_TCS slot=%u ctl=0x%x i=%u %c%c%c addr=0x%x data=0x%x\n",
                        slot, ctl, i, kNames[k][0], kNames[k][1], kNames[k][2], addr, data);
                }
            }
        }
    }
    unmap(rscWin);
    unmap(dbWin);
}
static uint32_t govRpmhRead(void *, uint32_t off) {
    return load(govRpmhBase + off);
}
static void govRpmhWrite(void *, uint32_t off, uint32_t val) {
    store(govRpmhBase + off, val);
}
static void govRpmhDelay(void *, unsigned us) {
    if (us >= 1000u) { IOSleep(us / 1000u); return; }
    const uint64_t hz = counterFrequency();
    if (!hz) { IOSleep(1); return; }
    const uint64_t start = counter(nullptr);
    const uint64_t wait = (hz * (uint64_t)us) / 1000000ULL;
    while (counter(nullptr) - start < wait) { __asm__ volatile("yield"); }
}
static int governorFull8ApplyCpuDdr(uint32_t mode, uint32_t ib) {
    if (!&Sm8750RpmhWriteActive) {
        report("\nELDEN_CPU_DDR mode=%u skipped: no Sm8750RpmhWriteActive\n", mode);
        return -95;
    }
    uint32_t addrs[4] = {}, datas[4] = {}, waitMask = 0u;
    const unsigned n = elden_memlat::packCpuDdrCmds(
        mode, govBcmAddr[0], govBcmAddr[1], govBcmAddr[2], govBcmAddr[3],
        govBcmVcd[0], govBcmVcd[1], govBcmVcd[2], ib, addrs, datas, &waitMask);
    if (!n) {
        report("\nELDEN_CPU_DDR mode=%u ib=0x%x invalid-addrs\n", mode, ib);
        return -22;
    }
    Window rscWin = {};
    if (!map(rscWin, 0x16520000ULL, 0x10000u)) {
        report("\nELDEN_CPU_DDR mode=%u map-fail\n", mode);
        return -12;
    }
    govRpmhBase = rscWin.address;
    Sm8750RpmhCmd cmds[4] = {};
    for (unsigned i = 0; i < n; ++i) { cmds[i].addr = addrs[i]; cmds[i].data = datas[i]; }
    const Sm8750RpmhIo rio = { nullptr, govRpmhRead, govRpmhWrite, govRpmhDelay };
    govRpmhResult = {};
    const int rc = Sm8750RpmhWriteActive(&rio, cmds, n, waitMask, &govRpmhResult);
    unmap(rscWin);
    govRpmhBase = 0u;
    report("\nELDEN_CPU_DDR mode=%u ib=0x%x rc=%d n=%u wait=0x%x tcs=%u st=0x%x step=%u\n",
        mode, ib, rc, n, waitMask, govRpmhResult.tcs, govRpmhResult.status, govRpmhResult.step);
    return rc;
}
static uint32_t governorFull8MeasureMhz(uint64_t hz) {
#if defined(__aarch64__)
    if (!hz) return 0u;
    uint64_t bestDt = UINT64_MAX;
    for (unsigned trial = 0u; trial < 3u; ++trial) {
        uint64_t t0 = 0ULL, t1 = 0ULL, acc = 0ULL, cnt = 12500ULL;
        __asm__ volatile(
            "isb\n\t"
            "mrs %0, cntvct_el0\n\t"
            "1:\n\t"
            "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t"
            "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t"
            "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t"
            "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t" "add %2, %2, #1\n\t"
            "subs %3, %3, #1\n\t"
            "b.ne 1b\n\t"
            "isb\n\t"
            "mrs %1, cntvct_el0\n\t"
            : "=&r"(t0), "=&r"(t1), "+r"(acc), "+r"(cnt)
            :
            : "cc", "memory");
        if (t1 > t0 && (t1 - t0) < bestDt) bestDt = t1 - t0;
    }
    if (!bestDt || bestDt == UINT64_MAX) return 0u;
    /* 12500 * 16 = 200,000 serial 1-cycle integer adds (pure scalar, 0 FP/SIMD).
     * MHz = (200000 * hz) / (bestDt * 1000000) = (hz / 5) / bestDt. */
    return (uint32_t)((hz / 5ULL) / bestDt);
#else
    (void)hz;
    return 0u;
#endif
}
static inline uint32_t governorFull8CurrentCpu(void) {
#if defined(__aarch64__)
    uint64_t mpidr = 0ULL;
    __asm__ volatile("mrs %0, mpidr_el1" : "=r"(mpidr));
    /* SM8750P MPIDR: Silver cpu0..5 = Aff2:0 Aff1:0..5, Prime cpu6..7 = Aff2:1 Aff1:0..1. */
    const uint32_t aff2 = (uint32_t)((mpidr >> 16) & 0xFFu);
    const uint32_t aff1 = (uint32_t)((mpidr >> 8) & 0xFFu);
    return (aff2 ? 6u : 0u) + aff1;
#else
    return 0u;
#endif
}
static volatile uint64_t govLastTsensSampleUs;
static uint64_t govLastBattOkTicks;
static int govLastBattTemp;
static uint32_t govLastBattEpoch, govBattGraceHits;
static Window govFcPages[4];
static uint64_t govFcPagePhys[4];
static unsigned govFcPageCount;
static uintptr_t govFcGetVa[2], govFcSetVa[2];
static bool govFcReady[2];
static uintptr_t governorFull8MapFcWord(uint64_t physAddr) {
    if (!physAddr || (physAddr & 3ULL)) return 0;
    const uint64_t page = physAddr & ~0xFFFULL;
    const uint64_t off = physAddr & 0xFFFULL;
    for (unsigned i = 0; i < govFcPageCount; ++i) {
        if (govFcPagePhys[i] == page && govFcPages[i].address) {
            return govFcPages[i].address + (uintptr_t)off;
        }
    }
    if (govFcPageCount >= 4u) return 0;
    Window w = {};
    if (!map(w, page, 0x1000u)) return 0;
    govFcPages[govFcPageCount] = w;
    govFcPagePhys[govFcPageCount] = page;
    ++govFcPageCount;
    return w.address + (uintptr_t)off;
}
static void governorFull8UnmapFcPages(void) {
    for (unsigned i = 0; i < govFcPageCount; ++i) unmap(govFcPages[i]);
    govFcPageCount = 0u;
    govFcGetVa[0] = govFcGetVa[1] = 0u;
    govFcSetVa[0] = govFcSetVa[1] = 0u;
    govFcReady[0] = govFcReady[1] = false;
}
static uint32_t governorFull8FcGet(void *, unsigned d) {
    return (d < 2u && govFcGetVa[d]) ? load(govFcGetVa[d]) : 0u;
}
static void governorFull8FcSet(void *, unsigned d, uint32_t value) {
    if (d < 2u && govFcSetVa[d]) store(govFcSetVa[d], value);
}
static bool governorFull8Message(void *ctx, uint32_t protocol, uint32_t message) {
    /* Read-only SCMI FastChannel discovery (PROTOCOL_MESSAGE_ATTRIBUTES=0x2,
     * PERF_DESCRIBE_FASTCHANNEL=0xB) for SM8750P NCC0/NCC1 telemetry. */
    if (protocol == scmi::kPerf && (message == 2u || message == 0xBu)) return true;
    /* Phase 4 (Track 4D): opt-in SCMI vendor protocol 0x80 ("MEMLAT"). */
    if (protocol == elden_memlat::kProtoVendor) {
        return elden_memlat::messageAllowed(govMemlatMode, protocol, message);
    }
    return governorMessage(ctx, protocol, message);
}
static scmi::Result governorFull8MemlatCmd(scmi::Perf *perf, uint32_t msg, uint32_t param,
                                           const uint32_t *buf, uint32_t n, uint32_t *value) {
    uint32_t in[4u + 16u] = {};
    if (n > 16u) n = 16u;
    in[0] = 0u;
    in[1] = elden_memlat::kAlgoWord0;
    in[2] = elden_memlat::kAlgoWord1;
    in[3] = param;
    for (uint32_t i = 0u; i < n; ++i) in[4u + i] = buf[i];
    uint32_t out[4] = {}, rxBytes = 0u;
    scmi::Result r = scmi::transfer(&perf->channel, elden_memlat::kProtoVendor, msg,
                                    in, 4u + n, out, 4u, &rxBytes);
    if (value && scmi::ok(r) && rxBytes >= 4u) *value = out[0];
    return r;
}
static void governorFull8MemlatVotes(scmi::Perf *perf, const char *when) {
    if (!perf || !govMemlatRunning) return;
    const elden_memlat::Group *groups = elden_memlat::sm8750Groups();
    report("\nELDEN_MEMLAT votes %s:", when);
    for (uint32_t g = 0u; g < elden_memlat::kGroups; ++g) {
        if (!govMemlatOk[g]) continue;
        report(" %s=", groups[g].name);
        for (uint32_t m = 0u; m < groups[g].monCount; ++m) {
            uint32_t req[3] = { govMemlatHw[g], m, 0u }, val = 0u;
            scmi::Result r = governorFull8MemlatCmd(perf, elden_memlat::kMsgGetParam,
                                                    elden_memlat::kParamGetCurFreq, req, 3u, &val);
            if (scmi::ok(r)) {
                report("%s%u", m ? "/" : "", (groups[g].maxVal > 1u) ? (val / 1000u) : val);
            } else {
                report("%s(%u/%d)", m ? "/" : "", (unsigned)r.error, r.status);
            }
        }
    }
    report("\n");
}
static void governorFull8ProbeAndStartMemlat(scmi::Perf *perf) {
    govMemlatRunning = false;
    for (uint32_t g = 0u; g < elden_memlat::kGroups; ++g) {
        govMemlatOk[g] = false;
        govMemlatHw[g] = 0u;
    }
    if (!perf || govMemlatMode == 0u) return;
    uint32_t out[4] = {}, rxBytes = 0u;
    scmi::Result rv = scmi::transfer(&perf->channel, elden_memlat::kProtoVendor,
                                     elden_memlat::kMsgVersion, nullptr, 0u, out, 4u, &rxBytes);
    const uint32_t ver = (scmi::ok(rv) && rxBytes >= 4u) ? out[0] : 0u;
    uint32_t attr = 0u;
    scmi::Result ra = scmi::ok(rv)
        ? scmi::transfer(&perf->channel, elden_memlat::kProtoVendor,
                         elden_memlat::kMsgAttributes, nullptr, 0u, &attr, 1u, &rxBytes)
        : rv;
    unsigned mOk[4] = {};
    int32_t mSt[4] = {};
    if (scmi::ok(rv)) {
        for (uint32_t i = 0u; i < 4u; ++i) {
            uint32_t mid = elden_memlat::kMsgSetParam + i, mattr = 0u;
            scmi::Result rm = scmi::transfer(&perf->channel, elden_memlat::kProtoVendor,
                                             elden_memlat::kMsgMsgAttributes, &mid, 1u, &mattr, 1u, &rxBytes);
            mOk[i] = scmi::ok(rm) ? 1u : 0u;
            mSt[i] = rm.status;
        }
    }
    report("\nELDEN_MEMLAT probe mode=%u ver_err=%u/%d ver=0x%x attr_err=%u/%d attr=0x%x msg_ok=%u/%u/%u/%u st=%d/%d/%d/%d\n",
        (unsigned)govMemlatMode, (unsigned)rv.error, rv.status, ver,
        (unsigned)ra.error, ra.status, attr,
        mOk[0], mOk[1], mOk[2], mOk[3], mSt[0], mSt[1], mSt[2], mSt[3]);
    if (govMemlatMode != 1u || !scmi::ok(rv) || !mOk[0] || !mOk[2]) return;
    /* Configure "MEMLAT" with SM8750 sun tables from hakios_dada_cpu.c. */
    uint32_t buf[16] = {};
    buf[0] = 5u; buf[1] = elden_memlat::kEvNone;
    buf[2] = 2u; buf[3] = 0u;
    buf[4] = buf[5] = buf[6] = elden_memlat::kEvNone;
    scmi::Result rc = governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                             elden_memlat::kParamSetCommonEvMap, buf, 7u, nullptr);
    report("\nELDEN_MEMLAT COMMON_EV_MAP err=%u/%d\n", (unsigned)rc.error, rc.status);
    if (!scmi::ok(rc)) return;
    const elden_memlat::Group *groups = elden_memlat::sm8750Groups();
    uint32_t okGroups = 0u;
    for (uint32_t g = 0u; g < elden_memlat::kGroups; ++g) {
        const elden_memlat::Group &grp = groups[g];
        uint32_t hw = grp.hwType;
        scmi::Result rs = {};
        for (;;) {
            for (unsigned i = 0u; i < 9u; ++i) buf[i] = 0u;
            buf[0] = 0xffu;
            buf[1] = hw;
            rs = governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                        elden_memlat::kParamSetMemGroup, buf, 9u, nullptr);
            if (!scmi::ok(rs) && g == 2u && hw == 2u) { hw = 3u; continue; }
            break;
        }
        report("\nELDEN_MEMLAT SET_MEM_GROUP %s hw=%u err=%u/%d\n",
            grp.name, hw, (unsigned)rs.error, rs.status);
        if (!scmi::ok(rs)) continue;
        for (unsigned i = 0u; i < 7u; ++i) buf[i] = 0u;
        buf[0] = 3u; buf[1] = hw; buf[2] = grp.missEv;
        buf[3] = elden_memlat::kEvNone; buf[4] = elden_memlat::kEvNone;
        scmi::Result rg = governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                                 elden_memlat::kParamSetGrpEvMap, buf, 7u, nullptr);
        report("\nELDEN_MEMLAT GRP_EV_MAP %s err=%u/%d\n", grp.name, (unsigned)rg.error, rg.status);
        if (!scmi::ok(rg)) continue;
        govMemlatHw[g] = hw;
        govMemlatOk[g] = true;
        ++okGroups;
        for (uint32_t m = 0u; m < grp.monCount; ++m) {
            const elden_memlat::Mon &mon = grp.mon[m];
            buf[0] = mon.cpus; buf[1] = hw; buf[2] = mon.compute; buf[3] = m;
            for (unsigned w = 0u; w < 5u; ++w) buf[4u + w] = elden_memlat::packNameWord(mon.name, w);
            scmi::Result rm = governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                                     elden_memlat::kParamSetMonitor, buf, 9u, nullptr);
            if (!scmi::ok(rm)) {
                report("\nELDEN_MEMLAT SET_MONITOR %s.%s err=%u/%d\n",
                    grp.name, mon.name, (unsigned)rm.error, rm.status);
                continue;
            }
            buf[0] = hw; buf[1] = m; buf[2] = mon.compute ? 0u : govMemlatIpm;
            (void)governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                         elden_memlat::kParamIpmCeil, buf, 3u, nullptr);
            const unsigned mapWords = elden_memlat::packMonFreqMap(hw, m, mon, grp.maxVal > 1u, buf);
            if (mapWords) {
                (void)governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                             elden_memlat::kParamMonFreqMap, buf, mapWords, nullptr);
            }
            buf[0] = hw; buf[1] = m; buf[2] = grp.minVal;
            (void)governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                         elden_memlat::kParamSetMinFreq, buf, 3u, nullptr);
            buf[2] = grp.maxVal;
            (void)governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                         elden_memlat::kParamSetMaxFreq, buf, 3u, nullptr);
        }
    }
    if (!okGroups) {
        report("\nELDEN_MEMLAT no groups accepted; not started\n");
        return;
    }
    uint32_t sms = govMemlatMs, method = 1u;
    (void)governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                 elden_memlat::kParamSampleMs, &sms, 1u, nullptr);
    (void)governorFull8MemlatCmd(perf, elden_memlat::kMsgSetParam,
                                 elden_memlat::kParamEffectiveFreq, &method, 1u, nullptr);
    scmi::Result rs = governorFull8MemlatCmd(perf, elden_memlat::kMsgStartActivity,
                                             elden_memlat::kParamStartTimer, nullptr, 0u, nullptr);
    govMemlatRunning = scmi::ok(rs);
    report("\nELDEN_MEMLAT START_TIMER err=%u/%d groups=%u/%u ms=%u ipm=%u active=%u\n",
        (unsigned)rs.error, rs.status, okGroups, elden_memlat::kGroups,
        govMemlatMs, govMemlatIpm, govMemlatRunning ? 1u : 0u);
    if (govMemlatRunning) {
        IOSleep(1000);
        governorFull8MemlatVotes(perf, "1s");
    }
}
static void governorFull8ProbeFastChannels(scmi::Perf *perf, const uint32_t origIdx[2], bool enableMmio) {
    if (!perf) return;
    for (unsigned d = 0; d < 2u; ++d) {
        const scmi::Domain &dom = perf->domain[d];
        const unsigned hasDomFc = (dom.flags & (1u << 27)) ? 1u : 0u;
        const uint8_t msgs[2] = { scmi::kLevelGet, scmi::kLevelSet };
        uint64_t getChan = 0, setChan = 0;
        bool getNoDb = false, setNoDb = false;
        for (unsigned mi = 0; mi < 2u; ++mi) {
            uint32_t maTx = msgs[mi], maRx[1] = {0}, maBytes = 0;
            scmi::Result mr = scmi::transfer(&perf->channel, scmi::kPerf, 2u, &maTx, 1u, maRx, 1u, &maBytes);
            uint32_t fcTx[2] = { d, msgs[mi] }, fcRx[11] = {0}, fcBytes = 0;
            scmi::Result fr = scmi::transfer(&perf->channel, scmi::kPerf, 0xBu, fcTx, 2u, fcRx, 11u, &fcBytes);
            uint64_t chanAddr = (uint64_t)fcRx[2] | ((uint64_t)fcRx[3] << 32);
            const bool valid = scmi::ok(mr) && (maRx[0] & 1u) && scmi::ok(fr) &&
                               fcBytes >= 20u && fcRx[4] == 4u && chanAddr != 0ULL && !(fcRx[0] & 1u);
            if (mi == 0u && valid) { getChan = chanAddr; getNoDb = true; }
            if (mi == 1u && valid) { setChan = chanAddr; setNoDb = true; }
            report("\nELDEN_CPU_GOV mode=4 fc-probe domain=%u dom_fc=%u msg=%u mattr_err=%u/%d mattr=0x%x fc_err=%u/%d attr=0x%x rate=%u chan=0x%llx sz=%u valid=%u\n",
                d, hasDomFc, (unsigned)msgs[mi],
                (unsigned)mr.error, mr.status, maRx[0],
                (unsigned)fr.error, fr.status, fcRx[0], fcRx[1] & 0xfffffu,
                (unsigned long long)chanAddr, fcRx[4], valid ? 1u : 0u);
        }
        if (enableMmio && hasDomFc && getNoDb && setNoDb && getChan && setChan) {
            uintptr_t gva = governorFull8MapFcWord(getChan);
            uintptr_t sva = governorFull8MapFcWord(setChan);
            uint32_t fcRaw = gva ? load(gva) : 0u;
            uint32_t fcIdx = 0u;
            const uint32_t mbIdx = origIdx[d];
            const uint32_t mbRaw = (mbIdx < dom.count) ? dom.levels[mbIdx].value : 0u;
            const bool idxOk = gva && sva && scmi::levelIndex(dom, fcRaw, &fcIdx) && (fcIdx == mbIdx);
            if (idxOk) {
                govFcGetVa[d] = gva;
                govFcSetVa[d] = sva;
                govFcReady[d] = true;
            }
            report("\nELDEN_CPU_GOV mode=4 fc-init domain=%u get_raw=0x%x get_idx=%u mb_raw=0x%x mb_idx=%u enabled=%u\n",
                d, fcRaw, fcIdx, mbRaw, mbIdx, idxOk ? 1u : 0u);
        }
    }
}
static uint32_t govLastThermalCapKhz[2] = { 0u, 0u };
static inline bool governorThermalCap(uint32_t outCapKhz[2], uint64_t nowMs) {
    outCapKhz[0] = govLastThermalCapKhz[0]; outCapKhz[1] = govLastThermalCapKhz[1];
    int32_t groups[ELDEN_TSENS_THERMAL_GROUPS] = {};
    int32_t lastMax = govLastCpuMc[0];
    if (govLastCpuMc[1] > lastMax) lastMax = govLastCpuMc[1];
    if (govLastCpuMc[2] > lastMax) lastMax = govLastCpuMc[2];
    /* Refresh TSENS every 20 ms when approaching 85 C (>=78 C), else 60 ms. */
    const uint64_t maxAgeUs = (lastMax >= 78000) ? 20000ULL : 60000ULL;
    if (!elden_tsens_read_groups_seqlock(groups, true, nowMs * 1000ULL, &govLastTsensSampleUs, maxAgeUs)) return false;
    outCapKhz[0] = 0u; outCapKhz[1] = 0u;
    for (unsigned g = 0; g < 3u; ++g) govLastCpuMc[g] = groups[g];
    const int32_t cpussMc = (groups[2] != ELDEN_TSENS_THERMAL_NONE && groups[2] >= -40000 && groups[2] <= 150000)
        ? groups[2] : ELDEN_TSENS_THERMAL_NONE;
    /* Per-domain passive thermal throttle with 3.0 C hysteresis starting at 85.0 C (G14-M6 hard ceiling).
     * NCC0 (Silver) tracks max(CPU_D0, CPUSS); NCC1 (Prime) tracks max(CPU_D1, CPUSS).
     * Uses single source of truth thermalProfileFor() (removed duplicate kStageCap). */
    const elden_cpufreq::ThermalProfile tprof = elden_cpufreq::thermalProfileFor(govThermalProfileId);
    for (unsigned d = 0u; d < 2u; ++d) {
        const int32_t domRaw = groups[d];
        const bool rawOk = (domRaw != ELDEN_TSENS_THERMAL_NONE && domRaw >= -40000 && domRaw <= 150000);
        bool blindFailSafe = false;
        int32_t domMc = elden_cpufreq::tsensFilterUpdate(&govTsensFilter[d], rawOk, domRaw, nowMs, &blindFailSafe);
        if (blindFailSafe) {
            /* >300 ms TSENS VALID=0 blind: fail safe to stage 2 cap until valid sample resumes. */
            outCapKhz[d] = tprof.stageCapKhz[d][2];
            continue;
        }
        if (!govTsensFilter[d].hasValid) continue;
        if (cpussMc != ELDEN_TSENS_THERMAL_NONE && cpussMc > domMc) {
            domMc = cpussMc;
        }
        if (govThermalProfileId != 0u) {
            outCapKhz[d] = elden_cpufreq::profileThermalCap(tprof, d, domMc, &govThermalStage[d]);
            continue;
        }
        if (d == 1u && govPrimeDamped != 0u) {
            outCapKhz[d] = elden_cpufreq::dampedPrimeThermalCap(
                domMc, &govThermalStage[d], &govDampedPrevMc, nowMs,
                &govThermalStepMs[d], &govDampedRelStepMs, govDampedRelMs);
            continue;
        }
        if (d == 0u && govSilverSmooth != 0u) {
            outCapKhz[d] = elden_cpufreq::silverSmoothThermalCap(domMc, &govThermalStage[d], nowMs, &govThermalStepMs[d], govPrimeDwellMs);
            continue;
        }
        outCapKhz[d] = elden_cpufreq::profileThermalCap(tprof, d, domMc, &govThermalStage[d]);
    }
    govLastThermalCapKhz[0] = outCapKhz[0];
    govLastThermalCapKhz[1] = outCapKhz[1];
    return true;
}
static bool governorFull8Ready(uint32_t expectedEpoch, uint32_t *epoch = nullptr) {
    /* G14-GB2: Never block Daily Mode on USB RPC host DTR; elden_recovery_deadline_remaining()
     * already returns 86400 in Daily Mode (state=5) and actual remaining seconds in timed CI runs. */
    if (__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE) ||
        !elden_recovery_armed() || native_owner_data_status || !elden_init_exec_accepted ||
        elden_recovery_deadline_remaining() < 15) return false;
    int temperature = 0; uint32_t e = 0, cycle = 0;
    /* G14-E10 / G14-GB2: Align battery cutoff with unified 45.0 C gate.
     * On transient PMIC/AC debounce cache expiry (!elden_battery_temperature_get),
     * hold up to 30 s grace ONLY when an earlier valid in-range sample exists for
     * the same epoch. Any valid reading outside [5.0, 45.0] C fails closed immediately. */
    if (!elden_battery_temperature_get(&temperature, &e, &cycle)) {
        const uint64_t hz = counterFrequency();
        const uint64_t nowTicks = counter(nullptr);
        if (expectedEpoch && hz && govLastBattEpoch == expectedEpoch &&
            govLastBattTemp >= 500 && govLastBattTemp <= 4500 &&
            govLastBattOkTicks && nowTicks >= govLastBattOkTicks &&
            (nowTicks - govLastBattOkTicks) <= 30ULL * hz) {
            if (++govBattGraceHits <= 4u) {
                report("\nELDEN_CPU_GOV mode=4 batt-grace hit=%u age-ms=%llu last-temp=%d epoch=%u\n",
                    govBattGraceHits, (unsigned long long)((nowTicks - govLastBattOkTicks) / (hz / 1000ULL)),
                    govLastBattTemp, govLastBattEpoch);
            }
            if (epoch) *epoch = expectedEpoch;
            return true;
        }
        return false;
    }
    if (!e || !cycle || temperature < 500 || temperature > 4500 || (expectedEpoch && expectedEpoch != e)) return false;
    govLastBattOkTicks = counter(nullptr);
    govLastBattTemp = temperature;
    govLastBattEpoch = e;
    if (epoch) *epoch = e;
    return true;
}
static bool governorFull8Sleep(unsigned ms, uint32_t epoch) {
    for (unsigned waited = 0; waited < ms; waited += 20) {
        if (!governorFull8Ready(epoch)) return false;
        IOSleep(20);
    }
    return governorFull8Ready(epoch);
}
static void governorFull8Report(const char *phase, uint64_t started, uint64_t hz) {
    const auto &c = governorControl;
    uint32_t cur0 = c.governor.domain[0].khz[c.governor.domain[0].level];
    uint32_t cur1 = c.governor.domain[1].khz[c.governor.domain[1].level];
    report("\nELDEN_CPU_GOV m=4 %s t=%llu s=%u e=%u w=%u sc=%u/%u fc=%u/%u r=%u/%u lv=%u,%u k=%u,%u pk=%u,%u pr=%u ts=%u,%u tc=%d,%d,%d pc=%u pm=%u b8=%u,%u,%u,%u,%u,%u,%u,%u tb=%u/%u\n",
        phase, (counter(nullptr) - started) / (hz / 1000), (unsigned)c.phase, (unsigned)c.failure,
        c.windows, c.sets, c.confirmations,
        c.fcSets, c.fcConfirms,
        c.restoreConfirmed, c.restoreSets,
        c.governor.domain[0].level, c.governor.domain[1].level,
        cur0, cur1, govPeakKhz[0], govPeakKhz[1],
        (unsigned)govPerfMode, (unsigned)govThermalStage[0], (unsigned)govThermalStage[1],
        govLastCpuMc[0] / 1000, govLastCpuMc[1] / 1000, govLastCpuMc[2] / 1000,
        govLastProbeCpu, govLastProbeMhz,
        (unsigned)govLastBusyPct[0], (unsigned)govLastBusyPct[1], (unsigned)govLastBusyPct[2], (unsigned)govLastBusyPct[3],
        (unsigned)govLastBusyPct[4], (unsigned)govLastBusyPct[5], (unsigned)govLastBusyPct[6], (unsigned)govLastBusyPct[7],
        govTouchBurst.bursts, govTouchBurst.suppressed);
}
static void governorFull8Worker(void) {
#if defined(KERNEL)
    thread_set_thread_name(current_thread(), "elden-cpu-gov");
#endif
    unsigned idle = 0;
    if (!__atomic_compare_exchange_n(&governorRun, &idle, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    bool owned = false, clean = true; uint32_t epoch = 0;
    EldenCpuTicks previous[8] = {}, current[8] = {};
    unsigned wait = 0;
    govLastBattOkTicks = 0ULL;
    govLastBattTemp = 0;
    govLastBattEpoch = 0u;
    govBattGraceHits = 0u;
    for (; wait < 2400 && !__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE); ++wait) {
        if (governorFull8Ready(0, &epoch) && elden_recovery_deadline_remaining() >= 60 && sampleLoads(previous)) break;
        IOSleep(100);
    }
    if (wait == 2400 || !governorFull8Ready(epoch)) {
        report("\nELDEN_CPU_GOV mode=4 refused startup gate; no SCMI\n");
        goto done;
    }
    report("\nELDEN_CPU_GOV mode=4 phase=settle seconds=5 epoch=%u\n", epoch);
    if (!governorFull8Sleep(5000, epoch)) {
        report("\nELDEN_CPU_GOV mode=4 refused settle; no SCMI\n");
        goto done;
    }
    {
        uint32_t empty = 0;
        if (!__atomic_compare_exchange_n(&sm8750_cpucp_owner, &empty, 0x45504350u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            report("\nELDEN_CPU_GOV mode=4 refused owner=%x\n", empty);
            goto done;
        }
        owned = true;
    }
    if (!map(tx, ELDEN_CPUCP_TX_BASE, ELDEN_CPUCP_TX_BYTES) || !map(shared, ELDEN_CPUCP_SCMI_BASE, ELDEN_CPUCP_SCMI_BYTES)) {
        report("\nELDEN_CPU_GOV mode=4 refused mapping\n");
        goto release;
    }
    {
        uint64_t hz = counterFrequency(), tick = hz_tick_interval;
        if (hz != 19200000 || !tick || tick > hz / 50) {
            report("\nELDEN_CPU_GOV mode=4 refused timebase\n");
            goto release;
        }
        scmi::Io io = {nullptr, read, write, ring, counter, pause, governorThreadAllowed, hz, 30, governorFull8Message};
        /* G14-GB2: Full SM8750P performance ceilings (Silver 3532.8 MHz, Prime 4320.0 MHz)
         * guarded by 85 C passive TSENS thermal ceiling; override via elden-cpu-cap0/cap1. */
        unsigned soffCap = 1;
        PE_parse_boot_argn("elden-screenoff-cap", &soffCap, sizeof(soffCap));
        unsigned perfArg = 0;
        PE_parse_boot_argn("elden-cpu-perf", &perfArg, sizeof(perfArg));
        govPerfMode = (perfArg == 1u) ? 1u : 0u;
        unsigned silSmoothArg = 1u;
        PE_parse_boot_argn("elden-silver-smooth", &silSmoothArg, sizeof(silSmoothArg));
        govSilverSmooth = (silSmoothArg != 0u) ? 1u : 0u;
        unsigned dwellArg = 60u;
        PE_parse_boot_argn("elden-prime-dwell-ms", &dwellArg, sizeof(dwellArg));
        govPrimeDwellMs = (dwellArg <= 2000u) ? dwellArg : 60u;
        unsigned dampedArg = 1u;
        PE_parse_boot_argn("elden-prime-damped", &dampedArg, sizeof(dampedArg));
        govPrimeDamped = (dampedArg != 0u) ? 1u : 0u;
        unsigned relArg = 1000u;
        PE_parse_boot_argn("elden-damped-rel-ms", &relArg, sizeof(relArg));
        govDampedRelMs = (relArg >= 100u && relArg <= 5000u) ? relArg : 1000u;
        unsigned scTurboArg = 0u;
        PE_parse_boot_argn("elden-sc-turbo", &scTurboArg, sizeof(scTurboArg));
        govScTurbo = (scTurboArg <= 2u) ? (uint8_t)scTurboArg : 0u;
        unsigned mcCap1Arg = 3801600u;
        PE_parse_boot_argn("elden-mc-cap1", &mcCap1Arg, sizeof(mcCap1Arg));
        govMcCap1Khz = (mcCap1Arg >= 1401600u && mcCap1Arg <= 4320000u) ? mcCap1Arg : 3801600u;
        unsigned tprofArg = 0u;
        PE_parse_boot_argn("elden-thermal-profile", &tprofArg, sizeof(tprofArg));
        govThermalProfileId = (tprofArg == 1u) ? 1u : 0u;
        const uint32_t maxScGateMc = (uint32_t)elden_cpufreq::thermalProfileFor(govThermalProfileId).tripMc[0];
        unsigned scGateArg = maxScGateMc;
        PE_parse_boot_argn("elden-sc-turbo-c", &scGateArg, sizeof(scGateArg));
        govScTurboGateMc = (scGateArg >= 60000u && scGateArg <= maxScGateMc) ? scGateArg : maxScGateMc;
        unsigned fastArg = 0u;
        PE_parse_boot_argn("elden-gov-fast", &fastArg, sizeof(fastArg));
        govFastMode = (fastArg != 0u) ? 1u : 0u;
        unsigned quietArg = 0u;
        PE_parse_boot_argn("elden-gov-quiet", &quietArg, sizeof(quietArg));
        govQuietMode = (quietArg <= 2u) ? (uint8_t)quietArg : 0u;
        unsigned asymArg = 1u;
        PE_parse_boot_argn("elden-asym-dvfs", &asymArg, sizeof(asymArg));
        govAsymDvfs = (asymArg != 0u) ? 1u : 0u;
        govTsensFilter[0] = {}; govTsensFilter[1] = {};
        govScreenOffSinceMs = 0ULL;
        governorControl.asymDvfs = (govAsymDvfs != 0u);
        unsigned mlArg = 0u;
        PE_parse_boot_argn("elden-memlat", &mlArg, sizeof(mlArg));
        govMemlatMode = (mlArg <= 2u) ? (uint8_t)mlArg : 0u;
        unsigned mlIpm = 20000000u, mlMs = 4u;
        PE_parse_boot_argn("elden-memlat-ipm", &mlIpm, sizeof(mlIpm));
        PE_parse_boot_argn("elden-memlat-ms", &mlMs, sizeof(mlMs));
        govMemlatIpm = mlIpm ? mlIpm : 20000000u;
        govMemlatMs = (mlMs >= 1u && mlMs <= 100u) ? mlMs : 4u;
        govMemlatRunning = false;
        unsigned ddrModeArg = 0u, ddrIbArg = elden_memlat::kDdr4761Vote;
        PE_parse_boot_argn("elden-cpu-ddr", &ddrModeArg, sizeof(ddrModeArg));
        PE_parse_boot_argn("elden-cpu-ddr-ib", &ddrIbArg, sizeof(ddrIbArg));
        govCpuDdrMode = (ddrModeArg <= 2u) ? (uint8_t)ddrModeArg : 0u;
        govCpuDdrIb = elden_memlat::cpuDdrIbValid(ddrIbArg) ? ddrIbArg : elden_memlat::kDdr4761Vote;
        govCpuDdrActive = false;
        govThermalStepMs[0] = govThermalStepMs[1] = 0ULL;
        govDampedRelStepMs = 0ULL;
        govDampedPrevMc = 0;
        govWorkloadSplit = {};
        govScTurboHits = 0u;
        govMcCapHits = 0u;
        governorDumpCpuIds();
        governorDumpDrv2BcamsReadOnly();
        govLastProbeCpu = 0u; govLastProbeMhz = 0u;
        for (unsigned i = 0; i < 8u; ++i) govLastBusyPct[i] = 0u;
        unsigned cap0Khz = 0u, cap1Khz = 0u;
        govTouchBurstMs = 180u;
        govTouchBurst = {};
        unsigned burstArg = 180u;
        if (PE_parse_boot_argn("elden-touch-burst-ms", &burstArg, sizeof(burstArg))) {
            govTouchBurstMs = (burstArg > 1000u) ? 1000u : burstArg;
        }
        PE_parse_boot_argn("elden-cpu-cap0", &cap0Khz, sizeof(cap0Khz));
        PE_parse_boot_argn("elden-cpu-cap1", &cap1Khz, sizeof(cap1Khz));
        if (!cap0Khz) cap0Khz = 3532800u;
        else if (cap0Khz < 1152000u) cap0Khz = 1152000u;
        else if (cap0Khz > 3532800u) cap0Khz = 3532800u;
        if (!cap1Khz) cap1Khz = 4320000u;
        else if (cap1Khz < 1401600u) cap1Khz = 1401600u;
        else if (cap1Khz > 4320000u) cap1Khz = 4320000u;
        report("\nELDEN_CPU_GOV mode=4 phase3 sc_turbo=%u mc_cap1=%u sc_gate_c=%u damped=%u rel_ms=%u fast=%u quiet=%u memlat=%u dwell_ms=%u cap0=%u cap1=%u burst_ms=%u\n",
            (unsigned)govScTurbo, govMcCap1Khz, govScTurboGateMc / 1000u,
            (unsigned)govPrimeDamped, govDampedRelMs, (unsigned)govFastMode,
            (unsigned)govQuietMode, (unsigned)govMemlatMode, govPrimeDwellMs, cap0Khz, cap1Khz,
            govTouchBurstMs);
        /* R2-CPU-05: Zero stale peak/min stats before initialize() so refused startup never reports stale kHz. */
        govPeakKhz[0] = govPeakKhz[1] = 0u;
        govMinKhz[0] = govMinKhz[1] = 0u;
        govThermalStage[0] = govThermalStage[1] = 0u;
        govLastCpuMc[0] = govLastCpuMc[1] = govLastCpuMc[2] = 0;
        govLastTsensSampleUs = 0ULL;
        const elden_cpufreq::Config config = {{cap0Khz, cap1Khz}, false, soffCap != 0, true, govPerfMode != 0u};
        bool initialized = false;
        governorControl.scmiGuard = elden_psci_inhibit_cl5;
        {
            ScmiCl5Guard scmiGuard;
            initialized = elden_cpufreq::initialize(&governorControl, io, config, governorFull8Ready(epoch));
        }
        uint64_t started = counter(nullptr), printed = started; uint32_t touch = 0;
        if (initialized) {
            for (unsigned d = 0; d < 2; ++d) {
                const scmi::Domain &dom = governorControl.perf.domain[d];
                uint32_t origKhz = dom.levels[governorControl.original[d]].khz;
                uint32_t ceilKhz = dom.levels[governorControl.ceiling[d]].khz;
                govPeakKhz[d] = origKhz;
                govMinKhz[d] = origKhz;
                report("\nELDEN_CPU_GOV mode=4 domain=%u name=%s levels=%u orig=%u(%u) cap=%u(%u) sustained=%u\n",
                    d, dom.name, dom.count, governorControl.original[d], origKhz,
                    governorControl.ceiling[d], ceilKhz, dom.sustainedKhz);
                if (d == 1u) {
                    const unsigned startLvl = (dom.count > 6u) ? (dom.count - 6u) : 0u;
                    for (unsigned li = startLvl; li < dom.count; ++li) {
                        report("\nELDEN_CPU_GOV mode=4 ncc1-opp idx=%u val=0x%x perf=%u khz=%u lat=%u\n",
                            li, dom.levels[li].value, dom.levels[li].perf,
                            dom.levels[li].khz, (unsigned)dom.levels[li].latencyUs);
                    }
                }
            }
            {
                ScmiCl5Guard scmiGuard;
                unsigned fcEnable = 1u;
                PE_parse_boot_argn("elden-cpu-fc", &fcEnable, sizeof(fcEnable));
                governorFull8ProbeFastChannels(&governorControl.perf, governorControl.original, fcEnable != 0u);
                if (govFcReady[0] || govFcReady[1]) {
                    governorControl.fcCtx = nullptr;
                    governorControl.fcGet = governorFull8FcGet;
                    governorControl.fcSet = governorFull8FcSet;
                    governorControl.fcActive[0] = govFcReady[0];
                    governorControl.fcActive[1] = govFcReady[1];
                }
                if (govMemlatMode != 0u) {
                    governorFull8ProbeAndStartMemlat(&governorControl.perf);
                }
            }
            if (govCpuDdrMode == 1u || govCpuDdrMode == 2u) {
                govCpuDdrActive = (governorFull8ApplyCpuDdr(govCpuDdrMode, govCpuDdrIb) == 0);
            }
        }
        governorFull8Report(initialized ? "active" : "refused", started, hz);
        if (initialized) {
            bool sampled = sampleLoads(previous); unsigned drains = 0;
            bool lastLowered = false, reportedLoweredCap = false;
            uint32_t lastTransient = 0;
            while (!elden_cpufreq::terminal(&governorControl)) {
                bool anyBusy = false;
                for (unsigned i = 0u; i < 8u; ++i) if (govLastBusyPct[i] >= 40u) { anyBusy = true; break; }
                const bool scrOff = governorControl.governor.lowered;
                const uint64_t pollNowMs = (counter(nullptr) - started) / (hz / 1000ULL);
                if (!scrOff) govScreenOffSinceMs = 0ULL;
                else if (govScreenOffSinceMs == 0ULL) govScreenOffSinceMs = pollNowMs;
                const uint64_t scrOffDur = (scrOff && pollNowMs >= govScreenOffSinceMs)
                    ? (pollNowMs - govScreenOffSinceMs) : 0ULL;
                const unsigned sleepMs = elden_cpufreq::governorPollIntervalMs(
                    scrOff, govFastMode != 0u, anyBusy, scrOffDur);
                if (sleepMs > 200u) {
                    /* Screen-off backoff sleeps up to 1000 ms, while governorWindows()
                     * strictly requires span <= 1 s. Re-baseline after the long nap so
                     * the window passed to step() is always a fresh 20 ms sample. */
                    IOSleep(sleepMs - 20u);
                    if (!sampleLoads(previous)) {
                        elden_cpufreq::fail(&governorControl, elden_cpufreq::InvalidWindow);
                    }
                    IOSleep(20u);
                } else {
                    /* Sprint 16B: Interruptible touch-event sleep (< 2 ms boost) with strict
                     * >= tick / minimumWindow guard so early wake can NEVER trip InvalidWindow (e=9). */
                    const uint64_t waitStart = counter(nullptr);
                    uint64_t remainMs = sleepMs;
                    while (!__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE)) {
                        const uint32_t scrNow = (&elden_screen_off_state != nullptr)
                            ? __atomic_load_n(&elden_screen_off_state, __ATOMIC_ACQUIRE) : 0u;
                        const bool canTouchWake = (!scrNow && governorControl.phase == elden_cpufreq::Running);
                        if (!canTouchWake) {
                            IOSleep((uint32_t)remainMs);
                        } else {
                            uint64_t dl = 0;
                            clock_interval_to_deadline((uint32_t)remainMs, kMillisecondScale, &dl);
                            assert_wait_deadline((event_t)&native_touch_seq, THREAD_UNINT, dl);
                            const uint32_t seqNow = __atomic_load_n(&native_touch_seq, __ATOMIC_ACQUIRE);
                            if (!(seqNow & 1u) && seqNow != touch) {
                                clear_wait(current_thread(), THREAD_AWAKENED);
                            } else {
                                thread_block(THREAD_CONTINUE_NULL);
                            }
                        }
                        const uint64_t wakeAt = counter(nullptr);
                        const uint32_t seqAfter = __atomic_load_n(&native_touch_seq, __ATOMIC_ACQUIRE);
                        if (!(seqAfter & 1u) && seqAfter != touch) {
                            touch = seqAfter;
                            const uint32_t activeContacts = (&native_touch_count != nullptr)
                                ? __atomic_load_n(&native_touch_count, __ATOMIC_ACQUIRE) : 1u;
                            uint32_t filteredTouch = 0u;
                            const bool shouldBoost = elden_cpufreq::touchBurstFilter(
                                &govTouchBurst, wakeAt, hz, seqAfter, activeContacts,
                                govTouchBurstMs, 250u, &filteredTouch);
                            if (shouldBoost && canTouchWake && !__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE)) {
                                const uint64_t wakeMs = (wakeAt - started) / (hz / 1000ULL);
                                const uint64_t wakeUs = wakeMs * 1000ULL;
                                int32_t lastMax = govLastCpuMc[0];
                                if (govLastCpuMc[1] > lastMax) lastMax = govLastCpuMc[1];
                                if (govLastCpuMc[2] > lastMax) lastMax = govLastCpuMc[2];
                                const uint64_t tsensMaxAgeUs = (lastMax >= 78000) ? 20000ULL : 60000ULL;
                                uint32_t tcapEarly[2] = { govLastThermalCapKhz[0], govLastThermalCapKhz[1] };
                                if (!govLastTsensSampleUs || wakeUs < govLastTsensSampleUs ||
                                    (wakeUs - govLastTsensSampleUs) >= tsensMaxAgeUs) {
                                    (void)governorThermalCap(tcapEarly, wakeMs);
                                }
                                if ((govFcReady[0] || govFcReady[1]) && governorControl.fcSet) {
                                    elden_cpufreq::ScmiGuardScope scmiGuard(&governorControl);
                                    for (unsigned d = 0u; d < 2u; ++d) {
                                        if (!govFcReady[d] || wakeAt < governorControl.nextSet[d]) continue;
                                        uint32_t tgt = governorControl.governor.domain[d].touch;
                                        if (tcapEarly[d] > 0u) {
                                            const uint32_t tc = cpufreq::capIndex(governorControl.perf.domain[d], tcapEarly[d]);
                                            if (tgt > tc) tgt = tc;
                                        }
                                        if (tgt > governorControl.governor.domain[d].level &&
                                            tgt < governorControl.perf.domain[d].count) {
                                            governorControl.fcSet(governorControl.fcCtx, d,
                                                                  governorControl.perf.domain[d].levels[tgt].value);
                                            governorControl.governor.domain[d].level = tgt;
                                            governorControl.requested[d] = tgt;
                                            governorControl.dirty[d] = true;
                                            governorControl.sets++;
                                            governorControl.fcSets++;
                                            governorControl.nextSet[d] = wakeAt +
                                                ((uint64_t)governorControl.perf.domain[d].rateLimitUs * hz / 1000000ULL);
                                        }
                                    }
                                    governorControl.governor.touchSeen = filteredTouch;
                                    const uint64_t until = wakeAt + cpufreq::ticks(hz, governorControl.governor.touchMs);
                                    if (governorControl.governor.touchUntil < until) {
                                        governorControl.governor.touchUntil = until;
                                    }
                                }
                            }
                        }
                        const uint64_t elapsedTicks = (wakeAt >= waitStart) ? (wakeAt - waitStart) : 0ULL;
                        const uint64_t minTicks = (tick > governorControl.minimumWindow)
                            ? tick : governorControl.minimumWindow;
                        if (elapsedTicks >= minTicks &&
                            elapsedTicks >= cpufreq::ticks(hz, sleepMs)) {
                            break;
                        }
                        const uint64_t targetTicks = cpufreq::ticks(hz, sleepMs);
                        const uint64_t leftTicks = (targetTicks > elapsedTicks) ? (targetTicks - elapsedTicks) : minTicks;
                        remainMs = (leftTicks * 1000ULL + hz - 1ULL) / hz;
                        if (remainMs < 1u) remainMs = 1u;
                    }
                    if (__atomic_load_n(&governorStop, __ATOMIC_ACQUIRE)) {
                        const uint64_t stopAt = counter(nullptr);
                        const uint64_t minTicks = (tick > governorControl.minimumWindow)
                            ? tick : governorControl.minimumWindow;
                        if (stopAt >= waitStart && (stopAt - waitStart) < minTicks) {
                            IOSleep((uint32_t)(((minTicks - (stopAt - waitStart)) * 1000ULL + hz - 1ULL) / hz) + 1u);
                        }
                    }
                }
                uint64_t at = counter(nullptr);
                elden_cpufreq::Input input = {};
                input.ready = governorFull8Ready(epoch);
                input.stop = __atomic_load_n(&governorStop, __ATOMIC_ACQUIRE) || !sampled;
                uint32_t seq = __atomic_load_n(&native_touch_seq, __ATOMIC_ACQUIRE);
                if (!(seq & 1) && seq != touch) {
                    touch = seq;
                    const uint32_t activeContacts = (&native_touch_count != nullptr)
                        ? __atomic_load_n(&native_touch_count, __ATOMIC_ACQUIRE) : 1u;
                    uint32_t filteredTouch = 0u;
                    (void)elden_cpufreq::touchBurstFilter(
                        &govTouchBurst, at, hz, seq, activeContacts,
                        govTouchBurstMs, 250u, &filteredTouch);
                    input.touches = filteredTouch;
                } else {
                    input.touches = govTouchBurst.passedSeq;
                }
                input.screenState = (&elden_screen_off_state != nullptr)
                    ? __atomic_load_n(&elden_screen_off_state, __ATOMIC_ACQUIRE) : 0u;
                input.gpuBusy = (&elden_gpu_dcvs_last_busy != nullptr)
                    ? __atomic_load_n(&elden_gpu_dcvs_last_busy, __ATOMIC_ACQUIRE) : 0u;
                input.keyEvents = __atomic_load_n(&elden_key_event_seq, __ATOMIC_ACQUIRE);
                input.launchProcs = __atomic_load_n(&elden_exec_launch_seq, __ATOMIC_ACQUIRE);
                input.launchScreen = input.screenState;
                const uint64_t nowMs = (at - started) / (hz / 1000ULL);
                governorThermalCap(input.thermalCapKhz, nowMs);
                if (!sampleLoads(current)) {
                    elden_cpufreq::fail(&governorControl, elden_cpufreq::InvalidWindow);
                    input.stop = true;
                } else if (!governorWindows(previous, current, hz, tick, input.cpu)) {
                    /* Tolerate rare wake/scheduling stall > 1 s by re-baselining once
                     * instead of permanently stopping the governor (e=9 regression). */
                    bool overspan = true;
                    for (unsigned cpu = 0; cpu < 8u; ++cpu) {
                        if (!previous[cpu].valid || !current[cpu].valid ||
                            current[cpu].at <= previous[cpu].at ||
                            (current[cpu].at - previous[cpu].at) <= hz) {
                            overspan = false; break;
                        }
                    }
                    if (overspan && !input.stop && input.ready) {
                        for (unsigned cpu = 0; cpu < 8; ++cpu) previous[cpu] = current[cpu];
                        continue;
                    }
                    elden_cpufreq::fail(&governorControl, elden_cpufreq::InvalidWindow);
                    input.stop = true;
                } else {
                    for (unsigned cpu = 0; cpu < 8u; ++cpu) {
                        const auto &cw = input.cpu[cpu];
                        govLastBusyPct[cpu] = cw.span ? (uint8_t)((cw.busy * 100ULL) / cw.span) : 0u;
                    }
                    if (govScTurbo != 0u) {
                        int32_t pMc = govLastCpuMc[1];
                        if (govLastCpuMc[2] > pMc) pMc = govLastCpuMc[2];
                        const uint32_t scCap = (govScTurbo == 2u) ? 4089600u : 4320000u;
                        const bool isSc = elden_cpufreq::classifyScTurboMode(
                            govLastBusyPct, pMc, (int32_t)govScTurboGateMc, &govWorkloadSplit);
                        const uint32_t wlCap = isSc ? scCap : govMcCap1Khz;
                        if (isSc) ++govScTurboHits; else ++govMcCapHits;
                        if (input.thermalCapKhz[1] == 0u || wlCap < input.thermalCapKhz[1]) {
                            input.thermalCapKhz[1] = wlCap;
                        }
                    }
                }
                for (unsigned cpu = 0; cpu < 8; ++cpu) previous[cpu] = current[cpu];
                if (input.stop || !input.ready || governorControl.stopping) {
                    if (++drains > 200) {
                        elden_cpufreq::fail(&governorControl, elden_cpufreq::ConfirmationTimeout);
                        governorControl.phase = elden_cpufreq::Held;
                        report("\nELDEN_CPU_GOV mode=4 drain budget expired\n");
                        break;
                    }
                }
                /* W1-A: ScmiGuardScope inside request()/confirm() guards actual SCMI/FC I/O only;
                 * steady/idle 20 ms windows do not inhibit cluster cl5 residency. */
                elden_cpufreq::step(&governorControl, input);
                if (governorControl.transientErrors != lastTransient) {
                    lastTransient = governorControl.transientErrors;
                    if (lastTransient <= 8) {
                        report("\nELDEN_CPU_GOV mode=4 transient-skip count=%u msg=%u domain=%u level=%u khz=%u err=%u status=%d\n",
                            lastTransient, (unsigned)governorControl.lastErrMsg,
                            governorControl.lastErrDomain, governorControl.lastErrTarget,
                            governorControl.lastErrKhz, (unsigned)governorControl.lastErrError,
                            governorControl.lastErrStatus);
                    }
                }
                for (unsigned d = 0; d < 2; ++d) {
                    uint32_t k = governorControl.governor.domain[d].khz[governorControl.governor.domain[d].level];
                    if (k > govPeakKhz[d]) govPeakKhz[d] = k;
                    if (k && k < govMinKhz[d]) govMinKhz[d] = k;
                }
                if (governorControl.governor.lowered != lastLowered) {
                    lastLowered = governorControl.governor.lowered;
                    reportedLoweredCap = false;
                    governorFull8Report(lastLowered ? "screenoff" : "screenon", started, hz);
                } else if (lastLowered && !reportedLoweredCap &&
                           governorControl.phase == elden_cpufreq::Running &&
                           governorControl.governor.domain[0].level <= governorControl.governor.domain[0].offCap &&
                           governorControl.governor.domain[1].level <= governorControl.governor.domain[1].offCap) {
                    reportedLoweredCap = true;
                    governorFull8Report("screenoff-capped", started, hz);
                }
                const uint64_t reportEverySec = (govQuietMode >= 2u) ? 30ULL : ((govQuietMode == 1u) ? 15ULL : 5ULL);
                if (at - printed >= reportEverySec * hz) {
                    if (govQuietMode == 0u) {
                        govLastProbeCpu = governorFull8CurrentCpu();
                        govLastProbeMhz = governorFull8MeasureMhz(hz);
                    } else {
                        govLastProbeCpu = 0u;
                        govLastProbeMhz = 0u;
                    }
                    governorFull8Report("running", started, hz);
                    if (govQuietMode == 0u && govLastProbeCpu >= 6u) {
                        ScmiCl5Guard scmiGuard;
                        const uint32_t fc1 = govFcReady[1] ? governorFull8FcGet(nullptr, 1u) : 0xffffffffu;
                        uint32_t mb1 = 0xffffffffu, mbBytes = 0u;
                        uint32_t dom1 = 1u;
                        scmi::Result gr = scmi::transfer(&governorControl.perf.channel, scmi::kPerf,
                                                         scmi::kLevelGet, &dom1, 1u, &mb1, 1u, &mbBytes);
                        report("\nELDEN_CPU_GOV mode=4 ncc1-readback pc=%u pm=%u req_lv=%u fc_get=0x%x mb_err=%u/%d mb_get=0x%x\n",
                            govLastProbeCpu, govLastProbeMhz,
                            governorControl.governor.domain[1].level,
                            fc1, (unsigned)gr.error, gr.status, mb1);
                    }
                    if (govMemlatRunning && govQuietMode == 0u) {
                        ScmiCl5Guard scmiGuard;
                        governorFull8MemlatVotes(&governorControl.perf, "run");
                    }
                    printed = at;
                }
            }
        }
        governorFull8Report("end", started, hz);
        clean = governorControl.phase == elden_cpufreq::Stopped || (!governorControl.sets && governorControl.phase == elden_cpufreq::Refused);
    }
release:
    {
        if (govCpuDdrActive) {
            (void)governorFull8ApplyCpuDdr(3u, 1u);
            govCpuDdrActive = false;
        }
        bool free = clean && (!governorControl.perf.channel.transfers || (shared.address && (read(nullptr, scmi::kChannelStatus) & scmi::kChannelFree)));
        clean = clean && free;
        if (clean) {
            governorFull8UnmapFcPages();
            unmap(shared); unmap(tx);
            __atomic_store_n(&sm8750_cpucp_owner, 0u, __ATOMIC_RELEASE);
            owned = false;
        }
        report("\nELDEN_CPU_GOV mode=4 release clean=%u held=%u transfers=%llu sc_hits=%u mc_hits=%u\n",
            clean ? 1u : 0u, owned ? 1u : 0u, governorControl.perf.channel.transfers,
            govScTurboHits, govMcCapHits);
    }
done:
    __atomic_store_n(&governorRun, clean && !owned ? 2u : 3u, __ATOMIC_RELEASE);
}
