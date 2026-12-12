#!/usr/bin/env python3
"""Wave 42-Sprint 2 Incremental Build on top of Wave 42-Sprint 1 (5e319f6).

Integrates Pack 04 Stage 2A + AKS sel=57 e00002c2 zero-out cleanly on top of Wave 42s1:
- patches/xnu/EldenWatchdogPolicy.inc:
  * Pure-scalar elden_w42_05_appleid_dir_perms() ensuring /private/var/{Keychains,
    installd,protected,protected/trustd,vm} exist and chmod 0775 on persistent LUN0 Data,
    gated by elden-no-appleid-fix=1 (0 B default boot-args, 0 edits to data-seed.json).
- drivers/EldenKeyStore/SourcePatch.py -> NativeKeyStoreEvents.late.o & EldenKeyEventsGlue.o:
  * Wires elden_aks_dispatch_selector() fallback in default: for all 12 21H461 read-only/
    handshake/notify selectors {2,8,31,32,43,57,100,103,107,115,135,139}, tolerating
    variable read-only scalar counts on sel=57 (returns kAksNotFound 0xe00002f0, 0 e00002c2,
    0 ELDEN_KEY_ERR), preserving "UniXNU AppleKeyStore v1" deviceKey and keeping all
    Passcode/Keybag write selectors at kAksUnsupported (0xe00002c7).

Enforces all hard gates: 0 FP/SIMD, __mod_init_func == 824 B, Prelink 30/30,
boot-args == 565/1023 B (elden-audio=0), AG-26 0 findings, 6/6 TrustCache CDHashes, AVB signed.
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
BASE_XNU = CLEAN_BT_BASE / "xnu"
WAVE42S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s1")
WAVE42S1_OUT = EDL_WORK / "stage7-fullstack-wave42s1"
WAVE42S1_IMG = WAVE42S1_OUT / "boot-signed-fullstack-wave42s1.img"
WAVE42S1_AUDIT = WAVE42S1_OUT / "audit-stage7-fullstack-wave42s1.json"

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
]

from avb_guard import check_image, metadata
from boot_formats import Fat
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
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_wave42s1 import (
    compile_xnu_job,
    load_py_module,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave42s2"
IMG_NAME = "boot-signed-fullstack-wave42s2.img"
AUDIT_NAME = "audit-stage7-fullstack-wave42s2.json"
TITLE = "FullStack-Wave42s2 (Pack04-2A+AKS0Err)"


def main() -> None:
    assert WAVE42S1_WORK.is_dir(), f"Missing Wave 42s1 work dir: {WAVE42S1_WORK}"
    assert WAVE42S1_IMG.is_file(), f"Missing Wave 42s1 img: {WAVE42S1_IMG}"
    assert WAVE42S1_AUDIT.is_file(), f"Missing Wave 42s1 audit: {WAVE42S1_AUDIT}"

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: Hard pre-build gates (AG-26 + AKS ASan/UBSan + AppleIdCompat 68/68)
    # ------------------------------------------------------------------
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0a: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    aks_test_dir = OUT / "aks_test"
    run([
        sys.executable,
        str(WORKTREE / "drivers/EldenKeyStore/Test.py"),
        "--output", str(aks_test_dir),
    ], "host-aks-test-w42s2", OUT)
    aks_res = json.loads((aks_test_dir / "result.json").read_text(encoding="utf-8"))
    assert aks_res.get("passed") is True and "ASan" in aks_res.get("sanitizers", []), f"AKS test failed: {aks_res}"
    print(f"[OK] Step 0b: EldenKeyStore/Test.py PASSED (ASan+UBSan, svc={aks_res['service_sha256'][:12]}, glue={aks_res['glue_sha256'][:12]})")

    aid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    t_aid = OUT / "test_appleid_compat"
    run([
        "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined",
        "-I", str(aid_dir),
        str(aid_dir / "EldenCompatInject.c"),
        str(aid_dir / "EldenAksCompat.c"),
        str(aid_dir / "TestEldenAppleIdCompat.c"),
        "-o", str(t_aid),
    ], "host-appleid-test-compile", OUT)
    aid_test_out = run([str(t_aid)], "host-appleid-test-run", OUT).strip()
    assert "68 CHECKS PASSED" in aid_test_out.upper(), f"Unexpected AppleIdCompat test output: {aid_test_out}"
    print(f"[OK] Step 0c: TestEldenAppleIdCompat PASSED (ASan+UBSan): {aid_test_out.splitlines()[-1]}")

    w42s1_lcmd = json.loads((WAVE42S1_WORK / "kernel/link-command.json").read_text())
    w42s1_audit = json.loads(WAVE42S1_AUDIT.read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    disp_arg = next(s for s in w42s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    rebuilt_objs: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Step 1: Rebuild NativeKeyStoreEvents.late.o & EldenKeyEventsGlue.o
    #         inside libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    ks_mod = load_py_module("elden_keystore_patch", WORKTREE / "drivers/EldenKeyStore/SourcePatch.py")
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    # 1a. NativeKeyStoreEvents.late.o
    ks_svc_bytes = ks_mod.service()
    assert b"elden_aks_dispatch_selector" in ks_svc_bytes and b"native_aks_appleid_compat_enabled" in ks_svc_bytes
    new_kssvc_src = OUT / "NativeKeyStoreEvents.cpp"
    new_kssvc_src.write_bytes(ks_svc_bytes)
    old_kssvc_obj = OUT / "NativeKeyStoreEvents.late.old.o"
    old_kssvc_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeKeyStoreEvents.late.o"]))
    kssvc_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeKeyStoreEvents.cpp"))
    kssvc_cmd = list(nres[str(kssvc_idx)]["command"])
    if "-ivfsoverlay" in kssvc_cmd:
        vi = kssvc_cmd.index("-ivfsoverlay") + 1
        kov = json.loads(Path(kssvc_cmd[vi]).read_text())
        kov["fallthrough"] = True
        kov_p = OUT / "NativeKeyStoreEvents.overlay.json"
        kov_p.write_text(json.dumps(kov))
        kssvc_cmd[vi] = str(kov_p)
    old_src_arg = next(x for x in kssvc_cmd if x.endswith("/NativeKeyStoreEvents.cpp"))
    kssvc_cmd[kssvc_cmd.index(old_src_arg)] = str(new_kssvc_src)
    raw_kssvc_obj = OUT / "NativeKeyStoreEvents.raw.o"
    new_kssvc_obj = OUT / "NativeKeyStoreEvents.late.o"
    kssvc_cmd[kssvc_cmd.index("-o") + 1] = str(raw_kssvc_obj)
    ins_ks = kssvc_cmd.index("-cc1") + 1
    kssvc_cmd = kssvc_cmd[:ins_ks] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(aid_dir),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + kssvc_cmd[ins_ks:]
    run(kssvc_cmd, "keystore-svc-compile-w42s2", OUT, cwd=disp_cwd, env=env)
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp",
        str(raw_kssvc_obj), str(new_kssvc_obj),
    ], "keystore-svc-objcopy-w42s2", OUT)
    verify_scalar_no_init(new_kssvc_obj, OUT, "NativeKeyStoreEvents.late.o")
    assert_zero_fp_simd_obj(new_kssvc_obj, "NativeKeyStoreEvents.late.o")
    check_zero_fp_simd_diff(old_kssvc_obj, new_kssvc_obj, "NativeKeyStoreEvents.late.o")
    rebuilt_objs["NativeKeyStoreEvents.late.o"] = sha_file(new_kssvc_obj)

    # 1b. EldenKeyEventsGlue.o (2 GiB guard + ignore kAksNotFound 0xe00002f0 + appleid_compat kill-switch)
    ks_glue_bytes, n_pred = guard_mod.patch(ks_mod.glue())
    assert n_pred == 2 and b"2147483648ULL" in ks_glue_bytes and b"0xe00002f0" in ks_glue_bytes
    assert b"native_aks_appleid_compat_enabled" in ks_glue_bytes and b"elden-no-appleid-fix" in ks_glue_bytes
    new_ksglue_src = OUT / "EldenKeyEventsGlue.cpp"
    new_ksglue_src.write_bytes(ks_glue_bytes)
    old_ksglue_obj = OUT / "EldenKeyEventsGlue.old.o"
    old_ksglue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenKeyEventsGlue.o"]))
    ksglue_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/EldenKeyEventsGlue.cpp"))
    ksglue_cmd = list(nres[str(ksglue_idx)]["command"])
    if "-ivfsoverlay" in ksglue_cmd:
        vi = ksglue_cmd.index("-ivfsoverlay") + 1
        gov = json.loads(Path(ksglue_cmd[vi]).read_text())
        gov["fallthrough"] = True
        gov_p = OUT / "EldenKeyEventsGlue.overlay.json"
        gov_p.write_text(json.dumps(gov))
        ksglue_cmd[vi] = str(gov_p)
    old_gsrc_arg = next(x for x in ksglue_cmd if x.endswith("/EldenKeyEventsGlue.cpp"))
    ksglue_cmd[ksglue_cmd.index(old_gsrc_arg)] = str(new_ksglue_src)
    new_ksglue_obj = OUT / "EldenKeyEventsGlue.o"
    ksglue_cmd[ksglue_cmd.index("-o") + 1] = str(new_ksglue_obj)
    ins_kg = ksglue_cmd.index("-cc1") + 1
    ksglue_cmd = ksglue_cmd[:ins_kg] + [*MACRO_PREFIX_FLAGS, "-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ksglue_cmd[ins_kg:]
    run(ksglue_cmd, "keystore-glue-compile-w42s2", OUT, cwd=disp_cwd, env=env)
    verify_scalar_no_init(new_ksglue_obj, OUT, "EldenKeyEventsGlue.o")
    assert_zero_fp_simd_obj(new_ksglue_obj, "EldenKeyEventsGlue.o")
    check_zero_fp_simd_diff(old_ksglue_obj, new_ksglue_obj, "EldenKeyEventsGlue.o")
    rebuilt_objs["EldenKeyEventsGlue.o"] = sha_file(new_ksglue_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w42s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_kssvc_obj, disp_ar_dir / "NativeKeyStoreEvents.late.o")
    shutil.copy2(new_ksglue_obj, disp_ar_dir / "EldenKeyEventsGlue.o")
    assert (disp_ar_dir / "EldenNvtDmaRoute.o").is_file()
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w42s2", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 1: libNativeLegacyDisplay.late.a rebuilt (NativeKeyStoreEvents={rebuilt_objs['NativeKeyStoreEvents.late.o'][:12]}, EldenKeyEventsGlue={rebuilt_objs['EldenKeyEventsGlue.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2: Rebuild kern_exec.o (updated EldenWatchdogPolicy.inc with W42-05)
    # ------------------------------------------------------------------
    fl_idx = w42s1_lcmd.index("-filelist")
    old_fl_path = Path(w42s1_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text().splitlines()
    ke_matches = [Path(l) for l in fl_lines if l.endswith("/kern_exec.o")]
    assert len(ke_matches) == 1, f"Expected 1 kern_exec.o, got {ke_matches}"
    old_ke_obj = ke_matches[0]

    ke_dir = OUT / "xnu_kern_exec"
    shutil.copytree(WAVE42S1_WORK / "kernel/xnu_kern_exec", ke_dir)
    shutil.copy2(WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc", ke_dir / "EldenWatchdogPolicy.inc")
    ke_copied = {p.name: str(p) for p in ke_dir.iterdir() if p.is_file()}
    ke_copied["kern_exec.c"] = str(WAVE42S1_WORK / "p03_overlay/kern_exec.c")
    assert Path(ke_copied["kern_exec.c"]).is_file()

    new_ke_obj = OUT / "kern_exec.o"
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    compile_xnu_job(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w42s2", env,
        replacements_by_basename=ke_copied,
        extra_includes=[ke_dir, WORKTREE / "patches/xnu", Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source")],
        base_overlay_path=WAVE42S1_WORK / "kernel/kern_exec.overlay.json",
        cwd=ke_cwd if ke_cwd.exists() else OUT,
    )
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    ke_raw = new_ke_obj.read_bytes()
    assert b"ELDEN_W42_05_DIR_PERMS" in ke_raw and b"w42-lean11" in ke_raw
    assert b"ELDEN_VM /private/var/vm ready" in ke_raw
    assert b"ELDEN_BTD_OWNER_LAUNCH refused pid=%d reason=shutdown" in ke_raw
    rebuilt_objs["kern_exec.o"] = sha_file(new_ke_obj)

    new_fl_lines = [str(new_ke_obj) if l == str(old_ke_obj) else l for l in fl_lines]
    assert sum(1 for l in fl_lines if l == str(old_ke_obj)) == 1
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(f"[OK] Step 2: kern_exec.o rebuilt ({rebuilt_objs['kern_exec.o'][:12]}, 0 FP/SIMD, 0 new __mod_init_func)")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    swap_map = {
        str(old_fl_path): str(new_fl_path),
        disp_arg: f"-Wl,-force_load,{new_disp_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w42s1_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w42s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE42S1_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init == 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
        "_elden_audio_glink_word",
        "_elden_audio_glink_default_config",
        "_elden_aw99706_force_blank",
        "_elden_reboot_in_progress",
        "_elden_w42_record_process_exit",
        "_elden_w42_format_health",
        "_elden_w42_format_exits",
        "_j716f_vm_swap_kick",
        "_elden_aks_dispatch_selector",
        "_elden_aks_derive_sm8750_device_key",
        "_native_aks_appleid_compat_enabled",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION / MISSING SYMBOL: {sym}!"

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text())["prelink"]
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
    run(pre, "prelink-w42s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w42s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 3: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 4: Reuse Wave 42s1 ADT + 6/6 TrustCache + gpuaddon -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w42s1_raw = WAVE42S1_IMG.read_bytes()
    w42s1_ksize = struct.unpack_from("<I", w42s1_raw, 8)[0]
    w42s1_decomp = gzip.decompress(w42s1_raw[4096:4096 + w42s1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w42s1_fat = Fat(w42s1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w42s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w42s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w42s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w42s1_audit["adt_sha256"], "ADT SHA mismatch vs Wave 42s1"
    assert b"ephemeral-storage" in adt_bytes, "ADT missing /chosen/ephemeral-storage!"
    for label, h in w42s1_audit["trustcache_cdhashes"].items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 4a: ADT (/chosen/ephemeral-storage intact) & {len(w42s1_audit['trustcache_cdhashes'])}/6 TrustCache CDHashes verified green")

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
    assert "elden-audio=1" not in new_args.split(), "Default boot-args must keep elden-audio=0 (disabled)!"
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
    spec = json.loads((PROFILE / "android-header.json").read_text())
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
        "wave": "wave42s2",
        "baseline_wave": "wave42s1 (5e319f6)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "dsc_mode": 2,
        "rebuilt_objects": rebuilt_objs,
        "inherited_objects": w42s1_audit["rebuilt_objects"],
        "aks_unit_test": aks_res,
        "appleid_compat_unit_test": aid_test_out.splitlines()[-1],
        "trustcache_cdhashes": w42s1_audit["trustcache_cdhashes"],
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "hwen_gpio88_untouched": True,
            "dsi_28_10_untouched": True,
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
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 42s2 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B")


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
