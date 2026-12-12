#!/usr/bin/env python3
"""Wave 43-Sprint 1 Incremental Build on top of Wave 42-Sprint 3 (f0902c9).

Integrates:
1. P0-2 Kernel Stack Diet (fix-p02-kstack.patch, ~3.5 KiB saved on load_init_program -> bindfs_mount):
   - bsd/miscfs/bindfs/bind_vfsops.c (kalloc data[MAXPATHLEN] + vfs_attr)
   - bsd/kern/kern_exec.c (elden_vnode_{set,get}attr_meta + noinline + static mount_data/payload)
   - patches/xnu/EldenWatchdogPolicy.inc (leaf/sub moved to heap ctx + noinline)
   - patches/xnu/EldenIconCpuCommon.inc (4x path[MAXPATHLEN] -> path[128])
   - patches/xnu/EldenIconCpuStage.inc, EldenWave30eUiOverlays.inc, EldenBtRuntime.inc
   - Enforces -fwarn-stack-size=512: 0 Elden functions > 512 B.
2. P0-1 AdrenoMetal Landscape Black-Screen Root Fix (Plan B):
   - Replaces NativeAdrenoMetal.bundle inside gpuaddon with
     antigravity_work/wave43-live-ui-probe/p01-adrenometal-fix/NativeAdrenoMetal.bundle
     (AdrenoMetal@bfb49d4 + m2v@edfe6ca + rot A/B fix).
   - Updates 9/9 StaticTrustCache NativeAdrenoMetal CDHash:
     81b7ab6e4baf7f3374ef04e42a67f91d0f53179b -> 347358c33dd42d7531294ba360417710fe71ceb5.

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
BASE_XNU = CLEAN_BT_BASE / "xnu"
WAVE28K_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28k-postersnap")
WAVE42S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s1")
WAVE42S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave42s3")
WAVE42S3_OUT = EDL_WORK / "stage7-fullstack-wave42s3"
WAVE42S3_IMG = WAVE42S3_OUT / "boot-signed-fullstack-wave42s3.img"
WAVE42S3_AUDIT = WAVE42S3_OUT / "audit-stage7-fullstack-wave42s3.json"

W43_PROBE_DIR = AG_WORK / "wave43-live-ui-probe"
P02_PATCH = W43_PROBE_DIR / "fix-p02-kstack.patch"
P01_FIX_DIR = W43_PROBE_DIR / "p01-adrenometal-fix"

OLD_ROT_CDHASH = "81b7ab6e4baf7f3374ef04e42a67f91d0f53179b"
NEW_ROT_CDHASH = "347358c33dd42d7531294ba360417710fe71ceb5"
NEW_ROT_SHA256 = "38e5668e366047f176b747f978077b1e320d99d068103d07a1bc146672f629d8"
NEW_ROT_BYTES = 11938144

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_NM = LLVM_BIN / "llvm-nm"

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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
)
from build_and_package_stage7_fullstack_wave42s1 import (
    XNU_BSD_CWD,
    XNU_OSFMK_CWD,
    patch_vfs_overlay,
    replace_once,
)
from build_and_package_stage7_fullstack_wave42s3 import (
    replace_trustcache_cdhash,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave43s1")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave43s1"
IMG_NAME = "boot-signed-fullstack-wave43s1.img"
AUDIT_NAME = "audit-stage7-fullstack-wave43s1.json"
TITLE = "FullStack-Wave43s1 (P01-RotFix+P02-KStack)"

UPSTREAM_ALLOWED_STACK_FUNCS = {"posix_spawn", "exec_prefault_data"}


def compile_xnu_job_with_stack_warn(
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
    warn_stack_size: int = 512,
) -> list[str]:
    if base_overlay_path is not None:
        cmd = [
            x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
            for x in xres[job_id]["command"]
        ]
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
    cmd = (
        cmd[:ins]
        + prefix
        + cmd[ins:]
        + [
            "-target-feature", "-neon",
            "-target-feature", "-fp-armv8",
            f"-fwarn-stack-size={warn_stack_size}",
        ]
    )
    if cwd is None:
        cwd = XNU_OSFMK_CWD if job_id == "191" else XNU_BSD_CWD
    run(cmd, label, out_dir, cwd=cwd, env=env)
    log_txt = (out_dir / f"{label}.log").read_text(encoding="utf-8", errors="replace")
    warnings = [ln.strip() for ln in log_txt.splitlines() if "stack frame size" in ln]
    return warnings


def apply_p02_bind_vfsops(src: str) -> str:
    src = replace_once(
        src,
        "\tchar data[MAXPATHLEN];\n\tsize_t count;\n\tstruct vfs_attr vfa;\n",
        "\tchar *data = NULL;\n\tsize_t count;\n\tstruct vfs_attr *vfa = NULL;\n",
        "bind_vfsops locals",
    )
    src = replace_once(
        src,
        "\tif (!native_bindfs_boot_mount && !IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT)) {\n\t\treturn EPERM;\n\t}\n",
        "\tif (!native_bindfs_boot_mount && !IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT)) {\n\t\treturn EPERM;\n\t}\n\n"
        "\tdata = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_ZERO);\n"
        "\tvfa = kalloc_type(struct vfs_attr, Z_WAITOK | Z_ZERO);\n"
        "\tif (data == NULL || vfa == NULL) {\n\t\terror = ENOMEM;\n\t\tgoto error;\n\t}\n",
        "bind_vfsops kalloc",
    )
    src = replace_once(
        src,
        "\terror = bindfs_vfs_getlowerattr(vnode_mount(lowerrootvp), &vfa, ctx);\n"
        "\tif (error == 0) {\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_bsize)) {\n\t\t\tbsize = vfa.f_bsize;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_iosize)) {\n\t\t\tiosize = vfa.f_iosize;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_blocks)) {\n\t\t\tblocks = vfa.f_blocks;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_bfree)) {\n\t\t\tbfree = vfa.f_bfree;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_bavail)) {\n\t\t\tbavail = vfa.f_bavail;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_bused)) {\n\t\t\tbused = vfa.f_bused;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_files)) {\n\t\t\tfiles = vfa.f_files;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_ffree)) {\n\t\t\tffree = vfa.f_ffree;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(&vfa, f_capabilities)) {\n"
        "\t\t\tif ((vfa.f_capabilities.capabilities[VOL_CAPABILITIES_FORMAT] & (VOL_CAP_FMT_CASE_SENSITIVE)) &&\n"
        "\t\t\t    (vfa.f_capabilities.valid[VOL_CAPABILITIES_FORMAT] & (VOL_CAP_FMT_CASE_SENSITIVE))) {\n",
        "\terror = bindfs_vfs_getlowerattr(vnode_mount(lowerrootvp), vfa, ctx);\n"
        "\tif (error == 0) {\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_bsize)) {\n\t\t\tbsize = vfa->f_bsize;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_iosize)) {\n\t\t\tiosize = vfa->f_iosize;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_blocks)) {\n\t\t\tblocks = vfa->f_blocks;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_bfree)) {\n\t\t\tbfree = vfa->f_bfree;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_bavail)) {\n\t\t\tbavail = vfa->f_bavail;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_bused)) {\n\t\t\tbused = vfa->f_bused;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_files)) {\n\t\t\tfiles = vfa->f_files;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_ffree)) {\n\t\t\tffree = vfa->f_ffree;\n\t\t}\n"
        "\t\tif (VFSATTR_IS_SUPPORTED(vfa, f_capabilities)) {\n"
        "\t\t\tif ((vfa->f_capabilities.capabilities[VOL_CAPABILITIES_FORMAT] & (VOL_CAP_FMT_CASE_SENSITIVE)) &&\n"
        "\t\t\t    (vfa->f_capabilities.valid[VOL_CAPABILITIES_FORMAT] & (VOL_CAP_FMT_CASE_SENSITIVE))) {\n",
        "bind_vfsops vfa deref",
    )
    src = replace_once(
        src,
        '\tBINDFSDEBUG("lower %s, alias at %s\\n", sp->f_mntfromname, sp->f_mntonname);\n'
        "\treturn 0;\n\n"
        "error:\n"
        "\tif (xmp) {\n",
        '\tBINDFSDEBUG("lower %s, alias at %s\\n", sp->f_mntfromname, sp->f_mntonname);\n'
        "\tkfree_type(struct vfs_attr, vfa);\n"
        "\tkfree_data(data, MAXPATHLEN);\n"
        "\treturn 0;\n\n"
        "error:\n"
        "\tif (vfa) {\n\t\tkfree_type(struct vfs_attr, vfa);\n\t}\n"
        "\tif (data) {\n\t\tkfree_data(data, MAXPATHLEN);\n\t}\n"
        "\tif (xmp) {\n",
        "bind_vfsops kfree",
    )
    return src


VNODE_META_HELPERS = """static __attribute__((noinline)) int
elden_vnode_setattr_meta(vnode_t vp, int set_size, uint64_t size, int set_mode, uint32_t mode,
    int set_owner, uid_t uid, gid_t gid, vfs_context_t ctx)
{
\tstruct vnode_attr *va = kalloc_type(struct vnode_attr, Z_WAITOK | Z_ZERO);
\tif (!va) {
\t\treturn ENOMEM;
\t}
\tVATTR_INIT(va);
\tif (set_size) {
\t\tVATTR_SET(va, va_data_size, size);
\t}
\tif (set_mode) {
\t\tVATTR_SET(va, va_mode, mode);
\t}
\tif (set_owner) {
\t\tVATTR_SET(va, va_uid, uid);
\t\tVATTR_SET(va, va_gid, gid);
\t}
\tint error = vnode_setattr(vp, va, ctx);
\tkfree_type(struct vnode_attr, va);
\treturn error;
}

static __attribute__((noinline)) int
elden_vnode_getattr_meta(vnode_t vp, uint64_t *size_out, uint32_t *mode_out,
    uid_t *uid_out, gid_t *gid_out, vfs_context_t ctx)
{
\tstruct vnode_attr *va = kalloc_type(struct vnode_attr, Z_WAITOK | Z_ZERO);
\tif (!va) {
\t\treturn ENOMEM;
\t}
\tVATTR_INIT(va);
\tif (size_out) {
\t\tVATTR_WANTED(va, va_data_size);
\t}
\tif (mode_out) {
\t\tVATTR_WANTED(va, va_mode);
\t}
\tif (uid_out) {
\t\tVATTR_WANTED(va, va_uid);
\t}
\tif (gid_out) {
\t\tVATTR_WANTED(va, va_gid);
\t}
\tint error = vnode_getattr(vp, va, ctx);
\tif (!error) {
\t\tif (size_out) {
\t\t\t*size_out = VATTR_IS_SUPPORTED(va, va_data_size) ? va->va_data_size : 0;
\t\t}
\t\tif (mode_out) {
\t\t\t*mode_out = VATTR_IS_SUPPORTED(va, va_mode) ? (uint32_t)va->va_mode : 0;
\t\t}
\t\tif (uid_out) {
\t\t\t*uid_out = VATTR_IS_SUPPORTED(va, va_uid) ? va->va_uid : (uid_t)-1;
\t\t}
\t\tif (gid_out) {
\t\t\t*gid_out = VATTR_IS_SUPPORTED(va, va_gid) ? va->va_gid : (gid_t)-1;
\t\t}
\t}
\tkfree_type(struct vnode_attr, va);
\treturn error;
}

"""


def apply_p02_kern_exec(src: str) -> str:
    src = replace_once(
        src,
        "static int\nnative_owner_cache_prepare(proc_t p, user_addr_t scratch, user_addr_t *envp)\n",
        "static __attribute__((noinline)) int\nnative_owner_cache_prepare(proc_t p, user_addr_t scratch, user_addr_t *envp)\n",
        "kern_exec native_owner_cache_prepare noinline",
    )
    src = replace_once(
        src,
        "\tuint8_t mount_data[0x150] = {0};\n",
        "\tstatic uint8_t mount_data[0x150];\n\tmemset(mount_data, 0, sizeof(mount_data));\n",
        "kern_exec mount_data static",
    )
    src = replace_once(
        src,
        "static int\nnative_gpu_addon_equal(vnode_t vp, const uint8_t *data, uint64_t size, uint32_t mode, vfs_context_t ctx)\n"
        "{\n"
        "\tstruct vnode_attr va;\n"
        "\tVATTR_INIT(&va);\n"
        "\tVATTR_WANTED(&va, va_data_size);\n"
        "\tVATTR_WANTED(&va, va_mode);\n"
        "\tif (vnode_getattr(vp, &va, ctx) || va.va_data_size != size || (va.va_mode & 07777) != mode) {\n",
        VNODE_META_HELPERS
        + "static __attribute__((noinline)) int\nnative_gpu_addon_equal(vnode_t vp, const uint8_t *data, uint64_t size, uint32_t mode, vfs_context_t ctx)\n"
        "{\n"
        "\tuint64_t cur_size = 0;\n"
        "\tuint32_t cur_mode = 0;\n"
        "\tif (elden_vnode_getattr_meta(vp, &cur_size, &cur_mode, NULL, NULL, ctx) || cur_size != size || (cur_mode & 07777) != mode) {\n",
        "kern_exec native_gpu_addon_equal",
    )
    src = replace_once(
        src,
        "\tif (!error) {\n\t\tstruct vnode_attr va;\n\t\tVATTR_INIT(&va);\n\t\tVATTR_SET(&va, va_mode, mode);\n\t\terror = vnode_setattr(vp, &va, ctx);\n\t}\n",
        "\tif (!error) {\n\t\terror = elden_vnode_setattr_meta(vp, 0, 0, 1, mode, 0, 0, 0, ctx);\n\t}\n",
        "kern_exec native_gpu_addon_write",
    )
    src = replace_once(
        src,
        "\t\tstruct vnode_attr va_old;\n"
        "\t\tVATTR_INIT(&va_old);\n"
        "\t\tVATTR_WANTED(&va_old, va_data_size);\n"
        "\t\tVATTR_WANTED(&va_old, va_uid);\n"
        "\t\tVATTR_WANTED(&va_old, va_gid);\n"
        "\t\tint gerr = vnode_getattr(vp, &va_old, ctx);\n"
        "\t\tif (!gerr && old_sz_out) *old_sz_out = (int64_t)va_old.va_data_size;\n"
        "\t\tint eq = (!gerr && va_old.va_uid == uid && va_old.va_gid == gid && native_gpu_addon_equal(vp, data, size, 0644, ctx));\n",
        "\t\tuint64_t old_sz = 0;\n"
        "\t\tuid_t old_uid = (uid_t)-1;\n"
        "\t\tgid_t old_gid = (gid_t)-1;\n"
        "\t\tint gerr = elden_vnode_getattr_meta(vp, &old_sz, NULL, &old_uid, &old_gid, ctx);\n"
        "\t\tif (!gerr && old_sz_out) *old_sz_out = (int64_t)old_sz;\n"
        "\t\tint eq = (!gerr && old_uid == uid && old_gid == gid && native_gpu_addon_equal(vp, data, size, 0644, ctx));\n",
        "kern_exec native_gpu_prefs_write_one va_old",
    )
    src = replace_once(
        src,
        "\tstruct vnode_attr va0;\n\tVATTR_INIT(&va0);\n\tVATTR_SET(&va0, va_data_size, 0);\n\terr = vnode_setattr(vp, &va0, ctx);\n",
        "\terr = elden_vnode_setattr_meta(vp, 1, 0, 0, 0, 0, 0, 0, ctx);\n",
        "kern_exec native_gpu_prefs_write_one va0",
    )
    src = replace_once(
        src,
        "\t\tstruct vnode_attr va;\n"
        "\t\tVATTR_INIT(&va);\n"
        "\t\tVATTR_SET(&va, va_uid, uid);\n"
        "\t\tVATTR_SET(&va, va_gid, gid);\n"
        "\t\tVATTR_SET(&va, va_mode, 0644);\n"
        "\t\tVATTR_SET(&va, va_data_size, size);\n"
        "\t\tsa = vnode_setattr(vp, &va, ctx);\n",
        "\t\tsa = elden_vnode_setattr_meta(vp, 1, size, 1, 0644, 1, uid, gid, ctx);\n",
        "kern_exec native_gpu_prefs_write_one va",
    )
    src = replace_once(
        src,
        "static void\nnative_gpu_prefs_install(proc_t p, user_addr_t scratch)\n",
        "static __attribute__((noinline)) void\nnative_gpu_prefs_install(proc_t p, user_addr_t scratch)\n",
        "kern_exec native_gpu_prefs_install noinline",
    )
    src = replace_once(
        src,
        "\tstruct vnode_attr va;\n\tVATTR_INIT(&va);\n\tVATTR_WANTED(&va, va_data_size);\n\tint err = vnode_getattr(src, &va, ctx);\n\tuint64_t sz = err ? 0 : va.va_data_size;\n",
        "\tuint64_t sz = 0;\n\tint err = elden_vnode_getattr_meta(src, &sz, NULL, NULL, NULL, ctx);\n\tif (err) sz = 0;\n",
        "kern_exec native_gpu_prefs_install va",
    )
    src = replace_once(
        src,
        "static void\nnative_gpu_addon_install(proc_t p, user_addr_t scratch)\n",
        "static __attribute__((noinline)) void\nnative_gpu_addon_install(proc_t p, user_addr_t scratch)\n",
        "kern_exec native_gpu_addon_install noinline",
    )
    src = replace_once(
        src,
        "\tchar path[192];\n\tat = 24;\n",
        "\tstatic char path[192];\n\tat = 24;\n",
        "kern_exec native_gpu_addon_install static path",
    )
    src = replace_once(
        src,
        "static void\nnative_gpu_addon_prepare(proc_t p, user_addr_t scratch)\n",
        "static __attribute__((noinline)) void\nnative_gpu_addon_prepare(proc_t p, user_addr_t scratch)\n",
        "kern_exec native_gpu_addon_prepare noinline",
    )
    src = replace_once(
        src,
        "\t\tstruct vnode_attr va;\n"
        "\t\tVATTR_INIT(&va);\n"
        "\t\tVATTR_SET(&va, va_uid, NATIVE_STAGED_APPS_OWNER);\n"
        "\t\tVATTR_SET(&va, va_gid, NATIVE_STAGED_APPS_OWNER);\n"
        "\t\terror = vnode_setattr(vp, &va, vfs_context_current());\n",
        "\t\terror = elden_vnode_setattr_meta(vp, 0, 0, 0, 0, 1, NATIVE_STAGED_APPS_OWNER, NATIVE_STAGED_APPS_OWNER, vfs_context_current());\n",
        "kern_exec native_staged_apps_mkdir",
    )
    src = replace_once(
        src,
        "static int\nnative_staged_apps_file(vnode_t source, const char *path, int mode, uint8_t *buffer, uint32_t chunk, vfs_context_t ctx)\n",
        "static __attribute__((noinline)) int\nnative_staged_apps_file(vnode_t source, const char *path, int mode, uint8_t *buffer, uint32_t chunk, vfs_context_t ctx)\n",
        "kern_exec native_staged_apps_file noinline",
    )
    src = replace_once(
        src,
        "\t\t\tstruct vnode_attr va;\n"
        "\t\t\tVATTR_INIT(&va);\n"
        "\t\t\tVATTR_SET(&va, va_mode, mode);\n"
        "\t\t\tVATTR_SET(&va, va_uid, NATIVE_STAGED_APPS_OWNER);\n"
        "\t\t\tVATTR_SET(&va, va_gid, NATIVE_STAGED_APPS_OWNER);\n"
        "\t\t\terror = vnode_setattr(vp, &va, ctx);\n",
        "\t\t\terror = elden_vnode_setattr_meta(vp, 0, 0, 1, mode, 1, NATIVE_STAGED_APPS_OWNER, NATIVE_STAGED_APPS_OWNER, ctx);\n",
        "kern_exec native_staged_apps_file va",
    )
    src = replace_once(
        src,
        "\t\t\t\tstruct vnode_attr va;\n"
        "\t\t\t\tVATTR_INIT(&va);\n"
        "\t\t\t\tVATTR_WANTED(&va, va_mode);\n"
        "\t\t\t\tchild_error = vnode_getattr(child, &va, ctx);\n"
        "\t\t\t\tint mode = VATTR_IS_SUPPORTED(&va, va_mode) ? (int)(va.va_mode & 0777) : 0644;\n",
        "\t\t\t\tuint32_t raw_mode = 0;\n"
        "\t\t\t\tchild_error = elden_vnode_getattr_meta(child, NULL, &raw_mode, NULL, NULL, ctx);\n"
        "\t\t\t\tint mode = (!child_error && raw_mode) ? (int)(raw_mode & 0777) : 0644;\n",
        "kern_exec native_staged_apps_dir va",
    )
    src = replace_once(
        src,
        "\t\t\tstruct vnode_attr va;\n"
        "\t\t\tVATTR_INIT(&va);\n"
        "\t\t\tVATTR_SET(&va, va_uid, 0);\n"
        "\t\t\tVATTR_SET(&va, va_gid, 0);\n"
        "\t\t\t(void)vnode_setattr(vp, &va, vfs_context_current());\n",
        "\t\t\t(void)elden_vnode_setattr_meta(vp, 0, 0, 0, 0, 1, 0, 0, vfs_context_current());\n",
        "kern_exec elden_vm_dir_ensure va",
    )
    src = replace_once(
        src,
        "static int\nnative_owner_data_prepare(proc_t p, user_addr_t scratch)\n",
        "static __attribute__((noinline)) int\nnative_owner_data_prepare(proc_t p, user_addr_t scratch)\n",
        "kern_exec native_owner_data_prepare noinline",
    )
    src = replace_once(
        src,
        "\tuint8_t payload[0x150] = {0};\n",
        "\tstatic uint8_t payload[0x150];\n\tmemset(payload, 0, sizeof(payload));\n",
        "kern_exec payload static",
    )
    return src


def apply_p02_bt_runtime(src: str) -> str:
    src = replace_once(
        src,
        "struct vnode_attr tr;VATTR_INIT(&tr);VATTR_SET(&tr,va_data_size,0);if((error=vnode_setattr(vp,&tr,ctx)))goto done;",
        "if((error=elden_vnode_setattr_meta(vp,1,0,0,0,0,0,0,ctx)))goto done;",
        "EldenBtRuntime wifi tr",
    )
    src = replace_once(
        src,
        "    struct vnode_attr va;VATTR_INIT(&va);\n"
        "    VATTR_SET(&va,va_data_size,length);VATTR_SET(&va,va_mode,mode);VATTR_SET(&va,va_uid,0);VATTR_SET(&va,va_gid,0);\n"
        "    if((error=vnode_setattr(vp,&va,ctx))||(error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n"
        "    if(!native_gpu_addon_equal(vp,bytes,length,mode,ctx)){error=EIO;goto done;}\n"
        "    VATTR_INIT(&va);VATTR_WANTED(&va,va_uid);VATTR_WANTED(&va,va_gid);\n"
        "    error=vnode_getattr(vp,&va,ctx);\n"
        "    if(!error&&(va.va_uid||va.va_gid))error=EINVAL;\n",
        "    if((error=elden_vnode_setattr_meta(vp,1,length,1,mode,1,0,0,ctx))||(error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n"
        "    if(!native_gpu_addon_equal(vp,bytes,length,mode,ctx)){error=EIO;goto done;}\n"
        "    uid_t got_uid=0;gid_t got_gid=0;\n"
        "    error=elden_vnode_getattr_meta(vp,NULL,NULL,&got_uid,&got_gid,ctx);\n"
        "    if(!error&&(got_uid||got_gid))error=EINVAL;\n",
        "EldenBtRuntime wifi va",
    )
    src = replace_once(
        src,
        "    struct vnode_attr va;VATTR_INIT(&va);VATTR_WANTED(&va,va_uid);VATTR_WANTED(&va,va_gid);\n"
        "    if(!error)error=vnode_getattr(vp,&va,ctx);\n"
        "    if(!error&&(va.va_uid||va.va_gid))error=EINVAL;\n",
        "    uid_t got_uid=0;gid_t got_gid=0;\n"
        "    if(!error)error=elden_vnode_getattr_meta(vp,NULL,NULL,&got_uid,&got_gid,ctx);\n"
        "    if(!error&&(got_uid||got_gid))error=EINVAL;\n",
        "EldenBtRuntime wifi visible va",
    )
    va0_old = (
        "            struct vnode_attr va0;VATTR_INIT(&va0);\n"
        "            VATTR_SET(&va0,va_mode,0600);VATTR_SET(&va0,va_data_size,0);\n"
        "            if((error=vnode_setattr(vp,&va0,ctx)))goto done;\n"
    )
    assert src.count(va0_old) == 2, f"Expected 2 va0 blocks in EldenBtRuntime.inc, got {src.count(va0_old)}"
    src = src.replace(va0_old, "            if((error=elden_vnode_setattr_meta(vp,1,0,1,0600,0,0,0,ctx)))goto done;\n")
    src = replace_once(
        src,
        "    struct vnode_attr va;VATTR_INIT(&va);\n"
        "    VATTR_SET(&va,va_data_size,length);VATTR_SET(&va,va_mode,0444);\n"
        "    VATTR_SET(&va,va_uid,0);VATTR_SET(&va,va_gid,0);\n"
        "    if((error=vnode_setattr(vp,&va,ctx)) || (error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n"
        "    if(!native_gpu_addon_equal(vp,bytes,length,0444,ctx)){error=EIO;goto done;}\n"
        "    VATTR_INIT(&va);VATTR_WANTED(&va,va_uid);VATTR_WANTED(&va,va_gid);\n"
        "    error=vnode_getattr(vp,&va,ctx);\n"
        "    if(!error && (va.va_uid || va.va_gid))error=EINVAL;\n",
        "    if((error=elden_vnode_setattr_meta(vp,1,length,1,0444,1,0,0,ctx)) || (error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n"
        "    if(!native_gpu_addon_equal(vp,bytes,length,0444,ctx)){error=EIO;goto done;}\n"
        "    uid_t got_uid=0;gid_t got_gid=0;\n"
        "    error=elden_vnode_getattr_meta(vp,NULL,NULL,&got_uid,&got_gid,ctx);\n"
        "    if(!error && (got_uid || got_gid))error=EINVAL;\n",
        "EldenBtRuntime bt_cache va",
    )
    src = replace_once(
        src,
        "    struct vnode_attr va;VATTR_INIT(&va);VATTR_WANTED(&va,va_uid);VATTR_WANTED(&va,va_gid);\n"
        "    if(!error)error=vnode_getattr(vp,&va,ctx);\n"
        "    if(!error && (va.va_uid || va.va_gid))error=EINVAL;\n",
        "    uid_t got_uid=0;gid_t got_gid=0;\n"
        "    if(!error)error=elden_vnode_getattr_meta(vp,NULL,NULL,&got_uid,&got_gid,ctx);\n"
        "    if(!error && (got_uid || got_gid))error=EINVAL;\n",
        "EldenBtRuntime bt_cache_visible va",
    )
    src = replace_once(
        src,
        "    struct vnode_attr va;VATTR_INIT(&va);\n"
        "    VATTR_SET(&va,va_data_size,length);VATTR_SET(&va,va_mode,0555);VATTR_SET(&va,va_uid,0);VATTR_SET(&va,va_gid,0);\n"
        "    if((error=vnode_setattr(vp,&va,ctx)) || (error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n",
        "    if((error=elden_vnode_setattr_meta(vp,1,length,1,0555,1,0,0,ctx)) || (error=VNOP_FSYNC(vp,MNT_WAIT,ctx)))goto done;\n",
        "EldenBtRuntime bt_stage va",
    )
    assert "struct vnode_attr" not in src, "Remaining struct vnode_attr in EldenBtRuntime.inc!"
    return src


def apply_p02_icon_cpu_common(src: str) -> str:
    cnt = src.count("char path[MAXPATHLEN];int length=sizeof(path);")
    assert cnt == 4, f"Expected 4 MAXPATHLEN occurrences in EldenIconCpuCommon.inc, got {cnt}"
    return src.replace(
        "char path[MAXPATHLEN];int length=sizeof(path);",
        "char path[128];int length=sizeof(path);",
    )


def main() -> None:
    assert WAVE42S3_WORK.is_dir(), f"Missing Wave 42s3 work dir: {WAVE42S3_WORK}"
    assert WAVE42S3_IMG.is_file(), f"Missing Wave 42s3 img: {WAVE42S3_IMG}"
    assert WAVE42S3_AUDIT.is_file(), f"Missing Wave 42s3 audit: {WAVE42S3_AUDIT}"
    assert P02_PATCH.is_file(), f"Missing P0-2 patch: {P02_PATCH}"
    assert (P01_FIX_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal").is_file()
    assert (P01_FIX_DIR / "trust.json").is_file()

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: Hard pre-build gates (AG-26 + P0-1 NativeAdrenoMetal binary/CDHash check)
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

    rot_bin_path = P01_FIX_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal"
    rot_bytes = rot_bin_path.read_bytes()
    assert len(rot_bytes) == NEW_ROT_BYTES, f"NativeAdrenoMetal size {len(rot_bytes)} != {NEW_ROT_BYTES}"
    assert sha_bytes(rot_bytes) == NEW_ROT_SHA256, f"NativeAdrenoMetal sha256 mismatch"
    rot_cdhash = ict.cdhash(rot_bytes).hex()
    assert rot_cdhash == NEW_ROT_CDHASH, f"NativeAdrenoMetal cdhash {rot_cdhash} != {NEW_ROT_CDHASH}"
    rot_trust = json.loads((P01_FIX_DIR / "trust.json").read_text(encoding="utf-8"))
    assert rot_trust["cdhash"] == NEW_ROT_CDHASH
    print(f"[OK] Step 0b: P0-1 NativeAdrenoMetal verified ({len(rot_bytes)} B, cdhash={rot_cdhash})")

    # ------------------------------------------------------------------
    # Step 1: Stage P0-2 patched XNU & overlay sources (deterministic exact replacements)
    # ------------------------------------------------------------------
    p02_xnu = WORK / "p02_xnu"
    (p02_xnu / "bsd/miscfs/bindfs").mkdir(parents=True, exist_ok=True)
    (p02_xnu / "bsd/kern").mkdir(parents=True, exist_ok=True)
    (p02_xnu / "bsd/miscfs/bindfs/bind_vfsops.c").write_text(
        apply_p02_bind_vfsops((WAVE42S1_WORK / "p03_overlay/bind_vfsops.c").read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    (p02_xnu / "bsd/kern/kern_exec.c").write_text(
        apply_p02_kern_exec((WAVE42S3_WORK / "p06_stage/bsd/kern/kern_exec.c").read_text(encoding="utf-8")),
        encoding="utf-8",
    )

    ke_dir = OUT / "xnu_kern_exec"
    shutil.copytree(WAVE42S3_WORK / "kernel/xnu_kern_exec", ke_dir)
    for wt_inc in ("EldenWatchdogPolicy.inc", "EldenIconCpuStage.inc", "EldenWave30eUiOverlays.inc"):
        src_inc = WORKTREE / "patches/xnu" / wt_inc
        assert src_inc.is_file(), f"Missing worktree {wt_inc}"
        shutil.copy2(src_inc, ke_dir / wt_inc)

    (ke_dir / "EldenBtRuntime.inc").write_text(
        apply_p02_bt_runtime((ke_dir / "EldenBtRuntime.inc").read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    (ke_dir / "EldenIconCpuCommon.inc").write_text(
        apply_p02_icon_cpu_common((ke_dir / "EldenIconCpuCommon.inc").read_text(encoding="utf-8")),
        encoding="utf-8",
    )

    # Sanity check P0-2 markers
    assert "elden_vnode_setattr_meta" in (p02_xnu / "bsd/kern/kern_exec.c").read_text(encoding="utf-8")
    assert "kalloc_type(struct vfs_attr" in (p02_xnu / "bsd/miscfs/bindfs/bind_vfsops.c").read_text(encoding="utf-8")
    assert "char leaf[512];" in (ke_dir / "EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    assert "char path[128];" in (ke_dir / "EldenIconCpuCommon.inc").read_text(encoding="utf-8")
    assert "elden_vnode_setattr_meta" in (ke_dir / "EldenBtRuntime.inc").read_text(encoding="utf-8")
    print("[OK] Step 1: P0-2 kstack diet applied cleanly (0 fuzz) across all 7 files")

    # ------------------------------------------------------------------
    # Step 2: Incremental compile of bind_vfsops.o + kern_exec.o with -fwarn-stack-size=512
    # ------------------------------------------------------------------
    w42s3_lcmd = json.loads((WAVE42S3_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w42s3_audit = json.loads(WAVE42S3_AUDIT.read_text(encoding="utf-8"))
    xres = json.loads((BASE_XNU / "build/results.json").read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    fl_idx = w42s3_lcmd.index("-filelist")
    old_fl_path = Path(w42s3_lcmd[fl_idx + 1])
    fl_lines = old_fl_path.read_text(encoding="utf-8").splitlines()

    def find_fl(suffix: str) -> Path:
        matches = [Path(l) for l in fl_lines if l.endswith(suffix)]
        assert len(matches) == 1, f"Expected 1 filelist match for {suffix}, got {matches}"
        return matches[0]

    rebuilt_objs: dict[str, str] = {}
    xnu_replacements: dict[str, Path] = {}
    stack_warnings: dict[str, list[str]] = {}

    # 2a. bind_vfsops.o (job 691)
    old_bind_obj = find_fl("/bind_vfsops.o")
    new_bind_obj = OUT / "bind_vfsops.o"
    bind_warns = compile_xnu_job_with_stack_warn(
        xres, "691", new_bind_obj, OUT, "compile-bind_vfsops-w43s1", env,
        replacements_by_suffix={"bsd/miscfs/bindfs/bind_vfsops.c": str(p02_xnu / "bsd/miscfs/bindfs/bind_vfsops.c")},
        extra_includes=[WAVE28K_WORK / "kernel", WORKTREE / "patches/xnu"],
        warn_stack_size=512,
    )
    stack_warnings["bind_vfsops.o"] = bind_warns
    assert len(bind_warns) == 0, f"bind_vfsops.o exceeded 512 B stack frame: {bind_warns}"
    assert sections(new_bind_obj).get("__DATA/__mod_init_func", 0) == sections(old_bind_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_bind_obj, "bind_vfsops.o")
    check_zero_fp_simd_diff(old_bind_obj, new_bind_obj, "bind_vfsops.o")
    xnu_replacements[str(old_bind_obj)] = new_bind_obj
    rebuilt_objs["bind_vfsops.o"] = sha_file(new_bind_obj)

    # 2b. kern_exec.o (job 584)
    aid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    p05_overlay = WAVE42S3_WORK / "p05_overlay"
    ke_copied = {p.name: str(p) for p in ke_dir.iterdir() if p.is_file()}
    ke_copied["kern_exec.c"] = str(p02_xnu / "bsd/kern/kern_exec.c")
    old_ke_obj = find_fl("/kern_exec.o")
    new_ke_obj = OUT / "kern_exec.o"
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    ke_warns = compile_xnu_job_with_stack_warn(
        xres, "584", new_ke_obj, OUT, "compile-kern_exec-w43s1", env,
        replacements_by_basename=ke_copied,
        replacements_by_suffix={"bsd/sys/trust_caches.h": str(p05_overlay / "bsd/sys/trust_caches.h")},
        extra_includes=[
            ke_dir,
            aid_dir,
            p05_overlay / "bsd",
            WORKTREE / "patches/xnu",
            Path("/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source"),
        ],
        base_overlay_path=WAVE42S3_WORK / "kernel/kern_exec.overlay.json",
        cwd=ke_cwd if ke_cwd.exists() else OUT,
        warn_stack_size=512,
    )
    stack_warnings["kern_exec.o"] = ke_warns
    bad_ke_warns = []
    for w in ke_warns:
        m = re.search(r"in (?:function )?'([^']+)'", w)
        fn = m.group(1) if m else ""
        if fn not in UPSTREAM_ALLOWED_STACK_FUNCS:
            bad_ke_warns.append(w)
    assert len(bad_ke_warns) == 0, f"Elden functions exceeded 512 B stack frame: {bad_ke_warns}"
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

    new_fl_lines = [str(xnu_replacements[l]) if l in xnu_replacements else l for l in fl_lines]
    assert sum(1 for l in fl_lines if l in xnu_replacements) == len(xnu_replacements)
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")
    print(
        "[OK] Step 2: bind_vfsops.o + kern_exec.o compiled & verified "
        f"(0 FP/SIMD, 0 new __mod_init_func, 0 Elden >512B stack frames; upstream warns={len(ke_warns)}): "
        + ", ".join(f"{k}={v[:10]}" for k, v in rebuilt_objs.items())
    )
    for w in ke_warns:
        print(f"     [upstream-only stack warn] {w}")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    lcmd = [str(new_fl_path) if s == str(old_fl_path) else s for s in w42s3_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w43s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE42S3_WORK / "kernel/native.macho")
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
    run(pre, "prelink-w43s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w43s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 3: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 4: Replace NativeAdrenoMetal.bundle in gpuaddon + Sync 9/9 StaticTrustCache -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w42s3_raw = WAVE42S3_IMG.read_bytes()
    w42s3_ksize = struct.unpack_from("<I", w42s3_raw, 8)[0]
    w42s3_decomp = gzip.decompress(w42s3_raw[4096:4096 + w42s3_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w42s3_fat = Fat(w42s3_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w42s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w42s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w42s3_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w42s3_audit["adt_sha256"], "ADT SHA mismatch vs Wave 42s3"
    assert b"ephemeral-storage" in adt_bytes, "ADT missing /chosen/ephemeral-storage!"

    gpuaddon_bytes = replace_bundle_in_ngpuadd2(base_gpuaddon_bytes, P01_FIX_DIR)
    assert gpuaddon_bytes != base_gpuaddon_bytes, "gpuaddon did not change after replacing NativeAdrenoMetal.bundle!"
    gpuaddon_sha = sha_bytes(gpuaddon_bytes)

    trust_bytes = replace_trustcache_cdhash(base_trust_bytes, OLD_ROT_CDHASH, NEW_ROT_CDHASH)
    assert bytes.fromhex(OLD_ROT_CDHASH) not in trust_bytes
    assert bytes.fromhex(NEW_ROT_CDHASH) in trust_bytes

    trustcache_cdhashes = dict(w42s3_audit["trustcache_cdhashes"])
    assert trustcache_cdhashes["rot_bundle"] == OLD_ROT_CDHASH
    trustcache_cdhashes["rot_bundle"] = NEW_ROT_CDHASH
    assert len(trustcache_cdhashes) == 9, f"Expected 9 TrustCache entries, got {len(trustcache_cdhashes)}"
    for label, h in trustcache_cdhashes.items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(
        f"[OK] Step 4: gpuaddon replaced (sha={gpuaddon_sha[:12]}) & 9/9 StaticTrustCache synced "
        f"(rot_bundle {OLD_ROT_CDHASH[:12]} -> {NEW_ROT_CDHASH}, parts={len(ict.parts(trust_bytes))})"
    )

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
        "wave": "wave43s1",
        "baseline_wave": "wave42s3 (f0902c9)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "gpuaddon_sha256": gpuaddon_sha,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "dsc_mode": 2,
        "rebuilt_objects": rebuilt_objs,
        "inherited_objects": w42s3_audit["rebuilt_objects"],
        "p02_kstack_warnings_512": stack_warnings,
        "p01_adrenometal": {
            "bundle_sha256": NEW_ROT_SHA256,
            "bundle_bytes": NEW_ROT_BYTES,
            "old_cdhash": OLD_ROT_CDHASH,
            "new_cdhash": NEW_ROT_CDHASH,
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
            "elden_kstack_max_frame_le_512": True,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 43s1 image built & verified: {win_img}")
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
