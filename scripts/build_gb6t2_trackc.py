#!/usr/bin/env python3
"""Goal 14.2.2 Track C surgical kernel rebuild: gb6t2-trackc.

Rebuilds ONLY the two Track C kernel objects on top of pkg-gb6t1-1421 (1,010 XNU
objects + W83 libEldenPmicClient.a + W94 libEldenGpu.a + GB6_DIR libNativeLegacyDisplay.late.a):
  1. NativeAdrenoUserClient.o (G2-DPU-01: AbiParitySource.py params_flags bits 10..11
     elden-dpu-ubwc mode 0..2; bits 9 & 12 honestly reserved 0).
  2. NativeLegacyDisplay.late.o (G2-DPU-04: EldenDpuDirectScanout.h opt-in
     elden-dpu-flip-guard=0 VSync latch hazard guard + 6x15us IRQ settle spin).

All other 1,010 XNU objects, libEldenPmicClient.a, other libEldenGpu.a members,
and other libNativeLegacyDisplay.late.a members remain byte-identical.
Verifies: 0 FP/SIMD, 0 UBSan, exact defined/undefined symbol parity, mod_init=824,
prelink=30/30, AVB 1738713600/0/3, boot-args <= 1023 B, efcc=0, elden-dpu-panel-off=0.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys

WT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint')
RESEARCH = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research')
sys.path.insert(0, str(WT / 'scripts'))
import build_gb6w79c_w81b_w82b as base
import build_gb6w81_p142a_clean as w81
import build_gb6w86_gpu_dcvs as w86
import repack_gb6_metal_swap as rm

TAG = os.environ.get('ELDEN_TRACKC_TAG', 'gb6t2-trackc')
BASE_SPRINT_DIR = pathlib.Path(os.environ.get(
    'ELDEN_TRACKC_BASE_DIR',
    str(base.SPRINT_OUT / 'gb6t2-p153'),
))
BASE_MANIFEST = pathlib.Path(os.environ.get(
    'ELDEN_TRACKC_BASE_MANIFEST',
    str(BASE_SPRINT_DIR / 'manifest-gb6t2-p153.json'),
))

WORK = pathlib.Path(f'/root/elden-r86-work/{TAG}')
GB6_DIR = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci')
W94_DIR = pathlib.Path('/root/elden-r86-work/gb6-w94-gpu-hardening')
W83_DIR = w86.WORK_W83
PKG_1421_FL = pathlib.Path('/root/elden-r86-work/gb6-w103-22hot-noassert-j627/pkg-gb6t1-1421/link.filelist')
H18C = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h18c-fix')
LLVM_OBJCOPY = '/root/llvm-20/bin/llvm-objcopy'
LLVM_RANLIB = '/root/llvm-20/bin/llvm-ranlib'

MACRO_PREFIX_FLAGS = [
    '-DELDEN_DPU_DIRECT_SCANOUT=1',
]


def load_py_mod(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_lf(p: pathlib.Path) -> bytes:
    return p.read_bytes().replace(b'\r\n', b'\n')


def patch_vfs_overlay(ov: dict, repl: dict[str, str]) -> None:
    for r in ov.get('roots', []):
        nm = r.get('name', '')
        for k, v in repl.items():
            if nm.endswith('/' + k):
                r['external-contents'] = v


def strip_cc1(cmd: list[str]) -> list[str]:
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1
            continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in w86.STRIP_DEFS:
            i += 2
            continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1
            continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2
            continue
        out.append(a)
        i += 1
    if not pathlib.Path(out[0]).is_file():
        out[0] = base.CLANG
    return out


def verify_obj(label: str, old_obj: pathlib.Path, new_obj: pathlib.Path, require_sym_parity: bool = True):
    mi_old = base.mod_init_sz(old_obj)
    mi_new = base.mod_init_sz(new_obj)
    assert mi_old == mi_new, f'{label} mod_init mismatch: {mi_old} vs {mi_new}'
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(new_obj)], text=True)
    fp_hits = w86.FP_RE.findall(dis)
    assert not fp_hits, f'{label} FP/SIMD leak: {fp_hits[:5]}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, f'{label} UBSan leak!'
    if require_sym_parity:
        u_old, u_new = w86.nm_syms(old_obj, ['-u']), w86.nm_syms(new_obj, ['-u'])
        d_old, d_new = w86.nm_syms(old_obj, ['-g', '--defined-only']), w86.nm_syms(new_obj, ['-g', '--defined-only'])
        assert u_old == u_new, f'{label} undef diff: -{sorted(u_old-u_new)} +{sorted(u_new-u_old)}'
        assert d_old == d_new, f'{label} def diff: -{sorted(d_old-d_new)} +{sorted(d_new-d_old)}'
    print(f'[PASS] {label}: {old_obj.stat().st_size}->{new_obj.stat().st_size} B, mod_init={mi_new}, 0 FP/SIMD, 0 UBSan'
          + (', exact sym parity' if require_sym_parity else ''), flush=True)


def rebuild_userclient(cap: list, res: dict, old_uc_obj: pathlib.Path) -> pathlib.Path:
    abi_mod = load_py_mod('elden_gpu_abi', WT / 'drivers/EldenGpu/AbiParitySource.py')
    a740 = RESEARCH / 'Adreno740-a830'
    hdr_dir = WORK / 'gpu_hdrs'
    shutil.copytree(GB6_DIR / 'gpu_hdrs', hdr_dir)

    # Refresh only NativeAdrenoABI.h and NativeAdrenoUserClient.cpp from current AbiParitySource.py
    (hdr_dir / 'NativeAdrenoABI.h').write_bytes(abi_mod.derive('NativeAdrenoABI.h', read_lf(a740 / 'NativeAdrenoABI.h')))
    uc_cpp_bytes = abi_mod.derive('NativeAdrenoUserClient.cpp', read_lf(a740 / 'NativeAdrenoUserClient.cpp'))
    assert b'elden-dpu-ubwc' in uc_cpp_bytes and b'NativeAdrenoParamsDpuUbwcModeShift' in uc_cpp_bytes
    uc_cpp = hdr_dir / 'NativeAdrenoUserClient.cpp'
    uc_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + uc_cpp_bytes)

    ov = json.loads((GB6_DIR / 'gpu-runtime-compile-h33.overlay.json').read_text('utf-8'))
    for r in ov['roots']:
        if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
            r['external-contents'] = str(uc_cpp)
    ov_p = WORK / 'gpu-uc-trackc.overlay.json'
    ov_p.write_text(json.dumps(ov), encoding='utf-8')

    disp_idx = next(i for i, j in enumerate(cap) if j.get('file', '').endswith('/NativeLegacyDisplay.cpp'))
    cmd = strip_cc1(list(res[str(disp_idx)]['command']))
    cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_p)
    out_obj = WORK / 'NativeAdrenoUserClient_trackc.o'
    cmd[cmd.index('-o') + 1] = str(out_obj)
    for i, a in enumerate(cmd):
        if a.endswith('.cpp'):
            cmd[i] = str(uc_cpp)
            break
    ins = cmd.index('-cc1') + 1
    cmd = cmd[:ins] + [
        '-I', str(hdr_dir),
        '-I', str(WT / 'drivers/EldenGpu'),
        '-I', str(WT / 'drivers/EldenGpu/upstream'),
        '-I', str(a740),
        '-I', str(RESEARCH / 'ArmSmmu4K-night'),
        '-I', str(RESEARCH / 'AdrenoPM4-night'),
        '-I', str(RESEARCH / 'AdrenoFirmware-a830'),
        '-I', str(RESEARCH / 'GopFramebuffer-official'),
        '-I', str(RESEARCH / 'UniXNU-sm8750-common-pagani/kits/Sm8750Platform'),
        '-I', str(WT / 'soc/sm8750/include'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/bsd',
        '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/libkern',
        '-idirafter', '/root/xnu-tree/bsd',
        '-idirafter', '/root/xnu-tree/iokit',
        '-idirafter', '/root/xnu-tree/libkern',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + cmd[ins:]
    cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue')
    if not cwd.is_dir():
        cwd = WORK
    r = subprocess.run(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK / 'compile-uc.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'NativeAdrenoUserClient compile failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2500:]}')
    assert b'elden-dpu-ubwc' in out_obj.read_bytes()
    verify_obj('NativeAdrenoUserClient.o', old_uc_obj, out_obj, require_sym_parity=True)
    return out_obj


def rebuild_display(cap: list, res: dict, old_disp_obj: pathlib.Path) -> pathlib.Path:
    disp_idx = next(i for i, j in enumerate(cap) if j.get('file', '').endswith('/NativeLegacyDisplay.cpp'))
    disp_cpp = WORK / 'NativeLegacyDisplay.cpp'
    shutil.copy2(GB6_DIR / 'NativeLegacyDisplay.cpp', disp_cpp)

    dcmd = strip_cc1(list(res[str(disp_idx)]['command']))
    dov = json.loads((GB6_DIR / 'disp-h32.overlay.json').read_text('utf-8'))
    main_abi = WT / 'profiles/v91/native-build/extra/c03770f68027/OriginalLegacyFramebufferABI.h'
    patch_vfs_overlay(dov, {
        'NativeLegacyDisplay.cpp': str(disp_cpp),
        'OriginalLegacyFramebufferABI.h': str(main_abi),
        'EldenDpuSmmu.h': str(WT / 'profiles/v104-display-cache/sources/EldenDpuSmmu.h'),
        'EldenDpuDirectScanout.h': str(WT / 'profiles/v104-display-cache/sources/EldenDpuDirectScanout.h'),
        'NativeLatchSchedule.h': str(WT / 'profiles/v104-display-cache/sources/NativeLatchSchedule.h'),
    })
    dov_p = WORK / 'disp-trackc.overlay.json'
    dov_p.write_text(json.dumps(dov), encoding='utf-8')
    dcmd[dcmd.index('-ivfsoverlay') + 1] = str(dov_p)
    raw_disp = WORK / 'NativeLegacyDisplay.raw.o'
    dcmd[dcmd.index('-o') + 1] = str(raw_disp)
    # Match build_and_package_stage7_fullstack_h35_gb6_sprint.py MACRO_PREFIX_FLAGS from wave42s1
    ins_d = dcmd.index('-cc1') + 1
    dcmd = dcmd[:ins_d] + [
        '-I', str(WT / 'profiles/v91/native-build/extra/c03770f68027'),
        '-I', str(WT / 'profiles/v104-display-cache/sources'),
        '-I', str(WT / 'profiles/v95-fbwc-pairs/sources'),
        '-I', str(WT / 'drivers/EldenDisplay'),
        '-I', str(WT / 'drivers/EldenFramebuffer'),
        '-I', str(WT / 'drivers/EldenGpu'),
        '-I', str(WT / 'scripts/driver-patches'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/units-failed-mdarwin2/working/EldenDisplayGlue',
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/bsd',
        '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/libkern',
        '-idirafter', '/root/xnu-tree/bsd',
        '-idirafter', '/root/xnu-tree/iokit',
        '-idirafter', '/root/xnu-tree/libkern',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + dcmd[ins_d:]
    # Also append fallback AGY_WT include paths AFTER WT so WT headers always win
    agy_wt = pathlib.Path('/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden')
    if agy_wt.is_dir():
        extra_i = []
        for rel in ('profiles/v104-display-cache/sources', 'profiles/v95-fbwc-pairs/sources',
                    'drivers/EldenDisplay', 'drivers/EldenFramebuffer', 'drivers/EldenGpu', 'scripts/driver-patches'):
            p = agy_wt / rel
            if p.is_dir():
                extra_i += ['-I', str(p)]
        dcmd = dcmd[:ins_d + 20] + extra_i + dcmd[ins_d + 20:]
    r = subprocess.run(dcmd, cwd=str(WORK), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK / 'compile-disp.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'NativeLegacyDisplay compile failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2500:]}')

    late_disp = WORK / 'NativeLegacyDisplay.late.o'
    base.run([
        LLVM_OBJCOPY,
        '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp',
        str(raw_disp), str(late_disp),
    ], 'disp-late-trackc', cwd=WORK)
    assert base.mod_init_sz(late_disp) == 0
    disp_b = late_disp.read_bytes()
    assert b'elden-dpu-flip-guard' in disp_b, 'G2-DPU-04 elden-dpu-flip-guard missing!'
    assert b'ELDEN_DPU_UBWC' in disp_b, 'ELDEN_DPU_UBWC missing!'
    verify_obj('NativeLegacyDisplay.late.o', old_disp_obj, late_disp, require_sym_parity=True)
    return late_disp


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    cap = json.loads(w86.NATIVE_CAP.read_text('utf-8'))['jobs']
    res = json.loads(w86.NATIVE_RES.read_text('utf-8'))

    # 1. Extract & update libEldenGpu.a from W94_DIR
    gpu_dir = WORK / 'gpu_ar'
    gpu_dir.mkdir()
    subprocess.run([base.LLVM_AR, 'x', str(W94_DIR / 'gpu_ar/libEldenGpu.a')], cwd=str(gpu_dir), check=True)
    old_uc = WORK / 'NativeAdrenoUserClient_old.o'
    shutil.copy2(gpu_dir / 'NativeAdrenoUserClient.o', old_uc)
    new_uc = rebuild_userclient(cap, res, old_uc)
    shutil.copy2(new_uc, gpu_dir / 'NativeAdrenoUserClient.o')
    gpu_members = sorted(p.name for p in gpu_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_gpu_ar = gpu_dir / 'libEldenGpu.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(new_gpu_ar), *gpu_members], cwd=str(gpu_dir), check=True)
    print(f'[PASS] libEldenGpu.a rebuilt ({len(gpu_members)} members)', flush=True)

    # 2. Extract & update libNativeLegacyDisplay.late.a from GB6_DIR
    disp_dir = WORK / 'disp_ar'
    disp_dir.mkdir()
    subprocess.run([base.LLVM_AR, 'x', str(GB6_DIR / 'libNativeLegacyDisplay.late.a')], cwd=str(disp_dir), check=True)
    old_disp = WORK / 'NativeLegacyDisplay_old.late.o'
    shutil.copy2(disp_dir / 'NativeLegacyDisplay.late.o', old_disp)
    new_disp = rebuild_display(cap, res, old_disp)
    shutil.copy2(new_disp, disp_dir / 'NativeLegacyDisplay.late.o')
    disp_members = sorted(p.name for p in disp_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_disp_ar = disp_dir / 'libNativeLegacyDisplay.late.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(new_disp_ar), *disp_members], cwd=str(disp_dir), check=True)
    print(f'[PASS] libNativeLegacyDisplay.late.a rebuilt ({len(disp_members)} members)', flush=True)

    # 3. Relink native.macho with pkg-gb6t1-1421's exact 1010 XNU objects + W83 PMIC + new GPU + new Display
    native_macho = WORK / 'native.macho'
    orig_lc = json.loads((GB6_DIR / 'link_cmd.json').read_text('utf-8'))
    rec_arch_map = {
        'libArmCpu.a': base.REC / 'archives/armcpu_ar/libArmCpu.a',
        'libRamBlock.a': base.REC / 'archives/ram_ar/libRamBlock.a',
        'libEldenAdspRuntime.a': base.REC / 'archives/adsp_ar/libEldenAdspRuntime.a',
        'libEldenPmicTransport.a': base.REC / 'archives/pmic_tr_ar/libEldenPmicTransport.a',
        'TransactionGate.o': base.REC / 'archives/TransactionGate.o',
        'libEldenRtc.a': base.REC / 'archives/rtc_ar/libEldenRtc.a',
        'libEldenPen.a': base.REC / 'archives/pen_ar/libEldenPen.a',
        'libEldenMotion.a': pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37-110g/motion_ar/libEldenMotion.a'),
        'libEldenPmicClient.a': W83_DIR / 'pmic_ar/libEldenPmicClient.a',
        'libEldenGpu.a': new_gpu_ar,
        'libNativeLegacyDisplay.late.a': new_disp_ar,
    }
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    new_lc = []
    skip = False
    for a in orig_lc:
        if skip:
            skip = False
            continue
        if a == '-o':
            new_lc += ['-o', str(native_macho)]
            skip = True
        elif a == '-filelist':
            new_lc += ['-filelist', str(PKG_1421_FL)]
            skip = True
        else:
            is_fl = a.startswith('-Wl,-force_load,')
            p_str = a[len('-Wl,-force_load,'):] if is_fl else a
            bn = os.path.basename(p_str)
            if bn in rec_arch_map:
                new_lc.append(f'-Wl,-force_load,{rec_arch_map[bn]}' if is_fl else str(rec_arch_map[bn]))
            else:
                new_lc.append(a)
    base.run(new_lc, f'relink-{TAG}', cwd=WORK, env=env)
    assert base.mod_init_sz(native_macho) == 824
    nm_out = subprocess.check_output([base.LLVM_NM, str(native_macho)], text=True)
    assert '_native_kobj_map_grant' in nm_out and '_native_adreno_connect_granted' in nm_out
    print('[PASS] native.macho relinked (mod_init=824, kobj_grant present)', flush=True)

    # 4. Prelink 30/30 + Entry
    k_macho = WORK / 'kernel.macho'
    k_json = WORK / 'kernel.json'
    orig_meta = json.loads((base.STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((base.AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [sys.executable, str(base.PRELINK_TOOL / 'emit_prelink.py'),
           '--kernel', str(native_macho), '--prelinked', str(base.ORIG_KC),
           '--slide=' + str(orig_meta['slide']), '--output', str(k_macho)]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
        pre += ['--early-security-init', n]
    base.run(pre, f'prelink-{TAG}', cwd=WORK, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert base.verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print('[PASS] Prelink 30/30 original executables SHA verified', flush=True)

    entry_dir = WORK / 'entry'
    base.run([sys.executable, str(base.AGY_WT / 'tools/prepare_v91_entry.py'),
              '--kernel', str(k_macho), '--plan', str(k_json),
              '--output', str(entry_dir), '--clang', base.CLANG], f'entry-{TAG}', cwd=WORK, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # 5. Repack & AVB-sign using base manifest's exact NativeAdrenoMetalV2 bundle
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    base_man = json.loads(BASE_MANIFEST.read_text('utf-8'))
    out_dir = base.SPRINT_OUT / TAG
    out_dir.mkdir(parents=True, exist_ok=True)
    out_imgs = []
    for rec in base_man['images']:
        is_bench = '120hz-pixreg-bench' in rec['file']
        src_img = BASE_SPRINT_DIR / rec['file']
        hdr, pfx, base_fat = rm.extract_boot_parts(src_img)
        files = rm.read_all(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml_tmpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                           files['EFI/UniXNU/unixnu.toml'].decode('utf-8'), count=1)
        m = re.search(r'args\s*=\s*"([^"]+)"', toml_tmpl)
        assert m
        new_args_tmpl = m.group(1)
        toks = new_args_tmpl.split()
        tok_keys = {t.split('=', 1)[0] for t in toks}
        # Reject any non-zero efcc/panel-off/mmcx-off, and materialize explicit =0 if slimmed base omitted them.
        assert 'efcc=1' not in toks and 'elden-dpu-panel-off=1' not in toks and 'elden-dpu-panel-off=2' not in toks
        assert 'elden-mmcx-off=1' not in toks
        if 'efcc' not in tok_keys:
            toks.append('efcc=0')
        if 'elden-dpu-panel-off' not in tok_keys:
            toks.append('elden-dpu-panel-off=0')
        new_args_tmpl = ' '.join(toks)
        toml_tmpl = re.sub(r'args\s*=\s*"[^"]+"', f'args = "{new_args_tmpl}"', toml_tmpl, count=1)
        assert 'elden-audio=0' in toks and 'egds=2' in toks
        assert 'efcc=0' in toks and 'elden-dpu-panel-off=0' in toks
        ident = (
            ek_b + toml_tmpl.encode('utf-8')
            + files['EFI/UniXNU/Payloads/kernel.macho.adt']
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.trustcache']).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon']).digest()
            + hashlib.sha256(pfx).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/data.packed']).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        final_args = new_args_tmpl.replace('@SESSION@', sess)
        assert len(final_args.encode('utf-8')) <= 1023
        files['EFI/UniXNU/unixnu.toml'] = toml_tmpl.replace('@SESSION@', sess).encode('utf-8')
        fat_img = rm.build_fat16_84m(files)
        fr = rm.fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288
        gz = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(gz))
        suffix = '120hz-pixreg-bench' if is_bench else '165hz-full'
        out_p = out_dir / f'boot-signed-{TAG}-{suffix}.img'
        out_p.write_bytes(bytes(nhdr) + gz + bytes(-len(gz) % 4096))
        base.run([*avbtool, 'add_hash_footer', '--image', str(out_p), '--partition_size', '100663296',
                  '--partition_name', 'boot', '--key', str(avb_key), '--algorithm', 'SHA256_RSA4096',
                  '--rollback_index', '1738713600', '--rollback_index_location', '0',
                  '--salt', stock_meta['hashes']['boot'][1].hex(), *prop_args], f'avb-{out_p.stem}')
        chk = rm.check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        sha = hashlib.sha256(out_p.read_bytes()).hexdigest()
        out_imgs.append({
            'file': out_p.name, 'session': sess, 'sha256': sha,
            'metal_cdhash': rec['metal_cdhash'],
            'args_len': len(final_args.encode('utf-8')), 'fat_free_bytes': free_b,
            'args': final_args, 'avb_rollback_index': 1738713600,
        })
        print(f'[PASS] {out_p.name}: session={sess} sha256={sha[:16]}... args={len(final_args)}B free={free_b}B', flush=True)

    (out_dir / f'manifest-{TAG}.json').write_text(json.dumps({
        'wave': TAG,
        'base': f'{BASE_SPRINT_DIR.name} ({base_man.get("metal_stage", "")})',
        'metal_cdhash': base_man.get('metal_cdhash', ''),
        'changes': [
            'G2-DPU-01: NativeAdrenoUserClient.o params_flags bits 10..11 elden-dpu-ubwc mode (bits 9 & 12 reserved 0)',
            'G2-DPU-04: NativeLegacyDisplay.late.o EldenDpuDirectScanout.h flip-guard (default off elden-dpu-flip-guard=0) + 6x15us IRQ settle spin',
        ],
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': out_imgs,
    }, indent=2) + '\n', encoding='utf-8')
    print(f'[ALL PASS] {TAG}', flush=True)


if __name__ == '__main__':
    main()
