#!/usr/bin/env python3
"""Pack EFP-B1 + root fpdec launchd job candidate (offline, no device write).

Base: H27 signed 120hz-pen boot image (payloads other than kernel/data/tc kept).
Changes:
  - kernel.macho -> fpdec-job entry/kernel.macho
  - data.packed  -> data-110g-fpdec-r1.packed (contains /private/var/mobile/fpdec_y700)
  - trustcache  -> replace launchd cache CDHash and append fpdec CDHash entry
  - args         -> inherit + append "efp=3"
Rebuilds FAT and AVB-signs into a fresh output directory under r1.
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
import zlib
from pathlib import Path

ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "scripts"), str(ROOT / "tools"), str(ROOT / "tools/device")]
from boot_args_hygiene import audit_boot_args, sanitize_boot_args  # type: ignore
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m, PayloadFat  # type: ignore
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes  # type: ignore
from avb_guard import check_image, metadata as avb_metadata  # type: ignore
from boot_formats import Fat  # type: ignore

BASE = Path(os.environ.get("EFP_BASE_IMAGE", "/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h28b-110g/boot-signed-h28b-110g-165hz-full.img"))
ENTRY = Path(os.environ.get("EFP_ENTRY", "/root/elden-r86-work/efp-b1-20261219-fpdecjob-r3/entry/kernel.macho"))
DATA_OVERRIDE = os.environ.get("EFP_DATA_PACKED", "").strip()
OUT_DIR = Path(os.environ.get("EFP_OUT_DIR", "/root/elden-r86-work/efp-b1-20261219-fpdecjob-r3/boot-image-r4"))
FPDEC_BIN = Path(os.environ.get("EFP_FPDEC_BIN", "/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/efp-b1-20261219/fpdec_y700-ios-arm64-console-r4"))
INPUTS = Path("/root/elden-r86-inputs")
OLD_LAUNCHD = bytes.fromhex(os.environ.get("EFP_OLD_LAUNCHD", "4bc4e2a3909f7297f38e94c93ed305daeb302973"))
NEW_LAUNCHD = bytes.fromhex(os.environ.get("EFP_NEW_LAUNCHD", "28ebfa90ccddac8d8755de3144dc76b2f6b3f238"))
FPDEC_CDHASH = bytes.fromhex(os.environ.get("EFP_FPDEC_CDHASH", "b18e1be232a11df4f02e64478dbc21e6ea795a58"))
JOBTEST = os.environ.get("EFP_PACK_JOBTEST") == "1"
GATE3 = os.environ.get("EFP_GATE3_TEST") == "1"
GATE3_EXEC = os.environ.get("EFP_GATE3_EXEC") == "1"
GATE4_DAEMON = os.environ.get("EFP_GATE4_DAEMON") == "1"
SYNC_APPS = os.environ.get("EFP_SYNC_APPS") == "1"
EXTRA_BOOT_ARGS = os.environ.get("EFP_EXTRA_BOOT_ARGS", "").strip()
STRIP_USB_DEBUG = os.environ.get("EFP_STRIP_USB_DEBUG") == "1"
FAIRPLAYD_BIN = Path(os.environ.get("EFP_FAIRPLAYD_BIN", "/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/efp-b1-20261219/elden-fairplayd-ios-arm64-r2"))
BOOT_PROFILE = os.environ.get("EFP_BOOT_PROFILE", "bringup").strip().lower()
FAT_MIB = int(os.environ.get("EFP_FAT_MIB", "84"))
BOOTSHIM_OVERRIDE = os.environ.get("EFP_BOOTSHIM", "")
JOB_KEY = "daemons/org.unixnu.elden.fairplayd.plist" if GATE4_DAEMON else "daemons/org.unixnu.elden.fpdec-test.plist"
JOB_LABEL = "org.unixnu.elden.fairplayd" if GATE4_DAEMON else "org.unixnu.elden.fpdec-test"


class PayloadFat92M(PayloadFat):
    def __init__(self):
        from make_payload import Fat16Builder
        Fat16Builder.__init__(self, 188416)  # 92 MiB (96,468,992 B)
        self.aliases = {0: set()}
        self.append_rows(0, self.entry(b"ELDENRAM   ", 8, 0, 0))

    def _choose_geometry(self):
        return 4, 184


def build_fat16_92m(files: dict[str, bytes]) -> bytes:
    volume = PayloadFat92M()
    dirs = {"": 0}
    for name, data in sorted(files.items()):
        parent = ""
        parts = name.split("/")
        for part in parts[:-1]:
            key = (parent + "/" if parent else "") + part
            if key not in dirs:
                dirs[key] = volume.directory(dirs[parent], part)
            parent = key
        volume.file(dirs[parent], parts[-1], data)
    if volume.next_cluster > len(volume.fat):
        raise ValueError("FAT entries exhausted")
    return volume.finish()


def add_fpdec_plist(gpu_b: bytes, add_plist: bool = True) -> bytes:
    if gpu_b[:8] != b"NGPUADD2":
        raise RuntimeError("unexpected GPU addon magic")
    count, zero, total = struct.unpack_from("<IIQ", gpu_b, 8)
    off = 24
    entries = []
    for _ in range(count):
        pl, mode, rs, ps = struct.unpack_from("<IIQQ", gpu_b, off)
        off += 24
        rel = gpu_b[off:off + pl - 1].decode("utf-8")
        off += (pl + 7) & ~7
        packed = gpu_b[off:off + ps]
        off += (ps + 7) & ~7
        entries.append((rel, mode, rs, packed))
    if off != len(gpu_b):
        raise RuntimeError("GPU addon length mismatch")
    if any(e[0] == JOB_KEY for e in entries):
        raise RuntimeError("fpdec daemon plist already in GPU addon")
    job = {
        "Label": JOB_LABEL,
        "ProgramArguments": (
            ["/usr/libexec/elden-fairplayd" if os.environ.get("EFP_LANINSTALLD_SWAP_BIN", "").strip() else "/usr/libexec/elden-laninstalld"] if (GATE4_DAEMON and os.environ.get("EFP_LANINSTALLD_AS_FAIRPLAYD") == "1") else (
            ["/usr/libexec/elden-fairplayd", "serve",
             "--listen", ":17777",
             "--manifest", "/private/var/db/elden-fairplayd-manifest.json",
             "--apps-root", "/private/var/containers/Bundle/Application",
             "--cred", "/usr/libexec/TestFlight.cred",
             "--appregd", "/usr/libexec/elden-appregd",
             "--fpdec", "/usr/libexec/fpdec_y700",
             "--dev", "/dev/elden_fp"] if (GATE4_DAEMON and os.environ.get("EFP_LAN_INSTALLER") == "1") else (
            ["/usr/libexec/elden-fairplayd", "sync-apps",
             "--manifest", "/private/var/db/elden-fairplayd-manifest.json",
             "--apps-root", "/private/var/containers/Bundle/Application",
             "--cred", "/usr/libexec/TestFlight.cred",
             "--fpdec", "/usr/libexec/fpdec_y700",
             "--dev", "/dev/elden_fp"] if (GATE4_DAEMON and SYNC_APPS) else (
            ["/usr/libexec/elden-fairplayd", "rebuild",
             "--manifest", "/private/var/db/elden-fairplayd-manifest.json",
             "--fpdec", "/usr/libexec/fpdec_y700",
             "--dev", "/dev/elden_fp"] if GATE4_DAEMON else (
            ["/usr/libexec/fpdec_y700", "register-exec-status" if GATE3_EXEC else "register-status", "/usr/libexec/TestFlight.encrypted",
                             "/usr/libexec/TestFlight.sinf", "/usr/libexec/TestFlight.supf",
                             "/usr/libexec/TestFlight.cred", "--dev", "/dev/elden_fp"] if GATE3 else
                            ["/usr/libexec/fpdec_y700", "status"]))))),
        "UserName": "root",
        "RunAtLoad": True,
        "ProcessType": "Background",
    }
    if GATE4_DAEMON:
        if os.environ.get("EFP_LAN_INSTALLER") == "1" or os.environ.get("EFP_LANINSTALLD_AS_FAIRPLAYD") == "1":
            job["KeepAlive"] = True
            job["ThrottleInterval"] = 5
        else:
            # FP-03 / NR-4: event-driven launchd WatchPaths wake on app container / appregd changes.
            job["WatchPaths"] = [
                "/private/var/containers/Bundle/Application",
                "/private/var/mobile/Library/org.unixnu.elden.app-registration.applied.plist",
            ]
            job["ThrottleInterval"] = 5
    plist_bytes = plistlib.dumps(job, fmt=plistlib.FMT_XML)
    fpdec_bytes = FPDEC_BIN.read_bytes()
    entries.append(("bin/fpdec_y700", 0o755, len(fpdec_bytes), zlib.compress(fpdec_bytes, 9)))
    if GATE4_DAEMON:
        fpd_bytes = FAIRPLAYD_BIN.read_bytes()
        lan_swap_bin = os.environ.get("EFP_LANINSTALLD_SWAP_BIN", "").strip()
        if lan_swap_bin:
            lan_bytes = Path(lan_swap_bin).read_bytes()
            entries.append(("bin/elden-fairplayd", 0o755, len(lan_bytes), zlib.compress(lan_bytes, 9)))
            if os.environ.get("EFP_SKIP_FAIRPLAYD_SYNC") != "1":
                entries.append(("bin/elden-fairplayd-sync", 0o755, len(fpd_bytes), zlib.compress(fpd_bytes, 9)))
        else:
            entries.append(("bin/elden-fairplayd", 0o755, len(fpd_bytes), zlib.compress(fpd_bytes, 9)))
        manifest_obj = [{
            "id": "com.apple.TestFlight",
            "app_path": "/usr/libexec",
            "generation": 1,
            "artifacts": [{
                "binary_path": "/usr/libexec/TestFlight.encrypted",
                "sinf_path": "/usr/libexec/TestFlight.sinf",
                "supf_path": "/usr/libexec/TestFlight.supf",
                "credential_path": "/usr/libexec/TestFlight.cred",
                "slices": [{"device": 1, "inode": 1, "cpu_type": 0x100000c, "cpu_subtype": 0}],
            }],
        }]
        # Pad with trailing newlines so in-place gpuaddon overwrite clears any larger prior manifest.
        mf_bytes = (json.dumps(manifest_obj, indent=2) + "\n").encode("utf-8").ljust(1024, b"\n")
        entries.append(("bin/fairplayd-manifest.json", 0o600, len(mf_bytes), zlib.compress(mf_bytes, 9)))
    lan_bin_env = os.environ.get("EFP_LANINSTALLD_BIN", "").strip()
    if lan_bin_env:
        lan_bytes = Path(lan_bin_env).read_bytes()
        entries.append(("bin/elden-laninstalld", 0o755, len(lan_bytes), zlib.compress(lan_bytes, 9)))
        if os.environ.get("EFP_LANINSTALLD_AS_FAIRPLAYD") != "1":
            lan_job = {
                "Label": "org.unixnu.elden.laninstalld",
                "ProgramArguments": ["/usr/libexec/elden-laninstalld"],
                "UserName": "root",
                "RunAtLoad": True,
                "KeepAlive": True,
                "ThrottleInterval": 5,
                "ProcessType": "Background",
            }
            lan_plist = plistlib.dumps(lan_job, fmt=plistlib.FMT_XML)
            entries.append(("daemons/org.unixnu.elden.laninstalld.plist", 0o644, len(lan_plist), zlib.compress(lan_plist, 9)))
    if GATE3:
        private = Path(os.environ.get("EFP_GATE3_PRIV_DIR", "/root/elden-r86-work/gate3-private-r13"))
        for rel, name in (
            ("bin/TestFlight.encrypted", ("TestFlight.encrypted", 0o755 if GATE3_EXEC else 0o600)),
            ("bin/TestFlight.sinf", ("TestFlight.sinf", 0o600)),
            ("bin/TestFlight.supf", ("TestFlight.supf", 0o600)),
            ("bin/TestFlight.cred", ("TestFlight.cred", 0o600)),
        ):
            fname, fmode = name
            data = (private / fname).read_bytes()
            entries.append((rel, fmode, len(data), zlib.compress(data, 9)))
    if add_plist:
        entries.append((JOB_KEY, 0o644, len(plist_bytes), zlib.compress(plist_bytes, 9)))
    auth_dylib = os.environ.get("EFP_APPLE_AUTH_DYLIB", "").strip()
    if auth_dylib:
        ad_bytes = Path(auth_dylib).read_bytes()
        entries.append(("usrlib/libunixnu_apple_auth_store.dylib", 0o755, len(ad_bytes), zlib.compress(ad_bytes, 9)))
    ldid_dylib = os.environ.get("EFP_LDID_DYLIB", "").strip()
    if ldid_dylib:
        ld_bytes = Path(ldid_dylib).read_bytes()
        entries.append(("usrlib/libunixnu-ldid.dylib", 0o755, len(ld_bytes), zlib.compress(ld_bytes, 9)))
    anisetted_bin = os.environ.get("EFP_ANISETTED_BIN", "").strip()
    if anisetted_bin:
        ab_bytes = Path(anisetted_bin).read_bytes()
        entries.append(("bin/unixnu-anisetted", 0o755, len(ab_bytes), zlib.compress(ab_bytes, 9)))
    anisetted_plist = os.environ.get("EFP_ANISETTED_PLIST", "").strip()
    if anisetted_plist:
        ap_bytes = Path(anisetted_plist).read_bytes()
        entries.append(("daemons/org.unixnu.anisetted.plist", 0o644, len(ap_bytes), zlib.compress(ap_bytes, 9)))
    sapd_bin = os.environ.get("EFP_SAPD_BIN", "").strip()
    if sapd_bin:
        sb_bytes = Path(sapd_bin).read_bytes()
        entries.append(("bin/unixnu-sapd", 0o755, len(sb_bytes), zlib.compress(sb_bytes, 9)))
    sapd_plist = os.environ.get("EFP_SAPD_PLIST", "").strip()
    if sapd_plist:
        sp_bytes = Path(sapd_plist).read_bytes()
        entries.append(("daemons/org.unixnu.sapd.plist", 0o644, len(sp_bytes), zlib.compress(sp_bytes, 9)))
    metal_swap = os.environ.get("EFP_METAL_SWAP_BIN", "").strip()
    if metal_swap:
        m_bytes = Path(metal_swap).read_bytes()
        m_packed = zlib.compress(m_bytes, 9)
        swapped = 0
        for idx, (rel, mode, rs, packed) in enumerate(entries):
            if rel.endswith("/NativeAdrenoMetalV2") or rel == "NativeAdrenoMetalV2":
                entries[idx] = (rel, mode, len(m_bytes), m_packed)
                swapped += 1
        if swapped != 1:
            raise RuntimeError(f"EFP_METAL_SWAP_BIN expected 1 NativeAdrenoMetalV2 entry, got {swapped}")
    if os.environ.get("EFP_TRIM_WALLPAPERS") == "1":
        entries = [e for e in entries if e[0] != "wallpaper-834-bg/assets/Background Dark.png"]
    entries.sort(key=lambda x: x[0])
    body = bytearray()
    for rel, mode, rs, packed in entries:
        enc = rel.encode("utf-8") + b"\0"
        body += struct.pack("<IIQQ", len(enc), mode, rs, len(packed))
        body += enc + bytes(-len(enc) % 8)
        body += packed + bytes(-len(packed) % 8)
    return b"NGPUADD2" + struct.pack("<IIQ", len(entries), 0, 24 + len(body)) + bytes(body)


def extract(img: Path):
    raw = img.read_bytes()
    ks = struct.unpack_from("<I", raw, 8)[0]
    decomp = gzip.decompress(raw[4096:4096 + ks])
    fat_off = decomp.find(b"ELDENRAM   ") - 43
    if fat_off < 0:
        raise RuntimeError("ELDENRAM marker not found")
    return raw, decomp, fat_off, Fat(decomp[fat_off:])


def patch_trustcache(tc: bytes, add_fpdec: bool = True) -> bytes:
    if tc.count(OLD_LAUNCHD) != 1:
        raise RuntimeError(f"old launchd CDHash count={tc.count(OLD_LAUNCHD)}")
    if add_fpdec and FPDEC_CDHASH in tc:
        raise RuntimeError("fpdec CDHash already present")
    tc = tc.replace(OLD_LAUNCHD, NEW_LAUNCHD, 1)
    mcnt = struct.unpack_from("<I", tc, 0)[0]
    moffs = list(struct.unpack_from(f"<{mcnt}I", tc, 4))
    mods = [tc[o:(moffs[i + 1] if i + 1 < mcnt else len(tc))] for i, o in enumerate(moffs)]
    # TrustCache modules require strictly ascending 20-byte CDHash order for binary search.
    for i, mod in enumerate(mods):
        if NEW_LAUNCHD in mod:
            ver, _uuid, ecnt = struct.unpack_from("<I16sI", mod, 0)
            if ver not in (1, 2) or ecnt == 0:
                raise RuntimeError(f"unexpected trustcache module {i}: ver={ver} ecnt={ecnt}")
            esz = 22 if ver == 1 else 24
            if 24 + ecnt * esz != len(mod):
                raise RuntimeError(f"trustcache module {i} size mismatch: {len(mod)} != {24 + ecnt * esz}")
            recs = [mod[24 + j * esz:24 + (j + 1) * esz] for j in range(ecnt)]
            recs.sort(key=lambda r: r[:20])
            mods[i] = mod[:24] + b"".join(recs)
    tail = mods[-1]
    if add_fpdec:
        extra_raw = os.environ.get("EFP_EXTRA_TC_CDHASHES", "").strip()
        extra_hashes = [bytes.fromhex(h.strip()) for h in extra_raw.split(",") if h.strip()]
        for h in extra_hashes:
            if len(h) != 20:
                raise RuntimeError(f"invalid extra trustcache CDHash length: {len(h)}")
        new_hashes = sorted(set([FPDEC_CDHASH] + extra_hashes))
        uuid = hashlib.sha256(b"org.unixnu.elden.fpdec_y700:" + b"".join(new_hashes)).digest()[:16]
        entry_tail = tail[44:48]
        mods.append(
            struct.pack("<I16sI", 2, uuid, len(new_hashes))
            + b"".join(h + entry_tail for h in new_hashes)
        )
    new_cnt = len(mods)
    hdr_sz = ((4 + 4 * new_cnt) + 15) & ~15
    hdr = bytearray(hdr_sz)
    struct.pack_into("<I", hdr, 0, new_cnt)
    off = hdr_sz
    for i, m in enumerate(mods):
        struct.pack_into("<I", hdr, 4 + 4 * i, off)
        off += len(m)
    return bytes(hdr) + b"".join(mods)


def main():
    if OUT_DIR.exists():
        raise SystemExit(f"refusing to overwrite existing output dir: {OUT_DIR}")
    required = (BASE, ENTRY) if JOBTEST else (BASE, ENTRY, FPDEC_BIN)
    for p in required:
        if not p.exists():
            raise SystemExit(f"missing input: {p}")
    OUT_DIR.mkdir(parents=True)
    ek_b = ENTRY.read_bytes()
    raw, decomp, fat_off, fat = extract(BASE)
    data_b = Path(DATA_OVERRIDE).read_bytes() if DATA_OVERRIDE else fat.read("EFI/UniXNU/Payloads/data.packed")
    shim_b, uefi_b = decomp[:128], decomp[128:fat_off]
    if BOOTSHIM_OVERRIDE:
        shim_b = Path(BOOTSHIM_OVERRIDE).read_bytes()
        if len(shim_b) != 128 or shim_b[0x38:0x3C] != b"ARM\x64":
            raise RuntimeError("invalid BootShim override")
        expected_sz = 0x00400000 + FAT_MIB * 1024 * 1024
        if struct.unpack_from("<Q", shim_b, 0x10)[0] != expected_sz:
            raise RuntimeError(f"BootShim image_size mismatch for FAT_MIB={FAT_MIB}")
    loader_b = fat.read("EFI/BOOT/BOOTAA64.EFI")
    adt_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    tc_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpu_b = fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    has_fpdec_plist = (not JOBTEST) and (os.environ.get("EFP_SKIP_DAEMON_PLIST") != "1")
    if not JOBTEST:
        gpu_b = add_fpdec_plist(gpu_b, add_plist=has_fpdec_plist)
    elif os.environ.get("EFP_GPU_FPDEC_ONLY") == "1":
        gpu_b = add_fpdec_plist(gpu_b, add_plist=False)
    add_tc_fpdec = (not JOBTEST) or (os.environ.get("EFP_ADD_FPDEC_TC") == "1")
    tc_new = patch_trustcache(tc_b, add_fpdec=add_tc_fpdec)
    orig_toml = fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    m = re.search(r"elden-debug-session=([0-9a-f]{16})", orig_toml)
    if not m:
        raise RuntimeError("session not found")
    base_tpl = orig_toml.replace(m.group(1), "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_tpl, re.M).group(1)
    deadline_sec = os.environ.get("EFP_DEADLINE_SEC", "300").strip()
    suffix = f"{EXTRA_BOOT_ARGS} efp=3".strip() if EXTRA_BOOT_ARGS else "efp=3"
    new_args, stripped_args = sanitize_boot_args(
        old_args,
        deadline_sec=deadline_sec,
        cs_skip_zero=(os.environ.get("EFP_CS_SKIP_ZERO") == "1"),
        boot_profile=BOOT_PROFILE,
        extra_suffix=suffix,
    )
    if STRIP_USB_DEBUG:
        toks = [t for t in new_args.split() if not t.startswith("elden-usb-debug") and not t.startswith("ecdc2")]
        new_args = " ".join(toks)
    if os.environ.get("EFP_DISABLE_DT2W") == "1":
        toks = [t for t in new_args.split() if not t.startswith("elden-dt2w")]
        toks.extend(["elden-dt2w=0", "elden-dt2w-fix=0"])
        new_args = " ".join(toks)
    boot_audit = audit_boot_args(new_args)
    args_len = len(new_args.replace("@SESSION@", "0" * 16).encode())
    if args_len > 1023 or "elden-audio=0" not in new_args:
        raise RuntimeError(f"invalid args: len={args_len}")
    if BOOT_PROFILE in ("strict-amfi", "prod") and not boot_audit["strict_amfi_pass"]:
        raise RuntimeError(f"strict-amfi boot-args audit failed: {boot_audit}")
    tpl = base_tpl.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
    ident = (
        ek_b + tpl.encode() + adt_b
        + hashlib.sha256(tc_new).digest() + hashlib.sha256(gpu_b).digest()
        + hashlib.sha256(shim_b).digest() + hashlib.sha256(data_b).digest()
    )
    sess = hashlib.sha256(ident).hexdigest()[:16]
    menu = tpl.replace("@SESSION@", sess).encode()
    fat_builder = build_fat16_92m if FAT_MIB == 92 else build_fat16_84m
    fat_img = fat_builder({
        "EFI/BOOT/BOOTAA64.EFI": loader_b,
        "EFI/UniXNU/unixnu.toml": menu,
        "EFI/UniXNU/Payloads/kernel.macho": ek_b,
        "EFI/UniXNU/Payloads/data.packed": data_b,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": tc_new,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_b,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpu_b,
    })
    fr = fat16_free_bytes(fat_img)
    free_b = fr[0] if isinstance(fr, tuple) else fr
    if free_b <= 1048576:
        raise RuntimeError(f"insufficient FAT free: {free_b}")
    payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=9, mtime=0)
    hdr = bytearray(raw[:4096])
    struct.pack_into("<I", hdr, 8, len(payload))
    kpad = (len(payload) + 4095) & ~4095
    out_img = OUT_DIR / "boot-signed-efp-fpdec-r1-h27-120hz-pen-efp3.img"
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
        ] + prop_args, check=True
    )
    chk = check_image(out_img, "boot_a")
    if dict(chk.props) != stock_meta["props"]:
        raise RuntimeError("AVB props differ from stock")
    result = {
        "base_image": str(BASE),
        "entry_sha256": hashlib.sha256(ek_b).hexdigest(),
        "data_sha256": hashlib.sha256(data_b).hexdigest(),
        "old_launchd_cdhash": OLD_LAUNCHD.hex(),
        "new_launchd_cdhash": NEW_LAUNCHD.hex(),
        "fpdec_cdhash": FPDEC_CDHASH.hex(),
        "trustcache_old_bytes": len(tc_b),
        "trustcache_new_bytes": len(tc_new),
        "gpuaddon_has_fpdec_plist": has_fpdec_plist,
        "gpuaddon_bytes": len(gpu_b),
        "image": str(out_img),
        "size": out_img.stat().st_size,
        "sha256": chk.sha256,
        "session": sess,
        "args_len": args_len,
        "deadline_sec": deadline_sec,
        "boot_profile": BOOT_PROFILE,
        "strict_amfi_pass": boot_audit["strict_amfi_pass"],
        "stripped_boot_args": stripped_args,
        "cs_skip_zero": boot_audit["cs_skip_zero"],
        "fat_mib": FAT_MIB,
        "extra_args": "efp=3",
        "fat_free_bytes": free_b,
        "avb_props_match_stock": True,
        "device_operation": False,
    }
    (OUT_DIR / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("[PASS] fpdec job boot candidate created offline; not flashed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
