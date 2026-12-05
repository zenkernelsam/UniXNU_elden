#!/usr/bin/env python3
"""Wave 29e (Wi-Fi ARM64 Write-Combine Barrier Fix + SoftKbd iPad Assistant Full Seal):
1. Wi-Fi ARM64 DMA / Write-Combine barrier fixes (StationOemEapolCritical.py -> WifiDp.h / WifiCe.h / Station.cpp):
   - publishBarrier() & barrier_io_write(): dmb oshst -> dsb oshst (drain SM8750 Oryon Normal-NC WC buffer before PCIe BAR0 doorbell)
   - dpdetail::put32(): single 32-bit aligned volatile write *(volatile uint32_t *)at = v
   - dpdetail::load() & cedetail::load(): dmb oshld under __aarch64__
   - dpPoll() dp.txComp tail pointer write: dsb osh before r.r2 + 4
   - Remove txAge > 120 forced busy clear (log TX_SLOT_AGED only); log TX_DESC_W01 (w0/w1) in tx_diagnostic
2. W29E_RULES (29 built-in rules <= 30, CS_TEXT_FIXUP_MAX=96, zero ADT /chosen/text-fixups edit):
   - A. BatteryUsageUI: retain all 5 Wave 29d rules (28608, cef8, b5c8, 24ca4, ad30)
   - B. GraphicsServices + UIKitCore: retain _GSEventIsHardwareKeyboardAttached=0 + 12 core HW-kbd/minimization
        rules + 3 Wave 29d AssistantOnScreen breaker rules (drop 3e3ebf4, 3b88cc8, 374c538) + 8 new iPad
        AssistantOnScreen exit & OOP class-method/UIDevice hardware-keyboard gate rules.
Reuses untouched Wave 28w ADT, TrustCache, GPUAddon, EldenNvtDmaRoute.o, and Wave 28y BT 2/2.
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29m-applekbd-btpair-live")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29m-applekbd-btpair-live-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29m-applekbd-btpair-live.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29m-applekbd-btpair-live.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29m (AppleKbd+BtPairLive)"

W29E_RULES = [
    # A. BatteryUsageUI (5 rules, 2/2 PASS)
    "BatteryUsageUI,28608,064e0194,000080d2",
    "BatteryUsageUI,cef8,f657bda9f44f01a9,00008052c0035fd6",
    "BatteryUsageUI,b5c8,16c20194681640f9,000080d2681640f9",
    "BatteryUsageUI,24ca4,ff4304d1,c0035fd6",
    "BatteryUsageUI,ad30,17b90194,20008052",
    # B. Bluetooth Pairing 4x (Gemini verified: Extended Create Connection + Extended Advertising -> 1)
    "bluetoothd,6c81c,ff0301d1fd7b03a9,20008052c0035fd6",
    "bluetoothd,2d5cd0,08a842b9084d0051,20008052c0035fd6",
    "bluetoothd,36fd9c,ff0301d1fd7b03a9,20008052c0035fd6",
    "bluetoothd,2d5ce4,08a842b9084d0051,20008052c0035fd6",
    # C. Core SoftKbd rules (13 rules; total 22 <= 30, 60 + 22 = 82 <= CS_TEXT_FIXUP_MAX=96, ZERO clipping!)
    "dyld_shared_cache_arm64.21,6b145cc,ffc300d1f44f01a9,00008052c0035fd6",
    "dyld_shared_cache_arm64.03,339bf18,08b431f0083184b9,00008052c0035fd6",
    "dyld_shared_cache_arm64.03,339b7b0,f657bda9f44f01a9,00008052c0035fd6",
    "dyld_shared_cache_arm64.03,339c0ac,f657bda9f44f01a9,00008052c0035fd6",
    "dyld_shared_cache_arm64.03,3399b4c,e81a33f0009940f9,e81a33b0004541f9",
    "dyld_shared_cache_arm64.03,3399be8,e81a33b0004941f9,e81a33b0004541f9",
    "dyld_shared_cache_arm64.03,3399c80,e81a339000d945f9,e81a33b0004541f9",
    "dyld_shared_cache_arm64.03,3e9df40,c8c232b0004941f9,c8c232b0004541f9",
    "dyld_shared_cache_arm64.03,3e9df50,74060034,33000014",
    "dyld_shared_cache_arm64.03,339cd4c,f44fbea9fd7b01a9,00008052c0035fd6",
    "dyld_shared_cache_arm64.03,36cb040,f85fbca9f65701a9,20008052c0035fd6",
    "dyld_shared_cache_arm64.03,36cb114,f657bda9f44f01a9,20008052c0035fd6",
    "dyld_shared_cache_arm64.03,3395938,ff0301d1f44f02a9,00008052c0035fd6",
]


def verify_rules_no_page_cross(rules: list[str]) -> None:
    assert len(rules) <= 30, f"Too many built-in rules ({len(rules)} > 30); would risk overflowing CS_TEXT_FIXUP_MAX=96 with 60 ADT rules"
    seen: set[tuple[str, int]] = set()
    for r in rules:
        parts = r.split(",")
        assert len(parts) == 4, f"Bad rule format: {r}"
        target, off_hex, orig_hex, repl_hex = parts
        off = int(off_hex, 16)
        assert (target, off) not in seen, f"Duplicate rule target/offset: {r}"
        seen.add((target, off))
        orig_b = bytes.fromhex(orig_hex)
        repl_b = bytes.fromhex(repl_hex)
        assert len(orig_b) == len(repl_b) and len(orig_b) > 0, f"Length mismatch in rule: {r}"
        assert (off & 0xfff) + len(orig_b) <= 0x1000, f"Rule crosses 4K page boundary: {r}"


def render_builtin_rules_c() -> str:
    lines = ["\t/* Wave 29e: built-in BatteryUsageUI + OOP InputUI iPad AssistantOnScreen full-seal fixups */",
             "\tstatic const char *const w29e_rules[] = {"]
    for r in W29E_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29e_rules) / sizeof(w29e_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29e_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    print("===================================================================")
    print(" Wave 29e: Wi-Fi ARM64 DSB/WC Fix + SoftKbd iPad Assistant Seal")
    print("===================================================================")
    verify_rules_no_page_cross(W29E_RULES)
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
    # Step 1: Rebuild ubc_subr.o (CS_TEXT_FIXUP_MAX=96 + W29E_RULES)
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
    run(ucmd, "compile-ubc-subr-w29e", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    for r in W29E_RULES:
        assert r.encode("ascii") in ubc_raw
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1 ubc_subr.o rebuilt ({len(W29E_RULES)} rules + CS_TEXT_FIXUP_MAX=96, 0 FP/SIMD): {new_ubc_sha[:16]}...")


    # ------------------------------------------------------------------
    # Step 1b: Rebuild kern_exec.o with AppleKeyboards in Managed .GlobalPreferences.plist
    # ------------------------------------------------------------------
    WAVE28V_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28v-bt-batt-kbd")
    wd_text = (WAVE28V_WORK / "kernel/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    gp_old = '        static const char mp_ti[] = "/private/var/Managed Preferences/mobile/com.apple.TextInput.preferences.plist";'
    gp_decl = (
        gp_old + '\n'
        '        static const char mp_gp[] = "/private/var/Managed Preferences/mobile/.GlobalPreferences.plist";\n'
        '        static const char gp_body[] =\n'
        '            "<?xml version=\\"1.0\\" encoding=\\"UTF-8\\"?>"\n'
        '            "<!DOCTYPE plist PUBLIC \\"-//Apple//DTD PLIST 1.0//EN\\" \\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\\">"\n'
        '            "<plist version=\\"1.0\\"><dict>"\n'
        '            "<key>AppleKeyboards</key><array><string>en_US@hw=Automatic;sw=QWERTY</string></array>"\n'
        '            "<key>AppleKeyboardsExpanded</key><integer>1</integer>"\n'
        '            "</dict></plist>\\n";'
    )
    assert gp_old in wd_text
    wd_text = wd_text.replace(gp_old, gp_decl, 1)
    gp_write_old = '        } else {\n            ti_err = mp_err;\n        }\n        int marker_exists = 0;'
    gp_write_new = (
        '        } else {\n'
        '            ti_err = mp_err;\n'
        '        }\n'
        '        int gp_err = 0;\n'
        '        if (!mp_err && copyout(mp_gp, scratch, sizeof(mp_gp)) == 0) {\n'
        '            struct open_args go = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, .mode = 0644};\n'
        '            int32_t gfd = -1;\n'
        '            gp_err = open(p, &go, &gfd);\n'
        '            if (!gp_err) {\n'
        '                size_t glen = sizeof(gp_body) - 1;\n'
        '                for (size_t sent = 0; sent < glen && !gp_err;) {\n'
        '                    size_t piece = (glen - sent) < 0x1f0 ? (glen - sent) : 0x1f0;\n'
        '                    gp_err = copyout(gp_body + sent, scratch + 0x200, piece);\n'
        '                    if (!gp_err) {\n'
        '                        struct write_args gw = {.fd = gfd, .cbuf = scratch + 0x200, .nbyte = piece};\n'
        '                        user_ssize_t gwr = 0;\n'
        '                        gp_err = write(p, &gw, &gwr);\n'
        '                        if (!gp_err && gwr != (user_ssize_t)piece) gp_err = EIO;\n'
        '                    }\n'
        '                    sent += piece;\n'
        '                }\n'
        '                if (!gp_err) { struct fchown_args go2 = {.fd = gfd, .uid = 0, .gid = 0}; (void)fchown(p, &go2, &kres); }\n'
        '                if (!gp_err) { struct fchmod_args gm2 = {.fd = gfd, .mode = 0644}; (void)fchmod(p, &gm2, &kres); }\n'
        '                if (!gp_err) { struct fsync_args gs = {.fd = gfd}; (void)fsync(p, &gs, &kres); }\n'
        '                struct close_args gc = {.fd = gfd};\n'
        '                (void)sys_close(p, &gc, &kres);\n'
        '            }\n'
        '            printf("ELDEN_KBD_GP err=%d\\n", gp_err);\n'
        '        }\n'
        '        int marker_exists = 0;'
    )
    assert gp_write_old in wd_text
    wd_text = wd_text.replace(gp_write_old, gp_write_new, 1)
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_text(wd_text, encoding="utf-8")
    shutil.copy2(WAVE28V_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28V_WORK / "kernel/kern_exec.overlay.json").read_text())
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
    new_kern_exec_obj = OUT / "kern_exec.o"
    ke_cmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w29m", OUT, cwd=ke_cwd, env=env)
    assert sections(new_kern_exec_obj).get("__DATA/__mod_init_func") == sections(WAVE28V_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28V_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    assert b"ELDEN_KBD_GP err=%d" in new_kern_exec_obj.read_bytes()
    print(f"[OK] Step 1b kern_exec.o rebuilt (AppleKeyboards GP, 0 FP/SIMD): {sha_file(new_kern_exec_obj)[:16]}...")

    # ------------------------------------------------------------------
    # Step 2: Rebuild Station.o & libEldenPcie.a (ARM64 WC/DSB/OSHLD fixes)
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
        b'__asm__ volatile("dsb oshst" ::: "memory");',
        b"TX_DESC_W01 busLo/hiRbmCookie",
        b"TX_SLOT_AGED bi/age/txF/txC",
    ):
        assert required in s4, f"Required token {required!r} missing in derived Station.cpp!"

    dp_h_derived = sta_oem.dp_header((sta_root / "upstream/WifiDp.h").read_bytes(), single_pdev_bank=True, oem_index_bank=True)
    for forbidden in (b"dmb oshst",):
        assert forbidden not in dp_h_derived, f"Forbidden token {forbidden!r} still in derived WifiDp.h!"
    for required in (
        b"*(volatile uint32_t *)at = v;",
        b'__asm__ volatile("dsb oshst" ::: "memory");',
        b'__asm__ volatile("dmb oshld" ::: "memory");',
        b'__asm__ volatile("dsb osh" ::: "memory");',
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
    link_h_derived = sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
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
    ], "host-test-profile-ready-compile-w29e", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w29e", OUT, env=llvm_env)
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
    ], "wifi-station-compile-w29e", OUT, env=llvm_env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    # Verify ARM64 barrier instructions emitted in Station.o disassembly
    disasm = subprocess.check_output([str(OBJDUMP), "-d", str(new_sta_obj)], text=True)
    assert "dsb\toshst" in disasm or "dsb oshst" in disasm, "dsb oshst missing from Station.o!"
    assert "dmb\toshld" in disasm or "dmb oshld" in disasm, "dmb oshld missing from Station.o!"
    assert "dsb\tosh\n" in disasm or "dsb osh\n" in disasm or "dsb\tosh " in disasm, "dsb osh missing from Station.o!"
    new_sta_sha = sha_file(new_sta_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29e", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    weakened_count = weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29e", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 2b libEldenPcie.a rebuilt (ARM64 DSB/OSHLD/put32, weakened {weakened_count} syms, 0 FP/SIMD): {new_sta_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 3: Link native.macho -> Prelink 30/30 -> entry/kernel.macho
    # ------------------------------------------------------------------
    swapped_u = 0
    new_filelist_lines = []
    for l in w28y_filelist_lines:
        if l.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
        elif l.endswith("/ubc_subr.o"):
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
    run(lcmd, "native-link-w29e", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    native_bytes = (OUT / "native.macho").read_bytes()
    assert b"TX_DESC_W01 busLo/hiRbmCookie" in native_bytes
    assert b"dyld_shared_cache_arm64.03,3399b4c," in native_bytes
    assert b"bluetoothd,6c81c," in native_bytes
    assert b"bluetoothd,2d5cd0," in native_bytes
    assert b"bluetoothd,36fd9c," in native_bytes
    assert b"bluetoothd,2d5ce4," in native_bytes
    w29e_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 3 native.macho linked & verified (0 new mod_init): {w29e_native_sha}")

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
    run(pre, "prelink-w29e", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29e", OUT, WORK)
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
        "wave": "wave29m-applekbd-btpair-live",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "station_o_sha256": new_sta_sha,
        "native_macho_sha256": w29e_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29e_rules_count": len(W29E_RULES),
        "w29e_rules": W29E_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29e image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
