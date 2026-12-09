/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Runtime PCIe0 ASPM L1-only controller for SM8750 + WCN7861 (17cb:110e).
 * Ported from PianoWifi/WifiAspm.h (UniXNU-xiaomipad8pro-lenzhang @ db63836a).
 *
 * Safety invariants:
 *  - Default OFF (elden-wifi-aspm=0, +0 B boot-args).
 *  - L1 only (LNKCTL bit 1 = 1, bit 0 L0s = 0); L1 substates (CLKREQ#/LTR/
 *    T_POWER_ON) are untouched and deferred to Phase L2b.
 *  - Link Status high half-word (W1C bits 15:14) is always written as 0.
 *  - Strict write order: Root Port -> Endpoint on enable; Endpoint -> Root Port
 *    on disable or rollback.
 *  - Post-enable readback verifies endpointId (!= 0xFFFFFFFF) and both LNKCTL
 *    registers; any mismatch triggers immediate rollback and boot-latched
 *    disable (`blocked = true`).
 *  - LTSSM sampling reads DesignWare PORT_DEBUG0 (0x728) bits[5:0] on Root Port
 *    DBI without waking the link (0x11 = L0, 0x14 = L1 idle).
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

namespace eldenwifi {

static constexpr uint32_t kAspmLinkCap = 0x0cu;
static constexpr uint32_t kAspmLinkCtl = 0x10u;
static constexpr uint32_t kAspmCapL1 = 1u << 11;
static constexpr uint32_t kAspmCtlMask = 3u;
static constexpr uint32_t kAspmCtlL1 = 2u;
static constexpr uint32_t kAspmPortDebug0 = 0x728u;
static constexpr uint32_t kAspmLtssmMask = 0x3fu;
static constexpr uint32_t kAspmLtssmL0 = 0x11u;
static constexpr uint32_t kAspmLtssmL1Idle = 0x14u;

struct AspmIo {
    void *ctx;
    int (*rootRead)(void *ctx, uint32_t off, uint32_t *value);
    int (*rootWrite)(void *ctx, uint32_t off, uint32_t value);
    int (*endpointRead)(void *ctx, uint32_t off, uint32_t *value);
    int (*endpointWrite)(void *ctx, uint32_t off, uint32_t value);
};

enum AspmOutcome : uint32_t {
    kAspmNone = 0u,
    kAspmOn = 1u,
    kAspmOff = 2u,
    kAspmUnsupported = 3u,
    kAspmFailed = 4u,
    kAspmNoLink = 5u,
};

static inline const char *aspmOutcomeName(uint32_t o)
{
    switch (o) {
    case kAspmOn: return "on";
    case kAspmOff: return "off";
    case kAspmUnsupported: return "unsupported";
    case kAspmFailed: return "failed";
    case kAspmNoLink: return "no-link";
    default: return "none";
    }
}

struct AspmState {
    uint32_t applied;
    uint32_t blocked;
    uint32_t refused;
    uint32_t last;
    uint32_t changes;
    uint32_t failures;
    uint32_t rootCap;
    uint32_t endpointCap;
    uint32_t rootCtl;
    uint32_t endpointCtl;
    uint32_t lastLtssm;
    uint64_t samples;
    uint64_t l1;
    uint64_t l0;
    uint64_t other;
};

static inline uint32_t aspmCtlWord(uint32_t dword, bool l1)
{
    return (dword & 0xffffu & ~kAspmCtlMask) | (l1 ? kAspmCtlL1 : 0u);
}

static inline void aspmNewPass(AspmState &s)
{
    s.applied = 0u;
    s.refused = 0u;
    s.last = kAspmNone;
    s.lastLtssm = 0u;
}

static inline bool aspmDue(AspmState &s, bool want)
{
    if (!want) s.refused = 0u;
    if (want == (s.applied != 0u)) return false;
    if (want && (s.blocked != 0u || s.refused != 0u)) return false;
    return true;
}

static inline void aspmRootOff(AspmState &s, const AspmIo &io, uint32_t rootExp)
{
    if (!s.applied || !rootExp || !io.rootRead || !io.rootWrite) {
        s.applied = 0u;
        return;
    }
    uint32_t dw = 0u;
    if (io.rootRead(io.ctx, rootExp + kAspmLinkCtl, &dw) == 0) {
        (void)io.rootWrite(io.ctx, rootExp + kAspmLinkCtl, aspmCtlWord(dw, false));
        uint32_t after = 0u;
        if (io.rootRead(io.ctx, rootExp + kAspmLinkCtl, &after) == 0) {
            s.rootCtl = after & 0xffffu;
        }
    }
    s.applied = 0u;
}

static inline uint32_t aspmApply(AspmState &s, const AspmIo &io, uint32_t rootExp,
                                 uint32_t endpointExp, uint32_t endpointId, bool want)
{
    uint32_t curId = 0xffffffffu;
    if (!rootExp || !endpointExp || !endpointId || endpointId == 0xffffffffu ||
        !io.rootRead || !io.rootWrite || !io.endpointRead || !io.endpointWrite ||
        io.endpointRead(io.ctx, 0u, &curId) != 0 || curId != endpointId) {
        aspmRootOff(s, io, rootExp);
        s.applied = 0u;
        if (want) s.refused = 1u;
        s.last = kAspmNoLink;
        return s.last;
    }
    uint32_t rCap = 0u, eCap = 0u, rDw = 0u, eDw = 0u;
    if (io.rootRead(io.ctx, rootExp + kAspmLinkCap, &rCap) != 0 ||
        io.endpointRead(io.ctx, endpointExp + kAspmLinkCap, &eCap) != 0 ||
        io.rootRead(io.ctx, rootExp + kAspmLinkCtl, &rDw) != 0 ||
        io.endpointRead(io.ctx, endpointExp + kAspmLinkCtl, &eDw) != 0) {
        aspmRootOff(s, io, rootExp);
        s.applied = 0u;
        if (want) s.refused = 1u;
        s.last = kAspmNoLink;
        return s.last;
    }
    s.rootCap = rCap;
    s.endpointCap = eCap;
    s.rootCtl = rDw & 0xffffu;
    s.endpointCtl = eDw & 0xffffu;

    if (want) {
        if (!(s.rootCap & kAspmCapL1) || !(s.endpointCap & kAspmCapL1)) {
            s.refused = 1u;
            s.last = kAspmUnsupported;
            return s.last;
        }
        /* PCIe spec order for enable: Root Port (upstream) first, then Endpoint. */
        const int rwRc = io.rootWrite(io.ctx, rootExp + kAspmLinkCtl, aspmCtlWord(rDw, true));
        const int ewRc = (rwRc == 0)
            ? io.endpointWrite(io.ctx, endpointExp + kAspmLinkCtl, aspmCtlWord(eDw, true))
            : -1;
        uint32_t rAfter = 0u, eAfter = 0u, idAfter = 0xffffffffu;
        const int rrRc = io.rootRead(io.ctx, rootExp + kAspmLinkCtl, &rAfter);
        const int idRc = io.endpointRead(io.ctx, 0u, &idAfter);
        const int erRc = (idRc == 0 && idAfter == endpointId)
            ? io.endpointRead(io.ctx, endpointExp + kAspmLinkCtl, &eAfter)
            : -1;
        if (rrRc == 0) s.rootCtl = rAfter & 0xffffu;
        if (erRc == 0) s.endpointCtl = eAfter & 0xffffu;
        if (rwRc == 0 && ewRc == 0 && rrRc == 0 && idRc == 0 && erRc == 0 &&
            idAfter == endpointId && idAfter != 0xffffffffu &&
            (s.rootCtl & kAspmCtlMask) == kAspmCtlL1 &&
            (s.endpointCtl & kAspmCtlMask) == kAspmCtlL1) {
            s.applied = 1u;
            ++s.changes;
            s.last = kAspmOn;
            return s.last;
        }
        /* Immediate rollback: Endpoint first (if answering), then Root Port; boot-latch off. */
        if (idRc == 0 && idAfter == endpointId) {
            (void)io.endpointWrite(io.ctx, endpointExp + kAspmLinkCtl, aspmCtlWord(s.endpointCtl, false));
        }
        (void)io.rootWrite(io.ctx, rootExp + kAspmLinkCtl, aspmCtlWord(s.rootCtl, false));
        if (io.rootRead(io.ctx, rootExp + kAspmLinkCtl, &rAfter) == 0) s.rootCtl = rAfter & 0xffffu;
        if (idRc == 0 && idAfter == endpointId &&
            io.endpointRead(io.ctx, endpointExp + kAspmLinkCtl, &eAfter) == 0) {
            s.endpointCtl = eAfter & 0xffffu;
        }
        s.applied = 0u;
        s.blocked = 1u;
        ++s.failures;
        s.last = kAspmFailed;
        return s.last;
    }

    /* PCIe spec order for disable: Endpoint first, then Root Port (upstream). */
    (void)io.endpointWrite(io.ctx, endpointExp + kAspmLinkCtl, aspmCtlWord(eDw, false));
    (void)io.rootWrite(io.ctx, rootExp + kAspmLinkCtl, aspmCtlWord(rDw, false));
    uint32_t eAfter = 0u, rAfter = 0u;
    if (io.endpointRead(io.ctx, endpointExp + kAspmLinkCtl, &eAfter) == 0) s.endpointCtl = eAfter & 0xffffu;
    if (io.rootRead(io.ctx, rootExp + kAspmLinkCtl, &rAfter) == 0) s.rootCtl = rAfter & 0xffffu;
    s.applied = 0u;
    ++s.changes;
    s.last = kAspmOff;
    return s.last;
}

static inline void aspmSample(AspmState &s, uint32_t portDebug0)
{
    const uint32_t st = portDebug0 & kAspmLtssmMask;
    s.lastLtssm = st;
    ++s.samples;
    if (st == kAspmLtssmL1Idle) ++s.l1;
    else if (st == kAspmLtssmL0) ++s.l0;
    else ++s.other;
}

}  // namespace eldenwifi
