#!/usr/bin/env python3
"""Wave 29x5 Build (Soft Keyboard Height 258->343pt + Bluetooth 0x2007 Boot-Crash Fix):
1. Soft Keyboard Height Scaling to Official iPad Pro Proportions (+33%: 258.0pt -> 343.0pt):
   - Disassembly of 21H461 dyld_shared_cache_arm64.03 at 0x3503b58..0x3503b88 proved:
       0x3503b58: cmp  x27, #2
       0x3503b5c: cset w8, lo                  (e8 27 9f 1a)
       0x3503b60: adrp x9, 0x4592000
       0x3503b64: add  x9, x9, #0xf30          (0x4592f30: [258.0, 343.0])
       0x3503b68: ldr  d1, [x9, w8, uxtw #3]   (height = 258.0 when w8=0, 343.0 when w8=1)
       0x3503b7c: csel x21, x9, x8, lo         (layout name still uses flags from 0x3503b58!)
   - Patch 0x3503b5c: e8279f1a -> 28008052 (mov w8, #1): raises portrait keyboard height from
     258.0pt to 343.0pt (matching official iPad Pro height/width ratio on 952pt screen) in the
     exact same 4KB page 0x3503000 while keeping layout selection at 0x3503b7c intact!
   - Total cs_text_fixup rules: 60 + 13 = 73 <= 96.
2. Bluetooth Boot-Crash & Settings-Freeze Fix (BtBridge.c -> libEldenBluetooth.a):
   - Wave 29x3 & Wave 29x4 logs proved bluetoothd (pid=81) sent 0x2007 (LE Read Advertising
     Channel Tx Power) right after J120AP product-id enabled it; WCN7850 refused 0x2007 with
     status=0xc (Command Disallowed), causing bluetoothd to send HCI_Reset (0x0c03) and crash
     at pc=0 (leaving client=0 and freezing Settings -> Bluetooth).
   - Intercept opcode == 0x2007u in BtBridge.c and answer locally with HCI Command Complete
     (04 0e 05 01 07 20 00 00: status=0x00, tx_power=0 dBm), while preserving Wave 29x4's
     0x2001 BIT(40) clear (f3 -> f2) so Lenovo Stylus pairing receives standard v1 0x0a!
3. Preserves all Wave 29x4 / 29x3 / 29x2b / 29x1 / 29z wins: official 20B J120AP /product/product-id,
   post-SPU orient replay + SPU hex log, Backlight wake_grace, 16-ring Wi-Fi shadow_reg_v3,
   KeyStore OK (ephemeral-storage=1), HD/ROI ELDEN_FRAME2 v2, and silent baseline.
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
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
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29s_champion_wifi_bt_rot_kbd import (
    patch_bt_text_guard_h,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29t_hd_forensics4 import (
    WORK as WAVE29T_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x2_rot_j120ap_clean_kbd import (
    W29X2_RULES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    J120AP_PRODUCT_ID,
    align_adt_j120ap_product_id,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x4_rot_replay_bt_v1 import (
    WORK as WAVE29X4_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x5-kbd343-bt2007")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29x5-kbd343-bt2007-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29x5-kbd343-bt2007.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29x5-kbd343-bt2007.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29x5 (Kbd343+BT2007)"

# Clean 13 rules: Battery(5) + BT pairing(4) + SoftKbd 0px+343pt(4: .03+3503478, 35038c0, 35038cc, 3503b5c)
W29X5_RULES = list(W29X2_RULES) + [
    # 0x3503b5c: cset w8, lo (e8279f1a) -> mov w8, #1 (28008052) -> loads 343.0pt height from 0x4592f38
    "dyld_shared_cache_arm64.03,3503b5c,e8279f1a,28008052",
]


def render_w29x5_rules_c() -> str:
    lines = ["\tstatic const char *const w29x5_rules[] = {"]
    for r in W29X5_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29x5_rules) / sizeof(w29x5_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29x5_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    print("===================================================================")
    print(" Wave 29x5: SoftKbd 343pt Height (+33%) + BT 0x2007 Local Reply")
    print("===================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()

    w29x4_lcmd = json.loads((WAVE29X4_WORK / "kernel/link-command.json").read_text())
    bt_arg = next(s for s in w29x4_lcmd if "libEldenBluetooth.a" in s)
    old_bt_ar = Path(bt_arg.split(",", 2)[2])

    # ------------------------------------------------------------------
    # Step 1: Rebuild ubc_subr.o (60 + 13 = 73 <= 96, adds .03+3503b5c -> 343.0pt)
    # ------------------------------------------------------------------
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
        .replace(parsed_anchor, render_w29x5_rules_c() + parsed_anchor, 1)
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
    run(ucmd, "compile-ubc-subr-w29x5", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    new_cs_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1 ubc_subr.o rebuilt (60+{len(W29X5_RULES)}={60+len(W29X5_RULES)}<=96, +3503b5c=343pt): {new_cs_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild BtBridge.o -> libEldenBluetooth.a (local 0x2007 reply + 0x2001 BIT(40) clear)
    # ------------------------------------------------------------------
    w29t_bt_inc = WAVE29T_WORK / "kernel/bt_inc"
    w29x4_btb_c = WAVE29X4_WORK / "kernel/BtBridge.derived.c"
    btb_text = w29x4_btb_c.read_text(encoding="utf-8")

    anchor_2007 = "        if (op == 0x2001u && bytes >= 12u) {"
    patch_2007 = (
        "        if (op == 0x2007u && bytes >= 4u) {\n"
        "            static const uint8_t tx_pwr_rsp[8] = { 0x04u, 0x0eu, 0x05u, 0x01u, 0x07u, 0x20u, 0x00u, 0x00u };\n"
        "            answer(b, tx_pwr_rsp, sizeof(tx_pwr_rsp));\n"
        "            return;\n"
        "        }\n"
        "        if (op == 0x2001u && bytes >= 12u) {"
    )
    assert btb_text.count(anchor_2007) == 1
    btb_text = btb_text.replace(anchor_2007, patch_2007, 1)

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
    ], "bt-bridge-compile-w29x5", OUT, env=env)
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    new_btb_sha = sha_file(new_btb_obj)

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w29x5", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w29x5", OUT, cwd=bt_ar_dir)
    print(f"[OK] Step 2 libEldenBluetooth.a rebuilt (0x2007 local reply + 0x2001 BIT(40) clear, 0 FP/SIMD): {new_btb_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    fl_idx = w29x4_lcmd.index("-filelist")
    w29x4_fl_lines = Path(w29x4_lcmd[fl_idx + 1]).read_text().splitlines()
    new_fl_lines = [str(new_ubc_obj) if l.endswith("/ubc_subr.o") else l for l in w29x4_fl_lines]
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w29x4_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29x5", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    nat_bytes = (OUT / "native.macho").read_bytes()
    assert b"dyld_shared_cache_arm64.03,3503b5c,e8279f1a,28008052" in nat_bytes
    w29x5_native_sha = sha_file(OUT / "native.macho")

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
    run(pre, "prelink-w29x5", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29x5", OUT, WORK)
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
    adt_bytes = align_adt_j120ap_product_id(orig_adt_bytes)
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
        "wave": "wave29x5-kbd343-bt2007",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": w29x5_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_sha256": new_cs_sha,
        "bt_bridge_sha256": new_btb_sha,
        "cs_text_fixup_total": 60 + len(W29X5_RULES),
        "prelink_original_executables": 30,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29x5 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
