/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host C11 unit tests for Wave 40 Patch #01:
 *   - EldenDspMemory.h (Wave 36 SMMU 4/4 readiness + CDSP 0x9da00000 WC slices)
 *   - AudioPcm.{h,c} (elden-audio=0/1/2 gating + Null transport welded with
 *     elden_audio_gate_process_frame() forced mute, audio_out=0, 0 I2C writes)
 *   - Pure-scalar ring/timing/control helpers (0 FP/SIMD, 0 __mod_init_func)
 */
#include "AudioPcm.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(cond) do { \
    g_checks++; \
    if (!(cond)) { \
        g_failures++; \
        fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    } \
} while (0)

static void test_dsp_memory_and_smmu_contract(void) {
    CHECK(elden_dsp_memory_layout_valid());
    CHECK(ELDEN_DSP_MEMORY_BASE == 0x9d200000ull);
    CHECK(ELDEN_DSP_MEMORY_END == 0x9eb00000ull);
    CHECK(ELDEN_DSP_MEMORY_AUDIO == 0x9da00000ull);
    CHECK(ELDEN_DSP_MEMORY_AUDIO_PLAY == 0x9da00000ull);
    CHECK(ELDEN_DSP_MEMORY_AUDIO_CAP == 0x9da10000ull);
    CHECK(ELDEN_DSP_PA_WITH_SID(ELDEN_DSP_MEMORY_AUDIO_PLAY) == 0x19da00000ull);
    CHECK(ELDEN_DSP_PA_WITH_SID(ELDEN_DSP_MEMORY_AUDIO_CAP) == 0x19da10000ull);

    /* Slice boundary & alignment checks */
    CHECK(elden_dsp_memory_audio_slice_valid(0x9da00000ull, 0x10000ull));
    CHECK(elden_dsp_memory_audio_slice_valid(0x9da10000ull, 0x10000ull));
    CHECK(!elden_dsp_memory_audio_slice_valid(0x9da00000ull, 0ull));          /* zero size */
    CHECK(!elden_dsp_memory_audio_slice_valid(0x9da01000ull, 0x10000ull));    /* not 16K aligned */
    CHECK(!elden_dsp_memory_audio_slice_valid(0x9d200000ull, 0x10000ull));    /* sensors slice, not audio */
    CHECK(!elden_dsp_memory_audio_slice_valid(0x9ea00000ull, 0x10000ull));    /* spare slice, not audio */
    CHECK(!elden_dsp_memory_audio_slice_valid(0x100000000ull, 0x10000ull));   /* >= 4 GiB */

    /* Wave 36 SMMU ADSP 4/4 readiness checks */
    EldenSmmuAdspBypassStatus ok4 = { 4u, 0u, 4u, { 1u, 2u, 3u, 4u }, 0 };
    EldenSmmuAdspBypassStatus partial3 = { 3u, 0x8u, 4u, { 1u, 2u, 3u, 0u }, 0 };
    EldenSmmuAdspBypassStatus bad_err = { 4u, 0u, 4u, { 1u, 2u, 3u, 4u }, -5 };
    EldenSmmuAdspBypassStatus bad_mask = { 4u, 0x1u, 4u, { 1u, 2u, 3u, 4u }, 0 };
    CHECK(elden_dsp_smmu_adsp_ready(&ok4));
    CHECK(!elden_dsp_smmu_adsp_ready(&partial3));
    CHECK(!elden_dsp_smmu_adsp_ready(&bad_err));
    CHECK(!elden_dsp_smmu_adsp_ready(&bad_mask));
    CHECK(!elden_dsp_smmu_adsp_ready(NULL));
}

static void test_stage_parsing_and_stage1_survey(void) {
    CHECK(elden_audio_parse_stage(0u) == ELDEN_AUDIO_STAGE_OFF);
    CHECK(elden_audio_parse_stage(1u) == ELDEN_AUDIO_STAGE_SURVEY);
    CHECK(elden_audio_parse_stage(2u) == ELDEN_AUDIO_STAGE_NULL_DEV);
    CHECK(elden_audio_parse_stage(99u) == ELDEN_AUDIO_STAGE_MAX_P01);

    EldenSmmuAdspBypassStatus ok4 = { 4u, 0u, 4u, { 10u, 11u, 12u, 13u }, 0 };
    EldenAudioStage1Report rep;
    CHECK(elden_audio_stage1_survey(&ok4, 1u, &rep) == EldenAudioOk);
    CHECK(rep.stage_requested == 1u);
    CHECK(rep.stage_effective == 1u);
    CHECK(rep.smmu_adsp_ready == true);
    CHECK(rep.smmu_adsp_ok == 4u);
    CHECK(rep.smmu_adsp_fail_mask == 0u);
    CHECK(rep.smmu_adsp_error == 0);
    CHECK(rep.carveout_valid == true);
    CHECK(rep.audio_carveout_pa == 0x9da00000ull);
    CHECK(rep.play_dma_addr == 0x19da00000ull);
    CHECK(rep.cap_dma_addr == 0x19da10000ull);
    CHECK(rep.gate_locked == true);
    CHECK(rep.audio_out_enabled == 0u);
    CHECK(rep.pa_max_gain_mb == ELDEN_AUDIO_PA_MAX_GAIN_MB);
    CHECK(rep.pa_atten_half_db == ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB);
    CHECK(rep.i2c_writes == 0u);

    /* Missing SMMU status still reports gate_locked=1, smmu_adsp_ready=false, 0 I2C writes */
    CHECK(elden_audio_stage1_survey(NULL, 1u, &rep) == EldenAudioOk);
    CHECK(rep.smmu_adsp_ready == false);
    CHECK(rep.smmu_adsp_error == -19);
    CHECK(rep.gate_locked == true);
    CHECK(rep.i2c_writes == 0u);
    CHECK(elden_audio_stage1_survey(&ok4, 1u, NULL) == EldenAudioErrBadArg);
}

static void test_null_transport_welded_mute_gate(void) {
    elden_pcm_null_reset();
    const EldenPcmTransport *t = elden_pcm_null();
    CHECK(t != NULL);
    CHECK(strcmp(t->name, "elden-null-muted") == 0);
    CHECK(t->running != NULL && t->play != NULL && t->capture != NULL);
    CHECK(t->control != NULL && t->input_control != NULL);

    t->running(t->context, 1, 0);
    t->running(t->context, 1, 1);

    /* Pump full-scale stereo period (240 frames = 480 samples) + multi-chunk (600 frames) */
    int16_t loud[600 * 2];
    for (size_t i = 0u; i < 600u * 2u; ++i) {
        loud[i] = (i & 1u) ? (int16_t)-32768 : (int16_t)32767;
    }
    CHECK(t->play(t->context, loud, 240u) == 240u);
    CHECK(t->play(t->context, loud, 600u) == 600u);
    CHECK(t->play(t->context, NULL, 120u) == 120u);

    /* Capture MUST zero destination buffer and return 0 frames */
    int16_t cap_buf[240];
    for (size_t i = 0u; i < 240u; ++i) cap_buf[i] = 12345;
    CHECK(t->capture(t->context, cap_buf, 240u) == 0u);
    for (size_t i = 0u; i < 240u; ++i) CHECK(cap_buf[i] == 0);

    /* Control changes MUST NOT unlock audio_out or cause I2C writes */
    t->control(t->context, 100, 0);
    t->input_control(t->context, 80, 0);

    EldenPcmNullStats st;
    elden_pcm_null_stats(&st);
    CHECK(st.output_starts == 1u);
    CHECK(st.input_starts == 1u);
    CHECK(st.played_frames == 960ull);
    CHECK(st.zeroed_samples == 960ull * 2ull);
    CHECK(st.gate_locked_calls == 4ull); /* 240 + (480+120) + 120 = 4 chunks */
    CHECK(st.gate_errors == 0ull);
    CHECK(st.audio_out_enabled == 0u);
    CHECK(st.hw_pa_ready == 0u);
    CHECK(st.i2c_writes == 0u);
    CHECK(st.volume_percent == 100 && st.master_mute == 0);
    CHECK(st.input_level_percent == 80 && st.input_mute == 0);

    const EldenAudioGate *gate = elden_pcm_null_gate();
    CHECK(gate != NULL);
    CHECK(!elden_audio_gate_is_armed(gate));
    CHECK(gate->policy.audio_out_enabled == 0u);
    CHECK(!gate->policy.attended_unlock);
    CHECK(gate->policy.enforce_minus30db);
    CHECK(gate->stats.frames_in == 960ull * 2ull);
    CHECK(gate->stats.locked_dropped == 960ull * 2ull);
    CHECK(gate->stats.frames_out == 0ull);
    CHECK(gate->stats.peak_out_abs == 0u);

    t->running(t->context, 0, 0);
    elden_pcm_null_stats(&st);
    CHECK(st.output_running == 0 && st.input_running == 0);
}

static void test_timing_ring_and_scalar_controls(void) {
    CHECK(elden_audio_frames_to_ns(48000ull) == 1000000000ull);
    CHECK(elden_audio_frames_to_ns(240ull) == 5000000ull);
    CHECK(elden_audio_frames_to_ns(480ull) == 10000000ull);

    int16_t ring[16 * 2];
    int16_t src[6 * 2];
    int16_t dst[6 * 2];
    memset(ring, 0, sizeof(ring));
    for (int i = 0; i < 12; ++i) src[i] = (int16_t)(100 + i);
    /* Wrap across end of 16-frame ring starting at frame 13 */
    elden_audio_copy_to_ring(ring, 16u, 13ull, src, 6u, 2u);
    elden_audio_copy_from_ring(dst, ring, 16u, 13ull, 6u, 2u);
    for (int i = 0; i < 12; ++i) CHECK(dst[i] == src[i]);
    elden_audio_zero_ring(ring, 16u, 13ull, 6u, 2u);
    elden_audio_copy_from_ring(dst, ring, 16u, 13ull, 6u, 2u);
    for (int i = 0; i < 12; ++i) CHECK(dst[i] == 0);

    CHECK(elden_audio_control_decode_scalar(ELDEN_AUDIO_CTRL_ID_VOLUME, 0ull) == 0);
    CHECK(elden_audio_control_decode_scalar(ELDEN_AUDIO_CTRL_ID_VOLUME, 100ull) == 100);
    CHECK(elden_audio_control_decode_scalar(ELDEN_AUDIO_CTRL_ID_VOLUME, 101ull) == -1);
    CHECK(elden_audio_control_decode_scalar(ELDEN_AUDIO_CTRL_ID_MUTE, 0ull) == 0);
    CHECK(elden_audio_control_decode_scalar(ELDEN_AUDIO_CTRL_ID_MUTE, 1ull) == 1);
    CHECK(elden_audio_control_decode_scalar(ELDEN_AUDIO_CTRL_ID_MUTE, 2ull) == -1);
    CHECK(elden_audio_control_decode_scalar(99u, 0ull) == -1);
}

int main(void) {
    test_dsp_memory_and_smmu_contract();
    test_stage_parsing_and_stage1_survey();
    test_null_transport_welded_mute_gate();
    test_timing_ring_and_scalar_controls();
    printf("TestEldenAudioStage12: %d checks passed (%d failures), audio_out=0, i2c_writes=0, carveout=0x%llx\n",
           g_checks, g_failures, (unsigned long long)ELDEN_DSP_MEMORY_AUDIO);
    return (g_failures == 0) ? 0 : 1;
}
