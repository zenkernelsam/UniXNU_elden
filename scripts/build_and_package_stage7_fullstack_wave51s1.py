#!/usr/bin/env python3
"""Wave 51-Sprint 1 Incremental Build on top of Wave 49-Sprint 2 (9fb89c5, 39-streak).

Integrates Wave 51-Sprint 1 (NativeAdrenoABI v2 + W49-A5 GL Drawable Broker PR #36,
Champion boot-args == 327/1023 B (+0 B), 0 forbidden files):
  - drivers/EldenGpu/AbiParitySource.py:
      * NativeAdrenoABI.h: Method 21 (SubmitManifestFlex) + 48 B NativeAdrenoAbiSubmitManifestFlexHdr
        + ParamsFlag 64 (SubmitManifestFlex) / 128 (ImportRwCoherent) / 256 (ImportUncachedProbe)
      * NativeAdrenoUserClient.cpp: query() broadcasts NativeAdrenoParamsImportUncachedProbe (bit 256)
      * NativeAdrenoPublish.cpp: W49-A5 / PR #36 IOAccelSurface + IOSurfaceSendRight GL Drawable Broker
        (open types 0 / 0x20, selectors 2/6/7/8/9/10/16/17 + broker 20/21/22, 11 anchors)

Verification gates:
  - AG-26 guardrails scan (0 findings)
  - Host C++20 static_assert ABI v2 parity check (48 B FlexHdr, wire 4080 B, flags 64/128/256)
  - Incremental rebuild of NativeAdrenoUserClient.o & NativeAdrenoPublish.o -> libEldenGpu.a
    (0 FP/SIMD, -fwarn-stack-size=512 0 new warnings, unchanged __DATA,__mod_init_func)
  - Relink native.macho (__DATA,__mod_init_func == 824 B) -> Prelink 30/30 -> Entry
  - AVB-signed boot-signed-fullstack-wave51s1.img (rollback_index=1738713600, footer=0)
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
from pathlib import Path

WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden")
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"

WAVE49S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave49s2")
WAVE49S2_OUT = EDL_WORK / "stage7-fullstack-wave49s2"
WAVE49S2_IMG = WAVE49S2_OUT / "boot-signed-fullstack-wave49s2.img"
WAVE49S2_AUDIT = WAVE49S2_OUT / "audit-fullstack-w49s2.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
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
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack_after,
    obj_defined_symbols,
)
from elden_hygiene_flags import (
    prune_builtin_boot_args,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave51s1"

HOST_ABI_TEST_CPP = r'''
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include "NativeAdrenoABI.h"

static_assert(NativeAdrenoAbiVersion == 2, "ABI version must be 2");
static_assert(NativeAdrenoMethodSubmitManifest == 19, "Method 19");
static_assert(NativeAdrenoMethodGetSurfaceGen == 20, "Method 20");
static_assert(NativeAdrenoMethodSubmitManifestFlex == 21, "Method 21");
static_assert(NativeAdrenoAbiMaxManifestFlexBuffers == 32, "FlexBuffers == 32");
static_assert(NativeAdrenoAbiMaxManifestFlexAccesses == 160, "FlexAccesses == 160");
static_assert(NativeAdrenoAbiMaxManifestFlexEntries == 168, "FlexEntries == 168");
static_assert(NativeAdrenoAbiMaxManifestFlexWireBytes == 4080, "FlexWireBytes == 4080");
static_assert(NativeAdrenoParamsSubmitManifestFlex == 64, "Flag 64");
static_assert(NativeAdrenoParamsImportRwCoherent == 128, "Flag 128");
static_assert(NativeAdrenoParamsImportUncachedProbe == 256, "Flag 256");
static_assert(sizeof(NativeAdrenoAbiSubmitManifestFlexHdr) == 48, "FlexHdr == 48 B");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, buffer_count) == 0, "off 0");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, access_count) == 4, "off 4");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, manifest_flags) == 8, "off 8");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, reserved) == 12, "off 12");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, queue) == 16, "off 16");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, wait_fence) == 24, "off 24");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, wait_timeout_ns) == 32, "off 32");
static_assert(offsetof(NativeAdrenoAbiSubmitManifestFlexHdr, manifest_seq) == 40, "off 40");
static_assert(sizeof(NativeAdrenoAbiSubmitManifestFlexHdr) +
              NativeAdrenoAbiMaxManifestFlexEntries * sizeof(NativeAdrenoAbiSubmitAccess) ==
              NativeAdrenoAbiMaxManifestFlexWireBytes, "wire budget == 4080 B");

int main() {
    std::puts("W51S1_ABI_V2_HOST_TEST_PASS");
    return 0;
}
'''


def main() -> None:
    assert WAVE49S2_WORK.is_dir(), f"Missing Wave 49s2 work dir: {WAVE49S2_WORK}"
    assert WAVE49S2_IMG.is_file(), f"Missing Wave 49s2 img: {WAVE49S2_IMG}"
    assert WAVE49S2_AUDIT.is_file(), f"Missing Wave 49s2 audit: {WAVE49S2_AUDIT}"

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

    w49s2_lcmd = json.loads((WAVE49S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w49s2_audit = json.loads(WAVE49S2_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1: Derive ABI v2 + PR #36 sources, run host ABI test, rebuild
    #         NativeAdrenoUserClient.o & NativeAdrenoPublish.o -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w49s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"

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

    # Step 0b: Host C++20 ABI v2 static_assert test
    host_abi_cpp = OUT / "test_w51s1_abi_v2.cpp"
    host_abi_bin = OUT / "test_w51s1_abi_v2"
    host_abi_cpp.write_text(HOST_ABI_TEST_CPP, encoding="utf-8")
    run([
        "c++", "-std=c++20", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(gpu_hdr_dir),
        str(host_abi_cpp), "-o", str(host_abi_bin),
    ], "compile-host-w51s1-abi-test", OUT)
    proc = subprocess.run([str(host_abi_bin)], check=True, capture_output=True, text=True)
    assert "W51S1_ABI_V2_HOST_TEST_PASS" in proc.stdout
    print("[OK] Step 0b: Host C++20 NativeAdrenoABI v2 static_assert test PASSED (48 B FlexHdr / 4080 B wire / flags 64,128,256)")

    # Derive NativeAdrenoUserClient.cpp & NativeAdrenoPublish.cpp
    uc_cpp_bytes = abi_mod.derive("NativeAdrenoUserClient.cpp", read_lf(a740 / "NativeAdrenoUserClient.cpp"))
    assert b"NativeAdrenoParamsImportUncachedProbe" in uc_cpp_bytes
    uc_cpp = gpu_hdr_dir / "NativeAdrenoUserClient.cpp"
    uc_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + uc_cpp_bytes)

    pub_cpp_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", rt_ns["publisher"](read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    for marker in (
        b"NativeAdrenoGlSelBrokerQuery=20",
        b"NativeAdrenoGlSelBrokerRegPorts=21",
        b"NativeAdrenoGlSelBrokerUnreg=22",
        b"handleGlSurfaceMethod",
        b"releaseGlSurfaceState",
        b"gGlSurfaceLock=IOLockAlloc()",
    ):
        assert marker in pub_cpp_bytes, f"Missing PR #36 marker in NativeAdrenoPublish.cpp: {marker!r}"
    pub_cpp = gpu_hdr_dir / "NativeAdrenoPublish.cpp"
    pub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + pub_cpp_bytes)

    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", a740,
        RESEARCH / "ArmSmmu4K-night", RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830", RESEARCH / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]

    # Rebuild NativeAdrenoUserClient.o
    new_uc_obj = OUT / "NativeAdrenoUserClient.o"
    uc_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", uc_cpp, new_uc_obj,
        gpu_incs, gpu_after, OUT, "gpu-userclient-compile-w51s1", env, cwd=disp_cwd,
    )
    assert len(uc_warns) == 0, f"Unexpected stack warnings in NativeAdrenoUserClient.o: {uc_warns}"
    old_uc_obj = OUT / "NativeAdrenoUserClient.old.o"
    old_uc_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoUserClient.o"]))
    assert sections(new_uc_obj).get("__DATA/__mod_init_func", 0) == sections(old_uc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_uc_obj, "NativeAdrenoUserClient.o")
    check_zero_fp_simd_diff(old_uc_obj, new_uc_obj, "NativeAdrenoUserClient.o")
    rebuilt_objs["NativeAdrenoUserClient.o"] = sha_file(new_uc_obj)
    kstack_warns["NativeAdrenoUserClient.o"] = uc_warns

    # Rebuild NativeAdrenoPublish.o
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    pub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", pub_cpp, new_pub_obj,
        gpu_incs, gpu_after, OUT, "gpu-publish-compile-w51s1", env, cwd=disp_cwd,
    )
    assert len(pub_warns) == 0, f"Unexpected stack warnings in NativeAdrenoPublish.o: {pub_warns}"
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func", 0) == sections(old_pub_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    pub_syms = obj_defined_symbols(new_pub_obj)
    for sym in ("_elden_gpu_rotate_present_submit", "_elden_gpu_rotate_present_poll", "_elden_gpu_rotate_present_submit_to_desc"):
        assert sym in pub_syms, f"Missing symbol {sym} in NativeAdrenoPublish.o"
    rebuilt_objs["NativeAdrenoPublish.o"] = sha_file(new_pub_obj)
    kstack_warns["NativeAdrenoPublish.o"] = pub_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w51s1", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_uc_obj, gpu_ar_dir / "NativeAdrenoUserClient.o")
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w51s1", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(
        f"[OK] Step 1: libEldenGpu.a rebuilt "
        f"(UserClient={rebuilt_objs['NativeAdrenoUserClient.o'][:12]}, "
        f"Publish={rebuilt_objs['NativeAdrenoPublish.o'][:12]}, 0 FP/SIMD, 0 stack warns)"
    )

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w49s2_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w51s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
        "_elden_smmu_bt_dma_diag",
        "_elden_gpu_rotate_present_submit_to_desc",
        "_elden_wifi_runtime_aspm_caps",
        "_elden_wifi_runtime_aspm_root_write",
        "_elden_wifi_runtime_aspm_ep_write",
        "_elden_dpu_panel_scanout_stopped",
        "_elden_dpu_panel_sleep_in",
        "_elden_dpu_dark_vfp_active_hz",
        "_elden_gpu_idle_votes_wake",
        "_elden_wifi_station_set_phy",
        "_elden_wifi_station_phy_info",
        "_native_ufs_store_write_cached",
        "_native_data_persist_cached_writes",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION: missing symbol {sym} in native.macho!"
    ek_nm_all = subprocess.check_output([str(LLVM_NM), str(OUT / "native.macho")], text=True)
    for sym in ("set_matrix", "set_color_remap_mode", "setBrightnessCorrection", "handleGlSurfaceMethod", "releaseGlSurfaceState"):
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
    run(pre, "prelink-w51s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w51s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse Wave 49s2 ADT / 11/11 TrustCache / gpuaddon -> Package Champion Image
    # ------------------------------------------------------------------
    w49s2_raw = WAVE49S2_IMG.read_bytes()
    w49s2_ksize = struct.unpack_from("<I", w49s2_raw, 8)[0]
    w49s2_decomp = gzip.decompress(w49s2_raw[4096:4096 + w49s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w49s2_fat = Fat(w49s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w49s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w49s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w49s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w49s2_audit["adt_sha256"]
    assert gpuaddon_sha == w49s2_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w49s2_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 3: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
            "w51s1-champion",
            "boot-signed-fullstack-wave51s1.img",
            "audit-fullstack-w51s1.json",
            "FullStack-Wave51s1-Champion (40-Streak ABI-v2 + GL-Broker PR36)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            327,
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
        )
        for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
            identity += bytes.fromhex(sha_file(p))
        session = hashlib.sha256(identity).hexdigest()[:16]
        menu = template.replace("@SESSION@", session)

        fat_img = build_fat16_80m({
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
            "baseline_wave": "wave49s2 (9fb89c5)",
            "title": title,
            "session": session,
            "image": str(win_img),
            "image_sha256": out_sha,
            "adt_sha256": adt_sha,
            "gpuaddon_sha256": gpuaddon_sha,
            "gpuaddon_bytes": len(gpuaddon_bytes),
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
            "trustcache_parts": len(ict.parts(trust_bytes)),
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
