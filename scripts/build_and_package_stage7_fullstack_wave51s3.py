#!/usr/bin/env python3
"""Wave 51-Sprint 3 Incremental Build on top of Wave 51-Sprint 2 (c107813, 41-streak).

Fixes the Wave 51-S2 Explore A (elden-metal=v2) dlopen/MTLCreateSystemDefaultDevice blocker:
  1. NativeAdrenoMetalV2.bundle rebuilt as true arm64 (CPU_SUBTYPE_ARM64_ALL=0x0, matching
     dyld_shared_cache_arm64 and legacy NativeAdrenoMetal.bundle; W51-S2 was arm64e 0x80000002),
     sandbox-unsafe sysctlbyname("kern.bootargs") gate removed from nm_check_publish_marker(),
     direct IOKit link removed (8 clean iPadOS 17.7 system libs), MinimumOSVersion=17.0,
     4K CDHash = 7ca78c566cb8a5573e5f682cd96ba97ee2412313.
  2. Lightweight zero-regression diagnostic probe in adrenoprobed (active ONLY when
     elden-metal=v2 is set; 0 extra work on Champion default boot) logging dlopen/dlerror,
     NSBundle principalClass, and MTLCopyAllDevices() + device name via ELDEN_GPU_PROBE,
     4K CDHash = 7499e9a24342ec6dfb32c16acf6edd4e87c96018 (registered in kern_exec.o
     elden_gpu_owner_launch expected_new + StaticTrustCache 13/13).

Outputs 2 same-kernel AVB-signed images under edl_work/stage7-fullstack-wave51s3/:
  1. Champion:  boot-signed-fullstack-wave51s3.img (boot-args=327/1023 B (+0 B), legacy default)
  2. Explore A: boot-signed-w51s3-metal-v2.img     (boot-args=342/1023 B, appends elden-metal=v2)
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import os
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")

WAVE51S1_IMG = EDL_WORK / "stage7-fullstack-wave51s1/boot-signed-fullstack-wave51s1.img"
WAVE51S1_AUDIT = EDL_WORK / "stage7-fullstack-wave51s1/audit-fullstack-w51s1.json"
WAVE51S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
WAVE48S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave48s2")

V2_BUNDLE_DIR = AG_WORK / "wave51-s2-metal-v2-spi/NativeAdrenoMetalV2.bundle"
V2_BIN_EXPECTED_SIZE = 14656240
V2_BIN_EXPECTED_SHA256 = "9ac6a7a10738060ce6fd5315f9935875dabcfa6b8426ab6748151063850395cd"
V2_BIN_EXPECTED_CDHASH = "7ca78c566cb8a5573e5f682cd96ba97ee2412313"

PROBE_BIN_PATH = EDL_WORK / "stage7-fullstack-wave51s3/adrenoprobed_v2probe"
PROBE_EXPECTED_SIZE = 124624
PROBE_EXPECTED_SHA256 = "27167acd89048d454317a20e4b22166f35cef57d3f1bb706e689f83952903ddd"
PROBE_EXPECTED_CDHASH = "7499e9a24342ec6dfb32c16acf6edd4e87c96018"
WAVE28O_ADRENOPROBED_CDHASH = "b7a4d27cd88ff3b63f180a7c204f9f85ee16cc29"
WAVE27_ADRENOPROBED_CDHASH = "20b6ecc79b11401c77d3f7cf7c8362f9d5e7b42e"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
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
    append_cdhashes,
    check_zero_fp_simd_diff,
    pad8,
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
from build_and_package_stage7_fullstack_wave43s1 import (
    compile_xnu_job_with_stack_warn,
    UPSTREAM_ALLOWED_STACK_FUNCS,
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s3")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave51s3"


def hex_to_c_array(h: str) -> str:
    return ",".join("0x" + h[i:i + 2] for i in range(0, 40, 2))


def build_ngpuadd2_w51s3(base_addon: bytes, bundle_dir: Path, probe_bin: Path) -> tuple[bytes, dict]:
    assert base_addon[:8] == b"NGPUADD2"
    base_cnt = struct.unpack_from("<I", base_addon, 8)[0]
    base_total = struct.unpack_from("<Q", base_addon, 16)[0]
    assert base_total == len(base_addon)

    probe_raw = probe_bin.read_bytes()
    assert len(probe_raw) == PROBE_EXPECTED_SIZE
    assert sha_bytes(probe_raw) == PROBE_EXPECTED_SHA256
    probe_zdata = zlib.compress(probe_raw, 9)

    entries: list[tuple[str, int, int, bytes]] = []
    manifest: dict[str, dict] = {}
    replaced_probe = False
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
            replaced_probe = True
        else:
            entries.append((name, mode, sz, zdata))
            manifest[name] = {"mode": oct(mode), "size": sz, "packed": pk}
    assert at == len(base_addon)
    assert replaced_probe, "bin/adrenoprobed not found in base NGPUADD2!"

    v2_files = [
        ("addons/NativeAdrenoMetalV2.bundle/Info.plist", 0o644, bundle_dir / "Info.plist"),
        ("addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2", 0o755, bundle_dir / "NativeAdrenoMetalV2"),
        ("addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources", 0o644, bundle_dir / "_CodeSignature/CodeResources"),
    ]
    for rel, mode, fpath in v2_files:
        assert fpath.is_file(), f"Missing V2 bundle file: {fpath}"
        raw = fpath.read_bytes()
        if rel.endswith("/NativeAdrenoMetalV2"):
            assert len(raw) == V2_BIN_EXPECTED_SIZE, f"V2 size mismatch: {len(raw)}"
            assert sha_bytes(raw) == V2_BIN_EXPECTED_SHA256, f"V2 sha256 mismatch: {sha_bytes(raw)}"
            # Verify arm64 (CPU_SUBTYPE_ARM64_ALL = 0x0)
            magic, cputype, cpusubtype = struct.unpack_from("<III", raw, 0)
            assert magic == 0xfeedfacf and cputype == 0x100000c and cpusubtype == 0x0, (
                f"V2 binary must be arm64 sub=0x0, got sub=0x{cpusubtype:x}"
            )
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
    blob = b"NGPUADD2" + struct.pack("<IIQ", len(entries), 0, total) + bytes(body)
    return blob, manifest


def main() -> None:
    assert WAVE51S2_WORK.is_dir(), f"Missing Wave 51s2 work dir: {WAVE51S2_WORK}"
    assert WAVE48S2_WORK.is_dir(), f"Missing Wave 48s2 work dir: {WAVE48S2_WORK}"
    assert WAVE51S1_IMG.is_file(), f"Missing Wave 51s1 img: {WAVE51S1_IMG}"
    assert WAVE51S1_AUDIT.is_file(), f"Missing Wave 51s1 audit: {WAVE51S1_AUDIT}"
    assert V2_BUNDLE_DIR.is_dir(), f"Missing V2 bundle dir: {V2_BUNDLE_DIR}"
    assert PROBE_BIN_PATH.is_file(), f"Missing adrenoprobed_v2probe: {PROBE_BIN_PATH}"

    # Verify zero-grayscreen redline invariants
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")
    assert "uint32_t panelOffArg=0u;" in (WORKTREE / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")

    # Verify Phase15LaunchSource.py matches our new adrenoprobed CDHash
    spec_p15 = importlib.util.spec_from_file_location("p15_mod", str(WORKTREE / "drivers/EldenGpu/Phase15LaunchSource.py"))
    p15_mod = importlib.util.module_from_spec(spec_p15)
    spec_p15.loader.exec_module(p15_mod)
    assert p15_mod.ADRENOPROBED_CDHASH == PROBE_EXPECTED_CDHASH
    assert p15_mod.ADRENOPROBED_COMPAT_CDHASHES[1] == WAVE28O_ADRENOPROBED_CDHASH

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

    # Step 0a: AG-26 guardrails scan
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']}"
    print(f"[OK] Step 0a: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w51s2_lcmd = json.loads((WAVE51S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w51s1_audit = json.loads(WAVE51S1_AUDIT.read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}

    # ------------------------------------------------------------------
    # Step 1: Rebuild kern_exec.o ONLY (update elden_gpu_owner_launch expected_new/old CDHashes)
    # ------------------------------------------------------------------
    fl_idx = w51s2_lcmd.index("-filelist")
    old_fl_path = Path(w51s2_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()
    old_ke_matches = [Path(l) for l in fl_lines if l.endswith("/kern_exec.o")]
    assert len(old_ke_matches) == 1
    old_ke_obj = old_ke_matches[0]
    new_ke_obj = OUT / "kern_exec.o"

    base_ov_path = WAVE48S2_WORK / "kernel/kern_exec.overlay.json"
    assert base_ov_path.is_file(), f"Missing {base_ov_path}"
    ov = json.loads(base_ov_path.read_text(encoding="utf-8"))
    inc_paths = set()
    def collect_inc(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenIconCpuCommon.inc":
                inc_paths.add(Path(n["external-contents"]))
            if "contents" in n:
                collect_inc(n["contents"])
    collect_inc(ov["roots"])
    assert len(inc_paths) == 1, f"Expected single EldenIconCpuCommon.inc, got {inc_paths}"
    orig_inc = next(iter(inc_paths))
    inc_text = orig_inc.read_text(encoding="utf-8")
    old_new_line = f"static const unsigned char expected_new[20]={{{hex_to_c_array(WAVE28O_ADRENOPROBED_CDHASH)}}};"
    old_old_line = f"static const unsigned char expected_old[20]={{{hex_to_c_array(WAVE27_ADRENOPROBED_CDHASH)}}};"
    new_new_line = f"static const unsigned char expected_new[20]={{{hex_to_c_array(PROBE_EXPECTED_CDHASH)}}};"
    new_old_line = f"static const unsigned char expected_old[20]={{{hex_to_c_array(WAVE28O_ADRENOPROBED_CDHASH)}}};"
    assert old_new_line in inc_text, "expected_new (Wave 28o) not found in EldenIconCpuCommon.inc"
    assert old_old_line in inc_text, "expected_old (Wave 27) not found in EldenIconCpuCommon.inc"
    new_inc_file = OUT / "EldenIconCpuCommon.inc"
    new_inc_file.write_text(
        inc_text.replace(old_new_line, new_new_line, 1).replace(old_old_line, new_old_line, 1),
        encoding="utf-8",
    )

    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    xres = json.loads((CLEAN_BT_BASE / "xnu/build/results.json").read_text(encoding="utf-8"))
    p05_overlay = Path("/root/elden-r86-work/stage7-fullstack-wave42s3/p05_overlay")
    aid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    ke_bsd_dir = Path("/root/elden-r86-work/stage7-fullstack-wave43s1/kernel/xnu_kern_exec")
    ke_warns = compile_xnu_job_with_stack_warn(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w51s3", env,
        replacements_by_basename={"EldenIconCpuCommon.inc": str(new_inc_file)},
        replacements_by_suffix={},
        extra_includes=[
            ke_bsd_dir,
            aid_dir,
            p05_overlay / "bsd",
            WORKTREE / "patches/xnu",
            Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source"),
        ],
        base_overlay_path=base_ov_path,
        cwd=ke_cwd if ke_cwd.exists() else OUT,
        warn_stack_size=512,
    )
    assert all(any(fn in w for fn in UPSTREAM_ALLOWED_STACK_FUNCS) for w in ke_warns), f"Unexpected stack warns in kern_exec.o: {ke_warns}"
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    ke_raw = new_ke_obj.read_bytes()
    assert bytes.fromhex(PROBE_EXPECTED_CDHASH) in ke_raw, "New W51-S3 adrenoprobed CDHash missing in kern_exec.o"
    assert bytes.fromhex(WAVE28O_ADRENOPROBED_CDHASH) in ke_raw, "Compat Wave 28o adrenoprobed CDHash missing in kern_exec.o"
    rebuilt_objs["kern_exec.o"] = sha_file(new_ke_obj)
    kstack_warns["kern_exec.o"] = ke_warns

    new_fl_lines = [str(new_ke_obj) if l == str(old_ke_obj) else l for l in fl_lines]
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    w51s2_lcmd[fl_idx + 1] = str(new_fl_path)
    print(f"[OK] Step 1: kern_exec.o rebuilt (owner_launch CDHash updated): {rebuilt_objs['kern_exec.o'][:12]}, 0 FP/SIMD, {len(ke_warns)} upstream-only stack warns")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = list(w51s2_lcmd)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w51s3", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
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
    run(pre, "prelink-w51s3", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w51s3", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse 84 MiB BootShim, build StaticTrustCache 13/13 & NGPUADD2 116 -> 2 Images
    # ------------------------------------------------------------------
    shim_84m_path = WAVE51S2_WORK / "BootShim-84m.bin"
    assert shim_84m_path.is_file(), f"Missing {shim_84m_path}"
    shim = shim_84m_path.read_bytes()
    assert len(shim) == 128 and shim[0x38:0x3C] == b"ARM\x64"
    assert struct.unpack_from("<Q", shim, 0x10)[0] == 0x00400000 + PAYLOAD_BYTES_84M
    shim_sha = sha_bytes(shim)

    w51s1_raw = WAVE51S1_IMG.read_bytes()
    w51s1_ksize = struct.unpack_from("<I", w51s1_raw, 8)[0]
    w51s1_decomp = gzip.decompress(w51s1_raw[4096:4096 + w51s1_ksize])
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w51s1_fat_off = w51s1_decomp.find(b"ELDENRAM   ") - 43
    w51s1_fat = Fat(w51s1_decomp[w51s1_fat_off:])
    adt_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w51s1_audit["adt_sha256"]

    # Append arm64 V2 CDHash + W51-S3 adrenoprobed CDHash to TrustCache (11 -> 13)
    trustcache_cdhashes = dict(w51s1_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    trust_bytes = append_cdhashes(base_trust_bytes, [V2_BIN_EXPECTED_CDHASH, PROBE_EXPECTED_CDHASH])
    trustcache_cdhashes["NativeAdrenoMetalV2_arm64"] = V2_BIN_EXPECTED_CDHASH
    trustcache_cdhashes["adrenoprobed_w51s3"] = PROBE_EXPECTED_CDHASH
    assert len(trustcache_cdhashes) == 13
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    tc_parts = len(ict.parts(trust_bytes))

    gpuaddon_bytes, gpu_manifest = build_ngpuadd2_w51s3(base_gpuaddon_bytes, V2_BUNDLE_DIR, PROBE_BIN_PATH)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert len(gpu_manifest) == 116
    print(
        f"[OK] Step 3: BootShim-84m={shim_sha[:12]}, TrustCache=13/13 (parts={tc_parts}), "
        f"NGPUADD2={len(gpuaddon_bytes)} B ({len(gpu_manifest)} files)"
    )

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

    variants = [
        (
            "w51s3-champion",
            "boot-signed-fullstack-wave51s3.img",
            "audit-fullstack-w51s3.json",
            "FullStack-Wave51s3-Champion (42-Streak Dual-Track arm64 V2)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            327,
            ek_bytes,
        ),
        (
            "w51s3-explore-metal-v2",
            "boot-signed-w51s3-metal-v2.img",
            "audit-w51s3-metal-v2.json",
            "FullStack-Wave51s3-ExploreA (arm64 Gen8 NativeMetal V2 + Probe)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-metal=v2"],
            342,
            ek_bytes,
        ),
    ]

    for wave_tag, img_name, audit_name, title, extra_tokens, expected_ba_len, variant_ek_bytes in variants:
        new_args = " ".join(kept + [
            "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
            "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
            "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
            "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
            *extra_tokens,
        ])
        tokens = prune_builtin_boot_args(new_args.split())
        new_args = " ".join(tokens)
        for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
            assert must_have in tokens, f"Missing mandatory boot-arg {must_have}!"
        assert "elden-audio=1" not in tokens
        assert not any(t.startswith("elden-l3-llcc") for t in tokens)
        dbg_toks = [t for t in tokens if t.startswith("debug=")]
        assert dbg_toks and all((int(dt.split("=", 1)[1], 0) & 0x200) == 0 for dt in dbg_toks)
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len and boot_args_bytes <= 1023, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"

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
            "EFI/UniXNU/Payloads/kernel.macho": variant_ek_bytes,
            "EFI/UniXNU/Payloads/data.packed": data_bytes,
            "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
            "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
            "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
        })
        free_bytes, free_clusters = fat16_free_bytes(fat_img)
        assert free_bytes >= int(1.5 * 1024 * 1024), f"FAT16 free {free_bytes} B < 1.5 MiB!"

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
            "baseline_wave": "wave51s2 (c107813)",
            "title": title,
            "session": session,
            "image": str(win_img),
            "image_sha256": out_sha,
            "bootshim_sha256": shim_sha,
            "payload_fat_bytes": PAYLOAD_BYTES_84M,
            "adt_sha256": adt_sha,
            "gpuaddon_sha256": gpuaddon_sha,
            "gpuaddon_bytes": len(gpuaddon_bytes),
            "gpuaddon_file_count": len(gpu_manifest),
            "v2_bundle_arch": "arm64 (CPU_SUBTYPE_ARM64_ALL=0x0)",
            "v2_bundle_size": V2_BIN_EXPECTED_SIZE,
            "v2_bundle_sha256": V2_BIN_EXPECTED_SHA256,
            "v2_bundle_cdhash": V2_BIN_EXPECTED_CDHASH,
            "adrenoprobed_size": PROBE_EXPECTED_SIZE,
            "adrenoprobed_sha256": PROBE_EXPECTED_SHA256,
            "adrenoprobed_cdhash": PROBE_EXPECTED_CDHASH,
            "fat16_free_bytes": free_bytes,
            "fat16_free_clusters": free_clusters,
            "boot_args_bytes": boot_args_bytes,
            "extra_boot_args": extra_tokens,
            "debug_tokens": dbg_toks,
            "native_macho_sha256": native_sha,
            "kernel_macho_bytes": len(ek_bytes),
            "kernel_macho_sha256": ek_sha,
            "kernel_segments": ek_segs,
            "mod_init_func_bytes": new_mod_init,
            "prelink_original_executables": prelink_ok,
            "rebuilt_objects": rebuilt_objs,
            "kstack_warnings_512": kstack_warns,
            "trustcache_count": len(trustcache_cdhashes),
            "trustcache_parts": tc_parts,
            "trustcache_cdhashes": trustcache_cdhashes,
            "ag26_guardrails": ag26_data,
            "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
            "hardware_tested": False,
        }
        (OUT_WIN / audit_name).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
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
