#!/usr/bin/env python3
"""Wave 28s (UX Performance + Settings/Battery + Soft Keyboard + Physical Buttons + Wi-Fi WBM/MHI):
Built on top of Wave 28r (b7c73e7, which already includes GPU Track B + CiscoMac 4K NativeAdrenoMetal
+ PosterBoard RuntimeSnapshot/SnapshotBundles clean + pure 0x0c/0x01 Consumer Control):
- P0 Perf & Settings -> Battery (kern_exec.o unit 584):
  1. Add UniXNU-sheng dev-kernel overhead disables to PE_builtin_boot_args (0 cmdline bytes):
     sched_preemption_disable_debug_mode=0 interrupt-masked-debug-mode=0 validation_disables=0x11040
  2. Disable PerfPowerServices*, coreduetd (frees ~2.3 CPU cores AND unblocks Settings -> Battery
     via fast XPC error instead of hanging on 32-thread wedged PerfPowerServices), plus bluetoothd
     (stops 8x AMFI crash-loops) & audiomxd (stops 520/s BTAudioHALPlugin.xpc retry storm).
     Keep liveactivitiesd, duetexpertd, biomesyncd strictly disabled; keep locationd & chronod enabled.
- P0 Interactive FPS (EldenDisplayGlue.o):
  Gate automatic afterInput GOP VRAM captures when elden-ui-replay=1 (only 1 boot frame + explicit
  RPC FRAME capture GOP VRAM), eliminating 113,288-pixel uncached VRAM reads during live user touch.
- P1 Soft Keyboard (EldenWatchdogPolicy.inc):
  Seed Managed Preferences in BOTH com.apple.keyboard.preferences.plist AND com.apple.Preferences.plist
  (HardwareKeyboardLastSeen=false, KeyboardMinimized=false, KeyboardAutomaticMinimizationEnabled=false,
  UIKeyboardAutomaticMinimizationEnabled=false, KeyboardFloating=false, KeyboardSplit=false; marker=w28s).
- P1 Physical Power & Volume Buttons (TransactionGate.o + EldenHidGlue.o + elden-buttons=1):
  SM8750 TB322FC SPMI Bus 0 / EE 0 read-only Observer polling (20ms, debounce, circuit breaker,
  serialized via EldenSpmi TransactionGate, zero chnls write mapping): Power (0x013 bit 7),
  Vol- (0x013 bit 6), Vol+ (0x18D bit 0 active-low) -> Consumer Report 2 (0x30 / 0xE9 / 0xEA).
- P0 Wi-Fi WBM & MHI Fix (Station.o):
  Fix MHI M0=2/M1=3/M2=4/M3=5 state decoding, remove 0x3004 1->0->1 drop-toggle & boot chdb+8*127
  write, restore 350ms settle + 4000ms M1 single-flight + 1-EAPOL/tick pacing.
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
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols, sections
from verify_v91_assets import verify_loader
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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
    OLD_KBD_DESC_PREFIX,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    verify_scalar_no_init,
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
    NEW_BT_SCAN_HEX,
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28k_wallpaper_widgets_uiauto import (
    FAT16_SAFE_CEILING_BYTES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28o_wallpaper_gpu import (
    W28O_ARTIFACTS,
    WAVE27_ADRENOPROBED_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28r_grand_merge import (
    WORK as WAVE28R_WORK,
    OUT_WIN as WAVE28R_OUT_WIN,
    IMG_NAME as WAVE28R_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28s-ux-perf-kbd-pwr-wifi")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28s-ux-perf-kbd-pwr-wifi-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28s-ux-perf-kbd-pwr-wifi.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28s-ux-perf-kbd-pwr-wifi.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28s (Perf+Batt+Kbd+PwrBtn+Wifi)"

W28S_DEV_KERNEL_PERF_ARGS = (
    "sched_preemption_disable_debug_mode=0 "
    "interrupt-masked-debug-mode=0 "
    "validation_disables=0x11040"
)
W28S_BUILTIN_BOOT_ARGS_STR = f"{BUILTIN_BOOT_ARGS_STR} {W28S_DEV_KERNEL_PERF_ARGS}"

BASE_32_DISABLED_SERVICES = [
    "com.apple.watchdogd",
    "com.apple.nehelper",
    "com.apple.fairplayd.A2",
    "com.apple.chronod",
    "com.apple.liveactivitiesd",
    "com.apple.identityservicesd",
    "com.apple.CommCenter",
    "com.apple.photoanalysisd",
    "com.apple.mediaanalysisd",
    "com.apple.mediastream.mstreamd",
    "com.apple.icloud.searchpartyd",
    "com.apple.findmy.findmybeaconingd",
    "com.apple.familycircled",
    "com.apple.financed",
    "com.apple.softwareupdateservicesd",
    "com.apple.ndoagent",
    "com.apple.biomesyncd",
    "com.apple.email.maild",
    "com.apple.amsengagementd",
    "com.apple.adid",
    "com.apple.eyereliefd",
    "com.apple.passd",
    "com.apple.mobile.obliteration",
    "com.apple.coreduetd",
    "com.apple.PerfPowerServices",
    "com.apple.PerfPowerServicesExtended",
    "com.apple.perfpowermetricd",
    "com.apple.siriinferenced",
    "com.apple.siriknowledged",
    "com.apple.siriactionsd",
    "com.apple.duetexpertd",
    "com.apple.modelcatalogd",
]

# Wave 28s disabled policy:
# - Unban ONLY com.apple.chronod (keeps locationd + chronod enabled)
# - Re-disable PerfPowerServices*, coreduetd (saves ~2.3 CPU cores & unblocks Settings -> Battery)
# - Disable bluetoothd (stops 8x AMFI crash-loops) & audiomxd (stops 520/s BTAudioHALPlugin storm)
# - Strictly keep liveactivitiesd, duetexpertd, biomesyncd disabled
W28S_DISABLED_SERVICES = [
    s for s in BASE_32_DISABLED_SERVICES if s != "com.apple.chronod"
] + ["com.apple.bluetoothd", "com.apple.audiomxd"]


def build_wave28s_watchdog_policy(wd_text: str, builtin_boot_args_str: str):
    disabled_services = list(W28S_DISABLED_SERVICES)
    assert len(disabled_services) == len(set(disabled_services)) == 33
    for must_keep in (
        "com.apple.liveactivitiesd",
        "com.apple.duetexpertd",
        "com.apple.biomesyncd",
        "com.apple.PerfPowerServices",
        "com.apple.PerfPowerServicesExtended",
        "com.apple.perfpowermetricd",
        "com.apple.coreduetd",
        "com.apple.bluetoothd",
        "com.apple.audiomxd",
    ):
        assert must_keep in disabled_services
    for must_enable in ("com.apple.locationd", "com.apple.chronod"):
        assert must_enable not in disabled_services

    log_marker = (
        "(nehelper+lite31+bt+audiomxd+perfpower+coreduetd=disabled; "
        "locationd+chronod=enabled)"
    )

    old_block = (
        '    static const char policy_unported[] = "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict>"\n'
        '        "<key>com.apple.watchdogd</key><true/>"\n'
        '        "<key>com.apple.nehelper</key><true/>"\n'
        '        "<key>com.apple.locationd</key><true/></dict></plist>\\n";'
    )
    entry_lines = [f'        "<key>{svc}</key><true/>"' for svc in disabled_services]
    new_block = (
        '    static const char policy_unported[] = "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict>"\n'
        + "\n".join(entry_lines)
        + '\n        "</dict></plist>\\n";'
    )
    assert old_block in wd_text
    out = wd_text.replace(old_block, new_block, 1)

    old_limit = "    if (policy_bytes > 0x600) return EINVAL;"
    new_limit = "    if (policy_bytes > 0x1000) return EINVAL;"
    assert old_limit in out
    out = out.replace(old_limit, new_limit, 1)

    old_write = (
        "    if ((error = copyout(policy, scratch+0x200, policy_bytes))) goto done;\n"
        "    struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=policy_bytes};\n"
        "    user_ssize_t written = 0;\n"
        "    if ((error = write(p, &wr, &written))) goto done;\n"
        "    if (written != (user_ssize_t)(policy_bytes)) { error=EIO; goto done; }"
    )
    new_write = (
        "    for (size_t sent = 0; sent < policy_bytes;) {\n"
        "        size_t piece = (policy_bytes - sent) < 0x1f0 ? (policy_bytes - sent) : 0x1f0;\n"
        "        if ((error = copyout(policy + sent, scratch + 0x200, piece))) goto done;\n"
        "        struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=piece};\n"
        "        user_ssize_t written = 0;\n"
        "        if ((error = write(p, &wr, &written))) goto done;\n"
        "        if (written != (user_ssize_t)(piece)) { error=EIO; goto done; }\n"
        "        sent += piece;\n"
        "    }"
    )
    assert old_write in out
    out = out.replace(old_write, new_write, 1)

    old_log = "(nehelper; locationd=disabled)"
    assert old_log in out
    out = out.replace(old_log, log_marker, 1)

    assert 'tz_target[] = "/var/db/timezone/zoneinfo/Asia/Hong_Kong"' in out
    assert "/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in out

    builtin_decl = (
        "\n/* Wave 28s: Board-static kernel-only boot-args + UniXNU-sheng dev-kernel perf disables. */\n"
        f'char PE_builtin_boot_args[] = "{builtin_boot_args_str}";\n'
    )
    out = out + builtin_decl

    rendered_policy = (
        '<?xml version="1.0"?><plist version="1.0"><dict>'
        + "".join(f"<key>{svc}</key><true/>" for svc in disabled_services)
        + "</dict></plist>\n"
    )
    policy_bytes_len = len(rendered_policy.encode("ascii"))
    assert 0 < policy_bytes_len <= 0x1000
    return out, rendered_policy, policy_bytes_len, disabled_services, log_marker


def main():
    assert WORKTREE.is_dir() and (WORKTREE / "scripts").is_dir()
    assert WAVE28R_WORK.is_dir(), f"Missing Wave 28r work dir: {WAVE28R_WORK}"

    assert sha_file(UEFI_EARLYWDT_FD) == EXPECTED_UEFI_EARLYWDT_SHA
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ['PATH']}")

    w28r_lcmd = json.loads((WAVE28R_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28r_lcmd if "libNativeLegacyDisplay.late.a" in s)
    pcie_arg = next(s for s in w28r_lcmd if "libEldenPcie.a" in s)
    txgate_arg = next(s for s in w28r_lcmd if s.endswith("/TransactionGate.o"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_txgate_obj = Path(txgate_arg)
    assert old_disp_ar.is_file() and old_pcie_ar.is_file() and old_txgate_obj.is_file()

    fl_idx = w28r_lcmd.index("-filelist")
    old_filelist_lines = Path(w28r_lcmd[fl_idx + 1]).read_text().splitlines()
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

    # ------------------------------------------------------------------
    # 1. Rebuild kern_exec.o (unit 584):
    #    - 33 disabled services (PerfPowerServices*, coreduetd, bluetoothd, audiomxd disabled)
    #    - PE_builtin_boot_args with UniXNU-sheng dev-kernel perf disables
    #    - Managed Preferences for BOTH com.apple.keyboard.preferences AND com.apple.Preferences
    # ------------------------------------------------------------------
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28s_text, rendered_policy, _policy_bytes_len, _disabled_services, log_marker = (
        build_wave28s_watchdog_policy(wd_src.read_text(encoding="utf-8"), W28S_BUILTIN_BOOT_ARGS_STR)
    )
    for req_wd in (
        ".elden_poster_snap_clean_w28r",
        ".elden_kbd_prefs_clean_w28s",
        "ELDEN_KBD_PREFS clean=%d marker=w28s managed_err=%d pref_err=%d user_unlink=%d",
        "/private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist",
        "/private/var/Managed Preferences/mobile/com.apple.Preferences.plist",
        "KeyboardAutomaticMinimizationEnabled",
        "UIKeyboardAutomaticMinimizationEnabled",
        "sched_preemption_disable_debug_mode=0",
        "interrupt-masked-debug-mode=0",
        "validation_disables=0x11040",
    ):
        assert req_wd in wd_w28s_text, f"Missing {req_wd!r} in Wave 28s EldenWatchdogPolicy.inc"
    wd_bytes, wd_n = guard_mod.patch(wd_w28s_text.encode("utf-8"))
    assert wd_n == 1
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_bytes(wd_bytes)

    new_daemon_cd = W28O_ARTIFACTS["adrenoprobed"]["cdhash"]

    w28r_wp_hdr = WAVE28R_WORK / "kernel/EldenWave30eUiPayload.h"
    assert w28r_wp_hdr.is_file()
    shutil.copy2(w28r_wp_hdr, OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28R_WORK / "kernel/kern_exec.overlay.json").read_text())
    wd_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal wd_swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(wd_out)
                wd_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    assert wd_swapped >= 1
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    ke_env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    ke_env.pop("SDKROOT", None)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    ke_cmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "kern-exec-w28s", OUT, cwd=ke_cwd, env=ke_env)
    assert sections(new_kern_exec_obj).get("__DATA/__mod_init_func") == sections(old_kern_exec_path).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_kern_exec_path, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        bytes.fromhex(new_daemon_cd),
        bytes.fromhex(WAVE27_ADRENOPROBED_CDHASH),
        b".elden_kbd_prefs_clean_w28s",
        b"ELDEN_KBD_PREFS clean=%d marker=w28s managed_err=%d pref_err=%d user_unlink=%d",
        b"/private/var/Managed Preferences/mobile/com.apple.Preferences.plist",
        b"KeyboardAutomaticMinimizationEnabled",
        b"sched_preemption_disable_debug_mode=0",
        b"validation_disables=0x11040",
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] Step 1 kern_exec.o rebuilt (33 disabled + dev perf boot_args + com.apple.Preferences Managed Prefs, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # 2. Rebuild TransactionGate.o (adds EldenSpmiButtonsOwner=4, pure-scalar)
    # ------------------------------------------------------------------
    txgate_src = WORKTREE / "drivers/EldenSpmi/TransactionGate.c"
    assert b"EldenSpmiButtonsOwner" in txgate_src.read_bytes()
    new_txgate_obj = OUT / "TransactionGate.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(WORKTREE / "drivers/EldenSpmi"),
        "-c", str(txgate_src), "-o", str(new_txgate_obj),
    ], "spmi-txgate-compile-w28s", OUT, env=env)
    verify_scalar_no_init(new_txgate_obj, OUT, "TransactionGate.o")
    assert_zero_fp_simd_obj(new_txgate_obj, "TransactionGate.o")
    check_zero_fp_simd_diff(old_txgate_obj, new_txgate_obj, "TransactionGate.o")
    new_txgate_sha = sha_file(new_txgate_obj)
    print(f"[OK] Step 2 TransactionGate.o rebuilt (EldenSpmiButtonsOwner=4, 0 FP/SIMD): {new_txgate_sha[:16]}...")

    # ------------------------------------------------------------------
    # 3. Rebuild EldenHidGlue.o (SM8750 physical buttons) + EldenDisplayGlue.o
    #    (gate automatic afterInput preview when replay=1) inside libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    hid_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not hid_cwd.exists():
        hid_cwd = OUT

    old_hid_glue_obj = OUT / "EldenHidGlue.old.o"
    old_hid_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))
    hid_glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    assert b"ELDEN_BUTTONS started spmi=v7.2" in hid_glue_src.read_bytes()
    glue_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenHidGlue.cpp"))
    gcmd = list(res[str(glue_idx)]["command"])
    if "-ivfsoverlay" in gcmd:
        gvi = gcmd.index("-ivfsoverlay") + 1
        gov = json.loads(Path(gcmd[gvi]).read_text())
        gov["fallthrough"] = True
        gov_p = OUT / "EldenHidGlue.overlay.json"
        gov_p.write_text(json.dumps(gov))
        gcmd[gvi] = str(gov_p)
    old_gsrc = next(x for x in gcmd if x.endswith("/EldenHidGlue.cpp"))
    gcmd[gcmd.index(old_gsrc)] = str(hid_glue_src)
    new_hid_glue_obj = OUT / "EldenHidGlue.o"
    gcmd[gcmd.index("-o") + 1] = str(new_hid_glue_obj)
    ins_g = gcmd.index("-cc1") + 1
    gcmd = gcmd[:ins_g] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + gcmd[ins_g:]
    run(gcmd, "hid-glue-compile-w28s", OUT, cwd=hid_cwd, env=env)
    assert sections(new_hid_glue_obj).get("__DATA/__mod_init_func") == sections(old_hid_glue_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_hid_glue_obj, "EldenHidGlue.o")
    check_zero_fp_simd_diff(old_hid_glue_obj, new_hid_glue_obj, "EldenHidGlue.o")
    assert b"ELDEN_BUTTONS started spmi=v7.2" in new_hid_glue_obj.read_bytes()
    new_hid_glue_sha = sha_file(new_hid_glue_obj)

    old_disp_glue_obj = OUT / "EldenDisplayGlue.old.o"
    old_disp_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenDisplayGlue.o"]))
    w28k_disp_src = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto/kernel/EldenDisplayGlue.cpp")
    assert w28k_disp_src.is_file(), f"Missing Wave 28k EldenDisplayGlue.cpp: {w28k_disp_src}"
    disp_text = w28k_disp_src.read_text(encoding="utf-8")
    old_gate = "}else if(!previewNonBlank || (!afterInput && (!previewFullFrame || previewAutomatic>=2)))return -1;"
    new_gate = "}else if(!previewNonBlank || (replay && previewAutomatic>=1) || (!afterInput && (!previewFullFrame || previewAutomatic>=2)))return -1;"
    assert disp_text.count(old_gate) == 1
    assert "native_legacy_fb_cache_mode" in disp_text
    disp_glue_src = OUT / "EldenDisplayGlue.cpp"
    disp_glue_src.write_text(disp_text.replace(old_gate, new_gate, 1), encoding="utf-8")
    dglue_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenDisplayGlue.cpp"))
    dcmd = list(res[str(dglue_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "EldenDisplayGlue.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/EldenDisplayGlue.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_glue_src)
    new_disp_glue_obj = OUT / "EldenDisplayGlue.o"
    dcmd[dcmd.index("-o") + 1] = str(new_disp_glue_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + ["-I", str(WORKTREE / "drivers/EldenGpu"), "-I", str(WORKTREE / "drivers/EldenFramebuffer"), "-I", str(w28k_disp_src.parent), "-target-feature", "-neon", "-target-feature", "-fp-armv8"] + dcmd[ins_d:]
    run(dcmd, "disp-glue-compile-w28s", OUT, cwd=hid_cwd, env=env)
    assert sections(new_disp_glue_obj).get("__DATA/__mod_init_func") == sections(old_disp_glue_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_disp_glue_obj, "EldenDisplayGlue.o")
    check_zero_fp_simd_diff(old_disp_glue_obj, new_disp_glue_obj, "EldenDisplayGlue.o")
    new_disp_glue_sha = sha_file(new_disp_glue_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_glue_obj, disp_ar_dir / "EldenHidGlue.o")
    shutil.copy2(new_disp_glue_obj, disp_ar_dir / "EldenDisplayGlue.o")
    dma_nm = subprocess.check_output([str(LLVM_NM), str(disp_ar_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 3 libNativeLegacyDisplay.late.a rebuilt (EldenHidGlue={new_hid_glue_sha[:16]}... EldenDisplayGlue={new_disp_glue_sha[:16]}... Touch-DMA intact, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # 4. Rebuild Station.o (Wi-Fi WBM/MHI fix: M0=2/M1=3/M2=4/M3=5 + 350ms settle +
    #    4000ms M1 single-flight + 1-EAPOL/tick pacing + no 0x3004 drop-toggle)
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
        b"if((mstate==3u||mstate==4u)&&mstat!=0xffffffffu)",
        b"if((mstate==5u||mstate==6u)&&mstat!=0xffffffffu)",
        b"now>=tx_ready_ms+350ull",
        b"m1_guard=4000ull;",
    ):
        assert req in s4, f"Wave 28s Wi-Fi marker {req!r} missing in derived Station.cpp!"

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
    assert b"(mstate == 5u || mstate == 6u)" in link_h_derived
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
    ], "host-test-profile-ready-compile-w28s", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w28s", OUT, env=env)
    print("[OK] Step 4a Host TestProfileReady (READY + HTT_DRAIN + OEM_SRNG) PASSED")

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
    ], "wifi-station-compile-w28s", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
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
    print(f"[OK] Step 4b libEldenPcie.a rebuilt (MHI M0/M1/M2/M3 fix + 350ms settle + 4000ms M1 guard, weakened {weakened_count} syms, 0 FP/SIMD): {new_sta_sha[:16]}...")

    # ------------------------------------------------------------------
    # 5. Relink native.macho -> kernel.macho (Prelink 30/30) -> entry/kernel.macho
    # ------------------------------------------------------------------
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = []
    for s in w28r_lcmd:
        if s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        elif s == txgate_arg:
            lcmd.append(str(new_txgate_obj))
        else:
            lcmd.append(s)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28s", OUT, OUT)

    w28r_native = WAVE28R_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(w28r_native), "__DATA,__mod_init_func size changed!"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        b"ELDEN_BUTTONS started spmi=v7.2",
        b"ELDEN_BUTTONS mask=0x%x",
        b".elden_kbd_prefs_clean_w28s",
        b"ELDEN_KBD_PREFS clean=%d marker=w28s managed_err=%d pref_err=%d user_unlink=%d",
        b"/private/var/Managed Preferences/mobile/com.apple.Preferences.plist",
        b"sched_preemption_disable_debug_mode=0",
        b"<key>com.apple.PerfPowerServices</key><true/>",
        b"<key>com.apple.coreduetd</key><true/>",
        b"<key>com.apple.bluetoothd</key><true/>",
        b"<key>com.apple.audiomxd</key><true/>",
        b"Elden Built-In Buttons",
        NEW_CONSUMER_DESC,
        b"UMAC_REWAKE tag/step/oldW/scr/mhi/ev",
        b"EAPOL_M1_CACHE ready/up/bytes/gen",
        b"ELDEN_FRAME_BEGIN",
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE",
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w28s_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 5 native.macho linked & verified (0 new mod_init): {w28s_native_sha}")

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
    run(pre, "prelink-w28s", OUT, OUT)

    meta = json.loads((OUT / "kernel.json").read_text())
    cnt = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert cnt == 30, f"Expected 30 prelinked kexts, got {cnt}"

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w28s", OUT, WORK)
    kc_entry = ENTRY / "kernel.macho"
    ek_bytes = kc_entry.read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: kernel.macho={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # 6. Reuse verified Wave 28r trustcache (3/3 4K CDHashes), ADT, NGPUADD2
    # ------------------------------------------------------------------
    w28r_img = WAVE28R_OUT_WIN / WAVE28R_IMG_NAME
    assert w28r_img.is_file(), f"Missing Wave 28r signed image: {w28r_img}"
    w28r_raw = w28r_img.read_bytes()
    w28r_ksz = struct.unpack_from("<I", w28r_raw, 8)[0]
    w28r_decomp = gzip.decompress(w28r_raw[4096:4096 + w28r_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28r_fat = Fat(w28r_decomp[len(shim) + len(uefi_bytes):])

    trust_bytes = w28r_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    adt_bytes = w28r_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28r_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    verify_wave28j_adt(adt_bytes, adt_bytes, "reused ADT")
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
    assert metadata(stock_vbmeta)["chains"]["boot"][0] == 3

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
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot_args exceeds 1023 B: {boot_args_bytes}"
    toks = new_args.split()
    for req_tok in MANDATORY_CMDLINE_TOKENS + (
        f"erto={RTC_OFFSET_SEC}",
        "elden-tear-wait=1", "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ):
        assert req_tok in toks, f"Missing required boot-arg token: {req_tok}"
    assert "metal-archive-fallback=1" not in toks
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

    # Full read-back verification
    rb_raw = win_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_toml = rb_fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    assert "elden-buttons=1" in rb_toml and "elden-ui-replay=1" in rb_toml and "elden-frame-preview=1" in rb_toml
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache") == trust_bytes
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt") == adt_bytes
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon") == gpuaddon_bytes

    out_sha = sha_file(win_img)
    assert out_sha == sha_file(signed)

    audit = {
        "wave": "wave28s-ux-perf-kbd-pwr-wifi",
        "title": TITLE,
        "session": session,
        "image_path_win": str(win_img),
        "image_sha256": out_sha,
        "image_bytes": win_img.stat().st_size,
        "boot_args_bytes": boot_args_bytes,
        "kern_exec_sha256": new_ke_sha,
        "txgate_sha256": new_txgate_sha,
        "hid_glue_sha256": new_hid_glue_sha,
        "disp_glue_sha256": new_disp_glue_sha,
        "wifi_station_sha256": new_sta_sha,
        "native_macho_sha256": w28s_native_sha,
        "kernel_macho_sha256": ek_sha,
        "disabled_services_count": len(W28S_DISABLED_SERVICES),
        "disabled_services": W28S_DISABLED_SERVICES,
        "builtin_boot_args": W28S_BUILTIN_BOOT_ARGS_STR,
        "avb_rollback_index": checked.index,
        "avb_rollback_index_location": checked.location,
        "wifi_daemon_cdhash": new_daemon_cd,
        "zero_fp_simd": True,
        "zero_new_mod_init": True,
        "prelink_kexts": 30,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 28s image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
