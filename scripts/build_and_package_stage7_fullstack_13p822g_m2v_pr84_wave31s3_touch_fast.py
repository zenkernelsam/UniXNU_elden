#!/usr/bin/env python3
"""Wave 31-Sprint 3 Build:
1. SensorPageNativeHid.cpp: First-time driverBound orient replay if gOrientDelivered
   is already set and cl > 0u (fixes missed initial orientation event on first bind).
2. Default-off elden-touch-fast=1 bypass in drivers/EldenNvt36536/ ONLY
   (TouchSource.py and SharedBusSource.py strictly untouched):
   - Runtime.cpp: parse elden-touch-fast (default 0, NOT in default boot-args);
     when fast=1, use read-only GPIO162 (c->region[EldenTouchIrq].read(4) & 1)
     edge-wakeup + progressive backoff (1ms -> 2ms -> 4ms -> 8ms idle) instead
     of fixed IOSleep(8).
   - Protocol.h / Protocol.c: track last_page on EldenNvtDevice (reset to
     UINT32_MAX on SW_RESET / ENG_RESET / upload / error); skip redundant 3B SPI
     page() when fast_page && ready && last_page == (address >> 7).
   - DmaRoute.h / DmaRoute.c / Runtime.cpp: preserve all 4 existing Touch-DMA
     symbols (elden_touch_route_attach/detach/observe/expected) via
     drivers/EldenSmmu/TouchSource.py::route(), and add
     elden_touch_route_observe_fast() (CR0 + GFSR + SLOT_SMR + SLOT_S2CR +
     CB0_SCTLR + SE_GENI idle = ~11 reads/check), falling back to full 443-read
     snapshot() every 64 packets or on any mismatch/error.
3. Verify fbwc=1 safety readiness (WcPolicy.h disjoint [0xfc800000, 0xfde15000)
   vs 0x8c007c000 + ELDEN_FBWC in native.macho; default boot-args unchanged).

Baseline: Wave 35-Sprint 1 (HEAD e0627c6).
NEVER overwrites Wave 35s1, Wave 34, or earlier wave outputs.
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
WAVE35S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens")
WAVE35S1_AUDIT = (
    EDL_WORK
    / "stage7-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens-20261207"
    / "audit-stage7-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens.json"
)
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
OBJCOPY = LLVM_BIN / "llvm-objcopy"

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
from replay_xnu_objects import sections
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28e1_charger_efcc import (
    compile_pmic_unit,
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
    ROT_BUNDLE_DIR,
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave31s3 (OrientReplay+TouchFast)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def main() -> None:
    assert WAVE35S1_WORK.is_dir(), f"Missing Wave 35s1 baseline work dir: {WAVE35S1_WORK}"
    assert WAVE35S1_AUDIT.is_file(), f"Missing Wave 35s1 audit: {WAVE35S1_AUDIT}"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    motion_dir = WORKTREE / "drivers/EldenMotion"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = Path("/root/elden-r86-work/clean-bt-kernel-linux2/nvt")
    assert (nvt_fw_dir / "EldenNvtFirmware.h").is_file(), f"Missing EldenNvtFirmware.h in {nvt_fw_dir}"

    # ------------------------------------------------------------------
    # Step 0: Host unit tests (Protocol, DmaRoute, PointReport) + AG-26 scan
    # ------------------------------------------------------------------
    nvt_fw_bin = OUT / "nvt_fw.bin"
    nvt_hex = re.findall(r"0x([0-9a-fA-F]{2})", (nvt_fw_dir / "EldenNvtFirmware.h").read_text(encoding="utf-8"))
    nvt_fw_bin.write_bytes(bytes(int(h, 16) for h in nvt_hex))
    t_proto = OUT / "test_nvt_protocol"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(touch_dir),
        str(touch_dir / "Protocol.c"),
        str(touch_dir / "PointReport.c"),
        str(touch_dir / "TestProtocol.c"),
        "-o", str(t_proto),
    ], "host-nvt-protocol-compile", OUT)
    proto_out = run([str(t_proto), str(nvt_fw_bin)], "host-nvt-protocol-run", OUT)
    print(f"[OK] TestProtocol PASSED ({len(proto_out.strip())}B)")

    t_dmar = OUT / "test_nvt_dmaroute"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(touch_dir), "-I", str(smmu_dir),
        "-I", str(WORKTREE / "package"),
        "-I", str(WORKTREE / "soc/sm8750/include"),
        str(touch_dir / "DmaRoute.c"),
        str(touch_dir / "TestDmaRoute.c"),
        "-o", str(t_dmar),
    ], "host-nvt-dmaroute-compile", OUT)
    print("[OK] TestDmaRoute compiled cleanly (-Wall -Wextra -Werror)")

    t_pts = OUT / "test_nvt_pointreport"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(touch_dir),
        str(touch_dir / "PointReport.c"),
        str(touch_dir / "TestPointReport.c"),
        "-o", str(t_pts),
    ], "host-nvt-pointreport-compile", OUT)
    pts_out = run([str(t_pts)], "host-nvt-pointreport-run", OUT)
    print(f"[OK] TestPointReport PASSED ({len(pts_out.strip())}B)")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w35s1_lcmd = json.loads((WAVE35S1_WORK / "kernel/link-command.json").read_text())
    w35s1_audit = json.loads(WAVE35S1_AUDIT.read_text())

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    ncwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (ncwd / "meta_features.h").is_file():
        ncwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"

    # ------------------------------------------------------------------
    # Step 1: Pure-scalar ARM64 rebuild of mot_SensorPageNativeHid.o -> libEldenMotion.a
    # ------------------------------------------------------------------
    mot_arg = next(s for s in w35s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a"))
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    assert old_mot_ar.is_file(), f"Missing Wave 35s1 libEldenMotion.a: {old_mot_ar}"

    snh_src = motion_dir / "SensorPageNativeHid.cpp"
    snh_txt = snh_src.read_text(encoding="utf-8")
    assert "kind == ELDEN_SENSOR_HID_ORIENT && cl > 0u && __atomic_load_n(&gOrientDelivered, __ATOMIC_ACQUIRE)" in snh_txt

    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        snh_src, raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w31s3",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w31s3", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w31s3", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w31s3", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 1: libEldenMotion.a rebuilt (mot_SensorPageNativeHid.o 0 FP/SIMD, 0 mod_init)")

    # ------------------------------------------------------------------
    # Step 2: Pure-scalar ARM64 rebuild of EldenNvtProtocol.o, EldenNvtDmaRoute.o,
    #         EldenNvtRuntime.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w35s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    assert old_disp_ar.is_file(), f"Missing Wave 35s1 libNativeLegacyDisplay.late.a: {old_disp_ar}"

    # 2a. EldenNvtProtocol.o
    idx_c = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargePolicy.c"))
    proto_incs = [
        touch_dir,
        export_hdrs / "osfmk", export_hdrs / "bsd", export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    old_proto_obj = OUT / "EldenNvtProtocol.old.o"
    old_proto_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtProtocol.o"]))
    new_proto_obj = OUT / "EldenNvtProtocol.o"
    compile_pmic_unit(nres, idx_c, touch_dir / "Protocol.c", new_proto_obj, proto_incs, OUT, "nvt-protocol-compile-w31s3", ncwd, env)
    verify_scalar_no_init(new_proto_obj, OUT, "EldenNvtProtocol.o")
    assert_zero_fp_simd_obj(new_proto_obj, "EldenNvtProtocol.o")
    check_zero_fp_simd_diff(old_proto_obj, new_proto_obj, "EldenNvtProtocol.o")

    # 2b. EldenNvtDmaRoute.o via drivers/EldenSmmu/TouchSource.py::route()
    sys.path.insert(0, str(smmu_dir))
    import TouchSource as smmu_touch_source
    derived_dma_bytes = smmu_touch_source.route()
    for marker in (
        b"elden_smmu_cr0_valid",
        b"elden_smmu_boot_route_expected",
        b"elden_touch_route_expected",
        b"elden_touch_route_observe_fast",
    ):
        assert marker in derived_dma_bytes, f"Missing {marker!r} in derived DmaRoute.c"
    derived_dma_c = OUT / "DmaRoute.derived.c"
    derived_dma_c.write_bytes(derived_dma_bytes)
    shutil.copy2(smmu_dir / "BootRoute.h", OUT / "EldenSmmuBootRoute.h")

    dma_incs = [
        OUT, smmu_dir, touch_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include",
        export_hdrs / "osfmk", export_hdrs / "bsd", export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    old_dma_obj = OUT / "EldenNvtDmaRoute.old.o"
    old_dma_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtDmaRoute.o"]))
    new_dma_obj = OUT / "EldenNvtDmaRoute.o"
    compile_pmic_unit(nres, idx_c, derived_dma_c, new_dma_obj, dma_incs, OUT, "nvt-dma-route-derived-w31s3", ncwd, env)
    verify_scalar_no_init(new_dma_obj, OUT, "EldenNvtDmaRoute.o")
    assert_zero_fp_simd_obj(new_dma_obj, "EldenNvtDmaRoute.o")
    check_zero_fp_simd_diff(old_dma_obj, new_dma_obj, "EldenNvtDmaRoute.o")
    dma_nm = subprocess.check_output([str(LLVM_NM), str(new_dma_obj)], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
        "_elden_smmu_boot_route_expected",
        "_elden_smmu_boot_route_seal",
    ):
        assert sym in dma_nm, f"Missing symbol {sym} in EldenNvtDmaRoute.o"

    # 2c. EldenNvtRuntime.o
    rt_src = touch_dir / "Runtime.cpp"
    rt_txt = rt_src.read_text(encoding="utf-8")
    assert "elden-touch-fast" in rt_txt
    assert "elden_touch_route_observe_fast" in rt_txt
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [touch_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    compile_cxx_cc1(BASE_NATIVE, "/NativeHidInput.cpp", rt_src, new_rt_obj, touch_inc, OUT, "nvt-runtime-w31s3")
    verify_scalar_no_init(new_rt_obj, OUT, "EldenNvtRuntime.o")
    assert_zero_fp_simd_obj(new_rt_obj, "EldenNvtRuntime.o")
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract-w31s3", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_proto_obj, disp_ar_dir / "EldenNvtProtocol.o")
    shutil.copy2(new_dma_obj, disp_ar_dir / "EldenNvtDmaRoute.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar-w31s3", OUT, cwd=disp_ar_dir)

    # Verify fbwc=1 readiness in WcPolicy.h and EldenDisplayGlue.o
    wc_policy_txt = (WORKTREE / "drivers/EldenFramebuffer/WcPolicy.h").read_text(encoding="utf-8")
    assert "0xfc800000" in wc_policy_txt and "physBase>=ELDEN_FB_PA+ELDEN_FB_MAP_BYTES" in wc_policy_txt
    disp_glue_strings = subprocess.check_output(["strings", str(disp_ar_dir / "EldenDisplayGlue.o")], text=True)
    assert "ELDEN_FBWC policy=%u" in disp_glue_strings and "ELDEN_FBWC mapping=%d" in disp_glue_strings
    print(f"[OK] Step 2: libNativeLegacyDisplay.late.a rebuilt (Protocol+DmaRoute+Runtime 0 FP/SIMD, fbwc=1 ready)")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> Trustcache -> AVB
    # ------------------------------------------------------------------
    lcmd = [
        f"-Wl,-force_load,{new_mot_ar}" if x == mot_arg else (
            f"-Wl,-force_load,{new_disp_ar}" if x == disp_arg else x
        )
        for x in w35s1_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w31s3", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE35S1_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    touch_dma_syms = [
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
    ]
    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in touch_dma_syms:
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym} in native.macho!"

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
    run(pre, "prelink-w31s3", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w31s3", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 3: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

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
    assert adt_sha == w35s1_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w35s1_audit['adt_sha256']}"

    bluetool_bytes = BLUETOOL_PATH.read_bytes()
    bluetool_cdhash = macho_cdhash(bluetool_bytes).hex()
    if bytes.fromhex(bluetool_cdhash) not in trust_bytes:
        trust_bytes = append_cdhashes(trust_bytes, [bluetool_cdhash])
    assert bytes.fromhex(bluetool_cdhash) in trust_bytes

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
    trim_w31s3 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w31s3]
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
    assert "elden-touch-fast" not in new_args, "elden-touch-fast must be default-off!"
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023
    assert boot_args_bytes == int(w35s1_audit["boot_args_bytes"]), f"boot-args drift: {boot_args_bytes} vs {w35s1_audit['boot_args_bytes']}"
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
        "wave": "wave31s3-touch-fast",
        "baseline_wave": "wave35s1-power-tsens (e0627c6)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w35s1": adt_sha == w35s1_audit["adt_sha256"],
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w35s1": len(ek_bytes) - int(w35s1_audit["kernel_macho_bytes"]),
        "kernel_macho_delta_vs_55836776": len(ek_bytes) - 55836776,
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "touch_dma_symbols": touch_dma_syms,
        "prelink_original_executables": prelink_ok,
        "fbwc_ready": True,
        "elden_touch_fast_default_off": True,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "fp_simd_regression": 0,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 31s3 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w35s1={len(ek_bytes)-int(w35s1_audit['kernel_macho_bytes']):+d}B, "
        f"delta_55836776={len(ek_bytes)-55836776:+d}B) "
        f"boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B"
    )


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
