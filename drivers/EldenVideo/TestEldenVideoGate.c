/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * TestEldenVideoGate.c - Host C11 unit test for EldenVideoGate.c.
 * Compile: clang -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined
 *          TestEldenVideoGate.c EldenVideoGate.c -o TestEldenVideoGate
 */
#include <assert.h>
#include <stdio.h>
#include "EldenVideoGate.h"

int main(void) {
    volatile uint32_t rpmh_owner = 0U;
    volatile uint32_t scm_owner = 0U;
    volatile uint32_t mm_owner = 0U;
    EldenVideoGateStatus st;

    /* 1. Default boot (elden-video=0): dormant, 0 MMIO writes, all gates PASS. */
    elden_video_run_gate_selftest(0U, &rpmh_owner, &scm_owner, &mm_owner, &st);
    assert(st.ok == 1U);
    assert(st.boot_arg_enabled == 0U);
    assert(st.active == 0U);
    assert(st.mmio_writes == 0U);
    assert(st.contract_ok == 1U);
    assert(st.fw_pin_ok == 1U);
    assert(st.pas_isolated == 1U);
    assert(st.rpmh_lock_ok == 1U);
    assert(st.scm_lock_ok == 1U);
    assert(st.mm_votes_ok == 1U);
    assert(st.fw_bytes == 2392776U);
    assert(st.mmcx_floor == 0x140U);
    assert(rpmh_owner == 0U && scm_owner == 0U && mm_owner == 0U);

    /* 2. Opt-in boot (elden-video=1): arms active=1 cleanly. */
    elden_video_run_gate_selftest(1U, &rpmh_owner, &scm_owner, &mm_owner, &st);
    assert(st.ok == 1U);
    assert(st.boot_arg_enabled == 1U);
    assert(st.active == 1U);
    assert(st.mmio_writes == 0U);

    /* 3. Contention safety: lock held by A830/POWR is never stolen or clobbered. */
    rpmh_owner = ELDEN_VIDEO_LOCK_TAG_POWR;
    scm_owner  = ELDEN_VIDEO_LOCK_TAG_A830;
    elden_video_run_gate_selftest(0U, &rpmh_owner, &scm_owner, &mm_owner, &st);
    assert(st.ok == 1U);
    assert(rpmh_owner == ELDEN_VIDEO_LOCK_TAG_POWR);
    assert(scm_owner == ELDEN_VIDEO_LOCK_TAG_A830);
    assert(elden_video_try_lock_word(&rpmh_owner, ELDEN_VIDEO_LOCK_TAG_VIDE) == 0);
    assert(elden_video_unlock_word(&rpmh_owner, ELDEN_VIDEO_LOCK_TAG_VIDE) == 0);
    assert(elden_video_unlock_word(&rpmh_owner, ELDEN_VIDEO_LOCK_TAG_POWR) == 1);
    assert(rpmh_owner == 0U);

    /* 4. Null lock pointers fail closed. */
    elden_video_run_gate_selftest(1U, NULL, &scm_owner, &mm_owner, &st);
    assert(st.ok == 0U && st.active == 0U && st.rpmh_lock_ok == 0U);

    printf("W52S1_ELDEN_VIDEO_GATE_HOST_TEST_PASS\n");
    return 0;
}
