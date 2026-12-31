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

WT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
EDL = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/efp-b1-20261219")
ST = EDL / "stage-b-appleauthstore"
H39C_IMG = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h39c-110g/boot-signed-h39c-110g-165hz-full.img")
H39C_DIR = Path("/root/elden-r86-work/stage7-fullstack-h39c-110g")
H39B_DIR = Path("/root/elden-r86-work/stage7-fullstack-h39b-110g")
GB6W77_DIR = Path("/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w77-p6win-ci")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_AR = "/root/llvm-20/bin/llvm-ar"
LLVM_NM = "/root/llvm-20/bin/llvm-nm"
LLVM_OBJCOPY = "/root/llvm-20/bin/llvm-objcopy"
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
DYLIB_R29 = ST / "libunixnu_apple_auth_store-r29b-ios17-arm64-4k-diag.dylib"
STORE_R29 = ST / "libredwood26_store-r29-ios17-arm64-4k.dylib"
ANISETTED_BIN = ST / "unixnu-anisetted-v016-ios17-arm64-4k"
ANISETTED_PLIST = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research/AppleAuthStore/anisetted/org.unixnu.anisetted.plist")
SAPD_BIN = ST / "unixnu-sapd-s2-ios17-arm64-4k"
SAPD_PLIST = ST / "org.unixnu.sapd.plist"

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
                if segname == b"__DATA_CONST" and sectname == b"__mod_init_func":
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
    fp_re = re.compile(r"\b([vqdsb]\d+\b|fmov|fadd|fsub|fmul|fdiv|scvtf|ucvtf|fcvtz|ldp\s+q|stp\s+q|ldr\s+q|str\s+q)", re.I)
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


def main() -> int:
    for p in (H39C_IMG, H39C_DIR, H39B_DIR, CORE1, STAGE6, ORIG_KC, RESULT_JSON, XNU_SRC,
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

    # 4b. Rebuild libEldenPcie.a for v2 Wi-Fi no-internet fix:
    #   - Keep H39c PianoNativeL45.o (real msi_data) + Station.o (saved_msi_*)
    #   - Swap Native.o back to gb6w77 (removes late /chosen/mac-address-wifi0 mutation that
    #     prevented configd IPMonitor from promoting en0 -> Global/IPv4 in h37b..h39c)
    #   - Rebuild EldenWifiNet17.late.o from WT Net17Source.py (restores KEV_DL_IF_ATTACHED
    #     while preserving H39a/H39c net_now_us, gLock, MTU 1600 clamp, stop drain)
    pcie_ar_dir = WORK / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(H39C_DIR / "pcie_ar/libEldenPcie.a")], cwd=pcie_ar_dir, env=env)
    gb6_nat_bytes = subprocess.check_output(
        [LLVM_AR, "p", str(GB6W77_DIR / "pcie_ar/libEldenPcie.a"), "Native.o"]
    )
    assert b"mac-address-wifi0" not in gb6_nat_bytes, "gb6w77 Native.o unexpectedly has mac-address-wifi0"
    (pcie_ar_dir / "Native.o").write_bytes(gb6_nat_bytes)
    assert_zero_fp_simd_obj(pcie_ar_dir / "Native.o", "Native.o(gb6w77)")

    net_dir = WT / "drivers/EldenWifi/net"
    n17_spec = importlib.util.spec_from_file_location("net17_src_v2", net_dir / "Net17Source.py")
    net17_mod = importlib.util.module_from_spec(n17_spec)
    assert n17_spec.loader is not None
    n17_spec.loader.exec_module(net17_mod)
    net_out = WORK / "wifi_net17"
    net_out.mkdir()
    gen_cpp = net_out / "EldenWifiNet17.cpp"
    gen_txt = net17_mod.source()
    gen_cpp.write_bytes(gen_txt if isinstance(gen_txt, bytes) else gen_txt.encode("utf-8"))

    unit_res = json.loads((CLEAN_BT_BASE / "units/result.json").read_text(encoding="utf-8"))
    wrow = unit_res["units"]["WcnPowerNative"]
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
    ncmd = ncmd[:ins_n] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ncmd[ins_n:]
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

    # 5. Relink native.macho atop H39c link_cmd.json + H39b link.filelist
    lc = json.loads((H39C_DIR / "link_cmd.json").read_text(encoding="utf-8"))
    new_lc = []
    pcie_swapped = 0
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
        else:
            new_lc.append(a)
    if pcie_swapped != 1:
        raise RuntimeError(f"expected exactly 1 libEldenPcie.a swap, got {pcie_swapped}")
    src_fl = (H39B_DIR / "link.filelist").read_text(encoding="utf-8").splitlines()
    out_fl = []
    replaced = {"264": 0, "564": 0, "594": 0, "584": 0}
    for ln in src_fl:
        if not ln.strip():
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
    if replaced != {"264": 1, "564": 1, "594": 1, "584": 1}:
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
                b"late-attach KEV_DL_IF_ATTACHED", b"ipad13,4-v7", b"elden_sm_user_sb_v2"):
        if tok not in nb:
            raise RuntimeError(f"missing expected token in native.macho: {tok!r}")
    if b"mac-address-wifi0" in nb:
        raise RuntimeError("unexpected mac-address-wifi0 still in native.macho!")
    print(f"[PASS] native.macho ({len(nb)} B, mod_init={native_mi} B)", flush=True)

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
    assert len(roots) == 31, f"expected 31 prelink roots (plan.json), got {len(roots)}"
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
    print(f"[PASS] entry/kernel.macho ({len(ek_b)} B, Prelink 30/30)", flush=True)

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
    if "efp=3" not in toks:
        toks.append("efp=3")
    new_args = " ".join(toks)
    for req in (
        "elden-thermal-profile=1", "elden-prime-first=1", "elden-screen-class=14",
        "elden-model=ipad13,4", "elden-stage-manager=1", "elden-gop-console",
        "efcc=0", "elden-audio=0", "elden-dpu-panel-off=0", "efp=3",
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
