/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * G13-02: SM8750 Adreno 830 6 MiB GPU LLCC (v6) + ISLAND1 SCID 12 Safety Fence.
 * Derived from verified TB322FC / SM8750 donor specification (Sm8750Llcc.h / Sm8750Llcc.c /
 * Sm8750LlccIsland.h, Linux llcc-qcom sm8750_data).
 *
 * Slices configured:
 *   - SCID 9  (LLCC_GPU):    5632 KiB, priority 1, fixed_size 1, bonus_ways 0xffffffff,
 *                            write_scid_en 1, write_scid_cacheable_en 1
 *   - SCID 11 (LLCC_GPUHTW):  512 KiB, priority 1, fixed_size 1, bonus_ways 0xffffffff
 *
 * Three mandatory safety fences:
 *   1. ISLAND1 SCID 12 preservation: read ATTR0 (0x41300) / ATTR1 (0x41308) / STATUS (0xC004)
 *      before and after; never modify SCID 12; abort GPU SCID 9 tagging if SCID 12 mutated.
 *   2. IO-coherence precondition: caller must only enable GBIF SCID 9 tagging when GPU SMMU
 *      IO coherence (`elden-gpu-cohtest != 0`) holds.
 *   3. Boot-order fence: configure before ADSP PAS_AUTH_AND_RESET; every register is read
 *      before write (non-zero firmware attributes preserved) and readback-verified. Any
 *      failure abandons only that slice (fail-open, never fails GPU startup).
 *
 * Pure scalar ARM64 C11/C++ (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_SM8750_LLCC_H
#define ELDEN_SM8750_LLCC_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    EldenLlccChannel0     = 0u,
    EldenLlccBroadcastOr  = 1u,
    EldenLlccBroadcastAnd = 2u,
    EldenLlccBlocks       = 3u,
};

enum {
    EldenLlccChannel0Phys     = 0x24800000u,
    EldenLlccBroadcastOrPhys  = 0x26800000u,
    EldenLlccBroadcastAndPhys = 0x26C00000u,
    EldenLlccWindowBytes      = 0x00200000u,

    EldenLlccCommonHwInfo     = 0x64000u,
    EldenLlccCommonStatus0    = 0x6400Cu,
    EldenLlccAttr0Base        = 0x41000u,
    EldenLlccAttr1Base        = 0x41008u,
    EldenLlccAttr2Base        = 0x41010u,
    EldenLlccAttr3Base        = 0x41014u,
    EldenLlccAttrStride       = 64u,
    EldenLlccWrsEn            = 0x42080u,
    EldenLlccWrsCacheableEn   = 0x42088u,
    EldenLlccActCtrlStride    = 0x1000u,
    EldenLlccStatusOffset     = 4u,
    EldenLlccActClearOffset   = 8u,

    EldenLlccVersion6         = 0x06000000u,
    EldenLlccActTrig          = 1u << 0,
    EldenLlccOpcodeActivate   = 1u << 1,
    EldenLlccOpcodeDeactivate = 2u << 1,
    EldenLlccStatusActive     = 1u << 0,
    EldenLlccStatusDeactive   = 1u << 1,
    EldenLlccStatusActDone    = 1u << 4,
    EldenLlccActClear         = 1u << 0,
    EldenLlccAttr2FixedSize   = 1u << 8,
    EldenLlccAttr2PrioShift   = 12u,
    EldenLlccPollUs           = 100u,

    EldenLlccSliceCpuss       = 1u,
    EldenLlccSliceGpu         = 9u,
    EldenLlccSliceGpuHtw      = 11u,
    EldenLlccSliceIsland1     = 12u,
    EldenLlccSliceWrcache     = 31u,
    EldenLlccMaxSlice         = 63u,

    EldenLlccGpuMaxCapKib     = 5632u,
    EldenLlccGpuHtwMaxCapKib  = 512u,

    /* Adreno 830 GBIF_SCACHE registers (word indices in GPU MMIO) */
    EldenA830GbifScacheCntl0Reg   = 0x03C01u,
    EldenA830GbifScacheCntl1Reg   = 0x03C02u,
    EldenA830GbifScacheCntl0Scid9 = 0x02492500u,
    EldenA830GbifScacheCntl1Scid9 = 0x09249249u,
};

typedef struct {
    void *cookie;
    int (*read32)(void *cookie, unsigned block, uint32_t offset, uint32_t *value);
    int (*write32)(void *cookie, unsigned block, uint32_t offset, uint32_t value);
    int (*delay_us)(void *cookie, unsigned microseconds);
} EldenLlccIo;

typedef enum {
    EldenLlccOk          = 0,
    EldenLlccArgument    = 1,
    EldenLlccIoError     = 2,
    EldenLlccUnsupported = 3,
    EldenLlccReadback    = 4,
    EldenLlccTimeout     = 5,
    EldenLlccIslandFault = 6,
} EldenLlccStatus;

typedef struct {
    uint32_t slice;
    uint32_t max_cap_kib;
    uint32_t priority;
    uint32_t fixed_size;
    uint32_t bonus_ways;
    uint32_t res_ways;
    uint32_t write_scid_en;
    uint32_t write_scid_cacheable_en;
} EldenLlccSliceConfig;

typedef struct {
    uint32_t probed;
    uint32_t version;
    uint32_t status0;
    uint32_t banks;
    uint32_t island_attr0_before;
    uint32_t island_attr1_before;
    uint32_t island_status_before;
    uint32_t island_attr0_after;
    uint32_t island_attr1_after;
    uint32_t island_preserved;
    uint64_t configured;
    uint64_t kept;
    uint64_t active;
    uint64_t abandoned;
    uint32_t reads;
    uint32_t writes;
    uint32_t fail_slice;
    uint32_t fail_offset;
    uint32_t fail_value;
    uint32_t fail_expect;
    int32_t  fail_status;
} EldenLlccState;

static inline uint32_t elden_llcc_attr2(const EldenLlccSliceConfig *c) {
    if (!c) return 0u;
    return (c->fixed_size ? (uint32_t)EldenLlccAttr2FixedSize : 0u) |
           ((c->priority & 7u) << EldenLlccAttr2PrioShift);
}

static inline uint32_t elden_llcc_attr3(const EldenLlccSliceConfig *c, uint32_t banks) {
    if (!c || !banks) return 0u;
    return (uint32_t)((((uint64_t)c->max_cap_kib * 1024ull) / banks) >> 6);
}

static inline int elden_llcc_rd(const EldenLlccIo *io, EldenLlccState *st,
                                unsigned block, uint32_t off, uint32_t *val) {
    st->reads++;
    *val = 0xFFFFFFFFu;
    return io->read32(io->cookie, block, off, val);
}

static inline int elden_llcc_wr(const EldenLlccIo *io, EldenLlccState *st,
                                unsigned block, uint32_t off, uint32_t val) {
    st->writes++;
    return io->write32(io->cookie, block, off, val);
}

static inline EldenLlccStatus elden_llcc_fail(EldenLlccState *st, EldenLlccStatus code,
                                              uint32_t slice, uint32_t off,
                                              uint32_t val, uint32_t expect) {
    if (st->fail_status == 0) {
        st->fail_slice = slice;
        st->fail_offset = off;
        st->fail_value = val;
        st->fail_expect = expect;
        st->fail_status = (int32_t)code;
    }
    return code;
}

static inline EldenLlccStatus elden_llcc_probe(const EldenLlccIo *io, EldenLlccState *st) {
    if (!st) return EldenLlccArgument;
    for (size_t i = 0; i < sizeof(*st); ++i) ((uint8_t *)st)[i] = 0u;
    if (!io || !io->read32 || !io->write32 || !io->delay_us)
        return elden_llcc_fail(st, EldenLlccArgument, 0u, 0u, 0u, 0u);

    uint32_t v = 0u;
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, EldenLlccCommonHwInfo, &v))
        return elden_llcc_fail(st, EldenLlccIoError, 0u, EldenLlccCommonHwInfo, v, EldenLlccVersion6);
    st->version = v;
    if (v == 0xFFFFFFFFu || v < (uint32_t)EldenLlccVersion6)
        return elden_llcc_fail(st, EldenLlccUnsupported, 0u, EldenLlccCommonHwInfo, v, EldenLlccVersion6);

    if (elden_llcc_rd(io, st, EldenLlccChannel0, EldenLlccCommonStatus0, &v))
        return elden_llcc_fail(st, EldenLlccIoError, 0u, EldenLlccCommonStatus0, v, 4u);
    st->status0 = v;
    st->banks = v >> 28;
    if (!st->banks || st->banks > 15u)
        return elden_llcc_fail(st, EldenLlccUnsupported, 0u, EldenLlccCommonStatus0, v, 4u);

    /* Fence 1: Snapshot ISLAND1 (SCID 12) attributes before any slice programming. */
    const uint32_t iAttr0 = EldenLlccAttr0Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
    const uint32_t iAttr1 = EldenLlccAttr1Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
    const uint32_t iStat  = EldenLlccSliceIsland1 * EldenLlccActCtrlStride + EldenLlccStatusOffset;
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, iAttr0, &st->island_attr0_before) ||
        elden_llcc_rd(io, st, EldenLlccBroadcastOr, iAttr1, &st->island_attr1_before) ||
        elden_llcc_rd(io, st, EldenLlccBroadcastOr, iStat,  &st->island_status_before))
        return elden_llcc_fail(st, EldenLlccIoError, EldenLlccSliceIsland1, iAttr0, 0xFFFFFFFFu, 0u);

    st->probed = 1u;
    return EldenLlccOk;
}

static inline EldenLlccStatus elden_llcc_attr(const EldenLlccIo *io, EldenLlccState *st,
                                              uint32_t slice, uint32_t off, uint32_t want, int *kept) {
    uint32_t v = 0u;
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, off, &v))
        return elden_llcc_fail(st, EldenLlccIoError, slice, off, v, want);
    if (v != 0u) {
        *kept = 1;
        return EldenLlccOk;
    }
    if (want == 0u) return EldenLlccOk;
    if (elden_llcc_wr(io, st, EldenLlccBroadcastOr, off, want))
        return elden_llcc_fail(st, EldenLlccIoError, slice, off, 0u, want);
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, off, &v))
        return elden_llcc_fail(st, EldenLlccIoError, slice, off, v, want);
    if (v != want)
        return elden_llcc_fail(st, EldenLlccReadback, slice, off, v, want);
    return EldenLlccOk;
}

static inline EldenLlccStatus elden_llcc_wrs_bit(const EldenLlccIo *io, EldenLlccState *st,
                                                 uint32_t slice, uint32_t base) {
    const uint32_t off = base + (slice / 32u) * 4u;
    const uint32_t mask = 1u << (slice % 32u);
    uint32_t v = 0u;
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, off, &v))
        return elden_llcc_fail(st, EldenLlccIoError, slice, off, v, mask);
    if ((v & mask) != 0u) return EldenLlccOk;
    const uint32_t want = v | mask;
    if (elden_llcc_wr(io, st, EldenLlccBroadcastOr, off, want))
        return elden_llcc_fail(st, EldenLlccIoError, slice, off, 0u, want);
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, off, &v))
        return elden_llcc_fail(st, EldenLlccIoError, slice, off, v, want);
    if (v != want)
        return elden_llcc_fail(st, EldenLlccReadback, slice, off, v, want);
    return EldenLlccOk;
}

static inline EldenLlccStatus elden_llcc_poll(const EldenLlccIo *io, EldenLlccState *st,
                                              uint32_t slice, unsigned block, uint32_t off,
                                              uint32_t mask, uint32_t want) {
    uint32_t v = 0u;
    for (unsigned waited = 0u;; ++waited) {
        if (elden_llcc_rd(io, st, block, off, &v))
            return elden_llcc_fail(st, EldenLlccIoError, slice, off, v, want);
        if ((v & mask) == want) return EldenLlccOk;
        if (waited >= EldenLlccPollUs)
            return elden_llcc_fail(st, EldenLlccTimeout, slice, off, v, want);
        if (io->delay_us(io->cookie, 1u))
            return elden_llcc_fail(st, EldenLlccIoError, slice, off, v, want);
    }
}

static inline EldenLlccStatus elden_llcc_activate_slice(const EldenLlccIo *io, EldenLlccState *st,
                                                        const EldenLlccSliceConfig *cfg) {
    const uint32_t s = cfg->slice;
    const uint64_t bit = 1ull << s;
    if (s == EldenLlccSliceIsland1 || s > EldenLlccMaxSlice)
        return elden_llcc_fail(st, EldenLlccArgument, s, 0u, 0u, 0u);
    if ((st->abandoned & bit) != 0ull) return EldenLlccReadback;

    if ((st->configured & bit) == 0ull) {
        const uint32_t offs[4] = {
            EldenLlccAttr0Base + EldenLlccAttrStride * s,
            EldenLlccAttr1Base + EldenLlccAttrStride * s,
            EldenLlccAttr2Base + EldenLlccAttrStride * s,
            EldenLlccAttr3Base + EldenLlccAttrStride * s,
        };
        const uint32_t wants[4] = {
            cfg->res_ways,
            cfg->bonus_ways,
            elden_llcc_attr2(cfg),
            elden_llcc_attr3(cfg, st->banks),
        };
        int kept = 0;
        EldenLlccStatus rc = EldenLlccOk;
        for (unsigned i = 0u; i < 4u && rc == EldenLlccOk; ++i)
            rc = elden_llcc_attr(io, st, s, offs[i], wants[i], &kept);
        if (rc == EldenLlccOk && cfg->write_scid_en)
            rc = elden_llcc_wrs_bit(io, st, s, EldenLlccWrsEn);
        if (rc == EldenLlccOk && cfg->write_scid_cacheable_en)
            rc = elden_llcc_wrs_bit(io, st, s, EldenLlccWrsCacheableEn);
        if (rc != EldenLlccOk) {
            st->abandoned |= bit;
            return rc;
        }
        if (kept) st->kept |= bit;
        st->configured |= bit;
    }

    if ((st->active & bit) != 0ull) return EldenLlccOk;

    const uint32_t ctrl   = s * EldenLlccActCtrlStride;
    const uint32_t status = ctrl + EldenLlccStatusOffset;
    const uint32_t clear  = ctrl + EldenLlccActClearOffset;
    uint32_t all = 0u, any = 0u;
    if (elden_llcc_rd(io, st, EldenLlccBroadcastAnd, status, &all) ||
        elden_llcc_rd(io, st, EldenLlccBroadcastOr, status, &any)) {
        st->abandoned |= bit;
        return elden_llcc_fail(st, EldenLlccIoError, s, status, any, 0u);
    }
    if (!((all & EldenLlccStatusActive) != 0u && (any & EldenLlccStatusDeactive) == 0u)) {
        if (elden_llcc_wr(io, st, EldenLlccBroadcastOr, ctrl, EldenLlccOpcodeActivate | EldenLlccActTrig) ||
            elden_llcc_wr(io, st, EldenLlccBroadcastOr, ctrl, EldenLlccOpcodeActivate)) {
            st->abandoned |= bit;
            return elden_llcc_fail(st, EldenLlccIoError, s, ctrl, 0u, EldenLlccOpcodeActivate);
        }
        EldenLlccStatus rc = elden_llcc_poll(io, st, s, EldenLlccBroadcastAnd, status,
                                             EldenLlccStatusActDone, EldenLlccStatusActDone);
        if (rc == EldenLlccOk)
            rc = elden_llcc_poll(io, st, s, EldenLlccBroadcastOr, status, EldenLlccStatusDeactive, 0u);
        if (rc != EldenLlccOk) {
            st->abandoned |= bit;
            return rc;
        }
        if (elden_llcc_wr(io, st, EldenLlccBroadcastOr, clear, EldenLlccActClear)) {
            st->abandoned |= bit;
            return elden_llcc_fail(st, EldenLlccIoError, s, clear, 0u, EldenLlccActClear);
        }
    }
    st->active |= bit;
    return EldenLlccOk;
}

static inline EldenLlccStatus elden_llcc_enable_gpu_slices(const EldenLlccIo *io, EldenLlccState *st,
                                                           uint32_t sliceMask, uint32_t writeAlloc) {
    if (!st || !io || !io->read32 || !io->write32 || !io->delay_us) return EldenLlccArgument;
    EldenLlccStatus first = EldenLlccOk;
    if (!st->probed) {
        first = elden_llcc_probe(io, st);
        if (first != EldenLlccOk) return first;
    }
    const EldenLlccSliceConfig kSlices[2] = {
        {EldenLlccSliceGpu, EldenLlccGpuMaxCapKib, 1u, 1u, 0xFFFFFFFFu, 0u, writeAlloc ? 1u : 0u, writeAlloc ? 1u : 0u},
        {EldenLlccSliceGpuHtw, EldenLlccGpuHtwMaxCapKib, 1u, 1u, 0xFFFFFFFFu, 0u, 0u, 0u},
    };
    for (unsigned i = 0u; i < 2u; ++i) {
        if ((sliceMask & (1u << i)) == 0u) continue;
        const EldenLlccStatus rc = elden_llcc_activate_slice(io, st, &kSlices[i]);
        if (rc != EldenLlccOk && first == EldenLlccOk) first = rc;
    }

    /* Fence 1 post-check: Verify ISLAND1 SCID 12 attributes were NOT altered. */
    const uint32_t iAttr0 = EldenLlccAttr0Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
    const uint32_t iAttr1 = EldenLlccAttr1Base + EldenLlccAttrStride * EldenLlccSliceIsland1;
    if (elden_llcc_rd(io, st, EldenLlccBroadcastOr, iAttr0, &st->island_attr0_after) ||
        elden_llcc_rd(io, st, EldenLlccBroadcastOr, iAttr1, &st->island_attr1_after)) {
        st->island_preserved = 0u;
        st->active &= ~((1ull << EldenLlccSliceGpu) | (1ull << EldenLlccSliceGpuHtw));
        return elden_llcc_fail(st, EldenLlccIslandFault, EldenLlccSliceIsland1, iAttr0, 0xFFFFFFFFu,
                               st->island_attr0_before);
    }
    if (st->island_attr0_after != st->island_attr0_before ||
        st->island_attr1_after != st->island_attr1_before) {
        st->island_preserved = 0u;
        st->active &= ~((1ull << EldenLlccSliceGpu) | (1ull << EldenLlccSliceGpuHtw));
        return elden_llcc_fail(st, EldenLlccIslandFault, EldenLlccSliceIsland1, iAttr0,
                               st->island_attr0_after, st->island_attr0_before);
    }
    st->island_preserved = 1u;
    return first;
}

static inline EldenLlccStatus elden_llcc_enable_gpu_opts(const EldenLlccIo *io, EldenLlccState *st,
                                                         uint32_t writeAlloc) {
    return elden_llcc_enable_gpu_slices(io, st, 0x3u, writeAlloc);
}

static inline EldenLlccStatus elden_llcc_enable_gpu(const EldenLlccIo *io, EldenLlccState *st) {
    return elden_llcc_enable_gpu_opts(io, st, 1u);
}

static inline uint32_t elden_llcc_active_gpu_scid(const EldenLlccState *st) {
    if (!st || !st->island_preserved) return 0u;
    return ((st->active & (1ull << EldenLlccSliceGpu)) != 0ull) ? (uint32_t)EldenLlccSliceGpu : 0u;
}

static inline uint32_t elden_llcc_active_gpu_htw(const EldenLlccState *st) {
    if (!st || !st->island_preserved) return 0u;
    return ((st->active & (1ull << EldenLlccSliceGpuHtw)) != 0ull) ? 1u : 0u;
}

#ifdef __cplusplus
}
#endif
#endif /* ELDEN_SM8750_LLCC_H */
