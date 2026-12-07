/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Low-4GiB CDSP Carveout & Wave 36 ADSP SMMU
 * Bypass Readiness Contract (Wave 40 Stage 1-2).
 *
 * Facts verified offline against sm8750.dtsi + sm8750-lenovo-elden.dts:
 *   - cdsp_mem: cdsp@9d200000, size 0x1900000 (25 MiB), no-map;
 *   - &remoteproc_cdsp { status = "disabled"; } on TB322FC (CDSP never booted);
 *   - Disjoint from all 41 peer reserved-memory nodes, GOP FB (0xfc800000),
 *     ramoops (0xc2000000), Outside RAM (0x880000000+), and XNU gPhysBase+.
 *   - All XNU RAM lies above 4 GiB; ADSP GPR DMA takes 32-bit PA with bypass
 *     stream index 1 in bits [63:32] via Wave 36-r3 SMMU CB0 bypass
 *     (0x1001/0x1041/0x1061/0x1081).
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Single owner of the low-4GiB DSP carveout split.
 */
#ifndef ELDEN_DSP_MEMORY_H
#define ELDEN_DSP_MEMORY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "../EldenSmmu/Shared.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 25 MiB CDSP carveout below 4 GiB (sm8750.dtsi:512). */
#define ELDEN_DSP_MEMORY_BASE              0x9d200000ull
#define ELDEN_DSP_MEMORY_BYTES             0x01900000ull /* 25 MiB */
#define ELDEN_DSP_MEMORY_END               (ELDEN_DSP_MEMORY_BASE + ELDEN_DSP_MEMORY_BYTES)

/* Partition: 8 MiB Sensors + 16 MiB Audio + 1 MiB Spare = 25 MiB exact. */
#define ELDEN_DSP_MEMORY_SENSORS           0x9d200000ull
#define ELDEN_DSP_MEMORY_SENSORS_BYTES     0x00800000ull /* 8 MiB */

#define ELDEN_DSP_MEMORY_AUDIO             0x9da00000ull
#define ELDEN_DSP_MEMORY_AUDIO_BYTES       0x01000000ull /* 16 MiB (WC mapped) */
#define ELDEN_DSP_MEMORY_AUDIO_END         (ELDEN_DSP_MEMORY_AUDIO + ELDEN_DSP_MEMORY_AUDIO_BYTES)

#define ELDEN_DSP_MEMORY_SPARE             0x9ea00000ull
#define ELDEN_DSP_MEMORY_SPARE_BYTES       0x00100000ull /* 1 MiB */

/* Audio WC ring buffer sub-slices inside ELDEN_DSP_MEMORY_AUDIO (0x9da00000). */
#define ELDEN_DSP_AUDIO_PLAY_OFF           0x00000000u
#define ELDEN_DSP_AUDIO_PLAY_BYTES         0x00010000u   /* 64 KiB playback ring */
#define ELDEN_DSP_MEMORY_AUDIO_PLAY        (ELDEN_DSP_MEMORY_AUDIO + (uint64_t)ELDEN_DSP_AUDIO_PLAY_OFF)

#define ELDEN_DSP_AUDIO_CAP_OFF            0x00010000u
#define ELDEN_DSP_AUDIO_CAP_BYTES          0x00010000u   /* 64 KiB capture ring */
#define ELDEN_DSP_MEMORY_AUDIO_CAP         (ELDEN_DSP_MEMORY_AUDIO + (uint64_t)ELDEN_DSP_AUDIO_CAP_OFF)

#define ELDEN_DSP_PAGE_ALIGN_BYTES         0x00004000ull /* 16 KiB Apple/XNU page */
#define ELDEN_DSP_DMA_LIMIT_4G             0x100000000ull

/* Wave 36-r3 ADSP SMMU bypass contract: 4 routes (0x1001/1041/1061/1081). */
#define ELDEN_DSP_SMMU_ADSP_REQUIRED_OK    4u
#define ELDEN_DSP_DMA_STREAM_INDEX         1ull

/* Encode a 32-bit carveout PA with ADSP bypass stream index in bits [63:32]. */
#define ELDEN_DSP_PA_WITH_SID(pa32) \
    ((ELDEN_DSP_DMA_STREAM_INDEX << 32) | (uint64_t)(uint32_t)(pa32))

/* Validate that a DMA slice is 16K-aligned, < 4 GiB, and inside the Audio WC slice. */
static inline bool elden_dsp_memory_audio_slice_valid(uint64_t pa, uint64_t bytes) {
    if (bytes == 0ull || (pa & (ELDEN_DSP_PAGE_ALIGN_BYTES - 1ull)) != 0ull ||
        (bytes & (ELDEN_DSP_PAGE_ALIGN_BYTES - 1ull)) != 0ull) {
        return false;
    }
    if (pa > UINT64_MAX - bytes) {
        return false;
    }
    uint64_t end = pa + bytes;
    if (end > ELDEN_DSP_DMA_LIMIT_4G) {
        return false;
    }
    return pa >= ELDEN_DSP_MEMORY_AUDIO && end <= ELDEN_DSP_MEMORY_AUDIO_END;
}

/* Verify static carveout partition integrity at runtime (pure scalar). */
static inline bool elden_dsp_memory_layout_valid(void) {
    if (ELDEN_DSP_MEMORY_SENSORS != ELDEN_DSP_MEMORY_BASE) return false;
    if (ELDEN_DSP_MEMORY_AUDIO != ELDEN_DSP_MEMORY_SENSORS + ELDEN_DSP_MEMORY_SENSORS_BYTES) return false;
    if (ELDEN_DSP_MEMORY_SPARE != ELDEN_DSP_MEMORY_AUDIO + ELDEN_DSP_MEMORY_AUDIO_BYTES) return false;
    if (ELDEN_DSP_MEMORY_END != ELDEN_DSP_MEMORY_SPARE + ELDEN_DSP_MEMORY_SPARE_BYTES) return false;
    if (ELDEN_DSP_MEMORY_END > ELDEN_DSP_DMA_LIMIT_4G) return false;
    if (!elden_dsp_memory_audio_slice_valid(ELDEN_DSP_MEMORY_AUDIO_PLAY, ELDEN_DSP_AUDIO_PLAY_BYTES)) return false;
    if (!elden_dsp_memory_audio_slice_valid(ELDEN_DSP_MEMORY_AUDIO_CAP, ELDEN_DSP_AUDIO_CAP_BYTES)) return false;
    if (ELDEN_DSP_MEMORY_AUDIO_PLAY + ELDEN_DSP_AUDIO_PLAY_BYTES > ELDEN_DSP_MEMORY_AUDIO_CAP) return false;
    return true;
}

/*
 * Hard prerequisite from Wave 36-r3 (2dd2cae):
 *   ALL 4 ADSP SMMU bypass routes (0x1001/1041/1061/1081 -> CB0) MUST be green
 *   (ok == 4, total_routes == 4, fail_mask == 0, error == 0).
 * Never program a translating bank for ADSP streams (causes immediate reset).
 */
static inline bool elden_dsp_smmu_adsp_ready(const EldenSmmuAdspBypassStatus *st) {
    if (st == NULL) {
        return false;
    }
    return st->ok == ELDEN_DSP_SMMU_ADSP_REQUIRED_OK &&
           st->total_routes == ELDEN_DSP_SMMU_ADSP_REQUIRED_OK &&
           st->fail_mask == 0u &&
           st->error == 0;
}

/* Query Wave 36 EldenSmmuShared and verify 4/4 ADSP bypass green. */
static inline bool elden_dsp_smmu_query_ready(EldenSmmuShared *shared,
                                              EldenSmmuAdspBypassStatus *out_status) {
    EldenSmmuAdspBypassStatus local;
    local.ok = 0u;
    local.fail_mask = 0xFu;
    local.total_routes = 0u;
    local.slots[0] = 0u;
    local.slots[1] = 0u;
    local.slots[2] = 0u;
    local.slots[3] = 0u;
    local.error = -19; /* ENODEV */
    if (shared != NULL) {
        int rc = elden_smmu_shared_adsp_status(shared, &local);
        if (rc != 0) {
            local.error = rc;
        }
    }
    if (out_status != NULL) {
        *out_status = local;
    }
    return elden_dsp_smmu_adsp_ready(&local);
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DSP_MEMORY_H */
