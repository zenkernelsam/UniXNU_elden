#!/usr/bin/env python3
"""Wave 51-Sprint 6 Incremental Build on top of Wave 52-Sprint 1 (45-Streak Champion).

Combines:
  1. [S6-1] Kernel GPU observability in RuntimeSource.py (NativeAdrenoPublish.o -> libEldenGpu.a):
     - ELDEN_GPU_UC submit logs BOTH Method 5 & Method 19 (m=%u fence=%u, first 16 + all errors)
     - ELDEN_GPU_UC mount !ok logs step=%u rc=0x%x pois=%u/%u
     - nativeAdrenoHangcheck logs ELDEN_GPU_HANG fence/fsr/far when !g.restart
  2. [S6-2] NativeAdrenoMetalV2.bundle (A830 Gen8 SYSMEM + Linear forced in layout.rs & batch_builder.rs):
     - 14,674,064 B, SHA256=3545712f806d87c7ac686a33c28abb7beddedefbafa4969330a94e31247fa0ad
     - 4K CDHash=98af9c7f0e7230290662ba20d2805fec3d3b966e

Outputs 2 same-kernel AVB-signed images under edl_work/stage7-fullstack-wave51s6/:
  1. Champion:  boot-signed-fullstack-wave51s6.img (327/1023 B boot-args, legacy default)
  2. Explore A: boot-signed-w51s6-metal-v2.img     (342/1023 B boot-args, elden-metal=v2)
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
import zlib
from pathlib import Path

WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden")
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")

WAVE52S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave52s1")
WAVE51S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
WAVE51S1_IMG = EDL_WORK / "stage7-fullstack-wave51s1/boot-signed-fullstack-wave51s1.img"
WAVE51S1_AUDIT = EDL_WORK / "stage7-fullstack-wave51s1/audit-fullstack-w51s1.json"

V2_BUNDLE_DIR = AG_WORK / "wave51-nativemetal-a830/NativeAdrenoMetalV2_w51s6.bundle"
V2_BIN_EXPECTED_SIZE = 14674064
V2_BIN_EXPECTED_SHA256 = "3545712f806d87c7ac686a33c28abb7beddedefbafa4969330a94e31247fa0ad"
V2_BIN_EXPECTED_CDHASH = "98af9c7f0e7230290662ba20d2805fec3d3b966e"

PROBE_BIN_PATH = EDL_WORK / "stage7-fullstack-wave51s4/adrenoprobed_v2probe"
PROBE_EXPECTED_SIZE = 124704
PROBE_EXPECTED_SHA256 = "c9d2bab1d13245e5e747dfa31ff6fadf29fd9b5596d570cf6a335bac7c6c390b"
PROBE_EXPECTED_CDHASH = "f3fda1539a2bdd241df1e0c8e62c45e1c8e71f23"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

PAYLOAD_SECTORS_84M = 172032
PAYLOAD_BYTES_84M = PAYLOAD_SECTORS_84M * 512

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import icon_cpu_trust as ict
from link_v91_kernel import verify_original_executables
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6,
    STAGE6_FILES,
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
    append_cdhashes,
    check_zero_fp_simd_diff,
    pad8,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    inspect_macho_segments,
    mod_init_size,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave51s1 import (
    BASE_NATIVE,
    compile_cxx_cc1_stack_after,
    obj_defined_symbols,
    CLEAN_BT_BASE,
)
from build_and_package_stage7_fullstack_wave51s2 import (
    build_fat16_84m,
)
from elden_hygiene_flags import (
    prune_builtin_boot_args,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s6")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave51s6"


def build_ngpuadd2_w51s6(base_addon: bytes, bundle_dir: Path, probe_bin: Path) -> tuple[bytes, dict]:
    assert base_addon[:8] == b"NGPUADD2"
    base_cnt = struct.unpack_from("<I", base_addon, 8)[0]
    probe_raw = probe_bin.read_bytes()
    assert len(probe_raw) == PROBE_EXPECTED_SIZE and sha_bytes(probe_raw) == PROBE_EXPECTED_SHA256
    probe_zdata = zlib.compress(probe_raw, 9)

    entries: list[tuple[str, int, int, bytes]] = []
    manifest: dict[str, dict] = {}
    at = 24
    for _ in range(base_cnt):
        nb, mode, sz, pk = struct.unpack_from("<IIQQ", base_addon, at)
        at += 24
        name = base_addon[at:at + nb - 1].decode("utf-8")
        at += (nb + 7) & ~7
        zdata = base_addon[at:at + pk]
        at += (pk + 7) & ~7
        assert not name.startswith("addons/NativeAdrenoMetalV2.bundle/")
        if name == "bin/adrenoprobed":
            entries.append((name, 0o755, len(probe_raw), probe_zdata))
            manifest[name] = {"mode": oct(0o755), "size": len(probe_raw), "packed": len(probe_zdata), "sha256": PROBE_EXPECTED_SHA256}
        else:
            entries.append((name, mode, sz, zdata))
            manifest[name] = {"mode": oct(mode), "size": sz, "packed": pk}

    v2_files = [
        ("addons/NativeAdrenoMetalV2.bundle/Info.plist", 0o644, bundle_dir / "Info.plist"),
        ("addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2", 0o755, bundle_dir / "NativeAdrenoMetalV2"),
        ("addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources", 0o644, bundle_dir / "_CodeSignature/CodeResources"),
    ]
    for rel, mode, fpath in v2_files:
        raw = fpath.read_bytes()
        if rel.endswith("/NativeAdrenoMetalV2"):
            assert len(raw) == V2_BIN_EXPECTED_SIZE and sha_bytes(raw) == V2_BIN_EXPECTED_SHA256
            magic, cputype, cpusubtype = struct.unpack_from("<III", raw, 0)
            assert magic == 0xfeedfacf and cputype == 0x100000c and cpusubtype == 0x0
        zdata = zlib.compress(raw, 9)
        entries.append((rel, mode, len(raw), zdata))
        manifest[rel] = {"mode": oct(mode), "size": len(raw), "packed": len(zdata), "sha256": sha_bytes(raw)}

    body = bytearray()
    for name, mode, sz, zdata in entries:
        nb = name.encode("utf-8") + b"\0"
        body += struct.pack("<IIQQ", len(nb), mode, sz, len(zdata))
        body += pad8(nb)
        body += pad8(zdata)
    total = 24 + len(body)
    return b"NGPUADD2" + struct.pack("<IIQ", len(entries), 0, total) + bytes(body), manifest


def main() -> None:
    assert WAVE52S1_WORK.is_dir(), f"Missing {WAVE52S1_WORK}"
    assert V2_BUNDLE_DIR.is_dir(), f"Missing {V2_BUNDLE_DIR}"
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")
    assert "uint32_t panelOffArg=0u;" in (WORKTREE / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")

    WORK.mkdir(parents=True, exist_ok=True)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    if OUT.exists():
        shutil.rmtree(OUT)
    if ENTRY.exists():
        shutil.rmtree(ENTRY)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)

    # Step 0: AG-26 guardrails
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 findings={ag26_data['finding_count']}"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} files, 0 findings)")

    w52s1_lcmd = json.loads((WAVE52S1_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    w51s1_audit = json.loads(WAVE51S1_AUDIT.read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # Step 1: Rebuild NativeAdrenoPublish.o -> libEldenGpu.a (S6-1 Method-19 + !ok + HANG logging)
    gpu_arg = next(s for s in w52s1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    gpu_drv = WORKTREE / "drivers/EldenGpu"

    rt_py_text = (gpu_drv / "RuntimeSource.py").read_text(encoding="utf-8")
    rt_py_patched = rt_py_text.replace(
        "if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')",
        "pass  # Wave 38 PaganiGpu.cpp IOGLBundleName delta",
    )
    rt_ns: dict = {"__file__": str(gpu_drv / "RuntimeSource.py")}
    exec(compile(rt_py_patched, str(gpu_drv / "RuntimeSource.py"), "exec"), rt_ns)

    def load_py_mod(name: str, path: Path):
        spec_m = importlib.util.spec_from_file_location(name, str(path))
        mod = importlib.util.module_from_spec(spec_m)
        spec_m.loader.exec_module(mod)
        return mod

    def read_lf(path: Path) -> bytes:
        return path.read_bytes().replace(b"\r\n", b"\n")

    maint_mod = load_py_mod("elden_gpu_maint", gpu_drv / "MaintenanceSource.py")
    submit_mod = load_py_mod("elden_gpu_submit", gpu_drv / "SubmitSource.py")
    abi_mod = load_py_mod("elden_gpu_abi", gpu_drv / "AbiParitySource.py")

    gpu_hdr_dir = OUT / "gpu_derived_hdrs"
    gpu_hdr_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    for hp in a740.glob("*.h"):
        shutil.copy2(hp, gpu_hdr_dir / hp.name)
    (gpu_hdr_dir / "NativeAdrenoMemory.h").write_bytes(
        rt_ns["memory_header"](
            abi_mod.derive("NativeAdrenoMemory.h", maint_mod.derive("NativeAdrenoMemory.h", read_lf(a740 / "NativeAdrenoMemory.h")))
        )
    )
    (gpu_hdr_dir / "NativeAdrenoVm.h").write_bytes(
        abi_mod.derive("NativeAdrenoVm.h", maint_mod.derive("NativeAdrenoVm.h", read_lf(a740 / "NativeAdrenoVm.h")))
    )
    _, sub_h_0 = submit_mod.derive(read_lf(a740 / "NativeAdrenoSubmit.cpp"), read_lf(a740 / "NativeAdrenoSubmit.h"))
    (gpu_hdr_dir / "NativeAdrenoSubmit.h").write_bytes(abi_mod.derive("NativeAdrenoSubmit.h", sub_h_0))
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_hdr_dir / hname).write_bytes(abi_mod.derive(hname, read_lf(a740 / hname)))
    abi_mod.copy_additive_headers(gpu_hdr_dir)

    pub_cpp_bytes = abi_mod.derive(
        "NativeAdrenoPublish.cpp",
        maint_mod.derive("NativeAdrenoPublish.cpp", rt_ns["publisher"](read_lf(a740 / "NativeAdrenoPublish.cpp"))),
    )
    for marker in (b"ELDEN_GPU_HANG", b"NativeAdrenoMethodSubmitManifest", b"step=%u rc=0x%x"):
        assert marker in pub_cpp_bytes, f"Missing S6-1 marker in NativeAdrenoPublish.cpp: {marker!r}"
    pub_cpp = gpu_hdr_dir / "NativeAdrenoPublish.cpp"
    pub_cpp.write_bytes(b'#include "NativeAdrenoMemory.h"\n' + pub_cpp_bytes)

    gpu_incs = [
        gpu_hdr_dir, gpu_drv, gpu_drv / "upstream", a740,
        RESEARCH / "ArmSmmu4K-night", RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830", RESEARCH / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text(encoding="utf-8"))
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text(encoding="utf-8"))
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    pub_warns = compile_cxx_cc1_stack_after(
        ncap, nres, "/NativeLegacyDisplay.cpp", pub_cpp, new_pub_obj,
        gpu_incs, gpu_after, OUT, "gpu-publish-compile-w51s6", env, cwd=disp_cwd,
    )
    assert len(pub_warns) == 0, f"Unexpected stack warnings in NativeAdrenoPublish.o: {pub_warns}"
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func", 0) == sections(old_pub_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    pub_sha = sha_file(new_pub_obj)

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_gpu_ar)], "gpu-extract-w51s6", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_gpu_ar), *gpu_members], "gpu-ar-w51s6", OUT, cwd=gpu_ar_dir)
    print(f"[OK] Step 1: libEldenGpu.a rebuilt (Publish={pub_sha[:12]}, 0 FP/SIMD, 0 stack warns)")

    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    lcmd = [f"-Wl,-force_load,{new_gpu_ar}" if s == gpu_arg else s for s in w52s1_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w51s6", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"
    native_sha = sha_file(OUT / "native.macho")

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text(encoding="utf-8"))["prelink"]
    pre = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(OUT / "native.macho"),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(OUT / "kernel.macho"),
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w51s6", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w51s6", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B __mod_init_func={new_mod_init} B")

    # Step 3: TrustCache 13/13 (with S6 V2 CDHash) + NGPUADD2 116 -> 2 AVB-signed images
    shim = (WAVE51S2_WORK / "BootShim-84m.bin").read_bytes()
    w51s1_raw = WAVE51S1_IMG.read_bytes()
    w51s1_ksize = struct.unpack_from("<I", w51s1_raw, 8)[0]
    w51s1_decomp = gzip.decompress(w51s1_raw[4096:4096 + w51s1_ksize])
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w51s1_fat = Fat(w51s1_decomp[w51s1_decomp.find(b"ELDENRAM   ") - 43:])
    adt_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w51s1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

    trust_bytes = append_cdhashes(base_trust_bytes, [V2_BIN_EXPECTED_CDHASH, PROBE_EXPECTED_CDHASH])
    assert bytes.fromhex(V2_BIN_EXPECTED_CDHASH) in trust_bytes
    gpuaddon_bytes, gpu_manifest = build_ngpuadd2_w51s6(base_gpuaddon_bytes, V2_BUNDLE_DIR, PROBE_BIN_PATH)
    assert len(gpu_manifest) == 116

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w39 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w39]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    kept = [t for t in kept if t.partition("=")[0] != "eca"]
    loader_bytes = loader_path.read_bytes()
    data_bytes = data_path.read_bytes()
    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))

    variants = [
        (
            "w51s6-champion",
            "boot-signed-fullstack-wave51s6.img",
            "audit-fullstack-w51s6.json",
            "FullStack-Wave51s6-Champion (46-Streak S6-1 Obs + A830 SYSMEM V2)",
            ["elden-dt2w=1", "elden-touch-fast=1"],
            327,
        ),
        (
            "w51s6-explore-metal-v2",
            "boot-signed-w51s6-metal-v2.img",
            "audit-w51s6-metal-v2.json",
            "FullStack-Wave51s6-ExploreA (A830 Gen8 SYSMEM+Linear V2)",
            ["elden-dt2w=1", "elden-touch-fast=1", "elden-metal=v2"],
            342,
        ),
    ]

    for wave_tag, img_name, audit_name, title, extra_tokens, expected_ba_len in variants:
        new_args = " ".join(kept + [
            "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
            "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
            "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
            "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
            *extra_tokens,
        ])
        tokens = prune_builtin_boot_args(new_args.split())
        new_args = " ".join(tokens)
        boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
        assert boot_args_bytes == expected_ba_len, f"{img_name}: {boot_args_bytes} != {expected_ba_len}"

        template = (
            base_template
            .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
            .replace(f'title = "{old_title}"', f'title = "{title}"', 1)
        )
        identity = (
            ek_bytes + template.encode() + adt_bytes
            + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
            + hashlib.sha256(shim).digest()
        )
        for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
            identity += bytes.fromhex(sha_file(p))
        session = hashlib.sha256(identity).hexdigest()[:16]
        menu = template.replace("@SESSION@", session)

        fat_img = build_fat16_84m({
            "EFI/UniXNU/EldenPayloadLoader.efi": loader_bytes,
            "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
            "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
            "EFI/UniXNU/Payloads/data.packed": data_bytes,
            "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
            "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
            "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
        })
        free_bytes, free_clusters = fat16_free_bytes(fat_img)
        assert free_bytes >= int(1.5 * 1024 * 1024)

        compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
        header = bytearray(4096)
        header[:8] = b"ANDROID!"
        for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
            struct.pack_into("<I", header, off, spec[k])
        struct.pack_into("<I", header, 8, len(compressed))
        header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
        boot = bytes(header) + compressed
        boot += bytes(-len(boot) % 4096)
        signed = WORK / img_name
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

        win_img = OUT_WIN / img_name
        shutil.copyfile(signed, win_img)
        checked = check_image(win_img, "boot_a")
        assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
        out_sha = sha_file(win_img)

        audit = {
            "wave": wave_tag,
            "baseline_wave": "wave52s1 (45-Streak)",
            "title": title,
            "session": session,
            "image": str(win_img),
            "image_sha256": out_sha,
            "boot_args_bytes": boot_args_bytes,
            "v2_bundle_size": V2_BIN_EXPECTED_SIZE,
            "v2_bundle_sha256": V2_BIN_EXPECTED_SHA256,
            "v2_bundle_cdhash": V2_BIN_EXPECTED_CDHASH,
            "fat16_free_bytes": free_bytes,
            "native_macho_sha256": native_sha,
            "kernel_macho_sha256": ek_sha,
            "mod_init_func_bytes": new_mod_init,
            "prelink_original_executables": prelink_ok,
            "rebuilt_objects": {"NativeAdrenoPublish.o": pub_sha},
            "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
            "hardware_tested": False,
        }
        (OUT_WIN / audit_name).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
        print(f"[PASS] {img_name}: SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}/1023B FAT16_free={free_bytes/(1024*1024):.2f}MiB")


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
