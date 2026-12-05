#!/usr/bin/env python3
"""Wave 29d (3-in-1 Decisive Wave):
1. Settings -> Battery full unblock (5 BatteryUsageUI rules: init 0x28608 + supportsChargingFixedLimit 0xcef8
   + PLBatteryUIBackendModel init 0xb5c8 + queryForBatteryBreakdown 0x24ca4 + 60s sem_wait 0xad30).
2. Native OOP InputUI soft keyboard unblock: revert Wave 29c OOP-disable rules, keep Wave 29b hardware-kbd
   & minimization gates (16 rules), and add 3 UIInputViewSetPlacementAssistantOnScreen breaker rules
   (.03+0x33997dc, .03+0x33997fc, .03+0x3399b80).
3. Wi-Fi WBM_SUM src=0 regression fix: rebuild Station.o & libEldenPcie.a from cleaned
   StationOemEapolCritical.py + ScanHttDrain.py (remove all lockless umac_ensure_awake & bare 0x3004/MHI
   reads/writes, revert EAPOL_M1_CACHE/REPLAY & 350ms settle, keep RESCAN_ARM / TEARDOWN_CREDIT_ABORT /
   HANDSHAKE_STALL 8000ms / REJOIN_ARM dpTxStop).
Reuses Wave 28w ADT (zero /chosen/text-fixups edit), TrustCache, GPUAddon, EldenNvtDmaRoute.o, and Wave 28y BT 2/2.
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
REPO = WORKTREE
BASE_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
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
    LLVM_AR,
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
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    WORK as WAVE28J_WORK,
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29d-batt-kbd-wifi")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29d-batt-kbd-wifi-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29d-batt-kbd-wifi.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29d-batt-kbd-wifi.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29d (Batt+OOPKbd+WifiWBM+BT)"

W29D_RULES = [
    # A. BatteryUsageUI (5 rules): unblock Settings -> Battery completely
    "BatteryUsageUI,28608,064e0194,000080d2",                  # -[BatteryUIController init]: chargingClient = nil
    "BatteryUsageUI,cef8,f657bda9f44f01a9,00008052c0035fd6",   # +[PLBatteryUIBackendModel supportsChargingFixedLimit] -> 0
    "BatteryUsageUI,b5c8,16c20194681640f9,000080d2681640f9",   # -[PLBatteryUIBackendModel init]: chargingClient = nil
    "BatteryUsageUI,24ca4,ff4304d1,c0035fd6",                  # queryForBatteryBreakdown -> ret
    "BatteryUsageUI,ad30,17b90194,20008052",                   # 60s dispatch_semaphore_wait -> mov w0, #1
    # B. GraphicsServices + UIKitCore (16 Wave 29b rules + 3 AssistantOnScreen breaker rules; OOP InputUI restored)
    "dyld_shared_cache_arm64.21,6b145cc,ffc300d1f44f01a9,00008052c0035fd6",  # _GSEventIsHardwareKeyboardAttached -> 0
    "dyld_shared_cache_arm64.03,339bf18,08b431f0083184b9,00008052c0035fd6",  # -[UIKeyboard isMinimized] -> 0
    "dyld_shared_cache_arm64.03,339b7b0,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl isMinimized] -> 0
    "dyld_shared_cache_arm64.03,339c0ac,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl isInHardwareKeyboardMode] -> 0
    "dyld_shared_cache_arm64.03,36ca690,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldMinimizeForHardwareKeyboard] -> 0
    "dyld_shared_cache_arm64.03,3598e68,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldSuppressSoftwareKeyboard] -> 0
    "dyld_shared_cache_arm64.03,3598c94,f85fbca9f65701a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldSuppressSoftwareKeyboardForResponder:ignoringPolicyDelegate:] -> 0
    "dyld_shared_cache_arm64.03,3598c44,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldSuppressSoftwareKeyboardIgnoringPolicyDelegate:] -> 0
    "dyld_shared_cache_arm64.03,359a2b8,28a43190081185b9,00008052c0035fd6",  # -[UIKeyboardImpl hardwareKeyboardAttached] -> 0
    "dyld_shared_cache_arm64.03,3e84adc,a8e3349008fd87b9,00008052c0035fd6",  # -[UIKeyboardImpl isAttachedHardwareKeyboard] -> 0
    "dyld_shared_cache_arm64.03,3489800,fd7bbfa9fd030091,00008052c0035fd6",  # -[UIKeyboardImpl automaticMinimizationEnabled] -> 0
    "dyld_shared_cache_arm64.03,3b88cc8,f44fbea9,c0035fd6",                  # -[UIKeyboardSceneDelegate minimize] -> ret
    "dyld_shared_cache_arm64.03,3b88d18,ffc301d1,c0035fd6",                  # -[UIKeyboardSceneDelegate minimizeWithAnimationStyle:force:] -> ret
    "dyld_shared_cache_arm64.03,3e3ebf4,ff0301d1,c0035fd6",                  # -[UIKeyboard setMinimized:] -> ret
    "dyld_shared_cache_arm64.03,374c538,ffc300d1,c0035fd6",                  # -[UIKeyboard syncMinimizedStateToHardwareKeyboardAttachedState] -> ret
    "dyld_shared_cache_arm64.03,36cae2c,fa67bba9,c0035fd6",                  # -[UIKeyboardImpl setInHardwareKeyboardMode:forceRebuild:shouldMoveKeyboard:] -> ret
    # 3 new UIInputViewSetPlacementAssistantOnScreen breaker rules
    "dyld_shared_cache_arm64.03,33997dc,61ec5e94e01f00b9,00008052e01f00b9",  # hasLocalMinimumKeyboardHeightForScene: -> 0
    "dyld_shared_cache_arm64.03,33997fc,a95c5f94e03f00b9,00008052e03f00b9",  # isMinimized callsite -> 0
    "dyld_shared_cache_arm64.03,3399b80,ea1f40b95f010071,0a0080525f010071",  # csel hard-lock never pick AssistantOnScreen
]


def verify_rules_no_page_cross(rules: list[str]) -> None:
    assert len(rules) <= 30, f"Too many built-in rules ({len(rules)} > 30); would risk overflowing CS_TEXT_FIXUP_MAX=96 with 60 ADT rules"
    for r in rules:
        parts = r.split(",")
        assert len(parts) == 4, f"Bad rule format: {r}"
        _, off_hex, orig_hex, repl_hex = parts
        off = int(off_hex, 16)
        orig_b = bytes.fromhex(orig_hex)
        repl_b = bytes.fromhex(repl_hex)
        assert len(orig_b) == len(repl_b) and len(orig_b) > 0, f"Length mismatch in rule: {r}"
        assert (off & 0xfff) + len(orig_b) <= 0x1000, f"Rule crosses 4K page boundary: {r}"


def render_builtin_rules_c() -> str:
    lines = ["\t/* Wave 29d: built-in BatteryUsageUI + OOP InputUI AssistantOnScreen breaker fixups */",
             "\tstatic const char *const w29d_rules[] = {"]
    for r in W29D_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29d_rules) / sizeof(w29d_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29d_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    print("=================================================================")
    print(" Wave 29d: Battery Unblock + OOP SoftKbd + Wi-Fi WBM Fix + BT 2/2")
    print("=================================================================")
    verify_rules_no_page_cross(W29D_RULES)
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w28y_lcmd = json.loads((WAVE28Y_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28y_lcmd.index("-filelist")
    w28y_filelist_lines = Path(w28y_lcmd[fl_idx + 1]).read_text().splitlines()
    pcie_arg = next(s for s in w28y_lcmd if "libEldenPcie.a" in s)
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    assert old_pcie_ar.is_file(), f"Missing old libEldenPcie.a: {old_pcie_ar}"

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    llvm_env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ['PATH']}")

    # ------------------------------------------------------------------
    # Step 1: Rebuild ubc_subr.o (CS_TEXT_FIXUP_MAX=96 + W29D_RULES)
    # ------------------------------------------------------------------
    orig_ubc_c = (WAVE28J_WORK / "kernel/ubc_subr.c").read_text(encoding="utf-8")
    assert orig_ubc_c.count("#define CS_TEXT_FIXUP_MAX 40") == 1
    parsed_anchor = "\tcs_text_fixup_parsed = cs_text_fixup_count;"
    assert orig_ubc_c.count(parsed_anchor) == 1
    log_anchor = "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 16) {"
    assert orig_ubc_c.count(log_anchor) == 1
    patched_ubc_c = (
        orig_ubc_c
        .replace("#define CS_TEXT_FIXUP_MAX 40", "#define CS_TEXT_FIXUP_MAX 96", 1)
        .replace(parsed_anchor, render_builtin_rules_c() + parsed_anchor, 1)
        .replace(log_anchor, "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 96) {", 1)
    )
    ubc_c_out = OUT / "ubc_subr.c"
    ubc_c_out.write_text(patched_ubc_c, encoding="utf-8")

    ubc_ov = json.loads((WAVE28J_WORK / "kernel/ubc_subr.overlay.json").read_text())
    ubc_swapped = 0
    for item in ubc_ov["roots"]:
        if item["name"].endswith("/ubc_subr.c"):
            item["external-contents"] = str(ubc_c_out)
            ubc_swapped += 1
    assert ubc_swapped >= 1
    ubc_ov_path = OUT / "ubc_subr.overlay.json"
    ubc_ov_path.write_text(json.dumps(ubc_ov, indent=2) + "\n")

    ubc_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["ubc_subr"]
    ucmd = list(ubc_row["command"])
    new_ubc_obj = OUT / "ubc_subr.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ubc_ov_path)
    ucmd[ucmd.index("-o") + 1] = str(new_ubc_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ucmd[ins_u:]
    run(ucmd, "compile-ubc-subr-w29d", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    for r in W29D_RULES:
        assert r.encode("ascii") in ubc_raw
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1 ubc_subr.o rebuilt ({len(W29D_RULES)} rules + CS_TEXT_FIXUP_MAX=96, 0 FP/SIMD): {new_ubc_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 2: Rebuild Station.o & libEldenPcie.a (Wi-Fi WBM regression fix)
    # ------------------------------------------------------------------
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
    s4 = sta_oem.station(s3, oem_target_pdev=False, oem_tcl_v1=True)
    for forbidden in (b"umac_ensure_awake", b"UMAC_REWAKE", b"EAPOL_M1_CACHE", b"EAPOL_M1_REPLAY", b"early_m1"):
        assert forbidden not in s4, f"Forbidden token {forbidden!r} still in derived Station.cpp!"
    for required in (
        b"const bool settle=!tx_ready_ms;",
        b"m1_guard=4000ull;",
        b"RESCAN_ARM tries/step/err/bss",
        b"TEARDOWN_CREDIT_ABORT phase/cred/wait/ev",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
        b"dpTxStop(dp);tx_target_pdev=0;tx_ready_ms=0;m1_last_ms=0;m1_tx_seen=0;m3_seen_flag=false;",
    ):
        assert required in s4, f"Required token {required!r} missing in derived Station.cpp!"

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
    (sta_build_dir / "portable/station/upstream/WifiDp.h").write_bytes(
        sta_oem.dp_header((sta_root / "upstream/WifiDp.h").read_bytes(), single_pdev_bank=True, oem_index_bank=True)
    )
    link_h_derived = sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
    for bad_reg in (b"0x3004u", b"0x01e04040u", b"0x48u", b"0x18u", b"0x38u"):
        assert bad_reg not in link_h_derived, f"Unexpected lockless register {bad_reg!r} in WifiLink.h!"
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(link_h_derived)
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(
        sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(
        sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes())
    )
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)

    test_pr_cpp = sta_build_dir / "portable/station/TestProfileReady.cpp"
    shutil.copy2(sta_root / "TestProfileReady.cpp", test_pr_cpp)
    test_pr_bin = OUT / "TestProfileReady"
    run([
        "/usr/bin/g++", "-std=c++17", "-O2",
        "-DELDEN_TEST_READY=1", "-DELDEN_TEST_HTT_DRAIN=1", "-DELDEN_TEST_OEM_SRNG=1",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        str(test_pr_cpp), "-o", str(test_pr_bin),
    ], "host-test-profile-ready-compile-w29d", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w29d", OUT, env=llvm_env)
    print("[OK] Step 2a Host TestProfileReady (READY + HTT_DRAIN + OEM_SRNG) PASSED")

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
    ], "wifi-station-compile-w29d", OUT, env=llvm_env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29d", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    weakened_count = weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29d", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 2b libEldenPcie.a rebuilt (WBM regression fix, weakened {weakened_count} syms, 0 FP/SIMD): {new_sta_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 3: Link native.macho -> Prelink 30/30 -> entry/kernel.macho
    # ------------------------------------------------------------------
    swapped_u = 0
    new_filelist_lines = []
    for l in w28y_filelist_lines:
        if l.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
            swapped_u += 1
        else:
            new_filelist_lines.append(l)
    assert swapped_u == 1
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = []
    swapped_pcie = 0
    for s in w28y_lcmd:
        if s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
            swapped_pcie += 1
        else:
            lcmd.append(s)
    assert swapped_pcie == 1
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29d", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    native_bytes = (OUT / "native.macho").read_bytes()
    assert b"UMAC_REWAKE" not in native_bytes
    assert b"EAPOL_M1_CACHE" not in native_bytes
    assert b"BatteryUsageUI,cef8," in native_bytes
    assert b"dyld_shared_cache_arm64.03,3399b80," in native_bytes
    w29d_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 3 native.macho linked & verified (0 new mod_init): {w29d_native_sha}")

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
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
    run(pre, "prelink-w29d", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29d", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 4: Package & AVB-sign (reuse untouched Wave 28w ADT/TrustCache/GPUAddon)
    # ------------------------------------------------------------------
    w28w_img = WAVE28W_OUT_WIN / WAVE28W_IMG_NAME
    w28w_raw = w28w_img.read_bytes()
    w28w_ksz = struct.unpack_from("<I", w28w_raw, 8)[0]
    w28w_decomp = gzip.decompress(w28w_raw[4096:4096 + w28w_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28w_fat = Fat(w28w_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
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
        "wave": "wave29d-batt-kbd-wifi",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "station_o_sha256": new_sta_sha,
        "native_macho_sha256": w29d_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29d_rules_count": len(W29D_RULES),
        "w29d_rules": W29D_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29d image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
