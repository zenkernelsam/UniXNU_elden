/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 16.2A Batch 4 ASan/UBSan test: elden_gpu_ui_floor_sm8750() handles
 * now_ns < ui->last_submit_ns without unsigned underflow. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "drivers/EldenGpu/EldenGpuDcvsPolicy.h"

int main(void) {
    uint32_t mhz[15] = {
        0, 160, 235, 315, 389, 466, 550, 610, 660, 720, 780, 840, 900, 960, 1100
    };
    struct elden_gpu_ui_window ui;
    memset(&ui, 0, sizeof(ui));
    ui.last_submit_ns = 5000000000ULL; /* ahead of now_ns */
    ui.ui_until_ns = 1000000000ULL;

    /* Must not treat wrapped (now_ns - last_submit_ns) as huge elapsed quiet time or crash. */
    uint32_t hz = elden_gpu_ui_floor_sm8750(&ui, mhz, 14U, 1000000ULL, 0U, 1U, 0U, 0ULL, 0, 1);
    assert(hz == mhz[8]); /* ui_until_ns (1s) is active and now_ns < last_submit_ns did not clear it */
    assert(ui.last_submit_ns == 1000000ULL);

    /* Now test on_battery quiet-cut branch with now_ns < last_submit_ns. */
    memset(&ui, 0, sizeof(ui));
    ui.last_submit_ns = 9000000000ULL;
    ui.ui_until_ns = 200000000ULL;
    hz = elden_gpu_ui_floor_sm8750(&ui, mhz, 14U, 100000000ULL, 0U, 0U, 0U, 0ULL, 0, 1);
    assert(hz == mhz[8]); /* ui_until_ns NOT prematurely cleared by underflow */
    assert(ui.ui_until_ns == 200000000ULL);
    printf("PASS: elden_gpu_ui_floor_sm8750 handles now_ns < last_submit_ns cleanly\n");
    return 0;
}
