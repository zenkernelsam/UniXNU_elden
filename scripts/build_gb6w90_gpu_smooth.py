#!/usr/bin/env python3
"""Goal 14.2-Perf-B Wave gb6w90-gpu-smooth: proportional pre-100C GPU thermal curve (egds=2).

Strictly on top of live-proven gb6w86-gpu-dcvs (DOC 69 23,139 / DOC 72 23,165 with m36):
  - Keeps ALL 1,010 XNU objects, libEldenPmicClient.a (CpuPerfSurvey_w83.o), and all other
    libEldenGpu.a members identical to gb6w86.
  - Preserves ELDEN_GPU_R3B_HARD_DECI=1000 (100.0C -> OPP 1) and ELDEN_GPU_R3B_HALT_DECI=1050
    (105.0C -> unconditional halt), 45.0C battery wall, CPU 98/108C walls, efcc=0, elden-audio=0.
  - Adds opt-in `egds=2` (leaving `egds=0` and `egds=1` byte-for-byte behavior identical):
      * Smooth 2C-hysteresis pre-100C cap (prevents 1050/1100 MHz overshooting straight into
        100C -> OPP 1 160 MHz / bw=3 cliff):
          < 92C  -> OPP 14 (1100 MHz)
          92..94 -> OPP 13 (1050 MHz)
          94..96 -> OPP 12 (967 MHz)
          96..98 -> OPP 11 (900 MHz)
          98..100-> OPP 10 (832 MHz)
          >=100C -> OPP 1  (160 MHz, UNCHANGED r3b hard exit)
          >=105C -> HALT   (UNCHANGED r3b unconditional halt)
      * Post-hard-trip cooldown hold: after a real >=100C hard trip, cap `egdw=1` earlyWake
        and regular vote to <= OPP 12 until 2s cool (< 90C), eliminating 1->14->1 ping-pong.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base
import build_gb6w86_gpu_dcvs as w86

WORK_W90 = pathlib.Path('/root/elden-r86-work/gb6-w90-gpu-smooth')
WORK_W83 = w86.WORK_W83
W81M_FL = w86.W81M_FL
GB6_DIR = w86.GB6_DIR


def patch_gpu_runtime_w90(src_in: pathlib.Path, src_out: pathlib.Path):
    # First apply the exact proven w86 patch, then add egds=2 cleanly.
    tmp = src_out.with_suffix('.w86.tmp.cpp')
    w86.patch_gpu_runtime(src_in, tmp)
    s = tmp.read_text('utf-8')
    tmp.unlink()

    s = w86.rep_once(
        s,
        'static volatile uint32_t dcvsWakeOnSubmit=0,dcvsSprintThermal=0,dcvsLastR3bCap=0;\n'
        'static volatile uint64_t dcvsLastSubmitUs=0,dcvsSubmitWakeUs=0;',
        'static volatile uint32_t dcvsWakeOnSubmit=0,dcvsSprintThermal=0,dcvsLastR3bCap=0;\n'
        'static volatile uint32_t dcvsSmoothStage=0;\n'
        'static volatile uint64_t dcvsLastSubmitUs=0,dcvsSubmitWakeUs=0,dcvsHardCoolHoldUs=0;',
        'w90 smooth thermal statics',
    )
    s = w86.rep_once(
        s,
        '    __atomic_store_n(&dcvsSprintThermal,sprintThm?1u:0u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&dcvsSubmitWakeUs,0ULL,__ATOMIC_RELEASE);',
        '    __atomic_store_n(&dcvsSprintThermal,(sprintThm>=2u)?2u:(sprintThm?1u:0u),__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&dcvsSmoothStage,0u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&dcvsHardCoolHoldUs,0ULL,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&dcvsSubmitWakeUs,0ULL,__ATOMIC_RELEASE);',
        'w90 parse egds=2',
    )
    s = w86.rep_once(
        s,
        '        __atomic_store_n(&dcvsLastR3bCap,r3bLogCap,__ATOMIC_RELEASE);\n'
        '        __atomic_store_n(&dcvsLastThermalCap,thermalCap,__ATOMIC_RELEASE);',
        '        if(__atomic_load_n(&dcvsSprintThermal,__ATOMIC_RELAXED)==2u && gpuMc!=ELDEN_GPU_THERMAL_NONE) {\n'
        '            uint32_t stg=__atomic_load_n(&dcvsSmoothStage,__ATOMIC_RELAXED);\n'
        '            const int32_t t1=(stg>=1u)?90000:92000;\n'
        '            const int32_t t2=(stg>=2u)?92000:94000;\n'
        '            const int32_t t3=(stg>=3u)?94000:96000;\n'
        '            const int32_t t4=(stg>=4u)?96000:98000;\n'
        '            if(gpuMc>=t4)stg=4u;\n'
        '            else if(gpuMc>=t3)stg=3u;\n'
        '            else if(gpuMc>=t2)stg=2u;\n'
        '            else if(gpuMc>=t1)stg=1u;\n'
        '            else stg=0u;\n'
        '            __atomic_store_n(&dcvsSmoothStage,stg,__ATOMIC_RELEASE);\n'
        '            uint32_t smCap=topOpp;\n'
        '            if(stg==1u && topOpp>13u)smCap=13u;\n'
        '            else if(stg==2u && topOpp>12u)smCap=12u;\n'
        '            else if(stg==3u && topOpp>11u)smCap=11u;\n'
        '            else if(stg==4u && topOpp>10u)smCap=10u;\n'
        '            if(r3bLogCap==1u && gpuMc>=100000) {\n'
        '                __atomic_store_n(&dcvsHardCoolHoldUs,nowUs+2000000ULL,__ATOMIC_RELEASE);\n'
        '            }\n'
        '            const uint64_t holdUntil=__atomic_load_n(&dcvsHardCoolHoldUs,__ATOMIC_RELAXED);\n'
        '            if(holdUntil && (nowUs<holdUntil || gpuMc>=90000) && smCap>12u && topOpp>12u)smCap=12u;\n'
        '            else if(holdUntil && nowUs>=holdUntil && gpuMc<90000) {\n'
        '                __atomic_store_n(&dcvsHardCoolHoldUs,0ULL,__ATOMIC_RELEASE);\n'
        '            }\n'
        '            if(smCap>=1u && smCap<thermalCap)thermalCap=smCap;\n'
        '        }\n'
        '        __atomic_store_n(&dcvsLastR3bCap,r3bLogCap,__ATOMIC_RELEASE);\n'
        '        __atomic_store_n(&dcvsLastThermalCap,thermalCap,__ATOMIC_RELEASE);',
        'w90 egds=2 smooth pre-100C cap + post-hard cooldown hold',
    )
    src_out.write_text(s, encoding='utf-8')


def compile_gpu_rt_w90(old_gpu_obj: pathlib.Path) -> pathlib.Path:
    inc_dir = WORK_W90 / 'inc'
    w86.write_fw_decl_header(inc_dir)
    src_out = WORK_W90 / 'EldenGpuRuntime_w90.cpp'
    patch_gpu_runtime_w90(GB6_DIR / 'EldenGpuRuntime.cpp', src_out)

    ov_src = GB6_DIR / 'gpu-runtime-compile-h33.overlay.json'
    ov_dst = WORK_W90 / 'gpu-runtime-w90.overlay.json'
    ov = json.loads(ov_src.read_text('utf-8'))
    for r in ov['roots']:
        if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
            r['external-contents'] = str(src_out)
    ov_dst.write_text(json.dumps(ov), encoding='utf-8')

    cap = json.loads(w86.NATIVE_CAP.read_text('utf-8'))['jobs']
    res = json.loads(w86.NATIVE_RES.read_text('utf-8'))
    disp_idx = next(i for i, j in enumerate(cap) if j.get('file', '').endswith('/NativeLegacyDisplay.cpp'))
    cmd = list(res[str(disp_idx)]['command'])
    if not pathlib.Path(cmd[0]).is_file():
        cmd[0] = base.CLANG

    out_obj = WORK_W90 / 'EldenGpuRuntime_w90.o'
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
            '-I', str(inc_dir),
            '-I', str(GB6_DIR / 'gpu_hdrs'),
            '-I', str(GB6_DIR / 'smmu_src'),
            '-I', str(w86.WT / 'drivers/EldenGpu'),
            '-I', str(w86.WT / 'drivers/EldenGpu/upstream'),
            '-I', str(w86.RESEARCH / 'AdrenoPM4-night'),
            '-I', str(w86.RESEARCH / 'AdrenoFirmware-a830'),
            '-I', str(w86.RESEARCH / 'UniXNU-sm8750-common-pagani/kits/Sm8750Platform'),
            '-I', str(w86.WT / 'soc/sm8750/include'),
            '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        ]
        + out[ins:]
        + ['-target-feature', '-neon', '-target-feature', '-fp-armv8']
    )
    cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue')
    if not cwd.is_dir():
        cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit')
    r = subprocess.run(out, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK_W90 / 'compile-gpu-w90.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'EldenGpuRuntime_w90.o compile failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2500:]}')

    mi_new = base.mod_init_sz(out_obj)
    mi_old = base.mod_init_sz(old_gpu_obj)
    assert mi_new == mi_old, f'mod_init mismatch: {mi_new} vs {mi_old}'
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    hits = w86.FP_RE.findall(dis)
    assert not hits, f'FP/SIMD leak: {hits[:5]}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, 'UBSan leak!'
    assert w86.nm_syms(old_gpu_obj, ['-u']) == w86.nm_syms(out_obj, ['-u']), 'Undefined sym mismatch!'
    assert w86.nm_syms(old_gpu_obj, ['-g', '--defined-only']) == w86.nm_syms(out_obj, ['-g', '--defined-only']), 'Defined sym mismatch!'
    raw = out_obj.read_bytes()
    assert b'egdw=%u egds=%u' in raw and b'mc=%d r3b=%u qms=%llu' in raw
    print(f'[PASS] EldenGpuRuntime_w90.o: {out_obj.stat().st_size} B, mod_init={mi_new}, 0 FP/SIMD, 0 UBSan, exact sym parity', flush=True)
    return out_obj


def main():
    if WORK_W90.exists():
        shutil.rmtree(WORK_W90)
    WORK_W90.mkdir(parents=True)

    gpu_dir = WORK_W90 / 'gpu_ar'
    gpu_dir.mkdir()
    subprocess.run([base.LLVM_AR, 'x', str(GB6_DIR / 'gpu_ar/libEldenGpu.a')], cwd=str(gpu_dir), check=True)
    old_gpu_obj = WORK_W90 / 'EldenGpuRuntime_old.o'
    shutil.copy2(gpu_dir / 'EldenGpuRuntime.o', old_gpu_obj)

    new_gpu_obj = compile_gpu_rt_w90(old_gpu_obj)
    shutil.copy2(new_gpu_obj, gpu_dir / 'EldenGpuRuntime.o')
    members = sorted(p.name for p in gpu_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_gpu_ar = gpu_dir / 'libEldenGpu.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(new_gpu_ar), *members], cwd=str(gpu_dir), check=True)
    print(f'[PASS] libEldenGpu.a rebuilt ({len(members)} members)', flush=True)

    new_pmic_ar = WORK_W83 / 'pmic_ar/libEldenPmicClient.a'
    fl_objs = [ln.strip() for ln in W81M_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010
    orig_lc = json.loads((GB6_DIR / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    w86.link_and_package_w86(
        'gb6w90-gpu-smooth', fl_objs, orig_lc, new_pmic_ar, new_gpu_ar,
        stock_meta, avbtool, avb_key, prop_args, env,
        'Single-variable on gb6w86-gpu-dcvs: opt-in egds=2 smooth 2C-hysteresis pre-100C cap '
        '(92/94/96/98C -> OPP 13/12/11/10) + 2s post-hard cooldown hold (<=12). '
        '100C->OPP1 & 105C->HALT untouched.'
    )

    # Also emit egdw=1 egds=2 boot-arg variant cleanly via repack
    out_dir = base.SPRINT_OUT / 'gb6w90-gpu-smooth'
    mpath = out_dir / 'manifest-gb6w90-gpu-smooth.json'
    man = json.loads(mpath.read_text('utf-8'))
    src_egds1 = out_dir / 'boot-signed-gb6w90-gpu-smooth-egdw1-egds1-165hz-full.img'
    # Reuse sign_one pattern via repack_gb6_metal_swap helpers
    import gzip, re, secrets, struct
    sys.path.insert(0, str(w86.WT / 'scripts'))
    import repack_gb6_metal_swap as rm

    def clone_with_egds2(src_img: pathlib.Path, dst_img: pathlib.Path):
        hdr, pfx, base_fat = rm.extract_boot_parts(src_img)
        files = rm.read_all(base_fat)
        sess = secrets.token_hex(8)
        toml = files['EFI/UniXNU/unixnu.toml'].decode('utf-8')
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', f'elden-debug-session={sess}', toml)
        toml = toml.replace('egds=1', 'egds=2')
        m = re.search(r'args\s*=\s*"([^"]*)"', toml)
        assert m and 'egds=2' in m.group(1) and len(m.group(1).encode('utf-8')) <= 1023
        files['EFI/UniXNU/unixnu.toml'] = toml.encode('utf-8')
        fat_img = rm.build_fat16_84m(files)
        fr = rm.fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288
        gz = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(gz))
        unsigned_p = WORK_W90 / (dst_img.stem + '.unsigned.img')
        unsigned_p.write_bytes(bytes(nhdr) + gz + bytes(-len(gz) % 4096))
        base.run([*avbtool, 'add_hash_footer', '--image', str(unsigned_p), '--partition_size', '100663296',
                  '--partition_name', 'boot', '--key', str(avb_key), '--algorithm', 'SHA256_RSA4096',
                  '--rollback_index', '1738713600', '--rollback_index_location', '0',
                  '--salt', stock_meta['hashes']['boot'][1].hex(), *prop_args], f'avb-{dst_img.stem}')
        shutil.copy2(unsigned_p, dst_img)
        chk = rm.check_image(dst_img, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        import hashlib
        rec = {
            'file': dst_img.name, 'session': sess,
            'sha256': hashlib.sha256(dst_img.read_bytes()).hexdigest(),
            'args_len': len(m.group(1).encode('utf-8')), 'fat_free_bytes': free_b,
            'args': m.group(1), 'avb_rollback_index': 1738713600,
        }
        print(f'  {rec["file"]} session={sess} args={rec["args_len"]}B sha={rec["sha256"][:16]}', flush=True)
        return rec

    r2 = clone_with_egds2(src_egds1, out_dir / 'boot-signed-gb6w90-gpu-smooth-egdw1-egds2-165hz-full.img')
    r2b = clone_with_egds2(out_dir / 'boot-signed-gb6w90-gpu-smooth-egdw1-egds1-120hz-pixreg-bench.img',
                           out_dir / 'boot-signed-gb6w90-gpu-smooth-egdw1-egds2-120hz-pixreg-bench.img')
    man['images'].extend([r2, r2b])
    mpath.write_text(json.dumps(man, indent=2), encoding='utf-8')
    print('[DONE] gb6w90-gpu-smooth ready with egds=2!', flush=True)


if __name__ == '__main__':
    main()
