/* SPDX-License-Identifier: MIT */
/* Kernel-side Adreno 830 (A8XX) A2D hardware 90-degree rotated present.
 *
 * Used when logical display rotation is active (sfr=1 / sheng-fb-rotate=1 or 3,
 * 3040x1904 logical landscape -> 1904x3040 portrait GOP) so landscape frames run
 * directly through the Adreno 830 2D blitter (~4-10 ms) instead of scalar CPU
 * rotation (~515 ms), while preserving the CPU path as an automatic fallback.
 *
 * Register layout & rotation enum verified against Mesa freedreno a6xx.xml /
 * tu_clear_blit.cc (CHIP >= A8XX) and A830Regs.h / A830SelfTest.cpp:
 *   - a6xx_rotation: ROTATE_0=0, ROTATE_90=1 (CW 90), ROTATE_180=2,
 *                    ROTATE_270=3 (CCW 90: dst_x = src_y, dst_y = W - 1 - src_x)
 *   - GRAS_A2D_BLT_CNTL=0x8500, SRC_XMIN..YMAX=0x8501..0x8504 (<<8),
 *     DEST_TL=0x8505, DEST_BR=0x8506
 *   - RB_CCU_CACHE_CNTL=0x88E5 (A830 sysmem = 0x087009F0)
 *   - RB_A2D_BLT_CNTL=0x8C00, PIXEL_CNTL=0x8C01,
 *     DEST_BUFFER_INFO/BASE/PITCH=0x8C17..0x8C1A (pitch >> 6)
 *   - SP_A2D_OUTPUT_INFO=0xA9BF (OUTPUT_IFMT_2D_UINT=2, FMT6_32_UINT=0x4B, mask=0xF)
 *   - TPL1_A2D_SRC_TEXTURE_INFO/SIZE/BASE/PITCH=0xB2C0..0xB2C4 (pitch << 3)
 *   - TPL1_A2D_BLT_CNTL=0xB2D2 (A6XX_TEX_2D=1 << 29)
 *   - CP_BLIT=0x2C (OP_SCALE=3)
 */
namespace {

static inline uint32_t eldenPm4OddBit(uint32_t v) {
    uint32_t p = 1;
    while (v) { p ^= 1; v &= v - 1; }
    return p;
}
static inline uint32_t eldenPm4Type4(uint32_t reg, uint32_t count) {
    return 0x40000000u | count | (eldenPm4OddBit(count) << 7) | (reg << 8) | (eldenPm4OddBit(reg) << 27);
}
static inline uint32_t eldenPm4Type7(uint32_t op, uint32_t count) {
    return 0x70000000u | count | (eldenPm4OddBit(count) << 15) | (op << 16) | (eldenPm4OddBit(op) << 23);
}
static inline uint32_t eldenA2dRegXy(uint32_t x, uint32_t y) {
    return (x & 0x3FFFu) | ((y & 0x3FFFu) << 16);
}

struct EldenGpuRotatePresentState {
    static constexpr unsigned kSrcSlots = 32;
    static constexpr unsigned kRingDstSlots = 3;
    static constexpr unsigned kIbSlots = kRingDstSlots; /* R6-GPUK-01: 3 IB slots matching kRingDstSlots */
    static constexpr uint64_t kIbIovaBase  = 0x100000000ULL;
    static constexpr uint64_t kIbIovaStep  = 0x00001000ULL; /* 4096 B per IB slot */
    static constexpr uint64_t kRingDstBase = 0x104000000ULL; /* 3-slot offscreen ring: 0x104M / 0x106M / 0x108M */
    static constexpr uint64_t kRingDstStep = 0x02000000ULL;  /* 32 MiB per ring slot (> 23.15 MiB 1904x3040 BGRA) */
    static constexpr uint64_t kDstIova     = 0x10C000000ULL; /* legacy 0xFC800000 splash dst (disjoint from ring) */
    static constexpr uint64_t kSrcBase     = 0x110000000ULL; /* shifted safely past ring + legacy dst */
    static constexpr uint64_t kSrcStep     = 0x04000000ULL;  /* 64 MiB per slot */

    bool initAttempted = false;
    bool ready = false;
    NativeAdrenoProcessVm *vm = nullptr;
    struct IbSlot {
        NativeAdrenoMemory mem;
        uint64_t handle = 0;
        uint64_t iova = 0;
        uint32_t lastFence = 0;
    };
    IbSlot ibSlots[kIbSlots] = {};
    unsigned nextIbSlot = 0;
    NativeAdrenoMemory dstMem;
    uint64_t dstHandle = 0;
    uint64_t dstPhys = 0;
    size_t dstBytes = 0;

    struct SrcSlot {
        IOMemoryDescriptor *desc = nullptr;
        size_t bytes = 0;
        uint64_t iova = 0;
        uint64_t handle = 0;
        uint64_t used = 0;
        uint32_t lastFence = 0;
        uint32_t inUse = 0; /* R6-GPUK-02: active drain/submit lease preventing LRU eviction across unlock */
        unsigned memIdx = 0;
    };
    SrcSlot slots[kSrcSlots] = {};
    NativeAdrenoMemory memPool[kSrcSlots + 1];
    unsigned spareMemIdx = kSrcSlots;
    bool importBusy = false;
    uint64_t useSeq = 0;
    uint64_t submittedCount = 0;
    uint64_t failedCount = 0;
    struct RingDstSlot {
        IOMemoryDescriptor *desc = nullptr;
        size_t bytes = 0;
        uint64_t iova = 0;
        uint64_t handle = 0;
        uint32_t lastFence = 0;
        NativeAdrenoMemory mem;
    };
    RingDstSlot ringDsts[kRingDstSlots] = {};
    bool ringImportBusy = false;
    uint32_t spikeLogCount = 0;
    bool loggedInit = false;
    bool loggedRingInit = false;
};

static EldenGpuRotatePresentState gRotatePresent;

static IOReturn eldenRotatePresentEnsureVmLocked() {
    if (gRotatePresent.ready) return kIOReturnSuccess;
    if (gRotatePresent.initAttempted) return kIOReturnNotReady;
    if (!g.context || !g.context->ready() || !g.submit || !g.output_bits) return kIOReturnNotReady;
    gRotatePresent.initAttempted = true;

    IOReturn rc = g.context->createVm(&gRotatePresent.vm);
    if (rc || !gRotatePresent.vm || !gRotatePresent.vm->vm()) {
        IOLog("ELDEN_GPU_PRESENT init fail step=createVm rc=0x%x\n", (unsigned)rc);
        return rc ? rc : kIOReturnNoMemory;
    }
    NativeAdrenoVm *vm = gRotatePresent.vm->vm();

    /* R6-GPUK-01: Allocate & map a ring of kIbSlots (3) independent 4096 B IB buffers. */
    for (unsigned i = 0; i < EldenGpuRotatePresentState::kIbSlots; ++i) {
        auto &ib = gRotatePresent.ibSlots[i];
        const uint64_t ibIova = EldenGpuRotatePresentState::kIbIovaBase +
                                uint64_t(i) * EldenGpuRotatePresentState::kIbIovaStep;
        rc = ib.mem.allocate(4096, g.output_bits, true, 4096);
        if (!rc) rc = ib.mem.makeWriteCombined();
        if (!rc) rc = ib.mem.declareSynchronized();
        if (!rc) rc = vm->map(&ib.mem, 0, ibIova, 1u /*R*/, 0, 2, &ib.handle);
        if (rc) {
            IOLog("ELDEN_GPU_PRESENT init fail step=ib slot=%u rc=0x%x\n", i, (unsigned)rc);
            return rc;
        }
        ib.iova = ibIova;
        ib.lastFence = 0;
    }
    gRotatePresent.nextIbSlot = 0;

    for (unsigned i = 0; i < EldenGpuRotatePresentState::kSrcSlots; ++i) {
        gRotatePresent.slots[i].memIdx = i;
        gRotatePresent.slots[i].inUse = 0;
    }
    gRotatePresent.spareMemIdx = EldenGpuRotatePresentState::kSrcSlots;
    gRotatePresent.importBusy = false;
    gRotatePresent.ringImportBusy = false;
    gRotatePresent.ready = true;
    return kIOReturnSuccess;
}

/* R6-GPUK-01: Select a non-in-flight IB slot (or check fixed dstSlot); refuse overwrite while fencePending. */
static IOReturn eldenRotatePresentPickIbLocked(int fixedSlot, unsigned *outIbSlot, uint32_t *outBusyFence) {
    if (outBusyFence) *outBusyFence = 0;
    if (fixedSlot >= 0) {
        const unsigned idx = static_cast<unsigned>(fixedSlot) % EldenGpuRotatePresentState::kIbSlots;
        auto &ib = gRotatePresent.ibSlots[idx];
        if (ib.lastFence && fencePending(ib.lastFence)) {
            if (outBusyFence) *outBusyFence = ib.lastFence;
            return kIOReturnBusy;
        }
        *outIbSlot = idx;
        return kIOReturnSuccess;
    }
    for (unsigned step = 0; step < EldenGpuRotatePresentState::kIbSlots; ++step) {
        const unsigned idx = (gRotatePresent.nextIbSlot + step) % EldenGpuRotatePresentState::kIbSlots;
        auto &ib = gRotatePresent.ibSlots[idx];
        if (!ib.lastFence || !fencePending(ib.lastFence)) {
            gRotatePresent.nextIbSlot = (idx + 1u) % EldenGpuRotatePresentState::kIbSlots;
            *outIbSlot = idx;
            return kIOReturnSuccess;
        }
    }
    if (outBusyFence) *outBusyFence = gRotatePresent.ibSlots[gRotatePresent.nextIbSlot].lastFence;
    return kIOReturnBusy;
}

static IOReturn eldenRotatePresentEnsureInitLocked(uint64_t dstPhys, size_t dstMapBytes) {
    IOReturn rc = eldenRotatePresentEnsureVmLocked();
    if (rc) return rc;
    if (gRotatePresent.dstHandle) {
        if (gRotatePresent.dstPhys == dstPhys && gRotatePresent.dstBytes == dstMapBytes)
            return kIOReturnSuccess;
        return kIOReturnBadArgument;
    }
    NativeAdrenoVm *vm = gRotatePresent.vm->vm();
    rc = gRotatePresent.dstMem.importPhysical(dstPhys, dstMapBytes, g.output_bits);
    if (!rc) rc = vm->map(&gRotatePresent.dstMem, 0, EldenGpuRotatePresentState::kDstIova, 3u /*RW*/, 0, 2, &gRotatePresent.dstHandle);
    if (rc) {
        IOLog("ELDEN_GPU_PRESENT init fail step=dst pa=0x%llx bytes=%zu rc=0x%x\n",
            (unsigned long long)dstPhys, dstMapBytes, (unsigned)rc);
        return rc;
    }
    gRotatePresent.dstPhys = dstPhys;
    gRotatePresent.dstBytes = dstMapBytes;
    return kIOReturnSuccess;
}

static IOReturn eldenRotatePresentMapRingDstLocked(
    IOMemoryDescriptor *dstMemory, size_t dstMapBytes, uint32_t dstSlot, uint64_t *outDstIova) {
    if (!dstMemory || !outDstIova || dstSlot >= EldenGpuRotatePresentState::kRingDstSlots)
        return kIOReturnBadArgument;
    if (!dstMapBytes || dstMapBytes > EldenGpuRotatePresentState::kRingDstStep)
        return kIOReturnBadArgument;

    auto &rs = gRotatePresent.ringDsts[dstSlot];
    if (rs.desc == dstMemory && rs.bytes == dstMapBytes && rs.handle) {
        /* R4-DSP-04: Even on cached dstSlot hit, never overwrite an in-flight rotation blit! */
        if (rs.lastFence && g.ring && eldenRingFencePending(rs.lastFence)) {
            return kIOReturnBusy;
        }
        *outDstIova = rs.iova;
        return kIOReturnSuccess;
    }
    if (gRotatePresent.ringImportBusy) return kIOReturnBusy;
    gRotatePresent.ringImportBusy = true;

    NativeAdrenoVm *vm = gRotatePresent.vm->vm();
    if (rs.handle) {
        /* G12-DISP-SMMU: Never hold g.lock across a 50ms fence wait; return Busy so caller retries cleanly. */
        if (rs.lastFence && g.ring && eldenRingFencePending(rs.lastFence)) {
            gRotatePresent.ringImportBusy = false;
            return kIOReturnBusy;
        }
        IOReturn urc = vm->unmap(rs.handle);
        if (urc) {
            gRotatePresent.ringImportBusy = false;
            return urc;
        }
        rs.handle = 0;
        IOMemoryDescriptor *oldDesc = rs.desc;
        rs.desc = nullptr;
        rs.bytes = 0;
        rs.iova = 0;
        rs.lastFence = 0;
        IOLockUnlock(g.lock);
        (void)rs.mem.release();
        if (oldDesc) oldDesc->release();
        IOLockLock(g.lock);
        if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned() || !gRotatePresent.ready) {
            gRotatePresent.ringImportBusy = false;
            return kIOReturnNotReady;
        }
    }

    IOLockUnlock(g.lock);
    IOReturn rc = rs.mem.importDescriptor(dstMemory, dstMapBytes, g.output_bits);
    IOLockLock(g.lock);
    if (rc) {
        gRotatePresent.ringImportBusy = false;
        return rc;
    }
    if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned() || !gRotatePresent.ready) {
        IOLockUnlock(g.lock);
        (void)rs.mem.release();
        IOLockLock(g.lock);
        gRotatePresent.ringImportBusy = false;
        return kIOReturnNotReady;
    }

    const uint64_t dstIova =
        EldenGpuRotatePresentState::kRingDstBase +
        uint64_t(dstSlot) * EldenGpuRotatePresentState::kRingDstStep;
    rc = gRotatePresent.vm->vm()->map(&rs.mem, 0, dstIova, 3u /*RW*/, 0, 2, &rs.handle);
    if (rc) {
        IOLockUnlock(g.lock);
        (void)rs.mem.release();
        IOLockLock(g.lock);
        gRotatePresent.ringImportBusy = false;
        return rc;
    }

    dstMemory->retain();
    rs.desc = dstMemory;
    rs.bytes = dstMapBytes;
    rs.iova = dstIova;
    rs.lastFence = 0;
    gRotatePresent.ringImportBusy = false;
    *outDstIova = dstIova;
    return kIOReturnSuccess;
}

static unsigned eldenRotatePresentFindSlotLocked(IOMemoryDescriptor *desc, size_t srcMapBytes) {
    for (unsigned i = 0; i < EldenGpuRotatePresentState::kSrcSlots; ++i) {
        auto &s = gRotatePresent.slots[i];
        if (s.desc == desc && s.bytes == srcMapBytes && s.handle) return i;
    }
    return EldenGpuRotatePresentState::kSrcSlots;
}

/* Map or reuse a cached source IOSurface slot.
 * - Runs heavy importDescriptor() and evicted release() OUTSIDE g.lock so App launch
 *   BoMap/Submit calls never contend with 23 MiB surface page walks.
 * - On LRU eviction, waits only on the victim slot's own private-VM lastFence (never
 *   global waitAll(), which previously drained unrelated MobileSMS/backboardd 3D jobs).
 * - Skips redundant second publishForDevice() on miss (vm->map() already publishes once). */
static IOReturn eldenRotatePresentMapSrcLocked(
    IOMemoryDescriptor *desc, size_t srcMapBytes,
    uint64_t *outIova, unsigned *outSlot, bool *outMiss, bool *outEvict,
    unsigned *outDeferredMemIdx, IOMemoryDescriptor **outDeferredDesc) {
    *outMiss = false;
    *outEvict = false;
    *outDeferredMemIdx = EldenGpuRotatePresentState::kSrcSlots + 1u;
    *outDeferredDesc = nullptr;

    unsigned hit = eldenRotatePresentFindSlotLocked(desc, srcMapBytes);
    if (hit < EldenGpuRotatePresentState::kSrcSlots) {
        auto &s = gRotatePresent.slots[hit];
        auto &mem = gRotatePresent.memPool[s.memIdx];
        s.used = ++gRotatePresent.useSeq;
        ++s.inUse; /* R6-GPUK-02: pin slot across potential g.lock release during drain */
        if (!mem.ownerUncached())
            (void)mem.publishForDevice(0, srcMapBytes, false, false, NativeAdrenoPhaseSubmit);
        *outIova = s.iova;
        *outSlot = hit;
        return kIOReturnSuccess;
    }

    *outMiss = true;
    /* Acquire the single static spare NativeAdrenoMemory slot for lock-free import. */
    if (gRotatePresent.importBusy) return kIOReturnBusy;
    const unsigned spareIdx = gRotatePresent.spareMemIdx;
    gRotatePresent.importBusy = true;

    IOLockUnlock(g.lock);
    IOReturn rc = gRotatePresent.memPool[spareIdx].importDescriptor(desc, srcMapBytes, g.output_bits);
    IOLockLock(g.lock);
    if (rc) {
        gRotatePresent.importBusy = false;
        return rc;
    }
    if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned() || !gRotatePresent.ready) {
        IOLockUnlock(g.lock);
        (void)gRotatePresent.memPool[spareIdx].release();
        IOLockLock(g.lock);
        gRotatePresent.importBusy = false;
        return kIOReturnNotReady;
    }

    hit = eldenRotatePresentFindSlotLocked(desc, srcMapBytes);
    if (hit < EldenGpuRotatePresentState::kSrcSlots) {
        auto &s = gRotatePresent.slots[hit];
        auto &mem = gRotatePresent.memPool[s.memIdx];
        s.used = ++gRotatePresent.useSeq;
        ++s.inUse; /* R6-GPUK-02: pin slot across potential g.lock release during drain */
        if (!mem.ownerUncached())
            (void)mem.publishForDevice(0, srcMapBytes, false, false, NativeAdrenoPhaseSubmit);
        *outIova = s.iova;
        *outSlot = hit;
        *outDeferredMemIdx = spareIdx;
        return kIOReturnSuccess;
    }

    unsigned victim = EldenGpuRotatePresentState::kSrcSlots;
    for (unsigned i = 0; i < EldenGpuRotatePresentState::kSrcSlots; ++i) {
        const auto &cand = gRotatePresent.slots[i];
        /* R6-GPUK-02: Never evict/unmap a SrcSlot with an active inUse lease. */
        if (cand.inUse != 0u) continue;
        if (!cand.desc) { victim = i; break; }
        if (victim == EldenGpuRotatePresentState::kSrcSlots ||
            cand.used < gRotatePresent.slots[victim].used) {
            victim = i;
        }
    }
    if (victim >= EldenGpuRotatePresentState::kSrcSlots) {
        *outDeferredMemIdx = spareIdx;
        return kIOReturnBusy;
    }
    auto &slot = gRotatePresent.slots[victim];
    NativeAdrenoVm *vm = gRotatePresent.vm->vm();
    unsigned oldMemIdx = slot.memIdx;
    IOMemoryDescriptor *oldDesc = slot.desc;
    if (oldDesc) {
        *outEvict = true;
        /* G12-DISP-SMMU: Never hold g.lock across a 500ms fence wait; return Busy if victim slot still in flight. */
        if (slot.lastFence && fencePending(slot.lastFence)) {
            *outDeferredMemIdx = spareIdx;
            return kIOReturnBusy;
        }
        if (slot.handle) {
            IOReturn urc = vm->unmap(slot.handle);
            if (urc) {
                *outDeferredMemIdx = spareIdx;
                return urc;
            }
            slot.handle = 0;
        }
        slot.desc = nullptr;
        slot.bytes = 0;
        slot.used = 0;
        slot.lastFence = 0;
    }

    const uint64_t iova = EldenGpuRotatePresentState::kSrcBase + uint64_t(victim) * EldenGpuRotatePresentState::kSrcStep;
    rc = vm->map(&gRotatePresent.memPool[spareIdx], 0, iova, 1u /*R*/, 0, 2, &slot.handle);
    if (rc) {
        if (oldDesc) {
            /* Both spareIdx and oldMemIdx need release outside g.lock. */
            gRotatePresent.spareMemIdx = oldMemIdx;
            IOLockUnlock(g.lock);
            (void)gRotatePresent.memPool[spareIdx].release();
            (void)gRotatePresent.memPool[oldMemIdx].release();
            oldDesc->release();
            IOLockLock(g.lock);
            gRotatePresent.importBusy = false;
        } else {
            *outDeferredMemIdx = spareIdx;
        }
        return rc;
    }

    /* Swap newly mapped spareIdx into victim slot; defer oldMemIdx release outside g.lock. */
    slot.memIdx = spareIdx;
    gRotatePresent.spareMemIdx = oldMemIdx;
    desc->retain();
    slot.desc = desc;
    slot.bytes = srcMapBytes;
    slot.iova = iova;
    slot.used = ++gRotatePresent.useSeq;
    slot.lastFence = 0;
    slot.inUse = 1u; /* R6-GPUK-02: pin newly mapped slot across drain/submit */
    *outIova = iova;
    *outSlot = victim;
    if (oldDesc) {
        *outDeferredMemIdx = oldMemIdx;
        *outDeferredDesc = oldDesc;
    } else {
        gRotatePresent.importBusy = false;
    }
    return kIOReturnSuccess;
}

static size_t eldenBuildA830RotateBlitIb(uint32_t *w,
    uint64_t srcIova, uint64_t srcStride, uint32_t srcW, uint32_t srcH,
    uint64_t dstIova, uint64_t dstStride, uint32_t dstW, uint32_t dstH,
    uint32_t a2dRotate) {
    size_t n = 0;
    /* FMT6_32_UINT (0x4B), R2D_INT32 (7), mask 0xF, SOLID_COLOR=0, ROTATE=a2dRotate */
    const uint32_t bltCntl = (a2dRotate & 7u) | (0x4Bu << 8) | (0xFu << 20) | (7u << 24);
    const uint32_t outInfo = (2u << 1) | (0x4Bu << 3) | (0xFu << 12); /* OUTPUT_IFMT_2D_UINT, FMT6_32_UINT, mask 0xF */
    const uint32_t srcInfo = 0x4Bu | (1u << 20) | (1u << 22);         /* FMT6_32_UINT, TILE6_LINEAR, unk20=1, unk22=1 */

    w[n++] = eldenPm4Type7(0x17u /*CP_THREAD_CONTROL*/, 1);
    w[n++] = (1u << 31) | 1u; /* A8XX_CP_THREAD_SYNC | A8XX_CP_THREAD_BR */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x21u; /* A8XX_EVENT_CCU_CLEAN_COLOR */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x19u; /* A8XX_EVENT_CCU_INVALIDATE_COLOR */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x33u; /* A8XX_EVENT_CACHE_INVALIDATE7 */
    w[n++] = eldenPm4Type7(0x26u /*CP_WAIT_FOR_IDLE*/, 0);

    w[n++] = eldenPm4Type4(0x088E5u /*A8XX_RB_CCU_CACHE_CNTL*/, 1);
    w[n++] = 0x087009F0u; /* A830_RB_CCU_CACHE_CNTL_SYSMEM */

    w[n++] = eldenPm4Type4(0x08C00u /*A8XX_RB_A2D_BLT_CNTL..PIXEL_CNTL*/, 2);
    w[n++] = bltCntl;
    w[n++] = 0u; /* PIXEL_OP_DISABLED */

    w[n++] = eldenPm4Type4(0x08500u /*A8XX_GRAS_A2D_BLT_CNTL..DEST_BR*/, 7);
    w[n++] = bltCntl;
    w[n++] = 0u;                   /* SRC_XMIN */
    w[n++] = (srcW - 1u) << 8;     /* SRC_XMAX */
    w[n++] = 0u;                   /* SRC_YMIN */
    w[n++] = (srcH - 1u) << 8;     /* SRC_YMAX */
    w[n++] = eldenA2dRegXy(0u, 0u);
    w[n++] = eldenA2dRegXy(dstW - 1u, dstH - 1u);

    w[n++] = eldenPm4Type4(0x0B2D2u /*A8XX_TPL1_A2D_BLT_CNTL*/, 1);
    w[n++] = 1u << 29; /* A8XX_TEX_2D */

    w[n++] = eldenPm4Type4(0x0A9BFu /*A8XX_SP_A2D_OUTPUT_INFO*/, 1);
    w[n++] = outInfo;

    w[n++] = eldenPm4Type4(0x0B2C0u /*A8XX_TPL1_A2D_SRC_TEXTURE_INFO..PITCH*/, 5);
    w[n++] = srcInfo;
    w[n++] = (srcW & 0x7FFFu) | ((srcH & 0x7FFFu) << 15);
    w[n++] = uint32_t(srcIova);
    w[n++] = uint32_t(srcIova >> 32);
    w[n++] = uint32_t(srcStride) << 3; /* A7XX+/A8XX: PITCH in bits [23:3] */

    w[n++] = eldenPm4Type4(0x08C17u /*A8XX_RB_A2D_DEST_BUFFER_INFO..PITCH*/, 4);
    w[n++] = 0x4Bu; /* FMT6_32_UINT, TILE6_LINEAR, swap=0 */
    w[n++] = uint32_t(dstIova);
    w[n++] = uint32_t(dstIova >> 32);
    w[n++] = uint32_t(dstStride >> 6); /* RB_A2D_DEST_BUFFER_PITCH: bytes >> 6 */

    /* G12-DISP-SMMU: Trimmed redundant pre/post-blit CP_WAIT_FOR_IDLE (4x -> 2x) while preserving
     * CCU clean + final WFI ordering before CP_CACHE_FLUSH_TS. */
    w[n++] = eldenPm4Type7(0x2Cu /*CP_BLIT*/, 1);
    w[n++] = 3u; /* A8XX_CP_BLIT_OP_SCALE */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x21u; /* A8XX_EVENT_CCU_CLEAN_COLOR */
    w[n++] = eldenPm4Type7(0x26u /*CP_WAIT_FOR_IDLE*/, 0);
    return n;
}

} // namespace

extern "C" int elden_gpu_rotate_present(
    IOMemoryDescriptor *srcMemory, uint64_t srcAllocation, uint64_t srcStride,
    uint32_t srcWidth, uint32_t srcHeight,
    uint64_t dstPhysical, uint64_t dstBytes, uint64_t dstStride,
    uint32_t dstWidth, uint32_t dstHeight,
    unsigned rotateMode) {
    EldenGpuCallLease lease(&eldenGate);
    if (!lease) return kIOReturnNotReady;
    if (!g.published || !g.lock || !g.context || !g.submit || !g.clock.now_us) return kIOReturnNotReady;
    if (!srcMemory || !srcWidth || !srcHeight || !dstWidth || !dstHeight) return kIOReturnBadArgument;
    if (rotateMode != 0 && rotateMode != 1 && rotateMode != 3) return kIOReturnBadArgument;
    if (rotateMode == 0) {
        if (srcWidth != dstWidth || srcHeight != dstHeight) return kIOReturnBadArgument;
    } else {
        if (srcWidth != dstHeight || srcHeight != dstWidth) return kIOReturnBadArgument;
    }
    if (srcWidth > 16384 || srcHeight > 16384 || dstWidth > 16384 || dstHeight > 16384) return kIOReturnBadArgument;
    if ((srcStride & 63) || srcStride < uint64_t(srcWidth) * 4) return kIOReturnBadArgument;
    if ((dstStride & 63) || dstStride < uint64_t(dstWidth) * 4) return kIOReturnBadArgument;
    if ((dstPhysical & 4095) || !dstBytes) return kIOReturnBadArgument;

    const size_t srcMapBytes = size_t((srcAllocation + 4095ULL) & ~4095ULL);
    const size_t dstMapBytes = size_t((dstBytes + 4095ULL) & ~4095ULL);
    if (srcMapBytes < size_t(srcStride * srcHeight) || dstMapBytes < size_t(dstStride * dstHeight))
        return kIOReturnBadArgument;
    if (srcMapBytes > (64ULL << 20) || dstMapBytes > (64ULL << 20))
        return kIOReturnBadArgument;

    /* A8XX ROTATE_0 (0) = 0 deg (mode==0); ROTATE_270 (3) = 90 deg CCW (mode==1); ROTATE_90 (1) = 90 deg CW (mode==3). */
    const uint32_t a2dRotate = (rotateMode == 0) ? 0u : ((rotateMode == 1) ? 3u : 1u);
    uint32_t fence = 0;
    uint64_t srcIova = 0;
    unsigned srcSlot = EldenGpuRotatePresentState::kSrcSlots;
    bool mapMiss = false;
    bool mapEvict = false;
    unsigned deferredMemIdx = EldenGpuRotatePresentState::kSrcSlots + 1u;
    IOMemoryDescriptor *deferredDesc = nullptr;
    IOReturn rc = kIOReturnSuccess;

    struct EldenPresentWaitGuard {
        bool active;
        EldenPresentWaitGuard() : active(true) { __atomic_fetch_add(&gEldenPresentWaiting, 1u, __ATOMIC_ACQ_REL); }
        void release() { if (active) { active = false; __atomic_fetch_sub(&gEldenPresentWaiting, 1u, __ATOMIC_ACQ_REL); } }
        ~EldenPresentWaitGuard() { release(); }
    } presentGuard;

    const uint64_t tEnter = g.clock.now_us(g.clock.cookie);
    IOLockLock(g.lock);
    const uint64_t tLocked = g.clock.now_us(g.clock.cookie);
    if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned()) {
        IOLockUnlock(g.lock);
        return kIOReturnNotReady;
    }
    rc = eldenRotatePresentEnsureInitLocked(dstPhysical, dstMapBytes);
    if (!rc) rc = eldenRotatePresentMapSrcLocked(
        srcMemory, srcMapBytes, &srcIova, &srcSlot, &mapMiss, &mapEvict,
        &deferredMemIdx, &deferredDesc);
    const uint64_t tMapped = g.clock.now_us(g.clock.cookie);
    /* Wave 28l: drain prior VM outside g.lock in table_mode_==1 so neither present nor user submits hold g.lock across waitAll(). */
    if (!rc && g.submit->tableMode() == 1 && gEldenLastSubmitVm != gRotatePresent.vm->vm()) {
        const uint64_t drainBegan = g.clock.now_us(g.clock.cookie);
        while (!g.ring->poisoned()) {
            (void)g.submit->retireCompleted(g.lock);
            if (!g.submit->outstanding()) break;
            const uint64_t elapsed = g.clock.now_us(g.clock.cookie) - drainBegan;
            if (elapsed >= 200000ULL) {
                /* G12-DISP-SMMU: table_mode_==1 drain timeout MUST return kIOReturnTimeout, never fall through. */
                rc = kIOReturnTimeout;
                break;
            }
            const uint32_t drainFence = g.ring->lastSubmitted();
            IOLockUnlock(g.lock);
            eldenWaitFenceOutsideLock(drainFence, 200000ULL - elapsed);
            IOLockLock(g.lock);
            if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned() || !gRotatePresent.ready) {
                rc = kIOReturnNotReady;
                break;
            }
        }
    }
    const uint64_t tDrained = g.clock.now_us(g.clock.cookie);
    unsigned ibSlot = 0;
    uint32_t ibBusyFence = 0;
    if (!rc) rc = eldenRotatePresentPickIbLocked(-1, &ibSlot, &ibBusyFence);
    if (!rc) {
        auto &ibObj = gRotatePresent.ibSlots[ibSlot];
        uint32_t *ibWords = static_cast<uint32_t *>(ibObj.mem.mapping());
        const size_t wordCount = eldenBuildA830RotateBlitIb(
            ibWords, srcIova, srcStride, srcWidth, srcHeight,
            EldenGpuRotatePresentState::kDstIova, dstStride, dstWidth, dstHeight, a2dRotate);
        __asm__ volatile("dsb sy" ::: "memory");
        NativeAdrenoSubmitBuffer ib{ibObj.handle, ibObj.iova, wordCount * 4};
        EldenGpuOobScope oobScope(true);
        if (!oobScope.ok()) {
            rc = kIOReturnIOError;
        } else {
            g.submit->nextPriority(0);
            rc = g.submit->submit(gRotatePresent.vm->vm(), &ib, 1, 0, &fence, &g.clock);
            g.submit->nextPriority(-1);
        }
        if (!rc) {
            gEldenLastSubmitVm = gRotatePresent.vm->vm();
            ibObj.lastFence = fence;
            if (srcSlot < EldenGpuRotatePresentState::kSrcSlots)
                gRotatePresent.slots[srcSlot].lastFence = fence;
        }
    }
    if (srcSlot < EldenGpuRotatePresentState::kSrcSlots && gRotatePresent.slots[srcSlot].inUse > 0u) {
        --gRotatePresent.slots[srcSlot].inUse;
    }
    const uint64_t tSubmitted = g.clock.now_us(g.clock.cookie);
    IOLockUnlock(g.lock);
    presentGuard.release();

    /* Release evicted/duplicate descriptor memory outside g.lock, then return spare pool slot. */
    if (deferredMemIdx <= EldenGpuRotatePresentState::kSrcSlots) {
        (void)gRotatePresent.memPool[deferredMemIdx].release();
        if (deferredDesc) deferredDesc->release();
        IOLockLock(g.lock);
        gRotatePresent.importBusy = false;
        IOLockUnlock(g.lock);
    }

    if (rc) {
        ++gRotatePresent.failedCount;
        if (gRotatePresent.failedCount <= 4)
            IOLog("ELDEN_GPU_PRESENT submit fail mode=%u a2d_rot=%u rc=0x%x\n", rotateMode, a2dRotate, (unsigned)rc);
        return rc;
    }

    /* Wave 28l: lock-free hardware fence poll outside g.lock (bounded 200 ms). Once HW fence retires,
     * CCU_CLEAN_COLOR + CP_WAIT_FOR_IDLE have already flushed dst to DRAM; use TryLock for immediate
     * job retirement, deferring to next retireCompleted() if g.lock is momentarily busy. */
    const uint64_t began = g.clock.now_us(g.clock.cookie);
    const uint64_t timeoutUs = 200000ULL;
    rc = kIOReturnTimeout;
    for (;;) {
        const uint64_t waited = g.clock.now_us(g.clock.cookie) - began;
        if (!eldenRingFencePending(fence)) {
            if (g.ring->poisoned()) {
                IOLockLock(g.lock);
                rc = g.submit->wait(fence, &g.clock, 0);
                IOLockUnlock(g.lock);
            } else if (IOLockTryLock(g.lock)) {
                rc = g.submit->wait(fence, &g.clock, 0);
                IOLockUnlock(g.lock);
            } else {
                rc = kIOReturnSuccess;
            }
            break;
        }
        if (waited >= timeoutUs) {
            IOLockLock(g.lock);
            rc = g.submit->wait(fence, &g.clock, 0);
            IOLockUnlock(g.lock);
            break;
        }
        /* G12-DISP-SMMU: idle() returning non-zero must not cause 0-us false timeout before timeoutUs. */
        if (g.clock.idle) (void)g.clock.idle(g.clock.cookie);
        else IODelay(50);
    }

    if (rc) {
        ++gRotatePresent.failedCount;
        if (gRotatePresent.failedCount <= 4)
            IOLog("ELDEN_GPU_PRESENT wait fail fence=%u rc=0x%x\n", fence, (unsigned)rc);
        return rc;
    }

    const uint64_t tDone = g.clock.now_us(g.clock.cookie);
    const uint64_t totalUs = tDone - tEnter;
    if (totalUs > 2000ULL && gRotatePresent.spikeLogCount < 32u) {
        ++gRotatePresent.spikeLogCount;
        const uint32_t slowTag = __atomic_load_n(&gEldenLockLastSlowTag, __ATOMIC_RELAXED);
        const uint64_t slowUs = __atomic_load_n(&gEldenLockLastSlowUs, __ATOMIC_RELAXED);
        IOLog("ELDEN_GPU_PRESENT spike total_us=%llu lock_us=%llu map_us=%llu drain_us=%llu submit_us=%llu wait_us=%llu miss=%u evict=%u fence=%u holder=%u/%llu\n",
            (unsigned long long)totalUs, (unsigned long long)(tLocked - tEnter),
            (unsigned long long)(tMapped - tLocked), (unsigned long long)(tDrained - tMapped),
            (unsigned long long)(tSubmitted - tDrained), (unsigned long long)(tDone - tSubmitted),
            (unsigned)mapMiss, (unsigned)mapEvict, fence, slowTag, (unsigned long long)slowUs);
    }

    ++gRotatePresent.submittedCount;
    if (!gRotatePresent.loggedInit) {
        gRotatePresent.loggedInit = true;
        IOLog("\nELDEN_GPU_PRESENT ok rotate_mode=%u a2d_rot=%u src=%ux%u(stride=%llu) dst=%ux%u(stride=%llu) pa=0x%llx fence=%u\n",
            rotateMode, a2dRotate, srcWidth, srcHeight, (unsigned long long)srcStride,
            dstWidth, dstHeight, (unsigned long long)dstStride, (unsigned long long)dstPhysical, fence);
    }
    return kIOReturnSuccess;
}

/* Wave 31-Sprint 1: Non-blocking A2D Present submit + GPU IRQ retirement poll.
 * Eliminates both 200 ms IODelay(10) CPU busy-spins inside Display IOWorkLoop:
 *  1. If table_mode_==1 and a prior VM is still outstanding, returns kIOReturnBusy with
 *     *outDrainFence set so NativeLegacyDisplay can arm native_adreno_arm_display_watch()
 *     and yield the IOWorkLoop until the GPU retirement IRQ arrives.
 *  2. After submitting the A2D blit IB, returns kIOReturnSuccess with *outFence set
 *     immediately without spinning; completion is checked via elden_gpu_rotate_present_poll().
 */
extern "C" int elden_gpu_rotate_present_submit(
    IOMemoryDescriptor *srcMemory, uint64_t srcAllocation, uint64_t srcStride,
    uint32_t srcWidth, uint32_t srcHeight,
    uint64_t dstPhysical, uint64_t dstBytes, uint64_t dstStride,
    uint32_t dstWidth, uint32_t dstHeight,
    unsigned rotateMode, uint32_t *outFence, uint32_t *outDrainFence) {
    if (outFence) *outFence = 0;
    if (outDrainFence) *outDrainFence = 0;
    EldenGpuCallLease lease(&eldenGate);
    if (!lease) return kIOReturnNotReady;
    if (!g.published || !g.lock || !g.context || !g.submit || !g.clock.now_us) return kIOReturnNotReady;
    if (!srcMemory || !srcWidth || !srcHeight || !dstWidth || !dstHeight || !outFence) return kIOReturnBadArgument;
    if (rotateMode != 0 && rotateMode != 1 && rotateMode != 3) return kIOReturnBadArgument;
    if (rotateMode == 0) {
        if (srcWidth != dstWidth || srcHeight != dstHeight) return kIOReturnBadArgument;
    } else {
        if (srcWidth != dstHeight || srcHeight != dstWidth) return kIOReturnBadArgument;
    }
    if (srcWidth > 16384 || srcHeight > 16384 || dstWidth > 16384 || dstHeight > 16384) return kIOReturnBadArgument;
    if ((srcStride & 63) || srcStride < uint64_t(srcWidth) * 4) return kIOReturnBadArgument;
    if ((dstStride & 63) || dstStride < uint64_t(dstWidth) * 4) return kIOReturnBadArgument;
    if ((dstPhysical & 4095) || !dstBytes) return kIOReturnBadArgument;

    const size_t srcMapBytes = size_t((srcAllocation + 4095ULL) & ~4095ULL);
    const size_t dstMapBytes = size_t((dstBytes + 4095ULL) & ~4095ULL);
    if (srcMapBytes < size_t(srcStride * srcHeight) || dstMapBytes < size_t(dstStride * dstHeight))
        return kIOReturnBadArgument;
    if (srcMapBytes > (64ULL << 20) || dstMapBytes > (64ULL << 20))
        return kIOReturnBadArgument;

    const uint32_t a2dRotate = (rotateMode == 0) ? 0u : ((rotateMode == 1) ? 3u : 1u);
    uint32_t fence = 0;
    uint32_t drainFence = 0;
    uint64_t srcIova = 0;
    unsigned srcSlot = EldenGpuRotatePresentState::kSrcSlots;
    bool mapMiss = false;
    bool mapEvict = false;
    unsigned deferredMemIdx = EldenGpuRotatePresentState::kSrcSlots + 1u;
    IOMemoryDescriptor *deferredDesc = nullptr;
    IOReturn rc = kIOReturnSuccess;

    IOLockLock(g.lock);
    if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned()) {
        IOLockUnlock(g.lock);
        return kIOReturnNotReady;
    }
    rc = eldenRotatePresentEnsureInitLocked(dstPhysical, dstMapBytes);
    if (!rc) rc = eldenRotatePresentMapSrcLocked(
        srcMemory, srcMapBytes, &srcIova, &srcSlot, &mapMiss, &mapEvict,
        &deferredMemIdx, &deferredDesc);
    if (!rc && g.submit->tableMode() == 1 && gEldenLastSubmitVm != gRotatePresent.vm->vm()) {
        (void)g.submit->retireCompleted(g.lock);
        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||
            !gRotatePresent.ready || !gRotatePresent.vm) {
            rc = kIOReturnNotReady;
        } else if (g.submit->outstanding()) {
            drainFence = g.ring->lastSubmitted();
            rc = kIOReturnBusy;
        }
    }
    unsigned ibSlot = 0;
    uint32_t ibBusyFence = 0;
    if (!rc) rc = eldenRotatePresentPickIbLocked(-1, &ibSlot, &ibBusyFence);
    if (rc == kIOReturnBusy && drainFence == 0 && ibBusyFence != 0) drainFence = ibBusyFence;
    if (!rc) {
        auto &ibObj = gRotatePresent.ibSlots[ibSlot];
        uint32_t *ibWords = static_cast<uint32_t *>(ibObj.mem.mapping());
        const size_t wordCount = eldenBuildA830RotateBlitIb(
            ibWords, srcIova, srcStride, srcWidth, srcHeight,
            EldenGpuRotatePresentState::kDstIova, dstStride, dstWidth, dstHeight, a2dRotate);
        __asm__ volatile("dsb sy" ::: "memory");
        NativeAdrenoSubmitBuffer ib{ibObj.handle, ibObj.iova, wordCount * 4};
        EldenGpuOobScope oobScope(true);
        if (!oobScope.ok()) {
            rc = kIOReturnIOError;
        } else {
            g.submit->nextPriority(0);
            rc = g.submit->submit(gRotatePresent.vm->vm(), &ib, 1, 0, &fence, &g.clock);
            g.submit->nextPriority(-1);
        }
        if (!rc) {
            gEldenLastSubmitVm = gRotatePresent.vm->vm();
            ibObj.lastFence = fence;
            if (srcSlot < EldenGpuRotatePresentState::kSrcSlots)
                gRotatePresent.slots[srcSlot].lastFence = fence;
        } else if (rc == kIOReturnBusy && drainFence == 0 && g.ring) {
            drainFence = g.ring->lastSubmitted();
        }
    }
    if (srcSlot < EldenGpuRotatePresentState::kSrcSlots && gRotatePresent.slots[srcSlot].inUse > 0u) {
        --gRotatePresent.slots[srcSlot].inUse;
    }
    IOLockUnlock(g.lock);

    if (deferredMemIdx <= EldenGpuRotatePresentState::kSrcSlots) {
        (void)gRotatePresent.memPool[deferredMemIdx].release();
        if (deferredDesc) deferredDesc->release();
        IOLockLock(g.lock);
        gRotatePresent.importBusy = false;
        IOLockUnlock(g.lock);
    }

    if (rc == kIOReturnBusy) {
        if (outDrainFence) *outDrainFence = drainFence;
        return kIOReturnBusy;
    }
    if (rc) {
        ++gRotatePresent.failedCount;
        if (gRotatePresent.failedCount <= 4)
            IOLog("ELDEN_GPU_PRESENT async submit fail mode=%u a2d_rot=%u rc=0x%x\n", rotateMode, a2dRotate, (unsigned)rc);
        return rc;
    }

    *outFence = fence;
    ++gRotatePresent.submittedCount;
    if (!gRotatePresent.loggedInit) {
        gRotatePresent.loggedInit = true;
        IOLog("\nELDEN_GPU_PRESENT async ok rotate_mode=%u a2d_rot=%u src=%ux%u(stride=%llu) dst=%ux%u(stride=%llu) pa=0x%llx fence=%u\n",
            rotateMode, a2dRotate, srcWidth, srcHeight, (unsigned long long)srcStride,
            dstWidth, dstHeight, (unsigned long long)dstStride, (unsigned long long)dstPhysical, fence);
    }
    return kIOReturnSuccess;
}

/* Wave 47 Pack #16: Non-blocking A2D rotated present into an offscreen 3-slot
 * portrait IOMemoryDescriptor ring (0x104000000 / 0x106000000 / 0x108000000)
 * for Pack #10 APPS_SMMU Bank 2 zero-copy direct scanout. */
extern "C" int elden_gpu_rotate_present_submit_to_desc(
    IOMemoryDescriptor *srcMemory, uint64_t srcAllocation, uint64_t srcStride,
    uint32_t srcWidth, uint32_t srcHeight,
    IOMemoryDescriptor *dstMemory, uint64_t dstAllocation, uint64_t dstStride,
    uint32_t dstWidth, uint32_t dstHeight,
    uint32_t dstSlot, unsigned rotateMode,
    uint32_t *outFence, uint32_t *outDrainFence) {
    if (outFence) *outFence = 0;
    if (outDrainFence) *outDrainFence = 0;
    EldenGpuCallLease lease(&eldenGate);
    if (!lease) return kIOReturnNotReady;
    if (!g.published || !g.lock || !g.context || !g.submit || !g.ring || !g.clock.now_us) return kIOReturnNotReady;
    if (!srcMemory || !dstMemory || !outFence || !srcWidth || !srcHeight || !dstWidth || !dstHeight)
        return kIOReturnBadArgument;
    if (dstSlot >= EldenGpuRotatePresentState::kRingDstSlots) return kIOReturnBadArgument;
    if (rotateMode != 0 && rotateMode != 1 && rotateMode != 3) return kIOReturnBadArgument;
    if (rotateMode == 0) {
        if (srcWidth != dstWidth || srcHeight != dstHeight) return kIOReturnBadArgument;
    } else {
        if (srcWidth != dstHeight || srcHeight != dstWidth) return kIOReturnBadArgument;
    }
    if (srcWidth > 16384 || srcHeight > 16384 || dstWidth > 16384 || dstHeight > 16384) return kIOReturnBadArgument;
    if ((srcStride & 63) || srcStride < uint64_t(srcWidth) * 4) return kIOReturnBadArgument;
    if ((dstStride & 63) || dstStride < uint64_t(dstWidth) * 4) return kIOReturnBadArgument;
    if (!dstAllocation) return kIOReturnBadArgument;

    const size_t srcMapBytes = size_t((srcAllocation + 4095ULL) & ~4095ULL);
    const size_t dstMapBytes = size_t((dstAllocation + 4095ULL) & ~4095ULL);
    if (srcMapBytes < size_t(srcStride * srcHeight) || dstMapBytes < size_t(dstStride * dstHeight))
        return kIOReturnBadArgument;
    if (srcMapBytes > (64ULL << 20) || dstMapBytes > EldenGpuRotatePresentState::kRingDstStep)
        return kIOReturnBadArgument;

    const uint32_t a2dRotate = (rotateMode == 0) ? 0u : ((rotateMode == 1) ? 3u : 1u);
    uint32_t fence = 0;
    uint32_t drainFence = 0;
    uint64_t srcIova = 0;
    uint64_t dstIova = 0;
    unsigned srcSlot = EldenGpuRotatePresentState::kSrcSlots;
    bool mapMiss = false;
    bool mapEvict = false;
    unsigned deferredMemIdx = EldenGpuRotatePresentState::kSrcSlots + 1u;
    IOMemoryDescriptor *deferredDesc = nullptr;
    IOReturn rc = kIOReturnSuccess;

    IOLockLock(g.lock);
    if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned()) {
        IOLockUnlock(g.lock);
        return kIOReturnNotReady;
    }
    rc = eldenRotatePresentEnsureVmLocked();
    if (!rc) rc = eldenRotatePresentMapRingDstLocked(dstMemory, dstMapBytes, dstSlot, &dstIova);
    if (!rc) rc = eldenRotatePresentMapSrcLocked(
        srcMemory, srcMapBytes, &srcIova, &srcSlot, &mapMiss, &mapEvict,
        &deferredMemIdx, &deferredDesc);
    if (!rc && g.submit->tableMode() == 1 && gEldenLastSubmitVm != gRotatePresent.vm->vm()) {
        (void)g.submit->retireCompleted(g.lock);
        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||
            !gRotatePresent.vm) {
            rc = kIOReturnNotReady;
        } else if (g.submit->outstanding()) {
            drainFence = g.ring->lastSubmitted();
            rc = kIOReturnBusy;
        }
    }
    unsigned ibSlot = 0;
    uint32_t ibBusyFence = 0;
    if (!rc) rc = eldenRotatePresentPickIbLocked(static_cast<int>(dstSlot), &ibSlot, &ibBusyFence);
    if (rc == kIOReturnBusy && drainFence == 0 && ibBusyFence != 0) drainFence = ibBusyFence;
    if (!rc) {
        auto &ibObj = gRotatePresent.ibSlots[ibSlot];
        uint32_t *ibWords = static_cast<uint32_t *>(ibObj.mem.mapping());
        const size_t wordCount = eldenBuildA830RotateBlitIb(
            ibWords, srcIova, srcStride, srcWidth, srcHeight,
            dstIova, dstStride, dstWidth, dstHeight, a2dRotate);
        __asm__ volatile("dsb sy" ::: "memory");
        NativeAdrenoSubmitBuffer ib{ibObj.handle, ibObj.iova, wordCount * 4};
        EldenGpuOobScope oobScope(true);
        if (!oobScope.ok()) {
            rc = kIOReturnIOError;
        } else {
            g.submit->nextPriority(0);
            rc = g.submit->submit(gRotatePresent.vm->vm(), &ib, 1, 0, &fence, &g.clock);
            g.submit->nextPriority(-1);
        }
        if (!rc) {
            gEldenLastSubmitVm = gRotatePresent.vm->vm();
            ibObj.lastFence = fence;
            if (srcSlot < EldenGpuRotatePresentState::kSrcSlots)
                gRotatePresent.slots[srcSlot].lastFence = fence;
            gRotatePresent.ringDsts[dstSlot].lastFence = fence;
        } else if (rc == kIOReturnBusy && drainFence == 0 && g.ring) {
            drainFence = g.ring->lastSubmitted();
        }
    }
    if (srcSlot < EldenGpuRotatePresentState::kSrcSlots && gRotatePresent.slots[srcSlot].inUse > 0u) {
        --gRotatePresent.slots[srcSlot].inUse;
    }
    IOLockUnlock(g.lock);

    if (deferredMemIdx <= EldenGpuRotatePresentState::kSrcSlots) {
        (void)gRotatePresent.memPool[deferredMemIdx].release();
        if (deferredDesc) deferredDesc->release();
        IOLockLock(g.lock);
        gRotatePresent.importBusy = false;
        IOLockUnlock(g.lock);
    }

    if (rc == kIOReturnBusy) {
        if (outDrainFence) *outDrainFence = drainFence;
        return kIOReturnBusy;
    }
    if (rc) {
        ++gRotatePresent.failedCount;
        if (gRotatePresent.failedCount <= 4)
            IOLog("ELDEN_GPU_PRESENT ring submit fail slot=%u mode=%u a2d_rot=%u rc=0x%x\n",
                dstSlot, rotateMode, a2dRotate, (unsigned)rc);
        return rc;
    }

    *outFence = fence;
    ++gRotatePresent.submittedCount;
    if (!gRotatePresent.loggedRingInit) {
        gRotatePresent.loggedRingInit = true;
        IOLog("\nELDEN_GPU_PRESENT ring ok slot=%u iova=0x%llx rotate_mode=%u a2d_rot=%u src=%ux%u(stride=%llu) dst=%ux%u(stride=%llu) fence=%u\n",
            dstSlot, (unsigned long long)dstIova, rotateMode, a2dRotate,
            srcWidth, srcHeight, (unsigned long long)srcStride,
            dstWidth, dstHeight, (unsigned long long)dstStride, fence);
    }
    return kIOReturnSuccess;
}

extern "C" int elden_gpu_rotate_present_poll(uint32_t fence, bool forceRetire) {
    EldenGpuCallLease lease(&eldenGate);
    if (!lease) return kIOReturnNotReady;
    if (!g.published || !g.lock || !g.submit || !g.ring) return kIOReturnNotReady;
    if (!forceRetire && eldenRingFencePending(fence))
        return kIOReturnBusy;
    IOReturn rc = kIOReturnSuccess;
    if (forceRetire || g.ring->poisoned()) {
        IOLockLock(g.lock);
        rc = g.submit->wait(fence, &g.clock, 0);
        IOLockUnlock(g.lock);
        if (rc) {
            ++gRotatePresent.failedCount;
            if (gRotatePresent.failedCount <= 4)
                IOLog("ELDEN_GPU_PRESENT async timeout fence=%u rc=0x%x\n", fence, (unsigned)rc);
        }
    } else if (IOLockTryLock(g.lock)) {
        rc = g.submit->wait(fence, &g.clock, 0);
        IOLockUnlock(g.lock);
    } else {
        /* G12-DISP-SMMU: Do not silently claim success when g.lock TryLock fails; let caller retry cleanly. */
        rc = kIOReturnBusy;
    }
    return rc;
}
