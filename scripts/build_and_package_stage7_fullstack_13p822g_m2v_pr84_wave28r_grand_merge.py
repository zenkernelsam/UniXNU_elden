#!/usr/bin/env python3
"""Wave 28r (Grand Merge Mainline Integration on top of eb1b9d8 / Wave 28q):
- Boss 1 (Neon 0001): PosterBoard RuntimeSnapshot-* + RuntimeSnapshotMetadata-* +
  SnapshotBundles/*/Snapshot.pks/{Contents,Resources} clean (marker=w28r, structured
  removed/runtime/bundles telemetry); drop ineffective metal-archive-fallback=1 from
  boot_args; preserve 3/3 CiscoMac 4K NativeAdrenoMetal CDHashes & bg_png_err=0.
- Boss 2 (Neon 0002): Restore pure 0x0c/0x01 Consumer Control in NativeHidInput.cpp
  (disableKeyboard=false, no 0x07/0x66, no getReport, no HIDDefaultBehavior) +
  Managed Preferences /private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist
  (HardwareKeyboardLastSeen=false, KeyboardMinimized=false, KeyboardUseProLayout=false)
  + one-shot unlink of stale user plist before cfprefsd starts (marker=w28r).
- Boss 3 (Neon 0003 + Early-M1 Cache): Preserve MHIcontrol=0x200 in M2 (only clear 0x38
  when mstate==3u), m1_guard=1500ms, REJOIN_ARM dpTxStop/tx_target_pdev=0/tx_ready_ms=0 +
  Early-M1 256 B cache & VDEV_UP+dp.txReady immediate replay (EAPOL_M1_CACHE -> EAPOL_M1_REPLAY)
  + old_w==1 && scr==2 fast-return in umac_ensure_awake & ScanHttDrain.
- GPU Track B (0001): Move BoImport page pinning & 4K span walk outside g.lock
  (prepareImport / discardImport / adoptImport / importBoPrepared / recordImportFailure),
  rebuilding NativeAdrenoMemory.o + NativeAdrenoUserClient.o + NativeAdrenoPublish.o.
Preserves default-silent hardware baseline (audio_out=0, haptics 0/0, /product/haptics absent,
efcc=0 writes=0, charger SET=0, write_back_pmic=0), Touch-DMA EldenNvtDmaRoute.o, UEFI FD 22f6d1dd...,
0 FP/SIMD, 0 new __DATA,__mod_init_func, Prelink 30/30, boot_args <= 1023 B.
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
OBJCOPY = LLVM_BIN / "llvm-objcopy"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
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
    OLD_KBD_DESC_PREFIX,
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
    unpack_ngpuadd2,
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
    WORK as WAVE28J_WORK,
    NEW_BT_SCAN_HEX,
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28k_wallpaper_widgets_uiauto import (
    FAT16_SAFE_CEILING_BYTES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28m_enospc_wifi2of2 import (
    WORK as WAVE28M_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28o_wallpaper_gpu import (
    WORK as WAVE28O_WORK,
    OUT_WIN as WAVE28O_OUT_WIN,
    IMG_NAME as WAVE28O_IMG_NAME,
    W28O_ARTIFACTS,
    WAVE27_ADRENOPROBED_CDHASH,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28r-grand-merge")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28r-grand-merge-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28r-grand-merge.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28r-grand-merge.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28r (GrandMerge:3Boss+GpuTrackB)"


def main():
    assert WORKTREE.is_dir() and (WORKTREE / "scripts").is_dir()
    assert WAVE28O_WORK.is_dir(), f"Missing Wave 28o work dir: {WAVE28O_WORK}"
    assert WAVE28J_WORK.is_dir(), f"Missing Wave 28j work dir: {WAVE28J_WORK}"
    assert WAVE28M_WORK.is_dir(), f"Missing Wave 28m work dir: {WAVE28M_WORK}"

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

    w28o_lcmd = json.loads((WAVE28O_WORK / "kernel/link-command.json").read_text())
    fl_idx = next(i for i, s in enumerate(w28o_lcmd) if s == "-filelist")
    old_filelist_path = Path(w28o_lcmd[fl_idx + 1])
    old_filelist_lines = old_filelist_path.read_text().splitlines()
    disp_arg = next(s for s in w28o_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    pcie_arg = next(s for s in w28o_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    gpu_arg = next(s for s in w28o_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    assert old_disp_ar.is_file() and old_pcie_ar.is_file() and old_gpu_ar.is_file()

    # ------------------------------------------------------------------
    # 1. Boss 1 + Boss 2 (kern_exec.o unit 584):
    #    - PosterBoard RuntimeSnapshot + SnapshotBundles clean (marker=w28r)
    #    - Managed Preferences com.apple.keyboard.preferences.plist + one-shot unlink
    # ------------------------------------------------------------------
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

    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    snippet_mod = load_py_module(
        "wave28j_coreduetd_snippet",
        AG_WORK / "wave28j-ui-fixes/wave28j-coreduetd-unban-snippet.py",
    )
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28r_text, rendered_policy, _policy_bytes_len, _disabled_services, log_marker = (
        snippet_mod.build_wave28j_watchdog_policy(wd_src.read_text(encoding="utf-8"), BUILTIN_BOOT_ARGS_STR)
    )
    for req_wd in (
        ".elden_poster_snap_clean_w28r",
        "ELDEN_POSTER_SNAP clean=1 marker=w28r removed=%u runtime=%u bundles=%u err=%d",
        "RuntimeSnapshot-",
        "RuntimeSnapshotMetadata-",
        "SnapshotBundles",
        ".elden_kbd_prefs_clean_w28r",
        "ELDEN_KBD_PREFS clean=%d marker=w28r managed_err=%d user_unlink=%d",
        "/private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist",
        "HardwareKeyboardLastSeen",
    ):
        assert req_wd in wd_w28r_text, f"Missing Boss 1/2 marker in EldenWatchdogPolicy.inc: {req_wd}"
    wd_bytes, wd_n = guard_mod.patch(wd_w28r_text.encode("utf-8"))
    assert wd_n == 1
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    w28m_wp_hdr = WAVE28M_WORK / "kernel/EldenWave30eUiPayload.h"
    assert w28m_wp_hdr.is_file()
    shutil.copy2(w28m_wp_hdr, OUT / "EldenWave30eUiPayload.h")

    ov = json.loads((WAVE28O_WORK / "kernel/kern_exec.overlay.json").read_text())
    wd_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal wd_swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(new_wd_file)
                wd_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert wd_swapped >= 1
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
    run(kcmd, "kern-exec-compile-w28r", OUT, cwd=ke_cwd, env=ke_env)
    verify_scalar_no_init(new_kern_exec_obj, OUT, "kern_exec.o")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_kern_exec_path, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        bytes.fromhex(new_daemon_cd),
        bytes.fromhex(WAVE27_ADRENOPROBED_CDHASH),
        b".elden_poster_snap_clean_w28r",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28r removed=%u runtime=%u bundles=%u err=%d",
        b".elden_kbd_prefs_clean_w28r",
        b"ELDEN_KBD_PREFS clean=%d marker=w28r managed_err=%d user_unlink=%d",
        b"/private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist",
        b"HardwareKeyboardLastSeen",
        b"owner-staged-apps=1",
        b"ELDEN_STAGED_UNION stage=%d status=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any_submounts wp4=%d/%d wp5=%d/%d bg_err=%d bg_png_err=%d fg_err=%d",
        b"assets/Background Light.png",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        NEW_BT_SCAN_HEX.encode("ascii"),
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] Boss 1+2 kern_exec.o rebuilt (w28r poster runtime/bundles + kbd Managed Preferences, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # 2. Boss 2: Rebuild NativeHidInput.late.o (Pure 0x0c/0x01 Consumer Control,
    #    disableKeyboard=false, no 0x07/0x66, no getReport, no HIDDefaultBehavior)
    # ------------------------------------------------------------------
    wt_hid_text = (WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp").read_text(encoding="utf-8")
    assert '"ELDEN_BUTTON_PERSONALITY",true,false' in wt_hid_text, "Boss 2 kbd-gate=0 missing in WORKTREE NativeHidInput.cpp"
    assert '"Elden Built-In Buttons"' in wt_hid_text
    assert "0x05,0x07,0x85,0x07,0x09,0x66" not in wt_hid_text
    assert "getReport(" not in wt_hid_text
    assert 'setProperty("HIDDefaultBehavior",true)' not in wt_hid_text

    hid_src_text = (WAVE28J_WORK / "kernel/NativeHidInput.cpp").read_text(encoding="utf-8")
    replacements = [
        (
            'return registerScopedEventDriverPersonality(registered,kEldenButtonVendorID,kEldenButtonProductID,0x0cu,0x01u,kEldenButtonProbeScore,"ELDEN_BUTTON_PERSONALITY",true,true);',
            'return registerScopedEventDriverPersonality(registered,kEldenButtonVendorID,kEldenButtonProductID,0x0cu,0x01u,kEldenButtonProbeScore,"ELDEN_BUTTON_PERSONALITY",true,false);',
            "btn-kbd-gate-0",
        ),
        (
            'OSString *newProductString() const override {return OSString::withCString(touchOnly?"Lenovo Y700 Touch Screen":"Offline HID input probe");}',
            'OSString *newProductString() const override {return OSString::withCString(touchOnly?"Lenovo Y700 Touch Screen":"Elden Built-In Buttons");}',
            "product-string",
        ),
        (
            'if(!setProperty("HIDDefaultBehavior",true))return false;',
            '/* Wave 28r: pure 0x0c/0x01 Consumer Control; omit HIDDefaultBehavior=true */',
            "drop-hid-default-behavior",
        ),
    ]
    for old_s, new_s, lbl in replacements:
        assert hid_src_text.count(old_s) == 1, f"Boss 2 anchor mismatch ({lbl})"
        hid_src_text = hid_src_text.replace(old_s, new_s, 1)
    new_hid_src = OUT / "NativeHidInput.cpp"
    new_hid_src.write_text(hid_src_text, encoding="utf-8")

    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT
    hid_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeHidInput.cpp"))
    hcmd = list(res[str(hid_idx)]["command"])
    if "-ivfsoverlay" in hcmd:
        hvi = hcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hcmd[hvi]).read_text())
        hov["fallthrough"] = True
        hov_p = OUT / "NativeHidInput.overlay.json"
        hov_p.write_text(json.dumps(hov))
        hcmd[hvi] = str(hov_p)
    old_hsrc = next(x for x in hcmd if x.endswith("/NativeHidInput.cpp"))
    hcmd[hcmd.index(old_hsrc)] = str(new_hid_src)
    raw_hid_obj = OUT / "NativeHidInput.o"
    new_hid_obj = OUT / "NativeHidInput.late.o"
    hcmd[hcmd.index("-o") + 1] = str(raw_hid_obj)
    ins_h = hcmd.index("-cc1") + 1
    hcmd = hcmd[:ins_h] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + hcmd[ins_h:]
    run(hcmd, "hid-native-compile-w28r", OUT, cwd=disp_cwd, env=ke_env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        raw_hid_obj, new_hid_obj,
    ], "hid-native-late-w28r", OUT)
    verify_scalar_no_init(new_hid_obj, OUT, "NativeHidInput.late.o")
    assert_zero_fp_simd_obj(new_hid_obj, "NativeHidInput.late.o")
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "NativeHidInput.late.o")
    new_hid_raw = new_hid_obj.read_bytes()
    assert NEW_CONSUMER_DESC in new_hid_raw, "Missing pure 0x0c/0x01 Consumer Control descriptor!"
    assert OLD_KBD_DESC_PREFIX not in new_hid_raw
    assert bytes([0x05, 0x07, 0x85, 0x07, 0x09, 0x66]) not in new_hid_raw
    assert b"Elden Built-In Buttons" in new_hid_raw
    assert b"HIDDefaultBehavior" not in new_hid_raw
    assert b"KeyboardEnabledEvent" not in new_hid_raw
    new_hid_sha = sha_file(new_hid_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    dma_obj_check = disp_ar_dir / "EldenNvtDmaRoute.o"
    assert dma_obj_check.is_file(), "ANTI-REGRESSION: EldenNvtDmaRoute.o missing!"
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj_check)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(f"[OK] Boss 2 libNativeLegacyDisplay.late.a rebuilt (pure 0x0c/0x01 Consumer Control, kbd-gate=0, 0 FP/SIMD): {new_hid_sha[:16]}...")

    # ------------------------------------------------------------------
    # 3. Boss 3: Rebuild Station.o (MHI M2-preserve + m1_guard=1500ms +
    #    REJOIN dpTxStop + Early-M1 256B cache & replay + old_w==1&&scr==2 fast-return)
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
        b"UMAC_REWAKE tag/step/oldW/scr/mhi/ev",
        b"TEARDOWN_CREDIT_ABORT phase/cred/wait/ev",
        b"RESCAN_ARM tries/step/err/bss",
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"EAPOL_PORT_RX gen/len/state/err",
        b"EAPOL_M1_CACHE ready/up/bytes/gen",
        b"EAPOL_M1_REPLAY msg/bytes/TXready/up",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
        b"if(mstate==3u&&mstat!=0xffffffffu)",
        b"dpTxStop(dp);tx_target_pdev=0;tx_ready_ms=0;",
        b"m1_guard=1500ull;",
    ):
        assert req in s4, f"Wave 28r Wi-Fi marker {req!r} missing in derived Station.cpp!"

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
    link_h_derived = sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
    assert b"srng_drain_rekick_ms" in link_h_derived and b"srng_step_rekick_ms" in link_h_derived
    assert b"mstate == 3u" in link_h_derived
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(link_h_derived)
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(
        sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(
        sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes())
    )
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)

    test_pr_cpp = sta_build_dir / "portable/station/TestProfileReady.cpp"
    shutil.copy2(sta_root / "TestProfileReady.cpp", test_pr_cpp)
    test_pr_bin = OUT / "TestProfileReady"
    run([
        "/usr/bin/g++", "-std=c++17", "-O2",
        "-DELDEN_TEST_READY=1", "-DELDEN_TEST_HTT_DRAIN=1", "-DELDEN_TEST_OEM_SRNG=1",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        str(test_pr_cpp), "-o", str(test_pr_bin),
    ], "host-test-profile-ready-compile-w28r", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w28r", OUT, env=env)
    print("[OK] Boss 3 Host TestProfileReady (READY + HTT_DRAIN + OEM_SRNG) PASSED")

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
    ], "wifi-station-compile-w28r", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    sta_raw = new_sta_obj.read_bytes()
    for req in (
        b"UMAC_REWAKE tag/step/oldW/scr/mhi/ev",
        b"TEARDOWN_CREDIT_ABORT phase/cred/wait/ev",
        b"EAPOL_M1_CACHE ready/up/bytes/gen",
        b"EAPOL_M1_REPLAY msg/bytes/TXready/up",
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
    ):
        assert req in sta_raw
    new_sta_sha = sha_file(new_sta_obj)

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
    print(f"[OK] Boss 3 libEldenPcie.a rebuilt (M2-preserve + Early-M1 cache/replay + REJOIN dpTxStop, weakened {weakened_count} syms, 0 FP/SIMD): {new_sta_sha[:16]}...")

    # ------------------------------------------------------------------
    # 4. GPU Track B: Rebuild NativeAdrenoMemory.o, NativeAdrenoUserClient.o,
    #    NativeAdrenoPublish.o (BoImport page pinning & 4K span walk outside g.lock)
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

    mem_cpp_bytes = abi_derive(
        "NativeAdrenoMemory.cpp",
        maint_derive("NativeAdrenoMemory.cpp", gpu_rt_src.memory((a740 / "NativeAdrenoMemory.cpp").read_bytes())),
    )
    uc_cpp_bytes = abi_derive("NativeAdrenoUserClient.cpp", (a740 / "NativeAdrenoUserClient.cpp").read_bytes())
    pub_cpp_bytes = abi_derive(
        "NativeAdrenoPublish.cpp",
        maint_derive("NativeAdrenoPublish.cpp", gpu_rt_src.publisher((a740 / "NativeAdrenoPublish.cpp").read_bytes())),
    )
    assert b"NativeAdrenoMemory::prepareImport(" in mem_cpp_bytes
    assert b"NativeAdrenoMemory::discardImport(" in mem_cpp_bytes
    assert b"NativeAdrenoMemory::adoptImport(" in mem_cpp_bytes
    assert b"NativeAdrenoUserClient::importBoPrepared(" in uc_cpp_bytes
    assert b"NativeAdrenoUserClient::recordImportFailure(" in uc_cpp_bytes
    assert b"NativeAdrenoMemory::prepareImport(callerTask,request.address" in pub_cpp_bytes
    assert b"core_->importBoPrepared(&request,callerTask,&prepared,&reply)" in pub_cpp_bytes
    assert b"NativeAdrenoMemory::discardImport(&prepared);" in pub_cpp_bytes
    assert b"holder=%u/%llu" in pub_cpp_bytes

    (gpu_src_dir / "NativeAdrenoMemory.cpp").write_bytes(mem_cpp_bytes)
    (gpu_src_dir / "NativeAdrenoUserClient.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + uc_cpp_bytes)
    (gpu_src_dir / "NativeAdrenoPublish.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + pub_cpp_bytes)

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
    rebuilt_gpu_objs = {}
    for base_name in ("NativeAdrenoMemory", "NativeAdrenoUserClient", "NativeAdrenoPublish"):
        obj_name = f"{base_name}.o"
        new_obj = OUT / obj_name
        old_obj = OUT / f"{base_name}.old.o"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), obj_name]))
        compile_cxx_cc1(
            BASE_NATIVE, "/NativeLegacyDisplay.cpp",
            gpu_src_dir / f"{base_name}.cpp", new_obj,
            gpu_inc, OUT, f"gpu-{base_name.lower()}-w28r", after_includes=gpu_after,
        )
        assert sections(new_obj).get("__DATA/__mod_init_func") == sections(old_obj).get("__DATA/__mod_init_func"), (
            f"__DATA,__mod_init_func changed in {obj_name}"
        )
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        new_sha = sha_file(new_obj)
        assert new_sha != sha_file(old_obj), f"{obj_name} did not change!"
        rebuilt_gpu_objs[obj_name] = (new_obj, new_sha)

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract", OUT, cwd=gpu_ar_dir)
    for obj_name, (new_obj, _) in rebuilt_gpu_objs.items():
        shutil.copy2(new_obj, gpu_ar_dir / obj_name)
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar", OUT, cwd=gpu_ar_dir)
    print(
        "[OK] GPU Track B libEldenGpu.a rebuilt (BoImport pin outside lock, 0 FP/SIMD): "
        + ", ".join(f"{k}={v[1][:12]}" for k, v in rebuilt_gpu_objs.items())
    )

    # ------------------------------------------------------------------
    # 5. Relink native.macho -> kernel.macho (Prelink 30/30) -> entry/kernel.macho
    # ------------------------------------------------------------------
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = []
    for s in w28o_lcmd:
        if s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        elif s == gpu_arg:
            lcmd.append(f"-Wl,-force_load,{new_gpu_ar}")
        else:
            lcmd.append(s)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28r", OUT, OUT)

    w28o_native = WAVE28O_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28r_mi_sz = mod_init_size(OUT / "native.macho")
    w28o_mi_sz = mod_init_size(w28o_native)
    assert w28r_mi_sz == w28o_mi_sz, f"__DATA,__mod_init_func size changed: {w28o_mi_sz} -> {w28r_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        b"holder=%u/%llu",
        b".elden_poster_snap_clean_w28r",
        b"ELDEN_POSTER_SNAP clean=1 marker=w28r removed=%u runtime=%u bundles=%u err=%d",
        b".elden_kbd_prefs_clean_w28r",
        b"ELDEN_KBD_PREFS clean=%d marker=w28r managed_err=%d user_unlink=%d",
        b"/private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any_submounts wp4=%d/%d wp5=%d/%d bg_err=%d bg_png_err=%d fg_err=%d",
        b"Elden Built-In Buttons",
        NEW_CONSUMER_DESC,
        b"UMAC_REWAKE tag/step/oldW/scr/mhi/ev",
        b"TEARDOWN_CREDIT_ABORT phase/cred/wait/ev",
        b"EAPOL_M1_CACHE ready/up/bytes/gen",
        b"EAPOL_M1_REPLAY msg/bytes/TXready/up",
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
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE",
        NEW_BT_SCAN_HEX.encode("ascii"),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    assert b"sheng-staged-apps=1" not in native_bytes
    assert b"<key>com.apple.coreduetd</key><true/>" not in native_bytes
    w28r_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28r_native_sha}")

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
    run(pre, "prelink-w28r", OUT, OUT)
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
    ], "entry-transform-w28r", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    w28r_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28r_entry_sha}")

    # ------------------------------------------------------------------
    # 6. Reuse & verify Wave 28o trustcache (3/3 4K CDHashes), ADT, NGPUADD2
    # ------------------------------------------------------------------
    w28o_img = WAVE28O_OUT_WIN / WAVE28O_IMG_NAME
    assert w28o_img.is_file(), f"Missing Wave 28o image: {w28o_img}"
    w28o_raw = w28o_img.read_bytes()
    w28o_ksz = struct.unpack_from("<I", w28o_raw, 8)[0]
    w28o_decomp = gzip.decompress(w28o_raw[4096:4096 + w28o_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28o_fat = Fat(w28o_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28o_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28o_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28o_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes
    w28o_cdhashes = [
        W28O_ARTIFACTS["NativeAdrenoMetal"]["cdhash"],
        W28O_ARTIFACTS["libvulkan_freedreno.dylib"]["cdhash"],
        W28O_ARTIFACTS["adrenoprobed"]["cdhash"],
    ]
    for h in w28o_cdhashes:
        assert bytes.fromhex(h) in trust_bytes
    verify_wave28j_adt(adt_bytes, adt_bytes, "pre-package Wave 28r ADT")
    ngpu_pre = unpack_ngpuadd2(gpuaddon_bytes)
    assert sha_bytes(ngpu_pre["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"][1]) == W28O_ARTIFACTS["NativeAdrenoMetal"]["sha256"]
    assert sha_bytes(ngpu_pre["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"][1]) == W28O_ARTIFACTS["libvulkan_freedreno.dylib"]["sha256"]
    assert sha_bytes(ngpu_pre["bin/adrenoprobed"][1]) == W28O_ARTIFACTS["adrenoprobed"]["sha256"]

    # ------------------------------------------------------------------
    # 7. Package FAT16 80 MiB + AVB sign + read-back verification
    # ------------------------------------------------------------------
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
        f"erto={RTC_OFFSET_SEC}",
        "elden-tear-wait=1", "elden-ui-replay=1", "elden-frame-preview=1",
    ):
        assert req_tok in toks, f"Missing required boot-arg token: {req_tok}"
    assert "metal-archive-fallback=1" not in toks, "Ineffective metal-archive-fallback=1 must be dropped in Wave 28r"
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
    assert "metal-archive-fallback=1" not in rb_toml
    assert "elden-ui-replay=1" in rb_toml and "elden-frame-preview=1" in rb_toml and "elden-tear-wait=1" in rb_toml
    rb_trust = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    assert rb_trust == trust_bytes
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == adt_bytes
    rb_adt_meta = verify_wave28j_adt(rb_adt, adt_bytes, "final AVB-signed image read-back ADT")
    rb_gpuaddon = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert rb_gpuaddon == gpuaddon_bytes

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28r-grand-merge",
        "baseline_commit": "eb1b9d8",
        "wave28r_integration": {
            "boss1_posterboard_runtime_and_bundle_snapshot_clean": True,
            "boss1_posterboard_marker": ".elden_poster_snap_clean_w28r",
            "boss1_metal_archive_fallback_dropped": True,
            "boss1_bg_png_bindfs_probe": True,
            "boss2_hid_pure_consumer_0x0c_0x01": True,
            "boss2_managed_kbd_prefs_reset": True,
            "boss2_kbd_prefs_marker": ".elden_kbd_prefs_clean_w28r",
            "boss3_wifi_mhictrl_m2_preserve": True,
            "boss3_wifi_m1_guard_1500ms": True,
            "boss3_wifi_rejoin_dp_tx_stop": True,
            "boss3_wifi_early_m1_cache_and_replay": True,
            "boss3_wifi_umac_awake_fast_return": True,
            "boss3_host_test_profile_ready_passed": True,
            "gpu_trackb_boimport_pin_outside_lock": True,
            "metal_plugin_artifacts": W28O_ARTIFACTS,
            "fat16_used_bytes": total_fat_files_bytes,
            "fat16_used_mib": round(total_fat_files_bytes / 1048576, 2),
            "fat16_capacity_mib": 80.0,
            "fat16_headroom_mib": round((80 * 1048576 - total_fat_files_bytes) / 1048576, 2),
            "adt_verified": rb_adt_meta,
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "NativeHidInput.late.o": new_hid_sha,
            "Station.o": new_sta_sha,
            "NativeAdrenoMemory.o": rebuilt_gpu_objs["NativeAdrenoMemory.o"][1],
            "NativeAdrenoUserClient.o": rebuilt_gpu_objs["NativeAdrenoUserClient.o"][1],
            "NativeAdrenoPublish.o": rebuilt_gpu_objs["NativeAdrenoPublish.o"][1],
            "native.macho": w28r_native_sha,
            "entry_kernel.macho": w28r_entry_sha,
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
