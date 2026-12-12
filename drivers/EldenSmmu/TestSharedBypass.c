/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Shared.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#define CHECK(x) do { checks++; if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); abort(); } } while (0)

static unsigned checks;
static uint32_t g_regs[0x2000 / 4];
static uint32_t g_cb_sctlr[83], g_cb_fsr[83], g_cb_cbar[83], g_cb_cba2r[83], g_cb_tcr[83], g_cb_tcr2[83], g_cb_mair0[83], g_cb_mair1[83], g_cb_tlbsync[83];
static uint64_t g_cb_ttbr0[83], g_cb_ttbr1[83];
static unsigned g_program_calls;
static uint32_t g_fault_s2cr_slot_mask; /* bit (slot-14) set => firmware substitutes FAULT 0x000200ff */

static void reset_hw(void) {
    memset(g_regs, 0, sizeof(g_regs));
    memset(g_cb_sctlr, 0, sizeof(g_cb_sctlr));
    memset(g_cb_fsr, 0, sizeof(g_cb_fsr));
    memset(g_cb_cbar, 0, sizeof(g_cb_cbar));
    memset(g_cb_cba2r, 0, sizeof(g_cb_cba2r));
    memset(g_cb_tcr, 0, sizeof(g_cb_tcr));
    memset(g_cb_tcr2, 0, sizeof(g_cb_tcr2));
    memset(g_cb_mair0, 0, sizeof(g_cb_mair0));
    memset(g_cb_mair1, 0, sizeof(g_cb_mair1));
    memset(g_cb_tlbsync, 0, sizeof(g_cb_tlbsync));
    memset(g_cb_ttbr0, 0, sizeof(g_cb_ttbr0));
    memset(g_cb_ttbr1, 0, sizeof(g_cb_ttbr1));
    g_program_calls = 0;
    g_regs[0] = 0x230406u;
    g_regs[0x20 / 4] = 0x4c017e84u;
    g_regs[0x24 / 4] = 0x60000053u;
    g_regs[0x28 / 4] = 0x5111u;
    g_cb_sctlr[0] = 0xe0u;
    const uint32_t active[] = {0x80000060u, 0x80000540u, 0x80020800u, 0x80000040u, 0x80000480u, 0x80000540u, 0x80000480u};
    for (unsigned i = 0; i < 132; i++) {
        g_regs[(0x800 + 4 * i) / 4] = i < 7 ? active[i] : 0u;
        g_regs[(0xc00 + 4 * i) / 4] = i < 7 ? i : 0x0300006eu;
    }
    for (unsigned i = 0; i < 83; i++) {
        g_regs[(0x1000 + 4 * i) / 4] = i < 7 ? 0x1f000u : 0u;
        g_regs[(0x1800 + 4 * i) / 4] = i < 7 ? 1u : 0u;
        g_cb_cbar[i] = g_regs[(0x1000 + 4 * i) / 4];
        g_cb_cba2r[i] = g_regs[(0x1800 + 4 * i) / 4];
    }
}

static int mock_admit(void *c, uint64_t o, uint64_t e, int cleanup) { (void)c; (void)o; (void)e; (void)cleanup; return 0; }
static int mock_early(void *c, uint64_t o, uint64_t e) { (void)c; (void)o; (void)e; return 0; }
static int mock_quiesced(void *c, uint64_t o, uint64_t e, unsigned g) { (void)c; (void)o; (void)e; (void)g; return 0; }
static int mock_memory(void *c, uint64_t o, uint64_t e, unsigned g, const EldenSmmuSharedMemory *m, int cleanup) { (void)c; (void)o; (void)e; (void)g; (void)m; (void)cleanup; return 0; }
static int mock_irq(void *c, uint64_t o, uint64_t e, unsigned g, uint32_t b, int action) { (void)c; (void)o; (void)e; (void)g; (void)b; (void)action; return 0; }
static int mock_peer_route(void *c, uint64_t o, uint64_t e, uint32_t off, uint32_t base, uint32_t *exp) { (void)c; (void)o; (void)e; (void)off; *exp = base; return 0; }
static uint64_t mock_now(void *c) { (void)c; return 1000; }
static int mock_bank(void *c, uint64_t o, uint64_t e, unsigned g, const EldenSmmuSharedLease *l, int cleanup) { (void)c; (void)o; (void)e; (void)g; (void)l; (void)cleanup; return 0; }

static int mock_rd32(void *c, size_t off, uint32_t *out) {
    (void)c;
    if (off < 0x2000) { *out = g_regs[off / 4]; return 0; }
    if (off >= 0x80000 && off < 0x80000 + 83 * 4096) {
        unsigned b = (unsigned)((off - 0x80000) / 4096), r = (unsigned)(off & 4095);
        if (r == 0) *out = g_cb_sctlr[b];
        else if (r == 0x58) *out = g_cb_fsr[b];
        else if (r == 0x24) *out = (uint32_t)(g_cb_ttbr0[b] >> 32);
        else if (r == 0x2c) *out = (uint32_t)(g_cb_ttbr1[b] >> 32);
        else *out = 0;
        return 0;
    }
    return -22;
}
static int mock_rd64(void *c, size_t off, uint64_t *out) {
    (void)c;
    unsigned b = (unsigned)((off - 0x80000) / 4096), r = (unsigned)(off & 4095);
    *out = (r == 0x20) ? g_cb_ttbr0[b] : g_cb_ttbr1[b];
    return 0;
}
static int mock_wr32(void *c, size_t off, uint32_t val) {
    (void)c;
    CHECK(off != 0x1000 && off != 0x1800 && off != 0x80000); /* Never touch CB0! */
    if (off < 0x2000) {
        if (off >= 0xc00 + 4 * 14 && off < 0xc00 + 4 * 18) {
            unsigned idx = (unsigned)((off - (0xc00 + 4 * 14)) / 4);
            if ((g_fault_s2cr_slot_mask & (1u << idx)) && val != 0x0300006eu) {
                g_regs[off / 4] = 0x000200ffu; /* Simulate QCOM TZ FAULT substitution */
                return 0;
            }
        }
        g_regs[off / 4] = val; return 0;
    }
    unsigned b = (unsigned)((off - 0x80000) / 4096), r = (unsigned)(off & 4095);
    CHECK(b >= 7);
    if (r == 0) g_cb_sctlr[b] = val;
    else if (r == 0x58) g_cb_fsr[b] = val;
    return 0;
}
static int mock_wr64(void *c, size_t off, uint64_t val) {
    (void)c;
    unsigned b = (unsigned)((off - 0x80000) / 4096), r = (unsigned)(off & 4095);
    CHECK(b >= 7);
    if (r == 0x20) g_cb_ttbr0[b] = val;
    else if (r == 0x28) g_cb_ttbr1[b] = val;
    return 0;
}
static int mock_barrier(void *c) { (void)c; return 0; }
static int mock_read_desc(void *c, uint64_t pa, uint64_t *out) { (void)c; (void)pa; *out = 0; return 0; }

/* Stubs for upstream/EldenWifiSmmu4K* so we test Shared.c bypass logic cleanly */
EldenWifiSmmu4KStatus EldenWifiSmmu4KAuditDeclaredContext(const EldenWifiSmmu4KContextConfig *cfg, const EldenWifiSmmu4KAuditConfig *audit, EldenWifiSmmu4KAuditResult *out) {
    (void)cfg; (void)audit; memset(out, 0, sizeof(*out)); out->complete = 1; return (EldenWifiSmmu4KStatus)0;
}
EldenWifiSmmu4KStatus EldenWifiSmmu4KProgramDisabledContext(const EldenWifiSmmu4KIo *io, unsigned bank, const EldenWifiSmmu4KContextConfig *cfg, unsigned tries, EldenWifiSmmu4KProgramResult *out) {
    (void)tries;
    CHECK(bank >= 7 && bank < 83);
    g_program_calls++;
    CHECK(io->write32(io->cookie, 0x1000 + 4 * bank, 0x1f300u) == 0);
    CHECK(io->write32(io->cookie, 0x1800 + 4 * bank, 1u) == 0);
    CHECK(io->write64(io->cookie, 0x80000 + 4096 * bank + 0x20, ((uint64_t)cfg->asid << 48)) == 0);
    CHECK(io->write64(io->cookie, 0x80000 + 4096 * bank + 0x28, ((uint64_t)cfg->asid << 48)) == 0);
    CHECK(io->write32(io->cookie, 0x80000 + 4096 * bank, 0xe0u) == 0);
    memset(out, 0, sizeof(*out));
    out->readback.sctlr = 0xe0u;
    out->readback_valid = 1;
    return (EldenWifiSmmu4KStatus)0;
}
EldenWifiSmmu4KStatus EldenWifiSmmu4KObserveAuditedContext(const EldenWifiSmmu4KIo *io, unsigned bank, const EldenWifiSmmu4KContextConfig *cfg, const EldenWifiSmmu4KAuditConfig *audit, EldenWifiSmmu4KAuditResult *out) {
    (void)io; (void)cfg; (void)audit; CHECK(bank >= 7); memset(out, 0, sizeof(*out)); out->complete = 1; return (EldenWifiSmmu4KStatus)0;
}
EldenWifiSmmu4KStatus EldenWifiSmmu4KObserveOwnedContext(const EldenWifiSmmu4KIo *io, unsigned bank, const EldenWifiSmmu4KContextConfig *cfg, EldenWifiSmmu4KProgramResult *out) {
    (void)io; (void)cfg; (void)out; CHECK(bank >= 7); return (EldenWifiSmmu4KStatus)0;
}
EldenWifiSmmu4KStatus EldenWifiSmmu4KDisableOwnedContext(const EldenWifiSmmu4KIo *io, unsigned bank, const EldenWifiSmmu4KContextConfig *cfg, unsigned tries, EldenWifiSmmu4KProgramResult *out) {
    (void)io; (void)cfg; (void)tries; CHECK(bank >= 7); out->disabled_verified = 1; out->tlb_synchronized = 1; return (EldenWifiSmmu4KStatus)0;
}

static void run_case(uint32_t fault_mask, unsigned exp_routes, unsigned exp_ok, uint32_t exp_fail_mask, int exp_adsp_err) {
    g_fault_s2cr_slot_mask = fault_mask;
    reset_hw();
    static EldenSmmuShared storage;
    memset(&storage, 0, sizeof(storage));
    int ctx = 1;
    EldenSmmuSharedConfig cfg = {
        .owner = 0x1234ULL, .epoch = 1ULL, .groups = 7u, .sensor_session = 3u,
        .apertures = {{0x10000000ULL, 0x1000000ULL}, {0x20000000ULL, 0x1000000ULL}, {0x40000000ULL, 0x1000000ULL}}
    };
    EldenSmmuSharedOps ops = {
        .context = &ctx, .admit = mock_admit, .early = mock_early, .quiesced = mock_quiesced,
        .memory = mock_memory, .irq = mock_irq, .peer_route = mock_peer_route, .now_us = mock_now,
        .io = {&ctx, 0x100000u, mock_rd32, mock_rd64, mock_wr32, mock_wr64, mock_barrier},
        .bank = mock_bank
    };
    CHECK(elden_smmu_shared_open(&storage, &cfg, &ops) == 0);

    EldenSmmuSharedStatus st = {0};
    CHECK(elden_smmu_shared_status(&storage, &st) == 0);
    CHECK(st.route_count == 6u);
    CHECK(st.selected_banks[0] == 7u && st.selected_banks[1] == 8u && st.selected_banks[2] == 9u);
    CHECK(st.selected_asids[0] == 1u && st.selected_asids[1] == 2u && st.selected_asids[2] == 3u);
    for (unsigned i = 0; i < 6u; i++) CHECK(st.route_slots[i] == 8u + i);

    for (unsigned g = 0; g < 3u; g++) {
        EldenSmmuSharedMemory mem = {0};
        mem.config.input_bits = 32; mem.config.output_bits = 36;
        mem.config.table_physical = 0x90000000ULL + g * 0x100000ULL;
        mem.capacity_pages = 4;
        mem.io.read_descriptor = mock_read_desc;
        mem.data_physical = 0x80000000ULL + g * 0x1000000ULL;
        mem.data_bytes = 0x10000ULL;
        mem.range_count = 1;
        mem.ranges[0] = (EldenWifiSmmu4KRange){cfg.apertures[g].iova, mem.data_physical, 0x10000ULL, 3u, 0u, 3u};
        CHECK(elden_smmu_shared_install(&storage, cfg.owner, cfg.epoch, g, &mem) == 0);
    }
    CHECK(g_program_calls == 3u);
    CHECK(elden_smmu_shared_commit(&storage, cfg.owner, cfg.epoch) == 0);
    CHECK(g_program_calls == 3u); /* Bypass routes never invoke ProgramDisabledContext */

    CHECK(elden_smmu_shared_status(&storage, &st) == 0);
    CHECK(st.route_count == exp_routes);
    CHECK(sizeof(EldenSmmuSharedStatus) == 104u);
    EldenSmmuAdspBypassStatus adsp = {0};
    CHECK(elden_smmu_shared_adsp_status(&storage, &adsp) == 0);
    CHECK(adsp.total_routes == exp_routes);
    CHECK(adsp.ok == exp_ok);
    CHECK(adsp.fail_mask == exp_fail_mask);
    CHECK(adsp.error == exp_adsp_err);

    const uint32_t exp_sids[4] = {0x1001u, 0x1041u, 0x1061u, 0x1081u};
    for (unsigned i = 0; i < 4u; i++) {
        unsigned slot = 14u + i;
        if (fault_mask & (1u << i)) {
            CHECK(g_regs[(0x800 + 4 * slot) / 4] == 0u);
            CHECK(g_regs[(0xc00 + 4 * slot) / 4] == 0x0300006eu);
        } else {
            CHECK(g_regs[(0x800 + 4 * slot) / 4] == (0x80000000u | exp_sids[i]));
            CHECK(g_regs[(0xc00 + 4 * slot) / 4] == 0u);
        }
    }
    CHECK(g_regs[0x1000 / 4] == 0x1f000u && g_regs[0x1800 / 4] == 1u && g_cb_sctlr[0] == 0xe0u);

    CHECK(elden_smmu_shared_observe(&storage, cfg.owner, cfg.epoch, 2u, 0) == 0);
    for (unsigned g = 0; g < 3u; g++) CHECK(elden_smmu_shared_retire(&storage, cfg.owner, cfg.epoch, g) == 0);
}

int main(void) {
    const struct { uint32_t mask; unsigned routes, ok; uint32_t fail; int err; } cases[] = {
        {0x0u, 10u, 4u, 0x0u, 0},
        {0xfu, 6u,  0u, 0xfu, -116},
        {0x5u, 8u,  2u, 0x5u, -116},
    };
    for (unsigned c = 0; c < 3u; c++) {
        pid_t pid = fork();
        CHECK(pid >= 0);
        if (pid == 0) { run_case(cases[c].mask, cases[c].routes, cases[c].ok, cases[c].fail, cases[c].err); _exit(0); }
        int status = 0; CHECK(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    }
    printf("TestSharedBypass: 3 scenarios passed (10-route CB0 s2cr=0 + all-fail -116 isolation + partial 2/4 isolation)\n");
    return 0;
}
