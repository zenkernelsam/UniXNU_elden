#!/usr/bin/env python3
"""Wave 32 Build: ShengUfs PR #12 (Internal) + PR #9 (VerifiedTableCache.h) + ArmSmmu4K Live/Streams.

Baseline: Wave 31-Sprint 2 (HEAD 14021c5).
NEVER overwrites Wave 31s2 / Wave 31s1 / Wave 30s2 outputs; writes to dedicated wave32 directories.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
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
BASE_NATIVE = CLEAN_BT_BASE / "native"
WAVE30S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
WAVE31S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    J120AP_PRODUCT_ID,
    align_adt_j120ap_product_id,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x6_bt_off_fix_kbd343 import (
    W29X6_RULES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x8_wifi_bt_rot import (
    ROT_BUNDLE_DIR,
    replace_bundle_in_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    MACRO_PREFIX_FLAGS,
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave32-ufs-smmu.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave32 (UFS+SMMU4K)"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def replace_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected 1 match, got {cnt}"
    return text.replace(old, new, 1)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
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

    w31s2_lcmd = json.loads((WAVE31S2_WORK / "kernel/link-command.json").read_text())
    w31s2_audit = json.loads((
        EDL_WORK
        / "stage7-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch-20261207"
        / "audit-stage7-fullstack-13p822g-m2v-pr84-wave31s2-boot-turbo-touch.json"
    ).read_text())

    ufs_arg = next(s for s in w31s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libShengUfs.a"))
    pcie_arg = next(s for s in w31s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    disp_arg = next(s for s in w31s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())

    # ------------------------------------------------------------------
    # Step 1: Rebuild ShengUfs.o -> libShengUfs.a
    #         (PR #12 Internal/Virtual Protocol Characteristics + PR #9 VerifiedTableCache.h)
    # ------------------------------------------------------------------
    for sub in ("drivers/EldenUfsWait", "drivers/EldenUfsQueue", "drivers/EldenUfsIdle", "drivers/EldenSmmu"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import NativeSource as ufs_q
    import IdleSource as ufs_ah8
    import EarlySource as ufs_smmu

    w30s2_ufs_src = WAVE30S2_WORK / "kernel/ufs_src"
    sdam_txt = (w30s2_ufs_src / "EldenSdamRecovery.inc").read_text(encoding="utf-8")
    sdam_txt = replace_once(
        sdam_txt,
        "static void eldenSmpReadGic(unsigned id)\n{\n  uint32_t words[8]={};",
        "static void eldenSmpReadGic(unsigned id)\n{\n  unsigned gicRead=0;\n  if(!PE_parse_boot_argn(\"egic-read\",&gicRead,sizeof(gicRead))||gicRead!=1u)return;\n  uint32_t words[8]={};",
        "EldenSdamRecovery.inc egic-read default-off",
    )

    pinned_bytes = ufs_q.pinned_root()
    assert b"elden-pinned-root" in pinned_bytes and b"fast-pass (elden-pinned-root=0" in pinned_bytes
    ufs_src_bytes = ufs_smmu.ufs()
    assert b"VerifiedTableCache.h" in ufs_src_bytes
    assert b"Protocol Characteristics" in (WORKTREE / "drivers/EldenStorageMedium/EldenStorageMedium.h").read_bytes()

    ufs_src_dir = OUT / "ufs_src"
    ufs_src_dir.mkdir()
    ufs_files = {
        "NativeUfs.cpp": ufs_src_bytes,
        "RootCommands.h": ufs_q.commands(),
        "EldenUfsCompletion.inc": ufs_q.completion(),
        "RootQueue.h": ufs_q.root_queue(),
        "RootTransportLayout.h": ufs_q.layout(),
        "EldenQueuePrelude.inc": ufs_q.prelude(),
        "EldenPinnedRootXnu.inc": pinned_bytes,
        "EldenUfsPrdtAlgorithm.h": ufs_q.header(),
        "TransferPoll.h": ufs_ah8.transfer(),
        "EldenUfsIdle.inc": ufs_ah8.normal_runtime(),
        "EldenSdamRecovery.inc": sdam_txt.encode("utf-8"),
        "EldenUsbDebugXnu.inc": (w30s2_ufs_src / "EldenUsbDebugXnu.inc").read_bytes(),
        "EldenPowerStartup.inc": (w30s2_ufs_src / "EldenPowerStartup.inc").read_bytes(),
        "Dwc3.h": (w30s2_ufs_src / "Dwc3.h").read_bytes(),
        "Dwc3.c": (w30s2_ufs_src / "Dwc3.c").read_bytes(),
    }
    for fname, fdata in ufs_files.items():
        if fname not in ("EldenSdamRecovery.inc", "EldenPowerStartup.inc"):
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(sdam_txt.encode("utf-8"))
    (ufs_src_dir / "EldenPowerStartup.inc").write_bytes((w30s2_ufs_src / "EldenPowerStartup.inc").read_bytes())

    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    def patch_ufs_nodes(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ufs_files:
                    n["external-contents"] = str(ufs_src_dir / bn)
            if "contents" in n:
                patch_ufs_nodes(n["contents"])
    patch_ufs_nodes(ufs_ov["roots"])
    ufs_ov["fallthrough"] = True
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))

    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
        *MACRO_PREFIX_FLAGS,
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue/upstream"),
        "-I", str(WORKTREE / "drivers/EldenUfsIdle"),
        "-I", str(WORKTREE / "drivers/EldenUfsWait"),
        "-I", str(WORKTREE / "drivers/EldenSmmu"),
        "-I", str(WORKTREE / "drivers/EldenStorageMedium"),
        "-I", str(STAGE6),
        "-I", str(WORKTREE / "scripts/driver-patches"),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + ufs_cmd[ins_ufs:]
    ufs_cwd = CLEAN_BT_BASE / "units/working/ShengUfs"
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ufs_cmd, "shengufs-compile-w32", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for m in (
        b"Protocol Characteristics",
        b"Physical Interconnect Location",
        b"Internal",
        b"Physical Interconnect",
        b"Virtual",
        b"elden-pinned-root",
        b"fast-pass (elden-pinned-root=0",
        b"egic-read",
        b"ELDEN READ va=",
        b"ewrite",
        b"eusb-ring",
        b"ELDEN ACK FRAME_HD",
    ):
        assert m in ufs_raw, f"Missing marker {m!r} in ShengUfs.o"
    new_ufs_sha = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract-w32", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar-w32", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 1: libShengUfs.a rebuilt (PR #12 Internal + PR #9 VerifiedTableCache, 0 FP/SIMD): {new_ufs_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Compile EldenWifiSmmu4K{Live,Streams}.c -> libEldenPcie.a
    # ------------------------------------------------------------------
    smmu_up = WORKTREE / "drivers/EldenSmmu/upstream"
    smmu_manifest = json.loads((smmu_up / "source.json").read_text(encoding="utf-8"))
    for row in smmu_manifest["files"].values():
        assert sha_file(smmu_up / row["output"]) == row["output_sha256"], f"SMMU manifest mismatch: {row['output']}"

    resource = subprocess.check_output([str(CLANG), "-print-resource-dir"], text=True).strip()
    fs_inc = OUT / "freestanding_inc"
    fs_inc.mkdir()
    (fs_inc / "string.h").write_text(
        "#pragma once\n#include <stddef.h>\n"
        "void *memcpy(void *, const void *, size_t);\n"
        "void *memmove(void *, const void *, size_t);\n"
        "void *memset(void *, int, size_t);\n"
        "int memcmp(const void *, const void *, size_t);\n"
        "size_t strlen(const char *);\n"
        "int strcmp(const char *, const char *);\n"
    )
    cbase = [
        CLANG, "-target", "arm64-apple-ios17.0", "-std=c11", "-O2",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-nostdinc", "-isystem", Path(resource) / "include", "-isystem", fs_inc,
        "-I", smmu_up, "-Wall", "-Wextra", "-Werror", "-c",
    ]
    smmu_live_obj = OUT / "smmu_Smmu4KLive.o"
    smmu_streams_obj = OUT / "smmu_Smmu4KStreams.o"
    run(cbase + [smmu_up / "EldenWifiSmmu4KLive.c", "-o", smmu_live_obj], "smmu-live-compile-w32", OUT)
    run(cbase + [smmu_up / "EldenWifiSmmu4KStreams.c", "-o", smmu_streams_obj], "smmu-streams-compile-w32", OUT)
    for label, obj in [("smmu_Smmu4KLive.o", smmu_live_obj), ("smmu_Smmu4KStreams.o", smmu_streams_obj)]:
        verify_scalar_no_init(obj, OUT, label)
        assert_zero_fp_simd_obj(obj, label)
        assert sections(obj).get("__DATA/__mod_init_func", 0) == 0, f"{label} has __mod_init_func!"

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w32", OUT, cwd=pcie_ar_dir)
    shutil.copy2(smmu_live_obj, pcie_ar_dir / "smmu_Smmu4KLive.o")
    shutil.copy2(smmu_streams_obj, pcie_ar_dir / "smmu_Smmu4KStreams.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w32", OUT, cwd=pcie_ar_dir)
    print(
        f"[OK] Step 2: libEldenPcie.a updated (Smmu4KLive={sha_file(smmu_live_obj)[:12]}, "
        f"Smmu4KStreams={sha_file(smmu_streams_obj)[:12]}, 0 FP/SIMD)"
    )

    # ------------------------------------------------------------------
    # Step 3: Anti-regression check on Touch-DMA symbols in libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    dma_obj = OUT / "EldenNvtDmaRoute.o"
    dma_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtDmaRoute.o"]))
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj)], text=True)
    touch_dma_syms = [
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
    ]
    for sym in touch_dma_syms:
        assert sym in dma_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym}!"

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    lcmd = []
    for s in w31s2_lcmd:
        if s == ufs_arg:
            lcmd.append(f"-Wl,-force_load,{new_ufs_ar}")
        elif s == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w32", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE31S2_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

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
    run(pre, "prelink-w32", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w32", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in touch_dma_syms:
        assert sym in ek_nm, f"ANTI-REGRESSION: missing Touch-DMA symbol {sym} in native.macho!"
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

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
    assert adt_sha == w31s2_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w31s2_audit['adt_sha256']}"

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
    trim_w32 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w32]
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
        "wave": "wave32-ufs-smmu",
        "baseline_wave": "wave31s2-boot-turbo-touch (14021c5)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w31s2": adt_sha == w31s2_audit["adt_sha256"],
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w31s2": len(ek_bytes) - 55804008,
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_objects": {
            "ShengUfs.o": new_ufs_sha,
            "smmu_Smmu4KLive.o": sha_file(smmu_live_obj),
            "smmu_Smmu4KStreams.o": sha_file(smmu_streams_obj),
        },
        "touch_dma_symbols": touch_dma_syms,
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 32 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w31s2={len(ek_bytes)-55804008:+d}B) "
        f"boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B"
    )


if __name__ == "__main__":
    import traceback
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        (WORK / "build_error.log").write_text(tb, encoding="utf-8")
        print(tb, file=sys.stderr, flush=True)
        raise
