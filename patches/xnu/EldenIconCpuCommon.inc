// SPDX-License-Identifier: MIT
#include "EldenIconCpuPaths.h"
#include "EldenAppregdCdhash.h"
static volatile unsigned elden_icon_cpu_ready;
extern char *proc_best_name(proc_t);
static uint64_t elden_icon_cpu_processes[64];
static unsigned elden_icon_cpu_process_count;
static void elden_icon_cpu_record(proc_t p)
{
    unsigned slot=__atomic_fetch_add(&elden_icon_cpu_process_count,1u,__ATOMIC_RELAXED);
    if(slot<64)__atomic_store_n(&elden_icon_cpu_processes[slot],proc_uniqueid(p),__ATOMIC_RELEASE);
    printf("ELDEN_ICON_CPU selected pid=%d unique=%llu name=%s\n",proc_pid(p),(unsigned long long)proc_uniqueid(p),proc_best_name(p));
}
static int elden_icon_cpu_process_selected(proc_t p)
{
    if(!p || !__atomic_load_n(&elden_icon_cpu_ready,__ATOMIC_ACQUIRE))return 0;
    uint64_t identity=proc_uniqueid(p);
    if(!identity)return 0;
    for(unsigned i=0;i<64;++i)if(__atomic_load_n(&elden_icon_cpu_processes[i],__ATOMIC_ACQUIRE)==identity)return 1;
    return 0;
}
int elden_icon_cpu_observe_process(proc_t p)
{
    return elden_icon_cpu_process_selected(p);
}
static void elden_icon_cpu_progress(proc_t p,const char *stage,int result,uint64_t value)
{
    static unsigned lines;
    if(!elden_icon_cpu_process_selected(p) || __atomic_add_fetch(&lines,1u,__ATOMIC_RELAXED)>128) return;
    printf("ELDEN_ICON_PROGRESS pid=%d unique=%llu stage=%s result=%d value=%llx flags=%llx\n",
        proc_pid(p),(unsigned long long)proc_uniqueid(p),stage,result,(unsigned long long)value,
        (unsigned long long)proc_getcsflags(p));
}
static int
elden_icon_cpu_selected(const char *original)
{
    return __atomic_load_n(&elden_icon_cpu_ready,__ATOMIC_ACQUIRE) && !strcmp(original,ELDEN_ICON_ORIGINAL_PATH);
}
/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Called only by the existing exact-name/CDHash, bounded exit observer.
 * Reads the current thread's saved EL0 frame chain before teardown; no policy
 * or task state is changed and failed user reads simply stop the trace. */
#include <mach/arm/thread_status.h>
#include <machine/machine_routines.h>
static void elden_bt_exit_stack(proc_t p)
{
    if(p!=current_proc()||ml_at_interrupt_context()||!ml_get_interrupts_enabled())return;
    /* kern_exec's historical forward declaration returns struct savearea*;
     * the native ARM implementation returns the same pointer to its saved state. */
    arm_saved_state_t *state=(arm_saved_state_t *)(void *)get_user_regs(current_thread());
    if(!state||!is_saved_state64(state)||(saved_state64(state)->cpsr&15)!=0)return;
    uint64_t pc=get_saved_state_pc(state),lr=get_saved_state_lr(state),fp=get_saved_state_fp(state);
    printf("ELDEN_BT_EXIT_STACK pid=%d pc=%llx lr=%llx fp=%llx syscall=%llx\n",
           proc_pid(p),(unsigned long long)pc,(unsigned long long)lr,
           (unsigned long long)fp,(unsigned long long)get_saved_state_reg(state,16));
    for(unsigned i=0;i<8&&fp;i++){
        if(fp<4096||fp>=(UINT64_C(1)<<39)-16||(fp&15))break;
        uint64_t pair[2];int error=copyin((user_addr_t)fp,pair,sizeof(pair));
        if(error){printf("ELDEN_BT_EXIT_FRAME pid=%d index=%u error=%d\n",proc_pid(p),i,error);break;}
        printf("ELDEN_BT_EXIT_FRAME pid=%d index=%u return=%llx\n",proc_pid(p),i,(unsigned long long)pair[1]);
        if(!pair[0]||pair[0]<=fp||pair[0]-fp>1048576)break;
        fp=pair[0];
    }
}

int elden_icon_cpu_exit_selected(proc_t p)
{
    static unsigned count;
    /* Diagnostic only: expose the original exit reason before changing policy.
     * Bound independently from IconServices and require the exact native daemon. */
    static unsigned bt_count;
    if (p && !strcmp(proc_best_name(p), "bluetoothd")) {
        static const unsigned char bt_expected[20] = {0xe2,0x08,0xa0,0x31,0xc7,0xc4,0x70,0xfb,0x36,0x19,0x16,0xdb,0x10,0xd7,0x32,0xec,0xec,0xe8,0x45,0x02};
        unsigned char bt_actual[20];
        if (!proc_getcdhash(p, bt_actual) && !memcmp(bt_actual, bt_expected, sizeof(bt_expected))) {
            unsigned allowed=__atomic_add_fetch(&bt_count, 1u, __ATOMIC_RELAXED) <= 16;
            if(allowed)elden_bt_exit_stack(p);
            return allowed;
        }
    }

    if (!elden_icon_cpu_process_selected(p)) return 0;
    return __atomic_add_fetch(&count,1u,__ATOMIC_RELAXED)<=16;
}
/* The owner-built clone lives in the verified RAM bindfs, not an Apple sealed
 * volume. Admit only its observed category-6 volume failure. All other launch
 * errors and all subsequent code-signature checks keep their original result. */
/* SPDX-License-Identifier: MIT */
/* Same observed RAM-overlay volume failure as the existing IconServices
 * owner exception. Only our exact signed helper is admitted; MAC/signature
 * errors and subsequent executable-page checks are not changed. */
extern int elden_bt_runtime_ready(void);
extern int elden_reboot_in_progress(void) __attribute__((weak_import));
static int elden_bt_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(elden_reboot_in_progress && elden_reboot_in_progress()){
        printf("ELDEN_BT_OWNER_LAUNCH refused pid=%d reason=shutdown\n",p?proc_pid(p):-1);
        return 0;
    }
    if(!p || !imgp || strcmp(proc_best_name(p),"BlueTool") ||
       error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||
       imgp->ip_mac_return || !imgp->ip_vp || !imgp->ip_px_sa ||
       ((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type!=1 ||
       (imgp->ip_csflags&(CS_VALID|CS_SIGNED))!=(CS_VALID|CS_SIGNED) ||
       !elden_bt_runtime_ready())return 0;
    int mode=0;PE_parse_boot_argn("elden-wcn-power",&mode,sizeof(mode));
    if(mode!=4)return 0;
    mount_t mount=vnode_mount(imgp->ip_vp);
    if(!mount || vnode_vtype(imgp->ip_vp)!=VREG ||
       strcmp(vfs_statfs(mount)->f_fstypename,"bindfs") ||
       (vfs_flags(mount)&(MNT_RDONLY|MNT_UNION))!=(MNT_RDONLY|MNT_UNION))return 0;
    char path[128];int length=sizeof(path);
    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/sbin/BlueTool"))return 0;
    char *message=exit_reason_get_string_desc(reason);
    if(!message || strnlen(message,1024)>=1024 ||
       !strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024))return 0;
    static const unsigned char expected[20]={0xea,0xbc,0x94,0x0a,0xd5,0x5b,0xa4,0x9e,0x39,0xe5,0xc1,0x26,0x40,0xff,0xaa,0x34,0x38,0x5c,0xfe,0xbc};
    unsigned char actual[20];
    if(proc_getcdhash(p,actual) || memcmp(actual,expected,sizeof(expected)))return 0;
    printf("ELDEN_BT_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 RAM-overlay=1 category6-volume-only\n",proc_pid(p));
    return 1;
}

/* SPDX-License-Identifier: MIT */
/* Same observed RAM-overlay volume failure as the existing IconServices
 * owner exception. Only our exact signed helper is admitted; MAC/signature
 * errors and subsequent executable-page checks are not changed. */
extern int elden_wifi_assets_ready(void);
static int elden_wifi_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(elden_reboot_in_progress && elden_reboot_in_progress()){
        printf("ELDEN_WIFI_OWNER_LAUNCH refused pid=%d reason=shutdown\n",p?proc_pid(p):-1);
        return 0;
    }
    if(!p || !imgp ||
       error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||
       imgp->ip_mac_return || !imgp->ip_vp || !imgp->ip_px_sa ||
       ((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type!=1 ||
       (imgp->ip_csflags&(CS_VALID|CS_SIGNED))!=(CS_VALID|CS_SIGNED) ||
       !elden_wifi_assets_ready())return 0;
    int mode=0;PE_parse_boot_argn("ewt",&mode,sizeof(mode));
    if(mode!=1)return 0;
    mount_t mount=vnode_mount(imgp->ip_vp);
    if(!mount || vnode_vtype(imgp->ip_vp)!=VREG ||
       strcmp(vfs_statfs(mount)->f_fstypename,"bindfs") ||
       (vfs_flags(mount)&(MNT_RDONLY|MNT_UNION))!=(MNT_RDONLY|MNT_UNION))return 0;
    char path[128];int length=sizeof(path);
    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/libexec/unixnu-wpa_supplicant"))return 0;
    char *message=exit_reason_get_string_desc(reason);
    if(!message || strnlen(message,1024)>=1024 ||
       !strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024))return 0;
    static const unsigned char expected[20]={0x13,0x38,0x0e,0x10,0xab,0x4d,0x45,0xa1,0x61,0x03,0x96,0x0e,0x01,0x9f,0x57,0x6f,0x74,0x67,0x99,0xb2};
    unsigned char actual[20];
    if(proc_getcdhash(p,actual) || memcmp(actual,expected,sizeof(expected)))return 0;
    printf("ELDEN_WIFI_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 RAM-overlay=1 category6-volume-only\n",proc_pid(p));
    return 1;
}

static int elden_gpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(!p || !imgp ||
       error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||
       imgp->ip_mac_return || !imgp->ip_vp || !imgp->ip_px_sa ||
       ((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type!=1 ||
       (imgp->ip_csflags&(CS_VALID|CS_SIGNED))!=(CS_VALID|CS_SIGNED))return 0;
    int mode=0;PE_parse_boot_argn("sheng-gpu-addon",&mode,sizeof(mode));
    if(mode!=1)return 0;
    mount_t mount=vnode_mount(imgp->ip_vp);
    if(!mount || vnode_vtype(imgp->ip_vp)!=VREG)return 0;
    const char *fstype=vfs_statfs(mount)->f_fstypename;
    if(strcmp(fstype,"apfs") && strcmp(fstype,"bindfs"))return 0;
    char path[128];int length=sizeof(path);
    if(vn_getpath(imgp->ip_vp,path,&length))return 0;
    const int is_probe=!strcmp(path,"/usr/libexec/adrenoprobed");
    const int is_appregd=!strcmp(path,"/usr/libexec/elden-appregd");
    const int is_laninstalld=!strcmp(path,"/usr/libexec/elden-laninstalld");
    if(!is_probe && !is_appregd && !is_laninstalld)return 0;
    static const unsigned char expected_new[20]={0xb7,0xa4,0xd2,0x7c,0xd8,0x8f,0xf3,0xb6,0x3f,0x18,0x0a,0x7c,0x20,0x4f,0x9f,0x85,0xee,0x16,0xcc,0x29};
    static const unsigned char expected_old[20]={0x20,0xb6,0xec,0xc7,0x9b,0x11,0x40,0x1c,0x77,0xd3,0xf7,0xcf,0x7c,0x83,0x62,0xf9,0xd5,0xe7,0xb4,0x2e};
    static const unsigned char expected_probe_h35[20]={0xc5,0xe7,0xda,0x16,0x70,0x99,0x5c,0xd3,0x09,0x1f,0xc6,0x27,0xfb,0x69,0x55,0x62,0xad,0xb9,0x0d,0x74};
    static const unsigned char expected_appregd[20]={ELDEN_APPREGD_CDHASH_BYTES};
    static const unsigned char expected_laninstalld[20]={0x9c,0x39,0x2b,0xed,0x43,0x86,0xb1,0xec,0x26,0x11,0xcc,0x1d,0xf6,0xc1,0xd5,0x29,0x74,0x49,0x46,0xdc};
    static const unsigned char expected_laninstalld_h37[20]={0xbb,0x29,0xbd,0x0b,0x0b,0xa6,0xbb,0x22,0xbb,0xe0,0x95,0xdb,0x37,0x8c,0x5f,0xc8,0xa0,0x94,0x22,0x52};
    unsigned char actual[20];
    if(proc_getcdhash(p,actual))return 0;
    if(is_probe && memcmp(actual,expected_probe_h35,sizeof(expected_probe_h35)) && memcmp(actual,expected_new,sizeof(expected_new)) && memcmp(actual,expected_old,sizeof(expected_old)))return 0;
    if(is_appregd && memcmp(actual,expected_appregd,sizeof(expected_appregd)))return 0;
    if(is_laninstalld && memcmp(actual,expected_laninstalld,sizeof(expected_laninstalld)) && memcmp(actual,expected_laninstalld_h37,sizeof(expected_laninstalld_h37)))return 0;
    char *message=exit_reason_get_string_desc(reason);
    if(!message || strnlen(message,1024)>=1024 ||
       !strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024)){
        printf("ELDEN_GPU_OWNER_LAUNCH inspect pid=%d fs=%s msg=%s\n",proc_pid(p),fstype,message?message:"(null)");
        return 0;
    }
    printf("ELDEN_GPU_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 fs=%s category6-volume-only\n",proc_pid(p),fstype);
    return 1;
}


static int elden_bluetoothd_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(!p || !imgp || !imgp->ip_vp)return 0;
    char path[128];int length=sizeof(path);
    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/sbin/bluetoothd"))return 0;
    if(elden_reboot_in_progress && elden_reboot_in_progress()){
        printf("ELDEN_BTD_OWNER_LAUNCH refused pid=%d reason=shutdown\n",proc_pid(p));
        return 0;
    }
    if(error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION)return 0;
    int lt=(imgp->ip_px_sa)?((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type:-1;
    mount_t mount=vnode_mount(imgp->ip_vp);
    const char *fstype=(mount)?vfs_statfs(mount)->f_fstypename:"none";
    static const unsigned char expected[20]={0xe2,0x08,0xa0,0x31,0xc7,0xc4,0x70,0xfb,0x36,0x19,0x16,0xdb,0x10,0xd7,0x32,0xec,0xec,0xe8,0x45,0x02};
    unsigned char actual[20];
    int cd_err=proc_getcdhash(p,actual);
    int cd_ok=(!cd_err && !memcmp(actual,expected,sizeof(expected)));
    char *message=exit_reason_get_string_desc(reason);
    int msg_ok=(message && strnlen(message,1024)<1024 &&
        (strnstr(message,"c[8]p[1]m[5]e[5], (in-tc-with-constraint-category)",1024) ||
         strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024)));
    unsigned csf=(unsigned)imgp->ip_csflags;
    if(!imgp->ip_mac_return && lt==1 && (csf==0x300u || (csf&CS_SIGNED)) &&
       mount && vnode_vtype(imgp->ip_vp)==VREG &&
       (!strcmp(fstype,"apfs") || !strcmp(fstype,"bindfs")) && cd_ok && msg_ok) {
        printf("ELDEN_BTD_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 fs=%s cs=0x%x\n",
            proc_pid(p),fstype,csf);
        return 1;
    }
    printf("ELDEN_BTD_OWNER_LAUNCH diag pid=%d mac=%d lt=%d cs=0x%x fs=%s cd_err=%d cd_ok=%d msg_ok=%d\n",
        proc_pid(p),imgp->ip_mac_return,lt,csf,fstype,cd_err,cd_ok,msg_ok);
    return 0;
}

static int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(elden_gpu_owner_launch(p,imgp,error,reason))return 1;
    if(elden_wifi_owner_launch(p,imgp,error,reason))return 1;
    if(elden_bt_owner_launch(p,imgp,error,reason))return 1;
    if(elden_bluetoothd_owner_launch(p,imgp,error,reason))return 1;
    if(error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
        reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||
        !elden_icon_cpu_process_selected(p) || imgp->ip_mac_return || !imgp->ip_vp ||
        !imgp->ip_px_sa || ((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type!=1 ||
        kauth_cred_getuid(vfs_context_ucred(imgp->ip_vfs_context))!=276) return 0;
    mount_t mount=vnode_mount(imgp->ip_vp);
    if(vnode_vtype(imgp->ip_vp)!=VREG || strcmp(vfs_statfs(mount)->f_fstypename,"bindfs") ||
        (vfs_flags(mount)&(MNT_RDONLY|MNT_UNION))!=(MNT_RDONLY|MNT_UNION)) return 0;
    char *message=exit_reason_get_string_desc(reason);
    if(!message || strnlen(message,1024)>=1024 ||
        !strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024)) return 0;
    static const unsigned char expected[20]={0x15,0x2b,0xdc,0xb5,0xa3,0xa3,0xef,0x6b,0x76,0xd1,0x16,0x15,0xb0,0x30,0x54,0x17,0x64,0xed,0x4b,0x01};
    unsigned char actual[20];
    if(proc_getcdhash(p,actual) || memcmp(actual,expected,sizeof(expected))) return 0;
    printf("ELDEN_ICON_OWNER_LAUNCH accepted pid=%d unique=%llu exact-cdhash=1 RAM-overlay=1 category6-volume-only\n",proc_pid(p),(unsigned long long)proc_uniqueid(p));
    return 1;
}
void elden_icon_cpu_user_marker(proc_t p,uint32_t code,uint64_t status,uint64_t mode,uint64_t version,uint64_t magic)
{
    if(code==0xfe700020u){
        extern int elden_bt_native_init_result(proc_t,uint32_t) __attribute__((weak_import));
        extern uint32_t cs_text_fixup_parsed,cs_text_fixup_applied;
        static unsigned init_results;
        static const unsigned char expected[20]={0xe2,0x08,0xa0,0x31,0xc7,0xc4,0x70,0xfb,0x36,0x19,0x16,0xdb,0x10,0xd7,0x32,0xec,0xec,0xe8,0x45,0x02};
        unsigned char actual[20];
        if(!p||status!=1||version<UINT64_C(0x100000000)||version>UINT64_C(0x7ffffffff000)||
           (version&4095)||magic!=0x4843||strcmp(proc_best_name(p),"bluetoothd")||
           proc_getcdhash(p,actual)||memcmp(actual,expected,20))return;
        int accepted=elden_bt_native_init_result?elden_bt_native_init_result(p,(uint32_t)mode):0;
        if(__atomic_add_fetch(&init_results,1u,__ATOMIC_RELAXED)<=16){
            uint8_t support[64]={0},cache=0,flags[2]={0};uint32_t getter=0,setter=0;
            int a=copyin((user_addr_t)(version+0x820),support,sizeof(support));
            int b=copyin((user_addr_t)(version-0x7000+0x8b0),&cache,1);
            int c=copyin((user_addr_t)(version-0x9000+0x32d),flags,sizeof(flags));
            int d=copyin((user_addr_t)(version-0x66f344),&getter,4);
            int e=copyin((user_addr_t)(version-0x72e120),&setter,4);
            unsigned nonzero=0;for(unsigned i=0;i<64;i++)nonzero+=support[i]!=0;
            printf("ELDEN_BT_NATIVE_INIT pid=%d result=%u accepted=%d\n",proc_pid(p),(unsigned)(uint32_t)mode,accepted);
            printf("ELDEN_BT_CAPS copy=%d/%d/%d/%d/%d nonzero=%u byte18=%02x byte37=%02x cache=%u vendor=%u standard=%u getter=%08x setter=%08x parsed=%u applied=%u\n",
                a,b,c,d,e,nonzero,support[18],support[37],cache,flags[0],flags[1],getter,setter,cs_text_fixup_parsed,cs_text_fixup_applied);
        }
        return;
    }
    if(code==0xfe700028u){
        static unsigned waits;
        static const unsigned char expected[20]={0xe2,0x08,0xa0,0x31,0xc7,0xc4,0x70,0xfb,0x36,0x19,0x16,0xdb,0x10,0xd7,0x32,0xec,0xec,0xe8,0x45,0x02};
        unsigned char actual[20];
        if(!p||status!=1||mode>240||version>1||magic!=0x4843||strcmp(proc_best_name(p),"bluetoothd")||
           proc_getcdhash(p,actual)||memcmp(actual,expected,20))return;
        if(__atomic_add_fetch(&waits,1u,__ATOMIC_RELAXED)<=16)
            printf("ELDEN_BT_ADDRESS_PROPERTY pid=%d sleeps=%u present=%u; original address validation follows\n",proc_pid(p),(unsigned)mode,(unsigned)version);
        return;
    }

    /* Typed helper phases, bound to its newly built and verified CodeDirectory. */
    if(code==0xfe70001cu){
        static unsigned helper_markers;
        static const unsigned char expected[20]={0xea,0xbc,0x94,0x0a,0xd5,0x5b,0xa4,0x9e,0x39,0xe5,0xc1,0x26,0x40,0xff,0xaa,0x34,0x38,0x5c,0xfe,0xbc};
        unsigned char actual[20];
        if(!p || magic!=UINT64_C(0x42544832) || status<1 || status>8 || (version&255)>3 || (version>>41) ||
           strcmp(proc_best_name(p),"BlueTool") || proc_getcdhash(p,actual) || memcmp(actual,expected,20) ||
           __atomic_add_fetch(&helper_markers,1u,__ATOMIC_RELAXED)>64)return;
        printf("ELDEN_BT_HELPER pid=%d phase=%u script=%u result=%d state=%u identity=%u\n",
            proc_pid(p),(unsigned)status,(unsigned)(version&255),(int)(uint32_t)mode,
            (unsigned)((version>>8)&UINT64_C(0xffffffff)),(unsigned)((version>>40)&1));
        return;
    }

    if(code==ELDEN_ICON_GLYPH_TRACE_CODE){
        static unsigned glyph_reported;
        if(!elden_icon_cpu_process_selected(p)||magic!=ELDEN_ICON_TRACE_MAGIC||version!=1||status<1||status>4||
           kauth_cred_getuid(vfs_context_ucred(vfs_context_current()))!=276)return;
        if(__atomic_add_fetch(&glyph_reported,1u,__ATOMIC_RELAXED)>64)return;
        printf("ELDEN_GLYPH pid=%d stage=%llu data=%llx\n",proc_pid(p),(unsigned long long)status,(unsigned long long)mode);
        return;
    }
    static unsigned reported,rejected;
    if(code!=ELDEN_ICON_TRACE_CODE || !elden_icon_cpu_process_selected(p))return;
    unsigned uid=kauth_cred_getuid(vfs_context_ucred(vfs_context_current()));
    if(magic!=ELDEN_ICON_TRACE_MAGIC || mode!=0 || version!=1 || status<1 || status>10 || uid!=276){
        if(__atomic_add_fetch(&rejected,1u,__ATOMIC_RELAXED)<=8)
            printf("ELDEN_ICON_MARKER rejected pid=%d uid=%u status=%llu mode=%llu version=%llu magic=%llx\n",proc_pid(p),uid,(unsigned long long)status,(unsigned long long)mode,(unsigned long long)version,(unsigned long long)magic);
        return;
    }
    if (__atomic_add_fetch(&reported,1u,__ATOMIC_RELAXED)>64) return;
    static const char *const names[]={"loaded","installed","refused-process","refused-enable",
        "refused-load","refused-uuid","refused-abi","refused-implementation","refused-race","superseded"};
    printf("ELDEN_ICON_CPU %s pid=%d via=kdebug-marker\n",names[status-1],proc_pid(p));
}
