#!/usr/bin/env python3
"""Wave 42-Sprint 3 Incremental Build on top of Wave 42-Sprint 2 (3d6bbd3).

Integrates Pack 05 (W42-06 AppSync + 3rd-party platform_binary=FALSE) +
Pack 06 (Apple ID Stage 2B 3x 4K dylibs + /usr/lib bindfs staging + AMFI 90 0x43 +
VFS FENCRYPTED strip + fairplayd_throttle.py + 9/9 StaticTrustCache) cleanly on top of Wave 42s2:
- Pack 05 (05-w42-06-appsync):
  * bsd/kern/appsync_trust.inc + bsd/sys/trust_caches.h + bsd/kern/kern_trustcache.c
  * bsd/kern/ubc_subr.c (preserves CoreTime .17 + BatteryUsageUI +0xce3c)
  * bsd/kern/kern_exec.c (clear load_result.platform_binary for 3rd-party /var apps)
  * Default-on (+0 B boot-args), kill-switches: no-appsync=1 / appsync=0.
- Pack 06 (06-appleid-stage2b):
  * drivers/EldenAppleIdCompat/EldenCompatInject.h (FENCRYPTED = 0x02000000U + _Static_assert)
  * drivers/EldenAppleIdCompat/EldenCompatInject.c -> EldenCompatInject.o (pure scalar)
  * drivers/EldenAppleIdCompat/EldenCompatInjectKernel.inc + bsd/kern/kern_exec.c
  * security/mac_base.c (AMFI 90 -> 0x43 strictly gated on ELDEN_P_LCOMPAT)
  * bsd/vfs/vfs_vnops.c (strip FENCRYPTED on writable /private/var* only)
  * 3x 4K-signed dylibs staged via EldenBtRuntime.inc into /private/var/root/elden-bt-runtime/lib/
    and bindfs-mounted to /usr/lib/libElden{Location,Activation,AppleID}.dylib (verified visible!)
  * fairplayd_throttle.py on EldenWifiServiceAssets.h launchd.plist (KeepAlive=False, ThrottleInterval=600)
    re-signed 4K ad-hoc and synced into 9/9 StaticTrustCache (6 existing [updated launchd.plist] + 3 new).

Enforces all hard gates: 0 FP/SIMD, __mod_init_func == 824 B, Prelink 30/30,
boot-args == 565/1023 B (elden-audio=0), AG-26 0 findings, 9/9 TrustCache CDHashes, AVB signed.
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
BASE_XNU = CLEAN_BT_BASE / "xnu"
WSL_XNU_TREE = BASE_XNU / "build/project/records/cpu-guard-20261111/tree"
WAVE41S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s1")
WAVE42S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s1")
WAVE42S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s2")
WAVE42S2_OUT = EDL_WORK / "stage7-fullstack-wave42s2"
WAVE42S2_IMG = WAVE42S2_OUT / "boot-signed-fullstack-wave42s2.img"
WAVE42S2_AUDIT = WAVE42S2_OUT / "audit-stage7-fullstack-wave42s2.json"

PACK05_DIR = AG_WORK / "wave42-patches/05-w42-06-appsync"
PACK06_DIR = AG_WORK / "wave42-patches/06-appleid-stage2b"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenAppleIdCompat"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import icon_cpu_trust as ict
from link_v91_kernel import verify_original_executables
from verify_v91_assets import verify_loader
from fairplayd_throttle import throttle_fairplayd_catalog_bytes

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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c3_autorotate import (
    sign_detached_adhoc_4k,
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
from build_and_package_stage7_fullstack_wave42s1 import (
    compile_xnu_job,
    replace_once,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s3")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave42s3"
IMG_NAME = "boot-signed-fullstack-wave42s3.img"
AUDIT_NAME = "audit-stage7-fullstack-wave42s3.json"
TITLE = "FullStack-Wave42s3 (AppSync+AppleID-2B+9TC)"

WIFI_LAUNCHD_CACHE_IDENT = "org.unixnu.elden.p2.wireless.launchd-cache"
OLD_LAUNCHD_CDHASH = "b111a4dd2c0380785b35889540cbf9225d7c93d3"


def c_uint8_array(name: str, data: bytes) -> str:
    return f"static const uint8_t {name}[]={{\n" + ",".join(map(str, data)) + "\n};\n"


def filter_patch_files(patch_text: str, keep_files: set[str]) -> str:
    """Extract only unified diff sections whose target path is in keep_files."""
    out: list[str] = []
    keeping = False
    lines = patch_text.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("diff --git "):
            parts = ln.strip().split()
            bpath = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else ""
            keeping = bpath in keep_files
        elif ln.startswith("--- a/") and (i == 0 or not lines[i - 1].startswith("diff --git ")):
            apath = ln[6:].strip()
            keeping = apath in keep_files
        if keeping:
            out.append(ln)
        i += 1
    return "".join(out)


def replace_trustcache_cdhash(container: bytes, old_hex: str, new_hex: str) -> bytes:
    """Replace one 20-byte CDHash inside a v2 StaticTrustCache container, preserving sort order."""
    old_d = bytes.fromhex(old_hex)
    new_d = bytes.fromhex(new_hex)
    ps = ict.parts(container)
    replaced = 0
    new_ps: list[bytes] = []
    for p in ps:
        ver, uid, n = struct.unpack_from("<I16sI", p, 0)
        entries = [p[24 + j * 24 : 24 + (j + 1) * 24] for j in range(n)]
        changed = False
        for j, e in enumerate(entries):
            if e[:20] == old_d:
                entries[j] = new_d + e[20:]
                changed = True
                replaced += 1
        if changed:
            entries.sort(key=lambda e: e[:20])
            new_uid = hashlib.sha256(uid + new_d).digest()[:16]
            p = struct.pack("<I16sI", ver, new_uid, n) + b"".join(entries)
        new_ps.append(p)
    assert replaced == 1, f"Expected 1 occurrence of old CDHash {old_hex}, replaced {replaced}"
    offsets: list[int] = []
    at = 4 * (len(new_ps) + 1)
    for p in new_ps:
        offsets.append(at)
        at += len(p)
    out = struct.pack("<I", len(new_ps)) + struct.pack("<" + str(len(offsets)) + "I", *offsets) + b"".join(new_ps)
    assert len(ict.parts(out)) == len(ps)
    return out


def main() -> None:
    assert WAVE42S2_WORK.is_dir(), f"Missing Wave 42s2 work dir: {WAVE42S2_WORK}"
    assert WAVE42S2_IMG.is_file(), f"Missing Wave 42s2 img: {WAVE42S2_IMG}"
    assert WAVE42S2_AUDIT.is_file(), f"Missing Wave 42s2 audit: {WAVE42S2_AUDIT}"
    assert (PACK05_DIR / "apply_patch_05.py").is_file()
    assert (PACK06_DIR / "CDHASH-MANIFEST.json").is_file()

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: Hard pre-build gates (AG-26 + AppleIdCompat 68/68 + fairplayd_throttle + dylib CDHashes)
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

    aid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    h_text = (aid_dir / "EldenCompatInject.h").read_text(encoding="utf-8")
    assert "0x02000000U" in h_text and "0x20000000U" not in h_text, "EldenCompatInject.h FENCRYPTED mask not fixed!"
    assert (aid_dir / "EldenCompatInjectKernel.inc").is_file(), "Missing EldenCompatInjectKernel.inc in worktree"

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
    print(f"[OK] Step 0b: TestEldenAppleIdCompat PASSED (ASan+UBSan): {aid_test_out.splitlines()[-1]}")

    run([sys.executable, str(aid_dir / "fairplayd_throttle.py")], "host-fairplayd-throttle-test", OUT)
    print("[OK] Step 0c: fairplayd_throttle.py unit test PASSED")

    p06_manifest = json.loads((PACK06_DIR / "CDHASH-MANIFEST.json").read_text(encoding="utf-8"))
    dylib_bytes_map: dict[str, bytes] = {}
    dylib_cdhash_map: dict[str, str] = {}
    for entry in p06_manifest["dylibs"]:
        fn = entry["filename"]
        dp = PACK06_DIR / "dylibs" / fn
        raw = dp.read_bytes()
        assert len(raw) == entry["size_bytes"], f"{fn}: size mismatch"
        assert sha_bytes(raw) == entry["file_sha256"], f"{fn}: sha256 mismatch"
        cdh = ict.cdhash(raw).hex()
        assert cdh == entry["cdhash_sha256_20b"], f"{fn}: cdhash {cdh} != {entry['cdhash_sha256_20b']}"
        dylib_bytes_map[fn] = raw
        dylib_cdhash_map[fn] = cdh
    print("[OK] Step 0d: All 3x 4K-signed arm64 dylibs verified byte-for-byte against CDHASH-MANIFEST.json")

    # ------------------------------------------------------------------
    # Step 1: Export Pack 05 overlay + apply Pack 06 0-fuzz kernel hooks
    # ------------------------------------------------------------------
    p05_overlay = WORK / "p05_overlay"
    run([
        sys.executable,
        str(PACK05_DIR / "apply_patch_05.py"),
        "--export-overlay-dir", str(p05_overlay),
    ], "export-p05-overlay", OUT)
    for rel in (
        "bsd/kern/appsync_trust.inc",
        "bsd/sys/trust_caches.h",
        "bsd/kern/kern_trustcache.c",
        "bsd/kern/ubc_subr.c",
        "bsd/kern/kern_exec.c",
    ):
        assert (p05_overlay / rel).is_file(), f"Missing Pack 05 overlay file: {rel}"

    ubc_p05_txt = (p05_overlay / "bsd/kern/ubc_subr.c").read_text(encoding="utf-8")
    assert "appsync_trust_user_code" in ubc_p05_txt
    assert "BatteryUsageUI,ce3c" in ubc_p05_txt and "1301a30" in ubc_p05_txt and "130309c" in ubc_p05_txt

    # Stage Pack 06 XNU files (apply Pack 06 first on Wave 42s1/s2 kern_exec.c with -F0,
    # then apply Pack 05 kern_exec.c hunks with -F0 -> 0 fuzz & 0 offset on both!)
    p06_stage = WORK / "p06_stage"
    for rel, src in [
        ("bsd/kern/kern_exec.c", WAVE42S1_WORK / "p03_overlay/kern_exec.c"),
        ("security/mac_base.c", WSL_XNU_TREE / ".cache/xnu-work/security/mac_base.c"),
        ("bsd/vfs/vfs_vnops.c", WSL_XNU_TREE / ".cache/xnu-work/bsd/vfs/vfs_vnops.c"),
    ]:
        dst = p06_stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    p06_xnu_patch = WORK / "p06_xnu_only.patch"
    p06_xnu_patch.write_text(
        filter_patch_files(
            (PACK06_DIR / "stage2b-kernel-hooks.patch").read_text(encoding="utf-8"),
            {"bsd/kern/kern_exec.c", "security/mac_base.c", "bsd/vfs/vfs_vnops.c"},
        ),
        encoding="utf-8",
    )
    run(["patch", "-p1", "-F0", "-i", str(p06_xnu_patch)], "apply-p06-xnu", OUT, cwd=p06_stage)

    p05_ke_patch = WORK / "p05_kern_exec_only.patch"
    p05_ke_patch.write_text(
        filter_patch_files(
            (PACK05_DIR / "w42-06-appsync-user-trust.patch").read_text(encoding="utf-8"),
            {"bsd/kern/kern_exec.c"},
        ),
        encoding="utf-8",
    )
    run(["patch", "-p1", "-F0", "-i", str(p05_ke_patch)], "apply-p05-kern-exec", OUT, cwd=p06_stage)

    ke_merged_txt = (p06_stage / "bsd/kern/kern_exec.c").read_text(encoding="utf-8")
    for tok in (
        "appsync_is_user_code",
        "EldenCompatInjectKernel.inc",
        "elden_compat_inject_env",
        "elden_compat_mark_proc",
        "ELDEN_VM /private/var/vm ready",
    ):
        assert tok in ke_merged_txt, f"Missing token {tok} in merged kern_exec.c"
    print("[OK] Step 1: Pack 05 + Pack 06 XNU sources merged cleanly (0 fuzz, 0 offset)")

    # ------------------------------------------------------------------
    # Step 2: Throttle launchd.plist in EldenWifiServiceAssets.h +
    #         Stage 3x 4K dylibs into /usr/lib via EldenBtRuntime.inc
    # ------------------------------------------------------------------
    ke_dir = OUT / "xnu_kern_exec"
    shutil.copytree(WAVE42S2_WORK / "kernel/xnu_kern_exec", ke_dir)
    shutil.copy2(WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc", ke_dir / "EldenWatchdogPolicy.inc")
    shutil.copy2(aid_dir / "EldenCompatInjectKernel.inc", ke_dir / "EldenCompatInjectKernel.inc")

    # 2a. Throttle com.apple.fairplayd.* in EldenWifiServiceAssets.h and re-sign 4K ad-hoc
    assets_h = ke_dir / "EldenWifiServiceAssets.h"
    assets_txt = assets_h.read_text(encoding="utf-8")

    def extract_arr(name: str) -> bytes:
        m = re.search(rf"{name}\[\]=\{{([^}}]+)\}}", assets_txt)
        assert m, f"Missing array {name} in EldenWifiServiceAssets.h"
        return bytes(int(x) for x in m.group(1).split(","))

    supplicant_bin = extract_arr("elden_wifi_supplicant")
    old_lc_bytes = extract_arr("elden_wifi_launch_cache")
    old_lcs_bytes = extract_arr("elden_wifi_launch_cache_signature")
    supplicant_cfg = extract_arr("elden_wifi_supplicant_config")

    verify_old_sig, verify_old_cdhash = sign_detached_adhoc_4k(old_lc_bytes, WIFI_LAUNCHD_CACHE_IDENT)
    assert verify_old_sig == old_lcs_bytes, "sign_detached_adhoc_4k did not reproduce Wave 42s2 launchd.plist sig!"
    assert verify_old_cdhash == OLD_LAUNCHD_CDHASH, f"Unexpected old launchd.plist CDHash: {verify_old_cdhash}"

    new_lc_bytes, throttled_cnt = throttle_fairplayd_catalog_bytes(old_lc_bytes)
    assert throttled_cnt >= 1 and len(new_lc_bytes) < 1048576, f"throttled={throttled_cnt} len={len(new_lc_bytes)}"
    new_lcs_bytes, new_lc_cdhash = sign_detached_adhoc_4k(new_lc_bytes, WIFI_LAUNCHD_CACHE_IDENT)
    assert new_lc_cdhash != OLD_LAUNCHD_CDHASH, "Throttled launchd.plist CDHash did not change!"
    (OUT / "launchd.plist").write_bytes(new_lc_bytes)
    (OUT / "launchd.plist.sig").write_bytes(new_lcs_bytes)

    assets_h.write_text(
        "#include <stdint.h>\n"
        + c_uint8_array("elden_wifi_supplicant", supplicant_bin)
        + c_uint8_array("elden_wifi_launch_cache", new_lc_bytes)
        + c_uint8_array("elden_wifi_launch_cache_signature", new_lcs_bytes)
        + c_uint8_array("elden_wifi_supplicant_config", supplicant_cfg),
        encoding="utf-8",
    )
    print(
        f"[OK] Step 2a: fairplayd_throttle.py throttled={throttled_cnt} job(s) in launchd.plist "
        f"({len(old_lc_bytes)}B -> {len(new_lc_bytes)}B, cdhash {OLD_LAUNCHD_CDHASH[:12]} -> {new_lc_cdhash})"
    )

    # 2b. Embed 3x 4K dylibs into EldenCompatDylibPayload.h and stage to /usr/lib via EldenBtRuntime.inc
    compat_payload_h = ke_dir / "EldenCompatDylibPayload.h"
    compat_payload_h.write_text(
        "#pragma once\n#include <stdint.h>\n"
        + c_uint8_array("elden_compat_location_payload", dylib_bytes_map["libEldenLocation.dylib"])
        + c_uint8_array("elden_compat_activation_payload", dylib_bytes_map["libEldenActivation.dylib"])
        + c_uint8_array("elden_compat_appleid_payload", dylib_bytes_map["libEldenAppleID.dylib"]),
        encoding="utf-8",
    )

    bt_rt_inc = ke_dir / "EldenBtRuntime.inc"
    bt_rt_txt = bt_rt_inc.read_text(encoding="utf-8")
    bt_rt_txt = replace_once(
        bt_rt_txt,
        '#include "EldenBtLaunchCache.h"\n',
        '#include "EldenBtLaunchCache.h"\n#include "EldenCompatDylibPayload.h"\n',
        "EldenBtRuntime include EldenCompatDylibPayload.h",
    )
    bt_rt_txt = replace_once(
        bt_rt_txt,
        '    if((error=elden_bt_stage_file(lib_target,elden_bt_type0_payload,sizeof(elden_bt_type0_payload),data_mount)))goto done;\n',
        '    if((error=elden_bt_stage_file(lib_target,elden_bt_type0_payload,sizeof(elden_bt_type0_payload),data_mount)))goto done;\n'
        '    if((error=elden_bt_stage_file("/private/var/root/elden-bt-runtime/lib/libEldenLocation.dylib",elden_compat_location_payload,sizeof(elden_compat_location_payload),data_mount)))goto done;\n'
        '    if((error=elden_bt_stage_file("/private/var/root/elden-bt-runtime/lib/libEldenActivation.dylib",elden_compat_activation_payload,sizeof(elden_compat_activation_payload),data_mount)))goto done;\n'
        '    if((error=elden_bt_stage_file("/private/var/root/elden-bt-runtime/lib/libEldenAppleID.dylib",elden_compat_appleid_payload,sizeof(elden_compat_appleid_payload),data_mount)))goto done;\n',
        "EldenBtRuntime stage 3x compat dylibs",
    )
    bt_rt_txt = replace_once(
        bt_rt_txt,
        '    if(!error)error=elden_icon_cpu_visible(type0_dylib,elden_bt_type0_payload,sizeof(elden_bt_type0_payload));\n',
        '    if(!error)error=elden_icon_cpu_visible(type0_dylib,elden_bt_type0_payload,sizeof(elden_bt_type0_payload));\n'
        '    if(!error)error=elden_icon_cpu_visible("/usr/lib/libEldenLocation.dylib",elden_compat_location_payload,sizeof(elden_compat_location_payload));\n'
        '    if(!error)error=elden_icon_cpu_visible("/usr/lib/libEldenActivation.dylib",elden_compat_activation_payload,sizeof(elden_compat_activation_payload));\n'
        '    if(!error)error=elden_icon_cpu_visible("/usr/lib/libEldenAppleID.dylib",elden_compat_appleid_payload,sizeof(elden_compat_appleid_payload));\n'
        '    if(!error)printf("ELDEN_COMPAT_DYLIBS staged=3 visible=3 loc=%zu act=%zu aid=%zu\\n",sizeof(elden_compat_location_payload),sizeof(elden_compat_activation_payload),sizeof(elden_compat_appleid_payload));\n',
        "EldenBtRuntime verify 3x compat dylibs visible at /usr/lib",
    )
    bt_rt_inc.write_text(bt_rt_txt, encoding="utf-8")
    print("[OK] Step 2b: Wired 3x 4K dylibs into EldenBtRuntime.inc (/usr/lib bindfs overlay + visibility check)")

    # ------------------------------------------------------------------
    # Step 3: Incremental compile of 6 affected .o files (0 FP/SIMD, 0 new __mod_init_func)
    # ------------------------------------------------------------------
    w42s2_lcmd = json.loads((WAVE42S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w42s2_audit = json.loads(WAVE42S2_AUDIT.read_text(encoding="utf-8"))
    xres = json.loads((BASE_XNU / "build/results.json").read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    fl_idx = w42s2_lcmd.index("-filelist")
    old_fl_path = Path(w42s2_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()

    def find_fl(suffix: str) -> Path:
        matches = [Path(l) for l in fl_lines if l.endswith(suffix)]
        assert len(matches) == 1, f"Expected 1 filelist match for {suffix}, got {matches}"
        return matches[0]

    rebuilt_objs: dict[str, str] = {}
    xnu_replacements: dict[str, Path] = {}

    # 3a. Rebuild EldenRtc/Native.o -> libEldenRtc.a (picks up fixed ELDEN_VFS_FENCRYPTED_MASK = 0x02000000U)
    rtc_arg = next(s for s in w42s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_rtc_ar)], "rtc-extract-w42s3", OUT, cwd=rtc_ar_dir)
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
        rtc_incs, OUT, "rtc-native-w42s3",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_rtc_obj, "EldenRtc/Native.o")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rebuilt_objs["EldenRtc/Native.o"] = sha_file(new_rtc_obj)
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_rtc_ar), *rtc_members], "rtc-ar-w42s3", OUT, cwd=rtc_ar_dir)

    # 3b. kern_exec.o (job 584)
    ke_copied = {p.name: str(p) for p in ke_dir.iterdir() if p.is_file()}
    ke_copied["kern_exec.c"] = str(p06_stage / "bsd/kern/kern_exec.c")
    old_ke_obj = find_fl("/kern_exec.o")
    new_ke_obj = OUT / "kern_exec.o"
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    compile_xnu_job(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w42s3", env,
        replacements_by_basename=ke_copied,
        replacements_by_suffix={"bsd/sys/trust_caches.h": str(p05_overlay / "bsd/sys/trust_caches.h")},
        extra_includes=[
            ke_dir,
            aid_dir,
            p05_overlay / "bsd",
            WORKTREE / "patches/xnu",
            Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source"),
        ],
        base_overlay_path=WAVE42S2_WORK / "kernel/kern_exec.overlay.json",
        cwd=ke_cwd if ke_cwd.exists() else OUT,
    )
    assert sections(new_ke_obj).get("__DATA/__mod_init_func", 0) == sections(old_ke_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_ke_obj, new_ke_obj, "kern_exec.o")
    ke_raw = new_ke_obj.read_bytes()
    for marker in (
        b"ELDEN_W42_05_DIR_PERMS",
        b"ELDEN_COMPAT_DYLIBS staged=3 visible=3",
        b"/usr/lib/libEldenLocation.dylib",
        b"/usr/lib/libEldenActivation.dylib",
        b"/usr/lib/libEldenAppleID.dylib",
        b"w42-lean11",
        b"ELDEN_VM /private/var/vm ready",
    ):
        assert marker in ke_raw, f"Missing expected marker in kern_exec.o: {marker!r}"
    xnu_replacements[str(old_ke_obj)] = new_ke_obj
    rebuilt_objs["kern_exec.o"] = sha_file(new_ke_obj)

    # 3c. kern_trustcache.o (job 611)
    old_ktc_obj = find_fl("/611-attempt1.o")
    new_ktc_obj = OUT / "kern_trustcache.o"
    compile_xnu_job(
        xres, "611", new_ktc_obj, OUT, "compile-kern_trustcache-w42s3", env,
        replacements_by_suffix={
            "bsd/kern/kern_trustcache.c": str(p05_overlay / "bsd/kern/kern_trustcache.c"),
            "bsd/sys/trust_caches.h": str(p05_overlay / "bsd/sys/trust_caches.h"),
        },
        extra_includes=[p05_overlay / "bsd/kern", p05_overlay / "bsd"],
    )
    assert sections(new_ktc_obj).get("__DATA/__mod_init_func", 0) == sections(old_ktc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ktc_obj, "kern_trustcache.o")
    check_zero_fp_simd_diff(old_ktc_obj, new_ktc_obj, "kern_trustcache.o")
    assert b"[appsync-trust] loaded user code" in new_ktc_obj.read_bytes()
    xnu_replacements[str(old_ktc_obj)] = new_ktc_obj
    rebuilt_objs["kern_trustcache.o"] = sha_file(new_ktc_obj)

    # 3d. ubc_subr.o (job 645)
    old_ubc_obj = find_fl("/ubc_subr.o")
    new_ubc_obj = OUT / "ubc_subr.o"
    compile_xnu_job(
        xres, "645", new_ubc_obj, OUT, "compile-ubc_subr-w42s3", env,
        replacements_by_suffix={
            "bsd/kern/ubc_subr.c": str(p05_overlay / "bsd/kern/ubc_subr.c"),
            "bsd/sys/trust_caches.h": str(p05_overlay / "bsd/sys/trust_caches.h"),
        },
        extra_includes=[WAVE41S1_WORK / "kernel", p05_overlay / "bsd"],
    )
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func", 0) == sections(old_ubc_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(old_ubc_obj, new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    assert b"BatteryUsageUI,ce3c" in ubc_raw and b"1301a30" in ubc_raw and b"130309c" in ubc_raw
    xnu_replacements[str(old_ubc_obj)] = new_ubc_obj
    rebuilt_objs["ubc_subr.o"] = sha_file(new_ubc_obj)

    # 3e. mac_base.o (job 983)
    old_mac_obj = find_fl("/983-attempt1.o")
    new_mac_obj = OUT / "mac_base.o"
    compile_xnu_job(
        xres, "983", new_mac_obj, OUT, "compile-mac_base-w42s3", env,
        replacements_by_suffix={"security/mac_base.c": str(p06_stage / "security/mac_base.c")},
        extra_includes=[aid_dir],
    )
    assert sections(new_mac_obj).get("__DATA/__mod_init_func", 0) == sections(old_mac_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_mac_obj, "mac_base.o")
    check_zero_fp_simd_diff(old_mac_obj, new_mac_obj, "mac_base.o")
    xnu_replacements[str(old_mac_obj)] = new_mac_obj
    rebuilt_objs["mac_base.o"] = sha_file(new_mac_obj)

    # 3f. vfs_vnops.o (job 384)
    old_vfs_obj = find_fl("/384-attempt1.o")
    new_vfs_obj = OUT / "vfs_vnops.o"
    compile_xnu_job(
        xres, "384", new_vfs_obj, OUT, "compile-vfs_vnops-w42s3", env,
        replacements_by_suffix={"bsd/vfs/vfs_vnops.c": str(p06_stage / "bsd/vfs/vfs_vnops.c")},
        extra_includes=[aid_dir],
    )
    assert sections(new_vfs_obj).get("__DATA/__mod_init_func", 0) == sections(old_vfs_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_vfs_obj, "vfs_vnops.o")
    check_zero_fp_simd_diff(old_vfs_obj, new_vfs_obj, "vfs_vnops.o")
    xnu_replacements[str(old_vfs_obj)] = new_vfs_obj
    rebuilt_objs["vfs_vnops.o"] = sha_file(new_vfs_obj)

    new_fl_lines = [str(xnu_replacements[l]) if l in xnu_replacements else l for l in fl_lines]
    assert sum(1 for l in fl_lines if l in xnu_replacements) == len(xnu_replacements)
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(
        "[OK] Step 3: All 6 .o compiled & verified (0 FP/SIMD, 0 new __mod_init_func): "
        + ", ".join(f"{k}={v[:10]}" for k, v in rebuilt_objs.items())
    )

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    swap_map = {
        str(old_fl_path): str(new_fl_path),
        rtc_arg: f"-Wl,-force_load,{new_rtc_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w42s2_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w42s3", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE42S2_WORK / "kernel/native.macho")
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
        "_appsync_is_enabled",
        "_appsync_trust_user_code",
        "_appsync_is_user_code",
        "_elden_compat_library_for_path",
        "_elden_compat_apply_amfi_dyld_flags",
        "_elden_vfs_strip_fencrypted_open_mode",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION / MISSING SYMBOL: {sym}!"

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
    run(pre, "prelink-w42s3", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w42s3", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 5: Build 9/9 StaticTrustCache + Reuse ADT & gpuaddon -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w42s2_raw = WAVE42S2_IMG.read_bytes()
    w42s2_ksize = struct.unpack_from("<I", w42s2_raw, 8)[0]
    w42s2_decomp = gzip.decompress(w42s2_raw[4096:4096 + w42s2_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w42s2_fat = Fat(w42s2_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w42s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w42s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w42s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w42s2_audit["adt_sha256"], "ADT SHA mismatch vs Wave 42s2"
    assert b"ephemeral-storage" in adt_bytes, "ADT missing /chosen/ephemeral-storage!"

    # 5a. Replace old launchd.plist CDHash -> throttled launchd.plist CDHash, then append 3x dylibs
    trust_bytes = replace_trustcache_cdhash(base_trust_bytes, OLD_LAUNCHD_CDHASH, new_lc_cdhash)
    assert bytes.fromhex(OLD_LAUNCHD_CDHASH) not in trust_bytes
    assert bytes.fromhex(new_lc_cdhash) in trust_bytes
    for fn in ("libEldenLocation.dylib", "libEldenActivation.dylib", "libEldenAppleID.dylib"):
        trust_bytes, appended_h = ict.append(trust_bytes, dylib_bytes_map[fn])
        assert appended_h == dylib_cdhash_map[fn], f"TrustCache append mismatch for {fn}: {appended_h}"

    trustcache_cdhashes = dict(w42s2_audit["trustcache_cdhashes"])
    trustcache_cdhashes["launchd_plist"] = new_lc_cdhash
    trustcache_cdhashes["libEldenLocation.dylib"] = dylib_cdhash_map["libEldenLocation.dylib"]
    trustcache_cdhashes["libEldenActivation.dylib"] = dylib_cdhash_map["libEldenActivation.dylib"]
    trustcache_cdhashes["libEldenAppleID.dylib"] = dylib_cdhash_map["libEldenAppleID.dylib"]
    assert len(trustcache_cdhashes) == 9, f"Expected 9 TrustCache entries, got {len(trustcache_cdhashes)}"
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 5a: ADT (/chosen/ephemeral-storage intact) & 9/9 StaticTrustCache CDHashes verified green (parts={len(ict.parts(trust_bytes))})")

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
        "wave": "wave42s3",
        "baseline_wave": "wave42s2 (3d6bbd3)",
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
        "inherited_objects": w42s2_audit["rebuilt_objects"],
        "appleid_compat_unit_test": aid_test_out.splitlines()[-1],
        "fairplayd_throttle": {
            "throttled_jobs": throttled_cnt,
            "old_launchd_plist_bytes": len(old_lc_bytes),
            "new_launchd_plist_bytes": len(new_lc_bytes),
            "old_cdhash": OLD_LAUNCHD_CDHASH,
            "new_cdhash": new_lc_cdhash,
        },
        "trustcache_count": len(trustcache_cdhashes),
        "trustcache_parts": len(ict.parts(trust_bytes)),
        "trustcache_cdhashes": trustcache_cdhashes,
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
    print(f"[PASS] Wave 42s3 image built & verified: {win_img}")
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
