// SPDX-License-Identifier: BSD-2-Clause-Patent
// Elden-specific inherited-state adapter. Generic DWC3/CDC core remains MIT.
// This is independent of QcomXnuUsbDebug's private translated-DMA adapter.
#if defined(ELDEN_USB_DEBUG) && ELDEN_USB_DEBUG
#include <kern/clock.h>
#include <kern/processor.h>
#include <kern/sched_prim.h>
#include "EldenUsbResources.h"
extern "C" {
#include "Dwc3.h"
// Same declaration as XNU's private processor.h; symbol is present in the
// owned source kernel. Do not assume the private master_processor macro is data.
processor_t current_processor(void);
processor_t thread_bind(processor_t);
int elden_charge_policy_request(unsigned) __attribute__((weak_import));
unsigned elden_charge_policy_ready(void) __attribute__((weak_import));
uint64_t elden_charge_policy_public_state(void) __attribute__((weak_import));
int elden_w42_format_health(char *buf, size_t cap) __attribute__((weak_import));
int elden_w42_format_exits(char *buf, size_t cap) __attribute__((weak_import));
vm_size_t ml_nofault_copy(vm_offset_t virtsrc, vm_offset_t virtdst, vm_size_t size);
void Debugger(const char *message);
int elden_kdp_net_init(void) __attribute__((weak_import));
int elden_kdp_net_active(void) __attribute__((weak_import));
void elden_cache_loader_log_tick(unsigned now_sec) __attribute__((weak_import));
void elden_diag_list_crash_roots(void) __attribute__((weak_import));
int elden_diag_dump_file_tail(const char *path, unsigned max_bytes) __attribute__((weak_import));
int elden_kthread_report(const char *name, char *out, unsigned size) __attribute__((weak_import));
extern volatile uint32_t elden_screen_off_state __attribute__((weak_import));
#if defined(ELDEN_OWNER_STARTUP) && ELDEN_OWNER_STARTUP
extern volatile int native_owner_cache_status, native_owner_data_status, elden_init_exec_accepted;
#endif
}
#include "EldenModemReader.inc"
#include "EldenPowerStartup.inc"
static volatile unsigned gEldenUserTrapSeen;
#if defined(ELDEN_SDAM_RECOVERY) && ELDEN_SDAM_RECOVERY
static volatile unsigned gEldenRpcHoldLogs,gEldenRpcAckComplete;
extern "C" int elden_recovery_rpc_ready(void);
extern "C" int elden_recovery_rpc_schedule(void);
#endif
static volatile unsigned gEldenUserFaultEnabled, gEldenUserFaultCount;
static volatile unsigned gEldenUsbWriteEnabled, gEldenUsbRingEnabled;
static volatile unsigned gEldenUsbDualCdcEnabled, gEldenDiagCacheLogEnabled;
static constexpr unsigned kEldenUsbIdleDefault=1u; /* Wave 47-S4 promoted default-on (+0 B boot-args); eusb-idle=0 fuse */
static constexpr unsigned kEldenUsbPhySleepDefault=1u; /* Wave 48-S1 promoted default-on (+0 B boot-args); elden-usb-phy-sleep=0 fuse */
static constexpr uint32_t kEldenUsbIdleBusyMs=1u, kEldenUsbIdleOpenMs=20u;
static constexpr uint32_t kEldenUsbIdleAttachedMs=50u, kEldenUsbIdleDeepMs=250u;
static constexpr uint64_t kEldenUsbIdleBusyHoldMs=200ULL, kEldenUsbIdleQuietMs=3000ULL;
static constexpr uint64_t kEldenUsbPhySleepHoldMs=3000ULL;
static constexpr uint32_t kEldenDwc3Gusb2PhyCfg0=0xc200u;
static constexpr uint32_t kEldenDwc3Gusb2PhySusphy=(1u<<6);
static constexpr uint32_t kEldenDwc3Gusb2PhyEnblslpm=(1u<<8);
static constexpr uint32_t kEldenDwc3Gusb3PipeCtl0=0xc2c0u;
static constexpr uint32_t kEldenDwc3Gusb3PipeSuspEn=(1u<<17);
static constexpr uint32_t kEldenDwc3GevntCount0=0xc40cu;
static constexpr uint32_t kEldenDwc3GevntCountMask=0xfffcu;
static constexpr uint32_t kEldenDwc3Dsts=0xc70cu;
static constexpr uint32_t kEldenDwc3DstsRxFifoEmpty=(1u<<17);
static volatile unsigned gEldenUsbIdleEnabled;
static volatile unsigned gEldenUsbPhySleepEnabled, gEldenUsbPhySleepBypass;
static struct {
  uint64_t lastActivityMs, lastEventMs, screenOffSinceMs;
  uint32_t lastEvents, lastScreenOff, lastTier;
  uint32_t tierHits[4];
} gEldenUsbIdle;
static struct {
  uint32_t savedG2, savedG3;
  uint32_t enterCount, exitCount;
  volatile uint32_t suspended;
  bool savedValid;
} gEldenUsbPhy;
static uint64_t eldenUsbNowMs() {
  uint64_t ns=0; absolutetime_to_nanoseconds(mach_absolute_time(),&ns); return ns/1000000ULL;
}
static uint32_t eldenUsbReadScreenOff() {
  return (&elden_screen_off_state!=nullptr)
      ? (__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u) : 0u;
}
static struct dwc3 *eldenDwc();
static uint32_t eldenUsbComputeSleepMs(uint64_t nowMs,bool hadIo,const struct dwc3_snapshot *snap) {
  static_assert(DWC3_DMA_BYTES==32768u,"DWC3_DMA_BYTES invariant");
  const uint32_t screenOff=eldenUsbReadScreenOff();
  const bool woke=(gEldenUsbIdle.lastScreenOff!=0u && screenOff==0u);
  if(screenOff!=0u){if(gEldenUsbIdle.screenOffSinceMs==0ULL)gEldenUsbIdle.screenOffSinceMs=nowMs;}
  else gEldenUsbIdle.screenOffSinceMs=0ULL;
  gEldenUsbIdle.lastScreenOff=screenOff;
  if(gEldenUsbIdle.lastEventMs==0ULL){gEldenUsbIdle.lastEventMs=nowMs;gEldenUsbIdle.lastActivityMs=nowMs;}
  const bool newEvents=(snap->events!=gEldenUsbIdle.lastEvents);
  gEldenUsbIdle.lastEvents=snap->events;
  const bool p1Open=__atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)!=0u && dwc3_ready_p1(eldenDwc())!=0;
  const bool p1Queued=__atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)!=0u && dwc3_queued_p1(eldenDwc())!=0;
  const bool pending=(snap->queued!=0u || snap->rx_pending!=0u || p1Queued);
  if(newEvents)gEldenUsbIdle.lastEventMs=nowMs;
  if(hadIo || newEvents || pending || woke)gEldenUsbIdle.lastActivityMs=nowMs;
  const uint32_t link=(snap->dsts>>18)&15u;
  const bool suspended=(link==3u || link==5u); /* DWC3 U3/L2 or USB2 early suspend */
  const bool disconnected=(link==4u);          /* DWC3 SS_DIS / disconnected */
  const uint64_t sinceAct=(nowMs>=gEldenUsbIdle.lastActivityMs)?(nowMs-gEldenUsbIdle.lastActivityMs):0ULL;
  const uint64_t sinceEvt=(nowMs>=gEldenUsbIdle.lastEventMs)?(nowMs-gEldenUsbIdle.lastEventMs):0ULL;
  uint32_t tier=2u;
  if(hadIo || newEvents || pending || woke || sinceAct<kEldenUsbIdleBusyHoldMs) tier=0u;
  else if(suspended || disconnected || screenOff!=0u || (!snap->configured && sinceEvt>=kEldenUsbIdleQuietMs)) tier=3u;
  else if(snap->configured && (snap->dtr!=0u || p1Open)) tier=1u;
  else tier=2u;
  gEldenUsbIdle.lastTier=tier;
  ++gEldenUsbIdle.tierHits[tier];
  if(tier==0u)return kEldenUsbIdleBusyMs;
  if(tier==1u)return kEldenUsbIdleOpenMs;
  if(tier==2u)return kEldenUsbIdleAttachedMs;
  return kEldenUsbIdleDeepMs;
}
static_assert(DWC3_DMA_BYTES == 32768u, "EldenDwc3 DMA buffer must remain 32768 B");
static volatile unsigned gEldenUsbAppleMode, gEldenUsbAppleTimeoutSec;
static volatile unsigned gEldenUsbAppleAuto, gEldenUsbAppleDelaySec;
static volatile unsigned gEldenUsbApplePending, gEldenUsbAppleResumeCdc;
extern "C" int elden_usb_xdci_handoff(uint32_t timeout_sec) __attribute__((weak_import));
extern "C" void elden_usb_cdc_resume_after_xdci(void) {
  __atomic_store_n(&gEldenUsbAppleResumeCdc, 1u, __ATOMIC_RELEASE);
}
extern "C" int elden_usb_fault_enabled(void) {
  return __atomic_load_n(&gEldenUserFaultEnabled,__ATOMIC_ACQUIRE) &&
         __atomic_load_n(&gEldenUserFaultCount,__ATOMIC_RELAXED)<64;
}
extern "C" void elden_note_user_trap(int pid) {
#if defined(ELDEN_OWNER_STARTUP) && ELDEN_OWNER_STARTUP
  if(pid==1&&elden_init_exec_accepted)__atomic_store_n(&gEldenUserTrapSeen,1,__ATOMIC_RELEASE);
#else
  (void)pid;
#endif
}
static struct {
  volatile unsigned lock;
  unsigned head,tail,used;
  uint64_t dropped;
  uint8_t data[131072];
} gEldenUsbLog;
extern "C" void elden_usb_log_putc(char c) {
  if(!__sync_bool_compare_and_swap(&gEldenUsbLog.lock,0,1)) {
    __atomic_fetch_add(&gEldenUsbLog.dropped,1,__ATOMIC_RELAXED);return;
  }
  if(gEldenUsbLog.used==sizeof(gEldenUsbLog.data))__atomic_fetch_add(&gEldenUsbLog.dropped,1,__ATOMIC_RELAXED);
  else {
    gEldenUsbLog.data[gEldenUsbLog.head]=(uint8_t)c;
    gEldenUsbLog.head=(gEldenUsbLog.head+1)&(sizeof(gEldenUsbLog.data)-1);++gEldenUsbLog.used;
  }
  __sync_lock_release(&gEldenUsbLog.lock);
}
// Preview rows enter atomically and leave 4 KiB for normal status/panic logs.
// The producer retries outside this lock; the normal console never waits.
extern "C" int elden_usb_preview_line(const char *line,unsigned bytes){
  if(!line || !bytes || bytes>1100 || !__sync_bool_compare_and_swap(&gEldenUsbLog.lock,0,1))return 0;
  if(sizeof(gEldenUsbLog.data)-gEldenUsbLog.used<bytes+4096){__sync_lock_release(&gEldenUsbLog.lock);return 0;}
  for(unsigned i=0;i<bytes;i++){
    gEldenUsbLog.data[gEldenUsbLog.head]=(uint8_t)line[i];
    gEldenUsbLog.head=(gEldenUsbLog.head+1)&(sizeof(gEldenUsbLog.data)-1);
  }
  gEldenUsbLog.used+=bytes;__sync_lock_release(&gEldenUsbLog.lock);return 1;
}
extern "C" void elden_usb_user_fault(int pid,const char *name,uint32_t esr,uint64_t pc,
    uint64_t lr,uint64_t far,uint64_t start,uint64_t offset) {
  if(!elden_usb_fault_enabled() || __atomic_fetch_add(&gEldenUserFaultCount,1,__ATOMIC_RELAXED)>=64)return;
  char line[320];
  int n=snprintf(line,sizeof(line),"\nELDEN_FAULT pid=%d name=%.31s esr=%08x pc=%llx lr=%llx far=%llx map=%llx fileoff=%llx\n",
      pid,name?name:"?",esr,pc,lr,far,start,offset);
  if(n<0)return;
  for(size_t i=0;i<(size_t)n && i<sizeof(line)-1;i++)elden_usb_log_putc(line[i]);
}
extern "C" void elden_usb_user_meta(int pid,uint64_t pc,uint32_t slide,int error,const void *data){
  if(!elden_usb_fault_enabled())return;
  static const char hex[]="0123456789abcdef";char bytes[33];const uint8_t *p=(const uint8_t *)data;
  for(unsigned i=0;i<16;i++){bytes[2*i]=hex[p[i]>>4];bytes[2*i+1]=hex[p[i]&15];}bytes[32]=0;
  char line[180];int n=snprintf(line,sizeof(line),"\nELDEN_FAULT_META pid=%d pc=%llx slide=%x copy=%d code=%s\n",pid,pc,slide,error,bytes);
  if(n<0)return;for(size_t i=0;i<(size_t)n&&i<sizeof(line)-1;i++)elden_usb_log_putc(line[i]);
}
extern "C" void elden_usb_display_fault(int pid,int error,const void *data){
  if(!elden_usb_fault_enabled())return;
  static const char hex[]="0123456789abcdef";char bytes[145];const uint8_t *p=(const uint8_t *)data;
  for(unsigned i=0;i<72;i++){bytes[2*i]=hex[p[i]>>4];bytes[2*i+1]=hex[p[i]&15];}bytes[144]=0;
  char line[220];int n=snprintf(line,sizeof(line),"\nELDEN_DISPLAY_MODE pid=%d copy=%d fields=%s\n",pid,error,bytes);
  if(n<0)return;for(size_t i=0;i<(size_t)n&&i<sizeof(line)-1;i++)elden_usb_log_putc(line[i]);
}
static size_t eldenUsbTakeLog(uint8_t *out,size_t limit) {
  if(!__sync_bool_compare_and_swap(&gEldenUsbLog.lock,0,1))return 0;
  size_t n=gEldenUsbLog.used<limit?gEldenUsbLog.used:limit;
  for(size_t i=0;i<n;i++){out[i]=gEldenUsbLog.data[gEldenUsbLog.tail];gEldenUsbLog.tail=(gEldenUsbLog.tail+1)&(sizeof(gEldenUsbLog.data)-1);}
  gEldenUsbLog.used-=(unsigned)n;__sync_lock_release(&gEldenUsbLog.lock);return n;
}
static void eldenRecoveryProbeLog(const char *text){while(*text)elden_usb_log_putc(*text++);}
#include "EldenRebootProbe.inc"
static struct {
  OSSharedPtr<IOMemoryMap> gccMap,regsMap,smmuMap,qsMap;
  IOBufferMemoryDescriptor *dma;
  uintptr_t gcc,regs,smmu,qs;
  uint64_t physical,txBytes;
  processor_t processor;
  void *cpu;
  uint64_t context[DWC3_CONTEXT_BYTES/8];
  volatile unsigned busy,attempted;
  volatile unsigned initState;
  const char *stage;
  char session[40],bootNonce[24];
  bool active,failed,readyReported,userReported;
  uint32_t traceEvent,traceA,traceB;
  char command[160];unsigned commandBytes;bool commandOverflow;
  uint8_t txScratch[4096];
} gEldenUsb;
static struct dwc3 *eldenDwc(){return reinterpret_cast<struct dwc3*>(gEldenUsb.context);}
static void eldenUsbPhyWake(const char *reason);
extern "C" void elden_usb_kdp_poll(void) {
  if(gEldenUsb.active&&!gEldenUsb.failed){eldenUsbPhyWake("kdp_poll");dwc3_poll(eldenDwc(),16);}
}
extern "C" size_t elden_usb_kdp_tx_write(const void *data,size_t len) {
  if(!gEldenUsb.active||gEldenUsb.failed)return 0;
  eldenUsbPhyWake("kdp_tx");
  return __atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)
      ? dwc3_queue_p1(eldenDwc(),data,len) : dwc3_queue(eldenDwc(),data,len);
}
extern "C" size_t elden_usb_kdp_rx_read(void *out,size_t max_len) {
  if(!gEldenUsb.active||gEldenUsb.failed)return 0;
  eldenUsbPhyWake("kdp_rx");
  return __atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)
      ? dwc3_read_p1(eldenDwc(),out,max_len) : dwc3_read(eldenDwc(),out,max_len);
}
extern "C" uint32_t elden_usb_kdp_bus_gen(void) {return dwc3_rx_generation(eldenDwc());}
extern "C" int elden_usb_kdp_port_ready(void) {
  return __atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)
      ? dwc3_ready_p1(eldenDwc()) : dwc3_ready(eldenDwc());
}
static volatile uint32_t gEldenUsbBudgetUa;
extern "C" uint32_t elden_usb_power_budget_ua(void) {
  return __atomic_load_n(&gEldenUsbBudgetUa,__ATOMIC_ACQUIRE);
}
static uint32_t eldenUsbRead(uintptr_t base,uint32_t offset) {
  uint32_t value=read32(base,offset);__asm__ volatile("dmb oshld":::"memory");return value;
}
static void eldenUsbWrite(uintptr_t base,uint32_t offset,uint32_t value) {
  uintptr_t p=base+offset;
  __asm__ volatile("str %w0, [%1]\n\tdsb sy"::"r"(value),"r"(p):"memory");
}
static uint32_t eldenDwcRead(void *,uint32_t offset) {
  if(offset>=ELDEN_USB_DWC_BYTES||(offset&3)){gEldenUsb.failed=true;return 0;}
  return eldenUsbRead(gEldenUsb.regs,offset);
}
static void eldenDwcWrite(void *,uint32_t offset,uint32_t value) {
  if(offset>=ELDEN_USB_DWC_BYTES||(offset&3)){gEldenUsb.failed=true;return;}
  eldenUsbWrite(gEldenUsb.regs,offset,value);
}
static inline bool eldenUsbLinkUnpluggedOrSusp(uint32_t link) {
  return (link==4u /* SS_DIS */ || link==3u /* U3/L2 */ || link==5u /* early_susp */);
}
static void eldenUsbPhyWake(const char *reason) {
  if(!__atomic_load_n(&gEldenUsbPhy.suspended,__ATOMIC_ACQUIRE))return;
  if(!gEldenUsb.active||gEldenUsb.failed||!gEldenUsb.regs)return;
  const bool inPanic = panic_active() ||
      (reason && reason[0]=='p' && reason[1]=='a' && reason[2]=='n' &&
       reason[3]=='i' && reason[4]=='c' && reason[5]=='\0');
  if(gEldenUsbPhy.savedValid) {
    eldenDwcWrite(nullptr,kEldenDwc3Gusb2PhyCfg0,gEldenUsbPhy.savedG2);
    eldenDwcWrite(nullptr,kEldenDwc3Gusb3PipeCtl0,gEldenUsbPhy.savedG3);
  } else {
    uint32_t g2=eldenDwcRead(nullptr,kEldenDwc3Gusb2PhyCfg0);
    uint32_t g3=eldenDwcRead(nullptr,kEldenDwc3Gusb3PipeCtl0);
    eldenDwcWrite(nullptr,kEldenDwc3Gusb2PhyCfg0,g2&~(kEldenDwc3Gusb2PhySusphy|kEldenDwc3Gusb2PhyEnblslpm));
    eldenDwcWrite(nullptr,kEldenDwc3Gusb3PipeCtl0,g3&~kEldenDwc3Gusb3PipeSuspEn);
  }
  IODelay(100);
  __atomic_store_n(&gEldenUsbPhy.suspended,0u,__ATOMIC_RELEASE);
  ++gEldenUsbPhy.exitCount;
  gEldenUsbIdle.lastActivityMs=eldenUsbNowMs();
  /* R9-GAP-04: Never call IOLog inside panic hook (re-entrancy deadlock). */
  if(!inPanic && gEldenUsbPhy.exitCount<=4u)
    IOLog("ELDEN_USB_PHY_SLEEP state=wake reason=%s exits=%u\n",reason?reason:"?",gEldenUsbPhy.exitCount);
}
static bool eldenUsbPhyCanSuspend(uint64_t nowMs,bool hadIo,const struct dwc3_snapshot *snap) {
  if(!__atomic_load_n(&gEldenUsbPhySleepEnabled,__ATOMIC_ACQUIRE))return false;
  if(__atomic_load_n(&gEldenUsbPhySleepBypass,__ATOMIC_ACQUIRE))return false;
  if(!gEldenUsb.active||gEldenUsb.failed||!gEldenUsb.regs)return false;
  if(__atomic_load_n(&gEldenUsbPhy.suspended,__ATOMIC_ACQUIRE))return false;
  if(eldenUsbReadScreenOff()==0u||gEldenUsbIdle.screenOffSinceMs==0ULL)return false;
  if(hadIo||snap->configured||snap->dtr!=0u||snap->queued!=0u||snap->rx_pending!=0u)return false;
  if(__atomic_load_n(&gEldenUsbBudgetUa,__ATOMIC_ACQUIRE)!=0u)return false;
  if(__atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)!=0u &&
     (dwc3_ready_p1(eldenDwc())!=0||dwc3_queued_p1(eldenDwc())!=0))return false;
  const uint32_t link=(snap->dsts>>18)&15u;
  if(!eldenUsbLinkUnpluggedOrSusp(link))return false;
  if((snap->dsts&kEldenDwc3DstsRxFifoEmpty)==0u)return false;
  const uint64_t sinceAct=(nowMs>=gEldenUsbIdle.lastActivityMs)?(nowMs-gEldenUsbIdle.lastActivityMs):0ULL;
  const uint64_t sinceEvt=(nowMs>=gEldenUsbIdle.lastEventMs)?(nowMs-gEldenUsbIdle.lastEventMs):0ULL;
  const uint64_t sinceOff=(nowMs>=gEldenUsbIdle.screenOffSinceMs)?(nowMs-gEldenUsbIdle.screenOffSinceMs):0ULL;
  return (sinceAct>=kEldenUsbPhySleepHoldMs && sinceEvt>=kEldenUsbPhySleepHoldMs && sinceOff>=kEldenUsbPhySleepHoldMs);
}
static void eldenUsbPhyTryEnter(uint64_t nowMs,bool hadIo,const struct dwc3_snapshot *snap) {
  if(!eldenUsbPhyCanSuspend(nowMs,hadIo,snap))return;
  uint32_t g2=eldenDwcRead(nullptr,kEldenDwc3Gusb2PhyCfg0);
  uint32_t g3=eldenDwcRead(nullptr,kEldenDwc3Gusb3PipeCtl0);
  if(gEldenUsb.failed)return;
  if(!gEldenUsbPhy.savedValid){gEldenUsbPhy.savedG2=g2;gEldenUsbPhy.savedG3=g3;gEldenUsbPhy.savedValid=true;}
  uint32_t ng2=g2|kEldenDwc3Gusb2PhySusphy|kEldenDwc3Gusb2PhyEnblslpm;
  uint32_t ng3=g3|kEldenDwc3Gusb3PipeSuspEn;
  eldenDwcWrite(nullptr,kEldenDwc3Gusb2PhyCfg0,ng2);
  eldenDwcWrite(nullptr,kEldenDwc3Gusb3PipeCtl0,ng3);
  if(gEldenUsb.failed)return;
  __atomic_store_n(&gEldenUsbPhy.suspended,1u,__ATOMIC_RELEASE);
  ++gEldenUsbPhy.enterCount;
  if(gEldenUsbPhy.enterCount<=4u)
    IOLog("ELDEN_USB_PHY_SLEEP state=enter link=%u g2=%08x->%08x g3=%08x->%08x enters=%u\n",
          (unsigned)((snap->dsts>>18)&15u),g2,ng2,g3,ng3,gEldenUsbPhy.enterCount);
}
static bool eldenUsbPhyStaySuspended(void) {
  if(!__atomic_load_n(&gEldenUsbPhy.suspended,__ATOMIC_ACQUIRE))return false;
  if(eldenUsbReadScreenOff()==0u){eldenUsbPhyWake("screen_on");return false;}
  uint32_t dsts=eldenDwcRead(nullptr,kEldenDwc3Dsts);
  uint32_t evnt=eldenDwcRead(nullptr,kEldenDwc3GevntCount0)&kEldenDwc3GevntCountMask;
  if(gEldenUsb.failed){eldenUsbPhyWake("mmio_err");return false;}
  uint32_t link=(dsts>>18)&15u;
  if(!eldenUsbLinkUnpluggedOrSusp(link)){eldenUsbPhyWake("plug_link");return false;}
  if(evnt!=0u){eldenUsbPhyWake("dwc3_event");return false;}
  return true;
}
static void eldenDwcDelay(void *,uint32_t us){IODelay(us);}
static void eldenDwcBarrier(void *){__asm__ volatile("dsb sy":::"memory");}
static void eldenDwcSync(void *,void *cpu,size_t bytes,enum dwc3_sync_direction direction) {
  uintptr_t p=(uintptr_t)cpu,base=(uintptr_t)gEldenUsb.cpu;
  if(p<base||p>base+DWC3_DMA_BYTES||bytes>base+DWC3_DMA_BYTES-p){gEldenUsb.failed=true;return;}
  uintptr_t end=(p+bytes+63)&~(uintptr_t)63;
  for(p&=~(uintptr_t)63;p<end;p+=64) {
    if(direction==DWC3_TO_DEVICE)__asm__ volatile("dc cvac, %0"::"r"(p):"memory");
    else __asm__ volatile("dc ivac, %0"::"r"(p):"memory");
  }
  __asm__ volatile("dsb sy":::"memory");
}
static void eldenDwcTrace(void *,enum dwc3_trace event,uint32_t a,uint32_t b) {
  // Do not recurse into logging while the USB core owns its state.
  gEldenUsb.traceEvent=event;gEldenUsb.traceA=a;gEldenUsb.traceB=b;
}
static bool eldenUsbReply(const char *s){
  size_t n=strlen(s),queued=dwc3_queued(eldenDwc());
  if(queued>DWC3_TX_BYTES||n+2>DWC3_TX_BYTES-queued)return false;
  return dwc3_queue(eldenDwc(),"\r\n",2)==2 && dwc3_queue(eldenDwc(),s,n)==n;
}
extern "C" int elden_hid_home_ready(void) __attribute__((weak_import));
extern "C" int elden_hid_request_home(void) __attribute__((weak_import));
extern "C" int elden_hid_request_power(void) __attribute__((weak_import));
extern "C" int elden_hid_request_settings_tap(void) __attribute__((weak_import));
extern "C" int elden_hid_request_swipe_up(void) __attribute__((weak_import));
extern "C" int elden_hid_request_tap(unsigned x,unsigned y) __attribute__((weak_import));
extern "C" int elden_hid_request_swipe(unsigned x1,unsigned y1,unsigned x2,unsigned y2) __attribute__((weak_import));
extern "C" int elden_preview_request_now(void) __attribute__((weak_import));
extern "C" int elden_preview_request_hd(unsigned scale) __attribute__((weak_import));
extern "C" int elden_preview_request_roi(unsigned x,unsigned y,unsigned w,unsigned h) __attribute__((weak_import));
extern "C" uint64_t early_random(void);
static bool eldenParseU32(const char *&p,unsigned &out,unsigned maxVal) {
  if(!p||*p<'0'||*p>'9')return false;
  unsigned v=0,digits=0;
  while(*p>='0'&&*p<='9') {
    if(++digits>5)return false;
    v=v*10u+(unsigned)(*p-'0');
    if(v>maxVal)return false;
    ++p;
  }
  out=v;return true;
}
static bool eldenParseHex64(const char *&p,uint64_t &out) {
  if(!p)return false;
  if(p[0]=='0'&&(p[1]=='x'||p[1]=='X'))p+=2;
  uint64_t v=0;unsigned digits=0;
  while(*p) {
    unsigned d=0;
    if(*p>='0'&&*p<='9')d=(unsigned)(*p-'0');
    else if(*p>='a'&&*p<='f')d=(unsigned)(*p-'a'+10);
    else if(*p>='A'&&*p<='F')d=(unsigned)(*p-'A'+10);
    else break;
    if(++digits>16)return false;
    v=(v<<4)|d;++p;
  }
  if(!digits)return false;
  out=v;return true;
}
static void eldenHexEncode(char *dst,const uint8_t *src,unsigned len) {
  static const char hex[]="0123456789abcdef";
  for(unsigned i=0;i<len;++i){dst[2*i]=hex[src[i]>>4];dst[2*i+1]=hex[src[i]&15];}
  dst[2*len]=0;
}
static bool eldenParseHexBytes(const char *p,uint8_t *out,unsigned maxLen,unsigned &outLen) {
  unsigned n=0;
  while(*p) {
    unsigned hi=0,lo=0;
    if(p[0]>='0'&&p[0]<='9')hi=(unsigned)(p[0]-'0');
    else if(p[0]>='a'&&p[0]<='f')hi=(unsigned)(p[0]-'a'+10);
    else if(p[0]>='A'&&p[0]<='F')hi=(unsigned)(p[0]-'A'+10);
    else return false;
    if(p[1]>='0'&&p[1]<='9')lo=(unsigned)(p[1]-'0');
    else if(p[1]>='a'&&p[1]<='f')lo=(unsigned)(p[1]-'a'+10);
    else if(p[1]>='A'&&p[1]<='F')lo=(unsigned)(p[1]-'A'+10);
    else return false;
    if(n>=maxLen)return false;
    out[n++]=(uint8_t)((hi<<4)|lo);p+=2;
  }
  if(!n)return false;
  outLen=n;return true;
}
// Strict read-only SM8750 MMIO whitelist (0 PMIC/SPMI/UCSI/RPMh addresses).
static bool eldenReadPaAllowed(uint64_t pa,unsigned len) {
  if(!len||len>64||(pa&3)||(len&3)||pa+len<pa)return false;
  static const struct {uint64_t base,size;} kAllow[]={
    {ELDEN_USB_DWC_PHYS,ELDEN_USB_DWC_BYTES},{ELDEN_USB_QSCRATCH_PHYS,ELDEN_USB_QSCRATCH_BYTES},
    {ELDEN_USB_GCC_PHYS,ELDEN_USB_GCC_BYTES},{ELDEN_USB_SMMU_PHYS,ELDEN_USB_SMMU_BYTES},
    {0x00898000ULL,0x4000ULL},{0x008c0000ULL,0x2000ULL},       /* BT SE6 / QUP */
    {0x01c00000ULL,0x10000ULL},{0x60000000ULL,0x2000000ULL},   /* PCIe0 RC / Wi-Fi BAR */
  };
  for(unsigned i=0;i<sizeof(kAllow)/sizeof(kAllow[0]);++i)
    if(pa>=kAllow[i].base&&pa+len<=kAllow[i].base+kAllow[i].size)return true;
  return false;
}
static void eldenUsbCommand() {
  gEldenUsb.command[gEldenUsb.commandBytes]=0;
  if(gEldenUsb.commandOverflow)eldenUsbReply("ELDEN ERR command-length\r\n");
  else if(!strcmp(gEldenUsb.command,"ping"))eldenUsbReply("ELDEN PONG v1\r\n");
  else if(!strcmp(gEldenUsb.command,"status")) {
    const char *fastbootCapability="unqualified";
#if defined(ELDEN_SDAM_RECOVERY) && ELDEN_SDAM_RECOVERY
    fastbootCapability=elden_recovery_rpc_ready()?"ready":"not-ready";
#endif
    struct dwc3_snapshot s;dwc3_snapshot(eldenDwc(),&s);char line[384];
    const unsigned chargeReady=elden_charge_policy_ready?elden_charge_policy_ready():0;
    const uint64_t chargeState=elden_charge_policy_public_state?elden_charge_policy_public_state():0;
#if defined(ELDEN_OWNER_STARTUP) && ELDEN_OWNER_STARTUP
    snprintf(line,sizeof(line),"ELDEN STATUS v1 session=%s boot=%s configured=%u dtr=%u events=%u tx=%llu dropped=%llu cache=%d data=%d init_exec=%d user_trap=%u fastboot=%s charge_control=%u charge_mode=%u charge_generation=%u\r\n",gEldenUsb.session,gEldenUsb.bootNonce,
             s.configured,s.dtr,s.events,gEldenUsb.txBytes,gEldenUsbLog.dropped,
             native_owner_cache_status,native_owner_data_status,elden_init_exec_accepted,__atomic_load_n(&gEldenUserTrapSeen,__ATOMIC_ACQUIRE),fastbootCapability,
             chargeReady,(unsigned)chargeState,(unsigned)(chargeState>>32));
#else
    snprintf(line,sizeof(line),"ELDEN STATUS v1 session=%s boot=%s configured=%u dtr=%u events=%u tx=%llu dropped=%llu fastboot=%s charge_control=%u charge_mode=%u charge_generation=%u\r\n",gEldenUsb.session,gEldenUsb.bootNonce,
             s.configured,s.dtr,s.events,gEldenUsb.txBytes,gEldenUsbLog.dropped,fastbootCapability,chargeReady,(unsigned)chargeState,(unsigned)(chargeState>>32));
#endif
    eldenUsbReply(line);
  } else if(!strncmp(gEldenUsb.command,"fastboot ",9)) {
#if defined(ELDEN_SDAM_RECOVERY) && ELDEN_SDAM_RECOVERY
    if(strlen(gEldenUsb.command)!=25 || strcmp(gEldenUsb.command+9,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR fastboot session mismatch\r\n");
    else if(!elden_recovery_rpc_ready())eldenUsbReply("ELDEN ERR fastboot not ready or already pending\r\n");
    else {
      char ack[128];snprintf(ack,sizeof(ack),"ELDEN ACK FASTBOOT session=%s mode=quick-sync\r\n",gEldenUsb.session);
      __atomic_store_n(&gEldenRpcAckComplete,0,__ATOMIC_RELEASE);
      __atomic_store_n(&gEldenRpcHoldLogs,1,__ATOMIC_RELEASE);
      if(!eldenUsbReply(ack) || elden_recovery_rpc_schedule()!=0) {
        __atomic_store_n(&gEldenRpcHoldLogs,0,__ATOMIC_RELEASE);
        eldenUsbReply("ELDEN ERR fastboot could not be scheduled\r\n");
      }
    }
#else
    eldenUsbReply("ELDEN ERR fastboot unqualified\r\n");
#endif
  } else if(!strncmp(gEldenUsb.command,"charge ",7)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<25||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+7,gEldenUsb.session,16)||gEldenUsb.command[23]!=' ')
      eldenUsbReply("ELDEN ERR charge session mismatch\r\n");
    else {
      const char *name=gEldenUsb.command+24;
      unsigned mode=!strcmp(name,"stock")?1u:!strcmp(name,"bypass")?2u:!strcmp(name,"80")?3u:!strcmp(name,"40-60")?4u:0u;
      if(!mode)eldenUsbReply("ELDEN ERR charge mode; stock bypass 80 40-60\r\n");
      else if(!elden_charge_policy_request||elden_charge_policy_request(mode)!=0)eldenUsbReply("ELDEN ERR charge unavailable\r\n");
      else {
        char ack[128];snprintf(ack,sizeof(ack),"ELDEN ACK CHARGE session=%s requested=%s; queued\r\n",gEldenUsb.session,name);eldenUsbReply(ack);
      }
    }
  } else if(!strncmp(gEldenUsb.command,"home ",5)) {
    if(strlen(gEldenUsb.command)!=21 || strcmp(gEldenUsb.command+5,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR home session mismatch\r\n");
    else if(!elden_hid_home_ready || !elden_hid_request_home || !elden_hid_home_ready())
      eldenUsbReply("ELDEN ERR home unavailable or pending\r\n");
    else if(elden_hid_request_home()!=0)eldenUsbReply("ELDEN ERR home not queued\r\n");
    else {
      char ack[100];snprintf(ack,sizeof(ack),"ELDEN ACK HOME session=%s; virtual-HID queued\r\n",gEldenUsb.session);eldenUsbReply(ack);
    }
  } else if(!strncmp(gEldenUsb.command,"power ",6)) {
    if(strlen(gEldenUsb.command)!=22 || strcmp(gEldenUsb.command+6,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR power session mismatch\r\n");
    else if(!elden_hid_request_power)eldenUsbReply("ELDEN ERR power unavailable\r\n");
    else {
      int rc=elden_hid_request_power();
      if(rc!=0){char err[96];snprintf(err,sizeof(err),"ELDEN ERR power rejected rc=%d\r\n",rc);eldenUsbReply(err);}
      else {char ack[112];snprintf(ack,sizeof(ack),"ELDEN ACK POWER session=%s; virtual-HID queued\r\n",gEldenUsb.session);eldenUsbReply(ack);}
    }
  } else if(!strncmp(gEldenUsb.command,"tap-settings ",13)) {
    if(strlen(gEldenUsb.command)!=29||strcmp(gEldenUsb.command+13,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR tap-settings session mismatch\r\n");
    else if(!elden_hid_request_settings_tap||elden_hid_request_settings_tap()!=0)
      eldenUsbReply("ELDEN ERR tap-settings unavailable or already attempted\r\n");
    else {
      char ack[128];snprintf(ack,sizeof(ack),"ELDEN ACK TAP_SETTINGS session=%s source=software; queued\r\n",gEldenUsb.session);eldenUsbReply(ack);
    }
  } else if(!strncmp(gEldenUsb.command,"swipe-up ",9)) {
    if(strlen(gEldenUsb.command)!=25||strcmp(gEldenUsb.command+9,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR swipe-up session mismatch\r\n");
    else if(!elden_hid_request_swipe_up||elden_hid_request_swipe_up()!=0)
      eldenUsbReply("ELDEN ERR swipe-up unavailable or already attempted\r\n");
    else {
      char ack[128];snprintf(ack,sizeof(ack),"ELDEN ACK SWIPE_UP session=%s source=software; queued\r\n",gEldenUsb.session);eldenUsbReply(ack);
    }
  } else if(!strncmp(gEldenUsb.command,"tap ",4)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<24||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+4,gEldenUsb.session,16)||gEldenUsb.command[20]!=' ')
      eldenUsbReply("ELDEN ERR tap session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+21;unsigned x=0,y=0;
      if(!eldenParseU32(p,x,32767u)||*p!=' '||!eldenParseU32(++p,y,32767u)||*p!=0)
        eldenUsbReply("ELDEN ERR tap args; expected x y in 0..32767\r\n");
      else if(!elden_hid_request_tap)eldenUsbReply("ELDEN ERR tap unavailable\r\n");
      else {
        int rc=elden_hid_request_tap(x,y);
        if(rc!=0){char err[96];snprintf(err,sizeof(err),"ELDEN ERR tap rejected rc=%d\r\n",rc);eldenUsbReply(err);}
        else {char ack[140];snprintf(ack,sizeof(ack),"ELDEN ACK TAP session=%s x=%u y=%u source=software; queued\r\n",gEldenUsb.session,x,y);eldenUsbReply(ack);}
      }
    }
  } else if(!strncmp(gEldenUsb.command,"swipe ",6)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<30||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+6,gEldenUsb.session,16)||gEldenUsb.command[22]!=' ')
      eldenUsbReply("ELDEN ERR swipe session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+23;unsigned x1=0,y1=0,x2=0,y2=0;
      if(!eldenParseU32(p,x1,32767u)||*p!=' '||!eldenParseU32(++p,y1,32767u)||*p!=' '||
         !eldenParseU32(++p,x2,32767u)||*p!=' '||!eldenParseU32(++p,y2,32767u)||*p!=0)
        eldenUsbReply("ELDEN ERR swipe args; expected x1 y1 x2 y2 in 0..32767\r\n");
      else if(!elden_hid_request_swipe)eldenUsbReply("ELDEN ERR swipe unavailable\r\n");
      else {
        int rc=elden_hid_request_swipe(x1,y1,x2,y2);
        if(rc!=0){char err[96];snprintf(err,sizeof(err),"ELDEN ERR swipe rejected rc=%d\r\n",rc);eldenUsbReply(err);}
        else {char ack[160];snprintf(ack,sizeof(ack),"ELDEN ACK SWIPE session=%s x1=%u y1=%u x2=%u y2=%u source=software; queued\r\n",gEldenUsb.session,x1,y1,x2,y2);eldenUsbReply(ack);}
      }
    }
  } else if(!strncmp(gEldenUsb.command,"frame ",6)) {
    if(strlen(gEldenUsb.command)!=22||strlen(gEldenUsb.session)!=16||strcmp(gEldenUsb.command+6,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR frame session mismatch\r\n");
    else if(!elden_preview_request_now)eldenUsbReply("ELDEN ERR frame unavailable\r\n");
    else {
      int rc=elden_preview_request_now();
      if(rc<=0){char err[96];snprintf(err,sizeof(err),"ELDEN ERR frame rejected rc=%d\r\n",rc);eldenUsbReply(err);}
      else {char ack[128];snprintf(ack,sizeof(ack),"ELDEN ACK FRAME session=%s id=%d; queued\r\n",gEldenUsb.session,rc);eldenUsbReply(ack);}
    }
  } else if(!strncmp(gEldenUsb.command,"frame-hd ",9)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<27||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+9,gEldenUsb.session,16)||gEldenUsb.command[25]!=' ')
      eldenUsbReply("ELDEN ERR frame-hd session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+26;unsigned scale=0;
      if(!eldenParseU32(p,scale,8u)||*p!=0||(scale!=2u&&scale!=4u))
        eldenUsbReply("ELDEN ERR frame-hd args; expected scale 2 or 4\r\n");
      else if(!elden_preview_request_hd)eldenUsbReply("ELDEN ERR frame-hd unavailable\r\n");
      else {
        int rc=elden_preview_request_hd(scale);
        if(rc<=0){char err[96];snprintf(err,sizeof(err),"ELDEN ERR frame-hd rejected rc=%d\r\n",rc);eldenUsbReply(err);}
        else {char ack[144];snprintf(ack,sizeof(ack),"ELDEN ACK FRAME_HD session=%s id=%d scale=%u w=%u h=%u; queued\r\n",gEldenUsb.session,rc,scale,1904u/scale,3040u/scale);eldenUsbReply(ack);}
      }
    }
  } else if(!strncmp(gEldenUsb.command,"frame-roi ",10)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<34||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+10,gEldenUsb.session,16)||gEldenUsb.command[26]!=' ')
      eldenUsbReply("ELDEN ERR frame-roi session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+27;unsigned x=0,y=0,w=0,h=0;
      if(!eldenParseU32(p,x,1904u)||*p!=' '||!eldenParseU32(++p,y,3040u)||*p!=' '||
         !eldenParseU32(++p,w,1904u)||*p!=' '||!eldenParseU32(++p,h,3040u)||*p!=0||
         w<16u||h<16u||x+w>1904u||y+h>3040u||(uint64_t)w*h>2400000ULL)
        eldenUsbReply("ELDEN ERR frame-roi args; bounds 1904x3040 max 2.4M px\r\n");
      else if(!elden_preview_request_roi)eldenUsbReply("ELDEN ERR frame-roi unavailable\r\n");
      else {
        int rc=elden_preview_request_roi(x,y,w,h);
        if(rc<=0){char err[96];snprintf(err,sizeof(err),"ELDEN ERR frame-roi rejected rc=%d\r\n",rc);eldenUsbReply(err);}
        else {char ack[160];snprintf(ack,sizeof(ack),"ELDEN ACK FRAME_ROI session=%s id=%d x=%u y=%u w=%u h=%u; queued\r\n",gEldenUsb.session,rc,x,y,w,h);eldenUsbReply(ack);}
      }
    }
  } else if(!strncmp(gEldenUsb.command,"health ",7)) {
    if(strlen(gEldenUsb.command)!=23||strlen(gEldenUsb.session)!=16||strcmp(gEldenUsb.command+7,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR health session mismatch\r\n");
    else if(!elden_w42_format_health)
      eldenUsbReply("ELDEN ERR health unavailable\r\n");
    else {
      char out[512];
      if(elden_w42_format_health(out,sizeof(out))>0)eldenUsbReply(out);
      else eldenUsbReply("ELDEN ERR health format failed\r\n");
    }
  } else if(!strncmp(gEldenUsb.command,"exits ",6)) {
    if(strlen(gEldenUsb.command)!=22||strlen(gEldenUsb.session)!=16||strcmp(gEldenUsb.command+6,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR exits session mismatch\r\n");
    else if(!elden_w42_format_exits)
      eldenUsbReply("ELDEN ERR exits unavailable\r\n");
    else {
      char out[512];
      if(elden_w42_format_exits(out,sizeof(out))>0)eldenUsbReply(out);
      else eldenUsbReply("ELDEN ERR exits format failed\r\n");
    }
  } else if(!strncmp(gEldenUsb.command,"read ",5)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<24||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+5,gEldenUsb.session,16)||gEldenUsb.command[21]!=' ')
      eldenUsbReply("ELDEN ERR read session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+22;uint64_t va=0;unsigned n=0;
      if(!eldenParseHex64(p,va)||*p!=' '||!eldenParseU32(++p,n,192u)||*p!=0||!n)
        eldenUsbReply("ELDEN ERR read args; expected <hex_va> <1..192>\r\n");
      else {
        uint8_t buf[192];
        vm_size_t copied=ml_nofault_copy((vm_offset_t)va,(vm_offset_t)buf,(vm_size_t)n);
        if(copied!=n)eldenUsbReply("ELDEN ERR read fault\r\n");
        else {
          char hex[385],out[460];eldenHexEncode(hex,buf,n);
          snprintf(out,sizeof(out),"ELDEN READ va=%llx len=%u data=%s\r\n",(unsigned long long)va,n,hex);
          eldenUsbReply(out);
        }
      }
    }
  } else if(!strncmp(gEldenUsb.command,"readpa ",7)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<26||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+7,gEldenUsb.session,16)||gEldenUsb.command[23]!=' ')
      eldenUsbReply("ELDEN ERR readpa session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+24;uint64_t pa=0;unsigned n=0;
      if(!eldenParseHex64(p,pa)||*p!=' '||!eldenParseU32(++p,n,64u)||*p!=0||!eldenReadPaAllowed(pa,n))
        eldenUsbReply("ELDEN ERR readpa refused; whitelist/align/1..64\r\n");
      else {
        OSSharedPtr<IOMemoryMap> m;uintptr_t v=mapPhys(pa&~0xfffULL,((pa&0xfffULL)+n+0xfffULL)&~0xfffULL,m);
        if(!v)eldenUsbReply("ELDEN ERR readpa map failed\r\n");
        else {
          uint8_t buf[64];unsigned off=(unsigned)(pa&0xfffULL);
          for(unsigned i=0;i<n;i+=4){
            uint32_t w=eldenUsbRead(v,off+i);
            buf[i]=(uint8_t)w;buf[i+1]=(uint8_t)(w>>8);buf[i+2]=(uint8_t)(w>>16);buf[i+3]=(uint8_t)(w>>24);
          }
          char hex[129],out[220];eldenHexEncode(hex,buf,n);
          snprintf(out,sizeof(out),"ELDEN READPA pa=%llx len=%u data=%s\r\n",(unsigned long long)pa,n,hex);
          eldenUsbReply(out);
        }
      }
    }
  } else if(!strncmp(gEldenUsb.command,"write ",6)) {
    const size_t length=strlen(gEldenUsb.command);
    if(!__atomic_load_n(&gEldenUsbWriteEnabled,__ATOMIC_ACQUIRE))
      eldenUsbReply("ELDEN ERR write disabled; require boot-arg ewrite=1\r\n");
    else if(length<27||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+6,gEldenUsb.session,16)||gEldenUsb.command[22]!=' ')
      eldenUsbReply("ELDEN ERR write session mismatch\r\n");
    else {
      const char *p=gEldenUsb.command+23;uint64_t va=0;uint8_t bytes[32];unsigned n=0;
      if(!eldenParseHex64(p,va)||*p!=' '||!eldenParseHexBytes(++p,bytes,sizeof(bytes),n))
        eldenUsbReply("ELDEN ERR write args; expected <hex_va> <hex_bytes<=32B>\r\n");
      else {
        vm_size_t copied=ml_nofault_copy((vm_offset_t)bytes,(vm_offset_t)va,(vm_size_t)n);
        if(copied!=n)eldenUsbReply("ELDEN ERR write fault\r\n");
        else {
          __asm__ volatile("dsb ish":::"memory");
          char ack[128];snprintf(ack,sizeof(ack),"ELDEN WRITE va=%llx len=%u ok\r\n",(unsigned long long)va,n);
          eldenUsbReply(ack);
        }
      }
    }
  } else if(!strncmp(gEldenUsb.command,"debugger ",9)) {
    if(strlen(gEldenUsb.command)!=25||strlen(gEldenUsb.session)!=16||strcmp(gEldenUsb.command+9,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR debugger session mismatch\r\n");
    else if(!elden_kdp_net_active||!elden_kdp_net_active())
      eldenUsbReply("ELDEN ERR debugger disabled; require boot-arg ekdp=1\r\n");
    else {
      eldenUsbReply("ELDEN ACK DEBUGGER entering KDP\r\n");
      for(unsigned f=0;f<32&&dwc3_queued(eldenDwc())>0;++f){dwc3_poll(eldenDwc(),16);IODelay(200);}
      Debugger("elden-kdp");
    }
  } else if(!strncmp(gEldenUsb.command,"diag-ls ",8)) {
    if(strlen(gEldenUsb.command)!=24||strlen(gEldenUsb.session)!=16||strcmp(gEldenUsb.command+8,gEldenUsb.session))
      eldenUsbReply("ELDEN ERR diag-ls session mismatch\r\n");
    else if(!elden_diag_list_crash_roots)eldenUsbReply("ELDEN ERR diag-ls unavailable\r\n");
    else {elden_diag_list_crash_roots();eldenUsbReply("ELDEN ACK DIAG_LS\r\n");}
  } else if(!strncmp(gEldenUsb.command,"diag-tail ",10)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<28||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+10,gEldenUsb.session,16)||gEldenUsb.command[26]!=' ')
      eldenUsbReply("ELDEN ERR diag-tail session mismatch\r\n");
    else if(!elden_diag_dump_file_tail)eldenUsbReply("ELDEN ERR diag-tail unavailable\r\n");
    else {
      int rc=elden_diag_dump_file_tail(gEldenUsb.command+27,8192u);
      if(rc!=0)eldenUsbReply("ELDEN ERR diag-tail failed\r\n");
      else eldenUsbReply("ELDEN ACK DIAG_TAIL\r\n");
    }
  } else if(!strncmp(gEldenUsb.command,"kthread ",8)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<26||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+8,gEldenUsb.session,16)||gEldenUsb.command[24]!=' ')
      eldenUsbReply("ELDEN ERR kthread session mismatch\r\n");
    else if(!elden_kthread_report)eldenUsbReply("ELDEN ERR kthread unavailable\r\n");
    else {static char kout[256];elden_kthread_report(gEldenUsb.command+25,kout,sizeof(kout));eldenUsbReply(kout[0]?kout:"ELDEN ERR kthread not found\r\n");}
  } else if(!strncmp(gEldenUsb.command,"usb.xdci ",9)) {
    const size_t length=strlen(gEldenUsb.command);
    if(length<25||strlen(gEldenUsb.session)!=16||strncmp(gEldenUsb.command+9,gEldenUsb.session,16)||
       (gEldenUsb.command[25]!='\0'&&gEldenUsb.command[25]!=' '))
      eldenUsbReply("ELDEN ERR usb.xdci session mismatch\r\n");
    else if(!__atomic_load_n(&gEldenUsbAppleMode,__ATOMIC_ACQUIRE))
      eldenUsbReply("ELDEN ERR usb.xdci disabled; boot with eusb=apple\r\n");
    else if(__atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE))
      eldenUsbReply("ELDEN ERR usb.xdci mutually exclusive with ecdc2=1\r\n");
    else if(!elden_usb_xdci_handoff)
      eldenUsbReply("ELDEN ERR usb.xdci not linked\r\n");
    else {
      unsigned timeoutSec=__atomic_load_n(&gEldenUsbAppleTimeoutSec,__ATOMIC_ACQUIRE);
      bool argsOk=true;
      if(gEldenUsb.command[25]==' ') {
        const char *p=gEldenUsb.command+26;
        if(!eldenParseU32(p,timeoutSec,600u)||*p!='\0'||timeoutSec<5u)argsOk=false;
      }
      if(!argsOk)eldenUsbReply("ELDEN ERR usb.xdci args; timeout 5..600s\r\n");
      else {
        char ack[128];
        snprintf(ack,sizeof(ack),"ELDEN ACK USB_XDCI session=%s timeout=%u; draining-cdc\r\n",gEldenUsb.session,timeoutSec);
        if(eldenUsbReply(ack)) {
          __atomic_store_n(&gEldenUsbAppleTimeoutSec,timeoutSec,__ATOMIC_RELEASE);
          __atomic_store_n(&gEldenUsbApplePending,1u,__ATOMIC_RELEASE);
        } else eldenUsbReply("ELDEN ERR usb.xdci tx-busy\r\n");
      }
    }
  } else if(!strcmp(gEldenUsb.command,"reboot-fastboot")||!strcmp(gEldenUsb.command,"reboot")) {
    eldenUsbReply("ELDEN ERR reboot-unqualified; use the validated recovery path\r\n");
  } else if(gEldenUsb.commandBytes)eldenUsbReply("ELDEN COMMANDS ping status; no shell or memory writes\r\n");
  gEldenUsb.commandBytes=0;gEldenUsb.commandOverflow=false;
}
static bool eldenUsbPump(bool commands,struct dwc3_snapshot *snapOut=nullptr) {
  int pollRc=dwc3_poll(eldenDwc(),16);
  if(pollRc<0){gEldenUsb.failed=true;__atomic_store_n(&gEldenUsbBudgetUa,0,__ATOMIC_RELEASE);return false;}
  bool hadIo=(pollRc>0);
  struct dwc3_snapshot power;dwc3_snapshot(eldenDwc(),&power);
  if(snapOut)*snapOut=power;
  const unsigned link=(power.dsts>>18)&15;
  uint32_t budget=0;
  if(link==0)budget=power.configured&&power.dtr?ELDEN_USB_CONFIG_MAX_MA*1000u:100000u;
  else if(link==2||link==3)budget=2000u;
  if(power.failed||gEldenUsb.failed)budget=0;
  if(budget!=__atomic_load_n(&gEldenUsbBudgetUa,__ATOMIC_ACQUIRE)) {
    char line[160];snprintf(line,sizeof(line),"\nELDEN_USB_BUDGET configured=%u dtr=%u link=%u budget=%u descriptor-ma=%u\n",
        power.configured,power.dtr,link,budget,(unsigned)ELDEN_USB_CONFIG_MAX_MA);
    for(const char *p=line;*p;++p)elden_usb_log_putc(*p);
  }
  __atomic_store_n(&gEldenUsbBudgetUa,budget,__ATOMIC_RELEASE);
  if(commands) {
    uint8_t rx[128];size_t n=dwc3_read(eldenDwc(),rx,sizeof(rx));
    if(n)hadIo=true;
    for(size_t i=0;i<n;i++) {
      uint8_t c=rx[i];
      if(c=='\r'||c=='\n')eldenUsbCommand();
      else if(c>=32&&c<=126) {
        if(gEldenUsb.commandBytes<sizeof(gEldenUsb.command)-1)gEldenUsb.command[gEldenUsb.commandBytes++]=(char)c;
        else gEldenUsb.commandOverflow=true;
      } else gEldenUsb.commandOverflow=true;
    }
  }
#if defined(ELDEN_SDAM_RECOVERY) && ELDEN_SDAM_RECOVERY
  // tx_used is decremented on actual IN completion. Stop adding logs until the ACK has left the controller.
  if(__atomic_load_n(&gEldenRpcHoldLogs,__ATOMIC_ACQUIRE)){
    if(dwc3_queued(eldenDwc())==0)__atomic_store_n(&gEldenRpcAckComplete,1,__ATOMIC_RELEASE);
    return true;
  }
#endif
  if(dwc3_ready(eldenDwc())) {
    size_t queued=dwc3_queued(eldenDwc());
    if(queued>DWC3_TX_BYTES){gEldenUsb.failed=true;__atomic_store_n(&gEldenUsbBudgetUa,0,__ATOMIC_RELEASE);return false;}
    size_t available=DWC3_TX_BYTES-queued;if(available>sizeof(gEldenUsb.txScratch))available=sizeof(gEldenUsb.txScratch);
    size_t n=eldenUsbTakeLog(gEldenUsb.txScratch,available);
    if(n){hadIo=true;size_t sent=dwc3_queue(eldenDwc(),gEldenUsb.txScratch,n);gEldenUsb.txBytes+=sent;if(sent!=n){gEldenUsb.failed=true;__atomic_store_n(&gEldenUsbBudgetUa,0,__ATOMIC_RELEASE);}}
  }
  return hadIo;
}
extern "C" void elden_usb_panic_drain(void) {
  if(!gEldenUsb.active||gEldenUsb.failed||current_processor()!=gEldenUsb.processor)return;
  if(!__sync_bool_compare_and_swap(&gEldenUsb.busy,0,1))return;
  eldenUsbPhyWake("panic");
  // Bounded, nonallocating drain; never execute received commands during panic.
  for(unsigned i=0;i<4&&!gEldenUsb.failed;i++)eldenUsbPump(false);
  __sync_lock_release(&gEldenUsb.busy);
}
static bool eldenUsbInitialize() {
  gEldenUsb.stage="cache geometry";
  uint64_t ctr;__asm__ volatile("mrs %0, ctr_el0":"=r"(ctr));
  if((4U<<((ctr>>16)&15))!=64){IOLog("ELDEN_USB: unsupported cache-line size\n");return false;}
  gEldenUsb.stage="inherited clocks and power";
  gEldenUsb.gcc=mapPhys(ELDEN_USB_GCC_PHYS,ELDEN_USB_GCC_BYTES,gEldenUsb.gccMap);if(!gEldenUsb.gcc)return false;
  uint32_t power=eldenUsbRead(gEldenUsb.gcc,ELDEN_USB_GDSCR),master=eldenUsbRead(gEldenUsb.gcc,ELDEN_USB_MASTER_CLK);
  uint32_t cfg=eldenUsbRead(gEldenUsb.gcc,ELDEN_USB_CFG_CLK),aggre=eldenUsbRead(gEldenUsb.gcc,ELDEN_USB_AGGRE_CLK);
  IOLog("ELDEN_USB: SM8750 power=%08x master=%08x cfg=%08x aggre=%08x\n",power,master,cfg,aggre);
  if(!(power&0x80000000U)||(power&1)||((master|cfg|aggre)&0x80000000U)) {
    IOLog("ELDEN_USB: inherited clocks/power unavailable; no controller write\n");return false;
  }
  gEldenUsb.stage="MMIO mapping and inherited device role";
  gEldenUsb.regs=mapPhys(ELDEN_USB_DWC_PHYS,ELDEN_USB_DWC_BYTES,gEldenUsb.regsMap);
  gEldenUsb.smmu=mapPhys(ELDEN_USB_SMMU_PHYS,ELDEN_USB_SMMU_BYTES,gEldenUsb.smmuMap);
  gEldenUsb.qs=mapPhys(ELDEN_USB_QSCRATCH_PHYS,ELDEN_USB_QSCRATCH_BYTES,gEldenUsb.qsMap);
  if(!gEldenUsb.regs||!gEldenUsb.smmu||!gEldenUsb.qs)return false;
  uint32_t id=eldenDwcRead(nullptr,0xc120),ctl=eldenDwcRead(nullptr,0xc110);
  unsigned width=eldenDwcRead(nullptr,0xc140)>>24;
  IOLog("ELDEN_USB: core=%08x gctl=%08x DMAwidth=%u\n",id,ctl,width);
  if(((id>>16)!=0x5533&&(id>>16)!=0x3331)||((ctl>>12)&3)!=2||width<32||width>64) {
    IOLog("ELDEN_USB: inherited core/device role refused; no controller write\n");return false;
  }
  gEldenUsb.stage="contiguous DMA allocation and width";
  gEldenUsb.dma=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
      static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous)|
      static_cast<IOOptionBits>(kIOMemoryMapperNone),DWC3_DMA_BYTES,4096);
  if(!gEldenUsb.dma)return false;
  gEldenUsb.cpu=gEldenUsb.dma->getBytesNoCopy();IOByteCount contiguous=0;
  gEldenUsb.physical=gEldenUsb.dma->getPhysicalSegment(0,&contiguous,kIOMemoryMapperNone);
  if(!gEldenUsb.cpu||!gEldenUsb.physical||(gEldenUsb.physical&4095)||contiguous<DWC3_DMA_BYTES||
      (width<64&&gEldenUsb.physical+DWC3_DMA_BYTES>(1ULL<<width)))return false;
  gEldenUsb.stage="inherited SID40 identity";
  auto route=eldenUfsIdentity(ELDEN_USB_SID,gEldenUsb.physical,DWC3_DMA_BYTES,
      [](unsigned offset){return eldenUsbRead(gEldenUsb.smmu,offset);});
  IOLog("ELDEN_USB: SID40 slot=%u CB=%u smr=%x s2cr=%x cbar=%x sctlr=%x\n",route.slot,route.bank,route.smr,route.s2cr,route.cbar,route.sctlr);
  if(route.error){IOLog("ELDEN_USB: inherited DMA identity refused; no SMMU/controller writes\n");return false;}
  const struct dwc3_platform io={nullptr,eldenDwcRead,eldenDwcWrite,eldenDwcDelay,eldenDwcSync,eldenDwcBarrier,eldenDwcTrace};
  const struct dwc3_identity identity={0x1209,0x7004,"Elden Lab","Y700 XNU Debug","ELDEN-XNU"};
  gEldenUsb.stage="DWC3 device initialization";
  int status=dwc3_init(gEldenUsb.context,sizeof(gEldenUsb.context),&io,&identity,
                       gEldenUsb.cpu,gEldenUsb.physical,DWC3_DMA_BYTES);
  if(status||gEldenUsb.failed){IOLog("ELDEN_USB: DWC3 init failed %d; DMA retained\n",status);return false;}
  if(__atomic_load_n(&gEldenUsbRingEnabled,__ATOMIC_ACQUIRE))
    dwc3_set_in_ring(eldenDwc(),1);
  if(__atomic_load_n(&gEldenUsbDualCdcEnabled,__ATOMIC_ACQUIRE)&&!__atomic_load_n(&gEldenUsbAppleMode,__ATOMIC_ACQUIRE)) {
    int drc=dwc3_set_dual_cdc(eldenDwc(),1);
    IOLog("ELDEN_USB: dual-cdc rc=%d\n",drc);
  }
  // Qualcomm documented VBUS/session-valid override; preserve other fields.
  uint32_t hs=eldenUsbRead(gEldenUsb.qs,0x10),ss=eldenUsbRead(gEldenUsb.qs,0x30);
  eldenUsbWrite(gEldenUsb.qs,0x10,hs|(1U<<20)|(1U<<28));
  eldenUsbWrite(gEldenUsb.qs,0x30,ss|(1U<<24));
  gEldenUsb.stage="DWC3 start";
  status=dwc3_start(eldenDwc());
  if(status){IOLog("ELDEN_USB: start failed %d; DMA retained\n",status);return false;}
  gEldenUsb.active=true;
  gEldenUsb.stage="awaiting host enumeration";
  IOLog("ELDEN_USB: CDC started DMA=%llx; awaiting PC DTR; no SMMU writes\n",gEldenUsb.physical);
  if(elden_kdp_net_init&&!__atomic_load_n(&gEldenUsbAppleMode,__ATOMIC_ACQUIRE))
    IOLog("ELDEN_KDP: init rc=%d\n",elden_kdp_net_init());
  return true;
}
static void eldenUsbCheckAppleXdci() {
  if(!__atomic_load_n(&gEldenUsbApplePending,__ATOMIC_ACQUIRE))return;
  for(unsigned i=0;i<250u&&dwc3_queued(eldenDwc())>0;i++) {
    if(__sync_bool_compare_and_swap(&gEldenUsb.busy,0,1)) {
      dwc3_poll(eldenDwc(),16);__sync_lock_release(&gEldenUsb.busy);
    }
    IOSleep(1);
  }
  __atomic_store_n(&gEldenUsbApplePending,0u,__ATOMIC_RELEASE);
  __atomic_store_n(&gEldenUsbAppleResumeCdc,0u,__ATOMIC_RELEASE);
  int stopRc=-16;
  for(unsigned tries=0;tries<2u;++tries) {
    if(__sync_bool_compare_and_swap(&gEldenUsb.busy,0,1)) {
      gEldenUsb.active=false;
      __atomic_store_n(&gEldenUsbBudgetUa,0u,__ATOMIC_RELEASE);
      eldenUsbPhyWake("handoff");
      stopRc=dwc3_stop(eldenDwc());
      __sync_lock_release(&gEldenUsb.busy);
      if(stopRc==0)break;
    }
    IOSleep(5);
  }
  /* R3-USB-08/09: Refuse AppleUSBXDCI handoff if DWC3 failed to halt (DEVCTRLHLT). */
  if(stopRc!=0) {
    IOLog("ELDEN_USB: eusb=apple refused; dwc3_stop failed rc=%d (DSTS=%08x); restoring COM13 CDC\n",
          stopRc,gEldenUsb.regs?eldenDwcRead(nullptr,0xc70c):0u);
    if(eldenUsbInitialize()) {
      gEldenUsb.readyReported=false;
      gEldenUsbIdle.lastActivityMs=eldenUsbNowMs();
    }
    return;
  }
  const uint32_t timeoutSec=__atomic_load_n(&gEldenUsbAppleTimeoutSec,__ATOMIC_ACQUIRE);
  const int rc=elden_usb_xdci_handoff?elden_usb_xdci_handoff(timeoutSec):-1;
  if(rc!=0) {
    IOLog("ELDEN_USB: eusb=apple handoff failed rc=%d; restoring COM13 CDC\n",rc);
    __atomic_store_n(&gEldenUsbAppleResumeCdc,1u,__ATOMIC_RELEASE);
  }
  while(!__atomic_load_n(&gEldenUsbAppleResumeCdc,__ATOMIC_ACQUIRE))IOSleep(100);
  __atomic_store_n(&gEldenUsbAppleResumeCdc,0u,__ATOMIC_RELEASE);
  if(eldenUsbInitialize()) {
    gEldenUsb.readyReported=false;
    gEldenUsbIdle.lastActivityMs=eldenUsbNowMs();
    IOLog("ELDEN_USB: COM13 CDC-ACM resumed after AppleUSBXDCI window\n");
  }
}
static void eldenUsbWorker(void *,wait_result_t) {
  gEldenUsb.processor=current_processor();
  thread_bind(gEldenUsb.processor);
  if(current_processor()!=gEldenUsb.processor)thread_block(THREAD_CONTINUE_NULL);
  if(current_processor()!=gEldenUsb.processor||!eldenUsbInitialize()) {
    __atomic_store_n(&gEldenUsb.initState,3,__ATOMIC_RELEASE);thread_terminate(current_thread());return;
  }
  __atomic_store_n(&gEldenUsb.initState,2,__ATOMIC_RELEASE);
  eldenRebootProbe();
  const unsigned idleEn=__atomic_load_n(&gEldenUsbIdleEnabled,__ATOMIC_ACQUIRE);
  if(idleEn)IOLog("ELDEN_USB_IDLE enabled=1 tiers=1/20/50/250ms hold=200ms quiet=3000ms\n");
  const unsigned phySleepEn=__atomic_load_n(&gEldenUsbPhySleepEnabled,__ATOMIC_ACQUIRE);
  if(phySleepEn)IOLog("ELDEN_USB_PHY_SLEEP enabled=1 bypass=%u hold=3000ms\n",
                      __atomic_load_n(&gEldenUsbPhySleepBypass,__ATOMIC_ACQUIRE));
  unsigned diagMs=0,diagSec=0;
  unsigned appleMs=0,appleSec=0,appleAutoDone=0;
  for(;;) {
    if(gEldenUsb.failed)break;
    eldenPowerStart();
    uint32_t sleepMs=1u;
    if(__sync_bool_compare_and_swap(&gEldenUsb.busy,0,1)) {
      if(eldenUsbPhyStaySuspended()) {
        __sync_lock_release(&gEldenUsb.busy);
        sleepMs=kEldenUsbIdleDeepMs;
      } else {
        struct dwc3_snapshot snap{};
        bool hadIo=eldenUsbPump(true,&snap);bool ready=dwc3_ready(eldenDwc());
        uint64_t nowMs=eldenUsbNowMs();
        if(idleEn)sleepMs=eldenUsbComputeSleepMs(nowMs,hadIo,&snap);
        if(phySleepEn)eldenUsbPhyTryEnter(nowMs,hadIo,&snap);
        __sync_lock_release(&gEldenUsb.busy);
        if(ready&&!gEldenUsb.readyReported){gEldenUsb.readyReported=true;IOLog("ELDEN_USB: host connected; console stream active\n");}
        if(__atomic_load_n(&gEldenUserTrapSeen,__ATOMIC_ACQUIRE)&&!gEldenUsb.userReported){gEldenUsb.userReported=true;IOLog("ELDEN_BOOT: PID1 AArch64 EL0 BSD syscall observed after init exec\n");}
      }
    }
    if(__builtin_expect(__atomic_load_n(&gEldenUsbAppleMode,__ATOMIC_RELAXED)!=0,0)) {
      if(!appleAutoDone&&__atomic_load_n(&gEldenUsbAppleAuto,__ATOMIC_ACQUIRE)!=0) {
        appleMs+=sleepMs;
        while(appleMs>=1000u) {
          appleMs-=1000u;
          if(++appleSec>=__atomic_load_n(&gEldenUsbAppleDelaySec,__ATOMIC_ACQUIRE)) {
            appleAutoDone=1u;
            __atomic_store_n(&gEldenUsbApplePending,1u,__ATOMIC_RELEASE);
            break;
          }
        }
      }
      eldenUsbCheckAppleXdci();
    }
    if(__builtin_expect(__atomic_load_n(&gEldenDiagCacheLogEnabled,__ATOMIC_RELAXED)!=0,0)) {
      diagMs+=sleepMs;
      while(diagMs>=1000u){diagMs-=1000u;++diagSec;if(elden_cache_loader_log_tick)elden_cache_loader_log_tick(diagSec);}
    }
    IOSleep(sleepMs);
  }
  __atomic_store_n(&gEldenUsbBudgetUa,0,__ATOMIC_RELEASE);
  int exitStopRc=0;
  if(__sync_bool_compare_and_swap(&gEldenUsb.busy,0,1)){eldenUsbPhyWake("stop");exitStopRc=dwc3_stop(eldenDwc());__sync_lock_release(&gEldenUsb.busy);}
  IOLog("ELDEN_USB: stopped stop_rc=%d trace=%u a=%x b=%x; DMA retained\n",exitStopRc,gEldenUsb.traceEvent,gEldenUsb.traceA,gEldenUsb.traceB);
  thread_terminate(current_thread());
}
static void eldenStartUsbDebug() {
  unsigned enabled=0;bool present=PE_parse_boot_argn("elden-usb-debug",&enabled,sizeof(enabled));
  IOLog("ELDEN_USB request present=%u enabled=%u\n",(unsigned)present,enabled);
  if(enabled!=1)return;
  unsigned faults=0;PE_parse_boot_argn("elden-userfault-log",&faults,sizeof(faults));
  __atomic_store_n(&gEldenUserFaultEnabled,faults==1,__ATOMIC_RELEASE);
  unsigned writeEn=0;PE_parse_boot_argn("ewrite",&writeEn,sizeof(writeEn));
  __atomic_store_n(&gEldenUsbWriteEnabled,writeEn==1,__ATOMIC_RELEASE);
  unsigned ringEn=0;PE_parse_boot_argn("eusb-ring",&ringEn,sizeof(ringEn));
  __atomic_store_n(&gEldenUsbRingEnabled,ringEn==1,__ATOMIC_RELEASE);
  unsigned dualEn=0;PE_parse_boot_argn("ecdc2",&dualEn,sizeof(dualEn));
  __atomic_store_n(&gEldenUsbDualCdcEnabled,dualEn==1,__ATOMIC_RELEASE);
  char eusbMode[16]={};
  bool appleReq=PE_parse_boot_argn("eusb",eusbMode,sizeof(eusbMode))&&!strcmp(eusbMode,"apple");
  if(appleReq&&dualEn==1) {
    appleReq=false;
    IOLog("ELDEN_USB: eusb=apple refused (mutually exclusive with ecdc2=1); keeping Dual-CDC\n");
  }
  if(appleReq) {
    unsigned appleTimeout=120u,appleAuto=1u,appleDelay=15u;
    if(PE_parse_boot_argn("eusb-apple-sec",&appleTimeout,sizeof(appleTimeout))) {
      if(appleTimeout==0u) {
        unsigned ar=0u,dl=0u;
        PE_parse_boot_argn("elden-autoreturn",&ar,sizeof(ar));
        if(PE_parse_boot_argn("elden-deadline",&dl,sizeof(dl))&&dl)ar=dl;
        if(ar<90u||ar>3600u){appleTimeout=120u;IOLog("ELDEN_USB: eusb-apple-sec=0 clamped to 120s (no elden-deadline armed)\n");}
      } else if(appleTimeout<15u)appleTimeout=15u;
      else if(appleTimeout>600u)appleTimeout=600u;
    }
    PE_parse_boot_argn("eusb-apple-auto",&appleAuto,sizeof(appleAuto));
    if(PE_parse_boot_argn("eusb-apple-delay",&appleDelay,sizeof(appleDelay))){if(appleDelay<5u)appleDelay=5u;if(appleDelay>120u)appleDelay=120u;}
    __atomic_store_n(&gEldenUsbDualCdcEnabled,0u,__ATOMIC_RELEASE);
    __atomic_store_n(&gEldenUsbAppleTimeoutSec,appleTimeout,__ATOMIC_RELEASE);
    __atomic_store_n(&gEldenUsbAppleAuto,appleAuto!=0u,__ATOMIC_RELEASE);
    __atomic_store_n(&gEldenUsbAppleDelaySec,appleDelay,__ATOMIC_RELEASE);
    __atomic_store_n(&gEldenUsbAppleMode,1u,__ATOMIC_RELEASE);
    IOLog("ELDEN_USB: eusb=apple armed auto=%u delay=%us timeout=%us (ecdc2=0)\n",appleAuto!=0u,appleDelay,appleTimeout);
  }
  unsigned cacheLogEn=0;PE_parse_boot_argn("cache-log",&cacheLogEn,sizeof(cacheLogEn));
  __atomic_store_n(&gEldenDiagCacheLogEnabled,cacheLogEn==1,__ATOMIC_RELEASE);
  unsigned usbIdleEn=kEldenUsbIdleDefault;PE_parse_boot_argn("eusb-idle",&usbIdleEn,sizeof(usbIdleEn));
  __atomic_store_n(&gEldenUsbIdleEnabled,usbIdleEn==1u,__ATOMIC_RELEASE);
  unsigned usbPhySleepEn=kEldenUsbPhySleepDefault;
  PE_parse_boot_argn("elden-usb-phy-sleep",&usbPhySleepEn,sizeof(usbPhySleepEn));
  memset(eusbMode,0,sizeof(eusbMode));
  bool eusbApple=PE_parse_boot_argn("eusb",eusbMode,sizeof(eusbMode)) && strcmp(eusbMode,"apple")==0;
  __atomic_store_n(&gEldenUsbPhySleepBypass,eusbApple?1u:0u,__ATOMIC_RELEASE);
  __atomic_store_n(&gEldenUsbPhySleepEnabled,(usbPhySleepEn==1u && !eusbApple)?1u:0u,__ATOMIC_RELEASE);
  if(__sync_bool_compare_and_swap(&gEldenUsb.attempted,0,1)) {
    strlcpy(gEldenUsb.session,"unbound",sizeof(gEldenUsb.session));
    // Public per-boot correlation token, not a key or a static image ID.
    snprintf(gEldenUsb.bootNonce,sizeof(gEldenUsb.bootNonce),"%016llx",(unsigned long long)early_random());
    PE_parse_boot_argn("elden-debug-session",gEldenUsb.session,sizeof(gEldenUsb.session));
    gEldenUsb.session[sizeof(gEldenUsb.session)-1]=0;
    bool sessionValid=strlen(gEldenUsb.session)==16;
    for(unsigned i=0;sessionValid&&i<16;i++)if(!((gEldenUsb.session[i]>='0'&&gEldenUsb.session[i]<='9')||
        (gEldenUsb.session[i]>='a'&&gEldenUsb.session[i]<='f')))sessionValid=false;
    if(!sessionValid)strlcpy(gEldenUsb.session,"unbound",sizeof(gEldenUsb.session));
    gEldenUsb.stage="worker creation";__atomic_store_n(&gEldenUsb.initState,1,__ATOMIC_RELEASE);
    thread_t thread=nullptr;
    if(kernel_thread_start(eldenUsbWorker,nullptr,&thread)==KERN_SUCCESS)thread_deallocate(thread);
    else {__atomic_store_n(&gEldenUsb.initState,3,__ATOMIC_RELEASE);IOLog("ELDEN_USB: worker creation failed; controller untouched\n");}
  }
  unsigned required=0;PE_parse_boot_argn("elden-usb-required",&required,sizeof(required));
  if(required==1) {
    for(unsigned i=0;i<500&&__atomic_load_n(&gEldenUsb.initState,__ATOMIC_ACQUIRE)==1;i++)IOSleep(10);
    unsigned state=__atomic_load_n(&gEldenUsb.initState,__ATOMIC_ACQUIRE);
    if(state!=2)panic("ELDEN_USB qualification: state=%u stage=%s trace=%u a=%x b=%x; controller DMA retained",state,
                     gEldenUsb.stage?gEldenUsb.stage:"unknown",gEldenUsb.traceEvent,gEldenUsb.traceA,gEldenUsb.traceB);
  }
}
#endif
