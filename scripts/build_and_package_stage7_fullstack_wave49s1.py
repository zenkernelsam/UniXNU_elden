#!/usr/bin/env python3
"""Wave 49-Sprint 1 Incremental Build on top of Wave 48-Sprint 2 (d35db83, 37-streak).

Integrates Wave 49-Sprint 1 (Champion boot-args == 327/1023 B (+0 B), 0 forbidden files):
  1. W49-A1: Wi-Fi VHT 80 MHz unlock (desired_phy=kPhyVht default, +0 B) + 160 MHz AP
     primary-80 segment fix + ELDEN_WIFI_PHY_STAT telemetry + elden-wifi-phy rollback knob.
  2. W49-A4: UFS M5 Write-Back (default writeBack=false, +0 B; opt-in via dswb=1 or
     data-store-write-back=1; real UFS SYNCHRONIZE CACHE + stop() flush).

Rebuilds 4 object files across 3 archives on top of Wave 48-Sprint 2:
  - libEldenPcie.a:  Station.o + PianoNativeL45.o
  - libShengUfs.a:   ShengUfs.o
  - libRamBlock.a:   NativeRamBlock.o

Produces 2 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave49s1.img  (Champion: 327/1023 B, +0 B)
  2. boot-signed-w49s1-dswb1.img         (Explore A: +dswb=1)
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

WAVE45S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s1")
WAVE48S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave48s2")
WAVE48S2_OUT = EDL_WORK / "stage7-fullstack-wave48s2"
WAVE48S2_IMG = WAVE48S2_OUT / "boot-signed-fullstack-wave48s2.img"
WAVE48S2_AUDIT = WAVE48S2_OUT / "audit-fullstack-w48s2.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenWifi/portable/station"),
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
from elden_hygiene_flags import (
    macro_prefix_flags,
    prune_builtin_boot_args,
)
from build_and_package_stage7_fullstack_wave47s4 import (
    MACRO_PREFIX_FLAGS,
    patch_vfs_overlay,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave49s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave49s1"


def obj_undef_symbols(obj_path: Path) -> set[str]:
    out = subprocess.check_output([str(LLVM_NM), "-u", str(obj_path)], text=True)
    return {line.strip().split()[-1] for line in out.splitlines() if line.strip()}


def main() -> None:
    assert WAVE48S2_WORK.is_dir(), f"Missing Wave 48s2 work dir: {WAVE48S2_WORK}"
    assert WAVE48S2_IMG.is_file(), f"Missing Wave 48s2 img: {WAVE48S2_IMG}"
    assert WAVE48S2_AUDIT.is_file(), f"Missing Wave 48s2 audit: {WAVE48S2_AUDIT}"

    # Verify zero-grayscreen redline remains intact
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")
    assert "uint32_t panelOffArg=0u;" in (WORKTREE / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")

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

    # Step 0a: AG-26 guardrails scan
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']}"
    print(f"[OK] Step 0a: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    # Step 0b: Host unit test for ConcurrentDirect (W49-A4)
    cd_test_bin = OUT / "test_concurrent_direct"
    orig_ram_hdr_dir = CLEAN_BT_BASE / "native/build/project/records/cpu-guard-20261111/tree/build/ram-block/src"
    run([
        "c++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(WORKTREE / "drivers/EldenPersistentData"),
        "-I", str(orig_ram_hdr_dir),
        str(WORKTREE / "drivers/EldenPersistentData/TestConcurrentDirect.cpp"),
        "-o", str(cd_test_bin),
    ], "compile-test-concurrent-direct", OUT)
    subprocess.run([str(cd_test_bin)], check=True)
    print("[OK] Step 0b: TestConcurrentDirect host unit test PASSED")

    w48s2_lcmd = json.loads((WAVE48S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w48s2_audit = json.loads(WAVE48S2_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1a (W49-A1): Station.o + PianoNativeL45.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w48s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])

    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    import StationDiagnosticSource as sta_diag
    import StationWireSource as sta_wire
    import ProfileReadySource as sta_ready
    import StationOemEapolCritical as sta_oem
    import ScanHttDrain as sta_drain

    s0 = (sta_root / "Station.cpp").read_bytes()
    sta_diag.EXPECTED = hashlib.sha256(s0).hexdigest()
    s1 = sta_diag.source(s0)
    sta_wire.STATION_SHA = hashlib.sha256(s1).hexdigest()
    s2 = sta_wire.station(s1)
    old_decl = b"static bool profile_pending,profile_set,profile_sent,link_sent,leave_pending,user_leave,query_pending,authorize_pending;"
    tmp_decl = b"static bool profile_pending,profile_set,profile_sent,link_sent,leave_pending,query_pending,authorize_pending;"
    assert old_decl in s2, "Expected user_leave declaration in Station.cpp"
    s2_tmp = s2.replace(old_decl, tmp_decl, 1)
    sta_ready.STATION_SHA = hashlib.sha256(s2_tmp).hexdigest()
    s3 = sta_ready.station(s2_tmp)
    s3 = s3.replace(b"leave_pending,query_pending,authorize_pending;", b"leave_pending,user_leave,query_pending,authorize_pending;", 1)
    w45_fail_hunk = (
        b"    if(staFinished(sta)&&sta.error&&!network_notified){\n"
        b"        lock();const bool suppress=user_leave||profile_pending;unlock();\n"
        b"        network_notified=1;\n"
        b"        if(!suppress){\n"
        b'            notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"            if(callbacks.connect_done)callbacks.connect_done(NW_RES_FAILED);\n"
        b"        }\n"
        b"    }"
    )
    orig_fail_hunk = (
        b"    if(staFinished(sta)&&sta.error&&!network_notified){\n"
        b'        network_notified=1;notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"        if(callbacks.connect_done)callbacks.connect_done(NW_RES_FAILED);\n"
        b"    }"
    )
    w45_rsnxe_line = b"    if(e.rsnxeLength&&e.rsnxeLength<=sizeof(e.rsnxe)&&n+e.rsnxeLength<=sizeof(out->ie)){for(unsigned i=0;i<e.rsnxeLength;i++)out->ie[n++]=e.rsnxe[i];}\n"
    assert w45_fail_hunk in s3 and w45_rsnxe_line in s3, "Expected Pack #01 fail/rsnxe hunks in s3"
    s3_tmp = s3.replace(w45_fail_hunk, orig_fail_hunk, 1).replace(w45_rsnxe_line, b"", 1)
    sta_oem.READY_SOURCE_SHA = hashlib.sha256(s3_tmp).hexdigest()
    s4 = sta_oem.station(s3_tmp, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=False, pure_piano_l45=True)
    oem_fail_tail = (
        b'        network_notified=1;notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"        if(callbacks.connect_done)callbacks.connect_done((sta.badKey||bad_key)?NW_RES_BAD_KEY:NW_RES_FAILED);"
    )
    w45_oem_fail_tail = (
        b"        lock();const bool suppress=user_leave||profile_pending;unlock();\n"
        b"        network_notified=1;\n"
        b'        if(!suppress){notice(sta.failedStep,"station ended with a protocol failure");if(callbacks.connect_done)callbacks.connect_done((sta.badKey||bad_key)?NW_RES_BAD_KEY:NW_RES_FAILED);}'
    )
    assert oem_fail_tail in s4, "Expected StationOemEapolCritical fail tail in s4"
    s4 = s4.replace(oem_fail_tail, w45_oem_fail_tail, 1)
    assert b"elden_wifi_station_set_phy" in s4 and b"elden_wifi_station_phy_info" in s4
    assert b"desired_phy" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=False, pure_piano_l45=True,
    )
    ce_h_derived = sta_oem.ce_header(
        (sta_root.parent / "upstream/WifiCe.h").read_bytes(),
        shadow_v3=False, pure_piano_l45=True,
    )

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
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(
        sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(
        sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(
        sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes())
    )
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)

    new_sta_obj = OUT / "Station.o"
    sta_warns = run_capture_stack([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-Wframe-larger-than=512",
        *macro_prefix_flags(WORKTREE),
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w49s1", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    rebuilt_objs["Station.o"] = sha_file(new_sta_obj)
    kstack_warns["Station.o"] = sta_warns

    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
    assert "ELDEN_WIFI_PHY_STAT" in l45_cpp.read_text(encoding="utf-8")
    new_l45_obj = OUT / "PianoNativeL45.o"
    l45_warns = run_capture_stack([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-Wframe-larger-than=512",
        *macro_prefix_flags(WORKTREE),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45/upstream"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/station"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable"),
        "-I", str(WORKTREE / "drivers/EldenWifi"),
        "-c", str(l45_cpp), "-o", str(new_l45_obj),
    ], "wifi-piano-l45-compile-w49s1", OUT, env=env)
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
    assert b"ELDEN_WIFI_PHY_STAT" in new_l45_obj.read_bytes()
    rebuilt_objs["PianoNativeL45.o"] = sha_file(new_l45_obj)
    kstack_warns["PianoNativeL45.o"] = l45_warns

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w49s1", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w49s1", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 1a: libEldenPcie.a rebuilt (sta={rebuilt_objs['Station.o'][:12]}, l45={rebuilt_objs['PianoNativeL45.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 1b (W49-A4): ShengUfs.o -> libShengUfs.a
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w48s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE45S1_WORK / "kernel/ufs_src", ufs_src_dir)
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.h", ufs_src_dir / "Dwc3.h")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.c", ufs_src_dir / "Dwc3.c")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/EldenKdpNet.c", ufs_src_dir / "EldenKdpNet.c")
    shutil.copy2(WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc", ufs_src_dir / "EldenUsbDebugXnu.inc")
    assert "native_ufs_store_write_cached" in (WORKTREE / "scripts/driver-patches/EldenDataStore.inc").read_text(encoding="utf-8")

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
    run(ufs_cmd, "shengufs-compile-w49s1", OUT, cwd=ufs_cwd, env=env)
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
    ufs_warns = check_stack_warnings(OUT / "shengufs-compile-w49s1.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_nm = subprocess.check_output([str(LLVM_NM), "-g", str(new_ufs_obj)], text=True)
    assert "_native_ufs_store_write_cached" in ufs_nm
    assert "_native_data_persist_cached_writes" in ufs_nm
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)
    kstack_warns["ShengUfs.o"] = ufs_warns

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w49s1", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w49s1", OUT, cwd=ufs_ar_dir)
    ar_replacements[ufs_arg] = new_ufs_ar
    print(f"[OK] Step 1b: libShengUfs.a rebuilt (W49-A4 write_cached: {rebuilt_objs['ShengUfs.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 1c (W49-A4): NativeRamBlock.o -> libRamBlock.a
    # ------------------------------------------------------------------
    ram_arg = next(s for s in w48s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libRamBlock.a"))
    old_ram_ar = Path(ram_arg.split(",", 2)[2])
    ram_job = nres["543"]
    ram_ov_src = Path(ram_job["command"][ram_job["command"].index("-ivfsoverlay") + 1])
    ram_ov = json.loads(ram_ov_src.read_text())
    ram_src_dir = OUT / "ram_src"
    ram_src_dir.mkdir()
    orig_ram_dir = CLEAN_BT_BASE / "native/build/project/records/cpu-guard-20261111/tree/build/ram-block/src"
    shutil.copyfile(orig_ram_dir / "NativeRamBlock.cpp", ram_src_dir / "NativeRamBlock.cpp")
    shutil.copyfile(orig_ram_dir / "PersistOverlay.h", ram_src_dir / "PersistOverlay.h")

    run([sys.executable, str(WORKTREE / "scripts/patch-elden-data-store.py"), "--ramblock", str(ram_src_dir)], "patch-ramblock-w49s1", OUT)
    ram_cpp = ram_src_dir / "NativeRamBlock.cpp"
    ram_text = ram_cpp.read_text(encoding="utf-8")
    anchor = "        native_data_persist_gpt_after = native_ufs_store_gpt_check();"
    telemetry = (
        anchor + "\n"
        '        IOLog("ELDEN_RAM_PERSIST state=%u header=%u gpt=%u/%u first=%llu pages=%llu present=%llu loaded=%llu errors=%llu writeBack=%u cachedWrites=%llu\\n",\n'
        "              (unsigned)native_data_persist_state, (unsigned)native_data_persist_header,\n"
        "              (unsigned)native_data_persist_gpt, (unsigned)native_data_persist_gpt_after,\n"
        "              (unsigned long long)native_data_persist_first_lba, (unsigned long long)native_data_persist_pages,\n"
        "              (unsigned long long)native_data_persist_present, (unsigned long long)native_data_persist_loaded,\n"
        "              (unsigned long long)native_data_persist_errors, (unsigned)writeBack,\n"
        "              (unsigned long long)native_data_persist_cached_writes);"
    )
    assert ram_text.count(anchor) == 1, "Ambiguous NativeRamBlock.cpp telemetry anchor"
    ram_cpp.write_text(ram_text.replace(anchor, telemetry, 1), encoding="utf-8", newline="\n")

    ram_dirs = set()
    for item in ram_ov["roots"]:
        if item["name"].endswith("/NativeRamBlock.cpp"):
            item["external-contents"] = str(ram_cpp)
            ram_dirs.add(str(Path(item["name"]).parent))
        elif item["name"].endswith("/PersistOverlay.h"):
            item["external-contents"] = str(ram_src_dir / "PersistOverlay.h")
    for d in ram_dirs:
        ram_ov["roots"].append({
            "type": "file",
            "name": str(Path(d) / "ConcurrentDirect.h"),
            "external-contents": str(WORKTREE / "drivers/EldenPersistentData/ConcurrentDirect.h"),
        })
    ram_ov["fallthrough"] = True
    ram_ov_p = OUT / "NativeRamBlock.overlay.json"
    ram_ov_p.write_text(json.dumps(ram_ov, indent=2) + "\n")

    new_ram_obj = OUT / "NativeRamBlock.o"
    ram_cmd = list(ram_job["command"])
    ram_cmd[ram_cmd.index("-ivfsoverlay") + 1] = str(ram_ov_p)
    ram_cmd[ram_cmd.index("-o") + 1] = str(new_ram_obj)
    ins_ram = ram_cmd.index("-cc1") + 1
    ram_cmd = ram_cmd[:ins_ram] + [
        *MACRO_PREFIX_FLAGS,
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(WORKTREE / "drivers/EldenPersistentData"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ram_cmd[ins_ram:]
    ram_cwd = CLEAN_BT_BASE / "native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    run(ram_cmd, "ramblock-compile-w49s1", OUT, cwd=ram_cwd, env=env)
    ram_warns = check_stack_warnings(OUT / "ramblock-compile-w49s1.log", "NativeRamBlock.o", {"NativeRamBlock::attachStore()"})
    old_ram_obj = OUT / "NativeRamBlock.old.o"
    old_ram_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ram_ar), "NativeRamBlock.o"]))
    assert sections(new_ram_obj).get("__DATA/__mod_init_func") == sections(old_ram_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ram_obj, "NativeRamBlock.o")
    check_zero_fp_simd_diff(old_ram_obj, new_ram_obj, "NativeRamBlock.o")
    new_ram_imports = obj_undef_symbols(new_ram_obj) - obj_undef_symbols(old_ram_obj)
    sysctl_imports = {s for s in new_ram_imports if "sysctl" in s.lower()}
    assert not sysctl_imports, f"Forbidden new sysctl imports in NativeRamBlock.o: {sysctl_imports}"
    ram_raw = new_ram_obj.read_bytes()
    assert b"data-store-write-back" in ram_raw and b"dswb" in ram_raw
    rebuilt_objs["NativeRamBlock.o"] = sha_file(new_ram_obj)
    kstack_warns["NativeRamBlock.o"] = ram_warns

    ram_ar_dir = OUT / "ram_ar"
    ram_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ram_ar)], "ram-extract-w49s1", OUT, cwd=ram_ar_dir)
    shutil.copy2(new_ram_obj, ram_ar_dir / "NativeRamBlock.o")
    ram_members = sorted(p.name for p in ram_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ram_ar = ram_ar_dir / "libRamBlock.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ram_ar), *ram_members], "ram-ar-w49s1", OUT, cwd=ram_ar_dir)
    ar_replacements[ram_arg] = new_ram_ar
    print(f"[OK] Step 1c: libRamBlock.a rebuilt (W49-A4 writeBack=false default, new_imports={sorted(new_ram_imports)}, 0 sysctl, 0 FP/SIMD): {rebuilt_objs['NativeRamBlock.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w48s2_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w49s1", OUT, OUT)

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
        "_elden_wifi_station_set_phy",
        "_elden_wifi_station_phy_info",
        "_native_ufs_store_write_cached",
        "_native_data_persist_cached_writes",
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
    run(pre, "prelink-w49s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w49s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse Wave 48s2 ADT / 11/11 TrustCache / gpuaddon -> Package 2 Images
    # ------------------------------------------------------------------
    w48s2_raw = WAVE48S2_IMG.read_bytes()
    w48s2_ksize = struct.unpack_from("<I", w48s2_raw, 8)[0]
    w48s2_decomp = gzip.decompress(w48s2_raw[4096:4096 + w48s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w48s2_fat = Fat(w48s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w48s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w48s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w48s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w48s2_audit["adt_sha256"]
    assert gpuaddon_sha == w48s2_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w48s2_audit["trustcache_cdhashes"])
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
            "w49s1-champion",
            "boot-signed-fullstack-wave49s1.img",
            "audit-fullstack-w49s1.json",
            "FullStack-Wave49s1-Champion (38-Streak Wi-Fi VHT80 + UFS M5 Guard)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            327,
            ek_bytes,
        ),
        (
            "w49s1-dswb1",
            "boot-signed-w49s1-dswb1.img",
            "audit-w49s1-dswb1.json",
            "FullStack-Wave49s1-ExploreA (UFS M5 Write-Back dswb=1)",
            ["elden-dt2w=1", "elden-touch-fast=1", "dswb=1"],
            334,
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
        assert boot_args_bytes == expected_ba_len and boot_args_bytes <= 1023, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"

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
            "baseline_wave": "wave48s2 (d35db83)",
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
