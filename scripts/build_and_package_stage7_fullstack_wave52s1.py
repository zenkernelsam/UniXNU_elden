#!/usr/bin/env python3
"""Wave 52-Sprint 1 Incremental Build on top of Wave 51-Sprint 5 (a1ffd9f, 44-streak).

Integrates Iris VPU 3.5 (vpu35_4v.mbn) kernel gate (elden-video=0 default, +0 B boot-args):
  - Rebuilds EldenRtc/Native.o -> libEldenRtc.a with -I drivers/EldenVideo
    (includes EldenVideoGate.c, parses elden-video, logs ELDEN_VIDEO_IRIS35_GATE,
    0 MMIO writes when elden-video=0, 0 FP/SIMD, +0 B __mod_init_func, stack <= 512 B).
  - Relinks native.macho -> Prelink 30/30 -> Entry -> BootShim-84m -> TrustCache 13/13
    -> NGPUADD2 116 -> AVB-signed boot-signed-fullstack-wave52s1.img (327/1023 B boot-args).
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
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")

WAVE51S5_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s5")
WAVE51S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
WAVE51S5_IMG = EDL_WORK / "stage7-fullstack-wave51s5/boot-signed-fullstack-wave51s5.img"
WAVE51S5_AUDIT = EDL_WORK / "stage7-fullstack-wave51s5/audit-fullstack-w51s5.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

PAYLOAD_SECTORS_84M = 172032
PAYLOAD_BYTES_84M = PAYLOAD_SECTORS_84M * 512

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import icon_cpu_trust as ict
from link_v91_kernel import verify_original_executables
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6,
    STAGE6_FILES,
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    inspect_macho_segments,
    mod_init_size,
)
from build_and_package_stage7_fullstack_wave42s3 import (
    BASE_NATIVE,
    compile_cxx_cc1,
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave52s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave52s1"


def main() -> None:
    assert WAVE51S5_WORK.is_dir(), f"Missing {WAVE51S5_WORK}"
    assert WAVE51S2_WORK.is_dir(), f"Missing {WAVE51S2_WORK}"
    assert WAVE51S5_IMG.is_file(), f"Missing {WAVE51S5_IMG}"
    assert WAVE51S5_AUDIT.is_file(), f"Missing {WAVE51S5_AUDIT}"
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")
    assert "uint32_t panelOffArg=0u;" in (WORKTREE / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")
    assert (WORKTREE / "drivers/EldenVideo/EldenVideoGate.c").is_file()

    WORK.mkdir(parents=True, exist_ok=True)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    if OUT.exists():
        shutil.rmtree(OUT)
    if ENTRY.exists():
        shutil.rmtree(ENTRY)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)

    # Step 0: AG-26 guardrails scan
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']}"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} files, 0 findings)")

    w51s5_lcmd = json.loads((WAVE51S5_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w51s5_audit = json.loads(WAVE51S5_AUDIT.read_text(encoding="utf-8"))

    # Step 1: Rebuild EldenRtc/Native.o -> libEldenRtc.a with -I drivers/EldenVideo
    rtc_arg = next(s for s in w51s5_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_rtc_ar)], "rtc-extract-w52s1", OUT, cwd=rtc_ar_dir)
    old_rtc_obj = OUT / "EldenRtcNative.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_rtc_obj)

    rtc_incs = [
        WORKTREE / "drivers/EldenRtc",
        WORKTREE / "drivers/EldenVideo",
        WORKTREE / "drivers/EldenVideo/include",
        WORKTREE / "drivers/EldenVideo/common",
        WORKTREE / "drivers/EldenMic",
        WORKTREE / "drivers/EldenNvt36536",
        WORKTREE / "drivers/EldenPen",
        WORKTREE / "drivers/EldenStorage",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "drivers/EldenHaptics",
        WORKTREE / "drivers/EldenAudio",
        WORKTREE / "drivers/EldenSmmu",
        WORKTREE / "drivers/EldenAppleIdCompat",
    ]
    new_rtc_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        WORKTREE / "drivers/EldenRtc/Native.cpp", new_rtc_obj,
        rtc_incs, OUT, "rtc-native-w52s1",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_rtc_obj, "EldenRtc/Native.o")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_sha = sha_file(new_rtc_obj)
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_rtc_ar), *rtc_members], "rtc-ar-w52s1", OUT, cwd=rtc_ar_dir)
    print(f"[OK] Step 1: libEldenRtc.a rebuilt (Native.o={rtc_sha[:12]}, 0 FP/SIMD, +0 B __mod_init_func)")

    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    lcmd = [f"-Wl,-force_load,{new_rtc_ar}" if s == rtc_arg else s for s in w51s5_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w52s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_video_gate_armed",
        "_elden_touch_route_attach",
        "_elden_smmu_bt_dma_diag",
        "_elden_gpu_rotate_present_submit_to_desc",
        "_elden_dpu_panel_scanout_stopped",
        "_elden_dpu_dark_vfp_active_hz",
        "_elden_gpu_idle_votes_wake",
        "_elden_wifi_station_set_phy",
        "_native_ufs_store_write_cached",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION: missing symbol {sym} in native.macho!"

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text(encoding="utf-8"))["prelink"]
    pre = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(OUT / "native.macho"),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(OUT / "kernel.macho"),
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w52s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w52s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # Step 3: Reuse BootShim-84m, ADT, TrustCache 13/13, NGPUADD2 116 from certified Wave 51-S5
    shim_84m_path = WAVE51S2_WORK / "BootShim-84m.bin"
    shim = shim_84m_path.read_bytes()
    shim_sha = sha_bytes(shim)
    w51s5_raw = WAVE51S5_IMG.read_bytes()
    w51s5_ksize = struct.unpack_from("<I", w51s5_raw, 8)[0]
    w51s5_decomp = gzip.decompress(w51s5_raw[4096:4096 + w51s5_ksize])
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w51s5_fat_off = w51s5_decomp.find(b"ELDENRAM   ") - 43
    w51s5_fat = Fat(w51s5_decomp[w51s5_fat_off:])
    adt_bytes = w51s5_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w51s5_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w51s5_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    tc_parts = len(ict.parts(trust_bytes))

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

    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
        "elden-dt2w=1", "elden-touch-fast=1",
    ])
    tokens = prune_builtin_boot_args(new_args.split())
    new_args = " ".join(tokens)
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes == 327, f"boot_args_bytes={boot_args_bytes} != 327 (+0 B gate!)"

    title = "FullStack-Wave52s1-Champion (45-Streak Iris VPU 3.5 Gate)"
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
    free_bytes, free_clusters = fat16_free_bytes(fat_img)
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
    img_name = "boot-signed-fullstack-wave52s1.img"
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
        "wave": "w52s1-champion",
        "baseline_wave": "wave51s5 (a1ffd9f)",
        "title": title,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "fat16_free_bytes": free_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "rebuilt_objects": {"EldenRtc/Native.o": rtc_sha},
        "trustcache_parts": tc_parts,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / "audit-fullstack-w52s1.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {img_name}: SESSION={session} SHA256={out_sha[:16]}... boot_args={boot_args_bytes}/1023B FAT16_free={free_bytes/(1024*1024):.2f}MiB")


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
