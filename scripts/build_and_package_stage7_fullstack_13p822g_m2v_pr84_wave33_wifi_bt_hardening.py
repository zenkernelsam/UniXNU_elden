#!/usr/bin/env python3
"""Wave 33 Build: Wireless Hardening (Wi-Fi HTT wake + post-PTK EAPOL TO_FW + IFF_ALLMULTI + BT 3-bugfix + BlueTool).

Baseline: Wave 32 (HEAD 1de08f3).
NEVER overwrites Wave 32 / Wave 31s2 / Wave 30s2 outputs; writes to dedicated wave33 directories.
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
WAVE29T_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4")
WAVE29X5_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x5-kbd343-bt2007")
WAVE32_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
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
from icon_cpu_trust import cdhash as macho_cdhash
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
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
    weaken_macho_defined_symbols,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave31s2_boot_turbo_touch import (
    BT_SOURCES_MAP,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave33 (Wifi+BtHardening)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def build_wifi_net17_late(out_dir: Path) -> Path:
    net_dir = WORKTREE / "drivers/EldenWifi/net"
    spec = importlib.util.spec_from_file_location("net17_source_w33", net_dir / "Net17Source.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    generated = out_dir / "EldenWifiNet17.cpp"
    net_bytes = mod.source()
    assert b"IFF_ALLMULTI" in net_bytes, "Missing IFF_ALLMULTI in derived EldenWifiNet17.cpp"
    generated.write_bytes(net_bytes)

    row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["WcnPowerNative"]
    command = list(row["command"])
    overlay = json.loads(Path(command[command.index("-ivfsoverlay") + 1]).read_text())
    assert overlay["fallthrough"] is False

    names = {item["name"] for item in overlay["roots"]}
    virtual = json.loads((REPO / "profiles/v91/native-build/plan.json").read_text())["virtual_root"].rstrip("/")
    exported_roots = [
        item["name"][:-len("IOKit/IOLib.h")]
        for item in overlay["roots"]
        if item["name"].endswith("/IOKit/IOLib.h")
    ]
    header_roots = set(exported_roots)
    for i, value in enumerate(command[:-1]):
        if value == "-I" and "/EXPORT_HDRS/" in command[i + 1]:
            header_roots.add(command[i + 1].rstrip("/") + "/")
    for subtree in ("bsd", "osfmk", "libkern", "iokit", "pexpert", "libsa", "EXTERNAL_HEADERS"):
        tree = CLEAN_BT_BASE / "source/xnu" / subtree
        for path in tree.rglob("*.h"):
            relative = path.relative_to(tree).as_posix()
            aliases = [f"{virtual}/research/cpu-full-20261111/tree/.cache/xnu-work/{subtree}/{relative}"]
            export_relative = relative
            if relative.startswith("skywalk/") and "/" in relative[len("skywalk/"):]:
                export_relative = "skywalk/" + path.name
            aliases += [hr + export_relative for hr in header_roots]
            for alias in aliases:
                if alias not in names:
                    overlay["roots"].append({"type": "file", "name": alias, "external-contents": str(path)})
                    names.add(alias)

    directories = set()
    for item in overlay["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            directories.add(str(Path(item["name"]).parent))
            item["external-contents"] = str(generated)
    assert directories
    for directory in directories:
        for name, path in [
            ("nw_abi.h", net_dir / "upstream17/nw_abi.h"),
            ("EldenNet17.h", net_dir / "EldenNet17.h"),
            ("EldenWifiDatapathWave33a.h", net_dir / "EldenWifiDatapathWave33a.h"),
            ("EldenWifiDatapathWave33a.c", net_dir / "EldenWifiDatapathWave33a.c"),
        ]:
            alias = str(Path(directory) / name)
            if any(item["name"] == alias for item in overlay["roots"]):
                raise ValueError(f"Network header alias collision: {alias}")
            overlay["roots"].append({"type": "file", "name": alias, "external-contents": str(path)})

    vfs = out_dir / "net17.overlay.json"
    vfs.write_text(json.dumps(overlay, indent=2) + "\n")
    command[command.index("-ivfsoverlay") + 1] = str(vfs)
    command[command.index("-main-file-name") + 1] = "EldenWifiNet17.cpp"
    raw = out_dir / "EldenWifiNet17.o"
    command[command.index("-o") + 1] = str(raw)
    ins = command.index("-cc1") + 1
    command = command[:ins] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + command[ins:]

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    run(command, "wifi-net17-compile-w33", out_dir, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)

    listed = subprocess.check_output([str(LLVM_NM), str(raw)], text=True)
    initializers = re.findall(r"\b[ts] (__GLOBAL__sub_I_[^\s]+)$", listed, re.M)
    assert len(initializers) == 1, f"Expected 1 initializer, got {initializers}"
    init = initializers[0]
    obj = out_dir / "EldenWifiNet17.late.o"
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=" + init,
        "--redefine-sym=" + init + "=_elden_wifi_net_static_init",
        str(raw), str(obj),
    ], "wifi-net17-late-w33", out_dir)
    assert not any(k.endswith("/__mod_init_func") for k in sections(obj))
    assert_zero_fp_simd_obj(obj, "EldenWifiNet17.late.o")
    return obj


def main() -> None:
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

    w32_lcmd = json.loads((WAVE32_WORK / "kernel/link-command.json").read_text())
    w32_audit = json.loads((
        EDL_WORK
        / "stage7-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu-20261207"
        / "audit-stage7-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu.json"
    ).read_text())

    pcie_arg = next(s for s in w32_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    bt_arg = next(s for s in w32_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    disp_arg = next(s for s in w32_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # ------------------------------------------------------------------
    # Step 1: Rebuild Station.o + EldenWifiNet17.late.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    if str(sta_root) not in sys.path:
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
    s4 = sta_oem.station(s3, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=False, pure_piano_l45=True)
    assert b"dp.ptkReady=keys.pairwiseDone;" in s4
    assert b"owner_io.read(owner_io.owner,0x3004u)&1u" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=False, pure_piano_l45=True,
    )
    assert b"kDpTclToFw" in dp_h_derived and b"txEapolEnc" in dp_h_derived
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
    run([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w33", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    new_net17_obj = build_wifi_net17_late(OUT)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    new_net17_sha = sha_file(new_net17_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w33", OUT, cwd=pcie_ar_dir)
    if (pcie_ar_dir / "WifiRuntimeMsiBinding.o").is_file():
        wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
        shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
        weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w33", OUT, cwd=pcie_ar_dir)
    print(
        f"[OK] Step 1: libEldenPcie.a rebuilt (Station={new_sta_sha[:12]}, Net17={new_net17_sha[:12]}, 0 FP/SIMD)"
    )

    # ------------------------------------------------------------------
    # Step 2: Rebuild BtBridge.o + NativeHost.o -> libEldenBluetooth.a
    # ------------------------------------------------------------------
    bt_driver_dir = WORKTREE / "drivers/EldenBluetooth"
    bt_diag_dir = bt_driver_dir / "diagnostics"
    for p_str in (str(bt_driver_dir), str(bt_diag_dir)):
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import DiscoverySource as bt_disc_src

    w29t_bt_inc = WAVE29T_WORK / "kernel/bt_inc"
    w29x5_btb_c = WAVE29X5_WORK / "kernel/BtBridge.derived.c"
    btb_text = w29x5_btb_c.read_text(encoding="utf-8")
    btb_anchor = "    b->client = 0;\n    ring_clear(&b->to_client);\n    ring_clear(&b->to_uart);"
    btb_patch = (
        "    b->client = 0;\n"
        "    pb_h4_tx_reset(&b->from_client);\n"
        "    b->pending = 0;\n"
        "    b->pending_opcode = 0;\n"
        "    ring_clear(&b->to_client);\n"
        "    ring_clear(&b->to_uart);"
    )
    assert btb_text.count(btb_anchor) == 1, "pb_bridge_disconnect anchor mismatch in BtBridge.derived.c"
    btb_text = btb_text.replace(btb_anchor, btb_patch, 1)
    derived_btb_c = OUT / "BtBridge.derived.c"
    derived_btb_c.write_text(btb_text, encoding="utf-8")

    old_btb_obj = OUT / "BtBridge.old.o"
    old_btb_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "BtBridge.o"]))
    new_btb_obj = OUT / "BtBridge.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0", "-std=c11", "-O2",
        "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-I", str(w29t_bt_inc),
        "-c", str(derived_btb_c), "-o", str(new_btb_obj),
    ], "bt-bridge-compile-w33", OUT, env=env)
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert sections(new_btb_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    new_btb_sha = sha_file(new_btb_obj)

    bt_inc_dir = OUT / "bt_inc"
    bt_inc_dir.mkdir()
    for fname, srcp in BT_SOURCES_MAP.items():
        assert srcp.is_file(), f"Missing BT source {srcp}"
        shutil.copy2(srcp, bt_inc_dir / fname)
    derived_nh_cpp = OUT / "NativeHost.derived.cpp"
    nh_bytes = bt_disc_src.host()
    assert b"consec_drops>=8u" in nh_bytes
    derived_nh_cpp.write_bytes(nh_bytes)

    bsd_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    old_nh_obj = OUT / "NativeHost.old.o"
    old_nh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "NativeHost.o"]))
    new_nh_obj = OUT / "NativeHost.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeUfs.cpp",
        derived_nh_cpp, new_nh_obj,
        [bt_driver_dir, bt_inc_dir], OUT, "bt-native-host-w33",
        after_includes=bsd_after,
    )
    verify_scalar_no_init(new_nh_obj, OUT, "NativeHost.o")
    assert sections(new_nh_obj).get("__DATA/__mod_init_func") == sections(old_nh_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_nh_obj, "NativeHost.o")
    check_zero_fp_simd_diff(old_nh_obj, new_nh_obj, "NativeHost.o")
    new_nh_sha = sha_file(new_nh_obj)

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w33", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    shutil.copy2(new_nh_obj, bt_ar_dir / "NativeHost.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w33", OUT, cwd=bt_ar_dir)
    print(
        f"[OK] Step 2: libEldenBluetooth.a rebuilt (BtBridge={new_btb_sha[:12]}, NativeHost={new_nh_sha[:12]}, 0 FP/SIMD)"
    )

    # ------------------------------------------------------------------
    # Step 3: Anti-regression check on Touch-DMA symbols in libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    dma_obj = OUT / "EldenNvtDmaRoute.o"
    dma_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtDmaRoute.o"]))
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj)], text=True)
    touch_dma_syms = [
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
    ]
    for sym in touch_dma_syms:
        assert sym in dma_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym}!"

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> Trustcache -> AVB
    # ------------------------------------------------------------------
    lcmd = []
    for s in w32_lcmd:
        if s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w33", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE32_WORK / "kernel/native.macho")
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
    run(pre, "prelink-w33", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w33", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in touch_dma_syms:
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym} in native.macho!"
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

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
    assert adt_sha == w32_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w32_audit['adt_sha256']}"

    bluetool_bytes = BLUETOOL_PATH.read_bytes()
    bluetool_sha = sha_bytes(bluetool_bytes)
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
    trim_w33 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w33]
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
        "wave": "wave33-wifi-bt-hardening",
        "baseline_wave": "wave32-ufs-smmu (1de08f3)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w32": adt_sha == w32_audit["adt_sha256"],
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w32": len(ek_bytes) - 55820392,
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_objects": {
            "Station.o": new_sta_sha,
            "EldenWifiNet17.late.o": new_net17_sha,
            "BtBridge.o": new_btb_sha,
            "NativeHost.o": new_nh_sha,
        },
        "bluetool": {
            "path": str(BLUETOOL_PATH),
            "bytes": len(bluetool_bytes),
            "sha256": bluetool_sha,
            "cdhash": bluetool_cdhash,
            "in_trustcache": True,
        },
        "touch_dma_symbols": touch_dma_syms,
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 33 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w32={len(ek_bytes)-55820392:+d}B) "
        f"boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B"
    )


if __name__ == "__main__":
    import traceback
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
