// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host unit test for drivers/EldenPersistentData/ConcurrentDirect.h (M4 depth=8).
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <vector>
#include "ConcurrentDirect.h"

struct HostEnv {
  std::mutex gate, commitGate;
  std::condition_variable cv;
  void lock() { gate.lock(); }
  void unlock() { gate.unlock(); }
  void wait() {
    std::unique_lock<std::mutex> lk(gate, std::adopt_lock);
    cv.wait(lk);
    lk.release();
  }
  void wake() { cv.notify_all(); }
  void lockCommit() { commitGate.lock(); }
  void unlockCommit() { commitGate.unlock(); }
};

struct FakeSeed {
  uint64_t bytes;
  const uint8_t *find(uint64_t) const { return nullptr; }
};

struct FakeBuf {
  std::vector<uint8_t> data;
  uint64_t read(uint64_t at, void *p, uint64_t n) { memcpy(p, data.data() + at, n); return n; }
  uint64_t copy(uint64_t at, const void *p, uint64_t n) { memcpy(data.data() + at, p, n); return n; }
};

struct FakeStore {
  std::mutex wrLock;
  std::vector<uint8_t> disk;
  std::atomic<unsigned> activeReads{0}, peakReads{0};
  std::atomic<uint64_t> pubCount{0};
  bool failNextWrite = false;

  bool read(uint64_t block, uint32_t count, void *dst) {
    unsigned cur = activeReads.fetch_add(1) + 1;
    unsigned prev = peakReads.load();
    while (cur > prev && !peakReads.compare_exchange_weak(prev, cur)) {}
    std::this_thread::sleep_for(std::chrono::milliseconds(4));
    memcpy(dst, disk.data() + block * 4096, static_cast<size_t>(count) * 4096);
    activeReads.fetch_sub(1);
    return true;
  }
  bool writeCached(uint64_t block, uint32_t count, const void *src) {
    return write(block, count, src);
  }
  bool write(uint64_t block, uint32_t count, const void *src) {
    std::lock_guard<std::mutex> g(wrLock);
    if (failNextWrite) { failNextWrite = false; return false; }
    memcpy(disk.data() + block * 4096, src, static_cast<size_t>(count) * 4096);
    return true;
  }
  void published(uint64_t) { pubCount.fetch_add(1); }
};

static void testDepth8ConcurrentReads() {
  const uint64_t pages = 64;
  persist::Overlay ov;
  std::vector<uint8_t> bits(persist::bitmapBlocks(pages) * persist::kBlock, 0xff);
  ov.pages = pages; ov.bitmap = bits.data(); ov.readOnly = false; ov.active = true; ov.present = pages;

  FakeStore store;
  store.disk.resize(persist::windowBlocks(pages) * 4096, 0);
  for (uint64_t p = 0; p < pages; ++p)
    memset(store.disk.data() + persist::pageBlock(pages, p) * 4096, static_cast<int>(p + 1), 4096);

  DirectAdmission adm;
  adm.configure(DirectAdmission::kDepth, true);
  DirectCommitQueue commits;
  HostEnv env;
  FakeSeed seed{pages * 4096};
  uint8_t stages[DirectAdmission::kDepth][4096 * 4];

  std::vector<std::thread> threads;
  for (unsigned t = 0; t < DirectAdmission::kDepth; ++t) {
    threads.emplace_back([&, t]() {
      DirectAdmission::Request req(t * 4096ULL, 4096, false);
      env.lock();
      int slot = adm.take(env, req);
      assert(slot >= 0 && slot < static_cast<int>(DirectAdmission::kDepth));
      env.unlock();

      FakeBuf buf{std::vector<uint8_t>(4096, 0)};
      bool err = false;
      ConcurrentDirect<HostEnv, FakeStore> pol{ov, commits, env, store, stages[slot]};
      uint64_t got = directDiskIOWithPolicy(seed, ov, store, stages[slot], 4, false, t * 4096ULL, 4096, buf, &err, pol);
      assert(!err && got == 4096);
      for (uint8_t b : buf.data) assert(b == static_cast<uint8_t>(t + 1));

      env.lock();
      adm.give(env, static_cast<unsigned>(slot), false);
      env.unlock();
    });
  }
  for (auto &th : threads) th.join();
  assert(adm.peak >= 2 && adm.peak <= DirectAdmission::kDepth);
  assert(store.peakReads.load() >= 2);
  printf("PASS testDepth8ConcurrentReads (adm.peak=%u, store.peakReads=%u)\n", adm.peak, store.peakReads.load());
}

static void testWriteExclusiveAndDisjointRead() {
  DirectAdmission adm;
  adm.configure(8, true);
  HostEnv env;
  DirectAdmission::Request w0(0, 4096, true);
  env.lock();
  int sw = adm.take(env, w0);
  assert(sw == 0);
  env.unlock();

  DirectAdmission::Request r1(4096, 4096, false);
  env.lock();
  int sr = adm.take(env, r1);
  assert(sr == 1);
  adm.give(env, 1, false);
  env.unlock();

  std::atomic<bool> r0Done{false};
  std::thread tOverlap([&]() {
    DirectAdmission::Request r0(0, 4096, false);
    env.lock();
    int s = adm.take(env, r0);
    assert(s >= 0);
    r0Done.store(true);
    adm.give(env, static_cast<unsigned>(s), false);
    env.unlock();
  });
  std::this_thread::sleep_for(std::chrono::milliseconds(10));
  assert(!r0Done.load());
  env.lock();
  adm.give(env, 0, false);
  env.unlock();
  tOverlap.join();
  assert(r0Done.load());
  printf("PASS testWriteExclusiveAndDisjointRead\n");
}

static void testFirstTouchBitmapPublishAndFence() {
  const uint64_t pages = 32;
  persist::Overlay ov;
  std::vector<uint8_t> bits(persist::bitmapBlocks(pages) * persist::kBlock, 0);
  ov.pages = pages; ov.bitmap = bits.data(); ov.readOnly = false; ov.active = true; ov.present = 0;

  FakeStore store;
  store.disk.resize(persist::windowBlocks(pages) * 4096, 0);
  DirectAdmission adm;
  adm.configure(8, false);
  DirectCommitQueue commits;
  HostEnv env;
  FakeSeed seed{pages * 4096};
  uint8_t stage[4096 * 4];

  env.lock();
  assert(adm.beginFence(env));
  assert(adm.modeChangeAllowed(true, false));
  adm.parallel = true;
  adm.endFence(env);
  env.unlock();

  DirectAdmission::Request w3(3 * 4096ULL, 4096, true);
  env.lock();
  int slot = adm.take(env, w3);
  assert(slot == 0);
  env.unlock();
  FakeBuf wbuf{std::vector<uint8_t>(4096, 0x5A)};
  bool err = false;
  ConcurrentDirect<HostEnv, FakeStore> pol{ov, commits, env, store, stage};
  uint64_t wrote = directDiskIOWithPolicy(seed, ov, store, stage, 4, true, 3 * 4096ULL, 4096, wbuf, &err, pol);
  assert(!err && wrote == 4096);
  assert(directPagePresent(ov, 3));
  assert(ov.present == 1 && store.pubCount.load() == 1);
  env.lock();
  adm.give(env, 0, false);
  adm.stop(env);
  env.unlock();
  printf("PASS testFirstTouchBitmapPublishAndFence\n");
}

int main() {
  testDepth8ConcurrentReads();
  testWriteExclusiveAndDisjointRead();
  testFirstTouchBitmapPublishAndFence();
  printf("ALL CONCURRENT DIRECT HOST TESTS PASSED\n");
  return 0;
}
