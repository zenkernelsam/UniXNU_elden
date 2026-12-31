#!/usr/bin/env python3
"""Surgical build, link, Prelink 30/30, REAL FAT16 CI check, and AVB-sign [H39a]-110g (Goal 16 Sprint 16A).

Exact composition atop certified [H38]-110g (v15.0-goal15-closed @ c401bf8):
  - Kernel deltas (pure scalar ARM64, 0 FP/SIMD, exact mod_init parity):
      1. kern_exec.o (job 584): patches/xnu/EldenWatchdogPolicy.inc (atomic writes + fsync + svcs=%u)
      2. arm_vm_init.o (job 293) + start.o (job 304): BOOTSTRAP_TABLE_SIZE 36 -> 48 pages (147456 -> 196608 B)
         - verifies start.o disassembly has 3x #0x30 (#0x30000) and 0x #0x24 (#0x24000)
      3. libEldenGpu.a (from h37d):
         - EldenGpuRuntime.o: EldenGpuDcvsPolicy.h (R3b soft-rearm < 85.0 C) + dcvsR3bPausedAtUs + earlyWake fix
         - NativeAdrenoPublish.o: post-retireCompleted(g.lock) state re-checks in rotate_present_submit(_to_desc)
      4. libShengUfs.a (from h36d):
         - EldenPersistentData_Command.o: Command.c/h (FUA=0 phase=3 cached write + end_cached)
         - ShengUfs.o: NativeUfs.cpp windowLock guards + EldenUfsCompletion.inc freeze-first halt
           + EldenDataStore.inc + EldenDataCommandGate.inc
      5. libEldenPcie.a (from h36d):
         - PianoNativeL45.o: real msi_data & 0xffffu vector passed to program_ring_msi
         - Station.o: H36D Station.cpp + saved_msi_* re-applied after dpProgram() + kSrcRingConsumerInt0=0u
         - EldenWifiNet17.late.o: Net17Source.py (net_now_us, gLock, MTU 1600 clamp, backpressure)
  - Metal bundle: elden-g16a-xr10 @ bce974f (atop b23dc6d / c123+SCCP)
      allowlists *Poster (excl PosterBoard) XR10 formats (AegirPoster SIGABRT fix)
      cdhash=45cc2a56e1dffe692626a8583848211812289151
  - Daemon: recompiled elden-laninstalld (strict JSON + /dcim + /app-data)
      cdhash=4f72acdec9c9027281957fb54ee0a9d9b89bf980
  - AVB images (1738713600/0/3, default thermal profile=0, NO amfi_get_out_of_my_way, NO elden-ufs-adapt-spin=1):
      1. boot-signed-h39a-110g-120hz-pixreg-bench.img (<= 800 B boot-args)
      2. boot-signed-h39a-110g-165hz-full.img (<= 729 B boot-args)

Note: drivers/EldenWifi/UmacRegisterAccess.inc is source-fixed in repo but NOT linked into active libEldenPcie.a.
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
import zlib

MAIN = pathlib.Path('/mnt/d/Desktop/Git/UniXNU_elden')
EDL_WORK = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work')
H38_WIN = EDL_WORK / 'stage7-fullstack-h38-110g'
OUT_WIN = EDL_WORK / 'stage7-fullstack-h39a-110g'
STAGING_WIN = OUT_WIN / 'staging'
G16A_BUNDLE_DIR = STAGING_WIN / 'NativeAdrenoMetalV2_g16a_c123_sccp_xr10.bundle'
G16A_LAN_BIN = STAGING_WIN / 'elden-laninstalld'

H36D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
H37D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37d-110g')
H38_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h38-110g')
REC_WORK = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39a-110g')
CLEAN_BT_BASE = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2')
MOTION_BASE = CLEAN_BT_BASE / 'native'
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool')
ORIG_KC = pathlib.Path('/root/elden-r86-inputs/kernelcache.decompressed')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
INPUTS = pathlib.Path('/root/elden-r86-inputs')

LLVM_BIN = pathlib.Path('/root/llvm-20/bin')
CLANG = LLVM_BIN / 'clang'
CLANGXX = LLVM_BIN / 'clang++'
LLVM_AR = LLVM_BIN / 'llvm-ar'
LLVM_NM = LLVM_BIN / 'llvm-nm'
LLVM_OBJDUMP = LLVM_BIN / 'llvm-objdump'
LLVM_OBJCOPY = LLVM_BIN / 'llvm-objcopy'

# Pinned upstream research repos (regenerated via tools/build_gpu_offline.py, derive_gpu_opp_inputs.py, prepare_gpu_firmware.py)
RESEARCH = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research')

sys.path[:0] = [str(MAIN / 'tools'), str(MAIN / 'tools/device'), str(MAIN / 'scripts')]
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
EXPECTED_METAL_CDHASH = bytes.fromhex('45cc2a56e1dffe692626a8583848211812289151')
OLD_METAL_CDHASH = bytes.fromhex('a0505c93aca6a3530670b26cbc726ee9ba6aae33')

EXPECTED_LAN_SHA = 'a15f26a71129c48cf00c2a8458b86dab0974e3edb9061dc0c41c3923994c8864'
EXPECTED_LAN_CDHASH = bytes.fromhex('4f72acdec9c9027281957fb54ee0a9d9b89bf980')
OLD_LAN_CDHASH = bytes.fromhex('122cbcaff68b2c1204824b946736de82fd50adda')

PAYLOAD_SECTORS = 172032  # 84 MiB FAT16

SLIM_DROP_TOKENS = {
    'amfi_get_out_of_my_way',
    'elden-ufs-adapt-spin=1',
    'elden-wifi-rejoin=1',
    'elden-pen-eraser=1',
    'elden-tear-wait=1',
    'elden-dpu-direct=1',
    'elden-t104-lockless-fence=1',
    'elden-cpufamily=1',
}

PENDING_OPT_IN_GATES = [
    'elden-gpu-llcc=1',
    'elden-dpu-ubwc=1',
    'elden-dpu-multilayer=1',
    'elden-video=4 (CI only; daily=1)',
    'elden-screen-class=14 (daily verified in H38)',
    'NM_AIR_OPT_SCCP_FULL_V1_DEFAULT=1 (in c123+SCCP+XR10)',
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
                      allow_removed_undef: set[str] | None = None):
    allow_u = allow_added_undef or set()
    allow_d = allow_added_def or set()
    allow_ru = allow_removed_undef or set()
    u_old, u_new = _sym_set(old_obj, ['-u']), _sym_set(new_obj, ['-u'])
    d_old, d_new = _sym_set(old_obj, ['-g', '--defined-only']), _sym_set(new_obj, ['-g', '--defined-only'])
    rem_u = (u_old - u_new) - allow_ru
    add_u = (u_new - u_old) - allow_u
    rem_d = d_old - d_new
    add_d = (d_new - d_old) - allow_d
    assert not rem_u and not add_u, f'{label} undef diff: -{sorted(rem_u)} +{sorted(add_u)}'
    assert not rem_d and not add_d, f'{label} def diff: -{sorted(rem_d)} +{sorted(add_d)}'


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    cnt = txt.count(old)
    assert cnt == 1, f'{label}: expected 1 match, got {cnt}'
    return txt.replace(old, new, 1)


def slim_boot_args(args_str: str) -> str:
    toks = [t for t in args_str.split() if t not in SLIM_DROP_TOKENS]
    return ' '.join(toks)


def extract_ar_member(ar_path: pathlib.Path, member: str, out_path: pathlib.Path) -> pathlib.Path:
    out_path.write_bytes(subprocess.check_output([str(LLVM_AR), 'p', str(ar_path), member]))
    return out_path


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 0. Verify staged G16A Metal XR10 + elden-laninstalld
    # ------------------------------------------------------------------
    metal_bin_p = G16A_BUNDLE_DIR / 'NativeAdrenoMetalV2'
    metal_cr_p = G16A_BUNDLE_DIR / '_CodeSignature/CodeResources'
    metal_bytes = metal_bin_p.read_bytes()
    metal_cr_bytes = metal_cr_p.read_bytes()
    metal_sha = hashlib.sha256(metal_bytes).hexdigest()
    assert metal_sha == EXPECTED_METAL_SHA, f'Metal SHA mismatch: {metal_sha}'
    for mk in (b'1425-c123-lmwld', b'-sccpfull1', b'rpso boimp ok'):
        assert mk in metal_bytes, f'Metal marker missing: {mk!r}'

    lan_bytes = G16A_LAN_BIN.read_bytes()
    lan_sha = hashlib.sha256(lan_bytes).hexdigest()
    assert lan_sha == EXPECTED_LAN_SHA, f'elden-laninstalld SHA mismatch: {lan_sha}'
    assert b'swapin_iotier_boost' in lan_bytes and b'CB_SPAN' in lan_bytes
    print(f'[PASS] 0. G16A Metal XR10 ({metal_sha[:16]}...) + elden-laninstalld ({lan_sha[:16]}...) verified', flush=True)

    xres_raw = json.loads((CLEAN_BT_BASE / 'xnu/build/results.json').read_text('utf-8'))
    xres = xres_raw['results'] if isinstance(xres_raw, dict) and 'results' in xres_raw else xres_raw
    nres = json.loads((MOTION_BASE / 'build/results.json').read_text('utf-8'))
    ncap = json.loads((MOTION_BASE / 'capture.json').read_text('utf-8'))
    xnu_bsd_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT'
    xnu_osfmk_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'
    disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))
    gpu_cwd = CLEAN_BT_BASE / 'native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'

    # ------------------------------------------------------------------
    # 1a. Rebuild kern_exec.o (job 584) with atomic EldenWatchdogPolicy.inc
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
    old_ke_ov = json.loads((H38_WORK / 'kern_exec.overlay.json').read_text('utf-8'))
    for r in old_ke_ov.get('roots', []):
        ec = r.get('external-contents', '')
        if '/stage7-fullstack-h38-110g/ke_bsd_dir/' in ec:
            r['external-contents'] = ec.replace('/stage7-fullstack-h38-110g/ke_bsd_dir/', '/stage7-fullstack-h39a-110g/ke_bsd_dir/')
        elif ec.endswith('trust_caches.h'):
            r['external-contents'] = str(tc_hdr_p)
        elif ec.endswith('EldenBtRuntimePayload.h'):
            r['external-contents'] = str(ke_dir / 'EldenBtRuntimePayload.h')
    ke_ov_p = WORK / 'kern_exec.overlay.json'
    ke_ov_p.write_text(json.dumps(old_ke_ov), encoding='utf-8')
    for hdr_name in ('EldenBtLaunchCache.h', 'EldenIconCpuEnv.inc', 'EldenIconCpuPaths.h', 'EldenIconCpuPayload.h', 'kern_exec_internal.h'):
        src_ec = next(
            r['external-contents']
            for r in old_ke_ov.get('roots', [])
            if r.get('name', '').endswith('/' + hdr_name) and pathlib.Path(r.get('external-contents', '')).is_file()
        )
        if pathlib.Path(src_ec) != (ke_dir / hdr_name):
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
    ins_ke = ke_cmd.index('-cc1') + 1 if '-cc1' in ke_cmd else 1
    ke_cmd = ke_cmd[:ins_ke] + [*MACRO_PREFIX_FLAGS, '-I', str(ke_dir)] + ke_cmd[ins_ke:]
    ke_cmd = [a for a in ke_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ke_cmd = ke_cmd[:ke_cmd.index('-o')] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ke_cmd[ke_cmd.index('-o'):]
    run(ke_cmd, 'compile-kern_exec-h39a', cwd=xnu_bsd_cwd)
    assert_zero_fp(ke_obj, 'kern_exec.o')
    assert mod_init_size(ke_obj) == 0
    assert_sym_parity(
        H38_WORK / 'kern_exec.o', ke_obj, 'kern_exec.o',
        allow_added_undef={'_sys_fstat64', '_sys_unlink', '_sys_rename', '_sys_fsync', '_sys_fchmod', '_sys_fchown'},
    )
    ke_b = ke_obj.read_bytes()
    assert b'.tmp' in ke_b and b'ELDEN_UX stage_manager=%u err=%d wm_err=%d user_sb_reset=%d' in ke_b
    assert b'ELDEN_PREFS_POLICY' in ke_b
    print(f'[PASS] 1a. kern_exec.o ({ke_obj.stat().st_size} B, atomic writes + svcs=%u, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1b. Rebuild arm_vm_init.o (job 293) + start.o (job 304): 36 -> 48 pages
    # ------------------------------------------------------------------
    pmap_h_src = (REC_WORK / 'xnu_objs/src/osfmk/arm/pmap/pmap.h').read_text('utf-8')
    pmap_h_src = rep_once(
        pmap_h_src,
        '#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * 36)',
        '#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * 48)',
        'pmap.h BOOTSTRAP_TABLE_SIZE 36->48',
    )
    pmap_h_p = WORK / 'arm_vm_pmap.h'
    pmap_h_p.write_text(pmap_h_src, encoding='utf-8')

    ov293 = json.loads((REC_WORK / 'xnu_objs/arm_vm_init.overlay.json').read_text('utf-8'))
    for r in ov293.get('roots', []):
        if r.get('name', '').endswith('/osfmk/arm/pmap/pmap.h'):
            r['external-contents'] = str(pmap_h_p)
    ov293_p = WORK / 'arm_vm_init.overlay.json'
    ov293_p.write_text(json.dumps(ov293), encoding='utf-8')
    avm_cmd = strip_ubsan_and_fp(list(xres['293']['command']))
    avm_cmd[avm_cmd.index('-ivfsoverlay') + 1] = str(ov293_p)
    avm_obj = WORK / 'arm_vm_init.o'
    avm_cmd[avm_cmd.index('-o') + 1] = str(avm_obj)
    avm_cmd = [a for a in avm_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_avm = avm_cmd.index('-o')
    avm_cmd = avm_cmd[:ins_avm] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + avm_cmd[ins_avm:]
    run(avm_cmd, 'compile-arm_vm_init-h39a', cwd=xnu_osfmk_cwd)
    assert_zero_fp(avm_obj, 'arm_vm_init.o')
    assert mod_init_size(avm_obj) == 0
    assert_sym_parity(
        REC_WORK / 'xnu_objs/arm_vm_init.o', avm_obj, 'arm_vm_init.o',
        allow_removed_undef={'___ubsan_handle_add_overflow_minimal', '___ubsan_handle_mul_overflow_minimal',
                             '___ubsan_handle_negate_overflow_minimal', '___ubsan_handle_sub_overflow_minimal'},
    )

    # Verify bootstrap_pagetables size in arm_vm_init.o == 48 * 4096 = 196608 (0x30000)
    avm_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', str(avm_obj)], text=True)
    assert '#0x30' in avm_dis or '0x30000' in avm_dis, 'arm_vm_init.o missing 48-page (0x30) bootstrap check!'
    print(f'[PASS] 1b-1. arm_vm_init.o ({avm_obj.stat().st_size} B, BOOTSTRAP_TABLE_SIZE=48pg, 0 FP/SIMD)', flush=True)

    # start.o (job 304) with updated assym.s (147456 -> 196608)
    asm_inc_dir = WORK / 'asm_inc'
    asm_inc_dir.mkdir()
    assym_txt = (REC_WORK / 'xnu_objs/asm_inc/assym.s').read_text('utf-8')
    assym_txt = rep_once(assym_txt, '#define BOOTSTRAP_TABLE_BYTES 147456', '#define BOOTSTRAP_TABLE_BYTES 196608', 'assym.s BYTES')
    assym_txt = rep_once(assym_txt, '#define BOOTSTRAP_TABLE_BYTES_NUM 147456', '#define BOOTSTRAP_TABLE_BYTES_NUM 196608', 'assym.s BYTES_NUM')
    (asm_inc_dir / 'assym.s').write_text(assym_txt, encoding='utf-8')
    for extra in (REC_WORK / 'xnu_objs/asm_inc').iterdir():
        if extra.name != 'assym.s' and extra.is_file():
            shutil.copy2(extra, asm_inc_dir / extra.name)

    st_cmd = list(xres['304']['command'])
    st_cmd[st_cmd.index('-o') + 1] = str(WORK / 'start.o')
    # Insert -I asm_inc_dir right before the first -I (or before -o) so our assym.s wins
    ins_st = st_cmd.index('-I') if '-I' in st_cmd else st_cmd.index('-o')
    st_cmd = st_cmd[:ins_st] + ['-I', str(asm_inc_dir)] + st_cmd[ins_st:]
    start_obj = WORK / 'start.o'
    run(st_cmd, 'compile-start-h39a', cwd=xnu_osfmk_cwd)
    assert mod_init_size(start_obj) == 0
    assert_sym_parity(REC_WORK / 'xnu_objs/start.o', start_obj, 'start.o')
    st_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', str(start_obj)], text=True)
    hits_30 = re.findall(r'(?:mov\s+x2,\s+#0x30\b|add\s+x10,\s+x25,\s+#0x30,\s+lsl\s+#12)', st_dis)
    hits_24 = re.findall(r'(?:mov\s+x2,\s+#0x24\b|add\s+x10,\s+x25,\s+#0x24,\s+lsl\s+#12)', st_dis)
    assert len(hits_30) == 3 and len(hits_24) == 0, f'start.o bootstrap mismatch: 0x30={hits_30}, 0x24={hits_24}'
    print(f'[PASS] 1b-2. start.o ({start_obj.stat().st_size} B, 3x #0x30 = 48 pages, 0x #0x24, exact sym parity)', flush=True)

    # ------------------------------------------------------------------
    # 1c. Rebuild libEldenGpu.a (EldenGpuRuntime.o + NativeAdrenoPublish.o)
    # ------------------------------------------------------------------
    gpu_ar_dir = WORK / 'gpu_ar'
    gpu_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H37D_WORK / 'gpu_ar/libEldenGpu.a')], 'gpu-extract-h39a', cwd=gpu_ar_dir)
    old_gpu_rt_o = extract_ar_member(H37D_WORK / 'gpu_ar/libEldenGpu.a', 'EldenGpuRuntime.o', WORK / 'EldenGpuRuntime.old.o')
    old_pub_o = extract_ar_member(H37D_WORK / 'gpu_ar/libEldenGpu.a', 'NativeAdrenoPublish.o', WORK / 'NativeAdrenoPublish.old.o')

    gpu_pinned = WORK / 'gpu_pinned'
    run([
        sys.executable, str(MAIN / 'tools/build_gpu_offline.py'),
        'prepare', '--references', str(RESEARCH), '--output', str(gpu_pinned),
    ], 'gpu-prepare-pinned-h39a')
    gpu_opps = WORK / 'gpu_opps'
    run([
        sys.executable, str(MAIN / 'tools/derive_gpu_opp_inputs.py'),
        '--linux', str(RESEARCH / 'tb322fc-linux-kernel'), '--output', str(gpu_opps),
    ], 'gpu-derive-opps-h39a')
    gpu_fw = WORK / 'gpu_fw'
    run([
        sys.executable, str(MAIN / 'tools/prepare_gpu_firmware.py'),
        '--references', str(RESEARCH), '--output', str(gpu_fw),
    ], 'gpu-prepare-fw-h39a')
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

    # Patch EldenGpuRuntime.cpp (exact G16A pause/resume + earlyWake thermalCap fix)
    gpu_rt_src = (H36D_WORK / 'EldenGpuRuntime.cpp').read_text('utf-8')
    gpu_rt_src = rep_once(
        gpu_rt_src,
        '    if(!idleVotesLock || __atomic_load_n(&idleVotesDown,__ATOMIC_ACQUIRE))return;\n'
        '    const uint32_t screenOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '    if(screenOff)return;\n'
        '    State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
        '    if(!st || !st->oob_lock || st->gmu.poisoned || st->startup.gpu_count<2u || st->startup.bandwidth_count<2u)return;\n'
        '    const uint64_t nowUs=clockUs();',
        '    static uint64_t dcvsR3bPausedAtUs=0ULL;\n'
        '    const uint32_t screenOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '    if(!idleVotesLock || __atomic_load_n(&idleVotesDown,__ATOMIC_ACQUIRE) || screenOff) {\n'
        '        const uint64_t pauseUs=clockUs();\n'
        '        uint64_t zero=0ULL;\n'
        '        __atomic_compare_exchange_n(&dcvsR3bPausedAtUs,&zero,pauseUs,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED);\n'
        '        return;\n'
        '    }\n'
        '    State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
        '    if(!st || !st->oob_lock || st->gmu.poisoned || st->startup.gpu_count<2u || st->startup.bandwidth_count<2u)return;\n'
        '    const uint64_t nowUs=clockUs();\n'
        '    const uint64_t pausedAt=__atomic_exchange_n(&dcvsR3bPausedAtUs,0ULL,__ATOMIC_ACQ_REL);\n'
        '    if(pausedAt && nowUs>pausedAt) {\n'
        '        elden_gpu_r3b_resume_after(&dcvsR3bState,nowUs*1000ULL,(nowUs-pausedAt)*1000ULL);\n'
        '    }',
        'EldenGpuRuntime.cpp dcvsR3bPausedAtUs',
    )
    gpu_rt_src = rep_once(
        gpu_rt_src,
        '        const uint32_t wakeTarget=(topOpp>=ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP)?ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP:effMin;\n'
        '        if(wakeTarget<=cur)return;\n'
        '        want=wakeTarget;reason=6u;\n'
        '        __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);',
        '        const uint32_t wakeTarget=(topOpp>=ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP)?ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP:effMin;\n'
        '        if(thermalCap>=1u && thermalCap<cur) {\n'
        '            want=thermalCap;reason=3u;\n'
        '            __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
        '        } else if(wakeTarget<=cur) {\n'
        '            return;\n'
        '        } else {\n'
        '            want=wakeTarget;reason=6u;\n'
        '            __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
        '        }',
        'EldenGpuRuntime.cpp earlyWake thermalCap',
    )
    gpu_rt_src = rep_once(
        gpu_rt_src,
        '    if(earlyWake && want<=cur)return;',
        '    if(earlyWake && want<=cur && reason!=3u)return;',
        'EldenGpuRuntime.cpp earlyWake allow thermal down',
    )
    gpu_rt_cpp = WORK / 'EldenGpuRuntime.cpp'
    gpu_rt_cpp.write_text(gpu_rt_src, encoding='utf-8')
    new_gpu_rt_o = WORK / 'EldenGpuRuntime.o'
    compile_gpu_tu(gpu_rt_cpp, new_gpu_rt_o, 'compile-EldenGpuRuntime-h39a')
    assert mod_init_size(new_gpu_rt_o) == mod_init_size(old_gpu_rt_o)
    assert_sym_parity(old_gpu_rt_o, new_gpu_rt_o, 'EldenGpuRuntime.o')

    # Patch NativeAdrenoPublish.cpp (H36D top-level 158KB copy with smmu_huge + lockFree + 2 post-retireCompleted state re-checks)
    pub_src = (H36D_WORK / 'NativeAdrenoPublish.cpp').read_text('utf-8')
    guard_ready = (
        '        (void)g.submit->retireCompleted(g.lock);\n'
        '        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||\n'
        '            !gRotatePresent.ready || !gRotatePresent.vm) {\n'
        '            rc = kIOReturnNotReady;\n'
        '        } else'
    )
    guard_desc = (
        '        (void)g.submit->retireCompleted(g.lock);\n'
        '        if (eldenGpuClosed(&eldenGate) || !g.published || !g.ring || g.ring->poisoned() ||\n'
        '            !gRotatePresent.vm) {\n'
        '            rc = kIOReturnNotReady;\n'
        '        } else'
    )
    old_block = (
        '    if (!rc && g.submit->tableMode() == 1 && gEldenLastSubmitVm != gRotatePresent.vm->vm()) {\n'
        '        (void)g.submit->retireCompleted(g.lock);\n'
        '        if'
    )
    assert pub_src.count(old_block) == 2, f'Expected 2 rotate_present retireCompleted blocks, got {pub_src.count(old_block)}'
    idx1 = pub_src.index(old_block)
    idx2 = pub_src.index(old_block, idx1 + len(old_block))
    pub_src = (
        pub_src[:idx1]
        + '    if (!rc && g.submit->tableMode() == 1 && gEldenLastSubmitVm != gRotatePresent.vm->vm()) {\n'
        + guard_ready + ' if'
        + pub_src[idx1 + len(old_block):idx2]
        + '    if (!rc && g.submit->tableMode() == 1 && gEldenLastSubmitVm != gRotatePresent.vm->vm()) {\n'
        + guard_desc + ' if'
        + pub_src[idx2 + len(old_block):]
    )
    pub_cpp = WORK / 'NativeAdrenoPublish.cpp'
    pub_cpp.write_text(pub_src, encoding='utf-8')
    new_pub_o = WORK / 'NativeAdrenoPublish.o'
    compile_gpu_tu(pub_cpp, new_pub_o, 'compile-NativeAdrenoPublish-h39a')
    assert mod_init_size(new_pub_o) == mod_init_size(old_pub_o)
    assert_sym_parity(old_pub_o, new_pub_o, 'NativeAdrenoPublish.o')

    shutil.copy2(new_gpu_rt_o, gpu_ar_dir / 'EldenGpuRuntime.o')
    shutil.copy2(new_pub_o, gpu_ar_dir / 'NativeAdrenoPublish.o')
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_gpu_ar = gpu_ar_dir / 'libEldenGpu.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_gpu_ar, *gpu_members], 'ar-libEldenGpu-h39a', cwd=gpu_ar_dir)
    print(f'[PASS] 1c. libEldenGpu.a rebuilt (EldenGpuRuntime.o + NativeAdrenoPublish.o, 0 FP/SIMD, mod_init parity)', flush=True)

    # ------------------------------------------------------------------
    # 1d. Rebuild libShengUfs.a (EldenPersistentData_Command.o + ShengUfs.o)
    # ------------------------------------------------------------------
    ufs_ar_dir = WORK / 'ufs_ar'
    ufs_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H36D_WORK / 'ufs_ar/libShengUfs.a')], 'ufs-extract-h39a', cwd=ufs_ar_dir)
    old_cmd_o = WORK / 'EldenPersistentData_Command.old.o'
    shutil.copy2(ufs_ar_dir / 'EldenPersistentData_Command.o', old_cmd_o)
    old_ufs_o = WORK / 'ShengUfs.old.o'
    shutil.copy2(ufs_ar_dir / 'ShengUfs.o', old_ufs_o)

    # Compile Command.c (pure scalar freestanding C11, exact match to old_cmd_o flags)
    cmd_shim_dir = WORK / 'cmd_shim'
    cmd_shim_dir.mkdir()
    (cmd_shim_dir / 'string.h').write_text(
        '#pragma once\n#include <stddef.h>\n'
        'void *memcpy(void *dst, const void *src, size_t n);\n'
        'void *memset(void *dst, int c, size_t n);\n'
        'int memcmp(const void *a, const void *b, size_t n);\n',
        encoding='utf-8',
    )
    clang_res_inc = subprocess.check_output([str(CLANG), '-print-resource-dir'], text=True).strip() + '/include'
    new_cmd_o = WORK / 'EldenPersistentData_Command.o'
    run([
        CLANG, '--target=arm64-apple-ios17.0',
        '-std=c11', '-O2', '-ffreestanding', '-nostdinc', '-fno-builtin',
        '-fstack-protector-strong', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS,
        '-isystem', clang_res_inc,
        '-I', str(cmd_shim_dir),
        '-I', str(MAIN / 'drivers/EldenPersistentData'),
        '-I', str(MAIN / 'package'),
        '-c', str(MAIN / 'drivers/EldenPersistentData/Command.c'),
        '-o', str(new_cmd_o),
    ], 'compile-Command-h39a', cwd=WORK)
    assert_zero_fp(new_cmd_o, 'EldenPersistentData_Command.o')
    assert mod_init_size(new_cmd_o) == 0
    assert_sym_parity(
        old_cmd_o, new_cmd_o, 'EldenPersistentData_Command.o',
        allow_added_def={'_elden_data_command_write_cached', '_elden_data_command_end_cached'},
        allow_added_undef={'_elden_data_fence_poison'},
    )

    # Copy H36D ufs_src and apply exact G16A patches
    ufs_src_dir = WORK / 'ufs_src'
    shutil.copytree(H36D_WORK / 'ufs_src', ufs_src_dir)
    nu_p = ufs_src_dir / 'NativeUfs.cpp'
    nu_txt = nu_p.read_text('utf-8')
    nu_txt = rep_once(
        nu_txt,
        '  uint8_t *takeBounce(){\n    if(panic_active()||!queueReady())return nullptr;\n    IOLockLock(windowLock);',
        '  uint8_t *takeBounce(){\n    if(panic_active()||!queueReady()||!windowLock)return nullptr;\n    IOLockLock(windowLock);',
        'NativeUfs.cpp takeBounce !windowLock',
    )
    nu_txt = rep_once(
        nu_txt,
        '  void giveBounce(uint8_t *buffer){\n    IOLockLock(windowLock);',
        '  void giveBounce(uint8_t *buffer){\n    if(!buffer||panic_active()||!windowLock)return;\n    IOLockLock(windowLock);',
        'NativeUfs.cpp giveBounce !windowLock',
    )
    nu_p.write_text(nu_txt, encoding='utf-8')

    ec_p = ufs_src_dir / 'EldenUfsCompletion.inc'
    ec_txt = ec_p.read_text('utf-8')
    ec_txt = rep_once(
        ec_txt,
        'extern "C" void elden_ufs_queue_halt(){\n'
        '    eldenUfsIrqStop();\n'
        '    if(gHost.hc){\n'
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '    }\n'
        '    if(gHost.ready&&gHost.hc&&!read32(gHost.hc,0x58)){\n'
        '        (void)eldenUfsHaltSyncCache();\n'
        '    }\n'
        '    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);\n'
        '    thread_wakeup((event_t)&gQueuePool);\n'
        '    if(gHost.hc){\n'
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '        const uint32_t saved_ahit=read32(gHost.hc,0x18);\n'
        '        (void)saved_ahit;\n'
        '        hostWrite(0x24,0u);\n'
        '        hostWrite(0x18,0u);\n'
        '        hostWrite(0x60,0u);\n'
        '        for(unsigned w=0;w<10000u&&(read32(gHost.hc,0x60)&1u);++w)IODelay(10);\n'
        '    }\n'
        '}',
        'extern "C" void elden_ufs_queue_halt(){\n'
        '    eldenUfsIrqStop();\n'
        '    if(gHost.hc){\n'
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '    }\n'
        '    if(!panic_active()&&__atomic_load_n(&gHost.ready,__ATOMIC_ACQUIRE)&&gHost.hc&&!read32(gHost.hc,0x58)){\n'
        '        (void)eldenUfsHaltSyncCache();\n'
        '    }\n'
        '    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);\n'
        '    thread_wakeup((event_t)&gQueuePool);\n'
        '    if(gHost.hc){\n'
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '        hostWrite(0x24,0u);\n'
        '        if(!read32(gHost.hc,0x58)){\n'
        '            hostWrite(0x18,0u);\n'
        '            hostWrite(0x60,0u);\n'
        '            for(unsigned w=0;w<10000u&&(read32(gHost.hc,0x60)&1u);++w)IODelay(10);\n'
        '        }\n'
        '    }\n'
        '}',
        'EldenUfsCompletion.inc halt sync before freeze',
    )
    ec_p.write_text(ec_txt, encoding='utf-8')

    # Build ShengUfs.o using H36D overlay repointed to WORK/ufs_src + MAIN driver-patches/PersistentData FIRST
    ufs_ov = json.loads((H36D_WORK / 'ShengUfs.overlay.json').read_text('utf-8'))
    for r in ufs_ov.get('roots', []):
        ec = r.get('external-contents', '')
        if '/stage7-fullstack-h36d-110g/ufs_src/' in ec:
            r['external-contents'] = ec.replace('/stage7-fullstack-h36d-110g/ufs_src/', '/stage7-fullstack-h39a-110g/ufs_src/')
    ufs_ov_p = WORK / 'ShengUfs.overlay.json'
    ufs_ov_p.write_text(json.dumps(ufs_ov), encoding='utf-8')
    unit_res = json.loads((CLEAN_BT_BASE / 'units/result.json').read_text('utf-8'))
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
    run(ufs_cmd, 'compile-ShengUfs-h39a', cwd=ufs_cwd if ufs_cwd.exists() else WORK)
    assert_zero_fp(new_ufs_o, 'ShengUfs.o')
    assert mod_init_size(new_ufs_o) == mod_init_size(old_ufs_o)
    assert_sym_parity(
        old_ufs_o, new_ufs_o, 'ShengUfs.o',
        allow_added_undef={'_elden_data_command_write_cached', '_elden_data_command_end_cached'},
    )
    ufs_undefs = _sym_set(new_ufs_o, ['-u'])
    assert '_elden_data_command_write_cached' in ufs_undefs and '_elden_data_command_end_cached' in ufs_undefs

    shutil.copy2(new_cmd_o, ufs_ar_dir / 'EldenPersistentData_Command.o')
    shutil.copy2(new_ufs_o, ufs_ar_dir / 'ShengUfs.o')
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_ufs_ar = ufs_ar_dir / 'libShengUfs.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_ufs_ar, *ufs_members], 'ar-libShengUfs-h39a', cwd=ufs_ar_dir)
    print(f'[PASS] 1d. libShengUfs.a rebuilt (Command.o + ShengUfs.o dswb=1 cached/sync/halt-freeze, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1e. Rebuild libEldenPcie.a (PianoNativeL45.o + Station.o + EldenWifiNet17.late.o)
    # ------------------------------------------------------------------
    pcie_ar_dir = WORK / 'pcie_ar'
    pcie_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H36D_WORK / 'pcie_ar/libEldenPcie.a')], 'pcie-extract-h39a', cwd=pcie_ar_dir)
    old_l45_o = WORK / 'PianoNativeL45.old.o'
    shutil.copy2(pcie_ar_dir / 'PianoNativeL45.o', old_l45_o)
    old_sta_o = WORK / 'Station.old.o'
    shutil.copy2(pcie_ar_dir / 'Station.o', old_sta_o)
    old_n17_o = WORK / 'EldenWifiNet17.late.old.o'
    shutil.copy2(pcie_ar_dir / 'EldenWifiNet17.late.o', old_n17_o)

    # PianoNativeL45.o from MAIN (verified 0 dropped defs/undefs vs H36D!)
    new_l45_o = WORK / 'PianoNativeL45.o'
    run([
        CLANGXX, '--target=arm64-apple-ios17.0',
        '-std=c++17', '-O2', '-ffreestanding', '-nostdinc++', '-fno-builtin',
        '-fno-exceptions', '-fno-rtti', '-fno-stack-protector',
        '-fno-threadsafe-statics', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenWifi/portable/l45'),
        '-I', str(MAIN / 'drivers/EldenWifi/portable/l45/upstream'),
        '-I', str(MAIN / 'drivers/EldenWifi/portable/station'),
        '-I', str(MAIN / 'drivers/EldenWifi/portable'),
        '-I', str(MAIN / 'drivers/EldenWifi'),
        '-c', str(MAIN / 'drivers/EldenWifi/portable/l45/PianoNativeL45.cpp'),
        '-o', str(new_l45_o),
    ], 'compile-PianoNativeL45-h39a', cwd=WORK)
    assert_zero_fp(new_l45_o, 'PianoNativeL45.o')
    assert mod_init_size(new_l45_o) == 0
    assert_sym_parity(
        old_l45_o, new_l45_o, 'PianoNativeL45.o',
        allow_added_def={'_elden_wifi_poll_wait_us'},
        allow_added_undef={'_elden_wifi_station_program_ring_msi'},
    )
    assert b'ELDEN_WIFI_MSI ring_program rc=%d addr=%#llx ce_vec=%u dp_vec=%u' in new_l45_o.read_bytes()

    # Station.o: copy H36D/wifi_station verbatim (preserving ALL H36D patches!) and add G16A MSI block
    sta_dir = WORK / 'wifi_station'
    shutil.copytree(H36D_WORK / 'wifi_station', sta_dir)
    sta_cpp = sta_dir / 'portable/station/Station.cpp'
    sta_src = sta_cpp.read_text('utf-8')
    msi_globals = (
        'static uint64_t saved_msi_addr=0;\n'
        'static uint32_t saved_ce_vec=0,saved_dp_vec=0;\n'
        'static bool saved_msi_valid=false;\n'
        'static void elden_wifi_station_apply_ring_msi(void){\n'
        '    if(!prepared||stopping||disabled||!saved_msi_valid||!saved_msi_addr||!owner_io.write)return;\n'
        '    static constexpr uint32_t kMsiLo=0x48u,kMsiHi=0x4cu,kMsiData=0x50u,kMsiEn=1u<<8;\n'
        '    static constexpr uint32_t kIntTimerShift=16u,kDstTimerShift=3u;\n'
        '    auto arm_ring=[&](const CeRing &r,bool host_produces,uint32_t vec,uint32_t batch,uint32_t timer_us){\n'
        '        if(!r.entries||!r.r0)return;\n'
        '        owner_io.write(owner_io.owner,r.r0+kMsiLo,(uint32_t)(saved_msi_addr&0xffffffffu));\n'
        '        owner_io.write(owner_io.owner,r.r0+kMsiHi,(uint32_t)((saved_msi_addr>>32)&0xffu)|kMsiEn);\n'
        '        owner_io.write(owner_io.owner,r.r0+kMsiData,vec);\n'
        '        if(host_produces){\n'
        '            owner_io.write(owner_io.owner,r.r0+kSrcRingConsumerInt0,0u);\n'
        '        }else{\n'
        '            const uint32_t timer=timer_us>>kDstTimerShift;\n'
        '            owner_io.write(owner_io.owner,r.r0+kDstRingProducerInt,(timer<<kIntTimerShift)|(batch*r.words));\n'
        '        }\n'
        '    };\n'
        '    for(unsigned i=0;i<kCeHostPipeCount;++i){\n'
        '        const CePipe &p=ce.pipes[i];\n'
        '        if(p.hasSrc)arm_ring(p.src,true,saved_ce_vec,1u,0u);\n'
        '        if(p.hasDst)arm_ring(p.status,false,saved_ce_vec,1u,4096u);\n'
        '    }\n'
        '    if(dp.programmed){\n'
        '        arm_ring(dp.txComp,false,saved_dp_vec,256u,1000u);\n'
        '        arm_ring(dp.reo,false,saved_dp_vec,128u,500u);\n'
        '        arm_ring(dp.reoExc,false,saved_dp_vec,1u,256u);\n'
        '        arm_ring(dp.rel3,false,saved_dp_vec,1u,256u);\n'
        '    }\n'
        '}\n'
        'extern "C" int elden_wifi_station_program_ring_msi(uint64_t msi_addr,uint32_t ce_vector,uint32_t dp_vector){\n'
        '    if(!msi_addr)return -22;\n'
        '    saved_msi_addr=msi_addr;\n'
        '    saved_ce_vec=ce_vector;\n'
        '    saved_dp_vec=dp_vector;\n'
        '    saved_msi_valid=true;\n'
        '    if(!prepared||stopping||disabled||!owner_io.write)return 0;\n'
        '    elden_wifi_station_apply_ring_msi();\n'
        '    return 0;\n'
        '}\n'
    )
    sta_src = rep_once(
        sta_src,
        '    dpProgram(dp,chip);ceProgram(ce,chip);',
        '    dpProgram(dp,chip);ceProgram(ce,chip);\n    if(saved_msi_valid)elden_wifi_station_apply_ring_msi();',
        'Station.cpp re-apply MSI after dpProgram',
    )
    sta_src = rep_once(
        sta_src,
        'extern "C" int elden_wifi_portable_prepare(',
        msi_globals + 'extern "C" int elden_wifi_portable_prepare(',
        'Station.cpp insert MSI helpers before portable_prepare',
    )
    sta_cpp.write_text(sta_src, encoding='utf-8')
    new_sta_o = WORK / 'Station.o'
    run([
        CLANGXX, '--target=arm64-apple-ios17.0',
        '-std=c++17', '-O2', '-ffreestanding', '-nostdinc++', '-fno-builtin',
        '-fno-exceptions', '-fno-rtti', '-fno-stack-protector',
        '-fno-threadsafe-statics', '-mgeneral-regs-only',
        '-I', str(sta_dir / 'portable/station'),
        '-I', str(sta_dir / 'portable/upstream'),
        '-I', str(sta_dir / 'portable/station/upstream'),
        '-c', str(sta_cpp), '-o', str(new_sta_o),
    ], 'compile-Station-h39a', cwd=WORK)
    assert_zero_fp(new_sta_o, 'Station.o')
    assert mod_init_size(new_sta_o) == 0
    assert_sym_parity(
        old_sta_o, new_sta_o, 'Station.o',
        allow_added_def={'_elden_wifi_station_program_ring_msi'},
    )

    # EldenWifiNet17.late.o from MAIN/drivers/EldenWifi/net/Net17Source.py
    net_dir = MAIN / 'drivers/EldenWifi/net'
    spec = importlib.util.spec_from_file_location('net17_src_h39a', net_dir / 'Net17Source.py')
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
            al = str(pathlib.Path(wd) / nm_f)
            nov['roots'].append({'type': 'file', 'name': al, 'external-contents': str(path)})
    nvfs = net_out / 'net17.overlay.json'
    nvfs.write_text(json.dumps(nov), encoding='utf-8')
    ncmd[ncmd.index('-ivfsoverlay') + 1] = str(nvfs)
    ncmd[ncmd.index('-main-file-name') + 1] = 'EldenWifiNet17.cpp'
    raw_n17 = net_out / 'EldenWifiNet17.o'
    ncmd[ncmd.index('-o') + 1] = str(raw_n17)
    ins_n = ncmd.index('-cc1') + 1
    ncmd = ncmd[:ins_n] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ncmd[ins_n:]
    run(ncmd, 'compile-EldenWifiNet17-h39a', cwd=CLEAN_BT_BASE / 'units/working/WcnPowerNative')
    listed = subprocess.check_output([str(LLVM_NM), str(raw_n17)], text=True)
    inits = re.findall(r'\b[ts] (__GLOBAL__sub_I_[^\s]+)$', listed, re.M)
    assert len(inits) == 1, f'Expected 1 initializer, got {inits}'
    new_n17_o = WORK / 'EldenWifiNet17.late.o'
    run([
        LLVM_OBJCOPY,
        '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=' + inits[0],
        '--redefine-sym=' + inits[0] + '=_elden_wifi_net_static_init',
        str(raw_n17), str(new_n17_o),
    ], 'late-EldenWifiNet17-h39a', cwd=WORK)
    assert_zero_fp(new_n17_o, 'EldenWifiNet17.late.o')
    assert mod_init_size(new_n17_o) == 0
    assert_sym_parity(
        old_n17_o, new_n17_o, 'EldenWifiNet17.late.o',
        allow_added_undef={'_absolutetime_to_nanoseconds', '_clock_get_uptime', '_lck_mtx_lock', '_lck_mtx_unlock'},
    )

    shutil.copy2(new_l45_o, pcie_ar_dir / 'PianoNativeL45.o')
    shutil.copy2(new_sta_o, pcie_ar_dir / 'Station.o')
    shutil.copy2(new_n17_o, pcie_ar_dir / 'EldenWifiNet17.late.o')
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
    new_pcie_ar = pcie_ar_dir / 'libEldenPcie.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_pcie_ar, *pcie_members], 'ar-libEldenPcie-h39a', cwd=pcie_ar_dir)
    print(f'[PASS] 1e. libEldenPcie.a rebuilt (PianoNativeL45.o + Station.o + EldenWifiNet17.late.o, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 2. Link native.macho, CI check, Prelink 30/30, Entry prep
    # ------------------------------------------------------------------
    orig_fl = (H38_WORK / 'link.filelist').read_text('utf-8').splitlines()
    new_fl = []
    swapped = {'kern_exec.o': 0, 'arm_vm_init.o': 0, 'start.o': 0}
    for line in orig_fl:
        s = line.strip()
        if not s:
            continue
        nm_p = pathlib.Path(s).name
        if nm_p == 'kern_exec.o':
            new_fl.append(str(ke_obj))
            swapped['kern_exec.o'] += 1
        elif nm_p == 'arm_vm_init.o':
            new_fl.append(str(avm_obj))
            swapped['arm_vm_init.o'] += 1
        elif nm_p == 'start.o':
            new_fl.append(str(start_obj))
            swapped['start.o'] += 1
        else:
            new_fl.append(s)
    assert swapped == {'kern_exec.o': 1, 'arm_vm_init.o': 1, 'start.o': 1}, f'Unexpected swaps: {swapped}'
    fl_p = WORK / 'link.filelist'
    fl_p.write_text('\n'.join(new_fl) + '\n', encoding='utf-8')

    lc = json.loads((H38_WORK / 'link_cmd.json').read_text('utf-8'))
    native_macho = WORK / 'native.macho'
    new_lc = []
    skip_next = False
    ar_swaps = {'libEldenGpu.a': 0, 'libShengUfs.a': 0, 'libEldenPcie.a': 0}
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
        elif a.endswith('/libEldenGpu.a'):
            new_lc.append(('-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else '') + str(new_gpu_ar))
            ar_swaps['libEldenGpu.a'] += 1
        elif a.endswith('/libShengUfs.a'):
            new_lc.append(('-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else '') + str(new_ufs_ar))
            ar_swaps['libShengUfs.a'] += 1
        elif a.endswith('/libEldenPcie.a'):
            new_lc.append(('-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else '') + str(new_pcie_ar))
            ar_swaps['libEldenPcie.a'] += 1
        else:
            new_lc.append(a)
    assert ar_swaps == {'libEldenGpu.a': 1, 'libShengUfs.a': 1, 'libEldenPcie.a': 1}, f'Unexpected ar swaps: {ar_swaps}'
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), encoding='utf-8')
    run(new_lc, 'link-h39a-110g', WORK)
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
    run(pre, 'prelink-h39a-110g', WORK)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] 2b. Prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(MAIN / 'tools/prepare_v91_entry.py'),
         '--kernel', str(k_macho), '--plan', str(k_json),
         '--output', str(entry_dir), '--clang', str(CLANG)], 'entry-h39a-110g', WORK)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # ------------------------------------------------------------------
    # 3. Repack gpuaddon + swap TrustCache + AVB-sign 2 [H39a]-110g images
    # ------------------------------------------------------------------
    h38_prod_img = H38_WIN / 'boot-signed-h38-110g-165hz-full.img'
    h38_bench_img = H38_WIN / 'boot-signed-h38-110g-120hz-pixreg-bench.img'
    h38_raw, decomp_prod, fat_off, fat_prod = extract_fat(h38_prod_img)
    _, _, _, fat_bench = extract_fat(h38_bench_img)
    loader_b = fat_prod.read('EFI/BOOT/BOOTAA64.EFI')
    data_b = fat_prod.read('EFI/UniXNU/Payloads/data.packed')
    adt_b = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.adt')
    shim_b = decomp_prod[:0x1000]
    uefi_b = decomp_prod[0x1000:fat_off]

    def repack_gpuaddon(gpu_b: bytes) -> bytes:
        assert gpu_b[:8] == b'NGPUADD2'
        count, _, _ = struct.unpack_from('<IIQ', gpu_b, 8)
        off = 24
        entries = []
        rep_bin = rep_cr = rep_lan = False
        for _ in range(count):
            pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off)
            off += 24
            rel = gpu_b[off:off + pl - 1].decode('utf-8')
            off += (pl + 7) & ~7
            packed = gpu_b[off:off + ps]
            off += (ps + 7) & ~7
            if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
                packed = zlib.compress(metal_bytes, 9)
                rs = len(metal_bytes)
                rep_bin = True
            elif rel == 'addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources':
                packed = zlib.compress(metal_cr_bytes, 9)
                rs = len(metal_cr_bytes)
                rep_cr = True
            elif rel == 'bin/elden-laninstalld':
                packed = zlib.compress(lan_bytes, 9)
                rs = len(lan_bytes)
                rep_lan = True
            entries.append((rel, mode, rs, packed))
        assert off == len(gpu_b) and rep_bin and rep_cr and rep_lan
        body = bytearray()
        for rel, mode, rs, packed in entries:
            enc = rel.encode('utf-8') + b'\0'
            body += struct.pack('<IIQQ', len(enc), mode, rs, len(packed))
            body += enc + bytes(-len(enc) % 8)
            body += packed + bytes(-len(packed) % 8)
        return b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + bytes(body)

    def swap_tc(tc_b: bytes) -> bytes:
        assert tc_b.count(OLD_METAL_CDHASH) == 1
        assert tc_b.count(OLD_LAN_CDHASH) == 1
        out_tc = tc_b.replace(OLD_METAL_CDHASH, EXPECTED_METAL_CDHASH, 1)
        out_tc = out_tc.replace(OLD_LAN_CDHASH, EXPECTED_LAN_CDHASH, 1)
        assert out_tc.count(EXPECTED_METAL_CDHASH) == 1 and OLD_METAL_CDHASH not in out_tc
        assert out_tc.count(EXPECTED_LAN_CDHASH) == 1 and OLD_LAN_CDHASH not in out_tc
        return out_tc

    gpu_prod = repack_gpuaddon(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    tc_prod = swap_tc(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'))
    gpu_bench = repack_gpuaddon(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    tc_bench = swap_tc(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'))

    base_toml = fat_prod.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    base_tpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', base_toml)
    # Post-Red-Team P1 fix: strip amfi_get_out_of_my_way(=1) from secondary menu entries (e.g. basic-off) too.
    base_tpl = re.sub(r'\s*amfi_get_out_of_my_way(?:=[^\s"]*)?', '', base_tpl)
    base_tpl = re.sub(
        r'title = "[^"]+"',
        'title = "UniXNU Stage7 H39a-110g (Goal 16 Sprint 16A: XR10/UFS/WiFi/R3b/48pg/Slim)"',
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

    def make_img(name: str, new_args: str, tc_blob: bytes, gpu_blob: bytes, max_args: int, is_daily: bool) -> dict:
        expanded_args = new_args.replace('@SESSION@', '0' * 16)
        args_len = len(expanded_args.encode('utf-8'))
        assert args_len <= max_args, f'{name}: boot-args {args_len} B > max {max_args} B!'
        toks = set(expanded_args.split())
        assert 'amfi_get_out_of_my_way' not in toks
        assert 'elden-ufs-adapt-spin=1' not in toks
        assert 'elden-smmu-huge=1' not in toks
        assert 'elden-cs-skip=1' not in toks
        assert 'elden-audio=0' in toks and 'efcc=0' in toks and 'efcc=1' not in toks
        assert 'elden-dpu-panel-off=0' in toks
        assert 'elden-dt2w-fix=1' in toks and 'elden-bt-le-fix=1' in toks
        assert 'elden-model=ipad13,4' in toks and 'elden-stage-manager=1' in toks
        if is_daily:
            assert 'elden-screen-class=14' in toks
            assert 'elden-thermal-profile=' not in expanded_args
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
        hdr = bytearray(h38_raw[:4096])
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

        # Real FAT16 CI gate verification!
        run([
            sys.executable, str(MAIN / 'tools/ci_kernel_check.py'),
            '--macho', str(native_macho),
            '--expect-mod-init', '824',
            '--boot-img', str(out_p),
            '--max-boot-args', str(max_args),
            '--llvm-objdump', str(LLVM_OBJDUMP),
        ], f'ci-check-{name}', WORK)

        print(f'[PASS] 3. {name} session={sess} sha256={chk.sha256} args={args_len}B (max={max_args}B) fat_free={free_b/1048576:.2f}MiB AVB=OK CI_FAT16=PASS', flush=True)
        return {
            'file': name, 'session': sess, 'sha256': chk.sha256,
            'args_len': args_len, 'args_headroom_1023': 1023 - args_len,
            'args': new_args.replace('@SESSION@', sess),
            'fat_free_bytes': free_b, 'avb_rollback_index': 1738713600,
        }

    h38_manifest = json.loads((H38_WIN / 'manifest-h38-110g.json').read_text('utf-8'))
    args_ci_raw = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', h38_manifest['images'][0]['args'])
    args_165_raw = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', h38_manifest['images'][1]['args'])
    args_ci = slim_boot_args(args_ci_raw)
    args_165 = slim_boot_args(args_165_raw)

    manifest = {
        'wave': 'H39a-110g',
        'hardware_qualified': False,
        'kernel_base': 'v15.0-goal15-closed (c401bf8) + Goal 16 Sprint 16A deltas',
        'rebuilt_objects': [
            'kern_exec.o (job 584, EldenWatchdogPolicy.inc: atomic writes + fsync + svcs=%u)',
            'arm_vm_init.o (job 293, BOOTSTRAP_TABLE_SIZE 36 -> 48 pages)',
            'start.o (job 304, BOOTSTRAP_TABLE_BYTES 147456 -> 196608, verified 3x #0x30)',
            'EldenGpuRuntime.o (libEldenGpu.a, R3b soft-rearm < 85C + pause/resume + earlyWake thermalCap)',
            'NativeAdrenoPublish.o (libEldenGpu.a, post-retireCompleted state re-checks)',
            'EldenPersistentData_Command.o (libShengUfs.a, FUA=0 phase=3 cached write + end_cached)',
            'ShengUfs.o (libShengUfs.a, windowLock guards + freeze-before-drain halt + EldenDataStore/Gate)',
            'PianoNativeL45.o (libEldenPcie.a, real msi_data & 0xffffu)',
            'Station.o (libEldenPcie.a, H36D Station + saved_msi_* re-applied after dpProgram + kSrcRingConsumerInt0=0u)',
            'EldenWifiNet17.late.o (libEldenPcie.a, net_now_us + gLock + MTU 1600 clamp)',
        ],
        'source_fixed_not_linked': [
            'drivers/EldenWifi/UmacRegisterAccess.inc (not linked into active libEldenPcie.a)',
        ],
        'metal_bundle': 'elden-g16a-xr10 @ bce974f (atop b23dc6d / c123+SCCP+XR10 *Poster allowlist excl PosterBoard)',
        'metal_cdhash': EXPECTED_METAL_CDHASH.hex(),
        'metal_sha256': EXPECTED_METAL_SHA,
        'laninstalld_cdhash': EXPECTED_LAN_CDHASH.hex(),
        'laninstalld_sha256': EXPECTED_LAN_SHA,
        'mod_init_bytes': mi,
        'thermal_default': 'profile=0 (85.0C passive / 102.0C clamp / 45.0C battery)',
        'perf_limiting_defaults': [
            'elden-thermal-profile=0 (85.0C passive ceiling)',
            'kDefaultFloor=3 (CPU governor floor)',
            'elden-prime-first=0',
            'elden-sc-turbo=0',
        ],
        'pending_opt_in_gates': PENDING_OPT_IN_GATES,
        'images': [
            make_img('boot-signed-h39a-110g-120hz-pixreg-bench.img', args_ci, tc_bench, gpu_bench, max_args=800, is_daily=False),
            make_img('boot-signed-h39a-110g-165hz-full.img', args_165, tc_prod, gpu_prod, max_args=729, is_daily=True),
        ],
    }
    mp = OUT_WIN / 'manifest-h39a-110g.json'
    mp.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'pending_opt_in_gates: {PENDING_OPT_IN_GATES}', flush=True)
    print(f'[ALL PASS] [H39a]-110g manifest written to {mp}', flush=True)


if __name__ == '__main__':
    main()
