#!/usr/bin/env python3
"""Wave 31-Sprint 1 Build: Display P0 Zero-Spin Async A2D Present + GPU P0 (PR #35/#34) + libEldenRtc.a Rebase.

Baseline: Wave 30-Sprint 2 (HEAD a961b77, PR #348 hotpath + cshash-native4k-parallel + Debug #1 Ph1 & #4).
NEVER overwrites Wave 30s2 / Wave 30s1 / Wave 29x69 champion outputs; writes to dedicated wave31s1 directories.

Included in Wave 31-Sprint 1:
1. Display P0 Zero-Spin Async A2D Present + Complete Callback:
   - NativeAdrenoRotatePresent.inc: elden_gpu_rotate_present_submit() + elden_gpu_rotate_present_poll()
     eliminating both 200 ms IODelay(10) CPU busy-spins (table_mode_==1 drain & A2D blit wait).
   - NativeLegacyDisplay.cpp: non-blocking A2D submit + GPU IRQ retirement via native_adreno_arm_display_watch /
     fenceWakeSource (with 200 ms safety timeout fallback to CPU copy & gop-async-present=0 kill-switch),
     plus GopFramebuffer-official@d0848aa SupportRelbufInfoCb / collectCompletionReports() weak-imported hook.
2. GPU P0 Leak & WDT Fixes (NativeAdreno PR #35 + #34):
   - AbiParitySource.py (NativeAdrenoPublish.cpp): PR #35 (6ef4b94) unconditional IOMemoryMap::release()
     in AGXDeviceUserClient::dropViews() fixing 100% non-pooled map/ASID leak.
   - SubmitSource.py (NativeAdrenoSubmit.cpp) + AbiParitySource.py (NativeAdrenoVm.cpp): PR #34 (8afde5b)
     bounding snapshot() IB1/IB2 scan to 16384 dwords / 50 ms wall time + O(S+N) peekWords span cursor.
3. libEldenRtc.a Single Rebase (drivers/EldenRtc/Native.cpp):
   - Rebuilds Native.o into libEldenRtc.a, absorbing Wave 31c-Prep (EldenTouchFilter165Hz / EldenStylusPalmBle /
     EldenSleepDtwRtc 320Hz/us parameterization) and Wave 36d-Prep silent safety base (default attended=0,
     audio_out=0, max_gain=[0,0], zero sound/vibration).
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
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
WAVE30S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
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
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave31s1-disp-gpu-p0.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave31s1 (DispZeroSpin+GpuP0+RtcRebase)"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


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

    # Load Wave 30s2 link command & audit baseline
    w30s2_lcmd = json.loads((WAVE30S2_WORK / "kernel/link-command.json").read_text())
    w30s2_audit = json.loads((
        EDL_WORK
        / "stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug-20261207"
        / "audit-stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug.json"
    ).read_text())

    disp_arg = next(s for s in w30s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    gpu_arg = next(s for s in w30s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    rtc_arg = next(s for s in w30s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # ------------------------------------------------------------------
    # Step 1: Rebuild libNativeLegacyDisplay.late.a (Display P0 Zero-Spin + RelbufInfo)
    # ------------------------------------------------------------------
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(res[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT
    run(dcmd, "display-native-compile-w31s1", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late-w31s1", OUT)
    verify_scalar_no_init(new_disp_obj, OUT, "NativeLegacyDisplay.late.o")
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_raw = new_disp_obj.read_bytes()
    for m in (b"IOMFBNumLayers", b"SupportRelbufInfoCb", b"gop-async-present", b"ELDEN_DISPLAY_ASYNC_PRESENT"):
        assert m in disp_raw, f"Missing marker {m!r} in NativeLegacyDisplay.late.o"
    new_disp_sha = sha_file(new_disp_obj)

    disp_ar_dir = OUT / "disp_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract-w31s1", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    dma_nm = subprocess.check_output([str(LLVM_NM), str(disp_ar_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar-w31s1", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 1: libNativeLegacyDisplay.late.a rebuilt (Async A2D + RelbufInfo, 0 FP/SIMD, Touch DMA intact): {new_disp_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild libEldenGpu.a (Async A2D Present + PR #35 dropViews + PR #34 snapshot/peekWords)
    # ------------------------------------------------------------------
    gpu_drv = WORKTREE / "drivers/EldenGpu"
    gpu_rt_src = load_py_module("elden_gpu_rt_src", gpu_drv / "RuntimeSource.py")
    maint_mod = load_py_module("elden_gpu_maint", gpu_drv / "MaintenanceSource.py")
    submit_mod = load_py_module("elden_gpu_submit", gpu_drv / "SubmitSource.py")
    abi_mod = load_py_module("elden_gpu_abi", gpu_drv / "AbiParitySource.py")

    gpu_src_dir = OUT / "gpu_src"
    gpu_src_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    def read_lf(p: Path) -> bytes:
        return p.read_bytes().replace(b"\r\n", b"\n")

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

    # 2a. NativeAdrenoPublish.cpp (PR #35 dropViews + Wave 31s1 Async A2D Present)
    base_pub_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", gpu_rt_src.publisher(read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    assert b"map->release();" in base_pub_bytes, "PR #35 dropViews map->release() missing!"
    assert b"elden_gpu_rotate_present_submit" in base_pub_bytes, "Async A2D present submit missing!"
    assert b"elden_gpu_rotate_present_poll" in base_pub_bytes, "Async A2D present poll missing!"
    (gpu_src_dir / "NativeAdrenoPublish.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)

    # 2b. NativeAdrenoSubmit.cpp (PR #34 16384 dwords / 50 ms snapshot scan bound)
    derived_sub_cpp = abi_mod.derive("NativeAdrenoSubmit.cpp", sub_cpp_0)
    assert b"kSnapshotMaxScanDwords=16384u" in derived_sub_cpp, "PR #34 kSnapshotMaxScanDwords missing!"
    assert b"kSnapshotMaxScanUs=50000ull" in derived_sub_cpp, "PR #34 kSnapshotMaxScanUs missing!"
    (gpu_src_dir / "NativeAdrenoSubmit.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + derived_sub_cpp)

    # 2c. NativeAdrenoVm.cpp (PR #34 O(S+N) peekWords span cursor)
    derived_vm_cpp = abi_mod.derive("NativeAdrenoVm.cpp", maint_mod.derive("NativeAdrenoVm.cpp", read_lf(a740 / "NativeAdrenoVm.cpp")))
    assert b"while(sj<nspans && pos>=spans[sj].offset+spans[sj].bytes)++sj;" in derived_vm_cpp, "PR #34 peekWords cursor missing!"
    (gpu_src_dir / "NativeAdrenoVm.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + derived_vm_cpp)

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
    for obj_name, src_name, tag in [
        ("NativeAdrenoPublish.o", "NativeAdrenoPublish.cpp", "gpu-publish-w31s1"),
        ("NativeAdrenoSubmit.o", "NativeAdrenoSubmit.cpp", "gpu-submit-w31s1"),
        ("NativeAdrenoVm.o", "NativeAdrenoVm.cpp", "gpu-vm-w31s1"),
    ]:
        new_obj = OUT / obj_name
        old_obj = OUT / f"{obj_name}.old"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), obj_name]))
        compile_cxx_cc1(
            BASE_NATIVE, "/NativeLegacyDisplay.cpp",
            gpu_src_dir / src_name, new_obj,
            gpu_inc, OUT, tag, after_includes=gpu_after,
        )
        assert sections(new_obj).get("__DATA/__mod_init_func") == sections(old_obj).get("__DATA/__mod_init_func"), (
            f"__mod_init_func changed in {obj_name}"
        )
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        gpu_rebuilt[obj_name] = (new_obj, sha_file(new_obj))

    pub_nm = subprocess.check_output([str(LLVM_NM), str(gpu_rebuilt["NativeAdrenoPublish.o"][0])], text=True)
    for sym in ("_elden_gpu_rotate_present_submit", "_elden_gpu_rotate_present_poll"):
        assert sym in pub_nm, f"Missing exported symbol {sym} in NativeAdrenoPublish.o"

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract-w31s1", OUT, cwd=gpu_ar_dir)
    for obj_name, (obj_path, _) in gpu_rebuilt.items():
        shutil.copy2(obj_path, gpu_ar_dir / obj_name)
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar-w31s1", OUT, cwd=gpu_ar_dir)
    print(
        f"[OK] Step 2: libEldenGpu.a rebuilt (Async A2D + PR#35 + PR#34, 0 FP/SIMD): "
        f"Publish={gpu_rebuilt['NativeAdrenoPublish.o'][1][:12]} "
        f"Submit={gpu_rebuilt['NativeAdrenoSubmit.o'][1][:12]} "
        f"Vm={gpu_rebuilt['NativeAdrenoVm.o'][1][:12]}"
    )

    # ------------------------------------------------------------------
    # Step 3: Rebuild libEldenRtc.a (Native.o: Wave 31c-Prep + Wave 36d-Prep silent safety base)
    # ------------------------------------------------------------------
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract-w31s1", OUT, cwd=rtc_ar_dir)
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
        BASE_NATIVE,
        "/NativeHidInput.cpp",
        WORKTREE / "drivers/EldenRtc/Native.cpp",
        new_rtc_obj,
        rtc_incs,
        OUT,
        "rtc-native-w31s1",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_rtc_obj, "EldenRtc/Native.o")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_raw = new_rtc_obj.read_bytes()
    for m in (
        b"ELDEN_AUDIO_SAFETY_GATE ok=%u audio_out=%u attended_unlock=%u clamp_db_minus30=%u pcm_max_abs=%u pa_gain_mb=%d pa_atten_half_db=%u dc_guard_ok=%u kill_switch_ok=%u hw_pa_ready=%u hw_writes=0",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"elden-haptics-attended",
        b"elden-audio-attended",
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_WCD9395_MIC_RO ok=%u",
    ):
        assert m in rtc_raw, f"Missing marker {m!r} in EldenRtc/Native.o"
    new_rtc_sha = sha_file(new_rtc_obj)
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    assert rtc_members == ["Core.o", "Native.o", "Owner.o", "Spmi.o"]
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar-w31s1", OUT, cwd=rtc_ar_dir)
    print(f"[OK] Step 3: libEldenRtc.a rebuilt (Wave 31c-Prep + Wave 36d-Prep silent base, 0 FP/SIMD): Native.o={new_rtc_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    lcmd = []
    for s in w30s2_lcmd:
        if s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif s == gpu_arg:
            lcmd.append(f"-Wl,-force_load,{new_gpu_ar}")
        elif s == rtc_arg:
            lcmd.append(f"-Wl,-force_load,{new_rtc_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w31s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE30S2_WORK / "kernel/native.macho")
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
    run(pre, "prelink-w31s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w31s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # Package FAT16 + gzip + AVB (preserving exact Wave 30s2 ADT / trustcache / gpuaddon / boot-args)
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
    assert adt_sha == w30s2_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w30s2_audit['adt_sha256']}"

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
    trim_w28 = set(TRIM_FLAGS) | {"elden-battery-current"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w28]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ])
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
        "wave": "wave31s1-disp-gpu-p0",
        "baseline_wave": "wave30s2-hotpath-debug (a961b77)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w30s2": adt_sha == w30s2_audit["adt_sha256"],
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w30s2": len(ek_bytes) - int(w30s2_audit["kernel_macho_bytes"]),
        "kernel_macho_delta_vs_55771240": len(ek_bytes) - 55771240,
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_objects": {
            "NativeLegacyDisplay.late.o": new_disp_sha,
            "NativeAdrenoPublish.o": gpu_rebuilt["NativeAdrenoPublish.o"][1],
            "NativeAdrenoSubmit.o": gpu_rebuilt["NativeAdrenoSubmit.o"][1],
            "NativeAdrenoVm.o": gpu_rebuilt["NativeAdrenoVm.o"][1],
            "EldenRtc/Native.o": new_rtc_sha,
        },
        "cs_text_fixup_total": 60 + len(W29X6_RULES),
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "merged_patches": [
            "Display P0: non-blocking A2D Present submit + GPU IRQ retirement (elden_gpu_rotate_present_submit/_poll + NativeLegacyDisplay fenceWakeSource, 200ms safety fallback, gop-async-present=0 kill-switch)",
            "Display P0: GopFramebuffer-official@d0848aa SupportRelbufInfoCb / collectCompletionReports weak_import hook (safe on iOS 17.7 21H461 where symbol is absent)",
            "GPU P0: NativeAdreno PR #35 (6ef4b94) dropViews unconditional IOMemoryMap::release()",
            "GPU P0: NativeAdreno PR #34 (8afde5b) snapshot() IB1/IB2 16384 dwords / 50 ms scan bound + O(S+N) peekWords span cursor",
            "RTC Rebase: libEldenRtc.a(Native.o) single rebuild absorbing Wave 31c-Prep (320Hz/us touch/stylus/DTW) + Wave 36d-Prep silent safety base (default attended=0, audio_out=0, max_gain=[0,0])",
        ],
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 31-Sprint 1 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w30s2={len(ek_bytes)-int(w30s2_audit['kernel_macho_bytes']):+d}B, "
        f"delta_55771240={len(ek_bytes)-55771240:+d}B) "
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
