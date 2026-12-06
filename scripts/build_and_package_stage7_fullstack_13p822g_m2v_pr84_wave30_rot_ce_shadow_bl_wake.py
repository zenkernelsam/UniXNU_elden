#!/usr/bin/env python3
"""Wave 30 Build (Auto-Rotation MobileGestalt accel/gyro DT nodes + Wi-Fi 16-ring DP+CE shadow_reg_v3 + Backlight Wake EIO Recovery):
1. Auto-Rotation (EldenMotion):
   - SensorPageNativeHid.cpp: publish /product/accel and /product/gyro (matching proven 21H461 PaganiSensors.cpp:460
     MobileGestalt DT node names instead of "accelerometer"/"gyroscope") before launchd starts.
2. Wi-Fi 2/2 Stability (16-ring shadow_reg_v3):
   - Expands QMI_WLANFW_WLAN_CFG_REQ_V01 shadow_reg_v3_cfg from 9 DP rings to 16 rings (9 DP + 7 CE0..CE4 HP/TP
     0x01b80400..0x01b88400 -> BAR0 0x0920..0x0938), eliminating the CE/MHI 0x3278 window race (win=4000003c / cafecace).
3. Backlight Wake Recovery (EldenBacklight):
   - Aw99706.h/.c: 24-tick wake_grace after 0->nonzero enable so AW99706 boost startup transient open/flags
     does not trigger permanent EldenBlFault (-5).
   - BacklightRuntime.cpp: retry up to 8x on transient non-quarantined EldenBlFault/EldenBlVerify instead of
     permanently setting running=false at level=189.
4. Preserves all Wave 29y/29z verified wins (0px SoftKbd 60+14=74<=96, KeyStore OK, BT On, HD/ROI, Silent baseline).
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
LLVM_AR = LLVM_BIN / "llvm-ar"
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
from replay_xnu_objects import global_symbols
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
    verify_scalar_no_init,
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
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29w_ipad71_keystore_ok import (
    align_adt_keep_ephemeral,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29y_softkbd_aligned_0px import (
    WORK as WAVE29Y_WORK,
    W29Y_RULES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29z_wifi_shadow_rot_fix import (
    patch_wrmb_shadow_v3,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30-rot-ce-shadow-bl-wake")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30-rot-ce-shadow-bl-wake-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30-rot-ce-shadow-bl-wake.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30-rot-ce-shadow-bl-wake.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30 (RotAccelDT+Wifi16Shadow+BlWake)"


def main() -> None:
    print("===================================================================")
    print(" Wave 30: Auto-Rot accel/gyro DT + Wi-Fi 16-ring shadow_v3 + BL Wake")
    print("===================================================================")
    assert len(W29Y_RULES) == 14 and 60 + len(W29Y_RULES) <= 96
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    llvm_env = dict(os.environ)
    llvm_env.pop("SDKROOT", None)

    w29y_lcmd = json.loads((WAVE29Y_WORK / "kernel/link-command.json").read_text())
    pcie_arg = next(s for s in w29y_lcmd if "libEldenPcie.a" in s)
    mot_arg = next(s for s in w29y_lcmd if "libEldenMotion.a" in s)
    bl_arg = next(s for s in w29y_lcmd if "libEldenBacklight.a" in s)
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    old_bl_ar = Path(bl_arg.split(",", 2)[2])

    # Step 1: Rebuild libEldenMotion.a (SensorPageHid.c 2B orient + SensorPageNativeHid.cpp accel/gyro DT nodes)
    motion_dir = WORKTREE / "drivers/EldenMotion"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"

    old_sph_obj = OUT / "mot_SensorPageHid.old.o"
    old_sph_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageHid.o"]))
    new_sph_obj = OUT / "mot_SensorPageHid.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(motion_dir),
        "-c", str(motion_dir / "SensorPageHid.c"),
        "-o", str(new_sph_obj),
    ], "mot-SensorPageHid-w30", OUT, env=llvm_env)
    verify_scalar_no_init(new_sph_obj, OUT, "mot_SensorPageHid.o")
    assert_zero_fp_simd_obj(new_sph_obj, "mot_SensorPageHid.o")
    check_zero_fp_simd_diff(old_sph_obj, new_sph_obj, "mot_SensorPageHid.o")

    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        motion_dir / "SensorPageNativeHid.cpp", raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w30",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w30", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    snh_bytes = new_snh_obj.read_bytes()
    assert b"ashd+2b" in snh_bytes and b"accelerometer" not in snh_bytes
    new_snh_sha = sha_file(new_snh_obj)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w30", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_sph_obj, mot_ar_dir / "mot_SensorPageHid.o")
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w30", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 1 libEldenMotion.a rebuilt (accel/gyro DT + 2B orient, 0 FP/SIMD): snh={new_snh_sha[:12]}")

    # Step 2: Rebuild libEldenPcie.a (16-ring DP+CE shadow_reg_v3)
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    sys.path.insert(0, str(sta_root))
    import StationDiagnosticSource as sta_diag
    import StationWireSource as sta_wire
    import ProfileReadySource as sta_ready
    import StationOemEapolCritical as sta_oem
    import ScanHttDrain as sta_drain

    s1 = sta_diag.source((sta_root / "Station.cpp").read_bytes())
    s2 = sta_wire.station(s1)
    s3 = sta_ready.station(s2)
    assert hashlib.sha256(s3).hexdigest() == sta_oem.READY_SOURCE_SHA
    s4 = sta_oem.station(s3, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=True)
    assert b"kShadowV3[16]" in s4 and b"0x01b80400u" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=True,
    )
    ce_h_derived = sta_oem.ce_header((sta_root.parent / "upstream/WifiCe.h").read_bytes(), shadow_v3=True)
    assert b"0x0920u + 4u * i" in ce_h_derived

    sta_build_dir = OUT / "wifi_station"
    (sta_build_dir / "portable/station/upstream").mkdir(parents=True)
    (sta_build_dir / "portable/upstream").mkdir(parents=True)
    (sta_build_dir / "net/upstream17").mkdir(parents=True)
    shutil.copy2(sta_root / "StationApi.h", sta_build_dir / "portable/station/StationApi.h")
    shutil.copy2(sta_root / "ProfileReady.h", sta_build_dir / "portable/station/ProfileReady.h")
    shutil.copy2(WORKTREE / "drivers/EldenWifi/net/upstream17/nw_abi.h", sta_build_dir / "net/upstream17/nw_abi.h")
    for p in sta_root.parent.glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable" / p.name)
    for p in (sta_root.parent / "upstream").glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable/upstream" / p.name)
    for p in (sta_root / "upstream").glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable/station/upstream" / p.name)
    (sta_build_dir / "portable/station/upstream/WifiDp.h").write_bytes(dp_h_derived)
    (sta_build_dir / "portable/upstream/WifiCe.h").write_bytes(ce_h_derived)
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes()))
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes()))
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes()))
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)

    new_sta_obj = OUT / "Station.o"
    run([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w30", OUT, env=llvm_env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    assert "_elden_wifi_shadow_v3_install" in sta_defs
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_") and n != "_elden_wifi_shadow_v3_install"}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w30", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    wrmb_weak = OUT / "WifiRuntimeMsiBinding.weak.o"
    weaken_macho_defined_symbols(wrmb_orig, wrmb_weak, sta_defs, sta_c_defs)
    patch_wrmb_shadow_v3(wrmb_weak, pcie_ar_dir / "WifiRuntimeMsiBinding.o", OUT)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w30", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 2 libEldenPcie.a rebuilt (16-ring DP+CE shadow_v3, 0 FP/SIMD): sta={new_sta_sha[:12]}")

    # Step 3: Rebuild libEldenBacklight.a (Aw99706.o wake_grace + BacklightRuntime.late.o transient retry)
    bl_dir = OUT / "backlight"
    bl_gen = bl_dir / "gen"
    bl_gen.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location("cam_shared_bus", WORKTREE / "drivers/EldenCamera/SharedBusSource.py")
    sbus_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sbus_mod)
    sbus_data, _ = sbus_mod.derive("pd-power")
    bl_cpp = sbus_data["BacklightRuntime.cpp"]
    bl_cpp = bl_cpp.replace(
        "    volatile unsigned requests=0;\n    EldenBlFade fade={};",
        "    volatile unsigned requests=0;\n    unsigned transientErrors=0;\n    EldenBlFade fade={};",
        1,
    )
    bl_old = (
        '        if(rc){\n'
        '            __atomic_store_n(&self->running,false,__ATOMIC_RELEASE);\n'
        '            self->setProperty("EldenBacklightError",(uint32_t)rc,32);\n'
        '            report("\\nELDEN_BACKLIGHT brightness failed=%d platform=%d quarantine=%u last-confirmed=%u\\n",\n'
        '                rc,self->context->platform.error,self->context->platform.quarantined,self->context->chip.level);return;\n'
        '        }'
    )
    bl_new = (
        '        if(rc){\n'
        '            if(!self->context->platform.quarantined && (rc==EldenBlFault || rc==EldenBlVerify) && self->transientErrors<8u){\n'
        '                ++self->transientErrors;\n'
        '                self->context->chip.failed=false;\n'
        '                self->context->chip.ready=true;\n'
        '                self->context->chip.wake_grace=24u;\n'
        '                report("\\nELDEN_BACKLIGHT wake-retry n=%u rc=%d level=%u last=%u\\n",\n'
        '                    self->transientErrors,rc,level,self->context->chip.level);\n'
        '                self->arm(32);\n'
        '                return;\n'
        '            }\n'
        '            __atomic_store_n(&self->running,false,__ATOMIC_RELEASE);\n'
        '            self->setProperty("EldenBacklightError",(uint32_t)rc,32);\n'
        '            report("\\nELDEN_BACKLIGHT brightness failed=%d platform=%d quarantine=%u last-confirmed=%u\\n",\n'
        '                rc,self->context->platform.error,self->context->platform.quarantined,self->context->chip.level);return;\n'
        '        }\n'
        '        self->transientErrors=0;'
    )
    assert bl_old in bl_cpp, "BacklightRuntime.cpp retry anchor not found"
    sbus_data["BacklightRuntime.cpp"] = bl_cpp.replace(bl_old, bl_new, 1)
    assert "ELDEN_BACKLIGHT wake-retry" in sbus_data["BacklightRuntime.cpp"]
    for fname, content in sbus_data.items():
        (bl_gen / fname).write_text(content, encoding="utf-8")
    bl_incs = [
        bl_gen,
        WORKTREE / "drivers/EldenBacklight",
        WORKTREE / "profiles/v91/sources/backlight",
        WORKTREE / "profiles/v91/sources/backlight-generated",
        WORKTREE / "drivers/EldenPmicGlink",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "package",
        WORKTREE / "soc/sm8750/include",
    ]
    new_aw_obj = bl_dir / "Aw99706.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(WORKTREE / "drivers/EldenBacklight"),
        "-c", str(WORKTREE / "drivers/EldenBacklight/Aw99706.c"),
        "-o", str(new_aw_obj),
    ], "bl-aw99706-w30", bl_dir, env=llvm_env)
    verify_scalar_no_init(new_aw_obj, bl_dir, "Aw99706.o")
    assert_zero_fp_simd_obj(new_aw_obj, "Aw99706.o")

    bl_raw_o = bl_dir / "BacklightRuntime.raw.o"
    bl_late_o = bl_dir / "BacklightRuntime.late.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        bl_gen / "BacklightRuntime.cpp", bl_raw_o,
        bl_incs, bl_dir, "bl-BacklightRuntime-w30",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_BacklightRuntime.cpp",
        bl_raw_o, bl_late_o,
    ], "bl-objcopy-w30", bl_dir)
    verify_scalar_no_init(bl_late_o, bl_dir, "BacklightRuntime.late.o")
    assert_zero_fp_simd_obj(bl_late_o, "BacklightRuntime.late.o")
    assert b"wake-retry" in bl_late_o.read_bytes()

    bl_ar_dir = bl_dir / "ar"
    bl_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bl_ar)], "bl-extract-w30", bl_dir, cwd=bl_ar_dir)
    shutil.copy2(new_aw_obj, bl_ar_dir / "Aw99706.o")
    shutil.copy2(bl_late_o, bl_ar_dir / "BacklightRuntime.late.o")
    bl_members = sorted(p.name for p in bl_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bl_ar = bl_dir / "libEldenBacklight.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bl_ar, *bl_members], "bl-ar-w30", bl_dir, cwd=bl_ar_dir)
    new_bl_sha = sha_file(new_bl_ar)
    print(f"[OK] Step 3 libEldenBacklight.a rebuilt (wake_grace+retry, 0 FP/SIMD): bl={new_bl_sha[:12]}")

    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry -> Aligned ADT + AVB
    swap_map = {
        pcie_arg: f"-Wl,-force_load,{new_pcie_ar}",
        mot_arg: f"-Wl,-force_load,{new_mot_ar}",
        bl_arg: f"-Wl,-force_load,{new_bl_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w29y_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w30", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    nat_bytes = (OUT / "native.macho").read_bytes()
    assert b"dyld_shared_cache_arm64.03,35038c0,80100054,1f2003d5" in nat_bytes
    assert b"ashd+2b" in nat_bytes and b"wake-retry" in nat_bytes
    w30_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 4 native.macho linked & verified (0 new mod_init): {w30_native_sha}")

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
    run(pre, "prelink-w30", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w30", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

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
    adt_bytes = align_adt_keep_ephemeral(orig_adt_bytes)
    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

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
        "wave": "wave30-rot-ce-shadow-bl-wake",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": w30_native_sha,
        "kernel_macho_sha256": ek_sha,
        "mot_SensorPageNativeHid_sha256": new_snh_sha,
        "Station_o_sha256": new_sta_sha,
        "libEldenBacklight_sha256": new_bl_sha,
        "wifi_shadow_v3_count": 16,
        "dt_nodes": ["accel", "gyro"],
        "backlight_wake_grace": 24,
        "cs_text_fixup_total": 60 + len(W29Y_RULES),
        "prelink_original_executables": 30,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 30 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
