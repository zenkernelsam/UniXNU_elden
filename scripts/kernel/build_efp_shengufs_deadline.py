#!/usr/bin/env python3
"""Rebuild libShengUfs.a with persistent-safe eldenDeadlineDataReady() (WSL, offline)."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

WORKTREE = pathlib.Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
CLEAN_BT_BASE = pathlib.Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
STAGE6 = pathlib.Path("/root/elden-r86-work/stage6-r2/kernel")
LLVM_AR = pathlib.Path("/root/llvm-20/bin/llvm-ar")
OBJDUMP = pathlib.Path("/root/llvm-20/bin/llvm-objdump")
H24 = pathlib.Path("/root/elden-r86-work/stage7-fullstack-h24-110g")
REPO = pathlib.Path("/root/elden-r86-work/UniXNU_elden")
OUT = pathlib.Path(os.environ.get("EFP_UFS_OUT", "/root/elden-r86-work/efp-ufs-deadline-r15"))
FP_SIMD_RE = re.compile(r"\b(fmov|fadd|fsub|fmul|fdiv|scvtf|ucvtf|fcvtzs|fcvtzu|ld1|st1|dup|movi|eor\s+v|orr\s+v|and\s+v|q[0-9]+|v[0-9]+\.)\b")


def mod_init_size(obj: pathlib.Path) -> int:
    out = subprocess.check_output([str(OBJDUMP), "--section-headers", str(obj)], text=True)
    m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", out)
    return int(m.group(1), 16) if m else 0


def assert_zero_fp_simd(obj: pathlib.Path) -> None:
    out = subprocess.check_output([str(OBJDUMP), "-d", str(obj)], text=True)
    for line in out.splitlines():
        if "\t" in line and FP_SIMD_RE.search(line.split("\t", 2)[-1]):
            raise RuntimeError(f"FP/SIMD instruction found in {obj}: {line.strip()}")


def rewrite_overlay(node, src_map: dict[str, str]) -> None:
    if isinstance(node, dict):
        if node.get("type") == "file":
            bn = os.path.basename(node.get("name", ""))
            if bn in src_map:
                node["external-contents"] = src_map[bn]
        for v in node.values():
            rewrite_overlay(v, src_map)
    elif isinstance(node, list):
        for item in node:
            rewrite_overlay(item, src_map)


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    ufs_src = OUT / "ufs_src"
    ufs_ar = OUT / "ufs_ar"
    shutil.copytree(H24 / "ufs_src", ufs_src)
    shutil.copytree(H24 / "ufs_ar", ufs_ar)

    sdam_p = ufs_src / "EldenSdamRecovery.inc"
    sdam = sdam_p.read_text(encoding="utf-8")
    old_hold = 'eldenSdamLog("\\nELDEN_RECOVERY DEADLINE_HOLD: RAM Data or processor qualification lost\\n");'
    new_hold = 'eldenSdamLog("\\nELDEN_RECOVERY DEADLINE_HOLD: data store or processor qualification lost\\n");'
    old_arm = 'snprintf(line,sizeof(line),"\\nELDEN_RECOVERY DEADLINE_ARMED session=%s seconds=%u RAM-only; independent of USB\\n",gEldenSdam.session,seconds);'
    new_arm = 'snprintf(line,sizeof(line),"\\nELDEN_RECOVERY DEADLINE_ARMED session=%s seconds=%u persistent-safe; independent of USB\\n",gEldenSdam.session,seconds);'
    if old_hold not in sdam or old_arm not in sdam:
        raise RuntimeError("expected deadline log markers not found in h24 EldenSdamRecovery.inc")
    if "elden_data_rpc_ready()" not in sdam:
        raise RuntimeError("h24 EldenSdamRecovery.inc missing elden_data_rpc_ready() check")
    sdam = sdam.replace(old_hold, new_hold, 1).replace(old_arm, new_arm, 1)
    sdam_p.write_text(sdam, encoding="utf-8")

    ncap = json.loads((BASE_NATIVE / "capture.json").read_text(encoding="utf-8"))
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text(encoding="utf-8"))
    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov = json.loads((H24 / "ShengUfs.overlay.json").read_text(encoding="utf-8"))
    ufs_files = {p.name: str(p) for p in ufs_src.iterdir() if p.is_file()}
    rewrite_overlay(ufs_ov, ufs_files)
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov), encoding="utf-8")

    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue/upstream"),
        "-I", str(WORKTREE / "drivers/EldenUfsIdle"),
        "-I", str(WORKTREE / "drivers/EldenUfsWait"),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-I", str(WORKTREE / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WORKTREE / "scripts/driver-patches"),
        "-I", str(WORKTREE / "drivers/EldenUsbXdci"),
        "-I", str(WORKTREE / "drivers"),
        "-I", str(WORKTREE / "package"),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
        "-fwarn-stack-size=512",
    ] + ufs_cmd[ins_ufs:]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    print("[1/3] Compiling ShengUfs.o...", flush=True)
    subprocess.run(ufs_cmd, cwd=str(ufs_cwd), env=env, check=True)
    print("[2/3] Checking 0 FP/SIMD & __mod_init_func...", flush=True)
    assert_zero_fp_simd(new_ufs_obj)
    if mod_init_size(new_ufs_obj) != mod_init_size(H24 / "ShengUfs.o"):
        raise RuntimeError("ShengUfs.o __mod_init_func size changed!")
    obj_bytes = new_ufs_obj.read_bytes()
    for marker in (b"persistent-safe; independent of USB", b"data store or processor qualification lost", b"elden-ufs-readv"):
        if marker not in obj_bytes:
            raise RuntimeError(f"missing expected marker in ShengUfs.o: {marker!r}")

    shutil.copy2(new_ufs_obj, ufs_ar / "ShengUfs.o")
    lib_out = ufs_ar / "libShengUfs.a"
    lib_out.unlink(missing_ok=True)
    members = sorted(p.name for p in ufs_ar.glob("*.o"))
    print("[3/3] Archiving libShengUfs.a...", flush=True)
    subprocess.run([str(LLVM_AR), "--format=darwin", "rcs", str(lib_out), *members], cwd=str(ufs_ar), env=env, check=True)
    result = {
        "shengufs_obj": str(new_ufs_obj),
        "shengufs_sha256": hashlib.sha256(obj_bytes).hexdigest(),
        "lib_out": str(lib_out),
        "lib_size": lib_out.stat().st_size,
        "lib_sha256": hashlib.sha256(lib_out.read_bytes()).hexdigest(),
        "zero_fp_simd": True,
        "mod_init_unchanged": True,
        "persistent_safe_deadline": True,
    }
    (OUT / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
