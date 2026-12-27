/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Factory identifier is a private build input. No addresses are logged.
 * All non-MAC requests retain the existing verified firmware cache path.
 */
#include "EldenWifiFactoryMac.h"
static volatile uint32_t elden_wifi_chosen_mac_published;
static void elden_wifi_publish_chosen_mac(void){
    uint32_t expected=0;
    if(!__atomic_compare_exchange_n(&elden_wifi_chosen_mac_published,&expected,1u,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return;
    uint8_t mac[6]={0};
    if(::elden_wifi_parse_factory_mac(elden_wifi_factory_mac_text,sizeof(elden_wifi_factory_mac_text)-1u,mac)!=0)return;
    ::IORegistryEntry *chosen=::IORegistryEntry::fromPath("/chosen",::gIODTPlane);
    if(!chosen)return;
    if(!chosen->getProperty("mac-address-wifi0")){
        if(::OSData *d=::OSData::withBytes(mac,6u)){
            chosen->setProperty("mac-address-wifi0",d);
            d->release();
            log("\nELDEN_WIFI_SERVICE chosen-wifi-mac=1\n");
        }
    }
    chosen->release();
}
static int runtime_service_firmware_get(const char *name,const uint8_t **data,size_t *bytes){
    if(data)*data=nullptr;if(bytes)*bytes=0;
    if(!name||!data||!bytes)return -22;
    if(strcmp(name,"wlan_mac.bin"))return elden_wifi_firmware_get(name,data,bytes);
    Context *c=runtime_context;
    if(!c||!c->runtime_prepared||!c->runtime_entered||c->runtime_returned||c->transport_cleanup||
       __atomic_load_n(&stop_requested,__ATOMIC_ACQUIRE))return -108;
    int rc=transport_admit(c,false);if(rc)return rc;
    EldenWifiFirmwareStatus state={};rc=elden_wifi_firmware_status(&state);if(rc)return rc;
    if(state.run!=2||state.stopping||state.error||state.epoch!=c->wlan_epoch)return state.error?state.error:-108;
    elden_wifi_publish_chosen_mac();
    *data=reinterpret_cast<const uint8_t *>(elden_wifi_factory_mac_text);
    *bytes=sizeof(elden_wifi_factory_mac_text)-1;
    log("\nELDEN_WIFI_SERVICE factory-mac-provided=1\n");return 0;
}
