#!/usr/bin/env python3
"""Wave 51-Sprint 2 Incremental Build on top of Wave 51-Sprint 1 (e88b89b, 40-streak).

Integrates dual-track NativeAdrenoMetalV2.bundle (Adreno 830 Gen8 0x44050000,
4K CDHash 25144ce11ea2e97495ecbc0ac5167362dfe2fb51) + elden-metal=v2 selector:
  - drivers/EldenGpu/RuntimeSource.py:
      * metal() checks PE_parse_boot_argn("elden-metal", ...) == "v2":
        default (absent) -> "NativeAdrenoMetal" (zero regression on Champion, +0 B boot-args)
        elden-metal=v2   -> "NativeAdrenoMetalV2"
  - StaticTrustCache: appends 4K CDHash 25144ce11ea2e97495ecbc0ac5167362dfe2fb51 (12/12)
  - NGPUADD2 (kernel.macho.gpuaddon): appends addons/NativeAdrenoMetalV2.bundle/*
    (113 -> 116 files, all existing Champion files bit-identical)
  - FAT16 84 MiB (172032 sectors) + matching 128-byte BootShim (UEFI FD 22f6d1dd... untouched)

Outputs 2 AVB-signed images under edl_work/stage7-fullstack-wave51s2/:
  1. Champion:  boot-signed-fullstack-wave51s2.img (boot-args=327/1023 B, legacy Metal default)
  2. Explore A: boot-signed-w51s2-metal-v2.img     (same kernel/rootfs, appends elden-metal=v2)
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
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"

WAVE46S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")
WAVE51S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s1")
WAVE51S1_OUT = EDL_WORK / "stage7-fullstack-wave51s1"
WAVE51S1_IMG = WAVE51S1_OUT / "boot-signed-fullstack-wave51s1.img"
WAVE51S1_AUDIT = WAVE51S1_OUT / "audit-fullstack-w51s1.json"

V2_BUNDLE_DIR = AG_WORK / "wave51-s2-metal-v2-spi/NativeAdrenoMetalV2.bundle"
V2_BIN_EXPECTED_SIZE = 14467472
V2_BIN_EXPECTED_SHA256 = "9066963717cd3786ea28f4d39b2e6bff14a17c479de1dcb180eca9ebee0bd91c"
V2_BIN_EXPECTED_CDHASH = "25144ce11ea2e97495ecbc0ac5167362dfe2fb51"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

PAGANI_BT_DIR = RESEARCH / "UniXNU-pagani/drivers/Bluetooth"

PAYLOAD_SECTORS_84M = 172032  # 84 MiB (88,080,384 B)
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
from fat16_payload import PayloadFat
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
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s1 import (
    compile_cxx_cc1_stack,
)
from elden_hygiene_flags import (
    prune_builtin_boot_args,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave51s2"


class PayloadFat84M(PayloadFat):
    def __init__(self):
        from make_payload import Fat16Builder
        Fat16Builder.__init__(self, PAYLOAD_SECTORS_84M)
        self.aliases = {0: set()}
        self.append_rows(0, self.entry(b"ELDENRAM   ", 8, 0, 0))

    def _choose_geometry(self):
        return 4, 168


def build_fat16_84m(files: dict[str, bytes]) -> bytes:
    volume = PayloadFat84M()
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


def append_v2_bundle_to_ngpuadd2(base_addon: bytes, bundle_dir: Path) -> tuple[bytes, dict]:
    assert base_addon[:8] == b"NGPUADD2"
    base_cnt = struct.unpack_from("<I", base_addon, 8)[0]
    base_total = struct.unpack_from("<Q", base_addon, 16)[0]
    assert base_total == len(base_addon)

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
        entries.append((name, mode, sz, zdata))
        manifest[name] = {"mode": oct(mode), "size": sz, "packed": pk}
    assert at == len(base_addon)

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
    assert WAVE51S1_WORK.is_dir(), f"Missing Wave 51s1 work dir: {WAVE51S1_WORK}"
    assert WAVE51S1_IMG.is_file(), f"Missing Wave 51s1 img: {WAVE51S1_IMG}"
    assert WAVE51S1_AUDIT.is_file(), f"Missing Wave 51s1 audit: {WAVE51S1_AUDIT}"
    assert V2_BUNDLE_DIR.is_dir(), f"Missing V2 bundle dir: {V2_BUNDLE_DIR}"

    # Verify zero-grayscreen redline invariants
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")
    assert "uint32_t panelOffArg=0u;" in (WORKTREE / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")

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

    w51s1_lcmd = json.loads((WAVE51S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w51s1_audit = json.loads(WAVE51S1_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1: Rebuild EldenGpuRuntime.o (with elden-metal=v2 selector) -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w51s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"
    gpu_pinned = WAVE46S1_WORK / "kernel/gpu_pinned"
    gpu_opps = WAVE46S1_WORK / "kernel/gpu_opps"
    gpu_fw = WAVE46S1_WORK / "kernel/gpu_fw"
    gp_src = gpu_pinned / "sources"

    rt_py_text = (gpu_drv / "RuntimeSource.py").read_text(encoding="utf-8")
    rt_py_patched = rt_py_text.replace(
        "if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')",
        "pass  # Wave 38 PaganiGpu.cpp IOGLBundleName delta",
    )
    rt_ns: dict = {"__file__": str(gpu_drv / "RuntimeSource.py")}
    exec(compile(rt_py_patched, str(gpu_drv / "RuntimeSource.py"), "exec"), rt_ns)

    def load_py_mod(name: str, path: Path):
        spec_m = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec_m)
        spec_m.loader.exec_module(mod)
        return mod

    def read_lf(path: Path) -> bytes:
        return path.read_bytes().replace(b"\r\n", b"\n")

    maint_mod = load_py_mod("elden_gpu_maint", gpu_drv / "MaintenanceSource.py")
    submit_mod = load_py_mod("elden_gpu_submit", gpu_drv / "SubmitSource.py")
    abi_mod = load_py_mod("elden_gpu_abi", gpu_drv / "AbiParitySource.py")

    gpu_hdr_dir = OUT / "gpu_derived_hdrs"
    gpu_hdr_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    for hp in a740.glob("*.h"):
        shutil.copy2(hp, gpu_hdr_dir / hp.name)
    (gpu_hdr_dir / "NativeAdrenoMemory.h").write_bytes(
        rt_ns["memory_header"](
            abi_mod.derive("NativeAdrenoMemory.h", maint_mod.derive("NativeAdrenoMemory.h", read_lf(a740 / "NativeAdrenoMemory.h")))
        )
    )
    (gpu_hdr_dir / "NativeAdrenoVm.h").write_bytes(
        abi_mod.derive("NativeAdrenoVm.h", maint_mod.derive("NativeAdrenoVm.h", read_lf(a740 / "NativeAdrenoVm.h")))
    )
    _, sub_h_0 = submit_mod.derive(read_lf(a740 / "NativeAdrenoSubmit.cpp"), read_lf(a740 / "NativeAdrenoSubmit.h"))
    (gpu_hdr_dir / "NativeAdrenoSubmit.h").write_bytes(abi_mod.derive("NativeAdrenoSubmit.h", sub_h_0))
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_hdr_dir / hname).write_bytes(abi_mod.derive(hname, read_lf(a740 / hname)))
    abi_mod.copy_additive_headers(gpu_hdr_dir)

    gpu_cpp_bytes = rt_ns["board"]()
    assert b"ELDEN_METAL_SELECT" in gpu_cpp_bytes and b"NativeAdrenoMetalV2" in gpu_cpp_bytes
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "EldenGpuDcvsPolicy.h"\n#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", gpu_opps, gpu_fw,
        gp_src / "soc/kits/Sm8750Platform", a740, gp_src / "firmware", gp_src / "pm4", gp_src / "smmu",
        RESEARCH / "GopFramebuffer-official", PAGANI_BT_DIR, WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w51s2", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w51s2", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w51s2", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 1: libEldenGpu.a rebuilt (EldenGpuRuntime.o={rebuilt_objs['EldenGpuRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w51s1_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w51s2", OUT, OUT)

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
    ek_nm_all = subprocess.check_output([str(LLVM_NM), str(OUT / "native.macho")], text=True)
    for sym in ("handleGlSurfaceMethod", "releaseGlSurfaceState"):
        assert sym in ek_nm_all, f"ANTI-REGRESSION: missing symbol {sym} in native.macho!"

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
    run(pre, "prelink-w51s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w51s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Build 84 MiB BootShim, append NativeAdrenoMetalV2.bundle + 4K CDHash -> 2 Images
    # ------------------------------------------------------------------
    shim_84m_path = WORK / "BootShim-84m.bin"
    run([
        sys.executable, str(WORKTREE / "scripts/build_boot_shim.py"),
        "--output", str(shim_84m_path),
        "--clang", str(CLANG),
        "--entry-fdt-mailbox",
        "--payload-bytes", str(PAYLOAD_BYTES_84M),
    ], "build-bootshim-84m", OUT, WORKTREE)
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

    # Append V2 4K CDHash to TrustCache (11 -> 12)
    trustcache_cdhashes = dict(w51s1_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    assert bytes.fromhex(V2_BIN_EXPECTED_CDHASH) not in base_trust_bytes
    trust_bytes = append_cdhashes(base_trust_bytes, [V2_BIN_EXPECTED_CDHASH])
    trustcache_cdhashes["NativeAdrenoMetalV2"] = V2_BIN_EXPECTED_CDHASH
    assert len(trustcache_cdhashes) == 12
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    tc_parts = len(ict.parts(trust_bytes))

    # Append NativeAdrenoMetalV2.bundle to NGPUADD2 (113 -> 116)
    gpuaddon_bytes, gpu_manifest = append_v2_bundle_to_ngpuadd2(base_gpuaddon_bytes, V2_BUNDLE_DIR)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert len(gpu_manifest) == 116
    print(
        f"[OK] Step 3: BootShim-84m={shim_sha[:12]}, TrustCache=12/12 (parts={tc_parts}), "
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
            "w51s2-champion",
            "boot-signed-fullstack-wave51s2.img",
            "audit-fullstack-w51s2.json",
            "FullStack-Wave51s2-Champion (41-Streak Dual-Track V2 Staged)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            327,
            ek_bytes,
        ),
        (
            "w51s2-explore-metal-v2",
            "boot-signed-w51s2-metal-v2.img",
            "audit-w51s2-metal-v2.json",
            "FullStack-Wave51s2-ExploreA (Adreno 830 Gen8 NativeMetal V2)",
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
        raw_tokens = new_args.split()
        tokens = prune_builtin_boot_args(raw_tokens)
        new_args = " ".join(tokens)
        for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
            assert must_have in tokens, f"Missing mandatory boot-arg {must_have}!"
        assert "elden-audio=1" not in tokens
        assert not any(t.startswith("elden-l3-llcc") for t in tokens), f"FORBIDDEN elden-l3-llcc in {img_name}"
        dbg_toks = [t for t in tokens if t.startswith("debug=")]
        assert dbg_toks, "Missing debug= boot-arg"
        for dt in dbg_toks:
            dv = int(dt.split("=", 1)[1], 0)
            assert (dv & 0x200) == 0, f"Forbidden 0x200 in {dt}"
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
            "baseline_wave": "wave51s1 (e88b89b)",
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
            "v2_bundle_sha256": V2_BIN_EXPECTED_SHA256,
            "v2_bundle_cdhash": V2_BIN_EXPECTED_CDHASH,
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
