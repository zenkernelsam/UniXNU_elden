#!/usr/bin/env python3
"""Wave 28o (CiscoMac 4K-signed NativeAdrenoMetal NBLibrary pipelineLibrary:error: SPI
for colorful wallpaper + GPU Track A clientClose out-of-lock pre-drain / BoImport yield /
scalar holder=tag/us telemetry on top of Wave 28n 72c9ab3):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00> +
/product/artwork-display-gamut="sRGB\\0", TouchSource.py::route()-derived
EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd... untouched, 0 FP/SIMD,
0 new __DATA,__mod_init_func, Prelink 30/30, boot_args <= 1023 B +
elden-ui-replay=1 + elden-frame-preview=1).
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys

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

import RuntimeSource as gpu_rt_src
from MaintenanceSource import derive as maint_derive
from AbiParitySource import derive as abi_derive, copy_additive_headers as abi_copy_headers
from SubmitSource import submit_h as submit_header_derive
from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import libexec_overlay_contract
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    append_cdhashes, build_fat16_80m,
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
    OLD_ADRENOPROBED_CDHASH as WAVE26B_ADRENOPROBED_CDHASH,
    hex_to_c_array,
    unpack_ngpuadd2,
    build_ngpuadd2_from_base,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    NEW_BT_SCAN_HEX,
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28k_wallpaper_widgets_uiauto import (
    FAT16_SAFE_CEILING_BYTES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28m_enospc_wifi2of2 import (
    WORK as WAVE28M_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28n_wifi2of2_uiauto import (
    WORK as WAVE28N_WORK,
    OUT_WIN as WAVE28N_OUT_WIN,
    IMG_NAME as WAVE28N_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28o (WallpaperMetal+GpuTrackA)"

W28O_PLUGIN_DIR = AG_WORK / "wave28n-metal-plugin/adreno-metal-plugin"
W28O_ARTIFACTS = {
    "NativeAdrenoMetal": {
        "rel": "NativeAdrenoMetal.bundle/NativeAdrenoMetal",
        "sha256": "991318c3e0cfec9a4485b5b27d074b2ac28750d02f41c1ce673014a6d580cd35",
        "cdhash": "78df3b354613b2a222b9a5b072a2320c40813482",
    },
    "libvulkan_freedreno.dylib": {
        "rel": "NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib",
        "sha256": "a58533d61bcb0fef05aa8724cc3195d135b2dc900910cda004ca966ee6bb37d2",
        "cdhash": "f6f5b1bf97f8c777df8481cc54efb5c70980c042",
    },
    "adrenoprobed": {
        "rel": "adrenoprobed",
        "sha256": "07016826572b9226763376be0308d7ece967691f071ff95001f6b9accab592d5",
        "cdhash": "b7a4d27cd88ff3b63f180a7c204f9f85ee16cc29",
    },
}
WAVE27_ADRENOPROBED_CDHASH = PR84_ARTIFACTS["adrenoprobed"]["cdhash"]


def main():
    assert WORKTREE.is_dir() and (WORKTREE / "scripts").is_dir()
    assert WAVE28N_WORK.is_dir(), f"Missing Wave 28n work dir: {WAVE28N_WORK}"
    assert WAVE28M_WORK.is_dir(), f"Missing Wave 28m work dir: {WAVE28M_WORK}"

    # 1. Verify CiscoMac 4K-signed Wave 28o NativeAdrenoMetal plugin & Phase15LaunchSource.py
    trust_meta = json.loads((W28O_PLUGIN_DIR / "trust.json").read_text(encoding="utf-8"))
    assert trust_meta["cdhash"] == W28O_ARTIFACTS["NativeAdrenoMetal"]["cdhash"]
    assert trust_meta["turnip_cdhash"] == W28O_ARTIFACTS["libvulkan_freedreno.dylib"]["cdhash"]
    assert trust_meta["daemon_cdhash"] == W28O_ARTIFACTS["adrenoprobed"]["cdhash"]
    for label, spec in W28O_ARTIFACTS.items():
        p = W28O_PLUGIN_DIR / spec["rel"]
        assert p.is_file(), f"Missing Wave 28o plugin artifact: {p}"
        actual_sha = sha_file(p)
        assert actual_sha == spec["sha256"], f"SHA256 mismatch for {label}: {actual_sha}"
    print("[OK] Verified all 3 Wave 28o 4K-signed Metal plugin artifacts (SHA256 + trust.json CDHashes)")

    p15_spec = importlib.util.spec_from_file_location(
        "phase15_launch_source", WORKTREE / "drivers/EldenGpu/Phase15LaunchSource.py"
    )
    p15_mod = importlib.util.module_from_spec(p15_spec)
    p15_spec.loader.exec_module(p15_mod)
    new_daemon_cd = W28O_ARTIFACTS["adrenoprobed"]["cdhash"]
    assert p15_mod.ADRENOPROBED_CDHASH == new_daemon_cd
    assert p15_mod.ADRENOPROBED_COMPAT_CDHASHES[0] == new_daemon_cd
    assert p15_mod.ADRENOPROBED_COMPAT_CDHASHES[1] == WAVE27_ADRENOPROBED_CDHASH

    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA, f"UEFI FD drifted: {uefi_fd_sha}"
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()

    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ.get('PATH', '')}")

    # 2. Load Wave 28n link-command.json and verify reused archives
    w28n_lcmd = json.loads((WAVE28N_WORK / "kernel/link-command.json").read_text())
    fl_idx = next(i for i, s in enumerate(w28n_lcmd) if s == "-filelist")
    old_filelist_path = Path(w28n_lcmd[fl_idx + 1])
    old_filelist_lines = old_filelist_path.read_text().splitlines()
    gpu_arg = next(s for s in w28n_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    disp_arg = next(s for s in w28n_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    reused_disp_ar = Path(disp_arg.split(",", 2)[2])
    assert old_gpu_ar.is_file() and reused_disp_ar.is_file()

    # Verify Touch-DMA derived symbols in reused libNativeLegacyDisplay.late.a
    dma_obj_tmp = OUT / "EldenNvtDmaRoute.check.o"
    dma_obj_tmp.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(reused_disp_ar), "EldenNvtDmaRoute.o"]))
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj_tmp)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    dma_obj_tmp.unlink()

    # 3. Rebuild XNU unit 584 (kern_exec.o):
    #    - Update EldenIconCpuCommon.inc expected_new=b7a4d27c... / expected_old=20b6ecc7...
    #    - Update EldenWatchdogPolicy.inc marker=w28o (.elden_poster_snap_clean_w28o)
    #    - Preserve all Wave 28m/28n ENOSPC union, wallpaper_any_submounts, HKT, coreduetd, BT
    old_kern_exec_path = None
    new_filelist_lines = []
    new_kern_exec_obj = OUT / "kern_exec.o"
    for line in old_filelist_lines:
        if line.strip().endswith("/kern_exec.o"):
            old_kern_exec_path = Path(line.strip())
            new_filelist_lines.append(str(new_kern_exec_obj))
        else:
            new_filelist_lines.append(line)
    assert old_kern_exec_path is not None and old_kern_exec_path.is_file()

    ov = json.loads((WAVE28M_WORK / "kernel/kern_exec.overlay.json").read_text())
    inc_paths = set()
    def collect_inc(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenIconCpuCommon.inc":
                inc_paths.add(Path(n["external-contents"]))
            if "contents" in n:
                collect_inc(n["contents"])
    collect_inc(ov["roots"])
    assert len(inc_paths) == 1, f"Expected single EldenIconCpuCommon.inc, got {inc_paths}"
    orig_inc = next(iter(inc_paths))
    inc_text = orig_inc.read_text(encoding="utf-8")

    old_new_line = f"static const unsigned char expected_new[20]={{{hex_to_c_array(WAVE27_ADRENOPROBED_CDHASH)}}};"
    old_old_line = f"static const unsigned char expected_old[20]={{{hex_to_c_array(WAVE26B_ADRENOPROBED_CDHASH)}}};"
    new_new_line = f"static const unsigned char expected_new[20]={{{hex_to_c_array(new_daemon_cd)}}};"
    new_old_line = f"static const unsigned char expected_old[20]={{{hex_to_c_array(WAVE27_ADRENOPROBED_CDHASH)}}};"
    assert old_new_line in inc_text, "expected_new (Wave 27) not found in EldenIconCpuCommon.inc"
    assert old_old_line in inc_text, "expected_old (Wave 26b) not found in EldenIconCpuCommon.inc"
    new_inc_file = OUT / "EldenIconCpuCommon.inc"
    new_inc_file.write_text(
        inc_text.replace(old_new_line, new_new_line, 1).replace(old_old_line, new_old_line, 1),
        encoding="utf-8",
    )

    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    snippet_mod = load_py_module(
        "wave28j_coreduetd_snippet",
        AG_WORK / "wave28j-ui-fixes/wave28j-coreduetd-unban-snippet.py",
    )
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28o_text, rendered_policy, _policy_bytes_len, _disabled_services, log_marker = (
        snippet_mod.build_wave28j_watchdog_policy(wd_src.read_text(encoding="utf-8"), BUILTIN_BOOT_ARGS_STR)
    )
    assert ".elden_poster_snap_clean_w28o" in wd_w28o_text
    assert "ELDEN_POSTER_SNAP clean=1 marker=w28o removed=%u err=%d" in wd_w28o_text
    assert "configurations" not in wd_w28o_text.split("elden_poster_snap_clean_w28k", 1)[1].split("static int", 1)[0]
    wd_bytes, wd_n = guard_mod.patch(wd_w28o_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    w28m_wp_hdr = WAVE28M_WORK / "kernel/EldenWave30eUiPayload.h"
    assert w28m_wp_hdr.is_file(), f"Missing {w28m_wp_hdr}"
    shutil.copy2(w28m_wp_hdr, OUT / "EldenWave30eUiPayload.h")

    inc_swapped = wd_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal inc_swapped, wd_swapped
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenIconCpuCommon.inc":
                    n["external-contents"] = str(new_inc_file)
                    inc_swapped += 1
                elif bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(new_wd_file)
                    wd_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert inc_swapped >= 1 and wd_swapped >= 1
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    ke_env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    ke_env.pop("SDKROOT", None)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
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
    run(kcmd, "kern-exec-compile-w28o", OUT, cwd=ke_cwd, env=ke_env)
    verify_scalar_no_init(new_kern_exec_obj, OUT, "kern_exec.o")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_kern_exec_path, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        bytes.fromhex(new_daemon_cd),
        bytes.fromhex(WAVE27_ADRENOPROBED_CDHASH),
        b".elden_poster_snap_clean_w28o",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28o removed=%u err=%d",
        b"owner-staged-apps=1",
        b"ELDEN_STAGED_UNION stage=%d status=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any_submounts wp4=%d/%d wp5=%d/%d bg_err=%d fg_err=%d",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        NEW_BT_SCAN_HEX.encode("ascii"),
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_kern_exec_obj)
    assert new_ke_sha != sha_file(old_kern_exec_path)
    print(f"[OK] kern_exec.o rebuilt (Wave 28o CDHash + w28o poster resnap, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # 4. Rebuild NativeAdrenoPublish.o (GPU Track A: clientClose out-of-lock pre-drain,
    #    BoImport yield, scalar holder=tag/us telemetry) -> libEldenGpu.a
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
        b"gEldenLockLastSlowTag",
        b"eldenNoteLockBegin",
        b"eldenNoteLockEnd",
        b"eldenYieldToPresentOutsideLock(4000ULL)",
        b"holder=%u/%llu",
    ):
        assert req in base_pub_bytes, f"Wave 28o GPU Track A marker {req!r} missing in NativeAdrenoPublish.cpp!"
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
        gpu_inc, OUT, "gpu-publish-w28o", after_includes=gpu_after,
    )
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func") == sections(old_pub_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    assert b"holder=%u/%llu" in new_pub_obj.read_bytes()
    new_pub_sha = sha_file(new_pub_obj)
    assert new_pub_sha != sha_file(old_pub_obj), "NativeAdrenoPublish.o did not change!"

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar", OUT, cwd=gpu_ar_dir)
    print(f"[OK] libEldenGpu.a rebuilt (Wave 28o Track A lock-drain+yield+holder, 0 FP/SIMD): NativeAdrenoPublish={new_pub_sha[:16]}...")

    # 5. Relink native.macho -> kernel.macho (Prelink 30/30) -> entry/kernel.macho
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = [f"-Wl,-force_load,{new_gpu_ar}" if s == gpu_arg else s for s in w28n_lcmd]
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28o", OUT, OUT)

    w28n_native = WAVE28N_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28o_mi_sz = mod_init_size(OUT / "native.macho")
    w28n_mi_sz = mod_init_size(w28n_native)
    assert w28o_mi_sz == w28n_mi_sz, f"__DATA,__mod_init_func size changed: {w28n_mi_sz} -> {w28o_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        b"holder=%u/%llu",
        b".elden_poster_snap_clean_w28o",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28o removed=%u err=%d",
        bytes.fromhex(new_daemon_cd),
        bytes.fromhex(WAVE27_ADRENOPROBED_CDHASH),
        b"owner-staged-apps=1",
        b"ELDEN_STAGED_UNION stage=%d status=%d",
        b"ELDEN ACK TAP",
        b"ELDEN ACK SWIPE",
        b"ELDEN ACK FRAME",
        b"ELDEN_FRAME_BEGIN",
        b"ELDEN_BAR_BEGIN",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"kbd-gate=%u",
        b"ELDEN_TEAR_WAIT defer count=%llu",
        NEW_CONSUMER_DESC,
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE",
        NEW_BT_SCAN_HEX.encode("ascii"),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    assert b"sheng-staged-apps=1" not in native_bytes
    assert b"<key>com.apple.coreduetd</key><true/>" not in native_bytes
    w28o_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28o_native_sha}")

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
    run(pre, "prelink-w28o", OUT, OUT)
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
    ], "entry-transform-w28o", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    w28o_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28o_entry_sha}")

    # 6. Rebuild trustcache (register all 3 4K CDHashes) & NGPUADD2 gpuaddon
    w28n_img = WAVE28N_OUT_WIN / WAVE28N_IMG_NAME
    assert w28n_img.is_file(), f"Missing Wave 28n image: {w28n_img}"
    w28n_raw = w28n_img.read_bytes()
    w28n_ksz = struct.unpack_from("<I", w28n_raw, 8)[0]
    w28n_decomp = gzip.decompress(w28n_raw[4096:4096 + w28n_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28n_fat = Fat(w28n_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28n_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w28n_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w28n_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in base_trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in base_trust_bytes
    verify_wave28j_adt(adt_bytes, adt_bytes, "pre-package Wave 28o ADT")

    w28o_cdhashes = [
        W28O_ARTIFACTS["NativeAdrenoMetal"]["cdhash"],
        W28O_ARTIFACTS["libvulkan_freedreno.dylib"]["cdhash"],
        W28O_ARTIFACTS["adrenoprobed"]["cdhash"],
    ]
    new_cdhashes = [h for h in w28o_cdhashes if bytes.fromhex(h) not in base_trust_bytes]
    trust_bytes = append_cdhashes(base_trust_bytes, new_cdhashes) if new_cdhashes else base_trust_bytes
    for h in w28o_cdhashes:
        assert bytes.fromhex(h) in trust_bytes, f"Missing 4K CDHash {h} in Wave 28o trustcache!"

    gpuaddon_bytes, gpu_manifest = build_ngpuadd2_from_base(base_gpuaddon_bytes, W28O_PLUGIN_DIR)
    assert gpu_manifest["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"]["sha256"] == W28O_ARTIFACTS["NativeAdrenoMetal"]["sha256"]
    assert gpu_manifest["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"]["sha256"] == W28O_ARTIFACTS["libvulkan_freedreno.dylib"]["sha256"]
    assert gpu_manifest["bin/adrenoprobed"]["sha256"] == W28O_ARTIFACTS["adrenoprobed"]["sha256"]
    assert "wallpaper-834-bg/main.caml" in gpu_manifest and "wallpaper-834-fg/main.caml" in gpu_manifest
    print(f"[OK] Rebuilt trustcache ({len(trust_bytes)} B, +{len(new_cdhashes)} new / 3/3 Wave 28o 4K CDHashes hit) & NGPUADD2 ({len(gpuaddon_bytes)} B, {len(gpu_manifest)} files)")

    # 7. Package FAT16 80 MiB + AVB sign + read-back verification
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
    assert total_fat_files_bytes < FAT16_SAFE_CEILING_BYTES
    print(f"[OK] FAT16 total={total_fat_files_bytes / 1048576:.2f} MiB / 80.00 MiB (headroom {(80*1048576 - total_fat_files_bytes)/1048576:.2f} MiB)")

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

    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_toml = rb_fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    assert "elden-ui-replay=1" in rb_toml and "elden-frame-preview=1" in rb_toml and "elden-tear-wait=1" in rb_toml
    rb_trust = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    assert rb_trust == trust_bytes
    for h in w28o_cdhashes:
        assert bytes.fromhex(h) in rb_trust
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == adt_bytes
    rb_adt_meta = verify_wave28j_adt(rb_adt, adt_bytes, "final AVB-signed image read-back ADT")
    rb_gpuaddon = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert rb_gpuaddon == gpuaddon_bytes
    rb_ngpu = unpack_ngpuadd2(rb_gpuaddon)
    assert "wallpaper-834-bg/main.caml" in rb_ngpu and "wallpaper-834-fg/main.caml" in rb_ngpu
    assert sha_bytes(rb_ngpu["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"][1]) == W28O_ARTIFACTS["NativeAdrenoMetal"]["sha256"]
    assert sha_bytes(rb_ngpu["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"][1]) == W28O_ARTIFACTS["libvulkan_freedreno.dylib"]["sha256"]
    assert sha_bytes(rb_ngpu["bin/adrenoprobed"][1]) == W28O_ARTIFACTS["adrenoprobed"]["sha256"]

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28o-wallpaper-gpu",
        "baseline_commit": "72c9ab3",
        "wave28o_integration": {
            "metal_plugin_artifacts": W28O_ARTIFACTS,
            "trustcache_new_cdhashes": new_cdhashes,
            "posterboard_resnap_marker": ".elden_poster_snap_clean_w28o",
            "gpu_track_a_clientclose_predrain": True,
            "gpu_track_a_boimport_yield": True,
            "gpu_track_a_scalar_holder_telemetry": True,
            "fat16_used_bytes": total_fat_files_bytes,
            "fat16_used_mib": round(total_fat_files_bytes / 1048576, 2),
            "fat16_capacity_mib": 80.0,
            "fat16_headroom_mib": round((80 * 1048576 - total_fat_files_bytes) / 1048576, 2),
            "adt_verified": rb_adt_meta,
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "NativeAdrenoPublish.o": new_pub_sha,
            "native.macho": w28o_native_sha,
            "entry_kernel.macho": w28o_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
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
        f"prelink={cnt}/30"
    )


if __name__ == "__main__":
    main()
