/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * EldenVideoGate.c - Wave 52-S1 TB322FC Iris VPU 3.5 scalar kernel gate.
 *
 * Compiles cleanly as pure scalar C11/C++20 (-mgeneral-regs-only, 0 FP/SIMD,
 * stack frame < 128 B, 0 __DATA,__mod_init_func entries, 0 dynamic allocs).
 * When elden-video=0 (Champion default), performs zero MMIO/SCM/RPMh HW writes.
 */
#include "EldenVideoGate.h"

static const uint8_t kEldenVideoFwSha256[32] = {
    0xFCU, 0xA2U, 0xC9U, 0x0EU, 0x4AU, 0x6AU, 0x2DU, 0x43U,
    0x9BU, 0x80U, 0x43U, 0x03U, 0xFFU, 0x12U, 0xBDU, 0x3FU,
    0x3FU, 0x1FU, 0x44U, 0xB4U, 0x02U, 0xEDU, 0xE3U, 0xDCU,
    0xD4U, 0x0BU, 0x00U, 0x02U, 0xB3U, 0xF0U, 0x79U, 0x30U
};

int elden_video_verify_fw_pin(uint32_t bytes, const uint8_t sha256[32]) {
    uint32_t diff = 0U;
    size_t i = 0U;
    if (!sha256 || bytes != ELDEN_VIDEO_FW_BYTES) {
        return 0;
    }
    for (i = 0U; i < 32U; ++i) {
        diff |= (uint32_t)(sha256[i] ^ kEldenVideoFwSha256[i]);
    }
    return diff == 0U ? 1 : 0;
}

int elden_video_try_lock_word(volatile uint32_t *word, uint32_t tag) {
    uint32_t expected = 0U;
    if (!word || tag == 0U) {
        return 0;
    }
    return __atomic_compare_exchange_n(word, &expected, tag, 0,
                                       __ATOMIC_ACQUIRE, __ATOMIC_RELAXED) ? 1 : 0;
}

int elden_video_unlock_word(volatile uint32_t *word, uint32_t tag) {
    uint32_t expected = tag;
    if (!word || tag == 0U) {
        return 0;
    }
    return __atomic_compare_exchange_n(word, &expected, 0U, 0,
                                       __ATOMIC_RELEASE, __ATOMIC_RELAXED) ? 1 : 0;
}

static uint32_t elden_video_probe_shared_lock(volatile uint32_t *word) {
    uint32_t cur = 0U;
    if (!word) {
        return 0U;
    }
    cur = __atomic_load_n(word, __ATOMIC_ACQUIRE);
    if (cur != 0U) {
        /* Another subsystem already holds the lock; never steal or spin in boot gate. */
        return (cur == ELDEN_VIDEO_LOCK_TAG_A830 ||
                cur == ELDEN_VIDEO_LOCK_TAG_POWR ||
                cur == ELDEN_VIDEO_LOCK_TAG_VIDE) ? 1U : 0U;
    }
    if (!elden_video_try_lock_word(word, ELDEN_VIDEO_LOCK_TAG_VIDE)) {
        return 1U;
    }
    return elden_video_unlock_word(word, ELDEN_VIDEO_LOCK_TAG_VIDE) ? 1U : 0U;
}

void elden_video_run_gate_selftest(uint32_t boot_arg_enabled,
                                   volatile uint32_t *rpmh_drv2_owner,
                                   volatile uint32_t *scm_owner,
                                   volatile uint32_t *mm_votes_owner,
                                   EldenVideoGateStatus *out) {
    uint8_t bad_sha[32];
    size_t i = 0U;
    uint32_t contract_ok = 0U;
    uint32_t pas_isolated = 0U;
    uint32_t fw_pin_ok = 0U;
    uint32_t rpmh_ok = 0U;
    uint32_t scm_ok = 0U;
    uint32_t mm_ok = 0U;

    if (!out) {
        return;
    }

    contract_ok = (ELDEN_VIDEO_IRIS_MMIO_BASE == 0x0AA00000ULL &&
                   ELDEN_VIDEO_IRIS_MMIO_BYTES == 0x000F0000U &&
                   ELDEN_VIDEO_IRIS_GIC_INTID == (ELDEN_VIDEO_IRIS_SPI + 32U) &&
                   ELDEN_VIDEO_CC_MMIO_BASE == 0x0AAF0000ULL &&
                   ELDEN_VIDEO_SMMU_BASE == 0x15000000ULL &&
                   ELDEN_VIDEO_SMMU_SID_0 == 0x1940U &&
                   ELDEN_VIDEO_SMMU_SID_1 == 0x1947U &&
                   ELDEN_VIDEO_CARVEOUT_BASE == 0x9C300000ULL &&
                   ELDEN_VIDEO_CARVEOUT_BYTES == 0x00800000U &&
                   ELDEN_VIDEO_MMCX_DISPLAY_FLOOR == 0x140U) ? 1U : 0U;

    pas_isolated = (ELDEN_VIDEO_PAS_ID == 9U &&
                    ELDEN_VIDEO_PAS_ID != ELDEN_VIDEO_ADSP_PAS_0 &&
                    ELDEN_VIDEO_PAS_ID != ELDEN_VIDEO_ADSP_PAS_1 &&
                    ELDEN_VIDEO_PAS_ID != ELDEN_VIDEO_GPU_PAS_ID) ? 1U : 0U;

    for (i = 0U; i < 32U; ++i) {
        bad_sha[i] = kEldenVideoFwSha256[i];
    }
    bad_sha[31] ^= 0x01U;

    fw_pin_ok = (elden_video_verify_fw_pin(ELDEN_VIDEO_FW_BYTES, kEldenVideoFwSha256) == 1 &&
                 elden_video_verify_fw_pin(ELDEN_VIDEO_FW_BYTES, bad_sha) == 0 &&
                 elden_video_verify_fw_pin(ELDEN_VIDEO_FW_BYTES - 1U, kEldenVideoFwSha256) == 0) ? 1U : 0U;

    rpmh_ok = elden_video_probe_shared_lock(rpmh_drv2_owner);
    scm_ok  = elden_video_probe_shared_lock(scm_owner);
    mm_ok   = elden_video_probe_shared_lock(mm_votes_owner);

    out->boot_arg_enabled = boot_arg_enabled ? 1U : 0U;
    out->contract_ok      = contract_ok;
    out->fw_pin_ok        = fw_pin_ok;
    out->pas_isolated     = pas_isolated;
    out->rpmh_lock_ok     = rpmh_ok;
    out->scm_lock_ok      = scm_ok;
    out->mm_votes_ok      = mm_ok;
    out->mmio_writes      = 0U;
    out->fw_bytes         = ELDEN_VIDEO_FW_BYTES;
    out->mmcx_floor       = ELDEN_VIDEO_MMCX_DISPLAY_FLOOR;
    out->ok               = (contract_ok && pas_isolated && fw_pin_ok &&
                             rpmh_ok && scm_ok && mm_ok) ? 1U : 0U;
    out->active           = (out->ok && out->boot_arg_enabled) ? 1U : 0U;
}
