#!/usr/bin/env python3
"""Wave 45-Sprint 2 Incremental Build on top of Wave 45-Sprint 1 (02412c9).

Integrates:
  - Pack #05: MobileSafariSettings.bundle (Scheme A1: 86 files from 21H461 044-75188-038.dmg)
              -> NGPUADD2 (prefbundles/MobileSafariSettings.bundle/...)
              -> 11/11 StaticTrustCache (+ arm64 aa9a6d34... & arm64e 3b0d7518...)
              -> kern_exec.c native_gpu_addon_mount(/private/var/ngpu/prefbundles -> /System/Library/PreferenceBundles)
  - Pack #06: NT36536 Hardware Low-Power DT2W (WKG 0x13 + PDC 109 / GIC 652 + 0 Hz polling)
              -> EldenNvtRuntime.o, EldenHidGlue.o, NativeLegacyDisplay.late.o,
                 EldenWakeGesture.o, EldenWakeIrq.o, EldenWakeNativeIrq.o -> libNativeLegacyDisplay.late.a
              -> elden-dt2w defaults to 0 (+0 B boot-args delta by default)

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 new/changed Elden warnings),
__mod_init_func == 824 B, Prelink 30/30, boot-args <= 620/1023 B,
11/11 StaticTrustCache CDHashes, FAT16 free >= 1.5 MiB, AG-26 0 findings, AVB signed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden")
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
BASE_XNU = CLEAN_BT_BASE / "xnu"

IPSW_21H461 = Path("/root/elden-r86-inputs/iPad_Pro_HFR_17.7.11_21H461_Restore.ipsw")
WAVE41S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s1")
WAVE42S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s3")
WAVE43S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s1")
WAVE45S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s1")
WAVE45S1_OUT = EDL_WORK / "stage7-fullstack-wave45s1"
WAVE45S1_IMG = WAVE45S1_OUT / "boot-signed-fullstack-wave45s1.img"
WAVE45S1_AUDIT = WAVE45S1_OUT / "audit-stage7-fullstack-wave45s1.json"

SAFARI_ARM64_CDHASH = "aa9a6d34e2c9a31501d0080ae1c4c1640b70073f"
SAFARI_ARM64E_CDHASH = "3b0d7518f2749bb8d0f7d7e7d547507130038ab3"
SAFARI_BIN_SHA256 = "bb5730680d4029fc148870f0a4b8875a6f3338e8d95b5d83106f7c2f53a46681"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_OBJCOPY = LLVM_BIN / "llvm-objcopy"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import icon_cpu_trust as ict
from link_v91_kernel import verify_original_executables
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6,
    STAGE6_FILES,
    P15R3,
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
    build_fat16_80m,
    check_zero_fp_simd_diff,
    run,
    sections,
    sha_bytes,
    sha_file,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS,
    verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    pad8,
    unpack_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
)
from build_and_package_stage7_fullstack_wave43s1 import (
    UPSTREAM_ALLOWED_STACK_FUNCS,
    compile_xnu_job_with_stack_warn,
    replace_once,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
    compile_cxx_cc1_stack,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    run_capture_stack,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s2")


def ensure_prefbundle_extracted(work_root: Path) -> Path:
    bundle_dst = work_root / "prefbundles/MobileSafariSettings.bundle"
    if bundle_dst.is_dir():
        existing = [p for p in bundle_dst.rglob("*") if p.is_file()]
        if len(existing) == 86 and (bundle_dst / "MobileSafariSettings").is_file():
            return bundle_dst
    extract_dir = work_root / "appos_extract"
    extract_dir.mkdir(parents=True, exist_ok=True)
    dmg_path = extract_dir / "044-75188-038.dmg"
    tc_path = extract_dir / "Firmware/044-75188-038.dmg.trustcache"
    if not dmg_path.is_file() or not tc_path.is_file():
        with zipfile.ZipFile(IPSW_21H461) as zf:
            if not dmg_path.is_file():
                zf.extract("044-75188-038.dmg", extract_dir)
            if not tc_path.is_file():
                zf.extract("Firmware/044-75188-038.dmg.trustcache", extract_dir)
    mnt = Path("/mnt/appos_21h461")
    mnt.mkdir(parents=True, exist_ok=True)
    if bundle_dst.exists():
        shutil.rmtree(bundle_dst)
    subprocess.run(["/usr/local/bin/apfs-fuse", "-o", "ro", str(dmg_path), str(mnt)], check=True)
    try:
        src_bundle = mnt / "root/System/Library/PreferenceBundles/MobileSafariSettings.bundle"
        keep_lproj = {"en.lproj", "en_GB.lproj", "zh_CN.lproj", "zh_TW.lproj", "zh_HK.lproj"}
        for p in sorted(src_bundle.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(src_bundle)
            if any(part.endswith(".lproj") for part in rel.parts) and rel.parts[0] not in keep_lproj:
                continue
            out_p = bundle_dst / rel
            out_p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out_p)
    finally:
        subprocess.run(["fusermount", "-u", str(mnt)], check=True)
    files = [p for p in bundle_dst.rglob("*") if p.is_file()]
    assert len(files) == 86, f"Expected 86 MobileSafariSettings.bundle files, got {len(files)}"
    tc_raw = tc_path.read_bytes()
    assert bytes.fromhex(SAFARI_ARM64_CDHASH) in tc_raw
    assert bytes.fromhex(SAFARI_ARM64E_CDHASH) in tc_raw
    return bundle_dst


def add_prefbundle_to_ngpuadd2(base_blob: bytes, bundle_dir: Path) -> bytes:
    base_entries = unpack_ngpuadd2(base_blob)
    files = []
    for name, (mode, data) in base_entries.items():
        if name.startswith("prefbundles/MobileSafariSettings.bundle/"):
            continue
        files.append((name, mode, data))
    for path in sorted(p for p in bundle_dir.rglob("*") if p.is_file()):
        rel = "prefbundles/MobileSafariSettings.bundle/" + path.relative_to(bundle_dir).as_posix()
        assert len(rel.encode("utf-8")) + 1 <= 160, f"NGPUADD2 path too long: {rel}"
        mode = 0o755 if path.name == "MobileSafariSettings" else 0o644
        files.append((rel, mode, path.read_bytes()))
    assert len(files) <= 4096, f"NGPUADD2 entries {len(files)} > 4096"
    files.sort(key=lambda x: x[0])
    body = b""
    for name, mode, data in files:
        encoded = name.encode("utf-8") + b"\0"
        packed = zlib.compress(data, 9)
        body += struct.pack("<IIQQ", len(encoded), mode, len(data), len(packed)) + pad8(encoded) + pad8(packed)
    blob = b"NGPUADD2" + struct.pack("<IIQ", len(files), 0, 24 + len(body)) + body
    unpacked = unpack_ngpuadd2(blob)
    assert len(unpacked) == len(files)
    for name, mode, data in files:
        umode, udata = unpacked[name]
        assert umode == mode and udata == data
    return blob


def append_cdhashes_to_trustcache(container: bytes, hex_list: list[str]) -> bytes:
    old = ict.parts(container)
    digests = sorted(bytes.fromhex(h) for h in hex_list)
    for d in digests:
        assert not any(p[i:i + 20] == d for p in old for i in range(24, len(p), 24)), f"CDHash already present: {d.hex()}"
    uid = hashlib.sha256(container + b"".join(digests)).digest()[:16]
    part = struct.pack("<I16sI", 2, uid, len(digests)) + b"".join(d + bytes([2, 0, 0, 0]) for d in digests)
    allparts = old + [part]
    offsets = []
    at = 4 * (len(allparts) + 1)
    for p in allparts:
        offsets.append(at)
        at += len(p)
    result = struct.pack("<I", len(allparts)) + struct.pack("<" + str(len(offsets)) + "I", *offsets) + b"".join(allparts)
    assert ict.parts(result)[:-1] == old and ict.parts(result)[-1] == part
    return result


def fat16_free_bytes(fat_img: bytes) -> tuple[int, int]:
    bps = struct.unpack_from("<H", fat_img, 11)[0]
    spc = fat_img[13]
    resv = struct.unpack_from("<H", fat_img, 14)[0]
    nfats = fat_img[16]
    root_ents = struct.unpack_from("<H", fat_img, 17)[0]
    tot16 = struct.unpack_from("<H", fat_img, 19)[0]
    spf = struct.unpack_from("<H", fat_img, 22)[0]
    tot32 = struct.unpack_from("<I", fat_img, 32)[0]
    total_secs = tot16 if tot16 else tot32
    root_secs = ((root_ents * 32) + bps - 1) // bps
    data_secs = total_secs - (resv + nfats * spf + root_secs)
    total_clusters = data_secs // spc
    fat_off = resv * bps
    free_clusters = 0
    for c in range(2, total_clusters + 2):
        val = struct.unpack_from("<H", fat_img, fat_off + c * 2)[0]
        if val == 0:
            free_clusters += 1
    return free_clusters * bps * spc, free_clusters


def compile_c_cc1_stack(
    ncap: dict,
    nres: dict,
    match_suffix: str,
    src_path: Path,
    obj_out: Path,
    extra_includes: list[Path],
    out_dir: Path,
    tag: str,
    env: dict[str, str],
    cwd: Path,
    allowed_funcs: set[str] | None = None,
) -> list[str]:
    idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith(match_suffix))
    cmd = list(nres[str(idx)]["command"])
    if "-ivfsoverlay" in cmd:
        vi = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[vi]).read_text())
        ov["fallthrough"] = True
        ov_p = out_dir / f"{tag}.overlay.json"
        ov_p.write_text(json.dumps(ov))
        cmd[vi] = str(ov_p)
    old_src = next(x for x in cmd if x.endswith(match_suffix))
    cmd[cmd.index(old_src)] = str(src_path)
    cmd[cmd.index("-o") + 1] = str(obj_out)
    ins = cmd.index("-cc1") + 1
    inc_flags: list[str] = []
    for inc in extra_includes:
        inc_flags += ["-I", str(inc)]
    cmd = cmd[:ins] + [
        *MACRO_PREFIX_FLAGS,
        *inc_flags,
        "-target-feature", "-neon",
        "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
        "-Wno-error=frame-larger-than",
    ] + cmd[ins:]
    run(cmd, tag, out_dir, cwd=cwd, env=env)
    return check_stack_warnings(out_dir / f"{tag}.log", obj_out.name, allowed_funcs)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extra-boot-args", default="", help="Optional extra space-separated boot-args")
    ap.add_argument("--out-dir", default="stage7-fullstack-wave45s2", help="Subdir under edl_work/")
    ap.add_argument("--img-name", default="boot-signed-fullstack-wave45s2.img")
    ap.add_argument("--audit-name", default="audit-stage7-fullstack-wave45s2.json")
    ap.add_argument("--title", default="FullStack-Wave45s2 (Pack05-SafariPasswords+Pack06-DT2W)")
    args = ap.parse_args()

    assert WAVE45S1_WORK.is_dir(), f"Missing Wave 45s1 work dir: {WAVE45S1_WORK}"
    assert WAVE45S1_IMG.is_file(), f"Missing Wave 45s1 img: {WAVE45S1_IMG}"
    assert WAVE45S1_AUDIT.is_file(), f"Missing Wave 45s1 audit: {WAVE45S1_AUDIT}"
    assert IPSW_21H461.is_file(), f"Missing 21H461 IPSW: {IPSW_21H461}"

    WORK.mkdir(parents=True, exist_ok=True)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT_WIN = EDL_WORK / args.out_dir
    if OUT.exists():
        shutil.rmtree(OUT)
    if ENTRY.exists():
        shutil.rmtree(ENTRY)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)

    # Step 0: AG-26 guardrails scan
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']}"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    # Step 1: Extract Pack #05 MobileSafariSettings.bundle (86 files)
    pref_bundle_dir = ensure_prefbundle_extracted(WORK)
    print(f"[OK] Step 1: Pack #05 MobileSafariSettings.bundle verified (86 files)")

    w45s1_lcmd = json.loads((WAVE45S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w45s1_audit = json.loads(WAVE45S1_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}

    # ------------------------------------------------------------------
    # Step 2 (Pack #05 kern_exec.c): add native_gpu_addon_mount for prefbundles
    # ------------------------------------------------------------------
    base_ke_c = WAVE43S1_WORK / "p02_xnu/bsd/kern/kern_exec.c"
    assert base_ke_c.is_file(), f"Missing base kern_exec.c: {base_ke_c}"
    ke_src_text = base_ke_c.read_text(encoding="utf-8")
    ke_anchor = "\tnative_gpu_prefs_install(p, scratch);\n"
    ke_add = (
        "\tstatic const char pref_source[] = \"/private/var/ngpu/prefbundles\", "
        "pref_point[] = \"/System/Library/PreferenceBundles\";\n"
        "\tstatic int native_gpu_addon6_stage = 0, native_gpu_addon6_status = -1;\n"
        "\tnative_gpu_addon_mount(p, scratch, 0x800,\n"
        "\t    pref_source, sizeof(pref_source),\n"
        "\t    pref_point, sizeof(pref_point),\n"
        "\t    \"/System/Library/PreferenceBundles/AccountSettingsUI.bundle\",\n"
        "\t    \"/System/Library/PreferenceBundles/MobileSafariSettings.bundle/Info.plist\",\n"
        "\t    &native_gpu_addon6_stage, &native_gpu_addon6_status);\n"
        "\tprintf(\"ELDEN_BOOT AppOS_PrefBundle stage=%d status=%d\\n\",\n"
        "\t    native_gpu_addon6_stage, native_gpu_addon6_status);\n"
    )
    ke_src_text = replace_once(ke_src_text, ke_anchor, ke_add + ke_anchor, "kern_exec prefbundles mount")
    p05_ke_c = OUT / "kern_exec.c"
    p05_ke_c.write_text(ke_src_text, encoding="utf-8")

    fl_idx = w45s1_lcmd.index("-filelist")
    old_fl_path = Path(w45s1_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()
    old_ke_matches = [Path(l) for l in fl_lines if l.endswith("/kern_exec.o")]
    assert len(old_ke_matches) == 1, f"Expected 1 kern_exec.o in filelist, got {old_ke_matches}"
    old_ke_obj = old_ke_matches[0]
    new_ke_obj = OUT / "kern_exec.o"

    ke_dir = WAVE43S1_WORK / "kernel/xnu_kern_exec"
    aid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    p05_overlay = WAVE42S3_WORK / "p05_overlay"
    ke_copied = {p.name: str(p) for p in ke_dir.iterdir() if p.is_file()}
    ke_copied["kern_exec.c"] = str(p05_ke_c)
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    ke_warns = compile_xnu_job_with_stack_warn(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w45s2", env,
        replacements_by_basename=ke_copied,
        replacements_by_suffix={"bsd/sys/trust_caches.h": str(p05_overlay / "bsd/sys/trust_caches.h")},
        extra_includes=[
            ke_dir,
            aid_dir,
            p05_overlay / "bsd",
            WORKTREE / "patches/xnu",
            Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source"),
        ],
        base_overlay_path=WAVE42S3_WORK / "kernel/kern_exec.overlay.json",
        cwd=ke_cwd if ke_cwd.exists() else OUT,
        warn_stack_size=512,
    )
    bad_ke_warns = []
    for w in ke_warns:
        m = re.search(r"in (?:function )?'([^']+)'", w)
        fn = m.group(1) if m else ""
        if fn not in UPSTREAM_ALLOWED_STACK_FUNCS:
            bad_ke_warns.append(w)
    assert not bad_ke_warns, f"Elden functions exceeded 512 B stack frame: {bad_ke_warns}"
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    assert b"ELDEN_BOOT AppOS_PrefBundle stage=%d status=%d" in new_ke_obj.read_bytes()
    rebuilt_objs["kern_exec.o"] = sha_file(new_ke_obj)
    kstack_warns["kern_exec.o"] = ke_warns

    new_fl_lines = [str(new_ke_obj) if l == str(old_ke_obj) else l for l in fl_lines]
    assert sum(1 for l in fl_lines if l == str(old_ke_obj)) == 1
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(f"[OK] Step 2: kern_exec.o rebuilt (0 FP/SIMD, 0 new >512B stack): {rebuilt_objs['kern_exec.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 3 (Pack #06): libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w45s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    # 3a. NativeLegacyDisplay.late.o
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    disp_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(nres[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512", "-Wno-error=frame-larger-than",
    ] + dcmd[ins_d:]
    run(dcmd, "display-native-compile-w45s2", OUT, cwd=disp_cwd, env=env)
    kstack_warns["NativeLegacyDisplay.late.o"] = check_stack_warnings(OUT / "display-native-compile-w45s2.log", "NativeLegacyDisplay.late.o")
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w45s2", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)

    # 3b. EldenHidGlue.o
    hid_glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    old_hid_obj = OUT / "EldenHidGlue.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))
    raw_hid_obj = OUT / "EldenHidGlue.raw.o"
    new_hid_obj = OUT / "EldenHidGlue.o"
    kstack_warns["EldenHidGlue.o"] = compile_cxx_cc1_stack(
        ncap, nres, "/EldenHidGlue.cpp", hid_glue_src, raw_hid_obj,
        [WORKTREE / "scripts/driver-patches"], OUT, "hid-glue-compile-w45s2", env, cwd=disp_cwd,
        allowed_funcs={"rpcTouchWorker(void*, int)"},
    )
    if sections(raw_hid_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_hid_obj), str(new_hid_obj)], "hid-glue-strip-w45s2", OUT)
    else:
        shutil.copy2(raw_hid_obj, new_hid_obj)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_hid_obj))
    assert_zero_fp_simd_obj(new_hid_obj, "EldenHidGlue.o")
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "EldenHidGlue.o")
    assert b"elden_hid_request_wake_only" in new_hid_obj.read_bytes() or b"wake-only" in new_hid_obj.read_bytes()
    rebuilt_objs["EldenHidGlue.o"] = sha_file(new_hid_obj)

    # 3c. EldenNvtRuntime.o
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    wake_dir = WORKTREE / "drivers/EldenWake"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = CLEAN_BT_BASE / "nvt"
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    raw_rt_obj = OUT / "EldenNvtRuntime.raw.o"
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [touch_dir, wake_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    kstack_warns["EldenNvtRuntime.o"] = compile_cxx_cc1_stack(
        ncap, nres, "/NativeHidInput.cpp", touch_dir / "Runtime.cpp", raw_rt_obj,
        touch_inc, OUT, "nvt-runtime-compile-w45s2", env, cwd=disp_cwd,
        allowed_funcs={"(anonymous namespace)::worker(void*, int)"},
    )
    if sections(raw_rt_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_rt_obj), str(new_rt_obj)], "nvt-rt-strip-w45s2", OUT)
    else:
        shutil.copy2(raw_rt_obj, new_rt_obj)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_rt_obj))
    assert_zero_fp_simd_obj(new_rt_obj, "EldenNvtRuntime.o")
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")
    rt_raw = new_rt_obj.read_bytes()
    assert b"elden-dt2w" in rt_raw and b"elden-touch-fast" in rt_raw
    rebuilt_objs["EldenNvtRuntime.o"] = sha_file(new_rt_obj)

    # 3d. EldenWakeGesture.o, EldenWakeIrq.o, EldenWakeNativeIrq.o
    gesture_obj = OUT / "EldenWakeGesture.o"
    kstack_warns["EldenWakeGesture.o"] = compile_c_cc1_stack(
        ncap, nres, "/Protocol.c", wake_dir / "Gesture.c", gesture_obj,
        [wake_dir], OUT, "wake-gesture-compile-w45s2", env, cwd=disp_cwd,
    )
    assert not any(k.endswith("/__mod_init_func") for k in sections(gesture_obj))
    assert_zero_fp_simd_obj(gesture_obj, "EldenWakeGesture.o")
    rebuilt_objs["EldenWakeGesture.o"] = sha_file(gesture_obj)

    irq_obj = OUT / "EldenWakeIrq.o"
    kstack_warns["EldenWakeIrq.o"] = compile_c_cc1_stack(
        ncap, nres, "/Protocol.c", wake_dir / "Irq.c", irq_obj,
        [wake_dir], OUT, "wake-irq-compile-w45s2", env, cwd=disp_cwd,
    )
    assert not any(k.endswith("/__mod_init_func") for k in sections(irq_obj))
    assert_zero_fp_simd_obj(irq_obj, "EldenWakeIrq.o")
    rebuilt_objs["EldenWakeIrq.o"] = sha_file(irq_obj)

    raw_nirq_obj = OUT / "EldenWakeNativeIrq.raw.o"
    nirq_obj = OUT / "EldenWakeNativeIrq.o"
    kstack_warns["EldenWakeNativeIrq.o"] = compile_cxx_cc1_stack(
        ncap, nres, "/NativeHidInput.cpp", wake_dir / "NativeIrq.cpp", raw_nirq_obj,
        [wake_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include"],
        OUT, "wake-native-irq-compile-w45s2", env, cwd=disp_cwd,
    )
    if sections(raw_nirq_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_nirq_obj), str(nirq_obj)], "wake-nirq-strip-w45s2", OUT)
    else:
        shutil.copy2(raw_nirq_obj, nirq_obj)
    assert not any(k.endswith("/__mod_init_func") for k in sections(nirq_obj))
    assert_zero_fp_simd_obj(nirq_obj, "EldenWakeNativeIrq.o")
    rebuilt_objs["EldenWakeNativeIrq.o"] = sha_file(nirq_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w45s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    shutil.copy2(new_hid_obj, disp_ar_dir / "EldenHidGlue.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w45s2", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 3: libNativeLegacyDisplay.late.a rebuilt (3 objects + libEldenWake.a reused, 0 FP/SIMD, 0 __mod_init_func)")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = []
    for s in w45s1_lcmd:
        if s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif s == str(old_fl_path):
            lcmd.append(str(new_fl_path))
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w45s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text(encoding="utf-8"))["prelink"]
    pre = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(OUT / "native.macho"),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(OUT / "kernel.macho"),
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w45s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w45s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 5: Pack #05 gpuaddon + 11/11 TrustCache -> FAT16 (>=1.5 MiB free) -> AVB
    # ------------------------------------------------------------------
    w45s1_raw = WAVE45S1_IMG.read_bytes()
    w45s1_ksize = struct.unpack_from("<I", w45s1_raw, 8)[0]
    w45s1_decomp = gzip.decompress(w45s1_raw[4096:4096 + w45s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w45s1_fat = Fat(w45s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w45s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w45s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w45s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w45s1_audit["adt_sha256"]
    assert b"ephemeral-storage" in adt_bytes

    gpuaddon_bytes = add_prefbundle_to_ngpuadd2(base_gpuaddon_bytes, pref_bundle_dir)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)

    trust_bytes = append_cdhashes_to_trustcache(base_trust_bytes, [SAFARI_ARM64_CDHASH, SAFARI_ARM64E_CDHASH])
    trustcache_cdhashes = dict(w45s1_audit["trustcache_cdhashes"])
    trustcache_cdhashes["MobileSafariSettings_arm64"] = SAFARI_ARM64_CDHASH
    trustcache_cdhashes["MobileSafariSettings_arm64e"] = SAFARI_ARM64E_CDHASH
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 5: gpuaddon={len(gpuaddon_bytes)} B (sha={gpuaddon_sha[:12]}), TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    assert metadata(stock_vbmeta)["chains"]["boot"][0] == 3

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w39 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w39]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    kept = [t for t in kept if t.partition("=")[0] != "eca"]
    extra_tokens = [t for t in args.extra_boot_args.split() if t]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
        *extra_tokens,
    ])
    for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
        assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
    assert "elden-audio=1" not in new_args.split()
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 620, f"boot_args_bytes={boot_args_bytes} > 620"

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{args.title}"', 1)
    )
    loader_bytes = loader_path.read_bytes()
    data_bytes = data_path.read_bytes()
    identity = (
        ek_bytes + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_img = build_fat16_80m({
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_bytes,
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    })
    free_bytes, free_clusters = fat16_free_bytes(fat_img)
    assert free_bytes >= int(1.5 * 1024 * 1024), f"FAT16 free {free_bytes} B < 1.5 MiB!"
    print(f"[OK] FAT16 ESP free space: {free_bytes / (1024*1024):.2f} MiB ({free_clusters} clusters)")

    compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / args.img_name
    signed.write_bytes(boot)
    cmd = [
        sys.executable, str(avbtool), "add_hash_footer",
        "--image", str(signed), "--partition_name", "boot", "--partition_size", "100663296",
        "--algorithm", "SHA256_RSA4096", "--key", str(key_path),
        "--rollback_index", "1738713600", "--salt", meta_avb["hashes"]["boot"][1].hex(),
    ]
    for k, v in meta_avb["props"].items():
        cmd += ["--prop", f"{k}:{v}"]
    subprocess.run(cmd, check=True)

    win_img = OUT_WIN / args.img_name
    shutil.copyfile(signed, win_img)
    checked = check_image(win_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    out_sha = sha_file(win_img)

    audit = {
        "wave": "wave45s2",
        "baseline_wave": "wave45s1 (02412c9)",
        "title": args.title,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "gpuaddon_sha256": gpuaddon_sha,
        "gpuaddon_bytes": len(gpuaddon_bytes),
        "fat16_free_bytes": free_bytes,
        "fat16_free_clusters": free_clusters,
        "boot_args_bytes": boot_args_bytes,
        "extra_boot_args": extra_tokens,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "rebuilt_objects": rebuilt_objs,
        "kstack_warnings_512": kstack_warns,
        "trustcache_count": len(trustcache_cdhashes),
        "trustcache_parts": len(ict.parts(trust_bytes)),
        "trustcache_cdhashes": trustcache_cdhashes,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / args.audit_name).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 45s2 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B TC=11/11")


if __name__ == "__main__":
    import traceback
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / "build_error.log").write_text(tb, encoding="utf-8")
        print(tb, file=sys.stderr, flush=True)
        sys.exit(1)
