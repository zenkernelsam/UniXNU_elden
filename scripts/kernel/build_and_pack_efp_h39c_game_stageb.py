#!/usr/bin/env python3
"""Build and pack FairPlay-on-H39c Game Image (Stage B r29) atop [H39c]-110g (5614cb4).

100% offline. Never touches D:\\Desktop\\Git\\UniXNU_elden (main), H39c/H39b WSL
build dirs, edl_work/stage7-fullstack-h39c-110g/, or any physical device.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import importlib.util
import json
import os
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

if sys.flags.optimize:
    raise SystemExit("build_and_pack_efp_h39c_game_stageb.py must not run under Python -O/--optimize")

WT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
EDL = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/efp-b1-20261219")
ST = EDL / "stage-b-appleauthstore"
H39C_IMG = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h39c-110g/boot-signed-h39c-110g-165hz-full.img")
H39C_DIR = Path("/root/elden-r86-work/stage7-fullstack-h39c-110g")
H39B_DIR = Path("/root/elden-r86-work/stage7-fullstack-h39b-110g")
H36D_DIR = Path("/root/elden-r86-work/stage7-fullstack-h36d-110g")
H36D_BT_AR = Path("/root/elden-r86-work/stage7-fullstack-h36d-110g/bt_ar/libEldenBluetooth.a")
GB6W77_DIR = Path("/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
MOTION_BASE = CLEAN_BT_BASE / "native"
RESEARCH_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
LLVM_AR = "/root/llvm-20/bin/llvm-ar"
LLVM_NM = "/root/llvm-20/bin/llvm-nm"
LLVM_OBJCOPY = "/root/llvm-20/bin/llvm-objcopy"
LLVM_OBJDUMP = "/root/llvm-20/bin/llvm-objdump"
CORE1 = Path("/root/elden-r86-work/UniXNU_elden/lab/wifi-service-owner-v175-20261116/core1")
STAGE6 = Path("/root/elden-r86-work/stage6-r2/kernel")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
INPUTS = Path("/root/elden-r86-inputs")
PRELINK_TOOL = Path("/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool")
RESULT_JSON = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json")
CLEAN_TREE = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/cpu-guard-20261111/tree")
XNU_SRC = Path("/root/xnu-tree-outside")
WORK = Path("/root/elden-r86-work/efp-h39c-game-stageb")
OUT_IMG = EDL / "boot-signed-efp-h39c-game-stageb.img"
OUT_MANIFEST = EDL / "manifest-efp-h39c-game-stageb.json"

OLD_LAUNCHD_HEX = "8dc683b82fa13b99647d9bddc87637c322a35ce5"
SIGN_IDENT = "org.unixnu.elden.p2.wireless.launchd-cache"
CHAMPION_METAL_SHA256 = "f178e8a0a6323f44a50d31c80c82880c34be48ab99238fa0573450c389bbc13c"
CHAMPION_METAL_CDH = "45cc2a56e1dffe692626a8583848211812289151"

FPDEC_BIN = EDL / "fpdec_y700-ios-arm64-r7"
LAN_BIN = EDL / "elden-laninstalld-h39c-game-arm64"
DYLIB_R29 = ST / "libunixnu_apple_auth_store-pr12-ios17-arm64-4k.dylib"
STORE_R29 = ST / "libredwood26_store-r29-ios17-arm64-4k.dylib"
ANISETTED_BIN = ST / "unixnu-anisetted-v016-ios17-arm64-4k"
ANISETTED_PLIST = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research/AppleAuthStore/anisetted/org.unixnu.anisetted.plist")
SAPD_BIN = ST / "unixnu-sapd-pr8-ios17-arm64-4k"
SAPD_PLIST = ST / "org.unixnu.sapd-pr8.plist"

sys.path[:0] = [
    str(WT / "drivers/EldenGpu"),
    str(WT / "scripts"),
    str(WT / "scripts/kernel"),
    str(WT / "tools"),
    str(WT / "tools/device"),
]

import Phase15LaunchSource as p15  # type: ignore
from avb_guard import check_image, metadata as avb_metadata  # type: ignore
from boot_formats import Fat  # type: ignore
from build_and_package_stage7_fullstack_wave42s1 import compile_xnu_job  # type: ignore
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes  # type: ignore
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m  # type: ignore


def mod_init_size(obj_path: Path) -> int:
    b = obj_path.read_bytes()
    if struct.unpack_from("<I", b, 0)[0] != 0xFEEDFACF:
        raise RuntimeError(f"not 64-bit Mach-O: {obj_path}")
    ncmds = struct.unpack_from("<I", b, 16)[0]
    off = 32
    total = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", b, off)
        if cmd == 0x19:
            segname = b[off + 8 : off + 24].split(b"\0", 1)[0]
            nsects = struct.unpack_from("<I", b, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                sectname = b[soff : soff + 16].split(b"\0", 1)[0]
                size = struct.unpack_from("<Q", b, soff + 40)[0]
                if segname in (b"__DATA", b"__DATA_CONST") and sectname == b"__mod_init_func":
                    total += size
                soff += 80
        off += cmdsize
    return total


def assert_zero_fp_simd_obj(obj_path: Path, label: str) -> None:
    objdump = "/opt/unixnu-linux/llvm/bin/llvm-objdump"
    if not Path(objdump).exists():
        objdump = "llvm-objdump"
    res = subprocess.run([objdump, "-d", str(obj_path)], capture_output=True, text=True, check=True)
    bad = []
    fp_re = re.compile(
        r"\b(?:[bhsdqv]\d+|fmadd|fmsub|fmov|fadd|fsub|fmul|fdiv|fcmp|fcvt|scvtf|ucvtf|fcvtz|ld1|st1|dup|eor\s+v|and\s+v|orr\s+v)\b",
        re.I,
    )
    for ln in res.stdout.splitlines():
        m = re.match(r"^\s*[0-9a-f]+:\s+[0-9a-f ]+\s+(\S.*)$", ln)
        if not m:
            continue
        insn = m.group(1)
        if fp_re.search(insn):
            bad.append(insn)
            if len(bad) >= 5:
                break
    if bad:
        raise RuntimeError(f"FP/SIMD instructions detected in {label}: {bad}")


def run(cmd, cwd=None, env=None):
    print("+", " ".join(str(x) for x in cmd)[:360], flush=True)
    return subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None, env=env, check=True)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def macho_cdhash(p: Path) -> str:
    b = p.read_bytes()
    off = 32
    ncmds = struct.unpack_from("<I", b, 16)[0]
    cs_off = cs_sz = 0
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from("<II", b, off)
        if cmd == 0x1D:
            cs_off, cs_sz = struct.unpack_from("<II", b, off + 8)
            break
        off += sz
    if cs_off == 0:
        raise RuntimeError(f"no LC_CODE_SIGNATURE in {p}")
    sb = b[cs_off : cs_off + cs_sz]
    magic, _length, count = struct.unpack_from(">III", sb, 0)
    if magic != 0xFADE0CC0:
        raise RuntimeError(f"unexpected SuperBlob magic {hex(magic)} in {p}")
    cds = []
    for i in range(count):
        btype, boff = struct.unpack_from(">II", sb, 12 + i * 8)
        cmagic, clen = struct.unpack_from(">II", sb, boff)
        if cmagic == 0xFADE0C02:
            htype = sb[boff + 37]
            h = (
                hashlib.sha256(sb[boff : boff + clen]).digest()[:20].hex()
                if htype == 2
                else hashlib.sha1(sb[boff : boff + clen]).digest()[:20].hex()
            )
            cds.append((btype, htype, h))
    if not cds:
        raise RuntimeError(f"no CodeDirectory in {p}")
    cds.sort(key=lambda x: (0 if x[1] == 2 else 1, x[0]))
    return cds[0][2]


def hex_to_c_bytes(hx: str) -> str:
    raw = bytes.fromhex(hx)
    if len(raw) != 20:
        raise RuntimeError(f"expected 20-byte CDHash, got {len(raw)}")
    return ",".join(f"0x{b:02x}" for b in raw)


def extract_c_arr(txt: str, name: str):
    m = re.search(rf"(?:static\s+)?const\s+uint8_t\s+{name}\s*\[\s*\d*\s*\]\s*=\s*\{{([^}}]+)\}};", txt, re.S)
    if not m:
        raise RuntimeError(f"missing C array {name}")
    return bytes(int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]+|\d+", m.group(1)))


def replace_c_arr(txt: str, name: str, data: bytes) -> str:
    m = re.search(rf"(?:static\s+)?const\s+uint8_t\s+{name}\s*\[\s*\d*\s*\]\s*=\s*\{{[^}}]+\}};", txt, re.S)
    if not m:
        raise RuntimeError(f"missing C array {name}")
    lines = [f"static const uint8_t {name}[{len(data)}] = {{"]
    for i in range(0, len(data), 16):
        lines.append("    " + ",".join(f"0x{b:02x}" for b in data[i : i + 16]) + ",")
    lines.append("};")
    return txt[: m.start()] + "\n".join(lines) + txt[m.end() :]


def strip_sanitizers(cmd: list[str]) -> list[str]:
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith("-fsanitize") or a.startswith("-fno-sanitize"):
            i += 1
            continue
        if a == "-target-feature" and i + 1 < len(cmd) and cmd[i + 1] in ("+fp-armv8", "+neon"):
            out += ["-target-feature", "-" + cmd[i + 1][1:]]
            i += 2
            continue
        out.append(a)
        i += 1
    return out


def compile_xnu_raw(results: dict, key: str, src_override: Path, out_obj: Path, extra_inc: list[Path], env: dict):
    virtual_tree = "/Users/ciscohe/Desktop/UniXNU_elden/research/cpu-guard-20261111/tree"
    physical_tree = str(CLEAN_TREE)
    raw_cmd = strip_sanitizers(list(results[key]["command"]))
    cmd = []
    i = 0
    while i < len(raw_cmd):
        arg = raw_cmd[i]
        if arg == "-ivfsoverlay":
            i += 2
            continue
        if arg.endswith(("/" + src_override.name)) and arg.startswith(virtual_tree):
            arg = str(src_override)
        elif isinstance(arg, str):
            arg = arg.replace(virtual_tree, physical_tree)
        cmd.append(arg)
        i += 1
    for i, arg in enumerate(cmd):
        if arg == "-o" and i + 1 < len(cmd):
            cmd[i + 1] = str(out_obj)
    for inc in extra_inc:
        cmd += ["-I", str(inc)]
    subdir = "osfmk" if key == "264" else "bsd"
    meta_dir = CLEAN_TREE / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837" / subdir / "DEVELOPMENT"
    cmd += ["-I", str(meta_dir)]
    run(cmd, cwd=WORK, env=env)
    if not out_obj.exists():
        raise RuntimeError(f"missing compiled object: {out_obj}")
    assert_zero_fp_simd_obj(out_obj, out_obj.name)
    if mod_init_size(out_obj) != 0:
        raise RuntimeError(f"unexpected mod_init in {out_obj.name}")
    print(f"[PASS] {out_obj.name} ({out_obj.stat().st_size} B, 0 FP/SIMD, mod_init=0)", flush=True)


def parse_gpuaddon(gpu_b: bytes) -> list[tuple[str, int, int, bytes]]:
    if gpu_b[:8] != b"NGPUADD2":
        raise RuntimeError("unexpected GPU addon magic")
    count, _zero, _total = struct.unpack_from("<IIQ", gpu_b, 8)
    off = 24
    entries = []
    for _ in range(count):
        pl, mode, rs, ps = struct.unpack_from("<IIQQ", gpu_b, off)
        off += 24
        rel = gpu_b[off : off + pl - 1].decode("utf-8")
        off += (pl + 7) & ~7
        packed = gpu_b[off : off + ps]
        off += (ps + 7) & ~7
        entries.append((rel, mode, rs, packed))
    if off != len(gpu_b):
        raise RuntimeError("GPU addon length mismatch")
    return entries


def build_gpuaddon(entries: list[tuple[str, int, int, bytes]]) -> bytes:
    entries = sorted(entries, key=lambda x: x[0])
    body = bytearray()
    for rel, mode, rs, packed in entries:
        enc = rel.encode("utf-8") + b"\0"
        body += struct.pack("<IIQQ", len(enc), mode, rs, len(packed))
        body += enc + bytes(-len(enc) % 8)
        body += packed + bytes(-len(packed) % 8)
    return b"NGPUADD2" + struct.pack("<IIQ", len(entries), 0, 24 + len(body)) + bytes(body)


def patch_trustcache(tc: bytes, old_ld: bytes, new_ld: bytes, extra_hashes: list[bytes]) -> bytes:
    if tc.count(old_ld) != 1:
        raise RuntimeError(f"expected exactly 1 old launchd CDHash ({old_ld.hex()}), got {tc.count(old_ld)}")
    tc = tc.replace(old_ld, new_ld, 1)
    mcnt = struct.unpack_from("<I", tc, 0)[0]
    moffs = list(struct.unpack_from(f"<{mcnt}I", tc, 4))
    mods = [tc[o : (moffs[i + 1] if i + 1 < mcnt else len(tc))] for i, o in enumerate(moffs)]
    for i, mod in enumerate(mods):
        if new_ld in mod:
            ver, _uuid, ecnt = struct.unpack_from("<I16sI", mod, 0)
            esz = 22 if ver == 1 else 24
            if ver not in (1, 2) or 24 + ecnt * esz != len(mod):
                raise RuntimeError(f"unexpected trustcache module {i}")
            recs = [mod[24 + j * esz : 24 + (j + 1) * esz] for j in range(ecnt)]
            recs.sort(key=lambda r: r[:20])
            mods[i] = mod[:24] + b"".join(recs)
    # Deduplicate against already-present hashes
    existing = set()
    for mod in mods:
        ver, _uuid, ecnt = struct.unpack_from("<I16sI", mod, 0)
        esz = 22 if ver == 1 else 24
        for j in range(ecnt):
            existing.add(mod[24 + j * esz : 24 + j * esz + 20])
    new_hashes = sorted(set(h for h in extra_hashes if h not in existing))
    if new_hashes:
        entry_tail = mods[-1][44:48]
        uuid = hashlib.sha256(b"org.unixnu.elden.efp_h39c_game:" + b"".join(new_hashes)).digest()[:16]
        mods.append(struct.pack("<I16sI", 2, uuid, len(new_hashes)) + b"".join(h + entry_tail for h in new_hashes))
    new_cnt = len(mods)
    hdr_sz = ((4 + 4 * new_cnt) + 15) & ~15
    hdr = bytearray(hdr_sz)
    struct.pack_into("<I", hdr, 0, new_cnt)
    off = hdr_sz
    for i, m in enumerate(mods):
        struct.pack_into("<I", hdr, 4 + 4 * i, off)
        off += len(m)
    return bytes(hdr) + b"".join(mods)


def obj_defined_symbols(obj_path: Path) -> set[str]:
    out = subprocess.check_output([LLVM_NM, "-g", "--defined-only", str(obj_path)], text=True)
    syms: set[str] = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms.add(parts[2])
    return syms


def disasm_function(obj_path: Path, symbol_name: str) -> str:
    res = subprocess.run([LLVM_OBJDUMP, "-d", str(obj_path)], capture_output=True, text=True, check=True)
    lines = res.stdout.splitlines()
    marker = f"<{symbol_name}>:"
    out: list[str] = []
    inside = False
    for ln in lines:
        if marker in ln and ln.lstrip()[:1].isdigit() or (ln.endswith(marker)):
            inside = True
            out.append(ln)
            continue
        if inside:
            if not ln.strip():
                break
            out.append(ln)
    if not out:
        raise RuntimeError(f"symbol {symbol_name} not found in disassembly of {obj_path}")
    return "\n".join(out)


def assert_battery_temp_ceiling_45c(obj_path: Path, symbol_name: str) -> None:
    asm = disasm_function(obj_path, symbol_name)
    print(f"[DISASM] {obj_path.name}:{symbol_name}\n{asm}", flush=True)
    if "#0xed9" in asm or "#0xce5" in asm:
        raise RuntimeError(f"STALE 38.0C ceiling (#0xed9/#0xce5) found in {obj_path.name}:{symbol_name}")
    # 500..4500 (t < 500 || t > 4500) compiles to either -500 / 4000 (0x1f4 / 0xfa0) or -4501 (0x1195 / 0x1000+0x195)
    has_45c = any(tok in asm for tok in ("#0x1f4", "#0xfa0", "#0xfa1", "#0x1195", "#0x1194", "#0x195"))
    if not has_45c:
        raise RuntimeError(f"Could not confirm 45.0C ceiling constant in {obj_path.name}:{symbol_name}")


def extract_macho_private_wifi_headers(old_native_obj: Path, out_dir: Path) -> tuple[Path, Path]:
    """Reconstruct private EldenWifiFactoryMac.h & EldenStationProfile.h directly from champion Native.o."""
    data = old_native_obj.read_bytes()
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    assert magic == 0xFEEDFACF, f"Not 64-bit Mach-O: 0x{magic:x}"
    off = 32
    const_addr = const_off = const_size = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:
            nsects = struct.unpack_from("<I", data, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                sectname = data[soff : soff + 16].split(b"\x00", 1)[0].decode()
                segname = data[soff + 16 : soff + 32].split(b"\x00", 1)[0].decode()
                addr, size, foff = struct.unpack_from("<QQI", data, soff + 32)
                if segname == "__TEXT" and sectname == "__const":
                    const_addr, const_size, const_off = addr, size, foff
                soff += 80
        off += cmdsize
    assert const_addr is not None, "Missing __TEXT,__const in Native.o"

    nm_out = subprocess.check_output([LLVM_NM, "-n", str(old_native_obj)], text=True)
    const_syms: list[tuple[int, str]] = []
    for line in nm_out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] == "s":
            const_syms.append((int(parts[0], 16), parts[2]))

    def sym_slice(name: str) -> bytes:
        for i, (addr, sname) in enumerate(const_syms):
            if sname == name:
                next_addr = const_syms[i + 1][0] if i + 1 < len(const_syms) else (const_addr + const_size)
                return data[const_off + (addr - const_addr) : const_off + (next_addr - const_addr)]
        raise KeyError(f"Symbol {name} not found in {old_native_obj}")

    mac_addr = sym_slice("__ZN12_GLOBAL__N_130elden_wifi_factory_mac_addressE")[:6]
    prof_raw = sym_slice("__ZL27elden_station_profile_bytes")
    mac_text_raw = sym_slice("__ZN12_GLOBAL__N_127elden_wifi_factory_mac_textE")
    nul = mac_text_raw.find(b"\x00")
    assert nul > 0, "Malformed factory mac text"
    mac_text = mac_text_raw[: nul + 1]

    out_dir.mkdir(parents=True, exist_ok=True)
    mac_h = out_dir / "EldenWifiFactoryMac.h"
    mac_h.write_text(
        "/* Reconstructed byte-exact from certified champion Native.o */\n"
        "#pragma once\n"
        "#include <stdint.h>\n"
        "static const uint8_t elden_wifi_factory_mac_address[6] = {"
        + ", ".join(f"0x{b:02x}u" for b in mac_addr)
        + "};\n"
        "static const char elden_wifi_factory_mac_text[] = {"
        + ", ".join(f"(char)0x{b:02x}" for b in mac_text)
        + "};\n",
        encoding="utf-8",
    )
    prof_h = out_dir / "EldenStationProfile.h"
    prof_h.write_text(
        "/* Reconstructed byte-exact from certified champion Native.o */\n"
        "#pragma once\n"
        "#include <stdint.h>\n"
        f"static const uint8_t elden_station_profile_bytes[{len(prof_raw)}] = {{"
        + ", ".join(f"0x{b:02x}u" for b in prof_raw)
        + "};\n",
        encoding="utf-8",
    )
    return mac_h, prof_h


def main() -> int:
    for p in (H39C_IMG, H39C_DIR, H39B_DIR, H36D_BT_AR, CORE1, STAGE6, ORIG_KC, RESULT_JSON, XNU_SRC,
              FPDEC_BIN, LAN_BIN, DYLIB_R29, STORE_R29, ANISETTED_BIN, ANISETTED_PLIST, SAPD_BIN, SAPD_PLIST):
        if not p.exists():
            raise SystemExit(f"missing required input: {p}")

    cdh = {
        "fpdec": macho_cdhash(FPDEC_BIN),
        "laninstalld": macho_cdhash(LAN_BIN),
        "dylib_r29": macho_cdhash(DYLIB_R29),
        "store_r29": macho_cdhash(STORE_R29),
        "anisetted": macho_cdhash(ANISETTED_BIN),
        "sapd": macho_cdhash(SAPD_BIN),
    }
    print("[CDHASH]", json.dumps(cdh, indent=2), flush=True)

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    (WORK / "src").mkdir()
    (WORK / "obj").mkdir()
    (WORK / "include/dev").mkdir(parents=True)

    # 1. Patch and compile 264 (vm_apple_protect.c), 564 (bsd_init.c), 594 (kern_proc.c)
    for rel, src in (
        ("osfmk/vm/vm_apple_protect.c", XNU_SRC / "osfmk/vm/vm_apple_protect.c"),
        ("bsd/kern/bsd_init.c", CLEAN_TREE / ".cache/xnu-work/bsd/kern/bsd_init.c"),
        ("bsd/kern/kern_proc.c", CLEAN_TREE / ".cache/xnu-work/bsd/kern/kern_proc.c"),
    ):
        dst = WORK / "src" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    run(["patch", "-p1", "-d", str(WORK / "src"), "-i", str(WT / "patches/xnu/elden-fairplay/01-vm-apple-protect-kern-memory-error.patch")])
    run(["patch", "-p1", "-d", str(WORK / "src"), "-i", str(WT / "patches/xnu/elden-fairplay/02-bsd-init-elden-fairplay.patch")])
    run(["patch", "-p1", "-d", str(WORK / "src"), "-i", str(WT / "patches/xnu/elden-fairplay/03-kern-proc-csops-teamid.patch")])
    shutil.copy2(WT / "patches/xnu/elden-fairplay/EldenFairPlay.h", WORK / "include/dev/EldenFairPlay.h")
    shutil.copy2(WT / "patches/xnu/elden-fairplay/EldenFairPlayCore.h", WORK / "include/dev/EldenFairPlayCore.h")

    results_raw = json.loads(RESULT_JSON.read_text(encoding="utf-8"))
    results = results_raw["results"] if isinstance(results_raw, dict) and "results" in results_raw else results_raw
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    obj_264 = WORK / "obj/264-vm_apple_protect.o"
    obj_564 = WORK / "obj/564-bsd_init.o"
    obj_594 = WORK / "obj/594-kern_proc.o"
    compile_xnu_raw(results, "264", WORK / "src/osfmk/vm/vm_apple_protect.c", obj_264, [], env)
    compile_xnu_raw(results, "564", WORK / "src/bsd/kern/bsd_init.c", obj_564, [WORK / "include"], env)
    compile_xnu_raw(results, "594", WORK / "src/bsd/kern/kern_proc.c", obj_594, [], env)

    # 2. Compile EldenFairPlayKernel.o (UBSan-free, 0 FP/SIMD, mod_init=0)
    spec = importlib.util.spec_from_file_location("efp_host_test", WT / "scripts/kernel/test_elden_fairplay_host.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    obj_efp = WORK / "obj/EldenFairPlayKernel.o"
    efp_cmd = strip_sanitizers(mod.build_xnu_bsd_cmd(WT / "patches/xnu/elden-fairplay/EldenFairPlayKernel.c", obj_efp, ["-DELDEN_FAIRPLAY_ENABLED=1"]))
    run(efp_cmd, cwd=mod.XNU_BUILD_BASE / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT", env=env)
    assert_zero_fp_simd_obj(obj_efp, obj_efp.name)
    if mod_init_size(obj_efp) != 0:
        raise RuntimeError("EldenFairPlayKernel.o has mod_init")
    print(f"[PASS] {obj_efp.name} ({obj_efp.stat().st_size} B, 0 FP/SIMD, mod_init=0)", flush=True)

    # 3. Compile EldenCompatC321.o (pure scalar)
    obj_c321 = WORK / "obj/EldenCompatC321.o"
    run([
        "/opt/unixnu-linux/llvm/bin/clang",
        "-target", "arm64-apple-ios17.0.0",
        "-ffreestanding", "-fno-builtin", "-fno-common", "-mgeneral-regs-only",
        "-O2", "-c", str(WT / "drivers/EldenAppleIdCompat/EldenCompatInject.c"), "-o", str(obj_c321),
        "-I", str(WT / "drivers/EldenAppleIdCompat"),
        "-Delden_compat_library_for_path=elden_compat_library_for_path_c321",
        "-Delden_compat_library_for_path_v2=elden_compat_library_for_path_v2_c321",
        "-Delden_compat_is_appstore_container=elden_compat_is_appstore_container_c321",
        "-Delden_compat_apply_amfi_dyld_flags=elden_compat_apply_amfi_dyld_flags_c321",
        "-Delden_vfs_strip_fencrypted_open_mode=elden_vfs_strip_fencrypted_open_mode_c321",
    ], cwd=WORK, env=env)
    assert_zero_fp_simd_obj(obj_c321, obj_c321.name)
    print(f"[PASS] {obj_c321.name} ({obj_c321.stat().st_size} B, 0 FP/SIMD)", flush=True)

    # 4. Rebuild kern_exec.o atop H39b/ke_bsd_dir (preserving J317 16GB Jetsam + atomic watchdog policy)
    ke_dir = WORK / "ke_bsd_dir"
    shutil.copytree(H39B_DIR / "ke_bsd_dir", ke_dir)
    # Overlay worktree EldenWatchdogPolicy.inc (com.apple.passd unbanned, Goal 16 atomic writes preserved)
    wd_src = (WT / "patches/xnu/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    assert "<key>com.apple.passd</key><true/>" not in wd_src
    assert "elden_w52_s18_stage_install_policy_dylib" in wd_src
    shutil.copy2(WT / "patches/xnu/EldenWatchdogPolicy.inc", ke_dir / "EldenWatchdogPolicy.inc")
    # Overlay FairPlay EldenCompatInject.h / EldenCompatInjectKernel.inc
    shutil.copy2(WT / "drivers/EldenAppleIdCompat/EldenCompatInject.h", ke_dir / "EldenCompatInject.h")
    shutil.copy2(WT / "drivers/EldenAppleIdCompat/EldenCompatInjectKernel.inc", ke_dir / "EldenCompatInjectKernel.inc")

    # Update EldenIconCpuCommon.inc with merged laninstalld + fpdec + anisetted + sapd CDHashes
    icc_path = ke_dir / "EldenIconCpuCommon.inc"
    icc = icc_path.read_text(encoding="utf-8")
    old_block = (
        '    const int is_probe=!strcmp(path,"/usr/libexec/adrenoprobed");\n'
        '    const int is_appregd=!strcmp(path,"/usr/libexec/elden-appregd");\n'
        '    const int is_laninstalld=!strcmp(path,"/usr/libexec/elden-laninstalld");\n'
        '    if(!is_probe && !is_appregd && !is_laninstalld)return 0;'
    )
    new_block = (
        '    const int is_probe=!strcmp(path,"/usr/libexec/adrenoprobed");\n'
        '    const int is_appregd=!strcmp(path,"/usr/libexec/elden-appregd");\n'
        '    const int is_laninstalld=!strcmp(path,"/usr/libexec/elden-laninstalld");\n'
        '    const int is_fpdec=!strcmp(path,"/usr/libexec/fpdec_y700");\n'
        '    const int is_anisetted=!strcmp(path,"/usr/libexec/unixnu-anisetted");\n'
        '    const int is_sapd=!strcmp(path,"/usr/libexec/unixnu-sapd");\n'
        '    if(!is_probe && !is_appregd && !is_laninstalld && !is_fpdec && !is_anisetted && !is_sapd)return 0;'
    )
    assert icc.count(old_block) == 1
    icc = icc.replace(old_block, new_block, 1)
    old_lan_line = '    static const unsigned char expected_laninstalld[20]={0xbb,0x29,0xbd,0x0b,0x0b,0xa6,0xbb,0x22,0xbb,0xe0,0x95,0xdb,0x37,0x8c,0x5f,0xc8,0xa0,0x94,0x22,0x52};'
    new_lan_block = (
        f'    static const unsigned char expected_laninstalld[20]={{{hex_to_c_bytes(cdh["laninstalld"])}}};\n'
        f'    static const unsigned char expected_fpdec[20]={{{hex_to_c_bytes(cdh["fpdec"])}}};\n'
        f'    static const unsigned char expected_anisetted[20]={{{hex_to_c_bytes(cdh["anisetted"])}}};\n'
        f'    static const unsigned char expected_sapd[20]={{{hex_to_c_bytes(cdh["sapd"])}}};'
    )
    assert icc.count(old_lan_line) == 1
    icc = icc.replace(old_lan_line, new_lan_block, 1)
    old_lan_cmp = '    if(is_laninstalld && memcmp(actual,expected_laninstalld,sizeof(expected_laninstalld)))return 0;'
    new_lan_cmp = (
        '    if(is_laninstalld && memcmp(actual,expected_laninstalld,sizeof(expected_laninstalld)))return 0;\n'
        '    if(is_fpdec && memcmp(actual,expected_fpdec,sizeof(expected_fpdec)))return 0;\n'
        '    if(is_anisetted && memcmp(actual,expected_anisetted,sizeof(expected_anisetted)))return 0;\n'
        '    if(is_sapd && memcmp(actual,expected_sapd,sizeof(expected_sapd)))return 0;'
    )
    assert icc.count(old_lan_cmp) == 1
    icc = icc.replace(old_lan_cmp, new_lan_cmp, 1)
    icc_path.write_text(icc, encoding="utf-8")

    # Add telemetry hooks in kern_exec.c
    ke_c = ke_dir / "kern_exec.c"
    ke_txt = ke_c.read_text(encoding="utf-8")
    old_ke_hook = '\t\tif (strcmp(exec_path, "/usr/libexec/elden-laninstalld") == 0) {'
    assert ke_txt.count(old_ke_hook) == 1
    extra_hooks = (
        '\t\tif (strcmp(exec_path, "/usr/libexec/fpdec_y700") == 0) {\n'
        '\t\t\tproc_t fp = current_proc();\n'
        '\t\t\tprintf("ELDEN_FPDEC_LAUNCH pid=%d\\n", fp ? proc_pid(fp) : -1);\n'
        '\t\t}\n'
        '\t\tif (strcmp(exec_path, "/usr/libexec/unixnu-anisetted") == 0) {\n'
        '\t\t\tproc_t ap2 = current_proc();\n'
        '\t\t\tprintf("ELDEN_ANISETTED_LAUNCH pid=%d\\n", ap2 ? proc_pid(ap2) : -1);\n'
        '\t\t}\n'
        '\t\tif (strcmp(exec_path, "/usr/libexec/unixnu-sapd") == 0) {\n'
        '\t\t\tproc_t sp = current_proc();\n'
        '\t\t\tprintf("ELDEN_SAPD_LAUNCH pid=%d\\n", sp ? proc_pid(sp) : -1);\n'
        '\t\t}\n'
    )
    ke_txt = ke_txt.replace(old_ke_hook, extra_hooks + old_ke_hook, 1)
    ke_c.write_text(ke_txt, encoding="utf-8")

    # Update launchd cache in EldenWifiServiceAssets.h (add anisetted + sapd; keep single laninstalld on :17777!)
    wsa = ke_dir / "EldenWifiServiceAssets.h"
    wsa_txt = wsa.read_text(encoding="utf-8")
    old_cache = extract_c_arr(wsa_txt, "elden_wifi_launch_cache")
    old_sig = extract_c_arr(wsa_txt, "elden_wifi_launch_cache_signature")
    chk_sig, chk_cdh = p15.sign_detached_adhoc(old_cache, SIGN_IDENT)
    if chk_sig != old_sig or chk_cdh != OLD_LAUNCHD_HEX:
        raise RuntimeError(f"base launchd cache mismatch: got {chk_cdh} expected {OLD_LAUNCHD_HEX}")
    before = plistlib.loads(old_cache)
    after = copy.deepcopy(before)
    ld = after.setdefault("LaunchDaemons", {})
    assert "/System/Library/LaunchDaemons/org.unixnu.elden.laninstalld.plist" in ld
    ani_job = plistlib.loads(ANISETTED_PLIST.read_bytes())
    sapd_job = plistlib.loads(SAPD_PLIST.read_bytes())
    ld["/System/Library/LaunchDaemons/org.unixnu.anisetted.plist"] = ani_job
    ld["/System/Library/LaunchDaemons/org.unixnu.sapd.plist"] = sapd_job
    new_cache = plistlib.dumps(after, fmt=plistlib.FMT_BINARY)
    if len(new_cache) >= 1048576:
        raise RuntimeError(f"launchd cache too large: {len(new_cache)}")
    new_sig, new_ld_cdh = p15.sign_detached_adhoc(new_cache, SIGN_IDENT)
    wsa_txt = replace_c_arr(wsa_txt, "elden_wifi_launch_cache", new_cache)
    wsa_txt = replace_c_arr(wsa_txt, "elden_wifi_launch_cache_signature", new_sig)
    wsa.write_text(wsa_txt, encoding="utf-8")
    print(f"[PASS] launchd cache {len(old_cache)} -> {len(new_cache)} B, CDHash {OLD_LAUNCHD_HEX} -> {new_ld_cdh}", flush=True)

    # Compile kern_exec.o
    xres = dict(results)
    e584 = dict(results["584"])
    e584["command"] = strip_sanitizers(list(e584["command"]))
    xres["584"] = e584
    env_ke = dict(env, PATH="/root/llvm-20/bin:" + env.get("PATH", ""))
    obj_ke = WORK / "kern_exec.o"
    compile_xnu_raw_args = {
        "kern_exec.c": str(ke_c),
        "EldenWatchdogPolicy.inc": str(ke_dir / "EldenWatchdogPolicy.inc"),
        "EldenBtRuntime.inc": str(ke_dir / "EldenBtRuntime.inc"),
        "EldenIconCpuStage.inc": str(ke_dir / "EldenIconCpuStage.inc"),
        "EldenIconCpuCommon.inc": str(ke_dir / "EldenIconCpuCommon.inc"),
        "EldenWifiServiceAssets.h": str(wsa),
    }
    compile_xnu_job(
        xres, "584", obj_ke, WORK, "compile-kern_exec-efp-h39c", env_ke,
        replacements_by_basename=compile_xnu_raw_args,
        extra_includes=[ke_dir, CORE1],
        base_overlay_path=H39B_DIR / "kern_exec.overlay.json",
        cwd=CLEAN_TREE / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT",
    )
    assert_zero_fp_simd_obj(obj_ke, "kern_exec.o")
    if mod_init_size(obj_ke) != 0:
        raise RuntimeError("kern_exec.o has mod_init")
    print(f"[PASS] kern_exec.o ({obj_ke.stat().st_size} B, 0 FP/SIMD, mod_init=0)", flush=True)

    # 4b. Rebuild libEldenPcie.a AND libEldenBluetooth.a for v3 (fix stale 38.0C #0xed9 cutoff -> 45.0C):
    #   - Rebuild Native.o from current repo sources (45.0C NativeRuntime.inc + no mac-address-wifi0 FactoryMacRuntime.inc)
    #   - Keep H39c PianoNativeL45.o (real msi_data) + Station.o (saved_msi_*)
    #   - Rebuild EldenWifiNet17.late.o from WT Net17Source.py (KEV_DL_IF_ATTACHED + MTU 1600 clamp + net_now_us)
    #   - Rebuild WcnPowerNative.o from current repo sources (45.0C PowerNative.inc via SidebandSource(True))
    pcie_ar_dir = WORK / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H39C_DIR / "pcie_ar/libEldenPcie.a")], cwd=pcie_ar_dir, env=env)
    gb6_nat_obj = WORK / "Native.gb6w77.o"
    gb6_nat_bytes = subprocess.check_output(
        [LLVM_AR, "p", str(GB6W77_DIR / "pcie_ar/libEldenPcie.a"), "Native.o"]
    )
    gb6_nat_obj.write_bytes(gb6_nat_bytes)
    priv_dir = WORK / "pcie_private"
    mac_h, prof_h = extract_macho_private_wifi_headers(gb6_nat_obj, priv_dir)

    for p_sub in ("drivers/EldenWifi", "drivers/EldenWifi/net", "drivers/EldenWifi/portable/station",
                  "drivers/EldenPcie", "drivers/EldenSmmu", "drivers/EldenBluetooth"):
        s_p = str(WT / p_sub)
        if s_p not in sys.path:
            sys.path.insert(0, s_p)
    import FirstFailureNativeSource as ff_nat_src  # type: ignore
    import Net17NativeSource as net17_src  # type: ignore
    import StationNativeSource as sta_nat_src  # type: ignore
    import SidebandSource as wcn_sideband  # type: ignore

    unit_res = json.loads((CLEAN_BT_BASE / "units/result.json").read_text(encoding="utf-8"))
    wrow = unit_res["units"]["WcnPowerNative"]
    hrow = unit_res["units"]["NativeHost"]

    # 4b-i. Rebuild Native.o
    pcie_gen_dir = WORK / "pcie_native_src"
    pcie_gen_dir.mkdir()
    gen_files = sta_nat_src.apply(ff_nat_src.apply(net17_src.generated(False, True, True, True)))
    for fname, fbytes in gen_files.items():
        (pcie_gen_dir / fname).write_bytes(fbytes)

    pcie_cmd = strip_sanitizers(list(wrow["command"]))
    pcie_ov = json.loads(Path(pcie_cmd[pcie_cmd.index("-ivfsoverlay") + 1]).read_text(encoding="utf-8"))
    host_ov = json.loads(Path(hrow["command"][hrow["command"].index("-ivfsoverlay") + 1]).read_text(encoding="utf-8"))
    ov_dirs: set[str] = set()
    ov_aliases = {item["name"]: item for item in pcie_ov["roots"]}
    for item in pcie_ov["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            item["external-contents"] = str(pcie_gen_dir / "Native.cpp")
            ov_dirs.add(str(Path(item["name"]).parent))
    for item in host_ov["roots"]:
        if Path(item["name"]).suffix not in (".h", ".defs"):
            continue
        if item["name"] not in ov_aliases:
            pcie_ov["roots"].append(dict(item))
            ov_aliases[item["name"]] = item
    assert ov_dirs
    pcie_files: dict[str, Path] = {
        n: WT / "drivers/EldenPcie" / n
        for n in (
            "Native.h", "NativeRuntime.inc", "NativeExports.inc", "Root.h", "Phy.h", "Power.h", "Pins.h",
            "Endpoint.h", "EndpointNative.h", "EndpointNativeRuntime.inc",
            "Config.h", "Msi.h", "TransportNative.h", "TransportNativeRuntime.inc",
            "MhiStop.h", "MhiRuntime.inc", "MhiRuntimeExports.inc",
            "ControlNative.inc", "PlatformFence.h", "PlatformFenceNative.inc",
        )
    }
    pcie_files.update({
        "WlanPower.h": WT / "drivers/EldenWifi/WlanPower.h",
        "EldenWifiResources.h": WT / "soc/sm8750/include/EldenWifiResources.h",
        "EldenWifiSmmuNative.h": WT / "drivers/EldenSmmu/Native.h",
        "EldenWifiDmaNative.h": WT / "drivers/EldenSmmu/DmaNative.h",
        "FirmwareCache.h": WT / "drivers/EldenWifi/FirmwareCache.h",
        "RuntimeApi.h": WT / "drivers/EldenWifi/RuntimeApi.h",
        "QmiPowerBinding.h": WT / "drivers/EldenWifi/QmiPowerBinding.h",
        "ControlApi.h": WT / "drivers/EldenWifi/ControlApi.h",
        "ControlTrace.inc": WT / "drivers/EldenWifi/ControlTrace.inc",
        "ControlScan.inc": WT / "drivers/EldenWifi/ControlScan.inc",
        "FactoryMacRuntime.inc": WT / "drivers/EldenWifi/FactoryMacRuntime.inc",
        "PlatformShutdownApi.h": WT / "drivers/EldenWifi/PlatformShutdownApi.h",
        "EldenNet17.h": WT / "drivers/EldenWifi/net/EldenNet17.h",
        "DmaInspect.h": WT / "drivers/EldenWifi/DmaInspect.h",
        "DmaInspect.inc": WT / "drivers/EldenWifi/DmaInspect.inc",
        "BatteryAdmission.h": WT / "drivers/EldenWifi/BatteryAdmission.h",
        "BatteryAdmission.inc": WT / "drivers/EldenWifi/BatteryAdmission.inc",
        "EldenWifiFactoryMac.h": mac_h,
        "EldenStationProfile.h": prof_h,
        "StationApi.h": WT / "drivers/EldenWifi/portable/station/StationApi.h",
        "upstream/PianoWifiNet.h": WT / "drivers/EldenWifi/portable/station/upstream/PianoWifiNet.h",
    })
    for wp in (WT / "drivers/EldenWifi").iterdir():
        if wp.is_file() and wp.suffix in (".h", ".inc") and wp.name not in pcie_files:
            pcie_files[wp.name] = wp
    for fname in gen_files:
        pcie_files[fname] = pcie_gen_dir / fname

    existing_ov = {item["name"] for item in pcie_ov["roots"]}
    for d in ov_dirs:
        for rel, fpath in pcie_files.items():
            key = str(Path(d) / rel)
            if key not in existing_ov:
                pcie_ov["roots"].append({"type": "file", "name": key, "external-contents": str(fpath)})
                existing_ov.add(key)
        p_api_key = str(Path(d).parent / "PortableApi.h")
        if p_api_key not in existing_ov:
            pcie_ov["roots"].append({"type": "file", "name": p_api_key, "external-contents": str(WT / "drivers/EldenWifi/portable/PortableApi.h")})
            existing_ov.add(p_api_key)
    for p in (WT / "drivers/EldenWifi/portable").rglob("*"):
        if p.is_file() and p.suffix in (".h", ".inc") and str(p) not in existing_ov:
            pcie_ov["roots"].append({"type": "file", "name": str(p), "external-contents": str(p)})
            existing_ov.add(str(p))
    for p in (WT / "drivers/EldenWifi/net/upstream17").glob("*.h"):
        if str(p) not in existing_ov:
            pcie_ov["roots"].append({"type": "file", "name": str(p), "external-contents": str(p)})
            existing_ov.add(str(p))

    pcie_ov_path = WORK / "PcieNative.overlay.json"
    pcie_ov_path.write_text(json.dumps(pcie_ov), encoding="utf-8")
    new_nat_obj = pcie_ar_dir / "Native.o"
    pcie_cmd[pcie_cmd.index("-ivfsoverlay") + 1] = str(pcie_ov_path)
    pcie_cmd[pcie_cmd.index("-o") + 1] = str(new_nat_obj)
    ins_pcie = pcie_cmd.index("-cc1") + 1
    pcie_cmd = pcie_cmd[:ins_pcie] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float"] + pcie_cmd[ins_pcie:]
    run(pcie_cmd, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)
    assert_zero_fp_simd_obj(new_nat_obj, "Native.o(rebuilt)")
    if mod_init_size(new_nat_obj) != 0:
        raise RuntimeError("rebuilt Native.o has mod_init")
    assert b"mac-address-wifi0" not in new_nat_obj.read_bytes(), "rebuilt Native.o unexpectedly has mac-address-wifi0"
    old_nat_syms = obj_defined_symbols(gb6_nat_obj)
    new_nat_syms = obj_defined_symbols(new_nat_obj)
    assert old_nat_syms <= new_nat_syms, f"Lost symbols in rebuilt Native.o: {sorted(old_nat_syms - new_nat_syms)}"
    assert_battery_temp_ceiling_45c(new_nat_obj, "__ZN12_GLOBAL__N_15freshEjPj")
    print(f"[PASS] Native.o rebuilt from repo ({new_nat_obj.stat().st_size} B, 45.0C fresh, no chosen-mac, 0 FP/SIMD)", flush=True)

    # 4b-ii. Rebuild WcnPowerNative.o -> WORK/bt_ar/libEldenBluetooth.a
    wcn_bytes = wcn_sideband.source(True)
    assert b"temperature>4500" in wcn_bytes, "Expected 45.0C ceiling in SidebandSource/WcnPowerNative.cpp"
    assert b"temperature>3800" not in wcn_bytes, "Unexpected 38.0C ceiling in SidebandSource/WcnPowerNative.cpp"
    wcn_cpp = WORK / "WcnPowerNative.cpp"
    wcn_cpp.write_bytes(wcn_bytes)

    wcn_cmd = strip_sanitizers(list(wrow["command"]))
    wcn_ov = json.loads(Path(wcn_cmd[wcn_cmd.index("-ivfsoverlay") + 1]).read_text(encoding="utf-8"))
    wcn_dirs = set()
    for item in wcn_ov["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            item["external-contents"] = str(wcn_cpp)
            wcn_dirs.add(str(Path(item["name"]).parent))
    assert wcn_dirs
    wcn_hdrs = {
        "WcnSharedPower.h": WT / "drivers/EldenBluetooth/WcnSharedPower.h",
        "WlanPower.h": WT / "drivers/EldenWifi/WlanPower.h",
        "WlanGpio.h": WT / "drivers/EldenWifi/WlanGpio.h",
        "EldenWifiResources.h": WT / "soc/sm8750/include/EldenWifiResources.h",
        "EldenPciePower.h": WT / "drivers/EldenPcie/Power.h",
        "SidebandPins.h": WT / "drivers/EldenWifi/SidebandPins.h",
    }
    wcn_existing = {v["name"] for v in wcn_ov["roots"]}
    for d in wcn_dirs:
        for hname, hpath in wcn_hdrs.items():
            alias = str(Path(d) / hname)
            if alias not in wcn_existing:
                wcn_ov["roots"].append({"type": "file", "name": alias, "external-contents": str(hpath)})
                wcn_existing.add(alias)
    wcn_ov_path = WORK / "WcnPowerNative.overlay.json"
    wcn_ov_path.write_text(json.dumps(wcn_ov), encoding="utf-8")
    new_wcn_obj = WORK / "WcnPowerNative.o"
    wcn_cmd[wcn_cmd.index("-ivfsoverlay") + 1] = str(wcn_ov_path)
    wcn_cmd[wcn_cmd.index("-o") + 1] = str(new_wcn_obj)
    ins_wcn = wcn_cmd.index("-cc1") + 1
    wcn_cmd = wcn_cmd[:ins_wcn] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float"] + wcn_cmd[ins_wcn:]
    run(wcn_cmd, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)
    assert_zero_fp_simd_obj(new_wcn_obj, "WcnPowerNative.o(rebuilt)")
    if mod_init_size(new_wcn_obj) != 0:
        raise RuntimeError("rebuilt WcnPowerNative.o has mod_init")
    old_wcn_obj = WORK / "WcnPowerNative.h36d.o"
    old_wcn_obj.write_bytes(subprocess.check_output([LLVM_AR, "p", str(H36D_BT_AR), "WcnPowerNative.o"]))
    old_wcn_syms = obj_defined_symbols(old_wcn_obj)
    new_wcn_syms = obj_defined_symbols(new_wcn_obj)
    assert new_wcn_syms == old_wcn_syms, (
        f"WcnPowerNative export mismatch: lost={sorted(old_wcn_syms - new_wcn_syms)} added={sorted(new_wcn_syms - old_wcn_syms)}"
    )
    assert_battery_temp_ceiling_45c(new_wcn_obj, "__ZN12_GLOBAL__N_116root_power_freshEjPj")

    bt_ar_dir = WORK / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H36D_BT_AR)], cwd=bt_ar_dir, env=env)
    shutil.copy2(new_wcn_obj, bt_ar_dir / "WcnPowerNative.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", str(new_bt_ar), *bt_members], cwd=bt_ar_dir, env=env)
    print(f"[PASS] libEldenBluetooth.a rebuilt (WcnPowerNative 45.0C root_power_fresh, 0 FP/SIMD)", flush=True)

    # 4b-iii. Rebuild EldenWifiNet17.late.o from WT Net17Source.py
    net_dir = WT / "drivers/EldenWifi/net"
    n17_spec = importlib.util.spec_from_file_location("net17_src_v3", net_dir / "Net17Source.py")
    net17_mod = importlib.util.module_from_spec(n17_spec)
    assert n17_spec.loader is not None
    n17_spec.loader.exec_module(net17_mod)
    net_out = WORK / "wifi_net17"
    net_out.mkdir()
    gen_cpp = net_out / "EldenWifiNet17.cpp"
    gen_txt = net17_mod.source()
    gen_cpp.write_bytes(gen_txt if isinstance(gen_txt, bytes) else gen_txt.encode("utf-8"))

    ncmd = strip_sanitizers(list(wrow["command"]))
    nov = json.loads(Path(ncmd[ncmd.index("-ivfsoverlay") + 1]).read_text(encoding="utf-8"))
    n_names = {item["name"] for item in nov["roots"]}
    virtual = json.loads((WT / "profiles/v91/native-build/plan.json").read_text(encoding="utf-8"))["virtual_root"].rstrip("/")
    exported_roots = [item["name"][: -len("IOKit/IOLib.h")] for item in nov["roots"] if item["name"].endswith("/IOKit/IOLib.h")]
    header_roots = set(exported_roots)
    for i, val in enumerate(ncmd[:-1]):
        if val == "-I" and "/EXPORT_HDRS/" in ncmd[i + 1]:
            header_roots.add(ncmd[i + 1].rstrip("/") + "/")
    for subtree in ("bsd", "osfmk", "libkern", "iokit", "pexpert", "libsa", "EXTERNAL_HEADERS"):
        tree = CLEAN_BT_BASE / "source/xnu" / subtree
        for path in tree.rglob("*.h"):
            rel = path.relative_to(tree).as_posix()
            aliases = [f"{virtual}/research/cpu-full-20261111/tree/.cache/xnu-work/{subtree}/{rel}"]
            erel = ("skywalk/" + path.name) if (rel.startswith("skywalk/") and "/" in rel[len("skywalk/") :]) else rel
            aliases += [hr + erel for hr in header_roots]
            for al in aliases:
                if al not in n_names:
                    nov["roots"].append({"type": "file", "name": al, "external-contents": str(path)})
                    n_names.add(al)
    wdirs = set()
    for item in nov["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            wdirs.add(str(Path(item["name"]).parent))
            item["external-contents"] = str(gen_cpp)
    assert wdirs
    for wd in wdirs:
        for nm_f, path in [
            ("nw_abi.h", net_dir / "upstream17/nw_abi.h"),
            ("EldenNet17.h", net_dir / "EldenNet17.h"),
            ("EldenWifiDatapathWave33a.h", net_dir / "EldenWifiDatapathWave33a.h"),
            ("EldenWifiDatapathWave33a.c", net_dir / "EldenWifiDatapathWave33a.c"),
        ]:
            nov["roots"].append({"type": "file", "name": str(Path(wd) / nm_f), "external-contents": str(path)})
    nvfs = net_out / "net17.overlay.json"
    nvfs.write_text(json.dumps(nov), encoding="utf-8")
    ncmd[ncmd.index("-ivfsoverlay") + 1] = str(nvfs)
    ncmd[ncmd.index("-main-file-name") + 1] = "EldenWifiNet17.cpp"
    raw_n17 = net_out / "EldenWifiNet17.o"
    ncmd[ncmd.index("-o") + 1] = str(raw_n17)
    ins_n = ncmd.index("-cc1") + 1
    ncmd = ncmd[:ins_n] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float"] + ncmd[ins_n:]
    run(ncmd, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)
    listed = subprocess.check_output([LLVM_NM, str(raw_n17)], text=True)
    inits = re.findall(r"\b[ts] (__GLOBAL__sub_I_[^\s]+)$", listed, re.M)
    assert len(inits) == 1, f"Expected 1 Net17 initializer, got {inits}"
    new_n17_o = WORK / "EldenWifiNet17.late.o"
    run([
        LLVM_OBJCOPY, "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=" + inits[0],
        "--redefine-sym=" + inits[0] + "=_elden_wifi_net_static_init",
        str(raw_n17), str(new_n17_o),
    ], cwd=WORK, env=env)
    assert_zero_fp_simd_obj(new_n17_o, "EldenWifiNet17.late.o")
    if mod_init_size(new_n17_o) != 0:
        raise RuntimeError("EldenWifiNet17.late.o has mod_init")
    assert b"late-attach KEV_DL_IF_ATTACHED" in new_n17_o.read_bytes(), "KEV_DL_IF_ATTACHED missing from Net17"
    shutil.copy2(new_n17_o, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], cwd=pcie_ar_dir, env=env)
    pcie_blob = new_pcie_ar.read_bytes()
    assert b"mac-address-wifi0" not in pcie_blob, "mac-address-wifi0 still present in libEldenPcie.a"
    assert b"late-attach KEV_DL_IF_ATTACHED" in pcie_blob, "KEV_DL_IF_ATTACHED missing from libEldenPcie.a"
    print(f"[PASS] libEldenPcie.a rebuilt (gb6w77 Native.o [no chosen-mac] + Net17 [KEV_DL_IF_ATTACHED] + H39c Station/Piano, 0 FP/SIMD)", flush=True)

    # 4c. Rebuild libEldenGpu.a (EldenGpuRuntime.o: cap per-submit spanUs to 2.5ms + elden-gpu-max-opp)
    #     and libEldenPmicClient.a (CpuPerfSurvey.o: lower touch/gpu floor + elden-cpu-cap0/1).
    ncap = json.loads((MOTION_BASE / "capture.json").read_text(encoding="utf-8"))
    nres = json.loads((MOTION_BASE / "build/results.json").read_text(encoding="utf-8"))
    gpu_cwd = CLEAN_BT_BASE / "native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    disp_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    macro_prefix = ["-fmacro-prefix-map=" + str(WT) + "=."]

    def rep_once(text: str, old: str, new: str, label: str) -> str:
        cnt = text.count(old)
        if cnt != 1:
            raise RuntimeError(f"{label}: expected 1 match, got {cnt}")
        return text.replace(old, new, 1)

    gpu_ar_dir = WORK / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H39B_DIR / "gpu_ar/libEldenGpu.a")], cwd=gpu_ar_dir, env=env)
    rt_src = (H39B_DIR / "EldenGpuRuntime.cpp").read_text(encoding="utf-8")
    rt_src = rep_once(
        rt_src,
        "static volatile uint32_t dcvsLeaseMs=kEldenGpuRenderLeaseMsDefault,dcvsCurrentOpp=0,dcvsVotes=0,dcvsDownStreak=0;",
        "static volatile uint32_t dcvsLeaseMs=kEldenGpuRenderLeaseMsDefault,dcvsCurrentOpp=0,dcvsVotes=0,dcvsDownStreak=0,dcvsMaxOpp=0;",
        "EldenGpuRuntime.cpp dcvsMaxOpp decl",
    )
    rt_src = rep_once(
        rt_src,
        "    const uint32_t topOpp=(st && st->startup.gpu_count>1u)?(st->startup.gpu_count-1u):1u;\n"
        "    if(actMin>topOpp)actMin=topOpp;",
        "    uint32_t maxOpp=0u;\n"
        '    PE_parse_boot_argn("elden-gpu-max-opp",&maxOpp,sizeof(maxOpp));\n'
        "    const uint32_t topOpp=(st && st->startup.gpu_count>1u)?(st->startup.gpu_count-1u):1u;\n"
        "    if(maxOpp>=1u && maxOpp<topOpp)__atomic_store_n(&dcvsMaxOpp,maxOpp,__ATOMIC_RELEASE);\n"
        "    else __atomic_store_n(&dcvsMaxOpp,0u,__ATOMIC_RELEASE);\n"
        "    if(actMin>topOpp)actMin=topOpp;",
        "EldenGpuRuntime.cpp parse elden-gpu-max-opp",
    )
    rt_src = rep_once(
        rt_src,
        '    IOLog("ELDEN_GPU_DCVS_TUNE enabled=1 display_top=%u active_min=%u top_pct=%u lease_ms=%u init_opp=%u top_opp=%u\\n",\n'
        "        dispTop,actMin,topPct,leaseMs,st?st->initial:0u,topOpp);",
        '    IOLog("ELDEN_GPU_DCVS_TUNE enabled=1 display_top=%u active_min=%u top_pct=%u lease_ms=%u init_opp=%u top_opp=%u max_opp=%u\\n",\n'
        "        dispTop,actMin,topPct,leaseMs,st?st->initial:0u,topOpp,__atomic_load_n(&dcvsMaxOpp,__ATOMIC_ACQUIRE));",
        "EldenGpuRuntime.cpp log max_opp",
    )
    rt_src = rep_once(
        rt_src,
        "    const uint64_t spanUs=(prevUs && nowUs>prevUs && (nowUs-prevUs)<16000ULL)?(nowUs-prevUs):8000ULL;",
        "    const uint64_t dtUs=(prevUs && nowUs>prevUs && (nowUs-prevUs)<16000ULL)?(nowUs-prevUs):2500ULL;\n"
        "    const uint64_t spanUs=(dtUs<2500ULL)?dtUs:2500ULL;",
        "EldenGpuRuntime.cpp cap spanUs 2.5ms",
    )
    rt_src = rep_once(
        rt_src,
        "    if(want<1u)want=1u;\n"
        "    if(want>topOpp)want=topOpp;\n"
        "    if(thermalCap>=1u && want>thermalCap) {want=thermalCap;reason=3u;}",
        "    if(want<1u)want=1u;\n"
        "    if(want>topOpp)want=topOpp;\n"
        "    const uint32_t maxOpp=__atomic_load_n(&dcvsMaxOpp,__ATOMIC_ACQUIRE);\n"
        "    if(maxOpp>=1u && maxOpp<topOpp && want>maxOpp)want=maxOpp;\n"
        "    if(thermalCap>=1u && want>thermalCap) {want=thermalCap;reason=3u;}\n"
        "    if(!earlyWake) {\n"
        "        static uint64_t dcvsLastStatUs=0ULL;\n"
        "        if(nowUs>=dcvsLastStatUs && (nowUs-dcvsLastStatUs)>=5000000ULL) {\n"
        "            dcvsLastStatUs=nowUs;\n"
        "            const unsigned statBw=elden_gpu_dcvs_select_bw(cur,effMin,topOpp,st->bandwidth,st->startup.bandwidth_count,1);\n"
        '            IOLog("ELDEN_GPU_STAT opp=%u bw=%u busy=%u submits=%u cap=%u votes=%u\\n",\n'
        "                cur,statBw,busyPct,submits,thermalCap,__atomic_load_n(&dcvsVotes,__ATOMIC_RELAXED));\n"
        "        }\n"
        "    }",
        "EldenGpuRuntime.cpp clamp want to maxOpp + ELDEN_GPU_STAT",
    )
    gpu_rt_cpp = WORK / "EldenGpuRuntime.cpp"
    gpu_rt_cpp.write_text(rt_src, encoding="utf-8")
    gov_base = json.loads((H36D_DIR / "gpu-runtime-compile-h33.overlay.json").read_text(encoding="utf-8"))
    for r in gov_base["roots"]:
        if r["name"].endswith("/NativeLegacyDisplay.cpp") or r["external-contents"].endswith("/EldenGpuRuntime.cpp"):
            r["external-contents"] = str(gpu_rt_cpp)
    gpu_ov_p = WORK / "EldenGpuRuntime.v4.overlay.json"
    gpu_ov_p.write_text(json.dumps(gov_base), encoding="utf-8")
    gcmd = strip_sanitizers(list(nres[str(disp_idx)]["command"]))
    gcmd[gcmd.index("-ivfsoverlay") + 1] = str(gpu_ov_p)
    new_gpu_rt_o = WORK / "EldenGpuRuntime.o"
    gcmd[gcmd.index("-o") + 1] = str(new_gpu_rt_o)
    for i in range(len(gcmd) - 1, -1, -1):
        if gcmd[i].endswith(".cpp"):
            gcmd[i] = str(gpu_rt_cpp)
            break
    gcmd = [a for a in gcmd if a not in ("-vectorize-loops", "-vectorize-slp")]
    ins_g = gcmd.index("-cc1") + 1
    gp_src = (H39C_DIR.parent / "stage7-fullstack-h39a-110g/gpu_pinned/sources")
    gpu_inc = [
        *macro_prefix,
        "-I", str(WT / "drivers/EldenGpu"),
        "-I", str(WT / "drivers/EldenGpu/upstream"),
        "-I", str(H39C_DIR.parent / "stage7-fullstack-h37d-110g/gpu_hdrs"),
        "-I", str(H36D_DIR / "smmu_src"),
        "-I", str(H39C_DIR.parent / "stage7-fullstack-h39a-110g/gpu_opps"),
        "-I", str(H39C_DIR.parent / "stage7-fullstack-h39a-110g/gpu_fw"),
        "-I", str(gp_src / "soc"),
        "-I", str(gp_src / "soc/kits/Sm8750Platform"),
        "-I", str(gp_src / "gpu"),
        "-I", str(gp_src / "pm4"),
        "-I", str(gp_src / "firmware"),
        "-I", str(gp_src / "metal"),
        "-I", str(gp_src / "smmu"),
        "-I", str(RESEARCH_DIR / "GopFramebuffer-official"),
        "-I", str(RESEARCH_DIR / "UniXNU-sheng/platforms/qcom/Pagani/Bluetooth"),
        "-I", str(WT / "drivers/EldenSmmu"),
        "-I", str(WT / "soc/sm8750/include"),
        "-I", str(CLEAN_BT_BASE / "source/xnu/iokit"),
    ]
    gcmd = gcmd[:ins_g] + gpu_inc + gcmd[ins_g:]
    ins_o = gcmd.index("-o")
    gcmd = gcmd[:ins_o] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float"] + gcmd[ins_o:]
    run(gcmd, cwd=gpu_cwd, env=env)
    assert_zero_fp_simd_obj(new_gpu_rt_o, "EldenGpuRuntime.o(v4)")
    old_gpu_rt_o = H39B_DIR / "EldenGpuRuntime.o"
    if mod_init_size(new_gpu_rt_o) != mod_init_size(old_gpu_rt_o):
        raise RuntimeError(f"EldenGpuRuntime.o mod_init mismatch: {mod_init_size(new_gpu_rt_o)} != {mod_init_size(old_gpu_rt_o)}")
    assert obj_defined_symbols(new_gpu_rt_o) == obj_defined_symbols(old_gpu_rt_o), "EldenGpuRuntime.o defined symbol delta mismatch"
    shutil.copy2(new_gpu_rt_o, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], cwd=gpu_ar_dir, env=env)
    print(f"[PASS] libEldenGpu.a rebuilt (EldenGpuRuntime spanUs<=2.5ms + elden-gpu-max-opp, 0 FP/SIMD)", flush=True)

    # 4c-ii. Rebuild CpuPerfSurvey.o into WORK/pmic_ar/libEldenPmicClient.a (atop H39c pmic_ar!)
    pmic_ar_dir = WORK / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H39C_DIR / "pmic_ar/libEldenPmicClient.a")], cwd=pmic_ar_dir, env=env)
    cpupower_dir = WORK / "cpupower"
    shutil.copytree(H39B_DIR / "cpupower", cpupower_dir)
    if str(WT / "drivers/EldenCpuPower") not in sys.path:
        sys.path.insert(0, str(WT / "drivers/EldenCpuPower"))
    import GovernorSource as gov_src  # type: ignore
    (cpupower_dir / "EldenCpuFreqPolicy.h").write_bytes(gov_src.policy())
    shutil.copy2(WT / "drivers/EldenCpuPower/GovernorControl.h", cpupower_dir / "GovernorControl.h")
    shutil.copy2(WT / "drivers/EldenCpuPower/MemlatPolicy.h", cpupower_dir / "MemlatPolicy.h")
    cps_cpp = cpupower_dir / "CpuPerfSurvey.cpp"
    cps_txt = cps_cpp.read_text(encoding="utf-8")
    gov_start = cps_txt.index("/* SPDX-License-Identifier: BSD-2-Clause-Patent */\n/* Continuous 8-core SM8750P SCMI load-aware DVFS governor")
    gov_end = cps_txt.index("\nstatic void worker(void *,wait_result_t){", gov_start)
    new_gov_inc = (WT / "drivers/EldenCpuPower/RuntimeFull8Core.inc").read_text(encoding="utf-8")
    cps_txt = cps_txt[:gov_start] + new_gov_inc + "\n" + cps_txt[gov_end:]
    cps_cpp.write_text(cps_txt, encoding="utf-8")

    cps_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/CpuPerfSurvey.cpp"))
    cps_cmd = strip_sanitizers(list(nres[str(cps_idx)]["command"]))
    cvi = cps_cmd.index("-ivfsoverlay") + 1
    cov = json.loads(Path(cps_cmd[cvi]).read_text(encoding="utf-8"))
    cov["fallthrough"] = True
    cp_map = {p.name: str(p) for p in cpupower_dir.iterdir() if p.is_file() and p.suffix in (".cpp", ".h")}
    for root_it in cov["roots"]:
        nm_b = Path(root_it["name"]).name
        if nm_b in cp_map:
            root_it["external-contents"] = cp_map[nm_b]
    cov_p = WORK / "CpuPerfSurvey.v4.overlay.json"
    cov_p.write_text(json.dumps(cov), encoding="utf-8")
    cps_cmd[cvi] = str(cov_p)
    for i in range(len(cps_cmd) - 1, -1, -1):
        if cps_cmd[i].endswith("/CpuPerfSurvey.cpp"):
            cps_cmd[i] = str(cps_cpp)
            break
    new_cps_obj = WORK / "CpuPerfSurvey.o"
    cps_cmd[cps_cmd.index("-o") + 1] = str(new_cps_obj)
    cps_cmd = [a for a in cps_cmd if a not in ("-vectorize-loops", "-vectorize-slp")]
    ins_cp = cps_cmd.index("-cc1") + 1
    cps_cmd = cps_cmd[:ins_cp] + [
        *macro_prefix,
        "-I", str(cpupower_dir),
        "-I", str(WT / "drivers/EldenCpuPower"),
        "-I", str(WT / "drivers/EldenThermal"),
        "-I", str(WT / "drivers/EldenGpu/upstream"),
    ] + cps_cmd[ins_cp:]
    ins_cpo = cps_cmd.index("-o")
    cps_cmd = cps_cmd[:ins_cpo] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float"] + cps_cmd[ins_cpo:]
    cps_cwd = CLEAN_BT_BASE / "native/build/project/records/battery-telemetry-20261108/build"
    run(cps_cmd, cwd=cps_cwd if cps_cwd.exists() else gpu_cwd, env=env)
    assert_zero_fp_simd_obj(new_cps_obj, "CpuPerfSurvey.o(v4)")
    if mod_init_size(new_cps_obj) != 0:
        raise RuntimeError("CpuPerfSurvey.o has mod_init")
    cps_dis = subprocess.check_output([LLVM_OBJDUMP, "-d", "-r", str(new_cps_obj)], text=True)
    bad_calls = [ln.strip() for ln in cps_dis.splitlines() if re.search(r"\b(bl|b)\b.*_elden_thermal_(now|info|seq)", ln)]
    if bad_calls:
        raise RuntimeError(f"CpuPerfSurvey.o branches into thermal data symbol: {bad_calls[:5]}")
    shutil.copy2(new_cps_obj, pmic_ar_dir / "CpuPerfSurvey.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([LLVM_AR, "--format=darwin", "rcs", str(new_pmic_ar), *pmic_members], cwd=pmic_ar_dir, env=env)
    print(f"[PASS] libEldenPmicClient.a rebuilt (CpuPerfSurvey touch/gpu 1.55/1.85GHz + cap0/1, 0 FP/SIMD)", flush=True)

    # 4d. Rebuild libShengUfs.a (G16.1-AUTO-01: idempotent elden_data_recovery_close + diag,
    #     close persistent fence BEFORE elden_ufs_idle_stop, and flush inside elden_rpc_halt before queue_halt).
    ufs_ar_dir = WORK / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H39B_DIR / "ufs_ar/libShengUfs.a")], cwd=ufs_ar_dir, env=env)
    ufs_src_dir = WORK / "ufs_src"
    shutil.copytree(H39B_DIR / "ufs_src", ufs_src_dir)
    shutil.copy2(WT / "scripts/driver-patches/EldenDataStore.inc", ufs_src_dir / "EldenDataStore.inc")
    sdam_p = ufs_src_dir / "EldenSdamRecovery.inc"
    sdam_txt = sdam_p.read_text(encoding="utf-8")
    sdam_txt = rep_once(
        sdam_txt,
        '  int gpuStatus=elden_gpu_quiesce_for_reboot(2000000);\n'
        '  char gpuLine[144];snprintf(gpuLine,sizeof(gpuLine),"\\nELDEN_GPU RPC quiesce=%d; resources retained until reset\\n",gpuStatus);eldenSdamLog(gpuLine);\n'
        '  (void)elden_ufs_idle_stop();\n'
        '  elden_ufs_wait_shutdown();',
        '  int gpuStatus=elden_gpu_quiesce_for_reboot(2000000);\n'
        '  char gpuLine[144];snprintf(gpuLine,sizeof(gpuLine),"\\nELDEN_GPU RPC quiesce=%d; resources retained until reset\\n",gpuStatus);eldenSdamLog(gpuLine);\n'
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(storeMode()==2)eldenShutdownPersistentData();\n'
        '#endif\n'
        '  (void)elden_ufs_idle_stop();\n'
        '  elden_ufs_wait_shutdown();',
        "EldenSdamRecovery.inc fence before ufs_idle_stop",
    )
    sdam_txt = rep_once(
        sdam_txt,
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(storeMode()==2)eldenShutdownPersistentData();\n'
        '#endif\n'
        '  int error=reboot_kernel(rebootFlags,nullptr);',
        '  int error=reboot_kernel(rebootFlags,nullptr);',
        "EldenSdamRecovery.inc remove duplicate late fence call",
    )
    sdam_txt = rep_once(
        sdam_txt,
        '  elden_ufs_queue_halt();\n'
        '  eldenSdamLog("\\nELDEN_RPC RESET_AFTER_SYNC route=sdam-v7\\n");\n'
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(!elden_data_recovery_reset_ready()){',
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(!elden_data_recovery_reset_ready()){\n'
        '    if(ml_get_interrupts_enabled()&&preemption_enabled()&&elden_data_reboot_fence()){\n'
        '      eldenSdamLog("\\nELDEN_DATA RESET_FENCE_FROM_HALT durable=1\\n");\n'
        '    }\n'
        '  }\n'
        '#endif\n'
        '  elden_ufs_queue_halt();\n'
        '  eldenSdamLog("\\nELDEN_RPC RESET_AFTER_SYNC route=sdam-v7\\n");\n'
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(!elden_data_recovery_reset_ready()){',
        "EldenSdamRecovery.inc flush fence in elden_rpc_halt before queue_halt",
    )
    sdam_p.write_text(sdam_txt, encoding="utf-8")
    ufs_ov = json.loads((H39B_DIR / "ShengUfs.overlay.json").read_text(encoding="utf-8"))
    for r in ufs_ov["roots"]:
        ec = r.get("external-contents", "")
        if "/stage7-fullstack-h39b-110g/ufs_src/" in ec:
            r["external-contents"] = ec.replace(str(H39B_DIR / "ufs_src"), str(ufs_src_dir))
    ufs_ov_p = WORK / "ShengUfs.v5b.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov), encoding="utf-8")
    ucmd = strip_sanitizers(list(nres["582"]["command"]))
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    new_ufs_o = WORK / "ShengUfs.o"
    ucmd[ucmd.index("-o") + 1] = str(new_ufs_o)
    ucmd = [a for a in ucmd if a not in ("-vectorize-loops", "-vectorize-slp")]
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + [
        *macro_prefix,
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WT / "scripts/driver-patches"),
        "-I", str(WT / "drivers/EldenPersistentData"),
        "-I", str(WT / "drivers/EldenUfsQueue"),
        "-I", str(WT / "drivers/EldenUfsQueue/upstream"),
        "-I", str(WT / "drivers/EldenUfsIdle"),
        "-I", str(WT / "drivers/EldenUfsWait"),
        "-I", str(WT / "drivers/EldenSmmu"),
        "-I", str(WT / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WT / "drivers/EldenUsbXdci"),
        "-I", str(WT / "drivers"),
        "-I", str(WT / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float",
        "-fwarn-stack-size=512",
    ] + ucmd[ins_u:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    run(ucmd, cwd=ufs_cwd if ufs_cwd.exists() else WORK, env=env)
    assert_zero_fp_simd_obj(new_ufs_o, "ShengUfs.o(v5b)")
    old_ufs_o = H39B_DIR / "ufs_ar/ShengUfs.o"
    if mod_init_size(new_ufs_o) != mod_init_size(old_ufs_o):
        raise RuntimeError(f"ShengUfs.o mod_init mismatch: {mod_init_size(new_ufs_o)} != {mod_init_size(old_ufs_o)}")
    assert obj_defined_symbols(new_ufs_o) == obj_defined_symbols(old_ufs_o), "ShengUfs.o defined symbol delta mismatch"
    shutil.copy2(new_ufs_o, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], cwd=ufs_ar_dir, env=env)
    print(f"[PASS] libShengUfs.a rebuilt (G16.1-AUTO-01 reboot fence ordering + halt flush + idempotency, 0 FP/SIMD)", flush=True)

    # 4e. Rebuild NativeHidInput.late.o into WORK/disp_ar/libNativeLegacyDisplay.late.a
    #     (G16.1-UX-01: In Range 0x32 + 118x190mm physical size + ScanTime 0x56 100us, keeping 100% Pencil 80B).
    pen_mod_dir = "/mnt/d/Desktop/Git/Patch/Y700-Elden/archive/antigravity_work/wave38-patches/01-apple-pencil-mode"
    if pen_mod_dir not in sys.path:
        sys.path.insert(0, pen_mod_dir)
    import NativeHidInputPen80B  # type: ignore
    active_hid_src = WT / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp"
    hid_text = NativeHidInputPen80B.derive_single_digitizer_hid_80b(active_hid_src.read_text(encoding="utf-8"))
    hid_text = rep_once(
        hid_text,
        "#define FINGER_DESC \\\n"
        "    0x09,0x22,0xa1,0x02, 0x09,0x42,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x01,0x81,0x02, 0x09,0x47,0x81,0x02, 0x75,0x06,0x95,0x01,0x81,0x03, \\\n"
        "    0x09,0x51,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02, \\\n"
        "    0x05,0x01,0x09,0x30,0x15,0x00,0x26,0xff,0x7f,0x75,0x10,0x95,0x01,0x81,0x02, 0x09,0x31,0x81,0x02, 0x05,0x0d, 0xc0,",
        "#define FINGER_DESC \\\n"
        "    0x09,0x22,0xa1,0x02, 0x09,0x42,0x09,0x47,0x09,0x32,0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x03,0x81,0x02, 0x75,0x05,0x95,0x01,0x81,0x03, \\\n"
        "    0x09,0x51,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02, \\\n"
        "    0xa4,0x05,0x01,0x75,0x10,0x35,0x00,0x65,0x11,0x55,0x0f, \\\n"
        "    0x09,0x30,0x15,0x00,0x26,0xff,0x7f,0x46,0x76,0x00,0x95,0x01,0x81,0x02, \\\n"
        "    0x09,0x31,0x46,0xbe,0x00,0x81,0x02, 0xb4, 0xc0,",
        "NativeHidInput.cpp G16.1-UX-01 FINGER_DESC",
    )
    hid_text = rep_once(
        hid_text,
        "    0x09,0x54,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02,0xc0",
        "    0x09,0x54,0x75,0x08,0x95,0x01,0x15,0x00,0x26,0xff,0x00,0x81,0x02,\n"
        "    0xa4,0x09,0x56,0x27,0xff,0xff,0x00,0x00,0x55,0x0c,0x66,0x01,0x10,0x75,0x10,0x95,0x01,0x81,0x02,0xb4,0xc0",
        "NativeHidInput.cpp G16.1-UX-01 ScanTime",
    )
    hid_text = rep_once(
        hid_text,
        "enum {kPenContact=11,kTouchReport=1+TOUCH_FINGERS*6+1,kStylusBytes=10,kPoseBytes=8,kTouchReportStylus=kTouchReport+kStylusBytes+kPoseBytes};",
        "enum {kPenContact=11,kTouchScanOff=1+TOUCH_FINGERS*6+1,kTouchReport=kTouchScanOff+2,kStylusBytes=10,kPoseBytes=8,kTouchReportStylus=kTouchReport+kStylusBytes+kPoseBytes};\n"
        "static inline void putTouchScanTime(unsigned char *r){uint64_t t=0;__asm__ volatile(\"mrs %0,cntpct_el0\":\"=r\"(t));const uint16_t s=(uint16_t)((t/1920ULL)&0xffffu);r[kTouchScanOff]=(unsigned char)s;r[kTouchScanOff+1]=(unsigned char)(s>>8);}",
        "NativeHidInput.cpp G16.1-UX-01 kTouchReport=64",
    )
    if hid_text.count("f[0]=3;") != 2:
        raise RuntimeError(f"expected 2 f[0]=3; occurrences (touchSend + penMergedSend), got {hid_text.count('f[0]=3;')}")
    hid_text = hid_text.replace("f[0]=3;", "f[0]=7;")
    hid_text = rep_once(
        hid_text,
        "        report[1+TOUCH_FINGERS*6]=(unsigned char)slot;\n        const size_t reportLen=self->penStylus?kTouchReportStylus:kTouchReport;",
        "        report[1+TOUCH_FINGERS*6]=(unsigned char)slot;\n        putTouchScanTime(report);\n        const size_t reportLen=self->penStylus?kTouchReportStylus:kTouchReport;",
        "NativeHidInput.cpp G16.1-UX-01 touchSend scanTime",
    )
    hid_text = rep_once(
        hid_text,
        "        report[1+TOUCH_FINGERS*6]=(unsigned char)slot;\n        IOBufferMemoryDescriptor *buffer=touchReportBuffer;\n        bool owned=false;\n        if(buffer && buffer->getCapacity()>=kTouchReportStylus) {",
        "        report[1+TOUCH_FINGERS*6]=(unsigned char)slot;\n        putTouchScanTime(report);\n        IOBufferMemoryDescriptor *buffer=touchReportBuffer;\n        bool owned=false;\n        if(buffer && buffer->getCapacity()>=kTouchReportStylus) {",
        "NativeHidInput.cpp G16.1-UX-01 penMergedSend scanTime",
    )
    hid_text = rep_once(
        hid_text,
        "unsigned char overflowUpReport[1+TOUCH_FINGERS*6+1]={3};",
        "unsigned char overflowUpReport[kTouchReportStylus]={3};",
        "NativeHidInput.cpp G16.1-UX-01 overflowUpReport size",
    )
    hid_text = rep_once(
        hid_text,
        "overflowUpReport[1+TOUCH_FINGERS*6]=(unsigned char)overflowUpSlot;",
        "overflowUpReport[1+TOUCH_FINGERS*6]=(unsigned char)overflowUpSlot;\n            putTouchScanTime(overflowUpReport);",
        "NativeHidInput.cpp G16.1-UX-01 overflowUpReport scanTime",
    )
    hid_text = rep_once(
        hid_text,
        "IOBufferMemoryDescriptor *upBuf=IOBufferMemoryDescriptor::withBytes(overflowUpReport,sizeof(overflowUpReport),kIODirectionNone);",
        "IOBufferMemoryDescriptor *upBuf=IOBufferMemoryDescriptor::withBytes(overflowUpReport,self->penStylus?kTouchReportStylus:kTouchReport,kIODirectionNone);",
        "NativeHidInput.cpp G16.1-UX-01 overflowUpReport len",
    )
    new_hid_src = WORK / "NativeHidInput.cpp"
    new_hid_src.write_text(hid_text, encoding="utf-8")
    disp_ar_dir = WORK / "disp_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H39B_DIR / "disp_ar/libNativeLegacyDisplay.late.a")], cwd=disp_ar_dir, env=env)
    old_hid_o = WORK / "NativeHidInput.late.old.o"
    shutil.copy2(disp_ar_dir / "NativeHidInput.late.o", old_hid_o)
    hid_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeHidInput.cpp"))
    hcmd = strip_sanitizers(list(nres[str(hid_idx)]["command"]))
    if "-ivfsoverlay" in hcmd:
        hvi = hcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hcmd[hvi]).read_text(encoding="utf-8"))
        hov["fallthrough"] = True
        hov_p = WORK / "NativeHidInput.v7.overlay.json"
        hov_p.write_text(json.dumps(hov), encoding="utf-8")
        hcmd[hvi] = str(hov_p)
    old_hsrc = next(x for x in hcmd if x.endswith("/NativeHidInput.cpp"))
    hcmd[hcmd.index(old_hsrc)] = str(new_hid_src)
    raw_hid_o = WORK / "NativeHidInput.o"
    new_hid_o = WORK / "NativeHidInput.late.o"
    hcmd[hcmd.index("-o") + 1] = str(raw_hid_o)
    hcmd = [a for a in hcmd if a not in ("-vectorize-loops", "-vectorize-slp")]
    ins_h = hcmd.index("-cc1") + 1
    hcmd = hcmd[:ins_h] + [*macro_prefix, "-target-feature", "-neon", "-target-feature", "-fp-armv8", "-no-implicit-float"] + hcmd[ins_h:]
    run(hcmd, cwd=gpu_cwd, env=env)
    run([
        LLVM_OBJCOPY, "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        str(raw_hid_o), str(new_hid_o),
    ], cwd=WORK, env=env)
    assert_zero_fp_simd_obj(new_hid_o, "NativeHidInput.late.o(v7)")
    hid_nm = subprocess.check_output([LLVM_NM, str(new_hid_o)], text=True)
    if "_elden_pen_set_sink" not in hid_nm or "__GLOBAL__sub_I_NativeHidInput.cpp" not in hid_nm:
        raise RuntimeError("NativeHidInput.late.o missing pen sink or static init symbol")
    if mod_init_size(new_hid_o) != 0:
        raise RuntimeError(f"NativeHidInput.late.o unexpected mod_init={mod_init_size(new_hid_o)}")
    shutil.copy2(new_hid_o, disp_ar_dir / "NativeHidInput.late.o")
    # G16.1-FP-04: Swap EldenDisplayGlue.o with verified gb6w77 copy (0 FP/SIMD, mod_init=0)
    # so COM13 frame-hd reads live DPU Direct (stride 7680) / rot-ring instead of stale GOP vramBase.
    live_glue_o = GB6W77_DIR / "EldenDisplayGlue.o"
    if not live_glue_o.is_file():
        raise RuntimeError(f"missing live DPU preview EldenDisplayGlue.o: {live_glue_o}")
    assert_zero_fp_simd_obj(live_glue_o, "EldenDisplayGlue.gb6w77.o")
    if mod_init_size(live_glue_o) != 0:
        raise RuntimeError(f"EldenDisplayGlue.gb6w77.o unexpected mod_init={mod_init_size(live_glue_o)}")
    glue_undef = subprocess.check_output([LLVM_NM, "-u", str(live_glue_o)], text=True)
    if "_elden_dpu_copy_last_direct_rgb565" not in glue_undef or "_elden_dpu_last_rot_va" not in glue_undef:
        raise RuntimeError("EldenDisplayGlue.gb6w77.o missing live DPU readback imports")
    shutil.copy2(live_glue_o, disp_ar_dir / "EldenDisplayGlue.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", str(new_disp_ar), *disp_members], cwd=disp_ar_dir, env=env)
    print(f"[PASS] libNativeLegacyDisplay.late.a rebuilt (NativeHidInput + live DPU frame-hd EldenDisplayGlue.o, 0 FP/SIMD)", flush=True)

    # 5. Relink native.macho atop H39c link_cmd.json + H39b link.filelist
    lc = json.loads((H39C_DIR / "link_cmd.json").read_text(encoding="utf-8"))
    new_lc = []
    pcie_swapped = 0
    bt_swapped = 0
    gpu_swapped = 0
    pmic_swapped = 0
    ufs_swapped = 0
    disp_swapped = 0
    skip = False
    for a in lc:
        if skip:
            skip = False
            continue
        if a == "-o":
            new_lc += ["-o", str(WORK / "native.macho")]
            skip = True
        elif a == "-filelist":
            new_lc += ["-filelist", str(WORK / "link.filelist")]
            skip = True
        elif a.endswith("/libEldenPcie.a"):
            new_lc.append(a[:-len(a.split(",")[-1])] + str(new_pcie_ar) if "," in a else str(new_pcie_ar))
            pcie_swapped += 1
        elif a.endswith("/libEldenBluetooth.a"):
            new_lc.append(a[:-len(a.split(",")[-1])] + str(new_bt_ar) if "," in a else str(new_bt_ar))
            bt_swapped += 1
        elif a.endswith("/libEldenGpu.a"):
            new_lc.append(a[:-len(a.split(",")[-1])] + str(new_gpu_ar) if "," in a else str(new_gpu_ar))
            gpu_swapped += 1
        elif a.endswith("/libEldenPmicClient.a"):
            new_lc.append(a[:-len(a.split(",")[-1])] + str(new_pmic_ar) if "," in a else str(new_pmic_ar))
            pmic_swapped += 1
        elif a.endswith("/libShengUfs.a"):
            new_lc.append(a[:-len(a.split(",")[-1])] + str(new_ufs_ar) if "," in a else str(new_ufs_ar))
            ufs_swapped += 1
        elif a.endswith("/libNativeLegacyDisplay.late.a"):
            new_lc.append(a[:-len(a.split(",")[-1])] + str(new_disp_ar) if "," in a else str(new_disp_ar))
            disp_swapped += 1
        else:
            new_lc.append(a)
    if pcie_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libEldenPcie.a swap, got {pcie_swapped}")
    if bt_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libEldenBluetooth.a swap, got {bt_swapped}")
    if gpu_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libEldenGpu.a swap, got {gpu_swapped}")
    if pmic_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libEldenPmicClient.a swap, got {pmic_swapped}")
    if ufs_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libShengUfs.a swap, got {ufs_swapped}")
    if disp_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libNativeLegacyDisplay.late.a swap, got {disp_swapped}")
    src_fl = (H39B_DIR / "link.filelist").read_text(encoding="utf-8").splitlines()
    out_fl = []
    obj_mac_base = WORK / "obj/mac_base_c321.o"
    replaced = {"264": 0, "564": 0, "594": 0, "584": 0, "mac_base": 0}
    for ln in src_fl:
        if not ln.strip():
            continue
        if ln.endswith("/mac_base.o"):
            run([
                LLVM_OBJCOPY,
                "--redefine-sym",
                "_elden_compat_apply_amfi_dyld_flags=_elden_compat_apply_amfi_dyld_flags_c321",
                ln,
                str(obj_mac_base),
            ], cwd=WORK, env=env)
            # Fix static MAC policy loop in ___mac_syscall: AMFI is a static policy,
            # and mac_base.o branched directly to return (+0x1dc, 0x14000077) bypassing
            # the AMFI-90 ELDEN_P_LCOMPAT hook at +0xa8 (0x1400002a).
            mb_bytes = bytearray(obj_mac_base.read_bytes())
            pat_old = struct.pack("<III", 0xd63f0120, 0xaa0003f6, 0x14000077)
            pat_new = struct.pack("<III", 0xd63f0120, 0xaa0003f6, 0x1400002a)
            if mb_bytes.count(pat_old) != 1:
                raise RuntimeError(f"expected 1 static-policy bypass branch in mac_base_c321.o, found {mb_bytes.count(pat_old)}")
            mb_off = mb_bytes.index(pat_old)
            mb_bytes[mb_off:mb_off + len(pat_old)] = pat_new
            obj_mac_base.write_bytes(bytes(mb_bytes))
            out_fl.append(str(obj_mac_base)); replaced["mac_base"] += 1
            continue
        if ln.endswith("/264-attempt1.o"):
            out_fl.append(str(obj_264)); replaced["264"] += 1
        elif ln.endswith("/564-attempt1.o"):
            out_fl.append(str(obj_564)); replaced["564"] += 1
        elif ln.endswith("/594-attempt1.o"):
            out_fl.append(str(obj_594)); replaced["594"] += 1
        elif ln.endswith("/kern_exec.o"):
            out_fl.append(str(obj_ke)); replaced["584"] += 1
        else:
            out_fl.append(ln)
    if replaced != {"264": 1, "564": 1, "594": 1, "584": 1, "mac_base": 1}:
        raise RuntimeError(f"unexpected filelist replacement counts: {replaced}")
    out_fl.append(str(obj_efp))
    out_fl.append(str(obj_c321))
    (WORK / "link.filelist").write_text("\n".join(out_fl) + "\n", encoding="utf-8")
    (WORK / "link_cmd.json").write_text(json.dumps(new_lc, indent=2), encoding="utf-8")
    run(new_lc, cwd=WORK, env=env)
    native = WORK / "native.macho"
    native_mi = mod_init_size(native)
    if native_mi != 824:
        raise RuntimeError(f"native.macho mod_init mismatch: {native_mi} != 824")
    nb = native.read_bytes()
    for tok in (b"ELDEN_FPDEC_LAUNCH", b"ELDEN_ANISETTED_LAUNCH", b"ELDEN_SAPD_LAUNCH", b"elden_fp",
                b"libunixnu_apple_auth_store.dylib", b"elden-thermal-profile", b"elden-prime-first",
                b"late-attach KEV_DL_IF_ATTACHED", b"ipad13,4-v7", b"elden_sm_user_sb_v3",
                b"elden-gpu-max-opp", b"cap0=%u cap1=%u",
                b"ELDEN_GPU_STAT", b"ELDEN_DATA RESET_FENCE_FROM_HALT", b"ELDEN_DATA REBOOT_FENCE_DIAG"):
        if tok not in nb:
            raise RuntimeError(f"missing expected token in native.macho: {tok!r}")
    for bad_tok in (b"mac-address-wifi0", b"SBChamoisWindowingEnabled", b"AppWindowGroupingBehavior"):
        if bad_tok in nb:
            raise RuntimeError(f"unexpected forbidden token in native.macho: {bad_tok!r}")
    assert_battery_temp_ceiling_45c(native, "__ZN12_GLOBAL__N_15freshEjPj")
    assert_battery_temp_ceiling_45c(native, "__ZN12_GLOBAL__N_116root_power_freshEjPj")
    print(f"[PASS] native.macho ({len(nb)} B, mod_init={native_mi} B, both fresh() verified 45.0C, no MDM/chosen-mac)", flush=True)

    # 6. Prelink (30 roots) + wrap entry
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    plan = json.loads((WT / "profiles/v91/image-build/plan.json").read_text(encoding="utf-8"))["prelink"]
    k_macho = WORK / "kernel.macho"
    pre = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(native),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(k_macho),
    ]
    roots = list(plan["roots"])
    # plan.json lists 31 roots = 30 original executable components + 1 codeless com.apple.iokit.IOHIDEventDriver.
    if len(roots) != 31 or "com.apple.iokit.IOHIDEventDriver" not in roots:
        raise RuntimeError(f"expected 31 prelink roots (30 exec + IOHIDEventDriver), got {len(roots)}")
    for n in roots:
        pre += ["--root", n]
    for n in plan.get("early-security-initializers", plan.get("early_security_initializers", [])):
        pre += ["--early-security-init", n]
    run(pre, cwd=WORK, env=env)
    entry_dir = WORK / "entry"
    run([
        sys.executable, str(WT / "tools/prepare_v91_entry.py"),
        "--kernel", str(k_macho),
        "--plan", str(WORK / "kernel.json"),
        "--output", str(entry_dir),
    ], cwd=WORK, env=env)
    ek_b = (entry_dir / "kernel.macho").read_bytes()
    print(f"[PASS] entry/kernel.macho ({len(ek_b)} B, Prelink 30/30 + IOHIDEventDriver)", flush=True)

    # 7. Package atop boot-signed-h39c-110g-165hz-full.img
    raw = H39C_IMG.read_bytes()
    ks = struct.unpack_from("<I", raw, 8)[0]
    decomp = gzip.decompress(raw[4096 : 4096 + ks])
    fat_off = decomp.find(b"ELDENRAM   ") - 43
    if fat_off < 0:
        raise RuntimeError("ELDENRAM marker not found in H39c base image")
    shim_b, uefi_b = decomp[:128], decomp[128:fat_off]
    fat = Fat(decomp[fat_off:])
    loader_b = fat.read("EFI/BOOT/BOOTAA64.EFI")
    data_b = fat.read("EFI/UniXNU/Payloads/data.packed")
    adt_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    tc_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpu_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    orig_toml = fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")

    # Verify Metal bundle inside H39c base image
    entries = parse_gpuaddon(gpu_b)
    metal_checked = False
    new_entries = []
    for rel, mode, rs, packed in entries:
        if rel == "addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2":
            m_sha = sha256_bytes(zlib.decompress(packed))
            if m_sha != CHAMPION_METAL_SHA256:
                raise RuntimeError(f"MetalV2 SHA mismatch: {m_sha}")
            metal_checked = True
            new_entries.append((rel, mode, rs, packed))
        elif rel == "bin/elden-laninstalld":
            lb = LAN_BIN.read_bytes()
            new_entries.append((rel, 0o755, len(lb), zlib.compress(lb, 9)))
        elif rel == "wallpaper-834-bg/assets/Background Dark.png":
            # Trim 1.67 MB dark wallpaper to keep 84 MiB FAT16 & UEFI gzip comfortably under ceiling
            print(f"[TRIM] dropping {rel} ({rs} B)", flush=True)
        else:
            new_entries.append((rel, mode, rs, packed))
    if not metal_checked:
        raise RuntimeError("NativeAdrenoMetalV2 missing from H39c gpuaddon")

    additions = [
        ("bin/fpdec_y700", 0o755, FPDEC_BIN.read_bytes()),
        ("lib/libunixnu_apple_auth_store.dylib", 0o755, DYLIB_R29.read_bytes()),
        ("lib/libredwood26_store.dylib", 0o755, STORE_R29.read_bytes()),
        ("bin/unixnu-anisetted", 0o755, ANISETTED_BIN.read_bytes()),
        ("daemons/org.unixnu.anisetted.plist", 0o644, ANISETTED_PLIST.read_bytes()),
        ("bin/unixnu-sapd", 0o755, SAPD_BIN.read_bytes()),
        ("daemons/org.unixnu.sapd.plist", 0o644, SAPD_PLIST.read_bytes()),
    ]
    existing_rels = {e[0] for e in new_entries}
    for rel, mode, blob in additions:
        if rel in existing_rels:
            raise RuntimeError(f"duplicate gpuaddon entry: {rel}")
        new_entries.append((rel, mode, len(blob), zlib.compress(blob, 9)))
    gpu_new = build_gpuaddon(new_entries)
    print(f"[PASS] gpuaddon: {len(gpu_b)} -> {len(gpu_new)} B ({len(new_entries)} entries)", flush=True)

    # Patch TrustCache
    extra_tc = [bytes.fromhex(v) for v in cdh.values()]
    tc_new = patch_trustcache(tc_b, bytes.fromhex(OLD_LAUNCHD_HEX), bytes.fromhex(new_ld_cdh), extra_tc)
    assert bytes.fromhex(CHAMPION_METAL_CDH) in tc_new
    print(f"[PASS] trustcache: {len(tc_b)} -> {len(tc_new)} B", flush=True)

    # Update unixnu.toml (zero amfi_get_out_of_my_way across ALL entries, keep elden-gop-console, append efp=3)
    m_sess = re.search(r"elden-debug-session=([0-9a-f]{16})", orig_toml)
    if not m_sess:
        raise RuntimeError("elden-debug-session not found in H39c unixnu.toml")
    tpl = orig_toml.replace(m_sess.group(1), "@SESSION@")
    tpl = tpl.replace(
        'title = "UniXNU Stage7 H39c-110g (Goal 16 Sprint 16C)"',
        'title = "UniXNU Stage7 H39c-110g FairPlay Game (Stage B r29)"',
        1,
    )
    m_args = re.search(r'^args\s*=\s*"([^"]+)"', tpl, re.M)
    if not m_args:
        raise RuntimeError("args not found in unixnu.toml")
    old_args = m_args.group(1)
    toks = old_args.split()
    toks = [
        "elden-thermal-profile=0" if t == "elden-thermal-profile=1" else
        "elden-prime-first=0" if t == "elden-prime-first=1" else
        "elden-dpu-hz=120" if t == "elden-dpu-hz=165" else
        t
        for t in toks
        if not t.startswith((
            "elden-wifi-aspm=",
            "elden-gpu-max-opp=",
            "gpu-dcvs-active-min=",
            "elden-cpu-cap0=",
            "elden-cpu-cap1=",
            "elden-touch-burst-ms=",
            "elden-touch-fast=",
            "elden-touch-latch=",
        ))
    ]
    for add in (
        "elden-wifi-aspm=0",
        "elden-gpu-max-opp=8",
        "gpu-dcvs-active-min=3",
        "elden-cpu-cap0=2496000",
        "elden-cpu-cap1=2841600",
        "elden-touch-burst-ms=180",
        "elden-touch-fast=0",
        "elden-touch-latch=1",
        "efp=3",
    ):
        if add not in toks:
            toks.append(add)
    new_args = " ".join(toks)
    for req in (
        "elden-thermal-profile=0", "elden-prime-first=0", "elden-wifi-aspm=0",
        "elden-dpu-hz=120", "elden-gpu-max-opp=8", "gpu-dcvs-active-min=3",
        "elden-cpu-cap0=2496000", "elden-cpu-cap1=2841600", "elden-touch-burst-ms=180",
        "elden-touch-fast=0", "elden-touch-latch=1",
        "elden-screen-class=14", "elden-model=ipad13,4", "elden-stage-manager=1",
        "elden-gop-console", "efcc=0", "elden-audio=0", "elden-dpu-panel-off=0", "efp=3",
    ):
        if req not in new_args.split():
            raise RuntimeError(f"missing required boot-arg: {req}")
    if "amfi_get_out_of_my_way" in tpl:
        raise RuntimeError("forbidden amfi_get_out_of_my_way found in unixnu.toml")
    args_len = len(new_args.replace("@SESSION@", "0" * 16).encode("utf-8"))
    if args_len > 1023:
        raise RuntimeError(f"boot-args too long: {args_len} > 1023")
    tpl = tpl.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)

    ident = (
        ek_b + tpl.encode("utf-8") + adt_b
        + hashlib.sha256(tc_new).digest() + hashlib.sha256(gpu_new).digest()
        + hashlib.sha256(shim_b).digest() + hashlib.sha256(data_b).digest()
    )
    session = hashlib.sha256(ident).hexdigest()[:16]
    menu = tpl.replace("@SESSION@", session).encode("utf-8")

    fat_img = build_fat16_84m({
        "EFI/BOOT/BOOTAA64.EFI": loader_b,
        "EFI/UniXNU/unixnu.toml": menu,
        "EFI/UniXNU/Payloads/kernel.macho": ek_b,
        "EFI/UniXNU/Payloads/data.packed": data_b,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": tc_new,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_b,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpu_new,
    })
    fr = fat16_free_bytes(fat_img)
    free_b = fr[0] if isinstance(fr, tuple) else fr
    print(f"[INFO] 84 MiB FAT16 free_bytes={free_b}", flush=True)
    if free_b <= 1048576:
        raise RuntimeError(f"FATAL: insufficient 84 MiB FAT16 free space: {free_b} B (<= 1 MiB)")

    payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=9, mtime=0)
    print(f"[INFO] UEFI gzip payload={len(payload)} B (limit=38350000, headroom={38350000 - len(payload)})", flush=True)
    if len(payload) > 38350000:
        raise RuntimeError(f"FATAL: UEFI gzip exceeds 38,350,000 B: {len(payload)}")

    hdr = bytearray(raw[:4096])
    struct.pack_into("<I", hdr, 8, len(payload))
    kpad = (len(payload) + 4095) & ~4095
    OUT_IMG.write_bytes(bytes(hdr) + payload + bytes(kpad - len(payload)))

    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_meta = avb_metadata(stock_boot)
    prop_args = []
    for pk, pv in stock_meta["props"].items():
        prop_args += ["--prop", f"{pk}:{pv}"]
    run([
        sys.executable, str(INPUTS / "signing/avbtool.py"),
        "add_hash_footer", "--image", str(OUT_IMG),
        "--partition_size", "100663296", "--partition_name", "boot",
        "--algorithm", "SHA256_RSA4096", "--key", str(INPUTS / "signing/signing-key.pem"),
        "--rollback_index", "1738713600", "--rollback_index_location", "0",
        "--salt", stock_meta["hashes"]["boot"][1].hex(),
    ] + prop_args)
    chk = check_image(OUT_IMG, "boot_a")
    if dict(chk.props) != stock_meta["props"]:
        raise RuntimeError("AVB props differ from stock")
    ci_objdump = "/root/llvm-20/bin/llvm-objdump"
    if not Path(ci_objdump).exists():
        ci_objdump = "llvm-objdump"
    run([
        sys.executable, str(WT / "tools/ci_kernel_check.py"),
        "--macho", str(native), "--expect-mod-init", "824",
        "--boot-img", str(OUT_IMG), "--max-boot-args", "1023",
        "--require-avb", "--llvm-objdump", ci_objdump,
    ], cwd=WORK, env=env)

    manifest = {
        "image": str(OUT_IMG),
        "size": OUT_IMG.stat().st_size,
        "sha256": chk.sha256,
        "session": session,
        "base_kernel": "H39c-110g (5614cb4)",
        "metal_bundle_sha256": CHAMPION_METAL_SHA256,
        "metal_bundle_cdhash": CHAMPION_METAL_CDH,
        "old_launchd_cdhash": OLD_LAUNCHD_HEX,
        "new_launchd_cdhash": new_ld_cdh,
        "cdhashes": cdh,
        "args_len": args_len,
        "boot_args": new_args.replace("@SESSION@", session),
        "native_mod_init_bytes": native_mi,
        "fat_mib": 84,
        "fat_free_bytes": free_b,
        "gzip_bytes": len(payload),
        "gzip_headroom_bytes": 38350000 - len(payload),
        "gpuaddon_bytes": len(gpu_new),
        "trustcache_bytes": len(tc_new),
        "avb_rollback_index": 1738713600,
        "avb_props_match_stock": True,
        "device_operation": False,
    }
    OUT_MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), flush=True)
    print(f"[PASS] BUILT & AVB-SIGNED {OUT_IMG}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
