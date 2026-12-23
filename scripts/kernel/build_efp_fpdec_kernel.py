#!/usr/bin/env python3
"""Build a kern_exec.o with an embedded root launchd job for fpdec_y700.

Starts from the H26 patched ke_bsd_dir (which already embeds appregd), adds a
new root LaunchDaemon that runs /private/var/mobile/fpdec_y700 status at load,
re-signs the detached launchd cache, and recompiles kern_exec.o with the same
compile_xnu_job path used by H26. Purely offline; no device operations.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import plistlib
import re
import shutil
import sys
from pathlib import Path

ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/y700-fairplay-pager-spike")
WORK = Path(os.environ.get("EFP_FPDEC_WORK", "/root/elden-r86-work/efp-fpdec-rootjob-r8"))
H26_WORK = Path("/root/elden-r86-work/stage7-fullstack-h26-110g")
H26_KE = H26_WORK / "ke_bsd_dir"
CONTROL = os.environ.get("EFP_FPDEC_CONTROL") == "1"
JOB_TEST = os.environ.get("EFP_JOB_TEST") == "1"
GATE3_REGISTER = os.environ.get("EFP_GATE3_REGISTER") == "1"
GATE3_EXEC = os.environ.get("EFP_GATE3_EXEC") == "1"
GATE4_DAEMON = os.environ.get("EFP_GATE4_DAEMON") == "1"
SYNC_APPS = os.environ.get("EFP_SYNC_APPS") == "1"
FPDEC_CDHASH_HEX = os.environ.get("EFP_FPDEC_CDHASH", "b18e1be232a11df4f02e64478dbc21e6ea795a58")
FAIRPLAYD_CDHASH_HEX = os.environ.get("EFP_FAIRPLAYD_CDHASH", "0cbefbc4bd2d3b6a07ff92b25c6e276a801a332a")
H18D_110G = Path("/root/elden-r86-work/stage7-fullstack-h18d-110g")
CORE1 = Path("/root/elden-r86-work/UniXNU_elden/lab/wifi-service-owner-v175-20261116/core1")
JOB_KEY = "/System/Library/LaunchDaemons/org.unixnu.elden.fairplayd.plist" if GATE4_DAEMON else "/System/Library/LaunchDaemons/org.unixnu.elden.fpdec-test.plist"
JOB_LABEL = "org.unixnu.elden.fairplayd" if GATE4_DAEMON else "org.unixnu.elden.fpdec-test"
SIGN_IDENT = "org.unixnu.elden.p2.wireless.launchd-cache"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def extract_c_arr(txt: str, name: str):
    m = re.search(rf"(?:static\s+)?const\s+uint8_t\s+{name}\s*\[\s*\d*\s*\]\s*=\s*\{{([^}}]+)\}};", txt, re.S)
    if not m:
        raise RuntimeError(f"missing array {name}")
    return bytes(int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]+|\d+", m.group(1))), m.start(), m.end()


def replace_c_arr(txt: str, name: str, data: bytes) -> str:
    m = re.search(rf"(?:static\s+)?const\s+uint8_t\s+{name}\s*\[\s*\d*\s*\]\s*=\s*\{{[^}}]+\}};", txt, re.S)
    if not m:
        raise RuntimeError(f"missing array {name}")
    lines = [f"static const uint8_t {name}[{len(data)}] = {{"]
    for i in range(0, len(data), 16):
        lines.append("    " + ",".join(f"0x{b:02x}" for b in data[i:i + 16]) + ",")
    lines.append("};")
    return txt[:m.start()] + "\n".join(lines) + txt[m.end():]


def main() -> int:
    if WORK.exists():
        raise SystemExit(f"refusing to overwrite existing work dir: {WORK}")
    for p in (H26_KE, H18D_110G / "kern_exec_base.overlay.json", CORE1):
        if not p.exists():
            raise SystemExit(f"missing required input: {p}")
    WORK.mkdir(parents=True)
    ke_dir = WORK / "ke_bsd_dir"
    shutil.copytree(H26_KE, ke_dir)
    # FP-05 / C3-21: Overlay sandbox-hygiene hardened EldenCompatInject into ke_bsd_dir
    # (zero DYLD_INSERT_LIBRARIES leak + MNT_RDONLY check for third-party apps).
    aid_dir = Path(__file__).resolve().parents[2] / "drivers" / "EldenAppleIdCompat"
    for fname in ("EldenCompatInject.h", "EldenCompatInjectKernel.inc"):
        src_f = aid_dir / fname
        if src_f.is_file():
            shutil.copy2(src_f, ke_dir / fname)
    if not CONTROL and not JOB_TEST:
        icc = ke_dir / "EldenIconCpuCommon.inc"
        icc_txt = icc.read_text("utf-8")
        old_probe = (
            '    const int is_probe=!strcmp(path,"/usr/libexec/adrenoprobed");\n'
            '    const int is_appregd=!strcmp(path,"/usr/libexec/elden-appregd");\n'
            '    if(!is_probe && !is_appregd)return 0;'
        )
        new_probe = (
            '    const int is_probe=!strcmp(path,"/usr/libexec/adrenoprobed");\n'
            '    const int is_appregd=!strcmp(path,"/usr/libexec/elden-appregd");\n'
            '    const int is_fpdec=!strcmp(path,"/usr/libexec/fpdec_y700");\n'
            + ('    const int is_fairplayd=!strcmp(path,"/usr/libexec/elden-fairplayd");\n'
               '    if(!is_probe && !is_appregd && !is_fpdec && !is_fairplayd)return 0;' if GATE4_DAEMON
               else '    if(!is_probe && !is_appregd && !is_fpdec)return 0;')
        )
        if old_probe not in icc_txt:
            raise RuntimeError("whitelist probe anchor not found")
        icc_txt = icc_txt.replace(old_probe, new_probe, 1)
        expected_fpdec = ",".join(f"0x{b:02x}" for b in bytes.fromhex(FPDEC_CDHASH_HEX))
        expected_fpd = ",".join(f"0x{b:02x}" for b in bytes.fromhex(FAIRPLAYD_CDHASH_HEX))
        old_expected = '    static const unsigned char expected_appregd[20]={0x0f,0x46,0x19,0x7d,0xd6,0xf2,0x41,0xe6,0x33,0xf6,0x39,0xe3,0x26,0xcf,0xea,0x10,0x4f,0xa4,0x90,0xae};'
        if old_expected not in icc_txt:
            raise RuntimeError("expected_appregd anchor not found")
        extra_expected = f"\n    static const unsigned char expected_fpdec[20]={{{expected_fpdec}}};"
        if GATE4_DAEMON:
            extra_expected += f"\n    static const unsigned char expected_fairplayd[20]={{{expected_fpd}}};"
        icc_txt = icc_txt.replace(old_expected, old_expected + extra_expected, 1)
        old_check = '    if(is_appregd && memcmp(actual,expected_appregd,sizeof(expected_appregd)))return 0;'
        if old_check not in icc_txt:
            raise RuntimeError("appregd memcmp anchor not found")
        extra_check = '\n    if(is_fpdec && memcmp(actual,expected_fpdec,sizeof(expected_fpdec)))return 0;'
        if GATE4_DAEMON:
            extra_check += '\n    if(is_fairplayd && memcmp(actual,expected_fairplayd,sizeof(expected_fairplayd)))return 0;'
        icc_txt = icc_txt.replace(old_check, old_check + extra_check, 1)
        icc.write_text(icc_txt, encoding="utf-8")
        ke_c = ke_dir / "kern_exec.c"
        ke_txt = ke_c.read_text("utf-8")
        old_ke = '\t\tif (strcmp(exec_path, "/usr/libexec/elden-appregd") == 0) {'
        if old_ke not in ke_txt:
            raise RuntimeError("kern_exec telemetry anchor not found")
        insert = (
            '\t\tif (strcmp(exec_path, "/usr/libexec/fpdec_y700") == 0) {\n'
            '\t\t\tproc_t fp = current_proc();\n'
            '\t\t\tprintf("ELDEN_FPDEC_LAUNCH pid=%d\\n", fp ? proc_pid(fp) : -1);\n'
            '\t\t}\n'
        )
        if GATE4_DAEMON:
            insert += (
                '\t\tif (strcmp(exec_path, "/usr/libexec/elden-fairplayd") == 0) {\n'
                '\t\t\tproc_t fp = current_proc();\n'
                '\t\t\tprintf("ELDEN_FAIRPLAYD_LAUNCH pid=%d\\n", fp ? proc_pid(fp) : -1);\n'
                '\t\t}\n'
            )
        ke_txt = ke_txt.replace(old_ke, insert + old_ke, 1)
        ke_c.write_text(ke_txt, encoding="utf-8")

    sys.path[:0] = [str(ROOT / "drivers/EldenGpu"), str(ROOT / "scripts"), str(ROOT / "tools"), str(ROOT / "tools/device")]
    import Phase15LaunchSource as p15  # type: ignore
    from build_and_package_stage7_fullstack_wave42s1 import compile_xnu_job  # type: ignore
    from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import assert_zero_fp_simd_obj  # type: ignore
    from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import mod_init_size  # type: ignore

    wsa = ke_dir / "EldenWifiServiceAssets.h"
    txt = wsa.read_text("utf-8")
    old_cache, _, _ = extract_c_arr(txt, "elden_wifi_launch_cache")
    old_sig, _, _ = extract_c_arr(txt, "elden_wifi_launch_cache_signature")
    chk_sig, chk_cdh = p15.sign_detached_adhoc(old_cache, SIGN_IDENT)
    if chk_sig != old_sig:
        raise RuntimeError("base launchd cache signature mismatch")
    if CONTROL:
        new_cache, new_cdh, new_sig = old_cache, chk_cdh, old_sig
        print(f"[CONTROL] unchanged launchd cache {len(old_cache)} B cdhash={new_cdh}", flush=True)
    else:
        before = plistlib.loads(old_cache)
        if JOB_KEY in before.get("LaunchDaemons", {}):
            raise RuntimeError("fpdec job already exists in base cache")
        job = {
            "Label": JOB_LABEL,
            "ProgramArguments": ["/bin/sleep", "300"] if JOB_TEST else (
                ["/usr/libexec/elden-fairplayd", "sync-apps",
                 "--manifest", "/private/var/db/elden-fairplayd-manifest.json",
                 "--apps-root", "/private/var/containers/Bundle/Application",
                 "--data-root", "/private/var/mobile/Containers/Data/Application",
                 "--cred", "/usr/libexec/TestFlight.cred",
                 "--fpdec", "/usr/libexec/fpdec_y700",
                 "--dev", "/dev/elden_fp"] if (GATE4_DAEMON and SYNC_APPS) else (
                ["/usr/libexec/elden-fairplayd", "rebuild",
                 "--manifest", "/usr/libexec/fairplayd-manifest.json",
                 "--fpdec", "/usr/libexec/fpdec_y700",
                 "--dev", "/dev/elden_fp"] if GATE4_DAEMON else (
                ["/usr/libexec/fpdec_y700", "register-exec-status" if GATE3_EXEC else "register-status", "/usr/libexec/TestFlight.encrypted",
                 "/usr/libexec/TestFlight.sinf", "/usr/libexec/TestFlight.supf",
                 "/usr/libexec/TestFlight.cred", "--dev", "/dev/elden_fp"] if GATE3_REGISTER
                else ["/usr/libexec/fpdec_y700", "status"]))),
            "UserName": "root",
            "RunAtLoad": True,
            "ProcessType": "Background",
        }
        if GATE4_DAEMON and SYNC_APPS:
            job["WatchPaths"] = ["/private/var/containers/Bundle/Application"]
            job["ThrottleInterval"] = 5
        after = copy.deepcopy(before)
        after.setdefault("LaunchDaemons", {})[JOB_KEY] = job
        new_cache = plistlib.dumps(after, fmt=plistlib.FMT_BINARY)
        if len(new_cache) >= 1048576:
            raise RuntimeError(f"launchd cache too large: {len(new_cache)}")
        check = plistlib.loads(new_cache)
        if check["LaunchDaemons"].pop(JOB_KEY) != job or check != before:
            raise RuntimeError("launchd cache round-trip mismatch")
        new_sig, new_cdh = p15.sign_detached_adhoc(new_cache, SIGN_IDENT)
        txt = replace_c_arr(txt, "elden_wifi_launch_cache", new_cache)
        txt = replace_c_arr(txt, "elden_wifi_launch_cache_signature", new_sig)
        wsa.write_text(txt, encoding="utf-8")
        print(f"[PASS] launchd cache updated: {len(old_cache)} -> {len(new_cache)} B cdhash={new_cdh}", flush=True)

    results_raw = json.loads(Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json").read_text("utf-8"))
    results = results_raw["results"] if isinstance(results_raw, dict) and "results" in results_raw else results_raw
    xres = dict(results)
    entry = dict(results["584"])
    entry["command"] = [a for a in entry["command"] if not a.startswith("-fsanitize") and not a.startswith("-fno-sanitize")]
    xres["584"] = entry
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    env["PATH"] = "/root/llvm-20/bin:" + env.get("PATH", "")
    ke_obj = WORK / "kern_exec.o"
    replacements = {
        "kern_exec.c": str(ke_dir / "kern_exec.c"),
        "EldenWatchdogPolicy.inc": str(ke_dir / "EldenWatchdogPolicy.inc"),
        "EldenBtRuntime.inc": str(ke_dir / "EldenBtRuntime.inc"),
        "EldenIconCpuStage.inc": str(ke_dir / "EldenIconCpuStage.inc"),
        "EldenIconCpuCommon.inc": str(ke_dir / "EldenIconCpuCommon.inc"),
        "EldenWifiServiceAssets.h": str(wsa),
    }
    compile_xnu_job(
        xres, "584", ke_obj, WORK, "compile-kern_exec-fpdec", env,
        replacements_by_basename=replacements,
        extra_includes=[ke_dir, CORE1],
        base_overlay_path=H18D_110G / "kern_exec_base.overlay.json",
        cwd=Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"),
    )
    assert_zero_fp_simd_obj(ke_obj, "kern_exec.o")
    if mod_init_size(ke_obj) != 0:
        raise RuntimeError("kern_exec.o has unexpected mod_init size")
    data = ke_obj.read_bytes()
    tokens = [b"org.unixnu.elden.appregd", b".elden_ls_reseed_h26", b"ELDEN_APPREGD_LAUNCH"]
    if not CONTROL:
        tokens.insert(0, JOB_LABEL.encode())
    if not CONTROL and not JOB_TEST:
        tokens.append(b"ELDEN_FPDEC_LAUNCH")
    for token in tokens:
        if token not in data:
            raise RuntimeError(f"missing token in kern_exec.o: {token!r}")
    result = {
        "ke_obj": str(ke_obj),
        "ke_size": len(data),
        "ke_sha256": sha(data),
        "launchd_cache_bytes": len(new_cache),
        "launchd_cache_cdhash": new_cdh,
        "control": CONTROL,
        "job_key": None if CONTROL else JOB_KEY,
        "job_label": None if CONTROL else JOB_LABEL,
        "job_user": None if CONTROL else "root",
        "program_arguments": [] if CONTROL else job["ProgramArguments"],
        "device_operation": False,
    }
    (WORK / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"[PASS] built {ke_obj}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
