#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 46 Phase DPU-2: SM8750 DSPP PCC v6 Night Shift state machine, boot-ref
// cancellation, wake replay, and NativeLegacyDisplay controller for Y700-Elden.
//
// Ported from UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu DpuNightShift.h):
//   - Pure scalar ARM64 integer math (-mgeneral-regs-only, 0 FP/SIMD)
//   - 0 __DATA,__mod_init_func (trivial zero-init POD singleton in __DATA,__bss)
//   - +0 B added to sizeof(NativeLegacyDisplay)
//   - Every function stack frame << 512 B (scratch buffers live in static POD)
//   - Default-on (`kEldenDpuPccDefault = kModeNightShift = 1u`, +0 B boot-args;
//     explicit `elden-dpu-pcc=0` 0-B kill-switch: 0 MMIO, 0 alloc)
//   - `elden-dpu-pcc=test`: warm test diagonal (R=1.00, G=0.82, B=0.62) + 60ms verify
//   - `elden-dpu-pcc=1`: system Night Shift (`set_matrix` / `set_color_remap_mode`
//     / `setBrightnessCorrection` / `callPlatformFunction`) + dual-path wake replay

#include "EldenDpuPcc.h"

#ifndef ELDEN_DPU_PCC_HOST_TEST
#include <IOKit/IOLocks.h>
#include <pexpert/pexpert.h>
#include <string.h>
#endif

namespace elden_dpu {
namespace pcc {

static constexpr uint8_t kModeOff        = 0u;
static constexpr uint8_t kModeNightShift = 1u;
static constexpr uint8_t kModeTestWarm   = 2u;
// Wave 47 Pack #26: promote Night Shift hardware PCC default to ON (+0 B boot-args).
// Retain explicit `elden-dpu-pcc=0` 0-B kill-switch (0 MMIO, 0 alloc).
static constexpr uint8_t kEldenDpuPccDefault = kModeNightShift;

// TB322FC DPU-1 verified panel DSPP mask (DSPP0 + DSPP1)
static constexpr uint8_t kDefaultPanelDspps = 0x3u;

// Warm test matrix in linear light: R=1.000, G=0.820, B=0.620 (milli-units)
static constexpr int32_t kTestWarmR = 1000;
static constexpr int32_t kTestWarmG = 820;
static constexpr int32_t kTestWarmB = 620;

// -----------------------------------------------------------------------------
// Wake / modeset replay state machine (bounded retries while live path settles)
// -----------------------------------------------------------------------------
struct Replay {
    static constexpr unsigned kRetries = 3u;
    static constexpr uint64_t kRetryMs = 100ull;

    uint8_t  pending;
    uint8_t  retries;
    uint8_t  pad[6];
    uint64_t dueMs;

    void reset() {
        pending = 0u;
        retries = 0u;
        dueMs   = 0ull;
    }

    void require() {
        pending = 1u;
        retries = 0u;
        dueMs   = 0ull;
    }

    void defer(uint64_t nowMs) {
        if (!pending) require();
        if (retries < kRetries) {
            dueMs = nowMs + kRetryMs;
            ++retries;
        } else {
            dueMs = 0ull;
        }
    }

    bool ready(uint64_t nowMs) const {
        return dueMs != 0ull && nowMs >= dueMs;
    }

    void verified() {
        reset();
    }
};

// -----------------------------------------------------------------------------
// Night Shift 3x3 matrix + brightness correction + boot-reference cancellation
// Pure trivial POD (explicit reset() instead of C++ constructor => 0 mod_init).
// -----------------------------------------------------------------------------
enum class MatrixInput : uint8_t {
    Invalid  = 0u,
    Blank    = 1u,
    Accepted = 2u,
};

struct NightShift {
    Matrix   matrix;
    Matrix   reference;
    Matrix   inverseReference;
    uint32_t correction;      // Q16.16 scalar brightness correction (kOne = 1.0)
    uint32_t colorRemapMode;  // IOMFB DisplayColorRemapMode
    uint8_t  haveReference;
    uint8_t  pad[3];

    void reset() {
        matrix           = identity();
        reference        = identity();
        inverseReference = identity();
        correction       = uint32_t(kOne);
        colorRemapMode   = 0u;
        haveReference    = 0u;
    }

    static __attribute__((noinline)) bool invertReference(const Matrix &m, Matrix &inverse) {
        // Adjugate in Q32, determinant in Q48. Inputs bounded by +-4 => fits int64_t.
        int64_t adj[3][3];
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                adj[o][i] =
                    int64_t(m.m[(i + 1u) % 3u][(o + 1u) % 3u]) *
                        int64_t(m.m[(i + 2u) % 3u][(o + 2u) % 3u]) -
                    int64_t(m.m[(i + 1u) % 3u][(o + 2u) % 3u]) *
                        int64_t(m.m[(i + 2u) % 3u][(o + 1u) % 3u]);
            }
        }
        int64_t det = 0;
        for (unsigned i = 0u; i < 3u; ++i) {
            det += int64_t(m.m[0u][i]) * adj[i][0u];
        }
        // Refuse singular / near-singular reference (|det| < 1/64 in Q48).
        if (det > -(1ll << 42) && det < (1ll << 42)) return false;
        det /= kOne; // Q32
        Matrix result = {{{0, 0, 0}, {0, 0, 0}, {0, 0, 0}}};
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                const int64_t q = (adj[o][i] * kOne) / det;
                if (q < -4 * kOne || q > 4 * kOne) return false;
                result.m[o][i] = int32_t(q);
            }
        }
        inverse = result;
        return true;
    }

    MatrixInput setMatrix(const uint64_t raw[9], bool acceptSignMagnitude = false) {
        const Decoded d = decodeS3132(raw, acceptSignMagnitude);
        if (!d.ok) return MatrixInput::Invalid;
        bool blank = true;
        bool identityInput = true;
        for (unsigned k = 0u; k < 9u; ++k) {
            if (raw[k] != 0ull) blank = false;
            if (raw[k] != ((k % 4u == 0u) ? (1ull << 32) : 0ull)) identityInput = false;
        }
        // Ignore zero blanking matrices so panel is never blacked out by PCC.
        if (blank) return MatrixInput::Blank;

        if (!haveReference) {
            Matrix inv = identity();
            if (!invertReference(d.m, inv)) return MatrixInput::Invalid;
            reference        = d.m;
            inverseReference = inv;
            haveReference    = 1u;
        }

        if (identityInput || sameMatrix(d.m, reference)) {
            matrix = identity();
        } else {
            matrix = multiply(d.m, inverseReference, 4 * kOne);
        }
        if (identityInput) correction = uint32_t(kOne);
        return MatrixInput::Accepted;
    }

    void setCorrection(uint32_t gainQ16) {
        correction = gainQ16;
    }

    void setColorRemapMode(uint32_t mode) {
        colorRemapMode = mode;
        if (mode == 0u) {
            matrix     = identity();
            correction = uint32_t(kOne);
        }
    }

    bool neutral() const {
        return isIdentity(matrix) && correction == uint32_t(kOne);
    }

    Matrix corrected(const Matrix &base) const {
        Matrix m = multiply(base, matrix, 48 * kOne);
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                const int64_t scaled = int64_t(m.m[o][i]) * int64_t(correction);
                const int64_t rounded =
                    (scaled + (scaled >= 0 ? kOne / 2 : -kOne / 2)) / kOne;
                m.m[o][i] = int32_t(
                    rounded > 4 * kOne ? 4 * kOne :
                    rounded < -4 * kOne ? -4 * kOne : rounded);
            }
        }
        return m;
    }
};

struct PanelPcc {
    Program dspp[kDsppCount];
};

static inline bool samePanelPcc(const PanelPcc &a, const PanelPcc &b, uint8_t dsppMask) {
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((dsppMask >> d) & 1u) == 0u) continue;
        if (a.dspp[d].enabled != b.dspp[d].enabled) return false;
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                if (a.dspp[d].words.w[o][i] != b.dspp[d].words.w[o][i]) return false;
            }
        }
    }
    return true;
}

// Capture boot firmware PCC state across all active DSPPs (DSPP0+DSPP1 on TB322FC).
template <class Io>
static __attribute__((noinline)) bool capturePanelPcc(Io &io, const LivePath &p, PanelPcc &base) {
    base = {};
    if (!p.ok || p.dspps == 0u) return false;
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((p.dspps >> d) & 1u) == 0u) continue;
        Program &prog = base.dspp[d];
        prog.enabled = uint8_t(io.rd(pccReg(d, 0u)) & 1u);
        prog.clearConstants = prog.enabled ? 0u : 1u;
        // Verify bypassed block has clean constants (we also zero them on enable).
        const uint32_t c0 = io.rd(pccReg(d, kPccConst[0u]));
        const uint32_t c1 = io.rd(pccReg(d, kPccConst[1u]));
        const uint32_t c2 = io.rd(pccReg(d, kPccConst[2u]));
        if (!prog.enabled && (c0 != 0u || c1 != 0u || c2 != 0u)) {
            prog.clearConstants = 1u;
        }
        for (unsigned o = 0u; o < 3u; ++o) {
            for (unsigned i = 0u; i < 3u; ++i) {
                prog.words.w[o][i] = io.rd(pccReg(d, kPccCoef[o][i])) & kPccWordMask;
            }
        }
    }
    return true;
}

static __attribute__((noinline)) void buildNightShiftPrograms(
    const PanelPcc &base,
    const NightShift &state,
    uint8_t dsppMask,
    PanelPcc &out)
{
    if (state.neutral()) {
        out = base;
        return;
    }
    out = {};
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((dsppMask >> d) & 1u) == 0u) continue;
        Matrix baseMatrix = identity();
        if (base.dspp[d].enabled) {
            for (unsigned o = 0u; o < 3u; ++o) {
                for (unsigned i = 0u; i < 3u; ++i) {
                    baseMatrix.m[o][i] = pccSignedQ15(base.dspp[d].words.w[o][i]) * 2;
                }
            }
        }
        out.dspp[d].words          = pccWords(state.corrected(baseMatrix), true);
        out.dspp[d].enabled        = 1u;
        out.dspp[d].clearConstants = base.dspp[d].enabled ? 0u : 1u;
    }
}

static __attribute__((noinline)) void buildTestWarmPrograms(
    const PanelPcc &base,
    uint8_t dsppMask,
    PanelPcc &out)
{
    out = {};
    const Matrix linear  = diagonal(fromMilli(kTestWarmR), fromMilli(kTestWarmG), fromMilli(kTestWarmB));
    bool approx = false;
    const Matrix encoded = encodeDiagonal(linear, &approx);
    const Words words    = pccWords(encoded, true);
    for (unsigned d = 0u; d < kDsppCount; ++d) {
        if (((dsppMask >> d) & 1u) == 0u) continue;
        out.dspp[d].words          = words;
        out.dspp[d].enabled        = 1u;
        out.dspp[d].clearConstants = base.dspp[d].enabled ? 0u : 1u;
    }
}

template <class Io>
static __attribute__((noinline)) bool updatePanelPcc(
    Io &io,
    const LivePath &path,
    const PanelPcc &wanted,
    PanelPcc &last,
    bool replay,
    ApplyResult &res,
    bool &restoredOut,
    uint32_t timeoutUs = kDefaultTimeoutUs)
{
    restoredOut = false;
    if (!path.ok || path.dspps == 0u) {
        res = {};
        res.why = path.why ? path.why : "invalid_path";
        return false;
    }
    if (!replay && samePanelPcc(wanted, last, path.dspps)) {
        res = {};
        res.ok  = 1u;
        res.why = "unchanged";
        return false;
    }
    applyPrograms(io, path, wanted.dspp, res, timeoutUs);
    if (res.ok) {
        last = wanted;
    } else {
        ApplyResult rb = {};
        applyPrograms(io, path, last.dspp, rb, timeoutUs);
        restoredOut = (rb.ok != 0u);
    }
    return true;
}

// -----------------------------------------------------------------------------
// Kernel singleton controller (zero-initialized POD => 0 __DATA,__mod_init_func)
// -----------------------------------------------------------------------------
#ifndef ELDEN_DPU_PCC_HOST_TEST

struct PccController {
    IOLock     *lock;           // leaf lock (never nests with DirectScanout or DarkVfp)
    uint8_t     mode;           // 0=off, 1=nightshift, 2=test
    uint8_t     initialized;
    uint8_t     ready;
    uint8_t     faultLatched;
    uint32_t    applyCount;
    uint32_t    wakeReplayCount;
    uint32_t    matrixCallCount;
    uint32_t    remapCallCount;
    LivePath    path;
    PanelPcc    bootBase;
    PanelPcc    lastApplied;
    PanelPcc    wantedScratch;
    ApplyResult applyScratch;
    NightShift  nightShift;
    Replay      replay;
};

static PccController gPcc = {};

static inline void lockPcc() {
    if (gPcc.lock) IOLockLock(gPcc.lock);
}

static inline void unlockPcc() {
    if (gPcc.lock) IOLockUnlock(gPcc.lock);
}

static __attribute__((noinline)) uint8_t parsePccBootArg() {
    char val[16] = {};
    if (!PE_parse_boot_argn("elden-dpu-pcc", val, sizeof(val))) {
        return kEldenDpuPccDefault;
    }
    if (val[0] == '0' && val[1] == '\0') {
        return kModeOff;
    }
    if (val[0] == 't' && val[1] == 'e' && val[2] == 's' && val[3] == 't' && val[4] == '\0') {
        return kModeTestWarm;
    }
    if (val[0] == '1' && val[1] == '\0') {
        return kModeNightShift;
    }
    if (val[0] == '2' && val[1] == '\0') {
        return kModeTestWarm;
    }
    return kModeOff;
}

static inline bool isEnabled() {
    return gPcc.mode != kModeOff && gPcc.ready != 0u && gPcc.faultLatched == 0u;
}

static inline bool isNightShiftActive() {
    return gPcc.mode == kModeNightShift && gPcc.ready != 0u && gPcc.faultLatched == 0u;
}

static __attribute__((noinline)) void logApplyResult(const char *tag, const ApplyResult &r, bool restored) {
    IOLog("\nELDEN_DPU_PCC %s ok=%u why=%s ctl=%d dspp=0x%x latch_us=%d stores=%u refused=%u "
          "en=0x%x/0x%x diag0=0x%x/0x%x/0x%x diag1=0x%x/0x%x/0x%x restored=%u\n",
          tag, unsigned(r.ok), r.why ? r.why : "?", int(gPcc.path.ctl), unsigned(r.dspps),
          int(r.latchUs), unsigned(r.stores), unsigned(r.refused),
          r.enable[0], r.enable[1],
          r.diagReadback[0][0], r.diagReadback[0][1], r.diagReadback[0][2],
          r.diagReadback[1][0], r.diagReadback[1][1], r.diagReadback[1][2],
          restored ? 1u : 0u);
    if (!r.ok && r.why && r.why[0] == 'r') {
        IOLog("\nELDEN_DPU_PCC mismatch dspp=%u off=0x%x exp=0x%x got=0x%x\n",
              unsigned(r.mismatchDspp), unsigned(r.mismatchOff),
              r.expectedWord, r.actualWord);
    }
}

static __attribute__((noinline)) bool commitWanted(const char *tag, bool forceReplay) {
    if (!isEnabled()) return false;
    RwPageIo io;
    io.init();
    const LivePath live = probeLivePath(io);
    if (!live.ok || live.dspps != gPcc.path.dspps || live.ctl != gPcc.path.ctl) {
        io.close();
        IOLog("\nELDEN_DPU_PCC %s defer why=%s ctl=%d dspp=0x%x\n",
              tag, live.why ? live.why : "path_not_ready", int(live.ctl), unsigned(live.dspps));
        return false;
    }
    bool restored = false;
    const bool attempted = updatePanelPcc(
        io, live, gPcc.wantedScratch, gPcc.lastApplied,
        forceReplay, gPcc.applyScratch, restored, kDefaultTimeoutUs);
    io.close();
    if (!attempted) return true;
    ++gPcc.applyCount;
    logApplyResult(tag, gPcc.applyScratch, restored);
    if (!gPcc.applyScratch.ok && !restored) {
        gPcc.faultLatched = 1u;
        IOLog("\nELDEN_DPU_PCC fault_latched=1 rollback_failed=1\n");
    }
    return gPcc.applyScratch.ok != 0u;
}

// Entry point called from NativeLegacyDisplay::start() after runBootSurveyIfEnabled().
// Default-on (`kEldenDpuPccDefault=1u`, +0 B boot-args): read-only boot capture (0 MMIO writes).
// Explicit `elden-dpu-pcc=0` kill-switch: returns immediately with 0 MMIO, 0 alloc.
static __attribute__((noinline)) void startIfEnabled() {
    if (gPcc.initialized) return;
    gPcc.initialized = 1u;
    gPcc.mode = parsePccBootArg();
    if (gPcc.mode == kModeOff) {
        return;
    }
    gPcc.lock = IOLockAlloc();
    if (!gPcc.lock) {
        IOLog("\nELDEN_DPU_PCC init mode=%u default=%u ready=0 why=lock_alloc_failed\n",
              unsigned(gPcc.mode), unsigned(kEldenDpuPccDefault));
        return;
    }
    gPcc.nightShift.reset();
    gPcc.replay.reset();

    RwPageIo io;
    io.init();
    gPcc.path = probeLivePath(io);
    if (!gPcc.path.ok) {
        io.close();
        IOLog("\nELDEN_DPU_PCC init mode=%u default=%u ready=0 why=%s ver=0x%x ctl=%d video=%u dspp=0x%x\n",
              unsigned(gPcc.mode), unsigned(kEldenDpuPccDefault),
              gPcc.path.why ? gPcc.path.why : "?",
              gPcc.path.mdssVer, int(gPcc.path.ctl),
              unsigned(gPcc.path.videoMode), unsigned(gPcc.path.dspps));
        return;
    }
    if (!capturePanelPcc(io, gPcc.path, gPcc.bootBase)) {
        io.close();
        IOLog("\nELDEN_DPU_PCC init mode=%u default=%u ready=0 why=capture_failed\n",
              unsigned(gPcc.mode), unsigned(kEldenDpuPccDefault));
        return;
    }
    io.close();

    gPcc.lastApplied = gPcc.bootBase;
    gPcc.ready = 1u;
    IOLog("\nELDEN_DPU_PCC init mode=%u default=%u ready=1 ver=0x%x ctl=%d video=%u dspp=0x%x base_en=%u/%u\n",
          unsigned(gPcc.mode), unsigned(kEldenDpuPccDefault), gPcc.path.mdssVer, int(gPcc.path.ctl),
          unsigned(gPcc.path.videoMode), unsigned(gPcc.path.dspps),
          unsigned(gPcc.bootBase.dspp[0].enabled), unsigned(gPcc.bootBase.dspp[1].enabled));

    if (gPcc.mode == kModeTestWarm) {
        lockPcc();
        buildTestWarmPrograms(gPcc.bootBase, gPcc.path.dspps, gPcc.wantedScratch);
        IOLog("\nELDEN_DPU_PCC test_warm linear_milli=%d/%d/%d words=0x%x/0x%x/0x%x\n",
              kTestWarmR, kTestWarmG, kTestWarmB,
              gPcc.wantedScratch.dspp[0].words.w[0][0],
              gPcc.wantedScratch.dspp[0].words.w[1][1],
              gPcc.wantedScratch.dspp[0].words.w[2][2]);
        (void)commitWanted("test_warm", true);
        unlockPcc();
    }
}

// CoreBrightness / IOMobileFramebuffer set_matrix (9x S31.32 row-major [out][in])
static __attribute__((noinline)) IOReturn handleSetMatrix(uint32_t location, const uint64_t raw[9]) {
    if (!isNightShiftActive()) return kIOReturnUnsupported;
    if (!raw) return kIOReturnBadArgument;
    lockPcc();
    if (!isNightShiftActive()) {
        unlockPcc();
        return kIOReturnUnsupported;
    }
    ++gPcc.matrixCallCount;
    const MatrixInput r = gPcc.nightShift.setMatrix(raw, true);
    if (r == MatrixInput::Invalid) {
        const uint32_t callNo = gPcc.matrixCallCount;
        unlockPcc();
        IOLog("\nELDEN_DPU_PCC set_matrix #%u loc=%u invalid\n", callNo, location);
        return kIOReturnBadArgument;
    }
    if (r == MatrixInput::Blank) {
        const uint32_t callNo = gPcc.matrixCallCount;
        unlockPcc();
        IOLog("\nELDEN_DPU_PCC set_matrix #%u loc=%u blank_ignored\n", callNo, location);
        return kIOReturnSuccess;
    }
    if (gPcc.matrixCallCount == 1u) {
        IOLog("\nELDEN_DPU_PCC set_matrix #1 loc=%u ref=%u neutral=%u\n",
              location, unsigned(gPcc.nightShift.haveReference),
              gPcc.nightShift.neutral() ? 1u : 0u);
    }
    buildNightShiftPrograms(gPcc.bootBase, gPcc.nightShift, gPcc.path.dspps, gPcc.wantedScratch);
    const bool ok = commitWanted("set_matrix", false);
    if (!ok) gPcc.replay.require();
    unlockPcc();
    return ok ? kIOReturnSuccess : kIOReturnError;
}

// CoreBrightness / IOMobileFramebuffer setBrightnessCorrection (Q16.16 gain)
static __attribute__((noinline)) IOReturn handleSetBrightnessCorrection(uint32_t gainQ16) {
    if (!isNightShiftActive()) return kIOReturnUnsupported;
    lockPcc();
    if (!isNightShiftActive()) {
        unlockPcc();
        return kIOReturnUnsupported;
    }
    gPcc.nightShift.setCorrection(gainQ16);
    buildNightShiftPrograms(gPcc.bootBase, gPcc.nightShift, gPcc.path.dspps, gPcc.wantedScratch);
    const bool ok = commitWanted("set_corr", false);
    if (!ok) gPcc.replay.require();
    unlockPcc();
    return ok ? kIOReturnSuccess : kIOReturnError;
}

// IOMobileFramebuffer set_color_remap_mode (0 = normal/bypass, non-zero = active remap)
static __attribute__((noinline)) IOReturn handleSetColorRemapMode(uint32_t mode) {
    if (!isNightShiftActive()) return kIOReturnUnsupported;
    lockPcc();
    if (!isNightShiftActive()) {
        unlockPcc();
        return kIOReturnUnsupported;
    }
    ++gPcc.remapCallCount;
    gPcc.nightShift.setColorRemapMode(mode);
    IOLog("\nELDEN_DPU_PCC set_remap #%u mode=%u neutral=%u\n",
          gPcc.remapCallCount, mode, gPcc.nightShift.neutral() ? 1u : 0u);
    bool ok = true;
    if (mode == 0u) {
        buildNightShiftPrograms(gPcc.bootBase, gPcc.nightShift, gPcc.path.dspps, gPcc.wantedScratch);
        ok = commitWanted("remap_reset", false);
        if (!ok) gPcc.replay.require();
    }
    unlockPcc();
    return ok ? kIOReturnSuccess : kIOReturnError;
}

// Called from NativeLegacyDisplay::setPowerState(ordinal != 0) and unblank wake path.
static __attribute__((noinline)) void onDisplayWake() {
    if (!isEnabled()) return;
    lockPcc();
    if (!isEnabled()) {
        unlockPcc();
        return;
    }
    gPcc.replay.require();
    if (gPcc.mode == kModeTestWarm) {
        buildTestWarmPrograms(gPcc.bootBase, gPcc.path.dspps, gPcc.wantedScratch);
    } else {
        if (gPcc.nightShift.neutral()) {
            gPcc.replay.verified();
            unlockPcc();
            return;
        }
        buildNightShiftPrograms(gPcc.bootBase, gPcc.nightShift, gPcc.path.dspps, gPcc.wantedScratch);
    }
    ++gPcc.wakeReplayCount;
    if (commitWanted("wake_replay", true)) {
        gPcc.replay.verified();
    } else {
        RwPageIo io;
        io.init();
        gPcc.replay.defer(io.nowUs() / 1000ull);
        io.close();
    }
    unlockPcc();
}

#endif // !ELDEN_DPU_PCC_HOST_TEST

} // namespace pcc
} // namespace elden_dpu
