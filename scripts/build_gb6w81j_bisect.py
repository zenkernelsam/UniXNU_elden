#!/usr/bin/env python3
"""Bisected, zero-ABI-risk Wave 14.2-Perf-A image ladder strictly on top of live-proven gb6w79j-thermal98 (SC=2227/MC=6650):
  1. gb6w81j-p4-core:    gb6w79j + status.o (PSTATE.SSBS=1 EL0) + rtclock.o (19.2MHz 64-bit) + sleh.o (0016)
                         (keeps ALL 29 gb6w79j core objs, ZALLOC_ENABLE_LOGGING=1, MACH_ASSERT=1, exact IOUserClient_lan.o!)
  2. gb6w82j-fasttrap:   gb6w81j + locore_w82.o (EL0 CNTVCT_EL0 fast-trap, HAS_16BIT_ASID=1) + kdebug.o
  3. gb6w81k-ubsan-safe: gb6w81j + 16 non-early BSD/IOKit/VM-leaf UBSan-free objs (MACH_ASSERT=1, NO zalloc/pmap_data/arm_vm_init/caches/machine_routines/debug/vm_fault/vm_kern!)
All images include exact-CDHash w29x6_rules + bt_cdhash=e208a031 + RW trust_cache_rt_storage + IOSurfaceRootUserClient grant + e=9/50Hz scrOff fixes.
"""
import os, pathlib, sys
sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base

# Re-use exact verified objects already built in /root/elden-r86-work/gb6-w79c-appsync and gb6-w81-clean
W79 = base.WORK
W81 = base.W81 / 'objs'

# Safe non-early UBSan-stripped objects (exclude zalloc, arm_vm_init, pmap_data, caches, machine_routines, debug, vm_fault, vm_kern, kdp, kdp_udp, arm_init_p4, cpu_w5, ubc_subr)
SAFE_UBSAN_BN = {
    'ipc_kobject.o', 'thread_group.o', 'work_interval.o',
    'vm_compressor_backing_store.o', 'iokit_rpc.o',
    'vfs_syscalls.o', 'vfs_vnops.o', 'kpi_vfs.o',
    'kern_descrip.o', 'kern_exit.o', 'kern_newsysctl.o',
    'kern_memorystatus_notify.o', 'kern_codesigning.o', 'uipc_socket.o',
    'OSMetaClass.cpo', 'OSKext.cpo', 'mac_base.o',
}

def main():
    import json, shutil
    out_pmic = W79 / 'pmic_ar/libEldenPmicClient.a'
    ubc_obj = W79 / 'ubc_subr_appsync.o'
    kt_obj = W79 / 'kern_trustcache_fix.o'
    iouc_obj = W79 / 'IOUserClient_lan.o'
    shims_base = W79 / 'p142_shims_base.o'
    for p in (out_pmic, ubc_obj, kt_obj, iouc_obj, shims_base):
        assert p.is_file(), f'Missing {p}'

    orig_lc = json.loads((base.GB6 / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    base_fl = []
    for ln in (base.GB6 / 'link.filelist').read_text('utf-8').splitlines():
        s = ln.strip()
        if not s: continue
        bn = os.path.basename(s)
        if bn == 'EldenCompatV2Shim.o': base_fl.append(str(shims_base))
        elif bn == 'ubc_subr.o': base_fl.append(str(ubc_obj))
        elif bn == 'kern_trustcache.o': base_fl.append(str(kt_obj))
        elif bn == 'IOUserClient.o': base_fl.append(str(iouc_obj))
        elif os.path.exists(s): base_fl.append(s)
        else: base_fl.append(str(base.REC_XNU / bn))

    # Clean prior pkg subdirs if re-running
    for tag in ('gb6w81j-p4-core', 'gb6w82j-fasttrap', 'gb6w81k-ubsan-safe'):
        d = W79 / f'pkg-{tag}'
        if d.exists(): shutil.rmtree(d)

    # 1. gb6w81j-p4-core: ONLY status.o + rtclock.o + sleh.o (keeps ZALLOC_ENABLE_LOGGING=1, all core objs intact)
    fl_81j = []
    for s in base_fl:
        bn = os.path.basename(s)
        if bn in ('status.o', 'rtclock.o', 'sleh.o'):
            fl_81j.append(str(W81 / bn))
        else:
            fl_81j.append(s)
    base.link_and_package('gb6w81j-p4-core', fl_81j, orig_lc, out_pmic, stock_meta, avbtool, avb_key, prop_args, env,
                          'Bisected on gb6w79j: ONLY status.o (SSBS=1 EL0) + rtclock.o (19.2MHz 64-bit) + sleh.o (0016); keeps zalloc/pmap/arm_vm_init/caches intact')

    # 2. gb6w82j-fasttrap: gb6w81j + locore_w82.o + kdebug.o (replaces kdebug.o or appends if absent)
    fl_82j = []
    saw_kd = False
    for s in fl_81j:
        bn = os.path.basename(s)
        if bn == 'locore.o':
            fl_82j.append(str(W81 / 'locore_w82.o'))
        elif bn in ('kdebug.o', '568-attempt1.o'):
            fl_82j.append(str(W81 / 'kdebug.o')); saw_kd = True
        else:
            fl_82j.append(s)
    if not saw_kd:
        fl_82j.append(str(W81 / 'kdebug.o'))
    base.link_and_package('gb6w82j-fasttrap', fl_82j, orig_lc, out_pmic, stock_meta, avbtool, avb_key, prop_args, env,
                          'gb6w81j-p4-core + locore_w82.o (EL0 CNTVCT_EL0 fast-trap HAS_16BIT_ASID=1) + kdebug.o')

    # 3. gb6w81k-ubsan-safe: gb6w81j + 17 non-early UBSan-stripped BSD/IOKit/VM-leaf objs
    fl_81k = []
    for s in fl_81j:
        bn = os.path.basename(s)
        if bn in SAFE_UBSAN_BN:
            fl_81k.append(str(W81 / bn))
        else:
            fl_81k.append(s)
    base.link_and_package('gb6w81k-ubsan-safe', fl_81k, orig_lc, out_pmic, stock_meta, avbtool, avb_key, prop_args, env,
                          'gb6w81j-p4-core + 17 non-early UBSan-stripped BSD/IOKit/VM-leaf objs (excludes zalloc/pmap_data/arm_vm_init/caches/machine_routines/debug/vm_fault/vm_kern)')

if __name__ == '__main__':
    main()
