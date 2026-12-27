/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Continuous 8-core SM8750P SCMI load-aware DVFS governor (ecp=4 / mode 4).
 * G14-GB2 / G14-M6: Unlocks full NCC0 (CPU0-5 Silver) up to 3532.8 MHz and
 * NCC1 (CPU6-7 Prime) up to 4320.0 MHz in Daily Mode (no USB RPC requirement),
 * guarded by live TSENS 85 C passive thermal ceiling (with 3 C hysteresis)
 * and <= 45.0 C battery thermal cutoff. */
extern "C" volatile uint32_t elden_screen_off_state __attribute__((weak_import));
extern "C" int32_t arm64_icache_pipt_state __attribute__((weak_import));
extern "C" void elden_psci_inhibit_cl5(int delta) __attribute__((weak_import));
#define ELDEN_TSENS_SYM_ATTR __attribute__((weak_import))
#include "EldenTsensSymbols.h"
#undef ELDEN_TSENS_SYM_ATTR
struct ScmiCl5Guard {
    ScmiCl5Guard() { if (elden_psci_inhibit_cl5) elden_psci_inhibit_cl5(1); }
    ~ScmiCl5Guard() { if (elden_psci_inhibit_cl5) elden_psci_inhibit_cl5(-1); }
};
static uint32_t govPeakKhz[2], govMinKhz[2];
static uint8_t govThermalStage[2];
static int32_t govLastCpuMc[3];
static uint8_t govPerfMode;
static uint8_t govPrimeSmooth = 1u;
static uint8_t govSilverSmooth = 0u;
static uint8_t govPrimeDamped = 0u;
static uint32_t govDampedRelMs = 1000u;
static uint8_t govScTurbo = 0u;
static uint32_t govMcCap1Khz = 3801600u;
static uint32_t govScTurboGateMc = 85000u;
static uint8_t govFastMode = 0u;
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
    report("\nELDEN_DRV2_BCM magic=0x%x hw=0x%x SH0=0x%x(u=%u,w=%u,v=%u) SH1=0x%x(u=%u,w=%u,v=%u) MC0=0x%x(u=%u,w=%u,v=%u) ACV=0x%x CN0=0x%x\n",
        magic, hw, addrs[0], units[0], widths[0], vcds[0], addrs[1], units[1], widths[1], vcds[1],
        addrs[2], units[2], widths[2], vcds[2], addrs[3], addrs[4]);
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
    return governorMessage(ctx, protocol, message);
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
static inline void governorThermalCap(uint32_t outCapKhz[2], uint64_t nowMs) {
    outCapKhz[0] = 0u; outCapKhz[1] = 0u;
    int32_t groups[ELDEN_TSENS_THERMAL_GROUPS] = {};
    int32_t lastMax = govLastCpuMc[0];
    if (govLastCpuMc[1] > lastMax) lastMax = govLastCpuMc[1];
    if (govLastCpuMc[2] > lastMax) lastMax = govLastCpuMc[2];
    /* Refresh TSENS every 20 ms when approaching 85 C (>=78 C), else 60 ms. */
    const uint64_t maxAgeUs = (lastMax >= 78000) ? 20000ULL : 60000ULL;
    if (!elden_tsens_read_groups_seqlock(groups, true, nowMs * 1000ULL, &govLastTsensSampleUs, maxAgeUs)) return;
    for (unsigned g = 0; g < 3u; ++g) govLastCpuMc[g] = groups[g];
    const int32_t cpussMc = (groups[2] != ELDEN_TSENS_THERMAL_NONE && groups[2] >= -40000 && groups[2] <= 150000)
        ? groups[2] : ELDEN_TSENS_THERMAL_NONE;
    /* Per-domain passive thermal throttle with 3.0 C hysteresis starting at 85.0 C (G14-M6 hard ceiling).
     * NCC0 (Silver) tracks max(CPU_D0, CPUSS); NCC1 (Prime) tracks max(CPU_D1, CPUSS). */
    static const uint32_t kStageCap[2][5] = {
        { 0u, 3072000u, 2745600u, 2000000u, 1200000u },
        { 0u, 3532800u, 3072000u, 2400000u, 1500000u },
    };
    for (unsigned d = 0u; d < 2u; ++d) {
        const int32_t domRaw = groups[d];
        int32_t domMc = (domRaw != ELDEN_TSENS_THERMAL_NONE && domRaw >= -40000 && domRaw <= 150000)
            ? domRaw : ELDEN_TSENS_THERMAL_NONE;
        if (cpussMc != ELDEN_TSENS_THERMAL_NONE && (domMc == ELDEN_TSENS_THERMAL_NONE || cpussMc > domMc)) {
            domMc = cpussMc;
        }
        if (domMc == ELDEN_TSENS_THERMAL_NONE) continue;
        if (d == 1u && govPrimeDamped != 0u) {
            outCapKhz[d] = elden_cpufreq::dampedPrimeThermalCap(
                domMc, &govThermalStage[d], &govDampedPrevMc, nowMs,
                &govThermalStepMs[d], &govDampedRelStepMs, govDampedRelMs);
            continue;
        }
        if (d == 1u && govPrimeSmooth != 0u) {
            outCapKhz[d] = elden_cpufreq::primeSmoothThermalCap(domMc, &govThermalStage[d], nowMs, &govThermalStepMs[d], govPrimeDwellMs);
            continue;
        }
        if (d == 0u && govSilverSmooth != 0u) {
            outCapKhz[d] = elden_cpufreq::silverSmoothThermalCap(domMc, &govThermalStage[d], nowMs, &govThermalStepMs[d], govPrimeDwellMs);
            continue;
        }
        const uint8_t cur = govThermalStage[d];
        const int32_t t1 = (cur >= 1u) ? 82000 : 85000;
        const int32_t t2 = (cur >= 2u) ? 87000 : 90000;
        const int32_t t3 = (cur >= 3u) ? 92000 : 95000;
        const int32_t t4 = (cur >= 4u) ? 99000 : 102000;
        uint8_t next = 0u;
        if (domMc >= t4) next = 4u;
        else if (domMc >= t3) next = 3u;
        else if (domMc >= t2) next = 2u;
        else if (domMc >= t1) next = 1u;
        govThermalStage[d] = next;
        outCapKhz[d] = kStageCap[d][next];
    }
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
    report("\nELDEN_CPU_GOV m=4 %s t=%llu s=%u e=%u w=%u sc=%u/%u fc=%u/%u r=%u/%u lv=%u,%u k=%u,%u pk=%u,%u pr=%u ts=%u,%u tc=%d,%d,%d pc=%u pm=%u b8=%u,%u,%u,%u,%u,%u,%u,%u\n",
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
        (unsigned)govLastBusyPct[4], (unsigned)govLastBusyPct[5], (unsigned)govLastBusyPct[6], (unsigned)govLastBusyPct[7]);
}
static void governorFull8Worker(void) {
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
        unsigned smoothArg = 1u;
        PE_parse_boot_argn("elden-prime-smooth", &smoothArg, sizeof(smoothArg));
        govPrimeSmooth = (smoothArg != 0u) ? 1u : 0u;
        unsigned silSmoothArg = 0u;
        PE_parse_boot_argn("elden-silver-smooth", &silSmoothArg, sizeof(silSmoothArg));
        govSilverSmooth = (silSmoothArg != 0u) ? 1u : 0u;
        unsigned dwellArg = 240u;
        PE_parse_boot_argn("elden-prime-dwell-ms", &dwellArg, sizeof(dwellArg));
        govPrimeDwellMs = (dwellArg <= 2000u) ? dwellArg : 240u;
        unsigned dampedArg = 0u;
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
        unsigned scGateArg = 85000u;
        PE_parse_boot_argn("elden-sc-turbo-c", &scGateArg, sizeof(scGateArg));
        govScTurboGateMc = (scGateArg >= 60000u && scGateArg <= 85000u) ? scGateArg : 85000u;
        unsigned fastArg = 0u;
        PE_parse_boot_argn("elden-gov-fast", &fastArg, sizeof(fastArg));
        govFastMode = (fastArg != 0u) ? 1u : 0u;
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
        unsigned cap0Khz = 3532800u, cap1Khz = 4320000u;
        PE_parse_boot_argn("elden-cpu-cap0", &cap0Khz, sizeof(cap0Khz));
        PE_parse_boot_argn("elden-cpu-cap1", &cap1Khz, sizeof(cap1Khz));
        report("\nELDEN_CPU_GOV mode=4 phase3 sc_turbo=%u mc_cap1=%u sc_gate_c=%u damped=%u rel_ms=%u fast=%u dwell_ms=%u cap1=%u\n",
            (unsigned)govScTurbo, govMcCap1Khz, govScTurboGateMc / 1000u,
            (unsigned)govPrimeDamped, govDampedRelMs, (unsigned)govFastMode, govPrimeDwellMs, cap1Khz);
        /* R2-CPU-05: Zero stale peak/min stats before initialize() so refused startup never reports stale kHz. */
        govPeakKhz[0] = govPeakKhz[1] = 0u;
        govMinKhz[0] = govMinKhz[1] = 0u;
        govThermalStage[0] = govThermalStage[1] = 0u;
        govLastCpuMc[0] = govLastCpuMc[1] = govLastCpuMc[2] = 0;
        govLastTsensSampleUs = 0ULL;
        const elden_cpufreq::Config config = {{cap0Khz, cap1Khz}, false, soffCap != 0, true, govPerfMode != 0u};
        bool initialized = false;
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
            }
        }
        governorFull8Report(initialized ? "active" : "refused", started, hz);
        if (initialized) {
            bool sampled = sampleLoads(previous); unsigned drains = 0;
            bool lastLowered = false, reportedLoweredCap = false;
            uint32_t lastTransient = 0;
            while (!elden_cpufreq::terminal(&governorControl)) {
                unsigned sleepMs = 20u;
                if (govFastMode != 0u) {
                    bool anyBusy = false;
                    for (unsigned i = 0u; i < 8u; ++i) if (govLastBusyPct[i] >= 40u) { anyBusy = true; break; }
                    /* Keep busy cadence strictly above 10 ms tick floor (governorWindows rejects <10 ms). */
                    if (anyBusy) sleepMs = 12u;
                }
                IOSleep(sleepMs); uint64_t at = counter(nullptr);
                elden_cpufreq::Input input = {};
                input.ready = governorFull8Ready(epoch);
                input.stop = __atomic_load_n(&governorStop, __ATOMIC_ACQUIRE) || !sampled;
                uint32_t seq = __atomic_load_n(&native_touch_seq, __ATOMIC_ACQUIRE);
                if (!(seq & 1)) touch = seq;
                input.touches = touch;
                input.screenState = (&elden_screen_off_state != nullptr)
                    ? __atomic_load_n(&elden_screen_off_state, __ATOMIC_ACQUIRE) : 0u;
                const uint64_t nowMs = (at - started) / (hz / 1000ULL);
                governorThermalCap(input.thermalCapKhz, nowMs);
                if (!sampleLoads(current) || !governorWindows(previous, current, hz, tick, input.cpu)) {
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
                {
                    ScmiCl5Guard scmiGuard;
                    elden_cpufreq::step(&governorControl, input);
                }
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
                if (at - printed >= 5 * hz) {
                    govLastProbeCpu = governorFull8CurrentCpu();
                    govLastProbeMhz = governorFull8MeasureMhz(hz);
                    governorFull8Report("running", started, hz);
                    printed = at;
                }
            }
        }
        governorFull8Report("end", started, hz);
        clean = governorControl.phase == elden_cpufreq::Stopped || (!governorControl.sets && governorControl.phase == elden_cpufreq::Refused);
    }
release:
    {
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
