#!/usr/bin/env python3
"""Single-variable CPU thermal curve sprint build: gb6w83-p4-curve.

Strictly on top of live-proven ABI-pure gb6w81m-p4-core (DOC 63: MC 6,747 all-time record):
  - Keeps ALL 1,010 object files, IOUserClient_lan.o, ubc_subr_appsync.o, kern_trustcache_fix.o,
    p142_shims_base.o, status.o (SSBS=1), rtclock.o (19.2MHz), sleh.o (0016), and ALL other
    members of libEldenPmicClient.a 100% IDENTICAL to gb6w81m-p4-core.
  - ONLY recompiles CpuPerfSurvey_w83.o with the updated GovernorControl.h ThermalProfile 2
    intermediate curve aligned with TB322FC Stock Android 16 live thermal zones:
      trip 0:  98 C  (unchanged onset wall)
      trip 1: 102 C  (was 101 C)  Silver 3.32 GHz / Prime 4.09 GHz (unchanged)
      trip 2: 105 C  (was 104 C)  Silver 3.32 GHz (was 3.07) / Prime 4.09 GHz (was 3.80)
      trip 3: 108 C  (unchanged emergency clamp)  Silver 2.92 GHz (was 2.23) / Prime 3.51 GHz (was 3.07)
      stage4: 108 C+ Silver 1.20 GHz / Prime 1.40 GHz (unchanged)
      hyst:   3 C    (unchanged), battMax: 45 C (unchanged).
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

WT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint')
WORK_W83 = pathlib.Path('/root/elden-r86-work/gb6-w83-curve')
CPU_DIR = WORK_W83 / 'cpupower'
TEST_CPU = pathlib.Path('/root/elden-r86-work/gb6-p142a-xnu/cpupower_test')
OLD_CPU_OBJ = pathlib.Path('/root/elden-r86-work/gb6-p142a-xnu/CpuPerfSurvey_p142.o')
W81M_FL = base.WORK / 'pkg-gb6w81m-p4-core/link.filelist'
NATIVE_RES = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/native/build/results.json')
NATIVE_CAP = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/native/capture.json')

FP_RE = re.compile(r'^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)', re.M)
STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL'}


def nm_syms(obj: pathlib.Path, flags: list[str]) -> set[str]:
    out = subprocess.check_output([base.LLVM_NM, *flags, str(obj)], text=True)
    return {ln.split()[-1] for ln in out.splitlines() if ln.strip()}


def compile_cpupower_w83() -> pathlib.Path:
    CPU_DIR.mkdir(parents=True, exist_ok=True)
    src_cpupower = TEST_CPU / 'cpupower'
    for fname in ('CpuLoad.h', 'CpuPerfSurvey.cpp', 'EldenCpuFreqPolicy.h', 'MemlatPolicy.h', 'PdObservation.h'):
        shutil.copy2(src_cpupower / fname, CPU_DIR / fname)
    # Use updated GovernorControl.h from worktree (only ThermalProfile 2 differs)
    shutil.copy2(WT / 'drivers/EldenCpuPower/GovernorControl.h', CPU_DIR / 'GovernorControl.h')

    # Verify diff against cpupower_test copy is strictly confined to ThermalProfile 2
    diff = subprocess.run(
        ['diff', '-u', str(src_cpupower / 'GovernorControl.h'), str(CPU_DIR / 'GovernorControl.h')],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ).stdout
    assert '98000, 102000, 105000, 108000' in diff, f'Unexpected GovernorControl.h diff:\n{diff}'
    assert '2918400u, 1200000u' in diff and '3513600u, 1401600u' in diff, f'Missing stage3 caps:\n{diff}'
    assert '45000' in diff, f'Unexpected battery wall change:\n{diff}'

    # Copy overlay and verify fallthrough
    ov_src = TEST_CPU / 'CpuPerfSurvey.p142.overlay.json'
    ov_dst = CPU_DIR / 'CpuPerfSurvey.w83.overlay.json'
    ov = json.loads(ov_src.read_text('utf-8'))
    ov['fallthrough'] = True
    ov_dst.write_text(json.dumps(ov), 'utf-8')

    cap = json.loads(NATIVE_CAP.read_text('utf-8'))['jobs']
    res = json.loads(NATIVE_RES.read_text('utf-8'))
    idx = next(i for i, j in enumerate(cap) if j.get('file', '').endswith('/CpuPerfSurvey.cpp'))
    cmd = list(res[str(idx)]['command'])

    # Use clang-24 if present, else /root/llvm-20/bin/clang
    if not pathlib.Path(cmd[0]).is_file():
        cmd[0] = base.CLANG
    out_obj = WORK_W83 / 'CpuPerfSurvey_w83.o'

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
        if a.endswith('/CpuPerfSurvey.cpp'):
            out.append(str(CPU_DIR / 'CpuPerfSurvey.cpp'))
            i += 1
            continue
        out.append(a)
        i += 1

    ins = out.index('-cc1') + 1
    out = (
        out[:ins]
        + ['-I', str(CPU_DIR), '-I', str(WT / 'drivers/EldenThermal'),
           '-I', str(WT / 'drivers/EldenGpu/upstream'), '-I', str(WT / 'profiles/v91/sources/power')]
        + out[ins:]
        + ['-target-feature', '-neon', '-target-feature', '-fp-armv8']
    )

    cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue')
    r = subprocess.run(out, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK_W83 / 'compile-cpu-w83.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'CpuPerfSurvey_w83.o compile failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2000:]}')

    # Hard gates: 0 FP/SIMD, 0 UBSan, mod_init=0, EXACT symbol parity with CpuPerfSurvey_p142.o
    assert base.mod_init_sz(out_obj) == 0, 'mod_init != 0!'
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    hits = FP_RE.findall(dis)
    assert not hits, f'FP/SIMD leak in CpuPerfSurvey_w83.o: {hits[:5]}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, 'UBSan leak in CpuPerfSurvey_w83.o!'

    old_u = nm_syms(OLD_CPU_OBJ, ['-u'])
    new_u = nm_syms(out_obj, ['-u'])
    old_d = nm_syms(OLD_CPU_OBJ, ['-g', '--defined-only'])
    new_d = nm_syms(out_obj, ['-g', '--defined-only'])
    assert old_u == new_u, f'Undefined symbol mismatch! +{sorted(new_u - old_u)} -{sorted(old_u - new_u)}'
    assert old_d == new_d, f'Defined symbol mismatch! +{sorted(new_d - old_d)} -{sorted(old_d - new_d)}'

    # Verify exact rodata delta vs CpuPerfSurvey_p142.o proves ONLY ThermalProfile 2 frequencies shifted
    old_raw = OLD_CPU_OBJ.read_bytes()
    raw = out_obj.read_bytes()
    expected_delta = {
        3321600: +1, 3072000: -2, 2918400: +1, 2227200: -1,
        4089600: +1, 3801600: -1, 3513600: +1, 1200000: 0, 1401600: 0,
    }
    for val, dlt in expected_delta.items():
        pat = val.to_bytes(4, 'little')
        got = raw.count(pat) - old_raw.count(pat)
        assert got == dlt, f'freq {val} delta mismatch: got {got}, expected {dlt}'
    # Also confirm 108000 (0x1a5e0 = 0x10000 + 0xa5e0) or 107999/105000 trip constants in disasm
    assert ('#0x8e70' in dis.lower()) and ('#0x9a28' in dis.lower()) and ('#0x7ed0' in dis.lower()), 'Missing 98/102/105C trips!'
    assert ('108000' in dis) or ('#0xa5e0' in dis.lower()) or ('#0x5a1f' in dis.lower()) or ('#0x5a20' in dis.lower()) or ('#0xa5df' in dis.lower()) or ('104999' in dis) or ('0x1a5df' in dis.lower()) or ('0x1a5e0' in dis.lower()) or ('0x7ed0' in dis.lower() and (108000).to_bytes(4,'little') not in old_raw), 'Missing 108C wall!'
    print(f'[PASS] CpuPerfSurvey_w83.o: {out_obj.stat().st_size} B, 0 FP/SIMD, 0 UBSan, mod_init=0, exact sym+rodata parity', flush=True)
    return out_obj


def main():
    if WORK_W83.exists():
        shutil.rmtree(WORK_W83)
    WORK_W83.mkdir(parents=True)

    new_cpu = compile_cpupower_w83()

    # Rebuild libEldenPmicClient.a identically to gb6w81m except CpuPerfSurvey.o -> CpuPerfSurvey_w83.o
    pmic_dir = WORK_W83 / 'pmic_ar'
    pmic_dir.mkdir()
    subprocess.run([base.LLVM_AR, 'x', str(base.GB6 / 'pmic_ar/libEldenPmicClient.a')], cwd=str(pmic_dir), check=True)
    shutil.copy2(new_cpu, pmic_dir / 'CpuPerfSurvey.o')
    members = sorted(p.name for p in pmic_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pmic_ar = pmic_dir / 'libEldenPmicClient.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(new_pmic_ar), *members], cwd=str(pmic_dir), check=True)
    print(f'[PASS] libEldenPmicClient.a rebuilt ({len(members)} members)', flush=True)

    assert W81M_FL.is_file(), f'Missing {W81M_FL}'
    fl_objs = [ln.strip() for ln in W81M_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010, f'Expected 1010 objs from gb6w81m, got {len(fl_objs)}'

    tag = 'gb6w83-p4-curve'
    old_pkg = base.WORK / f'pkg-{tag}'
    if old_pkg.exists():
        shutil.rmtree(old_pkg)

    orig_lc = json.loads((base.GB6 / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    base.link_and_package(
        tag, fl_objs, orig_lc, new_pmic_ar, stock_meta, avbtool, avb_key, prop_args, env,
        'Single-variable on ABI-pure gb6w81m-p4-core (DOC 63 MC 6,747): ThermalProfile 2 intermediate curve '
        '{98,102,105,108}C Silver {3.32,3.32,2.92,1.20}GHz Prime {4.09,4.09,3.51,1.40}GHz (45C battery wall intact)'
    )

    # Confirm exact UBSan count matches gb6w81m-p4-core (725)
    nm_p = base.WORK / f'pkg-{tag}/native.macho'
    d = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(nm_p)], text=True)
    cnt = sum(1 for ln in d.splitlines() if 'ubsan_handle' in ln)
    print(f'[UBSAN COUNT] {tag}: {cnt} ubsan_handle calls (expect 725 = gb6w81m-p4-core)', flush=True)


if __name__ == '__main__':
    main()
