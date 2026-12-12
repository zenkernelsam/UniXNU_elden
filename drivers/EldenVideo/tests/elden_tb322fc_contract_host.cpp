// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 52-S1 TB322FC (Lenovo Y700 Elden, SM8750 Iris VPU 3.5) hardware contract,
// OEM firmware pin verification, and shared SCM / RPMh DRV-2 lock bridge host tests.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

#include "VideoHw.h"
#include "VideoFirmware.h"
#include "EldenVideoLocks.h"

static int gFailures = 0;
static int gChecks = 0;

#define CHECK(cond)                                                                      \
  do {                                                                                   \
    ++gChecks;                                                                           \
    if (!(cond)) {                                                                       \
      std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);              \
      ++gFailures;                                                                       \
    }                                                                                    \
  } while (0)

static_assert(pianovideo::kIris == 0x0aa00000ull, "TB322FC video-codec@aa00000");
static_assert(pianovideo::kIrisBytes == 0xf0000u, "TB322FC Iris MMIO size 0xf0000");
static_assert(pianovideo::kIrisSpi == 174u, "TB322FC GIC_SPI 174 (INTID 206)");
static_assert(pianovideo::kVideoCc == 0x0aaf0000ull, "TB322FC clock-controller@aaf0000");
static_assert(pianovideo::kVideoCcBytes == 0x10000u, "TB322FC VIDEO_CC size 0x10000");
static_assert(pianovideo::kGcc == 0x00100000ull, "TB322FC GCC base 0x00100000");
static_assert(pianovideo::kSmmu == 0x15000000ull, "TB322FC apps_smmu@15000000");
static_assert(pianovideo::kStreamFirst == 0x1940u, "TB322FC Iris SMMU SID 0x1940");
static_assert(pianovideo::kStreamSecond == 0x1947u, "TB322FC Iris SMMU SID 0x1947");
static_assert(pianovideo::kCarveout == 0x9c300000ull, "TB322FC video@9c300000");
static_assert(pianovideo::kCarveoutBytes == 0x800000ull, "TB322FC 8 MiB video carveout");
static_assert(pianovideo::kPasId == 9u, "TB322FC Iris PAS ID 9");
static_assert(pianovideo::kCmdDb == 0x81c60000ull, "TB322FC AOP cmd-db@81c60000");
static_assert(pianovideo::kRscDrv2 == 0x16520000ull, "TB322FC apps RSC DRV-2@16520000");
static_assert(pianovideo::kMmcxDisplayFloor == 0x140u, "TB322FC display MMCX NOM_L1 floor");
static_assert(pianovideo::kFirmwareBytes == 2392776u, "TB322FC Lenovo OEM vpu35_4v.mbn size");

static void testTb322fcFirmwarePinConstants() {
  const uint8_t expected[32] = {
      0xfc, 0xa2, 0xc9, 0x0e, 0x4a, 0x6a, 0x2d, 0x43, 0x9b, 0x80, 0x43, 0x03, 0xff, 0x12, 0xbd, 0x3f,
      0x3f, 0x1f, 0x44, 0xb4, 0x02, 0xed, 0xe3, 0xdc, 0xd4, 0x0b, 0x00, 0x02, 0xb3, 0xf0, 0x79, 0x30};
  CHECK(pianovideo::samePin(pianovideo::kFirmwareSha256, expected));
  CHECK(std::strcmp(pianovideo::kFirmwarePinPath, "EldenVideo/vpu35_4v.mbn") == 0);
  CHECK(pianovideo::kFirmwareBytes == 2392776u);
  CHECK(pianovideo::kDrv2Tag == 0x56494445u);
}

struct MockSleep {
  volatile uint32_t *releaseWord = nullptr;
  uint32_t releaseAfter = 0;
  uint32_t calls = 0;
  void delayUs(uint32_t) {
    ++calls;
    if (releaseWord && calls == releaseAfter) {
      __atomic_store_n(releaseWord, 0u, __ATOMIC_RELEASE);
    }
  }
};

struct MockScmCtx {
  volatile uint32_t *word = nullptr;
  uint32_t releaseAfterMs = 0;
  uint32_t sleepCalls = 0;
  uint32_t mutexDepth = 0;
  std::vector<uint32_t> events;
};

static void mockSleepMs(void *ctx, uint32_t ms) {
  auto *c = static_cast<MockScmCtx *>(ctx);
  c->sleepCalls += ms;
  if (c->word && c->releaseAfterMs && c->sleepCalls >= c->releaseAfterMs) {
    __atomic_store_n(c->word, 0u, __ATOMIC_RELEASE);
  }
}
static void mockMutexLock(void *ctx) { ++static_cast<MockScmCtx *>(ctx)->mutexDepth; }
static void mockMutexUnlock(void *ctx) { --static_cast<MockScmCtx *>(ctx)->mutexDepth; }
static void mockReport(void *ctx, uint32_t event, uint32_t, uint32_t) {
  static_cast<MockScmCtx *>(ctx)->events.push_back(event);
}

static void testSharedRpmhAndScmLocks() {
  volatile uint32_t rpmhOwner = 0;
  volatile uint32_t scmOwner = 0;
  volatile uint32_t mmOwner = 0;
  volatile uint32_t mmWords[32] = {};

  MockSleep sleepOps;
  MockScmCtx scmCtx;
  scmCtx.word = &scmOwner;
  PianoScmLockOps scmOps = {&scmCtx, mockSleepMs, mockMutexLock, mockMutexUnlock, mockReport};

  eldenvideo::KernelLockBridge<MockSleep> bridge(&rpmhOwner, &scmOwner, &mmOwner, mmWords,
                                                 &scmOps, sleepOps, 10, 5);

  uint32_t waits = 99;
  CHECK(bridge.drv2Take(&waits));
  CHECK(waits == 0);
  CHECK(rpmhOwner == eldenvideo::kLockTagVideo);
  CHECK(bridge.drv2Give());
  CHECK(rpmhOwner == 0);

  rpmhOwner = eldenvideo::kLockTagPower;
  sleepOps = {&rpmhOwner, 3, 0};
  CHECK(bridge.drv2Take(&waits));
  CHECK(waits == 3);
  CHECK(rpmhOwner == eldenvideo::kLockTagVideo);
  CHECK(bridge.drv2Give());
  CHECK(rpmhOwner == 0);

  rpmhOwner = eldenvideo::kLockTagA830;
  sleepOps = {nullptr, 0, 0};
  CHECK(!bridge.drv2Take(&waits));
  CHECK(waits == 5);
  CHECK(bridge.drv2Timeouts() == 1);
  CHECK(rpmhOwner == eldenvideo::kLockTagA830);

  CHECK(bridge.scmHold(true) == PianoScmLockOk);
  CHECK(scmOwner == eldenvideo::kLockTagVideo);
  CHECK(bridge.scmHold(true) == PianoScmLockOk);
  CHECK(bridge.scmLock().holds == 2);
  CHECK(bridge.scmHold(false) == PianoScmLockOk);
  CHECK(scmOwner == eldenvideo::kLockTagVideo);
  CHECK(bridge.scmHold(false) == PianoScmLockOk);
  CHECK(scmOwner == 0);
  CHECK(scmCtx.mutexDepth == 0);

  scmOwner = eldenvideo::kLockTagA830;
  scmCtx.releaseAfterMs = 2;
  scmCtx.sleepCalls = 0;
  scmCtx.events.clear();
  CHECK(bridge.scmHold(true) == PianoScmLockOk);
  CHECK(scmOwner == eldenvideo::kLockTagVideo);
  CHECK(bridge.scmLock().contended == 1);
  CHECK(bridge.scmHold(false) == PianoScmLockOk);
  CHECK(scmOwner == 0);

  scmOwner = eldenvideo::kLockTagPower;
  scmCtx.releaseAfterMs = 0;
  scmCtx.sleepCalls = 0;
  CHECK(bridge.scmHold(true) == PianoScmLockTakenOver);
  CHECK(scmOwner == eldenvideo::kLockTagVideo);
  CHECK(bridge.scmLock().taken_over == 1);
  CHECK(bridge.scmHold(false) == PianoScmLockOk);
  CHECK(scmOwner == 0);

  CHECK(bridge.mmWords() == mmWords);
  CHECK(bridge.mmLock() == &mmOwner);
}

int main() {
  testTb322fcFirmwarePinConstants();
  testSharedRpmhAndScmLocks();
  if (gFailures) {
    std::fprintf(stderr, "elden_tb322fc_contract_host: %d FAILURES (%d checks)\n", gFailures, gChecks);
    return 1;
  }
  std::printf("elden_tb322fc_contract_host: PASS (%d/%d checks)\n", gChecks, gChecks);
  return 0;
}
