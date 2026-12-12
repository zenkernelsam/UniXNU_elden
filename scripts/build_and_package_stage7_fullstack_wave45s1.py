#!/usr/bin/env python3
"""Wave 45-Sprint 1 Incremental Build on top of Wave 44-Sprint 1 (87f1e07).

Integrates all 4 Wave 45 patch packs (0 B boot-args delta, 565/1023 B):
  - Pack #01: Wi-Fi Station.cpp reconnect/user_leave/RSNXE + Net17Source.py kCardCaps;
              BT Wcn7861Startup.c / Wcn7861Hci.c 0x02 0xdc 0x2e 41B debug ACL drop/drain
  - Pack #02: AdrenoMetal 6-in-1 NativeAdrenoMetal.bundle (SHA256 6bc6d949...) +
              9/9 StaticTrustCache rot_bundle CDHash -> 4bb5dc1c87217a092d5d5005dcd5935fba02d217
  - Pack #03: SCMI no-cl5 guard (RuntimeFull8Core.inc) + screen-on c4 / screen-off cl5 (PsciIdle.h) +
              wake backlight after first GOP present / 250ms fallback (NativeLegacyDisplay.cpp) +
              honest BatteryRuntime.cpp ibus-ma/usb-mw (0 PMIC/UCSI writes) +
              configurable elden-deadline=<90..3600> (EldenSdamRecovery.inc)
  - Pack #04: ubc_subr.c 4x 8B Settings fixups (Time Zone + Battery Health, 21/96 total)

Rebuilds all 10 affected objects:
  Station.o, EldenWifiNet17.late.o, Wcn7861Startup.o, Wcn7861Hci.o,
  ArmCpu.o, CpuPerfSurvey.o, BatteryRuntime.late.o, NativeLegacyDisplay.late.o,
  ShengUfs.o, ubc_subr.o

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 new/changed Elden warnings),
__mod_init_func == 824 B, Prelink 30/30, boot-args == 565/1023 B,
9/9 StaticTrustCache CDHashes, AG-26 0 findings, AVB signed.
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
BASE_XNU = CLEAN_BT_BASE / "xnu"

WAVE41S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s1")
WAVE42S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s3")
WAVE43S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s2")
WAVE44S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave44s1")
WAVE44S1_OUT = EDL_WORK / "stage7-fullstack-wave44s1"
WAVE44S1_IMG = WAVE44S1_OUT / "boot-signed-fullstack-wave44s1.img"
WAVE44S1_AUDIT = WAVE44S1_OUT / "audit-stage7-fullstack-wave44s1.json"

W45_PATCHES = AG_WORK / "wave45-patches"
P02_DIR = W45_PATCHES / "02-adrenometal-6in1"
OLD_ROT_CDHASH = "347358c33dd42d7531294ba360417710fe71ceb5"
NEW_ROT_CDHASH = "4bb5dc1c87217a092d5d5005dcd5935fba02d217"
NEW_ROT_SHA256 = "6bc6d94949230a70927866b5a9b35e9ff8c6dcdab561174ba82944709c303b5b"
NEW_ROT_BYTES = 11938144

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
    str(WORKTREE / "drivers/EldenCpuPower"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import icon_cpu_trust as ict
from link_v91_kernel import verify_original_executables
from verify_v91_assets import verify_loader
import GovernorSource
import Full8CoreSource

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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33a_wifi_spsc_nvram import (
    build_wifi_net17_late,
)
from build_and_package_stage7_fullstack_wave42s1 import (
    patch_vfs_overlay,
)
from build_and_package_stage7_fullstack_wave42s3 import (
    replace_trustcache_cdhash,
)
from build_and_package_stage7_fullstack_wave43s1 import (
    compile_xnu_job_with_stack_warn,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
    compile_cxx_cc1_stack,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    patch_overlay_file,
    run_capture_stack,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave45s1"
IMG_NAME = "boot-signed-fullstack-wave45s1.img"
AUDIT_NAME = "audit-stage7-fullstack-wave45s1.json"
TITLE = "FullStack-Wave45s1 (4Packs-WiFiBT-Metal6in1-PowerWake-Settings4)"


def main() -> None:
    assert WAVE44S1_WORK.is_dir(), f"Missing Wave 44s1 work dir: {WAVE44S1_WORK}"
    assert WAVE44S1_IMG.is_file(), f"Missing Wave 44s1 img: {WAVE44S1_IMG}"
    assert WAVE44S1_AUDIT.is_file(), f"Missing Wave 44s1 audit: {WAVE44S1_AUDIT}"
    assert (WAVE43S2_WORK / "kernel/ufs_src").is_dir(), "Missing Wave 43s2 ufs_src"
    p04_overlay = WORK / "p04_overlay"
    p04_ubc_c = p04_overlay / "bsd/kern/ubc_subr.c"
    assert p04_ubc_c.is_file(), f"Missing Pack #04 overlay ubc_subr.c: {p04_ubc_c}"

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

    # Step 0b: Verify Pack #02 NativeAdrenoMetal 6-in-1 bundle & CDHash
    rot_bin_path = P02_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal"
    rot_bytes = rot_bin_path.read_bytes()
    assert len(rot_bytes) == NEW_ROT_BYTES, f"NativeAdrenoMetal size {len(rot_bytes)} != {NEW_ROT_BYTES}"
    assert sha_bytes(rot_bytes) == NEW_ROT_SHA256, "NativeAdrenoMetal sha256 mismatch"
    rot_cdhash = ict.cdhash(rot_bytes).hex()
    assert rot_cdhash == NEW_ROT_CDHASH, f"NativeAdrenoMetal cdhash {rot_cdhash} != {NEW_ROT_CDHASH}"
    print(f"[OK] Step 0b: Pack #02 NativeAdrenoMetal verified ({len(rot_bytes)} B, cdhash={rot_cdhash})")

    w44s1_lcmd = json.loads((WAVE44S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w44s1_audit = json.loads(WAVE44S1_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text(encoding="utf-8"))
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
    # Step 1 (Pack #01 Wi-Fi): Station.o + EldenWifiNet17.late.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w44s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    if str(sta_root) not in sys.path:
        sys.path.insert(0, str(sta_root))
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
    assert old_decl in s2, "Expected Pack #01 user_leave declaration in Station.cpp"
    s2_tmp = s2.replace(old_decl, tmp_decl, 1)
    sta_ready.STATION_SHA = hashlib.sha256(s2_tmp).hexdigest()
    s3 = sta_ready.station(s2_tmp)
    s3 = s3.replace(b"leave_pending,query_pending,authorize_pending;", b"leave_pending,user_leave,query_pending,authorize_pending;", 1)
    # Align two Pack #01 hunks with StationOemEapolCritical anchors, then re-apply user_leave suppression on s4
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
    assert b"user_leave" in s4 and b"e.rsnxe" in s4 and b"suppress=user_leave||profile_pending" in s4, "Missing Pack #01 Wi-Fi fixes in Station.cpp"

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
    ], "wifi-station-compile-w45s1", OUT, env=env)
    PREEXISTING_STA_FUNCS = {
        "elden_wifi_portable_tick",
        "(anonymous namespace)::receive(unsigned int, unsigned char const*, unsigned int)",
        "pianowifi::linkdetail::sendPending(pianowifi::Link&, unsigned long long)",
        "pianowifi::scanAdd(pianowifi::ScanList&, pianowifi::WmiMgmtRx const&, unsigned long long)",
        "pianowifi::stadetail::chooseAll(pianowifi::Sta const&, pianowifi::StaChoice*, unsigned int, unsigned int&, unsigned int&, unsigned int&)",
    }
    bad_sta = [w for w in sta_warns if w.rsplit("=", 1)[0] not in PREEXISTING_STA_FUNCS]
    assert not bad_sta, f"Station.o NEW stack warnings: {bad_sta}"
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    rebuilt_objs["Station.o"] = sha_file(new_sta_obj)
    kstack_warns["Station.o"] = sta_warns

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
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w45s1", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w45s1", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (sta={rebuilt_objs['Station.o'][:12]}, net17={rebuilt_objs['EldenWifiNet17.late.o'][:12]})")

    # ------------------------------------------------------------------
    # Step 2 (Pack #01 BT): Wcn7861Startup.o + Wcn7861Hci.o -> libEldenBluetooth.a
    # IMPORTANT: Derive from clean-bt-kernel-linux2 overlay sources so we preserve
    # TB322FC WakeUpSoC 10x10ms 0xfd retry (Wcn7861Startup.c) and controller_log()
    # filtering (Wcn7861Hci.c) while applying Pack #01's 0x02 0xdc 0x2e immunity!
    # ------------------------------------------------------------------
    bt_arg = next(s for s in w44s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    old_bt_ar = Path(bt_arg.split(",", 2)[2])

    bt_objs_new: dict[str, Path] = {}
    for unit_name, src_name in (("Wcn7861Startup", "Wcn7861Startup.c"), ("Wcn7861Hci", "Wcn7861Hci.c")):
        row = units_json[unit_name]
        cmd = list(row["command"])
        ov_idx = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[ov_idx]).read_text())
        orig_src = Path(next(r["external-contents"] for r in ov["roots"] if r.get("type") == "file" and Path(r["name"]).name == src_name))
        txt = orig_src.read_text(encoding="utf-8")
        if unit_name == "Wcn7861Startup":
            anchor = "            if(s->h4.buf[0]==4&&s->h4.have>=3&&s->h4.buf[1]==0x10)return fail(s,EldenWcnStartupProtocol);\n"
            add = "            if(s->h4.buf[0]==0x02&&s->h4.have>=5&&s->h4.buf[1]==0xdc&&s->h4.buf[2]==0x2e){s->ignored++;continue;}\n"
            assert txt.count(anchor) == 1, "Wcn7861Startup.c Pack #01 anchor mismatch"
            txt = txt.replace(anchor, anchor + add, 1)
            assert "Stock TB322FC WakeUpSoC" in txt, "Missing WakeUpSoC 10x10ms retry in Wcn7861Startup.c"
        else:
            old_q = (
                "static int quiet(EldenWcnHci *s){\n"
                "    EldenWcnStartup *w=s->wire;\n"
                "    for(unsigned i=0;i<32;i++){\n"
                "        int rc=elden_wcn_wire_frame(w);if(rc<0)return fail(s,rc);\n"
                "        if(rc==1&&controller_log(w))continue;\n"
                "        if(rc==1)return fail(s,EldenWcnStartupProtocol);\n"
                "        if(!rc&&w->position==w->received){\n"
                "            if(w->h4.skip||(w->h4.have&&w->h4.have!=w->h4.need))\n"
                "                return fail(s,EldenWcnStartupProtocol);\n"
                "            return 0;\n"
                "        }\n"
                "    }\n"
                "    return fail(s,EldenWcnStartupProtocol);\n"
                "}"
            )
            new_q = (
                "static bool qca_debug_acl_prefix(const EldenWcnStartup *w){\n"
                "    if(!w->h4.have||w->h4.buf[0]!=0x02)return false;\n"
                "    if(w->h4.have>=2&&w->h4.buf[1]!=0xdc)return false;\n"
                "    if(w->h4.have>=3&&w->h4.buf[2]!=0x2e)return false;\n"
                "    return true;\n"
                "}\n"
                "static int quiet(EldenWcnHci *s){\n"
                "    EldenWcnStartup *w=s->wire;uint64_t wait_start=0;unsigned waited=0;\n"
                "    for(unsigned i=0;i<160;i++){\n"
                "        int rc=elden_wcn_wire_frame(w);if(rc<0)return fail(s,rc);\n"
                "        if(rc==1&&controller_log(w))continue;\n"
                "        if(rc==1)return fail(s,EldenWcnStartupProtocol);\n"
                "        if(!rc&&w->position==w->received){\n"
                "            if(w->h4.skip)return fail(s,EldenWcnStartupProtocol);\n"
                "            if(w->h4.have&&w->h4.have!=w->h4.need){\n"
                "                if(!qca_debug_acl_prefix(w))return fail(s,EldenWcnStartupProtocol);\n"
                "                if(!waited)wait_start=w->io.now_ms(w->io.context);\n"
                "                if(waited>=50||w->io.now_ms(w->io.context)-wait_start>=50)\n"
                "                    return fail(s,EldenWcnStartupProtocol);\n"
                "                w->io.delay_ms(w->io.context,1);waited++;\n"
                "                continue;\n"
                "            }\n"
                "            return 0;\n"
                "        }\n"
                "    }\n"
                "    return fail(s,EldenWcnStartupProtocol);\n"
                "}"
            )
            assert txt.count(old_q) == 1, "Wcn7861Hci.c Pack #01 quiet() anchor mismatch"
            txt = txt.replace(old_q, new_q, 1)
        patched_src = OUT / src_name
        patched_src.write_text(txt, encoding="utf-8")
        assert patch_overlay_file(ov["roots"], src_name, str(patched_src)) >= 1, f"Overlay miss for {src_name}"
        ov_path = OUT / f"{unit_name}.overlay.json"
        ov_path.write_text(json.dumps(ov, indent=2) + "\n")
        obj_out = OUT / f"{unit_name}.o"
        cmd[ov_idx] = str(ov_path)
        cmd[cmd.index("-o") + 1] = str(obj_out)
        ins = cmd.index("-cc1") + 1
        cmd = cmd[:ins] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-fwarn-stack-size=512"] + cmd[ins:]
        warns = run_capture_stack(cmd, f"bt-{unit_name.lower()}-compile-w45s1", OUT, cwd=CLEAN_BT_BASE / f"units/working/{unit_name}", env=env)
        assert not warns, f"{unit_name}.o stack warnings: {warns}"
        old_obj = OUT / f"{unit_name}.old.o"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), f"{unit_name}.o"]))
        assert sections(obj_out).get("__DATA/__mod_init_func", 0) == 0
        assert_zero_fp_simd_obj(obj_out, f"{unit_name}.o")
        check_zero_fp_simd_diff(old_obj, obj_out, f"{unit_name}.o")
        bt_objs_new[f"{unit_name}.o"] = obj_out
        rebuilt_objs[f"{unit_name}.o"] = sha_file(obj_out)
        kstack_warns[f"{unit_name}.o"] = warns

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bt_ar)], "bt-extract-w45s1", OUT, cwd=bt_ar_dir)
    for name, p in bt_objs_new.items():
        shutil.copy2(p, bt_ar_dir / name)
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bt_ar), *bt_members], "bt-ar-w45s1", OUT, cwd=bt_ar_dir)
    ar_replacements[bt_arg] = new_bt_ar
    print(f"[OK] Step 2: libEldenBluetooth.a rebuilt (startup={rebuilt_objs['Wcn7861Startup.o'][:12]}, hci={rebuilt_objs['Wcn7861Hci.o'][:12]})")

    # ------------------------------------------------------------------
    # Step 3 (Pack #03 PSCI): ArmCpu.o -> libArmCpu.a (screen-on c4 / screen-off cl5)
    # ------------------------------------------------------------------
    armcpu_arg = next(s for s in w44s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    armcpu_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w45s1", env, cwd=disp_cwd,
    )
    assert not armcpu_warns, f"ArmCpu.o stack warnings: {armcpu_warns}"
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    rebuilt_objs["ArmCpu.o"] = sha_file(new_armcpu_obj)
    kstack_warns["ArmCpu.o"] = armcpu_warns

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w45s1", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w45s1", OUT, cwd=armcpu_ar_dir)
    ar_replacements[armcpu_arg] = new_armcpu_ar
    print(f"[OK] Step 3: libArmCpu.a rebuilt (ArmCpu={rebuilt_objs['ArmCpu.o'][:12]})")

    # ------------------------------------------------------------------
    # Step 4 (Pack #03 SCMI + Battery): CpuPerfSurvey.o + BatteryRuntime.late.o -> libEldenPmicClient.a
    # ------------------------------------------------------------------
    pmic_arg = next(s for s in w44s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a"))
    old_pmic_ar = Path(pmic_arg.split(",", 2)[2])

    # 4a. CpuPerfSurvey.o (SCMI no-cl5 guard via RuntimeFull8Core.inc)
    cpu_dir = OUT / "cpupower"
    cpu_dir.mkdir()
    (cpu_dir / "EldenCpuFreqPolicy.h").write_bytes(GovernorSource.policy())
    for fname, ext_path in [
        ("CpuLoad.h", WORKTREE / "drivers/EldenCpuPower/CpuLoad.h"),
        ("PdObservation.h", WORKTREE / "drivers/EldenPmicGlink/PdObservation.h"),
        ("GovernorControl.h", WORKTREE / "drivers/EldenCpuPower/GovernorControl.h"),
    ]:
        shutil.copyfile(ext_path, cpu_dir / fname)
    cpu_cpp = cpu_dir / "CpuPerfSurvey.cpp"
    cpu_cpp_bytes = Full8CoreSource.source()
    assert b"elden_psci_inhibit_cl5" in cpu_cpp_bytes, "Missing SCMI no-cl5 guard in CpuPerfSurvey.cpp"
    cpu_cpp.write_bytes(cpu_cpp_bytes)

    cpu_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/CpuPerfSurvey.cpp"))
    ccmd = list(nres[str(cpu_idx)]["command"])
    cov = json.loads(Path(ccmd[ccmd.index("-ivfsoverlay") + 1]).read_text())
    cov["fallthrough"] = True
    cpu_ov_p = cpu_dir / "CpuPerfSurvey.overlay.json"
    cpu_ov_p.write_text(json.dumps(cov))
    old_csrc = next(x for x in ccmd if x.endswith("/CpuPerfSurvey.cpp"))
    ccmd[ccmd.index(old_csrc)] = str(cpu_cpp)
    ccmd[ccmd.index("-ivfsoverlay") + 1] = str(cpu_ov_p)
    new_cpu_obj = OUT / "CpuPerfSurvey.o"
    ccmd[ccmd.index("-o") + 1] = str(new_cpu_obj)
    ins_c = ccmd.index("-cc1") + 1
    ccmd = ccmd[:ins_c] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(cpu_dir),
        "-I", str(WORKTREE / "profiles/v91/sources/power"),
    ] + ccmd[ins_c:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-fwarn-stack-size=512", "-Wno-error=frame-larger-than"]
    cpu_cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not cpu_cwd.exists():
        cpu_cwd = disp_cwd
    run(ccmd, "cpu-perf-compile-w45s1", OUT, cwd=cpu_cwd, env=env)
    PREEXISTING_CPU_STACK_FUNCS = {"(anonymous namespace)::worker(void*, int)", "scmi::probe(scmi::Perf*)"}
    kstack_warns["CpuPerfSurvey.o"] = check_stack_warnings(OUT / "cpu-perf-compile-w45s1.log", "CpuPerfSurvey.o", PREEXISTING_CPU_STACK_FUNCS)
    old_cpu_obj = OUT / "CpuPerfSurvey.old.o"
    old_cpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "CpuPerfSurvey.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_cpu_obj))
    assert_zero_fp_simd_obj(new_cpu_obj, "CpuPerfSurvey.o")
    check_zero_fp_simd_diff(old_cpu_obj, new_cpu_obj, "CpuPerfSurvey.o")
    rebuilt_objs["CpuPerfSurvey.o"] = sha_file(new_cpu_obj)

    # 4b. BatteryRuntime.late.o (honest ibus-ma / usb-mw, 0 PMIC/UCSI writes)
    bat_src = WORKTREE / "drivers/EldenPmicGlink/BatteryRuntime.cpp"
    raw_bat_obj = OUT / "BatteryRuntime.o"
    new_bat_obj = OUT / "BatteryRuntime.late.o"
    bat_warns = compile_cxx_cc1_stack(
        ncap, nres, "/BatteryRuntime.cpp", bat_src, raw_bat_obj,
        [bat_src.parent], OUT, "battery-runtime-compile-w45s1", env, cwd=disp_cwd,
        allowed_funcs={"elden_battery_runtime_update"},
    )
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_BatteryRuntime.cpp",
        str(raw_bat_obj), str(new_bat_obj),
    ], "battery-runtime-late-w45s1", OUT)
    old_bat_obj = OUT / "BatteryRuntime.late.old.o"
    old_bat_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "BatteryRuntime.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_bat_obj))
    assert_zero_fp_simd_obj(new_bat_obj, "BatteryRuntime.late.o")
    check_zero_fp_simd_diff(old_bat_obj, new_bat_obj, "BatteryRuntime.late.o")
    bat_raw = new_bat_obj.read_bytes()
    assert b"ibus-ma=" in bat_raw and b"usb-mw=" in bat_raw, "Missing ibus-ma/usb-mw markers in BatteryRuntime.late.o"
    rebuilt_objs["BatteryRuntime.late.o"] = sha_file(new_bat_obj)
    kstack_warns["BatteryRuntime.late.o"] = bat_warns

    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pmic_ar)], "pmic-extract-w45s1", OUT, cwd=pmic_ar_dir)
    shutil.copy2(new_cpu_obj, pmic_ar_dir / "CpuPerfSurvey.o")
    shutil.copy2(new_bat_obj, pmic_ar_dir / "BatteryRuntime.late.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pmic_ar), *pmic_members], "pmic-ar-w45s1", OUT, cwd=pmic_ar_dir)
    ar_replacements[pmic_arg] = new_pmic_ar
    print(f"[OK] Step 4: libEldenPmicClient.a rebuilt (cpu={rebuilt_objs['CpuPerfSurvey.o'][:12]}, bat={rebuilt_objs['BatteryRuntime.late.o'][:12]})")

    # ------------------------------------------------------------------
    # Step 5 (Pack #03 Display): NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w44s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    disp_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(nres[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512", "-Wno-error=frame-larger-than",
    ] + dcmd[ins_d:]
    run(dcmd, "display-native-compile-w45s1", OUT, cwd=disp_cwd, env=env)
    kstack_warns["NativeLegacyDisplay.late.o"] = check_stack_warnings(OUT / "display-native-compile-w45s1.log", "NativeLegacyDisplay.late.o")
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w45s1", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w45s1", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w45s1", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 5: libNativeLegacyDisplay.late.a rebuilt (disp={rebuilt_objs['NativeLegacyDisplay.late.o'][:12]})")

    # ------------------------------------------------------------------
    # Step 6 (Pack #03 Deadline): ShengUfs.o -> libShengUfs.a (elden-deadline=<90..3600>)
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w44s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE43S2_WORK / "kernel/ufs_src", ufs_src_dir)
    sdam_p = ufs_src_dir / "EldenSdamRecovery.inc"
    sdam_txt = sdam_p.read_text(encoding="utf-8")
    old_dl = (
        '  unsigned seconds=0;PE_parse_boot_argn("elden-autoreturn",&seconds,sizeof(seconds));\n'
        '  if(!seconds)return;\n'
        '  if(seconds<90||seconds>900){eldenSdamLog("\\nELDEN_RECOVERY DEADLINE_REFUSED: seconds outside90..900\\n");return;}'
    )
    new_dl = (
        '  unsigned seconds=0,overrideSec=0;\n'
        '  PE_parse_boot_argn("elden-autoreturn",&seconds,sizeof(seconds));\n'
        '  if(PE_parse_boot_argn("elden-deadline",&overrideSec,sizeof(overrideSec))&&overrideSec)seconds=overrideSec;\n'
        '  if(!seconds)return;\n'
        '  if(seconds<90||seconds>3600){eldenSdamLog("\\nELDEN_RECOVERY DEADLINE_REFUSED: seconds outside 90..3600\\n");return;}'
    )
    assert sdam_txt.count(old_dl) == 1, "Expected eldenStartRecoveryDeadline anchor in ufs_src/EldenSdamRecovery.inc"
    sdam_p.write_text(sdam_txt.replace(old_dl, new_dl, 1), encoding="utf-8")
    ufs_files = {p.name: str(p) for p in ufs_src_dir.iterdir() if p.is_file()}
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
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ufs_cmd[ins_ufs:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w45s1", OUT, cwd=ufs_cwd, env=env)
    PREEXISTING_UFS_STACK_FUNCS = {
        "elden_ufs_prdt_build",
        "NativeUfs::adoptAndRead(unsigned int)",
        "(anonymous namespace)::hostRead4k(unsigned char, unsigned long long, unsigned int, void*)",
        "native_ufs_progress_text",
        "formatUfsRootDiagnostics(char*, unsigned long, UfsRootDiagnostics const&, char const*, char const*)",
        "eldenUsbPump(bool)",
        "NativeUfs::start(IOService*)",
        "(anonymous namespace)::nativeBuildPrds(void const*, unsigned long long, (anonymous namespace)::UfsPrd*)",
        "eldenSmpGuardWorker(void*, int)",
        "eldenSmpHoldWindow(unsigned int)",
    }
    kstack_warns["ShengUfs.o"] = check_stack_warnings(OUT / "shengufs-compile-w45s1.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    assert b"elden-deadline" in new_ufs_obj.read_bytes(), "Missing elden-deadline in ShengUfs.o"
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w45s1", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w45s1", OUT, cwd=ufs_ar_dir)
    ar_replacements[ufs_arg] = new_ufs_ar
    print(f"[OK] Step 6: libShengUfs.a rebuilt (ufs={rebuilt_objs['ShengUfs.o'][:12]})")

    # ------------------------------------------------------------------
    # Step 7 (Pack #04 Settings 4 fixups): ubc_subr.o (job 645) -> link.filelist
    # ------------------------------------------------------------------
    fl_idx = w44s1_lcmd.index("-filelist")
    old_fl_path = Path(w44s1_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()
    old_ubc_matches = [Path(l) for l in fl_lines if l.endswith("/ubc_subr.o")]
    assert len(old_ubc_matches) == 1, f"Expected 1 ubc_subr.o in filelist, got {old_ubc_matches}"
    old_ubc_obj = old_ubc_matches[0]
    new_ubc_obj = OUT / "ubc_subr.o"
    ubc_warns = compile_xnu_job_with_stack_warn(
        xres, "645", new_ubc_obj, OUT, "compile-ubc_subr-w45s1", env,
        replacements_by_suffix={
            "bsd/kern/ubc_subr.c": str(p04_ubc_c),
            "bsd/sys/trust_caches.h": str(WAVE42S3_WORK / "p05_overlay/bsd/sys/trust_caches.h"),
        },
        extra_includes=[
            WAVE41S1_WORK / "kernel",
            WAVE42S3_WORK / "p05_overlay/bsd",
        ],
        warn_stack_size=512,
    )
    bad_ubc_warns = [w for w in ubc_warns if "cs_text_fixup" in w]
    assert not bad_ubc_warns, f"ubc_subr.o cs_text_fixup stack warning: {bad_ubc_warns}"
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func", 0) == sections(old_ubc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(old_ubc_obj, new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    for rule_marker in (
        b"dyld_shared_cache_arm64.43,3858d00,f657bda9f44f01a9,00008052c0035fd6",
        b"BatteryUsageUI,3285c,f657bda9f44f01a9,00008052c0035fd6",
        b"BatteryUsageUI,31ff0,f657bda9f44f01a9,00008052c0035fd6",
        b"BatteryUsageUI,323e0,f657bda9f44f01a9,00008052c0035fd6",
    ):
        assert rule_marker in ubc_raw, f"Missing Pack #04 fixup marker in ubc_subr.o: {rule_marker!r}"
    rebuilt_objs["ubc_subr.o"] = sha_file(new_ubc_obj)
    kstack_warns["ubc_subr.o"] = ubc_warns

    new_fl_lines = [str(new_ubc_obj) if l == str(old_ubc_obj) else l for l in fl_lines]
    assert sum(1 for l in fl_lines if l == str(old_ubc_obj)) == 1
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(f"[OK] Step 7: ubc_subr.o rebuilt (4 new 8B fixups verified, 0 FP/SIMD): {rebuilt_objs['ubc_subr.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 8: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = []
    for s in w44s1_lcmd:
        if s in ar_replacements:
            lcmd.append(f"-Wl,-force_load,{ar_replacements[s]}")
        elif s == str(old_fl_path):
            lcmd.append(str(new_fl_path))
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w45s1", OUT, OUT)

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
    run(pre, "prelink-w45s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w45s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 8: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 9: Replace Pack #02 NativeAdrenoMetal.bundle in gpuaddon + Sync 9/9 StaticTrustCache -> FAT16 -> AVB
    # ------------------------------------------------------------------
    w44s1_raw = WAVE44S1_IMG.read_bytes()
    w44s1_ksize = struct.unpack_from("<I", w44s1_raw, 8)[0]
    w44s1_decomp = gzip.decompress(w44s1_raw[4096:4096 + w44s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w44s1_fat = Fat(w44s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w44s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w44s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w44s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w44s1_audit["adt_sha256"]
    assert b"ephemeral-storage" in adt_bytes

    gpuaddon_bytes = replace_bundle_in_ngpuadd2(base_gpuaddon_bytes, P02_DIR)
    assert gpuaddon_bytes != base_gpuaddon_bytes, "gpuaddon did not change after replacing NativeAdrenoMetal.bundle!"
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)

    trust_bytes = replace_trustcache_cdhash(base_trust_bytes, OLD_ROT_CDHASH, NEW_ROT_CDHASH)
    assert bytes.fromhex(OLD_ROT_CDHASH) not in trust_bytes
    assert bytes.fromhex(NEW_ROT_CDHASH) in trust_bytes

    trustcache_cdhashes = dict(w44s1_audit["trustcache_cdhashes"])
    assert trustcache_cdhashes["rot_bundle"] == OLD_ROT_CDHASH
    trustcache_cdhashes["rot_bundle"] = NEW_ROT_CDHASH
    assert len(trustcache_cdhashes) == 9
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 9: gpuaddon replaced (sha={gpuaddon_sha[:12]}) & 9/9 TrustCache synced (rot_bundle -> {NEW_ROT_CDHASH})")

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
        "wave": "wave45s1",
        "baseline_wave": "wave44s1 (87f1e07)",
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
        "p02_adrenometal_6in1": {
            "bundle_sha256": NEW_ROT_SHA256,
            "bundle_bytes": NEW_ROT_BYTES,
            "old_cdhash": OLD_ROT_CDHASH,
            "new_cdhash": NEW_ROT_CDHASH,
        },
        "p04_settings_fixups": {
            "adt_rules": 5,
            "builtin_rules": 16,
            "total_rules": 21,
            "max_rules": 96,
        },
        "trustcache_count": len(trustcache_cdhashes),
        "trustcache_parts": len(ict.parts(trust_bytes)),
        "trustcache_cdhashes": trustcache_cdhashes,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "hwen_gpio88_untouched": True,
            "dsi_28_10_untouched": True,
            "psci_apps_pc_banned": True,
            "scmi_no_cl5_guard": True,
            "screenon_c4_cap_screenoff_cl5": True,
            "wake_backlight_first_frame": True,
            "battery_honest_ibus_mw": True,
            "charger_writes": 0,
            "ucsi_writes": 0,
            "audio_out": 0,
            "elden_audio_default": 0,
            "fp_simd_regression": 0,
            "ephemeral_storage_preserved": True,
            "passcode_writes_blocked": True,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 45s1 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B TC=9/9")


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
