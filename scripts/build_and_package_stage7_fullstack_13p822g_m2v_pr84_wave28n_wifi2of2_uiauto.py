#!/usr/bin/env python3
"""Wave 28n (Wi-Fi 2/2 CE4 SRNG 1-in-flight pacing + 250ms doorbell re-kick + bounded bss=0/state=612 RESCAN_ARM +
expanded automated UI replay: Desktop -> Spotlight Virtual Keyboard -> Settings -> Settings->Battery):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00> +
/product/artwork-display-gamut="sRGB\\0", TouchSource.py::route()-derived
EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd... untouched, 0 FP/SIMD,
0 new __DATA,__mod_init_func, Prelink 30/30, boot_args <= 1023 B +
elden-ui-replay=1 + elden-frame-preview=1).
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
OBJDUMP = LLVM_BIN / "llvm-objdump"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import libexec_overlay_contract
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR,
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
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    PR84_ARTIFACTS,
    unpack_ngpuadd2,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    NEW_BT_SCAN_HEX,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28k_wallpaper_widgets_uiauto import (
    FAT16_SAFE_CEILING_BYTES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28m_enospc_wifi2of2 import (
    WORK as WAVE28M_WORK,
    OUT_WIN as WAVE28M_OUT_WIN,
    IMG_NAME as WAVE28M_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28n-wifi2of2-uiauto")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28n-wifi2of2-uiauto-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28n-wifi2of2-uiauto.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28n-wifi2of2-uiauto.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28n (WiFi2of2+UIAuto)"


def main():
    assert WORKTREE.is_dir() and (WORKTREE / "scripts").is_dir()
    assert WAVE28M_WORK.is_dir(), f"Missing Wave 28m work dir: {WAVE28M_WORK}"

    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA, f"UEFI FD drifted: {uefi_fd_sha}"
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()

    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ.get('PATH', '')}")

    w28m_lcmd = json.loads((WAVE28M_WORK / "kernel/link-command.json").read_text())
    pcie_arg = next(s for s in w28m_lcmd if "libEldenPcie.a" in s)
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    assert old_pcie_ar.is_file(), f"Missing libEldenPcie.a: {old_pcie_ar}"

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
        b"RESCAN_ARM tries/step/err/bss",
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"EAPOL_PORT_RX gen/len/state/err",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
        b"rx_now-tx_ready_ms<300ull",
        b"if(!dp.txReady)pre_stats_sent=false;",
    ):
        assert req in s4, f"Wave 28n Wi-Fi marker {req!r} missing in derived Station.cpp!"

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
    assert b"srng_drain_rekick_ms" in link_h_derived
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
    ], "host-test-profile-ready-compile", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run", OUT, env=env)
    print("[OK] Host TestProfileReady (HTT_DRAIN + OEM_SRNG) PASSED")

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
    ], "wifi-station-compile-w28n", OUT, env=env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    sta_raw = new_sta_obj.read_bytes()
    for req in (
        b"RESCAN_ARM tries/step/err/bss",
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"EAPOL_PORT_RX gen/len/state/err",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
    ):
        assert req in sta_raw, f"Missing marker {req!r} in Station.o"
    new_sta_sha = sha_file(new_sta_obj)
    assert new_sta_sha != sha_file(old_sta_obj), "Station.o did not change!"

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    assert "_elden_wifi_portable_tick" in sta_defs and "_elden_wifi_station_connect" in sta_defs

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
    print(f"[OK] libEldenPcie.a rebuilt (Wave 28n CE4 pacing + RESCAN_ARM, weakened {weakened_count} syms, 0 FP/SIMD): Station={new_sta_sha[:12]}")

    lcmd = [f"-Wl,-force_load,{new_pcie_ar}" if s == pcie_arg else s for s in w28m_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28n", OUT, OUT)

    w28m_native = WAVE28M_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28n_mi_sz = mod_init_size(OUT / "native.macho")
    w28m_mi_sz = mod_init_size(w28m_native)
    assert w28n_mi_sz == w28m_mi_sz, f"__DATA,__mod_init_func size changed: {w28m_mi_sz} -> {w28n_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        b"RESCAN_ARM tries/step/err/bss",
        b"HANDSHAKE_STALL tries/txEapol/done/ev",
        b"REJOIN_ARM tries/gen/disc/reason",
        b"owner-staged-apps=1",
        b"ELDEN_STAGED_UNION stage=%d status=%d",
        b"ELDEN ACK TAP",
        b"ELDEN ACK SWIPE",
        b"ELDEN ACK FRAME",
        b"ELDEN_FRAME_BEGIN",
        b"ELDEN_BAR_BEGIN",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"kbd-gate=%u",
        b"ELDEN_TEAR_WAIT defer count=%llu",
        NEW_CONSUMER_DESC,
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE",
        NEW_BT_SCAN_HEX.encode("ascii"),
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    assert b"sheng-staged-apps=1" not in native_bytes
    assert b"<key>com.apple.coreduetd</key><true/>" not in native_bytes
    w28n_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28n_native_sha}")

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
    run(pre, "prelink-w28n", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    cnt = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert cnt == 30

    entry_dir = WORK / "entry"
    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", entry_dir,
        "--clang", str(CLANG),
    ], "entry-transform-w28n", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    w28n_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28n_entry_sha}")

    w28m_img = WAVE28M_OUT_WIN / WAVE28M_IMG_NAME
    assert w28m_img.is_file(), f"Missing Wave 28m image: {w28m_img}"
    w28m_raw = w28m_img.read_bytes()
    w28m_ksz = struct.unpack_from("<I", w28m_raw, 8)[0]
    w28m_decomp = gzip.decompress(w28m_raw[4096:4096 + w28m_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28m_fat = Fat(w28m_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28m_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28m_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28m_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes
    verify_wave28j_adt(adt_bytes, adt_bytes, "pre-package Wave 28n ADT")

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    parent_boot_chain_location = metadata(stock_vbmeta)["chains"]["boot"][0]
    assert parent_boot_chain_location == 3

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
        "elden-ui-replay=1", "elden-frame-preview=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot_args exceeds 1023 B: {boot_args_bytes}"
    toks = new_args.split()
    for req_tok in MANDATORY_CMDLINE_TOKENS + (
        f"erto={RTC_OFFSET_SEC}", "elden-tear-wait=1", "elden-ui-replay=1", "elden-frame-preview=1",
    ):
        assert req_tok in toks, f"Missing required boot-arg token: {req_tok}"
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
    print(f"[OK] FAT16 total={total_fat_files_bytes / 1048576:.2f} MiB / 80.00 MiB (headroom {(80*1048576 - total_fat_files_bytes)/1048576:.2f} MiB)")

    identity = (
        ek_bytes + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_files = {
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_bytes,
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    }
    fat_img = build_fat16_80m(fat_files)
    raw = shim + uefi_bytes + fat_img
    compressed = gzip.compress(raw, mtime=0)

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

    out_img = OUT_WIN / IMG_NAME
    shutil.copyfile(signed, out_img)
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296

    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_toml = rb_fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    assert "elden-ui-replay=1" in rb_toml and "elden-frame-preview=1" in rb_toml and "elden-tear-wait=1" in rb_toml
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == adt_bytes
    rb_adt_meta = verify_wave28j_adt(rb_adt, adt_bytes, "final AVB-signed image read-back ADT")
    rb_gpuaddon = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert rb_gpuaddon == gpuaddon_bytes
    rb_ngpu = unpack_ngpuadd2(rb_gpuaddon)
    assert "wallpaper-834-bg/main.caml" in rb_ngpu and "wallpaper-834-fg/main.caml" in rb_ngpu

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28n-wifi2of2-uiauto",
        "baseline_commit": "a007218",
        "wave28n_integration": {
            "wifi_ce4_srng_1_in_flight_pacing": True,
            "wifi_ce4_srng_rekick_ms": 250,
            "wifi_bss0_rescan_arm_max_tries": 4,
            "wifi_bss0_rescan_arm_backoff_ms": 1000,
            "fat16_used_bytes": total_fat_files_bytes,
            "fat16_used_mib": round(total_fat_files_bytes / 1048576, 2),
            "fat16_capacity_mib": 80.0,
            "fat16_headroom_mib": round((80 * 1048576 - total_fat_files_bytes) / 1048576, 2),
            "adt_verified": rb_adt_meta,
        },
        "rebuilt_scalar_objects": {
            "Station.o": new_sta_sha,
            "native.macho": w28n_native_sha,
            "entry_kernel.macho": w28n_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
        },
        "dts_wireless": dts_meta,
        "overlay_contract": libexec_overlay_contract(),
        "shutdown_bindfs_verified": shutdown_meta,
        "layer1_darwinboot": {
            "uefi_fd_packaged_now": UEFI_EARLYWDT_FD.name,
            "uefi_fd_sha256": uefi_fd_sha,
            "uefi_fd_untouched": True,
            "uefi_fd_static_verify": uefi_fd_verify,
        },
        "image_path": f"{out_win_display}\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args": new_args.replace("@SESSION@", session),
        "boot_args_bytes": boot_args_bytes,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
        "efcc": 0,
        "charger_set": 0,
        "writes": 0,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B fat16={total_fat_files_bytes / 1048576:.2f}MiB/80MiB "
        f"prelink={cnt}/30"
    )


if __name__ == "__main__":
    main()
