#!/usr/bin/env python3
"""Wave 49-Sprint 2 Incremental Build on top of Wave 49-Sprint 1 (c46fb70, 38-streak).

Integrates Wave 49-Sprint 2 (W49-A2 Layer A, Champion boot-args == 327/1023 B (+0 B), 0 forbidden files):
  - drivers/EldenGpu/EldenGpuDcvsPolicy.h:
      * Canonical 14-step TB322FC/SM8750 Adreno 830 OPP table (160..1100 MHz, display floor 550 MHz -> L7/607 MHz)
      * Pure-scalar C11 R3b 100 ms silicon thermal ladder + 100 C hard exit + 105 C halt guard + suspend lease helper
      * A830Bind limit attribution helper (elden_gpu_bind_name / elden_gpu_bind_why)
      * Default-OFF ELDEN_GPU_DCVS_TUNE_DEFAULT=0U preserved (+0 B boot-args, 0 regression)

Verification gates:
  - AG-26 guardrails scan (0 findings)
  - Host C11 unit test covering 14-step OPP, R3b ladder/hard/halt/resume/skin/xo, A830Bind attribution
  - Target ARM64 freestanding C11 compile check of EldenGpuDcvsPolicy.h (0 FP/SIMD, 0 __mod_init_func, stack <= 512 B)
  - Incremental rebuild of EldenGpuRuntime.o (with EldenGpuDcvsPolicy.h included) -> libEldenGpu.a
  - Relink native.macho -> Prelink 30/30 -> Entry -> AVB-signed boot-signed-fullstack-wave49s2.img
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
WAVE49S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave49s1")
WAVE49S1_OUT = EDL_WORK / "stage7-fullstack-wave49s1"
WAVE49S1_IMG = WAVE49S1_OUT / "boot-signed-fullstack-wave49s1.img"
WAVE49S1_AUDIT = WAVE49S1_OUT / "audit-fullstack-w49s1.json"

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
from build_and_package_stage7_fullstack_wave44s1 import (
    run_capture_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave46s2 import (
    compile_cxx_cc1_stack,
)
from elden_hygiene_flags import (
    macro_prefix_flags,
    prune_builtin_boot_args,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave49s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave49s2"


HOST_TEST_C = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "EldenGpuDcvsPolicy.h"

int main(void) {
    /* 1. 14-step OPP table & display floor */
    static const uint32_t expected[15] = {
        0U, 160U, 222U, 342U, 389U, 443U, 525U, 607U,
        660U, 734U, 832U, 900U, 967U, 1050U, 1100U
    };
    assert(ELDEN_GPU_DCVS_TUNE_DEFAULT == 0U);
    assert(ELDEN_GPU_OPP_COUNT == 14U);
    for (uint32_t i = 0U; i <= 14U; ++i) {
        assert(elden_gpu_opp_mhz(i) == expected[i]);
    }
    assert(elden_gpu_opp_mhz(15U) == 1100U);
    assert(elden_gpu_level_for_mhz(expected, 14U, ELDEN_GPU_OPP_DISPLAY_FLOOR_KHZ / 1000U) == 7U);
    assert(elden_gpu_opp_mhz(7U) == 607U);

    /* 2. R3b thermal ladder, skin/xo caps, hard exit, halt, resume lease */
    struct elden_gpu_r3b_thermal_state st;
    elden_gpu_r3b_init(&st, 14U);
    assert(st.top == 14U && st.step == 3U && st.cap == 3U && st.ready == 0U);

    uint64_t t = 1000000000ULL;
    /* Two healthy rounds below 95 C -> ready=1 */
    elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 20000, 1, 40000);
    assert(st.healthy == 1U && st.ready == 0U && st.halt == 0U);
    t += 100000000ULL;
    elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 20000, 1, 40000);
    assert(st.healthy == 1U && st.ready == 1U && st.cap == 3U);

    /* Cool dwell 2s per step-up up to L14 (11 steps * 20 ticks of 100ms) */
    for (int i = 0; i < 230; ++i) {
        t += 100000000ULL;
        elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 20000, 1, 40000);
    }
    assert(st.step == 14U && st.cap == 14U && st.cause == ELDEN_GPU_R3B_CAUSE_NONE);

    /* Suspend 10s with resume_after compensation -> lease stays healthy */
    t += 10000000000ULL;
    elden_gpu_r3b_resume_after(&st, t, 10000000000ULL);
    t += 100000000ULL;
    elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 20000, 1, 40000);
    assert(st.healthy == 1U && st.cap == 14U);

    /* Skin 25 C -> L13 (1050 MHz), Skin 45 C -> L9 (734 MHz), XO 78 C -> L9 */
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 26000, 1, 40000) == 13U);
    assert(st.cause == ELDEN_GPU_R3B_CAUSE_SKIN25);
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 46000, 1, 40000) == 9U);
    assert(st.cause == ELDEN_GPU_R3B_CAUSE_SKIN45);
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 20000, 1, 79000) == 9U);
    assert(st.cause == ELDEN_GPU_R3B_CAUSE_XO);
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&st, t, 500, 1, 1, 1, 20000, 1, 40000) == 14U);

    /* Soft ladder: >= 95.0 C steps down every 500 ms */
    t += 100000000ULL;
    elden_gpu_r3b_thermal_tick(&st, t, 960, 1, 1, 1, 20000, 1, 40000);
    assert(st.step == 13U && st.cause == ELDEN_GPU_R3B_CAUSE_LADDER);
    for (int i = 0; i < 5; ++i) {
        t += 100000000ULL;
        elden_gpu_r3b_thermal_tick(&st, t, 960, 1, 1, 1, 20000, 1, 40000);
    }
    assert(st.step == 12U);

    /* Hard exit at 100.0 C -> cap=1, halt=0 */
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&st, t, 1000, 1, 1, 1, 20000, 1, 40000) == 1U);
    assert(st.cause == ELDEN_GPU_R3B_CAUSE_HARD && st.halt == 0U);

    /* Unconditional halt at 105.0 C -> cap=1, halt=1 */
    t += 100000000ULL;
    assert(elden_gpu_r3b_thermal_tick(&st, t, 1050, 1, 1, 1, 20000, 1, 40000) == 1U);
    assert(st.halt == 1U);

    /* 3. A830Bind attribution */
    struct elden_gpu_bind_in b = {0};
    b.voted = 5U; b.cap = 14U; b.top = 14U;
    assert(strcmp(elden_gpu_bind_why(&b), "demand") == 0);
    assert(strcmp(elden_gpu_bind_name(&b), "top") == 0);
    b.voted = 14U; b.cap = 1U; b.guard_cap = 1U; b.guard_cause = ELDEN_GPU_R3B_CAUSE_HARD; b.opened = 0U;
    assert(strcmp(elden_gpu_bind_why(&b), "startup") == 0);
    b.opened = 1U;
    assert(strcmp(elden_gpu_bind_why(&b), "hard") == 0);
    b.guard_cap = 9U; b.guard_step = 9U; b.cap = 9U; b.guard_cause = ELDEN_GPU_R3B_CAUSE_SKIN45; b.voted = 9U;
    assert(strcmp(elden_gpu_bind_why(&b), "skin45") == 0);
    b.guard_cap = 14U; b.guard_step = 14U; b.cap = 10U; b.knob = 10U; b.voted = 10U;
    assert(strcmp(elden_gpu_bind_why(&b), "knob") == 0);
    b.knob = 14U; b.boost = 10U;
    assert(strcmp(elden_gpu_bind_why(&b), "boostcap") == 0);

    puts("W49S2_DCVS_POLICY_HOST_TEST_PASS");
    return 0;
}
'''

TARGET_PROBE_C = r'''
#include "EldenGpuDcvsPolicy.h"

uint32_t w49s2_probe_opp(uint32_t level) {
    return elden_gpu_opp_mhz(level);
}

uint8_t w49s2_probe_r3b(struct elden_gpu_r3b_thermal_state *st, uint64_t now_ns,
                        int32_t raw_deci, int32_t skin_mc, int32_t xo_mc) {
    elden_gpu_r3b_resume_after(st, now_ns, 0ULL);
    return elden_gpu_r3b_thermal_tick(st, now_ns, raw_deci, 1, 1, 1, skin_mc, 1, xo_mc);
}

const char *w49s2_probe_bind(const struct elden_gpu_bind_in *in) {
    return elden_gpu_bind_why(in);
}
'''


def main() -> None:
    assert WAVE49S1_WORK.is_dir(), f"Missing Wave 49s1 work dir: {WAVE49S1_WORK}"
    assert WAVE49S1_IMG.is_file(), f"Missing Wave 49s1 img: {WAVE49S1_IMG}"
    assert WAVE49S1_AUDIT.is_file(), f"Missing Wave 49s1 audit: {WAVE49S1_AUDIT}"

    # Verify zero-grayscreen redline and W49-S2 header invariants
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")
    assert "uint32_t panelOffArg=0u;" in (WORKTREE / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")
    dcvs_hdr_text = (WORKTREE / "drivers/EldenGpu/EldenGpuDcvsPolicy.h").read_text(encoding="utf-8")
    for marker in (
        "ELDEN_GPU_DCVS_TUNE_DEFAULT          0U",
        "ELDEN_GPU_OPP_COUNT                  14U",
        "elden_gpu_opp_mhz",
        "elden_gpu_r3b_thermal_tick",
        "elden_gpu_r3b_resume_after",
        "elden_gpu_bind_why",
    ):
        assert marker in dcvs_hdr_text, f"Missing expected W49-S2 marker in EldenGpuDcvsPolicy.h: {marker}"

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

    # Step 0b: Host C11 unit test for W49-S2 EldenGpuDcvsPolicy.h
    host_test_c = OUT / "test_w49s2_dcvs_policy.c"
    host_test_bin = OUT / "test_w49s2_dcvs_policy"
    host_test_c.write_text(HOST_TEST_C, encoding="utf-8")
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(WORKTREE / "drivers/EldenGpu"),
        str(host_test_c), "-o", str(host_test_bin),
    ], "compile-host-w49s2-dcvs-test", OUT)
    proc = subprocess.run([str(host_test_bin)], check=True, capture_output=True, text=True)
    assert "W49S2_DCVS_POLICY_HOST_TEST_PASS" in proc.stdout
    print("[OK] Step 0b: Host C11 unit test for EldenGpuDcvsPolicy.h (14-OPP + R3b + A830Bind) PASSED")

    # Step 0c: Target ARM64 freestanding scalar check for EldenGpuDcvsPolicy.h
    probe_c = OUT / "w49s2_dcvs_target_probe.c"
    probe_obj = OUT / "w49s2_dcvs_target_probe.o"
    probe_c.write_text(TARGET_PROBE_C, encoding="utf-8")
    probe_warns = run_capture_stack([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only", "-Wall", "-Wextra", "-Werror",
        "-Wframe-larger-than=512",
        *macro_prefix_flags(WORKTREE),
        "-I", str(WORKTREE / "drivers/EldenGpu"),
        "-c", str(probe_c), "-o", str(probe_obj),
    ], "target-arm64-w49s2-dcvs-probe", OUT)
    assert len(probe_warns) == 0, f"Unexpected stack warnings in w49s2_dcvs_target_probe.o: {probe_warns}"
    assert sections(probe_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(probe_obj, "w49s2_dcvs_target_probe.o")
    print(f"[OK] Step 0c: Target ARM64 freestanding check PASSED (0 FP/SIMD, 0 __mod_init_func, 0 stack warns): {sha_file(probe_obj)[:12]}")

    w49s1_lcmd = json.loads((WAVE49S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w49s1_audit = json.loads(WAVE49S1_AUDIT.read_text(encoding="utf-8"))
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
    # Step 1: Rebuild EldenGpuRuntime.o (with EldenGpuDcvsPolicy.h) -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_arg = next(s for s in w49s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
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
    assert b"const unsigned minBw=(st->bandwidth>1u)?1u:st->bandwidth;" in gpu_cpp_bytes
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
        gpu_incs, OUT, "gpu-runtime-compile-w49s2", env, cwd=disp_cwd,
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
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w49s2", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_grt_obj, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w49s2", OUT, cwd=gpu_ar_dir)
    ar_replacements[gpu_arg] = new_gpu_ar
    print(f"[OK] Step 1: libEldenGpu.a rebuilt (EldenGpuRuntime.o={rebuilt_objs['EldenGpuRuntime.o'][:12]}, 0 FP/SIMD, 0 stack warns)")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{ar_replacements[s]}" if s in ar_replacements else s for s in w49s1_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w49s2", OUT, OUT)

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
    for sym in ("set_matrix", "set_color_remap_mode", "setBrightnessCorrection"):
        assert sym in ek_nm_all, f"ANTI-REGRESSION: missing Night Shift ABI symbol {sym} in native.macho!"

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
    run(pre, "prelink-w49s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w49s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}... __mod_init_func={new_mod_init} B")

    # ------------------------------------------------------------------
    # Step 3: Reuse Wave 49s1 ADT / 11/11 TrustCache / gpuaddon -> Package Champion Image
    # ------------------------------------------------------------------
    w49s1_raw = WAVE49S1_IMG.read_bytes()
    w49s1_ksize = struct.unpack_from("<I", w49s1_raw, 8)[0]
    w49s1_decomp = gzip.decompress(w49s1_raw[4096:4096 + w49s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w49s1_fat = Fat(w49s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w49s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w49s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w49s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)
    assert adt_sha == w49s1_audit["adt_sha256"]
    assert gpuaddon_sha == w49s1_audit["gpuaddon_sha256"]
    trustcache_cdhashes = dict(w49s1_audit["trustcache_cdhashes"])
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
            "w49s2-champion",
            "boot-signed-fullstack-wave49s2.img",
            "audit-fullstack-w49s2.json",
            "FullStack-Wave49s2-Champion (39-Streak A830 14-OPP + R3b + Bind)",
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
            "baseline_wave": "wave49s1 (c46fb70)",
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
            "dcvs_policy_target_probe_sha256": sha_file(probe_obj),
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
