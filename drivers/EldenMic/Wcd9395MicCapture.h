/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2 (WCD9395 Dual Mic + R169b — SM8750P / TB322FC adapted):
 *   - RST GPIO strictly pinned to TB322FC GPIO 101 (NEVER Baldur GPIO 161!).
 *   - 10-pair -65 dBFS floor decimation filter table for TXMACRO + 0x800 + 0x80*dec.
 *   - 150 Hz startup HPF + 300 ms HPF settle restore state machine.
 *   - R169b anti-double-attenuation gain conversion helper (pure math only).
 *
 * ZERO Baldur AW882xx / PMH010x rails. Keeps elden-audio=0 and AW88461 -20/-12 dB
 * hard locks completely untouched. Wcd9395MicProbe.c remains read-only Phase 1.
 */
#ifndef ELDEN_WCD9395_MIC_CAPTURE_H
#define ELDEN_WCD9395_MIC_CAPTURE_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_MIC_CAPTURE_WCD_RST_GPIO 101U
#define ELDEN_MIC_TXMACRO_BASE         0x06AE0000U
#define ELDEN_MIC_DEC_BASE_OFF         0x0800U
#define ELDEN_MIC_DEC_STRIDE           0x0080U
#define ELDEN_MIC_DEC_TUNING_PAIRS     10U
#define ELDEN_MIC_HPF_SETTLE_MS        300U
#define ELDEN_MIC_HPF_STARTUP_150HZ    (2U << 5)
#define ELDEN_MIC_HPF_FIELD_MASK       (7U << 5)
#define ELDEN_MIC_PA_HARD_CAP_DB       (-12)

typedef struct {
    uint32_t offset;
    uint32_t value;
} EldenMicRegPair;

typedef struct {
    bool     active;
    bool     hpf_settled;
    uint32_t saved_path_cfg0;
    uint64_t start_ms;
} EldenMicHpfState;

const EldenMicRegPair *elden_mic_dec_tuning_table(uint32_t *out_count);
uint32_t elden_mic_dec_reg_addr(uint32_t dec_index, uint32_t rel_off);

void elden_mic_hpf_begin(EldenMicHpfState *st, uint32_t orig_path_cfg0, uint64_t now_ms, uint32_t *out_startup_cfg0);
/* Returns true once 300 ms have elapsed and populates *out_restored_cfg0. */
bool elden_mic_hpf_poll_settle(EldenMicHpfState *st, uint64_t now_ms, uint32_t *out_restored_cfg0);

/* R169b anti-double-attenuation: keeps PA at max_pct for top 2 octaves (-12 dB)
 * when HAL already attenuates PCM, preventing double volume drop. Hard-capped to <= max_pct. */
uint32_t elden_audio_hal_gain_to_hw_pct(int32_t hal_db_x100, bool pcm_pre_attenuated, uint32_t max_pct);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_WCD9395_MIC_CAPTURE_H */
