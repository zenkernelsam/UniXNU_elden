#!/usr/bin/env python3
"""Surgical build, link, Prelink 30/30, CI check, and AVB-sign [H37e]-110g.

Exact unified composition (Goal 14.2.5 final closure):
  - Base: certified [H37d]-110g (v14.2-unified-base @ dcfac2e, 85/102/45C default)
  - Kernel delta (UniXNU_elden main @ 40f7ad0; 955ed92 only edited .gitignore):
      1. kern_exec.o (job 584): updated patches/xnu/EldenWatchdogPolicy.inc
         (/private/var/db/elden_sm_user_sb_v1 one-shot stale user_sb reset + user_sb_reset=%d)
         (Note: EldenWatchdogPolicy.inc is compiled into kern_exec.o, not bsd_init.o.)
      2. vm_unix.o (job 677): dynamic mov w8, #cls elden-screen-class patch (=14 -> class 14)
      3. ArmDTPlatform.o -> libArmDTPlatform.a (job 540): elden-screen-class=14 -> subtype=2732
  - Metal bundle: Goal 14.2.5 Champion Combo c123 (elden-gb6-1425-c123 @ 6bb443d,
      LINEAR_WG_V1=1, MORE_WAVES_V1=1, LDIB_UNIFORM_SSBO_V1=1, PREAMBLE_LDG_V1=0,
      target metal_cdhash=159dd606c0ec4e2188431a189e324717fb3d278c)
  - Boot-args:
      * 120hz-pixreg-bench: exact H37d CI args (898 B <= 1023 B, no elden-smmu-huge=1)
      * 165hz-full: exact H37d daily args + elden-screen-class=14 (874 B <= 1023 B, default thermal-profile=0)

Strictly preserves all redlines: 0 FP/SIMD, mod_init=824 B, Prelink 30/30, AVB 1738713600/0/3,
elden-dpu-panel-off=0, efcc=0, elden-audio=0, no SwitchFairPlay, no boot_b, no frozen branches modified.
"""
from __future__ import annotations

import gzip
import hashlib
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
H37D_WIN = EDL_WORK / 'stage7-fullstack-h37d-110g'
OUT_WIN = EDL_WORK / 'stage7-fullstack-h37e-110g'
C123_BUNDLE_DIR = (
    EDL_WORK / 'stage7-fullstack-h35-gb6-sprint/_bundles_1425/NativeAdrenoMetalV2_gb6t5_c123_lin_mw_ldib.bundle'
)

H36D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
H37D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37d-110g')
WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37e-110g')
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

sys.path[:0] = [str(MAIN / 'tools'), str(MAIN / 'tools/device'), str(MAIN / 'tools/legacy-workbench')]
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

EXPECTED_C123_SHA = '3f0127e95bc8bdddfbca5f3ae33b7b5ececfaa2a0130ae4c0bedc26afcadf3ae'
EXPECTED_C123_CDHASH = bytes.fromhex('159dd606c0ec4e2188431a189e324717fb3d278c')
OLD_W27_CDHASH = bytes.fromhex('2f88694e88a54ba30dd282834d31505459c19aff')
PAYLOAD_SECTORS = 172032  # 84 MiB FAT16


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


def assert_sym_parity(old_obj: pathlib.Path, new_obj: pathlib.Path, label: str):
    def _set(obj, flags):
        out = subprocess.check_output([str(LLVM_NM), *flags, str(obj)], text=True)
        return {ln.strip().split()[-1] for ln in out.splitlines() if ln.strip()}
    u_old, u_new = _set(old_obj, ['-u']), _set(new_obj, ['-u'])
    d_old, d_new = _set(old_obj, ['-g', '--defined-only']), _set(new_obj, ['-g', '--defined-only'])
    assert u_old == u_new, f'{label} undef diff: -{sorted(u_old-u_new)} +{sorted(u_new-u_old)}'
    assert d_old == d_new, f'{label} def diff: -{sorted(d_old-d_new)} +{sorted(d_new-d_old)}'


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    cnt = txt.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return txt.replace(old, new, 1)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 0. Verify Goal 14.2.5 Champion c123 bundle
    # ------------------------------------------------------------------
    c123_bin_p = C123_BUNDLE_DIR / 'NativeAdrenoMetalV2'
    c123_cr_p = C123_BUNDLE_DIR / '_CodeSignature/CodeResources'
    c123_bytes = c123_bin_p.read_bytes()
    c123_cr_bytes = c123_cr_p.read_bytes()
    c123_sha = hashlib.sha256(c123_bytes).hexdigest()
    assert c123_sha == EXPECTED_C123_SHA, f'c123 SHA mismatch: {c123_sha}'
    assert b'1425-c123-lmwld' in c123_bytes, 'c123 revision marker missing!'
    metal_copy_dir = OUT_WIN / 'metal/NativeAdrenoMetalV2_c123.bundle'
    if (OUT_WIN / 'metal').exists():
        shutil.rmtree(OUT_WIN / 'metal')
    shutil.copytree(C123_BUNDLE_DIR, metal_copy_dir)
    print(f'[PASS] 0. c123 bundle verified (sha256={c123_sha[:16]}..., cdhash={EXPECTED_C123_CDHASH.hex()})', flush=True)

    xres_raw = json.loads((CLEAN_BT_BASE / 'xnu/build/results.json').read_text('utf-8'))
    xres = xres_raw['results'] if isinstance(xres_raw, dict) and 'results' in xres_raw else xres_raw
    ncap = json.loads((MOTION_BASE / 'capture.json').read_text('utf-8'))
    nres = json.loads((MOTION_BASE / 'build/results.json').read_text('utf-8'))
    xnu_bsd_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT'
    ap_cwd = CLEAN_BT_BASE / 'native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
    assert xnu_bsd_cwd.is_dir() and ap_cwd.is_dir()

    # ------------------------------------------------------------------
    # 1a. Rebuild kern_exec.o (job 584) with 40f7ad0 EldenWatchdogPolicy.inc
    # ------------------------------------------------------------------
    ke_dir = WORK / 'ke_bsd_dir'
    shutil.copytree(H36D_WORK / 'ke_bsd_dir', ke_dir)
    shutil.copy2(MAIN / 'patches/xnu/EldenWatchdogPolicy.inc', ke_dir / 'EldenWatchdogPolicy.inc')
    base_tc_hdr = (
        CLEAN_BT_BASE
        / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS/bsd/sys/trust_caches.h'
    ).read_text('utf-8')
    tc_hdr = rep_once(
        base_tc_hdr,
        '__END_DECLS',
        'bool appsync_is_enabled(void);\nbool appsync_is_user_code(const char *path);\n\n__END_DECLS',
        'trust_caches.h appsync decls',
    )
    tc_hdr_p = WORK / 'trust_caches.h'
    tc_hdr_p.write_text(tc_hdr, encoding='utf-8')
    old_ke_ov = json.loads((H36D_WORK / 'kern_exec.overlay.json').read_text('utf-8'))
    for r in old_ke_ov.get('roots', []):
        ec = r.get('external-contents', '')
        if '/stage7-fullstack-h36d-110g/ke_bsd_dir/' in ec:
            r['external-contents'] = ec.replace('/stage7-fullstack-h36d-110g/ke_bsd_dir/', '/stage7-fullstack-h37e-110g/ke_bsd_dir/')
        elif ec.endswith('p05_overlay/bsd/sys/trust_caches.h'):
            r['external-contents'] = str(tc_hdr_p)
        elif ec.endswith('EldenBtRuntimePayload.h'):
            r['external-contents'] = str(ke_dir / 'EldenBtRuntimePayload.h')
    ke_ov_p = WORK / 'kern_exec.overlay.json'
    ke_ov_p.write_text(json.dumps(old_ke_ov), encoding='utf-8')
    # Materialize VFS-mapped sibling headers directly in ke_dir for real-path #include "..."
    for hdr_name in (
        'EldenBtLaunchCache.h',
        'EldenIconCpuEnv.inc',
        'EldenIconCpuPaths.h',
        'EldenIconCpuPayload.h',
        'kern_exec_internal.h',
    ):
        src_ec = next(
            r['external-contents']
            for r in old_ke_ov.get('roots', [])
            if r.get('name', '').endswith('/' + hdr_name) and pathlib.Path(r.get('external-contents', '')).is_file()
        )
        shutil.copy2(src_ec, ke_dir / hdr_name)
    ke_cmd = strip_ubsan_and_fp(list(xres['584']['command']))
    ke_cmd = [a.replace('/Users/ciscohe/Desktop/UniXNU_elden/', '/root/elden-r86-work/UniXNU_elden/') for a in ke_cmd]
    ke_cmd[ke_cmd.index('-ivfsoverlay') + 1] = str(ke_ov_p)
    ke_obj = WORK / 'kern_exec.o'
    ke_cmd[ke_cmd.index('-o') + 1] = str(ke_obj)
    for i in range(len(ke_cmd) - 1, -1, -1):
        if ke_cmd[i].endswith('source-overlay.json'):
            ke_cmd[i] = str(ke_ov_p)
            break
    # Ensure clang finds ke_dir headers first and stays scalar-only
    ins_ke = ke_cmd.index('-cc1') + 1 if '-cc1' in ke_cmd else 1
    ke_cmd = ke_cmd[:ins_ke] + [*MACRO_PREFIX_FLAGS, '-I', str(ke_dir)] + ke_cmd[ins_ke:]
    ke_cmd = [a for a in ke_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ke_cmd = ke_cmd[:ke_cmd.index('-o')] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ke_cmd[ke_cmd.index('-o'):]
    run(ke_cmd, 'compile-kern_exec-h37e', cwd=xnu_bsd_cwd)
    assert_zero_fp(ke_obj, 'kern_exec.o')
    assert mod_init_size(ke_obj) == 0
    assert_sym_parity(H36D_WORK / 'kern_exec.o', ke_obj, 'kern_exec.o')
    ke_b = ke_obj.read_bytes()
    for tok in (
        b'/private/var/db/elden_sm_user_sb_v1',
        b'com.apple.springboard.plist.pre-sm.bak',
        b'ELDEN_UX stage_manager=%u err=%d wm_err=%d user_sb_reset=%d',
    ):
        assert tok in ke_b, f'kern_exec.o missing 40f7ad0 token {tok!r}'
    print(f'[PASS] 1a. kern_exec.o ({ke_obj.stat().st_size} B, 40f7ad0 user_sb_reset, exact sym parity, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1b. Rebuild vm_unix.o (job 677) with 40f7ad0 dynamic mov w8, #cls
    # ------------------------------------------------------------------
    g14_xnu_dir = WORK / 'xnu_g14'
    g14_xnu_dir.mkdir()
    vu_src = (H36D_WORK / 'xnu_g14/vm_unix.c').read_text('utf-8')
    vu_src = rep_once(
        vu_src,
        'static const uint8_t elden_sc_patch[4] = {\n\t0x68, 0x01, 0x80, 0x52\n};',
        'static uint32_t elden_sc_class = 11u;',
        'vm_unix elden_sc_class decl',
    )
    vu_src = rep_once(
        vu_src,
        '\t\t\tmemcpy(out + off, elden_sc_patch, sizeof(elden_sc_patch));\n'
        '\t\t\tif (!(os_atomic_or_orig(&elden_sc_logged, 1u, relaxed) & 1u)) {\n'
        '\t\t\t\tprintf("ELDEN_SCREEN_CLASS patched=1 class=11\\n");\n'
        '\t\t\t}',
        '\t\t\tuint32_t insn = 0x52800008u | ((elden_sc_class & 0x1fu) << 5); /* mov w8, #cls */\n'
        '\t\t\tmemcpy(out + off, &insn, sizeof(insn));\n'
        '\t\t\tif (!(os_atomic_or_orig(&elden_sc_logged, 1u, relaxed) & 1u)) {\n'
        '\t\t\t\tprintf("ELDEN_SCREEN_CLASS patched=1 class=%u\\n", elden_sc_class);\n'
        '\t\t\t}',
        'vm_unix elden_sc_class emit',
    )
    vu_src = rep_once(
        vu_src,
        '\t\tenabled = (arg != 0u) ? 1 : 0;',
        '\t\tif (arg == 0u) {\n'
        '\t\t\tenabled = 0;\n'
        '\t\t} else {\n'
        '\t\t\telden_sc_class = (arg == 1u) ? 11u : (arg <= 31u ? arg : 11u);\n'
        '\t\t\tenabled = 1;\n'
        '\t\t}',
        'vm_unix elden_sc_class parse',
    )
    vu_c = g14_xnu_dir / 'vm_unix.c'
    vu_c.write_text(vu_src, encoding='utf-8')
    vu_ov = json.loads((H36D_WORK / 'vm_unix.overlay.json').read_text('utf-8'))
    for r in vu_ov.get('roots', []):
        ec = r.get('external-contents', '')
        if ec.endswith('/stage7-fullstack-h36d-110g/xnu_g14/vm_unix.c'):
            r['external-contents'] = str(vu_c)
    vu_ov_p = WORK / 'vm_unix.overlay.json'
    vu_ov_p.write_text(json.dumps(vu_ov), encoding='utf-8')
    vu_cmd = strip_ubsan_and_fp(list(xres['677']['command']))
    vu_cmd[vu_cmd.index('-ivfsoverlay') + 1] = str(vu_ov_p)
    vu_obj = WORK / 'vm_unix.o'
    vu_cmd[vu_cmd.index('-o') + 1] = str(vu_obj)
    vu_cmd = [a for a in vu_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_vo = vu_cmd.index('-o')
    vu_cmd = vu_cmd[:ins_vo] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + vu_cmd[ins_vo:]
    run(vu_cmd, 'compile-vm_unix-h37e', cwd=xnu_bsd_cwd)
    assert_zero_fp(vu_obj, 'vm_unix.o')
    assert mod_init_size(vu_obj) == 0
    assert_sym_parity(H36D_WORK / 'vm_unix.o', vu_obj, 'vm_unix.o')
    assert b'ELDEN_SCREEN_CLASS patched=1 class=%u' in vu_obj.read_bytes()
    print(f'[PASS] 1b. vm_unix.o ({vu_obj.stat().st_size} B, dynamic mov w8 #cls, exact sym parity, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1c. Rebuild ArmDTPlatform.o -> libArmDTPlatform.a (job 540)
    # ------------------------------------------------------------------
    ap_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/ArmDTPlatform.cpp'))
    ap_src = MAIN / 'drivers/EldenRtc/upstream/ArmDTPlatform.cpp'
    assert b'elden-screen-class' in ap_src.read_bytes() and b'2732u' in ap_src.read_bytes()
    ap_cmd = strip_ubsan_and_fp(list(nres[str(ap_idx)]['command']))
    if '-ivfsoverlay' in ap_cmd:
        vi = ap_cmd.index('-ivfsoverlay') + 1
        ov = json.loads(pathlib.Path(ap_cmd[vi]).read_text('utf-8'))
        for r in ov.get('roots', []):
            ec = r.get('external-contents', '')
            if ec.startswith('/root/elden-r86-work/linux-iphoneos-sdk/'):
                r['external-contents'] = ec.replace('/root/elden-r86-work/linux-iphoneos-sdk/', '/root/ios-sdk/iPhoneOS.sdk/', 1)
        ov['fallthrough'] = True
        ov_p = WORK / 'ArmDTPlatform.overlay.json'
        ov_p.write_text(json.dumps(ov), encoding='utf-8')
        ap_cmd[vi] = str(ov_p)
    old_ap = next(x for x in ap_cmd if x.endswith('/ArmDTPlatform.cpp'))
    ap_cmd[ap_cmd.index(old_ap)] = str(ap_src)
    new_ap_obj = WORK / 'ArmDTPlatform.o'
    ap_cmd[ap_cmd.index('-o') + 1] = str(new_ap_obj)
    ap_cmd = [a for a in ap_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_ap = ap_cmd.index('-o')
    ap_cmd = ap_cmd[:ins_ap] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float', '-fwarn-stack-size=512'] + ap_cmd[ins_ap:]
    run(ap_cmd, 'armdt-compile-h37e', cwd=ap_cwd)
    assert mod_init_size(new_ap_obj) == 8, f'Expected mod_init=8, got {mod_init_size(new_ap_obj)}'
    assert_zero_fp(new_ap_obj, 'ArmDTPlatform.o')
    assert_sym_parity(H36D_WORK / 'platform_ar/ArmDTPlatform.o', new_ap_obj, 'ArmDTPlatform.o')
    ap_b = new_ap_obj.read_bytes()
    for tok in (b'elden-screen-class', b'elden-model', b'ipad13,4', b'soc-generation', b'H14G'):
        assert tok in ap_b, f'ArmDTPlatform.o missing token {tok!r}'
    plat_ar_dir = WORK / 'platform_ar'
    plat_ar_dir.mkdir()
    shutil.copy2(new_ap_obj, plat_ar_dir / 'ArmDTPlatform.o')
    new_plat_ar = plat_ar_dir / 'libArmDTPlatform.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_plat_ar, 'ArmDTPlatform.o'], 'armdt-ar-h37e', cwd=plat_ar_dir)
    print(f'[PASS] 1c. ArmDTPlatform.o ({new_ap_obj.stat().st_size} B, sc=14->2732, exact sym parity, mod_init=8B, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 2. Link native.macho, CI check, Prelink 30/30, Entry prep
    # ------------------------------------------------------------------
    orig_fl = (H37D_WORK / 'link.filelist').read_text('utf-8').splitlines()
    new_fl = []
    swapped = {'kern_exec.o': 0, 'vm_unix.o': 0}
    for line in orig_fl:
        s = line.strip()
        if not s:
            continue
        p = pathlib.Path(s)
        if p.name == 'kern_exec.o':
            new_fl.append(str(ke_obj))
            swapped['kern_exec.o'] += 1
        elif p.name == 'vm_unix.o':
            new_fl.append(str(vu_obj))
            swapped['vm_unix.o'] += 1
        else:
            new_fl.append(s)
    assert swapped == {'kern_exec.o': 1, 'vm_unix.o': 1}, f'Unexpected swaps: {swapped}'
    fl_p = WORK / 'link.filelist'
    fl_p.write_text('\n'.join(new_fl) + '\n', encoding='utf-8')

    lc = json.loads((H37D_WORK / 'link_cmd.json').read_text('utf-8'))
    native_macho = WORK / 'native.macho'
    new_lc = []
    skip_next = False
    ap_swapped = 0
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
        elif a.endswith('/libArmDTPlatform.a'):
            prefix = '-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else ''
            new_lc.append(prefix + str(new_plat_ar))
            ap_swapped += 1
        else:
            new_lc.append(a)
    assert ap_swapped == 1, f'Expected 1 libArmDTPlatform.a swap, got {ap_swapped}'
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), encoding='utf-8')
    run(new_lc, 'link-h37e-110g', WORK)
    mi = mod_init_size(native_macho)
    print(f'[INFO] 2a. native.macho linked ({native_macho.stat().st_size} B, mod_init={mi} B)', flush=True)
    assert mi == 824, f'__mod_init_func={mi} != 824!'

    run([sys.executable, str(MAIN / 'tools/ci_kernel_check.py'), '--macho', str(native_macho),
         '--expect-mod-init', '824', '--llvm-objdump', str(LLVM_OBJDUMP)], 'ci-kernel-check-h37e', WORK)
    print('[PASS] 2b. tools/ci_kernel_check.py PASSED (imports_cnt==0, Mach-O intact)', flush=True)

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
    run(pre, 'prelink-h37e-110g', WORK)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] 2c. Prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(MAIN / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', str(CLANG)], 'entry-h37e-110g', WORK)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # ------------------------------------------------------------------
    # 3. Repack & AVB-sign 2 [H37e]-110g images from H37d base with c123
    # ------------------------------------------------------------------
    h37d_prod_img = H37D_WIN / 'boot-signed-h37d-110g-165hz-full.img'
    h37d_bench_img = H37D_WIN / 'boot-signed-h37d-110g-120hz-pixreg-bench.img'
    h37d_raw, decomp_prod, fat_off, fat_prod = extract_fat(h37d_prod_img)
    _, _, _, fat_bench = extract_fat(h37d_bench_img)
    loader_b = fat_prod.read('EFI/BOOT/BOOTAA64.EFI')
    data_b = fat_prod.read('EFI/UniXNU/Payloads/data.packed')
    adt_b = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.adt')
    shim_b = decomp_prod[:0x1000]
    uefi_b = decomp_prod[0x1000:fat_off]

    def repack_gpuaddon_c123(gpu_b: bytes) -> bytes:
        assert gpu_b[:8] == b'NGPUADD2'
        count, _, _ = struct.unpack_from('<IIQ', gpu_b, 8)
        off = 24
        entries = []
        replaced_bin = replaced_cr = False
        for _ in range(count):
            pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off)
            off += 24
            rel = gpu_b[off:off + pl - 1].decode('utf-8')
            off += (pl + 7) & ~7
            packed = gpu_b[off:off + ps]
            off += (ps + 7) & ~7
            if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
                packed = zlib.compress(c123_bytes, 9)
                rs = len(c123_bytes)
                replaced_bin = True
            elif rel == 'addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources':
                packed = zlib.compress(c123_cr_bytes, 9)
                rs = len(c123_cr_bytes)
                replaced_cr = True
            entries.append((rel, mode, rs, packed))
        assert off == len(gpu_b) and replaced_bin and replaced_cr
        body = bytearray()
        for rel, mode, rs, packed in entries:
            enc = rel.encode('utf-8') + b'\0'
            body += struct.pack('<IIQQ', len(enc), mode, rs, len(packed))
            body += enc + bytes(-len(enc) % 8)
            body += packed + bytes(-len(packed) % 8)
        return b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + bytes(body)

    def swap_metal_tc(tc_b: bytes) -> bytes:
        assert tc_b.count(OLD_W27_CDHASH) == 1, f'Expected 1 W27 CDHash in TC, got {tc_b.count(OLD_W27_CDHASH)}'
        out_tc = tc_b.replace(OLD_W27_CDHASH, EXPECTED_C123_CDHASH, 1)
        assert out_tc.count(EXPECTED_C123_CDHASH) == 1 and OLD_W27_CDHASH not in out_tc
        return out_tc

    gpu_prod = repack_gpuaddon_c123(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    tc_prod = swap_metal_tc(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'))
    gpu_bench = repack_gpuaddon_c123(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    tc_bench = swap_metal_tc(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'))

    base_toml = fat_prod.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    base_tpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', base_toml)
    base_tpl = re.sub(
        r'title = "[^"]+"',
        'title = "UniXNU Stage7 H37e-110g (Goal 14.2.5 Unified: 40f7ad0 + c123 27,752 + 85C default)"',
        base_tpl,
        count=1,
    )
    assert 'timeout = 8' in base_tpl
    m_args = re.search(r'id = "xnu".*?args = "([^"]+)"', base_tpl, re.S)
    assert m_args
    old_args = m_args.group(1)

    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    def make_img(name: str, new_args: str, tc_blob: bytes, gpu_blob: bytes, is_daily: bool) -> dict:
        expanded_args = new_args.replace('@SESSION@', '0' * 16)
        args_len = len(expanded_args.encode('utf-8'))
        assert args_len <= 1023, f'{name}: boot-args overflow {args_len} > 1023!'
        toks = expanded_args.split()
        assert 'elden-audio=0' in toks
        assert 'elden-smmu-huge=1' not in toks
        assert 'elden-cs-skip=1' not in toks
        assert 'efcc=0' in toks and 'efcc=1' not in toks
        assert 'elden-dpu-panel-off=0' in toks
        assert 'elden-dpu-panel-off=1' not in toks and 'elden-dpu-panel-off=2' not in toks
        assert 'elden-cpufamily=1' in toks
        assert 'elden-model=ipad13,4' in toks and 'elden-stage-manager=1' in toks
        if is_daily:
            assert 'elden-screen-class=14' in toks
            assert not any(t.startswith(('sh=', 'smp-hold=', 'elden-deadline')) for t in toks)
            assert 'elden-thermal-profile=' not in expanded_args  # default=0 (85/102/45C)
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
        assert free_b > 524288, f'FAT16 free too low: {free_b}'
        payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=6, mtime=0)
        hdr = bytearray(h37d_raw[:4096])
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
        subprocess.run(avbtool + ['info_image', '--image', str(out_p)], check=True, stdout=subprocess.DEVNULL)
        chk = check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']

        _, _, _, vfat = extract_fat(out_p)
        vtc = vfat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
        vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
        vm = re.search(r'id = "xnu".*?args = "([^"]+)"', vtoml, re.S)
        assert vm and len(vm.group(1).encode('utf-8')) == args_len and len(vm.group(1).encode('utf-8')) <= 1023
        assert EXPECTED_C123_CDHASH in vtc and OLD_W27_CDHASH not in vtc
        assert sess in vtoml and 'timeout = 8' in vtoml and 'elden-smmu-huge=1' not in vtoml
        print(f'[PASS] 3. {name} session={sess} sha256={chk.sha256} args={args_len}B (<=1023B, headroom={1023-args_len}B) fat_free={free_b/1048576:.2f}MiB AVB=OK READBACK=OK', flush=True)
        return {
            'file': name, 'session': sess, 'sha256': chk.sha256,
            'args_len': args_len, 'args_headroom': 1023 - args_len,
            'args': new_args.replace('@SESSION@', sess),
            'fat_free_bytes': free_b, 'avb_rollback_index': 1738713600,
        }

    h37d_manifest = json.loads((H37D_WIN / 'manifest-h37d-110g.json').read_text('utf-8'))
    args_165 = h37d_manifest['images'][0]['args']
    if 'elden-screen-class=' not in args_165:
        args_165 = args_165 + ' elden-screen-class=14'
    args_ci = h37d_manifest['images'][1]['args']

    manifest = {
        'wave': 'H37e-110g',
        'hardware_qualified': False,
        'kernel_base': 'v14.2-unified-base (dcfac2e) + 40f7ad0 (955ed92 only changed .gitignore)',
        'rebuilt_objects': [
            'kern_exec.o (job 584, EldenWatchdogPolicy.inc: elden_sm_user_sb_v1)',
            'vm_unix.o (job 677, dynamic mov w8, #cls)',
            'ArmDTPlatform.o -> libArmDTPlatform.a (job 540, sc=14 -> subtype=2732)',
        ],
        'metal_bundle': 'elden-gb6-1425-c123 @ 6bb443d (tag v14.2.5-champion-c123; binary built identically from 4c5ea78 + LINEAR_WG=1/MORE_WAVES=1/LDIB=1/PREAMBLE=0)',
        'metal_cdhash': EXPECTED_C123_CDHASH.hex(),
        'metal_sha256': EXPECTED_C123_SHA,
        'mod_init_bytes': mi,
        'thermal_default': 'profile=0 (85.0C passive / 102.0C clamp / 45.0C battery)',
        'vulkan_baseline_official': 24439,
        'vulkan_baseline_note': '2026-12-25 screenshot 03-gpu-vulkan-result.png (ANTI-SINKING-LEDGER-20261227.md); 2026-12-26 history.db recorded 24443',
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': [
            make_img('boot-signed-h37e-110g-165hz-full.img', args_165, tc_prod, gpu_prod, is_daily=True),
            make_img('boot-signed-h37e-110g-120hz-pixreg-bench.img', args_ci, tc_bench, gpu_bench, is_daily=False),
        ],
    }
    mp = OUT_WIN / 'manifest-h37e-110g.json'
    mp.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'[ALL PASS] [H37e]-110g manifest written to {mp}', flush=True)


if __name__ == '__main__':
    main()
