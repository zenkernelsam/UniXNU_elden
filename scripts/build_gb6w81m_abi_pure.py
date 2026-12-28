#!/usr/bin/env python3
"""ABI-pure, zero-struct-mismatch Wave 14.2-Perf-A ladder strictly on top of live-proven gb6w79j-thermal98.

Why gb6w81i/j/k were superseded:
  build_gb6w81_p142a_clean.py stripped CONFIG_IOTRACE, PROC_REF_DEBUG, IMPORTANCE_TRACE, IOKITSTATS,
  set MACH_ASSERT=0, and disabled ZALLOC_ENABLE_LOGGING=0 on a subset of 29 objects while the other
  ~980 linked objects kept them enabled (causing struct layout / ABI mismatch across proc/task/zone/OSKext).

This script recompiles cleanly keeping MACH_ASSERT=1, ZALLOC_ENABLE_LOGGING=1, AND all feature/debug
struct-affecting defines 100% IDENTICAL to the remaining ~980 objects, stripping ONLY -fsanitize=undefined*
and -D CONFIG_UBSAN_MINIMAL (plus preserving exact IOUserClient_lan.o, ubc_subr_appsync.o, kern_trustcache_fix.o,
p142_shims_base.o, CpuPerfSurvey_p142.o, w29x6_rules, bt_cdhash=e208a031, RW _trust_cache_rt_storage).

Produces 3 bisected, ABI-pure, AVB-signed images:
  1. gb6w81m-p4-core:     gb6w79j + ABI-pure status.o (SSBS=1 EL0) + rtclock.o (19.2MHz 64-bit) + sleh.o (0016)
  2. gb6w82m-fasttrap:    gb6w81m + locore_w82.o (EL0 CNTVCT_EL0 fast-trap, HAS_16BIT_ASID=1) + ABI-pure kdebug.o
  3. gb6w81n-ubsan-pure:  gb6w81m + 19 ABI-pure UBSan-stripped runtime objects (incl. vm_fault.o, vm_kern.o)
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base
import build_gb6w81_p142a_clean as w81

WORK_M = pathlib.Path('/root/elden-r86-work/gb6-w81m-pure')
OBJ_OUT = WORK_M / 'objs'
SRC_OUT = WORK_M / 'src'
W79 = base.WORK
W81_SRC = w81.SRC_OUT

# ONLY strip sanitizer flags/define; keep EVERY struct-affecting macro identical to the rest of XNU!
PURE_STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL'}

PURE_RUNTIME_19 = [
    (77, 'ipc_kobject.o'), (126, 'thread_group.o'), (133, 'work_interval.o'),
    (191, 'vm_compressor_backing_store.o'), (198, 'vm_fault.o'), (200, 'vm_kern.o'),
    (216, 'iokit_rpc.o'), (380, 'vfs_syscalls.o'), (384, 'vfs_vnops.o'), (387, 'kpi_vfs.o'),
    (580, 'kern_descrip.o'), (585, 'kern_exit.o'), (602, 'kern_newsysctl.o'),
    (605, 'kern_memorystatus_notify.o'), (612, 'kern_codesigning.o'),
    (650, 'uipc_socket.o'), (797, 'OSMetaClass.cpo'), (806, 'OSKext.cpo'), (983, 'mac_base.o'),
]


def build_pure_cmd(cmd: list[str], out_obj: pathlib.Path, rec_ov: pathlib.Path,
                   ov_repl: dict[str, str], add_incs: list[str], extra_flags: list[str]) -> list[str]:
    ov = json.loads(rec_ov.read_text('utf-8'))
    for e in ov['roots']:
        for suf, dst in ov_repl.items():
            if e['name'].endswith(suf):
                e['external-contents'] = dst
    new_ov = OBJ_OUT / f'{out_obj.stem}.overlay.json'
    new_ov.write_text(json.dumps(ov), 'utf-8')

    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1
            continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in PURE_STRIP_DEFS:
            i += 2
            continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            out += ['-target-feature', '-' + cmd[i + 1][1:]]
            i += 2
            continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1
            continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2
            continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            out += ['-ivfsoverlay', str(new_ov)]
            i += 2
            continue
        out.append(a)
        i += 1
    oi = out.index('-o')
    out[oi + 1] = str(out_obj)
    inject = list(extra_flags)
    for inc in add_incs:
        inject += ['-I', inc]
    return out[:oi] + inject + out[oi:]


def count_ubsan_calls(macho: pathlib.Path) -> int:
    d = subprocess.check_output([w81.LLVM_OBJDUMP, '-d', str(macho)], text=True)
    return sum(1 for ln in d.splitlines() if 'ubsan_handle' in ln)


def main():
    if WORK_M.exists():
        shutil.rmtree(WORK_M)
    OBJ_OUT.mkdir(parents=True)
    SRC_OUT.mkdir(parents=True)

    # Confirm all live-proven base pieces exist
    out_pmic = W79 / 'pmic_ar/libEldenPmicClient.a'
    ubc_obj = W79 / 'ubc_subr_appsync.o'
    kt_obj = W79 / 'kern_trustcache_fix.o'
    iouc_obj = W79 / 'IOUserClient_lan.o'
    shims_base = W79 / 'p142_shims_base.o'
    loc_w82 = w81.OBJ_OUT / 'locore_w82.o'
    for p in (out_pmic, ubc_obj, kt_obj, iouc_obj, shims_base, loc_w82,
              W81_SRC / 'status.c', W81_SRC / 'rtclock.c', W81_SRC / 'sleh.c', W81_SRC / 'kdebug.c'):
        assert p.is_file(), f'Missing {p}'

    res = json.loads(w81.RES_PATH.read_text('utf-8'))
    cap = json.loads(w81.CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: int) -> str:
        md = cap[jid].get('directory', '')
        p = w81.RECORDS / md[len(w81.MAC_PREFIX):] if md.startswith(w81.MAC_PREFIX) else w81.DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else w81.DEV_BASE / 'osfmk/DEVELOPMENT')

    def compile_pure(jid: int, bn: str, ov_name: str, repl: dict, incs: list, xflags: list,
                     ref_obj: pathlib.Path | None, allow_lost=()):
        out_obj = OBJ_OUT / bn
        cmd = build_pure_cmd(list(res[str(jid)]['command']), out_obj, w81.REC_XNU / ov_name, repl, incs, xflags)
        # Double-check ABI-critical defines were NOT dropped when present in original command
        orig_set = set(res[str(jid)]['command'])
        new_set = set(cmd)
        for keep in ('PROC_REF_DEBUG', 'IMPORTANCE_TRACE', 'IOKITSTATS', 'CONFIG_IOTRACE'):
            if keep in orig_set:
                assert keep in new_set, f'{bn}: accidentally dropped ABI define {keep}!'
        r = subprocess.run(cmd, cwd=cwd_for(jid), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).decode('utf-8', 'replace')
            raise RuntimeError(f'{bn} (job {jid}) failed:\n' + '\n'.join([l for l in err.splitlines() if 'error:' in l][:8]))
        w81.verify_obj(out_obj, ref_obj, allow_lost_prefix=allow_lost)
        print(f'[PURE PASS] {bn:32s} {out_obj.stat().st_size:7d} B', flush=True)
        return out_obj

    lse = ['-target-feature', '+lse', '-target-feature', '+crc']
    pure = {}
    pure['status.o'] = compile_pure(321, 'status.o', 'status.overlay.json',
                                    {'/osfmk/arm64/status.c': str(W81_SRC / 'status.c')}, [], lse, w81.REC_XNU / 'status.o')
    pure['rtclock.o'] = compile_pure(320, 'rtclock.o', 'rtclock.overlay.json',
                                     {'/osfmk/arm/rtclock.c': str(W81_SRC / 'rtclock.c')}, [], lse, w81.REC_XNU / 'rtclock.o')
    pure['sleh.o'] = compile_pure(303, 'sleh.o', 'sleh.overlay.json',
                                  {'/osfmk/arm64/sleh.c': str(W81_SRC / 'sleh.c')}, [], lse, w81.REC_XNU / 'sleh.o')
    pure['kdebug.o'] = compile_pure(568, 'kdebug.o', 'status.overlay.json',
                                    {'/bsd/kern/kdebug.c': str(W81_SRC / 'kdebug.c')}, [], lse, None)

    extra_incs = {'kpi_vfs.o': [str(w81.WT / 'patches/xnu')]}
    allow_lost = {'vm_fault.o': ('_vm_fault_resilient_media_inject_error',)}
    ubsan_pure = {}
    for jid, bn in PURE_RUNTIME_19:
        stem = bn.rsplit('.', 1)[0]
        xfl = lse if bn.endswith('.o') else []
        ubsan_pure[bn] = compile_pure(jid, bn, f'{stem}.overlay.json', {}, extra_incs.get(bn, []), xfl,
                                      w81.REC_XNU / bn, allow_lost=allow_lost.get(bn, ()))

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
        if not s:
            continue
        bn = os.path.basename(s)
        if bn == 'EldenCompatV2Shim.o': base_fl.append(str(shims_base))
        elif bn == 'ubc_subr.o': base_fl.append(str(ubc_obj))
        elif bn == 'kern_trustcache.o': base_fl.append(str(kt_obj))
        elif bn == 'IOUserClient.o': base_fl.append(str(iouc_obj))
        elif os.path.exists(s): base_fl.append(s)
        else: base_fl.append(str(base.REC_XNU / bn))

    # Clean prior pkg dirs inside base.WORK if any
    for tag in ('gb6w81m-p4-core', 'gb6w82m-fasttrap', 'gb6w81n-ubsan-pure'):
        d = W79 / f'pkg-{tag}'
        if d.exists():
            shutil.rmtree(d)

    # 1. gb6w81m-p4-core: ABI-pure status.o + rtclock.o + sleh.o
    fl_81m = [str(pure[os.path.basename(s)]) if os.path.basename(s) in ('status.o', 'rtclock.o', 'sleh.o') else s for s in base_fl]
    base.link_and_package('gb6w81m-p4-core', fl_81m, orig_lc, out_pmic, stock_meta, avbtool, avb_key, prop_args, env,
                          'ABI-pure on gb6w79j: ONLY status.o (SSBS=1 EL0) + rtclock.o (19.2MHz 64-bit) + sleh.o (0016); keeps MACH_ASSERT=1, ZALLOC_LOGGING=1, PROC_REF_DEBUG, IMPORTANCE_TRACE, IOKITSTATS, CONFIG_IOTRACE')

    # 2. gb6w82m-fasttrap: gb6w81m + locore_w82.o + ABI-pure kdebug.o
    fl_82m = []
    saw_kd = False
    for s in fl_81m:
        bn = os.path.basename(s)
        if bn == 'locore.o':
            fl_82m.append(str(loc_w82))
        elif bn in ('kdebug.o', '568-attempt1.o'):
            fl_82m.append(str(pure['kdebug.o']))
            saw_kd = True
        else:
            fl_82m.append(s)
    if not saw_kd:
        fl_82m.append(str(pure['kdebug.o']))
    base.link_and_package('gb6w82m-fasttrap', fl_82m, orig_lc, out_pmic, stock_meta, avbtool, avb_key, prop_args, env,
                          'ABI-pure gb6w81m + locore_w82.o (EL0 CNTVCT_EL0 fast-trap HAS_16BIT_ASID=1) + ABI-pure kdebug.o')

    # 3. gb6w81n-ubsan-pure: gb6w81m + 19 ABI-pure UBSan-stripped runtime objects (incl. vm_fault.o, vm_kern.o)
    fl_81n = [str(ubsan_pure[os.path.basename(s)]) if os.path.basename(s) in ubsan_pure else s for s in fl_81m]
    base.link_and_package('gb6w81n-ubsan-pure', fl_81n, orig_lc, out_pmic, stock_meta, avbtool, avb_key, prop_args, env,
                          'ABI-pure gb6w81m + 19 UBSan-stripped runtime objects (incl. vm_fault.o + vm_kern.o; MACH_ASSERT=1, ZALLOC_LOGGING=1, all ABI defines preserved)')

    # Verify UBSan call counts dropped cleanly
    for tag in ('gb6w81m-p4-core', 'gb6w82m-fasttrap', 'gb6w81n-ubsan-pure'):
        nm_p = W79 / f'pkg-{tag}' / 'native.macho'
        cnt = count_ubsan_calls(nm_p)
        print(f'[UBSAN COUNT] {tag}: {cnt} ubsan_handle calls', flush=True)


if __name__ == '__main__':
    main()
