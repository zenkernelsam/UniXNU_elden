#!/usr/bin/env python3
"""Wave 46-Sprint 4 Incremental Build on top of Wave 46-Sprint 3 (3779d7a).

Integrates Pack #06 + #07 + #08 (all default-off, +0 B boot-args):
  - Pack #06 (Phase DPU-2 Night Shift PCC, elden-dpu-pcc=0):
      profiles/v104-display-cache/sources/{EldenDpuPcc.h,EldenDpuNightShift.h,NativeLegacyDisplay.cpp}
  - Pack #07 (Phase DPU-3 Step 1+2 Scanout, elden-dpu-flip=0):
      profiles/v104-display-cache/sources/{EldenDpuFlip.h,EldenMdpLineWaiter.h,NativeLegacyDisplay.cpp}
  - Pack #08 (BT GENI SE DMA + APPS_SMMU SID 0x423 early bypass, elden-bt-dma=0):
      drivers/EldenSmmu/{BootRoute.h,BootRoute.c,Shared.c,W2SharedBridge.inc}
      drivers/EldenBluetooth/{UartPlatform.h,UartPlatform.c,UartBackend.cpp}

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave46s4.img (default champion, boot-args == 597/1023 B)
  2. boot-signed-w46s4-dpu-pcc-test.img (Explore A: +elden-dpu-pcc=test, 616/1023 B)
  3. boot-signed-w46s4-dpu-flip2.img    (Explore B: +elden-dpu-flip=2, 614/1023 B)
  4. boot-signed-w46s4-bt-dma.img       (Explore C: +elden-bt-dma=1, 612/1023 B)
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

WAVE46S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s3")
WAVE46S3_OUT = EDL_WORK / "stage7-fullstack-wave46s3"
WAVE46S3_IMG = WAVE46S3_OUT / "boot-signed-fullstack-wave46s3.img"
WAVE46S3_AUDIT = WAVE46S3_OUT / "audit-stage7-fullstack-wave46s3.json"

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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28e1_charger_efcc import (
    compile_pmic_unit,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    patch_overlay_file,
    run_capture_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack_after,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s4")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave46s4"


def main() -> None:
    assert WAVE46S3_WORK.is_dir(), f"Missing Wave 46s3 work dir: {WAVE46S3_WORK}"
    assert WAVE46S3_IMG.is_file(), f"Missing Wave 46s3 img: {WAVE46S3_IMG}"
    assert WAVE46S3_AUDIT.is_file(), f"Missing Wave 46s3 audit: {WAVE46S3_AUDIT}"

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

    w46s3_lcmd = json.loads((WAVE46S3_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w46s3_audit = json.loads(WAVE46S3_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1 (Pack #06 DPU-2 PCC + Pack #07 DPU-3 Step 1+2):
    #   NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w46s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    disp_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", disp_src, raw_disp_obj,
        [
            WORKTREE / "profiles/v104-display-cache/sources",
            WORKTREE / "drivers/EldenFramebuffer",
            WORKTREE / "profiles/v95-fbwc-pairs/sources",
        ],
        [Path("/root/xnu-tree/iokit")],
        OUT, "display-native-compile-w46s4", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w46s4", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_raw = new_disp_obj.read_bytes()
    for marker in (b"ELDEN_DPU_SURVEY", b"ELDEN_DPU_PCC", b"ELDEN_DPU_FLIP", b"ELDEN_TEAR_WAIT bypassed"):
        assert marker in disp_raw, f"Missing marker {marker!r} in NativeLegacyDisplay.late.o"
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w46s4", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w46s4", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 1: NativeLegacyDisplay.late.o rebuilt (DPU-1+DPU-2 PCC+DPU-3 Flip, 0 FP/SIMD, 0 stack warns): {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 2 (Pack #08 SMMU SID 0x423 early bypass):
    #   smmu_BootRoute.o + smmu_Shared.o + smmu_Peripheral.o + smmu_SharedNative.o + smmu_Native.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w46s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    motion_dir = WORKTREE / "drivers/EldenMotion"
    wifi_dir = WORKTREE / "drivers/EldenWifi"
    cam_dir = WORKTREE / "drivers/EldenCamera"
    export_hdrs = CLEAN_BT_BASE / "xnu/export_headers"
    if not export_hdrs.is_dir():
        export_hdrs = Path("/root/xnu-tree")

    gen_smmu = OUT / "gen_smmu"
    gen_smmu.mkdir()
    shutil.copy2(wifi_dir / "DmaArena.h", gen_smmu / "EldenWifiDmaArena.h")

    spec_dn = importlib.util.spec_from_file_location("dma_native_source", smmu_dir / "DmaNativeSource.py")
    mod_dn = importlib.util.module_from_spec(spec_dn)
    spec_dn.loader.exec_module(mod_dn)
    native_cpp = gen_smmu / "Native.cpp"
    native_cpp.write_text("#define ELDEN_SMMU_WITH_CAMERA 1\n" + mod_dn.source().decode("utf-8"), encoding="utf-8")

    periph_c = gen_smmu / "Peripheral.c"
    periph_c.write_text("#define ELDEN_SMMU_WITH_CAMERA 1\n" + (smmu_dir / "Peripheral.c").read_text(encoding="utf-8"), encoding="utf-8")

    idx_c = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/ChargePolicy.c"))
    smmu_c_incs = [
        gen_smmu, smmu_dir, smmu_dir / "upstream", motion_dir, wifi_dir, cam_dir,
        WORKTREE / "package", WORKTREE / "soc/sm8750/include",
        export_hdrs / "osfmk", export_hdrs / "bsd", export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    smmu_cxx_incs = [
        gen_smmu, smmu_dir, smmu_dir / "upstream", motion_dir, wifi_dir, cam_dir,
        WORKTREE / "package", WORKTREE / "soc/sm8750/include",
    ]
    ncwd = Path(ncap["jobs"][idx_c]["directory"])
    if not ncwd.exists():
        ncwd = OUT

    smmu_new_objs: dict[str, Path] = {}
    for obj_name, src_path in [
        ("smmu_BootRoute.o", smmu_dir / "BootRoute.c"),
        ("smmu_Shared.o", smmu_dir / "Shared.c"),
        ("smmu_Peripheral.o", periph_c),
    ]:
        old_obj = OUT / (obj_name + ".old")
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), obj_name]))
        new_obj = OUT / obj_name
        compile_pmic_unit(nres, idx_c, src_path, new_obj, smmu_c_incs, OUT, f"w46s4-{obj_name}", ncwd, env)
        warns = check_stack_warnings(OUT / f"w46s4-{obj_name}-compile.log", obj_name, set())
        assert not warns, f"{obj_name} stack warnings: {warns}"
        verify_scalar_no_init(new_obj, OUT, obj_name)
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        smmu_new_objs[obj_name] = new_obj
        rebuilt_objs[obj_name] = sha_file(new_obj)
        kstack_warns[obj_name] = warns

    for obj_name, src_path, incs in [
        ("smmu_SharedNative.o", smmu_dir / "SharedNative.cpp", [smmu_dir, smmu_dir / "upstream"]),
        ("smmu_Native.o", native_cpp, smmu_cxx_incs),
    ]:
        old_obj = OUT / (obj_name + ".old")
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), obj_name]))
        new_obj = OUT / obj_name
        allowed = {"elden_wifi_smmu_early_initialize"} if obj_name == "smmu_Native.o" else set()
        warns = compile_cxx_cc1_stack_after(
            ncap, nres, "/NativeHidInput.cpp", src_path, new_obj,
            incs, [], OUT, f"w46s4-{obj_name}", env, cwd=disp_cwd,
            allowed_funcs=allowed,
        )
        verify_scalar_no_init(new_obj, OUT, obj_name)
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        smmu_new_objs[obj_name] = new_obj
        rebuilt_objs[obj_name] = sha_file(new_obj)
        kstack_warns[obj_name] = warns

    assert b"elden-bt-dma" in smmu_new_objs["smmu_Native.o"].read_bytes(), "Missing elden-bt-dma in smmu_Native.o"
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w46s4", OUT, cwd=pcie_ar_dir)
    for obj_name, new_obj in smmu_new_objs.items():
        shutil.copy2(new_obj, pcie_ar_dir / obj_name)
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w46s4", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 2: libEldenPcie.a rebuilt (5 SMMU objs, SID 0x423 early bypass, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (Pack #08 BT GENI SE DMA):
    #   UartPlatform.o + UartBackend.o -> libEldenBluetooth.a
    # ------------------------------------------------------------------
    bt_arg = next(s for s in w46s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    bt_dir = WORKTREE / "drivers/EldenBluetooth"

    bt_new_objs: dict[str, Path] = {}
    for unit_name, src_name in (("UartPlatform", "UartPlatform.c"), ("UartBackend", "UartBackend.cpp")):
        row = units_json[unit_name]
        cmd = list(row["command"])
        ov_idx = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[ov_idx]).read_text())
        ov["fallthrough"] = True
        assert patch_overlay_file(ov["roots"], src_name, str(bt_dir / src_name)) >= 1, f"Overlay miss for {src_name}"
        patch_overlay_file(ov["roots"], "UartPlatform.h", str(bt_dir / "UartPlatform.h"))
        ov_path = OUT / f"{unit_name}.overlay.json"
        ov_path.write_text(json.dumps(ov, indent=2) + "\n")
        obj_out = OUT / f"{unit_name}.o"
        cmd[ov_idx] = str(ov_path)
        cmd[cmd.index("-o") + 1] = str(obj_out)
        ins = cmd.index("-cc1") + 1
        cmd = cmd[:ins] + [
            *MACRO_PREFIX_FLAGS,
            "-I", str(bt_dir),
            "-I", str(smmu_dir),
            "-I", str(smmu_dir / "upstream"),
            "-target-feature", "-neon", "-target-feature", "-fp-armv8",
            "-fwarn-stack-size=512",
        ] + cmd[ins:]
        warns = run_capture_stack(cmd, f"bt-{unit_name.lower()}-compile-w46s4", OUT, cwd=CLEAN_BT_BASE / f"units/working/{unit_name}", env=env)
        assert not warns, f"{unit_name}.o stack warnings: {warns}"
        old_obj = OUT / f"{unit_name}.old.o"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), f"{unit_name}.o"]))
        assert sections(obj_out).get("__DATA/__mod_init_func", 0) == sections(old_obj).get("__DATA/__mod_init_func", 0)
        assert_zero_fp_simd_obj(obj_out, f"{unit_name}.o")
        check_zero_fp_simd_diff(old_obj, obj_out, f"{unit_name}.o")
        bt_new_objs[f"{unit_name}.o"] = obj_out
        rebuilt_objs[f"{unit_name}.o"] = sha_file(obj_out)
        kstack_warns[f"{unit_name}.o"] = warns

    assert b"se-dma=" in bt_new_objs["UartBackend.o"].read_bytes(), "Missing se-dma= marker in UartBackend.o"
    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bt_ar)], "bt-extract-w46s4", OUT, cwd=bt_ar_dir)
    for name, p in bt_new_objs.items():
        shutil.copy2(p, bt_ar_dir / name)
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bt_ar), *bt_members], "bt-ar-w46s4", OUT, cwd=bt_ar_dir)
    ar_replacements[bt_arg] = new_bt_ar
    print(f"[OK] Step 3: libEldenBluetooth.a rebuilt (UartPlatform={rebuilt_objs['UartPlatform.o'][:12]}, UartBackend={rebuilt_objs['UartBackend.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w46s3_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w46s4", OUT, OUT)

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
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym} in native.macho!"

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
    run(pre, "prelink-w46s4", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w46s4", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 5: Reuse Wave 46s3 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w46s3_raw = WAVE46S3_IMG.read_bytes()
    w46s3_ksize = struct.unpack_from("<I", w46s3_raw, 8)[0]
    w46s3_decomp = gzip.decompress(w46s3_raw[4096:4096 + w46s3_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w46s3_fat = Fat(w46s3_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w46s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w46s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w46s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w46s3_audit["adt_sha256"]
    assert gpuaddon_sha == w46s3_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes
    trustcache_cdhashes = dict(w46s3_audit["trustcache_cdhashes"])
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
            "wave46s4",
            "boot-signed-fullstack-wave46s4.img",
            "audit-stage7-fullstack-wave46s4.json",
            "FullStack-Wave46s4 (DPU2-PCC+DPU3-Flip+BT-DMA-DefaultOff)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave46s4-dpu-pcc-test",
            "boot-signed-w46s4-dpu-pcc-test.img",
            "audit-w46s4-dpu-pcc-test.json",
            "FullStack-Wave46s4-ExploreA (DPU-2 PCC NightShift Test)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-pcc=test"],
            616,
        ),
        (
            "wave46s4-dpu-flip2",
            "boot-signed-w46s4-dpu-flip2.img",
            "audit-w46s4-dpu-flip2.json",
            "FullStack-Wave46s4-ExploreB (DPU-3 Step1+2 Scanout Flip)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-flip=2"],
            614,
        ),
        (
            "wave46s4-bt-dma",
            "boot-signed-w46s4-bt-dma.img",
            "audit-w46s4-bt-dma.json",
            "FullStack-Wave46s4-ExploreC (BT GENI SE DMA + SID 0x423)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-bt-dma=1"],
            612,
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
        assert boot_args_bytes <= 650, f"{img_name}: boot_args_bytes={boot_args_bytes} > 650"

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
            "baseline_wave": "wave46s3 (3779d7a)",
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
