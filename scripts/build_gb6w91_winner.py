#!/usr/bin/env python3
"""Unified Goal 14.2-Perf winner builder: gb6w91-w87-egds2.

Combines ALL live-proven winners cleanly:
  1. Near-zero-UBSan kernel from gb6w87-0ubsan-pure (123 actual ubsan_handle call sites across
     5 objects; +61 MC vs gb6w83, 0 lsd crashes with egdw=0).
  2. EldenGpuRuntime_w91.o inside libEldenGpu.a:
       - Smooth 2C-hysteresis pre-100C GPU cap (egds=2; 100C->OPP1 & 105C->HALT untouched).
       - Fixes `screen_off` early-return stale dcvsR3bState.last_ns clamp (no bogus r3b=1 at 57C).
       - Fixes init log print typo (`egds=%u` prints actual 0/1/2 value instead of 0/1).
       - Default egdw=0 egds=2 in BOTH 165hz-full AND 120hz-pixreg-bench (zero egdw=1 anywhere!).
  3. Winning NativeAdrenoMetalV2 bundle swapped separately via repack_gb6_metal_swap.py so we
     keep exact single-variable provenance (m44 24,775 Valid or m45 if faster).
"""
import gzip
import hashlib
import json
import os
import pathlib
import re
import secrets
import shutil
import struct
import subprocess
import sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base
import build_gb6w86_gpu_dcvs as w86
import build_gb6w90_gpu_smooth as w90

WORK_W91 = pathlib.Path('/root/elden-r86-work/gb6-w91-winner')
WORK_W87 = pathlib.Path('/root/elden-r86-work/gb6-w87-0ubsan')
WORK_W83 = w86.WORK_W83
W81M_FL = w86.W81M_FL
GB6_DIR = w86.GB6_DIR


def patch_gpu_runtime_w91(src_in: pathlib.Path, src_out: pathlib.Path):
    tmp = src_out.with_suffix('.w90.tmp.cpp')
    w90.patch_gpu_runtime_w90(src_in, tmp)
    s = tmp.read_text('utf-8')
    tmp.unlink()

    # Fix 1: print actual egds value (0/1/2) instead of sprintThm?1u:0u.
    s = w86.rep_once(
        s,
        '        dispTop,actMin,topPct,leaseMs,st?st->initial:0u,topOpp,wakeSub?1u:0u,sprintThm?1u:0u);',
        '        dispTop,actMin,topPct,leaseMs,st?st->initial:0u,topOpp,wakeSub?1u:0u,(sprintThm>=2u)?2u:(sprintThm?1u:0u));',
        'w91 fix egds=%u init log print',
    )
    # Fix 2: reset stale r3b lease timestamp + EMA/cooldown state across screen_off so wake never carries pre-sleep temp/hold.
    s = w86.rep_once(
        s,
        '    const uint32_t screenOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '    if(screenOff)return;',
        '    const uint32_t screenOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '    if(screenOff) {\n'
        '        if(dcvsR3bState.raw_deci<ELDEN_GPU_R3B_HARD_DECI) {\n'
        '            dcvsR3bState.last_ns=0ULL;\n'
        '            dcvsR3bState.filter_valid=0u;\n'
        '            dcvsR3bState.filter16=0;\n'
        '            dcvsR3bState.down_at_ns=0ULL;\n'
        '            dcvsR3bState.cool_since_ns=0ULL;\n'
        '            __atomic_store_n(&dcvsHardCoolHoldUs,0ULL,__ATOMIC_RELEASE);\n'
        '            __atomic_store_n(&dcvsSmoothStage,0u,__ATOMIC_RELEASE);\n'
        '        }\n'
        '        return;\n'
        '    }',
        'w91 clear stale r3b last_ns/filter/cooldown across screen_off when cool',
    )
    src_out.write_text(s, encoding='utf-8')


def compile_gpu_rt_w91(old_gpu_obj: pathlib.Path) -> pathlib.Path:
    inc_dir = WORK_W91 / 'inc'
    w86.write_fw_decl_header(inc_dir)
    src_out = WORK_W91 / 'EldenGpuRuntime_w91.cpp'
    patch_gpu_runtime_w91(GB6_DIR / 'EldenGpuRuntime.cpp', src_out)

    ov_src = GB6_DIR / 'gpu-runtime-compile-h33.overlay.json'
    ov_dst = WORK_W91 / 'gpu-runtime-w91.overlay.json'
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

    out_obj = WORK_W91 / 'EldenGpuRuntime_w91.o'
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
    (WORK_W91 / 'compile-gpu-w91.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'EldenGpuRuntime_w91.o compile failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2500:]}')

    mi_new = base.mod_init_sz(out_obj)
    mi_old = base.mod_init_sz(old_gpu_obj)
    assert mi_new == mi_old, f'mod_init mismatch: {mi_new} vs {mi_old}'
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    assert not w86.FP_RE.findall(dis), 'FP/SIMD leak!'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, 'UBSan leak!'
    assert w86.nm_syms(old_gpu_obj, ['-u']) == w86.nm_syms(out_obj, ['-u']), 'Undefined sym mismatch!'
    assert w86.nm_syms(old_gpu_obj, ['-g', '--defined-only']) == w86.nm_syms(out_obj, ['-g', '--defined-only']), 'Defined sym mismatch!'
    raw = out_obj.read_bytes()
    assert b'egdw=%u egds=%u' in raw and b'mc=%d r3b=%u qms=%llu' in raw
    print(f'[PASS] EldenGpuRuntime_w91.o: {out_obj.stat().st_size} B, mod_init={mi_new}, 0 FP/SIMD, 0 UBSan, exact sym parity', flush=True)
    return out_obj


def main():
    if WORK_W91.exists():
        shutil.rmtree(WORK_W91)
    WORK_W91.mkdir(parents=True)

    gpu_dir = WORK_W91 / 'gpu_ar'
    gpu_dir.mkdir()
    subprocess.run([base.LLVM_AR, 'x', str(GB6_DIR / 'gpu_ar/libEldenGpu.a')], cwd=str(gpu_dir), check=True)
    old_gpu_obj = WORK_W91 / 'EldenGpuRuntime_old.o'
    shutil.copy2(gpu_dir / 'EldenGpuRuntime.o', old_gpu_obj)

    new_gpu_obj = compile_gpu_rt_w91(old_gpu_obj)
    shutil.copy2(new_gpu_obj, gpu_dir / 'EldenGpuRuntime.o')
    members = sorted(p.name for p in gpu_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_gpu_ar = gpu_dir / 'libEldenGpu.a'
    subprocess.run([base.LLVM_AR, '--format=darwin', 'rcs', str(new_gpu_ar), *members], cwd=str(gpu_dir), check=True)

    # Reuse the exact 22 replaced objects from gb6w87-0ubsan-pure.
    w87_fl = pathlib.Path('/root/elden-r86-work/gb6-w86-gpu-dcvs/pkg-gb6w87-0ubsan-pure/link.filelist')
    assert w87_fl.is_file(), f'Missing {w87_fl}'
    fl_objs = [ln.strip() for ln in w87_fl.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010

    new_pmic_ar = WORK_W83 / 'pmic_ar/libEldenPmicClient.a'
    orig_lc = json.loads((GB6_DIR / 'link_cmd.json').read_text('utf-8'))
    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    tag = 'gb6w91-w87-egds2'
    subw = WORK_W91 / f'pkg-{tag}'
    subw.mkdir(parents=True)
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
    assert base.mod_init_sz(native_macho) == 824
    nm_bytes = native_macho.read_bytes()
    assert b'egdw=%u egds=%u' in nm_bytes and b'mc=%d r3b=%u qms=%llu' in nm_bytes
    assert b'[appsync-trust] loaded user code' in nm_bytes
    assert b'dyld_shared_cache_arm64.17,1301a30' in nm_bytes
    assert bytes.fromhex('e208a031c7c470fb361916db10d732ecece84502') in nm_bytes
    nm_m = subprocess.check_output([base.LLVM_NM, '-m', str(native_macho)], text=True)
    rt_line = [l for l in nm_m.splitlines() if l.endswith(' _trust_cache_rt_storage')]
    assert rt_line and '(__DATA,__common)' in rt_line[0]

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

    sys.path.insert(0, str(w86.WT / 'scripts'))
    import repack_gb6_metal_swap as rm

    def sign_one(out_path, src_img, args_tmpl, session):
        hdr, pfx, base_fat = rm.extract_boot_parts(src_img)
        files = rm.read_all(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                      files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
        final_args = args_tmpl.replace('@SESSION@', session)
        toks = final_args.split()
        tok_keys = {t.split('=', 1)[0] for t in toks}
        assert len(final_args.encode('utf-8')) <= 1023
        assert 'elden-audio=0' in toks and 'egdw=0' in toks and 'egds=2' in toks
        assert 'egdw=1' not in toks and 'elden-cs-skip=1' not in toks and 'elden-smmu-huge=1' not in toks
        assert 'efcc=1' not in toks and 'elden-dpu-panel-off=1' not in toks and 'elden-dpu-panel-off=2' not in toks
        if '120hz-pixreg-bench' not in out_path.name:
            assert 'sh' not in tok_keys, f'unexpected sh= token in prod args: {final_args}'
        new_toml, n = re.subn(r'args\s*=\s*"[^"]*"', f'args = "{final_args}"', toml, count=1)
        assert n == 1
        new_toml = new_toml.replace('@SESSION@', session)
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

    # BOTH prod and bench use egdw=0 egds=2 (quiet=0 for full live telemetry on prod).
    prod_args = base.patch_args(base.SRC_MANIFEST['images'][0]['args'],
                                ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=0', 'egdw=0', 'egds=2'])
    bench_args = base.patch_args(base.SRC_MANIFEST['images'][1]['args'],
                                 ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=1', 'egdw=0', 'egds=2'],
                                 drop_tokens=['elden-stage-manager', 'elden-model', 'elden-pen-eraser', 'elden-bt-poll-ms'])
    if len(bench_args.encode('utf-8')) > 1023:
        bench_args = base.patch_args(bench_args, [], drop_tokens=['elden-ucsi-query', 'elden-ucsi-init', 'elden-wifi-rejoin'])

    def det_sess(tag_s: str, args_tmpl: str) -> str:
        return hashlib.sha256((tag_s + '\0' + args_tmpl + '\0').encode('utf-8') + ek_b).hexdigest()[:16]

    rec_p = sign_one(out_dir / f'boot-signed-{tag}-165hz-full.img', base.SRC_PROD, prod_args, det_sess('prod', prod_args))
    rec_b = sign_one(out_dir / f'boot-signed-{tag}-120hz-pixreg-bench.img', base.SRC_BENCH, bench_args, det_sess('bench', bench_args))
    d = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(native_macho)], text=True)
    ucnt = sum(1 for ln in d.splitlines() if 'ubsan_handle' in ln)
    (out_dir / f'manifest-{tag}.json').write_text(json.dumps({
        'wave': tag, 'ubsan_calls': ucnt,
        'note': 'gb6w87-0ubsan-pure + EldenGpuRuntime_w91 (egdw=0 egds=2, screen_off r3b fix, egds=%u log fix)',
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [rec_p, rec_b],
    }, indent=2), encoding='utf-8')
    print(f'[ALL PASS] {tag} mod_init=824 prelink=30/30 appsync=ON ubsan={ucnt}', flush=True)
    for rec in (rec_p, rec_b):
        print(f'  {rec["file"]} session={rec["session"]} args={rec["args_len"]}B sha={rec["sha256"][:16]}', flush=True)


if __name__ == '__main__':
    main()
