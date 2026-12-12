#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 46 Phase DPU-1: 100% read-only SM8750 DPU 12.0 + APPS_SMMU boot survey
// for Lenovo Y700 Elden (TB322FC, 1904x3040 native portrait, splash 0xFC800000).
//
// Ported and trimmed from UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu
// DpuHw.h + DpuSurvey.h) with strict Y700-Elden safety invariants:
//   - Default-off: gated by boot-arg `elden-dpu=1` (default 0 => 0 MMIO, 0 overhead)
//   - 0 MMIO writes (every mapping uses kIOMapReadOnly + const volatile loads)
//   - 0 IRQ registration
//   - 0 DSI controller / C-PHY / TLMM / AW99706 / PMIC / SPMI / RPMh access
//   - Pure scalar ARM64 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func)
//   - Streaming noinline gate helpers: every stack frame << 512 B

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_SURVEY_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#endif

namespace elden_dpu {

// -----------------------------------------------------------------------------
// Verified SM8750 (sun / TB322FC) hardware constants (read-only subset)
// -----------------------------------------------------------------------------
static constexpr uint64_t kGccPhys          = 0x00100000ull;
static constexpr uint32_t kGccDispAhb       = 0x27004u; // 0x00127004 GCC_DISP_AHB_CBCR
static constexpr uint32_t kGccDispHfAxi     = 0x27008u; // 0x00127008 GCC_DISP_HF_AXI_CBCR

static constexpr uint64_t kDispCcPhys       = 0x0AF00000ull;
static constexpr uint32_t kCcMdssGdsc       = 0x9000u;
static constexpr uint32_t kCcAhb            = 0x80b0u; // DISP_CC_MDSS_AHB_CBCR
static constexpr uint32_t kCcNonGdscAhb     = 0xc004u;
static constexpr uint32_t kCcMdp            = 0x8010u; // DISP_CC_MDSS_MDP_CBCR
static constexpr uint32_t kCcVsync          = 0x8030u;
static constexpr uint32_t kCcPclk0          = 0x8004u;
static constexpr uint32_t kCcPclk1          = 0x8008u;
static constexpr uint32_t kCcByte0          = 0x8034u;
static constexpr uint32_t kCcByte1          = 0x803cu;
static constexpr uint32_t kCcEsc0           = 0x8044u;
static constexpr uint32_t kCcMdpRcg         = 0x8150u;

static constexpr uint64_t kMdssPhys         = 0x0AE00000ull;
static constexpr uint32_t kMdssHwVersion    = 0x00u;
static constexpr uint32_t kMdssIntrStatus   = 0x10u;

static constexpr uint64_t kMdpPhys          = 0x0AE01000ull;

static constexpr uint64_t kSmmuPhys         = 0x15000000ull;
static constexpr uint32_t kSmmuBytes        = 0x100000u;
static constexpr uint16_t kStreamDpu        = 0x800u;

// TB322FC UEFI GOP splash framebuffer (dts splash_region@fc800000, 1904x3040)
static constexpr uint64_t kSplashPhys       = 0xFC800000ull;
static constexpr uint32_t kSplashBytes      = 0x2B00000u;
static constexpr uint32_t kPanelWidth       = 1904u;
static constexpr uint32_t kPanelHeight      = 3040u;
static constexpr uint32_t kSplashStride     = 7616u; // 1904 * 4

// Clock branch helpers (SM8750: GCC_DISP_AHB_CBCR often reads 0x88000003)
static constexpr uint32_t kCbcrEnable       = 1u << 0;
static constexpr uint32_t kCbcrHwCtl        = 1u << 1;

static inline bool branchOn(uint32_t cbcr) {
    return (cbcr >> 31) == 0u;
}
static inline bool gdscOn(uint32_t gdscr) {
    return ((gdscr >> 31) & 1u) != 0u;
}
static inline bool branchHwGated(uint32_t cbcr) {
    return cbcr != 0xffffffffu &&
           (cbcr & (kCbcrEnable | kCbcrHwCtl)) == (kCbcrEnable | kCbcrHwCtl);
}

// -----------------------------------------------------------------------------
// SSPP table (SM8750 DPU 12.0: 4 VIG + 6 DMA)
// -----------------------------------------------------------------------------
struct PipeDesc {
    const char *name;
    uint32_t base;
    uint8_t  vig;
    uint8_t  id;
    uint8_t  flushBit;
    uint8_t  activeBit;
};

static constexpr PipeDesc kPipes[10] = {
    {"VIG0", 0x04000u, 1u, 0u,  0u, 16u},
    {"VIG1", 0x06000u, 1u, 1u,  1u, 17u},
    {"VIG2", 0x08000u, 1u, 2u,  2u, 18u},
    {"VIG3", 0x0a000u, 1u, 3u, 18u, 19u},
    {"DMA0", 0x24000u, 0u, 0u, 11u,  0u},
    {"DMA1", 0x26000u, 0u, 1u, 12u,  1u},
    {"DMA2", 0x28000u, 0u, 2u, 24u,  2u},
    {"DMA3", 0x2a000u, 0u, 3u, 25u,  3u},
    {"DMA4", 0x2c000u, 0u, 4u, 13u,  4u},
    {"DMA5", 0x2e000u, 0u, 5u, 14u,  5u},
};
static constexpr unsigned kPipeCount = 10u;

static constexpr uint32_t kSrcSize          = 0x00u;
static constexpr uint32_t kSrcXy            = 0x08u;
static constexpr uint32_t kOutSize          = 0x0cu;
static constexpr uint32_t kOutXy            = 0x10u;
static constexpr uint32_t kSrc0Addr         = 0x14u;
static constexpr uint32_t kSrc1Addr         = 0x18u;
static constexpr uint32_t kYStride0         = 0x24u;
static constexpr uint32_t kSrcFormat        = 0x30u;
static constexpr uint32_t kUnpack           = 0x34u;
static constexpr uint32_t kOpMode           = 0x38u;
static constexpr uint32_t kOutSizeRec1      = 0x160u;
static constexpr uint32_t kOutXyRec1        = 0x164u;
static constexpr uint32_t kSrcXyRec1        = 0x168u;
static constexpr uint32_t kSrcSizeRec1      = 0x16cu;
static constexpr uint32_t kMultirect        = 0x170u;
static constexpr uint32_t kSrcFormatRec1    = 0x174u;
static constexpr uint32_t kUnpackRec1       = 0x178u;

// CTL0..5
static constexpr uint32_t kCtlBase          = 0x15000u;
static constexpr uint32_t kCtlStride        = 0x1000u;
static constexpr unsigned kCtlCount         = 6u;
static constexpr uint32_t kCtlTop           = 0x014u;
static constexpr uint32_t kCtlFlush         = 0x018u;
static constexpr uint32_t kCtlMerge3dActive = 0x0e4u;
static constexpr uint32_t kCtlDscActive     = 0x0e8u;
static constexpr uint32_t kCtlIntfActive    = 0x0f4u;
static constexpr uint32_t kCtlFetchActive   = 0x0fcu;
static constexpr uint32_t kCtlPipeActive    = 0x12cu;
static constexpr uint32_t kCtlLayerActive   = 0x130u;
static constexpr uint32_t kCtlIntfMaster    = 0x134u;

// INTF1..2 (panel DSI INTFs; DP INTF0/INTF3 are intentionally not touched)
static constexpr uint32_t kIntfBase         = 0x34000u;
static constexpr uint32_t kIntfStride       = 0x1000u;
static constexpr uint32_t kIntfEn           = 0x000u;
static constexpr uint32_t kIntfHsyncCtl     = 0x008u;
static constexpr uint32_t kIntfVsyncPeriod  = 0x00cu;
static constexpr uint32_t kIntfVsyncWidth   = 0x014u;
static constexpr uint32_t kIntfDispVStart   = 0x01cu;
static constexpr uint32_t kIntfDispVEnd     = 0x024u;
static constexpr uint32_t kIntfDispHctl     = 0x03cu;
static constexpr uint32_t kIntfHsyncSkew    = 0x04cu;
static constexpr uint32_t kIntfConfig2      = 0x060u;
static constexpr uint32_t kIntfDataHctl     = 0x064u;
static constexpr uint32_t kIntfCountEn      = 0x0a8u;
static constexpr uint32_t kIntfFrameCount   = 0x0acu;
static constexpr uint32_t kIntfLineCount    = 0x0b0u;

// LM0..7 (DPU 12.0 blend stages live in LM, not CTL)
static constexpr uint32_t kLmBase           = 0x44000u;
static constexpr uint32_t kLmStride         = 0x1000u;
static constexpr unsigned kLmCount          = 8u;
static constexpr unsigned kLmStages         = 11u;
static constexpr uint32_t kLmOpMode         = 0x00u;
static constexpr uint32_t kLmOutSize        = 0x04u;
static constexpr uint32_t kLmBgSrcSel       = 0x14u;
static inline uint32_t lmStageOff(unsigned s) { return 0x40u + 0x30u * s; }
static constexpr uint32_t kLmBlendOp        = 0x0u;
static constexpr uint32_t kLmFgSrcSel       = 0x4u;
static constexpr uint32_t kLmConstAlpha     = 0x8u;

// DSPP0..3 PCC v6 (+0x1700, SDE input-grouped layout, signed 18-bit S3.15)
static constexpr uint32_t kDsppBase         = 0x54000u;
static constexpr uint32_t kDsppStride       = 0x2000u;
static constexpr unsigned kDsppCount        = 4u;
static constexpr uint32_t kPccOff           = 0x1700u;
static constexpr uint32_t kGcOff            = 0x17c0u;
static constexpr uint32_t kPccWordMask      = 0x3ffffu;
static constexpr uint32_t kPccCoef[3][3]    = {
    {0x10u, 0x1cu, 0x28u}, // R_out <- R_in, G_in, B_in
    {0x14u, 0x20u, 0x2cu}, // G_out <- R_in, G_in, B_in
    {0x18u, 0x24u, 0x30u}, // B_out <- R_in, G_in, B_in
};

// -----------------------------------------------------------------------------
// Pure-scalar decoders (0 FP/SIMD, zero heap)
// -----------------------------------------------------------------------------
struct FormatInfo {
    uint8_t  bpp;
    uint8_t  bits[4]; // G, B, R, A
    uint8_t  alpha;
    uint8_t  fetchType;
    uint8_t  frameFormat;
    uint8_t  unpackCount;
    uint8_t  solidFill;
    uint8_t  rot90;
    char     order[5];
};

static inline FormatInfo decodeFormat(uint32_t fmt, uint32_t unpack) {
    static constexpr uint8_t kColourBits[4] = {4u, 5u, 6u, 8u};
    static constexpr uint8_t kAlphaBits[4]  = {1u, 4u, 6u, 8u};
    static constexpr char    kNames[4]      = {'G', 'B', 'R', 'A'};
    FormatInfo f{};
    f.bits[0]     = kColourBits[fmt & 3u];
    f.bits[1]     = kColourBits[(fmt >> 2) & 3u];
    f.bits[2]     = kColourBits[(fmt >> 4) & 3u];
    f.bits[3]     = kAlphaBits[(fmt >> 6) & 3u];
    f.alpha       = static_cast<uint8_t>((fmt >> 8) & 1u);
    f.bpp         = static_cast<uint8_t>(((fmt >> 9) & 3u) + 1u);
    f.rot90       = static_cast<uint8_t>((fmt >> 11) & 1u);
    f.unpackCount = static_cast<uint8_t>(((fmt >> 12) & 3u) + 1u);
    f.fetchType   = static_cast<uint8_t>((fmt >> 19) & 3u);
    f.solidFill   = static_cast<uint8_t>((fmt >> 22) & 1u);
    f.frameFormat = static_cast<uint8_t>(fmt >> 30);
    for (unsigned i = 0u; i < 4u; ++i) {
        const unsigned e = (unpack >> (8u * i)) & 0xffu;
        f.order[i] = (i < f.unpackCount && e < 4u)
                         ? ((e == 3u && !f.alpha) ? 'X' : kNames[e])
                         : '-';
    }
    f.order[4] = '\0';
    return f;
}

static inline const char *frameFormatName(unsigned ff) {
    return ff == 0u ? "linear" : ff == 1u ? "tiled" : ff == 2u ? "UBWC" : "rsvd";
}

static inline bool flippableBgra(const FormatInfo &f) {
    return f.fetchType == 0u && f.frameFormat == 0u && f.bpp == 4u &&
           f.unpackCount == 4u && !f.rot90 && !f.solidFill &&
           f.bits[0] == 8u && f.bits[1] == 8u && f.bits[2] == 8u &&
           f.order[0] == 'B' && f.order[1] == 'G' && f.order[2] == 'R';
}

static inline bool inSplash(uint32_t addr) {
    return addr >= static_cast<uint32_t>(kSplashPhys) &&
           static_cast<uint64_t>(addr) < (kSplashPhys + kSplashBytes);
}

static inline unsigned pipeBitsFromActive(uint32_t active) {
    unsigned out = 0u;
    for (unsigned i = 0u; i < kPipeCount; ++i) {
        if ((active >> kPipes[i].activeBit) & 1u) {
            out |= (1u << i);
        }
    }
    return out;
}

static inline uint32_t flipFlushMask(unsigned pipeMask) {
    uint32_t m = 0u;
    for (unsigned i = 0u; i < kPipeCount; ++i) {
        if ((pipeMask >> i) & 1u) {
            m |= (1u << kPipes[i].flushBit);
        }
    }
    return m;
}

static inline int stagedPipeIndex(uint32_t sel, unsigned which, unsigned *rectOut) {
    const unsigned b = (sel >> (8u * which)) & 0xffu;
    const unsigned type = b >> 6;
    const unsigned id = b & 0xfu;
    if (rectOut) *rectOut = (b >> 4) & 3u;
    if (type > 1u) return -1;
    const uint8_t wantVig = (type == 1u) ? 1u : 0u;
    for (unsigned i = 0u; i < kPipeCount; ++i) {
        if (kPipes[i].vig == wantVig && kPipes[i].id == id) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

static inline int32_t pccSignedQ15(uint32_t raw) {
    const int32_t word = static_cast<int32_t>(raw & kPccWordMask);
    return (word & 0x20000) ? (word - 0x40000) : word;
}

static inline int pccMilli(uint32_t raw) {
    const int32_t v = pccSignedQ15(raw);
    return static_cast<int>((static_cast<int64_t>(v) * 1000 + (v >= 0 ? 16384 : -16384)) / 32768);
}

static inline bool smrCovers(uint32_t smr, uint16_t sid) {
    const uint32_t mask = (smr >> 16) & 0x7fffu;
    return (((smr ^ sid) & 0x7fffu) & ~mask) == 0u;
}

static inline const char *s2crTypeName(uint32_t s2cr) {
    const unsigned t = (s2cr >> 16) & 3u;
    return t == 0u ? "translate" : t == 1u ? "bypass" : t == 2u ? "fault" : "rsvd";
}

static inline const char *cbarTypeName(uint32_t cbar) {
    const unsigned t = (cbar >> 16) & 3u;
    return t == 0u ? "s2" : t == 1u ? "s1_s2byp" : t == 2u ? "s1_s2flt" : "s1_s2";
}

static inline unsigned tcrGranuleKiB(uint32_t tcr) {
    const unsigned tg = (tcr >> 14) & 3u;
    return tg == 0u ? 4u : tg == 1u ? 64u : tg == 2u ? 16u : 0u;
}

static inline uint64_t refreshMilliHz(uint32_t f0, uint32_t f1, uint64_t dtNs) {
    const uint32_t df = f1 - f0;
    if (dtNs == 0ull || df == 0u || df > 1000000u) return 0ull;
    return (static_cast<uint64_t>(df) * 1000000000000ull + (dtNs / 2ull)) / dtNs;
}

// Compact cross-gate summary passed between noinline helpers (64 B)
struct SurveySummary {
    bool     clocksOk;
    int      activeCtl;
    unsigned ctlCount;
    unsigned activeIntfMask;
    unsigned activeLmMask;
    unsigned activePipeMask;
    unsigned activeFetchMask;
    unsigned splashPipes;
    unsigned splashRects;
    unsigned stagedPipesAll;
    unsigned activeDsppMask;
    unsigned pccEnabledMask;
    unsigned pccConstZeroMask;
    uint32_t splashStride;
    bool     splashFlippable;
    bool     splashAlpha;
    bool     videoMode;
    uint32_t intfFrame0[2];
    uint64_t frameT0Ns;
    unsigned loads;
};

#ifndef ELDEN_DPU_SURVEY_HOST_TEST

// -----------------------------------------------------------------------------
// Single-page read-only MMIO window cache (32 B on stack, 0 MMIO writes)
// Every page is mapped with kIODirectionIn + kIOMapReadOnly | kIOMapInhibitCache
// so hardware page permissions forbid any store even at the MMU level.
// -----------------------------------------------------------------------------
struct RoPageReader {
    uint64_t                pagePhys;
    IOMemoryDescriptor     *desc;
    IOMemoryMap            *map;
    const volatile uint8_t *base;
    unsigned                loads;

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
        if ((phys & 3ull) != 0ull) return 0u;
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
                if (map != nullptr && map->getVirtualAddress() != 0 && map->getLength() >= 4096u) {
                    base = reinterpret_cast<const volatile uint8_t *>(map->getVirtualAddress());
                    pagePhys = page;
                } else {
                    close();
                }
            }
        }
        if (base == nullptr) return 0u;
        ++loads;
        const volatile uint32_t *reg =
            reinterpret_cast<const volatile uint32_t *>(base + off);
        return *reg;
    }
};

static inline uint64_t nowNs() {
    uint64_t ns = 0ull;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns;
}

// -----------------------------------------------------------------------------
// Gate 1: GCC_DISP_AHB_CBCR + DISPCC clock gate verification
// -----------------------------------------------------------------------------
static __attribute__((noinline)) bool probeGate1Clocks(RoPageReader &io, SurveySummary &sum) {
    const uint32_t gccAhb = io.read32(kGccPhys + kGccDispAhb);
    const uint32_t gccAxi = io.read32(kGccPhys + kGccDispHfAxi);
    const bool gccOk = branchOn(gccAhb) || branchHwGated(gccAhb);
    if (!gccOk) {
        IOLog("\nELDEN_DPU_SURVEY g1_clk gcc_ahb=0x%x gcc_axi=0x%x gate=FAIL_GCC\n",
              gccAhb, gccAxi);
        sum.clocksOk = false;
        return false;
    }

    const uint32_t gdsc       = io.read32(kDispCcPhys + kCcMdssGdsc);
    const uint32_t dispAhb    = io.read32(kDispCcPhys + kCcAhb);
    const uint32_t nonGdscAhb = io.read32(kDispCcPhys + kCcNonGdscAhb);
    const uint32_t mdp        = io.read32(kDispCcPhys + kCcMdp);
    const uint32_t vsync      = io.read32(kDispCcPhys + kCcVsync);
    const uint32_t pclk0      = io.read32(kDispCcPhys + kCcPclk0);
    const uint32_t pclk1      = io.read32(kDispCcPhys + kCcPclk1);
    const uint32_t byte0      = io.read32(kDispCcPhys + kCcByte0);
    const uint32_t byte1      = io.read32(kDispCcPhys + kCcByte1);
    const uint32_t esc0       = io.read32(kDispCcPhys + kCcEsc0);
    const uint32_t rcgCmd     = io.read32(kDispCcPhys + kCcMdpRcg);
    const uint32_t rcgCfg     = io.read32(kDispCcPhys + kCcMdpRcg + 4u);

    const bool dispOk = gdscOn(gdsc) && branchOn(dispAhb) && branchOn(mdp);
    IOLog("\nELDEN_DPU_SURVEY g1_clk gcc_ahb=0x%x gcc_axi=0x%x gdsc=0x%x disp_ahb=0x%x non_gdsc=0x%x mdp=0x%x vsync=0x%x pclk=0x%x/0x%x byte=0x%x/0x%x esc0=0x%x rcg=0x%x/0x%x gate=%s\n",
          gccAhb, gccAxi, gdsc, dispAhb, nonGdscAhb, mdp, vsync,
          pclk0, pclk1, byte0, byte1, esc0, rcgCmd, rcgCfg,
          dispOk ? "PASS" : "FAIL_DISPCC");
    sum.clocksOk = dispOk;
    return dispOk;
}

// -----------------------------------------------------------------------------
// Gate 2: Active CTL + INTF1/INTF2 + Video Mode status
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void probeGate2CtlIntf(RoPageReader &io, SurveySummary &sum) {
    const uint32_t mdssVer  = io.read32(kMdssPhys + kMdssHwVersion);
    const uint32_t mdssIntr = io.read32(kMdssPhys + kMdssIntrStatus);

    sum.activeCtl = -1;
    sum.ctlCount = 0u;
    for (unsigned c = 0u; c < kCtlCount; ++c) {
        const uint64_t b = kMdpPhys + kCtlBase + static_cast<uint64_t>(kCtlStride) * c;
        const uint32_t intfAct = io.read32(b + kCtlIntfActive);
        if ((intfAct & 0xfu) == 0u) continue;
        const uint32_t top      = io.read32(b + kCtlTop);
        const uint32_t flush    = io.read32(b + kCtlFlush);
        const uint32_t m3dAct   = io.read32(b + kCtlMerge3dActive);
        const uint32_t dscAct   = io.read32(b + kCtlDscActive);
        const uint32_t fetchAct = io.read32(b + kCtlFetchActive);
        const uint32_t pipeAct  = io.read32(b + kCtlPipeActive);
        const uint32_t layerAct = io.read32(b + kCtlLayerActive);
        const uint32_t master   = io.read32(b + kCtlIntfMaster);
        const bool video = ((top >> 17) & 1u) == 0u;
        const unsigned grp = top >> 28;
        const unsigned pBits = pipeBitsFromActive(pipeAct);
        const unsigned fBits = pipeBitsFromActive(fetchAct);

        IOLog("\nELDEN_DPU_SURVEY g2_ctl mdss_ver=0x%x mdss_intr=0x%x ctl=%u video=%u grp=%u intf=0x%x master=0x%x lm=0x%x pipes=0x%x fetch=0x%x dsc=0x%x m3d=0x%x flush=0x%x\n",
              mdssVer, mdssIntr, c, video ? 1u : 0u, grp, intfAct & 0xfu, master,
              layerAct & 0xffu, pBits, fBits, dscAct & 0xffu, m3dAct & 0x3fu, flush);

        if ((intfAct & 0x6u) != 0u) {
            ++sum.ctlCount;
            if (sum.activeCtl < 0) {
                sum.activeCtl       = static_cast<int>(c);
                sum.videoMode       = video;
                sum.activeIntfMask  = intfAct & 0xfu;
                sum.activeLmMask    = layerAct & 0xffu;
                sum.activePipeMask  = pBits;
                sum.activeFetchMask = fBits;
            }
        }
    }

    // First frame-counter sample before walking SSPP/LM/DSPP
    sum.frameT0Ns = nowNs();
    for (unsigned k = 0u; k < 2u; ++k) {
        const unsigned idx = k + 1u; // INTF1, INTF2
        const uint64_t b = kMdpPhys + kIntfBase + static_cast<uint64_t>(kIntfStride) * idx;
        sum.intfFrame0[k] = io.read32(b + kIntfFrameCount);
    }
}

static __attribute__((noinline)) void probeGate2IntfTiming(RoPageReader &io, SurveySummary &sum) {
    // Wait ~20 ms (>= 2 frames @ 120 Hz) for accurate read-only refresh check
    IOSleep(20u);
    const uint64_t t1Ns = nowNs();
    const uint64_t dtNs = (t1Ns > sum.frameT0Ns) ? (t1Ns - sum.frameT0Ns) : 0ull;

    for (unsigned k = 0u; k < 2u; ++k) {
        const unsigned idx = k + 1u; // INTF1, INTF2
        const uint64_t b = kMdpPhys + kIntfBase + static_cast<uint64_t>(kIntfStride) * idx;
        const uint32_t en       = io.read32(b + kIntfEn);
        const uint32_t hsyncCtl = io.read32(b + kIntfHsyncCtl);
        const uint32_t vper     = io.read32(b + kIntfVsyncPeriod);
        const uint32_t vwid     = io.read32(b + kIntfVsyncWidth);
        const uint32_t vstart   = io.read32(b + kIntfDispVStart);
        const uint32_t vend     = io.read32(b + kIntfDispVEnd);
        const uint32_t dhctl    = io.read32(b + kIntfDispHctl);
        const uint32_t skew     = io.read32(b + kIntfHsyncSkew);
        const uint32_t cfg2     = io.read32(b + kIntfConfig2);
        const uint32_t dataHctl = io.read32(b + kIntfDataHctl);
        const uint32_t cntEn    = io.read32(b + kIntfCountEn);
        const uint32_t fc1      = io.read32(b + kIntfFrameCount);
        const uint32_t lc1      = io.read32(b + kIntfLineCount);

        const unsigned htotal = hsyncCtl >> 16;
        const unsigned hsync  = hsyncCtl & 0xffffu;
        const unsigned hs     = dhctl & 0xffffu;
        const unsigned he     = dhctl >> 16;
        unsigned hbp = 0u, hact = 0u, hfp = 0u;
        unsigned vtotal = 0u, vsync = 0u, vbp = 0u, vact = 0u, vfp = 0u;
        unsigned exact = 0u;
        if (htotal != 0u) {
            hbp    = (hs >= hsync) ? (hs - hsync) : 0u;
            hact   = (he >= hs) ? (he - hs + 1u) : 0u;
            hfp    = (htotal > he + 1u) ? (htotal - he - 1u) : 0u;
            vtotal = vper / htotal;
            exact  = ((vper % htotal) == 0u) ? 1u : 0u;
            vsync  = vwid / htotal;
            const unsigned vs = (vstart >= skew) ? ((vstart - skew) / htotal) : 0u;
            const unsigned ve = (vend + 1u >= skew) ? ((vend + 1u - skew) / htotal) : 0u;
            vbp  = (vs >= vsync) ? (vs - vsync) : 0u;
            vact = (ve >= vs) ? (ve - vs) : 0u;
            vfp  = (vtotal >= ve) ? (vtotal - ve) : 0u;
        }
        const unsigned ds = dataHctl & 0xffffu;
        const unsigned de = dataHctl >> 16;
        const unsigned dataW = (dataHctl != 0u && de >= ds) ? (de - ds + 1u) : 0u;
        const uint64_t mhz = refreshMilliHz(sum.intfFrame0[k], fc1, dtNs);

        IOLog("\nELDEN_DPU_SURVEY g2_intf idx=%u en=%u cnt_en=0x%x h=%u/%u/%u/%u/%u v=%u/%u/%u/%u/%u exact=%u wide=%u comp=%u data_w=%u fc=%u->%u lc=%u mhz=%llu\n",
              idx, en & 1u, cntEn, htotal, hsync, hbp, hact, hfp,
              vtotal, vsync, vbp, vact, vfp, exact, cfg2 & 1u, (cfg2 >> 12) & 1u,
              dataW, sum.intfFrame0[k], fc1, lc1, (unsigned long long)mhz);
    }
}

// -----------------------------------------------------------------------------
// Gate 3: Active SSPP (VIG0..3 / DMA0..5) + 0xFC800000 split layout check
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void probeGate3Sspp(RoPageReader &io, SurveySummary &sum) {
    sum.splashPipes = 0u;
    sum.splashRects = 0u;
    sum.splashStride = 0u;
    sum.splashAlpha = false;
    bool allFlippable = true;

    for (unsigned i = 0u; i < kPipeCount; ++i) {
        const uint64_t b = kMdpPhys + kPipes[i].base;
        const uint32_t srcSize = io.read32(b + kSrcSize);
        const uint32_t addr0   = io.read32(b + kSrc0Addr);
        const bool activeInCtl = (((sum.activePipeMask | sum.activeFetchMask) >> i) & 1u) != 0u;
        if (!activeInCtl && srcSize == 0u && addr0 == 0u) continue;

        const uint32_t srcXy   = io.read32(b + kSrcXy);
        const uint32_t outSize = io.read32(b + kOutSize);
        const uint32_t outXy   = io.read32(b + kOutXy);
        const uint32_t addr1   = io.read32(b + kSrc1Addr);
        const uint32_t ystr0   = io.read32(b + kYStride0);
        const uint32_t fmt0    = io.read32(b + kSrcFormat);
        const uint32_t unp0    = io.read32(b + kUnpack);
        const uint32_t op0     = io.read32(b + kOpMode);
        const uint32_t mr      = io.read32(b + kMultirect);

        const FormatInfo fi0 = decodeFormat(fmt0, unp0);
        const uint32_t str0  = ystr0 & 0xffffu;
        const bool spl0      = inSplash(addr0);
        unsigned ox0 = 0u, oy0 = 0u;
        if (spl0 && str0 != 0u && fi0.bpp != 0u) {
            const uint32_t off = addr0 - static_cast<uint32_t>(kSplashPhys);
            ox0 = (off % str0) / fi0.bpp + (srcXy & 0xffffu);
            oy0 = (off / str0) + (srcXy >> 16);
            sum.splashPipes |= (1u << i);
            ++sum.splashRects;
            sum.splashStride = str0;
            sum.splashAlpha = sum.splashAlpha || (fi0.alpha != 0u);
            allFlippable = allFlippable && flippableBgra(fi0) && (str0 == kSplashStride);
        }

        IOLog("\nELDEN_DPU_SURVEY g3_sspp name=%s idx=%u ctl_act=%u src=%ux%u@%u,%u out=%ux%u@%u,%u ystride0=0x%x fmt=0x%x unp=0x%x op=0x%x ord=%s bpp=%u ff=%s rot90=%u alpha=%u addr0=0x%x splash=%u orig=%u,%u mr=0x%x\n",
              kPipes[i].name, i, activeInCtl ? 1u : 0u,
              srcSize & 0xffffu, srcSize >> 16, srcXy & 0xffffu, srcXy >> 16,
              outSize & 0xffffu, outSize >> 16, outXy & 0xffffu, outXy >> 16,
              ystr0, fmt0, unp0, op0, fi0.order, fi0.bpp, frameFormatName(fi0.frameFormat),
              fi0.rot90, fi0.alpha, addr0, spl0 ? 1u : 0u, ox0, oy0, mr);

        if ((mr & 1u) != 0u) {
            const uint32_t srcSize1 = io.read32(b + kSrcSizeRec1);
            const uint32_t srcXy1   = io.read32(b + kSrcXyRec1);
            const uint32_t outSize1 = io.read32(b + kOutSizeRec1);
            const uint32_t outXy1   = io.read32(b + kOutXyRec1);
            const uint32_t fmt1     = io.read32(b + kSrcFormatRec1);
            const uint32_t unp1     = io.read32(b + kUnpackRec1);
            const FormatInfo fi1    = decodeFormat(fmt1, unp1);
            const uint32_t str1     = ystr0 >> 16;
            const bool spl1         = inSplash(addr1);
            unsigned ox1 = 0u, oy1 = 0u;
            if (spl1 && str1 != 0u && fi1.bpp != 0u) {
                const uint32_t off = addr1 - static_cast<uint32_t>(kSplashPhys);
                ox1 = (off % str1) / fi1.bpp + (srcXy1 & 0xffffu);
                oy1 = (off / str1) + (srcXy1 >> 16);
                sum.splashPipes |= (1u << i);
                ++sum.splashRects;
                sum.splashStride = str1;
                sum.splashAlpha = sum.splashAlpha || (fi1.alpha != 0u);
                allFlippable = allFlippable && flippableBgra(fi1) && (str1 == kSplashStride);
            }
            IOLog("\nELDEN_DPU_SURVEY g3_sspp_r1 name=%s src=%ux%u@%u,%u out=%ux%u@%u,%u str1=%u fmt1=0x%x ord=%s ff=%s rot90=%u addr1=0x%x splash=%u orig=%u,%u\n",
                  kPipes[i].name,
                  srcSize1 & 0xffffu, srcSize1 >> 16, srcXy1 & 0xffffu, srcXy1 >> 16,
                  outSize1 & 0xffffu, outSize1 >> 16, outXy1 & 0xffffu, outXy1 >> 16,
                  str1, fmt1, fi1.order, frameFormatName(fi1.frameFormat), fi1.rot90,
                  addr1, spl1 ? 1u : 0u, ox1, oy1);
        }
    }

    sum.splashFlippable = (sum.splashRects > 0u) && allFlippable;
    IOLog("\nELDEN_DPU_SURVEY g3_splash pipes=0x%x rects=%u stride=%u expect=%u flippable=%u alpha=%u flush_mask=0x%x\n",
          sum.splashPipes, sum.splashRects, sum.splashStride, kSplashStride,
          sum.splashFlippable ? 1u : 0u, sum.splashAlpha ? 1u : 0u,
          flipFlushMask(sum.splashPipes));
}

// -----------------------------------------------------------------------------
// Gate 4: LM0..7 bindings + DSPP0..3 active mask
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void probeGate4LmDsppMask(RoPageReader &io, SurveySummary &sum) {
    sum.stagedPipesAll = 0u;
    for (unsigned l = 0u; l < kLmCount; ++l) {
        const uint64_t b = kMdpPhys + kLmBase + static_cast<uint64_t>(kLmStride) * l;
        const uint32_t outSize = io.read32(b + kLmOutSize);
        const bool inCtl = ((sum.activeLmMask >> l) & 1u) != 0u;
        if (!inCtl && outSize == 0u) continue;

        const uint32_t opMode  = io.read32(b + kLmOpMode);
        const uint32_t bgSel   = io.read32(b + kLmBgSrcSel);
        unsigned stagedPipes   = 0u;
        unsigned stagedCount   = 0u;
        int      firstStage    = -1;

        for (unsigned st = 0u; st < kLmStages; ++st) {
            const uint32_t off   = lmStageOff(st);
            const uint32_t fgSel = io.read32(b + off + kLmFgSrcSel);
            unsigned r0 = 0u, r1 = 0u;
            const int p0 = stagedPipeIndex(fgSel, 0u, &r0);
            const int p1 = stagedPipeIndex(fgSel, 1u, &r1);
            if (p0 < 0 && p1 < 0) continue;
            const uint32_t blendOp = io.read32(b + off + kLmBlendOp);
            const uint32_t alpha   = io.read32(b + off + kLmConstAlpha);
            if (p0 >= 0) { stagedPipes |= (1u << static_cast<unsigned>(p0)); ++stagedCount; }
            if (p1 >= 0) { stagedPipes |= (1u << static_cast<unsigned>(p1)); ++stagedCount; }
            if (firstStage < 0) firstStage = static_cast<int>(st);
            IOLog("\nELDEN_DPU_SURVEY g4_lm_st lm=%u st=%u sel=0x%x p0=%s(r%u) p1=%s(r%u) op=0x%x alpha=0x%x\n",
                  l, st, fgSel,
                  (p0 >= 0) ? kPipes[p0].name : "-", r0,
                  (p1 >= 0) ? kPipes[p1].name : "-", r1,
                  blendOp, alpha);
        }

        if (inCtl) sum.stagedPipesAll |= stagedPipes;
        IOLog("\nELDEN_DPU_SURVEY g4_lm idx=%u ctl=%u out=%ux%u right=%u bg_sel=0x%x staged_cnt=%u staged_pipes=0x%x first_st=%d\n",
              l, inCtl ? 1u : 0u, outSize & 0xffffu, outSize >> 16,
              (opMode >> 31) & 1u, bgSel, stagedCount, stagedPipes, firstStage);
    }

    sum.activeDsppMask = sum.activeLmMask & 0x0fu;
    const bool lmIn03  = (sum.activeLmMask != 0u) && ((sum.activeLmMask & ~0x0fu) == 0u);
    const bool stagedOk = (sum.splashPipes != 0u) && ((sum.splashPipes & ~sum.stagedPipesAll) == 0u);
    IOLog("\nELDEN_DPU_SURVEY g4_dspp_mask active_lm=0x%x dspp_mask=0x%x lm_in_0_3=%u staged_ok=%u\n",
          sum.activeLmMask, sum.activeDsppMask, lmIn03 ? 1u : 0u, stagedOk ? 1u : 0u);
}

// -----------------------------------------------------------------------------
// Gate 5: APPS_SMMU (0x15000000) SID 0x800..0x803 context bank + TTBR0/TCR/TCR2/SCTLR
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void probeGate5Smmu(RoPageReader &io) {
    const uint32_t scr0   = io.read32(kSmmuPhys + 0x00u);
    const uint32_t idr0   = io.read32(kSmmuPhys + 0x20u);
    const uint32_t idr1   = io.read32(kSmmuPhys + 0x24u);
    unsigned groups       = idr0 & 0xffu;
    if (groups > 128u) groups = 128u;
    const unsigned banks  = idr1 & 0xffu;
    const unsigned pages  = 1u << (((idr1 >> 28) & 7u) + 1u);

    const bool geomOk = ((idr1 >> 31) == 0u) && groups > 0u && banks > 0u &&
                        banks <= 128u && pages <= 128u &&
                        (static_cast<uint64_t>(pages + banks) * 4096ull <= kSmmuBytes);
    IOLog("\nELDEN_DPU_SURVEY g5_smmu_hdr scr0=0x%x idr0=0x%x idr1=0x%x groups=%u banks=%u pages=%u geom=%s\n",
          scr0, idr0, idr1, groups, banks, pages, geomOk ? "OK" : "UNSUPPORTED");
    if (!geomOk) return;

    unsigned matches = 0u;
    const char *route800 = "none";
    for (unsigned g = 0u; g < groups; ++g) {
        const uint32_t smr = io.read32(kSmmuPhys + 0x800u + 4u * g);
        if ((smr & 0x80000000u) == 0u) continue;
        bool hit = false;
        for (uint16_t sid = kStreamDpu; sid <= static_cast<uint16_t>(kStreamDpu + 3u); ++sid) {
            if (smrCovers(smr, sid)) hit = true;
        }
        if (!hit) continue;

        ++matches;
        const uint32_t s2cr = io.read32(kSmmuPhys + 0xc00u + 4u * g);
        const unsigned type = (s2cr >> 16) & 3u;
        const unsigned bank = s2cr & 0xffu;
        const bool covers800 = smrCovers(smr, kStreamDpu);

        uint32_t cbar = 0u, cba2r = 0u, sctlr = 0u, tcr2 = 0u, ttLo = 0u, ttHi = 0u, tcr = 0u, mair0 = 0u, fsr = 0u;
        if (type == 0u && bank < banks) {
            cbar  = io.read32(kSmmuPhys + 0x1000u + 4u * bank);
            cba2r = io.read32(kSmmuPhys + 0x1800u + 4u * bank);
            const uint64_t cb = kSmmuPhys + static_cast<uint64_t>(pages + bank) * 4096ull;
            sctlr = io.read32(cb + 0x00u);
            tcr2  = io.read32(cb + 0x10u);
            ttLo  = io.read32(cb + 0x20u);
            ttHi  = io.read32(cb + 0x24u);
            tcr   = io.read32(cb + 0x30u);
            mair0 = io.read32(cb + 0x38u);
            fsr   = io.read32(cb + 0x58u);
        }

        if (covers800 && route800[0] == 'n') {
            if (type == 1u) route800 = "bypass";
            else if (type != 0u) route800 = "fault";
            else if (((cbar >> 16) & 3u) != 1u) route800 = "other";
            else route800 = (sctlr & 1u) ? "bankOn" : "bankOff";
        }

        const uint64_t ttbr0 = ((static_cast<uint64_t>(ttHi & 0xffffu) << 32) | ttLo) & ~0xfffull;
        IOLog("\nELDEN_DPU_SURVEY g5_smmu_ent grp=%u smr=0x%x s2cr=0x%x(%s) bank=%u cbar=0x%x(%s) cba2r=0x%x va64=%u sctlr=0x%x m=%u tcr=0x%x t0sz=%u tg=%uK tcr2=0x%x sep=%u ttbr0=0x%llx mair0=0x%x fsr=0x%x\n",
              g, smr, s2cr, s2crTypeName(s2cr), bank, cbar, cbarTypeName(cbar),
              cba2r, cba2r & 1u, sctlr, sctlr & 1u, tcr, tcr & 0x3fu, tcrGranuleKiB(tcr),
              tcr2, (tcr2 >> 15) & 7u, (unsigned long long)ttbr0, mair0, fsr);
    }

    IOLog("\nELDEN_DPU_SURVEY g5_smmu_route sid800=%s matches=%u\n", route800, matches);
}

// -----------------------------------------------------------------------------
// Gate 6: UEFI boot DSPP0..3 PCC v6 enable + constants + 3x3 S3.15 matrix
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void probeGate6Pcc(RoPageReader &io, SurveySummary &sum) {
    sum.pccEnabledMask   = 0u;
    sum.pccConstZeroMask = 0u;

    for (unsigned d = 0u; d < kDsppCount; ++d) {
        const uint64_t b = kMdpPhys + kDsppBase + static_cast<uint64_t>(kDsppStride) * d;
        const uint32_t en = io.read32(b + kPccOff + 0x00u);
        const uint32_t c0 = io.read32(b + kPccOff + 0x04u);
        const uint32_t c1 = io.read32(b + kPccOff + 0x08u);
        const uint32_t c2 = io.read32(b + kPccOff + 0x0cu);
        const uint32_t gc = io.read32(b + kGcOff);

        int m[9];
        uint32_t diagRaw[3] = {0u, 0u, 0u};
        bool ident = true;
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned in = 0u; in < 3u; ++in) {
                const uint32_t raw = io.read32(b + kPccOff + kPccCoef[o][in]);
                const int val = pccMilli(raw);
                m[o * 3u + in] = val;
                if (o == in) diagRaw[o] = raw;
                if (val != ((o == in) ? 1000 : 0)) ident = false;
            }
        }

        const bool isAct = ((sum.activeDsppMask >> d) & 1u) != 0u;
        const bool isEn  = (en & 1u) != 0u;
        const bool cZero = (c0 == 0u && c1 == 0u && c2 == 0u);
        if (isEn)  sum.pccEnabledMask   |= (1u << d);
        if (cZero) sum.pccConstZeroMask |= (1u << d);

        IOLog("\nELDEN_DPU_SURVEY g6_pcc dspp=%u active=%u en=%u(0x%x) c=0x%x/0x%x/0x%x c_zero=%u id=%u gc_en=%u m=[%d,%d,%d;%d,%d,%d;%d,%d,%d] diag=0x%x/0x%x/0x%x\n",
              d, isAct ? 1u : 0u, isEn ? 1u : 0u, en, c0, c1, c2,
              cZero ? 1u : 0u, ident ? 1u : 0u, gc & 1u,
              m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], m[8],
              diagRaw[0], diagRaw[1], diagRaw[2]);
    }

    // Phase DPU-2 Night Shift readiness: active DSPP mask non-empty, all active
    // LMs in LM0..3, Video Mode active, and every bypassed active DSPP has 0 constants.
    const bool lm03Ok = (sum.activeLmMask != 0u) && ((sum.activeLmMask & ~0x0fu) == 0u);
    const bool constSafe = ((sum.activeDsppMask & ~sum.pccEnabledMask & ~sum.pccConstZeroMask) == 0u);
    const bool phase2Ready = sum.clocksOk && sum.videoMode && (sum.activeDsppMask != 0u) && lm03Ok && constSafe;

    IOLog("\nELDEN_DPU_SURVEY g6_pcc_gate dspp_mask=0x%x pcc_en=0x%x c_zero=0x%x phase2_ready=%u loads=%u\n",
          sum.activeDsppMask, sum.pccEnabledMask, sum.pccConstZeroMask,
          phase2Ready ? 1u : 0u, io.loads);
}

// -----------------------------------------------------------------------------
// Entry point called from NativeLegacyDisplay::start()
// Default-off: `elden-dpu=0` returns immediately with 0 MMIO, 0 allocations.
// -----------------------------------------------------------------------------
static __attribute__((noinline)) void runBootSurveyIfEnabled() {
    unsigned dpuMode = 0u;
    PE_parse_boot_argn("elden-dpu", &dpuMode, sizeof(dpuMode));
    if (dpuMode == 0u) {
        return;
    }

    IOLog("\nELDEN_DPU_SURVEY start mode=%u readonly=1 writes=0 irq=0 dsi=0 tlmm=0\n", dpuMode);
    RoPageReader io;
    io.init();
    SurveySummary sum{};
    sum.activeCtl = -1;

    if (probeGate1Clocks(io, sum)) {
        probeGate2CtlIntf(io, sum);
        probeGate3Sspp(io, sum);
        probeGate4LmDsppMask(io, sum);
        probeGate6Pcc(io, sum);
        probeGate2IntfTiming(io, sum);
    }

    // APPS_SMMU (0x15000000) sits in APPS domain (independent of DISPCC)
    probeGate5Smmu(io);

    sum.loads = io.loads;
    io.close();
    IOLog("\nELDEN_DPU_SURVEY done clocks=%u ctl=%d video=%u dspp_mask=0x%x splash_pipes=0x%x loads=%u\n",
          sum.clocksOk ? 1u : 0u, sum.activeCtl, sum.videoMode ? 1u : 0u,
          sum.activeDsppMask, sum.splashPipes, sum.loads);
}

#endif // !ELDEN_DPU_SURVEY_HOST_TEST

} // namespace elden_dpu
