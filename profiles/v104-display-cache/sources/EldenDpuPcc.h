#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 46 Phase DPU-2: SM8750 DPU 12.0 DSPP0..3 PCC v6 3x3 colour matrix engine
// for Lenovo Y700 Elden (TB322FC / SM8750, MDSS_HW_VERSION=0xc0000000,
// ctl=0, video=1, dspp_mask=0x3 [DSPP0+DSPP1], pcc_en=0x0, c_zero=0xf).
//
// Ported from UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu DpuHw.h + DpuPcc.h)
// with Y700-Elden strict kernel safety invariants:
//   - Pure scalar ARM64 integer math (-mgeneral-regs-only, 0 FP/SIMD)
//   - 0 __DATA,__mod_init_func (trivial POD types only, no runtime global ctors)
//   - Every function stack frame << 512 B (single-page RwPageIo, pass by const ref)
//   - Strict hardware Store Guard whitelist: ONLY DSPP0..3 PCC (+0x00..+0x30),
//     CTL0..5 CTL_DSPP_n_FLUSH (+0x13c+4n), and CTL0..5 CTL_FLUSH (+0x18).
//     Physically refuses SSPP, LM, SMMU, INTF, DSI/C-PHY, TLMM, AW99706, PMIC.
//   - SDE input-grouped coefficient offsets + 18-bit signed S3.15 two's complement
//     (0x8000 = +1.0, mask 0x3ffff), bypass constant terms (+0x04..+0x0c) cleared.

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_PCC_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <kern/clock.h>
#endif

namespace elden_dpu {
namespace pcc {

// -----------------------------------------------------------------------------
// Verified SM8750 (TB322FC) hardware register constants (DPU 12.0, PCC v6)
// -----------------------------------------------------------------------------
static constexpr uint64_t kGccPhys          = 0x00100000ull;
static constexpr uint32_t kGccDispAhb       = 0x27004u;
static constexpr uint32_t kGccDispHfAxi     = 0x27008u;

static constexpr uint64_t kDispCcPhys       = 0x0AF00000ull;
static constexpr uint32_t kCcMdssGdsc       = 0x9000u;
static constexpr uint32_t kCcAhb            = 0x80b0u;
static constexpr uint32_t kCcMdp            = 0x8010u;

static constexpr uint64_t kMdssPhys         = 0x0AE00000ull;
static constexpr uint32_t kMdssHwVersion    = 0x00u;
static constexpr uint32_t kExpectedMdssVer  = 0xc0000000u; // DPU 12.0

static constexpr uint64_t kMdpPhys          = 0x0AE01000ull;

// CTL0..5 at MDP + 0x15000 + 0x1000*n
static constexpr uint32_t kCtlBase          = 0x15000u;
static constexpr uint32_t kCtlStride        = 0x1000u;
static constexpr unsigned kCtlCount         = 6u;
static constexpr uint32_t kCtlTop           = 0x014u;
static constexpr uint32_t kCtlFlush         = 0x018u;
static constexpr uint32_t kCtlIntfActive    = 0x0f4u;
static constexpr uint32_t kCtlLayerActive   = 0x130u;
static constexpr uint32_t kCtlDspp0Flush    = 0x13cu;

static constexpr uint32_t kDsppFlushPcc     = 1u << 4;   // CTL_DSPP_n_FLUSH PCC bit
static constexpr uint32_t kFlushDspp        = 1u << 29;  // CTL_FLUSH DSPP master bit

// DSPP0..3 at MDP + 0x54000 + 0x2000*n, PCC v6 at +0x1700
static constexpr uint32_t kDsppBase         = 0x54000u;
static constexpr uint32_t kDsppStride       = 0x2000u;
static constexpr unsigned kDsppCount        = 4u;
static constexpr uint32_t kPccOff           = 0x1700u;

// Qualcomm SDE input-grouped layout: [output][input], R/G/B outputs within each input group.
static constexpr uint32_t kPccCoef[3][3] = {
    {0x10u, 0x1cu, 0x28u}, // R <- R, G, B
    {0x14u, 0x20u, 0x2cu}, // G <- R, G, B
    {0x18u, 0x24u, 0x30u}, // B <- R, G, B
};
static constexpr uint32_t kPccConst[3]      = {0x04u, 0x08u, 0x0cu};
static constexpr uint32_t kPccWordMask      = 0x3ffffu;  // 18-bit S3.15 two's complement
static constexpr uint32_t kPccOneWord       = 0x08000u;  // +1.0 in S3.15
static constexpr uint32_t kDefaultTimeoutUs = 60000u;    // 60 ms flush latch timeout

static constexpr uint32_t kCbcrEnable       = 1u << 0;
static constexpr uint32_t kCbcrHwCtl        = 1u << 1;

static inline bool clkBranchOn(uint32_t cbcr) {
    return (cbcr >> 31) == 0u;
}
static inline bool clkGdscOn(uint32_t gdscr) {
    return ((gdscr >> 31) & 1u) != 0u;
}
static inline bool clkBranchHwGated(uint32_t cbcr) {
    return cbcr != 0xffffffffu &&
           (cbcr & (kCbcrEnable | kCbcrHwCtl)) == (kCbcrEnable | kCbcrHwCtl);
}

static inline uint64_t pccReg(unsigned dspp, uint32_t off) {
    return kMdpPhys + kDsppBase + uint64_t(dspp) * kDsppStride + kPccOff + off;
}

static inline uint64_t ctlReg(unsigned ctl, uint32_t off) {
    return kMdpPhys + kCtlBase + uint64_t(ctl) * kCtlStride + off;
}

// -----------------------------------------------------------------------------
// Strict Store Guard Whitelist: physically blocks any write outside DSPP0..3
// PCC (+0x00..+0x30), CTL0..5 CTL_DSPP_n_FLUSH (+0x13c+4n), and CTL_FLUSH (+0x18).
// -----------------------------------------------------------------------------
static inline bool isAllowedWritePa(uint64_t pa) {
    if ((pa & 3ull) != 0ull) return false;

    // 1. DSPP0..3 PCC v6 (+0x00 enable, +0x04..+0x0c const, +0x10..+0x30 3x3 coef)
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        const uint64_t base = pccReg(d, 0u);
        if (pa >= base && pa <= base + 0x30ull) {
            return true;
        }
    }

    // 2. CTL0..5 CTL_FLUSH (+0x18) and CTL_DSPP_0..3_FLUSH (+0x13c..+0x148)
    for (unsigned c = 0u; c < kCtlCount; ++c) {
        const uint64_t cbase = ctlReg(c, 0u);
        if (pa == cbase + kCtlFlush) return true;
        if (pa >= cbase + kCtlDspp0Flush &&
            pa <= cbase + kCtlDspp0Flush + 4ull * (kDsppCount - 1u)) {
            return true;
        }
    }
    return false;
}

// -----------------------------------------------------------------------------
// Pure scalar Q16.16 fixed-point matrix math (0 FP / 0 SIMD)
// -----------------------------------------------------------------------------
static constexpr int32_t  kOne        = 1 << 16;         // Q16.16 1.0
static constexpr uint64_t kS3132Limit = 4ull << 32;      // +-4.0 hardware PCC range

struct Matrix {
    int32_t m[3][3]; // [output][input], Q16.16
};

static constexpr Matrix identity() {
    return Matrix{{{kOne, 0, 0}, {0, kOne, 0}, {0, 0, kOne}}};
}

static inline Matrix diagonal(int32_t r, int32_t g, int32_t b) {
    return Matrix{{{r, 0, 0}, {0, g, 0}, {0, 0, b}}};
}

static inline bool sameMatrix(const Matrix &a, const Matrix &b) {
    for (unsigned o = 0u; o < 3u; ++o) {
        for (unsigned i = 0u; i < 3u; ++i) {
            if (a.m[o][i] != b.m[o][i]) return false;
        }
    }
    return true;
}

static inline bool isIdentity(const Matrix &a) {
    return sameMatrix(a, identity());
}

static inline bool isDiagonal(const Matrix &a, int32_t slack = kOne / 256) {
    if (slack < 0) return false;
    for (unsigned o = 0u; o < 3u; ++o) {
        for (unsigned i = 0u; i < 3u; ++i) {
            if (o != i && (a.m[o][i] > slack || a.m[o][i] < -slack)) return false;
        }
    }
    return true;
}

static inline int32_t toMilli(int32_t q16) {
    return int32_t((int64_t(q16) * 1000 + (q16 >= 0 ? kOne / 2 : -kOne / 2)) / kOne);
}

static inline int32_t fromMilli(int32_t m) {
    return int32_t((int64_t(m) * kOne + (m >= 0 ? 500 : -500)) / 1000);
}

static inline int32_t pccSignedQ15(uint32_t raw) {
    const int32_t word = int32_t(raw & kPccWordMask);
    return (word & 0x20000) ? (word - 0x40000) : word;
}

// Decode 9x 64-bit S31.32 row-major [output][input] matrix (1.0 = 1ULL << 32).
struct Decoded {
    bool ok;
    const char *why;
    Matrix m;
    unsigned negativeTwos;
    unsigned negativeSignMagnitude;
};

static inline Decoded decodeS3132(const uint64_t raw[9], bool acceptSignMagnitude) {
    Decoded d = {false, "", {{{0, 0, 0}, {0, 0, 0}, {0, 0, 0}}}, 0u, 0u};
    if (!raw) {
        d.why = "null matrix";
        return d;
    }
    for (unsigned k = 0u; k < 9u; ++k) {
        const uint64_t v = raw[k];
        uint64_t magnitude = 0ull;
        bool negative = false;
        if ((v >> 63) == 0ull) {
            magnitude = v;
        } else if ((~v + 1ull) <= kS3132Limit) {
            magnitude = ~v + 1ull;
            negative = true;
            ++d.negativeTwos;
        } else if (acceptSignMagnitude && (v & ~(1ull << 63)) <= kS3132Limit) {
            magnitude = v & ~(1ull << 63);
            negative = true;
            ++d.negativeSignMagnitude;
        } else {
            d.why = "neg_out_of_range";
            return d;
        }
        if (magnitude > kS3132Limit) {
            d.why = "pos_out_of_range";
            return d;
        }
        const int32_t q16 = int32_t((magnitude + 0x8000ull) >> 16);
        d.m.m[k / 3u][k % 3u] = negative ? -q16 : q16;
    }
    d.ok = true;
    d.why = "ok";
    return d;
}

// Overflow-safe Q16.16 matrix product a * b (b applied first), rounded & clamped.
static inline Matrix multiply(const Matrix &a, const Matrix &b, int32_t limit = 8 * kOne) {
    Matrix r = {{{0, 0, 0}, {0, 0, 0}, {0, 0, 0}}};
    if (limit <= 0) return r;
    for (unsigned o = 0u; o < 3u; ++o) {
        for (unsigned i = 0u; i < 3u; ++i) {
            int64_t whole = 0, fraction = 0;
            for (unsigned k = 0u; k < 3u; ++k) {
                const int64_t product = int64_t(a.m[o][k]) * int64_t(b.m[k][i]);
                const int64_t rem = product % kOne;
                whole += product / kOne - (rem < 0 ? 1 : 0);
                fraction += rem < 0 ? (rem + kOne) : rem;
            }
            whole += fraction / kOne;
            int64_t s = whole + (fraction % kOne + kOne / 2 - (whole < 0 ? 1 : 0)) / kOne;
            if (s > limit) s = limit;
            if (s < -limit) s = -limit;
            r.m[o][i] = int32_t(s);
        }
    }
    return r;
}

// x^(1/2.2) for x = i/256 in Q16.16 (exact precomputed table, 0 FP at runtime).
static constexpr uint32_t kEncode[257] = {
    0, 5270, 7222, 8684, 9897, 10953, 11900, 12763, 13562, 14308, 15010, 15674,
    16307, 16911, 17490, 18047, 18585, 19104, 19607, 20094, 20569, 21030, 21479, 21918,
    22346, 22764, 23174, 23575, 23968, 24353, 24731, 25103, 25467, 25826, 26179, 26526,
    26868, 27205, 27537, 27864, 28186, 28504, 28818, 29128, 29434, 29736, 30035, 30330,
    30621, 30910, 31195, 31477, 31756, 32032, 32306, 32576, 32844, 33109, 33372, 33632,
    33890, 34146, 34399, 34650, 34899, 35146, 35391, 35634, 35874, 36113, 36350, 36585,
    36819, 37050, 37280, 37508, 37735, 37960, 38183, 38405, 38625, 38844, 39061, 39277,
    39491, 39704, 39916, 40126, 40335, 40543, 40749, 40954, 41158, 41361, 41563, 41763,
    41962, 42160, 42357, 42553, 42748, 42942, 43135, 43326, 43517, 43707, 43895, 44083,
    44270, 44456, 44641, 44825, 45008, 45190, 45371, 45552, 45731, 45910, 46088, 46265,
    46442, 46617, 46792, 46966, 47139, 47311, 47483, 47654, 47824, 47994, 48162, 48331,
    48498, 48665, 48831, 48996, 49160, 49324, 49488, 49650, 49812, 49974, 50135, 50295,
    50454, 50613, 50772, 50930, 51087, 51243, 51399, 51555, 51710, 51864, 52018, 52171,
    52324, 52476, 52628, 52779, 52930, 53080, 53229, 53378, 53527, 53675, 53823, 53970,
    54116, 54263, 54408, 54554, 54698, 54843, 54987, 55130, 55273, 55416, 55558, 55699,
    55840, 55981, 56122, 56262, 56401, 56540, 56679, 56817, 56955, 57093, 57230, 57367,
    57503, 57639, 57774, 57910, 58044, 58179, 58313, 58447, 58580, 58713, 58845, 58978,
    59110, 59241, 59372, 59503, 59634, 59764, 59893, 60023, 60152, 60281, 60409, 60538,
    60665, 60793, 60920, 61047, 61173, 61300, 61426, 61551, 61677, 61802, 61926, 62051,
    62175, 62299, 62422, 62545, 62668, 62791, 62913, 63035, 63157, 63279, 63400, 63521,
    63641, 63762, 63882, 64002, 64121, 64241, 64360, 64478, 64597, 64715, 64833, 64951,
    65069, 65186, 65303, 65420, 65536,
};

static inline int32_t encodeGain(int32_t d) {
    if (d <= 0) return 0;
    if (d >= kOne) return d;
    const uint32_t i = uint32_t(d) >> 8;
    const uint32_t f = uint32_t(d) & 0xffu;
    return int32_t(kEncode[i] + ((kEncode[i + 1u] - kEncode[i]) * f + 128u) / 256u);
}

static inline Matrix encodeDiagonal(const Matrix &linear, bool *approximate) {
    if (approximate) *approximate = false;
    if (!isDiagonal(linear)) {
        if (approximate) *approximate = !isIdentity(linear);
        return linear;
    }
    return diagonal(encodeGain(linear.m[0][0]),
                    encodeGain(linear.m[1][1]),
                    encodeGain(linear.m[2][2]));
}

// Q16.16 -> 18-bit signed S3.15 two's complement (0x8000 = +1.0, mask 0x3ffff).
struct Words {
    uint32_t w[3][3];
    uint16_t clampedNegative;
    uint16_t saturated;
};

static inline Words pccWords(const Matrix &m, bool allowNegative) {
    Words r = {{{0u, 0u, 0u}, {0u, 0u, 0u}, {0u, 0u, 0u}}, 0u, 0u};
    for (unsigned o = 0u; o < 3u; ++o) {
        for (unsigned i = 0u; i < 3u; ++i) {
            int64_t q = m.m[o][i];
            if (q < 0 && !allowNegative) {
                q = 0;
                ++r.clampedNegative;
            }
            int64_t v = (q >= 0) ? ((q + 1) / 2) : -((-q + 1) / 2);
            if (v > 0x1ffff) {
                v = 0x1ffff;
                ++r.saturated;
            }
            if (v < -0x20000) {
                v = -0x20000;
                ++r.saturated;
            }
            r.w[o][i] = uint32_t(v) & kPccWordMask;
        }
    }
    return r;
}

struct Program {
    Words words;
    uint8_t enabled;
    uint8_t clearConstants; // clear +0x04..+0x0c when enabling from bypass
    uint8_t pad[2];
};

struct LivePath {
    uint8_t  ok;
    int8_t   ctl;        // active CTL index (0 on TB322FC)
    uint8_t  videoMode;  // 1 on TB322FC Video Mode
    uint8_t  dspps;      // active DSPP bitmask (0x3 on TB322FC: DSPP0+DSPP1)
    uint32_t mdssVer;
    const char *why;
};

struct ApplyResult {
    uint8_t  ok;
    uint8_t  dspps;
    uint8_t  mismatchDspp;
    uint8_t  mismatchOff;
    uint16_t stores;
    uint16_t refused;
    int32_t  latchUs;
    uint32_t expectedWord;
    uint32_t actualWord;
    uint32_t enable[kDsppCount];
    uint32_t diagReadback[kDsppCount][3];
    const char *why;
};

// -----------------------------------------------------------------------------
// Kernel single-page guarded MMIO helper (~40 B stack, 0 persistent mappings)
// -----------------------------------------------------------------------------
#ifndef ELDEN_DPU_PCC_HOST_TEST

struct RwPageIo {
    IOMemoryDescriptor *desc;
    IOMemoryMap        *map;
    uint64_t            pagePa;
    uint8_t             writable;
    uint32_t            loads;
    uint32_t            stores;
    uint32_t            refused;

    void init() {
        desc = nullptr;
        map = nullptr;
        pagePa = ~0ull;
        writable = 0u;
        loads = 0u;
        stores = 0u;
        refused = 0u;
    }

    void close() {
        if (map) {
            map->release();
            map = nullptr;
        }
        if (desc) {
            desc->release();
            desc = nullptr;
        }
        pagePa = ~0ull;
        writable = 0u;
    }

    bool ensurePage(uint64_t pa, bool wantWrite) {
        const uint64_t pg = pa & ~0xfffull;
        if (map && pagePa == pg && (!wantWrite || writable)) {
            return true;
        }
        close();
        const IODirection dir = wantWrite ? kIODirectionInOut : kIODirectionIn;
        const IOOptionBits opts = wantWrite
            ? kIOMapInhibitCache
            : (kIOMapReadOnly | kIOMapInhibitCache);
        desc = IOMemoryDescriptor::withPhysicalAddress(
            static_cast<IOPhysicalAddress>(pg), 0x1000u, dir);
        if (!desc) return false;
        map = desc->map(opts);
        if (!map) {
            desc->release();
            desc = nullptr;
            return false;
        }
        pagePa = pg;
        writable = wantWrite ? 1u : 0u;
        return true;
    }

    uint32_t rd(uint64_t pa) {
        if (!ensurePage(pa, false)) return 0xffffffffu;
        const uint64_t va = map->getVirtualAddress() + (pa & 0xfffull);
        ++loads;
        return *reinterpret_cast<const volatile uint32_t *>(va);
    }

    bool wr(uint64_t pa, uint32_t v) {
        if (!isAllowedWritePa(pa)) {
            ++refused;
            return false;
        }
        if (!ensurePage(pa, true)) {
            ++refused;
            return false;
        }
        const uint64_t va = map->getVirtualAddress() + (pa & 0xfffull);
        *reinterpret_cast<volatile uint32_t *>(va) = v;
        __asm__ volatile("dsb sy" ::: "memory");
        ++stores;
        return true;
    }

    uint64_t nowUs() const {
        uint64_t absNow = 0ull, ns = 0ull;
        clock_get_uptime(&absNow);
        absolutetime_to_nanoseconds(absNow, &ns);
        return ns / 1000ull;
    }

    void delayUs(uint32_t us) const {
        IODelay(us);
    }
};

#endif // !ELDEN_DPU_PCC_HOST_TEST

// -----------------------------------------------------------------------------
// Clock gate & live video-mode path verification (strict read-only probe)
// -----------------------------------------------------------------------------
template <class Io>
static __attribute__((noinline)) LivePath probeLivePath(Io &io) {
    LivePath p = {0u, -1, 0u, 0u, 0u, "clk_gate_fail"};

    const uint32_t gccAhb = io.rd(kGccPhys + kGccDispAhb);
    const uint32_t gccAxi = io.rd(kGccPhys + kGccDispHfAxi);
    if (!(clkBranchOn(gccAhb) || clkBranchHwGated(gccAhb)) ||
        !(clkBranchOn(gccAxi) || clkBranchHwGated(gccAxi))) {
        p.why = "gcc_disp_off";
        return p;
    }

    const uint32_t gdsc    = io.rd(kDispCcPhys + kCcMdssGdsc);
    const uint32_t dispAhb = io.rd(kDispCcPhys + kCcAhb);
    const uint32_t mdpClk  = io.rd(kDispCcPhys + kCcMdp);
    if (!clkGdscOn(gdsc) || !clkBranchOn(dispAhb) || !clkBranchOn(mdpClk)) {
        p.why = "dispcc_off";
        return p;
    }

    p.mdssVer = io.rd(kMdssPhys + kMdssHwVersion);
    if (p.mdssVer != kExpectedMdssVer) {
        p.why = "mdss_ver_mismatch";
        return p;
    }

    for (unsigned c = 0u; c < kCtlCount; ++c) {
        const uint32_t intfAct = io.rd(ctlReg(c, kCtlIntfActive));
        const uint32_t lmAct   = io.rd(ctlReg(c, kCtlLayerActive));
        if (intfAct != 0u && lmAct != 0u) {
            const uint32_t top = io.rd(ctlReg(c, kCtlTop));
            p.ctl       = int8_t(c);
            p.videoMode = ((top >> 17) & 1u) == 0u ? 1u : 0u;
            p.dspps     = uint8_t(lmAct & 0x0fu);
            if (!p.videoMode) {
                p.why = "not_video_mode";
                return p;
            }
            if (p.dspps == 0u || (lmAct & ~0x0fu) != 0u) {
                p.why = "lm_outside_0_3";
                return p;
            }
            p.ok  = 1u;
            p.why = "ok";
            return p;
        }
    }
    p.why = "no_active_ctl";
    return p;
}

// -----------------------------------------------------------------------------
// Wait for CTL_FLUSH bit 29 (kFlushDspp) clear with bounded 60 ms deadline
// -----------------------------------------------------------------------------
template <class Io>
static __attribute__((noinline)) int32_t waitFlush(Io &io, unsigned ctl, uint32_t mask, uint32_t timeoutUs) {
    const uint64_t t0 = io.nowUs();
    for (;;) {
        if ((io.rd(ctlReg(ctl, kCtlFlush)) & mask) == 0u) {
            return int32_t(io.nowUs() - t0);
        }
        if ((io.nowUs() - t0) >= uint64_t(timeoutUs)) {
            return -1;
        }
        io.delayUs(100u);
    }
}

// -----------------------------------------------------------------------------
// Stage all active DSPPs -> CTL_DSPP_n_FLUSH (1<<4) -> CTL_FLUSH (1<<29)
// -> 60 ms latch wait -> full enable + 3x3 readback verification.
// -----------------------------------------------------------------------------
template <class Io>
static __attribute__((noinline)) void applyPrograms(
    Io &io,
    const LivePath &p,
    const Program (&programs)[kDsppCount],
    ApplyResult &a,
    uint32_t timeoutUs = kDefaultTimeoutUs)
{
    a = {};
    a.dspps   = p.dspps;
    a.latchUs = -1;
    if (!p.ok || p.ctl < 0) {
        a.why = p.why ? p.why : "invalid_path";
        return;
    }
    if (a.dspps == 0u) {
        a.why = "no_active_dspp";
        return;
    }

    const unsigned ctl = unsigned(p.ctl);
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((a.dspps >> d) & 1u) == 0u) continue;
        // When transitioning from bypass to enabled, explicitly zero +0x04..+0x0c.
        if (programs[d].clearConstants) {
            for (unsigned c = 0u; c < 3u; ++c) {
                ++a.stores;
                if (!io.wr(pccReg(d, kPccConst[c]), 0u)) ++a.refused;
            }
        }
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                ++a.stores;
                if (!io.wr(pccReg(d, kPccCoef[o][i]), programs[d].words.w[o][i])) {
                    ++a.refused;
                }
            }
        }
        ++a.stores;
        if (!io.wr(pccReg(d, 0u), uint32_t(programs[d].enabled ? 1u : 0u))) {
            ++a.refused;
        }
    }

    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((a.dspps >> d) & 1u) == 0u) continue;
        ++a.stores;
        if (!io.wr(ctlReg(ctl, kCtlDspp0Flush + 4u * d), kDsppFlushPcc)) {
            ++a.refused;
        }
    }

    if (a.refused != 0u) {
        a.why = "staging_store_refused";
        return;
    }

    ++a.stores;
    if (!io.wr(ctlReg(ctl, kCtlFlush), kFlushDspp)) {
        ++a.refused;
        a.why = "flush_store_refused";
        return;
    }

    a.latchUs = waitFlush(io, ctl, kFlushDspp, timeoutUs);
    bool match = true;
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((a.dspps >> d) & 1u) == 0u) continue;
        a.enable[d] = io.rd(pccReg(d, 0u));
        if ((a.enable[d] & 1u) != uint32_t(programs[d].enabled ? 1u : 0u)) {
            if (match) {
                a.mismatchDspp = uint8_t(d);
                a.mismatchOff  = 0u;
                a.expectedWord = uint32_t(programs[d].enabled ? 1u : 0u);
                a.actualWord   = a.enable[d] & 1u;
            }
            match = false;
        }
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                const uint32_t got = io.rd(pccReg(d, kPccCoef[o][i])) & kPccWordMask;
                if (o == i) a.diagReadback[d][o] = got;
                if (got != programs[d].words.w[o][i]) {
                    if (match) {
                        a.mismatchDspp = uint8_t(d);
                        a.mismatchOff  = uint8_t(kPccCoef[o][i]);
                        a.expectedWord = programs[d].words.w[o][i];
                        a.actualWord   = got;
                    }
                    match = false;
                }
            }
        }
    }

    if (a.latchUs < 0) {
        a.why = "ctl_flush_timeout_60ms";
    } else if (!match) {
        a.why = "readback_mismatch";
    } else {
        a.ok  = 1u;
        a.why = "ok";
    }
}

} // namespace pcc
} // namespace elden_dpu
