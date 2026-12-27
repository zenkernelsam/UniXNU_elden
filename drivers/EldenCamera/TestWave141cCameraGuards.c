#include <assert.h>
#include <stdio.h>
#include "Gt9764Focus.h"
#include "Wl2868cRailGuard.h"

typedef struct {
    int writes;
    uint32_t last_dac;
    bool fail_next;
    uint32_t hw_pos;
} FakeVcm;

static int vcm_write(void *ctx, const uint8_t *buf, uint32_t len) {
    FakeVcm *v = (FakeVcm *)ctx;
    if (v->fail_next) { v->fail_next = false; return -5; }
    v->writes++;
    if (len == 3U && buf[0] == 0x03U) {
        v->last_dac = ((uint32_t)(buf[1] & 0x03U) << 8) | buf[2];
        v->hw_pos = v->last_dac;
    }
    return 0;
}

static int vcm_read_pos(void *ctx, uint32_t *out_pos) {
    FakeVcm *v = (FakeVcm *)ctx;
    *out_pos = v->hw_pos;
    return 0;
}

int main(void) {
    /* GT9764 init + move + scan + uncertain-pos readback + step-16 park */
    FakeVcm v = {0};
    EldenGt9764Io io = {&v, vcm_write, vcm_read_pos};
    EldenGt9764Focus f;
    elden_gt9764_init(&f, true);
    uint64_t t = 0;
    for (int i = 0; i < 8; ++i) {
        assert(elden_gt9764_step(&f, &io, t) == 0);
        t += 10000U;
    }
    assert(f.state == EldenGt9764Ready && f.position == 0U);
    assert(elden_gt9764_request(&f, 48U));
    assert(elden_gt9764_step(&f, &io, t) == 0 && f.position == 48U);
    t += 25000U;
    assert(elden_gt9764_step(&f, &io, t) == 0 && f.state == EldenGt9764Ready);

    /* Simulate uncertain position then step-16 park to 0 */
    f.position_uncertain = true;
    v.hw_pos = 35U;
    elden_gt9764_stop(&f, true);
    assert(elden_gt9764_step(&f, &io, t) == 0 && f.position == 35U);
    t += 10000U;
    assert(elden_gt9764_step(&f, &io, t) == 0 && f.position == 19U && !f.stopped);
    t += 10000U;
    assert(elden_gt9764_step(&f, &io, t) == 0 && f.position == 3U && !f.stopped);
    t += 10000U;
    assert(elden_gt9764_step(&f, &io, t) == 0 && f.position == 0U && f.stopped);

    /* WL2868C hwLock + ldof1 ON-only guard */
    EldenWl2868cRailGuard g;
    elden_wl2868c_guard_init(&g);
    assert(elden_wl2868c_guard_check_access(&g) == EldenWlGuardErrBusy);
    assert(elden_wl2868c_guard_rail_set(&g, 0U, true) == EldenWlGuardErrBusy);
    assert(elden_wl2868c_guard_lock(&g) == EldenWlGuardOk);
    assert(elden_wl2868c_guard_lock(&g) == EldenWlGuardErrBusy);
    assert(elden_wl2868c_guard_rail_set(&g, ELDEN_WL2868C_LDOF1_INDEX, true) == EldenWlGuardOk);
    assert(elden_wl2868c_guard_rail_set(&g, ELDEN_WL2868C_LDOF1_INDEX, false) == EldenWlGuardErrPerm);
    assert(g.enable_mask & 1U);
    assert(elden_wl2868c_guard_rail_set(&g, 2U, true) == EldenWlGuardOk);
    assert(elden_wl2868c_guard_rail_set(&g, 2U, true) == EldenWlGuardOk);
    assert(elden_wl2868c_guard_rail_set(&g, 2U, false) == EldenWlGuardOk && (g.enable_mask & (1U << 2)));
    assert(elden_wl2868c_guard_rail_set(&g, 2U, false) == EldenWlGuardOk && !(g.enable_mask & (1U << 2)));
    assert(elden_wl2868c_guard_unlock(&g) == EldenWlGuardOk);
    assert(elden_wl2868c_guard_check_access(&g) == EldenWlGuardErrBusy);

    puts("PASS: TestWave141cCameraGuards");
    return 0;
}
