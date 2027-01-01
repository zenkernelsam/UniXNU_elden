#!/usr/bin/env python3
"""Unified host regression test runner for UniXNU_elden (Goal 16 Sprint 16C).

Runs:
  1. Python guardrails & read-only overlay selftest (jetsam_overlay, jetsam_16g_scale, export_persist_overlay_110g)
  2. ASan/UBSan C/C++ suites:
       - tools/test_cpu_governor.py
       - tests/test_goal16b_regressions.cpp
       - patches/xnu/TestSchedClutchPolicy.c
       - tests/test_goal14_offline.cpp
       - tests/test_goal16c_offline.cpp (+ EldenUfsAh8Screen.c + EldenWifiR159Keepalive.c)
  3. Archive symbol reachability check for libEldenWave142Hw2Guards.a (when WSL llvm-nm & archive exist)
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]


def run(cmd: list[str], label: str) -> None:
    print(f"[RUN] {label}", flush=True)
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout, end="")
        print(r.stderr, end="", file=sys.stderr)
        raise SystemExit(f"[FAIL] {label} (rc={r.returncode})")
    last = (r.stdout.strip().splitlines() or ["OK"])[-1]
    print(f"[PASS] {label}: {last}", flush=True)


def main() -> int:
    cxx = shutil.which("g++") or shutil.which("clang++")
    cc = shutil.which("gcc") or shutil.which("clang")
    if not cxx or not cc:
        raise SystemExit("Host g++/gcc (or clang++/clang) required; run inside WSL Ubuntu-22.04.")

    # 1. Python guardrails, selftests & unit tests
    run([sys.executable, "-m", "py_compile",
         "tools/guardrails/jetsam_overlay.py",
         "tools/guardrails/jetsam_16g_scale.py",
         "tools/device/export_persist_overlay_110g.py",
         "tools/ci_kernel_check.py",
         "tools/device/minifh.py",
         "scripts/build_and_package_stage7_fullstack_h39c_110g.py",
         "scripts/gb6_ate_runner.py"], "py_compile-core")
    run([sys.executable, "tools/device/export_persist_overlay_110g.py", "--selftest"], "export_persist_overlay_110g-selftest")
    run([sys.executable, "tools/guardrails/elden_guardrails_scan.py"], "elden_guardrails_scan-unittest")
    run([sys.executable, "tools/elden_apfs_checkpoint_guard.py"], "elden_apfs_checkpoint_guard-unittest")
    run([sys.executable, "tests/test_ci_fat16_gate.py"], "test_ci_fat16_gate")
    run([sys.executable, "tests/test_h36b_launchd_policy.py"], "test_h36b_launchd_policy")
    run([sys.executable, "tests/test_goal162a_batch2.py"], "test_goal162a_batch2")
    run([sys.executable, "tests/test_goal162a_batch3_contracts.py"], "test_goal162a_batch3_contracts")
    run([sys.executable, "tests/test_goal162a_batch4.py"], "test_goal162a_batch4")
    run([sys.executable, "tests/test_goal162bc_contracts.py"], "test_goal162bc_contracts")

    with tempfile.TemporaryDirectory(prefix="elden-host-tests-") as td:
        tdir = pathlib.Path(td)
        gov_out = tdir / "gov"
        run([sys.executable, "tools/test_cpu_governor.py", "--cxx", cxx, "--output", str(gov_out)], "test_cpu_governor")

        inc = [
            "-I", str(gov_out),
            "-I", "drivers/EldenCpuPower",
            "-I", "profiles/v91/sources/power",
            "-I", "patches/xnu",
            "-I", ".",
        ]
        asan = ["-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer"]

        bin_16b = tdir / "test_g16b"
        run([cxx, "-std=c++17", *asan, "-Wall", "-Wextra", *inc, "tests/test_goal16b_regressions.cpp", "-o", str(bin_16b)], "compile-test_goal16b")
        run([str(bin_16b)], "run-test_goal16b")

        bin_scp = tdir / "test_scp"
        run([cc, "-std=c11", *asan, "-Wall", "-Wextra", "-Werror", "patches/xnu/TestSchedClutchPolicy.c", "-o", str(bin_scp)], "compile-TestSchedClutchPolicy")
        run([str(bin_scp)], "run-TestSchedClutchPolicy")

        bin_14 = tdir / "test_g14"
        run([cxx, "-std=c++17", *asan, *inc, "-I", "drivers/EldenWifi/portable/upstream", "-I", "drivers/EldenWifi/portable/station/upstream", "tests/test_goal14_offline.cpp", "-o", str(bin_14)], "compile-test_goal14")
        run([str(bin_14)], "run-test_goal14")

        obj_ufs = tdir / "EldenUfsAh8Screen.o"
        obj_wifi = tdir / "EldenWifiR159Keepalive.o"
        run([cc, "-std=c11", *asan, "-c", "drivers/EldenUfsIdle/EldenUfsAh8Screen.c", "-o", str(obj_ufs)], "compile-EldenUfsAh8Screen")
        run([cc, "-std=c11", *asan, "-c", "drivers/EldenWifi/EldenWifiR159Keepalive.c", "-o", str(obj_wifi)], "compile-EldenWifiR159Keepalive")
        bin_16c = tdir / "test_g16c"
        run([cxx, "-std=c++17", *asan, "-I", ".", "tests/test_goal16c_offline.cpp", str(obj_ufs), str(obj_wifi), "-o", str(bin_16c)], "compile-test_goal16c")
        run([str(bin_16c)], "run-test_goal16c")

        # Additional previously-unwired host test suites (Goal 16.2A Top #1)
        bin_erhai = tdir / "test_erhai_bootargs"
        run([cc, "-std=c11", *asan, "-Wall", "-Wextra", "tests/test_erhai_bootargs.c", "-o", str(bin_erhai)], "compile-test_erhai_bootargs")
        run([str(bin_erhai)], "run-test_erhai_bootargs")

        bin_mac = tdir / "test_factory_mac_parse"
        run([cc, "-std=c11", *asan, "-Wall", "-Wextra", "tests/test_factory_mac_parse.c", "-o", str(bin_mac)], "compile-test_factory_mac_parse")
        run([str(bin_mac)], "run-test_factory_mac_parse")

        obj_cmd = tdir / "PersistentDataCommand.o"
        obj_fence = tdir / "PersistentDataFence.o"
        obj_layout = tdir / "PersistentDataLayout.o"
        obj_arb = tdir / "WifiDatapathWave33a.o"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenPersistentData", "-c", "drivers/EldenPersistentData/Command.c", "-o", str(obj_cmd)], "compile-PersistentDataCommand")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenPersistentData", "-c", "drivers/EldenPersistentData/Fence.c", "-o", str(obj_fence)], "compile-PersistentDataFence")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "package", "-I", "drivers/EldenPersistentData", "-c", "drivers/EldenPersistentData/Layout.c", "-o", str(obj_layout)], "compile-PersistentDataLayout")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenWifi/net", "-c", "drivers/EldenWifi/net/EldenWifiDatapathWave33a.c", "-o", str(obj_arb)], "compile-WifiDatapathWave33a")
        bin_16a = tdir / "test_g16a"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "package", "-I", "drivers/EldenPersistentData", "tests/test_goal16a_regressions.c", str(obj_cmd), str(obj_fence), str(obj_layout), str(obj_arb), "-o", str(bin_16a)], "compile-test_goal16a")
        run([str(bin_16a)], "run-test_goal16a")

        obj_llcc = tdir / "EldenLlccIsland.o"
        obj_s2i = tdir / "EldenS2IdlePolicy.o"
        obj_dual = tdir / "EldenDualUsbMux.o"
        obj_dpa = tdir / "EldenDpAltModeGate.o"
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenWake/EldenLlccIsland.c", "-o", str(obj_llcc)], "compile-EldenLlccIsland")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenWake/EldenS2IdlePolicy.c", "-o", str(obj_s2i)], "compile-EldenS2IdlePolicy")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenPmicGlink/EldenDualUsbMux.c", "-o", str(obj_dual)], "compile-EldenDualUsbMux")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenFramebuffer/EldenDpAltModeGate.c", "-o", str(obj_dpa)], "compile-EldenDpAltModeGate")
        bin_141d = tdir / "test_wave141d_guards"
        run([cc, "-std=c11", *asan, "-I", ".", "tests/test_wave141d_guards.c", str(obj_llcc), str(obj_s2i), str(obj_dual), str(obj_dpa), "-o", str(bin_141d)], "compile-test_wave141d_guards")
        run([str(bin_141d)], "run-test_wave141d_guards")

        obj_dpl = tdir / "EldenDpLinkPolicy.o"
        obj_once = tdir / "EldenNativeOnce.o"
        obj_tl = tdir / "EldenTouchLatch.o"
        obj_btr = tdir / "EldenBtR159Guard.o"
        obj_mic = tdir / "Wcd9395MicCapture.o"
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenFramebuffer/EldenDpLinkPolicy.c", "-o", str(obj_dpl)], "compile-EldenDpLinkPolicy")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenGpu/EldenNativeOnce.c", "-o", str(obj_once)], "compile-EldenNativeOnce")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenNvt36536/EldenTouchLatch.c", "-o", str(obj_tl)], "compile-EldenTouchLatch")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenBluetooth/EldenBtR159Guard.c", "-o", str(obj_btr)], "compile-EldenBtR159Guard")
        run([cc, "-std=c11", *asan, "-I", ".", "-c", "drivers/EldenMic/Wcd9395MicCapture.c", "-o", str(obj_mic)], "compile-Wcd9395MicCapture")
        bin_142 = tdir / "test_wave142_hw2"
        run([cc, "-std=c11", *asan, "-I", ".", "tests/test_wave142_hw2.c", str(obj_ufs), str(obj_wifi), str(obj_dpl), str(obj_once), str(obj_tl), str(obj_btr), str(obj_mic), "-o", str(bin_142)], "compile-test_wave142_hw2")
        run([str(bin_142)], "run-test_wave142_hw2")

        bin_162b3 = tdir / "test_goal162a_batch3"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenPmicGlink", "tests/test_goal162a_batch3.c", "-o", str(bin_162b3)], "compile-test_goal162a_batch3")
        run([str(bin_162b3)], "run-test_goal162a_batch3")

        obj_rtp = tdir / "RtpStream.o"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenHaptics", "-c", "drivers/EldenHaptics/RtpStream.c", "-o", str(obj_rtp)], "compile-RtpStream")
        bin_162b3_rtp = tdir / "test_goal162a_batch3_rtp"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenHaptics", "tests/test_goal162a_batch3_rtp.c", str(obj_rtp), "-o", str(bin_162b3_rtp)], "compile-test_goal162a_batch3_rtp")
        run([str(bin_162b3_rtp)], "run-test_goal162a_batch3_rtp")

        bin_162b4 = tdir / "test_goal162a_batch4"
        run([cc, "-std=c11", *asan, "-I", ".", "tests/test_goal162a_batch4.c", "-o", str(bin_162b4)], "compile-test_goal162a_batch4")
        run([str(bin_162b4)], "run-test_goal162a_batch4")

        obj_uth = tdir / "UsbThermalPolicy.o"
        obj_aud = tdir / "EldenAudioSafetyGate.o"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenUsbThermal", "-c", "drivers/EldenUsbThermal/Policy.c", "-o", str(obj_uth)], "compile-UsbThermalPolicy")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenAudio", "-c", "drivers/EldenAudio/EldenAudioSafetyGate.c", "-o", str(obj_aud)], "compile-EldenAudioSafetyGate")
        bin_162bc = tdir / "test_goal162bc"
        run([cc, "-std=c11", *asan, "-I", ".", "tests/test_goal162bc_offline.c", str(obj_uth), str(obj_aud), "-o", str(bin_162bc)], "compile-test_goal162bc")
        run([str(bin_162bc)], "run-test_goal162bc")

        bin_162a_gc = tdir / "test_goal162a_gap_closure"
        run([cxx, "-std=c++17", *asan, "-Wall", "-Wextra", "-I", ".", "tests/test_goal162a_gap_closure.cpp", "-o", str(bin_162a_gc)], "compile-test_goal162a_gap_closure")
        run([str(bin_162a_gc)], "run-test_goal162a_gap_closure")

        obj_pe = tdir / "EldenPeriodEstimator.o"
        obj_dp = tdir / "EldenDisplay165HzPacing.o"
        obj_cp = tdir / "ChargePolicy.o"
        obj_r159 = tdir / "EldenWifiR159Keepalive.o"
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenFramebuffer", "-c", "drivers/EldenFramebuffer/EldenPeriodEstimator.c", "-o", str(obj_pe)], "compile-EldenPeriodEstimator")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenFramebuffer", "-c", "drivers/EldenFramebuffer/EldenDisplay165HzPacing.c", "-o", str(obj_dp)], "compile-EldenDisplay165HzPacing")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenPmicGlink", "-c", "drivers/EldenPmicGlink/ChargePolicy.c", "-o", str(obj_cp)], "compile-ChargePolicy")
        run([cc, "-std=c11", *asan, "-I", ".", "-I", "drivers/EldenWifi", "-c", "drivers/EldenWifi/EldenWifiR159Keepalive.c", "-o", str(obj_r159)], "compile-EldenWifiR159Keepalive")
        bin_162b = tdir / "test_goal162b_offline"
        run([cxx, "-std=c++17", *asan, "-Wall", "-Wextra", "-I", ".", "tests/test_goal162b_offline.cpp", str(obj_pe), str(obj_dp), str(obj_cp), str(obj_r159), "-o", str(bin_162b)], "compile-test_goal162b_offline")
        run([str(bin_162b)], "run-test_goal162b_offline")

    # 3. Symbol reachability check for libEldenWave142Hw2Guards.a (optional if archive present)
    guards_ar = pathlib.Path("/root/elden-r86-work/stage7-fullstack-h37d-110g/wave142hw2_ar/libEldenWave142Hw2Guards.a")
    llvm_nm = pathlib.Path("/root/llvm-20/bin/llvm-nm")
    if guards_ar.is_file() and llvm_nm.is_file():
        r = subprocess.run([str(llvm_nm), "--defined-only", "-g", str(guards_ar)], capture_output=True, text=True, check=True)
        syms = [l.strip() for l in r.stdout.splitlines() if l.strip() and not l.endswith(":")]
        assert len(syms) >= 5, f"unexpectedly few symbols in {guards_ar}: {len(syms)}"
        print(f"[PASS] libEldenWave142Hw2Guards.a symbol reachability: {len(syms)} global defined symbols", flush=True)
    else:
        print("[SKIP] libEldenWave142Hw2Guards.a not found at expected WSL path", flush=True)

    print("[ALL PASS] scripts/run_host_tests.py", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
