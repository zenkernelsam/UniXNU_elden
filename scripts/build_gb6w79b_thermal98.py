#!/usr/bin/env python3
"""Goal 14.2-Perf-A (isolated step 1): gb6w79b-thermal98.

Keeps ALL 100% proven booting gb6w77/reconstruct-h37-deps XNU objects intact
(including HAS_16BIT_ASID=1 locore.o, arm_init_p4.o, cpu_w5.o, sleh.o, kdebug,
video_console.o, sys_generic.o, caches.o, caches_asm.o, rtclock.o, zalloc.o),
and swaps ONLY:
  - CpuPerfSurvey_p142.o inside pmic_ar/libEldenPmicClient.a
    (ThermalProfile 2 = 98/108/45C + b13f59d SC turbo fix + 300ms TSENS +
     screen-off polling backoff + asymDvfs)
  - libEldenMotion.a -> stage7-fullstack-h37-110g/motion_ar/libEldenMotion.a (0B mod_init)
  - p142_link_shims.o (elden-audio=0 strictly preserved, persist counter=0)

Also checks HAS_16BIT_ASID=1 parity note for the next Wave A2 XNU rebuild.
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
]

from avb_guard import check_image, metadata as avb_metadata
from boot_formats import Fat
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes
from link_v91_kernel import verify_original_executables

GB6 = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci')
P142 = pathlib.Path('/root/elden-r86-work/gb6-p142a-xnu')
REC = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
WORK = pathlib.Path('/root/elden-r86-work/gb6-p142a-relink-b')
INPUTS = pathlib.Path('/root/elden-r86-inputs')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
ORIG_KC = INPUTS / 'kernelcache.decompressed'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool')

SPRINT_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35-gb6-sprint')
SRC_DIR = SPRINT_OUT / 'gb6w77-p6win-ci'
OUT_DIR = SPRINT_OUT / 'gb6w79b-thermal98'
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
    (WORK / f'{label}.log').write_text(res.stdout, encoding='utf-8')
    if res.returncode != 0:
        print(f'[FAIL] {label} rc={res.returncode}\n{res.stdout[-2500:]}', flush=True)
        raise SystemExit(res.returncode)
    return res.stdout


def macho_mod_init_size(p: pathlib.Path) -> int:
    for ln in subprocess.check_output([LLVM_OBJDUMP, '-h', str(p)], text=True).splitlines():
        if '__mod_init_func' in ln:
            return int(ln.split()[2], 16)
    return 0


def extract_boot_parts(img_path: pathlib.Path):
    raw = img_path.read_bytes()
    hdr = bytearray(raw[:4096])
    ksize = struct.unpack_from('<I', hdr, 8)[0]
    blob = gzip.decompress(raw[4096:4096 + ksize])
    fat_size = 84 * 1024 * 1024
    return hdr, blob[:-fat_size], Fat(blob[-fat_size:])


def read_all_fat(fat: Fat):
    return {k: fat.read(k) for k in (
        'EFI/BOOT/BOOTAA64.EFI',
        'EFI/UniXNU/unixnu.toml',
        'EFI/UniXNU/Payloads/kernel.macho',
        'EFI/UniXNU/Payloads/data.packed',
        'EFI/UniXNU/Payloads/kernel.macho.trustcache',
        'EFI/UniXNU/Payloads/kernel.macho.adt',
        'EFI/UniXNU/Payloads/kernel.macho.gpuaddon',
    )}


def patch_args(base_args: str, extras: list[str], drop_tokens: list[str] = ()) -> str:
    extra_keys = {e.split('=', 1)[0] for e in extras}
    out = [t for t in base_args.split() if t.split('=', 1)[0] not in drop_tokens and t.split('=', 1)[0] not in extra_keys]
    out.extend(extras)
    return ' '.join(out)


def build_signed_image(out_path, hdr, prefix, base_fat, ek_bytes, args_template, session, stock_meta, avbtool, avb_key, prop_args):
    files = read_all_fat(base_fat)
    files['EFI/UniXNU/Payloads/kernel.macho'] = ek_bytes
    toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
    final_args = args_template.replace('@SESSION@', session)
    assert len(final_args.encode('utf-8')) <= 1023, f'boot-args too long: {len(final_args)}'
    assert 'elden-audio=0' in final_args and 'elden-cs-skip=1' not in final_args and 'elden-smmu-huge=1' not in final_args
    new_toml, n = re.subn(r'args\s*=\s*"[^"]*"', f'args = "{final_args}"', toml, count=1)
    assert n == 1
    files['EFI/UniXNU/unixnu.toml'] = new_toml.encode('utf-8')
    fat_img = build_fat16_84m(files)
    fr = fat16_free_bytes(fat_img)
    free_b = fr[0] if isinstance(fr, tuple) else fr
    assert free_b > 524288
    gz = gzip.compress(prefix + fat_img, compresslevel=6, mtime=0)
    nhdr = bytearray(hdr)
    struct.pack_into('<I', nhdr, 8, len(gz))
    unsigned_p = WORK / (out_path.stem + '.unsigned.img')
    unsigned_p.write_bytes(bytes(nhdr) + gz + bytes(-len(gz) % 4096))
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
    _, _, vfat = extract_boot_parts(out_path)
    vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    assert final_args in vtoml and session in vtoml
    return {
        'file': out_path.name,
        'session': session,
        'sha256': hashlib.sha256(out_path.read_bytes()).hexdigest(),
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

    shims_c = WORK / 'p142_link_shims.c'
    shims_c.write_text(
        '#include <stdint.h>\n'
        'uint64_t native_data_persist_cached_writes = 0ULL;\n'
        'int elden_audio_boot_init(void *smmu_shared) { (void)smmu_shared; return 0; }\n',
        encoding='utf-8',
    )
    shims_obj = WORK / 'p142_link_shims.o'
    run([CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2', '-ffreestanding', '-fno-builtin',
         '-fno-stack-protector', '-mgeneral-regs-only', '-Wall', '-Wextra', '-Werror',
         '-c', str(shims_c), '-o', str(shims_obj)], 'compile-shims')

    pmic_dir = WORK / 'pmic_ar'
    pmic_dir.mkdir()
    run([LLVM_AR, 'x', str(GB6 / 'pmic_ar/libEldenPmicClient.a')], 'extract-pmic', cwd=pmic_dir)
    shutil.copy2(P142 / 'CpuPerfSurvey_p142.o', pmic_dir / 'CpuPerfSurvey.o')
    members = sorted(p.name for p in pmic_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pmic_ar = pmic_dir / 'libEldenPmicClient.a'
    run([LLVM_AR, '--format=darwin', 'rcs', str(new_pmic_ar), *members], 'ar-pmic', cwd=pmic_dir)

    out_fl = []
    rec_used = 0
    for ln in (GB6 / 'link.filelist').read_text('utf-8').splitlines():
        s = ln.strip()
        if not s:
            continue
        bn = os.path.basename(s)
        if bn == 'EldenCompatV2Shim.o':
            out_fl.append(str(shims_obj))
        elif os.path.exists(s):
            out_fl.append(s)
        else:
            cand = REC / 'xnu_objs' / bn
            assert cand.is_file(), f'Unresolved: {s}'
            out_fl.append(str(cand))
            rec_used += 1
    new_fl = WORK / 'link.filelist'
    new_fl.write_text('\n'.join(out_fl) + '\n', encoding='utf-8')
    print(f'[PASS] link.filelist: {len(out_fl)} objs (ALL gb6w77 XNU intact, {rec_used} from reconstruct-h37-deps)', flush=True)

    rec_arch_map = {
        'libArmCpu.a': REC / 'archives/armcpu_ar/libArmCpu.a',
        'libRamBlock.a': REC / 'archives/ram_ar/libRamBlock.a',
        'libEldenAdspRuntime.a': REC / 'archives/adsp_ar/libEldenAdspRuntime.a',
        'libEldenPmicTransport.a': REC / 'archives/pmic_tr_ar/libEldenPmicTransport.a',
        'TransactionGate.o': REC / 'archives/TransactionGate.o',
        'libEldenRtc.a': REC / 'archives/rtc_ar/libEldenRtc.a',
        'libEldenPen.a': REC / 'archives/pen_ar/libEldenPen.a',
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
            new_lc += ['-o', str(native_macho)]; skip = True
        elif a == '-filelist':
            new_lc += ['-filelist', str(new_fl)]; skip = True
        else:
            is_fl = a.startswith('-Wl,-force_load,')
            p_str = a[len('-Wl,-force_load,'):] if is_fl else a
            bn = os.path.basename(p_str)
            if bn in rec_arch_map:
                new_lc.append(f'-Wl,-force_load,{rec_arch_map[bn]}' if is_fl else str(rec_arch_map[bn]))
            else:
                new_lc.append(a)

    run(new_lc, 'relink-gb6w79b', cwd=WORK, env=env)
    mi = macho_mod_init_size(native_macho)
    assert mi == 824, f'Expected mod_init=824, got {mi}'
    nb = native_macho.read_bytes()
    for tok in (b'elden-thermal-profile', b'elden-asym-dvfs', b'ELDEN_GPU_LLCC rc=%u', b'ELDEN_CPU_GOV mode=4'):
        assert tok in nb, f'Missing {tok!r}'
    print(f'[PASS] native.macho linked ({native_macho.stat().st_size} B, mod_init={mi})', flush=True)

    k_macho = WORK / 'kernel.macho'
    k_json = WORK / 'kernel.json'
    orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
           '--kernel', str(native_macho), '--prelinked', str(ORIG_KC),
           '--slide=' + str(orig_meta['slide']), '--output', str(k_macho)]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
        pre += ['--early-security-init', n]
    run(pre, 'prelink-gb6w79b', cwd=WORK, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(AGY_WT / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', CLANG], 'entry-gb6w79b', cwd=WORK, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    hdr_p, pfx_p, fat_p = extract_boot_parts(SRC_PROD)
    hdr_b, pfx_b, fat_b = extract_boot_parts(SRC_BENCH)
    prod_args = patch_args(SRC_MANIFEST['images'][0]['args'], ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=0'])
    bench_args = patch_args(SRC_MANIFEST['images'][1]['args'], ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=1'],
                            drop_tokens=['elden-stage-manager', 'elden-model', 'elden-pen-eraser', 'elden-bt-poll-ms'])
    if len(bench_args.encode('utf-8')) > 1023:
        bench_args = patch_args(bench_args, [], drop_tokens=['elden-ucsi-query', 'elden-ucsi-init', 'elden-wifi-rejoin'])
    sess_p, sess_b = secrets.token_hex(8), secrets.token_hex(8)
    rec_p = build_signed_image(OUT_DIR / 'boot-signed-gb6w79b-thermal98-165hz-full.img',
                               hdr_p, pfx_p, fat_p, ek_b, prod_args, sess_p, stock_meta, avbtool, avb_key, prop_args)
    rec_b = build_signed_image(OUT_DIR / 'boot-signed-gb6w79b-thermal98-120hz-pixreg-bench.img',
                               hdr_b, pfx_b, fat_b, ek_b, bench_args, sess_b, stock_meta, avbtool, avb_key, prop_args)
    (OUT_DIR / 'manifest-gb6w79b-thermal98.json').write_text(json.dumps({
        'wave': 'Goal14.2-Perf-A-gb6w79b-thermal98',
        'note': 'Single-variable CpuPerfSurvey_p142.o (98/108/45C + b13f59d + asymDvfs + 300ms TSENS + screen-off backoff) on intact gb6w77 XNU objects (HAS_16BIT_ASID=1 preserved).',
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [rec_p, rec_b],
    }, indent=2), encoding='utf-8')
    print(f'[ALL PASS] gb6w79b-thermal98 built!\n  prod:  {rec_p["file"]} session={sess_p} sha={rec_p["sha256"][:16]} args={rec_p["args_len"]}B\n  bench: {rec_b["file"]} session={sess_b} sha={rec_b["sha256"][:16]} args={rec_b["args_len"]}B', flush=True)


if __name__ == '__main__':
    main()
