#include <assert.h>
#include <stdio.h>
#include "Aw86937StopGuard.h"

typedef struct {
    uint8_t regs[128];
    uint8_t verify_override;
    bool    use_verify_override;
    int     polls_until_idle;
    int     playcfg3_writes;
    int     go_writes;
    bool    saw_playcfg4_2;
} FakeAw;

static int fake_read(void *ctx, uint8_t reg, uint8_t *val) {
    FakeAw *f = (FakeAw *)ctx;
    if (reg == ELDEN_AW86937_REG_PLAYCFG3 && f->use_verify_override && f->playcfg3_writes > 0) {
        f->use_verify_override = false;
        *val = f->verify_override;
        return 0;
    }
    if (reg == ELDEN_AW86937_REG_GLBRD5) {
        if (f->polls_until_idle > 0) {
            f->polls_until_idle--;
            *val = 0x06U;
        } else {
            *val = 0x00U;
        }
        return 0;
    }
    *val = f->regs[reg];
    return 0;
}

static int fake_write(void *ctx, uint8_t reg, uint8_t val) {
    FakeAw *f = (FakeAw *)ctx;
    if (reg == ELDEN_AW86937_REG_PLAYCFG3) {
        f->playcfg3_writes++;
    }
    if (reg == ELDEN_AW86937_REG_GO) {
        f->go_writes++;
        if (val == 2U) f->saw_playcfg4_2 = true;
    }
    f->regs[reg] = val;
    return 0;
}

static void fake_sleep(void *ctx, uint32_t ms) { (void)ctx; (void)ms; }

int main(void) {
    /* PLAYCFG4=2 strictly rejected */
    assert(elden_aw86937_validate_stop_write(ELDEN_AW86937_REG_GO, 2U) == EldenAwGuardErrBadArg);
    assert(elden_aw86937_validate_stop_write(ELDEN_AW86937_REG_GO, 1U) == EldenAwGuardOk);

    /* Boost voltage cap <= 8500 mV */
    bool clamped = false;
    assert(elden_aw86937_clamp_bst_mv(6000U, &clamped) == 6000U && !clamped);
    assert(elden_aw86937_clamp_bst_mv(8500U, &clamped) == 8500U && !clamped);
    assert(elden_aw86937_clamp_bst_mv(8501U, &clamped) == 8500U && clamped);
    assert(elden_aw86937_clamp_bst_mv(11000U, &clamped) == 8500U && clamped);

    /* Safe STOP sequence writes 0x08[1:0]=3, verifies, writes GO=1, waits standby */
    FakeAw f = {0};
    f.regs[ELDEN_AW86937_REG_PLAYCFG3] = 0xA0U;
    f.polls_until_idle = 3;
    EldenAw86937GuardIo io = {&f, fake_read, fake_write, fake_sleep};
    assert(elden_aw86937_stop_safe(&io, 10U) == EldenAwGuardOk);
    assert(f.regs[ELDEN_AW86937_REG_PLAYCFG3] == 0xA3U);
    assert(f.go_writes == 1 && !f.saw_playcfg4_2);

    /* Failed readback MUST abort before writing GO=1 */
    FakeAw bad = {0};
    bad.regs[ELDEN_AW86937_REG_PLAYCFG3] = 0x00U;
    bad.use_verify_override = true;
    bad.verify_override = 0x00U;
    EldenAw86937GuardIo bad_io = {&bad, fake_read, fake_write, fake_sleep};
    assert(elden_aw86937_stop_safe(&bad_io, 10U) == EldenAwGuardErrIo);
    assert(bad.go_writes == 0);

    /* Timeout when chip never enters standby */
    FakeAw hung = {0};
    hung.polls_until_idle = 100;
    EldenAw86937GuardIo hung_io = {&hung, fake_read, fake_write, fake_sleep};
    assert(elden_aw86937_stop_safe(&hung_io, 5U) == EldenAwGuardErrTimeout);

    /* 60/100 ms watchdog */
    EldenAw86937Wdt wdt = {0};
    elden_aw86937_wdt_start(&wdt, 500U);
    assert(elden_aw86937_wdt_tick(&wdt, 559U) == EldenAwGuardOk);
    assert(elden_aw86937_wdt_tick(&wdt, 560U) == EldenAwGuardSoftStop);
    assert(elden_aw86937_wdt_tick(&wdt, 599U) == EldenAwGuardSoftStop);
    assert(elden_aw86937_wdt_tick(&wdt, 600U) == EldenAwGuardHardStop);
    assert(wdt.hard_latched);
    /* Cannot restart once hard-latched */
    elden_aw86937_wdt_start(&wdt, 700U);
    assert(!wdt.active && elden_aw86937_wdt_tick(&wdt, 701U) == EldenAwGuardHardStop);

    puts("PASS: TestAw86937StopGuard");
    return 0;
}
