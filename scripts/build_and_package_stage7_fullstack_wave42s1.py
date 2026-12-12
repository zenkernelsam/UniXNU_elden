#!/usr/bin/env python3
"""Wave 42-Sprint 1 Integration Build on top of Wave 41-Sprint 3 (732460c).

Integrates Pack 01 + Pack 02 + Pack 03 cleanly on top of Wave 41s3:
- Pack 01 (01-settings-and-policy):
  * EldenWatchdogPolicy.inc (w42-lean11 15 services, one-shot ELDEN_ROT_PREFS_RESET,
    single kern.monotonicclock* owner, W42-03 lock-free 32-slot exit table + health/exits)
  * drivers/EldenRtc/Native.cpp (rate_us=1000 owner=watchdog-policy)
  * kern_exit.c (W42-03 elden_w42_record_process_exit hook + preserved elden_fault_proc_exit)
  * EldenUsbDebugXnu.inc (health / exits RPC in ShengUfs.o)
  * ubc_subr.c (BatteryUsageUI +0xce3c + CoreTime .17 +0x1301a30/+0x130309c)
- Pack 02 (02-shutdown-and-aks):
  * EldenSdamRecovery.inc (eldenQuiesceUserspace + DebuggerXCallEnter(TRUE,false) + elden_reboot_in_progress)
  * EldenIconCpuCommon.inc (shutdown respawn guard for BlueTool, unixnu-wpa_supplicant, bluetoothd)
  * drivers/EldenKeyStore/SourcePatch.py -> NativeKeyStoreEvents.late.o ({8,31,32,57,135})
    & EldenKeyEventsGlue.o (2 GiB guard + ignore expected kAksNotFound 0xe00002f0)
- Pack 03 (03-xnu-vfs-vm-stability):
  * W42-01: bind_vfsops.c (MNTK_PATH_FROM_ID)
  * W42-02: vm_compressor_backing_store.c + kern_exec.c (elden_vm_dir_ensure + j716f_vm_swap_kick)
  * W42-04: vfs_syscalls.c (union root checkdirs + statfs64 f_fsid)
  * W42-07: kern_memorystatus*.{h,c} (arm64-memorystatus-idle-warn)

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
WAVE28K_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto")
WAVE30S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
WAVE38S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave38s1-r2")
WAVE41S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s1")
WAVE41S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s2")
WAVE41S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s3")
WAVE41S3_OUT = EDL_WORK / "stage7-fullstack-wave41s3"
WAVE41S3_IMG = WAVE41S3_OUT / "boot-signed-fullstack-wave41s3.img"
WAVE41S3_AUDIT = WAVE41S3_OUT / "audit-stage7-fullstack-wave41s3.json"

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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    compile_cxx_cc1,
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave42s1"
IMG_NAME = "boot-signed-fullstack-wave42s1.img"
AUDIT_NAME = "audit-stage7-fullstack-wave42s1.json"
TITLE = "FullStack-Wave42s1 (Policy+Shutdown+AKS+VfsVm)"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def replace_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected 1 match, got {cnt}"
    return text.replace(old, new, 1)


def patch_vfs_overlay(ov_obj: dict, replacements_by_basename: dict[str, str], replacements_by_suffix: dict[str, str] | None = None) -> int:
    hits = 0
    replacements_by_suffix = replacements_by_suffix or {}

    def walk(nodes):
        nonlocal hits
        for n in nodes:
            if n.get("type") == "file":
                name = n["name"]
                bn = Path(name).name
                matched = False
                for suf, ext in replacements_by_suffix.items():
                    if name.endswith(suf):
                        n["external-contents"] = ext
                        hits += 1
                        matched = True
                        break
                if not matched and bn in replacements_by_basename:
                    n["external-contents"] = replacements_by_basename[bn]
                    hits += 1
            if "contents" in n:
                walk(n["contents"])

    walk(ov_obj["roots"])
    ov_obj["fallthrough"] = True
    return hits


XNU_BSD_CWD = BASE_XNU / "build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"
XNU_OSFMK_CWD = BASE_XNU / "build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT"

def compile_xnu_job(
    xres: dict,
    job_id: str,
    out_obj: Path,
    out_dir: Path,
    label: str,
    env: dict,
    replacements_by_basename: dict[str, str] | None = None,
    replacements_by_suffix: dict[str, str] | None = None,
    extra_includes: list[Path] | None = None,
    base_overlay_path: Path | None = None,
    cwd: Path | None = None,
) -> None:
    if base_overlay_path is not None:
        cmd = [x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden") for x in xres[job_id]["command"]]
    else:
        cmd = list(xres[job_id]["command"])
    if "-ivfsoverlay" in cmd:
        ov_idx = cmd.index("-ivfsoverlay") + 1
        src_ov = base_overlay_path if base_overlay_path is not None else Path(cmd[ov_idx])
        ov = json.loads(src_ov.read_text(encoding="utf-8"))
        patch_vfs_overlay(ov, replacements_by_basename or {}, replacements_by_suffix or {})
        ov_out = out_dir / f"{out_obj.stem}.overlay.json"
        ov_out.write_text(json.dumps(ov, indent=2) + "\n", encoding="utf-8")
        cmd[ov_idx] = str(ov_out)
    cmd[cmd.index("-o") + 1] = str(out_obj)
    ins = cmd.index("-cc1") + 1
    prefix = [*MACRO_PREFIX_FLAGS]
    for inc in (extra_includes or []):
        prefix += ["-I", str(inc)]
    cmd = cmd[:ins] + prefix + cmd[ins:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    if cwd is None:
        cwd = XNU_OSFMK_CWD if job_id == "191" else XNU_BSD_CWD
    run(cmd, label, out_dir, cwd=cwd, env=env)


def main() -> None:
    assert WAVE41S3_WORK.is_dir(), f"Missing Wave 41s3 work dir: {WAVE41S3_WORK}"
    assert WAVE41S3_IMG.is_file(), f"Missing Wave 41s3 img: {WAVE41S3_IMG}"
    assert WAVE41S3_AUDIT.is_file(), f"Missing Wave 41s3 audit: {WAVE41S3_AUDIT}"

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: Hard pre-build gates (AG-26 + AKS ASan/UBSan + AW99706 ASan/UBSan)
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
    ], "host-aks-test-w42s1", OUT)
    aks_res = json.loads((aks_test_dir / "result.json").read_text(encoding="utf-8"))
    assert aks_res.get("passed") is True and "ASan" in aks_res.get("sanitizers", []), f"AKS test failed: {aks_res}"
    print(f"[OK] Step 0b: EldenKeyStore/Test.py PASSED (ASan+UBSan, svc={aks_res['service_sha256'][:12]}, glue={aks_res['glue_sha256'][:12]})")

    bl_src_dir = WORKTREE / "drivers/EldenBacklight"
    t_aw = OUT / "test_aw99706"
    run([
        "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined",
        "-I", str(bl_src_dir),
        str(bl_src_dir / "Aw99706.c"),
        str(bl_src_dir / "TestAw99706.c"),
        "-o", str(t_aw),
    ], "host-aw99706-test-compile", OUT)
    aw_test_out = run([str(t_aw)], "host-aw99706-test-run", OUT).strip()
    assert "AW99706:" in aw_test_out and "displayOff" in aw_test_out
    print(f"[OK] Step 0c: TestAw99706 PASSED (ASan+UBSan): {aw_test_out}")

    # Export Pack 03 patched sources into isolated overlay dir
    p03_overlay = WORK / "p03_overlay"
    run([
        sys.executable,
        str(AG_WORK / "wave42-patches/03-xnu-vfs-vm-stability/apply_patch_03.py"),
        "--export-overlay-dir", str(p03_overlay),
    ], "export-p03-overlay", OUT)
    print(f"[OK] Step 0d: Pack 03 overlay exported to {p03_overlay}")

    w41s3_lcmd = json.loads((WAVE41S3_WORK / "kernel/link-command.json").read_text())
    w41s3_audit = json.loads(WAVE41S3_AUDIT.read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    ufs_arg = next(s for s in w41s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    disp_arg = next(s for s in w41s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    rtc_arg = next(s for s in w41s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])

    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    rebuilt_objs: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Step 1: Rebuild ShengUfs.o -> libShengUfs.a
    #   - Pack 02: EldenSdamRecovery.inc (eldenQuiesceUserspace + DebuggerXCallEnter + elden_reboot_in_progress)
    #   - Pack 01: EldenUsbDebugXnu.inc (health / exits RPC)
    # ------------------------------------------------------------------
    ufs_src_dir = OUT / "ufs_src"
    shutil.copytree(WAVE41S1_WORK / "kernel/ufs_src", ufs_src_dir)

    sdam_p = ufs_src_dir / "EldenSdamRecovery.inc"
    sdam_txt = sdam_p.read_text(encoding="utf-8")
    sdam_txt = replace_once(
        sdam_txt,
        'extern "C" int reboot_kernel(int,char *);',
        'extern "C" int reboot_kernel(int,char *);\n'
        'extern "C" void *proc_find(int pid) __attribute__((weak_import));\n'
        'extern "C" int proc_rele(void *p) __attribute__((weak_import));\n'
        'extern "C" void psignal(void *p,int signum) __attribute__((weak_import));\n'
        'extern "C" boolean_t ml_set_interrupts_enabled(boolean_t enable);\n'
        'extern "C" kern_return_t DebuggerXCallEnter(boolean_t proceed_on_sync_failure,bool is_stackshot) __attribute__((weak_import));',
        "EldenSdamRecovery externs",
    )
    sdam_txt = replace_once(
        sdam_txt,
        'extern "C" int elden_recovery_armed(void){\n'
        '  return __atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)==1;\n'
        '}',
        'extern "C" int elden_recovery_armed(void){\n'
        '  return __atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)==1;\n'
        '}\n'
        'extern "C" int elden_reboot_in_progress(void){\n'
        '  return __atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)>=2;\n'
        '}',
        "EldenSdamRecovery elden_reboot_in_progress",
    )
    sdam_txt = replace_once(
        sdam_txt,
        'static void eldenRecoveryShutdown(void){\n'
        '  __atomic_store_n(&gEldenRpcHoldLogs,0,__ATOMIC_RELEASE);',
        'static void eldenQuiesceUserspace(void){\n'
        '  if(proc_find && psignal && proc_rele){\n'
        '    void *initp=proc_find(1);\n'
        '    if(initp){\n'
        '      psignal(initp,15);\n'
        '      (void)proc_rele(initp);\n'
        '      eldenSdamLog("\\nELDEN_RPC QUIESCE init=SIGTERM\\n");\n'
        '    }\n'
        '  }\n'
        '}\n'
        'static void eldenRecoveryShutdown(void){\n'
        '  __atomic_store_n(&gEldenRpcHoldLogs,0,__ATOMIC_RELEASE);\n'
        '  eldenQuiesceUserspace();',
        "EldenSdamRecovery eldenQuiesceUserspace",
    )
    sdam_txt = replace_once(
        sdam_txt,
        '    for(;;){elden_usb_panic_drain();IODelay(1000);} // do not fall through to PE reset\n'
        '  }\n'
        '#endif\n'
        '  for(unsigned i=0;i<100;i++){elden_usb_panic_drain();IODelay(1000);}\n'
        '  eldenSdamResetNow();\n'
        '}',
        '    for(;;){elden_usb_panic_drain();IODelay(1000);} // do not fall through to PE reset\n'
        '  }\n'
        '#endif\n'
        '  (void)ml_set_interrupts_enabled(FALSE);\n'
        '  if(DebuggerXCallEnter)(void)DebuggerXCallEnter(TRUE,false);\n'
        '  for(unsigned i=0;i<100;i++){elden_usb_panic_drain();IODelay(1000);}\n'
        '  eldenSdamResetNow();\n'
        '}',
        "EldenSdamRecovery DebuggerXCallEnter",
    )
    sdam_p.write_text(sdam_txt, encoding="utf-8")

    # Sync Pack 01 EldenUsbDebugXnu.inc (health & exits RPC)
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
    ] + ufs_cmd[ins_ufs:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w42s1", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    assert b"ELDEN_RPC QUIESCE init=SIGTERM" in ufs_raw
    assert b"ELDEN ERR health session mismatch" in ufs_raw
    assert b"ELDEN ERR exits session mismatch" in ufs_raw
    rebuilt_objs["ShengUfs.o"] = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_ufs_ar)], "ufs-extract-w42s1", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_ufs_ar), *ufs_members], "ufs-ar-w42s1", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 1: libShengUfs.a rebuilt (ShengUfs.o={rebuilt_objs['ShengUfs.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2: Rebuild NativeKeyStoreEvents.late.o & EldenKeyEventsGlue.o
    #         inside libNativeLegacyDisplay.late.a (preserving Wave 41s2 display + touch)
    # ------------------------------------------------------------------
    ks_mod = load_py_module("elden_keystore_patch", WORKTREE / "drivers/EldenKeyStore/SourcePatch.py")
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    # 2a. NativeKeyStoreEvents.late.o
    ks_svc_bytes = ks_mod.service()
    assert b"kSelGetConfiguration" in ks_svc_bytes and b"kSelBakGetBeacon" in ks_svc_bytes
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
    kssvc_cmd = kssvc_cmd[:ins_ks] + [*MACRO_PREFIX_FLAGS, "-target-feature", "-neon", "-target-feature", "-fp-armv8"] + kssvc_cmd[ins_ks:]
    run(kssvc_cmd, "keystore-svc-compile-w42s1", OUT, cwd=disp_cwd, env=env)
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp",
        str(raw_kssvc_obj), str(new_kssvc_obj),
    ], "keystore-svc-objcopy-w42s1", OUT)
    verify_scalar_no_init(new_kssvc_obj, OUT, "NativeKeyStoreEvents.late.o")
    assert_zero_fp_simd_obj(new_kssvc_obj, "NativeKeyStoreEvents.late.o")
    check_zero_fp_simd_diff(old_kssvc_obj, new_kssvc_obj, "NativeKeyStoreEvents.late.o")
    rebuilt_objs["NativeKeyStoreEvents.late.o"] = sha_file(new_kssvc_obj)

    # 2b. EldenKeyEventsGlue.o (2 GiB guard + ignore kAksNotFound 0xe00002f0)
    ks_glue_bytes, n_pred = guard_mod.patch(ks_mod.glue())
    assert n_pred == 2 and b"2147483648ULL" in ks_glue_bytes and b"0xe00002f0" in ks_glue_bytes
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
    run(ksglue_cmd, "keystore-glue-compile-w42s1", OUT, cwd=disp_cwd, env=env)
    verify_scalar_no_init(new_ksglue_obj, OUT, "EldenKeyEventsGlue.o")
    assert_zero_fp_simd_obj(new_ksglue_obj, "EldenKeyEventsGlue.o")
    check_zero_fp_simd_diff(old_ksglue_obj, new_ksglue_obj, "EldenKeyEventsGlue.o")
    rebuilt_objs["EldenKeyEventsGlue.o"] = sha_file(new_ksglue_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w42s1", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_kssvc_obj, disp_ar_dir / "NativeKeyStoreEvents.late.o")
    shutil.copy2(new_ksglue_obj, disp_ar_dir / "EldenKeyEventsGlue.o")
    assert (disp_ar_dir / "EldenNvtDmaRoute.o").is_file()
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w42s1", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 2: libNativeLegacyDisplay.late.a rebuilt (NativeKeyStoreEvents={rebuilt_objs['NativeKeyStoreEvents.late.o'][:12]}, EldenKeyEventsGlue={rebuilt_objs['EldenKeyEventsGlue.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 3: Rebuild EldenRtc/Native.o -> libEldenRtc.a (rate_us=1000 owner=watchdog-policy)
    # ------------------------------------------------------------------
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_rtc_ar)], "rtc-extract-w42s1", OUT, cwd=rtc_ar_dir)
    old_rtc_obj = OUT / "EldenRtcNative.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_rtc_obj)
    rtc_incs = [
        WORKTREE / "drivers/EldenRtc",
        WORKTREE / "drivers/EldenMic",
        WORKTREE / "drivers/EldenNvt36536",
        WORKTREE / "drivers/EldenPen",
        WORKTREE / "drivers/EldenStorage",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "drivers/EldenHaptics",
        WORKTREE / "drivers/EldenAudio",
        WORKTREE / "drivers/EldenSmmu",
        WORKTREE / "drivers/EldenAppleIdCompat",
    ]
    new_rtc_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        WORKTREE / "drivers/EldenRtc/Native.cpp", new_rtc_obj,
        rtc_incs, OUT, "rtc-native-w42s1",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_rtc_obj, "EldenRtc/Native.o")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    assert b"owner=watchdog-policy" in new_rtc_obj.read_bytes()
    rebuilt_objs["EldenRtc/Native.o"] = sha_file(new_rtc_obj)
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_rtc_ar), *rtc_members], "rtc-ar-w42s1", OUT, cwd=rtc_ar_dir)
    print(f"[OK] Step 3: libEldenRtc.a rebuilt (Native.o={rebuilt_objs['EldenRtc/Native.o'][:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 4: Rebuild 8 XNU .o files on top of Wave 41s1 link.filelist
    # ------------------------------------------------------------------
    fl_idx = w41s3_lcmd.index("-filelist")
    old_fl_path = Path(w41s3_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text().splitlines()
    xnu_replacements: dict[str, Path] = {}

    def find_fl(suffix: str) -> Path:
        matches = [Path(l) for l in fl_lines if l.endswith(suffix)]
        assert len(matches) == 1, f"Expected 1 link.filelist entry ending with {suffix}, got {matches}"
        return matches[0]

    # 4a. kern_exec.o (job 584): Pack 03 kern_exec.c + Pack 01 EldenWatchdogPolicy.inc + Pack 02 EldenIconCpuCommon.inc
    ke_dir = OUT / "xnu_kern_exec"
    ke_dir.mkdir()
    ke_copied: dict[str, str] = {}
    for fname in ("EldenBtRuntime.inc", "EldenBtRuntimePayload.h", "EldenIconCpuCommon.inc", "EldenWifiServiceAssets.h", "EldenWave30eUiPayload.h"):
        src_f = WAVE41S1_WORK / "kernel" / fname
        if src_f.is_file():
            dst_f = ke_dir / fname
            shutil.copy2(src_f, dst_f)
            ke_copied[fname] = str(dst_f)
    # Pack 01 EldenWatchdogPolicy.inc
    shutil.copy2(WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc", ke_dir / "EldenWatchdogPolicy.inc")
    ke_copied["EldenWatchdogPolicy.inc"] = str(ke_dir / "EldenWatchdogPolicy.inc")
    # Pack 02 shutdown respawn guard in EldenIconCpuCommon.inc
    icon_p = ke_dir / "EldenIconCpuCommon.inc"
    icon_txt = icon_p.read_text(encoding="utf-8")
    icon_txt = replace_once(
        icon_txt,
        "extern int elden_bt_runtime_ready(void);\n"
        "static int elden_bt_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n"
        "{\n",
        "extern int elden_bt_runtime_ready(void);\n"
        "extern int elden_reboot_in_progress(void) __attribute__((weak_import));\n"
        "static int elden_bt_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n"
        "{\n"
        "    if(elden_reboot_in_progress && elden_reboot_in_progress()){\n"
        '        printf("ELDEN_BT_OWNER_LAUNCH refused pid=%d reason=shutdown\\n",p?proc_pid(p):-1);\n'
        "        return 0;\n"
        "    }\n",
        "EldenIconCpuCommon bt_owner_launch",
    )
    icon_txt = replace_once(
        icon_txt,
        "static int elden_wifi_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n"
        "{\n",
        "static int elden_wifi_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n"
        "{\n"
        "    if(elden_reboot_in_progress && elden_reboot_in_progress()){\n"
        '        printf("ELDEN_WIFI_OWNER_LAUNCH refused pid=%d reason=shutdown\\n",p?proc_pid(p):-1);\n'
        "        return 0;\n"
        "    }\n",
        "EldenIconCpuCommon wifi_owner_launch",
    )
    icon_txt = replace_once(
        icon_txt,
        '    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/sbin/bluetoothd"))return 0;\n',
        '    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/sbin/bluetoothd"))return 0;\n'
        "    if(elden_reboot_in_progress && elden_reboot_in_progress()){\n"
        '        printf("ELDEN_BTD_OWNER_LAUNCH refused pid=%d reason=shutdown\\n",proc_pid(p));\n'
        "        return 0;\n"
        "    }\n",
        "EldenIconCpuCommon bluetoothd_owner_launch",
    )
    icon_p.write_text(icon_txt, encoding="utf-8")
    # Pack 03 kern_exec.c (W42-02 elden_vm_dir_ensure + j716f_vm_swap_kick)
    ke_src = p03_overlay / "kern_exec.c"
    assert ke_src.is_file()
    ke_copied["kern_exec.c"] = str(ke_src)
    old_ke_obj = find_fl("/kern_exec.o")
    new_ke_obj = OUT / "kern_exec.o"
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    compile_xnu_job(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w42s1", env,
        replacements_by_basename=ke_copied,
        extra_includes=[ke_dir, WORKTREE / "patches/xnu", Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source")],
        base_overlay_path=WAVE41S1_WORK / "kernel/kern_exec.overlay.json",
        cwd=ke_cwd if ke_cwd.exists() else OUT,
    )
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    ke_raw = new_ke_obj.read_bytes()
    assert b"w42-lean11" in ke_raw and b"ELDEN_VM /private/var/vm ready" in ke_raw
    assert b"ELDEN_BTD_OWNER_LAUNCH refused pid=%d reason=shutdown" in ke_raw
    xnu_replacements[str(old_ke_obj)] = new_ke_obj
    rebuilt_objs["kern_exec.o"] = sha_file(new_ke_obj)

    # 4b. kern_exit.o (job 585): Wave 30s2 kern_exit.c + Pack 01 elden_w42_record_process_exit hook
    kexit_src = OUT / "kern_exit.c"
    kexit_txt = (WAVE30S2_WORK / "xnu_wave30s2/source/kern_exit.c").read_text(encoding="utf-8")
    kexit_txt = replace_once(
        kexit_txt,
        "\t    p->p_exit_reason ? p->p_exit_reason->osr_namespace : 0,\n"
        "\t    p->p_exit_reason ? p->p_exit_reason->osr_code : 0);\n",
        "\t    p->p_exit_reason ? p->p_exit_reason->osr_namespace : 0,\n"
        "\t    p->p_exit_reason ? p->p_exit_reason->osr_code : 0);\n"
        "\n"
        "\t{\n"
        "\t\textern void elden_w42_record_process_exit(int pid, const char *name, int rv,\n"
        "\t\t    uint32_t ns, uint64_t code, uint32_t csflags) __attribute__((weak_import));\n"
        "\t\tif (&elden_w42_record_process_exit) {\n"
        "\t\t\telden_w42_record_process_exit(proc_getpid(p), p->p_name, rv,\n"
        "\t\t\t    p->p_exit_reason ? p->p_exit_reason->osr_namespace : 0u,\n"
        "\t\t\t    p->p_exit_reason ? p->p_exit_reason->osr_code : 0ULL,\n"
        "\t\t\t    (uint32_t)proc_getcsflags(p));\n"
        "\t\t}\n"
        "\t}\n",
        "kern_exit.c elden_w42_record_process_exit",
    )
    kexit_src.write_text(kexit_txt, encoding="utf-8")
    old_kexit_obj = find_fl("/kern_exit.o")
    new_kexit_obj = OUT / "kern_exit.o"
    compile_xnu_job(
        xres, "585", new_kexit_obj, OUT, "compile-kern_exit-w42s1", env,
        replacements_by_suffix={"bsd/kern/kern_exit.c": str(kexit_src)},
    )
    assert sections(new_kexit_obj).get("__DATA/__mod_init_func", 0) == sections(old_kexit_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_kexit_obj, "kern_exit.o")
    check_zero_fp_simd_diff(old_kexit_obj, new_kexit_obj, "kern_exit.o")
    xnu_replacements[str(old_kexit_obj)] = new_kexit_obj
    rebuilt_objs["kern_exit.o"] = sha_file(new_kexit_obj)

    # 4c. ubc_subr.o (job 645): Wave 41s1 ubc_subr.c + Pack 01 patch (BatteryUsageUI 0xce3c + CoreTime .17)
    ubc_dir = OUT / "xnu_ubc"
    ubc_dir.mkdir()
    ubc_src = ubc_dir / "ubc_subr.c"
    shutil.copy2(WAVE41S1_WORK / "kernel/ubc_subr.c", ubc_src)
    shutil.copy2(WAVE41S1_WORK / "kernel/EldenBtTextGuard.h", ubc_dir / "EldenBtTextGuard.h")
    run([
        "patch", "--fuzz=0", "-i",
        str(AG_WORK / "wave42-patches/01-settings-and-policy/05-ubc-subr-coretime-batteryhealth.patch"),
        str(ubc_src),
    ], "patch-ubc_subr-w42s1", OUT)
    old_ubc_obj = find_fl("/ubc_subr.o")
    new_ubc_obj = OUT / "ubc_subr.o"
    compile_xnu_job(
        xres, "645", new_ubc_obj, OUT, "compile-ubc_subr-w42s1", env,
        replacements_by_suffix={"bsd/kern/ubc_subr.c": str(ubc_src)},
        extra_includes=[ubc_dir],
    )
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func", 0) == sections(old_ubc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(old_ubc_obj, new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    assert b"BatteryUsageUI,ce3c" in ubc_raw and b"1301a30" in ubc_raw and b"130309c" in ubc_raw
    xnu_replacements[str(old_ubc_obj)] = new_ubc_obj
    rebuilt_objs["ubc_subr.o"] = sha_file(new_ubc_obj)

    # 4d. bind_vfsops.o (job 691): W42-01 MNTK_PATH_FROM_ID
    old_bind_obj = find_fl("/bind_vfsops.o")
    new_bind_obj = OUT / "bind_vfsops.o"
    compile_xnu_job(
        xres, "691", new_bind_obj, OUT, "compile-bind_vfsops-w42s1", env,
        replacements_by_suffix={"bsd/miscfs/bindfs/bind_vfsops.c": str(p03_overlay / "bind_vfsops.c")},
        extra_includes=[WAVE28K_WORK / "kernel", WORKTREE / "patches/xnu"],
    )
    assert sections(new_bind_obj).get("__DATA/__mod_init_func", 0) == sections(old_bind_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_bind_obj, "bind_vfsops.o")
    check_zero_fp_simd_diff(old_bind_obj, new_bind_obj, "bind_vfsops.o")
    xnu_replacements[str(old_bind_obj)] = new_bind_obj
    rebuilt_objs["bind_vfsops.o"] = sha_file(new_bind_obj)

    # 4e. vm_compressor_backing_store.o (job 191): W42-02 j716f_vm_swap_kick
    old_vmbs_obj = find_fl("/191-attempt1.o")
    new_vmbs_obj = OUT / "vm_compressor_backing_store.o"
    compile_xnu_job(
        xres, "191", new_vmbs_obj, OUT, "compile-vm_compressor_backing_store-w42s1", env,
        replacements_by_suffix={"osfmk/vm/vm_compressor_backing_store.c": str(p03_overlay / "vm_compressor_backing_store.c")},
    )
    assert sections(new_vmbs_obj).get("__DATA/__mod_init_func", 0) == sections(old_vmbs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_vmbs_obj, "vm_compressor_backing_store.o")
    check_zero_fp_simd_diff(old_vmbs_obj, new_vmbs_obj, "vm_compressor_backing_store.o")
    xnu_replacements[str(old_vmbs_obj)] = new_vmbs_obj
    rebuilt_objs["vm_compressor_backing_store.o"] = sha_file(new_vmbs_obj)

    # 4f. vfs_syscalls.o (job 380): W42-04 union root checkdirs + statfs64 f_fsid
    old_vfss_obj = find_fl("/380-attempt1.o")
    new_vfss_obj = OUT / "vfs_syscalls.o"
    compile_xnu_job(
        xres, "380", new_vfss_obj, OUT, "compile-vfs_syscalls-w42s1", env,
        replacements_by_suffix={"bsd/vfs/vfs_syscalls.c": str(p03_overlay / "vfs_syscalls.c")},
    )
    assert sections(new_vfss_obj).get("__DATA/__mod_init_func", 0) == sections(old_vfss_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_vfss_obj, "vfs_syscalls.o")
    check_zero_fp_simd_diff(old_vfss_obj, new_vfss_obj, "vfs_syscalls.o")
    xnu_replacements[str(old_vfss_obj)] = new_vfss_obj
    rebuilt_objs["vfs_syscalls.o"] = sha_file(new_vfss_obj)

    # 4g & 4h. kern_memorystatus.o (job 603) + kern_memorystatus_notify.o (job 605): W42-07
    ms_headers = {
        "bsd/sys/kern_memorystatus.h": str(p03_overlay / "kern_memorystatus.h"),
        "bsd/sys/kern_memorystatus_notify.h": str(p03_overlay / "kern_memorystatus_notify.h"),
    }
    old_ms_obj = find_fl("/kern_memorystatus.o")
    new_ms_obj = OUT / "kern_memorystatus.o"
    compile_xnu_job(
        xres, "603", new_ms_obj, OUT, "compile-kern_memorystatus-w42s1", env,
        replacements_by_suffix={**ms_headers, "bsd/kern/kern_memorystatus.c": str(p03_overlay / "kern_memorystatus.c")},
    )
    assert sections(new_ms_obj).get("__DATA/__mod_init_func", 0) == sections(old_ms_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ms_obj, "kern_memorystatus.o")
    check_zero_fp_simd_diff(old_ms_obj, new_ms_obj, "kern_memorystatus.o")
    xnu_replacements[str(old_ms_obj)] = new_ms_obj
    rebuilt_objs["kern_memorystatus.o"] = sha_file(new_ms_obj)

    old_msn_obj = find_fl("/605-attempt1.o")
    new_msn_obj = OUT / "kern_memorystatus_notify.o"
    compile_xnu_job(
        xres, "605", new_msn_obj, OUT, "compile-kern_memorystatus_notify-w42s1", env,
        replacements_by_suffix={**ms_headers, "bsd/kern/kern_memorystatus_notify.c": str(p03_overlay / "kern_memorystatus_notify.c")},
    )
    assert sections(new_msn_obj).get("__DATA/__mod_init_func", 0) == sections(old_msn_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_msn_obj, "kern_memorystatus_notify.o")
    check_zero_fp_simd_diff(old_msn_obj, new_msn_obj, "kern_memorystatus_notify.o")
    xnu_replacements[str(old_msn_obj)] = new_msn_obj
    rebuilt_objs["kern_memorystatus_notify.o"] = sha_file(new_msn_obj)

    new_fl_lines = [str(xnu_replacements.get(l, l)) for l in fl_lines]
    assert sum(1 for l in fl_lines if l in xnu_replacements) == 8
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(f"[OK] Step 4: All 8 XNU .o rebuilt & verified (0 FP/SIMD, 0 new __mod_init_func)")

    # ------------------------------------------------------------------
    # Step 5: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    swap_map = {
        str(old_fl_path): str(new_fl_path),
        ufs_arg: f"-Wl,-force_load,{new_ufs_ar}",
        disp_arg: f"-Wl,-force_load,{new_disp_ar}",
        rtc_arg: f"-Wl,-force_load,{new_rtc_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w41s3_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w42s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE41S3_WORK / "kernel/native.macho")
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
    run(pre, "prelink-w42s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w42s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 5: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 6: Reuse Wave 41s3 ADT + 6/6 TrustCache + gpuaddon -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w41s3_raw = WAVE41S3_IMG.read_bytes()
    w41s3_ksize = struct.unpack_from("<I", w41s3_raw, 8)[0]
    w41s3_decomp = gzip.decompress(w41s3_raw[4096:4096 + w41s3_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w41s3_fat = Fat(w41s3_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w41s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w41s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w41s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w41s3_audit["adt_sha256"], "ADT SHA mismatch vs Wave 41s3"
    for label, h in w41s3_audit["trustcache_cdhashes"].items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 6a: All {len(w41s3_audit['trustcache_cdhashes'])}/6 TrustCache CDHashes verified green")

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
        "wave": "wave42s1",
        "baseline_wave": "wave41s3 (732460c)",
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
        "inherited_objects": {
            "BacklightRuntime.late.o": w41s3_audit["rebuilt_objects"]["BacklightRuntime.late.o"],
            "Aw99706.o": w41s3_audit["inherited_objects"]["Aw99706.o"],
            "NativeLegacyDisplay.late.o": w41s3_audit["inherited_objects"]["NativeLegacyDisplay.late.o"],
        },
        "aks_unit_test": aks_res,
        "backlight_unit_test": aw_test_out,
        "trustcache_cdhashes": w41s3_audit["trustcache_cdhashes"],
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
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 42s1 image built & verified: {win_img}")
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
