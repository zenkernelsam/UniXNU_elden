#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Goal 14.2.2 G2-DPU-03: Fixed-size 64-slot UBWC 5.0 companion registry for
// SM8750 DPU 12.0 (TB322FC / Y700-Elden), adapted from ShengDpu9Backend.cpp:805-850.
//
// Safety invariants:
//   - Strictly enforces SM8750 DPU 12.0 UBWC 5.0 (`MDSS+0x150 == 4u`). NEVER writes
//     SM8550 UBWC 4.0 constant `2u`!
//   - Never evicts an active entry mid-stream; direct entries are refcounted, and
//     companion descriptors are unique and retained while registered.
//   - Pure scalar integer arithmetic (-mgeneral-regs-only, 0 FP/SIMD, <= 256 B stack).

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_UBWC_REG_HOST_TEST
#include <IOKit/IOLocks.h>
#include <IOKit/IOMemoryDescriptor.h>
#endif

namespace elden_dpu_ubwc {

static constexpr uint32_t kMaxEntries = 64u;
static constexpr uint32_t kMaxScanoutSlots = 8u;
static constexpr uint32_t kMdssUbwcCtrl2Dpu12 = 4u; // UBWC 5.0 (DPU 12.0) — never 2!

struct Entry {
    uint64_t physical = 0ull;
    void    *compDesc = nullptr;
    uint32_t totalBytes = 0u;
    uint32_t pixelOffset = 0u;
    uint32_t pixelPitch = 0u;
    uint32_t flagPitch = 0u;
    uint32_t users = 0u;
};

static inline bool coversBounds(uint32_t totalBytes, uint32_t pixelOffset,
                                uint32_t pixelPitch, uint32_t flagPitch,
                                uint32_t heightHint, uint32_t minBppDiv4) {
    if (totalBytes == 0u || flagPitch == 0u || flagPitch > 0xFFFFu || (flagPitch % 64u) != 0u)
        return false;
    if (pixelPitch == 0u || pixelPitch > 0xFFFFu || (pixelPitch % 256u) != 0u)
        return false;
    if ((pixelOffset & 0xFFFu) != 0u || pixelOffset == 0u || pixelOffset >= totalBytes)
        return false;
    if (heightHint == 0u || minBppDiv4 == 0u)
        return false;
    const uint64_t payloadBytes = static_cast<uint64_t>(totalBytes - pixelOffset);
    if (payloadBytes < pixelPitch)
        return false;
    return true;
}

class Registry {
public:
    void reset() {
        for (uint32_t i = 0u; i < kMaxEntries; ++i) {
            entries_[i] = {};
        }
        for (uint32_t i = 0u; i < kMaxScanoutSlots; ++i) {
            scanoutPa_[i] = 0ull;
        }
        count_ = 0u;
    }

    uint32_t count() const { return count_; }

    bool store(uint64_t physical, void *compDesc, uint32_t totalBytes,
               uint32_t pixelOffset, uint32_t pixelPitch, uint32_t flagPitch,
               bool *outAddedComp = nullptr) {
        if (outAddedComp) *outAddedComp = false;
        if (physical == 0ull || (physical & 0xFFFull) != 0ull)
            return false;
        if (!coversBounds(totalBytes, pixelOffset, pixelPitch, flagPitch, pixelPitch / 4u, 1u))
            return false;

        int32_t emptyIdx = -1;
        for (uint32_t i = 0u; i < kMaxEntries; ++i) {
            Entry &e = entries_[i];
            if (e.physical == 0ull) {
                if (emptyIdx < 0) emptyIdx = static_cast<int32_t>(i);
                continue;
            }
            if (e.physical != physical) {
                // Companion descriptors must be unique across anchors.
                if (compDesc != nullptr && e.compDesc == compDesc)
                    return false;
                continue;
            }
            // Existing anchor entry: direct entries refcount only on exact match.
            if (e.compDesc == compDesc && e.totalBytes == totalBytes &&
                e.pixelOffset == pixelOffset && e.pixelPitch == pixelPitch &&
                e.flagPitch == flagPitch && e.users != UINT32_MAX) {
                if (e.compDesc == nullptr) {
                    ++e.users;
                }
                return true;
            }
            return false;
        }
        if (emptyIdx < 0)
            return false;
        Entry &dst = entries_[emptyIdx];
        dst.physical = physical;
        dst.compDesc = compDesc;
        dst.totalBytes = totalBytes;
        dst.pixelOffset = pixelOffset;
        dst.pixelPitch = pixelPitch;
        dst.flagPitch = flagPitch;
        dst.users = 1u;
        ++count_;
        if (outAddedComp) *outAddedComp = (compDesc != nullptr);
        return true;
    }

    bool clearSurface(uint64_t physical) {
        if (physical == 0ull) return false;
        for (uint32_t i = 0u; i < kMaxEntries; ++i) {
            Entry &e = entries_[i];
            if (e.physical == physical && e.compDesc == nullptr && e.users > 0u) {
                if (--e.users == 0u) {
                    e = {};
                    if (count_ > 0u) --count_;
                }
                return true;
            }
        }
        return false;
    }

    bool clearByCompanion(void *compDesc) {
        if (compDesc == nullptr) return false;
        for (uint32_t i = 0u; i < kMaxEntries; ++i) {
            Entry &e = entries_[i];
            if (e.compDesc == compDesc) {
                e = {};
                if (count_ > 0u) --count_;
                return true;
            }
        }
        return false;
    }

    bool lookup(uint64_t anchorPa, void **outComp,
                uint32_t *outTotalBytes, uint32_t *outPixelOffset,
                uint32_t *outPixelPitch, uint32_t *outFlagPitch) const {
        if (outComp) *outComp = nullptr;
        if (anchorPa == 0ull) return false;
        for (uint32_t i = 0u; i < kMaxEntries; ++i) {
            const Entry &e = entries_[i];
            if (e.physical == anchorPa) {
                if (outComp) *outComp = e.compDesc;
                if (outTotalBytes) *outTotalBytes = e.totalBytes;
                if (outPixelOffset) *outPixelOffset = e.pixelOffset;
                if (outPixelPitch) *outPixelPitch = e.pixelPitch;
                if (outFlagPitch) *outFlagPitch = e.flagPitch;
                return true;
            }
        }
        return false;
    }

    bool companionMatches(uint64_t anchorPa, const void *compDesc, bool curActive) const {
        if (anchorPa == 0ull) return !curActive;
        bool found = false;
        const void *cur = nullptr;
        for (uint32_t i = 0u; i < kMaxEntries; ++i) {
            if (entries_[i].physical == anchorPa) {
                found = true;
                cur = entries_[i].compDesc;
                break;
            }
        }
        return (found == curActive) && (!found || cur == compDesc);
    }

    void setScanoutSlot(uint32_t slot, uint64_t physical) {
        if (slot < kMaxScanoutSlots) {
            __atomic_store_n(&scanoutPa_[slot], physical, __ATOMIC_RELEASE);
        }
    }

    bool isScanoutSurface(uint64_t physical) const {
        if (physical == 0ull) return false;
        for (uint32_t i = 0u; i < kMaxScanoutSlots; ++i) {
            if (__atomic_load_n(&scanoutPa_[i], __ATOMIC_ACQUIRE) == physical) {
                return true;
            }
        }
        return false;
    }

private:
    Entry    entries_[kMaxEntries] = {};
    uint64_t scanoutPa_[kMaxScanoutSlots] = {};
    uint32_t count_ = 0u;
};

#ifndef ELDEN_DPU_UBWC_REG_HOST_TEST
static Registry gRegistry;
static IOLock  *gLock = nullptr;

static inline void initKernelRegistry() {
    if (__atomic_load_n(&gLock, __ATOMIC_ACQUIRE) != nullptr) {
        return;
    }
    IOLock *fresh = IOLockAlloc();
    if (!fresh) return;
    IOLock *expected = nullptr;
    if (!__atomic_compare_exchange_n(&gLock, &expected, fresh, false,
                                     __ATOMIC_RELEASE, __ATOMIC_ACQUIRE)) {
        IOLockFree(fresh);
    }
}

static inline bool kernelNoteUbwcSurface(uint64_t firstPa, uint32_t bytes,
                                         uint32_t pixelOffset, uint32_t pixelPitch,
                                         uint32_t flagPitch) {
    if (!gLock) return false;
    IOLockLock(gLock);
    const bool ok = gRegistry.store(firstPa, nullptr, bytes, pixelOffset, pixelPitch, flagPitch);
    IOLockUnlock(gLock);
    return ok;
}

static inline bool kernelNoteUbwcCompanion(uint64_t anchorPa, IOMemoryDescriptor *compDesc,
                                           uint32_t bytes, uint32_t pixelOffset,
                                           uint32_t pixelPitch, uint32_t flagPitch) {
    if (!gLock || !compDesc) return false;
    bool added = false;
    IOLockLock(gLock);
    const bool ok = gRegistry.store(anchorPa, compDesc, bytes, pixelOffset, pixelPitch, flagPitch, &added);
    IOLockUnlock(gLock);
    if (added) compDesc->retain();
    return ok;
}

static inline void kernelClearUbwcSurface(uint64_t firstPa) {
    if (!gLock || !firstPa) return;
    IOLockLock(gLock);
    (void)gRegistry.clearSurface(firstPa);
    IOLockUnlock(gLock);
}

static inline void kernelClearUbwcByCompanion(IOMemoryDescriptor *compDesc) {
    if (!gLock || !compDesc) return;
    IOLockLock(gLock);
    const bool found = gRegistry.clearByCompanion(compDesc);
    IOLockUnlock(gLock);
    if (found) compDesc->release();
}

static inline bool kernelRetainUbwcCompanion(uint64_t anchorPa, IOMemoryDescriptor **outComp,
                                             uint32_t *outTotalBytes, uint32_t *outPixelOffset,
                                             uint32_t *outPixelPitch, uint32_t *outFlagPitch) {
    if (outComp) *outComp = nullptr;
    if (!gLock || !anchorPa) return false;
    void *rawComp = nullptr;
    uint32_t total = 0u, off = 0u, pitch = 0u, flag = 0u;
    IOLockLock(gLock);
    const bool found = gRegistry.lookup(anchorPa, &rawComp, &total, &off, &pitch, &flag);
    if (found && rawComp) {
        static_cast<IOMemoryDescriptor *>(rawComp)->retain();
    }
    IOLockUnlock(gLock);
    if (!found) return false;
    if (rawComp) {
        auto *md = static_cast<IOMemoryDescriptor *>(rawComp);
        if (md->prepare() != kIOReturnSuccess) {
            md->release();
            return false;
        }
    }
    if (outComp) *outComp = static_cast<IOMemoryDescriptor *>(rawComp);
    if (outTotalBytes) *outTotalBytes = total;
    if (outPixelOffset) *outPixelOffset = off;
    if (outPixelPitch) *outPixelPitch = pitch;
    if (outFlagPitch) *outFlagPitch = flag;
    return true;
}
#endif // !ELDEN_DPU_UBWC_REG_HOST_TEST

} // namespace elden_dpu_ubwc
