/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenUfsCoherentSmmu.h"
#include "../EldenSmmu/BootRoute.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>

namespace {

static constexpr uint32_t kIdr0 = 0x4c017e84u; /* 132 SMRs, S1TS=1 */
static constexpr uint32_t kIdr1 = 0x60000053u; /* 83 banks, 128 global pages */
static constexpr uint32_t kIdr2 = 0x00005111u; /* IAS=36(1), OAS=36(1), UBS=36(1), PTF4K=1 */

struct SmmuModel {
    std::vector<uint32_t> regs;
    bool tlbStuck = false;
    bool globalTlbStuck = false;
    bool s2crWriteFail = false;
    bool cbarWriteFail = false;
    uint32_t locks = 0, unlocks = 0, lockDepth = 0;
    uint32_t delays = 0, delaysUnderLock = 0;

    SmmuModel() : regs(eldenufs::kUfsSmmuSize / 4u, 0u) {
        w(0x00u, 0x00230406u);
        w(0x20u, kIdr0);
        w(0x24u, kIdr1);
        w(0x28u, kIdr2);
        w(0x48u, 0u);
        const uint32_t active[7] = {
            0x80000060u, 0x80000540u, 0x80020800u, 0x80000040u,
            0x80000480u, 0x80000540u, 0x80000480u
        };
        for (uint32_t i = 0u; i < 132u; ++i) {
            w(0x800u + 4u * i, i < 7u ? active[i] : 0u);
            w(0xc00u + 4u * i, i < 7u ? i : 0x0300006eu);
        }
        for (uint32_t b = 0u; b < 83u; ++b) {
            w(0x1000u + 4u * b, b < 7u ? 0x1f000u : 0u);
            w(0x1800u + 4u * b, b < 7u ? 1u : 0u);
        }
        w(0x80000u, 0xe0u); /* Inherited CB0 bypass SCTLR */
    }

    uint32_t r(uint32_t off) const { return regs[off / 4u]; }
    void w(uint32_t off, uint32_t val) { regs[off / 4u] = val; }

    static uint32_t cbRead(void *ctx, uint32_t off) {
        return static_cast<SmmuModel *>(ctx)->r(off);
    }
    static void cbWrite(void *ctx, uint32_t off, uint32_t val) {
        auto *m = static_cast<SmmuModel *>(ctx);
        if (m->cbarWriteFail && off >= 0x1000u && off < 0x1200u) return;
        if (m->s2crWriteFail && off == 0xc00u) return;
        if (off >= 0x80000u && ((off - 0x80000u) & 0xfffu) == 0x58u) {
            m->regs[off / 4u] &= ~val; /* W1C FSR */
            return;
        }
        if (off >= 0x80000u && ((off - 0x80000u) & 0xfffu) == 0x7f0u) {
            uint32_t statusOff = (off & ~0xfffu) + 0x7f4u;
            m->regs[statusOff / 4u] = m->tlbStuck ? 1u : 0u;
            return;
        }
        if (off == 0x70u) {
            m->regs[0x74u / 4u] = m->globalTlbStuck ? 1u : 0u;
            return;
        }
        m->w(off, val);
    }
    static void cbDelay(void *ctx, uint32_t us) {
        auto *m = static_cast<SmmuModel *>(ctx);
        m->delays += us;
        if (m->lockDepth != 0u) m->delaysUnderLock++;
    }
    static void cbLock(void *ctx) {
        auto *m = static_cast<SmmuModel *>(ctx);
        m->locks++;
        m->lockDepth++;
        elden_smmu_ufs_route_write_lock();
    }
    static void cbUnlock(void *ctx) {
        auto *m = static_cast<SmmuModel *>(ctx);
        assert(m->lockDepth > 0u);
        m->lockDepth--;
        m->unlocks++;
        elden_smmu_ufs_route_write_unlock();
    }
    static int cbSetBank(void *, uint32_t bank, uint32_t cbar, uint32_t cba2r) {
        return elden_smmu_ufs_route_set_bank(bank, cbar, cba2r);
    }
    static int cbSetSlot(void *, uint32_t slot, uint32_t smr, uint32_t s2cr) {
        return elden_smmu_ufs_route_set_slot(slot, smr, s2cr);
    }

    eldenufs::UfsCoherentSmmuIo io() {
        return {this, cbRead, cbWrite, cbDelay, cbLock, cbUnlock, cbSetBank, cbSetSlot};
    }
};

} /* namespace */

int main() {
    /* 1. Verify dual-level 8 KiB identity table layout */
    uint64_t pt[1024] = {};
    const uint64_t ptPhys = 0x8c8000000ULL;
    assert(!eldenufs::eldenUfsBuildIdentityTable(nullptr, ptPhys));
    assert(!eldenufs::eldenUfsBuildIdentityTable(pt, ptPhys + 0x80ULL));
    assert(eldenufs::eldenUfsBuildIdentityTable(pt, ptPhys));
    assert(pt[0] == ((ptPhys + 4096ULL) | 3ULL));
    assert(pt[1] == ((1ULL << 30) | 0x741ULL));
    assert(pt[511] == ((511ULL << 30) | 0x741ULL));
    assert(pt[512] == (0ULL | 0x741ULL));
    assert(pt[512 + 35] == ((35ULL << 30) | 0x741ULL));

    /* Seal BootRoute so elden_smmu_boot_route_expected is testable */
    assert(elden_smmu_boot_route_seal() == 0);

    /* 2. Normal upgrade selects bank 63, ASID 63, preserves CB0, updates BootRoute */
    {
        SmmuModel m;
        eldenufs::UfsCoherentSmmuResult res = {};
        assert(eldenufs::eldenUfsProgramCoherentSmmu(m.io(), ptPhys, &res) == 0);
        assert(res.active && res.slot == 0u && res.bank == 63u && res.asid == 63u);
        assert(res.cbar == 0x0001f300u && res.cba2r == 1u && res.sctlr == 0x67u);
        assert(m.r(0x800u) == 0x80000060u && m.r(0xc00u) == 63u);
        assert(m.r(0x80000u) == 0xe0u); /* CB0 untouched */
        const uint32_t cb63 = (128u + 63u) * 4096u;
        assert(m.r(cb63 + 0x00u) == 0x67u);
        assert(m.r(cb63 + 0x10u) == (1u | (7u << 15))); /* OAS=1(36b), SEP=7, AS=0 */
        assert(m.r(cb63 + 0x20u) == static_cast<uint32_t>(ptPhys));
        assert(m.r(cb63 + 0x24u) == (0x8u | (63u << 16)));
        assert(m.r(cb63 + 0x2cu) == (63u << 16));
        assert(m.r(cb63 + 0x30u) == (28u | (1u << 8) | (1u << 10) | (3u << 12) | (1u << 23)));
        assert(m.r(cb63 + 0x38u) == 0x0444ffu);
        assert(m.locks == 2u && m.unlocks == 2u && m.lockDepth == 0u && m.delaysUnderLock == 0u);

        uint32_t exp = 0u;
        assert(elden_smmu_boot_route_expected(0xc00u, 0u, &exp) == 0 && exp == 63u);
        assert(elden_smmu_boot_route_expected(0x1000u + 4u * 63u, 0u, &exp) == 0 && exp == 0x0001f300u);
        assert(elden_smmu_boot_route_expected(0x1800u + 4u * 63u, 0u, &exp) == 0 && exp == 1u);

        /* Clean BootRoute dynamic state for next scenario */
        assert(elden_smmu_ufs_route_set_slot(0u, 0x80000060u, 0u) == 0);
        assert(elden_smmu_ufs_route_set_bank(63u, 0u, 0u) == 0);
    }

    /* 3. ASID collision on bank 63 + active bank 62 -> falls back cleanly to bank 61 */
    {
        SmmuModel m;
        /* Bank 10 active Stage-1 holding ASID 63 */
        const uint32_t cb10 = (128u + 10u) * 4096u;
        m.w(0x1000u + 4u * 10u, 0x0001f300u);
        m.w(0x1800u + 4u * 10u, 1u);
        m.w(cb10 + 0x24u, 63u << 16);
        m.w(cb10 + 0x00u, 0x67u);
        /* Bank 62 already active */
        m.w((128u + 62u) * 4096u, 0x67u);

        eldenufs::UfsCoherentSmmuResult res = {};
        assert(eldenufs::eldenUfsProgramCoherentSmmu(m.io(), ptPhys, &res) == 0);
        assert(res.active && res.bank == 61u && res.asid == 61u);
        assert(m.r(0xc00u) == 61u && m.r(0x80000u) == 0xe0u);
        assert(elden_smmu_ufs_route_set_slot(0u, 0x80000060u, 0u) == 0);
        assert(elden_smmu_ufs_route_set_bank(61u, 0u, 0u) == 0);
    }

    /* 4. Pre-attach failure (CBAR readback) rolls back cleanly, CB0 & S2CR[0] intact */
    {
        SmmuModel m;
        m.cbarWriteFail = true;
        eldenufs::UfsCoherentSmmuResult res = {};
        assert(eldenufs::eldenUfsProgramCoherentSmmu(m.io(), ptPhys, &res) == -71);
        assert(!res.active);
        assert(m.r(0xc00u) == 0u && m.r(0x80000u) == 0xe0u);
        assert(m.r((128u + 63u) * 4096u) == 0u);
        assert(m.r(0x1000u + 4u * 63u) == 0u && m.r(0x1800u + 4u * 63u) == 0u);
        assert(m.locks == 1u && m.unlocks == 1u && m.lockDepth == 0u && m.delaysUnderLock == 0u);
        uint32_t exp = 99u;
        assert(elden_smmu_boot_route_expected(0xc00u, 0u, &exp) == 0 && exp == 0u);
    }

    /* 5. Global TLB sync timeout rolls back S2CR[0] -> 0 and bank -> disabled */
    {
        SmmuModel m;
        m.globalTlbStuck = true;
        eldenufs::UfsCoherentSmmuResult res = {};
        assert(eldenufs::eldenUfsProgramCoherentSmmu(m.io(), ptPhys, &res) == -110);
        assert(!res.active);
        assert(m.r(0xc00u) == 0u && m.r(0x80000u) == 0xe0u);
        assert(m.r((128u + 63u) * 4096u) == 0u);
        assert(m.r(0x1000u + 4u * 63u) == 0u && m.r(0x1800u + 4u * 63u) == 0u);
        assert(m.locks == 3u && m.unlocks == 3u && m.lockDepth == 0u && m.delaysUnderLock == 0u);
        assert(m.delays == eldenufs::kUfsTlbTimeoutUs);
    }

    /* 6. Context TLB sync timeout unlocks around delay and rolls back cleanly */
    {
        SmmuModel m;
        m.tlbStuck = true;
        eldenufs::UfsCoherentSmmuResult res = {};
        assert(eldenufs::eldenUfsProgramCoherentSmmu(m.io(), ptPhys, &res) == -110);
        assert(!res.active);
        assert(m.r(0xc00u) == 0u && m.r(0x80000u) == 0xe0u);
        assert(m.r((128u + 63u) * 4096u) == 0u);
        assert(m.r(0x1000u + 4u * 63u) == 0u && m.r(0x1800u + 4u * 63u) == 0u);
        assert(m.locks == 2u && m.unlocks == 2u && m.lockDepth == 0u && m.delaysUnderLock == 0u);
        assert(m.delays == eldenufs::kUfsTlbTimeoutUs);
    }

    printf("TestUfsCoherentSmmu PASS (6 scenarios: 8KiB L0/L1 PT, bank63+BootRoute, ASID fallback, CBAR rollback, global+ctx TLB unlock+rollback)\n");
    return 0;
}
