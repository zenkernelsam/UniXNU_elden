#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 46 Offline Patch Pack #10: Phase DPU-3 Step 4
// SM8750 DPU 12.0 zero-copy Direct Scanout (sfr=0, linear BGRA 1904x3040,
// stride=7616 B) over APPS_SMMU Bank 2 LPAE windows + GIC SPI 83 VSync IRQ
// for Lenovo Y700 Elden (TB322FC).
//
// Aligned with UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu DpuFlip.h /
// DpuFlip.cpp / PianoDpuFlipClient.h) and locked to DPU-1 real-silicon state:
//   - DPU 12.0 (0xc0000000): ctl=0, video=1 (Bonded Dual-DSI Video Mode),
//     INTF1+INTF2, VIG0 952x3040@0,0 + VIG1 952x3040@952,0 (ystride0=7616 B,
//     linear BGRA rot90=0, splash=0xFC800000, vig1=0xFC800EE0).
//   - APPS_SMMU (0x15000000) SID 0x800: grp=2 -> bank=2 in-place 67-page LPAE
//     via EldenDpuSmmu.h (NEVER writes SMR/S2CR).
//
// Safety invariants:
//   - Default-off: `elden-dpu-direct=0` => 0 MMIO, 0 page-table alloc, 0 IRQ,
//     +0 B boot-args, 100% unchanged GOP memcpy/A2D path.
//   - Strict eligibility gate: ONLY `sfr=0` (turn==0) linear BGRA 1904x3040
//     with `stride == 7616` enters direct scanout; any rotated or non-7616
//     surface seamlessly reverts to 0xFC800000 and falls back to GOP memcpy.
//   - Strict 5-offset MDP Store Guard: TOP_INTR_EN, TOP_INTR_CLEAR, CTL0_FLUSH,
//     VIG0 SRC0_ADDR, VIG1 SRC0_ADDR. 0 DSI/C-PHY, 0 TLMM, 0 AW99706/PMIC.
//   - Any latch timeout, SMMU FSR fault, or DPU TOP0 underrun reverts VIG0/VIG1
//     to 0xFC800000/0xFC800EE0, rolls Bank 2 back to SCTLR=0xe0 (M=0), releases
//     all pinned windows, and falls back cleanly for the rest of the boot.
//   - Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func,
//     every stack frame <= 256 B (< 512 B gate).

#include <stdint.h>
#include <stddef.h>
#include "EldenDpuSmmu.h"

#ifndef ELDEN_DPU_DIRECT_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/c++/OSObject.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include <kern/sched_prim.h>
#include <kern/thread.h>

extern "C" IOReturn armcpu_spi_attach(uint32_t intid, bool edge, void (*handler)(void *),
                                      void *context, uint32_t *readback, uint64_t *router) __attribute__((weak_import));
extern "C" IOReturn armcpu_spi_mask(uint32_t intid, bool masked) __attribute__((weak_import));
#endif

namespace elden_dpu_direct {

// -----------------------------------------------------------------------------
// Verified SM8750 / TB322FC DPU 12.0 constants (DPU-1 silicon-locked)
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

// MDSS top UBWC 5.0 registers (MDSS-relative, SM8750 / DPU 12.0; MDSS+0x150 MUST be 4, never 2!)
static constexpr uint32_t kMdssUbwcStatic     = 0x00000144u;
static constexpr uint32_t kMdssUbwcCtrl2      = 0x00000150u;
static constexpr uint32_t kMdssUbwcPredMode   = 0x00000154u;
static constexpr uint32_t kMdssUbwcStaticVal  = 0x0000103Eu; // L2/L3 swizzle + bank spread + HBB=16(3) + macrotile
static constexpr uint32_t kMdssUbwcCtrl2Val   = 0x00000004u; // UBWC 5.0 (DPU 12.0)
static constexpr uint32_t kMdssUbwcPredVal    = 0x00000001u;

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
static constexpr uint32_t kSsppSrc0Addr       = 0x00000014u;
static constexpr uint32_t kSsppSrc2Addr       = 0x0000001Cu; // UBWC plane-0 metadata base IOVA
static constexpr uint32_t kSsppYStride0       = 0x00000024u;
static constexpr uint32_t kSsppYStride1       = 0x00000028u; // UBWC metadata row stride
static constexpr uint32_t kSsppSrcFormat      = 0x00000030u;
static constexpr uint32_t kSsppUnpack         = 0x00000034u;
static constexpr uint32_t kSsppOpMode         = 0x00000038u;
static constexpr uint32_t kSsppUbwcStatic     = 0x00000044u;
static constexpr uint32_t kSsppFetchConfig    = 0x00000048u;
static constexpr uint32_t kSsppCreqLut0       = 0x00000074u;
static constexpr uint32_t kSsppCreqLut1       = 0x00000078u;
static constexpr uint32_t kSsppCdpCntl        = 0x00000134u;
static constexpr uint32_t kSsppUbwcError      = 0x00000138u;
static constexpr uint32_t kSrcFormatRot90Bit  = 1u << 11;
static constexpr uint32_t kFormatFrameMask    = 3u << 30;
static constexpr uint32_t kFormatFrameUbwc    = 2u << 30;
static constexpr uint32_t kOpModeDecompress   = 1u << 0;
static constexpr uint32_t kUbwcUnpackRgba     = 0x03010002u; // R,G,B,A unpack order required by UBWC decoder
static constexpr uint32_t kUbwcStaticCtrl     = 0xC0000000u;
static constexpr uint32_t kUbwcFetchConfig    = 0x000C0087u; // HBB=16 (3 << 18) | 0x87
static constexpr uint32_t kUbwcCdpCntl        = 0x0000000Fu;
static constexpr uint32_t kUbwcCreqLut0       = 0x44556677u;
static constexpr uint32_t kUbwcCreqLut1       = 0x00112233u;
static constexpr uint32_t kUbwcErrorClear     = 0x80000000u;
static constexpr uint32_t kVig0Src0AddrOff    = kVig0Base + kSsppSrc0Addr; // 0x04014
static constexpr uint32_t kVig1Src0AddrOff    = kVig1Base + kSsppSrc0Addr; // 0x06014
static constexpr uint32_t kVig0YStride0Off    = kVig0Base + kSsppYStride0; // 0x04024
static constexpr uint32_t kVig1YStride0Off    = kVig1Base + kSsppYStride0; // 0x06024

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

// GIC SPI 83 => INTID 115 (level-high)
static constexpr uint32_t kSpiMdss            = 83u;
static constexpr uint32_t kIntidMdss          = 32u + kSpiMdss; // 115

// TB322FC locked linear BGRA geometry (sfr=0 native portrait)
static constexpr uint32_t kSplashPhys         = 0xFC800000u;
static constexpr uint32_t kPanelWidth         = 1904u;
static constexpr uint32_t kPanelHeight        = 3040u;
static constexpr uint32_t kPanelStride        = 7616u;           // 1904 * 4 (compact / rot-ring)
static constexpr uint32_t kMaxPanelStride     = 8192u;           // covers 7680 B (128/256B-aligned IOSurface)
static constexpr uint32_t kVig1RightBytes     = 952u * 4u;       // 3808 B (0xEE0)
static constexpr uint64_t kFrameBytes         = static_cast<uint64_t>(kPanelHeight) * kPanelStride; // 23,152,640 B
static constexpr uint64_t kMaxFrameBytes      = static_cast<uint64_t>(elden_dpu_smmu::kMaxSurfacePages) * 4096ull;

// Timing & storm safety budgets
static constexpr uint32_t kLatchTimeoutUs     = 50000u; // 50 ms (>= 6 frames @ 120 Hz)
static constexpr uint32_t kIrqSliceUs         = 10000u; // 10 ms per wait slice
static constexpr uint32_t kIrqMissLimit       = 3u;
static constexpr uint32_t kStormWindowMs      = 100u;
static constexpr uint32_t kStormStrayLimit    = 2000u;

static inline bool eligibleDirectSurface(uint32_t width, uint32_t height, uint64_t stride, uint64_t allocation) {
    if (width != kPanelWidth || height != kPanelHeight) return false;
    if (stride < kPanelStride || stride > kMaxPanelStride || (stride & 0xFu) != 0ull) return false;
    const uint64_t frameBytes = static_cast<uint64_t>(height) * stride;
    return frameBytes <= kMaxFrameBytes && allocation >= frameBytes;
}

/* G13-02: Strict SM8750 DPU 12.0 UBWC 5.0 read-only compressed scanout geometry check.
 * Enforces DpuFlip.h alignment/bounds and 67-page Bank 2 SMMU aperture limit. */
static inline bool eligibleUbwcSurface(uint32_t width, uint32_t height,
                                       uint32_t rowBytes, uint32_t flagsRowBytes,
                                       uint64_t flagsBytes, uint64_t pixelOffset,
                                       uint64_t allocation) {
    if (width != kPanelWidth || height != kPanelHeight) return false;
    if (flagsRowBytes == 0u || flagsRowBytes > 0xFFFFu || (flagsRowBytes % 64u) != 0u) return false;
    if (flagsRowBytes < (width + 15u) / 16u) return false;
    if (rowBytes < kPanelStride || rowBytes > 0xFFFFu || (rowBytes % 256u) != 0u) return false;
    if ((pixelOffset & 0xFFFull) != 0ull || (flagsBytes & 0xFFFull) != 0ull) return false;
    const uint64_t minFlagsBytes = static_cast<uint64_t>((height + 3u) / 4u) * flagsRowBytes;
    if (flagsBytes < minFlagsBytes || pixelOffset < flagsBytes) return false;
    const uint64_t tileBytes = static_cast<uint64_t>(height) * rowBytes;
    const uint64_t totalBytes = pixelOffset + tileBytes;
    return totalBytes > pixelOffset && totalBytes <= kMaxFrameBytes && allocation >= totalBytes;
}

static inline bool isMdssWord(uint32_t off) {
    return off == kMdssUbwcStatic ||
           off == kMdssUbwcCtrl2 ||
           off == kMdssUbwcPredMode;
}

static inline bool storeAllowedVigUbwcSubOff(uint32_t sub) {
    switch (sub) {
        case kSsppSrc0Addr:
        case kSsppSrc2Addr:
        case kSsppYStride0:
        case kSsppYStride1:
        case kSsppSrcFormat:
        case kSsppUnpack:
        case kSsppOpMode:
        case kSsppUbwcStatic:
        case kSsppFetchConfig:
        case kSsppCreqLut0:
        case kSsppCreqLut1:
        case kSsppCdpCntl:
        case kSsppUbwcError:
            return true;
        default:
            return false;
    }
}

static inline bool storeAllowedMdpOff(uint32_t off) {
    if (off == kTopIntrEn || off == kTopIntrClear || off == kCtlFlush) {
        return true;
    }
    if (off >= kVig0Base && off < kVig0Base + 0x200u) {
        return storeAllowedVigUbwcSubOff(off - kVig0Base);
    }
    if (off >= kVig1Base && off < kVig1Base + 0x200u) {
        return storeAllowedVigUbwcSubOff(off - kVig1Base);
    }
    return false;
}

static inline uint32_t dpuRd32(uintptr_t addr) {
    uint32_t val = 0u;
#if defined(__aarch64__)
    __asm__ volatile("ldr %w0, [%1]" : "=r"(val) : "r"(addr) : "memory");
#else
    val = *reinterpret_cast<const volatile uint32_t *>(addr);
#endif
    return val;
}

static inline void dpuWr32(uintptr_t addr, uint32_t val) {
#if defined(__aarch64__)
    __asm__ volatile("str %w0, [%1]" : : "r"(val), "r"(addr) : "memory");
#else
    *reinterpret_cast<volatile uint32_t *>(addr) = val;
#endif
}

static inline bool cbcrOnOrHwGated(uint32_t v) {
    if (v == 0xFFFFFFFFu) return false;
    if ((v >> 31) == 0u) return true;
    return (v & 0x3u) == 0x3u; // SM8750 0x88000003
}

static inline bool gdscPowered(uint32_t v) {
    return v != 0xFFFFFFFFu && ((v >> 31) & 1u) != 0u;
}

static inline bool cbcrRunning(uint32_t v) {
    return v != 0xFFFFFFFFu && ((v >> 31) == 0u);
}

enum PrepareMode : uint8_t {
    kPrepNone     = 0u,
    kPrepShared   = 1u,
    kPrepReadOnly = 2u,
};

struct SurfaceSlot {
#ifndef ELDEN_DPU_DIRECT_HOST_TEST
    OSObject           *surface;
    IOMemoryDescriptor *memory;
    IOMemoryMap        *cpuAlias;
#else
    void               *surface;
    void               *memory;
    void               *cpuAlias;
#endif
    uintptr_t           aliasVa;
    uint64_t            frameBytes;
    uint32_t            mappedPages;
    uint64_t            lastUsed;
    uint32_t            pinCount;
    uint8_t             prepMode;
    bool                retirePending;
    bool                occupied;
};

struct UbwcPlainPipeRegs {
    uint32_t src2Addr;
    uint32_t yStride1;
    uint32_t srcFormat;
    uint32_t unpack;
    uint32_t opMode;
    uint32_t ubwcStatic;
    uint32_t fetchConfig;
    uint32_t creqLut0;
    uint32_t creqLut1;
    uint32_t cdpCntl;
};

struct DirectRuntime {
    volatile uint32_t started;
    volatile uint32_t active;
    volatile uint32_t faulted;
    volatile uint32_t paused;
    uint32_t          mode;
    bool              eagerRelease;
    bool              ubwcOptIn;
    bool              ubwcMdssInit;
    bool              ubwcActive;
    uint32_t          curFlagsStride;
    UbwcPlainPipeRegs plainRows[2];
    uint64_t          ubwcFlipsShown;
    uint64_t          mdssStores;

#ifndef ELDEN_DPU_DIRECT_HOST_TEST
    IOLock             *lock;
    IOMemoryDescriptor *mdssDesc;
    IOMemoryMap        *mdssMap;
    IOMemoryDescriptor *mdpDesc;
    IOMemoryMap        *mdpMap;
#endif
    uintptr_t           mdssVa;
    uintptr_t           mdpVa;

    uint32_t            vig0OrigAddr;
    uint32_t            vig1OrigAddr;
    uint32_t            vig1Delta;
    uint32_t            vig0OrigStrideReg;
    uint32_t            vig1OrigStrideReg;
    uint32_t            curStride;
    uint64_t            mdpStores;
    uint64_t            refusedStores;

    // SPI 83 VSync IRQ state
    volatile uint32_t   irqAttached;
    volatile uint32_t   irqFallbackPoll;
    volatile uint32_t   irqStormTripped;
    volatile uint32_t   irqStickyBits;
    volatile uint32_t   waiterGen;
    volatile uint64_t   isrHits;
    volatile uint64_t   isrStrays;
    uint64_t            stormWindowStartTicks;
    uint64_t            stormWindowTicks;
    uint32_t            stormWindowStrays;
    uint32_t            irqMissRun;

    // SMMU Bank 2 + 4-slot LRU surface window cache
    elden_dpu_smmu::SmmuState smmu;
    SurfaceSlot         slots[elden_dpu_smmu::kSlots];
    uint64_t            lruClock;
    int32_t             shownSlot;   // -1 = 0xFC800000 boot splash

    // Telemetry counters
    uint64_t            flipsShown;
    uint64_t            cacheHits;
    uint64_t            prevReleased;
    uint64_t            fallbacks;
    uint64_t            revertsToSplash;
};

static DirectRuntime gDirect = {};

#ifndef ELDEN_DPU_DIRECT_HOST_TEST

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
        v = dpuRd32(static_cast<uintptr_t>(m->getVirtualAddress()) + off);
    }
    if (m) m->release();
    d->release();
    return v;
}

static inline uint32_t rdMdss(const DirectRuntime &rt, uint32_t off) {
    if (!rt.mdssVa || (off & 3u) != 0u || off > kMdssBytes - 4u) return 0xFFFFFFFFu;
    return dpuRd32(rt.mdssVa + off);
}

static inline void wrMdssGuarded(DirectRuntime &rt, uint32_t off, uint32_t val) {
    if (!rt.mdssVa || (off & 3u) != 0u || off > kMdssBytes - 4u || !isMdssWord(off)) {
        __atomic_fetch_add(&rt.refusedStores, 1ull, __ATOMIC_RELAXED);
        return;
    }
    dpuWr32(rt.mdssVa + off, val);
    __atomic_fetch_add(&rt.mdssStores, 1ull, __ATOMIC_RELAXED);
}

static inline uint32_t rdMdp(const DirectRuntime &rt, uint32_t off) {
    if (!rt.mdpVa || (off & 3u) != 0u || off > kMdpBytes - 4u) return 0xFFFFFFFFu;
    return dpuRd32(rt.mdpVa + off);
}

static inline void wrMdpGuarded(DirectRuntime &rt, uint32_t off, uint32_t val) {
    if (!rt.mdpVa || (off & 3u) != 0u || off > kMdpBytes - 4u || !storeAllowedMdpOff(off)) {
        __atomic_fetch_add(&rt.refusedStores, 1ull, __ATOMIC_RELAXED);
        return;
    }
    dpuWr32(rt.mdpVa + off, val);
    __atomic_fetch_add(&rt.mdpStores, 1ull, __ATOMIC_RELAXED);
}

static inline void restoreLinearPipeRowsLocked(DirectRuntime &rt) {
    if (!rt.ubwcActive || !rt.mdpVa) return;
    static const uint32_t kBases[2] = {kVig0Base, kVig1Base};
    for (unsigned p = 0u; p < 2u; ++p) {
        const uint32_t b = kBases[p];
        const UbwcPlainPipeRegs &sv = rt.plainRows[p];
        wrMdpGuarded(rt, b + kSsppSrcFormat, sv.srcFormat);
        wrMdpGuarded(rt, b + kSsppUnpack, sv.unpack);
        wrMdpGuarded(rt, b + kSsppOpMode, sv.opMode);
        wrMdpGuarded(rt, b + kSsppUbwcStatic, sv.ubwcStatic);
        wrMdpGuarded(rt, b + kSsppFetchConfig, sv.fetchConfig);
        wrMdpGuarded(rt, b + kSsppCreqLut0, sv.creqLut0);
        wrMdpGuarded(rt, b + kSsppCreqLut1, sv.creqLut1);
        wrMdpGuarded(rt, b + kSsppCdpCntl, sv.cdpCntl);
        wrMdpGuarded(rt, b + kSsppSrc2Addr, sv.src2Addr);
        wrMdpGuarded(rt, b + kSsppYStride1, sv.yStride1);
    }
    rt.ubwcActive = false;
    rt.curFlagsStride = 0u;
}

static inline void programUbwcPipeRowsLocked(DirectRuntime &rt, uint32_t flagsIova, uint32_t flagsRowBytes) {
    if (!rt.ubwcMdssInit) {
        wrMdssGuarded(rt, kMdssUbwcStatic, kMdssUbwcStaticVal);
        wrMdssGuarded(rt, kMdssUbwcCtrl2, kMdssUbwcCtrl2Val);
        wrMdssGuarded(rt, kMdssUbwcPredMode, kMdssUbwcPredVal);
        elden_dpu_smmu::dsbSy();
        rt.ubwcMdssInit = true;
    }
    static const uint32_t kBases[2] = {kVig0Base, kVig1Base};
    for (unsigned p = 0u; p < 2u; ++p) {
        const uint32_t b = kBases[p];
        const UbwcPlainPipeRegs &sv = rt.plainRows[p];
        if (!rt.ubwcActive) {
            wrMdpGuarded(rt, b + kSsppUnpack, kUbwcUnpackRgba);
            wrMdpGuarded(rt, b + kSsppUbwcStatic, kUbwcStaticCtrl);
            wrMdpGuarded(rt, b + kSsppFetchConfig, kUbwcFetchConfig);
            wrMdpGuarded(rt, b + kSsppCdpCntl, kUbwcCdpCntl);
            wrMdpGuarded(rt, b + kSsppCreqLut0, kUbwcCreqLut0);
            wrMdpGuarded(rt, b + kSsppCreqLut1, kUbwcCreqLut1);
            wrMdpGuarded(rt, b + kSsppSrcFormat, (sv.srcFormat & ~kFormatFrameMask) | kFormatFrameUbwc);
            wrMdpGuarded(rt, b + kSsppOpMode, sv.opMode | kOpModeDecompress);
            wrMdpGuarded(rt, b + kSsppUbwcError, kUbwcErrorClear);
        }
        wrMdpGuarded(rt, b + kSsppSrc2Addr, flagsIova);
        if (!rt.ubwcActive || flagsRowBytes != rt.curFlagsStride) {
            wrMdpGuarded(rt, b + kSsppYStride1, (sv.yStride1 & 0xFFFF0000u) | (flagsRowBytes & 0xFFFFu));
        }
    }
    rt.ubwcActive = true;
    rt.curFlagsStride = flagsRowBytes;
}

static inline bool irqLive(const DirectRuntime &rt) {
    return __atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u &&
           __atomic_load_n(&rt.irqFallbackPoll, __ATOMIC_ACQUIRE) == 0u &&
           __atomic_load_n(&rt.irqStormTripped, __ATOMIC_ACQUIRE) == 0u;
}

static __attribute__((noinline)) void fallbackToPoll(DirectRuntime &rt, const char *reason) {
    const uint32_t prev = __atomic_exchange_n(&rt.irqFallbackPoll, 1u, __ATOMIC_ACQ_REL);
    if (rt.mdpVa) {
        wrMdpGuarded(rt, kTopIntrEn, 0u);
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit | kUnderrunBits);
        elden_dpu_smmu::dsbSy();
    }
    if (__atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u && &armcpu_spi_mask) {
        (void)armcpu_spi_mask(kIntidMdss, true);
    }
    if (prev == 0u) {
        IOLog("\nELDEN_DPU_DIRECT irq_fallback_poll=1 reason=%s hits=%llu strays=%llu\n",
              reason ? reason : "unknown",
              static_cast<unsigned long long>(__atomic_load_n(&rt.isrHits, __ATOMIC_RELAXED)),
              static_cast<unsigned long long>(__atomic_load_n(&rt.isrStrays, __ATOMIC_RELAXED)));
    }
}

// Primary-interrupt-context handler for GIC SPI 83 (INTID 115, level-high).
static void directVsyncIsr(void *ctx) {
    DirectRuntime *rt = static_cast<DirectRuntime *>(ctx);
    if (!rt || !rt->mdssVa || !rt->mdpVa) return;

    const uint32_t mdssSt = dpuRd32(rt->mdssVa + kMdssIntrStatus);
    if ((mdssSt & kMdssIntrMdpBit) != 0u) {
        const uint32_t st = dpuRd32(rt->mdpVa + kTopIntrStatus);
        const uint32_t en = dpuRd32(rt->mdpVa + kTopIntrEn);
        const uint32_t mine = st & en;
        if (mine != 0u) {
            dpuWr32(rt->mdpVa + kTopIntrClear, mine);
            elden_dpu_smmu::dsbSy();
            __atomic_fetch_or(&rt->irqStickyBits, mine, __ATOMIC_RELEASE);
            __atomic_fetch_add(&rt->isrHits, 1ull, __ATOMIC_RELAXED);
            __atomic_add_fetch(&rt->waiterGen, 1u, __ATOMIC_RELEASE);
            thread_wakeup_prim(reinterpret_cast<event_t>(const_cast<uint32_t *>(&rt->waiterGen)),
                               FALSE, THREAD_AWAKENED);
            return;
        }
    }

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

static __attribute__((noinline)) bool waitIrqSlice(DirectRuntime &rt, uint32_t seenGen, uint32_t timeoutMs) {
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

static inline uint32_t takeUnderruns(DirectRuntime &rt) {
    const uint32_t raw = rdMdp(rt, kTopIntrStatus);
    const uint32_t sticky = __atomic_exchange_n(&rt.irqStickyBits, 0u, __ATOMIC_ACQ_REL);
    const uint32_t bits = (raw | sticky) & kUnderrunBits;
    if (bits != 0u) {
        wrMdpGuarded(rt, kTopIntrClear, bits);
        elden_dpu_smmu::dsbSy();
    }
    return bits;
}

// Flush VIG0|VIG1 and wait for hardware latch via SPI 83 VSync IRQ (or poll fallback).
static __attribute__((noinline)) bool flushAndWaitLatchLocked(DirectRuntime &rt, uint32_t *latchUsOut) {
    const bool useIrq = irqLive(rt);
    uint32_t seenGen = __atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE);

    if (useIrq) {
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit);
        wrMdpGuarded(rt, kTopIntrEn, rdMdp(rt, kTopIntrEn) | kVsyncIntf1Bit);
        elden_dpu_smmu::dsbSy();
    }

    elden_dpu_smmu::dsbSy();
    wrMdpGuarded(rt, kCtlFlush, kCtlFlushVig01Mask);
    elden_dpu_smmu::dsbSy();

    bool ok = false;
    const uint64_t t0 = nowUs();
    uint32_t elapsedUs = 0u;
    for (;;) {
        const uint32_t left = rdMdp(rt, kCtlFlush);
        const uint64_t dt = nowUs() - t0;
        elapsedUs = static_cast<uint32_t>(dt);
        if ((left & kCtlFlushVig01Mask) == 0u) {
            ok = true;
            break;
        }
        if (dt >= kLatchTimeoutUs) break;
        if (irqLive(rt)) {
            const uint64_t rem = kLatchTimeoutUs - dt;
            const uint32_t sliceUs = rem < kIrqSliceUs ? static_cast<uint32_t>(rem) : kIrqSliceUs;
            const uint32_t sliceMs = (sliceUs + 999u) / 1000u;
            const uint64_t w0 = nowUs();
            const bool woke = waitIrqSlice(rt, seenGen, sliceMs);
            seenGen = __atomic_load_n(&rt.waiterGen, __ATOMIC_ACQUIRE);
            if (woke) {
                rt.irqMissRun = 0u;
            } else if ((nowUs() - w0) >= kIrqSliceUs) {
                rt.irqMissRun++;
                if (rt.irqMissRun >= kIrqMissLimit) {
                    fallbackToPoll(rt, "irq_miss_3x");
                }
            }
        } else {
            /* G12-DISP-SMMU: Never IOSleep(1) while holding rt.lock; short 200us poll avoids lock sleep. */
            IODelay(200);
        }
    }

    if (useIrq) {
        wrMdpGuarded(rt, kTopIntrEn, rdMdp(rt, kTopIntrEn) & ~kVsyncIntf1Bit);
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit);
        elden_dpu_smmu::dsbSy();
    }
    if (latchUsOut) *latchUsOut = elapsedUs;
    return ok;
}

static __attribute__((noinline)) void releaseSlotLocked(DirectRuntime &rt, uint32_t slot) {
    if (slot >= elden_dpu_smmu::kSlots) return;
    SurfaceSlot &sl = rt.slots[slot];
    if (!sl.occupied) return;
    /* R4-DSP-01: Never free cpuAlias/memory while a thread outside rt.lock is cleaning cache. */
    if (sl.pinCount != 0u) {
        sl.retirePending = true;
        return;
    }

    (void)elden_dpu_smmu::unmapSlotAndInvalidate(rt.smmu, slot, sl.mappedPages);
    if (sl.cpuAlias) {
        sl.cpuAlias->release();
        sl.cpuAlias = nullptr;
    }
    if (sl.memory) {
        if (sl.prepMode == kPrepShared) {
            sl.memory->complete(kIODirectionNone);
        } else if (sl.prepMode == kPrepReadOnly) {
            sl.memory->complete(kIODirectionOut);
        }
        sl.memory->release();
        sl.memory = nullptr;
    }
    if (sl.surface) {
        sl.surface->release();
        sl.surface = nullptr;
    }
    sl.aliasVa = 0;
    sl.frameBytes = 0ull;
    sl.mappedPages = 0u;
    sl.lastUsed = 0ull;
    sl.prepMode = kPrepNone;
    sl.retirePending = false;
    sl.occupied = false;
    rt.prevReleased++;
}

static inline void unpinSlotLocked(DirectRuntime &rt, uint32_t slot) {
    if (slot >= elden_dpu_smmu::kSlots) return;
    SurfaceSlot &sl = rt.slots[slot];
    if (sl.pinCount > 0u) --sl.pinCount;
    if (sl.pinCount == 0u && sl.retirePending) {
        releaseSlotLocked(rt, slot);
    }
}

static __attribute__((noinline)) void releaseAllSlotsLocked(DirectRuntime &rt) {
    for (uint32_t i = 0u; i < elden_dpu_smmu::kSlots; ++i) {
        releaseSlotLocked(rt, i);
    }
    rt.shownSlot = -1;
}

// Switch VIG0/VIG1 back to 0xFC800000 / 0xFC800EE0 boot splash and release slots.
static __attribute__((noinline)) bool revertToSplashLocked(DirectRuntime &rt, const char *reason) {
    if (rt.shownSlot < 0) return true;
    restoreLinearPipeRowsLocked(rt);
    wrMdpGuarded(rt, kVig0Src0AddrOff, rt.vig0OrigAddr);
    wrMdpGuarded(rt, kVig1Src0AddrOff, rt.vig1OrigAddr);
    if (rt.curStride != kPanelStride) {
        wrMdpGuarded(rt, kVig0YStride0Off, rt.vig0OrigStrideReg);
        wrMdpGuarded(rt, kVig1YStride0Off, rt.vig1OrigStrideReg);
    }
    uint32_t latchUs = 0u;
    const bool latched = flushAndWaitLatchLocked(rt, &latchUs);
    rt.curStride = kPanelStride;
    rt.shownSlot = -1;
    releaseAllSlotsLocked(rt);
    rt.revertsToSplash++;
    if (rt.revertsToSplash <= 8u || (rt.revertsToSplash & 63u) == 0u) {
        IOLog("\nELDEN_DPU_DIRECT revert_splash=1 reason=%s latched=%u latch_us=%u count=%llu\n",
              reason ? reason : "fallback", latched ? 1u : 0u, latchUs,
              static_cast<unsigned long long>(rt.revertsToSplash));
    }
    return latched;
}

// Fatal hardware error handler: restore splash, roll SMMU Bank 2 back to
// SCTLR=0xe0 (M=0), release all windows, permanently disable direct scanout
// for this boot so NativeLegacyDisplay falls back to GOP memcpy cleanly.
static __attribute__((noinline)) void emergencyRevertAndDisableLocked(DirectRuntime &rt, const char *reason) {
    __atomic_store_n(&rt.faulted, 1u, __ATOMIC_RELEASE);
    __atomic_store_n(&rt.active, 0u, __ATOMIC_RELEASE);
    if (rt.mdpVa) {
        restoreLinearPipeRowsLocked(rt);
        wrMdpGuarded(rt, kVig0Src0AddrOff, rt.vig0OrigAddr);
        wrMdpGuarded(rt, kVig1Src0AddrOff, rt.vig1OrigAddr);
        if (rt.vig0OrigStrideReg != 0u) {
            wrMdpGuarded(rt, kVig0YStride0Off, rt.vig0OrigStrideReg);
            wrMdpGuarded(rt, kVig1YStride0Off, rt.vig1OrigStrideReg);
            rt.curStride = kPanelStride;
        }
        (void)flushAndWaitLatchLocked(rt, nullptr);
        wrMdpGuarded(rt, kTopIntrEn, 0u);
        wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit | kUnderrunBits);
        elden_dpu_smmu::dsbSy();
    }
    if (__atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u && &armcpu_spi_mask) {
        (void)armcpu_spi_mask(kIntidMdss, true);
    }
    releaseAllSlotsLocked(rt);
    const bool smmuRestored = elden_dpu_smmu::restoreBankInPlace(rt.smmu);
    IOLog("\nELDEN_DPU_DIRECT emergency_disable=1 reason=%s smmu_restored=%u flips=%llu\n",
          reason ? reason : "fault", smmuRestored ? 1u : 0u,
          static_cast<unsigned long long>(rt.flipsShown));
}

// Prepare surface memory without locking out other RW holders (PianoDpu rule).
static __attribute__((noinline)) uint8_t prepareSurfaceMemory(IOMemoryDescriptor *md) {
    if (md->prepare(kIODirectionNone) == kIOReturnSuccess) return kPrepShared;
    if (md->prepare(kIODirectionOut) == kIOReturnSuccess) return kPrepReadOnly;
    return kPrepNone;
}

static inline int32_t findSlotLocked(DirectRuntime &rt, OSObject *surface, IOMemoryDescriptor *memory, uint64_t frameBytes) {
    for (uint32_t i = 0u; i < elden_dpu_smmu::kSlots; ++i) {
        SurfaceSlot &sl = rt.slots[i];
        if (sl.occupied && !sl.retirePending && sl.surface == surface && sl.memory == memory && sl.frameBytes == frameBytes) {
            sl.lastUsed = ++rt.lruClock;
            return static_cast<int32_t>(i);
        }
    }
    return -1;
}

// Pick free slot first, else least-recently-used slot != shownSlot and not pinned.
static inline int32_t pickVictimSlotLocked(const DirectRuntime &rt) {
    int32_t pick = -1;
    for (uint32_t i = 0u; i < elden_dpu_smmu::kSlots; ++i) {
        if (static_cast<int32_t>(i) == rt.shownSlot) continue;
        if (rt.slots[i].pinCount != 0u || rt.slots[i].retirePending) continue;
        if (!rt.slots[i].occupied) return static_cast<int32_t>(i);
        if (pick < 0 || (rt.lruClock - rt.slots[i].lastUsed) > (rt.lruClock - rt.slots[pick].lastUsed)) {
            pick = static_cast<int32_t>(i);
        }
    }
    return pick;
}

static __attribute__((noinline)) bool checkClockGate() {
    const uint32_t gccAhb = readOnePhysRo(kGccDispAhbPage, kGccDispAhbOff);
    const uint32_t gdsc   = readOnePhysRo(kDispCcPhys + (kCcMdssGdsc & ~0xFFFu), kCcMdssGdsc & 0xFFFu);
    const uint32_t ccAhb  = readOnePhysRo(kDispCcPhys + (kCcAhb & ~0xFFFu), kCcAhb & 0xFFFu);
    const uint32_t ccMdp  = readOnePhysRo(kDispCcPhys + (kCcMdp & ~0xFFFu), kCcMdp & 0xFFFu);
    const bool ok = cbcrOnOrHwGated(gccAhb) && gdscPowered(gdsc) && cbcrRunning(ccAhb) && cbcrRunning(ccMdp);
    IOLog("\nELDEN_DPU_DIRECT clk_gate=%u gcc_ahb=0x%08x gdsc=0x%08x cc_ahb=0x%08x cc_mdp=0x%08x\n",
          ok ? 1u : 0u, gccAhb, gdsc, ccAhb, ccMdp);
    return ok;
}

static __attribute__((noinline)) bool mapMdssAndMdp(DirectRuntime &rt) {
    /* G13-02: Map MDSS RW only when elden-dpu-ubwc=1 (guarded 3-word UBWC 5.0 setup +0x144/+0x150/+0x154);
     * keep default linear boot 100% ReadOnly on MDSS top. */
    rt.mdssDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdssPhys), kMdssBytes,
        rt.ubwcOptIn ? kIODirectionInOut : kIODirectionIn);
    if (rt.mdssDesc) {
        rt.mdssMap = rt.mdssDesc->map(
            rt.ubwcOptIn ? (kIOMapAnywhere | kIOMapInhibitCache)
                         : (kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache));
    }
    rt.mdpDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdpPhys), kMdpBytes, kIODirectionInOut);
    if (rt.mdpDesc) {
        rt.mdpMap = rt.mdpDesc->map(kIOMapAnywhere | kIOMapInhibitCache);
    }
    if (!rt.mdssMap || !rt.mdpMap ||
        rt.mdssMap->getVirtualAddress() == 0 || rt.mdpMap->getVirtualAddress() == 0 ||
        rt.mdssMap->getLength() < kMdssBytes || rt.mdpMap->getLength() < kMdpBytes) {
        return false;
    }
    rt.mdssVa = static_cast<uintptr_t>(rt.mdssMap->getVirtualAddress());
    rt.mdpVa  = static_cast<uintptr_t>(rt.mdpMap->getVirtualAddress());
    return true;
}

static __attribute__((noinline)) bool verifyLockedTopology(DirectRuntime &rt) {
    const uint32_t mdssVer  = rdMdss(rt, kMdssHwVersion);
    const uint32_t ctlTop   = rdMdp(rt, kCtlTop);
    const uint32_t ctlIntf  = rdMdp(rt, kCtlIntfActive);
    const uint32_t ctlFetch = rdMdp(rt, kCtlFetchActive);
    const uint32_t intf1En  = rdMdp(rt, kIntf1Base + kIntfTimingEn);
    const uint32_t intf2En  = rdMdp(rt, kIntf2Base + kIntfTimingEn);
    const uint32_t v0Addr   = rdMdp(rt, kVig0Src0AddrOff);
    const uint32_t v1Addr   = rdMdp(rt, kVig1Src0AddrOff);
    const uint32_t v0StrideReg = rdMdp(rt, kVig0YStride0Off);
    const uint32_t v1StrideReg = rdMdp(rt, kVig1YStride0Off);
    const uint32_t v0Stride = v0StrideReg & 0xFFFFu;
    const uint32_t v1Stride = v1StrideReg & 0xFFFFu;
    const uint32_t v0Fmt    = rdMdp(rt, kVig0Base + kSsppSrcFormat);
    const uint32_t v1Fmt    = rdMdp(rt, kVig1Base + kSsppSrcFormat);

    const bool verOk    = ((mdssVer >> 28) == 0xCu);
    const bool videoOk  = ((ctlTop & kCtlTopCmdModeBit) == 0u);
    const bool intfOk   = ((ctlIntf & kCtlIntf12Mask) == kCtlIntf12Mask) &&
                          ((intf1En & 1u) != 0u) && ((intf2En & 1u) != 0u);
    const bool pipeOk   = ((ctlFetch & kCtlFetchVig01Mask) == kCtlFetchVig01Mask);
    const bool rotOk    = ((v0Fmt & kSrcFormatRot90Bit) == 0u) && ((v1Fmt & kSrcFormatRot90Bit) == 0u);
    const bool strideOk = (v0Stride == kPanelStride) && (v1Stride == kPanelStride);
    const bool addrOk   = (v0Addr == kSplashPhys) &&
                          (v1Addr == v0Addr || v1Addr == kSplashPhys + kVig1RightBytes);

    rt.vig0OrigAddr      = v0Addr;
    rt.vig1OrigAddr      = v1Addr;
    rt.vig1Delta         = (v1Addr >= v0Addr) ? (v1Addr - v0Addr) : 0u;
    rt.vig0OrigStrideReg = v0StrideReg;
    rt.vig1OrigStrideReg = v1StrideReg;
    rt.curStride         = kPanelStride;
    /* Capture boot linear SSPP registers for lossless UBWC -> linear restore. */
    static const uint32_t kBases[2] = {kVig0Base, kVig1Base};
    for (unsigned p = 0u; p < 2u; ++p) {
        const uint32_t b = kBases[p];
        UbwcPlainPipeRegs &sv = rt.plainRows[p];
        sv.src2Addr    = rdMdp(rt, b + kSsppSrc2Addr);
        sv.yStride1    = rdMdp(rt, b + kSsppYStride1);
        sv.srcFormat   = rdMdp(rt, b + kSsppSrcFormat);
        sv.unpack      = rdMdp(rt, b + kSsppUnpack);
        sv.opMode      = rdMdp(rt, b + kSsppOpMode);
        sv.ubwcStatic  = rdMdp(rt, b + kSsppUbwcStatic);
        sv.fetchConfig = rdMdp(rt, b + kSsppFetchConfig);
        sv.creqLut0    = rdMdp(rt, b + kSsppCreqLut0);
        sv.creqLut1    = rdMdp(rt, b + kSsppCreqLut1);
        sv.cdpCntl     = rdMdp(rt, b + kSsppCdpCntl);
    }

    const bool ok = verOk && videoOk && intfOk && pipeOk && rotOk && strideOk && addrOk;
    IOLog("\nELDEN_DPU_DIRECT topo_ok=%u ver=0x%08x video=%u intf=0x%x fetch=0x%x vig0=0x%08x vig1=0x%08x stride=%u/%u\n",
          ok ? 1u : 0u, mdssVer, videoOk ? 1u : 0u, ctlIntf, ctlFetch, v0Addr, v1Addr, v0Stride, v1Stride);
    return ok;
}

static __attribute__((noinline)) void attachVsyncIrq(DirectRuntime &rt) {
    wrMdpGuarded(rt, kTopIntrEn, 0u);
    wrMdpGuarded(rt, kTopIntrClear, 0xFFFFFFFFu);
    elden_dpu_smmu::dsbSy();
    nanoseconds_to_absolutetime(static_cast<uint64_t>(kStormWindowMs) * 1000000ull, &rt.stormWindowTicks);

    const uint32_t mdssBefore = rdMdss(rt, kMdssIntrStatus);
    if (mdssBefore != 0u || !&armcpu_spi_attach) {
        __atomic_store_n(&rt.irqFallbackPoll, 1u, __ATOMIC_RELEASE);
        return;
    }
    uint32_t rb = 0u;
    uint64_t router = 0ull;
    const IOReturn irc = armcpu_spi_attach(kIntidMdss, false, &directVsyncIsr, &rt, &rb, &router);
    if (irc == kIOReturnSuccess) {
        __atomic_store_n(&rt.irqAttached, 1u, __ATOMIC_RELEASE);
        IOLog("\nELDEN_DPU_DIRECT irq_attach=1 spi=%u intid=%u rb=0x%x\n", kSpiMdss, kIntidMdss, rb);
    } else {
        __atomic_store_n(&rt.irqFallbackPoll, 1u, __ATOMIC_RELEASE);
        IOLog("\nELDEN_DPU_DIRECT irq_attach=0 spi=%u rc=0x%x -> poll\n", kSpiMdss, static_cast<unsigned>(irc));
    }
}

// -----------------------------------------------------------------------------
// Public API called by NativeLegacyDisplay.cpp (default-on; fuse: elden-dpu-direct=0)
// -----------------------------------------------------------------------------
static constexpr unsigned kEldenDpuDirectDefault = 1u;

static inline bool isActive() {
    return __atomic_load_n(&gDirect.active, __ATOMIC_ACQUIRE) != 0u &&
           __atomic_load_n(&gDirect.faulted, __ATOMIC_ACQUIRE) == 0u &&
           __atomic_load_n(&gDirect.paused, __ATOMIC_ACQUIRE) == 0u;
}

static __attribute__((noinline)) void startIfEnabled() {
    unsigned mode = kEldenDpuDirectDefault; // Wave 47-S7/S8: default-on (+0 B; elden-dpu-direct=0 fuse)
    PE_parse_boot_argn("elden-dpu-direct", &mode, sizeof(mode));
    if (mode == 0u) {
        IOLog("\nELDEN_DPU_DIRECT disabled via boot-arg elden-dpu-direct=0\n");
        return; // Explicit 0-B fuse: 0 MMIO, 0 page-table alloc, 0 IRQ
    }
    if (__atomic_exchange_n(&gDirect.started, 1u, __ATOMIC_ACQ_REL) != 0u) {
        return;
    }

    DirectRuntime &rt = gDirect;
    rt.mode = mode;
    rt.shownSlot = -1;
    unsigned eager = 0u;
    PE_parse_boot_argn("elden-dpu-direct-eager", &eager, sizeof(eager));
    rt.eagerRelease = (eager != 0u);
    unsigned ubwcOpt = 0u;
    PE_parse_boot_argn("elden-dpu-ubwc", &ubwcOpt, sizeof(ubwcOpt));
    rt.ubwcOptIn = (ubwcOpt != 0u);

    rt.lock = IOLockAlloc();
    if (!rt.lock || !checkClockGate() || !mapMdssAndMdp(rt) || !verifyLockedTopology(rt)) {
        IOLog("\nELDEN_DPU_DIRECT start=FAIL reason=precheck\n");
        return;
    }
    if (!elden_dpu_smmu::initAndEnableBank2(rt.smmu)) {
        IOLog("\nELDEN_DPU_DIRECT start=FAIL reason=smmu_bank2\n");
        return;
    }
    attachVsyncIrq(rt);
    __atomic_store_n(&rt.active, 1u, __ATOMIC_RELEASE);
    IOLog("\nELDEN_DPU_DIRECT start=PASS mode=%u default=%u bank=2 slots=%u eager=%u ubwc=%u\n",
          rt.mode, kEldenDpuDirectDefault, elden_dpu_smmu::kSlots,
          rt.eagerRelease ? 1u : 0u, rt.ubwcOptIn ? 1u : 0u);
}

static __attribute__((noinline)) void revertToSplash(const char *reason, bool pause = false) {
    if (__atomic_load_n(&gDirect.started, __ATOMIC_ACQUIRE) == 0u || !gDirect.lock) return;
    IOLockLock(gDirect.lock);
    if (pause || (reason && (reason[0] == 'p' || (reason[0] == 'b' && reason[1] == 'a')))) {
        __atomic_store_n(&gDirect.paused, 1u, __ATOMIC_RELEASE);
    }
    if (gDirect.shownSlot >= 0) {
        (void)revertToSplashLocked(gDirect, reason);
    }
    IOLockUnlock(gDirect.lock);
}

static __attribute__((noinline)) void onDisplayWake() {
    if (__atomic_load_n(&gDirect.started, __ATOMIC_ACQUIRE) == 0u || !gDirect.lock) return;
    IOLockLock(gDirect.lock);
    if (gDirect.mdpVa) {
        wrMdpGuarded(gDirect, kTopIntrClear, kUnderrunBits);
        elden_dpu_smmu::dsbSy();
    }
    __atomic_store_n(&gDirect.irqStickyBits, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&gDirect.paused, 0u, __ATOMIC_RELEASE);
    IOLockUnlock(gDirect.lock);
}

static __attribute__((noinline)) void stopIfRunning() {
    if (__atomic_load_n(&gDirect.started, __ATOMIC_ACQUIRE) == 0u) return;
    DirectRuntime &rt = gDirect;
    __atomic_store_n(&rt.active, 0u, __ATOMIC_RELEASE);
    if (rt.lock) {
        IOLockLock(rt.lock);
        if (rt.mdpVa && rt.shownSlot >= 0) {
            (void)revertToSplashLocked(rt, "stop");
        }
        releaseAllSlotsLocked(rt);
        if (rt.mdpVa) {
            wrMdpGuarded(rt, kTopIntrEn, 0u);
            wrMdpGuarded(rt, kTopIntrClear, kVsyncIntf1Bit | kUnderrunBits);
            elden_dpu_smmu::dsbSy();
        }
        if (__atomic_load_n(&rt.irqAttached, __ATOMIC_ACQUIRE) != 0u && &armcpu_spi_mask) {
            (void)armcpu_spi_mask(kIntidMdss, true);
        }
        elden_dpu_smmu::teardown(rt.smmu);
        rt.mdssVa = 0;
        rt.mdpVa = 0;
        if (rt.mdpMap)   { rt.mdpMap->release();   rt.mdpMap = nullptr; }
        if (rt.mdpDesc)  { rt.mdpDesc->release();  rt.mdpDesc = nullptr; }
        if (rt.mdssMap)  { rt.mdssMap->release();  rt.mdssMap = nullptr; }
        if (rt.mdssDesc) { rt.mdssDesc->release(); rt.mdssDesc = nullptr; }
        IOLockUnlock(rt.lock);
    }
}

// Zero-copy Direct Scanout entry for sfr=0 (turn==0) linear BGRA 1904x3040
// (stride=7616 B) IOSurface. Returns true when latched onto VIG0/VIG1 and the
// caller may retire the swap with zero CPU memcpy; returns false to fall back
// seamlessly to NativeLegacyDisplay's GOP memcpy/A2D path.
static __attribute__((noinline)) bool tryDirectScanout(OSObject *surface,
                                                       IOMemoryDescriptor *memory,
                                                       uint32_t width,
                                                       uint32_t height,
                                                       uint64_t stride,
                                                       uint64_t allocation) {
    if (!isActive() || !gDirect.lock) return false;
    DirectRuntime &rt = gDirect;

    IOLockLock(rt.lock);
    if (!isActive()) {
        IOLockUnlock(rt.lock);
        return false;
    }

    auto logFallback = [&](const char *reason) {
        rt.fallbacks++;
        if (rt.fallbacks == 1ull || rt.fallbacks == 16ull || rt.fallbacks == 64ull || (rt.fallbacks & 255ull) == 0ull) {
            IOLog("\nELDEN_DPU_DIRECT fallback=%llu reason=%s w=%u h=%u stride=%llu alloc=%llu\n",
                  static_cast<unsigned long long>(rt.fallbacks), reason ? reason : "unknown",
                  width, height, static_cast<unsigned long long>(stride),
                  static_cast<unsigned long long>(allocation));
        }
    };

    // 1. Strict geometry/stride gate; ineligible frames seamlessly revert to splash & fallback
    if (!surface || !memory || !eligibleDirectSurface(width, height, stride, allocation)) {
        if (rt.shownSlot >= 0) {
            (void)revertToSplashLocked(rt, "ineligible_surface");
        }
        logFallback("ineligible_surface");
        IOLockUnlock(rt.lock);
        return false;
    }

    const uint64_t frameBytes = static_cast<uint64_t>(height) * stride;
    const uint32_t wantStride = static_cast<uint32_t>(stride);

    // 2. Find cached IOVA window or prepare/map/clean outside rt.lock (R4-DSP-01)
    auto completePrepared = [&](uint8_t prep, IOMemoryMap *alias) {
        if (alias) alias->release();
        if (prep == kPrepShared) memory->complete(kIODirectionNone);
        else if (prep == kPrepReadOnly) memory->complete(kIODirectionOut);
    };

    int32_t slot = findSlotLocked(rt, surface, memory, frameBytes);
    if (slot >= 0) {
        rt.cacheHits++;
        const uint32_t uSlot = static_cast<uint32_t>(slot);
        SurfaceSlot &sl = rt.slots[uSlot];
        const uintptr_t va = sl.aliasVa;
        const uint64_t cleanBytes = sl.frameBytes;
        sl.pinCount++;
        IOLockUnlock(rt.lock);
        if (va) {
            elden_dpu_smmu::cleanCacheRange(reinterpret_cast<const void *>(va),
                                            static_cast<size_t>(cleanBytes));
        }
        IOLockLock(rt.lock);
        const bool stillValid = isActive() && sl.occupied && !sl.retirePending &&
                                sl.surface == surface && sl.memory == memory && sl.frameBytes == frameBytes;
        unpinSlotLocked(rt, uSlot);
        if (!stillValid) {
            logFallback("interrupted_hit");
            IOLockUnlock(rt.lock);
            return false;
        }
    } else {
        IOLockUnlock(rt.lock);
        const uint8_t prep = prepareSurfaceMemory(memory);
        if (prep == kPrepNone) {
            IOLockLock(rt.lock);
            if (isActive() && rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "prep_failed");
            logFallback("prep_failed");
            IOLockUnlock(rt.lock);
            return false;
        }

        IOMemoryMap *alias = memory->map(kIOMapAnywhere | kIOMapReadOnly);
        if (!alias || alias->getVirtualAddress() == 0 || alias->getLength() < frameBytes) {
            completePrepared(prep, alias);
            IOLockLock(rt.lock);
            if (isActive() && rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "map_failed");
            logFallback("map_failed");
            IOLockUnlock(rt.lock);
            return false;
        }

        const uintptr_t aliasVa = static_cast<uintptr_t>(alias->getVirtualAddress());
        elden_dpu_smmu::cleanCacheRange(reinterpret_cast<const void *>(aliasVa),
                                        static_cast<size_t>(frameBytes));

        IOLockLock(rt.lock);
        if (!isActive()) {
            IOLockUnlock(rt.lock);
            completePrepared(prep, alias);
            return false;
        }
        slot = findSlotLocked(rt, surface, memory, frameBytes);
        if (slot >= 0) {
            completePrepared(prep, alias);
        } else {
            slot = pickVictimSlotLocked(rt);
            if (slot < 0) {
                if (rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "no_slot");
                logFallback("no_slot");
                IOLockUnlock(rt.lock);
                completePrepared(prep, alias);
                return false;
            }
            const uint32_t uSlot = static_cast<uint32_t>(slot);
            releaseSlotLocked(rt, uSlot);

            uint32_t mappedPages = 0u;
            const char *why = nullptr;
            if (!elden_dpu_smmu::mapSlotFromDescriptor(rt.smmu, uSlot, memory, frameBytes, &mappedPages, &why)) {
                if (rt.shownSlot >= 0) (void)revertToSplashLocked(rt, why ? why : "map_failed");
                logFallback(why ? why : "map_failed");
                IOLockUnlock(rt.lock);
                completePrepared(prep, alias);
                return false;
            }

            surface->retain();
            memory->retain();
            SurfaceSlot &sl = rt.slots[uSlot];
            sl.surface       = surface;
            sl.memory        = memory;
            sl.cpuAlias      = alias;
            sl.aliasVa       = aliasVa;
            sl.frameBytes    = frameBytes;
            sl.mappedPages   = mappedPages;
            sl.lastUsed      = ++rt.lruClock;
            sl.pinCount      = 0u;
            sl.prepMode      = prep;
            sl.retirePending = false;
            sl.occupied      = true;
        }
    }

    // 3. Program VIG0/VIG1 SRC0_ADDR (+ YSTRIDE0 when changed) and trigger CTL0_FLUSH
    restoreLinearPipeRowsLocked(rt);
    const uint32_t iova0 = elden_dpu_smmu::slotIova(static_cast<uint32_t>(slot));
    const uint32_t iova1 = iova0 + rt.vig1Delta;
    wrMdpGuarded(rt, kVig0Src0AddrOff, iova0);
    wrMdpGuarded(rt, kVig1Src0AddrOff, iova1);
    if (wantStride != rt.curStride) {
        wrMdpGuarded(rt, kVig0YStride0Off, (rt.vig0OrigStrideReg & 0xFFFF0000u) | wantStride);
        wrMdpGuarded(rt, kVig1YStride0Off, (rt.vig1OrigStrideReg & 0xFFFF0000u) | wantStride);
    }

    uint32_t latchUs = 0u;
    const bool latched = flushAndWaitLatchLocked(rt, &latchUs);
    const uint32_t underrun = takeUnderruns(rt);
    uint32_t farLo = 0u, farHi = 0u, fsynr0 = 0u;
    const uint32_t smmuFault = elden_dpu_smmu::checkBankFault(rt.smmu, &farLo, &farHi, &fsynr0);

    if (!latched || underrun != 0u || smmuFault != 0u) {
        IOLog("\nELDEN_DPU_DIRECT fault latched=%u latch_us=%u underrun=0x%x fsr=0x%08x far=0x%08x%08x\n",
              latched ? 1u : 0u, latchUs, underrun, smmuFault, farHi, farLo);
        emergencyRevertAndDisableLocked(rt, !latched ? "latch_timeout" : (smmuFault ? "smmu_fsr" : "underrun"));
        IOLockUnlock(rt.lock);
        return false;
    }

    // 4. Latch confirmed by SPI 83 VSync IRQ: promote new slot and release previous frame
    rt.curStride = wantStride;
    const int32_t prevSlot = rt.shownSlot;
    rt.shownSlot = slot;
    if (prevSlot >= 0 && prevSlot != slot && rt.eagerRelease) {
        releaseSlotLocked(rt, static_cast<uint32_t>(prevSlot));
    }
    rt.flipsShown++;
    if (rt.flipsShown <= 4u || (rt.flipsShown & 255u) == 0u) {
        IOLog("\nELDEN_DPU_DIRECT flip=%llu slot=%d stride=%u iova=0x%08x/0x%08x latch_us=%u hits=%llu rel=%llu fb=%llu\n",
              static_cast<unsigned long long>(rt.flipsShown), slot, wantStride, iova0, iova1, latchUs,
              static_cast<unsigned long long>(rt.cacheHits),
              static_cast<unsigned long long>(rt.prevReleased),
              static_cast<unsigned long long>(rt.fallbacks));
    }

    IOLockUnlock(rt.lock);
    return true;
}

// G13-02: Read-only UBWC 5.0 compressed direct scanout (MDSS+0x144=0x103e, +0x150=4, +0x154=1).
// Opt-in via `elden-dpu-ubwc=1`; automatically restores linear PlainRows on any linear flip or fault.
static __attribute__((noinline)) bool tryDirectUbwcScanout(OSObject *surface,
                                                           IOMemoryDescriptor *memory,
                                                           uint32_t width,
                                                           uint32_t height,
                                                           uint32_t rowBytes,
                                                           uint32_t flagsRowBytes,
                                                           uint64_t flagsBytes,
                                                           uint64_t pixelOffset,
                                                           uint64_t allocation) {
    if (!isActive() || !gDirect.lock || !gDirect.ubwcOptIn) return false;
    DirectRuntime &rt = gDirect;
    IOLockLock(rt.lock);
    if (!isActive() || !rt.ubwcOptIn) {
        IOLockUnlock(rt.lock);
        return false;
    }
    if (!surface || !memory ||
        !eligibleUbwcSurface(width, height, rowBytes, flagsRowBytes, flagsBytes, pixelOffset, allocation)) {
        if (rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "ubwc_ineligible");
        rt.fallbacks++;
        IOLockUnlock(rt.lock);
        return false;
    }
    auto completePrepared = [&](uint8_t prep, IOMemoryMap *alias) {
        if (alias) alias->release();
        if (prep == kPrepShared) memory->complete(kIODirectionNone);
        else if (prep == kPrepReadOnly) memory->complete(kIODirectionOut);
    };

    const uint64_t totalBytes = pixelOffset + static_cast<uint64_t>(height) * rowBytes;
    int32_t slot = findSlotLocked(rt, surface, memory, totalBytes);
    if (slot >= 0) {
        rt.cacheHits++;
        const uint32_t uSlot = static_cast<uint32_t>(slot);
        SurfaceSlot &sl = rt.slots[uSlot];
        const uintptr_t va = sl.aliasVa;
        const uint64_t cleanBytes = sl.frameBytes;
        sl.pinCount++;
        IOLockUnlock(rt.lock);
        if (va) {
            elden_dpu_smmu::cleanCacheRange(reinterpret_cast<const void *>(va),
                                            static_cast<size_t>(cleanBytes));
        }
        IOLockLock(rt.lock);
        const bool stillValid = isActive() && rt.ubwcOptIn && sl.occupied && !sl.retirePending &&
                                sl.surface == surface && sl.memory == memory && sl.frameBytes == totalBytes;
        unpinSlotLocked(rt, uSlot);
        if (!stillValid) {
            IOLockUnlock(rt.lock);
            return false;
        }
    } else {
        IOLockUnlock(rt.lock);
        const uint8_t prep = prepareSurfaceMemory(memory);
        if (prep == kPrepNone) {
            IOLockLock(rt.lock);
            if (isActive() && rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "ubwc_prep_failed");
            IOLockUnlock(rt.lock);
            return false;
        }
        IOMemoryMap *alias = memory->map(kIOMapAnywhere | kIOMapReadOnly);
        if (!alias || alias->getVirtualAddress() == 0 || alias->getLength() < totalBytes) {
            completePrepared(prep, alias);
            IOLockLock(rt.lock);
            if (isActive() && rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "ubwc_map_failed");
            IOLockUnlock(rt.lock);
            return false;
        }
        const uintptr_t aliasVa = static_cast<uintptr_t>(alias->getVirtualAddress());
        elden_dpu_smmu::cleanCacheRange(reinterpret_cast<const void *>(aliasVa),
                                        static_cast<size_t>(totalBytes));

        IOLockLock(rt.lock);
        if (!isActive() || !rt.ubwcOptIn) {
            IOLockUnlock(rt.lock);
            completePrepared(prep, alias);
            return false;
        }
        slot = findSlotLocked(rt, surface, memory, totalBytes);
        if (slot >= 0) {
            completePrepared(prep, alias);
        } else {
            slot = pickVictimSlotLocked(rt);
            if (slot < 0) {
                if (rt.shownSlot >= 0) (void)revertToSplashLocked(rt, "ubwc_no_slot");
                IOLockUnlock(rt.lock);
                completePrepared(prep, alias);
                return false;
            }
            const uint32_t uSlot = static_cast<uint32_t>(slot);
            releaseSlotLocked(rt, uSlot);
            uint32_t mappedPages = 0u;
            const char *why = nullptr;
            if (!elden_dpu_smmu::mapSlotFromDescriptor(rt.smmu, uSlot, memory, totalBytes, &mappedPages, &why)) {
                if (rt.shownSlot >= 0) (void)revertToSplashLocked(rt, why ? why : "ubwc_map_failed");
                IOLockUnlock(rt.lock);
                completePrepared(prep, alias);
                return false;
            }
            surface->retain();
            memory->retain();
            SurfaceSlot &sl = rt.slots[uSlot];
            sl.surface       = surface;
            sl.memory        = memory;
            sl.cpuAlias      = alias;
            sl.aliasVa       = aliasVa;
            sl.frameBytes    = totalBytes;
            sl.mappedPages   = mappedPages;
            sl.lastUsed      = ++rt.lruClock;
            sl.pinCount      = 0u;
            sl.prepMode      = prep;
            sl.retirePending = false;
            sl.occupied      = true;
        }
    }

    const uint32_t flagsIova = elden_dpu_smmu::slotIova(static_cast<uint32_t>(slot));
    const uint32_t pixelIova = flagsIova + static_cast<uint32_t>(pixelOffset);
    programUbwcPipeRowsLocked(rt, flagsIova, flagsRowBytes);
    /* UBWC source-split pipes both point at the same compressed plane-0 base IOVA. */
    wrMdpGuarded(rt, kVig0Src0AddrOff, pixelIova);
    wrMdpGuarded(rt, kVig1Src0AddrOff, pixelIova);
    if (rowBytes != rt.curStride) {
        wrMdpGuarded(rt, kVig0YStride0Off, (rt.vig0OrigStrideReg & 0xFFFF0000u) | rowBytes);
        wrMdpGuarded(rt, kVig1YStride0Off, (rt.vig1OrigStrideReg & 0xFFFF0000u) | rowBytes);
    }

    uint32_t latchUs = 0u;
    const bool latched = flushAndWaitLatchLocked(rt, &latchUs);
    const uint32_t underrun = takeUnderruns(rt);
    uint32_t farLo = 0u, farHi = 0u, fsynr0 = 0u;
    const uint32_t smmuFault = elden_dpu_smmu::checkBankFault(rt.smmu, &farLo, &farHi, &fsynr0);
    if (!latched || underrun != 0u || smmuFault != 0u) {
        IOLog("\nELDEN_DPU_UBWC fault latched=%u latch_us=%u underrun=0x%x fsr=0x%08x\n",
              latched ? 1u : 0u, latchUs, underrun, smmuFault);
        emergencyRevertAndDisableLocked(rt, !latched ? "ubwc_latch_timeout" : (smmuFault ? "ubwc_smmu_fsr" : "ubwc_underrun"));
        IOLockUnlock(rt.lock);
        return false;
    }
    rt.curStride = rowBytes;
    const int32_t prevSlot = rt.shownSlot;
    rt.shownSlot = slot;
    if (prevSlot >= 0 && prevSlot != slot && rt.eagerRelease) {
        releaseSlotLocked(rt, static_cast<uint32_t>(prevSlot));
    }
    rt.flipsShown++;
    rt.ubwcFlipsShown++;
    if (rt.ubwcFlipsShown <= 4u || (rt.ubwcFlipsShown & 255u) == 0u) {
        IOLog("\nELDEN_DPU_UBWC flip=%llu slot=%d stride=%u fstride=%u fiova=0x%08x piova=0x%08x latch_us=%u\n",
              static_cast<unsigned long long>(rt.ubwcFlipsShown), slot, rowBytes, flagsRowBytes,
              flagsIova, pixelIova, latchUs);
    }
    IOLockUnlock(rt.lock);
    return true;
}

#endif // !ELDEN_DPU_DIRECT_HOST_TEST

} // namespace elden_dpu_direct

#ifndef ELDEN_DPU_DIRECT_HOST_TEST
extern "C" bool elden_dpu_try_direct_ubwc_scanout(OSObject *surface,
                                                  IOMemoryDescriptor *memory,
                                                  uint32_t width,
                                                  uint32_t height,
                                                  uint32_t rowBytes,
                                                  uint32_t flagsRowBytes,
                                                  uint64_t flagsBytes,
                                                  uint64_t pixelOffset,
                                                  uint64_t allocation) {
    return elden_dpu_direct::tryDirectUbwcScanout(
        surface, memory, width, height, rowBytes, flagsRowBytes, flagsBytes, pixelOffset, allocation);
}
#endif
