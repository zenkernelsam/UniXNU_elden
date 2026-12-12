#!/usr/bin/env python3
"""Wave 31-Sprint 2 Build: P0 Boot Turbo (~20s / 69.89 MiB RAM) + Early Probe Cleanup + Touch Zero-Alloc Buffer.

Baseline: Wave 31-Sprint 1 (HEAD 2c7e14d, Display P0 Zero-Spin Async A2D + GPU P0 PR #35/#34 + libEldenRtc.a Rebase).
NEVER overwrites Wave 31s1 / Wave 30s2 / Wave 29x69 champion outputs; writes to dedicated wave31s2 directories.

Included in Wave 31-Sprint 2:
1. P0 Boot Turbo & Early Probe Cleanup (all Class B safety guards 100% preserved):
   - EldenPinnedRootXnu.inc (libShengUfs.a / ShengUfs.o): default-off elden-pinned-root=1 gate
     skipping 8.74 GiB cold-boot SHA-256 + 69.89 MiB block hash table allocation and runtime
     per-4K software SHA-256 (direct UFS read pass-through when elden-pinned-root=0; opt-in =1 restores full pin).
   - EldenWatchdogPolicy.inc (kern_exec.o): w29x30_diag_thread gated behind ew29x30-diag=1 (default-off).
   - SmpGuard.inc / EldenSdamRecovery.inc (libShengUfs.a / ShengUfs.o): ELDEN_GIC_READ gated behind egic-read=1 (default-off).
   - TransportTrace.py (libEldenBluetooth.a / BootstrapStatus.o + NativeHost.o): ELDEN_BT_PHASE gated behind ebt-trace=1 (default-off).
   - Default boot-args: removes eca (W3CameraProbe remains default-off in code, opt-in via eca=1).
2. Touch Zero-Risk Efficiency (TouchSource.py & SharedBusSource.py untouched):
   - NativeHidInput.cpp (libNativeLegacyDisplay.late.a / NativeHidInput.late.o):
     pre-allocates and reuses a 72 B IOBufferMemoryDescriptor in start() (eliminating per-frame withBytes()
     heap alloc/free), compresses touchNotify() retry backoff from 3x8ms=24ms to 3x2ms=6ms, and binds
     compatibly to _native_touch_set_sink (or weak _elden_touch_set_sink_v2).
   - EldenPenSingleSink (Report ID 3 62->72B) honestly deferred to dedicated Pen wave (requires TouchSource.py
     which is in the touch forbidden zone and libEldenPen.a integration; 72B buffer capacity is pre-staged).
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
WAVE30S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
WAVE31S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
OBJCOPY = LLVM_BIN / "llvm-objcopy"
OBJDUMP = LLVM_BIN / "llvm-objdump"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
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
    append_cdhashes,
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
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    BT_SOURCES_MAP,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    J120AP_PRODUCT_ID,
    align_adt_j120ap_product_id,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x6_bt_off_fix_kbd343 import (
    W29X6_RULES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    ROT_BUNDLE_DIR,
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    WORK as WAVE30S1_WORK,
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave31s2 (BootTurbo+ProbeClean+TouchBuf)"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def replace_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected 1 match, got {cnt}"
    return text.replace(old, new, 1)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: AG-26 full drivers/ guardrails scan (0 findings required)
    # ------------------------------------------------------------------
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    # Load Wave 31s1 link command & audit baseline
    w31s1_lcmd = json.loads((WAVE31S1_WORK / "kernel/link-command.json").read_text())
    w31s1_audit = json.loads((
        EDL_WORK
        / "stage7-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0-20261207"
        / "audit-stage7-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0.json"
    ).read_text())

    ufs_arg = next(s for s in w31s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    bt_arg = next(s for s in w31s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    disp_arg = next(s for s in w31s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text())

    # ------------------------------------------------------------------
    # Step 1: Rebuild ShengUfs.o -> libShengUfs.a
    #         (EldenRoot elden-pinned-root=1 default-off + ELDEN_GIC_READ egic-read=1 default-off)
    # ------------------------------------------------------------------
    for sub in ("drivers/EldenUfsWait", "drivers/EldenUfsQueue", "drivers/EldenUfsIdle", "drivers/EldenSmmu"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import NativeSource as ufs_q
    import IdleSource as ufs_ah8
    import EarlySource as ufs_smmu

    w30s2_ufs_src = WAVE30S2_WORK / "kernel/ufs_src"
    sdam_txt = (w30s2_ufs_src / "EldenSdamRecovery.inc").read_text(encoding="utf-8")
    sdam_txt = replace_once(
        sdam_txt,
        "static void eldenSmpReadGic(unsigned id)\n{\n  uint32_t words[8]={};",
        "static void eldenSmpReadGic(unsigned id)\n{\n  unsigned gicRead=0;\n  if(!PE_parse_boot_argn(\"egic-read\",&gicRead,sizeof(gicRead))||gicRead!=1u)return;\n  uint32_t words[8]={};",
        "EldenSdamRecovery.inc egic-read default-off",
    )
    assert "egic-read" in (WORKTREE / "drivers/EldenCpuActivation/SmpGuard.inc").read_text(encoding="utf-8")

    pinned_bytes = ufs_q.pinned_root()
    assert b"elden-pinned-root" in pinned_bytes and b"fast-pass (elden-pinned-root=0" in pinned_bytes
    assert b"if(!pin->storage)return p&&bytes==4096&&index<pin->blocks;" in pinned_bytes

    ufs_src_dir = OUT / "ufs_src"
    ufs_src_dir.mkdir()
    ufs_files = {
        "NativeUfs.cpp": ufs_smmu.ufs(),
        "RootCommands.h": ufs_q.commands(),
        "EldenUfsCompletion.inc": ufs_q.completion(),
        "RootQueue.h": ufs_q.root_queue(),
        "RootTransportLayout.h": ufs_q.layout(),
        "EldenQueuePrelude.inc": ufs_q.prelude(),
        "EldenPinnedRootXnu.inc": pinned_bytes,
        "EldenUfsPrdtAlgorithm.h": ufs_q.header(),
        "TransferPoll.h": ufs_ah8.transfer(),
        "EldenUfsIdle.inc": ufs_ah8.normal_runtime(),
        "EldenSdamRecovery.inc": sdam_txt.encode("utf-8"),
        "EldenUsbDebugXnu.inc": (w30s2_ufs_src / "EldenUsbDebugXnu.inc").read_bytes(),
        "EldenPowerStartup.inc": (w30s2_ufs_src / "EldenPowerStartup.inc").read_bytes(),
        "Dwc3.h": (w30s2_ufs_src / "Dwc3.h").read_bytes(),
        "Dwc3.c": (w30s2_ufs_src / "Dwc3.c").read_bytes(),
    }
    for fname, fdata in ufs_files.items():
        if fname not in ("EldenSdamRecovery.inc", "EldenPowerStartup.inc"):
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(sdam_txt.encode("utf-8"))
    (ufs_src_dir / "EldenPowerStartup.inc").write_bytes((w30s2_ufs_src / "EldenPowerStartup.inc").read_bytes())

    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    def patch_ufs_nodes(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ufs_files:
                    n["external-contents"] = str(ufs_src_dir / bn)
            if "contents" in n:
                patch_ufs_nodes(n["contents"])
    patch_ufs_nodes(ufs_ov["roots"])
    ufs_ov["fallthrough"] = True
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
    ] + ufs_cmd[ins_ufs:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w31s2", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for m in (
        b"elden-pinned-root",
        b"fast-pass (elden-pinned-root=0",
        b"egic-read",
        b"ELDEN READ va=",
        b"ewrite",
        b"eusb-ring",
        b"ELDEN ACK FRAME_HD",
    ):
        assert m in ufs_raw, f"Missing marker {m!r} in ShengUfs.o"
    new_ufs_sha = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract-w31s2", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar-w31s2", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 1: libShengUfs.a rebuilt (elden-pinned-root=0 fast-pass + egic-read=0, 0 FP/SIMD): {new_ufs_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild kern_exec.o from Git patches/xnu/EldenWatchdogPolicy.inc
    #         (w29x30_diag_thread gated behind ew29x30-diag=1 default-off)
    # ------------------------------------------------------------------
    git_wd = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    assert "ew29x30-diag" in git_wd.read_text(encoding="utf-8")
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    shutil.copy2(git_wd, wd_out)
    if (WAVE30S1_WORK / "kernel/EldenWave30eUiPayload.h").is_file():
        shutil.copy2(WAVE30S1_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE30S1_WORK / "kernel/kern_exec.overlay.json").read_text())
    def patch_ke_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(wd_out)
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    fl_idx = w31s1_lcmd.index("-filelist")
    w31s1_fl_lines = Path(w31s1_lcmd[fl_idx + 1]).read_text().splitlines()
    old_ke_line = next(line for line in w31s1_fl_lines if line.endswith("/kern_exec.o"))
    old_ke_obj = Path(old_ke_line)
    new_ke_obj = OUT / "kern_exec.o"
    ke_cmd = [x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden") for x in xres["584"]["command"]]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(OUT), "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w31s2", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    ke_raw = new_ke_obj.read_bytes()
    for m in (b"ew29x30-diag", b"ELDEN_BT_PREFS_RESET", b"ELDEN_MONOTONIC_CLOCK"):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 2: kern_exec.o rebuilt (ew29x30-diag=0 default-off, 0 FP/SIMD): {new_ke_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3: Rebuild BootstrapStatus.o + NativeHost.o -> libEldenBluetooth.a
    #         (ELDEN_BT_PHASE gated behind ebt-trace=1 default-off)
    # ------------------------------------------------------------------
    bt_driver_dir = WORKTREE / "drivers/EldenBluetooth"
    bt_diag_dir = bt_driver_dir / "diagnostics"
    for p_str in (str(bt_driver_dir), str(bt_diag_dir)):
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import TransportTrace as bt_trace_mod
    import DiscoverySource as bt_disc_src

    bt_inc_dir = OUT / "bt_inc"
    bt_inc_dir.mkdir()
    for fname, srcp in BT_SOURCES_MAP.items():
        assert srcp.is_file(), f"Missing BT source {srcp}"
        shutil.copy2(srcp, bt_inc_dir / fname)

    derived_bs_cpp = OUT / "BootstrapStatus.derived.cpp"
    bs_bytes = bt_trace_mod.source("BootstrapStatus.cpp")
    assert b"ebt-trace" in bs_bytes
    derived_bs_cpp.write_bytes(bs_bytes)

    derived_nh_cpp = OUT / "NativeHost.derived.cpp"
    nh_bytes = bt_disc_src.host()
    assert b"ebt-trace" in nh_bytes
    derived_nh_cpp.write_bytes(nh_bytes)

    bsd_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    bt_rebuilt = {}
    for obj_name, src_path, tag in [
        ("BootstrapStatus.o", derived_bs_cpp, "bt-bootstrap-status-w31s2"),
        ("NativeHost.o", derived_nh_cpp, "bt-native-host-w31s2"),
    ]:
        old_obj = OUT / f"{obj_name}.old"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), obj_name]))
        new_obj = OUT / obj_name
        compile_cxx_cc1(
            BASE_NATIVE, "/NativeUfs.cpp",
            src_path, new_obj,
            [bt_driver_dir, bt_inc_dir], OUT, tag,
            after_includes=bsd_after,
        )
        verify_scalar_no_init(new_obj, OUT, obj_name)
        assert sections(new_obj).get("__DATA/__mod_init_func") == sections(old_obj).get("__DATA/__mod_init_func")
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        assert b"ebt-trace" in new_obj.read_bytes(), f"Missing ebt-trace marker in {obj_name}"
        bt_rebuilt[obj_name] = (new_obj, sha_file(new_obj))

    bth_nm = subprocess.check_output([str(LLVM_NM), "-g", "--defined-only", str(bt_rebuilt["NativeHost.o"][0])], text=True)
    assert "_elden_bt_native_init_result" in bth_nm, "Missing _elden_bt_native_init_result in NativeHost.o"

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w31s2", OUT, cwd=bt_ar_dir)
    for obj_name, (obj_path, _) in bt_rebuilt.items():
        shutil.copy2(obj_path, bt_ar_dir / obj_name)
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w31s2", OUT, cwd=bt_ar_dir)
    print(
        f"[OK] Step 3: libEldenBluetooth.a rebuilt (ebt-trace=0 default-off, 0 FP/SIMD): "
        f"BootstrapStatus={bt_rebuilt['BootstrapStatus.o'][1][:12]} NativeHost={bt_rebuilt['NativeHost.o'][1][:12]}"
    )

    # ------------------------------------------------------------------
    # Step 4: Rebuild NativeHidInput.late.o -> libNativeLegacyDisplay.late.a
    #         (Pre-allocated 72B touchReportBuffer + 3x2ms short retry; TouchSource.py untouched)
    # ------------------------------------------------------------------
    hid_src = WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp"
    hid_txt = hid_src.read_text(encoding="utf-8")
    assert "withCapacity(72,kIODirectionNone)" in hid_txt
    assert "IOSleep(2)" in hid_txt
    assert "native_touch_set_sink" in hid_txt

    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    hid_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeHidInput.cpp"))
    hcmd = list(nres[str(hid_idx)]["command"])
    if "-ivfsoverlay" in hcmd:
        hvi = hcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hcmd[hvi]).read_text())
        hov["fallthrough"] = True
        hov_p = OUT / "NativeHidInput.overlay.json"
        hov_p.write_text(json.dumps(hov))
        hcmd[hvi] = str(hov_p)
    old_hsrc = next(x for x in hcmd if x.endswith("/NativeHidInput.cpp"))
    hcmd[hcmd.index(old_hsrc)] = str(hid_src)
    raw_hid_obj = OUT / "NativeHidInput.o"
    new_hid_obj = OUT / "NativeHidInput.late.o"
    hcmd[hcmd.index("-o") + 1] = str(raw_hid_obj)
    ins_h = hcmd.index("-cc1") + 1
    hcmd = hcmd[:ins_h] + [
        *MACRO_PREFIX_FLAGS,
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + hcmd[ins_h:]
    hid_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not hid_cwd.exists():
        hid_cwd = OUT
    run(hcmd, "hid-native-compile-w31s2", OUT, cwd=hid_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        raw_hid_obj, new_hid_obj,
    ], "hid-native-late-w31s2", OUT)
    verify_scalar_no_init(new_hid_obj, OUT, "NativeHidInput.late.o")
    assert_zero_fp_simd_obj(new_hid_obj, "NativeHidInput.late.o")
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "NativeHidInput.late.o")
    hid_raw = new_hid_obj.read_bytes()
    for marker in (
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_BUTTON_PERSONALITY",
        b"GPIO",
        b"IOProbeScore",
        b"DeviceUsagePairs",
        b"com.apple.iokit.IOHIDFamily",
    ):
        assert marker in hid_raw, f"Missing marker in NativeHidInput.late.o: {marker!r}"
    hid_nm = subprocess.check_output([str(LLVM_NM), str(new_hid_obj)], text=True)
    for sym in (
        "_native_touch_set_sink",
        "_native_buttons_set_sink",
        "__GLOBAL__sub_I_NativeHidInput.cpp",
        "_gIOCatalogue",
        "__ZN11IOCatalogue10addDriversEP7OSArrayb",
    ):
        assert sym in hid_nm, f"Missing symbol {sym} in NativeHidInput.late.o"
    new_hid_sha = sha_file(new_hid_obj)

    disp_ar_dir = OUT / "disp_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract-w31s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    # Anti-regression: preserve Wave 31s1 Async A2D Display + Touch DMA symbols
    dma_nm = subprocess.check_output([str(LLVM_NM), str(disp_ar_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    assert b"ELDEN_DISPLAY_ASYNC_PRESENT" in (disp_ar_dir / "NativeLegacyDisplay.late.o").read_bytes()
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar-w31s2", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 4: libNativeLegacyDisplay.late.a rebuilt (72B touchReportBuffer + 3x2ms retry, 0 FP/SIMD, Touch DMA intact): {new_hid_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    replaced_ke = 0
    new_fl_lines = []
    for line in w31s1_fl_lines:
        if line.endswith("/kern_exec.o"):
            new_fl_lines.append(str(new_ke_obj))
            replaced_ke += 1
        else:
            new_fl_lines.append(line)
    assert replaced_ke == 1, f"Expected 1 kern_exec.o replacement, got {replaced_ke}"
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w31s1_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == ufs_arg:
            lcmd.append(f"-Wl,-force_load,{new_ufs_ar}")
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
        elif s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w31s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE31S1_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, PRELINK_TOOL / "emit_prelink.py",
        "--kernel", OUT / "native.macho",
        "--prelinked", ORIG_KC,
        "--slide=" + str(orig_meta["slide"]),
        "--output", OUT / "kernel.macho",
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w31s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w31s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # Package FAT16 + gzip + AVB (preserving exact ADT / trustcache / gpuaddon; removing `eca` from default boot-args)
    w28w_img = WAVE28W_OUT_WIN / WAVE28W_IMG_NAME
    w28w_raw = w28w_img.read_bytes()
    w28w_ksz = struct.unpack_from("<I", w28w_raw, 8)[0]
    w28w_decomp = gzip.decompress(w28w_raw[4096:4096 + w28w_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28w_fat = Fat(w28w_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    orig_adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    adt_bytes = align_adt_j120ap_product_id(orig_adt_bytes)
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w31s1_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w31s1_audit['adt_sha256']}"

    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    if (ROT_BUNDLE_DIR / "trust.json").is_file():
        rot_trust = json.loads((ROT_BUNDLE_DIR / "trust.json").read_text(encoding="utf-8"))
        rot_cdhash = rot_trust["cdhash"]
        if bytes.fromhex(rot_cdhash) not in trust_bytes:
            trust_bytes = append_cdhashes(trust_bytes, [rot_cdhash])
        assert bytes.fromhex(rot_cdhash) in trust_bytes
        gpuaddon_bytes = replace_bundle_in_ngpuadd2(gpuaddon_bytes, ROT_BUNDLE_DIR)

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
    # Wave 31s2: drop `eca` / `elden-camera` from default boot-args (W3CameraProbe stays default-off)
    trim_w31s2 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w31s2]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    # Also filter after COMPACT_FLAGS in case elden-camera compacted to eca
    kept = [t for t in kept if t.partition("=")[0] != "eca"]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ])
    assert "eca" not in [tok.partition("=")[0] for tok in new_args.split()], "eca leaked into default boot-args!"
    for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1"):
        assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023
    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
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
    compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
    spec = json.loads((PROFILE / "android-header.json").read_text())
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / IMG_NAME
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

    win_img = OUT_WIN / IMG_NAME
    shutil.copyfile(signed, win_img)
    checked = check_image(win_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    out_sha = sha_file(win_img)

    audit = {
        "wave": "wave31s2-boot-turbo-touch",
        "baseline_wave": "wave31s1-disp-gpu-p0 (2c7e14d)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w31s1": adt_sha == w31s1_audit["adt_sha256"],
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "boot_args_eca_removed": True,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w31s1": len(ek_bytes) - int(w31s1_audit["kernel_macho_bytes"]),
        "kernel_macho_delta_vs_55787624": len(ek_bytes) - 55787624,
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_objects": {
            "ShengUfs.o": new_ufs_sha,
            "kern_exec.o": new_ke_sha,
            "BootstrapStatus.o": bt_rebuilt["BootstrapStatus.o"][1],
            "NativeHost.o": bt_rebuilt["NativeHost.o"][1],
            "NativeHidInput.late.o": new_hid_sha,
        },
        "cs_text_fixup_total": 60 + len(W29X6_RULES),
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "merged_patches": [
            "P0 Boot Turbo: EldenPinnedRootXnu.inc gated behind elden-pinned-root=1 (default-off fast-pass; skips 8.74 GiB cold-boot SHA-256 + 69.89 MiB block hash table + runtime per-4K SHA-256)",
            "Probe Cleanup: EldenWatchdogPolicy.inc w29x30_diag_thread gated behind ew29x30-diag=1 (default-off)",
            "Probe Cleanup: SmpGuard.inc / EldenSdamRecovery.inc ELDEN_GIC_READ gated behind egic-read=1 (default-off)",
            "Probe Cleanup: TransportTrace.py ELDEN_BT_PHASE (BootstrapStatus + NativeHost) gated behind ebt-trace=1 (default-off)",
            "Probe Cleanup: removed `eca` from default boot-args (W3CameraProbe remains default-off)",
            "Touch Zero-Risk Efficiency: NativeHidInput.cpp pre-allocates & reuses 72B IOBufferMemoryDescriptor in start(), compresses touchNotify() retry 3x8ms->3x2ms, binds compatibly to _native_touch_set_sink",
            "Deferred cleanly: EldenPenSingleSink (Report ID 3 62->72B) deferred to dedicated Pen wave (requires forbidden TouchSource.py & libEldenPen.a integration)",
        ],
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 31-Sprint 2 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w31s1={len(ek_bytes)-int(w31s1_audit['kernel_macho_bytes']):+d}B) "
        f"boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B"
    )


if __name__ == "__main__":
    import traceback
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        (WORK / "build_error.log").write_text(tb, encoding="utf-8")
        print(tb, file=sys.stderr, flush=True)
        raise
