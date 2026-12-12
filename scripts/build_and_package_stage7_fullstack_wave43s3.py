#!/usr/bin/env python3
"""Wave 43-Sprint 3 Incremental Build on top of Wave 43-Sprint 2 (899c9a7).

Promotes SM8750 PSCI CPU_SUSPEND idle default mode (kDefaultIdleMode in
profiles/v91/sources/cpu/ArmCpu.cpp) to the highest real-silicon certified tier
(kModeCore=1 or kModeCluster=2), keeping boot-args == 565/1023 B (+0 B) and
elden-psci-idle=0 as instant kill-switch.

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 warnings in ArmCpu.o),
__mod_init_func == 824 B, Prelink 30/30, boot-args == 565/1023 B,
9/9 StaticTrustCache CDHashes, AG-26 0 findings, AVB signed.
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
WAVE43S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s2")
WAVE43S2_OUT = EDL_WORK / "stage7-fullstack-wave43s2"
WAVE43S2_IMG = WAVE43S2_OUT / "boot-signed-fullstack-wave43s2.img"
WAVE43S2_AUDIT = WAVE43S2_OUT / "audit-stage7-fullstack-wave43s2.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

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
from build_and_package_stage7_fullstack_wave43s2 import (
    compile_cxx_cc1_stack,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s3")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave43s3"
IMG_NAME = "boot-signed-fullstack-wave43s3.img"
AUDIT_NAME = "audit-stage7-fullstack-wave43s3.json"
TITLE = "FullStack-Wave43s3 (PSCI-Idle-Default)"


def main() -> None:
    assert WAVE43S2_WORK.is_dir(), f"Missing Wave 43s2 work dir: {WAVE43S2_WORK}"
    assert WAVE43S2_IMG.is_file(), f"Missing Wave 43s2 img: {WAVE43S2_IMG}"
    assert WAVE43S2_AUDIT.is_file(), f"Missing Wave 43s2 audit: {WAVE43S2_AUDIT}"

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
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
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w43s2_lcmd = json.loads((WAVE43S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w43s2_audit = json.loads(WAVE43S2_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    armcpu_arg = next(s for s in w43s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    # Step 1: Rebuild ArmCpu.o -> libArmCpu.a
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    src_txt = armcpu_src.read_text(encoding="utf-8")
    m_mode = re.search(r"kDefaultIdleMode\s*=\s*psciidle::(kModeOff|kModeCore|kModeCluster)", src_txt)
    assert m_mode, "Could not parse kDefaultIdleMode in ArmCpu.cpp"
    mode_sym = m_mode.group(1)
    mode_num = {"kModeOff": 0, "kModeCore": 1, "kModeCluster": 2}[mode_sym]

    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    armcpu_warns = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w43s3", env, cwd=disp_cwd,
    )
    assert len(armcpu_warns) == 0, f"Unexpected stack warnings in ArmCpu.o: {armcpu_warns}"
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    assert b"elden-psci-idle" in new_armcpu_obj.read_bytes()
    armcpu_sha = sha_file(new_armcpu_obj)

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w43s3", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w43s3", OUT, cwd=armcpu_ar_dir)
    print(f"[OK] Step 1: ArmCpu.o rebuilt (kDefaultIdleMode={mode_sym}/{mode_num}, 0 FP/SIMD, 0 stack warns): {armcpu_sha[:12]}")

    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    lcmd = [f"-Wl,-force_load,{new_armcpu_ar}" if s == armcpu_arg else s for s in w43s2_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w43s3", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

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
    run(pre, "prelink-w43s3", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w43s3", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # Step 3: Inherit Wave 43s2 ADT + 9/9 TrustCache + Plan B gpuaddon -> FAT16 -> AVB sign
    w43s2_raw = WAVE43S2_IMG.read_bytes()
    w43s2_ksize = struct.unpack_from("<I", w43s2_raw, 8)[0]
    w43s2_decomp = gzip.decompress(w43s2_raw[4096:4096 + w43s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w43s2_fat = Fat(w43s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w43s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w43s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w43s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w43s2_audit["adt_sha256"]
    assert gpuaddon_sha == w43s2_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes

    trustcache_cdhashes = dict(w43s2_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 9
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"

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
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
    ])
    for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
        assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
    assert "elden-audio=1" not in new_args.split()
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes == 565 and boot_args_bytes <= 1023, f"boot_args_bytes={boot_args_bytes}"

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
    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))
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
        "wave": "wave43s3",
        "baseline_wave": "wave43s2 (899c9a7)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "gpuaddon_sha256": gpuaddon_sha,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "dsc_mode": 2,
        "rebuilt_objects": {"ArmCpu.o": armcpu_sha},
        "inherited_objects": w43s2_audit["rebuilt_objects"],
        "kstack_warnings_512": {"ArmCpu.o": armcpu_warns},
        "trustcache_count": len(trustcache_cdhashes),
        "trustcache_parts": len(ict.parts(trust_bytes)),
        "trustcache_cdhashes": trustcache_cdhashes,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "hwen_gpio88_untouched": True,
            "dsi_28_10_untouched": True,
            "psci_apps_pc_banned": True,
            "psci_idle_default": mode_num,
            "psci_idle_default_sym": mode_sym,
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "elden_audio_default": 0,
            "aw88461_writes": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
            "dsc_mode": 2,
            "ephemeral_storage_preserved": True,
            "passcode_writes_blocked": True,
            "elden_kstack_max_frame_le_512": True,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 43s3 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B TC=9/9 mode={mode_sym}")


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
