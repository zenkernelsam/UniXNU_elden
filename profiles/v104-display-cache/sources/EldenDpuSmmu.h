#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 46 Offline Patch Pack #10: Phase DPU-3 Step 3
// SM8750 APPS_SMMU (0x15000000) SID 0x800 Context Bank 2 in-place 67-page
// 4 KiB AArch64 LPAE Stage-1 page-table engine for Lenovo Y700 Elden (TB322FC).
//
// Aligned with UniXNU-xiaomipad8pro-lenzhang@db63836a (PianoDpu DpuSmmu.h /
// DpuFlip.cpp) and locked to real-silicon DPU-1 telemetry (Wave 46-Sprint 2):
//   - APPS_SMMU 0x15000000 SID 0x800:
//       grp=2 smr=0x80020800 s2cr=0x2(translate) bank=2
//       cbar=0x1f000(s1_s2byp) va64=1 sctlr=0xe0 m=0, sid800=bankOff matches=1
//   - Boot splash: 0xFC800000 (len 0x02B00000) preserved via L1[2..3] 1 GiB
//     RW identity blocks so UEFI GOP scanout continues uninterrupted on M=1.
//
// Safety invariants (Touch-DMA 5/5 red line):
//   - Global Space 0 & 1 (SMR/S2CR/CBAR/CBA2R) are mapped STRICTLY READ-ONLY
//     (kIOMapReadOnly): physically impossible to write SMR or S2CR.
//   - Only Context Bank 2 page is mapped RW, guarded by a strict offset
//     whitelist and non-wzr ARM64 stores (Qualcomm trapped SMMU MMIO rule).
//   - TCR2.SEP is forced to 7 (bit 31=1 IOVA 0xFC800000 never faults);
//     SCTLR.CFCFG is cleared to 0 (terminate faults, never stall display).
//   - Any setup, readback, TLB sync, or 50 ms watch failure rolls Bank 2 back
//     in place to saved found registers (SCTLR=0xe0, M=0).
//   - Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func,
//     streaming L3 programming (0 large stack arrays, every stack frame <= 256 B).

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_DPU_SMMU_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/OSBase.h>
#endif

namespace elden_dpu_smmu {

// -----------------------------------------------------------------------------
// Verified SM8750 APPS_SMMU constants (ARM IHI 0062 / DPU-1 silicon-locked)
// -----------------------------------------------------------------------------
static constexpr uint64_t kSmmuPhys          = 0x15000000ull;
static constexpr uint32_t kSmmuGlobalBytes   = 0x00002000u; // Global Space 0 + 1 (RO only)
static constexpr uint32_t kSmmuMaxBytes      = 0x00100000u; // 1 MiB SMMU aperture bound

static constexpr uint32_t kExpectedSid       = 0x0800u;
static constexpr uint32_t kExpectedGroup     = 2u;
static constexpr uint32_t kExpectedBank      = 2u;

// Global Space 0 / 1 read-only offsets (NEVER written)
static constexpr uint32_t kRegIdr0           = 0x0020u;
static constexpr uint32_t kRegIdr1           = 0x0024u;
static constexpr uint32_t kRegIdr2           = 0x0028u;
static constexpr uint32_t kRegSmrBase        = 0x0800u;
static constexpr uint32_t kRegS2crBase       = 0x0C00u;
static constexpr uint32_t kRegCbarBase       = 0x1000u;
static constexpr uint32_t kRegCba2rBase      = 0x1800u;

static constexpr uint32_t kIdr0S1ts          = 1u << 30;
static constexpr uint32_t kIdr2Ptfs4k        = 1u << 12;
static constexpr uint32_t kPaBits[6]         = {32u, 36u, 40u, 42u, 44u, 48u};

// Context Bank page offsets (whitelisted for Bank 2 only)
static constexpr uint32_t kCbSctlr           = 0x000u;
static constexpr uint32_t kCbResume          = 0x008u;
static constexpr uint32_t kCbTcr2            = 0x010u;
static constexpr uint32_t kCbTtbr0Lo         = 0x020u;
static constexpr uint32_t kCbTtbr0Hi         = 0x024u;
static constexpr uint32_t kCbTcr             = 0x030u;
static constexpr uint32_t kCbMair0           = 0x038u;
static constexpr uint32_t kCbMair1           = 0x03Cu;
static constexpr uint32_t kCbFsr             = 0x058u;
static constexpr uint32_t kCbFarLo           = 0x060u;
static constexpr uint32_t kCbFarHi           = 0x064u;
static constexpr uint32_t kCbFsynr0          = 0x068u;
static constexpr uint32_t kCbTlbiAll         = 0x618u;
static constexpr uint32_t kCbTlbival         = 0x620u;
static constexpr uint32_t kCbTlbSync         = 0x7F0u;
static constexpr uint32_t kCbTlbStatus       = 0x7F4u;

// SCTLR / FSR / TCR / MAIR fields
static constexpr uint32_t kSctlrM            = 1u << 0;
static constexpr uint32_t kSctlrCfre         = 1u << 5;
static constexpr uint32_t kSctlrCfie         = 1u << 6;
static constexpr uint32_t kSctlrCfcfg        = 1u << 7; // MUST be 0 (terminate, never stall)
static constexpr uint32_t kFsrFaults         = 0xC00001FEu;
static constexpr uint32_t kFsrSs             = 1u << 30;
static constexpr uint32_t kT0sz              = 32u;
static constexpr uint32_t kTcrS1             = kT0sz | (1u << 23); // 4K, NC walks, EPD1=1
static constexpr uint32_t kMair0Nc           = 0x44u;              // Attr0 = Normal NC

// 67-page 4 KiB LPAE table layout (100% aligned with PianoDpu DpuSmmu.h)
//   Page  0     : L1 (L1[0]->L2, L1[2..3]=1 GiB RW identity 0x80000000..0xFFFFFFFF)
//   Page  1     : L2 (L2[128..192]->L3 pages 2..66)
//   Pages 2..65 : 4 x 16 L3 tables = 4 x 32 MiB surface windows (0x10000000..0x17FFFFFF)
//   Page  66    : 1 auxiliary L3 table (reserved / cursor alignment, total = 67 pages)
static constexpr uint32_t kWindowBase        = 0x10000000u;
static constexpr uint32_t kSlotBytes         = 32u << 20;          // 32 MiB per window
static constexpr uint32_t kSlots             = 4u;
static constexpr uint32_t kSlotPages         = kSlotBytes / 4096u; // 8192 PTEs
static constexpr uint32_t kL3PerSlot         = kSlotBytes >> 21;   // 16 L3 pages/slot
static constexpr uint32_t kGuardPages        = 4u;                 // 16 KiB zero guard
static constexpr uint32_t kGuardBytes        = kGuardPages * 4096u;
static constexpr uint32_t kMaxSurfacePages   = kSlotPages - kGuardPages; // 8188 pages
static constexpr uint32_t kL1Page            = 0u;
static constexpr uint32_t kL2Page            = 1u;
static constexpr uint32_t kL3FirstPage       = 2u;
static constexpr uint32_t kAuxL3Page         = kL3FirstPage + kSlots * kL3PerSlot; // 66
static constexpr uint32_t kTablePages        = kAuxL3Page + 1u;                    // 67
static constexpr uint64_t kTableBytes        = static_cast<uint64_t>(kTablePages) * 4096ull;
static constexpr uint64_t kIdentityBase      = 0x80000000ull;

// Y700-Elden (16G / 13.8G) valid physical DRAM aperture
static constexpr uint64_t kEldenDramBase     = 0x80000000ull;
static constexpr uint64_t kEldenDramEnd      = 0x1000000000ull; // 64 GiB upper sanity bound

// VMSAv8-64 Stage-1 descriptors
static constexpr uint64_t kOutMask           = 0x0000FFFFFFFFF000ull;
static constexpr uint64_t kDescTable         = 3ull;
static constexpr uint64_t kDescBlock         = 1ull;
static constexpr uint64_t kDescPage          = 3ull;
static constexpr uint64_t kDescAf            = 1ull << 10;
static constexpr uint64_t kDescPxn           = 1ull << 53;
static constexpr uint64_t kDescXn            = 1ull << 54;

static_assert(kTablePages == 67u, "LPAE table must be exactly 67 pages");
static_assert((kWindowBase >> 30) == 0u && (((kWindowBase + kSlots * kSlotBytes) - 1u) >> 30) == 0u,
              "IOVA windows must stay inside L1[0]");

static inline uint32_t slotIova(uint32_t slot) {
    return kWindowBase + kSlotBytes * slot;
}

static inline uint32_t tcr2S1(uint32_t pasize) {
    return (pasize & 7u) | (7u << 15); // SEP=7 mandatory on SM8750
}

static inline uint64_t s1LeafAttrs(bool writable) {
    /* P0-2: Explicit SH=2 (Outer Shareable) for coherent DPU SMMU stage-1 walks. */
    return kDescAf | (2ull << 8) | (writable ? (1ull << 6) : (3ull << 6)) | kDescXn | kDescPxn;
}

static inline uint64_t s1BlockDesc(uint64_t pa, bool writable) {
    return (pa & kOutMask) | s1LeafAttrs(writable) | kDescBlock;
}

static inline uint64_t s1PageDesc(uint64_t pa, bool writable) {
    return (pa & kOutMask) | s1LeafAttrs(writable) | kDescPage;
}

static inline uint64_t s1TableDesc(uint64_t pa) {
    return (pa & kOutMask) | kDescTable;
}

static inline bool smrCoversSid(uint32_t smr, uint32_t sid) {
    if ((smr & (1u << 31)) == 0u) return false; // VALID=0
    const uint32_t id = smr & 0x7FFFu;
    const uint32_t mask = (smr >> 16) & 0x7FFFu;
    return (sid & ~mask) == (id & ~mask);
}

static inline bool bankWriteOffsetAllowed(uint32_t off) {
    switch (off) {
        case kCbSctlr:
        case kCbResume:
        case kCbTcr2:
        case kCbTtbr0Lo:
        case kCbTtbr0Hi:
        case kCbTcr:
        case kCbMair0:
        case kCbFsr:
        case kCbTlbiAll:
        case kCbTlbival:
        case kCbTlbSync:
            return true;
        default:
            return false;
    }
}

// -----------------------------------------------------------------------------
// Pure-scalar ARM64 MMIO & cache maintenance (NEVER emits wzr/xzr stores)
// -----------------------------------------------------------------------------
static inline uint32_t smmuRd32(uintptr_t addr) {
    uint32_t val = 0u;
#if defined(__aarch64__)
    __asm__ volatile("ldr %w0, [%1]" : "=r"(val) : "r"(addr) : "memory");
#else
    val = *reinterpret_cast<const volatile uint32_t *>(addr);
#endif
    return val;
}

static inline void smmuWr32NoWzr(uintptr_t addr, uint32_t val) {
#if defined(__aarch64__)
    uint32_t reg = val;
    __asm__ volatile("" : "+r"(reg)); // Prevent compiler from folding 0 into wzr
    __asm__ volatile("str %w0, [%1]" : : "r"(reg), "r"(addr) : "memory");
#else
    *reinterpret_cast<volatile uint32_t *>(addr) = val;
#endif
}

static inline void smmuWr64NoXzr(uintptr_t addr, uint64_t val) {
#if defined(__aarch64__)
    uint64_t reg = val;
    __asm__ volatile("" : "+r"(reg)); // Prevent compiler from folding 0 into xzr
    __asm__ volatile("str %x0, [%1]" : : "r"(reg), "r"(addr) : "memory");
#else
    *reinterpret_cast<volatile uint64_t *>(addr) = val;
#endif
}

static inline void dsbSy() {
#if defined(__aarch64__)
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

// Wave 14.2-HW-2: Clean (and optionally invalidate) CPU D-cache to Point of Coherency
// for non-coherent SMMU/DPU DMA. Avoids XNU flush_dcache64() degrading to a bare `dsb sy`
// under __ARM_COHERENT_IO__ (BaldurOverlay.inc tbCleanPoC).
static inline void cleanPoC(const void *ptr, size_t bytes, bool invalidate) {
    if (!ptr || bytes == 0u) return;
#if defined(__aarch64__)
    uint64_t ctr = 0ull;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    uintptr_t line = static_cast<uintptr_t>(4u) << ((ctr >> 16) & 15u);
    if (line < 64u) line = 64u;
    const uintptr_t start = reinterpret_cast<uintptr_t>(ptr) & ~(line - 1u);
    const uintptr_t end = reinterpret_cast<uintptr_t>(ptr) + bytes;
    __asm__ volatile("dsb ish" ::: "memory");
    for (uintptr_t a = start; a < end; a += line) {
        if (invalidate) {
            __asm__ volatile("dc civac, %0" : : "r"(a) : "memory");
        } else {
            __asm__ volatile("dc cvac, %0" : : "r"(a) : "memory");
        }
    }
    dsbSy();
#else
    (void)ptr;
    (void)bytes;
    (void)invalidate;
#endif
}

// Clean CPU D-cache to Point of Coherency for non-coherent SMMU/DPU walks.
static inline void cleanCacheRange(const void *ptr, size_t bytes) {
    cleanPoC(ptr, bytes, false);
}

// -----------------------------------------------------------------------------
// Pure-scalar POD state (0 __DATA,__mod_init_func)
// -----------------------------------------------------------------------------
struct BankRegs {
    uint32_t sctlr;
    uint32_t tcr2;
    uint32_t ttbr0lo;
    uint32_t ttbr0hi;
    uint32_t tcr;
    uint32_t mair0;
    uint32_t mair1;
};

struct SmmuState {
    bool      ready;
    bool      enabled;
    uint32_t  pages;
    uint32_t  banks;
    uint32_t  bankIndex;
    uint32_t  bankOffset;
    uint32_t  pasize;
    uint16_t  asid;
    uint64_t  paLimit;
    BankRegs  found;

    // 67-page contiguous LPAE table + 16 KiB zeroed guard buffer
#ifndef ELDEN_DPU_SMMU_HOST_TEST
    IOMemoryDescriptor       *globalDesc;
    IOMemoryMap              *globalMap;
    IOMemoryDescriptor       *bankDesc;
    IOMemoryMap              *bankMap;
    IOBufferMemoryDescriptor *tableBuf;
    IOBufferMemoryDescriptor *guardBuf;
#endif
    uintptr_t globalVa;
    uintptr_t bankVa;
    uint64_t *tableCpu;
    uint64_t  tablePa;
    uint64_t  guardPa;

    uint64_t  bankStores;
    uint64_t  refusedStores;
};

static inline uint64_t *tablePage(const SmmuState &s, uint32_t pageIdx) {
    return s.tableCpu + static_cast<size_t>(pageIdx) * 512u;
}

static inline uint64_t tablePagePa(const SmmuState &s, uint32_t pageIdx) {
    return s.tablePa + static_cast<uint64_t>(pageIdx) * 4096ull;
}

static inline uint64_t *slotL3(const SmmuState &s, uint32_t slot) {
    return tablePage(s, kL3FirstPage + slot * kL3PerSlot);
}

static inline uint32_t rdGlobalRo(const SmmuState &s, uint32_t off) {
    if (!s.globalVa || (off & 3u) != 0u || off > kSmmuGlobalBytes - 4u) return 0xFFFFFFFFu;
    return smmuRd32(s.globalVa + off);
}

static inline uint32_t rdBank32(const SmmuState &s, uint32_t off) {
    if (!s.bankVa || (off & 3u) != 0u || off > 0xFFCu) return 0xFFFFFFFFu;
    return smmuRd32(s.bankVa + off);
}

static inline void wrBank32Guarded(SmmuState &s, uint32_t off, uint32_t val) {
    if (!s.bankVa || (off & 3u) != 0u || off > 0xFFCu || !bankWriteOffsetAllowed(off)) {
        __atomic_fetch_add(&s.refusedStores, 1ull, __ATOMIC_RELAXED);
        return;
    }
    smmuWr32NoWzr(s.bankVa + off, val);
    __atomic_fetch_add(&s.bankStores, 1ull, __ATOMIC_RELAXED);
}

static inline void wrBank64Guarded(SmmuState &s, uint32_t off, uint64_t val) {
    if (!s.bankVa || (off & 7u) != 0u || off != kCbTlbival) {
        __atomic_fetch_add(&s.refusedStores, 1ull, __ATOMIC_RELAXED);
        return;
    }
    smmuWr64NoXzr(s.bankVa + off, val);
    __atomic_fetch_add(&s.bankStores, 1ull, __ATOMIC_RELAXED);
}

// Build initial 67-page LPAE table:
//   L1[0]    -> L2
//   L1[2..3] -> 1 GiB RW identity blocks covering 0x80000000..0xFFFFFFFF (0xFC800000 splash)
//   L2[128..192] -> L3 pages 2..66 (4 x 32 MiB surface windows + 1 aux L3)
static __attribute__((noinline)) void buildInitialTables(SmmuState &s) {
    const size_t totalEntries = static_cast<size_t>(kTablePages) * 512u;
    for (size_t i = 0u; i < totalEntries; ++i) {
        s.tableCpu[i] = 0ull;
    }
    uint64_t *l1 = tablePage(s, kL1Page);
    uint64_t *l2 = tablePage(s, kL2Page);
    l1[0] = s1TableDesc(tablePagePa(s, kL2Page));
    l1[2] = s1BlockDesc(kIdentityBase, true);
    l1[3] = s1BlockDesc(kIdentityBase + 0x40000000ull, true);
    const uint32_t l2BaseIdx = kWindowBase >> 21; // 128
    for (uint32_t k = 0u; k <= kSlots * kL3PerSlot; ++k) {
        l2[l2BaseIdx + k] = s1TableDesc(tablePagePa(s, kL3FirstPage + k));
    }
    cleanCacheRange(s.tableCpu, static_cast<size_t>(kTableBytes));
}

#ifndef ELDEN_DPU_SMMU_HOST_TEST

static inline bool waitTlbSync(SmmuState &s, uint32_t maxPolls) {
    wrBank32Guarded(s, kCbTlbSync, 0xFFFFFFFFu);
    dsbSy();
    for (uint32_t i = 0u; i < maxPolls; ++i) {
        if ((rdBank32(s, kCbTlbStatus) & 1u) == 0u) return true;
        IODelay(1);
    }
    return false;
}

static inline bool tlbInvalidateAll(SmmuState &s) {
    wrBank32Guarded(s, kCbTlbiAll, 0xFFFFFFFFu);
    dsbSy();
    return waitTlbSync(s, 100000u);
}

static inline bool tlbInvalidateRange(SmmuState &s, uint32_t iova, uint32_t pageCount) {
    /* G12-DISP-SMMU: Eliminate 5,657-write per-frame TLBIVAL storm (>32 pages -> single TLBIALL + sync). */
    if (pageCount > 32u) {
        return tlbInvalidateAll(s);
    }
    const uint64_t tag = static_cast<uint64_t>(s.asid & 0xFFu) << 48;
    const uint64_t basePfn = static_cast<uint64_t>(iova >> 12);
    for (uint32_t i = 0u; i < pageCount; ++i) {
        wrBank64Guarded(s, kCbTlbival, tag | (basePfn + i));
    }
    dsbSy();
    if (waitTlbSync(s, 5000u)) return true;
    return tlbInvalidateAll(s);
}

static inline void clearBankFault(SmmuState &s) {
    const uint32_t fsr = rdBank32(s, kCbFsr);
    if ((fsr & kFsrSs) != 0u) {
        wrBank32Guarded(s, kCbResume, 1u);
    }
    if ((fsr & kFsrFaults) != 0u) {
        wrBank32Guarded(s, kCbFsr, fsr & kFsrFaults);
    }
    dsbSy();
}

static inline uint32_t checkBankFault(const SmmuState &s, uint32_t *farLoOut, uint32_t *farHiOut, uint32_t *fsynr0Out) {
    const uint32_t fsr = rdBank32(s, kCbFsr);
    if ((fsr & kFsrFaults) != 0u) {
        if (farLoOut)  *farLoOut  = rdBank32(s, kCbFarLo);
        if (farHiOut)  *farHiOut  = rdBank32(s, kCbFarHi);
        if (fsynr0Out) *fsynr0Out = rdBank32(s, kCbFsynr0);
    }
    return fsr & kFsrFaults;
}

// In-place rollback: disables M=0 first (splash continues untranslated),
// restores saved found registers (SCTLR=0xe0, M=0), clears faults, syncs TLB.
static __attribute__((noinline)) bool restoreBankInPlace(SmmuState &s) {
    if (!s.bankVa) return false;
    wrBank32Guarded(s, kCbSctlr, s.found.sctlr & ~kSctlrM);
    dsbSy();
    clearBankFault(s);
    wrBank32Guarded(s, kCbTtbr0Lo, s.found.ttbr0lo);
    wrBank32Guarded(s, kCbTtbr0Hi, s.found.ttbr0hi);
    wrBank32Guarded(s, kCbTcr2, s.found.tcr2);
    wrBank32Guarded(s, kCbMair0, s.found.mair0);
    wrBank32Guarded(s, kCbTcr, s.found.tcr);
    dsbSy();
    const bool synced = tlbInvalidateAll(s);
    if ((s.found.sctlr & kSctlrM) != 0u) {
        wrBank32Guarded(s, kCbSctlr, s.found.sctlr);
        dsbSy();
    }
    const uint32_t rbSctlr = rdBank32(s, kCbSctlr);
    const uint32_t rbTtbr0 = rdBank32(s, kCbTtbr0Lo);
    const uint32_t rbTcr   = rdBank32(s, kCbTcr);
    s.enabled = false;
    const bool ok = synced &&
                    ((rbSctlr & kSctlrM) == (s.found.sctlr & kSctlrM)) &&
                    (rbTtbr0 == s.found.ttbr0lo) &&
                    (rbTcr == s.found.tcr);
    IOLog("\nELDEN_DPU_SMMU restore_bank=%u bank=%u sctlr=0x%08x (want=0x%08x) synced=%u\n",
          ok ? 1u : 0u, s.bankIndex, rbSctlr, s.found.sctlr, synced ? 1u : 0u);
    return ok;
}

static __attribute__((noinline)) bool allocContiguousBuf(IOBufferMemoryDescriptor *&bmd,
                                                         uint64_t bytes,
                                                         uint64_t *paOut) {
    if (!bmd) {
        bmd = IOBufferMemoryDescriptor::inTaskWithOptions(
            kernel_task,
            static_cast<IOOptionBits>(kIODirectionInOut) |
                static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous) |
                static_cast<IOOptionBits>(kIOMemoryMapperNone),
            bytes, 16384u);
    }
    if (!bmd) return false;
    IOByteCount segLen = 0;
    const addr64_t pa = bmd->getPhysicalSegment(0, &segLen, kIOMemoryMapperNone);
    if (!pa || (pa & 0x3FFFull) != 0ull || segLen < bytes || !bmd->getBytesNoCopy()) {
        return false;
    }
    *paOut = static_cast<uint64_t>(pa);
    return true;
}

static __attribute__((noinline)) void teardown(SmmuState &s) {
    if (s.enabled) {
        (void)restoreBankInPlace(s);
    }
    s.ready = false;
    s.enabled = false;
    s.globalVa = 0;
    s.bankVa = 0;
    s.tableCpu = nullptr;
    s.tablePa = 0;
    s.guardPa = 0;
    if (s.bankMap)    { s.bankMap->release();    s.bankMap = nullptr; }
    if (s.bankDesc)   { s.bankDesc->release();   s.bankDesc = nullptr; }
    if (s.globalMap)  { s.globalMap->release();  s.globalMap = nullptr; }
    if (s.globalDesc) { s.globalDesc->release(); s.globalDesc = nullptr; }
    if (s.guardBuf)   { s.guardBuf->release();   s.guardBuf = nullptr; }
    if (s.tableBuf)   { s.tableBuf->release();   s.tableBuf = nullptr; }
}

// Verify locked SID 0x800 -> grp=2 -> bank=2 (Stage-1, VA64=1, M=0) strictly
// via RO global mapping, build 67-page LPAE table, enable Bank 2 in place,
// watch 50 ms for 0 FSR faults; auto-rollback on any mismatch or fault.
static __attribute__((noinline)) bool initAndEnableBank2(SmmuState &s) {
    if (s.ready && s.enabled) return true;

    // 1. Map Global Space 0 & 1 STRICTLY READ-ONLY (never writable)
    s.globalDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kSmmuPhys), kSmmuGlobalBytes, kIODirectionIn);
    if (s.globalDesc) {
        s.globalMap = s.globalDesc->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
    }
    if (!s.globalMap || s.globalMap->getVirtualAddress() == 0 || s.globalMap->getLength() < kSmmuGlobalBytes) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=global_map\n");
        teardown(s);
        return false;
    }
    s.globalVa = static_cast<uintptr_t>(s.globalMap->getVirtualAddress());

    // 2. Read-only verification of IDR0/1/2 + SMR[2] + S2CR[2] + CBAR[2] + CBA2R[2]
    const uint32_t idr0  = rdGlobalRo(s, kRegIdr0);
    const uint32_t idr1  = rdGlobalRo(s, kRegIdr1);
    const uint32_t idr2  = rdGlobalRo(s, kRegIdr2);
    const uint32_t smr2  = rdGlobalRo(s, kRegSmrBase + 4u * kExpectedGroup);
    const uint32_t s2cr2 = rdGlobalRo(s, kRegS2crBase + 4u * kExpectedGroup);
    const uint32_t cbar2 = rdGlobalRo(s, kRegCbarBase + 4u * kExpectedBank);
    const uint32_t cba2  = rdGlobalRo(s, kRegCba2rBase + 4u * kExpectedBank);

    const uint32_t pages = 1u << (((idr1 >> 28) & 7u) + 1u);
    const uint32_t banks = idr1 & 0xFFu;
    const uint32_t s2crType = (s2cr2 >> 16) & 3u; // 0 = translate
    const uint32_t s2crBank = s2cr2 & 0xFFu;
    const uint32_t cbarType = (cbar2 >> 16) & 3u; // 1 = Stage 1, Stage 2 bypass
    const uint32_t va64     = cba2 & 1u;
    const uint32_t oas      = (idr2 >> 4) & 0xFu;

    const bool idrOk = ((idr0 & kIdr0S1ts) != 0u) &&
                       ((idr1 >> 31) == 0u) && (pages > 0u) && (pages <= 128u) &&
                       (banks > kExpectedBank) && (banks <= 128u) &&
                       (static_cast<uint64_t>(pages + banks) * 4096ull <= kSmmuMaxBytes) &&
                       ((idr2 & kIdr2Ptfs4k) != 0u) && (oas >= 1u);
    const bool routeOk = smrCoversSid(smr2, kExpectedSid) &&
                         (s2crType == 0u) && (s2crBank == kExpectedBank) &&
                         (cbarType == 1u) && (va64 == 1u);

    IOLog("\nELDEN_DPU_SMMU probe idr_ok=%u route_ok=%u smr2=0x%08x s2cr2=0x%08x cbar2=0x%08x cba2=0x%08x pages=%u banks=%u oas=%u\n",
          idrOk ? 1u : 0u, routeOk ? 1u : 0u, smr2, s2cr2, cbar2, cba2, pages, banks, oas);
    if (!idrOk || !routeOk) {
        teardown(s);
        return false;
    }

    s.pages      = pages;
    s.banks      = banks;
    s.bankIndex  = kExpectedBank;
    s.bankOffset = (pages + kExpectedBank) * 4096u;
    s.pasize     = oas > 5u ? 5u : oas;
    s.paLimit    = (kPaBits[s.pasize] >= 48u) ? (1ull << 48) : (1ull << kPaBits[s.pasize]);

    // 3. Map ONLY Context Bank 2 page (4 KiB) RW
    s.bankDesc = IOMemoryDescriptor::withPhysicalAddress(
        static_cast<IOPhysicalAddress>(kSmmuPhys + s.bankOffset), 0x1000u, kIODirectionInOut);
    if (s.bankDesc) {
        s.bankMap = s.bankDesc->map(kIOMapAnywhere | kIOMapInhibitCache);
    }
    if (!s.bankMap || s.bankMap->getVirtualAddress() == 0 || s.bankMap->getLength() < 0x1000u) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=bank2_map off=0x%x\n", s.bankOffset);
        teardown(s);
        return false;
    }
    s.bankVa = static_cast<uintptr_t>(s.bankMap->getVirtualAddress());

    // 4. Snapshot Bank 2 found registers (expect SCTLR=0xe0, M=0)
    s.found.sctlr   = rdBank32(s, kCbSctlr);
    s.found.tcr2    = rdBank32(s, kCbTcr2);
    s.found.ttbr0lo = rdBank32(s, kCbTtbr0Lo);
    s.found.ttbr0hi = rdBank32(s, kCbTtbr0Hi);
    s.found.tcr     = rdBank32(s, kCbTcr);
    s.found.mair0   = rdBank32(s, kCbMair0);
    s.found.mair1   = rdBank32(s, kCbMair1);
    s.asid          = static_cast<uint16_t>((s.found.ttbr0hi >> 16) & 0xFFFFu);

    if ((s.found.sctlr & kSctlrM) != 0u) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=bank2_already_enabled sctlr=0x%08x\n", s.found.sctlr);
        teardown(s);
        return false;
    }

    // 5. Allocate 67-page LPAE table + 16 KiB zeroed guard buffer
    if (!allocContiguousBuf(s.tableBuf, kTableBytes, &s.tablePa) ||
        !allocContiguousBuf(s.guardBuf, kGuardBytes, &s.guardPa) ||
        s.tablePa >= s.paLimit || s.guardPa >= s.paLimit) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=alloc_tables table_pa=0x%llx guard_pa=0x%llx\n",
              static_cast<unsigned long long>(s.tablePa),
              static_cast<unsigned long long>(s.guardPa));
        teardown(s);
        return false;
    }
    s.tableCpu = static_cast<uint64_t *>(s.tableBuf->getBytesNoCopy());
    bzero(s.guardBuf->getBytesNoCopy(), kGuardBytes);
    cleanCacheRange(s.guardBuf->getBytesNoCopy(), kGuardBytes);
    buildInitialTables(s);

    // 6. Program Bank 2 in place (TTBR0 / TCR2 / MAIR0 / TCR), readback, TLBIALL, SCTLR.M=1
    const uint32_t wantTtbrLo = static_cast<uint32_t>(s.tablePa & 0xFFFFFFFFull);
    const uint32_t wantTtbrHi = static_cast<uint32_t>(s.tablePa >> 32) | (s.found.ttbr0hi & 0xFFFF0000u);
    const uint32_t wantTcr2   = tcr2S1(s.pasize);
    const uint32_t wantSctlr  = (s.found.sctlr & ~kSctlrCfcfg) | kSctlrM | kSctlrCfre | kSctlrCfie;

    wrBank32Guarded(s, kCbTtbr0Lo, wantTtbrLo);
    wrBank32Guarded(s, kCbTtbr0Hi, wantTtbrHi);
    wrBank32Guarded(s, kCbTcr2, wantTcr2);
    wrBank32Guarded(s, kCbMair0, kMair0Nc);
    wrBank32Guarded(s, kCbTcr, kTcrS1);
    dsbSy();

    if (rdBank32(s, kCbTtbr0Lo) != wantTtbrLo ||
        rdBank32(s, kCbTtbr0Hi) != wantTtbrHi ||
        rdBank32(s, kCbTcr) != kTcrS1) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=reg_readback\n");
        (void)restoreBankInPlace(s);
        teardown(s);
        return false;
    }

    clearBankFault(s);
    if (!tlbInvalidateAll(s)) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=tlb_sync\n");
        (void)restoreBankInPlace(s);
        teardown(s);
        return false;
    }

    wrBank32Guarded(s, kCbSctlr, wantSctlr);
    dsbSy();
    const uint32_t rbSctlr = rdBank32(s, kCbSctlr);
    if ((rbSctlr & kSctlrM) == 0u) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=sctlr_m_readback rb=0x%08x\n", rbSctlr);
        (void)restoreBankInPlace(s);
        teardown(s);
        return false;
    }

    // 7. Watch 50 ms (100 x 500 us) to prove 0xFC800000 splash scans fault-free through L1[3]
    uint32_t faultFsr = 0u, farLo = 0u, farHi = 0u, fsynr0 = 0u;
    for (uint32_t elapsedUs = 0u; elapsedUs < 50000u; elapsedUs += 500u) {
        faultFsr = checkBankFault(s, &farLo, &farHi, &fsynr0);
        if (faultFsr != 0u) break;
        IODelay(500);
    }
    if (faultFsr != 0u) {
        IOLog("\nELDEN_DPU_SMMU init=FAIL reason=watch_fault fsr=0x%08x far=0x%08x%08x fsynr0=0x%08x\n",
              faultFsr, farHi, farLo, fsynr0);
        (void)restoreBankInPlace(s);
        teardown(s);
        return false;
    }

    s.ready = true;
    s.enabled = true;
    IOLog("\nELDEN_DPU_SMMU init=PASS bank=%u off=0x%x pages=%u table_pa=0x%llx sctlr=0x%08x->0x%08x stores=%llu refused=%llu\n",
          s.bankIndex, s.bankOffset, kTablePages,
          static_cast<unsigned long long>(s.tablePa),
          s.found.sctlr, rbSctlr,
          static_cast<unsigned long long>(s.bankStores),
          static_cast<unsigned long long>(s.refusedStores));
    return true;
}

// Streaming zero-stack-array mapping of an IOSurface's wired IOMemoryDescriptor
// into one 32 MiB IOVA slot (RO pages + 4 zeroed guard pages), followed by
// DC CVAC + DSB SY + TLB invalidation.
static __attribute__((noinline)) bool mapSlotFromDescriptor(SmmuState &s,
                                                            uint32_t slot,
                                                            IOMemoryDescriptor *md,
                                                            uint64_t byteLength,
                                                            uint32_t *mappedPagesOut,
                                                            const char **whyOut) {
    if (!s.ready || !s.enabled || slot >= kSlots || !md || byteLength == 0ull) {
        if (whyOut) *whyOut = "not_ready";
        return false;
    }
    const uint64_t mdLen = md->getLength();
    if (byteLength > mdLen) {
        if (whyOut) *whyOut = "length_exceeds_md";
        return false;
    }
    const uint64_t needPages64 = (byteLength + 4095ull) >> 12;
    if (needPages64 == 0ull || needPages64 > kMaxSurfacePages) {
        if (whyOut) *whyOut = "exceeds_window";
        return false;
    }
    const uint32_t needPages = static_cast<uint32_t>(needPages64);
    uint64_t *l2 = tablePage(s, kL2Page);
    uint64_t *l3 = slotL3(s, slot);
    const uint32_t slotL2Base = (kWindowBase >> 21) + slot * kL3PerSlot;

    /* P0-2: Strict ARMv8 Break-Before-Make (BBM) before mutating any L2/L3 slot entries:
     * 1) Zero all L2 descriptors for this slot + DC CVAC + DSB SY.
     * 2) Invalidate bank TLB + sync (if timeout, restoreBankInPlace and abort).
     * 3) Populate or clear L3 safely while L2==0 + DC CVAC + DSB SY.
     * 4) Write new L2 2 MiB block / L3 table descriptors + DC CVAC + DSB SY. */
    for (uint32_t b = 0u; b < kL3PerSlot; ++b) {
        l2[slotL2Base + b] = 0ull;
    }
    cleanCacheRange(&l2[slotL2Base], static_cast<size_t>(kL3PerSlot) * 8u);
    dsbSy();
    if (!tlbInvalidateAll(s)) {
        (void)restoreBankInPlace(s);
        if (whyOut) *whyOut = "bbm_tlb_inv_timeout";
        return false;
    }

    uint32_t written = 0u;
    for (uint64_t off = 0ull; off < byteLength;) {
        const uint64_t remaining = byteLength - off;
        IOByteCount seg = 0;
        const addr64_t pa = md->getPhysicalSegment(off, &seg, kIOMemoryMapperNone);
        if (!pa || !seg) {
            for (uint32_t i = 0u; i < kSlotPages; ++i) l3[i] = 0ull;
            cleanCacheRange(l3, static_cast<size_t>(kSlotPages) * 8u);
            dsbSy();
            if (whyOut) *whyOut = "no_phys_seg";
            return false;
        }
        if ((pa & 0xFFFull) != 0ull || (seg < remaining && (seg & 0xFFFull) != 0ull)) {
            for (uint32_t i = 0u; i < kSlotPages; ++i) l3[i] = 0ull;
            cleanCacheRange(l3, static_cast<size_t>(kSlotPages) * 8u);
            dsbSy();
            if (whyOut) *whyOut = "unaligned_seg";
            return false;
        }
        const uint64_t span = seg < remaining ? static_cast<uint64_t>(seg) : remaining;
        const uint64_t segPages = (span + 4095ull) >> 12;
        if (segPages > static_cast<uint64_t>(needPages - written)) {
            for (uint32_t i = 0u; i < kSlotPages; ++i) l3[i] = 0ull;
            cleanCacheRange(l3, static_cast<size_t>(kSlotPages) * 8u);
            dsbSy();
            if (whyOut) *whyOut = "page_overflow";
            return false;
        }
        for (uint64_t i = 0ull; i < segPages; ++i) {
            const uint64_t pagePa = static_cast<uint64_t>(pa) + i * 4096ull;
            if (pagePa < kEldenDramBase || pagePa >= kEldenDramEnd || pagePa >= s.paLimit) {
                for (uint32_t k = 0u; k < kSlotPages; ++k) l3[k] = 0ull;
                cleanCacheRange(l3, static_cast<size_t>(kSlotPages) * 8u);
                dsbSy();
                if (whyOut) *whyOut = "pa_out_of_dram";
                return false;
            }
            l3[written++] = s1PageDesc(pagePa, false); // DPU reads surface RO
        }
        off += span;
    }

    for (uint32_t g = 0u; g < kGuardPages; ++g) {
        l3[written + g] = s1PageDesc(s.guardPa + static_cast<uint64_t>(g) * 4096ull, false);
    }
    for (uint32_t z = written + kGuardPages; z < kSlotPages; ++z) {
        l3[z] = 0ull;
    }
    cleanCacheRange(l3, static_cast<size_t>(kSlotPages) * 8u);
    dsbSy();

    /* G12-DISP-SMMU + P0-2: Now publish L2 2 MiB block / L3 table descriptors after L3 is clean. */
    for (uint32_t b = 0u; b < kL3PerSlot; ++b) {
        const uint32_t firstPage = b * 512u;
        bool promote2M = false;
        uint64_t basePa = 0ull;
        if (firstPage + 512u <= written) {
            basePa = l3[firstPage] & 0x0000FFFFFFFFF000ull;
            if ((basePa & 0x1FFFFFull) == 0ull && basePa >= kEldenDramBase &&
                (basePa + 0x200000ull) <= kEldenDramEnd && (basePa + 0x200000ull) <= s.paLimit) {
                promote2M = true;
                for (uint32_t p = 1u; p < 512u; ++p) {
                    const uint64_t pPa = l3[firstPage + p] & 0x0000FFFFFFFFF000ull;
                    if (pPa != basePa + static_cast<uint64_t>(p) * 4096ull) {
                        promote2M = false;
                        break;
                    }
                }
            }
        }
        l2[slotL2Base + b] = promote2M
            ? s1BlockDesc(basePa, false)
            : s1TableDesc(tablePagePa(s, kL3FirstPage + slot * kL3PerSlot + b));
    }
    cleanCacheRange(&l2[slotL2Base], static_cast<size_t>(kL3PerSlot) * 8u);
    dsbSy();

    /* R3-SMMU-05: No redundant second full-bank TLBIALL here — BBM above already executed
     * tlbInvalidateAll(s) while L2==0, and ARMv8 Stage-1 SMMU does not cache invalid (0) entries. */
    if (mappedPagesOut) *mappedPagesOut = written;
    return true;
}

static __attribute__((noinline)) bool unmapSlotAndInvalidate(SmmuState &s, uint32_t slot, uint32_t prevPages) {
    (void)prevPages;
    if (!s.ready || slot >= kSlots || !s.tableCpu) return false;
    uint64_t *l2 = tablePage(s, kL2Page);
    uint64_t *l3 = slotL3(s, slot);
    const uint32_t slotL2Base = (kWindowBase >> 21) + slot * kL3PerSlot;
    /* P0-2: Strict BBM on unmap: zero L2 -> clean+dsb -> TLB invalidate -> zero L3 -> clean+dsb. */
    for (uint32_t b = 0u; b < kL3PerSlot; ++b) {
        l2[slotL2Base + b] = 0ull;
    }
    cleanCacheRange(&l2[slotL2Base], static_cast<size_t>(kL3PerSlot) * 8u);
    dsbSy();
    if (s.enabled && !tlbInvalidateAll(s)) {
        (void)restoreBankInPlace(s);
        return false;
    }
    for (uint32_t i = 0u; i < kSlotPages; ++i) {
        l3[i] = 0ull;
    }
    cleanCacheRange(l3, static_cast<size_t>(kSlotPages) * 8u);
    dsbSy();
    return true;
}

#endif // !ELDEN_DPU_SMMU_HOST_TEST

} // namespace elden_dpu_smmu
