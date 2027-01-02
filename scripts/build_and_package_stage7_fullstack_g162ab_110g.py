#!/usr/bin/env python3
"""Full offline rebuild, link, Prelink 30/30 + IOHIDEventDriver, REAL FAT16 CI check,
and AVB-sign [G162AB-StageB]-110g (Goal 16.2 A+B rebased onto verified StageB v4d).

Rebuilds EVERY modified XNU object and driver archive covering this branch from source
and links them directly into native.macho atop StageB v4d (NO mainline H39c base image):
  - XNU .o: cpu.o, sched_clutch.o, EldenBootDiagExport.o, kern_exec.o (preserving FairPlay),
    vm_unix.o (G16.1-UX-02 4B fullscreen pager patch from patches/xnu/elden-screen-class-21h461.patch)
  - libShengUfs.a: ShengUfs.o (atop StageB ufs_src), EldenAppleUsbXdci.o, EldenDwc3.o
  - libNativeLegacyDisplay.late.a: NativeLegacyDisplay.late.o, EldenUserWaitProbe.o
    (preserving StageB v7 NativeHidInput.late.o)
  - libEldenAdspRuntime.a: AdspProbe.o, FatVolume.o
  - libEldenPmicClient.a: BatteryRuntime.late.o (transient hold temp-cache skip), ChargePolicy.o,
    CpuPerfSurvey.o, EldenChargerEfccFsm.o, EldenTsensLevel.late.o, Policy.o, PmicClient.o
  - libEldenBluetooth.a: BtBridge.o, NativeHost.o, UartPlatform.o, WcnPowerNative.o (45.0C ceiling)
  - libEldenPcie.a: Native.o (rebuilt clean, zero mac-address-wifi0, 45.0C ceiling),
    EldenWifiNet17.late.o, Endpoint.o, PianoNativeL45.o, Root.o, Station.o,
    smmu_Shared.o, smmu_SharedNative.o
  - libEldenHaptics.a: hap_RtpStream.o, hap_EldenHapticsNative.late.o
  - libEldenGpu.a: EldenGpuRuntime.o (gpu_idle_filter + elden-gpu-max-opp + ELDEN_GPU_STAT)
  - libEldenVideo.a: PianoVideo.late.o
  - libEldenWave142Hw2Guards.a: EldenWifiR159Keepalive.o, AudioPcm.o, AudioReachTopology.o
  - libEldenRtc.a: EldenRtc/Native.o
  - libArmDTPlatform.a: ArmDTPlatform.o (G16.1-UX-02 decouple sc14/2732, boot-arg overrides)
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

MAIN = pathlib.Path(__file__).resolve().parents[1]
EDL_WORK = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work')
V4D_IMG = EDL_WORK / 'efp-b1-20261219/boot-signed-efp-stageb-wifi-fs-v4d.img'
OUT_WIN = EDL_WORK / 'stage7-fullstack-g162ab-stageb-110g'

STAGEB_WORK = pathlib.Path('/root/elden-r86-work/efp-h39c-game-stageb')
V4D_WORK = pathlib.Path('/root/elden-r86-work/efp-h39c-game-stageb-fs-wifi')
H36D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
H37D_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37d-110g')
H38_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h38-110g')
H39A_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39a-110g')
H39B_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h39b-110g')
REC_WORK = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps')
WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-g162ab-stageb-110g')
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
]
from avb_guard import check_image, metadata as avb_metadata  # noqa: E402
from boot_formats import Fat  # noqa: E402
from fat16_payload import PayloadFat  # noqa: E402
from link_v91_kernel import verify_original_executables  # noqa: E402
from make_payload import Fat16Builder  # noqa: E402

if sys.flags.optimize:
    raise RuntimeError('Refusing to run g162ab_110g.py with -O/--optimize')

FP_SIMD_RE = re.compile(
    r'\b(?:[bhsdqv]\d+|fmadd|fmsub|fmov|fadd|fsub|fmul|fdiv|fcmp|fcvt|ld1|st1|dup|eor\s+v|and\s+v|orr\s+v)\b'
)
MACRO_PREFIX_FLAGS = ['-fmacro-prefix-map=' + str(MAIN) + '=.']
ENV = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
ENV.pop('SDKROOT', None)

EXPECTED_V4D_IMG_SHA = '078e324491105e5ab7f79f119e90f1ed52b1e064747580277752cea25219717a'
EXPECTED_METAL_SHA = 'f178e8a0a6323f44a50d31c80c82880c34be48ab99238fa0573450c389bbc13c'
EXPECTED_SB_UUID_HEX = 'f16dcef8c44638059163c0138e4dcad1'
PAYLOAD_SECTORS = 172032  # 84 MiB FAT16

REQUIRED_PRELINK_ROOTS_COUNT = 31
REQUIRED_CODELESS_COMPONENT = 'com.apple.iokit.IOHIDEventDriver'
REQUIRED_EARLY_SECURITY_INIT = 'com.apple.driver.AppleMobileFileIntegrity=0xfffffff005ab4ae0'
REQUIRED_AMFI_POKE_ADDR = 0xfffffff004aaecfc
REQUIRED_AMFI_POKE_AFTER = 0x17ffffd4

PENDING_OPT_IN_GATES = [
    'elden-gpu-llcc=1 (default =0)',
    'elden-dpu-ubwc=1 (default =0)',
    'elden-dpu-multilayer=1 (default =0)',
    'elden-video=4 (CI only; daily=1)',
    'elden-sc-turbo=1 (A/B rejected in Sprint 16B; kept =0)',
    'elden-idle-flush=1 (Oryon WFI set/way flush opt-in; default =0)',
    'efcc=1 (PENDING_PHASE4A; default =0)',
]

PROMOTED_KILL_SWITCHES = [
    'elden-sb-fullscreen=0 (default =1, G16.1-UX-02 4B fullscreen pager patch)',
    'elden-wifi-aspm=0 (kept =0 until ASPM L1 DHCP regression is cured)',
    'elden-prime-first=0 (v4d StageB game baseline uses =0)',
    'elden-thermal-profile=0 (daily default =0, 85.0C/102.0C/45.0C)',
    'elden-gpu-idle-filter=0 (default =1, G16.2-PWR-01)',
]


def _require(cond: object, msg: str) -> None:
    if not cond:
        raise RuntimeError(msg)


def sha_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    cnt = txt.count(old)
    _require(cnt == 1, f'rep_once failed for {label}: count={cnt}')
    return txt.replace(old, new, 1)


def run(cmd: list, label: str, cwd: pathlib.Path) -> str:
    scmd = [str(c) for c in cmd]
    r = subprocess.run(scmd, cwd=str(cwd), env=ENV, capture_output=True, text=True)
    (WORK / f'{label}.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'{label} failed (rc={r.returncode}):\n{(r.stderr or r.stdout)[-2500:]}')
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
    _require(not hits, f'{label} contains FP/SIMD instructions ({len(hits)}): {hits[:5]}')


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


def assert_sym_parity(
    old_o: pathlib.Path,
    new_o: pathlib.Path,
    label: str,
    allow_added_undef: set[str] | None = None,
    allow_removed_def: set[str] | None = None,
) -> None:
    od, ou = nm_syms(old_o)
    nd, nu = nm_syms(new_o)
    lost_d = od - nd - (allow_removed_def or set())
    added_u = nu - ou - (allow_added_undef or set())
    _require(not lost_d, f'{label} lost defined symbols: {sorted(lost_d)[:10]}')
    _require(not added_u, f'{label} added unexpected undef symbols: {sorted(added_u)[:10]}')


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


def strip_mod_init_if_needed(raw_o: pathlib.Path, out_o: pathlib.Path, label: str, redefine_to: str | None = None) -> None:
    sz = mod_init_size(raw_o)
    if sz == 0:
        shutil.copy2(raw_o, out_o)
        return
    listed = subprocess.check_output([str(LLVM_NM), str(raw_o)], text=True)
    inits = re.findall(r'\b[ts] (__GLOBAL__sub_I_[^\s]+)$', listed, re.M)
    _require(len(inits) == 1, f'{label}: unexpected mod_init={sz}B inits={inits}')
    cmd = [LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func', '--globalize-symbol=' + inits[0]]
    if redefine_to:
        cmd.append('--redefine-sym=' + inits[0] + '=' + redefine_to)
    cmd += [str(raw_o), str(out_o)]
    run(cmd, f'late-{label}', WORK)
    _require(mod_init_size(out_o) == 0, f'{label}: mod_init still non-zero after strip')


def load_py_mod(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    _require(spec and spec.loader, f'Cannot load {path}')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def repack_archive(ar_dir: pathlib.Path, ar_name: str, replaced: dict[str, pathlib.Path], label: str) -> pathlib.Path:
    for mem, obj in replaced.items():
        shutil.copy2(obj, ar_dir / mem)
    members = sorted(p.name for p in ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF') and not p.name.endswith('.a'))
    out_ar = ar_dir / ar_name
    run([LLVM_AR, '--format=darwin', 'rcs', out_ar, *members], f'ar-{label}', ar_dir)
    return out_ar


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
    _require(fat_off >= 0, f'FAT16 boot sector not found in {img_path}')
    fat = Fat(decomp[fat_off:])
    _require(fat.bits == 16 and fat.fats == 2, f'expected FAT16x2 in {img_path}')
    fat_len = fat.fat_sectors * fat.bps
    f1_off = fat.reserved * fat.bps
    _require(fat.data[f1_off:f1_off + fat_len] == fat.data[f1_off + fat_len:f1_off + 2 * fat_len], 'FAT1 != FAT2')
    return raw, decomp, fat_off, fat


def assert_battery_temp_ceiling_45c(obj_path: pathlib.Path, symbol_name: str) -> None:
    dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', str(obj_path)], text=True)
    marker = f'<{symbol_name}>:'
    out: list[str] = []
    inside = False
    for ln in dis.splitlines():
        if (marker in ln and ln.lstrip()[:1].isdigit()) or ln.endswith(marker):
            inside = True
            out.append(ln)
            continue
        if inside:
            if not ln.strip():
                break
            out.append(ln)
    _require(out, f'symbol {symbol_name} not found in disassembly of {obj_path}')
    asm = '\n'.join(out)
    _require('#0xed9' not in asm and '#0xce5' not in asm,
             f'STALE 38.0C ceiling (#0xed9/#0xce5) found in {obj_path.name}:{symbol_name}')
    has_45c = any(tok in asm for tok in ('#0x1f4', '#0xfa0', '#0xfa1', '#0x1195', '#0x1194', '#0x195'))
    _require(has_45c, f'Could not confirm 45.0C ceiling constant in {obj_path.name}:{symbol_name}')


def extract_macho_private_wifi_headers(old_native_obj: pathlib.Path, out_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """Reconstruct private EldenWifiFactoryMac.h & EldenStationProfile.h strictly inside WSL WORK."""
    data = old_native_obj.read_bytes()
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from('<IIIIIIII', data, 0)
    _require(magic == 0xFEEDFACF, f'Not 64-bit Mach-O: 0x{magic:x}')
    off = 32
    const_addr = const_off = const_size = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', data, off)
        if cmd == 0x19:
            nsects = struct.unpack_from('<I', data, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                sectname = data[soff:soff + 16].split(b'\x00', 1)[0].decode()
                segname = data[soff + 16:soff + 32].split(b'\x00', 1)[0].decode()
                addr, size, foff = struct.unpack_from('<QQI', data, soff + 32)
                if segname == '__TEXT' and sectname == '__const':
                    const_addr, const_size, const_off = addr, size, foff
                soff += 80
        off += cmdsize
    _require(const_addr is not None, 'Missing __TEXT,__const in Native.o')
    nm_out = subprocess.check_output([str(LLVM_NM), '-n', str(old_native_obj)], text=True)
    const_syms: list[tuple[int, str]] = []
    for line in nm_out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] == 's':
            const_syms.append((int(parts[0], 16), parts[2]))

    def sym_slice(name: str) -> bytes:
        for i, (addr, sname) in enumerate(const_syms):
            if sname == name:
                next_addr = const_syms[i + 1][0] if i + 1 < len(const_syms) else (const_addr + const_size)
                return data[const_off + (addr - const_addr):const_off + (next_addr - const_addr)]
        raise KeyError(f'Symbol {name} not found in {old_native_obj}')

    mac_addr = sym_slice('__ZN12_GLOBAL__N_130elden_wifi_factory_mac_addressE')[:6]
    prof_raw = sym_slice('__ZL27elden_station_profile_bytes')
    mac_text_raw = sym_slice('__ZN12_GLOBAL__N_127elden_wifi_factory_mac_textE')
    nul = mac_text_raw.find(b'\x00')
    _require(nul > 0, 'Malformed factory mac text')
    mac_text = mac_text_raw[:nul + 1]
    out_dir.mkdir(parents=True, exist_ok=True)
    mac_h = out_dir / 'EldenWifiFactoryMac.h'
    mac_h.write_text(
        '/* Reconstructed strictly inside temporary WSL WORK from StageB Native.o */\n'
        '#pragma once\n#include <stdint.h>\n'
        'static const uint8_t elden_wifi_factory_mac_address[6] = {'
        + ', '.join(f'0x{b:02x}u' for b in mac_addr) + '};\n'
        'static const char elden_wifi_factory_mac_text[] = {'
        + ', '.join(f'(char)0x{b:02x}' for b in mac_text) + '};\n',
        encoding='utf-8',
    )
    prof_h = out_dir / 'EldenStationProfile.h'
    prof_h.write_text(
        '/* Reconstructed strictly inside temporary WSL WORK from StageB Native.o */\n'
        '#pragma once\n#include <stdint.h>\n'
        f'static const uint8_t elden_station_profile_bytes[{len(prof_raw)}] = {{'
        + ', '.join(f'0x{b:02x}u' for b in prof_raw) + '};\n',
        encoding='utf-8',
    )
    return mac_h, prof_h


def parse_gpuaddon_ngpuadd2(gpu_b: bytes) -> list[tuple[str, int, int, bytes]]:
    import zlib
    _require(gpu_b[:8] == b'NGPUADD2', 'unexpected GPU addon magic')
    count, _zero, _total = struct.unpack_from('<IIQ', gpu_b, 8)
    off = 24
    entries = []
    for _ in range(count):
        pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off)
        off += 24
        rel = gpu_b[off:off + pl - 1].decode('utf-8')
        off += (pl + 7) & ~7
        packed = gpu_b[off:off + ps]
        off += (ps + 7) & ~7
        entries.append((rel, mode, rs, packed))
    _require(off == len(gpu_b), 'GPU addon length mismatch')
    return entries


def build_gpuaddon_ngpuadd2(entries: list[tuple[str, int, int, bytes]]) -> bytes:
    entries = sorted(entries, key=lambda x: x[0])
    body = bytearray()
    for rel, mode, rs, packed in entries:
        enc = rel.encode('utf-8') + b'\0'
        body += struct.pack('<IIQQ', len(enc), mode, rs, len(packed))
        body += enc + bytes(-len(enc) % 8)
        body += packed + bytes(-len(packed) % 8)
    return b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + bytes(body)


def patch_trustcache_add(tc: bytes, extra_hashes: list[bytes]) -> bytes:
    mcnt = struct.unpack_from('<I', tc, 0)[0]
    moffs = list(struct.unpack_from(f'<{mcnt}I', tc, 4))
    mods = [tc[o:(moffs[i + 1] if i + 1 < mcnt else len(tc))] for i, o in enumerate(moffs)]
    existing = set()
    for mod in mods:
        ver, _uuid, ecnt = struct.unpack_from('<I16sI', mod, 0)
        esz = 22 if ver == 1 else 24
        for j in range(ecnt):
            existing.add(mod[24 + j * esz:24 + j * esz + 20])
    new_hashes = sorted(set(h for h in extra_hashes if h not in existing))
    if not new_hashes:
        return tc
    entry_tail = mods[-1][44:48]
    uuid = hashlib.sha256(b'org.unixnu.elden.g162ab_stageb:' + b''.join(new_hashes)).digest()[:16]
    mods.append(struct.pack('<I16sI', 2, uuid, len(new_hashes)) + b''.join(h + entry_tail for h in new_hashes))
    new_cnt = len(mods)
    hdr_sz = ((4 + 4 * new_cnt) + 15) & ~15
    hdr = bytearray(hdr_sz)
    struct.pack_into('<I', hdr, 0, new_cnt)
    off = hdr_sz
    for i, m in enumerate(mods):
        struct.pack_into('<I', hdr, 4 + 4 * i, off)
        off += len(m)
    return bytes(hdr) + b''.join(mods)


def build_all() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    _require(V4D_IMG.is_file(), f'Missing verified StageB v4d base image: {V4D_IMG}')
    v4d_img_sha = sha_file(V4D_IMG)
    _require(v4d_img_sha == EXPECTED_V4D_IMG_SHA, f'v4d base image SHA mismatch: {v4d_img_sha}')
    print(f'[PASS] 0. Verified StageB v4d base image SHA-256={v4d_img_sha}', flush=True)

    rebuilt_manifest: dict[str, dict] = {}

    def record(obj_name: str, archive_or_role: str, obj_path: pathlib.Path, sources: list[str]) -> None:
        rebuilt_manifest[obj_name] = {
            'target': archive_or_role,
            'sha256': sha_file(obj_path),
            'size_bytes': obj_path.stat().st_size,
            'mod_init_bytes': mod_init_size(obj_path),
            'fp_simd_hits': 0,
            'sources': sources,
        }

    ncap = json.loads((MOTION_BASE / 'capture.json').read_text('utf-8'))
    nres = json.loads((MOTION_BASE / 'build/results.json').read_text('utf-8'))
    xres = json.loads((CLEAN_BT_BASE / 'xnu/build/results.json').read_text('utf-8'))
    unit_res = json.loads((CLEAN_BT_BASE / 'units/result.json').read_text('utf-8'))
    gpu_cwd = CLEAN_BT_BASE / 'native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
    if not gpu_cwd.exists():
        gpu_cwd = WORK
    xnu_osfmk_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'
    xnu_bsd_cwd = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT'
    pmic_cwd = CLEAN_BT_BASE / 'native/build/project/records/battery-telemetry-20261108/build'
    if not pmic_cwd.exists():
        pmic_cwd = gpu_cwd
    disp_cwd = gpu_cwd

    def compile_xnu_tu(job_id: str, out_obj: pathlib.Path, label: str, ov_p: pathlib.Path, cwd: pathlib.Path, extra_incs: list[str], rewrite_mac_root: bool = False) -> None:
        cmd = strip_ubsan_and_fp(list(xres[job_id]['command']))
        if rewrite_mac_root:
            cmd = [a.replace('/Users/ciscohe/Desktop/UniXNU_elden/', '/root/elden-r86-work/UniXNU_elden/') for a in cmd]
        cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_p)
        for i in range(len(cmd) - 1, -1, -1):
            if cmd[i].endswith('source-overlay.json'):
                cmd[i] = str(ov_p)
                break
        cmd[cmd.index('-o') + 1] = str(out_obj)
        cmd = [a for a in cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
        ins = cmd.index('-cc1') + 1 if '-cc1' in cmd else 1
        inc_flags = [*MACRO_PREFIX_FLAGS]
        for inc in extra_incs:
            inc_flags += ['-I', inc]
        cmd = cmd[:ins] + inc_flags + cmd[ins:]
        inso = cmd.index('-o')
        cmd = cmd[:inso] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + cmd[inso:]
        run(cmd, label, cwd if cwd.exists() else WORK)
        assert_zero_fp(out_obj, out_obj.name)
        _require(mod_init_size(out_obj) == 0, f'{label}: mod_init != 0')

    # ==================================================================
    # 1. XNU OBJECTS: cpu.o, sched_clutch.o, EldenBootDiagExport.o, kern_exec.o
    # ==================================================================
    # 1a. cpu.o (job 286) with 07-g162a-oryon-wfi-ttbr-clean.patch on real 21H461 cpu.c
    cpu_src = (REC_WORK / 'xnu_objs/src/osfmk/arm64/cpu.c').read_text('utf-8')
    cpu_src = rep_once(
        cpu_src,
        'TUNABLE(unsigned int, wfi, "wfi", 1);',
        'TUNABLE(unsigned int, wfi, "wfi", 1);\n'
        '#if !defined(APPLE_ARM64_ARCH_FAMILY)\n'
        '/* SM8750P Oryon stays hardware-coherent across WFI; opt-in elden-idle-flush=1 restores set/way L1D flush. */\n'
        'static TUNABLE(unsigned int, elden_idle_cache_flush, "elden-idle-flush", 0);\n'
        '#endif',
        'cpu.c elden-idle-flush tunable',
    )
    cpu_src = rep_once(
        cpu_src,
        '#if !defined(APPLE_ARM64_ARCH_FAMILY)\n\t\tplatform_cache_idle_enter();\n#endif',
        '#if !defined(APPLE_ARM64_ARCH_FAMILY)\n\t\tif (elden_idle_cache_flush) {\n\t\t\tplatform_cache_idle_enter();\n\t\t}\n#endif',
        'cpu.c gate platform_cache_idle_enter',
    )
    cpu_src = rep_once(
        cpu_src,
        '\t\tflush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);\n',
        '\t\tflush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);\n'
        '#if !CONFIG_SPTM\n'
        '\t\t/* Secondary CPUs wake from PSCI CPU_ON with MMU/D-cache off and load cpu_ttep from DRAM. */\n'
        '\t\textern pmap_paddr_t cpu_ttep;\n'
        '\t\tflush_dcache((vm_offset_t)&cpu_ttep, sizeof(cpu_ttep), FALSE);\n'
        '#endif\n',
        'cpu.c flush cpu_ttep before PSCI CPU_ON',
    )
    cpu_p = WORK / 'cpu.c'
    cpu_p.write_text(cpu_src, 'utf-8')
    cpu_ov = json.loads((REC_WORK / 'xnu_objs/cpu.overlay.json').read_text('utf-8'))
    _require(patch_vfs_overlay(cpu_ov, {'cpu.c': str(cpu_p)}) >= 1, 'cpu.c overlay miss')
    cpu_ov_p = WORK / 'cpu.overlay.json'
    cpu_ov_p.write_text(json.dumps(cpu_ov), 'utf-8')
    cpu_obj = WORK / 'cpu.o'
    compile_xnu_tu('286', cpu_obj, 'compile-cpu-g162ab', cpu_ov_p, xnu_osfmk_cwd, [])
    assert_sym_parity(REC_WORK / 'xnu_objs/cpu.o', cpu_obj, 'cpu.o', allow_added_undef={'_cpu_ttep'})
    record('cpu.o', 'xnu-obj', cpu_obj, ['patches/xnu/07-g162a-oryon-wfi-ttbr-clean.patch'])
    print('[PASS] 1a. cpu.o (elden-idle-flush=0, 0 FP/SIMD)', flush=True)

    # 1b. sched_clutch.o (job 106) with updated EldenBaldurEdge.h & EldenSchedEdge6Plus2.h
    sc_src = (REC_WORK / 'xnu_objs/src/osfmk/kern/sched_clutch.c').read_text('utf-8')
    sc_src = '#include "EldenBaldurEdge.h"\n#include "EldenSchedEdge6Plus2.h"\n' + sc_src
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
        'sched_clutch.c prime-first',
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
    compile_xnu_tu('106', sc_obj, 'compile-sched_clutch-g162ab', sc_ov_p, xnu_osfmk_cwd, [str(MAIN / 'patches/xnu')])
    record('sched_clutch.o', 'xnu-obj', sc_obj, ['patches/xnu/EldenBaldurEdge.h', 'patches/xnu/EldenSchedEdge6Plus2.h'])
    print('[PASS] 1b. sched_clutch.o (0 FP/SIMD)', flush=True)

    # 1f. EldenBootUiTraceProbe.o (#<tid> exact kernel_task lookup)
    uit_obj = WORK / 'EldenBootUiTraceProbe.o'
    uit_ov = json.loads((REC_WORK / 'xnu_objs/sched_clutch.overlay.json').read_text('utf-8'))
    uit_ov_p = WORK / 'EldenBootUiTraceProbe.overlay.json'
    uit_ov_p.write_text(json.dumps(uit_ov), 'utf-8')
    uit_cmd = strip_ubsan_and_fp(list(xres['106']['command']))
    uit_cmd[uit_cmd.index('-ivfsoverlay') + 1] = str(uit_ov_p)
    for i in range(len(uit_cmd) - 1, -1, -1):
        if uit_cmd[i] == '-o':
            uit_cmd[i + 1] = str(uit_obj)
        elif uit_cmd[i].endswith('sched_clutch.c'):
            uit_cmd[i] = str(MAIN / 'patches/xnu/EldenBootUiTraceProbe.c')
        elif uit_cmd[i] == '-MF':
            del uit_cmd[i:i + 2]
        elif uit_cmd[i] in ('-MD', '-MMD', '-MT'):
            if uit_cmd[i] == '-MT':
                del uit_cmd[i:i + 2]
            else:
                del uit_cmd[i]
    inso = uit_cmd.index('-o')
    uit_cmd = uit_cmd[:inso] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-I', str(MAIN / 'patches/xnu')] + uit_cmd[inso:]
    run(uit_cmd, 'compile-EldenBootUiTraceProbe-g162ab', xnu_osfmk_cwd)
    assert_zero_fp(uit_obj, 'EldenBootUiTraceProbe.o')
    _require(mod_init_size(uit_obj) == 0, 'EldenBootUiTraceProbe mod_init != 0')
    record('EldenBootUiTraceProbe.o', 'xnu-obj', uit_obj, ['patches/xnu/EldenBootUiTraceProbe.c'])
    print('[PASS] 1f. EldenBootUiTraceProbe.o (#<tid>, 0 FP/SIMD)', flush=True)

    # 1c. EldenBootDiagExport.o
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
    ins_b = bde_cmd.index('-cc1') + 1 if '-cc1' in bde_cmd else 1
    bde_cmd = bde_cmd[:ins_b] + [*MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'patches/xnu')] + bde_cmd[ins_b:]
    ins_bo = bde_cmd.index('-o')
    bde_cmd = bde_cmd[:ins_bo] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + bde_cmd[ins_bo:]
    run(bde_cmd, 'compile-EldenBootDiagExport-g162ab', xnu_bsd_cwd if xnu_bsd_cwd.exists() else WORK)
    assert_zero_fp(bde_obj, 'EldenBootDiagExport.o')
    _require(mod_init_size(bde_obj) == 0, 'EldenBootDiagExport mod_init != 0')
    record('EldenBootDiagExport.o', 'xnu-obj', bde_obj, ['patches/xnu/EldenBootDiagExport.c'])
    print('[PASS] 1c. EldenBootDiagExport.o (0 FP/SIMD)', flush=True)

    # Optional updated elden-laninstalld (bare /gpu-diag + /kthreads)
    lan_swap_bin = OUT_WIN / 'elden-laninstalld-g162ab-arm64'
    lan_swap_cdh_p = OUT_WIN / 'elden-laninstalld-g162ab-arm64.cdhash'
    lan_swap_cdh_hex = ''
    if lan_swap_bin.is_file() and lan_swap_cdh_p.is_file():
        lan_swap_cdh_hex = lan_swap_cdh_p.read_text('utf-8').strip().lower()
        _require(re.fullmatch(r'[0-9a-f]{40}', lan_swap_cdh_hex) is not None, f'bad laninstalld cdhash: {lan_swap_cdh_hex!r}')

    # 1d. kern_exec.o (job 584) atop StageB ke_bsd_dir (preserves FairPlay hooks) + fresh EldenWatchdogPolicy.inc from MAIN
    ke_dir = WORK / 'ke_bsd_dir'
    shutil.copytree(STAGEB_WORK / 'ke_bsd_dir', ke_dir)
    shutil.copy2(MAIN / 'patches/xnu/EldenWatchdogPolicy.inc', ke_dir / 'EldenWatchdogPolicy.inc')
    if lan_swap_cdh_hex:
        ic_path = ke_dir / 'EldenIconCpuCommon.inc'
        ic_text = ic_path.read_text('utf-8')
        new_c_bytes = ','.join(f'0x{lan_swap_cdh_hex[i:i+2]}' for i in range(0, 40, 2))
        ic_new, ic_n = re.subn(
            r'(static const unsigned char expected_laninstalld\[20\]=\{)[^}]+(\};)',
            rf'\g<1>{new_c_bytes}\g<2>',
            ic_text,
            count=1,
        )
        _require(ic_n == 1, 'Failed to patch expected_laninstalld[20] in EldenIconCpuCommon.inc')
        ic_path.write_text(ic_new, 'utf-8')
        print(f'[INFO] 1d. Updated expected_laninstalld CDHash -> {lan_swap_cdh_hex}', flush=True)
    old_ke_ov = json.loads((STAGEB_WORK / 'kern_exec.overlay.json').read_text('utf-8'))
    for r in old_ke_ov.get('roots', []):
        ec = r.get('external-contents', '')
        for old_ke_prefix in (
            '/efp-h39c-game-stageb/ke_bsd_dir/',
            '/stage7-fullstack-h39b-110g/ke_bsd_dir/',
        ):
            if old_ke_prefix in ec:
                r['external-contents'] = ec.replace(
                    old_ke_prefix,
                    '/stage7-fullstack-g162ab-stageb-110g/ke_bsd_dir/',
                )
    patch_vfs_overlay(old_ke_ov, {'EldenWatchdogPolicy.inc': str(ke_dir / 'EldenWatchdogPolicy.inc')})
    if lan_swap_cdh_hex:
        patch_vfs_overlay(old_ke_ov, {'EldenIconCpuCommon.inc': str(ke_dir / 'EldenIconCpuCommon.inc')})
    ke_ov_p = WORK / 'kern_exec.overlay.json'
    ke_ov_p.write_text(json.dumps(old_ke_ov), 'utf-8')
    ke_obj = WORK / 'kern_exec.o'
    compile_xnu_tu('584', ke_obj, 'compile-kern_exec-g162ab', ke_ov_p, xnu_bsd_cwd, [str(ke_dir), str(MAIN / 'patches/xnu')], rewrite_mac_root=True)
    assert_sym_parity(STAGEB_WORK / 'kern_exec.o', ke_obj, 'kern_exec.o')
    ke_bytes = ke_obj.read_bytes()
    for tok in (b'ELDEN_FPDEC', b'ipad13,4-v9', b'elden-subtype'):
        _require(tok in ke_bytes, f'kern_exec.o missing expected StageB/UX token: {tok!r}')
    record('kern_exec.o', 'xnu-obj', ke_obj, ['StageB ke_bsd_dir', 'patches/xnu/EldenWatchdogPolicy.inc'])
    print('[PASS] 1d. kern_exec.o (StageB FairPlay preserved + ipad13,4-v9, 0 FP/SIMD)', flush=True)

    # 1e. vm_unix.o (job 677) with G16.1-UX-02 4B fullscreen pager patch directly from patches/xnu/elden-screen-class-21h461.patch
    v4d_vm_text = (V4D_WORK / 'vm_unix.c').read_text('utf-8')
    sc_guard_marker = '\n#if CONFIG_CODE_DECRYPTION\n#include <kern/page_decrypt.h>'
    _require(sc_guard_marker in v4d_vm_text, 'Missing #if CONFIG_CODE_DECRYPTION marker in v4d vm_unix.c')
    vm_base = v4d_vm_text[:v4d_vm_text.index(sc_guard_marker)].rstrip() + '\n'
    _require('vm_swapin_iotier_boost_enabled' in vm_base, 'Missing swapin-io-priority hunk in vm_unix.c base')
    sc_patch_txt = (MAIN / 'patches/xnu/elden-screen-class-21h461.patch').read_text('utf-8')
    bsd_hunk = sc_patch_txt[sc_patch_txt.index('--- a/bsd/vm/vm_unix.c'):]
    added_lines = [ln[1:] for ln in bsd_hunk.splitlines() if ln.startswith('+') and not ln.startswith('+++')]
    start_idx = next(i for i, ln in enumerate(added_lines) if ln.strip() == '#if CONFIG_CODE_DECRYPTION')
    vm_src = vm_base + '\n' + '\n'.join(added_lines[start_idx:]) + '\n'
    for tok in ('ELDEN_SB_FULLSCREEN', '0x19b23d4ULL', '0x17ffffd2u', 'elden_sb_uuid', 'elden-sb-fullscreen', 'ELDEN_SCREEN_CLASS'):
        _require(tok in vm_src, f'vm_unix.c missing expected pager patch token: {tok}')
    vm_c_p = WORK / 'vm_unix.c'
    vm_c_p.write_text(vm_src, 'utf-8')
    vm_ov = json.loads((V4D_WORK / 'vm_unix.overlay.json').read_text('utf-8'))
    _require(patch_vfs_overlay(vm_ov, {'vm_unix.c': str(vm_c_p)}) >= 1, 'vm_unix.c overlay miss')
    vm_ov_p = WORK / 'vm_unix.overlay.json'
    vm_ov_p.write_text(json.dumps(vm_ov), 'utf-8')
    vm_obj = WORK / 'vm_unix.o'
    compile_xnu_tu('677', vm_obj, 'compile-vm_unix-g162ab', vm_ov_p, xnu_bsd_cwd, [], rewrite_mac_root=False)
    assert_sym_parity(V4D_WORK / 'vm_unix.o', vm_obj, 'vm_unix.o')
    vm_bytes = vm_obj.read_bytes()
    _require(b'ELDEN_SB_FULLSCREEN' in vm_bytes, 'ELDEN_SB_FULLSCREEN missing from vm_unix.o')
    _require(b'elden-sb-fullscreen' in vm_bytes, 'elden-sb-fullscreen kill-switch missing from vm_unix.o')
    _require(bytes.fromhex(EXPECTED_SB_UUID_HEX) in vm_bytes, 'dyld_shared_cache_arm64.25 UUID missing from vm_unix.o')
    record('vm_unix.o', 'xnu-obj', vm_obj, ['patches/xnu/elden-screen-class-21h461.patch'])
    print('[PASS] 1e. vm_unix.o (G16.1-UX-02 4B fullscreen pager patch from repo, 0 FP/SIMD)', flush=True)

    # 1g. vm_compressor.o (job 189, C-13: atomic prev_iotier save/restore scoped to vm_swap_get)
    g15_xnu_dir = WORK / 'xnu_g15'
    g15_xnu_dir.mkdir()
    j189_cmd = list(xres['189']['command'])
    j189_ov_p = pathlib.Path(j189_cmd[j189_cmd.index('-ivfsoverlay') + 1])
    j189_ov = json.loads(j189_ov_p.read_text('utf-8'))
    orig_vc_ec = next(
        pathlib.Path(r['external-contents'])
        for r in j189_ov.get('roots', [])
        if r.get('name', '').endswith('/vm_compressor.c') and pathlib.Path(r.get('external-contents', '')).is_file()
    )
    vc_src = orig_vc_ec.read_text('utf-8')
    vc_src = rep_once(
        vc_src,
        '#include <kern/policy_internal.h>\n',
        '#include <kern/policy_internal.h>\n#include <kern/counter.h>\n',
        'vm_compressor include counter.h',
    )
    vc_src = rep_once(
        vc_src,
        'TUNABLE(uint32_t, vm_compression_limit, "vm_compression_limit", 0);\n'
        'int             vm_compressor_is_active = 0;\n'
        'int             vm_compressor_available = 0;',
        'TUNABLE(uint32_t, vm_compression_limit, "vm_compression_limit", 0);\n'
        'int             vm_compressor_is_active = 0;\n'
        'int             vm_swapin_iotier_boost_enabled;\n'
        'SCALABLE_COUNTER_DEFINE(vm_swapin_iotier_grants);\n'
        'int             vm_compressor_available = 0;',
        'vm_compressor G15-A3 globals',
    )
    vc_src = rep_once(
        vc_src,
        'vm_compressor_init(void)\n{\n\tthread_t        thread;\n',
        'vm_compressor_init(void)\n{\n\tthread_t        thread;\n'
        '\tint native_apfs = 0;\n'
        '\tint native_ufs = 0;\n'
        '\tPE_parse_boot_argn("native-apfs-root", &native_apfs, sizeof(native_apfs));\n'
        '\tPE_parse_boot_argn("native-ufs-root", &native_ufs, sizeof(native_ufs));\n'
        '\tvm_swapin_iotier_boost_enabled = (native_apfs != 0 || native_ufs != 0);\n'
        '\tPE_parse_boot_argn("vm-swapin-io", &vm_swapin_iotier_boost_enabled,\n'
        '\t    sizeof(vm_swapin_iotier_boost_enabled));\n'
        '\tvm_swapin_iotier_boost_enabled = vm_swapin_iotier_boost_enabled != 0;\n'
        '\tprintf("vm: Demand swap-in transient I/O priority %s\\n",\n'
        '\t    vm_swapin_iotier_boost_enabled ? "enabled" : "disabled");\n',
        'vm_compressor G15-A3 init',
    )
    vc_src = rep_once(
        vc_src,
        '\tkernel_memory_populate(addr, io_size, KMA_NOFAIL | KMA_COMPRESSOR,\n'
        '\t    VM_KERN_MEMORY_COMPRESSOR);\n'
        '\n'
        '\tif (vm_swap_get(c_seg, f_offset, io_size) != KERN_SUCCESS) {',
        '\tkernel_memory_populate(addr, io_size, KMA_NOFAIL | KMA_COMPRESSOR,\n'
        '\t    VM_KERN_MEMORY_COMPRESSOR);\n'
        '\n'
        '\t/* G15-A3 / C-13: Scope transient TIER0 boost strictly to vm_swap_get(). */\n'
        '\tthread_t self = current_thread();\n'
        '\tint prev_iotier = THROTTLE_LEVEL_NONE;\n'
        '\tbool boosted = false;\n'
        '\tif (vm_swapin_iotier_boost_enabled && current_task() != kernel_task) {\n'
        '\t\tprev_iotier = __atomic_load_n(&self->iotier_override, __ATOMIC_RELAXED);\n'
        '\t\tset_thread_iotier_override(self, THROTTLE_LEVEL_TIER0);\n'
        '\t\tcounter_inc(&vm_swapin_iotier_grants);\n'
        '\t\tboosted = true;\n'
        '\t}\n'
        '\n'
        '\tkern_return_t swap_kr = vm_swap_get(c_seg, f_offset, io_size);\n'
        '\tif (boosted) {\n'
        '\t\t__atomic_store_n(&self->iotier_override, prev_iotier, __ATOMIC_RELEASE);\n'
        '\t}\n'
        '\tif (swap_kr != KERN_SUCCESS) {',
        'vm_compressor C-13 scoped iotier boost',
    )
    vc_c = g15_xnu_dir / 'vm_compressor.c'
    vc_c.write_text(vc_src, encoding='utf-8')
    patch_vfs_overlay(j189_ov, {'vm_compressor.c': str(vc_c)})
    vc_ov_p = WORK / 'vm_compressor.overlay.json'
    vc_ov_p.write_text(json.dumps(j189_ov), encoding='utf-8')
    vc_cmd = strip_ubsan_and_fp(list(j189_cmd))
    vc_cmd[vc_cmd.index('-ivfsoverlay') + 1] = str(vc_ov_p)
    vc_obj = WORK / 'vm_compressor.o'
    vc_cmd[vc_cmd.index('-o') + 1] = str(vc_obj)
    ins_vc = vc_cmd.index('-o')
    vc_cmd = vc_cmd[:ins_vc] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + vc_cmd[ins_vc:]
    run(vc_cmd, 'compile-vm_compressor-g162ab', xnu_osfmk_cwd)
    assert_zero_fp(vc_obj, 'vm_compressor.o')
    _require(mod_init_size(vc_obj) == 0, 'vm_compressor mod_init != 0')
    assert_sym_parity(H38_WORK / 'vm_compressor.o', vc_obj, 'vm_compressor.o')
    record('vm_compressor.o', 'xnu-obj', vc_obj, ['patches/xnu/elden-swapin-io-priority.patch'])
    print('[PASS] 1g. vm_compressor.o (C-13 atomic prev_iotier save/restore, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 2. libShengUfs.a: ShengUfs.o + EldenAppleUsbXdci.o + EldenDwc3.o
    # ==================================================================
    ufs_ar_dir = WORK / 'ufs_ar'
    ufs_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGEB_WORK / 'ufs_ar/libShengUfs.a')], 'ufs-extract', ufs_ar_dir)
    ufs_src_dir = WORK / 'ufs_src'
    shutil.copytree(STAGEB_WORK / 'ufs_src', ufs_src_dir)
    # Surgical Goal 16.2A/B deltas onto StageB production ELDEN_DATA_STORE ufs_src (preserves RESET_FENCE_FROM_HALT + REBOOT_FENCE_DIAG)
    _rc_p = ufs_src_dir / 'RootCommands.h'
    _rc_t = _rc_p.read_text('utf-8')
    _rc_t = rep_once(
        _rc_t,
        '  if (dataBytes && direction != 1) cacheInvalidate (buffer ? buffer : slot.data, dataBytes);',
        '  if (dataBytes && direction != 1) {\n'
        '    const void *rxBuf = buffer ? buffer : slot.data;\n'
        '    const uintptr_t rxVa = reinterpret_cast<uintptr_t>(rxBuf);\n'
        '    if ((rxVa & 63U) == 0U && (dataBytes & 63U) == 0U) cacheInvalidate (rxBuf, dataBytes);\n'
        '    else cacheCivac (rxBuf, dataBytes);\n'
        '  }',
        'RootCommands.h 64B aligned dc ivac',
    )
    _rc_p.write_text(_rc_t, 'utf-8')

    _ec_p = ufs_src_dir / 'EldenUfsCompletion.inc'
    _ec_t = _ec_p.read_text('utf-8')
    _ec_t = rep_once(
        _ec_t,
        '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
        '        if(!read32(gHost.hc,0x58)){',
        '        for(unsigned w=0;w<50000u&&(read32(gHost.hc,0x58)||__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE));++w)IODelay(10);\n'
        '        if(!read32(gHost.hc,0x58)&&!__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE)){',
        'EldenUfsCompletion.inc halt draining checks gOutstanding',
    )
    _ec_t = rep_once(
        _ec_t,
        'nanoseconds_to_absolutetime(200000,&eldenUfsSpinTicks);',
        'nanoseconds_to_absolutetime(60000,&eldenUfsSpinTicks);',
        'EldenUfsCompletion.inc spin-us 200->60',
    )
    _ec_t = rep_once(
        _ec_t,
        'spin-us=200',
        'spin-us=60',
        'EldenUfsCompletion.inc log spin-us=60',
    )
    _ec_p.write_text(_ec_t, 'utf-8')

    # Wave C1 (C-15): kBounces 8->16 and conditional nativeSlotGive wakeup
    _nu_p = ufs_src_dir / 'NativeUfs.cpp'
    _nu_t = rep_once(
        _nu_p.read_text('utf-8'),
        'static constexpr unsigned kBounces=8;',
        'static constexpr unsigned kBounces=16;',
        'NativeUfs.cpp kBounces 8->16',
    )
    _nu_p.write_text(_nu_t, 'utf-8')
    _qp_p = ufs_src_dir / 'EldenQueuePrelude.inc'
    _qp_t = rep_once(
        _qp_p.read_text('utf-8'),
        'static void nativeSlotGive(const UfsSlot &slot){\n'
        '    IOLockLock(gHost.lock);queueApplyStopLocked();\n'
        '    (void)elden_ufs_pool_release(&gQueuePool,&slot.lease);\n'
        '    IOLockUnlock(gHost.lock);thread_wakeup((event_t)&gQueuePool);\n'
        '}',
        'static void nativeSlotGive(const UfsSlot &slot){\n'
        '    IOLockLock(gHost.lock);queueApplyStopLocked();\n'
        '    const bool hadWaiter=(gQueuePool.queued!=0u);\n'
        '    (void)elden_ufs_pool_release(&gQueuePool,&slot.lease);\n'
        '    IOLockUnlock(gHost.lock);\n'
        '    if(hadWaiter)thread_wakeup((event_t)&gQueuePool);\n'
        '}',
        'EldenQueuePrelude.inc conditional nativeSlotGive wakeup',
    )
    _qp_p.write_text(_qp_t, 'utf-8')

    _sd_p = ufs_src_dir / 'EldenSdamRecovery.inc'
    _sd_t = _sd_p.read_text('utf-8')
    _sd_t = rep_once(
        _sd_t,
        'extern "C" int elden_rtc_stop_for_reboot(void);',
        'extern "C" int elden_rtc_stop_for_reboot(void);\n'
        'extern "C" __attribute__((weak)) int elden_video_stop_for_reboot(void){return 0;}\n'
        'extern "C" __attribute__((weak)) int elden_audio_stop_for_reboot(void){return 0;}',
        'EldenSdamRecovery.inc weak video/audio stop decls',
    )
    _sd_t = rep_once(
        _sd_t,
        '  (void)elden_camera_stop_for_reboot();\n',
        '  (void)elden_video_stop_for_reboot();\n'
        '  (void)elden_audio_stop_for_reboot();\n'
        '  (void)elden_camera_stop_for_reboot();\n',
        'EldenSdamRecovery.inc call weak video/audio stop hooks',
    )
    _sd_t = rep_once(
        _sd_t,
        '  int derr=eldenUnmountMountPath("/private/var","apfs",true);',
        '  (void)eldenUnmountMountPath("/usr/lib","bindfs",true);\n'
        '  int derr=eldenUnmountMountPath("/private/var","apfs",true);',
        'EldenSdamRecovery.inc unmount /usr/lib overlay before /private/var',
    )
    _sd_t = rep_once(
        _sd_t,
        '  char line[160];snprintf(line,sizeof(line),"\\nELDEN_RECOVERY PANIC_WAIT session=%s seconds=180 route=sdam-v7\\n",gEldenSdam.session);eldenSdamLog(line);\n'
        '  do{eldenSmpPanicPet();elden_usb_panic_drain();__asm__ volatile("mrs %0,cntpct_el0":"=r"(now));IODelay(1000);}while(now-start<hz*180ULL);',
        '  unsigned earlyWdt=1u;\n'
        '  PE_parse_boot_argn("elden-early-wdt",&earlyWdt,sizeof(earlyWdt));\n'
        '  const uint64_t waitSec=(earlyWdt!=0u)?15ULL:180ULL;\n'
        '  char line[160];snprintf(line,sizeof(line),"\\nELDEN_RECOVERY PANIC_WAIT session=%s seconds=%llu early_wdt=%u route=sdam-v7\\n",gEldenSdam.session,(unsigned long long)waitSec,earlyWdt?1u:0u);eldenSdamLog(line);\n'
        '  do{eldenSmpPanicPet();elden_usb_panic_drain();__asm__ volatile("mrs %0,cntpct_el0":"=r"(now));IODelay(1000);}while(now-start<hz*waitSec);',
        'EldenSdamRecovery.inc 15s panic-wait cap when elden-early-wdt=1',
    )
    _sd_p.write_text(_sd_t, 'utf-8')
    shutil.copy2(MAIN / 'profiles/v91/sources/usb/Dwc3.c', ufs_src_dir / 'Dwc3.c')
    shutil.copy2(MAIN / 'profiles/v91/sources/usb/Dwc3.h', ufs_src_dir / 'Dwc3.h')

    ufs_ov = json.loads((STAGEB_WORK / 'ShengUfs.v5b.overlay.json').read_text('utf-8'))
    for r in ufs_ov.get('roots', []):
        ec = r.get('external-contents', '')
        for old_ufs_prefix in (
            '/efp-h39c-game-stageb/ufs_src/',
            '/stage7-fullstack-h39b-110g/ufs_src/',
        ):
            if old_ufs_prefix in ec:
                r['external-contents'] = ec.replace(old_ufs_prefix, '/stage7-fullstack-g162ab-stageb-110g/ufs_src/')
    ufs_ov_p = WORK / 'ShengUfs.overlay.json'
    ufs_ov_p.write_text(json.dumps(ufs_ov), 'utf-8')
    ufs_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeUfs.cpp'))
    ufs_cmd = strip_ubsan_and_fp(list(nres[str(ufs_idx)]['command']))
    ufs_cmd[ufs_cmd.index('-ivfsoverlay') + 1] = str(ufs_ov_p)
    new_ufs_o = WORK / 'ShengUfs.o'
    ufs_cmd[ufs_cmd.index('-o') + 1] = str(new_ufs_o)
    ins_u = ufs_cmd.index('-cc1') + 1
    ufs_cmd = ufs_cmd[:ins_u] + [
        *MACRO_PREFIX_FLAGS, '-D', 'ELDEN_DATA_STORE=1',
        '-I', str(ufs_src_dir), '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', str(MAIN / 'drivers/EldenPersistentData'), '-I', str(MAIN / 'drivers/EldenUfsQueue'),
        '-I', str(MAIN / 'drivers/EldenUfsQueue/upstream'), '-I', str(MAIN / 'drivers/EldenUfsStage2'), '-I', str(MAIN / 'drivers/EldenUfsIdle'),
        '-I', str(MAIN / 'drivers/EldenUfsWait'), '-I', str(MAIN / 'drivers/EldenSmmu'),
        '-I', str(MAIN / 'drivers/EldenStorageMedium'), '-I', str(STAGE6),
        '-I', str(MAIN / 'profiles/v91/sources/usb'),
        '-I', str(MAIN / 'drivers/EldenUsbXdci'), '-I', str(MAIN / 'drivers'), '-I', str(MAIN / 'package'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + ufs_cmd[ins_u:]
    ufs_cwd = CLEAN_BT_BASE / 'units/working/ShengUfs'
    run(ufs_cmd, 'compile-ShengUfs-g162ab', ufs_cwd if ufs_cwd.exists() else WORK)
    assert_zero_fp(new_ufs_o, 'ShengUfs.o')
    _require(mod_init_size(new_ufs_o) == mod_init_size(ufs_ar_dir / 'ShengUfs.o'), 'ShengUfs mod_init changed')
    assert_sym_parity(ufs_ar_dir / 'ShengUfs.o', new_ufs_o, 'ShengUfs.o')
    record('ShengUfs.o', 'libShengUfs.a', new_ufs_o, [
        'StageB ufs_src/NativeUfs.cpp (ELDEN_DATA_STORE + RESET_FENCE_FROM_HALT)',
        'StageB ufs_src/RootCommands.h + surgical 64B aligned dc ivac delta',
        'StageB ufs_src/EldenUfsCompletion.inc + surgical gOutstanding halt drain delta',
        'StageB ufs_src/EldenSdamRecovery.inc + surgical /usr/lib unmount & 15s elden-early-wdt panic-wait cap deltas',
    ])

    # EldenDwc3.o (job 583)
    dwc_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/Dwc3.c'))
    d3cmd = strip_ubsan_and_fp(list(nres[str(dwc_idx)]['command']))
    d3vi = d3cmd.index('-ivfsoverlay') + 1
    d3ov = json.loads(pathlib.Path(d3cmd[d3vi]).read_text('utf-8'))
    d3ov['fallthrough'] = True
    patch_vfs_overlay(d3ov, {
        'Dwc3.c': str(MAIN / 'profiles/v91/sources/usb/Dwc3.c'),
        'Dwc3.h': str(MAIN / 'profiles/v91/sources/usb/Dwc3.h'),
    })
    d3ov_p = WORK / 'Dwc3.overlay.json'
    d3ov_p.write_text(json.dumps(d3ov), 'utf-8')
    d3cmd[d3vi] = str(d3ov_p)
    new_dwc_o = WORK / 'EldenDwc3.o'
    d3cmd[d3cmd.index('-o') + 1] = str(new_dwc_o)
    ins_d3 = d3cmd.index('-cc1') + 1
    d3cmd = d3cmd[:ins_d3] + [*MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'profiles/v91/sources/usb'), '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + d3cmd[ins_d3:]
    run(d3cmd, 'compile-EldenDwc3-g162ab', gpu_cwd)
    assert_zero_fp(new_dwc_o, 'EldenDwc3.o')
    _require(mod_init_size(new_dwc_o) == 0, 'EldenDwc3 mod_init != 0')
    assert_sym_parity(ufs_ar_dir / 'EldenDwc3.o', new_dwc_o, 'EldenDwc3.o')
    record('EldenDwc3.o', 'libShengUfs.a', new_dwc_o, ['profiles/v91/sources/usb/Dwc3.c'])

    # EldenAppleUsbXdci.o (based on /EldenHidGlue.cpp job)
    hid_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/EldenHidGlue.cpp'))
    xcmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
    xvi = xcmd.index('-ivfsoverlay') + 1
    xov = json.loads(pathlib.Path(xcmd[xvi]).read_text('utf-8'))
    xov['fallthrough'] = True
    xdci_cpp = MAIN / 'drivers/EldenUsbXdci/EldenAppleUsbXdci.cpp'
    patch_vfs_overlay(xov, {'EldenHidGlue.cpp': str(xdci_cpp)})
    xov_p = WORK / 'EldenAppleUsbXdci.overlay.json'
    xov_p.write_text(json.dumps(xov), 'utf-8')
    xcmd[xvi] = str(xov_p)
    for i in range(len(xcmd) - 1, -1, -1):
        if xcmd[i].endswith('.cpp'):
            xcmd[i] = str(xdci_cpp)
            break
    raw_xdci_o = WORK / 'EldenAppleUsbXdci.raw.o'
    new_xdci_o = WORK / 'EldenAppleUsbXdci.o'
    xcmd[xcmd.index('-o') + 1] = str(raw_xdci_o)
    ins_x = xcmd.index('-cc1') + 1
    xcmd = xcmd[:ins_x] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'profiles/v91/sources/usb'),
        '-I', str(MAIN / 'drivers/EldenUsbXdci'),
        '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', str(MAIN / 'soc/sm8750/include'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + xcmd[ins_x:]
    run(xcmd, 'compile-EldenAppleUsbXdci-g162ab', disp_cwd)
    strip_mod_init_if_needed(raw_xdci_o, new_xdci_o, 'EldenAppleUsbXdci')
    assert_zero_fp(new_xdci_o, 'EldenAppleUsbXdci.o')
    assert_sym_parity(
        ufs_ar_dir / 'EldenAppleUsbXdci.o', new_xdci_o, 'EldenAppleUsbXdci.o',
        allow_added_undef={
            '_elden_smmu_usb_route_set_bank',
            '_elden_smmu_usb_route_set_slot',
            '_elden_smmu_usb_route_write_lock',
            '_elden_smmu_usb_route_write_unlock',
        },
    )
    record('EldenAppleUsbXdci.o', 'libShengUfs.a', new_xdci_o, ['drivers/EldenUsbXdci/EldenAppleUsbXdci.cpp'])

    new_ufs_ar = repack_archive(ufs_ar_dir, 'libShengUfs.a', {
        'ShengUfs.o': new_ufs_o,
        'EldenDwc3.o': new_dwc_o,
        'EldenAppleUsbXdci.o': new_xdci_o,
    }, 'libShengUfs-g162ab')
    print('[PASS] 2. libShengUfs.a rebuilt (ShengUfs + EldenDwc3 + EldenAppleUsbXdci, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 3. libNativeLegacyDisplay.late.a: NativeLegacyDisplay.late.o + EldenUserWaitProbe.o
    #    (extracted from STAGEB_WORK to preserve StageB v7 NativeHidInput.late.o)
    # ==================================================================
    disp_ar_dir = WORK / 'disp_ar'
    disp_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGEB_WORK / 'disp_ar/libNativeLegacyDisplay.late.a')], 'disp-extract', disp_ar_dir)
    disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))
    dcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
    dvi = dcmd.index('-ivfsoverlay') + 1
    dov = json.loads(pathlib.Path(dcmd[dvi]).read_text('utf-8'))
    dov['fallthrough'] = True
    src_disp = MAIN / 'profiles/v104-display-cache/sources'
    patch_vfs_overlay(dov, {
        'NativeLegacyDisplay.cpp': str(src_disp / 'NativeLegacyDisplay.cpp'),
        'OriginalLegacyFramebufferABI.h': str(MAIN / 'profiles/v91/native-build/extra/c03770f68027/OriginalLegacyFramebufferABI.h'),
        'EldenDpuSmmu.h': str(src_disp / 'EldenDpuSmmu.h'),
        'EldenDpuDirectScanout.h': str(src_disp / 'EldenDpuDirectScanout.h'),
        'NativeLatchSchedule.h': str(src_disp / 'NativeLatchSchedule.h'),
        'EldenDpuRefresh165.h': str(src_disp / 'EldenDpuRefresh165.h'),
        'EldenDpuMm0Vote.h': str(src_disp / 'EldenDpuMm0Vote.h'),
        'EldenDpuDarkVfp.h': str(src_disp / 'EldenDpuDarkVfp.h'),
    })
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
        '-I', str(src_disp), '-I', str(MAIN / 'profiles/v95-fbwc-pairs/sources'),
        '-I', str(MAIN / 'drivers/EldenDisplay'), '-I', str(MAIN / 'drivers/EldenFramebuffer'),
        '-I', str(MAIN / 'drivers/EldenGpu'), '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/units-failed-mdarwin2/working/EldenDisplayGlue',
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + dcmd[ins_d:]
    run(dcmd, 'compile-NativeLegacyDisplay-g162ab', gpu_cwd)
    strip_mod_init_if_needed(raw_disp_o, new_disp_o, 'NativeLegacyDisplay')
    assert_zero_fp(new_disp_o, 'NativeLegacyDisplay.late.o')
    assert_sym_parity(
        disp_ar_dir / 'NativeLegacyDisplay.late.o', new_disp_o, 'NativeLegacyDisplay.late.o',
        allow_added_undef={
            '_thread_set_thread_name',
            '_IOSimpleLockAlloc',
            '_IOSimpleLockFree',
            '_IOSimpleLockLockDisableInterrupt',
            '_IOSimpleLockUnlockEnableInterrupt',
            '_lck_spin_lock',
            '_lck_spin_unlock',
            '_IOLockAlloc',
            '_IOLockFree',
            '_IOLockLock',
            '_IOLockUnlock',
        },
    )
    record('NativeLegacyDisplay.late.o', 'libNativeLegacyDisplay.late.a', new_disp_o, [
        'profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp',
        'profiles/v104-display-cache/sources/EldenDpuRefresh165.h',
        'profiles/v104-display-cache/sources/EldenDpuMm0Vote.h',
        'profiles/v104-display-cache/sources/EldenDpuDarkVfp.h',
        'drivers/EldenFramebuffer/EldenPeriodEstimator.c',
        'drivers/EldenFramebuffer/EldenDisplay165HzPacing.c',
    ])

    # EldenUserWaitProbe.o (job 590)
    uwp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/EldenUserWaitProbe.c'))
    ucmd = strip_ubsan_and_fp(list(nres[str(uwp_idx)]['command']))
    uvi = ucmd.index('-ivfsoverlay') + 1
    uov = json.loads(pathlib.Path(ucmd[uvi]).read_text('utf-8'))
    uov['fallthrough'] = True
    patch_vfs_overlay(uov, {'EldenUserWaitProbe.c': str(MAIN / 'scripts/driver-patches/EldenUserWaitProbe.c')})
    uov_p = WORK / 'EldenUserWaitProbe.overlay.json'
    uov_p.write_text(json.dumps(uov), 'utf-8')
    ucmd[uvi] = str(uov_p)
    new_uwp_o = WORK / 'EldenUserWaitProbe.o'
    ucmd[ucmd.index('-o') + 1] = str(new_uwp_o)
    ins_uwp = ucmd.index('-cc1') + 1
    ucmd = ucmd[:ins_uwp] + [*MACRO_PREFIX_FLAGS, '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ucmd[ins_uwp:]
    run(ucmd, 'compile-EldenUserWaitProbe-g162ab', xnu_osfmk_cwd)
    assert_zero_fp(new_uwp_o, 'EldenUserWaitProbe.o')
    _require(mod_init_size(new_uwp_o) == 0, 'EldenUserWaitProbe mod_init != 0')
    assert_sym_parity(disp_ar_dir / 'EldenUserWaitProbe.o', new_uwp_o, 'EldenUserWaitProbe.o', allow_added_undef={'_clock_get_uptime', '_memcmp'})
    record('EldenUserWaitProbe.o', 'libNativeLegacyDisplay.late.a', new_uwp_o, ['scripts/driver-patches/EldenUserWaitProbe.c'])

    # NativeHidInput.late.o (Wave A T-03 + Wave C1 C-11: NotReady fast-fail, preserve 3x2ms IOSleep(2))
    hid_txt = (STAGEB_WORK / 'NativeHidInput.cpp').read_text('utf-8')
    _require('IOSleep(2)' in hid_txt and 'IODelay(100)' not in hid_txt,
             'StageB NativeHidInput.cpp expected non-busy IOSleep(2) without IODelay(100)')
    hid_txt = rep_once(
        hid_txt,
        'if(result!=kIOReturnNoMemory && result!=kIOReturnNotReady && result!=kIOReturnBusy)break;',
        'if(result!=kIOReturnNoMemory && result!=kIOReturnBusy)break;',
        'NativeHidInput.cpp NotReady fast-fail',
    )
    new_hid_src = WORK / 'NativeHidInput.cpp'
    new_hid_src.write_text(hid_txt, 'utf-8')
    hid_jidx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeHidInput.cpp'))
    hcmd_w1 = strip_ubsan_and_fp(list(nres[str(hid_jidx)]['command']))
    if '-ivfsoverlay' in hcmd_w1:
        hvi_w1 = hcmd_w1.index('-ivfsoverlay') + 1
        hov_w1 = json.loads(pathlib.Path(hcmd_w1[hvi_w1]).read_text('utf-8'))
        hov_w1['fallthrough'] = True
        hov_w1_p = WORK / 'NativeHidInput.w1c.overlay.json'
        hov_w1_p.write_text(json.dumps(hov_w1), 'utf-8')
        hcmd_w1[hvi_w1] = str(hov_w1_p)
    old_hsrc_w1 = next(x for x in hcmd_w1 if x.endswith('/NativeHidInput.cpp'))
    hcmd_w1[hcmd_w1.index(old_hsrc_w1)] = str(new_hid_src)
    raw_hid_o = WORK / 'NativeHidInput.raw.o'
    new_hid_o = WORK / 'NativeHidInput.late.o'
    hcmd_w1[hcmd_w1.index('-o') + 1] = str(raw_hid_o)
    ins_hw1 = hcmd_w1.index('-cc1') + 1
    hcmd_w1 = hcmd_w1[:ins_hw1] + [*MACRO_PREFIX_FLAGS, '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + hcmd_w1[ins_hw1:]
    run(hcmd_w1, 'compile-NativeHidInput-w1c', gpu_cwd)
    run([
        LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp',
        str(raw_hid_o), str(new_hid_o),
    ], 'late-NativeHidInput-w1c', WORK)
    assert_zero_fp(new_hid_o, 'NativeHidInput.late.o')
    _require(mod_init_size(new_hid_o) == 0, 'NativeHidInput.late.o mod_init != 0')
    hid_nm_w1 = subprocess.check_output([str(LLVM_NM), str(new_hid_o)], text=True)
    _require('_elden_pen_set_sink' in hid_nm_w1 and '__GLOBAL__sub_I_NativeHidInput.cpp' in hid_nm_w1,
             'NativeHidInput.late.o missing pen sink or static init')
    record('NativeHidInput.late.o', 'libNativeLegacyDisplay.late.a', new_hid_o, ['StageB NativeHidInput.cpp', 'drivers/EldenHidDelivery/SourcePatch.py'])

    # Wave C1 (Option B): EldenNvtRuntime.o
    rt_txt_w = rep_once(
        (H37D_WORK / 'EldenTouchRuntime.cpp').read_text('utf-8'),
        'if(frame.count>0||pen_active||irq==0u||irq!=last_irq){',
        'if(frame.count>0||pen_active||(tl_state.armed&&irq==0u)||irq!=last_irq){',
        'EldenTouchRuntime.cpp Option B armed irq gate',
    )
    rt_cpp_w = WORK / 'EldenTouchRuntime.cpp'
    rt_cpp_w.write_text(rt_txt_w, 'utf-8')
    rt_cmd_w = strip_ubsan_and_fp(list(nres[str(hid_jidx)]['command']))
    rt_vi_w = rt_cmd_w.index('-ivfsoverlay') + 1
    rt_ov_w = json.loads(pathlib.Path(rt_cmd_w[rt_vi_w]).read_text('utf-8'))
    rt_ov_w['fallthrough'] = True
    patch_vfs_overlay(rt_ov_w, {'NativeHidInput.cpp': str(rt_cpp_w)})
    rt_ov_pw = WORK / 'EldenNvtRuntime.overlay.json'
    rt_ov_pw.write_text(json.dumps(rt_ov_w), 'utf-8')
    rt_cmd_w[rt_vi_w] = str(rt_ov_pw)
    for i in range(len(rt_cmd_w) - 1, -1, -1):
        if rt_cmd_w[i].endswith('/NativeHidInput.cpp'):
            rt_cmd_w[i] = str(rt_cpp_w)
            break
    raw_nvt_rt_o = WORK / 'EldenNvtRuntime.raw.o'
    new_nvt_rt_o = WORK / 'EldenNvtRuntime.o'
    rt_cmd_w[rt_cmd_w.index('-o') + 1] = str(raw_nvt_rt_o)
    ins_rtw = rt_cmd_w.index('-cc1') + 1
    rt_cmd_w = rt_cmd_w[:ins_rtw] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenPen'),
        '-I', str(MAIN / 'drivers/EldenNvt36536'),
        '-I', str(MAIN / 'drivers/EldenSmmu'),
        '-I', str(MAIN / 'drivers/EldenWake'),
        '-I', str(MAIN / 'profiles/v91/reconstruction/cores/QcomGeniSpi'),
        '-I', str(MAIN / 'package'),
        '-I', str(MAIN / 'soc/sm8750/include'),
        '-I', str(CLEAN_BT_BASE / 'nvt'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + rt_cmd_w[ins_rtw:]
    run(rt_cmd_w, 'compile-EldenNvtRuntime-g162ab', gpu_cwd)
    strip_mod_init_if_needed(raw_nvt_rt_o, new_nvt_rt_o, 'EldenNvtRuntime')
    assert_zero_fp(new_nvt_rt_o, 'EldenNvtRuntime.o')
    _require(mod_init_size(new_nvt_rt_o) == 0, 'EldenNvtRuntime.o mod_init != 0')
    assert_sym_parity(disp_ar_dir / 'EldenNvtRuntime.o', new_nvt_rt_o, 'EldenNvtRuntime.o')
    record('EldenNvtRuntime.o', 'libNativeLegacyDisplay.late.a', new_nvt_rt_o, ['H37D EldenTouchRuntime.cpp', 'drivers/EldenNvt36536/Runtime.cpp'])

    # Wave C1 (C-02): EldenNvtGeni.o (ncap job 599)
    geni_cmd = strip_ubsan_and_fp(list(nres['599']['command']))
    geni_vi = geni_cmd.index('-ivfsoverlay') + 1
    geni_ov = json.loads(pathlib.Path(geni_cmd[geni_vi]).read_text('utf-8'))
    geni_ov['fallthrough'] = True
    patch_vfs_overlay(geni_ov, {
        'GeniSpi.c': str(MAIN / 'profiles/v91/reconstruction/cores/QcomGeniSpi/GeniSpi.c'),
        'GeniSpi.h': str(MAIN / 'profiles/v91/reconstruction/cores/QcomGeniSpi/GeniSpi.h'),
    })
    geni_ov_p = WORK / 'EldenNvtGeni.overlay.json'
    geni_ov_p.write_text(json.dumps(geni_ov), 'utf-8')
    geni_cmd[geni_vi] = str(geni_ov_p)
    new_geni_o = WORK / 'EldenNvtGeni.o'
    geni_cmd[geni_cmd.index('-o') + 1] = str(new_geni_o)
    ins_gn = geni_cmd.index('-cc1') + 1
    geni_cmd = geni_cmd[:ins_gn] + [
        *MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'profiles/v91/reconstruction/cores/QcomGeniSpi'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + geni_cmd[ins_gn:]
    run(geni_cmd, 'compile-EldenNvtGeni-g162ab', gpu_cwd)
    assert_zero_fp(new_geni_o, 'EldenNvtGeni.o')
    _require(mod_init_size(new_geni_o) == 0, 'EldenNvtGeni.o mod_init != 0')
    assert_sym_parity(disp_ar_dir / 'EldenNvtGeni.o', new_geni_o, 'EldenNvtGeni.o')
    record('EldenNvtGeni.o', 'libNativeLegacyDisplay.late.a', new_geni_o, ['profiles/v91/reconstruction/cores/QcomGeniSpi/GeniSpi.c'])

    # Wave C1 (C-11): EldenHidGlue.o (publishLock)
    hidg_ov = json.loads((H36D_WORK / 'EldenHidGlue.overlay.json').read_text('utf-8'))
    patch_vfs_overlay(hidg_ov, {'EldenHidGlue.cpp': str(MAIN / 'scripts/driver-patches/EldenHidGlue.cpp')})
    hidg_ov_p = WORK / 'EldenHidGlue.overlay.json'
    hidg_ov_p.write_text(json.dumps(hidg_ov), 'utf-8')
    hidg_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/EldenHidGlue.cpp'))
    hidg_cmd = strip_ubsan_and_fp(list(nres[str(hidg_idx)]['command']))
    hidg_cmd[hidg_cmd.index('-ivfsoverlay') + 1] = str(hidg_ov_p)
    new_hidg_o = WORK / 'EldenHidGlue.o'
    hidg_cmd[hidg_cmd.index('-o') + 1] = str(new_hidg_o)
    ins_hg = hidg_cmd.index('-cc1') + 1
    hidg_cmd = hidg_cmd[:ins_hg] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'scripts/driver-patches'),
        '-I', str(MAIN / 'drivers/EldenNvt36536'),
        '-I', str(MAIN / 'drivers/EldenPen'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + hidg_cmd[ins_hg:]
    run(hidg_cmd, 'compile-EldenHidGlue-g162ab', gpu_cwd)
    assert_zero_fp(new_hidg_o, 'EldenHidGlue.o')
    _require(mod_init_size(new_hidg_o) == mod_init_size(disp_ar_dir / 'EldenHidGlue.o'), 'EldenHidGlue mod_init changed')
    assert_sym_parity(disp_ar_dir / 'EldenHidGlue.o', new_hidg_o, 'EldenHidGlue.o', allow_added_undef={'_elden_cpu_governor_wake_touch'})
    record('EldenHidGlue.o', 'libNativeLegacyDisplay.late.a', new_hidg_o, ['scripts/driver-patches/EldenHidGlue.cpp'])

    # Wave C1 (C-09a): EldenWifiFirmwareCheck.o (ncap job 606)
    fwc_cmd = strip_ubsan_and_fp(list(nres['606']['command']))
    fwc_vi = fwc_cmd.index('-ivfsoverlay') + 1
    fwc_ov = json.loads(pathlib.Path(fwc_cmd[fwc_vi]).read_text('utf-8'))
    fwc_ov['fallthrough'] = True
    patch_vfs_overlay(fwc_ov, {'FirmwareCheck.cpp': str(MAIN / 'drivers/EldenWifi/FirmwareCheck.cpp')})
    fwc_ov_p = WORK / 'EldenWifiFirmwareCheck.overlay.json'
    fwc_ov_p.write_text(json.dumps(fwc_ov), 'utf-8')
    fwc_cmd[fwc_vi] = str(fwc_ov_p)
    new_fwc_o = WORK / 'EldenWifiFirmwareCheck.o'
    fwc_cmd[fwc_cmd.index('-o') + 1] = str(new_fwc_o)
    ins_fwc = fwc_cmd.index('-cc1') + 1
    fwc_cmd = fwc_cmd[:ins_fwc] + [
        *MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'drivers/EldenWifi'),
        '-I', str(MAIN / 'soc/sm8750/include'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + fwc_cmd[ins_fwc:]
    run(fwc_cmd, 'compile-EldenWifiFirmwareCheck-g162ab', gpu_cwd)
    assert_zero_fp(new_fwc_o, 'EldenWifiFirmwareCheck.o')
    _require(mod_init_size(new_fwc_o) == 0, 'EldenWifiFirmwareCheck mod_init != 0')
    assert_sym_parity(disp_ar_dir / 'EldenWifiFirmwareCheck.o', new_fwc_o, 'EldenWifiFirmwareCheck.o', allow_added_undef={'_kernel_thread_start_priority', '_strlen', '_strnstr'})
    record('EldenWifiFirmwareCheck.o', 'libNativeLegacyDisplay.late.a', new_fwc_o, ['drivers/EldenWifi/FirmwareCheck.cpp'])

    new_disp_ar = repack_archive(disp_ar_dir, 'libNativeLegacyDisplay.late.a', {
        'NativeLegacyDisplay.late.o': new_disp_o,
        'EldenUserWaitProbe.o': new_uwp_o,
        'NativeHidInput.late.o': new_hid_o,
        'EldenNvtRuntime.o': new_nvt_rt_o,
        'EldenNvtGeni.o': new_geni_o,
        'EldenHidGlue.o': new_hidg_o,
        'EldenWifiFirmwareCheck.o': new_fwc_o,
    }, 'libNativeLegacyDisplay-g162ab')
    print('[PASS] 3. libNativeLegacyDisplay.late.a rebuilt (7 objs incl. Option B, C-02, C-11, C-09a, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 4. libEldenAdspRuntime.a: AdspProbe.o + FatVolume.o
    # ==================================================================
    adsp_ar_dir = WORK / 'adsp_ar'
    adsp_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(REC_WORK / 'archives/adsp_ar/libEldenAdspRuntime.a')], 'adsp-extract', adsp_ar_dir)
    # Use AdspChannelSource.derive() so AdspProbe.o retains _elden_adsp_channel_{close,epoch,status}
    adsp_cs_mod = load_py_mod('adsp_cs_g162ab', MAIN / 'drivers/EldenMotion/AdspChannelSource.py')
    adsp_data, _ = adsp_cs_mod.derive()
    adsp_gen = WORK / 'adsp_gen'
    adsp_gen.mkdir()
    for fname, txt in adsp_data.items():
        (adsp_gen / fname).write_text(txt, encoding='utf-8')
    adsp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/AdspProbe.cpp'))
    acmd = strip_ubsan_and_fp(list(nres[str(adsp_idx)]['command']))
    avi = acmd.index('-ivfsoverlay') + 1
    aov = json.loads(pathlib.Path(acmd[avi]).read_text('utf-8'))
    aov['fallthrough'] = True
    patch_vfs_overlay(aov, {fname: str(adsp_gen / fname) for fname in adsp_data})
    aov_p = WORK / 'AdspProbe.overlay.json'
    aov_p.write_text(json.dumps(aov), 'utf-8')
    acmd[avi] = str(aov_p)
    raw_adsp_o = WORK / 'AdspProbe.raw.o'
    new_adsp_o = WORK / 'AdspProbe.o'
    acmd[acmd.index('-o') + 1] = str(raw_adsp_o)
    ins_a = acmd.index('-cc1') + 1
    acmd = acmd[:ins_a] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(adsp_gen), '-I', str(MAIN / 'drivers/EldenMotion'), '-I', str(MAIN / 'drivers/EldenPmicGlink'),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + acmd[ins_a:]
    run(acmd, 'compile-AdspProbe-g162ab', pmic_cwd)
    strip_mod_init_if_needed(raw_adsp_o, new_adsp_o, 'AdspProbe')
    assert_zero_fp(new_adsp_o, 'AdspProbe.o')
    assert_sym_parity(adsp_ar_dir / 'AdspProbe.o', new_adsp_o, 'AdspProbe.o')
    record('AdspProbe.o', 'libEldenAdspRuntime.a', new_adsp_o, ['drivers/EldenPmicGlink/AdspProbe.cpp', 'drivers/EldenMotion/AdspChannelSource.py'])

    fv_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/FatVolume.c'))
    fcmd = strip_ubsan_and_fp(list(nres[str(fv_idx)]['command']))
    fvi = fcmd.index('-ivfsoverlay') + 1
    fov = json.loads(pathlib.Path(fcmd[fvi]).read_text('utf-8'))
    fov['fallthrough'] = True
    patch_vfs_overlay(fov, {'FatVolume.c': str(MAIN / 'drivers/EldenPmicGlink/FatVolume.c')})
    fov_p = WORK / 'FatVolume.overlay.json'
    fov_p.write_text(json.dumps(fov), 'utf-8')
    fcmd[fvi] = str(fov_p)
    new_fv_o = WORK / 'FatVolume.o'
    fcmd[fcmd.index('-o') + 1] = str(new_fv_o)
    ins_fv = fcmd.index('-cc1') + 1
    fcmd = fcmd[:ins_fv] + [*MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'drivers/EldenPmicGlink'), '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + fcmd[ins_fv:]
    run(fcmd, 'compile-FatVolume-g162ab', pmic_cwd)
    assert_zero_fp(new_fv_o, 'FatVolume.o')
    _require(mod_init_size(new_fv_o) == 0, 'FatVolume mod_init != 0')
    assert_sym_parity(adsp_ar_dir / 'FatVolume.o', new_fv_o, 'FatVolume.o')
    record('FatVolume.o', 'libEldenAdspRuntime.a', new_fv_o, ['drivers/EldenPmicGlink/FatVolume.c'])

    new_adsp_ar = repack_archive(adsp_ar_dir, 'libEldenAdspRuntime.a', {
        'AdspProbe.o': new_adsp_o,
        'FatVolume.o': new_fv_o,
    }, 'libEldenAdspRuntime-g162ab')
    print('[PASS] 4. libEldenAdspRuntime.a rebuilt (AdspProbe + FatVolume, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 5. libEldenPmicClient.a: BatteryRuntime.late.o (hold temp-cache skip), ChargePolicy.o,
    #    CpuPerfSurvey.o, EldenChargerEfccFsm.o, EldenTsensLevel.late.o, Policy.o, PmicClient.o
    # ==================================================================
    pmic_ar_dir = WORK / 'pmic_ar'
    pmic_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGEB_WORK / 'pmic_ar/libEldenPmicClient.a')], 'pmic-extract', pmic_ar_dir)
    src_pmic_dir = MAIN / 'drivers/EldenPmicGlink'
    therm_dir = MAIN / 'drivers/EldenThermal'
    utherm_dir = MAIN / 'drivers/EldenUsbThermal'
    wifi_repo_dir = MAIN / 'drivers/EldenWifi'

    pmic_src_dir = WORK / 'pmic_src'
    pmic_src_dir.mkdir()
    for _hdr in src_pmic_dir.glob('*.h'):
        shutil.copy2(_hdr, pmic_src_dir / _hdr.name)
    for _hdr in utherm_dir.glob('*.h'):
        if not (pmic_src_dir / _hdr.name).exists():
            shutil.copy2(_hdr, pmic_src_dir / _hdr.name)
    w28e1_pmic_src = pathlib.Path('/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc/kernel/pmic_src')
    if w28e1_pmic_src.exists():
        for _hf in w28e1_pmic_src.glob('*.h'):
            if not (pmic_src_dir / _hf.name).exists():
                shutil.copy2(_hf, pmic_src_dir / _hf.name)
    for _mk in ('VerificationSource', 'WindowSource', 'LinkSource', 'PdHighIclSource', 'PdStartupSource', 'BatteryAdmissionSource'):
        sys.modules.pop(_mk, None)
    sys.path.insert(0, str(src_pmic_dir))
    _ls = load_py_mod('LinkSource', src_pmic_dir / 'LinkSource.py')
    _ph = load_py_mod('PdHighIclSource', src_pmic_dir / 'PdHighIclSource.py')
    (pmic_src_dir / 'ChargePolicy.h').write_bytes(_ls.header())
    (pmic_src_dir / 'PmicClient.cpp').write_bytes(_ph.client())
    shutil.copy2(src_pmic_dir / 'ChargePolicy.c', pmic_src_dir / 'ChargePolicy.c')
    shutil.copy2(src_pmic_dir / 'EldenChargerEfccFsm.c', pmic_src_dir / 'EldenChargerEfccFsm.c')

    def compile_pmic_job(job_suffix: str, src_path: pathlib.Path, out_o: pathlib.Path, label: str, extra_incs: list[pathlib.Path], extra_defs: list[str] | None = None, strip_init: bool = False) -> None:
        jidx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith(job_suffix))
        cmd = strip_ubsan_and_fp(list(nres[str(jidx)]['command']))
        vi = cmd.index('-ivfsoverlay') + 1
        ov = json.loads(pathlib.Path(cmd[vi]).read_text('utf-8'))
        ov['fallthrough'] = True
        repl = {p.name: str(p) for p in pmic_src_dir.iterdir() if p.is_file()}
        repl[src_path.name] = str(src_path)
        for p in therm_dir.glob('*.h'):
            repl[p.name] = str(p)
        patch_vfs_overlay(ov, repl)
        ov_p = WORK / f'{label}.overlay.json'
        ov_p.write_text(json.dumps(ov), 'utf-8')
        cmd[vi] = str(ov_p)
        for i in range(len(cmd) - 1, -1, -1):
            if cmd[i].endswith(('.c', '.cpp')) and not cmd[i].startswith('-'):
                cmd[i] = str(src_path)
                break
        target_o = WORK / f'{label}.raw.o' if strip_init else out_o
        cmd[cmd.index('-o') + 1] = str(target_o)
        ins = cmd.index('-cc1') + 1
        flags = [*MACRO_PREFIX_FLAGS, *(extra_defs or [])]
        for inc in extra_incs:
            flags += ['-I', str(inc)]
        flags += ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float']
        cmd = cmd[:ins] + flags + cmd[ins:]
        run(cmd, label, pmic_cwd)
        if strip_init:
            strip_mod_init_if_needed(target_o, out_o, label)
        assert_zero_fp(out_o, out_o.name)

    cshim_dir = WORK / 'cshim'
    cshim_dir.mkdir(exist_ok=True)
    (cshim_dir / 'string.h').write_text(
        '#pragma once\n#include <stddef.h>\n'
        'void *memset(void *, int, size_t);\n'
        'void *memcpy(void *, const void *, size_t);\n'
        'int memcmp(const void *, const void *, size_t);\n'
        'int strcmp(const char *, const char *);\n'
        'size_t strlen(const char *);\n',
        encoding='utf-8',
    )
    pmic_incs = [pmic_src_dir, src_pmic_dir, therm_dir, utherm_dir, wifi_repo_dir, MAIN / 'drivers/EldenPmicTransport', MAIN / 'soc/sm8750/include']
    new_pmic_o = WORK / 'PmicClient.o'
    compile_pmic_job('/PmicClient.cpp', pmic_src_dir / 'PmicClient.cpp', new_pmic_o, 'compile-PmicClient-g162ab', pmic_incs, ['-DELDEN_BATTERY_RUNTIME=1'])
    assert_sym_parity(pmic_ar_dir / 'PmicClient.o', new_pmic_o, 'PmicClient.o', allow_added_undef={'_thread_set_thread_name', '_kernel_thread_start_priority'})
    record('PmicClient.o', 'libEldenPmicClient.a', new_pmic_o, ['drivers/EldenPmicGlink/PdHighIclSource.py', 'soc/sm8750/include/EldenAdcResources.h'])

    new_bat_o = WORK / 'BatteryRuntime.late.o'
    compile_pmic_job('/BatteryRuntime.cpp', src_pmic_dir / 'BatteryRuntime.cpp', new_bat_o, 'compile-BatteryRuntime-g162ab', pmic_incs, ['-DELDEN_BATTERY_RUNTIME=1'], strip_init=True)
    assert_sym_parity(pmic_ar_dir / 'BatteryRuntime.late.o', new_bat_o, 'BatteryRuntime.late.o')
    # Verify transient hold path inside _elden_battery_runtime_update does NOT clear temperatureCache
    bat_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', '-r', str(new_bat_o)], text=True)
    upd_idx = bat_dis.find('<_elden_battery_runtime_update>:')
    _require(upd_idx >= 0, 'BatteryRuntime.late.o missing _elden_battery_runtime_update')
    upd_end = bat_dis.find('\n<_', upd_idx + 1)
    upd_asm = bat_dis[upd_idx:upd_end if upd_end > 0 else len(bat_dis)]
    # Between _elden_battery_gate_update and __ZN12EldenBattery11unavailableEji (the if(rc) hold block)
    gate_pos = upd_asm.find('_elden_battery_gate_update')
    unav_pos = upd_asm.find('__ZN12EldenBattery11unavailableEji')
    _require(0 <= gate_pos < unav_pos, 'BatteryRuntime.late.o hold block markers not found')
    hold_asm = upd_asm[gate_pos:unav_pos]
    _require('temperatureCacheE' not in hold_asm, 'BatteryRuntime.late.o hold path still clears temperatureCache!')
    record('BatteryRuntime.late.o', 'libEldenPmicClient.a', new_bat_o, ['drivers/EldenPmicGlink/BatteryRuntime.cpp'])

    new_cp_o = WORK / 'ChargePolicy.o'
    compile_pmic_job('/ChargePolicy.c', pmic_src_dir / 'ChargePolicy.c', new_cp_o, 'compile-ChargePolicy-g162ab', pmic_incs + [cshim_dir])
    _require(mod_init_size(new_cp_o) == 0, 'ChargePolicy mod_init != 0')
    assert_sym_parity(pmic_ar_dir / 'ChargePolicy.o', new_cp_o, 'ChargePolicy.o', allow_added_undef={'_memset'})
    record('ChargePolicy.o', 'libEldenPmicClient.a', new_cp_o, ['drivers/EldenPmicGlink/ChargePolicy.c'])

    new_efcc_o = WORK / 'EldenChargerEfccFsm.o'
    compile_pmic_job('/ChargePolicy.c', pmic_src_dir / 'EldenChargerEfccFsm.c', new_efcc_o, 'compile-EldenChargerEfccFsm-g162ab', pmic_incs)
    _require(mod_init_size(new_efcc_o) == 0, 'EldenChargerEfccFsm mod_init != 0')
    assert_sym_parity(pmic_ar_dir / 'EldenChargerEfccFsm.o', new_efcc_o, 'EldenChargerEfccFsm.o')
    record('EldenChargerEfccFsm.o', 'libEldenPmicClient.a', new_efcc_o, ['drivers/EldenPmicGlink/EldenChargerEfccFsm.c'])

    new_pol_o = WORK / 'Policy.o'
    compile_pmic_job('/Policy.c', utherm_dir / 'Policy.c', new_pol_o, 'compile-UsbThermalPolicy-g162ab', pmic_incs)
    _require(mod_init_size(new_pol_o) == 0, 'Policy mod_init != 0')
    assert_sym_parity(pmic_ar_dir / 'Policy.o', new_pol_o, 'Policy.o')
    record('Policy.o', 'libEldenPmicClient.a', new_pol_o, ['drivers/EldenUsbThermal/Policy.c'])

    new_tsens_o = WORK / 'EldenTsensLevel.late.o'
    compile_pmic_job('/BatteryRuntime.cpp', therm_dir / 'EldenTsensLevel.cpp', new_tsens_o, 'compile-EldenTsensLevel-g162ab', pmic_incs, strip_init=True)
    assert_sym_parity(
        pmic_ar_dir / 'EldenTsensLevel.late.o', new_tsens_o, 'EldenTsensLevel.late.o',
        allow_added_undef={'_elden_thermal_seq'},
    )
    record('EldenTsensLevel.late.o', 'libEldenPmicClient.a', new_tsens_o, ['drivers/EldenThermal/EldenTsensLevel.h', 'drivers/EldenThermal/EldenTsensLevel.cpp', 'soc/sm8750/include/EldenAdcResources.h'])

    # CpuPerfSurvey.o (FRESH GovernorSource.policy() + GovernorControl.h + RuntimeFull8Core.inc)
    gov_mod = load_py_mod('gov_src_g162ab', MAIN / 'drivers/EldenCpuPower/GovernorSource.py')
    cpupower_dir = WORK / 'cpupower'
    shutil.copytree(H36D_WORK / 'cpupower', cpupower_dir)
    (cpupower_dir / 'EldenCpuFreqPolicy.h').write_bytes(gov_mod.policy())
    shutil.copy2(MAIN / 'drivers/EldenCpuPower/GovernorControl.h', cpupower_dir / 'GovernorControl.h')
    shutil.copy2(MAIN / 'drivers/EldenCpuPower/MemlatPolicy.h', cpupower_dir / 'MemlatPolicy.h')
    cps_cpp = cpupower_dir / 'CpuPerfSurvey.cpp'
    cps_txt = cps_cpp.read_text('utf-8')
    gov_start = cps_txt.index('/* SPDX-License-Identifier: BSD-2-Clause-Patent */\n/* Continuous 8-core SM8750P SCMI load-aware DVFS governor')
    gov_end = cps_txt.index('\nstatic void worker(void *,wait_result_t){', gov_start)
    cps_txt = cps_txt[:gov_start] + (MAIN / 'drivers/EldenCpuPower/RuntimeFull8Core.inc').read_text('utf-8') + '\n' + cps_txt[gov_end:]
    cps_cpp.write_text(cps_txt, 'utf-8')
    cps_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/CpuPerfSurvey.cpp'))
    cps_cmd = strip_ubsan_and_fp(list(nres[str(cps_idx)]['command']))
    cvi = cps_cmd.index('-ivfsoverlay') + 1
    cov = json.loads(pathlib.Path(cps_cmd[cvi]).read_text('utf-8'))
    cov['fallthrough'] = True
    patch_vfs_overlay(cov, {p.name: str(p) for p in cpupower_dir.iterdir() if p.is_file() and p.suffix in ('.cpp', '.h')})
    cov_p = WORK / 'CpuPerfSurvey.overlay.json'
    cov_p.write_text(json.dumps(cov), 'utf-8')
    cps_cmd[cvi] = str(cov_p)
    for i in range(len(cps_cmd) - 1, -1, -1):
        if cps_cmd[i].endswith('/CpuPerfSurvey.cpp'):
            cps_cmd[i] = str(cps_cpp)
            break
    new_cps_o = WORK / 'CpuPerfSurvey.o'
    cps_cmd[cps_cmd.index('-o') + 1] = str(new_cps_o)
    ins_cp = cps_cmd.index('-cc1') + 1
    cps_cmd = cps_cmd[:ins_cp] + [
        *MACRO_PREFIX_FLAGS, '-I', str(cpupower_dir), '-I', str(MAIN / 'drivers/EldenCpuPower'),
        '-I', str(therm_dir), '-I', str(MAIN / 'drivers/EldenGpu/upstream'),
    ] + cps_cmd[ins_cp:]
    ins_cpo = cps_cmd.index('-o')
    cps_cmd = cps_cmd[:ins_cpo] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float'] + cps_cmd[ins_cpo:]
    run(cps_cmd, 'compile-CpuPerfSurvey-g162ab', pmic_cwd)
    assert_zero_fp(new_cps_o, 'CpuPerfSurvey.o')
    _require(mod_init_size(new_cps_o) == 0, 'CpuPerfSurvey mod_init != 0')
    cps_dis = subprocess.check_output([str(LLVM_OBJDUMP), '-d', '-r', str(new_cps_o)], text=True)
    bad_calls = [ln.strip() for ln in cps_dis.splitlines() if re.search(r'\b(bl|b)\b.*_elden_thermal_(now|info|seq)', ln)]
    _require(not bad_calls, f'CpuPerfSurvey.o branches into thermal data symbol: {bad_calls[:5]}')
    record('CpuPerfSurvey.o', 'libEldenPmicClient.a', new_cps_o, [
        'drivers/EldenCpuPower/GovernorControl.h',
        'drivers/EldenCpuPower/RuntimeFull8Core.inc',
    ])

    # Wave C1 (X-03): BatterySnapshot.o (ncap job 554)
    new_bsnap_o = WORK / 'BatterySnapshot.o'
    compile_pmic_job('/BatterySnapshot.c', src_pmic_dir / 'BatterySnapshot.c', new_bsnap_o, 'compile-BatterySnapshot-g162ab', pmic_incs + [cshim_dir])
    _require(mod_init_size(new_bsnap_o) == 0, 'BatterySnapshot mod_init != 0')
    assert_sym_parity(pmic_ar_dir / 'BatterySnapshot.o', new_bsnap_o, 'BatterySnapshot.o', allow_added_undef={'_memset'})
    record('BatterySnapshot.o', 'libEldenPmicClient.a', new_bsnap_o, ['drivers/EldenPmicGlink/BatterySnapshot.c'])

    # Wave C1 (C-14): EldenTsensProbe.o (100ms cache + <=5x IOSleep(1))
    ts_cmd = strip_ubsan_and_fp(list(nres[str(hid_jidx)]['command']))
    if '-ivfsoverlay' in ts_cmd:
        tvi = ts_cmd.index('-ivfsoverlay') + 1
        tov = json.loads(pathlib.Path(ts_cmd[tvi]).read_text('utf-8'))
        tov['fallthrough'] = True
        tov_p = WORK / 'EldenTsensProbe.overlay.json'
        tov_p.write_text(json.dumps(tov), 'utf-8')
        ts_cmd[tvi] = str(tov_p)
    for idx_c in range(len(ts_cmd) - 1, -1, -1):
        if ts_cmd[idx_c].endswith('/NativeHidInput.cpp'):
            ts_cmd[idx_c] = str(therm_dir / 'EldenTsensProbe.cpp')
            break
    new_ts_probe_o = WORK / 'EldenTsensProbe.o'
    ts_cmd[ts_cmd.index('-o') + 1] = str(new_ts_probe_o)
    ins_ts = ts_cmd.index('-cc1') + 1
    ts_cmd = ts_cmd[:ins_ts] + [
        *MACRO_PREFIX_FLAGS, '-I', str(therm_dir),
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + ts_cmd[ins_ts:]
    run(ts_cmd, 'compile-EldenTsensProbe-g162ab', disp_cwd)
    assert_zero_fp(new_ts_probe_o, 'EldenTsensProbe.o')
    _require(mod_init_size(new_ts_probe_o) == 0, 'EldenTsensProbe mod_init != 0')
    assert_sym_parity(
        pmic_ar_dir / 'EldenTsensProbe.o', new_ts_probe_o, 'EldenTsensProbe.o',
        allow_added_undef={'_mach_absolute_time', '_absolutetime_to_nanoseconds', '_IOSleep'},
    )
    record('EldenTsensProbe.o', 'libEldenPmicClient.a', new_ts_probe_o, ['drivers/EldenThermal/EldenTsensProbe.cpp'])

    # Wave C1 (X-03 + C-18): ProtectionRuntime.o (ncap job 563)
    new_prot_o = WORK / 'ProtectionRuntime.o'
    compile_pmic_job('/ProtectionRuntime.cpp', utherm_dir / 'ProtectionRuntime.cpp', new_prot_o, 'compile-ProtectionRuntime-g162ab', pmic_incs)
    _require(mod_init_size(new_prot_o) == 0, 'ProtectionRuntime mod_init != 0')
    assert_sym_parity(pmic_ar_dir / 'ProtectionRuntime.o', new_prot_o, 'ProtectionRuntime.o')
    record('ProtectionRuntime.o', 'libEldenPmicClient.a', new_prot_o, ['drivers/EldenUsbThermal/ProtectionRuntime.cpp'])

    new_pmic_ar = repack_archive(pmic_ar_dir, 'libEldenPmicClient.a', {
        'PmicClient.o': new_pmic_o,
        'BatteryRuntime.late.o': new_bat_o,
        'BatterySnapshot.o': new_bsnap_o,
        'ChargePolicy.o': new_cp_o,
        'EldenChargerEfccFsm.o': new_efcc_o,
        'Policy.o': new_pol_o,
        'EldenTsensLevel.late.o': new_tsens_o,
        'EldenTsensProbe.o': new_ts_probe_o,
        'ProtectionRuntime.o': new_prot_o,
        'CpuPerfSurvey.o': new_cps_o,
    }, 'libEldenPmicClient-g162ab')
    print('[PASS] 5. libEldenPmicClient.a rebuilt (10 objs incl. X-03/C-14/C-18/C-09a, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 6. libEldenBluetooth.a: BtBridge.o, NativeHost.o, UartPlatform.o, WcnPowerNative.o
    # ==================================================================
    bt_ar_dir = WORK / 'bt_ar'
    bt_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGEB_WORK / 'bt_ar/libEldenBluetooth.a')], 'bt-extract', bt_ar_dir)
    bt_dir = MAIN / 'drivers/EldenBluetooth'

    def compile_bt_unit(unit_name: str, repl_files: dict[str, pathlib.Path], out_o: pathlib.Path, label: str, extra_incs: list[pathlib.Path] | None = None) -> None:
        row = unit_res['units'][unit_name]
        cmd = strip_ubsan_and_fp(list(row['command']))
        vi = cmd.index('-ivfsoverlay') + 1
        ov = json.loads(pathlib.Path(cmd[vi]).read_text('utf-8'))
        ov['fallthrough'] = True
        patch_vfs_overlay(ov, {k: str(v) for k, v in repl_files.items()})
        ov_p = WORK / f'{label}.overlay.json'
        ov_p.write_text(json.dumps(ov), 'utf-8')
        cmd[vi] = str(ov_p)
        cmd[cmd.index('-o') + 1] = str(out_o)
        ins = cmd.index('-cc1') + 1
        inc_flags = [*MACRO_PREFIX_FLAGS]
        for inc in (extra_incs or []):
            inc_flags += ['-I', str(inc)]
        cmd = cmd[:ins] + inc_flags + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + cmd[ins:]
        u_cwd = CLEAN_BT_BASE / 'units/working' / unit_name
        run(cmd, label, u_cwd if u_cwd.exists() else WORK)
        assert_zero_fp(out_o, out_o.name)
        _require(mod_init_size(out_o) == 0, f'{label}: mod_init != 0')

    # BtBridge.o: copy H36D production bt_src and strip the fake 0x2035 Command Complete (BT P0-1)
    bt_src_dir = WORK / 'bt_src'
    shutil.copytree(H36D_WORK / 'bt_src', bt_src_dir)
    br_c_path = bt_src_dir / 'BtBridge.c'
    br_c_txt = br_c_path.read_text('utf-8')
    br_c_txt = rep_once(
        br_c_txt,
        '    if (b->le_mask_fix && p[0] == PbH4Cmd && bytes == 11u && p[1] == 0x35u && p[2] == 0x20u && p[3] == 0x07u) {\n'
        '        /* A-03: WCN7861 rejects LE_Set_Advertising_Set_Random_Address (0x2035) with status=0x42;\n'
        '         * synthesize a clean Command Complete (status=0x00) when gated by elden-bt-le-fix=1. */\n'
        '        static const uint8_t cc2035[7] = { 0x04u, PbEvtCommandComplete, 0x04u, 0x01u, 0x35u, 0x20u, 0x00u };\n'
        '        answer(b, cc2035, sizeof cc2035);\n'
        '        return;\n'
        '    }\n',
        '    /* Goal 16.2B (BT P0-1): Forward 0x2035 (LE_Set_Advertising_Set_Random_Address) to\n'
        '     * controller and return real status instead of synthesizing 0x00 Command Complete. */\n',
        'BtBridge.c remove fake cc2035',
    )
    _require('cc2035' not in br_c_txt, 'cc2035 still present in BtBridge.c')
    br_c_path.write_text(br_c_txt, 'utf-8')
    new_br_o = WORK / 'BtBridge.o'
    bt_all_repl = {p.name: p for p in bt_src_dir.iterdir() if p.is_file()}
    compile_bt_unit('BtBridge', bt_all_repl, new_br_o, 'compile-BtBridge-g162ab')
    assert_sym_parity(bt_ar_dir / 'BtBridge.o', new_br_o, 'BtBridge.o')
    record('BtBridge.o', 'libEldenBluetooth.a', new_br_o, ['drivers/EldenBluetooth/BridgeSource.py'])

    # NativeHost.o: keep H36D production bt_src/NativeHost.cpp (preserves _elden_bt_native_init_result,
    # client_uniqueid, discovery_report, AND R1-BT-04 2ms/16ms adaptive polling) + apply CAS & THREAD_ABORTSAFE.
    nh_cpp_path = bt_src_dir / 'NativeHost.cpp'
    nh_txt = nh_cpp_path.read_text('utf-8')
    _require('R1-BT-04' in nh_txt and 'bt_active_win' in nh_txt, 'H36D NativeHost.cpp missing R1-BT-04 adaptive poll')
    nh_txt = rep_once(
        nh_txt,
        '        if(!error)h->control=nullptr;\n',
        '        if(!error){\n'
        '            h->control=nullptr;\n'
        '            Host *expected=h;\n'
        '            (void)__atomic_compare_exchange_n(&gEldenBtHost,&expected,nullptr,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);\n'
        '        }\n',
        'NativeHost.cpp CAS clear gEldenBtHost after ctl_deregister',
    )
    nh_txt = rep_once(
        nh_txt,
        'IOLockSleepDeadline(h->lock,&h->kick,deadline(sleep_ms),THREAD_UNINT)',
        'IOLockSleepDeadline(h->lock,&h->kick,deadline(sleep_ms),THREAD_ABORTSAFE)',
        'NativeHost.cpp THREAD_ABORTSAFE',
    )
    nh_cpp_path.write_text(nh_txt, 'utf-8')
    bt_all_repl['NativeHost.cpp'] = nh_cpp_path
    new_nh_o = WORK / 'NativeHost.o'
    compile_bt_unit('NativeHost', bt_all_repl, new_nh_o, 'compile-NativeHost-g162ab')
    assert_sym_parity(bt_ar_dir / 'NativeHost.o', new_nh_o, 'NativeHost.o')
    nh_bytes = new_nh_o.read_bytes()
    _require(b'ELDEN_BT_CLK_GATE' in nh_bytes and b'ELDEN_BT_HOST published' in nh_bytes,
             'NativeHost.o missing expected R1-BT-04 / CLK_GATE markers')
    record('NativeHost.o', 'libEldenBluetooth.a', new_nh_o, ['H36D bt_src/NativeHost.cpp (R1-BT-04 + _elden_bt_native_init_result)', 'Goal 16.2B CAS/THREAD_ABORTSAFE'])

    new_uart_o = WORK / 'UartPlatform.o'
    compile_bt_unit('UartPlatform', {'UartPlatform.c': bt_dir / 'UartPlatform.c', 'UartPlatform.h': bt_dir / 'UartPlatform.h'}, new_uart_o, 'compile-UartPlatform-g162ab')
    assert_sym_parity(bt_ar_dir / 'UartPlatform.o', new_uart_o, 'UartPlatform.o')
    record('UartPlatform.o', 'libEldenBluetooth.a', new_uart_o, ['drivers/EldenBluetooth/UartPlatform.c'])

    # WcnPowerNative.o via full SidebandSource.source(True) chain (includes SharedNativeSource wlan_deadline split + 45.0C guard)
    sys.path.insert(0, str(MAIN / 'drivers/EldenWifi'))
    sb_mod = load_py_mod('wcn_sideband_src_g162ab', MAIN / 'drivers/EldenWifi/SidebandSource.py')
    wcn_bytes = sb_mod.source(True)
    _require(b'temperature>4500' in wcn_bytes and b'temperature>3800' not in wcn_bytes, 'Expected 45.0C ceiling in WcnPowerNative.cpp')
    _require(b'wlan_deadline' in wcn_bytes, 'Expected split wlan_deadline in WcnPowerNative.cpp')
    wcn_gen = WORK / 'wcn_power_gen'
    wcn_gen.mkdir()
    (wcn_gen / 'WcnPowerNative.cpp').write_bytes(wcn_bytes)
    new_wcn_o = WORK / 'WcnPowerNative.o'
    wcn_hdrs = WORK / 'wcn_hdrs'
    wcn_hdrs.mkdir()
    for _dst_name, _cands in (
        ('WcnSharedPower.h', [MAIN / 'drivers/EldenBluetooth/WcnSharedPower.h', MAIN / 'drivers/EldenWifi/WcnSharedPower.h', bt_src_dir / 'WcnSharedPower.h']),
        ('WlanPower.h', [MAIN / 'drivers/EldenWifi/WlanPower.h']),
        ('WlanGpio.h', [MAIN / 'drivers/EldenWifi/WlanGpio.h']),
        ('EldenWifiResources.h', [MAIN / 'soc/sm8750/include/EldenWifiResources.h']),
        ('EldenPciePower.h', [MAIN / 'drivers/EldenPcie/Power.h']),
        ('SidebandPins.h', [MAIN / 'drivers/EldenWifi/SidebandPins.h']),
    ):
        for _cand in _cands:
            if _cand.is_file():
                shutil.copy2(_cand, wcn_hdrs / _dst_name)
                break
        _require((wcn_hdrs / _dst_name).is_file(), f'Missing header for WcnPowerNative: {_dst_name}')
    compile_bt_unit(
        'WcnPowerNative',
        {'WcnPowerNative.cpp': wcn_gen / 'WcnPowerNative.cpp'},
        new_wcn_o,
        'compile-WcnPowerNative-g162ab',
        extra_incs=[wcn_hdrs, MAIN / 'soc/sm8750/include'],
    )
    assert_sym_parity(bt_ar_dir / 'WcnPowerNative.o', new_wcn_o, 'WcnPowerNative.o', allow_added_undef={'_thread_set_thread_name', '_kernel_thread_start_priority'})
    assert_battery_temp_ceiling_45c(new_wcn_o, '__ZN12_GLOBAL__N_116root_power_freshEjPj')
    record('WcnPowerNative.o', 'libEldenBluetooth.a', new_wcn_o, [
        'drivers/EldenWifi/SidebandSource.py',
        'drivers/EldenWifi/SharedNativeSource.py',
    ])

    new_bt_ar = repack_archive(bt_ar_dir, 'libEldenBluetooth.a', {
        'BtBridge.o': new_br_o,
        'NativeHost.o': new_nh_o,
        'UartPlatform.o': new_uart_o,
        'WcnPowerNative.o': new_wcn_o,
    }, 'libEldenBluetooth-g162ab')
    print('[PASS] 6. libEldenBluetooth.a rebuilt (BtBridge + NativeHost + UartPlatform + WcnPowerNative 45.0C, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 7. libEldenPcie.a: Native.o (rebuilt clean, zero mac-address-wifi0, 45.0C ceiling),
    #    EldenWifiNet17.late.o, Endpoint.o, PianoNativeL45.o, Root.o, Station.o,
    #    smmu_Shared.o, smmu_SharedNative.o
    # ==================================================================
    pcie_ar_dir = WORK / 'pcie_ar'
    pcie_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGEB_WORK / 'pcie_ar/libEldenPcie.a')], 'pcie-extract', pcie_ar_dir)
    pcie_dir = MAIN / 'drivers/EldenPcie'
    smmu_dir = MAIN / 'drivers/EldenSmmu'

    # 7a. Rebuild Native.o cleanly from MAIN repo sources (zero mac-address-wifi0, 45.0C ceiling)
    stageb_nat_obj = WORK / 'Native.stageb.o'
    shutil.copy2(pcie_ar_dir / 'Native.o', stageb_nat_obj)
    priv_dir = WORK / 'pcie_private'
    mac_h, prof_h = extract_macho_private_wifi_headers(stageb_nat_obj, priv_dir)
    for _p_sub in ('drivers/EldenWifi', 'drivers/EldenWifi/net', 'drivers/EldenWifi/portable/station',
                   'drivers/EldenPcie', 'drivers/EldenSmmu', 'drivers/EldenBluetooth'):
        _sp = str(MAIN / _p_sub)
        if _sp not in sys.path:
            sys.path.insert(0, _sp)
    ff_nat_src = load_py_mod('ff_nat_src_g162ab', MAIN / 'drivers/EldenWifi/FirstFailureNativeSource.py')
    net17_nat_src = load_py_mod('net17_nat_src_g162ab', MAIN / 'drivers/EldenWifi/net/Net17NativeSource.py')
    sta_nat_src = load_py_mod('sta_nat_src_g162ab', MAIN / 'drivers/EldenWifi/portable/station/StationNativeSource.py')

    pcie_gen_dir = WORK / 'pcie_native_src'
    pcie_gen_dir.mkdir()
    gen_files = sta_nat_src.apply(ff_nat_src.apply(net17_nat_src.generated(False, True, True, True)))
    for _fname, _fbytes in gen_files.items():
        (pcie_gen_dir / _fname).write_bytes(_fbytes)

    wrow_p = unit_res['units']['WcnPowerNative']
    hrow_p = unit_res['units']['NativeHost']
    pcie_cmd = strip_ubsan_and_fp(list(wrow_p['command']))
    pcie_ov = json.loads(pathlib.Path(pcie_cmd[pcie_cmd.index('-ivfsoverlay') + 1]).read_text('utf-8'))
    host_ov = json.loads(pathlib.Path(hrow_p['command'][hrow_p['command'].index('-ivfsoverlay') + 1]).read_text('utf-8'))
    ov_dirs: set[str] = set()
    ov_aliases = {item['name']: item for item in pcie_ov['roots']}
    for item in pcie_ov['roots']:
        if item['name'].endswith('/WcnPowerNative.cpp'):
            item['external-contents'] = str(pcie_gen_dir / 'Native.cpp')
            ov_dirs.add(str(pathlib.Path(item['name']).parent))
    for item in host_ov['roots']:
        if pathlib.Path(item['name']).suffix not in ('.h', '.defs'):
            continue
        if item['name'] not in ov_aliases:
            pcie_ov['roots'].append(dict(item))
            ov_aliases[item['name']] = item
    _require(ov_dirs, 'No WcnPowerNative.cpp overlay dir found for Native.o')
    pcie_files: dict[str, pathlib.Path] = {
        n: MAIN / 'drivers/EldenPcie' / n
        for n in (
            'Native.h', 'NativeRuntime.inc', 'NativeExports.inc', 'Root.h', 'Phy.h', 'Power.h', 'Pins.h',
            'Endpoint.h', 'EndpointNative.h', 'EndpointNativeRuntime.inc',
            'Config.h', 'Msi.h', 'TransportNative.h', 'TransportNativeRuntime.inc',
            'MhiStop.h', 'MhiRuntime.inc', 'MhiRuntimeExports.inc',
            'ControlNative.inc', 'PlatformFence.h', 'PlatformFenceNative.inc',
        )
    }
    pcie_files.update({
        'WlanPower.h': MAIN / 'drivers/EldenWifi/WlanPower.h',
        'EldenWifiResources.h': MAIN / 'soc/sm8750/include/EldenWifiResources.h',
        'EldenWifiSmmuNative.h': MAIN / 'drivers/EldenSmmu/Native.h',
        'EldenWifiDmaNative.h': MAIN / 'drivers/EldenSmmu/DmaNative.h',
        'FirmwareCache.h': MAIN / 'drivers/EldenWifi/FirmwareCache.h',
        'RuntimeApi.h': MAIN / 'drivers/EldenWifi/RuntimeApi.h',
        'QmiPowerBinding.h': MAIN / 'drivers/EldenWifi/QmiPowerBinding.h',
        'ControlApi.h': MAIN / 'drivers/EldenWifi/ControlApi.h',
        'ControlTrace.inc': MAIN / 'drivers/EldenWifi/ControlTrace.inc',
        'ControlScan.inc': MAIN / 'drivers/EldenWifi/ControlScan.inc',
        'FactoryMacRuntime.inc': MAIN / 'drivers/EldenWifi/FactoryMacRuntime.inc',
        'PlatformShutdownApi.h': MAIN / 'drivers/EldenWifi/PlatformShutdownApi.h',
        'EldenNet17.h': MAIN / 'drivers/EldenWifi/net/EldenNet17.h',
        'DmaInspect.h': MAIN / 'drivers/EldenWifi/DmaInspect.h',
        'DmaInspect.inc': MAIN / 'drivers/EldenWifi/DmaInspect.inc',
        'BatteryAdmission.h': MAIN / 'drivers/EldenWifi/BatteryAdmission.h',
        'BatteryAdmission.inc': MAIN / 'drivers/EldenWifi/BatteryAdmission.inc',
        'EldenWifiFactoryMac.h': mac_h,
        'EldenStationProfile.h': prof_h,
        'StationApi.h': MAIN / 'drivers/EldenWifi/portable/station/StationApi.h',
        'upstream/PianoWifiNet.h': MAIN / 'drivers/EldenWifi/portable/station/upstream/PianoWifiNet.h',
    })
    for _wp in (MAIN / 'drivers/EldenWifi').iterdir():
        if _wp.is_file() and _wp.suffix in ('.h', '.inc') and _wp.name not in pcie_files:
            pcie_files[_wp.name] = _wp
    for _fname in gen_files:
        pcie_files[_fname] = pcie_gen_dir / _fname
    existing_ov = {item['name'] for item in pcie_ov['roots']}
    for _d in ov_dirs:
        for _rel, _fpath in pcie_files.items():
            _key = str(pathlib.Path(_d) / _rel)
            if _key not in existing_ov:
                pcie_ov['roots'].append({'type': 'file', 'name': _key, 'external-contents': str(_fpath)})
                existing_ov.add(_key)
        _pkey = str(pathlib.Path(_d).parent / 'PortableApi.h')
        if _pkey not in existing_ov:
            pcie_ov['roots'].append({'type': 'file', 'name': _pkey, 'external-contents': str(MAIN / 'drivers/EldenWifi/portable/PortableApi.h')})
            existing_ov.add(_pkey)
    for _p in (MAIN / 'drivers/EldenWifi/portable').rglob('*'):
        if _p.is_file() and _p.suffix in ('.h', '.inc') and str(_p) not in existing_ov:
            pcie_ov['roots'].append({'type': 'file', 'name': str(_p), 'external-contents': str(_p)})
            existing_ov.add(str(_p))
    for _p in (MAIN / 'drivers/EldenWifi/net/upstream17').glob('*.h'):
        if str(_p) not in existing_ov:
            pcie_ov['roots'].append({'type': 'file', 'name': str(_p), 'external-contents': str(_p)})
            existing_ov.add(str(_p))
    pcie_ov_p = WORK / 'PcieNative.overlay.json'
    pcie_ov_p.write_text(json.dumps(pcie_ov), 'utf-8')
    new_nat_o = WORK / 'Native.o'
    pcie_cmd[pcie_cmd.index('-ivfsoverlay') + 1] = str(pcie_ov_p)
    pcie_cmd[pcie_cmd.index('-o') + 1] = str(new_nat_o)
    ins_pcie = pcie_cmd.index('-cc1') + 1
    pcie_cmd = pcie_cmd[:ins_pcie] + [*MACRO_PREFIX_FLAGS, '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + pcie_cmd[ins_pcie:]
    run(pcie_cmd, 'compile-PcieNative-g162ab', CLEAN_BT_BASE / 'units/working/WcnPowerNative')
    assert_zero_fp(new_nat_o, 'Native.o')
    _require(mod_init_size(new_nat_o) == 0, 'rebuilt Native.o has mod_init')
    _require(b'mac-address-wifi0' not in new_nat_o.read_bytes(), 'rebuilt Native.o contains forbidden mac-address-wifi0!')
    assert_sym_parity(stageb_nat_obj, new_nat_o, 'Native.o', allow_added_undef={'_thread_set_thread_name', '_kernel_thread_start_priority'})
    assert_battery_temp_ceiling_45c(new_nat_o, '__ZN12_GLOBAL__N_15freshEjPj')
    record('Native.o', 'libEldenPcie.a', new_nat_o, ['drivers/EldenPcie/NativeRuntime.inc', 'drivers/EldenWifi/FactoryMacRuntime.inc'])
    print('[PASS] 7a. Native.o rebuilt clean (zero mac-address-wifi0, 45.0C fresh, 0 FP/SIMD)', flush=True)

    # Root.o & Endpoint.o (standalone pure-scalar C11)
    new_root_o = WORK / 'Root.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(pcie_dir),
        '-c', str(pcie_dir / 'Root.c'), '-o', str(new_root_o),
    ], 'compile-Root-g162ab', WORK)
    assert_zero_fp(new_root_o, 'Root.o')
    _require(mod_init_size(new_root_o) == 0, 'Root mod_init != 0')
    assert_sym_parity(pcie_ar_dir / 'Root.o', new_root_o, 'Root.o')
    record('Root.o', 'libEldenPcie.a', new_root_o, ['drivers/EldenPcie/Root.c'])

    new_ep_o = WORK / 'Endpoint.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(pcie_dir),
        '-c', str(pcie_dir / 'Endpoint.c'), '-o', str(new_ep_o),
    ], 'compile-Endpoint-g162ab', WORK)
    assert_zero_fp(new_ep_o, 'Endpoint.o')
    _require(mod_init_size(new_ep_o) == 0, 'Endpoint mod_init != 0')
    assert_sym_parity(pcie_ar_dir / 'Endpoint.o', new_ep_o, 'Endpoint.o')
    record('Endpoint.o', 'libEldenPcie.a', new_ep_o, ['drivers/EldenPcie/Endpoint.c'])

    # PianoNativeL45.o (picks up MhiRuntime.inc split tx_kicks / sw_irq_wakes)
    new_l45_o = WORK / 'PianoNativeL45.o'
    run([
        CLANGXX, '--target=arm64-apple-ios17.0', '-std=c++17', '-O2',
        '-ffreestanding', '-nostdinc++', '-fno-builtin', '-fno-exceptions', '-fno-rtti',
        '-fno-stack-protector', '-fno-threadsafe-statics', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenWifi/portable/l45'),
        '-I', str(MAIN / 'drivers/EldenWifi/portable/l45/upstream'),
        '-I', str(MAIN / 'drivers/EldenWifi/portable/station'),
        '-I', str(MAIN / 'drivers/EldenWifi/portable'),
        '-I', str(MAIN / 'drivers/EldenWifi'),
        '-I', str(pcie_dir),
        '-c', str(MAIN / 'drivers/EldenWifi/portable/l45/PianoNativeL45.cpp'),
        '-o', str(new_l45_o),
    ], 'compile-PianoNativeL45-g162ab', WORK)
    assert_zero_fp(new_l45_o, 'PianoNativeL45.o')
    _require(mod_init_size(new_l45_o) == 0, 'PianoNativeL45 mod_init != 0')
    assert_sym_parity(pcie_ar_dir / 'PianoNativeL45.o', new_l45_o, 'PianoNativeL45.o')
    record('PianoNativeL45.o', 'libEldenPcie.a', new_l45_o, ['drivers/EldenPcie/MhiRuntime.inc'])

    # Station.o: copy H39C production wifi_station (StationOemEapolCritical + MSI) and apply Goal 16.2B surgical deltas
    sta_dir = WORK / 'wifi_station'
    shutil.copytree(H39A_WORK / 'wifi_station', sta_dir)
    dp_h_path = sta_dir / 'portable/station/upstream/WifiDp.h'
    dp_h = dp_h_path.read_text('utf-8')
    dp_h = rep_once(
        dp_h,
        'constexpr uint32_t kDpTxBuffers = 128, kDpTxBufferBytes = 2048;',
        '#define ELDEN_WIFI_TX_RING_SIZE 512U\nconstexpr uint32_t kDpTxBuffers = ELDEN_WIFI_TX_RING_SIZE - 1U, kDpTxBufferBytes = 2048;',
        'WifiDp.h kDpTxBuffers 128->511',
    )
    dp_h = rep_once(
        dp_h,
        '  DpTxBuf tx[kDpTxBuffers];\n  uint32_t txNextHint = 0;',
        '  DpTxBuf tx[kDpTxBuffers];\n  uint32_t txFree[kDpTxBuffers] = {};\n  uint32_t txFreeTop = 0;\n  bool txFreeInit = false;\n  uint32_t txNextHint = 0;\n  uint32_t tclCachedTheirs = 0;',
        'WifiDp.h O(1) txFree + tclCachedTheirs fields',
    )
    dp_h = rep_once(
        dp_h,
        '  dp.planned = true;\n  return true;',
        '  dp.txFreeTop = kDpTxBuffers;\n  for (uint32_t i = 0; i < kDpTxBuffers; ++i) dp.txFree[i] = (kDpTxBuffers - 1U) - i;\n  dp.txFreeInit = true;\n  dp.tclCachedTheirs = 0;\n  dp.planned = true;\n  return true;',
        'WifiDp.h dpPlan init txFree',
    )
    dp_h = rep_once(
        dp_h,
        '  for (uint32_t i = 0; i < kDpTxBuffers; ++i) {\n    dp.tx[i].busy = false;\n    dp.tx[i].sentMs = 0;\n  }\n}',
        '  for (uint32_t i = 0; i < kDpTxBuffers; ++i) {\n    dp.tx[i].busy = false;\n    dp.tx[i].sentMs = 0;\n  }\n  dp.txFreeTop = kDpTxBuffers;\n  for (uint32_t i = 0; i < kDpTxBuffers; ++i) dp.txFree[i] = (kDpTxBuffers - 1U) - i;\n  dp.txFreeInit = true;\n  dp.tclCachedTheirs = 0;\n}\n'
        'inline void dpTxEnsureFreeList(Dp &dp) {\n'
        '  if (dp.txFreeInit) return;\n'
        '  dp.txFreeTop = 0;\n'
        '  for (uint32_t i = 0; i < kDpTxBuffers; ++i) {\n'
        '    const uint32_t idx = (kDpTxBuffers - 1U) - i;\n'
        '    if (!dp.tx[idx].busy) dp.txFree[dp.txFreeTop++] = idx;\n'
        '  }\n'
        '  dp.txFreeInit = true;\n}\n'
        'inline bool dpTclSpaceCached(Dp &dp) {\n'
        '  using namespace dpdetail;\n'
        '  const CeRing &r = dp.tcl;\n'
        '  if (!r.entries) return false;\n'
        '  if ((r.ours + 1U) % r.entries != dp.tclCachedTheirs) return true;\n'
        '  dp.tclCachedTheirs = slotOf(r, load(r.theirs));\n'
        '  return (r.ours + 1U) % r.entries != dp.tclCachedTheirs;\n}',
        'WifiDp.h dpTxStop reset txFree + helpers',
    )
    dp_h = rep_once(
        dp_h,
        '      b.busy = false;\n      b.sentMs = 0;\n      ++dp.st.txReclaimed;',
        '      b.busy = false;\n      b.sentMs = 0;\n      if (dp.txFreeTop < kDpTxBuffers) dp.txFree[dp.txFreeTop++] = i;\n      ++dp.st.txReclaimed;',
        'WifiDp.h dpReclaimStaleTx push txFree',
    )
    dp_h = rep_once(
        dp_h,
        '  int buffer = -1;\n'
        '  const uint32_t start = dp.txNextHint % kDpTxBuffers;\n'
        '  for (uint32_t step = 0; step < kDpTxBuffers; ++step) {\n'
        '    const uint32_t idx = (start + step) % kDpTxBuffers;\n'
        '    if (!dp.tx[idx].busy) {\n'
        '      buffer = int(idx);\n'
        '      dp.txNextHint = (idx + 1u) % kDpTxBuffers;\n'
        '      break;\n'
        '    }\n'
        '  }\n'
        '  if (buffer < 0) {\n'
        '    ++dp.st.txNoBuffer;\n'
        '    return false;\n'
        '  }\n'
        '  CeRing &r = dp.tcl;\n'
        '  const uint32_t theirs = slotOf(r, load(r.theirs));\n'
        '  if ((r.ours + 1) % r.entries == theirs) {\n'
        '    ++dp.st.txRingFull;\n'
        '    return false;\n'
        '  }',
        '  if (!dpTclSpaceCached(dp)) {\n'
        '    ++dp.st.txRingFull;\n'
        '    return false;\n'
        '  }\n'
        '  dpTxEnsureFreeList(dp);\n'
        '  if (dp.txFreeTop == 0U) {\n'
        '    ++dp.st.txNoBuffer;\n'
        '    return false;\n'
        '  }\n'
        '  const uint32_t buffer = dp.txFree[--dp.txFreeTop];\n'
        '  if (buffer >= kDpTxBuffers || dp.tx[buffer].busy) {\n'
        '    ++dp.st.txNoBuffer;\n'
        '    return false;\n'
        '  }\n'
        '  CeRing &r = dp.tcl;',
        'WifiDp.h dpSend O(1) free-list + cached TCL tail',
    )
    dp_h = rep_once(
        dp_h,
        '{ dp.tx[cookie - 1u].busy = false; dp.tx[cookie - 1u].sentMs = 0; }',
        '{ dp.tx[cookie - 1u].busy = false; dp.tx[cookie - 1u].sentMs = 0; if (dp.txFreeTop < kDpTxBuffers) dp.txFree[dp.txFreeTop++] = cookie - 1u; }',
        'WifiDp.h dpPoll push txFree',
    )
    dp_h_path.write_text(dp_h, 'utf-8')

    sta_cpp_path = sta_dir / 'portable/station/Station.cpp'
    sta_cpp = sta_cpp_path.read_text('utf-8')
    sta_cpp = rep_once(
        sta_cpp,
        'const uint32_t eapol_len=4u+(((uint32_t)frame[16]<<8)|frame[17]);',
        'const uint32_t eapol_len=bytes>=18u?(4u+(((uint32_t)frame[16]<<8)|frame[17])):0u;',
        'Station.cpp eapol_len bounds check',
    )
    sta_cpp = rep_once(
        sta_cpp,
        'static unsigned short txAge[80];for(unsigned bi=0;bi<kDpTxBuffers&&bi<80;++bi)',
        'static unsigned short txAge[kDpTxBuffers];for(unsigned bi=0;bi<kDpTxBuffers;++bi)',
        'Station.cpp txAge[kDpTxBuffers]',
    )
    sta_cpp = rep_once(
        sta_cpp,
        '        arm_ring(dp.txComp,false,saved_dp_vec,256u,1000u);\n'
        '        arm_ring(dp.reo,false,saved_dp_vec,128u,500u);',
        '        arm_ring(dp.txComp,false,saved_dp_vec,32u,1000u);\n'
        '        arm_ring(dp.reo,false,saved_dp_vec,64u,500u);',
        'Station.cpp txComp/reo MSI batch 32/64',
    )
    sta_cpp = rep_once(
        sta_cpp,
        '        if(sent){const bool was_eapol=f->eapol;++sent_count;if(!was_eapol)any_sent=true;netQueuePop(tx_queue,true);unlock();if(was_eapol)return sent_count;}else{unlock();break;}',
        '        if(sent){const bool was_eapol=f->eapol;++sent_count;if(!was_eapol)any_sent=true;netQueuePop(tx_queue,true);unlock();if(was_eapol)return sent_count;}else{unlock();dpPoll(dp,{owner_io.owner,owner_io.read,owner_io.write},receive);break;}',
        'Station.cpp mid-burst dpPoll reclaim',
    )
    sta_cpp_path.write_text(sta_cpp, 'utf-8')
    new_sta_o = WORK / 'Station.o'
    run([
        CLANGXX, '--target=arm64-apple-ios17.0', '-std=c++17', '-O2',
        '-ffreestanding', '-nostdinc++', '-fno-builtin', '-fno-exceptions', '-fno-rtti',
        '-fno-stack-protector', '-fno-threadsafe-statics', '-mgeneral-regs-only',
        '-I', str(sta_dir / 'portable/station'),
        '-I', str(sta_dir / 'portable/upstream'),
        '-I', str(sta_dir / 'portable/station/upstream'),
        '-c', str(sta_cpp_path), '-o', str(new_sta_o),
    ], 'compile-Station-g162ab', WORK)
    assert_zero_fp(new_sta_o, 'Station.o')
    _require(mod_init_size(new_sta_o) == 0, 'Station mod_init != 0')
    assert_sym_parity(pcie_ar_dir / 'Station.o', new_sta_o, 'Station.o')
    record('Station.o', 'libEldenPcie.a', new_sta_o, [
        'drivers/EldenWifi/portable/station/Station.cpp',
        'drivers/EldenWifi/portable/station/upstream/WifiDp.h',
        'drivers/EldenWifi/portable/station/StationOemEapolCritical.py',
    ])

    # smmu_Shared.o + smmu_SharedNative.o
    export_hdrs = CLEAN_BT_BASE / 'xnu/export_headers'
    if not export_hdrs.is_dir():
        export_hdrs = pathlib.Path('/root/xnu-tree')
    smmu_gen = WORK / 'gen_smmu'
    smmu_gen.mkdir()
    shutil.copy2(MAIN / 'drivers/EldenWifi/DmaArena.h', smmu_gen / 'EldenWifiDmaArena.h')
    smmu_c_incs = [
        smmu_gen, smmu_dir, smmu_dir / 'upstream', MAIN / 'drivers/EldenMotion',
        MAIN / 'drivers/EldenWifi', MAIN / 'drivers/EldenCamera', MAIN / 'package',
        MAIN / 'soc/sm8750/include', export_hdrs / 'osfmk', export_hdrs / 'bsd',
        export_hdrs / 'libkern', export_hdrs / 'iokit',
    ]
    new_smmu_sh_o = WORK / 'smmu_Shared.o'
    compile_pmic_job('/ChargePolicy.c', smmu_dir / 'Shared.c', new_smmu_sh_o, 'compile-smmu_Shared-g162ab', smmu_c_incs)
    assert_sym_parity(
        pcie_ar_dir / 'smmu_Shared.o', new_smmu_sh_o, 'smmu_Shared.o',
        allow_added_undef={'_elden_smmu_route_read_lock', '_elden_smmu_route_read_unlock'},
    )
    record('smmu_Shared.o', 'libEldenPcie.a', new_smmu_sh_o, ['drivers/EldenSmmu/Shared.c'])

    new_smmu_sn_o = WORK / 'smmu_SharedNative.o'
    nh_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeHidInput.cpp'))
    scmd = strip_ubsan_and_fp(list(nres[str(nh_idx)]['command']))
    svi = scmd.index('-ivfsoverlay') + 1
    sov = json.loads(pathlib.Path(scmd[svi]).read_text('utf-8'))
    sov['fallthrough'] = True
    patch_vfs_overlay(sov, {'NativeHidInput.cpp': str(smmu_dir / 'SharedNative.cpp')})
    sov_p = WORK / 'smmu_SharedNative.overlay.json'
    sov_p.write_text(json.dumps(sov), 'utf-8')
    scmd[svi] = str(sov_p)
    for i in range(len(scmd) - 1, -1, -1):
        if scmd[i].endswith('.cpp'):
            scmd[i] = str(smmu_dir / 'SharedNative.cpp')
            break
    scmd[scmd.index('-o') + 1] = str(new_smmu_sn_o)
    ins_s = scmd.index('-cc1') + 1
    scmd = scmd[:ins_s] + [*MACRO_PREFIX_FLAGS, '-I', str(smmu_dir), '-I', str(smmu_dir / 'upstream'), '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + scmd[ins_s:]
    run(scmd, 'compile-smmu_SharedNative-g162ab', disp_cwd)
    assert_zero_fp(new_smmu_sn_o, 'smmu_SharedNative.o')
    _require(mod_init_size(new_smmu_sn_o) == 0, 'smmu_SharedNative mod_init != 0')
    assert_sym_parity(pcie_ar_dir / 'smmu_SharedNative.o', new_smmu_sn_o, 'smmu_SharedNative.o')
    record('smmu_SharedNative.o', 'libEldenPcie.a', new_smmu_sn_o, ['drivers/EldenSmmu/SharedNative.cpp'])

    # EldenWifiNet17.late.o
    net_dir = MAIN / 'drivers/EldenWifi/net'
    net17_mod = load_py_mod('net17_src_g162ab', net_dir / 'Net17Source.py')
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
    for wd in wdirs:
        for nm_f, path in [
            ('nw_abi.h', net_dir / 'upstream17/nw_abi.h'),
            ('EldenNet17.h', net_dir / 'EldenNet17.h'),
            ('EldenWifiDatapathWave33a.h', net_dir / 'EldenWifiDatapathWave33a.h'),
            ('EldenWifiDatapathWave33a.c', net_dir / 'EldenWifiDatapathWave33a.c'),
        ]:
            nov['roots'].append({'type': 'file', 'name': str(pathlib.Path(wd) / nm_f), 'external-contents': str(path)})
    nvfs = net_out / 'net17.overlay.json'
    nvfs.write_text(json.dumps(nov), 'utf-8')
    ncmd[ncmd.index('-ivfsoverlay') + 1] = str(nvfs)
    ncmd[ncmd.index('-main-file-name') + 1] = 'EldenWifiNet17.cpp'
    raw_n17 = net_out / 'EldenWifiNet17.o'
    ncmd[ncmd.index('-o') + 1] = str(raw_n17)
    ins_n = ncmd.index('-cc1') + 1
    ncmd = ncmd[:ins_n] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ncmd[ins_n:]
    run(ncmd, 'compile-EldenWifiNet17-g162ab', CLEAN_BT_BASE / 'units/working/WcnPowerNative')
    new_n17_o = WORK / 'EldenWifiNet17.late.o'
    strip_mod_init_if_needed(raw_n17, new_n17_o, 'EldenWifiNet17', '_elden_wifi_net_static_init')
    assert_zero_fp(new_n17_o, 'EldenWifiNet17.late.o')
    assert_sym_parity(pcie_ar_dir / 'EldenWifiNet17.late.o', new_n17_o, 'EldenWifiNet17.late.o', allow_added_undef={'_elden_screen_off_state', '_kernel_thread_start_priority'})
    record('EldenWifiNet17.late.o', 'libEldenPcie.a', new_n17_o, ['drivers/EldenWifi/net/Net17Source.py', 'drivers/EldenWifi/net/upstream17/WifiNet.cpp'])

    new_pcie_ar = repack_archive(pcie_ar_dir, 'libEldenPcie.a', {
        'Native.o': new_nat_o,
        'Root.o': new_root_o,
        'Endpoint.o': new_ep_o,
        'PianoNativeL45.o': new_l45_o,
        'Station.o': new_sta_o,
        'smmu_Shared.o': new_smmu_sh_o,
        'smmu_SharedNative.o': new_smmu_sn_o,
        'EldenWifiNet17.late.o': new_n17_o,
    }, 'libEldenPcie-g162ab')
    pcie_ar_bytes = new_pcie_ar.read_bytes()
    _require(b'mac-address-wifi0' not in pcie_ar_bytes, 'libEldenPcie.a contains forbidden mac-address-wifi0!')
    _require(b'late-attach KEV_DL_IF_ATTACHED' in pcie_ar_bytes, 'libEldenPcie.a missing late-attach KEV_DL_IF_ATTACHED!')
    print('[PASS] 7. libEldenPcie.a rebuilt (8 objs incl. clean Native.o, 511 TX ring, tx_kicks, R177o1, zero mac-address-wifi0, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 8. libEldenHaptics.a: hap_RtpStream.o + hap_EldenHapticsNative.late.o
    # ==================================================================
    hap_ar_dir = WORK / 'hap_ar'
    hap_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGE6 / 'libEldenHaptics.a')], 'hap-extract', hap_ar_dir)
    hap_dir = MAIN / 'drivers/EldenHaptics'
    new_rtp_o = WORK / 'hap_RtpStream.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(hap_dir),
        '-c', str(hap_dir / 'RtpStream.c'), '-o', str(new_rtp_o),
    ], 'compile-hap_RtpStream-g162ab', WORK)
    assert_zero_fp(new_rtp_o, 'hap_RtpStream.o')
    _require(mod_init_size(new_rtp_o) == 0, 'hap_RtpStream mod_init != 0')
    assert_sym_parity(hap_ar_dir / 'hap_RtpStream.o', new_rtp_o, 'hap_RtpStream.o')
    record('hap_RtpStream.o', 'libEldenHaptics.a', new_rtp_o, ['drivers/EldenHaptics/RtpStream.c'])

    hap_gen = WORK / 'hap_gen'
    hap_gen.mkdir()
    geni_mod = load_py_mod('hap_geni_src_g162ab', hap_dir / 'GeniSource.py')
    for fname, raw_b in geni_mod.sources().items():
        (hap_gen / fname).write_bytes(raw_b)
    # Generate disabled-by-default calibration/catalog/actuator headers via NativeInputs.py
    # and stage the SHA-verified AW86937 firmware header strictly inside temporary WSL WORK (never in Git).
    sys.path.insert(0, str(hap_dir))
    ni_mod = load_py_mod('hap_ni_src_g162ab', hap_dir / 'NativeInputs.py')
    cat_hdr, _ = ni_mod.catalog_header(None, None)
    act_hdr, _ = ni_mod.actuator_header(None)
    (hap_gen / 'EldenHapticsCatalog.h').write_text(cat_hdr, 'utf-8')
    (hap_gen / 'EldenActuatorCalibration.h').write_text(act_hdr, 'utf-8')
    (hap_gen / 'EldenHapticsCalibration.h').write_text(
        '#pragma once\n'
        '#include "Broker.h"\n'
        '#include "Budget.h"\n'
        '#define ELDEN_HAPTICS_HAS_LIMITS 0\n'
        '#define ELDEN_HAPTICS_BUS_HZ 400000u\n'
        '#define ELDEN_HAPTICS_MIN_TEMP_CENTI 0\n'
        '#define ELDEN_HAPTICS_MAX_TEMP_CENTI 4000\n'
        'static const uint8_t elden_haptics_max_gain[2]={0,0};\n'
        'static const EldenHapticsQueueLimits elden_haptics_limits={};\n'
        'static const EldenSharedBudgetLimits elden_haptics_shared_limits={};\n',
        'utf-8',
    )
    shutil.copy2(hap_dir / 'actuator/Live.h', hap_gen / 'ActuatorLive.h')
    shutil.copy2(hap_dir / 'actuator/Abi.h', hap_gen / 'Abi.h')
    orig_hap_obj = hap_ar_dir / 'hap_EldenHapticsNative.late.o'
    nm_lines = subprocess.check_output([LLVM_NM, '-n', str(orig_hap_obj)], text=True)
    fw_vma = next(ln.split()[0].lstrip('0') or '0' for ln in nm_lines.splitlines() if ln.endswith(' __ZL22elden_haptics_firmware'))
    dump_s = subprocess.check_output([LLVM_OBJDUMP, '-s', str(orig_hap_obj)], text=True)
    fw_start = dump_s.find(f' {fw_vma} ')
    _require(fw_start >= 0, f'__ZL22elden_haptics_firmware VMA {fw_vma} not found in objdump')
    fw_end = dump_s.find('\nContents of section', fw_start)
    fw_hex = ''.join(re.findall(r'^\s*[0-9a-f]+\s+([0-9a-f]{2,8}(?: [0-9a-f]{2,8}){0,3})\s', dump_s[fw_start - 1:fw_end], re.M)).replace(' ', '')
    fw_bytes = bytes.fromhex(fw_hex)
    _require(len(fw_bytes) == 1436 and hashlib.sha256(fw_bytes).hexdigest() == ni_mod.FIRMWARE,
             f'AW86937 firmware mismatch: len={len(fw_bytes)} sha={hashlib.sha256(fw_bytes).hexdigest()}')
    (hap_gen / 'EldenHapticsFirmware.h').write_text(
        '#pragma once\n#include <stdint.h>\n'
        f'static const uint8_t elden_haptics_firmware[{len(fw_bytes)}]='
        '{' + ','.join(str(b) for b in fw_bytes) + '};\n',
        'utf-8',
    )
    hap_native_cpp = hap_gen / 'EldenHapticsNative.cpp'
    shutil.copy2(hap_dir / 'Native.cpp', hap_native_cpp)
    new_hap_o = WORK / 'hap_EldenHapticsNative.late.o'
    hcmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
    hvi = hcmd.index('-ivfsoverlay') + 1
    hov = json.loads(pathlib.Path(hcmd[hvi]).read_text('utf-8'))
    hov['fallthrough'] = True
    patch_vfs_overlay(hov, {'NativeHidInput.cpp': str(hap_native_cpp)})
    hov_p = WORK / 'hap_Native.overlay.json'
    hov_p.write_text(json.dumps(hov), 'utf-8')
    hcmd[hvi] = str(hov_p)
    for i in range(len(hcmd) - 1, -1, -1):
        if hcmd[i].endswith('.cpp'):
            hcmd[i] = str(hap_native_cpp)
            break
    if '-main-file-name' in hcmd:
        hcmd[hcmd.index('-main-file-name') + 1] = 'EldenHapticsNative.cpp'
    raw_hap_o = WORK / 'hap_EldenHapticsNative.raw.o'
    hcmd[hcmd.index('-o') + 1] = str(raw_hap_o)
    ins_h = hcmd.index('-cc1') + 1
    hcmd = hcmd[:ins_h] + [*MACRO_PREFIX_FLAGS, '-I', str(hap_gen), '-I', str(hap_dir), '-I', str(hap_dir / 'actuator'), '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + hcmd[ins_h:]
    run(hcmd, 'compile-hap_EldenHapticsNative-g162ab', disp_cwd)
    strip_mod_init_if_needed(raw_hap_o, new_hap_o, 'hap_EldenHapticsNative')
    assert_zero_fp(new_hap_o, 'hap_EldenHapticsNative.late.o')
    assert_sym_parity(
        hap_ar_dir / 'hap_EldenHapticsNative.late.o', new_hap_o, 'hap_EldenHapticsNative.late.o',
        allow_added_undef={
            '_elden_screen_off_state', '_thread_set_thread_name', '_kernel_thread_start_priority',
            '_assert_wait_timeout', '_clear_wait', '_thread_block', '_thread_wakeup', '_thread_wakeup_prim',
        },
    )
    record('hap_EldenHapticsNative.late.o', 'libEldenHaptics.a', new_hap_o, ['drivers/EldenHaptics/Native.cpp'])

    new_hap_ar = repack_archive(hap_ar_dir, 'libEldenHaptics.a', {
        'hap_RtpStream.o': new_rtp_o,
        'hap_EldenHapticsNative.late.o': new_hap_o,
    }, 'libEldenHaptics-g162ab')
    print('[PASS] 8. libEldenHaptics.a rebuilt (RtpStream + Native, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 9. libEldenGpu.a: EldenGpuRuntime.o (with gpu_idle_filter + fresh EldenGpuDcvsPolicy.h)
    # ==================================================================
    gpu_ar_dir = WORK / 'gpu_ar'
    gpu_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(STAGEB_WORK / 'gpu_ar/libEldenGpu.a')], 'gpu-extract', gpu_ar_dir)
    gpu_rt_mod = load_py_mod('gpu_rt_src_g162ab', MAIN / 'drivers/EldenGpu/RuntimeSource.py')
    gpu_rt_gen = gpu_rt_mod.board()
    gpu_rt_cpp = WORK / 'EldenGpuRuntime.cpp'
    gpu_rt_cpp.write_bytes(gpu_rt_gen if isinstance(gpu_rt_gen, bytes) else gpu_rt_gen.encode('utf-8'))
    gpu_pinned = H39A_WORK / 'gpu_pinned'
    gpu_opps = H39A_WORK / 'gpu_opps'
    gpu_fw = H39A_WORK / 'gpu_fw'
    gp_src = gpu_pinned / 'sources'
    gpu_hdrs = H37D_WORK / 'gpu_hdrs'
    gov_base = json.loads((H36D_WORK / 'gpu-runtime-compile-h33.overlay.json').read_text('utf-8'))
    gcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
    gov = json.loads(json.dumps(gov_base))
    for r in gov['roots']:
        if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
            r['external-contents'] = str(gpu_rt_cpp)
    gov_p = WORK / 'EldenGpuRuntime.overlay.json'
    gov_p.write_text(json.dumps(gov), 'utf-8')
    gcmd[gcmd.index('-ivfsoverlay') + 1] = str(gov_p)
    new_gpu_rt_o = WORK / 'EldenGpuRuntime.o'
    gcmd[gcmd.index('-o') + 1] = str(new_gpu_rt_o)
    for i in range(len(gcmd) - 1, -1, -1):
        if gcmd[i].endswith('.cpp'):
            gcmd[i] = str(gpu_rt_cpp)
            break
    ins_g = gcmd.index('-cc1') + 1
    gcmd = gcmd[:ins_g] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenGpu'), '-I', str(MAIN / 'drivers/EldenGpu/upstream'),
        '-I', str(gpu_hdrs), '-I', str(H36D_WORK / 'smmu_src'), '-I', str(gpu_opps), '-I', str(gpu_fw),
        '-I', str(gp_src / 'soc'), '-I', str(gp_src / 'soc/kits/Sm8750Platform'),
        '-I', str(gp_src / 'gpu'), '-I', str(gp_src / 'pm4'), '-I', str(gp_src / 'firmware'),
        '-I', str(gp_src / 'metal'), '-I', str(gp_src / 'smmu'),
        '-I', str(RESEARCH / 'GopFramebuffer-official'),
        '-I', str(RESEARCH / 'UniXNU-sheng/platforms/qcom/Pagani/Bluetooth'),
        '-I', str(MAIN / 'drivers/EldenSmmu'), '-I', str(MAIN / 'soc/sm8750/include'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
    ] + gcmd[ins_g:]
    ins_go = gcmd.index('-o')
    gcmd = gcmd[:ins_go] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + gcmd[ins_go:]
    run(gcmd, 'compile-EldenGpuRuntime-g162ab', gpu_cwd)
    assert_zero_fp(new_gpu_rt_o, 'EldenGpuRuntime.o')
    _require(mod_init_size(new_gpu_rt_o) == mod_init_size(gpu_ar_dir / 'EldenGpuRuntime.o'), 'EldenGpuRuntime mod_init changed')
    assert_sym_parity(
        gpu_ar_dir / 'EldenGpuRuntime.o', new_gpu_rt_o, 'EldenGpuRuntime.o',
        allow_removed_def={'_elden_gpu_dcvs_last_busy'},
        allow_added_undef={'_ml_set_interrupts_enabled', '_elden_thermal_seq', '_clear_wait', '_ml_at_interrupt_context', '_IOSleep', '_current_thread'},
    )
    record('EldenGpuRuntime.o', 'libEldenGpu.a', new_gpu_rt_o, ['drivers/EldenGpu/EldenGpuDcvsPolicy.h', 'drivers/EldenGpu/RuntimeSource.py'])

    # Wave C1 (C-06): NativeAdrenoPublish.o (move idle_votes_tick/dcvs_tune_tick out of g.lock + 1/4/8ms mbIdleStreak)
    pub_src_w = (H39B_WORK / 'NativeAdrenoPublish.cpp').read_text('utf-8')
    pub_src_w = rep_once(
        pub_src_w,
        '        if(dueHang) {\n'
        '            if(nowHangUs)lastHangUs=nowHangUs;\n'
        '            if(!ifpcIdle && g.submit) {\n'
        '                EldenGpuOobScope oobScope(true);\n'
        '                if(!oobScope.ok() || g.submit->hangCheck(&hung))hung=false;\n'
        '            }\n'
        '            if(&elden_gpu_idle_votes_tick)elden_gpu_idle_votes_tick((g.submit && g.submit->outstanding())?1u:0u);\n'
        '        }\n'
        '        if(&elden_gpu_dcvs_tune_tick)elden_gpu_dcvs_tune_tick((g.submit && g.submit->outstanding())?1u:0u);\n'
        '        if(hung) {',
        '        if(dueHang) {\n'
        '            if(nowHangUs)lastHangUs=nowHangUs;\n'
        '            if(!ifpcIdle && g.submit) {\n'
        '                EldenGpuOobScope oobScope(true);\n'
        '                if(!oobScope.ok() || g.submit->hangCheck(&hung))hung=false;\n'
        '            }\n'
        '        }\n'
        '        const uint32_t outForTick=(g.submit && g.submit->outstanding())?1u:0u;\n'
        '        if(hung) {',
        'NativeAdrenoPublish.cpp move ticks out of dueHang',
    )
    pub_src_w = rep_once(
        pub_src_w,
        '                if(status || result.guilty)++g.fault_epoch;\n'
        '                publishSharedStatus();\n'
        '            }\n'
        '        }\n'
        '        IOLockUnlock(g.lock);\n'
        '    }\n'
        '}',
        '                if(status || result.guilty)++g.fault_epoch;\n'
        '                publishSharedStatus();\n'
        '            }\n'
        '        }\n'
        '        IOLockUnlock(g.lock);\n'
        '        if(!eldenGpuClosed(&eldenGate)) {\n'
        '            if(dueHang && &elden_gpu_idle_votes_tick)elden_gpu_idle_votes_tick(outForTick);\n'
        '            if(&elden_gpu_dcvs_tune_tick)elden_gpu_dcvs_tune_tick(outForTick);\n'
        '        }\n'
        '    }\n'
        '}',
        'NativeAdrenoPublish.cpp invoke ticks after IOLockUnlock(g.lock)',
    )
    pub_src_w = rep_once(
        pub_src_w,
        '        const uint32_t mbOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '        IOSleep(mbOff?100u:((!gMailboxOwner||!gMailboxWords)?20u:1u));\n'
        '        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n'
        '        if(!gMailboxOwner || !gMailboxWords)continue;\n'
        '        const uint32_t request=gMailboxWords[1];\n'
        '        if(request==last || request==gMailboxWords[2])continue;\n'
        '        last=request;',
        '        static uint32_t mbIdleStreak=0u;\n'
        '        const uint32_t mbOff=(&elden_screen_off_state!=nullptr)?(__atomic_load_n(&elden_screen_off_state,__ATOMIC_ACQUIRE)&1u):0u;\n'
        '        const unsigned mbSleepMs=mbOff?100u:((!gMailboxOwner||!gMailboxWords)?20u:((mbIdleStreak<20u)?1u:((mbIdleStreak<60u)?4u:8u)));\n'
        '        IOSleep(mbSleepMs);\n'
        '        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n'
        '        if(!gMailboxOwner || !gMailboxWords)continue;\n'
        '        const uint32_t request=gMailboxWords[1];\n'
        '        if(request==last || request==gMailboxWords[2]){if(mbIdleStreak<100u)mbIdleStreak++;continue;}\n'
        '        mbIdleStreak=0u;\n'
        '        last=request;',
        'NativeAdrenoPublish.cpp mbIdleStreak 1/4/8ms',
    )
    pub_cpp_w = WORK / 'NativeAdrenoPublish.cpp'
    pub_cpp_w.write_text(pub_src_w, 'utf-8')
    pcmd_w = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
    pov_w = json.loads(json.dumps(gov_base))
    for r in pov_w['roots']:
        if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
            r['external-contents'] = str(pub_cpp_w)
    pov_pw = WORK / 'NativeAdrenoPublish.overlay.json'
    pov_pw.write_text(json.dumps(pov_w), 'utf-8')
    pcmd_w[pcmd_w.index('-ivfsoverlay') + 1] = str(pov_pw)
    new_pub_o = WORK / 'NativeAdrenoPublish.o'
    pcmd_w[pcmd_w.index('-o') + 1] = str(new_pub_o)
    for i in range(len(pcmd_w) - 1, -1, -1):
        if pcmd_w[i].endswith('.cpp'):
            pcmd_w[i] = str(pub_cpp_w)
            break
    ins_pw = pcmd_w.index('-cc1') + 1
    pcmd_w = pcmd_w[:ins_pw] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenGpu'), '-I', str(MAIN / 'drivers/EldenGpu/upstream'),
        '-I', str(gpu_hdrs), '-I', str(H36D_WORK / 'smmu_src'), '-I', str(gpu_opps), '-I', str(gpu_fw),
        '-I', str(gp_src / 'soc'), '-I', str(gp_src / 'soc/kits/Sm8750Platform'),
        '-I', str(gp_src / 'gpu'), '-I', str(gp_src / 'pm4'), '-I', str(gp_src / 'firmware'),
        '-I', str(gp_src / 'metal'), '-I', str(gp_src / 'smmu'),
        '-I', str(RESEARCH / 'GopFramebuffer-official'),
        '-I', str(RESEARCH / 'UniXNU-sheng/platforms/qcom/Pagani/Bluetooth'),
        '-I', str(MAIN / 'drivers/EldenSmmu'), '-I', str(MAIN / 'soc/sm8750/include'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float',
    ] + pcmd_w[ins_pw:]
    run(pcmd_w, 'compile-NativeAdrenoPublish-g162ab', gpu_cwd)
    assert_zero_fp(new_pub_o, 'NativeAdrenoPublish.o')
    _require(mod_init_size(new_pub_o) == mod_init_size(gpu_ar_dir / 'NativeAdrenoPublish.o'), 'NativeAdrenoPublish mod_init changed')
    assert_sym_parity(gpu_ar_dir / 'NativeAdrenoPublish.o', new_pub_o, 'NativeAdrenoPublish.o')
    record('NativeAdrenoPublish.o', 'libEldenGpu.a', new_pub_o, ['H39B NativeAdrenoPublish.cpp', 'drivers/EldenGpu/RuntimeSource.py'])

    new_gpu_ar = repack_archive(gpu_ar_dir, 'libEldenGpu.a', {
        'EldenGpuRuntime.o': new_gpu_rt_o,
        'NativeAdrenoPublish.o': new_pub_o,
    }, 'libEldenGpu-g162ab')
    print('[PASS] 9. libEldenGpu.a rebuilt (EldenGpuRuntime + NativeAdrenoPublish C-06, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 9b. libEldenBacklight.a (Wave C1 X-02: armLock IOSimpleLock -> IOLock + tick() direct setTimeoutMS)
    # ==================================================================
    bl_dir = WORK / 'backlight'
    bl_gen = bl_dir / 'gen'
    shutil.copytree(H36D_WORK / 'backlight/gen', bl_gen)
    bl_cpp_path = bl_gen / 'BacklightRuntime.cpp'
    bl_txt = bl_cpp_path.read_text('utf-8')
    bl_txt = rep_once(bl_txt, 'IOSimpleLock *armLock=nullptr;', 'IOLock *armLock=nullptr;', 'BL armLock type')
    _require(bl_txt.count('IOSimpleLockLock(armLock);') == 3, 'BL IOSimpleLockLock count != 3')
    bl_txt = bl_txt.replace('IOSimpleLockLock(armLock);', 'IOLockLock(armLock);')
    _require(bl_txt.count('IOSimpleLockUnlock(armLock);') == 3, 'BL IOSimpleLockUnlock count != 3')
    bl_txt = bl_txt.replace('IOSimpleLockUnlock(armLock);', 'IOLockUnlock(armLock);')
    bl_txt = rep_once(bl_txt, 'armLock=IOSimpleLockAlloc();', 'armLock=IOLockAlloc();', 'BL armLock alloc')
    bl_txt = rep_once(bl_txt, 'IOSimpleLockFree(armLock);', 'IOLockFree(armLock);', 'BL armLock free')
    bl_txt = rep_once(
        bl_txt,
        'self->arm(32);',
        'if(__atomic_load_n(&self->running,__ATOMIC_ACQUIRE)&&self->timer)self->timer->setTimeoutMS(32);',
        'BL tick direct setTimeoutMS(32)',
    )
    bl_txt = rep_once(
        bl_txt,
        'if(!off && logicalLevel!=self->fade.to)self->arm(8);',
        'if(!off && logicalLevel!=self->fade.to && __atomic_load_n(&self->running,__ATOMIC_ACQUIRE) && self->timer)self->timer->setTimeoutMS(8);',
        'BL tick direct setTimeoutMS(8)',
    )
    _require('IOSimpleLock' not in bl_txt, 'BL still references IOSimpleLock')
    bl_cpp_path.write_text(bl_txt, 'utf-8')
    bl_cmd = strip_ubsan_and_fp(list(nres[str(hid_jidx)]['command']))
    if '-ivfsoverlay' in bl_cmd:
        bvi = bl_cmd.index('-ivfsoverlay') + 1
        bov = json.loads(pathlib.Path(bl_cmd[bvi]).read_text('utf-8'))
        bov['fallthrough'] = True
        bov_p = bl_dir / 'BacklightRuntime.overlay.json'
        bov_p.write_text(json.dumps(bov), 'utf-8')
        bl_cmd[bvi] = str(bov_p)
    old_bsrc = next(x for x in bl_cmd if x.endswith('/NativeHidInput.cpp'))
    bl_cmd[bl_cmd.index(old_bsrc)] = str(bl_cpp_path)
    bl_raw_o = bl_dir / 'BacklightRuntime.raw.o'
    bl_late_o = bl_dir / 'BacklightRuntime.late.o'
    bl_cmd[bl_cmd.index('-o') + 1] = str(bl_raw_o)
    ins_b = bl_cmd.index('-cc1') + 1
    bl_incs = [
        bl_gen,
        MAIN / 'drivers/EldenBacklight',
        MAIN / 'profiles/v91/sources/backlight',
        MAIN / 'profiles/v91/sources/backlight-generated',
        MAIN / 'drivers/EldenPmicGlink',
        MAIN / 'drivers/EldenCamera',
        MAIN / 'package',
        MAIN / 'soc/sm8750/include',
    ]
    bl_inc_flags = [*MACRO_PREFIX_FLAGS]
    for inc in bl_incs:
        bl_inc_flags += ['-I', str(inc)]
    bl_cmd = bl_cmd[:ins_b] + bl_inc_flags + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float'] + bl_cmd[ins_b:]
    run(bl_cmd, 'compile-BacklightRuntime-g162ab', disp_cwd)
    run([
        LLVM_OBJCOPY, '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_BacklightRuntime.cpp',
        str(bl_raw_o), str(bl_late_o),
    ], 'late-BacklightRuntime-g162ab', WORK)
    assert_zero_fp(bl_late_o, 'BacklightRuntime.late.o')
    _require(mod_init_size(bl_late_o) == 0, 'BacklightRuntime.late.o mod_init != 0')
    bl_nm = subprocess.check_output([str(LLVM_NM), str(bl_late_o)], text=True)
    _require('_IOSimpleLockLock' not in bl_nm and '_IOSimpleLockAlloc' not in bl_nm, 'BacklightRuntime.late.o still references IOSimpleLock')
    _require(('_IOLockLock' in bl_nm or '_lck_mtx_lock' in bl_nm) and '_IOLockAlloc' in bl_nm, 'BacklightRuntime.late.o missing IOLock symbols')
    bl_ar_dir = bl_dir / 'ar'
    bl_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H36D_WORK / 'backlight/libEldenBacklight.a')], 'bl-extract-g162ab', bl_ar_dir)
    assert_sym_parity(
        bl_ar_dir / 'BacklightRuntime.late.o', bl_late_o, 'BacklightRuntime.late.o',
        allow_added_undef={'_IOLockAlloc', '_IOLockFree', '_IOLockLock', '_IOLockUnlock'},
    )
    new_bl_ar = repack_archive(bl_ar_dir, 'libEldenBacklight.a', {'BacklightRuntime.late.o': bl_late_o}, 'libEldenBacklight-g162ab')
    record('BacklightRuntime.late.o', 'libEldenBacklight.a', bl_late_o, ['H36D BacklightRuntime.cpp + Wave C1 X-02 IOLock/ABBA fix'])
    print('[PASS] 9b. libEldenBacklight.a rebuilt (X-02 IOLock, zero IOSimpleLock, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 10. libEldenVideo.a: PianoVideo.late.o
    # ==================================================================
    vid_ar_dir = WORK / 'vid_ar'
    vid_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H36D_WORK / 'vid_ar/libEldenVideo.a')], 'vid-extract', vid_ar_dir)
    vid_dir = MAIN / 'drivers/EldenVideo'
    research_piano = RESEARCH / 'UniXNU-xiaomipad8pro-lenzhang'
    vstage = WORK / 'vid_stage_inc'
    vstage.mkdir()
    for hdr in ('PianoFirmware.h', 'PianoExtraRamKernel.h', 'PianoExtraRamSysctl.h'):
        loc = vid_dir / 'include' / hdr
        shutil.copy2(loc if loc.is_file() else research_piano / 'package/include' / hdr, vstage / hdr)
    vcmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
    vvi = vcmd.index('-ivfsoverlay') + 1
    vov = json.loads(pathlib.Path(vcmd[vvi]).read_text('utf-8'))
    vov['fallthrough'] = True
    patch_vfs_overlay(vov, {'NativeHidInput.cpp': str(vid_dir / 'PianoVideo.cpp')})
    vov_p = WORK / 'PianoVideo.overlay.json'
    vov_p.write_text(json.dumps(vov), 'utf-8')
    vcmd[vvi] = str(vov_p)
    for i in range(len(vcmd) - 1, -1, -1):
        if vcmd[i].endswith('.cpp'):
            vcmd[i] = str(vid_dir / 'PianoVideo.cpp')
            break
    raw_vid_o = WORK / 'PianoVideo.raw.o'
    new_vid_o = WORK / 'PianoVideo.late.o'
    vcmd[vcmd.index('-o') + 1] = str(raw_vid_o)
    ins_v = vcmd.index('-cc1') + 1
    vcmd = vcmd[:ins_v] + [
        *MACRO_PREFIX_FLAGS, '-I', str(vid_dir), '-I', str(vid_dir / 'include'),
        '-I', str(vstage), '-I', str(vid_dir / 'common'), '-I', str(MAIN / 'soc/sm8750/include'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + vcmd[ins_v:]
    run(vcmd, 'compile-PianoVideo-g162ab', disp_cwd)
    strip_mod_init_if_needed(raw_vid_o, new_vid_o, 'PianoVideo')
    assert_zero_fp(new_vid_o, 'PianoVideo.late.o')
    assert_sym_parity(vid_ar_dir / 'PianoVideo.late.o', new_vid_o, 'PianoVideo.late.o')
    record('PianoVideo.late.o', 'libEldenVideo.a', new_vid_o, ['drivers/EldenVideo/PianoVideo.cpp'])
    new_vid_ar = repack_archive(vid_ar_dir, 'libEldenVideo.a', {'PianoVideo.late.o': new_vid_o}, 'libEldenVideo-g162ab')
    print('[PASS] 10. libEldenVideo.a rebuilt (PianoVideo lock-free atomics, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 11. libEldenWave142Hw2Guards.a: EldenWifiR159Keepalive.o + AudioPcm.o + AudioReachTopology.o
    # ==================================================================
    w142_ar_dir = WORK / 'wave142hw2_ar'
    w142_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(H37D_WORK / 'wave142hw2_ar/libEldenWave142Hw2Guards.a')], 'w142-extract', w142_ar_dir)
    new_r159_o = WORK / 'EldenWifiR159Keepalive.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(MAIN / 'drivers/EldenWifi'),
        '-c', str(MAIN / 'drivers/EldenWifi/EldenWifiR159Keepalive.c'), '-o', str(new_r159_o),
    ], 'compile-EldenWifiR159Keepalive-g162ab', WORK)
    assert_zero_fp(new_r159_o, 'EldenWifiR159Keepalive.o')
    _require(mod_init_size(new_r159_o) == 0, 'EldenWifiR159Keepalive mod_init != 0')
    assert_sym_parity(w142_ar_dir / 'EldenWifiR159Keepalive.o', new_r159_o, 'EldenWifiR159Keepalive.o')
    record('EldenWifiR159Keepalive.o', 'libEldenWave142Hw2Guards.a', new_r159_o, [
        'drivers/EldenWifi/EldenWifiR159Keepalive.c',
        'drivers/EldenWifi/EldenWifiR159Keepalive.h',
    ])

    new_aud_o = WORK / 'AudioPcm.o'
    aud_dir = MAIN / 'drivers/EldenAudio'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(aud_dir),
        '-c', str(aud_dir / 'AudioPcm.c'), '-o', str(new_aud_o),
    ], 'compile-AudioPcm-g162ab', WORK)
    assert_zero_fp(new_aud_o, 'AudioPcm.o')
    _require(mod_init_size(new_aud_o) == 0, 'AudioPcm mod_init != 0')
    assert_sym_parity(w142_ar_dir / 'AudioPcm.o', new_aud_o, 'AudioPcm.o')
    record('AudioPcm.o', 'libEldenWave142Hw2Guards.a', new_aud_o, ['drivers/EldenAudio/AudioPcm.c', 'drivers/EldenAudio/EldenAudioSafetyGate.h'])

    new_art_o = WORK / 'AudioReachTopology.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(aud_dir),
        '-c', str(aud_dir / 'AudioReachTopology.c'), '-o', str(new_art_o),
    ], 'compile-AudioReachTopology-g162ab', WORK)
    assert_zero_fp(new_art_o, 'AudioReachTopology.o')
    _require(mod_init_size(new_art_o) == 0, 'AudioReachTopology mod_init != 0')
    assert_sym_parity(w142_ar_dir / 'AudioReachTopology.o', new_art_o, 'AudioReachTopology.o')
    record('AudioReachTopology.o', 'libEldenWave142Hw2Guards.a', new_art_o, ['drivers/EldenAudio/AudioReachTopology.c', 'drivers/EldenAudio/EldenAudioSafetyGate.h'])

    new_tl_o = WORK / 'EldenTouchLatch.o'
    tl_dir = MAIN / 'drivers/EldenNvt36536'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        *MACRO_PREFIX_FLAGS, '-I', str(tl_dir),
        '-c', str(tl_dir / 'EldenTouchLatch.c'), '-o', str(new_tl_o),
    ], 'compile-EldenTouchLatch-g162ab', WORK)
    assert_zero_fp(new_tl_o, 'EldenTouchLatch.o')
    _require(mod_init_size(new_tl_o) == 0, 'EldenTouchLatch mod_init != 0')
    assert_sym_parity(w142_ar_dir / 'EldenTouchLatch.o', new_tl_o, 'EldenTouchLatch.o')
    record('EldenTouchLatch.o', 'libEldenWave142Hw2Guards.a', new_tl_o, [
        'drivers/EldenNvt36536/EldenTouchLatch.c',
        'drivers/EldenNvt36536/EldenTouchLatch.h',
    ])

    new_w142_ar = repack_archive(w142_ar_dir, 'libEldenWave142Hw2Guards.a', {
        'EldenWifiR159Keepalive.o': new_r159_o,
        'AudioPcm.o': new_aud_o,
        'AudioReachTopology.o': new_art_o,
        'EldenTouchLatch.o': new_tl_o,
    }, 'libEldenWave142Hw2Guards-g162ab')
    print('[PASS] 11. libEldenWave142Hw2Guards.a rebuilt (R159+11d + AudioPcm + AudioReachTopology + EldenTouchLatch, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 11c. libEldenRtc.a: Native.o (includes EldenAudioSafetyGate.c per-channel DC fix)
    # ==================================================================
    rtc_ar_dir = WORK / 'rtc_ar'
    rtc_ar_dir.mkdir()
    run([LLVM_AR, 'x', str(REC_WORK / 'archives/rtc_ar/libEldenRtc.a')], 'rtc-extract', rtc_ar_dir)
    rtc_src = MAIN / 'drivers/EldenRtc/Native.cpp'
    rcmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
    rvi = rcmd.index('-ivfsoverlay') + 1
    rov = json.loads(pathlib.Path(rcmd[rvi]).read_text('utf-8'))
    rov['fallthrough'] = True
    patch_vfs_overlay(rov, {'NativeHidInput.cpp': str(rtc_src)})
    rov_p = WORK / 'EldenRtcNative.overlay.json'
    rov_p.write_text(json.dumps(rov), 'utf-8')
    rcmd[rvi] = str(rov_p)
    for i in range(len(rcmd) - 1, -1, -1):
        if rcmd[i].endswith('.cpp'):
            rcmd[i] = str(rtc_src)
            break
    new_rtc_o = WORK / 'EldenRtcNative.o'
    rcmd[rcmd.index('-o') + 1] = str(new_rtc_o)
    rcmd = [a for a in rcmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_r = rcmd.index('-cc1') + 1
    rcmd = rcmd[:ins_r] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenRtc'),
        '-I', str(aud_dir),
        '-I', str(MAIN / 'drivers/EldenMic'),
        '-I', str(MAIN / 'drivers/EldenNvt36536'),
        '-I', str(MAIN / 'drivers/EldenPen'),
        '-I', str(MAIN / 'drivers/EldenStorage'),
        '-I', str(MAIN / 'drivers/EldenCamera'),
        '-I', str(MAIN / 'drivers/EldenHaptics'),
        '-I', str(MAIN / 'drivers/EldenAppleIdCompat'),
        '-I', str(MAIN / 'drivers/EldenVideo'),
        '-no-implicit-float',
    ] + rcmd[ins_r:]
    inso_r = rcmd.index('-o')
    rcmd = rcmd[:inso_r] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + rcmd[inso_r:]
    run(rcmd, 'compile-EldenRtcNative-g162ab', disp_cwd)
    assert_zero_fp(new_rtc_o, 'EldenRtcNative.o')
    _require(mod_init_size(new_rtc_o) == mod_init_size(rtc_ar_dir / 'Native.o'), 'EldenRtc Native.o mod_init changed')
    assert_sym_parity(rtc_ar_dir / 'Native.o', new_rtc_o, 'EldenRtc/Native.o')
    new_rtc_ar = repack_archive(rtc_ar_dir, 'libEldenRtc.a', {'Native.o': new_rtc_o}, 'libEldenRtc-g162ab')
    record('EldenRtc/Native.o', 'libEldenRtc.a', new_rtc_o, ['drivers/EldenRtc/Native.cpp', 'drivers/EldenAudio/EldenAudioSafetyGate.c', 'drivers/EldenAudio/EldenAudioSafetyGate.h'])
    print('[PASS] 11c. libEldenRtc.a rebuilt (Native.o w/ per-channel DC EldenAudioSafetyGate, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 11b. libArmDTPlatform.a: ArmDTPlatform.o (G16.1-UX-02)
    # ==================================================================
    ap_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/ArmDTPlatform.cpp'))
    ap_src = MAIN / 'drivers/EldenRtc/upstream/ArmDTPlatform.cpp'
    ap_cmd = strip_ubsan_and_fp(list(nres[str(ap_idx)]['command']))
    cleaned_ap = []
    i_ap = 0
    while i_ap < len(ap_cmd):
        if ap_cmd[i_ap] == '-target-feature' and i_ap + 1 < len(ap_cmd) and ap_cmd[i_ap + 1] in ('+fp-armv8', '+neon'):
            i_ap += 2
            continue
        cleaned_ap.append(ap_cmd[i_ap])
        i_ap += 1
    ap_cmd = cleaned_ap
    if '-ivfsoverlay' in ap_cmd:
        ap_vi = ap_cmd.index('-ivfsoverlay') + 1
        ap_ov = json.loads(pathlib.Path(ap_cmd[ap_vi]).read_text('utf-8'))
        ap_ov['fallthrough'] = True
        ap_ov_p = WORK / 'ArmDTPlatform.overlay.json'
        ap_ov_p.write_text(json.dumps(ap_ov), 'utf-8')
        ap_cmd[ap_vi] = str(ap_ov_p)
    old_ap = next(x for x in ap_cmd if x.endswith('/ArmDTPlatform.cpp'))
    ap_cmd[ap_cmd.index(old_ap)] = str(ap_src)
    new_ap_o = WORK / 'ArmDTPlatform.o'
    ap_cmd[ap_cmd.index('-o') + 1] = str(new_ap_o)
    ap_cmd = [a for a in ap_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_ap = ap_cmd.index('-cc1') + 1
    ap_cmd = ap_cmd[:ins_ap] + [*MACRO_PREFIX_FLAGS, '-no-implicit-float'] + ap_cmd[ins_ap:]
    inso_ap = ap_cmd.index('-o')
    ap_cmd = ap_cmd[:inso_ap] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ap_cmd[inso_ap:]
    run(ap_cmd, 'compile-ArmDTPlatform-g162ab', gpu_cwd)
    assert_zero_fp(new_ap_o, 'ArmDTPlatform.o')
    _require(mod_init_size(new_ap_o) == 8, f'ArmDTPlatform.o mod_init expected 8 B, got {mod_init_size(new_ap_o)}')
    assert_sym_parity(H38_WORK / 'platform_ar/ArmDTPlatform.o', new_ap_o, 'ArmDTPlatform.o', allow_added_undef={'_strlen'})
    ap_bytes = new_ap_o.read_bytes()
    for tok in (b'elden-dyn-dispmode', b'elden-app-variant', b'elden-thin-bezel', b'subtype=%u', b'H14G'):
        _require(tok in ap_bytes, f'Missing G16.1-UX-02 token in ArmDTPlatform.o: {tok!r}')
    plat_ar_dir = WORK / 'platform_ar'
    plat_ar_dir.mkdir()
    shutil.copy2(new_ap_o, plat_ar_dir / 'ArmDTPlatform.o')
    new_plat_ar = plat_ar_dir / 'libArmDTPlatform.a'
    run([LLVM_AR, '--format=darwin', 'rcs', new_plat_ar, 'ArmDTPlatform.o'], 'ar-libArmDTPlatform-g162ab', plat_ar_dir)
    record('ArmDTPlatform.o', 'libArmDTPlatform.a', new_ap_o, ['drivers/EldenRtc/upstream/ArmDTPlatform.cpp'])
    print('[PASS] 11b. libArmDTPlatform.a rebuilt (G16.1-UX-02 decouple sc14/2732 + overrides, mod_init=8B, 0 FP/SIMD)', flush=True)

    # 11d. EldenCompatC321.o rebuilt from MAIN EldenCompatInject.c with all 7 symbols namespaced *_c321
    #      so it does not collide with libEldenRtc.a(Native.o), which exports the un-suffixed pair.
    new_c321_o = WORK / 'EldenCompatC321.o'
    run([
        CLANG, '-target', 'arm64-apple-ios17.0.0',
        '-ffreestanding', '-fno-builtin', '-fno-common', '-mgeneral-regs-only', '-O2',
        *MACRO_PREFIX_FLAGS,
        '-I', str(MAIN / 'drivers/EldenAppleIdCompat'),
        '-Delden_compat_library_for_path=elden_compat_library_for_path_c321',
        '-Delden_compat_library_for_path_v2=elden_compat_library_for_path_v2_c321',
        '-Delden_compat_is_appstore_container=elden_compat_is_appstore_container_c321',
        '-Delden_compat_apply_amfi_dyld_flags=elden_compat_apply_amfi_dyld_flags_c321',
        '-Delden_vfs_strip_fencrypted_open_mode=elden_vfs_strip_fencrypted_open_mode_c321',
        '-Delden_compat_is_internal_library=elden_compat_is_internal_library_c321',
        '-Delden_compat_requires_readonly_mount=elden_compat_requires_readonly_mount_c321',
        '-c', str(MAIN / 'drivers/EldenAppleIdCompat/EldenCompatInject.c'),
        '-o', str(new_c321_o),
    ], 'compile-EldenCompatC321-g162ab', WORK)
    assert_zero_fp(new_c321_o, 'EldenCompatC321.o')
    _require(mod_init_size(new_c321_o) == 0, 'EldenCompatC321.o has mod_init')
    record('EldenCompatC321.o', 'xnu-obj', new_c321_o, ['drivers/EldenAppleIdCompat/EldenCompatInject.c'])
    print('[PASS] 11d. EldenCompatC321.o rebuilt (*_c321 namespaced, 0 FP/SIMD)', flush=True)

    # ==================================================================
    # 12. Link native.macho atop StageB, enforce Prelink 30/30 + IOHIDEventDriver + AMFI poke
    # ==================================================================
    lc = json.loads((STAGEB_WORK / 'link_cmd.json').read_text('utf-8'))
    fl_in = (STAGEB_WORK / 'link.filelist').read_text('utf-8').splitlines()
    obj_swaps = {
        '/cpu.o': str(cpu_obj),
        '/sched_clutch.o': str(sc_obj),
        '/EldenBootUiTraceProbe.o': str(uit_obj),
        '/EldenBootDiagExport.o': str(bde_obj),
        '/kern_exec.o': str(ke_obj),
        '/vm_unix.o': str(vm_obj),
        '/vm_compressor.o': str(vc_obj),
        '/EldenCompatC321.o': str(new_c321_o),
    }
    obj_cnt = {k: 0 for k in obj_swaps}
    fl_out = []
    for line in fl_in:
        swapped = False
        for suf, dst in obj_swaps.items():
            if line.endswith(suf):
                fl_out.append(dst)
                obj_cnt[suf] += 1
                swapped = True
                break
        if not swapped:
            fl_out.append(line)
    _require(all(v == 1 for v in obj_cnt.values()), f'Unexpected XNU obj swaps in filelist: {obj_cnt}')
    new_fl = WORK / 'link.filelist'
    new_fl.write_text('\n'.join(fl_out) + '\n', 'utf-8')

    ar_map = {
        '/libShengUfs.a': new_ufs_ar,
        '/libNativeLegacyDisplay.late.a': new_disp_ar,
        '/libEldenAdspRuntime.a': new_adsp_ar,
        '/libEldenPmicClient.a': new_pmic_ar,
        '/libEldenBluetooth.a': new_bt_ar,
        '/libEldenPcie.a': new_pcie_ar,
        '/libEldenHaptics.a': new_hap_ar,
        '/libEldenGpu.a': new_gpu_ar,
        '/libEldenBacklight.a': new_bl_ar,
        '/libEldenVideo.a': new_vid_ar,
        '/libEldenWave142Hw2Guards.a': new_w142_ar,
        '/libArmDTPlatform.a': new_plat_ar,
        '/libEldenRtc.a': new_rtc_ar,
    }
    ar_cnt = {k: 0 for k in ar_map}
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
        elif a.endswith('/link.filelist') or a == '-filelist':
            if a == '-filelist':
                new_lc += ['-filelist', str(new_fl)]
                skip_next = True
            else:
                new_lc.append(str(new_fl))
        else:
            replaced = False
            for suf, dst in ar_map.items():
                if a.endswith(suf):
                    new_lc.append(('-Wl,-force_load,' if a.startswith('-Wl,-force_load,') else '') + str(dst))
                    ar_cnt[suf] += 1
                    replaced = True
                    break
            if not replaced:
                new_lc.append(a)
    _require(all(v == 1 for v in ar_cnt.values()), f'Unexpected archive swaps: {ar_cnt}')
    (WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), 'utf-8')
    run(new_lc, 'link-g162ab-stageb-110g', WORK)
    mi = mod_init_size(native_macho)
    _require(mi == 824, f'mod_init expected 824 B, got {mi}')
    nb = native_macho.read_bytes()
    for tok in (
        b'ELDEN_FPDEC_LAUNCH', b'ELDEN_ANISETTED_LAUNCH', b'ELDEN_SAPD_LAUNCH', b'elden_fp',
        b'libunixnu_apple_auth_store.dylib', b'ELDEN_SB_FULLSCREEN', b'ELDEN_SCREEN_CLASS',
        b'elden-sb-fullscreen', b'ipad13,4-v9', b'elden-gpu-max-opp', b'elden-gpu-idle-filter',
        b'late-attach KEV_DL_IF_ATTACHED', b'ELDEN_DATA RESET_FENCE_FROM_HALT',
    ):
        _require(tok in nb, f'native.macho missing required token: {tok!r}')
    for bad_tok in (b'mac-address-wifi0', b'SBChamoisWindowingEnabled', b'AppWindowGroupingBehavior'):
        _require(bad_tok not in nb, f'native.macho contains forbidden token: {bad_tok!r}')
    print(f'[PASS] 12a. native.macho linked ({len(nb)} B, mod_init={mi} B, StageB+P0 tokens verified, mac-address-wifi0=0)', flush=True)

    kc = WORK / 'kernel.macho'
    kjson = WORK / 'kernel.json'
    orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((MAIN / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    roots = list(pplan['roots'])
    early_inits = list(pplan.get('early-security-initializers', pplan.get('early_security_initializers', [])))
    # Prelink anti-black-screen redline assertions
    _require(len(roots) == REQUIRED_PRELINK_ROOTS_COUNT, f'Prelink roots count {len(roots)} != {REQUIRED_PRELINK_ROOTS_COUNT}')
    _require(REQUIRED_CODELESS_COMPONENT in roots, f'Prelink roots missing {REQUIRED_CODELESS_COMPONENT}')
    _require(REQUIRED_EARLY_SECURITY_INIT in early_inits, f'Prelink early-security-init missing {REQUIRED_EARLY_SECURITY_INIT}')
    pre = [
        sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
        '--kernel', str(native_macho),
        '--prelinked', str(ORIG_KC),
        '--slide=' + str(orig_meta['slide']),
        '--output', str(kc),
    ]
    for n in roots:
        pre += ['--root', n]
    for n in early_inits:
        pre += ['--early-security-init', n]
    run(pre, 'prelink-g162ab-stageb-110g', WORK)
    meta = json.loads(kjson.read_text('utf-8'))
    _require(verify_original_executables(kc, meta, orig_meta['original_executable_sha256']) == 30, 'Prelink != 30')
    _require(REQUIRED_CODELESS_COMPONENT in meta.get('codeless_components', []),
             f'Prelink meta codeless_components missing {REQUIRED_CODELESS_COMPONENT}: {meta.get("codeless_components")}')
    print(f'[PASS] 12b. Prelink 30/30 + codeless={meta.get("codeless_components")} ({kc.stat().st_size} B)', flush=True)

    entry_dir = WORK / 'entry'
    run([sys.executable, str(MAIN / 'tools/prepare_v91_entry.py'),
         '--kernel', str(kc), '--plan', str(kjson),
         '--output', str(entry_dir), '--clang', str(CLANG)], 'entry-g162ab-stageb-110g', WORK)
    entry_res = json.loads((entry_dir / 'result.json').read_text('utf-8'))
    _require(entry_res['amfi']['address'] == hex(REQUIRED_AMFI_POKE_ADDR) and entry_res['amfi']['after'] == hex(REQUIRED_AMFI_POKE_AFTER),
             f'Unexpected AMFI poke result: {entry_res["amfi"]}')
    ek_b = (entry_dir / 'kernel.macho').read_bytes()
    import make_entry_probe_kernel as maker  # noqa: E402
    amfi_off = maker.locate(ek_b, REQUIRED_AMFI_POKE_ADDR)[1]
    amfi_word = struct.unpack_from('<I', ek_b, amfi_off)[0]
    _require(amfi_word == REQUIRED_AMFI_POKE_AFTER, f'AMFI poke mismatch in entry kernel: {hex(amfi_word)}')
    print(f'[PASS] 12c. Entry wrapped & AMFI poke verified ({hex(REQUIRED_AMFI_POKE_ADDR)}={hex(amfi_word)})', flush=True)

    # ==================================================================
    # 13. AVB-sign [G162AB-StageB]-110g atop verified V4D_IMG StageB base
    # ==================================================================
    import zlib
    v4d_raw, decomp_v4d, fat_off, fat_v4d = extract_fat(V4D_IMG)
    loader_b = fat_v4d.read('EFI/BOOT/BOOTAA64.EFI')
    data_b = fat_v4d.read('EFI/UniXNU/Payloads/data.packed')
    adt_b = fat_v4d.read('EFI/UniXNU/Payloads/kernel.macho.adt')
    gpu_v4d = fat_v4d.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon')
    tc_v4d = fat_v4d.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
    shim_b = decomp_v4d[:0x1000]
    uefi_b = decomp_v4d[0x1000:fat_off]

    # Verify StageB FairPlay assets + XR10 (or swapped W1-D) Metal bundle inside v4d gpuaddon
    gpu_list = parse_gpuaddon_ngpuadd2(gpu_v4d)
    metal_swap_bin = OUT_WIN / 'NativeAdrenoMetalV2-g162-w1d-arm64'
    metal_swap_cdh_p = OUT_WIN / 'NativeAdrenoMetalV2-g162-w1d-arm64.cdhash'
    metal_swap_cdh_hex = ''
    metal_swap_sha_hex = ''
    if metal_swap_bin.is_file() and metal_swap_cdh_p.is_file():
        metal_swap_cdh_hex = metal_swap_cdh_p.read_text('utf-8').strip().lower()
        _require(re.fullmatch(r'[0-9a-f]{40}', metal_swap_cdh_hex) is not None, f'bad metal cdhash: {metal_swap_cdh_hex!r}')
        m_bytes = metal_swap_bin.read_bytes()
        for mtok in (b'1425-c123-lmwld', b'-sccpfull1', b'rpso boimp ok'):
            _require(mtok in m_bytes, f'swapped Metal bundle missing required marker {mtok!r}')
        metal_swap_sha_hex = hashlib.sha256(m_bytes).hexdigest()
        m_packed = zlib.compress(m_bytes, level=9)
        m_swapped = 0
        new_gpu_list = []
        for rel, mode, rs, packed in gpu_list:
            if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
                new_gpu_list.append((rel, mode, len(m_bytes), m_packed))
                m_swapped += 1
            else:
                new_gpu_list.append((rel, mode, rs, packed))
        _require(m_swapped == 1, f'expected 1 NativeAdrenoMetalV2 in gpuaddon, got {m_swapped}')
        gpu_v4d = build_gpuaddon_ngpuadd2(new_gpu_list)
        gpu_list = new_gpu_list
        tc_v4d = patch_trustcache_add(tc_v4d, [bytes.fromhex(metal_swap_cdh_hex)])
        print(f'[PASS] 13a-metal. NativeAdrenoMetalV2 -> {len(m_bytes)} B sha256={metal_swap_sha_hex[:16]}... CDHash={metal_swap_cdh_hex} (trustcache updated)', flush=True)
    if lan_swap_cdh_hex:
        lan_bytes = lan_swap_bin.read_bytes()
        _require(b'/kthreads' in lan_bytes and b'buffered_bytes=0' in lan_bytes, 'swapped laninstalld missing /kthreads or bare /gpu-diag fix')
        lan_packed = zlib.compress(lan_bytes, level=9)
        swapped = 0
        new_gpu_list = []
        for rel, mode, rs, packed in gpu_list:
            if rel == 'bin/elden-laninstalld':
                new_gpu_list.append((rel, mode, len(lan_bytes), lan_packed))
                swapped += 1
            else:
                new_gpu_list.append((rel, mode, rs, packed))
        _require(swapped == 1, f'expected 1 bin/elden-laninstalld in gpuaddon, got {swapped}')
        gpu_v4d = build_gpuaddon_ngpuadd2(new_gpu_list)
        gpu_list = new_gpu_list
        tc_v4d = patch_trustcache_add(tc_v4d, [bytes.fromhex(lan_swap_cdh_hex)])
        print(f'[PASS] 13a-swap. bin/elden-laninstalld -> {len(lan_bytes)} B CDHash={lan_swap_cdh_hex} (trustcache updated)', flush=True)
    gpu_entries = {rel: (rs, packed) for rel, _mode, rs, packed in gpu_list}
    for req_rel in (
        'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2',
        'bin/fpdec_y700',
        'lib/libunixnu_apple_auth_store.dylib',
        'lib/libredwood26_store.dylib',
        'bin/unixnu-anisetted',
        'bin/unixnu-sapd',
        'bin/elden-laninstalld',
    ):
        _require(req_rel in gpu_entries, f'v4d gpuaddon missing StageB asset: {req_rel}')
    v4d_metal_sha = hashlib.sha256(zlib.decompress(gpu_entries['addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2'][1])).hexdigest()
    expected_m_sha = metal_swap_sha_hex if metal_swap_sha_hex else EXPECTED_METAL_SHA
    _require(v4d_metal_sha == expected_m_sha, f'Metal SHA mismatch: {v4d_metal_sha} != {expected_m_sha}')
    print(f'[PASS] 13a. StageB v4d gpuaddon verified ({len(gpu_entries)} entries, Metal SHA={v4d_metal_sha[:16]}... OK)', flush=True)

    base_toml = fat_v4d.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    base_tpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', base_toml)
    _require('amfi_get_out_of_my_way' not in base_tpl, 'v4d unixnu.toml unexpectedly contains amfi_get_out_of_my_way')
    base_tpl = re.sub(r'title = "[^"]+"', 'title = "UniXNU Stage7 G162AB-StageB-110g (P0 Source + v4d Base)"', base_tpl, count=1)
    old_args = re.search(r'id = "xnu".*?args = "([^"]+)"', base_tpl, re.S).group(1)

    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    def ensure_args(raw_args: str, add_toks: tuple[str, ...]) -> str:
        toks = raw_args.split()
        for t in add_toks:
            if t not in toks:
                toks.append(t)
        return ' '.join(toks)

    def make_img(name: str, new_args: str, tc_blob: bytes, gpu_blob: bytes, max_args: int = 1023) -> dict:
        expanded = new_args.replace('@SESSION@', '0' * 16)
        alen = len(expanded.encode('utf-8'))
        _require(alen <= max_args and alen <= 1023, f'{name}: boot-args {alen} B > max {max_args} B')
        toks = set(expanded.split())
        _require('amfi_get_out_of_my_way' not in toks, 'amfi_get_out_of_my_way present')
        for req in (
            'elden-audio=0', 'efcc=0', 'elden-dpu-panel-off=0', 'elden-gop-console',
            'elden-wifi-aspm=0', 'elden-thermal-profile=0',
            'elden-screen-class=14', 'elden-model=ipad13,4', 'elden-stage-manager=1', 'efp=3',
        ):
            _require(req in toks, f'{name}: missing required boot-arg {req}')
        _require('elden-mg-clean=1' not in toks, f'{name}: permanent elden-mg-clean=1 should be reclaimed')
        _require('efcc=1' not in toks, f'{name}: forbidden efcc=1 present')
        _require('elden-smmu-huge=1' not in toks, f'{name}: permanently forbidden elden-smmu-huge=1 present')
        for req_wa in ('elden-touch-fast=1', 'elden-touch-latch=1', 'elden-touch-burst-ms=220', 'gpu-dcvs-active-min=4', 'elden-prime-first=1'):
            _require(req_wa in toks, f'{name}: missing Wave A boot-arg {req_wa}')
        tpl = base_tpl.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        _require('amfi_get_out_of_my_way' not in tpl, 'amfi_get_out_of_my_way present in unixnu.toml')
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
        _require(free_b > 524288, 'FAT16 free bytes <= 512 KiB')
        payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=9, mtime=0)
        _require(len(payload) <= 38_350_000, f'UEFI gzip {len(payload)} > 38,350,000 B')
        hdr = bytearray(v4d_raw[:4096])
        struct.pack_into('<I', hdr, 8, len(payload))
        kpad = (len(payload) + 4095) & ~4095
        out_p = OUT_WIN / name
        out_p.write_bytes(bytes(hdr) + payload + bytes(kpad - len(payload)))
        subprocess.run(
            avbtool + [
                'add_hash_footer', '--image', str(out_p),
                '--partition_size', '100663296', '--partition_name', 'boot',
                '--algorithm', 'SHA256_RSA4096', '--key', str(avb_key),
                '--rollback_index', '1738713600', '--rollback_index_location', '0',
                '--salt', stock_meta['hashes']['boot'][1].hex(),
            ] + prop_args,
            check=True,
        )
        chk = check_image(out_p, 'boot_a')
        _require(dict(chk.props) == stock_meta['props'], 'AVB props mismatch')
        run([
            sys.executable, str(MAIN / 'tools/ci_kernel_check.py'),
            '--macho', str(native_macho), '--expect-mod-init', '824',
            '--boot-img', str(out_p), '--max-boot-args', str(max_args),
            '--require-avb', '--llvm-objdump', str(LLVM_OBJDUMP),
        ], f'ci-check-{name}', WORK)
        print(f'[PASS] 13b. {name} session={sess} sha256={chk.sha256} args={alen}B gzip={len(payload)}B AVB=OK CI_FAT16=PASS', flush=True)
        return {
            'file': name, 'session': sess, 'sha256': chk.sha256,
            'args_len': alen, 'args_headroom_1023': 1023 - alen,
            'args': new_args.replace('@SESSION@', sess),
            'uefi_gzip_bytes': len(payload),
            'gzip_headroom_bytes': 38_350_000 - len(payload),
            'fat_free_bytes': free_b, 'avb_rollback_index': 1738713600,
        }

    # Wave B (Touch power balance): elden-touch-fast=1 elden-touch-latch=1 (<= 900 B for 120hz-full, keep all safety locks)
    args_stageb_p0 = ensure_args(old_args, ('elden-wifi-aspm=0', 'elden-thermal-profile=0'))
    _drop_wa = {'elden-mg-clean=1', 'elden-cpu-cap0=2496000', 'elden-cpu-cap1=2841600', 'elden-gpu-max-opp=8'}
    _rep_wa = {
        'elden-touch-fast=0': 'elden-touch-fast=1',
        'elden-touch-latch=0': 'elden-touch-latch=1',
        'elden-touch-burst-ms=180': 'elden-touch-burst-ms=220',
        'gpu-dcvs-active-min=3': 'gpu-dcvs-active-min=4',
        'elden-prime-first=0': 'elden-prime-first=1',
    }
    args_stageb_p0 = ' '.join(_rep_wa.get(t, t) for t in args_stageb_p0.split() if t not in _drop_wa)
    args_stageb_p0 = ensure_args(args_stageb_p0, (
        'elden-touch-fast=1', 'elden-touch-latch=1', 'elden-touch-burst-ms=220',
        'gpu-dcvs-active-min=4', 'elden-prime-first=1',
    ))
    images = [
        make_img('boot-signed-g162ab-stageb-110g-120hz-full.img', args_stageb_p0, tc_v4d, gpu_v4d, max_args=900),
    ]
    # Optional matching 120hz-pixreg-bench image using staged adrenoprobed-pixreg-arm64 (198688 B) + same Metal bundle
    pixreg_bin_p = OUT_WIN / 'adrenoprobed-pixreg-arm64'
    if pixreg_bin_p.is_file():
        pr_raw = pixreg_bin_p.read_bytes()
        _require(len(pr_raw) == 198688, f'unexpected pixreg adrenoprobed size {len(pr_raw)}')
        pr_probe = ('bin/adrenoprobed', 0o755, len(pr_raw), zlib.compress(pr_raw, level=9))
        _ncmds = struct.unpack_from('<I', pr_raw, 16)[0]
        _co = 32
        _cso = _css = 0
        for _ in range(_ncmds):
            _cmd, _csz = struct.unpack_from('<II', pr_raw, _co)
            if _cmd == 0x1d:
                _cso, _css = struct.unpack_from('<II', pr_raw, _co + 8)
            _co += _csz
        _sb = pr_raw[_cso:_cso + _css]
        _, _, _bcnt = struct.unpack_from('>III', _sb, 0)
        _pr_cdh = b''
        for _bi in range(_bcnt):
            _bt, _bo = struct.unpack_from('>II', _sb, 12 + _bi * 8)
            if _bt == 0:
                _bl = struct.unpack_from('>I', _sb, _bo + 4)[0]
                _pr_cdh = hashlib.sha256(_sb[_bo:_bo + _bl]).digest()[:20]
                break
        _require(len(_pr_cdh) == 20, 'failed to extract adrenoprobed bench CDHash')
        gpu_pr = build_gpuaddon_ngpuadd2([pr_probe if e[0] == 'bin/adrenoprobed' else e for e in gpu_list])
        tc_pr = patch_trustcache_add(tc_v4d, [_pr_cdh])
        args_pixreg = ensure_args(args_stageb_p0, ('elden-gpu-bench=1',))
        images.append(make_img('boot-signed-g162ab-stageb-110g-120hz-pixreg-bench.img', args_pixreg, tc_pr, gpu_pr, max_args=1023))

    git_head = os.environ.get('G162AB_GIT_HEAD', '').strip()
    if not git_head:
        try:
            git_head = subprocess.check_output(['git', '-C', str(MAIN), 'rev-parse', 'HEAD'], text=True).strip()
        except Exception:
            win_main = str(MAIN).replace('/mnt/d/', 'D:/')
            git_head = subprocess.check_output(['git.exe', '-C', win_main, 'rev-parse', 'HEAD'], text=True).strip()
    manifest = {
        'wave': 'G162AB-StageB-110g',
        'hardware_qualified': False,
        'offline_full_rebuild': True,
        'branch': 'y700-fairplay-pager-spike-goal-16.2',
        'commit': git_head,
        'worktree': str(MAIN),
        'base_image': str(V4D_IMG),
        'base_image_sha256': v4d_img_sha,
        'native_macho_sha256': sha_file(native_macho),
        'native_macho_bytes': native_macho.stat().st_size,
        'metal_bundle_sha256': v4d_metal_sha,
        'metal_bundle_cdhash': metal_swap_cdh_hex or '45cc2a56e1dffe692626a8583848211812289151',
        'mod_init_bytes': mi,
        'prelink_components_verified': 30,
        'prelink_codeless_components': meta.get('codeless_components', []),
        'prelink_early_security_initializers': early_inits,
        'amfi_poke': entry_res['amfi'],
        'rebuilt_objects_count': len(rebuilt_manifest),
        'rebuilt_objects': rebuilt_manifest,
        'rebuilt_archives': {k.lstrip('/'): sha_file(v) for k, v in ar_map.items()},
        'p0_fixes': [
            'BatteryRuntime.cpp: removed transient hold cacheTemperature(nullptr,0) (verified in disassembly)',
            'patches/xnu/elden-screen-class-21h461.patch: G16.1-UX-02 4B fullscreen pager patch (0x19b23d4 0x34000af4->0x17ffffd2, elden-sb-fullscreen=0 kill-switch)',
            'libEldenPcie.a Native.o: rebuilt clean from source, zero mac-address-wifi0, 45.0C ceiling',
            'StageB base alignment: zero mainline H39c base image hardcoding; preserves FairPlay kernel/gpuaddon/laninstalld + v7 NativeHidInput',
            'Prelink anti-black-screen redline enforced: 30 components + IOHIDEventDriver + AMFI early init + 0xfffffff004aaecfc=0x17ffffd4',
        ],
        'non_xnu_reference_only_notes': [
            'drivers/EldenHaptics/upstream/aw86927.c (BIT(4) fix): upstream Linux reference only, not linked into XNU libEldenHaptics.a',
        ],
        'staged_not_linked_in_stageb_base_notes': [
            'drivers/EldenUfsQueue/WriteBooster.h (default off) & UfsDeliverPool.h: host-tested standalone headers, NOT #included or wired into StageB NativeUfs.cpp yet',
            'drivers/EldenUfsQueue/NativePrelude.inc & NativeSource.py (atomic gUfsProbing + gUfsCoherentTblDma snoop-FAIL free): repo coherent-SMMU generator only (nativeSlotGive conditional wakeup IS patched into StageB ufs_src)',
            'drivers/EldenMotion/SensorPageNativeHid.cpp (C-12a % 600u log throttle): libEldenMotion.a is prebuilt from H37D_WORK/motion_ar without standalone compile recipe here; source updated in repo',
            'drivers/EldenCamera/W3CameraProbe.cpp (C-09a MINPRI_KERNEL): libEldenCamera.a is prebuilt from stage5-w3-chain/r4c/kernel without standalone compile recipe here; source updated in repo',
            'drivers/EldenAppleIdCompat/EldenAppCodeBlob.h (X-06b memset) & patches/xnu/06-w52s18-work-interval-cs-skip-vmtc.patch (X-09a vm_object_unlock): repo-only patch/header updates (ubc_subr.o/vm_fault.o not rebuilt in StageB incremental pack)',
        ],
        'wave_c1_fixes': [
            'Option B: EldenNvtRuntime.o (tl_state.armed&&irq==0u) + TouchSource.py SHA sync',
            'C-13: vm_compressor.o atomic prev_iotier save/restore scoped to vm_swap_get',
            'C-15: libShengUfs.a kBounces=16, spin-us=60, conditional nativeSlotGive wakeup',
            'X-02: libEldenBacklight.a armLock IOSimpleLock->IOLock + tick() direct setTimeoutMS (0 IOSimpleLock)',
            'C-06/X-01/X-05/C-14/C-07: libEldenGpu.a EldenGpuRuntime.o + NativeAdrenoPublish.o (ticks outside g.lock, 1/4/8ms mbIdleStreak)',
            'X-04/C-03/C-04: libNativeLegacyDisplay.late.a (isrInFlight, gDarkVfpLock, gLastDirectLock, skipDarkVfp/skipSplashClear, hwIrqNewEdge)',
            'C-02/C-11/C-09a: EldenNvtGeni.o (cumulative backoff), EldenHidGlue.o (publishLock), NativeHidInput.late.o (NotReady fast-fail), EldenWifiFirmwareCheck.o (MINPRI_KERNEL)',
            'X-03/C-14/C-18/C-09a: libEldenPmicClient.a (BatterySnapshot 15000/1500 + divergence, EldenTsensProbe 100ms cache, ProtectionRuntime 500ms/rate-limit/closeInputs, PmicClient MINPRI_KERNEL/pdos_consistent)',
            'C-09a/C-16a/C-16b: libEldenBluetooth.a (WcnPowerNative MINPRI_KERNEL), libEldenPcie.a (Native/Net17 MINPRI_KERNEL, MhiRuntime 30s throttle), libEldenHaptics.a (wake_seq/signal_worker/MINPRI_KERNEL)',
            'R-01: EldenWatchdogPolicy.inc removed dead elden_smoba_metal_cache_clean_g162',
            'C-08: RuntimeFull8Core.inc cached thermal cap + ScmiGuardScope + early-wake field updates + seq!=touch guard',
        ],
        'pending_opt_in_gates': PENDING_OPT_IN_GATES,
        'promoted_kill_switches': PROMOTED_KILL_SWITCHES,
        'default_profile_disclosure': 'elden-thermal-profile=0 (85.0C passive / 102.0C cutoff / 45.0C battery), elden-wifi-aspm=0, elden-prime-first=1, gpu-dcvs-active-min=4, elden-touch-fast=1, elden-touch-latch=1, elden-touch-burst-ms=220, efcc=0, elden-audio=0',
        'images': images,
    }
    mp = OUT_WIN / 'manifest-g162ab-stageb-110g.json'
    mp.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(f'pending_opt_in_gates: {PENDING_OPT_IN_GATES}', flush=True)
    print(f'[ALL PASS] [G162AB-StageB]-110g FULL REBUILD manifest written to {mp}', flush=True)


if __name__ == '__main__':
    build_all()
