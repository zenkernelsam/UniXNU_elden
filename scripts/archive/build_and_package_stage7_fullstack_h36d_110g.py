#!/usr/bin/env python3
"""Build, verify, prelink 30/30, repack NGPUADD2 (W51-S37 + G14-R1 elden-appregd +
G14-R6/E12 elden-laninstalld + Iris VPU 3.5 vpu35_4v.mbn + G14-R2 bench-s29),
and AVB-sign [H35e]-110g (H35e power hardening: low-SOC/short-edge single-port PD, efcc vs charge-control mutual-exclusion arbiter, fail-safe 13A+SET28=1 restore, BatteryRuntime diag; reusing W51-S37c + H35d kernel fixes) in WSL Ubuntu-22.04.
"""
import copy
import gzip
import plistlib
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import zlib

AGY_WT = pathlib.Path('/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden')
MAIN_REPO = pathlib.Path('/mnt/d/Desktop/Git/UniXNU_elden')
PEN_PATCH_DIR = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work/wave38-patches/01-apple-pencil-mode')
sys.path[:0] = [
    str(AGY_WT / 'scripts'),
    str(AGY_WT / 'tools'),
    str(AGY_WT / 'tools/device'),
    str(AGY_WT / 'tools/legacy-workbench'),
    str(MAIN_REPO / 'drivers/EldenGpu'),
    str(PEN_PATCH_DIR),
    str(MAIN_REPO / 'scripts'),
]

from build_and_package_stage7_fullstack_wave42s1 import (
    compile_xnu_job, run, CLANG, LLVM_AR, LLVM_BIN, PRELINK_TOOL, ORIG_KC, STAGE6,
    CLEAN_BT_BASE, BASE_NATIVE, MACRO_PREFIX_FLAGS, patch_vfs_overlay, XNU_BSD_CWD, XNU_OSFMK_CWD,
)
from link_v91_kernel import verify_original_executables
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import assert_zero_fp_simd_obj
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import mod_init_size
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes
from avb_guard import check_image, metadata as avb_metadata
from boot_formats import Fat
import NativeHidInputPen80B
import Phase15LaunchSource as p15
from h36b_launchd_policy import apply_h36b_launchd_policy, NEARBYD_KEY, PROTECTED_DAEMONS, BACKBOARDD_KEY, SPRINGBOARD_KEY, BACKBOARDD_EDR_ENV, SPRINGBOARD_EDR_ENV
from build_and_package_stage7_fullstack_wave47s3 import extract_macho_private_wifi_headers, obj_defined_symbols

LLVM_NM = LLVM_BIN / 'llvm-nm'
LLVM_OBJCOPY = LLVM_BIN / 'llvm-objcopy'
CLANGXX = LLVM_BIN / 'clang++'

WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h36d-110g')
H18E_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h18e-110g')
H16S = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h16-super')
H17_XMAS = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h17-xmas')
H18C = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h18c-fix')
H18D_110G = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h18d-110g')
H24_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h24-110g')
H26_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h26-110g')
H28_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h28-110g')
H28B_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h28b-110g')
W37 = pathlib.Path('/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave37s1-human-feedback')
W46S1 = pathlib.Path('/root/elden-r86-work/stage7-fullstack-wave46s1')
W52S5B_WORK = pathlib.Path('/root/elden-r86-work/stage7-fullstack-wave52s5b')
W3_WAKE_AR = pathlib.Path('/root/elden-r86-work/stage5-w3-chain/r4c/kernel/libEldenWake.a')
H28B_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h28b-110g')
H32_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h32-110g')
H33B_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33b-110g')
H35_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35-110g')
H35C_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35c-110g')
H35D_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35d-110g')
OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h36d-110g')
VPU35_FW = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work/wave52-s1-iris-vpu35-audit/firmware/vpu35_4v.mbn')
INPUTS = pathlib.Path('/root/elden-r86-inputs')
REPO_WSL = pathlib.Path('/root/elden-r86-work/UniXNU_elden')
RESEARCH_PIANO = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/research/UniXNU-xiaomipad8pro-lenzhang')

W51S35_BIN = H35D_OUT / 'metal/NativeAdrenoMetalV2_w51s37c.bundle/NativeAdrenoMetalV2'
W51S35_CR = H35D_OUT / 'metal/NativeAdrenoMetalV2_w51s37c.bundle/_CodeSignature/CodeResources'
W51S35_SUMMARY = H35D_OUT / 'metal/summary.json'
APPREGD_BIN = H35C_OUT / 'appregd/elden-appregd'
APPREGD_EXPECTED_SHA256 = '3a372ad2c79199053192ef10d2e36f5a5a15117de386f944fa0446a6f27f19fc'
APPREGD_EXPECTED_CDHASH_HEX = 'cb82e489369176932f6a1c67b5a1cb9da7e9f4e1'
H35F_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35f-110g')
LANINSTALLD_BIN = H35F_OUT / 'landiagd/elden-laninstalld'
LANINSTALLD_EXPECTED_SHA256 = '5609e32e7c3426629191cebde0597d897eac5ca778fc4fa8b516ddd97beaa2b6'
LANINSTALLD_EXPECTED_CDHASH_HEX = 'bb29bd0b0ba6bb22bbe095db378c5fc8a0942252'
OLD_LANINSTALLD_CDHASH = bytes.fromhex('9a1de7a1cec1ad1770a774cb720f8faa59c08408')
LAUNCHD_SIGN_IDENT = 'org.unixnu.elden.p2.wireless.launchd-cache'
LANINSTALLD_JOB_KEY = '/System/Library/LaunchDaemons/org.unixnu.elden.laninstalld.plist'
LANINSTALLD_PLIST = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
    '<plist version="1.0">\n'
    '<dict>\n'
    '\t<key>Label</key>\n'
    '\t<string>org.unixnu.elden.laninstalld</string>\n'
    '\t<key>ProcessType</key>\n'
    '\t<string>Background</string>\n'
    '\t<key>ProgramArguments</key>\n'
    '\t<array>\n'
    '\t\t<string>/usr/libexec/elden-laninstalld</string>\n'
    '\t</array>\n'
    '\t<key>RunAtLoad</key>\n'
    '\t<true/>\n'
    '\t<key>KeepAlive</key>\n'
    '\t<true/>\n'
    '\t<key>ThrottleInterval</key>\n'
    '\t<integer>5</integer>\n'
    '\t<key>UserName</key>\n'
    '\t<string>root</string>\n'
    '</dict>\n'
    '</plist>\n'
).encode('utf-8')
BENCH_BIN = H35_OUT / 'bench/elden-gpu-bench-s29'
BENCH_EXPECTED_SHA256 = 'fbfc0dd7b050e71157abeb826a4a73976fd73e76d6d27d307ae1c456128d884b'
BENCH_EXPECTED_CDHASH_HEX = 'c5e7da1670995cd3091fc627fb695562adb90d74'

H28B_IMG = H28B_OUT / 'boot-signed-h28b-110g-120hz-pen.img'
H28B_BENCH_IMG = H28B_OUT / 'boot-signed-h28b-110g-120hz-pixreg-bench.img'
H28B_MANIFEST = json.loads((H28B_OUT / 'manifest-h28b-110g.json').read_text('utf-8'))

OLD_METAL_CDHASH = bytes.fromhex(H28B_MANIFEST['metal_cdhash'])
S35_META = json.loads(W51S35_SUMMARY.read_text('utf-8'))
NEW_METAL_CDHASH = bytes.fromhex(S35_META['cdhash'])
EXPECTED_LAUNCHD_CDHASH = bytes.fromhex(H28B_MANIFEST['launchd_cdhash'])
OLD_APPREGD_CDHASH = bytes.fromhex(H28B_MANIFEST['appregd_cdhash'])
NEW_APPREGD_CDHASH = bytes.fromhex(APPREGD_EXPECTED_CDHASH_HEX)
NEW_LANINSTALLD_CDHASH = bytes.fromhex(LANINSTALLD_EXPECTED_CDHASH_HEX)
OLD_BENCH_CDHASH = bytes.fromhex(H28B_MANIFEST['bench_cdhash'])
NEW_BENCH_CDHASH = bytes.fromhex(BENCH_EXPECTED_CDHASH_HEX)
assert len(OLD_METAL_CDHASH) == 20 and len(NEW_METAL_CDHASH) == 20 and OLD_METAL_CDHASH != NEW_METAL_CDHASH
assert S35_META['sha256'] == 'f00e420d8eef0da9f0d9f668e6248f9eba3dac5104022110bafe5641fe40bd42', 'W51-S37c SHA256 mismatch!'
assert S35_META['cdhash'] == 'd7d193a2ff872031efe008cce57a42f23a7df579', 'W51-S37c CDHash mismatch!'
assert hashlib.sha256(W51S35_BIN.read_bytes()).hexdigest() == S35_META['sha256']
_w51s37b_b = W51S35_BIN.read_bytes()
for _tok in (b'W51-S37c', b'W51S37C-ROT cpu_flush_32w', b'W51S37B-ROT', b'W51S36L-MEMLESS', b'EDGE_TEX', b'EDGE_BLIT', b'EDGE_DRAW'):
    assert _tok in _w51s37b_b, f'G14-R3 FATAL: {_tok!r} missing in W51-S37b!'
assert b'smoba' not in _w51s37b_b, 'G14-E13 FATAL: smoba leaked into W51-S37b!'
assert len(OLD_APPREGD_CDHASH) == 20 and len(NEW_APPREGD_CDHASH) == 20 and OLD_APPREGD_CDHASH != NEW_APPREGD_CDHASH
assert len(NEW_LANINSTALLD_CDHASH) == 20 and len(OLD_BENCH_CDHASH) == 20 and len(NEW_BENCH_CDHASH) == 20
assert APPREGD_EXPECTED_CDHASH_HEX in (MAIN_REPO / 'patches/xnu/EldenAppregdCdhash.h').read_text('utf-8'), 'G14-R1 SSOT header mismatch!'
assert EXPECTED_LAUNCHD_CDHASH.hex() == '4bc4e2a3909f7297f38e94c93ed305daeb302973'
appregd_bytes = APPREGD_BIN.read_bytes()
assert hashlib.sha256(appregd_bytes).hexdigest() == APPREGD_EXPECTED_SHA256
assert b'ELDEN_APPREGD steady-state=' in appregd_bytes, 'G13-01 FATAL: missing console proof string in elden-appregd'
assert b'state_fail=' in appregd_bytes, 'G13-01 FATAL: missing state_fail diagnostic in elden-appregd'
for _at in (b'com.apple.private.security.no-sandbox', b'com.apple.private.security.storage.InternalDaemonContainers', b'ls_stores:eperm-fallback'):
    assert _at in appregd_bytes, f'H35c FATAL: missing {_at!r} in elden-appregd'
laninstalld_bytes = LANINSTALLD_BIN.read_bytes()
assert hashlib.sha256(laninstalld_bytes).hexdigest() == LANINSTALLD_EXPECTED_SHA256
for _lt in (b'/app-data', b'/gpu-diag', b'/dcim', b'/ux-diag', b'ELDEN_LANINSTALLD ready'):
    assert _lt in laninstalld_bytes, f'H35c FATAL: missing {_lt!r} in elden-laninstalld'
assert b'FairPlay' not in laninstalld_bytes and b'fairplay' not in laninstalld_bytes, 'G14-R6 FATAL: FairPlay token leaked into mainline elden-laninstalld!'
bench_bytes = BENCH_BIN.read_bytes()
assert hashlib.sha256(bench_bytes).hexdigest() == BENCH_EXPECTED_SHA256
assert b'G1-03b_MUT_UBWC' not in bench_bytes, 'G14-R2 FATAL: deprecated G1-03b_MUT_UBWC still in elden-gpu-bench-s29!'

VPU35_EXPECTED_SHA256 = 'fca2c90e4a6a2d439b804303ff12bd3f3f1f44b402ede3dcd40b0002b3f07930'
vpu35_bytes = VPU35_FW.read_bytes()
assert len(vpu35_bytes) == 2392776 and hashlib.sha256(vpu35_bytes).hexdigest() == VPU35_EXPECTED_SHA256

for req in (
    W51S35_BIN, W51S35_CR, APPREGD_BIN, LANINSTALLD_BIN, BENCH_BIN, H28B_IMG, H28B_BENCH_IMG, VPU35_FW, W3_WAKE_AR,
    MAIN_REPO / 'drivers/EldenCpuPower/GovernorControl.h',
    MAIN_REPO / 'drivers/EldenCpuPower/RuntimeFull8Core.inc',
    MAIN_REPO / 'drivers/EldenThermal/EldenTsensSymbols.h',
    MAIN_REPO / 'drivers/EldenWifi/BatteryAdmission.h',
    MAIN_REPO / 'drivers/EldenWifi/portable/station/upstream/WifiDp.h',
    W52S5B_WORK / 'backlight/libEldenBacklight.a',
    W52S5B_WORK / 'backlight/gen/BacklightRuntime.cpp',
    MAIN_REPO / 'drivers/EldenBacklight/SettledTrial.h',
    MAIN_REPO / 'drivers/EldenWake/W3WakeProbe.cpp',
    MAIN_REPO / 'drivers/EldenNvt36536/Protocol.h',
    MAIN_REPO / 'drivers/EldenNvt36536/DmaRoute.c',
    MAIN_REPO / 'drivers/EldenVideo/vt/PianoVideoVTHost.cpp',
    MAIN_REPO / 'drivers/EldenWifi/portable/station/upstream/WifiSta.h',
    MAIN_REPO / 'profiles/v91/native-build/extra/c03770f68027/OriginalLegacyFramebufferABI.h',
    H28B_WORK / 'libNativeLegacyDisplay.late.a',
    H28B_WORK / 'NativeLegacyDisplay.cpp',
    H26_WORK / 'EldenGpuRuntime.cpp',
    H28_WORK / 'pcie_ar/libEldenPcie.a',
    H28_WORK / 'wifi_station/portable/station/Station.cpp',
    MAIN_REPO / 'drivers/EldenSmmu/BootRoute.c',
    MAIN_REPO / 'drivers/EldenSmmu/BootRoute.h',
    MAIN_REPO / 'drivers/EldenVideo/VideoSmmu.h',
    MAIN_REPO / 'drivers/EldenNvt36536/Runtime.cpp',
    PEN_PATCH_DIR / 'TouchSource.py',
    H28B_WORK / 'link_cmd.json',
    H17_XMAS / 'vid_ar/libEldenVideo.a',
    H26_WORK / 'ke_bsd_dir/kern_exec.c',
    H26_WORK / 'ke_bsd_dir/EldenWifiServiceAssets.h',
    H26_WORK / 'ke_bsd_dir/EldenIconCpuCommon.inc',
    H26_WORK / 'gpu_ar/libEldenGpu.a',
    H24_WORK / 'ufs_ar/libShengUfs.a',
    H24_WORK / 'ufs_src/RootCommands.h',
    H24_WORK / 'NativeAdrenoPublish.cpp',
    H16S / 'gpu_derived_hdrs/NativeAdrenoSubmit.h',
    W46S1 / 'kernel/gpu_derived_hdrs/NativeAdrenoSubmit.cpp',
    W46S1 / 'kernel/gpu_pinned/sources/smmu/ArmSmmu4KLive.c',
    W46S1 / 'kernel/gpu_pinned/sources/smmu/ArmSmmu4KLive.h',
    MAIN_REPO / 'patches/0020-arm-smmu-4k-pr6-2m-64k-hugepages.patch',
    MAIN_REPO / 'patches/xnu/EldenWatchdogPolicy.inc',
    MAIN_REPO / 'patches/xnu/EldenIconCpuCommon.inc',
    MAIN_REPO / 'patches/xnu/EldenAppregdCdhash.h',
    MAIN_REPO / 'patches/xnu/EldenAppregdAmfiGrant.inc',
    MAIN_REPO / 'drivers/EldenGpu/EldenGpuDcvsPolicy.h',
    MAIN_REPO / 'drivers/EldenGpu/EldenSm8750Llcc.h',
    MAIN_REPO / 'drivers/EldenGpu/NativeAdrenoRotatePresent.inc',
    MAIN_REPO / 'profiles/v104-display-cache/sources/NativeLatchSchedule.h',
    MAIN_REPO / 'profiles/v104-display-cache/sources/EldenDpuDirectScanout.h',
    MAIN_REPO / 'profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp',
    CLEAN_BT_BASE / 'source/xnu/iokit/Kernel/IOUserClient.cpp',
    CLEAN_BT_BASE / 'source/xnu/osfmk/arm/commpage/commpage.c',
    MAIN_REPO / 'scripts/driver-patches/EldenHidGlue.cpp',
    MAIN_REPO / 'drivers/EldenKeyStore/NativeKeyStoreEvents.upstream.cpp',
    MAIN_REPO / 'drivers/EldenVideo/Sm8750Scm.h',
    MAIN_REPO / 'drivers/EldenVideo/Sm8750Scm.c',
    MAIN_REPO / 'drivers/EldenVideo/PianoVideo.cpp',
):
    assert req.is_file(), f'Missing required input: {req}'

if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir(parents=True)
OUT.mkdir(parents=True, exist_ok=True)

env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
env.pop('SDKROOT', None)
env['PATH'] = f"{LLVM_BIN}:{env.get('PATH', '')}"


def strip_ubsan_and_fp(cmd: list[str]) -> list[str]:
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1
            continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            i += 2
            continue
        out.append(a)
        i += 1
    return out


def rep_once(src: str, old: str, new: str, label: str) -> str:
    n = src.count(old)
    assert n == 1, f'[{label}] expected 1 match, found {n}'
    return src.replace(old, new, 1)


def parse_c_u8_array(path: pathlib.Path, sym_name: str) -> bytes:
    txt = path.read_text('utf-8')
    m = re.search(rf'static const uint8_t {re.escape(sym_name)}\[(\d+)\]\s*=\s*\{{([^}}]+)\}};', txt, re.S)
    assert m, f'Array {sym_name} not found in {path}'
    expected_len = int(m.group(1))
    vals = [int(x, 0) for x in re.findall(r'0x[0-9a-fA-F]+|\d+', m.group(2))]
    assert len(vals) == expected_len, f'{sym_name}: expected {expected_len} bytes, got {len(vals)}'
    return bytes(vals)


def extract_cdhash_from_superblob(sig_bytes: bytes) -> bytes:
    """Parse Apple CSMAGIC_EMBEDDED_SIGNATURE (0xfade0cc0) and compute SHA-256 CDHash (first 20B)."""
    magic, length, count = struct.unpack_from('>III', sig_bytes, 0)
    assert magic == 0xfade0cc0, f'Unexpected SuperBlob magic: 0x{magic:08x}'
    for i in range(count):
        btype, boff = struct.unpack_from('>II', sig_bytes, 12 + i * 8)
        if btype == 0:  # CSSLOT_CODEDIRECTORY
            cd_magic, cd_len = struct.unpack_from('>II', sig_bytes, boff)
            assert cd_magic == 0xfade0c02, f'Unexpected CodeDirectory magic: 0x{cd_magic:08x}'
            return hashlib.sha256(sig_bytes[boff:boff + cd_len]).digest()[:20]
    raise AssertionError('No CSSLOT_CODEDIRECTORY in signature blob')


ncap = json.loads((BASE_NATIVE / 'capture.json').read_text('utf-8'))
_nr = json.loads((BASE_NATIVE / 'build/results.json').read_text('utf-8'))
nres = {str(e['index']): e for e in _nr['results']} if isinstance(_nr, dict) and 'results' in _nr else _nr
disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))
disp_cwd = CLEAN_BT_BASE / 'units/working/EldenDisplayGlue'
if not disp_cwd.exists():
    disp_cwd = WORK
gpu_iokit_cwd = BASE_NATIVE / 'build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'

# ---------------------------------------------------------------------------
# 1. XNU kern_exec.o (Job 584):
#    - G8-00a: ALL ke_bsd_dir headers explicitly mapped (EldenWifiServiceAssets.h + EldenIconCpuCommon.inc!)
#    - G8-02: Converged EldenWatchdogPolicy.inc (110G persistent MobileGestalt + .ips preservation)
#    - G8-04: Bounded /usr/sbin/bluetoothd exec gate waiting on elden_bt_host_state() != 0 (max 6s)
#    - Preserves NGPUADD2 EFI/* skip
# ---------------------------------------------------------------------------
xres_raw = json.loads((CLEAN_BT_BASE / 'xnu/build/results.json').read_text('utf-8'))
xres = xres_raw['results'] if isinstance(xres_raw, dict) and 'results' in xres_raw else xres_raw
ke_dir = WORK / 'ke_bsd_dir'
shutil.copytree(H26_WORK / 'ke_bsd_dir', ke_dir)
shutil.copy2(MAIN_REPO / 'patches/xnu/EldenWatchdogPolicy.inc', ke_dir / 'EldenWatchdogPolicy.inc')
shutil.copy2(MAIN_REPO / 'patches/xnu/EldenIconCpuCommon.inc', ke_dir / 'EldenIconCpuCommon.inc')
shutil.copy2(MAIN_REPO / 'patches/xnu/EldenAppregdCdhash.h', ke_dir / 'EldenAppregdCdhash.h')

# G13-01 / R7-USR-01: EldenIconCpuCommon.inc now consumes EldenAppregdCdhash.h (Single Source of Truth)
assert 'ELDEN_APPREGD_CDHASH_BYTES' in (ke_dir / 'EldenIconCpuCommon.inc').read_text('utf-8')
print(f'[PASS] G13-01/R7-USR-01 pre-check: EldenIconCpuCommon.inc linked to EldenAppregdCdhash.h ({NEW_APPREGD_CDHASH.hex()})', flush=True)

# H35c: Verify base launchd.plist matches 4bc4e2a3..., register org.unixnu.elden.laninstalld,
# and bit-exact re-sign detached ad-hoc into EldenWifiServiceAssets.h!
wsa_p = ke_dir / 'EldenWifiServiceAssets.h'
wsa_txt = wsa_p.read_text('utf-8')
def _extract_c_arr(txt: str, name: str) -> bytes:
    m = re.search(rf'(?:static\s+)?const\s+uint8_t\s+{re.escape(name)}\s*\[\s*\d*\s*\]\s*=\s*\{{([^}}]+)\}};', txt, re.S)
    assert m, f'missing array {name}'
    return bytes(int(x, 0) for x in re.findall(r'0x[0-9a-fA-F]+|\d+', m.group(1)))
def _format_c_arr(name: str, data: bytes) -> str:
    rows = [','.join(f'0x{b:02x}' for b in data[i:i+16]) for i in range(0, len(data), 16)]
    return f'static const uint8_t {name}[{len(data)}] = {{\n' + ',\n'.join(rows) + '\n};'
def _replace_c_arr(txt: str, name: str, data: bytes) -> str:
    m = re.search(rf'(?:static\s+)?const\s+uint8_t\s+{re.escape(name)}\s*\[\s*\d*\s*\]\s*=\s*\{{[^}}]+\}};', txt, re.S)
    assert m, f'missing array {name}'
    return txt[:m.start()] + _format_c_arr(name, data) + txt[m.end():]
old_cache_b = _extract_c_arr(wsa_txt, 'elden_wifi_launch_cache')
old_sig_b = _extract_c_arr(wsa_txt, 'elden_wifi_launch_cache_signature')
check_sb, check_cdh = p15.sign_detached_adhoc(old_cache_b, LAUNCHD_SIGN_IDENT)
assert check_sb == old_sig_b and bytes.fromhex(check_cdh) == EXPECTED_LAUNCHD_CDHASH, (
    f'H35c launchd base sig mismatch: {check_cdh} != {EXPECTED_LAUNCHD_CDHASH.hex()}'
)
ld_before = plistlib.loads(old_cache_b)
assert LANINSTALLD_JOB_KEY not in ld_before['LaunchDaemons'], 'laninstalld already in base launchd.plist'
lan_job = plistlib.loads(LANINSTALLD_PLIST)
ld_after = copy.deepcopy(ld_before)
ld_after['LaunchDaemons'][LANINSTALLD_JOB_KEY] = lan_job
ld_after = apply_h36b_launchd_policy(ld_after)
new_cache_b = plistlib.dumps(ld_after, fmt=plistlib.FMT_BINARY)
assert len(new_cache_b) < 1048576, f'launchd.plist too large: {len(new_cache_b)}'
ld_verify = plistlib.loads(new_cache_b)
assert ld_verify['LaunchDaemons'].pop(LANINSTALLD_JOB_KEY) == lan_job
assert ld_verify == apply_h36b_launchd_policy(ld_before)
if NEARBYD_KEY in ld_verify['LaunchDaemons']:
    assert ld_verify['LaunchDaemons'][NEARBYD_KEY]['KeepAlive'] is False
    assert ld_verify['LaunchDaemons'][NEARBYD_KEY].get('Disabled') is not True
assert ld_verify['LaunchDaemons']['/System/Library/LaunchDaemons/com.apple.driverkitd.plist'] == ld_before['LaunchDaemons']['/System/Library/LaunchDaemons/com.apple.driverkitd.plist']
assert ld_verify['LaunchDaemons']['/System/Library/LaunchDaemons/com.apple.powerlogHelperd.plist'] == ld_before['LaunchDaemons']['/System/Library/LaunchDaemons/com.apple.powerlogHelperd.plist']
for _pk in PROTECTED_DAEMONS:
    assert ld_verify['LaunchDaemons'][_pk].get('Disabled') is not True, f'H36b protected daemon disabled: {_pk}'
for _k, _v in BACKBOARDD_EDR_ENV.items():
    assert ld_verify['LaunchDaemons'][BACKBOARDD_KEY]['EnvironmentVariables'][_k] == _v
for _k, _v in SPRINGBOARD_EDR_ENV.items():
    assert ld_verify['LaunchDaemons'][SPRINGBOARD_KEY]['EnvironmentVariables'][_k] == _v
print('[PASS] H36b r2 launchd policy applied (driverkitd/powerlogHelperd untouched, nearbyd KeepAlive=False, EDR 1.0x locked on backboardd/SpringBoard)', flush=True)
launchd_sig_bytes, new_launchd_cdh_hex = p15.sign_detached_adhoc(new_cache_b, LAUNCHD_SIGN_IDENT)
NEW_LAUNCHD_CDHASH = bytes.fromhex(new_launchd_cdh_hex)
assert NEW_LAUNCHD_CDHASH != EXPECTED_LAUNCHD_CDHASH
wsa_txt = _replace_c_arr(wsa_txt, 'elden_wifi_launch_cache', new_cache_b)
wsa_txt = _replace_c_arr(wsa_txt, 'elden_wifi_launch_cache_signature', launchd_sig_bytes)
wsa_p.write_text(wsa_txt, encoding='utf-8')
print(f'[PASS] H35c launchd.plist updated with org.unixnu.elden.laninstalld ({len(old_cache_b)} -> {len(new_cache_b)} B, cdhash={new_launchd_cdh_hex})', flush=True)

ke_c = ke_dir / 'kern_exec.c'
ke_src = ke_c.read_text('utf-8')
ke_src = rep_once(
    ke_src,
    '\t\tconst char *name = (const char *)(addon + at);\n'
    '\t\tat += (name_bytes + 7) & ~7ULL;\n'
    '\t\tsnprintf(path, sizeof(path), "/private/var/ngpu/%s", name);',
    '\t\tconst char *name = (const char *)(addon + at);\n'
    '\t\tat += (name_bytes + 7) & ~7ULL;\n'
    '\t\tif (strncmp(name, "EFI/", 4) == 0) {\n'
    '\t\t\tat += (packed + 7) & ~7ULL;\n'
    '\t\t\tcontinue;\n'
    '\t\t}\n'
    '\t\tsnprintf(path, sizeof(path), "/private/var/ngpu/%s", name);',
    'kern_exec.c NGPUADD2 skip EFI/* firmware entries',
)
# G8-04: Bounded /usr/sbin/bluetoothd exec gate waiting on elden_bt_host_state() != 0 (max 6s in 50ms steps)
ke_src = rep_once(
    ke_src,
    '\t\tif (strcmp(exec_path, "/usr/libexec/elden-appregd") == 0) {\n'
    '\t\t\tproc_t ap = current_proc();\n'
    '\t\t\tprintf("ELDEN_APPREGD_LAUNCH pid=%d\\n", ap ? proc_pid(ap) : -1);\n'
    '\t\t}',
    '\t\tif (strcmp(exec_path, "/usr/libexec/elden-appregd") == 0) {\n'
    '\t\t\tproc_t ap = current_proc();\n'
    '\t\t\tprintf("ELDEN_APPREGD_LAUNCH pid=%d\\n", ap ? proc_pid(ap) : -1);\n'
    '\t\t}\n'
    '\t\tif (strcmp(exec_path, "/usr/libexec/elden-laninstalld") == 0) {\n'
    '\t\t\tproc_t lp = current_proc();\n'
    '\t\t\tprintf("ELDEN_LANINSTALLD_LAUNCH pid=%d\\n", lp ? proc_pid(lp) : -1);\n'
    '\t\t}\n'
    '\t\t/* H30 (G8-04) + R1-BT-05: Prevent bluetoothd cold-boot race ahead of ELDEN_BT_HOST H4 publish;\n'
    '\t\t * short-circuit immediately if elden-wcn-power != 4 or stop already requested. */\n'
    '\t\tif (strcmp(exec_path, "/usr/sbin/bluetoothd") == 0) {\n'
    '\t\t\textern unsigned elden_bt_host_state(void) __attribute__((weak_import));\n'
    '\t\t\textern int elden_wcn_stop_requested(void) __attribute__((weak_import));\n'
    '\t\t\textern void delay_for_interval(uint32_t interval, uint32_t scale_factor);\n'
    '\t\t\tunsigned wcn_mode = 0u;\n'
    '\t\t\t(void)PE_parse_boot_argn("elden-wcn-power", &wcn_mode, sizeof(wcn_mode));\n'
    '\t\t\tif (wcn_mode == 4u && &elden_bt_host_state != NULL) {\n'
    '\t\t\t\tunsigned bt_st = elden_bt_host_state();\n'
    '\t\t\t\tunsigned waited_ms = 0u;\n'
    '\t\t\t\twhile (bt_st == 0u && waited_ms < 6000u) {\n'
    '\t\t\t\t\tif (&elden_wcn_stop_requested != NULL && elden_wcn_stop_requested()) break;\n'
    '\t\t\t\t\tdelay_for_interval(50u, 1000000u);\n'
    '\t\t\t\t\twaited_ms += 50u;\n'
    '\t\t\t\t\tbt_st = elden_bt_host_state();\n'
    '\t\t\t\t}\n'
    '\t\t\t\tprintf("ELDEN_BT_EXEC_GATE waited_ms=%u state=%u\\n", waited_ms, bt_st);\n'
    '\t\t\t}\n'
    '\t\t}',
    'kern_exec.c G8-04 bluetoothd exec gate',
)
ke_c.write_text(ke_src, encoding='utf-8')

xres_h30 = dict(xres)
j584 = dict(xres['584'])
j584['command'] = strip_ubsan_and_fp(list(xres['584']['command']))
xres_h30['584'] = j584

ke_obj = WORK / 'kern_exec.o'
ke_replacements = {
    'kern_exec.c': str(ke_c),
    'EldenWatchdogPolicy.inc': str(ke_dir / 'EldenWatchdogPolicy.inc'),
    'EldenBtRuntime.inc': str(ke_dir / 'EldenBtRuntime.inc'),
    'EldenIconCpuStage.inc': str(ke_dir / 'EldenIconCpuStage.inc'),
    'EldenIconCpuCommon.inc': str(ke_dir / 'EldenIconCpuCommon.inc'),
    'EldenAppregdCdhash.h': str(ke_dir / 'EldenAppregdCdhash.h'),
    'EldenWifiServiceAssets.h': str(ke_dir / 'EldenWifiServiceAssets.h'),
}
compile_xnu_job(
    xres_h30, '584', ke_obj, WORK, 'compile-kern_exec-h34', env,
    replacements_by_basename=ke_replacements,
    extra_includes=[ke_dir, MAIN_REPO / 'patches/xnu', pathlib.Path('/root/elden-r86-work/UniXNU_elden/lab/wifi-service-owner-v175-20261116/core1')],
    base_overlay_path=(H18D_110G / 'kern_exec_base.overlay.json'),
    cwd=XNU_BSD_CWD,
)
assert_zero_fp_simd_obj(ke_obj, 'kern_exec.o')
assert mod_init_size(ke_obj) == 0
ke_b = ke_obj.read_bytes()
# G8-00a & G13-01 binary verification: exact launchd.plist sig, new elden-appregd CDHash, and stale migrate unlink!
assert launchd_sig_bytes in ke_b, 'G8-00a FATAL: H26 launchd.plist signature bytes NOT found in kern_exec.o!'
assert NEW_APPREGD_CDHASH in ke_b, 'G13-01 FATAL: NEW_APPREGD_CDHASH NOT found in kern_exec.o!'
assert OLD_APPREGD_CDHASH not in ke_b, 'G13-01 FATAL: stale OLD_APPREGD_CDHASH still in kern_exec.o!'
for tok in (
    b'locationd-state-fix',
    b'.elden_ls_reseed_h26',
    b'stale_migrate_unlinked=%u',
    b'ELDEN_BT_EXEC_GATE waited_ms=%u state=%u',
    b'ELDEN_DISK_CLEAN skipped=1 reason=persistent-110g',
    b'mobilegestalt cache cleanup skipped=1 (persistent)',
    b'elden-motion-debug',
    b'com.apple.ReportMemoryException',
    b'com.apple.spotlightknowledged',
    b'elden-stage-manager',
    b'/usr/libexec/elden-laninstalld',
    b'ELDEN_LANINSTALLD_LAUNCH pid=%d',
):
    assert tok in ke_b, f'Missing expected token in kern_exec.o: {tok!r}'
assert NEW_LANINSTALLD_CDHASH in ke_b, 'G14-R6 FATAL: NEW_LANINSTALLD_CDHASH missing in kern_exec.o!'
assert NEW_BENCH_CDHASH in ke_b, 'G14-R2 FATAL: NEW_BENCH_CDHASH missing in kern_exec.o!'
print(f'[PASS] 1/6 kern_exec.o rebuilt (G13-01 SSOT CDHash + stale_migrate_unlinked + G8-00a + G8-04, {ke_obj.stat().st_size} B, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 1b. G7-04: 4 clean 4K-safe UniXNU PR #385 XNU kernel objects
#     - Job 435: bsd/net/necp.c (evaluate SIGNING_IDENTIFIER without APP_ID)
#     - Job 318: osfmk/arm/model_dep.c (SavePanicInfo NULL guard)
#     - Job 975: pexpert/arm/pe_init.c (PE_update_panicheader_nestedpanic NULL guard)
#     - Job 597: bsd/kern/kern_shutdown.c (proc_shutdown proc_rele(p) NULL guard)
# ---------------------------------------------------------------------------
XNU_CLEAN_SRC = CLEAN_BT_BASE / 'xnu/build/project/records/cpu-guard-20261111/tree/.cache/xnu-work'
pr385_dir = WORK / 'xnu_pr385'
pr385_dir.mkdir()
pr385_objs = {}

# Job 435: bsd/net/necp.c
necp_c = pr385_dir / 'necp.c'
necp_src = (XNU_CLEAN_SRC / 'bsd/net/necp.c').read_text('utf-8')
necp_src = rep_once(
    necp_src,
    '\t\t// Check signing identifier only after APP ID matched\n'
    '\t\tif (kernel_policy->condition_negated_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER ||\n'
    '\t\t    kernel_policy->condition_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER) {\n'
    '\t\t\tu_int8_t matched = necp_boolean_state_false;\n'
    '\t\t\tconst char *signing_id = cs_identity_get(proc ? proc : current_proc());\n'
    '\t\t\tNECP_DATA_TRACE_LOG_CONDITION_STR(debug, "SOCKET", kernel_policy->condition_negated_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER,\n'
    '\t\t\t    "NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER",\n'
    '\t\t\t    kernel_policy->cond_signing_identifier ? kernel_policy->cond_signing_identifier : "<n/a>",\n'
    '\t\t\t    signing_id ? signing_id : "<n/a>");\n'
    '\t\t\tif (signing_id != NULL) {\n'
    '\t\t\t\tsize_t signing_id_size = strlen(signing_id) + 1;\n'
    '\t\t\t\tif (memcmp(signing_id, kernel_policy->cond_signing_identifier, signing_id_size) == 0) {\n'
    '\t\t\t\t\tmatched = necp_boolean_state_true;\n'
    '\t\t\t\t}\n'
    '\t\t\t}\n'
    '\n'
    '\t\t\tif (kernel_policy->condition_negated_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER) {\n'
    '\t\t\t\tif (matched == necp_boolean_state_true) {\n'
    '\t\t\t\t\treturn FALSE;\n'
    '\t\t\t\t}\n'
    '\t\t\t} else {\n'
    '\t\t\t\tif (matched != necp_boolean_state_true) {\n'
    '\t\t\t\t\treturn FALSE;\n'
    '\t\t\t\t}\n'
    '\t\t\t}\n'
    '\t\t}\n'
    '\t}',
    '\t}\n'
    '\n'
    '\t// PR #385: Evaluate SIGNING_IDENTIFIER rules even when APP_ID is not present\n'
    '\tif (kernel_policy->condition_negated_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER ||\n'
    '\t    kernel_policy->condition_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER) {\n'
    '\t\tu_int8_t matched = necp_boolean_state_false;\n'
    '\t\tconst char *signing_id = cs_identity_get(proc ? proc : current_proc());\n'
    '\t\tNECP_DATA_TRACE_LOG_CONDITION_STR(debug, "SOCKET", kernel_policy->condition_negated_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER,\n'
    '\t\t    "NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER",\n'
    '\t\t    kernel_policy->cond_signing_identifier ? kernel_policy->cond_signing_identifier : "<n/a>",\n'
    '\t\t    signing_id ? signing_id : "<n/a>");\n'
    '\t\tif (signing_id != NULL && kernel_policy->cond_signing_identifier != NULL) {\n'
    '\t\t\tsize_t signing_id_size = strlen(signing_id) + 1;\n'
    '\t\t\tif (memcmp(signing_id, kernel_policy->cond_signing_identifier, signing_id_size) == 0) {\n'
    '\t\t\t\tmatched = necp_boolean_state_true;\n'
    '\t\t\t}\n'
    '\t\t}\n'
    '\n'
    '\t\tif (kernel_policy->condition_negated_mask & NECP_KERNEL_CONDITION_SIGNING_IDENTIFIER) {\n'
    '\t\t\tif (matched == necp_boolean_state_true) {\n'
    '\t\t\t\treturn FALSE;\n'
    '\t\t\t}\n'
    '\t\t} else {\n'
    '\t\t\tif (matched != necp_boolean_state_true) {\n'
    '\t\t\t\treturn FALSE;\n'
    '\t\t\t}\n'
    '\t\t}\n'
    '\t}',
    'PR #385 necp.c SIGNING_IDENTIFIER without APP_ID',
)
necp_c.write_text(necp_src, encoding='utf-8')

# Job 318: osfmk/arm/model_dep.c
md_c = pr385_dir / 'model_dep.c'
md_src = (XNU_CLEAN_SRC / 'osfmk/arm/model_dep.c').read_text('utf-8')
md_src = rep_once(
    md_src,
    '\twhile (!panic_info || panic_info->eph_panic_log_offset == 0) {',
    '\tif (!panic_info) {\n\t\treturn;\n\t}\n\twhile (panic_info->eph_panic_log_offset == 0) {',
    'PR #385 model_dep.c SavePanicInfo NULL guard',
)
md_c.write_text(md_src, encoding='utf-8')

# Job 975: pexpert/arm/pe_init.c (PR #385 + k27 0066 boot-args 4096 B extend/report)
pe_c = pr385_dir / 'pe_init.c'
pe_src = (XNU_CLEAN_SRC / 'pexpert/arm/pe_init.c').read_text('utf-8')
pe_src = rep_once(
    pe_src,
    '\t\t/* if this happens in development then blow up bigly */\n\t\tassert(panic_info);',
    '\t\t/* PR #385: Platforms without a panic region keep panic_info NULL; avoid recursive asserts on nested panics. */',
    'PR #385 pe_init.c nested panic NULL guard',
)
pe_src = rep_once(
    pe_src,
    '\t\tSecureDTInit(PE_state.deviceTreeHead, PE_state.deviceTreeSize);\n'
    '\t\tpe_identify_machine(boot_args_ptr);',
    '\t\tSecureDTInit(PE_state.deviceTreeHead, PE_state.deviceTreeSize);\n'
    '\t\t/* k27 0066: /chosen/erhai-boot-args appended before anything else reads boot-args */\n'
    '\t\textern void PE_boot_args_extend(void);\n'
    '\t\tPE_boot_args_extend();\n'
    '\t\tpe_identify_machine(boot_args_ptr);',
    '0066 pe_init.c PE_boot_args_extend',
)
pe_src = rep_once(
    pe_src,
    '\t\tpe_arm_init_interrupts(args);\n',
    '\t\tpe_arm_init_interrupts(args);\n'
    '\t\t/* k27 0066: report merged boot-args status once console is up */\n'
    '\t\textern void PE_boot_args_report(void);\n'
    '\t\tPE_boot_args_report();\n',
    '0066 pe_init.c PE_boot_args_report',
)
pe_c.write_text(pe_src, encoding='utf-8')

# Job 597: bsd/kern/kern_shutdown.c
ks_c = pr385_dir / 'kern_shutdown.c'
ks_src = (XNU_CLEAN_SRC / 'bsd/kern/kern_shutdown.c').read_text('utf-8')
ks_src = rep_once(
    ks_src,
    '\tif (p && p != self) {\n\t\tpsignal(p, SIGTERM);\n\t}\n\tproc_rele(p);',
    '\tif (p && p != self) {\n\t\tpsignal(p, SIGTERM);\n\t}\n\tif (p) {\n\t\tproc_rele(p);\n\t}',
    'PR #385 kern_shutdown.c proc_rele NULL guard',
)
ks_c.write_text(ks_src, encoding='utf-8')

XNU_DEV_BASE = XNU_BSD_CWD.parents[1]
for jid, fname, fpath, sub_cwd in [
    ('435', 'necp.c', necp_c, XNU_BSD_CWD),
    ('318', 'model_dep.c', md_c, XNU_DEV_BASE / 'osfmk/DEVELOPMENT'),
    ('975', 'pe_init.c', pe_c, XNU_DEV_BASE / 'pexpert/DEVELOPMENT'),
    ('597', 'kern_shutdown.c', ks_c, XNU_BSD_CWD),
]:
    jrow = dict(xres[jid])
    jrow['command'] = strip_ubsan_and_fp(list(xres[jid]['command']))
    xres_h30[jid] = jrow
    o_path = pr385_dir / f'{jid}-attempt1.o'
    compile_xnu_job(
        xres_h30, jid, o_path, WORK, f'compile-pr385-{jid}-h30b', env,
        replacements_by_basename={fname: str(fpath)},
        cwd=sub_cwd,
    )
    assert_zero_fp_simd_obj(o_path, o_path.name)
    assert mod_init_size(o_path) == 0
    pr385_objs[f'/{jid}-attempt1.o'] = o_path
print('[PASS] 1b/6 UniXNU PR #385 4K-safe XNU objects rebuilt (necp/model_dep/pe_init/kern_shutdown, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 1c. G13-01 / R7-USR-01: IOUserClient.o (Job 934)
#     - Preserves wave14b wildcard NativeSandboxGrantProcess="*" +
#       native_adreno_connect_granted(AGXDeviceUserClient)
#     - Adds exact-CDHash AMFI MACF grant for elden-appregd via EldenAppregdAmfiGrant.inc
# ---------------------------------------------------------------------------
iouc_dir = WORK / 'xnu_iouc'
iouc_dir.mkdir()
iouc_cpp = iouc_dir / 'IOUserClient.cpp'
iouc_src = (CLEAN_BT_BASE / 'source/xnu/iokit/Kernel/IOUserClient.cpp').read_text('utf-8', errors='surrogateescape')
assert 'native_sandbox_grant(OSDynamicCast(IOService, entry))' in iouc_src, 'Missing zzwb setProperties grant in IOUserClient.cpp'
iouc_src = rep_once(
    iouc_src,
    '\tOSString * list = OSDynamicCast(OSString, service->getProperty("NativeSandboxGrantProcess"));\n'
    '\tchar name[17] = {};\n'
    '\tif (!list) {\n'
    '\t\treturn false;\n'
    '\t}\n',
    '\tOSString * list = OSDynamicCast(OSString, service->getProperty("NativeSandboxGrantProcess"));\n'
    '\tchar name[17] = {};\n'
    '\tif (!list) {\n'
    '\t\treturn false;\n'
    '\t}\n'
    '\tif (list->isEqualTo("*")) {\n'
    '\t\treturn true;\n'
    '\t}\n',
    'IOUserClient.cpp wave14b wildcard',
)
iouc_src = rep_once(
    iouc_src,
    '\treturn false;\n}\n\nkern_return_t\nis_io_service_open_extended(',
    '\treturn false;\n}\n\n'
    'extern "C" boolean_t native_adreno_connect_granted(io_object_t obj);\n'
    'extern "C" boolean_t\n'
    'native_adreno_connect_granted(io_object_t obj)\n'
    '{\n'
    '\tIOUserClient * client = OSDynamicCast(IOUserClient, (OSObject *) obj);\n'
    '\treturn client && 0 == strcmp(client->getMetaClass()->getClassName(), "AGXDeviceUserClient");\n'
    '}\n\n'
    '#include "EldenAppregdAmfiGrant.inc"\n\n'
    'kern_return_t\nis_io_service_open_extended(',
    'IOUserClient.cpp wave14b native_adreno_connect_granted + EldenAppregdAmfiGrant.inc',
)
iouc_src = rep_once(
    iouc_src,
    '\tif (!native_sandbox_grant(service) && mac_iokit_check_open_service(kauth_cred_get(), service, connect_type) != 0) {',
    '\tif (!native_sandbox_grant(service) && !elden_appregd_amfi_service_grant(service) && mac_iokit_check_open_service(kauth_cred_get(), service, connect_type) != 0) {',
    'IOUserClient.cpp G13-01 amfi_service_grant',
)
iouc_src = rep_once(
    iouc_src,
    '\t\t\telse if (!native_sandbox_grant(service)\n'
    '\t\t\t    && 0 != mac_iokit_check_open(kauth_cred_get(), client, connect_type)) {',
    '\t\t\telse if (!native_sandbox_grant(service)\n'
    '\t\t\t    && !elden_appregd_amfi_grant(client)\n'
    '\t\t\t    && 0 != mac_iokit_check_open(kauth_cred_get(), client, connect_type)) {',
    'IOUserClient.cpp G13-01 amfi_grant mac_iokit_check_open',
)
iouc_src = rep_once(
    iouc_src,
    '\t\t\tif ((kIOReturnSuccess == res)\n'
    '\t\t\t    && !native_sandbox_grant(service)\n'
    '\t\t\t    && gIOUCFilterCallbacks\n'
    '\t\t\t    && gIOUCFilterCallbacks->io_filter_resolver) {',
    '\t\t\tif ((kIOReturnSuccess == res)\n'
    '\t\t\t    && !native_sandbox_grant(service)\n'
    '\t\t\t    && !elden_appregd_amfi_grant(client)\n'
    '\t\t\t    && gIOUCFilterCallbacks\n'
    '\t\t\t    && gIOUCFilterCallbacks->io_filter_resolver) {',
    'IOUserClient.cpp G13-01 amfi_grant io_filter_resolver',
)
iouc_src = rep_once(
    iouc_src,
    'kern_return_t\nis_io_service_open_extended(',
    'extern "C" void native_memorystatus_gpu_client(void) __attribute__((weak_import));\n\n'
    'kern_return_t\nis_io_service_open_extended(',
    'IOUserClient.cpp phone-gpu-client-memlimits decl',
)
iouc_src = rep_once(
    iouc_src,
    '\t\t\tclient->setTerminateDefer(service, false);\n'
    '\t\t}\n'
    '\t}while (false);',
    '\t\t\tclient->setTerminateDefer(service, false);\n'
    '\t\t\t/* Wave 14.1A: phone-gpu-client-memlimits.patch — 512 MB Jetsam floor for Metal clients. */\n'
    '\t\t\tif (native_memorystatus_gpu_client && service->getProperty("MetalPluginName")) {\n'
    '\t\t\t\tnative_memorystatus_gpu_client();\n'
    '\t\t\t}\n'
    '\t\t}\n'
    '\t}while (false);',
    'IOUserClient.cpp phone-gpu-client-memlimits',
)
iouc_cpp.write_text(iouc_src, encoding='utf-8', errors='surrogateescape')
j934 = dict(xres['934'])
j934['command'] = strip_ubsan_and_fp(list(xres['934']['command']))
xres_h30['934'] = j934
iouc_obj = WORK / 'IOUserClient.o'
compile_xnu_job(
    xres_h30, '934', iouc_obj, WORK, 'compile-IOUserClient-h34', env,
    replacements_by_basename={'IOUserClient.cpp': str(iouc_cpp)},
    extra_includes=[MAIN_REPO / 'patches/xnu'],
    cwd=XNU_DEV_BASE / 'iokit/DEVELOPMENT',
)
assert_zero_fp_simd_obj(iouc_obj, 'IOUserClient.o')
assert mod_init_size(iouc_obj) == 8, f'IOUserClient.o mod_init_size expected 8 (OSMetaClass), got {mod_init_size(iouc_obj)}'
iouc_b = iouc_obj.read_bytes()
assert NEW_APPREGD_CDHASH in iouc_b, 'G13-01 FATAL: NEW_APPREGD_CDHASH missing in IOUserClient.o!'
assert b'AppleMobileFileIntegrityUserClient' in iouc_b, 'G13-01 FATAL: AMFI user client class missing in IOUserClient.o!'
assert b'AGXDeviceUserClient' in iouc_b, 'wave14b FATAL: AGXDeviceUserClient missing in IOUserClient.o!'
iouc_nm = subprocess.check_output([str(LLVM_NM), '-g', str(iouc_obj)], text=True)
assert '_native_adreno_connect_granted' in iouc_nm, 'wave14b FATAL: _native_adreno_connect_granted missing in IOUserClient.o!'
print(f'[PASS] 1c/6 IOUserClient.o rebuilt (G13-01 exact-CDHash AMFI grant + wave14b wildcard, {iouc_obj.stat().st_size} B, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 1d. G13-04: commpage_h34.o (Job 323) — 0-NEON hygiene (-mno-implicit-float)
#     Preserves H23 0033-x1e-commpage-crypto-from-isar0 while eliminating the
#     3 NEON q0 vector-zero instructions emitted in H23/commpage_h23.o!
# ---------------------------------------------------------------------------
j323_cmd = [a for a in list(xres['323']['command']) if not a.startswith('-fsanitize') and not a.startswith('-fno-sanitize')]
ov323 = json.loads(pathlib.Path(j323_cmd[j323_cmd.index('-ivfsoverlay') + 1]).read_text('utf-8'))
cp_txt = (CLEAN_BT_BASE / 'source/xnu/osfmk/arm/commpage/commpage.c').read_text('utf-8')
cp_txt = rep_once(
    cp_txt,
    '\tgARM_FEAT_AES = 1;\n\tgARM_FEAT_SHA256 = 1;\n\tbits |= kHasARMv8Crypto;\n#endif /* __ARM_V8_CRYPTO_EXTENSIONS__ */',
    '\tgARM_FEAT_AES = 1;\n\tgARM_FEAT_SHA256 = 1;\n\tbits |= kHasARMv8Crypto;\n'
    '#else\n'
    '\t/*\n'
    '\t * H23/H34 (0033-x1e-commpage-crypto-from-isar0): expose EL0 ARMv8 Crypto (AES/PMULL/SHA1/SHA256)\n'
    '\t * directly from Oryon ID_AA64ISAR0_EL1 without defining __ARM_V8_CRYPTO_EXTENSIONS__.\n'
    '\t * Opt-out rollback fuse: elden-commpage-crypto=0.\n'
    '\t */\n'
    '\t{\n'
    '\t\tuint32_t elden_cc = 1u;\n'
    '\t\t(void)PE_parse_boot_argn("elden-commpage-crypto", &elden_cc, sizeof(elden_cc));\n'
    '\t\tif (elden_cc != 0u) {\n'
    '\t\t\tuint64_t aes = isar0 & ID_AA64ISAR0_EL1_AES_MASK;\n'
    '\t\t\tbool has_aes = aes >= ID_AA64ISAR0_EL1_AES_EN;\n'
    '\t\t\tbool has_pmull = aes >= ID_AA64ISAR0_EL1_AES_PMULL_EN;\n'
    '\t\t\tbool has_sha1 = (isar0 & ID_AA64ISAR0_EL1_SHA1_MASK) >= ID_AA64ISAR0_EL1_SHA1_EN;\n'
    '\t\t\tbool has_sha256 = (isar0 & ID_AA64ISAR0_EL1_SHA2_MASK) >= ID_AA64ISAR0_EL1_SHA2_EN;\n'
    '\t\t\tif (has_aes) gARM_FEAT_AES = 1;\n'
    '\t\t\tif (has_pmull) gARM_FEAT_PMULL = 1;\n'
    '\t\t\tif (has_sha1) gARM_FEAT_SHA1 = 1;\n'
    '\t\t\tif (has_sha256) gARM_FEAT_SHA256 = 1;\n'
    '\t\t\tif (has_aes && has_pmull && has_sha1 && has_sha256) bits |= kHasARMv8Crypto;\n'
    '\t\t}\n'
    '\t}\n'
    '#endif /* __ARM_V8_CRYPTO_EXTENSIONS__ */',
    'commpage.c 0033-x1e-commpage-crypto-from-isar0',
)
cp_new = WORK / 'commpage.c'
cp_new.write_text(cp_txt, encoding='utf-8')
swapped_cp = False
for r in ov323['roots']:
    if r['name'].endswith('/osfmk/arm/commpage/commpage.c'):
        r['external-contents'] = str(cp_new)
        swapped_cp = True
assert swapped_cp, 'Failed to swap commpage.c in ov323'
ov323_p = WORK / 'commpage-h34.overlay.json'
ov323_p.write_text(json.dumps(ov323), encoding='utf-8')
cp_obj = WORK / 'commpage_h34.o'
j323_cmd[j323_cmd.index('-ivfsoverlay') + 1] = str(ov323_p)
j323_cmd[j323_cmd.index('-o') + 1] = str(cp_obj)
filtered_323 = []
i323 = 0
while i323 < len(j323_cmd):
    if j323_cmd[i323] == '-target-feature' and i323 + 1 < len(j323_cmd) and j323_cmd[i323 + 1] == '+neon':
        i323 += 2
        continue
    if j323_cmd[i323] in ('-vectorize-loops', '-vectorize-slp'):
        i323 += 1
        continue
    filtered_323.append(j323_cmd[i323])
    i323 += 1
j323_cmd = filtered_323
ins323 = j323_cmd.index('-o')
j323_cmd = j323_cmd[:ins323] + ['-target-feature', '-neon', '-no-implicit-float'] + j323_cmd[ins323:]
for flg in ('-dependency-file', '-serialize-diagnostic-file'):
    if flg in j323_cmd:
        fi = j323_cmd.index(flg)
        del j323_cmd[fi:fi + 2]
xcap = json.loads((CLEAN_BT_BASE / 'xnu/capture.json').read_text('utf-8'))
j323_dir = xcap['jobs'][323]['directory']
j323_cwd = CLEAN_BT_BASE / 'xnu/build/project/records' / j323_dir.split('/research/', 1)[1] if '/research/' in j323_dir else WORK
run(j323_cmd, 'compile-commpage-h34', WORK, cwd=j323_cwd, env=env)
dis_cp = subprocess.check_output([str(LLVM_BIN / 'llvm-objdump'), '-d', str(cp_obj)], text=True)
neon_re = re.compile(r'\b(q[0-9]+|v[0-9]+\.)\b')
fp_re = re.compile(r'\b(fadd|fsub|fmul|fdiv|fmov|fcmp|fcvt|d[0-9]+|s[0-9]+)\b')
cp_insns = [l.split('\t', 1)[1] for l in dis_cp.splitlines() if '\t' in l]
cp_neon_hits = [op for op in cp_insns if neon_re.search(op)]
cp_fp_hits = [op for op in cp_insns if fp_re.search(op)]
assert len(cp_neon_hits) == 0, f'G13-04 FATAL: commpage_h34.o still emitted NEON: {cp_neon_hits[:8]}'
assert len(cp_fp_hits) <= 2, f'G13-04 FATAL: commpage_h34.o emitted extra FP: {cp_fp_hits[:5]}'
assert mod_init_size(cp_obj) == 0
assert b'elden-commpage-crypto' in cp_obj.read_bytes()
assert '___ubsan' not in subprocess.check_output([str(LLVM_NM), '-u', str(cp_obj)], text=True)
print(f'[PASS] 1d/6 commpage_h34.o rebuilt (G13-04 0-NEON q_copy=0, fp_hits={len(cp_fp_hits)}, 0033 ISAR0 crypto, {cp_obj.stat().st_size} B)', flush=True)

# ---------------------------------------------------------------------------
# 1e. Goal 14 XNU 4K objects:
#     - Verify G14-M1a (sched_clutch.c 3x ageout fixes in wave30s2) & G14-M1c
#       (pmap.c 128-leaf batch in h20-110g) are preserved intact in link.filelist!
#     - Rebuild kern_memorystatus.o (Job 603) on top of wave42s1/p03_overlay/kern_memorystatus.c:
#       G14-E5 (jetsam_threads == NULL guard) + G14-A2 (ABI-safe 64-slot PID side-table
#       dirty->clean >=80% warning, 0 bytes added to struct proc).
#     - Rebuild unix_startup.o (Job 363): G14-A4 desiredvnodes floor 32768.
# ---------------------------------------------------------------------------
_sc_src = pathlib.Path('/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug/xnu_wave30s2/source/sched_clutch.c').read_text('utf-8')
assert _sc_src.count('pending_delta / interactivity_delta') == 3, 'G14-M1a FATAL: wave30s2 sched_clutch.c ageout fixes missing!'
_pm_src = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h20-110g/xnu_h20/source/pmap.c').read_text('utf-8')
assert 'BATCH_SIZE = 128u' in _pm_src, 'G14-M1c FATAL: h20 pmap.c 128-leaf batching missing!'
print('[PASS] 1e-pre G14-M1a (sched_clutch.o wave30s2) & G14-M1c (pmap.o h20 128-leaf) verified intact', flush=True)

g14_xnu_dir = WORK / 'xnu_g14'
g14_xnu_dir.mkdir()

# Job 603: bsd/kern/kern_memorystatus.c (preserving 100% of wave42s1 jetsam patches!)
km_c = g14_xnu_dir / 'kern_memorystatus.c'
km_src = pathlib.Path('/root/elden-r86-work/stage7-fullstack-wave42s1/p03_overlay/kern_memorystatus.c').read_text('utf-8')
km_src = rep_once(
    km_src,
    'static jetsam_thread_state_t *\njetsam_current_thread()\n{\n\tfor (int thr_id = 0; thr_id < max_jetsam_threads; thr_id++) {',
    'static jetsam_thread_state_t *\njetsam_current_thread()\n{\n\tif (jetsam_threads == NULL) {\n\t\treturn NULL;\n\t}\n\tfor (int thr_id = 0; thr_id < max_jetsam_threads; thr_id++) {',
    'kern_memorystatus.c G14-E5 jetsam_current_thread NULL guard',
)
km_src = rep_once(
    km_src,
    'void\nmemorystatus_thread_wake()\n{\n\tint thr_id = 0;\n\tint active_thr = atomic_load(&active_jetsam_threads);',
    'void\nmemorystatus_thread_wake()\n{\n\tint thr_id = 0;\n\tint active_thr = atomic_load(&active_jetsam_threads);\n\tif (jetsam_threads == NULL) {\n\t\treturn;\n\t}',
    'kern_memorystatus.c G14-E5 memorystatus_thread_wake NULL guard',
)
km_src = rep_once(
    km_src,
    '\tif ((was_dirty == TRUE && now_dirty == FALSE) ||\n'
    '\t    (was_dirty == FALSE && now_dirty == TRUE)) {',
    '\t/* G14-A2: ABI-safe 64-slot PID side-table warning on dirty->clean >=80% active limit (0B added to struct proc). */\n'
    '\tif (was_dirty == TRUE && now_dirty == FALSE && p->p_memstat_memlimit_active > 0) {\n'
    '\t\tstatic int elden_dirty_warn_pids[64];\n'
    '\t\tstatic unsigned elden_dirty_warn_next = 0u;\n'
    '\t\tconst uint64_t fp_bytes = get_task_phys_footprint(proc_task(p));\n'
    '\t\tconst uint64_t fp_mb = fp_bytes >> 20;\n'
    '\t\tconst uint64_t lim_mb = (uint64_t)(uint32_t)p->p_memstat_memlimit_active;\n'
    '\t\tif (lim_mb > 0 && fp_mb * 100ULL >= lim_mb * 80ULL) {\n'
    '\t\t\tconst int pid = proc_getpid(p);\n'
    '\t\t\tint seen = 0;\n'
    '\t\t\tfor (unsigned wi = 0; wi < 64u; ++wi) {\n'
    '\t\t\t\tif (elden_dirty_warn_pids[wi] == pid) { seen = 1; break; }\n'
    '\t\t\t}\n'
    '\t\t\tif (!seen) {\n'
    '\t\t\t\telden_dirty_warn_pids[elden_dirty_warn_next & 63u] = pid;\n'
    '\t\t\t\telden_dirty_warn_next++;\n'
    '\t\t\t\tprintf("ELDEN_MEMSTAT_HIGH_DIRTY_CLEAN pid=%d footprint_mb=%llu limit_mb=%llu\\n",\n'
    '\t\t\t\t    pid, (unsigned long long)fp_mb, (unsigned long long)lim_mb);\n'
    '\t\t\t}\n'
    '\t\t}\n'
    '\t}\n'
    '\tif ((was_dirty == TRUE && now_dirty == FALSE) ||\n'
    '\t    (was_dirty == FALSE && now_dirty == TRUE)) {',
    'kern_memorystatus.c G14-A2 ABI-safe dirty->clean 80pct warning',
)
km_src = rep_once(
    km_src,
    'static int memorystatus_highwater_enabled = 1;  /* Update the cached memlimit data. */',
    'static int memorystatus_highwater_enabled = 1;  /* Update the cached memlimit data. */\n'
    'static boolean_t proc_jetsam_state_is_active_locked(proc_t);\n'
    '#define P_MEMSTAT_NATIVE_GPU_CLIENT 0x00400000\n'
    '#define NATIVE_GPU_MEMLIMIT_DEFAULT_MB 512\n'
    'static int32_t\nnative_gpu_memlimit_floor_mb(void)\n{\n'
    '\tstatic int32_t floor_mb = -1;\n'
    '\tif (floor_mb < 0) {\n'
    '\t\tuint32_t arg = 1;\n'
    '\t\t(void)PE_parse_boot_argn("pagani-jetsam", &arg, sizeof(arg));\n'
    '\t\tfloor_mb = arg == 0 ? 0 : arg == 1 ? NATIVE_GPU_MEMLIMIT_DEFAULT_MB : (int32_t)MIN(MAX(arg, 64u), 4096u);\n'
    '\t}\n'
    '\treturn floor_mb;\n}\n'
    'static int32_t\nnative_gpu_memlimit_floored(int32_t limit_mb, int32_t floor_mb)\n{\n'
    '\treturn (limit_mb > 0 && limit_mb < floor_mb) ? floor_mb : limit_mb;\n}\n'
    'static void\nnative_gpu_memlimit_floor_locked(proc_t p, int32_t *active, int32_t *inactive)\n{\n'
    '\tif (!(p->p_memstat_state & P_MEMSTAT_NATIVE_GPU_CLIENT)) return;\n'
    '\tconst int32_t floor_mb = native_gpu_memlimit_floor_mb();\n'
    '\tif (floor_mb == 0) return;\n'
    '\t*active = native_gpu_memlimit_floored(*active, floor_mb);\n'
    '\t*inactive = native_gpu_memlimit_floored(*inactive, floor_mb);\n}\n'
    'void native_memorystatus_gpu_client(void);\n'
    'void\nnative_memorystatus_gpu_client(void)\n{\n'
    '\tproc_t p = current_proc();\n'
    '\tconst int32_t floor_mb = native_gpu_memlimit_floor_mb();\n'
    '\tif (p == PROC_NULL || floor_mb == 0) return;\n'
    '\tproc_list_lock();\n'
    '\tif ((p->p_memstat_state & (P_MEMSTAT_NATIVE_GPU_CLIENT | P_MEMSTAT_INTERNAL | P_MEMSTAT_TERMINATED)) || proc_list_exited(p)) {\n'
    '\t\tproc_list_unlock(); return;\n'
    '\t}\n'
    '\tp->p_memstat_state |= P_MEMSTAT_NATIVE_GPU_CLIENT;\n'
    '\tint32_t old_a = p->p_memstat_memlimit_active, old_i = p->p_memstat_memlimit_inactive;\n'
    '\tint32_t act = native_gpu_memlimit_floored(old_a, floor_mb);\n'
    '\tint32_t inact = native_gpu_memlimit_floored(old_i, floor_mb);\n'
    '\tboolean_t af = (p->p_memstat_state & P_MEMSTAT_MEMLIMIT_ACTIVE_FATAL) ? TRUE : FALSE;\n'
    '\tboolean_t inf = (p->p_memstat_state & P_MEMSTAT_MEMLIMIT_INACTIVE_FATAL) ? TRUE : FALSE;\n'
    '\tif (act != old_a || inact != old_i) {\n'
    '\t\tSET_ACTIVE_LIMITS_LOCKED(p, act, af);\n'
    '\t\tSET_INACTIVE_LIMITS_LOCKED(p, inact, inf);\n'
    '\t\tif (memorystatus_highwater_enabled) {\n'
    '\t\t\tboolean_t is_fatal = FALSE, use_active = FALSE;\n'
    '\t\t\tif (proc_jetsam_state_is_active_locked(p) == TRUE) { CACHE_ACTIVE_LIMITS_LOCKED(p, is_fatal); use_active = TRUE; }\n'
    '\t\t\telse { CACHE_INACTIVE_LIMITS_LOCKED(p, is_fatal); use_active = FALSE; }\n'
    '\t\t\t(void)task_set_phys_footprint_limit_internal(proc_task(p), (p->p_memstat_memlimit > 0) ? p->p_memstat_memlimit : -1, NULL, use_active, is_fatal);\n'
    '\t\t}\n'
    '\t}\n'
    '\tproc_list_unlock();\n}\n',
    'kern_memorystatus.c phone-gpu-client-memlimits helpers',
)
km_src = rep_once(
    km_src,
    '\t\t\tmemlimit_inactive = -1;\n\t\t\tmemlimit_inactive_is_fatal = TRUE;\n\t\t}\n',
    '\t\t\tmemlimit_inactive = -1;\n\t\t\tmemlimit_inactive_is_fatal = TRUE;\n\t\t}\n'
    '\t\tnative_gpu_memlimit_floor_locked(p, &memlimit_active, &memlimit_inactive);\n',
    'kern_memorystatus.c phone-gpu-client-memlimits update',
)
km_src = rep_once(
    km_src,
    '\tLCK_MTX_ASSERT(&proc_list_mlock, LCK_MTX_ASSERT_OWNED);\n\n\t/*\n\t * Store the active limit variants in the proc.\n\t */',
    '\tLCK_MTX_ASSERT(&proc_list_mlock, LCK_MTX_ASSERT_OWNED);\n'
    '\tnative_gpu_memlimit_floor_locked(p, &p_entry->memlimit_active, &p_entry->memlimit_inactive);\n\n'
    '\t/*\n\t * Store the active limit variants in the proc.\n\t */',
    'kern_memorystatus.c phone-gpu-client-memlimits set_internal',
)
km_c.write_text(km_src, encoding='utf-8')
j603 = dict(xres['603'])
j603['command'] = strip_ubsan_and_fp(list(xres['603']['command']))
xres_h30['603'] = j603
km_obj = WORK / 'kern_memorystatus.o'
compile_xnu_job(
    xres_h30, '603', km_obj, WORK, 'compile-kern_memorystatus-h35', env,
    replacements_by_basename={
        'kern_memorystatus.c': str(km_c),
        'kern_memorystatus.h': '/root/elden-r86-work/stage7-fullstack-wave42s1/p03_overlay/kern_memorystatus.h',
        'kern_memorystatus_notify.h': '/root/elden-r86-work/stage7-fullstack-wave42s1/p03_overlay/kern_memorystatus_notify.h',
    },
    cwd=XNU_BSD_CWD,
)
assert_zero_fp_simd_obj(km_obj, 'kern_memorystatus.o')
assert mod_init_size(km_obj) == 0
assert b'ELDEN_MEMSTAT_HIGH_DIRTY_CLEAN' in km_obj.read_bytes()

# Job 363: bsd/dev/unix_startup.c (G14-A4: desiredvnodes floor 32768)
us_c = g14_xnu_dir / 'unix_startup.c'
us_src = (XNU_CLEAN_SRC / 'bsd/dev/unix_startup.c').read_text('utf-8')
us_src = rep_once(
    us_src,
    '#ifdef CONFIG_VNODES\n'
    '\t\t\tif (desiredvnodes > CONFIG_VNODES) {\n'
    '\t\t\t\tdesiredvnodes = CONFIG_VNODES;\n'
    '\t\t\t}\n'
    '#endif\n'
    '\t\t}',
    '#ifdef CONFIG_VNODES\n'
    '\t\t\tif (desiredvnodes > CONFIG_VNODES) {\n'
    '\t\t\t\tdesiredvnodes = CONFIG_VNODES;\n'
    '\t\t\t}\n'
    '#endif\n'
    '\t\t\t/* G14-A4: Raise default vnode cache floor to 32768 on 12/16 GiB SM8750 iPadOS. */\n'
    '\t\t\tif (desiredvnodes < 32768) {\n'
    '\t\t\t\tdesiredvnodes = 32768;\n'
    '\t\t\t}\n'
    '\t\t}',
    'unix_startup.c G14-A4 desiredvnodes floor 32768',
)
us_c.write_text(us_src, encoding='utf-8')
j363 = dict(xres['363'])
j363['command'] = strip_ubsan_and_fp(list(xres['363']['command']))
xres_h30['363'] = j363
us_obj = WORK / 'unix_startup.o'
compile_xnu_job(
    xres_h30, '363', us_obj, WORK, 'compile-unix_startup-h35', env,
    replacements_by_basename={'unix_startup.c': str(us_c)},
    cwd=XNU_BSD_CWD,
)
assert_zero_fp_simd_obj(us_obj, 'unix_startup.o')
assert mod_init_size(us_obj) == 0
print(f'[PASS] 1e/6 Goal 14 XNU 4K objects rebuilt (kern_memorystatus.o G14-E5+A2 + unix_startup.o G14-A4 32768 vnodes, 0 FP/SIMD)', flush=True)

# Job 209 (osfmk/vm/vm_shared_region.c) + Job 677 (bsd/vm/vm_unix.c):
# H35f Wave 14.1-Pre: elden-screen-class (default 1, kill-switch =0) patches 4 bytes at
# 21H461 dyld_shared_cache_arm64.11 fileoff 0x531944 (mov w8, #-1 -> mov w8, #11) so
# MobileGestalt main-screen-class reports iPad Pro class 11 instead of -1 (null), keeping scale 2.0 stock.
sr_c = g14_xnu_dir / 'vm_shared_region.c'
sr_src = (XNU_CLEAN_SRC / 'osfmk/vm/vm_shared_region.c').read_text('utf-8')
sr_src = rep_once(
    sr_src,
    'int shared_region_version = 3;\n',
    'int shared_region_version = 3;\n'
    '\n'
    '#if CONFIG_CODE_DECRYPTION\n'
    'struct vnode;\n'
    'extern memory_object_t elden_screen_class_pager(\n'
    '\tvm_object_t file_object, uint64_t file_offset, uint64_t size,\n'
    '\tuint64_t unslid_address, struct vnode *vp,\n'
    '\tuint64_t *range_offset, uint64_t *range_size);\n'
    '#endif\n',
    'vm_shared_region.c elden_screen_class_pager decl',
)
sr_src = rep_once(
    sr_src,
    '\t\t\t\t\tmappings[i].sms_max_prot & VM_PROT_ALL,\n'
    '\t\t\t\t\tVM_INHERIT_DEFAULT);\n'
    '\t\t\t}\n'
    '\n'
    '\t\t\tif (kr == KERN_SUCCESS) {\n',
    '\t\t\t\t\tmappings[i].sms_max_prot & VM_PROT_ALL,\n'
    '\t\t\t\t\tVM_INHERIT_DEFAULT);\n'
    '#if CONFIG_CODE_DECRYPTION\n'
    '\t\t\t\tif (kr == KERN_SUCCESS &&\n'
    '\t\t\t\t    (mappings[i].sms_init_prot & VM_PROT_EXECUTE) &&\n'
    '\t\t\t\t    file_object != VM_OBJECT_NULL && srfmp->vp != NULL) {\n'
    '\t\t\t\t\tuint64_t sc_off = 0, sc_sz = 0;\n'
    '\t\t\t\t\tmemory_object_t sc_mo = elden_screen_class_pager(\n'
    '\t\t\t\t\t\tfile_object, mappings[i].sms_file_offset, mappings[i].sms_size,\n'
    '\t\t\t\t\t\tmappings[i].sms_address - srfmp->slide, srfmp->vp,\n'
    '\t\t\t\t\t\t&sc_off, &sc_sz);\n'
    '\t\t\t\t\tif (sc_mo != MEMORY_OBJECT_NULL) {\n'
    '\t\t\t\t\t\tvm_map_offset_t sc_addr = (vm_map_offset_t)(mappings[i].sms_address - sr_base_address) + sc_off;\n'
    '\t\t\t\t\t\tvm_map_kernel_flags_t sc_flags = VM_MAP_KERNEL_FLAGS_FIXED(.vmf_overwrite = true);\n'
    '\t\t\t\t\t\tsc_flags.vmkf_overwrite_immutable = true;\n'
    '\t\t\t\t\t\tkern_return_t sc_kr = vm_map_enter_mem_object(\n'
    '\t\t\t\t\t\t\tsr_map, &sc_addr, sc_sz, 0, sc_flags,\n'
    '\t\t\t\t\t\t\t(ipc_port_t)(uintptr_t)sc_mo, 0, TRUE,\n'
    '\t\t\t\t\t\t\tmappings[i].sms_init_prot & VM_PROT_ALL,\n'
    '\t\t\t\t\t\t\tmappings[i].sms_max_prot & VM_PROT_ALL,\n'
    '\t\t\t\t\t\t\tVM_INHERIT_DEFAULT);\n'
    '\t\t\t\t\t\tmemory_object_deallocate(sc_mo);\n'
    '\t\t\t\t\t\tif (sc_kr != KERN_SUCCESS) {\n'
    '\t\t\t\t\t\t\tprintf("ELDEN_SCREEN_CLASS map_enter failed kr=0x%x, left stock\\n", (unsigned int)sc_kr);\n'
    '\t\t\t\t\t\t}\n'
    '\t\t\t\t\t}\n'
    '\t\t\t\t}\n'
    '#endif\n'
    '\t\t\t}\n'
    '\n'
    '\t\t\tif (kr == KERN_SUCCESS) {\n',
    'vm_shared_region.c elden_screen_class_pager hook',
)
sr_c.write_text(sr_src, encoding='utf-8')
j209 = dict(xres['209'])
j209['command'] = strip_ubsan_and_fp(list(xres['209']['command']))
xres_h30['209'] = j209
sr_obj = WORK / 'vm_shared_region.o'
compile_xnu_job(
    xres_h30, '209', sr_obj, WORK, 'compile-vm_shared_region-h35f', env,
    replacements_by_basename={'vm_shared_region.c': str(sr_c)},
    cwd=XNU_OSFMK_CWD,
)
assert_zero_fp_simd_obj(sr_obj, 'vm_shared_region.o')
assert mod_init_size(sr_obj) == 0
assert b'ELDEN_SCREEN_CLASS' in sr_obj.read_bytes()

vu_c = g14_xnu_dir / 'vm_unix.c'
vu_src = (XNU_CLEAN_SRC / 'bsd/vm/vm_unix.c').read_text('utf-8')
vu_patch_snippet = (
    '\n#if CONFIG_CODE_DECRYPTION\n'
    '#include <kern/page_decrypt.h>\n'
    '#include <pexpert/pexpert.h>\n'
    '#include <os/atomic_private.h>\n'
    '\n'
    '#define ELDEN_SC_PAGE_VMADDR   0x1a0215000ULL\n'
    '#define ELDEN_SC_PAGE_FILEOFF  0x531000ULL\n'
    '#define ELDEN_SC_PAGE_SIZE     0x1000ULL\n'
    '#define ELDEN_SC_EDIT_FILEOFF  0x531944ULL\n'
    '#define ELDEN_SC_SIG_LEN       20u\n'
    '#define ELDEN_SC_UUID_OFF      0x58u\n'
    '\n'
    'static const uint8_t elden_sc_magic[16] = {\n'
    '\t\'d\', \'y\', \'l\', \'d\', \'_\', \'v\', \'1\', \' \', \' \', \' \', \'a\', \'r\', \'m\', \'6\', \'4\', 0\n'
    '};\n'
    'static const uint8_t elden_sc_uuid[16] = {\n'
    '\t0x70, 0x56, 0x7d, 0x89, 0x4c, 0xe6, 0x3e, 0xc6,\n'
    '\t0xa4, 0xde, 0xe7, 0xb4, 0xf4, 0xec, 0x60, 0x41\n'
    '};\n'
    'static const uint8_t elden_sc_stock[ELDEN_SC_SIG_LEN] = {\n'
    '\t0x08, 0x00, 0x80, 0x12,\n'
    '\t0xf6, 0x5f, 0x0c, 0x29,\n'
    '\t0xf5, 0x6b, 0x00, 0xb9,\n'
    '\t0x60, 0x02, 0x22, 0x1e,\n'
    '\t0xe0, 0xa3, 0x0d, 0x2d\n'
    '};\n'
    'static const uint8_t elden_sc_patch[4] = {\n'
    '\t0x68, 0x01, 0x80, 0x52\n'
    '};\n'
    'static uint32_t elden_sc_logged = 0;\n'
    '\n'
    'static int\n'
    'elden_screen_class_page(const void *src, void *dst, unsigned long long src_offset, __unused void *ops)\n'
    '{\n'
    '\tuint8_t *out = (uint8_t *)dst;\n'
    '\tbcopy(src, dst, ELDEN_SC_PAGE_SIZE);\n'
    '\tif (src_offset <= ELDEN_SC_EDIT_FILEOFF &&\n'
    '\t    ELDEN_SC_EDIT_FILEOFF + ELDEN_SC_SIG_LEN <= src_offset + ELDEN_SC_PAGE_SIZE) {\n'
    '\t\tsize_t off = (size_t)(ELDEN_SC_EDIT_FILEOFF - src_offset);\n'
    '\t\tif (memcmp(out + off, elden_sc_stock, ELDEN_SC_SIG_LEN) == 0) {\n'
    '\t\t\tmemcpy(out + off, elden_sc_patch, sizeof(elden_sc_patch));\n'
    '\t\t\tif (!(os_atomic_or_orig(&elden_sc_logged, 1u, relaxed) & 1u)) {\n'
    '\t\t\t\tprintf("ELDEN_SCREEN_CLASS patched=1 class=11\\n");\n'
    '\t\t\t}\n'
    '\t\t} else if (!(os_atomic_or_orig(&elden_sc_logged, 2u, relaxed) & 2u)) {\n'
    '\t\t\tprintf("ELDEN_SCREEN_CLASS patched=0 reason=page-bytes-mismatch off=0x%llx\\n", src_offset);\n'
    '\t\t}\n'
    '\t}\n'
    '\treturn 0;\n'
    '}\n'
    '\n'
    'memory_object_t elden_screen_class_pager(\n'
    '\tvm_object_t file_object, uint64_t file_offset, uint64_t size,\n'
    '\tuint64_t unslid_address, struct vnode *vp,\n'
    '\tuint64_t *range_offset, uint64_t *range_size);\n'
    'memory_object_t\n'
    'elden_screen_class_pager(\n'
    '\tvm_object_t file_object, uint64_t file_offset, uint64_t size,\n'
    '\tuint64_t unslid_address, struct vnode *vp,\n'
    '\tuint64_t *range_offset, uint64_t *range_size)\n'
    '{\n'
    '\tstatic int enabled = -1;\n'
    '\tif (enabled < 0) {\n'
    '\t\tunsigned arg = 1u;\n'
    '\t\t(void)PE_parse_boot_argn("elden-screen-class", &arg, sizeof(arg));\n'
    '\t\tenabled = (arg != 0u) ? 1 : 0;\n'
    '\t}\n'
    '\tif (!enabled || file_object == VM_OBJECT_NULL || vp == NULLVP) {\n'
    '\t\treturn MEMORY_OBJECT_NULL;\n'
    '\t}\n'
    '\tif (ELDEN_SC_PAGE_VMADDR < unslid_address ||\n'
    '\t    ELDEN_SC_PAGE_VMADDR + ELDEN_SC_PAGE_SIZE > unslid_address + size ||\n'
    '\t    ELDEN_SC_PAGE_FILEOFF < file_offset ||\n'
    '\t    ELDEN_SC_PAGE_FILEOFF + ELDEN_SC_PAGE_SIZE > file_offset + size) {\n'
    '\t\treturn MEMORY_OBJECT_NULL;\n'
    '\t}\n'
    '\tif ((ELDEN_SC_PAGE_VMADDR - unslid_address) != (ELDEN_SC_PAGE_FILEOFF - file_offset)) {\n'
    '\t\treturn MEMORY_OBJECT_NULL;\n'
    '\t}\n'
    '\tuint8_t header[ELDEN_SC_UUID_OFF + sizeof(elden_sc_uuid)];\n'
    '\tint resid = 0;\n'
    '\tint err = vn_rdwr(UIO_READ, vp, (caddr_t)header, (int)sizeof(header), 0, UIO_SYSSPACE,\n'
    '\t    IO_NODELOCKED, vfs_context_ucred(vfs_context_current()), &resid, current_proc());\n'
    '\tif (err != 0 || resid != 0 ||\n'
    '\t    memcmp(header, elden_sc_magic, sizeof(elden_sc_magic)) != 0 ||\n'
    '\t    memcmp(header + ELDEN_SC_UUID_OFF, elden_sc_uuid, sizeof(elden_sc_uuid)) != 0) {\n'
    '\t\treturn MEMORY_OBJECT_NULL;\n'
    '\t}\n'
    '\tuint8_t sig[ELDEN_SC_SIG_LEN];\n'
    '\tresid = 0;\n'
    '\terr = vn_rdwr(UIO_READ, vp, (caddr_t)sig, (int)sizeof(sig), (off_t)ELDEN_SC_EDIT_FILEOFF,\n'
    '\t    UIO_SYSSPACE, IO_NODELOCKED, vfs_context_ucred(vfs_context_current()), &resid, current_proc());\n'
    '\tif (err != 0 || resid != 0 || memcmp(sig, elden_sc_stock, sizeof(elden_sc_stock)) != 0) {\n'
    '\t\tif (!(os_atomic_or_orig(&elden_sc_logged, 2u, relaxed) & 2u)) {\n'
    '\t\t\tprintf("ELDEN_SCREEN_CLASS patched=0 reason=verify-mismatch err=%d\\n", err);\n'
    '\t\t}\n'
    '\t\treturn MEMORY_OBJECT_NULL;\n'
    '\t}\n'
    '\tstatic int sc_cookie = 0;\n'
    '\tstruct pager_crypt_info crypt_info = {\n'
    '\t\t.page_decrypt = elden_screen_class_page,\n'
    '\t\t.crypt_end = NULL,\n'
    '\t\t.crypt_ops = &sc_cookie,\n'
    '\t\t.crypt_refcnt = 0,\n'
    '\t};\n'
    '\tmemory_object_t mo = apple_protect_pager_setup(\n'
    '\t\tfile_object, ELDEN_SC_PAGE_FILEOFF, ELDEN_SC_PAGE_FILEOFF,\n'
    '\t\t&crypt_info, 0, ELDEN_SC_PAGE_SIZE, TRUE);\n'
    '\tif (mo == MEMORY_OBJECT_NULL) {\n'
    '\t\tprintf("ELDEN_SCREEN_CLASS patched=0 reason=pager-setup-failed\\n");\n'
    '\t\treturn MEMORY_OBJECT_NULL;\n'
    '\t}\n'
    '\t*range_offset = ELDEN_SC_PAGE_VMADDR - unslid_address;\n'
    '\t*range_size = ELDEN_SC_PAGE_SIZE;\n'
    '\treturn mo;\n'
    '}\n'
    '#endif /* CONFIG_CODE_DECRYPTION */\n'
)
vu_c.write_text(vu_src + vu_patch_snippet, encoding='utf-8')
j677 = dict(xres['677'])
j677['command'] = strip_ubsan_and_fp(list(xres['677']['command']))
xres_h30['677'] = j677
vu_obj = WORK / 'vm_unix.o'
compile_xnu_job(
    xres_h30, '677', vu_obj, WORK, 'compile-vm_unix-h35f', env,
    replacements_by_basename={'vm_unix.c': str(vu_c)},
    cwd=XNU_BSD_CWD,
)
assert_zero_fp_simd_obj(vu_obj, 'vm_unix.o')
assert mod_init_size(vu_obj) == 0
assert b'ELDEN_SCREEN_CLASS' in vu_obj.read_bytes()
print('[PASS] 1f/6 elden-screen-class XNU 4K objects rebuilt (vm_shared_region.o + vm_unix.o, 0 FP/SIMD, mod_init=0)', flush=True)

# ---------------------------------------------------------------------------
# 1g. Wave 14.1A-1 (H36a):
#     - k27 0066 + 0076 boot-args 4096 B expansion (pe_bootargs.c, kern_sysctl.c, kern_stackshot.c)
#     - 0044-x1e-mockfs-small-typenum.patch (vfs_conf.c FT_MOCKFS = 24)
#     - fuxi-memwired-booter-size-accounting.patch (machine_routines_common.c)
# ---------------------------------------------------------------------------
w14a_dir = WORK / 'xnu_w14a'
w14a_dir.mkdir()

pba_c = w14a_dir / 'pe_bootargs.c'
pba_c.write_text(
    '#include <pexpert/pexpert.h>\n'
    '#include <pexpert/boot.h>\n'
    '#include <pexpert/device_tree.h>\n'
    '#include "erhai_bootargs_policy.h"\n'
    'char *PE_boot_args_bootloader(void);\n'
    'size_t PE_boot_args_clip(char *buf, size_t size);\n'
    'void PE_boot_args_extend(void);\n'
    'void PE_boot_args_report(void);\n'
    '#ifndef __BUILDING_XNU_LIBRARY__\n'
    '#define ERHAI_BOOT_ARGS_ATTR __attribute__((section("__DATA, __const")))\n'
    '#else\n'
    '#define ERHAI_BOOT_ARGS_ATTR\n'
    '#endif\n'
    'static char erhai_boot_args[ERHAI_BOOT_ARGS_SIZE] ERHAI_BOOT_ARGS_ATTR;\n'
    'static struct { int done; int status; uint32_t prop_bytes; uint32_t tail_len; uint32_t total_len; uint32_t line_len; char name[ERHAI_BOOT_ARGS_NAME_SIZE]; } erhai_boot_args_state ERHAI_BOOT_ARGS_ATTR;\n'
    'char *PE_boot_args(void) { return (erhai_boot_args[0] != \'\\0\') ? erhai_boot_args : (char *)((boot_args *)PE_state.bootArgs)->CommandLine; }\n'
    'char *PE_boot_args_bootloader(void) { return (char *)((boot_args *)PE_state.bootArgs)->CommandLine; }\n'
    'size_t PE_boot_args_clip(char *buf, size_t size) { return erhai_bootargs_clip(buf, size, PE_boot_args()); }\n'
    'void PE_boot_args_extend(void) {\n'
    '\tchar selector[ERHAI_BOOT_ARGS_NAME_SIZE];\n'
    '\tDTEntry chosen; void const *value; unsigned int size; boolean_t have_selector;\n'
    '\tsize_t tail = 0, total = 0, n = 0;\n'
    '\tconst char *line = PE_boot_args_bootloader();\n'
    '\tif (erhai_boot_args_state.done) return;\n'
    '\terhai_boot_args_state.done = 1;\n'
    '\twhile (n + 1 < BOOT_LINE_LENGTH && line[n] != \'\\0\') n++;\n'
    '\terhai_boot_args_state.line_len = (uint32_t)n;\n'
    '\thave_selector = PE_parse_boot_arg_str(ERHAI_BOOT_ARGS_PROP, selector, sizeof(selector));\n'
    '\terhai_boot_args_state.status = erhai_bootargs_property(have_selector ? selector : NULL, erhai_boot_args_state.name);\n'
    '\tif (erhai_boot_args_state.status != 0) return;\n'
    '\tif (SecureDTLookupEntry(NULL, "/chosen", &chosen) != kSuccess ||\n'
    '\t    SecureDTGetProperty(chosen, erhai_boot_args_state.name, &value, &size) != kSuccess) {\n'
    '\t\terhai_boot_args_state.status = have_selector ? SM8750_BA_MISSING : SM8750_BA_NONE;\n'
    '\t\treturn;\n'
    '\t}\n'
    '\terhai_boot_args_state.prop_bytes = size;\n'
    '\terhai_boot_args_state.status = erhai_bootargs_merge(erhai_boot_args, sizeof(erhai_boot_args), line, BOOT_LINE_LENGTH,\n'
    '\t    (const unsigned char *)value, size, &tail, &total);\n'
    '\terhai_boot_args_state.tail_len = (uint32_t)tail;\n'
    '\terhai_boot_args_state.total_len = (uint32_t)total;\n'
    '}\n'
    'void PE_boot_args_report(void) {\n'
    '\tstatic int reported;\n'
    '\tif (reported || !erhai_boot_args_state.done) return;\n'
    '\treported = 1;\n'
    '\tconst char *name = erhai_boot_args_state.name;\n'
    '\tswitch (erhai_boot_args_state.status) {\n'
    '\tcase SM8750_BA_APPENDED: printf("erhai-boot-args: /chosen/%s (%u bytes): %u bytes appended, boot-args %u bytes (line %u)\\n", name, erhai_boot_args_state.prop_bytes, erhai_boot_args_state.tail_len, erhai_boot_args_state.total_len, erhai_boot_args_state.line_len); break;\n'
    '\tcase SM8750_BA_OFF: printf("erhai-boot-args: off (erhai-boot-args=0), boot-args %u bytes\\n", erhai_boot_args_state.line_len); break;\n'
    '\tcase SM8750_BA_BAD_SET: printf("erhai-boot-args: bad selector, nothing appended\\n"); break;\n'
    '\tcase SM8750_BA_MISSING: printf("erhai-boot-args: no /chosen/%s, nothing appended, boot-args %u bytes\\n", name, erhai_boot_args_state.line_len); break;\n'
    '\tcase SM8750_BA_EMPTY: printf("erhai-boot-args: /chosen/%s empty, nothing appended\\n", name); break;\n'
    '\tcase SM8750_BA_BAD_CHAR: printf("erhai-boot-args: /chosen/%s non-ASCII, nothing appended\\n", name); break;\n'
    '\tcase SM8750_BA_TOO_LONG: printf("erhai-boot-args: /chosen/%s too long (%u of %u), nothing appended\\n", name, erhai_boot_args_state.total_len, ERHAI_BOOT_ARGS_SIZE - 1); break;\n'
    '\tdefault: break;\n'
    '\t}\n'
    '}\n',
    encoding='utf-8',
)
j971 = dict(xres['971'])
j971['command'] = strip_ubsan_and_fp(list(xres['971']['command']))
xres_h30['971'] = j971
pba_obj = WORK / 'pe_bootargs.o'
compile_xnu_job(
    xres_h30, '971', pba_obj, WORK, 'compile-pe_bootargs-h36a', env,
    replacements_by_basename={'pe_bootargs.c': str(pba_c)},
    extra_includes=[MAIN_REPO / 'patches/xnu'],
    cwd=XNU_DEV_BASE / 'pexpert/DEVELOPMENT',
)
assert_zero_fp_simd_obj(pba_obj, 'pe_bootargs.o')
assert mod_init_size(pba_obj) == 0

ksy_c = w14a_dir / 'kern_sysctl.c'
ksy_src = (XNU_CLEAN_SRC / 'bsd/kern/kern_sysctl.c').read_text('utf-8')
ksy_src = rep_once(
    ksy_src,
    '\tstrlcpy(buf, PE_boot_args(), BOOT_LINE_LENGTH);\n'
    '\terror = sysctl_io_string(req, buf, BOOT_LINE_LENGTH, 0, NULL);',
    '#if defined(__arm64__)\n'
    '\textern size_t PE_boot_args_clip(char *buf, size_t size);\n'
    '\tPE_boot_args_clip(buf, sizeof(buf));\n'
    '#else\n'
    '\tstrlcpy(buf, PE_boot_args(), BOOT_LINE_LENGTH);\n'
    '#endif\n'
    '\terror = sysctl_io_string(req, buf, BOOT_LINE_LENGTH, 0, NULL);',
    '0066 kern_sysctl.c PE_boot_args_clip',
)
ksy_src = rep_once(
    ksy_src,
    'SYSCTL_PROC(_kern, OID_AUTO, bootargs,\n'
    '    CTLFLAG_LOCKED | CTLFLAG_RD | CTLFLAG_KERN | CTLTYPE_STRING,\n'
    '    NULL, 0,\n'
    '    sysctl_sysctl_bootargs, "A", "bootargs");',
    'SYSCTL_PROC(_kern, OID_AUTO, bootargs,\n'
    '    CTLFLAG_LOCKED | CTLFLAG_RD | CTLFLAG_KERN | CTLTYPE_STRING,\n'
    '    NULL, 0,\n'
    '    sysctl_sysctl_bootargs, "A", "bootargs");\n'
    '#if defined(__arm64__)\n'
    'STATIC int\n'
    'sysctl_erhai_bootargs(__unused struct sysctl_oid *oidp, __unused void *arg1, __unused int arg2, struct sysctl_req *req)\n'
    '{\n'
    '\treturn sysctl_io_string(req, PE_boot_args(), 0, 0, NULL);\n'
    '}\n'
    'SYSCTL_PROC(_kern, OID_AUTO, erhai_bootargs,\n'
    '    CTLFLAG_LOCKED | CTLFLAG_RD | CTLFLAG_KERN | CTLTYPE_STRING,\n'
    '    NULL, 0,\n'
    '    sysctl_erhai_bootargs, "A", "Merged boot arguments (0066 ADT tail)");\n'
    '#endif',
    '0076 kern_sysctl.c kern.erhai_bootargs',
)
ksy_c.write_text(ksy_src, encoding='utf-8')
j601 = dict(xres['601'])
j601['command'] = strip_ubsan_and_fp(list(xres['601']['command']))
xres_h30['601'] = j601
ksy_obj = WORK / 'kern_sysctl.o'
compile_xnu_job(
    xres_h30, '601', ksy_obj, WORK, 'compile-kern_sysctl-h36a', env,
    replacements_by_basename={'kern_sysctl.c': str(ksy_c)},
    cwd=XNU_BSD_CWD,
)
assert_zero_fp_simd_obj(ksy_obj, 'kern_sysctl.o')
assert mod_init_size(ksy_obj) == 0
assert b'erhai_bootargs' in ksy_obj.read_bytes()

stk_c = w14a_dir / 'kern_stackshot.c'
stk_src = (XNU_CLEAN_SRC / 'osfmk/kern/kern_stackshot.c').read_text('utf-8')
stk_src = rep_once(
    stk_src,
    '\t\tlength_to_copy =  MIN((uint32_t)(strlen(PE_boot_args()) + 1), BOOT_LINE_LENGTH);\n'
    '\t\tkcd_exit_on_error(kcdata_push_data(stackshot_kcdata_p, STACKSHOT_KCTYPE_BOOTARGS, length_to_copy, PE_boot_args()));',
    '#if defined(__arm64__)\n'
    '\t\textern char *PE_boot_args_bootloader(void);\n'
    '\t\tlength_to_copy = MIN((uint32_t)(strlen(PE_boot_args_bootloader()) + 1), BOOT_LINE_LENGTH);\n'
    '\t\tkcd_exit_on_error(kcdata_push_data(stackshot_kcdata_p, STACKSHOT_KCTYPE_BOOTARGS, length_to_copy, PE_boot_args_bootloader()));\n'
    '#else\n'
    '\t\tlength_to_copy =  MIN((uint32_t)(strlen(PE_boot_args()) + 1), BOOT_LINE_LENGTH);\n'
    '\t\tkcd_exit_on_error(kcdata_push_data(stackshot_kcdata_p, STACKSHOT_KCTYPE_BOOTARGS, length_to_copy, PE_boot_args()));\n'
    '#endif',
    '0066 kern_stackshot.c PE_boot_args_bootloader',
)
stk_c.write_text(stk_src, encoding='utf-8')
j4 = dict(xres['4'])
j4['command'] = strip_ubsan_and_fp(list(xres['4']['command']))
xres_h30['4'] = j4
stk_obj = WORK / 'kern_stackshot.o'
compile_xnu_job(
    xres_h30, '4', stk_obj, WORK, 'compile-kern_stackshot-h36a', env,
    replacements_by_basename={'kern_stackshot.c': str(stk_c)},
    cwd=XNU_OSFMK_CWD,
)
assert_zero_fp_simd_obj(stk_obj, 'kern_stackshot.o')
assert mod_init_size(stk_obj) == 0

vfs_c = w14a_dir / 'vfs_conf.c'
vfs_src = (XNU_CLEAN_SRC / 'bsd/vfs/vfs_conf.c').read_text('utf-8')
vfs_src = rep_once(
    vfs_src,
    '\tFT_MOCKFS  = 0x6D6F636B\n};\n\nint fstypenumstart = FT_BINDFS + 1;',
    '\tFT_MOCKFS = 24\n};\n\n#if MOCKFS\nint fstypenumstart = FT_MOCKFS + 1;\n#else\nint fstypenumstart = FT_BINDFS + 1;\n#endif',
    '0044 vfs_conf.c FT_MOCKFS=24',
)
vfs_c.write_text(vfs_src, encoding='utf-8')
j375 = dict(xres['375'])
j375['command'] = strip_ubsan_and_fp(list(xres['375']['command']))
xres_h30['375'] = j375
vfs_obj = WORK / 'vfs_conf.o'
compile_xnu_job(
    xres_h30, '375', vfs_obj, WORK, 'compile-vfs_conf-h36a', env,
    replacements_by_basename={'vfs_conf.c': str(vfs_c)},
    cwd=XNU_BSD_CWD,
)
assert_zero_fp_simd_obj(vfs_obj, 'vfs_conf.o')
assert mod_init_size(vfs_obj) == 0

mrc_c = w14a_dir / 'machine_routines_common.c'
mrc_src = (XNU_CLEAN_SRC / 'osfmk/arm/machine_routines_common.c').read_text('utf-8')
mrc_src = rep_once(
    mrc_src,
    '\tsize -= BootArgs->memSize;\n',
    '\tif (BootArgs->memSizeActual != 0 && size < BootArgs->memSize) {\n'
    '\t\treturn 0;\n'
    '\t}\n'
    '\tsize -= BootArgs->memSize;\n',
    'fuxi-memwired machine_routines_common.c',
)
mrc_c.write_text(mrc_src, encoding='utf-8')
j308 = dict(xres['308'])
j308['command'] = strip_ubsan_and_fp(list(xres['308']['command']))
xres_h30['308'] = j308
mrc_obj = WORK / 'machine_routines_common.o'
compile_xnu_job(
    xres_h30, '308', mrc_obj, WORK, 'compile-machine_routines_common-h36a', env,
    replacements_by_basename={'machine_routines_common.c': str(mrc_c)},
    cwd=XNU_OSFMK_CWD,
)
assert_zero_fp_simd_obj(mrc_obj, 'machine_routines_common.o')
assert mod_init_size(mrc_obj) == 0
print('[PASS] 1g/6 Wave 14.1A-1 XNU 4K objects rebuilt (0066/0076 boot-args + 0044 FT_MOCKFS + fuxi-memwired, 0 FP/SIMD, mod_init=0)', flush=True)


# ---------------------------------------------------------------------------
# 2. libShengUfs.a:
#    - G8-01: eldenSmpHoldDaily() continuous watchdog pet in Daily Mode (no sh=600 cutoff!)
#    - Preserves H29 PR #22 streaming PRDT + PR #21 + B1-K8 persistent deadline + Daily Mode state=5
# ---------------------------------------------------------------------------
ufs_src_dir = WORK / 'ufs_src'
shutil.copytree(H24_WORK / 'ufs_src', ufs_src_dir)
sdam_p = ufs_src_dir / 'EldenSdamRecovery.inc'
sdam_txt = sdam_p.read_text('utf-8')
assert sdam_txt.count('118111600640ULL') >= 2 and 'elden_data_rpc_ready()' in sdam_txt
sdam_txt = rep_once(
    sdam_txt,
    'extern "C" unsigned elden_recovery_deadline_remaining(void){\n'
    '  if(__atomic_load_n(&gEldenDeadline.state,__ATOMIC_ACQUIRE)!=1||!eldenDeadlineDataReady()||\n'
    '     __atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)!=0)return 0;\n'
    '  uint64_t now=eldenDeadlineCounter();return now<gEldenDeadline.expires?(unsigned)((gEldenDeadline.expires-now)/19200000ULL):0;\n'
    '}',
    'extern "C" unsigned elden_recovery_deadline_remaining(void){\n'
    '  const unsigned st=__atomic_load_n(&gEldenDeadline.state,__ATOMIC_ACQUIRE);\n'
    '  if(!eldenDeadlineDataReady()||__atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)!=0)return 0;\n'
    '  if(st==5u)return 86400u;\n'
    '  if(st!=1u)return 0;\n'
    '  uint64_t now=eldenDeadlineCounter();return now<gEldenDeadline.expires?(unsigned)((gEldenDeadline.expires-now)/19200000ULL):0;\n'
    '}',
    'EldenSdamRecovery.inc G6-8 deadline_remaining state==5',
)
sdam_txt = rep_once(
    sdam_txt,
    '  if(!seconds)return;\n'
    '  if(seconds<90||seconds>3600){eldenSdamLog("\\nELDEN_RECOVERY DEADLINE_REFUSED: seconds outside 90..3600\\n");return;}',
    '  if(!seconds){\n'
    '    gEldenDeadline.processor=current_processor();\n'
    '    gEldenDeadline.expires=0;\n'
    '    __atomic_store_n(&gEldenDeadline.state,5u,__ATOMIC_RELEASE);\n'
    '    char line[160];snprintf(line,sizeof(line),"\\nELDEN_RECOVERY DEADLINE_DISABLED session=%s mode=daily; USB RPC + manual shutdown active\\n",gEldenSdam.session);eldenSdamLog(line);\n'
    '    return;\n'
    '  }\n'
    '  if(seconds<90||seconds>3600){eldenSdamLog("\\nELDEN_RECOVERY DEADLINE_REFUSED: seconds outside 90..3600\\n");return;}',
    'EldenSdamRecovery.inc G6-8 Daily Mode state==5',
)
sdam_txt = rep_once(
    sdam_txt,
    '  thread_deallocate(t);char line[140];snprintf(line,sizeof(line),"\\nELDEN_RECOVERY DEADLINE_ARMED session=%s seconds=%u RAM-only; independent of USB\\n",gEldenSdam.session,seconds);eldenSdamLog(line);',
    '  thread_deallocate(t);char line[140];snprintf(line,sizeof(line),"\\nELDEN_RECOVERY DEADLINE_ARMED session=%s seconds=%u persistent-safe; independent of USB\\n",gEldenSdam.session,seconds);eldenSdamLog(line);',
    'EldenSdamRecovery.inc B1-K8 persistent-safe log',
)
sdam_txt = rep_once(
    sdam_txt,
    '  if(smp||gEldenDeadline.state!=1||!elden_recovery_armed())return;',
    '  if(smp||(gEldenDeadline.state!=1&&gEldenDeadline.state!=5)||!elden_recovery_armed())return;',
    'EldenSdamRecovery.inc G6-8 vdog allow state==5',
)
sdam_txt = rep_once(
    sdam_txt,
    '  if(smp!=1||self!=1||cpus<2||cpus>8||gEldenDeadline.state!=1||!elden_recovery_armed())return;',
    '  if(smp!=1||self!=1||cpus<2||cpus>8||(gEldenDeadline.state!=1&&gEldenDeadline.state!=5)||!elden_recovery_armed())return;',
    'EldenSdamRecovery.inc G6-8 smpGuard allow state==5',
)
# G8-01: Daily Mode continuous watchdog pet when sh=600 is omitted and gEldenDeadline.state == 5
sdam_txt = rep_once(
    sdam_txt,
    'static __attribute__((noinline)) void eldenSmpHoldWindow(uint32_t mask)',
    'static __attribute__((noinline)) void eldenSmpHoldDaily(uint32_t mask)\n'
    '{\n'
    '  char line[180];unsigned rounds=0;\n'
    '  snprintf(line,sizeof(line),"\\nELDEN_SMP HOLD_DAILY mask=%x; continuous pet, no timer cutoff\\n",mask);eldenSdamLog(line);\n'
    '  for(;;){\n'
    '    IOSleep(1000);\n'
    '    __atomic_store_n(&gEldenSmpLease,0ULL,__ATOMIC_RELEASE);\n'
    '    if(__atomic_load_n(&gEldenSmpPanic,__ATOMIC_ACQUIRE))return;\n'
    '    uint32_t online=1;int error=__atomic_load_n(&gEldenSmpWorkFailed,__ATOMIC_ACQUIRE)!=0;\n'
    '    for(unsigned i=1;i<gEldenSmpCount;i++){\n'
    '      if(armcpu_smp_step[i]==7&&!armcpu_smp_fail[i])online|=1u<<i;\n'
    '      if(armcpu_smp_fail[i]||armcpu_smp_psci_rc[i])error=1;\n'
    '    }\n'
    '    /* G14-R4: Daily Mode MUST NOT stop watchdog petting on USB unplug/DTR drop or serial contention!\n'
    '     * Only stop on panic (checked above), explicit shutdown/reboot RPC, or secondary CPU failure. */\n'
    '    const bool rpc_stop=(__atomic_load_n(&gEldenRpcState,__ATOMIC_ACQUIRE)!=0);\n'
    '    if(rpc_stop||online!=mask||error){\n'
    '      snprintf(line,sizeof(line),"\\nELDEN_SMP HOLD_DAILY_END rpc=%u online=%x err=%d; stop-pet\\n",rpc_stop?1u:0u,online,error);eldenSdamLog(line);return;\n'
    '    }\n'
    '    int rc=elden_vdog_pet(&gEldenVdog,eldenSmpSmc,nullptr);\n'
    '    if(rc){eldenVdogTrialReport("DAILY_PET_FAILED",rc);return;}\n'
    '    if(__atomic_load_n(&gEldenSmpPanic,__ATOMIC_ACQUIRE))return;\n'
    '    __atomic_store_n(&gEldenSmpLease,eldenDeadlineCounter()+19200000ULL,__ATOMIC_RELEASE);\n'
    '    if(++rounds%60==0){\n'
    '      snprintf(line,sizeof(line),"\\nELDEN_SMP HOLD_DAILY uptime-s=%u online=%x\\n",rounds,online);eldenSdamLog(line);\n'
    '    }\n'
    '  }\n'
    '}\n'
    'static __attribute__((noinline)) void eldenSmpHoldWindow(uint32_t mask)',
    'EldenSdamRecovery.inc G8-01 eldenSmpHoldDaily impl',
)
sdam_txt = rep_once(
    sdam_txt,
    '    if(action==EldenSmpQualified&&gEldenSmpHoldSeconds){\n'
    '      eldenSmpHoldWindow(policy.mask);\n'
    '      __atomic_store_n(&gEldenSmpLease,0ULL,__ATOMIC_RELEASE);\n'
    '      thread_terminate(current_thread());return;\n'
    '    }',
    '    if(action==EldenSmpQualified&&(gEldenSmpHoldSeconds||__atomic_load_n(&gEldenDeadline.state,__ATOMIC_ACQUIRE)==5u)){\n'
    '      if(gEldenSmpHoldSeconds)eldenSmpHoldWindow(policy.mask);\n'
    '      else eldenSmpHoldDaily(policy.mask);\n'
    '      __atomic_store_n(&gEldenSmpLease,0ULL,__ATOMIC_RELEASE);\n'
    '      thread_terminate(current_thread());return;\n'
    '    }',
    'EldenSdamRecovery.inc G8-01 dispatch eldenSmpHoldDaily when sh omitted in Daily Mode',
)
sdam_p.write_text(sdam_txt, encoding='utf-8')

# R2-UFS-02: Patch EldenUfsCompletion.inc with clean UFS shutdown (drain 0x58 -> SYNCHRONIZE CACHE(10) -> IE=0 -> AHIT=0 -> RUN=0)
ufsc_p = ufs_src_dir / 'EldenUfsCompletion.inc'
ufsc_txt = ufsc_p.read_text('utf-8')
ufsc_txt = rep_once(
    ufsc_txt,
    'extern "C" void elden_ufs_queue_halt(){\n'
    '    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);eldenUfsIrqStop();\n'
    '    // Called after reboot_kernel\'s filesystem synchronization. No lock or\n'
    '    // allocation in halt context; all uncertain DMA allocations remain alive.\n'
    '    thread_wakeup((event_t)&gQueuePool);\n'
    '}',
    'static IOReturn hostScsiDir(const UfsSlot &slot,uint8_t lun,const uint8_t *cdb,unsigned cdbLength,unsigned direction,uint32_t dataBytes,uint32_t timeoutUs,uint32_t *scsiStatus,const UfsPrd *prd,unsigned prds,const void *buffer);\n'
    'static __attribute__((noinline)) IOReturn eldenUfsHaltSyncCache(void){\n'
    '    if(!__atomic_load_n(&gHost.ready,__ATOMIC_ACQUIRE)||!gHost.hc||queueFailed()||queueFinalStop())\n'
    '        return kIOReturnNotReady;\n'
    '    uint8_t cdb[10]={0x35};\n'
    '    IOReturn last=kIOReturnNotReady;\n'
    '    for(unsigned attempt=0;attempt<2u;++attempt){\n'
    '        NativeSlotGuard guard;\n'
    '        if(!guard.valid)return kIOReturnNotReady;\n'
    '        uint32_t scsi=0;\n'
    '        last=hostScsiDir(guard.slot,0u,cdb,10u,0u,0u,500000u,&scsi,nullptr,0u,nullptr);\n'
    '        if(last==kIOReturnSuccess)return kIOReturnSuccess;\n'
    '        if(queueFailed()||queueFinalStop())break;\n'
    '    }\n'
    '    return last;\n'
    '}\n'
    'extern "C" void elden_ufs_queue_halt(){\n'
    '    eldenUfsIrqStop();\n'
    '    if(gHost.hc){\n'
    '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
    '    }\n'
    '    if(gHost.ready&&gHost.hc&&!read32(gHost.hc,0x58)){\n'
    '        (void)eldenUfsHaltSyncCache();\n'
    '    }\n'
    '    __atomic_store_n(&gQueueFinalStop,1u,__ATOMIC_RELEASE);\n'
    '    thread_wakeup((event_t)&gQueuePool);\n'
    '    if(gHost.hc){\n'
    '        for(unsigned w=0;w<50000u&&read32(gHost.hc,0x58);++w)IODelay(10);\n'
    '        const uint32_t saved_ahit=read32(gHost.hc,0x18);\n'
    '        (void)saved_ahit;\n'
    '        hostWrite(0x24,0u);\n'
    '        hostWrite(0x18,0u);\n'
    '        hostWrite(0x60,0u);\n'
    '        for(unsigned w=0;w<10000u&&(read32(gHost.hc,0x60)&1u);++w)IODelay(10);\n'
    '    }\n'
    '}',
    'EldenUfsCompletion.inc R2-UFS-02 clean UFS shutdown',
)
ufsc_p.write_text(ufsc_txt, encoding='utf-8')

rc_p = ufs_src_dir / 'RootCommands.h'
rc_txt = rc_p.read_text('utf-8')
rc_txt = rep_once(
    rc_txt,
    '  const bool scopedData=eldenDataCommandAllowed(lun,cdb,cdbLength,direction,dataBytes);',
    '  const bool wholeLunSync=(direction==0&&dataBytes==0&&cdbLength==10&&cdb[0]==0x35&&!cdb[1]&&!cdb[2]&&!cdb[3]&&!cdb[4]&&!cdb[5]&&!cdb[6]&&!cdb[7]&&!cdb[8]&&!cdb[9]);\n'
    '  const bool scopedData=wholeLunSync||eldenDataCommandAllowed(lun,cdb,cdbLength,direction,dataBytes);',
    'RootCommands.h R2-UFS-02 short-circuit whole-LUN SYNCHRONIZE CACHE(10) 0x35 past closed data fence',
)
rc_txt = rep_once(
    rc_txt,
    'static IOReturn hostIssue (const UfsSlot &slot, uint32_t direction, uint32_t dataBytes, uint32_t timeoutUs, uint64_t *deadline,',
    'static unsigned nativeBuildPrdsToTable(const void *buffer,uint64_t bytes,uint32_t *table);\n'
    'static IOReturn hostIssue (const UfsSlot &slot, uint32_t direction, uint32_t dataBytes, uint32_t timeoutUs, uint64_t *deadline,',
    'RootCommands.h fwd decl nativeBuildPrdsToTable',
)
rc_txt = rep_once(
    rc_txt,
    '  if (dataBytes) {\n'
    '    uint32_t *table = reinterpret_cast<uint32_t *> (slot.ucd + kPrdtOffset);\n'
    '    uint64_t sum = 0;\n'
    '    for (unsigned i = 0; i < entries; ++i) {\n'
    '      const uint64_t address = prds ? prd[i].addr : slot.dataPhys;\n'
    '      const uint32_t bytes = prds ? prd[i].bytes : dataBytes;\n'
    '      if (!bytes || bytes > kPrdMax || (bytes & 3) || (address & 3)) return kIOReturnBadArgument;\n'
    '      table[4 * i] = static_cast<uint32_t> (address);\n'
    '      table[4 * i + 1] = static_cast<uint32_t> (address >> 32);\n'
    '      table[4 * i + 2] = 0;\n'
    '      table[4 * i + 3] = bytes - 1;\n'
    '      sum += bytes;\n'
    '    }\n'
    '    if (sum != dataBytes) return kIOReturnBadArgument;\n'
    '  }',
    '  if (dataBytes) {\n'
    '    uint32_t *table = reinterpret_cast<uint32_t *> (slot.ucd + kPrdtOffset);\n'
    '    if (prds && !prd) {\n'
    '      if (nativeBuildPrdsToTable(buffer, dataBytes, table) != prds) return kIOReturnBadArgument;\n'
    '    } else {\n'
    '      uint64_t sum = 0;\n'
    '      for (unsigned i = 0; i < entries; ++i) {\n'
    '        const uint64_t address = prds ? prd[i].addr : slot.dataPhys;\n'
    '        const uint32_t bytes = prds ? prd[i].bytes : dataBytes;\n'
    '        if (!bytes || bytes > kPrdMax || (bytes & 3) || (address & 3)) return kIOReturnBadArgument;\n'
    '        table[4 * i] = static_cast<uint32_t> (address);\n'
    '        table[4 * i + 1] = static_cast<uint32_t> (address >> 32);\n'
    '        table[4 * i + 2] = 0;\n'
    '        table[4 * i + 3] = bytes - 1;\n'
    '        sum += bytes;\n'
    '      }\n'
    '      if (sum != dataBytes) return kIOReturnBadArgument;\n'
    '    }\n'
    '  }',
    'RootCommands.h hostIssue stream PRDT directly to slot.ucd',
)
rc_txt = rep_once(
    rc_txt,
    'static unsigned nativeBuildPrds(const void *buffer,uint64_t bytes,UfsPrd *out){\n'
    '    if(!buffer||!out||!bytes||bytes>kXferMax)return 0;\n'
    '    uintptr_t address=reinterpret_cast<uintptr_t>(buffer);\n'
    '    unsigned count=__atomic_load_n(&gSnapshotCount,__ATOMIC_ACQUIRE);\n'
    '    for(unsigned i=0;i<count;i++){\n'
    '        EldenSnapshot &s=gSnapshots[i];uintptr_t base=reinterpret_cast<uintptr_t>(s.bytes);\n'
    '        if(address<base||address-base>s.length||bytes>s.length-(address-base))continue;\n'
    '        struct Page {EldenSnapshot *s;uint64_t offset;} context={&s,address-base};\n'
    '        auto map=[](void *opaque,uint64_t offset)->uint64_t{\n'
    '            auto *p=static_cast<Page*>(opaque);return nativeSnapshotPage(p->s,p->offset+offset);\n'
    '        };\n'
    '        EldenUfsPrdtPlan plan;\n'
    '        if(!elden_ufs_prdt_build(address,bytes,s.length-context.offset,gDmaLimit,map,&context,&plan))return 0;\n'
    '        for(unsigned n=0;n<plan.count;n++){out[n].addr=plan.entries[n].address;out[n].bytes=plan.entries[n].bytes;}\n'
    '        return plan.count;\n'
    '    }\n'
    '    return 0; // ordinary caller memory retains the existing owned bounce path\n'
    '}\n'
    'static IOReturn hostRead4k(uint8_t lun,uint64_t lba,uint32_t blocks,void *dst){\n'
    '    if(!queueReady()||!dst||!blocks||lba>0xffffffffULL-(blocks-1))return kIOReturnBadArgument;\n'
    '    UfsPrd prd[kMaxPrds];unsigned prds=blocks<=kXferMax/4096?nativeBuildPrds(dst,uint64_t(blocks)*4096,prd):0;',
    'static unsigned nativeBuildPrdsToTable(const void *buffer,uint64_t bytes,uint32_t *table){\n'
    '    if(!buffer||!bytes||(bytes&4095u)||bytes>kXferMax||(reinterpret_cast<uintptr_t>(buffer)&4095u))return 0;\n'
    '    uintptr_t address=reinterpret_cast<uintptr_t>(buffer);\n'
    '    unsigned scount=__atomic_load_n(&gSnapshotCount,__ATOMIC_ACQUIRE);\n'
    '    for(unsigned i=0;i<scount;i++){\n'
    '        EldenSnapshot &s=gSnapshots[i];uintptr_t base=reinterpret_cast<uintptr_t>(s.bytes);\n'
    '        if(address<base||address-base>s.length||bytes>s.length-(address-base))continue;\n'
    '        const uint64_t startOff=address-base;\n'
    '        unsigned count=0;\n'
    '        uint64_t prevAddr=0;\n'
    '        uint32_t prevBytes=0;\n'
    '        for(uint64_t at=0;at<bytes;at+=4096ULL){\n'
    '            const uint64_t pa=nativeSnapshotPage(&s,startOff+at);\n'
    '            if(!pa||(pa&4095ULL)||(gDmaLimit&&pa>=gDmaLimit))return 0;\n'
    '            if(count&&prevAddr+prevBytes==pa&&prevBytes+4096u<=kPrdMax){\n'
    '                prevBytes+=4096u;\n'
    '                if(table)table[4*(count-1)+3]=prevBytes-1u;\n'
    '            }else{\n'
    '                if(count==kMaxPrds)return 0;\n'
    '                prevAddr=pa;prevBytes=4096u;\n'
    '                if(table){\n'
    '                    table[4*count]=static_cast<uint32_t>(pa);\n'
    '                    table[4*count+1]=static_cast<uint32_t>(pa>>32);\n'
    '                    table[4*count+2]=0u;\n'
    '                    table[4*count+3]=4095u;\n'
    '                }\n'
    '                ++count;\n'
    '            }\n'
    '        }\n'
    '        return count;\n'
    '    }\n'
    '    return 0;\n'
    '}\n'
    'static IOReturn hostRead4kSingle(uint8_t lun,uint64_t lba,uint32_t blocks,void *dst,unsigned prds){\n'
    '    NativeSlotGuard guard;if(!guard.valid)return kIOReturnNotReady;\n'
    '    const UfsSlot &slot=guard.slot;slot.diagnostic->lba=lba;\n'
    '    __atomic_fetch_add(prds?&gDirectCommands:&gStagedCommands,1ull,__ATOMIC_RELAXED);\n'
    '    uint8_t cdb[10]={0x28,0,uint8_t(lba>>24),uint8_t(lba>>16),uint8_t(lba>>8),uint8_t(lba),0,uint8_t(blocks>>8),uint8_t(blocks),0};\n'
    '    uint32_t scsi=0;\n'
    '    IOReturn result=hostScsiDir(slot,lun,cdb,10,2,blocks*4096U,10000000,&scsi,nullptr,prds,prds?dst:nullptr);\n'
    '    if(result==kIOReturnSuccess&&!prds)memcpy(dst,slot.data,blocks*4096U);\n'
    '    return result;\n'
    '}\n'
    'static IOReturn hostRead4k(uint8_t lun,uint64_t lba,uint32_t blocks,void *dst){\n'
    '    if(!queueReady()||!dst||!blocks||lba>0xffffffffULL-(blocks-1))return kIOReturnBadArgument;\n'
    '    const unsigned prds=blocks<=kXferMax/4096?nativeBuildPrdsToTable(dst,uint64_t(blocks)*4096,nullptr):0;',
    'RootCommands.h PR #22 nativeBuildPrdsToTable + hostRead4kSingle',
)
rc_txt = rep_once(
    rc_txt,
    '                for(unsigned i=0;i<n;++i){\n'
    '                    if(inFlight[i])continue;\n'
    '                    const IOReturn st=hostRead4k(lun,chunkLba[i],chunkCnt[i],chunkDst[i]);\n'
    '                    if(st!=kIOReturnSuccess&&finalRc==kIOReturnSuccess)finalRc=st;\n'
    '                }\n'
    '                if(finalRc!=kIOReturnSuccess)return finalRc;\n'
    '            }\n'
    '            return kIOReturnSuccess;\n'
    '        }\n'
    '        for(uint32_t done=0;done<blocks;done+=step){\n'
    '            uint32_t count=blocks-done>step?step:blocks-done;\n'
    '            IOReturn result=hostRead4k(lun,lba+done,count,static_cast<uint8_t*>(dst)+uint64_t(done)*4096);\n'
    '            if(result!=kIOReturnSuccess)return result;\n'
    '        }\n'
    '        return kIOReturnSuccess;\n'
    '    }\n'
    '    NativeSlotGuard guard;if(!guard.valid)return kIOReturnNotReady;\n'
    '    const UfsSlot &slot=guard.slot;slot.diagnostic->lba=lba;\n'
    '    __atomic_fetch_add(prds?&gDirectCommands:&gStagedCommands,1ull,__ATOMIC_RELAXED);\n'
    '    uint8_t cdb[10]={0x28,0,uint8_t(lba>>24),uint8_t(lba>>16),uint8_t(lba>>8),uint8_t(lba),0,uint8_t(blocks>>8),uint8_t(blocks),0};\n'
    '    uint32_t scsi=0;\n'
    '    IOReturn result=hostScsiDir(slot,lun,cdb,10,2,blocks*4096U,10000000,&scsi,prds?prd:nullptr,prds,prds?dst:nullptr);\n'
    '    if(result==kIOReturnSuccess&&!prds)memcpy(dst,slot.data,blocks*4096U);\n'
    '    return result; // no BUSY retry, cancel/reset or release of uncertain DMA',
    '                for(unsigned i=0;i<n;++i){\n'
    '                    if(inFlight[i])continue;\n'
    '                    const IOReturn st=hostRead4kSingle(lun,chunkLba[i],chunkCnt[i],chunkDst[i],0);\n'
    '                    if(st!=kIOReturnSuccess&&finalRc==kIOReturnSuccess)finalRc=st;\n'
    '                }\n'
    '                if(finalRc!=kIOReturnSuccess)return finalRc;\n'
    '            }\n'
    '            return kIOReturnSuccess;\n'
    '        }\n'
    '        for(uint32_t done=0;done<blocks;done+=step){\n'
    '            uint32_t count=blocks-done>step?step:blocks-done;\n'
    '            IOReturn result=hostRead4kSingle(lun,lba+done,count,static_cast<uint8_t*>(dst)+uint64_t(done)*4096,0);\n'
    '            if(result!=kIOReturnSuccess)return result;\n'
    '        }\n'
    '        return kIOReturnSuccess;\n'
    '    }\n'
    '    return hostRead4kSingle(lun,lba,blocks,dst,prds);',
    'RootCommands.h PR #22 eliminate hostRead4k recursion',
)
assert 'UfsPrd prd[' not in rc_txt
rc_p.write_text(rc_txt, encoding='utf-8')

nufs_p = ufs_src_dir / 'NativeUfs.cpp'
nufs_txt = nufs_p.read_text('utf-8')
if 'UINT64_MAX - 4096' in nufs_txt and 'tableBytes + 4096' in nufs_txt:
    nufs_txt = nufs_txt.replace('UINT64_MAX - 4096', 'UINT64_MAX - PAGE_SIZE', 1)
    nufs_txt = nufs_txt.replace('tableBytes + 4096', 'tableBytes + PAGE_SIZE', 1)
    nufs_p.write_text(nufs_txt, encoding='utf-8')

ufs_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeUfs.cpp'))
ufs_cmd = strip_ubsan_and_fp(list(nres[str(ufs_idx)]['command']))
ufs_ov = json.loads(pathlib.Path(ufs_cmd[ufs_cmd.index('-ivfsoverlay') + 1]).read_text('utf-8'))
ufs_files = {p.name: str(p) for p in ufs_src_dir.iterdir() if p.is_file()}
patch_vfs_overlay(ufs_ov, ufs_files)
ufs_ov_p = WORK / 'ShengUfs.overlay.json'
ufs_ov_p.write_text(json.dumps(ufs_ov), encoding='utf-8')
ufs_obj = WORK / 'ShengUfs.o'
ufs_cmd[ufs_cmd.index('-ivfsoverlay') + 1] = str(ufs_ov_p)
ufs_cmd[ufs_cmd.index('-o') + 1] = str(ufs_obj)
ins_u = ufs_cmd.index('-cc1') + 1
ufs_cmd = ufs_cmd[:ins_u] + [
    *MACRO_PREFIX_FLAGS,
    '-D', 'ELDEN_DATA_STORE=1',
    '-I', str(ufs_src_dir),
    '-I', str(AGY_WT / 'drivers/EldenUfsQueue'),
    '-I', str(AGY_WT / 'drivers/EldenUfsQueue/upstream'),
    '-I', str(AGY_WT / 'drivers/EldenUfsIdle'),
    '-I', str(AGY_WT / 'drivers/EldenUfsWait'),
    '-I', str(AGY_WT / 'drivers/EldenSmmu'),
    '-I', str(AGY_WT / 'drivers/EldenStorageMedium'),
    '-I', str(STAGE6),
    '-I', str(MAIN_REPO / 'scripts/driver-patches'),
    '-I', str(AGY_WT / 'drivers/EldenUsbXdci'),
    '-I', str(AGY_WT / 'drivers'),
    '-I', str(AGY_WT / 'package'),
    '-I', str(REPO_WSL / 'scripts/driver-patches'),
    '-I', str(REPO_WSL / 'drivers'),
    '-I', str(REPO_WSL / 'package'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    '-fwarn-stack-size=512',
] + ufs_cmd[ins_u:]
ufs_cwd = CLEAN_BT_BASE / 'units/working/ShengUfs'
if not ufs_cwd.exists():
    ufs_cwd = WORK
run(ufs_cmd, 'ufs-compile-h30', WORK, cwd=ufs_cwd, env=env)
assert_zero_fp_simd_obj(ufs_obj, 'ShengUfs.o')
assert b'ELDEN_SMP HOLD_DAILY mask=%x' in ufs_obj.read_bytes()
assert b'ELDEN_RECOVERY DEADLINE_DISABLED' in ufs_obj.read_bytes()
assert b'persistent-safe; independent of USB' in ufs_obj.read_bytes()
assert b'elden-ufs-readv' in ufs_obj.read_bytes()
ufs_nm = subprocess.check_output([str(LLVM_NM), str(ufs_obj)], text=True)
sync_syms = [line.split()[-1] for line in ufs_nm.splitlines() if 'eldenUfsHaltSyncCache' in line and ' t ' in line]
assert sync_syms, 'R2-UFS-02 FATAL: eldenUfsHaltSyncCache text symbol missing from ShengUfs.o'
ufs_dis = subprocess.check_output(
    [str(LLVM_BIN / 'llvm-objdump'), '-d', '-r', f'--disassemble-symbols={sync_syms[0]}', str(ufs_obj)],
    text=True,
)
assert '#0x35' in ufs_dis, f'R2-UFS-02 FATAL: 0x35 SYNCHRONIZE CACHE(10) opcode missing in {sync_syms[0]}:\n{ufs_dis}'
assert ('hostScsiDir' in ufs_dis) or (('hostScsiIssue' in ufs_dis or 'hostIssue' in ufs_dis) and 'hostScsiAwait' in ufs_dis), (
    f'R2-UFS-02 FATAL: hostScsiDir/hostScsiIssue+hostScsiAwait missing in {sync_syms[0]} (stubbed?):\n{ufs_dis}'
)
assert 'eldenDataCommandAllowed' not in ufs_dis, (
    f'R2-UFS-02 FATAL: eldenDataCommandAllowed still gating 0x35 in {sync_syms[0]}:\n{ufs_dis}'
)
print(f'[PASS] R2-UFS-02 real 0x35 sync verified in ShengUfs.o ({sync_syms[0]} -> hostScsiIssue+hostScsiAwait, ungated by data fence)', flush=True)

ufs_ar_dir = WORK / 'ufs_ar'
ufs_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(H24_WORK / 'ufs_ar/libShengUfs.a')], 'ufs-extract-h30', WORK, cwd=ufs_ar_dir)
assert mod_init_size(ufs_obj) == mod_init_size(ufs_ar_dir / 'ShengUfs.o')
shutil.copy2(ufs_obj, ufs_ar_dir / 'ShengUfs.o')
ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_ufs_ar = ufs_ar_dir / 'libShengUfs.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_ufs_ar), *ufs_members], 'ufs-ar-h30', WORK, cwd=ufs_ar_dir)
print('[PASS] 2/5 libShengUfs.a rebuilt (G8-01 HOLD_DAILY no sh=600 + PR #22 streaming PRDT, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 3. libNativeLegacyDisplay.late.a:
#    - B1-K6 AKS PR #4 (derived from UNTOUCHED NativeKeyStoreEvents.upstream.cpp!)
#    - G8-00b EldenDisplayGlue.o (5s defer for gate>=2 so ELDEN_TOUCH_DMA attaches slot 7 first!)
#    - G8-03 EldenHidGlue.o (dual-stage boot-auto-wake for gen=3 + gen=7)
#    - G8-05 NativeHidInput.late.o (AP501U altitude/azimuth Q16 degrees -> Q16 radians!)
#    - Keeps H28b NativeLegacyDisplay.late.o (W51S30-ROT_FLIP + 33e1ccb)
# ---------------------------------------------------------------------------
aks_src = (MAIN_REPO / 'drivers/EldenKeyStore/NativeKeyStoreEvents.upstream.cpp').read_text('utf-8')
aks_src = rep_once(
    aks_src,
    'constexpr uint32_t kSelLockState = 7, kSelGetSystem = 14, kSelDeviceState = 17, kSelExtendedDeviceState = 35;',
    'constexpr uint32_t kSelLockState = 7, kSelGetSystem = 14, kSelDeviceState = 17, kSelGetConfiguration = 31, kSelExtendedDeviceState = 35;',
    'AKS PR #4 kSelGetConfiguration',
)
aks_src = rep_once(
    aks_src,
    'IOReturn writeOutput(IOExternalMethodArguments *args, const uint8_t *data, size_t n) {\n'
    '    if (args->structureOutputDescriptor) {\n'
    '        if (n > args->structureOutputDescriptor->getLength()) return kIOReturnNoSpace;\n'
    '        args->structureOutputDescriptor->writeBytes(0, data, n);\n'
    '        args->structureOutputDescriptorSize = (uint32_t)n;\n'
    '        return kIOReturnSuccess;\n'
    '    }',
    'IOReturn writeOutput(IOExternalMethodArguments *args, const uint8_t *data, size_t n) {\n'
    '    if (args->structureOutputDescriptor) {\n'
    '        IOMemoryDescriptor *memory = args->structureOutputDescriptor;\n'
    '        if (n > memory->getLength()) return kIOReturnNoSpace;\n'
    '        IOReturn prep = memory->prepare();\n'
    '        if (prep != kIOReturnSuccess) return prep;\n'
    '        size_t wrote = memory->writeBytes(0, data, n);\n'
    '        memory->complete();\n'
    '        if (wrote != n) return kIOReturnVMError;\n'
    '        args->structureOutputDescriptorSize = (uint32_t)n;\n'
    '        return kIOReturnSuccess;\n'
    '    }',
    'AKS PR #4 writeOutput prepare/complete + short-write guard',
)
aks_src = rep_once(
    aks_src,
    'size_t entrySize(const char *key, uint64_t value) {\n'
    '    uint8_t c[9]; size_t kl = 0; while (key[kl]) ++kl;\n'
    '    size_t body = (2 + kl) + (2 + derIntegerContent(value, c));\n'
    '    return 2 + body;\n'
    '}\n'
    '}  // namespace',
    'size_t entrySize(const char *key, uint64_t value) {\n'
    '    uint8_t c[9]; size_t kl = 0; while (key[kl]) ++kl;\n'
    '    size_t body = (2 + kl) + (2 + derIntegerContent(value, c));\n'
    '    return 2 + body;\n'
    '}\n'
    'size_t octetEntrySize(const char *key, size_t vl) {\n'
    '    size_t kl = 0; while (key[kl]) ++kl;\n'
    '    size_t body = (2 + kl) + (2 + vl);\n'
    '    return 2 + body;\n'
    '}\n'
    'void putIntEntry(DerWriter &w, const char *key, uint64_t value) {\n'
    '    uint8_t c[9]; size_t kl = 0; while (key[kl]) ++kl;\n'
    '    size_t il = derIntegerContent(value, c);\n'
    '    w.put(0x30); w.len((2 + kl) + (2 + il));\n'
    '    w.put(0x0c); w.put((uint8_t)kl); for (size_t i = 0; i < kl; ++i) w.put((uint8_t)key[i]);\n'
    '    w.put(0x02); w.put((uint8_t)il); for (size_t i = 0; i < il; ++i) w.put(c[i]);\n'
    '}\n'
    'void putOctetEntry(DerWriter &w, const char *key, const uint8_t *val, size_t vl) {\n'
    '    size_t kl = 0; while (key[kl]) ++kl;\n'
    '    w.put(0x30); w.len((2 + kl) + (2 + vl));\n'
    '    w.put(0x0c); w.put((uint8_t)kl); for (size_t i = 0; i < kl; ++i) w.put((uint8_t)key[i]);\n'
    '    w.put(0x04); w.put((uint8_t)vl); for (size_t i = 0; i < vl; ++i) w.put(val[i]);\n'
    '}\n'
    '}  // namespace\n'
    'extern "C" size_t native_aks_encode_config(uint8_t *out, size_t capacity, const uint8_t *groupUuid, const uint8_t *userUuid) {\n'
    '    size_t total = entrySize("etp", 172800) + entrySize("epp", 604800) +\n'
    '                   entrySize("mua", 10) + entrySize("cf", 1) + entrySize("bd", 5) +\n'
    '                   entrySize("gp", 0) + entrySize("cpg", 0);\n'
    '    if (groupUuid) total += octetEntrySize("guuid", 16);\n'
    '    if (userUuid) total += octetEntrySize("uuuid", 16);\n'
    '    DerWriter w{out, capacity};\n'
    '    w.put(0x31); w.len(total);\n'
    '    putIntEntry(w, "etp", 172800);\n'
    '    putIntEntry(w, "epp", 604800);\n'
    '    if (groupUuid) putOctetEntry(w, "guuid", groupUuid, 16);\n'
    '    putIntEntry(w, "mua", 10);\n'
    '    putIntEntry(w, "cf", 1);\n'
    '    putIntEntry(w, "bd", 5);\n'
    '    if (userUuid) putOctetEntry(w, "uuuid", userUuid, 16);\n'
    '    putIntEntry(w, "gp", 0);\n'
    '    putIntEntry(w, "cpg", 0);\n'
    '    return w.ok ? w.n : 0;\n'
    '}',
    'AKS PR #4 native_aks_encode_config',
)
aks_src = rep_once(
    aks_src,
    '        case kSelBagUuid: rc = bagUuid(args); break;',
    '        case kSelBagUuid: rc = bagUuid(args); break;\n'
    '        case kSelGetConfiguration: {\n'
    '            if (args->scalarInputCount > 1 || args->scalarOutputCount != 0 ||\n'
    '                (args->scalarInputCount == 1 && !args->scalarInput)) {\n'
    '                rc = kIOReturnBadArgument; break;\n'
    '            }\n'
    '            uint8_t key[32], guuid[32], uuuid[32];\n'
    '            const uint8_t *gp = nullptr, *up = nullptr;\n'
    '            if (deviceKey(key)) {\n'
    '                const uint8_t gl = \'G\', ul = \'U\';\n'
    '                Sha256 hg, hu;\n'
    '                hg.update(key, 32); hg.update(&gl, 1); hg.final(guuid);\n'
    '                hu.update(key, 32); hu.update(&ul, 1); hu.final(uuuid);\n'
    '                gp = guuid; up = uuuid;\n'
    '            }\n'
    '            uint8_t der[192];\n'
    '            size_t n = native_aks_encode_config(der, sizeof der, gp, up);\n'
    '            if (!n) { rc = kIOReturnNoSpace; break; }\n'
    '            rc = writeOutput(args, der, n);\n'
    '            break;\n'
    '        }',
    'AKS PR #4 selector 31 handler',
)
aks_cpp = WORK / 'NativeKeyStoreEvents.cpp'
aks_cpp.write_text(aks_src, encoding='utf-8')
aks_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeKeyStoreEvents.cpp'))
aks_cmd = strip_ubsan_and_fp(list(nres[str(aks_idx)]['command']))
if '-ivfsoverlay' in aks_cmd:
    avi = aks_cmd.index('-ivfsoverlay') + 1
    aov = json.loads(pathlib.Path(aks_cmd[avi]).read_text('utf-8'))
    aov['fallthrough'] = True
    aov_p = WORK / 'NativeKeyStoreEvents.overlay.json'
    aov_p.write_text(json.dumps(aov), encoding='utf-8')
    aks_cmd[avi] = str(aov_p)
old_aks = next(x for x in aks_cmd if x.endswith('/NativeKeyStoreEvents.cpp'))
aks_cmd[aks_cmd.index(old_aks)] = str(aks_cpp)
raw_aks = WORK / 'NativeKeyStoreEvents.raw.o'
late_aks = WORK / 'NativeKeyStoreEvents.late.o'
aks_cmd[aks_cmd.index('-o') + 1] = str(raw_aks)
ins_aks = aks_cmd.index('-cc1') + 1
aks_cmd = aks_cmd[:ins_aks] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + aks_cmd[ins_aks:]
run(aks_cmd, 'aks-compile-h30', WORK, cwd=disp_cwd, env=env)
run([
    str(LLVM_OBJCOPY),
    '--remove-section=__DATA,__mod_init_func',
    '--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp',
    str(raw_aks), str(late_aks),
], 'aks-late-h30', WORK)
assert mod_init_size(late_aks) == 0
assert_zero_fp_simd_obj(late_aks, 'NativeKeyStoreEvents.late.o')

# 3b. EldenDisplayGlue.o (G8-00b: 5s defer when gate >= 2 so ELDEN_TOUCH_DMA attaches Apps SMMU first!)
eg_base = pathlib.Path('/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4/kernel/EldenDisplayGlue.cpp')
assert eg_base.is_file(), f'Missing active EldenDisplayGlue.cpp: {eg_base}'
eg_src = eg_base.read_text('utf-8')
eg_src = rep_once(
    eg_src,
    'void native_legacy_display_static_init(void) __asm__("__GLOBAL__sub_I_NativeLegacyDisplay.cpp");',
    'void native_legacy_display_static_init(void) __asm__("__GLOBAL__sub_I_NativeLegacyDisplay.cpp");\n'
    'void piano_video_static_init(void) __asm__("__GLOBAL__sub_I_PianoVideo.cpp") __attribute__((weak_import));',
    'EldenDisplayGlue.cpp weak piano_video_static_init decl',
)
eg_src = rep_once(
    eg_src,
    '#ifdef ELDEN_POWER_INSPECT_BUILD\n'
    '        elden_power_inspect_start();\n'
    '#endif\n'
    '        return;',
    '#ifdef ELDEN_POWER_INSPECT_BUILD\n'
    '        elden_power_inspect_start();\n'
    '#endif\n'
    '        {\n'
    '            unsigned videoGate=0;\n'
    '            if(PE_parse_boot_argn("elden-video",&videoGate,sizeof(videoGate)) && videoGate!=0 &&\n'
    '               &piano_video_static_init!=nullptr) {\n'
    '                static auto videoWorker=[](void *arg,wait_result_t){\n'
    '                    const unsigned gate=(unsigned)(uintptr_t)arg;\n'
    '                    /* G8-00b: For active SMMU bringup (gate >= 2), defer 5s so ELDEN_TOUCH_DMA\n'
    '                     * attaches Apps SMMU 0x15000000 slot 7 cleanly with zero contention! */\n'
    '                    if(gate>=2u)IOSleep(5000);\n'
    '                    void *vh=OSMetaClass::preModLoad(g_kernel_kmod_info.name);\n'
    '                    int vmeta=-1;\n'
    '                    bool attached=false,started=false;\n'
    '                    if(vh){\n'
    '                        piano_video_static_init();\n'
    '                        vmeta=OSMetaClass::postModLoad(vh);\n'
    '                    }\n'
    '                    if(vmeta==0){\n'
    '                        OSDictionary *pmatch=IOService::serviceMatching("IOPlatformExpertDevice");\n'
    '                        IOService *plat=pmatch?IOService::waitForMatchingService(pmatch,5000000000ULL):nullptr;\n'
    '                        OSSafeReleaseNULL(pmatch);\n'
    '                        OSObject *obj=OSMetaClass::allocClassWithName("PianoVideo");\n'
    '                        IOService *vid=OSDynamicCast(IOService,obj);\n'
    '                        if(plat && vid && vid->init()){\n'
    '                            SInt32 vscore=0;\n'
    '                            if(vid->probe(plat,&vscore)==vid){\n'
    '                                attached=vid->attach(plat);\n'
    '                                if(attached)started=vid->start(plat);\n'
    '                                if(!started && attached)vid->detach(plat);\n'
    '                            }\n'
    '                        }\n'
    '                        if(!started && obj)obj->release();\n'
    '                        OSSafeReleaseNULL(plat);\n'
    '                    }\n'
    '                    report("\\nELDEN_VIDEO late-start gate=%u meta=%d attached=%u started=%u\\n",\n'
    '                        gate,vmeta,attached,started);\n'
    '                    thread_terminate(current_thread());\n'
    '                };\n'
    '                thread_t vt=nullptr;\n'
    '                if(kernel_thread_start(videoWorker,(void *)(uintptr_t)videoGate,&vt)==KERN_SUCCESS)\n'
    '                    thread_deallocate(vt);\n'
    '            }\n'
    '        }\n'
    '        return;',
    'EldenDisplayGlue.cpp elden_video_late_start deferred',
)
eg_cpp = WORK / 'EldenDisplayGlue.cpp'
eg_cpp.write_text(eg_src, encoding='utf-8')
eg_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/EldenDisplayGlue.cpp'))
eg_cmd = strip_ubsan_and_fp(list(nres[str(eg_idx)]['command']))
if '-ivfsoverlay' in eg_cmd:
    evi = eg_cmd.index('-ivfsoverlay') + 1
    eov = json.loads(pathlib.Path(eg_cmd[evi]).read_text('utf-8'))
    eov['fallthrough'] = True
    eov_p = WORK / 'EldenDisplayGlue.overlay.json'
    eov_p.write_text(json.dumps(eov), encoding='utf-8')
    eg_cmd[evi] = str(eov_p)
old_eg = next(x for x in eg_cmd if x.endswith('/EldenDisplayGlue.cpp'))
eg_cmd[eg_cmd.index(old_eg)] = str(eg_cpp)
new_eg_obj = WORK / 'EldenDisplayGlue.o'
eg_cmd[eg_cmd.index('-o') + 1] = str(new_eg_obj)
ins_eg = eg_cmd.index('-cc1') + 1
eg_cmd = eg_cmd[:ins_eg] + [
    '-D', 'ELDEN_BLUETOOTH_BUILD=1',
    '-D', 'ELDEN_WCN_POWER_BUILD=1',
    '-I', str(AGY_WT / 'profiles/v91/native-build/extra/c03770f68027'),
    '-I', str(MAIN_REPO / 'drivers/EldenGpu'),
    '-I', str(AGY_WT / 'drivers/EldenFramebuffer'),
    '-I', str(AGY_WT / 'drivers/EldenDisplay'),
    '-I', str(AGY_WT / 'profiles/v104-display-cache/sources'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + eg_cmd[ins_eg:]
run(eg_cmd, 'display-glue-compile-h30b', WORK, cwd=disp_cwd, env=env)
assert mod_init_size(new_eg_obj) == 0
assert_zero_fp_simd_obj(new_eg_obj, 'EldenDisplayGlue.o')
# G9-02 IRONCLAD GATE: Compare EldenDisplayGlue.o undefined symbols against H28b!
h28b_eg_obj = WORK / 'EldenDisplayGlue.h28b.o'
h28b_eg_obj.write_bytes(subprocess.check_output([str(LLVM_AR), 'p', str(H28B_WORK / 'libNativeLegacyDisplay.late.a'), 'EldenDisplayGlue.o']))
h28b_eg_u = set(l.strip() for l in subprocess.check_output([str(LLVM_NM), '-u', str(h28b_eg_obj)], text=True).splitlines() if l.strip())
new_eg_u = set(l.strip() for l in subprocess.check_output([str(LLVM_NM), '-u', str(new_eg_obj)], text=True).splitlines() if l.strip())
required_eg_syms = {
    '_elden_bluetooth_inspect_start',
    '_elden_wcn_power_start',
    '_elden_wifi_fw_check_start',
    '_elden_hid_input_start',
    '_elden_keyevents_start',
    '_elden_touch_runtime_start',
    '_elden_user_wait_start',
    '_elden_gpu_display_ready',
    '__GLOBAL__sub_I_PianoVideo.cpp',
}
missing_req = required_eg_syms - new_eg_u
assert not missing_req, f'G9-02 FATAL: EldenDisplayGlue.o missing required startup symbols: {sorted(missing_req)}'
dropped_h28b = {s for s in (h28b_eg_u - new_eg_u) if not s.startswith('___ubsan') and not s.startswith('__')}
assert not dropped_h28b, f'G9-02 FATAL: EldenDisplayGlue.o dropped H28b startup symbols: {sorted(dropped_h28b)}'
print('[PASS] G9-02 EldenDisplayGlue.o symbol gate: all 9 startup chains verified (BT+WCN+WiFi+HID+KeyEvents+Touch+UserWait+GPU+PianoVideo, 0 dropped vs H28b)', flush=True)

# 3c. EldenHidGlue.o (G8-03 dual-stage boot-auto-wake for gen=3 + gen=7)
hg_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/EldenHidGlue.cpp'))
hg_cmd = strip_ubsan_and_fp(list(nres[str(hg_idx)]['command']))
if '-ivfsoverlay' in hg_cmd:
    hvi = hg_cmd.index('-ivfsoverlay') + 1
    hov = json.loads(pathlib.Path(hg_cmd[hvi]).read_text('utf-8'))
    hov['fallthrough'] = True
    patch_vfs_overlay(hov, {'EldenHidGlue.cpp': str(MAIN_REPO / 'scripts/driver-patches/EldenHidGlue.cpp')})
    hov_p = WORK / 'EldenHidGlue.overlay.json'
    hov_p.write_text(json.dumps(hov), encoding='utf-8')
    hg_cmd[hvi] = str(hov_p)
for i in range(len(hg_cmd) - 1, -1, -1):
    if hg_cmd[i].endswith('/EldenHidGlue.cpp'):
        hg_cmd[i] = str(MAIN_REPO / 'scripts/driver-patches/EldenHidGlue.cpp')
        break
new_hg_obj = WORK / 'EldenHidGlue.o'
hg_cmd[hg_cmd.index('-o') + 1] = str(new_hg_obj)
ins_hg = hg_cmd.index('-cc1') + 1
hg_cmd = hg_cmd[:ins_hg] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(AGY_WT / 'drivers/EldenHid'),
    '-I', str(AGY_WT / 'drivers/EldenButtons'),
    '-I', str(MAIN_REPO / 'drivers/EldenButtons'),
    '-I', str(AGY_WT / 'scripts/driver-patches'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + hg_cmd[ins_hg:]
run(hg_cmd, 'hid-glue-compile-h31', WORK, cwd=disp_cwd, env=env)
assert mod_init_size(new_hg_obj) == 0
assert_zero_fp_simd_obj(new_hg_obj, 'EldenHidGlue.o')
assert b'ELDEN_HID boot-auto-wake gen=%u wake=%u rc=%d' in new_hg_obj.read_bytes()
assert b'elden-gpu-bench' in new_hg_obj.read_bytes(), 'G10-04 FATAL: elden-gpu-bench gate missing in EldenHidGlue.o'

# 3d. NativeHidInput.late.o (G8-05 AP501U Q16 degrees -> Q16 radians + S19 landscape edge opt-in)
active_hid_src = MAIN_REPO / 'profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp'
hid_text = NativeHidInputPen80B.derive_single_digitizer_hid_80b(active_hid_src.read_text('utf-8'))
assert 'overflowUpReport' in hid_text and 'activeEdgeX=kEdgeY' in hid_text
hid_cpp = WORK / 'NativeHidInput.cpp'
hid_cpp.write_text(hid_text, encoding='utf-8')
hid_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeHidInput.cpp'))
hid_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in hid_cmd:
    hdi = hid_cmd.index('-ivfsoverlay') + 1
    hdov = json.loads(pathlib.Path(hid_cmd[hdi]).read_text('utf-8'))
    hdov['fallthrough'] = True
    patch_vfs_overlay(hdov, {'NativeHidInput.cpp': str(hid_cpp)})
    hdov_p = WORK / 'NativeHidInput.overlay.json'
    hdov_p.write_text(json.dumps(hdov), encoding='utf-8')
    hid_cmd[hdi] = str(hdov_p)
for i in range(len(hid_cmd) - 1, -1, -1):
    if hid_cmd[i].endswith('/NativeHidInput.cpp'):
        hid_cmd[i] = str(hid_cpp)
        break
raw_hid = WORK / 'NativeHidInput.raw.o'
late_hid = WORK / 'NativeHidInput.late.o'
hid_cmd[hid_cmd.index('-o') + 1] = str(raw_hid)
ins_hd = hid_cmd.index('-cc1') + 1
hid_cmd = hid_cmd[:ins_hd] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(AGY_WT / 'drivers/EldenPen'),
    '-I', str(MAIN_REPO / 'drivers/EldenPen'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + hid_cmd[ins_hd:]
run(hid_cmd, 'hid-input-compile-h30', WORK, cwd=disp_cwd, env=env)
run([
    str(LLVM_OBJCOPY),
    '--remove-section=__DATA,__mod_init_func',
    '--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp',
    str(raw_hid), str(late_hid),
], 'hid-input-late-h30', WORK)
assert mod_init_size(late_hid) == 0
assert_zero_fp_simd_obj(late_hid, 'NativeHidInput.late.o')
assert b'altDeg=%d altRad=%d azimRad=%d' in late_hid.read_bytes()
assert b'ELDEN_PEN_HID first-tipdown' in late_hid.read_bytes(), 'G10-06 FATAL: first-tipdown telemetry missing in NativeHidInput.late.o'


# 3e. EldenNvtRuntime.o (G9-01: wrap touch SMMU attach/observe with elden_smmu_route_read_lock/unlock
#     while preserving 100% of AP501U pen sampling + DT2W via PEN_PATCH_DIR/TouchSource.py!)
spec_ts = importlib.util.spec_from_file_location('pen_touch_source', PEN_PATCH_DIR / 'TouchSource.py')
mod_ts = importlib.util.module_from_spec(spec_ts)
spec_ts.loader.exec_module(mod_ts)
mod_ts.ROOT = MAIN_REPO
mod_ts.EXPECTED = hashlib.sha256((MAIN_REPO / 'drivers/EldenNvt36536/Runtime.cpp').read_bytes()).hexdigest()
derived_rt_bytes = mod_ts.derive()
# R3-TCH-01: Apply bounded SPI-points retry + firmware re-upload recovery AFTER protected TouchSource.py derive().
derived_rt_str = derived_rt_bytes.decode('utf-8')
derived_rt_str = rep_once(
    derived_rt_str,
    '    unsigned recoveries=0;',
    '    unsigned spi_errors=0,recoveries=0;',
    'EldenTouchRuntime.cpp R3-TCH-01 spi_errors counter',
)
derived_rt_str = rep_once(
    derived_rt_str,
    '            if(rrc!=0)return false;\n'
    '            c->errors=0u;',
    '            if(rrc!=0)return false;\n'
    '            spi_errors=0u;\n'
    '            c->errors=0u;',
    'EldenTouchRuntime.cpp R3-TCH-01 reset spi_errors on recovery',
)
derived_rt_str = rep_once(
    derived_rt_str,
    '        if(error){elden_pen_native_fault();finish(c,error);return;}',
    '        if(error){\n'
    '            if(panel_is_asleep()||panel_wake_grace>0u){\n'
    '                if(panel_wake_grace>0u)panel_wake_grace--;\n'
    '                release_contacts(c);\n'
    '                IOSleep(10);\n'
    '                continue;\n'
    '            }\n'
    '            spi_errors++;\n'
    '            if(!c->platform.quarantined&&!c->dma_transfer.quarantined&&!c->route.poisoned&&spi_errors<3u){\n'
    '                IOSleep(4);\n'
    '                continue;\n'
    '            }\n'
    '            if(try_recover(error,"spi-points"))continue;\n'
    '            elden_pen_native_fault();finish(c,error);return;\n'
    '        }\n'
    '        spi_errors=0u;',
    'EldenTouchRuntime.cpp R3-TCH-01 spi-points bounded retry & recovery',
)
derived_rt_bytes = derived_rt_str.encode('utf-8')
assert b'elden_smmu_route_read_lock' in derived_rt_bytes, 'G9-01 missing read lock in Runtime.cpp'
assert b'elden_pen_native_packet' in derived_rt_bytes, 'Missing pen hook in derived Runtime.cpp'
assert b'elden-dt2w-fix' in derived_rt_bytes, 'Missing DT2W hook in derived Runtime.cpp'
rt_cpp = WORK / 'EldenTouchRuntime.cpp'
rt_cpp.write_bytes(derived_rt_bytes)

rt_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in rt_cmd:
    rti = rt_cmd.index('-ivfsoverlay') + 1
    rtov = json.loads(pathlib.Path(rt_cmd[rti]).read_text('utf-8'))
    rtov['fallthrough'] = True
    patch_vfs_overlay(rtov, {'NativeHidInput.cpp': str(rt_cpp)})
    rtov_p = WORK / 'EldenNvtRuntime.overlay.json'
    rtov_p.write_text(json.dumps(rtov), encoding='utf-8')
    rt_cmd[rti] = str(rtov_p)
for i in range(len(rt_cmd) - 1, -1, -1):
    if rt_cmd[i].endswith('/NativeHidInput.cpp'):
        rt_cmd[i] = str(rt_cpp)
        break
raw_rt = WORK / 'EldenNvtRuntime.raw.o'
new_rt_obj = WORK / 'EldenNvtRuntime.o'
rt_cmd[rt_cmd.index('-o') + 1] = str(raw_rt)
ins_rt = rt_cmd.index('-cc1') + 1
rt_cmd = rt_cmd[:ins_rt] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(MAIN_REPO / 'drivers/EldenPen'),
    '-I', str(AGY_WT / 'drivers/EldenPen'),
    '-I', str(MAIN_REPO / 'drivers/EldenNvt36536'),
    '-I', str(MAIN_REPO / 'drivers/EldenSmmu'),
    '-I', str(AGY_WT / 'drivers/EldenWake'),
    '-I', str(AGY_WT / 'profiles/v91/reconstruction/cores/QcomGeniSpi'),
    '-I', str(AGY_WT / 'package'),
    '-I', str(AGY_WT / 'soc/sm8750/include'),
    '-I', str(CLEAN_BT_BASE / 'nvt'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + rt_cmd[ins_rt:]
run(rt_cmd, 'nvt-runtime-compile-h30b', WORK, cwd=disp_cwd, env=env)
if mod_init_size(raw_rt):
    run([str(LLVM_OBJCOPY), '--remove-section=__DATA,__mod_init_func', str(raw_rt), str(new_rt_obj)], 'nvt-runtime-strip-h30b', WORK)
else:
    shutil.copy2(raw_rt, new_rt_obj)
assert mod_init_size(new_rt_obj) == 0
assert_zero_fp_simd_obj(new_rt_obj, 'EldenNvtRuntime.o')
h28b_rt_obj = WORK / 'EldenNvtRuntime.h28b.o'
h28b_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), 'p', str(H28B_WORK / 'libNativeLegacyDisplay.late.a'), 'EldenNvtRuntime.o']))
h28b_rt_u = set(l.strip() for l in subprocess.check_output([str(LLVM_NM), '-u', str(h28b_rt_obj)], text=True).splitlines() if l.strip())
new_rt_u = set(l.strip() for l in subprocess.check_output([str(LLVM_NM), '-u', str(new_rt_obj)], text=True).splitlines() if l.strip())
for sym in ('_elden_smmu_route_read_lock', '_elden_smmu_route_read_unlock', '_elden_pen_native_start', '_elden_pen_native_packet', '_elden_nvt_set_pen_scan', '_elden_touch_route_attach', '_elden_touch_route_observe', '_elden_wake_gesture'):
    assert sym in new_rt_u, f'G9-01 FATAL: EldenNvtRuntime.o missing {sym}'
dropped_rt = {s for s in (h28b_rt_u - new_rt_u) if not s.startswith('___ubsan') and not s.startswith('__')}
assert not dropped_rt, f'G9-01 FATAL: EldenNvtRuntime.o dropped H28b symbols: {sorted(dropped_rt)}'
print('[PASS] 3e EldenNvtRuntime.o rebuilt (G9-01 SMMU rwlock + G11-USB-COEX cleanup bypass + AP501U pen + DT2W, 0 FP/SIMD, mod_init=0)', flush=True)

# 3e2. EldenNvtDmaRoute.o (G11-USB-COEX: USB high-bank coordination via BootRoute + mismatch slot/bank log)
dmaroute_obj = WORK / 'EldenNvtDmaRoute.o'
cshim_early = WORK / 'cshim_early'
cshim_early.mkdir(exist_ok=True)
(cshim_early / 'stdbool.h').write_text('#pragma once\n#define bool _Bool\n#define true 1\n#define false 0\n', encoding='utf-8')
(cshim_early / 'stdint.h').write_text(
    '#pragma once\n'
    'typedef signed char int8_t; typedef unsigned char uint8_t;\n'
    'typedef short int16_t; typedef unsigned short uint16_t;\n'
    'typedef int int32_t; typedef unsigned int uint32_t;\n'
    'typedef long long int64_t; typedef unsigned long long uint64_t;\n'
    'typedef unsigned long size_t; typedef unsigned long uintptr_t;\n'
    '#define UINT32_MAX 0xffffffffu\n#define UINT64_MAX 0xffffffffffffffffull\n'
    '#define UINT64_C(x) x##ULL\n',
    encoding='utf-8',
)
(cshim_early / 'stddef.h').write_text('#pragma once\ntypedef unsigned long size_t;\n#define NULL ((void*)0)\n', encoding='utf-8')
resource_dir_early = subprocess.check_output([str(CLANG), '-print-resource-dir'], text=True).strip()
run([
    str(CLANG), '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
    '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
    '-mgeneral-regs-only', '-nostdinc',
    '-isystem', str(pathlib.Path(resource_dir_early) / 'include'),
    '-isystem', str(cshim_early),
    '-I', str(MAIN_REPO / 'package'),
    '-I', str(MAIN_REPO / 'soc/sm8750/include'),
    '-I', str(MAIN_REPO / 'drivers/EldenSmmu'),
    '-I', str(MAIN_REPO / 'drivers/EldenNvt36536'),
    '-Wall', '-Wextra',
    '-c', str(MAIN_REPO / 'drivers/EldenNvt36536/DmaRoute.c'), '-o', str(dmaroute_obj),
], 'nvt-dmaroute-compile-h32', WORK, env=env)
assert mod_init_size(dmaroute_obj) == 0
assert_zero_fp_simd_obj(dmaroute_obj, 'EldenNvtDmaRoute.o')
dr_nm = subprocess.check_output([str(LLVM_NM), str(dmaroute_obj)], text=True)
for sym in ('_elden_touch_route_attach', '_elden_touch_route_observe', '_elden_touch_route_observe_fast', '_elden_touch_route_detach', '_elden_touch_route_expected'):
    assert sym in dr_nm, f'G11-USB-COEX FATAL: EldenNvtDmaRoute.o missing {sym}'
assert b'ELDEN_TOUCH_DMA route-mismatch' in dmaroute_obj.read_bytes(), 'G11-USB-COEX FATAL: mismatch log missing in EldenNvtDmaRoute.o'
print('[PASS] 3e2 EldenNvtDmaRoute.o rebuilt (G11-USB-COEX BootRoute + slot/bank mismatch log, 0 FP/SIMD, mod_init=0)', flush=True)

# 3e3. NativeLegacyDisplay.late.o (G12-DISP-SMMU: compiled DIRECTLY from git MAIN_REPO/profiles/v104-display-cache/sources/
#      with solidified G11-WAKE + G11-ROT-A/B/C + W51S30-ROT_FLIP + G12 EldenDpuSmmu/DirectScanout/Display fixes!)
disp_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/NativeLegacyDisplay.cpp'))
disp_src = (MAIN_REPO / 'profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp').read_text('utf-8')
assert 'W51S30-ROT_FLIP' in disp_src and 'ELDEN_DISPLAY SWAP_TRACE' in disp_src
assert 'wake_backlight timeout_retry=%u/4' in disp_src and 'rotRingShownSlot' in disp_src and 'rotRingBypassLatched' in disp_src
disp_cpp = WORK / 'NativeLegacyDisplay.cpp'
disp_cpp.write_text(disp_src, encoding='utf-8')

dcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
dov = json.loads((H18C / 'disp-compile-h18c.overlay.json').read_text('utf-8'))
main_abi = MAIN_REPO / 'profiles/v91/native-build/extra/c03770f68027/OriginalLegacyFramebufferABI.h'
patch_vfs_overlay(dov, {
    'NativeLegacyDisplay.cpp': str(disp_cpp),
    'OriginalLegacyFramebufferABI.h': str(main_abi),
    'EldenDpuSmmu.h': str(MAIN_REPO / 'profiles/v104-display-cache/sources/EldenDpuSmmu.h'),
    'EldenDpuDirectScanout.h': str(MAIN_REPO / 'profiles/v104-display-cache/sources/EldenDpuDirectScanout.h'),
    'NativeLatchSchedule.h': str(MAIN_REPO / 'profiles/v104-display-cache/sources/NativeLatchSchedule.h'),
})
dov_p = WORK / 'disp-h32.overlay.json'
dov_p.write_text(json.dumps(dov), encoding='utf-8')
dcmd[dcmd.index('-ivfsoverlay') + 1] = str(dov_p)
raw_disp = WORK / 'NativeLegacyDisplay.raw.o'
dcmd[dcmd.index('-o') + 1] = str(raw_disp)
ins_d = dcmd.index('-cc1') + 1
dcmd = dcmd[:ins_d] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(MAIN_REPO / 'profiles/v91/native-build/extra/c03770f68027'),
    '-I', str(MAIN_REPO / 'profiles/v104-display-cache/sources'),
    '-I', str(AGY_WT / 'profiles/v104-display-cache/sources'),
    '-I', str(AGY_WT / 'profiles/v95-fbwc-pairs/sources'),
    '-I', str(AGY_WT / 'drivers/EldenDisplay'),
    '-I', str(AGY_WT / 'drivers/EldenFramebuffer'),
    '-I', str(AGY_WT / 'drivers/EldenGpu'),
    '-I', str(AGY_WT / 'scripts/driver-patches'),
    '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/units-failed-mdarwin2/working/EldenDisplayGlue',
    '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + dcmd[ins_d:]
run(dcmd, 'disp-compile-h32', WORK, cwd=WORK, env=env)
assert_zero_fp_simd_obj(raw_disp, 'NativeLegacyDisplay.raw.o')
late_disp = WORK / 'NativeLegacyDisplay.late.o'
run([
    str(LLVM_OBJCOPY),
    '--remove-section=__DATA,__mod_init_func',
    '--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp',
    str(raw_disp), str(late_disp),
], 'disp-late-h32', WORK)
assert mod_init_size(late_disp) == 0
disp_b = late_disp.read_bytes()
assert b'ELDEN_DISPLAY SWAP_TRACE' in disp_b, 'G11-ROT-A FATAL: SWAP_TRACE missing in NativeLegacyDisplay.late.o'
assert b'wake_backlight timeout_retry=%u/4' in disp_b and b'ELDEN_DPU_ROT_RING bypass_latched' in disp_b, 'P1-1/P1-2 FATAL: wake retry / rot_ring bypass missing'
assert b'wake_backlight fallback=1' not in disp_b, 'G11-WAKE FATAL: old 250ms fallback=1 still present!'
assert b'ELDEN_DPU_UBWC' in disp_b, 'G13-02 FATAL: ELDEN_DPU_UBWC missing in NativeLegacyDisplay.late.o'
assert b'elden-dpu-edge-diag' in disp_b, 'G14-R3 FATAL: elden-dpu-edge-diag missing in NativeLegacyDisplay.late.o'
assert b'elden-dpu-skip-clean' in disp_b, 'G14-R4 FATAL: elden-dpu-skip-clean missing in NativeLegacyDisplay.late.o'
assert b'elden-dpu-multilayer' in disp_b, 'G14-F1 FATAL: elden-dpu-multilayer missing in NativeLegacyDisplay.late.o'
disp_nm = subprocess.check_output([str(LLVM_NM), '-g', str(late_disp)], text=True)
assert '_elden_dpu_try_direct_ubwc_scanout' in disp_nm, 'G13-02 FATAL: _elden_dpu_try_direct_ubwc_scanout missing'
print('[PASS] 3e3 NativeLegacyDisplay.late.o rebuilt (G13-02 UBWC 5.0 opt-in + 2-Stage PLL latch-up escape + G11-WAKE/ROT, 0 FP/SIMD, mod_init=0)', flush=True)

disp_ar = WORK / 'libNativeLegacyDisplay.late.a'
shutil.copy2(H28B_WORK / 'libNativeLegacyDisplay.late.a', disp_ar)
subprocess.run([str(LLVM_AR), 'r', str(disp_ar), str(late_disp), str(late_aks), str(new_eg_obj), str(new_hg_obj), str(late_hid), str(new_rt_obj), str(dmaroute_obj)], check=True)
subprocess.run([str(LLVM_BIN / 'llvm-ranlib'), str(disp_ar)], check=True)
print('[PASS] 3/7 libNativeLegacyDisplay.late.a rebuilt (G11-WAKE + G11-ROT-A/B/C + G11-USB-COEX + G9-01/02 + AKS + HidGlue + Pen, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 3g. libEldenWake.a (G11-WAKE Root Cause A: recompile wake_W3WakeProbe.o against
#     current drivers/EldenNvt36536/Protocol.h with fast_page/last_page so
#     ELDEN_WAKE ready=1, nvt_0x50_13=1, nvt_0x50_11=1!)
# ---------------------------------------------------------------------------
wake_ar_dir = WORK / 'wake_ar'
wake_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(W3_WAKE_AR)], 'wake-extract-h32', WORK, cwd=wake_ar_dir)
wk_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in wk_cmd:
    wki = wk_cmd.index('-ivfsoverlay') + 1
    wkov = json.loads(pathlib.Path(wk_cmd[wki]).read_text('utf-8'))
    wkov['fallthrough'] = True
    wkov_p = WORK / 'W3WakeProbe.overlay.json'
    wkov_p.write_text(json.dumps(wkov), encoding='utf-8')
    wk_cmd[wki] = str(wkov_p)
for i in range(len(wk_cmd) - 1, -1, -1):
    if wk_cmd[i].endswith('/NativeHidInput.cpp'):
        wk_cmd[i] = str(MAIN_REPO / 'drivers/EldenWake/W3WakeProbe.cpp')
        break
raw_wk = WORK / 'wake_W3WakeProbe.raw.o'
new_wk = wake_ar_dir / 'wake_W3WakeProbe.o'
wk_cmd[wk_cmd.index('-o') + 1] = str(raw_wk)
ins_wk = wk_cmd.index('-cc1') + 1
wk_cmd = wk_cmd[:ins_wk] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(MAIN_REPO / 'drivers/EldenWake'),
    '-I', str(MAIN_REPO / 'drivers/EldenNvt36536'),
    '-I', str(MAIN_REPO / 'package'),
    '-I', str(MAIN_REPO / 'soc/sm8750/include'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + wk_cmd[ins_wk:]
run(wk_cmd, 'wake-w3probe-compile-h32', WORK, cwd=disp_cwd, env=env)
if mod_init_size(raw_wk):
    run([str(LLVM_OBJCOPY), '--remove-section=__DATA,__mod_init_func', str(raw_wk), str(new_wk)], 'wake-w3probe-strip-h32', WORK)
else:
    shutil.copy2(raw_wk, new_wk)
assert mod_init_size(new_wk) == 0
assert_zero_fp_simd_obj(new_wk, 'wake_W3WakeProbe.o')
wake_members = sorted(p.name for p in wake_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_wake_ar = wake_ar_dir / 'libEldenWake.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_wake_ar), *wake_members], 'wake-ar-h32', WORK, cwd=wake_ar_dir)
print('[PASS] 3g libEldenWake.a rebuilt (G11-WAKE W3WakeProbe.o current Protocol.h ABI, 0 FP/SIMD, mod_init=0)', flush=True)

# ---------------------------------------------------------------------------
# 3f. libEldenBacklight.a (G10-04 SettledTrial flags 8||9 + G6-3 halt-power-off)
# ---------------------------------------------------------------------------
bl_dir = WORK / 'backlight'
bl_gen = bl_dir / 'gen'
shutil.copytree(W52S5B_WORK / 'backlight/gen', bl_gen)
bl_cpp_path = bl_gen / 'BacklightRuntime.cpp'
bl_src = bl_cpp_path.read_text('utf-8')
bl_src = rep_once(
    bl_src,
    'static volatile unsigned restoreConfirmed=1;',
    'static volatile unsigned restoreConfirmed=1;\n'
    'static volatile unsigned gHaltBlank=0;',
    'BacklightRuntime gHaltBlank',
)
bl_src = rep_once(
    bl_src,
    'struct Context {',
    'struct Context;\n'
    'static Context *volatile gActiveBlContext=nullptr;\n'
    'struct Context {',
    'BacklightRuntime gActiveBlContext',
)
bl_src = rep_once(
    bl_src,
    'static int restoreOriginal(Context *c){\n'
    '    if(!c->originalValid||(__atomic_load_n(&restoreConfirmed,__ATOMIC_ACQUIRE)&&c->chip.level==c->original))return 0;',
    'static int restoreOriginal(Context *c){\n'
    '    if(__atomic_load_n(&gHaltBlank,__ATOMIC_ACQUIRE))return 0;\n'
    '    if(!c->originalValid||(__atomic_load_n(&restoreConfirmed,__ATOMIC_ACQUIRE)&&c->chip.level==c->original))return 0;',
    'BacklightRuntime skip restoreOriginal on halt',
)
bl_src = rep_once(
    bl_src,
    'static void dispose(Context *c){\n'
    '    int rc=shared_bus_release(c);',
    'static void dispose(Context *c){\n'
    '    Context *expected=c;\n'
    '    __atomic_compare_exchange_n(&gActiveBlContext,&expected,nullptr,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED);\n'
    '    int rc=shared_bus_release(c);',
    'BacklightRuntime clear gActiveBlContext on dispose',
)
bl_src = rep_once(
    bl_src,
    '    if(!rc){c->original=c->chip.level;c->originalValid=true;}',
    '    if(!rc){c->original=c->chip.level;c->originalValid=true;__atomic_store_n(&gActiveBlContext,c,__ATOMIC_RELEASE);}',
    'BacklightRuntime publish gActiveBlContext',
)
bl_src = rep_once(
    bl_src,
    '            __atomic_store_n(&self->running,false,__ATOMIC_RELEASE);\n'
    '            self->setProperty("EldenBacklightError",(uint32_t)rc,32);',
    '            __atomic_store_n(&self->running,false,__ATOMIC_RELEASE);\n'
    '            (void)self->publish(self->context->chip.level);\n'
    '            self->setProperty("EldenBacklightError",(uint32_t)rc,32);',
    'BacklightRuntime R1-PM-02 republish confirmed level on applyLevel error',
)
bl_src = rep_once(
    bl_src,
    'extern "C" int elden_backlight_request_stop(void){',
    'extern "C" void elden_backlight_power_off_for_halt(void){\n'
    '    __atomic_store_n(&gHaltBlank,1u,__ATOMIC_RELEASE);\n'
    '    Context *c=__atomic_load_n(&gActiveBlContext,__ATOMIC_ACQUIRE);\n'
    '    if(!c||c->platform.quarantined)return;\n'
    '    int fb=elden_aw99706_force_blank(&c->chip);\n'
    '    unsigned reg0d=(unsigned)(c->chip.led_config|(c->chip.enabled?0x80u:0u));\n'
    '    report("\\nELDEN_BACKLIGHT halt-power-off rc=%d level=%u reg0d=%02x\\n",fb,c->chip.level,reg0d);\n'
    '}\n'
    'extern "C" int elden_backlight_request_stop(void){',
    'BacklightRuntime export elden_backlight_power_off_for_halt',
)
bl_cpp_path.write_text(bl_src, encoding='utf-8')
assert '(s->observed_flags==8||s->observed_flags==9)' in (MAIN_REPO / 'drivers/EldenBacklight/SettledTrial.h').read_text('utf-8')

bl_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in bl_cmd:
    bvi = bl_cmd.index('-ivfsoverlay') + 1
    bov = json.loads(pathlib.Path(bl_cmd[bvi]).read_text('utf-8'))
    bov['fallthrough'] = True
    bov_p = bl_dir / 'BacklightRuntime.overlay.json'
    bov_p.write_text(json.dumps(bov), encoding='utf-8')
    bl_cmd[bvi] = str(bov_p)
old_bsrc = next(x for x in bl_cmd if x.endswith('/NativeHidInput.cpp'))
bl_cmd[bl_cmd.index(old_bsrc)] = str(bl_cpp_path)
bl_raw_o = bl_dir / 'BacklightRuntime.raw.o'
bl_late_o = bl_dir / 'BacklightRuntime.late.o'
bl_cmd[bl_cmd.index('-o') + 1] = str(bl_raw_o)
ins_b = bl_cmd.index('-cc1') + 1
bl_incs = [
    bl_gen,
    MAIN_REPO / 'drivers/EldenBacklight',
    AGY_WT / 'drivers/EldenBacklight',
    AGY_WT / 'profiles/v91/sources/backlight',
    AGY_WT / 'profiles/v91/sources/backlight-generated',
    AGY_WT / 'drivers/EldenPmicGlink',
    AGY_WT / 'drivers/EldenCamera',
    AGY_WT / 'package',
    AGY_WT / 'soc/sm8750/include',
]
bl_inc_flags = []
for inc in bl_incs:
    bl_inc_flags += ['-I', str(inc)]
bl_cmd = bl_cmd[:ins_b] + bl_inc_flags + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + bl_cmd[ins_b:]
# Verify preprocessor picks up MAIN_REPO/drivers/EldenBacklight/SettledTrial.h (flags 8||9)
bl_pp_cmd = list(bl_cmd)
bl_pp_cmd[bl_pp_cmd.index('-emit-obj')] = '-E'
bl_pp_out = bl_dir / 'BacklightRuntime.ii'
bl_pp_cmd[bl_pp_cmd.index('-o') + 1] = str(bl_pp_out)
run(bl_pp_cmd, 'bl-preprocess-h31', bl_dir, cwd=disp_cwd, env=env)
assert '(s->observed_flags==8||s->observed_flags==9)' in bl_pp_out.read_text('utf-8'), 'G10-04 FATAL: SettledTrial.h flags 8||9 not picked up!'
run(bl_cmd, 'bl-compile-h31', bl_dir, cwd=disp_cwd, env=env)
run([
    str(LLVM_OBJCOPY),
    '--remove-section=__DATA,__mod_init_func',
    '--globalize-symbol=__GLOBAL__sub_I_BacklightRuntime.cpp',
    str(bl_raw_o), str(bl_late_o),
], 'bl-late-h31', bl_dir)
assert mod_init_size(bl_late_o) == 0
assert_zero_fp_simd_obj(bl_late_o, 'BacklightRuntime.late.o')
bl_nm = subprocess.check_output([str(LLVM_NM), '-g', str(bl_late_o)], text=True)
assert 'T _elden_backlight_power_off_for_halt' in bl_nm
assert b'ELDEN_BACKLIGHT halt-power-off' in bl_late_o.read_bytes()
bl_ar_dir = bl_dir / 'ar'
bl_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(W52S5B_WORK / 'backlight/libEldenBacklight.a')], 'bl-extract-h31', bl_dir, cwd=bl_ar_dir)
shutil.copy2(bl_late_o, bl_ar_dir / 'BacklightRuntime.late.o')
bl_members = sorted(p.name for p in bl_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_bl_ar = bl_dir / 'libEldenBacklight.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_bl_ar), *bl_members], 'bl-ar-h31', bl_dir, cwd=bl_ar_dir)
print('[PASS] 3f libEldenBacklight.a rebuilt (G10-04 SettledTrial flags 8||9 + G6-3 halt-power-off, 0 FP/SIMD, mod_init=0)', flush=True)

# ---------------------------------------------------------------------------
# 4. libEldenGpu.a:
#    - G8-00c: ArmSmmu4K PR #6 with 100% UNMODIFIED ArmSmmu4KLive.h ABI!
#      Runs host C ABI & functional self-test before archiving!
#    - Preserves Adreno740 PR #39 bothRingsFencesLockFree + elden-smmu-huge=1 opt-in
# ---------------------------------------------------------------------------
gpu_hdrs = WORK / 'gpu_hdrs'
shutil.copytree(H16S / 'gpu_derived_hdrs', gpu_hdrs)

smmu_dir = WORK / 'smmu_src'
shutil.copytree(W46S1 / 'kernel/gpu_pinned/sources/smmu', smmu_dir)
orig_smmu_h_sha = hashlib.sha256((smmu_dir / 'ArmSmmu4KLive.h').read_bytes()).hexdigest()
run(['patch', '-p1', '-i', str(MAIN_REPO / 'patches/0020-arm-smmu-4k-pr6-2m-64k-hugepages.patch')], 'smmu-pr6-patch-h30', WORK, cwd=smmu_dir)
# G8-00c hard invariant: ArmSmmu4KLive.h MUST be 100% byte-for-byte identical to W46S1!
assert hashlib.sha256((smmu_dir / 'ArmSmmu4KLive.h').read_bytes()).hexdigest() == orig_smmu_h_sha, (
    'G8-00c FATAL: ArmSmmu4KLive.h was modified! Struct ABI break would recur!'
)

smmu_live_c = smmu_dir / 'ArmSmmu4KLive.c'
smmu_txt = smmu_live_c.read_text('utf-8')
smmu_txt = rep_once(
    smmu_txt,
    '#define CONTIG_BIT (UINT64_C(1)<<52)',
    '#define CONTIG_BIT (UINT64_C(1)<<52)\n'
    '/* H30 (G8-00c + B3-1 G2-02c): opt-in gate + ABI-safe hugepage counters (ArmSmmu4KLiveResult unchanged!). */\n'
    'volatile uint32_t elden_smmu_huge_enabled = 0u;\n'
    'volatile uint64_t elden_smmu_huge_stats[4] = {0, 0, 0, 0};',
    'ArmSmmu4KLive.c elden_smmu_huge_enabled + stats decl',
)
smmu_txt = rep_once(
    smmu_txt,
    'static int can_l2_block(const ArmSmmu4KRange *r,uint64_t va)\n{',
    'static int can_l2_block(const ArmSmmu4KRange *r,uint64_t va)\n{\n'
    '    if(!__atomic_load_n(&elden_smmu_huge_enabled,__ATOMIC_RELAXED))return 0;',
    'ArmSmmu4KLive.c can_l2_block opt-in gate',
)
smmu_txt = rep_once(
    smmu_txt,
    'static int can_l3_contig(const ArmSmmu4KRange *r,uint64_t iova)\n{',
    'static int can_l3_contig(const ArmSmmu4KRange *r,uint64_t iova)\n{\n'
    '    if(!__atomic_load_n(&elden_smmu_huge_enabled,__ATOMIC_RELAXED))return 0;',
    'ArmSmmu4KLive.c can_l3_contig opt-in gate',
)
smmu_live_c.write_text(smmu_txt, encoding='utf-8')

# G8-00c Host C ABI verification test: verify sizeof(ArmSmmu4KLiveResult) == W46S1 and compile cleanly!
abi_test_c = WORK / 'test_smmu_abi.c'
abi_test_c.write_text(
    '#include <stdio.h>\n#include <stddef.h>\n#include "ArmSmmu4KLive.h"\n'
    'int main(void) { printf("SIZEOF=%zu\\n", sizeof(ArmSmmu4KLiveResult)); return 0; }\n',
    encoding='utf-8',
)
abi_bin_new = WORK / 'test_smmu_abi_new'
abi_bin_orig = WORK / 'test_smmu_abi_orig'
subprocess.run(['cc', '-I', str(smmu_dir), str(abi_test_c), '-o', str(abi_bin_new)], check=True)
subprocess.run(['cc', '-I', str(W46S1 / 'kernel/gpu_pinned/sources/smmu'), str(abi_test_c), '-o', str(abi_bin_orig)], check=True)
sz_new = subprocess.check_output([str(abi_bin_new)], text=True).strip()
sz_orig = subprocess.check_output([str(abi_bin_orig)], text=True).strip()
assert sz_new == sz_orig, f'G8-00c ABI mismatch: {sz_new} != {sz_orig}'
print(f'[PASS] G8-00c Host ABI test: ArmSmmu4KLiveResult {sz_new} == W46S1 {sz_orig} (0-byte delta!)', flush=True)

smmu_obj = WORK / 'ArmSmmu4KLive.o'
run([
    str(CLANG), '-target', 'arm64-apple-ios17.0',
    '-ffreestanding', '-O2', '-fno-stack-protector',
    '-mgeneral-regs-only',
    '-I', str(smmu_dir),
    '-c', str(smmu_live_c), '-o', str(smmu_obj),
], 'smmu-live-compile-h30', WORK, env=env)
assert_zero_fp_simd_obj(smmu_obj, 'ArmSmmu4KLive.o')
assert mod_init_size(smmu_obj) == 0

# G12-DCVS + G12-DISP-SMMU: Derive & compile ALL Goal 12 hardened GPU TUs from git MAIN_REPO!
sys.path.insert(0, str(MAIN_REPO / 'drivers/EldenGpu'))
import RuntimeSource as _RtSrc
import AbiParitySource as _AbiSrc
import SubmitSource as _SubSrc
import MaintenanceSource as _MaintSrc

gpu_raw_dir = W46S1 / 'kernel/gpu_pinned/sources/gpu'
shutil.copy2(MAIN_REPO / 'drivers/EldenGpu/upstream/NativeAdrenoPhysPageIndex.h', gpu_hdrs / 'NativeAdrenoPhysPageIndex.h')
shutil.copy2(MAIN_REPO / 'drivers/EldenGpu/upstream/NativeAdrenoGlobalImportIndex.h', gpu_hdrs / 'NativeAdrenoGlobalImportIndex.h')

# 4a. NativeAdrenoVm.h + NativeAdrenoSubmit.{h,cpp} (G13-02 lock-free ring_done + 10s progressing compute + per-VM hang isolation)
vm_h = gpu_hdrs / 'NativeAdrenoVm.h'
vm_h_txt = rep_once(
    vm_h.read_text('utf-8'),
    '    bool unusable() const {return unusable_;}',
    '    bool unusable() const {return unusable_;}\n'
    '    void markUnusable() {unusable_=true;}',
    'NativeAdrenoVm.h G13-02 markUnusable()',
)
vm_h.write_text(vm_h_txt, encoding='utf-8')

sub_cpp_b, sub_h_b = _SubSrc.derive((gpu_raw_dir / 'NativeAdrenoSubmit.cpp').read_bytes(), (gpu_raw_dir / 'NativeAdrenoSubmit.h').read_bytes())
sub_cpp_b = _AbiSrc.derive('NativeAdrenoSubmit.cpp', sub_cpp_b)
sub_h_b = _AbiSrc.derive('NativeAdrenoSubmit.h', sub_h_b)
sub_h = gpu_hdrs / 'NativeAdrenoSubmit.h'
sub_h_txt = rep_once(
    sub_h_b.decode('utf-8'),
    '    bool fenceProgress(uint32_t *submitted,uint32_t *retired,uint32_t *rings=nullptr);',
    '    bool fenceProgress(uint32_t *submitted,uint32_t *retired,uint32_t *rings=nullptr);\n'
    '    bool bothRingsFencesLockFree(uint32_t *r0_sub,uint32_t *r0_hw,uint32_t *r1_sub,uint32_t *r1_hw) const;\n'
    '    bool hwRingDoneLockFree(uint32_t ring_done[2],uint32_t *recovery_epoch) const;',
    'NativeAdrenoSubmit.h bothRingsFencesLockFree + hwRingDoneLockFree decl',
)
sub_h.write_text(sub_h_txt, encoding='utf-8')
sub_cpp = WORK / 'NativeAdrenoSubmit.cpp'
sub_txt = rep_once(
    sub_cpp_b.decode('utf-8'),
    'bool NativeAdrenoSubmit::fenceProgress(uint32_t *submitted,uint32_t *retired,uint32_t *rings)\n{',
    'extern "C" bool elden_gpu_vm_record_hang_check_isolate(NativeAdrenoVm *vm,uint64_t nowUs) __attribute__((weak_import));\n'
    'bool NativeAdrenoSubmit::bothRingsFencesLockFree(uint32_t *r0_sub,uint32_t *r0_hw,uint32_t *r1_sub,uint32_t *r1_hw) const\n'
    '{\n'
    '    if(!attached_ || poisoned_ || !r0_sub || !r0_hw || !r1_sub || !r1_hw)return false;\n'
    '    uint32_t done[2]={0,0};\n'
    '    const unsigned count=__atomic_load_n(&ring_count_,__ATOMIC_ACQUIRE);\n'
    '    if(!count || !rings_[0])return false;\n'
    '    if(rings_[0]->fenceValue(&done[0]))return false;\n'
    '    if(count>1 && rings_[1] && rings_[1]->fenceValue(&done[1]))return false;\n'
    '    const uint32_t s0=rings_[0]->lastSubmitted();\n'
    '    const uint32_t s1=(count>1 && rings_[1])?rings_[1]->lastSubmitted():0;\n'
    '    if(!s0 && !s1)return false;\n'
    '    *r0_sub=s0; *r0_hw=s0?done[0]:0;\n'
    '    *r1_sub=s1; *r1_hw=s1?done[1]:0;\n'
    '    return true;\n'
    '}\n'
    'bool NativeAdrenoSubmit::hwRingDoneLockFree(uint32_t ring_done[2],uint32_t *recovery_epoch) const\n'
    '{\n'
    '    if(!attached_ || poisoned_ || !ring_done)return false;\n'
    '    const uint32_t ep0=__atomic_load_n(&recovery_epoch_,__ATOMIC_SEQ_CST);\n'
    '    const unsigned count=__atomic_load_n(&ring_count_,__ATOMIC_ACQUIRE);\n'
    '    if(!count || !rings_[0])return false;\n'
    '    uint32_t done[2]={0,0};\n'
    '    if(rings_[0]->fenceValue(&done[0]))return false;\n'
    '    if(count>1 && rings_[1] && rings_[1]->fenceValue(&done[1]))return false;\n'
    '    const uint32_t ep1=__atomic_load_n(&recovery_epoch_,__ATOMIC_SEQ_CST);\n'
    '    if(ep0!=ep1)return false;\n'
    '    ring_done[0]=done[0];\n'
    '    ring_done[1]=(count>1 && rings_[1])?done[1]:0u;\n'
    '    if(recovery_epoch)*recovery_epoch=ep1;\n'
    '    return true;\n'
    '}\n'
    'bool NativeAdrenoSubmit::fenceProgress(uint32_t *submitted,uint32_t *retired,uint32_t *rings)\n{',
    'NativeAdrenoSubmit.cpp bothRingsFencesLockFree + hwRingDoneLockFree impl',
)
sub_txt = rep_once(
    sub_txt,
    'bool NativeAdrenoSubmit::madeProgress()\n{\n    if(progress_retries_>=3)return false;',
    'bool NativeAdrenoSubmit::madeProgress()\n{\n    /* G13-02: busyMs=10000 (20 * 500ms = 10s when CP state is actively advancing; still 0.5-1s if truly stuck). */\n    if(progress_retries_>=19)return false;',
    'NativeAdrenoSubmit.cpp G13-02 10s progressing compute timeout',
)
sub_txt = rep_once(
    sub_txt,
    '    if(guilty) {\n'
    '        NativeAdrenoVm *vm=guilty->vm?guilty->vm:vm_;\n'
    '        vm->noteHang(vm!=vm_);out->guilty=vm;\n'
    '    }',
    '    if(guilty) {\n'
    '        NativeAdrenoVm *vm=guilty->vm?guilty->vm:vm_;\n'
    '        vm->noteHang(vm!=vm_);out->guilty=vm;\n'
    '        if(vm && vm!=vm_ && &elden_gpu_vm_record_hang_check_isolate!=nullptr) {\n'
    '            const uint64_t nowUs=(clock && clock->now_us)?clock->now_us(clock->cookie):0ULL;\n'
    '            if(elden_gpu_vm_record_hang_check_isolate(vm,nowUs))vm->markUnusable();\n'
    '        }\n'
    '    }',
    'NativeAdrenoSubmit.cpp G13-02 per-VM hang isolation hook',
)
sub_txt = rep_once(
    sub_txt,
    '    ++recovery_epoch_;bumpSurfaceGenOverflow();',
    '    (void)__atomic_add_fetch(&recovery_epoch_,1u,__ATOMIC_SEQ_CST);bumpSurfaceGenOverflow();',
    'NativeAdrenoSubmit.cpp G13-02 atomic recovery_epoch_ in recover()',
)
sub_txt = rep_once(
    sub_txt,
    '    if(!preempt_dead_) {gpuTraceEvent(GpuTraceRecovery,0,1,reason,preempt_.loaded(),fence_issued_);preempt_dead_=true;dead_reason_=reason;++recovery_epoch_;checkDisplayWatch(true);}',
    '    if(!preempt_dead_) {gpuTraceEvent(GpuTraceRecovery,0,1,reason,preempt_.loaded(),fence_issued_);preempt_dead_=true;dead_reason_=reason;(void)__atomic_add_fetch(&recovery_epoch_,1u,__ATOMIC_SEQ_CST);checkDisplayWatch(true);}',
    'NativeAdrenoSubmit.cpp G13-02 atomic recovery_epoch_ in markPreemptDead()',
)
sub_cpp.write_text(sub_txt, encoding='utf-8')

# 4b. NativeAdrenoA830HwInit.cpp (skip pipe==3 in restoreList)
hwinit_cpp = WORK / 'NativeAdrenoA830HwInit.cpp'
hwinit_cpp.write_bytes(_AbiSrc.derive('NativeAdrenoA830HwInit.cpp', (gpu_raw_dir / 'NativeAdrenoA830HwInit.cpp').read_bytes()))

# 4c. NativeAdrenoMemory.cpp (complete() failure descriptor leak fix)
mem_b = _RtSrc.memory((gpu_raw_dir / 'NativeAdrenoMemory.cpp').read_bytes())
mem_b = _MaintSrc.derive('NativeAdrenoMemory.cpp', mem_b)
mem_b = _AbiSrc.derive('NativeAdrenoMemory.cpp', mem_b)
mem_cpp = WORK / 'NativeAdrenoMemory.cpp'
mem_cpp.write_bytes(mem_b)

# 4d. NativeAdrenoVm.cpp (notOurFault + atomic counters + PhysPageIndex/GlobalImportIndex fixes)
vm_b = _MaintSrc.derive('NativeAdrenoVm.cpp', (gpu_raw_dir / 'NativeAdrenoVm.cpp').read_bytes())
vm_b = _AbiSrc.derive('NativeAdrenoVm.cpp', vm_b)
vm_cpp = WORK / 'NativeAdrenoVm.cpp'
vm_cpp.write_bytes(vm_b)

# 4e. NativeAdrenoGpuContext.cpp (atomic global fault counters)
gctx_cpp = WORK / 'NativeAdrenoGpuContext.cpp'
gctx_cpp.write_bytes(_MaintSrc.derive('NativeAdrenoGpuContext.cpp', (gpu_raw_dir / 'NativeAdrenoGpuContext.cpp').read_bytes()))

# 4f. NativeAdrenoPublish.cpp (swap updated git NativeAdrenoRotatePresent.inc + G13-02 VM isolation + display-wait wakeup + lock-free ring_done)
pub_cpp = WORK / 'NativeAdrenoPublish.cpp'
pub_txt = (H24_WORK / 'NativeAdrenoPublish.cpp').read_text('utf-8')
rot_marker = '/* === Elden GPU Rotate Present'
rot_idx = pub_txt.find(rot_marker)
if rot_idx < 0:
    rot_idx = pub_txt.index('struct EldenGpuRotatePresentState')
    rot_idx = pub_txt.rfind('namespace {', 0, rot_idx)
pub_txt = pub_txt[:rot_idx] + (MAIN_REPO / 'drivers/EldenGpu/NativeAdrenoRotatePresent.inc').read_text('utf-8') + '\n'
pub_txt = rep_once(
    pub_txt,
    'extern "C" void elden_gpu_dcvs_tune_tick(uint32_t outstanding) __attribute__((weak_import));\n',
    'extern "C" void elden_gpu_dcvs_tune_tick(uint32_t outstanding) __attribute__((weak_import));\n'
    'extern "C" bool elden_gpu_dcvs_wait_ms(uint32_t ms) __attribute__((weak_import));\n'
    'struct EldenVmIsolationSlot {\n'
    '    NativeAdrenoVm *vm;\n'
    '    uint64_t windowStartUs;\n'
    '    uint32_t hangs;\n'
    '    bool exempt,isolated;\n'
    '    char name[32];\n'
    '};\n'
    'static constexpr uint32_t kEldenVmIsoSlots=64u;\n'
    'static constexpr uint32_t kEldenVmIsoMaxHangs=3u;\n'
    'static constexpr uint64_t kEldenVmIsoWindowUs=60000000ULL;\n'
    'static EldenVmIsolationSlot gEldenVmIso[kEldenVmIsoSlots];\n'
    'static bool eldenVmIsoExemptName(const char *nm,bool server) {\n'
    '    if(server || !nm || !nm[0])return true;\n'
    '    return !strcmp(nm,"backboardd") || !strcmp(nm,"SpringBoard") || !strcmp(nm,"WindowServer") || !strcmp(nm,"render_server");\n'
    '}\n'
    'static void eldenVmIsoRegisterLocked(NativeAdrenoVm *vm,const char *nm,bool server) {\n'
    '    if(!vm)return;\n'
    '    int freeIdx=-1;\n'
    '    for(uint32_t i=0;i<kEldenVmIsoSlots;++i) {\n'
    '        if(gEldenVmIso[i].vm==vm) {freeIdx=int(i);break;}\n'
    '        if(!gEldenVmIso[i].vm && freeIdx<0)freeIdx=int(i);\n'
    '    }\n'
    '    if(freeIdx<0)return;\n'
    '    EldenVmIsolationSlot &sl=gEldenVmIso[freeIdx];\n'
    '    sl.vm=vm;sl.windowStartUs=0;sl.hangs=0;sl.isolated=false;\n'
    '    sl.exempt=eldenVmIsoExemptName(nm,server);\n'
    '    size_t n=0;while(nm && nm[n] && n+1<sizeof(sl.name)){sl.name[n]=nm[n];++n;}\n'
    '    sl.name[n]=0;\n'
    '}\n'
    'static void eldenVmIsoUnregisterLocked(NativeAdrenoVm *vm) {\n'
    '    if(!vm)return;\n'
    '    for(uint32_t i=0;i<kEldenVmIsoSlots;++i) {\n'
    '        if(gEldenVmIso[i].vm==vm){gEldenVmIso[i].vm=nullptr;gEldenVmIso[i].hangs=0;gEldenVmIso[i].isolated=false;break;}\n'
    '    }\n'
    '}\n'
    'extern "C" bool elden_gpu_vm_record_hang_check_isolate(NativeAdrenoVm *vm,uint64_t nowUs) {\n'
    '    if(!vm)return false;\n'
    '    for(uint32_t i=0;i<kEldenVmIsoSlots;++i) {\n'
    '        EldenVmIsolationSlot &sl=gEldenVmIso[i];\n'
    '        if(sl.vm!=vm)continue;\n'
    '        if(sl.exempt)return false;\n'
    '        if(!sl.windowStartUs || nowUs<sl.windowStartUs || (nowUs-sl.windowStartUs)>kEldenVmIsoWindowUs) {\n'
    '            sl.windowStartUs=nowUs;sl.hangs=1u;\n'
    '        } else {\n'
    '            sl.hangs++;\n'
    '        }\n'
    '        if(sl.hangs>=kEldenVmIsoMaxHangs) {\n'
    '            sl.isolated=true;\n'
    '            IOLog("ELDEN_GPU_VM_ISOLATE proc=%s hangs=%u/60s isolated=1\\n",sl.name,sl.hangs);\n'
    '            return true;\n'
    '        }\n'
    '        return false;\n'
    '    }\n'
    '    return false;\n'
    '}\n',
    'NativeAdrenoPublish.cpp G13-02 VM isolation + dcvs_wait_ms extern',
)
pub_txt = rep_once(
    pub_txt,
    '        IOSleep(500);\n'
    '        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n'
    '        IOLockLock(g.lock);\n'
    '        if(eldenGpuClosed(&eldenGate)){IOLockUnlock(g.lock);thread_terminate(current_thread());return;}\n'
    '        bool hung=false;\n'
    '        if(g.submit && g.submit->outstanding() && g.ring && !eldenRingFencePending(g.ring->lastSubmitted())) {\n'
    '            (void)g.submit->retireCompleted(g.lock);\n'
    '        }\n'
    '        const bool ifpcIdle=(&elden_gpu_ifpc_is_active && elden_gpu_ifpc_is_active()!=0u) && (!g.submit || !g.submit->outstanding());\n'
    '        if(!ifpcIdle && g.submit) {\n'
    '            EldenGpuOobScope oobScope(true);\n'
    '            if(!oobScope.ok() || g.submit->hangCheck(&hung))hung=false;\n'
    '        }\n'
    '        if(&elden_gpu_idle_votes_tick)elden_gpu_idle_votes_tick((g.submit && g.submit->outstanding())?1u:0u);\n'
    '        if(&elden_gpu_dcvs_tune_tick)elden_gpu_dcvs_tune_tick((g.submit && g.submit->outstanding())?1u:0u);',
    '        static uint64_t lastHangUs=0;\n'
    '        if(&elden_gpu_dcvs_wait_ms)(void)elden_gpu_dcvs_wait_ms(500u);\n'
    '        else IOSleep(500);\n'
    '        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n'
    '        IOLockLock(g.lock);\n'
    '        if(eldenGpuClosed(&eldenGate)){IOLockUnlock(g.lock);thread_terminate(current_thread());return;}\n'
    '        bool hung=false;\n'
    '        if(g.submit && g.submit->outstanding() && g.ring && !eldenRingFencePending(g.ring->lastSubmitted())) {\n'
    '            (void)g.submit->retireCompleted(g.lock);\n'
    '        }\n'
    '        const uint64_t nowHangUs=g.clock.now_us?g.clock.now_us(g.clock.cookie):0ULL;\n'
    '        const bool dueHang=(!lastHangUs || !nowHangUs || nowHangUs<lastHangUs || (nowHangUs-lastHangUs)>=450000ULL);\n'
    '        const bool ifpcIdle=(&elden_gpu_ifpc_is_active && elden_gpu_ifpc_is_active()!=0u) && (!g.submit || !g.submit->outstanding());\n'
    '        if(dueHang) {\n'
    '            if(nowHangUs)lastHangUs=nowHangUs;\n'
    '            if(!ifpcIdle && g.submit) {\n'
    '                EldenGpuOobScope oobScope(true);\n'
    '                if(!oobScope.ok() || g.submit->hangCheck(&hung))hung=false;\n'
    '            }\n'
    '            if(&elden_gpu_idle_votes_tick)elden_gpu_idle_votes_tick((g.submit && g.submit->outstanding())?1u:0u);\n'
    '        }\n'
    '        if(&elden_gpu_dcvs_tune_tick)elden_gpu_dcvs_tune_tick((g.submit && g.submit->outstanding())?1u:0u);',
    'NativeAdrenoPublish.cpp G13-02 display-wait wakeup + 450ms hangCheck cadence gate',
)
pub_txt = rep_once(
    pub_txt,
    '    IOLockUnlock(g.lock);\n'
    '    if(core)delete core;\n'
    '    if(!ok){IOLog("ELDEN_GPU_UC mount proc=%s ok=0',
    '    if(ok && !kernel && space_ && space_->vm())eldenVmIsoRegisterLocked(space_->vm(),name_,server);\n'
    '    IOLockUnlock(g.lock);\n'
    '    if(core)delete core;\n'
    '    if(!ok){IOLog("ELDEN_GPU_UC mount proc=%s ok=0',
    'NativeAdrenoPublish.cpp G13-02 mount VM iso register',
)
pub_txt = rep_once(
    pub_txt,
    '        if(!status && space_) {status=g.submit->forgetVm(space_->vm(),&g.clock,2000000);gEldenLastSubmitVm=nullptr;}',
    '        if(space_ && space_->vm())eldenVmIsoUnregisterLocked(space_->vm());\n'
    '        if(!status && space_) {status=g.submit->forgetVm(space_->vm(),&g.clock,2000000);gEldenLastSubmitVm=nullptr;}',
    'NativeAdrenoPublish.cpp G13-02 clientClose VM iso unregister',
)
pub_txt = rep_once(
    pub_txt,
    '    uint32_t submitted=0,retired=0;\n'
    '    if(!native_adreno_fences(&submitted,&retired))return false;\n'
    '    return fence<=submitted && retired<fence;\n'
    '}',
    '    uint32_t submitted=0,retired=0;\n'
    '    if(!native_adreno_fences(&submitted,&retired))return false;\n'
    '    const uint32_t fp=uint32_t(fence);\n'
    '    return (int32_t)(fp-submitted)<=0 && (int32_t)(fp-retired)>0;\n'
    '}\n'
    'extern "C" void native_adreno_register_restart(IOReturn (*restart)(void *,NativeAdrenoRing *,uint32_t),void *cookie)\n'
    '{\n'
    '    if(g.lock)IOLockLock(g.lock);\n'
    '    g.restart=restart;g.restart_cookie=cookie;\n'
    '    if(g.lock)IOLockUnlock(g.lock);\n'
    '}\n'
    'extern "C" bool native_adreno_ring_done_lockfree(uint32_t ring_done[2],uint32_t *recovery_epoch)\n'
    '{\n'
    '    if(!g.published || !g.submit || !ring_done)return false;\n'
    '    return g.submit->hwRingDoneLockFree(ring_done,recovery_epoch);\n'
    '}',
    'NativeAdrenoPublish.cpp G12/G13 wrap-safe fencePending + restart + native_adreno_ring_done_lockfree',
)
pub_txt = rep_once(
    pub_txt,
    '        if(submitting && connection->live_ && g.submit && g.submit->tableMode()==1 && g.clock.now_us) {\n'
    '            NativeAdrenoVm *const targetVm=connection->kernel_?g.vm:(connection->space_?connection->space_->vm():nullptr);\n'
    '            const uint64_t drainBegan=g.clock.now_us(g.clock.cookie);\n'
    '            while(connection->live_ && !eldenGpuClosed(&eldenGate) && targetVm && targetVm!=gEldenLastSubmitVm && !g.ring->poisoned()) {\n'
    '                (void)g.submit->retireCompleted(g.lock);\n'
    '                if(!g.submit->outstanding())break;\n'
    '                const uint64_t elapsed=g.clock.now_us(g.clock.cookie)-drainBegan;\n'
    '                if(elapsed>=2000000ULL)break;',
    '        bool tableDrainTimedOut=false;\n'
    '        if(submitting && connection->live_ && g.submit && g.submit->tableMode()==1 && g.clock.now_us) {\n'
    '            NativeAdrenoVm *const targetVm=connection->kernel_?g.vm:(connection->space_?connection->space_->vm():nullptr);\n'
    '            const uint64_t drainBegan=g.clock.now_us(g.clock.cookie);\n'
    '            while(connection->live_ && !eldenGpuClosed(&eldenGate) && targetVm && targetVm!=gEldenLastSubmitVm && !g.ring->poisoned()) {\n'
    '                (void)g.submit->retireCompleted(g.lock);\n'
    '                if(!g.submit->outstanding())break;\n'
    '                const uint64_t elapsed=g.clock.now_us(g.clock.cookie)-drainBegan;\n'
    '                if(elapsed>=2000000ULL){tableDrainTimedOut=true;break;}',
    'NativeAdrenoPublish.cpp G12 tableDrainTimedOut flag',
)
pub_txt = rep_once(
    pub_txt,
    '        {\n'
    '            if(submitting && &elden_gpu_idle_votes_wake)elden_gpu_idle_votes_wake();\n'
    '            if(submitting && &elden_gpu_note_render_lease)elden_gpu_note_render_lease((uint64_t)(uintptr_t)current_thread(),(uint64_t)(uintptr_t)current_task());\n'
    '            EldenGpuOobScope oobScope(submitting);\n'
    '            status=!oobScope.ok()?kIOReturnIOError:(connection->live_?connection->core_->dispatch(method,input,input_size,output,output_size,&g.clock):kIOReturnNotReady);\n'
    '        }',
    '        if(tableDrainTimedOut) {\n'
    '            status=kIOReturnTimeout;\n'
    '        } else {\n'
    '            if(submitting && &elden_gpu_idle_votes_wake)elden_gpu_idle_votes_wake();\n'
    '            if(submitting && &elden_gpu_note_render_lease)elden_gpu_note_render_lease((uint64_t)(uintptr_t)current_thread(),(uint64_t)(uintptr_t)current_task());\n'
    '            EldenGpuOobScope oobScope(submitting);\n'
    '            status=!oobScope.ok()?kIOReturnIOError:(connection->live_?connection->core_->dispatch(method,input,input_size,output,output_size,&g.clock):kIOReturnNotReady);\n'
    '        }',
    'NativeAdrenoPublish.cpp G12 return kIOReturnTimeout on tableDrainTimedOut',
)
pub_txt = rep_once(
    pub_txt,
    'extern "C" bool native_adreno_fences(uint32_t *submitted,uint32_t *retired)\n{\n    return native_adreno_fences_detail(submitted,retired,nullptr);\n}',
    'extern "C" bool native_adreno_fences(uint32_t *submitted,uint32_t *retired)\n{\n    return native_adreno_fences_detail(submitted,retired,nullptr);\n}\n'
    'extern "C" bool native_adreno_both_rings_fences(uint32_t *r0_sub,uint32_t *r0_hw,uint32_t *r1_sub,uint32_t *r1_hw)\n'
    '{\n'
    '    if(!g.published || !g.submit)return false;\n'
    '    return g.submit->bothRingsFencesLockFree(r0_sub,r0_hw,r1_sub,r1_hw);\n'
    '}\n'
    'extern "C" volatile uint32_t elden_smmu_huge_enabled;',
    'NativeAdrenoPublish.cpp export native_adreno_both_rings_fences + smmu huge decl',
)
pub_txt = rep_once(
    pub_txt,
    'extern "C" IOReturn native_adreno_publish(NativeAdrenoVm *vm,NativeAdrenoSubmit *submit,NativeAdrenoRing *ring,',
    'static void eldenInitSmmuHugeOptIn(void)\n'
    '{\n'
    '    uint32_t v=0u;\n'
    '    if(PE_parse_boot_argn("elden-smmu-huge",&v,sizeof(v)) && v==1u) {\n'
    '        __atomic_store_n(&elden_smmu_huge_enabled,1u,__ATOMIC_RELEASE);\n'
    '        IOLog("\\nELDEN_SMMU_HUGE enabled=1 (ArmSmmu4K PR#6 2MiB-L2 + 64KiB-L3-Contig)\\n");\n'
    '    }\n'
    '}\n'
    'extern "C" IOReturn native_adreno_publish(NativeAdrenoVm *vm,NativeAdrenoSubmit *submit,NativeAdrenoRing *ring,',
    'NativeAdrenoPublish.cpp eldenInitSmmuHugeOptIn helper',
)
pub_txt = rep_once(
    pub_txt,
    '    g.service=service;g.published=true;',
    '    eldenInitSmmuHugeOptIn();\n    g.service=service;g.published=true;',
    'NativeAdrenoPublish.cpp call eldenInitSmmuHugeOptIn',
)
pub_cpp.write_text(pub_txt, encoding='utf-8')


def compile_gpu_cpp(src_cpp: pathlib.Path, out_obj: pathlib.Path, log_name: str):
    gcmd = strip_ubsan_and_fp(list(nres[str(disp_idx)]['command']))
    gov = json.loads((H16S / 'gpu-runtime-compile-h16s.overlay.json').read_text('utf-8'))
    for r in gov['roots']:
        if r['name'].endswith('/NativeLegacyDisplay.cpp') or r['external-contents'].endswith('/EldenGpuRuntime.cpp'):
            r['external-contents'] = str(src_cpp)
    gov_p = WORK / f'{log_name}.overlay.json'
    gov_p.write_text(json.dumps(gov), encoding='utf-8')
    gcmd[gcmd.index('-ivfsoverlay') + 1] = str(gov_p)
    gcmd[gcmd.index('-o') + 1] = str(out_obj)
    for i in range(len(gcmd) - 1, -1, -1):
        if gcmd[i].endswith('.cpp'):
            gcmd[i] = str(src_cpp)
            break
    ins_g = gcmd.index('-cc1') + 1
    gcmd = gcmd[:ins_g] + [
        *MACRO_PREFIX_FLAGS,
        '-I', str(gpu_hdrs),
        '-I', str(smmu_dir),
        '-I', str(MAIN_REPO / 'drivers/EldenGpu'),
        '-I', str(MAIN_REPO / 'drivers/EldenGpu/upstream'),
        '-I', str(W37 / 'kernel/gpu_src'),
        '-I', str(W46S1 / 'kernel/gpu_pinned/sources/soc'),
        '-I', str(W46S1 / 'kernel/gpu_pinned/sources/soc/kits/Sm8750Platform'),
        '-I', str(W46S1 / 'kernel/gpu_pinned/sources/gpu'),
        '-I', str(W46S1 / 'kernel/gpu_pinned/sources/pm4'),
        '-I', str(W46S1 / 'kernel/gpu_pinned/sources/firmware'),
        '-I', str(W46S1 / 'kernel/gpu_fw'),
        '-I', str(W46S1 / 'kernel/gpu_pinned/sources/metal'),
        '-I', str(AGY_WT / 'drivers/EldenGpu'),
        '-I', str(AGY_WT / 'drivers/EldenGpu/upstream'),
        '-I', str(AGY_WT / 'soc/sm8750/include'),
        '-I', '/root/elden-r86-work/clean-bt-kernel-linux2/source/xnu/iokit',
        '-target-feature', '-neon', '-target-feature', '-fp-armv8',
    ] + gcmd[ins_g:]
    run(gcmd, log_name, WORK, cwd=gpu_iokit_cwd, env=env)
    assert_zero_fp_simd_obj(out_obj, out_obj.name)


# 4f2. NativeAdrenoRing.o (UniXNU/Adreno740 PR #43 7bc4d61ca4: emit CP_SET_MARKER 0x101 IFPC disable
#      at the VERY START of emitPrologue, strictly BEFORE CP_RESET_CONTEXT_STATE and CP_SMMU_TABLE_UPDATE!)
ring_txt = (gpu_raw_dir / 'NativeAdrenoRing.cpp').read_text('utf-8')
ring_txt = rep_once(
    ring_txt,
    '    size_t n=packet(words,0,RingThreadControl,&br,1);\n'
    '    if(reset) {',
    '    // UniXNU/Adreno740 PR #43 (7bc4d61ca4): Disable IFPC (CP_SET_MARKER 0x101) at the very\n'
    '    // start of emitPrologue — strictly BEFORE context reset and CP_SMMU_TABLE_UPDATE —\n'
    '    // so GX cannot collapse into IFPC mid page-table switch and hard-hang Adreno 830!\n'
    '    size_t n=packet(words,0,RingSetMarker,&marker,1);\n'
    '    if(n)n=packet(words,n,RingThreadControl,&br,1);\n'
    '    if(reset) {',
    'NativeAdrenoRing.cpp PR #43 emit CP_SET_MARKER 0x101 at emitPrologue start',
)
ring_txt = rep_once(
    ring_txt,
    '    if(n)n=packet(words,n,RingThreadControl,&both,1);\n'
    '    if(n)n=packet(words,n,RingSetMarker,&marker,1);\n'
    '    if(n!=count)return poison();',
    '    if(n)n=packet(words,n,RingThreadControl,&both,1);\n'
    '    if(n!=count)return poison();',
    'NativeAdrenoRing.cpp PR #43 remove late CP_SET_MARKER 0x101 at emitPrologue end',
)
ring_cpp = WORK / 'NativeAdrenoRing.cpp'
ring_cpp.write_text(ring_txt, encoding='utf-8')

# Host ASan/UBSan functional verification of NativeAdrenoRing::emitPrologue (PR #43) on A830:
ring_test_inc = WORK / 'ring_test_inc'
(ring_test_inc / 'IOKit').mkdir(parents=True, exist_ok=True)
(ring_test_inc / 'IOKit/IOLib.h').write_text(
    '#pragma once\n#include <stdint.h>\n#include <stddef.h>\n'
    'typedef int IOReturn;\n'
    'enum { kIOReturnSuccess=0, kIOReturnBadArgument=-1, kIOReturnNotReady=-2, kIOReturnBusy=-3, '
    'kIOReturnIOError=-4, kIOReturnUnsupported=-5, kIOReturnNoSpace=-6, kIOReturnNoResources=-7, kIOReturnTimeout=-8 };\n'
    'static inline void IODelay(unsigned) {}\n',
    encoding='utf-8',
)
(ring_test_inc / 'IOKit/IOReturn.h').write_text('#pragma once\n#include <IOKit/IOLib.h>\n', encoding='utf-8')
(ring_test_inc / 'IOKit/IOTypes.h').write_text('#pragma once\n#include <IOKit/IOLib.h>\n', encoding='utf-8')
ring_test_cpp = WORK / 'test_ring_pr43_ifpc.cpp'
ring_test_cpp.write_text(
    '#include <cassert>\n#include <cstdio>\n#include <cstdint>\n'
    '#include "NativeAdrenoRing.h"\n'
    'static uint32_t g_regs[4096];\n'
    'static IOReturn rd32(void *, uint32_t r, uint32_t *v) { *v = (r < 4096) ? g_regs[r] : 0u; return 0; }\n'
    'static IOReturn wr32(void *, uint32_t r, uint32_t v) { if (r < 4096) g_regs[r] = v; return 0; }\n'
    'static IOReturn bar(void *) { return 0; }\n'
    'static IOReturn cpub(void *, const volatile uint32_t *, size_t) { return 0; }\n'
    'static IOReturn cacq(void *, volatile uint32_t *, size_t) { return 0; }\n'
    'int main() {\n'
    '    alignas(4096) uint32_t ring[2048] = {};\n'
    '    alignas(64) uint32_t fence[256] = {};\n'
    '    NativeAdrenoRingIo io{nullptr, wr32, rd32, bar, nullptr, nullptr};\n'
    '    NativeAdrenoRingCache ca{nullptr, cpub, cacq};\n'
    '    NativeAdrenoRing r;\n'
    '    assert(r.attach(&io, &ca, ring, sizeof(ring), 0x10000000ULL, fence, sizeof(fence), 0x20000000ULL, NativeAdrenoChipA830) == 0);\n'
    '    r.requestContextReset();\n'
    '    r.useTable(0x30000000ULL | (1ULL << 48));\n'
    '    uint32_t ib[4] = {0x703f0003u, 0x40000000u, 0u, 16u};\n'
    '    uint32_t seq = 0;\n'
    '    assert(r.submitFramed(ib, 4, &seq) == 0);\n'
    '    // Verify packet 0 is CP_SET_MARKER (0x65, count=1) with payload 0x101 (IFPC disable)\n'
    '    assert((ring[0] >> 28) == 7u && ((ring[0] >> 16) & 0x7Fu) == 0x65u && (ring[0] & 0x7FFFu) == 1u);\n'
    '    assert(ring[1] == 0x101u);\n'
    '    int pos_marker = -1, pos_reset = -1, pos_smmu = -1;\n'
    '    for (uint32_t i = 0; i < r.writePointer(); ) {\n'
    '        uint32_t h = ring[i], ty = h >> 28;\n'
    '        if (ty == 7u) {\n'
    '            uint32_t op = (h >> 16) & 0x7Fu, cnt = h & 0x7FFFu;\n'
    '            if (op == 0x65u && cnt == 1u && ring[i + 1] == 0x101u && pos_marker < 0) pos_marker = (int)i;\n'
    '            if (op == 0x1fu && pos_reset < 0) pos_reset = (int)i;\n'
    '            if (op == 0x53u && pos_smmu < 0) pos_smmu = (int)i;\n'
    '            i += 1u + cnt;\n'
    '        } else if (ty == 4u) { i += 1u + (h & 0x7Fu); } else { ++i; }\n'
    '    }\n'
    '    assert(pos_marker == 0 && pos_reset > pos_marker && pos_smmu > pos_reset);\n'
    '    std::printf("[PASS] PR #43 IFPC Host ASan/UBSan test: CP_SET_MARKER(0x101)@%d < RESET@%d < SMMU_TABLE_UPDATE@%d\\n", pos_marker, pos_reset, pos_smmu);\n'
    '    return 0;\n'
    '}\n',
    encoding='utf-8',
)
ring_test_bin = WORK / 'test_ring_pr43_ifpc'
pm4_host_o = WORK / 'AdrenoPM4_host.o'
subprocess.run([
    'cc', '-O2', '-g', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
    '-I', str(W46S1 / 'kernel/gpu_pinned/sources/pm4'),
    '-c', str(W46S1 / 'kernel/gpu_pinned/sources/pm4/AdrenoPM4.c'),
    '-o', str(pm4_host_o),
], check=True)
subprocess.run([
    'c++', '-std=c++17', '-O2', '-g', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
    '-I', str(ring_test_inc),
    '-I', str(gpu_hdrs),
    '-I', str(W46S1 / 'kernel/gpu_pinned/sources/pm4'),
    '-I', str(gpu_raw_dir),
    str(ring_cpp),
    str(pm4_host_o),
    str(gpu_raw_dir / 'NativeAdrenoPreempt.cpp'),
    str(ring_test_cpp),
    '-o', str(ring_test_bin),
], check=True)
print(subprocess.check_output(['setarch', 'x86_64', '-R', str(ring_test_bin)], text=True).strip(), flush=True)

sub_obj = WORK / 'NativeAdrenoSubmit.o'
pub_obj = WORK / 'NativeAdrenoPublish.o'
hwinit_obj = WORK / 'NativeAdrenoA830HwInit.o'
mem_obj = WORK / 'NativeAdrenoMemory.o'
vm_obj = WORK / 'NativeAdrenoVm.o'
gctx_obj = WORK / 'NativeAdrenoGpuContext.o'
ring_obj = WORK / 'NativeAdrenoRing.o'
compile_gpu_cpp(sub_cpp, sub_obj, 'gpu-submit-compile-h33')
compile_gpu_cpp(pub_cpp, pub_obj, 'gpu-publish-compile-h33')
compile_gpu_cpp(hwinit_cpp, hwinit_obj, 'gpu-hwinit-compile-h33')
compile_gpu_cpp(mem_cpp, mem_obj, 'gpu-memory-compile-h33')
compile_gpu_cpp(vm_cpp, vm_obj, 'gpu-vm-compile-h33')
compile_gpu_cpp(gctx_cpp, gctx_obj, 'gpu-gpuctx-compile-h33')
compile_gpu_cpp(ring_cpp, ring_obj, 'gpu-ring-compile-h34')

# 4g. EldenGpuRuntime.o (preserves H26 ELDEN_GPU_IOCOHER + IFPC + applies G12/G13-02 unified DCVS cliff fix,
#     display-wait wakeup, opt-in SM8750 6 MiB LLCC SCID 9/11 + GBIF replay, TSENS >500ms, bounded restart!)
gpu_rt_src = (H26_WORK / 'EldenGpuRuntime.cpp').read_text('utf-8')
gpu_rt_src = rep_once(
    gpu_rt_src,
    '#include <IOKit/IOLocks.h>',
    '#include <IOKit/IOLocks.h>\n#include <kern/sched_prim.h>\n#include <kern/thread.h>',
    'EldenGpuRuntime.cpp G13-02 sched_prim/thread headers',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '#include "EldenGpuVotes.h"',
    '#include "EldenGpuVotes.h"\n#include "EldenGpuDcvsPolicy.h"\n#include "EldenSm8750Llcc.h"\n'
    'extern "C" volatile uint32_t elden_thermal_info[11] __attribute__((weak_import));\n'
    'extern "C" volatile int32_t elden_thermal_now[7] __attribute__((weak_import));\n'
    'extern "C" void elden_tsens_sample(void) __attribute__((weak_import));\n'
    'static volatile uint64_t gEldenTsensLastSampleUs=0ULL;\n'
    'static int elden_gpu_tsens_mc(int32_t *out_mc,uint64_t now_us=0ULL) {\n'
    '    if(!out_mc)return -22;\n'
    '    const volatile uint32_t *tinfo=elden_thermal_info;\n'
    '    const volatile int32_t *tnow=elden_thermal_now;\n'
    '    if(!tinfo || !tnow)return -1;\n'
    '    if(!now_us) {\n'
    '        uint64_t ns=0ULL;absolutetime_to_nanoseconds(mach_absolute_time(),&ns);now_us=ns/1000ULL;\n'
    '    }\n'
    '    const uint64_t last_us=__atomic_load_n(&gEldenTsensLastSampleUs,__ATOMIC_ACQUIRE);\n'
    '    const bool stale=(tinfo[0]!=2u)||!last_us||(now_us<last_us)||((now_us-last_us)>=500000ULL);\n'
    '    if(stale) {\n'
    '        void (*tsample)(void)=elden_tsens_sample;\n'
    '        if(tsample)tsample();\n'
    '        if(tinfo[0]!=2u)return -1;\n'
    '        __atomic_store_n(&gEldenTsensLastSampleUs,now_us,__ATOMIC_RELEASE);\n'
    '    }\n'
    '    const int32_t mc=tnow[3];\n'
    '    if(mc==ELDEN_GPU_THERMAL_NONE || mc<-40000 || mc>150000)return -1;\n'
    '    *out_mc=mc;\n'
    '    return 0;\n'
    '}\n'
    'extern "C" void native_adreno_register_restart(IOReturn (*restart)(void *,NativeAdrenoRing *,uint32_t),void *cookie) __attribute__((weak_import));',
    'EldenGpuRuntime.cpp G12/G13-02 include EldenGpuDcvsPolicy.h + EldenSm8750Llcc.h + externs',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    'static constexpr uint32_t kEldenGpuDcvsActiveMinDefault=3u;     /* UniXNU-sheng f1fb88d: gpu-dcvs-active-min=3 */\n'
    'static constexpr uint32_t kEldenGpuDcvsTopBusyPctDefault=85u;   /* UniXNU-sheng cef3848: kGpuTop 75% -> 85% */\n'
    'static constexpr uint32_t kEldenGpuRenderLeaseSlots=64u;        /* SM8750 6x Oryon-M + 2x Oryon-L 64-slot lock-free seqlock */\n'
    'static constexpr uint32_t kEldenGpuRenderLeaseMsDefault=250u;   /* 250 ms GPU render lease window */',
    'static constexpr uint32_t kEldenGpuDcvsActiveMinDefault=ELDEN_GPU_DCVS_ACTIVE_MIN_DEFAULT;\n'
    'static constexpr uint32_t kEldenGpuDcvsColdFloorMsDefault=ELDEN_GPU_DCVS_COLD_FLOOR_MS_DEFAULT;\n'
    'static constexpr uint32_t kEldenGpuDcvsColdFloorOpp=ELDEN_GPU_DCVS_COLD_FLOOR_OPP;\n'
    'static constexpr uint32_t kEldenGpuDcvsTopBusyPctDefault=ELDEN_GPU_DCVS_TOP_BUSY_PCT;\n'
    'static constexpr uint32_t kEldenGpuRenderLeaseSlots=64u;        /* SM8750 6x Oryon-M + 2x Oryon-L 64-slot lock-free seqlock */\n'
    'static constexpr uint32_t kEldenGpuRenderLeaseMsDefault=ELDEN_GPU_RENDER_LEASE_MS_DEFAULT; /* G13-02: 1000 ms GPU render lease window */\n'
    'static constexpr uint32_t kEldenGpuMaxRestarts=3u;\n'
    'static volatile uint64_t dcvsColdFloorUntilUs=0ULL,dcvsWindowStartUs=0ULL,dcvsWindowActiveUs=0ULL;\n'
    'static volatile uint64_t dcvsDisplayWaitUs=0ULL,dcvsDisplayWaitWakes=0ULL;\n'
    'static volatile uint32_t dcvsColdFloorMs=kEldenGpuDcvsColdFloorMsDefault,eldenGpuRestartCount=0u,eldenGpuIsrInFlight=0u;\n'
    'static volatile uint32_t dcvsLastThermalCap=0u,dcvsWaitEvent=0u;\n'
    'static struct elden_gpu_thermal_state dcvsThermalState={0};\n'
    'static struct elden_gpu_r3b_thermal_state dcvsR3bState={};',
    'EldenGpuRuntime.cpp G12/G13-02 unified constants & state',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    'struct State {\n'
    '    IOLock *oob_lock=nullptr;',
    'struct State {\n'
    '    IOLock *oob_lock=nullptr;\n'
    '    Window llcc[EldenLlccBlocks];\n'
    '    EldenLlccState llcc_state{};\n'
    '    uint32_t llcc_gpu_scid=0u;',
    'EldenGpuRuntime.cpp G13-02 State LLCC fields',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    if(__atomic_load_n(&oobGpuRefCount,__ATOMIC_ACQUIRE)!=0u)return;',
    '    if(__atomic_load_n(&oobGpuRefCount,__ATOMIC_ACQUIRE)!=0u)return;\n'
    '    if(__atomic_load_n(&eldenGpuIsrInFlight,__ATOMIC_ACQUIRE)!=0u)return;',
    'EldenGpuRuntime.cpp G12 flushOobGpuLocked ISR guard',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    'int elden_scm_invoke(void *cookie,uint64_t r[8]) {\n'
    '    uint64_t orig[8];\n'
    '    for(unsigned i=0;i<8;++i)orig[i]=r[i];\n'
    '    for(unsigned attempt=0;attempt<=32;++attempt) {',
    'int elden_scm_invoke(void *cookie,uint64_t r[8]) {\n'
    '    const uint64_t beganUs=clockUs();\n'
    '    uint64_t orig[8];\n'
    '    for(unsigned i=0;i<8;++i)orig[i]=r[i];\n'
    '    for(unsigned attempt=0;attempt<=32;++attempt) {\n'
    '        if(attempt>0 && (clockUs()-beganUs)>=500000ULL)return 0;',
    'EldenGpuRuntime.cpp G12 500ms SCM cap',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    'static void eldenGpuFenceIsr(void *) {\n'
    '    if(!__atomic_load_n(&eldenGpuIrqActive,__ATOMIC_ACQUIRE))return;\n'
    '    State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
    '    if(!st)return;\n'
    '    __atomic_fetch_add(&eldenGpuIrqCount,1ULL,__ATOMIC_RELAXED);\n'
    '    const bool ifpc=__atomic_load_n(&ifpcActive,__ATOMIC_ACQUIRE)!=0u;\n'
    '    if(ifpc && !eldenGpuIsrKeepAlive(st,true)) {\n'
    '        __atomic_fetch_add(&eldenGpuIrqKeepaliveTimeouts,1ULL,__ATOMIC_RELAXED);\n'
    '        (void)eldenGpuIsrKeepAlive(st,false);\n'
    '        if(__atomic_add_fetch(&eldenGpuIrqStuckRun,1u,__ATOMIC_RELAXED)>=kEldenGpuIrqStormLimit) {\n'
    '            __atomic_fetch_add(&eldenGpuIrqStormTrips,1u,__ATOMIC_RELAXED);\n'
    '            eldenGpuIrqStop(false);\n'
    '        }\n'
    '        return;\n'
    '    }',
    'static IOReturn eldenGpuBoundedRestart(void *,NativeAdrenoRing *,uint32_t) {\n'
    '    State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
    '    if(!st || !st->oob_lock || st->gmu.poisoned)return kIOReturnNotReady;\n'
    '    const uint32_t attempt=__atomic_add_fetch(&eldenGpuRestartCount,1u,__ATOMIC_ACQ_REL);\n'
    '    if(attempt>kEldenGpuMaxRestarts) {\n'
    '        IOLog("ELDEN_GPU_RESTART budget_exhausted attempt=%u/%u\\n",attempt,kEldenGpuMaxRestarts);\n'
    '        return kIOReturnNotReady;\n'
    '    }\n'
    '    const int oob=acquireOobGpu();\n'
    '    if(oob<0)return kIOReturnIOError;\n'
    '    uint32_t rbbmSt=0;\n'
    '    IOLockLock(st->oob_lock);\n'
    '    (void)st->core[Sm8750GmuGpu].read(size_t(kEldenGpuRbbmStatusReg)*4u,&rbbmSt);\n'
    '    if(rbbmSt)(void)st->core[Sm8750GmuGpu].write(size_t(kEldenGpuRbbmClearReg)*4u,rbbmSt);\n'
    '    __atomic_store_n(&st->faulted,false,__ATOMIC_RELEASE);\n'
    '    __atomic_store_n(&eldenGpuIrqStuckRun,0u,__ATOMIC_RELEASE);\n'
    '    if(st->llcc_gpu_scid==EldenLlccSliceGpu) {\n'
    '        (void)st->core[Sm8750GmuGpu].write(size_t(EldenA830GbifScacheCntl0Reg)*4u,EldenA830GbifScacheCntl0Scid9);\n'
    '        (void)st->core[Sm8750GmuGpu].write(size_t(EldenA830GbifScacheCntl1Reg)*4u,EldenA830GbifScacheCntl1Scid9);\n'
    '    }\n'
    '    IOLockUnlock(st->oob_lock);\n'
    '    if(oob>0)releaseOobGpu();\n'
    '    IOLog("ELDEN_GPU_RESTART attempt=%u/%u rbbm=0x%x rc=0\\n",attempt,kEldenGpuMaxRestarts,rbbmSt);\n'
    '    return kIOReturnSuccess;\n'
    '}\n'
    'static void eldenGpuFenceIsr(void *) {\n'
    '    if(!__atomic_load_n(&eldenGpuIrqActive,__ATOMIC_ACQUIRE))return;\n'
    '    State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
    '    if(!st)return;\n'
    '    __atomic_add_fetch(&eldenGpuIsrInFlight,1u,__ATOMIC_ACQ_REL);\n'
    '    __atomic_fetch_add(&eldenGpuIrqCount,1ULL,__ATOMIC_RELAXED);\n'
    '    const bool ifpc=__atomic_load_n(&ifpcActive,__ATOMIC_ACQUIRE)!=0u;\n'
    '    const bool needKeepAlive=(ifpc && __atomic_load_n(&oobGpuRefCount,__ATOMIC_ACQUIRE)==0u);\n'
    '    if(needKeepAlive && !eldenGpuIsrKeepAlive(st,true)) {\n'
    '        __atomic_fetch_add(&eldenGpuIrqKeepaliveTimeouts,1ULL,__ATOMIC_RELAXED);\n'
    '        (void)eldenGpuIsrKeepAlive(st,false);\n'
    '        __atomic_sub_fetch(&eldenGpuIsrInFlight,1u,__ATOMIC_ACQ_REL);\n'
    '        return;\n'
    '    }',
    'EldenGpuRuntime.cpp G12 bounded restart + ISR keepalive hardening',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    if(ifpc)(void)eldenGpuIsrKeepAlive(st,false);\n}',
    '    if(needKeepAlive)(void)eldenGpuIsrKeepAlive(st,false);\n'
    '    __atomic_sub_fetch(&eldenGpuIsrInFlight,1u,__ATOMIC_ACQ_REL);\n}',
    'EldenGpuRuntime.cpp G12 ISR exit counter',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    if(pub_rc)return -1;\n    eldenGpuIrqAttach();',
    '    if(pub_rc)return -1;\n'
    '    if(&native_adreno_register_restart)native_adreno_register_restart(eldenGpuBoundedRestart,nullptr);\n'
    '    eldenGpuIrqAttach();',
    'EldenGpuRuntime.cpp G12 register bounded restart callback',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    'static int eldenGpuIdleVotesApplyTierLocked(State *st,uint32_t targetTier) {\n'
    '    if(!st || !ioAllowed() || st->startup.ddr_count!=3u || st->startup.bandwidth_count<2u)return -22;',
    'static int eldenGpuIdleVotesApplyTierLocked(State *st,uint32_t targetTier) {\n'
    '    if(!st || !ioAllowed() || st->startup.ddr_count!=3u || st->startup.bandwidth_count<2u)return -22;\n'
    '    if(__atomic_load_n(&oobGpuRefCount,__ATOMIC_ACQUIRE)!=0u || __atomic_load_n(&eldenGpuIsrInFlight,__ATOMIC_ACQUIRE)!=0u)return -16;',
    'EldenGpuRuntime.cpp G12 idle_votes OOB/ISR guard',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    if(leaseMs<50u || leaseMs>1000u)leaseMs=kEldenGpuRenderLeaseMsDefault;',
    '    if(leaseMs<50u || leaseMs>2000u)leaseMs=kEldenGpuRenderLeaseMsDefault;',
    'EldenGpuRuntime.cpp G13-02 leaseMs up to 2000ms',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    __atomic_store_n(&dcvsCurrentOpp,st?st->initial:1u,__ATOMIC_RELEASE);',
    '    __atomic_store_n(&dcvsCurrentOpp,st?st->initial:1u,__ATOMIC_RELEASE);\n'
    '    __atomic_store_n(&dcvsLastThermalCap,topOpp,__ATOMIC_RELEASE);\n'
    '    __atomic_store_n(&dcvsWindowStartUs,clockUs(),__ATOMIC_RELEASE);\n'
    '    __atomic_store_n(&dcvsWindowActiveUs,0ULL,__ATOMIC_RELEASE);',
    'EldenGpuRuntime.cpp G13-02 init dcvsLastThermalCap + window',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    'extern "C" uint32_t elden_gpu_dcvs_tune_enabled(void) {return __atomic_load_n(&dcvsTuneEnabled,__ATOMIC_ACQUIRE);}',
    'static int llcc_read(void *cookie,unsigned block,uint32_t offset,uint32_t *value) {\n'
    '    State *st=static_cast<State *>(cookie);\n'
    '    return (st && block<EldenLlccBlocks)?st->llcc[block].read(offset,value):-1;\n'
    '}\n'
    'static int llcc_write(void *cookie,unsigned block,uint32_t offset,uint32_t value) {\n'
    '    State *st=static_cast<State *>(cookie);\n'
    '    return (st && block<EldenLlccBlocks)?st->llcc[block].write(offset,value):-1;\n'
    '}\n'
    'static int llcc_delay(void *,unsigned us) {IODelay(us);return 0;}\n'
    'static bool eldenGpuApplyGbifScache(State *st) {\n'
    '    if(!st || st->llcc_gpu_scid!=EldenLlccSliceGpu)return false;\n'
    '    const int oob=acquireOobGpu();\n'
    '    if(oob<0)return false;\n'
    '    uint32_t r0=0u,r1=0u;\n'
    '    int rc=st->core[Sm8750GmuGpu].write(size_t(EldenA830GbifScacheCntl0Reg)*4u,EldenA830GbifScacheCntl0Scid9);\n'
    '    if(!rc)rc=st->core[Sm8750GmuGpu].write(size_t(EldenA830GbifScacheCntl1Reg)*4u,EldenA830GbifScacheCntl1Scid9);\n'
    '    if(!rc)rc=st->core[Sm8750GmuGpu].read(size_t(EldenA830GbifScacheCntl0Reg)*4u,&r0);\n'
    '    if(!rc)rc=st->core[Sm8750GmuGpu].read(size_t(EldenA830GbifScacheCntl1Reg)*4u,&r1);\n'
    '    if(oob>0)releaseOobGpu();\n'
    '    const bool ok=(rc==0 && r0==EldenA830GbifScacheCntl0Scid9 && r1==EldenA830GbifScacheCntl1Scid9);\n'
    '    if(!ok) {\n'
    '        IOLog("ELDEN_GPU_LLCC gbif_fail rc=%d r0=0x%x r1=0x%x\\n",rc,r0,r1);\n'
    '        st->llcc_gpu_scid=0u;\n'
    '    }\n'
    '    return ok;\n'
    '}\n'
    'static void eldenGpuLlccInit() {\n'
    '    uint32_t want=0u; /* G13-02 Pitfall #43: opt-in only (elden-gpu-llcc=1), 0-B default-OFF */\n'
    '    PE_parse_boot_argn("elden-gpu-llcc",&want,sizeof(want));\n'
    '    if(want!=1u)return;\n'
    '    State *st=__atomic_load_n(&context,__ATOMIC_ACQUIRE);\n'
    '    if(!st)return;\n'
    '    const uint32_t coh=__atomic_load_n(&native_adreno_io_coherent,__ATOMIC_ACQUIRE);\n'
    '    if(coh==0u) {\n'
    '        IOLog("ELDEN_GPU_LLCC skipped=1 reason=no_iocoher\\n");\n'
    '        return;\n'
    '    }\n'
    '    if(!st->llcc[EldenLlccChannel0].open(EldenLlccChannel0Phys,EldenLlccWindowBytes) ||\n'
    '       !st->llcc[EldenLlccBroadcastOr].open(EldenLlccBroadcastOrPhys,EldenLlccWindowBytes) ||\n'
    '       !st->llcc[EldenLlccBroadcastAnd].open(EldenLlccBroadcastAndPhys,EldenLlccWindowBytes)) {\n'
    '        IOLog("ELDEN_GPU_LLCC map_fail=1\\n");\n'
    '        return;\n'
    '    }\n'
    '    const EldenLlccIo lio={st,llcc_read,llcc_write,llcc_delay};\n'
    '    const EldenLlccStatus lrc=elden_llcc_enable_gpu(&lio,&st->llcc_state);\n'
    '    const uint32_t scid=elden_llcc_active_gpu_scid(&st->llcc_state);\n'
    '    st->llcc_gpu_scid=scid;\n'
    '    bool gbifOk=false;\n'
    '    if(scid==EldenLlccSliceGpu)gbifOk=eldenGpuApplyGbifScache(st);\n'
    '    IOLog("ELDEN_GPU_LLCC rc=%u ver=0x%x banks=%u active=0x%llx island_ok=%u scid=%u gbif=%u fail=%d@0x%x\\n",\n'
    '        unsigned(lrc),st->llcc_state.version,st->llcc_state.banks,\n'
    '        (unsigned long long)st->llcc_state.active,st->llcc_state.island_preserved,\n'
    '        st->llcc_gpu_scid,gbifOk?1u:0u,st->llcc_state.fail_status,st->llcc_state.fail_offset);\n'
    '}\n'
    'extern "C" void elden_gpu_note_display_wait(void) {\n'
    '    if(!__atomic_load_n(&dcvsTuneEnabled,__ATOMIC_RELAXED))return;\n'
    '    const uint64_t nowUs=clockUs();\n'
    '    const uint64_t prevUs=__atomic_exchange_n(&dcvsDisplayWaitUs,nowUs,__ATOMIC_ACQ_REL);\n'
    '    const uint32_t cur=__atomic_load_n(&dcvsCurrentOpp,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t actMin=__atomic_load_n(&dcvsActiveMin,__ATOMIC_ACQUIRE);\n'
    '    if(cur<actMin || cur<=2u || (prevUs && nowUs>prevUs && (nowUs-prevUs)>=16000ULL)) {\n'
    '        __atomic_fetch_add(&dcvsDisplayWaitWakes,1ULL,__ATOMIC_RELAXED);\n'
    '        (void)thread_wakeup_prim((event_t)&dcvsWaitEvent,FALSE,THREAD_AWAKENED);\n'
    '    }\n'
    '}\n'
    'extern "C" void sheng_gpu_note_display_wait(void) {elden_gpu_note_display_wait();}\n'
    'extern "C" bool elden_gpu_dcvs_wait_ms(uint32_t ms) {\n'
    '    if(!ms)ms=1u;\n'
    '    (void)assert_wait_timeout((event_t)&dcvsWaitEvent,THREAD_UNINT,ms,1000000u);\n'
    '    const wait_result_t wr=thread_block(THREAD_CONTINUE_NULL);\n'
    '    return wr==THREAD_AWAKENED;\n'
    '}\n'
    'extern "C" uint32_t elden_gpu_dcvs_tune_enabled(void) {return __atomic_load_n(&dcvsTuneEnabled,__ATOMIC_ACQUIRE);}',
    'EldenGpuRuntime.cpp G13-02 LLCC + display-wait wakeup + dcvs_wait_ms',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    if(!rc) {eldenGpuIdleVotesInit();eldenGpuDcvsTuneInit();}',
    '    if(!rc) {eldenGpuIdleVotesInit();eldenGpuDcvsTuneInit();eldenGpuLlccInit();}',
    'EldenGpuRuntime.cpp G13-02 call eldenGpuLlccInit()',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    __atomic_store_n(&dcvsLastSubmitUs,nowUs,__ATOMIC_RELEASE);\n'
    '    __atomic_fetch_add(&dcvsWindowSubmits,1u,__ATOMIC_RELAXED);',
    '    const uint64_t prevUs=__atomic_exchange_n(&dcvsLastSubmitUs,nowUs,__ATOMIC_ACQ_REL);\n'
    '    const uint64_t spanUs=(prevUs && nowUs>prevUs && (nowUs-prevUs)<16000ULL)?(nowUs-prevUs):8000ULL;\n'
    '    __atomic_fetch_add(&dcvsWindowActiveUs,spanUs,__ATOMIC_RELAXED);\n'
    '    __atomic_fetch_add(&dcvsWindowSubmits,1u,__ATOMIC_RELAXED);',
    'EldenGpuRuntime.cpp G12-DCVS active span accumulation',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    const uint32_t submits=__atomic_exchange_n(&dcvsWindowSubmits,0u,__ATOMIC_ACQ_REL);\n'
    '    const uint64_t nowUs=clockUs();\n'
    '    const uint64_t lastSub=__atomic_load_n(&dcvsLastSubmitUs,__ATOMIC_ACQUIRE);\n'
    '    const uint64_t quietUs=(nowUs>lastSub)?(nowUs-lastSub):0ULL;\n'
    '    const uint32_t topOpp=st->startup.gpu_count-1u;\n'
    '    const uint32_t actMin=__atomic_load_n(&dcvsActiveMin,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t dispTop=__atomic_load_n(&dcvsDisplayTop,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t topPct=__atomic_load_n(&dcvsTopBusyPct,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t cur=__atomic_load_n(&dcvsCurrentOpp,__ATOMIC_ACQUIRE);\n'
    '    /* H22 DCVS fix: heavy compute/3D CBs take 5-20ms each (<50 submits/500ms at 100% busy).\n'
    '     * Boost to topOpp (1100 MHz) + full bw whenever GPU has in-flight work or >=8 submits/500ms,\n'
    '     * and flush deferred OOB once truly idle >= 5ms so IFPC power-saving stays intact. */\n'
    '    const uint32_t busyPct=(submits>=60u)?100u:((submits*100u)/60u);\n'
    '    uint32_t want=cur?cur:st->initial;\n'
    '    uint32_t reason=0u;\n'
    '    if(outstanding || submits>=8u || (busyPct>topPct) || (dispTop && submits>0u)) {\n'
    '        want=topOpp;reason=1u;\n'
    '        __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '    } else if(submits>0u) {\n'
    '        /* H25 (UniXNU-caihong b8519d5 compliant cold-wake trigger, ZERO thermal bypass):\n'
    '         * when waking from idle (cur<=2) with an interactive UI burst (submits>=2), lift directly\n'
    '         * to OPP 6 (reason=5) so Frame-1 window-zoom/app-launch animations never stall at idle OPP 1. */\n'
    '        static int32_t sColdWakeEn=-1;\n'
    '        if(__atomic_load_n(&sColdWakeEn,__ATOMIC_RELAXED)<0) {\n'
    '            uint32_t v=1u;(void)PE_parse_boot_argn("elden-gpu-dcvs-coldwake",&v,sizeof(v));\n'
    '            __atomic_store_n(&sColdWakeEn,v?1:0,__ATOMIC_RELAXED);\n'
    '        }\n'
    '        /* H26: lift on Frame-1 (submits>=1) to OPP 8 (which also selects full DDR bandwidth)\n'
    '         * so the first unlock/home swipe hits 120Hz immediately; still drops to OPP 1 + IFPC at 400ms idle. */\n'
    '        const uint32_t coldWakeOpp=(topOpp>=8u)?8u:topOpp;\n'
    '        if(__atomic_load_n(&sColdWakeEn,__ATOMIC_RELAXED)!=0 && cur<=2u && submits>=1u && want<coldWakeOpp) {\n'
    '            want=coldWakeOpp;reason=5u;__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '        } else if(want<actMin) {want=actMin;reason=2u;__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);}\n'
    '        else if(want>actMin && busyPct<=(topPct>15u?(topPct-15u):50u)) {\n'
    '            const uint32_t streak=__atomic_add_fetch(&dcvsDownStreak,1u,__ATOMIC_ACQ_REL);\n'
    '            if(streak>=4u) {want=want-1u;reason=3u;__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);}\n'
    '        } else {__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);}\n'
    '    } else if(quietUs>=400000ULL) {\n'
    '        want=1u;reason=4u;\n'
    '        __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '    }\n'
    '    if(want<1u)want=1u;\n'
    '    if(want>topOpp)want=topOpp;\n'
    '    if(want==cur) {\n'
    '        if(!outstanding && submits==0u && quietUs>=kEldenGpuOobGraceUs && st->gmu.gpu_oob_held) {\n'
    '            IOLockLock(st->oob_lock);\n'
    '            flushOobGpuLocked(st,false);\n'
    '            IOLockUnlock(st->oob_lock);\n'
    '        }\n'
    '        return;\n'
    '    }\n'
    '    /* Strict lock hierarchy: idleVotesLock -> st->oob_lock (same as Pack #34 GMU P1). */\n'
    '    IOLockLock(idleVotesLock);\n'
    '    if(!__atomic_load_n(&idleVotesDown,__ATOMIC_ACQUIRE) && !__atomic_load_n(&dcvsTuneBlocked,__ATOMIC_ACQUIRE)) {\n'
    '        IOLockLock(st->oob_lock);\n'
    '        if(!outstanding && submits==0u) flushOobGpuLocked(st,false);\n'
    '        if(!st->gmu.poisoned && __atomic_load_n(&oobGpuRefCount,__ATOMIC_ACQUIRE)==0u) {\n'
    '            const unsigned wantBw=(want>=8u)?st->bandwidth:((want>=actMin && st->bandwidth>3u)?3u:(st->bandwidth>1u?1u:st->bandwidth));\n'
    '            const Sm8750GmuStatus gs=Sm8750GmuSetPerformance(&st->gmu,want,wantBw,&st->runtime);\n'
    '            if(gs==Sm8750GmuSuccess) {\n'
    '                __atomic_store_n(&dcvsCurrentOpp,want,__ATOMIC_RELEASE);\n'
    '                native_gpu_dcvs[1]=want;\n'
    '                const uint32_t nv=__atomic_add_fetch(&dcvsVotes,1u,__ATOMIC_RELAXED);\n'
    '                if(nv<=12u)IOLog("ELDEN_GPU_DCVS_TUNE vote=%u opp=%u->%u bw=%u reason=%u submits=%u\\n",nv,cur,want,wantBw,reason,submits);\n'
    '            } else {\n'
    '                __atomic_store_n(&dcvsTuneBlocked,1u,__ATOMIC_RELEASE);\n'
    '                IOLog("ELDEN_GPU_DCVS_TUNE hfi_err=%u blocked=1\\n",unsigned(gs));\n'
    '            }\n'
    '        }\n'
    '        IOLockUnlock(st->oob_lock);\n'
    '    }',
    '    const uint64_t nowUs=clockUs();\n'
    '    const uint64_t peekWinStart=__atomic_load_n(&dcvsWindowStartUs,__ATOMIC_ACQUIRE);\n'
    '    const bool earlyWake=(peekWinStart && nowUs>peekWinStart && (nowUs-peekWinStart)<100000ULL);\n'
    '    const uint64_t dispWaitUs=__atomic_load_n(&dcvsDisplayWaitUs,__ATOMIC_ACQUIRE);\n'
    '    const bool recentDispWait=(dispWaitUs && nowUs>=dispWaitUs && (nowUs-dispWaitUs)<ELDEN_GPU_DCVS_DISPLAY_WAIT_HOLD_US);\n'
    '    const uint32_t topOpp=st->startup.gpu_count-1u;\n'
    '    const uint32_t actMin=__atomic_load_n(&dcvsActiveMin,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t dispTop=__atomic_load_n(&dcvsDisplayTop,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t topPct=__atomic_load_n(&dcvsTopBusyPct,__ATOMIC_ACQUIRE);\n'
    '    const uint32_t cur=__atomic_load_n(&dcvsCurrentOpp,__ATOMIC_ACQUIRE);\n'
    '    uint64_t coldUntil=__atomic_load_n(&dcvsColdFloorUntilUs,__ATOMIC_ACQUIRE);\n'
    '    if(!coldUntil) {\n'
    '        uint32_t cms=kEldenGpuDcvsColdFloorMsDefault;\n'
    '        (void)PE_parse_boot_argn("elden-gpu-cold-floor-ms",&cms,sizeof(cms));\n'
    '        if(cms>180000u)cms=180000u;\n'
    '        __atomic_store_n(&dcvsColdFloorMs,cms,__ATOMIC_RELEASE);\n'
    '        coldUntil=cms?(nowUs+uint64_t(cms)*1000ULL):1ULL;\n'
    '        __atomic_store_n(&dcvsColdFloorUntilUs,coldUntil,__ATOMIC_RELEASE);\n'
    '        elden_gpu_r3b_init(&dcvsR3bState,static_cast<uint8_t>(topOpp));\n'
    '    }\n'
    '    const bool inColdFloor=(coldUntil>1ULL && nowUs<coldUntil);\n'
    '    const uint32_t effMin=(inColdFloor && kEldenGpuDcvsColdFloorOpp>actMin)?kEldenGpuDcvsColdFloorOpp:actMin;\n'
    '    uint32_t submits=0u,busyPct=0u,thermalCap=topOpp;\n'
    '    uint64_t quietUs=0ULL;\n'
    '    uint32_t want=cur?cur:st->initial;\n'
    '    uint32_t reason=0u;\n'
    '    if(earlyWake) {\n'
    '        if(!recentDispWait && !outstanding)return;\n'
    '        const uint32_t lastCap=__atomic_load_n(&dcvsLastThermalCap,__ATOMIC_ACQUIRE);\n'
    '        thermalCap=(lastCap>=1u && lastCap<=topOpp)?lastCap:topOpp;\n'
    '        const uint32_t wakeTarget=(topOpp>=ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP)?ELDEN_GPU_DCVS_DISPLAY_WAKE_OPP:effMin;\n'
    '        if(wakeTarget<=cur)return;\n'
    '        want=wakeTarget;reason=6u;\n'
    '        __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '    } else {\n'
    '        submits=__atomic_exchange_n(&dcvsWindowSubmits,0u,__ATOMIC_ACQ_REL);\n'
    '        const uint64_t activeUs=__atomic_exchange_n(&dcvsWindowActiveUs,0ULL,__ATOMIC_ACQ_REL);\n'
    '        const uint64_t winStart=__atomic_exchange_n(&dcvsWindowStartUs,nowUs,__ATOMIC_ACQ_REL);\n'
    '        const uint64_t winUs=(winStart && nowUs>winStart)?(nowUs-winStart):500000ULL;\n'
    '        const uint64_t lastSub=__atomic_load_n(&dcvsLastSubmitUs,__ATOMIC_ACQUIRE);\n'
    '        quietUs=(nowUs>lastSub)?(nowUs-lastSub):0ULL;\n'
    '        /* G12-DCVS: Real active-time duty cycle + thermal cap + R3b soft-rearm guard. */\n'
    '        busyPct=elden_gpu_dcvs_estimate_busy_pct(activeUs,winUs,submits,outstanding);\n'
    '        int32_t gpuMc=ELDEN_GPU_THERMAL_NONE;\n'
    '        if(elden_gpu_tsens_mc(&gpuMc,nowUs)!=0)gpuMc=ELDEN_GPU_THERMAL_NONE;\n'
    '        thermalCap=elden_gpu_thermal_cap_level(&dcvsThermalState,gpuMc,0u,topOpp,1);\n'
    '        if(gpuMc!=ELDEN_GPU_THERMAL_NONE) {\n'
    '            const uint32_t r3bCap=elden_gpu_r3b_thermal_tick(&dcvsR3bState,nowUs*1000ULL,gpuMc/100,1,(outstanding||submits>0u)?1:0,0,0,0,0);\n'
    '            if(r3bCap>=1u && r3bCap<thermalCap)thermalCap=r3bCap;\n'
    '        }\n'
    '        __atomic_store_n(&dcvsLastThermalCap,thermalCap,__ATOMIC_RELEASE);\n'
    '        if((busyPct>topPct) || (dispTop && submits>0u)) {\n'
    '            want=topOpp;reason=1u;\n'
    '            __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '        } else if(outstanding || submits>0u || (inColdFloor && quietUs<1500000ULL)) {\n'
    '            const uint32_t coldWakeOpp=(topOpp>=8u)?8u:topOpp;\n'
    '            if(cur<=2u && submits>=1u && want<coldWakeOpp) {\n'
    '                want=coldWakeOpp;reason=5u;__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '            } else if(want<effMin) {want=effMin;reason=2u;__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);}\n'
    '            else if(want>effMin && busyPct<=(topPct>15u?(topPct-15u):50u)) {\n'
    '                const uint32_t streak=__atomic_add_fetch(&dcvsDownStreak,1u,__ATOMIC_ACQ_REL);\n'
    '                if(streak>=4u) {want=want-1u;reason=3u;__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);}\n'
    '            } else {__atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);}\n'
    '        } else {\n'
    '            const uint32_t idleWant=elden_gpu_dcvs_idle_target(cur,effMin,quietUs,inColdFloor?1:0,recentDispWait?1:0);\n'
    '            if(idleWant!=cur) {\n'
    '                want=idleWant;reason=recentDispWait?6u:4u;\n'
    '                __atomic_store_n(&dcvsDownStreak,0u,__ATOMIC_RELEASE);\n'
    '            }\n'
    '        }\n'
    '    }\n'
    '    if(want<1u)want=1u;\n'
    '    if(want>topOpp)want=topOpp;\n'
    '    if(thermalCap>=1u && want>thermalCap) {want=thermalCap;reason=3u;}\n'
    '    if(earlyWake && want<=cur)return;\n'
    '    if(want==cur) {\n'
    '        if(!outstanding && submits==0u && quietUs>=kEldenGpuOobGraceUs && st->gmu.gpu_oob_held) {\n'
    '            IOLockLock(st->oob_lock);\n'
    '            flushOobGpuLocked(st,false);\n'
    '            IOLockUnlock(st->oob_lock);\n'
    '        }\n'
    '        return;\n'
    '    }\n'
    '    /* Strict lock hierarchy: idleVotesLock -> st->oob_lock (same as Pack #34 GMU P1). */\n'
    '    IOLockLock(idleVotesLock);\n'
    '    if(!__atomic_load_n(&idleVotesDown,__ATOMIC_ACQUIRE) && !__atomic_load_n(&dcvsTuneBlocked,__ATOMIC_ACQUIRE)) {\n'
    '        IOLockLock(st->oob_lock);\n'
    '        if(!outstanding && submits==0u) flushOobGpuLocked(st,false);\n'
    '        /* G12/G13-DCVS: Allow GMU HFI perf vote during active 3D rendering (do NOT gate on oobGpuRefCount==0)! */\n'
    '        if(!st->gmu.poisoned) {\n'
    '            const unsigned wantBw=elden_gpu_dcvs_select_bw(want,effMin,topOpp,st->bandwidth,st->startup.bandwidth_count,1);\n'
    '            const Sm8750GmuStatus gs=Sm8750GmuSetPerformance(&st->gmu,want,wantBw,&st->runtime);\n'
    '            if(gs==Sm8750GmuSuccess) {\n'
    '                __atomic_store_n(&dcvsCurrentOpp,want,__ATOMIC_RELEASE);\n'
    '                native_gpu_dcvs[1]=want;\n'
    '                const uint32_t nv=__atomic_add_fetch(&dcvsVotes,1u,__ATOMIC_RELAXED);\n'
    '                if(nv<=12u)IOLog("ELDEN_GPU_DCVS_TUNE vote=%u opp=%u->%u bw=%u reason=%u busy=%u submits=%u cap=%u\\n",nv,cur,want,wantBw,reason,busyPct,submits,thermalCap);\n'
    '            } else {\n'
    '                __atomic_store_n(&dcvsTuneBlocked,1u,__ATOMIC_RELEASE);\n'
    '                IOLog("ELDEN_GPU_DCVS_TUNE hfi_err=%u blocked=1\\n",unsigned(gs));\n'
    '            }\n'
    '        }\n'
    '        IOLockUnlock(st->oob_lock);\n'
    '    }',
    'EldenGpuRuntime.cpp G12/G13-02 full DCVS tick + display-wait wakeup + stepped idle ramp',
)
gpu_rt_src = rep_once(
    gpu_rt_src,
    '    service->setProperty("MetalPluginName",metalPluginName);\n',
    '    service->setProperty("MetalPluginName",metalPluginName);\n'
    '    /* Wave 14.1B: publish device_type="sgx" so Unreal Engine recognizes Metal GPU. */\n'
    '    if(OSData *dt=OSData::withBytes("sgx",4)){service->setProperty("device_type",dt);dt->release();}\n',
    'EldenGpuRuntime.cpp Wave 14.1B device_type=sgx',
)
gpu_rt_cpp = WORK / 'EldenGpuRuntime.cpp'
gpu_rt_cpp.write_text(gpu_rt_src, encoding='utf-8')
gpu_rt_obj = WORK / 'EldenGpuRuntime.o'
compile_gpu_cpp(gpu_rt_cpp, gpu_rt_obj, 'gpu-runtime-compile-h33')

gpu_ar_dir = WORK / 'gpu_ar'
gpu_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(H26_WORK / 'gpu_ar/libEldenGpu.a')], 'gpu-extract-h32', WORK, cwd=gpu_ar_dir)
assert mod_init_size(sub_obj) == mod_init_size(gpu_ar_dir / 'NativeAdrenoSubmit.o')
assert mod_init_size(pub_obj) == mod_init_size(gpu_ar_dir / 'NativeAdrenoPublish.o')
assert mod_init_size(smmu_obj) == mod_init_size(gpu_ar_dir / 'ArmSmmu4KLive.o')
assert mod_init_size(gpu_rt_obj) == mod_init_size(gpu_ar_dir / 'EldenGpuRuntime.o')
assert b'elden-gpu-cold-floor-ms' in gpu_rt_obj.read_bytes()
assert b'device_type\x00' in gpu_rt_obj.read_bytes() and b'sgx\x00' in gpu_rt_obj.read_bytes(), 'H36b FATAL: device_type=sgx missing in EldenGpuRuntime.o'
for obj_new, obj_name in [
    (sub_obj, 'NativeAdrenoSubmit.o'),
    (pub_obj, 'NativeAdrenoPublish.o'),
    (hwinit_obj, 'NativeAdrenoA830HwInit.o'),
    (mem_obj, 'NativeAdrenoMemory.o'),
    (vm_obj, 'NativeAdrenoVm.o'),
    (gctx_obj, 'NativeAdrenoGpuContext.o'),
    (ring_obj, 'NativeAdrenoRing.o'),
    (smmu_obj, 'ArmSmmu4KLive.o'),
    (gpu_rt_obj, 'EldenGpuRuntime.o'),
]:
    assert mod_init_size(obj_new) == mod_init_size(gpu_ar_dir / obj_name), f'mod_init mismatch on {obj_name}'
    shutil.copy2(obj_new, gpu_ar_dir / obj_name)
gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_gpu_ar = gpu_ar_dir / 'libEldenGpu.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_gpu_ar), *gpu_members], 'gpu-ar-h32', WORK, cwd=gpu_ar_dir)
print('[PASS] 4/7 libEldenGpu.a rebuilt (PR #43 IFPC CP_SET_MARKER 0x101 prologue + G11-SMOOTH-COLD 45s cold-floor + active_min=5 + G8-00c ArmSmmu4K PR#6 + PR#39, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 5. libEldenVideo.a (G8-00b: rebuild Sm8750Scm.o + PianoVideo.late.o with
#    PianoVideoScm* namespace prefix — ZERO collision with Sm8750GpuZap.o!)
# ---------------------------------------------------------------------------
vid_ar_dir = WORK / 'vid_ar'
vid_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(H17_XMAS / 'vid_ar/libEldenVideo.a')], 'vid-extract-h30', WORK, cwd=vid_ar_dir)
vid_src_dir = MAIN_REPO / 'drivers/EldenVideo'
stage_inc = WORK / 'vid_stage_inc'
stage_common = WORK / 'vid_stage_common'
cshim_dir = WORK / 'vid_cshim'
stage_inc.mkdir()
stage_common.mkdir()
cshim_dir.mkdir()
for hdr in ('PianoFirmware.h', 'PianoExtraRamKernel.h', 'PianoExtraRamSysctl.h'):
    local = vid_src_dir / 'include' / hdr
    src = local if local.is_file() else (RESEARCH_PIANO / 'package/include' / hdr)
    shutil.copy2(src, stage_inc / hdr)
for fname in ('PianoFirmwareCore.h',):
    local = vid_src_dir / 'common' / fname
    src = local if local.is_file() else (RESEARCH_PIANO / 'package/common' / fname)
    shutil.copy2(src, stage_common / fname)
(cshim_dir / 'string.h').write_text(
    '#pragma once\n#include <stddef.h>\n'
    'void *memset(void *, int, size_t);\n'
    'void *memcpy(void *, const void *, size_t);\n'
    'int memcmp(const void *, const void *, size_t);\n',
    encoding='utf-8',
)
resource_dir = subprocess.check_output([str(CLANG), '-print-resource-dir'], text=True).strip()
scm_obj = vid_ar_dir / 'Sm8750Scm.o'
run([
    str(CLANG), '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
    '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
    '-mgeneral-regs-only', '-nostdinc',
    '-isystem', str(pathlib.Path(resource_dir) / 'include'),
    '-isystem', str(cshim_dir),
    '-I', str(vid_src_dir),
    '-I', str(vid_src_dir / 'include'),
    '-I', str(stage_inc),
    '-Wall', '-Wextra',
    '-c', str(vid_src_dir / 'Sm8750Scm.c'), '-o', str(scm_obj),
], 'vid-scm-compile-h30', WORK, env=env)
assert_zero_fp_simd_obj(scm_obj, 'Sm8750Scm.o')
assert mod_init_size(scm_obj) == 0

# Recompile PianoVideo.cpp -> PianoVideo.late.o using NativeHidInput cc1 template
pv_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in pv_cmd:
    pvi = pv_cmd.index('-ivfsoverlay') + 1
    pvov = json.loads(pathlib.Path(pv_cmd[pvi]).read_text('utf-8'))
    pvov['fallthrough'] = True
    pvov_p = WORK / 'PianoVideo.overlay.json'
    pvov_p.write_text(json.dumps(pvov), encoding='utf-8')
    pv_cmd[pvi] = str(pvov_p)
for i in range(len(pv_cmd) - 1, -1, -1):
    if pv_cmd[i].endswith('/NativeHidInput.cpp'):
        pv_cmd[i] = str(vid_src_dir / 'PianoVideo.cpp')
        break
raw_pv = WORK / 'PianoVideo.raw.o'
late_pv = vid_ar_dir / 'PianoVideo.late.o'
pv_cmd[pv_cmd.index('-o') + 1] = str(raw_pv)
ins_pv = pv_cmd.index('-cc1') + 1
pv_cmd = pv_cmd[:ins_pv] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(vid_src_dir),
    '-I', str(vid_src_dir / 'include'),
    '-I', str(vid_src_dir / 'common'),
    '-I', str(vid_src_dir / 'vt'),
    '-I', str(stage_inc),
    '-I', str(stage_common),
    '-I', '/root/xnu-tree/iokit',
    '-I', '/root/xnu-tree/bsd',
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + pv_cmd[ins_pv:]
run(pv_cmd, 'vid-pianovideo-compile-h30', WORK, cwd=disp_cwd, env=env)
run([
    str(LLVM_OBJCOPY),
    '--remove-section=__DATA,__mod_init_func',
    '--globalize-symbol=__GLOBAL__sub_I_PianoVideo.cpp',
    str(raw_pv), str(late_pv),
], 'vid-pianovideo-late-h30', WORK)
assert mod_init_size(late_pv) == 0
assert_zero_fp_simd_obj(late_pv, 'PianoVideo.late.o')

# G8-00b Ironclad Symbol Check: ZERO _Sm8750ScmCall in PianoVideo.late.o & Sm8750Scm.o!
pv_nm = subprocess.check_output([str(LLVM_NM), str(late_pv)], text=True)
scm_nm = subprocess.check_output([str(LLVM_NM), str(scm_obj)], text=True)
assert '_Sm8750ScmCall' not in pv_nm and '_PianoVideoScmCall' in pv_nm, 'G8-00b FATAL: PianoVideo.late.o symbol check failed!'
assert '_Sm8750ScmCall' not in scm_nm and '_PianoVideoScmCall' in scm_nm, 'G8-00b FATAL: Sm8750Scm.o symbol check failed!'
for sym in ('_elden_smmu_video_route_write_lock', '_elden_smmu_video_route_write_unlock', '_elden_smmu_video_route_set_bank', '_elden_smmu_video_route_set_slot'):
    assert sym in pv_nm, f'G9-01 FATAL: PianoVideo.late.o missing {sym}'

# G11-VPU-YT: Recompile PianoVideoVTHost.o with verified 21H461 IOSurface offsets (kRootLockOff=0x138)
vth_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in vth_cmd:
    vti = vth_cmd.index('-ivfsoverlay') + 1
    vtov = json.loads(pathlib.Path(vth_cmd[vti]).read_text('utf-8'))
    vtov['fallthrough'] = True
    vtov_p = WORK / 'PianoVideoVTHost.overlay.json'
    vtov_p.write_text(json.dumps(vtov), encoding='utf-8')
    vth_cmd[vti] = str(vtov_p)
for i in range(len(vth_cmd) - 1, -1, -1):
    if vth_cmd[i].endswith('/NativeHidInput.cpp'):
        vth_cmd[i] = str(vid_src_dir / 'vt/PianoVideoVTHost.cpp')
        break
raw_vth = WORK / 'PianoVideoVTHost.raw.o'
new_vth = vid_ar_dir / 'PianoVideoVTHost.o'
vth_cmd[vth_cmd.index('-o') + 1] = str(raw_vth)
ins_vth = vth_cmd.index('-cc1') + 1
vth_cmd = vth_cmd[:ins_vth] + [
    *MACRO_PREFIX_FLAGS,
    '-DPIANO_VIDEO_VT_IPADOS17_21H461_OFFSETS=1',
    '-I', str(vid_src_dir),
    '-I', str(vid_src_dir / 'include'),
    '-I', str(vid_src_dir / 'common'),
    '-I', str(vid_src_dir / 'vt'),
    '-I', str(stage_inc),
    '-I', str(stage_common),
    '-I', '/root/xnu-tree/iokit',
    '-I', '/root/xnu-tree/bsd',
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + vth_cmd[ins_vth:]
run(vth_cmd, 'vid-vthost-compile-h32', WORK, cwd=disp_cwd, env=env)
if mod_init_size(raw_vth):
    run([str(LLVM_OBJCOPY), '--remove-section=__DATA,__mod_init_func', str(raw_vth), str(new_vth)], 'vid-vthost-strip-h32', WORK)
else:
    shutil.copy2(raw_vth, new_vth)
assert mod_init_size(new_vth) == 0
assert_zero_fp_simd_obj(new_vth, 'PianoVideoVTHost.o')
assert b'kernel surface id %u format %08x' in new_vth.read_bytes(), 'G11-VPU-YT FATAL: 21H461 kernelSurfaceFor not enabled in PianoVideoVTHost.o'

vid_members = sorted(p.name for p in vid_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_vid_ar = vid_ar_dir / 'libEldenVideo.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_vid_ar), *vid_members], 'vid-ar-h32', WORK, cwd=vid_ar_dir)
print('[PASS] 5/7 libEldenVideo.a rebuilt (G11-VPU-YT 21H461 kRootLockOff=0x138 + G8-00b PianoVideoScm* + G9-01 VideoRouteWriteGuard, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 5b. libEldenPcie.a:
#     - G9-01: Rebuild smmu_BootRoute.o from MAIN_REPO/drivers/EldenSmmu/BootRoute.c
#       (bounded Iris VPU 3.5 dynamic bank [64..82] & slots [100..127] + atomic rwlock)
#     - G8-09: Rebuild Station.o from H28_WORK/wifi_station with link-drop TX/EAPOL
#       reset + generation-scoped m1_gen/m3_seen_flag reset (fixes Control Center OFF->ON!)
# ---------------------------------------------------------------------------
pcie_ar_dir = WORK / 'pcie_ar'
pcie_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(H28_WORK / 'pcie_ar/libEldenPcie.a')], 'pcie-extract-h30b', WORK, cwd=pcie_ar_dir)

# 5b-1. smmu_BootRoute.o (pure scalar C11 freestanding, 0 FP/SIMD, mod_init=0)
br_obj = WORK / 'smmu_BootRoute.o'
run([
    str(CLANG), '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
    '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
    '-mgeneral-regs-only', '-nostdinc',
    '-isystem', str(pathlib.Path(resource_dir) / 'include'),
    '-isystem', str(cshim_dir),
    '-I', str(MAIN_REPO / 'drivers/EldenSmmu'),
    '-Wall', '-Wextra',
    '-c', str(MAIN_REPO / 'drivers/EldenSmmu/BootRoute.c'), '-o', str(br_obj),
], 'smmu-bootroute-compile-h30b', WORK, env=env)
assert mod_init_size(br_obj) == 0
assert_zero_fp_simd_obj(br_obj, 'smmu_BootRoute.o')
br_nm = subprocess.check_output([str(LLVM_NM), '-g', str(br_obj)], text=True)
for sym in (
    '_elden_smmu_boot_route_expected',
    '_elden_smmu_route_read_lock',
    '_elden_smmu_route_read_unlock',
    '_elden_smmu_video_route_write_lock',
    '_elden_smmu_video_route_write_unlock',
    '_elden_smmu_video_route_set_bank',
    '_elden_smmu_video_route_set_slot',
    '_elden_smmu_usb_route_write_lock',
    '_elden_smmu_usb_route_write_unlock',
    '_elden_smmu_usb_route_set_bank',
    '_elden_smmu_usb_route_set_slot',
):
    assert sym in br_nm, f'G9-01/G11-USB-COEX FATAL: smmu_BootRoute.o missing {sym}'
shutil.copy2(br_obj, pcie_ar_dir / 'smmu_BootRoute.o')

# 5b-1b. R1-WIFI-01: Rebuild Endpoint.o (64-bit seen bitmap, cap < 0x100 guard, 0 FP/SIMD, mod_init=0)
ep_obj = WORK / 'Endpoint.o'
run([
    str(CLANG), '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
    '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
    '-mgeneral-regs-only', '-nostdinc',
    '-isystem', str(pathlib.Path(resource_dir) / 'include'),
    '-isystem', str(cshim_dir),
    '-I', str(MAIN_REPO / 'drivers/EldenPcie'),
    '-Wall', '-Wextra',
    '-c', str(MAIN_REPO / 'drivers/EldenPcie/Endpoint.c'), '-o', str(ep_obj),
], 'pcie-endpoint-compile-h33c', WORK, env=env)
assert mod_init_size(ep_obj) == 0
assert_zero_fp_simd_obj(ep_obj, 'Endpoint.o')
assert '_elden_pcie_endpoint_identify' in subprocess.check_output([str(LLVM_NM), '-g', str(ep_obj)], text=True)
shutil.copy2(ep_obj, pcie_ar_dir / 'Endpoint.o')

# 5b-2. Station.o (G11-WIFI-DHCP zero-race ADDBA REO ping-pong + 8s post-assoc DHCP CAM hold
#       + screen-ON CAM + instant OFF->ON rejoin + G8-09/G10-07 EAPOL_M1_HOLD/REPLAY)
sta_build_dir = WORK / 'wifi_station'
shutil.copytree(H28_WORK / 'wifi_station', sta_build_dir)
# Sync updated WifiSta.h (StaEnv::reoqBa + baReoqBank ping-pong + R1-WIFI-02 baActiveSsn)
shutil.copy2(
    MAIN_REPO / 'drivers/EldenWifi/portable/station/upstream/WifiSta.h',
    sta_build_dir / 'portable/station/upstream/WifiSta.h',
)
# G14-E11 + R1-WIFI-03: Patch H28 staged WifiDp.h in-place (preserving H28 dpFlushTx/kDpSw2WbmR2 + R1-WIFI-03 REO link delivery)
dp_h_p = sta_build_dir / 'portable/station/upstream/WifiDp.h'
dp_h_src = dp_h_p.read_text('utf-8')
assert 'deliverBuffer(dp, va, (info5 & kRxDescFirstMsdu)' in dp_h_src, 'R1-WIFI-03 missing in H28 WifiDp.h!'
dp_h_src = rep_once(
    dp_h_src,
    'struct DpTxBuf {\n'
    '  uint8_t *va = nullptr;\n'
    '  uint64_t bus = 0;\n'
    '  uint32_t length = 0;\n'
    '  bool busy = false;\n'
    '};',
    'struct DpTxBuf {\n'
    '  uint8_t *va = nullptr;\n'
    '  uint64_t bus = 0;\n'
    '  uint32_t length = 0;\n'
    '  uint32_t epoch = 0;\n'
    '  uint64_t sentMs = 0;\n'
    '  bool busy = false;\n'
    '};',
    'WifiDp.h G14-E11 DpTxBuf epoch/sentMs',
)
dp_h_src = rep_once(
    dp_h_src,
    '  uint32_t lastTxReason = 0, lastTxSource = 0;',
    '  uint32_t lastTxReason = 0, lastTxSource = 0, txReclaimed = 0;',
    'WifiDp.h G14-E11 txReclaimed stat',
)
dp_h_src = rep_once(
    dp_h_src,
    '  uint32_t txNextHint = 0;',
    '  uint32_t txNextHint = 0;\n  uint32_t txEpoch = 1;',
    'WifiDp.h G14-E11 txEpoch',
)
dp_h_src = rep_once(
    dp_h_src,
    'inline void dpTxStop(Dp &dp) { dp.txReady = false; dp.ptkReady = false; }',
    'inline void dpTxStop(Dp &dp)\n'
    '{\n'
    '  dp.txReady = false;\n'
    '  dp.ptkReady = false;\n'
    '  ++dp.txEpoch;\n'
    '  if (!dp.txEpoch) dp.txEpoch = 1;\n'
    '  for (uint32_t i = 0; i < kDpTxBuffers; ++i) {\n'
    '    dp.tx[i].busy = false;\n'
    '    dp.tx[i].sentMs = 0;\n'
    '  }\n'
    '}\n'
    'inline uint32_t dpReclaimStaleTx(Dp &dp, uint64_t nowMs, uint64_t maxAgeMs = 5000ULL)\n'
    '{\n'
    '  uint32_t reclaimed = 0;\n'
    '  for (uint32_t i = 0; i < kDpTxBuffers; ++i) {\n'
    '    DpTxBuf &b = dp.tx[i];\n'
    '    if (!b.busy) continue;\n'
    '    if (b.epoch != dp.txEpoch || (b.sentMs && nowMs > b.sentMs && (nowMs - b.sentMs) >= maxAgeMs)) {\n'
    '      b.busy = false;\n'
    '      b.sentMs = 0;\n'
    '      ++dp.st.txReclaimed;\n'
    '      ++reclaimed;\n'
    '    }\n'
    '  }\n'
    '  return reclaimed;\n'
    '}',
    'WifiDp.h G14-E11 dpTxStop epoch bump + dpReclaimStaleTx',
)
dp_h_src = rep_once(
    dp_h_src,
    'inline bool dpSend(Dp &dp, const ChipIo &io, const uint8_t *frame, uint32_t length, bool critical = false, bool ringDoorbell = true)',
    'inline bool dpSend(Dp &dp, const ChipIo &io, const uint8_t *frame, uint32_t length, bool critical = false, bool ringDoorbell = true, uint64_t nowMs = 0)',
    'WifiDp.h G14-E11 dpSend nowMs parameter',
)
dp_h_src = rep_once(
    dp_h_src,
    '  b.length = length;\n'
    '  b.busy = true;',
    '  b.length = length;\n'
    '  b.epoch = dp.txEpoch;\n'
    '  b.sentMs = nowMs;\n'
    '  b.busy = true;',
    'WifiDp.h G14-E11 stamp epoch & sentMs',
)
dp_h_src = rep_once(
    dp_h_src,
    'if (cookie >= 1u && cookie <= kDpTxBuffers && dp.tx[cookie - 1u].busy && (addrOf(e) == dp.tx[cookie - 1u].bus || addrOf(e) == dp.tx[cookie - 1u].bus + 1536u)) dp.tx[cookie - 1u].busy = false;',
    'if (cookie >= 1u && cookie <= kDpTxBuffers && dp.tx[cookie - 1u].busy && dp.tx[cookie - 1u].epoch == dp.txEpoch && (addrOf(e) == dp.tx[cookie - 1u].bus || addrOf(e) == dp.tx[cookie - 1u].bus + 1536u)) { dp.tx[cookie - 1u].busy = false; dp.tx[cookie - 1u].sentMs = 0; }',
    'WifiDp.h G14-E11 completion epoch check',
)
dp_h_p.write_text(dp_h_src, encoding='utf-8')
sta_cpp = sta_build_dir / 'portable/station/Station.cpp'
sta_src = sta_cpp.read_text('utf-8')
# G11-WIFI-DHCP: Allocate distinct alternate REO descriptor slab (reoqBa) per join
sta_src = rep_once(
    sta_src,
    '        environment.reoq=reoq_pool[reoq_slot++%8u];\n'
    '        for(uint32_t ri=0;ri<environment.reoq.bytes;++ri)environment.reoq.va[ri]=0;',
    '        const uint32_t slotA=reoq_slot++%8u;\n'
    '        const uint32_t slotB=reoq_slot++%8u;\n'
    '        environment.reoq=reoq_pool[slotA];\n'
    '        environment.reoqBa=reoq_pool[slotB];\n'
    '        for(uint32_t ri=0;ri<environment.reoq.bytes;++ri)environment.reoq.va[ri]=0;\n'
    '        for(uint32_t ri=0;ri<environment.reoqBa.bytes;++ri)environment.reoqBa.va[ri]=0;',
    'Station.cpp G11-WIFI-DHCP dual REO slab (reoq + reoqBa)',
)
# G11-WIFI-DHCP: Hold CAM active during initial 8s post-assoc DHCP window & while screen is ON
sta_src = rep_once(
    sta_src,
    '    if(mode==1u){\n'
    '        if(scr&&(upper||(now>=scr_since&&now-scr_since>=kPsScreenOffDelayMs)))want=1u;\n'
    '    }else if(mode>=2u){\n'
    '        if(upper||(scr&&now>=scr_since&&now-scr_since>=kPsScreenOffDelayMs))want=1u;\n'
    '    }',
    '    const bool dhcp_hold=(sta.associatedAt&&now>=sta.associatedAt&&(now-sta.associatedAt)<8000ull);\n'
    '    if(!dhcp_hold){\n'
    '        if(mode==1u){\n'
    '            if(scr&&(upper||(now>=scr_since&&now-scr_since>=kPsScreenOffDelayMs)))want=1u;\n'
    '        }else if(mode>=2u){\n'
    '            if(scr&&now>=scr_since&&now-scr_since>=kPsScreenOffDelayMs)want=1u;\n'
    '        }\n'
    '    }',
    'Station.cpp G11-WIFI-DHCP 8s DHCP CAM hold + screen-ON CAM',
)
sta_src = rep_once(
    sta_src,
    'static uint64_t rx_now,tx_ready_ms,m1_last_ms;\nstatic uint32_t m1_tx_seen;',
    'static uint64_t rx_now,tx_ready_ms,m1_last_ms;\n'
    'static uint32_t m1_tx_seen;\n'
    'static uint8_t m1_hold_frame[512];\n'
    'static uint32_t m1_hold_bytes,m1_hold_gen;',
    'Station.cpp G10-07 m1_hold_frame globals',
)
sta_src = rep_once(
    sta_src,
    '    if(!current&&live){\n'
    '        live=false;dpTxStop(dp);link_sent=false;',
    '    if(!current&&live){\n'
    '        live=false;dpTxStop(dp);for(uint32_t ti=0;ti<kDpTxBuffers;++ti)dp.tx[ti].busy=false;\n'
    '        tx_target_pdev=0;tx_ready_ms=0;m1_last_ms=0;m1_tx_seen=0;m3_seen_flag=false;m1_hold_bytes=0;link_sent=false;',
    'Station.cpp G8-09/G10-07 link-drop TX/EAPOL state reset',
)
sta_src = rep_once(
    sta_src,
    '        if(!sta.vdevUp){m1_last_ms=0;m1_tx_seen=0;m3_seen_flag=false;}',
    '        static uint32_t m1_gen=0;\n'
    '        if(!sta.vdevUp||m1_gen!=generation){m1_gen=generation;m1_last_ms=0;m1_tx_seen=0;m3_seen_flag=false;if(!live)m1_hold_bytes=0;}',
    'Station.cpp G8-09/G10-07 generation-scoped EAPOL M1/M3 reset',
)
sta_src = rep_once(
    sta_src,
    '            const bool skip=!session||!dp.txReady||!sta.vdevUp||m3_seen_flag||tx_inflight||(m1_last_ms&&rx_now-m1_last_ms<m1_guard);\n'
    '            if(skip){const uint32_t sv[]={(uint32_t)(session!=0),(uint32_t)dp.txReady,(uint32_t)sta.vdevUp,(uint32_t)(m1_last_ms?rx_now-m1_last_ms:0)};diag_line("EAPOL_M1_SKIP sess/ready/up/dt",sv,4);return;}',
    '            if(session&&(!dp.txReady||!sta.vdevUp)&&!m3_seen_flag&&!m1_last_ms&&bytes<=sizeof(m1_hold_frame)){\n'
    '                for(uint32_t hi=0;hi<bytes;++hi)m1_hold_frame[hi]=frame[hi];m1_hold_bytes=bytes;m1_hold_gen=generation;\n'
    '                const uint32_t hv[]={bytes,(uint32_t)dp.txReady,(uint32_t)sta.vdevUp,generation};diag_line("EAPOL_M1_HOLD bytes/ready/up/gen",hv,4);return;\n'
    '            }\n'
    '            const bool skip=!session||!dp.txReady||!sta.vdevUp||m3_seen_flag||tx_inflight||(m1_last_ms&&rx_now-m1_last_ms<m1_guard);\n'
    '            if(skip){const uint32_t sv[]={(uint32_t)(session!=0),(uint32_t)dp.txReady,(uint32_t)sta.vdevUp,(uint32_t)(m1_last_ms?rx_now-m1_last_ms:0)};diag_line("EAPOL_M1_SKIP sess/ready/up/dt",sv,4);return;}',
    'Station.cpp G10-07 EAPOL_M1_HOLD deferred buffer',
)
sta_src = rep_once(
    sta_src,
    '        if(f->eapol&&live&&(!dp.txReady||!tx_ready_ms||rx_now-tx_ready_ms<300ull)){unlock();break;}',
    '        if(f->eapol&&live&&(!dp.txReady||!tx_ready_ms||rx_now-tx_ready_ms<50ull)){unlock();break;}',
    'Station.cpp G10-07 tighten M2 settle 300ms->50ms',
)
sta_src = rep_once(
    sta_src,
    '    if(pending&&connected&&sent&&ready&&!station_began&&!first_join_ready_ms){first_join_ready_ms=now+1500ull;}',
    '    if(pending&&connected&&sent&&ready&&!station_began&&!first_join_ready_ms){first_join_ready_ms=now+400ull;}',
    'Station.cpp G10-07 tighten first_join_ready_ms 1500ms->400ms',
)
sta_src = rep_once(
    sta_src,
    '    generation++;if(!generation)generation++;\n'
    '    leave_pending=false;user_leave=false;power_off=false;power_off_rejoin=false;',
    '    generation++;if(!generation)generation++;\n'
    '    tx_target_pdev=0;tx_ready_ms=0;m1_last_ms=0;m1_tx_seen=0;m3_seen_flag=false;m1_hold_bytes=0;\n'
    '    leave_pending=false;user_leave=false;power_off=false;power_off_rejoin=false;',
    'Station.cpp G8-09/G10-07 reset EAPOL M1/M3 state on new profile',
)
sta_src = rep_once(
    sta_src,
    '        if(do_rejoin){\n'
    '            user_leave=false;profile_pending=true;\n'
    '            profile_revision++;generation++;if(!generation)generation++;',
    '        if(do_rejoin){\n'
    '            user_leave=false;profile_pending=true;\n'
    '            profile_revision++;generation++;if(!generation)generation++;\n'
    '            tx_target_pdev=0;tx_ready_ms=0;m1_last_ms=0;m1_tx_seen=0;m3_seen_flag=false;m1_hold_bytes=0;',
    'Station.cpp G8-09/G10-07 reset EAPOL M1/M3 state on power-on rejoin',
)
sta_src = rep_once(
    sta_src,
    'static uint32_t transmit(){',
    'static uint32_t transmit(uint64_t now){',
    'Station.cpp G14-E11 transmit(now) signature',
)
sta_src = rep_once(
    sta_src,
    'const bool sent=dpSend(dp,{owner_io.owner,owner_io.read,owner_io.write},f->bytes,f->length,f->eapol,f->eapol);',
    'const bool sent=dpSend(dp,{owner_io.owner,owner_io.read,owner_io.write},f->bytes,f->length,f->eapol,f->eapol,now);',
    'Station.cpp G14-E11 dpSend pass now',
)
sta_src = rep_once(
    sta_src,
    '    const uint32_t tx_sent=transmit();',
    '    const uint32_t tx_sent=transmit(now);\n'
    '    if(live && dp.txReady)(void)dpReclaimStaleTx(dp,now,5000ull);',
    'Station.cpp G14-E11 transmit(now) + 5s stale TX slot reclaim',
)
sta_src = rep_once(
    sta_src,
    '    const uint32_t dp_seen=dpPoll(dp,{owner_io.owner,owner_io.read,owner_io.write},receive);',
    '    if(m1_hold_bytes&&dp.txReady&&sta.vdevUp&&live&&!m3_seen_flag&&!m1_last_ms&&m1_hold_gen==generation){\n'
    '        const uint32_t hb=m1_hold_bytes;m1_hold_bytes=0;\n'
    '        const uint32_t rv[]={hb,(uint32_t)dp.txReady,(uint32_t)sta.vdevUp,(uint32_t)(tx_ready_ms?now-tx_ready_ms:0)};\n'
    '        diag_line("EAPOL_M1_REPLAY bytes/ready/up/dt",rv,4);\n'
    '        receive(kDpRxEapol,m1_hold_frame,hb);\n'
    '    }\n'
    '    const uint32_t dp_seen=dpPoll(dp,{owner_io.owner,owner_io.read,owner_io.write},receive);',
    'Station.cpp G10-07 EAPOL_M1_REPLAY on dp.txReady+vdevUp',
)
sta_cpp.write_text(sta_src, encoding='utf-8')
new_sta_obj = WORK / 'Station.o'
run([
    str(CLANGXX), '--target=arm64-apple-ios17.0',
    '-std=c++17', '-O2', '-ffreestanding', '-nostdinc++', '-fno-builtin',
    '-fno-exceptions', '-fno-rtti', '-fno-stack-protector',
    '-fno-threadsafe-statics', '-mgeneral-regs-only', '-Wframe-larger-than=512',
    '-I', str(sta_build_dir / 'portable/station'),
    '-I', str(sta_build_dir / 'portable/upstream'),
    '-I', str(sta_build_dir / 'portable/station/upstream'),
    '-c', str(sta_cpp), '-o', str(new_sta_obj),
], 'wifi-station-compile-h31', WORK, env=env)
assert mod_init_size(new_sta_obj) == 0
assert_zero_fp_simd_obj(new_sta_obj, 'Station.o')
assert b'station power off: rejoin armed' in new_sta_obj.read_bytes()
assert b'EAPOL_M1_REPLAY bytes/ready/up/dt' in new_sta_obj.read_bytes()
# 5b-3. Wave 14.1B: Rebuild Native.o with FactoryMacParse.h + /chosen/mac-address-wifi0
old_pcie_native_obj = WORK / 'Native.old.o'
shutil.copy2(pcie_ar_dir / 'Native.o', old_pcie_native_obj)
priv_dir = WORK / 'pcie_private'
mac_h, prof_h = extract_macho_private_wifi_headers(old_pcie_native_obj, priv_dir)

for _p_sub in ('drivers/EldenWifi', 'drivers/EldenWifi/net', 'drivers/EldenWifi/portable/station'):
    _s_p = str(MAIN_REPO / _p_sub)
    if _s_p not in sys.path:
        sys.path.insert(0, _s_p)
import FirstFailureNativeSource as _ff_nat_src
import Net17NativeSource as _net17_src
import StationNativeSource as _sta_nat_src

pcie_gen_dir = WORK / 'pcie_native_src'
pcie_gen_dir.mkdir()
# Reuse certified w47s9/h28/h36a pcie_native_src base so Wave 14.1B adds ONLY
# FactoryMacParse.h + /chosen/mac-address-wifi0 without pulling untested Sprint 13A SleepWatch.
_w47s9_src = pathlib.Path('/root/elden-r86-work/stage7-fullstack-wave47s9/kernel/pcie_native_src')
_gen_files = {}
for _src_f in sorted(_w47s9_src.iterdir()):
    if _src_f.is_file():
        _gen_files[_src_f.name] = _src_f.read_bytes()
_nat_txt = _gen_files['Native.cpp'].decode('utf-8')
assert _nat_txt.count('#include <pexpert/pexpert.h>\n') == 1
_nat_txt = _nat_txt.replace(
    '#include <pexpert/pexpert.h>\n',
    '#include <pexpert/pexpert.h>\n#include <IOKit/IODeviceTreeSupport.h>\n#include <libkern/c++/OSData.h>\n#include "FactoryMacParse.h"\n',
    1,
)
_gen_files['Native.cpp'] = _nat_txt.encode('utf-8')
_mhi_txt = _gen_files['MhiRuntime.inc'].decode('utf-8')
_mhi_old = '#include "EldenWifiFactoryMac.h"\nstatic int runtime_service_firmware_get('
assert _mhi_txt.count(_mhi_old) == 1
_mhi_new = (
    '#include "EldenWifiFactoryMac.h"\n'
    'static volatile uint32_t elden_wifi_chosen_mac_published;\n'
    'static void elden_wifi_publish_chosen_mac(void){\n'
    '    uint32_t expected=0;\n'
    '    if(!__atomic_compare_exchange_n(&elden_wifi_chosen_mac_published,&expected,1u,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return;\n'
    '    uint8_t mac[6]={0};\n'
    '    if(::elden_wifi_parse_factory_mac(elden_wifi_factory_mac_text,sizeof(elden_wifi_factory_mac_text)-1u,mac)!=0)return;\n'
    '    ::IORegistryEntry *chosen=::IORegistryEntry::fromPath("/chosen",::gIODTPlane);\n'
    '    if(!chosen)return;\n'
    '    if(!chosen->getProperty("mac-address-wifi0")){\n'
    '        if(::OSData *d=::OSData::withBytes(mac,6u)){\n'
    '            chosen->setProperty("mac-address-wifi0",d);\n'
    '            d->release();\n'
    '            log("\\nELDEN_WIFI_SERVICE chosen-wifi-mac=1\\n");\n'
    '        }\n'
    '    }\n'
    '    chosen->release();\n'
    '}\n'
    'static int runtime_service_firmware_get('
)
_mhi_txt = _mhi_txt.replace(_mhi_old, _mhi_new, 1)
_mhi_call_old = '    if(state.run!=2||state.stopping||state.error||state.epoch!=c->wlan_epoch)return state.error?state.error:-108;\n'
assert _mhi_txt.count(_mhi_call_old) == 1
_mhi_txt = _mhi_txt.replace(_mhi_call_old, _mhi_call_old + '    elden_wifi_publish_chosen_mac();\n', 1)
_gen_files['MhiRuntime.inc'] = _mhi_txt.encode('utf-8')
for _fname, _fbytes in _gen_files.items():
    (pcie_gen_dir / _fname).write_bytes(_fbytes)

_units_json = json.loads((CLEAN_BT_BASE / 'units/result.json').read_text())['units']
_pcie_cmd = list(_units_json['WcnPowerNative']['command'])
_pcie_ov = json.loads(pathlib.Path(_pcie_cmd[_pcie_cmd.index('-ivfsoverlay') + 1]).read_text())
_host_cmd = _units_json['NativeHost']['command']
_host_ov = json.loads(pathlib.Path(_host_cmd[_host_cmd.index('-ivfsoverlay') + 1]).read_text())

_ov_dirs = set()
_aliases = {item['name']: item for item in _pcie_ov['roots']}
for item in _pcie_ov['roots']:
    if item['name'].endswith('/WcnPowerNative.cpp'):
        item['external-contents'] = str(pcie_gen_dir / 'Native.cpp')
        _ov_dirs.add(str(pathlib.Path(item['name']).parent))
for item in _host_ov['roots']:
    if pathlib.Path(item['name']).suffix not in ('.h', '.defs'):
        continue
    if item['name'] not in _aliases:
        _pcie_ov['roots'].append(dict(item))
        _aliases[item['name']] = item

_pcie_files = {
    n: MAIN_REPO / 'drivers/EldenPcie' / n
    for n in (
        'Native.h', 'NativeRuntime.inc', 'NativeExports.inc', 'Root.h', 'Phy.h', 'Power.h', 'Pins.h',
        'Endpoint.h', 'EndpointNative.h', 'EndpointNativeRuntime.inc',
        'Config.h', 'Msi.h', 'TransportNative.h', 'TransportNativeRuntime.inc',
        'MhiStop.h', 'MhiRuntime.inc', 'MhiRuntimeExports.inc',
        'ControlNative.inc', 'PlatformFence.h', 'PlatformFenceNative.inc',
    )
}
_pcie_files.update({
    'WlanPower.h': MAIN_REPO / 'drivers/EldenWifi/WlanPower.h',
    'EldenWifiResources.h': MAIN_REPO / 'soc/sm8750/include/EldenWifiResources.h',
    'EldenWifiSmmuNative.h': MAIN_REPO / 'drivers/EldenSmmu/Native.h',
    'EldenWifiDmaNative.h': MAIN_REPO / 'drivers/EldenSmmu/DmaNative.h',
    'FirmwareCache.h': MAIN_REPO / 'drivers/EldenWifi/FirmwareCache.h',
    'RuntimeApi.h': MAIN_REPO / 'drivers/EldenWifi/RuntimeApi.h',
    'QmiPowerBinding.h': MAIN_REPO / 'drivers/EldenWifi/QmiPowerBinding.h',
    'ControlApi.h': MAIN_REPO / 'drivers/EldenWifi/ControlApi.h',
    'ControlTrace.inc': MAIN_REPO / 'drivers/EldenWifi/ControlTrace.inc',
    'ControlScan.inc': MAIN_REPO / 'drivers/EldenWifi/ControlScan.inc',
    'FactoryMacParse.h': MAIN_REPO / 'drivers/EldenWifi/FactoryMacParse.h',
    'FactoryMacRuntime.inc': MAIN_REPO / 'drivers/EldenWifi/FactoryMacRuntime.inc',
    'PlatformShutdownApi.h': MAIN_REPO / 'drivers/EldenWifi/PlatformShutdownApi.h',
    'EldenNet17.h': MAIN_REPO / 'drivers/EldenWifi/net/EldenNet17.h',
    'DmaInspect.h': MAIN_REPO / 'drivers/EldenWifi/DmaInspect.h',
    'DmaInspect.inc': MAIN_REPO / 'drivers/EldenWifi/DmaInspect.inc',
    'BatteryAdmission.h': MAIN_REPO / 'drivers/EldenWifi/BatteryAdmission.h',
    'BatteryAdmission.inc': MAIN_REPO / 'drivers/EldenWifi/BatteryAdmission.inc',
    'EldenWifiFactoryMac.h': mac_h,
    'EldenStationProfile.h': prof_h,
    'StationApi.h': MAIN_REPO / 'drivers/EldenWifi/portable/station/StationApi.h',
    'upstream/PianoWifiNet.h': MAIN_REPO / 'drivers/EldenWifi/portable/station/upstream/PianoWifiNet.h',
})
for _wp in (MAIN_REPO / 'drivers/EldenWifi').iterdir():
    if _wp.is_file() and _wp.suffix in ('.h', '.inc') and _wp.name not in _pcie_files:
        _pcie_files[_wp.name] = _wp
for _fname in _gen_files:
    _pcie_files[_fname] = pcie_gen_dir / _fname

_existing_names = {item['name'] for item in _pcie_ov['roots']}
for _d in _ov_dirs:
    for _rel, _fpath in _pcie_files.items():
        _key = str(pathlib.Path(_d) / _rel)
        if _key not in _existing_names:
            _pcie_ov['roots'].append({'type': 'file', 'name': _key, 'external-contents': str(_fpath)})
            _existing_names.add(_key)
    _p_api_key = str(pathlib.Path(_d).parent / 'PortableApi.h')
    if _p_api_key not in _existing_names:
        _pcie_ov['roots'].append({'type': 'file', 'name': _p_api_key, 'external-contents': str(MAIN_REPO / 'drivers/EldenWifi/portable/PortableApi.h')})
        _existing_names.add(_p_api_key)
for _p in (MAIN_REPO / 'drivers/EldenWifi/portable').rglob('*'):
    if _p.is_file() and _p.suffix in ('.h', '.inc') and str(_p) not in _existing_names:
        _pcie_ov['roots'].append({'type': 'file', 'name': str(_p), 'external-contents': str(_p)})
        _existing_names.add(str(_p))
for _p in (MAIN_REPO / 'drivers/EldenWifi/net/upstream17').glob('*.h'):
    if str(_p) not in _existing_names:
        _pcie_ov['roots'].append({'type': 'file', 'name': str(_p), 'external-contents': str(_p)})
        _existing_names.add(str(_p))

_pcie_ov_path = WORK / 'PcieNative.overlay.json'
_pcie_ov_path.write_text(json.dumps(_pcie_ov), encoding='utf-8')
new_pcie_native_obj = WORK / 'Native.o'
_pcie_cmd[_pcie_cmd.index('-ivfsoverlay') + 1] = str(_pcie_ov_path)
_pcie_cmd[_pcie_cmd.index('-o') + 1] = str(new_pcie_native_obj)
_ins_pcie = _pcie_cmd.index('-cc1') + 1
_pcie_cmd = _pcie_cmd[:_ins_pcie] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8'] + _pcie_cmd[_ins_pcie:]
_wcn_cwd = CLEAN_BT_BASE / 'units/working/WcnPowerNative'
run(_pcie_cmd, 'pcie-native-compile-h36b', WORK, cwd=_wcn_cwd if _wcn_cwd.exists() else WORK, env=env)
assert mod_init_size(new_pcie_native_obj) == mod_init_size(old_pcie_native_obj), 'Native.o mod_init mismatch!'
assert_zero_fp_simd_obj(new_pcie_native_obj, 'Native.o')
_old_nat_syms = obj_defined_symbols(old_pcie_native_obj)
_new_nat_syms = obj_defined_symbols(new_pcie_native_obj)
assert _old_nat_syms <= _new_nat_syms, f'Lost symbols in Native.o: {sorted(_old_nat_syms - _new_nat_syms)}'
assert b'chosen-wifi-mac=1' in new_pcie_native_obj.read_bytes(), 'H36b FATAL: chosen-wifi-mac=1 missing in Native.o!'
shutil.copy2(new_pcie_native_obj, pcie_ar_dir / 'Native.o')
print('[PASS] 5b-3 Native.o rebuilt (Wave 14.1B FactoryMacParse + /chosen/mac-address-wifi0, 0 FP/SIMD)', flush=True)

shutil.copy2(new_sta_obj, pcie_ar_dir / 'Station.o')

pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_pcie_ar = pcie_ar_dir / 'libEldenPcie.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_pcie_ar), *pcie_members], 'pcie-ar-h30b', WORK, cwd=pcie_ar_dir)
print('[PASS] 6/6 libEldenPcie.a rebuilt (G9-01 smmu_BootRoute.o + R1-WIFI-01 Endpoint.o + G8-09 Station.o, 0 FP/SIMD, mod_init=0)', flush=True)

# ---------------------------------------------------------------------------
# 5c. R1-PM-05: libArmDTPlatform.a (blank AW99706 backlight on kPERestartCPU too)
# ---------------------------------------------------------------------------
ap_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/ArmDTPlatform.cpp'))
ap_src = MAIN_REPO / 'drivers/EldenRtc/upstream/ArmDTPlatform.cpp'
ap_cmd = strip_ubsan_and_fp(list(nres[str(ap_idx)]['command']))
if '-ivfsoverlay' in ap_cmd:
    vi = ap_cmd.index('-ivfsoverlay') + 1
    ov = json.loads(pathlib.Path(ap_cmd[vi]).read_text('utf-8'))
    ov['fallthrough'] = True
    ov_p = WORK / 'ArmDTPlatform.overlay.json'
    ov_p.write_text(json.dumps(ov), encoding='utf-8')
    ap_cmd[vi] = str(ov_p)
old_ap = next(x for x in ap_cmd if x.endswith('/ArmDTPlatform.cpp'))
ap_cmd[ap_cmd.index(old_ap)] = str(ap_src)
new_ap_obj = WORK / 'ArmDTPlatform.o'
ap_cmd[ap_cmd.index('-o') + 1] = str(new_ap_obj)
ap_cmd = [a for a in ap_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
ins_ap = ap_cmd.index('-o')
ap_cmd = ap_cmd[:ins_ap] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float', '-fwarn-stack-size=512'] + ap_cmd[ins_ap:]
ap_cwd = BASE_NATIVE / 'build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
run(ap_cmd, 'armdt-compile-h33c', WORK, cwd=ap_cwd, env=env)
assert mod_init_size(new_ap_obj) == 8, f'Expected mod_init=8 in ArmDTPlatform.o, got {mod_init_size(new_ap_obj)}'
assert_zero_fp_simd_obj(new_ap_obj, 'ArmDTPlatform.o')
assert 'U _elden_backlight_power_off_for_halt' in subprocess.check_output([str(LLVM_NM), str(new_ap_obj)], text=True)
assert 'U _elden_wake_stop_for_reboot' in subprocess.check_output([str(LLVM_NM), str(new_ap_obj)], text=True)
assert b'elden-model' in new_ap_obj.read_bytes() and b'ipad8,9' in new_ap_obj.read_bytes(), 'G14-UX FATAL: elden-model missing in ArmDTPlatform.o'
assert b'soc-generation' in new_ap_obj.read_bytes() and b'H14G' in new_ap_obj.read_bytes(), 'H35f FATAL: soc-generation=H14G missing in ArmDTPlatform.o'
plat_ar_dir = WORK / 'platform_ar'
plat_ar_dir.mkdir()
shutil.copy2(new_ap_obj, plat_ar_dir / 'ArmDTPlatform.o')
new_plat_ar = plat_ar_dir / 'libArmDTPlatform.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_plat_ar), 'ArmDTPlatform.o'], 'armdt-ar-h33c', WORK, cwd=plat_ar_dir)
print('[PASS] 5c libArmDTPlatform.a rebuilt (R1-PM-05 kPERestartCPU backlight off, 0 FP/SIMD, mod_init=8B)', flush=True)

# ---------------------------------------------------------------------------
# 5d. R1-PM-03 + R2-THM-02: libEldenPmicClient.a (PmicClient.o 500ms idle backoff + EldenTsensProbe.o sentinel reject)
# ---------------------------------------------------------------------------
pmic_ar_dir = WORK / 'pmic_ar'
pmic_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(W52S5B_WORK / 'pmic_ar/libEldenPmicClient.a')], 'pmic-extract-h33c', WORK, cwd=pmic_ar_dir)

# 5d-1. H35e power subsystem: rebuild ChargePolicy.o, PdBootstrap.o, UsbIcl.o,
#       EldenChargerEfccFsm.o, PmicClient.o, and BatteryRuntime.late.o from repo sources
#       (LinkSource + PdHighIclSource + EldenPmicGlink), pure scalar ARM64 (0 FP/SIMD, 0 mod_init).
pmic_repo_dir = MAIN_REPO / 'drivers/EldenPmicGlink'
wifi_repo_dir = MAIN_REPO / 'drivers/EldenWifi'
therm_repo_dir = MAIN_REPO / 'drivers/EldenUsbThermal'
for _mod_k in ('VerificationSource', 'WindowSource', 'LinkSource', 'PdHighIclSource', 'PdStartupSource', 'BatteryAdmissionSource'):
    sys.modules.pop(_mod_k, None)
sys.path.insert(0, str(pmic_repo_dir))
_ls_spec = importlib.util.spec_from_file_location('LinkSource', str(pmic_repo_dir / 'LinkSource.py'))
_LinkSource = importlib.util.module_from_spec(_ls_spec)
sys.modules['LinkSource'] = _LinkSource
_ls_spec.loader.exec_module(_LinkSource)
_ph_spec = importlib.util.spec_from_file_location('PdHighIclSource', str(pmic_repo_dir / 'PdHighIclSource.py'))
_PdHighIclSource = importlib.util.module_from_spec(_ph_spec)
sys.modules['PdHighIclSource'] = _PdHighIclSource
_ph_spec.loader.exec_module(_PdHighIclSource)
print(f'[PROVENANCE] LinkSource={_LinkSource.__file__} PdHighIclSource={_PdHighIclSource.__file__}', flush=True)

pmic_src_dir = WORK / 'pmic_src'
pmic_src_dir.mkdir(parents=True, exist_ok=True)
for _hdr in pmic_repo_dir.glob('*.h'):
    shutil.copy2(_hdr, pmic_src_dir / _hdr.name)
for _hdr in therm_repo_dir.glob('*.h'):
    if not (pmic_src_dir / _hdr.name).exists():
        shutil.copy2(_hdr, pmic_src_dir / _hdr.name)
(pmic_src_dir / 'ChargePolicy.h').write_bytes(_LinkSource.header())
(pmic_src_dir / 'ChargePolicy.c').write_bytes(_LinkSource.policy())
_pd_boot_b = _PdHighIclSource.pd_bootstrap()
_usb_icl_b = _PdHighIclSource.usb_icl()
_pmic_client_b = _PdHighIclSource.client()
assert b'ELDEN_BYPASS_ARB' in _pmic_client_b and b'fccLimStep' not in _pmic_client_b, 'H35e FATAL: stale PdHighIclSource loaded!'
assert b'elden_pd_boot_single_short_qualified' in _pd_boot_b, 'H35e FATAL: stale PdBootstrap.c loaded!'
(pmic_src_dir / 'PdBootstrap.c').write_bytes(_pd_boot_b)
(pmic_src_dir / 'UsbIcl.c').write_bytes(_usb_icl_b)
(pmic_src_dir / 'EldenChargerEfccFsm.c').write_bytes((pmic_repo_dir / 'EldenChargerEfccFsm.c').read_bytes())
(pmic_src_dir / 'BatteryRuntime.cpp').write_bytes((pmic_repo_dir / 'BatteryRuntime.cpp').read_bytes())
(pmic_src_dir / 'PmicClient.cpp').write_bytes(_pmic_client_b)

# Also stage headers referenced by PmicClient.cpp from W28E1_PMIC_SRC if absent
W28E1_PMIC_SRC = pathlib.Path('/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc/kernel/pmic_src')
for _hf in W28E1_PMIC_SRC.glob('*.h'):
    if not (pmic_src_dir / _hf.name).exists():
        shutil.copy2(_hf, pmic_src_dir / _hf.name)

export_hdrs = BASE_NATIVE / 'build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS'
pmic_extra_c = [
    pmic_src_dir, wifi_repo_dir, therm_repo_dir,
    export_hdrs / 'osfmk', export_hdrs / 'bsd',
    export_hdrs / 'libkern', export_hdrs / 'iokit',
]
pmic_extra_cxx = [pmic_src_dir, wifi_repo_dir, therm_repo_dir]
pmic_ov_map = {p.name: str(p) for p in pmic_src_dir.iterdir() if p.is_file()}

def _compile_h35e_pmic(job_suffix: str, src_path: pathlib.Path, out_obj: pathlib.Path, extra_incs, tag: str, extra_defs=()):
    jidx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/' + job_suffix))
    cmd = strip_ubsan_and_fp(list(nres[str(jidx)]['command']))
    if '-ivfsoverlay' in cmd:
        vi = cmd.index('-ivfsoverlay') + 1
        ov = json.loads(pathlib.Path(cmd[vi]).read_text('utf-8'))
        ov['fallthrough'] = True
        patch_vfs_overlay(ov, pmic_ov_map)
        ov_p = WORK / f'{tag}.overlay.json'
        ov_p.write_text(json.dumps(ov), encoding='utf-8')
        cmd[vi] = str(ov_p)
    replaced = False
    for idx_c in range(len(cmd) - 1, -1, -1):
        if cmd[idx_c].endswith('/' + job_suffix):
            cmd[idx_c] = str(src_path)
            replaced = True
            break
    if not replaced:
        raise RuntimeError(f'Failed to replace source {job_suffix} in job command for {tag}')
    cmd[cmd.index('-o') + 1] = str(out_obj)
    cmd = [a for a in cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
    ins_i = cmd.index('-cc1') + 1
    inc_flags = []
    for inc in extra_incs:
        inc_flags += ['-I', str(inc)]
    cmd = cmd[:ins_i] + [*MACRO_PREFIX_FLAGS, *extra_defs, *inc_flags] + cmd[ins_i:]
    ins_o = cmd.index('-o')
    cmd = cmd[:ins_o] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float'] + cmd[ins_o:]
    run(cmd, tag, WORK, cwd=disp_cwd, env=env)

for _obj_name, _job_suf, _src_name, _incs, _tag, _defs in (
    ('ChargePolicy.o', 'ChargePolicy.c', 'ChargePolicy.c', pmic_extra_c, 'h35e-charge-policy', ()),
    ('PdBootstrap.o', 'PdBootstrap.c', 'PdBootstrap.c', pmic_extra_c, 'h35e-pd-bootstrap', ()),
    ('UsbIcl.o', 'UsbIcl.c', 'UsbIcl.c', pmic_extra_c, 'h35e-usb-icl', ()),
    ('EldenChargerEfccFsm.o', 'ChargePolicy.c', 'EldenChargerEfccFsm.c', pmic_extra_c, 'h35e-efcc-fsm', ()),
    ('PmicClient.o', 'PmicClient.cpp', 'PmicClient.cpp', pmic_extra_cxx, 'h35e-pmic-client', ('-DELDEN_BATTERY_RUNTIME=1',)),
):
    _out_o = WORK / _obj_name
    _compile_h35e_pmic(_job_suf, pmic_src_dir / _src_name, _out_o, _incs, _tag, _defs)
    assert mod_init_size(_out_o) == 0, f'H35e FATAL: Unexpected mod_init in {_obj_name}: {mod_init_size(_out_o)}'
    assert_zero_fp_simd_obj(_out_o, _obj_name)
    shutil.copy2(_out_o, pmic_ar_dir / _obj_name)
    print(f'[PASS] H35e {_obj_name} rebuilt (0 FP/SIMD, 0 mod_init)', flush=True)

# Verify PmicClient.o markers & symbols
new_pmic_obj = WORK / 'PmicClient.o'
pmic_raw_b = new_pmic_obj.read_bytes()
for _tok in (b'ELDEN_BYPASS_ARB', b'ELDEN_FCC_RESTORE_28', b'ELDEN_FCC_LIM_DIAG', b'ELDEN_BATTERY_HEALTH_RO', b'ELDEN_CHARGER_EFCC_GATE'):
    assert _tok in pmic_raw_b, f'H35e FATAL: PmicClient.o missing {_tok!r}'
pmic_nm = subprocess.check_output([str(LLVM_NM), str(new_pmic_obj)], text=True)
for _sym in ('U _elden_screen_off_state', '_elden_pd_boot_single_short_qualified', '_elden_bypass_arbitrate',
             '_elden_chg_fsm_ack_restore_fcc', '_elden_chg_fsm_ack_restore_prop28',
             '_elden_bypass_active_mode', '_elden_bypass_efcc_ua',
             '_elden_pd_power_observation', '_elden_wifi_battery_ready', '_elden_wifi_battery_available'):
    assert _sym in pmic_nm, f'H35e FATAL: PmicClient.o missing symbol {_sym}'

# Rebuild BatteryRuntime.late.o (strip __DATA,__mod_init_func + globalize static init)
_bat_raw_o = WORK / 'BatteryRuntime.o'
_bat_late_o = WORK / 'BatteryRuntime.late.o'
_compile_h35e_pmic('BatteryRuntime.cpp', pmic_src_dir / 'BatteryRuntime.cpp', _bat_raw_o, pmic_extra_cxx, 'h35e-battery-runtime', ())
run([
    '/root/llvm-20/bin/llvm-objcopy',
    '--remove-section=__DATA,__mod_init_func',
    '--globalize-symbol=__GLOBAL__sub_I_BatteryRuntime.cpp',
    str(_bat_raw_o), str(_bat_late_o),
], 'h35e-battery-runtime-late', WORK)
assert mod_init_size(_bat_late_o) == 0, f'H35e FATAL: BatteryRuntime.late.o still has mod_init={mod_init_size(_bat_late_o)}'
assert_zero_fp_simd_obj(_bat_late_o, 'BatteryRuntime.late.o')
_bat_b = _bat_late_o.read_bytes()
for _bt in (b'ELDEN_BATTERY_DIAG', b'EldenBypassMode', b'EldenBypassEfccUa', b'AppleRawExternalConnected'):
    assert _bt in _bat_b, f'H35e FATAL: BatteryRuntime.late.o missing {_bt!r}'
_bat_nm = subprocess.check_output([str(LLVM_NM), str(_bat_late_o)], text=True)
for _bs in ('__GLOBAL__sub_I_BatteryRuntime.cpp', 'U _elden_bypass_active_mode', 'U _elden_bypass_efcc_ua'):
    assert _bs in _bat_nm, f'H35e FATAL: BatteryRuntime.late.o missing symbol {_bs}'
shutil.copy2(_bat_late_o, pmic_ar_dir / 'BatteryRuntime.late.o')
print('[PASS] H35e BatteryRuntime.late.o rebuilt (0 FP/SIMD, 0 mod_init, ELDEN_BATTERY_DIAG)', flush=True)

# 5d-2. EldenTsensProbe.o (R2-THM-02: updated EldenTsensProbe.h rejecting 0x000/0xfff/0xFFFFFFFF sentinels)
ts_cmd = strip_ubsan_and_fp(list(nres[str(hid_idx)]['command']))
if '-ivfsoverlay' in ts_cmd:
    tvi = ts_cmd.index('-ivfsoverlay') + 1
    tov = json.loads(pathlib.Path(ts_cmd[tvi]).read_text('utf-8'))
    tov['fallthrough'] = True
    tov_p = WORK / 'EldenTsensProbe.overlay.json'
    tov_p.write_text(json.dumps(tov), encoding='utf-8')
    ts_cmd[tvi] = str(tov_p)
for idx_c in range(len(ts_cmd) - 1, -1, -1):
    if ts_cmd[idx_c].endswith('/NativeHidInput.cpp'):
        ts_cmd[idx_c] = str(MAIN_REPO / 'drivers/EldenThermal/EldenTsensProbe.cpp')
        break
new_ts_obj = WORK / 'EldenTsensProbe.o'
ts_cmd[ts_cmd.index('-o') + 1] = str(new_ts_obj)
ins_ts = ts_cmd.index('-cc1') + 1
ts_cmd = ts_cmd[:ins_ts] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(MAIN_REPO / 'drivers/EldenThermal'),
    '-target-feature', '-neon', '-target-feature', '-fp-armv8',
] + ts_cmd[ins_ts:]
run(ts_cmd, 'tsens-probe-compile-h33c', WORK, cwd=disp_cwd, env=env)
assert mod_init_size(new_ts_obj) == 0
assert_zero_fp_simd_obj(new_ts_obj, 'EldenTsensProbe.o')
ts_nm = subprocess.check_output([str(LLVM_NM), str(new_ts_obj)], text=True)
for ts_sym in ('_elden_thermal_now', '_elden_thermal_info', '_elden_thermal_seq', '_elden_tsens_sample'):
    assert ts_sym in ts_nm, f'R2-THM-02/03 FATAL: {ts_sym} missing from EldenTsensProbe.o'
shutil.copy2(new_ts_obj, pmic_ar_dir / 'EldenTsensProbe.o')


# 5d-3. CpuPerfSurvey.o (G14-GB2 + G14-M6: full SM8750P 3.53/4.32 GHz turbo ceilings,
#       8ms cadence, Daily Mode enabled without USB-RPC gate, 45.0C batt / 85.0C TSENS cap)
W45S1_CPUPOWER = pathlib.Path('/root/elden-r86-work/stage7-fullstack-wave45s1/kernel/cpupower')
cpupower_dir = WORK / 'cpupower'
shutil.copytree(W45S1_CPUPOWER, cpupower_dir)
shutil.copy2(MAIN_REPO / 'drivers/EldenCpuPower/GovernorControl.h', cpupower_dir / 'GovernorControl.h')
cps_cpp = cpupower_dir / 'CpuPerfSurvey.cpp'
cps_txt = cps_cpp.read_text('utf-8')
gov_start = cps_txt.index('/* SPDX-License-Identifier: BSD-2-Clause-Patent */\n/* Continuous 8-core SM8750 SCMI load-aware DVFS governor')
gov_end = cps_txt.index('\nstatic void worker(void *,wait_result_t){', gov_start)
new_gov_inc = (MAIN_REPO / 'drivers/EldenCpuPower/RuntimeFull8Core.inc').read_text('utf-8')
cps_txt = cps_txt[:gov_start] + new_gov_inc + '\n' + cps_txt[gov_end:]
cps_cpp.write_text(cps_txt, encoding='utf-8')

cps_idx = next(i for i, j in enumerate(ncap['jobs']) if j['file'].endswith('/CpuPerfSurvey.cpp'))
cps_cmd = strip_ubsan_and_fp(list(nres[str(cps_idx)]['command']))
if '-ivfsoverlay' in cps_cmd:
    cvi = cps_cmd.index('-ivfsoverlay') + 1
    cov = json.loads(pathlib.Path(cps_cmd[cvi]).read_text('utf-8'))
    cov['fallthrough'] = True
    patch_vfs_overlay(cov, {p.name: str(p) for p in cpupower_dir.iterdir() if p.is_file() and p.suffix in ('.cpp', '.h')})
    cov_p = WORK / 'CpuPerfSurvey.h35.overlay.json'
    cov_p.write_text(json.dumps(cov), encoding='utf-8')
    cps_cmd[cvi] = str(cov_p)
for idx_c in range(len(cps_cmd) - 1, -1, -1):
    if cps_cmd[idx_c].endswith('/CpuPerfSurvey.cpp'):
        cps_cmd[idx_c] = str(cps_cpp)
        break
new_cps_obj = WORK / 'CpuPerfSurvey.o'
cps_cmd[cps_cmd.index('-o') + 1] = str(new_cps_obj)
cps_cmd = [a for a in cps_cmd if a not in ('-vectorize-loops', '-vectorize-slp')]
ins_cp = cps_cmd.index('-cc1') + 1
cps_cmd = cps_cmd[:ins_cp] + [
    *MACRO_PREFIX_FLAGS,
    '-I', str(cpupower_dir),
    '-I', str(MAIN_REPO / 'drivers/EldenCpuPower'),
    '-I', str(MAIN_REPO / 'drivers/EldenThermal'),
] + cps_cmd[ins_cp:]
ins_cp_o = cps_cmd.index('-o')
cps_cmd = cps_cmd[:ins_cp_o] + ['-target-feature', '-neon', '-target-feature', '-fp-armv8', '-no-implicit-float'] + cps_cmd[ins_cp_o:]
run(cps_cmd, 'cpupower-survey-compile-h35d', WORK, cwd=disp_cwd, env=env)
assert mod_init_size(new_cps_obj) == 0, f'Unexpected mod_init in CpuPerfSurvey.o: {mod_init_size(new_cps_obj)}'
assert_zero_fp_simd_obj(new_cps_obj, 'CpuPerfSurvey.o')
cps_nm = subprocess.check_output([str(LLVM_NM), str(new_cps_obj)], text=True)
for _ts in ('U _elden_thermal_now', 'U _elden_thermal_info', 'U _elden_thermal_seq', 'U _elden_tsens_sample'):
    assert _ts in cps_nm, f'G14-M6 FATAL: CpuPerfSurvey.o missing {_ts}'
cps_dis = subprocess.check_output([str(LLVM_BIN / 'llvm-objdump'), '-d', '-r', str(new_cps_obj)], text=True)
_bad_calls = [ln.strip() for ln in cps_dis.splitlines() if re.search(r'\b(bl|b)\b.*_elden_thermal_(now|info|seq)', ln)]
assert not _bad_calls, f'H35b FATAL: CpuPerfSurvey.o branches into thermal data symbol: {_bad_calls[:5]}'
print('[PASS] H35b CpuPerfSurvey.o objdump gate: 0 branch/call to _elden_thermal_{now,info,seq}', flush=True)
assert 'IOSleep(20);' in new_gov_inc and 'IOSleep(8);' not in new_gov_inc, 'H35c FATAL: RuntimeFull8Core.inc must use IOSleep(20) >= 10ms tick!'
assert b'ELDEN_CPU_GOV mode=4' in new_cps_obj.read_bytes(), 'G14-GB2 FATAL: ELDEN_CPU_GOV mode=4 missing in CpuPerfSurvey.o'
shutil.copy2(new_cps_obj, pmic_ar_dir / 'CpuPerfSurvey.o')

pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_pmic_ar = pmic_ar_dir / 'libEldenPmicClient.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_pmic_ar), *pmic_members], 'pmic-ar-h33c', WORK, cwd=pmic_ar_dir)
print('[PASS] 5d libEldenPmicClient.a rebuilt (R1-PM-03 500ms backoff + R2-THM-02 TSENS sentinel reject, 0 FP/SIMD)', flush=True)

# ---------------------------------------------------------------------------
# 5e. R1-BT-01 + R1-BT-02 + R1-BT-04: libEldenBluetooth.a (UartPlatform.o + BtBridge.o + NativeHost.o)
# ---------------------------------------------------------------------------
bt_src_dir = WORK / 'bt_src'
shutil.copytree(H18E_WORK / 'bt_src', bt_src_dir)
# Sync edited UartPlatform.{c,h} from MAIN_REPO; apply R1-BT-02/04 incrementally to H18E_WORK's
# pipeline-transformed bt_src/NativeHost.cpp (preserving RegistrySource/ScanInitSource/DiscoverySource!).
shutil.copy2(MAIN_REPO / 'drivers/EldenBluetooth/UartPlatform.c', bt_src_dir / 'UartPlatform.c')
shutil.copy2(MAIN_REPO / 'drivers/EldenBluetooth/UartPlatform.h', bt_src_dir / 'UartPlatform.h')
nh_p = bt_src_dir / 'NativeHost.cpp'
nh_txt = nh_p.read_text('utf-8')
nh_txt = rep_once(
    nh_txt,
    """    uint64_t idle_since_ms=0;
    uint32_t gate_enters=0,gate_exits=0,gated_sleeps=0;
    uint32_t consec_drops=0;""",
    """    uint64_t idle_since_ms=0,last_traffic_ms=0;
    uint32_t gate_enters=0,gate_exits=0,gated_sleeps=0;
    uint32_t consec_drops=0,last_packets_out=0,last_frames_in=0;""",
    'h18e NativeHost.cpp R1-BT-04 Host fields',
)
nh_txt = rep_once(
    nh_txt,
    'static void wait_room(void *p,unsigned ms){Host *h=static_cast<Host *>(p);IOLockSleepDeadline(h->lock,&h->room,deadline(ms),THREAD_UNINT);}',
    """/* R1-BT-02: Never block bluetoothd in an uninterruptible 1000ms THREAD_UNINT sleep;
 * clamp single wait step and use THREAD_ABORTSAFE so backpressure/disconnect stays responsive. */
static void wait_room(void *p,unsigned ms){
    Host *h=static_cast<Host *>(p);
    if(ms>25u)ms=25u;
    IOLockSleepDeadline(h->lock,&h->room,deadline(ms),THREAD_ABORTSAFE);
}""",
    'h18e NativeHost.cpp R1-BT-02 wait_room',
)
nh_txt = rep_once(
    nh_txt,
    """    if(tx_drop){
        ++h->consec_drops;
        if(h->consec_drops>=16u){h->consec_drops=0;IOLockUnlock(h->lock);pb_bridge_fail(&h->bridge);return EIO;}
        IOLockUnlock(h->lock);return ENOBUFS;
    }""",
    """    if(tx_drop){
        ++h->consec_drops;
        const uint32_t cd=h->consec_drops;
        /* R1-BT-02: Never permanently trip PbLinkDead / SIGKILL bluetoothd on transient TX backpressure.
         * Wake the UART worker and return ENOBUFS so bluetoothd backs off and retries cleanly. */
        h->kick=1;IOLockWakeup(h->lock,&h->kick,true);
        IOLockUnlock(h->lock);
        if(cd==16u||(cd>16u&&(cd%64u)==0u)){
            char dl[128];snprintf(dl,sizeof(dl),"\\nELDEN_BT_HOST tx_backpressure consec_drops=%u total_dropped=%u (non-fatal ENOBUFS)",cd,h->bridge.tx_dropped);log(dl);
        }
        return ENOBUFS;
    }""",
    'h18e NativeHost.cpp R1-BT-02 non-fatal backpressure',
)
nh_txt = rep_once(
    nh_txt,
    """        if(h->perf_tune && bt_read_screen_off()==0u &&
           h->bridge.client && h->bridge.ready && h->bridge.link==PbLinkUp &&
           sleep_ms>h->active_poll_ms){
            sleep_ms=h->active_poll_ms;
        }""",
    """        /* R1-BT-04: Apply fast active_poll_ms (e.g. 2ms via elden-bt-poll-ms=2) ONLY during active
         * BT traffic windows (<=250ms since last packet/frame/queued bytes); revert to 16ms when idle. */
        const bool bt_traffic=(h->bridge.packets_out!=h->last_packets_out ||
                               h->bridge.frames_in!=h->last_frames_in ||
                               h->bridge.pending!=0u ||
                               h->bridge.to_uart.head!=h->bridge.to_uart.tail ||
                               h->bridge.to_client.head!=h->bridge.to_client.tail);
        h->last_packets_out=h->bridge.packets_out;
        h->last_frames_in=h->bridge.frames_in;
        if(bt_traffic)h->last_traffic_ms=now;
        const bool bt_active_win=(h->last_traffic_ms!=0ULL && now>=h->last_traffic_ms && (now-h->last_traffic_ms)<=250ULL);
        if(bt_read_screen_off()==0u && h->bridge.client && h->bridge.ready && h->bridge.link==PbLinkUp){
            if(bt_active_win && sleep_ms>h->active_poll_ms){
                sleep_ms=h->active_poll_ms;
            }else if(!bt_active_win && sleep_ms<PbBridgeIdlePollMs){
                sleep_ms=PbBridgeIdlePollMs;
            }
        }""",
    'h18e NativeHost.cpp R1-BT-04 2ms/16ms idle backoff',
)
nh_txt = rep_once(
    nh_txt,
    '            report_at=now+60000;char b[192];\n'
    '            snprintf(b,sizeof(b),"\\nELDEN_BT_HOST live client=%u ready=%u out=%u up=%u bad=%u pending=%u acl=%u/%u sco=%u/%u ibs=%u slp=%u wk=%u fail=%u\\n",\n'
    '                h->bridge.client,h->bridge.ready,h->bridge.packets_out,h->bridge.frames_up,h->bridge.frames_bad,h->bridge.pending,\n'
    '                h->bridge.acl_out,h->bridge.acl_in,h->bridge.sco_out,h->bridge.sco_in,\n'
    '                (unsigned)h->bridge.ibs.sleep_enabled,h->bridge.ibs.sleeps_sent,h->bridge.ibs.wakes_sent,h->bridge.ibs.failures);log(b);discovery_report(h);',
    '            report_at=now+60000;char b[224];\n'
    '            snprintf(b,sizeof(b),"\\nELDEN_BT_HOST live client=%u ready=%u out=%u up=%u bad=%u pending=%u paused=%u acl=%u/%u sco=%u/%u ibs=%u slp=%u wk=%u fail=%u\\n",\n'
    '                h->bridge.client,h->bridge.ready,h->bridge.packets_out,h->bridge.frames_up,h->bridge.frames_bad,h->bridge.pending,\n'
    '                (unsigned)h->bridge.rx_paused,h->bridge.acl_out,h->bridge.acl_in,h->bridge.sco_out,h->bridge.sco_in,\n'
    '                (unsigned)h->bridge.ibs.sleep_enabled,h->bridge.ibs.sleeps_sent,h->bridge.ibs.wakes_sent,h->bridge.ibs.failures);log(b);discovery_report(h);',
    'h18e NativeHost.cpp R1-BT-07 log rx_paused in live status',
)
nh_txt = rep_once(
    nh_txt,
    'extern "C" unsigned elden_bt_host_state(void){return __atomic_load_n(&host_public_state,__ATOMIC_ACQUIRE);}',
    'extern "C" void elden_bt_host_kick(void){\n'
    '    Host *h=__atomic_load_n(&gEldenBtHost,__ATOMIC_ACQUIRE);\n'
    '    if(!h||!h->lock)return;\n'
    '    IOLockLock(h->lock);h->kick=1u;IOLockWakeup(h->lock,&h->kick,true);IOLockUnlock(h->lock);\n'
    '}\n'
    'extern "C" unsigned elden_bt_host_state(void){return __atomic_load_n(&host_public_state,__ATOMIC_ACQUIRE);}',
    'h18e NativeHost.cpp R1-BT-06 export elden_bt_host_kick',
)
nh_p.write_text(nh_txt, encoding='utf-8')
btb_p = bt_src_dir / 'BtBridge.c'
btb_txt = btb_p.read_text('utf-8')
btb_txt = rep_once(
    btb_txt,
    """static int room_for(PbBridge *b, PbRing *r, uint32_t bytes)
{
    const uint64_t until = now_ms(b) + PbBridgeRoomMs;
    while (ring_free(r) < bytes + 2) {
        if (!b->client || b->link == PbLinkDead || now_ms(b) >= until) return 0;
        b->io->wait_room(b->io->ctx, PbBridgeWaitStepMs);
        if (r == &b->to_client) flush_client(b);
    }
    return 1;
}""",
    """static int room_for(PbBridge *b, PbRing *r, uint32_t bytes)
{
    const uint64_t until = now_ms(b) + 100u;
    while (ring_free(r) < bytes + 2) {
        if (!b->client || b->link == PbLinkDead || now_ms(b) >= until) return 0;
        b->io->wait_room(b->io->ctx, 10u);
        if (r == &b->to_client) flush_client(b);
    }
    return 1;
}""",
    'h18e BtBridge.c R1-BT-02 100ms room_for',
)
btb_p.write_text(btb_txt, encoding='utf-8')

bt_units = json.loads((CLEAN_BT_BASE / 'units/result.json').read_text('utf-8'))['units']
bt_ar_dir = WORK / 'bt_ar'
bt_ar_dir.mkdir()
run([str(LLVM_AR), 'x', str(H18E_WORK / 'libEldenBluetooth.a')], 'bt-extract-h33c', WORK, cwd=bt_ar_dir)

for u_name, src_fname, obj_fname in [
    ('UartPlatform', 'UartPlatform.c', 'UartPlatform.o'),
    ('BtBridge', 'BtBridge.c', 'BtBridge.o'),
    ('NativeHost', 'NativeHost.cpp', 'NativeHost.o'),
]:
    ucmd = strip_ubsan_and_fp(list(bt_units[u_name]['command']))
    if '-ivfsoverlay' in ucmd:
        uvi = ucmd.index('-ivfsoverlay') + 1
        uov = json.loads(pathlib.Path(ucmd[uvi]).read_text('utf-8'))
        uov['fallthrough'] = True
        patch_vfs_overlay(uov, {p.name: str(p) for p in bt_src_dir.iterdir() if p.is_file()})
        uov_p = WORK / f'{u_name}.h33c.overlay.json'
        uov_p.write_text(json.dumps(uov), encoding='utf-8')
        ucmd[uvi] = str(uov_p)
    out_o = WORK / obj_fname
    ucmd[ucmd.index('-o') + 1] = str(out_o)
    ins_u = ucmd.index('-cc1') + 1
    ucmd = ucmd[:ins_u] + ['-I', str(bt_src_dir), '-target-feature', '-neon', '-target-feature', '-fp-armv8'] + ucmd[ins_u:]
    run(ucmd, f'bt-{u_name.lower()}-compile-h33c', WORK, cwd=CLEAN_BT_BASE / 'units/working' / u_name, env=env)
    assert mod_init_size(out_o) == 0, f'Unexpected mod_init in {obj_fname}: {mod_init_size(out_o)}'
    assert_zero_fp_simd_obj(out_o, obj_fname)
    shutil.copy2(out_o, bt_ar_dir / obj_fname)

nh_bytes = (WORK / 'NativeHost.o').read_bytes()
assert b'ELDEN_BT_REGISTRY device-tree=1' in nh_bytes, 'BT FATAL: ELDEN_BT_REGISTRY missing from NativeHost.o!'
assert b'ELDEN_BT_DISCOVERY' in nh_bytes, 'BT FATAL: ELDEN_BT_DISCOVERY missing from NativeHost.o!'
assert b'ELDEN_BT_HOST tx_backpressure consec_drops=%u' in nh_bytes, 'BT FATAL: R1-BT-02 backpressure string missing!'
bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
new_bt_ar = bt_ar_dir / 'libEldenBluetooth.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_bt_ar), *bt_members], 'bt-ar-h33c', WORK, cwd=bt_ar_dir)
print('[PASS] 5e libEldenBluetooth.a rebuilt (R1-BT-01 RX line-err + R1-BT-02 non-fatal backpressure + R1-BT-04 2ms/16ms idle backoff, 0 FP/SIMD)', flush=True)



# ---------------------------------------------------------------------------
# 6. Relink native.macho + Prelink 30/30 + Prepare Entry
# ---------------------------------------------------------------------------
orig_fl = H26_WORK / 'link.filelist'
new_fl = WORK / 'link.filelist'
fl_lines = orig_fl.read_text('utf-8').splitlines()
ke_swapped = False
iouc_swapped = False
cp_swapped = False
km_swapped = False
us_swapped = False
sr_swapped = False
vu_swapped = False
pba_swapped = False
ksy_swapped = False
stk_swapped = False
vfs_swapped = False
mrc_swapped = False
pr385_swapped = set()
out_fl = []
for ln in fl_lines:
    if ln.endswith('/kern_exec.o'):
        out_fl.append(str(ke_obj))
        ke_swapped = True
    elif ln.endswith('/IOUserClient.o'):
        out_fl.append(str(iouc_obj))
        iouc_swapped = True
    elif ln.endswith('/commpage_h23.o'):
        out_fl.append(str(cp_obj))
        cp_swapped = True
    elif ln.endswith('/kern_memorystatus.o'):
        out_fl.append(str(km_obj))
        km_swapped = True
    elif ln.endswith('/363-attempt1.o'):
        out_fl.append(str(us_obj))
        us_swapped = True
    elif ln.endswith('/209-attempt1.o'):
        out_fl.append(str(sr_obj))
        sr_swapped = True
    elif ln.endswith('/677-attempt1.o'):
        out_fl.append(str(vu_obj))
        vu_swapped = True
    elif ln.endswith('/971-attempt1.o'):
        out_fl.append(str(pba_obj))
        pba_swapped = True
    elif ln.endswith('/601-attempt1.o'):
        out_fl.append(str(ksy_obj))
        ksy_swapped = True
    elif ln.endswith('/4-attempt1.o'):
        out_fl.append(str(stk_obj))
        stk_swapped = True
    elif ln.endswith('/375-attempt1.o'):
        out_fl.append(str(vfs_obj))
        vfs_swapped = True
    elif ln.endswith('/308-attempt1.o'):
        out_fl.append(str(mrc_obj))
        mrc_swapped = True
    else:
        replaced_pr385 = False
        for suffix, op in pr385_objs.items():
            if ln.endswith(suffix):
                out_fl.append(str(op))
                pr385_swapped.add(suffix)
                replaced_pr385 = True
                break
        if not replaced_pr385:
            out_fl.append(ln)
assert ke_swapped, 'Failed to swap kern_exec.o in link.filelist'
assert iouc_swapped, 'Failed to swap IOUserClient.o in link.filelist'
assert cp_swapped, 'Failed to swap commpage_h23.o -> commpage_h34.o in link.filelist'
assert km_swapped, 'Failed to swap kern_memorystatus.o in link.filelist'
assert us_swapped, 'Failed to swap 363-attempt1.o (unix_startup.o) in link.filelist'
assert sr_swapped, 'Failed to swap 209-attempt1.o (vm_shared_region.o) in link.filelist'
assert vu_swapped, 'Failed to swap 677-attempt1.o (vm_unix.o) in link.filelist'
assert pba_swapped and ksy_swapped and stk_swapped, 'Failed to swap 0066/0076 boot-args objs in link.filelist'
assert vfs_swapped and mrc_swapped, 'Failed to swap 0044/memwired objs in link.filelist'
assert len(pr385_swapped) == len(pr385_objs), f'Failed to swap PR #385 objs: got {pr385_swapped}'
new_fl.write_text('\n'.join(out_fl) + '\n', encoding='utf-8')

# 5f. Wave 14.1C: Pure-scalar C11 Audio/Haptics/Camera safety guard library
w141c_ar_dir = WORK / 'wave141c_ar'
w141c_ar_dir.mkdir()
w141c_specs = [
    ('EldenAudioPaWatchdog.o', MAIN_REPO / 'drivers/EldenAudio/EldenAudioPaWatchdog.c', MAIN_REPO / 'drivers/EldenAudio'),
    ('Aw86937StopGuard.o', MAIN_REPO / 'drivers/EldenHaptics/Aw86937StopGuard.c', MAIN_REPO / 'drivers/EldenHaptics'),
    ('Gt9764Focus.o', MAIN_REPO / 'drivers/EldenCamera/Gt9764Focus.c', MAIN_REPO / 'drivers/EldenCamera'),
    ('Wl2868cRailGuard.o', MAIN_REPO / 'drivers/EldenCamera/Wl2868cRailGuard.c', MAIN_REPO / 'drivers/EldenCamera'),
]
w141c_objs = []
for _oname, _osrc, _oinc in w141c_specs:
    _oout = w141c_ar_dir / _oname
    run([
        str(CLANG), '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
        '-mgeneral-regs-only', '-nostdinc',
        '-isystem', str(pathlib.Path(resource_dir) / 'include'),
        '-isystem', str(cshim_dir),
        '-I', str(_oinc),
        '-Wall', '-Wextra', '-Werror',
        '-c', str(_osrc), '-o', str(_oout),
    ], f'w141c-compile-{_oname}', WORK, env=env)
    assert mod_init_size(_oout) == 0, f'Wave 14.1C non-zero mod_init on {_oname}'
    assert_zero_fp_simd_obj(_oout, _oname)
    w141c_objs.append(_oname)
new_w141c_ar = w141c_ar_dir / 'libEldenWave141cGuards.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_w141c_ar), *w141c_objs], 'w141c-ar-h36c', WORK, cwd=w141c_ar_dir)
print(f'[PASS] 5f libEldenWave141cGuards.a built ({", ".join(w141c_objs)}, 0 FP/SIMD, mod_init=0)', flush=True)

# 5g. Wave 14.1D: Pure-scalar C11 LLCC/s2idle/DualUSB/DP Alt Mode guard library
w141d_ar_dir = WORK / 'wave141d_ar'
w141d_ar_dir.mkdir()
w141d_specs = [
    ('EldenLlccIsland.o', MAIN_REPO / 'drivers/EldenWake/EldenLlccIsland.c', MAIN_REPO / 'drivers/EldenWake'),
    ('EldenS2IdlePolicy.o', MAIN_REPO / 'drivers/EldenWake/EldenS2IdlePolicy.c', MAIN_REPO / 'drivers/EldenWake'),
    ('EldenDualUsbMux.o', MAIN_REPO / 'drivers/EldenPmicGlink/EldenDualUsbMux.c', MAIN_REPO / 'drivers/EldenPmicGlink'),
    ('EldenDpAltModeGate.o', MAIN_REPO / 'drivers/EldenFramebuffer/EldenDpAltModeGate.c', MAIN_REPO / 'drivers/EldenFramebuffer'),
]
w141d_objs = []
for _oname, _osrc, _oinc in w141d_specs:
    _oout = w141d_ar_dir / _oname
    run([
        str(CLANG), '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
        '-mgeneral-regs-only', '-nostdinc',
        '-isystem', str(pathlib.Path(resource_dir) / 'include'),
        '-isystem', str(cshim_dir),
        '-I', str(_oinc),
        '-Wall', '-Wextra', '-Werror',
        '-c', str(_osrc), '-o', str(_oout),
    ], f'w141d-compile-{_oname}', WORK, env=env)
    assert mod_init_size(_oout) == 0, f'Wave 14.1D non-zero mod_init on {_oname}'
    assert_zero_fp_simd_obj(_oout, _oname)
    w141d_objs.append(_oname)
new_w141d_ar = w141d_ar_dir / 'libEldenWave141dGuards.a'
run([str(LLVM_AR), '--format=darwin', 'rcs', str(new_w141d_ar), *w141d_objs], 'w141d-ar-h36d', WORK, cwd=w141d_ar_dir)
print(f'[PASS] 5g libEldenWave141dGuards.a built ({", ".join(w141d_objs)}, 0 FP/SIMD, mod_init=0)', flush=True)

lc = json.loads((H28B_WORK / 'link_cmd.json').read_text('utf-8'))
native_macho = WORK / 'native.macho'
new_lc = []
skip_next = False
swaps = {'fl': False, 'disp': False, 'bl': False, 'wake': False, 'ufs': False, 'gpu': False, 'vid': False, 'pcie': False, 'plat': False, 'pmic': False, 'bt': False}
for a in lc:
    if skip_next:
        skip_next = False
        continue
    if a == '-o':
        new_lc += ['-o', str(native_macho)]
        skip_next = True
    elif a == '-filelist':
        new_lc += ['-filelist', str(new_fl)]
        skip_next = True
        swaps['fl'] = True
    elif 'libNativeLegacyDisplay.late.a' in a:
        new_lc.append(f'-Wl,-force_load,{disp_ar}')
        swaps['disp'] = True
    elif 'libEldenBacklight.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_bl_ar}')
        swaps['bl'] = True
    elif 'libEldenWake.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_wake_ar}')
        swaps['wake'] = True
    elif 'libShengUfs.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_ufs_ar}')
        swaps['ufs'] = True
    elif 'libEldenGpu.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_gpu_ar}')
        swaps['gpu'] = True
    elif 'libEldenVideo.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_vid_ar}')
        swaps['vid'] = True
    elif 'libEldenPcie.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_pcie_ar}')
        new_lc.append(f'-Wl,-force_load,{new_w141c_ar}')
        new_lc.append(f'-Wl,-force_load,{new_w141d_ar}')
        swaps['pcie'] = True
    elif 'libArmDTPlatform.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_plat_ar}')
        swaps['plat'] = True
    elif 'libEldenPmicClient.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_pmic_ar}')
        swaps['pmic'] = True
    elif 'libEldenBluetooth.a' in a:
        new_lc.append(f'-Wl,-force_load,{new_bt_ar}')
        swaps['bt'] = True
    else:
        new_lc.append(a)
assert all(swaps.values()), f'Missing link swaps: {swaps}'
(WORK / 'link_cmd.json').write_text(json.dumps(new_lc, indent=2), encoding='utf-8')
run(new_lc, 'relink-h35d-110g', WORK, env=env)
assert mod_init_size(native_macho) == 824, f'Expected native.macho mod_init=824, got {mod_init_size(native_macho)}'

# G8-00a, G8-00b, G13-01, G13-02, G13-04 Ironclad Binary Checks on final linked native.macho!
nm_bytes = native_macho.read_bytes()
assert launchd_sig_bytes in nm_bytes, 'G8-00a FATAL: H26 launchd.plist signature bytes NOT in native.macho!'
assert nm_bytes.count(NEW_APPREGD_CDHASH) >= 2, f'G13-01 FATAL: NEW_APPREGD_CDHASH count < 2 in native.macho (expected kern_exec + IOUserClient, got {nm_bytes.count(NEW_APPREGD_CDHASH)})!'
assert b'AppleMobileFileIntegrityUserClient' in nm_bytes, 'G13-01 FATAL: AMFI user client grant NOT in native.macho!'
assert b'stale_migrate_unlinked=%u' in nm_bytes, 'G13-01 FATAL: stale_migrate_unlinked NOT in native.macho!'
assert b'ELDEN_GPU_LLCC rc=%u' in nm_bytes, 'G13-02 FATAL: ELDEN_GPU_LLCC NOT in native.macho!'
assert b'ELDEN_GPU_VM_ISOLATE proc=%s' in nm_bytes, 'G13-02 FATAL: ELDEN_GPU_VM_ISOLATE NOT in native.macho!'
assert b'ELDEN_DPU_UBWC flip=%llu' in nm_bytes, 'G13-02 FATAL: ELDEN_DPU_UBWC NOT in native.macho!'
assert b'ELDEN_DISPLAY SWAP_TRACE' in nm_bytes, 'G11-ROT-A FATAL: SWAP_TRACE NOT in native.macho!'
assert b'wake_backlight timeout_retry=%u/4' in nm_bytes, 'P1-1 FATAL: wake timeout_retry NOT in native.macho!'
assert b'wake_backlight fallback_illuminate=1' in nm_bytes, 'P1-1 FATAL: wake fallback_illuminate NOT in native.macho!'
assert b'ELDEN_DPU_ROT_RING bypass_latched' in nm_bytes, 'P1-2 FATAL: rot_ring bypass_latched NOT in native.macho!'
assert b'bbm_tlb_inv_timeout' in nm_bytes, 'P0-2 FATAL: SMMU BBM NOT in native.macho!'
assert b'ELDEN_BT_HOST tx_backpressure consec_drops=%u' in nm_bytes, 'R1-BT-02 FATAL: BT backpressure log NOT in native.macho!'
assert b'ELDEN_GPU_PRESENT init fail step=ib slot=%u' in nm_bytes, 'R6-GPUK-01 FATAL: 3-slot IB ring NOT in native.macho!'
assert b'wake_backlight fallback=1' not in nm_bytes, 'G11-WAKE FATAL: stale fallback=1 still in native.macho!'
assert b'ELDEN_TOUCH_DMA route-mismatch' in nm_bytes, 'G11-USB-COEX FATAL: route-mismatch log NOT in native.macho!'
assert b'elden-gpu-cold-floor-ms' in nm_bytes, 'G11-SMOOTH-COLD FATAL: cold-floor NOT in native.macho!'
assert b'ELDEN_GPU_RESTART attempt=%u/%u' in nm_bytes, 'G12 FATAL: ELDEN_GPU_RESTART NOT in native.macho!'
assert b'ELDEN_GPU_DCVS_TUNE vote=%u opp=%u->%u bw=%u reason=%u busy=%u submits=%u cap=%u' in nm_bytes, 'G12-DCVS FATAL: new DCVS log NOT in native.macho!'
nm_syms = subprocess.check_output([str(LLVM_NM), str(native_macho)], text=True)
assert ' _PianoVideoScmCall' in nm_syms, 'G8-00b FATAL: _PianoVideoScmCall missing from native.macho!'
assert ' _elden_smmu_huge_stats' in nm_syms, 'G8-00c FATAL: _elden_smmu_huge_stats missing from native.macho!'
assert ' _elden_smmu_usb_route_set_bank' in nm_syms, 'G11-USB-COEX FATAL: _elden_smmu_usb_route_set_bank missing from native.macho!'
for strong_sym in (
    '_elden_thermal_now',
    '_elden_thermal_info',
    '_elden_thermal_seq',
    '_elden_tsens_sample',
    '_native_adreno_ring_done_lockfree',
    '_elden_gpu_note_display_wait',
    '_sheng_gpu_note_display_wait',
    '_elden_gpu_dcvs_wait_ms',
    '_elden_gpu_vm_record_hang_check_isolate',
    '_elden_dpu_try_direct_ubwc_scanout',
    '_native_adreno_connect_granted',
    '_elden_aw88461_wdt_init',
    '_elden_aw86937_stop_safe',
    '_elden_gt9764_step',
    '_elden_wl2868c_guard_rail_set',
    '_elden_llcc_island_program',
    '_elden_s2idle_select_psci_state',
    '_elden_dual_usb_select_mux',
    '_elden_dp_altmode_admit',
):
    m_strong = re.search(rf'^[0-9a-f]+\s+[STDGB]\s+{re.escape(strong_sym)}$', nm_syms, re.M)
    assert m_strong, f'H34 FATAL: {strong_sym} is NOT a strong defined symbol in native.macho!'
    print(f'[PASS] H34 strong symbol: {m_strong.group(0)}', flush=True)
for sym in (
    ' _elden_smmu_route_read_lock',
    ' _elden_smmu_video_route_write_lock',
    ' _elden_smmu_video_route_set_bank',
    ' _elden_smmu_video_route_set_slot',
    ' _elden_bluetooth_inspect_start',
    ' _elden_wcn_power_start',
):
    assert sym in nm_syms, f'G9-01/G9-02 FATAL: {sym} missing from native.macho!'
nm_strings = subprocess.check_output(['strings', str(native_macho)], text=True)
for tok in (
    'ELDEN_BT_EXEC_GATE waited_ms=%u state=%u',
    'ELDEN_SMP HOLD_DAILY mask=%x',
    'ELDEN_HID boot-auto-wake gen=%u wake=%u rc=%d',
    'altDeg=%d altRad=%d azimRad=%d',
    'ELDEN_PEN_HID first-tipdown',
    'EAPOL_M1_REPLAY bytes/ready/up/dt',
    'elden-bt-poll-ms',
    'ELDEN_GPU_IOCOHER pass=1',
    'ELDEN_SMMU_HUGE enabled=1',
    'ELDEN_VIDEO late-start',
    'ELDEN_DISK_CLEAN skipped=1 reason=persistent-110g',
    'mobilegestalt cache cleanup skipped=1 (persistent)',
    'ELDEN_RECOVERY DEADLINE_DISABLED',
    'ELDEN_BACKLIGHT halt-power-off',
    'W51S30-ROT_FLIP',
    'ELDEN_PEN first-coord',
    'kernel surface id %u format %08x',
    'ELDEN_DISPLAY SWAP_TRACE',
    'wake_backlight timeout_retry=%u/4',
    'wake_backlight fallback_illuminate=1',
    'ELDEN_DPU_ROT_RING bypass_latched',
    'bbm_tlb_inv_timeout',
    'ELDEN_TOUCH_DMA route-mismatch',
    'elden-gpu-cold-floor-ms',
    'ELDEN_MEMSTAT_HIGH_DIRTY_CLEAN pid=%d footprint_mb=%llu limit_mb=%llu',
    'ELDEN_SMP HOLD_DAILY_END rpc=%u online=%x err=%d; stop-pet',
    'elden-dpu-edge-diag',
    'elden-dpu-skip-clean',
    'elden-dpu-multilayer',
    'elden-model',
    'elden-stage-manager',
    'ELDEN_CPU_GOV mode=4',
    'ELDEN_TOUCH screen-off backoff=30ms',
):
    assert tok in nm_strings, f'Missing string in native.macho: {tok}'
print(f'[PASS] native.macho relinked & verified ({native_macho.stat().st_size} B, mod_init=824, G8-00a/b/c+G8-01..05 OK)', flush=True)

k_macho = WORK / 'kernel.macho'
k_json = WORK / 'kernel.json'
orig_meta = json.loads((STAGE6 / 'kernel.json').read_text('utf-8'))
pplan = json.loads((AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
pre = [
    sys.executable, str(PRELINK_TOOL / 'emit_prelink.py'),
    '--kernel', str(native_macho),
    '--prelinked', str(ORIG_KC),
    '--slide=' + str(orig_meta['slide']),
    '--output', str(k_macho),
]
for n in pplan['roots']:
    pre += ['--root', n]
for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
    pre += ['--early-security-init', n]
run(pre, 'prelink-h30b-110g', WORK, cwd=WORK, env=env)
meta = json.loads(k_json.read_text('utf-8'))
assert verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30
print(f'[PASS] prelink 30/30 ({k_macho.stat().st_size} B)', flush=True)

entry_dir = WORK / 'entry'
run([
    sys.executable, str(AGY_WT / 'tools/prepare_v91_entry.py'),
    '--kernel', str(k_macho), '--plan', str(k_json),
    '--output', str(entry_dir), '--clang', str(CLANG),
], 'entry-h30b-110g', WORK, cwd=WORK, env=env)
ek_b = (entry_dir / 'kernel.macho').read_bytes()

# ---------------------------------------------------------------------------
# 7. Repack NGPUADD2 (W51-S33 + vpu35_4v.mbn) & TrustCache & AVB-sign 4 images
# ---------------------------------------------------------------------------
def extract_fat(img_path: pathlib.Path):
    raw = img_path.read_bytes()
    ks = struct.unpack_from('<I', raw, 8)[0]
    decomp = gzip.decompress(raw[4096:4096 + ks])
    fat_off = decomp.find(b'ELDENRAM   ') - 43
    return raw, decomp, fat_off, Fat(decomp[fat_off:])


h28b_raw, decomp_prod, fat_off, fat_prod = extract_fat(H28B_IMG)
_, _, _, fat_bench = extract_fat(H28B_BENCH_IMG)

adt_b = fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.adt')
loader_b = fat_prod.read('EFI/BOOT/BOOTAA64.EFI')
data_b = fat_prod.read('EFI/UniXNU/Payloads/data.packed')
shim_b = decomp_prod[:0x1000]
uefi_b = decomp_prod[0x1000:fat_off]

w51s35_bytes = W51S35_BIN.read_bytes()
w51s35_cr_bytes = W51S35_CR.read_bytes()
assert hashlib.sha256(w51s35_bytes).hexdigest() == S35_META['sha256']
appregd_packed = zlib.compress(appregd_bytes, 9)
laninstalld_packed = zlib.compress(laninstalld_bytes, 9)
bench_packed = zlib.compress(bench_bytes, 9)
vpu35_packed = zlib.compress(vpu35_bytes, 9)
laninstalld_plist_packed = zlib.compress(LANINSTALLD_PLIST, 9)


def repack_gpuaddon(gpu_b: bytes, include_vpu35: bool, is_bench: bool = False) -> bytes:
    assert gpu_b[:8] == b'NGPUADD2'
    count, zero, total = struct.unpack_from('<IIQ', gpu_b, 8)
    off = 24
    entries = []
    replaced_bin = replaced_cr = replaced_appregd = replaced_bench = has_vpu35 = has_lan = has_lan_plist = False
    for _ in range(count):
        pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off); off += 24
        rel = gpu_b[off:off + pl - 1].decode('utf-8'); off += (pl + 7) & ~7
        packed = gpu_b[off:off + ps]; off += (ps + 7) & ~7
        if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
            packed = zlib.compress(w51s35_bytes, 9); rs = len(w51s35_bytes); replaced_bin = True
        elif rel == 'addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources':
            packed = zlib.compress(w51s35_cr_bytes, 9); rs = len(w51s35_cr_bytes); replaced_cr = True
        elif rel == 'bin/elden-appregd':
            packed = appregd_packed; rs = len(appregd_bytes); replaced_appregd = True
        elif rel == 'bin/adrenoprobed' and is_bench:
            packed = bench_packed; rs = len(bench_bytes); replaced_bench = True
        elif rel == 'bin/elden-laninstalld':
            packed = laninstalld_packed; rs = len(laninstalld_bytes); has_lan = True
        elif rel == 'daemons/org.unixnu.elden.laninstalld.plist':
            packed = laninstalld_plist_packed; rs = len(LANINSTALLD_PLIST); has_lan_plist = True
        elif rel == 'EFI/UniXNU/firmware/EldenVideo/vpu35_4v.mbn':
            packed = vpu35_packed; rs = len(vpu35_bytes); has_vpu35 = True
        entries.append((rel, mode, rs, packed))
    assert off == len(gpu_b) and replaced_bin and replaced_cr and replaced_appregd
    if is_bench:
        assert replaced_bench, 'G14-R2 FATAL: bin/adrenoprobed not found in bench NGPUADD2'
    if not has_lan:
        entries.append(('bin/elden-laninstalld', 0o755, len(laninstalld_bytes), laninstalld_packed))
    if not has_lan_plist:
        entries.append(('daemons/org.unixnu.elden.laninstalld.plist', 0o644, len(LANINSTALLD_PLIST), laninstalld_plist_packed))
    if include_vpu35 and not has_vpu35:
        entries.append(('EFI/UniXNU/firmware/EldenVideo/vpu35_4v.mbn', 0o644, len(vpu35_bytes), vpu35_packed))
    body = bytearray()
    for rel, mode, rs, packed in entries:
        enc = rel.encode('utf-8') + b'\0'
        body += struct.pack('<IIQQ', len(enc), mode, rs, len(packed))
        body += enc + bytes(-len(enc) % 8)
        body += packed + bytes(-len(packed) % 8)
    return b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + bytes(body)


def append_tc_module(tc_b: bytes, extra_digests: list[bytes]) -> bytes:
    nmod = struct.unpack_from('<I', tc_b, 0)[0]
    offs = list(struct.unpack_from(f'<{nmod}I', tc_b, 4))
    mods = []
    for i in range(nmod):
        end = offs[i + 1] if i + 1 < nmod else len(tc_b)
        mods.append(tc_b[offs[i]:end])
    digs = sorted(extra_digests)
    uuid16 = hashlib.sha256(b'elden-h35-tc-' + b''.join(digs)).digest()[:16]
    new_mod = struct.pack('<I16sI', 2, uuid16, len(digs)) + b''.join(d + b'\x02\x00\x00\x00' for d in digs)
    mods.append(new_mod)
    hdr_len = (4 + len(mods) * 4 + 15) & ~15
    new_offs = []
    cur = hdr_len
    for m in mods:
        new_offs.append(cur)
        cur += len(m)
    hdr = struct.pack(f'<I{len(mods)}I', len(mods), *new_offs)
    hdr += bytes(hdr_len - len(hdr))
    out = hdr + b''.join(mods)
    # Self-verify parsed container structure
    vn = struct.unpack_from('<I', out, 0)[0]
    assert vn == nmod + 1
    voffs = struct.unpack_from(f'<{vn}I', out, 4)
    assert voffs[-1] + len(new_mod) == len(out)
    return out


def update_tc(tc_b: bytes, is_bench: bool = False) -> bytes:
    assert tc_b.count(OLD_METAL_CDHASH) == 1
    assert tc_b.count(OLD_APPREGD_CDHASH) == 1
    out_tc = tc_b.replace(OLD_METAL_CDHASH, NEW_METAL_CDHASH, 1)
    out_tc = out_tc.replace(OLD_APPREGD_CDHASH, NEW_APPREGD_CDHASH, 1)
    if is_bench:
        assert out_tc.count(OLD_BENCH_CDHASH) == 1
        out_tc = out_tc.replace(OLD_BENCH_CDHASH, NEW_BENCH_CDHASH, 1)
        assert NEW_BENCH_CDHASH in out_tc and OLD_BENCH_CDHASH not in out_tc
    if NEW_LANINSTALLD_CDHASH not in out_tc:
        out_tc = append_tc_module(out_tc, [NEW_LANINSTALLD_CDHASH])
    assert NEW_METAL_CDHASH in out_tc and OLD_METAL_CDHASH not in out_tc
    assert NEW_APPREGD_CDHASH in out_tc and OLD_APPREGD_CDHASH not in out_tc
    assert NEW_LANINSTALLD_CDHASH in out_tc
    assert out_tc.count(EXPECTED_LAUNCHD_CDHASH) == 1, 'H35c FATAL: old launchd CDHash count != 1 in TC'
    out_tc = out_tc.replace(EXPECTED_LAUNCHD_CDHASH, NEW_LAUNCHD_CDHASH, 1)
    assert NEW_LAUNCHD_CDHASH in out_tc and EXPECTED_LAUNCHD_CDHASH not in out_tc
    assert OLD_LANINSTALLD_CDHASH not in out_tc
    return out_tc


gpu_prod = repack_gpuaddon(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'), include_vpu35=True, is_bench=False)
tc_prod = update_tc(fat_prod.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'), is_bench=False)
gpu_bench = repack_gpuaddon(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'), include_vpu35=True, is_bench=True)
tc_bench = update_tc(fat_bench.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'), is_bench=True)

base_toml = fat_prod.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
base_tpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', base_toml)
base_tpl = base_tpl.replace(
    'title = "UniXNU Stage7 H14 (W52S9 + IrisVPU3.5 + NativeMetalV2 S16 120Hz)"',
    'title = "UniXNU Stage7 H35f-110g (StageManager/Fullscreen/ColdBoot Diag)"',
)
m_args = re.search(r'id = "xnu".*?args = "([^"]+)"', base_tpl, re.S)
assert m_args, 'Failed to parse xnu args from H28b unixnu.toml'
old_args = m_args.group(1)

stock_boot = INPUTS / 'signing/stock-boot.img'
avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
avb_key = INPUTS / 'signing/signing-key.pem'
stock_meta = avb_metadata(stock_boot)
prop_args = []
for pk, pv in stock_meta['props'].items():
    prop_args += ['--prop', f'{pk}:{pv}']


def strip_token(args_s: str, tok: str) -> str:
    return ' '.join(p for p in args_s.split() if p != tok)


def make_img(name: str, new_args: str, tc_blob: bytes, gpu_blob: bytes, is_daily: bool):
    args_len = len(new_args.replace('@SESSION@', '0' * 16).encode('utf-8'))
    assert args_len <= 1023 and 'elden-audio=0' in new_args and 'm2v-lazy-staging' not in new_args
    if is_daily:
        assert 'sh=' not in new_args and 'smp-hold=' not in new_args, f'G8-01 FAIL: sh/smp-hold in daily {name}'
        assert 'elden-deadline' not in new_args and 'elden-autoreturn' not in new_args, f'G8-01 FAIL: deadline in daily {name}'
    tpl = base_tpl.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
    ident = (
        ek_b + tpl.encode() + adt_b
        + hashlib.sha256(tc_blob).digest() + hashlib.sha256(gpu_blob).digest()
        + hashlib.sha256(shim_b).digest() + hashlib.sha256(data_b).digest()
    )
    sess = hashlib.sha256(ident).hexdigest()[:16]
    menu = tpl.replace('@SESSION@', sess)
    fat_img = build_fat16_84m({
        'EFI/BOOT/BOOTAA64.EFI': loader_b,
        'EFI/UniXNU/unixnu.toml': menu.encode('utf-8'),
        'EFI/UniXNU/Payloads/kernel.macho': ek_b,
        'EFI/UniXNU/Payloads/data.packed': data_b,
        'EFI/UniXNU/Payloads/kernel.macho.trustcache': tc_blob,
        'EFI/UniXNU/Payloads/kernel.macho.adt': adt_b,
        'EFI/UniXNU/Payloads/kernel.macho.gpuaddon': gpu_blob,
    })
    fr = fat16_free_bytes(fat_img)
    free_b = fr[0] if isinstance(fr, tuple) else fr
    assert free_b > 524288, f'FAT16 free too low: {free_b}'
    payload = gzip.compress(shim_b + uefi_b + fat_img, compresslevel=6, mtime=0)
    hdr = bytearray(h28b_raw[:4096])
    struct.pack_into('<I', hdr, 8, len(payload))
    kpad = (len(payload) + 4095) & ~4095
    out_p = OUT / name
    out_p.write_bytes(bytes(hdr) + payload + bytes(kpad - len(payload)))
    subprocess.run(
        avbtool + [
            'add_hash_footer', '--image', str(out_p),
            '--partition_size', '100663296',
            '--partition_name', 'boot', '--algorithm', 'SHA256_RSA4096',
            '--key', str(avb_key),
            '--rollback_index', '1738713600',
            '--rollback_index_location', '0',
            '--salt', stock_meta['hashes']['boot'][1].hex(),
        ] + prop_args,
        check=True,
    )
    chk = check_image(out_p, 'boot_a')
    assert dict(chk.props) == stock_meta['props']

    # Readback end-to-end static gate directly from the FINAL signed .img!
    _, _, _, vfat = extract_fat(out_p)
    vtc = vfat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
    vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
    vkern = vfat.read('EFI/UniXNU/Payloads/kernel.macho')
    assert NEW_LAUNCHD_CDHASH in vtc and EXPECTED_LAUNCHD_CDHASH not in vtc, f'READBACK FAIL: new launchd CDHash mismatch in {name} TC'
    assert NEW_METAL_CDHASH in vtc, f'READBACK FAIL: W51-S36 CDHash missing in {name} TC'
    assert NEW_APPREGD_CDHASH in vtc, f'READBACK FAIL: new appregd CDHash missing in {name} TC'
    assert OLD_APPREGD_CDHASH not in vtc, f'READBACK FAIL: stale appregd CDHash still in {name} TC'
    assert NEW_LANINSTALLD_CDHASH in vtc, f'READBACK FAIL: laninstalld CDHash missing in {name} TC'
    if not is_daily:
        assert NEW_BENCH_CDHASH in vtc, f'READBACK FAIL: bench-s29 H35 CDHash missing in {name} TC'
    assert launchd_sig_bytes in vkern, f'READBACK FAIL: H26 launchd sig missing in {name} kernel.macho'
    assert NEW_APPREGD_CDHASH in vkern, f'READBACK FAIL: G11-APPREGD CDHash missing in {name} kernel.macho'
    assert sess in vtoml, f'READBACK FAIL: session mismatch in {name}'
    assert 'elden-bt-poll-ms=2' in vtoml, f'READBACK FAIL: elden-bt-poll-ms=2 missing in {name}'
    assert 'elden-early-wdt=1' in vtoml, f'R6-BLD-01 READBACK FAIL: elden-early-wdt=1 missing in {name}'
    assert 'elden-gop-console' in vtoml, f'R6-BLD-01 READBACK FAIL: elden-gop-console missing in {name}'
    assert 'elden-tear-wait=1' in vtoml, f'R6-BLD-01 READBACK FAIL: elden-tear-wait=1 missing in {name}'
    assert 'elden-cs-skip=1' not in vtoml, f'R4-AUD-05 READBACK FAIL: elden-cs-skip=1 must never be enabled in {name}'
    if is_daily:
        assert 'sh=' not in vtoml and 'smp-hold=' not in vtoml and 'elden-deadline' not in vtoml, f'R6-BLD-01 DAILY READBACK FAIL in {name}'
    if 'bypass-trial' in name:
        assert 'efcc=1' in vtoml and 'efcc-stop=20' in vtoml and 'efcc-resume=15' in vtoml, f'H35e READBACK FAIL: bypass args missing in {name}'
    else:
        assert 'efcc=1' not in vtoml, f'H35e READBACK FAIL: efcc=1 leaked into standard image {name}'
    assert b'ELDEN_BYPASS_ARB' in vkern and b'ELDEN_BATTERY_DIAG' in vkern and b'ELDEN_FCC_RESTORE_28' in vkern, f'H35e READBACK FAIL: power markers missing in {name} kernel'
    assert b'ELDEN_UX model_override=' in vkern and b'wm_err=' in vkern, f'H35f READBACK FAIL: UX markers missing in {name} kernel'
    assert b'ELDEN_SC_PREFS seeded=' in vkern, f'H36b READBACK FAIL: ELDEN_SC_PREFS missing in {name} kernel'
    assert b'chosen-wifi-mac=1' in vkern, f'H36b READBACK FAIL: chosen-wifi-mac=1 missing in {name} kernel'
    assert b'device_type\x00' in vkern and b'sgx\x00' in vkern, f'H36b READBACK FAIL: device_type=sgx missing in {name} kernel'

    sha = chk.sha256
    print(f'[PASS] {name} session={sess} sha256={sha} args={args_len}B fat_free={free_b/1048576:.2f}MiB AVB=OK READBACK=OK', flush=True)
    return {'file': name, 'session': sess, 'sha256': sha, 'args_len': args_len, 'args': new_args, 'fat_free_bytes': free_b}


# G8-01 + G10-07 + R4-AUD-05: Clean dead m2v-lazy-staging=0 and elden-cs-skip=1, add elden-bt-poll-ms=2 (halves BT ACL poll jitter), strip sh=600 from Daily Mode!
# + Enable 9V PD bootstrap & 1.5A USB_ICL handoff (requires elden-pmic-notify=1, elden-usb-icl=2, elden-ucsi-query=1, elden-ucsi-init=2, elden-thermal=3, ep2=1)
ci_base = (
    strip_token(strip_token(old_args, 'm2v-lazy-staging=0'), 'elden-cs-skip=1')
    + ' elden-bt-poll-ms=2 elden-pmic-notify=1 elden-usb-icl=2 elden-ucsi-query=1 elden-ucsi-init=2 elden-thermal=3 ep2=1'
)
daily_base = strip_token(ci_base, 'sh=600')
assert 'sh=600' in ci_base and 'sh=' not in daily_base
assert 'elden-autoreturn' not in daily_base and 'elden-deadline' not in daily_base and 'elden-dpu-hz=120' in daily_base

args_120_daily = daily_base
args_144_daily = daily_base.replace('elden-dpu-hz=120', 'elden-dpu-hz=144')
args_165_daily = daily_base.replace('elden-dpu-hz=120', 'elden-dpu-hz=165')
# CI/bench image keeps sh=600 + elden-deadline=300 + bench + ArmSmmu4K PR#6 hugepages + Iris VPU 3.5 level 4 + piano-video-vt=1 + vt-park=1000
args_bench = (
    ci_base.replace('elden-video=1', 'elden-video=4')
    + ' elden-deadline=300 elden-gpu-bench=1 elden-smmu-huge=1 piano-video-vt=1 piano-video-vt-park=1000'
)

PENDING_OPT_IN_GATES = [
    'elden-gpu-llcc=1',
    'elden-smmu-huge=1 (CI-ONLY)',
    'elden-model=ipad13,4 + elden-stage-manager=1',
    'elden-dpu-ubwc=1',
    'elden-dpu-multilayer=1',
    'elden-video=4 + piano-video-vt=1 (CI-ONLY)',
    'elden-ufs-adapt-spin=1 (TTL: Goal 15)',
    'NM_A830_TILE_CULL=1 (GMEM-only)',
]

args_165_ux = args_165_daily + ' elden-model=ipad13,4 elden-stage-manager=1 elden-frame-preview=1'
args_ci_ux = args_bench + ' elden-model=ipad13,4 elden-stage-manager=1'

manifest = {
    'wave': 'H36d-110g',
    'hardware_qualified': False,
    'pending_opt_in_gates': PENDING_OPT_IN_GATES,
    'kernel_source': 'H36d-110g (H36c-110g + Wave 14.1D Touch<=30ms + LLCC ISLAND1 + s2idle-only CX/DDR + DualUSB GPIO29/UCSI-9mV + 2K60 DP Alt Mode)',
    'metal_bundle': 'W51-S37c',
    'metal_cdhash': NEW_METAL_CDHASH.hex(),
    'metal_sha256': S35_META['sha256'],
    'vpu35_fw_path': 'EFI/UniXNU/firmware/EldenVideo/vpu35_4v.mbn',
    'vpu35_fw_sha256': VPU35_EXPECTED_SHA256,
    'vpu35_fw_bytes': len(vpu35_bytes),
    'vpu35_fw_packed_bytes': len(vpu35_packed),
    'launchd_cdhash': NEW_LAUNCHD_CDHASH.hex(),
    'launchd_cdhash_verified_in_kernel_and_tc': True,
    'appregd_cdhash': NEW_APPREGD_CDHASH.hex(),
    'appregd_sha256': APPREGD_EXPECTED_SHA256,
    'appregd_cdhash_verified_in_kernel_and_tc': True,
    'laninstalld_cdhash': NEW_LANINSTALLD_CDHASH.hex(),
    'laninstalld_sha256': LANINSTALLD_EXPECTED_SHA256,
    'laninstalld_cdhash_verified_in_kernel_and_tc': True,
    'bench_bin': 'elden-gpu-bench-s29 (G14-R2)',
    'bench_cdhash': NEW_BENCH_CDHASH.hex(),
    'bench_sha256': BENCH_EXPECTED_SHA256,
    'images': [
        make_img('boot-signed-h36d-110g-165hz-full.img', args_165_ux, tc_prod, gpu_prod, is_daily=True),
        make_img('boot-signed-h36d-110g-120hz-pixreg-bench.img', args_ci_ux, tc_bench, gpu_bench, is_daily=False),
    ],
}
(OUT / 'manifest-h36d-110g.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
print(f'[PENDING_OPT_IN_GATES] ({len(PENDING_OPT_IN_GATES)}) {PENDING_OPT_IN_GATES}', flush=True)
print('[ALL PASS] H36d-110g build, Prelink 30/30, Wave 14.1D Touch/s2idle/LLCC/USB/DP + 2x AVB signing complete!', flush=True)
