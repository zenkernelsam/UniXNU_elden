#!/usr/bin/env python3
"""Wave 29b: Complete Settings->Battery unblock (BatteryUsageUI init 0x28608 PowerUISmartChargeClient
+ queryForBatteryBreakdown 0x24ca4 + 60s sem_wait 0xad30) + Expanded UIKitCore Soft Keyboard
minimization/suppression gate fixes + Wave 28y 2/2 live Bluetooth (CS_TEXT_FIXUP_MAX=96).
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
REPO = WORKTREE
BASE_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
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
    WORK as WAVE28J_WORK,
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29b-batt-uikit-kbd")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29b-batt-uikit-kbd-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29b-batt-uikit-kbd.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29b-batt-uikit-kbd.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29b (Batt+UIKitKbd+BT)"

W29B_RULES = [
    # GraphicsServices: _GSEventIsHardwareKeyboardAttached -> 0
    "dyld_shared_cache_arm64.21,6b145cc,ffc300d1f44f01a9,00008052c0035fd6",
    # UIKitCore: all hardware-keyboard / minimization / suppression gates -> 0 or noop ret
    "dyld_shared_cache_arm64.03,339bf18,08b431f0083184b9,00008052c0035fd6",  # -[UIKeyboard isMinimized] -> 0
    "dyld_shared_cache_arm64.03,339b7b0,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl isMinimized] -> 0
    "dyld_shared_cache_arm64.03,339c0ac,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl isInHardwareKeyboardMode] -> 0
    "dyld_shared_cache_arm64.03,36ca690,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldMinimizeForHardwareKeyboard] -> 0
    "dyld_shared_cache_arm64.03,3598e68,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldSuppressSoftwareKeyboard] -> 0
    "dyld_shared_cache_arm64.03,3598c94,f85fbca9f65701a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldSuppressSoftwareKeyboardForResponder:ignoringPolicyDelegate:] -> 0
    "dyld_shared_cache_arm64.03,3598c44,f657bda9f44f01a9,00008052c0035fd6",  # -[UIKeyboardImpl _shouldSuppressSoftwareKeyboardIgnoringPolicyDelegate:] -> 0
    "dyld_shared_cache_arm64.03,359a2b8,28a43190081185b9,00008052c0035fd6",  # -[UIKeyboardImpl hardwareKeyboardAttached] -> 0
    "dyld_shared_cache_arm64.03,3e84adc,a8e3349008fd87b9,00008052c0035fd6",  # -[UIKeyboardImpl isAttachedHardwareKeyboard] -> 0
    "dyld_shared_cache_arm64.03,3489800,fd7bbfa9fd030091,00008052c0035fd6",  # -[UIKeyboardImpl automaticMinimizationEnabled] -> 0
    "dyld_shared_cache_arm64.03,3b88cc8,f44fbea9,c0035fd6",                  # -[UIKeyboardSceneDelegate minimize] -> ret
    "dyld_shared_cache_arm64.03,3b88d18,ffc301d1,c0035fd6",                  # -[UIKeyboardSceneDelegate minimizeWithAnimationStyle:force:] -> ret
    "dyld_shared_cache_arm64.03,3e3ebf4,ff0301d1,c0035fd6",                  # -[UIKeyboard setMinimized:] -> ret
    "dyld_shared_cache_arm64.03,374c538,ffc300d1,c0035fd6",                  # -[UIKeyboard syncMinimizedStateToHardwareKeyboardAttachedState] -> ret
    "dyld_shared_cache_arm64.03,36cae2c,fa67bba9,c0035fd6",                  # -[UIKeyboardImpl setInHardwareKeyboardMode:forceRebuild:shouldMoveKeyboard:] -> ret
    # BatteryUsageUI: unblock Settings -> Battery (skip PowerUISmartChargeClient XPC + PerfPowerServices breakdown)
    "BatteryUsageUI,28608,064e0194,000080d2",  # init: bl initWithClientName: -> mov x0, #0 (chargingClient = nil)
    "BatteryUsageUI,24ca4,ff4304d1,c0035fd6",  # queryForBatteryBreakdown -> ret
    "BatteryUsageUI,ad30,17b90194,20008052",   # 60s dispatch_semaphore_wait -> mov w0, #1
]


def render_builtin_rules_c() -> str:
    lines = ["\t/* Wave 29b: built-in UIKitCore SoftKbd + BatteryUsageUI unblock fixups */",
             "\tstatic const char *const w29b_rules[] = {"]
    for r in W29B_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29b_rules) / sizeof(w29b_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29b_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    print("=================================================================")
    print(" Wave 29b: Settings Battery Unblock + UIKitKbd Full + BT 2/2")
    print("=================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w28y_lcmd = json.loads((WAVE28Y_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28y_lcmd.index("-filelist")
    w28y_filelist_lines = Path(w28y_lcmd[fl_idx + 1]).read_text().splitlines()

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    orig_ubc_c = (WAVE28J_WORK / "kernel/ubc_subr.c").read_text(encoding="utf-8")
    assert orig_ubc_c.count("#define CS_TEXT_FIXUP_MAX 40") == 1
    parsed_anchor = "\tcs_text_fixup_parsed = cs_text_fixup_count;"
    assert orig_ubc_c.count(parsed_anchor) == 1
    log_anchor = "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 16) {"
    assert orig_ubc_c.count(log_anchor) == 1
    patched_ubc_c = (
        orig_ubc_c
        .replace("#define CS_TEXT_FIXUP_MAX 40", "#define CS_TEXT_FIXUP_MAX 96", 1)
        .replace(parsed_anchor, render_builtin_rules_c() + parsed_anchor, 1)
        .replace(log_anchor, "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 96) {", 1)
    )
    ubc_c_out = OUT / "ubc_subr.c"
    ubc_c_out.write_text(patched_ubc_c, encoding="utf-8")

    ubc_ov = json.loads((WAVE28J_WORK / "kernel/ubc_subr.overlay.json").read_text())
    ubc_swapped = 0
    for item in ubc_ov["roots"]:
        if item["name"].endswith("/ubc_subr.c"):
            item["external-contents"] = str(ubc_c_out)
            ubc_swapped += 1
    assert ubc_swapped >= 1
    ubc_ov_path = OUT / "ubc_subr.overlay.json"
    ubc_ov_path.write_text(json.dumps(ubc_ov, indent=2) + "\n")

    ubc_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["ubc_subr"]
    ucmd = list(ubc_row["command"])
    new_ubc_obj = OUT / "ubc_subr.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ubc_ov_path)
    ucmd[ucmd.index("-o") + 1] = str(new_ubc_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ucmd[ins_u:]
    run(ucmd, "compile-ubc-subr-w29b", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    for r in W29B_RULES:
        assert r.encode("ascii") in ubc_raw
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1 ubc_subr.o rebuilt ({len(W29B_RULES)} rules + CS_TEXT_FIXUP_MAX=96, 0 FP/SIMD): {new_ubc_sha[:16]}...")

    swapped_u = 0
    new_filelist_lines = []
    for l in w28y_filelist_lines:
        if l.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
            swapped_u += 1
        else:
            new_filelist_lines.append(l)
    assert swapped_u == 1
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w28y_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29b", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    w29b_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 2 native.macho linked & verified (0 new mod_init): {w29b_native_sha}")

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
    run(pre, "prelink-w29b", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29b", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    w28w_img = WAVE28W_OUT_WIN / WAVE28W_IMG_NAME
    w28w_raw = w28w_img.read_bytes()
    w28w_ksz = struct.unpack_from("<I", w28w_raw, 8)[0]
    w28w_decomp = gzip.decompress(w28w_raw[4096:4096 + w28w_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28w_fat = Fat(w28w_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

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
        "wave": "wave29b-batt-uikit-kbd",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "native_macho_sha256": w29b_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29b_rules": W29B_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29b image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
