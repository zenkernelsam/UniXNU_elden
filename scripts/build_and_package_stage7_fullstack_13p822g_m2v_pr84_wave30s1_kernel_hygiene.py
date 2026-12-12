#!/usr/bin/env python3
"""Wave 30-Sprint 1 Build (Kernel Perf/Stability Low-Risk XNU Patches + Hygiene + Early IOMFBNumLayers=1):
Baseline: Wave 29x69 (HEAD 9a209e2, Pure Native PianoWifi L4-L8 + BT + 4-Way GPU Auto-Rotation).
NEVER overwrites Wave 29x69 champion outputs; writes to dedicated wave30s1 directories.

Hygiene:
1. __PRELINK_INFO / __PRELINK_DATA verified: __PRELINK_INFO is auto-sized 16K-aligned by emit_prelink.py:272;
   __PRELINK_DATA is original 21H461 coalesced kext segment (native drivers live in __TEXT/__DATA).
2. EldenWatchdogPolicy.inc read directly from Git worktree patches/xnu/EldenWatchdogPolicy.inc (zero WSL cache drift).
3. -fmacro-prefix-map enabled on all rebuilt XNU and driver compilation units to trim host path strings.

XNU Patches (all verified 0 FP/SIMD, 0 new __mod_init_func, ABI-safe for incremental build):
1. HAS_16BIT_ASID=1 (BCM2837.h + ABI-preserving pmap.h pad + cpu.c + pmap.c + locore.s)
2. native-at-par-sync (machine_routines_asm.s:431 insert `isb sy` after `at s1e1w, x0`)
3. native-modload-lock-order (OSKext.cpp + OSMetaClass.cpp AB-BA deadlock fix)
4. zzyh-board-memlimit-scale (kern_memorystatus.c, boot-arg `memlimit-scale=1..16`, default 1)
5. 0065-k27-contiguous-kmem-fix (vm_kern.c kmem_ungobble_page_list() on out_error path)
   [Deferred / N/A on xnu-10063.141.1: host-vm-stats-count-ratelimit (no oversized-count vm_log_error in xnu-10063),
    vmwait-dyld-pager-source-release (xnu-10063 dyld_pager_data_request has no multi-part mwli_page_size loop).]

Display Race Fix:
6. NativeLegacyDisplay::registerService() publishes IOMFBNumLayers={MaxNumLayers:1} before IOService::registerService().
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
BASE_XNU = CLEAN_BT_BASE / "xnu"
WAVE29X8_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x8-wifi-bt-rot")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
OBJCOPY = LLVM_BIN / "llvm-objcopy"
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
from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import (
    BOOTSTRAP_PAGES_12G,
    derive_outside,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    verify_scalar_no_init,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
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

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30s1 (KernelHygiene+5XNU+EarlyLayers)"

MACRO_PREFIX_FLAGS = [
    "-fmacro-prefix-map=/Users/ciscohe/Desktop/UniXNU_elden=UniXNU_elden",
    "-fmacro-prefix-map=/root/elden-r86-work=w",
    f"-fmacro-prefix-map={WORKTREE}=UniXNU_elden",
]


def replace_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected 1 match, found {cnt}"
    return text.replace(old, new, 1)


def patch_bcm2837_h(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    old = "#define __ARM64_PMAP_SUBPAGE_L1__ 1\n"
    new = "#define __ARM64_PMAP_SUBPAGE_L1__ 1\n#define HAS_16BIT_ASID            1\n"
    return replace_once(text, old, new, "BCM2837.h HAS_16BIT_ASID").encode("utf-8")


def patch_pmap_h_abi_pad(raw: bytes) -> bytes:
    """Preserve exact sizeof(struct pmap_cpu_data) and cpu_data_t offsets when HAS_16BIT_ASID=1."""
    text = raw.decode("utf-8")
    old = "\tuint8_t cpu_sw_asids[MAX_HW_ASIDS];\n#endif /* !HAS_16BIT_ASID */\n"
    new = (
        "\tuint8_t cpu_sw_asids[MAX_HW_ASIDS];\n"
        "#else /* HAS_16BIT_ASID: ABI pad matching 8-bit MAX_HW_ASIDS (255) for incremental build */\n"
        "\tuint8_t cpu_sw_asids_pad[255];\n"
        "#endif /* !HAS_16BIT_ASID */\n"
    )
    return replace_once(text, old, new, "pmap.h cpu_sw_asids_pad").encode("utf-8")


def patch_cpu_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    old = "\tbzero(&(pmap_cpu_data_ptr->cpu_sw_asids[0]), sizeof(pmap_cpu_data_ptr->cpu_sw_asids));\n"
    new = (
        "#if !HAS_16BIT_ASID\n"
        "\tbzero(&(pmap_cpu_data_ptr->cpu_sw_asids[0]), sizeof(pmap_cpu_data_ptr->cpu_sw_asids));\n"
        "#endif /* !HAS_16BIT_ASID */\n"
    )
    return replace_once(text, old, new, "cpu.c HAS_16BIT_ASID guard").encode("utf-8")


def patch_machine_routines_asm(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    old = (
        "\tat\t\ts1e1w, x0\t\t\t\t\t\t\t\t\t// Translation Stage 1 EL1\n"
        "\tmrs\t\tx1, PAR_EL1\t\t\t\t\t\t\t\t\t// Read result\n"
    )
    new = (
        "\tat\t\ts1e1w, x0\t\t\t\t\t\t\t\t\t// Translation Stage 1 EL1\n"
        "\tisb\t\tsy\t\t\t\t\t\t\t\t\t// Context sync before PAR_EL1 read (native-at-par-sync)\n"
        "\tmrs\t\tx1, PAR_EL1\t\t\t\t\t\t\t\t\t// Read result\n"
    )
    return replace_once(text, old, new, "machine_routines_asm.s native-at-par-sync").encode("utf-8")


def patch_oskext_cpp(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    old = "OSSharedPtr<OSKext>\nOSKext::lookupKextWithIdentifier(const char * kextIdentifier)\n"
    addition = """/*
 * Wave 30-Sprint 1 (UniXNU-official edd7aff native-modload-lock-order):
 * preModLoad takes sKextLock first (recursive for a kext load) and postModLoad releases it,
 * preventing AB-BA deadlock between late class registration and concurrent OSKext::load.
 */
volatile uint32_t native_modload_kext_waits = 0;
extern "C" bool
OSKextLockForModLoad(void)
{
\tif (!sKextLock) {
\t\treturn false;
\t}
\tif (!IORecursiveLockTryLock(sKextLock)) {
\t\tnative_modload_kext_waits = native_modload_kext_waits + 1;
\t\tIORecursiveLockLock(sKextLock);
\t\tprintf("OSKext: class registration waited for a kext load (%u)\\n", native_modload_kext_waits);
\t}
\treturn true;
}
extern "C" void
OSKextUnlockForModLoad(void)
{
\tIORecursiveLockUnlock(sKextLock);
}

"""
    return replace_once(text, old, addition + old, "OSKext.cpp native-modload-lock-order").encode("utf-8")


def patch_osmetaclass_cpp(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "IOLock * sStalledClassesLock = NULL;\n",
        (
            "IOLock * sStalledClassesLock = NULL;\n"
            "static bool sStalledKextLocked;\n"
            "extern \"C\" bool OSKextLockForModLoad(void);\n"
            "extern \"C\" void OSKextUnlockForModLoad(void);\n"
        ),
        "OSMetaClass.cpp decls",
    )
    text = replace_once(
        text,
        "OSMetaClass::preModLoad(const char * kextIdentifier)\n{\n\tIOLockLock(sStalledClassesLock);\n",
        (
            "OSMetaClass::preModLoad(const char * kextIdentifier)\n"
            "{\n"
            "\tconst bool kextLocked = OSKextLockForModLoad();\n"
            "\tIOLockLock(sStalledClassesLock);\n"
            "\tsStalledKextLocked = kextLocked;\n"
        ),
        "OSMetaClass.cpp preModLoad lock",
    )
    text = replace_once(
        text,
        "\tif (!sStalled->classes) {\n\t\tkfree_type(StalledData, sStalled);\n\t\treturn NULL;\n\t}\n",
        (
            "\tif (!sStalled->classes) {\n"
            "\t\tkfree_type(StalledData, sStalled);\n"
            "\t\tsStalled = NULL;\n"
            "\t\tsStalledKextLocked = false;\n"
            "\t\tIOLockUnlock(sStalledClassesLock);\n"
            "\t\tif (kextLocked) {\n"
            "\t\t\tOSKextUnlockForModLoad();\n"
            "\t\t}\n"
            "\t\treturn NULL;\n"
            "\t}\n"
        ),
        "OSMetaClass.cpp preModLoad oom unlock",
    )
    text = replace_once(
        text,
        "\tIOLockUnlock(sStalledClassesLock);\n\n\treturn result;\n}\n",
        (
            "\tconst bool kextLocked = sStalledKextLocked;\n"
            "\tsStalledKextLocked = false;\n"
            "\tIOLockUnlock(sStalledClassesLock);\n"
            "\tif (kextLocked) {\n"
            "\t\tOSKextUnlockForModLoad();\n"
            "\t}\n\n"
            "\treturn result;\n"
            "}\n"
        ),
        "OSMetaClass.cpp postModLoad unlock",
    )
    return text.encode("utf-8")


def patch_kern_memorystatus_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    helper = """
/*
 * Wave 30-Sprint 1 (UniXNU-asteroids-filipnavara 03b7df9 zzyh-board-memlimit-scale):
 * memlimit-scale=<n> (1..16, default 1) multiplies positive per-process Jetsam limits.
 */
static int32_t
elden_memlimit_scaled(int32_t mb)
{
\tstatic int scale = 0;
\tif (scale == 0) {
\t\tint value = 1;
\t\tif (!PE_parse_boot_argn("memlimit-scale", &value, sizeof(value)) || value < 1 || value > 16) {
\t\t\tvalue = 1;
\t\t}
\t\tscale = value;
\t}
\treturn (mb > 0 && mb <= INT32_MAX / scale) ? mb * scale : mb;
}
"""
    text = replace_once(
        text,
        "#define SET_ACTIVE_LIMITS_LOCKED(p, limit, is_fatal)",
        helper + "\n#define SET_ACTIVE_LIMITS_LOCKED(p, limit, is_fatal)",
        "kern_memorystatus.c helper",
    )
    text = replace_once(
        text,
        "(p)->p_memstat_memlimit_active = (limit);",
        "(p)->p_memstat_memlimit_active = elden_memlimit_scaled(limit);",
        "kern_memorystatus.c active limit",
    )
    text = replace_once(
        text,
        "(p)->p_memstat_memlimit_inactive = (limit);",
        "(p)->p_memstat_memlimit_inactive = elden_memlimit_scaled(limit);",
        "kern_memorystatus.c inactive limit",
    )
    return text.encode("utf-8")


def patch_vm_kern_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    helper = """/*
 * Wave 30-Sprint 1 (UniXNU-xiaomipad8pro-lenzhang 0065-k27-contiguous-kmem-fix):
 * Ungobble contiguous kmem pages before freeing them on kmem_alloc_guard_internal()
 * error paths so vm_page_gobble_count/vm_page_wire_count do not leak and later
 * vm_page_unwire() does not assert(!mem->vmp_gobbled).
 */
static void
kmem_ungobble_page_list(vm_page_t page_list)
{
\tunsigned int gobbled = 0;

\tfor (vm_page_t mem = page_list; mem != VM_PAGE_NULL; mem = mem->vmp_snext) {
\t\tif (mem->vmp_gobbled) {
\t\t\tmem->vmp_gobbled = false;
\t\t\tgobbled++;
\t\t}
\t}
\tif (gobbled) {
\t\tvm_page_lockspin_queues();
\t\tvm_page_gobble_count -= gobbled;
\t\tvm_page_wire_count -= gobbled;
\t\tvm_page_unlock_queues();
\t}
}

"""
    text = replace_once(
        text,
        "static kmem_return_t\nkmem_alloc_guard_internal(\n",
        helper + "static kmem_return_t\nkmem_alloc_guard_internal(\n",
        "vm_kern.c helper",
    )
    text = replace_once(
        text,
        "\tif (wired_page_list) {\n\t\tvm_page_free_list(wired_page_list, FALSE);\n\t}\n",
        "\tif (wired_page_list) {\n\t\tkmem_ungobble_page_list(wired_page_list);\n\t\tvm_page_free_list(wired_page_list, FALSE);\n\t}\n",
        "vm_kern.c out_error ungobble",
    )
    return text.encode("utf-8")


def mod_init_size(macho_path: Path) -> int:
    sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
    m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
    return int(m.group(1), 16) if m else 0


def inspect_macho_segments(macho_path: Path) -> dict:
    data = macho_path.read_bytes()
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    segs = {}
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == 0x19:  # LC_SEGMENT_64
            name = data[off + 8:off + 24].split(b"\0", 1)[0].decode("ascii", "replace")
            va, vmsz, foff, fsz = struct.unpack_from("<QQQQ", data, off + 24)
            segs[name] = {"va": hex(va), "vmsize": vmsz, "fileoff": foff, "filesize": fsz}
        off += cmdsize
    return segs


def main() -> None:
    print("=========================================================================")
    print(" Wave 30-Sprint 1: Kernel Hygiene + 5 XNU Patches + Early IOMFBNumLayers")
    print("=========================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    assert WAVE29X8_WORK.is_dir(), f"Missing Wave 29x69 baseline work dir: {WAVE29X8_WORK}"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    XNU_DIR = WORK / "xnu_wave30s1"
    XNU_SRC = XNU_DIR / "source"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    XNU_SRC.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    w29x8_lcmd = json.loads((WAVE29X8_WORK / "kernel/link-command.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    cmd293 = xres["293"]["command"]
    base_ov_path = Path(cmd293[cmd293.index("-ivfsoverlay") + 1])
    base_ov = json.loads(base_ov_path.read_text())

    # ------------------------------------------------------------------
    # Step 1: Isolated XNU VFS Overlay + Rebuild 8 XNU .o files
    # ------------------------------------------------------------------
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

    # Outside-RAM headers/sources needed for pmap.o + HAS_16BIT_ASID ABI pad
    stage_overlay_file("BCM2837.h", "/pexpert/arm64/BCM2837.h", patch_bcm2837_h)
    stage_overlay_file(
        "pmap.h",
        "/arm/pmap/pmap.h",
        lambda b: patch_pmap_h_abi_pad(derive_outside("pmap.h", b, BOOTSTRAP_PAGES_12G)),
    )
    stage_overlay_file("vm_pmap.h", "/osfmk/vm/pmap.h", lambda b: derive_outside("vm_pmap.h", b, BOOTSTRAP_PAGES_12G))
    stage_overlay_file("pmap_data.h", "/arm/pmap/pmap_data.h", lambda b: derive_outside("pmap_data.h", b, BOOTSTRAP_PAGES_12G))
    stage_overlay_file("pmap.c", "/arm/pmap/pmap.c", lambda b: derive_outside("pmap.c", b, BOOTSTRAP_PAGES_12G))
    stage_overlay_file("cpu.c", "/osfmk/arm64/cpu.c", patch_cpu_c)
    stage_overlay_file("OSKext.cpp", "/libkern/c++/OSKext.cpp", patch_oskext_cpp)
    stage_overlay_file("OSMetaClass.cpp", "/libkern/c++/OSMetaClass.cpp", patch_osmetaclass_cpp)
    stage_overlay_file("kern_memorystatus.c", "/bsd/kern/kern_memorystatus.c", patch_kern_memorystatus_c)
    stage_overlay_file("vm_kern.c", "/osfmk/vm/vm_kern.c", patch_vm_kern_c)

    new_xnu_ov = json.loads(json.dumps(base_ov))
    for entry in new_xnu_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
    xnu_ov_path = XNU_DIR / "wave30s1-xnu-overlay.json"
    xnu_ov_path.write_text(json.dumps(new_xnu_ov, indent=2) + "\n")

    # Header override dir for assembler-with-cpp units (locore.s)
    asm_inc = XNU_DIR / "asm_inc"
    (asm_inc / "pexpert/arm64").mkdir(parents=True)
    shutil.copy2(XNU_SRC / "BCM2837.h", asm_inc / "pexpert/arm64/BCM2837.h")

    # Patched machine_routines_asm.s
    orig_mra = Path(next(a for a in xres["310"]["command"] if a.endswith("machine_routines_asm.s")))
    patched_mra = XNU_SRC / "machine_routines_asm.s"
    patched_mra.write_bytes(patch_machine_routines_asm(orig_mra.read_bytes()))
    xnu_patch_hashes["machine_routines_asm.s"] = {
        "orig_sha256": sha_file(orig_mra),
        "patched_sha256": sha_file(patched_mra),
    }

    cc1_targets = [
        ("266", "pmap.o", "/root/elden-r86-work/stage7-fullstack-12p998g-opt2-gpu-present/xnu_outside/pmap.o"),
        ("286", "cpu.o", str(BASE_XNU / "build/objects/286-attempt1.o")),
        ("200", "vm_kern.o", str(BASE_XNU / "build/objects/200-attempt1.o")),
        ("603", "kern_memorystatus.o", str(BASE_XNU / "build/objects/603-attempt1.o")),
        ("797", "OSMetaClass.cpo", str(BASE_XNU / "build/objects/797-attempt1.cpo")),
        ("806", "OSKext.cpo", str(BASE_XNU / "build/objects/806-attempt1.cpo")),
    ]
    rebuilt_xnu: dict[str, Path] = {}
    rebuilt_xnu_shas: dict[str, str] = {}
    for idx, out_name, old_fl_path in cc1_targets:
        out_obj = XNU_DIR / out_name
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
        check_zero_fp_simd_diff(Path(old_fl_path), out_obj, out_name)
        rebuilt_xnu[old_fl_path] = out_obj
        rebuilt_xnu_shas[out_name] = sha_file(out_obj)

    # Assemble locore.s (298) with HAS_16BIT_ASID=1 header override
    locore_old = str(BASE_XNU / "build/objects/298-attempt1.o")
    locore_out = XNU_DIR / "locore.o"
    cmd298 = list(xres["298"]["command"])
    cmd298[cmd298.index("-o") + 1] = str(locore_out)
    cmd298 = [cmd298[0], "-DHAS_16BIT_ASID=1", "-I", str(asm_inc), *MACRO_PREFIX_FLAGS] + cmd298[1:]
    job298 = xcap["jobs"][298]["directory"]
    cwd298 = BASE_XNU / "build/project/records" / job298.split("/research/", 1)[1] if "/research/" in job298 else XNU_DIR
    run(cmd298, "xnu-locore.o", XNU_DIR, cwd=cwd298, env=env)
    check_zero_fp_simd_diff(Path(locore_old), locore_out, "locore.o")
    rebuilt_xnu[locore_old] = locore_out
    rebuilt_xnu_shas["locore.o"] = sha_file(locore_out)

    # Assemble machine_routines_asm.s (310) with native-at-par-sync (`isb sy`)
    mra_old = str(BASE_XNU / "build/objects/310-attempt1.o")
    mra_out = XNU_DIR / "machine_routines_asm.o"
    cmd310 = list(xres["310"]["command"])
    cmd310[cmd310.index(str(orig_mra))] = str(patched_mra)
    cmd310[cmd310.index("-o") + 1] = str(mra_out)
    cmd310 = [cmd310[0], "-I", str(asm_inc), *MACRO_PREFIX_FLAGS] + cmd310[1:]
    job310 = xcap["jobs"][310]["directory"]
    cwd310 = BASE_XNU / "build/project/records" / job310.split("/research/", 1)[1] if "/research/" in job310 else XNU_DIR
    run(cmd310, "xnu-machine_routines_asm.o", XNU_DIR, cwd=cwd310, env=env)
    check_zero_fp_simd_diff(Path(mra_old), mra_out, "machine_routines_asm.o")
    # Verify `isb` is present right after `at s1e1w` in mmu_kvtop_wpreflight
    mra_dis = subprocess.check_output([str(OBJDUMP), "-d", "--disassemble-symbols=_mmu_kvtop_wpreflight", str(mra_out)], text=True)
    assert "at\ts1e1w" in mra_dis and "isb" in mra_dis, mra_dis
    rebuilt_xnu[mra_old] = mra_out
    rebuilt_xnu_shas["machine_routines_asm.o"] = sha_file(mra_out)

    # Verify key symbols/strings in rebuilt XNU objects
    assert b"OSKext: class registration waited for a kext load" in (XNU_DIR / "OSKext.cpo").read_bytes()
    assert b"memlimit-scale" in (XNU_DIR / "kern_memorystatus.o").read_bytes()
    print(f"[OK] Step 1: 8 XNU .o rebuilt cleanly (0 FP/SIMD, -fmacro-prefix-map): {list(rebuilt_xnu_shas.keys())}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild kern_exec.o directly from Git worktree patches/xnu/EldenWatchdogPolicy.inc
    # ------------------------------------------------------------------
    git_wd = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    assert git_wd.is_file(), f"Missing Git EldenWatchdogPolicy.inc: {git_wd}"
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    shutil.copy2(git_wd, wd_out)
    if (WAVE28Y_WORK / "kernel/EldenWave30eUiPayload.h").is_file():
        shutil.copy2(WAVE28Y_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28Y_WORK / "kernel/kern_exec.overlay.json").read_text())
    def patch_ke_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(wd_out)
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    new_ke_obj = OUT / "kern_exec.o"
    ke_cmd = [x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden") for x in xres["584"]["command"]]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(OUT), "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w30s1", OUT, cwd=ke_cwd, env=env)
    assert b"ELDEN_BT_PREFS_RESET" in new_ke_obj.read_bytes()
    assert b"ELDEN_MONOTONIC_CLOCK" in new_ke_obj.read_bytes()
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 2: kern_exec.o rebuilt from Git patches/xnu/EldenWatchdogPolicy.inc: {new_ke_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3: Rebuild libNativeLegacyDisplay.late.a (early IOMFBNumLayers={MaxNumLayers:1})
    # ------------------------------------------------------------------
    disp_arg = next(s for s in w29x8_lcmd if "libNativeLegacyDisplay.late.a" in s)
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(res[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT
    run(dcmd, "display-native-compile-w30s1", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late-w30s1", OUT)
    verify_scalar_no_init(new_disp_obj, OUT, "NativeLegacyDisplay.late.o")
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    assert b"IOMFBNumLayers" in new_disp_obj.read_bytes()
    new_disp_sha = sha_file(new_disp_obj)
    disp_ar_dir = OUT / "disp_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract-w30s1", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar-w30s1", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 3: libNativeLegacyDisplay.late.a rebuilt (early IOMFBNumLayers=1, 0 FP/SIMD): {new_disp_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    fl_idx = w29x8_lcmd.index("-filelist")
    w29x8_fl_lines = Path(w29x8_lcmd[fl_idx + 1]).read_text().splitlines()
    replaced_count = 0
    new_fl_lines = []
    rebuilt_by_name = {Path(k).name: v for k, v in rebuilt_xnu.items()}
    for line in w29x8_fl_lines:
        bname = Path(line).name
        if line.endswith("/kern_exec.o"):
            new_fl_lines.append(str(new_ke_obj))
            replaced_count += 1
        elif bname in rebuilt_by_name:
            new_fl_lines.append(str(rebuilt_by_name[bname]))
            replaced_count += 1
        else:
            new_fl_lines.append(line)
    assert replaced_count == len(rebuilt_xnu) + 1, f"Expected {len(rebuilt_xnu) + 1} replacements, got {replaced_count}"
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w29x8_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w30s1", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE29X8_WORK / "kernel/native.macho")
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
    run(pre, "prelink-w30s1", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w30s1", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 4: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # Package FAT16 + gzip + AVB (preserving exact Wave 29x69 ADT / trustcache / gpuaddon / boot-args)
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
        "wave": "wave30s1-kernel-hygiene",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_xnu_objects": rebuilt_xnu_shas,
        "xnu_patch_hashes": xnu_patch_hashes,
        "kern_exec_sha256": new_ke_sha,
        "NativeLegacyDisplay_late_sha256": new_disp_sha,
        "cs_text_fixup_total": 60 + len(W29X6_RULES),
        "prelink_original_executables": prelink_ok,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "deferred_na_xnu_10063": [
            "host-vm-stats-count-ratelimit (xnu-10063 host.c vm_stats lacks xnu-12377 oversized-count vm_log_error)",
            "vmwait-dyld-pager-source-release (xnu-10063 vm_dyld_pager.c lacks multi-part mwli_page_size loop)",
        ],
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 30-Sprint 1 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} kernel={len(ek_bytes)}B boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B")


if __name__ == "__main__":
    main()
