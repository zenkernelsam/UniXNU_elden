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
static constexpr uint32_t kAopRecordStride = 0x30u;  // 48 B per qcom_stats record
static constexpr uint32_t kAopRecordCount = 3u;      // aosd / cxsd / ddr

static_assert (kAopSramBase + kAopStatsOffset == 0x0c3f0048ull, "AOP stats phys");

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

}  // namespace eldenl3
