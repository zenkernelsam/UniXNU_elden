#!/usr/bin/env python3
"""Wave 29s Champion Certification Build (Wi-Fi Burst/REO + BT Pairing 4x Guard + WcnPower Debounce + Auto-Rotate EldenMotion + SoftKbd Clean):
1. BT Pairing 4x8B Whitelist Unblock (ubc_subr.o):
   - Generates new EldenBtTextGuard.h inheriting all Wave 28j rules + appending 4x8B BT pairing rules
     (0x6c81c, 0x2d5cd0, 0x36fd9c, 0x2d5ce4) into elden_bt_native_rules[], swapped via ubc_subr.overlay.json.
   - Keeps Wave 29r 10 built-in rules (Battery 5 + BT Pairing 4 + SoftKbd 0x3503478 = 10; 60+10=70 <= 96, zero truncation).
   - Zero ADT /chosen/text-fixups edits.
2. BT Coexistence WcnPower.c VREG_OK Transient Debounce (libEldenBluetooth.a):
   - Recompiles WcnPower.o (pure scalar ARM64) with bounded 10x1ms retry on enable==0x80 && !(status&0x80).
   - Runs host TestWcnPower unit test before packaging.
3. Auto-Rotate EldenMotion Restoration (libShengUfs.a):
   - Rebuilds ShengUfs.o with Stage 5 W4 EldenPowerStartup.inc hooks (elden_motion_w2_prepare/start,
     elden_camera_w3_start, elden_wake_w3_start, elden_haptics_native_start) while preserving Wave 28k USB RPC
     (tap/swipe/frame), Wave 19 early-WDT handoff, and default-silent baseline (audio_out=0, haptics 0/0, charger SET=0).
4. Wi-Fi Burst Doorbell Batching + REO Ring Fabric + TX_SLOT_AGED Snapshot (libEldenPcie.a):
   - StationOemEapolCritical.py: transmit() budget 16->4 + batch SW2TCL1 doorbell (dpFlushTx);
     dpPlan()/dpProgramBlocks() complete reoCmd (TLV64 cmd_num), reoStatus, reoReinject (pointers 4*24);
     first TX_SLOT_AGED (bi==0) emits TCL_STALL + CEPWR_TX + DP_RING_RO snapshot.
   - Runs host TestProfileReady (READY + HTT_DRAIN + OEM_SRNG).
Reuses untouched Wave 28w ADT, TrustCache, GPUAddon, and UEFI FD (22f6d1dd...).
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
BASE_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
PROFILE = WORKTREE / "profiles/v91/boot-build"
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
    BASE_NATIVE,
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    LLVM_AR,
    LLVM_NM,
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
    WORK as WAVE19_WORK,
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
    load_py_module,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29r_wifi_bank_dscp_softkbd_clean import (
    W29R_KBD_CLEAN_BLOCK,
    W29R_RULES,
    verify_rules_no_page_cross,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29s (ChampionWifiBtRotKbd)"

W29S_RULES = list(W29R_RULES)

BT_PAIRING_GUARD_RULES = [
    (0x6c81c, bytes.fromhex("ff0301d1fd7b03a9"), bytes.fromhex("20008052c0035fd6")),
    (0x2d5cd0, bytes.fromhex("08a842b9084d0051"), bytes.fromhex("20008052c0035fd6")),
    (0x36fd9c, bytes.fromhex("ff0301d1fd7b03a9"), bytes.fromhex("20008052c0035fd6")),
    (0x2d5ce4, bytes.fromhex("08a842b9084d0051"), bytes.fromhex("20008052c0035fd6")),
]


def render_builtin_rules_c() -> str:
    lines = [
        "\t/* Wave 29s: built-in BatteryUsageUI(5) + BT pairing(4) + SoftKbd clean(1) = 10 rules (60+10=70<=96) */",
        "\tstatic const char *const w29s_rules[] = {",
    ]
    for r in W29S_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29s_rules) / sizeof(w29s_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29s_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def patch_bt_text_guard_h(orig_text: str) -> str:
    arr_start = orig_text.index("static const struct elden_bt_native_rule elden_bt_native_rules[]={")
    arr_end = orig_text.index("\n};", arr_start)
    additions = []
    for off, before_b, after_b in BT_PAIRING_GUARD_RULES:
        assert len(before_b) == 8 and len(after_b) == 8
        token = f"UINT64_C({off})"
        assert token not in orig_text, f"BT guard already has {token}"
        b_csv = ",".join(str(x) for x in before_b)
        a_csv = ",".join(str(x) for x in after_b)
        additions.append(f"{{{token},8,{{{b_csv}}},{{{a_csv}}}}},")
    return orig_text[:arr_end] + "\n" + "\n".join(additions) + orig_text[arr_end:]


def main() -> None:
    print("===================================================================")
    print(" Wave 29s Champion: Wi-Fi Burst/REO + BT Guard/WcnPower + Motion + Kbd")
    print("===================================================================")
    verify_rules_no_page_cross(W29S_RULES)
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
    bt_arg = next(s for s in w28y_lcmd if "libEldenBluetooth.a" in s)
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    ufs_arg = next(s for s in w28y_lcmd if "libShengUfs.a" in s)
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    assert old_pcie_ar.is_file() and old_bt_ar.is_file() and old_ufs_ar.is_file()

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    llvm_env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ['PATH']}")

    # ------------------------------------------------------------------
    # Step 1a: Rebuild ubc_subr.o (EldenBtTextGuard.h +4 BT rules + W29S_RULES=10)
    # ------------------------------------------------------------------
    orig_guard_h = (WAVE28J_WORK / "kernel/EldenBtTextGuard.h").read_text(encoding="utf-8")
    patched_guard_h = patch_bt_text_guard_h(orig_guard_h)
    for off, _, _ in BT_PAIRING_GUARD_RULES:
        assert f"UINT64_C({off}),8," in patched_guard_h
    guard_h_out = OUT / "EldenBtTextGuard.h"
    guard_h_out.write_text(patched_guard_h, encoding="utf-8")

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
    guard_swapped = 0
    for item in ubc_ov["roots"]:
        if item["name"].endswith("/ubc_subr.c"):
            item["external-contents"] = str(ubc_c_out)
            ubc_swapped += 1
        elif item["name"].endswith("/EldenBtTextGuard.h"):
            item["external-contents"] = str(guard_h_out)
            guard_swapped += 1
    assert ubc_swapped >= 1 and guard_swapped >= 1, f"ubc_swapped={ubc_swapped} guard_swapped={guard_swapped}"
    ubc_ov_path = OUT / "ubc_subr.overlay.json"
    ubc_ov_path.write_text(json.dumps(ubc_ov, indent=2) + "\n")

    ubc_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["ubc_subr"]
    ucmd = list(ubc_row["command"])
    new_ubc_obj = OUT / "ubc_subr.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ubc_ov_path)
    ucmd[ucmd.index("-o") + 1] = str(new_ubc_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ucmd[ins_u:]
    run(ucmd, "compile-ubc-subr-w29s", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    for r in W29S_RULES:
        assert r.encode("ascii") in ubc_raw
    for off, before_b, after_b in BT_PAIRING_GUARD_RULES:
        entry_prefix = struct.pack("<QI", off, 8) + before_b
        assert entry_prefix in ubc_raw, f"BT guard entry 0x{off:x} missing from ubc_subr.o!"
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1a ubc_subr.o rebuilt (EldenBtTextGuard +4 BT rules, 60+10=70<=96, 0 FP/SIMD): {new_ubc_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 1b: Rebuild kern_exec.o (Wave 29r clean baseline: 0 MDM writes + w29r one-time unlink)
    # ------------------------------------------------------------------
    wd_text = (WAVE28Y_WORK / "kernel/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    start_anchor = "    elden_poster_snap_clean_w28k(p, scratch);\n"
    end_anchor = "    elden_watchdog_policy_status=error;\n"
    i0 = wd_text.index(start_anchor) + len(start_anchor)
    i1 = wd_text.index(end_anchor, i0)
    wd_patched = wd_text[:i0] + W29R_KBD_CLEAN_BLOCK + wd_text[i1:]
    assert "SuppressAutomaticMinimization" not in wd_patched
    assert "ELDEN_KBD_PREFS clean=%d marker=w29r" in wd_patched
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_text(wd_patched, encoding="utf-8")
    if (WAVE28Y_WORK / "kernel/EldenWave30eUiPayload.h").is_file():
        shutil.copy2(WAVE28Y_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28Y_WORK / "kernel/kern_exec.overlay.json").read_text())
    swapped_wd = 0
    def patch_ke_ov(nodes):
        nonlocal swapped_wd
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(wd_out)
                swapped_wd += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    assert swapped_wd >= 1
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_ke_obj = OUT / "kern_exec.o"
    ke_cmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w29s", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func") == sections(WAVE28Y_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28Y_WORK / "kernel/kern_exec.o", new_ke_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 1b kern_exec.o rebuilt (Wave 29r clean kbd baseline, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 2: Host TestWcnPower + Rebuild WcnPower.o -> libEldenBluetooth.a
    # ------------------------------------------------------------------
    bt_dir = WORKTREE / "drivers/EldenBluetooth"
    test_wcn_bin = OUT / "TestWcnPower"
    run([
        "/usr/bin/gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Wno-misleading-indentation", "-Werror",
        "-I", str(bt_dir),
        str(bt_dir / "TestWcnPower.c"),
        str(bt_dir / "WcnPower.c"),
        "-o", str(test_wcn_bin),
    ], "host-test-wcn-power-compile-w29s", OUT, env=dict(os.environ))
    run([str(test_wcn_bin)], "host-test-wcn-power-run-w29s", OUT, env=dict(os.environ))
    print("[OK] Step 2a Host TestWcnPower PASSED")

    old_wcn_obj = OUT / "WcnPower.old.o"
    old_wcn_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "WcnPower.o"]))
    new_wcn_obj = OUT / "WcnPower.o"
    bt_fs_inc = OUT / "bt_freestanding"
    bt_fs_inc.mkdir(exist_ok=True)
    (bt_fs_inc / "string.h").write_text(
        "#pragma once\n#include <stddef.h>\n"
        "void *memset(void *, int, size_t);\nvoid *memcpy(void *, const void *, size_t);\n"
        "int strcmp(const char *, const char *);\nsize_t strlen(const char *);\n",
        encoding="utf-8",
    )
    run([
        str(CLANG), "--target=arm64-apple-ios17.0", "-std=c11", "-O2",
        "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-nostdinc", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-isystem", "/root/llvm-20/lib/clang/20/include",
        "-I", str(bt_fs_inc),
        "-I", str(bt_dir),
        "-c", str(bt_dir / "WcnPower.c"), "-o", str(new_wcn_obj),
    ], "bt-wcn-power-compile-w29s", OUT, env=env)
    verify_scalar_no_init(new_wcn_obj, OUT, "WcnPower.o")
    assert_zero_fp_simd_obj(new_wcn_obj, "WcnPower.o")
    check_zero_fp_simd_diff(old_wcn_obj, new_wcn_obj, "WcnPower.o")
    new_wcn_sha = sha_file(new_wcn_obj)
    assert new_wcn_sha != sha_file(old_wcn_obj), "WcnPower.o did not change!"

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w29s", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_wcn_obj, bt_ar_dir / "WcnPower.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w29s", OUT, cwd=bt_ar_dir)
    print(f"[OK] Step 2b libEldenBluetooth.a rebuilt (WcnPower VREG_OK 10x1ms debounce, 0 FP/SIMD): {new_wcn_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 3: Rebuild ShengUfs.o (restore Stage 5 W4 EldenPowerStartup.inc hooks + keep Wave 28k USB RPC)
    # ------------------------------------------------------------------
    w19_sdam = WAVE19_WORK / "ufs/EldenSdamRecovery.inc"
    wt_usb_inc = WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc"
    pwr_src = (WORKTREE / "scripts/driver-patches/EldenPowerStartup.inc").read_text(encoding="utf-8")
    pwr_anchor = "        sheng_adsp_probe();"
    assert pwr_src.count(pwr_anchor) == 1, "Expected unique sheng_adsp_probe() in EldenPowerStartup.inc"
    patched_pwr = (
        'extern "C" void elden_motion_w2_prepare(void);\n'
        'extern "C" void elden_motion_w2_start(void);\n'
        'extern "C" void elden_camera_w3_start(void);\n'
        'extern "C" void elden_wake_w3_start(void);\n'
        'extern "C" void elden_haptics_native_start(void);\n'
        + pwr_src.replace(
            pwr_anchor,
            "        elden_motion_w2_prepare();\n"
            "        sheng_adsp_probe();\n"
            "        elden_motion_w2_start();\n"
            "        elden_camera_w3_start();\n"
            "        elden_wake_w3_start();\n"
            "        elden_haptics_native_start();",
            1,
        )
    )

    for sub in ("drivers/EldenUfsWait", "drivers/EldenUfsQueue", "drivers/EldenUfsIdle", "drivers/EldenSmmu"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import NativeSource as ufs_q
    import IdleSource as ufs_ah8
    import EarlySource as ufs_smmu

    ufs_src_dir = OUT / "ufs_src"
    ufs_src_dir.mkdir()
    ufs_files = {
        "NativeUfs.cpp": ufs_smmu.ufs(),
        "RootCommands.h": ufs_q.commands(),
        "EldenUfsCompletion.inc": ufs_q.completion(),
        "RootQueue.h": ufs_q.root_queue(),
        "RootTransportLayout.h": ufs_q.layout(),
        "EldenQueuePrelude.inc": ufs_q.prelude(),
        "EldenPinnedRootXnu.inc": ufs_q.pinned_root(),
        "EldenUfsPrdtAlgorithm.h": ufs_q.header(),
        "TransferPoll.h": ufs_ah8.transfer(),
        "EldenUfsIdle.inc": ufs_ah8.normal_runtime(),
        "EldenSdamRecovery.inc": w19_sdam.read_bytes(),
        "EldenUsbDebugXnu.inc": wt_usb_inc.read_bytes(),
        "EldenPowerStartup.inc": patched_pwr.encode("utf-8"),
    }
    for fname, fdata in ufs_files.items():
        if fname not in ("EldenSdamRecovery.inc", "EldenPowerStartup.inc"):
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(w19_sdam.read_bytes())
    (ufs_src_dir / "EldenPowerStartup.inc").write_bytes(patched_pwr.encode("utf-8"))

    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    ufs_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(res[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    swapped_names = set()
    def patch_ufs_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ufs_files:
                    n["external-contents"] = str(ufs_src_dir / bn)
                    swapped_names.add(bn)
            if "contents" in n:
                patch_ufs_ov(n["contents"])
    patch_ufs_ov(ufs_ov["roots"])
    for must_swap in ("NativeUfs.cpp", "RootCommands.h", "EldenSdamRecovery.inc", "EldenUsbDebugXnu.inc", "EldenPowerStartup.inc"):
        assert must_swap in swapped_names, f"ShengUfs overlay missing {must_swap} (swapped={sorted(swapped_names)})"
    ufs_ov["fallthrough"] = True
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))

    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
        "-I", str(WORKTREE / "drivers/EldenUfsIdle"),
        "-I", str(WORKTREE / "drivers/EldenUfsWait"),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-I", str(WORKTREE / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WORKTREE / "scripts/driver-patches"),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon",
        "-target-feature", "-fp-armv8",
    ] + ufs_cmd[ins_ufs:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w29s", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for m in (b"ELDEN ACK TAP", b"ELDEN ACK SWIPE", b"ELDEN ACK FRAME", b"ELDEN_EARLY_WDT handoff_disable"):
        assert m in ufs_raw, f"Missing marker {m!r} in ShengUfs.o"
    ufs_nm_u = subprocess.check_output([str(LLVM_NM), "-u", str(new_ufs_obj)], text=True)
    for sym in ("_elden_motion_w2_prepare", "_elden_motion_w2_start", "_elden_hid_request_tap", "_elden_preview_request_now"):
        assert sym in ufs_nm_u, f"Missing expected symbol ref {sym} in ShengUfs.o!"
    new_ufs_sha = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract-w29s", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar-w29s", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 3 libShengUfs.a rebuilt (EldenMotion W4 hooks restored + USB RPC kept, 0 FP/SIMD): {new_ufs_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 4: Rebuild Station.o & libEldenPcie.a (Batch Doorbell + Budget 4 + REO Rings + TCL_STALL)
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
    for forbidden in (b"dmb oshst", b"dp.tx[bi].busy=false", b"umac_ensure_awake", b"UMAC_REWAKE"):
        assert forbidden not in s4, f"Forbidden token {forbidden!r} still in derived Station.cpp!"
    for required in (
        b"budget<4",
        b"dpFlushTx(dp,",
        b"TCL_STALL tclO/tclT/wbmO/wbmT/tclH/tclP/wbmH/wbmP",
        b'__asm__ volatile("dsb oshst" ::: "memory");',
        b"TX_DESC_W01 busLo/hiRbmCookie",
        b"TX_SLOT_AGED bi/age/txF/txC",
        b"DP_RING_RO idlH/idlT/s2wH/s2wT/tcl0/wbm0",
    ):
        assert required in s4, f"Required token {required!r} missing in derived Station.cpp!"

    dp_h_derived = sta_oem.dp_header((sta_root / "upstream/WifiDp.h").read_bytes(), single_pdev_bank=True, oem_index_bank=True)
    for forbidden in (b"dmb oshst", b"0x00000204u", b"((dp.pdevId & 0x3u) << 9)", b"(critical ? (1u << 21) : 0u)"):
        assert forbidden not in dp_h_derived, f"Forbidden token {forbidden!r} still in derived WifiDp.h!"
    for required in (
        b"inline void dpFlushTx(",
        b"bool ringDoorbell = true",
        b"arenaAlloc(arena, 4 * 24, &pointersBus)",
        b"!plan(dp.reoCmd,",
        b"!plan(dp.reoStatus,",
        b"!plan(dp.reoReinject,",
        b"program(dp, io, dp.reoCmd, true);",
        b"program(dp, io, dp.reoStatus, false);",
        b"program(dp, io, dp.reoReinject, true);",
        b"0x00000a04u",
    ):
        assert required in dp_h_derived, f"Required token {required!r} missing in derived WifiDp.h!"

    ce_h_derived = sta_oem.ce_header((sta_root.parent / "upstream/WifiCe.h").read_bytes())
    assert b'__asm__ volatile("dmb oshld" ::: "memory");' in ce_h_derived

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
    ], "host-test-profile-ready-compile-w29s", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w29s", OUT, env=llvm_env)
    print("[OK] Step 4a Host TestProfileReady (READY + HTT_DRAIN + OEM_SRNG) PASSED")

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
    ], "wifi-station-compile-w29s", OUT, env=llvm_env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    disasm = subprocess.check_output([str(OBJDUMP), "-d", str(new_sta_obj)], text=True)
    assert "dsb\toshst" in disasm or "dsb oshst" in disasm
    assert "dmb\toshld" in disasm or "dmb oshld" in disasm
    assert "dsb\tosh\n" in disasm or "dsb osh\n" in disasm or "dsb\tosh " in disasm
    new_sta_sha = sha_file(new_sta_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29s", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    weakened_count = weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29s", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 4b libEldenPcie.a rebuilt (batch doorbell + REO rings + TCL_STALL, weakened {weakened_count}, 0 FP/SIMD): {new_sta_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 5: Link native.macho -> Prelink 30/30 -> entry/kernel.macho
    # ------------------------------------------------------------------
    swapped_u = 0
    swapped_k = 0
    new_filelist_lines = []
    for l in w28y_filelist_lines:
        if l.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
            swapped_u += 1
        elif l.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_ke_obj))
            swapped_k += 1
        else:
            new_filelist_lines.append(l)
    assert swapped_u == 1 and swapped_k == 1
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = []
    swapped_pcie = swapped_bt = swapped_ufs = 0
    for s in w28y_lcmd:
        if s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
            swapped_pcie += 1
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
            swapped_bt += 1
        elif s == ufs_arg:
            lcmd.append(f"-Wl,-force_load,{new_ufs_ar}")
            swapped_ufs += 1
        else:
            lcmd.append(s)
    assert swapped_pcie == 1 and swapped_bt == 1 and swapped_ufs == 1
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29s", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    native_bytes = (OUT / "native.macho").read_bytes()
    for req_b in (
        b"TCL_STALL tclO/tclT/wbmO/wbmT/tclH/tclP/wbmH/wbmP",
        b"ELDEN_KBD_PREFS clean=%d marker=w29r",
        b"bluetoothd,6c81c,",
        b"bluetoothd,2d5cd0,",
        b"bluetoothd,36fd9c,",
        b"bluetoothd,2d5ce4,",
        b"dyld_shared_cache_arm64.03,3503478,",
        b"ELDEN_MOTION_EMO2",
    ):
        assert req_b in native_bytes, f"Missing expected token in native.macho: {req_b!r}"
    w29s_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 5 native.macho linked & verified (0 new mod_init): {w29s_native_sha}")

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
    run(pre, "prelink-w29s", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29s", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 6: Package & AVB-sign (reuse untouched Wave 28w ADT/TrustCache/GPUAddon)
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
        "wave": "wave29s-champion-wifi-bt-rot-kbd",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "kern_exec_sha256": new_ke_sha,
        "wcn_power_o_sha256": new_wcn_sha,
        "sheng_ufs_o_sha256": new_ufs_sha,
        "station_o_sha256": new_sta_sha,
        "native_macho_sha256": w29s_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29s_rules_count": len(W29S_RULES),
        "bt_guard_added_offsets": [hex(off) for off, _, _ in BT_PAIRING_GUARD_RULES],
        "w29s_rules": W29S_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29s image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
