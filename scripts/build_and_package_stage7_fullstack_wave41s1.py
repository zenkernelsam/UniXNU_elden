#!/usr/bin/env python3
"""Wave 39-Sprint 2 Integration Build on top of Wave 39s1 (35c9acb).

Integrates Wave 39s1 + two Sprint 2 high-value items:
1. 01-wifi-pr14-15-16-sleep (from Wave 39s1):
   - Station.o (0xdd vendor IEs, scan age/prune/passive rescan)
   - PianoNativeL45.o (BDF fallback + diagnostics)
   - EldenWifiNet17.late.o (39 channels + real age_ms + passive rescan)
   - WcnPowerNative.o (optional clka1 RPMH_RF_CLK1 non-fatal vote + dynamic rf-clk1=)
2. 02-ufs-depth8-concurrent (from Wave 39s1) + M4 depth=8 safe mode (`dsc=2`):
   - ShengUfs.o (gEldenDataWriteLock in EldenDataStore.inc + Root/SystemOS kBounces=8)
   - NativeRamBlock.o (M4 depth=8 ConcurrentDirect, enabled safely via boot-arg `dsc=2`)
3. 03-bt-host-guard-fix (BT ELDEN_BT_HOST live + QcaBTType0.dylib 2M PHY):
   - Keep single guarded stream rule `bluetoothd,ddd20,a0050034,1f2003d5` in ADT
     `/chosen/text-fixups` & `EldenBtRuntimePayload.h` (`kern_exec.o` synced)
   - Restore `EldenBtTextGuard.h` `elden_bt_stream_rule()` + `elden_bt_stream_identity()`
     bound to patched `bluetoothd` CDHash `e208a031c7c470fb361916db10d732ecece84502` (`ubc_subr.o`)
4. Enforces all hard gates: 0 FP/SIMD, __mod_init_func == 824 B, Prelink 30/30,
   boot-args <= 1023 B, AG-26 0 findings, 5 TrustCache CDHashes green, AVB signed.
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
BASE_XNU = CLEAN_BT_BASE / "xnu"
WAVE30S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
WAVE38S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave38s1-r2")
WAVE38S1_OUT = EDL_WORK / "stage7-fullstack-wave38s1-r2"
WAVE38S1_IMG = WAVE38S1_OUT / "boot-signed-fullstack-wave38s1-r2.img"
WAVE38S1_AUDIT = WAVE38S1_OUT / "audit-stage7-fullstack-wave38s1-r2.json"
ROT_W38_DIR = EDL_WORK / "m2v-w38-rot"
BT_W38_DIR = EDL_WORK / "bt-type0-w38"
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
    str(REPO / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from icon_cpu_trust import append as trust_append_one, cdhash as macho_cdhash
from link_v91_kernel import verify_original_executables
from p2_wireless_runtime_wiring import adt_decode, adt_encode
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33_wifi_bt_hardening import (
    build_wifi_net17_late,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave41s1"
IMG_NAME = "boot-signed-fullstack-wave41s1.img"
AUDIT_NAME = "audit-stage7-fullstack-wave41s1.json"
TITLE = "FullStack-Wave41s1 (AudioReach-Stage4-GlinkProbe)"
SUPPLICANT_BIN = EDL_WORK / "stage7-fullstack-wave40s3/supplicant/unixnu-wpa_supplicant"
SUPPLICANT_META = EDL_WORK / "stage7-fullstack-wave40s3/supplicant/supplicant_meta.json"
OLD_SUPPLICANT_CDHASH_C = "{0x0b,0xfd,0xca,0x98,0x2a,0x1a,0xab,0x33,0x84,0x32,0xac,0x6d,0x7a,0x73,0x83,0x53,0x77,0x06,0x7a,0xcb}"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def c_uint8_array(name: str, data: bytes) -> str:
    vals = ",".join(str(b) for b in data)
    return f"static const uint8_t {name}[]={{{vals}}};\n"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def replace_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected 1 match, got {cnt}"
    return text.replace(old, new, 1)


def obj_symbols(path: Path, defined: bool) -> set[str]:
    return {n for n, v in global_symbols(path).items() if bool(v[0] & 0x0E) == defined}


def main() -> None:
    assert WAVE38S1_WORK.is_dir(), f"Missing Wave 38s1-r2 work dir: {WAVE38S1_WORK}"
    assert WAVE38S1_IMG.is_file(), f"Missing Wave 38s1-r2 img: {WAVE38S1_IMG}"
    assert WAVE38S1_AUDIT.is_file(), f"Missing Wave 38s1-r2 audit: {WAVE38S1_AUDIT}"
    assert (ROT_W38_DIR / "trust.json").is_file()
    assert (BT_W38_DIR / "QcaBTType0.dylib").is_file()
    assert (BT_W38_DIR / "bluetoothd").is_file()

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

    w38_lcmd = json.loads((WAVE38S1_WORK / "kernel/link-command.json").read_text())
    w38_audit = json.loads(WAVE38S1_AUDIT.read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    pcie_arg = next(s for s in w38_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    bt_arg = next(s for s in w38_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    ufs_arg = next(s for s in w38_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    ram_arg = next(s for s in w38_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libRamBlock.a"))
    rtc_arg = next(s for s in w38_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_ram_ar = Path(ram_arg.split(",", 2)[2])
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])

    # Step 0b: Host C11 unit tests for Wave 40 #01 (EldenAudio Stage 1-2)
    audio_dir = WORKTREE / "drivers/EldenAudio"
    t_aud12 = OUT / "test_elden_audio_stage12"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(audio_dir), "-I", str(WORKTREE / "drivers/EldenSmmu"),
        str(audio_dir / "EldenAudioSafetyGate.c"),
        str(audio_dir / "AudioPcm.c"),
        str(audio_dir / "TestEldenAudioStage12.c"),
        "-o", str(t_aud12),
    ], "host-audio-stage12-compile", OUT)
    aud12_out = run([str(t_aud12)], "host-audio-stage12-run", OUT)
    assert "349 checks passed (0 failures)" in aud12_out, f"Expected 349 checks passed in TestEldenAudioStage12, got: {aud12_out.strip().splitlines()[-1]}"
    print(f"[OK] Step 0b-1: TestEldenAudioStage12 PASSED: {aud12_out.strip().splitlines()[-1]}")

    # Step 0b-2: Host C11 unit tests for Wave 40 #03 (EldenAudio Stage 3 GPR/GLINK + Topology, 196/196)
    t_aud3 = OUT / "test_elden_audio_stage3_gpr"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(audio_dir), "-I", str(WORKTREE / "drivers/EldenSmmu"),
        str(audio_dir / "EldenAudioSafetyGate.c"),
        str(audio_dir / "AudioGpr.c"),
        str(audio_dir / "AudioReachTopology.c"),
        str(audio_dir / "TestEldenAudioStage3Gpr.c"),
        "-o", str(t_aud3),
    ], "host-audio-stage3-compile", OUT)
    aud3_out = run([str(t_aud3)], "host-audio-stage3-run", OUT)
    aud3_last = aud3_out.strip().splitlines()[-1]
    assert "196/196" in aud3_out, f"Expected 196/196 in TestEldenAudioStage3Gpr, got: {aud3_last}"
    print(f"[OK] Step 0b-2: TestEldenAudioStage3Gpr PASSED: {aud3_last}")

    # Step 0b-2b: Host C11 unit tests for Wave 41 #01 (EldenAudio Stage 4 "adsp_apps" GLINK probe, 164/164)
    t_aud4 = OUT / "test_elden_audio_stage4_glink"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(audio_dir), "-I", str(WORKTREE / "drivers/EldenSmmu"),
        str(audio_dir / "EldenAudioSafetyGate.c"),
        str(audio_dir / "AudioGpr.c"),
        str(audio_dir / "AudioGlinkProbe.c"),
        str(audio_dir / "TestEldenAudioStage4Glink.c"),
        "-o", str(t_aud4),
    ], "host-audio-stage4-compile", OUT)
    aud4_out = run([str(t_aud4)], "host-audio-stage4-run", OUT)
    aud4_last = aud4_out.strip().splitlines()[-1]
    assert "164/164" in aud4_out, f"Expected 164/164 in TestEldenAudioStage4Glink, got: {aud4_last}"
    print(f"[OK] Step 0b-2b: TestEldenAudioStage4Glink PASSED: {aud4_last}")

    # Step 0b-3: Verify Wave 40 #04 tokens in Net17Source.py generated output
    net17_mod = load_py_module("net17_source_test", WORKTREE / "drivers/EldenWifi/net/Net17Source.py")
    net17_gen_bytes = net17_mod.source()
    for tok in (b"kRsnIe = 46", b"kClearPmksaCache = 89", b"kRsnXe = 457", b"fallback_pmk_len", b"19, 52", b"gAuthUpper", b"find_bss_ie"):
        assert tok in net17_gen_bytes, f"Missing Wave 40 #04 token {tok!r} in generated Net17.cpp"
    print(f"[OK] Step 0b-3: Net17Source.py WPA3-SAE bridge generation verified ({len(net17_gen_bytes)} B)")

    # Step 0b-4: Host C11 ASan+UBSan unit tests for Wave 40 #05 (WPA3-SAE P-256 Dragonfly + EAPOL-Key v0 + IGTK, 58/58)
    sae_test_src = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work/wave40-patches/05-wifi-wpa3-sae-supplicant/test_wpa3_sae_supplicant.c")
    sae_test_bin = OUT / "test_wpa3_sae_supplicant"
    assert sae_test_src.is_file(), f"Missing {sae_test_src}"
    run([
        "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined",
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/station/upstream"),
        str(sae_test_src), "-o", str(sae_test_bin),
    ], "compile-test-wpa3-sae", OUT)
    sae_res = subprocess.run([str(sae_test_bin)], capture_output=True, text=True, check=True)
    assert "58/58 checks passed" in sae_res.stdout and "0 failures" in sae_res.stdout, f"SAE test output unexpected: {sae_res.stdout}"
    print("[OK] Step 0b-4: test_wpa3_sae_supplicant 58/58 PASSED (ASan+UBSan)")

    # ------------------------------------------------------------------
    # Step 1: Rebuild Station.o + PianoNativeL45.o + EldenWifiNet17.late.o -> libEldenPcie.a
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
    assert b"vendorIeLen" in s4 or b"vendorIes" in s4, "Missing 0xdd vendor IE logic in Station.cpp"
    assert b"bad_key" in s4 and b"rsnxe" in s4, "Missing Wave 40 #02 WPA3-SAE logic in Station.cpp"
    assert b"key_is_pmk" in s4 and b"elden_wifi_station_connect_ex" in s4, "Missing Wave 40 #05 Station SAE relay logic in Station.cpp"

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
    run([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w39s1", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    new_l45_obj = OUT / "PianoNativeL45.o"
    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
    run([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45/upstream"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/station"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable"),
        "-I", str(WORKTREE / "drivers/EldenWifi"),
        "-c", str(l45_cpp), "-o", str(new_l45_obj),
    ], "wifi-piano-l45-compile-w39s1", OUT, env=env)
    old_l45_obj = OUT / "PianoNativeL45.old.o"
    old_l45_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "PianoNativeL45.o"]))
    verify_scalar_no_init(new_l45_obj, OUT, "PianoNativeL45.o")
    assert sections(new_l45_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_l45_obj, "PianoNativeL45.o")
    check_zero_fp_simd_diff(old_l45_obj, new_l45_obj, "PianoNativeL45.o")
    new_l45_sha = sha_file(new_l45_obj)

    new_net17_obj = build_wifi_net17_late(OUT)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    new_net17_sha = sha_file(new_net17_obj)

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w39s1", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w39s1", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (sta={new_sta_sha[:12]}, l45={new_l45_sha[:12]}, net17={new_net17_sha[:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2: Rebuild WcnPowerNative.o -> libEldenBluetooth.a (revert clka1 + fix worker battery wait & platform_init_state==1 race)
    # ------------------------------------------------------------------
    for sub in ("drivers/EldenWifi", "drivers/EldenPcie", "drivers/EldenSmmu", "drivers/EldenBluetooth"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import SidebandSource as wcn_sideband
    wcn_bytes = wcn_sideband.source(True)
    assert b"clka1" not in wcn_bytes, "Stale clka1 vote still present in WcnPowerNative.cpp"
    assert b"!elden_wifi_battery_available());i++)IOSleep(10);" in wcn_bytes, "Missing worker battery wait in WcnPowerNative.cpp"
    wcn_cpp = OUT / "WcnPowerNative.cpp"
    wcn_cpp.write_bytes(wcn_bytes)

    wcn_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["WcnPowerNative"]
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
            assert alias not in wcn_existing, f"WcnPower overlay collision: {alias}"
            wcn_ov["roots"].append({"type": "file", "name": alias, "external-contents": str(hpath)})
    wcn_ov_path = OUT / "WcnPowerNative.overlay.json"
    wcn_ov_path.write_text(json.dumps(wcn_ov, indent=2) + "\n")
    new_wcn_obj = OUT / "WcnPowerNative.o"
    wcn_cmd[wcn_cmd.index("-ivfsoverlay") + 1] = str(wcn_ov_path)
    wcn_cmd[wcn_cmd.index("-o") + 1] = str(new_wcn_obj)
    ins_wcn = wcn_cmd.index("-cc1") + 1
    wcn_cmd = wcn_cmd[:ins_wcn] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + wcn_cmd[ins_wcn:]
    run(wcn_cmd, "wcn-power-compile-w39s1", OUT, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)
    old_wcn_obj = OUT / "WcnPowerNative.old.o"
    old_wcn_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "WcnPowerNative.o"]))
    verify_scalar_no_init(new_wcn_obj, OUT, "WcnPowerNative.o")
    assert sections(new_wcn_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_wcn_obj, "WcnPowerNative.o")
    check_zero_fp_simd_diff(old_wcn_obj, new_wcn_obj, "WcnPowerNative.o")
    assert obj_symbols(new_wcn_obj, True) == obj_symbols(old_wcn_obj, True), "WcnPowerNative export delta mismatch"
    new_wcn_sha = sha_file(new_wcn_obj)

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w39s1", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_wcn_obj, bt_ar_dir / "WcnPowerNative.o")

    # Step 2a: Rebuild BtBridge.o via DiscoverySource.bridge() (preserves _elden_bt_discovery_read + fixes PbGuardInit guard=5)
    import DiscoverySource as bt_discovery_src
    btb_src_in = CLEAN_BT_BASE / "units/working/BtBridge/source/BtBridge.c"
    btb_bytes = bt_discovery_src.bridge(btb_src_in.read_bytes())
    assert b"0x2041u" in btb_bytes and b"elden_bt_discovery_read" in btb_bytes
    btb_c = OUT / "BtBridge.c"
    btb_c.write_bytes(btb_bytes)

    btb_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["BtBridge"]
    btb_cmd = list(btb_row["command"])
    btb_ov = json.loads(Path(btb_cmd[btb_cmd.index("-ivfsoverlay") + 1]).read_text())
    def patch_btb_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "BtBridge.c":
                n["external-contents"] = str(btb_c)
            if "contents" in n:
                patch_btb_ov(n["contents"])
    patch_btb_ov(btb_ov["roots"])
    btb_ov_path = OUT / "BtBridge.overlay.json"
    btb_ov_path.write_text(json.dumps(btb_ov, indent=2) + "\n")
    new_btb_obj = OUT / "BtBridge.o"
    btb_cmd[btb_cmd.index("-ivfsoverlay") + 1] = str(btb_ov_path)
    btb_cmd[btb_cmd.index("-o") + 1] = str(new_btb_obj)
    ins_btb = btb_cmd.index("-cc1") + 1
    btb_cmd = btb_cmd[:ins_btb] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + btb_cmd[ins_btb:]
    run(btb_cmd, "bt-bridge-compile-w40s1", OUT, cwd=CLEAN_BT_BASE / "units/working/BtBridge", env=env)
    old_btb_obj = OUT / "BtBridge.old.o"
    old_btb_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "BtBridge.o"]))
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert sections(new_btb_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    assert obj_symbols(new_btb_obj, True) == obj_symbols(old_btb_obj, True), "BtBridge export delta mismatch"
    new_btb_sha = sha_file(new_btb_obj)
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")

    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w39s1", OUT, cwd=bt_ar_dir)
    print(f"[OK] Step 2: libEldenBluetooth.a rebuilt (WcnPowerNative={new_wcn_sha[:12]}, BtBridge guard5-fix={new_btb_sha[:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2b: Wave 40 #01 ADSP AudioReach Stage 1-2 -> libEldenRtc.a
    # ------------------------------------------------------------------
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract-w40s1", OUT, cwd=rtc_ar_dir)
    old_rtc_obj = OUT / "EldenRtc_Native.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_rtc_obj)

    new_pcm_obj = rtc_ar_dir / "AudioPcm.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(audio_dir),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-c", str(audio_dir / "AudioPcm.c"),
        "-o", str(new_pcm_obj),
    ], "audio-pcm-compile-w40s1", OUT, env=env)
    verify_scalar_no_init(new_pcm_obj, OUT, "AudioPcm.o")
    assert sections(new_pcm_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_pcm_obj, "AudioPcm.o")
    new_pcm_sha = sha_file(new_pcm_obj)

    # Wave 40 #03: AudioGpr.o + AudioReachTopology.o (pure scalar ARM64 -mgeneral-regs-only)
    new_gpr_obj = rtc_ar_dir / "AudioGpr.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(audio_dir),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-c", str(audio_dir / "AudioGpr.c"),
        "-o", str(new_gpr_obj),
    ], "audio-gpr-compile-w40s2", OUT, env=env)
    verify_scalar_no_init(new_gpr_obj, OUT, "AudioGpr.o")
    assert sections(new_gpr_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_gpr_obj, "AudioGpr.o")
    new_gpr_sha = sha_file(new_gpr_obj)

    new_topo_obj = rtc_ar_dir / "AudioReachTopology.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(audio_dir),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-c", str(audio_dir / "AudioReachTopology.c"),
        "-o", str(new_topo_obj),
    ], "audio-topo-compile-w40s2", OUT, env=env)
    verify_scalar_no_init(new_topo_obj, OUT, "AudioReachTopology.o")
    assert sections(new_topo_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_topo_obj, "AudioReachTopology.o")
    new_topo_sha = sha_file(new_topo_obj)

    # Wave 41 #01: AudioGlinkProbe.o (pure scalar ARM64 -mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func)
    new_glink_probe_obj = rtc_ar_dir / "AudioGlinkProbe.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(audio_dir),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-c", str(audio_dir / "AudioGlinkProbe.c"),
        "-o", str(new_glink_probe_obj),
    ], "audio-glink-probe-compile-w41s1", OUT, env=env)
    verify_scalar_no_init(new_glink_probe_obj, OUT, "AudioGlinkProbe.o")
    assert sections(new_glink_probe_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_glink_probe_obj, "AudioGlinkProbe.o")
    new_glink_probe_sha = sha_file(new_glink_probe_obj)

    rtc_incs = [
        WORKTREE / "drivers/EldenRtc",
        WORKTREE / "drivers/EldenMic",
        WORKTREE / "drivers/EldenNvt36536",
        WORKTREE / "drivers/EldenPen",
        WORKTREE / "drivers/EldenStorage",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "drivers/EldenHaptics",
        WORKTREE / "drivers/EldenAudio",
        WORKTREE / "drivers/EldenSmmu",
        WORKTREE / "drivers/EldenAppleIdCompat",
    ]
    raw_aud_dev_obj = OUT / "EldenAudioDevice.raw.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        audio_dir / "EldenAudioDevice.cpp", raw_aud_dev_obj,
        rtc_incs, OUT, "audio-dev-compile-w40s1",
    )
    new_aud_dev_obj = rtc_ar_dir / "EldenAudioDevice.late.o"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_EldenAudioDevice.cpp",
        str(raw_aud_dev_obj), str(new_aud_dev_obj),
    ], "audio-dev-strip-init-w40s1", OUT)
    assert sections(new_aud_dev_obj).get("__DATA/__mod_init_func", 0) == 0, "EldenAudioDevice.late.o still has __mod_init_func!"
    assert_zero_fp_simd_obj(new_aud_dev_obj, "EldenAudioDevice.late.o")
    new_aud_dev_sha = sha_file(new_aud_dev_obj)

    new_rtc_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        WORKTREE / "drivers/EldenRtc/Native.cpp", new_rtc_obj,
        rtc_incs, OUT, "rtc-native-w40s1",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_rtc_obj, "EldenRtc/Native.o")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    new_rtc_sha = sha_file(new_rtc_obj)

    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar-w40s1", OUT, cwd=rtc_ar_dir)
    print(f"[OK] Step 2b: libEldenRtc.a rebuilt (AudioPcm={new_pcm_sha[:12]}, AudioGpr={new_gpr_sha[:12]}, AudioTopo={new_topo_sha[:12]}, AudioGlinkProbe={new_glink_probe_sha[:12]}, AudioDev.late={new_aud_dev_sha[:12]}, RtcNative={new_rtc_sha[:12]}, 0 __mod_init_func, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 3: Rebuild ShengUfs.o -> libShengUfs.a (gEldenDataWriteLock + kBounces=8)
    # ------------------------------------------------------------------
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    for sub in ("drivers/EldenUfsWait", "drivers/EldenUfsQueue", "drivers/EldenUfsIdle", "drivers/EldenSmmu"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import NativeSource as ufs_q
    import IdleSource as ufs_ah8
    import EarlySource as ufs_smmu

    assert b"kBounces=8" in (WORKTREE / "drivers/EldenUfsQueue/NativeWindow.inc").read_bytes()
    assert b"gEldenDataWriteLock" in (WORKTREE / "scripts/driver-patches/EldenDataStore.inc").read_bytes()

    w30s2_ufs_src = WAVE30S2_WORK / "kernel/ufs_src"
    sdam_txt = (w30s2_ufs_src / "EldenSdamRecovery.inc").read_text(encoding="utf-8")
    sdam_txt = replace_once(
        sdam_txt,
        "static void eldenSmpReadGic(unsigned id)\n{\n  uint32_t words[8]={};",
        "static void eldenSmpReadGic(unsigned id)\n{\n  unsigned gicRead=0;\n  if(!PE_parse_boot_argn(\"egic-read\",&gicRead,sizeof(gicRead))||gicRead!=1u)return;\n  uint32_t words[8]={};",
        "EldenSdamRecovery.inc egic-read default-off",
    )

    pinned_bytes = ufs_q.pinned_root()
    ufs_src_bytes = ufs_smmu.ufs()
    ufs_src_dir = OUT / "ufs_src"
    ufs_src_dir.mkdir()
    ufs_files = {
        "NativeUfs.cpp": ufs_src_bytes,
        "RootCommands.h": ufs_q.commands(),
        "EldenUfsCompletion.inc": ufs_q.completion(),
        "RootQueue.h": ufs_q.root_queue(),
        "RootTransportLayout.h": ufs_q.layout(),
        "EldenQueuePrelude.inc": ufs_q.prelude(),
        "EldenPinnedRootXnu.inc": pinned_bytes,
        "EldenUfsPrdtAlgorithm.h": ufs_q.header(),
        "TransferPoll.h": ufs_ah8.transfer(),
        "EldenUfsIdle.inc": ufs_ah8.normal_runtime(),
        "EldenSdamRecovery.inc": sdam_txt.encode("utf-8"),
        "EldenUsbDebugXnu.inc": (w30s2_ufs_src / "EldenUsbDebugXnu.inc").read_bytes(),
        "EldenPowerStartup.inc": (w30s2_ufs_src / "EldenPowerStartup.inc").read_bytes(),
        "Dwc3.h": (w30s2_ufs_src / "Dwc3.h").read_bytes(),
        "Dwc3.c": (w30s2_ufs_src / "Dwc3.c").read_bytes(),
    }
    for fname, fdata in ufs_files.items():
        if fname not in ("EldenSdamRecovery.inc", "EldenPowerStartup.inc"):
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(sdam_txt.encode("utf-8"))
    (ufs_src_dir / "EldenPowerStartup.inc").write_bytes((w30s2_ufs_src / "EldenPowerStartup.inc").read_bytes())

    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    def patch_ufs_nodes(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ufs_files:
                    n["external-contents"] = str(ufs_src_dir / bn)
            if "contents" in n:
                patch_ufs_nodes(n["contents"])
    patch_ufs_nodes(ufs_ov["roots"])
    ufs_ov["fallthrough"] = True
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
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + ufs_cmd[ins_ufs:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w39s1", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    new_ufs_sha = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract-w39s1", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar-w39s1", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 3: libShengUfs.a rebuilt (gEldenDataWriteLock + kBounces=8, 0 FP/SIMD): {new_ufs_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 4: Rebuild NativeRamBlock.o -> libRamBlock.a (M4 depth=8, default dsc=0, 0 new BSD/sysctl)
    # ------------------------------------------------------------------
    ram_job = nres["543"]
    ram_ov_src = Path(ram_job["command"][ram_job["command"].index("-ivfsoverlay") + 1])
    ram_ov = json.loads(ram_ov_src.read_text())
    ram_src_dir = OUT / "ram_src"
    ram_src_dir.mkdir()
    orig_ram_dir = CLEAN_BT_BASE / "native/build/project/records/cpu-guard-20261111/tree/build/ram-block/src"
    shutil.copyfile(orig_ram_dir / "NativeRamBlock.cpp", ram_src_dir / "NativeRamBlock.cpp")
    shutil.copyfile(orig_ram_dir / "PersistOverlay.h", ram_src_dir / "PersistOverlay.h")

    run([sys.executable, str(WORKTREE / "scripts/patch-elden-data-store.py"), "--ramblock", str(ram_src_dir)], "patch-ramblock-w39s1", OUT)
    ram_cpp = ram_src_dir / "NativeRamBlock.cpp"
    ram_text = ram_cpp.read_text(encoding="utf-8")
    anchor = "        native_data_persist_gpt_after = native_ufs_store_gpt_check();"
    telemetry = (
        anchor + "\n"
        '        IOLog("ELDEN_RAM_PERSIST state=%u header=%u gpt=%u/%u first=%llu pages=%llu present=%llu loaded=%llu errors=%llu\\n",\n'
        "              (unsigned)native_data_persist_state, (unsigned)native_data_persist_header,\n"
        "              (unsigned)native_data_persist_gpt, (unsigned)native_data_persist_gpt_after,\n"
        "              (unsigned long long)native_data_persist_first_lba, (unsigned long long)native_data_persist_pages,\n"
        "              (unsigned long long)native_data_persist_present, (unsigned long long)native_data_persist_loaded,\n"
        "              (unsigned long long)native_data_persist_errors);"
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
    ] + ram_cmd[ins_ram:]
    ram_cwd = CLEAN_BT_BASE / "native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    run(ram_cmd, "ramblock-compile-w39s1", OUT, cwd=ram_cwd, env=env)

    old_ram_obj = OUT / "NativeRamBlock.old.o"
    old_ram_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ram_ar), "NativeRamBlock.o"]))
    assert sections(new_ram_obj).get("__DATA/__mod_init_func") == sections(old_ram_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ram_obj, "NativeRamBlock.o")
    check_zero_fp_simd_diff(old_ram_obj, new_ram_obj, "NativeRamBlock.o")
    new_ram_imports = obj_symbols(new_ram_obj, False) - obj_symbols(old_ram_obj, False)
    sysctl_imports = {s for s in new_ram_imports if "sysctl" in s.lower()}
    assert not sysctl_imports, f"Forbidden new sysctl imports in NativeRamBlock.o: {sysctl_imports}"
    assert b"data-store-concurrent" in new_ram_obj.read_bytes(), "Missing data-store-concurrent boot-arg in NativeRamBlock.o"
    new_ram_sha = sha_file(new_ram_obj)

    ram_ar_dir = OUT / "ram_ar"
    ram_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ram_ar)], "ram-extract-w39s1", OUT, cwd=ram_ar_dir)
    shutil.copy2(new_ram_obj, ram_ar_dir / "NativeRamBlock.o")
    ram_members = sorted(p.name for p in ram_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ram_ar = ram_ar_dir / "libRamBlock.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ram_ar, *ram_members], "ram-ar-w39s1", OUT, cwd=ram_ar_dir)
    print(f"[OK] Step 4: libRamBlock.a rebuilt (M4 depth=8 dsc=0 default, new_imports={sorted(new_ram_imports)}, 0 sysctl, 0 FP/SIMD): {new_ram_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 4b: 03-bt-host-guard-fix — ADT text-fixups + kern_exec.o + ubc_subr.o
    # ------------------------------------------------------------------
    w38_raw = WAVE38S1_IMG.read_bytes()
    w38_ksz = struct.unpack_from("<I", w38_raw, 8)[0]
    w38_decomp = gzip.decompress(w38_raw[4096:4096 + w38_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w38_fat = Fat(w38_decomp[len(shim) + len(uefi_bytes):])
    w38_adt_bytes = w38_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w38_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w38_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert sha_bytes(w38_adt_bytes) == w38_audit["adt_sha256"], "Base ADT SHA256 mismatch vs Wave 38s1-r2"

    adt_tree = adt_decode(w38_adt_bytes)
    chosen_node = next(c for c in adt_tree["children"] if any(k == "name" and v == b"chosen\x00" for k, _, v in c["props"]))
    old_tf = next(v for k, _, v in chosen_node["props"] if k == "text-fixups")
    non_bt_rules = [x for x in old_tf.split(b"\x00") if x and not x.startswith(b"bluetoothd,")]
    assert len(non_bt_rules) == 4, f"Expected 4 non-bluetoothd rules, got {len(non_bt_rules)}"
    # Wave 39s2 fix (03-bt-host-guard-fix): edl_work/bt-type0-w38/bluetoothd leaves 0xddd20 as
    # cbz w0, 0x1000dddd4 (a0050034), routing com.apple.uart.sk.bluetooth to Skywalk
    # os_channel_create() -> reason=1201 crash loop -> PbGuardStarts (guard=6).
    # Keep the single guarded stream rule (0xddd20 -> nop) in ADT /chosen/text-fixups.
    bt_stream_rule = b"bluetoothd,ddd20,a0050034,1f2003d5"
    new_tf_bytes = b"\x00".join(non_bt_rules + [bt_stream_rule]) + b"\x00"
    chosen_node["props"] = [
        ("text-fixups", len(new_tf_bytes), new_tf_bytes) if k == "text-fixups" else (k, sz, v)
        for k, sz, v in chosen_node["props"]
    ]
    adt_bytes = adt_encode(adt_tree)
    adt_sha = sha_bytes(adt_bytes)

    bluetool_bytes = BLUETOOL_PATH.read_bytes()
    type0_bytes = (BT_W38_DIR / "QcaBTType0.dylib").read_bytes()
    btd_bytes = (BT_W38_DIR / "bluetoothd").read_bytes()
    bluetool_cdhash = macho_cdhash(bluetool_bytes).hex()
    type0_cdhash = macho_cdhash(type0_bytes).hex()
    btd_cdhash = macho_cdhash(btd_bytes).hex()
    assert btd_cdhash == "e208a031c7c470fb361916db10d732ecece84502", f"Unexpected bluetoothd CDHash: {btd_cdhash}"

    payload_h = OUT / "EldenBtRuntimePayload.h"
    payload_h.write_text(
        "#include <stdint.h>\n"
        + c_uint8_array("elden_bt_runtime_payload", bluetool_bytes)
        + c_uint8_array("elden_bt_type0_payload", type0_bytes)
        + c_uint8_array("elden_bt_bluetoothd_payload", btd_bytes)
        + c_uint8_array("elden_bt_runtime_fixups", new_tf_bytes),
        encoding="utf-8",
    )

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    fl_idx = w38_lcmd.index("-filelist")
    w38_fl_lines = Path(w38_lcmd[fl_idx + 1]).read_text().splitlines()
    old_ke_obj = Path(next(line for line in w38_fl_lines if line.endswith("/kern_exec.o")))
    old_ubc_obj = Path(next(line for line in w38_fl_lines if line.endswith("/ubc_subr.o")))

    # Rebuild kern_exec.o with updated EldenBtRuntimePayload.h (elden_bt_runtime_fixups synced to ADT)
    # Copy sibling headers/incs into OUT so quoted #include "EldenBtRuntimePayload.h" resolves in OUT, not WAVE38S1_WORK!
    ke_copied = {}
    for fname in ("EldenBtRuntime.inc", "EldenIconCpuCommon.inc", "EldenWifiServiceAssets.h", "EldenWatchdogPolicy.inc", "EldenWave30eUiPayload.h"):
        src_f = WAVE38S1_WORK / "kernel" / fname
        if src_f.is_file():
            dst_f = OUT / fname
            shutil.copy2(src_f, dst_f)
            ke_copied[fname] = str(dst_f)
    ke_copied["EldenBtRuntimePayload.h"] = str(payload_h)

    # Wave 40-Sprint 3: Embed rebuilt unixnu-wpa_supplicant into EldenWifiServiceAssets.h
    # and sync exact CDHash in EldenIconCpuCommon.inc (elden_wifi_owner_launch).
    assert SUPPLICANT_BIN.is_file(), f"Missing rebuilt supplicant binary: {SUPPLICANT_BIN}"
    supplicant_bytes = SUPPLICANT_BIN.read_bytes()
    supplicant_cdhash = macho_cdhash(supplicant_bytes).hex()
    supplicant_sha256 = hashlib.sha256(supplicant_bytes).hexdigest()
    if SUPPLICANT_META.is_file():
        smeta = json.loads(SUPPLICANT_META.read_text(encoding="utf-8"))
        assert smeta["cdhash"] == supplicant_cdhash, f"Supplicant CDHash mismatch: {supplicant_cdhash} vs {smeta['cdhash']}"
        assert smeta["binary_sha256"] == supplicant_sha256, "Supplicant SHA256 mismatch!"
    assets_h = OUT / "EldenWifiServiceAssets.h"
    assets_txt = assets_h.read_text(encoding="utf-8")
    new_arr = "static const uint8_t elden_wifi_supplicant[]={\n" + ",".join(map(str, supplicant_bytes)) + "\n};"
    assets_txt_new, n_rep = re.subn(
        r"static const uint8_t elden_wifi_supplicant\[\]=\{[^}]+\};",
        lambda _: new_arr,
        assets_txt,
        count=1,
    )
    assert n_rep == 1, f"Expected 1 elden_wifi_supplicant[] array in EldenWifiServiceAssets.h, got {n_rep}"
    assets_h.write_text(assets_txt_new, encoding="utf-8")

    supplicant_cdhash_c = "{" + ",".join(f"0x{b:02x}" for b in bytes.fromhex(supplicant_cdhash)) + "}"
    icon_inc = OUT / "EldenIconCpuCommon.inc"
    icon_txt = icon_inc.read_text(encoding="utf-8")
    assert icon_txt.count(OLD_SUPPLICANT_CDHASH_C) == 1, "Expected 1 old supplicant CDHash in EldenIconCpuCommon.inc"
    icon_inc.write_text(icon_txt.replace(OLD_SUPPLICANT_CDHASH_C, supplicant_cdhash_c, 1), encoding="utf-8")
    # Wave 40-Sprint 3-r2: When UFS M4 dsc=2 persistent Data volume already has an older
    # unixnu-wpa_supplicant on disk, EEXIST must verify bytes and atomically overwrite if changed.
    bt_rt_inc = OUT / "EldenBtRuntime.inc"
    bt_rt_txt = bt_rt_inc.read_text(encoding="utf-8")
    old_eexist = "if(error==EEXIST){extern volatile uint32_t native_data_persist_state;if(native_data_persist_state==2)return 0;}"
    new_eexist = (
        "if(error==EEXIST){extern volatile uint32_t native_data_persist_state;"
        "if(native_data_persist_state==2){"
        "error=vnode_open(path,O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx);"
        "if(error)return error;"
        "if(native_gpu_addon_equal(vp,bytes,length,mode,ctx)){vnode_close(vp,FREAD|FWRITE,ctx);return 0;}"
        "struct vnode_attr tr;VATTR_INIT(&tr);VATTR_SET(&tr,va_data_size,0);"
        "if((error=vnode_setattr(vp,&tr,ctx)))goto done;"
        "}}"
    )
    assert bt_rt_txt.count(old_eexist) == 1, f"Expected 1 EEXIST guard in EldenBtRuntime.inc, got {bt_rt_txt.count(old_eexist)}"
    bt_rt_inc.write_text(bt_rt_txt.replace(old_eexist, new_eexist, 1), encoding="utf-8")
    print(f"[OK] Step 4b-0: Synced unixnu-wpa_supplicant ({len(supplicant_bytes)} B, cdhash={supplicant_cdhash}) into EldenWifiServiceAssets.h, EldenIconCpuCommon.inc & EldenBtRuntime.inc (dsc=2 overwrite)")
    ke_ov = json.loads((WAVE38S1_WORK / "kernel/kern_exec.overlay.json").read_text())
    def patch_ke_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name in ke_copied:
                n["external-contents"] = ke_copied[Path(n["name"]).name]
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")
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
    run(ke_cmd, "compile-kern-exec-w39s2", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    ke_raw = new_ke_obj.read_bytes()
    assert b"QcaBTType0.dylib" in ke_raw
    assert bt_stream_rule in ke_raw, "0xddd20 stream rule missing in kern_exec.o EldenBtRuntimePayload!"
    assert bytes.fromhex(btd_cdhash) in ke_raw, "Patched bluetoothd CDHash missing in kern_exec.o"
    assert bytes.fromhex(bluetool_cdhash) in ke_raw, "BlueTool CDHash missing in kern_exec.o"
    assert bytes.fromhex(supplicant_cdhash) in ke_raw, "Rebuilt unixnu-wpa_supplicant CDHash missing in kern_exec.o"
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 4b-1: kern_exec.o rebuilt (ADT+payload 0xddd20 stream rule synced, 0 FP/SIMD): {new_ke_sha[:12]}")

    # Rebuild ubc_subr.o (strip legacy w29x6 bluetoothd rules; keep 0xddd20 stream guard synced to Wave 38 bluetoothd CDHash)
    ubc_src_text = (WAVE30S2_WORK / "xnu_wave30s2/source/ubc_subr.c").read_text(encoding="utf-8")
    ubc_lines = [ln for ln in ubc_src_text.splitlines(keepends=True) if '"bluetoothd,' not in ln]
    ubc_c_out = OUT / "ubc_subr.c"
    ubc_c_out.write_text("".join(ubc_lines), encoding="utf-8")

    btd_cdhash_c = ",".join(f"0x{b:02x}" for b in bytes.fromhex(btd_cdhash))
    guard_h_out = OUT / "EldenBtTextGuard.h"
    guard_h_out.write_text(
        "/* Wave 38/39: QcaBTType0.dylib + patched/resigned bluetoothd; guard 0xddd20 stream fixup to exact patched CDHash. */\n"
        "#pragma once\n"
        "#include <stdbool.h>\n#include <stdint.h>\n#include <string.h>\n"
        "#define ELDEN_BT_STREAM_OFFSET UINT64_C(0xddd20)\n"
        "static inline bool elden_bt_stream_rule(uint64_t offset,uint32_t bytes,const uint8_t *before,const uint8_t *after){\n"
        "    static const uint8_t original[4]={0xa0,0x05,0x00,0x34};\n"
        "    static const uint8_t replacement[4]={0x1f,0x20,0x03,0xd5};\n"
        "    return offset==ELDEN_BT_STREAM_OFFSET&&bytes==4&&before&&after&&\n"
        "        !memcmp(before,original,4)&&!memcmp(after,replacement,4);\n}\n"
        "static inline bool elden_bt_stream_identity(int32_t cpu,int32_t subtype,int64_t base,const uint8_t *cdhash){\n"
        f"    static const uint8_t expected[20]={{{btd_cdhash_c}}};\n"
        "    return cpu==0x100000c&&subtype==0&&base==0&&cdhash&&!memcmp(cdhash,expected,sizeof(expected));\n}\n",
        encoding="utf-8",
    )
    new_ubc_obj = OUT / "ubc_subr.o"
    ubc_cmd = [x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden") for x in xres["645"]["command"]]
    ubc_ov_idx = ubc_cmd.index("-ivfsoverlay") + 1
    ubc_ov = json.loads(Path(ubc_cmd[ubc_ov_idx]).read_text())
    def patch_ubc_ov(nodes):
        for n in nodes:
            if isinstance(n.get("name"), str) and "/Users/ciscohe/Desktop/UniXNU_elden" in n["name"]:
                n["name"] = n["name"].replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "ubc_subr.c":
                    n["external-contents"] = str(ubc_c_out)
                elif bn == "EldenBtTextGuard.h":
                    n["external-contents"] = str(guard_h_out)
            if "contents" in n:
                patch_ubc_ov(n["contents"])
    patch_ubc_ov(ubc_ov["roots"])
    ubc_ov["fallthrough"] = True
    ubc_ov_path = OUT / "ubc_subr.overlay.json"
    ubc_ov_path.write_text(json.dumps(ubc_ov))
    ubc_cmd[ubc_ov_idx] = str(ubc_ov_path)
    ubc_cmd[ubc_cmd.index("-o") + 1] = str(new_ubc_obj)
    ubc_cmd[ubc_cmd.index("-x") + 2] = str(ubc_c_out)
    ins_u = ubc_cmd.index("-cc1") + 1
    ubc_cmd = ubc_cmd[:ins_u] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(OUT),
    ] + ubc_cmd[ins_u:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ubc_cwd = CLEAN_BT_BASE / "units/working/ubc_subr"
    if not ubc_cwd.exists():
        ubc_cwd = OUT
    run(ubc_cmd, "compile-ubc-subr-w39s2", OUT, cwd=ubc_cwd, env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func", 0) == sections(old_ubc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(old_ubc_obj, new_ubc_obj, "ubc_subr.o")
    assert b"bluetoothd," not in new_ubc_obj.read_bytes(), "Legacy bluetoothd rule still in ubc_subr.o!"
    assert bytes.fromhex(btd_cdhash) in new_ubc_obj.read_bytes(), "Patched bluetoothd CDHash missing in ubc_subr.o EldenBtTextGuard!"
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 4b-2: ubc_subr.o rebuilt (0 legacy w29x6 bluetoothd rules, 0xddd20 stream guard synced to {btd_cdhash[:12]}, cs_native4k kept, 0 FP/SIMD): {new_ubc_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry -> New ADT + W38s1-r2 TrustCache/gpuaddon -> AVB
    # ------------------------------------------------------------------
    new_fl_lines = []
    replaced_ke = replaced_ubc = 0
    for line in w38_fl_lines:
        if line.endswith("/kern_exec.o"):
            new_fl_lines.append(str(new_ke_obj))
            replaced_ke += 1
        elif line.endswith("/ubc_subr.o"):
            new_fl_lines.append(str(new_ubc_obj))
            replaced_ubc += 1
        else:
            new_fl_lines.append(line)
    assert replaced_ke == 1 and replaced_ubc == 1
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w38_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
        elif s == ufs_arg:
            lcmd.append(f"-Wl,-force_load,{new_ufs_ar}")
        elif s == ram_arg:
            lcmd.append(f"-Wl,-force_load,{new_ram_ar}")
        elif s == rtc_arg:
            lcmd.append(f"-Wl,-force_load,{new_rtc_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w39s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE38S1_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init == 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
        "_elden_audio_glink_word",
        "_elden_audio_glink_default_config",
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
    run(pre, "prelink-w39s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w39s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # Append rebuilt unixnu-wpa_supplicant CDHash to TrustCache and verify all 6 CDHashes green
    if bytes.fromhex(supplicant_cdhash) not in trust_bytes:
        trust_bytes, appended_h = trust_append_one(trust_bytes, supplicant_bytes)
        assert appended_h == supplicant_cdhash
    rot_cdhash = macho_cdhash((ROT_W38_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal").read_bytes()).hex()
    lc_cdhash = w38_audit["launchd_plist_cdhash"]
    for label, h in [
        ("BlueTool", bluetool_cdhash),
        ("QcaBTType0.dylib", type0_cdhash),
        ("bluetoothd", btd_cdhash),
        ("NativeAdrenoMetal", rot_cdhash),
        ("launchd.plist", lc_cdhash),
        ("unixnu-wpa_supplicant", supplicant_cdhash),
    ]:
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 5b: All 6 TrustCache CDHashes verified green (incl. unixnu-wpa_supplicant={supplicant_cdhash})")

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
    assert "elden-audio=1" not in new_args.split(), "Default boot-args must keep elden-audio=0 (disabled)!"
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
        "wave": "wave41s1",
        "baseline_wave": "wave40s3 (eeedd68)",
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
        "bt_stream_fixup": bt_stream_rule.decode("ascii"),
        "dsc_mode": 2,
        "rebuilt_objects": {
            "Station.o": new_sta_sha,
            "PianoNativeL45.o": new_l45_sha,
            "EldenWifiNet17.late.o": new_net17_sha,
            "WcnPowerNative.o": new_wcn_sha,
            "BtBridge.o": new_btb_sha,
            "AudioPcm.o": new_pcm_sha,
            "AudioGpr.o": new_gpr_sha,
            "AudioReachTopology.o": new_topo_sha,
            "AudioGlinkProbe.o": new_glink_probe_sha,
            "EldenAudioDevice.late.o": new_aud_dev_sha,
            "EldenRtc/Native.o": new_rtc_sha,
            "ShengUfs.o": new_ufs_sha,
            "NativeRamBlock.o": new_ram_sha,
            "kern_exec.o": new_ke_sha,
            "ubc_subr.o": new_ubc_sha,
        },
        "ramblock_new_imports": sorted(new_ram_imports),
        "trustcache_cdhashes": {
            "bluetool": bluetool_cdhash,
            "type0_dylib": type0_cdhash,
            "bluetoothd": btd_cdhash,
            "rot_bundle": rot_cdhash,
            "launchd_plist": lc_cdhash,
            "unixnu_wpa_supplicant": supplicant_cdhash,
        },
        "supplicant": {
            "binary_bytes": len(supplicant_bytes),
            "binary_sha256": supplicant_sha256,
            "cdhash": supplicant_cdhash,
            "sae_unit_test": "58/58 PASS (ASan+UBSan)",
        },
        "audio_unit_tests": {
            "stage12": "349/349 PASS",
            "stage3_gpr": "196/196 PASS",
            "stage4_glink": "164/164 PASS",
        },
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "elden_audio_default": 0,
            "aw88461_writes": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
            "dsc_mode": 2,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 41s1 image built & verified: {win_img}")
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
