#!/usr/bin/env python3
"""Wave 28j (Mega-UX Fix Bundle on top of Wave 28i b3b9abc):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00> +
/product/artwork-display-gamut="sRGB\0", TouchSource.py::route()-derived
EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd... untouched, 0 FP/SIMD,
0 new __DATA,__mod_init_func, Prelink 30/30, boot_args <= 1023 B + elden-ui-replay=1):

  1. P0 Keystore 2 GiB Regression Fix (EldenKeyEventsGlue.o):
     - Apply drivers/EldenDataCapacity/GuardSource.py::patch() to SourcePatch.py::glue()
     - Hard-assert n_pred==2, 2147483648ULL present, 536870912ULL absent, ELDEN_KEY_ERR retained
  2. Timezone HKT + coreduetd Unban + BT ScanRoles Sync (kern_exec.o unit 584 & ubc_subr.o unit 645):
     - Patch 01: EldenWatchdogPolicy.inc tz_target without /private prefix
     - Unban com.apple.coreduetd (27 disabled, strictly keeping liveactivitiesd/duetexpertd/biomesyncd)
     - Patch 06: Native17ScanRoles SUPPORT[37] bit 7 (0x121b0929/0x7103813f) synced across
       EldenBtRuntimePayload.h (kern_exec.o), EldenBtTextGuard.h (ubc_subr.o), and ADT text-fixups
  3. Virtual Keyboard HID Gate (NativeHidInput.late.o):
     - Patch 02 compiled directly from WORKTREE profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp
       (button KeyboardEnabledByEvent=true + KeyboardEnabled=false, touch builtIn=true, secondaryHelper enabled==2)
  4. Wi-Fi EAPOL Single-Flight + FW Completion Telemetry (Station.o in libEldenPcie.a):
     - Patch 03: StationOemEapolCritical.py 4000ms M1 guard, single-frame M2 throttle,
       kDpWbm2Sw0R2 bus flush, fwRel in WBM_SUM; overrides weak-marked old Station symbols
       in WifiRuntimeMsiBinding.o
  5. GPU Rotate-Present 20ms Spike Elimination (NativeAdrenoMemory.o + NativeAdrenoPublish.o):
     - Patch 04: kSrcSlots=32, lock-free importDescriptor/release, per-slot lastFence wait,
       contiguous physical span merging
  6. ADT sRGB Gamut Offline Fix (kernel.macho.adt):
     - Patch 05: /product/artwork-display-gamut = "sRGB\0"
  7. boot_args:
     - Appends elden-ui-replay=1 while preserving Wave 28i elden-tear-wait=1 and all safety flags.
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
OBJCOPY = LLVM_BIN / "llvm-objcopy"
OBJDUMP = LLVM_BIN / "llvm-objdump"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenGpu"),
]

import RuntimeSource as gpu_rt_src
from MaintenanceSource import derive as maint_derive, memory_cpp as maint_memory_cpp
from AbiParitySource import derive as abi_derive, copy_additive_headers as abi_copy_headers, memory_cpp as abi_memory_cpp
from SubmitSource import submit_h as submit_header_derive
from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols, sections
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import (
    BT_TEXT_FIXUP,
    _find_child,
    _get_prop,
    _set_prop,
    adt_decode,
    adt_encode,
    assert_no_ipados27_bt_shim,
    libexec_overlay_contract,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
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
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    OLD_KBD_DESC_PREFIX,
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
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
    WORK as WAVE28_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28g_battery_health_ui import (
    SUPPORTS_LOTX_PROP,
    SUPPORTS_LOTX_VALUE,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28h_p0_ux_fixes import (
    WORK as WAVE28H_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    WORK as WAVE28I_WORK,
    OUT_WIN as WAVE28I_OUT_WIN,
    IMG_NAME as WAVE28I_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30e_ui_wallpaper_chronod_tz import (
    WORK as WAVE30E_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28j-ux-mega-fix")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28j-ux-mega-fix-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28j-ux-mega-fix.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28j-ux-mega-fix.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28j (Mega-UX-Fix)"

OLD_BT_SCAN_HEX = "0915613929051b123f810171e0179f1a"
NEW_BT_SCAN_HEX = "0915613929091b123f810371e0179f1a"
GAMUT_PROP = "artwork-display-gamut"
GAMUT_SRGB = b"sRGB\x00"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def assert_zero_fp_simd_obj(obj: Path, label: str):
    asm = subprocess.check_output([str(OBJDUMP), "-dr", str(obj)], text=True)
    m = re.search(r"^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)", asm, re.M)
    assert not m, f"FP/SIMD register found in {label}: {m.group(0)}"


def weaken_macho_defined_symbols(src_obj: Path, dst_obj: Path, target_syms: set[str], required_syms: set[str]) -> int:
    """Mark specific defined external symbols as N_WEAK_DEF (0x0080) in a 64-bit Mach-O .o
    so that strong definitions in a freshly compiled .o override them cleanly at link time.
    """
    data = bytearray(src_obj.read_bytes())
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from("<IIIIIIII", data, 0)
    assert magic == 0xFEEDFACF, f"Not a 64-bit Mach-O object: 0x{magic:x}"
    off = 32
    symoff = nsyms = stroff = strsize = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x2:  # LC_SYMTAB
            _, _, symoff, nsyms, stroff, strsize = struct.unpack_from("<IIIIII", data, off)
            break
        off += cmdsize
    assert symoff and nsyms, "LC_SYMTAB missing in Mach-O object"
    weakened = set()
    for i in range(nsyms):
        eoff = symoff + i * 16
        n_strx, n_type, n_sect, n_desc, n_value = struct.unpack_from("<IBBHQ", data, eoff)
        if (n_type & 0x0E) == 0x0E and (n_type & 0x01):  # N_SECT | N_EXT
            end = data.index(0, stroff + n_strx)
            name = data[stroff + n_strx:end].decode("ascii", errors="ignore")
            if name in target_syms:
                struct.pack_into("<H", data, eoff + 6, n_desc | 0x0080)  # N_WEAK_DEF
                weakened.add(name)
    missing = required_syms - weakened
    assert not missing, f"Failed to weaken symbols in {src_obj.name}: {sorted(missing)}"
    dst_obj.write_bytes(bytes(data))
    return len(weakened)


def build_wave28j_bt_text_guard_h(out_path: Path) -> None:
    """Generate EldenBtTextGuard.h from bt-address17 rules with Patch 06 (SUPPORT[37] bit 7)."""
    report = json.loads((WORKTREE / "profiles/bt-address17/runtime-report.json").read_text(encoding="utf-8"))
    rules = [dict(r) for r in report["rules"]]
    replaced = 0
    for r in rules:
        if r["after"] == OLD_BT_SCAN_HEX:
            r["after"] = NEW_BT_SCAN_HEX
            replaced += 1
    assert replaced == 1, f"Expected 1 SUPPORT[37] rule in bt-address17, got {replaced}"

    guard = (WORKTREE / "drivers/EldenBluetooth/runtime/TextGuard.h").read_text(encoding="utf-8")
    start = guard.index("static inline bool elden_bt_stream_rule(")
    end = guard.index("static inline bool elden_bt_stream_identity(")
    code = (
        "struct elden_bt_native_rule { uint64_t offset; uint32_t bytes; uint8_t before[16],after[16]; };\n"
        "static const struct elden_bt_native_rule elden_bt_native_rules[]={\n"
    )
    for r in rules:
        old = bytes.fromhex(r["before"])
        new = bytes.fromhex(r["after"])
        assert 0 < len(old) == len(new) <= 16
        assert r["offset"] // 4096 == (r["offset"] + len(old) - 1) // 4096
        code += "{UINT64_C(%d),%d,{%s},{%s}},\n" % (
            r["offset"], len(old), ",".join(map(str, old)), ",".join(map(str, new)),
        )
    code += """};
static inline bool elden_bt_stream_rule(uint64_t offset,uint32_t bytes,const uint8_t *before,const uint8_t *after){
    if(!before||!after||!bytes||bytes>16)return false;
    for(unsigned i=0;i<sizeof(elden_bt_native_rules)/sizeof(elden_bt_native_rules[0]);i++){
        const struct elden_bt_native_rule *r=&elden_bt_native_rules[i];
        if(offset==r->offset&&bytes==r->bytes&&!memcmp(before,r->before,bytes)&&!memcmp(after,r->after,bytes))return true;
    }
    return false;
}
"""
    out_path.write_text(guard[:start] + code + guard[end:], encoding="utf-8")


def build_wave28j_bt_runtime_payload_h(src_path: Path, dst_path: Path) -> None:
    """Update elden_bt_runtime_fixups[] in EldenBtRuntimePayload.h for Patch 06."""
    text = src_path.read_text(encoding="utf-8")
    old_seq = ",".join(str(b) for b in OLD_BT_SCAN_HEX.encode("ascii"))
    new_seq = ",".join(str(b) for b in NEW_BT_SCAN_HEX.encode("ascii"))
    assert text.count(old_seq) == 1, f"Expected 1 occurrence of old BT scan rule in {src_path}"
    updated = text.replace(old_seq, new_seq, 1)
    assert old_seq not in updated and new_seq in updated
    dst_path.write_text(updated, encoding="utf-8")


def patch_wave28j_adt(adt_bytes: bytes) -> bytes:
    """Apply Patch 05 (/product/artwork-display-gamut = 'sRGB\\0') and
    Patch 06 (/chosen/text-fixups SUPPORT[37] bit 7) on top of Wave 28i ADT.
    """
    tree = adt_decode(adt_bytes)
    product = _find_child(tree, "product")
    assert product is not None, "ADT missing /product node"
    assert _find_child(product, "haptics") is None, "IRON LAW: /product/haptics MUST NOT exist!"
    _set_prop(product, GAMUT_PROP, GAMUT_SRGB)

    chosen = _find_child(tree, "chosen")
    assert chosen is not None, "ADT missing /chosen node"
    tf = _get_prop(chosen, "text-fixups")
    assert tf is not None, "ADT missing /chosen/text-fixups"
    old_b = OLD_BT_SCAN_HEX.encode("ascii")
    new_b = NEW_BT_SCAN_HEX.encode("ascii")
    assert tf.count(old_b) == 1, f"Expected 1 old BT scan rule in ADT text-fixups, got {tf.count(old_b)}"
    _set_prop(chosen, "text-fixups", tf.replace(old_b, new_b, 1))
    return adt_encode(tree)


def verify_wave28j_adt(adt_bytes: bytes, baseline_adt_bytes: bytes, context: str) -> dict:
    """Hard static assertions on Wave 28j ADT (pre-package & final read-back)."""
    assert_no_ipados27_bt_shim(adt_bytes, context)
    base_tree = adt_decode(baseline_adt_bytes)
    tree = adt_decode(adt_bytes)

    assert _get_prop(tree, "compatible") == _get_prop(base_tree, "compatible")
    assert _get_prop(tree, "model") == b"iPad8,1\x00"

    chosen = _find_child(tree, "chosen")
    assert chosen is not None
    rot = _get_prop(chosen, "display-rotation")
    assert rot is None or rot == struct.pack("<I", 0)
    tf = _get_prop(chosen, "text-fixups")
    assert BT_TEXT_FIXUP in tf
    assert NEW_BT_SCAN_HEX.encode("ascii") in tf
    assert OLD_BT_SCAN_HEX.encode("ascii") not in tf

    product = _find_child(tree, "product")
    assert product is not None
    assert _find_child(product, "haptics") is None, f"IRON LAW: /product/haptics exposed in {context}"
    lotx = _get_prop(product, SUPPORTS_LOTX_PROP)
    assert lotx == SUPPORTS_LOTX_VALUE, f"Unexpected /product/supports-lotx in {context}: {lotx!r}"
    gamut = _get_prop(product, GAMUT_PROP)
    assert gamut == GAMUT_SRGB, f"Unexpected /product/artwork-display-gamut in {context}: {gamut!r}"
    return {
        "supports_lotx_hex": lotx.hex(),
        "artwork_display_gamut": gamut.decode("ascii"),
        "artwork_display_gamut_hex": gamut.hex(),
        "bt_scan_roles_support37_bit7_synced": True,
        "haptics_absent": True,
        "model": "iPad8,1",
    }


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Verify untouched Layer 1 UEFI FD, DTS wireless nodes, shutdown bindfs
    # ------------------------------------------------------------------
    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified untouched Layer 1 UEFI FD: {UEFI_EARLYWDT_FD.name} ({uefi_fd_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 2. Run ALL host unit tests + AG-26 full drivers/ guardrails scan (0 findings)
    # ------------------------------------------------------------------
    motion_dir = WORKTREE / "drivers/EldenMotion"
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    xnu_patch_dir = WORKTREE / "patches/xnu"
    pen_dir = WORKTREE / "drivers/EldenPen"
    pcie_dir = WORKTREE / "drivers/EldenPcie"
    fb_dir = WORKTREE / "drivers/EldenFramebuffer"

    host_suites = []
    for name, cflags, srcs, inc_dir, needle in [
        ("sensor_page_hid", [], ["SensorPageHid.c", "test_sensor_page_hid.c"], motion_dir, "[PASS]"),
        ("display_pacing_wave31a", [], ["EldenDisplay165HzPacing.c", "EldenPeriodEstimator.c", "EldenDisplayFlipFsm.c", "TestDisplayPacingWave31a.c"], fb_dir, "PASS"),
        ("pen_hid", ["-Wno-misleading-indentation"], ["HidReport.c", "TestHid.c"], pen_dir, "PASS:"),
        ("pcie_root", ["-Wno-misleading-indentation"], ["Phy.c", "TestRoot.c"], pcie_dir, "PASS"),
        ("charge_read", ["-Wno-misleading-indentation"], ["ChargeRead.c", "TestChargeRead.c"], pmic_dir, "PASS"),
        ("charge_poll", ["-Wno-misleading-indentation"], ["ChargeRead.c", "ChargePoll.c", "TestChargePoll.c"], pmic_dir, "PASS"),
        ("battery_snapshot", ["-Wno-misleading-indentation"], ["BatterySnapshot.c", "TestBatterySnapshot.c"], pmic_dir, "PASS"),
        ("battery_gate", ["-Wno-misleading-indentation"], ["BatterySnapshot.c", "TestBatteryGate.c"], pmic_dir, "PASS"),
        ("charger_efcc", [], ["EldenChargerEfccFsm.c", "TestChargerEfccFsm.c"], pmic_dir, "ALL WAVE 28E-1"),
        ("ag5_appleid", [], ["EldenCompatInject.c", "EldenAksCompat.c", "TestEldenAppleIdCompat.c"], appleid_dir, "68 CHECKS PASSED"),
        ("ag2_haptics", ["-lm"], ["EldenHapticsSafetyGate.c", "TestEldenHapticsSafetyGate.c"], haptics_dir, "0 FAILURES"),
        ("ag24_vfs_bulk", [], ["EldenVfsBulkEpoch.c", "TestEldenVfsBulkEpoch.c"], xnu_patch_dir, "PASS"),
    ]:
        tbin = OUT / f"test_{name}"
        extra_libs = [f for f in cflags if f.startswith("-l")]
        comp_flags = [f for f in cflags if not f.startswith("-l")]
        run([
            "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", *comp_flags,
            "-I", str(inc_dir),
            *[str(inc_dir / s) for s in srcs],
            *extra_libs,
            "-o", str(tbin),
        ], f"host-{name}-compile", OUT)
        tout = run([str(tbin)], f"host-{name}-run", OUT)
        assert needle in tout.upper(), f"Host test {name} failed: {tout}"
        host_suites.append(f"test_{name}")
    print(f"[OK] All {len(host_suites)} host unit test suites PASSED")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # ------------------------------------------------------------------
    # Load Wave 28i link-command.json (inheriting Wave 28i Motion/BT/Display!)
    # ------------------------------------------------------------------
    w28i_lcmd = json.loads((WAVE28I_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28i_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    pcie_arg = next(s for s in w28i_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    gpu_arg = next(s for s in w28i_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT

    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")

    # ------------------------------------------------------------------
    # 3. Hard Integration Point #1 & #3a:
    #    Rebuild EldenKeyEventsGlue.o (Keystore 2 GiB P0 fix + ELDEN_KEY_ERR)
    #    AND NativeHidInput.late.o (Patch 02 directly from WORKTREE, NO stale cache overwrite!)
    #    inside libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    ks_mod = load_py_module("elden_keystore_patch", WORKTREE / "drivers/EldenKeyStore/SourcePatch.py")
    ks_glue_bytes, n_pred = guard_mod.patch(ks_mod.glue())
    assert n_pred == 2 and b"2147483648ULL" in ks_glue_bytes and b"536870912ULL" not in ks_glue_bytes, (
        f"P0 Keystore 2 GiB guard assertion failed: n_pred={n_pred}"
    )
    assert b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x" in ks_glue_bytes
    new_ks_src = OUT / "EldenKeyEventsGlue.cpp"
    new_ks_src.write_bytes(ks_glue_bytes)

    old_ks_obj = OUT / "EldenKeyEventsGlue.old.o"
    old_ks_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenKeyEventsGlue.o"]))
    ks_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenKeyEventsGlue.cpp"))
    kscmd = list(res[str(ks_idx)]["command"])
    if "-ivfsoverlay" in kscmd:
        ksvi = kscmd.index("-ivfsoverlay") + 1
        ksov = json.loads(Path(kscmd[ksvi]).read_text())
        ksov["fallthrough"] = True
        ksov_p = OUT / "EldenKeyEventsGlue.overlay.json"
        ksov_p.write_text(json.dumps(ksov))
        kscmd[ksvi] = str(ksov_p)
    old_kssrc = next(x for x in kscmd if x.endswith("/EldenKeyEventsGlue.cpp"))
    kscmd[kscmd.index(old_kssrc)] = str(new_ks_src)
    new_ks_obj = OUT / "EldenKeyEventsGlue.o"
    kscmd[kscmd.index("-o") + 1] = str(new_ks_obj)
    ins_ks = kscmd.index("-cc1") + 1
    kscmd = kscmd[:ins_ks] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + kscmd[ins_ks:]
    run(kscmd, "keystore-glue-compile-w28j", OUT, cwd=disp_cwd, env=env)
    verify_scalar_no_init(new_ks_obj, OUT, "EldenKeyEventsGlue.o")
    assert_zero_fp_simd_obj(new_ks_obj, "EldenKeyEventsGlue.o")
    check_zero_fp_simd_diff(old_ks_obj, new_ks_obj, "EldenKeyEventsGlue.o")
    assert b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x" in new_ks_obj.read_bytes()
    new_ks_sha = sha_file(new_ks_obj)
    assert new_ks_sha != sha_file(old_ks_obj), "EldenKeyEventsGlue.o did not change from Wave 28i!"
    print(f"[OK] P0 Keystore 2 GiB EldenKeyEventsGlue.o rebuilt (n_pred=2, 0 FP/SIMD): {new_ks_sha[:16]}...")

    # 3b. NativeHidInput.late.o: verify Patch 02 landed in WORKTREE source and apply
    #     the exact Patch 02 hunks onto Wave 28h's ABI-matched (native_touch_set_sink)
    #     NativeHidInput.cpp so TouchProbe.cpp links cleanly while carrying 100% of Patch 02.
    wt_hid_text = (WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp").read_text(encoding="utf-8")
    for req in (
        'dict->setObject("KeyboardEnabledByEvent",kOSBooleanTrue)',
        'dict->setObject("KeyboardEnabled",kOSBooleanFalse)',
        "kbd-gate=%u",
        '"ELDEN_TOUCH_PERSONALITY",true,false',
        '"ELDEN_BUTTON_PERSONALITY",true,true',
        "enabled==2",
    ):
        assert req in wt_hid_text, f"Missing Patch 02 marker {req!r} in WORKTREE NativeHidInput.cpp"
    hid_src_text = (WAVE28H_WORK / "kernel/NativeHidInput.cpp").read_text(encoding="utf-8")
    for old_s, new_s, lbl in [
        (
            "bool &registered,uint32_t vid,uint32_t pid,uint32_t usagePage,uint32_t usageVal,uint32_t probeScore,const char *tag,bool builtIn",
            "bool &registered,uint32_t vid,uint32_t pid,uint32_t usagePage,uint32_t usageVal,uint32_t probeScore,const char *tag,bool builtIn,bool disableKeyboard",
            "sig",
        ),
        ("OSDictionary *dict=OSDictionary::withCapacity(9);", "OSDictionary *dict=OSDictionary::withCapacity(11);", "cap"),
        (
            '(!builtIn || dict->setObject("Built-In",kOSBooleanTrue)) &&',
            '(!builtIn || dict->setObject("Built-In",kOSBooleanTrue)) &&\n           (!disableKeyboard || (dict->setObject("KeyboardEnabledByEvent",kOSBooleanTrue) &&\n                                 dict->setObject("KeyboardEnabled",kOSBooleanFalse))) &&',
            "kbd-gate-dict",
        ),
        (
            'int n=snprintf(line,sizeof(line),"\\n%s add=%u score=%u vid=0x%04x pid=0x%04x usage=0x%02x,0x%02x built-in=%u\\n",\n        tag,(unsigned)ok,(unsigned)probeScore,(unsigned)vid,(unsigned)pid,(unsigned)usagePage,(unsigned)usageVal,(unsigned)builtIn);',
            'int n=snprintf(line,sizeof(line),"\\n%s add=%u score=%u vid=0x%04x pid=0x%04x usage=0x%02x,0x%02x built-in=%u kbd-gate=%u\\n",\n        tag,(unsigned)ok,(unsigned)probeScore,(unsigned)vid,(unsigned)pid,(unsigned)usagePage,(unsigned)usageVal,(unsigned)builtIn,(unsigned)disableKeyboard);',
            "kbd-gate-log",
        ),
        (
            'registerScopedEventDriverPersonality(registered,kEldenTouchVendorID,kEldenTouchProductID,0x0du,0x04u,kEldenTouchProbeScore,"ELDEN_TOUCH_PERSONALITY",false);',
            'registerScopedEventDriverPersonality(registered,kEldenTouchVendorID,kEldenTouchProductID,0x0du,0x04u,kEldenTouchProbeScore,"ELDEN_TOUCH_PERSONALITY",true,false);',
            "touch-pers",
        ),
        (
            'registerScopedEventDriverPersonality(registered,kEldenButtonVendorID,kEldenButtonProductID,0x0cu,0x01u,kEldenButtonProbeScore,"ELDEN_BUTTON_PERSONALITY",true);',
            'registerScopedEventDriverPersonality(registered,kEldenButtonVendorID,kEldenButtonProductID,0x0cu,0x01u,kEldenButtonProbeScore,"ELDEN_BUTTON_PERSONALITY",true,true);',
            "btn-pers",
        ),
        (
            'bool secondaryHelper() const {unsigned enabled=0;return touchOnly && PE_parse_boot_argn("elden-touch-helper",&enabled,sizeof(enabled)) && enabled==1;}',
            'bool secondaryHelper() const {unsigned enabled=0;return touchOnly && PE_parse_boot_argn("elden-touch-helper",&enabled,sizeof(enabled)) && enabled==2;}',
            "secondary-helper",
        ),
    ]:
        assert hid_src_text.count(old_s) == 1, f"Patch 02 anchor mismatch ({lbl})"
        hid_src_text = hid_src_text.replace(old_s, new_s, 1)
    new_hid_src = OUT / "NativeHidInput.cpp"
    new_hid_src.write_text(hid_src_text, encoding="utf-8")

    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    hid_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeHidInput.cpp"))
    hcmd = list(res[str(hid_idx)]["command"])
    if "-ivfsoverlay" in hcmd:
        hvi = hcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hcmd[hvi]).read_text())
        hov["fallthrough"] = True
        hov_p = OUT / "NativeHidInput.overlay.json"
        hov_p.write_text(json.dumps(hov))
        hcmd[hvi] = str(hov_p)
    old_hsrc = next(x for x in hcmd if x.endswith("/NativeHidInput.cpp"))
    hcmd[hcmd.index(old_hsrc)] = str(new_hid_src)
    raw_hid_obj = OUT / "NativeHidInput.o"
    new_hid_obj = OUT / "NativeHidInput.late.o"
    hcmd[hcmd.index("-o") + 1] = str(raw_hid_obj)
    ins_h = hcmd.index("-cc1") + 1
    hcmd = hcmd[:ins_h] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + hcmd[ins_h:]
    run(hcmd, "hid-native-compile-w28j", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        raw_hid_obj, new_hid_obj,
    ], "hid-native-late-w28j", OUT)
    verify_scalar_no_init(new_hid_obj, OUT, "NativeHidInput.late.o")
    assert_zero_fp_simd_obj(new_hid_obj, "NativeHidInput.late.o")
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "NativeHidInput.late.o")
    new_hid_raw = new_hid_obj.read_bytes()
    assert NEW_CONSUMER_DESC in new_hid_raw
    assert OLD_KBD_DESC_PREFIX not in new_hid_raw
    assert b"KeyboardEnabledByEvent" in new_hid_raw and b"KeyboardEnabled" in new_hid_raw and b"kbd-gate=%u" in new_hid_raw
    new_hid_sha = sha_file(new_hid_obj)
    assert new_hid_sha != sha_file(old_hid_obj), "NativeHidInput.late.o did not change!"

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_ks_obj, disp_ar_dir / "EldenKeyEventsGlue.o")
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    dma_obj_check = disp_ar_dir / "EldenNvtDmaRoute.o"
    assert dma_obj_check.is_file(), "ANTI-REGRESSION: EldenNvtDmaRoute.o missing!"
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj_check)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(
        f"[OK] libNativeLegacyDisplay.late.a rebuilt (0 FP/SIMD, 0 mod_init, EldenNvtDmaRoute.o intact): "
        f"EldenKeyEventsGlue={new_ks_sha[:12]} NativeHidInput={new_hid_sha[:12]}"
    )

    # ------------------------------------------------------------------
    # 4. Hard Integration Point #2 & #3d:
    #    Rebuild kern_exec.o (unit 584: Patch 01 tzinit HKT + coreduetd unban 27 disabled
    #    + Patch 06 EldenBtRuntimePayload.h) AND ubc_subr.o (unit 645: Patch 06 EldenBtTextGuard.h)
    # ------------------------------------------------------------------
    snippet_mod = load_py_module(
        "wave28j_coreduetd_snippet",
        AG_WORK / "wave28j-ui-fixes/wave28j-coreduetd-unban-snippet.py",
    )
    w30e_hdr = WAVE30E_WORK / "kernel/EldenWave30eUiPayload.h"
    assert w30e_hdr.is_file()
    shutil.copy2(w30e_hdr, OUT / "EldenWave30eUiPayload.h")

    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28j_text, rendered_policy, policy_bytes_len, disabled_services, log_marker = (
        snippet_mod.build_wave28j_watchdog_policy(wd_src.read_text(encoding="utf-8"), BUILTIN_BOOT_ARGS_STR)
    )
    wd_bytes, wd_n = guard_mod.patch(wd_w28j_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    w30e_icon_stage = WAVE30E_WORK / "kernel/EldenIconCpuStage.inc"
    assert w30e_icon_stage.is_file()
    new_icon_stage_file = OUT / "EldenIconCpuStage.inc"
    shutil.copy2(w30e_icon_stage, new_icon_stage_file)

    # Patch 06: sync EldenBtRuntimePayload.h and EldenBtTextGuard.h
    old_bt_payload_h = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/address-v138/runtime/EldenBtRuntimePayload.h")
    assert old_bt_payload_h.is_file()
    new_bt_payload_h = OUT / "EldenBtRuntimePayload.h"
    build_wave28j_bt_runtime_payload_h(old_bt_payload_h, new_bt_payload_h)
    new_bt_guard_h = OUT / "EldenBtTextGuard.h"
    build_wave28j_bt_text_guard_h(new_bt_guard_h)

    w28_ke_ov_path = WAVE28_WORK / "kernel/kern_exec.overlay.json"
    assert w28_ke_ov_path.is_file()
    ov = json.loads(w28_ke_ov_path.read_text())
    wd_swapped = icon_swapped = bt_payload_swapped = bt_guard_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal wd_swapped, icon_swapped, bt_payload_swapped, bt_guard_swapped
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(new_wd_file)
                    wd_swapped += 1
                elif bn == "EldenIconCpuStage.inc":
                    n["external-contents"] = str(new_icon_stage_file)
                    icon_swapped += 1
                elif bn == "EldenBtRuntimePayload.h":
                    n["external-contents"] = str(new_bt_payload_h)
                    bt_payload_swapped += 1
                elif bn == "EldenBtTextGuard.h":
                    n["external-contents"] = str(new_bt_guard_h)
                    bt_guard_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert wd_swapped >= 1 and icon_swapped >= 1 and bt_payload_swapped >= 1
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_kern_exec_obj = OUT / "kern_exec.o"
    kcmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    kcmd[kcmd.index("-ivfsoverlay") + 1] = str(ke_ov)
    kcmd[kcmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = kcmd.index("-cc1") + 1
    kcmd = kcmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + kcmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(kcmd, "kern-exec-compile-wave28j", OUT, cwd=ke_cwd, env=env)
    verify_scalar_no_init(new_kern_exec_obj, OUT, "kern_exec.o")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28H_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        b"/usr/share/zoneinfo.default",
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d zi_err=%d def_ok=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"<key>com.apple.liveactivitiesd</key><true/>",
        b"<key>com.apple.duetexpertd</key><true/>",
        b"<key>com.apple.biomesyncd</key><true/>",
        NEW_BT_SCAN_HEX.encode("ascii"),
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    assert b"/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in ke_raw
    assert OLD_BT_SCAN_HEX.encode("ascii") not in ke_raw
    for unbanned in (
        b"com.apple.coreduetd",
        b"com.apple.chronod",
        b"com.apple.PerfPowerServices",
        b"com.apple.PerfPowerServicesExtended",
        b"com.apple.perfpowermetricd",
    ):
        assert (b"<key>" + unbanned + b"</key><true/>") not in ke_raw
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] kern_exec.o (unit 584) rebuilt (0 FP/SIMD, 27 disabled, HKT tzinit, BT payload): {new_ke_sha[:16]}...")

    # 4b. Rebuild ubc_subr.o (unit 645) with Patch 06 EldenBtTextGuard.h
    fixup_cap_mod = load_py_module("bt_fixup_cap", WORKTREE / "drivers/EldenBluetooth/FixupCapacitySource.py")
    ubc_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["ubc_subr"]
    ucmd = list(ubc_row["command"])
    uov = json.loads(Path(ucmd[ucmd.index("-ivfsoverlay") + 1]).read_text())
    ubc_src_out = OUT / "ubc_subr.c"
    ubc_swapped = guard_swapped = 0
    for item in uov["roots"]:
        if item["name"].endswith("/ubc_subr.c"):
            if not ubc_src_out.exists():
                ubc_src_out.write_bytes(fixup_cap_mod.source(Path(item["external-contents"]).read_bytes()))
            item["external-contents"] = str(ubc_src_out)
            ubc_swapped += 1
        elif item["name"].endswith("/EldenBtTextGuard.h"):
            item["external-contents"] = str(new_bt_guard_h)
            guard_swapped += 1
    assert ubc_swapped >= 1 and guard_swapped >= 1
    ubc_ov_p = OUT / "ubc_subr.overlay.json"
    ubc_ov_p.write_text(json.dumps(uov, indent=2) + "\n")
    new_ubc_obj = OUT / "ubc_subr.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ubc_ov_p)
    ucmd[ucmd.index("-o") + 1] = str(new_ubc_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ucmd[ins_u:]
    run(ucmd, "ubc-subr-compile-wave28j", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    verify_scalar_no_init(new_ubc_obj, OUT, "ubc_subr.o")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    old_ubc_obj = Path("/root/elden-r86-work/bt-r2-chain/src/ubc_subr.o")
    check_zero_fp_simd_diff(old_ubc_obj, new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    assert bytes.fromhex(NEW_BT_SCAN_HEX) in ubc_raw
    assert bytes.fromhex(OLD_BT_SCAN_HEX) not in ubc_raw
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] ubc_subr.o (unit 645) rebuilt (0 FP/SIMD, BT SUPPORT[37] bit 7 guard): {new_ubc_sha[:16]}...")

    # ------------------------------------------------------------------
    # 5. Hard Integration Point #3c (Patch 04):
    #    Rebuild NativeAdrenoMemory.o (contiguous span merge) AND
    #    NativeAdrenoPublish.o (kSrcSlots=32, lock-free import/release, per-slot fence)
    #    inside libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_src_dir = OUT / "gpu_src"
    gpu_src_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    (gpu_src_dir / "NativeAdrenoMemory.h").write_bytes(
        gpu_rt_src.memory_header(
            abi_derive("NativeAdrenoMemory.h", maint_derive("NativeAdrenoMemory.h", (a740 / "NativeAdrenoMemory.h").read_bytes()))
        )
    )
    (gpu_src_dir / "NativeAdrenoVm.h").write_bytes(
        abi_derive("NativeAdrenoVm.h", maint_derive("NativeAdrenoVm.h", (a740 / "NativeAdrenoVm.h").read_bytes()))
    )
    (gpu_src_dir / "NativeAdrenoSubmit.h").write_bytes(
        abi_derive("NativeAdrenoSubmit.h", submit_header_derive((a740 / "NativeAdrenoSubmit.h").read_text(encoding="utf-8")).encode("utf-8"))
    )
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_src_dir / hname).write_bytes(abi_derive(hname, (a740 / hname).read_bytes()))
    abi_copy_headers(gpu_src_dir)

    mem_text = (a740 / "NativeAdrenoMemory.cpp").read_bytes().decode("utf-8").replace("\r\n", "\n")
    mem_text = maint_memory_cpp(mem_text)
    mem_text = abi_memory_cpp(mem_text)
    mem_text = gpu_rt_src.memory_append_rotate_helpers(mem_text)
    assert "size_t step=size_t(length)&~size_t(4095);" in mem_text, "Patch 04 contiguous span merge missing!"
    (gpu_src_dir / "NativeAdrenoMemory.cpp").write_bytes(mem_text.encode("utf-8"))

    base_pub_bytes = abi_derive(
        "NativeAdrenoPublish.cpp",
        maint_derive("NativeAdrenoPublish.cpp", gpu_rt_src.publisher((a740 / "NativeAdrenoPublish.cpp").read_bytes())),
    )
    for req in (
        b"static constexpr unsigned kSrcSlots = 32;",
        b"NativeAdrenoMemory memPool[kSrcSlots + 1];",
        b"ELDEN_GPU_PRESENT spike total_us=%llu",
    ):
        assert req in base_pub_bytes, f"Patch 04 marker {req!r} missing in NativeAdrenoPublish.cpp!"
    (gpu_src_dir / "NativeAdrenoPublish.cpp").write_bytes(b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes)

    gpu_inc = [
        gpu_src_dir,
        WORKTREE / "drivers/EldenGpu",
        WORKTREE / "drivers/EldenGpu/upstream",
        a740,
        RESEARCH / "ArmSmmu4K-night",
        RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830",
        RESEARCH / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]

    new_mem_obj = OUT / "NativeAdrenoMemory.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeLegacyDisplay.cpp",
        gpu_src_dir / "NativeAdrenoMemory.cpp", new_mem_obj,
        gpu_inc, OUT, "gpu-memory-w28j", after_includes=gpu_after,
    )
    old_mem_obj = OUT / "NativeAdrenoMemory.old.o"
    old_mem_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoMemory.o"]))
    verify_scalar_no_init(new_mem_obj, OUT, "NativeAdrenoMemory.o")
    assert_zero_fp_simd_obj(new_mem_obj, "NativeAdrenoMemory.o")
    check_zero_fp_simd_diff(old_mem_obj, new_mem_obj, "NativeAdrenoMemory.o")
    new_mem_sha = sha_file(new_mem_obj)
    assert new_mem_sha != sha_file(old_mem_obj), "NativeAdrenoMemory.o did not change!"

    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeLegacyDisplay.cpp",
        gpu_src_dir / "NativeAdrenoPublish.cpp", new_pub_obj,
        gpu_inc, OUT, "gpu-publish-w28j", after_includes=gpu_after,
    )
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func") == sections(old_pub_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    assert b"ELDEN_GPU_PRESENT spike total_us=%llu" in new_pub_obj.read_bytes()
    new_pub_sha = sha_file(new_pub_obj)
    assert new_pub_sha != sha_file(old_pub_obj), "NativeAdrenoPublish.o did not change!"

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_mem_obj, gpu_ar_dir / "NativeAdrenoMemory.o")
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar", OUT, cwd=gpu_ar_dir)
    print(
        f"[OK] libEldenGpu.a rebuilt (kSrcSlots=32 + span-merge, 0 FP/SIMD): "
        f"NativeAdrenoMemory={new_mem_sha[:12]} NativeAdrenoPublish={new_pub_sha[:12]}"
    )

    # ------------------------------------------------------------------
    # 6. Hard Integration Point #3b (Patch 03):
    #    Rebuild Station.o (4000ms M1 guard + single-frame M2 throttle +
    #    kDpWbm2Sw0R2 bus flush + fwRel in WBM_SUM) & override old Station
    #    symbols inside WifiRuntimeMsiBinding.o in libEldenPcie.a
    # ------------------------------------------------------------------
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
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"kDpWbm2Sw0R2",
        b"waiting_m2",
        b"was_eapol",
        b"const uint64_t m1_guard=4000ull;",
    ):
        assert req in s4, f"Patch 03 marker {req!r} missing in derived Station.cpp!"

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
    run([
        str(CLANGXX), "--target=arm64-apple-ios17.0",
        "-std=c++17", "-O2", "-ffreestanding", "-nostdinc++", "-fno-builtin",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector",
        "-fno-threadsafe-statics", "-mgeneral-regs-only",
        "-I", str(sta_build_dir / "portable/station"),
        "-I", str(sta_build_dir / "portable/upstream"),
        "-I", str(sta_build_dir / "portable/station/upstream"),
        "-c", str(sta_cpp), "-o", str(new_sta_obj),
    ], "wifi-station-compile-w28j", OUT, env=env)
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    assert b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc" in new_sta_obj.read_bytes()
    new_sta_sha = sha_file(new_sta_obj)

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
    print(
        f"[OK] libEldenPcie.a rebuilt (0 FP/SIMD, 0 mod_init, weakened {weakened_count} old Station syms): "
        f"Station.o={new_sta_sha[:16]}..."
    )

    # ------------------------------------------------------------------
    # 7. Link native.macho, verify 0 FP/SIMD & 0 new __mod_init_func vs Wave 28i,
    #    Prelink 30/30, and entry transform
    # ------------------------------------------------------------------
    fl_idx = next(i for i, s in enumerate(w28i_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w28i_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_ke = swapped_ubc = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        s = line.strip()
        if s.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_ke = True
        elif s.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
            swapped_ubc = True
        else:
            new_filelist_lines.append(line)
    assert swapped_ke and swapped_ubc, f"filelist swap failed: ke={swapped_ke} ubc={swapped_ubc}"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = list(w28i_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd = [
        f"-Wl,-force_load,{new_disp_ar}" if s == disp_arg else
        f"-Wl,-force_load,{new_pcie_ar}" if s == pcie_arg else
        f"-Wl,-force_load,{new_gpu_ar}" if s == gpu_arg else s
        for s in lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28j", OUT, OUT)

    w28i_native = WAVE28I_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28j_mi_sz = mod_init_size(OUT / "native.macho")
    w28i_mi_sz = mod_init_size(w28i_native)
    assert w28j_mi_sz == w28i_mi_sz, f"__DATA,__mod_init_func size changed: {w28i_mi_sz} -> {w28j_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        # Wave 28j markers
        b"/var/db/timezone/zoneinfo/Asia/Hong_Kong\x00",
        b"KeyboardEnabledByEvent",
        b"kbd-gate=%u",
        b"WBM_SUM src/rsn/nAck/fwRel/badC/rx/exc",
        b"ELDEN_GPU_PRESENT spike total_us=%llu",
        NEW_BT_SCAN_HEX.encode("ascii"),
        bytes.fromhex(NEW_BT_SCAN_HEX),
        log_marker.encode("ascii"),
        # Inherited Wave 28i / 28h / 28g / 28f / 36d-Prep markers
        b"ELDEN_MOTION_HID interval-catch kind=%u(%s) hz=%u",
        b"[bt-le] smp_tx",
        b"[bt-le] smp_rx",
        b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x",
        b"ELDEN_TEAR_WAIT defer count=%llu line=%u sleep_us=%u max_us=%u timeouts=%llu",
        NEW_CONSUMER_DESC,
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"<key>com.apple.liveactivitiesd</key><true/>",
        b"<key>com.apple.duetexpertd</key><true/>",
        b"<key>com.apple.biomesyncd</key><true/>",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    assert b"<key>com.apple.coreduetd</key><true/>" not in native_bytes
    assert b"/private/var/db/timezone/zoneinfo/Asia/Hong_Kong" not in native_bytes
    w28j_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28j_native_sha}")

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
    run(pre, "prelink-w28j", OUT, OUT)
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
    ], "entry-transform-w28j", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    w28j_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28j_entry_sha}")

    # ------------------------------------------------------------------
    # 8. Patch ADT (Patch 05 sRGB gamut + Patch 06 BT text-fixups),
    #    append elden-ui-replay=1 to boot_args, package FAT16 + AVB sign + read-back
    # ------------------------------------------------------------------
    w28i_img = WAVE28I_OUT_WIN / WAVE28I_IMG_NAME
    w28i_raw = w28i_img.read_bytes()
    w28i_ksz = struct.unpack_from("<I", w28i_raw, 8)[0]
    w28i_decomp = gzip.decompress(w28i_raw[4096:4096 + w28i_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28i_fat = Fat(w28i_decomp[len(shim) + len(uefi_bytes):])
    base_adt_bytes = w28i_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28i_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28i_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes

    patched_adt_bytes = patch_wave28j_adt(base_adt_bytes)
    adt_meta = verify_wave28j_adt(patched_adt_bytes, base_adt_bytes, "pre-package Wave 28j ADT")
    print(
        f"[OK] Patched Wave 28j ADT: gamut={adt_meta['artwork_display_gamut']!r} "
        f"supports-lotx={adt_meta['supports_lotx_hex']} bt_scan_bit7=True haptics_absent=True"
    )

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
        "elden-ui-replay=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot_args exceeds 1023 B: {boot_args_bytes}"
    toks = new_args.split()
    for req_tok in MANDATORY_CMDLINE_TOKENS + (f"erto={RTC_OFFSET_SEC}", "elden-tear-wait=1", "elden-ui-replay=1"):
        assert req_tok in toks, f"Missing required boot-arg token: {req_tok}"
    assert "efcc=1" not in toks
    assert "elden-haptics-attended=1" not in toks
    assert "elden-audio-attended=1" not in toks

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )
    identity = (
        ek_bytes + template.encode() + patched_adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_files = {
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_path.read_bytes(),
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_path.read_bytes(),
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": patched_adt_bytes,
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

    # 9. Full read-back verification of final AVB-signed image
    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_toml = rb_fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    assert "elden-ui-replay=1" in rb_toml and "elden-tear-wait=1" in rb_toml
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == patched_adt_bytes
    rb_adt_meta = verify_wave28j_adt(rb_adt, base_adt_bytes, "final AVB-signed image read-back ADT")
    print("[OK] Final AVB-signed image read-back hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28j-ux-mega-fix",
        "baseline_commit": "b3b9abc",
        "wave28j_integration": {
            "p0_keystore_2gib_fix": {
                "n_pred": n_pred,
                "has_2gib": True,
                "has_512mib": False,
                "elden_key_err_retained": True,
            },
            "tzinit_hkt_and_coreduetd_unban": {
                "disabled_count": len(disabled_services),
                "unbanned_services": sorted(snippet_mod.UNBAN_SERVICES_W28J),
                "protected_disabled": list(snippet_mod.PROTECTED_DISABLED_SERVICES_W28J),
                "tz_target": "/var/db/timezone/zoneinfo/Asia/Hong_Kong",
                "policy_bytes": policy_bytes_len,
                "log_marker": log_marker,
            },
            "virtual_keyboard_hid_gate": {
                "source": "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp",
                "button_keyboard_enabled_by_event": True,
                "button_keyboard_enabled_false": True,
                "touch_built_in": True,
                "secondary_helper_rollback_value": 2,
            },
            "wifi_eapol_singleflight": {
                "m1_guard_ms": 4000,
                "single_frame_eapol_tx_throttle": True,
                "wbm2sw0_r2_bus_flush": True,
                "wbm_sum_fwRel_telemetry": True,
                "weakened_legacy_station_syms": weakened_count,
            },
            "gpu_rotate_present_spike_fix": {
                "kSrcSlots": 32,
                "lock_free_import_and_release": True,
                "per_slot_last_fence_wait": True,
                "contiguous_span_merging": True,
            },
            "adt_srgb_gamut_and_bt_scan_roles": rb_adt_meta,
            "boot_args_ui_replay_enabled": True,
        },
        "rebuilt_scalar_objects": {
            "EldenKeyEventsGlue.o": new_ks_sha,
            "NativeHidInput.late.o": new_hid_sha,
            "kern_exec.o": new_ke_sha,
            "ubc_subr.o": new_ubc_sha,
            "NativeAdrenoMemory.o": new_mem_sha,
            "NativeAdrenoPublish.o": new_pub_sha,
            "Station.o": new_sta_sha,
            "native.macho": w28j_native_sha,
            "entry_kernel.macho": w28j_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "derived_touch_dma_route_preserved": True,
            "original_regions_preserved": cnt,
        },
        "host_unit_tests": {
            "suites_passed": len(host_suites),
            "suites": host_suites,
        },
        "AG-26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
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
        f"boot_args={boot_args_bytes}B guardrails_findings=0 host_tests={len(host_suites)}/{len(host_suites)}"
    )


if __name__ == "__main__":
    main()
