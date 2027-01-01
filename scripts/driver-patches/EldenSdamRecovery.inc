// SPDX-License-Identifier: BSD-2-Clause-Patent
// Opt-in SDAM reboot reason through the measured HLOS-owned SPMI v7 channel.
// No ownership changes, no disk writes, no PMIC operation in panic context.
#if defined(ELDEN_SDAM_RECOVERY) && ELDEN_SDAM_RECOVERY
#include "EldenSpmiRestart.h"
#include "EldenRebootOwnership.h"
#include <sys/reboot.h>
extern "C" int reboot_kernel(int,char *);
extern "C" void *proc_find(int pid) __attribute__((weak_import));
extern "C" int proc_rele(void *p) __attribute__((weak_import));
extern "C" void psignal(void *p,int signum) __attribute__((weak_import));
extern "C" boolean_t ml_set_interrupts_enabled(boolean_t enable);
extern "C" kern_return_t DebuggerXCallEnter(boolean_t proceed_on_sync_failure,bool is_stackshot) __attribute__((weak_import));
extern "C" int elden_pd_bootstrap_request_stop(void) __attribute__((weak_import));
extern "C" int elden_dc_noop_request_stop(void) __attribute__((weak_import));
extern "C" int elden_dc_native_request_stop(void) __attribute__((weak_import));
extern "C" int elden_ulog_filter_request_stop(void) __attribute__((weak_import));
extern "C" int elden_backlight_request_stop(void) __attribute__((weak_import));
extern "C" int elden_wcn_request_stop(void) __attribute__((weak_import));
extern "C" int elden_camera_stop_for_reboot(void) __attribute__((weak_import));
extern "C" int elden_wake_stop_for_reboot(void) __attribute__((weak_import));
extern "C" int elden_video_stop_for_reboot(void) __attribute__((weak_import));
extern "C" int elden_audio_stop_for_reboot(void) __attribute__((weak_import));
#if defined(ELDEN_TOUCH_RUNTIME) && ELDEN_TOUCH_RUNTIME
extern "C" int elden_touch_request_stop(void);
#endif
#if defined(ELDEN_THERMAL_RUNTIME) && ELDEN_THERMAL_RUNTIME
extern "C" int elden_thermal_request_stop(void);
#endif
extern "C" volatile uint32_t native_data_persist_state;
extern "C" uint64_t native_owner_data_seed_size;
static volatile unsigned gEldenRpcState;
static void eldenStartRecoveryDeadline(void);
static struct {
  OSSharedPtr<IOMemoryMap> coreMap,ownerMap,observerMap,writerMap;
  uintptr_t core,owner,observer,writer;
  volatile unsigned armed,stage;
  uint32_t status;
  uint8_t before,desired,after;
  char session[24];
} gEldenSdam;
static void eldenSdamLog(const char *s){while(*s)elden_usb_log_putc(*s++);}
static void eldenSdamWrite(uintptr_t base,unsigned offset,uint32_t value){
  uintptr_t address=base+offset;
  __asm__ volatile("dsb sy\n\tstr %w0,[%1]\n\tdsb sy"::"r"(value),"r"(address):"memory");
}
static bool eldenSdamDone(uintptr_t base){
  for(unsigned i=0;i<10000;i++){
    uint32_t status=read32(base,8);gEldenSdam.status=status;
    if(status&1)return (status&0xe)==0;
    IODelay(1);
  }
  return false;
}
static bool eldenSdamRead(uint8_t *value){
  eldenSdamWrite(gEldenSdam.observer,0,elden_spmi::read_command);
  if(!eldenSdamDone(gEldenSdam.observer))return false;
  *value=(uint8_t)read32(gEldenSdam.observer,0x18);return true;
}
static bool eldenArmSdamRecovery(void){
  unsigned enabled=0,delay=0,usb=0;
  PE_parse_boot_argn("elden-return-fastboot",&enabled,sizeof(enabled));if(!enabled)return true;
  if(__atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)==1)return true;
  PE_parse_boot_argn("elden-panic-delay",&delay,sizeof(delay));PE_parse_boot_argn("elden-usb-debug",&usb,sizeof(usb));
  if(enabled!=1||delay!=180||usb!=1)return false;
  PE_parse_boot_argn("elden-debug-session",gEldenSdam.session,sizeof(gEldenSdam.session));
  if(strlen(gEldenSdam.session)!=16)return false;
  for(unsigned i=0;i<16;i++)if(!((gEldenSdam.session[i]>='0'&&gEldenSdam.session[i]<='9')||(gEldenSdam.session[i]>='a'&&gEldenSdam.session[i]<='f')))return false;
  uint64_t hz;__asm__ volatile("mrs %0,cntfrq_el0":"=r"(hz));if(hz!=19200000)return false;
  IOSleep(3000);
  gEldenSdam.stage=1;
  gEldenSdam.core=mapPhys(ELDEN_REBOOT_CORE_PHYS,ELDEN_REBOOT_CORE_BYTES,gEldenSdam.coreMap);
  gEldenSdam.owner=mapPhys(ELDEN_REBOOT_OWNER_PHYS,ELDEN_REBOOT_OWNER_BYTES,gEldenSdam.ownerMap);
  if(!gEldenSdam.core||!gEldenSdam.owner)return false;
  unsigned apid=0;
  if(!elden_spmi::select([](unsigned off){return read32(gEldenSdam.core,off);},
      [](unsigned off){return read32(gEldenSdam.owner,off);},&apid))return false;
  gEldenSdam.stage=2;
  uint64_t obs=ELDEN_REBOOT_OBSERVER_PHYS+0x8000ULL*ELDEN_REBOOT_EE+0x20ULL*apid;
  uintptr_t obsPage=mapPhys(obs&~4095ULL,4096,gEldenSdam.observerMap);
  gEldenSdam.writer=mapPhys(ELDEN_REBOOT_RW_PHYS+0x1000ULL*apid,4096,gEldenSdam.writerMap);
  if(!obsPage||!gEldenSdam.writer)return false;
  gEldenSdam.observer=obsPage+(obs&4095);
  gEldenSdam.stage=3;if(!eldenSdamRead(&gEldenSdam.before))return false;
  gEldenSdam.desired=elden_spmi::bootloader(gEldenSdam.before);
  gEldenSdam.stage=4;
  eldenSdamWrite(gEldenSdam.writer,0x10,gEldenSdam.desired);
  eldenSdamWrite(gEldenSdam.writer,0,elden_spmi::write_command);
  if(!eldenSdamDone(gEldenSdam.writer))return false;
  gEldenSdam.stage=5;if(!eldenSdamRead(&gEldenSdam.after)||gEldenSdam.after!=gEldenSdam.desired)return false;
  __atomic_store_n(&gEldenSdam.armed,1,__ATOMIC_RELEASE);
  char line[200];snprintf(line,sizeof(line),"\nELDEN_RECOVERY armed SDAM sid0:7148 apid=%u before=%02x after=%02x mask=fe session=%s; no disk writes\n",apid,gEldenSdam.before,gEldenSdam.after,gEldenSdam.session);eldenSdamLog(line);
  eldenStartRecoveryDeadline();
  return true;
}
static __attribute__((noreturn)) void eldenSdamResetNow(void){
  register uint64_t x0 __asm__("x0")=0x84000009,x1 __asm__("x1")=0,x2 __asm__("x2")=0,x3 __asm__("x3")=0;
  __asm__ volatile("dsb sy\n\tsmc #0":"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3)::"memory");
  for(;;)__asm__ volatile("wfe");
}
extern "C" int elden_recovery_armed(void){
  return __atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)==1;
}
extern "C" int elden_reboot_in_progress(void){
  return __atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)>=2;
}
extern "C" int elden_recovery_rpc_ready(void){
  bool dataQualified=(native_owner_data_seed_size==536870912ULL||native_owner_data_seed_size==2147483648ULL||native_owner_data_seed_size==118111600640ULL)&&native_data_persist_state==0;
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
  dataQualified=dataQualified||elden_data_rpc_ready();
#endif
  return __atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)==1 &&
    __atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)==0 && native_owner_cache_status==0 &&
    native_owner_data_status==0 && dataQualified;
}
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
#pragma pack(4)
struct elden_vfsstatfs {
  uint32_t f_bsize; size_t f_iosize;
  uint64_t f_blocks,f_bfree,f_bavail,f_bused,f_files,f_ffree;
  struct { int32_t val[2]; } f_fsid;
  uint32_t f_owner; uint64_t f_flags;
  char f_fstypename[16]; char f_mntonname[1024]; char f_mntfromname[1024];
  uint32_t f_fssubtype; void *f_reserved[2];
};
#pragma pack()
extern "C" {
  int elden_data_reboot_fence(void);
  void *vfs_context_kernel(void);
  int vnode_lookup(const char *,int,void **,void *);
  void *vnode_mount(void *);
  int vnode_put(void *);
  struct elden_vfsstatfs *vfs_statfs(void *);
  int vfs_unmountbyfsid(void *,int,void *);
  int elden_gpu_quiesce_for_reboot(uint32_t timeout_us) __attribute__((weak_import));
  uint32_t armcpu_spi_park_to_boot(void) __attribute__((weak_import));
}
static int eldenUnmountMountPath(const char *path,const char *expectFs,bool writableOnly){
  void *ctx=vfs_context_kernel();if(!ctx)return 22;
  int lastErr=0;
  for(unsigned iter=0;iter<4;iter++){
    void *vp=nullptr;int err=vnode_lookup(path,0x01,&vp,ctx);
    if(err||!vp)return iter?0:err;
    void *mp=vnode_mount(vp);struct elden_vfsstatfs *sf=mp?vfs_statfs(mp):nullptr;
    bool match=sf&&!strcmp(sf->f_fstypename,expectFs)&&(!writableOnly||!(sf->f_flags&1ULL));
    struct { int32_t val[2]; } fsid={{0,0}};if(match){fsid.val[0]=sf->f_fsid.val[0];fsid.val[1]=sf->f_fsid.val[1];}
    vnode_put(vp);
    if(!match)return lastErr;
    lastErr=vfs_unmountbyfsid(&fsid,0x00080000,ctx);
    char line[160];snprintf(line,sizeof(line),"\nELDEN_DATA UNMOUNT path=%s fs=%s err=%d\n",path,expectFs,lastErr);eldenSdamLog(line);
    if(lastErr||writableOnly)return lastErr;
  }
  return lastErr;
}
static void eldenShutdownPersistentData(void){
  /* R8-PWR-02: Unmount Wave 30e UI + LaunchDaemons + core bindfs overlays deepest-first before /private/var APFS. */
  static const char *const overlays[]={
    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/7570.iPadOS_17_Background-834w-1112h@2x~ipad.ca",
    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/7570.iPadOS_17_Floating-834w-1112h@2x~ipad.ca",
    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper",
    "/System/Library/PrivateFrameworks/CMCapture.framework",
    "/System/Library/LaunchDaemons",
    "/System/Library/xpc",
    "/usr/libexec",
    "/usr/sbin",
    "/usr/lib",
    "/System/Library/CoreServices"
  };
  for(unsigned i=0;i<sizeof(overlays)/sizeof(overlays[0]);i++)(void)eldenUnmountMountPath(overlays[i],"bindfs",false);
  int derr=eldenUnmountMountPath("/private/var","apfs",true);
  if(derr){char line[128];snprintf(line,sizeof(line),"\nELDEN_DATA UNMOUNT_WARN path=/private/var err=%d\n",derr);eldenSdamLog(line);}
  (void)elden_data_reboot_fence();
}
#endif
static void eldenQuiesceUserspace(void){
  // Match XNU proc_shutdown() step 1 without its 26s msleep timeout or /var/log writes:
  // signal PID 1 (launchd) with SIGTERM (15) so KeepAlive daemons stop respawning before
  // WCN/BT teardown and persistent bindfs/APFS unmount.
  if(proc_find && psignal && proc_rele){
    void *initp=proc_find(1);
    if(initp){
      psignal(initp,15);
      (void)proc_rele(initp);
      eldenSdamLog("\nELDEN_RPC QUIESCE init=SIGTERM\n");
      /* R8-PWR-02: Give launchd a bounded 200ms window to stop respawning daemons before teardown. */
      IOSleep(200);
    }
  }
}
struct EldenStopTask {
  const char *name;
  int (*fn)(void);
  uint32_t bit;
  volatile int result;
};
static volatile uint32_t gEldenStopDoneMask;
static volatile uint32_t gEldenStopTargetMask;
static int eldenStopTouchShim(void){
#if defined(ELDEN_TOUCH_RUNTIME) && ELDEN_TOUCH_RUNTIME
  return elden_touch_request_stop();
#else
  return 1;
#endif
}
static int eldenStopThermalShim(void){
#if defined(ELDEN_THERMAL_RUNTIME) && ELDEN_THERMAL_RUNTIME
  return elden_thermal_request_stop();
#else
  return 1;
#endif
}
static struct EldenStopTask gEldenStopTasks[]={
  {"ELDEN_WCN",         nullptr, 1u<<0, 0},
  {"ELDEN_ULOG_FILTER", nullptr, 1u<<1, 0},
  {"ELDEN_DC_NOOP",     nullptr, 1u<<2, 0},
  {"ELDEN_DC_NATIVE",   nullptr, 1u<<3, 0},
  {"ELDEN_BACKLIGHT",   nullptr, 1u<<4, 0},
  {"ELDEN_PD_BOOT",     nullptr, 1u<<5, 0},
  {"ELDEN_TOUCH",       eldenStopTouchShim,   1u<<6, 0},
  {"ELDEN_THERMAL",     eldenStopThermalShim, 1u<<7, 0},
  {"ELDEN_CAMERA",      nullptr, 1u<<8, 0},
  {"ELDEN_WAKE",        nullptr, 1u<<9, 0},
  {"ELDEN_VIDEO",       nullptr, 1u<<10, 0},
  {"ELDEN_AUDIO",       nullptr, 1u<<11, 0},
};
static void eldenStopWorker(void *arg,wait_result_t){
  struct EldenStopTask *task=static_cast<struct EldenStopTask *>(arg);
  if(task && task->fn){
    __atomic_store_n(&task->result,task->fn(),__ATOMIC_RELEASE);
    __atomic_fetch_or(&gEldenStopDoneMask,task->bit,__ATOMIC_RELEASE);
  }
  thread_terminate(current_thread());
}
static uint64_t eldenShutdownNowTicks(void){
  uint64_t t=0;__asm__ volatile("mrs %0,cntpct_el0":"=r"(t));return t;
}
static void eldenRecoveryShutdown(void){
  static constexpr uint64_t kGlobalDeadlineSec=12ULL;
  const uint64_t startTicks=eldenShutdownNowTicks();
  const uint64_t deadlineTicks=startTicks+19200000ULL*kGlobalDeadlineSec;
  __atomic_store_n(&gEldenRpcHoldLogs,0,__ATOMIC_RELEASE);
  /* Phase 1: Quiesce userspace and drain/fence GPU strictly BEFORE UFS/APFS shutdown. */
  eldenQuiesceUserspace();
  if(elden_gpu_quiesce_for_reboot){
    int grc=elden_gpu_quiesce_for_reboot(2000000u);
    char gline[128];snprintf(gline,sizeof(gline),"\nELDEN_GPU RPC quiesce rc=%d\n",grc);eldenSdamLog(gline);
  }
  /* Phase 2: Parallel fan-out of peripheral stoppers under shared 12 s global deadline. */
  gEldenStopTasks[0].fn=elden_wcn_request_stop;
  gEldenStopTasks[1].fn=elden_ulog_filter_request_stop;
  gEldenStopTasks[2].fn=elden_dc_noop_request_stop;
  gEldenStopTasks[3].fn=elden_dc_native_request_stop;
  gEldenStopTasks[4].fn=elden_backlight_request_stop;
  gEldenStopTasks[5].fn=elden_pd_bootstrap_request_stop;
  gEldenStopTasks[8].fn=elden_camera_stop_for_reboot;
  gEldenStopTasks[9].fn=elden_wake_stop_for_reboot;
  gEldenStopTasks[10].fn=elden_video_stop_for_reboot;
  gEldenStopTasks[11].fn=elden_audio_stop_for_reboot;
  __atomic_store_n(&gEldenStopDoneMask,0u,__ATOMIC_RELEASE);
  uint32_t targetMask=0u;
  const unsigned taskCount=(unsigned)(sizeof(gEldenStopTasks)/sizeof(gEldenStopTasks[0]));
  for(unsigned i=0;i<taskCount;++i){
    if(!gEldenStopTasks[i].fn)continue;
#if !(defined(ELDEN_TOUCH_RUNTIME) && ELDEN_TOUCH_RUNTIME)
    if(gEldenStopTasks[i].bit==(1u<<6))continue;
#endif
#if !(defined(ELDEN_THERMAL_RUNTIME) && ELDEN_THERMAL_RUNTIME)
    if(gEldenStopTasks[i].bit==(1u<<7))continue;
#endif
    gEldenStopTasks[i].result=0;
    thread_t t=nullptr;
    if(kernel_thread_start(eldenStopWorker,&gEldenStopTasks[i],&t)==KERN_SUCCESS){
      targetMask|=gEldenStopTasks[i].bit;
      thread_deallocate(t);
    }else{
      char eline[128];snprintf(eline,sizeof(eline),"\n%s RPC stop_spawn_fail=1\n",gEldenStopTasks[i].name);eldenSdamLog(eline);
    }
  }
  __atomic_store_n(&gEldenStopTargetMask,targetMask,__ATOMIC_RELEASE);
  while((__atomic_load_n(&gEldenStopDoneMask,__ATOMIC_ACQUIRE)&targetMask)!=targetMask &&
        eldenShutdownNowTicks()<deadlineTicks){
    IOSleep(20);
  }
  const uint32_t doneMask=__atomic_load_n(&gEldenStopDoneMask,__ATOMIC_ACQUIRE);
  if((doneMask&targetMask)!=targetMask){
    char dline[140];snprintf(dline,sizeof(dline),"\nELDEN_RPC SHUTDOWN_DEADLINE_EXPIRED done=0x%x target=0x%x limit_s=%llu\n",doneMask,targetMask,(unsigned long long)kGlobalDeadlineSec);eldenSdamLog(dline);
  }
  for(unsigned i=0;i<taskCount;++i){
    if(!(targetMask&gEldenStopTasks[i].bit))continue;
    char sline[128];snprintf(sline,sizeof(sline),"\n%s RPC stop=%d done=%u\n",gEldenStopTasks[i].name,__atomic_load_n(&gEldenStopTasks[i].result,__ATOMIC_ACQUIRE),(doneMask&gEldenStopTasks[i].bit)?1u:0u);eldenSdamLog(sline);
  }
  if(eldenShutdownNowTicks()<deadlineTicks)IOSleep(200);
  // The only writable filesystem is a volatile, size-checked RAM Data volume.
  // RB_QUICK still syncs it and executes the normal kernel reboot sequence.
  int rebootFlags=RB_QUICK;
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
  if(storeMode()==2)eldenShutdownPersistentData();
#endif
  /* R8-PWR-02: Park retargeted peripheral SPIs back to boot CPU before platform reset. */
  if(armcpu_spi_park_to_boot)(void)armcpu_spi_park_to_boot();
  int error=reboot_kernel(rebootFlags,nullptr);
  char line[100];snprintf(line,sizeof(line),"\nELDEN_RPC reboot_kernel returned %d; no second request\n",error);eldenSdamLog(line);
  thread_terminate(current_thread());
}
static void eldenRpcWorker(void *,wait_result_t){
  thread_bind(gEldenUsb.processor);
  if(current_processor()!=gEldenUsb.processor)thread_block(THREAD_CONTINUE_NULL);
  for(unsigned i=0;i<500&&!__atomic_load_n(&gEldenRpcAckComplete,__ATOMIC_ACQUIRE)&&
      __atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)==1;i++)IOSleep(10);
  if(current_processor()!=gEldenUsb.processor || !__atomic_load_n(&gEldenRpcAckComplete,__ATOMIC_ACQUIRE)){
    __atomic_store_n(&gEldenRpcHoldLogs,0,__ATOMIC_RELEASE);
    if(elden_reboot_ack_cancel(&gEldenRpcState))eldenSdamLog("\nELDEN_RPC cancelled: ACK transfer not complete\n");
    thread_terminate(current_thread());return;
  }
  if(!elden_reboot_ack_commit(&gEldenRpcState)){thread_terminate(current_thread());return;}
  eldenSdamLog("\nELDEN_RPC ACK_COMMITTED; preparing filesystem shutdown\n");
  eldenRecoveryShutdown();
}
extern "C" int elden_recovery_rpc_schedule(void){
  if(!elden_recovery_rpc_ready()||!elden_reboot_request(&gEldenRpcState))return -1;
  thread_t thread=nullptr;
  if(kernel_thread_start(eldenRpcWorker,nullptr,&thread)!=KERN_SUCCESS){elden_reboot_ack_cancel(&gEldenRpcState);return -2;}
  thread_deallocate(thread);return 0;
}
static struct {
  processor_t processor;
  uint64_t expires;
  volatile unsigned state; // 0 absent,1 armed,2 fired,3 ineligible,4 other owner,5 disabled(daily)
} gEldenDeadline;
static uint64_t eldenDeadlineCounter(void){uint64_t n;__asm__ volatile("mrs %0,cntpct_el0":"=r"(n));return n;}
static bool eldenDeadlineDataReady(void){
  // B1-K8: match elden_recovery_rpc_ready() — allow both RAM Data and fenced persistent Data (storeMode()==2).
  bool dataQualified=native_data_persist_state==0&&(native_owner_data_seed_size==536870912ULL||native_owner_data_seed_size==2147483648ULL||native_owner_data_seed_size==118111600640ULL);
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
  dataQualified=dataQualified||elden_data_rpc_ready();
#endif
  return dataQualified&&native_owner_cache_status==0&&native_owner_data_status==0&&elden_recovery_armed();
}
extern "C" unsigned elden_recovery_deadline_remaining(void){
  const unsigned st=__atomic_load_n(&gEldenDeadline.state,__ATOMIC_ACQUIRE);
  if(!eldenDeadlineDataReady()||__atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)!=0)return 0;
  if(st==5u)return 86400u;
  if(st!=1u)return 0;
  uint64_t now=eldenDeadlineCounter();return now<gEldenDeadline.expires?(unsigned)((gEldenDeadline.expires-now)/19200000ULL):0;
}
static void eldenDeadlineWorker(void *,wait_result_t){
  thread_bind(gEldenDeadline.processor);
  if(current_processor()!=gEldenDeadline.processor)thread_block(THREAD_CONTINUE_NULL);
  while(eldenDeadlineCounter()<gEldenDeadline.expires)IOSleep(100);
  if(current_processor()!=gEldenDeadline.processor||!eldenDeadlineDataReady()){
    __atomic_store_n(&gEldenDeadline.state,3u,__ATOMIC_RELEASE);
    eldenSdamLog("\nELDEN_RECOVERY DEADLINE_HOLD: data store or processor qualification lost\n");
    thread_terminate(current_thread());return;
  }
  if(!elden_reboot_deadline_commit(&gEldenRpcState)){
    __atomic_store_n(&gEldenDeadline.state,4u,__ATOMIC_RELEASE);
    thread_terminate(current_thread());return;
  }
  __atomic_store_n(&gEldenDeadline.state,2u,__ATOMIC_RELEASE);
  eldenSdamLog("\nELDEN_RECOVERY DEADLINE_FIRED; no USB ACK required; preparing filesystem shutdown\n");
  eldenRecoveryShutdown();
}
static void eldenStartRecoveryDeadline(void){
  unsigned seconds=0,overrideSec=0;
  PE_parse_boot_argn("elden-autoreturn",&seconds,sizeof(seconds));
  if(PE_parse_boot_argn("elden-deadline",&overrideSec,sizeof(overrideSec))&&overrideSec)seconds=overrideSec;
  if(!seconds){
    gEldenDeadline.processor=current_processor();
    gEldenDeadline.expires=0;
    __atomic_store_n(&gEldenDeadline.state,5u,__ATOMIC_RELEASE);
    char line[160];snprintf(line,sizeof(line),"\nELDEN_RECOVERY DEADLINE_DISABLED session=%s mode=daily; USB RPC + manual shutdown active\n",gEldenSdam.session);eldenSdamLog(line);
    return;
  }
  if(seconds<90||seconds>3600){eldenSdamLog("\nELDEN_RECOVERY DEADLINE_REFUSED: seconds outside 90..3600\n");return;}
  gEldenDeadline.processor=current_processor();gEldenDeadline.expires=eldenDeadlineCounter()+19200000ULL*seconds;
  __atomic_store_n(&gEldenDeadline.state,1u,__ATOMIC_RELEASE);thread_t t=nullptr;
  if(kernel_thread_start(eldenDeadlineWorker,nullptr,&t)!=KERN_SUCCESS){
    __atomic_store_n(&gEldenDeadline.state,0u,__ATOMIC_RELEASE);eldenSdamLog("\nELDEN_RECOVERY DEADLINE_REFUSED: worker allocation\n");return;
  }
  thread_deallocate(t);char line[140];snprintf(line,sizeof(line),"\nELDEN_RECOVERY DEADLINE_ARMED session=%s seconds=%u persistent-safe; independent of USB\n",gEldenSdam.session,seconds);eldenSdamLog(line);
}
extern "C" void elden_rpc_halt(void){
  if(__atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)!=2||__atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)!=1)return;
  eldenSdamLog("\nELDEN_RPC RESET_AFTER_SYNC route=sdam-v7\n");
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
  if(!elden_data_recovery_reset_ready()){
    /* G16.1-AUTO-01: launchd may beat eldenRecoveryShutdown() into reboot_kernel();
     * flush & close the persistent fence here before refusing reset. */
    if(ml_get_interrupts_enabled()&&preemption_enabled()&&elden_data_reboot_fence()){
      eldenSdamLog("\nELDEN_DATA RESET_FENCE_FROM_HALT durable=1\n");
    } else {
      eldenSdamLog("\nELDEN_DATA RESET_HOLD: storage fence not durable\n");
      for(;;){elden_usb_panic_drain();IODelay(1000);} // do not fall through to PE reset
    }
  }
#endif
  // Park peer SMP cores before draining USB CDC so userspace threads cannot
  // page-fault against stopped disk3/disk5 during the 100ms drain window.
  (void)ml_set_interrupts_enabled(FALSE);
  if(DebuggerXCallEnter)(void)DebuggerXCallEnter(TRUE,false);
  for(unsigned i=0;i<100;i++){elden_usb_panic_drain();IODelay(1000);}
  eldenSdamResetNow();
}
extern "C" void elden_panic_return_to_fastboot(void){
  if(__atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)!=1)return;
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
  if(!elden_data_panic_reset_ready()){
    eldenSdamLog("\nELDEN_DATA PANIC_HOLD: outstanding or uncertain write; auto-reset not armed\n");return;
  }
#endif
  uint64_t hz,start,now;__asm__ volatile("mrs %0,cntfrq_el0\n\tmrs %1,cntpct_el0":"=r"(hz),"=r"(start));if(hz!=19200000)return;
  unsigned earlyWdt=1u;
  PE_parse_boot_argn("elden-early-wdt",&earlyWdt,sizeof(earlyWdt));
  const uint64_t waitSec=(earlyWdt!=0u)?15ULL:180ULL;
  char line[160];snprintf(line,sizeof(line),"\nELDEN_RECOVERY PANIC_WAIT session=%s seconds=%llu early_wdt=%u route=sdam-v7\n",gEldenSdam.session,(unsigned long long)waitSec,earlyWdt?1u:0u);eldenSdamLog(line);
  do{elden_usb_panic_drain();__asm__ volatile("mrs %0,cntpct_el0":"=r"(now));IODelay(1000);}while(now-start<hz*waitSec);
  eldenSdamLog("\nELDEN_RECOVERY PSCI_RESET route=sdam-v7\n");
  for(unsigned i=0;i<100;i++){elden_usb_panic_drain();IODelay(1000);}
  eldenSdamResetNow();
}
#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE
extern "C" int elden_data_reboot_fence(void){
  if(__atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)!=2||storeMode()!=2)return 1;
  int ready=elden_data_recovery_close();
  eldenSdamLog(ready?"\nELDEN_DATA REBOOT_FENCE durable=1 closed=1\n":"\nELDEN_DATA REBOOT_FENCE refused\n");
  return ready;
}
#endif
#endif
