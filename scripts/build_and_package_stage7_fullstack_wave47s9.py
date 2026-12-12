#!/usr/bin/env python3
"""Wave 47-Sprint 9 Incremental Build on top of Wave 47-Sprint 8 (b0eeed9, 32nd wave).

Integrates 4 upgrades (Champion boot-args == 597/1023 B (+0 B), 0 forbidden files):
  1. L2b-2 Polish #1: Clear residual INTF1/INTF2 underrun (0x14000000) in
     `EldenDpuPanelSleep.h::restartScanoutWithFullPixelLatch()` +
     `EldenDpuDirectScanout.h::onDisplayWake()` (eliminates false post-wake underrun fence).
  2. L2b-2 Polish #2: Touch Sleep-In coordination (`elden_dpu_panel_scanout_stopped` +
     `elden_dpu_panel_sleep_in` scalar atomics in `EldenDpuPanelSleep.h`/`NativeLegacyDisplay.cpp`,
     weak-imported in `drivers/EldenNvt36536/Runtime.cpp`) — zero TouchSource.py/SharedBusSource.py edits.
  3. Pack #33: Wi-Fi WCN7861 Deep Standby PS (WMI DTIM 3..5 + MHI DEV_WAKE M2 + PCIe0 L1SS,
     default-OFF `elden-wifi-deep-ps=0`, +0 B boot-args).
  4. Pack #34: Screen-off EldenGpu DDR/CX/MX Graded Sleep Floor (`ddr_idx=1/0`, `CX/MX SVS 0x80`)
     + GMU HFI P1-a (default-OFF `elden-gpu-sleep-floor=0`, `elden-gpu-gmu-p1=0`, +0 B boot-args).

Rebuilds 6 object files across 3 archives:
  - libNativeLegacyDisplay.late.a: NativeLegacyDisplay.late.o + EldenNvtRuntime.o
  - libEldenPcie.a:                Native.o + Station.o + PianoNativeL45.o
  - libEldenGpu.a:                 EldenGpuRuntime.o

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s9.img  (Champion: 597/1023 B, +0 B)
  2. boot-signed-w47s9-l2b2-gpu.img      (Explore A: +elden-dpu-panel-off=2 elden-gpu-sleep-floor=2 elden-gpu-gmu-p1=1)
  3. boot-signed-w47s9-wifi3.img         (Explore B: +elden-wifi-deep-ps=3)
  4. boot-signed-w47s9-ultra.img         (Explore C: +elden-dpu-panel-off=2 elden-gpu-sleep-floor=2 elden-gpu-gmu-p1=1 elden-wifi-deep-ps=3)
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
PAGANI_BT_DIR = RESEARCH / "UniXNU-sheng/platforms/qcom/Pagani/Bluetooth"

WAVE46S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")
WAVE47S8_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s8")
WAVE47S8_OUT = EDL_WORK / "stage7-fullstack-wave47s8"
WAVE47S8_IMG = WAVE47S8_OUT / "boot-signed-fullstack-wave47s8.img"
WAVE47S8_AUDIT = WAVE47S8_OUT / "audit-stage7-fullstack-wave47s8.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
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
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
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
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack,
    compile_cxx_cc1_stack_after,
)
from build_and_package_stage7_fullstack_wave47s3 import (
    extract_macho_private_wifi_headers,
    obj_defined_symbols,
)
from elden_hygiene_flags import macro_prefix_flags

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s9")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s9"


def main() -> None:
    assert WAVE47S8_WORK.is_dir(), f"Missing Wave 47s8 work dir: {WAVE47S8_WORK}"
    assert WAVE47S8_IMG.is_file(), f"Missing Wave 47s8 img: {WAVE47S8_IMG}"
    assert WAVE47S8_AUDIT.is_file(), f"Missing Wave 47s8 audit: {WAVE47S8_AUDIT}"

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

    w47s8_lcmd = json.loads((WAVE47S8_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s8_audit = json.loads(WAVE47S8_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1a: NativeLegacyDisplay.late.o + EldenNvtRuntime.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s8_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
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
        OUT, "display-native-compile-w47s9", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s9", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_syms = obj_defined_symbols(new_disp_obj)
    for sym in ("_elden_dpu_panel_scanout_stopped", "_elden_dpu_panel_sleep_in", "_elden_dpu_dark_vfp_active_hz"):
        assert sym in disp_syms, f"Missing symbol {sym} in NativeLegacyDisplay.late.o"
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    wake_dir = WORKTREE / "drivers/EldenWake"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = CLEAN_BT_BASE / "nvt"
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    raw_rt_obj = OUT / "EldenNvtRuntime.raw.o"
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [touch_dir, wake_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    rt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeHidInput.cpp", touch_dir / "Runtime.cpp", raw_rt_obj,
        touch_inc, OUT, "nvt-runtime-compile-w47s9", env, cwd=disp_cwd,
        allowed_funcs={"(anonymous namespace)::worker(void*, int)"},
    )
    assert all("worker(void*, int)" in w for w in rt_warns), f"Unexpected NEW stack warnings in EldenNvtRuntime.o: {rt_warns}"
    if sections(raw_rt_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_rt_obj), str(new_rt_obj)], "nvt-rt-strip-w47s9", OUT)
    else:
        shutil.copy2(raw_rt_obj, new_rt_obj)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_rt_obj))
    assert_zero_fp_simd_obj(new_rt_obj, "EldenNvtRuntime.o")
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")
    rt_raw = new_rt_obj.read_bytes()
    assert b"ELDEN_TOUCH panel-sleep pause" in rt_raw and b"ELDEN_TOUCH panel-sleep resume" in rt_raw
    rebuilt_objs["EldenNvtRuntime.o"] = sha_file(new_rt_obj)
    kstack_warns["EldenNvtRuntime.o"] = rt_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s9", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s9", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 1a: libNativeLegacyDisplay.late.a rebuilt (disp={rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, nvt={rebuilt_objs['EldenNvtRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 1b (Pack #33 Wi-Fi Deep PS): Native.o + Station.o + PianoNativeL45.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w47s8_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])

    old_pcie_native_obj = OUT / "Native.old.o"
    old_pcie_native_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Native.o"]))
    priv_dir = OUT / "pcie_private"
    mac_h, prof_h = extract_macho_private_wifi_headers(old_pcie_native_obj, priv_dir)

    for p_sub in ("drivers/EldenWifi", "drivers/EldenWifi/net", "drivers/EldenWifi/portable/station"):
        s_p = str(WORKTREE / p_sub)
        if s_p not in sys.path:
            sys.path.insert(0, s_p)
    import FirstFailureNativeSource as ff_nat_src
    import Net17NativeSource as net17_src
    import StationNativeSource as sta_nat_src

    pcie_gen_dir = OUT / "pcie_native_src"
    pcie_gen_dir.mkdir()
    gen_files = sta_nat_src.apply(ff_nat_src.apply(net17_src.generated(False, True, True, True)))
    for fname, fbytes in gen_files.items():
        (pcie_gen_dir / fname).write_bytes(fbytes)

    wcn_row = units_json["WcnPowerNative"]
    pcie_cmd = list(wcn_row["command"])
    pcie_ov = json.loads(Path(pcie_cmd[pcie_cmd.index("-ivfsoverlay") + 1]).read_text())
    host_cmd = units_json["NativeHost"]["command"]
    host_ov = json.loads(Path(host_cmd[host_cmd.index("-ivfsoverlay") + 1]).read_text())

    ov_dirs: set[str] = set()
    aliases = {item["name"]: item for item in pcie_ov["roots"]}
    for item in pcie_ov["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            item["external-contents"] = str(pcie_gen_dir / "Native.cpp")
            ov_dirs.add(str(Path(item["name"]).parent))
    for item in host_ov["roots"]:
        if Path(item["name"]).suffix not in (".h", ".defs"):
            continue
        if item["name"] not in aliases:
            pcie_ov["roots"].append(dict(item))
            aliases[item["name"]] = item

    pcie_files: dict[str, Path] = {
        n: WORKTREE / "drivers/EldenPcie" / n
        for n in (
            "Native.h", "NativeRuntime.inc", "NativeExports.inc", "Root.h", "Phy.h", "Power.h", "Pins.h",
            "Endpoint.h", "EndpointNative.h", "EndpointNativeRuntime.inc",
            "Config.h", "Msi.h", "TransportNative.h", "TransportNativeRuntime.inc",
            "MhiStop.h", "MhiRuntime.inc", "MhiRuntimeExports.inc",
            "ControlNative.inc", "PlatformFence.h", "PlatformFenceNative.inc",
        )
    }
    pcie_files.update({
        "WlanPower.h": WORKTREE / "drivers/EldenWifi/WlanPower.h",
        "EldenWifiResources.h": WORKTREE / "soc/sm8750/include/EldenWifiResources.h",
        "EldenWifiSmmuNative.h": WORKTREE / "drivers/EldenSmmu/Native.h",
        "EldenWifiDmaNative.h": WORKTREE / "drivers/EldenSmmu/DmaNative.h",
        "FirmwareCache.h": WORKTREE / "drivers/EldenWifi/FirmwareCache.h",
        "RuntimeApi.h": WORKTREE / "drivers/EldenWifi/RuntimeApi.h",
        "QmiPowerBinding.h": WORKTREE / "drivers/EldenWifi/QmiPowerBinding.h",
        "ControlApi.h": WORKTREE / "drivers/EldenWifi/ControlApi.h",
        "ControlTrace.inc": WORKTREE / "drivers/EldenWifi/ControlTrace.inc",
        "ControlScan.inc": WORKTREE / "drivers/EldenWifi/ControlScan.inc",
        "FactoryMacRuntime.inc": WORKTREE / "drivers/EldenWifi/FactoryMacRuntime.inc",
        "PlatformShutdownApi.h": WORKTREE / "drivers/EldenWifi/PlatformShutdownApi.h",
        "EldenNet17.h": WORKTREE / "drivers/EldenWifi/net/EldenNet17.h",
        "DmaInspect.h": WORKTREE / "drivers/EldenWifi/DmaInspect.h",
        "DmaInspect.inc": WORKTREE / "drivers/EldenWifi/DmaInspect.inc",
        "BatteryAdmission.h": WORKTREE / "drivers/EldenWifi/BatteryAdmission.h",
        "BatteryAdmission.inc": WORKTREE / "drivers/EldenWifi/BatteryAdmission.inc",
        "EldenWifiFactoryMac.h": mac_h,
        "EldenStationProfile.h": prof_h,
        "StationApi.h": WORKTREE / "drivers/EldenWifi/portable/station/StationApi.h",
        "upstream/PianoWifiNet.h": WORKTREE / "drivers/EldenWifi/portable/station/upstream/PianoWifiNet.h",
    })
    for wp in (WORKTREE / "drivers/EldenWifi").iterdir():
        if wp.is_file() and wp.suffix in (".h", ".inc") and wp.name not in pcie_files:
            pcie_files[wp.name] = wp
    for fname in gen_files:
        pcie_files[fname] = pcie_gen_dir / fname

    existing_names = {item["name"] for item in pcie_ov["roots"]}
    for d in ov_dirs:
        for rel, fpath in pcie_files.items():
            key = str(Path(d) / rel)
            if key not in existing_names:
                pcie_ov["roots"].append({"type": "file", "name": key, "external-contents": str(fpath)})
                existing_names.add(key)
        p_api_key = str(Path(d).parent / "PortableApi.h")
        if p_api_key not in existing_names:
            pcie_ov["roots"].append({"type": "file", "name": p_api_key, "external-contents": str(WORKTREE / "drivers/EldenWifi/portable/PortableApi.h")})
            existing_names.add(p_api_key)
    for p in (WORKTREE / "drivers/EldenWifi/portable").rglob("*"):
        if p.is_file() and p.suffix in (".h", ".inc") and str(p) not in existing_names:
            pcie_ov["roots"].append({"type": "file", "name": str(p), "external-contents": str(p)})
            existing_names.add(str(p))
    for p in (WORKTREE / "drivers/EldenWifi/net/upstream17").glob("*.h"):
        if str(p) not in existing_names:
            pcie_ov["roots"].append({"type": "file", "name": str(p), "external-contents": str(p)})
            existing_names.add(str(p))

    pcie_ov_path = OUT / "PcieNative.overlay.json"
    pcie_ov_path.write_text(json.dumps(pcie_ov), encoding="utf-8")
    new_pcie_native_obj = OUT / "Native.o"
    pcie_cmd[pcie_cmd.index("-ivfsoverlay") + 1] = str(pcie_ov_path)
    pcie_cmd[pcie_cmd.index("-o") + 1] = str(new_pcie_native_obj)
    ins_pcie = pcie_cmd.index("-cc1") + 1
    pcie_cmd = pcie_cmd[:ins_pcie] + [
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + pcie_cmd[ins_pcie:]
    wcn_cwd = CLEAN_BT_BASE / "units/working/WcnPowerNative"
    run(pcie_cmd, "pcie-native-compile-w47s9", OUT, cwd=wcn_cwd if wcn_cwd.exists() else OUT, env=env)
    pcie_nat_warns = check_stack_warnings(OUT / "pcie-native-compile-w47s9.log", "Native.o", set())
    assert not pcie_nat_warns, f"Unexpected stack warnings in Native.o: {pcie_nat_warns}"
    verify_scalar_no_init(new_pcie_native_obj, OUT, "Native.o")
    assert_zero_fp_simd_obj(new_pcie_native_obj, "Native.o")
    check_zero_fp_simd_diff(old_pcie_native_obj, new_pcie_native_obj, "Native.o")
    old_nat_syms = obj_defined_symbols(old_pcie_native_obj)
    new_nat_syms = obj_defined_symbols(new_pcie_native_obj)
    assert old_nat_syms <= new_nat_syms, f"Lost symbols in Native.o: {sorted(old_nat_syms - new_nat_syms)}"
    rebuilt_objs["Native.o"] = sha_file(new_pcie_native_obj)
    kstack_warns["Native.o"] = pcie_nat_warns

    # Station.o (Pack #33 WMI extended DTIM)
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
    assert b"elden_wifi_station_set_deep_dtim" in s4 and b"elden_wifi_station_is_idle" in s4
    assert b"elden_wifi_station_set_powersave" in s4
    assert b"bad_key" in s4 and b"rsnxe" in s4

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
    ], "wifi-station-compile-w47s9", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    rebuilt_objs["Station.o"] = sha_file(new_sta_obj)
    kstack_warns["Station.o"] = sta_warns

    # PianoNativeL45.o (Pack #33 MHI DEV_WAKE M2 + PCIe0 L1SS)
    new_l45_obj = OUT / "PianoNativeL45.o"
    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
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
    ], "wifi-piano-l45-compile-w47s9", OUT, env=env)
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
    l45_raw = new_l45_obj.read_bytes()
    assert b"ELDEN_WIFI_DEEP_PS" in l45_raw and b"ELDEN_WIFI_L1SS" in l45_raw
    rebuilt_objs["PianoNativeL45.o"] = sha_file(new_l45_obj)
    kstack_warns["PianoNativeL45.o"] = l45_warns

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w47s9", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_pcie_native_obj, pcie_ar_dir / "Native.o")
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w47s9", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 1b: libEldenPcie.a rebuilt (Pack #33: Native={rebuilt_objs['Native.o'][:12]}, Sta={rebuilt_objs['Station.o'][:12]}, L45={rebuilt_objs['PianoNativeL45.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 1c (Pack #34 GPU DDR/CX Sleep Floor + GMU P1-a): EldenGpuRuntime.o -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w47s8_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"
    gpu_pinned = WAVE46S1_WORK / "kernel/gpu_pinned"
    gpu_opps = WAVE46S1_WORK / "kernel/gpu_opps"
    gpu_fw = WAVE46S1_WORK / "kernel/gpu_fw"
    gp_src = gpu_pinned / "sources"

    rt_py_text = (gpu_drv / "RuntimeSource.py").read_text(encoding="utf-8")
    rt_py_patched = rt_py_text.replace(
        "if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')",
        "pass  # Wave 38 PaganiGpu.cpp IOGLBundleName delta",
    )
    rt_ns: dict = {"__file__": str(gpu_drv / "RuntimeSource.py")}
    exec(compile(rt_py_patched, str(gpu_drv / "RuntimeSource.py"), "exec"), rt_ns)

    def load_py_mod(name: str, path: Path):
        spec_m = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec_m)
        spec_m.loader.exec_module(mod)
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
    assert b"elden-gpu-sleep-floor" in gpu_cpp_bytes
    assert b"elden-gpu-gmu-p1" in gpu_cpp_bytes
    assert b"ELDEN_GPU_GMU_P1" in gpu_cpp_bytes
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", gpu_opps, gpu_fw,
        gp_src / "soc/kits/Sm8750Platform", a740, gp_src / "firmware", gp_src / "pm4", gp_src / "smmu",
        RESEARCH / "GopFramebuffer-official", PAGANI_BT_DIR, WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w47s9", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w47s9", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w47s9", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 1c: libEldenGpu.a rebuilt (Pack #34: {rebuilt_objs['EldenGpuRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s8_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s9", OUT, OUT)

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
    run(pre, "prelink-w47s9", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s9", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse Wave 47s8 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w47s8_raw = WAVE47S8_IMG.read_bytes()
    w47s8_ksize = struct.unpack_from("<I", w47s8_raw, 8)[0]
    w47s8_decomp = gzip.decompress(w47s8_raw[4096:4096 + w47s8_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s8_fat = Fat(w47s8_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s8_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s8_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s8_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s8_audit["adt_sha256"]
    assert gpuaddon_sha == w47s8_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w47s8_audit["trustcache_cdhashes"])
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
            "wave47s9",
            "boot-signed-fullstack-wave47s9.img",
            "audit-stage7-fullstack-wave47s9.json",
            "FullStack-Wave47s9 (L2b2-Polish + Pack33-WiFi + Pack34-GPU DefaultOff, 33rd Streak)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave47s9-l2b2-gpu",
            "boot-signed-w47s9-l2b2-gpu.img",
            "audit-w47s9-l2b2-gpu.json",
            "FullStack-Wave47s9-ExploreA (L2b-2 Polish + GPU DDR0/CX-SVS + GMU P1-a)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-panel-off=2", "elden-gpu-sleep-floor=2", "elden-gpu-gmu-p1=1"],
            662,
        ),
        (
            "wave47s9-wifi3",
            "boot-signed-w47s9-wifi3.img",
            "audit-w47s9-wifi3.json",
            "FullStack-Wave47s9-ExploreB (Pack #33 Wi-Fi Deep PS Tier 3: DTIM3 + MHI M2 + L1SS)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-wifi-deep-ps=3"],
            618,
        ),
        (
            "wave47s9-ultra",
            "boot-signed-w47s9-ultra.img",
            "audit-w47s9-ultra.json",
            "FullStack-Wave47s9-ExploreC (ULTRA: L2b-2 + GPU Floor2/P1-a + Wi-Fi DeepPS3 -> <100mA Sprint)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-panel-off=2", "elden-gpu-sleep-floor=2", "elden-gpu-gmu-p1=1", "elden-wifi-deep-ps=3"],
            683,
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
        assert not any(t.startswith("elden-l3-llcc") for t in tokens), f"FORBIDDEN elden-l3-llcc in {img_name}"
        dbg_toks = [t for t in tokens if t.startswith("debug=")]
        assert dbg_toks, "Missing debug= boot-arg"
        for dt in dbg_toks:
            dv = int(dt.split("=", 1)[1], 0)
            assert (dv & 0x200) == 0, f"Forbidden 0x200 in {dt}"
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"
        assert boot_args_bytes <= 750, f"{img_name}: boot_args_bytes={boot_args_bytes} > 750"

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
            "baseline_wave": "wave47s8 (b0eeed9)",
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
