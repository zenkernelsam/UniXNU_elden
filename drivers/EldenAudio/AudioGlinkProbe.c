/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Wave 41 — ADSP AudioReach Stage 4:
 * Pure-Scalar C11 GLINK ("adsp_apps") Read-Only SPF Handshake Probe.
 *
 * Zero MMIO, zero I2C, zero PRM/GRAPH/DMA writes, zero dynamic allocation,
 * zero FP/SIMD, zero __DATA,__mod_init_func.
 */
#include "AudioGlinkProbe.h"

volatile uint32_t elden_audio_glink_word = 0u;

static void zero_bytes(void *ptr, size_t n)
{
    uint8_t *b = (uint8_t *)ptr;
    for (size_t i = 0u; i < n; ++i) {
        b[i] = 0u;
    }
}

static void copy_bytes(uint8_t *dst, const uint8_t *src, uint32_t n)
{
    for (uint32_t i = 0u; i < n; ++i) {
        dst[i] = src[i];
    }
}

static uint32_t clamp_u32(uint32_t v, uint32_t lo, uint32_t hi)
{
    if (v < lo) {
        return lo;
    }
    if (v > hi) {
        return hi;
    }
    return v;
}

static void init_safety_audit(EldenAudioStage4SafetyAudit *audit)
{
    zero_bytes(audit, sizeof(*audit));
    audit->audio_out_enabled   = ELDEN_AUDIO_STAGE4_AUDIO_OUT;
    audit->attended_unlock     = false;
    audit->hw_pa_ready         = false;
    audit->pa_max_gain_mb      = ELDEN_AUDIO_PA_MAX_GAIN_MB;
    audit->pcm_max_abs         = ELDEN_AUDIO_PCM_MAX_ABS;
    audit->haptics_has_limits  = ELDEN_AUDIO_STAGE4_HAPTICS_LIMITS;
    audit->haptics_max_gain[0] = ELDEN_AUDIO_STAGE4_HAPTICS_MAX_L;
    audit->haptics_max_gain[1] = ELDEN_AUDIO_STAGE4_HAPTICS_MAX_R;
    audit->prm_writes          = 0u;
    audit->graph_writes        = 0u;
    audit->dma_writes          = 0u;
    audit->aw88461_i2c_writes  = 0u;
    audit->spf_tx_frames       = 0u;
    audit->non_spf_tx_blocked  = 0u;
}

EldenAudioGlinkBootConfig elden_audio_glink_default_config(void)
{
    EldenAudioGlinkBootConfig cfg;
    zero_bytes(&cfg, sizeof(cfg));
    cfg.elden_audio         = 0u; /* Default-off: zero overhead */
    cfg.elden_adsp          = 0u;
    cfg.elden_audio_dsp     = 1u;
    cfg.elden_pmic          = 1u;
    cfg.start_port_set      = EldenGprPortSetSun; /* TB322FC SM8750 Set 2 (APM=3) */
    cfg.try_port_walk       = 1u;                 /* Set 2 -> Set 0 -> Set 1 */
    cfg.settle_ms           = ELDEN_AUDIO_SETTLE_DEFAULT_MS;
    cfg.wait_budget_ms      = ELDEN_AUDIO_WAIT_DEFAULT_MS;
    cfg.max_queries_per_set = ELDEN_AUDIO_MAX_QUERIES_PER_SET;
    return cfg;
}

bool elden_audio_glink_should_start(const EldenAudioGlinkBootConfig *cfg)
{
    if (cfg == NULL) {
        return false;
    }
    if (cfg->elden_audio != 1u) {
        return false;
    }
    if (cfg->elden_adsp != 2u) {
        return false;
    }
    if (cfg->elden_audio_dsp == 0u) {
        return false;
    }
    return true;
}

void elden_audio_guard_init(EldenAudioDspGuard *g, uint32_t settle_ms)
{
    if (g == NULL) {
        return;
    }
    zero_bytes(g, sizeof(*g));
    g->state     = EldenAdgWait;
    g->reason    = EldenAdgReasonNone;
    g->settle_ms = clamp_u32(settle_ms, ELDEN_AUDIO_SETTLE_MIN_MS, ELDEN_AUDIO_SETTLE_MAX_MS);
}

void elden_audio_guard_trip(EldenAudioDspGuard *g, uint32_t reason)
{
    if (g == NULL) {
        return;
    }
    g->state = EldenAdgOff;
    if (g->reason == EldenAdgReasonNone) {
        g->reason = reason;
    }
    g->settle_armed = false;
}

static uint32_t check_fatal_hazards(const EldenAudioDspObs *obs)
{
    if ((obs->smp2p_slave & ELDEN_SMP2P_BIT_FATAL) != 0u) {
        return EldenAdgReasonFatal;
    }
    if (obs->crash_text_present) {
        return EldenAdgReasonCrash;
    }
    if ((obs->glink_flags & ELDEN_GLINK_STAT_BROKEN) != 0u) {
        return EldenAdgReasonGlinkBroken;
    }
    if (obs->pmic_enabled && obs->pmic_state == ELDEN_PMIC_STAGE_QUARANTINED) {
        return EldenAdgReasonPmicQuarantined;
    }
    return EldenAdgReasonNone;
}

static bool adsp_transport_ready(const EldenAudioDspObs *obs)
{
    if (!obs->baseline_ready) {
        return false;
    }
    if (obs->adsp_stage != ELDEN_ADSP_STAGE_CHANNEL) {
        return false;
    }
    if ((obs->smp2p_slave & ELDEN_SMP2P_STEADY_MASK) != ELDEN_SMP2P_STEADY_EXPECTED) {
        return false;
    }
    if (obs->qrtr_stage != ELDEN_QRTR_STAGE_HELLO) {
        return false;
    }
    return true;
}

static bool pmic_gate_satisfied(const EldenAudioDspObs *obs)
{
    if (!obs->pmic_enabled) {
        return true;
    }
    return (obs->pmic_state == ELDEN_PMIC_STAGE_ACTIVE) && (obs->pmic_sequence >= 1u);
}

static bool channel_healthy(const EldenAudioChannelSnapshot *ch)
{
    return (ch->connected != 0u) &&
           (ch->epoch != 0u) &&
           (ch->closing == 0u) &&
           (ch->fenced == 0u) &&
           (ch->error == 0);
}

int elden_audio_guard_observe(EldenAudioDspGuard *g, const EldenAudioDspObs *obs, uint64_t now_ms)
{
    if (g == NULL || obs == NULL) {
        return EldenAdgOff;
    }
    if (g->state == EldenAdgOff) {
        return EldenAdgOff;
    }

    uint32_t hazard = check_fatal_hazards(obs);
    if (hazard != EldenAdgReasonNone) {
        elden_audio_guard_trip(g, hazard);
        return EldenAdgOff;
    }

    if (g->state == EldenAdgRun) {
        if (!adsp_transport_ready(obs)) {
            elden_audio_guard_trip(g, EldenAdgReasonOwnerStop);
            return EldenAdgOff;
        }
        if (!channel_healthy(&obs->ch) ||
            (g->has_latched_epoch && obs->ch.epoch != g->latched_epoch)) {
            elden_audio_guard_trip(g, EldenAdgReasonChannelEpochDrift);
            return EldenAdgOff;
        }
        return EldenAdgRun;
    }

    /* State == EldenAdgWait */
    if (g->settle_armed && g->has_latched_epoch &&
        obs->ch.epoch != 0u && obs->ch.epoch != g->latched_epoch) {
        elden_audio_guard_trip(g, EldenAdgReasonChannelEpochDrift);
        return EldenAdgOff;
    }

    if (!adsp_transport_ready(obs) || !channel_healthy(&obs->ch) || !pmic_gate_satisfied(obs)) {
        g->settle_armed = false;
        return EldenAdgWait;
    }

    if (!g->settle_armed) {
        g->settle_armed      = true;
        g->settle_start_ms   = now_ms;
        g->latched_epoch     = obs->ch.epoch;
        g->has_latched_epoch = true;
    }

    if (now_ms >= g->settle_start_ms &&
        (now_ms - g->settle_start_ms) >= (uint64_t)g->settle_ms) {
        g->state = EldenAdgRun;
        return EldenAdgRun;
    }
    return EldenAdgWait;
}

void elden_audio_glink_cb_init(EldenAudioGlinkCallbackCtx *ctx,
                               void (*wake_fn)(void *), void *wake_ctx)
{
    if (ctx == NULL) {
        return;
    }
    zero_bytes(ctx, sizeof(*ctx));
    elden_gpr_inbox_init(&ctx->inbox);
    ctx->wake_fn  = wake_fn;
    ctx->wake_ctx = wake_ctx;
}

void elden_audio_glink_cb_set_active_epoch(EldenAudioGlinkCallbackCtx *ctx, uint32_t epoch)
{
    if (ctx == NULL) {
        return;
    }
    __atomic_store_n(&ctx->active_epoch, epoch, __ATOMIC_RELEASE);
}

void elden_audio_glink_on_state(void *ctx, uint32_t channel_epoch, int up)
{
    EldenAudioGlinkCallbackCtx *c = (EldenAudioGlinkCallbackCtx *)ctx;
    if (c == NULL) {
        return;
    }
    __atomic_store_n(&c->cb_epoch, channel_epoch, __ATOMIC_RELEASE);
    __atomic_store_n(&c->cb_up, (up != 0) ? 1u : 0u, __ATOMIC_RELEASE);
    (void)__atomic_fetch_add(&c->state_events, 1u, __ATOMIC_RELAXED);
    if (c->wake_fn != NULL) {
        (void)__atomic_fetch_add(&c->wakeups, 1u, __ATOMIC_RELAXED);
        c->wake_fn(c->wake_ctx);
    }
}

void elden_audio_glink_on_receive(void *ctx, uint32_t channel_epoch,
                                  const uint8_t *data, uint32_t length)
{
    EldenAudioGlinkCallbackCtx *c = (EldenAudioGlinkCallbackCtx *)ctx;
    if (c == NULL || data == NULL || length == 0u) {
        return;
    }
    uint32_t expected_epoch = __atomic_load_n(&c->active_epoch, __ATOMIC_ACQUIRE);
    if (expected_epoch != 0u && channel_epoch != expected_epoch) {
        (void)__atomic_fetch_add(&c->rx_epoch_mismatch, 1u, __ATOMIC_RELAXED);
        return;
    }
    if (length > ELDEN_GPR_MAX_PACKET) {
        (void)__atomic_fetch_add(&c->rx_too_long, 1u, __ATOMIC_RELAXED);
        return;
    }

    /* Lock-free SPSC producer write into static EldenGprInbox (< 50 us, 0 locks). */
    uint32_t head = __atomic_load_n(&c->spsc_head, __ATOMIC_RELAXED);
    uint32_t tail = __atomic_load_n(&c->spsc_tail, __ATOMIC_ACQUIRE);
    uint32_t next_head = (head + 1u) % ELDEN_GPR_INBOX_SLOTS;
    if (next_head == tail) {
        (void)__atomic_fetch_add(&c->rx_dropped, 1u, __ATOMIC_RELAXED);
        return;
    }

    copy_bytes(c->inbox.slots[head], data, length);
    c->inbox.lengths[head] = length;
    __atomic_store_n(&c->spsc_head, next_head, __ATOMIC_RELEASE);
    (void)__atomic_fetch_add(&c->rx_events, 1u, __ATOMIC_RELAXED);
    if (c->wake_fn != NULL) {
        (void)__atomic_fetch_add(&c->wakeups, 1u, __ATOMIC_RELAXED);
        c->wake_fn(c->wake_ctx);
    }
}

uint32_t elden_audio_glink_cb_drain_one(EldenAudioGlinkCallbackCtx *ctx,
                                        uint8_t *out, uint32_t capacity)
{
    if (ctx == NULL || out == NULL || capacity == 0u) {
        return 0u;
    }
    uint32_t tail = __atomic_load_n(&ctx->spsc_tail, __ATOMIC_RELAXED);
    uint32_t head = __atomic_load_n(&ctx->spsc_head, __ATOMIC_ACQUIRE);
    if (tail == head) {
        return 0u;
    }
    uint32_t len = ctx->inbox.lengths[tail];
    if (len == 0u || len > ELDEN_GPR_MAX_PACKET || len > capacity) {
        __atomic_store_n(&ctx->spsc_tail, (tail + 1u) % ELDEN_GPR_INBOX_SLOTS, __ATOMIC_RELEASE);
        return 0u;
    }
    copy_bytes(out, ctx->inbox.slots[tail], len);
    __atomic_store_n(&ctx->spsc_tail, (tail + 1u) % ELDEN_GPR_INBOX_SLOTS, __ATOMIC_RELEASE);
    ctx->inbox.taken++;
    return len;
}

static void build_port_walk(EldenAudioSpfLink *link, int start_set, uint32_t try_walk)
{
    if (start_set < 0 || start_set >= ELDEN_GPR_PORT_SET_COUNT) {
        start_set = EldenGprPortSetSun; /* Set 2 (APM=3) */
    }
    link->walk_sets[0] = start_set;
    link->walk_count   = 1u;
    if (try_walk != 0u) {
        /* TB322FC canonical order when starting at Set 2: Set 2 -> Set 0 -> Set 1 */
        static const int kOrderFrom2[3] = {
            EldenGprPortSetSun, EldenGprPortSetSm8750, EldenGprPortSetSheng
        };
        static const int kOrderFrom0[3] = {
            EldenGprPortSetSm8750, EldenGprPortSetSheng, EldenGprPortSetSun
        };
        static const int kOrderFrom1[3] = {
            EldenGprPortSetSheng, EldenGprPortSetSun, EldenGprPortSetSm8750
        };
        const int *ord = kOrderFrom2;
        if (start_set == EldenGprPortSetSm8750) {
            ord = kOrderFrom0;
        } else if (start_set == EldenGprPortSetSheng) {
            ord = kOrderFrom1;
        }
        for (uint32_t i = 0u; i < ELDEN_GPR_PORT_SET_COUNT; ++i) {
            link->walk_sets[i] = ord[i];
        }
        link->walk_count = ELDEN_GPR_PORT_SET_COUNT;
    }
}

static bool activate_walk_slot(EldenAudioSpfLink *link, uint32_t idx)
{
    if (idx >= link->walk_count) {
        return false;
    }
    int set_id = link->walk_sets[idx];
    const EldenGprPortSet *ps = elden_gpr_port_set(set_id);
    if (ps == NULL || ps->apm_port == 0u) {
        return false;
    }
    link->walk_idx        = idx;
    link->active_set      = set_id;
    link->active_src_port = ps->apm_port;
    elden_gpr_spf_init(&link->probe, ps->apm_port, link->max_queries_per_set);
    return true;
}

int elden_audio_spf_link_init(EldenAudioSpfLink *link, const EldenAudioGlinkBootConfig *cfg)
{
    if (link == NULL) {
        return EldenAudioErrBadArg;
    }
    EldenAudioGlinkBootConfig def = elden_audio_glink_default_config();
    const EldenAudioGlinkBootConfig *use = (cfg != NULL) ? cfg : &def;

    zero_bytes(link, sizeof(*link));
    init_safety_audit(&link->safety);
    elden_audio_guard_init(&link->guard, use->settle_ms);
    link->max_queries_per_set = clamp_u32(use->max_queries_per_set, 1u, ELDEN_AUDIO_MAX_QUERIES_PER_SET);
    build_port_walk(link, use->start_port_set, use->try_port_walk);
    if (!activate_walk_slot(link, 0u)) {
        return EldenAudioErrBadArg;
    }
    link->state = EldenAlWaitGuard;
    return EldenAudioOk;
}

bool elden_audio_stage4_is_allowed_tx_frame(const uint8_t *pkt, uint32_t length)
{
    if (pkt == NULL || length != ELDEN_AUDIO_TX_FRAME_BYTES) {
        return false;
    }
    EldenGprPacket decoded;
    if (elden_gpr_decode(pkt, length, &decoded) != EldenGprOk) {
        return false;
    }
    if (decoded.opcode != ELDEN_GPR_OP_APM_GET_SPF_STATE) {
        return false;
    }
    if (decoded.dst_domain != ELDEN_GPR_DOMAIN_ADSP ||
        decoded.src_domain != ELDEN_GPR_DOMAIN_APPS ||
        decoded.dst_port != ELDEN_GPR_IID_APM ||
        decoded.payload_bytes != 0u) {
        return false;
    }
    return true;
}

bool elden_audio_stage4_verify_safety_lock(const EldenAudioStage4SafetyAudit *audit)
{
    if (audit == NULL) {
        return false;
    }
    if (audit->audio_out_enabled != 0u || audit->attended_unlock || audit->hw_pa_ready) {
        return false;
    }
    if (audit->pa_max_gain_mb > ELDEN_AUDIO_PA_MAX_GAIN_MB ||
        audit->pcm_max_abs > ELDEN_AUDIO_PCM_MAX_ABS) {
        return false;
    }
    if (audit->haptics_has_limits != 0u ||
        audit->haptics_max_gain[0] != 0u ||
        audit->haptics_max_gain[1] != 0u) {
        return false;
    }
    if (audit->prm_writes != 0u ||
        audit->graph_writes != 0u ||
        audit->dma_writes != 0u ||
        audit->aw88461_i2c_writes != 0u ||
        audit->non_spf_tx_blocked != 0u) {
        return false;
    }
    if (audit->spf_tx_frames > ELDEN_AUDIO_MAX_TOTAL_FRAMES) {
        return false;
    }
    return true;
}

bool elden_audio_spf_link_is_terminal(const EldenAudioSpfLink *link)
{
    if (link == NULL) {
        return true;
    }
    return (link->state == EldenAlReady) ||
           (link->state == EldenAlGaveUp) ||
           (link->state == EldenAlOff);
}

uint32_t elden_audio_spf_link_tick(EldenAudioSpfLink *link, const EldenAudioDspObs *obs,
                                   uint64_t now_ms, uint8_t out_pkt[ELDEN_GPR_HEADER_BYTES])
{
    if (link == NULL || obs == NULL || out_pkt == NULL) {
        return 0u;
    }
    if (elden_audio_spf_link_is_terminal(link)) {
        return 0u;
    }

    int gstate = elden_audio_guard_observe(&link->guard, obs, now_ms);
    if (gstate == EldenAdgOff) {
        link->state      = EldenAlOff;
        link->in_flight  = false;
        link->need_close = true;
        return 0u;
    }
    if (gstate == EldenAdgWait) {
        link->state = EldenAlWaitGuard;
        return 0u;
    }

    /* Guard is EldenAdgRun. */
    if (link->state == EldenAlIdle || link->state == EldenAlWaitGuard) {
        link->state          = EldenAlProbing;
        link->probe_start_ms = now_ms;
    }

    if (link->in_flight) {
        if (now_ms >= link->last_tx_ms &&
            (now_ms - link->last_tx_ms) >= (uint64_t)ELDEN_AUDIO_ANSWER_TIMEOUT_MS) {
            link->in_flight = false;
            int ev = elden_gpr_spf_timeout(&link->probe);
            link->total_timeouts++;
            link->next_tx_allowed_ms = now_ms + (uint64_t)ELDEN_AUDIO_RETRY_PAUSE_MS;

            if (ev == EldenSpfEvDone) {
                /* Walk to next port set ONLY on silent drop (0 answers, 0 errors). */
                if (link->probe.answers == 0u &&
                    link->probe.errors == 0u &&
                    (link->walk_idx + 1u) < link->walk_count &&
                    link->total_queries < ELDEN_AUDIO_MAX_TOTAL_FRAMES) {
                    (void)activate_walk_slot(link, link->walk_idx + 1u);
                } else {
                    link->state      = EldenAlGaveUp;
                    link->need_close = true;
                    if (link->guard.reason == EldenAdgReasonNone) {
                        link->guard.reason = EldenAdgReasonExhausted;
                    }
                }
            }
        }
        return 0u;
    }

    if (link->total_queries >= ELDEN_AUDIO_MAX_TOTAL_FRAMES) {
        link->state      = EldenAlGaveUp;
        link->need_close = true;
        if (link->guard.reason == EldenAdgReasonNone) {
            link->guard.reason = EldenAdgReasonExhausted;
        }
        return 0u;
    }

    if (link->next_tx_allowed_ms != 0u && now_ms < link->next_tx_allowed_ms) {
        return 0u;
    }

    uint32_t n = elden_gpr_spf_next(&link->probe, out_pkt);
    if (n == 0u) {
        link->state      = EldenAlGaveUp;
        link->need_close = true;
        return 0u;
    }

    /* Unbypassable read-only TX gate: ONLY 24 B APM_CMD_GET_SPF_STATE allowed. */
    if (!elden_audio_stage4_is_allowed_tx_frame(out_pkt, n)) {
        link->safety.non_spf_tx_blocked++;
        elden_audio_guard_trip(&link->guard, EldenAdgReasonOwnerStop);
        link->state      = EldenAlOff;
        link->need_close = true;
        return 0u;
    }

    link->in_flight  = true;
    link->last_tx_ms = now_ms;
    link->total_queries++;
    link->safety.spf_tx_frames++;
    return n;
}

void elden_audio_spf_link_on_send_result(EldenAudioSpfLink *link, int send_rc)
{
    if (link == NULL || send_rc == 0) {
        return;
    }
    link->in_flight = false;
    uint32_t reason = (send_rc == ELDEN_ADSP_SEND_ERR_EPOCH)
                          ? EldenAdgReasonChannelEpochDrift
                          : EldenAdgReasonSendError;
    elden_audio_guard_trip(&link->guard, reason);
    link->state      = EldenAlOff;
    link->need_close = true;
}

int elden_audio_spf_link_receive(EldenAudioSpfLink *link, const uint8_t *data,
                                 uint32_t length, uint64_t now_ms)
{
    if (link == NULL || data == NULL || length == 0u) {
        return EldenSpfEvIgnored;
    }
    if (elden_audio_spf_link_is_terminal(link) || link->state != EldenAlProbing) {
        return EldenSpfEvIgnored;
    }

    int ev = elden_gpr_spf_receive(&link->probe, data, length);
    if (ev == EldenSpfEvIgnored) {
        return ev;
    }

    link->in_flight = false;
    if (ev == EldenSpfEvReady) {
        link->total_answers++;
        link->spf_ready  = true;
        link->state      = EldenAlReady;
        link->need_close = true;
        if (now_ms >= link->probe_start_ms) {
            uint64_t dt = now_ms - link->probe_start_ms;
            link->latency_ms = (dt > 0xffffffffull) ? 0xffffffffu : (uint32_t)dt;
        }
        return ev;
    }
    if (ev == EldenSpfEvNotReady) {
        link->total_answers++;
        link->next_tx_allowed_ms = now_ms + (uint64_t)ELDEN_AUDIO_RETRY_PAUSE_MS;
        return ev;
    }
    if (ev == EldenSpfEvError) {
        link->total_errors++;
        if (link->probe.state == EldenSpfStateGaveUp) {
            link->state      = EldenAlGaveUp;
            link->need_close = true;
            if (link->guard.reason == EldenAdgReasonNone) {
                link->guard.reason = EldenAdgReasonExhausted;
            }
        } else {
            link->next_tx_allowed_ms = now_ms + (uint64_t)ELDEN_AUDIO_RETRY_PAUSE_MS;
        }
        return ev;
    }
    if (ev == EldenSpfEvDone) {
        link->total_answers++;
        link->state      = EldenAlGaveUp;
        link->need_close = true;
        if (link->guard.reason == EldenAdgReasonNone) {
            link->guard.reason = EldenAdgReasonExhausted;
        }
        return ev;
    }
    return ev;
}

uint32_t elden_audio_glink_pack_word(const EldenAudioSpfLink *link)
{
    if (link == NULL) {
        return 0u;
    }
    uint32_t st  = (link->state & 0xfu);
    uint32_t rsn = (link->guard.reason & 0xfu) << 4;
    uint32_t set = ((uint32_t)(link->active_set & 0xf)) << 8;
    uint32_t rdy = (link->spf_ready ? 1u : 0u) << 12;
    uint32_t q   = (link->total_queries & 0xffu) << 16;
    uint32_t a   = (link->total_answers & 0xffu) << 24;
    return st | rsn | set | rdy | q | a;
}

static void publish_word(const EldenAudioSpfLink *link)
{
    uint32_t w = elden_audio_glink_pack_word(link);
    __atomic_store_n(&elden_audio_glink_word, w, __ATOMIC_RELEASE);
}

int elden_audio_glink_probe_run(const EldenAudioGlinkBootConfig *cfg,
                                const EldenAudioGlinkTransportOps *ops,
                                EldenAudioSpfLink *out_link,
                                EldenAudioGlinkCallbackCtx *cb_ctx)
{
    /* Hard zero-overhead default-off gate: elden-audio=0 returns immediately. */
    if (!elden_audio_glink_should_start(cfg)) {
        return EldenAudioOk;
    }
    if (ops == NULL || out_link == NULL || cb_ctx == NULL) {
        return EldenAudioErrBadArg;
    }

    int rc = elden_audio_spf_link_init(out_link, cfg);
    if (rc != EldenAudioOk) {
        return rc;
    }
    elden_audio_glink_cb_init(cb_ctx, NULL, NULL);

    if (ops->has_owned_api == NULL || !ops->has_owned_api(ops->ctx) ||
        ops->now_ms == NULL || ops->sleep_ms == NULL || ops->sample_obs == NULL ||
        ops->channel_open == NULL || ops->channel_status == NULL ||
        ops->channel_send_epoch == NULL || ops->channel_close == NULL) {
        elden_audio_guard_trip(&out_link->guard, EldenAdgReasonNoOwnedApi);
        out_link->state = EldenAlOff;
        publish_word(out_link);
        return EldenAudioOk;
    }

    uint32_t wait_budget_ms = clamp_u32(cfg->wait_budget_ms, 1000u, ELDEN_AUDIO_WAIT_MAX_MS);
    uint64_t t_start = ops->now_ms(ops->ctx);

    /* Phase 1: wait for ADSP/QRTR healthy BEFORE claiming Slot 4 ("adsp_apps"),
     * guaranteeing IPCRTR (Slot 0) & PMIC_RTR_ADSP_APPS (Slot 1) register first. */
    EldenAudioDspObs obs;
    zero_bytes(&obs, sizeof(obs));
    for (;;) {
        uint64_t now = ops->now_ms(ops->ctx);
        ops->sample_obs(ops->ctx, NULL, &obs);
        uint32_t hazard = check_fatal_hazards(&obs);
        if (hazard != EldenAdgReasonNone) {
            elden_audio_guard_trip(&out_link->guard, hazard);
            out_link->state = EldenAlOff;
            publish_word(out_link);
            return EldenAudioOk;
        }
        if (adsp_transport_ready(&obs)) {
            break;
        }
        if (now >= t_start && (now - t_start) >= (uint64_t)wait_budget_ms) {
            elden_audio_guard_trip(&out_link->guard, EldenAdgReasonTimeout);
            out_link->state = EldenAlOff;
            publish_word(out_link);
            return EldenAudioOk;
        }
        ops->sleep_ms(ops->ctx, 50u);
    }

    /* Phase 2: register "adsp_apps" (Slot 4, 20 x 512 B intents, initiator=0). */
    void *ch = ops->channel_open(ops->ctx,
                                 ELDEN_AUDIO_GLINK_CHANNEL_NAME,
                                 ELDEN_AUDIO_GLINK_INTENT_SIZE,
                                 ELDEN_AUDIO_GLINK_INTENT_COUNT,
                                 ELDEN_AUDIO_GLINK_INITIATOR,
                                 cb_ctx);
    if (ch == NULL) {
        elden_audio_guard_trip(&out_link->guard, EldenAdgReasonSlotRefused);
        out_link->state = EldenAlOff;
        publish_word(out_link);
        return EldenAudioOk;
    }

    /* Phase 3: bounded PMIC-first settle + read-only SPF handshake loop. */
    uint8_t rx_buf[ELDEN_GPR_MAX_PACKET];
    uint8_t tx_pkt[ELDEN_GPR_HEADER_BYTES];
    uint32_t seen_epoch = 0u;

    while (!elden_audio_spf_link_is_terminal(out_link)) {
        uint64_t now = ops->now_ms(ops->ctx);

        uint32_t cb_up = __atomic_load_n(&cb_ctx->cb_up, __ATOMIC_ACQUIRE);
        uint32_t cb_ep = __atomic_load_n(&cb_ctx->cb_epoch, __ATOMIC_ACQUIRE);
        if (cb_up != 0u && cb_ep != 0u && seen_epoch == 0u) {
            seen_epoch = cb_ep;
            elden_audio_glink_cb_set_active_epoch(cb_ctx, seen_epoch);
        }

        /* Drain lock-free SPSC inbox. */
        for (;;) {
            uint32_t rx_len = elden_audio_glink_cb_drain_one(cb_ctx, rx_buf, sizeof(rx_buf));
            if (rx_len == 0u) {
                break;
            }
            (void)elden_audio_spf_link_receive(out_link, rx_buf, rx_len, now);
            if (elden_audio_spf_link_is_terminal(out_link)) {
                break;
            }
        }
        if (elden_audio_spf_link_is_terminal(out_link)) {
            break;
        }

        zero_bytes(&obs, sizeof(obs));
        ops->sample_obs(ops->ctx, ch, &obs);
        (void)ops->channel_status(ops->ctx, ch, &obs.ch);
        if (seen_epoch == 0u && obs.ch.connected != 0u && obs.ch.epoch != 0u) {
            seen_epoch = obs.ch.epoch;
            elden_audio_glink_cb_set_active_epoch(cb_ctx, seen_epoch);
        }

        uint32_t tx_len = elden_audio_spf_link_tick(out_link, &obs, now, tx_pkt);
        if (tx_len == ELDEN_AUDIO_TX_FRAME_BYTES) {
            uint32_t tx_epoch = out_link->guard.has_latched_epoch
                                    ? out_link->guard.latched_epoch
                                    : seen_epoch;
            int send_rc = ops->channel_send_epoch(ops->ctx, ch, tx_epoch, tx_pkt, tx_len);
            elden_audio_spf_link_on_send_result(out_link, send_rc);
        }

        publish_word(out_link);
        if (elden_audio_spf_link_is_terminal(out_link)) {
            break;
        }
        if (now >= t_start && (now - t_start) >= (uint64_t)wait_budget_ms) {
            elden_audio_guard_trip(&out_link->guard, EldenAdgReasonTimeout);
            out_link->state      = EldenAlOff;
            out_link->need_close = true;
            break;
        }
        ops->sleep_ms(ops->ctx, 50u);
    }

    /* Phase 4: bidirectional CLOSE / CLOSE_ACK fence shutdown (<= 2000 ms). */
    uint32_t close_epoch = out_link->guard.has_latched_epoch
                               ? out_link->guard.latched_epoch
                               : seen_epoch;
    (void)ops->channel_close(ops->ctx, ch, close_epoch);
    out_link->close_state = EldenCloseRequested;

    uint64_t close_t0 = ops->now_ms(ops->ctx);
    EldenAudioChannelSnapshot cst;
    zero_bytes(&cst, sizeof(cst));
    for (;;) {
        (void)ops->channel_status(ops->ctx, ch, &cst);
        out_link->close_sent  = cst.close_sent;
        out_link->close_acked = cst.close_acked;
        out_link->peer_closed = cst.peer_closed;
        out_link->fenced      = cst.fenced;
        if (cst.fenced != 0u) {
            out_link->close_state = EldenCloseFenced;
            break;
        }
        uint64_t now = ops->now_ms(ops->ctx);
        if (now >= close_t0 && (now - close_t0) >= (uint64_t)ELDEN_AUDIO_CLOSE_TIMEOUT_MS) {
            out_link->close_state = EldenCloseTimeout;
            break;
        }
        ops->sleep_ms(ops->ctx, 20u);
    }

    publish_word(out_link);
    return EldenAudioOk;
}
