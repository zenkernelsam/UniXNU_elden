// SPDX-License-Identifier: BSD-2-Clause-Patent
// Dedicated high-priority UFS completion delivery pool, wake-coalescing state machines,
// and strictly read-only UFSHCI 4.0 MCQ capability register decoders.
//
// Motivation: XNU 27.3 THREAD_CALL_PRIORITY_KERNEL runs at BASEPRI_KERNEL (81) with
// target_thread_count=1, thread_set_eager_preempt(), and sched_mach_factor backoff.
// Under Q1/Q16 storage load, irq2cb delivery dispatch reached 45 us (exceeding the 41 us
// UFS 4.1 hardware completion latency). Dedicated fixed-priority BASEPRI_PREEMPT_HIGH (93)
// workers woken directly via thread_wakeup_prim with exact-deficit coalescing eliminate
// thread_call_lock contention, eager preemption, and redundant wakeups at 0 mW idle cost.
//
// Zero floating-point / SIMD operations (-mgeneral-regs-only clean).
#ifndef NATIVE_UFS_DELIVER_POOL_H
#define NATIVE_UFS_DELIVER_POOL_H

#include <stdint.h>

// Delivery mode selected by boot-arg `native-ufs-deliver` or runtime sysctl `machdep.native_ufs_deliver`:
//   0 = LegacyKernel   (default fail-closed: original THREAD_CALL_PRIORITY_KERNEL 4-call path)
//   1 = DedicatedHigh  (dedicated fixed-priority BASEPRI_PREEMPT_HIGH workers + direct thread_wakeup_prim)
//   2 = HighThreadCall (THREAD_CALL_PRIORITY_HIGH coalesced pool for same-boot A/B comparison)
enum class UfsDeliverMode : uint32_t {
  LegacyKernel = 0,
  DedicatedHigh = 1,
  HighThreadCall = 2,
};

static constexpr uint32_t kUfsDeliverModeMax = 2U;
static constexpr unsigned kUfsDeliverMaxWorkers = 4U;
// kernel_task base priority is BASEPRI_KERNEL (81), max_priority is MAXPRI_KERNEL (95).
// Importance +12 sets fixed priority 93 (BASEPRI_PREEMPT_HIGH), matching THREAD_CALL_INDEX_HIGH.
static constexpr int kUfsDeliverFixedImportance = 12;

static inline bool ufsDeliverModeValid (uint32_t mode)
{
  return mode <= kUfsDeliverModeMax;
}

static inline const char *ufsDeliverModeName (uint32_t mode)
{
  switch (mode) {
    case static_cast<uint32_t> (UfsDeliverMode::LegacyKernel): return "legacy-kernel-tc";
    case static_cast<uint32_t> (UfsDeliverMode::DedicatedHigh): return "dedicated-hi-pri93";
    case static_cast<uint32_t> (UfsDeliverMode::HighThreadCall): return "high-tc-pri93";
    default: return "unknown";
  }
}

// Lock-free-wait Dekker / SEQ_CST generation-gated delivery worker pool.
//
// Safety invariant (zero lost wakeups):
//   Producer (IRQ, outside gIrqLock, AFTER pushing items to ready[]):
//     P1: gen.fetch_add(1, SEQ_CST)
//     P2: curActive = active.load(SEQ_CST)
//     P3: if (curActive < want) wakeOne() (want - curActive) times
//   Consumer (worker thread, ZERO spinlock held across prepareWait/block):
//     W1: seenGen = gen.load(SEQ_CST)
//     W2: port.prepareWait()          // assert_wait(&event, THREAD_UNINT)
//     W3: active.fetch_sub(1, SEQ_CST)
//     W4: if (stop || gen.load(SEQ_CST) != seenGen || port.hasPending()) { port.cancelWait(); continue; }
//     W5: port.block()                // thread_block(THREAD_CONTINUE_NULL)
//
// Proof: In the SC total order of {W3, W4(load gen), P1(inc gen), P2(load active)}:
//   - If P1 < W4: W4 sees gen != seenGen -> cancels wait and re-drains.
//   - If W4 < P1: W3 < W4 < P1 < P2 -> P2 observes the decremented active (< want),
//     and W2 already registered on the wait queue before W3 -> P3 wakes W.
//
// Port requirements:
//   void drain();         // drain ready[] completions
//   bool hasPending();    // lock-free atomic check (MUST NOT acquire blocking locks!)
//   void prepareWait();   // assert_wait(&event, THREAD_UNINT)
//   void cancelWait();    // clear_wait(current_thread(), THREAD_AWAKENED)
//   void block();         // thread_block(THREAD_CONTINUE_NULL)
//   void wakeOne();       // thread_wakeup_prim(&event, TRUE, THREAD_AWAKENED)
//   void wakeAll();       // thread_wakeup_prim(&event, FALSE, THREAD_AWAKENED)
struct UfsDeliverPool {
  volatile uint32_t gen = 0;
  volatile uint32_t active = 0;
  volatile uint32_t stop = 0;
  volatile uint32_t maxWorkers = kUfsDeliverMaxWorkers;

  volatile uint64_t scheduleCalls = 0;
  volatile uint64_t wakesSent = 0;
  volatile uint64_t wakesCoalesced = 0;
  volatile uint64_t workerLoops = 0;
  volatile uint64_t workerSleeps = 0;

  void reset (unsigned workers = kUfsDeliverMaxWorkers)
  {
    const unsigned clamped = workers < 1U ? 1U : (workers > kUfsDeliverMaxWorkers ? kUfsDeliverMaxWorkers : workers);
    __atomic_store_n (&gen, 0U, __ATOMIC_SEQ_CST);
    __atomic_store_n (&active, 0U, __ATOMIC_SEQ_CST);
    __atomic_store_n (&stop, 0U, __ATOMIC_SEQ_CST);
    __atomic_store_n (&maxWorkers, static_cast<uint32_t> (clamped), __ATOMIC_SEQ_CST);
    __atomic_store_n (&scheduleCalls, 0ULL, __ATOMIC_RELAXED);
    __atomic_store_n (&wakesSent, 0ULL, __ATOMIC_RELAXED);
    __atomic_store_n (&wakesCoalesced, 0ULL, __ATOMIC_RELAXED);
    __atomic_store_n (&workerLoops, 0ULL, __ATOMIC_RELAXED);
    __atomic_store_n (&workerSleeps, 0ULL, __ATOMIC_RELAXED);
  }

  void setMaxWorkers (unsigned workers)
  {
    const unsigned clamped = workers < 1U ? 1U : (workers > kUfsDeliverMaxWorkers ? kUfsDeliverMaxWorkers : workers);
    __atomic_store_n (&maxWorkers, static_cast<uint32_t> (clamped), __ATOMIC_SEQ_CST);
  }

  // Primary-IRQ safe notification (no locks, no allocation, O(1) bounded wakes).
  template <class Port>
  unsigned notify (Port &port, unsigned queuedHint)
  {
    __atomic_fetch_add (&scheduleCalls, 1ULL, __ATOMIC_RELAXED);
    __atomic_fetch_add (&gen, 1U, __ATOMIC_SEQ_CST);
    const unsigned limit = __atomic_load_n (&maxWorkers, __ATOMIC_ACQUIRE);
    unsigned want = queuedHint ? queuedHint : 1U;
    if (want > limit) want = limit;
    const unsigned curActive = __atomic_load_n (&active, __ATOMIC_SEQ_CST);
    if (curActive >= want) {
      __atomic_fetch_add (&wakesCoalesced, 1ULL, __ATOMIC_RELAXED);
      return 0U;
    }
    const unsigned deficit = want - curActive;
    for (unsigned i = 0; i < deficit; ++i) {
      port.wakeOne ();
    }
    __atomic_fetch_add (&wakesSent, static_cast<uint64_t> (deficit), __ATOMIC_RELAXED);
    return deficit;
  }

  template <class Port>
  void requestStop (Port &port)
  {
    __atomic_store_n (&stop, 1U, __ATOMIC_SEQ_CST);
    __atomic_fetch_add (&gen, 1U, __ATOMIC_SEQ_CST);
    port.wakeAll ();
  }

  template <class Port>
  void workerLoop (Port &port)
  {
    for (;;) {
      if (__atomic_load_n (&stop, __ATOMIC_SEQ_CST) && !port.hasPending ()) break;
      __atomic_fetch_add (&active, 1U, __ATOMIC_SEQ_CST);
      __atomic_fetch_add (&workerLoops, 1ULL, __ATOMIC_RELAXED);
      port.drain ();

      const uint32_t seenGen = __atomic_load_n (&gen, __ATOMIC_SEQ_CST);
      if (port.hasPending ()) {
        __atomic_fetch_sub (&active, 1U, __ATOMIC_SEQ_CST);
        continue;
      }
      if (__atomic_load_n (&stop, __ATOMIC_SEQ_CST)) {
        __atomic_fetch_sub (&active, 1U, __ATOMIC_SEQ_CST);
        if (!port.hasPending ()) break;
        continue;
      }

      port.prepareWait ();
      __atomic_fetch_sub (&active, 1U, __ATOMIC_SEQ_CST);
      if (__atomic_load_n (&stop, __ATOMIC_SEQ_CST) ||
          __atomic_load_n (&gen, __ATOMIC_SEQ_CST) != seenGen ||
          port.hasPending ()) {
        port.cancelWait ();
        continue;
      }
      __atomic_fetch_add (&workerSleeps, 1ULL, __ATOMIC_RELAXED);
      port.block ();
    }
  }
};

// Lightweight coalescing gate for Mode 2 (THREAD_CALL_PRIORITY_HIGH) A/B comparison.
// Uses the same Dekker SEQ_CST active/gen re-check so zero items are ever stranded.
struct UfsHighCallGate {
  volatile uint32_t gen = 0;
  volatile uint32_t active = 0;
  volatile uint64_t wakesSent = 0;
  volatile uint64_t wakesCoalesced = 0;

  void reset ()
  {
    __atomic_store_n (&gen, 0U, __ATOMIC_SEQ_CST);
    __atomic_store_n (&active, 0U, __ATOMIC_SEQ_CST);
    __atomic_store_n (&wakesSent, 0ULL, __ATOMIC_RELAXED);
    __atomic_store_n (&wakesCoalesced, 0ULL, __ATOMIC_RELAXED);
  }

  unsigned selectWakes (unsigned queuedHint, unsigned maxWorkers)
  {
    __atomic_fetch_add (&gen, 1U, __ATOMIC_SEQ_CST);
    unsigned want = queuedHint ? queuedHint : 1U;
    if (want > maxWorkers) want = maxWorkers;
    const unsigned curActive = __atomic_load_n (&active, __ATOMIC_SEQ_CST);
    if (curActive >= want) {
      __atomic_fetch_add (&wakesCoalesced, 1ULL, __ATOMIC_RELAXED);
      return 0U;
    }
    const unsigned deficit = want - curActive;
    __atomic_fetch_add (&wakesSent, static_cast<uint64_t> (deficit), __ATOMIC_RELAXED);
    return deficit;
  }

  template <class DrainFn, class HasPendingFn>
  void runDrain (DrainFn drain, HasPendingFn hasPending)
  {
    for (;;) {
      __atomic_fetch_add (&active, 1U, __ATOMIC_SEQ_CST);
      drain ();
      const uint32_t seenGen = __atomic_load_n (&gen, __ATOMIC_SEQ_CST);
      __atomic_fetch_sub (&active, 1U, __ATOMIC_SEQ_CST);
      if (__atomic_load_n (&gen, __ATOMIC_SEQ_CST) == seenGen && !hasPending ()) break;
    }
  }
};

// Strictly read-only UFSHCI 4.0 capability decode (JEDEC JESD223E / Linux include/ufs/ufshci.h).
// CAP (0x00):
//   bit 30 = MCQS  (0x40000000: Multi-Circular Queue Support)
//   bit 29 = LSDBS (0x20000000: 0 = Legacy Single Doorbell available, 1 = removed)
//   bit 28 = CS    (0x10000000: Crypto Support)
//   bit 24 = 64AS  (0x01000000: 64-bit Addressing)
//   bit 23 = AUTOH8(0x00800000: Auto-Hibern8)
//   bits 4:0 = NUTRS - 1 (legacy SDB transfer request slots)
// MCQCAP (0x04):
//   bits 7:0   = MAXQ - 1 (maximum supported MCQ queues)
//   bit 8      = RP  (Read Priority)
//   bit 9      = ESI (Event Specific Interrupt support)
//   bit 10     = OOS (Out-of-Order SQ)
//   bits 23:16 = QCFGPTR (MCQ configuration space offset = QCFGPTR * 0x200)
// MEM_CFG (0x300):
//   bit 0 = MCQ_MODE_SELECT (1 = MCQ active, 0 = legacy SDB)
struct UfsMcqCapInfo {
  bool mcqs = false;
  bool lsdbSupported = false;
  bool cryptoSupported = false;
  bool addr64 = false;
  bool autoHibern8 = false;
  bool mcqRp = false;
  bool mcqEsi = false;
  bool mcqOos = false;
  bool mcqActive = false;
  uint32_t sdbSlots = 0;
  uint32_t mcqMaxQueues = 0;
  uint32_t mcqCfgPtr = 0;
  uint32_t mcqCfgOffset = 0;
};

static inline UfsMcqCapInfo ufsDecodeMcqCap (uint32_t cap, uint32_t mcqCap, uint32_t memCfg)
{
  UfsMcqCapInfo info;
  info.mcqs = (cap & 0x40000000U) != 0U;
  info.lsdbSupported = (cap & 0x20000000U) == 0U;
  info.cryptoSupported = (cap & 0x10000000U) != 0U;
  info.addr64 = (cap & 0x01000000U) != 0U;
  info.autoHibern8 = (cap & 0x00800000U) != 0U;
  info.sdbSlots = (cap & 0x1fU) + 1U;
  if (info.mcqs) {
    info.mcqMaxQueues = (mcqCap & 0xffU) + 1U;
    info.mcqRp = (mcqCap & (1U << 8)) != 0U;
    info.mcqEsi = (mcqCap & (1U << 9)) != 0U;
    info.mcqOos = (mcqCap & (1U << 10)) != 0U;
    info.mcqCfgPtr = (mcqCap >> 16) & 0xffU;
    info.mcqCfgOffset = info.mcqCfgPtr * 0x200U;
    info.mcqActive = (memCfg & 1U) != 0U;
  }
  return info;
}

#endif  // NATIVE_UFS_DELIVER_POOL_H
