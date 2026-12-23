#!/usr/bin/env python3
"""Pack the EFP-B1 entry kernel into a new signed boot candidate (offline).

Uses the existing H27 signed boot image as the parent template, preserving its
loader/shim/UEFI, TrustCache, GPU addon, data payload, and unixnu.toml args.
Only kernel.macho is replaced with the EFP entry candidate. Output goes to a
fresh isolated directory; no device operation is performed.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import argparse
from pathlib import Path

ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tools"), str(ROOT / "tools/device")]
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m  # type: ignore  # noqa: E402
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes  # type: ignore  # noqa: E402
from avb_guard import check_image, metadata as avb_metadata  # type: ignore  # noqa: E402
from boot_formats import Fat  # type: ignore  # noqa: E402

BASE = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h27-110g/boot-signed-h27-110g-120hz-pen.img")
ENTRY = Path(os.environ.get("EFP_PACK_ENTRY", "/root/elden-r86-work/efp-b1-20261219-r7/entry/kernel.macho"))
OUT_DIR = Path(os.environ.get("EFP_PACK_OUT_DIR", "/root/elden-r86-work/efp-b1-20261219-r7/boot-image-r2"))
INPUTS = Path("/root/elden-r86-inputs")


def extract(img: Path):
    raw = img.read_bytes()
    ks = struct.unpack_from("<I", raw, 8)[0]
    decomp = gzip.decompress(raw[4096:4096 + ks])
    fat_off = decomp.find(b"ELDENRAM   ") - 43
    if fat_off < 0:
        raise RuntimeError("ELDENRAM marker not found")
    return raw, decomp, fat_off, Fat(decomp[fat_off:])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--extra-args", default="", help="extra boot args appended to inherited parent args")
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--label", default="base")
    a = ap.parse_args()
    out_dir = a.out_dir
    if out_dir.exists():
        raise SystemExit(f"refusing to overwrite existing output dir: {out_dir}")
    out_dir.mkdir(parents=True)
    if not ENTRY.exists():
        raise SystemExit(f"missing EFP entry: {ENTRY}")
    ek_b = ENTRY.read_bytes()
    raw, decomp, fat_off, fat = extract(BASE)
    shim_b = decomp[:128]
    uefi_b = decomp[128:fat_off]
    loader_b = fat.read("EFI/BOOT/BOOTAA64.EFI")
    data_b = fat.read("EFI/UniXNU/Payloads/data.packed")
    adt_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    tc_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpu_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    orig_toml = fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    m = re.search(r"elden-debug-session=([0-9a-f]{16})", orig_toml)
    if not m:
        raise RuntimeError("session not found in unixnu.toml")
    old_sess = m.group(1)
    base_tpl = orig_toml.replace(old_sess, "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_tpl, re.M).group(1)
    new_args = old_args + ((" " + a.extra_args) if a.extra_args else "")
    if "elden-audio=0" not in new_args:
        raise RuntimeError("inherited template lost elden-audio=0")
    args_len = len(new_args.replace("@SESSION@", "0" * 16).encode("utf-8"))
    if args_len > 1023:
        raise RuntimeError(f"boot-args too long: {args_len}")
    tpl = base_tpl.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)

    ident = (
        ek_b + tpl.encode("utf-8") + adt_b
        + hashlib.sha256(tc_b).digest() + hashlib.sha256(gpu_b).digest()
        + hashlib.sha256(shim_b).digest() + hashlib.sha256(data_b).digest()
    )
    sess = hashlib.sha256(ident).hexdigest()[:16]
    menu = tpl.replace("@SESSION@", sess).encode("utf-8")
    fat_img = build_fat16_84m({
        "EFI/BOOT/BOOTAA64.EFI": loader_b,
        "EFI/UniXNU/unixnu.toml": menu,
        "EFI/UniXNU/Payloads/kernel.macho": ek_b,
        "EFI/UniXNU/Payloads/data.packed": data_b,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": tc_b,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_b,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpu_b,
    })
    fr = fat16_free_bytes(fat_img)
    free_b = fr[0] if isinstance(fr, tuple) else fr
    if free_b <= 1048576:
        raise RuntimeError(f"insufficient FAT free space: {free_b}")
    payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=6, mtime=0)
    hdr = bytearray(raw[:4096])
    struct.pack_into("<I", hdr, 8, len(payload))
    kpad = (len(payload) + 4095) & ~4095
    suffix = "" if a.label == "base" else "-" + a.label
    out_img = out_dir / f"boot-signed-efp-b1-h27-120hz-pen{suffix}.img"
    out_img.write_bytes(bytes(hdr) + payload + bytes(kpad - len(payload)))

    stock_boot = INPUTS / "signing/stock-boot.img"
    avbtool = [sys.executable, str(INPUTS / "signing/avbtool.py")]
    avb_key = INPUTS / "signing/signing-key.pem"
    stock_meta = avb_metadata(stock_boot)
    prop_args = []
    for pk, pv in stock_meta["props"].items():
        prop_args += ["--prop", f"{pk}:{pv}"]
    subprocess.run(
        avbtool + [
            "add_hash_footer", "--image", str(out_img),
            "--partition_size", "100663296", "--partition_name", "boot",
            "--algorithm", "SHA256_RSA4096", "--key", str(avb_key),
            "--rollback_index", "1738713600", "--rollback_index_location", "0",
            "--salt", stock_meta["hashes"]["boot"][1].hex(),
        ] + prop_args,
        check=True,
    )
    chk = check_image(out_img, "boot_a")
    if dict(chk.props) != stock_meta["props"]:
        raise RuntimeError("AVB properties differ from stock template")
    result = {
        "base_image": str(BASE),
        "entry_sha256": hashlib.sha256(ek_b).hexdigest(),
        "image": str(out_img),
        "size": out_img.stat().st_size,
        "sha256": chk.sha256,
        "session": sess,
        "args_len": args_len,
        "args_inherited": True,
        "fat_free_bytes": free_b,
        "avb_props_match_stock": True,
        "device_operation": False,
    }
    (out_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("[PASS] EFP-B1 signed boot candidate created (offline; not flashed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
