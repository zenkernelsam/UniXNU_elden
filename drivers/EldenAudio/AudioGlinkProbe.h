/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Wave 41 — ADSP AudioReach Stage 4:
 * Pure-Scalar C11 GLINK ("adsp_apps") Read-Only SPF Handshake Probe.
 *
 * Architectural & Hardware Safety Iron Laws:
 *   - Default-off zero overhead: elden-audio=0 returns immediately (0 alloc,
 *     0 threads, 0 GLINK registrations, 0 packets).
 *   - Starts ONLY when elden-audio==1 && elden-adsp==2 (and elden-audio-dsp!=0).
 *   - Client-only reuse of owned GLINK Slot 4 ("adsp_apps", 20 x 512 B intents,
 *     initiator=0) via AdspChannel.h weak-imported ABI; ZERO edits to
 *     drivers/EldenPmicGlink/ or drivers/EldenMotion/ (SHA256 pins preserved).
 *   - PMIC-first steady-state gate: waits for ADSP stage=13 (StChannel),
 *     SMP2P slave=0x6 (kReady|kHandover, kFatal=0), GLINK not broken,
 *     QRTR stage=3, and (when elden-pmic=1) first coherent battery snapshot
 *     (pmic_state==2, pmic_sequence>=1) + continuous quiet settle window.
 *   - Non-blocking < 50 us DSP-thread callbacks: atomic state/epoch store +
 *     lock-free SPSC copy into static EldenGprInbox (0 IOLog, 0 alloc, 0 locks).
 *   - Bounded TB322FC SM8750 port walk: starts at Set 2 (APM=3, PRM=7 per
 *     sm8750.dtsi), walks Set 2 -> Set 0 (APM=1) -> Set 1 (APM=0x2001),
 *     max 3 queries/set, max 9 frames total, 1 frame in flight (24 B read-only
 *     APM_CMD_GET_SPF_STATE = 0x01001021 ONLY).
 *   - Immediate fail-closed + bidirectional CLOSE/CLOSE_ACK fence shutdown on
 *     kFatal, crash text, GLINK broken, PMIC quarantined, epoch drift, send
 *     error, budget expiry, or probe completion.
 *   - Unbypassable hardware silence lock: -30 dB dual-layer ceiling
 *     (pa_gain_mb <= -3000, PCM >> 5 <= 1023), audio_out=0, max_gain=[0,0],
 *     0 PRM/GRAPH/DMA/AW88461 I2C writes.
 *   - Pure scalar ARM64 C11 (-ffreestanding -mgeneral-regs-only, 0 FP/SIMD,
 *     0 __DATA,__mod_init_func).
 */
#ifndef ELDEN_AUDIO_GLINK_PROBE_H
#define ELDEN_AUDIO_GLINK_PROBE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "AudioGpr.h"
#include "EldenAudioSafetyGate.h"

#ifdef __cplusplus
extern "C" {
#endif

/* On-wire GLINK channel & slot contract (sm8750.dtsi:L2344-2348). */
#define ELDEN_AUDIO_GLINK_CHANNEL_NAME      "adsp_apps"
#define ELDEN_AUDIO_GLINK_LOGICAL_ROLE      "audio_gpr"
#define ELDEN_AUDIO_GLINK_SLOT_INDEX        4u
#define ELDEN_AUDIO_GLINK_INTENT_SIZE       512u
#define ELDEN_AUDIO_GLINK_INTENT_COUNT      20u
#define ELDEN_AUDIO_GLINK_INITIATOR         0

/* ADSP / SMP2P / GLINK / QRTR / PMIC steady-state gate constants. */
#define ELDEN_ADSP_STAGE_CHANNEL            13
#define ELDEN_SMP2P_BIT_FATAL               0x1u
#define ELDEN_SMP2P_BIT_READY               0x2u
#define ELDEN_SMP2P_BIT_HANDOVER            0x4u
#define ELDEN_SMP2P_STEADY_MASK             0x7u
#define ELDEN_SMP2P_STEADY_EXPECTED         0x6u /* kReady | kHandover, kFatal=0 */
#define ELDEN_GLINK_STAT_VER_AGREED         (1u << 14)
#define ELDEN_GLINK_STAT_BROKEN             (1u << 15)
#define ELDEN_QRTR_STAGE_HELLO              3
#define ELDEN_PMIC_STAGE_ACTIVE             2u
#define ELDEN_PMIC_STAGE_QUARANTINED        3u

/* Bounded probe timing & frame limits. */
#define ELDEN_AUDIO_SETTLE_DEFAULT_MS       20000u
#define ELDEN_AUDIO_SETTLE_MIN_MS           5000u
#define ELDEN_AUDIO_SETTLE_MAX_MS           60000u
#define ELDEN_AUDIO_WAIT_DEFAULT_MS         60000u
#define ELDEN_AUDIO_WAIT_MAX_MS             180000u
#define ELDEN_AUDIO_ANSWER_TIMEOUT_MS       1000u
#define ELDEN_AUDIO_RETRY_PAUSE_MS          500u
#define ELDEN_AUDIO_CLOSE_TIMEOUT_MS        2000u
#define ELDEN_AUDIO_MAX_QUERIES_PER_SET     3u
#define ELDEN_AUDIO_MAX_TOTAL_FRAMES        9u
#define ELDEN_AUDIO_TX_FRAME_BYTES          ELDEN_GPR_HEADER_BYTES

/* Hardware silence & zero-write red-line constants. */
#define ELDEN_AUDIO_STAGE4_AUDIO_OUT        0u
#define ELDEN_AUDIO_STAGE4_HAPTICS_LIMITS   0u
#define ELDEN_AUDIO_STAGE4_HAPTICS_MAX_L    0u
#define ELDEN_AUDIO_STAGE4_HAPTICS_MAX_R    0u

/* Owned-channel send error for stale epoch / disconnected (ShengAdsp.h). */
#define ELDEN_ADSP_SEND_ERR_EPOCH           (-3)

/* Guard state machine. */
enum {
    EldenAdgWait = 0,
    EldenAdgRun  = 1,
    EldenAdgOff  = 2
};

/* Guard latch / abort reasons (4-bit field in telemetry word). */
enum {
    EldenAdgReasonNone              = 0,
    EldenAdgReasonFatal             = 1,
    EldenAdgReasonCrash             = 2,
    EldenAdgReasonGlinkBroken       = 3,
    EldenAdgReasonPmicQuarantined   = 4,
    EldenAdgReasonChannelEpochDrift = 5,
    EldenAdgReasonSendError         = 6,
    EldenAdgReasonTimeout           = 7,
    EldenAdgReasonExhausted         = 8,
    EldenAdgReasonOwnerStop         = 9,
    EldenAdgReasonNotEnabled        = 10,
    EldenAdgReasonNoOwnedApi        = 11,
    EldenAdgReasonSlotRefused       = 12
};

/* SPF link state machine (4-bit field in telemetry word). */
enum {
    EldenAlIdle      = 0,
    EldenAlWaitGuard = 1,
    EldenAlProbing   = 2,
    EldenAlReady     = 3,
    EldenAlGaveUp    = 4,
    EldenAlOff       = 5
};

/* Bidirectional CLOSE/CLOSE_ACK fence state. */
enum {
    EldenCloseNone      = 0,
    EldenCloseRequested = 1,
    EldenCloseFenced    = 2,
    EldenCloseTimeout   = 3
};

/* Boot-arg configuration snapshot (parsed once by caller). */
typedef struct {
    uint32_t elden_audio;        /* 0=off (default), 1=Stage 4 read-only probe */
    uint32_t elden_adsp;         /* Must be 2 to enable GLINK probe */
    uint32_t elden_audio_dsp;    /* Default 1; 0 disables GLINK probe */
    uint32_t elden_pmic;         /* 1=require PMIC first coherent battery snapshot */
    int      start_port_set;     /* Default EldenGprPortSetSun (Set 2, APM=3) */
    uint32_t try_port_walk;      /* Default 1 (Set 2 -> Set 0 -> Set 1); 0=pinned */
    uint32_t settle_ms;          /* Clamped [5000, 60000], default 20000 */
    uint32_t wait_budget_ms;     /* Clamped [1000, 180000], default 60000 */
    uint32_t max_queries_per_set;/* Clamped [1, 3], default 3 */
} EldenAudioGlinkBootConfig;

/* Mirrors EldenAdspChannelStatus (AdspChannel.h) without coupling headers. */
typedef struct {
    uint32_t epoch;
    uint32_t connected;
    uint32_t queued;
    uint32_t pumping;
    uint32_t callbacks;
    uint32_t closing;
    uint32_t close_sent;
    uint32_t close_acked;
    uint32_t peer_closed;
    uint32_t fenced;
    int      error;
} EldenAudioChannelSnapshot;

/* Read-only ADSP / QRTR / PMIC / channel observable snapshot. */
typedef struct {
    bool                      baseline_ready;
    int32_t                   adsp_stage;
    uint32_t                  smp2p_slave;
    uint32_t                  glink_flags;
    bool                      crash_text_present;
    int32_t                   qrtr_stage;
    bool                      pmic_enabled;
    uint32_t                  pmic_state;
    uint32_t                  pmic_sequence;
    EldenAudioChannelSnapshot ch;
} EldenAudioDspObs;

/* PMIC-first steady-state & fail-closed guard. */
typedef struct {
    uint32_t state;
    uint32_t reason;
    uint32_t settle_ms;
    uint64_t settle_start_ms;
    bool     settle_armed;
    uint32_t latched_epoch;
    bool     has_latched_epoch;
} EldenAudioDspGuard;

/* Lock-free SPSC callback context (< 50 us non-blocking on "elden-adsp" thread). */
typedef struct {
    volatile uint32_t cb_up;
    volatile uint32_t cb_epoch;
    volatile uint32_t active_epoch;
    volatile uint32_t state_events;
    volatile uint32_t rx_events;
    volatile uint32_t rx_epoch_mismatch;
    volatile uint32_t rx_dropped;
    volatile uint32_t rx_too_long;
    volatile uint32_t wakeups;
    volatile uint32_t spsc_head;
    volatile uint32_t spsc_tail;
    EldenGprInbox     inbox;
    void            (*wake_fn)(void *wake_ctx);
    void             *wake_ctx;
} EldenAudioGlinkCallbackCtx;

/* Unbypassable hardware-silence & zero-write audit counters. */
typedef struct {
    uint8_t  audio_out_enabled;      /* Locked 0 */
    bool     attended_unlock;        /* Locked false */
    bool     hw_pa_ready;            /* Locked false */
    int32_t  pa_max_gain_mb;         /* Locked <= -3000 */
    int16_t  pcm_max_abs;            /* Locked <= 1023 */
    uint8_t  haptics_has_limits;     /* Locked 0 */
    uint8_t  haptics_max_gain[2];    /* Locked {0, 0} */
    uint32_t prm_writes;             /* Locked 0 */
    uint32_t graph_writes;           /* Locked 0 */
    uint32_t dma_writes;             /* Locked 0 */
    uint32_t aw88461_i2c_writes;     /* Locked 0 */
    uint32_t spf_tx_frames;          /* Bounded <= 9, 24 B 0x01001021 only */
    uint32_t non_spf_tx_blocked;     /* Incremented if non-SPF TX ever attempted */
} EldenAudioStage4SafetyAudit;

/* Stage 4 Read-Only SPF Handshake Link state machine. */
typedef struct {
    EldenAudioDspGuard          guard;
    EldenGprSpfProbe            probe;
    EldenAudioStage4SafetyAudit safety;
    uint32_t                    state;
    int                         walk_sets[ELDEN_GPR_PORT_SET_COUNT];
    uint32_t                    walk_count;
    uint32_t                    walk_idx;
    int                         active_set;
    uint32_t                    active_src_port;
    uint32_t                    max_queries_per_set;
    uint32_t                    total_queries;
    uint32_t                    total_answers;
    uint32_t                    total_errors;
    uint32_t                    total_timeouts;
    bool                        in_flight;
    bool                        spf_ready;
    bool                        need_close;
    uint64_t                    probe_start_ms;
    uint64_t                    last_tx_ms;
    uint64_t                    next_tx_allowed_ms;
    uint32_t                    latency_ms;
    uint32_t                    close_state;
    uint32_t                    close_sent;
    uint32_t                    close_acked;
    uint32_t                    peer_closed;
    uint32_t                    fenced;
} EldenAudioSpfLink;

/* Injectable transport ops for both kernel weak-import glue and host C11 tests. */
typedef struct {
    void *ctx;
    bool (*has_owned_api)(void *ctx);
    uint64_t (*now_ms)(void *ctx);
    void (*sleep_ms)(void *ctx, uint32_t ms);
    void (*sample_obs)(void *ctx, void *ch, EldenAudioDspObs *out_obs);
    void *(*channel_open)(void *ctx, const char *name, uint32_t intent_size,
                          uint32_t intent_count, int initiator,
                          EldenAudioGlinkCallbackCtx *cb_ctx);
    int (*channel_status)(void *ctx, void *ch, EldenAudioChannelSnapshot *out_st);
    int (*channel_send_epoch)(void *ctx, void *ch, uint32_t epoch,
                              const void *data, uint32_t length);
    int (*channel_close)(void *ctx, void *ch, uint32_t epoch);
} EldenAudioGlinkTransportOps;

/* Post-mortem telemetry word (matches blueprint bit layout). */
extern volatile uint32_t elden_audio_glink_word;

/* Boot-arg config helpers (default-off zero overhead). */
EldenAudioGlinkBootConfig elden_audio_glink_default_config(void);
bool elden_audio_glink_should_start(const EldenAudioGlinkBootConfig *cfg);

/* PMIC-first steady-state & fail-closed guard. */
void elden_audio_guard_init(EldenAudioDspGuard *g, uint32_t settle_ms);
int  elden_audio_guard_observe(EldenAudioDspGuard *g, const EldenAudioDspObs *obs, uint64_t now_ms);
void elden_audio_guard_trip(EldenAudioDspGuard *g, uint32_t reason);

/* Lock-free SPSC callback ingress (< 50 us non-blocking). */
void elden_audio_glink_cb_init(EldenAudioGlinkCallbackCtx *ctx,
                               void (*wake_fn)(void *), void *wake_ctx);
void elden_audio_glink_cb_set_active_epoch(EldenAudioGlinkCallbackCtx *ctx, uint32_t epoch);
void elden_audio_glink_on_state(void *ctx, uint32_t channel_epoch, int up);
void elden_audio_glink_on_receive(void *ctx, uint32_t channel_epoch,
                                  const uint8_t *data, uint32_t length);
uint32_t elden_audio_glink_cb_drain_one(EldenAudioGlinkCallbackCtx *ctx,
                                        uint8_t *out, uint32_t capacity);

/* Stage 4 Read-Only SPF Link state machine. */
int      elden_audio_spf_link_init(EldenAudioSpfLink *link, const EldenAudioGlinkBootConfig *cfg);
uint32_t elden_audio_spf_link_tick(EldenAudioSpfLink *link, const EldenAudioDspObs *obs,
                                   uint64_t now_ms, uint8_t out_pkt[ELDEN_GPR_HEADER_BYTES]);
void     elden_audio_spf_link_on_send_result(EldenAudioSpfLink *link, int send_rc);
int      elden_audio_spf_link_receive(EldenAudioSpfLink *link, const uint8_t *data,
                                      uint32_t length, uint64_t now_ms);
bool     elden_audio_spf_link_is_terminal(const EldenAudioSpfLink *link);

/* Strict read-only frame & hardware-silence verification. */
bool     elden_audio_stage4_is_allowed_tx_frame(const uint8_t *pkt, uint32_t length);
bool     elden_audio_stage4_verify_safety_lock(const EldenAudioStage4SafetyAudit *audit);

/* Telemetry word packer:
 * bits [3:0] link_state | [7:4] guard_reason | [11:8] active_set |
 * [15:12] spf_ready | [23:16] queries_sent | [31:24] answers_rx */
uint32_t elden_audio_glink_pack_word(const EldenAudioSpfLink *link);

/* Full bounded end-to-end probe runner (with bidirectional CLOSE/CLOSE_ACK fence). */
int elden_audio_glink_probe_run(const EldenAudioGlinkBootConfig *cfg,
                                const EldenAudioGlinkTransportOps *ops,
                                EldenAudioSpfLink *out_link,
                                EldenAudioGlinkCallbackCtx *cb_ctx);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AUDIO_GLINK_PROBE_H */
