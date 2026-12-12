#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 47 Pack #27 — Phase L2b Stage 0 (L2b-0):
// Zero-write read-only survey probe for TB322FC SM8750 Bonded Dual-DSI C-PHY
// (DSI0 0x0AE94000 / DSI1 0x0AE96000) and MDP CTL0 (0x0AE16000) pixelLatch masks.
//
// Hard safety invariants:
//   - Strictly default OFF: gated by boot-arg `elden-dpu-cphy-probe=1`
//     (default 0 => 0 MMIO mappings, 0 reads, 0 writes, +0 B boot-args).
//   - 0 MMIO writes: every page mapped exclusively with `kIODirectionIn` +
//     `kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache`, accessed via
//     `const volatile uint32_t *` loads only.
//   - Clock-gated: verifies GCC_DISP_AHB_CBCR (on or HW-gated) + DISPCC
//     MDSS_GDSC / DISP_AHB_CBCR / MDP_CBCR before touching DSI0/DSI1/CTL0.
//   - Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 new __mod_init_func,
//     stack frame <= 512 B, 0 touches to forbidden files.

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_CPHY_PROBE_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#endif

namespace elden_dpu {
namespace cphy_probe {

// -----------------------------------------------------------------------------
// Verified SM8750 (TB322FC) MMIO physical bases & register offsets (read-only)
// Sources: tb322fc-linux-kernel dsi.xml (6G +4 shift), PianoDpu DpuHw.h/DpuSlices.h,
//          and Wave 47 Pack #25 audit (01-TB322FC-CPHY-DCS-STOP-SCANOUT-AUDIT.txt).
// -----------------------------------------------------------------------------
static constexpr uint64_t kGccPhys               = 0x00100000ull;
static constexpr uint32_t kGccDispAhb            = 0x27004u; // GCC_DISP_AHB_CBCR

static constexpr uint64_t kDispCcPhys            = 0x0AF00000ull;
static constexpr uint32_t kCcMdssGdsc            = 0x9000u;  // DISP_CC_MDSS_CORE_GDSCR
static constexpr uint32_t kCcAhb                 = 0x80b0u;  // DISP_CC_MDSS_AHB_CBCR
static constexpr uint32_t kCcMdp                 = 0x8010u;  // DISP_CC_MDSS_MDP_CBCR

static constexpr uint32_t kCbcrEnable            = 1u << 0;
static constexpr uint32_t kCbcrHwCtl             = 1u << 1;

// DSI0 (Master) and DSI1 (Slave) 6G Host physical bases (4 KiB page each)
static constexpr uint64_t kDsi0Phys              = 0x0AE94000ull;
static constexpr uint64_t kDsi1Phys              = 0x0AE96000ull;

// DSI 6G physical offsets (dsi.xml logical + 0x4 DSI_6G_REG_SHIFT)
static constexpr uint32_t kDsiCtrl               = 0x004u; // DSI_CTRL (saved_ctrl)
static constexpr uint32_t kDsiVideoModeCtrl      = 0x010u; // DSI_VIDEO_MODE_CTRL (VID_CFG0)
static constexpr uint32_t kDsiTrigCtrl           = 0x084u; // DSI_TRIG_CTRL
static constexpr uint32_t kDsiClkoutTimingCtrl   = 0x0c4u; // DSI_CLKOUT_TIMING_CTRL
static constexpr uint32_t kDsiTpgCtrl            = 0x15cu; // DSI_TEST_PATTERN_GEN_CTRL
static constexpr uint32_t kDsiCphyModeCtrl       = 0x2d8u; // REG_DSI_CPHY_MODE_CTRL (BIT0=CPHY)

// MDP CTL0 physical base (kMdpPhys 0x0AE01000 + kCtlBase 0x15000 = 0x0AE16000)
static constexpr uint64_t kMdpCtl0Phys           = 0x0AE16000ull;
static constexpr uint32_t kCtlMerge3dActive      = 0x0e4u; // CTL0_MERGE_3D_ACTIVE
static constexpr uint32_t kCtlDscActive          = 0x0e8u; // CTL0_DSC_ACTIVE
static constexpr uint32_t kCtlIntfActive         = 0x0f4u; // CTL0_INTF_ACTIVE
static constexpr uint32_t kCtlFetchActive        = 0x0fcu; // CTL0_FETCH_PIPE_ACTIVE
static constexpr uint32_t kCtlPipeActive         = 0x12cu; // CTL0_PIPE_ACTIVE
static constexpr uint32_t kCtlLayerActive        = 0x130u; // CTL0_LAYER_ACTIVE
static constexpr uint32_t kCtlIntfMaster         = 0x134u; // CTL0_INTF_MASTER

// CTL_FLUSH bits (SM8750 DPU 12.0; mirrors PianoDpu DpuHw.h / DpuSlices.h)
static constexpr uint32_t kCtlFlushMaskCtl       = 1u << 17;
static constexpr uint32_t kCtlFlushMaskDsc       = 1u << 22;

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

// -----------------------------------------------------------------------------
// Pure-scalar clock & mask derivation helpers (host-testable, 0 FP/SIMD)
// -----------------------------------------------------------------------------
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

// Derived C-PHY saved_ctrl masks (never hardcode D-PHY 0x1f3/0x1f5/0x1f7)
static inline uint32_t cphyCtrlStop(uint32_t savedCtrl) {
    return savedCtrl & ~0x7u;
}

static inline uint32_t cphyCtrlCmdOnly(uint32_t savedCtrl) {
    return (savedCtrl & ~0x2u) | 0x5u;
}

static inline uint32_t cphyCtrlVideoOnly(uint32_t savedCtrl) {
    return (savedCtrl & ~0x4u) | 0x3u;
}

struct PixelLatchMask {
    uint32_t flush;     // CTL_FLUSH bits (SSPP | LM | CTL bit17 | optional DSC bit22)
    uint32_t dscFlush;  // CTL_DSC_FLUSH
    uint32_t pipes;     // bitmask in kPipeMap order (0..9)
    uint32_t lms;       // CTL_LAYER_ACTIVE & 0xff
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
    uint32_t flush = kCtlFlushMaskCtl;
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
        flush |= kCtlFlushMaskDsc;
    }
    out.flush = flush;
    return out;
}

#ifndef ELDEN_DPU_CPHY_PROBE_HOST_TEST

// -----------------------------------------------------------------------------
// Single-page strictly read-only MMIO reader (kIODirectionIn + kIOMapReadOnly)
// Zero write methods; hardware MMU permissions forbid any store.
// -----------------------------------------------------------------------------
struct RoPage {
    uint64_t                pagePhys;
    IOMemoryDescriptor     *desc;
    IOMemoryMap            *map;
    const volatile uint8_t *base;
    uint32_t                loads;

    void init() {
        pagePhys = ~0ull;
        desc = nullptr;
        map = nullptr;
        base = nullptr;
        loads = 0u;
    }

    void close() {
        OSSafeReleaseNULL(map);
        OSSafeReleaseNULL(desc);
        base = nullptr;
        pagePhys = ~0ull;
    }

    uint32_t read32(uint64_t phys) {
        if ((phys & 3ull) != 0ull) {
            return 0u;
        }
        const uint64_t page = phys & ~0xfffull;
        const uint32_t off  = static_cast<uint32_t>(phys & 0xfffull);
        if (page != pagePhys || base == nullptr) {
            close();
            desc = IOMemoryDescriptor::withPhysicalAddress(
                static_cast<IOPhysicalAddress>(page),
                static_cast<IOByteCount>(4096u),
                kIODirectionIn);
            if (desc != nullptr) {
                map = desc->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
                if (map != nullptr && map->getVirtualAddress() != 0) {
                    base = reinterpret_cast<const volatile uint8_t *>(map->getVirtualAddress());
                    pagePhys = page;
                } else {
                    close();
                }
            }
        }
        if (base == nullptr) {
            return 0u;
        }
        ++loads;
        const volatile uint32_t *reg =
            reinterpret_cast<const volatile uint32_t *>(base + off);
        return *reg;
    }
};

// -----------------------------------------------------------------------------
// Entry point called from NativeLegacyDisplay::start()
// Default OFF: `elden-dpu-cphy-probe=0` returns immediately with 0 MMIO.
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void runStage0CphyProbeIfEnabled() {
    unsigned probeMode = 0u;
    PE_parse_boot_argn("elden-dpu-cphy-probe", &probeMode, sizeof(probeMode));
    if (probeMode == 0u) {
        return;
    }

    RoPage io;
    io.init();

    // Gate 0: Verify GCC + DISPCC clocks online before touching DSI0/DSI1/CTL0
    const uint32_t gccAhb  = io.read32(kGccPhys + kGccDispAhb);
    const uint32_t gdsc    = io.read32(kDispCcPhys + kCcMdssGdsc);
    const uint32_t dispAhb = io.read32(kDispCcPhys + kCcAhb);
    const uint32_t mdp     = io.read32(kDispCcPhys + kCcMdp);

    if (!clocksOnline(gccAhb, gdsc, dispAhb, mdp)) {
        const uint32_t loads = io.loads;
        io.close();
        IOLog("\nELDEN_L2B_PROBE clk=0 gcc_ahb=0x%x gdsc=0x%x disp_ahb=0x%x mdp=0x%x loads=%u wr=0\n",
              gccAhb, gdsc, dispAhb, mdp, loads);
        return;
    }

    // Read DSI0 (0x0AE94000) & DSI1 (0x0AE96000) C-PHY / Video / Trigger state
    const uint64_t dsiBases[2] = {kDsi0Phys, kDsi1Phys};
    uint32_t dsiCtrl[2]   = {0u, 0u};
    uint32_t dsiCphy[2]   = {0u, 0u};
    uint32_t dsiVid[2]    = {0u, 0u};
    uint32_t dsiClkout[2] = {0u, 0u};
    uint32_t dsiTrig[2]   = {0u, 0u};
    uint32_t dsiTpg[2]    = {0u, 0u};

    for (unsigned i = 0u; i < 2u; ++i) {
        const uint64_t b = dsiBases[i];
        dsiCtrl[i]   = io.read32(b + kDsiCtrl);
        dsiCphy[i]   = io.read32(b + kDsiCphyModeCtrl);
        dsiVid[i]    = io.read32(b + kDsiVideoModeCtrl);
        dsiClkout[i] = io.read32(b + kDsiClkoutTimingCtrl);
        dsiTrig[i]   = io.read32(b + kDsiTrigCtrl);
        dsiTpg[i]    = io.read32(b + kDsiTpgCtrl);
    }

    // Read MDP CTL0 (0x0AE16000) active & pixelLatch masks
    const uint32_t ctlMerge3dAct = io.read32(kMdpCtl0Phys + kCtlMerge3dActive);
    const uint32_t ctlDscAct     = io.read32(kMdpCtl0Phys + kCtlDscActive);
    const uint32_t ctlIntfAct    = io.read32(kMdpCtl0Phys + kCtlIntfActive);
    const uint32_t ctlFetchAct   = io.read32(kMdpCtl0Phys + kCtlFetchActive);
    const uint32_t ctlPipeAct    = io.read32(kMdpCtl0Phys + kCtlPipeActive);
    const uint32_t ctlLayerAct   = io.read32(kMdpCtl0Phys + kCtlLayerActive);
    const uint32_t ctlIntfMaster = io.read32(kMdpCtl0Phys + kCtlIntfMaster);

    const uint32_t loads = io.loads;
    io.close();

    const PixelLatchMask pl =
        computePixelLatch(ctlPipeAct, ctlFetchAct, ctlLayerAct, ctlDscAct);

    IOLog("\nELDEN_L2B_PROBE clk=1 dsi_ctrl=0x%x/0x%x cphy=0x%x/0x%x vid=0x%x/0x%x clkout=0x%x/0x%x trig=0x%x/0x%x tpg=0x%x/0x%x ctl0_act=0x%x/0x%x/0x%x m3d=0x%x dsc=0x%x intf=0x%x/0x%x platch=0x%x/0x%x loads=%u wr=0\n",
          dsiCtrl[0], dsiCtrl[1], dsiCphy[0], dsiCphy[1],
          dsiVid[0], dsiVid[1], dsiClkout[0], dsiClkout[1],
          dsiTrig[0], dsiTrig[1], dsiTpg[0], dsiTpg[1],
          ctlPipeAct, ctlFetchAct, ctlLayerAct,
          ctlMerge3dAct, ctlDscAct, ctlIntfAct, ctlIntfMaster,
          pl.flush, pl.dscFlush, loads);
}

#endif // !ELDEN_DPU_CPHY_PROBE_HOST_TEST

} // namespace cphy_probe
} // namespace elden_dpu
