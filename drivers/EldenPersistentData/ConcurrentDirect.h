// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
// M4 Data overlay depth=8 concurrent admission & bitmap publication for Elden.
// Adapted from UniXNU-xiaomipad8pro ConcurrentDirect.h (M4 write-through only;
// M5 write-back and async worker queues are intentionally omitted).
// Strictly pure scalar ARM64: 0 FP/SIMD, 0 static constructors.

#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "PersistOverlay.h"

struct DirectAdmission {
  static constexpr unsigned kDepth = 8;
  enum : int { kOffline = -1, kSerial = -2, kNoStage = -3 };

  struct Request {
    uint64_t first, last;
    bool write;
    Request *next = nullptr;
    Request(uint64_t offset, uint64_t length, bool out)
      : first(offset / persist::kBlock), last((offset + length - 1) / persist::kBlock), write(out) {}
    bool conflicts(const Request &other) const {
      return (write || other.write) && first <= other.last && other.first <= last;
    }
  };

  unsigned depth = 0, inflight = 0, peak = 0, waiting = 0, quarantined = 0;
  uint64_t waits = 0;
  bool online = false, parallel = false, fenced = false;

  void configure(unsigned count, bool startParallel) {
    depth = count > kDepth ? kDepth : count;
    online = true;
    parallel = startParallel;
  }

  // Called with the disk gate held. Waiters never hold a page range or slot.
  template<class Env> int take(Env &env, Request &request) {
    if (!online) return kOffline;
    if (!fenced && !parallel) return kSerial;
    append(request);
    ++waiting;
    int slot;
    bool waited = false;
    for (;;) {
      if (!online) { slot = kOffline; break; }
      if (!fenced) {
        if (!parallel) { slot = kSerial; break; }
        const unsigned mask = (depth >= 32) ? ~0U : ((1U << depth) - 1U);
        if ((quarantined & mask) == mask) { slot = kNoStage; break; }
        slot = freeSlot(mask);
        if (slot >= 0 && eligible() == &request) {
          activate(request, static_cast<unsigned>(slot));
          break;
        }
      }
      if (!waited) { ++waits; waited = true; }
      env.wait();
    }
    unlink(request);
    --waiting;
    if (waiting || !online) env.wake();
    return slot;
  }

  template<class Env> void give(Env &env, unsigned slot, bool liveDMA) {
    if (slot < kDepth) {
      if (liveDMA) quarantined |= (1U << slot);
      active[slot] = nullptr;
      if (inflight) --inflight;
    }
    if (waiting || fenced || !online) env.wake();
  }

  // Admission stays closed until endFence(). Wait releases gate so in-flight I/O finishes.
  template<class Env> bool beginFence(Env &env) {
    while (online && fenced) env.wait();
    if (!online) return false;
    fenced = true;
    while (inflight) env.wait();
    if (online) return true;
    endFence(env);
    return false;
  }

  template<class Env> void endFence(Env &env) {
    fenced = false;
    env.wake();
  }

  bool modeChangeAllowed(bool enable, bool degraded) const {
    return !quarantined && (!enable || parallel || !degraded);
  }

  template<class Env> void stop(Env &env) {
    online = false;
    env.wake();
    while (inflight || waiting || fenced) env.wait();
  }

private:
  Request *head = nullptr, *tail = nullptr;
  Request *active[kDepth] = {};

  void append(Request &request) {
    request.next = nullptr;
    if (tail) tail->next = &request; else head = &request;
    tail = &request;
  }
  void unlink(Request &request) {
    Request *previous = nullptr;
    for (auto *it = head; it != &request; it = it->next) previous = it;
    if (previous) previous->next = request.next; else head = request.next;
    if (tail == &request) tail = previous;
    request.next = nullptr;
  }
  void activate(Request &request, unsigned slot) {
    active[slot] = &request;
    if (++inflight > peak) peak = inflight;
  }
  int freeSlot(unsigned stages) const {
    for (unsigned k = 0; k < depth; ++k)
      if (!active[k] && (stages & ~quarantined & (1U << k))) return static_cast<int>(k);
    return kNoStage;
  }
  Request *eligible() const {
    for (auto *it = head; it; it = it->next) {
      bool conflict = false;
      for (unsigned k = 0; k < depth; ++k)
        if (active[k] && it->conflicts(*active[k])) { conflict = true; break; }
      if (conflict) continue;
      // Later overlapping reads/writes must not overtake an earlier waiting conflict.
      for (auto *older = head; older != it; older = older->next)
        if (it->conflicts(*older)) { conflict = true; break; }
      if (!conflict) return it;
    }
    return nullptr;
  }
};

static inline bool directPagePresent(const persist::Overlay &overlay, uint64_t page) {
  return (__atomic_load_n(&overlay.bitmap[page >> 3], __ATOMIC_ACQUIRE) >> (page & 7)) & 1U;
}

struct DirectCommitQueue {
  unsigned pending = 0;

  template<class Env, class Store>
  bool commit(Env &env, persist::Overlay &overlay, Store &store, uint8_t *scratch, uint64_t first, uint32_t count) {
    Run run{first, first + count - 1};
    env.lock();
    if (tail) tail->next = &run; else head = &run;
    tail = &run;
    ++pending;
    env.unlock();

    env.lockCommit();
    if (!run.done) {
      env.lock();
      auto *ready = head;
      head = tail = nullptr;
      pending = 0;
      env.unlock();
      // Combine only already-durable data runs waiting for commitGate.
      publish(overlay, store, scratch, ready);
    }
    env.unlockCommit();
    return run.ok;
  }

private:
  static constexpr uint64_t kPagesPerBitmap = 8ULL * persist::kBlock;
  struct Run {
    uint64_t first, last;
    Run *next = nullptr;
    bool done = false, ok = true;
  };
  Run *head = nullptr, *tail = nullptr;

  template<class Store>
  static void publish(persist::Overlay &overlay, Store &store, uint8_t *scratch, Run *runs) {
    while (true) {
      uint64_t block = UINT64_MAX;
      for (auto *run = runs; run; run = run->next)
        if (!run->done && run->first / kPagesPerBitmap < block) block = run->first / kPagesPerBitmap;
      if (block == UINT64_MAX) return;
      const uint64_t base = block * kPagesPerBitmap, limit = base + kPagesPerBitmap;
      auto *bits = overlay.bitmap + block * persist::kBlock;
      memcpy(scratch, bits, persist::kBlock);
      uint64_t gained = 0;
      for (auto *run = runs; run; run = run->next) {
        if (run->done || run->first >= limit) continue;
        for (uint64_t page = run->first - base; page < kPagesPerBitmap && page <= run->last - base; ++page) {
          const uint8_t mask = static_cast<uint8_t>(1U << (page & 7));
          auto &byte = scratch[page >> 3];
          if (!(byte & mask)) { byte |= mask; ++gained; }
        }
      }
      const bool ok = !gained || store.write(1 + block, 1, scratch);
      if (ok && gained) {
        for (unsigned i = 0; i < persist::kBlock; ++i)
          if (scratch[i] != bits[i]) __atomic_store_n(&bits[i], scratch[i], __ATOMIC_RELEASE);
        overlay.present += gained;
        store.published(overlay.present);
      }
      for (auto *run = runs; run; run = run->next) {
        if (run->done) continue;
        if (!ok) { run->ok = false; run->done = true; }
        else if (run->first < limit) {
          if (run->last < limit) run->done = true;
          else run->first = limit;
        }
      }
    }
  }
};

template<class Env, class Store> struct ConcurrentDirect {
  persist::Overlay &overlay;
  DirectCommitQueue &commits;
  Env &env;
  Store &store;
  uint8_t *scratch;

  bool has(uint64_t page) const {
    return directPagePresent(overlay, page);
  }
  bool write(uint64_t first, uint32_t count, const void *data) {
    bool allPresent = true;
    for (uint64_t page = first; page < first + count; ++page) {
      if (!has(page)) { allPresent = false; break; }
    }
    if (allPresent)
      return store.writeCached(persist::pageBlock(overlay.pages, first), count, data);
    // First-touch pages keep durable write-through before bitmap publication.
    if (!store.write(persist::pageBlock(overlay.pages, first), count, data)) return false;
    return commits.commit(env, overlay, store, scratch, first, count);
  }
};

template<class Seed, class Store, class Buf, class Policy>
static uint64_t directDiskIOWithPolicy(const Seed &seed, persist::Overlay &ov, Store &store, uint8_t *stage,
                                       uint32_t stagePages, bool write, uint64_t offset, uint64_t length,
                                       Buf &buf, bool *storeError, Policy &policy)
{
  static const uint8_t zero[4096] = {};
  *storeError = false;
  if (!stagePages || !length || offset > seed.bytes || length > seed.bytes - offset) return 0;
  if (!ov.active || (write && ov.readOnly)) return 0;
  const uint64_t lastIndex = (offset + length - 1) / 4096;
  if (lastIndex >= ov.pages) return 0;
  uint64_t done = 0;
  while (done < length) {
    uint64_t at = offset + done, index = at / 4096, skip = at & 4095;
    if (!write) {
      if (policy.has(index)) {
        uint32_t n = 1;
        while (n < stagePages && index + n <= lastIndex && policy.has(index + n)) ++n;
        if (!store.read(persist::pageBlock(ov.pages, index), n, stage)) { *storeError = true; break; }
        uint64_t avail = static_cast<uint64_t>(n) * 4096 - skip;
        if (avail > length - done) avail = length - done;
        uint64_t got = buf.copy(done, stage + skip, avail);
        done += got;
        if (got != avail) break;
        continue;
      }
      uint64_t n = 4096 - skip;
      if (n > length - done) n = length - done;
      const uint8_t *page = seed.find(index);
      uint64_t got = buf.copy(done, (page ? page : zero) + skip, n);
      done += got;
      if (got != n) break;
      continue;
    }
    if (skip == 0 && length - done >= 4096) {
      uint32_t n = 0;
      while (n < stagePages && static_cast<uint64_t>(n + 1) * 4096 <= length - done) ++n;
      if (buf.read(done, stage, static_cast<uint64_t>(n) * 4096) != static_cast<uint64_t>(n) * 4096) break;
      if (!policy.write(index, n, stage)) { *storeError = true; break; }
      done += static_cast<uint64_t>(n) * 4096;
      continue;
    }
    uint64_t n = 4096 - skip;
    if (n > length - done) n = length - done;
    if (policy.has(index)) {
      if (!store.read(persist::pageBlock(ov.pages, index), 1, stage)) { *storeError = true; break; }
    } else {
      const uint8_t *page = seed.find(index);
      memcpy(stage, page ? page : zero, 4096);
    }
    if (buf.read(done, stage + skip, n) != n) break;
    if (!policy.write(index, 1, stage)) { *storeError = true; break; }
    done += n;
  }
  return done;
}
