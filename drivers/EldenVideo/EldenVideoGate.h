/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * EldenVideoGate.h - Wave 52-S1 TB322FC (SM8750 Iris VPU 3.5) kernel gate,
 * firmware pin contract, and shared RPMh DRV-2 / SCM lock bridge.
 *
 * Hard invariants:
 *   - Default elden-video=0 (+0 B default boot-args, 0 MMIO/SCM/RPMh HW writes).
 *   - Pure scalar ARM64 (-mgeneral-regs-only, 0 FP/SIMD, stack <= 512 B).
 *   - Zero static C++ constructors (0 new __DATA,__mod_init_func entries).
 *   - Pins Lenovo TB322FC OEM vpu35_4v.mbn (2,392,776 B, SHA-256 fca2c90e..b3f07930).
 */
#ifndef ELDEN_VIDEO_GATE_H
#define ELDEN_VIDEO_GATE_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* TB322FC SM8750 Iris VPU 3.5 hardware contract (verified against TB322FC DT). */
#define ELDEN_VIDEO_IRIS_MMIO_BASE      0x0AA00000ULL
#define ELDEN_VIDEO_IRIS_MMIO_BYTES     0x000F0000U
#define ELDEN_VIDEO_IRIS_SPI            174U
#define ELDEN_VIDEO_IRIS_GIC_INTID      206U
#define ELDEN_VIDEO_CC_MMIO_BASE        0x0AAF0000ULL
#define ELDEN_VIDEO_CC_MMIO_BYTES       0x00010000U
#define ELDEN_VIDEO_GCC_MMIO_BASE       0x00100000ULL
#define ELDEN_VIDEO_SMMU_BASE           0x15000000ULL
#define ELDEN_VIDEO_SMMU_BYTES          0x00100000U
#define ELDEN_VIDEO_SMMU_SID_0          0x1940U
#define ELDEN_VIDEO_SMMU_SID_1          0x1947U
#define ELDEN_VIDEO_CARVEOUT_BASE       0x9C300000ULL
#define ELDEN_VIDEO_CARVEOUT_BYTES      0x00800000U
#define ELDEN_VIDEO_PAS_ID              9U
#define ELDEN_VIDEO_ADSP_PAS_0          1U
#define ELDEN_VIDEO_ADSP_PAS_1          36U
#define ELDEN_VIDEO_GPU_PAS_ID          13U
#define ELDEN_VIDEO_RPMH_CMDDB_BASE     0x81C60000ULL
#define ELDEN_VIDEO_RPMH_DRV2_BASE      0x16520000ULL
#define ELDEN_VIDEO_MMCX_DISPLAY_FLOOR  0x140U

/* Pinned Lenovo TB322FC OEM firmware blob (EldenVideo/vpu35_4v.mbn). */
#define ELDEN_VIDEO_FW_PIN_PATH         "EldenVideo/vpu35_4v.mbn"
#define ELDEN_VIDEO_FW_BYTES            2392776U
#define ELDEN_VIDEO_FW_SHA256_HEAD      0xFCA2C90EU
#define ELDEN_VIDEO_FW_SHA256_TAIL      0xB3F07930U

/* Shared kernel lock tags (ASCII big-endian). */
#define ELDEN_VIDEO_LOCK_TAG_A830       0x41383330U /* "A830" */
#define ELDEN_VIDEO_LOCK_TAG_POWR       0x504F5752U /* "POWR" */
#define ELDEN_VIDEO_LOCK_TAG_VIDE       0x56494445U /* "VIDE" */

typedef struct EldenVideoGateStatus {
    uint32_t ok;
    uint32_t boot_arg_enabled;
    uint32_t active;
    uint32_t mmio_writes;
    uint32_t contract_ok;
    uint32_t fw_pin_ok;
    uint32_t pas_isolated;
    uint32_t rpmh_lock_ok;
    uint32_t scm_lock_ok;
    uint32_t mm_votes_ok;
    uint32_t fw_bytes;
    uint32_t mmcx_floor;
} EldenVideoGateStatus;

int elden_video_verify_fw_pin(uint32_t bytes, const uint8_t sha256[32]);
int elden_video_try_lock_word(volatile uint32_t *word, uint32_t tag);
int elden_video_unlock_word(volatile uint32_t *word, uint32_t tag);
void elden_video_run_gate_selftest(uint32_t boot_arg_enabled,
                                   volatile uint32_t *rpmh_drv2_owner,
                                   volatile uint32_t *scm_owner,
                                   volatile uint32_t *mm_votes_owner,
                                   EldenVideoGateStatus *out);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_VIDEO_GATE_H */
