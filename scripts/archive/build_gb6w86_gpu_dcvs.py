#!/usr/bin/env python3
"""Surgical single-variable GPU DCVS visibility + submit-wake + Android-95C-spec builder: gb6w86-gpu-dcvs.

Strictly on top of live-proven gb6w83-p4-curve (DOC 66 MC 6,752 record, 4x 21/21 PIXREG PASS):
  - Keeps ALL 1,010 XNU objects, libEldenPmicClient.a (CpuPerfSurvey_w83.o), gb6w27 Metal bundle
    (2f88694e88a54ba30dd282834d31505459c19aff), and ALL other libEldenGpu.a members 100% IDENTICAL.
  - ONLY recompiles EldenGpuRuntime_w86.o inside libEldenGpu.a with:
      1. Expanded DCVS telemetry: logs votes 1..120 with mc=<gpuC>, r3b=<r3bCap>, qms=<quietMs>.
      2. Opt-in boot-arg `egdw=1` (default 0): wake DCVS worker on GPU submit after >=80ms idle
         (rate-limited >=100ms), and allow earlyWake to target topOpp when busy (clamped by thermalCap).
      3. Opt-in boot-arg `egds=1` (default 0): when gpuMc is valid, let Stock Android TB322FC tj_cfg
         dcvsR3bState (95.0 C soft ladder / 100.0 C hard exit -> OPP 1 / 105.0 C halt) govern GPU OPP
         instead of the redundant extra-early 88/92/96 C clamp. Fail-safe to 88/92/96 C if gpuMc invalid.
  - Keeps 45.0 C battery wall, CPU 98/108 C walls, efcc=0, elden-audio=0, and all safety gates intact.
"""
import hashlib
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
RESEARCH = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research')
GB6_DIR = base.GB6
WORK_W83 = pathlib.Path('/root/elden-r86-work/gb6-w83-curve')
WORK_W86 = pathlib.Path('/root/elden-r86-work/gb6-w86-gpu-dcvs')
W81M_FL = base.WORK / 'pkg-gb6w81m-p4-core/link.filelist'
NATIVE_RES = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/native/build/results.json')
NATIVE_CAP = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/native/capture.json')

FP_RE = re.compile(r'^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)', re.M)
STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL'}


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    n = txt.count(old)
    assert n == 1, f'[{label}] expected 1 match, got {n}'
    print(f'[PATCH] {label}', flush=True)
    return txt.replace(old, new, 1)


def nm_syms(obj: pathlib.Path, flags: list[str]) -> set[str]:
    out = subprocess.check_output([base.LLVM_NM, *flags, str(obj)], text=True)
    return {ln.split()[-1] for ln in out.splitlines() if ln.strip()}


def write_fw_decl_header(inc_dir: pathlib.Path):
    """Pure extern declarations matching EldenGpuRuntime.o undefined symbols (zero payload bytes),
    plus a local copy of AdrenoHfiVotes.h defining AdrenoHfiRail for the older research snapshot."""
    inc_dir.mkdir(parents=True, exist_ok=True)
    (inc_dir / 'Sm8750GpuFirmware.h').write_text(
        '/* SPDX-License-Identifier: BSD-2-Clause-Patent */\n'
        '#pragma once\n'
        '#include <stddef.h>\n'
        '#include <stdint.h>\n'
        'extern "C" {\n'
        'extern const uint8_t sm8750_gpu_aqe[];\n'
        'extern const size_t sm8750_gpu_aqe_size;\n'
        'extern const uint8_t sm8750_gpu_gmu[];\n'
        'extern const size_t sm8750_gpu_gmu_size;\n'
        'extern const uint8_t sm8750_gpu_sqe[];\n'
        'extern const size_t sm8750_gpu_sqe_size;\n'
        'extern const uint8_t sm8750_gpu_zap_metadata[];\n'
        'extern const size_t sm8750_gpu_zap_metadata_size;\n'
        'extern const uint8_t sm8750_gpu_zap_payload[];\n'
        'extern const size_t sm8750_gpu_zap_payload_size;\n'
        '}\n',
        encoding='utf-8',
    )
    hfi_s = (RESEARCH / 'AdrenoFirmware-a830/AdrenoHfiStartup.h').read_text('utf-8')
    if 'gpu_dependency_votes' not in hfi_s:
        hfi_s = hfi_s.replace(
            '    unsigned enable_ifpc;\n} AdrenoHfiStartupConfig;',
            '    unsigned enable_ifpc;\n'
            '    unsigned performance_table;\n'
            '    uint32_t gpu_dependency_votes[16];\n'
            '} AdrenoHfiStartupConfig;',
            1,
        )
    (inc_dir / 'AdrenoHfiStartup.h').write_text(hfi_s, encoding='utf-8')
    hfi_v = (RESEARCH / 'AdrenoFirmware-a830/AdrenoHfiVotes.h').read_text('utf-8')
    if 'AdrenoHfiRail' not in hfi_v:
        hfi_v = hfi_v.replace(
            'AdrenoHfiStartupStatus AdrenoHfiArcVotes(',
            'typedef struct { const uint8_t *data; size_t bytes; } AdrenoHfiRail;\n'
            'AdrenoHfiStartupStatus AdrenoHfiGen8Votes(const uint32_t *levels,size_t level_count,\n'
            '    const AdrenoHfiRail *primary,const AdrenoHfiRail *secondary,\n'
            '    const AdrenoHfiRail *mx,const AdrenoHfiRail *bx,\n'
            '    uint32_t *votes,uint32_t *deps,size_t capacity);\n'
            'AdrenoHfiStartupStatus AdrenoHfiArcVotes(',
            1,
        )
    (inc_dir / 'AdrenoHfiVotes.h').write_text(hfi_v, encoding='utf-8')


def patch_gpu_runtime(src_in: pathlib.Path, src_out: pathlib.Path):
    s = src_in.read_text('utf-8')
    s = rep_once(
        s,
        'static volatile uint32_t dcvsWindowSubmits=0,dcvsLeaseNotes=0;\n'
        'static volatile uint64_t dcvsLastSubmitUs=0;',
        'static volatile uint32_t dcvsWindowSubmits=0,dcvsLeaseNotes=0;\n'
        'static volatile uint32_t dcvsWakeOnSubmit=0,dcvsSprintThermal=0,dcvsLastR3bCap=0;\n'
        'static volatile uint64_t dcvsLastSubmitUs=0,dcvsSubmitWakeUs=0;',
        'add static DCVS flags & last r3b cap',
    )
    s = rep_once(
        s,
        '    uint32_t leaseMs=kEldenGpuRenderLeaseMsDefault;\n'
        '    PE_parse_boot_argn("elden-gpu-render-lease-ms",&leaseMs,sizeof(leaseMs));\n'
        '    if(leaseMs<50u || leaseMs>2000u)leaseMs=kEldenGpuRenderLeaseMsDefault;',
        '    uint32_t leaseMs=kEldenGpuRenderLeaseMsDefault;\n'
        '    PE_parse_boot_argn("elden-gpu-render-lease-ms",&leaseMs,sizeof(leaseMs));\n'
        '    if(leaseMs<50u || leaseMs>2000u)leaseMs=kEldenGpuRenderLeaseMsDefault;\n'
        '    uint32_t wakeSub=0u,sprintThm=0u;\n'
        '    PE_parse_boot_argn("egdw",&wakeSub,sizeof(wakeSub));\n'
        '    PE_parse_boot_argn("egds",&sprintThm,sizeof(sprintThm));\n'
        '    __atomic_store_n(&dcvsWakeOnSubmit,wakeSub?1u:0u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&dcvsSprintThermal,sprintThm?1u:0u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&dcvsSubmitWakeUs,0ULL,__ATOMIC_RELEASE);',
        'parse opt-in egdw / egds boot-args',
    )
    s = rep_once(
        s,
        '    IOLog("ELDEN_GPU_DCVS_TUNE enabled=1 display_top=%u active_min=%u top_pct=%u lease_ms=%u init_opp=%u top_opp=%u\\n",\n'
        '        dispTop,actMin,topPct,leaseMs,st?st->initial:0u,topOpp);',
        '    __atomic_store_n(&dcvsLastR3bCap,topOpp,__ATOMIC_RELEASE);\n'
        '    IOLog("ELDEN_GPU_DCVS_TUNE enabled=1 display_top=%u active_min=%u top_pct=%u lease_ms=%u init_opp=%u top_opp=%u egdw=%u egds=%u\\n",\n'
        '        dispTop,actMin,topPct,leaseMs,st?st->initial:0u,topOpp,wakeSub?1u:0u,sprintThm?1u:0u);',
        'log egdw/egds on init',
    )
    s = rep_once(
        s,
        '    __atomic_fetch_add(&dcvsWindowSubmits,1u,__ATOMIC_RELAXED);\n'
        '    __atomic_fetch_add(&dcvsLeaseNotes,1u,__ATOMIC_RELAXED);\n'
        '}',
        '    __atomic_fetch_add(&dcvsWindowSubmits,1u,__ATOMIC_RELAXED);\n'
        '    __atomic_fetch_add(&dcvsLeaseNotes,1u,__ATOMIC_RELAXED);\n'
        '    if(__atomic_load_n(&dcvsWakeOnSubmit,__ATOMIC_RELAXED)) {\n'
        '        State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
        '        const uint32_t topOpp=(st && st->startup.gpu_count>1u)?(st->startup.gpu_count-1u):0u;\n'
        '        const uint32_t cur=__atomic_load_n(&dcvsCurrentOpp,__ATOMIC_RELAXED);\n'
        '        if(topOpp && cur<topOpp && prevUs && nowUs>prevUs && (nowUs-prevUs)>=80000ULL) {\n'
        '            const uint64_t lw=__atomic_load_n(&dcvsSubmitWakeUs,__ATOMIC_RELAXED);\n'
        '            if(!lw || nowUs<lw || (nowUs-lw)>=100000ULL) {\n'
        '                __atomic_store_n(&dcvsSubmitWakeUs,nowUs,__ATOMIC_RELEASE);\n'
        '                (void)thread_wakeup_prim((event_t)&dcvsWaitEvent,FALSE,THREAD_AWAKENED);\n'
        '            }\n'
        '        }\n'
        '    }\n'
        '}',
        'add opt-in egdw submit wake after >=80ms idle',
    )
    s = rep_once(
        s,
        '    uint32_t submits=0u,busyPct=0u,thermalCap=topOpp;\n'
        '    uint64_t quietUs=0ULL;\n'
        '    uint32_t want=cur?cur:st->initial;\n'
        '    uint32_t reason=0u;\n'
        '    if(earlyWake) {\n'
        '        if(!recentDispWait && !outstanding)return;\n'
        '        const uint32_t lastCap=__atomic_load_n(&dcvsLastThermalCap,__ATOMIC_ACQUIRE);\n'
        '        thermalCap=(lastCap>=1u && lastCap<=topOpp)?lastCap:topOpp;\n'
        '        const uint32_t wakeTarget=(topOpp>=ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP)?ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP:effMin;\n'
        '        if(wakeTarget<=cur)return;\n'
        '        want=wakeTarget;reason=6u;\n'
        '        __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
        '    } else {',
        '    uint32_t submits=0u,busyPct=0u,thermalCap=topOpp;\n'
        '    uint32_t r3bLogCap=__atomic_load_n(&dcvsLastR3bCap,__ATOMIC_RELAXED);\n'
        '    int32_t gpuMcLog=ELDEN_GPU_THERMAL_NONE;\n'
        '    uint64_t quietUs=0ULL;\n'
        '    uint32_t want=cur?cur:st->initial;\n'
        '    uint32_t reason=0u;\n'
        '    if(earlyWake) {\n'
        '        const bool egdw=__atomic_load_n(&dcvsWakeOnSubmit,__ATOMIC_RELAXED)!=0u;\n'
        '        const uint32_t pendSub=egdw?__atomic_load_n(&dcvsWindowSubmits,__ATOMIC_RELAXED):0u;\n'
        '        if(!recentDispWait && !outstanding && !pendSub)return;\n'
        '        const uint32_t lastCap=__atomic_load_n(&dcvsLastThermalCap,__ATOMIC_ACQUIRE);\n'
        '        thermalCap=(lastCap>=1u && lastCap<=topOpp)?lastCap:topOpp;\n'
        '        uint32_t wakeTarget=(topOpp>=ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP)?ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP:effMin;\n'
        '        if(egdw && (outstanding || pendSub>0u) && topOpp>wakeTarget)wakeTarget=topOpp;\n'
        '        if(wakeTarget>thermalCap)wakeTarget=thermalCap;\n'
        '        if(wakeTarget<=cur)return;\n'
        '        want=wakeTarget;reason=(egdw && (outstanding || pendSub>0u))?1u:6u;\n'
        '        __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
        '    } else {',
        'allow egdw earlyWake to topOpp clamped by thermalCap',
    )
    s = rep_once(
        s,
        '        int32_t gpuMc=ELDEN_GPU_THERMAL_NONE;\n'
        '        if(elden_gpu_tsens_mc(&gpuMc,nowUs)!=0)gpuMc=ELDEN_GPU_THERMAL_NONE;\n'
        '        thermalCap=elden_gpu_thermal_cap_level(&dcvsThermalState,gpuMc,0u,topOpp,1);\n'
        '        if(gpuMc!=ELDEN_GPU_THERMAL_NONE) {\n'
        '            const uint32_t r3bCap=elden_gpu_r3b_thermal_tick(&dcvsR3bState,nowUs*1000ULL,gpuMc/100,1,(outstanding||submits>0u)?1:0,0,0,0,0);\n'
        '            if(r3bCap>=1u && r3bCap<thermalCap)thermalCap=r3bCap;\n'
        '        }\n'
        '        __atomic_store_n(&dcvsLastThermalCap,thermalCap,__ATOMIC_RELEASE);',
        '        int32_t gpuMc=ELDEN_GPU_THERMAL_NONE;\n'
        '        if(elden_gpu_tsens_mc(&gpuMc,nowUs)!=0)gpuMc=ELDEN_GPU_THERMAL_NONE;\n'
        '        gpuMcLog=gpuMc;\n'
        '        const int useEarlyCap=(__atomic_load_n(&dcvsSprintThermal,__ATOMIC_RELAXED)==0u || gpuMc==ELDEN_GPU_THERMAL_NONE)?1:0;\n'
        '        thermalCap=elden_gpu_thermal_cap_level(&dcvsThermalState,gpuMc,0u,topOpp,useEarlyCap);\n'
        '        r3bLogCap=topOpp;\n'
        '        if(gpuMc!=ELDEN_GPU_THERMAL_NONE) {\n'
        '            const uint32_t r3bCap=elden_gpu_r3b_thermal_tick(&dcvsR3bState,nowUs*1000ULL,gpuMc/100,1,(outstanding||submits>0u)?1:0,0,0,0,0);\n'
        '            r3bLogCap=r3bCap;\n'
        '            if(r3bCap>=1u && r3bCap<thermalCap)thermalCap=r3bCap;\n'
        '        }\n'
        '        __atomic_store_n(&dcvsLastR3bCap,r3bLogCap,__ATOMIC_RELEASE);\n'
        '        __atomic_store_n(&dcvsLastThermalCap,thermalCap,__ATOMIC_RELEASE);',
        'add opt-in egds Android 95C r3b thermal curve (fail-safe if invalid)',
    )
    s = rep_once(
        s,
        '                if(nv<=12u)IOLog("ELDEN_GPU_DCVS_TUNE vote=%u opp=%u->%u bw=%u reason=%u busy=%u submits=%u cap=%u\\n",nv,cur,want,wantBw,reason,busyPct,submits,thermalCap);',
        '                if(nv<=120u)IOLog("ELDEN_GPU_DCVS_TUNE vote=%u opp=%u->%u bw=%u reason=%u busy=%u submits=%u cap=%u mc=%d r3b=%u qms=%llu\\n",nv,cur,want,wantBw,reason,busyPct,submits,thermalCap,(gpuMcLog==ELDEN_GPU_THERMAL_NONE)?-999:(gpuMcLog/1000),r3bLogCap,(unsigned long long)(quietUs/1000ULL));',
        'expand DCVS telemetry to 120 votes with gpuMc/r3b/quietMs',
    )
    src_out.write_text(s, encoding='utf-8')


def compile_gpu_rt_w86(old_gpu_obj: pathlib.Path) -> pathlib.Path:
    inc_dir = WORK_W86 / 'inc'
    write_fw_decl_header(inc_dir)
    src_out = WORK_W86 / 'EldenGpuRuntime_w86.cpp'
    patch_gpu_runtime(GB6_DIR / 'EldenGpuRuntime.cpp', src_out)

    ov_src = GB6_DIR / 'gpu-runtime-compile-h33.overlay.json'
    ov_dst = WORK_W86 / 'gpu-runtime-w86.overlay.json'
    ov = json.loads(ov_src.read_text('utf-8'))
    for r in ov['roots']:
        if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
            r['external-contents'] = str(src_out)
    ov_dst.write_text(json.dumps(ov), encoding='utf-8')

    cap = json.loads(NATIVE_CAP.read_text('utf-8'))['jobs']
    res = json.loads(NATIVE_RES.read_text('utf-8'))
    disp_idx = next(i for i, j in enumerate(cap) if j.get('file', '').endswith('/NativeLegacyDisplay.cpp'))
    cmd = list(res[str(disp_idx)]['command'])
    if not pathlib.Path(cmd[0]).is_file():
        cmd[0] = base.CLANG

    out_obj = WORK_W86 / 'EldenGpuRuntime_w86.o'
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

    # Match MACRO_PREFIX_FLAGS used by build_and_package_stage7_fullstack_h35_gb6_sprint.py
    ins = out.index('-cc1') + 1
    out = (
        out[:ins]
        + [
            '-I', str(inc_dir),
            '-I', str(GB6_DIR / 'gpu_hdrs'),
            '-I', str(GB6_DIR / 'smmu_src'),
            '-I', str(WT / 'drivers/EldenGpu'),
            '-I', str(WT / 'drivers/EldenGpu/upstream'),
            '-I', str(RESEARCH / 'AdrenoPM4-night'),
            '-I', str(RESEARCH / 'AdrenoFirmware-a830'),
            '-I', str(RESEARCH / 'UniXNU-sm8750-common-pagani/kits/Sm8750Platform'),
            '-I', str(WT / 'soc/sm8750/include'),
            '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        ]
        + out[ins:]
        + ['-target-feature', '-neon', '-target-feature', '-fp-armv8']
    )

    cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue')
    if not cwd.is_dir():
        cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit')
    r = subprocess.run(out, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK_W86 / 'compile-gpu-w86.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'EldenGpuRuntime_w86.o compile failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2500:]}')

    # Hard gates: 0 FP/SIMD, 0 UBSan, exact mod_init_size, EXACT symbol parity
    mi_new = base.mod_init_sz(out_obj)
    mi_old = base.mod_init_sz(old_gpu_obj)
    assert mi_new == mi_old, f'mod_init mismatch: {mi_new} vs {mi_old}'
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    hits = FP_RE.findall(dis)
    assert not hits, f'FP/SIMD leak in EldenGpuRuntime_w86.o: {hits[:5]}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, 'UBSan leak in EldenGpuRuntime_w86.o!'

    old_u, new_u = nm_syms(old_gpu_obj, ['-u']), nm_syms(out_obj, ['-u'])
    old_d, new_d = nm_syms(old_gpu_obj, ['-g', '--defined-only']), nm_syms(out_obj, ['-g', '--defined-only'])
    assert old_u == new_u, f'Undefined symbol mismatch! +{sorted(new_u - old_u)} -{sorted(old_u - new_u)}'
    assert old_d == new_d, f'Defined symbol mismatch! +{sorted(new_d - old_d)} -{sorted(old_d - new_d)}'
    raw = out_obj.read_bytes()
    assert b'egdw=%u egds=%u' in raw and b'mc=%d r3b=%u qms=%llu' in raw
    print(f'[PASS] EldenGpuRuntime_w86.o: {out_obj.stat().st_size} B, mod_init={mi_new}, 0 FP/SIMD, 0 UBSan, exact sym parity', flush=True)
    return out_obj


def link_and_package_w86(tag: str, fl_objs: list[str], orig_lc: list[str],
                         new_pmic_ar: pathlib.Path, new_gpu_ar: pathlib.Path,
                         stock_meta, avbtool, avb_key, prop_args, env, note: str):
    import gzip
    import secrets
    import struct
    sys.path.insert(0, str(WT / 'scripts'))
    import repack_gb6_metal_swap as rm

    subw = WORK_W86 / f'pkg-{tag}'
    subw.mkdir(parents=True, exist_ok=True)
    out_dir = base.SPRINT_OUT / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    fl_p = subw / 'link.filelist'
    fl_p.write_text('\n'.join(fl_objs) + '\n', encoding='utf-8')

    rec_arch_map = {
        'libArmCpu.a': base.REC / 'archives/armcpu_ar/libArmCpu.a',
        'libRamBlock.a': base.REC / 'archives/ram_ar/libRamBlock.a',
        'libEldenAdspRuntime.a': base.REC / 'archives/adsp_ar/libEldenAdspRuntime.a',
        'libEldenPmicTransport.a': base.REC / 'archives/pmic_tr_ar/libEldenPmicTransport.a',
        'TransactionGate.o': base.REC / 'archives/TransactionGate.o',
        'libEldenRtc.a': base.REC / 'archives/rtc_ar/libEldenRtc.a',
        'libEldenPen.a': base.REC / 'archives/pen_ar/libEldenPen.a',
        'libEldenMotion.a': pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37-110g/motion_ar/libEldenMotion.a'),
        'libEldenPmicClient.a': new_pmic_ar,
        'libEldenGpu.a': new_gpu_ar,
    }
    native_macho = subw / 'native.macho'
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
            new_lc += ['-filelist', str(fl_p)]
            skip = True
        else:
            is_fl = a.startswith('-Wl,-force_load,')
            p_str = a[len('-Wl,-force_load,'):] if is_fl else a
            bn = os.path.basename(p_str)
            if bn in rec_arch_map:
                new_lc.append(f'-Wl,-force_load,{rec_arch_map[bn]}' if is_fl else str(rec_arch_map[bn]))
            else:
                new_lc.append(a)
    base.run(new_lc, f'relink-{tag}', cwd=subw, env=env)
    mi = base.mod_init_sz(native_macho)
    assert mi == 824, f'[{tag}] mod_init={mi}'
    nm_bytes = native_macho.read_bytes()
    assert b'egdw=%u egds=%u' in nm_bytes and b'mc=%d r3b=%u qms=%llu' in nm_bytes
    assert b'[appsync-trust] loaded user code' in nm_bytes
    assert b'dyld_shared_cache_arm64.17,1301a30' in nm_bytes
    assert bytes.fromhex('e208a031c7c470fb361916db10d732ecece84502') in nm_bytes
    nm_m = subprocess.check_output([base.LLVM_NM, '-m', str(native_macho)], text=True)
    rt_line = [l for l in nm_m.splitlines() if l.endswith(' _trust_cache_rt_storage')]
    assert rt_line and '(__DATA,__common)' in rt_line[0], f'[{tag}] _trust_cache_rt_storage not RW BSS: {rt_line}'

    k_macho = subw / 'kernel.macho'
    k_json = subw / 'kernel.json'
    orig_meta = json.loads((base.STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((base.AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [sys.executable, str(base.PRELINK_TOOL / 'emit_prelink.py'),
           '--kernel', str(native_macho), '--prelinked', str(base.ORIG_KC),
           '--slide=' + str(orig_meta['slide']), '--output', str(k_macho)]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
        pre += ['--early-security-init', n]
    base.run(pre, f'prelink-{tag}', cwd=subw, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert base.verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30

    entry_dir = subw / 'entry'
    base.run([sys.executable, str(base.AGY_WT / 'tools/prepare_v91_entry.py'),
              '--kernel', str(k_macho), '--plan', str(k_json),
              '--output', str(entry_dir), '--clang', base.CLANG], f'entry-{tag}', cwd=subw, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    def sign_one(out_path, src_img, args_tmpl, session):
        hdr, pfx, base_fat = rm.extract_boot_parts(src_img)
        files = rm.read_all(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                      files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
        final_args = args_tmpl.replace('@SESSION@', session)
        assert len(final_args.encode('utf-8')) <= 1023
        assert 'elden-audio=0' in final_args and 'elden-cs-skip=1' not in final_args and 'elden-smmu-huge=1' not in final_args
        new_toml, n = re.subn(r'args\s*=\s*"[^"]*"', f'args = "{final_args}"', toml, count=1)
        assert n == 1
        new_toml = new_toml.replace('@SESSION@', session)
        assert '@SESSION@' not in new_toml
        files['EFI/UniXNU/unixnu.toml'] = new_toml.encode('utf-8')
        fat_img = rm.build_fat16_84m(files)
        fr = rm.fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288
        gz = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(gz))
        unsigned_p = subw / (out_path.stem + '.unsigned.img')
        unsigned_p.write_bytes(bytes(nhdr) + gz + bytes(-len(gz) % 4096))
        base.run([*avbtool, 'add_hash_footer', '--image', str(unsigned_p), '--partition_size', '100663296',
                  '--partition_name', 'boot', '--key', str(avb_key), '--algorithm', 'SHA256_RSA4096',
                  '--rollback_index', '1738713600', '--rollback_index_location', '0',
                  '--salt', stock_meta['hashes']['boot'][1].hex(), *prop_args], f'avb-{out_path.stem}')
        shutil.copy2(unsigned_p, out_path)
        chk = rm.check_image(out_path, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        return {
            'file': out_path.name, 'session': session,
            'sha256': hashlib.sha256(out_path.read_bytes()).hexdigest(),
            'args_len': len(final_args.encode('utf-8')), 'fat_free_bytes': free_b,
            'args': final_args, 'avb_rollback_index': 1738713600,
        }

    # Emit base telemetry image (egdw=0 egds=0), plus repackable boot-arg variants
    prod_base = base.patch_args(base.SRC_MANIFEST['images'][0]['args'], ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=0'])
    bench_base = base.patch_args(base.SRC_MANIFEST['images'][1]['args'], ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=1'],
                                 drop_tokens=['elden-stage-manager', 'elden-model', 'elden-pen-eraser', 'elden-bt-poll-ms'])
    if len(bench_base.encode('utf-8')) > 1023:
        bench_base = base.patch_args(bench_base, [], drop_tokens=['elden-ucsi-query', 'elden-ucsi-init', 'elden-wifi-rejoin'])

    rec_p = sign_one(out_dir / f'boot-signed-{tag}-165hz-full.img', base.SRC_PROD, prod_base, secrets.token_hex(8))
    rec_egdw = sign_one(out_dir / f'boot-signed-{tag}-egdw1-165hz-full.img', base.SRC_PROD,
                        base.patch_args(prod_base, ['egdw=1']), secrets.token_hex(8))
    rec_egds = sign_one(out_dir / f'boot-signed-{tag}-egdw1-egds1-165hz-full.img', base.SRC_PROD,
                        base.patch_args(prod_base, ['egdw=1', 'egds=1']), secrets.token_hex(8))
    rec_b = sign_one(out_dir / f'boot-signed-{tag}-egdw1-egds1-120hz-pixreg-bench.img', base.SRC_BENCH,
                     base.patch_args(bench_base, ['egdw=1', 'egds=1']), secrets.token_hex(8))
    (out_dir / f'manifest-{tag}.json').write_text(json.dumps({
        'wave': tag, 'note': note, 'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [rec_p, rec_egdw, rec_egds, rec_b],
    }, indent=2), encoding='utf-8')
    d = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(native_macho)], text=True)
    ucnt = sum(1 for ln in d.splitlines() if 'ubsan_handle' in ln)
    print(f'[ALL PASS] {tag} mod_init=824 prelink=30/30 appsync=ON ubsan={ucnt} (expect 725)', flush=True)
    for rec in (rec_p, rec_egdw, rec_egds, rec_b):
        print(f'  {rec["file"]} session={rec["session"]} args={rec["args_len"]}B sha={rec["sha256"][:16]}', flush=True)


def main():
    if WORK_W86.exists():
        shutil.rmtree(WORK_W86)
    WORK_W86.mkdir(parents=True)

    gpu_dir = WORK_W86 / 'gpu_ar'
    gpu_dir.mkdir()
    subprocess.run([base.LLVM_AR, 'x', str(GB6_DIR / 'gpu_ar/libEldenGpu.a')], cwd=str(gpu_dir), check=True)
    old_gpu_obj = WORK_W86 / 'EldenGpuRuntime_old.o'
    shutil.copy2(gpu_dir / 'EldenGpuRuntime.o', old_gpu_obj)

    new_gpu_obj = compile_gpu_rt_w86(old_gpu_obj)
    shutil.copy2(new_gpu_obj, gpu_dir / 'EldenGpuRuntime.o')
    members = sorted(p.name for p in gpu_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_gpu_ar = gpu_dir / 'libEldenGpu.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(new_gpu_ar), *members], cwd=str(gpu_dir), check=True)
    print(f'[PASS] libEldenGpu.a rebuilt ({len(members)} members)', flush=True)

    new_pmic_ar = WORK_W83 / 'pmic_ar/libEldenPmicClient.a'
    assert new_pmic_ar.is_file(), f'Missing {new_pmic_ar}'
    assert W81M_FL.is_file(), f'Missing {W81M_FL}'
    fl_objs = [ln.strip() for ln in W81M_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010, f'Expected 1010 objs, got {len(fl_objs)}'

    orig_lc = json.loads((GB6_DIR / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    link_and_package_w86(
        'gb6w86-gpu-dcvs', fl_objs, orig_lc, new_pmic_ar, new_gpu_ar,
        stock_meta, avbtool, avb_key, prop_args, env,
        'Single-variable on gb6w83-p4-curve (MC 6,752 record, 4x 21/21 PIXREG): EldenGpuRuntime_w86.o '
        'with 120-vote gpuMc/r3b/quietMs telemetry + opt-in egdw=1 submit-wake + opt-in egds=1 '
        'Stock Android TB322FC tj_cfg 95/100/105C alignment (fail-safe to 88/92/96C if TSENS invalid)'
    )


if __name__ == '__main__':
    main()
