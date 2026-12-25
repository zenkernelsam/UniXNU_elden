/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Goal 13 Sprint 13A:
 *   1. TB322FC-verified adaptive polling tiers (port of legion-y700-gen4-macos
 *      WifiPollAdapt.h, silicon-verified P5a/P5b on TB322FC).
 *   2. DesignWare iMSI-RX SleepWatch (port of onepluspad-2pro-macos WifiIrq.h)
 *      that supervises IRQ-driven thread_block sleeps and automatically recovers
 *      if an MSI is ever lost.
 *
 * Pure scalar C++17: 0 FP/SIMD, 0 global constructors (__mod_init_func).
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

namespace eldenwifi {

/* ---- Adaptive poll interval controller (TB322FC P5a/P5b) ---- */
static constexpr uint32_t kPollBurstUs      = 250u;
static constexpr uint32_t kPollAwdlUs       = 500u;
static constexpr uint32_t kPollWarmUs       = 1000u;
static constexpr uint32_t kPollCoolUs       = 2000u;
static constexpr uint32_t kPollIdleUs       = 6000u;
static constexpr uint32_t kPollScreenOffUs  = 15000u;

static constexpr uint64_t kPollBurstHoldMs  = 40ull;
static constexpr uint64_t kPollWarmHoldMs   = 300ull;
static constexpr uint64_t kPollCoolHoldMs   = 2000ull;

struct PollAdaptState {
    uint32_t enabled;          /* 1 = adaptive tiers active, 0 = fixed 5ms legacy */
    uint32_t lastUs;           /* last computed sleep interval (us) */
    uint64_t lastActivityMs;   /* timestamp of last RX/TX/WMI/MHI work */
    uint64_t burstHits;
    uint64_t warmHits;
    uint64_t coolHits;
    uint64_t idleHits;
    uint64_t screenOffHits;
};

static inline void pollAdaptReset(PollAdaptState &s, uint64_t nowMs, bool enabled)
{
    s.enabled = enabled ? 1u : 0u;
    s.lastUs = kPollWarmUs;
    s.lastActivityMs = nowMs;
    s.burstHits = 0;
    s.warmHits = 0;
    s.coolHits = 0;
    s.idleHits = 0;
    s.screenOffHits = 0;
}

static inline void pollAdaptNoteActivity(PollAdaptState &s, uint64_t nowMs)
{
    s.lastActivityMs = nowMs;
}

static inline uint32_t pollAdaptNextUs(PollAdaptState &s, uint64_t nowMs,
                                       bool hadWork, bool awdlOrScan, bool screenOff)
{
    if (hadWork) s.lastActivityMs = nowMs;
    if (!s.enabled) {
        s.lastUs = 5000u;
        return 5000u;
    }
    const uint64_t quietMs = (nowMs >= s.lastActivityMs) ? (nowMs - s.lastActivityMs) : 0ull;
    uint32_t us = kPollIdleUs;
    if (quietMs < kPollBurstHoldMs) {
        us = kPollBurstUs;
        ++s.burstHits;
    } else if (awdlOrScan) {
        us = kPollAwdlUs;
        ++s.warmHits;
    } else if (quietMs < kPollWarmHoldMs) {
        us = kPollWarmUs;
        ++s.warmHits;
    } else if (quietMs < kPollCoolHoldMs) {
        us = kPollCoolUs;
        ++s.coolHits;
    } else if (screenOff) {
        us = kPollScreenOffUs;
        ++s.screenOffHits;
    } else {
        us = kPollIdleUs;
        ++s.idleHits;
    }
    s.lastUs = us;
    return us;
}

/* ---- DesignWare iMSI-RX SleepWatch (onepluspad-2pro-macos WifiIrq.h) ----
 * Supervises thread_block sleeps driven by SPI 141 MSI:
 *  - When hardware MSI is healthy (irqCount > 0 and lostStreak < 3), allows
 *    long interrupt-driven sleeps up to kSleepMaxMs (capped by caller ceiling).
 *  - When a sleep times out without an MSI yet finds pending ring work,
 *    records a "lost MSI" and falls back to kSleepLostMs (or adaptive poll)
 *    until a real MSI arrives again.
 */
static constexpr uint32_t kSleepMaxMs    = 1000u;
static constexpr uint32_t kSleepLostMs   = 10u;
static constexpr uint32_t kSleepJudgedMs = 5u;

struct SleepWatchState {
    uint32_t irqActive;     /* 1 once real nonzero MSI vector observed */
    uint32_t lostStreak;    /* consecutive timeouts that found pending work */
    uint32_t totalIrqWakes;
    uint32_t totalTimeouts;
    uint32_t totalLostMsis;
    uint32_t fallbackActive;
};

static inline void sleepWatchReset(SleepWatchState &w)
{
    w.irqActive = 0;
    w.lostStreak = 0;
    w.totalIrqWakes = 0;
    w.totalTimeouts = 0;
    w.totalLostMsis = 0;
    w.fallbackActive = 0;
}

static inline uint32_t sleepWatchDecideUs(const SleepWatchState &w,
                                          uint32_t pollUs,
                                          uint32_t maxWaitMs,
                                          bool screenOff)
{
    if (!w.irqActive || w.fallbackActive) {
        return pollUs;
    }
    uint32_t capMs = maxWaitMs ? maxWaitMs : kSleepMaxMs;
    if (capMs > kSleepMaxMs) capMs = kSleepMaxMs;
    if (w.lostStreak > 0u && capMs > kSleepLostMs) capMs = kSleepLostMs;
    if (!screenOff && capMs > 200u) capMs = 200u;
    const uint32_t capUs = capMs * 1000u;
    return (capUs < pollUs) ? pollUs : capUs;
}

static inline void sleepWatchRecord(SleepWatchState &w, bool wokeByIrq,
                                    uint32_t sleptMs, bool foundWork)
{
    if (wokeByIrq) {
        w.irqActive = 1u;
        w.lostStreak = 0u;
        w.fallbackActive = 0u;
        ++w.totalIrqWakes;
        return;
    }
    ++w.totalTimeouts;
    if (w.irqActive && foundWork && sleptMs >= kSleepJudgedMs) {
        ++w.totalLostMsis;
        ++w.lostStreak;
        if (w.lostStreak >= 3u) w.fallbackActive = 1u;
    } else if (!foundWork && w.lostStreak > 0u) {
        /* Idle timeout with no pending work: do not escalate lost-MSI streak. */
    }
}

}  // namespace eldenwifi
