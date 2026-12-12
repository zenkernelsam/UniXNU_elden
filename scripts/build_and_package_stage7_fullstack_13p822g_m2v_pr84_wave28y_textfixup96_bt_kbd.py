#!/usr/bin/env python3
"""Wave 28y: CS_TEXT_FIXUP_MAX=96 (unblocks all 20 dropped bluetoothd hooks!) +
built-in backboardd,4ae84,21008052,01008052 (GSKeyboardSetHardwareKeyboardAttached(0))
WITHOUT modifying /chosen/text-fixups in ADT (keeps ELDEN_BT_RUNTIME + ELDEN_WIFI_ASSETS 100% intact!).

Root causes proven by Wave 28x Boot #2:
  1. ubc_subr.c had `#define CS_TEXT_FIXUP_MAX 40`, while /chosen/text-fixups has 60 entries
     (0..3 shared cache/BTAudioHAL, 4..39 bluetoothd 0x2c00..0x2e50 cave, 40..59 ALL 20 bluetoothd
     branch hooks!). Slots 40..59 were silently dropped as `text-fixups[40..59]: too long or table full, ignored`!
  2. Modifying /chosen/text-fixups in ADT broke `table_bytes == sizeof(elden_bt_runtime_fixups)` in
     `elden_bt_runtime_prepare()` and `elden_wifi_assets_prepare()`. Keeping ADT untouched restores both!
  3. Built-in `backboardd,4ae84,21008052,01008052` in `cs_text_fixup_init()` applies directly to
     `backboardd` with zero ADT change and zero table overflow.
  4. Keeps 12-service disabled.plist (re-disables PerfPowerServices* for Settings stability) +
     exact-CDHash `bluetoothd` cs=0x300 owner launch + Wave 28w ADT BT MAC.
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
from replay_xnu_objects import sections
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
    BASE_XNU,
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    WORK as WAVE28J_WORK,
    load_py_module,
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28s_ux_perf_kbd_pwr_wifi import (
    W28S_BUILTIN_BOOT_ARGS_STR,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28t_kbd_settings_wifi_bt import (
    W28T_DISABLED_SERVICES,
    build_wave28t_watchdog_policy,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28v_bt_batt_kbd import (
    WORK as WAVE28V_WORK,
    BLUETOOTHD_OWNER_LAUNCH_V_C,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28y-textfixup96-bt-kbd")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28y-textfixup96-bt-kbd-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28y-textfixup96-bt-kbd.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28y-textfixup96-bt-kbd.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28y (TF96+BT+Kbd)"

BB_BUILTIN_RULE_C = '''\t/* Wave 28y: built-in backboardd hardware-keyboard gate fixup (mov w1,#1 -> mov w1,#0) */
\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&
\t    cs_text_fixup_parse("backboardd,4ae84,21008052,01008052", &cs_text_fixups[cs_text_fixup_count])) {
\t\tcs_text_fixup_count++;
\t}
'''


def main() -> None:
    print("=================================================================")
    print(" Wave 28y: CS_TEXT_FIXUP_MAX=96 (All 60 BT Fixups + backboardd)")
    print("=================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w28v_lcmd = json.loads((WAVE28V_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28v_lcmd.index("-filelist")
    w28v_filelist_lines = Path(w28v_lcmd[fl_idx + 1]).read_text().splitlines()

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # 1. Rebuild ubc_subr.o (unit 645): CS_TEXT_FIXUP_MAX 40 -> 96 + built-in backboardd rule
    orig_ubc_c = (WAVE28J_WORK / "kernel/ubc_subr.c").read_text(encoding="utf-8")
    assert orig_ubc_c.count("#define CS_TEXT_FIXUP_MAX 40") == 1
    parsed_anchor = "\tcs_text_fixup_parsed = cs_text_fixup_count;"
    assert orig_ubc_c.count(parsed_anchor) == 1
    patched_ubc_c = (
        orig_ubc_c
        .replace("#define CS_TEXT_FIXUP_MAX 40", "#define CS_TEXT_FIXUP_MAX 96", 1)
        .replace(parsed_anchor, BB_BUILTIN_RULE_C + parsed_anchor, 1)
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
    run(ucmd, "compile-ubc-subr-w28y", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    assert b"backboardd,4ae84,21008052,01008052" in ubc_raw
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1 ubc_subr.o rebuilt (CS_TEXT_FIXUP_MAX=96 + backboardd,4ae84, 0 FP/SIMD): {new_ubc_sha[:16]}...")

    # 2. Rebuild kern_exec.o (unit 584): 12 disabled + exact-CDHash bluetoothd cs=0x300 (NO BT_CHIP hack)
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_text, rendered_policy, log_marker = build_wave28t_watchdog_policy(
        wd_src.read_text(encoding="utf-8"), W28S_BUILTIN_BOOT_ARGS_STR
    )
    wd_bytes, wd_n = guard_mod.patch(wd_text.encode("utf-8"))
    assert wd_n == 1
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_bytes(wd_bytes)

    orig_icon_inc = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu/kernel/EldenIconCpuCommon.inc").read_text(encoding="utf-8")
    anchor = "    if(elden_bt_owner_launch(p,imgp,error,reason))return 1;"
    fn_anchor = "static int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n{"
    assert orig_icon_inc.count(anchor) == 1 and fn_anchor in orig_icon_inc
    patched_icon_inc = orig_icon_inc.replace(
        fn_anchor, BLUETOOTHD_OWNER_LAUNCH_V_C + "\n" + fn_anchor, 1
    ).replace(
        anchor, anchor + "\n    if(elden_bluetoothd_owner_launch(p,imgp,error,reason))return 1;", 1
    )
    icon_out = OUT / "EldenIconCpuCommon.inc"
    icon_out.write_text(patched_icon_inc, encoding="utf-8")
    shutil.copy2(WAVE28V_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28V_WORK / "kernel/kern_exec.overlay.json").read_text())
    swapped_wd = swapped_ic = 0
    def patch_ke_ov(nodes):
        nonlocal swapped_wd, swapped_ic
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(wd_out)
                    swapped_wd += 1
                elif bn == "EldenIconCpuCommon.inc":
                    n["external-contents"] = str(icon_out)
                    swapped_ic += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    assert swapped_wd >= 1 and swapped_ic >= 1
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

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
    run(ke_cmd, "compile-kern-exec-w28y", OUT, cwd=ke_cwd, env=env)
    assert sections(new_kern_exec_obj).get("__DATA/__mod_init_func") == sections(WAVE28V_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28V_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] Step 2 kern_exec.o rebuilt (12 disabled + BT AMFI cs=0x300, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # 3. Relink native.macho (swap BOTH ubc_subr.o and kern_exec.o) -> Prelink 30/30 -> entry
    swapped_u = swapped_k = 0
    new_filelist_lines = []
    for l in w28v_filelist_lines:
        if l.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_k += 1
        elif l.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
            swapped_u += 1
        else:
            new_filelist_lines.append(l)
    assert swapped_k == 1 and swapped_u == 1, f"swapped_k={swapped_k} swapped_u={swapped_u}"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w28v_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28y", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28V_WORK / "kernel/native.macho")
    w28y_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 3 native.macho linked & verified (0 new mod_init): {w28y_native_sha}")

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
    run(pre, "prelink-w28y", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w28y", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # 4. Reuse Wave 28w ADT UNTOUCHED (keeps exact elden_bt_runtime_fixups + BT MAC!)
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
        "wave": "wave28y-textfixup96-bt-kbd",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "kern_exec_sha256": new_ke_sha,
        "native_macho_sha256": w28y_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "builtin_fixup": "backboardd,4ae84,21008052,01008052",
        "disabled_services_count": len(W28T_DISABLED_SERVICES),
        "disabled_services": W28T_DISABLED_SERVICES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 28y image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
