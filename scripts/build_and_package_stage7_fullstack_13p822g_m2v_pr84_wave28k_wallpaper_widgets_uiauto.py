#!/usr/bin/env python3
"""Wave 28k (Wallpaper + Widgets + UI Auto-Test RPC + Frame Preview on top of Wave 28j 64614d8):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00> +
/product/artwork-display-gamut="sRGB\\0", TouchSource.py::route()-derived
EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd... untouched, 0 FP/SIMD,
0 new __DATA,__mod_init_func, Prelink 30/30, boot_args <= 1023 B +
elden-ui-replay=1 + elden-frame-preview=1):

  1. XNU unit 691 (bind_vfsops.o):
     - 0001: bindfs_vget + preserve VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID
       (fixes LaunchServices/chronod "restricted" widgets) on top of Wave 30d AG-13/AG-8/monotonic.
  2. XNU unit 584 (kern_exec.o):
     - 0002: BUILTIN_KERNEL_ARGS includes sheng-staged-apps=1 (system app widgets).
     - 0003: native_gpu_addon4/5 mounts for 834w-1112h Background + Floating PNG layers +
       regenerated EldenWave30eUiPayload.h with Wallpaper.plist sanitized (screenClass/logicalScreenClass="any",
       productTypes/unsupportedProductTypes removed).
     - One-shot PosterBoard black-snapshot cleanup (.elden_poster_snap_clean_w28k marker,
       strictly unlinks SNAPSHOT_GALLERY* under descriptors/staticdescriptors only, never configurations/).
     - Inherits Wave 28j HKT tzinit, coreduetd unban (27 disabled), BT SUPPORT[37] bit 7 payload.
  3. USB / HID / Display RPC units (ShengUfs.o + EldenHidGlue.o + EldenDisplayGlue.o):
     - 0001-ui-autotest: arbitrary-coordinate tap <x> <y>, swipe <x1> <y1> <x2> <y2>,
       on-demand frame <session> capture with 64-frame budget under elden-ui-replay=1,
       and GOP frame-preview readback (elden-frame-preview=1 -> ELDEN_FRAME_BEGIN/ROW/END & ELDEN_BAR_BEGIN/ROW/END).
     - Inherits Wave 19 early-WDT handoff, Wave 28j Keystore 2 GiB, vkbd HID gate, Wave 28i auto-rotate &
       non-blocking TearWait, GPU kSrcSlots=32, Wi-Fi EAPOL single-flight, and EldenNvtDmaRoute.o.
  4. NGPUADD2 (kernel.macho.gpuaddon) & FAT16 80 MiB budget (< 74 MiB):
     - Lossless wallpaper-834-bg/ (main.caml + 2 PNGs, ~3.16 MiB).
     - Compact 0.5x 256-color FASTOCTREE RGBA-quantized wallpaper-834-fg/ (main.caml + 13 PNGs, ~1.00 MiB)
       when total FAT16 file sum remains safely < 74 MiB; automatic fallback to bg-only if budget tight.
"""
from pathlib import Path
import gzip, hashlib, importlib.util, io, json, os, plistlib, re, shutil, struct, subprocess, sys, zlib
from PIL import Image

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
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
    str(WORKTREE / "drivers/EldenGpu"),
]

import FrameSource
import RuntimeSource as gpu_rt_src
from MaintenanceSource import derive as maint_derive
from AbiParitySource import derive as abi_derive, copy_additive_headers as abi_copy_headers
from SubmitSource import submit_h as submit_header_derive
from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols, sections
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import libexec_overlay_contract
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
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
    WORK as WAVE19_WORK,
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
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
    OUT_WIN as WAVE28J_OUT_WIN,
    IMG_NAME as WAVE28J_IMG_NAME,
    NEW_BT_SCAN_HEX,
    OLD_BT_SCAN_HEX,
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30d_ui_bindfs_monotonic import (
    WORK as WAVE30D_WORK,
    BASE_BIND_VFSOPS_O,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30e_ui_wallpaper_chronod_tz import (
    WORK as WAVE30E_WORK,
    build_ui_overlays_header,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28k (Wallpaper+Widgets+UIAuto)"

WP_ASSETS_DIR = AG_WORK / "wave28k-wallpaper-assets"
WAVE13_KERN_EXEC_C = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave13/kernel/kern_exec.c")
ORIG_XNU_OV = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/source-overlay.json")
FAT16_SAFE_CEILING_BYTES = 74 * 1024 * 1024  # 74 MiB hard ceiling inside 80 MiB FAT16

BINDFS_VGET_FUNC = """/*
 * Lookup by file ID (fsgetpath, volfs paths). LaunchServices records a bundle's files by volume and file ID and resolves them
 * back through fsgetpath; without vfs_vget every bundle seen through a bind mount comes back unresolvable, so it is registered
 * with no platform and its plug-ins with no extension point (causing chronod to treat widget extensions as "restricted").
 * Pure-scalar ARM64, zero FP/SIMD. Adapted from UniXNU-sheng zzzz-sheng-ipados27-bringup.patch.
 */
static int
bindfs_vget(struct mount * mp, ino64_t ino, struct vnode ** vpp, vfs_context_t ctx)
{
\tstruct bind_mount * bindm = MOUNTTOBINDMOUNT(mp);
\tvnode_t lowervp = NULLVP;
\tchar * lowerpath = NULL;
\tchar * rootpath = NULL;
\tconst char * relative = NULL;
\tsize_t rootlen;
\tint len, error;

\t*vpp = NULLVP;
\tif (bindm == NULL || bindm->bindm_rootvp == NULLVP || bindm->bindm_lowerrootvp == NULLVP) {
\t\treturn ENOTSUP;
\t}
\terror = VFS_VGET(vnode_mount(bindm->bindm_lowerrootvp), ino, &lowervp, ctx);
\tif (error) {
\t\treturn error;
\t}
\tif (lowervp == bindm->bindm_lowerrootvp) {
\t\tvnode_put(lowervp);
\t\terror = vnode_get(bindm->bindm_rootvp);
\t\tif (error == 0) {
\t\t\t*vpp = bindm->bindm_rootvp;
\t\t}
\t\treturn error;
\t}
\tlowerpath = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_NOFAIL);
\trootpath = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_NOFAIL);
\tlen = MAXPATHLEN;
\terror = vn_getpath(lowervp, lowerpath, &len);
\tvnode_put(lowervp);
\tif (error == 0) {
\t\tlen = MAXPATHLEN;
\t\terror = vn_getpath(bindm->bindm_lowerrootvp, rootpath, &len);
\t}
\tif (error == 0) {
\t\trootlen = strlen(rootpath);
\t\tif (rootlen == 1 && rootpath[0] == '/') {
\t\t\trelative = lowerpath + 1;
\t\t} else if (strncmp(lowerpath, rootpath, rootlen) == 0 && lowerpath[rootlen] == '/') {
\t\t\trelative = lowerpath + rootlen + 1;
\t\t}
\t\terror = relative && *relative ? vnode_lookupat(relative, VNODE_LOOKUP_NOFOLLOW, vpp, ctx, bindm->bindm_rootvp) : ENOENT;
\t}
\tkfree_data(lowerpath, MAXPATHLEN);
\tkfree_data(rootpath, MAXPATHLEN);
\treturn error;
}
"""

KERN_EXEC_WP834_MOUNTS = """\t/* J317 / iPad8,1 (834w-1112h@2x~ipad) default iPadOS 17 wallpaper Background + Floating layers with PNG images in place
\t * of HEIC (no hardware HEVC decoder). Placed before native_gpu_addon3 to preserve Phase15LaunchSource.py tail anchor.
\t * Missing source dirs safely return ENOENT without panicking. Pure-scalar ARM64, zero FP/SIMD. */
\tstatic const char wp834_bg_source[] = "/private/var/ngpu/wallpaper-834-bg",
\t    wp834_bg_point[] = "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/"
\t    "7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/7570.iPadOS_17_Background-834w-1112h@2x~ipad.ca";
\tnative_gpu_addon_mount(p, scratch, 0x800, wp834_bg_source, sizeof(wp834_bg_source), wp834_bg_point, sizeof(wp834_bg_point),
\t    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/"
\t    "7570.iPadOS_17_Background-834w-1112h@2x~ipad.ca/index.xml",
\t    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/"
\t    "7570.iPadOS_17_Background-834w-1112h@2x~ipad.ca/main.caml", &native_gpu_addon4_stage, &native_gpu_addon4_status);
\tstatic const char wp834_fg_source[] = "/private/var/ngpu/wallpaper-834-fg",
\t    wp834_fg_point[] = "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/"
\t    "7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/7570.iPadOS_17_Floating-834w-1112h@2x~ipad.ca";
\tnative_gpu_addon_mount(p, scratch, 0x800, wp834_fg_source, sizeof(wp834_fg_source), wp834_fg_point, sizeof(wp834_fg_point),
\t    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/"
\t    "7570.iPadOS_17_Floating-834w-1112h@2x~ipad.ca/index.xml",
\t    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/"
\t    "7570.iPadOS_17_Floating-834w-1112h@2x~ipad.ca/main.caml", &native_gpu_addon5_stage, &native_gpu_addon5_status);
"""


def pad8(data: bytes) -> bytes:
    return data + bytes(-len(data) % 8)


def pack_ngpuadd2(entries: dict[str, tuple[int, bytes]]) -> tuple[bytes, dict]:
    files = sorted((name, mode, data) for name, (mode, data) in entries.items())
    body = bytearray()
    manifest = {}
    for name, mode, data in files:
        encoded = name.encode("utf-8") + b"\0"
        packed = zlib.compress(data, 9)
        body += struct.pack("<IIQQ", len(encoded), mode, len(data), len(packed)) + pad8(encoded) + pad8(packed)
        manifest[name] = {
            "mode": oct(mode),
            "bytes": len(data),
            "packed_bytes": len(packed),
            "sha256": sha_bytes(data),
        }
    blob = b"NGPUADD2" + struct.pack("<IIQ", len(files), 0, 24 + len(body)) + bytes(body)
    unpacked = unpack_ngpuadd2(blob)
    assert len(unpacked) == len(files)
    for name, mode, data in files:
        umode, udata = unpacked[name]
        assert umode == mode and udata == data
    return blob, manifest


def compress_fg_png_half_q256(src_path: Path) -> bytes:
    """Resize 4K Floating RGBA PNG by 0.5x (LANCZOS) and quantize to 256-color RGBA palette
    (FASTOCTREE + Floyd-Steinberg dithering), preserving full transparency via PNG tRNS.
    Round-trip verifies the output PNG decodes cleanly as valid RGBA.
    """
    with Image.open(src_path) as img:
        rgba = img.convert("RGBA")
        w = max(1, rgba.width // 2)
        h = max(1, rgba.height // 2)
        half = rgba.resize((w, h), Image.Resampling.LANCZOS)
        quant = half.quantize(
            colors=256,
            method=Image.Quantize.FASTOCTREE,
            dither=Image.Dither.FLOYDSTEINBERG,
        )
        buf = io.BytesIO()
        quant.save(buf, format="PNG", optimize=True, compress_level=9)
        out = buf.getvalue()
    with Image.open(io.BytesIO(out)) as check:
        assert check.format == "PNG" and check.size == (w, h)
        _ = check.convert("RGBA")
    return out


def build_wave28k_gpuaddon(base_blob: bytes, other_fat_bytes: int) -> tuple[bytes, dict, dict]:
    base_entries = unpack_ngpuadd2(base_blob)
    bg_dir = WP_ASSETS_DIR / "wallpaper-834-bg"
    fg_dir = WP_ASSETS_DIR / "wallpaper-834-fg"
    assert (bg_dir / "main.caml").is_file(), f"Missing {bg_dir / 'main.caml'}"
    assert (fg_dir / "main.caml").is_file(), f"Missing {fg_dir / 'main.caml'}"

    bg_entries = dict(base_entries)
    bg_files_added = []
    for p in sorted(x for x in bg_dir.rglob("*") if x.is_file()):
        rel = "wallpaper-834-bg/" + p.relative_to(bg_dir).as_posix()
        bg_entries[rel] = (0o644, p.read_bytes())
        bg_files_added.append(rel)
    assert len(bg_files_added) == 3, f"Expected main.caml + 2 PNGs in wallpaper-834-bg, got {bg_files_added}"

    bg_blob, bg_manifest = pack_ngpuadd2(bg_entries)
    assert other_fat_bytes + len(bg_blob) < FAT16_SAFE_CEILING_BYTES, (
        f"Even bg-only exceeds 74 MiB ceiling: {(other_fat_bytes + len(bg_blob)) / 1048576:.2f} MiB"
    )

    # Try adding compact 0.5x q256 wallpaper-834-fg/
    both_entries = dict(bg_entries)
    fg_files_added = []
    fg_raw_sum = 0
    fg_compact_sum = 0
    for p in sorted(x for x in fg_dir.rglob("*") if x.is_file()):
        rel = "wallpaper-834-fg/" + p.relative_to(fg_dir).as_posix()
        if p.suffix.lower() == ".png":
            fg_raw_sum += p.stat().st_size
            cdata = compress_fg_png_half_q256(p)
            fg_compact_sum += len(cdata)
            both_entries[rel] = (0o644, cdata)
        else:
            both_entries[rel] = (0o644, p.read_bytes())
        fg_files_added.append(rel)
    assert len(fg_files_added) == 14, f"Expected main.caml + 13 PNGs in wallpaper-834-fg, got {len(fg_files_added)}"

    both_blob, both_manifest = pack_ngpuadd2(both_entries)
    fg_delta_bytes = len(both_blob) - len(bg_blob)
    if fg_delta_bytes <= 8 * 1024 * 1024 and (other_fat_bytes + len(both_blob)) < FAT16_SAFE_CEILING_BYTES:
        wp_summary = {
            "bg_included": True,
            "bg_mode": "lossless",
            "bg_files": len(bg_files_added),
            "bg_delta_bytes": len(bg_blob) - len(base_blob),
            "fg_included": True,
            "fg_mode": "0.5x_fastoctree_q256_rgba",
            "fg_files": len(fg_files_added),
            "fg_raw_png_bytes": fg_raw_sum,
            "fg_compact_png_bytes": fg_compact_sum,
            "fg_delta_bytes": fg_delta_bytes,
            "gpuaddon_base_bytes": len(base_blob),
            "gpuaddon_final_bytes": len(both_blob),
        }
        return both_blob, both_manifest, wp_summary

    wp_summary = {
        "bg_included": True,
        "bg_mode": "lossless",
        "bg_files": len(bg_files_added),
        "bg_delta_bytes": len(bg_blob) - len(base_blob),
        "fg_included": False,
        "fg_mode": "skipped_fat16_budget",
        "fg_delta_bytes_if_added": fg_delta_bytes,
        "gpuaddon_base_bytes": len(base_blob),
        "gpuaddon_final_bytes": len(bg_blob),
    }
    return bg_blob, bg_manifest, wp_summary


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
    assert "sheng-staged-apps=1" in BUILTIN_BOOT_ARGS_STR, "0002 patch missing sheng-staged-apps=1!"
    print(f"[OK] Verified untouched Layer 1 UEFI FD ({uefi_fd_sha[:16]}...) & sheng-staged-apps=1 in BUILTIN_BOOT_ARGS_STR")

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
        assert must_pass in py_test_names, f"Required Wave 28k test did not run: {must_pass}"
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
    # Load Wave 28j link-command.json (inheriting ALL verified Wave 28j products!)
    # ------------------------------------------------------------------
    w28j_lcmd = json.loads((WAVE28J_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28j_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    ufs_arg = next(s for s in w28j_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    pcie_arg = next(s for s in w28j_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    gpu_arg = next(s for s in w28j_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")

    # ------------------------------------------------------------------
    # 3. Rebuild XNU unit 691 (bind_vfsops.o: 0001 bindfs_vget + persistent object IDs
    #    on top of Wave 30d AG-13 + AG-8 + monotonicclock)
    # ------------------------------------------------------------------
    wt_bind = (WORKTREE / "profiles/v91/sources/xnu/bindfs/bind_vfsops.c").read_text(encoding="utf-8")
    assert "bindfs_vget(" in wt_bind and ".vfs_vget" in wt_bind, "0001 patch missing in worktree bind_vfsops.c"

    bind_src = (WAVE30D_WORK / "kernel/bind_vfsops.c").read_text(encoding="utf-8")
    for old_s, new_s, lbl in [
        (
            "\t\t\t/* don't support vget */\n"
            "\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] &= ~(VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID);\n\n"
            "\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] |= VOL_CAP_FMT_HIDDEN_FILES; /* Always support UF_HIDDEN */\n\n"
            "\t\t\tcapabilities.valid[VOL_CAPABILITIES_FORMAT] &= ~(VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID);\n\n",
            "\t\t\t/* File IDs are the lower file system's and bindfs_vget resolves them, so persistent object IDs and paths\n"
            "\t\t\t * from IDs are kept (LaunchServices records bundles and widget extensions by volume + file ID). */\n"
            "\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] |= VOL_CAP_FMT_HIDDEN_FILES; /* Always support UF_HIDDEN */\n\n",
            "bindfs-persistent-object-ids",
        ),
        (
            "extern const struct vnodeopv_desc bindfs_vnodeop_opv_desc;\n",
            BINDFS_VGET_FUNC + "\nextern const struct vnodeopv_desc bindfs_vnodeop_opv_desc;\n",
            "bindfs-vget-fn",
        ),
        (
            "\t.vfs_sync               = bindfs_sync,\n\t.vfs_init               = bindfs_init,\n",
            "\t.vfs_sync               = bindfs_sync,\n\t.vfs_vget               = bindfs_vget,\n\t.vfs_init               = bindfs_init,\n",
            "bindfs-vfsops-vget",
        ),
    ]:
        assert bind_src.count(old_s) == 1, f"bind_vfsops.c anchor mismatch ({lbl})"
        bind_src = bind_src.replace(old_s, new_s, 1)
    patched_bind_c = OUT / "bind_vfsops.c"
    patched_bind_c.write_text(bind_src, encoding="utf-8")

    bov = json.loads(ORIG_XNU_OV.read_text())
    bswapped = 0
    def patch_bov(nodes):
        nonlocal bswapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "bind_vfsops.c":
                n["external-contents"] = str(patched_bind_c)
                bswapped += 1
            if "contents" in n:
                patch_bov(n["contents"])
    patch_bov(bov["roots"])
    assert bswapped >= 1
    bov["fallthrough"] = True
    bov_path = OUT / "bind_vfsops.overlay.json"
    bov_path.write_text(json.dumps(bov, indent=2) + "\n")

    new_bind_obj = OUT / "bind_vfsops.o"
    bcmd = list(xres["691"]["command"])
    bcmd[bcmd.index("-ivfsoverlay") + 1] = str(bov_path)
    bcmd[bcmd.index("-o") + 1] = str(new_bind_obj)
    bsd_dev_dir = Path(
        "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
        "cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"
    )
    ins_b = bcmd.index("-cc1") + 1
    bcmd = (
        bcmd[:ins_b]
        + ["-I", str(xnu_patch_dir), "-I", str(bsd_dev_dir)]
        + bcmd[ins_b:]
        + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    )
    run(bcmd, "bind-vfsops-compile-w28k", OUT, cwd=bsd_dev_dir if bsd_dev_dir.is_dir() else OUT, env=env)
    verify_scalar_no_init(new_bind_obj, OUT, "bind_vfsops.o")
    assert_zero_fp_simd_obj(new_bind_obj, "bind_vfsops.o")
    check_zero_fp_simd_diff(BASE_BIND_VFSOPS_O, new_bind_obj, "bind_vfsops.o")
    bind_nm = subprocess.check_output([str(LLVM_NM), str(new_bind_obj)], text=True)
    assert "_bindfs_vget" in bind_nm, "_bindfs_vget symbol missing in bind_vfsops.o!"
    bind_raw = new_bind_obj.read_bytes()
    assert b"ELDEN_BINDFS_IDENTITY path=%s" in bind_raw and b"monotonicclock_usecs" in bind_raw
    new_bind_sha = sha_file(new_bind_obj)
    print(f"[OK] bind_vfsops.o (unit 691) rebuilt (bindfs_vget + persistent IDs + AG-13/AG-8, 0 FP/SIMD): {new_bind_sha[:16]}...")

    # ------------------------------------------------------------------
    # 4. Rebuild XNU unit 584 (kern_exec.o: 0002 sheng-staged-apps=1,
    #    0003 834w-1112h wallpaper bg+fg mounts + sanitized Wallpaper.plist,
    #    PosterBoard .elden_poster_snap_clean_w28k cleanup, Wave 28j HKT/coreduetd/BT)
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
    wd_w28k_text, rendered_policy, policy_bytes_len, disabled_services, log_marker = (
        snippet_mod.build_wave28j_watchdog_policy(wd_src.read_text(encoding="utf-8"), BUILTIN_BOOT_ARGS_STR)
    )
    assert ".elden_poster_snap_clean_w28k" in wd_w28k_text
    assert "ELDEN_POSTER_SNAP clean=1 marker=w28k removed=%u err=%d" in wd_w28k_text
    assert "configurations" not in wd_w28k_text.split("elden_poster_snap_clean_w28k", 1)[1].split("static int", 1)[0]
    wd_bytes, wd_n = guard_mod.patch(wd_w28k_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    w30e_icon_stage = WAVE30E_WORK / "kernel/EldenIconCpuStage.inc"
    assert w30e_icon_stage.is_file()
    new_icon_stage_file = OUT / "EldenIconCpuStage.inc"
    shutil.copy2(w30e_icon_stage, new_icon_stage_file)

    # Reuse Wave 28j Patch 06 BT payload/guard headers
    new_bt_payload_h = WAVE28J_WORK / "kernel/EldenBtRuntimePayload.h"
    new_bt_guard_h = WAVE28J_WORK / "kernel/EldenBtTextGuard.h"
    assert new_bt_payload_h.is_file() and new_bt_guard_h.is_file()

    # Apply 0003 hunks onto Wave 13 kern_exec.c (verifying worktree kern_exec.c has them too)
    wt_ke = (WORKTREE / "profiles/v91/sources/xnu/kern_exec.c").read_text(encoding="utf-8")
    assert "native_gpu_addon4_stage" in wt_ke and "wallpaper-834-bg" in wt_ke and "wallpaper-834-fg" in wt_ke
    ke_src = WAVE13_KERN_EXEC_C.read_text(encoding="utf-8")
    ke_decl_anchor = "volatile int native_gpu_addon3_stage = 0;\nvolatile int native_gpu_addon3_status = -1;\n"
    ke_decl_new = (
        ke_decl_anchor
        + "volatile int native_gpu_addon4_stage = 0;\nvolatile int native_gpu_addon4_status = -1;\n"
        + "volatile int native_gpu_addon5_stage = 0;\nvolatile int native_gpu_addon5_status = -1;\n"
    )
    ke_mount_anchor = (
        '\tnative_gpu_addon_mount(p, scratch, 0x600, daemons_source, sizeof(daemons_source), daemons_point, sizeof(daemons_point),\n'
        '\t    "/System/Library/LaunchDaemons/com.apple.backboardd.plist",\n'
        '\t    "/System/Library/LaunchDaemons/org.blu-sharky.adrenoprobed.plist", &native_gpu_addon2_stage, &native_gpu_addon2_status);\n'
    )
    assert ke_src.count(ke_decl_anchor) == 1, "kern_exec.c decl anchor mismatch"
    assert ke_src.count(ke_mount_anchor) == 1, "kern_exec.c mount anchor mismatch"
    ke_src = ke_src.replace(ke_decl_anchor, ke_decl_new, 1).replace(ke_mount_anchor, ke_mount_anchor + KERN_EXEC_WP834_MOUNTS, 1)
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
    run(kcmd, "kern-exec-compile-w28k", OUT, cwd=ke_cwd, env=env)
    verify_scalar_no_init(new_kern_exec_obj, OUT, "kern_exec.o")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        b"sheng-staged-apps=1",
        b"/private/var/ngpu/wallpaper-834-bg",
        b"/private/var/ngpu/wallpaper-834-fg",
        b".elden_poster_snap_clean_w28k",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28k removed=%u err=%d",
        b"SNAPSHOT_GALLERY",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        NEW_BT_SCAN_HEX.encode("ascii"),
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    assert b"/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in ke_raw
    assert OLD_BT_SCAN_HEX.encode("ascii") not in ke_raw
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] kern_exec.o (unit 584) rebuilt (0002+0003+PosterSnapClean+Wave28j, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # 5. Rebuild ShengUfs.o (Wave 19 EldenSdamRecovery.inc + WORKTREE EldenUsbDebugXnu.inc)
    #    -> libShengUfs.a
    # ------------------------------------------------------------------
    w19_sdam = WAVE19_WORK / "ufs/EldenSdamRecovery.inc"
    wt_usb_inc = WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc"
    assert w19_sdam.is_file() and wt_usb_inc.is_file()
    assert b"ELDEN ACK TAP" in wt_usb_inc.read_bytes() and b"ELDEN ACK FRAME" in wt_usb_inc.read_bytes()

    # Derive the exact Stage 7 UFS source stack (queue + idle_normal + early_smmu) + Wave 19 SDAM + Wave 28k USB RPC
    for sub in ("drivers/EldenUfsWait", "drivers/EldenUfsQueue", "drivers/EldenUfsIdle", "drivers/EldenSmmu"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import NativeSource as ufs_q
    import IdleSource as ufs_ah8
    import EarlySource as ufs_smmu
    ufs_src_dir = OUT / "ufs_src"
    ufs_src_dir.mkdir()
    ufs_files = {
        "NativeUfs.cpp": ufs_smmu.ufs(),
        "RootCommands.h": ufs_q.commands(),
        "EldenUfsCompletion.inc": ufs_q.completion(),
        "RootQueue.h": ufs_q.root_queue(),
        "RootTransportLayout.h": ufs_q.layout(),
        "EldenQueuePrelude.inc": ufs_q.prelude(),
        "EldenPinnedRootXnu.inc": ufs_q.pinned_root(),
        "EldenUfsPrdtAlgorithm.h": ufs_q.header(),
        "TransferPoll.h": ufs_ah8.transfer(),
        "EldenUfsIdle.inc": ufs_ah8.normal_runtime(),
        "EldenSdamRecovery.inc": w19_sdam.read_bytes(),
        "EldenUsbDebugXnu.inc": wt_usb_inc.read_bytes(),
    }
    for fname, fdata in ufs_files.items():
        if fname != "EldenSdamRecovery.inc":
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    # Write exact Wave 19 EldenSdamRecovery.inc AFTER patch_ufs (already contains patch_ufs + Wave 19 early-WDT handoff)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(w19_sdam.read_bytes())

    ufs_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ucmd = list(res[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ucmd[ucmd.index("-ivfsoverlay") + 1]).read_text())
    swapped_names = set()
    def patch_ufs_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ufs_files:
                    n["external-contents"] = str(ufs_src_dir / bn)
                    swapped_names.add(bn)
            if "contents" in n:
                patch_ufs_ov(n["contents"])
    patch_ufs_ov(ufs_ov["roots"])
    for must_swap in ("NativeUfs.cpp", "RootCommands.h", "EldenSdamRecovery.inc", "EldenUsbDebugXnu.inc"):
        assert must_swap in swapped_names, f"ShengUfs overlay missing {must_swap} (swapped={sorted(swapped_names)})"
    ufs_ov["fallthrough"] = True
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))

    new_ufs_obj = OUT / "ShengUfs.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ucmd[ucmd.index("-o") + 1] = str(new_ufs_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + [
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
        "-I", str(WORKTREE / "drivers/EldenUfsIdle"),
        "-I", str(WORKTREE / "drivers/EldenUfsWait"),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-I", str(WORKTREE / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WORKTREE / "scripts/driver-patches"),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon",
        "-target-feature", "-fp-armv8",
    ] + ucmd[ins_u:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ucmd, "shengufs-compile-w28k", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for m in (b"ELDEN ACK TAP", b"ELDEN ACK SWIPE", b"ELDEN ACK FRAME", b"ELDEN_EARLY_WDT handoff_disable"):
        assert m in ufs_raw, f"Missing marker {m!r} in ShengUfs.o"
    new_ufs_sha = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar", OUT, cwd=ufs_ar_dir)
    print(f"[OK] libShengUfs.a rebuilt (tap/swipe/frame RPC + Wave 19 early-WDT, 0 FP/SIMD): {new_ufs_sha[:16]}...")

    # ------------------------------------------------------------------
    # 6. Rebuild EldenHidGlue.o & EldenDisplayGlue.o inside libNativeLegacyDisplay.late.a
    #    (inheriting Wave 28j Keystore 2 GiB, vkbd gate, Wave 28i Motion/TearWait, EldenNvtDmaRoute.o)
    # ------------------------------------------------------------------
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    # 6a. EldenHidGlue.o
    hid_glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    assert b"elden_hid_request_tap" in hid_glue_src.read_bytes() and b"elden_hid_request_swipe" in hid_glue_src.read_bytes()
    old_hid_glue_obj = OUT / "EldenHidGlue.old.o"
    old_hid_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))
    hg_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenHidGlue.cpp"))
    hgcmd = list(res[str(hg_idx)]["command"])
    if "-ivfsoverlay" in hgcmd:
        hvi = hgcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hgcmd[hvi]).read_text())
        hov["fallthrough"] = True
        hov_p = OUT / "EldenHidGlue.overlay.json"
        hov_p.write_text(json.dumps(hov))
        hgcmd[hvi] = str(hov_p)
    old_hgsrc = next(x for x in hgcmd if x.endswith("/EldenHidGlue.cpp"))
    hgcmd[hgcmd.index(old_hgsrc)] = str(hid_glue_src)
    new_hid_glue_obj = OUT / "EldenHidGlue.o"
    hgcmd[hgcmd.index("-o") + 1] = str(new_hid_glue_obj)
    ins_hg = hgcmd.index("-cc1") + 1
    hgcmd = hgcmd[:ins_hg] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + hgcmd[ins_hg:]
    run(hgcmd, "hid-glue-compile-w28k", OUT, cwd=disp_cwd, env=env)
    assert sections(new_hid_glue_obj).get("__DATA/__mod_init_func") == sections(old_hid_glue_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_hid_glue_obj, "EldenHidGlue.o")
    check_zero_fp_simd_diff(old_hid_glue_obj, new_hid_glue_obj, "EldenHidGlue.o")
    hg_raw = new_hid_glue_obj.read_bytes()
    for m in (b"ELDEN_UI_REPLAY tap x=%u y=%u", b"ELDEN_UI_REPLAY swipe x1=%u y1=%u", b"ELDEN_HID button-built-in=%u driver=%u"):
        assert m in hg_raw, f"Missing marker {m!r} in EldenHidGlue.o"
    hg_nm = subprocess.check_output([str(LLVM_NM), str(new_hid_glue_obj)], text=True)
    assert "_elden_hid_request_tap" in hg_nm and "_elden_hid_request_swipe" in hg_nm
    new_hid_glue_sha = sha_file(new_hid_glue_obj)

    # 6b. EldenDisplayGlue.o
    wt_disp_txt = (WORKTREE / "profiles/v94-fbwc-observation/sources/EldenDisplayGlue.cpp").read_text(encoding="utf-8")
    assert "elden_preview_request_now" in wt_disp_txt and "maxPreviews=replay?64u:12u" in wt_disp_txt
    orig_disp_raw = (REPO / "profiles/v94-fbwc-observation/sources/EldenDisplayGlue.cpp").read_bytes().replace(b"\r\n", b"\n")
    disp_glue_txt = FrameSource.display_p2_preview(orig_disp_raw).decode("utf-8")
    for old_s, new_s, lbl in [
        (
            "static unsigned previewCaptured,previewAutomatic,previewAfterInput;\n"
            'extern "C" void elden_preview_after_input(void){__atomic_store_n(&previewAfterInput,5,__ATOMIC_RELEASE);}',
            "static volatile unsigned previewCaptured,previewAutomatic,previewAfterInput,previewInFlight;\n"
            "static bool previewReplayEnabled(){\n"
            '    unsigned replay=0;PE_parse_boot_argn("elden-ui-replay",&replay,sizeof(replay));\n'
            "    return replay==1;\n"
            "}\n"
            'extern "C" void elden_preview_after_input(void){__atomic_store_n(&previewAfterInput,previewReplayEnabled()?2u:5u,__ATOMIC_RELEASE);}',
            "disp-preview-replay-decl",
        ),
        (
            '    IOFree(preview,sizeof(Preview));thread_terminate(current_thread());\n'
            '}\n'
            'static void capturePreview() {\n'
            '    unsigned enabled=0;PE_parse_boot_argn("elden-frame-preview",&enabled,sizeof(enabled));\n'
            '    unsigned afterInput=__atomic_load_n(&previewAfterInput,__ATOMIC_ACQUIRE);\n'
            '    if(enabled!=1 || !previewNonBlank || previewCaptured>=12 ||\n'
            '       (!afterInput && (!previewFullFrame || previewAutomatic>=2)) || !qualifiedMapping ||\n'
            '       qualifiedMapping->getLength()!=23152640 || ml_at_interrupt_context() || !ml_get_interrupts_enabled())return;\n'
            '    Preview *preview=static_cast<Preview *>(IOMalloc(sizeof(Preview)));\n'
            '    if(!preview)return;\n'
            '    if(afterInput)__atomic_fetch_sub(&previewAfterInput,1,__ATOMIC_ACQ_REL);else ++previewAutomatic;\n'
            '    preview->id=++previewCaptured;preview->sourceFrame=frames;\n'
            '    bzero(preview->session,sizeof(preview->session));\n'
            '    PE_parse_boot_argn("elden-debug-session",preview->session,sizeof(preview->session));\n'
            '    if(strlen(preview->session)!=16){IOFree(preview,sizeof(Preview));return;}\n'
            '    // Read only the mapped, already presented GOP buffer; nearest-neighbour 1:8.\n'
            '    const uintptr_t base=qualifiedMapping->getVirtualAddress();',
            '    __atomic_store_n(&previewInFlight,0u,__ATOMIC_RELEASE);\n'
            '    IOFree(preview,sizeof(Preview));thread_terminate(current_thread());\n'
            '}\n'
            'static int startPreviewCapture(bool onDemand) {\n'
            '    unsigned enabled=0;PE_parse_boot_argn("elden-frame-preview",&enabled,sizeof(enabled));\n'
            '    const bool replay=previewReplayEnabled();\n'
            '    const unsigned maxPreviews=replay?64u:12u;\n'
            '    unsigned afterInput=__atomic_load_n(&previewAfterInput,__ATOMIC_ACQUIRE);\n'
            '    IOMemoryMap *mapping=__atomic_load_n(&qualifiedMapping,__ATOMIC_ACQUIRE);\n'
            '    if(enabled!=1 || !mapping || mapping->getLength()!=23152640 ||\n'
            '       ml_at_interrupt_context() || !ml_get_interrupts_enabled())return -1;\n'
            '    if(onDemand){\n'
            '        if(!replay || !__atomic_load_n(&hasPresented,__ATOMIC_ACQUIRE))return -1;\n'
            '    }else if(!previewNonBlank || (!afterInput && (!previewFullFrame || previewAutomatic>=2)))return -1;\n'
            '    if(!__sync_bool_compare_and_swap(&previewInFlight,0u,1u))return -3;\n'
            '    if(__atomic_load_n(&previewCaptured,__ATOMIC_ACQUIRE)>=maxPreviews){\n'
            '        __atomic_store_n(&previewInFlight,0u,__ATOMIC_RELEASE);return -2;\n'
            '    }\n'
            '    char session[24];bzero(session,sizeof(session));\n'
            '    PE_parse_boot_argn("elden-debug-session",session,sizeof(session));\n'
            '    if(strlen(session)!=16){__atomic_store_n(&previewInFlight,0u,__ATOMIC_RELEASE);return -5;}\n'
            '    Preview *preview=static_cast<Preview *>(IOMalloc(sizeof(Preview)));\n'
            '    if(!preview){__atomic_store_n(&previewInFlight,0u,__ATOMIC_RELEASE);return -4;}\n'
            '    if(!onDemand){if(afterInput)__atomic_fetch_sub(&previewAfterInput,1u,__ATOMIC_ACQ_REL);else ++previewAutomatic;}\n'
            '    preview->id=__atomic_add_fetch(&previewCaptured,1u,__ATOMIC_ACQ_REL);preview->sourceFrame=__atomic_load_n(&frames,__ATOMIC_ACQUIRE);\n'
            '    memcpy(preview->session,session,sizeof(preview->session));\n'
            '    // Read only the mapped, already presented GOP buffer; nearest-neighbour 1:8.\n'
            '    const uintptr_t base=mapping->getVirtualAddress();',
            "disp-start-preview",
        ),
        (
            '    if(kernel_thread_start(previewWorker,preview,&worker)==KERN_SUCCESS)thread_deallocate(worker);\n'
            '    else IOFree(preview,sizeof(Preview));\n'
            '}',
            '    if(kernel_thread_start(previewWorker,preview,&worker)==KERN_SUCCESS){\n'
            '        thread_deallocate(worker);return (int)preview->id;\n'
            '    }\n'
            '    __atomic_store_n(&previewInFlight,0u,__ATOMIC_RELEASE);\n'
            '    IOFree(preview,sizeof(Preview));return -4;\n'
            '}\n'
            'static void capturePreview() {(void)startPreviewCapture(false);}\n'
            'extern "C" int elden_preview_request_now(void) {return startPreviewCapture(true);}',
            "disp-request-now",
        ),
    ]:
        assert disp_glue_txt.count(old_s) == 1, f"EldenDisplayGlue.cpp anchor mismatch ({lbl})"
        disp_glue_txt = disp_glue_txt.replace(old_s, new_s, 1)
    disp_glue_cpp = OUT / "EldenDisplayGlue.cpp"
    disp_glue_cpp.write_text(disp_glue_txt, encoding="utf-8")
    old_disp_glue_obj = OUT / "EldenDisplayGlue.old.o"
    old_disp_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenDisplayGlue.o"]))
    dg_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenDisplayGlue.cpp"))
    dgcmd = list(res[str(dg_idx)]["command"])
    if "-ivfsoverlay" in dgcmd:
        dvi = dgcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dgcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "EldenDisplayGlue.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dgcmd[dvi] = str(dov_p)
    old_dgsrc = next(x for x in dgcmd if x.endswith("/EldenDisplayGlue.cpp"))
    dgcmd[dgcmd.index(old_dgsrc)] = str(disp_glue_cpp)
    new_disp_glue_obj = OUT / "EldenDisplayGlue.o"
    dgcmd[dgcmd.index("-o") + 1] = str(new_disp_glue_obj)
    ins_dg = dgcmd.index("-cc1") + 1
    dgcmd = dgcmd[:ins_dg] + [
        "-D", "ELDEN_BLUETOOTH_BUILD=1",
        "-D", "ELDEN_WCN_POWER_BUILD=1",
        "-I", str(WORKTREE / "drivers/EldenGpu"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-target-feature", "-neon",
        "-target-feature", "-fp-armv8",
    ] + dgcmd[ins_dg:]
    run(dgcmd, "display-glue-compile-w28k", OUT, cwd=disp_cwd, env=env)
    assert sections(new_disp_glue_obj).get("__DATA/__mod_init_func") == sections(old_disp_glue_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_disp_glue_obj, "EldenDisplayGlue.o")
    check_zero_fp_simd_diff(old_disp_glue_obj, new_disp_glue_obj, "EldenDisplayGlue.o")
    dg_raw = new_disp_glue_obj.read_bytes()
    for m in (b"elden-frame-preview", b"elden-ui-replay", b"ELDEN_FRAME_BEGIN", b"ELDEN_BAR_BEGIN"):
        assert m in dg_raw, f"Missing marker {m!r} in EldenDisplayGlue.o"
    dg_nm = subprocess.check_output([str(LLVM_NM), str(new_disp_glue_obj)], text=True)
    assert "_elden_preview_request_now" in dg_nm
    new_disp_glue_sha = sha_file(new_disp_glue_obj)

    # 6c. Repack libNativeLegacyDisplay.late.a & verify all Wave 28j invariants
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_glue_obj, disp_ar_dir / "EldenHidGlue.o")
    shutil.copy2(new_disp_glue_obj, disp_ar_dir / "EldenDisplayGlue.o")
    # Hard-assert Wave 28j Keystore 2 GiB, vkbd HID gate, and EldenNvtDmaRoute.o remain intact
    ks_raw = (disp_ar_dir / "EldenKeyEventsGlue.o").read_bytes()
    ks_mod = load_py_module("elden_keystore_patch", WORKTREE / "drivers/EldenKeyStore/SourcePatch.py")
    ks_glue_bytes, n_ks_pred = guard_mod.patch(ks_mod.glue())
    assert n_ks_pred == 2 and b"2147483648ULL" in ks_glue_bytes and b"536870912ULL" not in ks_glue_bytes
    assert b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x" in ks_raw
    hid_raw = (disp_ar_dir / "NativeHidInput.late.o").read_bytes()
    assert b"KeyboardEnabledByEvent" in hid_raw and b"kbd-gate=%u" in hid_raw and NEW_CONSUMER_DESC in hid_raw
    dma_nm = subprocess.check_output([str(LLVM_NM), str(disp_ar_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(
        f"[OK] libNativeLegacyDisplay.late.a rebuilt (0 FP/SIMD, 0 mod_init, Keystore/vkbd/DMA intact): "
        f"EldenHidGlue={new_hid_glue_sha[:12]} EldenDisplayGlue={new_disp_glue_sha[:12]}"
    )

    # ------------------------------------------------------------------
    # 6d. Wave 28l GPU: Rebuild NativeAdrenoPublish.o (out-of-lock VM drain +
    #     lock-free eldenRingFencePending present wait) -> libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_src_dir = OUT / "gpu_src"
    gpu_src_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    (gpu_src_dir / "NativeAdrenoMemory.h").write_bytes(
        gpu_rt_src.memory_header(
            abi_derive("NativeAdrenoMemory.h", maint_derive("NativeAdrenoMemory.h", (a740 / "NativeAdrenoMemory.h").read_bytes()))
        )
    )
    (gpu_src_dir / "NativeAdrenoVm.h").write_bytes(
        abi_derive("NativeAdrenoVm.h", maint_derive("NativeAdrenoVm.h", (a740 / "NativeAdrenoVm.h").read_bytes()))
    )
    (gpu_src_dir / "NativeAdrenoSubmit.h").write_bytes(
        abi_derive("NativeAdrenoSubmit.h", submit_header_derive((a740 / "NativeAdrenoSubmit.h").read_text(encoding="utf-8")).encode("utf-8"))
    )
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_src_dir / hname).write_bytes(abi_derive(hname, (a740 / hname).read_bytes()))
    abi_copy_headers(gpu_src_dir)

    base_pub_bytes = abi_derive(
        "NativeAdrenoPublish.cpp",
        maint_derive("NativeAdrenoPublish.cpp", gpu_rt_src.publisher((a740 / "NativeAdrenoPublish.cpp").read_bytes())),
    )
    for req in (
        b"eldenRingFencePending",
        b"eldenWaitFenceOutsideLock",
        b"eldenYieldToPresentOutsideLock",
        b"ELDEN_GPU_PRESENT spike total_us=%llu lock_us=%llu map_us=%llu drain_us=%llu",
    ):
        assert req in base_pub_bytes, f"Wave 28l GPU marker {req!r} missing in NativeAdrenoPublish.cpp!"
    (gpu_src_dir / "NativeAdrenoPublish.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)

    gpu_inc = [
        gpu_src_dir,
        WORKTREE / "drivers/EldenGpu",
        WORKTREE / "drivers/EldenGpu/upstream",
        a740,
        RESEARCH / "ArmSmmu4K-night",
        RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830",
        RESEARCH / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeLegacyDisplay.cpp",
        gpu_src_dir / "NativeAdrenoPublish.cpp", new_pub_obj,
        gpu_inc, OUT, "gpu-publish-w28kl", after_includes=gpu_after,
    )
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func") == sections(old_pub_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    assert b"ELDEN_GPU_PRESENT spike total_us=%llu lock_us=%llu map_us=%llu drain_us=%llu" in new_pub_obj.read_bytes()
    new_pub_sha = sha_file(new_pub_obj)
    assert new_pub_sha != sha_file(old_pub_obj), "NativeAdrenoPublish.o did not change!"

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar", OUT, cwd=gpu_ar_dir)
    print(f"[OK] libEldenGpu.a rebuilt (Wave 28l out-of-lock drain + lockfree present wait, 0 FP/SIMD): NativeAdrenoPublish={new_pub_sha[:12]}")

    # ------------------------------------------------------------------
    # 6e. Wave 28l Wi-Fi: Rebuild Station.o (RX 0ms forward + TX 150ms settle +
    #     kStaRepDisconnect REJOIN_ARM auto-rejoin) -> libEldenPcie.a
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
        b"rx_now-tx_ready_ms<150ull",
    ):
        assert req in s4, f"Wave 28l Wi-Fi marker {req!r} missing in derived Station.cpp!"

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
    ], "wifi-station-compile-w28kl", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    sta_raw = new_sta_obj.read_bytes()
    for req in (b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc", b"EAPOL_PORT_RX gen/len/state/err", b"REJOIN_ARM tries/gen/disc/reason"):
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
    print(f"[OK] libEldenPcie.a rebuilt (Wave 28l Wi-Fi TX 150ms settle + REJOIN_ARM, weakened {weakened_count} syms, 0 FP/SIMD): Station={new_sta_sha[:12]}")

    # ------------------------------------------------------------------
    # 7. Link native.macho, verify 0 FP/SIMD & 0 new __mod_init_func vs Wave 28j,
    #    Prelink 30/30, and entry transform
    # ------------------------------------------------------------------
    fl_idx = next(i for i, s in enumerate(w28j_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w28j_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_ke = swapped_bind = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        s = line.strip()
        if s.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_ke = True
        elif s.endswith("/bind_vfsops.o") or s.endswith("/691-attempt1.o"):
            new_filelist_lines.append(str(new_bind_obj))
            swapped_bind = True
        else:
            new_filelist_lines.append(line)
    assert swapped_ke and swapped_bind, f"filelist swap failed: ke={swapped_ke} bind={swapped_bind}"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = list(w28j_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd = [
        f"-Wl,-force_load,{new_disp_ar}" if s == disp_arg else
        f"-Wl,-force_load,{new_ufs_ar}" if s == ufs_arg else
        f"-Wl,-force_load,{new_gpu_ar}" if s == gpu_arg else
        f"-Wl,-force_load,{new_pcie_ar}" if s == pcie_arg else s
        for s in lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28k", OUT, OUT)

    w28j_native = WAVE28J_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28k_mi_sz = mod_init_size(OUT / "native.macho")
    w28j_mi_sz = mod_init_size(w28j_native)
    assert w28k_mi_sz == w28j_mi_sz, f"__DATA,__mod_init_func size changed: {w28j_mi_sz} -> {w28k_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        # Wave 28k markers
        b"sheng-staged-apps=1",
        b"/private/var/ngpu/wallpaper-834-bg",
        b"/private/var/ngpu/wallpaper-834-fg",
        b".elden_poster_snap_clean_w28k",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28k removed=%u err=%d",
        b"ELDEN ACK TAP",
        b"ELDEN ACK SWIPE",
        b"ELDEN ACK FRAME",
        b"ELDEN_UI_REPLAY tap x=%u y=%u",
        b"ELDEN_UI_REPLAY swipe x1=%u y1=%u",
        b"ELDEN_FRAME_BEGIN",
        b"ELDEN_BAR_BEGIN",
        # Wave 28l markers (Wi-Fi auto-rejoin + GPU out-of-lock drain)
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
    assert b"<key>com.apple.coreduetd</key><true/>" not in native_bytes
    assert b"/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in native_bytes
    w28k_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28k_native_sha}")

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
    run(pre, "prelink-w28k", OUT, OUT)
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
    ], "entry-transform-w28k", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    w28k_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28k_entry_sha}")

    # ------------------------------------------------------------------
    # 8. Inherit Wave 28j ADT & trustcache, repack NGPUADD2 with 834w-1112h PNGs,
    #    enable elden-ui-replay=1 + elden-frame-preview=1, package FAT16 + AVB sign + read-back
    # ------------------------------------------------------------------
    w28j_img = WAVE28J_OUT_WIN / WAVE28J_IMG_NAME
    w28j_raw = w28j_img.read_bytes()
    w28j_ksz = struct.unpack_from("<I", w28j_raw, 8)[0]
    w28j_decomp = gzip.decompress(w28j_raw[4096:4096 + w28j_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28j_fat = Fat(w28j_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28j_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28j_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w28j_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes
    adt_meta = verify_wave28j_adt(adt_bytes, adt_bytes, "pre-package Wave 28k ADT")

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
    other_fat_bytes = len(loader_bytes) + len(template.encode("utf-8")) + len(ek_bytes) + len(data_bytes) + len(trust_bytes) + len(adt_bytes)
    gpuaddon_bytes, gpuaddon_manifest, wp_summary = build_wave28k_gpuaddon(base_gpuaddon_bytes, other_fat_bytes)
    total_fat_files_bytes = other_fat_bytes + len(gpuaddon_bytes)
    assert total_fat_files_bytes < FAT16_SAFE_CEILING_BYTES, (
        f"FAT16 payload exceeds 74 MiB ceiling: {total_fat_files_bytes / 1048576:.2f} MiB"
    )
    print(
        f"[OK] NGPUADD2 repacked ({len(gpuaddon_bytes) / 1048576:.2f} MiB, bg={wp_summary['bg_included']}, "
        f"fg={wp_summary['fg_included']} [{wp_summary['fg_mode']}]); "
        f"FAT16 total={total_fat_files_bytes / 1048576:.2f} MiB / 80.00 MiB"
    )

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

    # 9. Full read-back verification of final AVB-signed image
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
    if wp_summary["fg_included"]:
        assert "wallpaper-834-fg/main.caml" in rb_ngpu
        assert "wallpaper-834-fg/assets/Red Light.png" in rb_ngpu
    print("[OK] Final AVB-signed image read-back hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28k-wallpaper-widgets-uiauto",
        "baseline_commit": "64614d8",
        "wave28k_integration": {
            "bindfs_vget_and_persistent_object_ids": True,
            "builtin_bootargs_sheng_staged_apps": True,
            "wallpaper_834w_1112h_mounts": {
                "native_gpu_addon4_bg": True,
                "native_gpu_addon5_fg": True,
                "wallpaper_plist_sanitized": wp_ui_meta,
            },
            "posterboard_snapshot_cleanup": {
                "marker": "/private/var/mobile/Library/Caches/.elden_poster_snap_clean_w28k",
                "target_prefix": "SNAPSHOT_GALLERY",
                "configurations_untouched": True,
            },
            "ui_autotest_rpc_and_frame_preview": {
                "rpc_commands": ["tap", "swipe", "frame"],
                "max_preview_frames_under_replay": 64,
                "boot_arg_elden_ui_replay": 1,
                "boot_arg_elden_frame_preview": 1,
            },
            "ngpuadd2_wallpaper_budget": wp_summary,
            "fat16_used_bytes": total_fat_files_bytes,
            "fat16_used_mib": round(total_fat_files_bytes / 1048576, 2),
            "fat16_capacity_mib": 80.0,
            "fat16_ceiling_mib": 74.0,
            "adt_verified": rb_adt_meta,
        },
        "wave28l_integration": {
            "wifi_rx_0ms_forward_tx_150ms_settle": True,
            "wifi_stage716_rejoin_arm": True,
            "gpu_out_of_lock_vm_drain": True,
            "gpu_lockfree_present_wait": True,
        },
        "rebuilt_scalar_objects": {
            "bind_vfsops.o": new_bind_sha,
            "kern_exec.o": new_ke_sha,
            "ShengUfs.o": new_ufs_sha,
            "EldenHidGlue.o": new_hid_glue_sha,
            "EldenDisplayGlue.o": new_disp_glue_sha,
            "NativeAdrenoPublish.o": new_pub_sha,
            "Station.o": new_sta_sha,
            "native.macho": w28k_native_sha,
            "entry_kernel.macho": w28k_entry_sha,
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
