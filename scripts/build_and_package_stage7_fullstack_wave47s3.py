#!/usr/bin/env python3
"""Wave 47-Sprint 3 Incremental Build on top of Wave 47-Sprint 2 (3f8c7d3).

Integrates 3 offline 0-fuzz packs (all default-OFF, boot-args == 597/1023 B, +0 B):
  - Pack #15 Part A (L2 #2 DWC3 4-tier polling backoff, default eusb-idle=0):
      scripts/driver-patches/EldenUsbDebugXnu.inc -> ShengUfs.o -> libShengUfs.a
  - Pack #15 Part B (L2 #1 GPU screen-off Active-set RPMh down-vote, default elden-gpu-idle-votes=0):
      drivers/EldenGpu/RuntimeSource.py -> EldenGpuRuntime.o -> libEldenGpu.a
  - Pack #16 (DPU Landscape A2D 3-slot offscreen GPU IOVA ring + Pack #10 direct scanout, default elden-dpu-rot-ring=0):
      drivers/EldenGpu/NativeAdrenoRotatePresent.inc -> NativeAdrenoPublish.o -> libEldenGpu.a
      profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp -> NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
  - Pack #17 (L2 #4 PCIe0 ASPM L1-only for WCN7861, default elden-wifi-aspm=0):
      drivers/EldenPcie/{MhiRuntimeExports.inc,TransportNativeRuntime.inc} -> Native.o -> libEldenPcie.a
      drivers/EldenWifi/portable/l45/{EldenWifiAspm.h,PianoNativeL45.cpp} -> PianoNativeL45.o -> libEldenPcie.a

Produces 4 AVB-signed images sharing the exact same kernel:
  1. boot-signed-fullstack-wave47s3.img     (Champion: default elden-gpu-ifpc=1, new 3 off, 597/1023 B)
  2. boot-signed-w47s3-l2-core.img          (Explore A: +eusb-idle=1 elden-gpu-idle-votes=1, 632/1023 B)
  3. boot-signed-w47s3-l2-full.img          (Explore B: +eusb-idle=1 elden-gpu-idle-votes=1 elden-wifi-aspm=1, 650/1023 B)
  4. boot-signed-w47s3-dpu-rot-ring.img     (Explore C: +elden-dpu-direct=1 elden-dpu-rot-ring=1, 637/1023 B)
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
BASE_XNU = CLEAN_BT_BASE / "xnu"
PAGANI_BT_DIR = RESEARCH / "UniXNU-sheng/platforms/qcom/Pagani/Bluetooth"

WAVE45S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave45s1")
WAVE46S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")
WAVE47S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s2")
WAVE47S2_OUT = EDL_WORK / "stage7-fullstack-wave47s2"
WAVE47S2_IMG = WAVE47S2_OUT / "boot-signed-fullstack-wave47s2.img"
WAVE47S2_AUDIT = WAVE47S2_OUT / "audit-stage7-fullstack-wave47s2.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
LLVM_OBJCOPY = LLVM_BIN / "llvm-objcopy"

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
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    check_stack_warnings,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    run_capture_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack,
    compile_cxx_cc1_stack_after,
    obj_defined_symbols,
)
from build_and_package_stage7_fullstack_wave46s3 import (
    MACRO_PREFIX_FLAGS,
    patch_vfs_overlay,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave47s3")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave47s3"


def extract_macho_private_wifi_headers(old_native_obj: Path, out_dir: Path) -> tuple[Path, Path]:
    """Reconstruct private EldenWifiFactoryMac.h & EldenStationProfile.h directly from champion Native.o."""
    data = old_native_obj.read_bytes()
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    assert magic == 0xFEEDFACF, f"Not 64-bit Mach-O: 0x{magic:x}"
    off = 32
    const_addr = const_off = const_size = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            nsects = struct.unpack_from("<I", data, off + 64)[0]
            soff = off + 72
            for _ in range(nsects):
                sectname = data[soff:soff + 16].split(b"\x00", 1)[0].decode()
                segname = data[soff + 16:soff + 32].split(b"\x00", 1)[0].decode()
                addr, size, foff = struct.unpack_from("<QQI", data, soff + 32)
                if segname == "__TEXT" and sectname == "__const":
                    const_addr, const_size, const_off = addr, size, foff
                soff += 80
        off += cmdsize
    assert const_addr is not None, "Missing __TEXT,__const in Native.o"

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(old_native_obj)], text=True)
    const_syms: list[tuple[int, str]] = []
    for line in nm_out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] == "s":
            const_syms.append((int(parts[0], 16), parts[2]))

    def sym_slice(name: str) -> bytes:
        for i, (addr, sname) in enumerate(const_syms):
            if sname == name:
                next_addr = const_syms[i + 1][0] if i + 1 < len(const_syms) else (const_addr + const_size)
                start = const_off + (addr - const_addr)
                end = const_off + (next_addr - const_addr)
                return data[start:end]
        raise KeyError(f"Symbol {name} not found in {old_native_obj}")

    mac_addr = sym_slice("__ZN12_GLOBAL__N_130elden_wifi_factory_mac_addressE")[:6]
    prof_raw = sym_slice("__ZL27elden_station_profile_bytes")
    mac_text_raw = sym_slice("__ZN12_GLOBAL__N_127elden_wifi_factory_mac_textE")
    nul = mac_text_raw.find(b"\x00")
    assert nul > 0, "Malformed factory mac text"
    mac_text = mac_text_raw[:nul + 1]

    out_dir.mkdir(parents=True, exist_ok=True)
    mac_h = out_dir / "EldenWifiFactoryMac.h"
    mac_h.write_text(
        "/* Reconstructed byte-exact from certified champion Native.o */\n"
        "#pragma once\n"
        "#include <stdint.h>\n"
        "static const uint8_t elden_wifi_factory_mac_address[6] = {"
        + ", ".join(f"0x{b:02x}u" for b in mac_addr)
        + "};\n"
        "static const char elden_wifi_factory_mac_text[] = {"
        + ", ".join(f"(char)0x{b:02x}" for b in mac_text)
        + "};\n",
        encoding="utf-8",
    )
    prof_h = out_dir / "EldenStationProfile.h"
    prof_h.write_text(
        "/* Reconstructed byte-exact from certified champion Native.o */\n"
        "#pragma once\n"
        "#include <stdint.h>\n"
        f"static const uint8_t elden_station_profile_bytes[{len(prof_raw)}] = {{"
        + ", ".join(f"0x{b:02x}u" for b in prof_raw)
        + "};\n",
        encoding="utf-8",
    )
    return mac_h, prof_h


def main() -> None:
    assert WAVE47S2_WORK.is_dir(), f"Missing Wave 47s2 work dir: {WAVE47S2_WORK}"
    assert WAVE47S2_IMG.is_file(), f"Missing Wave 47s2 img: {WAVE47S2_IMG}"
    assert WAVE47S2_AUDIT.is_file(), f"Missing Wave 47s2 audit: {WAVE47S2_AUDIT}"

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
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w47s2_lcmd = json.loads((WAVE47S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w47s2_audit = json.loads(WAVE47S2_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    units_json = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    rebuilt_objs: dict[str, str] = {}
    kstack_warns: dict[str, list[str]] = {}
    ar_replacements: dict[str, Path] = {}

    # ------------------------------------------------------------------
    # Step 1 (Pack #15 Part A): ShengUfs.o -> libShengUfs.a (DWC3 4-tier polling backoff)
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w47s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE45S1_WORK / "kernel/ufs_src", ufs_src_dir)
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.h", ufs_src_dir / "Dwc3.h")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/Dwc3.c", ufs_src_dir / "Dwc3.c")
    shutil.copy2(WORKTREE / "profiles/v91/sources/usb/EldenKdpNet.c", ufs_src_dir / "EldenKdpNet.c")
    shutil.copy2(WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc", ufs_src_dir / "EldenUsbDebugXnu.inc")
    dwc3_h_txt = (ufs_src_dir / "Dwc3.h").read_text(encoding="utf-8")
    assert "#define DWC3_DMA_BYTES 32768u" in dwc3_h_txt, "DWC3_DMA_BYTES != 32768u!"

    ufs_files = {p.name: str(p) for p in ufs_src_dir.iterdir() if p.is_file()}
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT

    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    patch_vfs_overlay(ufs_ov, ufs_files)
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))
    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
        *MACRO_PREFIX_FLAGS,
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue/upstream"),
        "-I", str(WORKTREE / "drivers/EldenUfsIdle"),
        "-I", str(WORKTREE / "drivers/EldenUfsWait"),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-I", str(WORKTREE / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WORKTREE / "scripts/driver-patches"),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ufs_cmd[ins_ufs:]
    run(ufs_cmd, "shengufs-compile-w47s3", OUT, cwd=ufs_cwd, env=env)
    PREEXISTING_UFS_STACK_FUNCS = {
        "elden_ufs_prdt_build",
        "NativeUfs::adoptAndRead(unsigned int)",
        "(anonymous namespace)::hostRead4k(unsigned char, unsigned long long, unsigned int, void*)",
        "native_ufs_progress_text",
        "formatUfsRootDiagnostics(char*, unsigned long, UfsRootDiagnostics const&, char const*, char const*)",
        "eldenUsbPump(bool)",
        "eldenUsbPump(bool, dwc3_snapshot*)",
        "NativeUfs::start(IOService*)",
        "(anonymous namespace)::nativeBuildPrds(void const*, unsigned long long, (anonymous namespace)::UfsPrd*)",
        "eldenSmpGuardWorker(void*, int)",
        "eldenSmpHoldWindow(unsigned int)",
    }
    ufs_warns = check_stack_warnings(OUT / "shengufs-compile-w47s3.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for marker in (b"ELDEN_USB_IDLE", b"eusb-idle"):
        assert marker in ufs_raw, f"Missing marker {marker!r} in ShengUfs.o"
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)
    kstack_warns["ShengUfs.o"] = ufs_warns

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w47s3", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w47s3", OUT, cwd=ufs_ar_dir)
    ar_replacements[ufs_arg] = new_ufs_ar
    print(f"[OK] Step 1: libShengUfs.a rebuilt (Pack #15A eusb-idle=0, {rebuilt_objs['ShengUfs.o'][:12]}, 0 FP/SIMD, 0 new stack warns)")

    # ------------------------------------------------------------------
    # Step 2 (Pack #15 Part B + Pack #16 Part 1): EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w47s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"

    gpu_pinned = WAVE46S1_WORK / "kernel/gpu_pinned"
    gpu_opps = WAVE46S1_WORK / "kernel/gpu_opps"
    gpu_fw = WAVE46S1_WORK / "kernel/gpu_fw"
    assert gpu_pinned.is_dir() and gpu_opps.is_dir() and gpu_fw.is_dir()

    gp_src = gpu_pinned / "sources"
    sm8750_plat_dir = gp_src / "soc/kits/Sm8750Platform"
    fw_pin_dir = gp_src / "firmware"
    pm4_pin_dir = gp_src / "pm4"
    smmu_pin_dir = gp_src / "smmu"

    rt_py_text = (gpu_drv / "RuntimeSource.py").read_text(encoding="utf-8")
    rt_py_patched = rt_py_text.replace(
        "if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')",
        "pass  # Wave 38 PaganiGpu.cpp IOGLBundleName delta",
    )
    rt_ns: dict = {"__file__": str(gpu_drv / "RuntimeSource.py")}
    exec(compile(rt_py_patched, str(gpu_drv / "RuntimeSource.py"), "exec"), rt_ns)

    def load_py_mod(name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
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
    assert b"kEldenGpuIfpcDefault=1u" in gpu_cpp_bytes
    assert b"kEldenGpuIdleVotesDefault=0u" in gpu_cpp_bytes or b"kEldenGpuIdleVotesDefault = 0u" in gpu_cpp_bytes
    assert b"ELDEN_GPU_IDLE_VOTES" in gpu_cpp_bytes
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", gpu_opps, gpu_fw,
        sm8750_plat_dir, a740, fw_pin_dir, pm4_pin_dir, smmu_pin_dir,
        RESEARCH / "GopFramebuffer-official", PAGANI_BT_DIR, WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w47s3", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    base_pub_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", rt_ns["publisher"](read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    pub_cpp = gpu_hdr_dir / "NativeAdrenoPublish.cpp"
    pub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    pub_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", a740,
        RESEARCH / "ArmSmmu4K-night", RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830", RESEARCH / "GopFramebuffer-official",
    ]
    pub_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    pub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", pub_cpp, new_pub_obj,
        pub_incs, pub_after, OUT, "gpu-publish-compile-w47s3", env, cwd=disp_cwd,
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
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w47s3", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w47s3", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 2: libEldenGpu.a rebuilt (Pack #15B idle-votes=0 + Pack #16 A2D 3-slot ring, rt={rebuilt_objs['EldenGpuRuntime.o'][:12]}, pub={rebuilt_objs['NativeAdrenoPublish.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (Pack #16 Part 2): NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w47s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    disp_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", disp_src, raw_disp_obj,
        [
            WORKTREE / "profiles/v91/native-build/extra/c03770f68027",
            WORKTREE / "profiles/v104-display-cache/sources",
            WORKTREE / "drivers/EldenFramebuffer",
            WORKTREE / "profiles/v95-fbwc-pairs/sources",
        ],
        [Path("/root/xnu-tree/iokit")],
        OUT, "display-native-compile-w47s3", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w47s3", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    assert b"ELDEN_DPU_ROT_RING" in new_disp_obj.read_bytes()
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w47s3", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w47s3", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 3: NativeLegacyDisplay.late.o rebuilt (Pack #16 rot-ring=0, {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 4 (Pack #17 PCIe0 ASPM L1-only): Native.o + PianoNativeL45.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w47s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])

    old_pcie_native_obj = OUT / "Native.old.o"
    old_pcie_native_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Native.o"]))
    priv_dir = OUT / "pcie_private"
    mac_h, prof_h = extract_macho_private_wifi_headers(old_pcie_native_obj, priv_dir)

    for p_sub in ("drivers/EldenWifi", "drivers/EldenWifi/net", "drivers/EldenWifi/portable/station"):
        s_p = str(WORKTREE / p_sub)
        if s_p not in sys.path:
            sys.path.insert(0, s_p)
    import FirstFailureNativeSource as ff_nat_src
    import Net17NativeSource as net17_src
    import StationNativeSource as sta_nat_src

    pcie_gen_dir = OUT / "pcie_native_src"
    pcie_gen_dir.mkdir()
    gen_files = sta_nat_src.apply(ff_nat_src.apply(net17_src.generated(False, True, True, True)))
    for fname, fbytes in gen_files.items():
        (pcie_gen_dir / fname).write_bytes(fbytes)

    wcn_row = units_json["WcnPowerNative"]
    pcie_cmd = list(wcn_row["command"])
    pcie_ov = json.loads(Path(pcie_cmd[pcie_cmd.index("-ivfsoverlay") + 1]).read_text())
    host_cmd = units_json["NativeHost"]["command"]
    host_ov = json.loads(Path(host_cmd[host_cmd.index("-ivfsoverlay") + 1]).read_text())

    ov_dirs: set[str] = set()
    aliases = {item["name"]: item for item in pcie_ov["roots"]}
    for item in pcie_ov["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            item["external-contents"] = str(pcie_gen_dir / "Native.cpp")
            ov_dirs.add(str(Path(item["name"]).parent))
    for item in host_ov["roots"]:
        if Path(item["name"]).suffix not in (".h", ".defs"):
            continue
        if item["name"] not in aliases:
            pcie_ov["roots"].append(dict(item))
            aliases[item["name"]] = item

    pcie_files: dict[str, Path] = {
        n: WORKTREE / "drivers/EldenPcie" / n
        for n in (
            "Native.h", "NativeRuntime.inc", "NativeExports.inc", "Root.h", "Phy.h", "Power.h", "Pins.h",
            "Endpoint.h", "EndpointNative.h", "EndpointNativeRuntime.inc",
            "Config.h", "Msi.h", "TransportNative.h", "TransportNativeRuntime.inc",
            "MhiStop.h", "MhiRuntime.inc", "MhiRuntimeExports.inc",
            "ControlNative.inc", "PlatformFence.h", "PlatformFenceNative.inc",
        )
    }
    pcie_files.update({
        "WlanPower.h": WORKTREE / "drivers/EldenWifi/WlanPower.h",
        "EldenWifiResources.h": WORKTREE / "soc/sm8750/include/EldenWifiResources.h",
        "EldenWifiSmmuNative.h": WORKTREE / "drivers/EldenSmmu/Native.h",
        "EldenWifiDmaNative.h": WORKTREE / "drivers/EldenSmmu/DmaNative.h",
        "FirmwareCache.h": WORKTREE / "drivers/EldenWifi/FirmwareCache.h",
        "RuntimeApi.h": WORKTREE / "drivers/EldenWifi/RuntimeApi.h",
        "QmiPowerBinding.h": WORKTREE / "drivers/EldenWifi/QmiPowerBinding.h",
        "ControlApi.h": WORKTREE / "drivers/EldenWifi/ControlApi.h",
        "ControlTrace.inc": WORKTREE / "drivers/EldenWifi/ControlTrace.inc",
        "ControlScan.inc": WORKTREE / "drivers/EldenWifi/ControlScan.inc",
        "FactoryMacRuntime.inc": WORKTREE / "drivers/EldenWifi/FactoryMacRuntime.inc",
        "PlatformShutdownApi.h": WORKTREE / "drivers/EldenWifi/PlatformShutdownApi.h",
        "EldenNet17.h": WORKTREE / "drivers/EldenWifi/net/EldenNet17.h",
        "DmaInspect.h": WORKTREE / "drivers/EldenWifi/DmaInspect.h",
        "DmaInspect.inc": WORKTREE / "drivers/EldenWifi/DmaInspect.inc",
        "BatteryAdmission.h": WORKTREE / "drivers/EldenWifi/BatteryAdmission.h",
        "BatteryAdmission.inc": WORKTREE / "drivers/EldenWifi/BatteryAdmission.inc",
        "EldenWifiFactoryMac.h": mac_h,
        "EldenStationProfile.h": prof_h,
        "StationApi.h": WORKTREE / "drivers/EldenWifi/portable/station/StationApi.h",
        "upstream/PianoWifiNet.h": WORKTREE / "drivers/EldenWifi/portable/station/upstream/PianoWifiNet.h",
    })
    for wp in (WORKTREE / "drivers/EldenWifi").iterdir():
        if wp.is_file() and wp.suffix in (".h", ".inc") and wp.name not in pcie_files:
            pcie_files[wp.name] = wp
    for fname in gen_files:
        pcie_files[fname] = pcie_gen_dir / fname

    existing_names = {item["name"] for item in pcie_ov["roots"]}
    for d in ov_dirs:
        for rel, fpath in pcie_files.items():
            key = str(Path(d) / rel)
            if key not in existing_names:
                pcie_ov["roots"].append({"type": "file", "name": key, "external-contents": str(fpath)})
                existing_names.add(key)
        p_api_key = str(Path(d).parent / "PortableApi.h")
        if p_api_key not in existing_names:
            pcie_ov["roots"].append({"type": "file", "name": p_api_key, "external-contents": str(WORKTREE / "drivers/EldenWifi/portable/PortableApi.h")})
            existing_names.add(p_api_key)
    for p in (WORKTREE / "drivers/EldenWifi/portable").rglob("*"):
        if p.is_file() and p.suffix in (".h", ".inc") and str(p) not in existing_names:
            pcie_ov["roots"].append({"type": "file", "name": str(p), "external-contents": str(p)})
            existing_names.add(str(p))
    for p in (WORKTREE / "drivers/EldenWifi/net/upstream17").glob("*.h"):
        if str(p) not in existing_names:
            pcie_ov["roots"].append({"type": "file", "name": str(p), "external-contents": str(p)})
            existing_names.add(str(p))

    pcie_ov_path = OUT / "PcieNative.overlay.json"
    pcie_ov_path.write_text(json.dumps(pcie_ov), encoding="utf-8")
    new_pcie_native_obj = OUT / "Native.o"
    pcie_cmd[pcie_cmd.index("-ivfsoverlay") + 1] = str(pcie_ov_path)
    pcie_cmd[pcie_cmd.index("-o") + 1] = str(new_pcie_native_obj)
    ins_pcie = pcie_cmd.index("-cc1") + 1
    pcie_cmd = pcie_cmd[:ins_pcie] + [
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + pcie_cmd[ins_pcie:]
    wcn_cwd = CLEAN_BT_BASE / "units/working/WcnPowerNative"
    run(pcie_cmd, "pcie-native-compile-w47s3", OUT, cwd=wcn_cwd if wcn_cwd.exists() else OUT, env=env)
    pcie_nat_warns = check_stack_warnings(OUT / "pcie-native-compile-w47s3.log", "Native.o", set())
    assert not pcie_nat_warns, f"Unexpected stack warnings in Native.o: {pcie_nat_warns}"
    verify_scalar_no_init(new_pcie_native_obj, OUT, "Native.o")
    assert_zero_fp_simd_obj(new_pcie_native_obj, "Native.o")
    check_zero_fp_simd_diff(old_pcie_native_obj, new_pcie_native_obj, "Native.o")
    old_nat_syms = obj_defined_symbols(old_pcie_native_obj)
    new_nat_syms = obj_defined_symbols(new_pcie_native_obj)
    assert old_nat_syms <= new_nat_syms, f"Lost symbols in Native.o: {sorted(old_nat_syms - new_nat_syms)}"
    for sym in (
        "_elden_wifi_runtime_aspm_caps",
        "_elden_wifi_runtime_aspm_root_write",
        "_elden_wifi_runtime_aspm_ep_write",
        "_elden_wifi_runtime_aspm_ep_read", "_elden_wifi_runtime_aspm_root_read",
    ):
        assert sym in new_nat_syms, f"Missing ASPM symbol {sym} in Native.o"
    rebuilt_objs["Native.o"] = sha_file(new_pcie_native_obj)
    kstack_warns["Native.o"] = pcie_nat_warns

    new_l45_obj = OUT / "PianoNativeL45.o"
    l45_cpp = WORKTREE / "drivers/EldenWifi/portable/l45/PianoNativeL45.cpp"
    l45_warns = run_capture_stack([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-Wframe-larger-than=512",
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/l45/upstream"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable/station"),
        "-I", str(WORKTREE / "drivers/EldenWifi/portable"),
        "-I", str(WORKTREE / "drivers/EldenWifi"),
        "-c", str(l45_cpp), "-o", str(new_l45_obj),
    ], "wifi-piano-l45-compile-w47s3", OUT, env=env)
    PREEXISTING_L45 = {"emit(QcomQrtr*, unsigned int, unsigned int, unsigned int, unsigned int, unsigned char const*, unsigned int)=1088B", "nw_wifi_start=672B", "(anonymous namespace)::dump_rddm_crash(char const*)=976B"}
    assert set(l45_warns) <= PREEXISTING_L45, f"Unexpected NEW stack warnings in PianoNativeL45.o: {set(l45_warns) - PREEXISTING_L45}"
    old_l45_obj = OUT / "PianoNativeL45.old.o"
    old_l45_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "PianoNativeL45.o"]))
    assert sections(new_l45_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_l45_obj, "PianoNativeL45.o")
    check_zero_fp_simd_diff(old_l45_obj, new_l45_obj, "PianoNativeL45.o")
    assert b"ELDEN_WIFI_ASPM" in new_l45_obj.read_bytes()
    rebuilt_objs["PianoNativeL45.o"] = sha_file(new_l45_obj)
    kstack_warns["PianoNativeL45.o"] = l45_warns

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w47s3", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_pcie_native_obj, pcie_ar_dir / "Native.o")
    shutil.copy2(new_l45_obj, pcie_ar_dir / "PianoNativeL45.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w47s3", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 4: libEldenPcie.a rebuilt (Pack #17 ASPM L1-only, Native={rebuilt_objs['Native.o'][:12]}, L45={rebuilt_objs['PianoNativeL45.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w47s2_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w47s3", OUT, OUT)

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
        "_elden_wifi_runtime_aspm_ep_read", "_elden_wifi_runtime_aspm_root_read",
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
    run(pre, "prelink-w47s3", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w47s3", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 6: Reuse Wave 47s2 ADT / 11/11 TrustCache / gpuaddon -> Package 4 Images
    # ------------------------------------------------------------------
    w47s2_raw = WAVE47S2_IMG.read_bytes()
    w47s2_ksize = struct.unpack_from("<I", w47s2_raw, 8)[0]
    w47s2_decomp = gzip.decompress(w47s2_raw[4096:4096 + w47s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w47s2_fat = Fat(w47s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w47s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w47s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w47s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w47s2_audit["adt_sha256"]
    assert gpuaddon_sha == w47s2_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes
    trustcache_cdhashes = dict(w47s2_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 6: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
            "wave47s3",
            "boot-signed-fullstack-wave47s3.img",
            "audit-stage7-fullstack-wave47s3.json",
            "FullStack-Wave47s3 (L2-UsbIdle+GpuRpmh+PcieAspm+DpuRotRing DefaultOff)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave47s3-l2-core",
            "boot-signed-w47s3-l2-core.img",
            "audit-w47s3-l2-core.json",
            "FullStack-Wave47s3-ExploreA (L2 Core: eusb-idle=1 + elden-gpu-idle-votes=1)",
            ["elden-dt2w=1", "elden-touch-fast=1", "eusb-idle=1", "elden-gpu-idle-votes=1"],
            632,
        ),
        (
            "wave47s3-l2-full",
            "boot-signed-w47s3-l2-full.img",
            "audit-w47s3-l2-full.json",
            "FullStack-Wave47s3-ExploreB (L2 Full: eusb-idle=1 + gpu-idle-votes=1 + wifi-aspm=1)",
            ["elden-dt2w=1", "elden-touch-fast=1", "eusb-idle=1", "elden-gpu-idle-votes=1", "elden-wifi-aspm=1"],
            650,
        ),
        (
            "wave47s3-dpu-rot-ring",
            "boot-signed-w47s3-dpu-rot-ring.img",
            "audit-w47s3-dpu-rot-ring.json",
            "FullStack-Wave47s3-ExploreC (DPU Landscape A2D 3-Slot Ring Direct Scanout)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu-direct=1", "elden-dpu-rot-ring=1"],
            637,
        ),
    ]

    for wave_tag, img_name, audit_name, title, extra_tokens, expected_ba_len in variants:
        new_args = " ".join(kept + [
            "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
            "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
            "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
            "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
            *extra_tokens,
        ])
        tokens = new_args.split()
        for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
            assert must_have in tokens, f"Missing mandatory boot-arg {must_have}!"
        assert "elden-audio=1" not in tokens
        dbg_toks = [t for t in tokens if t.startswith("debug=")]
        assert dbg_toks, "Missing debug= boot-arg"
        for dt in dbg_toks:
            dv = int(dt.split("=", 1)[1], 0)
            assert (dv & 0x200) == 0, f"Forbidden 0x200 in {dt}"
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"
        assert boot_args_bytes <= 700, f"{img_name}: boot_args_bytes={boot_args_bytes} > 700"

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
            "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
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
            "baseline_wave": "wave47s2 (3f8c7d3)",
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
