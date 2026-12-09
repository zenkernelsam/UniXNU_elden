/* SPDX-License-Identifier: GPL-2.0-only */
extern "C" int elden_pcie_dma_cleanup_admit(const void *provider,uint64_t epoch){
    Context *c=runtime_context;
    if(!c||provider!=c||epoch!=c->wlan_epoch||!c->runtime_thread||current_thread()!=c->runtime_thread||
       !c->runtime_entered||!c->runtime_stack_started||c->runtime_returned||c->runtime_stage!=4||
       !c->runtime_cleanup_deadline||now(nullptr)>=c->runtime_cleanup_deadline)return -19;
    /* cleanup admission checks retained root/endpoint state, not the revoked
     * public WLAN epoch. Power/PERST cannot be released before quiescence. */
    int fault=__atomic_load_n(&c->msi.irq_error,__ATOMIC_ACQUIRE);if(fault)return fault;
    int rc=transport_admit(c,true);return rc?rc:elden_wifi_smmu_ready()?0:-5;
}
extern "C" int elden_wifi_runtime_bind(void *consumer){
    Context *c=runtime_context;
    if(!consumer||!c||!c->runtime_entered||c->runtime_returned||c->transport_cleanup||ml_at_interrupt_context())return -19;
    if(c->runtime_consumer&&c->runtime_consumer!=consumer)return -16;
    int rc=transport_admit(c,false);if(!rc)rc=elden_wlan_qmi_bind((struct device *)consumer,c,c->wlan_epoch);
    if(!rc)c->runtime_consumer=consumer;
    log("\nELDEN_WIFI_RUNTIME bind=%d epoch=%llu\n",rc,(unsigned long long)c->wlan_epoch);return rc;
}
extern "C" int elden_wifi_runtime_unbind(void *consumer){
    Context *c=runtime_context;if(!c||!consumer||consumer!=c->runtime_consumer||ml_at_interrupt_context())return -19;
    int rc=elden_wlan_qmi_unbind((struct device *)consumer,c,c->wlan_epoch);if(!rc)c->runtime_consumer=nullptr;
    log("\nELDEN_WIFI_RUNTIME unbind=%d\n",rc);return rc;
}
extern "C" int elden_wifi_runtime_enable_master(void){
    Context *c=runtime_context;if(!c)return -19;
    uint32_t msi=0;int rc=runtime_master_ready(c);
    if(!rc)rc=elden_pcie_cfg_read(&c->config,(int)c->config.msi_cap,4,&msi,false);
    if(!rc&&!(msi&(1u<<16)))rc=-11;
    if(!rc)rc=elden_pcie_cfg_master(&c->config,true);
    log("\nELDEN_WIFI_RUNTIME master=%d command=%x attempted=%u\n",rc,c->config.command,(unsigned)c->config.master_attempted);return rc;
}
static Context *aspm_try_lock(bool allow_stopping){
    if(ml_at_interrupt_context())return nullptr;
    Context *c=runtime_context;
    if(!c||c!=__atomic_load_n(&active,__ATOMIC_ACQUIRE)||!c->transport_ready||c->transport_cleanup)return nullptr;
    if(!allow_stopping&&(__atomic_load_n(&stopped,__ATOMIC_ACQUIRE)||__atomic_load_n(&stop_requested,__ATOMIC_ACQUIRE)))return nullptr;
    unsigned expected=0u;
    if(!__atomic_compare_exchange_n(&c->transport_gate,&expected,1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED))return nullptr;
    if(!c->transport_ready||c->transport_cleanup){__atomic_store_n(&c->transport_gate,0u,__ATOMIC_RELEASE);return nullptr;}
    return c;
}
static inline void aspm_unlock(Context *c){__atomic_store_n(&c->transport_gate,0u,__ATOMIC_RELEASE);}
extern "C" int elden_wifi_runtime_aspm_caps(uint32_t *root_exp,uint32_t *ep_exp,uint32_t *ep_id){
    if(!root_exp||!ep_exp||!ep_id)return -22;
    Context *c=aspm_try_lock(false);if(!c)return -19;
    int rc=0;
    if(!c->root.root_pcie_cap||c->root.root_pcie_cap>0xccu||!c->config.pcie_cap||c->config.pcie_cap>0xc4u||
       !c->root.endpoint_id||c->root.endpoint_id==UINT32_MAX){rc=-19;}
    else{*root_exp=c->root.root_pcie_cap;*ep_exp=c->config.pcie_cap;*ep_id=c->root.endpoint_id;}
    aspm_unlock(c);return rc;
}
static uint32_t find_l1ss_ext_cap(Context *c,unsigned map_idx){
    uint32_t off=0x100u;
    for(unsigned hop=0u;hop<48u&&off>=0x100u&&off<=0xff0u&&!(off&3u);++hop){
        uint32_t hdr=0u;
        if(c->maps[map_idx].read(off,&hdr)!=0||hdr==0u||hdr==UINT32_MAX)return 0u;
        if((hdr&0xffffu)==0x001eu)return off;
        const uint32_t next=(hdr>>20u)&0xffcu;
        if(!next||next==off)break;
        off=next;
    }
    return 0u;
}
extern "C" int elden_wifi_runtime_l1ss_caps(uint32_t *root_l1ss,uint32_t *ep_l1ss){
    if(!root_l1ss||!ep_l1ss)return -22;
    Context *c=aspm_try_lock(false);if(!c)return -19;
    if(!g_l1ss_root_cap)g_l1ss_root_cap=find_l1ss_ext_cap(c,EldenPcieDbi);
    if(!g_l1ss_ep_cap)g_l1ss_ep_cap=find_l1ss_ext_cap(c,EldenPcieConfig);
    const int rc=(g_l1ss_root_cap&&g_l1ss_ep_cap)?0:-19;
    if(!rc){*root_l1ss=g_l1ss_root_cap;*ep_l1ss=g_l1ss_ep_cap;}
    aspm_unlock(c);return rc;
}
extern "C" int elden_wifi_runtime_aspm_root_read(uint32_t off,uint32_t *value){
    if(!value||(off&3u))return -22;
    Context *c=aspm_try_lock(true);if(!c)return -19;
    const uint32_t cap=c->root.root_pcie_cap,l1=g_l1ss_root_cap;
    const bool ok=(off==0x728u)||
        (cap&&cap<=0xccu&&(off==cap+0x0cu||off==cap+0x10u||off==cap+0x24u||off==cap+0x28u))||
        (l1>=0x100u&&l1<=0xff0u&&(off==l1||off==l1+0x04u||off==l1+0x08u||off==l1+0x0cu));
    int rc=ok?c->maps[EldenPcieDbi].read(off,value):-1;
    aspm_unlock(c);return rc;
}
extern "C" int elden_wifi_runtime_aspm_root_write(uint32_t off,uint32_t value){
    if(off&3u)return -22;
    const uint32_t l1=g_l1ss_root_cap;
    const bool is_l1ss=(l1>=0x100u&&l1<=0xff0u&&(off==l1+0x08u||off==l1+0x0cu));
    const bool enabling=is_l1ss?(off==l1+0x08u&&(value&0xfu)!=0u):((value&3u)==2u);
    Context *c=aspm_try_lock(!enabling);if(!c)return -19;
    const uint32_t cap=c->root.root_pcie_cap;
    int rc=-1;
    if(cap&&cap<=0xccu&&off==cap+0x10u){
        if((value&0xffff0000u)||(value&1u))rc=-22; /* W1C status half=0; L0s bit 0 forbidden */
        else{rc=enabling?transport_admit(c,false):0;if(!rc)rc=c->maps[EldenPcieDbi].write(off,value);}
    }else if(cap&&cap<=0xccu&&off==cap+0x28u){
        if(value&0xffff0000u)rc=-22; /* DEVCTL2 low 16 bits only */
        else{rc=transport_admit(c,false);if(!rc)rc=c->maps[EldenPcieDbi].write(off,value);}
    }else if(is_l1ss){
        rc=enabling?transport_admit(c,false):0;
        if(!rc)rc=c->maps[EldenPcieDbi].write(off,value);
    }
    aspm_unlock(c);return rc;
}
extern "C" int elden_wifi_runtime_aspm_ep_read(uint32_t off,uint32_t *value){
    if(!value||(off&3u))return -22;
    Context *c=aspm_try_lock(true);if(!c)return -19;
    const uint32_t cap=c->config.pcie_cap,l1=g_l1ss_ep_cap;
    const bool ok=(off==0u)||
        (cap&&cap<=0xc4u&&(off==cap+0x0cu||off==cap+0x10u||off==cap+0x24u||off==cap+0x28u))||
        (l1>=0x100u&&l1<=0xff0u&&(off==l1||off==l1+0x04u||off==l1+0x08u||off==l1+0x0cu));
    int rc=ok?c->maps[EldenPcieConfig].read(off,value):-1;
    aspm_unlock(c);return rc;
}
extern "C" int elden_wifi_runtime_aspm_ep_write(uint32_t off,uint32_t value){
    if(off&3u)return -22;
    const uint32_t l1=g_l1ss_ep_cap;
    const bool is_l1ss=(l1>=0x100u&&l1<=0xff0u&&(off==l1+0x08u||off==l1+0x0cu));
    const bool enabling=is_l1ss?(off==l1+0x08u&&(value&0xfu)!=0u):((value&3u)==2u);
    Context *c=aspm_try_lock(!enabling);if(!c)return -19;
    const uint32_t cap=c->config.pcie_cap;
    int rc=-1;
    if(cap&&cap<=0xc4u&&off==cap+0x10u){
        if((value&0xffff0000u)||(value&1u))rc=-22; /* W1C status half=0; L0s bit 0 forbidden */
        else{rc=enabling?transport_admit(c,false):0;if(!rc)rc=c->maps[EldenPcieConfig].write(off,value);}
    }else if(cap&&cap<=0xc4u&&off==cap+0x28u){
        if(value&0xffff0000u)rc=-22; /* DEVCTL2 low 16 bits only */
        else{rc=transport_admit(c,false);if(!rc)rc=c->maps[EldenPcieConfig].write(off,value);}
    }else if(is_l1ss){
        rc=enabling?transport_admit(c,false):0;
        if(!rc)rc=c->maps[EldenPcieConfig].write(off,value);
    }
    aspm_unlock(c);return rc;
}
