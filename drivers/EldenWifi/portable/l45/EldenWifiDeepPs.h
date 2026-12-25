/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Wave 47 Pack #33: Wi-Fi WCN7861 Deep Standby Power-Save State Machines
 *  - Tier 2: Screen-off idle MHI DEV_WAKE release (M1 -> M2) with strict
 *            wake-before-touch M0 restoration and timeout boot-latch.
 *  - Tier 3: PCIe0 L1 PM Substates (Extended Cap 0x001E: L1.1 / L1.2)
 *            following PCIe Base Spec §5.5.4 ordering, LTR gating, readback
 *            verification, immediate rollback, and boot-latch.
 *
 * Safety invariants:
 *  - Default OFF (elden-wifi-deep-ps=0, +0 B boot-args).
 *  - Pure scalar C++17: 0 FP/SIMD, 0 global constructors (__mod_init_func),
 *    minimal stack frame (<= 512 B).
 *  - L0s bit 0 is strictly forbidden; W1C high 16-bit Link/Dev Status is
 *    always written as 0.
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

namespace eldenwifi {

/* --------------------------------------------------------------------------
 * Tier 2: Screen-Off Idle MHI DEV_WAKE Release (M0 -> M1 -> M2) & M0 Wake
 * -------------------------------------------------------------------------- */
static constexpr uint32_t kMhiDeepPsStateM0 = 2u;
static constexpr uint32_t kMhiDeepPsStateM2 = 4u;
static constexpr uint32_t kMhiDeepPsIdleDelayMs = 500u;
static constexpr uint32_t kMhiDeepPsWakeTimeoutMs = 200u;

struct MhiWakeIo {
    void *ctx;
    bool (*devWake)(void *ctx, bool on);
    void (*setState)(void *ctx, uint32_t state);
    uint32_t (*readState)(void *ctx);
    bool (*isDead)(void *ctx);
    uint64_t (*nowMs)(void *ctx);
    void (*sleepMs)(void *ctx, unsigned ms);
    void (*drainEvents)(void *ctx);
};

struct MhiWakeState {
    uint32_t released;
    uint32_t inM2;
    uint32_t waking;
    uint32_t blocked;
    uint32_t sleepEntries;
    uint32_t m2Entries;
    uint32_t wakes;
    uint32_t wakeTimeouts;
    uint32_t lastWakeMs;
    uint32_t maxWakeMs;
    uint32_t lastState;
    uint64_t lastActivityMs;
};

static inline void mhiDeepPsReset(MhiWakeState &s, uint64_t nowMs)
{
    s.released = 0u;
    s.inM2 = 0u;
    s.waking = 0u;
    s.blocked = 0u;
    s.sleepEntries = 0u;
    s.m2Entries = 0u;
    s.wakes = 0u;
    s.wakeTimeouts = 0u;
    s.lastWakeMs = 0u;
    s.maxWakeMs = 0u;
    s.lastState = kMhiDeepPsStateM0;
    s.lastActivityMs = nowMs;
}

static inline bool mhiDeepPsCanSleep(const MhiWakeState &s, bool enabled, bool scrOff,
                                     bool stationIdle, bool activeWork, uint64_t nowMs,
                                     uint32_t idleDelayMs)
{
    if (!enabled || s.blocked || s.waking || s.released || s.inM2) return false;
    if (!scrOff || !stationIdle || activeWork) return false;
    if (nowMs < s.lastActivityMs) return false;
    return (nowMs - s.lastActivityMs) >= (uint64_t)idleDelayMs;
}

static inline bool mhiDeepPsReleaseWake(MhiWakeState &s, const MhiWakeIo &io)
{
    if (s.blocked || s.waking || s.released || !io.devWake) return false;
    if (!io.devWake(io.ctx, false)) return false;
    s.released = 1u;
    ++s.sleepEntries;
    return true;
}

/* Returns true when M1 was answered with M2 in deep-PS sleep mode (caller must
 * NOT bounce DEV_WAKE back to true). Returns false to keep baseline bounce. */
static inline bool mhiDeepPsOnM1(MhiWakeState &s, const MhiWakeIo &io, bool allowSleep)
{
    if (!allowSleep || s.blocked || s.waking || !s.released || !io.setState) return false;
    io.setState(io.ctx, kMhiDeepPsStateM2);
    s.inM2 = 1u;
    s.lastState = kMhiDeepPsStateM2;
    ++s.m2Entries;
    return true;
}

/* Strict wake-before-touch guard: re-asserts DEV_WAKE=1 and polls until M0
 * before any BAR0/TCL/WMI/QRTR access or screen-on resume. Boot-latches
 * `blocked = 1` on timeout or chip-dead so sleep is never re-entered. */
static inline bool mhiDeepPsEnsureAwake(MhiWakeState &s, const MhiWakeIo &io, uint32_t timeoutMs)
{
    if (!s.released && !s.inM2) return true;
    /* R1-WIFI-05: Nested re-entry while wake is still in progress must NOT report chip awake. */
    if (s.waking) return false;
    s.waking = 1u;
    const uint64_t began = io.nowMs ? io.nowMs(io.ctx) : 0ull;
    if (io.devWake) (void)io.devWake(io.ctx, true);
    bool ok = false;
    uint32_t st = 0xffu;
    for (unsigned step = 0u; step <= timeoutMs; ++step) {
        if (io.drainEvents) io.drainEvents(io.ctx);
        if (io.isDead && io.isDead(io.ctx)) {
            st = 0xffu;
            break;
        }
        st = io.readState ? io.readState(io.ctx) : kMhiDeepPsStateM0;
        s.lastState = st;
        if (st == kMhiDeepPsStateM0) {
            ok = true;
            break;
        }
        const uint64_t now = io.nowMs ? io.nowMs(io.ctx) : began + step;
        if (now >= began && (now - began) >= (uint64_t)timeoutMs) break;
        if (io.sleepMs) io.sleepMs(io.ctx, 1u);
    }
    const uint64_t ended = io.nowMs ? io.nowMs(io.ctx) : began;
    const uint32_t elapsed = (ended >= began) ? (uint32_t)(ended - began) : 0u;
    s.released = 0u;
    s.inM2 = 0u;
    s.waking = 0u;
    s.lastActivityMs = ended;
    if (ok) {
        ++s.wakes;
        s.lastWakeMs = elapsed;
        if (elapsed > s.maxWakeMs) s.maxWakeMs = elapsed;
        return true;
    }
    s.blocked = 1u;
    ++s.wakeTimeouts;
    return false;
}

/* --------------------------------------------------------------------------
 * Tier 3: PCIe0 L1 PM Substates (Extended Cap 0x001E: L1.1 / L1.2)
 * -------------------------------------------------------------------------- */
static constexpr uint32_t kL1ssExtCapId = 0x001eu;
static constexpr uint32_t kL1ssCapOff = 0x04u;
static constexpr uint32_t kL1ssCtl1Off = 0x08u;
static constexpr uint32_t kL1ssCtl2Off = 0x0cu;

static constexpr uint32_t kL1ssCapPcipmL12 = 1u << 0;
static constexpr uint32_t kL1ssCapPcipmL11 = 1u << 1;
static constexpr uint32_t kL1ssCapAspmL12 = 1u << 2;
static constexpr uint32_t kL1ssCapAspmL11 = 1u << 3;
static constexpr uint32_t kL1ssCapSupported = 1u << 4;
static constexpr uint32_t kL1ssCtl1EnMask = 0x0fu;
static constexpr uint32_t kL1ssCtl1CmShift = 8u;
static constexpr uint32_t kL1ssCtl1CmMask = 0xff00u;
static constexpr uint32_t kL1ssCtl1LtrValShift = 16u;
static constexpr uint32_t kL1ssCtl1LtrValMask = 0x03ff0000u;
static constexpr uint32_t kL1ssCtl1LtrScaleShift = 29u;
static constexpr uint32_t kL1ssCtl1LtrScaleMask = 0xe0000000u;

static constexpr uint32_t kL1ssPcieLinkCap = 0x0cu;
static constexpr uint32_t kL1ssPcieLinkCtl = 0x10u;
static constexpr uint32_t kL1ssPcieDevCap2 = 0x24u;
static constexpr uint32_t kL1ssPcieDevCtl2 = 0x28u;
static constexpr uint32_t kL1ssLinkCapClkpm = 1u << 18;
static constexpr uint32_t kL1ssLinkCtlClkreq = 1u << 8;
static constexpr uint32_t kL1ssDevCap2Ltr = 1u << 11;
static constexpr uint32_t kL1ssDevCtl2LtrEn = 1u << 10;
static constexpr uint32_t kL1ssAspmCtlMask = 3u;
static constexpr uint32_t kL1ssAspmCtlL1 = 2u;

struct L1ssIo {
    void *ctx;
    int (*rootRead)(void *ctx, uint32_t off, uint32_t *value);
    int (*rootWrite)(void *ctx, uint32_t off, uint32_t value);
    int (*endpointRead)(void *ctx, uint32_t off, uint32_t *value);
    int (*endpointWrite)(void *ctx, uint32_t off, uint32_t value);
};

enum L1ssOutcome : uint32_t {
    kL1ssNone = 0u,
    kL1ssOn = 1u,
    kL1ssOff = 2u,
    kL1ssUnsupported = 3u,
    kL1ssFailed = 4u,
    kL1ssNoLink = 5u,
};

static inline const char *l1ssOutcomeName(uint32_t o)
{
    switch (o) {
    case kL1ssOn: return "on";
    case kL1ssOff: return "off";
    case kL1ssUnsupported: return "unsupported";
    case kL1ssFailed: return "failed";
    case kL1ssNoLink: return "no-link";
    default: return "none";
    }
}

struct L1ssState {
    uint32_t applied;
    uint32_t blocked;
    uint32_t refused;
    uint32_t last;
    uint32_t changes;
    uint32_t failures;
    uint32_t rootCap;
    uint32_t endpointCap;
    uint32_t rootCtl1;
    uint32_t endpointCtl1;
    uint32_t enabledBits;
    uint32_t clkreqSet;
};

static inline void l1ssNewPass(L1ssState &s)
{
    s.applied = 0u;
    s.refused = 0u;
    s.last = kL1ssNone;
    s.enabledBits = 0u;
    s.clkreqSet = 0u;
}

static inline bool l1ssDue(L1ssState &s, bool want)
{
    if (!want) s.refused = 0u;
    if (want == (s.applied != 0u)) return false;
    if (want && (s.blocked != 0u || s.refused != 0u)) return false;
    return true;
}

static inline uint32_t l1ssTpwrUs(uint32_t scale, uint32_t val)
{
    const uint32_t mult = (scale == 0u) ? 2u : (scale == 1u) ? 10u : 100u;
    return val * mult;
}

static inline uint32_t l1ssLinkCtlWord(uint32_t dw, bool l1, bool clkreq)
{
    uint32_t v = (dw & 0xffffu) & ~kL1ssAspmCtlMask;
    if (l1) v |= kL1ssAspmCtlL1;
    if (clkreq) v |= kL1ssLinkCtlClkreq;
    else v &= ~kL1ssLinkCtlClkreq;
    return v;
}

static inline void l1ssRootOff(L1ssState &s, const L1ssIo &io, uint32_t rootL1ss)
{
    if (!s.applied || rootL1ss < 0x100u || rootL1ss > 0xff0u || !io.rootRead || !io.rootWrite) {
        s.applied = 0u;
        s.enabledBits = 0u;
        return;
    }
    uint32_t ctl1 = 0u;
    if (io.rootRead(io.ctx, rootL1ss + kL1ssCtl1Off, &ctl1) == 0 && (ctl1 & kL1ssCtl1EnMask)) {
        (void)io.rootWrite(io.ctx, rootL1ss + kL1ssCtl1Off, ctl1 & ~kL1ssCtl1EnMask);
        uint32_t after = 0u;
        if (io.rootRead(io.ctx, rootL1ss + kL1ssCtl1Off, &after) == 0) s.rootCtl1 = after;
    }
    s.applied = 0u;
    s.enabledBits = 0u;
    s.clkreqSet = 0u;
}

static inline uint32_t l1ssApply(L1ssState &s, const L1ssIo &io, uint32_t rootExp,
                                 uint32_t epExp, uint32_t rootL1ss, uint32_t epL1ss,
                                 uint32_t endpointId, bool want, bool restoreL1)
{
    uint32_t curId = 0xffffffffu;
    if (!rootExp || !epExp || rootL1ss < 0x100u || rootL1ss > 0xff0u ||
        epL1ss < 0x100u || epL1ss > 0xff0u || !endpointId || endpointId == 0xffffffffu ||
        !io.rootRead || !io.rootWrite || !io.endpointRead || !io.endpointWrite ||
        io.endpointRead(io.ctx, 0u, &curId) != 0 || curId != endpointId) {
        l1ssRootOff(s, io, rootL1ss);
        if (want) s.refused = 1u;
        s.last = kL1ssNoLink;
        return s.last;
    }
    uint32_t rCap = 0u, eCap = 0u, rCtl1 = 0u, eCtl1 = 0u;
    uint32_t rLnk = 0u, eLnk = 0u, eLnkCap = 0u;
    if (io.rootRead(io.ctx, rootL1ss + kL1ssCapOff, &rCap) != 0 ||
        io.endpointRead(io.ctx, epL1ss + kL1ssCapOff, &eCap) != 0 ||
        io.rootRead(io.ctx, rootL1ss + kL1ssCtl1Off, &rCtl1) != 0 ||
        io.endpointRead(io.ctx, epL1ss + kL1ssCtl1Off, &eCtl1) != 0 ||
        io.rootRead(io.ctx, rootExp + kL1ssPcieLinkCtl, &rLnk) != 0 ||
        io.endpointRead(io.ctx, epExp + kL1ssPcieLinkCtl, &eLnk) != 0 ||
        io.endpointRead(io.ctx, epExp + kL1ssPcieLinkCap, &eLnkCap) != 0) {
        l1ssRootOff(s, io, rootL1ss);
        if (want) s.refused = 1u;
        s.last = kL1ssNoLink;
        return s.last;
    }
    s.rootCap = rCap;
    s.endpointCap = eCap;
    s.rootCtl1 = rCtl1;
    s.endpointCtl1 = eCtl1;

    if (want) {
        if (!(rCap & kL1ssCapSupported) || !(eCap & kL1ssCapSupported) ||
            !(rCap & kL1ssCapAspmL11) || !(eCap & kL1ssCapAspmL11)) {
            s.refused = 1u;
            s.last = kL1ssUnsupported;
            return s.last;
        }
        uint32_t rDevCap2 = 0u, eDevCap2 = 0u, rDevCtl2 = 0u, eDevCtl2 = 0u;
        const bool haveLtrCap =
            (io.rootRead(io.ctx, rootExp + kL1ssPcieDevCap2, &rDevCap2) == 0) &&
            (io.endpointRead(io.ctx, epExp + kL1ssPcieDevCap2, &eDevCap2) == 0) &&
            ((rDevCap2 & kL1ssDevCap2Ltr) != 0u) &&
            ((eDevCap2 & kL1ssDevCap2Ltr) != 0u) &&
            (io.rootRead(io.ctx, rootExp + kL1ssPcieDevCtl2, &rDevCtl2) == 0) &&
            (io.endpointRead(io.ctx, epExp + kL1ssPcieDevCtl2, &eDevCtl2) == 0);
        const bool wantL12 = haveLtrCap &&
            ((rCap & kL1ssCapAspmL12) != 0u) && ((eCap & kL1ssCapAspmL12) != 0u);

        uint32_t enBits = kL1ssCapAspmL11;
        if ((rCap & kL1ssCapPcipmL11) && (eCap & kL1ssCapPcipmL11)) enBits |= kL1ssCapPcipmL11;
        if (wantL12) {
            enBits |= kL1ssCapAspmL12;
            if ((rCap & kL1ssCapPcipmL12) && (eCap & kL1ssCapPcipmL12)) enBits |= kL1ssCapPcipmL12;
        }

        /* Compute max(Common_Mode_Restore_Time) and max(T_POWER_ON) across both ports. */
        const uint32_t rCm = (rCap >> kL1ssCtl1CmShift) & 0xffu;
        const uint32_t eCm = (eCap >> kL1ssCtl1CmShift) & 0xffu;
        const uint32_t maxCm = (rCm > eCm) ? rCm : eCm;

        const uint32_t rScale = (rCap >> 16u) & 3u, rVal = (rCap >> 19u) & 0x1fu;
        const uint32_t eScale = (eCap >> 16u) & 3u, eVal = (eCap >> 19u) & 0x1fu;
        const uint32_t rUs = l1ssTpwrUs(rScale, rVal);
        const uint32_t eUs = l1ssTpwrUs(eScale, eVal);
        const uint32_t tpScale = (rUs >= eUs) ? rScale : eScale;
        const uint32_t tpVal = (rUs >= eUs) ? rVal : eVal;
        const uint32_t tpUs = (rUs >= eUs) ? rUs : eUs;
        const uint32_t ctl2Val = (tpVal << 3u) | tpScale;

        /* LTR L1.2 threshold in 1024 ns units (scale=2): max(tpUs + maxCm + 50, 150), <= 1023. */
        uint32_t ltrThUs = tpUs + maxCm + 50u;
        if (ltrThUs < 150u) ltrThUs = 150u;
        if (ltrThUs > 1023u) ltrThUs = 1023u;
        const uint32_t ltrField = (2u << kL1ssCtl1LtrScaleShift) | (ltrThUs << kL1ssCtl1LtrValShift);

        /* PCIe Spec §5.5.4: Step 1 - Disable ASPM L1 (EP first, then Root). */
        const bool epKeepClkreq = (eLnk & kL1ssLinkCtlClkreq) != 0u;
        int rc = io.endpointWrite(io.ctx, epExp + kL1ssPcieLinkCtl,
                                  l1ssLinkCtlWord(eLnk, false, epKeepClkreq));
        if (rc == 0) {
            rc = io.rootWrite(io.ctx, rootExp + kL1ssPcieLinkCtl,
                              l1ssLinkCtlWord(rLnk, false, false));
        }
        /* Step 2 - Enable LTR_EN (Root first, then EP) if L1.2 is requested. */
        if (rc == 0 && wantL12) {
            rc = io.rootWrite(io.ctx, rootExp + kL1ssPcieDevCtl2,
                              (rDevCtl2 & 0xffffu) | kL1ssDevCtl2LtrEn);
            if (rc == 0) {
                rc = io.endpointWrite(io.ctx, epExp + kL1ssPcieDevCtl2,
                                      (eDevCtl2 & 0xffffu) | kL1ssDevCtl2LtrEn);
            }
        }
        /* Step 3 - Program L1SS_CTL2 (T_POWER_ON) on Root then EP. */
        if (rc == 0 && wantL12) {
            rc = io.rootWrite(io.ctx, rootL1ss + kL1ssCtl2Off, ctl2Val);
            if (rc == 0) rc = io.endpointWrite(io.ctx, epL1ss + kL1ssCtl2Off, ctl2Val);
        }
        /* Step 4 - Program L1SS_CTL1 (CM_RESTORE_TIME + LTR threshold + enables) Root -> EP. */
        uint32_t rNextCtl1 = (rCtl1 & ~(kL1ssCtl1EnMask | kL1ssCtl1CmMask)) |
                             (maxCm << kL1ssCtl1CmShift) | enBits;
        uint32_t eNextCtl1 = (eCtl1 & ~kL1ssCtl1EnMask) | enBits;
        if (wantL12) {
            rNextCtl1 = (rNextCtl1 & ~(kL1ssCtl1LtrValMask | kL1ssCtl1LtrScaleMask)) | ltrField;
            eNextCtl1 = (eNextCtl1 & ~(kL1ssCtl1LtrValMask | kL1ssCtl1LtrScaleMask)) | ltrField;
        }
        if (rc == 0) rc = io.rootWrite(io.ctx, rootL1ss + kL1ssCtl1Off, rNextCtl1);
        if (rc == 0) rc = io.endpointWrite(io.ctx, epL1ss + kL1ssCtl1Off, eNextCtl1);

        /* Step 5 - Re-enable ASPM L1 (+ CLKREQ_EN on EP if CLKPM supported): Root -> EP. */
        const bool setClkreq = ((eLnkCap & kL1ssLinkCapClkpm) != 0u);
        if (rc == 0) {
            rc = io.rootWrite(io.ctx, rootExp + kL1ssPcieLinkCtl,
                              l1ssLinkCtlWord(rLnk, true, false));
        }
        if (rc == 0) {
            rc = io.endpointWrite(io.ctx, epExp + kL1ssPcieLinkCtl,
                                  l1ssLinkCtlWord(eLnk, true, setClkreq || epKeepClkreq));
        }

        /* Step 6 - Post-enable readback verification. */
        uint32_t idAfter = 0xffffffffu, rCtl1After = 0u, eCtl1After = 0u;
        uint32_t rLnkAfter = 0u, eLnkAfter = 0u;
        const int idRc = io.endpointRead(io.ctx, 0u, &idAfter);
        const int r1Rc = io.rootRead(io.ctx, rootL1ss + kL1ssCtl1Off, &rCtl1After);
        const int e1Rc = (idRc == 0 && idAfter == endpointId)
            ? io.endpointRead(io.ctx, epL1ss + kL1ssCtl1Off, &eCtl1After) : -1;
        const int rlRc = io.rootRead(io.ctx, rootExp + kL1ssPcieLinkCtl, &rLnkAfter);
        const int elRc = (idRc == 0 && idAfter == endpointId)
            ? io.endpointRead(io.ctx, epExp + kL1ssPcieLinkCtl, &eLnkAfter) : -1;
        if (r1Rc == 0) s.rootCtl1 = rCtl1After;
        if (e1Rc == 0) s.endpointCtl1 = eCtl1After;

        if (rc == 0 && idRc == 0 && r1Rc == 0 && e1Rc == 0 && rlRc == 0 && elRc == 0 &&
            idAfter == endpointId && idAfter != 0xffffffffu &&
            (rCtl1After & kL1ssCtl1EnMask) == enBits &&
            (eCtl1After & kL1ssCtl1EnMask) == enBits &&
            (rLnkAfter & kL1ssAspmCtlMask) == kL1ssAspmCtlL1 &&
            (eLnkAfter & kL1ssAspmCtlMask) == kL1ssAspmCtlL1) {
            s.applied = 1u;
            s.enabledBits = enBits;
            s.clkreqSet = (setClkreq && !epKeepClkreq) ? 1u : 0u;
            ++s.changes;
            s.last = kL1ssOn;
            return s.last;
        }

        /* Immediate rollback + boot-latch disable. */
        if (idRc == 0 && idAfter == endpointId) {
            (void)io.endpointWrite(io.ctx, epExp + kL1ssPcieLinkCtl,
                                   l1ssLinkCtlWord(eLnk, false, epKeepClkreq));
            (void)io.endpointWrite(io.ctx, epL1ss + kL1ssCtl1Off, eCtl1 & ~kL1ssCtl1EnMask);
        }
        (void)io.rootWrite(io.ctx, rootExp + kL1ssPcieLinkCtl,
                           l1ssLinkCtlWord(rLnk, false, false));
        (void)io.rootWrite(io.ctx, rootL1ss + kL1ssCtl1Off, rCtl1 & ~kL1ssCtl1EnMask);
        if (restoreL1 && idRc == 0 && idAfter == endpointId) {
            (void)io.rootWrite(io.ctx, rootExp + kL1ssPcieLinkCtl,
                               l1ssLinkCtlWord(rLnk, true, false));
            (void)io.endpointWrite(io.ctx, epExp + kL1ssPcieLinkCtl,
                                   l1ssLinkCtlWord(eLnk, true, epKeepClkreq));
        }
        s.applied = 0u;
        s.enabledBits = 0u;
        s.clkreqSet = 0u;
        s.blocked = 1u;
        ++s.failures;
        s.last = kL1ssFailed;
        return s.last;
    }

    /* Disable L1SS (EP first, then Root) and restore baseline ASPM L1 if requested. */
    const bool keepClkreq = ((eLnk & kL1ssLinkCtlClkreq) != 0u) && (s.clkreqSet == 0u);
    (void)io.endpointWrite(io.ctx, epExp + kL1ssPcieLinkCtl,
                           l1ssLinkCtlWord(eLnk, false, keepClkreq));
    (void)io.rootWrite(io.ctx, rootExp + kL1ssPcieLinkCtl,
                       l1ssLinkCtlWord(rLnk, false, false));
    (void)io.endpointWrite(io.ctx, epL1ss + kL1ssCtl1Off, eCtl1 & ~kL1ssCtl1EnMask);
    (void)io.rootWrite(io.ctx, rootL1ss + kL1ssCtl1Off, rCtl1 & ~kL1ssCtl1EnMask);
    if (restoreL1) {
        (void)io.rootWrite(io.ctx, rootExp + kL1ssPcieLinkCtl,
                           l1ssLinkCtlWord(rLnk, true, false));
        (void)io.endpointWrite(io.ctx, epExp + kL1ssPcieLinkCtl,
                               l1ssLinkCtlWord(eLnk, true, keepClkreq));
    }
    uint32_t rAfter = 0u, eAfter = 0u;
    if (io.rootRead(io.ctx, rootL1ss + kL1ssCtl1Off, &rAfter) == 0) s.rootCtl1 = rAfter;
    if (io.endpointRead(io.ctx, epL1ss + kL1ssCtl1Off, &eAfter) == 0) s.endpointCtl1 = eAfter;
    s.applied = 0u;
    s.enabledBits = 0u;
    s.clkreqSet = 0u;
    ++s.changes;
    s.last = kL1ssOff;
    return s.last;
}

}  // namespace eldenwifi
