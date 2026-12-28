#!/usr/bin/env python3
"""ABI-pure near-zero-UBSan sprint build: gb6w87-0ubsan-pure.

Strictly on top of gb6w86-gpu-dcvs (which itself is strictly on top of gb6w83-p4-curve MC 6,752):
  - Keeps ALL 1,010 struct-affecting defines 100% UNIFORM (MACH_ASSERT=1, ZALLOC_ENABLE_LOGGING=1,
    PROC_REF_DEBUG, IMPORTANCE_TRACE, IOKITSTATS, CONFIG_IOTRACE all preserved).
  - Strips ONLY `-fsanitize=undefined*`, `-fno-sanitize*`, and `-D CONFIG_UBSAN_MINIMAL` on the 27
    remaining stock XNU objects that had overlays in reconstruct-h37-deps/xnu_objs (including
    zalloc.o [102], uipc_socket.o [75], vm_fault.o [70], OSKext.cpo [42], vm_kern.o [41],
    kern_descrip.o [40], vm_compressor_backing_store.o [37], vfs_syscalls.o [27], vfs_vnops.o [19],
    pmap_data.o [19], arm_vm_init.o [19], machine_routines.o [16], kpi_vfs.o [15], mac_base.o [12],
    kern_exit.o [10], ipc_kobject.o [9], caches.o [7], ...).
  - Strictly asserts 0 FP/SIMD, 0 UBSan, exact mod_init_size, exact defined-symbol match, and
    undefined-symbol delta <= {___ubsan_handle*} against each original .o (auto-skips on any mismatch).
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base
import build_gb6w81_p142a_clean as w81
import build_gb6w86_gpu_dcvs as w86

WORK_87 = pathlib.Path('/root/elden-r86-work/gb6-w87-0ubsan')
OBJ_OUT = WORK_87 / 'objs'
W81M_FL = base.WORK / 'pkg-gb6w81m-p4-core/link.filelist'
PURE_STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL'}

REMAINING_27 = [
    (135, 'zalloc.o'),
    (650, 'uipc_socket.o'),
    (198, 'vm_fault.o'),
    (806, 'OSKext.cpo'),
    (200, 'vm_kern.o'),
    (580, 'kern_descrip.o'),
    (191, 'vm_compressor_backing_store.o'),
    (380, 'vfs_syscalls.o'),
    (384, 'vfs_vnops.o'),
    (268, 'pmap_data.o'),
    (293, 'arm_vm_init.o'),
    (309, 'machine_routines.o'),
    (387, 'kpi_vfs.o'),
    (983, 'mac_base.o'),
    (585, 'kern_exit.o'),
    (77,  'ipc_kobject.o'),
    (283, 'caches.o'),
    (602, 'kern_newsysctl.o'),
    (612, 'kern_codesigning.o'),
    (216, 'iokit_rpc.o'),
    (605, 'kern_memorystatus_notify.o'),
    (8,   'kdp_udp.o'),
    (133, 'work_interval.o'),
    (797, 'OSMetaClass.cpo'),
    (126, 'thread_group.o'),
    (3,   'kdp.o'),
    (52,  'debug.o'),
]


def nm_syms(obj: pathlib.Path, flags: list[str]) -> set[str]:
    out = subprocess.check_output([base.LLVM_NM, *flags, str(obj)], text=True)
    return {ln.split()[-1] for ln in out.splitlines() if ln.strip()}


def build_pure_cmd(cmd: list[str], out_obj: pathlib.Path, rec_ov: pathlib.Path,
                   add_incs: list[str], extra_flags: list[str]) -> list[str]:
    new_ov = OBJ_OUT / f'{out_obj.stem}.overlay.json'
    shutil.copy2(rec_ov, new_ov)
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


def main():
    if WORK_87.exists():
        shutil.rmtree(WORK_87)
    OBJ_OUT.mkdir(parents=True)

    res = json.loads(w81.RES_PATH.read_text('utf-8'))
    cap = json.loads(w81.CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: int) -> str:
        md = cap[jid].get('directory', '')
        p = w81.RECORDS / md[len(w81.MAC_PREFIX):] if md.startswith(w81.MAC_PREFIX) else w81.DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else w81.DEV_BASE / 'osfmk/DEVELOPMENT')

    lse = ['-target-feature', '+lse', '-target-feature', '+crc']
    extra_incs = {'kpi_vfs.o': [str(w81.WT / 'patches/xnu')]}
    allow_lost = {'vm_fault.o': ('_vm_fault_resilient_media_inject_error',)}

    replacements: dict[str, pathlib.Path] = {}
    skipped: list[str] = []
    for jid, bn in REMAINING_27:
        stem = bn.rsplit('.', 1)[0]
        rec_ov = w81.REC_XNU / f'{stem}.overlay.json'
        ref_obj = w81.REC_XNU / bn
        if not rec_ov.is_file() or not ref_obj.is_file():
            skipped.append(f'{bn}(missing)')
            continue
        out_obj = OBJ_OUT / bn
        xfl = lse if bn.endswith('.o') else []
        cmd = build_pure_cmd(list(res[str(jid)]['command']), out_obj, rec_ov, extra_incs.get(bn, []), xfl)
        orig_set, new_set = set(res[str(jid)]['command']), set(cmd)
        for keep in ('PROC_REF_DEBUG', 'IMPORTANCE_TRACE', 'IOKITSTATS', 'CONFIG_IOTRACE'):
            if keep in orig_set:
                assert keep in new_set, f'{bn}: accidentally dropped ABI define {keep}!'
        r = subprocess.run(cmd, cwd=cwd_for(jid), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).decode('utf-8', 'replace')
            first = [l for l in err.splitlines() if 'error:' in l][:2]
            print(f'[SKIP] {bn:32s} compile rc={r.returncode}: {first}', flush=True)
            skipped.append(f'{bn}(rc={r.returncode})')
            continue
        try:
            w81.verify_obj(out_obj, ref_obj, allow_lost_prefix=allow_lost.get(bn, ()))
            # Extra strict check: defined global symbols MUST match ref_obj (no missing patch hook!)
            old_d = nm_syms(ref_obj, ['-g', '--defined-only'])
            new_d = nm_syms(out_obj, ['-g', '--defined-only'])
            extra_d = new_d - old_d
            lost_d = old_d - new_d
            ok_lost = all(any(x.startswith(p) for p in allow_lost.get(bn, ())) for x in lost_d)
            if extra_d or not ok_lost:
                raise AssertionError(f'sym drift +{sorted(extra_d)[:3]} -{sorted(lost_d)[:3]}')
            mi_new, mi_old = base.mod_init_sz(out_obj), base.mod_init_sz(ref_obj)
            if mi_new != mi_old:
                raise AssertionError(f'mod_init {mi_new} != {mi_old}')
        except Exception as e:
            print(f'[SKIP] {bn:32s} gate failed: {e}', flush=True)
            skipped.append(f'{bn}(gate)')
            continue
        replacements[bn] = out_obj
        print(f'[PURE PASS] {bn:32s} {out_obj.stat().st_size:7d} B', flush=True)

    print(f'[SUMMARY] replaced={len(replacements)}/{len(REMAINING_27)} skipped={skipped}', flush=True)
    assert len(replacements) >= 19, f'Too few objects replaced: {len(replacements)}'

    fl_in = [ln.strip() for ln in W81M_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_in) == 1010
    fl_out = [str(replacements[os.path.basename(s)]) if os.path.basename(s) in replacements else s for s in fl_in]

    new_pmic_ar = pathlib.Path('/root/elden-r86-work/gb6-w83-curve/pmic_ar/libEldenPmicClient.a')
    new_gpu_ar = pathlib.Path('/root/elden-r86-work/gb6-w86-gpu-dcvs/gpu_ar/libEldenGpu.a')
    assert new_pmic_ar.is_file() and new_gpu_ar.is_file()

    orig_lc = json.loads((base.GB6 / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    w86.link_and_package_w86(
        'gb6w87-0ubsan-pure', fl_out, orig_lc, new_pmic_ar, new_gpu_ar,
        stock_meta, avbtool, avb_key, prop_args, env,
        f'ABI-pure near-zero-UBSan on gb6w86-gpu-dcvs: replaced {len(replacements)}/27 remaining UBSan '
        'objects (keeps MACH_ASSERT=1, ZALLOC_ENABLE_LOGGING=1, all ABI macros uniform)'
    )


if __name__ == '__main__':
    main()
