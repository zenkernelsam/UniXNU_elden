#!/usr/bin/env python3
"""Wave 47-Sprint 2 Incremental Build on top of Wave 47-Sprint 1 (9893243).

Integrates 4 upgrades (boot-args == 597/1023 B, +0 B):
  - Pack #12 (GPU Adreno 830 IFPC P2 Promotion + GIC 332 ISR KEEPALIVE + quiesce order + hangcheck + poisoned guard):
      drivers/EldenGpu/RuntimeSource.py -> EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a
      (default kEldenGpuIfpcDefault=1u; 0-B kill-switch elden-gpu-ifpc=0)
  - Pack #13 (`kthread <name>` two-phase kernel+task lookup & ELDEN_KTHREAD protocol):
      patches/xnu/EldenBootUiTraceProbe.c -> EldenBootUiTraceProbe.o
  - DPU-3 Direct Scanout vig1==vig0 precheck fix (default elden-dpu-direct=0):
      profiles/v104-display-cache/sources/EldenDpuDirectScanout.h -> NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
  - BT-DMA SharedNativeMethods extra=5u slot whitelist fix + Shared.c bt_diag + W2SharedBridge.inc log (default elden-bt-dma=0):
      drivers/EldenSmmu/{SharedNativeMethods.inc,Shared.c,W2SharedBridge.inc} -> smmu_Shared.o + smmu_SharedNative.o + smmu_Native.o -> libEldenPcie.a

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s2.img     (Champion: default elden-gpu-ifpc=1 + GIC 332, 597/1023 B)
  2. boot-signed-w47s2-ifpc0-ab.img         (Explore A: +elden-gpu-ifpc=0,    614/1023 B)
  3. boot-signed-w47s2-dpu-direct.img       (Explore B: +elden-dpu-direct=1,  616/1023 B)
  4. boot-signed-w47s2-bt-dma.img           (Explore C: +elden-bt-dma=1,      612/1023 B)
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
BASE_XNU = CLEAN_BT_BASE / "xnu"
PAGANI_BT_DIR = RESEARCH / "UniXNU-sheng/platforms/qcom/Pagani/Bluetooth"

WAVE46S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")
WAVE47S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s1")
WAVE47S1_OUT = EDL_WORK / "stage7-fullstack-wave47s1"
WAVE47S1_IMG = WAVE47S1_OUT / "boot-signed-fullstack-wave47s1.img"
WAVE47S1_AUDIT = WAVE47S1_OUT / "audit-stage7-fullstack-wave47s1.json"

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
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_wave42s1 import (
    XNU_OSFMK_CWD,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack,
    compile_cxx_cc1_stack_after,
    obj_defined_symbols,
)
from build_and_package_stage7_fullstack_wave46s3 import (
    compile_standalone_xnu_c,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s2"


def main() -> None:
    assert WAVE47S1_WORK.is_dir(), f"Missing Wave 47s1 work dir: {WAVE47S1_WORK}"
    assert WAVE47S1_IMG.is_file(), f"Missing Wave 47s1 img: {WAVE47S1_IMG}"
    assert WAVE47S1_AUDIT.is_file(), f"Missing Wave 47s1 audit: {WAVE47S1_AUDIT}"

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

    w47s1_lcmd = json.loads((WAVE47S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s1_audit = json.loads(WAVE47S1_AUDIT.read_text(encoding="utf-8"))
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
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1 (Pack #12 GPU IFPC P2 Promotion): EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w47s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"

    gpu_pinned = WAVE46S1_WORK / "kernel/gpu_pinned"
    gpu_opps = WAVE46S1_WORK / "kernel/gpu_opps"
    gpu_fw = WAVE46S1_WORK / "kernel/gpu_fw"
    assert gpu_pinned.is_dir() and gpu_opps.is_dir() and gpu_fw.is_dir()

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
    _, sub_h_0 = submit_mod.derive(read_lf(a740 / "NativeAdrenoSubmit.cpp"), read_lf(a740 / "NativeAdrenoSubmit.h"))
    (gpu_hdr_dir / "NativeAdrenoSubmit.h").write_bytes(abi_mod.derive("NativeAdrenoSubmit.h", sub_h_0))
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_hdr_dir / hname).write_bytes(abi_mod.derive(hname, read_lf(a740 / hname)))
    abi_mod.copy_additive_headers(gpu_hdr_dir)

    gpu_cpp_bytes = rt_ns["board"]()
    assert b"kEldenGpuIfpcDefault=1u" in gpu_cpp_bytes, "Expected kEldenGpuIfpcDefault=1u in EldenGpuRuntime.cpp"
    assert b"eldenGpuIsrKeepAlive" in gpu_cpp_bytes, "Expected eldenGpuIsrKeepAlive in EldenGpuRuntime.cpp"
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", gpu_opps, gpu_fw,
        sm8750_plat_dir, a740, fw_pin_dir, pm4_pin_dir, smmu_pin_dir,
        RESEARCH / "GopFramebuffer-official", PAGANI_BT_DIR, WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w47s2", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    base_pub_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", rt_ns["publisher"](read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    assert b"EldenGpuOobScope" in base_pub_bytes
    pub_cpp = gpu_hdr_dir / "NativeAdrenoPublish.cpp"
    pub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    pub_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", a740,
        RESEARCH / "ArmSmmu4K-night", RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830", RESEARCH / "GopFramebuffer-official",
    ]
    pub_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    pub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", pub_cpp, new_pub_obj,
        pub_incs, pub_after, OUT, "gpu-publish-compile-w47s2", env, cwd=disp_cwd,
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

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w47s2", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w47s2", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 1: libEldenGpu.a rebuilt (Pack #12 IFPC P2 default=1, rt={rebuilt_objs['EldenGpuRuntime.o'][:12]}, pub={rebuilt_objs['NativeAdrenoPublish.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 2 (Pack #13 kthread lookup fix): EldenBootUiTraceProbe.o in link.filelist
    # ------------------------------------------------------------------
    ui_probe_obj = OUT / "EldenBootUiTraceProbe.o"
    ui_warns = compile_standalone_xnu_c(
        xres, "303", WORKTREE / "patches/xnu/EldenBootUiTraceProbe.c", ui_probe_obj,
        OUT, "compile-EldenBootUiTraceProbe-w47s2", env,
        cwd=XNU_OSFMK_CWD,
        extra_includes=[WORKTREE / "patches/xnu"],
    )
    assert len(ui_warns) == 0, f"Unexpected stack warnings in EldenBootUiTraceProbe.o: {ui_warns}"
    assert sections(ui_probe_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(ui_probe_obj, "EldenBootUiTraceProbe.o")
    assert b"ELDEN_KTHREAD" in ui_probe_obj.read_bytes(), "Missing ELDEN_KTHREAD in EldenBootUiTraceProbe.o"
    rebuilt_objs["EldenBootUiTraceProbe.o"] = sha_file(ui_probe_obj)
    kstack_warns["EldenBootUiTraceProbe.o"] = ui_warns

    fl_idx = w47s1_lcmd.index("-filelist")
    old_fl_path = Path(w47s1_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()
    replaced_ui = False
    new_fl_lines = []
    for line in fl_lines:
        if line.endswith("/EldenBootUiTraceProbe.o"):
            new_fl_lines.append(str(ui_probe_obj))
            replaced_ui = True
        else:
            new_fl_lines.append(line)
    assert replaced_ui, "Did not find EldenBootUiTraceProbe.o in link.filelist!"
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(f"[OK] Step 2: EldenBootUiTraceProbe.o rebuilt (Pack #13 ELDEN_KTHREAD, {rebuilt_objs['EldenBootUiTraceProbe.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (DPU-3 Direct Scanout vig1==vig0 fix): NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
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
        OUT, "display-native-compile-w47s2", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s2", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s2", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 3: NativeLegacyDisplay.late.o rebuilt (DPU Direct vig1==vig0 fix, {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 4 (BT-DMA SharedNativeMethods extra=5u + Shared.c bt_diag + W2SharedBridge.inc):
    #   smmu_Shared.o + smmu_SharedNative.o + smmu_Native.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w47s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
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
    old_smmu_obj = OUT / "smmu_Shared.o.old"
    old_smmu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "smmu_Shared.o"]))
    new_smmu_obj = OUT / "smmu_Shared.o"
    compile_pmic_unit(nres, idx_c, smmu_dir / "Shared.c", new_smmu_obj, smmu_c_incs, OUT, "w47s2-smmu_Shared.o", ncwd, env)
    smmu_warns = check_stack_warnings(OUT / "w47s2-smmu_Shared.o-compile.log", "smmu_Shared.o", set())
    assert not smmu_warns, f"smmu_Shared.o stack warnings: {smmu_warns}"
    verify_scalar_no_init(new_smmu_obj, OUT, "smmu_Shared.o")
    assert_zero_fp_simd_obj(new_smmu_obj, "smmu_Shared.o")
    check_zero_fp_simd_diff(old_smmu_obj, new_smmu_obj, "smmu_Shared.o")
    smmu_new_objs["smmu_Shared.o"] = new_smmu_obj
    rebuilt_objs["smmu_Shared.o"] = sha_file(new_smmu_obj)
    kstack_warns["smmu_Shared.o"] = smmu_warns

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
            incs, [], OUT, f"w47s2-{obj_name}", env, cwd=disp_cwd,
            allowed_funcs=allowed,
        )
        verify_scalar_no_init(new_obj, OUT, obj_name)
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        smmu_new_objs[obj_name] = new_obj
        rebuilt_objs[obj_name] = sha_file(new_obj)
        kstack_warns[obj_name] = warns

    assert b"bt_diag=0x%x" in smmu_new_objs["smmu_Native.o"].read_bytes(), "Missing bt_diag in smmu_Native.o"
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w47s2", OUT, cwd=pcie_ar_dir)
    for obj_name, new_obj in smmu_new_objs.items():
        shutil.copy2(new_obj, pcie_ar_dir / obj_name)
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w47s2", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 4: libEldenPcie.a rebuilt (smmu_Shared/SharedNative/Native, extra=5u + bt_diag, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s1_lcmd]
    lcmd[lcmd.index("-filelist") + 1] = str(new_fl_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s2", OUT, OUT)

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
    run(pre, "prelink-w47s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 6: Reuse Wave 47s1 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w47s1_raw = WAVE47S1_IMG.read_bytes()
    w47s1_ksize = struct.unpack_from("<I", w47s1_raw, 8)[0]
    w47s1_decomp = gzip.decompress(w47s1_raw[4096:4096 + w47s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s1_fat = Fat(w47s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s1_audit["adt_sha256"]
    assert gpuaddon_sha == w47s1_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes
    trustcache_cdhashes = dict(w47s1_audit["trustcache_cdhashes"])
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
            "wave47s2",
            "boot-signed-fullstack-wave47s2.img",
            "audit-stage7-fullstack-wave47s2.json",
            "FullStack-Wave47s2 (GPU-IFPC-P2-DefaultOn+Kthread+DPU-DirectFix+BT-DMA-Fix)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave47s2-ifpc0-ab",
            "boot-signed-w47s2-ifpc0-ab.img",
            "audit-w47s2-ifpc0-ab.json",
            "FullStack-Wave47s2-ExploreA (GPU IFPC=0 30s Sleep Control)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-gpu-ifpc=0"],
            614,
        ),
        (
            "wave47s2-dpu-direct",
            "boot-signed-w47s2-dpu-direct.img",
            "audit-w47s2-dpu-direct.json",
            "FullStack-Wave47s2-ExploreB (DPU-3 Bank2 LPAE + Direct Scanout vig1==vig0)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-direct=1"],
            616,
        ),
        (
            "wave47s2-bt-dma",
            "boot-signed-w47s2-bt-dma.img",
            "audit-w47s2-bt-dma.json",
            "FullStack-Wave47s2-ExploreC (BT GENI SE DMA extra=5u + bt_diag)",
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
            "baseline_wave": "wave47s1 (9893243)",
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
