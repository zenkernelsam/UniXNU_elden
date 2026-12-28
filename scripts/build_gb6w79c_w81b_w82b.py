#!/usr/bin/env python3
"""Rebuild gb6w79c-thermal98, gb6w81b-p142a-clean, and gb6w82b-fasttrap with
appsync_trust_user_code() restored in ubc_subr.c (fixes AMFI unsuitable CT policy 0
on Geekbench 6 / smoba introduced when reconstruct-h37-deps ubc_subr.c omitted the hook).
Also replaces ALL @SESSION@ placeholders in unixnu.toml (fixes basic-off cosmetic leftover).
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

WT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint')
GB6 = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci')
P142 = pathlib.Path('/root/elden-r86-work/gb6-p142a-xnu')
REC = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
REC_XNU = REC / 'xnu_objs'
W81 = pathlib.Path('/root/elden-r86-work/gb6-w81-clean')
RES_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json')
CAP_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/capture.json')
RECORDS = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records')
DEV_BASE = RECORDS / 'cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
MAC_PREFIX = '/Users/ciscohe/Desktop/UniXNU_elden/research/'
INPUTS = pathlib.Path('/root/elden-r86-inputs')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
ORIG_KC = INPUTS / 'kernelcache.decompressed'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool')

WORK = pathlib.Path('/root/elden-r86-work/gb6-w79c-appsync')
SPRINT_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35-gb6-sprint')
SRC_DIR = SPRINT_OUT / 'gb6w77-p6win-ci'
SRC_PROD = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-165hz-full.img'
SRC_BENCH = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-120hz-pixreg-bench.img'
SRC_MANIFEST = json.loads((SRC_DIR / 'manifest-gb6w77-p6win-ci.json').read_text('utf-8'))

CLANG = '/root/llvm-20/bin/clang'
LLVM_AR = '/root/llvm-20/bin/llvm-ar'
LLVM_NM = '/root/llvm-20/bin/llvm-nm'
LLVM_OBJDUMP = '/root/llvm-20/bin/llvm-objdump'
FP_RE = re.compile(r'\b[qv]\d+\b|\bfmov\b|\bfadd\b|\bfmul\b')
STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL', 'CONFIG_IOTRACE', 'PROC_REF_DEBUG', 'IMPORTANCE_TRACE', 'IOKITSTATS'}


def run(cmd, label, cwd=None, env=None):
    res = subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (WORK / f'{label}.log').write_text(res.stdout, encoding='utf-8')
    if res.returncode != 0:
        print(f'[FAIL] {label} rc={res.returncode}\n{res.stdout[-2500:]}', flush=True)
        raise SystemExit(res.returncode)
    return res.stdout


def mod_init_sz(p: pathlib.Path) -> int:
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


def compile_ubc_subr_appsync(ma_zero: pathlib.Path) -> pathlib.Path:
    ubc = (REC_XNU / 'src/bsd/kern/ubc_subr.c').read_text('utf-8')
    anchor = '\tunsigned int cs_flags = tmp_blob.csb_flags;\n\tunsigned int signer_type = tmp_blob.csb_signer_type;\n\n\terror = mac_vnode_check_signature(\n'
    assert ubc.count(anchor) == 1, 'ubc_subr.c mac_vnode_check_signature anchor mismatch'
    hook = (
        '\t{\n'
        '\t\textern bool appsync_is_enabled(void);\n'
        '\t\textern int appsync_trust_user_code(const char *path, const uint8_t *cdhash, uint8_t hash_type);\n'
        '\t\tif (appsync_is_enabled() && !tmp_blob.csb_platform_binary && tmp_blob.csb_hashtype != NULL) {\n'
        '\t\t\tint as_len = MAXPATHLEN;\n'
        '\t\t\tchar *as_path = kalloc_data(MAXPATHLEN, Z_WAITOK);\n'
        '\t\t\tif (as_path != NULL) {\n'
        '\t\t\t\tif (vn_getpath(vp, as_path, &as_len) == 0) {\n'
        '\t\t\t\t\t(void)appsync_trust_user_code(as_path, tmp_blob.csb_cdhash,\n'
        '\t\t\t\t\t    cs_hash_type(tmp_blob.csb_hashtype));\n'
        '\t\t\t\t}\n'
        '\t\t\t\tkfree_data(as_path, MAXPATHLEN);\n'
        '\t\t\t}\n'
        '\t\t}\n'
        '\t}\n\n'
        + anchor
    )
    ubc_txt = ubc.replace(anchor, hook, 1)
    # Restore the 16 built-in w29x6_rules dropped by reconstruct-h37-deps ubc_subr.c
    # (BatteryUsageUI + dyld_shared_cache_arm64.{03,17,43}; missing .03/.17 caused bluetoothd 100% CPU spin).
    tf_anchor = '\t(void)PE_parse_boot_argn("elden-audiomxd", &cs_text_fixup_audiomxd, sizeof(cs_text_fixup_audiomxd));\n'
    assert ubc_txt.count(tf_anchor) == 1, 'ubc_subr.c cs_text_fixup_init anchor mismatch'
    w29x6_block = (
        '\tstatic const char *const w29x6_rules[] = {\n'
        '\t\t"BatteryUsageUI,28608,064e0194,000080d2",\n'
        '\t\t"BatteryUsageUI,cef8,f657bda9f44f01a9,00008052c0035fd6",\n'
        '\t\t"BatteryUsageUI,b5c8,16c20194681640f9,000080d2681640f9",\n'
        '\t\t"BatteryUsageUI,24ca4,ff4304d1,c0035fd6",\n'
        '\t\t"BatteryUsageUI,ad30,17b90194,20008052",\n'
        '\t\t"BatteryUsageUI,ce3c,f657bda9f44f01a9,20008052c0035fd6",\n'
        '\t\t"dyld_shared_cache_arm64.17,1301a30,a8020034,15000014",\n'
        '\t\t"dyld_shared_cache_arm64.17,130309c,6d020054,1f2003d5",\n'
        '\t\t"dyld_shared_cache_arm64.03,3503478,ead79f1a33010a0a,ead79f1a13008052",\n'
        '\t\t"dyld_shared_cache_arm64.03,35038c0,80100054,1f2003d5",\n'
        '\t\t"dyld_shared_cache_arm64.03,35038cc,a0130054,9d000014",\n'
        '\t\t"dyld_shared_cache_arm64.03,3503b5c,e8279f1a,28008052",\n'
        '\t\t"dyld_shared_cache_arm64.43,3858d00,f657bda9f44f01a9,00008052c0035fd6",\n'
        '\t\t"BatteryUsageUI,3285c,f657bda9f44f01a9,00008052c0035fd6",\n'
        '\t\t"BatteryUsageUI,31ff0,f657bda9f44f01a9,00008052c0035fd6",\n'
        '\t\t"BatteryUsageUI,323e0,f657bda9f44f01a9,00008052c0035fd6",\n'
        '\t};\n'
        '\tfor (size_t i = 0; i < sizeof(w29x6_rules) / sizeof(w29x6_rules[0]); i++) {\n'
        '\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&\n'
        '\t\t    cs_text_fixup_parse(w29x6_rules[i], &cs_text_fixups[cs_text_fixup_count])) {\n'
        '\t\t\tcs_text_fixup_count++;\n'
        '\t\t}\n'
        '\t}\n'
    )
    ubc_p = WORK / 'ubc_subr.c'
    ubc_p.write_text(ubc_txt.replace(tf_anchor, w29x6_block + tf_anchor, 1), 'utf-8')

    ov = json.loads((REC_XNU / 'ubc_subr.overlay.json').read_text('utf-8'))
    for e in ov['roots']:
        if e['name'].endswith('/bsd/kern/ubc_subr.c'):
            e['external-contents'] = str(ubc_p)
        elif e['name'].endswith('/mach_assert.h'):
            e['external-contents'] = str(ma_zero)
    ov_p = WORK / 'ubc_subr.overlay.json'
    ov_p.write_text(json.dumps(ov), 'utf-8')

    res = json.loads(RES_PATH.read_text('utf-8'))
    cap = json.loads(CAP_PATH.read_text('utf-8'))['jobs']
    md = cap[645].get('directory', '')
    cwd = RECORDS / md[len(MAC_PREFIX):] if md.startswith(MAC_PREFIX) else DEV_BASE / 'osfmk/DEVELOPMENT'
    if not cwd.is_dir():
        cwd = DEV_BASE / 'osfmk/DEVELOPMENT'

    out_obj = WORK / 'ubc_subr_appsync.o'
    cmd = list(res['645']['command'])
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1; continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in STRIP_DEFS:
            i += 2; continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            out += ['-target-feature', '-' + cmd[i + 1][1:]]; i += 2; continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1; continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2; continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            out += ['-ivfsoverlay', str(ov_p)]; i += 2; continue
        out.append(a); i += 1
    oi = out.index('-o')
    out[oi + 1] = str(out_obj)
    # Write WORK/EldenBtTextGuard.h with gb6w77's exact live bluetoothd cdhash (profiles/current-build copy was stale!)
    btg = (WT / 'profiles/current-build/sources/00b61380b46a485d/EldenBtTextGuard.h').read_text('utf-8')
    stale_id = '0xfe,0x7b,0xc1,0x82,0x38,0x6a,0x27,0x66,0xc7,0x57,0x4f,0x8b,0x48,0x41,0x2f,0xf9,0xdf,0x11,0x35,0x64'
    g77_id = '0xe2,0x08,0xa0,0x31,0xc7,0xc4,0x70,0xfb,0x36,0x19,0x16,0xdb,0x10,0xd7,0x32,0xec,0xec,0xe8,0x45,0x02'
    assert btg.count(stale_id) == 1, 'EldenBtTextGuard.h stale cdhash anchor mismatch'
    (WORK / 'EldenBtTextGuard.h').write_text(btg.replace(stale_id, g77_id, 1), 'utf-8')
    inject = ['-target-feature', '+lse', '-target-feature', '+crc',
              '-I', str(WORK),
              '-I', str(WT / 'profiles/current-build/sources/00b61380b46a485d')]
    final_cmd = out[:oi] + inject + out[oi:]
    r = subprocess.run(final_cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 0, f'ubc_subr failed: {(r.stderr or r.stdout).decode("utf-8","replace")[-1500:]}'
    nm = subprocess.check_output([LLVM_NM, '-u', str(out_obj)], text=True)
    assert '_appsync_trust_user_code' in nm and '___ubsan' not in nm
    dis = subprocess.check_output([LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    assert not FP_RE.findall(dis), 'FP/SIMD leak in ubc_subr_appsync.o'
    assert mod_init_sz(out_obj) == 0
    print(f'[PASS] ubc_subr_appsync.o ({out_obj.stat().st_size} B, calls _appsync_trust_user_code, 0 UBSan, 0 FP/SIMD)', flush=True)
    return out_obj


def link_and_package(tag: str, fl_objs: list[str], orig_lc: list[str], new_pmic_ar: pathlib.Path,
                     stock_meta, avbtool, avb_key, prop_args, env, note: str):
    subw = WORK / f'pkg-{tag}'
    subw.mkdir(parents=True)
    out_dir = SPRINT_OUT / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    fl_p = subw / 'link.filelist'
    fl_p.write_text('\n'.join(fl_objs) + '\n', encoding='utf-8')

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
    native_macho = subw / 'native.macho'
    new_lc = []
    skip = False
    for a in orig_lc:
        if skip:
            skip = False; continue
        if a == '-o':
            new_lc += ['-o', str(native_macho)]; skip = True
        elif a == '-filelist':
            new_lc += ['-filelist', str(fl_p)]; skip = True
        else:
            is_fl = a.startswith('-Wl,-force_load,')
            p_str = a[len('-Wl,-force_load,'):] if is_fl else a
            bn = os.path.basename(p_str)
            if bn in rec_arch_map:
                new_lc.append(f'-Wl,-force_load,{rec_arch_map[bn]}' if is_fl else str(rec_arch_map[bn]))
            else:
                new_lc.append(a)
    run(new_lc, f'relink-{tag}', cwd=subw, env=env)
    mi = mod_init_sz(native_macho)
    assert mi == 824, f'[{tag}] mod_init={mi}'
    # Confirm ubc_cs_blob_add actually links _appsync_trust_user_code!
    nm = subprocess.check_output([LLVM_NM, str(native_macho)], text=True)
    assert '_appsync_trust_user_code' in nm and 'appsync_trust_user_code' in (native_macho.read_bytes().decode('latin1'))
    assert b'[appsync-trust] loaded user code' in native_macho.read_bytes()

    assert b'dyld_shared_cache_arm64.17,1301a30' in native_macho.read_bytes()
    assert b'dyld_shared_cache_arm64.03,3503478' in native_macho.read_bytes()
    assert b'BatteryUsageUI,28608,064e0194' in native_macho.read_bytes()
    assert bytes.fromhex('e208a031c7c470fb361916db10d732ecece84502') in native_macho.read_bytes()
    nm_m = subprocess.check_output([LLVM_NM, '-m', str(native_macho)], text=True)
    rt_line = [l for l in nm_m.splitlines() if l.endswith(' _trust_cache_rt_storage')]
    assert rt_line and '(__DATA,__common)' in rt_line[0], f'[{tag}] _trust_cache_rt_storage not RW BSS: {rt_line}'
    k_macho = subw / 'kernel.macho'
    k_json = subw / 'kernel.json'
    orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
           '--kernel', str(native_macho), '--prelinked', str(ORIG_KC),
           '--slide=' + str(orig_meta['slide']), '--output', str(k_macho)]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
        pre += ['--early-security-init', n]
    run(pre, f'prelink-{tag}', cwd=subw, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30

    entry_dir = subw / 'entry'
    run([sys.executable, str(AGY_WT / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', CLANG], f'entry-{tag}', cwd=subw, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    def sign_one(out_path, src_img, args_tmpl, session):
        hdr, pfx, base_fat = extract_boot_parts(src_img)
        files = read_all_fat(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                      files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
        final_args = args_tmpl.replace('@SESSION@', session)
        assert len(final_args.encode('utf-8')) <= 1023
        assert 'elden-audio=0' in final_args and 'elden-cs-skip=1' not in final_args and 'elden-smmu-huge=1' not in final_args
        new_toml, n = re.subn(r'args\s*=\s*"[^"]*"', f'args = "{final_args}"', toml, count=1)
        assert n == 1
        new_toml = new_toml.replace('@SESSION@', session)  # fix basic-off cosmetic leftover!
        assert '@SESSION@' not in new_toml
        files['EFI/UniXNU/unixnu.toml'] = new_toml.encode('utf-8')
        fat_img = build_fat16_84m(files)
        fr = fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288
        gz = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(gz))
        unsigned_p = subw / (out_path.stem + '.unsigned.img')
        unsigned_p.write_bytes(bytes(nhdr) + gz + bytes(-len(gz) % 4096))
        run([*avbtool, 'add_hash_footer', '--image', str(unsigned_p), '--partition_size', '100663296',
             '--partition_name', 'boot', '--key', str(avb_key), '--algorithm', 'SHA256_RSA4096',
             '--rollback_index', '1738713600', '--rollback_index_location', '0',
             '--salt', stock_meta['hashes']['boot'][1].hex(), *prop_args], f'avb-{out_path.stem}')
        shutil.copy2(unsigned_p, out_path)
        chk = check_image(out_path, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        return {
            'file': out_path.name, 'session': session,
            'sha256': hashlib.sha256(out_path.read_bytes()).hexdigest(),
            'args_len': len(final_args.encode('utf-8')), 'fat_free_bytes': free_b,
            'args': final_args, 'avb_rollback_index': 1738713600,
        }

    prod_args = patch_args(SRC_MANIFEST['images'][0]['args'], ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=0'])
    bench_args = patch_args(SRC_MANIFEST['images'][1]['args'], ['elden-thermal-profile=2', 'elden-asym-dvfs=1', 'elden-gov-quiet=1'],
                            drop_tokens=['elden-stage-manager', 'elden-model', 'elden-pen-eraser', 'elden-bt-poll-ms'])
    if len(bench_args.encode('utf-8')) > 1023:
        bench_args = patch_args(bench_args, [], drop_tokens=['elden-ucsi-query', 'elden-ucsi-init', 'elden-wifi-rejoin'])
    rec_p = sign_one(out_dir / f'boot-signed-{tag}-165hz-full.img', SRC_PROD, prod_args, secrets.token_hex(8))
    rec_b = sign_one(out_dir / f'boot-signed-{tag}-120hz-pixreg-bench.img', SRC_BENCH, bench_args, secrets.token_hex(8))
    (out_dir / f'manifest-{tag}.json').write_text(json.dumps({
        'wave': tag, 'note': note, 'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [rec_p, rec_b],
    }, indent=2), encoding='utf-8')
    print(f'[ALL PASS] {tag} mod_init=824 prelink=30/30 appsync=ON\n  prod:  {rec_p["file"]} session={rec_p["session"]} sha={rec_p["sha256"][:16]}\n  bench: {rec_b["file"]} session={rec_b["session"]} sha={rec_b["sha256"][:16]}', flush=True)


def compile_kern_trustcache_fix(ma_zero: pathlib.Path) -> pathlib.Path:
    kt = (REC_XNU / 'src/bsd/kern/kern_trustcache.c').read_text('utf-8')
    old_ro = 'SECURITY_READ_ONLY_LATE(TrustCacheRuntime_t) trust_cache_rt_storage;'
    assert kt.count(old_ro) == 1, 'kern_trustcache.c trust_cache_rt_storage anchor mismatch'
    kt = kt.replace(old_ro, 'TrustCacheRuntime_t trust_cache_rt_storage;', 1)
    old = 'trust_cache_rt, kTCTypeStatic, trust_cache, (const uintptr_t)mod, 48);'
    assert kt.count(old) == 1, 'kern_trustcache.c kTCTypeStatic anchor mismatch'
    kt_p = WORK / 'kern_trustcache.c'
    kt_p.write_text(kt.replace(old, 'trust_cache_rt, (TCType_t)1, trust_cache, (const uintptr_t)mod, 48);', 1), 'utf-8')

    ov = json.loads((REC_XNU / 'kern_trustcache.overlay.json').read_text('utf-8'))
    for e in ov['roots']:
        if e['name'].endswith('/bsd/kern/kern_trustcache.c'):
            e['external-contents'] = str(kt_p)
        elif e['name'].endswith('/mach_assert.h'):
            e['external-contents'] = str(ma_zero)
    ov_p = WORK / 'kern_trustcache.overlay.json'
    ov_p.write_text(json.dumps(ov), 'utf-8')

    res = json.loads(RES_PATH.read_text('utf-8'))
    cap = json.loads(CAP_PATH.read_text('utf-8'))['jobs']
    kt_jid = [j for j, info in res.items() if any(a.endswith('bsd/kern/kern_trustcache.c') for a in info.get('command', []))][0]
    md = cap[int(kt_jid)].get('directory', '')
    cwd = RECORDS / md[len(MAC_PREFIX):] if md.startswith(MAC_PREFIX) else DEV_BASE / 'osfmk/DEVELOPMENT'
    if not cwd.is_dir():
        cwd = DEV_BASE / 'osfmk/DEVELOPMENT'

    out_obj = WORK / 'kern_trustcache_fix.o'
    cmd = list(res[kt_jid]['command'])
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1; continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in STRIP_DEFS:
            i += 2; continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            out += ['-target-feature', '-' + cmd[i + 1][1:]]; i += 2; continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1; continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2; continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            out += ['-ivfsoverlay', str(ov_p)]; i += 2; continue
        out.append(a); i += 1
    oi = out.index('-o')
    out[oi + 1] = str(out_obj)
    inject = ['-target-feature', '+lse', '-target-feature', '+crc']
    r = subprocess.run(out[:oi] + inject + out[oi:], cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 0, f'kern_trustcache failed: {(r.stderr or r.stdout).decode("utf-8","replace")[-1500:]}'
    assert '___ubsan' not in subprocess.check_output([LLVM_NM, '-u', str(out_obj)], text=True)
    assert not FP_RE.findall(subprocess.check_output([LLVM_OBJDUMP, '-d', str(out_obj)], text=True))
    assert mod_init_sz(out_obj) == 0
    print(f'[PASS] kern_trustcache_fix.o ({out_obj.stat().st_size} B, TCType_t=1, 0 UBSan, 0 FP/SIMD)', flush=True)
    return out_obj


def compile_iouc_lan_iosurf() -> pathlib.Path:
    iouc_src_p = GB6 / 'xnu_iouc/IOUserClient.cpp'
    iouc = iouc_src_p.read_text('utf-8', errors='surrogateescape')
    grant_anchor = '#include "EldenAppregdAmfiGrant.inc"\n'
    assert iouc.count(grant_anchor) == 1, 'IOUserClient.cpp EldenAppregdAmfiGrant.inc anchor mismatch'
    lan_grant = (
        grant_anchor
        + '\n/* Goal 14.2-Perf: Exact-CDHash IOSurfaceRootUserClient MACF grant for elden-laninstalld\n'
        + ' * so GET /screen?scale=4 works over Wi-Fi without touching protected files or data.packed. */\n'
        + 'static bool elden_laninstalld_caller_matches(void) {\n'
        + '\tproc_t p = current_proc();\n'
        + '\tif (!p) return false;\n'
        + '\tconst char *pname = proc_best_name(p);\n'
        + '\tif (!pname || (strcmp(pname, "elden-laninstall") != 0 && strcmp(pname, "elden-laninstalld") != 0)) return false;\n'
        + '\tstatic const unsigned char expected[20] = {\n'
        + '\t\t0x9c,0x39,0x2b,0xed,0x43,0x86,0xb1,0xec,0x26,0x11,\n'
        + '\t\t0xcc,0x1d,0xf6,0xc1,0xd5,0x29,0x74,0x49,0x46,0xdc\n'
        + '\t};\n'
        + '\tunsigned char actual[20];\n'
        + '\tif (proc_getcdhash(p, actual) != 0) return false;\n'
        + '\treturn memcmp(actual, expected, sizeof(expected)) == 0;\n'
        + '}\n'
        + 'static bool elden_laninstalld_iosurface_service_grant(IOService *service) {\n'
        + '\tif (!service) return false;\n'
        + '\tconst OSMetaClass *mc = service->getMetaClass();\n'
        + '\tconst char *cls = mc ? mc->getClassName() : nullptr;\n'
        + '\treturn cls && strcmp(cls, "IOSurfaceRoot") == 0 && elden_laninstalld_caller_matches();\n'
        + '}\n'
        + 'static bool elden_laninstalld_iosurface_grant(IOUserClient *client) {\n'
        + '\tif (!client) return false;\n'
        + '\tconst OSMetaClass *mc = client->getMetaClass();\n'
        + '\tconst char *cls = mc ? mc->getClassName() : nullptr;\n'
        + '\treturn cls && strcmp(cls, "IOSurfaceRootUserClient") == 0 && elden_laninstalld_caller_matches();\n'
        + '}\n'
    )
    iouc = iouc.replace(grant_anchor, lan_grant, 1)
    a1 = '!elden_appregd_amfi_service_grant(service)'
    assert iouc.count(a1) == 1, 'IOUserClient.cpp service_grant anchor mismatch'
    iouc = iouc.replace(a1, '!elden_appregd_amfi_service_grant(service) && !elden_laninstalld_iosurface_service_grant(service)', 1)
    a2 = '&& !elden_appregd_amfi_grant(client)'
    assert iouc.count(a2) == 2, f'IOUserClient.cpp client grant anchor count={iouc.count(a2)}'
    iouc = iouc.replace(a2, '&& !elden_appregd_amfi_grant(client)\n\t\t\t    && !elden_laninstalld_iosurface_grant(client)')
    iouc_p = WORK / 'IOUserClient.cpp'
    iouc_p.write_text(iouc, encoding='utf-8', errors='surrogateescape')

    ov = json.loads((GB6 / 'IOUserClient.overlay.json').read_text('utf-8'))
    replaced = 0
    for e in ov['roots']:
        if e.get('name', '').endswith('/iokit/Kernel/IOUserClient.cpp'):
            e['external-contents'] = str(iouc_p)
            replaced += 1
        elif isinstance(e.get('contents'), list):
            for c in e['contents']:
                if c.get('name', '') == 'IOUserClient.cpp':
                    c['external-contents'] = str(iouc_p)
                    replaced += 1
    assert replaced >= 1, f'IOUserClient.overlay.json replace count={replaced}'
    ov_p = WORK / 'IOUserClient.overlay.json'
    ov_p.write_text(json.dumps(ov), 'utf-8')

    res = json.loads(RES_PATH.read_text('utf-8'))
    out_obj = WORK / 'IOUserClient_lan.o'
    cmd = list(res['934']['command'])
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1; continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in STRIP_DEFS:
            i += 2; continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            out += ['-target-feature', '-' + cmd[i + 1][1:]]; i += 2; continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1; continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2; continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            out += ['-ivfsoverlay', str(ov_p)]; i += 2; continue
        out.append(a); i += 1
    oi = out.index('-o')
    out[oi + 1] = str(out_obj)
    inject = ['-I', str(WT / 'patches/xnu')]
    cwd = DEV_BASE / 'iokit/DEVELOPMENT'
    r = subprocess.run(out[:oi] + inject + out[oi:], cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 0, f'IOUserClient_lan failed: {(r.stderr or r.stdout).decode("utf-8","replace")[-2000:]}'
    assert '___ubsan' not in subprocess.check_output([LLVM_NM, '-u', str(out_obj)], text=True)
    assert not FP_RE.findall(subprocess.check_output([LLVM_OBJDUMP, '-d', str(out_obj)], text=True))
    assert mod_init_sz(out_obj) == 8, f'IOUserClient_lan mod_init={mod_init_sz(out_obj)}'
    ib = out_obj.read_bytes()
    for tok in (b'IOSurfaceRootUserClient', b'AppleMobileFileIntegrityUserClient', b'AGXDeviceUserClient',
                bytes.fromhex('cb82e489369176932f6a1c67b5a1cb9da7e9f4e1'),
                bytes.fromhex('9c392bed4386b1ec2611cc1df6c1d529744946dc')):
        assert tok in ib, f'IOUserClient_lan missing {tok!r}'
    print(f'[PASS] IOUserClient_lan.o ({out_obj.stat().st_size} B, IOSurfaceRootUserClient grant, mod_init=8, 0 UBSan, 0 FP/SIMD)', flush=True)
    return out_obj


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    ma_zero = WORK / 'mach_assert.h'
    ma_zero.write_text('#define MACH_ASSERT 0\n', 'utf-8')
    ubc_obj = compile_ubc_subr_appsync(ma_zero)
    kt_obj = compile_kern_trustcache_fix(ma_zero)
    iouc_obj = compile_iouc_lan_iosurf()

    shims_base_c = WORK / 'p142_shims_base.c'
    shims_base_c.write_text('#include <stdint.h>\nuint64_t native_data_persist_cached_writes = 0ULL;\n'
                            'int elden_audio_boot_init(void *smmu_shared) { (void)smmu_shared; return 0; }\n', encoding='utf-8')
    shims_base_obj = WORK / 'p142_shims_base.o'
    run([CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2', '-ffreestanding', '-fno-builtin',
         '-fno-stack-protector', '-mgeneral-regs-only', '-Wall', '-Wextra', '-Werror',
         '-c', str(shims_base_c), '-o', str(shims_base_obj)], 'compile-shims-base')

    shims_c = WORK / 'p142_link_shims.c'
    shims_c.write_text('#include <stdint.h>\nuint64_t native_data_persist_cached_writes = 0ULL;\n'
                       'int elden_audio_boot_init(void *smmu_shared) { (void)smmu_shared; return 0; }\n'
                       'int vm_fault_resilient_media_inject_error1 = 0;\n'
                       'int vm_fault_resilient_media_inject_error1_rate = 0;\n'
                       'int vm_fault_resilient_media_inject_error2 = 0;\n'
                       'int vm_fault_resilient_media_inject_error2_rate = 0;\n'
                       'int vm_fault_resilient_media_inject_error3 = 0;\n'
                       'int vm_fault_resilient_media_inject_error3_rate = 0;\n', encoding='utf-8')
    shims_obj = WORK / 'p142_link_shims.o'
    run([CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2', '-ffreestanding', '-fno-builtin',
         '-fno-stack-protector', '-mgeneral-regs-only', '-Wall', '-Wextra', '-Werror',
         '-c', str(shims_c), '-o', str(shims_obj)], 'compile-shims')

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    pmic_dir = WORK / 'pmic_ar'
    pmic_dir.mkdir()
    run([LLVM_AR, 'x', str(GB6 / 'pmic_ar/libEldenPmicClient.a')], 'extract-pmic', cwd=pmic_dir)
    shutil.copy2(P142 / 'CpuPerfSurvey_p142.o', pmic_dir / 'CpuPerfSurvey.o')
    members = sorted(p.name for p in pmic_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pmic_ar = pmic_dir / 'libEldenPmicClient.a'
    run([LLVM_AR, '--format=darwin', 'rcs', str(new_pmic_ar), *members], 'ar-pmic', cwd=pmic_dir)

    orig_lc = json.loads((GB6 / 'link_cmd.json').read_text('utf-8'))
    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    # 1. gb6w79j-thermal98: intact gb6w77 + CpuPerfSurvey_p142.o + ubc_subr_appsync.o + kern_trustcache_fix.o + IOUserClient_lan.o
    fl_79c = []
    for ln in (GB6 / 'link.filelist').read_text('utf-8').splitlines():
        s = ln.strip()
        if not s: continue
        bn = os.path.basename(s)
        if bn == 'EldenCompatV2Shim.o': fl_79c.append(str(shims_base_obj))
        elif bn == 'ubc_subr.o': fl_79c.append(str(ubc_obj))
        elif bn == 'kern_trustcache.o': fl_79c.append(str(kt_obj))
        elif bn == 'IOUserClient.o': fl_79c.append(str(iouc_obj))
        elif os.path.exists(s): fl_79c.append(s)
        else: fl_79c.append(str(REC_XNU / bn))
    link_and_package('gb6w79j-thermal98', fl_79c, orig_lc, new_pmic_ar, stock_meta, avbtool, avb_key, prop_args, env,
                     'gb6w79i + exact-CDHash IOSurfaceRootUserClient grant for elden-laninstalld (/screen?scale=4)')

    # 2. gb6w81i-p142a-clean
    fl_81b = []
    for l in (W81 / 'pkg-gb6w81-p142a-clean/link.filelist').read_text('utf-8').splitlines():
        s = l.strip()
        if not s: continue
        bn = os.path.basename(s)
        if bn == 'ubc_subr.o': fl_81b.append(str(ubc_obj))
        elif bn == 'kern_trustcache.o': fl_81b.append(str(kt_obj))
        elif bn == 'IOUserClient.o': fl_81b.append(str(iouc_obj))
        else: fl_81b.append(s)
    link_and_package('gb6w81i-p142a-clean', fl_81b, orig_lc, new_pmic_ar, stock_meta, avbtool, avb_key, prop_args, env,
                     'gb6w81h-p142a-clean + exact-CDHash IOSurfaceRootUserClient grant for elden-laninstalld (/screen?scale=4)')

    # 3. gb6w82i-fasttrap
    fl_82b = []
    for l in (W81 / 'pkg-gb6w82-fasttrap/link.filelist').read_text('utf-8').splitlines():
        s = l.strip()
        if not s: continue
        bn = os.path.basename(s)
        if bn == 'ubc_subr.o': fl_82b.append(str(ubc_obj))
        elif bn == 'kern_trustcache.o': fl_82b.append(str(kt_obj))
        elif bn == 'IOUserClient.o': fl_82b.append(str(iouc_obj))
        else: fl_82b.append(s)
    link_and_package('gb6w82i-fasttrap', fl_82b, orig_lc, new_pmic_ar, stock_meta, avbtool, avb_key, prop_args, env,
                     'gb6w82h-fasttrap + exact-CDHash IOSurfaceRootUserClient grant for elden-laninstalld (/screen?scale=4)')


if __name__ == '__main__':
    main()
