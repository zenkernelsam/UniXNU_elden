/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * G13A-UFS-COEX: SM8750 UFS 4.1 (SID 0x60, ABL slot 0) Stage-1 HW-coherent
 * identity SMMU upgrade (8 KiB dual-level L0/L1 Normal WB-RWA ISH page tables,
 * unique 8-bit ASID = bank in [60..63], CBAR = 0x0001f300, CBA2R = 1,
 * SCTLR = 0x67). Preserves inherited bypass CB0 untouched and coordinates with
 * BootRoute.c dynamic UFS route hooks under the shared atomic rwlock.
 *
 * Donor hardware register semantics verified against:
 *   onepluspad-2pro-macos/drivers/soc/ufs/{SmmuTakeover.h,NativeUfs.cpp}
 */
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace eldenufs {

static constexpr uint32_t kUfsSmmuSize = 0x100000u;
static constexpr uint16_t kUfsStreamId = 0x0060u;
static constexpr uint32_t kUfsSlot = 0u;
static constexpr uint32_t kUfsSmrExact = 0x80000000u | kUfsStreamId;
static constexpr uint32_t kUfsBankMin = 60u;
static constexpr uint32_t kUfsBankMax = 63u;
static constexpr uint32_t kUfsCbarCoherent = (1u << 16) | (0xfu << 12) | (3u << 8); /* 0x0001f300 */
static constexpr uint32_t kUfsCba2rVa64 = 1u;
static constexpr uint32_t kUfsSctlrEnable = 0x67u; /* M | TRE | AFE | CFRE | CFIE */
static constexpr uint32_t kUfsMair0 = 0x0444ffu;   /* attr0=WB-RWA, attr1=NC, attr2=Device */
static constexpr uint64_t kUfsBlockDesc = 0x741ULL;/* Valid|Block, AttrIndx=0, AP=01, SH=ISH(3), AF=1 */
static constexpr size_t   kUfsTableBytes = 8192u;  /* 2 x 4 KiB pages: L0 + L1 */
static constexpr uint32_t kUfsTlbTimeoutUs = 100000u;

struct UfsCoherentSmmuIo {
    void *ctx;
    uint32_t (*read32)(void *ctx, uint32_t off);
    void (*write32)(void *ctx, uint32_t off, uint32_t val);
    void (*delay_us)(void *ctx, uint32_t us);
    void (*route_write_lock)(void *ctx);
    void (*route_write_unlock)(void *ctx);
    int (*route_set_bank)(void *ctx, uint32_t bank, uint32_t cbar, uint32_t cba2r);
    int (*route_set_slot)(void *ctx, uint32_t slot, uint32_t smr, uint32_t s2cr);
};

struct UfsCoherentSmmuResult {
    bool active;
    uint32_t slot;
    uint32_t bank;
    uint32_t asid;
    uint32_t pages;
    uint32_t cbar;
    uint32_t cba2r;
    uint32_t sctlr;
    uint32_t smr;
    uint32_t s2cr;
    const char *error;
};

static inline uint32_t ufsSmmuAddrBits(uint32_t code)
{
    switch (code & 15u) {
        case 0u: return 32u;
        case 1u: return 36u;
        case 2u: return 40u;
        case 3u: return 42u;
        case 4u: return 44u;
        case 5u: return 48u;
        default: return 0u;
    }
}

static inline uint32_t ufsSmmuTtbr0Hi(uint64_t tablePhys, uint32_t asid)
{
    return (static_cast<uint32_t>(tablePhys >> 32) & 0xffffu) | ((asid & 0xffu) << 16);
}

static inline uint32_t ufsSmmuTtbr1Hi(uint32_t asid)
{
    return (asid & 0xffu) << 16;
}

/* Build SM8750 8 KiB dual-level 1 GiB identity table.
 * On SM8750 apps_smmu with 36-bit IAS, a single L1 page faults at PLVL=0.
 * Page 0[0] = L0 table pointer to Page 1 (0..512 GiB); Page 0[1..511] = 1 GiB
 * blocks; Page 1[0..511] = 512 x 1 GiB WB-RWA ISH blocks. Caller must clean
 * 8192 bytes to PoC before enabling SCTLR.M. */
static inline bool eldenUfsBuildIdentityTable(uint64_t *entries, uint64_t tablePhys)
{
    if (!entries || !tablePhys || (tablePhys & 0xfffULL) != 0ULL) return false;
    if (tablePhys + kUfsTableBytes > (1ULL << 48)) return false;
    entries[0] = (tablePhys + 4096ULL) | 3ULL;
    for (uint32_t i = 1u; i < 512u; ++i) {
        entries[i] = (static_cast<uint64_t>(i) << 30) | kUfsBlockDesc;
    }
    for (uint32_t i = 0u; i < 512u; ++i) {
        entries[512u + i] = (static_cast<uint64_t>(i) << 30) | kUfsBlockDesc;
    }
    return true;
}

static inline bool eldenUfsAsidInUse(const UfsCoherentSmmuIo &io, uint32_t pages,
                                     uint32_t banks, uint32_t skipBank, uint32_t asid)
{
    for (uint32_t b = 0u; b < banks; ++b) {
        if (b == skipBank) continue;
        const uint32_t cb = (pages + b) * 4096u;
        const uint32_t sctlr = io.read32(io.ctx, cb + 0x00u);
        if ((sctlr & 1u) == 0u) continue;
        const uint32_t cbar = io.read32(io.ctx, 0x1000u + 4u * b);
        if (((cbar >> 16) & 3u) != 1u) continue; /* not Stage 1 */
        const uint32_t cba2r = io.read32(io.ctx, 0x1800u + 4u * b);
        if (cba2r & 1u) {
            const uint32_t tcr2 = io.read32(io.ctx, cb + 0x10u);
            const uint32_t mask = (tcr2 & (1u << 4)) ? 0xffffu : 0xffu;
            const uint32_t a0 = (io.read32(io.ctx, cb + 0x24u) >> 16) & mask;
            const uint32_t a1 = (io.read32(io.ctx, cb + 0x2cu) >> 16) & mask;
            if (a0 == asid || a1 == asid || (a0 & 0xffu) == asid || (a1 & 0xffu) == asid) {
                return true;
            }
        } else {
            const uint32_t cid = io.read32(io.ctx, cb + 0x34u) & 0xffu;
            if (cid == asid) return true;
        }
    }
    return false;
}

static inline bool eldenUfsWaitClear(const UfsCoherentSmmuIo &io, uint32_t off,
                                     uint32_t bitMask, uint32_t timeoutUs)
{
    for (uint32_t elapsed = 0u; elapsed < timeoutUs; ++elapsed) {
        if ((io.read32(io.ctx, off) & bitMask) == 0u) return true;
        if (io.delay_us) io.delay_us(io.ctx, 1u);
    }
    return (io.read32(io.ctx, off) & bitMask) == 0u;
}

/* Upgrade UFS SID 0x60 (ABL slot 0 currently pointing to CB0) to an exclusive
 * Stage-1 HW-coherent context bank in [60..63] with unique 8-bit ASID = bank.
 * Caller MUST quiesce the UFS queue before calling and clean the 8 KiB page
 * table at tablePhys to PoC before calling. On any failure, rolls back cleanly
 * leaving CB0 and S2CR[0] = 0 intact (active = false). */
static inline int eldenUfsProgramCoherentSmmu(const UfsCoherentSmmuIo &io,
                                              uint64_t tablePhys,
                                              UfsCoherentSmmuResult *out)
{
    UfsCoherentSmmuResult res = {};
    res.slot = kUfsSlot;
    if (out) *out = res;

    if (!io.read32 || !io.write32 || !tablePhys || (tablePhys & 0xfffULL) != 0ULL) {
        res.error = "invalid arguments";
        if (out) *out = res;
        return -22;
    }

    const uint32_t idr0 = io.read32(io.ctx, 0x20u);
    const uint32_t idr1 = io.read32(io.ctx, 0x24u);
    const uint32_t idr2 = io.read32(io.ctx, 0x28u);
    if ((idr0 & (1u << 30)) == 0u || (idr2 & (1u << 12)) == 0u) {
        res.error = "SMMU AArch64 4K stage-1 unsupported";
        if (out) *out = res;
        return -95;
    }
    const uint32_t ias = ufsSmmuAddrBits(idr2 & 15u);
    const uint32_t oas = ufsSmmuAddrBits((idr2 >> 4) & 15u);
    const uint32_t ubs = ufsSmmuAddrBits((idr2 >> 8) & 15u);
    if (ias < 32u || ias > 39u || oas < 32u || ubs < 32u) {
        res.error = "SMMU address width incompatible with identity map";
        if (out) *out = res;
        return -95;
    }
    if (tablePhys + kUfsTableBytes > (1ULL << oas)) {
        res.error = "page table physical address exceeds OAS";
        if (out) *out = res;
        return -22;
    }

    uint32_t count = idr0 & 0xffu;
    if (count > 128u) count = 128u;
    const uint32_t banks = idr1 & 0xffu;
    const uint32_t pages = 1u << (((idr1 >> 28) & 7u) + 1u);
    if ((idr1 >> 31) != 0u || count == 0u || pages > 128u ||
        banks <= kUfsBankMax || banks > 128u || (pages + banks) * 4096u > kUfsSmmuSize) {
        res.error = "unsupported SMMU geometry";
        if (out) *out = res;
        return -95;
    }
    res.pages = pages;

    /* Verify global fault register clean and slot 0 is exact ABL UFS -> CB0. */
    if (io.read32(io.ctx, 0x48u) != 0u) {
        res.error = "global SMMU fault active";
        if (out) *out = res;
        return -5;
    }
    const uint32_t slot0Smr = io.read32(io.ctx, 0x800u + 4u * kUfsSlot);
    const uint32_t slot0S2cr = io.read32(io.ctx, 0xc00u + 4u * kUfsSlot);
    if (slot0Smr != kUfsSmrExact || slot0S2cr != 0u) {
        res.error = "slot 0 is not ABL SID60->CB0";
        res.smr = slot0Smr;
        res.s2cr = slot0S2cr;
        if (out) *out = res;
        return -16;
    }
    /* Ensure no other SMR aliases SID 0x60. */
    for (uint32_t i = 1u; i < count; ++i) {
        const uint32_t smr = io.read32(io.ctx, 0x800u + 4u * i);
        if ((smr & 0x80000000u) == 0u) continue;
        const uint32_t mask = (smr >> 16) & 0x7fffu;
        if ((((smr ^ kUfsStreamId) & 0xffffu) & ~mask) == 0u) {
            res.error = "duplicate SID 0x60 mapping";
            res.smr = smr;
            if (out) *out = res;
            return -16;
        }
    }

    /* Probe candidate banks top-down in [63..60]. */
    for (uint32_t bank = kUfsBankMax; bank >= kUfsBankMin; --bank) {
        bool bankClaimed = false;
        for (uint32_t i = 0u; i < count; ++i) {
            const uint32_t smr = io.read32(io.ctx, 0x800u + 4u * i);
            if ((smr & 0x80000000u) == 0u) continue;
            const uint32_t s2cr = io.read32(io.ctx, 0xc00u + 4u * i);
            if (((s2cr >> 16) & 3u) == 0u && (s2cr & 0xffu) == bank) {
                bankClaimed = true;
                break;
            }
        }
        if (bankClaimed) continue;

        const uint32_t cb = (pages + bank) * 4096u;
        const uint32_t origSctlr = io.read32(io.ctx, cb + 0x00u);
        if ((origSctlr & 1u) != 0u) continue;
        if (eldenUfsAsidInUse(io, pages, banks, bank, bank)) continue;

        const uint32_t origCbar = io.read32(io.ctx, 0x1000u + 4u * bank);
        const uint32_t origCba2r = io.read32(io.ctx, 0x1800u + 4u * bank);

        if (io.route_write_lock) io.route_write_lock(io.ctx);

        if (io.route_set_bank) {
            const int brc = io.route_set_bank(io.ctx, bank, kUfsCbarCoherent, kUfsCba2rVa64);
            if (brc != 0) {
                if (io.route_write_unlock) io.route_write_unlock(io.ctx);
                if (brc == -16) continue; /* owned by boot/peer, try lower bank */
                res.error = "BootRoute bank registration rejected";
                if (out) *out = res;
                return brc;
            }
        }

        auto rollbackBank = [&]() {
            io.write32(io.ctx, cb + 0x00u, 0u);
            io.write32(io.ctx, 0x1000u + 4u * bank, origCbar);
            io.write32(io.ctx, 0x1800u + 4u * bank, origCba2r);
            if (io.route_set_bank) (void)io.route_set_bank(io.ctx, bank, 0u, 0u);
        };

        /* 1. Prepare disabled Stage-1 VA64 coherent CBAR on candidate bank. */
        io.write32(io.ctx, cb + 0x00u, 0u);
        if (io.read32(io.ctx, cb + 0x00u) != 0u) {
            rollbackBank();
            if (io.route_write_unlock) io.route_write_unlock(io.ctx);
            res.error = "SCTLR disable readback mismatch";
            if (out) *out = res;
            return -71;
        }
        io.write32(io.ctx, 0x1800u + 4u * bank, kUfsCba2rVa64);
        io.write32(io.ctx, 0x1000u + 4u * bank, kUfsCbarCoherent);
        const uint32_t gotCba2r = io.read32(io.ctx, 0x1800u + 4u * bank);
        const uint32_t gotCbar = io.read32(io.ctx, 0x1000u + 4u * bank);
        if (gotCba2r != kUfsCba2rVa64 || gotCbar != kUfsCbarCoherent) {
            rollbackBank();
            if (io.route_write_unlock) io.route_write_unlock(io.ctx);
            res.error = "CBAR/CBA2R readback mismatch";
            if (out) *out = res;
            return -71;
        }

        /* 2. Program AArch64 Stage-1 translation registers (8-bit ASID = bank). */
        const uint32_t tcr2 = ((idr2 >> 4) & 7u) | (7u << 15); /* PASize=OAS, SEP=7, AS=0 */
        const uint32_t ttbr0Lo = static_cast<uint32_t>(tablePhys);
        const uint32_t ttbr0Hi = ufsSmmuTtbr0Hi(tablePhys, bank);
        const uint32_t ttbr1Hi = ufsSmmuTtbr1Hi(bank);
        const uint32_t tcr = (64u - ias) | (1u << 8) | (1u << 10) | (3u << 12) | (1u << 23);

        io.write32(io.ctx, cb + 0x10u, tcr2);
        io.write32(io.ctx, cb + 0x20u, ttbr0Lo);
        io.write32(io.ctx, cb + 0x24u, ttbr0Hi);
        io.write32(io.ctx, cb + 0x28u, 0u);
        io.write32(io.ctx, cb + 0x2cu, ttbr1Hi);
        io.write32(io.ctx, cb + 0x30u, tcr);
        io.write32(io.ctx, cb + 0x34u, 0u);
        io.write32(io.ctx, cb + 0x38u, kUfsMair0);
        io.write32(io.ctx, cb + 0x3cu, 0u);
        const uint32_t staleFsr = io.read32(io.ctx, cb + 0x58u);
        if (staleFsr) io.write32(io.ctx, cb + 0x58u, staleFsr);

        io.write32(io.ctx, cb + 0x618u, ~0u); /* TLBIALL */
        io.write32(io.ctx, cb + 0x7f0u, ~0u); /* TLBSYNC (non-zero for QCOM) */
        /* R8-LOCK-02: release route_write_lock around bounded 100ms TLB poll.
         * Bank is already registered in BootRoute and S2CR[0] still targets CB0. */
        if (io.route_write_unlock) io.route_write_unlock(io.ctx);
        const bool cbTlbOk = eldenUfsWaitClear(io, cb + 0x7f4u, 1u, kUfsTlbTimeoutUs);
        if (io.route_write_lock) io.route_write_lock(io.ctx);
        if (!cbTlbOk) {
            rollbackBank();
            if (io.route_write_unlock) io.route_write_unlock(io.ctx);
            res.error = "context TLB sync timeout";
            if (out) *out = res;
            return -110;
        }

        /* 3. Enable Stage-1 bank and verify full readback BEFORE touching S2CR[0]. */
        io.write32(io.ctx, cb + 0x00u, kUfsSctlrEnable);
        const uint32_t gotSctlr = io.read32(io.ctx, cb + 0x00u);
        if (gotSctlr != kUfsSctlrEnable ||
            io.read32(io.ctx, cb + 0x30u) != tcr ||
            io.read32(io.ctx, cb + 0x20u) != ttbr0Lo ||
            io.read32(io.ctx, cb + 0x24u) != ttbr0Hi ||
            io.read32(io.ctx, cb + 0x2cu) != ttbr1Hi) {
            rollbackBank();
            if (io.route_write_unlock) io.route_write_unlock(io.ctx);
            res.error = "enabled context readback mismatch";
            if (out) *out = res;
            return -71;
        }

        /* 4. Register slot 0 -> bank in BootRoute, then retarget S2CR[0]. */
        if (io.route_set_slot) {
            const int src = io.route_set_slot(io.ctx, kUfsSlot, kUfsSmrExact, bank);
            if (src != 0) {
                rollbackBank();
                if (io.route_write_unlock) io.route_write_unlock(io.ctx);
                res.error = "BootRoute slot registration rejected";
                if (out) *out = res;
                return src;
            }
        }

        io.write32(io.ctx, 0xc00u + 4u * kUfsSlot, bank);
        const uint32_t gotSmr = io.read32(io.ctx, 0x800u + 4u * kUfsSlot);
        const uint32_t gotS2cr = io.read32(io.ctx, 0xc00u + 4u * kUfsSlot);
        if (gotSmr != kUfsSmrExact || gotS2cr != bank) {
            io.write32(io.ctx, 0xc00u + 4u * kUfsSlot, 0u);
            if (io.route_set_slot) (void)io.route_set_slot(io.ctx, kUfsSlot, kUfsSmrExact, 0u);
            rollbackBank();
            if (io.route_write_unlock) io.route_write_unlock(io.ctx);
            res.error = "S2CR[0] retarget readback mismatch";
            if (out) *out = res;
            return -71;
        }

        /* 5. Complete global non-secure TLB invalidation + sync outside write lock. */
        io.write32(io.ctx, 0x68u, ~0u); /* TLBIALLNSNH */
        io.write32(io.ctx, 0x70u, ~0u); /* sTLBGSYNC */
        if (io.route_write_unlock) io.route_write_unlock(io.ctx);
        if (!eldenUfsWaitClear(io, 0x74u, 1u, kUfsTlbTimeoutUs)) {
            if (io.route_write_lock) io.route_write_lock(io.ctx);
            io.write32(io.ctx, 0xc00u + 4u * kUfsSlot, 0u);
            if (io.route_set_slot) (void)io.route_set_slot(io.ctx, kUfsSlot, kUfsSmrExact, 0u);
            rollbackBank();
            if (io.route_write_unlock) io.route_write_unlock(io.ctx);
            res.error = "global TLB sync timeout";
            if (out) *out = res;
            return -110;
        }

        res.active = true;
        res.slot = kUfsSlot;
        res.bank = bank;
        res.asid = bank;
        res.cbar = gotCbar;
        res.cba2r = gotCba2r;
        res.sctlr = gotSctlr;
        res.smr = gotSmr;
        res.s2cr = gotS2cr;
        res.error = nullptr;
        if (out) *out = res;
        return 0;
    }

    res.error = "no free UFS coherent bank in [60..63]";
    if (out) *out = res;
    return -28;
}

/* Roll back an active Stage-1 UFS coherent bank to inherited CB0 bypass
 * (e.g. if ShengUfs@e4bff38 snoop verification detects a non-snooping boot).
 * Caller MUST ensure no UFS DMA is in flight on SID 0x60. */
static inline void eldenUfsRollbackCoherentSmmu(const UfsCoherentSmmuIo &io,
                                                uint32_t pages,
                                                uint32_t bank)
{
    if (!io.read32 || !io.write32 || bank < kUfsBankMin || bank > kUfsBankMax) return;
    const uint32_t cb = (pages + bank) * 4096u;
    if (io.route_write_lock) io.route_write_lock(io.ctx);
    io.write32(io.ctx, 0xc00u + 4u * kUfsSlot, 0u);
    if (io.route_set_slot) (void)io.route_set_slot(io.ctx, kUfsSlot, kUfsSmrExact, 0u);
    io.write32(io.ctx, cb + 0x00u, 0u);
    io.write32(io.ctx, 0x1000u + 4u * bank, 0u);
    io.write32(io.ctx, 0x1800u + 4u * bank, 0u);
    if (io.route_set_bank) (void)io.route_set_bank(io.ctx, bank, 0u, 0u);
    io.write32(io.ctx, 0x68u, ~0u); /* TLBIALLNSNH */
    io.write32(io.ctx, 0x70u, ~0u); /* sTLBGSYNC */
    if (io.route_write_unlock) io.route_write_unlock(io.ctx);
    (void)eldenUfsWaitClear(io, 0x74u, 1u, kUfsTlbTimeoutUs);
}

} /* namespace eldenufs */
