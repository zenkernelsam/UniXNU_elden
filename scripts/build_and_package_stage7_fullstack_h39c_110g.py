#!/usr/bin/env python3
"""Surgical build, link, Prelink 30/30, REAL FAT16 CI check, and AVB-sign [H39c]-110g (Goal 16 Sprint 16C).

Atop [H39b]-110g (v16.0-sprint16b-closed @ 9d6efc0):
  - libNativeLegacyDisplay.late.a: NativeLegacyDisplay.late.o
      * EldenDpuDirectScanout.h: lastVsyncIrqAbs timestamp recorded in directVsyncIsr()
      * NativeLegacyDisplay.cpp: irqSafetyTimeoutUs 8000u->5000u, cancel vsyncTimer on screen-off,
        !vsyncPausedOff guard on armVsync(), anchor vsyncPllAnchor from HW VSync IRQ timestamp
  - libRamBlock.a: NativeRamBlock.o
      * PersistOverlay.h: chunked multi-block bitmap read/write up to kStagePages=32 (0 B extra stack)
  - libEldenPmicClient.a: PmicClient.o
      * Screen-off 3000 ms -> 7500 ms refresh backoff (strictly < 10000 ms committedExpiry)
  - libEldenPcie.a: EldenWifiNet17.late.o
      * Net17Source.py: gRxBatch protected under gLock + drain/free on stop/drain
  - Daily 165hz-full boot-args: removes -v ONLY (retains mandatory elden-gop-console per pe_init.c:533
    to prevent check_for_panic_log physical VA dereference, plus serial=3 elden-usb-debug +
    elden-thermal-profile=1 elden-prime-first=1); CI 120hz-pixreg-bench retains -v elden-gop-console.
  - Reuses H39b kernel objects, G16A Metal XR10 (file sha256 f178e8a0...), elden-laninstalld (file sha256 a15f26a7...).
  - Source-only/frozen items NOT rebuilt in this archive (disclosed honestly):
      EldenHaptics/Native.cpp (frozen libEldenHaptics.a), UmacRegisterAccess.inc,
      EldenUfsAh8Screen.c, EldenWifiR159Keepalive.c (host-tested in scripts/run_host_tests.py).
"""
from __future__ import annotations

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

MAIN = pathlib.Path('/mnt/d/Desktop/Git/UniXNU_elden')
EDL_WORK = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work')
H39A_WIN = EDL_WORK / 'stage7-fullstack-h39a-110g'
H39B_WIN = EDL_WORK / 'stage7-fullstack-h39b-110g'
OUT_WIN = EDL_WORK / 'stage7-fullstack-h39c-110g'
STAGING_WIN = H39A_WIN / 'staging'
G16A_BUNDLE_DIR = STAGING_WIN / 'NativeAdrenoMetalV2_g16a_c123_sccp_xr10.bundle'
G16A_LAN_BIN = STAGING_WIN / 'elden-laninstalld'

H36D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
H37D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37d-110g')
H39A_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39a-110g')
H39B_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39b-110g')
REC_WORK = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39c-110g')
CLEAN_BT_BASE = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2')
MOTION_BASE = CLEAN_BT_BASE / 'native'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool')
ORIG_KC = pathlib.Path('/root/elden-r86-inputs/kernelcache.decompressed')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
INPUTS = pathlib.Path('/root/elden-r86-inputs')

LLVM_BIN = pathlib.Path('/root/llvm-20/bin')
CLANG = LLVM_BIN / 'clang'
LLVM_AR = LLVM_BIN / 'llvm-ar'
LLVM_NM = LLVM_BIN / 'llvm-nm'
LLVM_OBJDUMP = LLVM_BIN / 'llvm-objdump'
LLVM_OBJCOPY = LLVM_BIN / 'llvm-objcopy'

sys.path[:0] = [
    str(MAIN / 'tools'),
    str(MAIN / 'tools/device'),
    str(MAIN / 'tools/guardrails'),
    str(MAIN / 'scripts'),
]
from avb_guard import check_image, metadata as avb_metadata  # noqa: E402
from fat16_payload import PayloadFat  # noqa: E402
from link_v91_kernel import verify_original_executables  # noqa: E402
from make_payload import Fat16Builder  # noqa: E402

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


def run(cmd: list, label: str, cwd: pathlib.Path) -> str:
    scmd = [str(c) for c in cmd]
    r = subprocess.run(scmd, cwd=str(cwd), env=ENV, capture_output=True, text=True)
    (WORK / f'{label}.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'{label} failed (rc={r.returncode}):\n{(r.stderr or r.stdout)[-2000:]}')
    return r.stdout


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
        if a in ('-vectorize-loops', '-vectorize-slp'):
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


def assert_zero_fp(obj: pathlib.Path, label: str) -> None:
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
    assert not hits, f'{label} contains FP/SIMD instructions ({len(hits)}): {hits[:5]}'


def nm_syms(obj: pathlib.Path) -> tuple[set[str], set[str]]:
    out = subprocess.check_output([str(LLVM_NM), str(obj)], text=True)
    defs, undefs = set(), set()
    for ln in out.splitlines():
        ps = ln.split()
        if len(ps) == 2 and ps[0] == 'U':
            undefs.add(ps[1])
        elif len(ps) == 3 and ps[1] in ('T', 'D', 'B', 'S', 'C', 'R'):
            defs.add(ps[2])
    return defs, undefs


def assert_sym_parity(old_o: pathlib.Path, new_o: pathlib.Path, label: str, allow_added_undef: set[str] | None = None) -> None:
    od, ou = nm_syms(old_o)
    nd, nu = nm_syms(new_o)
    lost_d = od - nd
    added_u = nu - ou - (allow_added_undef or set())
    assert not lost_d, f'{label} lost defined symbols: {sorted(lost_d)[:10]}'
    assert not added_u, f'{label} added unexpected undef symbols: {sorted(added_u)[:10]}'


def patch_vfs_overlay(ov: dict, repl_map: dict[str, str]) -> int:
    count = 0
    for r in ov.get('roots', []):
        nm = r.get('name', '')
        base = nm.rsplit('/', 1)[-1]
        if base in repl_map:
            r['external-contents'] = repl_map[base]
            count += 1
        if 'contents' in r and isinstance(r['contents'], list):
            for c in r['contents']:
                if isinstance(c, dict):
                    count += patch_vfs_overlay({'roots': [c]}, repl_map)
    return count


def build_all() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    metal_sha = hashlib.sha256((G16A_BUNDLE_DIR / 'NativeAdrenoMetalV2').read_bytes()).hexdigest()
    lan_sha = hashlib.sha256(G16A_LAN_BIN.read_bytes()).hexdigest()
    assert metal_sha == EXPECTED_METAL_SHA, f'Metal SHA mismatch: {metal_sha}'
    assert lan_sha == EXPECTED_LAN_SHA, f'LAN SHA mismatch: {lan_sha}'
    print('[PASS] 0. G16A Metal XR10 + elden-laninstalld verified', flush=True)

    ncap = json.loads((MOTION_BASE / 'capture.json').read_text('utf-8'))
    nres = json.loads((MOTION_BASE / 'build/results.json').read_text('utf-8'))
    unit_res = json.loads((CLEAN_BT_BASE / 'units/result.json').read_text('utf-8'))
    gpu_cwd = CLEAN_BT_BASE / 'native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
    if not gpu_cwd.exists():
        gpu_cwd = WORK

    # ------------------------------------------------------------------
    # 1a. libNativeLegacyDisplay.late.a: NativeLegacyDisplay.late.o
    # ------------------------------------------------------------------
    disp_ar_dir = WORK / 'disp_ar'
    disp_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H39B_WORK / 'disp_ar/libNativeLegacyDisplay.late.a')], 'disp-extract-h39c', cwd=disp_ar_dir)
    old_disp_o = WORK / 'NativeLegacyDisplay.late.old.o'
    shutil.copy2(disp_ar_dir / 'NativeLegacyDisplay.late.o', old_disp_o)

    disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))
    dcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
    dvi = dcmd.index('-ivfsoverlay') + 1
    dov = json.loads(pathlib.Path(dcmd[dvi]).read_text('utf-8'))
    dov['fallthrough'] = True
    src_disp = MAIN / 'profiles/v104-display-cache/sources'
    patched_d = patch_vfs_overlay(dov, {
        'NativeLegacyDisplay.cpp': str(src_disp / 'NativeLegacyDisplay.cpp'),
        'OriginalLegacyFramebufferABI.h': str(MAIN / 'profiles/v91/native-build/extra/c03770f68027/OriginalLegacyFramebufferABI.h'),
        'EldenDpuSmmu.h': str(src_disp / 'EldenDpuSmmu.h'),
        'EldenDpuDirectScanout.h': str(src_disp / 'EldenDpuDirectScanout.h'),
        'NativeLatchSchedule.h': str(src_disp / 'NativeLatchSchedule.h'),
    })
    assert patched_d >= 1, f'NativeLegacyDisplay overlay did not match ({patched_d})'
    dov_p = WORK / 'NativeLegacyDisplay.overlay.json'
    dov_p.write_text(json.dumps(dov), 'utf-8')
    dcmd[dvi] = str(dov_p)
    raw_disp_o = WORK / 'NativeLegacyDisplay.raw.o'
    new_disp_o = WORK / 'NativeLegacyDisplay.late.o'
    dcmd[dcmd.index('-o') + 1] = str(raw_disp_o)
    ins_d = dcmd.index('-cc1') + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'profiles/v91/native-build/extra/c03770f68027'),
        '-I', str(src_disp),
        '-I', str(MAIN / 'profiles/v95-fbwc-pairs/sources'),
        '-I', str(MAIN / 'drivers/EldenDisplay'),
        '-I', str(MAIN / 'drivers/EldenFramebuffer'),
        '-I', str(MAIN / 'drivers/EldenGpu'),
        '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/units-failed-mdarwin2/working/EldenDisplayGlue',
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + dcmd[ins_d:]
    run(dcmd, 'compile-NativeLegacyDisplay-h39c', cwd=gpu_cwd)
    listed_d = subprocess.check_output([str(LLVM_NM), str(raw_disp_o)], text=True)
    inits_d = re.findall(r'\b[ts] (__GLOBAL__sub_I_[^\s]+)$', listed_d, re.M)
    if mod_init_size(raw_disp_o) > 0 and len(inits_d) == 1:
        run([
            LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func',
            '--globalize-symbol=' + inits_d[0],
            raw_disp_o, new_disp_o,
        ], 'late-NativeLegacyDisplay-h39c', cwd=WORK)
    else:
        assert mod_init_size(raw_disp_o) == 0, f'Unexpected mod_init in NativeLegacyDisplay: {inits_d}'
        shutil.copy2(raw_disp_o, new_disp_o)
    assert_zero_fp(new_disp_o, 'NativeLegacyDisplay.late.o')
    assert mod_init_size(new_disp_o) == mod_init_size(old_disp_o)
    assert_sym_parity(old_disp_o, new_disp_o, 'NativeLegacyDisplay.late.o')
    shutil.copy2(new_disp_o, disp_ar_dir / 'NativeLegacyDisplay.late.o')
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_disp_ar = disp_ar_dir / 'libNativeLegacyDisplay.late.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_disp_ar, *disp_members], 'ar-libNativeLegacyDisplay-h39c', cwd=disp_ar_dir)
    print('[PASS] 1a. libNativeLegacyDisplay.late.a rebuilt (HW VSync anchor + screen-off cancel + 5000us, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1b. libRamBlock.a: NativeRamBlock.o (PersistOverlay 32-block chunking)
    # ------------------------------------------------------------------
    ram_ar_dir = WORK / 'ram_ar'
    ram_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(REC_WORK / 'archives/ram_ar/libRamBlock.a')], 'ram-extract-h39c', cwd=ram_ar_dir)
    old_ram_o = WORK / 'NativeRamBlock.old.o'
    shutil.copy2(ram_ar_dir / 'NativeRamBlock.o', old_ram_o)

    ram_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeRamBlock.cpp'))
    rcmd = strip_ubsan_and_fp(list(nres[str(ram_idx)]['command']))
    rvi = rcmd.index('-ivfsoverlay') + 1
    rov = json.loads(pathlib.Path(rcmd[rvi]).read_text('utf-8'))
    rov['fallthrough'] = True
    src_ram_cpp = MAIN / 'profiles/v91/native-build/extra/e2ace3522943/NativeRamBlock.cpp'
    src_ov_h = MAIN / 'profiles/v91/native-build/extra/288b973e992a/PersistOverlay.h'
    patched_r = patch_vfs_overlay(rov, {
        'NativeRamBlock.cpp': str(src_ram_cpp),
        'PersistOverlay.h': str(src_ov_h),
    })
    assert patched_r >= 2, f'NativeRamBlock overlay did not match both files ({patched_r})'
    rov_p = WORK / 'NativeRamBlock.overlay.json'
    rov_p.write_text(json.dumps(rov), 'utf-8')
    rcmd[rvi] = str(rov_p)
    new_ram_o = WORK / 'NativeRamBlock.o'
    rcmd[rcmd.index('-o') + 1] = str(new_ram_o)
    ins_r = rcmd.index('-cc1') + 1
    rcmd = rcmd[:ins_r] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(src_ov_h.parent),
        '-I', str(src_ram_cpp.parent),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + rcmd[ins_r:]
    run(rcmd, 'compile-NativeRamBlock-h39c', cwd=gpu_cwd)
    assert_zero_fp(new_ram_o, 'NativeRamBlock.o')
    assert mod_init_size(new_ram_o) == mod_init_size(old_ram_o)
    assert_sym_parity(old_ram_o, new_ram_o, 'NativeRamBlock.o')
    shutil.copy2(new_ram_o, ram_ar_dir / 'NativeRamBlock.o')
    ram_members = sorted(p.name for p in ram_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_ram_ar = ram_ar_dir / 'libRamBlock.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_ram_ar, *ram_members], 'ar-libRamBlock-h39c', cwd=ram_ar_dir)
    print('[PASS] 1b. libRamBlock.a rebuilt (PersistOverlay 32-block chunking, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1c. libEldenPmicClient.a: PmicClient.o (generated via PdHighIclSource.client() + screen-off 7500 ms)
    # ------------------------------------------------------------------
    pmic_ar_dir = WORK / 'pmic_ar'
    pmic_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H39B_WORK / 'pmic_ar/libEldenPmicClient.a')], 'pmic-extract-h39c', cwd=pmic_ar_dir)
    old_pmic_o = WORK / 'PmicClient.old.o'
    shutil.copy2(pmic_ar_dir / 'PmicClient.o', old_pmic_o)

    src_pmic_dir = MAIN / 'drivers/EldenPmicGlink'
    wifi_repo_dir = MAIN / 'drivers/EldenWifi'
    therm_repo_dir = MAIN / 'drivers/EldenUsbThermal'
    for _mk in ('VerificationSource', 'WindowSource', 'LinkSource', 'PdHighIclSource', 'PdStartupSource', 'BatteryAdmissionSource'):
        sys.modules.pop(_mk, None)
    sys.path.insert(0, str(src_pmic_dir))
    _ls_spec = importlib.util.spec_from_file_location('LinkSource', str(src_pmic_dir / 'LinkSource.py'))
    _LinkSource = importlib.util.module_from_spec(_ls_spec)
    sys.modules['LinkSource'] = _LinkSource
    assert _ls_spec.loader
    _ls_spec.loader.exec_module(_LinkSource)
    _ph_spec = importlib.util.spec_from_file_location('PdHighIclSource', str(src_pmic_dir / 'PdHighIclSource.py'))
    _PdHighIclSource = importlib.util.module_from_spec(_ph_spec)
    sys.modules['PdHighIclSource'] = _PdHighIclSource
    assert _ph_spec.loader
    _ph_spec.loader.exec_module(_PdHighIclSource)

    pmic_src_dir = WORK / 'pmic_src'
    pmic_src_dir.mkdir(parents=True, exist_ok=True)
    for _hdr in src_pmic_dir.glob('*.h'):
        shutil.copy2(_hdr, pmic_src_dir / _hdr.name)
    for _hdr in therm_repo_dir.glob('*.h'):
        if not (pmic_src_dir / _hdr.name).exists():
            shutil.copy2(_hdr, pmic_src_dir / _hdr.name)
    (pmic_src_dir / 'ChargePolicy.h').write_bytes(_LinkSource.header())
    _pmic_client_b = _PdHighIclSource.client()
    assert b'ELDEN_BYPASS_ARB' in _pmic_client_b and b'7500u' in _pmic_client_b, 'PdHighIclSource.client() missing expected markers'
    (pmic_src_dir / 'PmicClient.cpp').write_bytes(_pmic_client_b)
    w28e1_pmic_src = pathlib.Path('/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc/kernel/pmic_src')
    if w28e1_pmic_src.exists():
        for _hf in w28e1_pmic_src.glob('*.h'):
            if not (pmic_src_dir / _hf.name).exists():
                shutil.copy2(_hf, pmic_src_dir / _hf.name)

    pmic_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/PmicClient.cpp'))
    pcmd = strip_ubsan_and_fp(list(nres[str(pmic_idx)]['command']))
    pvi = pcmd.index('-ivfsoverlay') + 1
    pov = json.loads(pathlib.Path(pcmd[pvi]).read_text('utf-8'))
    pov['fallthrough'] = True
    patched_p = patch_vfs_overlay(pov, {p.name: str(p) for p in pmic_src_dir.iterdir() if p.is_file()})
    assert patched_p >= 1, f'PmicClient overlay did not match ({patched_p})'
    pov_p = WORK / 'PmicClient.overlay.json'
    pov_p.write_text(json.dumps(pov), 'utf-8')
    pcmd[pvi] = str(pov_p)
    new_pmic_o = WORK / 'PmicClient.o'
    pcmd[pcmd.index('-o') + 1] = str(new_pmic_o)
    ins_p = pcmd.index('-cc1') + 1
    pcmd = pcmd[:ins_p] + [
        *MACRO_PREFIX_FLAGS,
        '-DELDEN_BATTERY_RUNTIME=1',
        '-I', str(pmic_src_dir),
        '-I', str(wifi_repo_dir),
        '-I', str(therm_repo_dir),
        '-I', str(MAIN / 'drivers/EldenPmicTransport'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + pcmd[ins_p:]
    pmic_cwd = CLEAN_BT_BASE / 'native/build/project/records/battery-telemetry-20261108/build'
    run(pcmd, 'compile-PmicClient-h39c', cwd=pmic_cwd if pmic_cwd.exists() else gpu_cwd)
    assert_zero_fp(new_pmic_o, 'PmicClient.o')
    assert mod_init_size(new_pmic_o) == mod_init_size(old_pmic_o)
    assert_sym_parity(old_pmic_o, new_pmic_o, 'PmicClient.o')
    shutil.copy2(new_pmic_o, pmic_ar_dir / 'PmicClient.o')
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pmic_ar = pmic_ar_dir / 'libEldenPmicClient.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_pmic_ar, *pmic_members], 'ar-libEldenPmicClient-h39c', cwd=pmic_ar_dir)
    print('[PASS] 1c. libEldenPmicClient.a rebuilt (PmicClient.o via PdHighIclSource + screen-off 7500ms, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1d. libEldenPcie.a: EldenWifiNet17.late.o (gRxBatch gLock + stop drain)
    # ------------------------------------------------------------------
    pcie_ar_dir = WORK / 'pcie_ar'
    pcie_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H39A_WORK / 'pcie_ar/libEldenPcie.a')], 'pcie-extract-h39c', cwd=pcie_ar_dir)
    old_n17_o = WORK / 'EldenWifiNet17.late.old.o'
    shutil.copy2(pcie_ar_dir / 'EldenWifiNet17.late.o', old_n17_o)

    net_dir = MAIN / 'drivers/EldenWifi/net'
    spec = importlib.util.spec_from_file_location('net17_src_h39c', net_dir / 'Net17Source.py')
    net17_mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(net17_mod)
    net_out = WORK / 'wifi_net17'
    net_out.mkdir()
    gen_cpp = net_out / 'EldenWifiNet17.cpp'
    gen_txt = net17_mod.source()
    gen_cpp.write_bytes(gen_txt if isinstance(gen_txt, bytes) else gen_txt.encode('utf-8'))

    row = unit_res['units']['WcnPowerNative']
    ncmd = list(row['command'])
    nov = json.loads(pathlib.Path(ncmd[ncmd.index('-ivfsoverlay') + 1]).read_text('utf-8'))
    n_names = {item['name'] for item in nov['roots']}
    virtual = json.loads((MAIN / 'profiles/v91/native-build/plan.json').read_text('utf-8'))['virtual_root'].rstrip('/')
    exported_roots = [item['name'][:-len('IOKit/IOLib.h')] for item in nov['roots'] if item['name'].endswith('/IOKit/IOLib.h')]
    header_roots = set(exported_roots)
    for i, val in enumerate(ncmd[:-1]):
        if val == '-I' and '/EXPORT_HDRS/' in ncmd[i + 1]:
            header_roots.add(ncmd[i + 1].rstrip('/') + '/')
    for subtree in ('bsd', 'osfmk', 'libkern', 'iokit', 'pexpert', 'libsa', 'EXTERNAL_HEADERS'):
        tree = CLEAN_BT_BASE / 'source/xnu' / subtree
        for path in tree.rglob('*.h'):
            rel = path.relative_to(tree).as_posix()
            aliases = [f'{virtual}/research/cpu-full-20261111/tree/.cache/xnu-work/{subtree}/{rel}']
            erel = ('skywalk/' + path.name) if (rel.startswith('skywalk/') and '/' in rel[len('skywalk/'):]) else rel
            aliases += [hr + erel for hr in header_roots]
            for al in aliases:
                if al not in n_names:
                    nov['roots'].append({'type': 'file', 'name': al, 'external-contents': str(path)})
                    n_names.add(al)
    wdirs = set()
    for item in nov['roots']:
        if item['name'].endswith('/WcnPowerNative.cpp'):
            wdirs.add(str(pathlib.Path(item['name']).parent))
            item['external-contents'] = str(gen_cpp)
    assert wdirs
    for wd in wdirs:
        for nm_f, path in [
            ('nw_abi.h', net_dir / 'upstream17/nw_abi.h'),
            ('EldenNet17.h', net_dir / 'EldenNet17.h'),
            ('EldenWifiDatapathWave33a.h', net_dir / 'EldenWifiDatapathWave33a.h'),
            ('EldenWifiDatapathWave33a.c', net_dir / 'EldenWifiDatapathWave33a.c'),
        ]:
            nov['roots'].append({'type': 'file', 'name': str(pathlib.Path(wd) / nm_f), 'external-contents': str(path)})
    nvfs = net_out / 'net17.overlay.json'
    nvfs.write_text(json.dumps(nov), encoding='utf-8')
    ncmd[ncmd.index('-ivfsoverlay') + 1] = str(nvfs)
    ncmd[ncmd.index('-main-file-name') + 1] = 'EldenWifiNet17.cpp'
    raw_n17 = net_out / 'EldenWifiNet17.o'
    ncmd[ncmd.index('-o') + 1] = str(raw_n17)
    ins_n = ncmd.index('-cc1') + 1
    ncmd = ncmd[:ins_n] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ncmd[ins_n:]
    run(ncmd, 'compile-EldenWifiNet17-h39c', cwd=CLEAN_BT_BASE / 'units/working/WcnPowerNative')
    listed = subprocess.check_output([str(LLVM_NM), str(raw_n17)], text=True)
    inits = re.findall(r'\b[ts] (__GLOBAL__sub_I_[^\s]+)$', listed, re.M)
    assert len(inits) == 1, f'Expected 1 initializer, got {inits}'
    new_n17_o = WORK / 'EldenWifiNet17.late.o'
    run([
        LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=' + inits[0],
        '--redefine-sym=' + inits[0] + '=_elden_wifi_net_static_init',
        str(raw_n17), str(new_n17_o),
    ], 'late-EldenWifiNet17-h39c', cwd=WORK)
    assert_zero_fp(new_n17_o, 'EldenWifiNet17.late.o')
    assert mod_init_size(new_n17_o) == 0
    assert_sym_parity(old_n17_o, new_n17_o, 'EldenWifiNet17.late.o')
    shutil.copy2(new_n17_o, pcie_ar_dir / 'EldenWifiNet17.late.o')
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pcie_ar = pcie_ar_dir / 'libEldenPcie.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_pcie_ar, *pcie_members], 'ar-libEldenPcie-h39c', cwd=pcie_ar_dir)
    print('[PASS] 1d. libEldenPcie.a rebuilt (EldenWifiNet17.late.o gRxBatch gLock + stop drain, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 2. Link native.macho, Prelink 30/30, Entry prep
    # ------------------------------------------------------------------
    lc = json.loads((H39B_WORK / 'link_cmd.json').read_text('utf-8'))
    native_macho = WORK / 'native.macho'
    ar_map = {
        '/libNativeLegacyDisplay.late.a': new_disp_ar,
        '/libRamBlock.a': new_ram_ar,
        '/libEldenPmicClient.a': new_pmic_ar,
        '/libEldenPcie.a': new_pcie_ar,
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
        else:
            replaced = False
            for suffix, dst in ar_map.items():
                if a.endswith(suffix):
                    if a.startswith('-Wl,-force_load,'):
                        new_lc.append('-Wl,-force_load,' + str(dst))
                    else:
                        new_lc.append(str(dst))
                    ar_cnt[suffix] += 1
                    replaced = True
                    break
            if not replaced:
                new_lc.append(a)
    assert all(v == 1 for v in ar_cnt.values()), f'Unexpected archive swaps: {ar_cnt}'
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), 'utf-8')
    run(new_lc, 'link-h39c-110g', WORK)
    mi = mod_init_size(native_macho)
    assert mi == 824, f'mod_init expected 824 B, got {mi}'
    print(f'[INFO] 2a. native.macho linked ({native_macho.stat().st_size} B, mod_init={mi} B)', flush=True)

    kc = WORK / 'kernel.macho'
    kjson = WORK / 'kernel.json'
    orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((MAIN / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [
        sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
        '--kernel', str(native_macho),
        '--prelinked', str(ORIG_KC),
        '--slide=' + str(orig_meta['slide']),
        '--output', str(kc),
    ]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan.get('early-security-initializers', pplan.get('early_security_initializers', [])):
        pre += ['--early-security-init', n]
    run(pre, 'prelink-h39c-110g', WORK)
    meta = json.loads(kjson.read_text('utf-8'))
    assert verify_original_executables(kc, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] 2b. Prelink 30/30 ({kc.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(MAIN / 'tools/prepare_v91_entry.py'),
         '--kernel', str(kc), '--plan', str(kjson),
         '--output', str(entry_dir), '--clang', str(CLANG)], 'entry-h39c-110g', WORK)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # ------------------------------------------------------------------
    # 3. AVB-sign [H39c]-110g images (daily removes -v ONLY; retains mandatory elden-gop-console!)
    # ------------------------------------------------------------------
    h39b_prod_img = H39B_WIN / 'boot-signed-h39b-110g-165hz-full.img'
    h39b_bench_img = H39B_WIN / 'boot-signed-h39b-110g-120hz-pixreg-bench.img'
    h39b_raw, decomp_prod, fat_off, fat_prod = extract_fat(h39b_prod_img)
    _, _, _, fat_bench = extract_fat(h39b_bench_img)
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
    base_tpl = re.sub(r'\s*amfi_get_out_of_my_way(?:=[^\s"]*)?', '', base_tpl)
    base_tpl = re.sub(r'title = "[^"]+"', 'title = "UniXNU Stage7 H39c-110g (Goal 16 Sprint 16C)"', base_tpl, count=1)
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
        assert 'elden-gop-console' in toks, f'{name}: missing mandatory elden-gop-console (pe_init.c:533)'
        assert 'serial=3' in toks and 'elden-usb-debug' in toks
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
        hdr = bytearray(h39b_raw[:4096])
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

    h39b_m = json.loads((H39B_WIN / 'manifest-h39b-110g.json').read_text('utf-8'))
    args_ci = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', h39b_m['images'][0]['args'])
    args_165_raw = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', h39b_m['images'][1]['args'])
    # Sprint 16C: remove -v ONLY from daily 165hz-full; MUST retain elden-gop-console (pe_init.c:533)
    # and serial=3 elden-usb-debug (serial_console.c:285/621).
    toks_165 = [t for t in args_165_raw.split() if t != '-v']
    args_165 = ' '.join(toks_165)
    assert '-v' not in toks_165 and 'elden-gop-console' in toks_165

    images = [
        make_img('boot-signed-h39c-110g-120hz-pixreg-bench.img', args_ci, tc_bench, gpu_bench, max_args=800),
        make_img('boot-signed-h39c-110g-165hz-full.img', args_165, tc_prod, gpu_prod, max_args=800),
    ]

    manifest = {
        'wave': 'H39c-110g',
        'hardware_qualified': False,
        'kernel_base': 'v16.0-sprint16b-closed (9d6efc0) + Goal 16 Sprint 16C polish',
        'mod_init_bytes': mi,
        'default_thermal_profile': 1,
        'default_prime_first': 1,
        'daily_removed_console_flags': ['-v'],
        'gop_console_guardrail': 'elden-gop-console retained (mandatory per pe_init.c:533 to prevent check_for_panic_log physical VA dereference); welded into tools/ci_kernel_check.py',
        'perf_limiting_defaults': [
            'elden-thermal-profile=1 (90/95/100/105 C, battery hard wall 45.0 C)',
            'kDefaultFloor=C1 (Silver OPP 1 556.8 MHz / Prime OPP 0 1017.6 MHz)',
            'elden-prime-first=1',
            'elden-sc-turbo=0',
        ],
        'pending_opt_in_gates': PENDING_OPT_IN_GATES,
        'source_only_or_frozen_not_rebuilt': [
            'drivers/EldenHaptics/Native.cpp (frozen libEldenHaptics.a, default OFF)',
            'drivers/EldenWifi/UmacRegisterAccess.inc (not linked into active libEldenPcie.a)',
            'drivers/EldenUfsIdle/EldenUfsAh8Screen.c (host-tested only; ShengUfs.o unchanged from H39b)',
            'drivers/EldenWifi/EldenWifiR159Keepalive.c (host-tested only; Net17Source.py gRxBatch lock rebuilt)',
            'drivers/EldenUsbXdci/EldenAppleUsbXdci.cpp / EldenWake / EldenBluetooth (frozen archives unchanged)',
        ],
        'images': images,
    }
    mp = OUT_WIN / 'manifest-h39c-110g.json'
    mp.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'pending_opt_in_gates: {PENDING_OPT_IN_GATES}', flush=True)
    print(f'[ALL PASS] [H39c]-110g manifest written to {mp}', flush=True)


if __name__ == '__main__':
    build_all()
