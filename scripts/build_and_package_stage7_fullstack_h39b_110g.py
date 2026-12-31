#!/usr/bin/env python3
"""Surgical build, link, Prelink 30/30, REAL FAT16 CI check, and AVB-sign [H39b]-110g (Goal 16 Sprint 16B).

Atop [H39a]-110g (v16.0-sprint16a-closed @ 5f7047f):
  - Red-Team P1s in binary:
      * NativeAdrenoRotatePresent.inc fall-through cleanup (in NativeAdrenoPublish.o)
      * NativeSource.py halt sync BEFORE gQueueFinalStop=1u (in ShengUfs.o)
      * All [[entry]] items stripped of amfi_get_out_of_my_way + real FAT16 ci_kernel_check.py
  - CPU / Thermal / Sched / Touch-Wake:
      * libEldenPmicClient.a:CpuPerfSurvey.o (fresh GovernorSource.policy() C3/C4/C5 + C1/C2 + real OPPs
        + gpu/keys/launch inputs + interruptible touch wake w/ <10ms InvalidWindow guard)
      * libNativeLegacyDisplay.late.a:EldenHidGlue.o (elden_cpu_governor_wake_touch() after sinkLock unlock)
      * sched_clutch.o (job 106, aligned TH_BUCKET_* + EldenBaldurEdge.h + opt-in elden-prime-first=0/1/2)
  - 16 GB Jetsam:
      * kern_exec.o (job 584, J317.plist scaled via tools/guardrails/jetsam_16g_scale.py <= 8192 MB)
  - Scalar Treasures:
      * rtclock.o (job 320, EldenRtclock19M2.h overflow-safe 19.2 MHz)
      * kdebug.o (job 568) + locore.o (job 298, EldenTimebaseFastTrap.h -3/-4 ISB+CNTVCT_EL0, off_bt=0x50, off_pa=0x44)
  - Polling / Log Spam / Leaks / Large Stacks / Concurrency:
      * libEldenGpu.a: EldenGpuRuntime.o (elden_gpu_dcvs_last_busy) + NativeAdrenoPublish.o (mailbox backoff +
        ELDEN_GPU_PROBE cap 40) + NativeAdrenoSubmit.o (bounded inFlight drain, preserves cb/ctx on timeout)
      * 692-attempt1.o (bind_vnops.c patched via -ivfsoverlay: bindfs_readdir leak + auio NULL check)
      * EldenBootDiagExport.o (atomic g_lat1_enabled + per-slot seqlock)
      * kpi_vfs.o (job 387, EldenVfsBulkEpoch.c disable_preemption/enable_preemption)
      * libEldenVideo.a:PianoVideoVTHost.o (heap-allocated b[4096]/b[2048])
      * Note: drivers/EldenHaptics/Native.cpp is source-fixed (screen-off 250 ms backoff) but NOT rebuilt into
        frozen stage6-r2/kernel/libEldenHaptics.a (default elden-haptics=0, max_gain=[0,0]).
  - Reuses H39a arm_vm_init.o, start.o (48 pages), libEldenPcie.a, G16A Metal XR10 (45cc2a56...), elden-laninstalld (4f72acde...).
"""
from __future__ import annotations

import argparse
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
import zlib

MAIN = pathlib.Path('/mnt/d/Desktop/Git/UniXNU_elden')
EDL_WORK = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work')
H39A_WIN = EDL_WORK / 'stage7-fullstack-h39a-110g'
OUT_WIN = EDL_WORK / 'stage7-fullstack-h39b-110g'
STAGING_WIN = H39A_WIN / 'staging'
G16A_BUNDLE_DIR = STAGING_WIN / 'NativeAdrenoMetalV2_g16a_c123_sccp_xr10.bundle'
G16A_LAN_BIN = STAGING_WIN / 'elden-laninstalld'

H36D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
H37D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37d-110g')
H38_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h38-110g')
H39A_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39a-110g')
REC_WORK = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39b-110g')
CLEAN_BT_BASE = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2')
MOTION_BASE = CLEAN_BT_BASE / 'native'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool')
ORIG_KC = pathlib.Path('/root/elden-r86-inputs/kernelcache.decompressed')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
INPUTS = pathlib.Path('/root/elden-r86-inputs')
RESEARCH = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research')

LLVM_BIN = pathlib.Path('/root/llvm-20/bin')
CLANG = LLVM_BIN / 'clang'
CLANGXX = LLVM_BIN / 'clang++'
LLVM_AR = LLVM_BIN / 'llvm-ar'
LLVM_NM = LLVM_BIN / 'llvm-nm'
LLVM_OBJDUMP = LLVM_BIN / 'llvm-objdump'
LLVM_OBJCOPY = LLVM_BIN / 'llvm-objcopy'

sys.path[:0] = [
    str(MAIN / 'tools'),
    str(MAIN / 'tools/device'),
    str(MAIN / 'tools/guardrails'),
    str(MAIN / 'scripts'),
    str(MAIN / 'drivers/EldenCpuPower'),
]
from avb_guard import check_image, metadata as avb_metadata  # noqa: E402
from fat16_payload import PayloadFat  # noqa: E402
from link_v91_kernel import verify_original_executables  # noqa: E402
from make_payload import Fat16Builder  # noqa: E402
from jetsam_16g_scale import scale_jetsam_v4_16g  # noqa: E402
import GovernorSource  # noqa: E402

FP_SIMD_RE = re.compile(
    r'\b(?:[bhsdqv]\d+|fmadd|fmsub|fmov|fadd|fsub|fmul|fdiv|fcmp|fcvt|ld1|st1|dup|eor\s+v|and\s+v|orr\s+v)\b'
)
MACRO_PREFIX_FLAGS = ['-fmacro-prefix-map=' + str(MAIN) + '=.']
ENV = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
ENV.pop('SDKROOT', None)

EXPECTED_METAL_SHA = 'f178e8a0a6323f44a50d31c80c82880c34be48ab99238fa0573450c389bbc13c'
EXPECTED_LAN_SHA = 'a15f26a71129c48cf00c2a8458b86dab0974e3edb9061dc0c41c3923994c8864'
PAYLOAD_SECTORS = 172032  # 84 MiB FAT16

PENDING_OPT_IN_GATES = [
    'elden-gpu-llcc=1',
    'elden-dpu-ubwc=1',
    'elden-dpu-multilayer=1',
    'elden-video=4 (CI only; daily=1)',
    'elden-prime-first=1 (promoted in H39b; kill-switch =0)',
    'elden-thermal-profile=1 (promoted in H39b; kill-switch =0)',
    'elden-sc-turbo=1 (A/B rejected in Sprint 16B; kept =0)',
    'efcc=1 (PENDING_PHASE4A)',
]


class PayloadFat84M(PayloadFat):
    def __init__(self):
        Fat16Builder.__init__(self, PAYLOAD_SECTORS)
        self.aliases = {0: set()}
        self.append_rows(0, self.entry(b'ELDENRAM   ', 8, 0, 0))

    def _choose_geometry(self):
        return 4, 168


def build_fat16_84m(files: dict[str, bytes]) -> bytes:
    volume = PayloadFat84M()
    dirs = {'': 0}
    for name, data in sorted(files.items()):
        parent = ''
        parts = name.split('/')
        for part in parts[:-1]:
            key = (parent + '/' if parent else '') + part
            if key not in dirs:
                dirs[key] = volume.directory(dirs[parent], part)
            parent = key
        volume.file(dirs[parent], parts[-1], data)
    if volume.next_cluster > len(volume.fat):
        raise ValueError('FAT entries exhausted')
    return volume.finish()


def fat16_free_bytes(img: bytes) -> int:
    bps, spc, res, nfats, nroot = struct.unpack_from('<HBHBH', img, 11)
    spf = struct.unpack_from('<H', img, 22)[0]
    ts = struct.unpack_from('<I', img, 32)[0] or struct.unpack_from('<H', img, 19)[0]
    fat_off = res * bps
    data_start_sec = res + nfats * spf + ((nroot * 32 + bps - 1) // bps)
    nclust = (ts - data_start_sec) // spc
    free_c = sum(1 for c in range(2, 2 + nclust) if struct.unpack_from('<H', img, fat_off + c * 2)[0] == 0)
    return free_c * spc * bps


def extract_fat(img_path: pathlib.Path):
    raw = img_path.read_bytes()
    ks = struct.unpack_from('<I', raw, 8)[0]
    decomp = gzip.decompress(raw[4096:4096 + ks])
    fat_off = decomp.find(b'\xeb\x3c\x90', 0x1000)
    if fat_off < 0:
        raise RuntimeError(f'FAT16 boot sector not found in {img_path}')
    fat_b = decomp[fat_off:]

    class FatReader:
        def __init__(self, b: bytes):
            self.b = b
            self.bps, self.spc, self.res, self.nfats, self.nroot = struct.unpack_from('<HBHBH', b, 11)
            self.spf = struct.unpack_from('<H', b, 22)[0]
            self.fat_off = self.res * self.bps
            self.root_off = self.fat_off + self.nfats * self.spf * self.bps
            self.data_off = self.root_off + ((self.nroot * 32 + self.bps - 1) // self.bps) * self.bps

        def _chain(self, cl: int, sz: int) -> bytes:
            out = bytearray()
            csz = self.bps * self.spc
            while 2 <= cl < 0xFFF8 and len(out) < sz:
                off = self.data_off + (cl - 2) * csz
                out += self.b[off:off + csz]
                cl = struct.unpack_from('<H', self.b, self.fat_off + cl * 2)[0]
            return bytes(out[:sz])

        def _dir_entries(self, raw_dir: bytes) -> dict[str, tuple[int, int, int]]:
            res_map = {}
            lfn = []
            for off in range(0, len(raw_dir), 32):
                ent = raw_dir[off:off + 32]
                if len(ent) < 32 or ent[0] == 0x00:
                    break
                if ent[0] == 0xE5:
                    lfn.clear()
                    continue
                attr = ent[11]
                if attr == 0x0F:
                    part = (ent[1:11] + ent[14:26] + ent[28:32]).decode('utf-16le', errors='ignore')
                    part = part.split('\x00', 1)[0]
                    lfn.insert(0, part)
                    continue
                if attr & 0x08:
                    lfn.clear()
                    continue
                if lfn:
                    name = ''.join(lfn)
                    lfn.clear()
                else:
                    base = ent[0:8].decode('ascii', 'ignore').rstrip(' ')
                    ext = ent[8:11].decode('ascii', 'ignore').rstrip(' ')
                    name = f'{base}.{ext}' if ext else base
                cl = struct.unpack_from('<H', ent, 26)[0]
                sz = struct.unpack_from('<I', ent, 28)[0]
                res_map[name.upper()] = (attr, cl, sz)
            return res_map

        def read(self, path: str) -> bytes:
            parts = [p for p in path.split('/') if p]
            cur_dir = self.b[self.root_off:self.data_off]
            for idx, part in enumerate(parts):
                ents = self._dir_entries(cur_dir)
                _, cl, sz = ents[part.upper()]
                if idx == len(parts) - 1:
                    return self._chain(cl, sz)
                out = bytearray()
                csz = self.bps * self.spc
                while 2 <= cl < 0xFFF8:
                    off = self.data_off + (cl - 2) * csz
                    out += self.b[off:off + csz]
                    cl = struct.unpack_from('<H', self.b, self.fat_off + cl * 2)[0]
                cur_dir = bytes(out)
            raise FileNotFoundError(path)

    return raw, decomp, fat_off, FatReader(fat_b)


def run(cmd, label: str, cwd: pathlib.Path = WORK, env=None):
    r = subprocess.run([str(x) for x in cmd], cwd=str(cwd), env=env or ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (WORK / f'{label}.log').write_bytes(r.stdout + r.stderr)
    if r.returncode != 0:
        err = (r.stderr or r.stdout).decode('utf-8', 'replace')[-3000:]
        raise RuntimeError(f'{label} failed (rc={r.returncode}):\n{err}')
    return r


def strip_ubsan_and_fp(cmd: list[str]) -> list[str]:
    out = []
    skip = False
    for a in cmd:
        if skip:
            skip = False
            continue
        if a in ('-dependency-file', '-MT', '-serialize-diagnostic-file'):
            skip = True
            continue
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            continue
        out.append(a)
    return out


def mod_init_size(path: pathlib.Path) -> int:
    data = path.read_bytes()
    if len(data) < 32:
        return 0
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from('<IIIIIIII', data, 0)
    if magic != 0xFEEDFACF:
        return 0
    off = 32
    total = 0
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from('<II', data, off)
        if cmd == 0x19:
            nsects = struct.unpack_from('<I', data, off + 64)[0]
            so = off + 72
            for _ in range(nsects):
                sn = data[so:so + 16].split(b'\x00', 1)[0]
                gn = data[so + 16:so + 32].split(b'\x00', 1)[0]
                size = struct.unpack_from('<Q', data, so + 40)[0]
                if gn in (b'__DATA', b'__DATA_CONST') and sn == b'__mod_init_func':
                    total += int(size)
                so += 80
        off += sz
    return total


def assert_zero_fp(obj: pathlib.Path, label: str):
    dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', str(obj)], text=True)
    hits = []
    for line in dis.splitlines():
        if '\t' not in line:
            continue
        parts = line.split('\t', 2)
        if len(parts) < 3:
            continue
        insn = parts[2].split('//', 1)[0].strip()
        if FP_SIMD_RE.search(insn):
            hits.append(insn)
    assert not hits, f'{label}: FP/SIMD hits ({len(hits)}): {hits[:5]}'


def _sym_set(obj: pathlib.Path, flags: list[str]) -> set[str]:
    out = subprocess.check_output([str(LLVM_NM), *flags, str(obj)], text=True)
    return {ln.strip().split()[-1] for ln in out.splitlines() if ln.strip()}


def assert_sym_parity(old_obj: pathlib.Path, new_obj: pathlib.Path, label: str,
                      allow_added_undef: set[str] | None = None,
                      allow_added_def: set[str] | None = None,
                      allow_removed_undef: set[str] | None = None,
                      allow_removed_def: set[str] | None = None):
    allow_u = allow_added_undef or set()
    allow_d = allow_added_def or set()
    allow_ru = allow_removed_undef or set()
    allow_rd = allow_removed_def or set()
    u_old, u_new = _sym_set(old_obj, ['-u']), _sym_set(new_obj, ['-u'])
    d_old, d_new = _sym_set(old_obj, ['-g', '--defined-only']), _sym_set(new_obj, ['-g', '--defined-only'])
    rem_u = (u_old - u_new) - allow_ru
    add_u = (u_new - u_old) - allow_u
    rem_d = (d_old - d_new) - allow_rd
    add_d = (d_new - d_old) - allow_d
    assert not rem_u and not add_u, f'{label} undef diff: -{sorted(rem_u)} +{sorted(add_u)}'
    assert not rem_d and not add_d, f'{label} def diff: -{sorted(rem_d)} +{sorted(add_d)}'


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    cnt = txt.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return txt.replace(old, new, 1)


def extract_ar_member(ar_path: pathlib.Path, member: str, out_path: pathlib.Path) -> pathlib.Path:
    out_path.write_bytes(subprocess.check_output([str(LLVM_AR), 'p', str(ar_path), member]))
    return out_path


def patch_vfs_overlay(ov: dict, repl_by_basename: dict[str, str]):
    for r in ov.get('roots', []):
        nm = pathlib.Path(r.get('name', '')).name
        if nm in repl_by_basename:
            r['external-contents'] = repl_by_basename[nm]


def fmt_c_bytes(data: bytes, name: str) -> str:
    lines = [f'static const unsigned char {name}[] = {{']
    for i in range(0, len(data), 16):
        chunk = ','.join(f'0x{b:02x}' for b in data[i:i + 16])
        lines.append(f'  {chunk},')
    lines.append('};')
    lines.append(f'static const unsigned long {name}_len = {len(data)}UL;')
    return '\n'.join(lines)


def regenerate_payload_16g_jetsam(src_hdr: pathlib.Path, dst_hdr: pathlib.Path) -> tuple[int, int]:
    txt = src_hdr.read_text('utf-8')
    m = re.search(r'(static const unsigned char elden_w30e_jetsam_plist\[\]\s*=\s*\{)([^}]+)(\};)', txt)
    assert m, 'elden_w30e_jetsam_plist not found'
    old_bytes = bytes(int(x, 16) for x in re.findall(r'0x[0-9a-fA-F]+', m.group(2)))
    new_bytes = scale_jetsam_v4_16g(old_bytes)
    new_arr_lines = [m.group(1)]
    for i in range(0, len(new_bytes), 16):
        new_arr_lines.append('  ' + ','.join(f'0x{b:02x}' for b in new_bytes[i:i + 16]) + ',')
    new_arr_lines.append('};')
    out_txt = txt[:m.start()] + '\n'.join(new_arr_lines) + txt[m.end():]
    # Also update any matching sizeof/len macro or literal if present
    m_len = re.search(r'(elden_w30e_jetsam_plist_len\s*=\s*)(\d+)([uUlL]*)', out_txt)
    if m_len:
        out_txt = out_txt[:m_len.start(2)] + str(len(new_bytes)) + out_txt[m_len.end(2):]
    dst_hdr.write_text(out_txt, encoding='utf-8')
    return len(old_bytes), len(new_bytes)


def build_all(default_profile: int, default_prime_first: int, sign_ab_variants: bool):
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # Verify staged G16A Metal XR10 + elden-laninstalld (read-only reuse)
    metal_bytes = (G16A_BUNDLE_DIR / 'NativeAdrenoMetalV2').read_bytes()
    metal_cr_bytes = (G16A_BUNDLE_DIR / '_CodeSignature/CodeResources').read_bytes()
    assert hashlib.sha256(metal_bytes).hexdigest() == EXPECTED_METAL_SHA
    lan_bytes = G16A_LAN_BIN.read_bytes()
    assert hashlib.sha256(lan_bytes).hexdigest() == EXPECTED_LAN_SHA
    print('[PASS] 0. G16A Metal XR10 + elden-laninstalld verified', flush=True)

    xres_raw = json.loads((CLEAN_BT_BASE / 'xnu/build/results.json').read_text('utf-8'))
    xres = xres_raw['results'] if isinstance(xres_raw, dict) and 'results' in xres_raw else xres_raw
    nres = json.loads((MOTION_BASE / 'build/results.json').read_text('utf-8'))
    ncap = json.loads((MOTION_BASE / 'capture.json').read_text('utf-8'))
    xnu_bsd_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT'
    xnu_osfmk_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'
    xnu_dev_root = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
    gpu_cwd = CLEAN_BT_BASE / 'native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
    disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))

    def compile_xnu_tu(jid: str, out_obj: pathlib.Path, label: str, ov_path: pathlib.Path,
                       cwd: pathlib.Path, extra_incs: list[str] | None = None,
                       is_asm: bool = False, rewrite_mac_root: bool = False):
        cmd = list(xres[jid]['command'])
        if not is_asm:
            cmd = strip_ubsan_and_fp(cmd)
        if rewrite_mac_root:
            cmd = [a.replace('/Users/ciscohe/Desktop/UniXNU_elden/', '/root/elden-r86-work/UniXNU_elden/') for a in cmd]
        if '-ivfsoverlay' in cmd:
            cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_path)
            for i in range(len(cmd) - 1, -1, -1):
                if cmd[i].endswith('source-overlay.json'):
                    cmd[i] = str(ov_path)
                    break
        cmd[cmd.index('-o') + 1] = str(out_obj)
        if not is_asm:
            cmd = [a for a in cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
            ins = cmd.index('-cc1') + 1 if '-cc1' in cmd else 1
            incs = [*MACRO_PREFIX_FLAGS]
            for ip in (extra_incs or []):
                incs += ['-I', ip]
            cmd = cmd[:ins] + incs + cmd[ins:]
            ins_o = cmd.index('-o')
            cmd = cmd[:ins_o] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + cmd[ins_o:]
        else:
            ins_o = cmd.index('-I') if '-I' in cmd else cmd.index('-o')
            incs = []
            for ip in (extra_incs or []):
                incs += ['-I', ip]
            cmd = cmd[:ins_o] + incs + cmd[ins_o:]
        run(cmd, label, cwd=cwd)
        if not is_asm:
            assert_zero_fp(out_obj, out_obj.name)
        assert mod_init_size(out_obj) == 0, f'{label}: unexpected mod_init != 0'

    # ------------------------------------------------------------------
    # 1a. kern_exec.o (job 584) with 16 GB Jetsam J317.plist
    # ------------------------------------------------------------------
    ke_dir = WORK / 'ke_bsd_dir'
    shutil.copytree(H39A_WORK / 'ke_bsd_dir', ke_dir)
    old_j_len, new_j_len = regenerate_payload_16g_jetsam(
        H39A_WORK / 'ke_bsd_dir/EldenWave30eUiPayload.h',
        ke_dir / 'EldenWave30eUiPayload.h',
    )
    old_ke_ov = json.loads((H39A_WORK / 'kern_exec.overlay.json').read_text('utf-8'))
    for r in old_ke_ov.get('roots', []):
        ec = r.get('external-contents', '')
        if '/stage7-fullstack-h39a-110g/ke_bsd_dir/' in ec:
            r['external-contents'] = ec.replace('/stage7-fullstack-h39a-110g/ke_bsd_dir/', '/stage7-fullstack-h39b-110g/ke_bsd_dir/')
    ke_ov_p = WORK / 'kern_exec.overlay.json'
    ke_ov_p.write_text(json.dumps(old_ke_ov), encoding='utf-8')
    ke_obj = WORK / 'kern_exec.o'
    compile_xnu_tu('584', ke_obj, 'compile-kern_exec-h39b', ke_ov_p, xnu_bsd_cwd, [str(ke_dir)], rewrite_mac_root=True)
    assert_sym_parity(H39A_WORK / 'kern_exec.o', ke_obj, 'kern_exec.o')
    print(f'[PASS] 1a. kern_exec.o (16 GB J317 jetsam {old_j_len}->{new_j_len} B, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1b. rtclock.o (job 320): EldenRtclock19M2.h overflow-safe 19.2 MHz
    # ------------------------------------------------------------------
    rt_src = (REC_WORK / 'xnu_objs/src/osfmk/arm/rtclock.c').read_text('utf-8')
    assert 'abstime -= (t64 * rtclock_sec_divisor);' in rt_src
    rt_src = rep_once(
        rt_src,
        '\t*microsecs = (uint32_t)(abstime / rtclock_usec_divisor);\n',
        '\tif (rtclock_sec_divisor <= (UINT64_MAX / USEC_PER_SEC)) {\n'
        '\t\t*microsecs = (uint32_t)((abstime * USEC_PER_SEC) / rtclock_sec_divisor);\n'
        '\t} else {\n'
        '\t\tconst uint64_t scaled_d = rtclock_sec_divisor / 1000ULL;\n'
        '\t\tconst uint64_t step = scaled_d ? (abstime / scaled_d) : 0ULL;\n'
        '\t\t*microsecs = (uint32_t)((step <= 999ULL) ? (step * 1000ULL) : 999999U);\n'
        '\t}\n',
        'rtclock.c 19.2MHz overflow-safe',
    )
    rt_p = WORK / 'rtclock.c'
    rt_p.write_text(rt_src, 'utf-8')
    rt_ov = json.loads((REC_WORK / 'xnu_objs/rtclock.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(rt_ov, {'rtclock.c': str(rt_p)})
    rt_ov_p = WORK / 'rtclock.overlay.json'
    rt_ov_p.write_text(json.dumps(rt_ov), 'utf-8')
    rt_obj = WORK / 'rtclock.o'
    compile_xnu_tu('320', rt_obj, 'compile-rtclock-h39b', rt_ov_p, xnu_osfmk_cwd)
    rt_nm = subprocess.check_output([str(LLVM_NM), str(rt_obj)], text=True)
    assert '___udivti3' not in rt_nm, 'rtclock.o pulled ___udivti3!'
    print(f'[PASS] 1b. rtclock.o (19.2 MHz overflow-safe, 0 udivti3, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1c. kdebug.o (job 568) + locore.o (job 298): fast-trap -3/-4
    #     Verified offsets: ACT_CPUDATAP=464 (0x1d0), cpu_base_timebase=80 (0x50), CPU_PENDING_AST=68 (0x44)
    # ------------------------------------------------------------------
    kd_src = (CLEAN_BT_BASE / 'source/xnu/bsd/kern/kdebug.c').read_text('utf-8')
    kd_src = rep_once(kd_src, 'static typefilter_t kdbg_typefilter;\n', 'typefilter_t kdbg_typefilter;\n', 'kdebug export tf')
    kd_src = rep_once(
        kd_src,
        '\t.kdc_oldest_time = 0\n};\n',
        '\t.kdc_oldest_time = 0\n};\n#if defined(__arm64__)\nconst uint32_t * const kdbg_trace_emit_ptr = (const uint32_t *)&kd_control_trace.kdc_emit;\n#endif\n',
        'kdebug export emit',
    )
    kd_p = WORK / 'kdebug.c'
    kd_p.write_text(kd_src, 'utf-8')
    kd_ov = json.loads((REC_WORK / 'xnu_objs/master_standalone.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(kd_ov, {'kdebug.c': str(kd_p)})
    kd_ov_p = WORK / 'kdebug.overlay.json'
    kd_ov_p.write_text(json.dumps(kd_ov), 'utf-8')
    kd_obj = WORK / 'kdebug.o'
    compile_xnu_tu('568', kd_obj, 'compile-kdebug-h39b', kd_ov_p, xnu_bsd_cwd)
    assert_sym_parity(
        pathlib.Path('/root/elden-r86-work/gb6-p5-xnu-noubsan-lse/568-attempt1.o'),
        kd_obj, 'kdebug.o',
        allow_added_def={'_kdbg_typefilter', '_kdbg_trace_emit_ptr'},
    )
    kd_defs = _sym_set(kd_obj, ['-g', '--defined-only'])
    assert '_kdbg_typefilter' in kd_defs and '_kdbg_trace_emit_ptr' in kd_defs, f'kdebug.o missing global exports!'
    print('[PASS] 1c-1. kdebug.o (exported kdbg_typefilter + kdbg_trace_emit_ptr, 0 FP/SIMD)', flush=True)

    # locore.s (job 298) using H39A asm_inc (already has BOOTSTRAP_TABLE_BYTES=196608!)
    off_bt, off_pa = 80, 68
    loc_src = (CLEAN_BT_BASE / 'source/xnu/osfmk/arm64/locore.s').read_text('utf-8')
    loc_src = rep_once(
        loc_src,
        'el0_synchronous_vector_64_long:\n\tEL0_64_VECTOR\tsync\n',
        'el0_synchronous_vector_64_long:\n'
        '#if defined(ARM64_BOARD_CONFIG_BCM2837) && !__ARM_KERNEL_PROTECT__ && !CONFIG_SPTM\n'
        '\tcmn\t\tw16, #3\n\tccmn\t\tw16, #4, #4, ne\n\tb.eq\t\tLel0_fast_timebase_trap\n'
        'Lel0_synchronous_vector_64_slow:\n#endif\n\tEL0_64_VECTOR\tsync\n',
        'locore entry',
    )
    loc_src = rep_once(
        loc_src,
        'el0_serror_vector_64_long:\n\tEL0_64_VECTOR\tserror\n\tEL0_64_VECTOR_SWITCH_TO_KERN_STACK\n\tadrp\tx1, EXT(fleh_serror)@page\t\t\t\t// load address for fleh\n\tadd\t\tx1, x1, EXT(fleh_serror)@pageoff\n\tb\t\tfleh_dispatch64\n',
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
        '\tisb\t\tsy\n\tmrs\t\tx0, CNTVCT_EL0\n'
        f'\tldr\t\tx4, [x2, #{off_bt}]\n'
        '\tcmp\t\tx1, x4\n\tb.ne\t\t2b\n\tdmb\t\tish\n\tldr\t\tx4, [x5]\n\tcmp\t\tx6, x4\n\tb.ne\t\t1b\n'
        '\tadd\t\tx0, x0, x1\n\tadd\t\tx0, x0, x6\n\tldp\t\tx5, x6, [sp], #16\n'
        '\tldp\t\tx3, x4, [sp, #16]\n\tldp\t\tx1, x2, [sp], #32\n\teret\n\tdsb\t\tnsh\n\tisb\n'
        'Lel0_fast_timebase_fallback:\n'
        '\tldp\t\tx3, x4, [sp, #16]\n\tldp\t\tx1, x2, [sp], #32\n\tb\t\tLel0_synchronous_vector_64_slow\n#endif\n',
        'locore fast-trap body',
    )
    assert 'CNTVCTSS_EL0' not in loc_src
    loc_p = WORK / 'locore.s'
    loc_p.write_text(loc_src, 'utf-8')
    loc_cmd = list(xres['298']['command'])
    loc_cmd = [str(loc_p) if a.endswith('/locore.s') else a for a in loc_cmd]
    loc_cmd[loc_cmd.index('-o') + 1] = str(WORK / 'locore.o')
    ins_l = loc_cmd.index('-I') if '-I' in loc_cmd else loc_cmd.index('-o')
    loc_cmd = loc_cmd[:ins_l] + [
        '-I', str(H39A_WORK / 'asm_inc'),
        '-I', str(CLEAN_BT_BASE / 'source/xnu/osfmk/arm64'),
    ] + loc_cmd[ins_l:]
    loc_obj = WORK / 'locore.o'
    run(loc_cmd, 'compile-locore-h39b', cwd=xnu_osfmk_cwd)
    assert mod_init_size(loc_obj) == 0
    assert_sym_parity(
        REC_WORK / 'xnu_objs/locore.o', loc_obj, 'locore.o',
        allow_added_undef={'_kdbg_typefilter', '_kdbg_trace_emit_ptr', '_kdebug_enable', '_mach_absolutetime_asleep', '_timebase_validation'},
    )
    print('[PASS] 1c-2. locore.o (fast-trap -3/-4 ISB+CNTVCT_EL0, off_bt=0x50, off_pa=0x44)', flush=True)

    # ------------------------------------------------------------------
    # 1d. sched_clutch.o (job 106): aligned TH_BUCKET_* + EldenBaldurEdge.h + opt-in elden-prime-first=0/1/2
    # ------------------------------------------------------------------
    sc_src = (REC_WORK / 'xnu_objs/src/osfmk/kern/sched_clutch.c').read_text('utf-8')
    sc_src = '#include "EldenBaldurEdge.h"\n' + sc_src
    sc_src = rep_once(
        sc_src,
        'static void\nsched_clutch_init(void)\n{\n'
        '\tif (!PE_parse_boot_argn("sched_clutch_bucket_group_interactive_pri", &sched_clutch_bucket_group_interactive_pri, sizeof(sched_clutch_bucket_group_interactive_pri))) {\n'
        '\t\tsched_clutch_bucket_group_interactive_pri = SCHED_CLUTCH_BUCKET_GROUP_INTERACTIVE_PRI_DEFAULT;\n'
        '\t}\n'
        '\tsched_timeshare_init();\n'
        '\tsched_clutch_tunables_init();\n'
        '}',
        'static int elden_prime_first_mode = 0;\n\n'
        'static processor_t\n'
        'sched_clutch_choose_processor_elden(processor_set_t pset, processor_t processor, thread_t thread)\n'
        '{\n'
        '\tif (elden_prime_first_mode != 0 &&\n'
        '\t    thread->bound_processor == PROCESSOR_NULL &&\n'
        '\t    thread->sched_pri < BASEPRI_RTQUEUES &&\n'
        '\t    pset != PROCESSOR_SET_NULL &&\n'
        '\t    !pset->is_SMT) {\n'
        '\t\tconst bool is_kern = (get_threadtask(thread) == kernel_task);\n'
        '\t\tconst bool eligible = elden_baldur_edge_want_prime(is_kern, false, false, 0u,\n'
        '\t\t    (uint32_t)thread->th_sched_bucket, true, true);\n'
        '\t\tconst uint64_t idle_primary_map = (pset->cpu_state_map[PROCESSOR_IDLE] &\n'
        '\t\t    pset->primary_map & pset->recommended_bitmask);\n'
        '\t\tconst int hint_cpu = (processor != PROCESSOR_NULL) ? processor->cpu_id : -1;\n'
        '\t\tconst int pcpu = elden_sched_clutch_choose_prime_idle(idle_primary_map, eligible, hint_cpu);\n'
        '\t\tif (pcpu >= 0) {\n'
        '\t\t\tprocessor_t cand = processor_array[pcpu];\n'
        '\t\t\tif (cand != PROCESSOR_NULL && cand->processor_set == pset &&\n'
        '\t\t\t    cand->is_recommended && cand->state == PROCESSOR_IDLE) {\n'
        '\t\t\t\treturn cand;\n'
        '\t\t\t}\n'
        '\t\t}\n'
        '\t}\n'
        '\treturn choose_processor(pset, processor, thread);\n'
        '}\n\n'
        'static void\nsched_clutch_init(void)\n{\n'
        '\tif (!PE_parse_boot_argn("sched_clutch_bucket_group_interactive_pri", &sched_clutch_bucket_group_interactive_pri, sizeof(sched_clutch_bucket_group_interactive_pri))) {\n'
        '\t\tsched_clutch_bucket_group_interactive_pri = SCHED_CLUTCH_BUCKET_GROUP_INTERACTIVE_PRI_DEFAULT;\n'
        '\t}\n'
        '\tif (PE_parse_boot_argn("elden-prime-first", &elden_prime_first_mode, sizeof(elden_prime_first_mode))) {\n'
        '\t\tif (elden_prime_first_mode < 0) { elden_prime_first_mode = 0; }\n'
        '\t\tif (elden_prime_first_mode > 2) { elden_prime_first_mode = 2; }\n'
        '\t}\n'
        '\tkprintf("ELDEN_PRIME_FIRST mode=%d\\n", elden_prime_first_mode);\n'
        '\tsched_timeshare_init();\n'
        '\tsched_clutch_tunables_init();\n'
        '}',
        'sched_clutch.c prime-first init+choose_processor',
    )
    sc_src = rep_once(
        sc_src,
        'const struct sched_dispatch_table sched_clutch_dispatch = {',
        'static processor_t sched_clutch_choose_processor_elden(processor_set_t, processor_t, thread_t);\n\nconst struct sched_dispatch_table sched_clutch_dispatch = {',
        'sched_clutch.c fwd decl',
    )
    sc_src = rep_once(
        sc_src,
        '\t.choose_processor                               = choose_processor,\n\t.processor_enqueue                              = sched_clutch_processor_enqueue,',
        '\t.choose_processor                               = sched_clutch_choose_processor_elden,\n\t.processor_enqueue                              = sched_clutch_processor_enqueue,',
        'sched_clutch.c dispatch hook',
    )
    sc_p = WORK / 'sched_clutch.c'
    sc_p.write_text(sc_src, 'utf-8')
    sc_ov = json.loads((REC_WORK / 'xnu_objs/sched_clutch.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(sc_ov, {
        'sched_clutch.c': str(sc_p),
        'EldenSchedClutchPolicy.h': str(MAIN / 'patches/xnu/EldenSchedClutchPolicy.h'),
    })
    sc_ov_p = WORK / 'sched_clutch.overlay.json'
    sc_ov_p.write_text(json.dumps(sc_ov), 'utf-8')
    sc_obj = WORK / 'sched_clutch.o'
    compile_xnu_tu('106', sc_obj, 'compile-sched_clutch-h39b', sc_ov_p, xnu_osfmk_cwd, [str(MAIN / 'patches/xnu')])
    assert b'ELDEN_PRIME_FIRST' in sc_obj.read_bytes()
    print(f'[PASS] 1d. sched_clutch.o (EldenBaldurEdge + prime-first, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1e. 692-attempt1.o (bind_vnops.c via -ivfsoverlay: bindfs_readdir leak fix)
    # ------------------------------------------------------------------
    bv_src = (CLEAN_BT_BASE / 'source/xnu/bsd/miscfs/bindfs/bind_vnops.c').read_text('utf-8')
    bv_src = rep_once(
        bv_src,
        '\t\tauio = uio_create(1, 0, UIO_SYSSPACE, UIO_READ);\n'
        '\t\tuio_addiov(auio, (uintptr_t)bufptr, bufsize);\n'
        '\t\tuio_setoffset(auio, uio_offset(uio));\n'
        '\t\terror = VNOP_READDIR(lvp, auio, ap->a_flags, ap->a_eofflag, ap->a_numdirent, ap->a_context);\n'
        '\t\tvnode_put(lvp);\n'
        '\t\tif (error != 0) {\n'
        '\t\t\tgoto lb_end;\n'
        '\t\t}',
        '\t\tauio = uio_create(1, 0, UIO_SYSSPACE, UIO_READ);\n'
        '\t\tif (auio == NULL) {\n'
        '\t\t\tkfree_data(bufptr, bufsize);\n'
        '\t\t\tvnode_put(lvp);\n'
        '\t\t\treturn ENOMEM;\n'
        '\t\t}\n'
        '\t\tuio_addiov(auio, (uintptr_t)bufptr, bufsize);\n'
        '\t\tuio_setoffset(auio, uio_offset(uio));\n'
        '\t\terror = VNOP_READDIR(lvp, auio, ap->a_flags, ap->a_eofflag, ap->a_numdirent, ap->a_context);\n'
        '\t\tvnode_put(lvp);\n'
        '\t\tif (error != 0) {\n'
        '\t\t\tuio_free(auio);\n'
        '\t\t\tkfree_data(bufptr, bufsize);\n'
        '\t\t\tgoto lb_end;\n'
        '\t\t}',
        'bind_vnops.c bindfs_readdir leak fix',
    )
    bv_p = WORK / 'bind_vnops.c'
    bv_p.write_text(bv_src, 'utf-8')
    bv_ov = json.loads((REC_WORK / 'xnu_objs/master_standalone.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(bv_ov, {'bind_vnops.c': str(bv_p)})
    bv_ov_p = WORK / 'bind_vnops.overlay.json'
    bv_ov_p.write_text(json.dumps(bv_ov), 'utf-8')
    bv_obj = WORK / '692-attempt1.o'
    compile_xnu_tu('692', bv_obj, 'compile-bind_vnops-h39b', bv_ov_p, xnu_bsd_cwd)
    assert_sym_parity(
        pathlib.Path('/root/elden-r86-work/gb6-p5-xnu-noubsan-lse/692-attempt1.o'),
        bv_obj, '692-attempt1.o',
    )
    bv_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', '-r', str(bv_obj)], text=True)
    assert bv_dis.count('_uio_free') >= 2, f'bind_vnops.o missing error-path uio_free call (found {bv_dis.count("_uio_free")})!'
    print('[PASS] 1e. 692-attempt1.o (bindfs_readdir error-path leak fixed via overlay, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1f. EldenBootDiagExport.o + kpi_vfs.o (job 387)
    # ------------------------------------------------------------------
    bde_obj = WORK / 'EldenBootDiagExport.o'
    bde_ov = json.loads((REC_WORK / 'xnu_objs/master_standalone.overlay.json').read_text('utf-8'))
    bde_ov_p = WORK / 'EldenBootDiagExport.overlay.json'
    bde_ov_p.write_text(json.dumps(bde_ov), 'utf-8')
    bde_cmd = strip_ubsan_and_fp(list(xres['584']['command']))
    bde_cmd[bde_cmd.index('-ivfsoverlay') + 1] = str(bde_ov_p)
    for i in range(len(bde_cmd) - 1, -1, -1):
        if bde_cmd[i].endswith('source-overlay.json'):
            bde_cmd[i] = str(bde_ov_p)
            break
    bde_cmd[bde_cmd.index('-o') + 1] = str(bde_obj)
    for i in range(len(bde_cmd) - 1, -1, -1):
        if bde_cmd[i].endswith('.c'):
            bde_cmd[i] = str(MAIN / 'patches/xnu/EldenBootDiagExport.c')
            break
    bde_cmd = [a for a in bde_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_b = bde_cmd.index('-cc1') + 1 if '-cc1' in bde_cmd else 1
    bde_cmd = bde_cmd[:ins_b] + [*MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'patches/xnu')] + bde_cmd[ins_b:]
    ins_bo = bde_cmd.index('-o')
    bde_cmd = bde_cmd[:ins_bo] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + bde_cmd[ins_bo:]
    run(bde_cmd, 'compile-EldenBootDiagExport-h39b', cwd=xnu_bsd_cwd)
    assert_zero_fp(bde_obj, 'EldenBootDiagExport.o')
    assert mod_init_size(bde_obj) == 0
    assert_sym_parity(
        REC_WORK / 'xnu_objs/EldenBootDiagExport.o', bde_obj, 'EldenBootDiagExport.o',
        allow_added_undef={'_IOFreeAligned'},
        allow_removed_undef={'___ubsan_handle_add_overflow_minimal'},
    )

    kpi_ov = json.loads((REC_WORK / 'xnu_objs/kpi_vfs.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(kpi_ov, {'EldenVfsBulkEpoch.c': str(MAIN / 'patches/xnu/EldenVfsBulkEpoch.c')})
    kpi_ov_p = WORK / 'kpi_vfs.overlay.json'
    kpi_ov_p.write_text(json.dumps(kpi_ov), 'utf-8')
    kpi_obj = WORK / 'kpi_vfs.o'
    compile_xnu_tu('387', kpi_obj, 'compile-kpi_vfs-h39b', kpi_ov_p, xnu_bsd_cwd, [str(MAIN / 'patches/xnu')])
    assert_sym_parity(
        REC_WORK / 'xnu_objs/kpi_vfs.o', kpi_obj, 'kpi_vfs.o',
        allow_added_undef={'__disable_preemption', '__enable_preemption'},
        allow_removed_undef={'___ubsan_handle_add_overflow_minimal', '___ubsan_handle_mul_overflow_minimal', '___ubsan_handle_sub_overflow_minimal'},
    )
    print('[PASS] 1f. EldenBootDiagExport.o (seqlock) + kpi_vfs.o (disable_preemption), 0 FP/SIMD', flush=True)

    # ------------------------------------------------------------------
    # 1g. libEldenPmicClient.a: CpuPerfSurvey.o (FRESH GovernorSource.policy() C3/C4/C5!)
    # ------------------------------------------------------------------
    pmic_ar_dir = WORK / 'pmic_ar'
    pmic_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H37D_WORK / 'libEldenPmicClient.a')], 'pmic-extract-h39b', cwd=pmic_ar_dir)
    cpupower_dir = WORK / 'cpupower'
    shutil.copytree(H36D_WORK / 'cpupower', cpupower_dir)
    (cpupower_dir / 'EldenCpuFreqPolicy.h').write_bytes(GovernorSource.policy())
    shutil.copy2(MAIN / 'drivers/EldenCpuPower/GovernorControl.h', cpupower_dir / 'GovernorControl.h')
    shutil.copy2(MAIN / 'drivers/EldenCpuPower/MemlatPolicy.h', cpupower_dir / 'MemlatPolicy.h')
    cps_cpp = cpupower_dir / 'CpuPerfSurvey.cpp'
    cps_txt = cps_cpp.read_text('utf-8')
    gov_start = cps_txt.index('/* SPDX-License-Identifier: BSD-2-Clause-Patent */\n/* Continuous 8-core SM8750P SCMI load-aware DVFS governor')
    gov_end = cps_txt.index('\nstatic void worker(void *,wait_result_t){', gov_start)
    new_gov_inc = (MAIN / 'drivers/EldenCpuPower/RuntimeFull8Core.inc').read_text('utf-8')
    cps_txt = cps_txt[:gov_start] + new_gov_inc + '\n' + cps_txt[gov_end:]
    cps_cpp.write_text(cps_txt, encoding='utf-8')

    cps_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/CpuPerfSurvey.cpp'))
    cps_cmd = strip_ubsan_and_fp(list(nres[str(cps_idx)]['command']))
    cvi = cps_cmd.index('-ivfsoverlay') + 1
    cov = json.loads(pathlib.Path(cps_cmd[cvi]).read_text('utf-8'))
    cov['fallthrough'] = True
    patch_vfs_overlay(cov, {p.name: str(p) for p in cpupower_dir.iterdir() if p.is_file() and p.suffix in ('.cpp', '.h')})
    cov_p = WORK / 'CpuPerfSurvey.h39b.overlay.json'
    cov_p.write_text(json.dumps(cov), encoding='utf-8')
    cps_cmd[cvi] = str(cov_p)
    for i in range(len(cps_cmd) - 1, -1, -1):
        if cps_cmd[i].endswith('/CpuPerfSurvey.cpp'):
            cps_cmd[i] = str(cps_cpp)
            break
    new_cps_obj = WORK / 'CpuPerfSurvey.o'
    cps_cmd[cps_cmd.index('-o') + 1] = str(new_cps_obj)
    cps_cmd = [a for a in cps_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_cp = cps_cmd.index('-cc1') + 1
    cps_cmd = cps_cmd[:ins_cp] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(cpupower_dir),
        '-I', str(MAIN / 'drivers/EldenCpuPower'),
        '-I', str(MAIN / 'drivers/EldenThermal'),
        '-I', str(MAIN / 'drivers/EldenGpu/upstream'),
    ] + cps_cmd[ins_cp:]
    ins_cpo = cps_cmd.index('-o')
    cps_cmd = cps_cmd[:ins_cpo] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float'] + cps_cmd[ins_cpo:]
    cps_cwd = CLEAN_BT_BASE / 'native/build/project/records/battery-telemetry-20261108/build'
    run(cps_cmd, 'cpupower-survey-compile-h39b', cwd=cps_cwd if cps_cwd.exists() else gpu_cwd)
    assert mod_init_size(new_cps_obj) == 0
    assert_zero_fp(new_cps_obj, 'CpuPerfSurvey.o')
    cps_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', '-r', str(new_cps_obj)], text=True)
    bad_calls = [ln.strip() for ln in cps_dis.splitlines() if re.search(r'\b(bl|b)\b.*_elden_thermal_(now|info|seq)', ln)]
    assert not bad_calls, f'CpuPerfSurvey.o branches into thermal data symbol: {bad_calls[:5]}'
    shutil.copy2(new_cps_obj, pmic_ar_dir / 'CpuPerfSurvey.o')
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pmic_ar = pmic_ar_dir / 'libEldenPmicClient.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_pmic_ar, *pmic_members], 'ar-libEldenPmicClient-h39b', cwd=pmic_ar_dir)
    print(f'[PASS] 1g. libEldenPmicClient.a rebuilt (CpuPerfSurvey.o C1-C5 + real OPPs + touch-wake, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1h. libNativeLegacyDisplay.late.a: EldenHidGlue.o (touch wake hook)
    # ------------------------------------------------------------------
    disp_ar_dir = WORK / 'disp_ar'
    disp_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H37D_WORK / 'libNativeLegacyDisplay.late.a')], 'disp-extract-h39b', cwd=disp_ar_dir)
    old_hid_o = WORK / 'EldenHidGlue.old.o'
    shutil.copy2(disp_ar_dir / 'EldenHidGlue.o', old_hid_o)
    hid_ov = json.loads((H36D_WORK / 'EldenHidGlue.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(hid_ov, {'EldenHidGlue.cpp': str(MAIN / 'scripts/driver-patches/EldenHidGlue.cpp')})
    hid_ov_p = WORK / 'EldenHidGlue.overlay.json'
    hid_ov_p.write_text(json.dumps(hid_ov), 'utf-8')
    hid_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/EldenHidGlue.cpp'))
    hid_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
    hid_cmd[hid_cmd.index('-ivfsoverlay') + 1] = str(hid_ov_p)
    new_hid_o = WORK / 'EldenHidGlue.o'
    hid_cmd[hid_cmd.index('-o') + 1] = str(new_hid_o)
    hid_cmd = [a for a in hid_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_h = hid_cmd.index('-cc1') + 1
    hid_cmd = hid_cmd[:ins_h] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', str(MAIN / 'drivers/EldenNvt36536'),
        '-I', str(MAIN / 'drivers/EldenPen'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + hid_cmd[ins_h:]
    run(hid_cmd, 'compile-EldenHidGlue-h39b', cwd=gpu_cwd)
    assert_zero_fp(new_hid_o, 'EldenHidGlue.o')
    assert mod_init_size(new_hid_o) == mod_init_size(old_hid_o)
    assert_sym_parity(old_hid_o, new_hid_o, 'EldenHidGlue.o', allow_added_undef={'_elden_cpu_governor_wake_touch'})
    shutil.copy2(new_hid_o, disp_ar_dir / 'EldenHidGlue.o')
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_disp_ar = disp_ar_dir / 'libNativeLegacyDisplay.late.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_disp_ar, *disp_members], 'ar-libNativeLegacyDisplay-h39b', cwd=disp_ar_dir)
    print('[PASS] 1h. libNativeLegacyDisplay.late.a rebuilt (EldenHidGlue.o touch-wake, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1i. libEldenGpu.a: EldenGpuRuntime.o + NativeAdrenoPublish.o + NativeAdrenoSubmit.o
    # ------------------------------------------------------------------
    gpu_ar_dir = WORK / 'gpu_ar'
    gpu_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H39A_WORK / 'gpu_ar/libEldenGpu.a')], 'gpu-extract-h39b', cwd=gpu_ar_dir)
    gpu_pinned = H39A_WORK / 'gpu_pinned'
    gpu_opps = H39A_WORK / 'gpu_opps'
    gpu_fw = H39A_WORK / 'gpu_fw'
    gp_src = gpu_pinned / 'sources'
    gpu_hdrs = H37D_WORK / 'gpu_hdrs'
    gov_base = json.loads((H36D_WORK / 'gpu-runtime-compile-h33.overlay.json').read_text('utf-8'))

    def compile_gpu_tu(src_cpp: pathlib.Path, out_obj: pathlib.Path, label: str):
        gcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
        gov = json.loads(json.dumps(gov_base))
        for r in gov['roots']:
            if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
                r['external-contents'] = str(src_cpp)
        gov_p = WORK / f'{label}.overlay.json'
        gov_p.write_text(json.dumps(gov), encoding='utf-8')
        gcmd[gcmd.index('-ivfsoverlay') + 1] = str(gov_p)
        gcmd[gcmd.index('-o') + 1] = str(out_obj)
        for i in range(len(gcmd) - 1, -1, -1):
            if gcmd[i].endswith('.cpp'):
                gcmd[i] = str(src_cpp)
                break
        ins_g = gcmd.index('-cc1') + 1
        inc_list = [
            *MACRO_PREFIX_FLAGS,
            '-I', str(MAIN / 'drivers/EldenGpu'),
            '-I', str(MAIN / 'drivers/EldenGpu/upstream'),
            '-I', str(gpu_hdrs),
            '-I', str(H36D_WORK / 'smmu_src'),
            '-I', str(gpu_opps),
            '-I', str(gpu_fw),
            '-I', str(gp_src / 'soc'),
            '-I', str(gp_src / 'soc/kits/Sm8750Platform'),
            '-I', str(gp_src / 'gpu'),
            '-I', str(gp_src / 'pm4'),
            '-I', str(gp_src / 'firmware'),
            '-I', str(gp_src / 'metal'),
            '-I', str(gp_src / 'smmu'),
            '-I', str(RESEARCH / 'GopFramebuffer-official'),
            '-I', str(RESEARCH / 'UniXNU-sheng/platforms/qcom/Pagani/Bluetooth'),
            '-I', str(MAIN / 'drivers/EldenSmmu'),
            '-I', str(MAIN / 'soc/sm8750/include'),
            '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        ]
        gcmd = gcmd[:ins_g] + inc_list + gcmd[ins_g:]
        gcmd = [a for a in gcmd if a not in ('-vectorize-loops', '-vectorize-slp')]
        ins_o = gcmd.index('-o')
        gcmd = gcmd[:ins_o] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + gcmd[ins_o:]
        run(gcmd, label, cwd=gpu_cwd)
        assert_zero_fp(out_obj, out_obj.name)

    # EldenGpuRuntime.cpp from H39A + export elden_gpu_dcvs_last_busy
    rt_src = (H39A_WORK / 'EldenGpuRuntime.cpp').read_text('utf-8')
    rt_src = rep_once(
        rt_src,
        'static volatile uint32_t dcvsWindowSubmits=0,dcvsLeaseNotes=0;',
        'static volatile uint32_t dcvsWindowSubmits=0,dcvsLeaseNotes=0;\nextern "C" volatile uint32_t elden_gpu_dcvs_last_busy=0;',
        'EldenGpuRuntime.cpp decl dcvs_last_busy',
    )
    rt_src = rep_once(
        rt_src,
        '    __atomic_fetch_add(&dcvsWindowSubmits,1u,__ATOMIC_RELAXED);\n    __atomic_fetch_add(&dcvsLeaseNotes,1u,__ATOMIC_RELAXED);',
        '    __atomic_fetch_add(&dcvsWindowSubmits,1u,__ATOMIC_RELAXED);\n    __atomic_fetch_add(&dcvsLeaseNotes,1u,__ATOMIC_RELAXED);\n    __atomic_fetch_add(&elden_gpu_dcvs_last_busy,1u,__ATOMIC_RELEASE);',
        'EldenGpuRuntime.cpp inc dcvs_last_busy',
    )
    gpu_rt_cpp = WORK / 'EldenGpuRuntime.cpp'
    gpu_rt_cpp.write_text(rt_src, 'utf-8')
    new_gpu_rt_o = WORK / 'EldenGpuRuntime.o'
    compile_gpu_tu(gpu_rt_cpp, new_gpu_rt_o, 'compile-EldenGpuRuntime-h39b')
    assert mod_init_size(new_gpu_rt_o) == mod_init_size(H39A_WORK / 'EldenGpuRuntime.o')
    assert_sym_parity(H39A_WORK / 'EldenGpuRuntime.o', new_gpu_rt_o, 'EldenGpuRuntime.o', allow_added_def={'_elden_gpu_dcvs_last_busy'})

    # NativeAdrenoPublish.cpp from H39A + Red-Team P1 fall-through cleanup + mailbox backoff + ELDEN_GPU_PROBE cap 40
    pub_src = (H39A_WORK / 'NativeAdrenoPublish.cpp').read_text('utf-8')
    # Red-Team P1: NativeAdrenoRotatePresent.inc fall-through cleanup (strict 2/2 places)
    pub_src = rep_once(
        pub_src,
        '        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||\n'
        '            !gRotatePresent.ready || !gRotatePresent.vm) {\n'
        '            IOLockUnlock(g.lock);\n'
        '            return kIOReturnNotReady;\n'
        '        }\n'
        '        if (g.submit->',
        '        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||\n'
        '            !gRotatePresent.ready || !gRotatePresent.vm) {\n'
        '            rc = kIOReturnNotReady;\n'
        '        } else if (g.submit->',
        'NativeAdrenoPublish.cpp retireCompleted guard #1',
    )
    pub_src = rep_once(
        pub_src,
        '        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||\n'
        '            !gRotatePresent.vm) {\n'
        '            IOLockUnlock(g.lock);\n'
        '            return kIOReturnNotReady;\n'
        '        }\n'
        '        if (g.submit->',
        '        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||\n'
        '            !gRotatePresent.vm) {\n'
        '            rc = kIOReturnNotReady;\n'
        '        } else if (g.submit->',
        'NativeAdrenoPublish.cpp retireCompleted guard #2',
    )
    # Mailbox 1000 Hz IOSleep(1) -> backoff (100 ms screen-off / 20 ms no-owner / 1 ms active)
    pub_src = rep_once(
        pub_src,
        'void nativeAdrenoMailboxPoller(void *,wait_result_t)\n{',
        'extern "C" volatile uint32_t elden_screen_off_state __attribute__((weak_import));\n'
        'void nativeAdrenoMailboxPoller(void *,wait_result_t)\n{',
        'NativeAdrenoPublish.cpp decl screen_off',
    )
    pub_src = rep_once(
        pub_src,
        '    for(;;) {\n        IOSleep(1);\n        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n        if(!gMailboxOwner || !gMailboxWords)continue;',
        '    for(;;) {\n'
        '        const uint32_t mbOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '        IOSleep(mbOff?100u:((!gMailboxOwner||!gMailboxWords)?20u:1u));\n'
        '        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n'
        '        if(!gMailboxOwner || !gMailboxWords)continue;',
        'NativeAdrenoPublish.cpp mailbox backoff',
    )
    # Cap ELDEN_GPU_PROBE IOLog to 40
    pub_src = rep_once(
        pub_src,
        '        IOLog("ELDEN_GPU_PROBE[%s] %s\\n",connection->name_,line);',
        '        static uint32_t elden_probe_logs=0;\n'
        '        if(elden_probe_logs<40){elden_probe_logs++;IOLog("ELDEN_GPU_PROBE[%s] %s\\n",connection->name_,line);}',
        'NativeAdrenoPublish.cpp cap ELDEN_GPU_PROBE',
    )
    pub_cpp = WORK / 'NativeAdrenoPublish.cpp'
    pub_cpp.write_text(pub_src, 'utf-8')
    new_pub_o = WORK / 'NativeAdrenoPublish.o'
    compile_gpu_tu(pub_cpp, new_pub_o, 'compile-NativeAdrenoPublish-h39b')
    assert mod_init_size(new_pub_o) == mod_init_size(H39A_WORK / 'NativeAdrenoPublish.o')
    assert_sym_parity(H39A_WORK / 'NativeAdrenoPublish.o', new_pub_o, 'NativeAdrenoPublish.o',
                      allow_added_undef={'_elden_screen_off_state'})

    # NativeAdrenoSubmit.cpp from H36D + CAS swapLock + race-closed fireDisplayWatch + bounded inFlight drain
    sub_src = (H36D_WORK / 'NativeAdrenoSubmit.cpp').read_text('utf-8')
    sub_src = rep_once(
        sub_src,
        '    uint32_t inFlight;\n',
        '    uint32_t inFlight;\n    uint32_t swapLock;\n',
        'NativeAdrenoSubmit.cpp swapLock field',
    )
    sub_src = rep_once(
        sub_src,
        'void fireDisplayWatchIfClaimed()\n'
        '{\n'
        '    uint32_t expected=1u;\n'
        '    if(!__atomic_compare_exchange_n(&gDisplayWatch.armed,&expected,0u,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED))\n'
        '        return;\n'
        '    __atomic_fetch_add(&gDisplayWatch.inFlight,1u,__ATOMIC_SEQ_CST);\n'
        '    void (*cb)(void *)=__atomic_load_n(&gDisplayWatch.cb,__ATOMIC_SEQ_CST);\n'
        '    void *ctx=__atomic_load_n(&gDisplayWatch.ctx,__ATOMIC_ACQUIRE);\n'
        '    if(cb)cb(ctx);\n'
        '    __atomic_fetch_sub(&gDisplayWatch.inFlight,1u,__ATOMIC_RELEASE);\n'
        '}',
        'void fireDisplayWatchIfClaimed()\n'
        '{\n'
        '    __atomic_fetch_add(&gDisplayWatch.inFlight,1u,__ATOMIC_SEQ_CST);\n'
        '    uint32_t expected=1u;\n'
        '    if(!__atomic_compare_exchange_n(&gDisplayWatch.armed,&expected,0u,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED)){\n'
        '        __atomic_fetch_sub(&gDisplayWatch.inFlight,1u,__ATOMIC_RELEASE);\n'
        '        return;\n'
        '    }\n'
        '    void (*cb)(void *)=__atomic_load_n(&gDisplayWatch.cb,__ATOMIC_SEQ_CST);\n'
        '    void *ctx=__atomic_load_n(&gDisplayWatch.ctx,__ATOMIC_ACQUIRE);\n'
        '    if(cb)cb(ctx);\n'
        '    __atomic_fetch_sub(&gDisplayWatch.inFlight,1u,__ATOMIC_RELEASE);\n'
        '}',
        'NativeAdrenoSubmit.cpp race-closed fireDisplayWatchIfClaimed',
    )
    sub_src = rep_once(
        sub_src,
        'extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx)\n'
        '{\n'
        '    if(!cb) {\n'
        '        __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_SEQ_CST);\n'
        '        __atomic_store_n(&gDisplayWatch.cb,static_cast<void (*)(void *)>(nullptr),__ATOMIC_SEQ_CST);\n'
        '        while(__atomic_load_n(&gDisplayWatch.inFlight,__ATOMIC_SEQ_CST)!=0u) {}\n'
        '        __atomic_store_n(&gDisplayWatch.ctx,static_cast<void *>(nullptr),__ATOMIC_RELEASE);\n'
        '        return;\n'
        '    }\n'
        '    __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&gDisplayWatch.ctx,ctx,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&gDisplayWatch.cb,cb,__ATOMIC_RELEASE);\n'
        '}',
        'extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx)\n'
        '{\n'
        '    bool locked=false;\n'
        '    for(uint32_t w=0u;w<50000u;++w){\n'
        '        uint32_t lockExp=0u;\n'
        '        if(__atomic_compare_exchange_n(&gDisplayWatch.swapLock,&lockExp,1u,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED)){\n'
        '            locked=true; break;\n'
        '        }\n'
        '        IODelay(1);\n'
        '    }\n'
        '    if(!locked) return;\n'
        '    __atomic_store_n(&gDisplayWatch.armed,0u,__ATOMIC_SEQ_CST);\n'
        '    bool drained=true;\n'
        '    if(!ml_at_interrupt_context()){\n'
        '        for(uint32_t ms=0u;ms<50u && __atomic_load_n(&gDisplayWatch.inFlight,__ATOMIC_SEQ_CST)!=0u;++ms) IOSleep(1);\n'
        '    } else {\n'
        '        for(uint32_t spins=0u;spins<5000u && __atomic_load_n(&gDisplayWatch.inFlight,__ATOMIC_SEQ_CST)!=0u;++spins) IODelay(1);\n'
        '    }\n'
        '    if(__atomic_load_n(&gDisplayWatch.inFlight,__ATOMIC_SEQ_CST)!=0u) drained=false;\n'
        '    if(!drained){ __atomic_store_n(&gDisplayWatch.swapLock,0u,__ATOMIC_RELEASE); return; }\n'
        '    __atomic_store_n(&gDisplayWatch.cb,static_cast<void (*)(void *)>(nullptr),__ATOMIC_SEQ_CST);\n'
        '    __atomic_thread_fence(__ATOMIC_SEQ_CST);\n'
        '    __atomic_store_n(&gDisplayWatch.ctx,cb?ctx:static_cast<void *>(nullptr),__ATOMIC_RELEASE);\n'
        '    if(cb) __atomic_store_n(&gDisplayWatch.cb,cb,__ATOMIC_RELEASE);\n'
        '    __atomic_store_n(&gDisplayWatch.swapLock,0u,__ATOMIC_RELEASE);\n'
        '}',
        'NativeAdrenoSubmit.cpp bounded display_wake drain',
    )
    sub_cpp = WORK / 'NativeAdrenoSubmit.cpp'
    sub_cpp.write_text(sub_src, 'utf-8')
    old_sub_o = extract_ar_member(H39A_WORK / 'gpu_ar/libEldenGpu.a', 'NativeAdrenoSubmit.o', WORK / 'NativeAdrenoSubmit.old.o')
    new_sub_o = WORK / 'NativeAdrenoSubmit.o'
    compile_gpu_tu(sub_cpp, new_sub_o, 'compile-NativeAdrenoSubmit-h39b')
    assert mod_init_size(new_sub_o) == mod_init_size(old_sub_o)
    assert_sym_parity(old_sub_o, new_sub_o, 'NativeAdrenoSubmit.o', allow_added_undef={'_IODelay', '_IOSleep', '_ml_at_interrupt_context'})

    shutil.copy2(new_gpu_rt_o, gpu_ar_dir / 'EldenGpuRuntime.o')
    shutil.copy2(new_pub_o, gpu_ar_dir / 'NativeAdrenoPublish.o')
    shutil.copy2(new_sub_o, gpu_ar_dir / 'NativeAdrenoSubmit.o')
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_gpu_ar = gpu_ar_dir / 'libEldenGpu.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_gpu_ar, *gpu_members], 'ar-libEldenGpu-h39b', cwd=gpu_ar_dir)
    print('[PASS] 1i. libEldenGpu.a rebuilt (Runtime + Publish + Submit, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1j. libShengUfs.a: REBUILD ShengUfs.o with Red-Team P1 halt sync BEFORE gQueueFinalStop=1u
    # ------------------------------------------------------------------
    ufs_ar_dir = WORK / 'ufs_ar'
    ufs_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H39A_WORK / 'ufs_ar/libShengUfs.a')], 'ufs-extract-h39b', cwd=ufs_ar_dir)
    old_ufs_o = WORK / 'ShengUfs.old.o'
    shutil.copy2(ufs_ar_dir / 'ShengUfs.o', old_ufs_o)
    ufs_src_dir = WORK / 'ufs_src'
    shutil.copytree(H39A_WORK / 'ufs_src', ufs_src_dir)
    ec_p = ufs_src_dir / 'EldenUfsCompletion.inc'
    ec_txt = ec_p.read_text('utf-8')
    ec_txt = rep_once(
        ec_txt,
        'extern "C" void elden_ufs_queue_halt(){\n'
        '    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);\n'
        '    eldenUfsIrqStop();\n'
        '    thread_wakeup((event_t)&gQueuePool);\n'
        '    if(gHost.hc){\n'
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '    }\n'
        '    if(__atomic_load_n(&gHost.ready,__ATOMIC_ACQUIRE)&&gHost.hc&&!read32(gHost.hc,0x58)&&!panic_active()){\n'
        '        (void)eldenUfsHaltSyncCache();\n'
        '    }',
        'extern "C" void elden_ufs_queue_halt(){\n'
        '    eldenUfsIrqStop();\n'
        '    if(gHost.hc){\n'
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '    }\n'
        '    if(__atomic_load_n(&gHost.ready,__ATOMIC_ACQUIRE)&&gHost.hc&&!read32(gHost.hc,0x58)&&!panic_active()){\n'
        '        (void)eldenUfsHaltSyncCache();\n'
        '    }\n'
        '    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);\n'
        '    thread_wakeup((event_t)&gQueuePool);',
        'EldenUfsCompletion.inc halt sync before gQueueFinalStop',
    )
    assert ec_txt.index('eldenUfsHaltSyncCache()') < ec_txt.index('__atomic_store_n(&gQueueFinalStop,1u')
    ec_p.write_text(ec_txt, encoding='utf-8')
    ufs_ov = json.loads((H39A_WORK / 'ShengUfs.overlay.json').read_text('utf-8'))
    for r in ufs_ov.get('roots', []):
        ec = r.get('external-contents', '')
        if '/stage7-fullstack-h39a-110g/ufs_src/' in ec:
            r['external-contents'] = ec.replace('/stage7-fullstack-h39a-110g/ufs_src/', '/stage7-fullstack-h39b-110g/ufs_src/')
    ufs_ov_p = WORK / 'ShengUfs.overlay.json'
    ufs_ov_p.write_text(json.dumps(ufs_ov), encoding='utf-8')
    ufs_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeUfs.cpp'))
    ufs_cmd = strip_ubsan_and_fp(list(nres[str(ufs_idx)]['command']))
    ufs_cmd[ufs_cmd.index('-ivfsoverlay') + 1] = str(ufs_ov_p)
    new_ufs_o = WORK / 'ShengUfs.o'
    ufs_cmd[ufs_cmd.index('-o') + 1] = str(new_ufs_o)
    ins_u = ufs_cmd.index('-cc1') + 1
    ufs_cmd = ufs_cmd[:ins_u] + [
        *MACRO_PREFIX_FLAGS,
        '-D', 'ELDEN_DATA_STORE=1',
        '-I', str(ufs_src_dir),
        '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', str(MAIN / 'drivers/EldenPersistentData'),
        '-I', str(MAIN / 'drivers/EldenUfsQueue'),
        '-I', str(MAIN / 'drivers/EldenUfsQueue/upstream'),
        '-I', str(MAIN / 'drivers/EldenUfsIdle'),
        '-I', str(MAIN / 'drivers/EldenUfsWait'),
        '-I', str(MAIN / 'drivers/EldenSmmu'),
        '-I', str(MAIN / 'drivers/EldenStorageMedium'),
        '-I', str(STAGE6),
        '-I', str(MAIN / 'drivers/EldenUsbXdci'),
        '-I', str(MAIN / 'drivers'),
        '-I', str(MAIN / 'package'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
        '-fwarn-stack-size=512',
    ] + ufs_cmd[ins_u:]
    ufs_cwd = CLEAN_BT_BASE / 'units/working/ShengUfs'
    run(ufs_cmd, 'compile-ShengUfs-h39b', cwd=ufs_cwd if ufs_cwd.exists() else WORK)
    assert_zero_fp(new_ufs_o, 'ShengUfs.o')
    assert mod_init_size(new_ufs_o) == mod_init_size(old_ufs_o)
    assert_sym_parity(old_ufs_o, new_ufs_o, 'ShengUfs.o')
    shutil.copy2(new_ufs_o, ufs_ar_dir / 'ShengUfs.o')
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_ufs_ar = ufs_ar_dir / 'libShengUfs.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_ufs_ar, *ufs_members], 'ar-libShengUfs-h39b', cwd=ufs_ar_dir)
    print('[PASS] 1j. libShengUfs.a rebuilt (ShengUfs.o eldenUfsHaltSyncCache BEFORE gQueueFinalStop=1u, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1k. libEldenVideo.a: PianoVideoVTHost.o (heap-allocated b[4096]/b[2048])
    #     Uses exact h36d:3726-3768 recipe (hid_idx command + PianoVideoVTHost.cpp + 21H461 offsets)
    # ------------------------------------------------------------------
    vid_ar_dir = WORK / 'vid_ar'
    vid_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H36D_WORK / 'vid_ar/libEldenVideo.a')], 'vid-extract-h39b', cwd=vid_ar_dir)
    old_vt_o = WORK / 'PianoVideoVTHost.old.o'
    shutil.copy2(vid_ar_dir / 'PianoVideoVTHost.o', old_vt_o)
    hid_idx_vt = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeHidInput.cpp'))
    vt_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx_vt)]['command']))
    if '-ivfsoverlay' in vt_cmd:
        vti = vt_cmd.index('-ivfsoverlay') + 1
        vtov = json.loads(pathlib.Path(vt_cmd[vti]).read_text('utf-8'))
        vtov['fallthrough'] = True
        vt_ov_p = WORK / 'PianoVideoVTHost.overlay.json'
        vt_ov_p.write_text(json.dumps(vtov), encoding='utf-8')
        vt_cmd[vti] = str(vt_ov_p)
    for i in range(len(vt_cmd) - 1, -1, -1):
        if vt_cmd[i].endswith('/NativeHidInput.cpp'):
            vt_cmd[i] = str(MAIN / 'drivers/EldenVideo/vt/PianoVideoVTHost.cpp')
            break
    raw_vt_o = WORK / 'PianoVideoVTHost.raw.o'
    new_vt_o = WORK / 'PianoVideoVTHost.o'
    vt_cmd[vt_cmd.index('-o') + 1] = str(raw_vt_o)
    ins_v = vt_cmd.index('-cc1') + 1
    vid_src_dir = MAIN / 'drivers/EldenVideo'
    extra_vt_incs = [
        *MACRO_PREFIX_FLAGS,
        '-DPIANO_VIDEO_VT_IPADOS17_21H461_OFFSETS=1',
        '-I', str(vid_src_dir),
        '-I', str(vid_src_dir / 'include'),
        '-I', str(vid_src_dir / 'common'),
        '-I', str(vid_src_dir / 'vt'),
        '-I', str(STAGE6),
        '-I', str(CLEAN_BT_BASE / 'source/xnu/iokit'),
        '-I', str(CLEAN_BT_BASE / 'source/xnu/bsd'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ]
    vt_cmd = vt_cmd[:ins_v] + extra_vt_incs + vt_cmd[ins_v:]
    run(vt_cmd, 'compile-PianoVideoVTHost-h39b', cwd=gpu_cwd)
    if mod_init_size(raw_vt_o):
        run([LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func', raw_vt_o, new_vt_o], 'strip-PianoVideoVTHost-h39b', cwd=WORK)
    else:
        shutil.copy2(raw_vt_o, new_vt_o)
    assert_zero_fp(new_vt_o, 'PianoVideoVTHost.o')
    assert mod_init_size(new_vt_o) == 0
    assert b'kernel surface id %u format %08x' in new_vt_o.read_bytes(), '21H461 kernelSurfaceFor missing in PianoVideoVTHost.o'
    shutil.copy2(new_vt_o, vid_ar_dir / 'PianoVideoVTHost.o')
    vid_members = sorted(p.name for p in vid_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_vid_ar = vid_ar_dir / 'libEldenVideo.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_vid_ar, *vid_members], 'ar-libEldenVideo-h39b', cwd=vid_ar_dir)
    print('[PASS] 1k. libEldenVideo.a rebuilt (PianoVideoVTHost.o heap buffers, 21H461 offsets, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 2. Link native.macho, Prelink 30/30, Entry prep
    # ------------------------------------------------------------------
    orig_fl = (H39A_WORK / 'link.filelist').read_text('utf-8').splitlines()
    new_fl = []
    swaps = {
        'kern_exec.o': ke_obj, 'rtclock.o': rt_obj, '568-attempt1.o': kd_obj,
        'locore.o': loc_obj, 'sched_clutch.o': sc_obj, '692-attempt1.o': bv_obj,
        'EldenBootDiagExport.o': bde_obj, 'kpi_vfs.o': kpi_obj,
    }
    swapped_cnt = {k: 0 for k in swaps}
    for line in orig_fl:
        s = line.strip()
        if not s:
            continue
        nm_p = pathlib.Path(s).name
        if nm_p in swaps:
            new_fl.append(str(swaps[nm_p]))
            swapped_cnt[nm_p] += 1
        else:
            new_fl.append(s)
    assert all(v == 1 for v in swapped_cnt.values()), f'Unexpected object swaps: {swapped_cnt}'
    fl_p = WORK / 'link.filelist'
    fl_p.write_text('\n'.join(new_fl) + '\n', encoding='utf-8')

    lc = json.loads((H39A_WORK / 'link_cmd.json').read_text('utf-8'))
    native_macho = WORK / 'native.macho'
    ar_map = {
        '/libEldenPmicClient.a': new_pmic_ar,
        '/libNativeLegacyDisplay.late.a': new_disp_ar,
        '/libEldenGpu.a': new_gpu_ar,
        '/libShengUfs.a': new_ufs_ar,
        '/libEldenVideo.a': new_vid_ar,
    }
    ar_cnt = {k: 0 for k in ar_map}
    new_lc = []
    skip_next = False
    for a in lc:
        if skip_next:
            skip_next = False
            continue
        if a == '-o':
            new_lc += ['-o', str(native_macho)]
            skip_next = True
        elif a == '-filelist':
            new_lc += ['-filelist', str(fl_p)]
            skip_next = True
        else:
            hit = False
            for suf, p in ar_map.items():
                if a.endswith(suf):
                    new_lc.append(('-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else '') + str(p))
                    ar_cnt[suf] += 1
                    hit = True
                    break
            if not hit:
                new_lc.append(a)
    assert all(v == 1 for v in ar_cnt.values()), f'Unexpected ar swaps: {ar_cnt}'
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), encoding='utf-8')
    run(new_lc, 'link-h39b-110g', WORK)
    mi = mod_init_size(native_macho)
    print(f'[INFO] 2a. native.macho linked ({native_macho.stat().st_size} B, mod_init={mi} B)', flush=True)
    assert mi == 824, f'__mod_init_func={mi} != 824!'

    k_macho = WORK / 'kernel.macho'
    k_json = WORK / 'kernel.json'
    orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((MAIN / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [
        sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
        '--kernel', str(native_macho),
        '--prelinked', str(ORIG_KC),
        '--slide=' + str(orig_meta['slide']),
        '--output', str(k_macho),
    ]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan.get('early-security-initializers', pplan.get('early_security_initializers', [])):
        pre += ['--early-security-init', n]
    run(pre, 'prelink-h39b-110g', WORK)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] 2b. Prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(MAIN / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', str(CLANG)], 'entry-h39b-110g', WORK)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # ------------------------------------------------------------------
    # 3. AVB-sign [H39b]-110g images (ALL [[entry]] stripped of amfi_get_out_of_my_way!)
    # ------------------------------------------------------------------
    h39a_prod_img = H39A_WIN / 'boot-signed-h39a-110g-165hz-full.img'
    h39a_bench_img = H39A_WIN / 'boot-signed-h39a-110g-120hz-pixreg-bench.img'
    h39a_raw, decomp_prod, fat_off, fat_prod = extract_fat(h39a_prod_img)
    _, _, _, fat_bench = extract_fat(h39a_bench_img)
    loader_b = fat_prod.read('EFI/BOOT/BOOTAA64.EFI')
    data_b = fat_prod.read('EFI/UniXNU/Payloads/data.packed')
    adt_b = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.adt')
    gpu_prod = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon')
    tc_prod = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
    gpu_bench = fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon')
    tc_bench = fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
    shim_b = decomp_prod[:0x1000]
    uefi_b = decomp_prod[0x1000:fat_off]

    base_toml = fat_prod.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    base_tpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', base_toml)
    # Strip amfi_get_out_of_my_way from ALL [[entry]] items (fixes H39a basic-off Red-Team P1!)
    base_tpl = re.sub(r'\s*amfi_get_out_of_my_way(?:=[^\s"]*)?', '', base_tpl)
    base_tpl = re.sub(r'title = "[^"]+"', 'title = "UniXNU Stage7 H39b-110g (Goal 16 Sprint 16B)"', base_tpl, count=1)
    assert 'amfi_get_out_of_my_way' not in base_tpl
    assert 'timeout = 8' in base_tpl
    old_args = re.search(r'id = "xnu".*?args = "([^"]+)"', base_tpl, re.S).group(1)

    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    def make_img(name: str, new_args: str, tc_blob: bytes, gpu_blob: bytes, max_args: int) -> dict:
        expanded = new_args.replace('@SESSION@', '0' * 16)
        alen = len(expanded.encode('utf-8'))
        assert alen <= max_args, f'{name}: boot-args {alen} B > max {max_args} B'
        toks = set(expanded.split())
        assert 'amfi_get_out_of_my_way' not in toks
        assert 'elden-audio=0' in toks and 'efcc=0' in toks and 'efcc=1' not in toks
        assert 'elden-dpu-panel-off=0' in toks
        tpl = base_tpl.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        ident = (
            ek_b + tpl.encode() + adt_b
            + hashlib.sha256(tc_blob).digest() + hashlib.sha256(gpu_blob).digest()
            + hashlib.sha256(shim_b).digest() + hashlib.sha256(data_b).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        menu = tpl.replace('@SESSION@', sess)
        fat_img = build_fat16_84m({
            'EFI/BOOT/BOOTAA64.EFI': loader_b,
            'EFI/UniXNU/unixnu.toml': menu.encode('utf-8'),
            'EFI/UniXNU/Payloads/kernel.macho': ek_b,
            'EFI/UniXNU/Payloads/data.packed': data_b,
            'EFI/UniXNU/Payloads/kernel.macho.trustcache': tc_blob,
            'EFI/UniXNU/Payloads/kernel.macho.adt': adt_b,
            'EFI/UniXNU/Payloads/kernel.macho.gpuaddon': gpu_blob,
        })
        free_b = fat16_free_bytes(fat_img)
        assert free_b > 524288
        payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=6, mtime=0)
        hdr = bytearray(h39a_raw[:4096])
        struct.pack_into('<I', hdr, 8, len(payload))
        kpad = (len(payload) + 4095) & ~4095
        out_p = OUT_WIN / name
        out_p.write_bytes(bytes(hdr) + payload + bytes(kpad - len(payload)))
        subprocess.run(
            avbtool + [
                'add_hash_footer', '--image', str(out_p),
                '--partition_size', '100663296',
                '--partition_name', 'boot', '--algorithm', 'SHA256_RSA4096',
                '--key', str(avb_key),
                '--rollback_index', '1738713600',
                '--rollback_index_location', '0',
                '--salt', stock_meta['hashes']['boot'][1].hex(),
            ] + prop_args,
            check=True,
        )
        chk = check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        run([
            sys.executable, str(MAIN / 'tools/ci_kernel_check.py'),
            '--macho', str(native_macho),
            '--expect-mod-init', '824',
            '--boot-img', str(out_p),
            '--max-boot-args', str(max_args),
            '--llvm-objdump', str(LLVM_OBJDUMP),
        ], f'ci-check-{name}', WORK)
        print(f'[PASS] 3. {name} session={sess} sha256={chk.sha256} args={alen}B fat_free={free_b/1048576:.2f}MiB AVB=OK CI_FAT16=PASS', flush=True)
        return {
            'file': name, 'session': sess, 'sha256': chk.sha256,
            'args_len': alen, 'args_headroom_1023': 1023 - alen,
            'args': new_args.replace('@SESSION@', sess),
            'fat_free_bytes': free_b, 'avb_rollback_index': 1738713600,
        }

    h39a_m = json.loads((H39A_WIN / 'manifest-h39a-110g.json').read_text('utf-8'))
    args_ci = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', h39a_m['images'][0]['args'])
    args_165_base = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', h39a_m['images'][1]['args'])

    def add_opts(base: str, extra: list[str]) -> str:
        toks = base.split()
        for e in extra:
            k = e.split('=', 1)[0]
            toks = [t for t in toks if not t.startswith(k + '=')]
            toks.append(e)
        return ' '.join(toks)

    daily_opts = []
    if default_profile != 0:
        daily_opts.append(f'elden-thermal-profile={default_profile}')
    if default_prime_first != 0:
        daily_opts.append(f'elden-prime-first={default_prime_first}')
    args_165 = add_opts(args_165_base, daily_opts)

    images = [
        make_img('boot-signed-h39b-110g-120hz-pixreg-bench.img', args_ci, tc_bench, gpu_bench, max_args=800),
        make_img('boot-signed-h39b-110g-165hz-full.img', args_165, tc_prod, gpu_prod, max_args=820),
    ]
    if sign_ab_variants:
        images.append(make_img('boot-signed-h39b-110g-ab-prof1.img', add_opts(args_165_base, ['elden-thermal-profile=1']), tc_prod, gpu_prod, max_args=820))
        images.append(make_img('boot-signed-h39b-110g-ab-pf1.img', add_opts(args_165_base, ['elden-prime-first=1']), tc_prod, gpu_prod, max_args=820))
        images.append(make_img('boot-signed-h39b-110g-ab-sct1.img', add_opts(args_165_base, ['elden-sc-turbo=1']), tc_prod, gpu_prod, max_args=820))

    manifest = {
        'wave': 'H39b-110g',
        'hardware_qualified': False,
        'kernel_base': 'v16.0-sprint16a-closed (5f7047f) + Goal 16 Sprint 16B deltas',
        'mod_init_bytes': mi,
        'jetsam_j317_bytes': {'old': old_j_len, 'new': new_j_len},
        'default_thermal_profile': default_profile,
        'default_prime_first': default_prime_first,
        'perf_limiting_defaults': [
            f'elden-thermal-profile={default_profile}',
            'kDefaultFloor=C1 (Silver OPP 1 556.8 MHz / Prime OPP 0 1017.6 MHz)',
            f'elden-prime-first={default_prime_first}',
            'elden-sc-turbo=0',
        ],
        'pending_opt_in_gates': PENDING_OPT_IN_GATES,
        'images': images,
    }
    mp = OUT_WIN / 'manifest-h39b-110g.json'
    mp.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'pending_opt_in_gates: {PENDING_OPT_IN_GATES}', flush=True)
    print(f'[ALL PASS] [H39b]-110g manifest written to {mp}', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--default-profile', type=int, default=1, choices=[0, 1, 2])
    ap.add_argument('--default-prime-first', type=int, default=1, choices=[0, 1, 2])
    ap.add_argument('--sign-ab-variants', action='store_true')
    args = ap.parse_args()
    build_all(args.default_profile, args.default_prime_first, args.sign_ab_variants)


if __name__ == '__main__':
    main()
