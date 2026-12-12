"""Derive pen sampling hooks from the exact current touch worker, without
changing controller, SMMU, finger decoder or acknowledged finger delivery.
"""
from pathlib import Path
import hashlib
ROOT=Path(__file__).resolve().parents[2]
EXPECTED='f64df1baeed801ea9df4fcf720f8df9d7759ea6420b26bf9fd203aec940ab540'
def derive():
    data=(ROOT/'drivers/EldenNvt36536/Runtime.cpp').read_bytes()
    if hashlib.sha256(data).hexdigest()!=EXPECTED:raise ValueError('Current touch worker changed; review integration')
    text=data.decode()
    def once(before,after):
        nonlocal text
        if text.count(before)!=1:raise ValueError('Touch worker anchor changed: '+before[:80])
        text=text.replace(before,after)
    once('#include "EldenTouchBoard.h"','#include "EldenTouchBoard.h"\n#include "EldenPenNative.h"')
    once('bool dma_mode=false,streaming=false,fast_mode=false;','bool dma_mode=false,streaming=false,fast_mode=false;unsigned penErrors=0;bool penSeen=false;')
    once('    release_contacts(c);\n    if(c->dma_mode){','''    int penStop=elden_pen_native_stop();
    if(penStop)__atomic_store_n(&input_release_error,penStop,__ATOMIC_RELEASE);
    release_contacts(c);
    if(c->dma_mode){''')
    once('    c->streaming=true;','''    unsigned penMode=0;
    PE_parse_boot_argn("elden-pen",&penMode,sizeof(penMode));
    if(penMode!=1)PE_parse_boot_argn("epn",&penMode,sizeof(penMode));
    if(penMode==1){
        unsigned penModel=1;
        PE_parse_boot_argn("elden-pen-model",&penModel,sizeof(penModel));
        if(penModel>3)penModel=1;
        int penScan=elden_nvt_set_pen_scan(&c->device,true,(uint8_t)penModel);
        log("\\nELDEN_PEN spi-pen-scan enable=1 model=%u rc=%d\\n",penModel,penScan);
    }
    int penStart=elden_pen_native_start((uintptr_t)c);
    if(penStart)log("\\nELDEN_PEN start refused=%d; finger path retained\\n",penStart);
    c->streaming=true;''')
    once('''        error=elden_nvt_points(&c->device,packet);
        if(error){finish(c,error);return;}
        error=elden_nvt_decode_rotated''','''        error=elden_nvt_points(&c->device,packet);
        if(error){elden_pen_native_fault();finish(c,error);return;}
        // Every complete packet is considered, even when the finger set is
        // unchanged or its publisher is temporarily unavailable. The worker's
        // own Context is the real frame owner the guarded path rechecks.
        int penResult=elden_pen_native_packet(packet,sizeof(packet),(uintptr_t)c);
        if(penResult&&++c->penErrors<=4)log("\\nELDEN_PEN report refused=%d\\n",penResult);
        if(!c->penSeen&&packet[66]!=0){
            EldenNvtPenSample sample={};
            int parseRc=elden_nvt_pen_packet_parse(packet,&sample);
            if(parseRc==0||packet[66]==0x01u){
                c->penSeen=true;
                log("\\nELDEN_PEN first-spi-pen kind=%02x rc=%d raw=%u,%u p=%u tilt=%d,%d dist=%u btn=%u\\n",
                    packet[66],parseRc,sample.raw_x,sample.raw_y,sample.pressure,
                    sample.tilt_x,sample.tilt_y,sample.distance,sample.buttons);
            }
        }
        error=elden_nvt_decode_rotated''')
    return text.encode()
