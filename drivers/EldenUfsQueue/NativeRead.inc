// SPDX-License-Identifier: BSD-2-Clause-Patent
// Physical addresses come only from retained, driver-owned snapshot descriptors.
static unsigned nativeBuildPrds(const void *buffer,uint64_t bytes,UfsPrd *out){
    if(!buffer||!out||!bytes||bytes>kXferMax)return 0;
    uintptr_t address=reinterpret_cast<uintptr_t>(buffer);
    unsigned count=__atomic_load_n(&gSnapshotCount,__ATOMIC_ACQUIRE);
    for(unsigned i=0;i<count;i++){
        EldenSnapshot &s=gSnapshots[i];uintptr_t base=reinterpret_cast<uintptr_t>(s.bytes);
        if(address<base||address-base>s.length||bytes>s.length-(address-base))continue;
        struct Page {EldenSnapshot *s;uint64_t offset;} context={&s,address-base};
        auto map=[](void *opaque,uint64_t offset)->uint64_t{
            auto *p=static_cast<Page*>(opaque);return nativeSnapshotPage(p->s,p->offset+offset);
        };
        EldenUfsPrdtPlan plan;
        if(!elden_ufs_prdt_build(address,bytes,s.length-context.offset,gDmaLimit,map,&context,&plan))return 0;
        for(unsigned n=0;n<plan.count;n++){out[n].addr=plan.entries[n].address;out[n].bytes=plan.entries[n].bytes;}
        return plan.count;
    }
    return 0; // ordinary caller memory retains the existing owned bounce path
}
static IOReturn hostRead4k(uint8_t lun,uint64_t lba,uint32_t blocks,void *dst){
    if(!queueReady()||!dst||!blocks||lba>0xffffffffULL-(blocks-1))return kIOReturnBadArgument;
    /* R2-UFS-06: Iterative chunk loop — eliminates recursive 1 KiB UfsPrd stack frames.
     * R2-UFS-04: Bounded SCSI BUSY (0x08) / TASK SET FULL (0x28) retry ONLY when transport
     *            succeeded cleanly (never retry transport timeout/OCS uncertainty). */
    UfsPrd prd[kMaxPrds];
    uint32_t done=0;
    while(done<blocks){
        if(!queueReady())return kIOReturnNotReady;
        const uint32_t remaining=blocks-done;
        uint8_t *chunkDst=static_cast<uint8_t*>(dst)+uint64_t(done)*4096ULL;
        const uint32_t maxDirect=kXferMax/4096U;
        uint32_t count=remaining>maxDirect?maxDirect:remaining;
        unsigned prds=nativeBuildPrds(chunkDst,uint64_t(count)*4096ULL,prd);
        if(!prds&&count>kDataMax/4096U){
            count=kDataMax/4096U;
            prds=nativeBuildPrds(chunkDst,uint64_t(count)*4096ULL,prd);
        }
        IOReturn result=kIOReturnNotReady;
        for(unsigned attempt=0;attempt<4u;++attempt){
            uint32_t scsi=0;
            {
                NativeSlotGuard guard;
                if(!guard.valid)return kIOReturnNotReady;
                const UfsSlot &slot=guard.slot;
                const uint64_t chunkLba=lba+done;
                slot.diagnostic->lba=chunkLba;
                __atomic_fetch_add(prds?&gDirectCommands:&gStagedCommands,1ull,__ATOMIC_RELAXED);
                uint8_t cdb[10]={0x28,0,uint8_t(chunkLba>>24),uint8_t(chunkLba>>16),uint8_t(chunkLba>>8),uint8_t(chunkLba),0,uint8_t(count>>8),uint8_t(count),0};
                result=hostScsiDir(slot,lun,cdb,10,2,count*4096U,1000000,&scsi,prds?prd:nullptr,prds,prds?chunkDst:nullptr);
                if(result==kIOReturnSuccess){
                    if(!prds)memcpy(chunkDst,slot.data,count*4096U);
                    break;
                }
            }
            /* Only retry clean SCSI BUSY (0x08) / TASK SET FULL (0x28) when queue is healthy.
             * Slot is released above before sleeping so peer commands are never starved. */
            if((scsi==0x08u||scsi==0x28u)&&attempt<3u&&queueReady()&&!panic_active()){
                if(preemption_enabled()&&ml_get_interrupts_enabled()){
                    if(assert_wait_timeout((event_t)&attempt,THREAD_UNINT,2000u,NSEC_PER_USEC)==THREAD_WAITING)
                        thread_block(THREAD_CONTINUE_NULL);
                } else {
                    IODelay(2000);
                }
                continue;
            }
            break;
        }
        if(result!=kIOReturnSuccess)return result;
        done+=count;
    }
    return kIOReturnSuccess;
}
