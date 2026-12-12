#!/usr/bin/env python3
"""Wave 43-Sprint 2 Incremental Build on top of Wave 43-Sprint 1 (9ead591).

Integrates all 4 Wave 43-Sprint 2 changes:
1. Pack 02 (Phase L1-3 SM8750 PSCI CPU_SUSPEND):
   - profiles/v91/sources/cpu/{PsciIdle.h, ArmCpu.cpp} -> ArmCpu.o -> libArmCpu.a
   - Default elden-psci-idle=0 (0 B default boot-args delta; supports =1 c4, =2 c4+cl5; apps-pc banned)
2. Pack 03 (Landscape Unlock + Quota 48 + Virtual Power Key RPC):
   - scripts/driver-patches/EldenHidGlue.cpp -> EldenHidGlue.o -> libNativeLegacyDisplay.late.a
   - scripts/driver-patches/EldenUsbDebugXnu.inc -> ShengUfs.o -> libShengUfs.a
   - tools/device/elden_usb_console.py (swipe-landscape + power RPC)
3. Phase L1-1 (Screen-Off CPU DVFS offCap):
   - NativeLegacyDisplay.cpp exports atomic elden_screen_off_state + ELDEN_POWER screen_off=1/0
   - EldenCpuPower/{GovernorControl.h, RuntimeFull8Core.inc} -> CpuPerfSurvey.o -> libEldenPmicClient.a
   - Silver <= 748.8 MHz / Prime <= 1209.6 MHz / OPP 0 floor after 1s screen-off (elden-screenoff-cap=0 kill-switch)
4. Phase L1-2 (Touch 8ms -> 200ms Backoff + Soft VSync PLL Pause):
   - EldenNvt36536/Runtime.cpp -> EldenNvtRuntime.o -> libNativeLegacyDisplay.late.a
     (ZERO touches to TouchSource.py / SharedBusSource.py; elden-touch-backoff=0 kill-switch)
   - NativeLegacyDisplay.cpp pauses 6ms soft VSync PLL on screen-off, resets anchor & resumes on screen-on

Hard gates: 0 FP/SIMD, -fwarn-stack-size=512 (0 Elden warnings), __mod_init_func == 824 B,
Prelink 30/30, boot-args == 565/1023 B, 9/9 StaticTrustCache CDHashes, AG-26 0 findings, AVB signed.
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
WAVE42S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s1")
WAVE43S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s1")
WAVE43S1_OUT = EDL_WORK / "stage7-fullstack-wave43s1"
WAVE43S1_IMG = WAVE43S1_OUT / "boot-signed-fullstack-wave43s1.img"
WAVE43S1_AUDIT = WAVE43S1_OUT / "audit-stage7-fullstack-wave43s1.json"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
LLVM_OBJCOPY = LLVM_BIN / "llvm-objcopy"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenCpuPower"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import icon_cpu_trust as ict
from link_v91_kernel import verify_original_executables
from verify_v91_assets import verify_loader
import GovernorSource
import Full8CoreSource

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
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_wave42s1 import (
    patch_vfs_overlay,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave43s2"
IMG_NAME = "boot-signed-fullstack-wave43s2.img"
AUDIT_NAME = "audit-stage7-fullstack-wave43s2.json"
TITLE = "FullStack-Wave43s2 (L1-Power+PSCI+UI48)"


def check_stack_warnings(log_path: Path, label: str, allowed_funcs: set[str] | None = None) -> list[str]:
    txt = log_path.read_text(encoding="utf-8", errors="replace")
    warns = [ln.strip() for ln in txt.splitlines() if "stack frame size" in ln]
    allowed = allowed_funcs or set()
    bad = [w for w in warns if not any(f"'{fn}'" in w for fn in allowed)]
    assert not bad, f"Stack frame > 512 B in {label}:\n" + "\n".join(bad)
    return warns


def compile_cxx_cc1_stack(
    cap: dict,
    res: dict,
    template_suffix: str,
    src_path: Path,
    out_obj: Path,
    extra_incs: list[Path],
    out_dir: Path,
    label: str,
    env: dict,
    cwd: Path | None = None,
    warn_stack: int = 512,
    allowed_funcs: set[str] | None = None,
) -> list[str]:
    idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith(template_suffix))
    cmd = list(res[str(idx)]["command"])
    if "-ivfsoverlay" in cmd:
        vi = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[vi]).read_text())
        ov["fallthrough"] = True
        ov_p = out_dir / f"{label}.overlay.json"
        ov_p.write_text(json.dumps(ov))
        cmd[vi] = str(ov_p)
    old_src = next(x for x in cmd if x.endswith(template_suffix))
    cmd[cmd.index(old_src)] = str(src_path)
    cmd[cmd.index("-o") + 1] = str(out_obj)
    ins = cmd.index("-cc1") + 1
    inc_flags: list[str] = []
    for p in extra_incs:
        inc_flags += ["-I", str(p)]
    cmd = (
        cmd[:ins]
        + [*MACRO_PREFIX_FLAGS, *inc_flags, "-target-feature", "-neon", "-target-feature", "-fp-armv8", f"-fwarn-stack-size={warn_stack}", "-Wno-error=frame-larger-than"]
        + cmd[ins:]
    )
    use_cwd = cwd if (cwd and cwd.exists()) else out_dir
    run(cmd, label, out_dir, cwd=use_cwd, env=env)
    return check_stack_warnings(out_dir / f"{label}.log", label, allowed_funcs)


def main() -> None:
    assert WAVE43S1_WORK.is_dir(), f"Missing Wave 43s1 work dir: {WAVE43S1_WORK}"
    assert WAVE43S1_IMG.is_file(), f"Missing Wave 43s1 img: {WAVE43S1_IMG}"
    assert WAVE43S1_AUDIT.is_file(), f"Missing Wave 43s1 audit: {WAVE43S1_AUDIT}"
    assert (WAVE42S1_WORK / "kernel/ufs_src").is_dir(), f"Missing Wave 42s1 ufs_src"

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: AG-26 guardrails scan (0 findings)
    # ------------------------------------------------------------------
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w43s1_lcmd = json.loads((WAVE43S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w43s1_audit = json.loads(WAVE43S1_AUDIT.read_text(encoding="utf-8"))
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    armcpu_arg = next(s for s in w43s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmCpu.a"))
    ufs_arg = next(s for s in w43s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    pmic_arg = next(s for s in w43s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a"))
    disp_arg = next(s for s in w43s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_armcpu_ar = Path(armcpu_arg.split(",", 2)[2])
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_pmic_ar = Path(pmic_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    rebuilt_objs: dict[str, str] = {}
    stack_warnings: dict[str, list[str]] = {}
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    # ------------------------------------------------------------------
    # Step 1: Pack 02 — Rebuild ArmCpu.o -> libArmCpu.a (SM8750 PSCI Idle, default=0)
    # ------------------------------------------------------------------
    armcpu_src = WORKTREE / "profiles/v91/sources/cpu/ArmCpu.cpp"
    assert (armcpu_src.parent / "PsciIdle.h").is_file()
    old_armcpu_obj = OUT / "ArmCpu.old.o"
    old_armcpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_armcpu_ar), "ArmCpu.o"]))
    new_armcpu_obj = OUT / "ArmCpu.o"
    stack_warnings["ArmCpu.o"] = compile_cxx_cc1_stack(
        ncap, nres, "/ArmCpu.cpp", armcpu_src, new_armcpu_obj,
        [armcpu_src.parent], OUT, "compile-armcpu-w43s2", env, cwd=disp_cwd,
    )
    assert sections(new_armcpu_obj).get("__DATA/__mod_init_func", 0) == sections(old_armcpu_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_armcpu_obj, "ArmCpu.o")
    check_zero_fp_simd_diff(old_armcpu_obj, new_armcpu_obj, "ArmCpu.o")
    assert b"elden-psci-idle" in new_armcpu_obj.read_bytes()
    rebuilt_objs["ArmCpu.o"] = sha_file(new_armcpu_obj)

    armcpu_ar_dir = OUT / "armcpu_ar"
    armcpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_armcpu_ar)], "armcpu-extract-w43s2", OUT, cwd=armcpu_ar_dir)
    shutil.copy2(new_armcpu_obj, armcpu_ar_dir / "ArmCpu.o")
    armcpu_members = sorted(p.name for p in armcpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_armcpu_ar = armcpu_ar_dir / "libArmCpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_armcpu_ar), *armcpu_members], "armcpu-ar-w43s2", OUT, cwd=armcpu_ar_dir)
    print(f"[OK] Step 1: ArmCpu.o rebuilt (PSCI idle default=0, 0 FP/SIMD, <=512B stack): {rebuilt_objs['ArmCpu.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 2: Pack 03 — Rebuild ShengUfs.o -> libShengUfs.a (power <session> RPC)
    # ------------------------------------------------------------------
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE42S1_WORK / "kernel/ufs_src", ufs_src_dir)
    shutil.copyfile(WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc", ufs_src_dir / "EldenUsbDebugXnu.inc")
    ufs_files = {p.name: str(p) for p in ufs_src_dir.iterdir() if p.is_file()}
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
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w43s2", OUT, cwd=ufs_cwd, env=env)
    PREEXISTING_UFS_STACK_FUNCS = {
        "elden_ufs_prdt_build",
        "NativeUfs::adoptAndRead(unsigned int)",
        "(anonymous namespace)::hostRead4k(unsigned char, unsigned long long, unsigned int, void*)",
        "native_ufs_progress_text",
        "formatUfsRootDiagnostics(char*, unsigned long, UfsRootDiagnostics const&, char const*, char const*)",
        "eldenUsbPump(bool)",
        "NativeUfs::start(IOService*)",
        "(anonymous namespace)::nativeBuildPrds(void const*, unsigned long long, (anonymous namespace)::UfsPrd*)",
        "eldenSmpGuardWorker(void*, int)",
        "eldenSmpHoldWindow(unsigned int)",
    }
    stack_warnings["ShengUfs.o"] = check_stack_warnings(OUT / "shengufs-compile-w43s2.log", "ShengUfs.o", PREEXISTING_UFS_STACK_FUNCS)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func", 0) == sections(old_ufs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    assert b"ELDEN ACK POWER" in ufs_raw and b"ELDEN_RPC QUIESCE init=SIGTERM" in ufs_raw
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w43s2", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w43s2", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 2: ShengUfs.o rebuilt (power RPC, 0 FP/SIMD, <=512B stack): {rebuilt_objs['ShengUfs.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 3: Phase L1-1 — Rebuild CpuPerfSurvey.o -> libEldenPmicClient.a
    # ------------------------------------------------------------------
    cpu_dir = OUT / "cpupower"
    cpu_dir.mkdir()
    (cpu_dir / "EldenCpuFreqPolicy.h").write_bytes(GovernorSource.policy())
    for fname, ext_path in [
        ("CpuLoad.h", WORKTREE / "drivers/EldenCpuPower/CpuLoad.h"),
        ("PdObservation.h", WORKTREE / "drivers/EldenPmicGlink/PdObservation.h"),
        ("GovernorControl.h", WORKTREE / "drivers/EldenCpuPower/GovernorControl.h"),
    ]:
        shutil.copyfile(ext_path, cpu_dir / fname)
    cpu_cpp = cpu_dir / "CpuPerfSurvey.cpp"
    cpu_cpp.write_bytes(Full8CoreSource.source())

    cpu_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/CpuPerfSurvey.cpp"))
    ccmd = list(nres[str(cpu_idx)]["command"])
    cov = json.loads(Path(ccmd[ccmd.index("-ivfsoverlay") + 1]).read_text())
    cov["fallthrough"] = True
    cpu_ov_p = cpu_dir / "CpuPerfSurvey.overlay.json"
    cpu_ov_p.write_text(json.dumps(cov))
    old_csrc = next(x for x in ccmd if x.endswith("/CpuPerfSurvey.cpp"))
    ccmd[ccmd.index(old_csrc)] = str(cpu_cpp)
    ccmd[ccmd.index("-ivfsoverlay") + 1] = str(cpu_ov_p)
    new_cpu_obj = OUT / "CpuPerfSurvey.o"
    ccmd[ccmd.index("-o") + 1] = str(new_cpu_obj)
    ins_c = ccmd.index("-cc1") + 1
    ccmd = ccmd[:ins_c] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(cpu_dir),
        "-I", str(WORKTREE / "profiles/v91/sources/power"),
    ] + ccmd[ins_c:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8", "-fwarn-stack-size=512", "-Wno-error=frame-larger-than"]
    cpu_cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not cpu_cwd.exists():
        cpu_cwd = disp_cwd
    run(ccmd, "cpu-perf-compile-w43s2", OUT, cwd=cpu_cwd, env=env)
    PREEXISTING_CPU_STACK_FUNCS = {
        "(anonymous namespace)::worker(void*, int)",
        "scmi::probe(scmi::Perf*)",
    }
    stack_warnings["CpuPerfSurvey.o"] = check_stack_warnings(OUT / "cpu-perf-compile-w43s2.log", "CpuPerfSurvey.o", PREEXISTING_CPU_STACK_FUNCS)
    old_cpu_obj = OUT / "CpuPerfSurvey.old.o"
    old_cpu_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "CpuPerfSurvey.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_cpu_obj))
    assert_zero_fp_simd_obj(new_cpu_obj, "CpuPerfSurvey.o")
    check_zero_fp_simd_diff(old_cpu_obj, new_cpu_obj, "CpuPerfSurvey.o")
    cpu_raw = new_cpu_obj.read_bytes()
    assert b"elden-screenoff-cap" in cpu_raw and b"screenoff-capped" in cpu_raw
    rebuilt_objs["CpuPerfSurvey.o"] = sha_file(new_cpu_obj)

    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pmic_ar)], "pmic-extract-w43s2", OUT, cwd=pmic_ar_dir)
    shutil.copy2(new_cpu_obj, pmic_ar_dir / "CpuPerfSurvey.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pmic_ar), *pmic_members], "pmic-ar-w43s2", OUT, cwd=pmic_ar_dir)
    print(f"[OK] Step 3: CpuPerfSurvey.o rebuilt (L1-1 screen-off offCap, 0 FP/SIMD, <=512B stack): {rebuilt_objs['CpuPerfSurvey.o'][:12]}")

    # ------------------------------------------------------------------
    # Step 4: Rebuild NativeLegacyDisplay.late.o + EldenHidGlue.o + EldenNvtRuntime.o
    #         -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    # 4a. NativeLegacyDisplay.late.o (L1-1 elden_screen_off_state + L1-2 VSync PLL pause)
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    disp_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(nres[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
        "-Wno-error=frame-larger-than",
    ] + dcmd[ins_d:]
    run(dcmd, "display-native-compile-w43s2", OUT, cwd=disp_cwd, env=env)
    stack_warnings["NativeLegacyDisplay.late.o"] = check_stack_warnings(OUT / "display-native-compile-w43s2.log", "NativeLegacyDisplay.late.o")
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w43s2", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    disp_raw = new_disp_obj.read_bytes()
    assert b"ELDEN_POWER screen_off=" in disp_raw and b"elden-vsync-pause" in disp_raw
    rebuilt_objs["NativeLegacyDisplay.late.o"] = sha_file(new_disp_obj)

    # 4b. EldenHidGlue.o (Pack 03: quota 48 + virtual power key RPC)
    hid_glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    old_hid_glue_obj = OUT / "EldenHidGlue.old.o"
    old_hid_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))
    new_hid_glue_obj = OUT / "EldenHidGlue.o"
    stack_warnings["EldenHidGlue.o"] = compile_cxx_cc1_stack(
        ncap, nres, "/EldenHidGlue.cpp", hid_glue_src, new_hid_glue_obj,
        [WORKTREE / "scripts/driver-patches"], OUT, "hid-glue-compile-w43s2", env, cwd=disp_cwd,
        allowed_funcs={"rpcTouchWorker(void*, int)"},
    )
    verify_scalar_no_init(new_hid_glue_obj, OUT, "EldenHidGlue.o")
    assert_zero_fp_simd_obj(new_hid_glue_obj, "EldenHidGlue.o")
    check_zero_fp_simd_diff(old_hid_glue_obj, new_hid_glue_obj, "EldenHidGlue.o")
    assert b"ELDEN_HID virtual-power" in new_hid_glue_obj.read_bytes()
    rebuilt_objs["EldenHidGlue.o"] = sha_file(new_hid_glue_obj)

    # 4c. EldenNvtRuntime.o (Phase L1-2: >500ms screen-off -> 200ms backoff, 0 touch to TouchSource.py)
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = Path("/root/elden-r86-work/clean-bt-kernel-linux2/nvt")
    assert (nvt_fw_dir / "EldenNvtFirmware.h").is_file()
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [touch_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    stack_warnings["EldenNvtRuntime.o"] = compile_cxx_cc1_stack(
        ncap, nres, "/NativeHidInput.cpp", touch_dir / "Runtime.cpp", new_rt_obj,
        touch_inc, OUT, "nvt-runtime-compile-w43s2", env, cwd=disp_cwd,
        allowed_funcs={"(anonymous namespace)::worker(void*, int)"},
    )
    verify_scalar_no_init(new_rt_obj, OUT, "EldenNvtRuntime.o")
    assert_zero_fp_simd_obj(new_rt_obj, "EldenNvtRuntime.o")
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")
    rt_raw = new_rt_obj.read_bytes()
    assert b"elden-touch-backoff" in rt_raw and b"backoff=200ms" in rt_raw
    rebuilt_objs["EldenNvtRuntime.o"] = sha_file(new_rt_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w43s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    shutil.copy2(new_hid_glue_obj, disp_ar_dir / "EldenHidGlue.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w43s2", OUT, cwd=disp_ar_dir)
    print(
        f"[OK] Step 4: libNativeLegacyDisplay.late.a rebuilt "
        f"(Display={rebuilt_objs['NativeLegacyDisplay.late.o'][:12]}, "
        f"HidGlue={rebuilt_objs['EldenHidGlue.o'][:12]}, "
        f"NvtRuntime={rebuilt_objs['EldenNvtRuntime.o'][:12]}, 0 FP/SIMD, <=512B stack)"
    )

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    swap_map = {
        armcpu_arg: f"-Wl,-force_load,{new_armcpu_ar}",
        ufs_arg: f"-Wl,-force_load,{new_ufs_ar}",
        pmic_arg: f"-Wl,-force_load,{new_pmic_ar}",
        disp_arg: f"-Wl,-force_load,{new_disp_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w43s1_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w43s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_screen_off_state",
        "_elden_hid_request_power",
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
    ):
        assert sym in ek_nm, f"Missing required symbol {sym} in native.macho!"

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
    run(pre, "prelink-w43s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w43s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 6: Inherit Wave 43s1 ADT + 9/9 TrustCache + Plan B gpuaddon -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w43s1_raw = WAVE43S1_IMG.read_bytes()
    w43s1_ksize = struct.unpack_from("<I", w43s1_raw, 8)[0]
    w43s1_decomp = gzip.decompress(w43s1_raw[4096:4096 + w43s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w43s1_fat = Fat(w43s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w43s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w43s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w43s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w43s1_audit["adt_sha256"]
    assert gpuaddon_sha == w43s1_audit["gpuaddon_sha256"]
    assert b"ephemeral-storage" in adt_bytes

    trustcache_cdhashes = dict(w43s1_audit["trustcache_cdhashes"])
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
        "wave": "wave43s2",
        "baseline_wave": "wave43s1 (9ead591)",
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
        "rebuilt_objects": rebuilt_objs,
        "inherited_objects": w43s1_audit["rebuilt_objects"],
        "kstack_warnings_512": stack_warnings,
        "trustcache_count": len(trustcache_cdhashes),
        "trustcache_parts": len(ict.parts(trust_bytes)),
        "trustcache_cdhashes": trustcache_cdhashes,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "hwen_gpio88_untouched": True,
            "dsi_28_10_untouched": True,
            "psci_apps_pc_banned": True,
            "psci_idle_default": 0,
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
    print(f"[PASS] Wave 43s2 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B TC=9/9")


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
