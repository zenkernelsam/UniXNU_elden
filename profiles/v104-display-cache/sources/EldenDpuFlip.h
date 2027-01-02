#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 46 Offline Patch Pack #07: Phase DPU-3 Step 1+2
// SM8750 DPU 12.0 CTL_FLUSH + GIC SPI 83 (INTID 115) VSync IRQ + VIG0/VIG1
// SRC0_ADDR +64-row hardware flip self-test for Lenovo Y700 Elden (TB322FC).
//
// Aligned with UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu DpuHw.h /
// DpuFlip.h / DpuFlip.cpp / PianoIrq.h) and locked to real-silicon DPU-1
// telemetry (Wave 46-Sprint 2 @ 7970e2e):
//   - mdss_ver=0xc0000000 (DPU 12.0), ctl=0, video=1 (Bonded Dual-DSI Video Mode)
//   - INTF1 + INTF2, LM0 + LM1, VIG0 952x3040@0,0 + VIG1 952x3040@952,0
//   - ystride0=7616 B, linear BGRA (rot90=0), splash=0xFC800000 (len 0x2B00000)
//   - APPS_SMMU 0x800 bank=2 (sid800=bankOff)
//
// Safety invariants:
//   - Default-off: `elden-dpu-flip=0` => 0 MMIO, 0 IRQ, 0 threads, +0 B boot-args
//   - Step 1 (`elden-dpu-flip=1`): NEVER writes SRC0_ADDR (physically blocked in
//     Store Guard); attaches SPI 83 (INTID 115, mutually exclusive with
//     EldenMdpLineWaiter), runs empty CTL_FLUSH + TOP0 underrun (bit 26/28)
//     self-check; auto-falls back to polling on underrun, storm, or 3x IRQ miss.
//   - Step 2 (`elden-dpu-flip=2`): Only after Step 1 PASS; briefly shifts
//     VIG0/VIG1 SRC0_ADDR by +64 rows (+487424 B = +0x77000) with CTL_FLUSH,
//     immediately restores 0xFC800000 + readback verification, logs latency
//     and underrun=0 gate.
//   - Strict Store Guard whitelist: ONLY 5 MDP offsets permitted; 0 DSI/C-PHY,
//     0 TLMM, 0 SMMU SMR/S2CR, 0 AW99706/PMIC/SPMI/RPMh access.
//   - Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func,
//     every function stack frame <= 512 B.

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_FLIP_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include <kern/thread.h>
#include <kern/sched_prim.h>

extern "C" IOReturn armcpu_spi_attach(uint32_t intid, bool edge, void (*handler)(void *),
                                      void *context, uint32_t *readback, uint64_t *router) __attribute__((weak_import));
extern "C" IOReturn armcpu_spi_mask(uint32_t intid, bool masked) __attribute__((weak_import));
extern "C" uint64_t armcpu_spi_count(uint32_t intid) __attribute__((weak_import));
#endif

namespace elden_dpu_flip {

// -----------------------------------------------------------------------------
// Verified SM8750 / TB322FC hardware constants (DPU-1 silicon-locked)
// -----------------------------------------------------------------------------
static constexpr uint64_t kGccDispAhbPage     = 0x00127000ull;
static constexpr uint32_t kGccDispAhbOff      = 0x00000004u;

static constexpr uint64_t kDispCcPhys         = 0x0AF00000ull;
static constexpr uint32_t kCcMdssGdsc         = 0x00009000u;
static constexpr uint32_t kCcAhb              = 0x000080B0u;
static constexpr uint32_t kCcMdp              = 0x00008010u;

static constexpr uint64_t kMdssPhys           = 0x0AE00000ull;
static constexpr uint32_t kMdssBytes          = 0x00001000u;
static constexpr uint32_t kMdssHwVersion      = 0x00000000u;
static constexpr uint32_t kMdssIntrStatus     = 0x00000010u;
static constexpr uint32_t kMdssIntrMdpBit     = 1u << 0;

static constexpr uint64_t kMdpPhys            = 0x0AE01000ull;
static constexpr uint32_t kMdpBytes           = 0x00093000u;

// TOP0 interrupt registers (MDP-relative)
static constexpr uint32_t kTopIntrEn          = 0x00000010u;
static constexpr uint32_t kTopIntrStatus      = 0x00000014u;
static constexpr uint32_t kTopIntrClear       = 0x00000018u;
static constexpr uint32_t kVsyncIntf1Bit      = 1u << 27;
static constexpr uint32_t kUnderrunBits       = (1u << 26) | (1u << 28); // INTF1 | INTF2

// SSPP VIG0 & VIG1 (MDP-relative)
static constexpr uint32_t kVig0Base           = 0x00004000u;
static constexpr uint32_t kVig1Base           = 0x00006000u;
static constexpr uint32_t kSsppSrcSize        = 0x00000000u;
static constexpr uint32_t kSsppOutSize        = 0x0000000Cu;
static constexpr uint32_t kSsppOutXy          = 0x00000010u;
static constexpr uint32_t kSsppSrc0Addr       = 0x00000014u;
static constexpr uint32_t kSsppYStride0       = 0x00000024u;
static constexpr uint32_t kSsppSrcFormat      = 0x00000030u;
static constexpr uint32_t kSrcFormatRot90Bit  = 1u << 11;

static constexpr uint32_t kVig0Src0AddrOff    = kVig0Base + kSsppSrc0Addr; // 0x04014
static constexpr uint32_t kVig1Src0AddrOff    = kVig1Base + kSsppSrc0Addr; // 0x06014

// CTL0 (MDP-relative)
static constexpr uint32_t kCtl0Base           = 0x00015000u;
static constexpr uint32_t kCtlTop             = kCtl0Base + 0x00000014u;
static constexpr uint32_t kCtlFlush           = kCtl0Base + 0x00000018u; // 0x15018
static constexpr uint32_t kCtlIntfActive      = kCtl0Base + 0x000000F4u;
static constexpr uint32_t kCtlFetchActive     = kCtl0Base + 0x000000FCu;
static constexpr uint32_t kCtlTopCmdModeBit   = 1u << 17;
static constexpr uint32_t kCtlFlushVig01Mask  = (1u << 0) | (1u << 1);   // 0x3
static constexpr uint32_t kCtlIntf12Mask      = (1u << 1) | (1u << 2);   // 0x6
static constexpr uint32_t kCtlFetchVig01Mask  = (1u << 16) | (1u << 17); // 0x30000

// INTF1 & INTF2 (MDP-relative)
static constexpr uint32_t kIntf1Base          = 0x00035000u;
static constexpr uint32_t kIntf2Base          = 0x00036000u;
static constexpr uint32_t kIntfTimingEn       = 0x00000000u;
static constexpr uint32_t kIntfFrameCount     = 0x000000ACu;
static constexpr uint32_t kIntfLineCount      = 0x000000B0u;

// GIC SPI 83 => INTID 115 (level-high)
static constexpr uint32_t kSpiMdss            = 83u;
static constexpr uint32_t kIntidMdss          = 32u + kSpiMdss; // 115

// TB322FC locked UEFI GOP framebuffer geometry
static constexpr uint32_t kSplashPhys         = 0xFC800000u;
static constexpr uint32_t kSplashBytes        = 0x02B00000u;
static constexpr uint32_t kPanelWidth         = 1904u;
static constexpr uint32_t kPanelHeight        = 3040u;
static constexpr uint32_t kSplashStride       = 7616u;           // 1904 * 4
static constexpr uint32_t kFrameBytes         = kPanelHeight * kSplashStride; // 23,152,640 B
static constexpr uint32_t kShiftRows          = 64u;
static constexpr uint32_t kShiftBytes         = kShiftRows * kSplashStride;   // 487,424 B (0x77000)

// Self-test pacing & safety budgets
static constexpr uint32_t kStep1Reflushes     = 3u;
static constexpr uint32_t kLatchTimeoutUs     = 50000u; // 50 ms (>= 6 frames @ 120 Hz)
static constexpr uint32_t kIrqSliceUs         = 10000u; // 10 ms per IRQ wait slice
static constexpr uint32_t kIrqMissLimit       = 3u;     // 3 consecutive misses -> poll fallback
static constexpr uint32_t kStormWindowMs      = 100u;
static constexpr uint32_t kStormStrayLimit    = 2000u;
static constexpr uint32_t kDefaultDelayMs     = 1000u;
static constexpr uint32_t kDefaultHoldMs      = 500u;

// -----------------------------------------------------------------------------
// Low-level pure-scalar ARM64 MMIO helpers (no FP/SIMD, explicit ldr/str + dsb)
// -----------------------------------------------------------------------------
static inline uint32_t mmioRd32(uintptr_t addr) {
    uint32_t val = 0u;
#if defined(__aarch64__)
    __asm__ volatile("ldr %w0, [%1]" : "=r"(val) : "r"(addr) : "memory");
#else
    val = *reinterpret_cast<const volatile uint32_t *>(addr);
#endif
    return val;
}

static inline void mmioWr32(uintptr_t addr, uint32_t val) {
#if defined(__aarch64__)
    __asm__ volatile("str %w0, [%1]" : : "r"(val), "r"(addr) : "memory");
#else
    *reinterpret_cast<volatile uint32_t *>(addr) = val;
#endif
}

static inline void memBarrier() {
#if defined(__aarch64__)
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

static inline bool cbcrOnOrHwGated(uint32_t v) {
    if (v == 0xFFFFFFFFu) return false;
    if ((v >> 31) == 0u) return true;
    return (v & 0x3u) == 0x3u; // CLK_ENABLE=1 | HW_CTL=1 (SM8750 0x88000003)
}

static inline bool gdscPowered(uint32_t v) {
    return v != 0xFFFFFFFFu && ((v >> 31) & 1u) != 0u;
}

static inline bool cbcrRunning(uint32_t v) {
    return v != 0xFFFFFFFFu && ((v >> 31) == 0u);
}

// Pure-scalar POD state (zero-initialized in .bss => 0 __DATA,__mod_init_func)
struct LatchResult {
    bool     ok;
    uint32_t us;
    uint32_t irqs;
    uint32_t polls;
    uint32_t flushLeft;
};

struct FlipRuntime {
    volatile uint32_t started;
    volatile uint32_t running;
    volatile uint32_t stopRequested;
    uint32_t          mode;          // 0=off, 1=Step1, 2=Step2
    uint32_t          delayMs;
    uint32_t          holdMs;

#ifndef ELDEN_DPU_FLIP_HOST_TEST
    IOMemoryDescriptor *mdssDesc;
    IOMemoryMap        *mdssMap;
    IOMemoryDescriptor *mdpDesc;
    IOMemoryMap        *mdpMap;
#endif
    uintptr_t         mdssVa;
    uintptr_t         mdpVa;

    // Store Guard state
    bool              allowAddrWrite;
    uint64_t          stores;
    uint64_t          refusedStores;

    // Locked UEFI GOP original pipe state
    uint32_t          vig0OrigAddr;
    uint32_t          vig1OrigAddr;
    uint32_t          vig0YStride0;
    uint32_t          vig1YStride0;
    uint32_t          foundIntrEn;
    uint32_t          intrEnShadow;

    // SPI 83 VSync IRQ + Storm Guard + Fallback state
    volatile uint32_t irqAttached;
    volatile uint32_t irqFallbackPoll;
    volatile uint32_t irqStormTripped;
    volatile uint32_t irqStickyBits;
    volatile uint32_t waiterGen;
    volatile uint64_t isrHits;
    volatile uint64_t isrStrays;
    uint64_t          stormWindowStartTicks;
    uint64_t          stormWindowTicks;
    uint32_t          stormWindowStrays;
    uint32_t          irqMissRun;
};

static FlipRuntime gFlip = {};

#ifndef ELDEN_DPU_FLIP_HOST_TEST

static inline uint64_t nowUs() {
    uint64_t ns = 0ull;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000ull;
}

static __attribute__((noinline)) uint32_t readOnePhysRo(uint64_t pagePhys, uint32_t off) {
    if (off > 0xFFCu || (off & 3u) != 0u) return 0xFFFFFFFFu;
    IOMemoryDescriptor *d = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(pagePhys), 0x1000u, kIODirectionIn);
    if (!d) return 0xFFFFFFFFu;
    IOMemoryMap *m = d->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
    uint32_t v = 0xFFFFFFFFu;
    if (m && m->getVirtualAddress() != 0 && m->getLength() >= 0x1000u) {
        v = mmioRd32(static_cast<uintptr_t>(m->getVirtualAddress()) + off);
    }
    if (m) m->release();
    d->release();
    return v;
}

// Strict Store Guard: ONLY 5 verified MDP offsets are ever writable.
// In Step 1 (`allowAddrWrite == false`), VIG0/VIG1 SRC0_ADDR writes are
// physically rejected so SRC0_ADDR can never be modified.
static inline bool storeAllowedMdpOff(const FlipRuntime &rt, uint32_t off) {
    if (off == kTopIntrEn || off == kTopIntrClear || off == kCtlFlush) {
        return true;
    }
    if (rt.allowAddrWrite && (off == kVig0Src0AddrOff || off == kVig1Src0AddrOff)) {
        return true;
    }
    return false;
}

static inline uint32_t rdMdss(const FlipRuntime &rt, uint32_t off) {
    if (!rt.mdssVa || (off & 3u) != 0u || off > kMdssBytes - 4u) return 0xFFFFFFFFu;
    return mmioRd32(rt.mdssVa + off);
}

static inline uint32_t rdMdp(const FlipRuntime &rt, uint32_t off) {
    if (!rt.mdpVa || (off & 3u) != 0u || off > kMdpBytes - 4u) return 0xFFFFFFFFu;
    return mmioRd32(rt.mdpVa + off);
}

static inline void wrMdpGuarded(FlipRuntime &rt, uint32_t off, uint32_t val) {
    if (!rt.mdpVa || (off & 3u) != 0u || off > kMdpBytes - 4u || !storeAllowedMdpOff(rt, off)) {
        __atomic_fetch_add(&rt.refusedStores, 1ull, __ATOMIC_RELAXED);
        return;
    }
    mmioWr32(rt.mdpVa + off, val);
    __atomic_fetch_add(&rt.stores, 1ull, __ATOMIC_RELAXED);
}

static inline void writeIntrEn(FlipRuntime &rt, uint32_t mask) {
    rt.intrEnShadow = mask;
    wrMdpGuarded(rt, kTopIntrEn, mask);
    memBarrier();
}

static inline bool irqLive(const FlipRuntime &rt) {
    return __atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u &&
           __atomic_load_n(&rt.irqFallbackPoll, __ATOMIC_ACQUIRE) == 0u &&
           __atomic_load_n(&rt.irqStormTripped, __ATOMIC_ACQUIRE) == 0u;
}

static __attribute__((noinline)) void fallbackToPoll(FlipRuntime &rt, const char *reason) {
    const uint32_t prev = __atomic_exchange_n(&rt.irqFallbackPoll, 1u, __ATOMIC_ACQ_REL);
    if (rt.mdpVa) {
        writeIntrEn(rt, 0u);
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit | kUnderrunBits);
        memBarrier();
    }
    if (__atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u && &armcpu_spi_mask) {
        (void)armcpu_spi_mask(kIntidMdss, true);
    }
    if (prev == 0u) {
        IOLog("\nELDEN_DPU_FLIP fallback_to_poll=1 reason=%s isr_hits=%llu strays=%llu\n",
              reason ? reason : "unknown",
              static_cast<unsigned long long>(__atomic_load_n(&rt.isrHits, __ATOMIC_RELAXED)),
              static_cast<unsigned long long>(__atomic_load_n(&rt.isrStrays, __ATOMIC_RELAXED)));
    }
}

// Primary-interrupt-context handler for GIC SPI 83 (INTID 115, level-high).
// Zero allocation, zero IOLog, pure scalar MMIO + atomic wake + storm guard.
static void dpuVsyncIsr(void *ctx) {
    FlipRuntime *rt = static_cast<FlipRuntime *>(ctx);
    if (!rt || !rt->mdssVa || !rt->mdpVa) return;

    const uint32_t mdssSt = mmioRd32(rt->mdssVa + kMdssIntrStatus);
    if ((mdssSt & kMdssIntrMdpBit) != 0u) {
        const uint32_t st = mmioRd32(rt->mdpVa + kTopIntrStatus);
        const uint32_t en = mmioRd32(rt->mdpVa + kTopIntrEn);
        const uint32_t mine = st & en;
        if (mine != 0u) {
            mmioWr32(rt->mdpVa + kTopIntrClear, mine);
            memBarrier();
            __atomic_fetch_or(&rt->irqStickyBits, mine, __ATOMIC_RELEASE);
            __atomic_fetch_add(&rt->isrHits, 1ull, __ATOMIC_RELAXED);
            __atomic_add_fetch(&rt->waiterGen, 1u, __ATOMIC_RELEASE);
            thread_wakeup_prim(reinterpret_cast<event_t>(const_cast<uint32_t *>(&rt->waiterGen)),
                               FALSE, THREAD_AWAKENED);
            return;
        }
    }

    // Stray interrupt storm guard: > 2000 strays within 100 ms => mask SPI 83.
    __atomic_fetch_add(&rt->isrStrays, 1ull, __ATOMIC_RELAXED);
    if (__atomic_load_n(&rt->irqStormTripped, __ATOMIC_ACQUIRE) != 0u) return;
    const uint64_t now = mach_absolute_time();
    if (rt->stormWindowStartTicks == 0ull || (now - rt->stormWindowStartTicks) > rt->stormWindowTicks) {
        rt->stormWindowStartTicks = now;
        rt->stormWindowStrays = 1u;
    } else {
        rt->stormWindowStrays++;
        if (rt->stormWindowStrays > kStormStrayLimit) {
            __atomic_store_n(&rt->irqStormTripped, 1u, __ATOMIC_RELEASE);
            __atomic_store_n(&rt->irqFallbackPoll, 1u, __ATOMIC_RELEASE);
            if (&armcpu_spi_mask) {
                (void)armcpu_spi_mask(kIntidMdss, true);
            }
            __atomic_add_fetch(&rt->waiterGen, 1u, __ATOMIC_RELEASE);
            thread_wakeup_prim(reinterpret_cast<event_t>(const_cast<uint32_t *>(&rt->waiterGen)),
                               FALSE, THREAD_AWAKENED);
        }
    }
}

static __attribute__((noinline)) bool waitIrqSlice(FlipRuntime &rt, uint32_t seenGen, uint32_t timeoutMs) {
    if (__atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE) != seenGen) return true;
    const event_t ev = reinterpret_cast<event_t>(const_cast<uint32_t *>(&rt.waiterGen));
    const uint32_t ms = timeoutMs ? timeoutMs : 1u;
    assert_wait_timeout_with_leeway(ev, THREAD_UNINT, TIMEOUT_URGENCY_SYS_CRITICAL, ms, 0u, NSEC_PER_MSEC);
    if (__atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE) != seenGen) {
        clear_wait(current_thread(), THREAD_AWAKENED);
        return true;
    }
    const wait_result_t wr = thread_block(THREAD_CONTINUE_NULL);
    return wr == THREAD_AWAKENED || __atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE) != seenGen;
}

static inline uint32_t takeUnderruns(FlipRuntime &rt) {
    const uint32_t raw = rdMdp(rt, kTopIntrStatus);
    const uint32_t sticky = __atomic_exchange_n(&rt.irqStickyBits, 0u, __ATOMIC_ACQ_REL);
    const uint32_t bits = (raw | sticky) & kUnderrunBits;
    if (bits != 0u) {
        wrMdpGuarded(rt, kTopIntrClear, bits);
        memBarrier();
    }
    return bits;
}

static __attribute__((noinline)) bool checkClockGate() {
    const uint32_t gccAhb = readOnePhysRo(kGccDispAhbPage, kGccDispAhbOff);
    const uint32_t gdsc   = readOnePhysRo(kDispCcPhys + (kCcMdssGdsc & ~0xFFFu), kCcMdssGdsc & 0xFFFu);
    const uint32_t ccAhb  = readOnePhysRo(kDispCcPhys + (kCcAhb & ~0xFFFu), kCcAhb & 0xFFFu);
    const uint32_t ccMdp  = readOnePhysRo(kDispCcPhys + (kCcMdp & ~0xFFFu), kCcMdp & 0xFFFu);
    const bool ok = cbcrOnOrHwGated(gccAhb) && gdscPowered(gdsc) && cbcrRunning(ccAhb) && cbcrRunning(ccMdp);
    IOLog("\nELDEN_DPU_FLIP clk_gate=%u gcc_ahb=0x%08x gdsc=0x%08x cc_ahb=0x%08x cc_mdp=0x%08x\n",
          ok ? 1u : 0u, gccAhb, gdsc, ccAhb, ccMdp);
    return ok;
}

static __attribute__((noinline)) bool mapMdssAndMdp(FlipRuntime &rt) {
    rt.mdssDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdssPhys), kMdssBytes, kIODirectionIn);
    if (rt.mdssDesc) {
        rt.mdssMap = rt.mdssDesc->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
    }
    rt.mdpDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdpPhys), kMdpBytes, kIODirectionInOut);
    if (rt.mdpDesc) {
        rt.mdpMap = rt.mdpDesc->map(kIOMapAnywhere | kIOMapInhibitCache);
    }
    if (!rt.mdssMap || !rt.mdpMap ||
        rt.mdssMap->getVirtualAddress() == 0 || rt.mdpMap->getVirtualAddress() == 0 ||
        rt.mdssMap->getLength() < kMdssBytes || rt.mdpMap->getLength() < kMdpBytes) {
        IOLog("\nELDEN_DPU_FLIP map_failed mdss=%u mdp=%u\n",
              rt.mdssMap ? 1u : 0u, rt.mdpMap ? 1u : 0u);
        return false;
    }
    rt.mdssVa = static_cast<uintptr_t>(rt.mdssMap->getVirtualAddress());
    rt.mdpVa  = static_cast<uintptr_t>(rt.mdpMap->getVirtualAddress());
    return true;
}

static __attribute__((noinline)) void unmapMdssAndMdp(FlipRuntime &rt) {
    rt.mdssVa = 0;
    rt.mdpVa  = 0;
    if (rt.mdpMap)   { rt.mdpMap->release();   rt.mdpMap = nullptr; }
    if (rt.mdpDesc)  { rt.mdpDesc->release();  rt.mdpDesc = nullptr; }
    if (rt.mdssMap)  { rt.mdssMap->release();  rt.mdssMap = nullptr; }
    if (rt.mdssDesc) { rt.mdssDesc->release(); rt.mdssDesc = nullptr; }
}

static __attribute__((noinline)) bool verifyLockedTopology(FlipRuntime &rt) {
    const uint32_t mdssVer   = rdMdss(rt, kMdssHwVersion);
    const uint32_t ctlTop    = rdMdp(rt, kCtlTop);
    const uint32_t ctlIntf   = rdMdp(rt, kCtlIntfActive);
    const uint32_t ctlFetch  = rdMdp(rt, kCtlFetchActive);
    const uint32_t intf1En   = rdMdp(rt, kIntf1Base + kIntfTimingEn);
    const uint32_t intf2En   = rdMdp(rt, kIntf2Base + kIntfTimingEn);
    const uint32_t v0Addr    = rdMdp(rt, kVig0Base + kSsppSrc0Addr);
    const uint32_t v1Addr    = rdMdp(rt, kVig1Base + kSsppSrc0Addr);
    const uint32_t v0Stride  = rdMdp(rt, kVig0Base + kSsppYStride0) & 0xFFFFu;
    const uint32_t v1Stride  = rdMdp(rt, kVig1Base + kSsppYStride0) & 0xFFFFu;
    const uint32_t v0Fmt     = rdMdp(rt, kVig0Base + kSsppSrcFormat);
    const uint32_t v1Fmt     = rdMdp(rt, kVig1Base + kSsppSrcFormat);

    const bool verOk    = ((mdssVer >> 28) == 0xCu);
    const bool videoOk  = ((ctlTop & kCtlTopCmdModeBit) == 0u);
    const bool intfOk   = ((ctlIntf & kCtlIntf12Mask) == kCtlIntf12Mask) &&
                          ((intf1En & 1u) != 0u) && ((intf2En & 1u) != 0u);
    const bool pipeOk   = ((ctlFetch & kCtlFetchVig01Mask) == kCtlFetchVig01Mask);
    const bool rotOk    = ((v0Fmt & kSrcFormatRot90Bit) == 0u) && ((v1Fmt & kSrcFormatRot90Bit) == 0u);
    const bool strideOk = (v0Stride == kSplashStride) && (v1Stride == kSplashStride);
    const bool addrOk   = (v0Addr == kSplashPhys) &&
                          (v1Addr >= kSplashPhys) && (v1Addr < kSplashPhys + kSplashStride);

    rt.vig0OrigAddr = v0Addr;
    rt.vig1OrigAddr = v1Addr;
    rt.vig0YStride0 = v0Stride;
    rt.vig1YStride0 = v1Stride;

    const bool ok = verOk && videoOk && intfOk && pipeOk && rotOk && strideOk && addrOk;
    IOLog("\nELDEN_DPU_FLIP topo_ok=%u ver=0x%08x video=%u intf=0x%x fetch=0x%x vig0=0x%08x vig1=0x%08x stride=%u/%u rot90=%u\n",
          ok ? 1u : 0u, mdssVer, videoOk ? 1u : 0u, ctlIntf, ctlFetch,
          v0Addr, v1Addr, v0Stride, v1Stride, rotOk ? 0u : 1u);
    return ok;
}

static __attribute__((noinline)) bool setupIrqAndBaseline(FlipRuntime &rt) {
    rt.foundIntrEn = rdMdp(rt, kTopIntrEn);
    writeIntrEn(rt, 0u);
    wrMdpGuarded(rt, kTopIntrClear, 0xFFFFFFFFu);
    memBarrier();

    const uint32_t mdssBefore = rdMdss(rt, kMdssIntrStatus);
    const uint32_t f0 = rdMdp(rt, kIntf1Base + kIntfFrameCount);
    IOSleep(20);
    const uint32_t st20 = rdMdp(rt, kTopIntrStatus);
    const uint32_t f1 = rdMdp(rt, kIntf1Base + kIntfFrameCount);
    if (st20 != 0u) {
        wrMdpGuarded(rt, kTopIntrClear, st20);
        memBarrier();
    }

    const uint32_t baseUnderrun = st20 & kUnderrunBits;
    const bool vsyncLatches = (st20 & kVsyncIntf1Bit) != 0u;
    IOLog("\nELDEN_DPU_FLIP baseline intr_was=0x%08x mdss_st=0x%08x st20=0x%08x vsync_latch=%u underrun=0x%x frames=%u->%u\n",
          rt.foundIntrEn, mdssBefore, st20, vsyncLatches ? 1u : 0u, baseUnderrun, f0, f1);

    if (baseUnderrun != 0u) {
        fallbackToPoll(rt, "baseline_underrun");
        return false;
    }

    nanoseconds_to_absolutetime(static_cast<uint64_t>(kStormWindowMs) * 1000000ull, &rt.stormWindowTicks);

    if (mdssBefore != 0u) {
        fallbackToPoll(rt, "mdss_line_held");
    } else if (!&armcpu_spi_attach) {
        fallbackToPoll(rt, "no_armcpu_spi_attach");
    } else {
        uint32_t rb = 0u;
        uint64_t router = 0ull;
        const IOReturn irc = armcpu_spi_attach(kIntidMdss, false, &dpuVsyncIsr, &rt, &rb, &router);
        if (irc == kIOReturnSuccess) {
            __atomic_store_n(&rt.irqAttached, 1u, __ATOMIC_RELEASE);
            IOLog("\nELDEN_DPU_FLIP irq_attach=1 spi=%u intid=%u rb=0x%x router=0x%llx\n",
                  kSpiMdss, kIntidMdss, rb, static_cast<unsigned long long>(router));
        } else {
            IOLog("\nELDEN_DPU_FLIP irq_attach=0 spi=%u intid=%u rc=0x%x -> poll\n",
                  kSpiMdss, kIntidMdss, static_cast<unsigned>(irc));
            __atomic_store_n(&rt.irqFallbackPoll, 1u, __ATOMIC_RELEASE);
        }
    }
    return true;
}

static __attribute__((noinline)) LatchResult flushAndWaitLatch(FlipRuntime &rt, uint32_t flushMask) {
    LatchResult res = {false, 0u, 0u, 0u, 0u};
    const bool useIrq = irqLive(rt);
    uint32_t seenGen = __atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE);

    if (useIrq) {
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit);
        writeIntrEn(rt, kVsyncIntf1Bit);
    }

    memBarrier();
    wrMdpGuarded(rt, kCtlFlush, flushMask);
    memBarrier();

    const uint64_t t0 = nowUs();
    for (;;) {
        res.flushLeft = rdMdp(rt, kCtlFlush);
        const uint64_t dt = nowUs() - t0;
        res.us = static_cast<uint32_t>(dt);
        if ((res.flushLeft & flushMask) == 0u) {
            res.ok = true;
            break;
        }
        if (dt >= kLatchTimeoutUs || __atomic_load_n(&rt.stopRequested, __ATOMIC_ACQUIRE) != 0u) {
            break;
        }
        if (irqLive(rt)) {
            const uint64_t rem = kLatchTimeoutUs - dt;
            const uint32_t sliceUs = rem < kIrqSliceUs ? static_cast<uint32_t>(rem) : kIrqSliceUs;
            const uint32_t sliceMs = (sliceUs + 999u) / 1000u;
            const uint64_t w0 = nowUs();
            const bool woke = waitIrqSlice(rt, seenGen, sliceMs);
            seenGen = __atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE);
            if (woke) {
                res.irqs++;
                rt.irqMissRun = 0u;
            } else if ((nowUs() - w0) >= kIrqSliceUs) {
                rt.irqMissRun++;
                if (rt.irqMissRun >= kIrqMissLimit) {
                    fallbackToPoll(rt, "irq_miss_3x");
                }
            }
        } else {
            res.polls++;
            IOSleep(1);
        }
    }

    if (useIrq) {
        writeIntrEn(rt, 0u);
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit);
        memBarrier();
    }
    return res;
}

static __attribute__((noinline)) bool runStep1EmptyReflush(FlipRuntime &rt) {
    // Step 1 physically locks out SRC0_ADDR writes in Store Guard.
    rt.allowAddrWrite = false;
    bool allPass = true;
    uint32_t maxUs = 0u;
    uint32_t totalIrqs = 0u;
    uint32_t totalPolls = 0u;

    for (uint32_t i = 1u; i <= kStep1Reflushes; ++i) {
        if (__atomic_load_n(&rt.stopRequested, __ATOMIC_ACQUIRE) != 0u) {
            allPass = false;
            break;
        }
        const uint32_t f0 = rdMdp(rt, kIntf1Base + kIntfFrameCount);
        const LatchResult l = flushAndWaitLatch(rt, kCtlFlushVig01Mask);
        const uint32_t f1 = rdMdp(rt, kIntf1Base + kIntfFrameCount);
        const uint32_t underrun = takeUnderruns(rt);
        if (l.us > maxUs) maxUs = l.us;
        totalIrqs += l.irqs;
        totalPolls += l.polls;

        if (underrun != 0u) {
            fallbackToPoll(rt, "step1_underrun");
        }
        const bool pass = l.ok && (f1 != f0) && (underrun == 0u);
        IOLog("\nELDEN_DPU_FLIP step1_try=%u/%u pass=%u latch_us=%u irqs=%u polls=%u frames=%u->%u underrun=0x%x flush_left=0x%x\n",
              i, kStep1Reflushes, pass ? 1u : 0u, l.us, l.irqs, l.polls, f0, f1, underrun, l.flushLeft);
        if (!pass) {
            allPass = false;
            break;
        }
    }

    const uint64_t spiCnt = (&armcpu_spi_count && __atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE))
                            ? armcpu_spi_count(kIntidMdss) : 0ull;
    IOLog("\nELDEN_DPU_FLIP step1=%s max_us=%u irqs=%u polls=%u spi_cnt=%llu fallback_poll=%u refused_stores=%llu\n",
          allPass ? "PASS" : "FAIL", maxUs, totalIrqs, totalPolls,
          static_cast<unsigned long long>(spiCnt),
          __atomic_load_n(&rt.irqFallbackPoll, __ATOMIC_ACQUIRE),
          static_cast<unsigned long long>(__atomic_load_n(&rt.refusedStores, __ATOMIC_RELAXED)));
    return allPass;
}

static __attribute__((noinline)) bool runStep2Shift64(FlipRuntime &rt) {
    const uint32_t v0Shift = rt.vig0OrigAddr + kShiftBytes;
    const uint32_t v1Shift = rt.vig1OrigAddr + kShiftBytes;
    const uint32_t splashEnd = kSplashPhys + kSplashBytes;
    if (v0Shift < kSplashPhys || v1Shift < kSplashPhys ||
        (v0Shift - kSplashPhys) + kFrameBytes > kSplashBytes ||
        (v1Shift - kSplashPhys) + kFrameBytes > kSplashBytes ||
        v0Shift >= splashEnd || v1Shift >= splashEnd) {
        IOLog("\nELDEN_DPU_FLIP step2=FAIL reason=bounds v0=0x%08x v1=0x%08x\n", v0Shift, v1Shift);
        return false;
    }

    rt.allowAddrWrite = true;

    // 1) Program +64 rows offset and CTL_FLUSH
    wrMdpGuarded(rt, kVig0Src0AddrOff, v0Shift);
    wrMdpGuarded(rt, kVig1Src0AddrOff, v1Shift);
    const LatchResult shiftLatch = flushAndWaitLatch(rt, kCtlFlushVig01Mask);
    const uint32_t uShift = takeUnderruns(rt);

    // 2) Brief hold so +64-row hardware scanout shift is visibly/optically observable
    if (shiftLatch.ok && uShift == 0u && __atomic_load_n(&rt.stopRequested, __ATOMIC_ACQUIRE) == 0u) {
        IOSleep(rt.holdMs);
    }
    const uint32_t uHold = takeUnderruns(rt);

    // 3) Immediately restore original 0xFC800000 / vig1OrigAddr + CTL_FLUSH
    wrMdpGuarded(rt, kVig0Src0AddrOff, rt.vig0OrigAddr);
    wrMdpGuarded(rt, kVig1Src0AddrOff, rt.vig1OrigAddr);
    const LatchResult restoreLatch = flushAndWaitLatch(rt, kCtlFlushVig01Mask);
    const uint32_t uRestore = takeUnderruns(rt);

    rt.allowAddrWrite = false;

    // 4) Strict readback verification
    const uint32_t rb0 = rdMdp(rt, kVig0Src0AddrOff);
    const uint32_t rb1 = rdMdp(rt, kVig1Src0AddrOff);
    const bool readbackOk = (rb0 == rt.vig0OrigAddr) && (rb1 == rt.vig1OrigAddr);
    const uint32_t totalUnderrun = uShift | uHold | uRestore;
    if (totalUnderrun != 0u) {
        fallbackToPoll(rt, "step2_underrun");
    }

    const bool pass = shiftLatch.ok && restoreLatch.ok && readbackOk && (totalUnderrun == 0u);
    IOLog("\nELDEN_DPU_FLIP step2=%s shift_us=%u restore_us=%u hold_ms=%u readback_ok=%u rb=0x%08x/0x%08x underrun=0x%x fallback_poll=%u stores=%llu refused=%llu\n",
          pass ? "PASS" : "FAIL",
          shiftLatch.us, restoreLatch.us, rt.holdMs,
          readbackOk ? 1u : 0u, rb0, rb1, totalUnderrun,
          __atomic_load_n(&rt.irqFallbackPoll, __ATOMIC_ACQUIRE),
          static_cast<unsigned long long>(__atomic_load_n(&rt.stores, __ATOMIC_RELAXED)),
          static_cast<unsigned long long>(__atomic_load_n(&rt.refusedStores, __ATOMIC_RELAXED)));
    return pass;
}

static void dpuFlipWorker(void * /*arg*/, wait_result_t /*wr*/) {
#if defined(KERNEL)
    thread_set_thread_name(current_thread(), "elden-dpu-flip");
#endif
    FlipRuntime &rt = gFlip;
    __atomic_store_n(&rt.running, 1u, __ATOMIC_RELEASE);

    if (rt.delayMs > 0u) {
        IOSleep(rt.delayMs);
    }

    if (__atomic_load_n(&rt.stopRequested, __ATOMIC_ACQUIRE) == 0u &&
        checkClockGate() &&
        mapMdssAndMdp(rt)) {
        if (verifyLockedTopology(rt) && setupIrqAndBaseline(rt)) {
            const bool s1Ok = runStep1EmptyReflush(rt);
            if (s1Ok && rt.mode >= 2u && __atomic_load_n(&rt.stopRequested, __ATOMIC_ACQUIRE) == 0u) {
                (void)runStep2Shift64(rt);
            }
        }
        // Leave TOP_INTR_EN=0 and SPI 83 masked after self-test (0 idle wakeups).
        if (rt.mdpVa) {
            writeIntrEn(rt, 0u);
            wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit | kUnderrunBits);
            memBarrier();
        }
        if (__atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u && &armcpu_spi_mask) {
            (void)armcpu_spi_mask(kIntidMdss, true);
        }
        unmapMdssAndMdp(rt);
    }

    __atomic_store_n(&rt.running, 0u, __ATOMIC_RELEASE);
    thread_terminate(current_thread());
}

static __attribute__((noinline)) void startIfEnabled() {
    unsigned mode = 0u;
    PE_parse_boot_argn("elden-dpu-flip", &mode, sizeof(mode));
    if (mode == 0u) {
        return; // Default-off: 0 MMIO, 0 IRQ, 0 threads, +0 B boot-args
    }
    if (mode > 2u) {
        mode = 2u;
    }
    if (__atomic_exchange_n(&gFlip.started, 1u, __ATOMIC_ACQ_REL) != 0u) {
        return;
    }

    unsigned delayMs = kDefaultDelayMs;
    PE_parse_boot_argn("elden-dpu-flip-delay", &delayMs, sizeof(delayMs));
    if (delayMs > 10000u) delayMs = 10000u;

    unsigned holdMs = kDefaultHoldMs;
    PE_parse_boot_argn("elden-dpu-flip-hold", &holdMs, sizeof(holdMs));
    if (holdMs < 50u) holdMs = 50u;
    if (holdMs > 2000u) holdMs = 2000u;

    gFlip.mode = mode;
    gFlip.delayMs = delayMs;
    gFlip.holdMs = holdMs;
    gFlip.allowAddrWrite = false;
    __atomic_store_n(&gFlip.stopRequested, 0u, __ATOMIC_RELEASE);

    thread_t th = nullptr;
    if (kernel_thread_start(dpuFlipWorker, nullptr, &th) == KERN_SUCCESS) {
        thread_deallocate(th);
        IOLog("\nELDEN_DPU_FLIP armed mode=%u delay_ms=%u hold_ms=%u\n", mode, delayMs, holdMs);
    } else {
        __atomic_store_n(&gFlip.started, 0u, __ATOMIC_RELEASE);
        IOLog("\nELDEN_DPU_FLIP thread_start_failed mode=%u\n", mode);
    }
}

static __attribute__((noinline)) void stopIfRunning() {
    if (__atomic_load_n(&gFlip.started, __ATOMIC_ACQUIRE) == 0u) {
        return;
    }
    __atomic_store_n(&gFlip.stopRequested, 1u, __ATOMIC_RELEASE);
    __atomic_add_fetch(&gFlip.waiterGen, 1u, __ATOMIC_RELEASE);
    thread_wakeup_prim(reinterpret_cast<event_t>(const_cast<uint32_t *>(&gFlip.waiterGen)),
                       FALSE, THREAD_AWAKENED);
    if (__atomic_load_n(&gFlip.irqAttached, __ATOMIC_ACQUIRE) != 0u && &armcpu_spi_mask) {
        (void)armcpu_spi_mask(kIntidMdss, true);
    }
}

#endif // !ELDEN_DPU_FLIP_HOST_TEST

} // namespace elden_dpu_flip
