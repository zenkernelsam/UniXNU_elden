#!/usr/bin/env python3
"""Wave 52-Sprint 3: User-Approved Unlocks #1/#4/#5 on top of 46-Streak Wave 52-S2 (2322212).
  - #1 Apple Pencil mode (wave38-patches/01-apple-pencil-mode, epn=1):
       * EldenNvtProtocol.o (elden_nvt_set_pen_scan + elden_nvt_pen_packet_parse)
       * EldenNvtRuntime.o (TouchSource.derive() with epn=1 pen scan + pen hooks)
       * NativeHidInput.late.o (NativeHidInputPen80B 80B Report 3 single-IOHIDService Apple Pencil, 0 kbd collection)
       * libEldenPen.a (EldenPenSingleSink.o + 7 C pure-scalar objects, 0 separate EldenPenHid)
  - #4 Iris VPU 3.5 hardware decode (elden-video=1)
  - #5 UFS M5 Write-Back (dswb=1) + 360Hz Touch fast path (elden-touch-fast=1)
  - Strictly preserves #2 Audio/Haptics LOCKED (elden-audio=0, max_gain=0/0) and efcc=0 until short-edge 9V PD.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
PEN_PATCH_DIR = AG_WORK / "wave38-patches/01-apple-pencil-mode"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenPen"),
    str(PEN_PATCH_DIR),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, BASE_NATIVE, PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM, TARGET_GPU_HZ, COMPACT_FLAGS,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    verify_scalar_no_init, compile_cxx_cc1,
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
    mod_init_size,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave51s2 import (
    build_fat16_84m,
)
from elden_hygiene_flags import (
    prune_builtin_boot_args,
)

import TouchSource
import NativeHidInputPen80B

EXPECTED_UEFI_EARLYWDT_SHA = "22f6d1dd69372c45a249e88ad90619fe43819bd6ae1376a7ac42276c6f37ebc5"
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_OBJCOPY = LLVM_BIN / "llvm-objcopy"

WAVE51S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
BOOTSHIM_84M = WAVE51S2_WORK / "BootShim-84m.bin"
WAVE52S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave52s2")
WAVE52S2_IMG = EDL_WORK / "stage7-fullstack-wave52s2/boot-signed-fullstack-wave52s2.img"
WORK = Path("/root/elden-r86-work/stage7-fullstack-wave52s3")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave52s3"
ACTIVE_HID_SRC = WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp"
PEN_C_SOURCES = (
    "HidReport.c", "PenReport.c", "Delivery.c", "Tilt.c",
    "Owner.c", "NativeBridge.c", "NativeRoute.c",
)


def main():
    assert UEFI_EARLYWDT_FD.is_file() and sha_file(UEFI_EARLYWDT_FD) == EXPECTED_UEFI_EARLYWDT_SHA
    assert BOOTSHIM_84M.is_file() and ACTIVE_HID_SRC.is_file()
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT = WORK / "kernel"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w52s2_lcmd = json.loads((WAVE52S2_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # Step 1: Rebuild libEldenPen.a (EldenPenSingleSink.o + 7 pure-scalar C objects, 0 EldenPenHid)
    pen_src_dir = WORKTREE / "drivers/EldenPen"
    pen_ar_dir = OUT / "pen_ar"
    pen_ar_dir.mkdir()
    sink_obj = pen_ar_dir / "EldenPenSingleSink.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        pen_src_dir / "EldenPenSingleSink.cpp", sink_obj,
        [pen_src_dir], OUT, "w52s3-pen-single-sink",
    )
    assert sections(sink_obj).get("__DATA/__mod_init_func") is None
    verify_scalar_no_init(sink_obj, OUT, "EldenPenSingleSink.o")
    pen_members = ["EldenPenSingleSink.o"]

    resource_dir = subprocess.check_output([str(CLANG), "-print-resource-dir"], text=True).strip()
    for cname in PEN_C_SOURCES:
        stem = Path(cname).stem
        obj = pen_ar_dir / f"{stem}.o"
        run([
            str(CLANG), "-target", "arm64-apple-ios17.0", "-std=c11", "-O2",
            "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
            "-mgeneral-regs-only", "-nostdinc",
            "-isystem", str(Path(resource_dir) / "include"),
            "-I", str(pen_src_dir),
            "-Wall", "-Wextra", "-Werror",
            "-c", str(pen_src_dir / cname), "-o", str(obj),
        ], f"w52s3-pen-{stem}", OUT, env=env)
        verify_scalar_no_init(obj, OUT, f"{stem}.o")
        pen_members.append(f"{stem}.o")

    new_pen_ar = pen_ar_dir / "libEldenPen.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pen_ar), *pen_members], "w52s3-pen-ar", OUT, cwd=pen_ar_dir)
    pen_nm = subprocess.check_output([str(LLVM_NM), str(new_pen_ar)], text=True)
    assert "_elden_pen_set_sink" in pen_nm and "_elden_pen_native_start" in pen_nm and "EldenPenHid" not in pen_nm
    print(f"[OK] Step 1: libEldenPen.a rebuilt (single-digitizer 80B sink, 0 FP/SIMD): {sha_file(new_pen_ar)[:16]}")

    # Step 2: Rebuild EldenNvtProtocol.o + EldenNvtRuntime.o + NativeHidInput.late.o in libNativeLegacyDisplay.late.a
    disp_arg = next(s for s in w52s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    pen_arg = next(s for s in w52s2_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPen.a"))

    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    wake_dir = WORKTREE / "drivers/EldenWake"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = Path("/root/elden-r86-work/clean-bt-kernel-linux2/nvt")

    # 2a. EldenNvtProtocol.o (pure-scalar C11)
    cshim_dir = OUT / "cshim"
    cshim_dir.mkdir()
    (cshim_dir / "string.h").write_text(
        "#pragma once\n#include <stddef.h>\nvoid *memset(void *, int, size_t);\nvoid *memcpy(void *, const void *, size_t);\nint memcmp(const void *, const void *, size_t);\n",
        encoding="utf-8",
    )
    new_proto_obj = OUT / "EldenNvtProtocol.o"
    run([
        str(CLANG), "-target", "arm64-apple-ios17.0", "-std=c11", "-O2",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only", "-nostdinc",
        "-isystem", str(Path(resource_dir) / "include"),
        "-isystem", str(cshim_dir),
        "-I", str(touch_dir),
        "-Wall", "-Wextra", "-Werror",
        "-c", str(touch_dir / "Protocol.c"), "-o", str(new_proto_obj),
    ], "w52s3-nvt-proto", OUT, env=env)
    verify_scalar_no_init(new_proto_obj, OUT, "EldenNvtProtocol.o")
    proto_nm = subprocess.check_output([str(LLVM_NM), str(new_proto_obj)], text=True)
    assert "_elden_nvt_set_pen_scan" in proto_nm and "_elden_nvt_pen_packet_parse" in proto_nm

    # 2b. EldenNvtRuntime.o (from TouchSource.derive())
    derived_rt = OUT / "EldenTouchRuntime.cpp"
    derived_rt.write_bytes(TouchSource.derive())
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    raw_rt_obj = OUT / "EldenNvtRuntime.raw.o"
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [pen_src_dir, touch_dir, wake_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    compile_cxx_cc1(BASE_NATIVE, "/NativeHidInput.cpp", derived_rt, raw_rt_obj, touch_inc, OUT, "w52s3-nvt-rt")
    if sections(raw_rt_obj).get("__DATA/__mod_init_func", 0):
        run([str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func", str(raw_rt_obj), str(new_rt_obj)], "w52s3-rt-strip", OUT)
    else:
        shutil.copy2(raw_rt_obj, new_rt_obj)
    assert_zero_fp_simd_obj(new_rt_obj, "EldenNvtRuntime.o")
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")
    rt_nm = subprocess.check_output([str(LLVM_NM), str(new_rt_obj)], text=True)
    for sym in ("U _elden_nvt_set_pen_scan", "U _elden_pen_native_start", "U _elden_pen_native_packet"):
        assert sym in rt_nm, f"Missing {sym} in EldenNvtRuntime.o"

    # 2c. NativeHidInput.late.o (from NativeHidInputPen80B)
    new_hid_src = OUT / "NativeHidInput.cpp"
    new_hid_src.write_text(
        NativeHidInputPen80B.derive_single_digitizer_hid_80b(ACTIVE_HID_SRC.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    cap = json.loads((BASE_NATIVE / "capture.json").read_text(encoding="utf-8"))
    res = json.loads((BASE_NATIVE / "build/results.json").read_text(encoding="utf-8"))
    hid_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeHidInput.cpp"))
    hcmd = list(res[str(hid_idx)]["command"])
    if "-ivfsoverlay" in hcmd:
        hvi = hcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hcmd[hvi]).read_text(encoding="utf-8"))
        hov["fallthrough"] = True
        hov_p = OUT / "NativeHidInput.overlay.json"
        hov_p.write_text(json.dumps(hov), encoding="utf-8")
        hcmd[hvi] = str(hov_p)
    old_hsrc = next(x for x in hcmd if x.endswith("/NativeHidInput.cpp"))
    hcmd[hcmd.index(old_hsrc)] = str(new_hid_src)
    raw_hid_obj = OUT / "NativeHidInput.o"
    new_hid_obj = OUT / "NativeHidInput.late.o"
    hcmd[hcmd.index("-o") + 1] = str(raw_hid_obj)
    ins_h = hcmd.index("-cc1") + 1
    hcmd = hcmd[:ins_h] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + hcmd[ins_h:]
    hid_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not hid_cwd.exists():
        hid_cwd = OUT
    run(hcmd, "w52s3-hid-compile", OUT, cwd=hid_cwd, env=env)
    run([
        str(LLVM_OBJCOPY), "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        str(raw_hid_obj), str(new_hid_obj),
    ], "w52s3-hid-late", OUT)
    assert sections(new_hid_obj).get("__DATA/__mod_init_func") is None
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "NativeHidInput.late.o")
    hid_nm = subprocess.check_output([str(LLVM_NM), str(new_hid_obj)], text=True)
    assert "_elden_pen_set_sink" in hid_nm and "__GLOBAL__sub_I_NativeHidInput.cpp" in hid_nm

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "w52s3-disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_proto_obj, disp_ar_dir / "EldenNvtProtocol.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "w52s3-disp-ar", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 2: libNativeLegacyDisplay.late.a rebuilt (0 FP/SIMD): {sha_file(new_disp_ar)[:16]}")

    # Step 3: Link kernel.macho + Prelink 30/30
    new_lcmd = []
    for a in w52s2_lcmd:
        if a == disp_arg:
            new_lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif a == pen_arg:
            new_lcmd.append(f"-Wl,-force_load,{new_pen_ar}")
        else:
            new_lcmd.append(a)
    linked_k = OUT / "kernel.linked"
    new_lcmd[new_lcmd.index("-o") + 1] = str(linked_k)
    (OUT / "link-command.json").write_text(json.dumps(new_lcmd, indent=2), encoding="utf-8")
    run(new_lcmd, "w52s3-link", OUT, env=env)
    new_mod_init = mod_init_size(linked_k)
    assert new_mod_init == 824, f"__mod_init_func={new_mod_init} != 824"

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text(encoding="utf-8"))
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text(encoding="utf-8"))["prelink"]
    pre = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(linked_k),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(OUT / "kernel.macho"),
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "w52s3-prelink", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30

    entry_dir = WORK / "entry"
    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(entry_dir),
        "--clang", str(CLANG),
    ], "w52s3-entry-transform", OUT, WORK)
    entry_k = entry_dir / "kernel.macho"
    print(f"[OK] Step 3: kernel.macho linked & prelink 30/30 + entry PASS ({sha_file(entry_k)[:16]})")

    # Step 4: Package boot-signed-fullstack-wave52s3.img with user-approved #1/#4/#5 unlocks
    ek_bytes = entry_k.read_bytes()
    shim = BOOTSHIM_84M.read_bytes()
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w52s2_raw = WAVE52S2_IMG.read_bytes()
    w52s2_ksize = struct.unpack_from("<I", w52s2_raw, 8)[0]
    w52s2_decomp = gzip.decompress(w52s2_raw[4096:4096 + w52s2_ksize])
    w52s2_fat = Fat(w52s2_decomp[w52s2_decomp.find(b"ELDENRAM   ") - 43:])
    adt_bytes = w52s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w52s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w52s2_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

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

    title = "FullStack-Wave52s3 (ApplePencil epn=1 + IrisVPU elden-video=1 + UFS dswb=1 + Touch360)"
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
        "elden-dt2w=1", "elden-touch-fast=1",
        "epn=1", "elden-video=1", "dswb=1",
    ])
    tokens = prune_builtin_boot_args(new_args.split())
    new_args = " ".join(tokens)
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023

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
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_path.read_bytes(),
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_path.read_bytes(),
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    })
    free_bytes, _ = fat16_free_bytes(fat_img)
    assert free_bytes >= int(1.5 * 1024 * 1024)

    spec = json.loads((PROFILE / "android-header.json").read_text(encoding="utf-8"))
    compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / "boot-signed-fullstack-wave52s3.img"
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

    out_img = OUT_WIN / "boot-signed-fullstack-wave52s3.img"
    shutil.copyfile(signed, out_img)
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    out_sha = sha_file(out_img)
    print(f"[PASS] boot-signed-fullstack-wave52s3.img: SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}/1023B FAT16_free={free_bytes/(1024*1024):.2f}MiB")


if __name__ == "__main__":
    main()
