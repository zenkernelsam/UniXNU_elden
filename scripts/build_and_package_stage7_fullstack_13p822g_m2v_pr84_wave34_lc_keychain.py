#!/usr/bin/env python3
"""Wave 34 Build: Launch Constraints (default-off no-lc=1) + No-SEP Keychain Protection Class Fallback.

Baseline: Wave 33 (HEAD 0749818).
Explicitly skips native-4k-signature-hash-cache.patch (already in baseline + upgraded to cshash-native4k-parallel in Wave 30s2).
NEVER overwrites Wave 33 / Wave 32 / Wave 30s2 outputs; writes to dedicated wave34 directories.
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
WAVE33_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening")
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
from icon_cpu_trust import cdhash as macho_cdhash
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
    append_cdhashes,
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
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    align_adt_j120ap_product_id,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    ROT_BUNDLE_DIR,
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    replace_once,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave34-lc-keychain")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave34-lc-keychain-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave34-lc-keychain.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave34-lc-keychain.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave34 (LC+NoProtectClass)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def patch_mac_process_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8").replace("\r\n", "\n")
    text = replace_once(
        text,
        "#include <kern/task.h>\n#include <kern/zalloc.h>\n",
        "#include <kern/task.h>\n#include <kern/zalloc.h>\n#include <pexpert/pexpert.h>\n",
        "mac_process.c include pexpert.h",
    )
    text = replace_once(
        text,
        "int\nmac_proc_check_launch_constraints(proc_t curp, struct image_params *imgp, os_reason_t *reasonp)\n{\n",
        "int\nmac_proc_check_launch_constraints(proc_t curp, struct image_params *imgp, os_reason_t *reasonp)\n"
        "{\n"
        "\t/* Default-off boot-arg: no-lc=1 skips launch constraints for owner/cryptex binaries. */\n"
        "\tuint32_t skip = 0;\n"
        "\tif (PE_parse_boot_argn(\"no-lc\", &skip, sizeof(skip)) && skip != 0) {\n"
        "\t\treturn 0;\n"
        "\t}\n",
        "mac_process.c no-lc boot-arg",
    )
    return text.encode("utf-8")


def patch_kern_descrip_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8").replace("\r\n", "\n")
    text = replace_once(
        text,
        "\tvnode_put(vp);\n\noutdrop:\n\treturn sys_fcntl_outdrop(p, fd, fp, vp, error);\n}\n\nint\nsys_fcntl_nocancel",
        "\tvnode_put(vp);\n\noutdrop:\n\treturn sys_fcntl_outdrop(p, fd, fp, vp, error);\n}\n\n"
        "/* Board diagnostics: log at most once when fcntl ends in EPERM to prevent msgbuf/serial flood. */\n"
        "static void\n"
        "board_fcntl_note(proc_t p, int cmd, int error)\n"
        "{\n"
        "\tstatic int noted = 0;\n"
        "\tif (error == EPERM && __atomic_exchange_n(&noted, 1, __ATOMIC_RELAXED) == 0) {\n"
        "\t\tprintf(\"ELDEN fcntl EPERM cmd=%d pid=%d %s\\n\", cmd, proc_pid(p), p->p_comm);\n"
        "\t}\n"
        "}\n\nint\nsys_fcntl_nocancel",
        "kern_descrip.c board_fcntl_note",
    )
    text = replace_once(
        text,
        "\t\tif (vnode_authorize(vp, NULLVP, (KAUTH_VNODE_ACCESS | KAUTH_VNODE_WRITE_DATA), ctx) != 0) {\n"
        "\t\t\tvnode_put(vp);\n"
        "\t\t\terror = EBADF;\n"
        "\t\t\tgoto outdrop;\n"
        "\t\t}\n\n"
        "\t\tstruct vnode_attr va;\n\n"
        "\t\tVATTR_INIT(&va);\n"
        "\t\tVATTR_SET(&va, va_dataprotect_class, tmp);\n\n"
        "\t\terror = VNOP_SETATTR(vp, &va, ctx);\n\n"
        "\t\tvnode_put(vp);",
        "\t\tif (vnode_authorize(vp, NULLVP, (KAUTH_VNODE_ACCESS | KAUTH_VNODE_WRITE_DATA), ctx) != 0) {\n"
        "\t\t\tvnode_put(vp);\n"
        "\t\t\terror = EBADF;\n"
        "\t\t\tgoto outdrop;\n"
        "\t\t}\n\n"
        "\t\t/* No SEP / no MNT_CPROTECT: report success so FrontBoard snapshots & keychain files succeed. */\n"
        "\t\tif (!(vfs_flags(vnode_mount(vp)) & MNT_CPROTECT)) {\n"
        "\t\t\tvnode_put(vp);\n"
        "\t\t\terror = 0;\n"
        "\t\t\tbreak;\n"
        "\t\t}\n\n"
        "\t\tstruct vnode_attr va;\n\n"
        "\t\tVATTR_INIT(&va);\n"
        "\t\tVATTR_SET(&va, va_dataprotect_class, tmp);\n\n"
        "\t\terror = VNOP_SETATTR(vp, &va, ctx);\n"
        "\t\tif (error == EPERM) {\n"
        "\t\t\terror = 0;\n"
        "\t\t}\n\n"
        "\t\tvnode_put(vp);",
        "kern_descrip.c F_SETPROTECTIONCLASS MNT_CPROTECT+EPERM fallback",
    )
    text = replace_once(
        text,
        "\noutdrop:\n\treturn sys_fcntl_outdrop(p, fd, fp, vp, error);\n\nout:\n\treturn sys_fcntl_out(p, fd, fp, error);\n}",
        "\noutdrop:\n\tboard_fcntl_note(p, cmd, error);\n\treturn sys_fcntl_outdrop(p, fd, fp, vp, error);\n\nout:\n\tboard_fcntl_note(p, cmd, error);\n\treturn sys_fcntl_out(p, fd, fp, error);\n}",
        "kern_descrip.c board_fcntl_note calls",
    )
    return text.encode("utf-8")


def main() -> None:
    assert WAVE33_WORK.is_dir(), f"Missing Wave 33 baseline work dir: {WAVE33_WORK}"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    XNU_DIR = WORK / "xnu_wave34"
    XNU_SRC = XNU_DIR / "source"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    XNU_SRC.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: AG-26 full drivers/ guardrails scan (0 findings required)
    # ------------------------------------------------------------------
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w33_lcmd = json.loads((WAVE33_WORK / "kernel/link-command.json").read_text())
    w33_audit = json.loads((
        EDL_WORK
        / "stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening-20261207"
        / "audit-stage7-fullstack-13p822g-m2v-pr84-wave33-wifi-bt-hardening.json"
    ).read_text())

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # ------------------------------------------------------------------
    # Step 1: Isolated XNU VFS Overlay + Rebuild mac_process.o + kern_descrip.o
    # ------------------------------------------------------------------
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    cmd580 = xres["580"]["command"]
    base_ov = json.loads(Path(cmd580[cmd580.index("-ivfsoverlay") + 1]).read_text())

    derived: dict[str, str] = {}
    xnu_patch_hashes: dict[str, dict] = {}

    def stage_overlay_file(name: str, suffix: str, transform) -> Path:
        paths = sorted({x["external-contents"] for x in base_ov["roots"] if x["name"].endswith(suffix)})
        assert len(paths) >= 1, f"No overlay entry for {name} ({suffix})"
        first_orig = Path(paths[0])
        patched = transform(first_orig.read_bytes())
        dst = XNU_SRC / name
        dst.write_bytes(patched)
        for p in paths:
            assert Path(p).read_bytes() == first_orig.read_bytes(), f"Divergent duplicate for {name}: {p}"
            derived[p] = str(dst)
        xnu_patch_hashes[name] = {
            "orig_sha256": sha_file(first_orig),
            "patched_sha256": sha_bytes(patched),
            "overlay_entries": len(paths),
        }
        return dst

    stage_overlay_file("mac_process.c", "/security/mac_process.c", patch_mac_process_c)
    stage_overlay_file("kern_descrip.c", "/bsd/kern/kern_descrip.c", patch_kern_descrip_c)

    new_xnu_ov = json.loads(json.dumps(base_ov))
    for entry in new_xnu_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
    new_xnu_ov["fallthrough"] = True
    xnu_ov_path = XNU_DIR / "wave34-xnu-overlay.json"
    xnu_ov_path.write_text(json.dumps(new_xnu_ov, indent=2) + "\n")

    cc1_targets = [
        ("987", "mac_process.o", "987-attempt1.o"),
        ("580", "kern_descrip.o", "580-attempt1.o"),
    ]
    rebuilt_by_bname: dict[str, Path] = {}
    rebuilt_xnu_shas: dict[str, str] = {}
    for idx, out_name, fl_bname in cc1_targets:
        out_obj = XNU_DIR / out_name
        old_obj = BASE_XNU / "build/objects" / fl_bname
        cmd = list(xres[idx]["command"])
        cmd[cmd.index("-ivfsoverlay") + 1] = str(xnu_ov_path)
        cmd[cmd.index("-o") + 1] = str(out_obj)
        ins_m = cmd.index("-cc1") + 1
        cmd = cmd[:ins_m] + list(MACRO_PREFIX_FLAGS) + cmd[ins_m:]
        ins_o = cmd.index("-o")
        cmd = cmd[:ins_o] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + cmd[ins_o:]
        for flag in ("-dependency-file", "-serialize-diagnostic-file"):
            if flag in cmd:
                cmd[cmd.index(flag) + 1] = str(XNU_DIR / f"{out_name}{flag}.out")
        job_dir = xcap["jobs"][int(idx)]["directory"]
        cwd = BASE_XNU / "build/project/records" / job_dir.split("/research/", 1)[1] if "/research/" in job_dir else XNU_DIR
        run(cmd, f"xnu-{out_name}", XNU_DIR, cwd=cwd, env=env)
        assert_zero_fp_simd_obj(out_obj, out_name)
        check_zero_fp_simd_diff(old_obj, out_obj, out_name)
        rebuilt_by_bname[fl_bname] = out_obj
        rebuilt_xnu_shas[out_name] = sha_file(out_obj)

    assert b"no-lc" in (XNU_DIR / "mac_process.o").read_bytes()
    assert b"ELDEN fcntl EPERM" in (XNU_DIR / "kern_descrip.o").read_bytes()
    print(f"[OK] Step 1: 2 XNU .o rebuilt cleanly (0 FP/SIMD): {list(rebuilt_xnu_shas.keys())}")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> Trustcache -> AVB
    # ------------------------------------------------------------------
    fl_idx = w33_lcmd.index("-filelist")
    w33_fl_lines = Path(w33_lcmd[fl_idx + 1]).read_text().splitlines()
    replaced_count = 0
    new_fl_lines = []
    for line in w33_fl_lines:
        bname = Path(line).name
        if bname in rebuilt_by_bname:
            new_fl_lines.append(str(rebuilt_by_bname[bname]))
            replaced_count += 1
        else:
            new_fl_lines.append(line)
    assert replaced_count == len(rebuilt_by_bname), f"Expected {len(rebuilt_by_bname)} replacements, got {replaced_count}"
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = list(w33_lcmd)
    lcmd[fl_idx + 1] = str(new_fl_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w34", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE33_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    touch_dma_syms = [
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
    ]
    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in touch_dma_syms:
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym} in native.macho!"

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text())["prelink"]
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
    run(pre, "prelink-w34", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w34", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    w28w_img = WAVE28W_OUT_WIN / WAVE28W_IMG_NAME
    w28w_raw = w28w_img.read_bytes()
    w28w_ksz = struct.unpack_from("<I", w28w_raw, 8)[0]
    w28w_decomp = gzip.decompress(w28w_raw[4096:4096 + w28w_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28w_fat = Fat(w28w_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    orig_adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    adt_bytes = align_adt_j120ap_product_id(orig_adt_bytes)
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w33_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w33_audit['adt_sha256']}"

    bluetool_bytes = BLUETOOL_PATH.read_bytes()
    bluetool_sha = sha_bytes(bluetool_bytes)
    bluetool_cdhash = macho_cdhash(bluetool_bytes).hex()
    if bytes.fromhex(bluetool_cdhash) not in trust_bytes:
        trust_bytes = append_cdhashes(trust_bytes, [bluetool_cdhash])
    assert bytes.fromhex(bluetool_cdhash) in trust_bytes

    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    if (ROT_BUNDLE_DIR / "trust.json").is_file():
        rot_trust = json.loads((ROT_BUNDLE_DIR / "trust.json").read_text(encoding="utf-8"))
        rot_cdhash = rot_trust["cdhash"]
        if bytes.fromhex(rot_cdhash) not in trust_bytes:
            trust_bytes = append_cdhashes(trust_bytes, [rot_cdhash])
        assert bytes.fromhex(rot_cdhash) in trust_bytes
        gpuaddon_bytes = replace_bundle_in_ngpuadd2(gpuaddon_bytes, ROT_BUNDLE_DIR)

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
    trim_w34 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w34]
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
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ])
    for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1"):
        assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
    assert "no-lc" not in new_args.split(), "no-lc must stay default-off in Wave 34 boot-args!"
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
        "wave": "wave34-lc-keychain",
        "baseline_wave": "wave33-wifi-bt-hardening (0749818)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w33": adt_sha == w33_audit["adt_sha256"],
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w33": len(ek_bytes) - int(w33_audit["kernel_macho_bytes"]),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_xnu_objects": rebuilt_xnu_shas,
        "xnu_patch_hashes": xnu_patch_hashes,
        "bluetool": {
            "path": str(BLUETOOL_PATH),
            "bytes": len(bluetool_bytes),
            "sha256": bluetool_sha,
            "cdhash": bluetool_cdhash,
            "in_trustcache": True,
        },
        "touch_dma_symbols": touch_dma_syms,
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "merged_patches": [
            "zzyc-owner-skip-launch-constraints.patch (security/mac_process.c, default-off no-lc=1)",
            "zzyi-board-noprotect-class.patch (bsd/kern/kern_descrip.c, CRLF->LF + single-shot ELDEN fcntl EPERM log)",
        ],
        "skipped_patches": [
            "native-4k-signature-hash-cache.patch (already in baseline + upgraded to cshash-native4k-parallel in Wave 30s2)",
        ],
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 34 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w33={len(ek_bytes)-int(w33_audit['kernel_macho_bytes']):+d}B) "
        f"boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B"
    )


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
