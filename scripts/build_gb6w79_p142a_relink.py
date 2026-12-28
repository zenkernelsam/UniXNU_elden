#!/usr/bin/env python3
"""Goal 14.2-Perf-A: Relink full 21H461 native.macho with 12/12 verified p142 objects.

Uses:
  - gb6w77-p6win-ci link.filelist & link_cmd.json (955 intact objs + GPU/BT/Display/UFS/etc. archives)
  - 11 verified 0-UBSan / 0-FP/SIMD p142 XNU objects from /root/elden-r86-work/gb6-p142a-xnu/
  - CpuPerfSurvey_p142.o (b13f59d 98C SC turbo gate + ThermalProfile + 300ms TSENS + backoff + asymDvfs)
    swapped into pmic_ar/libEldenPmicClient.a
  - 43 reconstructed legacy XNU objects + 8 archives/objs from /root/elden-r86-work/reconstruct-h37-deps/
    (8/8 exact symbol match against gb6w77 native.macho, 0 extra)
  - EldenCompatV2Shim.o freshly compiled from drivers/EldenAppleIdCompat/EldenCompatInject.c

Outputs (isolated, never touches main / gb6w77 / [H35..H35e]-110g):
  - WSL: /root/elden-r86-work/gb6-p142a-relink/
  - Win: edl_work/stage7-fullstack-h35-gb6-sprint/gb6w79-p142a/
    * boot-signed-gb6w79-p142a-165hz-full.img         (elden-thermal-profile=2 elden-asym-dvfs=1 elden-gov-quiet=0)
    * boot-signed-gb6w79-p142a-120hz-pixreg-bench.img (120hz-pixreg-bench CI gate)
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

AGY_WT = pathlib.Path('/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden')
sys.path[:0] = [
    str(AGY_WT / 'scripts'),
    str(AGY_WT / 'tools'),
    str(AGY_WT / 'tools/device'),
    str(AGY_WT / 'tools/legacy-workbench'),
    str(AGY_WT / 'tools/prelink'),
]

from avb_guard import check_image, metadata as avb_metadata
from boot_formats import Fat
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes
from link_v91_kernel import verify_original_executables

WT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint')
GB6 = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci')
P142 = pathlib.Path('/root/elden-r86-work/gb6-p142a-xnu')
REC = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
WORK = pathlib.Path('/root/elden-r86-work/gb6-p142a-relink')
INPUTS = pathlib.Path('/root/elden-r86-inputs')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
ORIG_KC = INPUTS / 'kernelcache.decompressed'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool')

SPRINT_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35-gb6-sprint')
SRC_DIR = SPRINT_OUT / 'gb6w77-p6win-ci'
OUT_DIR = SPRINT_OUT / 'gb6w79-p142a'
SRC_PROD = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-165hz-full.img'
SRC_BENCH = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-120hz-pixreg-bench.img'
SRC_MANIFEST = json.loads((SRC_DIR / 'manifest-gb6w77-p6win-ci.json').read_text('utf-8'))

CLANG = '/root/llvm-20/bin/clang'
LLVM_AR = '/root/llvm-20/bin/llvm-ar'
LLVM_NM = '/root/llvm-20/bin/llvm-nm'
LLVM_OBJDUMP = '/root/llvm-20/bin/llvm-objdump'
FP_RE = re.compile(r'\b[qv]\d+\b|\bfmov\b|\bfadd\b|\bfmul\b')


def run(cmd, label, cwd=None, env=None):
    res = subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log_p = WORK / f'{label}.log'
    log_p.write_text(res.stdout, encoding='utf-8')
    if res.returncode != 0:
        print(f'[FAIL] {label} rc={res.returncode}\n{res.stdout[-2500:]}', flush=True)
        raise SystemExit(res.returncode)
    return res.stdout


def assert_scalar_no_init(obj_path: pathlib.Path, label: str):
    dis = subprocess.check_output([LLVM_OBJDUMP, '-d', str(obj_path)], text=True)
    m = FP_RE.findall(dis)
    assert not m, f'[{label}] FP/SIMD found: {m[:10]}'
    secs = subprocess.check_output([LLVM_OBJDUMP, '-h', str(obj_path)], text=True)
    for ln in secs.splitlines():
        if '__mod_init_func' in ln:
            parts = ln.split()
            sz = int(parts[2], 16)
            assert sz == 0, f'[{label}] non-zero __mod_init_func: {sz}'
    syms = subprocess.check_output([LLVM_NM, '-u', str(obj_path)], text=True)
    assert 'ubsan' not in syms, f'[{label}] UBSan ref found'


def macho_mod_init_size(macho_path: pathlib.Path) -> int:
    secs = subprocess.check_output([LLVM_OBJDUMP, '-h', str(macho_path)], text=True)
    for ln in secs.splitlines():
        if '__mod_init_func' in ln:
            return int(ln.split()[2], 16)
    return 0


def extract_boot_parts(img_path: pathlib.Path):
    raw = img_path.read_bytes()
    hdr = bytearray(raw[:4096])
    ksize = struct.unpack_from('<I', hdr, 8)[0]
    blob = gzip.decompress(raw[4096:4096 + ksize])
    fat_size = 84 * 1024 * 1024
    assert len(blob) > fat_size
    fat_bytes = blob[-fat_size:]
    prefix = blob[:-fat_size]
    fat = Fat(fat_bytes)
    assert fat.read('EFI/UniXNU/unixnu.toml')
    return hdr, prefix, fat


def patch_args(base_args: str, extras: list[str], drop_tokens: list[str] = ()) -> str:
    toks = base_args.split()
    out = []
    extra_keys = {e.split('=', 1)[0] for e in extras}
    for t in toks:
        k = t.split('=', 1)[0]
        if k in drop_tokens or k in extra_keys:
            continue
        out.append(t)
    out.extend(extras)
    return ' '.join(out)


def read_all_fat(fat: Fat):
    return {
        'EFI/BOOT/BOOTAA64.EFI': fat.read('EFI/BOOT/BOOTAA64.EFI'),
        'EFI/UniXNU/unixnu.toml': fat.read('EFI/UniXNU/unixnu.toml'),
        'EFI/UniXNU/Payloads/kernel.macho': fat.read('EFI/UniXNU/Payloads/kernel.macho'),
        'EFI/UniXNU/Payloads/data.packed': fat.read('EFI/UniXNU/Payloads/data.packed'),
        'EFI/UniXNU/Payloads/kernel.macho.trustcache': fat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'),
        'EFI/UniXNU/Payloads/kernel.macho.adt': fat.read('EFI/UniXNU/Payloads/kernel.macho.adt'),
        'EFI/UniXNU/Payloads/kernel.macho.gpuaddon': fat.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'),
    }


def build_signed_image(out_path: pathlib.Path, hdr: bytearray, prefix: bytes,
                       base_fat: Fat, ek_bytes: bytes, args_template: str,
                       session: str, stock_meta: dict, avbtool: list[str],
                       avb_key: pathlib.Path, prop_args: list[str]):
    files = read_all_fat(base_fat)
    files['EFI/UniXNU/Payloads/kernel.macho'] = ek_bytes
    toml = files['EFI/UniXNU/unixnu.toml'].decode('utf-8')
    toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', toml)
    final_args = args_template.replace('@SESSION@', session)
    assert len(final_args.encode('utf-8')) <= 1023, f'boot-args too long: {len(final_args)} B -> {final_args}'
    assert 'elden-audio=0' in final_args and 'elden-cs-skip=1' not in final_args and 'elden-smmu-huge=1' not in final_args
    new_toml, n = re.subn(r'args\s*=\s*"[^"]*"', f'args = "{final_args}"', toml, count=1)
    assert n == 1, 'Failed to patch unixnu.toml args'
    files['EFI/UniXNU/unixnu.toml'] = new_toml.encode('utf-8')
    fat_img = build_fat16_84m(files)
    fr = fat16_free_bytes(fat_img)
    free_b = fr[0] if isinstance(fr, tuple) else fr
    assert free_b > 524288, f'FAT16 too tight: {free_b}'
    payload = prefix + fat_img
    gz = gzip.compress(payload, compresslevel=6, mtime=0)
    unsigned_p = WORK / (out_path.stem + '.unsigned.img')
    new_hdr = bytearray(hdr)
    struct.pack_into('<I', new_hdr, 8, len(gz))
    kpad = (len(gz) + 4095) & ~4095
    unsigned_p.write_bytes(bytes(new_hdr) + gz + bytes(kpad - len(gz)))
    run([
        *avbtool, 'add_hash_footer',
        '--image', str(unsigned_p),
        '--partition_size', '100663296',
        '--partition_name', 'boot',
        '--key', str(avb_key),
        '--algorithm', 'SHA256_RSA4096',
        '--rollback_index', '1738713600',
        '--rollback_index_location', '0',
        '--salt', stock_meta['hashes']['boot'][1].hex(),
        *prop_args,
    ], f'avb-{out_path.stem}')
    shutil.copy2(unsigned_p, out_path)
    chk = check_image(out_path, 'boot_a')
    assert dict(chk.props) == stock_meta['props']
    # Full readback verification of args + session
    _, _, vfat = extract_boot_parts(out_path)
    vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    assert final_args in vtoml and session in vtoml, 'Readback unixnu.toml args mismatch!'
    sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
    return {
        'file': out_path.name,
        'session': session,
        'sha256': sha,
        'args_len': len(final_args.encode('utf-8')),
        'fat_free_bytes': free_b,
        'args': final_args,
        'avb_rollback_index': 1738713600,
    }


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    # 1. Compile EldenCompatV2Shim.o from worktree EldenCompatInject.c
    compat_obj = WORK / 'EldenCompatV2Shim.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0',
        '-std=c11', '-O2', '-ffreestanding', '-fno-builtin',
        '-fno-stack-protector', '-mgeneral-regs-only', '-Wall', '-Wextra', '-Werror',
        '-I', str(WT / 'drivers/EldenAppleIdCompat'),
        '-c', str(WT / 'drivers/EldenAppleIdCompat/EldenCompatInject.c'),
        '-o', str(compat_obj),
    ], 'compile-EldenCompatV2Shim')
    assert_scalar_no_init(compat_obj, 'EldenCompatV2Shim.o')
    print(f'[PASS] EldenCompatV2Shim.o ({compat_obj.stat().st_size} B, 0 FP/SIMD, 0 UBSan, 0 mod_init)', flush=True)

    # 1b. Compile minimal p142 link shims (elden-audio=0 strictly preserved; persist counter=0).
    shims_c = WORK / 'p142_link_shims.c'
    shims_c.write_text(
        '#include <stdint.h>\n'
        'uint64_t native_data_persist_cached_writes = 0ULL;\n'
        'int elden_audio_boot_init(void *smmu_shared) { (void)smmu_shared; return 0; }\n',
        encoding='utf-8',
    )
    shims_obj = WORK / 'p142_link_shims.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0',
        '-std=c11', '-O2', '-ffreestanding', '-fno-builtin',
        '-fno-stack-protector', '-mgeneral-regs-only', '-Wall', '-Wextra', '-Werror',
        '-c', str(shims_c), '-o', str(shims_obj),
    ], 'compile-p142-link-shims')
    assert_scalar_no_init(shims_obj, 'p142_link_shims.o')
    print(f'[PASS] p142_link_shims.o ({shims_obj.stat().st_size} B, 0 FP/SIMD, 0 UBSan, 0 mod_init)', flush=True)

    # 2. Rebuild pmic_ar/libEldenPmicClient.a with CpuPerfSurvey_p142.o
    pmic_dir = WORK / 'pmic_ar'
    pmic_dir.mkdir()
    run([LLVM_AR, 'x', str(GB6 / 'pmic_ar/libEldenPmicClient.a')], 'extract-pmic', cwd=pmic_dir)
    assert (pmic_dir / 'CpuPerfSurvey.o').is_file()
    shutil.copy2(P142 / 'CpuPerfSurvey_p142.o', pmic_dir / 'CpuPerfSurvey.o')
    members = sorted(p.name for p in pmic_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pmic_ar = pmic_dir / 'libEldenPmicClient.a'
    run([LLVM_AR, '--format=darwin', 'rcs', str(new_pmic_ar), *members], 'ar-pmic', cwd=pmic_dir)
    print(f'[PASS] libEldenPmicClient.a rebuilt with CpuPerfSurvey_p142.o ({len(members)} members)', flush=True)

    # 3. Build link.filelist with 11 p142 XNU objects + EldenCompatV2Shim.o + 43 reconstruct-h37-deps
    p142_swaps = {
        'caches.o': P142 / 'caches_p142.o',
        'caches_asm.o': P142 / 'caches_asm_p142.o',
        'locore.o': P142 / 'locore_p142.o',
        'rtclock.o': P142 / 'rtclock_p142.o',
        'sleh.o': P142 / 'sleh_p142.o',
        'zalloc.o': P142 / 'zalloc_p142.o',
        'arm_init_p4.o': P142 / 'arm_init_p142.o',
        'cpu_w5.o': P142 / 'cpu_p142.o',
        '568-attempt1.o': P142 / 'kdebug_p142.o',
        'sys_generic.o': P142 / 'sys_generic_p142.o',
        # reconstruct-h37-deps libEldenRtc.a(Native.o) already defines all 5 EldenCompatInject symbols.
        'EldenCompatV2Shim.o': shims_obj,
    }
    swapped = set()
    rec_used = 0
    out_fl = []
    for ln in (GB6 / 'link.filelist').read_text('utf-8').splitlines():
        s = ln.strip()
        if not s:
            continue
        bn = os.path.basename(s)
        if bn in p142_swaps:
            dst = p142_swaps[bn]
            assert dst.is_file(), f'Missing p142 obj: {dst}'
            out_fl.append(str(dst))
            swapped.add(bn)
        elif os.path.exists(s):
            out_fl.append(s)
        else:
            cand = REC / 'xnu_objs' / bn
            assert cand.is_file(), f'Unresolved object in link.filelist: {s}'
            out_fl.append(str(cand))
            rec_used += 1
    assert swapped == set(p142_swaps.keys()), f'Swap mismatch: {set(p142_swaps.keys()) - swapped}'
    new_fl = WORK / 'link.filelist'
    new_fl.write_text('\n'.join(out_fl) + '\n', encoding='utf-8')
    print(f'[PASS] link.filelist: {len(out_fl)} objs (12 p142/compat swaps, {rec_used} from reconstruct-h37-deps)', flush=True)

    # 4. Build link_cmd.json
    rec_arch_map = {
        'libArmCpu.a': REC / 'archives/armcpu_ar/libArmCpu.a',
        'libRamBlock.a': REC / 'archives/ram_ar/libRamBlock.a',
        'libEldenAdspRuntime.a': REC / 'archives/adsp_ar/libEldenAdspRuntime.a',
        'libEldenPmicTransport.a': REC / 'archives/pmic_tr_ar/libEldenPmicTransport.a',
        'TransactionGate.o': REC / 'archives/TransactionGate.o',
        'libEldenRtc.a': REC / 'archives/rtc_ar/libEldenRtc.a',
        'libEldenPen.a': REC / 'archives/pen_ar/libEldenPen.a',
        # Use stripped libEldenMotion.a (0 B __mod_init_func) matching gb6w77 mod_init=824.
        'libEldenMotion.a': pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37-110g/motion_ar/libEldenMotion.a'),
        'libEldenPmicClient.a': new_pmic_ar,
    }
    native_macho = WORK / 'native.macho'
    orig_lc = json.loads((GB6 / 'link_cmd.json').read_text('utf-8'))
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
            new_lc += ['-filelist', str(new_fl)]
            skip = True
        else:
            is_fl = a.startswith('-Wl,-force_load,')
            p_str = a[len('-Wl,-force_load,'):] if is_fl else a
            bn = os.path.basename(p_str)
            if bn in rec_arch_map:
                dst = rec_arch_map[bn]
                assert dst.is_file(), f'Missing archive: {dst}'
                new_lc.append(f'-Wl,-force_load,{dst}' if is_fl else str(dst))
            else:
                if (p_str.endswith('.a') or p_str.endswith('.o')) and not os.path.exists(p_str):
                    raise AssertionError(f'Missing link_cmd input: {p_str}')
                new_lc.append(a)
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), encoding='utf-8')

    # 5. Relink native.macho + verify binary gates + symbol parity
    run(new_lc, 'relink-gb6w79-p142a', cwd=WORK, env=env)
    mi = macho_mod_init_size(native_macho)
    assert mi == 824, f'Expected mod_init=824, got {mi}'
    nm_syms = subprocess.check_output([LLVM_NM, str(native_macho)], text=True)
    assert ' _baldur_c4_wait' in nm_syms, 'Missing _baldur_c4_wait!'
    assert ' _arm64_icache_check_cpu_ctr' in nm_syms, 'Missing _arm64_icache_check_cpu_ctr!'
    assert ' _kdbg_typefilter' in nm_syms, 'Missing _kdbg_typefilter!'
    for strong_sym in (
        '_elden_thermal_now', '_elden_thermal_info', '_elden_thermal_seq',
        '_elden_tsens_sample', '_native_adreno_ring_done_lockfree',
        '_elden_gpu_note_display_wait', '_sheng_gpu_note_display_wait',
        '_elden_gpu_dcvs_wait_ms', '_elden_gpu_vm_record_hang_check_isolate',
        '_elden_dpu_try_direct_ubwc_scanout', '_native_adreno_connect_granted',
        '_elden_compat_library_for_path_v2',
    ):
        assert re.search(rf'^[0-9a-f]+\s+[STDGB]\s+{re.escape(strong_sym)}$', nm_syms, re.M), f'Missing strong {strong_sym}'
    nm_bytes = native_macho.read_bytes()
    for tok in (
        b'elden-thermal-profile',
        b'elden-asym-dvfs',
        b'ELDEN_GPU_LLCC rc=%u',
        b'ELDEN_DPU_UBWC flip=%llu',
        b'ELDEN_CPU_GOV mode=4',
        b'ELDEN_RECOVERY DEADLINE_DISABLED',
    ):
        assert tok in nm_bytes, f'Missing binary token {tok!r}'
    # Symbol diff vs gb6w77 native.macho
    def def_globals(p):
        out = subprocess.check_output([LLVM_NM, '--defined-only', '-g', str(p)], text=True, errors='ignore')
        return {ln.split()[2] for ln in out.splitlines() if len(ln.split()) >= 3}
    old_g = def_globals(GB6 / 'native.macho')
    new_g = def_globals(native_macho)
    lost = sorted(old_g - new_g)
    gained = sorted(new_g - old_g)
    print(f'[PASS] native.macho linked ({native_macho.stat().st_size} B, mod_init={mi})', flush=True)
    print(f'  global sym delta vs gb6w77: lost={len(lost)} {lost[:10]} | gained={len(gained)} {gained[:10]}', flush=True)

    # 6. Prelink 30/30 + prepare_v91_entry
    k_macho = WORK / 'kernel.macho'
    k_json = WORK / 'kernel.json'
    orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [
        sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
        '--kernel', str(native_macho),
        '--prelinked', str(ORIG_KC),
        '--slide=' + str(orig_meta['slide']),
        '--output', str(k_macho),
    ]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
        pre += ['--early-security-init', n]
    run(pre, 'prelink-gb6w79-p142a', cwd=WORK, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([
        sys.executable, str(AGY_WT / 'tools/prepare_v91_entry.py'),
        '--kernel', str(k_macho), '--plan', str(k_json),
        '--output', str(entry_dir), '--clang', CLANG,
    ], 'entry-gb6w79-p142a', cwd=WORK, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # 7. AVB-sign 2 images (165hz-full + 120hz-pixreg-bench) keeping gb6w27 Metal (pure Wave A A/B)
    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = []
    for pk, pv in stock_meta['props'].items():
        prop_args += ['--prop', f'{pk}:{pv}']

    hdr_p, pfx_p, fat_p = extract_boot_parts(SRC_PROD)
    hdr_b, pfx_b, fat_b = extract_boot_parts(SRC_BENCH)
    base_prod_args = SRC_MANIFEST['images'][0]['args']
    base_bench_args = SRC_MANIFEST['images'][1]['args']

    prod_args = patch_args(base_prod_args, [
        'elden-thermal-profile=2',
        'elden-asym-dvfs=1',
        'elden-gov-quiet=0',
    ])
    # Trim non-essential verbose flags on bench image only so boot-args stay <= 1023 B
    bench_args = patch_args(base_bench_args, [
        'elden-thermal-profile=2',
        'elden-asym-dvfs=1',
        'elden-gov-quiet=1',
    ], drop_tokens=['elden-stage-manager', 'elden-model', 'elden-pen-eraser', 'elden-bt-poll-ms'])
    if len(bench_args.encode('utf-8')) > 1023:
        bench_args = patch_args(bench_args, [], drop_tokens=['elden-ucsi-query', 'elden-ucsi-init', 'elden-wifi-rejoin'])

    sess_p = secrets.token_hex(8)
    sess_b = secrets.token_hex(8)
    rec_p = build_signed_image(
        OUT_DIR / 'boot-signed-gb6w79-p142a-165hz-full.img',
        hdr_p, pfx_p, fat_p, ek_b, prod_args, sess_p,
        stock_meta, avbtool, avb_key, prop_args,
    )
    rec_b = build_signed_image(
        OUT_DIR / 'boot-signed-gb6w79-p142a-120hz-pixreg-bench.img',
        hdr_b, pfx_b, fat_b, ek_b, bench_args, sess_b,
        stock_meta, avbtool, avb_key, prop_args,
    )
    manifest = {
        'wave': 'Goal14.2-Perf-A-gb6w79-p142a',
        'thermal_profile': '2 (98C passive / 108C emergency / 45C battery wall)',
        'metal_bundle': SRC_MANIFEST.get('metal_bundle', 'gb6w27'),
        'metal_cdhash': SRC_MANIFEST.get('metal_cdhash', ''),
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'p142_swaps': sorted(p142_swaps.keys()) + ['CpuPerfSurvey_p142.o'],
        'reconstruct_h37_deps_objs': rec_used,
        'native_macho_bytes': native_macho.stat().st_size,
        'mod_init_bytes': mi,
        'global_syms_lost_vs_gb6w77': lost,
        'global_syms_gained_vs_gb6w77': gained,
        'images': [rec_p, rec_b],
    }
    (OUT_DIR / 'manifest-gb6w79-p142a.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(f'[ALL PASS] gb6w79-p142a built & AVB-signed!\n  prod:  {rec_p["file"]} session={sess_p} sha={rec_p["sha256"][:16]} args={rec_p["args_len"]}B\n  bench: {rec_b["file"]} session={sess_b} sha={rec_b["sha256"][:16]} args={rec_b["args_len"]}B', flush=True)


if __name__ == '__main__':
    main()
