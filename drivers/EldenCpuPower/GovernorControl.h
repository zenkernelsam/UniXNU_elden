/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include "EldenCpuFreqPolicy.h"
#include "CpuPerfAccess.h"

/* Single-writer controller. The caller owns the CPUCP channel and supplies
 * atomic stop/readiness requests; it never calls this concurrently. No limits,
 * voltage, suspend, retry or forced channel-clear operation is permitted. */
namespace elden_cpufreq {
enum Phase {Cold, Running, Confirming, Restoring, Stopped, Held, Refused};
enum Failure {None, Configuration, Probe, Capabilities, Readback, Transport,
    Rejected, ConfirmationTimeout, ReadinessLost, InvalidWindow, Clock,FirmwareError};
struct Config {uint32_t capKhz[2];bool bootCeiling;bool screenPolicy=true;bool tolerateTransient=false;bool perfMode=false;};
struct Input {
    bool ready,stop;
    uint32_t touches;
    uint32_t screenState;
    uint32_t thermalCapKhz[2]; /* G14-GB2/M6: 0 = uncapped, else live TSENS passive ceiling in kHz */
    cpufreq::CpuWindow cpu[8];
    uint32_t gpuBusy = 0;      /* Sprint 16B: live GPU submission/busy sequence counter */
    uint32_t heat = 0;         /* Sprint 16B: kGpuHeat* flags */
    uint32_t keyEvents = 0;    /* Sprint 16B: physical key event sequence */
    uint32_t launchProcs = 0;  /* Sprint 16B: app/extension exec sequence */
    uint32_t launchAsks = 0;   /* Sprint 16B: explicit launch boost request sequence */
    uint32_t launchScreen = 0; /* Sprint 16B: launch screen state */
};
struct Control {
    scmi::Perf perf;
    cpufreq::Governor governor;
    Phase phase;
    Failure failure;
    scmi::Result error;
    uint32_t original[2],ceiling[2],requested[2];
    bool dirty[2],restoreAttempted[2],permitSet,stopping;
    uint32_t pendingDomain,pendingTarget,observed,nextDomain;
    bool pendingRestore;
    uint64_t pendingDeadline,nextRead,nextSet[2],lastNow,minimumWindow;
    uint32_t sets,confirmations,restoreSets,restoreConfirmed,windows;
    bool tolerateTransient;
    uint32_t transientErrors,lastErrDomain,lastErrTarget,lastErrKhz;
    uint8_t lastErrMsg,lastErrError;
    int32_t lastErrStatus;
    /* Wave 2: Optional verified SM8750P SCMI FastChannel MMIO (doorbell-free 4B GET/SET). */
    void *fcCtx;
    uint32_t (*fcGet)(void *ctx,unsigned d);
    void (*fcSet)(void *ctx,unsigned d,uint32_t value);
    bool fcActive[2];
    uint32_t fcSets,fcConfirms;
    /* Wave 2 (G14-GB2): Opt-in foreground performance governor profile (elden-cpu-perf=1).
     * Never overrides thermalCapKhz (passive wall) or screen-off caps. */
    bool perfMode;
    uint32_t perfFloor[2];
    uint64_t perfHoldUntil[2];
    /* Goal 14.2-Perf-A: Opt-in asymmetric DVFS (500 us up / 5 ms down) cutting SCMI thrash. */
    bool asymDvfs;
};

/* Goal 14.2-Perf-A: Parameterized thermal profile preserving 45.0 C battery wall.
 *   0 = Legacy safe floor (85 C passive / 102 C emergency)
 *   1 = Daily merge default (90 C passive / 105 C emergency)
 *   2 = Sprint high-burn (98 C passive / 108 C emergency, below 115-120 C HW cutoff) */
struct ThermalProfile {
    uint32_t id;
    int32_t tripMc[4];       /* Stage 1..4 enter thresholds (mC) */
    int32_t hystMc;          /* Hysteresis band (mC) */
    int32_t battMaxMc;       /* Hard battery ceiling (always 45000 mC) */
    uint32_t stageCapKhz[2][5];
};
static inline ThermalProfile thermalProfileFor(uint32_t id) {
    if (id == 2u) {
        /* TB322FC Stock Android 16 live readout: cpu-0/1-* trip0=90 C, trip1=105 C,
         * trip2=118 C, crit=125 C. Keep 98 C onset / 108 C emergency clamp / 45 C
         * battery wall strictly locked, removing the premature 104 C 2.23/3.07 GHz cliff.
         * Stage 2 (102 C) intentionally holds 3.32/4.09 GHz: DOC 120 (2.92/3.80) and DOC 121
         * (2.92/4.09) proved lower 102 C caps regress GB6 (-33/-25 and -31/-77) without
         * preventing HW LMh. Daily merge to main uses ThermalProfile 1 (90/105/45 C). */
        return ThermalProfile{
            2u, {98000, 102000, 105000, 108000}, 3000, 45000,
            {{0u, 3321600u, 3321600u, 2918400u, 1152000u},
             {0u, 4089600u, 4089600u, 3513600u, 1401600u}}
        };
    }
    if (id == 1u) {
        return ThermalProfile{
            1u, {90000, 95000, 100000, 105000}, 3000, 45000,
            {{0u, 3321600u, 2745600u, 1996800u, 1152000u},
             {0u, 3801600u, 3513600u, 2649600u, 1401600u}}
        };
    }
    return ThermalProfile{
        0u, {85000, 90000, 95000, 102000}, 3000, 45000,
        {{0u, 3072000u, 2745600u, 1996800u, 1152000u},
         {0u, 3513600u, 3072000u, 2246400u, 1401600u}}
    };
}
static inline uint32_t profileThermalCap(const ThermalProfile &p, unsigned d, int32_t domMc, uint8_t *ioStage) {
    if (d >= 2u) return 0u;
    const uint8_t cur = ioStage ? *ioStage : 0u;
    const int32_t t1 = (cur >= 1u) ? (p.tripMc[0] - p.hystMc) : p.tripMc[0];
    const int32_t t2 = (cur >= 2u) ? (p.tripMc[1] - p.hystMc) : p.tripMc[1];
    const int32_t t3 = (cur >= 3u) ? (p.tripMc[2] - p.hystMc) : p.tripMc[2];
    const int32_t t4 = (cur >= 4u) ? (p.tripMc[3] - p.hystMc) : p.tripMc[3];
    uint8_t next = 0u;
    if (domMc >= t4) next = 4u;
    else if (domMc >= t3) next = 3u;
    else if (domMc >= t2) next = 2u;
    else if (domMc >= t1) next = 1u;
    if (ioStage) *ioStage = next;
    return p.stageCapKhz[d][next];
}
/* 300 ms TSENS VALID=0 / hotspot-dropout hold filter (never relaxes on glitch). */
struct TsensGlitchFilter {
    static constexpr uint64_t kHoldMs = 300ULL;
    int32_t lastValidMc = 0;
    uint64_t lastValidMs = 0ULL;
    bool hasValid = false;
    uint32_t holdCount = 0u;
};
static inline int32_t tsensFilterUpdate(TsensGlitchFilter *f, bool valid, int32_t sampleMc,
                                        uint64_t nowMs, bool *outFailSafe) {
    if (outFailSafe) *outFailSafe = false;
    if (!f) return valid ? sampleMc : 0;
    if (valid && sampleMc >= -40000 && sampleMc <= 150000) {
        f->lastValidMc = sampleMc;
        f->lastValidMs = nowMs;
        f->hasValid = true;
        return sampleMc;
    }
    ++f->holdCount;
    if (f->hasValid && nowMs >= f->lastValidMs && (nowMs - f->lastValidMs) <= TsensGlitchFilter::kHoldMs) {
        return f->lastValidMc;
    }
    if (outFailSafe) *outFailSafe = true;
    return f->hasValid ? f->lastValidMc : 0;
}
/* Screen-off polling backoff (250 -> 500 -> 1000 ms) vs active 12/20 ms cadence. */
static inline unsigned governorPollIntervalMs(bool screenOff, bool fastMode, bool anyBusy, uint64_t screenOffMs) {
    if (!screenOff) return (fastMode && anyBusy) ? 12u : 20u;
    if (screenOffMs >= 4000ULL) return 1000u;
    if (screenOffMs >= 1000ULL) return 500u;
    return 250u;
}
/* Asymmetric DVFS rate limit: 500 us ramp-up / 5 ms ramp-down (respects slower FW floor). */
static inline uint64_t asymNextSetTicks(uint64_t hz, uint32_t fwRateLimitUs, bool raising) {
    const uint64_t targetUs = raising ? 500ULL : 5000ULL;
    const uint64_t effUs = (fwRateLimitUs > targetUs) ? (uint64_t)fwRateLimitUs : targetUs;
    return (hz * effUs + 999999ULL) / 1000000ULL;
}

static inline bool allowed(const Control *c,uint32_t protocol,uint32_t message){
    return elden_cpu_perf_query(protocol,message)||
        (c&&c->permitSet&&protocol==scmi::kPerf&&message==scmi::kLevelSet);
}
/* Phase 2 (Track B): Smooth 6-stage HA2A1PT2 NCC1 (Prime) passive thermal ladder
 * with asymmetric anti-oscillation dwell (instant step-down to lower freq on heat,
 * bounded 1-stage-per-upDwellMs step-up on cooling).
 * Strictly preserves 85.0 C passive onset and 102.0 C emergency clamp (1401.6 MHz). */
static inline uint32_t primeSmoothThermalCap(int32_t domMc,uint8_t *ioStage,
                                             uint64_t nowMs=0ULL,uint64_t *ioStepMs=nullptr,
                                             uint64_t upDwellMs=0ULL){
    static const uint32_t kPrimeSmoothCap[7]={
        0u, 3801600u, 3513600u, 3072000u, 2649600u, 2246400u, 1401600u
    };
    const uint8_t cur=ioStage?*ioStage:0u;
    const int32_t t1=(cur>=1u)?82000:85000;
    const int32_t t2=(cur>=2u)?85000:88000;
    const int32_t t3=(cur>=3u)?89000:92000;
    const int32_t t4=(cur>=4u)?93000:96000;
    const int32_t t5=(cur>=5u)?96000:99000;
    const int32_t t6=(cur>=6u)?99000:102000;
    uint8_t next=0u;
    if(domMc>=t6)next=6u;
    else if(domMc>=t5)next=5u;
    else if(domMc>=t4)next=4u;
    else if(domMc>=t3)next=3u;
    else if(domMc>=t2)next=2u;
    else if(domMc>=t1)next=1u;
    if(upDwellMs>0ULL && ioStepMs){
        if(next>cur){
            *ioStepMs=nowMs;
        }else if(next<cur){
            if(nowMs<*ioStepMs || (nowMs-*ioStepMs)<upDwellMs){
                next=cur;
            }else{
                next=(uint8_t)(cur-1u);
                *ioStepMs=nowMs;
            }
        }
    }
    if(ioStage)*ioStage=next;
    return kPrimeSmoothCap[next];
}
/* Phase 2 (Track B/C opt-in: elden-silver-smooth=1): Smooth 5-stage HA2A1PT2 NCC0 (Silver)
 * ladder preserving 85.0 C passive onset and 102.0 C emergency clamp (1200 MHz). */
static inline uint32_t silverSmoothThermalCap(int32_t domMc,uint8_t *ioStage,
                                              uint64_t nowMs=0ULL,uint64_t *ioStepMs=nullptr,
                                              uint64_t upDwellMs=0ULL){
    static const uint32_t kSilverSmoothCap[6]={
        0u, 3321600u, 3072000u, 2745600u, 2227200u, 1152000u
    };
    const uint8_t cur=ioStage?*ioStage:0u;
    const int32_t t1=(cur>=1u)?82000:85000;
    const int32_t t2=(cur>=2u)?86000:89000;
    const int32_t t3=(cur>=3u)?90000:93000;
    const int32_t t4=(cur>=4u)?94000:97000;
    const int32_t t5=(cur>=5u)?99000:102000;
    uint8_t next=0u;
    if(domMc>=t5)next=5u;
    else if(domMc>=t4)next=4u;
    else if(domMc>=t3)next=3u;
    else if(domMc>=t2)next=2u;
    else if(domMc>=t1)next=1u;
    if(upDwellMs>0ULL && ioStepMs){
        if(next>cur){
            *ioStepMs=nowMs;
        }else if(next<cur){
            if(nowMs<*ioStepMs || (nowMs-*ioStepMs)<upDwellMs){
                next=cur;
            }else{
                next=(uint8_t)(cur-1u);
                *ioStepMs=nowMs;
            }
        }
    }
    if(ioStage)*ioStage=next;
    return kSilverSmoothCap[next];
}
/* Phase 3 (Wave 3A opt-in: elden-sc-turbo=1/2): MrCashmere-inspired SC/MC workload split.
 * Returns true when Prime is active (>=50%) and Silver is light (avg<25%, <=1 core >=50%),
 * and die temp is strictly below gateMc (default 85.0 C). Exit requires 2 heavy MC windows. */
struct WorkloadSplit {
    bool scActive;
    uint8_t exitStreak;
};
/* Apple Interactive-First Touch Burst Filter:
 * - Short UI taps, swipes, scroll starts, and additional finger-downs (e.g. skill tap)
 *   arm an instant interactive burst window (default 180 ms) for snappy response.
 * - Sustained continuous touch (e.g. MOBA left-thumb joystick held > 180 ms) freezes
 *   the touch sequence passed to both fast-channel wake boost and governorStep() so
 *   Silver/Prime drop to real CPU demand instead of pinning at touch floor all match.
 * - burstMs == 0 acts as an explicit kill-switch (passes raw touch seq through). */
struct TouchBurstState {
    uint32_t lastSeq = 0u;
    uint32_t lastActiveCount = 0u;
    uint32_t passedSeq = 0u;
    uint64_t lastEventAt = 0ULL;
    uint64_t burstUntil = 0ULL;
    uint32_t bursts = 0u;
    uint32_t suppressed = 0u;
};
static inline bool touchBurstFilter(TouchBurstState *st, uint64_t nowTicks, uint64_t hz,
                                    uint32_t seq, uint32_t activeCount,
                                    uint32_t burstMs, uint32_t idleResetMs,
                                    uint32_t *outTouchSeq) {
    if (!st || !outTouchSeq) return false;
    if (burstMs == 0u || hz == 0ULL) {
        st->lastSeq = seq;
        st->lastActiveCount = activeCount;
        st->passedSeq = seq;
        *outTouchSeq = seq;
        return seq != 0u;
    }
    const bool seqChanged = (seq != st->lastSeq);
    const uint64_t idleTicks = (hz * (uint64_t)idleResetMs) / 1000ULL;
    const uint64_t burstTicks = (hz * (uint64_t)burstMs) / 1000ULL;
    const bool idleGap = (st->lastEventAt == 0ULL) ||
                         (nowTicks >= st->lastEventAt && (nowTicks - st->lastEventAt) >= idleTicks);
    const bool newGesture = (activeCount > st->lastActiveCount) ||
                            (seqChanged && st->lastActiveCount == 0u && idleGap);
    if (newGesture) {
        st->burstUntil = nowTicks + burstTicks;
        ++st->bursts;
    }
    if (seqChanged) {
        st->lastSeq = seq;
        st->lastEventAt = nowTicks;
    }
    st->lastActiveCount = activeCount;
    const bool inBurst = (st->burstUntil != 0ULL && nowTicks < st->burstUntil);
    if (inBurst && seqChanged) {
        st->passedSeq = seq;
        *outTouchSeq = seq;
        return true;
    }
    if (!inBurst && seqChanged) {
        ++st->suppressed;
    }
    *outTouchSeq = st->passedSeq;
    return false;
}
static inline bool classifyScTurboMode(const uint8_t busyPct[8],int32_t primeMc,
                                       int32_t gateMc,WorkloadSplit *st){
    if(!busyPct||!st)return false;
    unsigned silverSum=0u,silverHot=0u;
    for(unsigned c=0u;c<6u;++c){
        silverSum+=busyPct[c];
        if(busyPct[c]>=50u)++silverHot;
    }
    const unsigned silverAvg=silverSum/6u;
    const unsigned primeMax=(busyPct[6]>=busyPct[7])?busyPct[6]:busyPct[7];
    const bool mcHeavy=(silverHot>=2u)||(silverAvg>=30u);
    const bool scLook=(primeMax>=50u)&&(silverHot<=1u)&&(silverAvg<25u);
    if(mcHeavy){
        if(++st->exitStreak>=2u){st->scActive=false;st->exitStreak=2u;}
    }else if(scLook){
        st->scActive=true;
        st->exitStreak=0u;
    }else{
        st->exitStreak=0u;
    }
    return st->scActive && (primeMc<gateMc);
}
/* Phase 3 (Wave 3B opt-in: elden-prime-damped=1): Anti-windup damped 6-stage Prime thermal
 * controller inspired by chenyuhao0628 ThermalEnvelope.h (Pitfall #13 85.0 C onset & 102.0 C
 * emergency clamp strictly preserved). */
static inline uint32_t dampedPrimeThermalCap(int32_t domMc,uint8_t *ioStage,
                                             int32_t *ioPrevMc,uint64_t nowMs,
                                             uint64_t *ioStepUpMs,uint64_t *ioRelMs,
                                             uint64_t relCooldownMs=1000ULL){
    static const uint32_t kPrimeCap[7]={
        0u, 3801600u, 3513600u, 3072000u, 2649600u, 2246400u, 1401600u
    };
    const uint8_t cur=ioStage?*ioStage:0u;
    int trend=0; /* -1 dropping, 0 stable, +1 raising */
    if(ioPrevMc){
        if(*ioPrevMc==0){
            *ioPrevMc=domMc;
        }else if(domMc>=*ioPrevMc+500){
            trend=1; *ioPrevMc=domMc;
        }else if(domMc<=*ioPrevMc-500){
            trend=-1; *ioPrevMc=domMc;
        }
    }
    uint8_t next=cur;
    if(domMc>=102000){
        /* Unconditional emergency clamp (1401.6 MHz). */
        next=6u;
        if(ioStepUpMs)*ioStepUpMs=nowMs;
        if(ioRelMs)*ioRelMs=nowMs;
    }else if(domMc>=85000){
        if(ioRelMs)*ioRelMs=nowMs;
        const int32_t excess=domMc-85000;
        if(cur==0u){
            next=(excess>=5000)?2u:1u;
            if(ioStepUpMs)*ioStepUpMs=nowMs;
        }else if(trend<0){
            /* Dropping temperature >= 85 C: hold flat, never release prematurely. */
            next=cur;
        }else if(domMc>=96000){
            if(cur<5u)next=5u;
            if(ioStepUpMs)*ioStepUpMs=nowMs;
        }else if(excess>=5000){
            /* >= 90 C: urgent defense below 95-102 C redline. */
            const uint8_t add=(trend>0)?2u:1u;
            const uint64_t upDwell=250ULL;
            if(!ioStepUpMs||*ioStepUpMs==0ULL||nowMs<*ioStepUpMs||(nowMs-*ioStepUpMs)>=upDwell){
                next=(uint8_t)((cur+add>5u)?5u:(cur+add));
                if(ioStepUpMs)*ioStepUpMs=nowMs;
            }
        }else{
            /* [85, 88) C -> 1000 ms dwell (+1 raising); [88, 90) C -> 500 ms dwell (+1). */
            const uint64_t upDwell=(excess>=3000)?500ULL:1000ULL;
            const bool wantStep=(trend>0)||(excess>=3000);
            const bool dwellOk=!ioStepUpMs||*ioStepUpMs==0ULL||nowMs<*ioStepUpMs||(nowMs-*ioStepUpMs)>=upDwell;
            if(wantStep&&dwellOk&&cur<5u){
                next=(uint8_t)(cur+1u);
                if(ioStepUpMs)*ioStepUpMs=nowMs;
            }
        }
    }else if(domMc>82000){
        /* (82, 85) C deadband: hold equilibrium flat (zero sawtooth!). */
        if(cur>0u&&ioRelMs)*ioRelMs=nowMs;
        next=cur;
    }else if(domMc>=80000){
        /* [80, 82] C inside hysteresis: gentle -1 per relCooldownMs, never on raising. */
        if(cur>0u){
            if(trend>0){
                if(ioRelMs)*ioRelMs=nowMs;
            }else if(!ioRelMs||nowMs<*ioRelMs||(nowMs-*ioRelMs)>=relCooldownMs){
                next=(uint8_t)(cur-1u);
                if(ioRelMs)*ioRelMs=nowMs;
            }
        }
    }else if(domMc>=60000){
        /* [60, 80) C sub-hysteresis: smooth -1 per 500 ms (no bang-bang cliff). */
        if(cur>0u){
            if(trend>0){
                if(ioRelMs)*ioRelMs=nowMs;
            }else if(!ioRelMs||nowMs<*ioRelMs||(nowMs-*ioRelMs)>=500ULL){
                next=(uint8_t)(cur-1u);
                if(ioRelMs)*ioRelMs=nowMs;
            }
        }
    }else{
        /* Deeply cool (< 60 C): clear immediately. */
        next=0u;
        if(ioRelMs)*ioRelMs=nowMs;
    }
    if(ioStage)*ioStage=next;
    return kPrimeCap[next];
}
static inline uint64_t now(const Control *c){return c->perf.channel.io.now(c->perf.channel.io.context);}
static inline bool terminal(const Control *c){return c->phase==Stopped||c->phase==Held||c->phase==Refused;}
static inline void fail(Control *c,Failure failure,scmi::Result result={}){
    if(c->failure==None){c->failure=failure;c->error=result;}
    c->stopping=true;
}
static inline void recordTransient(Control *c,unsigned d,unsigned target,const scmi::Result &r){
    ++c->transientErrors;
    c->lastErrDomain=d;
    c->lastErrTarget=target;
    c->lastErrKhz=(d<2&&target<c->perf.domain[d].count)?c->perf.domain[d].levels[target].khz:0u;
    c->lastErrMsg=r.message;
    c->lastErrError=(uint8_t)r.error;
    c->lastErrStatus=r.status;
}
static inline bool initialize(Control *c,const scmi::Io &io,const Config &cfg,bool ready){
    if(c->phase!=Cold)return false;
    c->tolerateTransient=cfg.tolerateTransient;
    c->perfMode=cfg.perfMode;
    c->perfFloor[0]=c->perfFloor[1]=0u;
    c->perfHoldUntil[0]=c->perfHoldUntil[1]=0ULL;
    if(!ready||!io.now||!io.allowed||!io.allowMessage||!io.read32||!io.write32||!io.ring||
       io.hz<1000000||io.hz>100000000||!io.timeoutMs||io.timeoutMs>30){
        c->phase=Refused;fail(c,Configuration);return false;
    }
    c->perf.channel.io=io;c->lastNow=now(c);c->minimumWindow=cpufreq::ticks(io.hz,8);
    c->perf.channel.sequence=scmi::headerToken(io.read32(io.context,scmi::kHeader));
    scmi::Result r=scmi::probe(&c->perf);
    if(!scmi::ok(r)){c->phase=Refused;fail(c,Probe,r);return false;}
    if(c->perf.domains!=2){c->phase=Refused;fail(c,Capabilities);return false;}
    for(unsigned d=0;d<2;++d){
        const scmi::Domain &domain=c->perf.domain[d];
        const uint32_t maxDomainKhz=domain.count?domain.levels[domain.count-1].khz:0u;
        if(!(domain.flags&scmi::kCanSetLevel)||domain.count<1||domain.rateLimitUs>500000||
           !cfg.capKhz[d]||cfg.capKhz[d]<domain.levels[0].khz||!maxDomainKhz){
            c->phase=Refused;fail(c,Capabilities);return false;
        }
        const uint32_t effectiveCapKhz=cfg.capKhz[d]>maxDomainKhz?maxDomainKhz:cfg.capKhz[d];
        for(unsigned i=0;i<domain.count;++i){
            bool valid=domain.levels[i].khz&&(!i||domain.levels[i-1].khz<domain.levels[i].khz);
            for(unsigned j=0;j<i;++j)if(domain.levels[i].value==domain.levels[j].value)valid=false;
            if(!valid){c->phase=Refused;fail(c,Capabilities);return false;}
        }
        uint32_t raw=0;r=scmi::levelGet(&c->perf,d,&c->original[d],&raw);
        if(!scmi::ok(r)||domain.levels[c->original[d]].value!=raw){
            c->phase=Refused;fail(c,Readback,r);return false;
        }
        c->ceiling[d]=cpufreq::capIndex(domain,effectiveCapKhz);
        if(cfg.bootCeiling&&c->ceiling[d]>c->original[d])c->ceiling[d]=c->original[d];
        c->requested[d]=c->original[d];
    }
    cpufreq::governorInit(&c->governor,c->perf,0,c->original,io.hz,now(c));
    /* Sprint 16B C2: Tighten touch boost to 110 ms and enable 250 ms launch boost for real launch inputs. */
    c->governor.touchMs=110;
    c->governor.launchMs=250;
    c->governor.screenPolicy=cfg.screenPolicy;
    for(unsigned d=0;d<2;++d){
        cpufreq::Domain &domain=c->governor.domain[d];unsigned cap=c->ceiling[d];
        domain.top=cap;domain.count=cap+1;
        /* Sprint 16B C1: Lower idle floor from kDefaultFloor=3 (960/1689.6 MHz) to Stock Android 16 floor
         * (Silver OPP 1 = 556.8 MHz, Prime OPP 0 = 1017.6 MHz). */
        domain.floor=cpufreq::clip(d==0u?1u:0u,cap);
        /* Apple Interactive-First: snappy touch-burst floor (1.55 / 1.85 GHz, gated by
         * TouchBurstState in RuntimeFull8Core.inc to 180 ms per gesture) and lower continuous
         * GPU-frame floor (1.15 / 1.40 GHz) so 60-120 fps light games follow real CPU load. */
        domain.touch=cpufreq::clip(cpufreq::capIndex(c->perf.domain[d],d==0u?1550000u:1850000u),cap);
        domain.gpu=cpufreq::clip(cpufreq::capIndex(c->perf.domain[d],d==0u?1152000u:1401600u),cap);
        domain.launch=cpufreq::clip(domain.launch,cap);
        domain.cap=cpufreq::clip(domain.cap,cap);domain.offCap=cpufreq::clip(domain.offCap,cap);
        if(c->perfMode){
            /* Keep idle floor low (0 -> normal governorStep) to avoid burning battery/thermals
             * at idle; rely on 1-window >=50% busy jump to ceiling + 80 ms hold for bursts. */
            c->perfFloor[d]=0u;
        }
    }
    c->lastNow=now(c);c->phase=Running;return true;
}

/* An acknowledged SET is still pending: Linux's scmi-cpufreq documents that
 * the OPP transition is asynchronous. Only an exact later GET confirms it. */
static inline bool request(Control *c,unsigned d,unsigned target,bool restore){
    if((restore?c->phase!=Restoring:c->phase!=Running)||d>=2||target>=c->perf.domain[d].count||
       (!restore&&(c->stopping||target>c->ceiling[d]))||
       (restore&&(target!=c->original[d]||c->restoreAttempted[d]))){
        fail(c,Configuration);c->phase=Held;return false;
    }
    if(now(c)<c->nextSet[d])return false;
    if(restore)c->restoreAttempted[d]=true;
    bool wasDirty=c->dirty[d];c->dirty[d]=true;
    if(c->fcActive[d]&&c->fcSet){
        const bool raising=(target>c->governor.domain[d].level);
        c->fcSet(c->fcCtx,d,c->perf.domain[d].levels[target].value);
        ++c->sets;++c->fcSets;if(restore)++c->restoreSets;
        uint64_t at=now(c),rate=c->asymDvfs
            ? asymNextSetTicks(c->perf.channel.io.hz,c->perf.domain[d].rateLimitUs,raising)
            : (uint64_t)c->perf.domain[d].rateLimitUs*c->perf.channel.io.hz/1000000;
        const uint64_t minGap=cpufreq::ticks(c->perf.channel.io.hz,c->asymDvfs?(raising?1u:2u):2u);
        if(rate<minGap)rate=minGap;
        c->nextSet[d]=at+rate;
        c->pendingDomain=d;c->pendingTarget=target;c->pendingRestore=restore;c->observed=UINT32_MAX;
        c->pendingDeadline=at+cpufreq::ticks(c->perf.channel.io.hz,500);
        c->nextRead=at+minGap;c->phase=Confirming;return true;
    }
    const bool raising=(target>c->governor.domain[d].level);
    c->permitSet=true;
    scmi::Result result=scmi::levelSet(&c->perf,d,target);
    c->permitSet=false;
    ++c->sets;if(restore)++c->restoreSets;
    uint64_t at=now(c),rate=c->asymDvfs
        ? asymNextSetTicks(c->perf.channel.io.hz,c->perf.domain[d].rateLimitUs,raising)
        : (uint64_t)c->perf.domain[d].rateLimitUs*c->perf.channel.io.hz/1000000;
    c->nextSet[d]=at+rate;
    if(!scmi::ok(result)){
        bool transient=c->tolerateTransient&&!restore&&
            result.error==scmi::kStatus&&
            (result.status==scmi::kInvalidParameters||result.status==scmi::kBusyStatus);
        if(transient){
            recordTransient(c,d,target,result);
            c->dirty[d]=wasDirty;
            c->nextSet[d]=at+cpufreq::ticks(c->perf.channel.io.hz,200);
            c->nextDomain=1u-d;
            return false;
        }
        // NOT_SUPPORTED/INVALID/DENIED/NOT_FOUND/OUT_OF_RANGE/BUSY explicitly
        // reject this request. COMMS/GENERIC/HARDWARE/PROTOCOL errors cannot
        // establish that the clock stayed unchanged, even with a reply.
        bool noExecution=result.error==scmi::kStatus&&result.status>=-6&&result.status<=-1;
        fail(c,noExecution?Rejected:result.error==scmi::kStatus?FirmwareError:Transport,result);
        if(noExecution&&!restore){c->dirty[d]=wasDirty;c->phase=Restoring;}
        else c->phase=Held; // Uncertain/failed restore: no further I/O.
        return false;
    }
    c->pendingDomain=d;c->pendingTarget=target;c->pendingRestore=restore;c->observed=UINT32_MAX;
    c->pendingDeadline=at+cpufreq::ticks(c->perf.channel.io.hz,1000);
    c->nextRead=at+c->minimumWindow;c->phase=Confirming;return true;
}
static inline void restoreNext(Control *c){
    c->phase=Restoring;
    for(int d=1;d>=0;--d)if(c->dirty[d]){
        if(c->restoreAttempted[d]){c->phase=Held;return;}
        request(c,(unsigned)d,c->original[d],true);return;
    }
    c->phase=Stopped;
}
static inline void confirm(Control *c){
    uint64_t at=now(c);if(at<c->nextRead)return;
    if(c->fcActive[c->pendingDomain]&&c->fcGet){
        unsigned d=c->pendingDomain;
        uint32_t raw=c->fcGet(c->fcCtx,d),index=0;
        c->nextRead=at+cpufreq::ticks(c->perf.channel.io.hz,2);
        if(scmi::levelIndex(c->perf.domain[d],raw,&index)){
            c->observed=index;
            if(index==c->pendingTarget){
                cpufreq::governorSet(&c->governor,d,index,at);c->requested[d]=index;
                if(c->pendingRestore){c->dirty[d]=false;++c->restoreConfirmed;}
                else {++c->confirmations;++c->fcConfirms;c->nextDomain=1u-d;}
                if(c->stopping)restoreNext(c);else c->phase=Running;
                return;
            }
        }
        if(at>=c->pendingDeadline){
            if(c->tolerateTransient&&!c->pendingRestore){
                if(c->observed<c->perf.domain[d].count){
                    cpufreq::governorSet(&c->governor,d,c->observed,at);c->requested[d]=c->observed;
                }
                c->nextDomain=1u-d;
                /* Wave 2 fix: When firmware clamps above a lower target (e.g. NCC1 level=0->1),
                 * back off 5 s instead of retrying every 40 ms and starving NCC0 stepping. */
                const uint64_t backMs=(c->observed<c->perf.domain[d].count&&c->pendingTarget<c->observed)?5000u:40u;
                c->nextSet[d]=at+cpufreq::ticks(c->perf.channel.io.hz,backMs);
                if(c->stopping)restoreNext(c);else c->phase=Running;
                return;
            }
            fail(c,ConfirmationTimeout);c->phase=Held;
        }
        return;
    }
    if(at>c->pendingDeadline){
        if(c->tolerateTransient&&!c->pendingRestore){
            /* R2-CPU-01: Never adopt unconfirmed pendingTarget or fabricate confirmation count on timeout. */
            unsigned d=c->pendingDomain;
            if(c->observed<c->perf.domain[d].count){
                cpufreq::governorSet(&c->governor,d,c->observed,at);c->requested[d]=c->observed;
            }
            c->nextDomain=1u-d;
            c->nextSet[d]=at+cpufreq::ticks(c->perf.channel.io.hz,200);
            if(c->stopping)restoreNext(c);else c->phase=Running;
            return;
        }
        fail(c,ConfirmationTimeout);c->phase=Held;
        return;
    }
    uint32_t index=0,raw=0;scmi::Result r=scmi::levelGet(&c->perf,c->pendingDomain,&index,&raw);
    c->nextRead=now(c)+c->minimumWindow;
    if(!scmi::ok(r)){
        bool transient=c->tolerateTransient&&r.error==scmi::kStatus&&
            (r.status==scmi::kInvalidParameters||r.status==scmi::kBusyStatus);
        if(transient){
            unsigned d=c->pendingDomain;
            recordTransient(c,d,c->pendingTarget,r);
            if(c->pendingRestore){
                if(now(c)<c->pendingDeadline)return;
                /* R2-CPU-01: Do NOT fabricate restoreConfirmed on unconfirmed restore timeout; hold fail-closed. */
                fail(c,ConfirmationTimeout,r);c->phase=Held;return;
            }
            /* R2-CPU-01: Keep last confirmed governor level; never adopt unconfirmed pendingTarget. */
            if(c->observed<c->perf.domain[d].count){
                cpufreq::governorSet(&c->governor,d,c->observed,now(c));c->requested[d]=c->observed;
            }
            c->nextDomain=1u-d;
            c->nextSet[d]=now(c)+cpufreq::ticks(c->perf.channel.io.hz,200);
            if(c->stopping)restoreNext(c);else c->phase=Running;
            return;
        }
        fail(c,Readback,r);c->phase=Held;return;
    }
    c->observed=index;
    if(now(c)>c->pendingDeadline){
        if(c->tolerateTransient&&!c->pendingRestore){
            unsigned d=c->pendingDomain;
            cpufreq::governorSet(&c->governor,d,index,now(c));c->requested[d]=index;
            if(index==c->pendingTarget)++c->confirmations;
            c->nextDomain=1u-d;
            c->nextSet[d]=now(c)+cpufreq::ticks(c->perf.channel.io.hz,200);
            if(c->stopping)restoreNext(c);else c->phase=Running;
            return;
        }
        fail(c,ConfirmationTimeout);c->phase=Held;
    }else if(index==c->pendingTarget){
        unsigned d=c->pendingDomain;cpufreq::governorSet(&c->governor,d,index,now(c));c->requested[d]=index;
        if(c->pendingRestore){c->dirty[d]=false;++c->restoreConfirmed;}
        else {++c->confirmations;c->nextDomain=1u-d;}
        if(c->stopping)restoreNext(c);else c->phase=Running;
    }else if(now(c)>=c->pendingDeadline){
        if(c->tolerateTransient&&!c->pendingRestore){
            unsigned d=c->pendingDomain;
            cpufreq::governorSet(&c->governor,d,index,now(c));c->requested[d]=index;
            c->nextDomain=1u-d;
            c->nextSet[d]=now(c)+cpufreq::ticks(c->perf.channel.io.hz,200);
            if(c->stopping)restoreNext(c);else c->phase=Running;
            return;
        }
        // Never call a lower firmware level a successful requested setting and
        // never repeatedly reassert a vote against a possible thermal limit.
        fail(c,ConfirmationTimeout);
        c->phase=Held;
    }
}
static inline void step(Control *c,const Input &input){
    if(terminal(c)||c->phase==Cold)return;
    uint64_t at=now(c);
    if(at<c->lastNow){fail(c,Clock);c->phase=Held;return;}
    if(at-c->lastNow< c->minimumWindow&&!input.stop&&!c->stopping&&input.ready)return;
    c->lastNow=at;
    if(input.stop)c->stopping=true;
    if(!input.ready)fail(c,ReadinessLost);
    if(c->phase==Confirming){confirm(c);return;}
    if(c->stopping||c->phase==Restoring){restoreNext(c);return;}
    for(unsigned cpu=0;cpu<8;++cpu){
        const cpufreq::CpuWindow &w=input.cpu[cpu];
        if(w.domain!=(cpu<6?0u:1u)||!w.span||w.busy>w.span||w.span>c->perf.channel.io.hz){
            fail(c,InvalidWindow);restoreNext(c);return;
        }
    }
    uint32_t target[2]={};
    cpufreq::governorStep(&c->governor,at,input.cpu,8,input.touches,input.gpuBusy,input.heat,target,
                          cpufreq::ScreenInput{input.screenState,input.keyEvents},
                          cpufreq::LaunchInput{input.launchProcs,input.launchAsks,input.launchScreen});
    if(c->perfMode&&!c->governor.lowered){
        const uint64_t holdTicks=cpufreq::ticks(c->perf.channel.io.hz,80);
        for(unsigned d=0;d<2;++d){
            const unsigned cStart=(d==0u)?0u:6u,cEnd=(d==0u)?6u:8u;
            bool busyHalf=false;
            for(unsigned cpu=cStart;cpu<cEnd;++cpu){
                const cpufreq::CpuWindow &w=input.cpu[cpu];
                if(w.span&&w.busy*2ULL>=w.span){busyHalf=true;break;}
            }
            if(busyHalf)c->perfHoldUntil[d]=at+holdTicks;
            if(at<c->perfHoldUntil[d]){
                if(target[d]<c->ceiling[d])target[d]=c->ceiling[d];
            }else if(target[d]<c->perfFloor[d]){
                target[d]=c->perfFloor[d];
            }
        }
    }
    for(unsigned d=0;d<2;++d){
        if(input.thermalCapKhz[d]>0u){
            const uint32_t tcap=cpufreq::capIndex(c->perf.domain[d],input.thermalCapKhz[d]);
            if(target[d]>tcap)target[d]=tcap;
        }
    }
    ++c->windows;
    for(unsigned slot=0;slot<2;++slot){unsigned d=(c->nextDomain+slot)%2;
      if(target[d]!=c->governor.domain[d].level){
        request(c,d,target[d],false);break;
      }
    }
}
} // namespace elden_cpufreq
