#!/usr/bin/env python3
"""Wave 52-Sprint 2 Incremental Build on top of Wave 51-S6 (Iris VPU 3.5 + S6-1 GPU Obs).

Rebuilds Station.o + EldenWifiNet17.late.o -> libEldenPcie.a:
  1. Net17Source.py:
     - On kPower=0: clear gAuthUpper/gRsnIeLen, call nw_wifi_disconnect(); nw_wifi_power(0); post_link(false).
     - On kPower=1: call nw_wifi_power(1) cleanly without hijacking wifid.
     - Log first 32 post-300 unsupported SIOCSA80211 set ioctls (including type >= 256).
  2. Station.cpp:
     - elden_wifi_station_power(1): clear power_off/power_off_rejoin/leave_pending/user_leave
       without unsolicited kernel auto-rejoin behind wifid's back (which previously caused wifid
       to issue kDisassociate -> stage=717 error=-11 failed=714).

Outputs Champion image under edl_work/stage7-fullstack-wave52s2/:
  - boot-signed-fullstack-wave52s2.img (327/1023 B boot-args, +0 B)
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

WAVE51S6_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s6")
WAVE51S2_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave51s2")
WAVE51S1_IMG = EDL_WORK / "stage7-fullstack-wave51s1/boot-signed-fullstack-wave51s1.img"

V2_BUNDLE_DIR = AG_WORK / "wave51-nativemetal-a830/NativeAdrenoMetalV2_w51s7.bundle"
PROBE_BIN_PATH = EDL_WORK / "stage7-fullstack-wave51s4/adrenoprobed_v2probe"
V2_BIN_EXPECTED_CDHASH = "b7562ab5bd178b5e67c8599475fad8171639339c"
PROBE_EXPECTED_CDHASH = "f3fda1539a2bdd241df1e0c8e62c45e1c8e71f23"

LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
LLVM_AR = LLVM_BIN / "llvm-ar"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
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
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    mod_init_size,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33a_wifi_spsc_nvram import (
    build_wifi_net17_late,
)
from build_and_package_stage7_fullstack_wave44s1 import (
    run_capture_stack,
)
from build_and_package_stage7_fullstack_wave45s2 import (
    fat16_free_bytes,
)
from build_and_package_stage7_fullstack_wave51s2 import (
    build_fat16_84m,
)
from build_and_package_stage7_fullstack_wave51s7 import (
    build_ngpuadd2_w51s7,
)
from elden_hygiene_flags import (
    prune_builtin_boot_args,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave52s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave52s2"


def main() -> None:
    assert WAVE51S6_WORK.is_dir(), f"Missing {WAVE51S6_WORK}"
    assert V2_BUNDLE_DIR.is_dir(), f"Missing {V2_BUNDLE_DIR}"
    assert "unsigned val = 0u;" in (WORKTREE / "profiles/v104-display-cache/sources/EldenDpuPanelSleep.h").read_text(encoding="utf-8")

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

    w51s6_lcmd = json.loads((WAVE51S6_WORK / "kernel/link-command.json").read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # Step 1: Rebuild Station.o + EldenWifiNet17.late.o -> libEldenPcie.a
    pcie_arg = next(s for s in w51s6_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    sta_root = WORKTREE / "drivers/EldenWifi/portable/station"
    if str(sta_root) not in sys.path:
        sys.path.insert(0, str(sta_root))
    import StationDiagnosticSource as sta_diag
    import StationWireSource as sta_wire
    import ProfileReadySource as sta_ready
    import StationOemEapolCritical as sta_oem
    import ScanHttDrain as sta_drain

    s0 = (sta_root / "Station.cpp").read_bytes()
    assert b"station power on: ready for wifid join" in s0, "Missing W52-S2 Station.cpp power fix"
    sta_diag.EXPECTED = hashlib.sha256(s0).hexdigest()
    s1 = sta_diag.source(s0)
    sta_wire.STATION_SHA = hashlib.sha256(s1).hexdigest()
    s2 = sta_wire.station(s1)
    old_decl = b"static bool profile_pending,profile_set,profile_sent,link_sent,leave_pending,user_leave,query_pending,authorize_pending;"
    tmp_decl = b"static bool profile_pending,profile_set,profile_sent,link_sent,leave_pending,query_pending,authorize_pending;"
    assert old_decl in s2
    s2_tmp = s2.replace(old_decl, tmp_decl, 1)
    sta_ready.STATION_SHA = hashlib.sha256(s2_tmp).hexdigest()
    s3 = sta_ready.station(s2_tmp)
    s3 = s3.replace(b"leave_pending,query_pending,authorize_pending;", b"leave_pending,user_leave,query_pending,authorize_pending;", 1)

    w45_fail_hunk = (
        b"    if(staFinished(sta)&&sta.error&&!network_notified){\n"
        b"        lock();const bool suppress=user_leave||profile_pending;unlock();\n"
        b"        network_notified=1;\n"
        b"        if(!suppress){\n"
        b'            notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"            if(callbacks.connect_done)callbacks.connect_done(NW_RES_FAILED);\n"
        b"        }\n"
        b"    }"
    )
    orig_fail_hunk = (
        b"    if(staFinished(sta)&&sta.error&&!network_notified){\n"
        b'        network_notified=1;notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"        if(callbacks.connect_done)callbacks.connect_done(NW_RES_FAILED);\n"
        b"    }"
    )
    w45_rsnxe_line = b"    if(e.rsnxeLength&&e.rsnxeLength<=sizeof(e.rsnxe)&&n+e.rsnxeLength<=sizeof(out->ie)){for(unsigned i=0;i<e.rsnxeLength;i++)out->ie[n++]=e.rsnxe[i];}\n"
    assert w45_fail_hunk in s3 and w45_rsnxe_line in s3
    s3_tmp = s3.replace(w45_fail_hunk, orig_fail_hunk, 1).replace(w45_rsnxe_line, b"", 1)
    sta_oem.READY_SOURCE_SHA = hashlib.sha256(s3_tmp).hexdigest()
    s4 = sta_oem.station(s3_tmp, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=False, pure_piano_l45=True)
    oem_fail_tail = (
        b'        network_notified=1;notice(sta.failedStep,"station ended with a protocol failure");\n'
        b"        if(callbacks.connect_done)callbacks.connect_done((sta.badKey||bad_key)?NW_RES_BAD_KEY:NW_RES_FAILED);"
    )
    w45_oem_fail_tail = (
        b"        lock();const bool suppress=user_leave||profile_pending;unlock();\n"
        b"        network_notified=1;\n"
        b'        if(!suppress){notice(sta.failedStep,"station ended with a protocol failure");if(callbacks.connect_done)callbacks.connect_done((sta.badKey||bad_key)?NW_RES_BAD_KEY:NW_RES_FAILED);}'
    )
    assert oem_fail_tail in s4
    s4 = s4.replace(oem_fail_tail, w45_oem_fail_tail, 1)
    assert b"station power on: ready for wifid join" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=False, pure_piano_l45=True,
    )
    ce_h_derived = sta_oem.ce_header(
        (sta_root.parent / "upstream/WifiCe.h").read_bytes(),
        shadow_v3=False, pure_piano_l45=True,
    )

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
    (sta_build_dir / "portable/station/upstream/WifiDp.h").write_bytes(dp_h_derived)
    (sta_build_dir / "portable/upstream/WifiCe.h").write_bytes(ce_h_derived)
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(
        sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(
        sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes())
    )
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(
        sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes())
    )
    sta_cpp = sta_build_dir / "portable/station/Station.cpp"
    sta_cpp.write_bytes(s4)

    new_sta_obj = OUT / "Station.o"
    sta_warns = run_capture_stack([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-Wframe-larger-than=512",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w52s2", OUT, env=env)
    PREEXISTING_STA_FUNCS = {
        "elden_wifi_portable_tick",
        "(anonymous namespace)::receive(unsigned int, unsigned char const*, unsigned int)",
        "pianowifi::linkdetail::sendPending(pianowifi::Link&, unsigned long long)",
        "pianowifi::scanAdd(pianowifi::ScanList&, pianowifi::WmiMgmtRx const&, unsigned long long)",
        "pianowifi::stadetail::chooseAll(pianowifi::Sta const&, pianowifi::StaChoice*, unsigned int, unsigned int&, unsigned int&, unsigned int&)",
    }
    bad_sta = [w for w in sta_warns if w.rsplit("=", 1)[0] not in PREEXISTING_STA_FUNCS]
    assert not bad_sta, f"Station.o NEW stack warnings: {bad_sta}"
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    assert sections(new_sta_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    sta_sha = sha_file(new_sta_obj)

    new_net17_obj = build_wifi_net17_late(OUT)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    assert sections(new_net17_obj).get("__DATA/__mod_init_func", 0) == sections(old_net17_obj).get("__DATA/__mod_init_func", 0)
    assert_zero_fp_simd_obj(new_net17_obj, "EldenWifiNet17.late.o")
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    net17_sha = sha_file(new_net17_obj)

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_pcie_ar)], "pcie-extract-w52s2", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_pcie_ar), *pcie_members], "pcie-ar-w52s2", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 1: libEldenPcie.a rebuilt (Station={sta_sha[:12]}, Net17={net17_sha[:12]}, 0 FP/SIMD)")

    # Step 2: Relink native.macho -> Prelink 30/30 -> Entry
    lcmd = [f"-Wl,-force_load,{new_pcie_ar}" if s == pcie_arg else s for s in w51s6_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n", encoding="utf-8")
    run(lcmd, "native-link-w52s2", OUT, OUT)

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
    run(pre, "prelink-w52s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text(encoding="utf-8"))
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w52s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Step 2: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B __mod_init_func={new_mod_init} B")

    # Step 3: TrustCache + NGPUADD2 + FAT16 84M + AVB-sign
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
    gpuaddon_bytes, gpu_manifest = build_ngpuadd2_w51s7(base_gpuaddon_bytes, V2_BUNDLE_DIR, PROBE_BIN_PATH)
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

    wave_tag = "w52s2-champion"
    img_name = "boot-signed-fullstack-wave52s2.img"
    audit_name = "audit-fullstack-w52s2.json"
    title = "FullStack-Wave52s2-Champion (46-Streak Wi-Fi Toggle Reconnect + Iris VPU 3.5)"
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
        "elden-dt2w=1", "elden-touch-fast=1",
    ])
    tokens = prune_builtin_boot_args(new_args.split())
    new_args = " ".join(tokens)
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes == 327, f"{img_name}: {boot_args_bytes} != 327"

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
    free_bytes, _ = fat16_free_bytes(fat_img)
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
        "baseline_wave": "wave52s1 (45-Streak) + wave51s6 (S6-1 Obs)",
        "title": title,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "fat16_free_bytes": free_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_sha256": ek_sha,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "rebuilt_objects": {"Station.o": sta_sha, "EldenWifiNet17.late.o": net17_sha},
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
