#!/usr/bin/env python3
"""Wave 51-Sprint 7 Fast Repack on top of Wave 51-Sprint 6 kernel (S6-1 Obs + W52-S1 Iris VPU 3.5).

Swaps only NativeAdrenoMetalV2.bundle (A830 Gen8 SYSMEM+Linear + SP_MRT_BLEND_CNTL_REG
+ A8XX SYSMEM bin/GMEM dimension reset):
  - 14,674,064 B, SHA256=b4291130039668f390fafdf093067caf5fa6668ddf69fee306452511ce38c853
  - 4K CDHash=63ff97585a93016db0bc4b7ea024b10af712b8c9

Outputs Explore A image under edl_work/stage7-fullstack-wave51s7/:
  - boot-signed-w51s7-metal-v2.img (342/1023 B boot-args, elden-metal=v2)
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
import zlib
from pathlib import Path

WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden")
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")

WAVE51S6_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s6")
WAVE51S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
WAVE51S1_IMG = EDL_WORK / "stage7-fullstack-wave51s1/boot-signed-fullstack-wave51s1.img"

V2_BUNDLE_DIR = AG_WORK / "wave51-nativemetal-a830/NativeAdrenoMetalV2_w51s7.bundle"
V2_BIN_EXPECTED_SIZE = 14674064
V2_BIN_EXPECTED_SHA256 = "672dbd8d2f086db97f05afe29fa28a1534f5f8d88938fafb2b2068374fd67302"
V2_BIN_EXPECTED_CDHASH = "b7562ab5bd178b5e67c8599475fad8171639339c"

PROBE_BIN_PATH = EDL_WORK / "stage7-fullstack-wave51s4/adrenoprobed_v2probe"
PROBE_EXPECTED_SIZE = 124704
PROBE_EXPECTED_SHA256 = "c9d2bab1d13245e5e747dfa31ff6fadf29fd9b5596d570cf6a335bac7c6c390b"
PROBE_EXPECTED_CDHASH = "f3fda1539a2bdd241df1e0c8e62c45e1c8e71f23"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6_FILES,
    INPUTS,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
    append_cdhashes,
    pad8,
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
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave51s2 import (
    build_fat16_84m,
)
from elden_hygiene_flags import (
    prune_builtin_boot_args,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s7")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave51s7"


def build_ngpuadd2_w51s7(base_addon: bytes, bundle_dir: Path, probe_bin: Path) -> tuple[bytes, dict]:
    assert base_addon[:8] == b"NGPUADD2"
    base_cnt = struct.unpack_from("<I", base_addon, 8)[0]
    probe_raw = probe_bin.read_bytes()
    assert len(probe_raw) == PROBE_EXPECTED_SIZE and sha_bytes(probe_raw) == PROBE_EXPECTED_SHA256
    probe_zdata = zlib.compress(probe_raw, 9)

    entries: list[tuple[str, int, int, bytes]] = []
    manifest: dict[str, dict] = {}
    at = 24
    for _ in range(base_cnt):
        nb, mode, sz, pk = struct.unpack_from("<IIQQ", base_addon, at)
        at += 24
        name = base_addon[at:at + nb - 1].decode("utf-8")
        at += (nb + 7) & ~7
        zdata = base_addon[at:at + pk]
        at += (pk + 7) & ~7
        assert not name.startswith("addons/NativeAdrenoMetalV2.bundle/")
        if name == "bin/adrenoprobed":
            entries.append((name, 0o755, len(probe_raw), probe_zdata))
            manifest[name] = {"mode": oct(0o755), "size": len(probe_raw), "packed": len(probe_zdata), "sha256": PROBE_EXPECTED_SHA256}
        else:
            entries.append((name, mode, sz, zdata))
            manifest[name] = {"mode": oct(mode), "size": sz, "packed": pk}

    v2_files = [
        ("addons/NativeAdrenoMetalV2.bundle/Info.plist", 0o644, bundle_dir / "Info.plist"),
        ("addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2", 0o755, bundle_dir / "NativeAdrenoMetalV2"),
        ("addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources", 0o644, bundle_dir / "_CodeSignature/CodeResources"),
    ]
    for rel, mode, fpath in v2_files:
        raw = fpath.read_bytes()
        if rel.endswith("/NativeAdrenoMetalV2"):
            assert len(raw) == V2_BIN_EXPECTED_SIZE and sha_bytes(raw) == V2_BIN_EXPECTED_SHA256
            magic, cputype, cpusubtype = struct.unpack_from("<III", raw, 0)
            assert magic == 0xfeedfacf and cputype == 0x100000c and cpusubtype == 0x0
        zdata = zlib.compress(raw, 9)
        entries.append((rel, mode, len(raw), zdata))
        manifest[rel] = {"mode": oct(mode), "size": len(raw), "packed": len(zdata), "sha256": sha_bytes(raw)}

    body = bytearray()
    for name, mode, sz, zdata in entries:
        nb = name.encode("utf-8") + b"\0"
        body += struct.pack("<IIQQ", len(nb), mode, sz, len(zdata))
        body += pad8(nb)
        body += pad8(zdata)
    total = 24 + len(body)
    return b"NGPUADD2" + struct.pack("<IIQ", len(entries), 0, total) + bytes(body), manifest


def main() -> None:
    ek_path = WAVE51S6_WORK / "entry/kernel.macho"
    assert ek_path.is_file(), f"Missing {ek_path}"
    assert V2_BUNDLE_DIR.is_dir(), f"Missing {V2_BUNDLE_DIR}"

    WORK.mkdir(parents=True, exist_ok=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)

    ek_bytes = ek_path.read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Reusing W51-S6 kernel.macho: {len(ek_bytes)} B SHA256={ek_sha[:16]}")

    shim = (WAVE51S2_WORK / "BootShim-84m.bin").read_bytes()
    w51s1_raw = WAVE51S1_IMG.read_bytes()
    w51s1_ksize = struct.unpack_from("<I", w51s1_raw, 8)[0]
    w51s1_decomp = gzip.decompress(w51s1_raw[4096:4096 + w51s1_ksize])
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w51s1_fat = Fat(w51s1_decomp[w51s1_decomp.find(b"ELDENRAM   ") - 43:])
    adt_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

    trust_bytes = append_cdhashes(base_trust_bytes, [V2_BIN_EXPECTED_CDHASH, PROBE_EXPECTED_CDHASH])
    assert bytes.fromhex(V2_BIN_EXPECTED_CDHASH) in trust_bytes
    gpuaddon_bytes, gpu_manifest = build_ngpuadd2_w51s7(base_gpuaddon_bytes, V2_BUNDLE_DIR, PROBE_BIN_PATH)
    assert len(gpu_manifest) == 116

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)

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
    loader_bytes = loader_path.read_bytes()
    data_bytes = data_path.read_bytes()
    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))

    wave_tag = "w51s7-explore-metal-v2"
    img_name = "boot-signed-w51s7-metal-v2.img"
    audit_name = "audit-w51s7-metal-v2.json"
    title = "FullStack-Wave51s7-ExploreA (A830 Gen8 SYSMEM SP_MRT_BLEND_CNTL V2)"
    extra_tokens = ["elden-dt2w=1", "elden-touch-fast=1", "elden-metal=v2"]
    expected_ba_len = 342

    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
        *extra_tokens,
    ])
    tokens = prune_builtin_boot_args(new_args.split())
    new_args = " ".join(tokens)
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes == expected_ba_len, f"{img_name}: {boot_args_bytes} != {expected_ba_len}"

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{title}"', 1)
    )
    identity = (
        ek_bytes + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
        + hashlib.sha256(shim).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_img = build_fat16_84m({
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_bytes,
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    })
    free_bytes, _ = fat16_free_bytes(fat_img)
    assert free_bytes >= int(1.5 * 1024 * 1024)

    compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / img_name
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

    win_img = OUT_WIN / img_name
    shutil.copyfile(signed, win_img)
    checked = check_image(win_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    out_sha = sha_file(win_img)

    audit = {
        "wave": wave_tag,
        "baseline_wave": "wave51s6 (S6-1 Obs + W52-S1)",
        "title": title,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "v2_bundle_size": V2_BIN_EXPECTED_SIZE,
        "v2_bundle_sha256": V2_BIN_EXPECTED_SHA256,
        "v2_bundle_cdhash": V2_BIN_EXPECTED_CDHASH,
        "fat16_free_bytes": free_bytes,
        "kernel_macho_sha256": ek_sha,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / audit_name).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {img_name}: SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}/1023B FAT16_free={free_bytes/(1024*1024):.2f}MiB")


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
