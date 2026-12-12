#!/usr/bin/env python3
"""Wave 46-Sprint 3 Incremental Build on top of Wave 46-Sprint 2 (7970e2e).

Integrates Pack #02 (Wave 46 Debug & KDP Pack — all default-off, +0 B boot-args):
  - XNU osfmk/arm64/sleh.c (weak PMUv3 trap fixup hook)
  - XNU osfmk/kdp/kdp.c + kdp_udp.c + osfmk/kern/debug.c (ARM64 KDP lossless resume)
  - patches/xnu/EldenBootUiTraceProbe.c (default-off eui-trace=1 / epmu-trace=1)
  - patches/xnu/EldenBootDiagExport.c (default-off ediag-export=1 / cache-log=1 / elat1=1 + diag-ls / diag-tail / kthread)
  - profiles/v91/sources/usb/Dwc3.{h,c} (Dual-CDC default-off ecdc2=1; DWC3_DMA_BYTES == 32768 B intact)
  - profiles/v91/sources/usb/EldenKdpNet.c (KDPF v1 over USB-CDC, default-off ekdp=1)
  - scripts/driver-patches/EldenUsbDebugXnu.inc (KDP glue + debugger/diag-ls/diag-tail/kthread + cache-log tick)

Produces two AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave46s3.img (default champion, boot-args == 597/1023 B, +0 B)
  2. boot-signed-w46s3-diag-kdp.img     (explore, +eui-trace=1 ediag-export=1 cache-log=1 ecdc2=1 ekdp=1 ekdp-reset=10, 665/1023 B)
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden")
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
BASE_XNU = CLEAN_BT_BASE / "xnu"

WAVE45S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s1")
WAVE46S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s2")
WAVE46S2_OUT = EDL_WORK / "stage7-fullstack-wave46s2"
WAVE46S2_IMG = WAVE46S2_OUT / "boot-signed-fullstack-wave46s2.img"
WAVE46S2_AUDIT = WAVE46S2_OUT / "audit-stage7-fullstack-wave46s2.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"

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
from build_and_package_stage7_fullstack_wave42s1 import (
    XNU_BSD_CWD,
    XNU_OSFMK_CWD,
    patch_vfs_overlay,
)
from build_and_package_stage7_fullstack_wave43s1 import (
    compile_xnu_job_with_stack_warn,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s3")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave46s3"


def load_apply_mod():
    p = AG_WORK / "wave46-patches/02-w46-debug-kdp-pack/apply_debug_kdp.py"
    spec = importlib.util.spec_from_file_location("apply_debug_kdp", str(p))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def compile_standalone_xnu_c(
    xres: dict,
    template_job_id: str,
    src_path: Path,
    obj_out: Path,
    out_dir: Path,
    label: str,
    env: dict,
    cwd: Path,
    extra_includes: list[Path] | None = None,
    extra_after: list[Path] | None = None,
) -> list[str]:
    job = xres[template_job_id]
    cmd = list(job["command"])
    if "-ivfsoverlay" in cmd:
        ov_idx = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[ov_idx]).read_text(encoding="utf-8"))
        ov["fallthrough"] = True
        ov_out = out_dir / f"{obj_out.stem}.overlay.json"
        ov_out.write_text(json.dumps(ov), encoding="utf-8")
        cmd[ov_idx] = str(ov_out)
    # Replace source file (last .c argument)
    src_idx = max(i for i, a in enumerate(cmd) if a.endswith(".c"))
    cmd[src_idx] = str(src_path)
    cmd[cmd.index("-o") + 1] = str(obj_out)
    # Remove -Werror=frame-larger-than if any, add scalar + stack warn flags
    ins = cmd.index("-cc1") + 1
    add = [
        *MACRO_PREFIX_FLAGS,
    ]
    for inc in (extra_includes or []):
        add += ["-I", str(inc)]
    for inc in (extra_after or []):
        add += ["-idirafter", str(inc)]
    suffix = [
        "-target-feature", "-neon",
        "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
        "-Wno-error=frame-larger-than",
        "-Wno-error",
    ]
    cmd = cmd[:ins] + add + cmd[ins:] + suffix
    run(cmd, label, out_dir, cwd=cwd, env=env)
    return check_stack_warnings(out_dir / f"{label}.log", obj_out.name, set())


def main() -> None:
    assert WAVE46S2_WORK.is_dir(), f"Missing Wave 46s2 work dir: {WAVE46S2_WORK}"
    assert WAVE46S2_IMG.is_file(), f"Missing Wave 46s2 img: {WAVE46S2_IMG}"
    assert WAVE46S2_AUDIT.is_file(), f"Missing Wave 46s2 audit: {WAVE46S2_AUDIT}"
    assert (WAVE45S1_WORK / "kernel/ufs_src").is_dir(), "Missing Wave 45s1 ufs_src"

    WORK.mkdir(parents=True, exist_ok=True)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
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

    w46s2_lcmd = json.loads((WAVE46S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w46s2_audit = json.loads(WAVE46S2_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1: Patch & rebuild 4 XNU C objects (sleh.o, kdp.o, kdp_udp.o, debug.o)
    # ------------------------------------------------------------------
    apply_mod = load_apply_mod()
    xnu_overlay_root = OUT / "xnu_overlay"
    xnu_src_base = CLEAN_BT_BASE / "source/xnu"
    w30s2_sleh_src = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug/xnu_wave30s2/source/sleh.c")
    assert w30s2_sleh_src.is_file(), f"Missing wave30s2 sleh.c: {w30s2_sleh_src}"
    xnu_sources = {
        "osfmk/arm64/sleh.c": w30s2_sleh_src,
        "osfmk/kdp/kdp.c": xnu_src_base / "osfmk/kdp/kdp.c",
        "osfmk/kdp/kdp_udp.c": xnu_src_base / "osfmk/kdp/kdp_udp.c",
        "osfmk/kern/debug.c": xnu_src_base / "osfmk/kern/debug.c",
    }
    for rel, src_p in xnu_sources.items():
        dst = xnu_overlay_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_p, dst)
    for pname in ("01-boot-uitrace-diag-xnu-sleh.patch", "02-elden-kdp-resume-21h461.patch"):
        ok, tot = apply_mod.verify_or_apply_patch(WORKTREE / "patches/xnu" / pname, xnu_overlay_root, apply_changes=True)
        assert ok == tot, f"Patch {pname} mismatch: {ok}/{tot}"

    fl_idx = w46s2_lcmd.index("-filelist")
    old_fl_path = Path(w46s2_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()
    fl_replacements: dict[str, str] = {}

    xnu_jobs = [
        ("303", "osfmk/arm64/sleh.c", "sleh.o", "/sleh.o"),
        ("3", "osfmk/kdp/kdp.c", "kdp.o", "/3-attempt1.o"),
        ("8", "osfmk/kdp/kdp_udp.c", "kdp_udp.o", "/8-attempt1.o"),
        ("52", "osfmk/kern/debug.c", "debug.o", "/52-attempt1.o"),
    ]
    for job_id, rel_c, obj_name, fl_suffix in xnu_jobs:
        matches = [Path(l) for l in fl_lines if l.endswith(fl_suffix)]
        assert len(matches) == 1, f"Expected 1 {obj_name} in filelist, got {matches}"
        old_obj = matches[0]
        new_obj = OUT / obj_name
        warns = compile_xnu_job_with_stack_warn(
            xres, job_id, new_obj, OUT, f"compile-{obj_name[:-2]}-w46s3", env,
            replacements_by_suffix={rel_c: str(xnu_overlay_root / rel_c)},
            cwd=XNU_OSFMK_CWD,
            warn_stack_size=512,
        )
        assert sections(new_obj).get("__DATA/__mod_init_func", 0) == sections(old_obj).get("__DATA/__mod_init_func", 0)
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        rebuilt_objs[obj_name] = sha_file(new_obj)
        kstack_warns[obj_name] = warns
        fl_replacements[str(old_obj)] = str(new_obj)
    print(f"[OK] Step 1: 4 XNU objects rebuilt (sleh/kdp/kdp_udp/debug, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2: Compile EldenBootUiTraceProbe.o & EldenBootDiagExport.o
    # ------------------------------------------------------------------
    ui_probe_obj = OUT / "EldenBootUiTraceProbe.o"
    ui_warns = compile_standalone_xnu_c(
        xres, "303", WORKTREE / "patches/xnu/EldenBootUiTraceProbe.c", ui_probe_obj,
        OUT, "compile-EldenBootUiTraceProbe-w46s3", env,
        cwd=XNU_OSFMK_CWD,
        extra_includes=[WORKTREE / "patches/xnu"],
    )
    assert sections(ui_probe_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(ui_probe_obj, "EldenBootUiTraceProbe.o")
    rebuilt_objs["EldenBootUiTraceProbe.o"] = sha_file(ui_probe_obj)
    kstack_warns["EldenBootUiTraceProbe.o"] = ui_warns

    diag_obj = OUT / "EldenBootDiagExport.o"
    diag_warns = compile_standalone_xnu_c(
        xres, "645", WORKTREE / "patches/xnu/EldenBootDiagExport.c", diag_obj,
        OUT, "compile-EldenBootDiagExport-w46s3", env,
        cwd=XNU_BSD_CWD,
        extra_includes=[WORKTREE / "patches/xnu"],
        extra_after=[Path("/root/xnu-tree/iokit"), xnu_src_base / "iokit"],
    )
    assert sections(diag_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(diag_obj, "EldenBootDiagExport.o")
    rebuilt_objs["EldenBootDiagExport.o"] = sha_file(diag_obj)
    kstack_warns["EldenBootDiagExport.o"] = diag_warns
    print(f"[OK] Step 2: EldenBootUiTraceProbe.o & EldenBootDiagExport.o compiled (0 FP/SIMD, 0 stack warns)")

    new_fl_lines = [fl_replacements.get(l, l) for l in fl_lines] + [str(ui_probe_obj), str(diag_obj)]
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------
    # Step 3: Rebuild EldenDwc3.o, EldenKdpNet.o, ShengUfs.o -> libShengUfs.a
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w46s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE45S1_WORK / "kernel/ufs_src", ufs_src_dir)
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.h", ufs_src_dir / "Dwc3.h")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.c", ufs_src_dir / "Dwc3.c")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/EldenKdpNet.c", ufs_src_dir / "EldenKdpNet.c")
    shutil.copy2(WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc", ufs_src_dir / "EldenUsbDebugXnu.inc")
    dwc3_h_txt = (ufs_src_dir / "Dwc3.h").read_text(encoding="utf-8")
    assert "#define DWC3_DMA_BYTES 32768u" in dwc3_h_txt, "DWC3_DMA_BYTES != 32768u!"

    ufs_files = {p.name: str(p) for p in ufs_src_dir.iterdir() if p.is_file()}
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT

    # 3a) EldenDwc3.o (native job 583)
    dwc_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/Dwc3.c"))
    dwc_cmd = list(nres[str(dwc_idx)]["command"])
    if "-ivfsoverlay" in dwc_cmd:
        dvi = dwc_cmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dwc_cmd[dvi]).read_text())
        patch_vfs_overlay(dov, ufs_files)
        dov_p = OUT / "EldenDwc3.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dwc_cmd[dvi] = str(dov_p)
    old_dwc_src = next(x for x in dwc_cmd if x.endswith("/Dwc3.c"))
    dwc_cmd[dwc_cmd.index(old_dwc_src)] = str(ufs_src_dir / "Dwc3.c")
    new_dwc_obj = OUT / "EldenDwc3.o"
    dwc_cmd[dwc_cmd.index("-o") + 1] = str(new_dwc_obj)
    ins_dwc = dwc_cmd.index("-cc1") + 1
    dwc_cmd = dwc_cmd[:ins_dwc] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(ufs_src_dir),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + dwc_cmd[ins_dwc:]
    run(dwc_cmd, "dwc3-compile-w46s3", OUT, cwd=ufs_cwd, env=env)
    kstack_warns["EldenDwc3.o"] = check_stack_warnings(OUT / "dwc3-compile-w46s3.log", "EldenDwc3.o", set())
    old_dwc_obj = OUT / "EldenDwc3.old.o"
    old_dwc_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "EldenDwc3.o"]))
    assert sections(new_dwc_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_dwc_obj, "EldenDwc3.o")
    check_zero_fp_simd_diff(old_dwc_obj, new_dwc_obj, "EldenDwc3.o")
    rebuilt_objs["EldenDwc3.o"] = sha_file(new_dwc_obj)

    # 3b) EldenKdpNet.o (using job 583 template)
    kdp_cmd = list(nres[str(dwc_idx)]["command"])
    if "-ivfsoverlay" in kdp_cmd:
        kvi = kdp_cmd.index("-ivfsoverlay") + 1
        kov = json.loads(Path(kdp_cmd[kvi]).read_text())
        patch_vfs_overlay(kov, ufs_files)
        kov_p = OUT / "EldenKdpNet.overlay.json"
        kov_p.write_text(json.dumps(kov))
        kdp_cmd[kvi] = str(kov_p)
    old_kdp_src = next(x for x in kdp_cmd if x.endswith("/Dwc3.c"))
    kdp_cmd[kdp_cmd.index(old_kdp_src)] = str(ufs_src_dir / "EldenKdpNet.c")
    new_kdp_obj = OUT / "EldenKdpNet.o"
    kdp_cmd[kdp_cmd.index("-o") + 1] = str(new_kdp_obj)
    ins_kdp = kdp_cmd.index("-cc1") + 1
    kdp_cmd = kdp_cmd[:ins_kdp] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(ufs_src_dir),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + kdp_cmd[ins_kdp:]
    run(kdp_cmd, "kdpnet-compile-w46s3", OUT, cwd=ufs_cwd, env=env)
    kstack_warns["EldenKdpNet.o"] = check_stack_warnings(OUT / "kdpnet-compile-w46s3.log", "EldenKdpNet.o", set())
    assert sections(new_kdp_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_kdp_obj, "EldenKdpNet.o")
    rebuilt_objs["EldenKdpNet.o"] = sha_file(new_kdp_obj)

    # 3c) ShengUfs.o (native job 582)
    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    patch_vfs_overlay(ufs_ov, ufs_files)
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))
    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
        *MACRO_PREFIX_FLAGS,
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue/upstream"),
        "-I", str(WORKTREE / "drivers/EldenUfsIdle"),
        "-I", str(WORKTREE / "drivers/EldenUfsWait"),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-I", str(WORKTREE / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WORKTREE / "scripts/driver-patches"),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ufs_cmd[ins_ufs:]
    run(ufs_cmd, "shengufs-compile-w46s3", OUT, cwd=ufs_cwd, env=env)
    PREEXISTING_UFS_STACK_FUNCS = {
        "elden_ufs_prdt_build",
        "NativeUfs::adoptAndRead(unsigned int)",
        "(anonymous namespace)::hostRead4k(unsigned char, unsigned long long, unsigned int, void*)",
        "native_ufs_progress_text",
        "formatUfsRootDiagnostics(char*, unsigned long, UfsRootDiagnostics const&, char const*, char const*)",
        "eldenUsbPump(bool)",
        "NativeUfs::start(IOService*)",
        "(anonymous namespace)::nativeBuildPrds(void const*, unsigned long long, (anonymous namespace)::UfsPrd*)",
        "eldenSmpGuardWorker(void*, int)",
        "eldenSmpHoldWindow(unsigned int)",
    }
    kstack_warns["ShengUfs.o"] = check_stack_warnings(OUT / "shengufs-compile-w46s3.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for marker in (b"ELDEN ACK DIAG_LS", b"ELDEN ACK DIAG_TAIL", b"ELDEN_KDP: init rc=", b"ELDEN_USB: dual-cdc rc="):
        assert marker in ufs_raw, f"Missing marker {marker!r} in ShengUfs.o"
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w46s3", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_dwc_obj, ufs_ar_dir / "EldenDwc3.o")
    shutil.copy2(new_kdp_obj, ufs_ar_dir / "EldenKdpNet.o")
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w46s3", OUT, cwd=ufs_ar_dir)
    ar_replacements[ufs_arg] = new_ufs_ar
    print(f"[OK] Step 3: libShengUfs.a rebuilt (dwc3={rebuilt_objs['EldenDwc3.o'][:12]}, kdpnet={rebuilt_objs['EldenKdpNet.o'][:12]}, ufs={rebuilt_objs['ShengUfs.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = []
    for s in w46s2_lcmd:
        if s in ar_replacements:
            lcmd.append(f"-Wl,-force_load,{ar_replacements[s]}")
        elif s == str(old_fl_path):
            lcmd.append(str(new_fl_path))
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w46s3", OUT, OUT)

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
    run(pre, "prelink-w46s3", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w46s3", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 5: Reuse Wave 46s2 ADT / 11/11 TrustCache / gpuaddon -> Package 2 Images
    # ------------------------------------------------------------------
    w46s2_raw = WAVE46S2_IMG.read_bytes()
    w46s2_ksize = struct.unpack_from("<I", w46s2_raw, 8)[0]
    w46s2_decomp = gzip.decompress(w46s2_raw[4096:4096 + w46s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w46s2_fat = Fat(w46s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w46s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w46s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w46s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w46s2_audit["adt_sha256"]
    assert gpuaddon_sha == w46s2_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes
    trustcache_cdhashes = dict(w46s2_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 5: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
    loader_bytes = loader_path.read_bytes()
    data_bytes = data_path.read_bytes()
    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))

    variants = [
        (
            "wave46s3",
            "boot-signed-fullstack-wave46s3.img",
            "audit-stage7-fullstack-wave46s3.json",
            "FullStack-Wave46s3 (DebugKdpPack-DefaultOff)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave46s3-diag-kdp",
            "boot-signed-w46s3-diag-kdp.img",
            "audit-w46s3-diag-kdp.json",
            "FullStack-Wave46s3-DiagKdp (DualCDC+Diag+UiTrace+KDP)",
            [
                "elden-dt2w=1", "elden-touch-fast=1",
                "eui-trace=1", "ediag-export=1", "cache-log=1",
                "ecdc2=1", "ekdp=1", "ekdp-reset=10",
            ],
            665,
        ),
    ]

    for wave_tag, img_name, audit_name, title, extra_tokens, expected_ba_len in variants:
        new_args = " ".join(kept + [
            "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
            "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
            "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
            "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
            *extra_tokens,
        ])
        tokens = new_args.split()
        for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
            assert must_have in tokens, f"Missing mandatory boot-arg {must_have}!"
        assert "elden-audio=1" not in tokens
        # Ensure debug=0x14e (no 0x200)
        dbg_toks = [t for t in tokens if t.startswith("debug=")]
        assert dbg_toks, "Missing debug= boot-arg"
        for dt in dbg_toks:
            dv = int(dt.split("=", 1)[1], 0)
            assert (dv & 0x200) == 0, f"Forbidden 0x200 in {dt}"
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"
        assert boot_args_bytes <= 750, f"{img_name}: boot_args_bytes={boot_args_bytes} > 750"

        template = (
            base_template
            .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
            .replace(f'title = "{old_title}"', f'title = "{title}"', 1)
        )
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

        compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
        header = bytearray(4096)
        header[:8] = b"ANDROID!"
        for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
            struct.pack_into("<I", header, off, spec[k])
        struct.pack_into("<I", header, 8, len(compressed))
        header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
        boot = bytes(header) + compressed
        boot += bytes(-len(boot) % 4096)
        signed = WORK / img_name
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

        win_img = OUT_WIN / img_name
        shutil.copyfile(signed, win_img)
        checked = check_image(win_img, "boot_a")
        assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
        out_sha = sha_file(win_img)

        audit = {
            "wave": wave_tag,
            "baseline_wave": "wave46s2 (7970e2e)",
            "title": title,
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
            "debug_tokens": dbg_toks,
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
        (OUT_WIN / audit_name).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
        print(f"[PASS] {img_name}: SESSION={session} SHA256={out_sha[:16]}... boot_args={boot_args_bytes}/1023B FAT16_free={free_bytes/(1024*1024):.2f}MiB")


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
