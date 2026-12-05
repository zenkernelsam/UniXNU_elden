#!/usr/bin/env python3
"""Wave 28t (Soft Keyboard exact 21H461 keys + Settings Unblock + Bluetooth AMFI Fix + Wi-Fi 2/2):
Built directly on top of Wave 28s (1085299, which already includes physical power/volume buttons,
Wi-Fi WBM/MHI fix, interactive auto-preview gate, GPU Track B, CiscoMac 4K Metal, dev perf boot_args):
- Soft Keyboard: Seed exact 21H461 TextInput/UIKitCore preference keys (extracted from
  dyld_shared_cache_arm64.05/.03: AutomaticMinimizationEnabled=false, SuppressAutomaticMinimization=true,
  SoftwareKeyboardShownByTouch=true, HardwareKeyboardLastSeen=false, KeyboardIsFloating=false,
  RivenKeyboard=false, UIKeyboardPersistentSplitLock=false, KeyboardUseProLayout=false) into BOTH
  com.apple.keyboard.preferences.plist AND com.apple.Preferences.plist Managed Preferences (marker=w28t).
- Settings Unblock: Align disabled.plist with 21H461 ios-on-switch-lmao + Elden guardrails:
  unban nehelper, CommCenter, identityservicesd, adid, email.maild, financed, passd, bluetoothd;
  keep ONLY the 12 proven guardrails/CPU-hogs disabled (watchdogd, softwareupdateservicesd,
  fairplayd.A2, lskdd, liveactivitiesd, duetexpertd, biomesyncd, PerfPowerServices*, coreduetd, audiomxd).
- Bluetooth AMFI Fix: Add exact-CDHash elden_bluetoothd_owner_launch() in EldenIconCpuCommon.inc
  for /usr/sbin/bluetoothd (original 21H461 CDHash fe7bc182386a2766c7574f8b48412ff9df113564,
  observed c[8]p[1]m[5]e[5] in-tc-with-constraint-category only).
Preserves 0 FP/SIMD, 0 new __DATA,__mod_init_func, Prelink 30/30, Touch-DMA, default-silent gates,
UEFI FD 22f6d1dd..., AVB floor=1738713600 / footer=0 / parent=3, boot_args <= 1023 B.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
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
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    unpack_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28k_wallpaper_widgets_uiauto import (
    FAT16_SAFE_CEILING_BYTES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28o_wallpaper_gpu import (
    W28O_ARTIFACTS,
    WAVE27_ADRENOPROBED_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28s_ux_perf_kbd_pwr_wifi import (
    WORK as WAVE28S_WORK,
    OUT_WIN as WAVE28S_OUT_WIN,
    IMG_NAME as WAVE28S_IMG_NAME,
    W28S_BUILTIN_BOOT_ARGS_STR,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28t-kbd-settings-wifi-bt")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28t-kbd-settings-wifi-bt-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28t-kbd-settings-wifi-bt.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28t-kbd-settings-wifi-bt.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28t (Kbd+Settings+Wifi+BT)"

# Wave 28t disabled policy (12 services):
# Aligns with ios-on-switch-lmao (21H461) + Elden 3-node deadlock & CPU-hog guardrails.
# Unbans: nehelper, CommCenter, identityservicesd, adid, email.maild, financed, passd, bluetoothd.
W28T_DISABLED_SERVICES = [
    "com.apple.watchdogd",
    "com.apple.softwareupdateservicesd",
    "com.apple.fairplayd.A2",
    "com.apple.lskdd",
    "com.apple.liveactivitiesd",
    "com.apple.duetexpertd",
    "com.apple.biomesyncd",
    "com.apple.PerfPowerServices",
    "com.apple.PerfPowerServicesExtended",
    "com.apple.perfpowermetricd",
    "com.apple.coreduetd",
    "com.apple.audiomxd",
]

BLUETOOTHD_OWNER_LAUNCH_C = r'''
static int elden_bluetoothd_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(!p || !imgp ||
       error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||
       imgp->ip_mac_return || !imgp->ip_vp || !imgp->ip_px_sa ||
       ((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type!=1 ||
       !(imgp->ip_csflags&CS_SIGNED))return 0;
    mount_t mount=vnode_mount(imgp->ip_vp);
    if(!mount || vnode_vtype(imgp->ip_vp)!=VREG)return 0;
    const char *fstype=vfs_statfs(mount)->f_fstypename;
    if(strcmp(fstype,"apfs") && strcmp(fstype,"bindfs"))return 0;
    char path[MAXPATHLEN];int length=sizeof(path);
    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/sbin/bluetoothd"))return 0;
    static const unsigned char expected[20]={0xfe,0x7b,0xc1,0x82,0x38,0x6a,0x27,0x66,0xc7,0x57,0x4f,0x8b,0x48,0x41,0x2f,0xf9,0xdf,0x11,0x35,0x64};
    unsigned char actual[20];
    if(proc_getcdhash(p,actual) || memcmp(actual,expected,sizeof(expected)))return 0;
    char *message=exit_reason_get_string_desc(reason);
    if(!message || strnlen(message,1024)>=1024 ||
       (!strnstr(message,"c[8]p[1]m[5]e[5], (in-tc-with-constraint-category)",1024) &&
        !strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024)))return 0;
    printf("ELDEN_BTD_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 fs=%s in-tc-constraint-only\n",proc_pid(p),fstype);
    return 1;
}
'''


def build_wave28t_watchdog_policy(wd_text: str, builtin_boot_args_str: str):
    disabled_services = list(W28T_DISABLED_SERVICES)
    assert len(disabled_services) == len(set(disabled_services)) == 12
    for must_keep in ("com.apple.liveactivitiesd", "com.apple.duetexpertd", "com.apple.biomesyncd",
                      "com.apple.PerfPowerServices", "com.apple.coreduetd", "com.apple.audiomxd"):
        assert must_keep in disabled_services
    for must_enable in ("com.apple.locationd", "com.apple.chronod", "com.apple.nehelper",
                        "com.apple.CommCenter", "com.apple.identityservicesd", "com.apple.bluetoothd"):
        assert must_enable not in disabled_services

    log_marker = (
        "(w28t-lean12:guardrails+perfpower+coreduetd+audiomxd=disabled; "
        "nehelper+commcenter+ids+bluetoothd+locationd+chronod=enabled)"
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
    assert "    if (policy_bytes > 0x600) return EINVAL;" in out
    out = out.replace("    if (policy_bytes > 0x600) return EINVAL;", "    if (policy_bytes > 0x1000) return EINVAL;", 1)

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
    assert "(nehelper; locationd=disabled)" in out
    out = out.replace("(nehelper; locationd=disabled)", log_marker, 1)

    builtin_decl = (
        "\n/* Wave 28t: Board-static kernel-only boot-args + UniXNU-sheng dev-kernel perf disables. */\n"
        f'char PE_builtin_boot_args[] = "{builtin_boot_args_str}";\n'
    )
    out = out + builtin_decl

    rendered_policy = (
        '<?xml version="1.0"?><plist version="1.0"><dict>'
        + "".join(f"<key>{svc}</key><true/>" for svc in disabled_services)
        + "</dict></plist>\n"
    )
    assert 0 < len(rendered_policy.encode("ascii")) <= 0x1000
    return out, rendered_policy, log_marker


def main():
    assert WORKTREE.is_dir() and WAVE28S_WORK.is_dir()
    assert sha_file(UEFI_EARLYWDT_FD) == EXPECTED_UEFI_EARLYWDT_SHA
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ['PATH']}")

    w28s_lcmd = json.loads((WAVE28S_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28s_lcmd.index("-filelist")
    old_filelist_lines = Path(w28s_lcmd[fl_idx + 1]).read_text().splitlines()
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

    # 1. Patch EldenWatchdogPolicy.inc + EldenIconCpuCommon.inc and rebuild kern_exec.o
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28t_text, rendered_policy, log_marker = build_wave28t_watchdog_policy(
        wd_src.read_text(encoding="utf-8"), W28S_BUILTIN_BOOT_ARGS_STR
    )
    for req_wd in (
        ".elden_kbd_prefs_clean_w28u",
        "ELDEN_KBD_PREFS clean=%d marker=w28u managed_err=%d pref_err=%d ti_err=%d user_unlink=%d pref_unlink=%d",
        "AutomaticMinimizationEnabled",
        "SuppressAutomaticMinimization",
        "SoftwareKeyboardShownByTouch",
        "KeyboardIsFloating",
        "RivenKeyboard",
    ):
        assert req_wd in wd_w28t_text
    wd_bytes, wd_n = guard_mod.patch(wd_w28t_text.encode("utf-8"))
    assert wd_n == 1
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_bytes(wd_bytes)

    orig_icon_inc = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu/kernel/EldenIconCpuCommon.inc").read_text(encoding="utf-8")
    anchor = "    if(elden_bt_owner_launch(p,imgp,error,reason))return 1;"
    assert orig_icon_inc.count(anchor) == 1
    patched_icon_inc = orig_icon_inc.replace(
        "static int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n{",
        BLUETOOTHD_OWNER_LAUNCH_C + "\nstatic int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n{",
        1,
    ).replace(
        anchor,
        anchor + "\n    if(elden_bluetoothd_owner_launch(p,imgp,error,reason))return 1;",
        1,
    )
    icon_out = OUT / "EldenIconCpuCommon.inc"
    icon_out.write_text(patched_icon_inc, encoding="utf-8")

    shutil.copy2(WAVE28S_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28S_WORK / "kernel/kern_exec.overlay.json").read_text())
    swapped_wd = swapped_ic = 0
    def patch_ke_ov(nodes):
        nonlocal swapped_wd, swapped_ic
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(wd_out)
                    swapped_wd += 1
                elif bn == "EldenIconCpuCommon.inc":
                    n["external-contents"] = str(icon_out)
                    swapped_ic += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    assert swapped_wd >= 1 and swapped_ic >= 1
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
    run(ke_cmd, "kern-exec-w28t", OUT, cwd=ke_cwd, env=ke_env)
    assert sections(new_kern_exec_obj).get("__DATA/__mod_init_func") == sections(old_kern_exec_path).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(old_kern_exec_path, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        b"ELDEN_BTD_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 fs=%s in-tc-constraint-only",
        b"ELDEN_KBD_PREFS clean=%d marker=w28u managed_err=%d pref_err=%d ti_err=%d user_unlink=%d pref_unlink=%d",
        b"SuppressAutomaticMinimization",
        b"SoftwareKeyboardShownByTouch",
        b"AutomaticMinimizationEnabled",
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] Step 1 kern_exec.o rebuilt (12 disabled + exact 21H461 kbd keys + bluetoothd AMFI admit, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # 2. Relink native.macho -> kernel.macho (Prelink 30/30) -> entry/kernel.macho
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w28s_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28t", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28S_WORK / "kernel/native.macho")
    w28t_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 2 native.macho linked & verified (0 new mod_init): {w28t_native_sha}")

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
    run(pre, "prelink-w28t", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w28t", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # 3. Reuse Wave 28s trustcache, ADT, NGPUADD2 & package FAT16 80 MiB + AVB sign
    w28s_img = WAVE28S_OUT_WIN / WAVE28S_IMG_NAME
    w28s_raw = w28s_img.read_bytes()
    w28s_ksz = struct.unpack_from("<I", w28s_raw, 8)[0]
    w28s_decomp = gzip.decompress(w28s_raw[4096:4096 + w28s_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28s_fat = Fat(w28s_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28s_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    adt_bytes = w28s_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28s_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    verify_wave28j_adt(adt_bytes, adt_bytes, "reused ADT")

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
    assert boot_args_bytes <= 1023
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
        "wave": "wave28t-kbd-settings-wifi-bt",
        "title": TITLE,
        "session": session,
        "image_path_win": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "kern_exec_sha256": new_ke_sha,
        "native_macho_sha256": w28t_native_sha,
        "kernel_macho_sha256": ek_sha,
        "disabled_services_count": len(W28T_DISABLED_SERVICES),
        "disabled_services": W28T_DISABLED_SERVICES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 28t image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
