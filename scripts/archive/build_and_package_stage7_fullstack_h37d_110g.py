#!/usr/bin/env python3
"""Offline build, link, Prelink 30/30, CI check, and AVB-sign [H37b]-110g (Goal 14.2 Unified Base + 85C default + Track C).

Unifies:
  - Goal 14.1 Extreme [H36d]-110g surviving archives & XNU overrides (read-only)
  - Reconstructed 8 -force_load archives + 55 XNU objects (from /root/elden-r86-work/reconstruct-h37-deps/)
  - UBSan-free +lse +crc base XNU objects (from /root/elden-r86-work/gb6-p5-xnu-noubsan-lse/)
  - Wave 14.2-Pre + HW-2 modules: NativeLegacyDisplay.late.o (cleanPoC + r49-r51),
    EldenNvtRuntime.o (elden-touch-latch), CpuPerfSurvey.o (MemlatPolicy.h + DRV-2 DDR + dwellArg=60u),
    libArmCpu.a (kModeCore + EldenDbgSyncGuard.h), libEldenWave142Hw2Guards.a (7 pure-scalar guards)
  - metal_gb6w27 (read-only copy from edl_work/stage7-fullstack-h35-gb6-sprint/metal_gb6w27;
    verified W51-S37c + W51S37C-ROT tokens, SHA256=16b228a9..., CDHash=2f88694e...)

100% OFFLINE: ZERO flashing, ZERO ADB/Fastboot/COM13/EDL, ZERO writes to h36d/h35*/gb6-sprint.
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
H36D_WIN = EDL_WORK / 'stage7-fullstack-h36d-110g'
OUT_WIN = EDL_WORK / 'stage7-fullstack-h37d-110g'
METAL_GB6W27_DIR = EDL_WORK / 'stage7-fullstack-h35-gb6-sprint/metal_gb6w27'

H36D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
RECON = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
NOUBSAN_LSE = pathlib.Path('/root/elden-r86-work/gb6-p5-xnu-noubsan-lse')
WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37d-110g')
MOTION_BASE = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/native')
PRELINK_TOOL = pathlib.Path('/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool')
ORIG_KC = pathlib.Path('/root/elden-r86-inputs/kernelcache.decompressed')
STAGE6 = pathlib.Path('/root/elden-r86-work/stage6-r2/kernel')
INPUTS = pathlib.Path('/root/elden-r86-inputs')
CLEAN_BT_BASE = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2')

LLVM_BIN = pathlib.Path('/root/llvm-20/bin')
CLANG = LLVM_BIN / 'clang'
LLVM_AR = LLVM_BIN / 'llvm-ar'
LLVM_RANLIB = LLVM_BIN / 'llvm-ranlib'
LLVM_NM = LLVM_BIN / 'llvm-nm'
LLVM_OBJCOPY = LLVM_BIN / 'llvm-objcopy'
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

EXPECTED_W27_SHA = '16b228a9c06e3afb17dd55f9f653d0371c3d540e2d9271720ff3cd216100fbc7'
EXPECTED_W27_CDHASH = bytes.fromhex('2f88694e88a54ba30dd282834d31505459c19aff')
OLD_METAL_CDHASH = bytes.fromhex('d7d193a2ff872031efe008cce57a42f23a7df579')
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
                attr, cl, sz = ents[part.upper()]
                if idx == len(parts) - 1:
                    return self._chain(cl, sz)
                # read dir chain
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


def patch_vfs_overlay(ov: dict, repl_by_basename: dict[str, str]):
    for r in ov.get('roots', []):
        bn = pathlib.Path(r.get('name', '')).name
        if bn in repl_by_basename:
            r['external-contents'] = repl_by_basename[bn]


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


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 0. Verify read-only metal_gb6w27 bundle
    # ------------------------------------------------------------------
    w27_bundle = METAL_GB6W27_DIR / 'NativeAdrenoMetalV2_gb6w27.bundle'
    w27_bin_p = w27_bundle / 'NativeAdrenoMetalV2'
    w27_cr_p = w27_bundle / '_CodeSignature/CodeResources'
    w27_bytes = w27_bin_p.read_bytes()
    w27_cr_bytes = w27_cr_p.read_bytes()
    assert hashlib.sha256(w27_bytes).hexdigest() == EXPECTED_W27_SHA, 'metal_gb6w27 SHA256 mismatch'
    assert b'W51-S37c' in w27_bytes and b'W51S37C-ROT' in w27_bytes, 'metal_gb6w27 missing W51-S37c/W51S37C-ROT tokens'
    metal_copy_dir = OUT_WIN / 'metal/NativeAdrenoMetalV2_gb6w27.bundle'
    if (OUT_WIN / 'metal').exists():
        shutil.rmtree(OUT_WIN / 'metal')
    shutil.copytree(w27_bundle, metal_copy_dir)
    print(f'[PASS] 0. metal_gb6w27 verified read-only (sha256={EXPECTED_W27_SHA[:16]}..., W51-S37c + W51S37C-ROT present)', flush=True)

    ncap = json.loads((MOTION_BASE / 'capture.json').read_text('utf-8'))
    nres = json.loads((MOTION_BASE / 'build/results.json').read_text('utf-8'))
    resource_dir = subprocess.check_output([str(CLANG), '-print-resource-dir'], text=True).strip()
    fs_inc = '/root/elden-r86-work/clean-bt-kernel-linux2/dependencies/xnu/EXTERNAL_HEADERS'
    if not pathlib.Path(fs_inc).exists():
        fs_inc = '/root/xnu-tree/EXTERNAL_HEADERS'

    # ------------------------------------------------------------------
    # 1a. NativeLegacyDisplay.late.o (Wave 14.2-HW-2 cleanPoC + r49-r51)
    # ------------------------------------------------------------------
    disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))
    disp_src = (MAIN / 'profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp').read_text('utf-8')
    assert 'elden_iomfb_black_letterbox_ok' in disp_src and 'cleanPoC' in disp_src
    disp_cpp = WORK / 'NativeLegacyDisplay.cpp'
    disp_cpp.write_text(disp_src, encoding='utf-8')
    dcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
    dov_idx = dcmd.index('-ivfsoverlay') + 1
    dov = json.loads(pathlib.Path(dcmd[dov_idx]).read_text('utf-8'))
    dov['fallthrough'] = True
    patch_vfs_overlay(dov, {
        'NativeLegacyDisplay.cpp': str(disp_cpp),
        'OriginalLegacyFramebufferABI.h': str(MAIN / 'profiles/v91/native-build/extra/c03770f68027/OriginalLegacyFramebufferABI.h'),
        'EldenDpuSmmu.h': str(MAIN / 'profiles/v104-display-cache/sources/EldenDpuSmmu.h'),
        'EldenDpuDirectScanout.h': str(MAIN / 'profiles/v104-display-cache/sources/EldenDpuDirectScanout.h'),
        'NativeLatchSchedule.h': str(MAIN / 'profiles/v104-display-cache/sources/NativeLatchSchedule.h'),
    })
    dov_p = WORK / 'disp-h37.overlay.json'
    dov_p.write_text(json.dumps(dov), encoding='utf-8')
    dcmd[dov_idx] = str(dov_p)
    raw_disp = WORK / 'NativeLegacyDisplay.raw.o'
    dcmd[dcmd.index('-o') + 1] = str(raw_disp)
    for i in range(len(dcmd) - 1, -1, -1):
        if dcmd[i].endswith('/NativeLegacyDisplay.cpp'):
            dcmd[i] = str(disp_cpp)
            break
    ins_d = dcmd.index('-cc1') + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'profiles/v91/native-build/extra/c03770f68027'),
        '-I', str(MAIN / 'profiles/v104-display-cache/sources'),
        '-I', str(MAIN / 'profiles/v95-fbwc-pairs/sources'),
        '-I', str(MAIN / 'drivers/EldenDisplay'),
        '-I', str(MAIN / 'drivers/EldenFramebuffer'),
        '-I', str(MAIN / 'drivers/EldenGpu'),
        '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/units-failed-mdarwin2/working/EldenDisplayGlue',
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
    ] + dcmd[ins_d:]
    ins_do = dcmd.index('-o')
    dcmd = dcmd[:ins_do] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + dcmd[ins_do:]
    run(dcmd, 'disp-compile-h37', WORK)
    assert_zero_fp(raw_disp, 'NativeLegacyDisplay.raw.o')
    late_disp = WORK / 'NativeLegacyDisplay.late.o'
    run([LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp', raw_disp, late_disp], 'disp-late-h37', WORK)
    assert mod_init_size(late_disp) == 0
    assert b'elden-dpu-flip-guard' in late_disp.read_bytes(), 'Track C G2-DPU-04 elden-dpu-flip-guard missing!'
    print(f'[PASS] 1a. NativeLegacyDisplay.late.o ({late_disp.stat().st_size} B, cleanPoC + r49-r51, 0 FP/SIMD)', flush=True)

    # ------------------------------------------------------------------
    # 1b. EldenNvtRuntime.o (apply Wave 14.2-HW-2 elden-touch-latch onto h36d derived Runtime.cpp)
    # ------------------------------------------------------------------
    rt_txt = (H36D_WORK / 'EldenTouchRuntime.cpp').read_text('utf-8')
    if 'EldenTouchLatch.h' not in rt_txt:
        rt_txt = rt_txt.replace(
            '#include "RunControl.h"\n',
            '#include "RunControl.h"\n#include "EldenTouchLatch.h"\n', 1
        )
        rt_txt = rt_txt.replace(
            'unsigned touch_backoff=1,dt2w_mode=0,dt2w_fix=0;',
            'unsigned touch_backoff=1,dt2w_mode=0,dt2w_fix=0,touch_latch_opt=0;', 1
        )
        rt_txt = rt_txt.replace(
            'PE_parse_boot_argn("elden-dt2w-fix",&dt2w_fix,sizeof(dt2w_fix));',
            'PE_parse_boot_argn("elden-dt2w-fix",&dt2w_fix,sizeof(dt2w_fix));\n'
            '    PE_parse_boot_argn("elden-touch-latch",&touch_latch_opt,sizeof(touch_latch_opt));', 1
        )
        rt_txt = rt_txt.replace(
            'if(dt2w_fix>2u)dt2w_fix=0u;',
            'if(dt2w_fix>2u)dt2w_fix=0u;\n'
            '    EldenTouchLatchState tl_state={};\n'
            '    const EldenTouchLatchIo tl_io={\n'
            '        c,\n'
            '        [](void *ctx,uint32_t off)->uint32_t{return static_cast<Context*>(ctx)->region[EldenTouchIrq].read(off);},\n'
            '        [](void *ctx,uint32_t off,uint32_t val){static_cast<Context*>(ctx)->region[EldenTouchIrq].write(off,val);}\n'
            '    };\n'
            '    if(touch_latch_opt==1u){\n'
            '        bool armed=elden_touch_latch_arm(&tl_state,&tl_io);\n'
            '        log("\\nELDEN_TOUCH latch-opt=1 gpio=162 cfg=0x18 armed=%u refused=%u\\n",armed?1u:0u,tl_state.latch_refused);\n'
            '    }', 1
        )
        rt_txt = rt_txt.replace(
            'uint32_t irq=c->region[EldenTouchIrq].read(4)&1u;',
            'if(tl_state.armed){(void)elden_touch_latch_note_read(&tl_state,&tl_io,frame.count>0||pen_active);}\n'
            '            uint32_t irq=tl_state.armed?(elden_touch_latch_take_edge(&tl_state,&tl_io)?0u:1u):(c->region[EldenTouchIrq].read(4)&1u);', 1
        )
        rt_txt = rt_txt.replace(
            'release_contacts(c);\n                panel_sleep_paused=true;',
            'elden_touch_latch_restore(&tl_state,&tl_io);\n                release_contacts(c);\n                panel_sleep_paused=true;', 1
        )
        rt_txt = rt_txt.replace(
            'if(prc){\n                log("\\nELDEN_TOUCH panel-sleep restore-warn=%d\\n",prc);\n            }',
            'if(prc){\n                log("\\nELDEN_TOUCH panel-sleep restore-warn=%d\\n",prc);\n            }\n            if(touch_latch_opt==1u)(void)elden_touch_latch_arm(&tl_state,&tl_io);', 1
        )
    rt_cpp = WORK / 'EldenTouchRuntime.cpp'
    rt_cpp.write_text(rt_txt, encoding='utf-8')
    hid_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeHidInput.cpp'))
    rt_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
    rti = rt_cmd.index('-ivfsoverlay') + 1
    rtov = json.loads(pathlib.Path(rt_cmd[rti]).read_text('utf-8'))
    rtov['fallthrough'] = True
    patch_vfs_overlay(rtov, {'NativeHidInput.cpp': str(rt_cpp)})
    rtov_p = WORK / 'EldenNvtRuntime.overlay.json'
    rtov_p.write_text(json.dumps(rtov), encoding='utf-8')
    rt_cmd[rti] = str(rtov_p)
    for i in range(len(rt_cmd) - 1, -1, -1):
        if rt_cmd[i].endswith('/NativeHidInput.cpp'):
            rt_cmd[i] = str(rt_cpp)
            break
    raw_rt = WORK / 'EldenNvtRuntime.raw.o'
    new_rt_obj = WORK / 'EldenNvtRuntime.o'
    rt_cmd[rt_cmd.index('-o') + 1] = str(raw_rt)
    ins_rt = rt_cmd.index('-cc1') + 1
    rt_cmd = rt_cmd[:ins_rt] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenPen'),
        '-I', str(MAIN / 'drivers/EldenNvt36536'),
        '-I', str(MAIN / 'drivers/EldenSmmu'),
        '-I', str(MAIN / 'drivers/EldenWake'),
        '-I', str(MAIN / 'profiles/v91/reconstruction/cores/QcomGeniSpi'),
        '-I', str(MAIN / 'package'),
        '-I', str(MAIN / 'soc/sm8750/include'),
        '-I', str(CLEAN_BT_BASE / 'nvt'),
    ] + rt_cmd[ins_rt:]
    ins_rto = rt_cmd.index('-o')
    rt_cmd = rt_cmd[:ins_rto] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + rt_cmd[ins_rto:]
    def job_cwd(j_idx: int) -> pathlib.Path:
        jd = ncap['jobs'][j_idx]['directory']
        old_root = ncap['jobs'][j_idx]['file'].split('/research/', 1)[0]
        p = pathlib.Path(re.sub(re.escape(old_root) + r'/(research/)?', lambda m: str(MOTION_BASE / 'build/project') + ('/records/' if m[1] else '/'), jd))
        return p if p.is_dir() else WORK

    run(rt_cmd, 'nvt-runtime-compile-h37', cwd=job_cwd(hid_idx))
    if mod_init_size(raw_rt):
        run([LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func', raw_rt, new_rt_obj], 'nvt-runtime-strip-h37', WORK)
    else:
        shutil.copy2(raw_rt, new_rt_obj)
    assert mod_init_size(new_rt_obj) == 0
    assert_zero_fp(new_rt_obj, 'EldenNvtRuntime.o')
    assert b'elden-touch-latch' in new_rt_obj.read_bytes(), 'elden-touch-latch missing in EldenNvtRuntime.o'
    print(f'[PASS] 1b. EldenNvtRuntime.o ({new_rt_obj.stat().st_size} B, elden-touch-latch, 0 FP/SIMD)', flush=True)

    disp_ar = WORK / 'libNativeLegacyDisplay.late.a'
    shutil.copy2(H36D_WORK / 'libNativeLegacyDisplay.late.a', disp_ar)
    run([LLVM_AR, 'r', disp_ar, late_disp, new_rt_obj], 'disp-ar-h37', WORK)
    run([LLVM_RANLIB, disp_ar], 'disp-ranlib-h37', WORK)

    # ------------------------------------------------------------------
    # 1c. CpuPerfSurvey.o (Wave 14.2-Pre MemlatPolicy.h + DRV-2 DDR + dwellArg=60u)
    # ------------------------------------------------------------------
    cpupower_dir = WORK / 'cpupower'
    shutil.copytree(H36D_WORK / 'cpupower', cpupower_dir)
    shutil.copy2(MAIN / 'drivers/EldenCpuPower/GovernorControl.h', cpupower_dir / 'GovernorControl.h')
    shutil.copy2(MAIN / 'drivers/EldenCpuPower/MemlatPolicy.h', cpupower_dir / 'MemlatPolicy.h')
    cps_cpp = cpupower_dir / 'CpuPerfSurvey.cpp'
    cps_txt = cps_cpp.read_text('utf-8')
    gov_start = cps_txt.index('/* SPDX-License-Identifier: BSD-2-Clause-Patent */\n/* Continuous 8-core SM8750P SCMI load-aware DVFS governor')
    gov_end = cps_txt.index('\nstatic void worker(void *,wait_result_t){', gov_start)
    new_gov_inc = (MAIN / 'drivers/EldenCpuPower/RuntimeFull8Core.inc').read_text('utf-8')
    assert 'unsigned tprofArg = 0u;' in new_gov_inc, 'Expected restored 85C default tprofArg = 0u!'
    cps_txt = cps_txt[:gov_start] + new_gov_inc + '\n' + cps_txt[gov_end:]
    cps_cpp.write_text(cps_txt, encoding='utf-8')

    cps_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/CpuPerfSurvey.cpp'))
    cps_cmd = strip_ubsan_and_fp(list(nres[str(cps_idx)]['command']))
    cvi = cps_cmd.index('-ivfsoverlay') + 1
    cov = json.loads(pathlib.Path(cps_cmd[cvi]).read_text('utf-8'))
    cov['fallthrough'] = True
    patch_vfs_overlay(cov, {p.name: str(p) for p in cpupower_dir.iterdir() if p.is_file() and p.suffix in ('.cpp', '.h')})
    cov_p = WORK / 'CpuPerfSurvey.h37.overlay.json'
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
    run(cps_cmd, 'cpupower-survey-compile-h37', cwd=job_cwd(cps_idx))
    assert mod_init_size(new_cps_obj) == 0
    assert_zero_fp(new_cps_obj, 'CpuPerfSurvey.o')
    cps_nm = subprocess.check_output([str(LLVM_NM), str(new_cps_obj)], text=True)
    for ts in ('U _elden_thermal_now', 'U _elden_thermal_info', 'U _elden_thermal_seq', 'U _elden_tsens_sample'):
        assert ts in cps_nm, f'CpuPerfSurvey.o missing {ts}'
    cps_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', '-r', str(new_cps_obj)], text=True)
    bad_calls = [ln.strip() for ln in cps_dis.splitlines() if re.search(r'\b(bl|b)\b.*_elden_thermal_(now|info|seq)', ln)]
    assert not bad_calls, f'CpuPerfSurvey.o branches into thermal data symbol: {bad_calls[:5]}'
    assert b'ELDEN_CPU_GOV mode=4' in new_cps_obj.read_bytes()
    print(f'[PASS] 1c. CpuPerfSurvey.o ({new_cps_obj.stat().st_size} B, 85/102/45C default, 0 thermal-data branch, 0 FP/SIMD)', flush=True)

    pmic_ar = WORK / 'libEldenPmicClient.a'
    shutil.copy2(H36D_WORK / 'pmic_ar/libEldenPmicClient.a', pmic_ar)
    run([LLVM_AR, 'r', pmic_ar, new_cps_obj], 'pmic-ar-h37', WORK)
    run([LLVM_RANLIB, pmic_ar], 'pmic-ranlib-h37', WORK)

    # ------------------------------------------------------------------
    # 1d. libEldenWave142Hw2Guards.a (7 pure-scalar C guard modules)
    # ------------------------------------------------------------------
    hw2_dir = WORK / 'wave142hw2_ar'
    hw2_dir.mkdir()
    hw2_srcs = [
        MAIN / 'drivers/EldenBluetooth/EldenBtR159Guard.c',
        MAIN / 'drivers/EldenFramebuffer/EldenDpLinkPolicy.c',
        MAIN / 'drivers/EldenGpu/EldenNativeOnce.c',
        MAIN / 'drivers/EldenMic/Wcd9395MicCapture.c',
        MAIN / 'drivers/EldenNvt36536/EldenTouchLatch.c',
        MAIN / 'drivers/EldenUfsIdle/EldenUfsAh8Screen.c',
        MAIN / 'drivers/EldenWifi/EldenWifiR159Keepalive.c',
        MAIN / 'drivers/EldenAudio/AudioPcm.c',
        MAIN / 'drivers/EldenAudio/AudioGpr.c',
        MAIN / 'drivers/EldenAudio/AudioReachTopology.c',
        MAIN / 'drivers/EldenAudio/AudioGlinkProbe.c',
    ]
    hw2_objs = []
    for src in hw2_srcs:
        o = hw2_dir / (src.stem + '.o')
        run([
            CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
            '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
            '-Xclang', '-target-feature', '-Xclang', '-neon',
            '-Xclang', '-target-feature', '-Xclang', '-fp-armv8',
            '-nostdinc', '-isystem', pathlib.Path(resource_dir) / 'include', '-isystem', fs_inc,
            '-I', src.parent, '-Wall', '-Wextra', '-Werror', '-c', src, '-o', o,
        ], f'hw2-{src.stem}', WORK)
        assert_zero_fp(o, src.name)
        assert mod_init_size(o) == 0
        hw2_objs.append(o.name)
    hw2_ar = hw2_dir / 'libEldenWave142Hw2Guards.a'
    # Include EldenAudioDevice.o (mod_init stripped; provides _elden_audio_boot_init, locked elden-audio=0)
    # and native_data_persist_cached_writes counter (referenced by libShengUfs.a).
    aud_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeHidInput.cpp'))
    aud_cmd = strip_ubsan_and_fp(list(nres[str(aud_idx)]['command']))
    aud_ov_i = aud_cmd.index('-ivfsoverlay') + 1
    aud_ov = json.loads(pathlib.Path(aud_cmd[aud_ov_i]).read_text('utf-8'))
    aud_ov['fallthrough'] = True
    aud_ov_p = hw2_dir / 'EldenAudioDevice.overlay.json'
    aud_ov_p.write_text(json.dumps(aud_ov), encoding='utf-8')
    aud_cmd[aud_ov_i] = str(aud_ov_p)
    aud_src = MAIN / 'drivers/EldenAudio/EldenAudioDevice.cpp'
    for i in range(len(aud_cmd) - 1, -1, -1):
        if aud_cmd[i].endswith('/NativeHidInput.cpp'):
            aud_cmd[i] = str(aud_src)
            break
    aud_raw = hw2_dir / 'EldenAudioDevice.raw.o'
    aud_o = hw2_dir / 'EldenAudioDevice.o'
    aud_cmd[aud_cmd.index('-o') + 1] = str(aud_raw)
    ins_a = aud_cmd.index('-cc1') + 1
    aud_cmd = aud_cmd[:ins_a] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenAudio'),
        '-I', str(MAIN / 'drivers/EldenSmmu'),
        '-I', str(MAIN / 'drivers/EldenSmmu/upstream'),
    ] + aud_cmd[ins_a:]
    ins_ao = aud_cmd.index('-o')
    aud_cmd = aud_cmd[:ins_ao] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + aud_cmd[ins_ao:]
    run(aud_cmd, 'hw2-EldenAudioDevice', cwd=job_cwd(aud_idx))
    assert_zero_fp(aud_raw, 'EldenAudioDevice.cpp')
    run([LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func', aud_raw, aud_o], 'hw2-EldenAudioDevice-strip', WORK)
    assert mod_init_size(aud_o) == 0
    hw2_objs.append(aud_o.name)

    pers_c = hw2_dir / 'persist_cached_writes.c'
    pers_c.write_text('#include <stdint.h>\nuint64_t native_data_persist_cached_writes = 0;\n', encoding='utf-8')
    pers_o = hw2_dir / 'persist_cached_writes.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        '-Xclang', '-target-feature', '-Xclang', '-neon',
        '-Xclang', '-target-feature', '-Xclang', '-fp-armv8',
        '-nostdinc', '-isystem', pathlib.Path(resource_dir) / 'include', '-isystem', fs_inc,
        '-c', pers_c, '-o', pers_o,
    ], 'hw2-persist-cached-writes', WORK)
    hw2_objs.append(pers_o.name)

    run([LLVM_AR, '--format=darwin', 'rcs', hw2_ar, *hw2_objs], 'hw2-ar', cwd=hw2_dir)
    print(f'[PASS] 1d. libEldenWave142Hw2Guards.a ({len(hw2_objs)} objs incl EldenAudioDevice + persist counter, 0 FP/SIMD, mod_init=0)', flush=True)


    # ------------------------------------------------------------------
    # 1e. Optional surgical splice: Track C G2-DPU-01 NativeAdrenoUserClient.o
    # ------------------------------------------------------------------
    gpu_ar = WORK / 'gpu_ar' / 'libEldenGpu.a'
    gpu_ar.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(H36D_WORK / 'gpu_ar/libEldenGpu.a', gpu_ar)
    uc_status = 'kept_h36d (not attempted)'
    try:
        gb6_dir = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci')
        a740 = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research/Adreno740-a830')
        spec = importlib.util.spec_from_file_location('elden_gpu_abi', str(MAIN / 'drivers/EldenGpu/AbiParitySource.py'))
        abi_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(abi_mod)
        hdr_dir = WORK / 'gpu_hdrs'
        shutil.copytree(gb6_dir / 'gpu_hdrs', hdr_dir)
        (hdr_dir / 'NativeAdrenoABI.h').write_bytes(
            abi_mod.derive('NativeAdrenoABI.h', (a740 / 'NativeAdrenoABI.h').read_bytes().replace(b'\r\n', b'\n'))
        )
        uc_cpp_bytes = abi_mod.derive(
            'NativeAdrenoUserClient.cpp',
            (a740 / 'NativeAdrenoUserClient.cpp').read_bytes().replace(b'\r\n', b'\n'),
        )
        assert b'elden-dpu-ubwc' in uc_cpp_bytes and b'NativeAdrenoParamsDpuUbwcModeShift' in uc_cpp_bytes
        uc_cpp = hdr_dir / 'NativeAdrenoUserClient.cpp'
        uc_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + uc_cpp_bytes)
        old_uc = WORK / 'old_NativeAdrenoUserClient.o'
        run([LLVM_AR, 'x', gpu_ar, 'NativeAdrenoUserClient.o'], 'uc-extract-old', WORK)
        (WORK / 'NativeAdrenoUserClient.o').rename(old_uc)
        ov = json.loads((gb6_dir / 'gpu-runtime-compile-h33.overlay.json').read_text('utf-8'))
        for r in ov['roots']:
            if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
                r['external-contents'] = str(uc_cpp)
        ov_p = WORK / 'gpu-uc-h37b.overlay.json'
        ov_p.write_text(json.dumps(ov), encoding='utf-8')
        uc_cmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
        uc_cmd[uc_cmd.index('-ivfsoverlay') + 1] = str(ov_p)
        new_uc = WORK / 'NativeAdrenoUserClient.o'
        uc_cmd[uc_cmd.index('-o') + 1] = str(new_uc)
        for i, a in enumerate(uc_cmd):
            if a.endswith('.cpp'):
                uc_cmd[i] = str(uc_cpp)
                break
        uc_cmd = [a for a in uc_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
        ins_u = uc_cmd.index('-cc1') + 1
        research = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research')
        uc_cmd = uc_cmd[:ins_u] + [
            '-I', str(hdr_dir),
            '-I', str(MAIN / 'drivers/EldenGpu'),
            '-I', str(MAIN / 'drivers/EldenGpu/upstream'),
            '-I', str(a740),
            '-I', str(research / 'ArmSmmu4K-night'),
            '-I', str(research / 'AdrenoPM4-night'),
            '-I', str(research / 'AdrenoFirmware-a830'),
            '-I', str(research / 'GopFramebuffer-official'),
            '-I', str(research / 'UniXNU-sm8750-common-pagani/kits/Sm8750Platform'),
            '-I', str(MAIN / 'soc/sm8750/include'),
            '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
            '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/bsd',
            '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
            '-idirafter', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/libkern',
            '-idirafter', '/root/xnu-tree/bsd',
            '-idirafter', '/root/xnu-tree/iokit',
            '-idirafter', '/root/xnu-tree/libkern',
            '-target-feature', '-neon', '-target-feature', '-fp-armv8',
        ] + uc_cmd[ins_u:]
        uc_cwd = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue')
        run(uc_cmd, 'uc-compile-h37b', uc_cwd if uc_cwd.is_dir() else WORK)
        assert_zero_fp(new_uc, 'NativeAdrenoUserClient.o')
        assert mod_init_size(new_uc) == mod_init_size(old_uc)
        assert b'elden-dpu-ubwc' in new_uc.read_bytes()
        def _nm_set(obj, flags):
            out = subprocess.check_output([str(LLVM_NM), *flags, str(obj)], text=True)
            return {ln.strip().split()[-1] for ln in out.splitlines() if ln.strip()}
        u_old, u_new = _nm_set(old_uc, ['-u']), _nm_set(new_uc, ['-u'])
        d_old, d_new = _nm_set(old_uc, ['-g', '--defined-only']), _nm_set(new_uc, ['-g', '--defined-only'])
        assert u_old == u_new, f'undef diff: -{sorted(u_old-u_new)} +{sorted(u_new-u_old)}'
        assert d_old == d_new, f'def diff: -{sorted(d_old-d_new)} +{sorted(d_new-d_old)}'
        run([LLVM_AR, 'r', gpu_ar, new_uc], 'gpu-ar-h37b', WORK)
        run([LLVM_RANLIB, gpu_ar], 'gpu-ranlib-h37b', WORK)
        uc_status = f'spliced_trackc_g2_dpu_01 ({old_uc.stat().st_size}->{new_uc.stat().st_size} B, exact sym parity, 0 FP/SIMD)'
        print(f'[PASS] 1e. NativeAdrenoUserClient.o {uc_status}', flush=True)
    except Exception as exc:
        shutil.copy2(H36D_WORK / 'gpu_ar/libEldenGpu.a', gpu_ar)
        uc_status = f'kept_h36d (fallback: {str(exc)[:180]})'
        print(f'[WARN] 1e. NativeAdrenoUserClient.o fallback to h36d: {exc}', flush=True)

    # ------------------------------------------------------------------
    # 2. Build link.filelist & link_cmd.json and link native.macho
    # ------------------------------------------------------------------
    xnu_objs_dir = RECON / 'xnu_objs'
    recon_ar = RECON / 'archives'
    orig_fl = (H36D_WORK / 'link.filelist').read_text('utf-8').splitlines()
    new_fl = []
    # Verified 0 FP/SIMD, 0 UBSan live objects from pkg-gb6t1-1421:
    # - kern_trustcache_fix.o / mac_base.o / ubc_subr_appsync.o fix AMFI adhoc/CT policy 0 rejection
    # - cpuid_p4.o enables elden-cpufamily=1 (fixes hw.cpufamily=0)
    verified_overrides = {
        'kern_trustcache.o': '/root/elden-r86-work/gb6-w79c-appsync/kern_trustcache_fix.o',
        'mac_base.o': '/root/elden-r86-work/gb6-w87-0ubsan/objs/mac_base.o',
        'ubc_subr.o': '/root/elden-r86-work/gb6-w79c-appsync/ubc_subr_appsync.o',
        'cpuid.o': '/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci/cpuid_p4.o',
        'iokit_rpc.o': '/root/elden-r86-work/gb6-w96-kobj-grant/objs/iokit_rpc_w96.o',
        'ipc_kobject.o': '/root/elden-r86-work/gb6-w96-kobj-grant/objs/ipc_kobject_w96.o',
    }
    stats = {'reconstructed': 0, 'omitted_compat_shim': 0, 'noubsan_lse': 0, 'kept_h36d': 0, 'pkg1421_override': 0}
    applied_overrides = []
    for line in orig_fl:
        s = line.strip()
        if not s:
            continue
        p = pathlib.Path(s)
        if p.name == 'EldenCompatV2Shim.o':
            stats['omitted_compat_shim'] += 1
            continue
        if p.name in verified_overrides:
            ov_p = pathlib.Path(verified_overrides[p.name])
            assert ov_p.is_file(), f'Missing verified override {ov_p}'
            new_fl.append(str(ov_p))
            stats['pkg1421_override'] += 1
            applied_overrides.append(f'{p.name}->{ov_p.name}')
            continue
        if not p.exists():
            cand = xnu_objs_dir / p.name
            assert cand.is_file(), f'Missing reconstructed XNU object for {s} -> {cand}'
            new_fl.append(str(cand))
            stats['reconstructed'] += 1
        elif 'clean-build-20261114' in s and p.name.endswith('-attempt1.o'):
            lse_cand = NOUBSAN_LSE / p.name
            if lse_cand.is_file():
                new_fl.append(str(lse_cand))
                stats['noubsan_lse'] += 1
            else:
                new_fl.append(s)
                stats['kept_h36d'] += 1
        else:
            new_fl.append(s)
            stats['kept_h36d'] += 1

    fl_p = WORK / 'link.filelist'
    fl_p.write_text('\n'.join(new_fl) + '\n', encoding='utf-8')
    assert stats['pkg1421_override'] == 6, f'Expected 6 pkg1421 overrides, got {applied_overrides}'
    print(f'[INFO] 2a. link.filelist ready: total={len(new_fl)} {stats} overrides={applied_overrides}', flush=True)

    # Copy libEldenMotion.a and strip __DATA,__mod_init_func from mot_SensorPageNativeHid.o
    # so __DATA_CONST,__mod_init_func matches h36d exactly (103 entries / 824 B).
    mot_ar_dir = WORK / 'motion_ar'
    mot_ar_dir.mkdir()
    run([LLVM_AR, 'x', recon_ar / 'motion_ar/libEldenMotion.a'], 'mot-x', cwd=mot_ar_dir)
    sp_raw = mot_ar_dir / 'mot_SensorPageNativeHid.o'
    sp_late = mot_ar_dir / 'mot_SensorPageNativeHid.late.o'
    run([LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp', sp_raw, sp_late], 'mot-sp-strip', WORK)
    sp_raw.unlink()
    sp_late.rename(sp_raw)
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.suffix == '.o')
    mot_ar = mot_ar_dir / 'libEldenMotion.a'
    run([LLVM_AR, '--format=darwin', 'rcs', mot_ar, *mot_members], 'mot-ar-h37', cwd=mot_ar_dir)

    ar_repl = {
        'libArmCpu.a': str(recon_ar / 'armcpu_ar/libArmCpu.a'),
        'libRamBlock.a': str(recon_ar / 'ram_ar/libRamBlock.a'),
        'libEldenAdspRuntime.a': str(recon_ar / 'adsp_ar/libEldenAdspRuntime.a'),
        'libEldenPmicTransport.a': str(recon_ar / 'pmic_tr_ar/libEldenPmicTransport.a'),
        'libEldenRtc.a': str(recon_ar / 'rtc_ar/libEldenRtc.a'),
        'libEldenPen.a': str(recon_ar / 'pen_ar/libEldenPen.a'),
        'libEldenMotion.a': str(mot_ar),
        'TransactionGate.o': str(recon_ar / 'TransactionGate.o'),
        'libNativeLegacyDisplay.late.a': str(disp_ar),
        'libEldenPmicClient.a': str(pmic_ar),
        'libEldenGpu.a': str(gpu_ar),
    }
    lc = json.loads((H36D_WORK / 'link_cmd.json').read_text('utf-8'))
    native_macho = WORK / 'native.macho'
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
            replaced = False
            for k, v in ar_repl.items():
                if a.endswith('/' + k):
                    prefix = '-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else ''
                    new_lc.append(prefix + v)
                    replaced = True
                    break
            if not replaced:
                new_lc.append(a)
    new_lc.append(f'-Wl,-force_load,{hw2_ar}')
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), encoding='utf-8')
    run(new_lc, 'link-h37d-110g', WORK)
    mi = mod_init_size(native_macho)
    print(f'[INFO] 2b. native.macho linked ({native_macho.stat().st_size} B, __DATA_CONST/__mod_init_func={mi} B)', flush=True)
    assert mi == 824, f'__mod_init_func={mi} != 824!'

    # Run ci_kernel_check.py
    run([sys.executable, str(MAIN / 'tools/ci_kernel_check.py'), '--macho', str(native_macho), '--expect-mod-init', '824', '--llvm-objdump', str(LLVM_OBJDUMP)], 'ci-kernel-check-h37', WORK)
    print('[PASS] 2c. tools/ci_kernel_check.py PASSED (imports_cnt==0, Mach-O intact)', flush=True)

    # Prelink 30/30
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
    run(pre, 'prelink-h37d-110g', WORK)
    meta = json.loads(k_json.read_text('utf-8'))
    assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
    print(f'[PASS] 2d. Prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

    # Prepare entry
    entry_dir = WORK / 'entry'
    run([
        sys.executable, str(MAIN / 'tools/prepare_v91_entry.py'),
        '--kernel', str(k_macho), '--plan', str(k_json),
        '--output', str(entry_dir), '--clang', str(CLANG),
    ], 'entry-h37d-110g', WORK)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    # ------------------------------------------------------------------
    # 3. Repack & AVB-sign 2 [H37]-110g images from H36d base
    # ------------------------------------------------------------------
    h36d_prod_img = H36D_WIN / 'boot-signed-h36d-110g-165hz-full.img'
    h36d_bench_img = H36D_WIN / 'boot-signed-h36d-110g-120hz-pixreg-bench.img'
    h36d_raw, decomp_prod, fat_off, fat_prod = extract_fat(h36d_prod_img)
    _, _, _, fat_bench = extract_fat(h36d_bench_img)
    loader_b = fat_prod.read('EFI/BOOT/BOOTAA64.EFI')
    data_b = fat_prod.read('EFI/UniXNU/Payloads/data.packed')
    adt_b = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.adt')
    shim_b = decomp_prod[:0x1000]
    uefi_b = decomp_prod[0x1000:fat_off]

    def repack_gpuaddon_w27(gpu_b: bytes) -> bytes:
        assert gpu_b[:8] == b'NGPUADD2'
        count, _, _ = struct.unpack_from('<IIQ', gpu_b, 8)
        off = 24
        entries = []
        replaced_bin = replaced_cr = False
        for _ in range(count):
            pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off); off += 24
            rel = gpu_b[off:off + pl - 1].decode('utf-8'); off += (pl + 7) & ~7
            packed = gpu_b[off:off + ps]; off += (ps + 7) & ~7
            if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
                packed = zlib.compress(w27_bytes, 9); rs = len(w27_bytes); replaced_bin = True
            elif rel == 'addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources':
                packed = zlib.compress(w27_cr_bytes, 9); rs = len(w27_cr_bytes); replaced_cr = True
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
        assert tc_b.count(OLD_METAL_CDHASH) == 1
        out_tc = tc_b.replace(OLD_METAL_CDHASH, EXPECTED_W27_CDHASH, 1)
        assert EXPECTED_W27_CDHASH in out_tc and OLD_METAL_CDHASH not in out_tc
        return out_tc

    gpu_prod = repack_gpuaddon_w27(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    tc_prod = swap_metal_tc(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'))
    gpu_bench = repack_gpuaddon_w27(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    tc_bench = swap_metal_tc(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'))

    base_toml = fat_prod.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    base_tpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', base_toml)
    base_tpl = re.sub(r'title = "[^"]+"', 'title = "UniXNU Stage7 H37d-110g (Goal 14.2 Unified 85C + Track C + AppSync/cpuid_p4/w96-kobj-grant)"', base_tpl, count=1)
    assert 'timeout = 8' in base_tpl, 'DarwinBoot timeout = 8 missing from unixnu.toml!'
    m_args = re.search(r'id = "xnu".*?args = "([^"]+)"', base_tpl, re.S)
    assert m_args
    old_args = m_args.group(1)

    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = []
    for pk, pv in stock_meta['props'].items():
        prop_args += ['--prop', f'{pk}:{pv}']

    def strip_tok(s: str, tok: str) -> str:
        return ' '.join(p for p in s.split() if p != tok)

    def make_img(name: str, new_args: str, tc_blob: bytes, gpu_blob: bytes, is_daily: bool) -> dict:
        args_len = len(new_args.replace('@SESSION@', '0' * 16).encode('utf-8'))
        assert args_len <= 1023
        assert 'elden-audio=0' in new_args and 'elden-smmu-huge=1' not in new_args and 'efcc=0' in new_args and 'efcc=1' not in new_args and 'elden-dpu-panel-off=0' in new_args and 'elden-cpufamily=1' in new_args
        if is_daily:
            assert 'sh=' not in new_args and 'smp-hold=' not in new_args and 'elden-deadline' not in new_args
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
        hdr = bytearray(h36d_raw[:4096])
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

        # Readback verification directly from final signed .img
        _, _, _, vfat = extract_fat(out_p)
        vtc = vfat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
        vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
        assert EXPECTED_W27_CDHASH in vtc and OLD_METAL_CDHASH not in vtc
        assert sess in vtoml and 'timeout = 8' in vtoml and 'elden-smmu-huge=1' not in vtoml
        print(f'[PASS] 3. {name} session={sess} sha256={chk.sha256} args={args_len}B fat_free={free_b/1048576:.2f}MiB AVB=OK READBACK=OK', flush=True)
        return {'file': name, 'session': sess, 'sha256': chk.sha256, 'args_len': args_len, 'args': new_args, 'fat_free_bytes': free_b}

    h36d_manifest = json.loads((H36D_WIN / 'manifest-h36d-110g.json').read_text('utf-8'))
    def ensure_tok(s: str, tok: str) -> str:
        parts = s.split()
        key = tok.split('=', 1)[0] + '='
        parts = [p for p in parts if not p.startswith(key)]
        parts.append(tok)
        return ' '.join(parts)

    args_165 = strip_tok(h36d_manifest['images'][0]['args'], 'elden-smmu-huge=1')
    args_165 = ensure_tok(ensure_tok(ensure_tok(ensure_tok(args_165, 'elden-cpufamily=1'), 'elden-ui-replay=1'), 'efcc=0'), 'elden-dpu-panel-off=0')
    args_ci = strip_tok(h36d_manifest['images'][1]['args'], 'elden-smmu-huge=1')
    args_ci = ensure_tok(ensure_tok(ensure_tok(args_ci, 'elden-cpufamily=1'), 'efcc=0'), 'elden-dpu-panel-off=0')

    pending_gates = [
        'elden-gpu-llcc=1',
        'elden-model=ipad13,4 + elden-stage-manager=1',
        'elden-dpu-ubwc=1',
        'elden-dpu-multilayer=1',
        'elden-video=4 + piano-video-vt=1 (CI-ONLY)',
        'elden-ufs-adapt-spin=1 (TTL: Goal 15)',
        'elden-touch-latch=1 (Wave 14.2-HW-2)',
        'NM_A830_TILE_CULL=1 (GMEM-only)',
    ]
    manifest = {
        'wave': 'H37d-110g',
        'hardware_qualified': False,
        'pending_opt_in_gates': pending_gates,
        'kernel_source': 'H37d-110g (Goal 14.2 unified: H36d + Wave 14.2-Pre + HW-2 + 8 rebuilt archives + 55 rebuilt XNU objs + gb6-p5-xnu-noubsan-lse)',
        'metal_bundle': 'metal_gb6w27 (W51-S37c + W51S37C-ROT)',
        'metal_cdhash': EXPECTED_W27_CDHASH.hex(),
        'metal_sha256': EXPECTED_W27_SHA,
        'mod_init_bytes': mi,
        'thermal_default': 'profile=0 (85.0C passive / 102.0C clamp / 45.0C battery)',
        'trackc_userclient_status': uc_status,
        'pkg1421_overrides': applied_overrides,
        'link_stats': stats,
        'images': [
            make_img('boot-signed-h37d-110g-165hz-full.img', args_165, tc_prod, gpu_prod, is_daily=True),
            make_img('boot-signed-h37d-110g-120hz-pixreg-bench.img', args_ci, tc_bench, gpu_bench, is_daily=False),
        ],
    }
    (OUT_WIN / 'manifest-h37d-110g.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'[PENDING_OPT_IN_GATES] ({len(pending_gates)}) {pending_gates}', flush=True)
    print('[ALL PASS] [H37d]-110g offline build, ci_kernel_check, Prelink 30/30, and 2x AVB signing complete!', flush=True)


if __name__ == '__main__':
    main()
