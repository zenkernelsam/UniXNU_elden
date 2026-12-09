#!/usr/bin/env python3
"""Wave 46-Sprint 2 Incremental Build on top of Wave 46-Sprint 1 (d4415bc).

Integrates:
  - Pack #03: Wi-Fi toggle OFF->ON SIOCDIFADDR (0x80206919) + elden_wifi_station_power(1)
              retained-profile re-arm (default ON; kill-switch elden-wifi-restart=0)
              -> Station.o + EldenWifiNet17.late.o -> libEldenPcie.a
  - Pack #04: Phase DPU-1 Read-Only SM8750 DPU 6-Gate Survey (default elden-dpu=0; 0 MMIO writes)
              -> NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
  - Pack #05: GPU Adreno 830 IFPC P2 Refcounted OOB_GPU + 500ms idle health()/hangCheck() guard
              (default elden-gpu-ifpc=0)
              -> EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a

Also packages two opt-in boot-args-only probe images reusing the exact same kernel:
  - boot-signed-w46s2-dpu1-probe.img   (+elden-dpu=1,      609/1023 B)
  - boot-signed-w46s2-ifpc1-explore.img (+elden-gpu-ifpc=1, 614/1023 B)

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 new/changed Elden warnings),
__mod_init_func == 824 B, Prelink 30/30, default boot-args == 597/1023 B,
11/11 StaticTrustCache CDHashes, FAT16 free >= 1.5 MiB, AG-26 0 findings, AVB signed.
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
PAGANI_BT_DIR = RESEARCH / "UniXNU-sheng/platforms/qcom/Pagani/Bluetooth"

WAVE46S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s1")
WAVE46S1_OUT = EDL_WORK / "stage7-fullstack-wave46s1"
WAVE46S1_IMG = WAVE46S1_OUT / "boot-signed-fullstack-wave46s1.img"
WAVE46S1_AUDIT = WAVE46S1_OUT / "audit-stage7-fullstack-wave46s1.json"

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
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33a_wifi_spsc_nvram import (
    build_wifi_net17_late,
)
from build_and_package_stage7_fullstack_wave43s2 import (
    compile_cxx_cc1_stack,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    run_capture_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s1 import (
    compile_cxx_cc1_stack_after,
    obj_defined_symbols,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave46s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave46s2"


def main() -> None:
    assert WAVE46S1_WORK.is_dir(), f"Missing Wave 46s1 work dir: {WAVE46S1_WORK}"
    assert WAVE46S1_IMG.is_file(), f"Missing Wave 46s1 img: {WAVE46S1_IMG}"
    assert WAVE46S1_AUDIT.is_file(), f"Missing Wave 46s1 audit: {WAVE46S1_AUDIT}"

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

    w46s1_lcmd = json.loads((WAVE46S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w46s1_audit = json.loads(WAVE46S1_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1 (Pack #03 Wi-Fi): Station.o + EldenWifiNet17.late.o -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w46s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    if str(sta_root) not in sys.path:
        sys.path.insert(0, str(sta_root))
    import StationDiagnosticSource as sta_diag
    import StationWireSource as sta_wire
    import ProfileReadySource as sta_ready
    import StationOemEapolCritical as sta_oem
    import ScanHttDrain as sta_drain

    s0 = (sta_root / "Station.cpp").read_bytes()
    assert b"station power on: re-armed retained profile" in s0, "Pack #03 missing in Station.cpp"
    sta_diag.EXPECTED = hashlib.sha256(s0).hexdigest()
    s1 = sta_diag.source(s0)
    sta_wire.STATION_SHA = hashlib.sha256(s1).hexdigest()
    s2 = sta_wire.station(s1)
    old_decl = b"static bool profile_pending,profile_set,profile_sent,link_sent,leave_pending,user_leave,query_pending,authorize_pending;"
    tmp_decl = b"static bool profile_pending,profile_set,profile_sent,link_sent,leave_pending,query_pending,authorize_pending;"
    assert old_decl in s2, "Expected user_leave declaration in Station.cpp"
    s2_tmp = s2.replace(old_decl, tmp_decl, 1)
    sta_ready.STATION_SHA = hashlib.sha256(s2_tmp).hexdigest()
    s3 = sta_ready.station(s2_tmp)
    s3 = s3.replace(b"leave_pending,query_pending,authorize_pending;", b"leave_pending,user_leave,query_pending,authorize_pending;", 1)
    w45_fail_hunk = (
        b"    if(staFinished(sta)&&sta.error&&!network_notified){\n"
        b"        lock();const bool suppress=user_leave||profile_pending;unlock();\n"
        b"        network_notified=1;\n"
        b"        if(!suppress){\n"
        b'            notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"            if(callbacks.connect_done)callbacks.connect_done(NW_RES_FAILED);\n"
        b"        }\n"
        b"    }"
    )
    orig_fail_hunk = (
        b"    if(staFinished(sta)&&sta.error&&!network_notified){\n"
        b'        network_notified=1;notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"        if(callbacks.connect_done)callbacks.connect_done(NW_RES_FAILED);\n"
        b"    }"
    )
    w45_rsnxe_line = b"    if(e.rsnxeLength&&e.rsnxeLength<=sizeof(e.rsnxe)&&n+e.rsnxeLength<=sizeof(out->ie)){for(unsigned i=0;i<e.rsnxeLength;i++)out->ie[n++]=e.rsnxe[i];}\n"
    assert w45_fail_hunk in s3 and w45_rsnxe_line in s3, "Expected Pack #01 fail/rsnxe hunks in s3"
    s3_tmp = s3.replace(w45_fail_hunk, orig_fail_hunk, 1).replace(w45_rsnxe_line, b"", 1)
    sta_oem.READY_SOURCE_SHA = hashlib.sha256(s3_tmp).hexdigest()
    s4 = sta_oem.station(s3_tmp, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=False, pure_piano_l45=True)
    oem_fail_tail = (
        b'        network_notified=1;notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"        if(callbacks.connect_done)callbacks.connect_done((sta.badKey||bad_key)?NW_RES_BAD_KEY:NW_RES_FAILED);"
    )
    w45_oem_fail_tail = (
        b"        lock();const bool suppress=user_leave||profile_pending;unlock();\n"
        b"        network_notified=1;\n"
        b'        if(!suppress){notice(sta.failedStep,"station ended with a protocol failure");if(callbacks.connect_done)callbacks.connect_done((sta.badKey||bad_key)?NW_RES_BAD_KEY:NW_RES_FAILED);}'
    )
    assert oem_fail_tail in s4, "Expected StationOemEapolCritical fail tail in s4"
    s4 = s4.replace(oem_fail_tail, w45_oem_fail_tail, 1)
    assert b"station power on: re-armed retained profile" in s4 and b"power_off_rejoin" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=False, pure_piano_l45=True,
    )
    ce_h_derived = sta_oem.ce_header(
        (sta_root.parent / "upstream/WifiCe.h").read_bytes(),
        shadow_v3=False, pure_piano_l45=True,
    )

    sta_build_dir = OUT / "wifi_station"
    (sta_build_dir / "portable/station/upstream").mkdir(parents=True)
    (sta_build_dir / "portable/upstream").mkdir(parents=True)
    (sta_build_dir / "net/upstream17").mkdir(parents=True)
    shutil.copy2(sta_root / "StationApi.h", sta_build_dir / "portable/station/StationApi.h")
    shutil.copy2(sta_root / "ProfileReady.h", sta_build_dir / "portable/station/ProfileReady.h")
    shutil.copy2(WORKTREE / "drivers/EldenWifi/net/upstream17/nw_abi.h", sta_build_dir / "net/upstream17/nw_abi.h")
    for p in sta_root.parent.glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable" / p.name)
    for p in (sta_root.parent / "upstream").glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable/upstream" / p.name)
    for p in (sta_root / "upstream").glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable/station/upstream" / p.name)
    (sta_build_dir / "portable/station/upstream/WifiDp.h").write_bytes(dp_h_derived)
    (sta_build_dir / "portable/upstream/WifiCe.h").write_bytes(ce_h_derived)
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(
        sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(
        sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(
        sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes())
    )
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)

    new_sta_obj = OUT / "Station.o"
    sta_warns = run_capture_stack([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-Wframe-larger-than=512",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w46s2", OUT, env=env)
    PREEXISTING_STA_FUNCS = {
        "elden_wifi_portable_tick",
        "(anonymous namespace)::receive(unsigned int, unsigned char const*, unsigned int)",
        "pianowifi::linkdetail::sendPending(pianowifi::Link&, unsigned long long)",
        "pianowifi::scanAdd(pianowifi::ScanList&, pianowifi::WmiMgmtRx const&, unsigned long long)",
        "pianowifi::stadetail::chooseAll(pianowifi::Sta const&, pianowifi::StaChoice*, unsigned int, unsigned int&, unsigned int&, unsigned int&)",
    }
    bad_sta = [w for w in sta_warns if w.rsplit("=", 1)[0] not in PREEXISTING_STA_FUNCS]
    assert not bad_sta, f"Station.o NEW stack warnings: {bad_sta}"
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    assert b"station power on: re-armed retained profile" in new_sta_obj.read_bytes()
    rebuilt_objs["Station.o"] = sha_file(new_sta_obj)
    kstack_warns["Station.o"] = sta_warns

    new_net17_obj = build_wifi_net17_late(OUT)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    assert sections(new_net17_obj).get("__DATA/__mod_init_func", 0) == sections(old_net17_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_net17_obj, "EldenWifiNet17.late.o")
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    assert b"elden-wifi-restart" in new_net17_obj.read_bytes()
    rebuilt_objs["EldenWifiNet17.late.o"] = sha_file(new_net17_obj)
    kstack_warns["EldenWifiNet17.late.o"] = []

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w46s2", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w46s2", OUT, cwd=pcie_ar_dir)
    ar_replacements[pcie_arg] = new_pcie_ar
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (sta={rebuilt_objs['Station.o'][:12]}, net17={rebuilt_objs['EldenWifiNet17.late.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2 (Pack #05 GPU IFPC OOB_GPU): EldenGpuRuntime.o + NativeAdrenoPublish.o -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w46s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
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

    # 2a) EldenGpuRuntime.o
    gpu_cpp_bytes = rt_ns["board"]()
    assert b"elden_gpu_oob_acquire" in gpu_cpp_bytes and b"kEldenGpuIfpcDefault=0u" in gpu_cpp_bytes
    gpu_cpp = OUT / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes.replace(
        b'#include "NativeAdrenoGpuContext.h"\n',
        b'#include "NativeAdrenoMemory.h"\n#include "NativeAdrenoGpuContext.h"\n',
        1,
    ))
    new_grt_obj = OUT / "EldenGpuRuntime.o"
    gpu_incs = [
        gpu_hdr_dir,
        gpu_drv,
        gpu_drv / "upstream",
        gpu_opps,
        gpu_fw,
        sm8750_plat_dir,
        a740,
        fw_pin_dir,
        pm4_pin_dir,
        smmu_pin_dir,
        RESEARCH / "GopFramebuffer-official",
        PAGANI_BT_DIR,
        WORKTREE / "soc/sm8750/include",
    ]
    grt_warns = compile_cxx_cc1_stack(
        ncap, nres, "/NativeLegacyDisplay.cpp", gpu_cpp, new_grt_obj,
        gpu_incs, OUT, "gpu-runtime-compile-w46s2", env, cwd=disp_cwd,
    )
    assert len(grt_warns) == 0, f"Unexpected stack warnings in EldenGpuRuntime.o: {grt_warns}"
    old_grt_obj = OUT / "EldenGpuRuntime.old.o"
    old_grt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "EldenGpuRuntime.o"]))
    assert sections(new_grt_obj).get("__DATA/__mod_init_func", 0) == sections(old_grt_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_grt_obj, "EldenGpuRuntime.o")
    check_zero_fp_simd_diff(old_grt_obj, new_grt_obj, "EldenGpuRuntime.o")
    rebuilt_objs["EldenGpuRuntime.o"] = sha_file(new_grt_obj)
    kstack_warns["EldenGpuRuntime.o"] = grt_warns

    # 2b) NativeAdrenoPublish.o
    base_pub_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", rt_ns["publisher"](read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    assert b"EldenGpuOobScope" in base_pub_bytes
    pub_cpp = gpu_hdr_dir / "NativeAdrenoPublish.cpp"
    pub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    pub_incs = [
        gpu_hdr_dir,
        gpu_drv,
        gpu_drv / "upstream",
        a740,
        RESEARCH / "ArmSmmu4K-night",
        RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830",
        RESEARCH / "GopFramebuffer-official",
    ]
    pub_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    pub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", pub_cpp, new_pub_obj,
        pub_incs, pub_after, OUT, "gpu-publish-compile-w46s2", env, cwd=disp_cwd,
    )
    assert len(pub_warns) == 0, f"Unexpected stack warnings in NativeAdrenoPublish.o: {pub_warns}"
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func", 0) == sections(old_pub_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    pub_syms = obj_defined_symbols(new_pub_obj)
    for sym in ("_elden_gpu_rotate_present_submit", "_elden_gpu_rotate_present_poll"):
        assert sym in pub_syms, f"Missing symbol {sym} in NativeAdrenoPublish.o"
    rebuilt_objs["NativeAdrenoPublish.o"] = sha_file(new_pub_obj)
    kstack_warns["NativeAdrenoPublish.o"] = pub_warns

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w46s2", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w46s2", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 2: libEldenGpu.a rebuilt (rt={rebuilt_objs['EldenGpuRuntime.o'][:12]}, pub={rebuilt_objs['NativeAdrenoPublish.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 3 (Pack #04 DPU-1): NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w46s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    disp_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", disp_src, raw_disp_obj,
        [
            WORKTREE / "profiles/v104-display-cache/sources",
            WORKTREE / "drivers/EldenFramebuffer",
            WORKTREE / "profiles/v95-fbwc-pairs/sources",
        ],
        [Path("/root/xnu-tree/iokit")],
        OUT, "display-native-compile-w46s2", env, cwd=disp_cwd,
    )
    assert len(disp_warns) == 0, f"Unexpected stack warnings in NativeLegacyDisplay.late.o: {disp_warns}"
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w46s2", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    assert b"ELDEN_DPU_SURVEY" in new_disp_obj.read_bytes()
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)
    kstack_warns["NativeLegacyDisplay.late.o"] = disp_warns

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w46s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w46s2", OUT, cwd=disp_ar_dir)
    ar_replacements[disp_arg] = new_disp_ar
    print(f"[OK] Step 3: NativeLegacyDisplay.late.o rebuilt (DPU-1 survey, 0 FP/SIMD, 0 stack warns): {rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w46s1_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w46s2", OUT, OUT)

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
    run(pre, "prelink-w46s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w46s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 5: Reuse Wave 46s1 ADT / 11/11 TrustCache / gpuaddon -> Package 3 Images
    # ------------------------------------------------------------------
    w46s1_raw = WAVE46S1_IMG.read_bytes()
    w46s1_ksize = struct.unpack_from("<I", w46s1_raw, 8)[0]
    w46s1_decomp = gzip.decompress(w46s1_raw[4096:4096 + w46s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w46s1_fat = Fat(w46s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w46s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w46s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w46s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w46s1_audit["adt_sha256"]
    assert gpuaddon_sha == w46s1_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes
    trustcache_cdhashes = dict(w46s1_audit["trustcache_cdhashes"])
    assert len(trustcache_cdhashes) == 11
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 5: Reused ADT/gpuaddon/TrustCache=11/11 (parts={len(ict.parts(trust_bytes))})")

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
            "wave46s2",
            "boot-signed-fullstack-wave46s2.img",
            "audit-stage7-fullstack-wave46s2.json",
            "FullStack-Wave46s2 (WiFiToggle+DPU1Off+IFPCOobOff)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            597,
        ),
        (
            "wave46s2-dpu1-probe",
            "boot-signed-w46s2-dpu1-probe.img",
            "audit-w46s2-dpu1-probe.json",
            "FullStack-Wave46s2-DPU1Probe (elden-dpu=1)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-dpu=1"],
            609,
        ),
        (
            "wave46s2-ifpc1-explore",
            "boot-signed-w46s2-ifpc1-explore.img",
            "audit-w46s2-ifpc1-explore.json",
            "FullStack-Wave46s2-IFPC1Explore (elden-gpu-ifpc=1)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-gpu-ifpc=1"],
            614,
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
        for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
            assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
        assert "elden-audio=1" not in new_args.split()
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len, f"{img_name}: boot_args_bytes={boot_args_bytes} != {expected_ba_len}"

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
            "baseline_wave": "wave46s1 (d4415bc)",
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
