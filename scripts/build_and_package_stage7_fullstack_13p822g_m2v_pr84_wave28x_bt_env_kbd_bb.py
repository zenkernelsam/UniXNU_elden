#!/usr/bin/env python3
"""
Wave 28x: Bluetooth BT_CHIP+BT_HCI_TRANSPORT Env Injection + backboardd Kbd Fixup
=================================================================================
Built directly on top of Wave 28w (which already includes:
- ELDEN_WCN + ELDEN_PCIE radio restore (WcnPowerNative 958 segs + EldenWifi WBM/MHI fix)
- ELDEN_BTD_OWNER_LAUNCH exact-CDHash cs=0x300 respawn admission
- ADT /arm-io/bluetooth local-mac-address=02:70:32:2f:c0:02 + /chosen/mac-address-bluetooth0
- Physical Power/Vol+/Vol- buttons (hardware-verified), default rainbow wallpaper, 120 Hz):

Two surgical reverse-engineered fixes from 21H461 binaries:
1. Bluetooth (kern_exec.c):
   Disassembly of 21H461 /usr/sbin/bluetoothd at crash site 0x1002f2fc0 proved
   singleton initializer 0x10031ad30 (BluetoothChip::GetInstance) returned NULL
   because MGIsDeviceOneOfType didn't match iPad8,1 and getenv("BT_CHIP") wasn't
   set ("BT_CHIP=ACI BT" instantiates generic chip type 2000 at 0x10031ae24!).
   Inject BT_CHIP="ACI BT" and BT_HCI_TRANSPORT="H4:POSIX:com.apple.uart.sk.bluetooth,8000000"
   for /usr/sbin/bluetoothd in exec_extract_strings() (pure-scalar, 0 alloc).
2. Soft Keyboard (ADT /chosen/text-fixups):
   Disassembly of 21H461 /usr/libexec/backboardd proved 0x10004ae84 is the ONLY
   site calling _GSKeyboardSetHardwareKeyboardAttached(gs, 1) (mov w1, #0x1 =
   21008052). Append 4-byte text-fixup `backboardd,4ae84,21008052,01008052`
   (mov w1, #0x0) to /chosen/text-fixups (60 <= CS_TEXT_FIXUP_MAX=64) to test
   and clear backboardd's hardware-keyboard-attached state.
3. Settings stability:
   Restore 12-service disabled.plist (re-disable PerfPowerServices* to eliminate
   its 32-thread high watermark while keeping nehelper/CommCenter/IDS/bluetoothd).

Safety invariants preserved: 0 FP/SIMD, 0 new __mod_init_func, Prelink 30/30,
UEFI FD 22f6d1dd..., AVB floor=1738713600 / footer=0 / parent=3, boot_args <= 1023 B.
"""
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
    UEFI_EARLYWDT_FD,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    load_py_module,
    assert_zero_fp_simd_obj,
    adt_decode, adt_encode, _find_child, _get_prop, _set_prop,
    verify_wave28j_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28s_ux_perf_kbd_pwr_wifi import (
    W28S_BUILTIN_BOOT_ARGS_STR,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28t_kbd_settings_wifi_bt import (
    W28T_DISABLED_SERVICES,
    build_wave28t_watchdog_policy,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28v_bt_batt_kbd import (
    WORK as WAVE28V_WORK,
    BLUETOOTHD_OWNER_LAUNCH_V_C,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
    BT_LOCAL_MAC,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28x-bt-env-kbd-bb")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28x-bt-env-kbd-bb-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28x-bt-env-kbd-bb.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28x-bt-env-kbd-bb.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28x (BT-Env+Kbd-BB)"

BB_KBD_FIXUP = b"backboardd,4ae84,21008052,01008052"

BT_ENV_INJECT_C = r'''
	/* Wave 28x: Inject BT_CHIP=ACI BT + BT_HCI_TRANSPORT for /usr/sbin/bluetoothd */
	if (imgp->ip_strings &&
	    strcmp(imgp->ip_strings + strlen(EXECUTABLE_KEY), "/usr/sbin/bluetoothd") == 0) {
		static const char *const bt_envs[2] = {
			"BT_CHIP=ACI BT",
			"BT_HCI_TRANSPORT=H4:POSIX:com.apple.uart.sk.bluetooth,8000000",
		};
		for (unsigned bi = 0; bi < 2; bi++) {
			size_t blen = strlen(bt_envs[bi]) + 1;
			if (imgp->ip_strspace >= (int)blen && imgp->ip_argspace >= (int)(blen + ptr_size)) {
				memcpy(imgp->ip_strendp, bt_envs[bi], blen);
				imgp->ip_strendp += blen;
				imgp->ip_strspace -= (int)blen;
				imgp->ip_argspace -= (int)(blen + ptr_size);
				imgp->ip_envc++;
			}
		}
		printf("ELDEN_BT_ENV injected BT_CHIP+BT_HCI_TRANSPORT envc=%d\n", imgp->ip_envc);
	}
'''


def patch_wave28x_adt(adt_bytes: bytes) -> bytes:
    tree = adt_decode(adt_bytes)
    chosen = _find_child(tree, "chosen")
    assert chosen is not None
    tf = _get_prop(chosen, "text-fixups")
    assert tf is not None
    # Strip trailing NUL(s), append space + backboardd rule + NUL
    has_nul = tf.endswith(b"\x00")
    tf_body = tf.rstrip(b"\x00")
    assert BB_KBD_FIXUP not in tf_body
    new_tf = tf_body + b" " + BB_KBD_FIXUP + (b"\x00" if has_nul else b"")
    rule_count = len(new_tf.rstrip(b"\x00").split())
    assert rule_count <= 64, f"Too many text-fixups rules: {rule_count} > 64"
    _set_prop(chosen, "text-fixups", new_tf)
    out = adt_encode(tree)
    # Read-back verify
    t2 = adt_decode(out)
    assert BB_KBD_FIXUP in _get_prop(_find_child(t2, "chosen"), "text-fixups")
    assert _get_prop(_find_child(_find_child(t2, "arm-io"), "bluetooth"), "local-mac-address") == BT_LOCAL_MAC
    return out, rule_count


def main():
    print("=================================================================")
    print(" Wave 28x: BT_CHIP+BT_HCI_TRANSPORT Env + backboardd Kbd Fixup")
    print("=================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w28v_lcmd = json.loads((WAVE28V_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28v_lcmd.index("-filelist")
    w28v_filelist_lines = Path(w28v_lcmd[fl_idx + 1]).read_text().splitlines()

    # 1. Patch kern_exec.c (+BT_CHIP+BT_HCI_TRANSPORT), EldenWatchdogPolicy.inc (12 disabled), EldenIconCpuCommon.inc (cs=0x300)
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_text, rendered_policy, log_marker = build_wave28t_watchdog_policy(
        wd_src.read_text(encoding="utf-8"), W28S_BUILTIN_BOOT_ARGS_STR
    )
    wd_bytes, wd_n = guard_mod.patch(wd_text.encode("utf-8"))
    assert wd_n == 1
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_bytes(wd_bytes)

    orig_icon_inc = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu/kernel/EldenIconCpuCommon.inc").read_text(encoding="utf-8")
    anchor = "    if(elden_bt_owner_launch(p,imgp,error,reason))return 1;"
    fn_anchor = "static int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n{"
    assert orig_icon_inc.count(anchor) == 1 and fn_anchor in orig_icon_inc
    patched_icon_inc = orig_icon_inc.replace(
        fn_anchor, BLUETOOTHD_OWNER_LAUNCH_V_C + "\n" + fn_anchor, 1
    ).replace(
        anchor, anchor + "\n    if(elden_bluetoothd_owner_launch(p,imgp,error,reason))return 1;", 1
    )
    icon_out = OUT / "EldenIconCpuCommon.inc"
    icon_out.write_text(patched_icon_inc, encoding="utf-8")

    # Patch kern_exec.c to inject BT_CHIP=ACI BT + BT_HCI_TRANSPORT
    orig_ke_c = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2/kernel/kern_exec.c").read_text(encoding="utf-8")
    env_anchor = "\t/* Note where the envv ends and applev begins. */\n\timgp->ip_endenvv = imgp->ip_strendp;"
    assert orig_ke_c.count(env_anchor) == 1, "ip_endenvv anchor not found in kern_exec.c"
    patched_ke_c = orig_ke_c.replace(env_anchor, BT_ENV_INJECT_C + "\n" + env_anchor, 1)
    ke_c_out = OUT / "kern_exec.c"
    ke_c_out.write_text(patched_ke_c, encoding="utf-8")

    shutil.copy2(WAVE28V_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28V_WORK / "kernel/kern_exec.overlay.json").read_text())
    swapped_wd = swapped_ic = swapped_ke = 0
    def patch_ke_ov(nodes):
        nonlocal swapped_wd, swapped_ic, swapped_ke
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(wd_out)
                    swapped_wd += 1
                elif bn == "EldenIconCpuCommon.inc":
                    n["external-contents"] = str(icon_out)
                    swapped_ic += 1
                elif bn == "kern_exec.c":
                    n["external-contents"] = str(ke_c_out)
                    swapped_ke += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    assert swapped_wd >= 1 and swapped_ic >= 1 and swapped_ke >= 1
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    ke_env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    ke_env.pop("SDKROOT", None)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_kern_exec_obj = OUT / "kern_exec.o"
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
    run(ke_cmd, "compile-kern-exec-w28x", OUT, cwd=ke_cwd, env=ke_env)
    assert sections(new_kern_exec_obj).get("__DATA/__mod_init_func") == sections(WAVE28V_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28V_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (b"BT_CHIP=ACI BT", b"BT_HCI_TRANSPORT=H4:POSIX:com.apple.uart.sk.bluetooth,8000000", b"ELDEN_BT_ENV injected", b"ELDEN_BTD_OWNER_LAUNCH accepted"):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] Step 1 kern_exec.o rebuilt (BT_CHIP+BT_HCI_TRANSPORT + 12 disabled + BT AMFI cs=0x300, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # 2. Relink native.macho -> kernel.macho (Prelink 30/30) -> entry/kernel.macho
    new_filelist_lines = [
        str(new_kern_exec_obj) if l.endswith("/kern_exec.o") else l
        for l in w28v_filelist_lines
    ]
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w28v_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28x", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28V_WORK / "kernel/native.macho")
    w28x_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 2 native.macho linked & verified (0 new mod_init): {w28x_native_sha}")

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
    run(pre, "prelink-w28x", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w28x", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # 3. Reuse Wave 28w ADT (already has BT local-mac-address) + append backboardd kbd fixup!
    w28w_img = WAVE28W_OUT_WIN / WAVE28W_IMG_NAME
    w28w_raw = w28w_img.read_bytes()
    w28w_ksz = struct.unpack_from("<I", w28w_raw, 8)[0]
    w28w_decomp = gzip.decompress(w28w_raw[4096:4096 + w28w_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28w_fat = Fat(w28w_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    old_adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_bytes, rule_count = patch_wave28x_adt(old_adt_bytes)
    verify_wave28j_adt(adt_bytes, old_adt_bytes, "wave28x BT+BB ADT")
    print(f"[OK] Patched ADT text-fixups (+backboardd,4ae84 -> mov w1,#0; total rules={rule_count}/64)")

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
        "wave": "wave28x-bt-env-kbd-bb",
        "title": TITLE,
        "session": session,
        "image_path_win": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "kern_exec_sha256": new_ke_sha,
        "native_macho_sha256": w28x_native_sha,
        "kernel_macho_sha256": ek_sha,
        "text_fixups_count": rule_count,
        "disabled_services_count": len(W28T_DISABLED_SERVICES),
        "disabled_services": W28T_DISABLED_SERVICES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 28x image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
