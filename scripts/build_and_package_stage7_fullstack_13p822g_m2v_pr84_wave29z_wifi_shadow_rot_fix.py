#!/usr/bin/env python3
"""Wave 29z Build (Wi-Fi P0-4 shadow_reg_v3 + Auto-Rotation 2-byte 21H461 orient + Wave 29y 0px SoftKbd/BT/KeyStoreOK):
1. Wi-Fi P0-4 (shadow_reg_v3):
   - Eliminates UMAC R2 window-switch (0x3278) & UMAC force-wake race on DP ring doorbells
     that caused intermittent TCL_STALL / CEPWR_TX err=cafecace (stage=717 error=-4 failed=704).
   - Enables QMI_WLANFW_WLAN_CFG_REQ_V01 shadow_reg_v3_cfg (9 DP ring HP/TP registers -> BAR0 0x08fc..0x091c).
   - Redirects runtime DP ring doorbell writes in WifiDp.h directly to BAR0 HAL_SHADOW_REG(0..8)
     and flushes posted PCIe TX doorbell via direct BAR0 read (0x08fc) with ZERO 0x3278 window switch.
2. Auto-Rotation (EldenMotion aligned to proven 21H461 PaganiSensors format):
   - kOrientDesc (0x20/0x8a): exact 2-byte Report ID 1 format ({1, 1<<state}, 7x1-bit 0xff0c/0x64..0x6a + 1-bit pad),
     removing the non-standard 0xff00/0x23 timestamp collection.
   - Adds HIDDefaultBehavior="" to IOHIDEventDriver personality and removes 5s fake clear/resend keepalive spam.
3. Preserves all Wave 29y verified wins:
   - 0.0 px Soft Keyboard (60+14=74 <= 96 rules, 0 ADT /chosen/text-fixups edits)
   - KeyStore OK (iPad7,1/J120/2732 + ephemeral-storage=1)
   - Bluetooth On & live (4x bluetoothd patches + 0x2001 BIT(0)|BIT(9) + RPA fallback + 0x200e cancel)
   - ELDEN_FRAME2 v2 HD (952x1520) + 1:1 ROI
   - Silent baseline (audio_out=0, haptics 0/0, efcc=0, charger SET=0)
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
from replay_xnu_objects import global_symbols, sections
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29z-wifi-shadow-rot-fix")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29z-wifi-shadow-rot-fix-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29z-wifi-shadow-rot-fix.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29z-wifi-shadow-rot-fix.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29z (WifiShadowV3+Rot2B+SoftKbd0px)"


def macho_text_file_offset(path: Path) -> int:
    """Return file offset of __TEXT,__text in a 64-bit Mach-O relocatable object."""
    data = path.read_bytes()
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    assert magic == 0xFEEDFACF, f"Not 64-bit Mach-O: {hex(magic)}"
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            nsects = struct.unpack_from("<I", data, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                sectname = data[soff:soff + 16].split(b"\0", 1)[0]
                segname = data[soff + 16:soff + 32].split(b"\0", 1)[0]
                if segname == b"__TEXT" and sectname == b"__text":
                    return struct.unpack_from("<I", data, soff + 48)[0]
                soff += 80
        off += cmdsize
    raise RuntimeError("__TEXT,__text not found")


def patch_wrmb_shadow_v3(src_obj: Path, dst_obj: Path, out_dir: Path) -> None:
    """Enable QMI shadow_reg_v3 in WifiRuntimeMsiBinding.o with exact byte verification:
    - 0xaaa9c: str xzr, [x19, #0x190] -> mov x0, x19
    - 0xaaaa0: str wzr, [x19, #0x198] -> nop
    - 0xdc118: b.ne 0xdc134 -> b 0xdc134
    - redefine _elden_wifi_station_native_start -> _elden_wifi_shadow_v3_install
    """
    text_off = macho_text_file_offset(src_obj)
    buf = bytearray(src_obj.read_bytes())
    patches = [
        (0xaaa9c, bytes.fromhex("7fca00f9"), bytes.fromhex("e00313aa"), "mov x0, x19"),
        (0xaaaa0, bytes.fromhex("7f9a01b9"), bytes.fromhex("1f2003d5"), "nop"),
        (0xdc118, bytes.fromhex("e1000054"), bytes.fromhex("07000014"), "b 0xdc134"),
        # Wave 29x59: match PianoWifi Level 4-5 on SM8750+WCN7861:
        # 1) Never re-enable Endpoint PCIe ASPM in _nwk_ath12k_pci_start (0xd8b20 -> b 0xd8b50)
        # 2) Never advertise unserviced wake_msi=13 in QMI host_cap (0xdd304/0xdd308 -> nop)
        (0xd8b20, bytes.fromhex("88013836"), bytes.fromhex("0c000014"), "b 0xd8b50 (disable endpoint ASPM restore)"),
        (0xdd304, bytes.fromhex("e88f00b9"), bytes.fromhex("1f2003d5"), "nop (omit wake_msi)"),
        (0xdd308, bytes.fromhex("f4230239"), bytes.fromhex("1f2003d5"), "nop (omit wake_msi_valid)"),
    ]
    for vaddr, old_b, new_b, desc in patches:
        foff = text_off + vaddr
        cur = bytes(buf[foff:foff + 4])
        assert cur == old_b, f"WifiRuntimeMsiBinding.o @ {hex(vaddr)} ({desc}): expected {old_b.hex()}, got {cur.hex()}"
        buf[foff:foff + 4] = new_b
    tmp_obj = out_dir / "WifiRuntimeMsiBinding.patched.o"
    tmp_obj.write_bytes(bytes(buf))
    run([
        OBJCOPY,
        "--redefine-sym=_elden_wifi_station_native_start=_elden_wifi_shadow_v3_install",
        tmp_obj,
        dst_obj,
    ], "wrmb-redefine-shadow-v3", out_dir)
    # Disassembly verification
    dis1 = subprocess.check_output([
        str(OBJDUMP), "-dr", "--start-address=0xaaa9c", "--stop-address=0xaaaa8", str(dst_obj)
    ], text=True)
    assert "mov\tx0, x19" in dis1 and "nop" in dis1 and "_elden_wifi_shadow_v3_install" in dis1, dis1
    dis2 = subprocess.check_output([
        str(OBJDUMP), "-dr", "--start-address=0xdc114", "--stop-address=0xdc124", str(dst_obj)
    ], text=True)
    assert "b\t0xdc134" in dis2, dis2
    print("[OK] WifiRuntimeMsiBinding.o patched & disassembly-verified for shadow_reg_v3")


def main() -> None:
    print("===================================================================")
    print(" Wave 29z: Wi-Fi P0-4 shadow_reg_v3 + Auto-Rotation 2-byte orient")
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
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_mot_ar = Path(mot_arg.split(",", 2)[2])

    # Step 1: Rebuild libEldenMotion.a (mot_SensorPageHid.o + mot_SensorPageNativeHid.o)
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
    ], "mot-SensorPageHid-w29z", OUT, env=llvm_env)
    verify_scalar_no_init(new_sph_obj, OUT, "mot_SensorPageHid.o")
    assert_zero_fp_simd_obj(new_sph_obj, "mot_SensorPageHid.o")
    check_zero_fp_simd_diff(old_sph_obj, new_sph_obj, "mot_SensorPageHid.o")
    new_sph_sha = sha_file(new_sph_obj)

    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        motion_dir / "SensorPageNativeHid.cpp", raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w29z",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w29z", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    assert b"ashd+2b" in new_snh_obj.read_bytes()
    new_snh_sha = sha_file(new_snh_obj)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w29z", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_sph_obj, mot_ar_dir / "mot_SensorPageHid.o")
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w29z", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 1 libEldenMotion.a rebuilt (2B orient + HIDDefaultBehavior, 0 FP/SIMD): sph={new_sph_sha[:12]} snh={new_snh_sha[:12]}")

    # Step 2: Rebuild libEldenPcie.a (Station.o with shadow_v3=True + WifiRuntimeMsiBinding.o shadow_v3 patch)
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
    assert b"elden_wifi_shadow_v3_install" in s4 and b"0x08fcu" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=True,
    )
    assert b"0x08fcu + 4u * i" in dp_h_derived
    ce_h_derived = sta_oem.ce_header((sta_root.parent / "upstream/WifiCe.h").read_bytes())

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
    ], "wifi-station-compile-w29z", OUT, env=llvm_env)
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
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29z", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    wrmb_weak = OUT / "WifiRuntimeMsiBinding.weak.o"
    weaken_macho_defined_symbols(wrmb_orig, wrmb_weak, sta_defs, sta_c_defs)
    patch_wrmb_shadow_v3(wrmb_weak, pcie_ar_dir / "WifiRuntimeMsiBinding.o", OUT)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29z", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 2 libEldenPcie.a rebuilt (shadow_reg_v3=9, 0 FP/SIMD): sta={new_sta_sha[:12]}")

    # Step 3: Relink native.macho from Wave 29y (keeping 0px SoftKbd ubc_subr.o) + new Motion & PCIe archives
    swap_map = {
        pcie_arg: f"-Wl,-force_load,{new_pcie_ar}",
        mot_arg: f"-Wl,-force_load,{new_mot_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w29y_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29z", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    nat_bytes = (OUT / "native.macho").read_bytes()
    assert b"dyld_shared_cache_arm64.03,35038c0,80100054,1f2003d5" in nat_bytes
    assert b"dyld_shared_cache_arm64.03,35038cc,a0130054,9d000014" in nat_bytes
    assert b"ashd+2b" in nat_bytes
    w29z_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 3 native.macho linked & verified (0 new mod_init): {w29z_native_sha}")

    # Step 4: Prelink 30/30 & entry transform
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
    run(pre, "prelink-w29z", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29z", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Step 4 Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # Step 5: Package with Wave 29w aligned ADT (iPad7,1/J120/2732 + ephemeral-storage=1) & AVB sign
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
        "wave": "wave29z-wifi-shadow-rot-fix",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": w29z_native_sha,
        "kernel_macho_sha256": ek_sha,
        "mot_SensorPageHid_sha256": new_sph_sha,
        "mot_SensorPageNativeHid_sha256": new_snh_sha,
        "Station_o_sha256": new_sta_sha,
        "wifi_shadow_v3_count": 9,
        "wifi_shadow_v3_bar0_base": "0x08fc",
        "orient_report_bytes": 2,
        "orient_report_id": 1,
        "cs_text_fixup_max": 96,
        "cs_text_fixup_total": 60 + len(W29Y_RULES),
        "prelink_original_executables": 30,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29z image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
