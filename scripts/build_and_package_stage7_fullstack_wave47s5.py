#!/usr/bin/env python3
"""Wave 47-Sprint 5 Incremental Build on top of Wave 47-Sprint 4 (988e4c2).

Integrates:
  1. BT GENI SE-DMA Default Promotion (elden-bt-dma=1 default, elden-bt-dma=0 0B fuse):
     - drivers/EldenSmmu/W2SharedBridge.inc -> smmu_Native.o -> libEldenPcie.a
     - drivers/EldenBluetooth/UartBackend.cpp -> UartBackend.o -> libEldenBluetooth.a
  2. Real blank/unblank VFP 30Hz hook + Pack #23 DPU Direct Scanout Stride 7680:
     - profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp (notifyBacklightDisplay onDisplayOff/On)
     - profiles/v104-display-cache/sources/EldenDpuDirectScanout.h (Pack #23: 7616..8192 B + MDP stride guard + diag)
     -> NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
  3. Pack #21 Phase L3-0 Read-Only Probe + Phase L3-A LLCC ISLAND1 SCID 12 Safe Unlock (default-OFF, 0 apps-pc):
     - profiles/v91/sources/cpu/{EldenLlccIsland.h,ArmCpu.cpp} -> ArmCpu.o -> libArmCpu.a

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s5.img   (Champion: 597/1023 B, +0 B)
  2. boot-signed-w47s5-vfp30.img          (Explore A: +elden-sensor-backoff=1 elden-dpu-dark-hz=30, 641/1023 B)
  3. boot-signed-w47s5-direct-l3p.img     (Explore B: +elden-dpu-direct=1 elden-l3-probe=1, 633/1023 B)
  4. boot-signed-w47s5-rotring-l3a.img    (Explore C: +elden-dpu-direct=1 elden-dpu-rot-ring=1 sheng-fb-rotate=1 elden-l3-llcc=1, 671/1023 B)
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

WAVE47S4_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s4")
WAVE47S4_OUT = EDL_WORK / "stage7-fullstack-wave47s4"
WAVE47S4_IMG = WAVE47S4_OUT / "boot-signed-fullstack-wave47s4.img"
WAVE47S4_AUDIT = WAVE47S4_OUT / "audit-stage7-fullstack-wave47s4.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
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
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    run_capture_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack,
    compile_cxx_cc1_stack_after,
)
from build_and_package_stage7_fullstack_wave46s3 import (
    MACRO_PREFIX_FLAGS,
)
from build_and_package_stage7_fullstack_wave47s4 import (
    patch_overlay_file,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s5")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s5"


def main() -> None:
    assert WAVE47S4_WORK.is_dir(), f"Missing Wave 47s4 work dir: {WAVE47S4_WORK}"
    assert WAVE47S4_IMG.is_file(), f"Missing Wave 47s4 img: {WAVE47S4_IMG}"
    assert WAVE47S4_AUDIT.is_file(), f"Missing Wave 47s4 audit: {WAVE47S4_AUDIT}"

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

    w47s4_lcmd = json.loads((WAVE47S4_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s4_audit = json.loads(WAVE47S4_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    units_json = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1 (BT SE-DMA Default Promote #1): smmu_Native.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w47s4_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    motion_dir = WORKTREE / "drivers/EldenMotion"
    wifi_dir = WORKTREE / "drivers/EldenWifi"
    cam_dir = WORKTREE / "drivers/EldenCamera"

    gen_smmu = OUT / "gen_smmu"
    gen_smmu.mkdir()
    shutil.copy2(wifi_dir / "DmaArena.h", gen_smmu / "EldenWifiDmaArena.h")

    spec_dn = importlib.util.spec_from_file_location("dma_native_source", smmu_dir / "DmaNativeSource.py")
    mod_dn = importlib.util.module_from_spec(spec_dn)
    spec_dn.loader.exec_module(mod_dn)
    native_cpp = gen_smmu / "Native.cpp"
    native_cpp.write_text("#define ELDEN_SMMU_WITH_CAMERA 1\n" + mod_dn.source().decode("utf-8"), encoding="utf-8")

    smmu_cxx_incs = [
        gen_smmu, smmu_dir, smmu_dir / "upstream", motion_dir, wifi_dir, cam_dir,
        WORKTREE / "package", WORKTREE / "soc/sm8750/include",
    ]
    old_smmu_native = OUT / "smmu_Native.o.old"
    old_smmu_native.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "smmu_Native.o"]))
    new_smmu_native = OUT / "smmu_Native.o"
    smmu_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeHidInput.cpp", native_cpp, new_smmu_native,
        smmu_cxx_incs, [], OUT, "w47s5-smmu_Native.o", env, cwd=disp_cwd,
        allowed_funcs={"elden_wifi_smmu_early_initialize"},
    )
    verify_scalar_no_init(new_smmu_native, OUT, "smmu_Native.o")
    assert_zero_fp_simd_obj(new_smmu_native, "smmu_Native.o")
    check_zero_fp_simd_diff(old_smmu_native, new_smmu_native, "smmu_Native.o")
    rebuilt_objs["smmu_Native.o"] = sha_file(new_smmu_native)
    kstack_warns["smmu_Native.o"] = smmu_warns

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w47s5", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_smmu_native, pcie_ar_dir / "smmu_Native.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w47s5", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (smmu_Native={rebuilt_objs['smmu_Native.o'][:12]}, 0 FP/SIMD, 0 new stack warns)")

    # ------------------------------------------------------------------
    # Step 2 (BT SE-DMA Default Promote #2): UartBackend.o -> libEldenBluetooth.a
    # ------------------------------------------------------------------
    bt_arg = next(s for s in w47s4_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    bt_dir = WORKTREE / "drivers/EldenBluetooth"

    row = units_json["UartBackend"]
    cmd = list(row["command"])
    ov_idx = cmd.index("-ivfsoverlay") + 1
    ov = json.loads(Path(cmd[ov_idx]).read_text())
    ov["fallthrough"] = True
    assert patch_overlay_file(ov["roots"], "UartBackend.cpp", str(bt_dir / "UartBackend.cpp")) >= 1
    patch_overlay_file(ov["roots"], "UartPlatform.h", str(bt_dir / "UartPlatform.h"))
    ov_path = OUT / "UartBackend.overlay.json"
    ov_path.write_text(json.dumps(ov, indent=2) + "\n")
    new_bt_obj = OUT / "UartBackend.o"
    cmd[ov_idx] = str(ov_path)
    cmd[cmd.index("-o") + 1] = str(new_bt_obj)
    ins = cmd.index("-cc1") + 1
    cmd = cmd[:ins] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(bt_dir),
        "-I", str(smmu_dir),
        "-I", str(smmu_dir / "upstream"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + cmd[ins:]
    bt_warns = run_capture_stack(cmd, "bt-uartbackend-compile-w47s5", OUT, cwd=CLEAN_BT_BASE / "units/working/UartBackend", env=env)
    assert not bt_warns, f"UartBackend.o stack warnings: {bt_warns}"
    old_bt_obj = OUT / "UartBackend.old.o"
    old_bt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "UartBackend.o"]))
    assert sections(new_bt_obj).get("__DATA/__mod_init_func", 0) == sections(old_bt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_bt_obj, "UartBackend.o")
    check_zero_fp_simd_diff(old_bt_obj, new_bt_obj, "UartBackend.o")
    rebuilt_objs["UartBackend.o"] = sha_file(new_bt_obj)
    kstack_warns["UartBackend.o"] = bt_warns

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bt_ar)], "bt-extract-w47s5", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_bt_obj, bt_ar_dir / "UartBackend.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bt_ar), *bt_members], "bt-ar-w47s5", OUT, cwd=bt_ar_dir)
    ar_replacements[bt_arg] = new_bt_ar
    print(f"[OK] Step 2: libEldenBluetooth.a rebuilt (UartBackend={rebuilt_objs['UartBackend.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (VFP Blank Hook + Pack #23 DPU Direct Stride 7680): NativeLegacyDisplay.late.o
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s4_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    disp_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", disp_src, raw_disp_obj,
        [
            WORKTREE / "profiles/v91/native-build/extra/c03770f68027",
            WORKTREE / "profiles/v104-display-cache/sources",
            WORKTREE / "drivers/EldenFramebuffer",
            WORKTREE / "profiles/v95-fbwc-pairs/sources",
        ],
        [Path("/root/xnu-tree/iokit")],
        OUT, "display-native-compile-w47s5", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s5", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_raw = new_disp_obj.read_bytes()
    for marker in (b"ELDEN_DPU_DARK_VFP", b"ELDEN_DPU_ROT_RING", b"ELDEN_DPU_DIRECT fallback="):
        assert marker in disp_raw, f"Missing marker {marker!r} in NativeLegacyDisplay.late.o"
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s5", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s5", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 3: NativeLegacyDisplay.late.o rebuilt (VFP blank hook + Pack #23, {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 4 (Pack #21 Phase L3-0 Probe + L3-A LLCC ISLAND1): ArmCpu.o -> libArmCpu.a
    # ------------------------------------------------------------------
    armcpu_arg = next(s for s in w47s4_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    armcpu_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w47s5", env, cwd=disp_cwd,
    )
    assert len(armcpu_warns) == 0, f"Unexpected stack warnings in ArmCpu.o: {armcpu_warns}"
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    armcpu_raw = new_armcpu_obj.read_bytes()
    for marker in (b"ELDEN_L3_PROBE", b"ELDEN_L3_LLCC", b"elden-l3-probe", b"elden-l3-llcc"):
        assert marker in armcpu_raw, f"Missing marker {marker!r} in ArmCpu.o"
    rebuilt_objs["ArmCpu.o"] = sha_file(new_armcpu_obj)
    kstack_warns["ArmCpu.o"] = armcpu_warns

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w47s5", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w47s5", OUT, cwd=armcpu_ar_dir)
    ar_replacements[armcpu_arg] = new_armcpu_ar
    print(f"[OK] Step 4: ArmCpu.o rebuilt (Pack #21 L3-0/L3-A, {rebuilt_objs['ArmCpu.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s4_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s5", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
        "_elden_smmu_bt_dma_diag",
        "_elden_gpu_rotate_present_submit_to_desc",
        "_elden_wifi_runtime_aspm_caps",
        "_elden_wifi_runtime_aspm_root_write",
        "_elden_wifi_runtime_aspm_ep_write",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION: missing symbol {sym} in native.macho!"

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
    run(pre, "prelink-w47s5", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s5", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 6: Reuse Wave 47s4 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w47s4_raw = WAVE47S4_IMG.read_bytes()
    w47s4_ksize = struct.unpack_from("<I", w47s4_raw, 8)[0]
    w47s4_decomp = gzip.decompress(w47s4_raw[4096:4096 + w47s4_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s4_fat = Fat(w47s4_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s4_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s4_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s4_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s4_audit["adt_sha256"]
    assert gpuaddon_sha == w47s4_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w47s4_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 6: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
            "wave47s5",
            "boot-signed-fullstack-wave47s5.img",
            "audit-stage7-fullstack-wave47s5.json",
            "FullStack-Wave47s5 (BT-SE-DMA-Promoted + VFP-Hook + Pack23 + Pack21 DefaultOff)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave47s5-vfp30",
            "boot-signed-w47s5-vfp30.img",
            "audit-w47s5-vfp30.json",
            "FullStack-Wave47s5-ExploreA (SensorBackoff + DPU Dark VFP 30Hz Blank Hook)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-sensor-backoff=1", "elden-dpu-dark-hz=30"],
            641,
        ),
        (
            "wave47s5-direct-l3p",
            "boot-signed-w47s5-direct-l3p.img",
            "audit-w47s5-direct-l3p.json",
            "FullStack-Wave47s5-ExploreB (DPU Direct Stride 7680 + L3-0 Read-Only Probe)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-direct=1", "elden-l3-probe=1"],
            633,
        ),
        (
            "wave47s5-rotring-l3a",
            "boot-signed-w47s5-rotring-l3a.img",
            "audit-w47s5-rotring-l3a.json",
            "FullStack-Wave47s5-ExploreC (Landscape A2D 3-Slot RotRing + L3-A LLCC Unlock)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-direct=1", "elden-dpu-rot-ring=1", "sheng-fb-rotate=1", "elden-l3-llcc=1"],
            671,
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
        dbg_toks = [t for t in tokens if t.startswith("debug=")]
        assert dbg_toks, "Missing debug= boot-arg"
        for dt in dbg_toks:
            dv = int(dt.split("=", 1)[1], 0)
            assert (dv & 0x200) == 0, f"Forbidden 0x200 in {dt}"
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"
        assert boot_args_bytes <= 700, f"{img_name}: boot_args_bytes={boot_args_bytes} > 700"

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
            "baseline_wave": "wave47s4 (988e4c2)",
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
