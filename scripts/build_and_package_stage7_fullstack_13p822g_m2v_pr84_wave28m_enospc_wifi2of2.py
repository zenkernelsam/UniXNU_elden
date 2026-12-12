#!/usr/bin/env python3
"""Wave 28m (ENOSPC Fix + Wallpaper Resnap w28m + Wi-Fi 2/2 Settle/PreStats/Stall-Rejoin on top of Wave 28k+28l b04285a/db56fac):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00> +
/product/artwork-display-gamut="sRGB\\0", TouchSource.py::route()-derived
EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd... untouched, 0 FP/SIMD,
0 new __DATA,__mod_init_func, Prelink 30/30, boot_args <= 1023 B +
elden-ui-replay=1 + elden-frame-preview=1):

  1. XNU unit 584 (kern_exec.o) incremental rebuild:
     - 0001: owner-staged-apps=1 zero-copy read-only bindfs union of OS /private/var/staged_system_apps
       over /Applications (replaces sheng-staged-apps=1 copy), 512 MiB free-space floor + ENOSPC early
       abort for manual sheng-staged-apps=1, and one-time idempotent cleanup of leftover partial
       /private/var/staged_system_apps on 2 GiB disk1s1 (.elden_staged_cleanup_w28m).
     - 0002: PosterBoard black-snapshot cleanup marker bumped to w28m (.elden_poster_snap_clean_w28m,
       strictly SNAPSHOT_GALLERY* under descriptors/staticdescriptors only, never configurations/) +
       post-union bindfs penetration probe for wallpaper-834-bg/fg main.caml (wallpaper_any_submounts).
  2. Wi-Fi Station.o incremental rebuild -> libEldenPcie.a:
     - 01-wifi-2of2: TX EAPOL settle window 150ms -> 300ms, pre_stats_sent reset on !dp.txReady,
       and stage=714 HANDSHAKE_STALL 3500ms watchdog self-healing teardown/rejoin.
  3. Full reuse of verified Wave 28k+28l (b04285a) objects & assets:
     - bind_vfsops.o, libShengUfs.a, libNativeLegacyDisplay.late.a (EldenHidGlue.o, EldenDisplayGlue.o,
       EldenKeyEventsGlue.o 2 GiB, NativeHidInput.late.o, auto-rotate, non-blocking TearWait,
       EldenNvtDmaRoute.o), libEldenGpu.a (NativeAdrenoPublish.o), ADT, trustcache, and
       wallpaper-834-bg/fg NGPUADD2 gpuaddon.
"""
from pathlib import Path
import gzip, hashlib, json, os, plistlib, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
OBJDUMP = LLVM_BIN / "llvm-objdump"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import libexec_overlay_contract
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    PR84_ARTIFACTS,
    unpack_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
    WORK as WAVE28_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    WORK as WAVE28J_WORK,
    NEW_BT_SCAN_HEX,
    OLD_BT_SCAN_HEX,
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28k_wallpaper_widgets_uiauto import (
    WORK as WAVE28K_WORK,
    OUT_WIN as WAVE28K_OUT_WIN,
    IMG_NAME as WAVE28K_IMG_NAME,
    FAT16_SAFE_CEILING_BYTES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30e_ui_wallpaper_chronod_tz import (
    WORK as WAVE30E_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28m (ENOSPC+WP+WiFi2of2)"

KERN_EXEC_W28M_STAGED_BLOCK = """/* Wave 28m: One-time idempotent cleanup of leftover partial /private/var/staged_system_apps files
 * written onto 2 GiB disk1s1 by Wave 28k's sheng-staged-apps=1. Pure-scalar ARM64, iterative
 * (no kernel-stack recursion), never follows symlinks, never crosses mounts. */
static const char elden_staged_cleanup_marker[] = "/private/var/db/.elden_staged_cleanup_w28m";
#define ELDEN_STAGED_CLEAN_POOL (1024 * 1024)
#define ELDEN_STAGED_CLEAN_DIRS 8192
static int
elden_staged_unlink_or_rmdir(proc_t p, user_addr_t scratch, const char *path, int is_dir)
{
\tint32_t res = 0;
\tint err = copyout(path, scratch + 0xa00, strlen(path) + 1);
\tif (err) {
\t\treturn err;
\t}
\tif (is_dir) {
\t\tstruct rmdir_args rm = {.path = scratch + 0xa00};
\t\terr = rmdir(p, &rm, &res);
\t} else {
\t\tstruct unlink_args ul = {.path = scratch + 0xa00};
\t\terr = unlink(p, &ul, &res);
\t}
\treturn err == ENOENT ? 0 : err;
}
static void
elden_staged_apps_cleanup_once(proc_t p, user_addr_t scratch, mount_t data_mount)
{
\tvfs_context_t ctx = vfs_context_current();
\tvnode_t vp = NULLVP;
\tif (!vnode_lookup(elden_staged_cleanup_marker, VNODE_LOOKUP_NOFOLLOW, &vp, ctx)) {
\t\tvnode_put(vp);
\t\tprintf("ELDEN_STAGED_CLEAN clean=0 marker=w28m files=0 dirs=0 err=0\\n");
\t\treturn;
\t}
\tunsigned rm_files = 0, rm_dirs = 0;
\tint clean_err = 0;
\tvnode_t root_vp = NULLVP;
\tint lerr = vnode_lookup("/private/var/staged_system_apps", VNODE_LOOKUP_NOFOLLOW, &root_vp, ctx);
\tif (!lerr) {
\t\tint valid_root = (vnode_vtype(root_vp) == VDIR && vnode_mount(root_vp) == data_mount);
\t\tvnode_put(root_vp);
\t\tif (valid_root) {
\t\t\tchar *pool = kalloc_data(ELDEN_STAGED_CLEAN_POOL, Z_WAITOK);
\t\t\tuint32_t *at = kalloc_data(ELDEN_STAGED_CLEAN_DIRS * sizeof(uint32_t), Z_WAITOK);
\t\t\tuint8_t *entries = kalloc_data(8192, Z_WAITOK);
\t\t\tchar *path = kalloc_data(MAXPATHLEN, Z_WAITOK);
\t\t\tif (pool && at && entries && path) {
\t\t\t\tuint32_t used = 0, count = 0;
\t\t\t\tstatic const char base_dir[] = "/private/var/staged_system_apps";
\t\t\t\tmemcpy(pool, base_dir, sizeof(base_dir));
\t\t\t\tat[count++] = 0;
\t\t\t\tused = (uint32_t)sizeof(base_dir);
\t\t\t\tfor (uint32_t idx = 0; idx < count; ++idx) {
\t\t\t\t\tconst char *cur = pool + at[idx];
\t\t\t\t\tvnode_t dvp = NULLVP;
\t\t\t\t\tif (vnode_lookup(cur, VNODE_LOOKUP_NOFOLLOW, &dvp, ctx)) {
\t\t\t\t\t\tcontinue;
\t\t\t\t\t}
\t\t\t\t\tif (vnode_vtype(dvp) != VDIR || vnode_mount(dvp) != data_mount) {
\t\t\t\t\t\tvnode_put(dvp);
\t\t\t\t\t\tcontinue;
\t\t\t\t\t}
\t\t\t\t\tif (!VNOP_OPEN(dvp, FREAD, ctx)) {
\t\t\t\t\t\toff_t off = 0;
\t\t\t\t\t\tfor (int eof = 0; !eof;) {
\t\t\t\t\t\t\tuio_t uio = uio_create(1, off, UIO_SYSSPACE, UIO_READ);
\t\t\t\t\t\t\tif (!uio) {
\t\t\t\t\t\t\t\tclean_err = ENOMEM;
\t\t\t\t\t\t\t\tbreak;
\t\t\t\t\t\t\t}
\t\t\t\t\t\t\tuio_addiov(uio, CAST_USER_ADDR_T(entries), 8192);
\t\t\t\t\t\t\tint cnt = 0;
\t\t\t\t\t\t\tint rerr = vnode_readdir64(dvp, uio, VNODE_READDIR_EXTENDED, &eof, &cnt, ctx);
\t\t\t\t\t\t\tuint32_t filled = 8192 - (uint32_t)uio_resid(uio);
\t\t\t\t\t\t\toff = uio_offset(uio);
\t\t\t\t\t\t\tuio_free(uio);
\t\t\t\t\t\t\tif (rerr || !filled) {
\t\t\t\t\t\t\t\tif (rerr && !clean_err) clean_err = rerr;
\t\t\t\t\t\t\t\tbreak;
\t\t\t\t\t\t\t}
\t\t\t\t\t\t\tfor (uint32_t pos = 0; pos + offsetof(struct direntry, d_name) < filled;) {
\t\t\t\t\t\t\t\tstruct direntry *ent = (struct direntry *)(entries + pos);
\t\t\t\t\t\t\t\tif (!ent->d_reclen || pos + ent->d_reclen > filled) {
\t\t\t\t\t\t\t\t\tbreak;
\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t\tpos += ent->d_reclen;
\t\t\t\t\t\t\t\tconst char *name = ent->d_name;
\t\t\t\t\t\t\t\tif (!ent->d_ino || !strcmp(name, ".") || !strcmp(name, "..")) {
\t\t\t\t\t\t\t\t\tcontinue;
\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t\tint n = snprintf(path, MAXPATHLEN, "%s/%s", cur, name);
\t\t\t\t\t\t\t\tif (n <= 0 || (size_t)n >= MAXPATHLEN) {
\t\t\t\t\t\t\t\t\tcontinue;
\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t\tvnode_t cvp = NULLVP;
\t\t\t\t\t\t\t\tif (!vnode_lookupat(name, VNODE_LOOKUP_NOFOLLOW | VNODE_LOOKUP_NOCROSSMOUNT, &cvp, ctx, dvp)) {
\t\t\t\t\t\t\t\t\tenum vtype vt = vnode_vtype(cvp);
\t\t\t\t\t\t\t\t\tint same_mnt = (vnode_mount(cvp) == data_mount);
\t\t\t\t\t\t\t\t\tvnode_put(cvp);
\t\t\t\t\t\t\t\t\tif (!same_mnt) continue;
\t\t\t\t\t\t\t\t\tif (vt == VDIR) {
\t\t\t\t\t\t\t\t\t\tsize_t plen = (size_t)n + 1;
\t\t\t\t\t\t\t\t\t\tif (count < ELDEN_STAGED_CLEAN_DIRS && ELDEN_STAGED_CLEAN_POOL - used >= plen) {
\t\t\t\t\t\t\t\t\t\t\tmemcpy(pool + used, path, plen);
\t\t\t\t\t\t\t\t\t\t\tat[count++] = used;
\t\t\t\t\t\t\t\t\t\t\tused += (uint32_t)plen;
\t\t\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t\t\t} else {
\t\t\t\t\t\t\t\t\t\tint uerr = elden_staged_unlink_or_rmdir(p, scratch, path, 0);
\t\t\t\t\t\t\t\t\t\tif (!uerr) rm_files++;
\t\t\t\t\t\t\t\t\t\telse if (!clean_err) clean_err = uerr;
\t\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\tVNOP_CLOSE(dvp, FREAD, ctx);
\t\t\t\t\t}
\t\t\t\t\tvnode_put(dvp);
\t\t\t\t}
\t\t\t\tfor (uint32_t idx = count; idx > 0; --idx) {
\t\t\t\t\tint derr = elden_staged_unlink_or_rmdir(p, scratch, pool + at[idx - 1], 1);
\t\t\t\t\tif (!derr) rm_dirs++;
\t\t\t\t\telse if (!clean_err) clean_err = derr;
\t\t\t\t}
\t\t\t} else {
\t\t\t\tclean_err = ENOMEM;
\t\t\t}
\t\t\tif (path) kfree_data(path, MAXPATHLEN);
\t\t\tif (entries) kfree_data(entries, 8192);
\t\t\tif (at) kfree_data(at, ELDEN_STAGED_CLEAN_DIRS * sizeof(uint32_t));
\t\t\tif (pool) kfree_data(pool, ELDEN_STAGED_CLEAN_POOL);
\t\t}
\t}
\t(void)elden_staged_unlink_or_rmdir(p, scratch, native_staged_apps_marker, 0);
\tif (!clean_err) {
\t\tvnode_t marker = NULLVP;
\t\tint merr = vnode_open(elden_staged_cleanup_marker, O_CREAT | O_TRUNC | FWRITE | O_NOFOLLOW, 0644, 0, &marker, ctx);
\t\tif (!merr) {
\t\t\t(void)VNOP_FSYNC(marker, MNT_WAIT, ctx);
\t\t\tmerr = vnode_close(marker, FWRITE, ctx);
\t\t}
\t\tif (merr) clean_err = merr;
\t}
\tstruct vfsstatfs *sf = vfs_statfs(data_mount);
\tuint64_t free_mib = sf ? (((uint64_t)sf->f_bavail * (uint64_t)sf->f_bsize) >> 20) : 0;
\tprintf("ELDEN_STAGED_CLEAN clean=1 marker=w28m files=%u dirs=%u err=%d free_mib=%llu\\n",
\t    rm_files, rm_dirs, clean_err, (unsigned long long)free_mib);
}
/* Wave 28m: Zero-copy read-only bindfs union of OS /private/var/staged_system_apps over /Applications
 * (adapted from UniXNU-sheng owner-staged-apps=1). Mounted BEFORE Data covers /private/var; writes 0 B to disk1s1. */
volatile int native_staged_union_stage = 0;
volatile int native_staged_union_status = -1;
static void
native_staged_apps_union(proc_t p, user_addr_t scratch)
{
\tuint32_t enabled = 0;
\tif (!PE_parse_boot_argn("owner-staged-apps", &enabled, sizeof(enabled)) || enabled != 1) {
\t\treturn;
\t}
\tstatic const char source[] = "/private/var/staged_system_apps", point[] = "/Applications";
\tnative_gpu_addon_mount(p, scratch, 0x800, source, sizeof(source), point, sizeof(point),
\t    "/Applications/Preferences.app/Info.plist", "/Applications/Weather.app/Info.plist",
\t    &native_staged_union_stage, &native_staged_union_status);
\tprintf("ELDEN_STAGED_UNION stage=%d status=%d\\n", native_staged_union_stage, native_staged_union_status);
}
"""


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Verify untouched Layer 1 UEFI FD, DTS wireless nodes, shutdown bindfs
    # ------------------------------------------------------------------
    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    assert "owner-staged-apps=1" in BUILTIN_BOOT_ARGS_STR, "0001 patch missing owner-staged-apps=1!"
    assert "sheng-staged-apps=1" not in BUILTIN_BOOT_ARGS_STR, "legacy sheng-staged-apps=1 still in BUILTIN_BOOT_ARGS_STR!"
    print(f"[OK] Verified untouched Layer 1 UEFI FD ({uefi_fd_sha[:16]}...) & owner-staged-apps=1 in BUILTIN_BOOT_ARGS_STR")

    # ------------------------------------------------------------------
    # 2. Run ALL host C unit tests + ALL tools/device/test_*.py + AG-26 full scan
    # ------------------------------------------------------------------
    motion_dir = WORKTREE / "drivers/EldenMotion"
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    xnu_patch_dir = WORKTREE / "patches/xnu"
    pen_dir = WORKTREE / "drivers/EldenPen"
    pcie_dir = WORKTREE / "drivers/EldenPcie"
    fb_dir = WORKTREE / "drivers/EldenFramebuffer"

    host_suites = []
    for name, cflags, srcs, inc_dir, needle in [
        ("sensor_page_hid", [], ["SensorPageHid.c", "test_sensor_page_hid.c"], motion_dir, "[PASS]"),
        ("display_pacing_wave31a", [], ["EldenDisplay165HzPacing.c", "EldenPeriodEstimator.c", "EldenDisplayFlipFsm.c", "TestDisplayPacingWave31a.c"], fb_dir, "PASS"),
        ("pen_hid", ["-Wno-misleading-indentation"], ["HidReport.c", "TestHid.c"], pen_dir, "PASS:"),
        ("pcie_root", ["-Wno-misleading-indentation"], ["Phy.c", "TestRoot.c"], pcie_dir, "PASS"),
        ("charge_read", ["-Wno-misleading-indentation"], ["ChargeRead.c", "TestChargeRead.c"], pmic_dir, "PASS"),
        ("charge_poll", ["-Wno-misleading-indentation"], ["ChargeRead.c", "ChargePoll.c", "TestChargePoll.c"], pmic_dir, "PASS"),
        ("battery_snapshot", ["-Wno-misleading-indentation"], ["BatterySnapshot.c", "TestBatterySnapshot.c"], pmic_dir, "PASS"),
        ("battery_gate", ["-Wno-misleading-indentation"], ["BatterySnapshot.c", "TestBatteryGate.c"], pmic_dir, "PASS"),
        ("charger_efcc", [], ["EldenChargerEfccFsm.c", "TestChargerEfccFsm.c"], pmic_dir, "ALL WAVE 28E-1"),
        ("ag5_appleid", [], ["EldenCompatInject.c", "EldenAksCompat.c", "TestEldenAppleIdCompat.c"], appleid_dir, "68 CHECKS PASSED"),
        ("ag2_haptics", ["-lm"], ["EldenHapticsSafetyGate.c", "TestEldenHapticsSafetyGate.c"], haptics_dir, "0 FAILURES"),
        ("ag24_vfs_bulk", [], ["EldenVfsBulkEpoch.c", "TestEldenVfsBulkEpoch.c"], xnu_patch_dir, "PASS"),
    ]:
        tbin = OUT / f"test_{name}"
        extra_libs = [f for f in cflags if f.startswith("-l")]
        comp_flags = [f for f in cflags if not f.startswith("-l")]
        run([
            "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", *comp_flags,
            "-I", str(inc_dir),
            *[str(inc_dir / s) for s in srcs],
            *extra_libs,
            "-o", str(tbin),
        ], f"host-{name}-compile", OUT)
        tout = run([str(tbin)], f"host-{name}-run", OUT)
        assert needle in tout.upper(), f"Host test {name} failed: {tout}"
        host_suites.append(f"test_{name}")

    device_py_tests = sorted((WORKTREE / "tools/device").glob("test_*.py"))
    assert device_py_tests, "No tools/device/test_*.py found!"
    py_test_names = []
    py_test_skipped = []
    for tpath in device_py_tests:
        try:
            run([sys.executable, str(tpath)], f"py-{tpath.stem}", OUT, cwd=WORKTREE / "tools/device")
            py_test_names.append(tpath.name)
        except RuntimeError as exc:
            if "ModuleNotFoundError: No module named 'serial'" in str(exc):
                py_test_skipped.append(tpath.name)
            else:
                raise
    for must_pass in ("test_frame_budget.py", "test_frame_control_interleave.py", "test_frame_discontinuities.py", "test_usb_console_lines.py", "test_usb_control_requests.py"):
        assert must_pass in py_test_names, f"Required Wave 28k/28m test did not run: {must_pass}"
    print(
        f"[OK] All {len(host_suites)} C host suites + {len(py_test_names)}/{len(device_py_tests)} "
        f"tools/device Python tests PASSED (WSL skipped pyserial-only: {py_test_skipped})"
    )

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # ------------------------------------------------------------------
    # 3. Load Wave 28k+28l link-command.json and verify reused archives/objects
    # ------------------------------------------------------------------
    w28k_lcmd = json.loads((WAVE28K_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28k_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    ufs_arg = next(s for s in w28k_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    pcie_arg = next(s for s in w28k_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    gpu_arg = next(s for s in w28k_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    reused_disp_ar = Path(disp_arg.split(",", 2)[2])
    reused_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    reused_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    for ar_p in (reused_disp_ar, reused_ufs_ar, old_pcie_ar, reused_gpu_ar):
        assert ar_p.is_file(), f"Missing Wave 28k+28l archive: {ar_p}"

    # Hard-assert Wave 28k+28l / 28j invariants inside reused libNativeLegacyDisplay.late.a
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    ks_mod = load_py_module("elden_keystore_patch", WORKTREE / "drivers/EldenKeyStore/SourcePatch.py")
    ks_glue_bytes, n_ks_pred = guard_mod.patch(ks_mod.glue())
    assert n_ks_pred == 2 and b"2147483648ULL" in ks_glue_bytes and b"536870912ULL" not in ks_glue_bytes
    ks_raw = subprocess.check_output([str(LLVM_AR), "p", str(reused_disp_ar), "EldenKeyEventsGlue.o"])
    assert b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x" in ks_raw
    hid_raw = subprocess.check_output([str(LLVM_AR), "p", str(reused_disp_ar), "NativeHidInput.late.o"])
    assert b"KeyboardEnabledByEvent" in hid_raw and b"kbd-gate=%u" in hid_raw and NEW_CONSUMER_DESC in hid_raw
    dma_obj_tmp = OUT / "EldenNvtDmaRoute.check.o"
    dma_obj_tmp.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(reused_disp_ar), "EldenNvtDmaRoute.o"]))
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj_tmp)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    dma_obj_tmp.unlink()
    print("[OK] Verified reused Wave 28k+28l archives (Keystore 2 GiB, vkbd gate, EldenNvtDmaRoute.o, GPU, UFS, bind_vfsops.o)")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())

    # ------------------------------------------------------------------
    # 4. Incrementally rebuild XNU unit 584 (kern_exec.o):
    #    - Patch 0001: owner-staged-apps=1 union + 512 MiB floor + ENOSPC abort + w28m cleanup
    #    - Patch 0002: PosterBoard .elden_poster_snap_clean_w28m + wallpaper_any_submounts probe
    #    - Preserves all Wave 28k/28j/13 mounts, HKT tzinit, coreduetd unban, BT runtime payload
    # ------------------------------------------------------------------
    w30e_hdr = WAVE30E_WORK / "kernel/EldenWave30eUiPayload.h"
    assert w30e_hdr.is_file(), f"Missing {w30e_hdr}"
    wp_hdr_path = OUT / "EldenWave30eUiPayload.h"
    shutil.copy2(w30e_hdr, wp_hdr_path)
    w30e_hdr_txt = wp_hdr_path.read_text(encoding="utf-8")
    m_wp = re.search(r"elden_w30e_wallpaper_plist\[\]\s*=\s*\{([^}]+)\};", w30e_hdr_txt)
    assert m_wp, "elden_w30e_wallpaper_plist array not found in EldenWave30eUiPayload.h"
    wp_plist_raw = bytes(int(x.strip(), 0) for x in m_wp.group(1).split(",") if x.strip())
    wp_check = plistlib.loads(wp_plist_raw)
    assert (
        wp_check.get("screenClass") == "any"
        and wp_check.get("logicalScreenClass") == "any"
        and "productTypes" not in wp_check
        and "unsupportedProductTypes" not in wp_check
    ), f"Wallpaper.plist sanitization failed: {wp_check!r}"
    wp_ui_meta = {"bytes": len(wp_plist_raw), "screenClass": "any", "logicalScreenClass": "any", "productTypes_absent": True}

    snippet_mod = load_py_module(
        "wave28j_coreduetd_snippet",
        AG_WORK / "wave28j-ui-fixes/wave28j-coreduetd-unban-snippet.py",
    )
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28m_text, rendered_policy, policy_bytes_len, disabled_services, log_marker = (
        snippet_mod.build_wave28j_watchdog_policy(wd_src.read_text(encoding="utf-8"), BUILTIN_BOOT_ARGS_STR)
    )
    assert ".elden_poster_snap_clean_w28m" in wd_w28m_text
    assert "ELDEN_POSTER_SNAP clean=1 marker=w28m removed=%u err=%d" in wd_w28m_text
    assert "configurations" not in wd_w28m_text.split("elden_poster_snap_clean_w28k", 1)[1].split("static int", 1)[0]
    wd_bytes, wd_n = guard_mod.patch(wd_w28m_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    w30e_icon_stage = WAVE30E_WORK / "kernel/EldenIconCpuStage.inc"
    assert w30e_icon_stage.is_file()
    new_icon_stage_file = OUT / "EldenIconCpuStage.inc"
    shutil.copy2(w30e_icon_stage, new_icon_stage_file)

    wt_overlays = (WORKTREE / "patches/xnu/EldenWave30eUiOverlays.inc").read_text(encoding="utf-8")
    assert "elden_w30e_verify_bindfs_present(" in wt_overlays and "wallpaper_any_submounts" in wt_overlays

    new_bt_payload_h = WAVE28J_WORK / "kernel/EldenBtRuntimePayload.h"
    new_bt_guard_h = WAVE28J_WORK / "kernel/EldenBtTextGuard.h"
    assert new_bt_payload_h.is_file() and new_bt_guard_h.is_file()

    # Verify worktree kern_exec.c has Patch 0001 and apply the exact 4 hunks onto Wave 28k kern_exec.c
    wt_ke = (WORKTREE / "profiles/v91/sources/xnu/kern_exec.c").read_text(encoding="utf-8")
    for req_s in ("elden_staged_apps_cleanup_once(", "native_staged_apps_union(", "ELDEN_STAGED_COPY refused_low_space"):
        assert req_s in wt_ke, f"Worktree kern_exec.c missing {req_s}"
    ke_src = (WAVE28K_WORK / "kernel/kern_exec.c").read_text(encoding="utf-8")
    for old_s, new_s, lbl in [
        (
            "\t\t\tif (child_error) {\n"
            "\t\t\t\tnative_staged_apps_fail(child_error);\n"
            "\t\t\t}\n"
            "\t\t\tpath[base] = '\\0';\n",
            "\t\t\tif (child_error) {\n"
            "\t\t\t\tnative_staged_apps_fail(child_error);\n"
            "\t\t\t}\n"
            "\t\t\tif (child_error == ENOSPC) {\n"
            "\t\t\t\terror = ENOSPC;\n"
            "\t\t\t\tbreak;\n"
            "\t\t\t}\n"
            "\t\t\tpath[base] = '\\0';\n",
            "enospc-dir-break",
        ),
        (
            "\t\twhile (pending.count) {\n",
            "\t\twhile (pending.count && native_staged_apps_error != ENOSPC) {\n",
            "enospc-walk-loop",
        ),
        (
            "static void\n"
            "native_staged_apps_prepare(proc_t p, user_addr_t scratch, mount_t data_mount)\n"
            "{\n"
            "\tuint32_t enabled = 0;\n"
            "\tif (!PE_parse_boot_argn(\"sheng-staged-apps\", &enabled, sizeof(enabled)) || enabled != 1) {\n"
            "\t\treturn;\n"
            "\t}\n"
            "\tvfs_context_t ctx = vfs_context_current();\n",
            KERN_EXEC_W28M_STAGED_BLOCK
            + "static void\n"
            "native_staged_apps_prepare(proc_t p, user_addr_t scratch, mount_t data_mount)\n"
            "{\n"
            "\tuint32_t enabled = 0;\n"
            "\tif (!PE_parse_boot_argn(\"sheng-staged-apps\", &enabled, sizeof(enabled)) || enabled != 1) {\n"
            "\t\telden_staged_apps_cleanup_once(p, scratch, data_mount);\n"
            "\t\treturn;\n"
            "\t}\n"
            "\t/* Hard free-space floor (512 MiB) so manual sheng-staged-apps=1 can never exhaust 2 GiB disk1s1. */\n"
            "\tstruct vfsstatfs *sf = vfs_statfs(data_mount);\n"
            "\tuint64_t free_bytes = sf ? ((uint64_t)sf->f_bavail * (uint64_t)sf->f_bsize) : 0;\n"
            "\tif (free_bytes < (UINT64_C(512) << 20)) {\n"
            "\t\tnative_staged_apps_error = ENOSPC;\n"
            "\t\tnative_staged_apps_stage = -3;\n"
            "\t\tprintf(\"ELDEN_STAGED_COPY refused_low_space free_mib=%llu need_mib=512\\n\",\n"
            "\t\t    (unsigned long long)(free_bytes >> 20));\n"
            "\t\treturn;\n"
            "\t}\n"
            "\tvfs_context_t ctx = vfs_context_current();\n",
            "staged-union-and-cleanup",
        ),
        (
            "\t    (error = copyout(\"/private/var\", request.path, 13)) ||\n"
            "\t    (error = copyout(device_path, spec, strlen(device_path) + 1)) ||\n"
            "\t    (error = copyout(payload, request.data, sizeof(payload)))) goto done;\n"
            "\tnative_owner_data_stage = 2;\n",
            "\t    (error = copyout(\"/private/var\", request.path, 13)) ||\n"
            "\t    (error = copyout(device_path, spec, strlen(device_path) + 1)) ||\n"
            "\t    (error = copyout(payload, request.data, sizeof(payload)))) goto done;\n"
            "\t/* Still the OS volume's /private/var before Data mounts over it. */\n"
            "\tnative_staged_apps_union(p, scratch);\n"
            "\tnative_owner_data_stage = 2;\n",
            "owner-data-call-union",
        ),
    ]:
        assert ke_src.count(old_s) == 1, f"kern_exec.c anchor mismatch ({lbl})"
        ke_src = ke_src.replace(old_s, new_s, 1)
    new_ke_c = OUT / "kern_exec.c"
    new_ke_c.write_text(ke_src, encoding="utf-8")

    ov = json.loads((WAVE28_WORK / "kernel/kern_exec.overlay.json").read_text())
    ke_swapped = wd_swapped = icon_swapped = bt_payload_swapped = bt_guard_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal ke_swapped, wd_swapped, icon_swapped, bt_payload_swapped, bt_guard_swapped
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "kern_exec.c":
                    n["external-contents"] = str(new_ke_c)
                    ke_swapped += 1
                elif bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(new_wd_file)
                    wd_swapped += 1
                elif bn == "EldenIconCpuStage.inc":
                    n["external-contents"] = str(new_icon_stage_file)
                    icon_swapped += 1
                elif bn == "EldenBtRuntimePayload.h":
                    n["external-contents"] = str(new_bt_payload_h)
                    bt_payload_swapped += 1
                elif bn == "EldenBtTextGuard.h":
                    n["external-contents"] = str(new_bt_guard_h)
                    bt_guard_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert ke_swapped >= 1 and wd_swapped >= 1 and icon_swapped >= 1 and bt_payload_swapped >= 1
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    new_kern_exec_obj = OUT / "kern_exec.o"
    kcmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    kcmd[kcmd.index("-ivfsoverlay") + 1] = str(ke_ov)
    kcmd[kcmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = kcmd.index("-cc1") + 1
    kcmd = kcmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + kcmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(kcmd, "kern-exec-compile-w28m", OUT, cwd=ke_cwd, env=env)
    verify_scalar_no_init(new_kern_exec_obj, OUT, "kern_exec.o")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28K_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        b"owner-staged-apps=1",
        b"/private/var/db/.elden_staged_cleanup_w28m",
        b"ELDEN_STAGED_CLEAN clean=1 marker=w28m files=%u dirs=%u err=%d free_mib=%llu",
        b"ELDEN_STAGED_UNION stage=%d status=%d",
        b"ELDEN_STAGED_COPY refused_low_space free_mib=%llu need_mib=512",
        b"/private/var/ngpu/wallpaper-834-bg",
        b"/private/var/ngpu/wallpaper-834-fg",
        b".elden_poster_snap_clean_w28m",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28m removed=%u err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any_submounts wp4=%d/%d wp5=%d/%d bg_err=%d fg_err=%d",
        b"SNAPSHOT_GALLERY",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        NEW_BT_SCAN_HEX.encode("ascii"),
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    assert b"sheng-staged-apps=1" not in ke_raw, "Unexpected sheng-staged-apps=1 in kern_exec.o"
    assert b"/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in ke_raw
    assert OLD_BT_SCAN_HEX.encode("ascii") not in ke_raw
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] kern_exec.o (unit 584) rebuilt (Wave 28m ENOSPC+union+cleanup+w28m resnap+probe, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # 5. Incrementally rebuild Wi-Fi Station.o (300ms TX settle + pre_stats_sent reset +
    #    stage=714 HANDSHAKE_STALL 3500ms watchdog rejoin) -> libEldenPcie.a
    # ------------------------------------------------------------------
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    sys.path.insert(0, str(sta_root))
    import StationDiagnosticSource as sta_diag
    import StationWireSource as sta_wire
    import ProfileReadySource as sta_ready
    import StationOemEapolCritical as sta_oem
    import ScanHttDrain as sta_drain

    s1 = sta_diag.source((sta_root / "Station.cpp").read_bytes())
    s2 = sta_wire.station(s1)
    s3 = sta_ready.station(s2)
    assert hashlib.sha256(s3).hexdigest() == sta_oem.READY_SOURCE_SHA
    s4 = sta_oem.station(s3, oem_target_pdev=False, oem_tcl_v1=True)
    for req in (
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"EAPOL_PORT_RX gen/len/state/err",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
        b"rx_now-tx_ready_ms<300ull",
        b"if(!dp.txReady)pre_stats_sent=false;",
    ):
        assert req in s4, f"Wave 28m Wi-Fi marker {req!r} missing in derived Station.cpp!"
    assert b"rx_now-tx_ready_ms<150ull" not in s4, "Old 150ms settle still present in Station.cpp!"

    sta_build_dir = OUT / "wifi_station"
    (sta_build_dir / "portable/station/upstream").mkdir(parents=True)
    (sta_build_dir / "portable/upstream").mkdir(parents=True)
    (sta_build_dir / "net/upstream17").mkdir(parents=True)
    shutil.copy2(sta_root / "StationApi.h", sta_build_dir / "portable/station/StationApi.h")
    shutil.copy2(sta_root / "ProfileReady.h", sta_build_dir / "portable/station/ProfileReady.h")
    shutil.copy2(WORKTREE / "drivers/EldenWifi/net/upstream17/nw_abi.h", sta_build_dir / "net/upstream17/nw_abi.h")
    for p in sta_root.parent.glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable" / p.name)
    for p in (sta_root.parent / "upstream").glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable/upstream" / p.name)
    for p in (sta_root / "upstream").glob("*.h"):
        shutil.copy2(p, sta_build_dir / "portable/station/upstream" / p.name)
    (sta_build_dir / "portable/station/upstream/WifiDp.h").write_bytes(
        sta_oem.dp_header((sta_root / "upstream/WifiDp.h").read_bytes(), single_pdev_bank=True, oem_index_bank=True)
    )
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(
        sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(
        sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(
        sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes())
    )
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)
    new_sta_obj = OUT / "Station.o"
    run([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w28m", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    sta_raw = new_sta_obj.read_bytes()
    for req in (
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"EAPOL_PORT_RX gen/len/state/err",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
    ):
        assert req in sta_raw, f"Missing marker {req!r} in Station.o"
    new_sta_sha = sha_file(new_sta_obj)
    assert new_sta_sha != sha_file(old_sta_obj), "Station.o did not change!"

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    assert "_elden_wifi_portable_tick" in sta_defs and "_elden_wifi_station_connect" in sta_defs

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    weakened_count = weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar", OUT, cwd=pcie_ar_dir)
    print(f"[OK] libEldenPcie.a rebuilt (Wave 28m Wi-Fi 300ms settle + pre_stats reset + HANDSHAKE_STALL, weakened {weakened_count} syms, 0 FP/SIMD): Station={new_sta_sha[:12]}")

    # ------------------------------------------------------------------
    # 6. Link native.macho (swapping ONLY kern_exec.o & libEldenPcie.a),
    #    verify 0 new __mod_init_func vs Wave 28k+28l, Prelink 30/30, entry transform
    # ------------------------------------------------------------------
    fl_idx = next(i for i, s in enumerate(w28k_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w28k_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_ke = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        s = line.strip()
        if s.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_ke = True
        else:
            new_filelist_lines.append(line)
    assert swapped_ke, "filelist swap failed for kern_exec.o"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = list(w28k_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd = [f"-Wl,-force_load,{new_pcie_ar}" if s == pcie_arg else s for s in lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28m", OUT, OUT)

    w28k_native = WAVE28K_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28m_mi_sz = mod_init_size(OUT / "native.macho")
    w28k_mi_sz = mod_init_size(w28k_native)
    assert w28m_mi_sz == w28k_mi_sz, f"__DATA,__mod_init_func size changed: {w28k_mi_sz} -> {w28m_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        # Wave 28m markers
        b"owner-staged-apps=1",
        b"/private/var/db/.elden_staged_cleanup_w28m",
        b"ELDEN_STAGED_CLEAN clean=1 marker=w28m files=%u dirs=%u err=%d free_mib=%llu",
        b"ELDEN_STAGED_UNION stage=%d status=%d",
        b"ELDEN_STAGED_COPY refused_low_space free_mib=%llu need_mib=512",
        b".elden_poster_snap_clean_w28m",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28m removed=%u err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any_submounts wp4=%d/%d wp5=%d/%d bg_err=%d fg_err=%d",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
        # Inherited Wave 28k+28l markers
        b"/private/var/ngpu/wallpaper-834-bg",
        b"/private/var/ngpu/wallpaper-834-fg",
        b"ELDEN ACK TAP",
        b"ELDEN ACK SWIPE",
        b"ELDEN ACK FRAME",
        b"ELDEN_UI_REPLAY tap x=%u y=%u",
        b"ELDEN_UI_REPLAY swipe x1=%u y1=%u",
        b"ELDEN_FRAME_BEGIN",
        b"ELDEN_BAR_BEGIN",
        b"EAPOL_PORT_RX gen/len/state/err",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"ELDEN_GPU_PRESENT spike total_us=%llu lock_us=%llu map_us=%llu drain_us=%llu",
        # Inherited Wave 28j / 28i / 28h / 28g / 36d-Prep markers
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"KeyboardEnabledByEvent",
        b"kbd-gate=%u",
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        NEW_BT_SCAN_HEX.encode("ascii"),
        bytes.fromhex(NEW_BT_SCAN_HEX),
        log_marker.encode("ascii"),
        b"ELDEN_MOTION_HID interval-catch kind=%u(%s) hz=%u",
        b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x",
        b"ELDEN_TEAR_WAIT defer count=%llu line=%u sleep_us=%u max_us=%u timeouts=%llu",
        NEW_CONSUMER_DESC,
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    assert b"sheng-staged-apps=1" not in native_bytes, "Unexpected sheng-staged-apps=1 in native.macho"
    assert b"<key>com.apple.coreduetd</key><true/>" not in native_bytes
    assert b"/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in native_bytes
    w28m_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28m_native_sha}")

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, PRELINK_TOOL / "emit_prelink.py",
        "--kernel", OUT / "native.macho",
        "--prelinked", ORIG_KC,
        "--slide=" + str(orig_meta["slide"]),
        "--output", OUT / "kernel.macho",
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w28m", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    cnt = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert cnt == 30

    entry_dir = WORK / "entry"
    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", entry_dir,
        "--clang", str(CLANG),
    ], "entry-transform-w28m", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    w28m_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28m_entry_sha}")

    # ------------------------------------------------------------------
    # 7. Reuse Wave 28k+28l ADT, trustcache & wallpaper-834-bg/fg gpuaddon,
    #    package FAT16 + AVB sign + full read-back verification
    # ------------------------------------------------------------------
    w28k_img = WAVE28K_OUT_WIN / WAVE28K_IMG_NAME
    assert w28k_img.is_file(), f"Missing Wave 28k+28l image: {w28k_img}"
    w28k_raw = w28k_img.read_bytes()
    w28k_ksz = struct.unpack_from("<I", w28k_raw, 8)[0]
    w28k_decomp = gzip.decompress(w28k_raw[4096:4096 + w28k_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28k_fat = Fat(w28k_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28k_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28k_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28k_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes
    verify_wave28j_adt(adt_bytes, adt_bytes, "pre-package Wave 28m ADT")

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    parent_boot_chain_location = metadata(stock_vbmeta)["chains"]["boot"][0]
    assert parent_boot_chain_location == 3

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w28 = set(TRIM_FLAGS) | {"elden-battery-current"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w28]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot_args exceeds 1023 B: {boot_args_bytes}"
    toks = new_args.split()
    for req_tok in MANDATORY_CMDLINE_TOKENS + (
        f"erto={RTC_OFFSET_SEC}", "elden-tear-wait=1", "elden-ui-replay=1", "elden-frame-preview=1",
    ):
        assert req_tok in toks, f"Missing required boot-arg token: {req_tok}"
    assert "efcc=1" not in toks
    assert "elden-haptics-attended=1" not in toks
    assert "elden-audio-attended=1" not in toks

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )

    loader_bytes = loader_path.read_bytes()
    data_bytes = data_path.read_bytes()
    total_fat_files_bytes = (
        len(loader_bytes) + len(template.encode("utf-8")) + len(ek_bytes)
        + len(data_bytes) + len(trust_bytes) + len(adt_bytes) + len(gpuaddon_bytes)
    )
    assert total_fat_files_bytes < FAT16_SAFE_CEILING_BYTES, (
        f"FAT16 payload exceeds 74 MiB ceiling: {total_fat_files_bytes / 1048576:.2f} MiB"
    )
    print(f"[OK] Reused NGPUADD2 ({len(gpuaddon_bytes) / 1048576:.2f} MiB); FAT16 total={total_fat_files_bytes / 1048576:.2f} MiB / 80.00 MiB")

    identity = (
        ek_bytes + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_files = {
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_bytes,
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    }
    fat_img = build_fat16_80m(fat_files)
    raw = shim + uefi_bytes + fat_img
    compressed = gzip.compress(raw, mtime=0)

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

    out_img = OUT_WIN / IMG_NAME
    shutil.copyfile(signed, out_img)
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296

    # 8. Full read-back verification of final AVB-signed image
    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_toml = rb_fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    assert "elden-ui-replay=1" in rb_toml and "elden-frame-preview=1" in rb_toml and "elden-tear-wait=1" in rb_toml
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == adt_bytes
    rb_adt_meta = verify_wave28j_adt(rb_adt, adt_bytes, "final AVB-signed image read-back ADT")
    rb_gpuaddon = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert rb_gpuaddon == gpuaddon_bytes
    rb_ngpu = unpack_ngpuadd2(rb_gpuaddon)
    assert "wallpaper-834-bg/main.caml" in rb_ngpu
    assert "wallpaper-834-bg/assets/Background Dark.png" in rb_ngpu
    assert "wallpaper-834-bg/assets/Background Light.png" in rb_ngpu
    assert "wallpaper-834-fg/main.caml" in rb_ngpu
    assert "wallpaper-834-fg/assets/Red Light.png" in rb_ngpu
    print("[OK] Final AVB-signed image read-back hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28m-enospc-wifi2of2",
        "baseline_commit": "db56fac",
        "wave28m_integration": {
            "owner_staged_apps_union": True,
            "sheng_staged_apps_removed_from_builtin": True,
            "enospc_512mib_floor_and_early_abort": True,
            "staged_apps_cleanup_once_marker": "/private/var/db/.elden_staged_cleanup_w28m",
            "posterboard_snapshot_cleanup_marker": "/private/var/mobile/Library/Caches/.elden_poster_snap_clean_w28m",
            "wallpaper_any_submounts_probe": True,
            "wallpaper_plist_sanitized": wp_ui_meta,
            "wifi_tx_eapol_settle_ms": 300,
            "wifi_pre_stats_sent_reset_on_not_txready": True,
            "wifi_stage714_handshake_stall_watchdog_ms": 3500,
            "fat16_used_bytes": total_fat_files_bytes,
            "fat16_used_mib": round(total_fat_files_bytes / 1048576, 2),
            "fat16_capacity_mib": 80.0,
            "fat16_ceiling_mib": 74.0,
            "adt_verified": rb_adt_meta,
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "Station.o": new_sta_sha,
            "native.macho": w28m_native_sha,
            "entry_kernel.macho": w28m_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "derived_touch_dma_route_preserved": True,
            "original_regions_preserved": cnt,
        },
        "host_unit_tests": {
            "c_suites_passed": len(host_suites),
            "c_suites": host_suites,
            "device_py_tests_passed": len(py_test_names),
            "device_py_tests": py_test_names,
        },
        "AG-26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
        },
        "dts_wireless": dts_meta,
        "overlay_contract": libexec_overlay_contract(),
        "shutdown_bindfs_verified": shutdown_meta,
        "layer1_darwinboot": {
            "uefi_fd_packaged_now": UEFI_EARLYWDT_FD.name,
            "uefi_fd_sha256": uefi_fd_sha,
            "uefi_fd_untouched": True,
            "uefi_fd_static_verify": uefi_fd_verify,
        },
        "image_path": f"{out_win_display}\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args": new_args.replace("@SESSION@", session),
        "boot_args_bytes": boot_args_bytes,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
        "efcc": 0,
        "charger_set": 0,
        "writes": 0,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B fat16={total_fat_files_bytes / 1048576:.2f}MiB/80MiB "
        f"guardrails_findings=0 host_tests={len(host_suites)}C+{len(py_test_names)}Py"
    )


if __name__ == "__main__":
    main()
