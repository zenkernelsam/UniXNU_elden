#!/usr/bin/env python3
"""
Wave 28w: Bluetooth ADT /arm-io/bluetooth local-mac-address Fix
===============================================================
Built directly on top of Wave 28v (which already includes:
- ELDEN_WCN + ELDEN_PCIE radio restore (WcnPowerNative 958 segs + EldenWifi WBM/MHI fix)
- ELDEN_BTD_OWNER_LAUNCH exact-CDHash cs=0x300 respawn admission
- Physical Power/Vol+/Vol- buttons, default rainbow wallpaper, 120 Hz pacing):

Root cause caught in Wave 28v:
  tools/bt_registry_adt.py created /arm-io/bluetooth WITHOUT local-mac-address,
  and NativeHost.cpp only attached a separate IOService under IOResources without
  setting local-mac-address on /arm-io/bluetooth in gIODTPlane. As a result,
  bluetoothd matched /arm-io/bluetooth, read all-00s MAC ("Not a valid MAC address
  (all 00s)"), and exited with "No bluetooth on this device."

Fix (aligned with ios-on-switch-lmao tools/package/adt_edit.py:288):
  Set local-mac-address = 02:70:32:2f:c0:02 on /arm-io/bluetooth,
  mac-address-bluetooth0 = 02:70:32:2f:c0:02 on /chosen, and
  bluetooth-le = 1 on /product directly in kernel.macho.adt.

Safety invariants preserved: 0 FP/SIMD, 0 new __mod_init_func, Prelink 30/30,
UEFI FD 22f6d1dd..., AVB floor=1738713600 / footer=0 / parent=3, boot_args <= 1023 B.
"""
import gzip
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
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
    STAGE6_FILES, P15R3, INPUTS,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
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
    adt_decode, adt_encode, _find_child, _get_prop, _set_prop, verify_wave28j_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28v_bt_batt_kbd import (
    WORK as WAVE28V_WORK,
    OUT_WIN as WAVE28V_OUT_WIN,
    IMG_NAME as WAVE28V_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28w-bt-adt-mac")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28w-bt-adt-mac-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28w-bt-adt-mac.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28w-bt-adt-mac.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28w (BT-MAC)"
BT_LOCAL_MAC = bytes([0x02, 0x70, 0x32, 0x2F, 0xC0, 0x02])


def patch_wave28w_adt(adt_bytes: bytes) -> bytes:
    tree = adt_decode(adt_bytes)
    arm = _find_child(tree, "arm-io")
    assert arm is not None, "ADT missing /arm-io"
    bt = _find_child(arm, "bluetooth")
    assert bt is not None, "ADT missing /arm-io/bluetooth"
    _set_prop(bt, "local-mac-address", BT_LOCAL_MAC)

    chosen = _find_child(tree, "chosen")
    assert chosen is not None, "ADT missing /chosen"
    _set_prop(chosen, "mac-address-bluetooth0", BT_LOCAL_MAC)

    product = _find_child(tree, "product")
    assert product is not None, "ADT missing /product"
    assert _find_child(product, "haptics") is None, "IRON LAW: /product/haptics MUST NOT exist!"
    _set_prop(product, "bluetooth-le", struct.pack("<I", 1))

    out = adt_encode(tree)
    # Read-back verify
    t2 = adt_decode(out)
    assert _get_prop(_find_child(_find_child(t2, "arm-io"), "bluetooth"), "local-mac-address") == BT_LOCAL_MAC
    assert _get_prop(_find_child(t2, "chosen"), "mac-address-bluetooth0") == BT_LOCAL_MAC
    assert _get_prop(_find_child(t2, "product"), "bluetooth-le") == struct.pack("<I", 1)
    return out


def main():
    print("=================================================================")
    print(" Wave 28w: Bluetooth ADT /arm-io/bluetooth local-mac-address Fix")
    print("=================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w28v_img = WAVE28V_OUT_WIN / WAVE28V_IMG_NAME
    w28v_raw = w28v_img.read_bytes()
    w28v_ksz = struct.unpack_from("<I", w28v_raw, 8)[0]
    w28v_decomp = gzip.decompress(w28v_raw[4096:4096 + w28v_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28v_fat = Fat(w28v_decomp[len(shim) + len(uefi_bytes):])

    ek_bytes = w28v_fat.read("EFI/UniXNU/Payloads/kernel.macho")
    trust_bytes = w28v_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    old_adt_bytes = w28v_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28v_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

    adt_bytes = patch_wave28w_adt(old_adt_bytes)
    verify_wave28j_adt(adt_bytes, old_adt_bytes, "wave28w BT MAC ADT")
    print(f"[OK] Patched ADT /arm-io/bluetooth local-mac-address={BT_LOCAL_MAC.hex(':')} ({len(old_adt_bytes)}B -> {len(adt_bytes)}B)")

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
        "wave": "wave28w-bt-adt-mac",
        "title": TITLE,
        "session": session,
        "image_path_win": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "bt_local_mac": BT_LOCAL_MAC.hex(":"),
        "adt_sha256": sha_bytes(adt_bytes),
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 28w image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
