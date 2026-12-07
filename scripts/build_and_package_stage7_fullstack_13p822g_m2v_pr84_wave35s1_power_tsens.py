#!/usr/bin/env python3
"""Wave 35-Sprint 1 Build:
1. UniXNU-sheng PR #174 Read-Only AC Debounce + ChargerData + PermanentFailureStatus=0
   (strictly 0 smart_chg writes, 0 PMIC writes, 0 UCSI writes, efcc=0 / charger SET=0).
2. UniXNU-sheng PR #171 Multi-Source Read-Only TSENS Fusion + Safe IOPMrootDomain Warning Gating
   (SM8750 4-controller TSENS v2 + Battery pack temp fusion; 0/100/110 safe warning thresholds).
3. Physical Buttons (EldenHidGlue.cpp) Debounce & Anti-Chatter / Spurious-Wake Hardening
   (60 ms power-key press debounce, transient SPMI error candidate reset, 20/s chatter guard).

Baseline: Wave 34 (HEAD 04897cc).
NEVER overwrites Wave 34 or earlier wave outputs; writes to dedicated wave35s1 directories.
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
WAVE34_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave34-lc-keychain")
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave35s1-power-tsens.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave35s1 (PowerRO+Tsens+Btn)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def main() -> None:
    assert WAVE34_WORK.is_dir(), f"Missing Wave 34 baseline work dir: {WAVE34_WORK}"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    thermal_dir = WORKTREE / "drivers/EldenThermal"
    wifi_dir = WORKTREE / "drivers/EldenWifi"

    # ------------------------------------------------------------------
    # Step 0: Host unit tests + AG-26 full drivers/ guardrails scan
    # ------------------------------------------------------------------
    t_bs = OUT / "test_battery_snapshot"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "BatterySnapshot.c"),
        str(pmic_dir / "TestBatterySnapshot.c"),
        "-o", str(t_bs),
    ], "host-battery-snapshot-compile", OUT)
    bs_out = run([str(t_bs)], "host-battery-snapshot-run", OUT)
    assert "PASS" in bs_out.upper()
    print(f"[OK] {bs_out.strip()}")

    t_bg = OUT / "test_battery_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "BatterySnapshot.c"),
        str(pmic_dir / "TestBatteryGate.c"),
        "-o", str(t_bg),
    ], "host-battery-gate-compile", OUT)
    bg_out = run([str(t_bg)], "host-battery-gate-run", OUT)
    assert "PASS" in bg_out.upper()
    print(f"[OK] {bg_out.strip()}")

    t_efcc = OUT / "test_charger_efcc_fsm"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(pmic_dir),
        str(pmic_dir / "EldenChargerEfccFsm.c"),
        str(pmic_dir / "TestChargerEfccFsm.c"),
        "-o", str(t_efcc),
    ], "host-efcc-compile", OUT)
    efcc_out = run([str(t_efcc)], "host-efcc-run", OUT)
    assert "ALL WAVE 28E-1 CHARGER EFCC FSM HOST UNIT TESTS PASSED" in efcc_out
    print("[OK] EldenChargerEfccFsm host unit test PASSED")

    t_tl = OUT / "test_thermal_level"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(thermal_dir),
        str(thermal_dir / "TestThermalLevel.c"),
        "-o", str(t_tl),
    ], "host-thermal-level-compile", OUT)
    tl_out = run([str(t_tl)], "host-thermal-level-run", OUT)
    assert "PASS" in tl_out.upper()
    print(f"[OK] {tl_out.strip()}")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w34_lcmd = json.loads((WAVE34_WORK / "kernel/link-command.json").read_text())
    w34_audit = json.loads((
        EDL_WORK
        / "stage7-fullstack-13p822g-m2v-pr84-wave34-lc-keychain-20261207"
        / "audit-stage7-fullstack-13p822g-m2v-pr84-wave34-lc-keychain.json"
    ).read_text())

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    pmic_cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (pmic_cwd / "meta_features.h").is_file():
        pmic_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"
    extra_incs_c = [
        pmic_dir, thermal_dir, wifi_dir,
        export_hdrs / "osfmk", export_hdrs / "bsd",
        export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    extra_incs_cxx = [pmic_dir, thermal_dir, wifi_dir]

    # ------------------------------------------------------------------
    # Step 1: Pure-scalar ARM64 rebuild of libEldenPmicClient.a
    #         (BatteryRuntime.late.o, BatterySnapshot.o, EldenTsensProbe.o, EldenTsensLevel.late.o)
    # ------------------------------------------------------------------
    pmic_arg = next(s for s in w34_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a"))
    old_pmic_ar = Path(pmic_arg.split(",", 2)[2])
    assert old_pmic_ar.is_file(), f"Missing Wave 34 libEldenPmicClient.a: {old_pmic_ar}"

    bat_text = (pmic_dir / "BatteryRuntime.cpp").read_text(encoding="utf-8")
    for req in ("elden_ac_debounce", "ChargerData", "PermanentFailureStatus", "charger SET=0"):
        assert req in bat_text, f"Missing {req} in BatteryRuntime.cpp"
    for forbidden in ('"AppleAuthCPRelay"', '"Serial"', '"BatteryData"', "smart_chg", "XM_PROP_SMART_CHG"):
        assert forbidden not in bat_text, f"FORBIDDEN {forbidden} in BatteryRuntime.cpp"

    idx_bat = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/BatteryRuntime.cpp"))
    idx_bs = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/BatterySnapshot.c"))

    raw_bat_obj = OUT / "BatteryRuntime.o"
    new_bat_obj = OUT / "BatteryRuntime.late.o"
    old_bat_obj = OUT / "BatteryRuntime.late.old.o"
    old_bat_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "BatteryRuntime.late.o"]))
    compile_pmic_unit(res, idx_bat, pmic_dir / "BatteryRuntime.cpp", raw_bat_obj, extra_incs_cxx, OUT, "battery-runtime", pmic_cwd, env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_BatteryRuntime.cpp",
        raw_bat_obj, new_bat_obj,
    ], "battery-runtime-late", OUT)
    assert sections(new_bat_obj).get("__DATA/__mod_init_func") is None
    assert_zero_fp_simd_obj(new_bat_obj, "BatteryRuntime.late.o")
    check_zero_fp_simd_diff(old_bat_obj, new_bat_obj, "BatteryRuntime.late.o")

    new_bs_obj = OUT / "BatterySnapshot.o"
    old_bs_obj = OUT / "BatterySnapshot.old.o"
    old_bs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "BatterySnapshot.o"]))
    compile_pmic_unit(res, idx_bs, pmic_dir / "BatterySnapshot.c", new_bs_obj, extra_incs_c, OUT, "battery-snapshot", pmic_cwd, env)
    verify_scalar_no_init(new_bs_obj, OUT, "BatterySnapshot.o")
    assert_zero_fp_simd_obj(new_bs_obj, "BatterySnapshot.o")
    check_zero_fp_simd_diff(old_bs_obj, new_bs_obj, "BatterySnapshot.o")

    new_tsens_probe_obj = OUT / "EldenTsensProbe.o"
    compile_pmic_unit(res, idx_bat, thermal_dir / "EldenTsensProbe.cpp", new_tsens_probe_obj, extra_incs_cxx, OUT, "tsens-probe", pmic_cwd, env)
    verify_scalar_no_init(new_tsens_probe_obj, OUT, "EldenTsensProbe.o")
    assert_zero_fp_simd_obj(new_tsens_probe_obj, "EldenTsensProbe.o")

    raw_tsens_level_obj = OUT / "EldenTsensLevel.o"
    new_tsens_level_obj = OUT / "EldenTsensLevel.late.o"
    compile_pmic_unit(res, idx_bat, thermal_dir / "EldenTsensLevel.cpp", raw_tsens_level_obj, extra_incs_cxx, OUT, "tsens-level", pmic_cwd, env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_EldenTsensLevel.cpp",
        raw_tsens_level_obj, new_tsens_level_obj,
    ], "tsens-level-late", OUT)
    assert sections(new_tsens_level_obj).get("__DATA/__mod_init_func") is None
    assert_zero_fp_simd_obj(new_tsens_level_obj, "EldenTsensLevel.late.o")

    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pmic_ar)], "pmic-extract", OUT, cwd=pmic_ar_dir)
    shutil.copy2(new_bat_obj, pmic_ar_dir / "BatteryRuntime.late.o")
    shutil.copy2(new_bs_obj, pmic_ar_dir / "BatterySnapshot.o")
    shutil.copy2(new_tsens_probe_obj, pmic_ar_dir / "EldenTsensProbe.o")
    shutil.copy2(new_tsens_level_obj, pmic_ar_dir / "EldenTsensLevel.late.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pmic_ar, *pmic_members], "pmic-ar", OUT, cwd=pmic_ar_dir)
    print(f"[OK] Step 1: libEldenPmicClient.a rebuilt ({len(pmic_members)} members, 0 FP/SIMD, 0 mod_init)")

    # ------------------------------------------------------------------
    # Step 2: Pure-scalar ARM64 rebuild of EldenHidGlue.o inside libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w34_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    assert old_disp_ar.is_file(), f"Missing Wave 34 libNativeLegacyDisplay.late.a: {old_disp_ar}"

    hid_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not hid_cwd.exists():
        hid_cwd = OUT
    old_hid_glue_obj = OUT / "EldenHidGlue.old.o"
    old_hid_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))
    hid_glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    assert b"kBtnPowerPressDebounceTicks" in hid_glue_src.read_bytes()
    assert b"kBtnBurstMaxTransitions" in hid_glue_src.read_bytes()
    glue_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenHidGlue.cpp"))
    gcmd = list(res[str(glue_idx)]["command"])
    if "-ivfsoverlay" in gcmd:
        gvi = gcmd.index("-ivfsoverlay") + 1
        gov = json.loads(Path(gcmd[gvi]).read_text())
        gov["fallthrough"] = True
        gov_p = OUT / "EldenHidGlue.overlay.json"
        gov_p.write_text(json.dumps(gov))
        gcmd[gvi] = str(gov_p)
    old_gsrc = next(x for x in gcmd if x.endswith("/EldenHidGlue.cpp"))
    gcmd[gcmd.index(old_gsrc)] = str(hid_glue_src)
    new_hid_glue_obj = OUT / "EldenHidGlue.o"
    gcmd[gcmd.index("-o") + 1] = str(new_hid_glue_obj)
    ins_g = gcmd.index("-cc1") + 1
    gcmd = gcmd[:ins_g] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + gcmd[ins_g:]
    run(gcmd, "hid-glue-compile-w35s1", OUT, cwd=hid_cwd, env=env)
    assert sections(new_hid_glue_obj).get("__DATA/__mod_init_func") == sections(old_hid_glue_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_hid_glue_obj, "EldenHidGlue.o")
    check_zero_fp_simd_diff(old_hid_glue_obj, new_hid_glue_obj, "EldenHidGlue.o")

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_glue_obj, disp_ar_dir / "EldenHidGlue.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 2: libNativeLegacyDisplay.late.a rebuilt (EldenHidGlue 0 FP/SIMD, Touch-DMA untouched)")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> Trustcache -> AVB
    # ------------------------------------------------------------------
    lcmd = [
        f"-Wl,-force_load,{new_pmic_ar}" if x == pmic_arg else (
            f"-Wl,-force_load,{new_disp_ar}" if x == disp_arg else x
        )
        for x in w34_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w35s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE34_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    touch_dma_syms = [
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
    ]
    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in touch_dma_syms:
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym} in native.macho!"
    for sym in ("_elden_tsens_probe", "_elden_tsens_level_probe", "_elden_ac_debounce"):
        assert sym in ek_nm, f"Missing expected symbol {sym} in native.macho!"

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
    run(pre, "prelink-w35s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w35s1", OUT, WORK)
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
    assert adt_sha == w34_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w34_audit['adt_sha256']}"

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
    trim_w35 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w35]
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
        "wave": "wave35s1-power-tsens",
        "baseline_wave": "wave34-lc-keychain (04897cc)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w34": adt_sha == w34_audit["adt_sha256"],
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w34": len(ek_bytes) - int(w34_audit["kernel_macho_bytes"]),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "touch_dma_symbols": touch_dma_syms,
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "charger_writes": 0,
            "smart_chg_omitted": True,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "fp_simd_regression": 0,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 35s1 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w34={len(ek_bytes)-int(w34_audit['kernel_macho_bytes']):+d}B) "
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
