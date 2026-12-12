#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 47 Offline Patch Pack #30 — Phase L2b Stage 1:
// TB322FC (SM8750) Bonded Dual-DSI C-PHY 3-trio Panel Sleep & Stop-Scanout Prototype
//   - Strictly default OFF (`elden-dpu-panel-off=0`, +0 B boot-args).
//   - Mode =1: Dual-DSI LP FIFO DCS `0x28` (Display Off, 20ms) + `0x10` (Sleep In, 100ms)
//              keeping Video Mode timing running; wake via `0x11` (120ms >= 105ms) + `0x29` (40ms).
//   - Mode =2: Dual-DSI `0x28`/`0x10` + Master-First Bonded Handoff stop MDP CTL0/INTF1/INTF2
//              + stop DSI Video Mode (`saved_ctrl & ~0x7`); wake resets DSI hosts, enforces
//              `REG_DSI_CPHY_MODE_CTRL (+0x2d8)` BIT0=1, sends `0x11(120ms)`/`0x29(40ms)` in
//              CMD-only mode, switches to pure Video Mode (`(saved_ctrl & ~0x4) | 0x3`), and
//              performs full `CTL0` `pixelLatch` (SSPP + LM0/LM1 + CTL bit17 + DSC bit22)
//              before lighting AW99706 backlight (prevents Piano dark-wake YAVG 21.37 bug).
//
// Hard Redlines:
//   - Never maps or writes TLMM (GPIO 88 AW99706 HWEN, GPIO 98 Panel RESET), I2C, or SPI4 Touch.
//   - Never corrupts `REG_DSI_CPHY_MODE_CTRL (+0x2d8)` or hardcoded D-PHY lane masks (0x1f3/0x1f5/0x1f7).
//   - Refuses entry while DPU Direct Scanout is active (must revert to splash first).
//   - Any gate/timeout failure safely rolls back and latches `bootLatchedDisabled = true`.
//   - Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 new __mod_init_func, stack <= 512 B.

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_PANEL_SLEEP_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
extern "C" boolean_t ml_set_interrupts_enabled(boolean_t enable);
extern "C" volatile uint32_t elden_dpu_panel_scanout_stopped;
extern "C" volatile uint32_t elden_dpu_panel_sleep_in;
#endif

namespace elden_dpu_panel_sleep {

// -----------------------------------------------------------------------------
// Hardware physical bases & verified SM8750 DPU 12.0 / DSI 6G offsets
// -----------------------------------------------------------------------------
static constexpr uint64_t kGccPhys               = 0x00100000ull;
static constexpr uint32_t kGccDispAhb            = 0x27004u; // GCC_DISP_AHB_CBCR (read-only)

static constexpr uint64_t kDispCcPhys            = 0x0AF00000ull;
static constexpr uint32_t kCcMdssGdsc            = 0x9000u;  // DISP_CC_MDSS_CORE_GDSCR (read-only)
static constexpr uint32_t kCcAhb                 = 0x80b0u;  // DISP_CC_MDSS_AHB_CBCR (read-only)
static constexpr uint32_t kCcMdp                 = 0x8010u;  // DISP_CC_MDSS_MDP_CBCR (read-only)
static constexpr uint32_t kCbcrEnable            = 1u << 0;
static constexpr uint32_t kCbcrHwCtl             = 1u << 1;

static constexpr uint64_t kMdpPhys               = 0x0AE01000ull;
static constexpr uint32_t kMdpBytes              = 0x00093000u;

// MDP TOP0 interrupt clear (W1C underrun status bits latched during INTF stop/restart)
static constexpr uint32_t kTopIntrClear          = 0x00000018u;
static constexpr uint32_t kUnderrunBits          = (1u << 26) | (1u << 28); // INTF1 | INTF2 (0x14000000)

// MDP CTL0 (0x0AE01000 + 0x15000 = 0x0AE16000)
static constexpr uint32_t kCtl0Base              = 0x00015000u;
static constexpr uint32_t kCtlTop                = 0x014u;
static constexpr uint32_t kCtlFlush              = 0x018u;
static constexpr uint32_t kCtlStart              = 0x01cu;
static constexpr uint32_t kCtlSwReset            = 0x030u;
static constexpr uint32_t kCtlDscActive          = 0x0e8u;
static constexpr uint32_t kCtlIntfActive         = 0x0f4u;
static constexpr uint32_t kCtlFetchActive        = 0x0fcu;
static constexpr uint32_t kCtlDscFlush           = 0x104u;
static constexpr uint32_t kCtlIntfFlush          = 0x110u;
static constexpr uint32_t kCtlPipeActive         = 0x12cu;
static constexpr uint32_t kCtlLayerActive        = 0x130u;
static constexpr uint32_t kCtlIntfMaster         = 0x134u;

static constexpr uint32_t kCtlTopCmdModeBit      = 1u << 17;
static constexpr uint32_t kFlushCtlMask          = 1u << 17;
static constexpr uint32_t kFlushDscMask          = 1u << 22;
static constexpr uint32_t kFlushIntfMask         = 1u << 31;
static constexpr uint32_t kDsiIntfMaster         = 1u << 1;  // INTF1
static constexpr uint32_t kDsiIntfSlave          = 1u << 2;  // INTF2
static constexpr uint32_t kDsiIntfPair           = kDsiIntfMaster | kDsiIntfSlave; // 0x6

// MDP INTF1 / INTF2 (0x34000 + 0x1000 * idx)
static constexpr uint32_t kIntfBase              = 0x00034000u;
static constexpr uint32_t kIntfStride            = 0x00001000u;
static constexpr uint32_t kIntfEn                = 0x000u;
static constexpr uint32_t kIntfConfig            = 0x004u;
static constexpr uint32_t kIntfHsyncCtl          = 0x008u;
static constexpr uint32_t kIntfVsyncPeriod       = 0x00cu;
static constexpr uint32_t kIntfFrameCount        = 0x0acu;
static constexpr uint32_t kIntfLineCount         = 0x0b0u;
static constexpr uint32_t kIntfProgFetch         = 0x170u;
static constexpr uint32_t kIntfStatus            = 0x26cu;

static constexpr uint32_t kIntfStatusOn          = 1u << 0;
static constexpr uint32_t kIntfConfigProgFetch   = 1u << 31;

// DSI0 (Master) & DSI1 (Slave) 6G physical bases (4 KiB page each)
static constexpr uint64_t kDsiPhys[2]            = {0x0AE94000ull, 0x0AE96000ull};
static constexpr uint32_t kDsiPageBytes          = 0x00001000u;

// DSI 6G offsets (dsi.xml logical + 0x4 DSI_6G_REG_SHIFT)
static constexpr uint32_t kDsiCtrl               = 0x004u;
static constexpr uint32_t kDsiStatus0            = 0x008u;
static constexpr uint32_t kDsiFifoStatus         = 0x00cu;
static constexpr uint32_t kDsiCmdDmaCtrl         = 0x03cu;
static constexpr uint32_t kDsiDmaLength          = 0x04cu;
static constexpr uint32_t kDsiAckErr             = 0x068u;
static constexpr uint32_t kDsiTrigCtrl           = 0x084u;
static constexpr uint32_t kDsiTrigDma            = 0x090u;
static constexpr uint32_t kDsiIntrCtrl           = 0x110u;
static constexpr uint32_t kDsiSwReset            = 0x118u;
static constexpr uint32_t kDsiClkCtrl            = 0x11cu;
static constexpr uint32_t kDsiTpgCtrl            = 0x15cu;
static constexpr uint32_t kDsiTpgFifo            = 0x17cu;
static constexpr uint32_t kDsiShadowDb           = 0x1ecu;
static constexpr uint32_t kDsiCphyModeCtrl       = 0x2d8u; // BIT(0)=1 for C-PHY 3-trio
static constexpr uint32_t kDsiDmaCtrl1           = 0x390u;

static constexpr uint32_t kCtrlEnable            = 1u << 0;
static constexpr uint32_t kCtrlVideo             = 1u << 1;
static constexpr uint32_t kCtrlCommand           = 1u << 2;
static constexpr uint32_t kCtrlRun               = kCtrlEnable | kCtrlVideo | kCtrlCommand;

static constexpr uint32_t kStatusDmaBusy         = 1u << 1;
static constexpr uint32_t kStatusVideoBusy       = 1u << 3;
static constexpr uint32_t kIntDmaDone            = 1u << 0;
static constexpr uint32_t kIntEnables            = 0xa222aa02u;
static constexpr uint32_t kTpgFifo               = 0x00030006u;
static constexpr uint32_t kDmaBroadcast          = 1u << 31;
static constexpr uint32_t kDmaMaster             = 1u << 30;
static constexpr uint32_t kDmaFromBuffer         = 1u << 28;
static constexpr uint32_t kDmaLowPower           = 1u << 26;
static constexpr uint32_t kDmaCtrl1Bit           = 1u << 1;
static constexpr uint32_t kTrigDmaMask           = 7u;
static constexpr uint32_t kTrigDmaSw             = 4u;
static constexpr uint32_t kTrigBlockDmaInFrame   = 1u << 12;
static constexpr uint32_t kDsiResetClocks        = 0x23fu | (1u << 8) | (1u << 11) | (1u << 21);
static constexpr uint32_t kCphyModeEn            = 1u << 0;

// TB322FC CSOT/NT36536 Stock DT timing constants (1904x3040, vpw=4, vbp=330, vactive=3040)
static constexpr uint32_t kTb322fcVActiveEnd     = 3374u;
static constexpr uint32_t kDelayDisplayOffMs     = 20u;
static constexpr uint32_t kDelaySleepInMs        = 100u; // >= 70ms NT36536 spec
static constexpr uint32_t kDelaySleepOutMs       = 120u; // >= 105ms Stock DT 0x69
static constexpr uint32_t kDelayDisplayOnMs      = 40u;  // == 40ms Stock DT 0x28 (never 10ms!)

static constexpr uint32_t kDmaBusyTimeoutUs      = 20000u;
static constexpr uint32_t kDmaDoneTimeoutUs      = 50000u;
static constexpr uint32_t kEngineStopTimeoutUs   = 40000u;
static constexpr uint32_t kCtlResetTimeoutUs     = 2000u;
static constexpr uint32_t kPixelLatchTimeoutUs   = 60000u; // 3 frames at 60 Hz

// Allowed MIPI DCS short 0-param commands
static constexpr uint8_t  kDcsDisplayOff         = 0x28u;
static constexpr uint8_t  kDcsSleepIn            = 0x10u;
static constexpr uint8_t  kDcsSleepOut           = 0x11u;
static constexpr uint8_t  kDcsDisplayOn          = 0x29u;
static constexpr uint8_t  kDsiDcsShortWrite0     = 0x05u;

// Mode levels for `elden-dpu-panel-off` (default 0)
static constexpr uint32_t kModeOff               = 0u;
static constexpr uint32_t kModeDcsOnly           = 1u;
static constexpr uint32_t kModeStopScanout       = 2u;

// -----------------------------------------------------------------------------
// Pure-scalar helpers (host-testable, 0 FP/SIMD)
// -----------------------------------------------------------------------------
struct PipeBitMap {
    uint8_t activeBit;
    uint8_t flushBit;
};

static constexpr PipeBitMap kPipeMap[10] = {
    {16u,  0u}, // VIG0
    {17u,  1u}, // VIG1
    {18u,  2u}, // VIG2
    {19u, 18u}, // VIG3
    { 0u, 11u}, // DMA0
    { 1u, 12u}, // DMA1
    { 2u, 24u}, // DMA2
    { 3u, 25u}, // DMA3
    { 4u, 13u}, // DMA4
    { 5u, 14u}, // DMA5
};

static constexpr uint8_t kLmFlushBit[8] = {6u, 7u, 8u, 9u, 10u, 20u, 21u, 27u};

static inline uint64_t mdpReg(uint32_t off) {
    return kMdpPhys + off;
}

static inline uint64_t ctl0Reg(uint32_t off) {
    return kMdpPhys + kCtl0Base + off;
}

static inline uint64_t intfReg(unsigned idx, uint32_t off) {
    return kMdpPhys + kIntfBase + static_cast<uint64_t>(kIntfStride) * idx + off;
}

static inline uint64_t dsiReg(unsigned link, uint32_t off) {
    return kDsiPhys[link] + off;
}

static inline bool branchOn(uint32_t cbcr) {
    return cbcr != 0xffffffffu && ((cbcr >> 31) == 0u);
}

static inline bool branchHwGated(uint32_t cbcr) {
    return cbcr != 0xffffffffu &&
           (cbcr & (kCbcrEnable | kCbcrHwCtl)) == (kCbcrEnable | kCbcrHwCtl);
}

static inline bool gdscOn(uint32_t gdscr) {
    return gdscr != 0xffffffffu && (((gdscr >> 31) & 1u) != 0u);
}

static inline bool clocksOnline(uint32_t gccAhb, uint32_t gdsc,
                                uint32_t dispAhb, uint32_t mdp) {
    const bool gccOk = branchOn(gccAhb) || branchHwGated(gccAhb);
    return gccOk && gdscOn(gdsc) && branchOn(dispAhb) && branchOn(mdp);
}

static inline bool dcsCommandAllowed(uint8_t cmd) {
    return cmd == kDcsDisplayOff || cmd == kDcsSleepIn ||
           cmd == kDcsSleepOut   || cmd == kDcsDisplayOn;
}

struct DcsPacket {
    uint32_t words[2];
    uint32_t dmaBytes;
    uint32_t wordCount;
};

// MSM DSI 6G command DMA descriptor for 0-param DCS short write:
//   bit 31 = LAST, bits 23:16 = DT (0x05), bits 7:0 = DCS command
//   word[1] = 0 pad (FIFO consumes words in pairs).
static inline DcsPacket encodeDcsShort0(uint8_t cmd) {
    DcsPacket pk;
    pk.words[0] = 0x80000000u | (static_cast<uint32_t>(kDsiDcsShortWrite0) << 16) |
                  static_cast<uint32_t>(cmd);
    pk.words[1] = 0u;
    pk.dmaBytes = 4u;
    pk.wordCount = 2u;
    return pk;
}

// C-PHY 3-trio saved_ctrl bitwise transforms (never hardcode D-PHY 0x1f3/0x1f5/0x1f7)
static inline uint32_t cphyCtrlStop(uint32_t savedCtrl) {
    return savedCtrl & ~kCtrlRun;
}

static inline uint32_t cphyCtrlCmdOnly(uint32_t savedCtrl) {
    return (savedCtrl & ~kCtrlVideo) | (kCtrlEnable | kCtrlCommand);
}

static inline uint32_t cphyCtrlVideoOnly(uint32_t savedCtrl) {
    return (savedCtrl & ~kCtrlCommand) | (kCtrlEnable | kCtrlVideo);
}

// C-PHY mode bit guard: ensures BIT(0) stays set after DSI soft reset
static inline uint32_t cphyModeEnsure(uint32_t savedCphy) {
    return savedCphy | kCphyModeEn;
}

struct PixelLatchMask {
    uint32_t flush;
    uint32_t dscFlush;
    uint32_t pipes;
    uint32_t lms;
};

static inline PixelLatchMask computePixelLatch(uint32_t pipeAct, uint32_t fetchAct,
                                               uint32_t layerAct, uint32_t dscAct) {
    PixelLatchMask out = {0u, 0u, 0u, 0u};
    if (pipeAct == 0xffffffffu || fetchAct == 0xffffffffu ||
        layerAct == 0xffffffffu || dscAct == 0xffffffffu) {
        return out;
    }
    out.lms = layerAct & 0xffu;
    if (out.lms == 0u) {
        return out;
    }
    const uint32_t combinedAct = pipeAct | fetchAct;
    uint32_t flush = kFlushCtlMask;
    for (unsigned i = 0u; i < 10u; ++i) {
        if ((combinedAct >> kPipeMap[i].activeBit) & 1u) {
            out.pipes |= (1u << i);
            flush |= (1u << kPipeMap[i].flushBit);
        }
    }
    for (unsigned lm = 0u; lm < 8u; ++lm) {
        if ((out.lms >> lm) & 1u) {
            flush |= (1u << kLmFlushBit[lm]);
        }
    }
    out.dscFlush = dscAct & 0xffu;
    if (out.dscFlush != 0u) {
        flush |= kFlushDscMask;
    }
    out.flush = flush;
    return out;
}

// Strict MMIO write whitelist: forbids TLMM (GPIO 88/98), I2C, SPI4, GCC, DISPCC, SMMU, SSPP, LM.
static inline bool storeAllowed(uint64_t pa, uint32_t val) {
    if ((pa & 3ull) != 0ull) {
        return false;
    }
    // MDP TOP0 underrun W1C clear only (INTF1 | INTF2)
    if (pa == mdpReg(kTopIntrClear)) {
        return val != 0u && (val & ~kUnderrunBits) == 0u;
    }
    // CTL0 allowed registers
    if (pa == ctl0Reg(kCtlSwReset) || pa == ctl0Reg(kCtlStart)) {
        return val == 1u;
    }
    if (pa == ctl0Reg(kCtlIntfActive)) {
        return val == kDsiIntfPair || val == kDsiIntfSlave;
    }
    if (pa == ctl0Reg(kCtlIntfMaster)) {
        return val == kDsiIntfMaster || val == 0u;
    }
    if (pa == ctl0Reg(kCtlDscFlush)) {
        return val != 0u && val <= 0xffu;
    }
    if (pa == ctl0Reg(kCtlIntfFlush)) {
        return val == kDsiIntfPair;
    }
    if (pa == ctl0Reg(kCtlFlush)) {
        return val != 0u;
    }
    // INTF1 / INTF2 allowed registers
    for (unsigned i = 1u; i <= 2u; ++i) {
        if (pa == intfReg(i, kIntfEn)) {
            return val <= 1u;
        }
        if (pa == intfReg(i, kIntfConfig) || pa == intfReg(i, kIntfProgFetch)) {
            return true;
        }
    }
    // DSI0 / DSI1 allowed registers
    for (unsigned l = 0u; l < 2u; ++l) {
        if (pa == dsiReg(l, kDsiSwReset) || pa == dsiReg(l, kDsiTrigDma) ||
            pa == dsiReg(l, kDsiShadowDb)) {
            return val <= 1u;
        }
        if (pa == dsiReg(l, kDsiCphyModeCtrl)) {
            return (val & kCphyModeEn) != 0u; // Never permit clearing C-PHY BIT(0)!
        }
        if (pa == dsiReg(l, kDsiCtrl)       || pa == dsiReg(l, kDsiCmdDmaCtrl) ||
            pa == dsiReg(l, kDsiDmaLength)  || pa == dsiReg(l, kDsiIntrCtrl)   ||
            pa == dsiReg(l, kDsiClkCtrl)    || pa == dsiReg(l, kDsiTpgCtrl)    ||
            pa == dsiReg(l, kDsiTpgFifo)    || pa == dsiReg(l, kDsiDmaCtrl1)) {
            return true;
        }
    }
    return false;
}

// Explicit panel sleep finite state machine (pure scalar, host-testable)
enum PanelSleepPhase : uint8_t {
    kPhaseAwake      = 0u,
    kPhaseDcsAsleep  = 1u,
    kPhaseScanoutOff = 2u,
    kPhaseFallback   = 3u,
};

struct FsmState {
    uint8_t phase;
    uint8_t mode;
    bool    bootLatchedDisabled;
};

static inline bool fsmCanEnterSleep(const FsmState &s, bool directScanoutActive) {
    if (s.bootLatchedDisabled || s.mode == kModeOff) {
        return false;
    }
    if (s.phase != kPhaseAwake) {
        return false;
    }
    if (directScanoutActive) {
        return false;
    }
    return true;
}

static inline bool fsmNeedsWake(const FsmState &s) {
    return s.phase == kPhaseDcsAsleep || s.phase == kPhaseScanoutOff;
}

#ifndef ELDEN_DPU_PANEL_SLEEP_HOST_TEST

// -----------------------------------------------------------------------------
// Kernel MMIO state & runtime implementation (all POD zero-init => 0 __mod_init_func)
// -----------------------------------------------------------------------------
struct LinkSaved {
    uint32_t ctrl;
    uint32_t dma;
    uint32_t dma1;
    uint32_t length;
    uint32_t intr;
    uint32_t tpg;
    uint32_t trig;
    uint32_t clkCtrl;
    uint32_t cphy;
};

struct FetchSaved {
    uint32_t config[2];
    uint32_t start[2];
};

struct RuntimeState {
    bool                parsed;
    bool                mapped;
    bool                bootLatchedDisabled;
    uint8_t             phase;
    uint32_t            mode;
    uint32_t            sleepOkCount;
    uint32_t            wakeOkCount;
    uint32_t            fallbackCount;
    uint32_t            cphyRestoredCount;

    // Saved boot/pre-sleep hardware state
    uint32_t            ctlTop;
    uint32_t            ctlLayers;
    uint32_t            savedCtrl[2];
    uint32_t            savedClkCtrl[2];
    uint32_t            savedCphy[2];
    FetchSaved          savedFetch;

    // Read-only clock pages (GCC & DISPCC) — MMU forbids writes
    IOMemoryDescriptor *gccDesc;
    IOMemoryMap        *gccMap;
    IOMemoryDescriptor *dispCcDesc;
    IOMemoryMap        *dispCcMap;

    // Read-write MDP & DSI0/DSI1 pages — all writes gated by storeAllowed()
    IOMemoryDescriptor *mdpDesc;
    IOMemoryMap        *mdpMap;
    IOMemoryDescriptor *dsiDesc[2];
    IOMemoryMap        *dsiMap[2];

    const volatile uint8_t *gccBase;
    const volatile uint8_t *dispCcBase;
    volatile uint8_t       *mdpBase;
    volatile uint8_t       *dsiBase[2];
};

static RuntimeState gState = {};

static inline uint64_t nowUs() {
    uint64_t ns = 0u;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000ull;
}

static inline uint32_t rdRo(const volatile uint8_t *base, uint32_t off) {
    if (base == nullptr) {
        return 0xffffffffu;
    }
    return *reinterpret_cast<const volatile uint32_t *>(base + off);
}

static inline uint32_t rdPa(uint64_t pa) {
    if ((pa & 3ull) != 0ull) {
        return 0xffffffffu;
    }
    if (pa >= kMdpPhys && pa < kMdpPhys + kMdpBytes && gState.mdpBase != nullptr) {
        const uint32_t off = static_cast<uint32_t>(pa - kMdpPhys);
        return *reinterpret_cast<volatile uint32_t *>(gState.mdpBase + off);
    }
    for (unsigned l = 0u; l < 2u; ++l) {
        if (pa >= kDsiPhys[l] && pa < kDsiPhys[l] + kDsiPageBytes && gState.dsiBase[l] != nullptr) {
            const uint32_t off = static_cast<uint32_t>(pa - kDsiPhys[l]);
            return *reinterpret_cast<volatile uint32_t *>(gState.dsiBase[l] + off);
        }
    }
    return 0xffffffffu;
}

static inline bool wrPa(uint64_t pa, uint32_t val) {
    if (!storeAllowed(pa, val)) {
        return false;
    }
    if (pa >= kMdpPhys && pa < kMdpPhys + kMdpBytes && gState.mdpBase != nullptr) {
        const uint32_t off = static_cast<uint32_t>(pa - kMdpPhys);
        *reinterpret_cast<volatile uint32_t *>(gState.mdpBase + off) = val;
        __asm__ volatile("dsb sy" ::: "memory");
        return true;
    }
    for (unsigned l = 0u; l < 2u; ++l) {
        if (pa >= kDsiPhys[l] && pa < kDsiPhys[l] + kDsiPageBytes && gState.dsiBase[l] != nullptr) {
            const uint32_t off = static_cast<uint32_t>(pa - kDsiPhys[l]);
            *reinterpret_cast<volatile uint32_t *>(gState.dsiBase[l] + off) = val;
            __asm__ volatile("dsb sy" ::: "memory");
            return true;
        }
    }
    return false;
}

static void parseBootArgOnce() {
    if (gState.parsed) {
        return;
    }
    unsigned val = 0u;
    PE_parse_boot_argn("elden-dpu-panel-off", &val, sizeof(val));
    if (val > kModeStopScanout) {
        val = kModeStopScanout;
    }
    gState.mode = val;
    gState.parsed = true;
}

static inline bool isEnabled() {
    parseBootArgOnce();
    return gState.mode != kModeOff && !gState.bootLatchedDisabled;
}

static bool ensureMapped() {
    if (gState.mapped) {
        return true;
    }
    // Map GCC_DISP_AHB_CBCR page strictly read-only
    const uint64_t gccPage = (kGccPhys + kGccDispAhb) & ~0xfffull;
    gState.gccDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(gccPage), 4096u, kIODirectionIn);
    if (gState.gccDesc != nullptr) {
        gState.gccMap = gState.gccDesc->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
        if (gState.gccMap != nullptr) {
            gState.gccBase = reinterpret_cast<const volatile uint8_t *>(gState.gccMap->getVirtualAddress());
        }
    }
    // Map DISPCC 0x10000 (covers 0x8010..0x9000) strictly read-only
    gState.dispCcDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kDispCcPhys), 0x10000u, kIODirectionIn);
    if (gState.dispCcDesc != nullptr) {
        gState.dispCcMap = gState.dispCcDesc->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
        if (gState.dispCcMap != nullptr) {
            gState.dispCcBase = reinterpret_cast<const volatile uint8_t *>(gState.dispCcMap->getVirtualAddress());
        }
    }
    // Map MDP & DSI0/DSI1 read-write (all stores gated by storeAllowed)
    gState.mdpDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kMdpPhys), kMdpBytes, kIODirectionInOut);
    if (gState.mdpDesc != nullptr) {
        gState.mdpMap = gState.mdpDesc->map(kIOMapInhibitCache);
        if (gState.mdpMap != nullptr) {
            gState.mdpBase = reinterpret_cast<volatile uint8_t *>(gState.mdpMap->getVirtualAddress());
        }
    }
    for (unsigned l = 0u; l < 2u; ++l) {
        gState.dsiDesc[l] = IOMemoryDescriptor::withPhysicalAddress(
            static_cast<IOPhysicalAddress>(kDsiPhys[l]), kDsiPageBytes, kIODirectionInOut);
        if (gState.dsiDesc[l] != nullptr) {
            gState.dsiMap[l] = gState.dsiDesc[l]->map(kIOMapInhibitCache);
            if (gState.dsiMap[l] != nullptr) {
                gState.dsiBase[l] = reinterpret_cast<volatile uint8_t *>(gState.dsiMap[l]->getVirtualAddress());
            }
        }
    }
    if (gState.gccBase == nullptr || gState.dispCcBase == nullptr ||
        gState.mdpBase == nullptr || gState.dsiBase[0] == nullptr || gState.dsiBase[1] == nullptr) {
        return false;
    }
    gState.mapped = true;
    return true;
}

static bool checkClocksOnline() {
    const uint32_t gccOff = (kGccDispAhb & 0xfffu);
    const uint32_t gccAhb  = rdRo(gState.gccBase, gccOff);
    const uint32_t gdsc    = rdRo(gState.dispCcBase, kCcMdssGdsc);
    const uint32_t dispAhb = rdRo(gState.dispCcBase, kCcAhb);
    const uint32_t mdp     = rdRo(gState.dispCcBase, kCcMdp);
    return clocksOnline(gccAhb, gdsc, dispAhb, mdp);
}

static bool waitIntfVfpWindow(uint32_t timeoutUs) {
    const uint32_t ht = rdPa(intfReg(1u, kIntfHsyncCtl)) >> 16;
    const uint32_t vt = (ht != 0u) ? (rdPa(intfReg(1u, kIntfVsyncPeriod)) / ht) : 0u;
    if (vt <= kTb322fcVActiveEnd + 8u) {
        return false;
    }
    const uint32_t lo = kTb322fcVActiveEnd + 2u;
    const uint32_t hi = vt - 4u;
    const uint64_t t0 = nowUs();
    while (nowUs() - t0 < timeoutUs) {
        const uint32_t line = rdPa(intfReg(1u, kIntfLineCount));
        if (line >= lo && line <= hi) {
            return true;
        }
        IODelay(25u);
    }
    return false;
}

static void restoreDcsLink(unsigned l, const LinkSaved &k, bool clearFifo) {
    (void)wrPa(dsiReg(l, kDsiIntrCtrl), (k.intr & kIntEnables) | kIntDmaDone);
    (void)wrPa(dsiReg(l, kDsiTpgCtrl), 0u);
    if (clearFifo) {
        (void)wrPa(dsiReg(l, kDsiShadowDb), 1u);
        IODelay(1u);
        (void)wrPa(dsiReg(l, kDsiShadowDb), 0u);
    }
    (void)wrPa(dsiReg(l, kDsiCmdDmaCtrl), k.dma);
    (void)wrPa(dsiReg(l, kDsiDmaCtrl1), k.dma1);
    (void)wrPa(dsiReg(l, kDsiDmaLength), k.length);
    (void)wrPa(dsiReg(l, kDsiCtrl), k.ctrl);
}

// Send one 0-param DCS short write on both bonded DSI0 + DSI1 via LP command FIFO.
static bool sendBondedDcs(uint8_t cmd, bool commandOnly) {
    if (!dcsCommandAllowed(cmd)) {
        return false;
    }
    const DcsPacket pk = encodeDcsShort0(cmd);
    LinkSaved saved[2] = {};
    for (unsigned l = 0u; l < 2u; ++l) {
        saved[l].ctrl    = rdPa(dsiReg(l, kDsiCtrl));
        saved[l].dma     = rdPa(dsiReg(l, kDsiCmdDmaCtrl));
        saved[l].dma1    = rdPa(dsiReg(l, kDsiDmaCtrl1));
        saved[l].length  = rdPa(dsiReg(l, kDsiDmaLength));
        saved[l].intr    = rdPa(dsiReg(l, kDsiIntrCtrl));
        saved[l].tpg     = rdPa(dsiReg(l, kDsiTpgCtrl));
        saved[l].trig    = rdPa(dsiReg(l, kDsiTrigCtrl));
        saved[l].cphy    = rdPa(dsiReg(l, kDsiCphyModeCtrl));
        if ((saved[l].cphy & kCphyModeEn) == 0u) {
            return false;
        }
        if (commandOnly) {
            if ((saved[l].ctrl & kCtrlRun) != (kCtrlEnable | kCtrlCommand)) {
                return false;
            }
        } else {
            if ((saved[l].ctrl & (kCtrlEnable | kCtrlVideo)) != (kCtrlEnable | kCtrlVideo)) {
                return false;
            }
        }
        if (saved[l].tpg != 0u || (saved[l].trig & kTrigDmaMask) != kTrigDmaSw) {
            return false;
        }
    }

    const uint32_t busyMask = kStatusDmaBusy | (commandOnly ? kStatusVideoBusy : 0u);
    const uint64_t busyT0 = nowUs();
    for (unsigned l = 0u; l < 2u; ++l) {
        while ((rdPa(dsiReg(l, kDsiStatus0)) & busyMask) != 0u) {
            if (nowUs() - busyT0 >= kDmaBusyTimeoutUs) {
                return false;
            }
            IODelay(100u);
        }
    }

    for (unsigned l = 0u; l < 2u; ++l) {
        const LinkSaved &k = saved[l];
        const uint32_t dmaWord =
            (k.dma & ~(kDmaBroadcast | kDmaMaster | kDmaLowPower)) |
            kDmaFromBuffer | kDmaLowPower;
        if (!wrPa(dsiReg(l, kDsiIntrCtrl), (k.intr & kIntEnables) | kIntDmaDone) ||
            !wrPa(dsiReg(l, kDsiCtrl), k.ctrl | kCtrlCommand) ||
            !wrPa(dsiReg(l, kDsiTpgCtrl), kTpgFifo) ||
            !wrPa(dsiReg(l, kDsiTpgFifo), pk.words[0]) ||
            !wrPa(dsiReg(l, kDsiTpgFifo), pk.words[1]) ||
            !wrPa(dsiReg(l, kDsiCmdDmaCtrl), dmaWord) ||
            !wrPa(dsiReg(l, kDsiDmaCtrl1), k.dma1 & ~kDmaCtrl1Bit) ||
            !wrPa(dsiReg(l, kDsiDmaLength), pk.dmaBytes)) {
            return false;
        }
    }

    const bool blockInFrame =
        ((saved[0].trig & kTrigBlockDmaInFrame) != 0u) &&
        ((saved[1].trig & kTrigBlockDmaInFrame) != 0u);
    if (!commandOnly && !blockInFrame) {
        if (!waitIntfVfpWindow(kDmaDoneTimeoutUs)) {
            restoreDcsLink(0u, saved[0], true);
            restoreDcsLink(1u, saved[1], true);
            return false;
        }
    }

    const boolean_t irq = commandOnly ? TRUE : ml_set_interrupts_enabled(FALSE);
    const bool trigOk = wrPa(dsiReg(0u, kDsiTrigDma), 1u) &&
                        wrPa(dsiReg(1u, kDsiTrigDma), 1u);
    if (!commandOnly) {
        ml_set_interrupts_enabled(irq);
    }
    if (!trigOk) {
        return false;
    }

    bool done[2] = {false, false};
    const uint64_t t0 = nowUs();
    while (!(done[0] && done[1])) {
        for (unsigned l = 0u; l < 2u; ++l) {
            if (!done[l] && (rdPa(dsiReg(l, kDsiIntrCtrl)) & kIntDmaDone) != 0u) {
                done[l] = true;
            }
        }
        if (done[0] && done[1]) {
            break;
        }
        if (nowUs() - t0 >= kDmaDoneTimeoutUs) {
            break;
        }
        IOSleep(1u);
    }

    for (unsigned l = 0u; l < 2u; ++l) {
        if (done[l]) {
            restoreDcsLink(l, saved[l], true);
        }
    }
    return done[0] && done[1];
}

static bool waitCtlFlushClear(uint32_t mask, uint32_t timeoutUs) {
    const uint64_t t0 = nowUs();
    while ((rdPa(ctl0Reg(kCtlFlush)) & mask) != 0u) {
        if (nowUs() - t0 >= timeoutUs) {
            return false;
        }
        IOSleep(1u);
    }
    return true;
}

static bool timingQuiescent() {
    uint32_t f0[2] = {0u, 0u};
    uint32_t l0[2] = {0u, 0u};
    for (unsigned i = 1u; i <= 2u; ++i) {
        if ((rdPa(intfReg(i, kIntfStatus)) & kIntfStatusOn) != 0u) {
            return false;
        }
        f0[i - 1u] = rdPa(intfReg(i, kIntfFrameCount));
        l0[i - 1u] = rdPa(intfReg(i, kIntfLineCount));
        if (f0[i - 1u] == 0xffffffffu || l0[i - 1u] == 0xffffffffu) {
            return false;
        }
    }
    IODelay(100u);
    for (unsigned i = 1u; i <= 2u; ++i) {
        if ((rdPa(intfReg(i, kIntfStatus)) & kIntfStatusOn) != 0u ||
            rdPa(intfReg(i, kIntfFrameCount)) != f0[i - 1u] ||
            rdPa(intfReg(i, kIntfLineCount)) != l0[i - 1u]) {
            return false;
        }
    }
    return true;
}

static bool stopIntfEngine(unsigned idx) {
    if (!wrPa(intfReg(idx, kIntfEn), 0u)) {
        return false;
    }
    const uint64_t t0 = nowUs();
    while (nowUs() - t0 < kEngineStopTimeoutUs) {
        const uint32_t st = rdPa(intfReg(idx, kIntfStatus));
        const uint32_t slaveSt = (idx == 1u) ? rdPa(intfReg(2u, kIntfStatus)) : 0u;
        if (((st | slaveSt) & kIntfStatusOn) == 0u && rdPa(intfReg(idx, kIntfEn)) == 0u) {
            return true;
        }
        IOSleep(1u);
    }
    return false;
}

static bool resetCtl0() {
    if (rdPa(ctl0Reg(kCtlFlush)) != 0u ||
        (rdPa(ctl0Reg(kCtlSwReset)) & 1u) != 0u ||
        !timingQuiescent() ||
        !wrPa(ctl0Reg(kCtlSwReset), 1u)) {
        return false;
    }
    const uint64_t t0 = nowUs();
    while (nowUs() - t0 < kCtlResetTimeoutUs) {
        if ((rdPa(ctl0Reg(kCtlSwReset)) & 1u) == 0u) {
            return rdPa(ctl0Reg(kCtlTop)) == gState.ctlTop &&
                   (rdPa(ctl0Reg(kCtlLayerActive)) & 0xffu) == gState.ctlLayers;
        }
        IODelay(50u);
    }
    return false;
}

static bool programFetch(bool enable) {
    for (unsigned i = 0u; i < 2u; ++i) {
        if ((gState.savedFetch.config[i] & kIntfConfigProgFetch) == 0u) {
            continue;
        }
        const uint32_t cfg = enable
            ? gState.savedFetch.config[i]
            : (gState.savedFetch.config[i] & ~kIntfConfigProgFetch);
        if (enable && !wrPa(intfReg(i + 1u, kIntfProgFetch), gState.savedFetch.start[i])) {
            return false;
        }
        if (!wrPa(intfReg(i + 1u, kIntfConfig), cfg)) {
            return false;
        }
        if (rdPa(intfReg(i + 1u, kIntfConfig)) != cfg) {
            return false;
        }
    }
    return true;
}

static bool submitCtl0Route(uint32_t active, uint32_t master, const PixelLatchMask &pl) {
    const uint32_t flushWord = kFlushIntfMask | pl.flush;
    if (!wrPa(ctl0Reg(kCtlIntfActive), active) ||
        !wrPa(ctl0Reg(kCtlIntfMaster), master) ||
        rdPa(ctl0Reg(kCtlIntfActive)) != active ||
        rdPa(ctl0Reg(kCtlIntfMaster)) != master) {
        return false;
    }
    if (pl.dscFlush != 0u &&
        (!wrPa(ctl0Reg(kCtlDscFlush), pl.dscFlush) ||
         rdPa(ctl0Reg(kCtlDscFlush)) != pl.dscFlush)) {
        return false;
    }
    if (!wrPa(ctl0Reg(kCtlIntfFlush), kDsiIntfPair) ||
        !wrPa(ctl0Reg(kCtlFlush), flushWord) ||
        !wrPa(ctl0Reg(kCtlStart), 1u)) {
        return false;
    }
    const uint32_t waitMask = (pl.flush != 0u) ? kFlushIntfMask : 0xffffffffu;
    return waitCtlFlushClear(waitMask, kEngineStopTimeoutUs);
}

// Reset both stopped DSI hosts and strictly guard REG_DSI_CPHY_MODE_CTRL (+0x2d8) BIT(0)=1
static bool resetDsiHostsWithCphyGuard() {
    if (rdPa(intfReg(1u, kIntfEn)) != 0u || rdPa(intfReg(2u, kIntfEn)) != 0u || !timingQuiescent()) {
        return false;
    }
    bool ok = true;
    for (unsigned l = 0u; l < 2u; ++l) {
        ok &= wrPa(dsiReg(l, kDsiCtrl), cphyCtrlStop(gState.savedCtrl[l]));
    }
    for (unsigned l = 0u; l < 2u; ++l) {
        const uint32_t clks = gState.savedClkCtrl[l] | kDsiResetClocks;
        ok &= wrPa(dsiReg(l, kDsiClkCtrl), clks);
    }
    if (ok) {
        for (unsigned l = 0u; l < 2u; ++l) {
            ok &= wrPa(dsiReg(l, kDsiSwReset), 1u);
            IODelay(1u);
            ok &= wrPa(dsiReg(l, kDsiSwReset), 0u);
            ok &= (rdPa(dsiReg(l, kDsiSwReset)) == 0u);
            ok &= ((rdPa(dsiReg(l, kDsiStatus0)) & (kStatusDmaBusy | kStatusVideoBusy)) == 0u);
        }
    }
    for (unsigned l = 0u; l < 2u; ++l) {
        ok &= wrPa(dsiReg(l, kDsiClkCtrl), gState.savedClkCtrl[l]);
    }
    // C-PHY iron rule: read back REG_DSI_CPHY_MODE_CTRL (+0x2d8); restore BIT(0)=1 if cleared
    for (unsigned l = 0u; l < 2u; ++l) {
        const uint32_t cur = rdPa(dsiReg(l, kDsiCphyModeCtrl));
        if ((cur & kCphyModeEn) == 0u) {
            const uint32_t want = cphyModeEnsure(gState.savedCphy[l]);
            ok &= wrPa(dsiReg(l, kDsiCphyModeCtrl), want);
            ok &= ((rdPa(dsiReg(l, kDsiCphyModeCtrl)) & kCphyModeEn) != 0u);
            ++gState.cphyRestoredCount;
        }
    }
    return ok;
}

static bool setDsiHostsMode(bool commandOnly) {
    bool ok = true;
    for (unsigned l = 0u; l < 2u; ++l) {
        const uint32_t ctrl = commandOnly
            ? cphyCtrlCmdOnly(gState.savedCtrl[l])
            : cphyCtrlVideoOnly(gState.savedCtrl[l]);
        ok &= wrPa(dsiReg(l, kDsiCtrl), ctrl);
        ok &= (rdPa(dsiReg(l, kDsiCtrl)) == ctrl);
    }
    return ok;
}

static bool restartScanoutWithFullPixelLatch() {
    if (!resetCtl0()) {
        return false;
    }
    if (!programFetch(true)) {
        return false;
    }
    const PixelLatchMask pl = computePixelLatch(
        rdPa(ctl0Reg(kCtlPipeActive)),
        rdPa(ctl0Reg(kCtlFetchActive)),
        rdPa(ctl0Reg(kCtlLayerActive)),
        rdPa(ctl0Reg(kCtlDscActive)));
    if (pl.flush == 0u) {
        return false;
    }
    if (!submitCtl0Route(kDsiIntfPair, kDsiIntfMaster, pl)) {
        return false;
    }
    const boolean_t irq = ml_set_interrupts_enabled(FALSE);
    const bool enOk = wrPa(intfReg(1u, kIntfEn), 1u) && wrPa(intfReg(2u, kIntfEn), 1u);
    ml_set_interrupts_enabled(irq);
    if (!enOk) {
        return false;
    }
    // Wait for full pixelLatch (SSPP + LM0/LM1 + CTL bit17 + DSC bit22) to clear on frame start
    if (!waitCtlFlushClear(0xffffffffu, kPixelLatchTimeoutUs)) {
        return false;
    }
    const uint64_t t0 = nowUs();
    while (nowUs() - t0 < kEngineStopTimeoutUs) {
        if (((rdPa(intfReg(1u, kIntfStatus)) & kIntfStatusOn) != 0u) &&
            ((rdPa(intfReg(2u, kIntfStatus)) & kIntfStatusOn) != 0u)) {
            (void)wrPa(mdpReg(kTopIntrClear), kUnderrunBits);
            // Wait 1 full VSync after INTF1/INTF2 status ON + CTL flush clear,
            // then clear TOP_INTR_CLEAR underrun bits again for clean Direct Scanout handoff.
            IOSleep(18u);
            (void)wrPa(mdpReg(kTopIntrClear), kUnderrunBits);
            return true;
        }
        IOSleep(1u);
    }
    return false;
}

static void latchFallback(const char *reason) {
    __atomic_store_n(&elden_dpu_panel_scanout_stopped, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&elden_dpu_panel_sleep_in, 0u, __ATOMIC_RELEASE);
    gState.bootLatchedDisabled = true;
    gState.phase = kPhaseFallback;
    ++gState.fallbackCount;
    IOLog("\nELDEN_L2B_PANEL fallback=1 reason=%s mode=%u sleep_ok=%u wake_ok=%u cphy_fix=%u\n",
          reason, gState.mode, gState.sleepOkCount, gState.wakeOkCount, gState.cphyRestoredCount);
}

// -----------------------------------------------------------------------------
// Public hooks called from NativeLegacyDisplay.cpp
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void onDisplayOff(bool directScanoutActive) {
    parseBootArgOnce();
    if (gState.mode == kModeOff || gState.bootLatchedDisabled) {
        return;
    }
    if (gState.phase != kPhaseAwake) {
        return;
    }
    if (directScanoutActive) {
        IOLog("\nELDEN_L2B_PANEL off_skip reason=direct_scanout_active\n");
        return;
    }
    if (!ensureMapped() || !checkClocksOnline()) {
        latchFallback("clock_or_map_gate");
        return;
    }

    // Snapshot & validate live C-PHY + CTL0 bonded video topology
    gState.ctlTop    = rdPa(ctl0Reg(kCtlTop));
    gState.ctlLayers = rdPa(ctl0Reg(kCtlLayerActive)) & 0xffu;
    const uint32_t intfAct = rdPa(ctl0Reg(kCtlIntfActive));
    const uint32_t intfMst = rdPa(ctl0Reg(kCtlIntfMaster));
    if ((gState.ctlTop & kCtlTopCmdModeBit) != 0u ||
        gState.ctlLayers == 0u ||
        intfAct != kDsiIntfPair ||
        intfMst != kDsiIntfMaster) {
        latchFallback("topology_mismatch");
        return;
    }
    for (unsigned l = 0u; l < 2u; ++l) {
        gState.savedCtrl[l]    = rdPa(dsiReg(l, kDsiCtrl));
        gState.savedClkCtrl[l] = rdPa(dsiReg(l, kDsiClkCtrl));
        gState.savedCphy[l]    = rdPa(dsiReg(l, kDsiCphyModeCtrl));
        if ((gState.savedCphy[l] & kCphyModeEn) == 0u ||
            (gState.savedCtrl[l] & (kCtrlEnable | kCtrlVideo)) != (kCtrlEnable | kCtrlVideo)) {
            latchFallback("cphy_or_ctrl_gate");
            return;
        }
    }

    // Step 1: Dual-DSI LP FIFO DCS 0x28 (Display Off, 20ms) + 0x10 (Sleep In, 100ms)
    __atomic_store_n(&elden_dpu_panel_sleep_in, 1u, __ATOMIC_RELEASE);
    if (!sendBondedDcs(kDcsDisplayOff, false)) {
        __atomic_store_n(&elden_dpu_panel_sleep_in, 0u, __ATOMIC_RELEASE);
        latchFallback("dcs_28_fail");
        return;
    }
    IOSleep(kDelayDisplayOffMs);

    if (!sendBondedDcs(kDcsSleepIn, false)) {
        // Safe rollback: re-enable display immediately
        (void)sendBondedDcs(kDcsDisplayOn, false);
        IOSleep(kDelayDisplayOnMs);
        __atomic_store_n(&elden_dpu_panel_sleep_in, 0u, __ATOMIC_RELEASE);
        latchFallback("dcs_10_fail");
        return;
    }
    IOSleep(kDelaySleepInMs);

    if (gState.mode == kModeDcsOnly) {
        gState.phase = kPhaseDcsAsleep;
        ++gState.sleepOkCount;
        IOLog("\nELDEN_L2B_PANEL off=1 mode=1 dcs=28_10 scanout=keep count=%u\n",
              gState.sleepOkCount);
        return;
    }

    // Step 2 (mode=2): Master-First Bonded Handoff stop MDP CTL0 + INTF1/INTF2 + DSI Video
    for (unsigned i = 0u; i < 2u; ++i) {
        gState.savedFetch.config[i] = rdPa(intfReg(i + 1u, kIntfConfig));
        gState.savedFetch.start[i]  = rdPa(intfReg(i + 1u, kIntfProgFetch));
    }
    const PixelLatchMask emptyLatch = {0u, 0u, 0u, 0u};
    bool stoppedOk = waitCtlFlushClear(0xffffffffu, kEngineStopTimeoutUs) &&
                     stopIntfEngine(1u) &&
                     resetCtl0() &&
                     submitCtl0Route(kDsiIntfSlave, 0u, emptyLatch) &&
                     stopIntfEngine(2u) &&
                     timingQuiescent() &&
                     programFetch(false);
    if (stoppedOk) {
        for (unsigned l = 0u; l < 2u; ++l) {
            stoppedOk &= wrPa(dsiReg(l, kDsiCtrl), cphyCtrlStop(gState.savedCtrl[l]));
        }
    }
    if (!stoppedOk) {
        // Safe rollback before returning
        (void)setDsiHostsMode(false);
        (void)restartScanoutWithFullPixelLatch();
        (void)sendBondedDcs(kDcsSleepOut, false);
        IOSleep(kDelaySleepOutMs);
        (void)sendBondedDcs(kDcsDisplayOn, false);
        IOSleep(kDelayDisplayOnMs);
        __atomic_store_n(&elden_dpu_panel_scanout_stopped, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&elden_dpu_panel_sleep_in, 0u, __ATOMIC_RELEASE);
        latchFallback("stop_scanout_fail");
        return;
    }

    gState.phase = kPhaseScanoutOff;
    __atomic_store_n(&elden_dpu_panel_scanout_stopped, 1u, __ATOMIC_RELEASE);
    ++gState.sleepOkCount;
    IOLog("\nELDEN_L2B_PANEL off=1 mode=2 dcs=28_10 scanout=stopped cphy=0x%x/0x%x count=%u\n",
          gState.savedCphy[0], gState.savedCphy[1], gState.sleepOkCount);
}

static __attribute__((noinline)) void onDisplayOn() {
    parseBootArgOnce();
    if (gState.phase != kPhaseDcsAsleep && gState.phase != kPhaseScanoutOff) {
        return;
    }
    if (!ensureMapped() || !checkClocksOnline()) {
        latchFallback("wake_clock_gate");
        return;
    }

    if (gState.phase == kPhaseDcsAsleep) {
        const bool ok11 = sendBondedDcs(kDcsSleepOut, false);
        if (ok11) {
            IOSleep(kDelaySleepOutMs);
        }
        const bool ok29 = ok11 && sendBondedDcs(kDcsDisplayOn, false);
        if (ok29) {
            IOSleep(kDelayDisplayOnMs);
        }
        if (!ok29) {
            latchFallback("wake_dcs_only_fail");
            return;
        }
        gState.phase = kPhaseAwake;
        __atomic_store_n(&elden_dpu_panel_sleep_in, 0u, __ATOMIC_RELEASE);
        ++gState.wakeOkCount;
        IOLog("\nELDEN_L2B_PANEL on=1 mode=1 dcs=11_29 count=%u\n", gState.wakeOkCount);
        return;
    }

    // Mode=2 full wake: DSI reset + C-PHY guard -> CMD-only 0x11(120ms)/0x29(40ms) ->
    // pure Video Mode -> CTL0_SW_RESET + full pixelLatch -> lockstep INTF1/INTF2.
    __atomic_store_n(&elden_dpu_panel_scanout_stopped, 0u, __ATOMIC_RELEASE);
    if (!resetDsiHostsWithCphyGuard() || !setDsiHostsMode(true)) {
        (void)setDsiHostsMode(false);
        (void)restartScanoutWithFullPixelLatch();
        latchFallback("wake_dsi_cmd_fail");
        return;
    }
    const bool ok11 = sendBondedDcs(kDcsSleepOut, true);
    if (ok11) {
        IOSleep(kDelaySleepOutMs);
    }
    const bool ok29 = ok11 && sendBondedDcs(kDcsDisplayOn, true);
    if (ok29) {
        IOSleep(kDelayDisplayOnMs);
    }
    const bool vidOk = setDsiHostsMode(false);
    const bool scanOk = vidOk && restartScanoutWithFullPixelLatch();
    if (!ok29 || !scanOk) {
        latchFallback(!ok29 ? "wake_dcs_fail" : "wake_pixel_latch_fail");
        return;
    }
    gState.phase = kPhaseAwake;
    __atomic_store_n(&elden_dpu_panel_sleep_in, 0u, __ATOMIC_RELEASE);
    ++gState.wakeOkCount;
    IOLog("\nELDEN_L2B_PANEL on=1 mode=2 dcs=11_29 platch=1 cphy_fix=%u count=%u\n",
          gState.cphyRestoredCount, gState.wakeOkCount);
}

#endif // !ELDEN_DPU_PANEL_SLEEP_HOST_TEST

} // namespace elden_dpu_panel_sleep
