/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Wave 41 — ADSP AudioReach Stage 4 Host C11 Tests:
 *   - elden-audio=0 zero-overhead gate (0 calls, 0 channel open, 0 TX)
 *   - PMIC-first steady-state gate (ADSP=13, slave=0x6, QRTR=3, pmic_seq>=1 + settle)
 *   - Set 2 (APM=3) first-hit SPF_READY=1 + bidirectional CLOSE/CLOSE_ACK fence
 *   - Set 2 -> Set 0 -> Set 1 bounded port walk (<= 3/set, <= 9 total, 1 in flight)
 *   - SPF_NOT_READY=0 keeps active port set and retries after 500 ms
 *   - PMIC quarantine, SMP2P kFatal, crash text, GLINK broken fail-closed
 *   - Channel epoch drift & send_epoch(-3) fail-closed + callback epoch filter
 *   - Lock-free SPSC inbox saturation & >512 B malformed RX drop
 *   - Unbypassable hardware silence & zero-write red-line assertions
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "AudioGlinkProbe.h"

static uint32_t g_pass = 0u;
static uint32_t g_fail = 0u;

#define CHECK(cond)                                                              \
    do {                                                                         \
        if (cond) {                                                              \
            g_pass++;                                                            \
        } else {                                                                 \
            g_fail++;                                                            \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
        }                                                                        \
    } while (0)

static uint32_t build_spf_rsp(uint8_t out[28], uint32_t dst_port, uint32_t token, uint32_t spf_status)
{
    EldenGprPacket pkt;
    memset(&pkt, 0, sizeof(pkt));
    pkt.version    = ELDEN_GPR_VERSION;
    pkt.dst_domain = ELDEN_GPR_DOMAIN_APPS;
    pkt.src_domain = ELDEN_GPR_DOMAIN_ADSP;
    pkt.src_port   = ELDEN_GPR_IID_APM;
    pkt.dst_port   = dst_port;
    pkt.token      = token;
    pkt.opcode     = ELDEN_GPR_OP_APM_SPF_STATE;
    uint8_t payload[4] = {
        (uint8_t)(spf_status & 0xffu),
        (uint8_t)((spf_status >> 8) & 0xffu),
        (uint8_t)((spf_status >> 16) & 0xffu),
        (uint8_t)((spf_status >> 24) & 0xffu)
    };
    return elden_gpr_encode(out, 28u, &pkt, payload, 4u);
}

typedef struct {
    bool     owned_api;
    bool     refuse_slot;
    uint64_t now_ms;
    uint32_t open_calls;
    uint32_t sample_calls;
    uint32_t send_calls;
    uint32_t close_calls;
    uint32_t tx_ports[16];
    uint32_t tx_opcodes[16];
    uint32_t tx_lens[16];
    char     opened_name[32];
    uint32_t opened_intent_size;
    uint32_t opened_intent_count;
    int      opened_initiator;
    EldenAudioDspObs obs;
    EldenAudioGlinkCallbackCtx *cb_ctx;

    /* Scenario hooks */
    uint32_t answer_on_port;         /* 0 = never answer (silent drop) */
    uint32_t not_ready_before_ready; /* Return SPF_NOT_READY N times before READY */
    uint32_t quarantine_at_send;     /* Trip PMIC quarantine after Nth send */
    uint32_t drift_epoch_at_send;    /* Mutate ch.epoch after Nth send */
    uint32_t send_err_at_send;       /* Return -3 on Nth send */
    uint32_t fatal_at_send;          /* Set SMP2P kFatal after Nth send */
    bool     closed;
    uint32_t close_polls;
} MockTransport;

static void mock_init(MockTransport *m)
{
    memset(m, 0, sizeof(*m));
    m->owned_api            = true;
    m->now_ms               = 1000ull;
    m->obs.baseline_ready   = true;
    m->obs.adsp_stage       = ELDEN_ADSP_STAGE_CHANNEL;
    m->obs.smp2p_slave      = ELDEN_SMP2P_STEADY_EXPECTED;
    m->obs.glink_flags      = ELDEN_GLINK_STAT_VER_AGREED;
    m->obs.qrtr_stage       = ELDEN_QRTR_STAGE_HELLO;
    m->obs.pmic_enabled     = true;
    m->obs.pmic_state       = ELDEN_PMIC_STAGE_ACTIVE;
    m->obs.pmic_sequence    = 1u;
    m->obs.ch.epoch         = 1u;
    m->obs.ch.connected     = 1u;
}

static bool mock_has_owned_api(void *ctx)
{
    return ((MockTransport *)ctx)->owned_api;
}

static uint64_t mock_now_ms(void *ctx)
{
    return ((MockTransport *)ctx)->now_ms;
}

static void mock_sleep_ms(void *ctx, uint32_t ms)
{
    ((MockTransport *)ctx)->now_ms += (uint64_t)ms;
}

static void mock_sample_obs(void *ctx, void *ch, EldenAudioDspObs *out_obs)
{
    (void)ch;
    MockTransport *m = (MockTransport *)ctx;
    m->sample_calls++;
    *out_obs = m->obs;
}

static void *mock_channel_open(void *ctx, const char *name, uint32_t intent_size,
                               uint32_t intent_count, int initiator,
                               EldenAudioGlinkCallbackCtx *cb_ctx)
{
    MockTransport *m = (MockTransport *)ctx;
    m->open_calls++;
    snprintf(m->opened_name, sizeof(m->opened_name), "%s", name ? name : "");
    m->opened_intent_size  = intent_size;
    m->opened_intent_count = intent_count;
    m->opened_initiator    = initiator;
    m->cb_ctx              = cb_ctx;
    if (m->refuse_slot) {
        return NULL;
    }
    elden_audio_glink_on_state(cb_ctx, m->obs.ch.epoch, 1);
    return (void *)m;
}

static int mock_channel_status(void *ctx, void *ch, EldenAudioChannelSnapshot *out_st)
{
    (void)ch;
    MockTransport *m = (MockTransport *)ctx;
    if (m->closed) {
        m->close_polls++;
        m->obs.ch.closing     = 1u;
        m->obs.ch.close_sent  = 1u;
        m->obs.ch.close_acked = 1u;
        if (m->close_polls >= 2u) {
            m->obs.ch.peer_closed = 1u;
            m->obs.ch.fenced      = 1u;
            m->obs.ch.connected   = 0u;
        }
    }
    *out_st = m->obs.ch;
    return 0;
}

static int mock_channel_send_epoch(void *ctx, void *ch, uint32_t epoch,
                                   const void *data, uint32_t length)
{
    (void)ch;
    MockTransport *m = (MockTransport *)ctx;
    uint32_t idx = m->send_calls;
    m->send_calls++;

    EldenGprPacket pkt;
    memset(&pkt, 0, sizeof(pkt));
    if (elden_gpr_decode((const uint8_t *)data, length, &pkt) == EldenGprOk && idx < 16u) {
        m->tx_ports[idx]   = pkt.src_port;
        m->tx_opcodes[idx] = pkt.opcode;
        m->tx_lens[idx]    = length;
    }

    if (m->send_err_at_send != 0u && m->send_calls == m->send_err_at_send) {
        return ELDEN_ADSP_SEND_ERR_EPOCH;
    }
    if (epoch != m->obs.ch.epoch) {
        return ELDEN_ADSP_SEND_ERR_EPOCH;
    }
    if (m->quarantine_at_send != 0u && m->send_calls == m->quarantine_at_send) {
        m->obs.pmic_state = ELDEN_PMIC_STAGE_QUARANTINED;
        return 0;
    }
    if (m->drift_epoch_at_send != 0u && m->send_calls == m->drift_epoch_at_send) {
        m->obs.ch.epoch++;
        return 0;
    }
    if (m->fatal_at_send != 0u && m->send_calls == m->fatal_at_send) {
        m->obs.smp2p_slave |= ELDEN_SMP2P_BIT_FATAL;
        return 0;
    }

    if (m->answer_on_port != 0u && pkt.src_port == m->answer_on_port) {
        uint8_t rsp[28];
        uint32_t st = 1u;
        if (m->not_ready_before_ready > 0u) {
            m->not_ready_before_ready--;
            st = 0u;
        }
        uint32_t rlen = build_spf_rsp(rsp, pkt.src_port, pkt.token, st);
        m->now_ms += 25ull;
        elden_audio_glink_on_receive(m->cb_ctx, epoch, rsp, rlen);
    }
    return 0;
}

static int mock_channel_close(void *ctx, void *ch, uint32_t epoch)
{
    (void)ch;
    (void)epoch;
    MockTransport *m = (MockTransport *)ctx;
    m->close_calls++;
    m->closed = true;
    return 0;
}

static EldenAudioGlinkTransportOps make_ops(MockTransport *m)
{
    EldenAudioGlinkTransportOps ops;
    ops.ctx                = m;
    ops.has_owned_api      = mock_has_owned_api;
    ops.now_ms             = mock_now_ms;
    ops.sleep_ms           = mock_sleep_ms;
    ops.sample_obs         = mock_sample_obs;
    ops.channel_open       = mock_channel_open;
    ops.channel_status     = mock_channel_status;
    ops.channel_send_epoch = mock_channel_send_epoch;
    ops.channel_close      = mock_channel_close;
    return ops;
}

static void test_zero_overhead_default_off(void)
{
    EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
    CHECK(cfg.elden_audio == 0u);
    CHECK(cfg.start_port_set == EldenGprPortSetSun);
    CHECK(cfg.try_port_walk == 1u);
    CHECK(!elden_audio_glink_should_start(&cfg));

    /* Gate combinations */
    cfg.elden_audio = 1u;
    cfg.elden_adsp  = 0u;
    CHECK(!elden_audio_glink_should_start(&cfg));
    cfg.elden_adsp  = 1u;
    CHECK(!elden_audio_glink_should_start(&cfg));
    cfg.elden_adsp  = 2u;
    cfg.elden_audio_dsp = 0u;
    CHECK(!elden_audio_glink_should_start(&cfg));
    cfg.elden_audio_dsp = 1u;
    CHECK(elden_audio_glink_should_start(&cfg));
    cfg.elden_audio = 2u;
    CHECK(!elden_audio_glink_should_start(&cfg));

    /* elden-audio=0 must invoke ZERO transport ops (0 alloc, 0 threads, 0 open). */
    MockTransport m;
    mock_init(&m);
    EldenAudioGlinkTransportOps ops = make_ops(&m);
    EldenAudioSpfLink link;
    EldenAudioGlinkCallbackCtx cb;
    memset(&link, 0xA5, sizeof(link));
    cfg = elden_audio_glink_default_config();
    cfg.elden_adsp = 2u;
    CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);
    CHECK(m.sample_calls == 0u);
    CHECK(m.open_calls == 0u);
    CHECK(m.send_calls == 0u);
    CHECK(m.close_calls == 0u);
}

static void test_pmic_first_steady_gate(void)
{
    EldenAudioDspGuard g;
    elden_audio_guard_init(&g, 5000u);

    EldenAudioDspObs obs;
    memset(&obs, 0, sizeof(obs));
    obs.baseline_ready = true;
    obs.adsp_stage     = 12; /* Not StChannel yet */
    obs.smp2p_slave    = ELDEN_SMP2P_STEADY_EXPECTED;
    obs.qrtr_stage     = ELDEN_QRTR_STAGE_HELLO;
    obs.pmic_enabled   = true;
    obs.pmic_state     = ELDEN_PMIC_STAGE_ACTIVE;
    obs.pmic_sequence  = 0u; /* No coherent battery snapshot yet */
    obs.ch.connected   = 1u;
    obs.ch.epoch       = 7u;

    CHECK(elden_audio_guard_observe(&g, &obs, 1000ull) == EldenAdgWait);
    CHECK(!g.settle_armed);

    /* ADSP reaches stage 13, but pmic_sequence still 0 -> must wait */
    obs.adsp_stage = ELDEN_ADSP_STAGE_CHANNEL;
    CHECK(elden_audio_guard_observe(&g, &obs, 2000ull) == EldenAdgWait);
    CHECK(!g.settle_armed);

    /* First coherent battery snapshot lands -> settle arms at t=3000 */
    obs.pmic_sequence = 1u;
    CHECK(elden_audio_guard_observe(&g, &obs, 3000ull) == EldenAdgWait);
    CHECK(g.settle_armed);
    CHECK(g.latched_epoch == 7u);

    /* 4999 ms elapsed -> still waiting */
    CHECK(elden_audio_guard_observe(&g, &obs, 7999ull) == EldenAdgWait);
    /* 5000 ms elapsed -> transitions to EldenAdgRun */
    CHECK(elden_audio_guard_observe(&g, &obs, 8000ull) == EldenAdgRun);
    CHECK(g.reason == EldenAdgReasonNone);
}

static void test_set2_first_hit_and_fence(void)
{
    MockTransport m;
    mock_init(&m);
    m.answer_on_port = 3u; /* TB322FC SM8750 Set 2 (APM=3) */

    EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
    cfg.elden_audio = 1u;
    cfg.elden_adsp  = 2u;
    cfg.settle_ms   = 5000u;

    EldenAudioGlinkTransportOps ops = make_ops(&m);
    EldenAudioSpfLink link;
    EldenAudioGlinkCallbackCtx cb;
    CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

    CHECK(strcmp(m.opened_name, ELDEN_AUDIO_GLINK_CHANNEL_NAME) == 0);
    CHECK(m.opened_intent_size == 512u);
    CHECK(m.opened_intent_count == 20u);
    CHECK(m.opened_initiator == 0);
    CHECK(m.open_calls == 1u);
    CHECK(m.send_calls == 1u);
    CHECK(m.tx_ports[0] == 3u);
    CHECK(m.tx_opcodes[0] == ELDEN_GPR_OP_APM_GET_SPF_STATE);
    CHECK(m.tx_lens[0] == 24u);

    CHECK(link.state == EldenAlReady);
    CHECK(link.spf_ready);
    CHECK(link.active_set == EldenGprPortSetSun);
    CHECK(link.active_src_port == 3u);
    CHECK(link.total_queries == 1u);
    CHECK(link.total_answers == 1u);
    CHECK(link.total_timeouts == 0u);
    CHECK(link.close_state == EldenCloseFenced);
    CHECK(link.close_sent == 1u && link.close_acked == 1u && link.peer_closed == 1u && link.fenced == 1u);
    CHECK(m.close_calls == 1u);
    CHECK(elden_audio_stage4_verify_safety_lock(&link.safety));

    /* Verify telemetry word layout */
    uint32_t w = elden_audio_glink_word;
    CHECK((w & 0xfu) == EldenAlReady);
    CHECK(((w >> 4) & 0xfu) == EldenAdgReasonNone);
    CHECK(((w >> 8) & 0xfu) == (uint32_t)EldenGprPortSetSun);
    CHECK(((w >> 12) & 0xfu) == 1u);
    CHECK(((w >> 16) & 0xffu) == 1u);
    CHECK(((w >> 24) & 0xffu) == 1u);
}

static void test_port_walk_set2_to_set0_to_set1(void)
{
    /* 1) Set 2 silent -> falls back to Set 0 (APM=1) and hits on query #4 */
    {
        MockTransport m;
        mock_init(&m);
        m.answer_on_port = 1u; /* Set 0 */

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlReady);
        CHECK(link.spf_ready);
        CHECK(link.active_set == EldenGprPortSetSm8750);
        CHECK(link.active_src_port == 1u);
        CHECK(link.total_queries == 4u);
        CHECK(link.total_timeouts == 3u);
        CHECK(link.total_answers == 1u);
        CHECK(m.tx_ports[0] == 3u && m.tx_ports[1] == 3u && m.tx_ports[2] == 3u && m.tx_ports[3] == 1u);
        CHECK(link.close_state == EldenCloseFenced);
        CHECK(elden_audio_stage4_verify_safety_lock(&link.safety));
    }

    /* 2) Set 2 & Set 0 silent -> falls back to Set 1 (APM=0x2001) and hits on query #7 */
    {
        MockTransport m;
        mock_init(&m);
        m.answer_on_port = 0x2001u; /* Set 1 */

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlReady);
        CHECK(link.spf_ready);
        CHECK(link.active_set == EldenGprPortSetSheng);
        CHECK(link.active_src_port == 0x2001u);
        CHECK(link.total_queries == 7u);
        CHECK(link.total_timeouts == 6u);
        CHECK(m.tx_ports[0] == 3u && m.tx_ports[3] == 1u && m.tx_ports[6] == 0x2001u);
        CHECK(link.close_state == EldenCloseFenced);
        CHECK(elden_audio_stage4_verify_safety_lock(&link.safety));
    }

    /* 3) All 3 sets silent -> hard-capped at 9 frames total, EldenAlGaveUp + fenced */
    {
        MockTransport m;
        mock_init(&m);
        m.answer_on_port = 0u; /* Silent drop on all sets */

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlGaveUp);
        CHECK(!link.spf_ready);
        CHECK(link.total_queries == 9u);
        CHECK(link.total_timeouts == 9u);
        CHECK(m.send_calls == 9u);
        CHECK(link.guard.reason == EldenAdgReasonExhausted);
        CHECK(link.close_state == EldenCloseFenced);
        CHECK(elden_audio_stage4_verify_safety_lock(&link.safety));
    }

    /* 4) SPF_NOT_READY (0) on Set 2 keeps Set 2 and retries until READY (1) */
    {
        MockTransport m;
        mock_init(&m);
        m.answer_on_port         = 3u;
        m.not_ready_before_ready = 2u;

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlReady);
        CHECK(link.spf_ready);
        CHECK(link.active_set == EldenGprPortSetSun);
        CHECK(link.total_queries == 3u);
        CHECK(link.total_answers == 3u);
        CHECK(link.close_state == EldenCloseFenced);
    }
}

static void test_pmic_quarantine_and_fatal_fail_closed(void)
{
    /* 1) PMIC quarantined during probing -> immediate EldenAlOff + fence */
    {
        MockTransport m;
        mock_init(&m);
        m.quarantine_at_send = 1u;

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlOff);
        CHECK(link.guard.reason == EldenAdgReasonPmicQuarantined);
        CHECK(m.send_calls == 1u);
        CHECK(link.close_state == EldenCloseFenced);
        CHECK(elden_audio_stage4_verify_safety_lock(&link.safety));
    }

    /* 2) SMP2P kFatal during probing -> immediate EldenAlOff + fence */
    {
        MockTransport m;
        mock_init(&m);
        m.fatal_at_send = 1u;

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlOff);
        CHECK(link.guard.reason == EldenAdgReasonFatal);
        CHECK(link.close_state == EldenCloseFenced);
    }

    /* 3) Crash text & GLINK broken direct guard tests */
    {
        EldenAudioDspGuard g;
        EldenAudioDspObs obs;
        memset(&obs, 0, sizeof(obs));
        obs.baseline_ready     = true;
        obs.adsp_stage         = ELDEN_ADSP_STAGE_CHANNEL;
        obs.smp2p_slave        = ELDEN_SMP2P_STEADY_EXPECTED;
        obs.qrtr_stage         = ELDEN_QRTR_STAGE_HELLO;
        obs.crash_text_present = true;
        elden_audio_guard_init(&g, 5000u);
        CHECK(elden_audio_guard_observe(&g, &obs, 1000ull) == EldenAdgOff);
        CHECK(g.reason == EldenAdgReasonCrash);

        obs.crash_text_present = false;
        obs.glink_flags        = ELDEN_GLINK_STAT_BROKEN;
        elden_audio_guard_init(&g, 5000u);
        CHECK(elden_audio_guard_observe(&g, &obs, 1000ull) == EldenAdgOff);
        CHECK(g.reason == EldenAdgReasonGlinkBroken);
    }
}

static void test_epoch_drift_and_send_error_fence(void)
{
    /* 1) Channel epoch changes mid-probe -> immediate EldenAlOff + fence */
    {
        MockTransport m;
        mock_init(&m);
        m.drift_epoch_at_send = 1u;

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlOff);
        CHECK(link.guard.reason == EldenAdgReasonChannelEpochDrift);
        CHECK(m.send_calls == 1u);
        CHECK(link.close_state == EldenCloseFenced);
    }

    /* 2) send_epoch returns -3 -> immediate disarm, zero retry, fenced */
    {
        MockTransport m;
        mock_init(&m);
        m.send_err_at_send = 1u;

        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        cfg.settle_ms   = 5000u;

        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);

        CHECK(link.state == EldenAlOff);
        CHECK(link.guard.reason == EldenAdgReasonChannelEpochDrift);
        CHECK(m.send_calls == 1u);
        CHECK(link.close_state == EldenCloseFenced);
    }

    /* 3) Weak-import absent & slot refused fail-closed */
    {
        MockTransport m;
        mock_init(&m);
        m.owned_api = false;
        EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
        cfg.elden_audio = 1u;
        cfg.elden_adsp  = 2u;
        EldenAudioGlinkTransportOps ops = make_ops(&m);
        EldenAudioSpfLink link;
        EldenAudioGlinkCallbackCtx cb;
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);
        CHECK(link.state == EldenAlOff);
        CHECK(link.guard.reason == EldenAdgReasonNoOwnedApi);
        CHECK(m.open_calls == 0u);

        mock_init(&m);
        m.refuse_slot = true;
        ops = make_ops(&m);
        CHECK(elden_audio_glink_probe_run(&cfg, &ops, &link, &cb) == EldenAudioOk);
        CHECK(link.state == EldenAlOff);
        CHECK(link.guard.reason == EldenAdgReasonSlotRefused);
        CHECK(m.send_calls == 0u);
    }
}

static void test_spsc_callback_and_hardware_safety_locks(void)
{
    /* 1) Lock-free SPSC callback epoch filter, >512 B drop, and ring overflow */
    EldenAudioGlinkCallbackCtx cb;
    elden_audio_glink_cb_init(&cb, NULL, NULL);
    elden_audio_glink_cb_set_active_epoch(&cb, 42u);

    uint8_t dummy[600];
    memset(dummy, 0x5A, sizeof(dummy));
    elden_audio_glink_on_receive(&cb, 41u, dummy, 28u); /* stale epoch */
    CHECK(cb.rx_epoch_mismatch == 1u);
    CHECK(cb.rx_events == 0u);

    elden_audio_glink_on_receive(&cb, 42u, dummy, 513u); /* > 512 B */
    CHECK(cb.rx_too_long == 1u);
    CHECK(cb.rx_events == 0u);

    for (uint32_t i = 0u; i < 20u; ++i) {
        dummy[0] = (uint8_t)i;
        elden_audio_glink_on_receive(&cb, 42u, dummy, 28u);
    }
    CHECK(cb.rx_events == (ELDEN_GPR_INBOX_SLOTS - 1u));
    CHECK(cb.rx_dropped == (20u - (ELDEN_GPR_INBOX_SLOTS - 1u)));

    uint8_t out[64];
    uint32_t drained = 0u;
    while (elden_audio_glink_cb_drain_one(&cb, out, sizeof(out)) == 28u) {
        CHECK(out[0] == (uint8_t)drained);
        drained++;
    }
    CHECK(drained == (ELDEN_GPR_INBOX_SLOTS - 1u));

    /* 2) Strict read-only TX frame allowlist (ONLY 24 B APM_CMD_GET_SPF_STATE) */
    uint8_t frame[128];
    uint32_t n_spf = elden_gpr_build_spf_query(frame, sizeof(frame), 3u, 1u);
    CHECK(n_spf == 24u);
    CHECK(elden_audio_stage4_is_allowed_tx_frame(frame, n_spf));

    uint32_t n_graph = elden_gpr_build_graph_cmd(frame, sizeof(frame), 3u, 2u, ELDEN_GPR_OP_GRAPH_START, 0x1001u);
    CHECK(n_graph > 0u);
    CHECK(!elden_audio_stage4_is_allowed_tx_frame(frame, n_graph));

    uint32_t n_prm = elden_gpr_build_prm_vote(frame, sizeof(frame), 7u, 3u, ELDEN_PRM_HW_CORE_MACRO, true);
    CHECK(n_prm > 0u);
    CHECK(!elden_audio_stage4_is_allowed_tx_frame(frame, n_prm));

    uint32_t n_map = elden_gpr_build_mem_map(frame, sizeof(frame), 3u, 4u, ELDEN_DSP_MEMORY_AUDIO, 0x4000u, 1u);
    CHECK(n_map > 0u);
    CHECK(!elden_audio_stage4_is_allowed_tx_frame(frame, n_map));

    /* 3) Hardware silence & -30 dB dual-layer red-line lock assertions */
    EldenAudioGatePolicy pol = elden_audio_default_locked_policy();
    CHECK(pol.audio_out_enabled == 0u);
    CHECK(!pol.attended_unlock);
    CHECK(!pol.hw_pa_ready);
    CHECK(pol.effective_pa_gain_mb <= ELDEN_AUDIO_PA_MAX_GAIN_MB);

    EldenAudioSpfLink link;
    EldenAudioGlinkBootConfig cfg = elden_audio_glink_default_config();
    CHECK(elden_audio_spf_link_init(&link, &cfg) == EldenAudioOk);
    CHECK(elden_audio_stage4_verify_safety_lock(&link.safety));

    /* Mutating any red-line counter must fail verification */
    EldenAudioStage4SafetyAudit bad = link.safety;
    bad.audio_out_enabled = 1u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.pa_max_gain_mb = -2900;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.haptics_max_gain[0] = 1u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.prm_writes = 1u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.graph_writes = 1u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.dma_writes = 1u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.aw88461_i2c_writes = 1u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
    bad = link.safety;
    bad.spf_tx_frames = 10u;
    CHECK(!elden_audio_stage4_verify_safety_lock(&bad));
}

int main(void)
{
    test_zero_overhead_default_off();
    test_pmic_first_steady_gate();
    test_set2_first_hit_and_fence();
    test_port_walk_set2_to_set0_to_set1();
    test_pmic_quarantine_and_fatal_fail_closed();
    test_epoch_drift_and_send_error_fence();
    test_spsc_callback_and_hardware_safety_locks();

    printf("TestEldenAudioStage4Glink: %u/%u PASS (%u failed)\n",
           g_pass, g_pass + g_fail, g_fail);
    return (g_fail == 0u) ? 0 : 1;
}
