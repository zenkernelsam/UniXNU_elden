#!/usr/bin/env python3
"""EFP-B1 isolated kernel relink/prelink driver (WSL, no device writes).

Takes the verified H26b/h26 link inputs as the parent, recompiles only
vm_apple_protect.c and bsd_init.c after applying the EFP-G4 patches, compiles
EldenFairPlayKernel.c with EFP enabled, then relinks and prelinks into a new
output directory. No existing H26b/H27 artifact is overwritten.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
HIP = Path(os.environ.get("EFP_PARENT_HIP", "/root/elden-r86-work/stage7-fullstack-h26b-110g"))
H26 = Path("/root/elden-r86-work/stage7-fullstack-h26-110g")
STAGE6 = Path("/root/elden-r86-work/stage6-r2/kernel")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
PRELINK_TOOL = Path("/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool")
RESULT_JSON = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu/build/results.json")
XNU_SRC = Path("/root/xnu-tree-outside")
OUT = Path(os.environ.get("EFP_OUT", "/root/elden-r86-work/efp-b1-20261219-r7"))

def run(cmd, cwd=None, env=None):
    print("+", " ".join(str(x) for x in cmd)[:400], flush=True)
    return subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None, env=env, check=True)

def main():
    if OUT.exists():
        raise SystemExit(f"refusing to overwrite existing output dir: {OUT}")
    for p in (HIP, H26, STAGE6, ORIG_KC, RESULT_JSON, XNU_SRC):
        if not p.exists():
            raise SystemExit(f"missing required input: {p}")
    OUT.mkdir(parents=True)
    (OUT / "src").mkdir()
    (OUT / "obj").mkdir()
    (OUT / "include" / "dev").mkdir(parents=True)

    # Copy and patch the two source files.
    clean_tree = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/cpu-guard-20261111/tree")
    source_files = {
        "osfmk/vm/vm_apple_protect.c": XNU_SRC / "osfmk/vm/vm_apple_protect.c",
        "bsd/kern/bsd_init.c": clean_tree / ".cache/xnu-work/bsd/kern/bsd_init.c",
    }
    for dst_rel, src_path in source_files.items():
        dst = OUT / "src" / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst)
    run(["patch", "-p1", "-d", str(OUT / "src"), "-i", str(REPO / "patches/xnu/elden-fairplay/01-vm-apple-protect-kern-memory-error.patch")])
    run(["patch", "-p1", "-d", str(OUT / "src"), "-i", str(REPO / "patches/xnu/elden-fairplay/02-bsd-init-elden-fairplay.patch")])
    shutil.copy2(REPO / "patches/xnu/elden-fairplay/EldenFairPlay.h", OUT / "include/dev/EldenFairPlay.h")
    shutil.copy2(REPO / "patches/xnu/elden-fairplay/EldenFairPlayCore.h", OUT / "include/dev/EldenFairPlayCore.h")

    # The original cc1 commands use a VFS overlay for the virtual /Users/...
    # build tree. clang-24 asserts when that overlay is rewritten, so rewrite
    # the include/ignorelist prefixes to the physical project-records tree
    # instead, map the two sources to our patched copies, and drop -ivfsoverlay.
    virtual_tree = "/Users/ciscohe/Desktop/UniXNU_elden/research/cpu-guard-20261111/tree"
    physical_tree = "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/cpu-guard-20261111/tree"
    patched_sources = {
        virtual_tree + "/.cache/xnu-work/osfmk/vm/vm_apple_protect.c": OUT / "src/osfmk/vm/vm_apple_protect.c",
        virtual_tree + "/.cache/xnu-work/bsd/kern/bsd_init.c": OUT / "src/bsd/kern/bsd_init.c",
    }
    results = json.loads(RESULT_JSON.read_text(encoding="utf-8"))
    objs = {}
    for key, src_name in (("264", "vm_apple_protect.c"), ("564", "bsd_init.c")):
        raw_cmd = list(results[key]["command"])
        cmd = []
        i = 0
        while i < len(raw_cmd):
            arg = raw_cmd[i]
            if arg == "-ivfsoverlay":
                i += 2
                continue
            if arg in patched_sources:
                arg = str(patched_sources[arg])
            elif isinstance(arg, str):
                arg = arg.replace(virtual_tree, physical_tree)
            cmd.append(arg)
            i += 1
        out_obj = OUT / "obj" / f"{key}-{Path(src_name).stem}.o"
        # Replace output after -o.
        for i, arg in enumerate(cmd):
            if arg == "-o" and i + 1 < len(cmd):
                cmd[i + 1] = str(out_obj)
        if key == "564":
            # Make dev/EldenFairPlay.h resolvable for the new include.
            cmd += ["-I", str(OUT / "include")]
        meta_dir = Path(physical_tree) / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837" / ("osfmk" if key == "264" else "bsd") / "DEVELOPMENT"
        cmd += ["-I", str(meta_dir)]
        run(cmd, cwd=OUT)
        if not out_obj.exists():
            raise SystemExit(f"compile did not produce {out_obj}")
        objs[key] = out_obj
        print(f"[PASS] compiled {src_name} -> {out_obj} ({out_obj.stat().st_size} B)")

    # Compile EldenFairPlayKernel.c with the same XNU-10063 template as WP1.
    spec = importlib.util.spec_from_file_location("efp_host_test", REPO / "scripts/kernel/test_elden_fairplay_host.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    efp_src = REPO / "patches/xnu/elden-fairplay/EldenFairPlayKernel.c"
    efp_obj = OUT / "obj/EldenFairPlayKernel.o"
    efp_cmd = mod.build_xnu_bsd_cmd(efp_src, efp_obj, ["-DELDEN_FAIRPLAY_ENABLED=1"])
    bsd_cwd = mod.XNU_BUILD_BASE / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"
    run(efp_cmd, cwd=bsd_cwd)
    if not efp_obj.exists():
        raise SystemExit("EldenFairPlayKernel.o was not produced")
    print(f"[PASS] compiled EldenFairPlayKernel.c -> {efp_obj} ({efp_obj.stat().st_size} B)")

    # Build a new link command/filelist from H26b, replacing the two objects
    # and appending the EFP object.
    lc = json.loads((HIP / "link_cmd.json").read_text(encoding="utf-8"))
    ufs_override = os.environ.get("EFP_SHENGUFS_LIB", "").strip()
    new_lc = []
    skip = False
    saw_df = False
    for a in lc:
        if skip:
            skip = False
            continue
        if a == "-o":
            new_lc += ["-o", str(OUT / "native.macho")]
            skip = True
        elif a == "-filelist":
            new_lc += ["-filelist", str(OUT / "link.filelist")]
            skip = True
            saw_df = True
        elif ufs_override and a.endswith("/libShengUfs.a") and a.startswith("-Wl,-force_load,"):
            new_lc.append(f"-Wl,-force_load,{ufs_override}")
        else:
            new_lc.append(a)
    if not saw_df:
        raise SystemExit("link_cmd had no -filelist")
    fl_path = (HIP / "link.filelist") if (HIP / "link.filelist").exists() else (H26 / "link.filelist")
    src_fl = fl_path.read_text(encoding="utf-8").splitlines()
    out_fl = []
    replaced = {"264": 0, "564": 0}
    ke_override = os.environ.get("EFP_KERNEXEC_OBJ")
    if ke_override:
        replaced["kern_exec"] = 0
    for line in src_fl:
        if not line.strip():
            continue
        if line.endswith("/264-attempt1.o"):
            out_fl.append(str(objs["264"]))
            replaced["264"] += 1
        elif line.endswith("/564-attempt1.o"):
            out_fl.append(str(objs["564"]))
            replaced["564"] += 1
        elif ke_override and line.endswith("/kern_exec.o"):
            out_fl.append(ke_override)
            replaced["kern_exec"] += 1
        else:
            out_fl.append(line)
    expected = {"264": 1, "564": 1}
    if ke_override:
        expected["kern_exec"] = 1
    if replaced != expected:
        raise SystemExit(f"unexpected replacement count in link.filelist: {replaced}")
    out_fl.append(str(efp_obj))
    if ke_override:
        c321_src = REPO / "drivers/EldenAppleIdCompat/EldenCompatInject.c"
        c321_obj = OUT / "obj/EldenCompatC321.o"
        run([
            "/opt/unixnu-linux/llvm/bin/clang",
            "-target", "arm64-apple-ios17.0.0",
            "-ffreestanding", "-fno-builtin", "-fno-common", "-mgeneral-regs-only",
            "-O2", "-c", str(c321_src), "-o", str(c321_obj),
            "-I", str(REPO / "drivers/EldenAppleIdCompat"),
            "-Delden_compat_library_for_path=elden_compat_library_for_path_c321",
            "-Delden_compat_library_for_path_v2=elden_compat_library_for_path_v2_c321",
            "-Delden_compat_is_appstore_container=elden_compat_is_appstore_container_c321",
            "-Delden_compat_apply_amfi_dyld_flags=elden_compat_apply_amfi_dyld_flags_c321",
            "-Delden_vfs_strip_fencrypted_open_mode=elden_vfs_strip_fencrypted_open_mode_c321",
        ], cwd=OUT)
        out_fl.append(str(c321_obj))
        print(f"[PASS] compiled C3-21 -> {c321_obj} ({c321_obj.stat().st_size} B)")
    (OUT / "link.filelist").write_text("\n".join(out_fl) + "\n", encoding="utf-8")
    (OUT / "link_cmd.json").write_text(json.dumps(new_lc, indent=2), encoding="utf-8")
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    run(new_lc, cwd=OUT, env=env)
    if not (OUT / "native.macho").exists():
        raise SystemExit("relink did not produce native.macho")
    print(f"[PASS] relink -> {OUT/'native.macho'} ({(OUT/'native.macho').stat().st_size} B)")

    # Prelink using the same plan as H26b.
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text(encoding="utf-8"))["prelink"]
    k_macho = OUT / "kernel.macho"
    pre = [sys.executable, str(PRELINK_TOOL / "emit_prelink.py"), "--kernel", str(OUT / "native.macho"), "--prelinked", str(ORIG_KC), "--slide=" + str(orig_meta["slide"]), "--output", str(k_macho)]
    roots = list(plan["roots"])
    if os.environ.get("EFP_PRELINK_EUSB") == "1":
        for extra in ("com.apple.iokit.IOUSBDeviceFamily", "com.apple.driver.AppleUSBXDCI", "com.apple.driver.AppleUSBDeviceMux"):
            if extra not in roots:
                roots.append(extra)
    for n in roots:
        pre += ["--root", n]
    for n in plan.get("early-security-initializers", plan.get("early_security_initializers", [])):
        pre += ["--early-security-init", n]
    run(pre, cwd=OUT, env=env)
    if not k_macho.exists():
        raise SystemExit("prelink did not produce kernel.macho")
    print(f"[PASS] prelink -> {k_macho} ({k_macho.stat().st_size} B)")
    print(f"OUT={OUT}")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        cmd = exc.cmd if isinstance(exc.cmd, list) else str(exc.cmd).split()
        print(f"[FAIL] command exited {exc.returncode}: {' '.join(map(str, cmd))[:240]}", file=sys.stderr)
        raise SystemExit(exc.returncode)
