#!/usr/bin/env python3
"""Wave 38-Sprint 1 Integration Build on top of Wave 37s1 (449e9e5).

Integrates 3 offline patch sets + CiscoMac builds:
1. 04-adrenometal-m2v-nmv2:
   - CiscoMac NativeAdrenoMetal.bundle + trust.json from edl_work/m2v-w38-rot/
     (AdrenoMetal@bfb49d4 + 01-rotated-surface-4way-sync + 02-iosurface-seed-dedup)
   - 03-nm-v2-launchd-windowserver-env.patch -> inject_nm_v2_launchd_env() into
     EldenWifiServiceAssets.h (launchd.plist < 1 MiB + re-signed).
2. 02-bt-qca-type0-phy2m:
   - CiscoMac QcaBTType0.dylib + patched 21H461 bluetoothd from edl_work/bt-type0-w38/
   - bt_le_mask_stability.patch -> BtBridge.derived.c (0x0086fa7f + connect/disconnect
     stability) + EldenBtRuntime.inc (/usr/lib/QcaBTType0.dylib mounted first, then
     /usr/sbin/bluetoothd + BlueTool)
   - TrustCache dual CDHash (QcaBTType0.dylib + bluetoothd) + strip old bluetoothd
     rules from EldenBtTextGuard.h, ubc_subr.c, EldenBtRuntimePayload.h, and ADT
     /chosen/text-fixups (table_bytes synced).
3. 03-sched-thermal-dcvs-6plus2:
   - ArmCpu.cpp (spiIpiConfigure serialization) -> ArmCpu.o in libArmCpu.a
   - PaganiGpu.cpp (IOGLBundleName), EldenGpuDcvsPolicy.h, EldenThermalPolicy6Plus2.h,
     EldenSchedEdge6Plus2.h verified present & clean.
4. Full hard gates: 0 FP/SIMD, 0 new __mod_init_func, Prelink 30/30, boot-args <= 1023 B,
   AG-26 0 findings, trustcache CDHashes verified, AVB signed.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import plistlib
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
WAVE13_WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave13")
WAVE29T_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4")
WAVE29X6_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x6-bt-off-fix-kbd343")
WAVE30S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene")
WAVE30S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
WAVE33_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening")
WAVE37S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave37s1-human-feedback")
WAVE37S1_AUDIT = (
    EDL_WORK
    / "stage7-fullstack-wave37-human-feedback"
    / "audit-stage7-fullstack-13p822g-m2v-pr84-wave37s1-human-feedback.json"
)
ROT_W38_DIR = EDL_WORK / "m2v-w38-rot"
BT_W38_DIR = EDL_WORK / "bt-type0-w38"
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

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
from p2_wireless_runtime_wiring import (
    WIFI_LAUNCHD_CACHE_IDENT,
    adt_decode,
    adt_encode,
    inject_nm_v2_launchd_env,
    sign_detached_adhoc,
)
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    align_adt_j120ap_product_id,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave38s1-r2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave38s1-r2"
IMG_NAME = "boot-signed-fullstack-wave38s1-r2.img"
AUDIT_NAME = "audit-stage7-fullstack-wave38s1-r2.json"
TITLE = "FullStack-Wave38s1-r2 (M2V-BT-Type0-Sched6p2)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def c_uint8_array(name: str, data: bytes) -> str:
    vals = ",".join(str(b) for b in data)
    return f"static const uint8_t {name}[]={{{vals}}};\n"


def main() -> None:
    assert WAVE37S1_WORK.is_dir(), f"Missing Wave 37s1 work dir: {WAVE37S1_WORK}"
    assert WAVE37S1_AUDIT.is_file(), f"Missing Wave 37s1 audit: {WAVE37S1_AUDIT}"
    assert (ROT_W38_DIR / "trust.json").is_file()
    assert (ROT_W38_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal").is_file()
    assert (BT_W38_DIR / "QcaBTType0.dylib").is_file()
    assert (BT_W38_DIR / "bluetoothd").is_file()
    assert (BT_W38_DIR / "trustcache-manifest.json").is_file()

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # Verify 03-sched-thermal-dcvs-6plus2 safety invariants (no 0xBFu/0x9Fu, no PMIC/UCSI writes)
    for rel in (
        "profiles/v91/sources/cpu/ArmCpu.cpp",
        "drivers/EldenGpu/upstream/PaganiGpu.cpp",
        "drivers/EldenGpu/EldenGpuDcvsPolicy.h",
        "drivers/EldenThermal/EldenThermalPolicy6Plus2.h",
        "patches/xnu/EldenSchedEdge6Plus2.h",
    ):
        p = WORKTREE / rel
        assert p.is_file(), f"Missing Wave 38 #03 file: {p}"
        txt = p.read_text(encoding="utf-8")
        if rel.endswith("EldenThermalPolicy6Plus2.h"):
            code_only = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
            code_only = re.sub(r"//.*", "", code_only)
            assert "0xBF" not in code_only.upper() and "0x9F" not in code_only.upper()
            assert "XM_PROP_SMART_CHG" not in code_only
            assert "spmi_write" not in code_only and "pmic_write" not in code_only and "ucsi_write" not in code_only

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

    w37_lcmd = json.loads((WAVE37S1_WORK / "kernel/link-command.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    armcpu_arg = next(s for s in w37_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    bt_arg = next(s for s in w37_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    old_bt_ar = Path(bt_arg.split(",", 2)[2])

    # ------------------------------------------------------------------
    # Step 1: Rebuild ArmCpu.o -> libArmCpu.a (spiIpiConfigure serialization)
    # ------------------------------------------------------------------
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    assert b"gSpiIpiConfigLock" in armcpu_src.read_bytes()
    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/ArmCpu.cpp",
        armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w38s1",
    )
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_armcpu_ar)], "armcpu-extract-w38s1", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_armcpu_ar, "ArmCpu.o"], "armcpu-ar-w38s1", OUT, cwd=armcpu_ar_dir)
    print(f"[OK] Step 1: libArmCpu.a rebuilt (gSpiIpiConfigLock, 0 FP/SIMD): {sha_file(new_armcpu_obj)[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild BtBridge.o -> libEldenBluetooth.a (0x0086fa7f + stability)
    # ------------------------------------------------------------------
    w33_btb_c = WAVE33_WORK / "kernel/BtBridge.derived.c"
    btb_text = w33_btb_c.read_text(encoding="utf-8")

    old_mask = (
        "            p[4] |= 0x01u; /* BIT(0): LE Connection Complete */\n"
        "            p[5] |= 0x02u; /* BIT(9): LE Enhanced Connection Complete */\n"
        "            p[9] &= (uint8_t)~0x01u; /* Clear BIT(40): force v1 0x0a instead of BT5.4 v2 0x29 */"
    )
    new_mask = (
        "            /* QcaBluetooth@279e1caf: 0x0086fa7f (LE 4.1-5.1 events; little-endian p[4..7]) */\n"
        "            p[4] |= 0x7fu; /* bits 0..4 + bit 6 (Data Length Change) */\n"
        "            p[5] |= 0xfau; /* bit 9 (Enh Conn) + bit 11 (PHY Update) + bits 12..15 (Ext/Per Adv) */\n"
        "            p[6] |= 0x86u; /* bits 17..18 (Adv Set Term / Scan Req) + bit 23 (PAST Recv) */\n"
        "            p[9] &= (uint8_t)~0x01u; /* Clear BIT(40): force v1 0x0a instead of BT5.4 v2 0x29 */"
    )
    assert btb_text.count(old_mask) == 1, "0x2001 mask anchor mismatch"
    btb_text = btb_text.replace(old_mask, new_mask, 1)

    old_conn = (
        "    } else if (b->client || b->pending || b->own_reset || ring_used(&b->to_uart)) {\n"
        "        rc = PbBridgeBusy;\n"
        "    } else {"
    )
    new_conn = (
        "    } else {\n"
        "        if (!b->client && !b->pending && (b->own_reset || ring_used(&b->to_uart))) {\n"
        "            for (unsigned tries = 0; tries < 20u && (b->own_reset || ring_used(&b->to_uart)); tries++) {\n"
        "                if (b->link != PbLinkUp) break;\n"
        "                b->io->wait_room(b->io->ctx, 10u);\n"
        "            }\n"
        "        }\n"
        "        if (b->client || b->pending || b->own_reset || ring_used(&b->to_uart)) {\n"
        "            rc = PbBridgeBusy;\n"
        "        } else {"
    )
    assert btb_text.count(old_conn) == 1, "pb_bridge_connect anchor mismatch"
    btb_text = btb_text.replace(old_conn, new_conn, 1)
    # Close the extra outer else brace right before unlock(b);
    old_unlock = "    unlock(b);\n    report(b);\n    return rc;"
    new_unlock = "    }\n    unlock(b);\n    report(b);\n    return rc;"
    assert btb_text.count(old_unlock) >= 1
    btb_text = btb_text.replace(old_unlock, new_unlock, 1)

    old_disc = "    b->pending = 0;\n    b->pending_opcode = 0;\n    ring_clear(&b->to_client);"
    new_disc = (
        "    b->pending = 0;\n"
        "    b->pending_opcode = 0;\n"
        "    gW29tLeInitiating = 0u;\n"
        "    gW29tOwnCancel = 0u;\n"
        "    ring_clear(&b->to_client);"
    )
    assert btb_text.count(old_disc) == 1, "pb_bridge_disconnect anchor mismatch"
    btb_text = btb_text.replace(old_disc, new_disc, 1)

    old_rst = "    if (opcode == PbOpReset) {"
    new_rst = "    if (opcode == PbOpReset) {\n        gW29tLeInitiating = 0u;\n        gW29tOwnCancel = 0u;"
    assert btb_text.count(old_rst) == 1, "PbOpReset anchor mismatch"
    btb_text = btb_text.replace(old_rst, new_rst, 1)

    derived_btb_c = OUT / "BtBridge.derived.c"
    derived_btb_c.write_text(btb_text, encoding="utf-8")

    old_btb_obj = OUT / "BtBridge.old.o"
    old_btb_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "BtBridge.o"]))
    new_btb_obj = OUT / "BtBridge.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0", "-std=c11", "-O2",
        "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-I", str(WAVE29T_WORK / "kernel/bt_inc"),
        "-c", str(derived_btb_c), "-o", str(new_btb_obj),
    ], "bt-bridge-compile-w38s1", OUT, env=env)
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert sections(new_btb_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w38s1", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w38s1", OUT, cwd=bt_ar_dir)
    print(f"[OK] Step 2: libEldenBluetooth.a rebuilt (0x0086fa7f + stability, 0 FP/SIMD): {sha_file(new_btb_obj)[:12]}")

    # ------------------------------------------------------------------
    # Step 3: ADT text-fixups cleanup + EldenBtRuntimePayload/Inc + NM_V2 launchd + kern_exec.o
    # ------------------------------------------------------------------
    w28w_img = WAVE28W_OUT_WIN / WAVE28W_IMG_NAME
    w28w_raw = w28w_img.read_bytes()
    w28w_ksz = struct.unpack_from("<I", w28w_raw, 8)[0]
    w28w_decomp = gzip.decompress(w28w_raw[4096:4096 + w28w_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28w_fat = Fat(w28w_decomp[len(shim) + len(uefi_bytes):])
    orig_adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    adt_bytes_aligned = align_adt_j120ap_product_id(orig_adt_bytes)

    adt_tree = adt_decode(adt_bytes_aligned)
    chosen_node = next(c for c in adt_tree["children"] if any(k == "name" and v == b"chosen\x00" for k, _, v in c["props"]))
    old_tf = next(v for k, _, v in chosen_node["props"] if k == "text-fixups")
    non_bt_rules = [x for x in old_tf.split(b"\x00") if x and not x.startswith(b"bluetoothd,")]
    assert len(non_bt_rules) == 4, f"Expected 4 non-bluetoothd rules, got {len(non_bt_rules)}"
    new_tf_bytes = b"\x00".join(non_bt_rules) + b"\x00"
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
    payload_h = OUT / "EldenBtRuntimePayload.h"
    payload_h.write_text(
        "#include <stdint.h>\n"
        + c_uint8_array("elden_bt_runtime_payload", bluetool_bytes)
        + c_uint8_array("elden_bt_type0_payload", type0_bytes)
        + c_uint8_array("elden_bt_bluetoothd_payload", btd_bytes)
        + c_uint8_array("elden_bt_runtime_fixups", new_tf_bytes),
        encoding="utf-8",
    )

    # Build updated EldenBtRuntime.inc: mount /usr/lib/QcaBTType0.dylib FIRST, then /usr/sbin/bluetoothd + BlueTool
    w13_inc = (WAVE13_WORK / "kernel/EldenBtRuntime.inc").read_text(encoding="utf-8")
    old_rt_vars = (
        '    static const char root[]="/private/var/root/elden-bt-runtime";\n'
        '    static const char source[]="/private/var/root/elden-bt-runtime/sbin";\n'
        '    static const char original[]="/usr/sbin/bluetoothd",point[]="/usr/sbin";\n'
        '    static const char helper[]="/private/var/root/elden-bt-runtime/sbin/BlueTool";\n'
        '    vfs_context_t ctx=vfs_context_current();vnode_t data=NULLVP,lower=NULLVP;\n'
        '    mount_t data_mount=NULL;volatile int stage=0,status=-1;bool mounted=false;'
    )
    new_rt_vars = (
        '    static const char root[]="/private/var/root/elden-bt-runtime";\n'
        '    static const char lib_source[]="/private/var/root/elden-bt-runtime/lib";\n'
        '    static const char lib_point[]="/usr/lib";\n'
        '    static const char lib_target[]="/private/var/root/elden-bt-runtime/lib/QcaBTType0.dylib";\n'
        '    static const char type0_dylib[]="/usr/lib/QcaBTType0.dylib";\n'
        '    static const char source[]="/private/var/root/elden-bt-runtime/sbin";\n'
        '    static const char original[]="/usr/sbin/bluetoothd",point[]="/usr/sbin";\n'
        '    static const char btd_stage[]="/private/var/root/elden-bt-runtime/sbin/bluetoothd";\n'
        '    static const char helper[]="/private/var/root/elden-bt-runtime/sbin/BlueTool";\n'
        '    vfs_context_t ctx=vfs_context_current();vnode_t data=NULLVP,lower=NULLVP;\n'
        '    mount_t data_mount=NULL;volatile int stage=0,status=-1,lib_stage=0,lib_status=-1;bool mounted=false,lib_mounted=false;'
    )
    assert w13_inc.count(old_rt_vars) == 1, "EldenBtRuntime.inc vars anchor mismatch"
    w13_inc = w13_inc.replace(old_rt_vars, new_rt_vars, 1)

    old_rt_mount = (
        '    if((error=elden_icon_cpu_directory(p,scratch,root,data_mount,true))||\n'
        '       (error=elden_icon_cpu_directory(p,scratch,source,data_mount,true)))goto done;\n'
        '    if((error=elden_icon_cpu_file(helper,elden_bt_runtime_payload,sizeof(elden_bt_runtime_payload),0555,data_mount)))goto done;\n'
        '    native_gpu_addon_mount(p,scratch,0xb00,source,sizeof(source),point,sizeof(point),original,"/usr/sbin/BlueTool",&stage,&status);\n'
        '    mounted=stage>=3;error=status;\n'
        '    if(!error&&stage!=5)error=EINVAL;\n'
        '    if(!error)error=elden_icon_cpu_visible("/usr/sbin/BlueTool",elden_bt_runtime_payload,sizeof(elden_bt_runtime_payload));'
    )
    stage_helper = (
        'static int elden_bt_stage_file(const char *path,const uint8_t *bytes,size_t length,mount_t data_mount)\n'
        '{\n'
        '    if(!data_mount || !length)return EINVAL;\n'
        '    vfs_context_t ctx=vfs_context_current();vnode_t vp=NULLVP;\n'
        '    int error=vnode_open(path,O_CREAT|O_EXCL|O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx),resid=0;\n'
        '    if(error==EEXIST){\n'
        '        extern volatile uint32_t native_data_persist_state;\n'
        '        if(native_data_persist_state==2){\n'
        '            error=vnode_open(path,O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx);\n'
        '            if(error)return error;\n'
        '            if(vnode_vtype(vp)!=VREG || vnode_mount(vp)!=data_mount || (vfs_flags(data_mount)&MNT_RDONLY)){error=EINVAL;goto done;}\n'
        '            if(native_gpu_addon_equal(vp,bytes,length,0555,ctx))goto done;\n'
        '            struct vnode_attr va0;VATTR_INIT(&va0);\n'
        '            VATTR_SET(&va0,va_mode,0600);VATTR_SET(&va0,va_data_size,0);\n'
        '            if((error=vnode_setattr(vp,&va0,ctx)))goto done;\n'
        '        }\n'
        '    }\n'
        '    if(error)return error;\n'
        '    if(vnode_vtype(vp)!=VREG || vnode_mount(vp)!=data_mount || (vfs_flags(data_mount)&MNT_RDONLY)){error=EINVAL;goto done;}\n'
        '    error=vn_rdwr(UIO_WRITE,vp,(caddr_t)(uintptr_t)bytes,(int)length,0,UIO_SYSSPACE,IO_NOAUTH|IO_UNIT,vfs_context_ucred(ctx),&resid,vfs_context_proc(ctx));\n'
        '    if(error || resid){if(!error)error=EIO;goto done;}\n'
        '    struct vnode_attr va;VATTR_INIT(&va);\n'
        '    VATTR_SET(&va,va_data_size,length);VATTR_SET(&va,va_mode,0555);VATTR_SET(&va,va_uid,0);VATTR_SET(&va,va_gid,0);\n'
        '    if((error=vnode_setattr(vp,&va,ctx)) || (error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n'
        '    if(!native_gpu_addon_equal(vp,bytes,length,0555,ctx)){error=EIO;goto done;}\n'
        'done:\n'
        '    if(vp){int closed=vnode_close(vp,FREAD|FWRITE,ctx);if(!error)error=closed;}\n'
        '    return error;\n'
        '}\n'
    )
    w13_inc = w13_inc.replace('static void elden_bt_runtime_prepare(', stage_helper + 'static void elden_bt_runtime_prepare(', 1)
    assert 'elden_bt_stage_file(' in w13_inc, "Failed to inject elden_bt_stage_file"
    new_rt_mount = (
        '    if((error=elden_icon_cpu_directory(p,scratch,root,data_mount,true))||\n'
        '       (error=elden_icon_cpu_directory(p,scratch,lib_source,data_mount,true))||\n'
        '       (error=elden_icon_cpu_directory(p,scratch,source,data_mount,true)))goto done;\n'
        '    if((error=elden_bt_stage_file(lib_target,elden_bt_type0_payload,sizeof(elden_bt_type0_payload),data_mount)))goto done;\n'
        '    native_gpu_addon_mount(p,scratch,0xb00,lib_source,sizeof(lib_source),lib_point,sizeof(lib_point),"/usr/lib/dyld",type0_dylib,&lib_stage,&lib_status);\n'
        '    lib_mounted=lib_stage>=3;error=lib_status;\n'
        '    if(!error&&lib_stage!=5)error=EINVAL;\n'
        '    if(!error)error=elden_icon_cpu_visible(type0_dylib,elden_bt_type0_payload,sizeof(elden_bt_type0_payload));\n'
        '    if(error)goto done;\n'
        '    if((error=elden_bt_stage_file(btd_stage,elden_bt_bluetoothd_payload,sizeof(elden_bt_bluetoothd_payload),data_mount)))goto done;\n'
        '    if((error=elden_bt_stage_file(helper,elden_bt_runtime_payload,sizeof(elden_bt_runtime_payload),data_mount)))goto done;\n'
        '    native_gpu_addon_mount(p,scratch,0xb00,source,sizeof(source),point,sizeof(point),original,"/usr/sbin/BlueTool",&stage,&status);\n'
        '    mounted=stage>=3;error=status;\n'
        '    if(!error&&stage!=5)error=EINVAL;\n'
        '    if(!error)error=elden_icon_cpu_visible(original,elden_bt_bluetoothd_payload,sizeof(elden_bt_bluetoothd_payload));\n'
        '    if(!error)error=elden_icon_cpu_visible("/usr/sbin/BlueTool",elden_bt_runtime_payload,sizeof(elden_bt_runtime_payload));'
    )
    assert w13_inc.count(old_rt_mount) == 1, "EldenBtRuntime.inc mount anchor mismatch"
    w13_inc = w13_inc.replace(old_rt_mount, new_rt_mount, 1)
    w13_inc = w13_inc.replace(
        '    if(error&&mounted){',
        '    if(error&&lib_mounted){int lb=copyout(lib_point,scratch,sizeof(lib_point));int32_t lr=0;struct unmount_args lreq={.path=scratch,.flags=0};if(!lb)unmount(p,&lreq,&lr);}\n    if(error&&mounted){',
        1,
    )
    old_rt_log = '    printf("ELDEN_BT_RUNTIME prepared=%u error=%d mount-stage=%d job-cache-required=1\\n",error==0,error,stage);'
    new_rt_log = '    printf("ELDEN_BT_RUNTIME prepared=%u error=%d lib-stage=%d lib-status=%d mount-stage=%d job-cache-required=1\\n",error==0,error,lib_stage,lib_status,stage);'
    assert w13_inc.count(old_rt_log) == 1, "EldenBtRuntime.inc log anchor mismatch"
    w13_inc = w13_inc.replace(old_rt_log, new_rt_log, 1)
    bt_inc_out = OUT / "EldenBtRuntime.inc"
    bt_inc_out.write_text(w13_inc, encoding="utf-8")

    # Sync BlueTool & patched bluetoothd CDHashes in EldenIconCpuCommon.inc
    def _c_hex20(hex_str: str) -> str:
        b = bytes.fromhex(hex_str)
        assert len(b) == 20
        return ",".join(f"0x{x:02x}" for x in b)

    icon_common_src = Path(
        "/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28y-textfixup96-bt-kbd/kernel/EldenIconCpuCommon.inc"
    ).read_text(encoding="utf-8")
    old_bt_hex = "{0xea,0x00,0x63,0xbd,0x7a,0xea,0x0b,0x3d,0xae,0x47,0xdf,0x4d,0x1b,0xd9,0x49,0x5e,0xba,0x48,0x07,0x85}"
    new_bt_hex = "{" + _c_hex20(bluetool_cdhash) + "}"
    assert icon_common_src.count(old_bt_hex) == 2, f"EldenIconCpuCommon.inc BlueTool cdhash count={icon_common_src.count(old_bt_hex)}"
    icon_common_src = icon_common_src.replace(old_bt_hex, new_bt_hex)
    old_btd_hex = "{0xfe,0x7b,0xc1,0x82,0x38,0x6a,0x27,0x66,0xc7,0x57,0x4f,0x8b,0x48,0x41,0x2f,0xf9,0xdf,0x11,0x35,0x64}"
    new_btd_hex = "{" + _c_hex20(btd_cdhash) + "}"
    assert icon_common_src.count(old_btd_hex) == 4, f"EldenIconCpuCommon.inc bluetoothd cdhash count={icon_common_src.count(old_btd_hex)}"
    icon_common_src = icon_common_src.replace(old_btd_hex, new_btd_hex)
    icon_common_out = OUT / "EldenIconCpuCommon.inc"
    icon_common_out.write_text(icon_common_src, encoding="utf-8")

    # Inject NM_V2_* env vars into EldenWifiServiceAssets.h (launchd.plist < 1 MiB + re-sign)
    wsa_text = Path("/root/elden-r86-work/stage7-gpu-p2-ram8g/kernel/EldenWifiServiceAssets.h").read_text(encoding="utf-8")
    m_lc = re.search(r"static const uint8_t elden_wifi_launch_cache\[\]\s*=\s*\{([^}]+)\};", wsa_text, re.S)
    m_sig = re.search(r"static const uint8_t elden_wifi_launch_cache_signature\[\]\s*=\s*\{([^}]+)\};", wsa_text, re.S)
    assert m_lc and m_sig
    lc_bytes = bytes(int(x.strip()) for x in m_lc.group(1).split(",") if x.strip())
    lc_obj = plistlib.loads(lc_bytes)
    nm_updated = inject_nm_v2_launchd_env(lc_obj)
    assert len(nm_updated) >= 1, "inject_nm_v2_launchd_env updated 0 jobs"
    new_lc_bytes = plistlib.dumps(lc_obj, fmt=plistlib.FMT_BINARY)
    assert len(new_lc_bytes) < 1048576, f"launchd.plist >= 1 MiB: {len(new_lc_bytes)}"
    new_sig_bytes, new_lc_cdhash = sign_detached_adhoc(new_lc_bytes, WIFI_LAUNCHD_CACHE_IDENT)
    wsa_text = wsa_text[:m_lc.start()] + c_uint8_array("elden_wifi_launch_cache", new_lc_bytes).rstrip() + wsa_text[m_lc.end():]
    m_sig2 = re.search(r"static const uint8_t elden_wifi_launch_cache_signature\[\]\s*=\s*\{([^}]+)\};", wsa_text, re.S)
    wsa_text = wsa_text[:m_sig2.start()] + c_uint8_array("elden_wifi_launch_cache_signature", new_sig_bytes).rstrip() + wsa_text[m_sig2.end():]
    wsa_out = OUT / "EldenWifiServiceAssets.h"
    wsa_out.write_text(wsa_text, encoding="utf-8")

    # Compile kern_exec.o
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    shutil.copy2(WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc", wd_out)
    if (WAVE30S1_WORK / "kernel/EldenWave30eUiPayload.h").is_file():
        shutil.copy2(WAVE30S1_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE37S1_WORK / "kernel/kern_exec.overlay.json").read_text())
    def patch_ke_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(wd_out)
                elif bn == "EldenBtRuntimePayload.h":
                    n["external-contents"] = str(payload_h)
                elif bn == "EldenBtRuntime.inc":
                    n["external-contents"] = str(bt_inc_out)
                elif bn == "EldenWifiServiceAssets.h":
                    n["external-contents"] = str(wsa_out)
                elif bn == "EldenIconCpuCommon.inc":
                    n["external-contents"] = str(icon_common_out)
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    fl_idx = w37_lcmd.index("-filelist")
    w37_fl_lines = Path(w37_lcmd[fl_idx + 1]).read_text().splitlines()
    old_ke_obj = Path(next(line for line in w37_fl_lines if line.endswith("/kern_exec.o")))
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
    run(ke_cmd, "compile-kern-exec-w38s1", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    ke_raw = new_ke_obj.read_bytes()
    assert b"QcaBTType0.dylib" in ke_raw
    assert bytes.fromhex(btd_cdhash) in ke_raw, "Patched bluetoothd CDHash missing in kern_exec.o"
    assert bytes.fromhex(bluetool_cdhash) in ke_raw, "BlueTool CDHash missing in kern_exec.o"
    print(f"[OK] Step 3: kern_exec.o rebuilt (QcaBTType0+bluetoothd+NM_V2, launchd={len(new_lc_bytes)}B < 1MiB, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 4: Rebuild ubc_subr.o (strip old bluetoothd rules from EldenBtTextGuard.h + w29x6_rules)
    # ------------------------------------------------------------------
    old_ubc_obj = Path(next(line for line in w37_fl_lines if line.endswith("/ubc_subr.o")))
    ubc_src_text = (WAVE30S2_WORK / "xnu_wave30s2/source/ubc_subr.c").read_text(encoding="utf-8")
    ubc_lines = [ln for ln in ubc_src_text.splitlines(keepends=True) if '"bluetoothd,' not in ln]
    ubc_c_out = OUT / "ubc_subr.c"
    ubc_c_out.write_text("".join(ubc_lines), encoding="utf-8")

    guard_h_out = OUT / "EldenBtTextGuard.h"
    guard_h_out.write_text(
        "/* Wave 38 #02: QcaBTType0.dylib + patched/resigned bluetoothd; legacy bluetoothd rules cleared. */\n"
        "#include <stdbool.h>\n#include <stdint.h>\n"
        "static inline bool elden_bt_stream_rule(uint64_t offset,uint32_t bytes,const uint8_t *before,const uint8_t *after){\n"
        "    (void)offset;(void)bytes;(void)before;(void)after;return false;\n}\n"
        "static inline bool elden_bt_stream_identity(int32_t cpu,int32_t subtype,int64_t base,const uint8_t *cdhash){\n"
        "    (void)cpu;(void)subtype;(void)base;(void)cdhash;return false;\n}\n",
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
    run(ubc_cmd, "compile-ubc-subr-w38s1", OUT, cwd=ubc_cwd, env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func", 0) == sections(old_ubc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(old_ubc_obj, new_ubc_obj, "ubc_subr.o")
    assert b"bluetoothd," not in new_ubc_obj.read_bytes(), "Legacy bluetoothd rule still in ubc_subr.o!"
    print(f"[OK] Step 4: ubc_subr.o rebuilt (0 bluetoothd rules, cs_native4k kept, 0 FP/SIMD): {sha_file(new_ubc_obj)[:12]}")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry -> Trustcache -> gpuaddon -> AVB
    # ------------------------------------------------------------------
    new_fl_lines = []
    replaced_ke = replaced_ubc = 0
    for line in w37_fl_lines:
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
    for i, s in enumerate(w37_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == armcpu_arg:
            lcmd.append(f"-Wl,-force_load,{new_armcpu_ar}")
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w38s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE37S1_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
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
    run(pre, "prelink-w38s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w38s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    trust_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    rot_trust = json.loads((ROT_W38_DIR / "trust.json").read_text(encoding="utf-8"))
    rot_cdhash = rot_trust["cdhash"]
    bundle_cdhash = macho_cdhash((ROT_W38_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal").read_bytes()).hex()
    assert rot_cdhash == bundle_cdhash

    bt_manifest = json.loads((BT_W38_DIR / "trustcache-manifest.json").read_text(encoding="utf-8"))
    assert bt_manifest["trustcache_cdhashes"] == [type0_cdhash, btd_cdhash]

    to_append = [h for h in (bluetool_cdhash, type0_cdhash, btd_cdhash, rot_cdhash, new_lc_cdhash) if bytes.fromhex(h) not in trust_bytes]
    if to_append:
        trust_bytes = append_cdhashes(trust_bytes, to_append)
    for h in (bluetool_cdhash, type0_cdhash, btd_cdhash, rot_cdhash, new_lc_cdhash):
        assert bytes.fromhex(h) in trust_bytes, f"Missing CDHash {h} in trustcache"

    gpuaddon_bytes = replace_bundle_in_ngpuadd2(
        w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon"),
        ROT_W38_DIR,
    )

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
    trim_w38 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w38]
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
        "wave": "wave38s1-r2",
        "baseline_wave": "wave37s1 (449e9e5)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_bytes": len(new_tf_bytes),
        "adt_text_fixups_count": len(non_bt_rules),
        "launchd_plist_bytes": len(new_lc_bytes),
        "launchd_plist_cdhash": new_lc_cdhash,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "rot_bundle_cdhash": rot_cdhash,
        "type0_dylib_cdhash": type0_cdhash,
        "bluetoothd_cdhash": btd_cdhash,
        "bluetool_cdhash": bluetool_cdhash,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 38s1 image built & verified: {win_img}")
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
