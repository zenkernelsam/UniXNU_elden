"""Adapt pinned ShengUfs queue methods to Elden's owned memory and recovery."""
from pathlib import Path
import hashlib,json,re,sys
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'drivers/EldenUfsWait'))
from Source import source as wait_source,recovery as wait_recovery,replace,cpu_source
from PrdtSource import function,header

def upstream(name):
    pins=json.loads((HERE/'upstream/source.json').read_text());data=(HERE/'upstream'/name).read_bytes()
    if hashlib.sha256(data).hexdigest()!=pins['files'][name]:raise ValueError('Upstream queue input differs')
    return data.decode()

def layout():return upstream('RootTransportLayout.h').encode()

def prelude():
    path=ROOT/'drivers/EldenUsbThermal/TranslationSurvey.h'
    method=function(path.read_text(),'static void translate(').replace('static void translate(','static void queueTranslate(')
    return (HERE/'NativePrelude.inc').read_text().replace('@TRANSLATE@',method).encode()

def commands():
    text=upstream('RootCommands.h')
    text='// SPDX-License-Identifier: BSD-2-Clause-Patent\n'+text[text.index('struct HardwareTransferPort'):]
    text=replace(text,'  uint32_t seen = 0;', '  uint32_t seen = 0, lastDoorbell = 0;')
    text=replace(text,'return (read32 (gHost.hc, 0x58) & slot.bit) ? 1U : 0U;',
                 'lastDoorbell=read32(gHost.hc,0x58);return (lastDoorbell & slot.bit) ? 1U : 0U;')
    text=text.replace('hostWaitCompletion (slot.index, seen, started);','hostWaitCompletion (slot.index, seen, started, deadline);')
    begin=text.index('static bool gZeroCopy = true;');end=text.index('static IOReturn hostIssue',begin)
    text=text[:begin]+text[end:]
    text=text.replace('gHost.poisoned = true;', 'queueSignalFault();').replace('  gHost.ready = false;\n','')
    text=text.replace('if (gHost.poisoned)', 'if (queueFailed() || queueFinalStop())')
    text=replace(text,'  gRootDiagnostic.command++;','  gRootDiagnostic.command=static_cast<uint32_t>(__atomic_add_fetch(&gQueueCommands,1ull,__ATOMIC_RELAXED));')
    text=text.replace('(hostInterruptMode () ? 1U << 24 : 0U)','(1U << 24)')
    ring='''  __atomic_or_fetch (&gOutstanding, slot.bit, __ATOMIC_RELEASE);
  gSlotOpcode[slot.index] = slot.ucd[slot.ucd[0] == 1 ? 16 : 12];
  __atomic_store_n (&gSlotIssuedAt[slot.index], mach_absolute_time (), __ATOMIC_RELAXED);
  hostWrite (0x58, slot.bit);
  return kIOReturnSuccess;'''
    text=replace(text,ring,'  return nativeRingSlot(slot);')
    done='''  __atomic_store_n (&gSlotIssuedAt[slot.index], 0, __ATOMIC_RELAXED);
  if (end == UfsTransferEnd::Completed) {
    __atomic_and_fetch (&gOutstanding, ~slot.bit, __ATOMIC_RELEASE);
    hostWaitDone (port.started);
  }'''
    text=replace(text,done,'  hostWaitDone(port.started);')
    text=text.replace('if (hostBuildPrdsToTable (buffer, dataBytes, table) != prds) return kIOReturnBadArgument;','return kIOReturnBadArgument;')
    text=replace(text,'  if (!gListUncached) cacheCivac (slot.utrd, 32);\n  cacheCivac (slot.ucd, kPrdtOffset + 16 * (entries ? entries : 1U));\n  if (dataBytes) cacheCivac (prds ? buffer : slot.data, dataBytes);',
                 '''  /* R2-UFS-03 & Coherent SMMU: on HW-coherent Stage-1 DMA only an outer-shareable
   * store barrier is needed; on non-coherent bypass, aligned device-to-CPU reads
   * (direction == 2) use dc ivac (cacheInvalidate) instead of dc civac to avoid dirty
   * writeback racing with DMA and halve cache traffic. */
  if (gUfsCoherent) {
    __asm__ volatile ("dsb oshst" ::: "memory");
  } else {
    if (!gListUncached) cacheCivac (slot.utrd, 32);
    cacheCivac (slot.ucd, kPrdtOffset + 16 * (entries ? entries : 1U));
    if (dataBytes && !__atomic_load_n(&gUfsProbing, __ATOMIC_ACQUIRE)) {
      const void *dmaBuf = prds ? buffer : slot.data;
      const uintptr_t dmaVa = reinterpret_cast<uintptr_t>(dmaBuf);
      if (direction == 2U && (dmaVa & 63U) == 0U && (dataBytes & 63U) == 0U)
        cacheInvalidate (dmaBuf, dataBytes);
      else
        cacheCivac (dmaBuf, dataBytes);
    } else if (dataBytes) {
      __asm__ volatile ("dsb oshst" ::: "memory");
    }
  }''')
    text=replace(text,'  cacheInvalidate (slot.ucd, kPrdtOffset);\n  if (dataBytes && direction != 1) cacheInvalidate (buffer ? buffer : slot.data, dataBytes);',
                 '''  if (gUfsCoherent) {
    __asm__ volatile ("dmb oshld" ::: "memory");
  } else {
    cacheInvalidate (slot.ucd, kPrdtOffset);
    if (dataBytes && direction != 1 && !__atomic_load_n(&gUfsProbing, __ATOMIC_ACQUIRE)) {
      const void *rxBuf = buffer ? buffer : slot.data;
      const uintptr_t rxVa = reinterpret_cast<uintptr_t>(rxBuf);
      if ((rxVa & 63U) == 0U && (dataBytes & 63U) == 0U)
        cacheInvalidate (rxBuf, dataBytes);
      else
        cacheCivac (rxBuf, dataBytes);
    } else __asm__ volatile ("dmb oshld" ::: "memory");
  }''')
    text=replace(text,'  *ocs = state.ocs;','''  *ocs = state.ocs;
  if(end==UfsTransferEnd::Completed&&!nativeCompleteSlot(slot,port.lastDoorbell,state.ocs,state.interruptSeen)){
    queueSignalFault();return recordTransport(kIOReturnIOError,*ocs);
  }''')
    text=text.replace('recordTransport (','recordSlotTransport (slot, ').replace('recordTransport(','recordSlotTransport(slot,')
    text=text.replace('static IOReturn hostProtocolError (uint32_t reason)','static IOReturn hostProtocolError (const UfsSlot &slot,uint32_t reason)')
    text=text.replace('return hostProtocolError (','return hostProtocolError (slot, ')
    # Bring-up callers consume slot0's legacy response/data area before media
    # publication. They nevertheless use the same checked issue/lease path.
    text=text.replace('  const UfsSlot slot = ufsSlot (0);','''  NativeSlotGuard guard;if(!guard.valid||guard.slot.index!=0)return kIOReturnNotReady;
  const UfsSlot &slot=guard.slot;''')
    old='  return hostScsiDir (ufsSlot (0), lun, cdb, cdbLength, dataBytes ? 2U : 0U, dataBytes, timeoutUs, scsiStatus);'
    text=replace(text,old,'''  NativeSlotGuard guard;if(!guard.valid||guard.slot.index!=0)return kIOReturnNotReady;
  return hostScsiDir (guard.slot, lun, cdb, cdbLength, dataBytes ? 2U : 0U, dataBytes, timeoutUs, scsiStatus);''')
    begin=text.index('// ---- Command slots');end=text.index('// ---- Persistent store',begin)
    text=text[:begin]+(HERE/'NativeRead.inc').read_text()+'\n'+text[end:]
    for name,result in [('hostLogOpen','false'),('hostStoreOpen','false'),('hostWrite4k','kIOReturnNotWritable'),('hostSyncCache','kIOReturnNotWritable')]:
        marker=('static bool ' if result=='false' else 'static IOReturn ')+name+' ('
        old=function(text,marker);signature=old[:old.index('{')]
        text=replace(text,old,signature+'{ return '+result+'; }')
    text=text.replace('gRootDiagnostic.','slot.diagnostic->')
    if 'gHost.ready' in text or 'gHost.poisoned' in text or 'gRootDiagnostic' in text:raise ValueError('Shared command decision remains')
    return text.encode()

def completion():
    text=(ROOT/'drivers/EldenUfsWait/EldenUfsCompletion.inc').read_text()
    text=replace(text,'static uint32_t eldenUfsGeneration(){return __atomic_load_n(&eldenUfsGen,__ATOMIC_ACQUIRE);}',
                 'static uint32_t eldenUfsGeneration(unsigned slot){return __atomic_load_n(&gSlotGen[slot],__ATOMIC_ACQUIRE);}')
    text=replace(text,'''    if(previous!=EldenIrqClosed){
        __atomic_add_fetch(&eldenUfsGen,1u,__ATOMIC_RELEASE);
        thread_wakeup((event_t)&eldenUfsGen);
    }''','''    if(previous!=EldenIrqClosed){
        __atomic_add_fetch(&eldenUfsGen,1u,__ATOMIC_RELEASE);
        for(unsigned i=0;i<gSlotCount;i++){
            __atomic_add_fetch(&gSlotGen[i],1u,__ATOMIC_RELEASE);thread_wakeup((event_t)&gSlotGen[i]);
        }
        thread_wakeup((event_t)&gQueuePool);
    }''')
    old=function(text,'static void eldenUfsInterrupt(')
    text=replace(text,old,'''static void eldenUfsInterrupt(void*){
    uint32_t status=read32(gHost.hc,0x20);
    if(status&1){hostWrite(0x20,1);__atomic_add_fetch(&eldenUfsIrqs,1ull,__ATOMIC_RELAXED);}
    else __atomic_add_fetch(&eldenUfsIrqSpurious,1ull,__ATOMIC_RELAXED);
    if(__atomic_load_n(&eldenUfsIrqState,__ATOMIC_ACQUIRE)==EldenIrqClosed)return;
    if(status&kUfsFatalStatus){queueSignalFault();return;}
    if(!(status&1))return;
    uint32_t done=__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE)&~read32(gHost.hc,0x58);
    while(done){
        unsigned entry=static_cast<unsigned>(__builtin_ctz(done));done&=done-1;
        int slot=gEntrySlot[entry];if(slot<0||static_cast<unsigned>(slot)>=gSlotCount)continue;
        const UfsSlot &s=gSlotGeom[slot];
        if(!gListUncached&&!gUfsCoherent)cacheInvalidate(s.utrd,64);
        else __asm__ volatile("dmb oshld":::"memory");
        // A peer IRQ can land between publishing Outstanding and ringing DB.
        // OCS15 keeps that not-yet-accepted command registered for its real IRQ.
        if((*reinterpret_cast<volatile uint32_t*>(s.utrd+8)&255)==15)continue;
        __atomic_and_fetch(&gOutstanding,~s.bit,__ATOMIC_ACQ_REL);
        __atomic_add_fetch(&gSlotGen[slot],1u,__ATOMIC_RELEASE);
        thread_wakeup((event_t)&gSlotGen[slot]);
    }
}''')
    text=replace(text,'static bool eldenUfsCompletionWait(uint32_t seen,uint64_t started,uint64_t deadline)',
                 'static bool eldenUfsCompletionWait(unsigned slot,uint32_t seen,uint64_t started,uint64_t deadline)')
    text=replace(text,'!(read32(gHost.hc,0x58)&1)){','!(read32(gHost.hc,0x58)&gSlotGeom[slot].bit)){')
    text=text.replace('eldenUfsGeneration()','eldenUfsGeneration(slot)').replace('(event_t)&eldenUfsGen','(event_t)&gSlotGen[slot]')
    text+='''
static void hostWaitCompletion(unsigned slot,uint32_t seen,uint64_t started,uint64_t deadline){
    if(eldenUfsCompletionWait(slot,seen,started,deadline))return;
    uint64_t until;clock_interval_to_deadline(2,kMicrosecondScale,&until);
    while(mach_absolute_time()<until)__asm__ volatile("yield");
}
static void hostWaitDone(uint64_t started){eldenUfsWaitAccount(mach_absolute_time()-started);}
static IOReturn hostScsiDir(const UfsSlot &slot,uint8_t lun,const uint8_t *cdb,unsigned cdbLength,unsigned direction,uint32_t dataBytes,uint32_t timeoutUs,uint32_t *scsiStatus,const UfsPrd *prd,unsigned prds,const void *buffer);
static __attribute__((noinline)) IOReturn eldenUfsHaltSyncCache(void){
    if(!__atomic_load_n(&gHost.ready,__ATOMIC_ACQUIRE)||!gHost.hc||queueFailed()||queueFinalStop())
        return kIOReturnNotReady;
    uint8_t cdb[10]={0x35};
    IOReturn last=kIOReturnNotReady;
    for(unsigned attempt=0;attempt<2u;++attempt){
        NativeSlotGuard guard;
        if(!guard.valid)return kIOReturnNotReady;
        uint32_t scsi=0;
        last=hostScsiDir(guard.slot,0u,cdb,10u,0u,0u,500000u,&scsi,nullptr,0u,nullptr);
        if(last==kIOReturnSuccess)return kIOReturnSuccess;
        if(queueFailed()||queueFinalStop())break;
    }
    return last;
}
extern "C" void elden_ufs_queue_halt(){
    /* G16A-UFS (post-Red-Team P1 fix): Stop IRQ (pure poll), drain doorbell (0x58),
     * issue bounded SYNCHRONIZE CACHE(10) (0x35) via eldenUfsHaltSyncCache() BEFORE
     * setting gQueueFinalStop=1 (so nativeSlotTake/hostScsiDir accept the sync slot),
     * then freeze new queue admissions, drain again, clear IE (0x24), and clear
     * AHIT (0x18) / UTRLRSR RUN (0x60) only when 0x58 == 0. */
    eldenUfsIrqStop();
    if(gHost.hc){
        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);
    }
    if(!panic_active()&&__atomic_load_n(&gHost.ready,__ATOMIC_ACQUIRE)&&gHost.hc&&!read32(gHost.hc,0x58)){
        (void)eldenUfsHaltSyncCache();
    }
    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);
    thread_wakeup((event_t)&gQueuePool);
    if(gHost.hc){
        for(unsigned w=0;w<50000u&&(read32(gHost.hc,0x58)||__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE));++w)IODelay(10);
        hostWrite(0x24,0u); /* IE = 0 */
        if(!read32(gHost.hc,0x58)&&!__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE)){
            hostWrite(0x18,0u); /* AHIT = 0 (disable Auto-H8) */
            hostWrite(0x60,0u); /* UTRLRSR RUN = 0 */
            for(unsigned w=0;w<10000u&&(read32(gHost.hc,0x60)&1u);++w)IODelay(10);
        }
    }
}
'''
    return text.encode()

def root_queue():
    path=ROOT/'profiles/v91/native-build/extra/3a22f86e4324/RootQueue.h';data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!='3a22f86e432446a3cd7267078c195cfca5b8bb1c2bd55741e67d265de97c6447':raise ValueError('Root queue parent differs')
    return data.decode().replace('gHost.phys','gUtrlPhys').encode()

def recovery():
    text=wait_recovery().decode()
    text=replace(text,'extern "C" void elden_ufs_wait_shutdown(void);','extern "C" void elden_ufs_wait_shutdown(void);\nextern "C" void elden_ufs_queue_halt(void);')
    marker='  eldenSdamLog("\\nELDEN_RPC RESET_AFTER_SYNC route=sdam-v7\\n");'
    return replace(text,marker,'  elden_ufs_queue_halt();\n'+marker).encode()

def source():
    text=wait_source().decode()
    text=replace(text,'#include <kern/thread.h>','#include <kern/thread.h>\n#include "QueueCore.h"\n#include "DmaPlan.h"\n#include "QueueCore.cpp"\n#include "DmaPlan.cpp"\n#include "EldenUfsCoherentSmmu.h"\nextern "C" void elden_smmu_ufs_route_write_lock(void) __attribute__((weak_import));\nextern "C" void elden_smmu_ufs_route_write_unlock(void) __attribute__((weak_import));\nextern "C" int elden_smmu_ufs_route_set_bank(uint32_t,uint32_t,uint32_t) __attribute__((weak_import));\nextern "C" int elden_smmu_ufs_route_set_slot(uint32_t,uint32_t,uint32_t) __attribute__((weak_import));')
    text=replace(text,'  uintptr_t smmu = 0, cb = 0;','  uintptr_t smmu = 0, cb = 0;\n  uint32_t dmaBytes = 0;')
    text=replace(text,'#include "RootQueue.h"','#include "EldenQueuePrelude.inc"\n#include "RootQueue.h"')
    start=text.index('  gRootDiagnostic.stage = "DMA allocation";',text.index('static bool hostBringUp'))
    end=text.index('  uint32_t report[3] = { 0, 0, 0 };',start)
    text=text[:start]+'''  gRootDiagnostic.stage = "DMA allocation";
  if(!eldenAllocateQueue(why))return false;
'''+text[end:]
    text=replace(text,'smmuBypassStream (0x60, gHost.smmuMap, report, gHost.phys, kDmaBytes);',
                 '''smmuBypassStream (0x60, gHost.smmuMap, report, gHost.phys, gHost.dmaBytes);
  {
    /* Sprint 13A: Opt-in UFS 4.1 HW-coherent Stage-1 SMMU (elden-ufs-coherent=1, default 0).
     * Registers claimed bank in [60..63] and slot 0 in BootRoute.c under the shared rwlock. */
    uint32_t coherentOpt = 0u;
    (void)PE_parse_boot_argn("elden-ufs-coherent", &coherentOpt, sizeof(coherentOpt));
    if (coherentOpt != 0u && gHost.smmu) {
      uint8_t *tblVa = nullptr;
      uint64_t tblPa = 0;
      auto *tblDma = nativeContiguous(8192u, &tblVa, &tblPa);
      if (tblDma && eldenufs::eldenUfsBuildIdentityTable(reinterpret_cast<uint64_t *>(tblVa), tblPa)) {
        cacheCivac(tblVa, 8192u);
        __asm__ volatile("dsb sy" ::: "memory");
        eldenufs::UfsCoherentSmmuIo cio = {};
        cio.ctx = reinterpret_cast<void *>(gHost.smmu);
        cio.read32 = [](void *c, uint32_t off) -> uint32_t { return read32(reinterpret_cast<uintptr_t>(c), off); };
        cio.write32 = [](void *c, uint32_t off, uint32_t val) { write32(reinterpret_cast<uintptr_t>(c), off, val); __asm__ volatile("dsb sy" ::: "memory"); };
        cio.delay_us = [](void *, uint32_t us) { IODelay(us); };
        cio.route_write_lock = [](void *) { if (&elden_smmu_ufs_route_write_lock) elden_smmu_ufs_route_write_lock(); };
        cio.route_write_unlock = [](void *) { if (&elden_smmu_ufs_route_write_unlock) elden_smmu_ufs_route_write_unlock(); };
        cio.route_set_bank = [](void *, uint32_t b, uint32_t cb, uint32_t c2) -> int { return (&elden_smmu_ufs_route_set_bank) ? elden_smmu_ufs_route_set_bank(b, cb, c2) : 0; };
        cio.route_set_slot = [](void *, uint32_t s, uint32_t smr, uint32_t s2cr) -> int { return (&elden_smmu_ufs_route_set_slot) ? elden_smmu_ufs_route_set_slot(s, smr, s2cr) : 0; };
        eldenufs::UfsCoherentSmmuResult cres = {};
        int crc = eldenufs::eldenUfsProgramCoherentSmmu(cio, tblPa, &cres);
        if (crc == 0 && cres.active) {
          gUfsCoherentTblDma = tblDma; /* Retains tblDma until rollback; freed on snoop FAIL */
          gUfsCoherentBank = cres.bank;
          gUfsCoherentPages = cres.pages;
          IOLog("ELDEN_UFS_COHERENT staged=1 bank=%u asid=%u cbar=%08x sctlr=%08x s2cr=%08x\\n",
                cres.bank, cres.asid, cres.cbar, cres.sctlr, cres.s2cr);
        } else {
          tblDma->release();
          IOLog("ELDEN_UFS_COHERENT active=0 rc=%d err=%s (kept CB0 bypass)\\n",
                crc, cres.error ? cres.error : "unknown");
        }
      } else if (tblDma) {
        tblDma->release();
      }
    }
  }''')
    text=replace(text,'  if (!hostStartQueue (why)) return false;','  if(!eldenUpgradeQueue(why))return false;\n  if (!hostStartQueue (why)) return false;')
    text=replace(text,'      gHost.ready = true;\n      eldenUfsIrqStart();\n      return true;',
                 '''      gHost.ready = true;
      eldenUfsIrqStart();
      /* ShengUfs@e4bff38 snoop verification gate: prove controller snoops dirty CPU
       * cache lines on zero-copy DMA before omitting cache maintenance (gUfsCoherent). */
      if (gUfsCoherentBank != 0xffffffffu && gHost.smmu && !queueFailed()) {
        uint8_t *ref = static_cast<uint8_t *>(IOMalloc(4096u));
        uint8_t *probe = eldenAllocateSnapshot(4096u);
        bool snoopOk = false;
        if (ref && probe && hostRead4k(0, 1, 1, ref) == kIOReturnSuccess && memcmp(ref, "EFI PART", 8) == 0) {
          memset(probe, 0x5a, 4096u); /* dirty CPU cache lines; NOT cleaned under gUfsProbing */
          __atomic_store_n(&gUfsProbing, 1u, __ATOMIC_RELEASE);
          const IOReturn prc = hostRead4k(0, 1, 1, probe);
          __atomic_store_n(&gUfsProbing, 0u, __ATOMIC_RELEASE);
          const uint32_t cbFsr = read32(gHost.smmu, (gUfsCoherentPages + gUfsCoherentBank) * 4096u + 0x58u);
          snoopOk = (prc == kIOReturnSuccess && cbFsr == 0u && memcmp(probe, ref, 4096u) == 0);
        }
        if (ref) IOFree(ref, 4096u);
        if (snoopOk) {
          gUfsCoherent = true;
          IOLog("ELDEN_UFS_COHERENT active=1 snoop=PASS bank=%u\\n", gUfsCoherentBank);
        } else {
          gUfsCoherent = false;
          if (!queueFailed() && !read32(gHost.hc, 0x58u)) {
            eldenufs::UfsCoherentSmmuIo rio = {};
            rio.ctx = reinterpret_cast<void *>(gHost.smmu);
            rio.read32 = [](void *c, uint32_t off) -> uint32_t { return read32(reinterpret_cast<uintptr_t>(c), off); };
            rio.write32 = [](void *c, uint32_t off, uint32_t val) { write32(reinterpret_cast<uintptr_t>(c), off, val); __asm__ volatile("dsb sy" ::: "memory"); };
            rio.delay_us = [](void *, uint32_t us) { IODelay(us); };
            rio.route_write_lock = [](void *) { if (&elden_smmu_ufs_route_write_lock) elden_smmu_ufs_route_write_lock(); };
            rio.route_write_unlock = [](void *) { if (&elden_smmu_ufs_route_write_unlock) elden_smmu_ufs_route_write_unlock(); };
            rio.route_set_bank = [](void *, uint32_t b, uint32_t cb, uint32_t c2) -> int { return (&elden_smmu_ufs_route_set_bank) ? elden_smmu_ufs_route_set_bank(b, cb, c2) : 0; };
            rio.route_set_slot = [](void *, uint32_t s, uint32_t smr, uint32_t s2cr) -> int { return (&elden_smmu_ufs_route_set_slot) ? elden_smmu_ufs_route_set_slot(s, smr, s2cr) : 0; };
            eldenufs::eldenUfsRollbackCoherentSmmu(rio, gUfsCoherentPages, gUfsCoherentBank);
          }
          if (gUfsCoherentTblDma) {
            gUfsCoherentTblDma->release();
            gUfsCoherentTblDma = nullptr;
          }
          gUfsCoherentBank = 0xffffffffu;
          IOLog("ELDEN_UFS_COHERENT active=0 snoop=FAIL fallback=bypass\\n");
        }
      }
      return true;''')
    text=replace(text,'''  uint8_t *bounce = nullptr;
  IOLock *windowLock = nullptr;
  bool online = false;''',(HERE/'NativeWindow.inc').read_text())
    text=replace(text,'''  bounce = static_cast<uint8_t *> (IOMalloc (kDataMax));
  if (!bounce) {
    return false;
  }''','''  for(unsigned i=0;i<kBounces;i++){
    bounces[i]=eldenAllocateSnapshot(kDataMax);if(!bounces[i])return false;
    bounceFree|=1u<<i;
  }''')
    text=replace(text,'  if (!bounce || !windowLock || !IOBlockStorageDevice::start (provider)) {',
                 '  if (!bounces[0] || !windowLock || !IOBlockStorageDevice::start (provider)) {')
    text=replace(text,'    IOLock *mutex;\n    IOMemoryDescriptor *buffer;','    IOMemoryDescriptor *buffer;')
    text=replace(text,'    void lock () { IOLockLock (mutex); }\n    void unlock () { IOLockUnlock (mutex); }',
                 '    void lock () {} // this request owns its snapshot\n    void unlock () {}')
    text=replace(text,'  } operations = { windowLock, buffer','  } operations = { buffer')
    text=replace(text,'  UfsWindowResult outcome = ufsReadWindow (operations, absolute, bytes, block, count, bounce);',
                 '''  uint8_t *bounce=takeBounce();
  if(!bounce)return kIOReturnNotReady;
  UfsWindowResult outcome = ufsReadWindow (operations, absolute, bytes, block, count, bounce);
  giveBounce(bounce);''')
    text=replace(text,'''  if (bounce) {
    IOFree (bounce, kDataMax);
    bounce = nullptr;
  }''','''  for(unsigned i=0;i<kBounces;i++)if(bounces[i]){eldenRetireSnapshot(bounces[i]);bounces[i]=nullptr;}
  bounceFree=0;''')
    stores={}
    def store(match):
        key=f'@QUEUE_STORE_{len(stores)}@';field,value=match.groups()
        stores[key]=f'__atomic_store_n(&gHost.{field},{value},__ATOMIC_RELEASE);';return key
    text=re.sub(r'gHost\.(ready|poisoned)\s*=\s*(true|false);',store,text)
    for field in ('ready','poisoned'):text=text.replace('gHost.'+field,'__atomic_load_n(&gHost.'+field+',__ATOMIC_ACQUIRE)')
    for key,value in stores.items():text=text.replace(key,value)
    return wire_verified_table_cache(text).encode()

def wire_verified_table_cache(text):
    text=replace(text,'''#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK
  struct vr_view verified = {};
  vm_offset_t verifiedStorage = 0;
  vm_size_t verifiedStorageBytes = 0;
  bool configureVerification ();
#endif''','''#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK
  struct vr_view verified = {};
  vm_offset_t verifiedStorage = 0;
  vm_size_t verifiedStorageBytes = 0;
  VrootTable vrootTable = {};
  vm_offset_t tableHashStorage = 0, tableIndexStorage = 0;
  vm_size_t tableHashBytes = 0, tableIndexBytes = 0;
  bool configureVerification ();
#endif''')
    text=replace(text,'class NativeUfsBlock : public IOBlockStorageDevice {','''#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK
#include "VerifiedTableCache.h"
static VrootTableCache gVrootCache;
static IOLock *gVrootLock = nullptr;
static uint32_t gVrootCacheMiB = 8;
static bool gVrootCacheParsed = false;
struct VrootKernelOps {
  void lock () { IOLockLock (gVrootLock); }
  void unlock () { IOLockUnlock (gVrootLock); }
  void sleep (void *event) { IOLockSleep (gVrootLock, event, THREAD_UNINT); }
  void wakeup (void *event) { IOLockWakeup (gVrootLock, event, false); }
  bool readPage (const VrootTable &table, uint64_t page, void *dst) {
    return hostRead4k (0, table.firstLba + page, 1, dst) == kIOReturnSuccess;
  }
  bool sha256 (const void *data, size_t bytes, uint8_t out[32]) { return vr_xnu_crypto.sha256 (data, bytes, out) != 0; }
};
static bool vrootCacheWanted () {
  if (!gVrootCacheParsed) {
    uint32_t mib = 0;
    if (PE_parse_boot_argn ("native-vroot-cache", &mib, sizeof (mib))) gVrootCacheMiB = mib;
    gVrootCacheParsed = true;
  }
  return gVrootCacheMiB != 0;
}
static bool vrootCacheReady () {
  if (gVrootCache.count) return true;
  if (gVrootCacheMiB > UINT32_MAX / 256) return false;
  const uint32_t count = gVrootCacheMiB * 256;
  const vm_size_t pageBytes = static_cast<vm_size_t> (count) * 4096;
  const vm_size_t entryBytes = round_page (static_cast<vm_size_t> (count) * sizeof (VrootCacheEntry));
  vm_offset_t pages = 0, entries = 0;
  if (!gVrootLock && !(gVrootLock = IOLockAlloc ())) return false;
  if (kmem_alloc (kernel_map, &pages, pageBytes, static_cast<kma_flags_t> (KMA_KOBJECT | KMA_DATA), VM_KERN_MEMORY_SECURITY) != KERN_SUCCESS) return false;
  if (kmem_alloc (kernel_map, &entries, entryBytes, static_cast<kma_flags_t> (KMA_KOBJECT | KMA_ZERO), VM_KERN_MEMORY_SECURITY) != KERN_SUCCESS) {
    kmem_free (kernel_map, pages, pageBytes); return false;
  }
  gVrootCache.pages = reinterpret_cast<uint8_t *> (pages);
  gVrootCache.entries = reinterpret_cast<VrootCacheEntry *> (entries);
  gVrootCache.count = count;
  return true;
}
#endif
class NativeUfsBlock : public IOBlockStorageDevice {''')
    text=replace(text,'      int status = vr_verify_block (view, index, data, length, &vr_xnu_crypto);',
                 '      VrootKernelOps vrootOps;\n      int status = (view->hashes == nullptr && vrootTable.pages)\n        ? vrootVerifyBlock (gVrootCache, vrootOps, vrootTable, *view, index, data, length, &vr_xnu_crypto)\n        : vr_verify_block (view, index, data, length, &vr_xnu_crypto);')
    text=replace(text,'#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK\n    const vr_view *view;','#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK\n    const vr_view *view;\n    const VrootTable &vrootTable;')
    text=replace(text,'#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK\n    , &verified','#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK\n    , &verified, vrootTable')
    text=replace(text,'''#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK
  if (verifiedStorage) {
    kmem_free (kernel_map, verifiedStorage, verifiedStorageBytes);
    verifiedStorage = 0;
  }
#endif''','''#if defined(NATIVE_VERIFIED_BLOCK) && NATIVE_VERIFIED_BLOCK
  if (vrootTable.pages) {
    VrootKernelOps vrootOps;
    vrootTableDrop (gVrootCache, vrootOps, vrootTable);
    if (tableHashStorage) { kmem_free (kernel_map, tableHashStorage, tableHashBytes); tableHashStorage = 0; }
    if (tableIndexStorage) { kmem_free (kernel_map, tableIndexStorage, tableIndexBytes); tableIndexStorage = 0; }
  }
  if (verifiedStorage) {
    kmem_free (kernel_map, verifiedStorage, verifiedStorageBytes);
    verifiedStorage = 0;
  }
#endif''')
    return text

def pinned_root():
    text=(ROOT/'scripts/driver-patches/EldenPinnedRootXnu.inc').read_text()
    text=replace(text,'uint8_t *scratch=static_cast<uint8_t*>(IOMalloc(kDataMax));','uint8_t *scratch=eldenAllocateSnapshot(kXferMax);')
    text=replace(text,'eldenVerifyPinnedImage(kEldenRootPins[index],io,scratch,kDataMax)',
                 'eldenVerifyPinnedImage(kEldenRootPins[index],io,scratch,kXferMax)')
    return replace(text,'if(scratch)IOFree(scratch,kDataMax);','if(scratch)eldenRetireSnapshot(scratch);').encode()

def trial_source():
    text=source().decode()
    text=replace(text,'#include "EldenSdamRecovery.inc"','#include "EldenSdamRecovery.inc"\n#include "NativeBatchTrial.inc"')
    marker='''        for (unsigned j = 0; j < i; ++j) if (!strcmp(gPendingUuid[i],gPendingUuid[j])) return false;
      }
      return true;'''
    replacement='''        for (unsigned j = 0; j < i; ++j) if (!strcmp(gPendingUuid[i],gPendingUuid[j])) return false;
      }
      for(unsigned i=0;i<gPending;i++){
        uint64_t absolute=layout->userdataFirst*4096ULL+layout->window[i].offset;
        if(!eldenUfsBatchTrial(gPendingDevice[i],layout->window[i].name,absolute,layout->window[i].size))return false;
      }
      return true;'''
    return replace(text,marker,replacement).encode()
