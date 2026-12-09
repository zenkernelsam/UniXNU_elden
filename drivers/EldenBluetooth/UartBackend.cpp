// SPDX-License-Identifier: BSD-2-Clause-Patent
// Real bounded MMIO adapter. No automatic startup; actual WCN power/reset
// authority is supplied by the separate shared radio owner.
#include "UartBackend.h"
#include "UartPlatform.h"
#include "EldenBluetoothBoard.h"
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>
extern "C" {
void elden_usb_log_putc(char);
__attribute__((weak)) volatile uint32_t sm8750_gcc_vote_owner;
__attribute__((weak)) int elden_wcn_power_lease_check(uint64_t,unsigned){return EldenWcnUartAgain;}
__attribute__((weak)) uint32_t elden_wcn_power_parent_hz(uint64_t,unsigned){return 0;}
__attribute__((weak)) int elden_smmu_bt_dma_ready(void){return 0;}
__attribute__((weak)) uint32_t elden_smmu_bt_dma_slot(void){return 0;}
}
namespace {
static volatile unsigned lease;
constexpr uint32_t GccOwner=0x42545541u;
static void log(const char *format,...){
    char b[256];va_list a;va_start(a,format);vsnprintf(b,sizeof(b),format,a);va_end(a);
    for(const char *p=b;*p;p++)elden_usb_log_putc(*p);
}
struct Region{
    IOMemoryMap *keep=nullptr;uintptr_t va=0;unsigned bytes=0;
    ~Region(){if(keep)keep->release();}
    bool map(uint64_t pa,unsigned size){
        IODeviceMemory *m=IODeviceMemory::withRange(pa,size);if(!m)return false;
        keep=m->map(kIOMapAnywhere|kIOMapInhibitCache);m->release();
        va=keep?(uintptr_t)keep->getVirtualAddress():0;bytes=size;return va!=0;
    }
    uint32_t read(unsigned offset){
        if(!va||bytes<4||(offset&3)||offset>bytes-4)return 0xffffffffu;
        uint32_t value;uintptr_t p=va+offset;
        __asm__ volatile("ldr %w0, [%1]":"=r"(value):"r"(p):"memory");return value;
    }
    void write(unsigned offset,uint32_t value){
        if(!va||bytes<4||(offset&3)||offset>bytes-4)return;
        uintptr_t p=va+offset;
        __asm__ volatile("str %w0, [%1]\n\tdsb sy"::"r"(value),"r"(p):"memory");
    }
};
struct Context{
    static void *operator new(size_t n) noexcept{return IOMalloc(n);}
    static void operator delete(void *p) noexcept{if(p)IOFree(p,sizeof(Context));}
    Region regions[3];EldenWcnUart uart={};uint64_t epoch=0;
    IOBufferMemoryDescriptor *dma_mem=nullptr;uint8_t *dma_va=nullptr;uint64_t dma_pa=0;
    size_t dcache_line=64;bool dma_prepared=false;bool dma_pinned=false;
    volatile uint32_t tx_in_flight=0;
    ~Context(){
        if(dma_mem&&!dma_pinned){
            if(dma_prepared)dma_mem->IOGeneralMemoryDescriptor::complete(kIODirectionInOut);
            dma_mem->release();
        }
    }
    bool map(){
        return regions[EldenWcnUartGcc].map(ELDEN_BT_GCC_BASE,ELDEN_BT_GCC_BYTES)&&
            regions[EldenWcnUartPins].map(ELDEN_BT_TLMM_BASE+ELDEN_BT_PIN_CTS*ELDEN_BT_GPIO_STRIDE,0x4000)&&
            regions[EldenWcnUartSe].map(ELDEN_BT_SE_BASE,ELDEN_BT_SE_BYTES);
    }
};
static Context *active_context;
static void dma_cache_sync(void *p,uint8_t *va,size_t bytes,bool for_device,bool is_tx){
    Context *c=static_cast<Context *>(p);size_t line=c->dcache_line?c->dcache_line:64;
    uintptr_t a=(uintptr_t)va&~(line-1u),end=((uintptr_t)va+bytes+line-1u)&~(line-1u);
    if(for_device&&is_tx){
        for(uintptr_t q=a;q<end;q+=line)__asm__ volatile("dc cvac, %0"::"r"(q):"memory");
    }else{
        for(uintptr_t q=a;q<end;q+=line)__asm__ volatile("dc civac, %0"::"r"(q):"memory");
    }
    __asm__ volatile("dsb sy":::"memory");
}
static bool dma_alloc(Context *c){
    uint64_t ctr=0;__asm__ volatile("mrs %0, ctr_el0":"=r"(ctr));
    size_t line=4u<<((ctr>>16)&15u);if(line<32||line>4096)return false;
    const size_t total=ELDEN_BT_DMA_TX_SIZE+ELDEN_BT_DMA_RX_COUNT*ELDEN_BT_DMA_RX_SIZE;
    IOBufferMemoryDescriptor *m=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
        static_cast<IOOptionBits>(kIODirectionInOut)|static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous)|
        static_cast<IOOptionBits>(kIOMemoryMapperNone),total,4096);
    if(!m)return false;
    if(m->IOGeneralMemoryDescriptor::prepare(kIODirectionInOut)!=kIOReturnSuccess){m->release();return false;}
    uint8_t *va=static_cast<uint8_t *>(m->IOBufferMemoryDescriptor::getBytesNoCopy());
    IOByteCount seg=0;uint64_t pa=m->IOGeneralMemoryDescriptor::getPhysicalSegment(0,&seg,kIOMemoryMapperNone);
    if(!va||!pa||(pa&4095u)||((uintptr_t)va&4095u)||seg<total){
        m->IOGeneralMemoryDescriptor::complete(kIODirectionInOut);m->release();return false;
    }
    memset(va,0,total);c->dma_mem=m;c->dma_va=va;c->dma_pa=pa;c->dcache_line=line;c->dma_prepared=true;
    c->uart.dma.tx_va=va;c->uart.dma.tx_pa=pa;c->uart.dma.tx_size=ELDEN_BT_DMA_TX_SIZE;
    for(unsigned i=0;i<ELDEN_BT_DMA_RX_COUNT;i++){
        size_t off=ELDEN_BT_DMA_TX_SIZE+i*ELDEN_BT_DMA_RX_SIZE;
        c->uart.dma.rx_va[i]=va+off;c->uart.dma.rx_pa[i]=pa+off;
    }
    c->uart.dma.rx_size=ELDEN_BT_DMA_RX_SIZE;c->uart.dma.cache_sync=dma_cache_sync;c->uart.dma.enabled=true;
    return true;
}
static uint32_t read(void *p,EldenWcnUartSpace s,uint32_t r){return static_cast<Context *>(p)->regions[s].read(r);}
static void write(void *p,EldenWcnUartSpace s,uint32_t r,uint32_t value){static_cast<Context *>(p)->regions[s].write(r,value);}
static uint64_t now_us(void *){
    uint64_t ticks;__asm__ volatile("mrs %0,cntpct_el0":"=r"(ticks));
    return ticks/96u*5u+(ticks%96u)*5u/96u; // exact 19.2MHz, no multiply overflow
}
static uint64_t now_ms(void *p){return now_us(p)/1000;}
static void delay_us(void *,unsigned us){if(us>=1000)IOSleep((us+999)/1000);else IODelay(us);}
static void delay_ms(void *,unsigned ms){IOSleep(ms);}
static int admit(void *p,EldenWcnUartAdmission op){return elden_wcn_power_lease_check(static_cast<Context *>(p)->epoch,(unsigned)op);}
static uint32_t parent(void *p,unsigned source){return elden_wcn_power_parent_hz(static_cast<Context *>(p)->epoch,source);}
static int gcc_lock(void *,bool acquire){
    if(!acquire){
        if(__atomic_load_n(&sm8750_gcc_vote_owner,__ATOMIC_ACQUIRE)!=GccOwner)return EldenWcnUartProtocol;
        __atomic_store_n(&sm8750_gcc_vote_owner,0u,__ATOMIC_RELEASE);return 0;
    }
    for(unsigned n=0;n<100;n++){
        uint32_t empty=0;
        if(__atomic_compare_exchange_n(&sm8750_gcc_vote_owner,&empty,GccOwner,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return 0;
        IODelay(1);
    }
    return EldenWcnUartBusy;
}
static int send(void *p,const uint8_t *data,size_t bytes,unsigned timeout){
    Context *c=static_cast<Context *>(p);
    __atomic_fetch_add(&c->tx_in_flight,1u,__ATOMIC_ACQ_REL);
    int rc=elden_wcn_uart_write(&c->uart,data,bytes,timeout);
    __atomic_fetch_sub(&c->tx_in_flight,1u,__ATOMIC_ACQ_REL);
    if(rc){
        log("\nELDEN_BT_UART tx error=%d stage=%u quarantine=%u\n",rc,c->uart.stage,c->uart.quarantined);
        if(c->uart.dma.enabled){
            Region &se=c->regions[EldenWcnUartSe];
            log("\nELDEN_BT_UART tx-dma-diag st=%08x mode=%08x if=%08x ti=%08x tlen=%08x mi=%08x ios=%08x\n",
                se.read(PB_SE_STATUS),se.read(PB_SE_DMA_MODE),se.read(0x2004u),
                se.read(0xc40u),se.read(0xc54u),se.read(PB_SE_M_IRQ_STATUS),se.read(PB_SE_IOS));
        }
    }
    return rc;
}
static size_t receive(void *p,uint8_t *data,size_t capacity){
    Context *c=static_cast<Context *>(p);size_t bytes=0;
    int rc=elden_wcn_uart_read(&c->uart,data,capacity,&bytes);
    if(rc){log("\nELDEN_BT_UART rx error=%d quarantine=%u\n",rc,c->uart.quarantined);return capacity+1;}
    return bytes;
}
static int flow(void *p,bool ready){return elden_wcn_uart_flow(&static_cast<Context *>(p)->uart,ready);}
static int baud(void *p,uint32_t value){return elden_wcn_uart_baud(&static_cast<Context *>(p)->uart,value);}
static void report(void *p,unsigned stage,int error){
    log("\nELDEN_BT_UART protocol-stage=%u error=%d\n",stage,error);
    Context *c=static_cast<Context *>(p);
    if(!error||!c->uart.acquired||c->uart.quarantined||
       elden_wcn_power_lease_check(c->epoch,EldenWcnUartLive))return;
    /* Read only registers already used by this active owner. Do not pop FIFO,
     * acknowledge an IRQ, wait or retry after a protocol failure. */
    Region &se=c->regions[EldenWcnUartSe];
    log("\nELDEN_BT_UART failure status=%08x fifo=%08x sirq=%08x sen=%08x rfr=%08x\n",
        se.read(PB_SE_STATUS),se.read(PB_SE_RX_FIFO_STATUS),se.read(PB_SE_S_IRQ_STATUS),
        se.read(PB_SE_S_IRQ_EN),se.read(PB_SE_UART_MANUAL_RFR));
    log("\nELDEN_BT_UART failure clock=%08x/%08x level=%08x pack=%08x/%08x gran=%08x stale=%08x global=%08x tx=%u rx=%u\n",
        se.read(PB_SE_M_CLK_CFG),se.read(PB_SE_S_CLK_CFG),se.read(PB_SE_CLK_SEL),
        se.read(PB_SE_RX_PACK0),se.read(PB_SE_RX_PACK1),se.read(PB_SE_BYTE_GRAN),
        se.read(PB_SE_UART_RX_STALE),se.read(0xe1c),c->uart.tx_bytes,c->uart.rx_bytes);
}
static void dispose(Context *c){
    active_context=nullptr;delete c;__atomic_store_n(&lease,0u,__ATOMIC_RELEASE);
}
}
extern "C" int elden_wcn_uart_backend_open(uint64_t epoch,EldenWcnStartupIo *out,void **handle){
    if(!epoch||!out||!handle)return EldenWcnUartArgument;
    int rc=elden_wcn_power_lease_check(epoch,EldenWcnUartAcquire);
    if(rc)return rc; // before maps or writes; no stand-in power authority
    unsigned empty=0;
    if(!__atomic_compare_exchange_n(&lease,&empty,1u,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return EldenWcnUartBusy;
    Context *c=new Context;if(!c){__atomic_store_n(&lease,0u,__ATOMIC_RELEASE);return -12;}
    active_context=c;
    c->epoch=epoch;
    if(!c->map()){dispose(c);return -12;}
    c->uart.io={c,read,write,now_us,delay_us,admit,parent,gcc_lock};
    uint32_t bt_dma=1u;(void)PE_parse_boot_argn("elden-bt-dma",&bt_dma,sizeof(bt_dma));
    if(bt_dma){
        if(!elden_smmu_bt_dma_ready()){
            log("\nELDEN_BT_UART dma-requested=1 smmu-ready=0 fallback=fifo\n");
        }else if(!dma_alloc(c)){
            log("\nELDEN_BT_UART dma-requested=1 alloc-failed=1 fallback=fifo\n");
        }
    }
    rc=elden_wcn_uart_acquire(&c->uart);
    if(c->uart.dma_active){
        log("\nELDEN_BT_UART acquire=%d stage=%u packing=4x8 baud=%u se-dma=1 sid=0x423 slot=%u tx=%llx rx=%llx\n",
            rc,c->uart.stage,c->uart.baud,elden_smmu_bt_dma_slot(),
            (unsigned long long)c->uart.dma.tx_pa,(unsigned long long)c->uart.dma.rx_pa[0]);
    }else{
        log("\nELDEN_BT_UART acquire=%d stage=%u packing=1x8 baud=%u no-dma=1\n",rc,c->uart.stage,c->uart.baud);
    }
    if(rc){
        if(!c->uart.clock_changed&&!c->uart.engine_changed&&!c->uart.pins_changed)dispose(c);
        else if(elden_wcn_uart_release(&c->uart)==0)dispose(c);
        else *handle=c; // lets the same owner close after a qualified physical reset
        // Uncertain state retains the maps, clock/pin lease and owner.
        return rc;
    }
    *out={c,send,receive,now_ms,delay_ms,flow,baud,report};*handle=c;return 0;
}
extern "C" int elden_wcn_uart_backend_close(void *handle){
    if(!handle||handle!=active_context)return EldenWcnUartArgument;
    Context *c=static_cast<Context *>(handle);int rc=elden_wcn_uart_release(&c->uart);
    log("\nELDEN_BT_UART release=%d tx=%u rx=%u dropped-on-stop=%u quarantine=%u first-dropped-byte=%02x\n",
        rc,c->uart.tx_bytes,c->uart.rx_bytes,c->uart.discarded_rx,c->uart.quarantined,
        c->uart.first_discarded_rx);
    if(c->uart.dma.enabled&&rc)c->dma_pinned=true;
    if(!rc)dispose(c);return rc;
}
extern "C" int elden_wcn_uart_backend_is_idle(void){
    Context *c=active_context;
    if(!c)return 0;
    if(__atomic_load_n(&c->tx_in_flight,__ATOMIC_ACQUIRE)!=0u)return 0;
    return elden_wcn_uart_is_idle(&c->uart)?1:0;
}
extern "C" void elden_wcn_uart_backend_idle_hint(int enter){
    Context *c=active_context;
    if(!c||!enter)return;
    if(__atomic_load_n(&c->tx_in_flight,__ATOMIC_ACQUIRE)!=0u)return;
    elden_wcn_uart_ensure_cgc(&c->uart);
}
