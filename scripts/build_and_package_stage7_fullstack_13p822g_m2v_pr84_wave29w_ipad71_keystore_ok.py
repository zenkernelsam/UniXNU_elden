#!/usr/bin/env python3
"""Wave 29w Build (iPad7,1/J120/2732 Native ADT + Keep ephemeral-storage=1 for KeyStore/BT + Clean12 + RotSpu + Wifi):
1. ADT Alignment from Wave 28w ADT:
   - /device-tree: model="iPad7,1", target-type="J120"
   - /device-tree/product: product-name & product-description="iPad Pro (12.9-inch) (2nd generation)",
     compatible-device-fallback="iPad6,7", artwork-device-subtype=2732, REMOVE supports-lotx!
   - /device-tree/chosen: KEEP ephemeral-storage=1 (required by EldenKeyStore qualification -> no Passcode, BT works!),
     ADD display-rotation=0.
   - HARD ASSERTION: /chosen/text-fixups (3942 B, 60 rules), ephemeral-storage=1, mac-address-bluetooth0,
     system-volume-auth-blob, root-matching, nvram-proxy-data are 100% BYTE-IDENTICAL!
2. Reuse Wave 29v verified ubc_subr.o (60+12=72<=96), libEldenMotion.a ('ashd' SPU + continuous 25Hz accel + DT nodes),
   libEldenPcie.a (W29S proven M1 timing + HTT_CE_REKICK + RESCAN<6 + busy clear), libEldenBluetooth.a,
   libShengUfs.a (HD/ROI), libNativeLegacyDisplay.late.a (ELDEN_FRAME2 v2), and kern_exec.o (marker=w29v clean prefs).
"""
from __future__ import annotations

import gzip
import hashlib
import json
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
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6_FILES,
    P15R3,
    INPUTS,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
    build_fat16_80m,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29v_ipad71_adt_rot_wifi import (
    WORK as WAVE29V_WORK,
    W29V_RULES,
    parse_adt,
    serialize_adt,
    prop_dict,
    set_prop,
    del_prop,
    find_child,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29w-ipad71-keystore-ok")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29w-ipad71-keystore-ok-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29w-ipad71-keystore-ok.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29w-ipad71-keystore-ok.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29w (iPad71J120+KeyStoreOK)"


def align_adt_keep_ephemeral(orig_adt: bytes) -> bytes:
    tree, end_off = parse_adt(orig_adt, 0)
    assert end_off == len(orig_adt) and serialize_adt(tree) == orig_adt
    chosen = find_child(tree, "chosen")
    product = find_child(tree, "product")
    orig_tf = prop_dict(chosen)["text-fixups"]
    orig_eph = prop_dict(chosen)["ephemeral-storage"]
    orig_bt_mac = prop_dict(chosen)["mac-address-bluetooth0"]
    orig_auth = prop_dict(chosen)["system-volume-auth-blob"]
    orig_root = prop_dict(chosen)["root-matching"]
    orig_nvram = prop_dict(chosen)["nvram-proxy-data"]

    set_prop(tree, "model", b"iPad7,1\0")
    set_prop(tree, "target-type", b"J120\0")
    set_prop(product, "product-name", b"iPad Pro (12.9-inch) (2nd generation)\0")
    set_prop(product, "product-description", b"iPad Pro (12.9-inch) (2nd generation)\0")
    set_prop(product, "compatible-device-fallback", b"iPad6,7\0")
    set_prop(product, "artwork-device-subtype", struct.pack("<I", 2732))
    assert del_prop(product, "supports-lotx")
    # KEEP ephemeral-storage=1 intact so EldenKeyStore qualifies cleanly (no Passcode, BT works)!
    set_prop(chosen, "display-rotation", struct.pack("<I", 0))

    new_adt = serialize_adt(tree)
    vtree, vend = parse_adt(new_adt, 0)
    assert vend == len(new_adt)
    vc = prop_dict(find_child(vtree, "chosen"))
    vp = prop_dict(find_child(vtree, "product"))
    vr = prop_dict(vtree)
    assert vc["text-fixups"] == orig_tf
    assert vc["ephemeral-storage"] == orig_eph == struct.pack("<I", 1)
    assert vc["mac-address-bluetooth0"] == orig_bt_mac
    assert vc["system-volume-auth-blob"] == orig_auth
    assert vc["root-matching"] == orig_root
    assert vc["nvram-proxy-data"] == orig_nvram
    assert vc["display-rotation"] == struct.pack("<I", 0)
    assert vr["model"] == b"iPad7,1\0" and vr["target-type"] == b"J120\0"
    assert vp["artwork-device-subtype"] == struct.pack("<I", 2732)
    assert "supports-lotx" not in vp
    print(f"[OK] ADT aligned to iPad7,1/J120/2732 + KEPT ephemeral-storage=1 ({len(orig_adt)}B -> {len(new_adt)}B; text-fixups 100% BYTE-IDENTICAL)")
    return new_adt


def main() -> None:
    print("===================================================================")
    print(" Wave 29w: iPad7,1/J120/2732 + KeyStore OK (keep ephemeral-storage)")
    print("===================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    ek_path = WAVE29V_WORK / "entry/kernel.macho"
    assert ek_path.is_file(), f"Missing Wave 29v kernel.macho: {ek_path}"
    ek_bytes = ek_path.read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Reusing verified Wave 29v entry/kernel.macho (Prelink 30/30, 0 FP/SIMD): {ek_sha[:16]}...")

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
    adt_bytes = align_adt_keep_ephemeral(orig_adt_bytes)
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
        "wave": "wave29w-ipad71-keystore-ok",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "boot_args_bytes": boot_args_bytes,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29v_rules_count": len(W29V_RULES),
        "w29v_rules": W29V_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29w image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
