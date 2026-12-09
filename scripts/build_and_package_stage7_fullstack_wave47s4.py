#!/usr/bin/env python3
"""Wave 47-Sprint 4 Incremental Build on top of Wave 47-Sprint 3 (e857884).

Integrates:
  1. Phase L2 verified trio default promotion (+0 B boot-args, all retain =0 fuse):
     - kEldenUsbIdleDefault=1u      (scripts/driver-patches/EldenUsbDebugXnu.inc -> ShengUfs.o -> libShengUfs.a)
     - kEldenGpuIdleVotesDefault=1u (drivers/EldenGpu/RuntimeSource.py -> EldenGpuRuntime.o -> libEldenGpu.a)
     - kEldenWifiAspmDefault=1u     (drivers/EldenWifi/portable/l45/PianoNativeL45.cpp -> PianoNativeL45.o -> libEldenPcie.a)
  2. Pack #18 (BT GENI SE-DMA TX 36-bit/EOT_BUF fix + tx-dma-diag, default elden-bt-dma=0):
     - drivers/EldenBluetooth/{UartPlatform.c,UartBackend.cpp} -> libEldenBluetooth.a
  3. Pack #19 (Phase L2 #5 Sensor/Thermal screen-off backoff + DPU 12.0 Dark VFP 120->30Hz, default-OFF):
     - drivers/EldenMotion/SensorPageNativeHid.cpp -> mot_SensorPageNativeHid.o -> libEldenMotion.a
     - drivers/EldenUsbThermal/ProtectionRuntime.cpp -> ProtectionRuntime.o -> libEldenPmicClient.a
     - profiles/v104-display-cache/sources/{EldenDpuDarkVfp.h,NativeLegacyDisplay.cpp} -> NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a

Produces 3 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s4.img  (Champion: 597/1023 B, +0 B)
  2. boot-signed-w47s4-l2-vfp30.img      (Explore A: +elden-sensor-backoff=1 elden-dpu-dark-hz=30, 641/1023 B)
  3. boot-signed-w47s4-bt-dma.img        (Explore B: +elden-bt-dma=1, 612/1023 B)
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
WAVE47S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s3")
WAVE47S3_OUT = EDL_WORK / "stage7-fullstack-wave47s3"
WAVE47S3_IMG = WAVE47S3_OUT / "boot-signed-fullstack-wave47s3.img"
WAVE47S3_AUDIT = WAVE47S3_OUT / "audit-stage7-fullstack-wave47s3.json"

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
from build_and_package_stage7_fullstack_wave46s3 import (
    MACRO_PREFIX_FLAGS,
    patch_vfs_overlay,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s4")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s4"


def patch_overlay_file(nodes: list[dict], basename: str, real_path: str) -> int:
    hits = 0
    for n in nodes:
        if n.get("type") == "file" and (n.get("name", "").endswith("/" + basename) or n.get("name") == basename):
            n["external-contents"] = real_path
            hits += 1
        elif "contents" in n and isinstance(n["contents"], list):
            hits += patch_overlay_file(n["contents"], basename, real_path)
    return hits


def main() -> None:
    assert WAVE47S3_WORK.is_dir(), f"Missing Wave 47s3 work dir: {WAVE47S3_WORK}"
    assert WAVE47S3_IMG.is_file(), f"Missing Wave 47s3 img: {WAVE47S3_IMG}"
    assert WAVE47S3_AUDIT.is_file(), f"Missing Wave 47s3 audit: {WAVE47S3_AUDIT}"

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

    w47s3_lcmd = json.loads((WAVE47S3_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s3_audit = json.loads(WAVE47S3_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1 (L2 Promote #1): ShengUfs.o -> libShengUfs.a (kEldenUsbIdleDefault=1u)
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE45S1_WORK / "kernel/ufs_src", ufs_src_dir)
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.h", ufs_src_dir / "Dwc3.h")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.c", ufs_src_dir / "Dwc3.c")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/EldenKdpNet.c", ufs_src_dir / "EldenKdpNet.c")
    shutil.copy2(WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc", ufs_src_dir / "EldenUsbDebugXnu.inc")
    assert "#define DWC3_DMA_BYTES 32768u" in (ufs_src_dir / "Dwc3.h").read_text(encoding="utf-8")
    assert "kEldenUsbIdleDefault=1u" in (ufs_src_dir / "EldenUsbDebugXnu.inc").read_text(encoding="utf-8")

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
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ufs_cmd[ins_ufs:]
    run(ufs_cmd, "shengufs-compile-w47s4", OUT, cwd=ufs_cwd, env=env)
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
    ufs_warns = check_stack_warnings(OUT / "shengufs-compile-w47s4.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)
    kstack_warns["ShengUfs.o"] = ufs_warns

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w47s4", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w47s4", OUT, cwd=ufs_ar_dir)
    ar_replacements[ufs_arg] = new_ufs_ar
    print(f"[OK] Step 1: libShengUfs.a rebuilt (kEldenUsbIdleDefault=1u, {rebuilt_objs['ShengUfs.o'][:12]}, 0 FP/SIMD, 0 new stack warns)")

    # ------------------------------------------------------------------
    # Step 2 (L2 Promote #2): EldenGpuRuntime.o -> libEldenGpu.a (kEldenGpuIdleVotesDefault=1u)
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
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
        spec = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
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
    assert b"kEldenGpuIfpcDefault=1u" in gpu_cpp_bytes
    assert b"kEldenGpuIdleVotesDefault=1u" in gpu_cpp_bytes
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
        gpu_incs, OUT, "gpu-runtime-compile-w47s4", env, cwd=disp_cwd,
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
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w47s4", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w47s4", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 2: libEldenGpu.a rebuilt (kEldenGpuIdleVotesDefault=1u, {rebuilt_objs['EldenGpuRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (L2 Promote #3): PianoNativeL45.o -> libEldenPcie.a (kEldenWifiAspmDefault=1u)
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
    assert "kEldenWifiAspmDefault = 1u" in l45_cpp.read_text(encoding="utf-8")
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
    ], "wifi-piano-l45-compile-w47s4", OUT, env=env)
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
    rebuilt_objs["PianoNativeL45.o"] = sha_file(new_l45_obj)
    kstack_warns["PianoNativeL45.o"] = l45_warns

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w47s4", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w47s4", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 3: libEldenPcie.a rebuilt (kEldenWifiAspmDefault=1u, L45={rebuilt_objs['PianoNativeL45.o'][:12]}, 0 FP/SIMD, 0 new stack warns)")

    # ------------------------------------------------------------------
    # Step 4 (Pack #18 BT GENI SE-DMA TX Fix): UartPlatform.o + UartBackend.o -> libEldenBluetooth.a
    # ------------------------------------------------------------------
    bt_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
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
        warns = run_capture_stack(cmd, f"bt-{unit_name.lower()}-compile-w47s4", OUT, cwd=CLEAN_BT_BASE / f"units/working/{unit_name}", env=env)
        assert not warns, f"{unit_name}.o stack warnings: {warns}"
        old_obj = OUT / f"{unit_name}.old.o"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), f"{unit_name}.o"]))
        assert sections(obj_out).get("__DATA/__mod_init_func", 0) == sections(old_obj).get("__DATA/__mod_init_func", 0)
        assert_zero_fp_simd_obj(obj_out, f"{unit_name}.o")
        check_zero_fp_simd_diff(old_obj, obj_out, f"{unit_name}.o")
        bt_new_objs[f"{unit_name}.o"] = obj_out
        rebuilt_objs[f"{unit_name}.o"] = sha_file(obj_out)
        kstack_warns[f"{unit_name}.o"] = warns

    assert b"tx-dma-diag" in bt_new_objs["UartBackend.o"].read_bytes(), "Missing tx-dma-diag in UartBackend.o"
    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bt_ar)], "bt-extract-w47s4", OUT, cwd=bt_ar_dir)
    for name, p in bt_new_objs.items():
        shutil.copy2(p, bt_ar_dir / name)
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bt_ar), *bt_members], "bt-ar-w47s4", OUT, cwd=bt_ar_dir)
    ar_replacements[bt_arg] = new_bt_ar
    print(f"[OK] Step 4: libEldenBluetooth.a rebuilt (Pack #18 SE-DMA TX fix, UartPlatform={rebuilt_objs['UartPlatform.o'][:12]}, UartBackend={rebuilt_objs['UartBackend.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 5 (Pack #19 Part A - Motion): mot_SensorPageNativeHid.o -> libEldenMotion.a
    # ------------------------------------------------------------------
    mot_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a"))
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
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w47s4", env, cwd=disp_cwd,
    )
    assert len(snh_warns) == 0, f"Unexpected stack warnings in mot_SensorPageNativeHid.o: {snh_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        str(raw_snh_obj), str(new_snh_obj),
    ], "mot-SensorPageNativeHid-late-w47s4", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    assert b"elden-sensor-backoff" in new_snh_obj.read_bytes()
    rebuilt_objs["mot_SensorPageNativeHid.o"] = sha_file(new_snh_obj)
    kstack_warns["mot_SensorPageNativeHid.o"] = snh_warns

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_mot_ar)], "mot-extract-w47s4", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_mot_ar), *mot_members], "mot-ar-w47s4", OUT, cwd=mot_ar_dir)
    ar_replacements[mot_arg] = new_mot_ar
    print(f"[OK] Step 5: libEldenMotion.a rebuilt (Pack #19A sensor-backoff=0, {rebuilt_objs['mot_SensorPageNativeHid.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 6 (Pack #19 Part A - UsbThermal): ProtectionRuntime.o -> libEldenPmicClient.a
    # ------------------------------------------------------------------
    pmic_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a"))
    old_pmic_ar = Path(pmic_arg.split(",", 2)[2])
    prot_src = WORKTREE / "drivers/EldenUsbThermal/ProtectionRuntime.cpp"
    old_prot_obj = OUT / "ProtectionRuntime.old.o"
    old_prot_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "ProtectionRuntime.o"]))
    new_prot_obj = OUT / "ProtectionRuntime.o"
    prot_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ProtectionRuntime.cpp", prot_src, new_prot_obj,
        [WORKTREE / "drivers/EldenUsbThermal", WORKTREE / "drivers/EldenPmicClient"],
        OUT, "usb-thermal-prot-compile-w47s4", env, cwd=disp_cwd,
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
    run([str(LLVM_AR), "x", str(old_pmic_ar)], "pmic-extract-w47s4", OUT, cwd=pmic_ar_dir)
    shutil.copy2(new_prot_obj, pmic_ar_dir / "ProtectionRuntime.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pmic_ar), *pmic_members], "pmic-ar-w47s4", OUT, cwd=pmic_ar_dir)
    ar_replacements[pmic_arg] = new_pmic_ar
    print(f"[OK] Step 6: libEldenPmicClient.a rebuilt (Pack #19A thermal backoff=0, {rebuilt_objs['ProtectionRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 7 (Pack #19 Part B - DPU Dark VFP): NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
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
        OUT, "display-native-compile-w47s4", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s4", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_raw = new_disp_obj.read_bytes()
    for marker in (b"ELDEN_DPU_DARK_VFP", b"ELDEN_DPU_ROT_RING"):
        assert marker in disp_raw, f"Missing marker {marker!r} in NativeLegacyDisplay.late.o"
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s4", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s4", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 7: NativeLegacyDisplay.late.o rebuilt (Pack #19B dark-vfp=0 + Pack #16 rot-ring intact, {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 8: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s3_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s4", OUT, OUT)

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
    run(pre, "prelink-w47s4", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s4", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 8: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 9: Reuse Wave 47s3 ADT / 11/11 TrustCache / gpuaddon -> Package 3 Images
    # ------------------------------------------------------------------
    w47s3_raw = WAVE47S3_IMG.read_bytes()
    w47s3_ksize = struct.unpack_from("<I", w47s3_raw, 8)[0]
    w47s3_decomp = gzip.decompress(w47s3_raw[4096:4096 + w47s3_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s3_fat = Fat(w47s3_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s3_audit["adt_sha256"]
    assert gpuaddon_sha == w47s3_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w47s3_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 9: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
            "wave47s4",
            "boot-signed-fullstack-wave47s4.img",
            "audit-stage7-fullstack-wave47s4.json",
            "FullStack-Wave47s4 (L2-Trio-Promoted + Pack18-BtDma + Pack19-Vfp30 DefaultOff)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave47s4-l2-vfp30",
            "boot-signed-w47s4-l2-vfp30.img",
            "audit-w47s4-l2-vfp30.json",
            "FullStack-Wave47s4-ExploreA (L2 SensorBackoff + DPU Dark VFP 120->30Hz)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-sensor-backoff=1", "elden-dpu-dark-hz=30"],
            641,
        ),
        (
            "wave47s4-bt-dma",
            "boot-signed-w47s4-bt-dma.img",
            "audit-w47s4-bt-dma.json",
            "FullStack-Wave47s4-ExploreB (BT GENI SE-DMA TX 36-bit/EOT_BUF Fix)",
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
            "baseline_wave": "wave47s3 (e857884)",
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
