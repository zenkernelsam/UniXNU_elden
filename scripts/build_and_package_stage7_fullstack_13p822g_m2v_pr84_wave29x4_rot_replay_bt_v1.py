#!/usr/bin/env python3
"""Wave 29x4 Build (Auto-Rotation Post-SPU/SpringBoard Replay + SPU Input Hex Telemetry + BT 0x2001 BIT(40) Clear for Stylus Pairing):
1. Auto-Rotation (drivers/EldenMotion/SensorPageNativeHid.cpp):
   - Logs exact structureInput hex bytes (up to 8B) in EldenSensorSpuClient::externalMethod() so we see
     what CoreMotion CLOrientationNotifier writes in selector=6 cmd=0x20 in_bytes=3 / in_bytes=1.
   - Fixes the Wave 29x3 timing gap where orient replay only fired at L3072 (before SpringBoard launched
     at L3583 and before CoreMotion woke accel/gyro at L4987..L4991):
       * Triggers requestOrientReplay() whenever accel/gyro ReportInterval transitions 0 -> >0.
       * Fires a finite 6-shot post-SPU replay at +3s, +6s, +10s, +15s, +22s, +30s after first SPU open.
       * Logs ELDEN_MOTION_HID orient-replay state=... sent=... rc=... (capped at 16 lines).
2. Bluetooth Stylus Pairing Fix (BtBridge.c -> libEldenBluetooth.a):
   - Wave 29z hands-on log proved bluetoothd sets BIT(40) in 0x2001 LE Set Event Mask
     (mask-in [7ffa863f07f30b00]), causing WCN7850 to return BT 5.4 subevent 0x29
     (LE Enhanced Connection Complete v2) on stylus connect; 21H461 bluetoothd ignored 0x29
     and timed out with 0x200e (Command Disallowed 0xc).
   - Clear BIT(40) (p[9] &= ~0x01u) in 0x2001 so WCN7850 sends standard v1 subevent 0x0a
     (LE Enhanced Connection Complete v1), and also clear gW29tLeInitiating on sub == 0x29u.
3. Preserves all Wave 29x3 / 29x2b / 29x1 / 29z wins: official 20B J120AP /product/product-id,
   clean 12-rule 0.0 px Soft Keyboard (60+12=72 <= 96), Backlight wake_grace, 16-ring Wi-Fi shadow_reg_v3,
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
BASE_NATIVE = CLEAN_BT_BASE / "native"
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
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
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29t_hd_forensics4 import (
    WORK as WAVE29T_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x2_rot_j120ap_clean_kbd import (
    W29X2_RULES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    WORK as WAVE29X3_WORK,
    J120AP_PRODUCT_ID,
    align_adt_j120ap_product_id,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x4-rot-replay-bt-v1")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29x4-rot-replay-bt-v1-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29x4-rot-replay-bt-v1.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29x4-rot-replay-bt-v1.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29x4 (RotReplay+BTv1)"


def main() -> None:
    print("===================================================================")
    print(" Wave 29x4: Auto-Rot Post-SPU Replay + BT 0x2001 BIT(40) Clear")
    print("===================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()

    w29x3_lcmd = json.loads((WAVE29X3_WORK / "kernel/link-command.json").read_text())
    mot_arg = next(s for s in w29x3_lcmd if "libEldenMotion.a" in s)
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    bt_arg = next(s for s in w29x3_lcmd if "libEldenBluetooth.a" in s)
    old_bt_ar = Path(bt_arg.split(",", 2)[2])

    # ------------------------------------------------------------------
    # Step 1: Rebuild mot_SensorPageNativeHid.o -> libEldenMotion.a
    # ------------------------------------------------------------------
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
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w29x4",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w29x4", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    snh_raw = new_snh_obj.read_bytes()
    for m in (b"ELDEN_MOTION_HID orient-replay", b"in=[%s]"):
        assert m in snh_raw, f"Missing marker {m!r} in mot_SensorPageNativeHid.o"
    new_snh_sha = sha_file(new_snh_obj)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w29x4", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w29x4", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 1 libEldenMotion.a rebuilt (post-SPU replay + in=[hex], 0 FP/SIMD): {new_snh_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild BtBridge.o -> libEldenBluetooth.a (clear 0x2001 BIT(40))
    # ------------------------------------------------------------------
    w29t_bt_inc = WAVE29T_WORK / "kernel/bt_inc"
    w29t_btb_c = WAVE29T_WORK / "kernel/BtBridge.derived.c"
    btb_text = w29t_btb_c.read_text(encoding="utf-8")
    old_mask = "            p[5] |= 0x02u; /* BIT(9): LE Enhanced Connection Complete */"
    new_mask = (
        "            p[5] |= 0x02u; /* BIT(9): LE Enhanced Connection Complete */\n"
        "            p[9] &= (uint8_t)~0x01u; /* Clear BIT(40): force v1 0x0a instead of BT5.4 v2 0x29 */"
    )
    assert btb_text.count(old_mask) == 1
    btb_text = btb_text.replace(old_mask, new_mask, 1)

    old_init_clr = "if (sub == PbLeConnComplete || sub == PbLeEnhConnComplete) gW29tLeInitiating = 0u;"
    new_init_clr = "if (sub == PbLeConnComplete || sub == PbLeEnhConnComplete || sub == 0x29u) gW29tLeInitiating = 0u;"
    assert btb_text.count(old_init_clr) == 1
    btb_text = btb_text.replace(old_init_clr, new_init_clr, 1)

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
    ], "bt-bridge-compile-w29x4", OUT, env=env)
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    new_btb_sha = sha_file(new_btb_obj)

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w29x4", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w29x4", OUT, cwd=bt_ar_dir)
    print(f"[OK] Step 2 libEldenBluetooth.a rebuilt (0x2001 BIT(40) cleared -> v1 0x0a, 0 FP/SIMD): {new_btb_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    lcmd = []
    for s in w29x3_lcmd:
        if s == mot_arg:
            lcmd.append(f"-Wl,-force_load,{new_mot_ar}")
        elif s == bt_arg:
            lcmd.append(f"-Wl,-force_load,{new_bt_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29x4", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    w29x4_native_sha = sha_file(OUT / "native.macho")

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
    run(pre, "prelink-w29x4", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29x4", OUT, WORK)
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
        "wave": "wave29x4-rot-replay-bt-v1",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": w29x4_native_sha,
        "kernel_macho_sha256": ek_sha,
        "mot_SensorPageNativeHid_sha256": new_snh_sha,
        "bt_bridge_sha256": new_btb_sha,
        "cs_text_fixup_total": 60 + len(W29X2_RULES),
        "prelink_original_executables": 30,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29x4 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
