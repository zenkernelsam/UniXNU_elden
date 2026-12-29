#!/usr/bin/env python3
"""Surgical single-variable A830 UCHE_CACHE_WAYS (0x00e04=0x00080000u) builder: gb6w88-uche-ways.

Cross-checked against SM8750 KGSL A830HwInit.h (research/onepluspad-2pro-macos/.../A830HwInit.h:97):
  - UCHE_CACHE_WAYS (0x00e04) is saved/restored in NativeAdrenoA830Pwrup[] across IFPC,
    yet was omitted from NativeAdrenoA830Noncontext[] (derived from Linux 65ba8f34 where it is absent).
  - Strictly on top of gb6w86-gpu-dcvs (keeps EldenGpuRuntime_w86.o, all XNU objects, Metal bundle,
    and all other libEldenGpu.a members identical).
  - ONLY recompiles NativeAdrenoA830HwInit.o with one added write:
      write(A830_UCHE_CACHE_WAYS, 0x00080000u) right after the Noncontext loop (aperture 0,
      before restoreList() snapshots Pwrup[]).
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
import build_gb6w86_gpu_dcvs as w86

WT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint')
GB6_DIR = base.GB6
WORK_W86 = pathlib.Path('/root/elden-r86-work/gb6-w86-gpu-dcvs')
WORK_W88 = pathlib.Path('/root/elden-r86-work/gb6-w88-uche-ways')
W81M_FL = base.WORK / 'pkg-gb6w81m-p4-core/link.filelist'
FP_RE = re.compile(r'^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)', re.M)
STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL'}


def compile_hwinit_w88(old_hwinit_obj: pathlib.Path) -> pathlib.Path:
    WORK_W88.mkdir(parents=True, exist_ok=True)
    src_in = GB6_DIR / 'NativeAdrenoA830HwInit.cpp'
    src_out = WORK_W88 / 'NativeAdrenoA830HwInit_w88.cpp'
    s = src_in.read_text('utf-8')
    old = (
        '    if(!aperture(0) || !write(A830_RBBM_INTERFACE_HANG_INT_CNTL,0x40cfffff) ||\n'
        '       !write(A830_RBBM_SLICE_INTERFACE_HANG_INT_CNTL,1u<<30) ||'
    )
    new = (
        '    if(!aperture(0) || !write(A830_UCHE_CACHE_WAYS,0x00080000u) ||\n'
        '       !write(A830_RBBM_INTERFACE_HANG_INT_CNTL,0x40cfffff) ||\n'
        '       !write(A830_RBBM_SLICE_INTERFACE_HANG_INT_CNTL,1u<<30) ||'
    )
    assert s.count(old) == 1, f'expected 1 match in NativeAdrenoA830HwInit.cpp, got {s.count(old)}'
    src_out.write_text(s.replace(old, new, 1), encoding='utf-8')

    # Build overlay from gpu-hwinit-compile-h33.overlay.json
    ov_src = GB6_DIR / 'gpu-hwinit-compile-h33.overlay.json'
    ov_dst = WORK_W88 / 'gpu-hwinit-w88.overlay.json'
    ov = json.loads(ov_src.read_text('utf-8'))
    for r in ov['roots']:
        if r['external-contents'].endswith('/NativeAdrenoA830HwInit.cpp') or r['name'].endswith('/NativeAdrenoA830HwInit.cpp'):
            r['external-contents'] = str(src_out)
    ov_dst.write_text(json.dumps(ov), encoding='utf-8')

    cap = json.loads(w86.NATIVE_CAP.read_text('utf-8'))['jobs']
    res = json.loads(w86.NATIVE_RES.read_text('utf-8'))
    disp_idx = next(i for i, j in enumerate(cap) if j.get('file', '').endswith('/NativeLegacyDisplay.cpp'))
    cmd = list(res[str(disp_idx)]['command'])
    if not pathlib.Path(cmd[0]).is_file():
        cmd[0] = base.CLANG

    out_obj = WORK_W88 / 'NativeAdrenoA830HwInit_w88.o'
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1
            continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in STRIP_DEFS:
            i += 2
            continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            out += ['-ivfsoverlay', str(ov_dst)]
            i += 2
            continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1
            continue
        if a == '-o' and i + 1 < len(cmd):
            out += ['-o', str(out_obj)]
            i += 2
            continue
        if a.endswith('.cpp'):
            out.append(str(src_out))
            i += 1
            continue
        out.append(a)
        i += 1

    ins = out.index('-cc1') + 1
    out = (
        out[:ins]
        + [
            '-I', str(GB6_DIR / 'gpu_hdrs'),
            '-I', str(WT / 'drivers/EldenGpu'),
            '-I', str(WT / 'drivers/EldenGpu/upstream'),
            '-I', str(w86.RESEARCH / 'AdrenoPM4-night'),
            '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        ]
        + out[ins:]
        + ['-target-feature', '-neon', '-target-feature', '-fp-armv8']
    )
    cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT')
    assert cwd.is_dir(), f'Missing compile directory: {cwd}'
    r = subprocess.run(out, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK_W88 / 'compile-hwinit-w88.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'NativeAdrenoA830HwInit_w88.o failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2500:]}')

    mi_new = base.mod_init_sz(out_obj)
    mi_old = base.mod_init_sz(old_hwinit_obj)
    assert mi_new == mi_old, f'mod_init mismatch: {mi_new} vs {mi_old}'
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    hits = FP_RE.findall(dis)
    assert not hits, f'FP/SIMD leak: {hits[:5]}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, 'UBSan leak!'
    assert '#0xe04' in dis, 'Missing 0xe04 (A830_UCHE_CACHE_WAYS) write in disassembly!'
    assert '#0x8, lsl #16' in dis or '0x80000' in dis, 'Missing 0x00080000 immediate in disassembly!'
    assert w86.nm_syms(old_hwinit_obj, ['-u']) == w86.nm_syms(out_obj, ['-u']), 'Undefined sym mismatch!'
    assert w86.nm_syms(old_hwinit_obj, ['-g', '--defined-only']) == w86.nm_syms(out_obj, ['-g', '--defined-only']), 'Defined sym mismatch!'
    print(f'[PASS] NativeAdrenoA830HwInit_w88.o: {out_obj.stat().st_size} B, mod_init={mi_new}, 0 FP/SIMD, 0 UBSan, 0xe04=0x00080000 verified, exact sym parity', flush=True)
    return out_obj


def main():
    old_hwinit_obj = GB6_DIR / 'gpu_ar/NativeAdrenoA830HwInit.o'
    new_hwinit_obj = compile_hwinit_w88(old_hwinit_obj)

    w88_gpu_ar = WORK_W88 / 'gpu_ar'
    if w88_gpu_ar.exists():
        shutil.rmtree(w88_gpu_ar)
    w88_gpu_ar.mkdir(parents=True, exist_ok=True)
    subprocess.run([base.LLVM_AR, 'x', str(WORK_W86 / 'gpu_ar/libEldenGpu.a')], cwd=str(w88_gpu_ar), check=True)
    shutil.copy2(new_hwinit_obj, w88_gpu_ar / 'NativeAdrenoA830HwInit.o')
    members = sorted(p.name for p in w88_gpu_ar.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    lib_gpu = w88_gpu_ar / 'libEldenGpu.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(lib_gpu), *members], cwd=str(w88_gpu_ar), check=True)
    print(f'[PASS] libEldenGpu.a rebuilt ({len(members)} members, UCHE_CACHE_WAYS=0x00080000)', flush=True)

    fl_objs = [ln.strip() for ln in W81M_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010, f'Expected 1010 objs, got {len(fl_objs)}'
    new_pmic_ar = pathlib.Path('/root/elden-r86-work/gb6-w83-curve/pmic_ar/libEldenPmicClient.a')
    orig_lc = json.loads((GB6_DIR / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    old_w86_work = w86.WORK_W86
    w86.WORK_W86 = WORK_W88
    try:
        w86.link_and_package_w86(
            'gb6w88-uche-ways', fl_objs, orig_lc, new_pmic_ar, lib_gpu,
            stock_meta, avbtool, avb_key, prop_args, env,
            'Single-variable on gb6w86-gpu-dcvs: add KGSL SM8750 A830_UCHE_CACHE_WAYS (0x00e04) = 0x00080000u before Pwrup snapshot',
        )
    finally:
        w86.WORK_W86 = old_w86_work


if __name__ == '__main__':
    main()
