/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenLlccIsland.h"

uint32_t elden_llcc_attr3_for_banks(uint32_t banks) {
    if (banks == 0U) return 0U;
    return (uint32_t)(((uint64_t)ELDEN_LLCC_MAX_CAP_KIB * 1024ULL / (uint64_t)banks) >> 6);
}

EldenLlccState elden_llcc_island_judge(const EldenLlccReading *r) {
    if (!r || !r->ok) return EldenLlccStateNotAccessible;
    if (r->hw_info == 0xffffffffU || r->hw_info < ELDEN_LLCC_VERSION6 ||
        (r->attr[0] == 0xffffffffU && r->attr[1] == 0xffffffffU)) {
        return EldenLlccStateNotAccessible;
    }
    return (r->attr[0] == ELDEN_LLCC_RESERVED_WAYS && r->attr[1] == ELDEN_LLCC_BONUS_WAYS)
        ? EldenLlccStateReserved
        : EldenLlccStateNotReserved;
}

EldenLlccReading elden_llcc_island_read(const EldenLlccIo *io) {
    EldenLlccReading r = {0};
    if (!io || !io->read32) return r;
    r.ok = io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_HW_INFO_OFF, &r.hw_info) &&
           io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_ATTR0_OFF, &r.attr[0]) &&
           io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_ATTR1_OFF, &r.attr[1]) &&
           io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_ATTR2_OFF, &r.attr[2]) &&
           io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_ATTR3_OFF, &r.attr[3]) &&
           io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_TRP_STATUS_OFF, &r.status);
    return r;
}

bool elden_llcc_island_ready(const EldenLlccIo *io) {
    if (!io || !io->read32) return false;
    uint32_t reserved = 0U, bonus = 0xffffffffU;
    return io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_ATTR0_OFF, &reserved) &&
           io->read32(io->ctx, EldenLlccBlockOr, ELDEN_LLCC_ATTR1_OFF, &bonus) &&
           reserved == ELDEN_LLCC_RESERVED_WAYS &&
           bonus == ELDEN_LLCC_BONUS_WAYS;
}

EldenLlccProgram elden_llcc_island_program(const EldenLlccIo *io) {
    EldenLlccProgram p = {0};
    p.outcome = EldenLlccOutcomeRefusedAccess;
    if (!io || !io->read32 || !io->write32) return p;

    p.before = elden_llcc_island_read(io);
    EldenLlccState st = elden_llcc_island_judge(&p.before);
    if (st == EldenLlccStateNotAccessible) return p;

    if (st == EldenLlccStateReserved) {
        uint32_t all = 0U;
        if (io->read32(io->ctx, EldenLlccBlockAnd, ELDEN_LLCC_ATTR0_OFF, &all) &&
            all == ELDEN_LLCC_RESERVED_WAYS) {
            p.and_attr0 = all;
            p.after = p.before;
            p.outcome = EldenLlccOutcomeAlreadyReserved;
            return p;
        }
    }

    if ((p.before.status & ELDEN_LLCC_TRP_ACTIVE) != 0U) {
        p.outcome = EldenLlccOutcomeRefusedActive;
        return p;
    }

    bool need_a2 = (p.before.attr[2] == 0U);
    bool need_a3 = (p.before.attr[3] == 0U);
    if (need_a3) {
        uint32_t status0 = 0U;
        if (!io->read32(io->ctx, EldenLlccBlockCh0, ELDEN_LLCC_STATUS0_OFF, &status0)) {
            return p;
        }
        p.banks = status0 >> 28;
        if (p.banks == 0U || p.banks > 15U) {
            p.outcome = EldenLlccOutcomeRefusedBanks;
            return p;
        }
    }

    struct {
        uint32_t off;
        uint32_t val;
        uint32_t orig;
        bool     on;
    } ops[4] = {
        {ELDEN_LLCC_ATTR0_OFF, ELDEN_LLCC_RESERVED_WAYS, p.before.attr[0], true},
        {ELDEN_LLCC_ATTR1_OFF, ELDEN_LLCC_BONUS_WAYS,    p.before.attr[1], true},
        {ELDEN_LLCC_ATTR2_OFF, ELDEN_LLCC_ATTR2_WANT,    p.before.attr[2], need_a2},
        {ELDEN_LLCC_ATTR3_OFF, elden_llcc_attr3_for_banks(p.banks), p.before.attr[3], need_a3},
    };

    bool failed = false;
    for (unsigned i = 0; i < 4U; ++i) {
        if (!ops[i].on) continue;
        if (!io->write32(io->ctx, EldenLlccBlockOr, ops[i].off, ops[i].val)) {
            failed = true;
            p.bad_offset = ops[i].off;
            p.bad_value = 0xffffffffU;
            p.bad_expect = ops[i].val;
            break;
        }
        p.writes++;
        if (i == 2U) p.wrote_attr2 = true;
        if (i == 3U) p.wrote_attr3 = true;
    }

    p.after = elden_llcc_island_read(io);
    if (!failed) {
        if (!io->read32(io->ctx, EldenLlccBlockAnd, ELDEN_LLCC_ATTR0_OFF, &p.and_attr0)) {
            failed = true;
            p.bad_offset = ELDEN_LLCC_ATTR0_OFF;
            p.bad_value = 0xffffffffU;
            p.bad_expect = ELDEN_LLCC_RESERVED_WAYS;
        } else if (p.after.attr[0] != ELDEN_LLCC_RESERVED_WAYS || p.and_attr0 != ELDEN_LLCC_RESERVED_WAYS) {
            failed = true;
            p.bad_offset = ELDEN_LLCC_ATTR0_OFF;
            p.bad_value = (p.after.attr[0] != ELDEN_LLCC_RESERVED_WAYS) ? p.after.attr[0] : p.and_attr0;
            p.bad_expect = ELDEN_LLCC_RESERVED_WAYS;
        } else if (p.after.attr[1] != ELDEN_LLCC_BONUS_WAYS) {
            failed = true;
            p.bad_offset = ELDEN_LLCC_ATTR1_OFF;
            p.bad_value = p.after.attr[1];
            p.bad_expect = ELDEN_LLCC_BONUS_WAYS;
        } else if (need_a2 && p.after.attr[2] != ELDEN_LLCC_ATTR2_WANT) {
            failed = true;
            p.bad_offset = ELDEN_LLCC_ATTR2_OFF;
            p.bad_value = p.after.attr[2];
            p.bad_expect = ELDEN_LLCC_ATTR2_WANT;
        } else if (need_a3 && p.after.attr[3] != ops[3].val) {
            failed = true;
            p.bad_offset = ELDEN_LLCC_ATTR3_OFF;
            p.bad_value = p.after.attr[3];
            p.bad_expect = ops[3].val;
        }
    }

    if (!failed) {
        p.outcome = EldenLlccOutcomeProgrammed;
        return p;
    }

    /* Readback mismatch: restore original values found before programming. */
    p.outcome = EldenLlccOutcomeReadbackFailed;
    bool rest_ok = true;
    for (unsigned i = 0; i < 4U; ++i) {
        if (!ops[i].on) continue;
        if (i == 2U && !p.wrote_attr2) continue;
        if (i == 3U && !p.wrote_attr3) continue;
        if (!io->write32(io->ctx, EldenLlccBlockOr, ops[i].off, ops[i].orig)) {
            rest_ok = false;
        }
    }
    EldenLlccReading check = elden_llcc_island_read(io);
    p.restored = rest_ok && check.ok &&
                 check.attr[0] == p.before.attr[0] &&
                 check.attr[1] == p.before.attr[1] &&
                 (!p.wrote_attr2 || check.attr[2] == p.before.attr[2]) &&
                 (!p.wrote_attr3 || check.attr[3] == p.before.attr[3]);
    return p;
}
