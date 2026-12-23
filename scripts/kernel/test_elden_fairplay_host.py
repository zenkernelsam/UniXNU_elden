#!/usr/bin/env python3
"""
WP1 Host & Static Verification Runner for Y700 Elden FairPlay (EFP-C1..C3, G1..G4, B1, fpdec_y700).
Runs inside WSL Ubuntu-22.04 with zero device/account/network side effects.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DARWIN_CLANG = Path("/opt/unixnu-linux/llvm/bin/clang")
MACOSX_SDK = Path("/opt/unixnu-linux/CommandLineTools/SDKs/MacOSX.sdk")
XNU_TREE = Path("/root/xnu-tree-outside")
XNU_BUILD_BASE = Path(
    "/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/cpu-full-20261111/tree"
)
XNU_PLAN_JSON = REPO_ROOT / "profiles/v91/object-build/plan.json"

FP_SIMD_RE = re.compile(r"\b(fmov|fadd|fsub|fmul|fdiv|ldr\s+[qdsv]\d+|str\s+[qdsv]\d+|ldp\s+[qdsv]\d+|stp\s+[qdsv]\d+|eor\s+v\d+)\b")


def run_cmd(cmd, cwd=None, check=True):
    print(f"+ {' '.join(str(c) for c in cmd)}")
    res = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True)
    if res.stdout:
        print(res.stdout.rstrip())
    if res.stderr:
        print(res.stderr.rstrip(), file=sys.stderr)
    if check and res.returncode != 0:
        raise SystemExit(f"FAIL (rc={res.returncode}): {' '.join(str(c) for c in cmd)}")
    return res


def verify_scalar_obj(obj_path: Path, label: str):
    dis = run_cmd(["llvm-objdump", "-d", str(obj_path)]).stdout
    fp_hits = FP_SIMD_RE.findall(dis)
    assert len(fp_hits) == 0, f"{label}: FP/SIMD instructions found: {fp_hits[:5]}"
    syms = run_cmd(["llvm-objdump", "-t", str(obj_path)]).stdout
    for bad in ("udivti3", "umodti3", "divti3"):
        assert bad not in syms, f"{label}: Forbidden 128-bit div symbol: {bad}"
    secs = run_cmd(["llvm-objdump", "-h", str(obj_path)]).stdout
    assert "__mod_init_func" not in secs, f"{label}: Unexpected __mod_init_func section!"
    return syms


def build_xnu_bsd_cmd(src: Path, out_obj: Path, extra_flags: list[str]) -> list[str]:
    plan = json.loads(XNU_PLAN_JSON.read_text(encoding="utf-8"))
    tpl = plan["templates"][60]
    cmd: list[str] = []
    i = 0
    while i < len(tpl):
        arg = (
            tpl[i]
            .replace("@CLANG@", str(DARWIN_CLANG))
            .replace("@SOURCE@", str(src))
            .replace("@OUTPUT@", str(out_obj))
            .replace("@VROOT@/research/cpu-guard-20261111/tree", str(XNU_BUILD_BASE))
        )
        if arg == "-Xclang" and i + 1 < len(tpl) and (
            "clang-vendor-feature" in tpl[i + 1] or "fno-odr-hash-protocols" in tpl[i + 1]
        ):
            i += 2
            continue
        cmd.append(arg)
        i += 1
    cmd.extend([
        "-I", str(XNU_TREE / "osfmk"),
        "-I", str(XNU_TREE / "bsd"),
        "-mgeneral-regs-only",
        "-Wno-missing-include-dirs",
        "-Wno-unknown-warning-option",
        "-Wno-unsafe-buffer-usage",
        "-Wno-shadow-header",
    ])
    cmd.extend(extra_flags)
    return cmd


def main():
    with tempfile.TemporaryDirectory(prefix="elden_fp_wp1_") as tmp:
        tmp_dir = Path(tmp)

        print("=== 1. Linux Host Tests: EldenFairPlayCore (EFP-C1/C2/C3 + UAPI) ===")
        core_bin = tmp_dir / "test_elden_fp_core"
        run_cmd([
            "clang", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            str(REPO_ROOT / "patches/xnu/elden-fairplay/test_elden_fp_core.c"),
            "-o", str(core_bin),
        ])
        run_cmd([str(core_bin)])

        print("\n=== 2. Linux Host Tests: fpdec_y700 (KERNEL-only) ===")
        fpdec_test_bin = tmp_dir / "test_fpdec_y700_host"
        run_cmd([
            "clang", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            str(REPO_ROOT / "userland/fpdec_y700/fpdec_y700_core.c"),
            str(REPO_ROOT / "userland/fpdec_y700/fpdec_y700_kernel.c"),
            str(REPO_ROOT / "userland/fpdec_y700/test_fpdec_y700_host.c"),
            "-o", str(fpdec_test_bin),
        ])
        run_cmd([str(fpdec_test_bin)])

        fpdec_cli = tmp_dir / "fpdec_y700"
        run_cmd([
            "clang", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
            str(REPO_ROOT / "userland/fpdec_y700/fpdec_y700_core.c"),
            str(REPO_ROOT / "userland/fpdec_y700/fpdec_y700_kernel.c"),
            str(REPO_ROOT / "userland/fpdec_y700/fpdec_y700_main.c"),
            "-o", str(fpdec_cli),
        ])
        # Verify fail-closed CLI behavior when /dev/elden_fp is absent
        res = run_cmd([str(fpdec_cli), "status", "--dev", "/nonexistent/elden_fp"], check=False)
        assert res.returncode != 0 and "device_missing_fail_closed" in res.stderr
        print("[PASS] fpdec_y700 CLI builds & fails closed on missing /dev/elden_fp")

        print("\n=== 3. Darwin ARM64 UAPI ABI & Scalar Object Gate (EFP-B1) ===")
        if DARWIN_CLANG.exists() and MACOSX_SDK.exists():
            abi_c = tmp_dir / "darwin_abi_check.c"
            abi_c.write_text(f'''
#include "{REPO_ROOT / 'drivers/EldenFairPlay/include/EldenFairPlayUapi.h'}"
#include "{REPO_ROOT / 'patches/xnu/elden-fairplay/EldenFairPlayCore.h'}"
_Static_assert((unsigned long)ELDEN_FP_IOC_REGISTER == 0x80604501UL, "Darwin REG ioctl");
_Static_assert((unsigned long)ELDEN_FP_IOC_UNREGISTER == 0x80204502UL, "Darwin UNREG ioctl");
_Static_assert((unsigned long)ELDEN_FP_IOC_FLUSH_ALL == 0x20004503UL, "Darwin FLUSH ioctl");
_Static_assert((unsigned long)ELDEN_FP_IOC_GET_STATS == 0x40504504UL, "Darwin STATS ioctl");
int elden_fp_scalar_gate_probe(HakiosFpEntry *e, uint64_t off, const uint8_t *s, uint8_t *d, HakiosFpStats *st) {{
    return (int)hakios_fp_decrypt_page_at_file_offset(e, off, s, d, st);
}}
''')
            obj_path = tmp_dir / "darwin_abi_check.o"
            run_cmd([
                str(DARWIN_CLANG), "-std=c11", "-O2",
                "--target=arm64-apple-darwin",
                "-isysroot", str(MACOSX_SDK),
                "-DKERNEL=1",
                "-I", str(XNU_TREE / "bsd"),
                "-I", str(XNU_TREE / "EXTERNAL_HEADERS"),
                "-I", str(XNU_TREE / "libkern"),
                "-I", str(XNU_TREE / "osfmk"),
                "-I", str(XNU_TREE / "osfmk/libsa"),
                "-mgeneral-regs-only",
                "-DHAKIOS_FP_NO_STDLIB=1",
                "-c", str(abi_c), "-o", str(obj_path),
            ])
            verify_scalar_obj(obj_path, "darwin_abi_check.o")
            print("[PASS] Darwin ARM64 UAPI _Static_assert + ioctl encoding (0x80604501/0x80204502/0x20004503/0x40504504)")
            print("[PASS] EFP-B1 Object Gate: FP/SIMD=0, 128-bit div=0, __mod_init_func=0")
        else:
            print("[SKIP] Darwin clang/SDK not found (EXPERIMENT-PENDING)")

        print("\n=== 4. EFP-G4 XNU-10063 Patch Dry-Run Check ===")
        if XNU_TREE.exists():
            for patch_name in (
                "01-vm-apple-protect-kern-memory-error.patch",
                "02-bsd-init-elden-fairplay.patch",
            ):
                p = REPO_ROOT / "patches/xnu/elden-fairplay" / patch_name
                run_cmd(["patch", "--dry-run", "-p1", "-d", str(XNU_TREE), "-i", str(p)])
            print("[PASS] EFP-G4 patches apply cleanly (dry-run) to /root/xnu-tree-outside")
        else:
            print("[SKIP] /root/xnu-tree-outside not found")

        print("\n=== 5. Route A1: Real XNU-10063 EldenFairPlayKernel.c Dual-Mode Compile (OFF=0 / ON=1) ===")
        bsd_cwd = XNU_BUILD_BASE / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"
        if DARWIN_CLANG.exists() and XNU_PLAN_JSON.exists() and bsd_cwd.exists():
            kern_src = REPO_ROOT / "patches/xnu/elden-fairplay/EldenFairPlayKernel.c"
            off_obj = tmp_dir / "elden_fairplay_off.o"
            on_obj = tmp_dir / "elden_fairplay_on.o"
            run_cmd(build_xnu_bsd_cmd(kern_src, off_obj, ["-DELDEN_FAIRPLAY_ENABLED=0"]), cwd=bsd_cwd)
            off_syms = verify_scalar_obj(off_obj, "elden_fairplay_off.o")
            assert "_elden_fairplay_init" in off_syms, "Missing _elden_fairplay_init in off.o"
            for forbidden in ("_devfs_make_node", "_text_crypter_create_hook_set", "_cdevsw_add"):
                assert forbidden not in off_syms, f"OFF build leaked symbol {forbidden}!"
            print("[PASS] EldenFairPlayKernel.c (ELDEN_FAIRPLAY_ENABLED=0): scalar=0 FP/SIMD, 0 devfs/hook refs")

            run_cmd(build_xnu_bsd_cmd(kern_src, on_obj, ["-DELDEN_FAIRPLAY_ENABLED=1"]), cwd=bsd_cwd)
            on_syms = verify_scalar_obj(on_obj, "elden_fairplay_on.o")
            for required in ("_elden_fairplay_init", "_devfs_make_node", "_text_crypter_create_hook_set", "_cdevsw_add"):
                assert required in on_syms, f"ON build missing symbol {required}!"
            print("[PASS] EldenFairPlayKernel.c (ELDEN_FAIRPLAY_ENABLED=1): scalar=0 FP/SIMD, 0 divti3, 0 mod_init, all XNU-10063 hooks linked")
        else:
            print("[SKIP] XNU-10063 EXPORT_HDRS build tree not found")

    print("\nALL WP1 HOST & STATIC GATES PASSED")


if __name__ == "__main__":
    main()
