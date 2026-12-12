// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 47 Pack #21: Phase L3-0 read-only probe + L3-A LLCC ISLAND1 (SCID 12) safe unlock.
// Pure scalar ARM64 (-mgeneral-regs-only), 0 FP/SIMD, 0 __mod_init_func, stack <= 512 B.
// Strictly does NOT touch kDefaultIdleMode, PSCI apps-pc (0x0200c354), UCSI, or PMIC.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace eldenl3 {

enum Block : uint32_t {
  kOr = 0,
  kAnd = 1,
  kChannel0 = 2,
};

// SM8750 LLCC v6 physical bases (sm8750.dtsi:6362-6379)
static constexpr uint64_t kLlccOrBase = 0x26800000ull;   // Broadcast OR view (writes broadcast to all banks)
static constexpr uint64_t kLlccAndBase = 0x26c00000ull;  // Broadcast AND view (read-only)
static constexpr uint64_t kLlccCh0Base = 0x24800000ull;  // Channel 0 (COMMON_STATUS0 bank count)

// SCID 12 (ISLAND1) register offsets
static constexpr uint32_t kScid = 12u;
static constexpr uint32_t kHwInfo = 0x64000u;
static constexpr uint32_t kStatus0 = 0x6400cu;
static constexpr uint32_t kTrpStatus = kScid * 0x1000u + 4u;
static constexpr uint32_t kAttr0 = 0x41000u + 64u * kScid;
static constexpr uint32_t kAttr1 = kAttr0 + 8u;
static constexpr uint32_t kAttr2 = kAttr0 + 0x10u;
static constexpr uint32_t kAttr3 = kAttr0 + 0x14u;

// LLCC v6 gates and target values
static constexpr uint32_t kVersion6 = 0x06000000u;
static constexpr uint32_t kActiveBit = 1u << 0;
static constexpr uint32_t kReservedWays = 0x7fffffffu;
static constexpr uint32_t kBonusWays = 0x00000000u;
static constexpr uint32_t kMaxCapKib = 7936u;
static constexpr uint32_t kPriority = 7u;
static constexpr uint32_t kAttr2Want = (1u << 8) | (kPriority << 12);

constexpr uint32_t attr3For (uint32_t banks)
{
  return banks ? static_cast<uint32_t> ((static_cast<uint64_t> (kMaxCapKib) * 1024ull / banks) >> 6) : 0u;
}

static_assert (kLlccOrBase + kHwInfo == 0x26864000ull, "COMMON_HW_INFO");
static_assert (kLlccCh0Base + kStatus0 == 0x2486400cull, "COMMON_STATUS0");
static_assert (kLlccOrBase + kTrpStatus == 0x2680c004ull, "TRP_STATUS_12");
static_assert (kLlccOrBase + kAttr0 == 0x26841300ull, "TRP_ATTR0_12 OR");
static_assert (kLlccOrBase + kAttr1 == 0x26841308ull, "TRP_ATTR1_12 OR");
static_assert (kLlccOrBase + kAttr2 == 0x26841310ull, "TRP_ATTR2_12 OR");
static_assert (kLlccOrBase + kAttr3 == 0x26841314ull, "TRP_ATTR3_12 OR");
static_assert (kLlccAndBase + kAttr0 == 0x26c41300ull, "TRP_ATTR0_12 AND");
static_assert (kAttr2Want == 0x00007100u, "ATTR2 fixed-size + priority 7");
static_assert (attr3For (4u) == 31744u, "7936 KiB over 4 banks = 31744 lines");

// SM8750 APPS RSC DRV2 (0x16520000, read-only probe in L3-0)
static constexpr uint64_t kDrv2Base = 0x16520000ull;
static constexpr uint32_t kDrv2MapSize = 0x3000u;
static constexpr uint32_t kDrv2RscId = 0x000u;
static constexpr uint32_t kDrv2SolverCfg = 0x004u;
static constexpr uint32_t kDrv2PrntChldCfg = 0x00cu;
static constexpr uint32_t kDrv2IrqEnable = 0xd00u;
static constexpr uint32_t kDrv2IrqStatus = 0xd04u;
static constexpr uint32_t kDrv2TcsBase = 0xd00u;
static constexpr uint32_t kDrv2TcsStride = 0x2a0u;  // 672 B
static constexpr uint32_t kDrv2TcsControl = 0x24u;
static constexpr uint32_t kDrv2TcsStatus = 0x28u;
static constexpr uint32_t kDrv2TcsCmdEnable = 0x2cu;
static constexpr uint32_t kDrv2ProbeTcsCount = 7u;  // TCS 0..6

static_assert (kDrv2TcsBase + kDrv2ProbeTcsCount * kDrv2TcsStride <= kDrv2MapSize, "DRV2 TCS 0..6 fits in 0x3000");

// SM8750 AOP RPMh sleep stats SRAM (sm8750.dtsi:4060, read-only probe in L3-0)
static constexpr uint64_t kAopSramBase = 0x0c3f0000ull;
static constexpr uint32_t kAopStatsOffset = 0x48u;
static constexpr uint32_t kAopMapSize = 0x1000u;
static constexpr uint32_t kAopRecordStride = 0x40u;  // 64 B per SM8750 AOP record (Explore C verified)
static constexpr uint32_t kAopRecordCount = 3u;      // aosd (+0x00) / ddr (+0x40) / slot2 (+0x80)

static_assert (kAopSramBase + kAopStatsOffset == 0x0c3f0048ull, "AOP stats phys");
static_assert (kAopStatsOffset + kAopRecordCount * kAopRecordStride <= kAopMapSize, "AOP 64B records fit in 4KiB");

struct LlccIo {
  void *context;
  bool (*read) (void *context, Block block, uint32_t offset, uint32_t *value);
  bool (*write) (void *context, Block block, uint32_t offset, uint32_t value);
  void (*barrier) (void *context);
};

struct LlccReading {
  bool ok;
  uint32_t hwInfo;
  uint32_t status;
  uint32_t banks;
  uint32_t attrOr[4];
  uint32_t attrAnd[4];
};

enum LlccState : uint32_t {
  kNotAccessible = 0,
  kNotReserved = 1,
  kPartialReserved = 2,
  kReserved = 3,
};

enum LlccOutcome : uint32_t {
  kRefusedAccess = 0,
  kAlreadyReserved = 1,
  kRefusedActive = 2,
  kRefusedBanks = 3,
  kProgrammed = 4,
  kReadbackFailed = 5,
};

struct LlccProgram {
  LlccOutcome outcome;
  LlccReading before;
  LlccReading after;
  uint32_t banks;
  uint32_t writes;
  uint32_t badOffset;
  uint32_t badValue;
  uint32_t badExpect;
  bool wroteAttr2;
  bool wroteAttr3;
  bool restored;
  bool blocked;
};

struct Drv2TcsInfo {
  uint32_t control;
  uint32_t status;
  uint32_t cmdEnable;
};

struct Drv2Snapshot {
  bool ok;
  uint32_t rscId;
  uint32_t major;
  uint32_t minor;
  uint32_t solverCfg;
  uint32_t solverHw;
  uint32_t prntChldCfg;
  uint32_t numTcs;
  uint32_t ncmd;
  uint32_t irqEnable;
  uint32_t irqStatus;
  Drv2TcsInfo tcs[kDrv2ProbeTcsCount];
};

struct AopStatRecord {
  uint32_t statType;
  uint32_t count;
  uint64_t lastEntered;
  uint64_t lastExited;
  uint64_t accumulated;
};

struct AopSnapshot {
  bool ok;
  AopStatRecord rec[kAopRecordCount];
};

inline const char *stateName (LlccState s)
{
  switch (s) {
    case kNotAccessible: return "not_accessible";
    case kNotReserved: return "not_reserved";
    case kPartialReserved: return "partial_reserved";
    case kReserved: return "reserved";
  }
  return "unknown";
}

inline const char *outcomeName (LlccOutcome o)
{
  switch (o) {
    case kRefusedAccess: return "refused_access";
    case kAlreadyReserved: return "already_reserved";
    case kRefusedActive: return "refused_active";
    case kRefusedBanks: return "refused_banks";
    case kProgrammed: return "programmed";
    case kReadbackFailed: return "readback_failed";
  }
  return "unknown";
}

inline bool hwAccessible (uint32_t hwInfo)
{
  return (hwInfo >= kVersion6) && (hwInfo != 0xffffffffu);
}

inline LlccReading readLlcc (const LlccIo &io)
{
  LlccReading r = {};
  if (!io.read) { return r; }
  if (!io.read (io.context, kOr, kHwInfo, &r.hwInfo)) { return r; }
  if (!hwAccessible (r.hwInfo)) {
    r.ok = true;
    return r;
  }
  if (!io.read (io.context, kOr, kTrpStatus, &r.status)) { return r; }
  const uint32_t offsets[4] = {kAttr0, kAttr1, kAttr2, kAttr3};
  for (uint32_t i = 0; i < 4u; ++i) {
    if (!io.read (io.context, kOr, offsets[i], &r.attrOr[i])) { return r; }
    if (!io.read (io.context, kAnd, offsets[i], &r.attrAnd[i])) { return r; }
  }
  uint32_t status0 = 0;
  if (io.read (io.context, kChannel0, kStatus0, &status0)) {
    r.banks = status0 >> 28;
  }
  r.ok = true;
  return r;
}

inline LlccState judgeLlcc (const LlccReading &r)
{
  if (!r.ok || !hwAccessible (r.hwInfo)) { return kNotAccessible; }
  if ((r.attrOr[0] == kReservedWays) && (r.attrOr[1] == kBonusWays)) {
    return (r.attrAnd[0] == kReservedWays) ? kReserved : kPartialReserved;
  }
  return kNotReserved;
}

inline bool liveCheckLlcc (const LlccIo &io)
{
  if (!io.read) { return false; }
  uint32_t or0 = 0, and0 = 0, or1 = 0;
  if (!io.read (io.context, kOr, kAttr0, &or0)) { return false; }
  if (!io.read (io.context, kAnd, kAttr0, &and0)) { return false; }
  if (!io.read (io.context, kOr, kAttr1, &or1)) { return false; }
  return (or0 == kReservedWays) && (and0 == kReservedWays) && (or1 == kBonusWays);
}

inline LlccProgram programLlcc (const LlccIo &io)
{
  LlccProgram p = {};
  p.outcome = kRefusedAccess;
  p.blocked = true;
  p.before = readLlcc (io);
  const LlccState st = judgeLlcc (p.before);
  if (st == kNotAccessible) { return p; }
  if (st == kReserved) {
    p.after = p.before;
    p.banks = p.before.banks;
    p.outcome = kAlreadyReserved;
    p.blocked = false;
    return p;
  }
  if ((p.before.status & kActiveBit) != 0u) {
    p.outcome = kRefusedActive;
    p.blocked = true;
    return p;
  }
  if (!io.write) { return p; }

  const bool needAttr2 = (p.before.attrOr[2] == 0u);
  const bool needAttr3 = (p.before.attrOr[3] == 0u);
  p.banks = p.before.banks;
  if (needAttr3) {
    if (p.banks == 0u) {
      uint32_t status0 = 0;
      if (!io.read (io.context, kChannel0, kStatus0, &status0)) { return p; }
      p.banks = status0 >> 28;
    }
    if ((p.banks == 0u) || (p.banks > 15u)) {
      p.outcome = kRefusedBanks;
      p.blocked = true;
      return p;
    }
  }

  const uint32_t attr3Target = needAttr3 ? attr3For (p.banks) : 0u;
  bool failed = false;
  auto recordFail = [&] (uint32_t off, uint32_t val, uint32_t expect) {
    if (!failed) {
      p.badOffset = off;
      p.badValue = val;
      p.badExpect = expect;
    }
    failed = true;
  };

  p.writes++;
  if (!io.write (io.context, kOr, kAttr0, kReservedWays)) { recordFail (kAttr0, 0xffffffffu, kReservedWays); }
  p.writes++;
  if (!io.write (io.context, kOr, kAttr1, kBonusWays)) { recordFail (kAttr1, 0xffffffffu, kBonusWays); }
  if (needAttr2) {
    p.wroteAttr2 = true;
    p.writes++;
    if (!io.write (io.context, kOr, kAttr2, kAttr2Want)) { recordFail (kAttr2, 0xffffffffu, kAttr2Want); }
  }
  if (needAttr3) {
    p.wroteAttr3 = true;
    p.writes++;
    if (!io.write (io.context, kOr, kAttr3, attr3Target)) { recordFail (kAttr3, 0xffffffffu, attr3Target); }
  }
  if (io.barrier) { io.barrier (io.context); }

  p.after = readLlcc (io);
  if (!p.after.ok) { recordFail (kAttr0, 0xffffffffu, kReservedWays); }
  if (p.after.attrOr[0] != kReservedWays) { recordFail (kAttr0, p.after.attrOr[0], kReservedWays); }
  if (p.after.attrAnd[0] != kReservedWays) { recordFail (kAttr0, p.after.attrAnd[0], kReservedWays); }
  if (p.after.attrOr[1] != kBonusWays) { recordFail (kAttr1, p.after.attrOr[1], kBonusWays); }
  if (needAttr2 && (p.after.attrOr[2] != kAttr2Want)) { recordFail (kAttr2, p.after.attrOr[2], kAttr2Want); }
  if (needAttr3 && (p.after.attrOr[3] != attr3Target)) { recordFail (kAttr3, p.after.attrOr[3], attr3Target); }

  if (!failed) {
    p.outcome = kProgrammed;
    p.blocked = false;
    return p;
  }

  // Immediate reverse-order rollback: ATTR3 -> ATTR2 -> ATTR1 -> ATTR0, latch blocked=true.
  p.outcome = kReadbackFailed;
  p.blocked = true;
  if (needAttr3) { io.write (io.context, kOr, kAttr3, p.before.attrOr[3]); }
  if (needAttr2) { io.write (io.context, kOr, kAttr2, p.before.attrOr[2]); }
  io.write (io.context, kOr, kAttr1, p.before.attrOr[1]);
  io.write (io.context, kOr, kAttr0, p.before.attrOr[0]);
  if (io.barrier) { io.barrier (io.context); }

  const LlccReading back = readLlcc (io);
  p.restored = back.ok &&
               (back.attrOr[0] == p.before.attrOr[0]) &&
               (back.attrOr[1] == p.before.attrOr[1]) &&
               (back.attrOr[2] == p.before.attrOr[2]) &&
               (back.attrOr[3] == p.before.attrOr[3]);
  p.after = back;
  return p;
}

inline char sanitizeAscii (uint8_t c)
{
  return (c >= 0x20u && c <= 0x7eu) ? static_cast<char> (c) : '.';
}

// Wave 47 Pack #28: TZ-Safe L3-0 read-only probe sub-modes.
// Retail TB322FC blocks raw NS-EL1 LLCC broadcast MMIO (0x26864000 / 0x26841300)
// via Gunyah Stage-2 / XPU. Split probes into non-coupled modes with 0 LLCC MMIO.
enum ProbeMode : uint32_t {
  kProbeOff = 0u,
  kProbeAopOnly = 1u,      // Read-only AOP RPMh Sleep Stats SRAM (0x0c3f0048) only
  kProbeAopAndDrv2 = 2u,   // Read-only AOP (0x0c3f0048) + APPS RSC DRV2 (0x16520000)
  kProbeDrv2Only = 3u,     // Read-only APPS RSC DRV2 (0x16520000) only
};

static constexpr uint32_t kProbeWaitStepMs = 500u;
static constexpr uint32_t kProbeWaitMaxMs = 45000u;
static constexpr uint32_t kProbePostCdcSettleMs = 1000u;
static constexpr uint32_t kProbeFallbackDelayMs = 15000u;

inline bool probeWantsAop (uint32_t mode)
{
  return (mode == kProbeAopOnly) || (mode == kProbeAopAndDrv2);
}

inline bool probeWantsDrv2 (uint32_t mode)
{
  return (mode == kProbeAopAndDrv2) || (mode == kProbeDrv2Only);
}

inline bool probeWantsLlcc (uint32_t)
{
  return false;
}

inline const char *probeModeName (uint32_t mode)
{
  switch (mode) {
    case kProbeOff: return "off";
    case kProbeAopOnly: return "aop_only";
    case kProbeAopAndDrv2: return "aop_and_drv2";
    case kProbeDrv2Only: return "drv2_only";
    default: return "unknown";
  }
}

// -----------------------------------------------------------------------------
// Wave 47 Pack #37: Phase L3-B Empty-Set DRV2 SLEEP/WAKE TCS + 7-Gate TZ-Safe + AOP 64 B Delta
// Rebased onto b0eeed9 (Pack #28). 0 raw EL1 LLCC MMIO (retail TB322FC Gunyah Stage-2/XPU safe).
// Pure scalar ARM64 (-mgeneral-regs-only), 0 FP/SIMD, 0 __mod_init_func, stack <= 512 B.
// Strictly empty SLEEP/WAKE sets (0 votes written: DDR/CX/MX active votes untouched,
// guaranteeing DPU 12.0 Bonded Dual-DSI Video Mode cannot underrun or reset).
// -----------------------------------------------------------------------------
static constexpr uint32_t kDrv2SolverHwBit = 1u << 24;
static constexpr uint32_t kDrv2TcsWait = 0x20u;
static constexpr uint32_t kDrv2TcsCmdStride = 24u;
static constexpr uint32_t kDrv2TcsCmdMsgId = 0x34u;
static constexpr uint32_t kDrv2TcsCmdAddr = 0x38u;
static constexpr uint32_t kDrv2TcsCmdData = 0x3cu;
static constexpr uint32_t kDrv2TcsCmdStatus = 0x40u;
static constexpr uint32_t kDrv2TcsActiveStart = 0u;
static constexpr uint32_t kDrv2TcsActiveCount = 3u;  // TCS 0..2 ACTIVE
static constexpr uint32_t kDrv2TcsSleepStart = 3u;   // TCS 3..4 SLEEP
static constexpr uint32_t kDrv2TcsWakeStart = 5u;    // TCS 5..6 WAKE
static constexpr uint32_t kDrv2TcsSetCount = 2u;
static constexpr uint32_t kDrv2TcsFast = 7u;         // TCS 7 fast-path (never written)
static constexpr uint32_t kDrv2TcsMaxCmds = 16u;
static constexpr uint32_t kDrv2RpmhSleepMsgId = 0x00010008u;  // write, len=8, no resp
static constexpr uint32_t kDrv2RpmhWakeMsgId = 0x00010108u;   // write, len=8, RESP_REQ bit8=1 (k27 0087)
static constexpr uint32_t kDrv2SyncTries = 100u;
static constexpr uint32_t kAppsPcPowerState = 0x0200c354u;
static constexpr uint64_t kGunyahVdogPet = 0x86000007ull;
static constexpr uint32_t kAppsPcFailLimit = 4u;

static_assert (kDrv2TcsSleepStart == kDrv2TcsActiveStart + kDrv2TcsActiveCount, "SLEEP TCS starts at 3");
static_assert (kDrv2TcsWakeStart == kDrv2TcsSleepStart + kDrv2TcsSetCount, "WAKE TCS starts at 5");
static_assert (kDrv2TcsFast == kDrv2TcsWakeStart + kDrv2TcsSetCount, "FAST TCS is 7");
static_assert (kDrv2TcsBase + (kDrv2TcsFast + 1u) * kDrv2TcsStride <= kDrv2MapSize, "TCS 0..7 fits in 0x3000");
static_assert (kDrv2TcsCmdStatus + 8u + (kDrv2TcsMaxCmds - 1u) * kDrv2TcsCmdStride <= kDrv2TcsStride, "16 cmds/TCS");
static_assert ((kDrv2RpmhWakeMsgId & (1u << 8)) != 0u && (kDrv2RpmhSleepMsgId & (1u << 8)) == 0u, "WAKE RESP_REQ");

struct Drv2Io {
  void *context;
  uint32_t (*read) (void *context, uint32_t offset);
  void (*write) (void *context, uint32_t offset, uint32_t value);
  void (*pause) (void *context);
};

constexpr uint32_t tcsReg (uint32_t tcs, uint32_t reg)
{
  return kDrv2TcsBase + tcs * kDrv2TcsStride + reg;
}

constexpr uint32_t tcsCmdReg (uint32_t tcs, uint32_t reg, uint32_t cmd)
{
  return tcsReg (tcs, reg) + cmd * kDrv2TcsCmdStride;
}

enum L3bGateReason : uint32_t {
  kL3bOk = 0,
  kL3bOff = 1,
  kL3bStaleDisarm = 2,
  kL3bPsciOsi = 3,
  kL3bLlccLive = 4,  // deprecated_tz_blocked: retail TB322FC blocks raw EL1 LLCC MMIO (never triggered)
  kL3bDrv2Unmapped = 5,
  kL3bDrv2Layout = 6,
  kL3bSolverHw = 7,
  kL3bActiveBusy = 8,
  kL3bForeignTcs = 9,
  kL3bGpiDmaBusy = 10,
  kL3bDisarmWriteFail = 11,
};

inline const char *l3bGateName (L3bGateReason r)
{
  switch (r) {
    case kL3bOk: return "ok";
    case kL3bOff: return "off";
    case kL3bStaleDisarm: return "stale_disarm";
    case kL3bPsciOsi: return "psci_not_osi";
    case kL3bLlccLive: return "llcc_deprecated_tz_blocked";
    case kL3bDrv2Unmapped: return "drv2_unmapped";
    case kL3bDrv2Layout: return "drv2_layout";
    case kL3bSolverHw: return "solver_hw_on";
    case kL3bActiveBusy: return "active_tcs_busy";
    case kL3bForeignTcs: return "foreign_sleep_wake_tcs";
    case kL3bGpiDmaBusy: return "gpi_dma_or_screen_on";
    case kL3bDisarmWriteFail: return "disarm_readback_fail";
  }
  return "unknown";
}

struct L3bGateInput {
  uint32_t mode;          // 0=off, 1=empty-set apps-pc, 2=also replace foreign armed TCS 3..6
  bool stale;             // latched true if any post-wake disarm failed readback
  bool psciOk;            // PSCI CPU_SUSPEND available
  bool osiActive;         // PSCI SET_SUSPEND_MODE(OS_INITIATED) succeeded
  bool drv2Mapped;        // DRV2 0x16520000 (0x3000) mapped
  int32_t gpiDmaActive;   // >0 while GPI DMA burst is active
  int32_t cl5Inhibit;     // >0 while latency-sensitive I/O inhibits cl5/ss3
  bool screenOff;         // true when elden_screen_off_state bit 0 == 1 (Touch-DMA in WKG 0x13)
};

struct L3bFlushResult {
  L3bGateReason reason;
  uint32_t rscId;
  uint32_t major;
  uint32_t minor;
  uint32_t numTcs;
  uint32_t ncmd;
  uint32_t solverCfg;
  uint32_t busyMask;
  uint32_t amcMask;
  uint32_t foreignMask;
  uint32_t foundEnable[4];  // TCS 3..6 CMD_ENABLE before disarm
  uint32_t writes;
  bool wrote;
  uint32_t badReg;
  uint32_t badSeen;
  uint32_t badWant;
};

inline bool drv2LayoutOk (uint32_t major, uint32_t numTcs, uint32_t ncmd)
{
  return (major == 3u) && (numTcs >= (kDrv2TcsWakeStart + kDrv2TcsSetCount)) &&
         (numTcs <= 16u) && (ncmd >= 1u) && (ncmd <= kDrv2TcsMaxCmds);
}

inline bool drv2ActiveTcsBusy (const Drv2Io &io, uint32_t tcs)
{
  return (io.read (io.context, tcsReg (tcs, kDrv2TcsStatus)) != 1u) ||
         (io.read (io.context, tcsReg (tcs, kDrv2TcsControl)) != 0u) ||
         (io.read (io.context, tcsReg (tcs, kDrv2TcsCmdEnable)) != 0u);
}

inline bool drv2WriteSync (const Drv2Io &io, uint32_t reg, uint32_t val, L3bFlushResult *out)
{
  if (!io.write || !io.read) { return false; }
  io.write (io.context, reg, val);
  if (out != nullptr) { out->writes++; }
  uint32_t seen = 0;
  for (uint32_t i = 0; i < kDrv2SyncTries; ++i) {
    seen = io.read (io.context, reg);
    if (seen == val) { return true; }
    if (io.pause != nullptr) { io.pause (io.context); }
  }
  if (out != nullptr) {
    out->badReg = reg;
    out->badSeen = seen;
    out->badWant = val;
  }
  return false;
}

// Strictly read-only 7-gate TZ-Safe pre-check (0 raw EL1 LLCC MMIO) before any DRV2 write or apps-pc (0x0200c354) call.
inline L3bGateReason checkL3bGates (const L3bGateInput &in, const Drv2Io &io, L3bFlushResult *out)
{
  *out = {};
  if (in.mode == 0u) { return out->reason = kL3bOff; }
  if (in.stale) { return out->reason = kL3bStaleDisarm; }
  if (!in.psciOk || !in.osiActive) { return out->reason = kL3bPsciOsi; }
  if (!in.drv2Mapped || !io.read) { return out->reason = kL3bDrv2Unmapped; }

  out->rscId = io.read (io.context, kDrv2RscId);
  out->solverCfg = io.read (io.context, kDrv2SolverCfg);
  const uint32_t cfg = io.read (io.context, kDrv2PrntChldCfg);
  out->major = (out->rscId >> 16) & 0xffu;
  out->minor = (out->rscId >> 8) & 0xffu;
  out->numTcs = (cfg >> 12) & 0x3fu;
  out->ncmd = (cfg >> 27) & 0x1fu;
  if (!drv2LayoutOk (out->major, out->numTcs, out->ncmd)) { return out->reason = kL3bDrv2Layout; }
  if ((out->solverCfg & kDrv2SolverHwBit) != 0u) { return out->reason = kL3bSolverHw; }

  for (uint32_t t = kDrv2TcsSleepStart; t < kDrv2TcsFast; ++t) {
    if (io.read (io.context, tcsReg (t, kDrv2TcsControl)) != 0u) { out->amcMask |= 1u << t; }
    const uint32_t en = io.read (io.context, tcsReg (t, kDrv2TcsCmdEnable));
    out->foundEnable[t - kDrv2TcsSleepStart] = en;
    if (en != 0u) { out->foreignMask |= 1u << t; }
  }
  if (out->amcMask != 0u) { return out->reason = kL3bDrv2Layout; }

  for (uint32_t t = kDrv2TcsActiveStart; t < kDrv2TcsSleepStart; ++t) {
    if (drv2ActiveTcsBusy (io, t)) { out->busyMask |= 1u << t; }
  }
  if (out->busyMask != 0u) { return out->reason = kL3bActiveBusy; }
  if ((out->foreignMask != 0u) && (in.mode != 2u)) { return out->reason = kL3bForeignTcs; }
  if ((in.gpiDmaActive != 0) || (in.cl5Inhibit > 0) || !in.screenOff) { return out->reason = kL3bGpiDmaBusy; }
  return out->reason = kL3bOk;
}

// Disarms SLEEP (TCS 3..4) and WAKE (TCS 5..6) CMD_ENABLE = 0 with readback sync. Never touches TCS 0..2 or TCS 7.
inline bool disarmDrv2SleepWake (const Drv2Io &io, L3bFlushResult *out)
{
  bool ok = true;
  for (uint32_t t = kDrv2TcsSleepStart; t < kDrv2TcsFast; ++t) {
    ok = drv2WriteSync (io, tcsReg (t, kDrv2TcsCmdEnable), 0u, out) && ok;
  }
  return ok;
}

// Phase L3-B empty-set preparation: checks all 7 TZ-Safe gates, then guarantees TCS 3..6 CMD_ENABLE = 0 (0 votes written).
inline L3bGateReason prepareEmptyDrv2Sets (const L3bGateInput &in, const Drv2Io &io, L3bFlushResult *out)
{
  if (checkL3bGates (in, io, out) != kL3bOk) { return out->reason; }
  out->wrote = true;
  if (!disarmDrv2SleepWake (io, out)) { return out->reason = kL3bDisarmWriteFail; }
  return out->reason = kL3bOk;
}

struct AopDelta {
  uint32_t statType;
  uint32_t dCount;
  uint64_t dAccumTicks;
  uint64_t dAccumUs;
};

// Converts 19.2 MHz AOP ticks to microseconds using overflow-safe pure 64-bit integer math (0 FP/SIMD).
constexpr uint64_t aopTicksToUs (uint64_t ticks)
{
  return (ticks / 96ull) * 5ull + ((ticks % 96ull) * 5ull) / 96ull;
}

inline AopDelta computeAopDelta (const AopStatRecord &before, const AopStatRecord &after)
{
  AopDelta d = {};
  d.statType = after.statType;
  d.dCount = (after.count >= before.count) ? (after.count - before.count) : 0u;
  d.dAccumTicks = (after.accumulated >= before.accumulated) ? (after.accumulated - before.accumulated) : 0ull;
  d.dAccumUs = aopTicksToUs (d.dAccumTicks);
  return d;
}
}  // namespace eldenl3
