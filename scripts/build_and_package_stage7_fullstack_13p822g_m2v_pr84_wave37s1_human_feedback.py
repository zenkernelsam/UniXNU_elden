#!/usr/bin/env python3
"""Wave 37-Sprint 1 Build: Human Feedback Fixes on top of Wave 36 (2dd2cae) Champion Base.

1. Wi-Fi RSSI Bar Fix:
   - drivers/EldenWifi/net/Net17Source.py -> EldenWifiNet17.late.o in libEldenPcie.a
     (kEvRssiChanged = 39 + on_link_update LQM payload).
2. GPU Landscape / Uncached / Scoped Maint / Retire Lock Fixes:
   - drivers/EldenGpu/AbiParitySource.py + RuntimeSource.py + NativeAdrenoRotatePresent.inc
     -> NativeAdreno{Memory,Cpu,Vm,Submit,UserClient,Publish}.o in libEldenGpu.a
   - CiscoMac NativeAdrenoMetal.bundle + trust.json from edl_work/m2v-pr84-rot-w37s1.
3. EldenRtc cleanup:
   - drivers/EldenRtc/Native.cpp -> Native.o in libEldenRtc.a.
4. XNU Watchdog / locationd timed cache fix:
   - patches/xnu/EldenWatchdogPolicy.inc -> kern_exec.o.
5. Full hard gates: 0 FP/SIMD, 0 new __mod_init_func, Prelink 30/30, boot-args <= 1023 B,
   AG-26 0 findings, trustcache CDHash verified, AVB signed.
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
WAVE30S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene")
WAVE36_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute")
WAVE36_AUDIT = (
    EDL_WORK
    / "stage7-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute-20261207"
    / "audit-stage7-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute.json"
)
ROT_W37S1_DIR = EDL_WORK / "m2v-pr84-rot-w37s1"
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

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
from icon_cpu_trust import cdhash as macho_cdhash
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
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    align_adt_j120ap_product_id,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33_wifi_bt_hardening import (
    build_wifi_net17_late,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave37s1-human-feedback")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave37-human-feedback"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave37s1-human-feedback.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave37s1-human-feedback.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave37s1 (HumanFeedback)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def read_lf(p: Path) -> bytes:
    return p.read_bytes().replace(b"\r\n", b"\n")


def main() -> None:
    assert WAVE36_WORK.is_dir(), f"Missing Wave 36 baseline work dir: {WAVE36_WORK}"
    assert WAVE36_AUDIT.is_file(), f"Missing Wave 36 audit: {WAVE36_AUDIT}"
    assert (ROT_W37S1_DIR / "trust.json").is_file(), f"Missing fresh CiscoMac trust.json in {ROT_W37S1_DIR}"
    assert (ROT_W37S1_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal").is_file(), (
        f"Missing fresh NativeAdrenoMetal.bundle in {ROT_W37S1_DIR}"
    )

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

    w36_lcmd = json.loads((WAVE36_WORK / "kernel/link-command.json").read_text())
    w36_audit = json.loads(WAVE36_AUDIT.read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    pcie_arg = next(s for s in w36_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    gpu_arg = next(s for s in w36_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    rtc_arg = next(s for s in w36_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])

    # ------------------------------------------------------------------
    # Step 1: Rebuild EldenWifiNet17.late.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    new_net17_obj = build_wifi_net17_late(OUT)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    assert b"kEvRssiChanged" in (OUT / "EldenWifiNet17.cpp").read_bytes(), "Missing kEvRssiChanged in EldenWifiNet17.cpp"
    new_net17_sha = sha_file(new_net17_obj)

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w37s1", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w37s1", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (Net17 kEvRssiChanged, 0 FP/SIMD): {new_net17_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild libEldenGpu.a (Memory, Cpu, Vm, Submit, UserClient, Publish)
    # ------------------------------------------------------------------
    gpu_drv = WORKTREE / "drivers/EldenGpu"
    gpu_rt_src = load_py_module("elden_gpu_rt_src", gpu_drv / "RuntimeSource.py")
    maint_mod = load_py_module("elden_gpu_maint", gpu_drv / "MaintenanceSource.py")
    submit_mod = load_py_module("elden_gpu_submit", gpu_drv / "SubmitSource.py")
    abi_mod = load_py_module("elden_gpu_abi", gpu_drv / "AbiParitySource.py")

    gpu_src_dir = OUT / "gpu_src"
    gpu_src_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"

    (gpu_src_dir / "NativeAdrenoMemory.h").write_bytes(
        gpu_rt_src.memory_header(
            abi_mod.derive("NativeAdrenoMemory.h", maint_mod.derive("NativeAdrenoMemory.h", read_lf(a740 / "NativeAdrenoMemory.h")))
        )
    )
    (gpu_src_dir / "NativeAdrenoVm.h").write_bytes(
        abi_mod.derive("NativeAdrenoVm.h", maint_mod.derive("NativeAdrenoVm.h", read_lf(a740 / "NativeAdrenoVm.h")))
    )
    sub_cpp_0, sub_h_0 = submit_mod.derive(
        read_lf(a740 / "NativeAdrenoSubmit.cpp"),
        read_lf(a740 / "NativeAdrenoSubmit.h"),
    )
    (gpu_src_dir / "NativeAdrenoSubmit.h").write_bytes(abi_mod.derive("NativeAdrenoSubmit.h", sub_h_0))
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_src_dir / hname).write_bytes(abi_mod.derive(hname, read_lf(a740 / hname)))
    abi_mod.copy_additive_headers(gpu_src_dir)

    (gpu_src_dir / "NativeAdrenoMemory.cpp").write_bytes(
        abi_mod.derive("NativeAdrenoMemory.cpp", maint_mod.derive("NativeAdrenoMemory.cpp", gpu_rt_src.memory(read_lf(a740 / "NativeAdrenoMemory.cpp"))))
    )
    (gpu_src_dir / "NativeAdrenoCpu.cpp").write_bytes(
        abi_mod.derive("NativeAdrenoCpu.cpp", read_lf(a740 / "NativeAdrenoCpu.cpp"))
    )
    (gpu_src_dir / "NativeAdrenoVm.cpp").write_bytes(
        b'#include "NativeAdrenoMemory.h"\n'
        + abi_mod.derive("NativeAdrenoVm.cpp", maint_mod.derive("NativeAdrenoVm.cpp", read_lf(a740 / "NativeAdrenoVm.cpp")))
    )
    (gpu_src_dir / "NativeAdrenoSubmit.cpp").write_bytes(
        b'#include "NativeAdrenoMemory.h"\n'
        + abi_mod.derive("NativeAdrenoSubmit.cpp", sub_cpp_0)
    )
    (gpu_src_dir / "NativeAdrenoUserClient.cpp").write_bytes(
        b'#include "NativeAdrenoMemory.h"\n'
        + abi_mod.derive("NativeAdrenoUserClient.cpp", read_lf(a740 / "NativeAdrenoUserClient.cpp"))
    )
    (gpu_src_dir / "NativeAdrenoPublish.cpp").write_bytes(
        b'#include "NativeAdrenoMemory.h"\n'
        + abi_mod.derive("NativeAdrenoPublish.cpp", maint_mod.derive("NativeAdrenoPublish.cpp", gpu_rt_src.publisher(read_lf(a740 / "NativeAdrenoPublish.cpp"))))
    )

    gpu_inc = [
        gpu_src_dir,
        gpu_drv,
        gpu_drv / "upstream",
        a740,
        RESEARCH / "ArmSmmu4K-night",
        RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830",
        RESEARCH / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    gpu_rebuilt = {}
    for base_name in (
        "NativeAdrenoMemory",
        "NativeAdrenoCpu",
        "NativeAdrenoVm",
        "NativeAdrenoSubmit",
        "NativeAdrenoUserClient",
        "NativeAdrenoPublish",
    ):
        obj_name = f"{base_name}.o"
        new_obj = OUT / obj_name
        old_obj = OUT / f"{obj_name}.old"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), obj_name]))
        compile_cxx_cc1(
            BASE_NATIVE, "/NativeLegacyDisplay.cpp",
            gpu_src_dir / f"{base_name}.cpp", new_obj,
            gpu_inc, OUT, f"gpu-{base_name.lower()}-w37s1", after_includes=gpu_after,
        )
        assert sections(new_obj).get("__DATA/__mod_init_func") == sections(old_obj).get("__DATA/__mod_init_func"), (
            f"__mod_init_func changed in {obj_name}"
        )
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        gpu_rebuilt[obj_name] = (new_obj, sha_file(new_obj))

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract-w37s1", OUT, cwd=gpu_ar_dir)
    for obj_name, (obj_path, _) in gpu_rebuilt.items():
        shutil.copy2(obj_path, gpu_ar_dir / obj_name)
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar-w37s1", OUT, cwd=gpu_ar_dir)
    print("[OK] Step 2: libEldenGpu.a rebuilt (6 objects, 0 FP/SIMD, 0 new mod_init)")

    # ------------------------------------------------------------------
    # Step 3: Rebuild libEldenRtc.a (Native.o)
    # ------------------------------------------------------------------
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract-w37s1", OUT, cwd=rtc_ar_dir)
    old_rtc_obj = OUT / "EldenRtc_Native.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_rtc_obj)
    new_rtc_obj = rtc_ar_dir / "Native.o"
    rtc_incs = [
        WORKTREE / "drivers/EldenRtc",
        WORKTREE / "drivers/EldenMic",
        WORKTREE / "drivers/EldenNvt36536",
        WORKTREE / "drivers/EldenPen",
        WORKTREE / "drivers/EldenStorage",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "drivers/EldenHaptics",
        WORKTREE / "drivers/EldenAudio",
        WORKTREE / "drivers/EldenAppleIdCompat",
    ]
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        WORKTREE / "drivers/EldenRtc/Native.cpp", new_rtc_obj,
        rtc_incs, OUT, "rtc-native-w37s1",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_rtc_obj, "EldenRtc/Native.o")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar-w37s1", OUT, cwd=rtc_ar_dir)
    print(f"[OK] Step 3: libEldenRtc.a rebuilt (0 FP/SIMD): Native.o={sha_file(new_rtc_obj)[:12]}")

    # ------------------------------------------------------------------
    # Step 4: Rebuild kern_exec.o from patches/xnu/EldenWatchdogPolicy.inc
    # ------------------------------------------------------------------
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    git_wd = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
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

    fl_idx = w36_lcmd.index("-filelist")
    w36_fl_lines = Path(w36_lcmd[fl_idx + 1]).read_text().splitlines()
    old_ke_obj = Path(next(line for line in w36_fl_lines if line.endswith("/kern_exec.o")))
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
    run(ke_cmd, "compile-kern-exec-w37s1", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    assert b"ELDEN_TIMED_CACHE" in new_ke_obj.read_bytes(), "Missing ELDEN_TIMED_CACHE in kern_exec.o"
    print(f"[OK] Step 4: kern_exec.o rebuilt (ELDEN_TIMED_CACHE, 0 FP/SIMD): {sha_file(new_ke_obj)[:12]}")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry -> ADT -> Trustcache -> AVB
    # ------------------------------------------------------------------
    replaced_ke = 0
    new_fl_lines = []
    for line in w36_fl_lines:
        if line.endswith("/kern_exec.o"):
            new_fl_lines.append(str(new_ke_obj))
            replaced_ke += 1
        else:
            new_fl_lines.append(line)
    assert replaced_ke == 1
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w36_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        elif s == gpu_arg:
            lcmd.append(f"-Wl,-force_load,{new_gpu_ar}")
        elif s == rtc_arg:
            lcmd.append(f"-Wl,-force_load,{new_rtc_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w37s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE36_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym}!"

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
    run(pre, "prelink-w37s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w37s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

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
    assert adt_sha == w36_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w36_audit['adt_sha256']}"

    bluetool_bytes = BLUETOOL_PATH.read_bytes()
    bluetool_cdhash = macho_cdhash(bluetool_bytes).hex()
    if bytes.fromhex(bluetool_cdhash) not in trust_bytes:
        trust_bytes = append_cdhashes(trust_bytes, [bluetool_cdhash])
    assert bytes.fromhex(bluetool_cdhash) in trust_bytes

    rot_trust = json.loads((ROT_W37S1_DIR / "trust.json").read_text(encoding="utf-8"))
    rot_cdhash = rot_trust["cdhash"]
    bundle_cdhash = macho_cdhash((ROT_W37S1_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal").read_bytes()).hex()
    assert rot_cdhash == bundle_cdhash, f"CDHash mismatch: trust.json={rot_cdhash} vs bundle={bundle_cdhash}"
    if bytes.fromhex(rot_cdhash) not in trust_bytes:
        trust_bytes = append_cdhashes(trust_bytes, [rot_cdhash])
    assert bytes.fromhex(rot_cdhash) in trust_bytes
    gpuaddon_bytes = replace_bundle_in_ngpuadd2(
        w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon"),
        ROT_W37S1_DIR,
    )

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
    trim_w37 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w37]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    kept = [t for t in kept if t.partition("=")[0] != "eca"]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ])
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
        "wave": "wave37s1-human-feedback",
        "baseline_wave": "wave36r3-adsp-smmu-mute (2dd2cae)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "rot_bundle_cdhash": rot_cdhash,
        "bluetool_cdhash": bluetool_cdhash,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 37s1 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B")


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
