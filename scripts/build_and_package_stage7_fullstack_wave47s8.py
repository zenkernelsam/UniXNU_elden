#!/usr/bin/env python3
"""Wave 47-Sprint 8 Incremental Build on top of Wave 47-Sprint 7 (1a0801e, 31st wave).

Integrates 3 upgrades (all Champion boot-args == 597/1023 B (+0 B), 0 forbidden files):
  1. VFP 30Hz (`kDarkHzDefault=30u`) + Sensor/Thermal Screen-Off Backoff (`kEldenSensorBackoffDefault=1u`,
     `kEldenThermalBackoffDefault=1u`) promoted default-ON (out-of-box ~ -264 mA; retaining `=0` 0-B fuses).
  2. Pack #31: Landscape A2D 3-slot rot-ring dual geometry gate + strict 0 MiB portrait lazy alloc +
     `notifyBacklightDisplay(false)` splash revert hardening + `kEldenDpuRotRingDefault=1u` default-ON.
  3. Pack #30: `EldenDpuPanelSleep.h` Phase L2b Stage 1/2 C-PHY panel sleep & stop-scanout
     (strictly default-OFF `elden-dpu-panel-off=0`, +0 B boot-args).
  -> Rebuilds NativeLegacyDisplay.late.o + mot_SensorPageNativeHid.o + ProtectionRuntime.o.

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s8.img (Champion: 597/1023 B, +0 B)
  2. boot-signed-w47s8-l2b1.img         (Explore A: +elden-dpu-panel-off=1, 619/1023 B)
  3. boot-signed-w47s8-l2b2.img         (Explore B: +elden-dpu-panel-off=2, 619/1023 B)
  4. boot-signed-w47s8-land30.img       (Explore C: +sheng-fb-rotate=1, 615/1023 B)
"""
from __future__ import annotations

import gzip
import hashlib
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

WAVE47S7_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s7")
WAVE47S7_OUT = EDL_WORK / "stage7-fullstack-wave47s7"
WAVE47S7_IMG = WAVE47S7_OUT / "boot-signed-fullstack-wave47s7.img"
WAVE47S7_AUDIT = WAVE47S7_OUT / "audit-stage7-fullstack-wave47s7.json"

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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    STAGE7_8G_WORK,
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
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack,
    compile_cxx_cc1_stack_after,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s8")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s8"


def ensure_panel_sleep_header() -> None:
    dst = WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h"
    if dst.is_file() and dst.stat().st_size > 20000:
        return
    patch = AG_WORK / "wave47-patches/30-w47-l2b-stage1-dcs-stop-scanout/01-w47-l2b-stage1-dcs-stop-scanout.patch"
    lines = patch.read_text(encoding="utf-8").splitlines()
    out = []
    on = False
    for line in lines:
        if line.startswith("+++ b/profiles/v104-display-cache/sources/EldenDpuPanelSleep.h"):
            on = True
            continue
        if on:
            if line.startswith("diff --git "):
                break
            if line.startswith("@@ "):
                continue
            assert line.startswith("+"), f"Unexpected patch line: {line[:40]}"
            out.append(line[1:])
    assert len(out) == 1075, f"Expected 1075 lines in EldenDpuPanelSleep.h, got {len(out)}"
    dst.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"[OK] Extracted EldenDpuPanelSleep.h ({len(out)} lines)")


def main() -> None:
    ensure_panel_sleep_header()
    assert WAVE47S7_WORK.is_dir(), f"Missing Wave 47s7 work dir: {WAVE47S7_WORK}"
    assert WAVE47S7_IMG.is_file(), f"Missing Wave 47s7 img: {WAVE47S7_IMG}"
    assert WAVE47S7_AUDIT.is_file(), f"Missing Wave 47s7 audit: {WAVE47S7_AUDIT}"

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

    w47s7_lcmd = json.loads((WAVE47S7_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s7_audit = json.loads(WAVE47S7_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1a: NativeLegacyDisplay.late.o (VFP=30 + Pack #31 RotRing=1 lazy + Pack #30 L2b PanelSleep)
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s7_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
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
        OUT, "display-native-compile-w47s8", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s8", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_raw = new_disp_obj.read_bytes()
    for marker in (
        b"ELDEN_DPU_DIRECT start=PASS mode=%u default=%u bank=2 slots=%u eager=%u",
        b"ELDEN_DPU_ROT_RING config enabled=%u default=%u lazy=1 alloc_mib=0 turn=%u",
        b"ELDEN_DPU_ROT_RING init ok lazy=1 slots=%u",
        b"ELDEN_L2B_PANEL off=1 mode=1 dcs=28_10 scanout=keep",
        b"ELDEN_L2B_PANEL off=1 mode=2 dcs=28_10 scanout=stopped",
        b"ELDEN_L2B_PANEL on=1 mode=2 dcs=11_29 platch=1",
        b"elden-dpu-panel-off",
    ):
        assert marker in disp_raw, f"Missing marker {marker!r} in NativeLegacyDisplay.late.o"
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s8", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s8", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 1a: NativeLegacyDisplay.late.o rebuilt ({rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 1b: mot_SensorPageNativeHid.o (kEldenSensorBackoffDefault=1u)
    # ------------------------------------------------------------------
    mot_arg = next(s for s in w47s7_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a"))
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    motion_dir = WORKTREE / "drivers/EldenMotion"
    snh_src = motion_dir / "SensorPageNativeHid.cpp"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    snh_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeHidInput.cpp", snh_src, raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w47s8", env, cwd=disp_cwd,
    )
    assert len(snh_warns) == 0, f"Unexpected stack warnings in mot_SensorPageNativeHid.o: {snh_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        str(raw_snh_obj), str(new_snh_obj),
    ], "mot-SensorPageNativeHid-late-w47s8", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    assert b"elden-sensor-backoff" in new_snh_obj.read_bytes()
    rebuilt_objs["mot_SensorPageNativeHid.o"] = sha_file(new_snh_obj)
    kstack_warns["mot_SensorPageNativeHid.o"] = snh_warns

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_mot_ar)], "mot-extract-w47s8", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_mot_ar), *mot_members], "mot-ar-w47s8", OUT, cwd=mot_ar_dir)
    ar_replacements[mot_arg] = new_mot_ar
    print(f"[OK] Step 1b: mot_SensorPageNativeHid.o rebuilt ({rebuilt_objs['mot_SensorPageNativeHid.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 1c: ProtectionRuntime.o (kEldenThermalBackoffDefault=1u)
    # ------------------------------------------------------------------
    pmic_arg = next(s for s in w47s7_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a"))
    old_pmic_ar = Path(pmic_arg.split(",", 2)[2])
    prot_src = WORKTREE / "drivers/EldenUsbThermal/ProtectionRuntime.cpp"
    old_prot_obj = OUT / "ProtectionRuntime.old.o"
    old_prot_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "ProtectionRuntime.o"]))
    new_prot_obj = OUT / "ProtectionRuntime.o"
    prot_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ProtectionRuntime.cpp", prot_src, new_prot_obj,
        [WORKTREE / "drivers/EldenUsbThermal", WORKTREE / "drivers/EldenPmicClient"],
        OUT, "usb-thermal-prot-compile-w47s8", env, cwd=disp_cwd,
    )
    assert len(prot_warns) == 0, f"Unexpected stack warnings in ProtectionRuntime.o: {prot_warns}"
    assert sections(new_prot_obj).get("__DATA/__mod_init_func", 0) == sections(old_prot_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_prot_obj, "ProtectionRuntime.o")
    check_zero_fp_simd_diff(old_prot_obj, new_prot_obj, "ProtectionRuntime.o")
    assert b"elden-sensor-backoff" in new_prot_obj.read_bytes()
    rebuilt_objs["ProtectionRuntime.o"] = sha_file(new_prot_obj)
    kstack_warns["ProtectionRuntime.o"] = prot_warns

    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pmic_ar)], "pmic-extract-w47s8", OUT, cwd=pmic_ar_dir)
    shutil.copy2(new_prot_obj, pmic_ar_dir / "ProtectionRuntime.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pmic_ar), *pmic_members], "pmic-ar-w47s8", OUT, cwd=pmic_ar_dir)
    ar_replacements[pmic_arg] = new_pmic_ar
    print(f"[OK] Step 1c: ProtectionRuntime.o rebuilt ({rebuilt_objs['ProtectionRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s7_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s8", OUT, OUT)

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
    ek_nm_all = subprocess.check_output([str(LLVM_NM), str(OUT / "native.macho")], text=True)
    for sym in ("set_matrix", "set_color_remap_mode", "setBrightnessCorrection"):
        assert sym in ek_nm_all, f"ANTI-REGRESSION: missing Night Shift ABI symbol {sym} in native.macho!"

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
    run(pre, "prelink-w47s8", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s8", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse Wave 47s7 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w47s7_raw = WAVE47S7_IMG.read_bytes()
    w47s7_ksize = struct.unpack_from("<I", w47s7_raw, 8)[0]
    w47s7_decomp = gzip.decompress(w47s7_raw[4096:4096 + w47s7_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s7_fat = Fat(w47s7_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s7_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s7_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s7_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s7_audit["adt_sha256"]
    assert gpuaddon_sha == w47s7_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w47s7_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 3: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
            "wave47s8",
            "boot-signed-fullstack-wave47s8.img",
            "audit-stage7-fullstack-wave47s8.json",
            "FullStack-Wave47s8 (VFP30+Backoff+RotRingLazy Promoted ~-264mA + L2b-DefaultOff, 32nd Streak)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave47s8-l2b1",
            "boot-signed-w47s8-l2b1.img",
            "audit-w47s8-l2b1.json",
            "FullStack-Wave47s8-ExploreA (Phase L2b Stage 1 DCS-Only 0x28/0x10 <-> 0x11/0x29)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-panel-off=1"],
            619,
        ),
        (
            "wave47s8-l2b2",
            "boot-signed-w47s8-l2b2.img",
            "audit-w47s8-l2b2.json",
            "FullStack-Wave47s8-ExploreB (Phase L2b Stage 2 Stop-Scanout + pixelLatch Break -200mA)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-panel-off=2"],
            619,
        ),
        (
            "wave47s8-land30",
            "boot-signed-w47s8-land30.img",
            "audit-w47s8-land30.json",
            "FullStack-Wave47s8-ExploreC (Landscape Default-ON RotRing 3-Slot + VFP 30Hz)",
            ["elden-dt2w=1", "elden-touch-fast=1", "sheng-fb-rotate=1"],
            615,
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
        assert not any(t.startswith("elden-l3-llcc") for t in tokens), f"FORBIDDEN elden-l3-llcc in {img_name}"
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
            "baseline_wave": "wave47s7 (1a0801e)",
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
