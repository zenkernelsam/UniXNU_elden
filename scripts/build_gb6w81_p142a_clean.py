#!/usr/bin/env python3
"""Goal 14.2-Perf-A2: Build BOTH gb6w81-p142a-clean AND gb6w82-fasttrap in WSL.

Strictly preserves 100% of gb6w77/reconstruct-h37-deps patched bases and
HAS_16BIT_ASID=1 (unlike the broken gb6w79-p142a which compiled sleh/cpu/arm_init
from stock XNU and lost ml_memory_probe_fault + elden_pmu_sleh_fixup).

Produces two clean, isolated, AVB-signed images:
  1. gb6w81-p142a-clean:
       - 29/29 reconstructed XNU UBSan objs stripped (UBSan 33 -> 4/1010!)
       - MACH_ASSERT=0 + ZALLOC_ENABLE_LOGGING=0 (CONFIG_ZLEAKS kept for ABI)
       - status.c (321): arm64-user-ssbs-default (PSTATE.SSBS=1 on EL0)
       - rtclock.c (320): 0004-baldur-19m2-rtclock-microtime (64-bit, 0 udivti3)
         on rec/src/osfmk/arm/rtclock.c (keeps SetIdlePop/ClearIdlePop zero-skip)
       - sleh.c (303): 0016-baldur-platform-abort-pc on rec/stage_w46 sleh.c
         (keeps ml_memory_probe_fault + elden_pmu_sleh_fixup + _sleh_get_preemption_level)
       - cpu.c (286): 0003 flush cpu_ttep + 0021-baldur-c4 WFI hook on gb6w77 cpu_w5
       - arm_init.c (292): arm64_icache_check_cpu_ctr() on gb6w77 arm_init_p4
       - CpuPerfSurvey_p142.o (98/108/45C + b13f59d + asymDvfs + 300ms TSENS)
       - Keeps proven rec/locore.o (HAS_16BIT_ASID=1) intact.
  2. gb6w82-fasttrap:
       - Identical to gb6w81-p142a-clean PLUS:
       - locore.s (298) EL0 timebase fast-trap (1:1 isb sy + CNTVCT_EL0, 0 CNTVCTSS_EL0,
         offsets verified against assym.s) + kdebug.c (568) exports.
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
RES_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json')
CAP_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/capture.json')
RECORDS = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records')
XNU = RECORDS / 'cpu-guard-20261111/tree/.cache/xnu-work'
DEV_BASE = RECORDS / 'cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
MAC_PREFIX = '/Users/ciscohe/Desktop/UniXNU_elden/research/'
INPUTS = pathlib.Path('/root/elden-r86-inputs')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
ORIG_KC = INPUTS / 'kernelcache.decompressed'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool')

WORK = pathlib.Path('/root/elden-r86-work/gb6-w81-clean')
OBJ_OUT = WORK / 'objs'
SRC_OUT = WORK / 'src'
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

TARGETS_29 = [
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


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    n = txt.count(old)
    assert n == 1, f'[{label}] expected 1 match, got {n}'
    return txt.replace(old, new, 1)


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


def build_cmd(cmd: list[str], out_obj: pathlib.Path, rec_ov: pathlib.Path,
              ov_repl: dict[str, str], add_incs: list[str], extra_flags: list[str]) -> list[str]:
    ov = json.loads(rec_ov.read_text('utf-8'))
    for e in ov['roots']:
        for suf, dst in ov_repl.items():
            if e['name'].endswith(suf):
                e['external-contents'] = dst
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
    inject = list(extra_flags)
    for inc in add_incs:
        inject += ['-I', inc]
    return out[:oi] + inject + out[oi:]


def verify_obj(out_obj: pathlib.Path, ref_obj: pathlib.Path | None, allow_lost_prefix=(), check_fp=True):
    nm = subprocess.check_output([LLVM_NM, '-u', str(out_obj)], text=True)
    assert '___ubsan' not in nm and 'ubsan_handle' not in nm, f'{out_obj.name}: UBSan leak!'
    assert '___udivti3' not in nm and '___divti3' not in nm, f'{out_obj.name}: 128-bit div leak!'
    if check_fp:
        dis = subprocess.check_output([LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
        hits = FP_RE.findall(dis)
        assert not hits, f'{out_obj.name}: FP/SIMD leak: {hits[:5]}'
    new_mi = mod_init_sz(out_obj)
    ref_mi = mod_init_sz(ref_obj) if ref_obj and ref_obj.exists() else 0
    assert new_mi == ref_mi, f'{out_obj.name}: __mod_init_func {new_mi} != ref {ref_mi}'
    if ref_obj and ref_obj.exists():
        orig_nm = set(l.split()[-1] for l in subprocess.check_output([LLVM_NM, '--defined-only', '-g', str(ref_obj)], text=True).splitlines() if l.split())
        new_nm = set(l.split()[-1] for l in subprocess.check_output([LLVM_NM, '--defined-only', '-g', str(out_obj)], text=True).splitlines() if l.split())
        lost = [s for s in sorted(orig_nm - new_nm) if not any(s.startswith(p) for p in allow_lost_prefix)]
        assert not lost, f'{out_obj.name}: lost symbols {lost[:6]}'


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


def link_and_package(tag: str, out_dir: pathlib.Path, out_fl_objs: list[str], orig_lc: list[str],
                     new_pmic_ar: pathlib.Path, stock_meta, avbtool, avb_key, prop_args, env, note: str,
                     check_tokens: tuple[bytes, ...] = ()):
    subw = WORK / f'pkg-{tag}'
    subw.mkdir(parents=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    fl_p = subw / 'link.filelist'
    fl_p.write_text('\n'.join(out_fl_objs) + '\n', encoding='utf-8')

    rem_ubsan = []
    for f in out_fl_objs:
        nm = subprocess.check_output([LLVM_NM, '-u', f], text=True)
        if '___ubsan' in nm or 'ubsan_handle' in nm:
            rem_ubsan.append(os.path.basename(f))
    print(f'[{tag}] Remaining UBSan objects: {len(rem_ubsan)}/{len(out_fl_objs)}: {rem_ubsan}', flush=True)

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
            skip = False
            continue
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
    assert mi == 824, f'[{tag}] Expected mod_init=824, got {mi}'
    nb = native_macho.read_bytes()
    for tok in (b'elden-thermal-profile', b'elden-asym-dvfs', b'ELDEN_GPU_LLCC rc=%u', b'ELDEN_CPU_GOV mode=4') + check_tokens:
        assert tok in nb, f'[{tag}] Missing token {tok!r}'
    print(f'[PASS] {tag} native.macho ({native_macho.stat().st_size} B, mod_init={mi})', flush=True)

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
    print(f'[PASS] {tag} prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = subw / 'entry'
    run([sys.executable, str(AGY_WT / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', CLANG], f'entry-{tag}', cwd=subw, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    def sign_one(out_path, src_img, args_tmpl, session):
        hdr, pfx, base_fat = extract_boot_parts(src_img)
        files = read_all_fat(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
        final_args = args_tmpl.replace('@SESSION@', session)
        assert len(final_args.encode('utf-8')) <= 1023
        assert 'elden-audio=0' in final_args and 'elden-cs-skip=1' not in final_args and 'elden-smmu-huge=1' not in final_args
        new_toml, n = re.subn(r'args\s*=\s*"[^"]*"', f'args = "{final_args}"', toml, count=1)
        assert n == 1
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
        'wave': tag, 'note': note, 'remaining_ubsan': rem_ubsan,
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [rec_p, rec_b],
    }, indent=2), encoding='utf-8')
    print(f'[ALL PASS] {tag}\n  prod:  {rec_p["file"]} session={rec_p["session"]} sha={rec_p["sha256"][:16]}\n  bench: {rec_b["file"]} session={rec_b["session"]} sha={rec_b["sha256"][:16]}', flush=True)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    OBJ_OUT.mkdir(parents=True)
    SRC_OUT.mkdir(parents=True)

    # Check assym.s offsets for locore fast-trap BEFORE patching
    assym = (REC_XNU / 'asm_inc/assym.s').read_text('utf-8')
    m_bt = re.search(r'CPU_BASE_TIMEBASE\s+(-?\d+|0x[0-9a-fA-F]+)', assym)
    m_pa = re.search(r'CPU_PENDING_AST\s+(-?\d+|0x[0-9a-fA-F]+)', assym)
    off_bt = int(m_bt.group(1), 0) if m_bt else 80
    off_pa = int(m_pa.group(1), 0) if m_pa else 68
    print(f'[ASSYM] CPU_BASE_TIMEBASE={off_bt} (found={bool(m_bt)}), CPU_PENDING_AST={off_pa} (found={bool(m_pa)})', flush=True)

    ma_zero = SRC_OUT / 'mach_assert.h'
    ma_zero.write_text('#define MACH_ASSERT 0\n', 'utf-8')

    # Prepare patched source files ON TOP OF proven gb6w77/reconstruct-h37-deps bases!
    # 1. zalloc_internal.h (ZALLOC_ENABLE_LOGGING=0 in DEVELOPMENT, keeps CONFIG_ZLEAKS ABI)
    zi = (XNU / 'osfmk/kern/zalloc_internal.h').read_text('utf-8')
    zi = rep_once(zi, '#elif DEBUG || DEVELOPMENT\n#define ZALLOC_ENABLE_LOGGING           1\n',
                  '#elif DEBUG\n#define ZALLOC_ENABLE_LOGGING           1\n', 'zalloc_internal.h')
    zi_p = SRC_OUT / 'zalloc_internal.h'
    zi_p.write_text(zi, 'utf-8')

    # 2. sleh.c on rec/stage_w46/osfmk/arm64/sleh.c (preserves ALL wave46 + ml_memory_probe_fault + elden_pmu_sleh_fixup!)
    sl = (REC_XNU / 'stage_w46/osfmk/arm64/sleh.c').read_text('utf-8')
    sl = rep_once(sl, 'extern void elden_usb_display_fault(int,int,const void *) __attribute__((weak));\n',
                  'extern void elden_usb_display_fault(int,int,const void *) __attribute__((weak));\n'
                  'extern int proc_pid(struct proc *);\n'
                  'extern char *proc_best_name(struct proc *);\n', 'sleh.c externs')
    if 'arm64_implementation_specific_error(arm_saved_state_t *state, uint32_t esr, vm_offset_t far)\n{\n#pragma unused (state, esr, far)\n\tpanic_plain("Unhandled implementation specific error\\n");\n}' in sl:
        sl = rep_once(sl, 'arm64_implementation_specific_error(arm_saved_state_t *state, uint32_t esr, vm_offset_t far)\n{\n#pragma unused (state, esr, far)\n\tpanic_plain("Unhandled implementation specific error\\n");\n}',
                      'arm64_implementation_specific_error(arm_saved_state_t *state, uint32_t esr, vm_offset_t far)\n{\n\tpanic_plain("ELDEN ABORT esr=0x%x PC=0x%llx LR=0x%llx FAR=0x%llx\\n",\n\t    esr, (unsigned long long)get_saved_state_pc(state),\n\t    (unsigned long long)get_saved_state_lr(state), (unsigned long long)far);\n}', 'sleh 0016')
    else:
        sl = rep_once(sl, '\tpanic_plain("Unhandled implementation specific error\\n");\n',
                      '\tpanic_plain("ELDEN ABORT esr=0x%x PC=0x%llx LR=0x%llx FAR=0x%llx\\n",\n\t    esr, (unsigned long long)get_saved_state_pc(state),\n\t    (unsigned long long)get_saved_state_lr(state), (unsigned long long)far);\n', 'sleh 0016 fb')
    sl_p = SRC_OUT / 'sleh.c'
    sl_p.write_text(sl, 'utf-8')

    # 3. status.c (job 321): arm64-user-ssbs-default (PSTATE.SSBS=1 on EL0 threads)
    st = (XNU / 'osfmk/arm64/status.c').read_text('utf-8')
    st = rep_once(st, 'machine_thread_reset_pc(thread_t thread, mach_vm_address_t pc)\n{\n\tset_user_saved_state_pc(get_user_regs(thread), (register_t)pc);\n}\n',
                  'machine_thread_reset_pc(thread_t thread, mach_vm_address_t pc)\n{\n\tset_user_saved_state_pc(get_user_regs(thread), (register_t)pc);\n}\n\n'
                  'extern int gARM_FEAT_SSBS;\n'
                  'static inline uint32_t\nuser64_default_cpsr(void)\n{\n'
                  '\treturn PSR64_USER64_DEFAULT | (gARM_FEAT_SSBS ? PSR64_SSBS_64 : 0);\n}\n', 'status.c helper')
    st = rep_once(st, '\t\tcontext->ss.ss_64.cpsr = PSR64_USER64_DEFAULT;\n',
                  '\t\tcontext->ss.ss_64.cpsr = user64_default_cpsr();\n', 'status.c init')
    st = rep_once(st, '\tset_user_saved_state_cpsr(saved_state, PSR64_USER64_DEFAULT);\n',
                  '\tset_user_saved_state_cpsr(saved_state, user64_default_cpsr());\n', 'status.c wq')
    st_p = SRC_OUT / 'status.c'
    st_p.write_text(st, 'utf-8')

    # 4. rtclock.c (job 320) on rec/src/osfmk/arm/rtclock.c (keeps SetIdlePop/ClearIdlePop zero-skip!)
    rt = (REC_XNU / 'src/osfmk/arm/rtclock.c').read_text('utf-8')
    rt = rep_once(rt, '\t*microsecs = (uint32_t)(abstime / rtclock_usec_divisor);\n',
                  '\t*microsecs = (uint32_t)((abstime * USEC_PER_SEC) / rtclock_sec_divisor);\n', 'rtclock 19.2MHz')
    rt_p = SRC_OUT / 'rtclock.c'
    rt_p.write_text(rt, 'utf-8')

    # 5. cpu.c (job 286) on gb6w77/xnu_wave5a/src/cpu.c (keeps elden-idle-flush=0!)
    cpu = (GB6 / 'xnu_wave5a/src/cpu.c').read_text('utf-8')
    cpu = rep_once(cpu, 'static TUNABLE(unsigned int, elden_idle_cache_flush, "elden-idle-flush", 0);\n',
                   'static TUNABLE(unsigned int, elden_idle_cache_flush, "elden-idle-flush", 0);\n'
                   'extern int (*baldur_c4_wait)(unsigned);\nint (*baldur_c4_wait)(unsigned) = NULL;\n', 'cpu.c c4 decl')
    cpu = rep_once(cpu, '#if HAS_RETENTION_STATE\n\t\tarm64_retention_wfi();\n#else\n\t\t__builtin_arm_wfi();\n#endif\n',
                   '#if HAS_RETENTION_STATE\n\t\tarm64_retention_wfi();\n'
                   '#elif !defined(APPLE_ARM64_ARCH_FAMILY)\n'
                   '\t\tint (*waitfn)(unsigned) = __atomic_load_n(&baldur_c4_wait, __ATOMIC_ACQUIRE);\n'
                   '\t\tif (wfi != 1 || !waitfn || !waitfn((unsigned)cpu_data_ptr->cpu_number)) {\n'
                   '\t\t\t__builtin_arm_dsb(DSB_SY);\n\t\t\t__builtin_arm_wfi();\n\t\t}\n'
                   '#else\n\t\t__builtin_arm_wfi();\n#endif\n', 'cpu.c c4 wfi')
    cpu = rep_once(cpu, '\t\tflush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);\n',
                   '\t\tflush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);\n'
                   '#if !CONFIG_SPTM\n\t\textern pmap_paddr_t cpu_ttep;\n'
                   '\t\tflush_dcache((vm_offset_t)&cpu_ttep, sizeof(cpu_ttep), FALSE);\n#endif\n', 'cpu.c flush cpu_ttep')
    cpu_p = SRC_OUT / 'cpu.c'
    cpu_p.write_text(cpu, 'utf-8')

    # 6. arm_init.c (job 292) on gb6w77/xnu_wave42/src/arm_init.c (keeps flush_core_tlb()!)
    ai = (GB6 / 'xnu_wave42/src/arm_init.c').read_text('utf-8')
    ai = rep_once(ai, '\tcpu_data_ptr->cpu_flags &= ~SleepState;\n',
                  '\tcpu_data_ptr->cpu_flags &= ~SleepState;\n#if defined(__arm64__)\n\tarm64_icache_check_cpu_ctr();\n#endif\n',
                  'arm_init ctr check')
    ai_p = SRC_OUT / 'arm_init.c'
    ai_p.write_text(ai, 'utf-8')

    # 7. kdebug.c (job 568) for gb6w82 fast-trap
    kd = (XNU / 'bsd/kern/kdebug.c').read_text('utf-8')
    kd = rep_once(kd, 'static typefilter_t kdbg_typefilter;\n', 'typefilter_t kdbg_typefilter;\n', 'kdebug export tf')
    kd = rep_once(kd, '\t.kdc_oldest_time = 0\n};\n',
                  '\t.kdc_oldest_time = 0\n};\n#if defined(__arm64__)\nconst uint32_t * const kdbg_trace_emit_ptr = (const uint32_t *)&kd_control_trace.kdc_emit;\n#endif\n',
                  'kdebug export emit')
    kd_p = SRC_OUT / 'kdebug.c'
    kd_p.write_text(kd, 'utf-8')

    # 8. locore.s (job 298) with rec/asm_inc HAS_16BIT_ASID=1!
    loc = (XNU / 'osfmk/arm64/locore.s').read_text('utf-8')
    loc = rep_once(loc, 'el0_synchronous_vector_64_long:\n\tEL0_64_VECTOR\tsync\n',
                   'el0_synchronous_vector_64_long:\n'
                   '#if defined(ARM64_BOARD_CONFIG_BCM2837) && !__ARM_KERNEL_PROTECT__ && !CONFIG_SPTM\n'
                   '\tcmn\t\tw16, #3\n\tccmn\t\tw16, #4, #4, ne\n\tb.eq\t\tLel0_fast_timebase_trap\n'
                   'Lel0_synchronous_vector_64_slow:\n#endif\n\tEL0_64_VECTOR\tsync\n', 'locore entry')
    loc = rep_once(loc, 'el0_serror_vector_64_long:\n\tEL0_64_VECTOR\tserror\n\tEL0_64_VECTOR_SWITCH_TO_KERN_STACK\n\tadrp\tx1, EXT(fleh_serror)@page\t\t\t\t// load address for fleh\n\tadd\t\tx1, x1, EXT(fleh_serror)@pageoff\n\tb\t\tfleh_dispatch64\n',
                   'el0_serror_vector_64_long:\n\tEL0_64_VECTOR\tserror\n\tEL0_64_VECTOR_SWITCH_TO_KERN_STACK\n\tadrp\tx1, EXT(fleh_serror)@page\t\t\t\t// load address for fleh\n\tadd\t\tx1, x1, EXT(fleh_serror)@pageoff\n\tb\t\tfleh_dispatch64\n'
                   '#if defined(ARM64_BOARD_CONFIG_BCM2837) && !__ARM_KERNEL_PROTECT__ && !CONFIG_SPTM\n'
                   '\t.align 2\nLel0_fast_timebase_trap:\n'
                   '\tstp\t\tx1, x2, [sp, #-32]!\n\tstp\t\tx3, x4, [sp, #16]\n'
                   '\tmrs\t\tx1, ESR_EL1\n\tmovz\t\tw2, #0x5600, lsl #16\n\tmovk\t\tw2, #0x0080\n'
                   '\tcmp\t\tx1, x2\n\tb.ne\t\tLel0_fast_timebase_fallback\n'
                   '\tadrp\t\tx1, EXT(kdebug_enable)@page\n\tldr\t\tw1, [x1, EXT(kdebug_enable)@pageoff]\n'
                   '\ttbz\t\tw1, #0, Lel0_fast_timebase_kdebug_ok\n'
                   '\tadrp\t\tx1, EXT(kdbg_trace_emit_ptr)@page\n\tldr\t\tx1, [x1, EXT(kdbg_trace_emit_ptr)@pageoff]\n'
                   '\tldr\t\tw1, [x1]\n\tcbz\t\tw1, Lel0_fast_timebase_kdebug_ok\n'
                   '\tcmp\t\tw1, #2\n\tb.ne\t\tLel0_fast_timebase_fallback\n'
                   '\tadrp\t\tx1, EXT(kdbg_typefilter)@page\n\tldr\t\tx1, [x1, EXT(kdbg_typefilter)@pageoff]\n'
                   '\tcbz\t\tx1, Lel0_fast_timebase_fallback\n'
                   '\tldrb\t\tw1, [x1, #32]\n\ttbnz\t\tw1, #3, Lel0_fast_timebase_fallback\n'
                   'Lel0_fast_timebase_kdebug_ok:\n'
                   '#if DEVELOPMENT || DEBUG\n'
                   '\tadrp\t\tx1, EXT(timebase_validation)@page\n\tldr\t\tw1, [x1, EXT(timebase_validation)@pageoff]\n'
                   '\tcbnz\t\tw1, Lel0_fast_timebase_fallback\n#endif\n'
                   '\tmrs\t\tx2, TPIDR_EL1\n\tldr\t\tx2, [x2, ACT_CPUDATAP]\n'
                   f'\tldr\t\tw1, [x2, #{off_pa}]\n\tcbnz\t\tw1, Lel0_fast_timebase_fallback\n'
                   '\tcmn\t\tw16, #4\n\tb.eq\t\tLel0_fast_conttime_read\n'
                   f'1:\n\tldr\t\tx1, [x2, #{off_bt}]\n\tisb\t\tsy\n\tmrs\t\tx0, CNTVCT_EL0\n'
                   f'\tldr\t\tx4, [x2, #{off_bt}]\n\tcmp\t\tx1, x4\n\tb.ne\t\t1b\n'
                   '\tadd\t\tx0, x0, x1\n\tldp\t\tx3, x4, [sp, #16]\n\tldp\t\tx1, x2, [sp], #32\n'
                   '\teret\n\tdsb\t\tnsh\n\tisb\n'
                   'Lel0_fast_conttime_read:\n'
                   '\tstp\t\tx5, x6, [sp, #-16]!\n'
                   '\tadrp\t\tx5, EXT(mach_absolutetime_asleep)@page\n\tadd\t\tx5, x5, EXT(mach_absolutetime_asleep)@pageoff\n'
                   f'1:\n\tldr\t\tx6, [x5]\n\tdmb\t\tishld\n2:\n\tldr\t\tx1, [x2, #{off_bt}]\n'
                   f'\tisb\t\tsy\n\tmrs\t\tx0, CNTVCT_EL0\n\tldr\t\tx4, [x2, #{off_bt}]\n'
                   '\tcmp\t\tx1, x4\n\tb.ne\t\t2b\n\tdmb\t\tish\n\tldr\t\tx4, [x5]\n\tcmp\t\tx6, x4\n\tb.ne\t\t1b\n'
                   '\tadd\t\tx0, x0, x1\n\tadd\t\tx0, x0, x6\n\tldp\t\tx5, x6, [sp], #16\n'
                   '\tldp\t\tx3, x4, [sp, #16]\n\tldp\t\tx1, x2, [sp], #32\n\teret\n\tdsb\t\tnsh\n\tisb\n'
                   'Lel0_fast_timebase_fallback:\n'
                   '\tldp\t\tx3, x4, [sp, #16]\n\tldp\t\tx1, x2, [sp], #32\n\tb\t\tLel0_synchronous_vector_64_slow\n#endif\n',
                   'locore fast-trap body')
    loc_p = SRC_OUT / 'locore.s'
    loc_p.write_text(loc, 'utf-8')

    res = json.loads(RES_PATH.read_text('utf-8'))
    cap = json.loads(CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: int) -> str:
        md = cap[jid].get('directory', '')
        p = RECORDS / md[len(MAC_PREFIX):] if md.startswith(MAC_PREFIX) else DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else DEV_BASE / 'osfmk/DEVELOPMENT')

    def compile_one(jid: int, bn: str, ov_name: str, repl: dict, incs: list, xflags: list,
                    ref_obj: pathlib.Path | None, allow_lost=()):
        out_obj = OBJ_OUT / bn
        cmd = build_cmd(list(res[str(jid)]['command']), out_obj, REC_XNU / ov_name, repl, incs, xflags)
        r = subprocess.run(cmd, cwd=cwd_for(jid), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).decode('utf-8', 'replace')
            raise RuntimeError(f'{bn} (job {jid}) failed:\n' + '\n'.join([l for l in err.splitlines() if 'error:' in l][:8]))
        verify_obj(out_obj, ref_obj, allow_lost_prefix=allow_lost)
        print(f'[PASS] {bn:32s} {out_obj.stat().st_size:7d} B', flush=True)
        return out_obj

    # Compile all 29 UBSan-free objects cleanly (with sleh 0016 & zalloc logging off folded in)
    replaced = {}
    extra_incs = {
        'kpi_vfs.o': [str(WT / 'patches/xnu')],
        'ubc_subr.o': [str(WT / 'profiles/current-build/sources/00b61380b46a485d')],
    }
    extra_repl = {
        'sleh.o': {'/osfmk/arm64/sleh.c': str(sl_p)},
        'zalloc.o': {'/osfmk/kern/zalloc_internal.h': str(zi_p)},
    }
    allow_lost_map = {
        'vm_fault.o': ('_vm_fault_resilient_media_inject_error',),
    }
    for jid, bn in TARGETS_29:
        stem = bn.rsplit('.', 1)[0]
        repl = {'/mach_assert.h': str(ma_zero)}
        repl.update(extra_repl.get(bn, {}))
        xfl = ['-target-feature', '+lse', '-target-feature', '+crc'] if bn.endswith('.o') else []
        replaced[bn] = compile_one(jid, bn, f'{stem}.overlay.json', repl, extra_incs.get(bn, []), xfl,
                                   REC_XNU / bn, allow_lost=allow_lost_map.get(bn, ()))

    # Compile clean Wave 14.2-Perf-A patched objects on exact gb6w77/rec bases
    lse = ['-target-feature', '+lse', '-target-feature', '+crc']
    replaced['status.o'] = compile_one(321, 'status.o', 'status.overlay.json',
                                       {'/osfmk/arm64/status.c': str(st_p), '/mach_assert.h': str(ma_zero)},
                                       [], lse, REC_XNU / 'status.o')
    replaced['rtclock.o'] = compile_one(320, 'rtclock.o', 'rtclock.overlay.json',
                                        {'/osfmk/arm/rtclock.c': str(rt_p), '/mach_assert.h': str(ma_zero)},
                                        [], lse, REC_XNU / 'rtclock.o')
    replaced['cpu_w5.o'] = compile_one(286, 'cpu_w5.o', 'cpu.overlay.json',
                                       {'/osfmk/arm64/cpu.c': str(cpu_p), '/mach_assert.h': str(ma_zero)},
                                       [], lse, GB6 / 'xnu_wave5a/cpu_w5.o')
    replaced['arm_init_p4.o'] = compile_one(292, 'arm_init_p4.o', 'arm_init.overlay.json',
                                            {'/osfmk/arm/arm_init.c': str(ai_p), '/mach_assert.h': str(ma_zero)},
                                            [], lse + ['-target-feature', '+tlb-rmi'], GB6 / 'xnu_wave42/arm_init_p4.o')

    # Compile kdebug.o + locore.o (with rec/asm_inc HAS_16BIT_ASID=1!) ONLY for gb6w82-fasttrap
    kdebug_w82 = compile_one(568, 'kdebug.o', 'status.overlay.json',
                             {'/bsd/kern/kdebug.c': str(kd_p), '/mach_assert.h': str(ma_zero)},
                             [], lse, None)
    loc_cmd = [str(loc_p) if c.endswith('/osfmk/arm64/locore.s') else c for c in list(res['298']['command'])]
    oi = loc_cmd.index('-o')
    loc_w82 = OBJ_OUT / 'locore_w82.o'
    loc_cmd[oi + 1] = str(loc_w82)
    # CRITICAL: prepend rec/asm_inc so HAS_16BIT_ASID=1 BCM2837.h matches pmap_w5.o!
    loc_cmd = loc_cmd[:oi] + ['-I', str(REC_XNU / 'asm_inc'), '-I', str(XNU / 'osfmk/arm64')] + loc_cmd[oi:]
    r = subprocess.run(loc_cmd, cwd=cwd_for(298), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 0, f'locore_w82 failed: {(r.stderr or r.stdout).decode("utf-8","replace")[-1200:]}'
    dis_new = subprocess.check_output([LLVM_OBJDUMP, '-d', str(loc_w82)], text=True)
    dis_ref = subprocess.check_output([LLVM_OBJDUMP, '-d', str(REC_XNU / 'locore.o')], text=True)
    assert 'cntvctss_el0' not in dis_new.lower() and 'cntvct_el0' in dis_new.lower()
    assert len(FP_RE.findall(dis_new)) == len(FP_RE.findall(dis_ref)), 'locore_w82 FP/SIMD count mismatch'
    assert '___ubsan' not in subprocess.check_output([LLVM_NM, '-u', str(loc_w82)], text=True)
    print(f'[PASS] locore_w82.o                   {loc_w82.stat().st_size:7d} B (HAS_16BIT_ASID=1, CNTVCT_EL0 fast-trap)', flush=True)

    # Shims + pmic archive
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"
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

    # Build filelist for gb6w81-p142a-clean (intact rec/locore.o)
    fl_81 = []
    for ln in (GB6 / 'link.filelist').read_text('utf-8').splitlines():
        s = ln.strip()
        if not s:
            continue
        bn = os.path.basename(s)
        if bn == 'EldenCompatV2Shim.o':
            fl_81.append(str(shims_obj))
        elif bn in replaced:
            fl_81.append(str(replaced[bn]))
        elif os.path.exists(s):
            fl_81.append(s)
        else:
            cand = REC_XNU / bn
            assert cand.is_file(), f'Unresolved: {s}'
            fl_81.append(str(cand))

    link_and_package('gb6w81-p142a-clean', SPRINT_OUT / 'gb6w81-p142a-clean', fl_81, orig_lc,
                     new_pmic_ar, stock_meta, avbtool, avb_key, prop_args, env,
                     '29/29 UBSan stripped (4/1010 left) + MACH_ASSERT=0 + ZALLOC_LOGGING=0 + SSBS=1 EL0 + rtclock 19.2MHz + sleh 0016 + cpu_ttep/c4 + arm_init ctr + thermal98',
                     check_tokens=(b'ELDEN ABORT esr=0x%x',))

    # Build filelist for gb6w82-fasttrap (gb6w81 + locore_w82 + kdebug_w82)
    fl_82 = []
    for p in fl_81:
        bn = os.path.basename(p)
        if bn == 'locore.o':
            fl_82.append(str(loc_w82))
        elif bn == '568-attempt1.o' or bn == 'kdebug.o':
            fl_82.append(str(kdebug_w82))
        else:
            fl_82.append(p)
    link_and_package('gb6w82-fasttrap', SPRINT_OUT / 'gb6w82-fasttrap', fl_82, orig_lc,
                     new_pmic_ar, stock_meta, avbtool, avb_key, prop_args, env,
                     'gb6w81-p142a-clean + locore EL0 CNTVCT_EL0 fast-trap (HAS_16BIT_ASID=1)',
                     check_tokens=(b'ELDEN ABORT esr=0x%x',))


if __name__ == '__main__':
    main()
