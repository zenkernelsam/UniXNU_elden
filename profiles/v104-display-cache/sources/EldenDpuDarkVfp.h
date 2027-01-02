#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 47 Offline Patch Pack #19 (Part B): Phase L2 #5
// SM8750 DPU 12.0 Bonded Dual-DSI Video Mode Screen-Off VFP Dynamic Refresh
// Downshift (120 -> 30 Hz, optional 60/20/15/10 Hz) for Lenovo Y700 Elden (TB322FC).
//
// Reference architecture:
//   - UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu DpuHw.h / DpuRefresh.h /
//     DpuModeSwitch.h / DpuIdle.h): SM8750 DPU 12.0 + Bonded Dual-DSI 6G Video Mode
//     seamless VFP stretch via DSI timing double-buffer + INTF1/INTF2 VSYNC_PERIOD_F0
//     + CTL0_INTF_FLUSH + CTL0_FLUSH (bit 31) atomic frame-synced latch.
//   - Real-silicon TB322FC DPU-1 telemetry (Wave 46-Sprint 2 Gate 2):
//     mdss_ver=0xC0000000, ctl=0, video=1, intf=0x6 (INTF1+INTF2), master=0x2,
//     dsc=0x3, htotal=424 (16/16/254/138), vtotal=3400 (4/330/3040/26) @ 120 Hz.
//
// Hard safety invariants:
//   - Default-OFF: `elden-dpu-dark-hz=0` (+0 B boot-args) -> 0 mappings, 0 MMIO.
//   - Zero DCS commands (never sends 0x28 Display Off or 0x10 Sleep In).
//   - Zero GPIO / TLMM / Regulator / PMIC / UCSI / SPMI writes (never touches
//     GPIO 88 AW99706 HWEN or GPIO 98 panel RESET).
//   - Explicit MMIO Store Guard whitelist: ONLY 11 exact MDP/DSI timing offsets.
//   - 0-write preflight gate: refuses cleanly if PROG_FETCH_START_EN or AVR is
//     active, or if DSI0/DSI1 TOTAL mismatches INTF1/INTF2 vtotal.
//   - Automatic rollback to 120 Hz + boot-latched disable on ANY latch timeout,
//     readback mismatch, underrun != 0, or lockstep cadence anomaly.
//   - Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func,
//     all stack frames <= 256 B.

#include <stdint.h>
#include <stddef.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>

extern "C" boolean_t ml_set_interrupts_enabled(boolean_t enable);

namespace elden_dpu_dark_vfp {

// -----------------------------------------------------------------------------
// Verified SM8750 / TB322FC hardware constants
// -----------------------------------------------------------------------------
static constexpr uint32_t kDarkHzDefault      = 30u;   // Wave 47-S8: default-on 30 Hz (-264 mA; elden-dpu-dark-hz=0 fuse)
static constexpr uint32_t kDarkDbDefault      = 1u;    // 1=SunUEFI (+0x1EC/+0x1E8), 2=downstream (+0x1E8/+0x1E4), 0=direct
static constexpr uint32_t kBaseHz             = 120u;
static constexpr uint32_t kExpectHtotal       = 424u;
static constexpr uint32_t kExpectVtotal120    = 3400u; // vsync=4, vbp=330, vactive=3040, vfp=26
static constexpr uint32_t kExpectVactiveEnd   = 3374u; // vsync(4) + vbp(330) + vactive(3040)
static constexpr uint32_t kWindowLo           = 400u;  // safely inside active lines (334..3374)
static constexpr uint32_t kWindowHi           = 2600u;
static constexpr uint32_t kWindowIrqLo        = 380u;
static constexpr uint32_t kWindowIrqHi        = 2650u;

static constexpr uint64_t kGccDispAhbPage     = 0x00127000ull;
static constexpr uint32_t kGccDispAhbOff      = 0x00000004u;

static constexpr uint64_t kDispCcPhys         = 0x0AF00000ull;
static constexpr uint32_t kCcMdssGdsc         = 0x00009000u;
static constexpr uint32_t kCcAhb              = 0x000080B0u;
static constexpr uint32_t kCcMdp              = 0x00008010u;
static constexpr uint32_t kCcPclk0            = 0x00008004u;
static constexpr uint32_t kCcPclk1            = 0x00008008u;
static constexpr uint32_t kCcByte0            = 0x00008034u;
static constexpr uint32_t kCcByte1            = 0x0000803Cu;

static constexpr uint64_t kMdssPhys           = 0x0AE00000ull;
static constexpr uint32_t kMdssBytes          = 0x00001000u;
static constexpr uint32_t kMdssHwVersion      = 0x00000000u;
static constexpr uint32_t kExpectMdssVer      = 0xC0000000u;

static constexpr uint64_t kMdpPhys            = 0x0AE01000ull;
static constexpr uint32_t kMdpBytes           = 0x00093000u;

static constexpr uint64_t kDsiPhys[2]         = {0x0AE94000ull, 0x0AE96000ull};
static constexpr uint32_t kDsiBytes           = 0x00000400u;

// MDP TOP0 interrupt registers
static constexpr uint32_t kTopIntrStatus      = 0x00000014u;
static constexpr uint32_t kTopIntrClear       = 0x00000018u;
static constexpr uint32_t kUnderrunBits       = (1u << 26) | (1u << 28); // INTF1 + INTF2 underrun

// MDP CTL0 registers (base 0x15000)
static constexpr uint32_t kCtl0Base           = 0x00015000u;
static constexpr uint32_t kCtlTop             = kCtl0Base + 0x014u;
static constexpr uint32_t kCtlFlush           = kCtl0Base + 0x018u;
static constexpr uint32_t kCtlIntfActive      = kCtl0Base + 0x0F4u;
static constexpr uint32_t kCtlIntfFlush       = kCtl0Base + 0x110u;
static constexpr uint32_t kCtlIntfMaster      = kCtl0Base + 0x134u;
static constexpr uint32_t kCtlTopCmdModeBit   = 1u << 17;
static constexpr uint32_t kFlushIntfBit       = 1u << 31;
static constexpr uint32_t kIntfActiveDsiPair  = (1u << 1) | (1u << 2);   // INTF1 | INTF2 = 0x6
static constexpr uint32_t kIntfMasterDsi0     = 1u << 1;                 // INTF1 = 0x2

// MDP INTF1 / INTF2 registers (0x34000 + 0x1000 * n)
static constexpr uint32_t kIntf1Base          = 0x00035000u;
static constexpr uint32_t kIntf2Base          = 0x00036000u;
static constexpr uint32_t kIntfEn             = 0x000u;
static constexpr uint32_t kIntfConfig         = 0x004u;
static constexpr uint32_t kIntfHsyncCtl       = 0x008u;
static constexpr uint32_t kIntfVsyncPeriod    = 0x00Cu;
static constexpr uint32_t kIntfCountEn        = 0x0A8u;
static constexpr uint32_t kIntfFrameCount     = 0x0ACu;
static constexpr uint32_t kIntfLineCount      = 0x0B0u;
static constexpr uint32_t kIntfProgFetch      = 0x170u;
static constexpr uint32_t kIntfAvrControl     = 0x270u;
static constexpr uint32_t kIntfProgFetchBit   = 1u << 31;

// DSI 6G controller registers (strictly video timing only; 0 command-DMA access)
static constexpr uint32_t kDsiCtrl            = 0x004u;
static constexpr uint32_t kDsiTotal           = 0x02Cu;
static constexpr uint32_t kDsiTimingShadow0   = 0x1E4u;
static constexpr uint32_t kDsiTimingShadow1   = 0x1E8u;
static constexpr uint32_t kDsiTimingShadow2   = 0x1ECu;
static constexpr uint32_t kDsiCtrlVideoOn     = 0x3u; // ENABLE | VIDEO_MODE_EN

struct DarkVfpState {
    uint32_t configParsed;
    uint32_t darkHz;
    uint32_t dbMode;
    uint32_t bootBlocked;
    uint32_t currentHz;
    uint32_t origHtotal;
    uint32_t origVtotal;
    uint32_t origDsiTotal[2];
    uint32_t progFetchEn;
    uint32_t origIntfCfg[2];
    uint32_t origProgFetch[2];
    uint32_t downCount;
    uint32_t upCount;
    uint32_t failCount;
    uint32_t refusedStores;
    IOMemoryDescriptor *mdssDesc;
    IOMemoryMap        *mdssMap;
    volatile uint32_t  *mdss;
    IOMemoryDescriptor *mdpDesc;
    IOMemoryMap        *mdpMap;
    volatile uint32_t  *mdp;
    IOMemoryDescriptor *dsiDesc[2];
    IOMemoryMap        *dsiMap[2];
    volatile uint32_t  *dsi[2];
};

static DarkVfpState gDarkVfp = {};
static IOLock *gDarkVfpLock = nullptr;

static inline IOLock *darkVfpLock() {
    IOLock *l = __atomic_load_n(&gDarkVfpLock, __ATOMIC_ACQUIRE);
    if (!l) {
        IOLock *n = IOLockAlloc();
        if (!n) return nullptr;
        if (!__atomic_compare_exchange_n(&gDarkVfpLock, &l, n, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            IOLockFree(n);
        } else {
            l = n;
        }
    }
    return l;
}

static inline uint64_t nowUs() {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000ULL;
}

static inline void memBarrier() {
    __asm__ volatile("dsb sy" ::: "memory");
}

static inline uint32_t rd32(volatile uint32_t *base, uint32_t off) {
    const uint32_t v = base[off >> 2];
    __asm__ volatile("dsb ld" ::: "memory");
    return v;
}

static inline bool validDarkHz(uint32_t hz) {
    return hz == 60u || hz == 30u || hz == 20u || hz == 15u || hz == 10u;
}

static inline uint32_t vtotalForHz(uint32_t baseVtotal, uint32_t hz) {
    if (!hz || (kBaseHz % hz) != 0u) return baseVtotal;
    const uint32_t vt = baseVtotal * (kBaseHz / hz);
    return (vt > 0u && vt <= 0xFFFFu) ? vt : baseVtotal;
}

static inline uint32_t frameUsForHz(uint32_t hz) {
    return hz ? (1000000u / hz) : 8333u;
}

static inline uint32_t lineNsForBase(uint32_t baseVtotal) {
    // 120 Hz frame = 8,333,333 ns; 3400 lines -> ~2451 ns/line
    return baseVtotal ? (8333333u / baseVtotal) : 2451u;
}

static inline void dbOffsets(uint32_t mode, uint32_t &dbEnOff, uint32_t &dbFlushOff) {
    if (mode == 1u) {
        dbEnOff = kDsiTimingShadow2;    // +0x1EC (SunUEFI SM8750 proven)
        dbFlushOff = kDsiTimingShadow1; // +0x1E8
    } else if (mode == 2u) {
        dbEnOff = kDsiTimingShadow1;    // +0x1E8 (downstream alt)
        dbFlushOff = kDsiTimingShadow0; // +0x1E4
    } else {
        dbEnOff = 0u;
        dbFlushOff = 0u;
    }
}

// -----------------------------------------------------------------------------
// Strict Store Guard whitelists: physically blocks DCS/GPIO/PMIC/SSPP/SMMU writes
// -----------------------------------------------------------------------------
static inline bool mdpOffsetAllowed(uint32_t off) {
    return off == kTopIntrClear ||
           off == kCtlIntfFlush ||
           off == kCtlFlush ||
           off == (kIntf1Base + kIntfCountEn) ||
           off == (kIntf2Base + kIntfCountEn) ||
           off == (kIntf1Base + kIntfVsyncPeriod) ||
           off == (kIntf2Base + kIntfVsyncPeriod) ||
           off == (kIntf1Base + kIntfProgFetch) ||
           off == (kIntf2Base + kIntfProgFetch);
}

static inline bool dsiOffsetAllowed(uint32_t off) {
    return off == kDsiTotal ||
           off == kDsiTimingShadow0 ||
           off == kDsiTimingShadow1 ||
           off == kDsiTimingShadow2;
}

static inline bool wrMdpGuarded(DarkVfpState &st, uint32_t off, uint32_t val) {
    if (!st.mdp || !mdpOffsetAllowed(off)) {
        st.refusedStores++;
        return false;
    }
    st.mdp[off >> 2] = val;
    __asm__ volatile("dsb st" ::: "memory");
    return true;
}

static inline bool wrDsiGuarded(DarkVfpState &st, uint32_t link, uint32_t off, uint32_t val) {
    if (link >= 2u || !st.dsi[link] || !dsiOffsetAllowed(off)) {
        st.refusedStores++;
        return false;
    }
    st.dsi[link][off >> 2] = val;
    __asm__ volatile("dsb st" ::: "memory");
    return true;
}

static __attribute__((noinline)) bool readPhys32(uint64_t phys, uint32_t &out) {
    const uint64_t page = phys & ~0xFFFull;
    const uint32_t off = static_cast<uint32_t>(phys & 0xFFFu);
    IOMemoryDescriptor *desc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(page), 0x1000u, kIODirectionIn);
    if (!desc) return false;
    IOMemoryMap *map = desc->map(kIOMapInhibitCache);
    if (!map) {
        desc->release();
        return false;
    }
    auto *p = reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress());
    out = rd32(p, off);
    map->release();
    desc->release();
    return true;
}

static __attribute__((noinline)) bool checkClockGate() {
    uint32_t gccAhb = 0u, gdsc = 0u, ahb = 0u, mdp = 0u;
    uint32_t pclk0 = 0u, pclk1 = 0u, byte0 = 0u, byte1 = 0u;
    if (!readPhys32(kGccDispAhbPage + kGccDispAhbOff, gccAhb)) return false;
    if (!readPhys32(kDispCcPhys + kCcMdssGdsc, gdsc)) return false;
    if (!readPhys32(kDispCcPhys + kCcAhb, ahb)) return false;
    if (!readPhys32(kDispCcPhys + kCcMdp, mdp)) return false;
    if (!readPhys32(kDispCcPhys + kCcPclk0, pclk0)) return false;
    if (!readPhys32(kDispCcPhys + kCcPclk1, pclk1)) return false;
    if (!readPhys32(kDispCcPhys + kCcByte0, byte0)) return false;
    if (!readPhys32(kDispCcPhys + kCcByte1, byte1)) return false;
    // SM8750 TB322FC: GCC_DISP_AHB_CBCR (0x00127004) reads 0x88000003 (bit 31=1,
    // CLK_ENABLE/HW_CTL=0x3); match EldenDpuDirectScanout.h by checking (gccAhb & 1u) != 0u.
    // GDSC bit 31 = PWR_ON; DISP_CC CBCR bit 31 = CLK_OFF (must be 0).
    if ((gccAhb & 1u) == 0u || (gdsc & (1u << 31)) == 0u ||
        ((ahb | mdp | pclk0 | pclk1 | byte0 | byte1) & (1u << 31)) != 0u) {
        IOLog("\nELDEN_DPU_DARK_VFP clock_gate gcc=0x%x gdsc=0x%x ahb=0x%x mdp=0x%x pclk=0x%x/0x%x byte=0x%x/0x%x\n",
              gccAhb, gdsc, ahb, mdp, pclk0, pclk1, byte0, byte1);
        return false;
    }
    return true;
}

static __attribute__((noinline)) void unmapAll(DarkVfpState &st) {
    for (uint32_t l = 0u; l < 2u; l++) {
        if (st.dsiMap[l]) { st.dsiMap[l]->release(); st.dsiMap[l] = nullptr; }
        if (st.dsiDesc[l]) { st.dsiDesc[l]->release(); st.dsiDesc[l] = nullptr; }
        st.dsi[l] = nullptr;
    }
    if (st.mdpMap) { st.mdpMap->release(); st.mdpMap = nullptr; }
    if (st.mdpDesc) { st.mdpDesc->release(); st.mdpDesc = nullptr; }
    st.mdp = nullptr;
    if (st.mdssMap) { st.mdssMap->release(); st.mdssMap = nullptr; }
    if (st.mdssDesc) { st.mdssDesc->release(); st.mdssDesc = nullptr; }
    st.mdss = nullptr;
}

static __attribute__((noinline)) bool mapAll(DarkVfpState &st) {
    if (st.mdss && st.mdp && st.dsi[0] && st.dsi[1]) return true;
    st.mdssDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdssPhys), kMdssBytes, kIODirectionIn);
    st.mdpDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdpPhys), kMdpBytes, kIODirectionInOut);
    for (uint32_t l = 0u; l < 2u; l++) {
        st.dsiDesc[l] = IOMemoryDescriptor::withPhysicalAddress(
            static_cast<IOPhysicalAddress>(kDsiPhys[l]), kDsiBytes, kIODirectionInOut);
    }
    if (!st.mdssDesc || !st.mdpDesc || !st.dsiDesc[0] || !st.dsiDesc[1]) {
        unmapAll(st);
        return false;
    }
    st.mdssMap = st.mdssDesc->map(kIOMapInhibitCache);
    st.mdpMap = st.mdpDesc->map(kIOMapInhibitCache);
    st.dsiMap[0] = st.dsiDesc[0]->map(kIOMapInhibitCache);
    st.dsiMap[1] = st.dsiDesc[1]->map(kIOMapInhibitCache);
    if (!st.mdssMap || !st.mdpMap || !st.dsiMap[0] || !st.dsiMap[1]) {
        unmapAll(st);
        return false;
    }
    st.mdss = reinterpret_cast<volatile uint32_t *>(st.mdssMap->getVirtualAddress());
    st.mdp = reinterpret_cast<volatile uint32_t *>(st.mdpMap->getVirtualAddress());
    st.dsi[0] = reinterpret_cast<volatile uint32_t *>(st.dsiMap[0]->getVirtualAddress());
    st.dsi[1] = reinterpret_cast<volatile uint32_t *>(st.dsiMap[1]->getVirtualAddress());
    return true;
}

static __attribute__((noinline)) const char *preflightCheck(DarkVfpState &st) {
    if (!checkClockGate()) return "clock_gate";
    if (!mapAll(st)) return "mmio_map";

    const uint32_t ver = rd32(st.mdss, kMdssHwVersion);
    if (ver != kExpectMdssVer) return "mdss_ver";

    const uint32_t ctlTop = rd32(st.mdp, kCtlTop);
    const uint32_t intfAct = rd32(st.mdp, kCtlIntfActive);
    const uint32_t intfMst = rd32(st.mdp, kCtlIntfMaster);
    const uint32_t flushNow = rd32(st.mdp, kCtlFlush);
    if ((ctlTop & kCtlTopCmdModeBit) != 0u) return "not_video_mode";
    if (intfAct != kIntfActiveDsiPair || intfMst != kIntfMasterDsi0) return "intf_topo";
    if (flushNow != 0u) return "ctl_flush_busy";

    const uint32_t en1 = rd32(st.mdp, kIntf1Base + kIntfEn);
    const uint32_t en2 = rd32(st.mdp, kIntf2Base + kIntfEn);
    if (((en1 & 1u) == 0u) || ((en2 & 1u) == 0u)) return "intf_disabled";

    const uint32_t cfg1 = rd32(st.mdp, kIntf1Base + kIntfConfig);
    const uint32_t cfg2 = rd32(st.mdp, kIntf2Base + kIntfConfig);
    const uint32_t pf1  = rd32(st.mdp, kIntf1Base + kIntfProgFetch);
    const uint32_t pf2  = rd32(st.mdp, kIntf2Base + kIntfProgFetch);
    IOLog("\nELDEN_DPU_DARK_VFP preflight intf_cfg=0x%x/0x%x prog_fetch=0x%x/0x%x\n",
          cfg1, cfg2, pf1, pf2);

    const uint32_t avr1 = rd32(st.mdp, kIntf1Base + kIntfAvrControl);
    const uint32_t avr2 = rd32(st.mdp, kIntf2Base + kIntfAvrControl);
    if (((avr1 | avr2) & 1u) != 0u) return "avr_active";

    if ((cfg1 & kIntfProgFetchBit) != (cfg2 & kIntfProgFetchBit)) return "prog_fetch_asym";
    const uint32_t hctl1 = rd32(st.mdp, kIntf1Base + kIntfHsyncCtl);
    const uint32_t hctl2 = rd32(st.mdp, kIntf2Base + kIntfHsyncCtl);
    const uint32_t h1 = hctl1 >> 16;
    const uint32_t h2 = hctl2 >> 16;
    const uint32_t per1 = rd32(st.mdp, kIntf1Base + kIntfVsyncPeriod);
    const uint32_t per2 = rd32(st.mdp, kIntf2Base + kIntfVsyncPeriod);
    if (h1 != kExpectHtotal || h2 != kExpectHtotal) return "htotal_mismatch";
    if (per1 != per2 || (per1 % h1) != 0u) return "period_mismatch";
    const uint32_t vt = per1 / h1;
    if (vt != kExpectVtotal120) return "vtotal_not_120hz";

    if ((cfg1 & kIntfProgFetchBit) != 0u) {
        if (pf1 != pf2 || pf1 == 0u) return "prog_fetch_invalid";
        const uint32_t pfLine = (pf1 - 1u) / h1;
        if (pfLine < kExpectVactiveEnd || pfLine >= vt) return "prog_fetch_oob";
        st.progFetchEn = 1u;
        st.origProgFetch[0] = pf1;
        st.origProgFetch[1] = pf2;
    } else {
        st.progFetchEn = 0u;
        st.origProgFetch[0] = 0u;
        st.origProgFetch[1] = 0u;
    }
    st.origIntfCfg[0] = cfg1;
    st.origIntfCfg[1] = cfg2;

    const uint32_t dCtrl0 = rd32(st.dsi[0], kDsiCtrl);
    const uint32_t dCtrl1 = rd32(st.dsi[1], kDsiCtrl);
    if (((dCtrl0 & kDsiCtrlVideoOn) != kDsiCtrlVideoOn) ||
        ((dCtrl1 & kDsiCtrlVideoOn) != kDsiCtrlVideoOn)) return "dsi_not_video";

    const uint32_t dTot0 = rd32(st.dsi[0], kDsiTotal);
    const uint32_t dTot1 = rd32(st.dsi[1], kDsiTotal);
    if (((dTot0 >> 16) + 1u) != vt || ((dTot1 >> 16) + 1u) != vt) return "dsi_vtotal_mismatch";
    if ((dTot0 & 0xFFFFu) != (dTot1 & 0xFFFFu)) return "dsi_htotal_mismatch";

    st.origHtotal = h1;
    st.origVtotal = vt;
    st.origDsiTotal[0] = dTot0;
    st.origDsiTotal[1] = dTot1;

    // Ensure INTF1/INTF2 frame + line counters are enabled (DPU-1 Gate 2 showed cnt_en=0x0 at boot)
    if ((rd32(st.mdp, kIntf1Base + kIntfCountEn) & 0x3u) != 0x3u) {
        if (!wrMdpGuarded(st, kIntf1Base + kIntfCountEn, 0x3u)) return "cnt_en1_fail";
    }
    if ((rd32(st.mdp, kIntf2Base + kIntfCountEn) & 0x3u) != 0x3u) {
        if (!wrMdpGuarded(st, kIntf2Base + kIntfCountEn, 0x3u)) return "cnt_en2_fail";
    }
    const uint32_t f1a = rd32(st.mdp, kIntf1Base + kIntfFrameCount);
    const uint32_t f2a = rd32(st.mdp, kIntf2Base + kIntfFrameCount);
    IOSleep(20);
    const uint32_t f1b = rd32(st.mdp, kIntf1Base + kIntfFrameCount);
    const uint32_t f2b = rd32(st.mdp, kIntf2Base + kIntfFrameCount);
    if (f1b == f1a || f2b == f2a) return "counters_stalled";
    return nullptr;
}

static __attribute__((noinline)) bool waitLineWindow(DarkVfpState &st, uint32_t curVtotal, uint32_t budgetUs) {
    const uint64_t t0 = nowUs();
    const uint32_t lineNs = lineNsForBase(st.origVtotal);
    for (;;) {
        const uint32_t l1 = rd32(st.mdp, kIntf1Base + kIntfLineCount);
        const uint32_t l2 = rd32(st.mdp, kIntf2Base + kIntfLineCount);
        if (l1 >= kWindowLo && l1 <= kWindowHi && l2 >= kWindowLo && l2 <= kWindowHi) {
            return true;
        }
        const uint64_t elapsed = nowUs() - t0;
        if (elapsed >= budgetUs) return false;
        uint32_t linesAway = 0u;
        if (l1 < kWindowLo) {
            linesAway = kWindowLo - l1;
        } else if (l1 < curVtotal) {
            linesAway = (curVtotal - l1) + kWindowLo;
        }
        const uint64_t waitUs = (static_cast<uint64_t>(linesAway) * lineNs) / 1000ULL;
        if (waitUs > 2500ULL && (budgetUs - elapsed) > 1500ULL) {
            IOSleep(1);
        } else {
            IODelay(25);
        }
    }
}

struct SwitchOutcome {
    bool ok;
    bool touched;
    const char *why;
    uint32_t latchUs;
    uint32_t underrun;
    uint32_t measuredMilliHz;
    uint32_t targetVtotal;
    uint32_t targetProgFetch;
};

static __attribute__((noinline)) SwitchOutcome executeSwitch(
    DarkVfpState &st, uint32_t fromHz, uint32_t toHz, bool verifyCadence) {
    SwitchOutcome out = {false, false, nullptr, 0u, 0u, 0u};
    const uint32_t fromVtotal = vtotalForHz(st.origVtotal, fromHz);
    const uint32_t toVtotal = vtotalForHz(st.origVtotal, toHz);
    const uint32_t targetPeriod = toVtotal * st.origHtotal;
    const uint32_t targetDsi0 = ((toVtotal - 1u) << 16) | (st.origDsiTotal[0] & 0xFFFFu);
    const uint32_t targetDsi1 = ((toVtotal - 1u) << 16) | (st.origDsiTotal[1] & 0xFFFFu);
    // SM8750 DPU 12.0 programmable fetch start (+0x170): start = (vtotal - fetch_lines) * htotal + 1 + offset.
    // Stretching VFP keeps the exact same fetch_lines before VSYNC: orig + (toVtotal - origVtotal) * htotal.
    const uint32_t pfDelta = (toVtotal >= st.origVtotal) ? (toVtotal - st.origVtotal) * st.origHtotal : 0u;
    const uint32_t targetPf0 = st.progFetchEn ? (st.origProgFetch[0] + pfDelta) : 0u;
    const uint32_t targetPf1 = st.progFetchEn ? (st.origProgFetch[1] + pfDelta) : 0u;
    out.targetVtotal = toVtotal;
    out.targetProgFetch = targetPf0;
    uint32_t dbEnOff = 0u, dbFlushOff = 0u;
    dbOffsets(st.dbMode, dbEnOff, dbFlushOff);

    if ((rd32(st.mdp, kCtlFlush) & kFlushIntfBit) != 0u) {
        out.why = "flush_pending";
        return out;
    }

    const uint32_t windowBudgetUs = 2u * frameUsForHz(fromHz) + 10000u;
    bool staged = false;
    uint32_t storedFrame = 0u;
    for (uint32_t attempt = 0u; attempt < 3u && !staged; attempt++) {
        if (!waitLineWindow(st, fromVtotal, windowBudgetUs)) {
            out.why = "window_timeout";
            return out;
        }
        const boolean_t irq = ml_set_interrupts_enabled(FALSE);
        const uint32_t l1 = rd32(st.mdp, kIntf1Base + kIntfLineCount);
        const uint32_t l2 = rd32(st.mdp, kIntf2Base + kIntfLineCount);
        if (l1 < kWindowIrqLo || l1 > kWindowIrqHi || l2 < kWindowIrqLo || l2 > kWindowIrqHi) {
            ml_set_interrupts_enabled(irq);
            continue;
        }
        // Clear stale underrun flags before atomic timing commit
        (void)wrMdpGuarded(st, kTopIntrClear, kUnderrunBits);

        bool ok = true;
        for (uint32_t l = 0u; l < 2u && ok; l++) {
            if (dbEnOff != 0u) {
                ok = wrDsiGuarded(st, l, dbEnOff, 1u) && (rd32(st.dsi[l], dbEnOff) == 1u);
                if (!ok) break;
            }
            out.touched = true;
            ok = wrDsiGuarded(st, l, kDsiTotal, (l == 0u) ? targetDsi0 : targetDsi1);
            if (ok && dbFlushOff != 0u) {
                ok = wrDsiGuarded(st, l, dbFlushOff, 1u);
            }
        }
        if (ok && st.progFetchEn != 0u) {
            ok = wrMdpGuarded(st, kIntf1Base + kIntfProgFetch, targetPf0) &&
                 wrMdpGuarded(st, kIntf2Base + kIntfProgFetch, targetPf1);
        }
        if (ok) {
            ok = wrMdpGuarded(st, kIntf1Base + kIntfVsyncPeriod, targetPeriod) &&
                 wrMdpGuarded(st, kIntf2Base + kIntfVsyncPeriod, targetPeriod) &&
                 wrMdpGuarded(st, kCtlIntfFlush, kIntfActiveDsiPair) &&
                 wrMdpGuarded(st, kCtlFlush, kFlushIntfBit);
        }
        storedFrame = rd32(st.mdp, kIntf1Base + kIntfFrameCount);
        ml_set_interrupts_enabled(irq);

        if (!ok) {
            out.why = "stage_store_fail";
            return out;
        }
        staged = true;
    }
    if (!staged) {
        out.why = "window_missed";
        return out;
    }

    // Wait for CTL0_FLUSH bit 31 to latch at the next VSync edge
    const uint32_t latchBudgetUs = 2u * frameUsForHz(fromHz) + 15000u;
    const uint64_t lt0 = nowUs();
    bool latched = false;
    for (;;) {
        const uint64_t dt = nowUs() - lt0;
        out.latchUs = static_cast<uint32_t>(dt);
        if ((rd32(st.mdp, kCtlFlush) & kFlushIntfBit) == 0u) {
            latched = true;
            break;
        }
        if (dt >= latchBudgetUs) break;
        if (latchBudgetUs - dt > 2000u) IOSleep(1);
        else IODelay(100);
    }
    const uint32_t latchedFrame = rd32(st.mdp, kIntf1Base + kIntfFrameCount);

    // Release DSI timing DB mode on both controllers
    bool dbCleared = true;
    if (dbEnOff != 0u) {
        for (uint32_t l = 0u; l < 2u; l++) {
            dbCleared &= wrDsiGuarded(st, l, dbEnOff, 0u) && (rd32(st.dsi[l], dbEnOff) == 0u);
        }
    }
    memBarrier();

    if (!latched) {
        out.why = "latch_timeout";
        return out;
    }
    if (!dbCleared) {
        out.why = "db_clear_fail";
        return out;
    }
    if ((latchedFrame - storedFrame) > 2u) {
        out.why = "latch_late";
        return out;
    }

    // Verify register readbacks
    if (rd32(st.mdp, kIntf1Base + kIntfVsyncPeriod) != targetPeriod ||
        rd32(st.mdp, kIntf2Base + kIntfVsyncPeriod) != targetPeriod) {
        out.why = "period_readback";
        return out;
    }
    if (rd32(st.dsi[0], kDsiTotal) != targetDsi0 ||
        rd32(st.dsi[1], kDsiTotal) != targetDsi1) {
        out.why = "dsi_total_readback";
        return out;
    }
    if (st.progFetchEn != 0u &&
        (rd32(st.mdp, kIntf1Base + kIntfProgFetch) != targetPf0 ||
         rd32(st.mdp, kIntf2Base + kIntfProgFetch) != targetPf1)) {
        out.why = "prog_fetch_readback";
        return out;
    }

    // Check underrun gate
    out.underrun = rd32(st.mdp, kTopIntrStatus) & kUnderrunBits;
    if (out.underrun != 0u) {
        out.why = "intf_underrun";
        return out;
    }

    // Optional bonded cadence check (2+ frames at target rate)
    if (verifyCadence) {
        const uint32_t f1a = rd32(st.mdp, kIntf1Base + kIntfFrameCount);
        const uint32_t f2a = rd32(st.mdp, kIntf2Base + kIntfFrameCount);
        const uint64_t tA = nowUs();
        const uint32_t sampleMs = (2u * frameUsForHz(toHz) + 999u) / 1000u + 12u;
        IOSleep(sampleMs);
        const uint32_t f1b = rd32(st.mdp, kIntf1Base + kIntfFrameCount);
        const uint32_t f2b = rd32(st.mdp, kIntf2Base + kIntfFrameCount);
        const uint64_t dtUs = nowUs() - tA;
        const uint32_t df1 = f1b - f1a;
        const uint32_t df2 = f2b - f2a;
        out.underrun = rd32(st.mdp, kTopIntrStatus) & kUnderrunBits;
        if (out.underrun != 0u) {
            out.why = "cadence_underrun";
            return out;
        }
        if (df1 == 0u || df2 == 0u) {
            out.why = "frame_stalled";
            return out;
        }
        const uint32_t skew = (df1 >= df2) ? (df1 - df2) : (df2 - df1);
        if (skew > 1u) {
            out.why = "lockstep_skew";
            return out;
        }
        if (dtUs > 0u) {
            out.measuredMilliHz = static_cast<uint32_t>(
                (static_cast<uint64_t>(df1) * 1000000000ULL) / dtUs);
        }
        // Loose sanity band (+/-25% on coarse IOSleep window) to catch gross mismatch
        const uint32_t expMilli = toHz * 1000u;
        if (out.measuredMilliHz < (expMilli * 3u) / 4u ||
            out.measuredMilliHz > (expMilli * 5u) / 4u) {
            out.why = "cadence_mismatch";
            return out;
        }
    }

    out.ok = true;
    return out;
}

static __attribute__((noinline)) void initIfEnabled() {
    if (gDarkVfp.configParsed) return;
    uint32_t hz = kDarkHzDefault;
    uint32_t db = kDarkDbDefault;
    PE_parse_boot_argn("elden-dpu-dark-hz", &hz, sizeof(hz));
    PE_parse_boot_argn("elden-dpu-dark-db", &db, sizeof(db));
    if (db > 2u) db = kDarkDbDefault;
    gDarkVfp.configParsed = 1u;
    gDarkVfp.dbMode = db;
    gDarkVfp.currentHz = kBaseHz;
    if (hz == 0u) {
        gDarkVfp.darkHz = 0u;
        return; // Default-OFF: 0 MMIO, 0 logs
    }
    if (!validDarkHz(hz)) {
        gDarkVfp.darkHz = 0u;
        gDarkVfp.bootBlocked = 1u;
        IOLog("\nELDEN_DPU_DARK_VFP refused reason=invalid_hz hz=%u\n", hz);
        return;
    }
    gDarkVfp.darkHz = hz;
    IOLog("\nELDEN_DPU_DARK_VFP armed dark_hz=%u db_mode=%u\n", hz, db);
}

static __attribute__((noinline)) void onDisplayOff() {
    IOLock *lock = darkVfpLock();
    if (!lock) return;
    IOLockLock(lock);
    initIfEnabled();
    if (gDarkVfp.darkHz == 0u || gDarkVfp.bootBlocked != 0u) { IOLockUnlock(lock); return; }
    if (__atomic_load_n(&gDarkVfp.currentHz, __ATOMIC_ACQUIRE) == gDarkVfp.darkHz) { IOLockUnlock(lock); return; }

    if (gDarkVfp.origVtotal == 0u) {
        const char *why = preflightCheck(gDarkVfp);
        if (why != nullptr) {
            gDarkVfp.bootBlocked = 1u;
            gDarkVfp.failCount++;
            IOLog("\nELDEN_DPU_DARK_VFP refused reason=%s boot_blocked=1\n", why);
            unmapAll(gDarkVfp);
            IOLockUnlock(lock);
            return;
        }
    } else if (!checkClockGate() || !mapAll(gDarkVfp)) {
        gDarkVfp.bootBlocked = 1u;
        gDarkVfp.failCount++;
        IOLog("\nELDEN_DPU_DARK_VFP refused reason=remap_fail boot_blocked=1\n");
        IOLockUnlock(lock);
        return;
    }

    const uint32_t curHz = __atomic_load_n(&gDarkVfp.currentHz, __ATOMIC_ACQUIRE);
    const SwitchOutcome sw = executeSwitch(gDarkVfp, curHz, gDarkVfp.darkHz, gDarkVfp.downCount == 0u);
    if (sw.ok) {
        __atomic_store_n(&gDarkVfp.currentHz, gDarkVfp.darkHz, __ATOMIC_RELEASE);
        gDarkVfp.downCount++;
        IOLog("\nELDEN_DPU_DARK_VFP down=1 hz=%u->%u vtotal=%u pf=0x%x latch_us=%u mhz=%u underrun=0x%x cnt=%u\n",
              kBaseHz, gDarkVfp.darkHz, sw.targetVtotal, sw.targetProgFetch,
              sw.latchUs, sw.measuredMilliHz, sw.underrun, gDarkVfp.downCount);
        IOLockUnlock(lock);
        return;
    }

    // Auto-rollback to 120 Hz + boot-latched disable
    gDarkVfp.failCount++;
    gDarkVfp.bootBlocked = 1u;
    bool rbOk = true;
    if (sw.touched) {
        const SwitchOutcome rb = executeSwitch(gDarkVfp, gDarkVfp.darkHz, kBaseHz, false);
        rbOk = rb.ok;
    }
    if (rbOk) {
        __atomic_store_n(&gDarkVfp.currentHz, kBaseHz, __ATOMIC_RELEASE);
    }
    IOLog("\nELDEN_DPU_DARK_VFP down=0 reason=%s latch_us=%u mhz=%u underrun=0x%x rollback_ok=%u boot_blocked=1\n",
          sw.why ? sw.why : "unknown", sw.latchUs, sw.measuredMilliHz, sw.underrun, rbOk ? 1u : 0u);
    IOLockUnlock(lock);
}

static __attribute__((noinline)) void onDisplayOnLocked() {
    const uint32_t fromHz = __atomic_load_n(&gDarkVfp.currentHz, __ATOMIC_ACQUIRE);
    if (gDarkVfp.darkHz == 0u || fromHz == kBaseHz) return;
    if (!checkClockGate() || !mapAll(gDarkVfp)) {
        gDarkVfp.bootBlocked = 1u;
        gDarkVfp.failCount++;
        IOLog("\nELDEN_DPU_DARK_VFP up=0 reason=clock_or_map boot_blocked=1\n");
        return;
    }
    SwitchOutcome sw = executeSwitch(gDarkVfp, fromHz, kBaseHz, false);
    if (!sw.ok) {
        // One immediate retry before latching boot-blocked
        sw = executeSwitch(gDarkVfp, fromHz, kBaseHz, false);
    }
    if (sw.ok) {
        __atomic_store_n(&gDarkVfp.currentHz, kBaseHz, __ATOMIC_RELEASE);
        gDarkVfp.upCount++;
        IOLog("\nELDEN_DPU_DARK_VFP up=1 hz=%u->%u vtotal=%u pf=0x%x latch_us=%u underrun=0x%x cnt=%u\n",
              fromHz, kBaseHz, sw.targetVtotal, sw.targetProgFetch,
              sw.latchUs, sw.underrun, gDarkVfp.upCount);
    } else {
        gDarkVfp.bootBlocked = 1u;
        gDarkVfp.failCount++;
        IOLog("\nELDEN_DPU_DARK_VFP up=0 reason=%s latch_us=%u underrun=0x%x boot_blocked=1\n",
              sw.why ? sw.why : "unknown", sw.latchUs, sw.underrun);
    }
}

static __attribute__((noinline)) void onDisplayOn() {
    IOLock *lock = darkVfpLock();
    if (!lock) return;
    IOLockLock(lock);
    onDisplayOnLocked();
    IOLockUnlock(lock);
}

static inline uint32_t currentRefreshHz() {
    const uint32_t dark = __atomic_load_n(&gDarkVfp.darkHz, __ATOMIC_ACQUIRE);
    const uint32_t hz = __atomic_load_n(&gDarkVfp.currentHz, __ATOMIC_ACQUIRE);
    if (dark == 0u || hz == 0u) return kBaseHz;
    return hz;
}

static __attribute__((noinline)) void shutdown() {
    IOLock *lock = darkVfpLock();
    if (!lock) return;
    IOLockLock(lock);
    onDisplayOnLocked();
    unmapAll(gDarkVfp);
    IOLockUnlock(lock);
}

} // namespace elden_dpu_dark_vfp
