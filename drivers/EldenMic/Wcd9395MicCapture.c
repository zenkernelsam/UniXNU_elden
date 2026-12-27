/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: WCD9395 dual-mic -65 dBFS floor filter + 300 ms HPF settle + R169b helper. */
#include "Wcd9395MicCapture.h"

/* 10-pair TXMACRO decimation filter tuning matching upstream BaldurMicHw.cpp:85-93
 * (attenuates sub-floor idle hiss near -65 dBFS; applied BEFORE enabling TX_DEC). */
static const EldenMicRegPair kEldenDecTuning[ELDEN_MIC_DEC_TUNING_PAIRS] = {
    { 0x00U, 0x00U },
    { 0x04U, 0x00U },
    { 0x08U, 0x00U },
    { 0x0CU, 0x00U },
    { 0x10U, 0x04U },
    { 0x14U, 0x00U },
    { 0x18U, 0x00U },
    { 0x1CU, 0x84U },
    { 0x20U, 0x00U },
    { 0x24U, 0x00U },
};

const EldenMicRegPair *elden_mic_dec_tuning_table(uint32_t *out_count) {
    if (out_count) *out_count = ELDEN_MIC_DEC_TUNING_PAIRS;
    return kEldenDecTuning;
}

uint32_t elden_mic_dec_reg_addr(uint32_t dec_index, uint32_t rel_off) {
    return ELDEN_MIC_TXMACRO_BASE + ELDEN_MIC_DEC_BASE_OFF + (dec_index * ELDEN_MIC_DEC_STRIDE) + rel_off;
}

void elden_mic_hpf_begin(EldenMicHpfState *st, uint32_t orig_path_cfg0, uint64_t now_ms, uint32_t *out_startup_cfg0) {
    if (st) {
        st->active = true;
        st->hpf_settled = false;
        st->saved_path_cfg0 = orig_path_cfg0;
        st->start_ms = now_ms;
    }
    if (out_startup_cfg0) {
        *out_startup_cfg0 = (orig_path_cfg0 & ~ELDEN_MIC_HPF_FIELD_MASK) | ELDEN_MIC_HPF_STARTUP_150HZ;
    }
}

bool elden_mic_hpf_poll_settle(EldenMicHpfState *st, uint64_t now_ms, uint32_t *out_restored_cfg0) {
    if (!st || !st->active || st->hpf_settled) return false;
    if (now_ms < st->start_ms || (now_ms - st->start_ms) < ELDEN_MIC_HPF_SETTLE_MS) {
        return false;
    }
    st->hpf_settled = true;
    if (out_restored_cfg0) *out_restored_cfg0 = st->saved_path_cfg0;
    return true;
}

uint32_t elden_audio_hal_gain_to_hw_pct(int32_t hal_db_x100, bool pcm_pre_attenuated, uint32_t max_pct) {
    if (max_pct == 0U) return 0U;
    if (max_pct > 100U) max_pct = 100U;
    if (hal_db_x100 >= 0) return max_pct;
    /* Top 2 octaves (-12.00 dB..0 dB) keep PA at max_pct when PCM is already scaled. */
    if (pcm_pre_attenuated && hal_db_x100 >= (ELDEN_MIC_PA_HARD_CAP_DB * 100)) {
        return max_pct;
    }
    if (hal_db_x100 <= -6000) return 0U;
    const uint32_t atten_x100 = (uint32_t)(-hal_db_x100);
    const uint32_t scaled = (atten_x100 >= 6000U) ? 0U : (max_pct * (6000U - atten_x100)) / 6000U;
    return (scaled > max_pct) ? max_pct : scaled;
}
