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

    # 1. Python guardrails & selftests
    run([sys.executable, "-m", "py_compile",
         "tools/guardrails/jetsam_overlay.py",
         "tools/guardrails/jetsam_16g_scale.py",
         "tools/device/export_persist_overlay_110g.py",
         "scripts/gb6_ate_runner.py"], "py_compile-core")
    run([sys.executable, "tools/device/export_persist_overlay_110g.py", "--selftest"], "export_persist_overlay_110g-selftest")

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
