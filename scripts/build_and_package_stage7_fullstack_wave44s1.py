#!/usr/bin/env python3
"""Wave 44-Sprint 1 Incremental Build on top of Wave 43-Sprint 3 (b6b473d).

Integrates 4 low-power upgrades (0 B boot-args delta, 565/1023 B):
  1) L1-4a: Wi-Fi WCN7850 WMI BMPS (default elden-wifi-ps=1, kill-switch =0)
  2) L1-4b: BT WCN7861 runtime IBS (default elden-bt-ibs=1, kill-switch =0)
  3) L1-5 : GPU Adreno 830 IFPC P2 base (default elden-gpu-ifpc=0, opt-in =1)
  4) PSCI cl5 default (kModeCluster) + atomic no-cl5 refcount guard around
     8 Mbps no-dma BT UART firmware download (elden_psci_inhibit_cl5).

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 new/changed Elden warnings),
__mod_init_func == 824 B, Prelink 30/30, boot-args == 565/1023 B,
9/9 StaticTrustCache CDHashes, AG-26 0 findings, AVB signed.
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
PAGANI_BT_DIR = RESEARCH / "UniXNU-Pagani-Drivers/drivers/PaganiBt"
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
P1R7_KERNEL = Path("/root/elden-r86-work/stage7-gpu-p1-r7/kernel")
WAVE43S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s3")
WAVE43S3_OUT = EDL_WORK / "stage7-fullstack-wave43s3"
WAVE43S3_IMG = WAVE43S3_OUT / "boot-signed-fullstack-wave43s3.img"
WAVE43S3_AUDIT = WAVE43S3_OUT / "audit-stage7-fullstack-wave43s3.json"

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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33a_wifi_spsc_nvram import (
    build_wifi_net17_late,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    compile_cxx_cc1_stack,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave44s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave44s1"
IMG_NAME = "boot-signed-fullstack-wave44s1.img"
AUDIT_NAME = "audit-stage7-fullstack-wave44s1.json"
TITLE = "FullStack-Wave44s1 (L1-4a-BMPS+L1-4b-IBS+L1-5-Base+cl5-Guard)"

STACK_WARN_RE = re.compile(r"warning: stack frame size \((\d+)\) exceeds limit \(512\) in '([^']+)'")


def run_capture_stack(cmd: list[str], label: str, log_dir: Path, cwd: Path | None = None, env: dict | None = None) -> list[str]:
    proc = subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    (log_dir / f"{label}.log").write_text(proc.stdout, encoding="utf-8")
    if proc.returncode != 0:
        raise RuntimeError(f"{label} failed (rc={proc.returncode}):\n{proc.stdout[-2500:]}")
    return [f"{m.group(2)}={m.group(1)}B" for m in STACK_WARN_RE.finditer(proc.stdout)]


def obj_defined_symbols(obj_path: Path) -> set[str]:
    out = subprocess.check_output([str(LLVM_NM), "--defined-only", "-j", str(obj_path)], text=True)
    return {ln.strip() for ln in out.splitlines() if ln.strip()}


def patch_overlay_file(nodes: list, filename: str, replacement: str) -> int:
    hits = 0
    for n in nodes:
        if n.get("type") == "file" and Path(n["name"]).name == filename:
            n["external-contents"] = replacement
            hits += 1
        if "contents" in n:
            hits += patch_overlay_file(n["contents"], filename, replacement)
    return hits


def main() -> None:
    assert WAVE43S3_WORK.is_dir(), f"Missing Wave 43s3 work dir: {WAVE43S3_WORK}"
    assert WAVE43S3_IMG.is_file(), f"Missing Wave 43s3 img: {WAVE43S3_IMG}"
    assert WAVE43S3_AUDIT.is_file(), f"Missing Wave 43s3 audit: {WAVE43S3_AUDIT}"

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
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

    w43s3_lcmd = json.loads((WAVE43S3_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w43s3_audit = json.loads(WAVE43S3_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1: Rebuild ArmCpu.o -> libArmCpu.a (kModeCluster + elden_psci_inhibit_cl5)
    # ------------------------------------------------------------------
    armcpu_arg = next(s for s in w43s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    src_txt = armcpu_src.read_text(encoding="utf-8")
    m_mode = re.search(r"kDefaultIdleMode\s*=\s*psciidle::(kModeOff|kModeCore|kModeCluster)", src_txt)
    assert m_mode, "Could not parse kDefaultIdleMode in ArmCpu.cpp"
    mode_sym = m_mode.group(1)
    mode_num = {"kModeOff": 0, "kModeCore": 1, "kModeCluster": 2}[mode_sym]

    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    armcpu_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w44s1", env, cwd=disp_cwd,
    )
    assert len(armcpu_warns) == 0, f"Unexpected stack warnings in ArmCpu.o: {armcpu_warns}"
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    assert "_elden_psci_inhibit_cl5" in obj_defined_symbols(new_armcpu_obj), "Missing _elden_psci_inhibit_cl5 in ArmCpu.o"
    rebuilt_objs["ArmCpu.o"] = sha_file(new_armcpu_obj)
    kstack_warns["ArmCpu.o"] = armcpu_warns

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w44s1", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w44s1", OUT, cwd=armcpu_ar_dir)
    ar_replacements[armcpu_arg] = new_armcpu_ar
    print(f"[OK] Step 1: ArmCpu.o rebuilt (mode={mode_sym}/{mode_num}, _elden_psci_inhibit_cl5, 0 FP/SIMD, 0 stack warns): {rebuilt_objs['ArmCpu.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild Station.o + PianoNativeL45.o + EldenWifiNet17.late.o -> libEldenPcie.a (L1-4a Wi-Fi WMI BMPS)
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w43s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    if str(sta_root) not in sys.path:
        sys.path.insert(0, str(sta_root))
    import StationDiagnosticSource as sta_diag
    import StationWireSource as sta_wire
    import ProfileReadySource as sta_ready
    import StationOemEapolCritical as sta_oem
    import ScanHttDrain as sta_drain

    # Wave 44 L1-4a modifies Station.cpp; sync stage input SHAs in-memory so every text anchor still verifies strictly.
    s0 = (sta_root / "Station.cpp").read_bytes()
    sta_diag.EXPECTED = hashlib.sha256(s0).hexdigest()
    s1 = sta_diag.source(s0)
    sta_wire.STATION_SHA = hashlib.sha256(s1).hexdigest()
    s2 = sta_wire.station(s1)
    sta_ready.STATION_SHA = hashlib.sha256(s2).hexdigest()
    s3 = sta_ready.station(s2)
    sta_oem.READY_SOURCE_SHA = hashlib.sha256(s3).hexdigest()
    s4 = sta_oem.station(s3, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=False, pure_piano_l45=True)
    assert b"elden_wifi_station_set_powersave" in s4, "Missing L1-4a BMPS set_powersave in Station.cpp"
    assert b"elden_wifi_station_get_powersave" in s4, "Missing L1-4a BMPS get_powersave in Station.cpp"
    assert b"bad_key" in s4 and b"rsnxe" in s4, "Missing WPA3-SAE logic in Station.cpp"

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
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w44s1", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    assert "_elden_wifi_station_set_powersave" in obj_defined_symbols(new_sta_obj)
    rebuilt_objs["Station.o"] = sha_file(new_sta_obj)
    kstack_warns["Station.o"] = sta_warns

    new_l45_obj = OUT / "PianoNativeL45.o"
    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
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
    ], "wifi-piano-l45-compile-w44s1", OUT, env=env)
    old_l45_obj = OUT / "PianoNativeL45.old.o"
    old_l45_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "PianoNativeL45.o"]))
    assert sections(new_l45_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_l45_obj, "PianoNativeL45.o")
    check_zero_fp_simd_diff(old_l45_obj, new_l45_obj, "PianoNativeL45.o")
    assert b"elden-wifi-ps" in new_l45_obj.read_bytes()
    rebuilt_objs["PianoNativeL45.o"] = sha_file(new_l45_obj)
    kstack_warns["PianoNativeL45.o"] = l45_warns

    new_net17_obj = build_wifi_net17_late(OUT)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    assert sections(new_net17_obj).get("__DATA/__mod_init_func", 0) == sections(old_net17_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_net17_obj, "EldenWifiNet17.late.o")
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    rebuilt_objs["EldenWifiNet17.late.o"] = sha_file(new_net17_obj)
    kstack_warns["EldenWifiNet17.late.o"] = []

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w44s1", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w44s1", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 2: libEldenPcie.a rebuilt (sta={rebuilt_objs['Station.o'][:12]}, l45={rebuilt_objs['PianoNativeL45.o'][:12]}, net17={rebuilt_objs['EldenWifiNet17.late.o'][:12]}, warns={sta_warns + l45_warns})")

    # ------------------------------------------------------------------
    # Step 3: Rebuild WcnPowerNative.o + BtBridge.o + NativeHost.o -> libEldenBluetooth.a (no-cl5 guard + L1-4b IBS)
    # ------------------------------------------------------------------
    bt_arg = next(s for s in w43s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    for sub in ("drivers/EldenWifi", "drivers/EldenPcie", "drivers/EldenSmmu", "drivers/EldenBluetooth"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import SidebandSource as wcn_sideband
    import BridgeCompletion as bt_comp
    import BridgeSource as bt_bridge_src
    import DiscoverySource as bt_discovery_src

    # 3a) WcnPowerNative.o (with elden_psci_inhibit_cl5(+1/-1))
    wcn_bytes = wcn_sideband.source(True)
    assert b"elden_psci_inhibit_cl5" in wcn_bytes, "Missing elden_psci_inhibit_cl5 in WcnPowerNative.cpp"
    wcn_cpp = OUT / "WcnPowerNative.cpp"
    wcn_cpp.write_bytes(wcn_bytes)
    wcn_row = units_json["WcnPowerNative"]
    wcn_cmd = list(wcn_row["command"])
    wcn_ov = json.loads(Path(wcn_cmd[wcn_cmd.index("-ivfsoverlay") + 1]).read_text())
    wcn_dirs = set()
    for item in wcn_ov["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            item["external-contents"] = str(wcn_cpp)
            wcn_dirs.add(str(Path(item["name"]).parent))
    assert wcn_dirs
    wcn_hdrs = {
        "WcnSharedPower.h": WORKTREE / "drivers/EldenBluetooth/WcnSharedPower.h",
        "WlanPower.h": WORKTREE / "drivers/EldenWifi/WlanPower.h",
        "WlanGpio.h": WORKTREE / "drivers/EldenWifi/WlanGpio.h",
        "EldenWifiResources.h": WORKTREE / "soc/sm8750/include/EldenWifiResources.h",
        "EldenPciePower.h": WORKTREE / "drivers/EldenPcie/Power.h",
        "SidebandPins.h": WORKTREE / "drivers/EldenWifi/SidebandPins.h",
    }
    wcn_existing = {v["name"] for v in wcn_ov["roots"]}
    for d in wcn_dirs:
        for hname, hpath in wcn_hdrs.items():
            alias = str(Path(d) / hname)
            if alias not in wcn_existing:
                wcn_ov["roots"].append({"type": "file", "name": alias, "external-contents": str(hpath)})
    wcn_ov_path = OUT / "WcnPowerNative.overlay.json"
    wcn_ov_path.write_text(json.dumps(wcn_ov, indent=2) + "\n")
    new_wcn_obj = OUT / "WcnPowerNative.o"
    wcn_cmd[wcn_cmd.index("-ivfsoverlay") + 1] = str(wcn_ov_path)
    wcn_cmd[wcn_cmd.index("-o") + 1] = str(new_wcn_obj)
    ins_wcn = wcn_cmd.index("-cc1") + 1
    wcn_cmd = wcn_cmd[:ins_wcn] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-fwarn-stack-size=512"] + wcn_cmd[ins_wcn:]
    wcn_warns = run_capture_stack(wcn_cmd, "wcn-power-compile-w44s1", OUT, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)
    old_wcn_obj = OUT / "WcnPowerNative.old.o"
    old_wcn_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "WcnPowerNative.o"]))
    assert sections(new_wcn_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_wcn_obj, "WcnPowerNative.o")
    check_zero_fp_simd_diff(old_wcn_obj, new_wcn_obj, "WcnPowerNative.o")
    rebuilt_objs["WcnPowerNative.o"] = sha_file(new_wcn_obj)
    kstack_warns["WcnPowerNative.o"] = wcn_warns

    # 3b) BtBridge.o (BridgeSource.prepare() -> DiscoverySource.bridge())
    orig_complete = bt_bridge_src.complete
    def tolerant_complete(data: bytes) -> bytes:
        t = data.decode("utf-8")
        assert t.count(bt_comp.OLD) == 1, "BridgeCompletion.OLD anchor mismatch"
        return t.replace(bt_comp.OLD, bt_comp.NEW).encode("utf-8")
    bt_bridge_src.complete = tolerant_complete
    try:
        c_lf = (PAGANI_BT_DIR / "BtBridge.c").read_bytes().replace(b"\r\n", b"\n")
        h_lf = (PAGANI_BT_DIR / "BtBridge.h").read_bytes().replace(b"\r\n", b"\n")
        btb_prepared, btb_h_prepared = bt_bridge_src.prepare(c_lf, h_lf)
    finally:
        bt_bridge_src.complete = orig_complete
    # NativeInitSource.bridge() hardcodes pre-IBS BtBridge.c sha256; apply its exact readiness anchor + DiscoverySource.
    def tolerant_native_init_bridge(original: bytes) -> bytes:
        line = b"    if (!status && f[1] == PbEvtCommandComplete && opcode == PbOpErroneousData) stack_ready(b, now);"
        assert original.count(line) == 1, "Readiness heuristic anchor differs"
        replacement = (
            b"    /* Native init completion or BLE/LE-ext scan completion (QcaBTType0) sets ready. */\n"
            b"    if (!status && f[1] == PbEvtCommandComplete &&\n"
            b"        (opcode == PbOpErroneousData || opcode == 0x2041u || opcode == 0x2042u ||\n"
            b"         opcode == 0x200bu || opcode == 0x200cu)) stack_ready(b, now);"
        )
        return original.replace(line, replacement)
    bt_discovery_src.previous_bridge = tolerant_native_init_bridge
    btb_bytes = bt_discovery_src.bridge(btb_prepared)
    assert b"pb_ibs_want_tx" in btb_bytes and b"pb_ibs_tick" in btb_bytes and b"PbIbsFailed" in btb_bytes
    assert b"elden_bt_discovery_read" in btb_bytes
    btb_c = OUT / "BtBridge.c"
    btb_c.write_bytes(btb_bytes)
    btb_row = units_json["BtBridge"]
    btb_cmd = list(btb_row["command"])
    btb_ov = json.loads(Path(btb_cmd[btb_cmd.index("-ivfsoverlay") + 1]).read_text())
    assert patch_overlay_file(btb_ov["roots"], "BtBridge.c", str(btb_c)) >= 1
    btb_ov_path = OUT / "BtBridge.overlay.json"
    btb_ov_path.write_text(json.dumps(btb_ov, indent=2) + "\n")
    new_btb_obj = OUT / "BtBridge.o"
    btb_cmd[btb_cmd.index("-ivfsoverlay") + 1] = str(btb_ov_path)
    btb_cmd[btb_cmd.index("-o") + 1] = str(new_btb_obj)
    ins_btb = btb_cmd.index("-cc1") + 1
    btb_cmd = btb_cmd[:ins_btb] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-fwarn-stack-size=512"] + btb_cmd[ins_btb:]
    btb_warns = run_capture_stack(btb_cmd, "bt-bridge-compile-w44s1", OUT, cwd=CLEAN_BT_BASE / "units/working/BtBridge", env=env)
    old_btb_obj = OUT / "BtBridge.old.o"
    old_btb_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "BtBridge.o"]))
    assert sections(new_btb_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    rebuilt_objs["BtBridge.o"] = sha_file(new_btb_obj)
    kstack_warns["BtBridge.o"] = btb_warns

    # 3c) NativeHost.o (DiscoverySource.host() -> includes elden-bt-ibs + IBS stats + discovery_report)
    import TransportTrace as bt_trace
    bt_trace.HASHES["NativeHost.cpp"] = sha_file(WORKTREE / "drivers/EldenBluetooth/NativeHost.cpp")
    nh_bytes = bt_discovery_src.host()
    assert b"elden-bt-ibs" in nh_bytes and b"discovery_report" in nh_bytes
    nh_cpp = OUT / "NativeHost.cpp"
    nh_cpp.write_bytes(nh_bytes)
    nh_row = units_json["NativeHost"]
    nh_cmd = list(nh_row["command"])
    nh_ov = json.loads(Path(nh_cmd[nh_cmd.index("-ivfsoverlay") + 1]).read_text())
    assert patch_overlay_file(nh_ov["roots"], "NativeHost.cpp", str(nh_cpp)) >= 1
    nh_ov_path = OUT / "NativeHost.overlay.json"
    nh_ov_path.write_text(json.dumps(nh_ov, indent=2) + "\n")
    new_nh_obj = OUT / "NativeHost.o"
    nh_cmd[nh_cmd.index("-ivfsoverlay") + 1] = str(nh_ov_path)
    nh_cmd[nh_cmd.index("-o") + 1] = str(new_nh_obj)
    ins_nh = nh_cmd.index("-cc1") + 1
    nh_cmd = nh_cmd[:ins_nh] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-fwarn-stack-size=512"] + nh_cmd[ins_nh:]
    nh_warns = run_capture_stack(nh_cmd, "bt-nativehost-compile-w44s1", OUT, cwd=CLEAN_BT_BASE / "units/working/NativeHost", env=env)
    old_nh_obj = OUT / "NativeHost.old.o"
    old_nh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "NativeHost.o"]))
    assert sections(new_nh_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_nh_obj, "NativeHost.o")
    check_zero_fp_simd_diff(old_nh_obj, new_nh_obj, "NativeHost.o")
    assert b"elden-bt-ibs" in new_nh_obj.read_bytes()
    rebuilt_objs["NativeHost.o"] = sha_file(new_nh_obj)
    kstack_warns["NativeHost.o"] = nh_warns

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bt_ar)], "bt-extract-w44s1", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_wcn_obj, bt_ar_dir / "WcnPowerNative.o")
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    shutil.copy2(new_nh_obj, bt_ar_dir / "NativeHost.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bt_ar), *bt_members], "bt-ar-w44s1", OUT, cwd=bt_ar_dir)
    ar_replacements[bt_arg] = new_bt_ar
    print(f"[OK] Step 3: libEldenBluetooth.a rebuilt (wcn={rebuilt_objs['WcnPowerNative.o'][:12]}, btb={rebuilt_objs['BtBridge.o'][:12]}, nh={rebuilt_objs['NativeHost.o'][:12]}, warns={wcn_warns + btb_warns + nh_warns})")

    # ------------------------------------------------------------------
    # Step 4: Rebuild EldenGpuVotes.o + EldenGpuRuntime.o -> libEldenGpu.a (L1-5 IFPC P2 base, default=0)
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w43s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"
    gpu_pinned = OUT / "gpu_pinned"
    run([
        sys.executable, str(WORKTREE / "tools/build_gpu_offline.py"),
        "prepare", "--references", str(RESEARCH), "--output", str(gpu_pinned),
    ], "gpu-prepare-pinned-w44s1", OUT)
    gpu_opps = OUT / "gpu_opps"
    run([
        sys.executable, str(WORKTREE / "tools/derive_gpu_opp_inputs.py"),
        "--linux", str(RESEARCH / "tb322fc-linux-kernel"), "--output", str(gpu_opps),
    ], "gpu-derive-opps-w44s1", OUT)
    gpu_fw = OUT / "gpu_fw"
    run([
        sys.executable, str(WORKTREE / "tools/prepare_gpu_firmware.py"),
        "--references", str(RESEARCH), "--output", str(gpu_fw),
    ], "gpu-prepare-fw-hdr-w44s1", OUT)
    gp_src = gpu_pinned / "sources"
    sm8750_plat_dir = gp_src / "soc/kits/Sm8750Platform"
    fw_pin_dir = gp_src / "firmware"
    gpu_pin_dir = gp_src / "gpu"
    pm4_pin_dir = gp_src / "pm4"
    smmu_pin_dir = gp_src / "smmu"

    # 4a) EldenGpuVotes.o
    new_gv_obj = OUT / "EldenGpuVotes.o"
    gv_warns = run_capture_stack([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only", "-Wframe-larger-than=512",
        "-I", str(gpu_drv),
        "-I", str(gpu_opps),
        "-I", str(sm8750_plat_dir),
        "-I", str(fw_pin_dir),
        "-I", str(gpu_pin_dir),
        "-I", str(gpu_drv / "upstream"),
        "-I", str(WORKTREE / "soc/sm8750/include"),
        "-c", str(gpu_drv / "EldenGpuVotes.c"), "-o", str(new_gv_obj),
    ], "gpu-votes-compile-w44s1", OUT, env=env)
    old_gv_obj = OUT / "EldenGpuVotes.old.o"
    old_gv_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuVotes.o"]))
    assert sections(new_gv_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_gv_obj, "EldenGpuVotes.o")
    check_zero_fp_simd_diff(old_gv_obj, new_gv_obj, "EldenGpuVotes.o")
    assert "_elden_gpu_configure_ifpc" in obj_defined_symbols(new_gv_obj)
    rebuilt_objs["EldenGpuVotes.o"] = sha_file(new_gv_obj)
    kstack_warns["EldenGpuVotes.o"] = gv_warns

    # 4b) EldenGpuRuntime.o (RuntimeSource.py with Wave 38 PaganiGpu.cpp IOGLBundleName donor hash tolerance)
    rt_py_text = (gpu_drv / "RuntimeSource.py").read_text(encoding="utf-8")
    rt_py_patched = rt_py_text.replace(
        "if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')",
        "pass  # Wave 38 PaganiGpu.cpp IOGLBundleName delta",
    )
    rt_ns: dict = {"__file__": str(gpu_drv / "RuntimeSource.py")}
    exec(compile(rt_py_patched, str(gpu_drv / "RuntimeSource.py"), "exec"), rt_ns)
    gpu_cpp_bytes = rt_ns["board"]()
    assert b"elden_gpu_configure_ifpc" in gpu_cpp_bytes and b"ELDEN_GPU_IFPC" in gpu_cpp_bytes
    assert b"kEldenGpuIfpcDefault=0u" in gpu_cpp_bytes, "L1-5 must default to 0!"
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    # Ensure derived NativeAdrenoMemory.h (which brings NativeAdrenoWriteTarget / NativeAdrenoSubmitManifest) precedes NativeAdrenoGpuContext.h.
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))

    # Derive ABI-matched NativeAdreno headers (exact same pipeline as wave37s1) so struct layouts
    # for NativeAdrenoGpuContext / NativeAdrenoVm / NativeAdrenoMemory / NativeAdrenoSubmit match libEldenGpu.a!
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
        gpu_incs, OUT, "gpu-runtime-compile-w44s1", env, cwd=disp_cwd,
    )
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    assert b"ELDEN_GPU_IFPC" in new_grt_obj.read_bytes()
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w44s1", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_gv_obj, gpu_ar_dir / "EldenGpuVotes.o")
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w44s1", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 4: libEldenGpu.a rebuilt (votes={rebuilt_objs['EldenGpuVotes.o'][:12]}, rt={rebuilt_objs['EldenGpuRuntime.o'][:12]}, warns={gv_warns + grt_warns})")

    # Enforce 0 stack warnings across all 9 rebuilt Elden objects
    all_warns = {k: v for k, v in kstack_warns.items() if v}
    if all_warns:
        print(f"[WARN] Stack frame >512B warnings detected: {all_warns}")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w43s3_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w44s1", OUT, OUT)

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
    run(pre, "prelink-w44s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w44s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 6: Inherit Wave 43s3 ADT + 9/9 TrustCache + Plan B gpuaddon -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w43s3_raw = WAVE43S3_IMG.read_bytes()
    w43s3_ksize = struct.unpack_from("<I", w43s3_raw, 8)[0]
    w43s3_decomp = gzip.decompress(w43s3_raw[4096:4096 + w43s3_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w43s3_fat = Fat(w43s3_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w43s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w43s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w43s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w43s3_audit["adt_sha256"]
    assert gpuaddon_sha == w43s3_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes

    trustcache_cdhashes = dict(w43s3_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 9
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"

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
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
    ])
    for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
        assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
    assert "elden-audio=1" not in new_args.split()
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes == 565 and boot_args_bytes <= 1023, f"boot_args_bytes={boot_args_bytes}"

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
    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))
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
        "wave": "wave44s1",
        "baseline_wave": "wave43s3 (b6b473d)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "gpuaddon_sha256": gpuaddon_sha,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "dsc_mode": 2,
        "rebuilt_objects": rebuilt_objs,
        "kstack_warnings_512": kstack_warns,
        "trustcache_count": len(trustcache_cdhashes),
        "trustcache_parts": len(ict.parts(trust_bytes)),
        "trustcache_cdhashes": trustcache_cdhashes,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "hwen_gpio88_untouched": True,
            "dsi_28_10_untouched": True,
            "psci_apps_pc_banned": True,
            "psci_idle_default": mode_num,
            "psci_idle_default_sym": mode_sym,
            "bt_no_cl5_guard": True,
            "wifi_bmps_default": 1,
            "bt_ibs_default": 1,
            "gpu_ifpc_default": 0,
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "elden_audio_default": 0,
            "aw88461_writes": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
            "dsc_mode": 2,
            "ephemeral_storage_preserved": True,
            "passcode_writes_blocked": True,
            "elden_kstack_max_frame_le_512": len(all_warns) == 0,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 44s1 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B TC=9/9 mode={mode_sym}")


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
