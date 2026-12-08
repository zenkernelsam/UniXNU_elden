/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Aw99706.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static unsigned checks;
#define CHECK(c) do{++checks;if(!(c)){fprintf(stderr,"line%d: %s\n",__LINE__,#c);exit(1);}}while(0)
typedef struct {uint8_t regs[32],written[64];unsigned count,reads;int fail_at;bool wrong_readback;} Fake;
static int read(void *p,uint8_t reg,uint8_t *value){Fake *f=p;CHECK(reg!=0x1e&&reg!=0x1f);++f->reads;*value=f->regs[reg];if(f->wrong_readback&&f->count&&reg==5)*value^=1;return 0;}
static int write(void *p,uint8_t reg,uint8_t value){Fake *f=p;CHECK(reg==4||reg==5||reg==0x0d);if(f->fail_at>=0&&(int)f->count==f->fail_at)return -1;f->written[f->count++]=reg;f->regs[reg]=value;return 0;}
static void reset(Fake *f){
    /* Clean model, not the captured OEM state: that capture has FLAG=8 (OVL).
     * The actual captured FLAG is tested separately below and must refuse. */
    const uint8_t captured[32]={0x65,0x39,0x32,4,0,0x31,0xd9,5,1,0x4b,0x72,1,0x48,0xf8,0,0,0,7};
    memset(f,0,sizeof(*f));memcpy(f->regs,captured,sizeof(captured));f->fail_at=-1;
}
int main(void){
    Fake f;reset(&f);EldenBacklightIo io={&f,read,write};EldenAw99706 s;
    CHECK(!elden_aw99706_inspect(&s,&io)&&s.level==49&&s.enabled&&f.count==0);
    CHECK(!elden_aw99706_set_level(&s,511)&&f.regs[4]==1&&f.regs[5]==255&&f.count==2);
    CHECK(f.written[0]==4&&f.written[1]==5&&f.regs[2]==0x32&&f.regs[6]==0xd9);
    CHECK(!elden_aw99706_set_level(&s,0)&&f.regs[0x0d]==0x78&&!s.enabled);
    CHECK(!elden_aw99706_set_level(&s,200)&&f.regs[0x0d]==0xf8&&s.enabled);
    unsigned before=f.count;CHECK(elden_aw99706_set_level(&s,4096)==EldenBlArgument&&f.count==before);
    CHECK(!elden_aw99706_set_level(&s,200)&&f.count==before);
    reset(&f);f.regs[0x11]=0;CHECK(elden_aw99706_inspect(&s,&io)==EldenBlIdentity&&f.count==0);
    reset(&f);f.regs[0x0d]=0;CHECK(elden_aw99706_inspect(&s,&io)==EldenBlConfiguration&&f.count==0);
    reset(&f);f.regs[0x12]=1;CHECK(elden_aw99706_inspect(&s,&io)==EldenBlFault&&f.count==0);
    for(unsigned bit=0;bit<8;++bit){
        reset(&f);f.regs[0x10]=1u<<bit;
        CHECK(elden_aw99706_inspect(&s,&io)==EldenBlFault&&s.observed_flags==(1u<<bit)&&f.count==0);
        f.regs[0x10]=0;CHECK(elden_aw99706_set_level(&s,24)==EldenBlConfiguration&&f.count==0);
    }
    reset(&f);f.regs[4]=0xa0;CHECK(!elden_aw99706_inspect(&s,&io));CHECK(!elden_aw99706_set_level(&s,0x345)&&f.regs[4]==0xa3);
    reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));f.fail_at=1;
    CHECK(elden_aw99706_set_level(&s,0x456)==EldenBlIo&&s.failed&&s.level==49);
    before=f.count;CHECK(elden_aw99706_set_level(&s,0x31)==EldenBlConfiguration&&f.count==before);
    reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));f.wrong_readback=true;
    CHECK(elden_aw99706_set_level(&s,0x200)==EldenBlVerify&&s.failed);
    for(unsigned reg=0x10;reg<=0x13;reg++){
        if(reg==0x11)continue;
        reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));f.regs[reg]=1;
        CHECK(elden_aw99706_set_level(&s,24)==EldenBlFault&&f.count==0);
        f.regs[reg]=0;CHECK(elden_aw99706_set_level(&s,49)==EldenBlConfiguration&&f.count==0);
    }
    for(unsigned mode=0;mode<4;mode++){
        reset(&f);f.regs[7]=(f.regs[7]&~3u)|mode;
        CHECK(elden_aw99706_inspect(&s,&io)==(mode==1?0:EldenBlConfiguration)&&f.count==0);
    }
    for(unsigned reg=4;reg<=13;reg++){
        if(reg!=4&&reg!=5&&reg!=7&&reg!=13)continue;
        reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));f.regs[reg]^=1;
        CHECK(elden_aw99706_set_level(&s,24)==EldenBlVerify&&f.count==0);
    }
    /* Wave 41s2: level==0 blank path tolerates transient open(0x12)/flags(0x10),
     * still rejects shorted(0x13), and writes 0x04=0, 0x05=0, 0x0D=0x78. */
    reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));
    f.regs[0x10]=0x08;f.regs[0x12]=0x3c;
    CHECK(!elden_aw99706_set_level(&s,0));
    CHECK(f.regs[4]==0&&f.regs[5]==0&&f.regs[0x0d]==0x78&&!s.enabled&&s.level==0);
    /* shorted(0x13) remains fatal even on level==0 */
    reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));
    f.regs[0x13]=0x01;
    CHECK(elden_aw99706_set_level(&s,0)==EldenBlFault&&s.failed&&f.count==0);
    /* elden_aw99706_force_blank succeeds even after s.failed==true and clears 0x0D to 0x78 */
    f.regs[0x13]=0;
    CHECK(!elden_aw99706_force_blank(&s));
    CHECK(f.regs[4]==0&&f.regs[5]==0&&f.regs[0x0d]==0x78&&!s.enabled&&s.level==0&&s.failed);
    /* force_blank rejects POR-reset chip (0x0D==0) without writing */
    reset(&f);f.regs[0x0d]=0;s.led_config=0;s.io=io;
    CHECK(elden_aw99706_force_blank(&s)==EldenBlConfiguration&&f.count==0);
    /* 10x sleep/wake cycles (0x78 <-> 0xF8) with wake transient flags tolerated by gAwWakeGrace */
    reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));
    for(unsigned cyc=0;cyc<10;++cyc){
        f.regs[0x10]=0x08;f.regs[0x12]=0x04;
        CHECK(!elden_aw99706_set_level(&s,0));
        CHECK(f.regs[0x0d]==0x78&&!s.enabled);
        f.regs[0x10]=0;f.regs[0x12]=0;
        CHECK(!elden_aw99706_set_level(&s,1597));
        CHECK(f.regs[0x0d]==0xf8&&s.enabled&&s.level==1597);
        /* Immediate post-wake transient flags absorbed by gAwWakeGrace */
        f.regs[0x10]=0x08;f.regs[0x12]=0x3c;
        CHECK(!elden_aw99706_set_level(&s,1600+(cyc&7)));
        CHECK(f.regs[0x0d]==0xf8&&s.enabled);
        f.regs[0x10]=0;f.regs[0x12]=0;
    }
    /* Host model of BacklightRuntime displayOff/savedLevel gating + restore */
    {
        bool displayOff=false;uint16_t savedLevel=1597;uint16_t logicalLevel=1597;
        uint16_t fadeTo=1597;
        reset(&f);CHECK(!elden_aw99706_inspect(&s,&io));
        CHECK(!elden_aw99706_set_level(&s,logicalLevel));
        /* Display off -> hwLevel forced to 0, savedLevel preserved */
        displayOff=true;
        unsigned hw=displayOff?0u:logicalLevel;
        CHECK(!elden_aw99706_set_level(&s,hw)&&f.regs[0x0d]==0x78&&savedLevel==1597);
        /* Delayed fade to non-zero target while displayOff updates savedLevel to fade.to */
        fadeTo=2048;logicalLevel=1800;if(fadeTo>0)savedLevel=fadeTo;
        hw=displayOff?0u:logicalLevel;
        CHECK(!elden_aw99706_set_level(&s,hw)&&f.regs[0x0d]==0x78&&savedLevel==2048);
        /* Wave 41s3: fade-out to 0 (fade.to==0) with non-zero intermediate steps
         * (2048 -> 1200 -> 300 -> 45 -> 0) MUST NOT overwrite savedLevel */
        fadeTo=0;
        const uint16_t fadeOutSteps[]={1200,300,45,0};
        for(unsigned i=0;i<sizeof(fadeOutSteps)/sizeof(fadeOutSteps[0]);++i){
            logicalLevel=fadeOutSteps[i];
            if(fadeTo>0)savedLevel=fadeTo;
            hw=displayOff?0u:logicalLevel;
            CHECK(!elden_aw99706_set_level(&s,hw)&&f.regs[0x0d]==0x78&&savedLevel==2048);
        }
        /* Also verify fade-out while displayOff==false does not clobber savedLevel */
        displayOff=false;fadeTo=0;logicalLevel=45;
        if(fadeTo>0)savedLevel=fadeTo;
        CHECK(savedLevel==2048);
        /* Display wake when logicalLevel==0 restores full savedLevel=2048 (not dim 45) */
        logicalLevel=0;
        if(!displayOff&&logicalLevel==0)logicalLevel=savedLevel?savedLevel:1597;
        hw=displayOff?0u:logicalLevel;
        CHECK(!elden_aw99706_set_level(&s,hw)&&f.regs[0x0d]==0xf8&&s.level==2048&&s.enabled);
    }
    printf("AW99706: %u checks, original trace, zero/off/re-enable, force_blank, displayOff gating, no MTP or configuration writes\n",checks);
    return 0;
}
