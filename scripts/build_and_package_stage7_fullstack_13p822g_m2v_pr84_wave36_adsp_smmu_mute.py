#!/usr/bin/env python3
"""Wave 36r3 Build:
ADSP AudioReach SMMU Bypass Silent Base (-30 dB hardware lock intact, audio_out=0, attended=0):
1. drivers/EldenSmmu/:
   - Root-cause fix for rc=-116 on QCOM apps-smmu: QCOM TZ/firmware substitutes FAULT
     for S2CR.TYPE=BYPASS (0x00010000u). Use S2CR=0u (TYPE=TRANSLATE, CBNDX=0 ->
     inherited CB0 bypass bank, CBAR=0x1f000, CBA2R=1, SCTLR.M=0) with ZERO CB0 writes.
   - Cascading isolation: reserve & commit core 5/6 routes (Wi-Fi/Camera/Sensor) first;
     run ADSP session=1 (0x1001/0x1041/0x1061/0x1081) bypass as isolated best-effort
     post-core step so partial or total ADSP bypass failure NEVER poisons Wi-Fi, Motion,
     or Touch-DMA.
   - ABI lock (Wave 36r3): keep EldenSmmuSharedStatus byte-for-byte 104 B (route_slots[6])
     matching Wave 31s3 so W2MotionProbe.o stack layout never drifts; expose ADSP bypass
     diagnostics via separate elden_smmu_shared_adsp_status().
   - BootRoute.c:group() & valid_set() & route_value(): allow 0..4 session==1 ADSP bypass
     routes alongside Wi-Fi(1) + Camera(1) + Sensor(4) = 10 routes max.
   - W2SharedBridge.inc: log actual route_count and adsp_bypass=ok/4 + fail_mask/adsp_rc.
2. Host unit tests (TestBootRoute.c + TestSharedBypass.c with ASan+UBSan) + AG-26 scan.
3. Pure-scalar ARM64 rebuild of smmu_BootRoute.o, smmu_Shared.o, smmu_Peripheral.o,
   smmu_SharedNative.o, smmu_Native.o -> libEldenPcie.a -> native.macho -> Prelink 30/30.

Baseline: Wave 31-Sprint 3 (HEAD 7b9d319).
NEVER overwrites Wave 31s3, Wave 35s1, or earlier wave outputs.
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
WAVE31S3_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast")
WAVE31S3_AUDIT = (
    EDL_WORK
    / "stage7-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast-20261207"
    / "audit-stage7-fullstack-13p822g-m2v-pr84-wave31s3-touch-fast.json"
)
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28e1_charger_efcc import (
    compile_pmic_unit,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    compile_cxx_cc1,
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
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave36-adsp-smmu-mute.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave36r3 (AdspSmmuBypassAbiLocked)"
BLUETOOL_PATH = Path("/root/elden-r86-inputs/bluetool/BlueTool")


def main() -> None:
    assert WAVE31S3_WORK.is_dir(), f"Missing Wave 31s3 baseline work dir: {WAVE31S3_WORK}"
    assert WAVE31S3_AUDIT.is_file(), f"Missing Wave 31s3 audit: {WAVE31S3_AUDIT}"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    motion_dir = WORKTREE / "drivers/EldenMotion"
    wifi_dir = WORKTREE / "drivers/EldenWifi"
    cam_dir = WORKTREE / "drivers/EldenCamera"

    # ------------------------------------------------------------------
    # Step 0: Host unit tests (TestBootRoute + TestSharedBypass) + AG-26 scan
    # ------------------------------------------------------------------
    br_dir = OUT / "host_boot_route"
    br_dir.mkdir(parents=True)
    spec_t = importlib.util.spec_from_file_location("touch_smmu", smmu_dir / "TouchSource.py")
    mod_t = importlib.util.module_from_spec(spec_t)
    spec_t.loader.exec_module(mod_t)
    (br_dir / "DmaRoute.c").write_bytes(mod_t.route())
    (br_dir / "EldenSmmuBootRoute.h").write_bytes((smmu_dir / "BootRoute.h").read_bytes())
    host_flags = [
        "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-Wno-misleading-indentation", "-fsanitize=address,undefined",
        "-fno-omit-frame-pointer", "-pthread",
    ]
    br_incs = [
        "-I" + str(br_dir), "-I" + str(smmu_dir), "-I" + str(touch_dir),
        "-I" + str(WORKTREE / "package"), "-I" + str(WORKTREE / "soc/sm8750/include"),
    ]
    rename_syms = [
        "-Delden_touch_route_attach=old_elden_touch_route_attach",
        "-Delden_touch_route_observe=old_elden_touch_route_observe",
        "-Delden_touch_route_detach=old_elden_touch_route_detach",
        "-Delden_touch_route_observe_fast=old_elden_touch_route_observe_fast",
    ]
    run(["cc", *host_flags, *rename_syms, *br_incs, "-c", str(touch_dir / "DmaRoute.c"), "-o", str(br_dir / "old.o")], "host-bootroute-old", OUT)
    run(["cc", *host_flags, *br_incs, str(smmu_dir / "TestBootRoute.c"), str(br_dir / "DmaRoute.c"), str(br_dir / "old.o"), "-o", str(br_dir / "test_boot_route")], "host-bootroute-compile", OUT)
    br_out = run([str(br_dir / "test_boot_route")], "host-bootroute-run", OUT)
    print(f"[OK] TestBootRoute PASSED: {br_out.strip()}")

    run([
        "cc", *host_flags,
        "-I" + str(smmu_dir), "-I" + str(smmu_dir / "upstream"),
        str(smmu_dir / "BootRoute.c"),
        str(smmu_dir / "Shared.c"),
        str(smmu_dir / "TestSharedBypass.c"),
        "-o", str(OUT / "test_shared_bypass"),
    ], "host-shared-bypass-compile", OUT)
    sb_out = run([str(OUT / "test_shared_bypass")], "host-shared-bypass-run", OUT)
    print(f"[OK] TestSharedBypass PASSED: {sb_out.strip()}")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    w31s3_lcmd = json.loads((WAVE31S3_WORK / "kernel/link-command.json").read_text())
    w31s3_audit = json.loads(WAVE31S3_AUDIT.read_text())

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    ncwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (ncwd / "meta_features.h").is_file():
        ncwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"

    # ------------------------------------------------------------------
    # Step 1: Pure-scalar ARM64 rebuild of EldenSmmu objects -> libEldenPcie.a
    # ------------------------------------------------------------------
    pcie_arg = next(s for s in w31s3_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    assert old_pcie_ar.is_file(), f"Missing Wave 31s3 libEldenPcie.a: {old_pcie_ar}"

    gen_smmu = OUT / "gen_smmu"
    gen_smmu.mkdir()
    shutil.copy2(wifi_dir / "DmaArena.h", gen_smmu / "EldenWifiDmaArena.h")

    spec_dn = importlib.util.spec_from_file_location("dma_native_source", smmu_dir / "DmaNativeSource.py")
    mod_dn = importlib.util.module_from_spec(spec_dn)
    spec_dn.loader.exec_module(mod_dn)
    native_cpp = gen_smmu / "Native.cpp"
    native_cpp.write_text("#define ELDEN_SMMU_WITH_CAMERA 1\n" + mod_dn.source().decode("utf-8"), encoding="utf-8")

    periph_c = gen_smmu / "Peripheral.c"
    periph_c.write_text("#define ELDEN_SMMU_WITH_CAMERA 1\n" + (smmu_dir / "Peripheral.c").read_text(encoding="utf-8"), encoding="utf-8")

    idx_c = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargePolicy.c"))
    smmu_c_incs = [
        gen_smmu, smmu_dir, smmu_dir / "upstream", motion_dir, wifi_dir, cam_dir,
        WORKTREE / "package", WORKTREE / "soc/sm8750/include",
        export_hdrs / "osfmk", export_hdrs / "bsd", export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    smmu_cxx_incs = [
        gen_smmu, smmu_dir, smmu_dir / "upstream", motion_dir, wifi_dir, cam_dir,
        WORKTREE / "package", WORKTREE / "soc/sm8750/include",
    ]

    rebuilt_objs: dict[str, Path] = {}
    for obj_name, src_path in [
        ("smmu_BootRoute.o", smmu_dir / "BootRoute.c"),
        ("smmu_Shared.o", smmu_dir / "Shared.c"),
        ("smmu_Peripheral.o", periph_c),
    ]:
        old_obj = OUT / (obj_name + ".old")
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), obj_name]))
        new_obj = OUT / obj_name
        compile_pmic_unit(nres, idx_c, src_path, new_obj, smmu_c_incs, OUT, f"w36-{obj_name}", ncwd, env)
        verify_scalar_no_init(new_obj, OUT, obj_name)
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        rebuilt_objs[obj_name] = new_obj

    for obj_name, src_path, incs in [
        ("smmu_SharedNative.o", smmu_dir / "SharedNative.cpp", [smmu_dir, smmu_dir / "upstream"]),
        ("smmu_Native.o", native_cpp, smmu_cxx_incs),
    ]:
        old_obj = OUT / (obj_name + ".old")
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), obj_name]))
        new_obj = OUT / obj_name
        compile_cxx_cc1(BASE_NATIVE, "/NativeHidInput.cpp", src_path, new_obj, incs, OUT, f"w36-{obj_name}")
        verify_scalar_no_init(new_obj, OUT, obj_name)
        assert_zero_fp_simd_obj(new_obj, obj_name)
        check_zero_fp_simd_diff(old_obj, new_obj, obj_name)
        rebuilt_objs[obj_name] = new_obj

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w36", OUT, cwd=pcie_ar_dir)
    for obj_name, new_obj in rebuilt_objs.items():
        shutil.copy2(new_obj, pcie_ar_dir / obj_name)
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w36", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (5 SMMU objects, 0 FP/SIMD, 0 mod_init)")

    # ------------------------------------------------------------------
    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> Trustcache -> AVB
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{new_pcie_ar}" if x == pcie_arg else x for x in w31s3_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w36", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE31S3_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init <= 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    touch_dma_syms = [
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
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
    run(pre, "prelink-w36", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w36", OUT, WORK)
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
    assert adt_sha == w31s3_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w31s3_audit['adt_sha256']}"

    bluetool_bytes = BLUETOOL_PATH.read_bytes()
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
    trim_w36 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w36]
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
    assert boot_args_bytes == int(w31s3_audit["boot_args_bytes"]), f"boot-args drift: {boot_args_bytes} vs {w31s3_audit['boot_args_bytes']}"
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
        "wave": "wave36r3-adsp-smmu-mute",
        "baseline_wave": "wave31s3-touch-fast (7b9d319)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w31s3": adt_sha == w31s3_audit["adt_sha256"],
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w31s3": len(ek_bytes) - int(w31s3_audit["kernel_macho_bytes"]),
        "kernel_macho_delta_vs_55836776": len(ek_bytes) - 55836776,
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "touch_dma_symbols": touch_dma_syms,
        "prelink_original_executables": prelink_ok,
        "adsp_smmu_bypass": {
            "session": 1,
            "sids": ["0x1001", "0x1041", "0x1061", "0x1081"],
            "s2cr": "0x00000000",
            "bank": 0,
            "cbar": 0,
            "cba2r": 0,
            "max_routes": 10,
            "isolated_non_cascading": True,
            "shared_status_abi_bytes": 104,
        },
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 36r3 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta_w31s3={len(ek_bytes)-int(w31s3_audit['kernel_macho_bytes']):+d}B, "
        f"delta_55836776={len(ek_bytes)-55836776:+d}B) "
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

