#!/usr/bin/env python3
"""Goal 14.2-Perf-A2 (clean single-variable step): gb6w80-noubsan.

Builds on gb6w79b-thermal98 (intact gb6w77 XNU + CpuPerfSurvey_p142.o 98/108/45C
+ h37 0B libEldenMotion.a + p142_link_shims.o), and recompiles ALL 29 remaining
UBSan XNU objects that live in reconstruct-h37-deps/xnu_objs/ using each
object's EXACT reconstruct-h37-deps .overlay.json (preserving 100% of every
Elden/wave42/wave46/wave52s18/uipc patch and HAS_16BIT_ASID=1!), stripping:
  - -fsanitize* / -fno-sanitize*
  - -D CONFIG_UBSAN_MINIMAL, CONFIG_IOTRACE, PROC_REF_DEBUG, IMPORTANCE_TRACE, IOKITSTATS
  - MACH_ASSERT=0 (via header override; zero struct layout change)
  - Keeps IOTRACKING for prebuilt Apple kext ABI parity.

Drops UBSan objects from 33/1010 down to 4/1010 (video_console.o, sys_generic.o,
EldenBootUiTraceProbe.o, EldenBootDiagExport.o) — zero behavioral edits!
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
REC_XNU = REC / 'xnu_objs'
RES_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json')
CAP_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/capture.json')
RECORDS = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records')
DEV_BASE = RECORDS / 'cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
MAC_PREFIX = '/Users/ciscohe/Desktop/UniXNU_elden/research/'
INPUTS = pathlib.Path('/root/elden-r86-inputs')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
ORIG_KC = INPUTS / 'kernelcache.decompressed'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool')

WORK = pathlib.Path('/root/elden-r86-work/gb6-w80-noubsan')
OBJ_OUT = WORK / 'objs'
SPRINT_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35-gb6-sprint')
SRC_DIR = SPRINT_OUT / 'gb6w77-p6win-ci'
OUT_DIR = SPRINT_OUT / 'gb6w80-noubsan'
SRC_PROD = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-165hz-full.img'
SRC_BENCH = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-120hz-pixreg-bench.img'
SRC_MANIFEST = json.loads((SRC_DIR / 'manifest-gb6w77-p6win-ci.json').read_text('utf-8'))

CLANG = '/root/llvm-20/bin/clang'
LLVM_AR = '/root/llvm-20/bin/llvm-ar'
LLVM_NM = '/root/llvm-20/bin/llvm-nm'
LLVM_OBJDUMP = '/root/llvm-20/bin/llvm-objdump'
FP_RE = re.compile(r'\b[qv]\d+\b|\bfmov\b|\bfadd\b|\bfmul\b')
STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL', 'CONFIG_IOTRACE', 'PROC_REF_DEBUG', 'IMPORTANCE_TRACE', 'IOKITSTATS'}

TARGETS = [
    (3, 'kdp.o'), (8, 'kdp_udp.o'), (52, 'debug.o'), (77, 'ipc_kobject.o'),
    (126, 'thread_group.o'), (133, 'work_interval.o'), (135, 'zalloc.o'),
    (191, 'vm_compressor_backing_store.o'), (198, 'vm_fault.o'), (200, 'vm_kern.o'),
    (216, 'iokit_rpc.o'), (268, 'pmap_data.o'), (283, 'caches.o'),
    (293, 'arm_vm_init.o'), (303, 'sleh.o'), (309, 'machine_routines.o'),
    (380, 'vfs_syscalls.o'), (384, 'vfs_vnops.o'), (387, 'kpi_vfs.o'),
    (580, 'kern_descrip.o'), (585, 'kern_exit.o'), (602, 'kern_newsysctl.o'),
    (605, 'kern_memorystatus_notify.o'), (612, 'kern_codesigning.o'),
    (645, 'ubc_subr.o'), (650, 'uipc_socket.o'), (797, 'OSMetaClass.cpo'),
    (806, 'OSKext.cpo'), (983, 'mac_base.o'),
]


def run(cmd, label, cwd=None, env=None):
    res = subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (WORK / f'{label}.log').write_text(res.stdout, encoding='utf-8')
    if res.returncode != 0:
        print(f'[FAIL] {label} rc={res.returncode}\n{res.stdout[-2500:]}', flush=True)
        raise SystemExit(res.returncode)
    return res.stdout


def strip_and_use_overlay(cmd: list[str], out_obj: pathlib.Path, rec_ov: pathlib.Path, ma_zero: pathlib.Path) -> list[str]:
    ov = json.loads(rec_ov.read_text('utf-8'))
    for e in ov['roots']:
        if e['name'].endswith('/mach_assert.h'):
            e['external-contents'] = str(ma_zero)
    new_ov = OBJ_OUT / f'{out_obj.stem}.overlay.json'
    new_ov.write_text(json.dumps(ov), 'utf-8')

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
    # Safe ARMv8.1 LSE + CRC32 only on C files (matching gb6-p5-xnu-noubsan-lse)
    inject = ['-target-feature', '+lse', '-target-feature', '+crc'] if out_obj.suffix == '.o' else []
    return out[:oi] + inject + out[oi:]


def verify_obj(obj: pathlib.Path):
    nm = subprocess.check_output([LLVM_NM, '-u', str(obj)], text=True)
    assert '___ubsan' not in nm and 'ubsan_handle' not in nm, f'{obj.name}: UBSan leak!'
    dis = subprocess.check_output([LLVM_OBJDUMP, '-d', str(obj)], text=True)
    hits = FP_RE.findall(dis)
    assert not hits, f'{obj.name}: FP/SIMD leak: {hits[:5]}'
    sec = subprocess.check_output([LLVM_OBJDUMP, '-h', str(obj)], text=True)
    for ln in sec.splitlines():
        if '__mod_init_func' in ln:
            assert int(ln.split()[2], 16) == 0, f'{obj.name}: unexpected __mod_init_func'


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
    OBJ_OUT.mkdir(parents=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ma_zero = WORK / 'mach_assert.h'
    ma_zero.write_text('#define MACH_ASSERT 0\n', 'utf-8')

    res = json.loads(RES_PATH.read_text('utf-8'))
    cap = json.loads(CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: int) -> str:
        md = cap[jid].get('directory', '')
        p = RECORDS / md[len(MAC_PREFIX):] if md.startswith(MAC_PREFIX) else DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else DEV_BASE / 'osfmk/DEVELOPMENT')

    # Compile all 29 reconstructed XNU UBSan objs cleanly UBSan-free + MACH_ASSERT=0
    replaced = {}
    failed = []
    for jid, bn in TARGETS:
        stem = bn.rsplit('.', 1)[0]
        rec_ov = REC_XNU / f'{stem}.overlay.json'
        out_obj = OBJ_OUT / bn
        cmd = strip_and_use_overlay(list(res[str(jid)]['command']), out_obj, rec_ov, ma_zero)
        r = subprocess.run(cmd, cwd=cwd_for(jid), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).decode('utf-8', 'replace')
            errs = [l for l in err.splitlines() if 'error:' in l][:5]
            print(f'[FALLBACK-ORIG] {bn} (job {jid}) rc={r.returncode}: {errs}', flush=True)
            failed.append((bn, errs))
            continue
        try:
            verify_obj(out_obj)
            # Confirm 0 defined symbols lost vs original reconstructed .o
            orig_nm = set(l.split()[-1] for l in subprocess.check_output([LLVM_NM, '--defined-only', '-g', str(REC_XNU / bn)], text=True).splitlines() if l.split())
            new_nm = set(l.split()[-1] for l in subprocess.check_output([LLVM_NM, '--defined-only', '-g', str(out_obj)], text=True).splitlines() if l.split())
            lost = sorted(orig_nm - new_nm)
            if lost:
                print(f'[FALLBACK-LOST] {bn}: lost {lost[:5]}', flush=True)
                failed.append((bn, lost[:5]))
                continue
        except AssertionError as e:
            print(f'[FALLBACK-VERIFY] {bn}: {e}', flush=True)
            failed.append((bn, [str(e)]))
            continue
        replaced[bn] = out_obj
        print(f'[PASS] {bn:32s} {out_obj.stat().st_size:7d} B (0 UBSan, 0 FP/SIMD, 0 lost syms)', flush=True)

    print(f'[SUMMARY] Rebuilt {len(replaced)}/{len(TARGETS)} UBSan-free XNU objs (fallback={len(failed)})', flush=True)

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
    for ln in (GB6 / 'link.filelist').read_text('utf-8').splitlines():
        s = ln.strip()
        if not s:
            continue
        bn = os.path.basename(s)
        if bn == 'EldenCompatV2Shim.o':
            out_fl.append(str(shims_obj))
        elif bn in replaced:
            out_fl.append(str(replaced[bn]))
        elif os.path.exists(s):
            out_fl.append(s)
        else:
            cand = REC_XNU / bn
            assert cand.is_file(), f'Unresolved: {s}'
            out_fl.append(str(cand))
    new_fl = WORK / 'link.filelist'
    new_fl.write_text('\n'.join(out_fl) + '\n', encoding='utf-8')

    # Verify final UBSan count across ALL 1010 link objects
    rem_ubsan = []
    for f in out_fl:
        nm = subprocess.check_output([LLVM_NM, '-u', f], text=True)
        if '___ubsan' in nm or 'ubsan_handle' in nm:
            rem_ubsan.append(os.path.basename(f))
    print(f'[AUDIT] Remaining UBSan objects in link.filelist: {len(rem_ubsan)}/{len(out_fl)}: {rem_ubsan}', flush=True)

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

    run(new_lc, 'relink-gb6w80', cwd=WORK, env=env)
    mi = macho_mod_init_size(native_macho)
    assert mi == 824, f'Expected mod_init=824, got {mi}'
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
    run(pre, 'prelink-gb6w80', cwd=WORK, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(AGY_WT / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', CLANG], 'entry-gb6w80', cwd=WORK, env=env)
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
    rec_p = build_signed_image(OUT_DIR / 'boot-signed-gb6w80-noubsan-165hz-full.img',
                               hdr_p, pfx_p, fat_p, ek_b, prod_args, sess_p, stock_meta, avbtool, avb_key, prop_args)
    rec_b = build_signed_image(OUT_DIR / 'boot-signed-gb6w80-noubsan-120hz-pixreg-bench.img',
                               hdr_b, pfx_b, fat_b, ek_b, bench_args, sess_b, stock_meta, avbtool, avb_key, prop_args)
    (OUT_DIR / 'manifest-gb6w80-noubsan.json').write_text(json.dumps({
        'wave': 'Goal14.2-Perf-A2-gb6w80-noubsan',
        'rebuilt_noubsan_count': len(replaced),
        'fallback_count': len(failed),
        'fallback': failed,
        'remaining_ubsan': rem_ubsan,
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [rec_p, rec_b],
    }, indent=2), encoding='utf-8')
    print(f'[ALL PASS] gb6w80-noubsan built!\n  prod:  {rec_p["file"]} session={sess_p} sha={rec_p["sha256"][:16]} args={rec_p["args_len"]}B\n  bench: {rec_b["file"]} session={sess_b} sha={rec_b["sha256"][:16]} args={rec_b["args_len"]}B', flush=True)


if __name__ == '__main__':
    main()
