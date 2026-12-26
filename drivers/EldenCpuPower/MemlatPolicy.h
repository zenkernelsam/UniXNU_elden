/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Phase 4 (Track 4D / 4C): Pure integer, host-testable SM8750 MEMLAT SCMI 0x80 policy
 * and opt-in Qualcomm Oryon cpufamily override helper (0 FP/SIMD, no constructors).
 * Reference tables: hakios_dada_cpu.c (SM8750 / sun: DDR 547-4761 MHz, LLCC 350-1211 MHz). */
#pragma once
#include <stdbool.h>
#include <stdint.h>

namespace elden_memlat {

enum : uint32_t {
    kProtoVendor = 0x80u,
    kMsgVersion = 0x0u,
    kMsgAttributes = 0x1u,
    kMsgMsgAttributes = 0x2u,
    kMsgSetParam = 0x10u,
    kMsgGetParam = 0x11u,
    kMsgStartActivity = 0x12u,
    kMsgStopActivity = 0x13u,

    kParamSetMemGroup = 16u,
    kParamSetMonitor = 17u,
    kParamSetCommonEvMap = 18u,
    kParamSetGrpEvMap = 19u,
    kParamIpmCeil = 23u,
    kParamSampleMs = 31u,
    kParamMonFreqMap = 32u,
    kParamSetMinFreq = 33u,
    kParamSetMaxFreq = 34u,
    kParamGetCurFreq = 35u,
    kParamStartTimer = 36u,
    kParamEffectiveFreq = 39u,

    kEvNone = 0xffu,
    kMapRows = 10u,
    kGroups = 3u,
};

static constexpr uint64_t kAlgoMemlat = 0x4d454d4c4154ULL; /* "MEMLAT" in hakios_dada_cpu.c */
static constexpr uint32_t kAlgoWord0 = (uint32_t)(kAlgoMemlat & 0xffffffffULL);
static constexpr uint32_t kAlgoWord1 = (uint32_t)(kAlgoMemlat >> 32);

struct Mon {
    const char *name;
    uint32_t cpus;
    uint32_t compute;
    uint32_t rows;
    uint32_t khz[7][2];
};

struct Group {
    const char *name;
    uint32_t hwType;
    uint32_t missEv;
    uint32_t minVal;
    uint32_t maxVal;
    uint32_t monCount;
    Mon mon[4];
};

/* Mode gate for governorFull8Message():
 *   0 = deny all 0x80
 *   2 = read-only probe (version, attrs, msg-attrs only)
 *   1 = probe + configure + start ("MEMLAT") */
static inline bool messageAllowed(uint32_t mode, uint32_t protocol, uint32_t message) {
    if (protocol != kProtoVendor) return false;
    if (mode == 0u) return false;
    if (message == kMsgVersion || message == kMsgAttributes || message == kMsgMsgAttributes) return true;
    if (mode != 1u) return false;
    return message == kMsgSetParam || message == kMsgGetParam || message == kMsgStartActivity;
}

/* Packs MON_FREQ_MAP payload (3 + kMapRows = 13 uint32 words).
 * Matches v7 scmi-qcom-memlat-devfreq.c: u16 CPU MHz | u16 mem MHz (or QoS level) << 16. */
static inline unsigned packMonFreqMap(uint32_t hwType, uint32_t monIdx, const Mon &mon,
                                      bool memInKhz, uint32_t out[3u + kMapRows]) {
    if (!out || mon.rows > kMapRows || mon.rows > 7u) return 0u;
    for (unsigned i = 0u; i < 3u + kMapRows; ++i) out[i] = 0u;
    out[0] = hwType;
    out[1] = monIdx;
    out[2] = mon.rows;
    for (unsigned i = 0u; i < mon.rows; ++i) {
        const uint32_t cpuMhz = mon.khz[i][0] / 1000u;
        const uint32_t memVal = memInKhz ? (mon.khz[i][1] / 1000u) : mon.khz[i][1];
        if (cpuMhz > 0xffffu || memVal > 0xffffu) return 0u;
        out[3u + i] = cpuMhz | (memVal << 16);
    }
    return 3u + kMapRows;
}

static inline uint32_t packNameWord(const char *s, unsigned wordIdx) {
    const unsigned base = wordIdx * 4u;
    uint32_t w = 0u;
    bool ended = false;
    for (unsigned i = 0u; i < base + 4u; ++i) {
        const uint8_t ch = (!s || ended || s[i] == '\0') ? (ended = true, 0u) : (uint8_t)s[i];
        if (i >= base) w |= ((uint32_t)ch) << ((i - base) * 8u);
    }
    return w;
}

static inline uint32_t cpufamilyOverride(uint32_t bootArg, uint32_t implementor) {
    /* Only opt-in on Qualcomm Oryon (MIDR implementor 0x51).
     * 1 = CPUFAMILY_ARM_VORTEX_TEMPEST (0x07d34b9f, A12 ARMv8.3, no AMX). */
    if (implementor == 0x51u && bootArg == 1u) return 0x07d34b9fu;
    return 0u;
}

/* Phase 4 (Track 4D fallback when CPUCP MEMLAT COMMON_EV_MAP returns NOT_SUPPORTED):
 * Pure integer BCM TCS vote encoder matching Linux BCM_TCS_CMD:
 *   commit<<30 | valid<<29 | (ab & 0x3fff)<<14 | (ib & 0x3fff)
 * Bits 31 and 28 are always 0 (checked by Sm8750RpmhWriteActive). */
static constexpr uint32_t kBcmKeepalive = 0x60000001u; /* commit | valid | ab=0 | ib=1 */
static constexpr uint32_t kDdr4761Vote  = 15870u;      /* 4761 MHz: 19044000 * 64/16 * 1000 / 4800000 = 0x3dfe */

static inline bool cpuDdrIbValid(uint32_t ib) {
    return ib >= 1u && ib <= 0x3fffu;
}

static inline uint32_t bcmVoteWord(bool commit, bool valid, uint32_t ib) {
    const uint32_t v = ib & 0x3fffu;
    return (commit ? (1u << 30) : 0u) | (valid ? (1u << 29) : 0u) | (v << 14) | v;
}

/* Builds DRV-2 ACTIVE BCM request for opt-in elden-cpu-ddr:
 *   mode 0: disabled (0 commands)
 *   mode 1: MC0 + SH0 + SH1 + ACV (commits on last command of each VCD group)
 *   mode 2: SH1 only (GEM_NOC / chm_apps CPU shared hub single-variable test)
 *   mode 3: restore SH1 keepalive (0x60000001)
 * Returns command count (0 on invalid input / mode 0). */
static inline unsigned packCpuDdrCmds(uint32_t mode,
                                      uint32_t sh0, uint32_t sh1, uint32_t mc0, uint32_t acv,
                                      uint32_t sh0Vcd, uint32_t sh1Vcd, uint32_t mc0Vcd,
                                      uint32_t ib,
                                      uint32_t outAddr[4], uint32_t outData[4],
                                      uint32_t *outWaitMask) {
    if (!outAddr || !outData || !outWaitMask) return 0u;
    *outWaitMask = 0u;
    if (mode == 2u) {
        if (!sh1 || !cpuDdrIbValid(ib)) return 0u;
        outAddr[0] = sh1;
        outData[0] = bcmVoteWord(true, true, ib);
        *outWaitMask = 1u;
        return 1u;
    }
    if (mode == 3u) {
        if (!sh1) return 0u;
        outAddr[0] = sh1;
        outData[0] = kBcmKeepalive;
        *outWaitMask = 1u;
        return 1u;
    }
    if (mode == 1u) {
        if (!sh0 || !sh1 || !mc0 || !acv || !cpuDdrIbValid(ib)) return 0u;
        /* Order: MC0 (vcd 0), SH0 (vcd 1), SH1 (vcd 1), ACV (fixed HLOS enable). */
        const bool c0 = (mc0Vcd != sh0Vcd);
        const bool c1 = (sh0Vcd != sh1Vcd);
        outAddr[0] = mc0; outData[0] = bcmVoteWord(c0, true, ib);
        outAddr[1] = sh0; outData[1] = bcmVoteWord(c1, true, ib);
        outAddr[2] = sh1; outData[2] = bcmVoteWord(true, true, ib);
        outAddr[3] = acv; outData[3] = kBcmKeepalive;
        *outWaitMask = (c0 ? 1u : 0u) | (c1 ? 2u : 0u) | 4u | 8u;
        return 4u;
    }
    return 0u;
}

static inline const Group *sm8750Groups(void) {
    static const Group kTable[kGroups] = {
        { "DDR", 0u, 8u, 547000u, 4761000u, 4u, {
            { "gold", 0x3fu, 0u, 6u, {
                { 748800u, 547000u }, { 960000u, 1353000u }, { 1363200u, 1555000u },
                { 1785600u, 2092000u }, { 2572800u, 3187000u }, { 3072000u, 3686000u } } },
            { "prime", 0xc0u, 0u, 7u, {
                { 614400u, 547000u }, { 1017600u, 1353000u }, { 1689600u, 2092000u },
                { 2246400u, 3187000u }, { 2841600u, 3686000u }, { 3513600u, 4224000u },
                { 4185600u, 4761000u } } },
            { "gold-compute", 0xffu, 1u, 2u, {
                { 2227200u, 547000u }, { 4185600u, 2092000u } } },
            { "prime-latfloor", 0xc0u, 0u, 2u, {
                { 2841600u, 547000u }, { 4185600u, 4224000u } } } } },
        { "LLCC", 1u, 4u, 350000u, 1211000u, 3u, {
            { "gold", 0x3fu, 0u, 4u, {
                { 960000u, 350000u }, { 1785600u, 533000u },
                { 2572800u, 806000u }, { 3072000u, 933000u } } },
            { "prime", 0xc0u, 0u, 6u, {
                { 1017600u, 350000u }, { 1689600u, 533000u }, { 2246400u, 806000u },
                { 2841600u, 933000u }, { 3513600u, 1066000u }, { 4185600u, 1211000u } } },
            { "gold-compute", 0xffu, 1u, 2u, {
                { 2227200u, 350000u }, { 4185600u, 533000u } } } } },
        { "DDR_QOS", 2u, 8u, 0u, 1u, 3u, {
            { "gold", 0xffu, 0u, 2u, { { 2227200u, 0u }, { 4185600u, 1u } } },
            { "prime", 0xc0u, 0u, 2u, { { 1689600u, 0u }, { 4185600u, 1u } } },
            { "prime-latfloor", 0xc0u, 0u, 2u, { { 2246400u, 0u }, { 4185600u, 1u } } } } },
    };
    return kTable;
}

} /* namespace elden_memlat */
