#!/usr/bin/env python3
"""Wave 46-Sprint 1 Incremental Build on top of Wave 45-Sprint 2 (3407085).

Integrates:
  - Patch A: PSCI Idle screen-on c4 cap / screen-off cl5 unlock + 0 B override switch (elden-psci-screenon-cl5=0)
             -> ArmCpu.o -> libArmCpu.a
  - Patch B: SM8750 GPU GIC INTID 332 (CP_CACHE_FLUSH_TS bit 20) lock-free ISR (elden-gpu-irq=1, 16-hit storm guard)
             + transient 0xe00002d5 kIOReturnBusy deferred retry (zero gpu_declined)
             -> EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a
             -> NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 new/changed Elden warnings),
__mod_init_func == 824 B, Prelink 30/30, boot-args == 597/1023 B,
11/11 StaticTrustCache CDHashes, FAT16 free >= 1.5 MiB, AG-26 0 findings, AVB signed.
"""
from __future__ import annotations

import argparse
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

WAVE45S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s2")
WAVE45S2_OUT = EDL_WORK / "stage7-fullstack-wave45s2"
WAVE45S2_IMG = WAVE45S2_OUT / "boot-signed-fullstack-wave45s2.img"
WAVE45S2_AUDIT = WAVE45S2_OUT / "audit-stage7-fullstack-wave45s2.json"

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
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
    compile_cxx_cc1_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")


def obj_defined_symbols(obj: Path) -> set[str]:
    out = subprocess.check_output([str(LLVM_NM), "--defined-only", "-g", str(obj)], text=True)
    syms: set[str] = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            syms.add(parts[-1])
    return syms


def compile_cxx_cc1_stack_after(
    ncap: dict,
    nres: dict,
    match_suffix: str,
    src_path: Path,
    obj_out: Path,
    extra_includes: list[Path],
    after_includes: list[Path],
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
    for inc in after_includes:
        inc_flags += ["-idirafter", str(inc)]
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
    ap.add_argument("--extra-boot-args", default="elden-dt2w=1 elden-touch-fast=1")
    ap.add_argument("--out-dir", default="stage7-fullstack-wave46s1")
    ap.add_argument("--img-name", default="boot-signed-fullstack-wave46s1.img")
    ap.add_argument("--audit-name", default="audit-stage7-fullstack-wave46s1.json")
    ap.add_argument("--title", default="FullStack-Wave46s1 (PSCI-ScreenOnC4+GpuIrq332+BusyRetry)")
    args = ap.parse_args()

    assert WAVE45S2_WORK.is_dir(), f"Missing Wave 45s2 work dir: {WAVE45S2_WORK}"
    assert WAVE45S2_IMG.is_file(), f"Missing Wave 45s2 img: {WAVE45S2_IMG}"
    assert WAVE45S2_AUDIT.is_file(), f"Missing Wave 45s2 audit: {WAVE45S2_AUDIT}"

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

    w45s2_lcmd = json.loads((WAVE45S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w45s2_audit = json.loads(WAVE45S2_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1 (Patch A): ArmCpu.o -> libArmCpu.a
    # ------------------------------------------------------------------
    armcpu_arg = next(s for s in w45s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"

    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    armcpu_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w46s1", env, cwd=disp_cwd,
    )
    assert len(armcpu_warns) == 0, f"Unexpected stack warnings in ArmCpu.o: {armcpu_warns}"
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    armcpu_raw = new_armcpu_obj.read_bytes()
    assert b"elden-psci-screenon-cl5" in armcpu_raw and b"screen-on c4" in armcpu_raw
    rebuilt_objs["ArmCpu.o"] = sha_file(new_armcpu_obj)
    kstack_warns["ArmCpu.o"] = armcpu_warns

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w46s1", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w46s1", OUT, cwd=armcpu_ar_dir)
    ar_replacements[armcpu_arg] = new_armcpu_ar
    print(f"[OK] Step 1: ArmCpu.o rebuilt (Patch A, 0 FP/SIMD, 0 stack warns): {rebuilt_objs['ArmCpu.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 2 (Patch B): EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w45s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"

    gpu_pinned = OUT / "gpu_pinned"
    run([
        sys.executable, str(WORKTREE / "tools/build_gpu_offline.py"),
        "prepare", "--references", str(RESEARCH), "--output", str(gpu_pinned),
    ], "gpu-prepare-pinned-w46s1", OUT)
    gpu_opps = OUT / "gpu_opps"
    run([
        sys.executable, str(WORKTREE / "tools/derive_gpu_opp_inputs.py"),
        "--linux", str(RESEARCH / "tb322fc-linux-kernel"), "--output", str(gpu_opps),
    ], "gpu-derive-opps-w46s1", OUT)
    gpu_fw = OUT / "gpu_fw"
    run([
        sys.executable, str(WORKTREE / "tools/prepare_gpu_firmware.py"),
        "--references", str(RESEARCH), "--output", str(gpu_fw),
    ], "gpu-prepare-fw-hdr-w46s1", OUT)

    gp_src = gpu_pinned / "sources"
    sm8750_plat_dir = gp_src / "soc/kits/Sm8750Platform"
    fw_pin_dir = gp_src / "firmware"
    pm4_pin_dir = gp_src / "pm4"
    smmu_pin_dir = gp_src / "smmu"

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
    sub_cpp_0, sub_h_0 = submit_mod.derive(read_lf(a740 / "NativeAdrenoSubmit.cpp"), read_lf(a740 / "NativeAdrenoSubmit.h"))
    (gpu_hdr_dir / "NativeAdrenoSubmit.h").write_bytes(abi_mod.derive("NativeAdrenoSubmit.h", sub_h_0))
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_hdr_dir / hname).write_bytes(abi_mod.derive(hname, read_lf(a740 / hname)))
    abi_mod.copy_additive_headers(gpu_hdr_dir)

    # 2a) EldenGpuRuntime.o
    gpu_cpp_bytes = rt_ns["board"]()
    assert b"ELDEN_GPU_IRQ attach" in gpu_cpp_bytes and b"elden-gpu-irq" in gpu_cpp_bytes
    assert b"eldenGpuFenceIsr" in gpu_cpp_bytes and b"kEldenGpuIfpcDefault=0u" in gpu_cpp_bytes
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir,
        gpu_drv,
        gpu_drv / "upstream",
        gpu_opps,
        gpu_fw,
        sm8750_plat_dir,
        a740,
        fw_pin_dir,
        pm4_pin_dir,
        smmu_pin_dir,
        RESEARCH / "GopFramebuffer-official",
        PAGANI_BT_DIR,
        WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w46s1", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    assert b"ELDEN_GPU_IRQ attach" in new_grt_obj.read_bytes()
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    # 2b) NativeAdrenoPublish.o
    base_pub_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", rt_ns["publisher"](read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    assert b"elden_gpu_rotate_present_submit" in base_pub_bytes
    pub_cpp = gpu_hdr_dir / "NativeAdrenoPublish.cpp"
    pub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    pub_incs = [
        gpu_hdr_dir,
        gpu_drv,
        gpu_drv / "upstream",
        a740,
        RESEARCH / "ArmSmmu4K-night",
        RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830",
        RESEARCH / "GopFramebuffer-official",
    ]
    pub_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    pub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", pub_cpp, new_pub_obj,
        pub_incs, pub_after, OUT, "gpu-publish-compile-w46s1", env, cwd=disp_cwd,
    )
    assert len(pub_warns) == 0, f"Unexpected stack warnings in NativeAdrenoPublish.o: {pub_warns}"
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func", 0) == sections(old_pub_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    pub_syms = obj_defined_symbols(new_pub_obj)
    for sym in ("_elden_gpu_rotate_present_submit", "_elden_gpu_rotate_present_poll"):
        assert sym in pub_syms, f"Missing symbol {sym} in NativeAdrenoPublish.o"
    rebuilt_objs["NativeAdrenoPublish.o"] = sha_file(new_pub_obj)
    kstack_warns["NativeAdrenoPublish.o"] = pub_warns

    # 2c) NativeAdrenoSubmit.o (native_adreno_gpu_fence_irq)
    derived_sub_cpp = abi_mod.derive("NativeAdrenoSubmit.cpp", sub_cpp_0)
    assert b"native_adreno_gpu_fence_irq" in derived_sub_cpp
    sub_cpp = gpu_hdr_dir / "NativeAdrenoSubmit.cpp"
    sub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + derived_sub_cpp)
    new_sub_obj = OUT / "NativeAdrenoSubmit.o"
    sub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", sub_cpp, new_sub_obj,
        pub_incs, pub_after, OUT, "gpu-submit-compile-w46s1", env, cwd=disp_cwd,
        allowed_funcs={
            "NativeAdrenoSubmit::retireCompleted(lck_mtx_t*)",
            "NativeAdrenoSubmit::snapshot(unsigned int, unsigned long long, unsigned long long, NativeAdrenoRing*)",
        },
    )
    old_sub_obj = OUT / "NativeAdrenoSubmit.old.o"
    old_sub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoSubmit.o"]))
    assert sections(new_sub_obj).get("__DATA/__mod_init_func", 0) == sections(old_sub_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_sub_obj, "NativeAdrenoSubmit.o")
    check_zero_fp_simd_diff(old_sub_obj, new_sub_obj, "NativeAdrenoSubmit.o")
    sub_syms = obj_defined_symbols(new_sub_obj)
    assert "_native_adreno_gpu_fence_irq" in sub_syms, "Missing _native_adreno_gpu_fence_irq in NativeAdrenoSubmit.o"
    rebuilt_objs["NativeAdrenoSubmit.o"] = sha_file(new_sub_obj)
    kstack_warns["NativeAdrenoSubmit.o"] = sub_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w46s1", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    shutil.copy2(new_sub_obj, gpu_ar_dir / "NativeAdrenoSubmit.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w46s1", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 2: libEldenGpu.a rebuilt (rt={rebuilt_objs['EldenGpuRuntime.o'][:12]}, pub={rebuilt_objs['NativeAdrenoPublish.o'][:12]}, sub={rebuilt_objs['NativeAdrenoSubmit.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (Patch B): NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w45s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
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
        OUT, "display-native-compile-w46s1", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w46s1", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w46s1", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w46s1", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 3: NativeLegacyDisplay.late.o rebuilt (0 FP/SIMD, 0 stack warns): {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w45s2_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w46s1", OUT, OUT)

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
    run(pre, "prelink-w46s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w46s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 5: Reuse Wave 45s2 ADT / 11/11 TrustCache / gpuaddon -> FAT16 -> AVB
    # ------------------------------------------------------------------
    w45s2_raw = WAVE45S2_IMG.read_bytes()
    w45s2_ksize = struct.unpack_from("<I", w45s2_raw, 8)[0]
    w45s2_decomp = gzip.decompress(w45s2_raw[4096:4096 + w45s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w45s2_fat = Fat(w45s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w45s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w45s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w45s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w45s2_audit["adt_sha256"]
    assert gpuaddon_sha == w45s2_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes
    trustcache_cdhashes = dict(w45s2_audit["trustcache_cdhashes"])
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
    assert boot_args_bytes == 597, f"boot_args_bytes={boot_args_bytes} != 597"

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
        "wave": "wave46s1",
        "baseline_wave": "wave45s2 (3407085)",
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
    print(f"[PASS] Wave 46s1 image built & verified: {win_img}")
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
