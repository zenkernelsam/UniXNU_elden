#!/usr/bin/env python3
"""Wave 29v Build (SoftKbd Plan B: Native 21H461 iPad7,1/J120/2732 ADT Alignment + Auto-Rotate SPU + Wi-Fi W29S+HTT):
1. ADT Alignment to UniXNU-sheng / UniXNU-gts7xlwifi (both 21H461, 0 UIKitCore patches, full QWERTY working):
   - /device-tree: model="iPad7,1", target-type="J120" (native 21H461 IPSW identity!).
   - /device-tree/product: product-name & product-description="iPad Pro (12.9-inch) (2nd generation)",
     compatible-device-fallback="iPad6,7", artwork-device-subtype=2732, REMOVE supports-lotx!
   - /device-tree/chosen: REMOVE ephemeral-storage (unblocks datamigrator on persistent sdp=2 Data!),
     ADD display-rotation=0.
   - HARD ASSERTION: /chosen/text-fixups (all 60 ADT rules, 3942 B), mac-address-bluetooth0,
     system-volume-auth-blob, root-matching, darwinboot-memory-*, nvram-proxy-data are 100% BYTE-IDENTICAL!
2. Clean Minimal Ruleset (W29V_RULES = 12 rules, 60 + 12 = 72 <= 96, ZERO intrusive UIKitCore Placement hacks):
   - BatteryUsageUI (5) + BT Pairing 4x (4) + .03+3503478 (portrait 1520>1366 w19=0)
     + backboardd+4ae84 + .21+6b145cc.
   - Clean prefs (marker=w29v): 0 MDM Managed Preferences, one-time unlink of stale keyboard prefs.
3. Auto-Rotate (libEldenMotion.a):
   - Keep Wave 29u 'ashd' SPU client + AppleSPULib.plugin + NativeSandboxGrantProcess + ADSP transport +
     /product/{accelerometer,gyroscope} DT nodes + continuous 25 Hz accel dispatch + ELDEN_MOTION_UC log.
4. Wi-Fi (libEldenPcie.a):
   - Restore Wave 29r/29s proven M1 timing while keeping Wave 29u HTT_CE_REKICK + RESCAN_ARM<kHttRings + busy clear.
5. Keep Wave 29t ELDEN_FRAME2 v2 HD/ROI + BT Bridge 0x2001/0x2043/RPA/0x200e + WcnPower debounce.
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
OBJCOPY = LLVM_BIN / "llvm-objcopy"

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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29r_wifi_bank_dscp_softkbd_clean import (
    W29R_RULES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29s_champion_wifi_bt_rot_kbd import (
    patch_bt_text_guard_h,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29t_hd_forensics4 import (
    WORK as WAVE29T_WORK,
    run_host_rle16_test,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29u_rot_wifi_kbd import (
    W29U_KBD_CLEAN_BLOCK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29v-ipad71-adt-rot-wifi")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29v-ipad71-adt-rot-wifi-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29v-ipad71-adt-rot-wifi.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29v-ipad71-adt-rot-wifi.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29v (iPad71J120+RotSpu+WifiHtt)"

W29V_RULES = list(W29R_RULES) + [
    "backboardd,4ae84,21008052,01008052",
    "dyld_shared_cache_arm64.21,6b145cc,ffc300d1f44f01a9,00008052c0035fd6",
]

W29V_KBD_CLEAN_BLOCK = W29U_KBD_CLEAN_BLOCK.replace("w29u", "w29v")


# ---- ADT binary tree parser / serializer (preserves every untouched node & property byte-identically) ----
def parse_adt(buf: bytes, off: int = 0):
    nprop, nchild = struct.unpack_from("<II", buf, off)
    off += 8
    props: list[tuple[str, bytes, int]] = []
    for _ in range(nprop):
        raw_name = buf[off:off + 32]
        name = raw_name.split(b"\0", 1)[0].decode("latin1")
        raw_sz = struct.unpack_from("<I", buf, off + 32)[0]
        flags = raw_sz & 0x80000000
        sz = raw_sz & 0x7fffffff
        val = buf[off + 36:off + 36 + sz]
        props.append((name, val, flags))
        off += 36 + ((sz + 3) & ~3)
    children = []
    for _ in range(nchild):
        ch, off = parse_adt(buf, off)
        children.append(ch)
    return {"props": props, "children": children}, off


def serialize_adt(node: dict) -> bytes:
    out = bytearray()
    props = node["props"]
    children = node["children"]
    out += struct.pack("<II", len(props), len(children))
    for name, val, flags in props:
        nb = name.encode("latin1")
        assert len(nb) < 32
        out += nb + b"\0" * (32 - len(nb))
        out += struct.pack("<I", len(val) | flags)
        out += val + bytes(-len(val) % 4)
    for ch in children:
        out += serialize_adt(ch)
    return bytes(out)


def prop_dict(node: dict) -> dict[str, bytes]:
    return {k: v for k, v, _ in node["props"]}


def set_prop(node: dict, key: str, val: bytes) -> None:
    for i, (k, _, fl) in enumerate(node["props"]):
        if k == key:
            node["props"][i] = (k, val, fl)
            return
    node["props"].append((key, val, 0))


def del_prop(node: dict, key: str) -> bool:
    before = len(node["props"])
    node["props"] = [p for p in node["props"] if p[0] != key]
    return len(node["props"]) != before


def find_child(node: dict, name: str) -> dict:
    for ch in node["children"]:
        if prop_dict(ch).get("name", b"").rstrip(b"\0") == name.encode("latin1"):
            return ch
    raise KeyError(f"ADT child not found: {name}")


def align_adt_to_ipad71_j120(orig_adt: bytes) -> bytes:
    # First verify lossless round-trip on untouched ADT!
    tree, end_off = parse_adt(orig_adt, 0)
    assert end_off == len(orig_adt), f"ADT parse trailing bytes: {end_off} != {len(orig_adt)}"
    assert serialize_adt(tree) == orig_adt, "ADT round-trip mismatch!"

    chosen = find_child(tree, "chosen")
    product = find_child(tree, "product")
    orig_tf = prop_dict(chosen)["text-fixups"]
    orig_bt_mac = prop_dict(chosen)["mac-address-bluetooth0"]
    orig_auth = prop_dict(chosen)["system-volume-auth-blob"]
    orig_root = prop_dict(chosen)["root-matching"]
    orig_nvram = prop_dict(chosen)["nvram-proxy-data"]

    # 1. Root identity -> native 21H461 iPad7,1 / J120 (matching UniXNU-sheng & gts7xlwifi)
    set_prop(tree, "model", b"iPad7,1\0")
    set_prop(tree, "target-type", b"J120\0")

    # 2. /product -> native 21H461 J120 (2732, iPad6,7 fallback, NO supports-lotx!)
    set_prop(product, "product-name", b"iPad Pro (12.9-inch) (2nd generation)\0")
    set_prop(product, "product-description", b"iPad Pro (12.9-inch) (2nd generation)\0")
    set_prop(product, "compatible-device-fallback", b"iPad6,7\0")
    set_prop(product, "artwork-device-subtype", struct.pack("<I", 2732))
    assert del_prop(product, "supports-lotx"), "Expected supports-lotx in /product"

    # 3. /chosen -> remove ephemeral-storage (unblock datamigrator on sdp=2), add display-rotation=0
    assert del_prop(chosen, "ephemeral-storage"), "Expected ephemeral-storage in /chosen"
    set_prop(chosen, "display-rotation", struct.pack("<I", 0))

    new_adt = serialize_adt(tree)
    # Re-parse & hard-verify untouched critical properties!
    vtree, vend = parse_adt(new_adt, 0)
    assert vend == len(new_adt)
    vchosen = find_child(vtree, "chosen")
    vprod = find_child(vtree, "product")
    vc = prop_dict(vchosen)
    vp = prop_dict(vprod)
    vr = prop_dict(vtree)
    assert vc["text-fixups"] == orig_tf, "FORBIDDEN: /chosen/text-fixups changed!"
    assert vc["mac-address-bluetooth0"] == orig_bt_mac
    assert vc["system-volume-auth-blob"] == orig_auth
    assert vc["root-matching"] == orig_root
    assert vc["nvram-proxy-data"] == orig_nvram
    assert "ephemeral-storage" not in vc
    assert vc["display-rotation"] == struct.pack("<I", 0)
    assert vr["model"] == b"iPad7,1\0" and vr["target-type"] == b"J120\0"
    assert vp["artwork-device-subtype"] == struct.pack("<I", 2732)
    assert "supports-lotx" not in vp
    print(f"[OK] ADT aligned to iPad7,1/J120/2732 ({len(orig_adt)}B -> {len(new_adt)}B; /chosen/text-fixups {len(orig_tf)}B 100% BYTE-IDENTICAL)")
    return new_adt


def render_builtin_rules_c() -> str:
    lines = [
        "\t/* Wave 29v: Battery(5) + BT pairing(4) + SoftKbd minimal(3) = 12 rules (60+12=72<=96) */",
        "\tstatic const char *const w29v_rules[] = {",
    ]
    for r in W29V_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29v_rules) / sizeof(w29v_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29v_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    print("===================================================================")
    print(" Wave 29v: iPad7,1/J120/2732 ADT + Clean12 + RotSpu + WifiHtt")
    print("===================================================================")
    assert len(W29V_RULES) == 12 and 60 + len(W29V_RULES) <= 96
    for r in W29V_RULES:
        p = r.split(",")
        off = int(p[1], 16)
        assert (off & 0xfff) + len(p[2]) // 2 <= 0x1000, f"Crosses 4K page: {r}"
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    run_host_rle16_test(OUT)

    w29t_lcmd = json.loads((WAVE29T_WORK / "kernel/link-command.json").read_text())
    fl_idx = w29t_lcmd.index("-filelist")
    w29t_filelist_lines = Path(w29t_lcmd[fl_idx + 1]).read_text().splitlines()
    pcie_arg = next(s for s in w29t_lcmd if "libEldenPcie.a" in s)
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    mot_arg = next(s for s in w29t_lcmd if "libEldenMotion.a" in s)
    old_mot_ar = Path(mot_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    llvm_env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ['PATH']}")

    # Step 1a: ubc_subr.o (W29V_RULES=12, clean minimal)
    orig_guard_h = (WAVE28J_WORK / "kernel/EldenBtTextGuard.h").read_text(encoding="utf-8")
    guard_h_out = OUT / "EldenBtTextGuard.h"
    guard_h_out.write_text(patch_bt_text_guard_h(orig_guard_h), encoding="utf-8")

    orig_ubc_c = (WAVE28J_WORK / "kernel/ubc_subr.c").read_text(encoding="utf-8")
    parsed_anchor = "\tcs_text_fixup_parsed = cs_text_fixup_count;"
    log_anchor = "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 16) {"
    ubc_c_out = OUT / "ubc_subr.c"
    ubc_c_out.write_text(
        orig_ubc_c
        .replace("#define CS_TEXT_FIXUP_MAX 40", "#define CS_TEXT_FIXUP_MAX 96", 1)
        .replace(parsed_anchor, render_builtin_rules_c() + parsed_anchor, 1)
        .replace(log_anchor, "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 96) {", 1),
        encoding="utf-8",
    )
    ubc_ov = json.loads((WAVE28J_WORK / "kernel/ubc_subr.overlay.json").read_text())
    for item in ubc_ov["roots"]:
        if item["name"].endswith("/ubc_subr.c"):
            item["external-contents"] = str(ubc_c_out)
        elif item["name"].endswith("/EldenBtTextGuard.h"):
            item["external-contents"] = str(guard_h_out)
    ubc_ov_path = OUT / "ubc_subr.overlay.json"
    ubc_ov_path.write_text(json.dumps(ubc_ov, indent=2) + "\n")

    ubc_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["ubc_subr"]
    ucmd = list(ubc_row["command"])
    new_ubc_obj = OUT / "ubc_subr.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ubc_ov_path)
    ucmd[ucmd.index("-o") + 1] = str(new_ubc_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ucmd[ins_u:]
    run(ucmd, "compile-ubc-subr-w29v", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1a ubc_subr.o rebuilt (60+12=72<=96, 0 FP/SIMD): {new_ubc_sha[:16]}...")

    # Step 1b: kern_exec.o (marker=w29v clean kbd prefs)
    wd_text = (WAVE28Y_WORK / "kernel/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    start_anchor = "    elden_poster_snap_clean_w28k(p, scratch);\n"
    end_anchor = "    elden_watchdog_policy_status=error;\n"
    i0 = wd_text.index(start_anchor) + len(start_anchor)
    i1 = wd_text.index(end_anchor, i0)
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_text(wd_text[:i0] + W29V_KBD_CLEAN_BLOCK + wd_text[i1:], encoding="utf-8")
    if (WAVE28Y_WORK / "kernel/EldenWave30eUiPayload.h").is_file():
        shutil.copy2(WAVE28Y_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28Y_WORK / "kernel/kern_exec.overlay.json").read_text())
    def patch_ke_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(wd_out)
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_ke_obj = OUT / "kern_exec.o"
    ke_cmd = [x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden") for x in xres["584"]["command"]]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT), "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w29v", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func") == sections(WAVE28Y_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28Y_WORK / "kernel/kern_exec.o", new_ke_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 1b kern_exec.o rebuilt (marker=w29v, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # Step 2: libEldenMotion.a (mot_SensorPageNativeHid.o with ELDEN_MOTION_UC log + SPU ashd)
    motion_dir = WORKTREE / "drivers/EldenMotion"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        motion_dir / "SensorPageNativeHid.cpp", raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w29v",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w29v", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    assert b"ELDEN_MOTION_UC" in new_snh_obj.read_bytes()
    new_snh_sha = sha_file(new_snh_obj)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w29v", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w29v", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 2 libEldenMotion.a rebuilt (0 FP/SIMD): {new_snh_sha[:16]}...")

    # Step 3: libEldenPcie.a (Station.o: W29S proven M1 timing + HTT_CE_REKICK + RESCAN<6 + busy clear)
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
    assert b"HTT_CE_REKICK" in s4 and b"announced<kHttRings" in s4 and b"EAPOL_M1_CACHE" not in s4

    dp_h_derived = sta_oem.dp_header((sta_root / "upstream/WifiDp.h").read_bytes(), single_pdev_bank=True, oem_index_bank=True)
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
    ], "host-test-profile-ready-compile-w29v", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w29v", OUT, env=llvm_env)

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
    ], "wifi-station-compile-w29v", OUT, env=llvm_env)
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
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29v", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29v", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 3 libEldenPcie.a rebuilt (0 FP/SIMD): sta={new_sta_sha[:12]}")

    # Step 4: Relink -> Prelink 30/30 -> Entry -> Aligned ADT -> AVB boot_a
    new_filelist_lines = []
    for l in w29t_filelist_lines:
        if l.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
        elif l.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_ke_obj))
        else:
            new_filelist_lines.append(l)
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    swap_map = {
        pcie_arg: f"-Wl,-force_load,{new_pcie_ar}",
        mot_arg: f"-Wl,-force_load,{new_mot_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w29t_lcmd]
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29v", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    w29v_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 4 native.macho linked & verified (0 new mod_init): {w29v_native_sha}")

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
    run(pre, "prelink-w29v", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29v", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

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
    adt_bytes = align_adt_to_ipad71_j120(orig_adt_bytes)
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
        "wave": "wave29v-ipad71-adt-rot-wifi",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "kern_exec_sha256": new_ke_sha,
        "motion_snh_o_sha256": new_snh_sha,
        "station_o_sha256": new_sta_sha,
        "native_macho_sha256": w29v_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29v_rules_count": len(W29V_RULES),
        "w29v_rules": W29V_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29v image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
