// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideoLocks.h: TB322FC (Lenovo Y700 Elden, SM8750) kernel-wide SCM & RPMh DRV-2
// lock wiring for EldenVideo (Iris VPU 3.5, PAS 9).
//
// Verified against UniXNU_elden HEAD:
//   - drivers/EldenPmicGlink/AdspProbe.cpp:51 defines:
//       __attribute__((weak)) volatile uint32_t sm8750_rpmh_drv2_owner;
//   - Shared SCM owner word `sm8750_scm_owner` serializes yielding SiP SMC calls across
//     EldenPmicGlink (ADSP PAS 1/36), NativeAdreno (GPU PAS 13), and EldenVideo (Iris PAS 9).
//   - Shared multimedia vote words (`elden_mm_votes_owner`, `elden_mm_votes[32]`) arbitrate
//     MXC/MMCX/MM1 floors without dropping the boot display's MMCX NOM_L1 floor (0x140).
#pragma once

#include <stdint.h>
#include "PianoScmLock.h"
#include "PianoMmVotes.h"

namespace eldenvideo {

constexpr uint32_t kLockTagA830  = 0x41383330u; // "A830" (NativeAdreno GPU PAS 13)
constexpr uint32_t kLockTagPower = 0x504f5752u; // "POWR" (EldenPmicGlink ADSP PAS 1/36)
constexpr uint32_t kLockTagVideo = 0x56494445u; // "VIDE" (EldenVideo Iris VPU 3.5 PAS 9)

static_assert(kLockTagA830 == PianoScmTagA830, "A830 SCM tag mismatch");
static_assert(kLockTagPower == PianoScmTagPower, "POWR SCM tag mismatch");
static_assert(kLockTagVideo == PianoScmTagVideo, "VIDE SCM tag mismatch");

constexpr uint32_t kDrv2PollStepUs = 10u;
constexpr uint32_t kDrv2MaxWaitUs  = 2000000u; // 2 s bounded wait (matches VideoRpmh.h)
constexpr uint32_t kDrv2MaxTries   = kDrv2MaxWaitUs / kDrv2PollStepUs;

template <class SleepOps>
class KernelLockBridge {
 public:
  KernelLockBridge(volatile uint32_t *rpmhDrv2Owner,
                   volatile uint32_t *scmOwner,
                   volatile uint32_t *mmVotesOwner,
                   volatile uint32_t *mmVotesWords,
                   const PianoScmLockOps *scmOps,
                   SleepOps &sleepOps,
                   uint32_t scmBoundMs = PianoScmLockDefaultBoundMs,
                   uint32_t drv2MaxTries = kDrv2MaxTries)
      : rpmhDrv2Owner_(rpmhDrv2Owner),
        mmVotesOwner_(mmVotesOwner),
        mmVotesWords_(mmVotesWords),
        sleepOps_(sleepOps),
        drv2MaxTries_(drv2MaxTries) {
    scmLock_ = {};
    scmLock_.word = scmOwner;
    scmLock_.tag = kLockTagVideo;
    scmLock_.bound_ms = scmBoundMs;
    scmLock_.ops = scmOps;
  }

  bool drv2Take(uint32_t *waitsOut = nullptr) {
    if (!rpmhDrv2Owner_) return false;
    uint32_t waits = 0;
    for (uint32_t i = 0; i <= drv2MaxTries_; ++i) {
      uint32_t expected = 0;
      if (__atomic_compare_exchange_n(rpmhDrv2Owner_, &expected, kLockTagVideo, false,
                                      __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) {
        if (waitsOut) *waitsOut = waits;
        ++drv2Takes_;
        return true;
      }
      if (i == drv2MaxTries_) break;
      ++waits;
      sleepOps_.delayUs(kDrv2PollStepUs);
    }
    if (waitsOut) *waitsOut = waits;
    ++drv2Timeouts_;
    return false;
  }

  bool drv2Give() {
    if (!rpmhDrv2Owner_) return false;
    uint32_t expected = kLockTagVideo;
    if (__atomic_compare_exchange_n(rpmhDrv2Owner_, &expected, 0u, false,
                                    __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {
      return true;
    }
    ++drv2Lost_;
    return false;
  }

  int scmHold(bool take) {
    if (take) return piano_scm_lock_take(&scmLock_);
    piano_scm_lock_give(&scmLock_);
    return PianoScmLockOk;
  }

  volatile uint32_t *mmWords() const { return mmVotesWords_; }
  volatile uint32_t *mmLock() const { return mmVotesOwner_; }

  const PianoScmLock &scmLock() const { return scmLock_; }
  uint32_t drv2Takes() const { return drv2Takes_; }
  uint32_t drv2Timeouts() const { return drv2Timeouts_; }
  uint32_t drv2Lost() const { return drv2Lost_; }

 private:
  volatile uint32_t *rpmhDrv2Owner_ = nullptr;
  volatile uint32_t *mmVotesOwner_ = nullptr;
  volatile uint32_t *mmVotesWords_ = nullptr;
  SleepOps &sleepOps_;
  uint32_t drv2MaxTries_ = kDrv2MaxTries;
  PianoScmLock scmLock_ = {};
  uint32_t drv2Takes_ = 0;
  uint32_t drv2Timeouts_ = 0;
  uint32_t drv2Lost_ = 0;
};

}  // namespace eldenvideo
