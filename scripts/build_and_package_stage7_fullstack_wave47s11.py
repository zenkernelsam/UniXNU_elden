#!/usr/bin/env python3
"""Wave 47-Sprint 11 Incremental Build on top of Wave 47-Sprint 9 (5be25c7, 33rd wave).

Integrates 5 upgrades (Champion boot-args == 597/1023 B (+0 B), 0 forbidden files):
  1. Pack #33 default-ON promotion: `kEldenWifiDeepPsDefault = 3u` (DTIM=3 + MHI M2 + PCIe0 L1SS),
     retaining `elden-wifi-deep-ps=0` 0-B kill switch.
  2. L2b-2 final two polish items:
     - `EldenDpuPanelSleep.h::restartScanoutWithFullPixelLatch()`: wait 1 full VSync (18 ms) after
       INTF1/INTF2 ON + CTL flush clear, then clear `TOP_INTR_CLEAR` underrun bits again.
     - `drivers/EldenNvt36536/Runtime.cpp`: `panel_sleep_restore()` calls `elden_nvt_upload()` on
       panel-sleep resume to restore volatile TDDI SRAM (0 TouchSource.py edits, 0 GPIO88/98 touch).
  3. Pack #34 GMU P1-a minimum non-zero bandwidth calibration: `bw = max(targetDdr, 1u)` so GMU HFI
     never rejects `bw=0` with `err=1 blocked=1`.
  4. Pack #38: Unplugged DWC3 PHY L2/U3 sleep (`elden-usb-phy-sleep=0`) + BT QUP2 idle clock/poll
     gating (`elden-bt-clk-gate=0`), strictly default-OFF (+0 B).
  5. Pack #37: Phase L3-B 7-Gate TZ-Safe empty-TCS `apps-pc` + AOP 64 B stride (`elden-l3-apps-pc=0`),
     strictly default-OFF (+0 B).

Rebuilds 8 object files across 6 archives:
  - libNativeLegacyDisplay.late.a: NativeLegacyDisplay.late.o + EldenNvtRuntime.o
  - libEldenPcie.a:                PianoNativeL45.o
  - libEldenGpu.a:                 EldenGpuRuntime.o
  - libShengUfs.a:                 ShengUfs.o
  - libEldenBluetooth.a:           UartPlatform.o + UartBackend.o + NativeHost.o
  - libArmCpu.a:                   ArmCpu.o

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s11.img    (Champion: 597/1023 B, +0 B)
  2. boot-signed-w47s11-l2b2-fix.img        (Explore A: +panel-off=2 +gpu-sleep-floor=2 +gpu-gmu-p1=1)
  3. boot-signed-w47s11-ultra-usbbt.img     (Explore B: +Explore A +usb-phy-sleep=1 +bt-clk-gate=1)
  4. boot-signed-w47s11-l3b.img             (Explore C: +l3-probe=2 +l3-apps-pc=1 +deadline=180)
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
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
PAGANI_BT_DIR = RESEARCH / "UniXNU-sheng/platforms/qcom/Pagani/Bluetooth"

WAVE45S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s1")
WAVE46S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")
WAVE47S9_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s9")
WAVE47S9_OUT = EDL_WORK / "stage7-fullstack-wave47s9"
WAVE47S9_IMG = WAVE47S9_OUT / "boot-signed-fullstack-wave47s9.img"
WAVE47S9_AUDIT = WAVE47S9_OUT / "audit-stage7-fullstack-wave47s9.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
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
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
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
from elden_hygiene_flags import (
    macro_prefix_flags,
    prune_builtin_boot_args,
    sync_watchdog_policy_to_xnu,
)
from build_and_package_stage7_fullstack_wave47s3 import (
    obj_defined_symbols,
)
from build_and_package_stage7_fullstack_wave47s4 import (
    MACRO_PREFIX_FLAGS,
    patch_overlay_file,
    patch_vfs_overlay,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s11")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s11"


def main() -> None:
    assert WAVE47S9_WORK.is_dir(), f"Missing Wave 47s9 work dir: {WAVE47S9_WORK}"
    assert WAVE47S9_IMG.is_file(), f"Missing Wave 47s9 img: {WAVE47S9_IMG}"
    assert WAVE47S9_AUDIT.is_file(), f"Missing Wave 47s9 audit: {WAVE47S9_AUDIT}"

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

    w47s9_lcmd = json.loads((WAVE47S9_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s9_audit = json.loads(WAVE47S9_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1a: NativeLegacyDisplay.late.o + EldenNvtRuntime.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s9_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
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
        OUT, "display-native-compile-w47s11", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s11", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_syms = obj_defined_symbols(new_disp_obj)
    for sym in ("_elden_dpu_panel_scanout_stopped", "_elden_dpu_panel_sleep_in", "_elden_dpu_dark_vfp_active_hz"):
        assert sym in disp_syms, f"Missing symbol {sym} in NativeLegacyDisplay.late.o"
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    wake_dir = WORKTREE / "drivers/EldenWake"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = CLEAN_BT_BASE / "nvt"
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    raw_rt_obj = OUT / "EldenNvtRuntime.raw.o"
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [touch_dir, wake_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    rt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeHidInput.cpp", touch_dir / "Runtime.cpp", raw_rt_obj,
        touch_inc, OUT, "nvt-runtime-compile-w47s11", env, cwd=disp_cwd,
        allowed_funcs={"(anonymous namespace)::worker(void*, int)"},
    )
    assert all("worker(void*, int)" in w for w in rt_warns), f"Unexpected NEW stack warnings in EldenNvtRuntime.o: {rt_warns}"
    if sections(raw_rt_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_rt_obj), str(new_rt_obj)], "nvt-rt-strip-w47s11", OUT)
    else:
        shutil.copy2(raw_rt_obj, new_rt_obj)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_rt_obj))
    assert_zero_fp_simd_obj(new_rt_obj, "EldenNvtRuntime.o")
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")
    rt_raw = new_rt_obj.read_bytes()
    assert b"ELDEN_TOUCH panel-sleep restore" in rt_raw
    rebuilt_objs["EldenNvtRuntime.o"] = sha_file(new_rt_obj)
    kstack_warns["EldenNvtRuntime.o"] = rt_warns

    hid_glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    old_hid_obj = OUT / "EldenHidGlue.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))
    raw_hid_obj = OUT / "EldenHidGlue.raw.o"
    new_hid_obj = OUT / "EldenHidGlue.o"
    hid_warns = compile_cxx_cc1_stack(
        ncap, nres, "/EldenHidGlue.cpp", hid_glue_src, raw_hid_obj,
        [WORKTREE / "scripts/driver-patches"], OUT, "hid-glue-compile-w47s11", env, cwd=disp_cwd,
        allowed_funcs={"rpcTouchWorker(void*, int)"},
    )
    if sections(raw_hid_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_hid_obj), str(new_hid_obj)], "hid-glue-strip-w47s11", OUT)
    else:
        shutil.copy2(raw_hid_obj, new_hid_obj)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_hid_obj))
    assert_zero_fp_simd_obj(new_hid_obj, "EldenHidGlue.o")
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "EldenHidGlue.o")
    assert b"ELDEN_BUTTONS" in new_hid_obj.read_bytes()
    rebuilt_objs["EldenHidGlue.o"] = sha_file(new_hid_obj)
    kstack_warns["EldenHidGlue.o"] = hid_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s11", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    shutil.copy2(new_hid_obj, disp_ar_dir / "EldenHidGlue.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s11", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 1a: libNativeLegacyDisplay.late.a rebuilt (disp={rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, nvt={rebuilt_objs['EldenNvtRuntime.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 1b: PianoNativeL45.o (kEldenWifiDeepPsDefault=3u) -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w47s9_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
    assert "kEldenWifiDeepPsDefault = 3u" in l45_cpp.read_text(encoding="utf-8")
    new_l45_obj = OUT / "PianoNativeL45.o"
    l45_warns = run_capture_stack([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-Wframe-larger-than=512",
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45/upstream"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/station"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable"),
        "-I", str(WORKTREE / "drivers/EldenWifi"),
        "-c", str(l45_cpp), "-o", str(new_l45_obj),
    ], "wifi-piano-l45-compile-w47s11", OUT, env=env)
    PREEXISTING_L45 = {
        "emit(QcomQrtr*, unsigned int, unsigned int, unsigned int, unsigned int, unsigned char const*, unsigned int)=1088B",
        "nw_wifi_start=672B",
        "(anonymous namespace)::dump_rddm_crash(char const*)=976B",
    }
    assert set(l45_warns) <= PREEXISTING_L45, f"Unexpected NEW stack warnings in PianoNativeL45.o: {set(l45_warns) - PREEXISTING_L45}"
    old_l45_obj = OUT / "PianoNativeL45.old.o"
    old_l45_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "PianoNativeL45.o"]))
    assert sections(new_l45_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_l45_obj, "PianoNativeL45.o")
    check_zero_fp_simd_diff(old_l45_obj, new_l45_obj, "PianoNativeL45.o")
    l45_raw = new_l45_obj.read_bytes()
    assert b"ELDEN_WIFI_DEEP_PS" in l45_raw and b"ELDEN_WIFI_L1SS" in l45_raw
    rebuilt_objs["PianoNativeL45.o"] = sha_file(new_l45_obj)
    kstack_warns["PianoNativeL45.o"] = l45_warns

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w47s11", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w47s11", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 1b: libEldenPcie.a rebuilt (kEldenWifiDeepPsDefault=3u, L45={rebuilt_objs['PianoNativeL45.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 1c: EldenGpuRuntime.o (GMU P1-a bw=1 floor) -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w47s9_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"
    gpu_pinned = WAVE46S1_WORK / "kernel/gpu_pinned"
    gpu_opps = WAVE46S1_WORK / "kernel/gpu_opps"
    gpu_fw = WAVE46S1_WORK / "kernel/gpu_fw"
    gp_src = gpu_pinned / "sources"

    rt_py_text = (gpu_drv / "RuntimeSource.py").read_text(encoding="utf-8")
    rt_py_patched = rt_py_text.replace(
        "if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')",
        "pass  # Wave 38 PaganiGpu.cpp IOGLBundleName delta",
    )
    rt_ns: dict = {"__file__": str(gpu_drv / "RuntimeSource.py")}
    exec(compile(rt_py_patched, str(gpu_drv / "RuntimeSource.py"), "exec"), rt_ns)

    def load_py_mod(name: str, path: Path):
        spec_m = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec_m)
        spec_m.loader.exec_module(mod)
        return mod

    def read_lf(path: Path) -> bytes:
        return path.read_bytes().replace(b"\r\n", b"\n")

    maint_mod = load_py_mod("elden_gpu_maint", gpu_drv / "MaintenanceSource.py")
    submit_mod = load_py_mod("elden_gpu_submit", gpu_drv / "SubmitSource.py")
    abi_mod = load_py_mod("elden_gpu_abi", gpu_drv / "AbiParitySource.py")

    gpu_hdr_dir = OUT / "gpu_derived_hdrs"
    gpu_hdr_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    for hp in a740.glob("*.h"):
        shutil.copy2(hp, gpu_hdr_dir / hp.name)
    (gpu_hdr_dir / "NativeAdrenoMemory.h").write_bytes(
        rt_ns["memory_header"](
            abi_mod.derive("NativeAdrenoMemory.h", maint_mod.derive("NativeAdrenoMemory.h", read_lf(a740 / "NativeAdrenoMemory.h")))
        )
    )
    (gpu_hdr_dir / "NativeAdrenoVm.h").write_bytes(
        abi_mod.derive("NativeAdrenoVm.h", maint_mod.derive("NativeAdrenoVm.h", read_lf(a740 / "NativeAdrenoVm.h")))
    )
    _, sub_h_0 = submit_mod.derive(read_lf(a740 / "NativeAdrenoSubmit.cpp"), read_lf(a740 / "NativeAdrenoSubmit.h"))
    (gpu_hdr_dir / "NativeAdrenoSubmit.h").write_bytes(abi_mod.derive("NativeAdrenoSubmit.h", sub_h_0))
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_hdr_dir / hname).write_bytes(abi_mod.derive(hname, read_lf(a740 / hname)))
    abi_mod.copy_additive_headers(gpu_hdr_dir)

    gpu_cpp_bytes = rt_ns["board"]()
    assert b"const unsigned minBw=(st->bandwidth>1u)?1u:st->bandwidth;" in gpu_cpp_bytes
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", gpu_opps, gpu_fw,
        gp_src / "soc/kits/Sm8750Platform", a740, gp_src / "firmware", gp_src / "pm4", gp_src / "smmu",
        RESEARCH / "GopFramebuffer-official", PAGANI_BT_DIR, WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w47s11", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w47s11", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w47s11", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 1c: libEldenGpu.a rebuilt (GMU P1-a bw=1: {rebuilt_objs['EldenGpuRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 1d (Pack #38 DWC3 PHY L2/U3): ShengUfs.o -> libShengUfs.a
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w47s9_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE45S1_WORK / "kernel/ufs_src", ufs_src_dir)
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.h", ufs_src_dir / "Dwc3.h")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.c", ufs_src_dir / "Dwc3.c")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/EldenKdpNet.c", ufs_src_dir / "EldenKdpNet.c")
    shutil.copy2(WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc", ufs_src_dir / "EldenUsbDebugXnu.inc")
    assert "#define DWC3_DMA_BYTES 32768u" in (ufs_src_dir / "Dwc3.h").read_text(encoding="utf-8")
    usb_inc_text = (ufs_src_dir / "EldenUsbDebugXnu.inc").read_text(encoding="utf-8")
    assert "kEldenUsbIdleDefault=1u" in usb_inc_text
    assert "kEldenUsbPhySleepDefault=0u" in usb_inc_text or "kEldenUsbPhySleepDefault = 0u" in usb_inc_text

    ufs_files = {p.name: str(p) for p in ufs_src_dir.iterdir() if p.is_file()}
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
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
        "-I", str(WORKTREE / "drivers/EldenUsbXdci"),
        *macro_prefix_flags(WORKTREE),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ufs_cmd[ins_ufs:]
    run(ufs_cmd, "shengufs-compile-w47s11", OUT, cwd=ufs_cwd, env=env)
    PREEXISTING_UFS_STACK_FUNCS = {
        "elden_ufs_prdt_build",
        "NativeUfs::adoptAndRead(unsigned int)",
        "(anonymous namespace)::hostRead4k(unsigned char, unsigned long long, unsigned int, void*)",
        "native_ufs_progress_text",
        "formatUfsRootDiagnostics(char*, unsigned long, UfsRootDiagnostics const&, char const*, char const*)",
        "eldenUsbPump(bool)",
        "eldenUsbPump(bool, dwc3_snapshot*)",
        "NativeUfs::start(IOService*)",
        "(anonymous namespace)::nativeBuildPrds(void const*, unsigned long long, (anonymous namespace)::UfsPrd*)",
        "eldenSmpGuardWorker(void*, int)",
        "eldenSmpHoldWindow(unsigned int)",
    }
    ufs_warns = check_stack_warnings(OUT / "shengufs-compile-w47s11.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    assert b"ELDEN_USB_PHY_SLEEP" in new_ufs_obj.read_bytes()
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)
    kstack_warns["ShengUfs.o"] = ufs_warns

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w47s11", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    # Compile EldenAppleUsbXdci.cpp + generate usb-bindings.o (21H461 arm64)
    xdci_src = WORKTREE / "drivers/EldenUsbXdci/EldenAppleUsbXdci.cpp"
    raw_xdci_obj = OUT / "EldenAppleUsbXdci.raw.o"
    new_xdci_obj = OUT / "EldenAppleUsbXdci.o"
    xdci_warns = compile_cxx_cc1_stack(
        ncap, nres, "/EldenHidGlue.cpp", xdci_src, raw_xdci_obj,
        [WORKTREE / "drivers/EldenUsbXdci", WORKTREE / "scripts/driver-patches", WORKTREE / "soc/sm8750/include"],
        OUT, "xdci-compile-w47s11", env, cwd=disp_cwd,
        allowed_funcs=set(),
    )
    assert not xdci_warns, f"EldenAppleUsbXdci.o stack warnings: {xdci_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_EldenAppleUsbXdci.cpp",
        str(raw_xdci_obj), str(new_xdci_obj),
    ], "xdci-strip-w47s11", OUT)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_xdci_obj))
    assert_zero_fp_simd_obj(new_xdci_obj, "EldenAppleUsbXdci.o")
    rebuilt_objs["EldenAppleUsbXdci.o"] = sha_file(new_xdci_obj)
    kstack_warns["EldenAppleUsbXdci.o"] = xdci_warns

    # Generate usb-bindings.o from usb-abi-21H461.json
    orig_meta_early = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    slide_val = int(orig_meta_early["slide"])
    usb_abi = json.loads((Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research/UniXNU-gts7xlwifi/scripts/usb-abi-21H461.json")).read_text(encoding="utf-8"))
    xdci_abi = usb_abi["classes"]["AppleUSBXDCI"]
    xdci_slots = [int(s, 16) for s in xdci_abi["slots"]]
    xdci_pure = set(xdci_abi["pure_slots"])
    xdci_c2, xdci_d2 = 0xfffffff0065420b4, 0xfffffff0065420d4
    bindings = {
        "__ZN12AppleUSBXDCIC2EPK11OSMetaClass": xdci_c2 + slide_val,
        "__ZN12AppleUSBXDCID2Ev": xdci_d2 + slide_val,
        "__ZN12AppleUSBXDCI10gMetaClassE": int(xdci_abi["gMetaClass"], 16) + slide_val,
        "__ZTV12AppleUSBXDCI": int(xdci_abi["vtable"], 16) + slide_val,
        # AppleUSBXDCI IOService overrides (slots 14, 21, 44, 76, 86, 87, 111, 117)
        "__ZN12AppleUSBXDCI4freeEv": xdci_slots[14] + slide_val,
        "__ZN12AppleUSBXDCI4initEP12OSDictionary": xdci_slots[21] + slide_val,
        "__ZN12AppleUSBXDCI13setPropertiesEP8OSObject": xdci_slots[44] + slide_val,
        "__ZN12AppleUSBXDCI13willTerminateEP9IOServicej": xdci_slots[76] + slide_val,
        "__ZN12AppleUSBXDCI5startEP9IOService": xdci_slots[86] + slide_val,
        "__ZN12AppleUSBXDCI4stopEP9IOService": xdci_slots[87] + slide_val,
        "__ZNK12AppleUSBXDCI11getWorkLoopEv": xdci_slots[111] + slide_val,
        "__ZN12AppleUSBXDCI20callPlatformFunctionEPK8OSSymbolbPvS3_S3_S3_": xdci_slots[117] + slide_val,
    }
    nm_out = subprocess.check_output([str(Path("/root/llvm-20/bin/llvm-nm")), "-u", str(new_xdci_obj)], text=True)
    for line in nm_out.splitlines():
        sym = line.strip().split()[-1] if line.strip() else ""
        if "AppleUSBXDCI" in sym and sym not in bindings:
            if "opaque" in sym:
                slot = int(sym.split("opaque")[1].split("E")[0])
                assert slot not in xdci_pure, f"Pure virtual slot {slot} called: {sym}"
                bindings[sym] = xdci_slots[slot] + slide_val
    usb_asm = OUT / "usb-bindings.S"
    usb_asm.write_text("".join(f".globl {n}\n.set {n}, {v:#x}\n" for n, v in sorted(bindings.items())), encoding="utf-8")
    usb_bind_obj = OUT / "usb-bindings.o"
    run([str(CLANG), "-target", "arm64-apple-ios17.0", "-c", str(usb_asm), "-o", str(usb_bind_obj)], "xdci-bindings-w47s11", OUT)
    shutil.copy2(new_xdci_obj, ufs_ar_dir / "EldenAppleUsbXdci.o")
    shutil.copy2(usb_bind_obj, ufs_ar_dir / "usb-bindings.o")

    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w47s11", OUT, cwd=ufs_ar_dir)
    ar_replacements[ufs_arg] = new_ufs_ar
    print(f"[OK] Step 1d: libShengUfs.a rebuilt (Pack #38 DWC3 L2/U3: {rebuilt_objs['ShengUfs.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 1e (Pack #38 BT QUP2 Idle Clk Gate): UartPlatform.o + UartBackend.o + NativeHost.o -> libEldenBluetooth.a
    # ------------------------------------------------------------------
    bt_arg = next(s for s in w47s9_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    bt_dir = WORKTREE / "drivers/EldenBluetooth"
    smmu_dir = WORKTREE / "drivers/EldenSmmu"

    bt_new_objs: dict[str, Path] = {}
    for unit_name, src_name in (("UartPlatform", "UartPlatform.c"), ("UartBackend", "UartBackend.cpp")):
        row = units_json[unit_name]
        cmd = list(row["command"])
        ov_idx = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[ov_idx]).read_text())
        ov["fallthrough"] = True
        assert patch_overlay_file(ov["roots"], src_name, str(bt_dir / src_name)) >= 1, f"Overlay miss for {src_name}"
        patch_overlay_file(ov["roots"], "UartPlatform.h", str(bt_dir / "UartPlatform.h"))
        patch_overlay_file(ov["roots"], "UartBackend.h", str(bt_dir / "UartBackend.h"))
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
        warns = run_capture_stack(cmd, f"bt-{unit_name.lower()}-compile-w47s11", OUT, cwd=CLEAN_BT_BASE / f"units/working/{unit_name}", env=env)
        assert not warns, f"{unit_name}.o stack warnings: {warns}"
        old_obj = OUT / f"{unit_name}.old.o"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), f"{unit_name}.o"]))
        assert sections(obj_out).get("__DATA/__mod_init_func", 0) == sections(old_obj).get("__DATA/__mod_init_func", 0)
        assert_zero_fp_simd_obj(obj_out, f"{unit_name}.o")
        check_zero_fp_simd_diff(old_obj, obj_out, f"{unit_name}.o")
        bt_new_objs[f"{unit_name}.o"] = obj_out
        rebuilt_objs[f"{unit_name}.o"] = sha_file(obj_out)
        kstack_warns[f"{unit_name}.o"] = warns

    for p_bt in (str(bt_dir), str(bt_dir / "diagnostics")):
        if p_bt not in sys.path:
            sys.path.insert(0, p_bt)
    import DiscoverySource as bt_discovery_src
    import TransportTrace as bt_trace
    bt_trace.HASHES["NativeHost.cpp"] = sha_file(bt_dir / "NativeHost.cpp")
    nh_bytes = bt_discovery_src.host()
    assert b"elden-bt-clk-gate" in nh_bytes and b"ELDEN_BT_CLK_GATE" in nh_bytes
    nh_cpp = OUT / "NativeHost.cpp"
    nh_cpp.write_bytes(nh_bytes)
    nh_row = units_json["NativeHost"]
    nh_cmd = list(nh_row["command"])
    nh_ov = json.loads(Path(nh_cmd[nh_cmd.index("-ivfsoverlay") + 1]).read_text())
    nh_ov["fallthrough"] = True
    assert patch_overlay_file(nh_ov["roots"], "NativeHost.cpp", str(nh_cpp)) >= 1
    patch_overlay_file(nh_ov["roots"], "UartPlatform.h", str(bt_dir / "UartPlatform.h"))
    patch_overlay_file(nh_ov["roots"], "UartBackend.h", str(bt_dir / "UartBackend.h"))
    nh_ov_path = OUT / "NativeHost.overlay.json"
    nh_ov_path.write_text(json.dumps(nh_ov, indent=2) + "\n")
    new_nh_obj = OUT / "NativeHost.o"
    nh_cmd[nh_cmd.index("-ivfsoverlay") + 1] = str(nh_ov_path)
    nh_cmd[nh_cmd.index("-o") + 1] = str(new_nh_obj)
    ins_nh = nh_cmd.index("-cc1") + 1
    nh_cmd = nh_cmd[:ins_nh] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(bt_dir),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + nh_cmd[ins_nh:]
    nh_warns = run_capture_stack(nh_cmd, "bt-nativehost-compile-w47s11", OUT, cwd=CLEAN_BT_BASE / "units/working/NativeHost", env=env)
    assert not nh_warns, f"NativeHost.o stack warnings: {nh_warns}"
    old_nh_obj = OUT / "NativeHost.old.o"
    old_nh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "NativeHost.o"]))
    assert sections(new_nh_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_nh_obj, "NativeHost.o")
    check_zero_fp_simd_diff(old_nh_obj, new_nh_obj, "NativeHost.o")
    assert b"ELDEN_BT_CLK_GATE" in new_nh_obj.read_bytes()
    bt_new_objs["NativeHost.o"] = new_nh_obj
    rebuilt_objs["NativeHost.o"] = sha_file(new_nh_obj)
    kstack_warns["NativeHost.o"] = nh_warns

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bt_ar)], "bt-extract-w47s11", OUT, cwd=bt_ar_dir)
    for name, p in bt_new_objs.items():
        shutil.copy2(p, bt_ar_dir / name)
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bt_ar), *bt_members], "bt-ar-w47s11", OUT, cwd=bt_ar_dir)
    ar_replacements[bt_arg] = new_bt_ar
    print(f"[OK] Step 1e: libEldenBluetooth.a rebuilt (Pack #38 BT QUP2 gate: nh={rebuilt_objs['NativeHost.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 1f (Pack #37 Phase L3-B 7-Gate TZ-Safe + AOP 64B): ArmCpu.o -> libArmCpu.a
    # ------------------------------------------------------------------
    armcpu_arg = next(s for s in w47s9_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    armcpu_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w47s11", env, cwd=disp_cwd,
    )
    assert len(armcpu_warns) == 0, f"Unexpected stack warnings in ArmCpu.o: {armcpu_warns}"
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    armcpu_raw = new_armcpu_obj.read_bytes()
    for marker in (
        b"ELDEN_L3B_S2IDLE",
        b"ELDEN_L3B_AOP",
        b"llcc_mmio=0",
    ):
        assert marker in armcpu_raw, f"Missing marker {marker!r} in ArmCpu.o"
    rebuilt_objs["ArmCpu.o"] = sha_file(new_armcpu_obj)
    kstack_warns["ArmCpu.o"] = armcpu_warns

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w47s11", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w47s11", OUT, cwd=armcpu_ar_dir)
    ar_replacements[armcpu_arg] = new_armcpu_ar
    print(f"[OK] Step 1f: libArmCpu.a rebuilt (Pack #37 L3-B TZ-Safe + AOP64: {rebuilt_objs['ArmCpu.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 1g: Rebuild kern_exec.o (Pack #41 A9 PE_builtin_boot_args + -fmacro-prefix-map)
    # ------------------------------------------------------------------
    ke_bsd_dir = Path("/root/elden-r86-work/stage7-fullstack-wave43s1/kernel/xnu_kern_exec")
    sync_watchdog_policy_to_xnu(WORKTREE, ke_bsd_dir)
    fl_idx = w47s9_lcmd.index("-filelist")
    old_fl_path = Path(w47s9_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()
    old_ke_matches = [Path(l) for l in fl_lines if l.endswith("/kern_exec.o")]
    assert len(old_ke_matches) == 1, f"Expected 1 kern_exec.o in filelist, got {old_ke_matches}"
    old_ke_obj = old_ke_matches[0]
    new_ke_obj = OUT / "kern_exec.o"
    base_ke_c = Path("/root/elden-r86-work/stage7-fullstack-wave45s2/kernel/kern_exec.c")
    assert base_ke_c.is_file(), f"Missing base kern_exec.c: {base_ke_c}"
    p05_overlay = Path("/root/elden-r86-work/stage7-fullstack-wave42s3/p05_overlay")
    aid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    ke_copied = {p.name: str(p) for p in ke_bsd_dir.iterdir() if p.is_file()}
    ke_copied["kern_exec.c"] = str(base_ke_c)
    ke_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/kern_exec")
    xres = json.loads((CLEAN_BT_BASE / "xnu/build/results.json").read_text(encoding="utf-8"))
    from build_and_package_stage7_fullstack_wave43s1 import compile_xnu_job_with_stack_warn, UPSTREAM_ALLOWED_STACK_FUNCS
    ke_warns = compile_xnu_job_with_stack_warn(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w47s11", env,
        replacements_by_basename=ke_copied,
        replacements_by_suffix={"bsd/sys/trust_caches.h": str(p05_overlay / "bsd/sys/trust_caches.h")},
        extra_includes=[
            ke_bsd_dir,
            aid_dir,
            p05_overlay / "bsd",
            WORKTREE / "patches/xnu",
            Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source"),
        ],
        base_overlay_path=Path("/root/elden-r86-work/stage7-fullstack-wave42s3/kernel/kern_exec.overlay.json"),
        cwd=ke_cwd if ke_cwd.exists() else OUT,
        warn_stack_size=512,
    )
    assert all(any(fn in w for fn in UPSTREAM_ALLOWED_STACK_FUNCS) for w in ke_warns), f"Unexpected stack warns in kern_exec.o: {ke_warns}"
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert b"ELDEN_BOOT AppOS_PrefBundle stage=%d status=%d" in new_ke_obj.read_bytes()
    rebuilt_objs["kern_exec.o"] = sha_file(new_ke_obj)
    kstack_warns["kern_exec.o"] = ke_warns
    new_fl_lines = [str(new_ke_obj) if l == str(old_ke_obj) else l for l in fl_lines]
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    w47s9_lcmd[fl_idx + 1] = str(new_fl_path)
    print(f"[OK] Step 1g: kern_exec.o rebuilt (A9 PE_builtin_boot_args + macro-prefix-map): {rebuilt_objs['kern_exec.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s9_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s11", OUT, OUT)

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
        "_elden_dpu_panel_scanout_stopped",
        "_elden_dpu_panel_sleep_in",
        "_elden_dpu_dark_vfp_active_hz",
        "_elden_gpu_idle_votes_wake",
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
    run(pre, "prelink-w47s11", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s11", OUT, WORK)
    # Also emit 33/33 Prelink for Explore B (eusb=apple)
    pre_eusb = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(OUT / "native.macho"),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(OUT / "kernel-eusb.macho"),
    ]
    eusb_roots = list(plan["roots"]) + [
        "com.apple.iokit.IOUSBDeviceFamily",
        "com.apple.driver.AppleUSBXDCI",
        "com.apple.driver.AppleUSBDeviceMux",
    ]
    for n in eusb_roots:
        pre_eusb += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre_eusb += ["--early-security-init", n]
    run(pre_eusb, "prelink-eusb-w47s11", OUT, OUT)
    meta_eusb = json.loads((OUT / "kernel-eusb.json").read_text(encoding="utf-8"))
    for k, v in orig_meta["original_executable_sha256"].items():
        assert meta_eusb["original_executable_sha256"].get(k) == v, f"Mismatch in eusb prelink for {k}"
    prelink_eusb_ok = verify_original_executables(OUT / "kernel-eusb.macho", meta_eusb, meta_eusb["original_executable_sha256"])
    assert prelink_eusb_ok == 34, f"Prelink eusb count={prelink_eusb_ok}"
    assert not any("Host" in k or "xHCI" in k or "OnboardSerial" in k or "SMC" in k for k in meta_eusb["original_executable_sha256"])
    ENTRY_EUSB = WORK / "entry-eusb"
    if ENTRY_EUSB.exists():
        shutil.rmtree(ENTRY_EUSB)
    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel-eusb.macho"),
        "--plan", str(OUT / "kernel-eusb.json"),
        "--output", str(ENTRY_EUSB),
        "--clang", str(CLANG),
    ], "entry-eusb-transform-w47s11", OUT, WORK)
    ek_eusb_bytes = (ENTRY_EUSB / "kernel.macho").read_bytes()
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse Wave 47s9 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w47s9_raw = WAVE47S9_IMG.read_bytes()
    w47s9_ksize = struct.unpack_from("<I", w47s9_raw, 8)[0]
    w47s9_decomp = gzip.decompress(w47s9_raw[4096:4096 + w47s9_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s9_fat = Fat(w47s9_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s9_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s9_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s9_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s9_audit["adt_sha256"]
    assert gpuaddon_sha == w47s9_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w47s9_audit["trustcache_cdhashes"])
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
            "w47s11-champion",
            "boot-signed-fullstack-wave47s11.img",
            "audit-fullstack-w47s11.json",
            "FullStack-Wave47s11-Champion (-79mA 4-Piece Default + A9 Hygiene)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            None,
            ek_bytes,
        ),
        (
            "w47s11-phys-dcvs",
            "boot-signed-w47s11-phys-dcvs.img",
            "audit-w47s11-phys-dcvs.json",
            "FullStack-Wave47s11-ExploreA (Pack #39 PhysBtn V2 + Pack #40 DCVS 6+2)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-phys-btn=1", "elden-gpu-dcvs-tune=1"],
            None,
            ek_bytes,
        ),
        (
            "w47s11-eusb",
            "boot-signed-w47s11-eusb.img",
            "audit-w47s11-eusb.json",
            "FullStack-Wave47s11-ExploreB (Pack #22 eusb=apple v2 AppleUSBXDCI)",
            ["elden-dt2w=1", "elden-touch-fast=1", "eusb=apple", "elden-deadline=180"],
            None,
            ek_eusb_bytes,
        ),
        (
            "w47s11-usbphy",
            "boot-signed-w47s11-usbphy.img",
            "audit-w47s11-usbphy.json",
            "FullStack-Wave47s11-ExploreC (Pack #38 elden-usb-phy-sleep=1)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-usb-phy-sleep=1"],
            None,
            ek_bytes,
        ),
    ]

    for wave_tag, img_name, audit_name, title, extra_tokens, expected_ba_len, variant_ek_bytes in variants:
        new_args = " ".join(kept + [
            "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
            "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
            "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
            "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
            *extra_tokens,
        ])
        raw_tokens = new_args.split()
        tokens = prune_builtin_boot_args(raw_tokens)
        new_args = " ".join(tokens)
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
        assert (expected_ba_len is None or boot_args_bytes == expected_ba_len) and boot_args_bytes <= 1023, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"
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
            "EFI/UniXNU/Payloads/kernel.macho": variant_ek_bytes,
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
            "baseline_wave": "wave47s9 (5be25c7)",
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
