#!/usr/bin/env python3
"""Wave 30-Sprint 2 Build: PR #348 Kernel Hotpath Bundle + cshash-native4k-parallel + Debug Tooling #1 Phase 1 & #4.

Baseline: Wave 30-Sprint 1 (HEAD 5ecbba9, Kernel Hygiene + 5 XNU Patches + Early IOMFBNumLayers=1).
NEVER overwrites Wave 30s1 or Wave 29x69 champion outputs; writes to dedicated wave30s2 directories.

Included in Wave 30-Sprint 2:
1. PR #348 Kernel Hotpath Bundle (ported cleanly to xnu-10063.141.1):
   - arm64-ccidx-cache-info (cpuid.c: dynamic 64-bit FEAT_CCIDX CCSIDR_EL1 decode)
   - arm64-pmap-remove-batch (pmap.c: 128-leaf 512 KiB batch unmap + l_twig clamp, preserving outside-RAM guard)
   - arm64-hotpath-cache-idle (arm_init.c, caches_internal.h, caches.c, caches_asm.s, pmap.c, rtclock.c)
   - arm64-ui-critical-tg-ageout + EldenSchedClutchPolicy.h formally wired into sched_clutch.c
     (thread_group.h/c, work_interval.c, sched_clutch.c: UI CRITICAL|STRICT_TIMERS + 8-core bucket_load<=16)
2. cshash-native4k-parallel (ubc_subr.c: 8-core parallel 16K->4K dyld shared cache hashing, preserving all 74 text-fixups)
3. Debug Tooling #1 Phase 1 (ShengUfs.o + EldenDwc3.o: read/readpa/write + default-off T59 8x512B IN ring)
4. Debug Tooling #4 BootFaultProbe (EldenBootFaultProbe.o + sleh.o + kern_exit.o: default-off `efault-probe=1`)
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
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
BASE_XNU = CLEAN_BT_BASE / "xnu"
WAVE19_WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave19-earlywdt-handoff")
WAVE29X6_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x6-bt-off-fix-kbd343")
WAVE30S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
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
from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import (
    BOOTSTRAP_PAGES_12G,
    derive_outside,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave23_outside_ram import (
    derive_outside as derive_outside_w23,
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
    patch_bcm2837_h,
    patch_pmap_h_abi_pad,
    replace_once,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug-20261207"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30s2-hotpath-debug.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30s2 (PR348Hotpath+CS4KPar+Dbg1&4)"


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


# ----------------------------------------------------------------------
# 1A. PR #348: arm64-ccidx-cache-info (osfmk/arm/cpuid.c)
# ----------------------------------------------------------------------
def patch_cpuid_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    helper = """static void
arm64_read_ccsidr_geometry(uint32_t *linesz, uint32_t *assoc, uint32_t *numsets, uint32_t *ctype)
{
\tuint64_t mmfr2 = __builtin_arm_rsr64("ID_AA64MMFR2_EL1");
\tuint64_t raw = __builtin_arm_rsr64("CCSIDR_EL1");
\tuint32_t ls_bits = (uint32_t)(raw & 0x7ULL);
\t*linesz = 4u * (1u << (ls_bits + 2u));
\tif (((mmfr2 >> 20) & 0xfULL) != 0ULL) {
\t\t/* ARMv8.3 FEAT_CCIDX: [2:0] LineSize, [23:3] Assoc, [55:32] NumSets */
\t\t*assoc = (uint32_t)(((raw >> 3) & 0x1fffffULL) + 1ULL);
\t\t*numsets = (uint32_t)(((raw >> 32) & 0xffffffULL) + 1ULL);
\t\tif (ctype) {
\t\t\t*ctype = 0x4u; /* Write-Back */
\t\t}
\t} else {
\t\t*assoc = (uint32_t)(((raw >> 3) & 0x3ffULL) + 1ULL);
\t\t*numsets = (uint32_t)(((raw >> 13) & 0x7fffULL) + 1ULL);
\t\tif (ctype) {
\t\t\t*ctype = (uint32_t)((raw >> 28) & 0xfULL);
\t\t}
\t}
}

"""
    text = replace_once(text, "void\ndo_cacheid(void)\n", helper + "void\ndo_cacheid(void)\n", "cpuid.c helper")
    text = replace_once(
        text,
        "\tmachine_write_csselr(CSSELR_L1, CSSELR_DATA_UNIFIED);\n"
        "\tarm_cache_ccsidr_info.value = machine_read_ccsidr();\n"
        "\n"
        "\tcpuid_cache_info_p->c_unified = (arm_cache_clidr_info.bits.Ctype1 == 0x4) ? 1 : 0;\n"
        "\n"
        "\tswitch (arm_cache_ccsidr_info.bits.c_type) {",
        "\tmachine_write_csselr(CSSELR_L1, CSSELR_DATA_UNIFIED);\n"
        "\tuint32_t l1_linesz = 0, l1_assoc = 0, l1_numsets = 0, l1_ctype = 0;\n"
        "\tarm64_read_ccsidr_geometry(&l1_linesz, &l1_assoc, &l1_numsets, &l1_ctype);\n"
        "\t(void)arm_cache_ccsidr_info;\n"
        "\n"
        "\tcpuid_cache_info_p->c_unified = (arm_cache_clidr_info.bits.Ctype1 == 0x4) ? 1 : 0;\n"
        "\n"
        "\tswitch (l1_ctype) {",
        "cpuid.c L1 ccsidr",
    )
    text = replace_once(
        text,
        "\tcpuid_cache_info_p->c_linesz = 4 * (1 << (arm_cache_ccsidr_info.bits.LineSize + 2));\n"
        "\tcpuid_cache_info_p->c_assoc = (arm_cache_ccsidr_info.bits.Assoc + 1);\n"
        "\n"
        "\t/* I cache size */\n"
        "\tcpuid_cache_info_p->c_isize = (arm_cache_ccsidr_info.bits.NumSets + 1) * cpuid_cache_info_p->c_linesz * cpuid_cache_info_p->c_assoc;\n"
        "\n"
        "\t/* D cache size */\n"
        "\tcpuid_cache_info_p->c_dsize = (arm_cache_ccsidr_info.bits.NumSets + 1) * cpuid_cache_info_p->c_linesz * cpuid_cache_info_p->c_assoc;",
        "\tcpuid_cache_info_p->c_linesz = l1_linesz;\n"
        "\tcpuid_cache_info_p->c_assoc = l1_assoc;\n"
        "\n"
        "\t/* I cache size */\n"
        "\tcpuid_cache_info_p->c_isize = (uint32_t)((uint64_t)l1_numsets * l1_linesz * l1_assoc);\n"
        "\n"
        "\t/* D cache size */\n"
        "\tcpuid_cache_info_p->c_dsize = (uint32_t)((uint64_t)l1_numsets * l1_linesz * l1_assoc);",
        "cpuid.c L1 geometry",
    )
    text = replace_once(
        text,
        "\t\tarm_cache_ccsidr_info.value = machine_read_ccsidr();\n"
        "\n"
        "\t\tcpuid_cache_info_p->c_linesz = 4 * (1 << (arm_cache_ccsidr_info.bits.LineSize + 2));\n"
        "\t\tcpuid_cache_info_p->c_assoc = (arm_cache_ccsidr_info.bits.Assoc + 1);\n"
        "\t\tcpuid_cache_info_p->c_l2size = (arm_cache_ccsidr_info.bits.NumSets + 1) * cpuid_cache_info_p->c_linesz * cpuid_cache_info_p->c_assoc;",
        "\t\tuint32_t l2_linesz = 0, l2_assoc = 0, l2_numsets = 0;\n"
        "\t\tarm64_read_ccsidr_geometry(&l2_linesz, &l2_assoc, &l2_numsets, NULL);\n"
        "\n"
        "\t\tcpuid_cache_info_p->c_linesz = l2_linesz;\n"
        "\t\tcpuid_cache_info_p->c_assoc = l2_assoc;\n"
        "\t\tcpuid_cache_info_p->c_l2size = (uint32_t)((uint64_t)l2_numsets * l2_linesz * l2_assoc);",
        "cpuid.c L2 geometry",
    )
    text = replace_once(
        text,
        "\t\tvm_cache_geometry_colors = ((arm_cache_ccsidr_info.bits.NumSets + 1) * cpuid_cache_info_p->c_linesz) / PAGE_SIZE;",
        "\t\tvm_cache_geometry_colors = (int)(((uint64_t)l2_numsets * l2_linesz) / PAGE_SIZE);",
        "cpuid.c vm_cache_geometry_colors",
    )
    text = replace_once(
        text,
        "\t\tarm_cache_ccsidr_info.value = machine_read_ccsidr();\n"
        "\t\tuint32_t c_linesz = 4 * (1 << (arm_cache_ccsidr_info.bits.LineSize + 2));\n"
        "\t\tuint32_t c_assoc = (arm_cache_ccsidr_info.bits.Assoc + 1);\n"
        "\t\t/* I cache size */\n"
        "\t\tcpuid_cache_info_p->c_isize = (arm_cache_ccsidr_info.bits.NumSets + 1) * c_linesz * c_assoc;",
        "\t\tuint32_t i_linesz = 0, i_assoc = 0, i_numsets = 0;\n"
        "\t\tarm64_read_ccsidr_geometry(&i_linesz, &i_assoc, &i_numsets, NULL);\n"
        "\t\t/* I cache size */\n"
        "\t\tcpuid_cache_info_p->c_isize = (uint32_t)((uint64_t)i_numsets * i_linesz * i_assoc);",
        "cpuid.c L1 I-cache geometry",
    )
    return text.encode("utf-8")


# ----------------------------------------------------------------------
# 1B. PR #348: arm64-pmap-remove-batch + arm64-hotpath-cache-idle (pmap.c)
# ----------------------------------------------------------------------
def patch_pmap_c(raw: bytes) -> bytes:
    # First apply 13.822 GiB outside-RAM physmap guard (preserving exact order!)
    text = derive_outside("pmap.c", raw, BOOTSTRAP_PAGES_12G).decode("utf-8")
    # 1) arm64-hotpath-cache-idle: probe CTR_EL0 PIPT in pmap_bootstrap
    text = replace_once(
        text,
        "\tlck_grp_init(&pmap_lck_grp, \"pmap\", LCK_GRP_ATTR_NULL);\n",
        "\tlck_grp_init(&pmap_lck_grp, \"pmap\", LCK_GRP_ATTR_NULL);\n"
        "\n"
        "#if defined(__arm64__)\n"
        "\tarm64_icache_check_cpu_ctr();\n"
        "\t{\n"
        "\t\tuint64_t ctr = __builtin_arm_rsr64(\"CTR_EL0\");\n"
        "\t\tkprintf(\"pmap_bootstrap: CTR_EL0=0x%llx L1Ip=%llu IminLine=%u icache_pipt_state=%d\\n\",\n"
        "\t\t    ctr, (ctr & CTR_EL0_L1Ip_MASK) >> CTR_EL0_L1Ip_OFFSET,\n"
        "\t\t    4u << (ctr & 0xFu), arm64_icache_pipt_state);\n"
        "\t}\n"
        "#endif\n",
        "pmap.c pmap_bootstrap icache_check",
    )
    # 2) arm64-pmap-remove-batch: 128-leaf (512 KiB on 4K) bounded unmap batch + l_twig clamp
    text = replace_once(
        text,
        "\tva = start;\n"
        "\twhile (va < end) {\n"
        "\t\tvm_map_address_t l;\n"
        "\n"
        "\t\tl = ((va + pt_attr_twig_size(pt_attr)) & ~pt_attr_twig_offmask(pt_attr));\n"
        "\t\tif (l > end) {\n"
        "\t\t\tl = end;\n"
        "\t\t}\n",
        "\tva = start;\n"
        "\twhile (va < end) {\n"
        "\t\tvm_map_address_t l;\n"
        "\t\tunsigned int const BATCH_SIZE = 128u * (unsigned int)pt_attr_page_size(pt_attr);\n"
        "\t\tvm_map_address_t l_twig = ((va + pt_attr_twig_size(pt_attr)) & ~pt_attr_twig_offmask(pt_attr));\n"
        "\t\tl = (va + BATCH_SIZE) & ~(vm_map_address_t)(BATCH_SIZE - 1u);\n"
        "\t\tif (l > l_twig || l < va) {\n"
        "\t\t\tl = l_twig;\n"
        "\t\t}\n"
        "\t\tif (l > end) {\n"
        "\t\t\tl = end;\n"
        "\t\t}\n",
        "pmap.c 128-leaf remove batch",
    )
    return text.encode("utf-8")


# ----------------------------------------------------------------------
# 1C. PR #348: arm64-hotpath-cache-idle (arm_init.c, caches_internal.h, caches.c, caches_asm.s, rtclock.c)
# ----------------------------------------------------------------------
def patch_caches_internal_h(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    return replace_once(
        text,
        "extern void InvalidatePoU_IcacheRegion(vm_offset_t va, size_t length);\n",
        "extern void InvalidatePoU_IcacheRegion(vm_offset_t va, size_t length);\n"
        "#if defined(__arm64__)\n"
        "extern int32_t arm64_icache_pipt_state;\n"
        "extern void arm64_icache_check_cpu_ctr(void);\n"
        "#endif\n",
        "caches_internal.h pipt decls",
    ).encode("utf-8")


def patch_arm_init_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "\tcpu_data_ptr->cpu_flags &= ~SleepState;\n",
        "\tcpu_data_ptr->cpu_flags &= ~SleepState;\n"
        "\n"
        "#if defined(__arm64__)\n"
        "\tarm64_icache_check_cpu_ctr();\n"
        "#endif\n",
        "arm_init.c arm_init_cpu icache check",
    )
    text = replace_once(
        text,
        "#if __arm64__\n"
        "\twfe_timeout_init();\n"
        "\tpmap_clear_user_ttb();\n"
        "\tflush_mmu_tlb();\n"
        "#endif\n",
        "#if __arm64__\n"
        "\twfe_timeout_init();\n"
        "\tpmap_clear_user_ttb();\n"
        "\tflush_core_tlb();\n"
        "#endif\n",
        "arm_init.c arm_init_idle_cpu flush_core_tlb",
    )
    return text.encode("utf-8")


def patch_caches_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "#include <arm/misc_protos.h>\n",
        "#include <arm/misc_protos.h>\n"
        "#if defined(__arm64__)\n"
        "#include <arm64/proc_reg.h>\n"
        "#include <os/atomic_private.h>\n"
        "\n"
        "/* 0 = unprobed, 1 = all probed CPUs PIPT with IminLine >= (1<<MMU_I_CLINE), -1 = non-PIPT sticky. */\n"
        "int32_t arm64_icache_pipt_state = 0;\n"
        "\n"
        "void\n"
        "arm64_icache_check_cpu_ctr(void)\n"
        "{\n"
        "\tuint64_t ctr = __builtin_arm_rsr64(\"CTR_EL0\");\n"
        "\tuint32_t iminline = 4u << (ctr & 0xFu);\n"
        "\tif ((ctr & CTR_EL0_L1Ip_MASK) == CTR_EL0_L1Ip_PIPT && iminline >= (1u << MMU_I_CLINE)) {\n"
        "\t\t(void)os_atomic_cmpxchg(&arm64_icache_pipt_state, 0, 1, release);\n"
        "\t} else {\n"
        "\t\tos_atomic_store(&arm64_icache_pipt_state, -1, release);\n"
        "\t\tInvalidatePoU_Icache();\n"
        "\t}\n"
        "}\n"
        "#endif\n",
        "caches.c pipt state",
    )
    text = replace_once(
        text,
        "dcache_incoherent_io_flush64(\n"
        "\taddr64_t pa,\n"
        "\tunsigned int size,\n"
        "\tunsigned int remaining,\n"
        "\tunsigned int *res)\n"
        "{\n"
        "\tcpu_data_t *cpu_data_ptr = getCpuDatap();\n",
        "dcache_incoherent_io_flush64(\n"
        "\taddr64_t pa,\n"
        "\tunsigned int size,\n"
        "\tunsigned int remaining,\n"
        "\tunsigned int *res)\n"
        "{\n"
        "\tpmap_paddr_t paddr = CAST_DOWN(pmap_paddr_t, pa);\n"
        "\tcpu_data_t *cpu_data_ptr = getCpuDatap();\n"
        "\n"
        "\tif (size == 0) {\n"
        "\t\treturn;\n"
        "\t}\n"
        "\n"
        "\tif (isphysmem(paddr)) {\n"
        "\t\tunsigned int wimg_bits = pmap_cache_attributes((ppnum_t) (paddr >> PAGE_SHIFT));\n"
        "\t\tif ((wimg_bits == VM_WIMG_IO) || (wimg_bits == VM_WIMG_WCOMB) || (wimg_bits == VM_WIMG_RT)) {\n"
        "\t\t\tvm_size_t first_chunk = PAGE_SIZE - (paddr & PAGE_MASK);\n"
        "\t\t\tif (size <= first_chunk) {\n"
        "\t\t\t\treturn;\n"
        "\t\t\t}\n"
        "\t\t\tbool all_noncacheable = true;\n"
        "\t\t\tpmap_paddr_t scan = paddr + first_chunk;\n"
        "\t\t\tunsigned int rem = size - (unsigned int)first_chunk;\n"
        "\t\t\twhile (rem > 0) {\n"
        "\t\t\t\tif (!isphysmem(scan)) {\n"
        "\t\t\t\t\tall_noncacheable = false;\n"
        "\t\t\t\t\tbreak;\n"
        "\t\t\t\t}\n"
        "\t\t\t\tunsigned int w = pmap_cache_attributes((ppnum_t) (scan >> PAGE_SHIFT));\n"
        "\t\t\t\tif ((w != VM_WIMG_IO) && (w != VM_WIMG_WCOMB) && (w != VM_WIMG_RT)) {\n"
        "\t\t\t\t\tall_noncacheable = false;\n"
        "\t\t\t\t\tbreak;\n"
        "\t\t\t\t}\n"
        "\t\t\t\tunsigned int step = (rem > PAGE_SIZE) ? PAGE_SIZE : rem;\n"
        "\t\t\t\tscan += step;\n"
        "\t\t\t\trem -= step;\n"
        "\t\t\t}\n"
        "\t\t\tif (all_noncacheable) {\n"
        "\t\t\t\treturn;\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t}\n",
        "caches.c WIMG early-out",
    )
    text = replace_once(
        text,
        "\t\tvm_offset_t     vaddr;\n"
        "\t\tpmap_paddr_t    paddr = CAST_DOWN(pmap_paddr_t, pa);\n"
        "\t\tvm_size_t       count;\n",
        "\t\tvm_offset_t     vaddr;\n"
        "\t\tvm_size_t       count;\n",
        "caches.c remove dup paddr",
    )
    return text.encode("utf-8")


def patch_caches_asm_s(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "LEXT(InvalidatePoU_Icache)\n"
        "LEXT(invalidate_mmu_icache)\n"
        "\tdsb\t\tsy\n"
        "\tic\t\tialluis\t\t\t\t\t\t\t\t// Invalidate icache\n"
        "\tdsb\t\tsy\n"
        "\tisb\t\tsy\n"
        "\tret\n",
        "LEXT(InvalidatePoU_Icache)\n"
        "LEXT(invalidate_mmu_icache)\n"
        "\tdsb\t\tish\n"
        "\tic\t\tialluis\t\t\t\t\t\t\t\t// Invalidate icache\n"
        "\tdsb\t\tish\n"
        "\tisb\t\tsy\n"
        "\tret\n",
        "caches_asm.s InvalidatePoU_Icache",
    )
    text = replace_once(
        text,
        "LEXT(InvalidatePoU_IcacheRegion)\n"
        "\tARM64_STACK_PROLOG\n"
        "\tPUSH_FRAME\n"
        "\tbl\t\tEXT(CleanPoU_DcacheRegion)\n"
        "#if __ARM_IC_NOALIAS_ICACHE__\n"
        "\tmov\t\tx9, #((1<<MMU_I_CLINE)-1) \n"
        "\tand\t\tx2, x0, x9\n"
        "\tbic\t\tx0, x0, x9\t\t\t\t\t\t\t// Cached aligned\n"
        "\tadd\t\tx1, x1, x2\n"
        "\tsub\t\tx1, x1, #1\n"
        "\tlsr\t\tx1, x1, #MMU_I_CLINE\t\t\t\t\t// Set cache line counter\n"
        "L_ipui_loop:\n"
        "\tic\t\tivau, x0\t\t\t\t\t\t\t// Invalidate icache line\n"
        "\tadd\t\tx0, x0, #1<<MMU_I_CLINE\t\t\t\t// Get next cache aligned addr\n"
        "\tsubs\tx1, x1, #1\t\t\t\t\t\t\t// Decrementer cache line counter\n"
        "\tb.pl\tL_ipui_loop\t\t\t\t\t\t\t// Loop in counter not null\n"
        "\tdsb\t\tsy\n"
        "\tisb\t\tsy\n"
        "#else\n"
        "\tbl\t\tEXT(InvalidatePoU_Icache)\n"
        "#endif\n"
        "\tPOP_FRAME\n"
        "\tARM64_STACK_EPILOG\n",
        "LEXT(InvalidatePoU_IcacheRegion)\n"
        "\tARM64_STACK_PROLOG\n"
        "\tPUSH_FRAME\n"
        "\tcbz\t\tx1, L_ipui_done\n"
        "\tbl\t\tEXT(CleanPoU_DcacheRegion)\n"
        "#if !__ARM_IC_NOALIAS_ICACHE__\n"
        "\tadrp\tx9, EXT(arm64_icache_pipt_state)@page\n"
        "\tldr\t\tw9, [x9, EXT(arm64_icache_pipt_state)@pageoff]\n"
        "\tcmp\t\tw9, #1\n"
        "\tb.ne\tL_ipui_ialluis\n"
        "#endif\n"
        "\tmov\t\tx9, #((1<<MMU_I_CLINE)-1) \n"
        "\tand\t\tx2, x0, x9\n"
        "\tbic\t\tx0, x0, x9\t\t\t\t\t\t\t// Cached aligned\n"
        "\tadd\t\tx1, x1, x2\n"
        "\tsub\t\tx1, x1, #1\n"
        "\tlsr\t\tx1, x1, #MMU_I_CLINE\t\t\t\t\t// Set cache line counter\n"
        "L_ipui_loop:\n"
        "\tic\t\tivau, x0\t\t\t\t\t\t\t// Invalidate icache line\n"
        "\tadd\t\tx0, x0, #1<<MMU_I_CLINE\t\t\t\t// Get next cache aligned addr\n"
        "\tsubs\tx1, x1, #1\t\t\t\t\t\t\t// Decrementer cache line counter\n"
        "\tb.pl\tL_ipui_loop\t\t\t\t\t\t\t// Loop in counter not null\n"
        "\tdsb\t\tish\n"
        "\tisb\t\tsy\n"
        "#if !__ARM_IC_NOALIAS_ICACHE__\n"
        "\tb\t\tL_ipui_done\n"
        "L_ipui_ialluis:\n"
        "\tic\t\tialluis\n"
        "\tdsb\t\tish\n"
        "\tisb\t\tsy\n"
        "#endif\n"
        "L_ipui_done:\n"
        "\tPOP_FRAME\n"
        "\tARM64_STACK_EPILOG\n",
        "caches_asm.s InvalidatePoU_IcacheRegion",
    )
    text = replace_once(
        text,
        "LEXT(CleanPoU_DcacheRegion)\n"
        "#if defined(APPLE_ARM64_ARCH_FAMILY)\n"
        "\t/* \"Fully Coherent.\" */\n"
        "#else /* !defined(APPLE_ARM64_ARCH_FAMILY) */\n"
        "\tmov\t\tx9, #((1<<MMU_CLINE)-1)\n"
        "\tand\t\tx2, x0, x9\n"
        "\tbic\t\tx3, x0, x9\t\t\t\t\t\t\t// Cached aligned\n"
        "\tadd\t\tx4, x1, x2\n"
        "\tsub\t\tx4, x4, #1\n"
        "\tlsr\t\tx4, x4, #MMU_CLINE\t\t\t\t\t// Set cache line counter\n"
        "\tdmb\t\tsy\n"
        "L_cpudr_loop:\n"
        "\tdc\t\tcvau, x3\t\t\t\t\t\t\t// Clean dcache line to PoU \n"
        "\tadd\t\tx3, x3, #(1<<MMU_CLINE)\t\t\t\t// Get next cache aligned addr\n"
        "\tsubs\tx4, x4, #1\t\t\t\t\t\t\t// Decrementer cache line counter\n"
        "\tb.pl\tL_cpudr_loop\t\t\t\t\t\t// Loop in counter not null\n"
        "#endif /* defined(APPLE_ARM64_ARCH_FAMILY) */\n"
        "\tdsb\t\tsy\n"
        "\tret\n",
        "LEXT(CleanPoU_DcacheRegion)\n"
        "#if defined(APPLE_ARM64_ARCH_FAMILY)\n"
        "\t/* \"Fully Coherent.\" */\n"
        "\tdsb\t\tsy\n"
        "#else /* !defined(APPLE_ARM64_ARCH_FAMILY) */\n"
        "\tcbz\t\tx1, L_cpudr_done\n"
        "\tmov\t\tx9, #((1<<MMU_CLINE)-1)\n"
        "\tand\t\tx2, x0, x9\n"
        "\tbic\t\tx3, x0, x9\t\t\t\t\t\t\t// Cached aligned\n"
        "\tadd\t\tx4, x1, x2\n"
        "\tsub\t\tx4, x4, #1\n"
        "\tlsr\t\tx4, x4, #MMU_CLINE\t\t\t\t\t// Set cache line counter\n"
        "\tdmb\t\tish\n"
        "L_cpudr_loop:\n"
        "\tdc\t\tcvau, x3\t\t\t\t\t\t\t// Clean dcache line to PoU \n"
        "\tadd\t\tx3, x3, #(1<<MMU_CLINE)\t\t\t\t// Get next cache aligned addr\n"
        "\tsubs\tx4, x4, #1\t\t\t\t\t\t\t// Decrementer cache line counter\n"
        "\tb.pl\tL_cpudr_loop\t\t\t\t\t\t// Loop in counter not null\n"
        "L_cpudr_done:\n"
        "\tdsb\t\tish\n"
        "#endif /* defined(APPLE_ARM64_ARCH_FAMILY) */\n"
        "\tret\n",
        "caches_asm.s CleanPoU_DcacheRegion",
    )
    return text.encode("utf-8")


def patch_rtclock_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "\tif (((cdp->rtcPop < current_time) ||\n"
        "\t    (cdp->rtcPop - current_time) < cdp->cpu_idle_latency)) {\n"
        "\t\treturn FALSE;\n"
        "\t}\n",
        "\tif (((cdp->rtcPop < current_time) ||\n"
        "\t    (cdp->rtcPop - current_time) < cdp->cpu_idle_latency)) {\n"
        "\t\treturn FALSE;\n"
        "\t}\n"
        "\n"
        "\tif (cdp->cpu_idle_latency == 0x0ULL) {\n"
        "\t\treturn TRUE;\n"
        "\t}\n",
        "rtclock.c SetIdlePop",
    )
    text = replace_once(
        text,
        "\tcdp = getCpuDatap();\n"
        "\tcdp->cpu_idle_pop = 0x0ULL;\n",
        "\tcdp = getCpuDatap();\n"
        "\tif (wfi && cdp->cpu_idle_pop == 0x0ULL) {\n"
        "\t\treturn;\n"
        "\t}\n"
        "\tcdp->cpu_idle_pop = 0x0ULL;\n",
        "rtclock.c ClearIdlePop",
    )
    return text.encode("utf-8")


# ----------------------------------------------------------------------
# 1D. PR #348: arm64-ui-critical-tg-ageout + EldenSchedClutchPolicy.h
# ----------------------------------------------------------------------
def patch_thread_group_h(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    return replace_once(
        text,
        "void            thread_group_set_name(struct thread_group *tg, const char *name);\n",
        "void            thread_group_set_name(struct thread_group *tg, const char *name);\n"
        "void            thread_group_mark_ui_critical(struct thread_group *tg);\n",
        "thread_group.h mark_ui_critical decl",
    ).encode("utf-8")


def patch_thread_group_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    return replace_once(
        text,
        "#endif /* defined(__LP64__) */\n"
        "\t}\n"
        "\tthread_group_release(tg);\n"
        "}\n",
        "#endif /* defined(__LP64__) */\n"
        "\t\tif (strcmp(name, \"WindowServer\") == 0 || strcmp(name, \"com.apple.WindowServer\") == 0 ||\n"
        "\t\t    strcmp(name, \"backboardd\") == 0 || strcmp(name, \"com.apple.backboardd\") == 0 ||\n"
        "\t\t    strcmp(name, \"SpringBoard\") == 0 || strcmp(name, \"com.apple.SpringBoard\") == 0) {\n"
        "\t\t\tthread_group_mark_ui_critical(tg);\n"
        "\t\t}\n"
        "\t}\n"
        "\tthread_group_release(tg);\n"
        "}\n"
        "\n"
        "void\n"
        "thread_group_mark_ui_critical(struct thread_group *tg)\n"
        "{\n"
        "\tif (tg == NULL || tg == tg_system) {\n"
        "\t\treturn;\n"
        "\t}\n"
        "\tthread_group_flags_update_lock();\n"
        "\tuint32_t add = THREAD_GROUP_FLAGS_STRICT_TIMERS;\n"
        "\tif ((tg->tg_flags & THREAD_GROUP_EXCLUSIVE_FLAGS_MASK) == THREAD_GROUP_FLAGS_DEFAULT) {\n"
        "\t\tadd |= THREAD_GROUP_FLAGS_CRITICAL;\n"
        "\t}\n"
        "\tif ((tg->tg_flags & add) != add) {\n"
        "\t\t__kdebug_only uint64_t old_flags = tg->tg_flags;\n"
        "\t\ttg->tg_flags |= add;\n"
        "\t\tassert(thread_group_valid_flags(tg->tg_flags));\n"
        "\t\tmachine_thread_group_flags_update(tg, tg->tg_flags);\n"
        "\t\tKDBG(MACHDBG_CODE(DBG_MACH_THREAD_GROUP, MACH_THREAD_GROUP_FLAGS),\n"
        "\t\t    tg->tg_id, tg->tg_flags, old_flags);\n"
        "\t}\n"
        "\tthread_group_flags_update_unlock();\n"
        "}\n",
        "thread_group.c mark_ui_critical",
    ).encode("utf-8")


def patch_work_interval_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "\t\ttg = thread_group_create_and_retain(THREAD_GROUP_FLAGS_DEFAULT);\n",
        "\t\tuint32_t default_tg_flags = THREAD_GROUP_FLAGS_DEFAULT;\n"
        "\t\tconst uint32_t wi_type = create_flags & WORK_INTERVAL_TYPE_MASK;\n"
        "\t\tif (wi_type == WORK_INTERVAL_TYPE_CA_RENDER_SERVER ||\n"
        "\t\t    wi_type == WORK_INTERVAL_TYPE_FRAME_COMPOSITOR) {\n"
        "\t\t\tdefault_tg_flags = THREAD_GROUP_FLAGS_CRITICAL | THREAD_GROUP_FLAGS_STRICT_TIMERS;\n"
        "\t\t} else {\n"
        "\t\t\tstruct thread_group *home_group = thread_group_get_home_group(thread);\n"
        "\t\t\tif (home_group != NULL) {\n"
        "\t\t\t\tdefault_tg_flags = thread_group_get_flags(home_group) &\n"
        "\t\t\t\t    (THREAD_GROUP_FLAGS_CRITICAL | THREAD_GROUP_FLAGS_STRICT_TIMERS);\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\n"
        "\t\ttg = thread_group_create_and_retain(default_tg_flags);\n",
        "work_interval.c create",
    )
    text = replace_once(
        text,
        "\t\tif (!wc_avail) {\n"
        "\t\t\ttg_flags = THREAD_GROUP_FLAGS_DEFAULT;\n"
        "\t\t} else {",
        "\t\tif (!wc_avail) {\n"
        "\t\t\tconst uint32_t wi_type = work_interval->wi_create_flags & WORK_INTERVAL_TYPE_MASK;\n"
        "\t\t\tif (wi_type == WORK_INTERVAL_TYPE_CA_RENDER_SERVER ||\n"
        "\t\t\t    wi_type == WORK_INTERVAL_TYPE_FRAME_COMPOSITOR) {\n"
        "\t\t\t\ttg_flags = THREAD_GROUP_FLAGS_CRITICAL | THREAD_GROUP_FLAGS_STRICT_TIMERS;\n"
        "\t\t\t} else {\n"
        "\t\t\t\tstruct thread_group *home_group = thread_group_get_home_group(current_thread());\n"
        "\t\t\t\ttg_flags = home_group != NULL ? (thread_group_get_flags(home_group) &\n"
        "\t\t\t\t    (THREAD_GROUP_FLAGS_CRITICAL | THREAD_GROUP_FLAGS_STRICT_TIMERS))\n"
        "\t\t\t\t    : THREAD_GROUP_FLAGS_DEFAULT;\n"
        "\t\t\t}\n"
        "\t\t} else {",
        "work_interval.c set_workload_id",
    )
    return text.encode("utf-8")


def patch_sched_clutch_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "#include <sys/kdebug.h>\n",
        "#include <sys/kdebug.h>\n#include \"EldenSchedClutchPolicy.h\"\n",
        "sched_clutch.c include EldenSchedClutchPolicy.h",
    )
    text = replace_once(
        text,
        "static void sched_clutch_thread_remove(sched_clutch_root_t, thread_t, uint64_t, sched_clutch_bucket_options_t);\n",
        "static void sched_clutch_thread_remove_internal(sched_clutch_root_t, thread_t, uint64_t, sched_clutch_bucket_options_t, bool);\n"
        "static void sched_clutch_thread_remove(sched_clutch_root_t, thread_t, uint64_t, sched_clutch_bucket_options_t);\n",
        "sched_clutch.c remove_internal proto",
    )
    # Replace sched_clutch_bucket_group_cpu_pending_adjust with pair-shift + UI-critical floor + clamp helpers
    old_pending_adjust = """static inline uint64_t
sched_clutch_bucket_group_cpu_pending_adjust(
\tuint64_t cpu_used,
\tuint64_t cpu_blocked,
\tuint8_t pending_intervals)
{
\tuint64_t cpu_used_adjusted = 0;
\tif (cpu_blocked < cpu_used) {
\t\tcpu_used_adjusted = (sched_clutch_bucket_group_interactive_pri * cpu_blocked * cpu_used);
\t\tcpu_used_adjusted = cpu_used_adjusted / ((sched_clutch_bucket_group_interactive_pri * cpu_blocked) + (cpu_used * pending_intervals));
\t} else {
\t\tuint64_t adjust_factor = (cpu_blocked * pending_intervals) / sched_clutch_bucket_group_interactive_pri;
\t\tcpu_used_adjusted = (adjust_factor > cpu_used) ? 0 : (cpu_used - adjust_factor);
\t}
\treturn cpu_used_adjusted;
}"""
    new_pending_helpers = """static inline uint8_t
sched_clutch_ui_critical_interactivity_floor(
\tuint32_t tg_flags,
\tsched_bucket_t bucket,
\tuint8_t score)
{
\tconst bool tg_critical = (tg_flags & THREAD_GROUP_FLAGS_CRITICAL) != 0u;
\tif (!tg_critical || bucket > TH_BUCKET_SHARE_DF) {
\t\treturn score;
\t}
\tEldenClutchBucket eb = EldenBucketDF;
\tif (bucket == TH_BUCKET_SHARE_FG) {
\t\teb = EldenBucketFG;
\t} else if (bucket == TH_BUCKET_SHARE_IN) {
\t\teb = EldenBucketIN;
\t}
\tuint32_t policy_floor = elden_sched_clutch_apply_critical_floor(eb, tg_critical, (uint32_t)score);
\tuint32_t floor = policy_floor;
\tif (bucket == TH_BUCKET_SHARE_FG || bucket == TH_BUCKET_SHARE_IN) {
\t\tconst uint32_t max_score = (uint32_t)sched_clutch_bucket_group_interactive_pri * 2u;
\t\tif (max_score > floor) {
\t\t\tfloor = max_score;
\t\t}
\t} else if (bucket == TH_BUCKET_SHARE_DF) {
\t\tif ((uint32_t)sched_clutch_bucket_group_interactive_pri > floor) {
\t\t\tfloor = (uint32_t)sched_clutch_bucket_group_interactive_pri;
\t\t}
\t}
\tif (floor > UINT8_MAX) {
\t\tfloor = UINT8_MAX;
\t}
\treturn score < (uint8_t)floor ? (uint8_t)floor : score;
}

static inline uint8_t
sched_clutch_pending_intervals_clamped(uint64_t pending_delta, uint64_t interactivity_delta)
{
\tif (interactivity_delta == 0 || pending_delta < interactivity_delta) {
\t\treturn 0;
\t}
\tuint64_t intervals = pending_delta / interactivity_delta;
\treturn intervals > UINT8_MAX ? UINT8_MAX : (uint8_t)intervals;
}

static inline uint8_t
sched_clutch_score_from_pair(uint64_t cpu_used, uint64_t cpu_blocked, uint8_t interactive_pri, uint8_t fallback_score)
{
\tif (cpu_blocked == 0 && cpu_used == 0) {
\t\treturn fallback_score;
\t}
\tif (interactive_pri == 0) {
\t\treturn 0;
\t}
\tuint64_t limit = UINT64_MAX / interactive_pri;
\twhile (cpu_used > limit || cpu_blocked > limit) {
\t\tcpu_used >>= 1;
\t\tcpu_blocked >>= 1;
\t}
\tif (cpu_blocked > cpu_used) {
\t\treturn (uint8_t)(interactive_pri + (((uint64_t)interactive_pri * (cpu_blocked - cpu_used)) / cpu_blocked));
\t}
\treturn (uint8_t)(((uint64_t)interactive_pri * cpu_blocked) / cpu_used);
}

static inline void
sched_clutch_bucket_group_cpu_pending_adjust_pair(
\tuint64_t *cpu_used,
\tuint64_t *cpu_blocked,
\tuint8_t pending_intervals,
\tuint8_t interactive_pri,
\tuint8_t fallback_score,
\tuint64_t min_window)
{
\tif (pending_intervals == 0 || interactive_pri == 0) {
\t\treturn;
\t}
\tuint64_t used = *cpu_used;
\tuint64_t blocked = *cpu_blocked;
\tuint32_t max_score = (uint32_t)interactive_pri * 2u;
\tuint32_t cur = sched_clutch_score_from_pair(used, blocked, interactive_pri, fallback_score);
\tif (cur > max_score) {
\t\tcur = max_score;
\t}
\tuint32_t target = cur + (uint32_t)pending_intervals;
\tif (target > max_score) {
\t\ttarget = max_score;
\t}
\tuint64_t total = used + blocked;
\tif (total < used) {
\t\ttotal = UINT64_MAX;
\t}
\tif (total < min_window) {
\t\ttotal = min_window;
\t}
\tuint64_t max_total = UINT64_MAX / interactive_pri;
\tif (total > max_total) {
\t\ttotal = max_total;
\t}
\tif (total == 0) {
\t\treturn;
\t}
\tuint64_t m = interactive_pri;
\tif (target <= m) {
\t\tuint64_t denom = m + target;
\t\tuint64_t q = total / denom;
\t\tuint64_t r = total % denom;
\t\tuint64_t new_blocked = q * target + (r * target + denom - 1u) / denom;
\t\tif (new_blocked > total) {
\t\t\tnew_blocked = total;
\t\t}
\t\t*cpu_blocked = new_blocked;
\t\t*cpu_used = total - new_blocked;
\t} else {
\t\tuint64_t rem = max_score - target;
\t\tuint64_t denom = m + rem;
\t\tuint64_t q = total / denom;
\t\tuint64_t r = total % denom;
\t\tuint64_t new_used = q * rem + (r * rem) / denom;
\t\t*cpu_used = new_used;
\t\t*cpu_blocked = total - new_used;
\t}
}"""
    text = replace_once(text, old_pending_adjust, new_pending_helpers, "sched_clutch.c pending_adjust_pair")
    text = replace_once(
        text,
        "\tsched_clutch_bucket_cpu_data_t old_cpu_data = {};\n"
        "\tsched_clutch_bucket_cpu_data_t new_cpu_data = {};\n"
        "\tos_atomic_rmw_loop(&clutch_bucket_group->scbg_cpu_data.scbcd_cpu_data_packed,",
        "\tsched_clutch_bucket_cpu_data_t old_cpu_data = {};\n"
        "\tsched_clutch_bucket_cpu_data_t new_cpu_data = {};\n"
        "\tuint8_t old_score = (uint8_t)os_atomic_load(&clutch_bucket_group->scbg_interactivity_data.scct_count, relaxed);\n"
        "\tuint64_t min_window = sched_clutch_bucket_group_adjust_threshold / SCHED_CLUTCH_BUCKET_GROUP_ADJUST_RATIO;\n"
        "\tos_atomic_rmw_loop(&clutch_bucket_group->scbg_cpu_data.scbcd_cpu_data_packed,",
        "sched_clutch.c cpu_adjust vars",
    )
    text = replace_once(
        text,
        "\t\tcpu_used = (clutch_cpu_data_t)sched_clutch_bucket_group_cpu_pending_adjust(cpu_used, cpu_blocked, pending_intervals);\n",
        "\t\tsched_clutch_bucket_group_cpu_pending_adjust_pair(&cpu_used, &cpu_blocked, pending_intervals,\n"
        "\t\t    sched_clutch_bucket_group_interactive_pri, old_score, min_window);\n",
        "sched_clutch.c cpu_adjust call",
    )
    # Both CONFIG_SCHED_EDGE and !CONFIG_SCHED_EDGE: cap bucket_load via EldenSchedClutchPolicy.h (<= 16 on 8-core)
    old_load = "\tint bucket_load = sched_clutch_global_bucket_load_get(clutch_bucket_group->scbg_bucket);"
    new_load = (
        "\tint bucket_load = sched_clutch_global_bucket_load_get(clutch_bucket_group->scbg_bucket);\n"
        "\tif (bucket_load > 0) {\n"
        "\t\tbucket_load = (int)elden_sched_clutch_capped_load((uint32_t)bucket_load, ELDEN_SM8750_CPU_COUNT);\n"
        "\t}"
    )
    assert text.count(old_load) == 2, f"Expected 2 bucket_load sites, found {text.count(old_load)}"
    text = text.replace(old_load, new_load)

    # Clamp pending_ageout shift in EDGE and non-EDGE branches
    text = replace_once(
        text,
        "\t\tcpu_usage_shift = (pending_delta / interactivity_delta);\n"
        "\t\tnew_pending_data.scct_timestamp = old_pending_ts + (cpu_usage_shift * interactivity_delta);\n",
        "\t\tuint64_t shifts = pending_delta / interactivity_delta;\n"
        "\t\tcpu_usage_shift = sched_clutch_pending_intervals_clamped(pending_delta, interactivity_delta);\n"
        "\t\tnew_pending_data.scct_timestamp = old_pending_ts + (shifts * interactivity_delta);\n",
        "sched_clutch.c edge pending_ageout clamp",
    )
    text = replace_once(
        text,
        "\tuint8_t cpu_usage_shift = (pending_delta / interactivity_delta);\n"
        "\tclutch_bucket_group->scbg_pending_data.scct_timestamp = old_pending_ts + (cpu_usage_shift * interactivity_delta);\n",
        "\tuint64_t shifts = pending_delta / interactivity_delta;\n"
        "\tuint8_t cpu_usage_shift = sched_clutch_pending_intervals_clamped(pending_delta, interactivity_delta);\n"
        "\tclutch_bucket_group->scbg_pending_data.scct_timestamp = old_pending_ts + (shifts * interactivity_delta);\n",
        "sched_clutch.c non-edge pending_ageout clamp",
    )

    # thr_count_dec(clutch_bucket_group, timestamp, advance_pending_ts) in EDGE and non-EDGE
    text = replace_once(
        text,
        "static void\n"
        "sched_clutch_bucket_group_thr_count_dec(\n"
        "\tsched_clutch_bucket_group_t clutch_bucket_group,\n"
        "\tuint64_t timestamp)\n"
        "{\n"
        "\tsched_clutch_counter_time_t old_pending_data;\n"
        "\tsched_clutch_counter_time_t new_pending_data;\n"
        "\tos_atomic_rmw_loop(&clutch_bucket_group->scbg_pending_data.scct_packed, old_pending_data.scct_packed, new_pending_data.scct_packed, relaxed, {\n"
        "\t\tnew_pending_data.scct_count = old_pending_data.scct_count - 1;\n"
        "\t\tif (new_pending_data.scct_count == 0) {\n"
        "\t\t        new_pending_data.scct_timestamp = SCHED_CLUTCH_BUCKET_GROUP_PENDING_INVALID;\n"
        "\t\t} else {\n"
        "\t\t        new_pending_data.scct_timestamp = timestamp;\n"
        "\t\t}\n"
        "\t});\n"
        "}\n",
        "static void\n"
        "sched_clutch_bucket_group_thr_count_dec(\n"
        "\tsched_clutch_bucket_group_t clutch_bucket_group,\n"
        "\tuint64_t timestamp,\n"
        "\tbool advance_pending_ts)\n"
        "{\n"
        "\tsched_clutch_counter_time_t old_pending_data;\n"
        "\tsched_clutch_counter_time_t new_pending_data;\n"
        "\tos_atomic_rmw_loop(&clutch_bucket_group->scbg_pending_data.scct_packed, old_pending_data.scct_packed, new_pending_data.scct_packed, relaxed, {\n"
        "\t\tnew_pending_data.scct_count = old_pending_data.scct_count - 1;\n"
        "\t\tif (new_pending_data.scct_count == 0) {\n"
        "\t\t        new_pending_data.scct_timestamp = SCHED_CLUTCH_BUCKET_GROUP_PENDING_INVALID;\n"
        "\t\t} else if (advance_pending_ts) {\n"
        "\t\t        new_pending_data.scct_timestamp = timestamp;\n"
        "\t\t} else {\n"
        "\t\t        new_pending_data.scct_timestamp = old_pending_data.scct_timestamp;\n"
        "\t\t}\n"
        "\t});\n"
        "}\n",
        "sched_clutch.c edge thr_count_dec",
    )
    text = replace_once(
        text,
        "static void\n"
        "sched_clutch_bucket_group_thr_count_dec(\n"
        "\tsched_clutch_bucket_group_t clutch_bucket_group,\n"
        "\tuint64_t timestamp)\n"
        "{\n"
        "\tsched_clutch_hierarchy_locked_assert(&pset0.pset_clutch_root);\n"
        "\tclutch_bucket_group->scbg_pending_data.scct_count--;\n"
        "\tif (clutch_bucket_group->scbg_pending_data.scct_count == 0) {\n"
        "\t\tclutch_bucket_group->scbg_pending_data.scct_timestamp = SCHED_CLUTCH_BUCKET_GROUP_PENDING_INVALID;\n"
        "\t} else {\n"
        "\t\tclutch_bucket_group->scbg_pending_data.scct_timestamp = timestamp;\n"
        "\t}\n"
        "}\n",
        "static void\n"
        "sched_clutch_bucket_group_thr_count_dec(\n"
        "\tsched_clutch_bucket_group_t clutch_bucket_group,\n"
        "\tuint64_t timestamp,\n"
        "\tbool advance_pending_ts)\n"
        "{\n"
        "\tsched_clutch_hierarchy_locked_assert(&pset0.pset_clutch_root);\n"
        "\tclutch_bucket_group->scbg_pending_data.scct_count--;\n"
        "\tif (clutch_bucket_group->scbg_pending_data.scct_count == 0) {\n"
        "\t\tclutch_bucket_group->scbg_pending_data.scct_timestamp = SCHED_CLUTCH_BUCKET_GROUP_PENDING_INVALID;\n"
        "\t} else if (advance_pending_ts) {\n"
        "\t\tclutch_bucket_group->scbg_pending_data.scct_timestamp = timestamp;\n"
        "\t}\n"
        "}\n",
        "sched_clutch.c non-edge thr_count_dec",
    )

    # Apply UI critical interactivity floor in BOTH EDGE and non-EDGE interactivity_score_calculate
    old_calc_edge = (
        "\tuint8_t interactivity_score = sched_clutch_interactivity_from_cpu_data(clutch_bucket_group);\n"
        "\tsched_clutch_counter_time_t old_interactivity_data;\n"
    )
    new_calc_edge = (
        "\tuint8_t interactivity_score = sched_clutch_interactivity_from_cpu_data(clutch_bucket_group);\n"
        "\tstruct thread_group *tg = clutch_bucket_group->scbg_clutch != NULL ? clutch_bucket_group->scbg_clutch->sc_tg : NULL;\n"
        "\tuint32_t tg_flags = tg != NULL ? thread_group_get_flags(tg) : 0;\n"
        "\tinteractivity_score = sched_clutch_ui_critical_interactivity_floor(\n"
        "\t    tg_flags, clutch_bucket_group->scbg_bucket, interactivity_score);\n"
        "\tsched_clutch_counter_time_t old_interactivity_data;\n"
    )
    text = replace_once(text, old_calc_edge, new_calc_edge, "sched_clutch.c edge floor")
    text = replace_once(
        text,
        "\tuint8_t interactivity_score = sched_clutch_interactivity_from_cpu_data(clutch_bucket_group);\n"
        "\tif (timestamp > clutch_bucket_group->scbg_interactivity_data.scct_timestamp) {\n"
        "\t\tclutch_bucket_group->scbg_interactivity_data.scct_count = interactivity_score;\n"
        "\t\tclutch_bucket_group->scbg_interactivity_data.scct_timestamp = timestamp;\n"
        "\t\treturn interactivity_score;\n"
        "\t} else {\n"
        "\t\treturn (uint8_t)clutch_bucket_group->scbg_interactivity_data.scct_count;\n"
        "\t}\n",
        "\tuint8_t interactivity_score = sched_clutch_interactivity_from_cpu_data(clutch_bucket_group);\n"
        "\tstruct thread_group *tg = clutch_bucket_group->scbg_clutch != NULL ? clutch_bucket_group->scbg_clutch->sc_tg : NULL;\n"
        "\tuint32_t tg_flags = tg != NULL ? thread_group_get_flags(tg) : 0;\n"
        "\tinteractivity_score = sched_clutch_ui_critical_interactivity_floor(\n"
        "\t    tg_flags, clutch_bucket_group->scbg_bucket, interactivity_score);\n"
        "\tif (timestamp > clutch_bucket_group->scbg_interactivity_data.scct_timestamp) {\n"
        "\t\tclutch_bucket_group->scbg_interactivity_data.scct_count = interactivity_score;\n"
        "\t\tclutch_bucket_group->scbg_interactivity_data.scct_timestamp = timestamp;\n"
        "\t\treturn interactivity_score;\n"
        "\t} else {\n"
        "\t\treturn sched_clutch_ui_critical_interactivity_floor(\n"
        "\t\t    tg_flags, clutch_bucket_group->scbg_bucket, (uint8_t)clutch_bucket_group->scbg_interactivity_data.scct_count);\n"
        "\t}\n",
        "sched_clutch.c non-edge floor",
    )

    # sched_clutch_thread_remove -> sched_clutch_thread_remove_internal(..., dispatched)
    text = replace_once(
        text,
        "static void\n"
        "sched_clutch_thread_remove(\n"
        "\tsched_clutch_root_t root_clutch,\n"
        "\tthread_t thread,\n"
        "\tuint64_t current_timestamp,\n"
        "\tsched_clutch_bucket_options_t options)\n"
        "{\n",
        "static void\n"
        "sched_clutch_thread_remove(\n"
        "\tsched_clutch_root_t root_clutch,\n"
        "\tthread_t thread,\n"
        "\tuint64_t current_timestamp,\n"
        "\tsched_clutch_bucket_options_t options)\n"
        "{\n"
        "\tsched_clutch_thread_remove_internal(root_clutch, thread, current_timestamp, options, true);\n"
        "}\n"
        "\n"
        "static void\n"
        "sched_clutch_thread_remove_internal(\n"
        "\tsched_clutch_root_t root_clutch,\n"
        "\tthread_t thread,\n"
        "\tuint64_t current_timestamp,\n"
        "\tsched_clutch_bucket_options_t options,\n"
        "\tbool dispatched)\n"
        "{\n",
        "sched_clutch.c remove_internal def",
    )
    text = replace_once(
        text,
        "\tsched_clutch_bucket_group_thr_count_dec(clutch_bucket->scb_group, current_timestamp);\n",
        "\tsched_clutch_bucket_group_thr_count_dec(clutch_bucket->scb_group, current_timestamp, dispatched);\n",
        "sched_clutch.c thr_count_dec call",
    )
    text = replace_once(
        text,
        "\t\t\tsched_clutch_thread_remove(pset_clutch_root, thread, mach_absolute_time(), SCHED_CLUTCH_BUCKET_OPTIONS_NONE);\n",
        "\t\t\tsched_clutch_thread_remove_internal(pset_clutch_root, thread, mach_absolute_time(), SCHED_CLUTCH_BUCKET_OPTIONS_NONE, false);\n",
        "sched_clutch.c queue_remove non-dispatch",
    )
    text = replace_once(
        text,
        "\t\tsched_clutch_thread_remove(root_clutch, thread, current_timestamp, SCHED_CLUTCH_BUCKET_OPTIONS_NONE);\n",
        "\t\tsched_clutch_thread_remove_internal(root_clutch, thread, current_timestamp, SCHED_CLUTCH_BUCKET_OPTIONS_NONE, false);\n",
        "sched_clutch.c drain non-dispatch",
    )
    return text.encode("utf-8")


# ----------------------------------------------------------------------
# 2. cshash-native4k-parallel (bsd/kern/ubc_subr.c, preserving all 74 text-fixups)
# ----------------------------------------------------------------------
def patch_ubc_subr_c_parallel(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    text = replace_once(
        text,
        "#include <kern/thread.h>\n",
        "#include <kern/thread.h>\n"
        "#include <mach/thread_act.h>\n"
        "#include <machine/machine_routines.h>\n",
        "ubc_subr.c parallel headers",
    )
    old_fn = """__attribute__((noinline))
static int
cs_native4k_prepare(vnode_t vp, struct cs_blob *blob)
{
\tconst CS_CodeDirectory *cd = blob->csb_cd;
\tconst struct cs_hash *md = blob->csb_hashtype;
\tvm_offset_t storage = 0;
\tvm_size_t allocation = 0, count = 0;
\tuint8_t *buffer = NULL;
\tuint64_t limit, offset, chunk;
\tint error = EBADEXEC, ioflags;
\tkern_return_t kr;

\tif (blob->csb_hash_pageshift <= PAGE_SHIFT) {
\t\treturn 0;
\t}
\tif (PAGE_SHIFT != 12 || blob->csb_hash_pageshift != 14 || cd == NULL || md == NULL ||
\t    md->cs_size == 0 || md->cs_size > CS_HASH_MAX_SIZE ||
\t    md->cs_digest_size > CS_HASH_MAX_SIZE || blob->csb_base_offset < 0 ||
\t    (blob->csb_base_offset & PAGE_MASK) || blob->csb_hash_firstlevel_pageshift ||
\t    ((ntohl(cd->version) >= CS_SUPPORTSSCATTER) && ntohl(cd->scatterOffset))) {
\t\treturn ENOTSUP;
\t}
\tlimit = ntohl(cd->codeLimit);
\tif (!limit || ((ntohl(cd->version) >= CS_SUPPORTSCODELIMIT64) &&
\t    ntohll(cd->codeLimit64) && ntohll(cd->codeLimit64) != limit) ||
\t    ntohl(cd->nCodeSlots) != ((limit + 16383) >> 14)) {
\t\treturn ENOTSUP;
\t}
\tcount = (limit + PAGE_MASK) >> PAGE_SHIFT;
\tif (os_mul_overflow(count, (vm_size_t)md->cs_size, &allocation) ||
\t    round_page_overflow(allocation, &allocation)) {
\t\treturn EOVERFLOW;
\t}
\tkr = kmem_alloc(kernel_map, &storage, allocation,
\t    KMA_KOBJECT | KMA_DATA | KMA_ZERO, VM_KERN_MEMORY_SECURITY);
\tif (kr != KERN_SUCCESS) {
\t\treturn ENOMEM;
\t}
\tbuffer = kalloc_data(CS_NATIVE4K_CHUNK, Z_WAITOK);
\tif (buffer == NULL) {
\t\terror = ENOMEM;
\t\tgoto out;
\t}
\t/* Executables are faulted in right after their signature is added and stay cached. */
\tioflags = limit > CS_NATIVE4K_UNCACHED ? IO_NOCACHE : 0;
\tfor (chunk = 0; chunk < limit; chunk += CS_NATIVE4K_CHUNK) {
\t\tsize_t chunk_length = MIN((uint64_t)CS_NATIVE4K_CHUNK, limit - chunk);
\t\tint resid = 0;
\t\toff_t position;
\t\tif (os_add_overflow(blob->csb_base_offset, (off_t)chunk, &position)) {
\t\t\terror = EOVERFLOW;
\t\t\tgoto out;
\t\t}
\t\tconst uint64_t read_start = mach_absolute_time();
\t\terror = vn_rdwr(UIO_READ, vp, (caddr_t)buffer, (int)chunk_length, position,
\t\t    UIO_SYSSPACE, ioflags, vfs_context_ucred(vfs_context_current()),
\t\t    &resid, current_proc());
\t\tconst uint64_t hash_start = mach_absolute_time();
\t\tos_atomic_add(&cs_native4k_read_ticks, hash_start - read_start, relaxed);
\t\tos_atomic_add(&cs_native4k_bytes, (uint64_t)chunk_length, relaxed);
\t\tif (error || resid) {
\t\t\terror = error ? error : EIO;
\t\t\tgoto out;
\t\t}
\t\tfor (size_t block = 0; block < chunk_length; block += 16384) {
\t\t\tunion cs_hash_union ctx;
\t\t\tuint8_t digest[CS_HASH_MAX_SIZE];
\t\t\tconst uint8_t *expected;
\t\t\tconst uint8_t *data = buffer + block;
\t\t\tconst char *lower = blob->csb_mem_kaddr;
\t\t\tconst char *upper = lower + blob->csb_mem_size;
\t\t\tsize_t length = MIN((size_t)16384, chunk_length - block);
\t\t\toffset = chunk + block;
\t\t\texpected = hashes(cd, (uint32_t)(offset >> 14), md->cs_size, lower, upper);
\t\t\tif (expected == NULL) {
\t\t\t\terror = EBADEXEC;
\t\t\t\tgoto out;
\t\t\t}
\t\t\tmd->cs_init(&ctx);
\t\t\tmd->cs_update(&ctx, data, length);
\t\t\tmd->cs_final(digest, &ctx);
\t\t\tif (bcmp(expected, digest, md->cs_size)) {
\t\t\t\tos_atomic_inc(&cs_validate_page_bad_hash, relaxed);
\t\t\t\terror = EBADEXEC;
\t\t\t\tgoto out;
\t\t\t}
\t\t\tos_atomic_inc(&cs_native4k_full_blocks, relaxed);
\t\t\tfor (size_t sub = 0; sub < length; sub += PAGE_SIZE) {
\t\t\t\tsize_t bytes = MIN((size_t)PAGE_SIZE, length - sub);
\t\t\t\tvm_size_t index = (offset + sub) >> PAGE_SHIFT;
\t\t\t\tmd->cs_init(&ctx);
\t\t\t\tmd->cs_update(&ctx, data + sub, bytes);
\t\t\t\tmd->cs_final(digest, &ctx);
\t\t\t\tmemcpy((void *)(storage + index * md->cs_size), digest, md->cs_size);
\t\t\t}
\t\t}
\t\tos_atomic_add(&cs_native4k_hash_ticks, mach_absolute_time() - hash_start, relaxed);
\t}
\tkr = vm_map_protect(kernel_map, storage, storage + allocation, VM_PROT_READ, TRUE);"""
    new_fn = """struct cs_native4k_pass {
\tvnode_t                 vp;
\tstruct cs_blob          *blob;
\tconst CS_CodeDirectory  *cd;
\tconst struct cs_hash    *md;
\tvm_offset_t             storage;
\tuint64_t                limit;
\tint                     ioflags;
\tkauth_cred_t            cred;
\t_Atomic uint64_t        next;
\t_Atomic int             error;
\tlck_mtx_t               lock;
\tunsigned int            helpers;
};
static LCK_GRP_DECLARE(cs_native4k_pass_grp, "cs_native4k_pass");

static void
cs_native4k_pass_run(struct cs_native4k_pass *pass)
{
\tconst CS_CodeDirectory *cd = pass->cd;
\tconst struct cs_hash *md = pass->md;
\tconst struct cs_blob *blob = pass->blob;
\tuint8_t *buffer = kalloc_data(CS_NATIVE4K_CHUNK, Z_WAITOK);
\tint error = 0;

\tif (buffer == NULL) {
\t\terror = ENOMEM;
\t}
\twhile (error == 0 && os_atomic_load(&pass->error, relaxed) == 0) {
\t\tconst uint64_t chunk = os_atomic_add_orig(&pass->next, (uint64_t)CS_NATIVE4K_CHUNK, relaxed);
\t\tif (chunk >= pass->limit) {
\t\t\tbreak;
\t\t}
\t\tsize_t chunk_length = MIN((uint64_t)CS_NATIVE4K_CHUNK, pass->limit - chunk);
\t\tint resid = 0;
\t\toff_t position;
\t\tif (os_add_overflow(blob->csb_base_offset, (off_t)chunk, &position)) {
\t\t\terror = EOVERFLOW;
\t\t\tbreak;
\t\t}
\t\tconst uint64_t read_start = mach_absolute_time();
\t\terror = vn_rdwr(UIO_READ, pass->vp, (caddr_t)buffer, (int)chunk_length, position,
\t\t    UIO_SYSSPACE, pass->ioflags, pass->cred, &resid, current_proc());
\t\tconst uint64_t hash_start = mach_absolute_time();
\t\tos_atomic_add(&cs_native4k_read_ticks, hash_start - read_start, relaxed);
\t\tos_atomic_add(&cs_native4k_bytes, (uint64_t)chunk_length, relaxed);
\t\tif (error || resid) {
\t\t\terror = error ? error : EIO;
\t\t\tbreak;
\t\t}
\t\tfor (size_t block = 0; block < chunk_length && error == 0; block += 16384) {
\t\t\tunion cs_hash_union ctx;
\t\t\tuint8_t digest[CS_HASH_MAX_SIZE];
\t\t\tconst uint8_t *expected;
\t\t\tconst uint8_t *data = buffer + block;
\t\t\tconst char *lower = blob->csb_mem_kaddr;
\t\t\tconst char *upper = lower + blob->csb_mem_size;
\t\t\tsize_t length = MIN((size_t)16384, chunk_length - block);
\t\t\tconst uint64_t offset = chunk + block;
\t\t\texpected = hashes(cd, (uint32_t)(offset >> 14), md->cs_size, lower, upper);
\t\t\tif (expected == NULL) {
\t\t\t\terror = EBADEXEC;
\t\t\t\tbreak;
\t\t\t}
\t\t\tmd->cs_init(&ctx);
\t\t\tmd->cs_update(&ctx, data, length);
\t\t\tmd->cs_final(digest, &ctx);
\t\t\tif (bcmp(expected, digest, md->cs_size)) {
\t\t\t\tos_atomic_inc(&cs_validate_page_bad_hash, relaxed);
\t\t\t\terror = EBADEXEC;
\t\t\t\tbreak;
\t\t\t}
\t\t\tos_atomic_inc(&cs_native4k_full_blocks, relaxed);
\t\t\tfor (size_t sub = 0; sub < length; sub += PAGE_SIZE) {
\t\t\t\tsize_t bytes = MIN((size_t)PAGE_SIZE, length - sub);
\t\t\t\tvm_size_t index = (offset + sub) >> PAGE_SHIFT;
\t\t\t\tmd->cs_init(&ctx);
\t\t\t\tmd->cs_update(&ctx, data + sub, bytes);
\t\t\t\tmd->cs_final(digest, &ctx);
\t\t\t\tmemcpy((void *)(pass->storage + index * md->cs_size), digest, md->cs_size);
\t\t\t}
\t\t}
\t\tos_atomic_add(&cs_native4k_hash_ticks, mach_absolute_time() - hash_start, relaxed);
\t}
\tif (error != 0) {
\t\tint none = 0;
\t\t(void)os_atomic_cmpxchgv(&pass->error, 0, error, &none, relaxed);
\t}
\tif (buffer != NULL) {
\t\tkfree_data(buffer, CS_NATIVE4K_CHUNK);
\t}
}

static void
cs_native4k_pass_helper(void *parameter, __unused wait_result_t result)
{
\tstruct cs_native4k_pass *pass = parameter;

\tcs_native4k_pass_run(pass);
\tlck_mtx_lock(&pass->lock);
\tif (--pass->helpers == 0) {
\t\twakeup(&pass->helpers);
\t}
\tlck_mtx_unlock(&pass->lock);
\tthread_terminate(current_thread());
}

__attribute__((noinline))
static int
cs_native4k_prepare(vnode_t vp, struct cs_blob *blob)
{
\tconst CS_CodeDirectory *cd = blob->csb_cd;
\tconst struct cs_hash *md = blob->csb_hashtype;
\tvm_offset_t storage = 0;
\tvm_size_t allocation = 0, count = 0;
\tuint64_t limit;
\tint error = EBADEXEC;
\tkern_return_t kr;

\tif (blob->csb_hash_pageshift <= PAGE_SHIFT) {
\t\treturn 0;
\t}
\tif (PAGE_SHIFT != 12 || blob->csb_hash_pageshift != 14 || cd == NULL || md == NULL ||
\t    md->cs_size == 0 || md->cs_size > CS_HASH_MAX_SIZE ||
\t    md->cs_digest_size > CS_HASH_MAX_SIZE || blob->csb_base_offset < 0 ||
\t    (blob->csb_base_offset & PAGE_MASK) || blob->csb_hash_firstlevel_pageshift ||
\t    ((ntohl(cd->version) >= CS_SUPPORTSSCATTER) && ntohl(cd->scatterOffset))) {
\t\treturn ENOTSUP;
\t}
\tlimit = ntohl(cd->codeLimit);
\tif (!limit || ((ntohl(cd->version) >= CS_SUPPORTSCODELIMIT64) &&
\t    ntohll(cd->codeLimit64) && ntohll(cd->codeLimit64) != limit) ||
\t    ntohl(cd->nCodeSlots) != ((limit + 16383) >> 14)) {
\t\treturn ENOTSUP;
\t}
\tcount = (limit + PAGE_MASK) >> PAGE_SHIFT;
\tif (os_mul_overflow(count, (vm_size_t)md->cs_size, &allocation) ||
\t    round_page_overflow(allocation, &allocation)) {
\t\treturn EOVERFLOW;
\t}
\tkr = kmem_alloc(kernel_map, &storage, allocation,
\t    KMA_KOBJECT | KMA_DATA | KMA_ZERO, VM_KERN_MEMORY_SECURITY);
\tif (kr != KERN_SUCCESS) {
\t\treturn ENOMEM;
\t}

\tstruct cs_native4k_pass pass = {
\t\t.vp = vp, .blob = blob, .cd = cd, .md = md, .storage = storage, .limit = limit,
\t\t.ioflags = limit > CS_NATIVE4K_UNCACHED ? IO_NOCACHE : 0,
\t\t.cred = vfs_context_ucred(vfs_context_current()),
\t};
\tlck_mtx_init(&pass.lock, &cs_native4k_pass_grp, LCK_ATTR_NULL);
\tif (limit > CS_NATIVE4K_UNCACHED) {
\t\tconst uint64_t chunks = (limit + CS_NATIVE4K_CHUNK - 1) / CS_NATIVE4K_CHUNK;
\t\tfor (uint32_t cpu = 1; cpu < (uint32_t)ml_get_cpu_count() && cpu < chunks; cpu++) {
\t\t\tthread_t helper = THREAD_NULL;
\t\t\tlck_mtx_lock(&pass.lock);
\t\t\tpass.helpers++;
\t\t\tlck_mtx_unlock(&pass.lock);
\t\t\tif (kernel_thread_start(cs_native4k_pass_helper, &pass, &helper) != KERN_SUCCESS) {
\t\t\t\tlck_mtx_lock(&pass.lock);
\t\t\t\tpass.helpers--;
\t\t\t\tlck_mtx_unlock(&pass.lock);
\t\t\t\tbreak;
\t\t\t}
\t\t\tthread_deallocate(helper);
\t\t}
\t}
\tcs_native4k_pass_run(&pass);
\tlck_mtx_lock(&pass.lock);
\twhile (pass.helpers != 0) {
\t\t(void)msleep(&pass.helpers, &pass.lock, PVFS, "cs_native4k", NULL);
\t}
\tlck_mtx_unlock(&pass.lock);
\tlck_mtx_destroy(&pass.lock, &cs_native4k_pass_grp);
\terror = os_atomic_load(&pass.error, relaxed);
\tif (error != 0) {
\t\tgoto out;
\t}
\tkr = vm_map_protect(kernel_map, storage, storage + allocation, VM_PROT_READ, TRUE);"""
    text = replace_once(text, old_fn, new_fn, "ubc_subr.c cs_native4k_prepare parallel")
    text = replace_once(
        text,
        "out:\n\tkfree_data(buffer, CS_NATIVE4K_CHUNK);\n\tif (storage) {\n",
        "out:\n\tif (storage) {\n",
        "ubc_subr.c remove old kfree_data(buffer)",
    )
    return text.encode("utf-8")


# ----------------------------------------------------------------------
# 3. Debug Tooling #4: BootFaultProbe hooks in sleh.c and kern_exit.c
# ----------------------------------------------------------------------
def patch_sleh_c(raw: bytes) -> bytes:
    # Preserve Wave 23 outside-RAM PLAT_ERR_SRC_ASYNC / ml_memory_probe_fault()
    text = derive_outside_w23("sleh.c", raw).decode("utf-8")
    assert "PLAT_ERR_SRC_ASYNC" in text and "ml_memory_probe_fault()" in text
    text = replace_once(
        text,
        "\telden_trace_user_fault(state, esr, 0);\n"
        "\tboot_progress_user_breakpoint(state, esr);\n",
        "\telden_trace_user_fault(state, esr, 0);\n"
        "\tboot_progress_user_breakpoint(state, esr);\n"
        "\t{\n"
        "\t\textern void elden_fault_user_breakpoint(void *, unsigned) __attribute__((weak));\n"
        "\t\tif (elden_fault_user_breakpoint) elden_fault_user_breakpoint(state, esr);\n"
        "\t}\n",
        "sleh.c handle_breakpoint BootFaultProbe hook",
    )
    text = replace_once(
        text,
        "\telden_trace_user_fault(state, esr, fault_addr);\n"
        "\tboot_progress_user_abort(state, esr, fault_addr);\n",
        "\telden_trace_user_fault(state, esr, fault_addr);\n"
        "\tboot_progress_user_abort(state, esr, fault_addr);\n"
        "\t{\n"
        "\t\textern void elden_fault_user_abort(void *, unsigned, uint64_t) __attribute__((weak));\n"
        "\t\tif (elden_fault_user_abort) elden_fault_user_abort(state, esr, fault_addr);\n"
        "\t}\n",
        "sleh.c handle_abort BootFaultProbe hook",
    )
    return text.encode("utf-8")


def patch_kern_exit_c(raw: bytes) -> bytes:
    text = raw.decode("utf-8")
    return replace_once(
        text,
        "\tif (p->p_crash_behavior != 0 || p == initproc) {\n"
        "\t\tproc_handle_critical_exit(p, rv);\n"
        "\t}\n",
        "\t{\n"
        "\t\textern void elden_fault_proc_exit(int pid, unsigned signal) __attribute__((weak));\n"
        "\t\tunsigned sig = (unsigned)(rv & 0x7f);\n"
        "\t\tif (elden_fault_proc_exit && sig) elden_fault_proc_exit(proc_pid(p), sig);\n"
        "\t}\n"
        "\n"
        "\tif (p->p_crash_behavior != 0 || p == initproc) {\n"
        "\t\tproc_handle_critical_exit(p, rv);\n"
        "\t}\n",
        "kern_exit.c proc_prepareexit BootFaultProbe hook",
    ).encode("utf-8")


def main() -> None:
    print("=========================================================================")
    print(" Wave 30-Sprint 2: PR #348 Hotpath + CS4K Parallel + Debug #1 Ph1 & #4")
    print("=========================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    assert WAVE30S1_WORK.is_dir(), f"Missing Wave 30s1 baseline work dir: {WAVE30S1_WORK}"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    XNU_DIR = WORK / "xnu_wave30s2"
    XNU_SRC = XNU_DIR / "source"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    XNU_SRC.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # ------------------------------------------------------------------
    # Step 0: Run AG-12 TestSchedClutchPolicy + AG-26 full drivers/ scan
    # ------------------------------------------------------------------
    host_test = OUT / "test_sched_clutch_policy"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(WORKTREE / "patches/xnu"),
        str(WORKTREE / "patches/xnu/TestSchedClutchPolicy.c"),
        "-o", str(host_test),
    ], "host-sched-test-compile", OUT)
    t_out = run([str(host_test)], "host-sched-test-run", OUT)
    assert "ALL WAVE 30B SCHED_CLUTCH POLICY HOST UNIT TESTS PASSED" in t_out

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable, str(WORKTREE / "tools/guardrails/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data.get("finding_count", -1) == 0, f"AG-26 findings != 0: {ag26_data}"
    print(f"[OK] Step 0: TestSchedClutchPolicy PASS & AG-26 PASS ({ag26_data['files_scanned']} driver files, 0 findings)")

    w30s1_lcmd = json.loads((WAVE30S1_WORK / "kernel/link-command.json").read_text())
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    cmd293 = xres["293"]["command"]
    base_ov_path = Path(cmd293[cmd293.index("-ivfsoverlay") + 1])
    base_ov = json.loads(base_ov_path.read_text())

    # ------------------------------------------------------------------
    # Step 1: Isolated XNU VFS Overlay + Rebuild 12 XNU .o + EldenBootFaultProbe.o
    # ------------------------------------------------------------------
    derived: dict[str, str] = {}
    xnu_patch_hashes: dict[str, dict] = {}

    def stage_overlay_file(name: str, suffix: str, transform, src_override: Path | None = None) -> Path:
        paths = sorted({x["external-contents"] for x in base_ov["roots"] if x["name"].endswith(suffix)})
        assert len(paths) >= 1, f"No overlay entry for {name} ({suffix})"
        first_orig = src_override if src_override is not None else Path(paths[0])
        patched = transform(first_orig.read_bytes())
        dst = XNU_SRC / name
        dst.write_bytes(patched)
        for p in paths:
            if src_override is None:
                assert Path(p).read_bytes() == first_orig.read_bytes(), f"Divergent duplicate for {name}: {p}"
            derived[p] = str(dst)
        xnu_patch_hashes[name] = {
            "orig_sha256": sha_file(first_orig),
            "patched_sha256": sha_bytes(patched),
            "overlay_entries": len(paths),
        }
        return dst

    # Preserve Wave 30s1 headers (HAS_16BIT_ASID=1 + ABI pad + outside-RAM)
    stage_overlay_file("BCM2837.h", "/pexpert/arm64/BCM2837.h", patch_bcm2837_h)
    stage_overlay_file(
        "pmap.h",
        "/arm/pmap/pmap.h",
        lambda b: patch_pmap_h_abi_pad(derive_outside("pmap.h", b, BOOTSTRAP_PAGES_12G)),
    )
    stage_overlay_file("vm_pmap.h", "/osfmk/vm/pmap.h", lambda b: derive_outside("vm_pmap.h", b, BOOTSTRAP_PAGES_12G))
    stage_overlay_file("pmap_data.h", "/arm/pmap/pmap_data.h", lambda b: derive_outside("pmap_data.h", b, BOOTSTRAP_PAGES_12G))
    # Wave 30s2 headers & sources
    stage_overlay_file("caches_internal.h", "/arm/caches_internal.h", patch_caches_internal_h)
    stage_overlay_file("thread_group.h", "/kern/thread_group.h", patch_thread_group_h)
    stage_overlay_file("cpuid.c", "/arm/cpuid.c", patch_cpuid_c)
    stage_overlay_file("pmap.c", "/arm/pmap/pmap.c", patch_pmap_c)
    stage_overlay_file("arm_init.c", "/arm/arm_init.c", patch_arm_init_c)
    stage_overlay_file("caches.c", "/arm/caches.c", patch_caches_c)
    stage_overlay_file("rtclock.c", "/arm/rtclock.c", patch_rtclock_c)
    stage_overlay_file("thread_group.c", "/kern/thread_group.c", patch_thread_group_c)
    stage_overlay_file("work_interval.c", "/kern/work_interval.c", patch_work_interval_c)
    stage_overlay_file("sched_clutch.c", "/kern/sched_clutch.c", patch_sched_clutch_c)
    stage_overlay_file("sleh.c", "/arm64/sleh.c", patch_sleh_c)
    stage_overlay_file("kern_exit.c", "/bsd/kern/kern_exit.c", patch_kern_exit_c)
    # ubc_subr.c starts from Wave 29x6 (preserving all 74 text-fixups!)
    w29x6_ubc_src = WAVE29X6_WORK / "kernel/ubc_subr.c"
    assert w29x6_ubc_src.is_file(), f"Missing Wave 29x6 ubc_subr.c: {w29x6_ubc_src}"
    stage_overlay_file("ubc_subr.c", "/bsd/kern/ubc_subr.c", patch_ubc_subr_c_parallel, src_override=w29x6_ubc_src)

    new_xnu_ov = json.loads(json.dumps(base_ov))
    for entry in new_xnu_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
    new_xnu_ov["fallthrough"] = True
    xnu_ov_path = XNU_DIR / "wave30s2-xnu-overlay.json"
    xnu_ov_path.write_text(json.dumps(new_xnu_ov, indent=2) + "\n")

    # Patched caches_asm.s
    orig_ca = Path(next(a for a in xres["284"]["command"] if a.endswith("caches_asm.s")))
    patched_ca = XNU_SRC / "caches_asm.s"
    patched_ca.write_bytes(patch_caches_asm_s(orig_ca.read_bytes()))
    xnu_patch_hashes["caches_asm.s"] = {
        "orig_sha256": sha_file(orig_ca),
        "patched_sha256": sha_file(patched_ca),
    }

    asm_inc = XNU_DIR / "asm_inc"
    (asm_inc / "pexpert/arm64").mkdir(parents=True)
    shutil.copy2(XNU_SRC / "BCM2837.h", asm_inc / "pexpert/arm64/BCM2837.h")

    cc1_targets = [
        ("288", "cpuid.o", str(BASE_XNU / "build/objects/288-attempt1.o"), []),
        ("266", "pmap.o", str(WAVE30S1_WORK / "xnu_wave30s1/pmap.o"), []),
        ("292", "arm_init.o", str(BASE_XNU / "build/objects/292-attempt1.o"), []),
        ("283", "caches.o", str(BASE_XNU / "build/objects/283-attempt1.o"), []),
        ("320", "rtclock.o", str(BASE_XNU / "build/objects/320-attempt1.o"), []),
        ("126", "thread_group.o", str(BASE_XNU / "build/objects/126-attempt1.o"), []),
        ("133", "work_interval.o", str(BASE_XNU / "build/objects/133-attempt1.o"), []),
        ("106", "sched_clutch.o", "/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30b-sched-clutch/kernel/sched_clutch.o", ["-I", str(WORKTREE / "patches/xnu")]),
        ("303", "sleh.o", "/root/elden-r86-work/stage7-fullstack-13p822g-m2v-new-wave23-outside-ram/xnu_outside_w23/sleh.o", []),
        ("585", "kern_exit.o", str(BASE_XNU / "build/objects/585-attempt1.o"), []),
        ("645", "ubc_subr.o", str(WAVE29X6_WORK / "kernel/ubc_subr.o"), ["-I", str(WAVE29X6_WORK / "kernel")]),
    ]
    rebuilt_xnu: dict[str, Path] = {}
    rebuilt_xnu_shas: dict[str, str] = {}
    for idx, out_name, old_fl_path, extra_inc in cc1_targets:
        out_obj = XNU_DIR / out_name
        cmd = list(xres[idx]["command"])
        cmd[cmd.index("-ivfsoverlay") + 1] = str(xnu_ov_path)
        cmd[cmd.index("-o") + 1] = str(out_obj)
        ins_m = cmd.index("-cc1") + 1
        cmd = cmd[:ins_m] + list(MACRO_PREFIX_FLAGS) + list(extra_inc) + cmd[ins_m:]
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

    # Assemble caches_asm.s (284)
    ca_old = str(BASE_XNU / "build/objects/284-attempt1.o")
    ca_out = XNU_DIR / "caches_asm.o"
    cmd284 = list(xres["284"]["command"])
    cmd284[cmd284.index(str(orig_ca))] = str(patched_ca)
    cmd284[cmd284.index("-o") + 1] = str(ca_out)
    cmd284 = [cmd284[0], "-I", str(asm_inc), *MACRO_PREFIX_FLAGS] + cmd284[1:]
    job284 = xcap["jobs"][284]["directory"]
    cwd284 = BASE_XNU / "build/project/records" / job284.split("/research/", 1)[1] if "/research/" in job284 else XNU_DIR
    run(cmd284, "xnu-caches_asm.o", XNU_DIR, cwd=cwd284, env=env)
    check_zero_fp_simd_diff(Path(ca_old), ca_out, "caches_asm.o")
    rebuilt_xnu[ca_old] = ca_out
    rebuilt_xnu_shas["caches_asm.o"] = sha_file(ca_out)

    # Compile standalone EldenBootFaultProbe.o (using sleh.c's osfmk -cc1 flags + scalar-only)
    bfp_src = WORKTREE / "patches/xnu/EldenBootFaultProbe.c"
    assert bfp_src.is_file(), f"Missing {bfp_src}"
    bfp_obj = XNU_DIR / "EldenBootFaultProbe.o"
    bfp_cmd = list(xres["303"]["command"])
    bfp_cmd[bfp_cmd.index("-ivfsoverlay") + 1] = str(xnu_ov_path)
    bfp_cmd[bfp_cmd.index("-o") + 1] = str(bfp_obj)
    old_ke_src = next(a for a in bfp_cmd if a.endswith("/sleh.c"))
    bfp_cmd[bfp_cmd.index(old_ke_src)] = str(bfp_src)
    if "-main-file-name" in bfp_cmd:
        bfp_cmd[bfp_cmd.index("-main-file-name") + 1] = "EldenBootFaultProbe.c"
    ins_b = bfp_cmd.index("-cc1") + 1
    bfp_cmd = bfp_cmd[:ins_b] + list(MACRO_PREFIX_FLAGS) + bfp_cmd[ins_b:]
    ins_bo = bfp_cmd.index("-o")
    bfp_cmd = bfp_cmd[:ins_bo] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + bfp_cmd[ins_bo:]
    for flag in ("-dependency-file", "-serialize-diagnostic-file"):
        if flag in bfp_cmd:
            bfp_cmd[bfp_cmd.index(flag) + 1] = str(XNU_DIR / f"EldenBootFaultProbe{flag}.out")
    job303 = xcap["jobs"][303]["directory"]
    cwd303 = BASE_XNU / "build/project/records" / job303.split("/research/", 1)[1] if "/research/" in job303 else XNU_DIR
    run(bfp_cmd, "xnu-EldenBootFaultProbe.o", XNU_DIR, cwd=cwd303, env=env)
    assert_zero_fp_simd_obj(bfp_obj, "EldenBootFaultProbe.o")
    assert sections(bfp_obj).get("__DATA/__mod_init_func", 0) == 0, "EldenBootFaultProbe.o has __mod_init_func!"
    assert b"efault-probe" in bfp_obj.read_bytes() and b"ELDEN_FAULT_EXIT" in bfp_obj.read_bytes()
    rebuilt_xnu_shas["EldenBootFaultProbe.o"] = sha_file(bfp_obj)

    # Verify key symbols/strings across rebuilt XNU objects
    assert b"pmap_bootstrap: CTR_EL0=" in (XNU_DIR / "pmap.o").read_bytes()
    assert b"cs_native4k" in (XNU_DIR / "ubc_subr.o").read_bytes()
    assert b"bluetoothd,15f248,003140f9,c0035fd6" in (XNU_DIR / "ubc_subr.o").read_bytes()
    assert b"WindowServer" in (XNU_DIR / "thread_group.o").read_bytes()
    print(f"[OK] Step 1: 12 XNU .o + EldenBootFaultProbe.o rebuilt cleanly (0 FP/SIMD): {list(rebuilt_xnu_shas.keys())}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild libShengUfs.a (ShengUfs.o + EldenDwc3.o with #1 Phase 1)
    # ------------------------------------------------------------------
    ufs_arg = next(s for s in w30s1_lcmd if "libShengUfs.a" in s)
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    w19_sdam = WAVE19_WORK / "ufs/EldenSdamRecovery.inc"
    wt_usb_inc = WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc"
    wt_dwc3_h = WORKTREE / "profiles/v91/sources/usb/Dwc3.h"
    wt_dwc3_c = WORKTREE / "profiles/v91/sources/usb/Dwc3.c"
    pwr_src = (WORKTREE / "scripts/driver-patches/EldenPowerStartup.inc").read_text(encoding="utf-8")
    pwr_anchor = "        sheng_adsp_probe();"
    patched_pwr = (
        'extern "C" void elden_motion_w2_prepare(void);\n'
        'extern "C" void elden_motion_w2_start(void);\n'
        'extern "C" void elden_camera_w3_start(void);\n'
        'extern "C" void elden_wake_w3_start(void);\n'
        'extern "C" void elden_haptics_native_start(void);\n'
        + pwr_src.replace(
            pwr_anchor,
            "        elden_motion_w2_prepare();\n"
            "        sheng_adsp_probe();\n"
            "        elden_motion_w2_start();\n"
            "        elden_camera_w3_start();\n"
            "        elden_wake_w3_start();\n"
            "        elden_haptics_native_start();",
            1,
        )
    )

    for sub in ("drivers/EldenUfsWait", "drivers/EldenUfsQueue", "drivers/EldenUfsIdle", "drivers/EldenSmmu"):
        p_str = str(WORKTREE / sub)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)
    import NativeSource as ufs_q
    import IdleSource as ufs_ah8
    import EarlySource as ufs_smmu

    ufs_src_dir = OUT / "ufs_src"
    ufs_src_dir.mkdir()
    dwc3_c_txt = wt_dwc3_c.read_text(encoding="utf-8")
    old_ma = "9, dtype, 67, 0, 2, 1, 0, 0x80, 50,"
    if old_ma in dwc3_c_txt:
        dwc3_c_txt = replace_once(dwc3_c_txt, old_ma, "9, dtype, 67, 0, 2, 1, 0, 0x80, 250,", "Dwc3.c USB2 500mA")
    ufs_files = {
        "NativeUfs.cpp": ufs_smmu.ufs(),
        "RootCommands.h": ufs_q.commands(),
        "EldenUfsCompletion.inc": ufs_q.completion(),
        "RootQueue.h": ufs_q.root_queue(),
        "RootTransportLayout.h": ufs_q.layout(),
        "EldenQueuePrelude.inc": ufs_q.prelude(),
        "EldenPinnedRootXnu.inc": ufs_q.pinned_root(),
        "EldenUfsPrdtAlgorithm.h": ufs_q.header(),
        "TransferPoll.h": ufs_ah8.transfer(),
        "EldenUfsIdle.inc": ufs_ah8.normal_runtime(),
        "EldenSdamRecovery.inc": w19_sdam.read_bytes(),
        "EldenUsbDebugXnu.inc": wt_usb_inc.read_bytes(),
        "EldenPowerStartup.inc": patched_pwr.encode("utf-8"),
        "Dwc3.h": wt_dwc3_h.read_bytes(),
        "Dwc3.c": dwc3_c_txt.encode("utf-8"),
    }
    for fname, fdata in ufs_files.items():
        if fname not in ("EldenSdamRecovery.inc", "EldenPowerStartup.inc"):
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(w19_sdam.read_bytes())
    (ufs_src_dir / "EldenPowerStartup.inc").write_bytes(patched_pwr.encode("utf-8"))

    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())

    def build_ufs_ov(cmd_list: list[str], out_name: str) -> Path:
        ov = json.loads(Path(cmd_list[cmd_list.index("-ivfsoverlay") + 1]).read_text())
        def patch_nodes(nodes):
            for n in nodes:
                if n.get("type") == "file":
                    bn = Path(n["name"]).name
                    if bn in ufs_files:
                        n["external-contents"] = str(ufs_src_dir / bn)
                if "contents" in n:
                    patch_nodes(n["contents"])
        patch_nodes(ov["roots"])
        ov["fallthrough"] = True
        ov_p = OUT / out_name
        ov_p.write_text(json.dumps(ov))
        return ov_p

    # Compile ShengUfs.o (job 582)
    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(nres[str(ufs_idx)]["command"])
    ufs_ov_p = build_ufs_ov(ufs_cmd, "ShengUfs.overlay.json")
    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
        *MACRO_PREFIX_FLAGS,
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(ufs_src_dir),
        "-I", str(WORKTREE / "drivers/EldenUfsQueue"),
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
    run(ufs_cmd, "shengufs-compile-w30s2", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for m in (b"ELDEN READ va=", b"ELDEN READPA pa=", b"ELDEN WRITE va=", b"ewrite", b"eusb-ring", b"ELDEN ACK FRAME_HD"):
        assert m in ufs_raw, f"Missing marker {m!r} in ShengUfs.o"
    new_ufs_sha = sha_file(new_ufs_obj)

    # Compile EldenDwc3.o (job 583)
    dwc_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/Dwc3.c"))
    dwc_cmd = list(nres[str(dwc_idx)]["command"])
    dwc_ov_p = build_ufs_ov(dwc_cmd, "EldenDwc3.overlay.json")
    new_dwc_obj = OUT / "EldenDwc3.o"
    dwc_cmd[dwc_cmd.index("-ivfsoverlay") + 1] = str(dwc_ov_p)
    dwc_cmd[dwc_cmd.index("-o") + 1] = str(new_dwc_obj)
    ins_dwc = dwc_cmd.index("-cc1") + 1
    dwc_cmd = dwc_cmd[:ins_dwc] + [
        *MACRO_PREFIX_FLAGS,
        "-I", str(ufs_src_dir),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dwc_cmd[ins_dwc:]
    run(dwc_cmd, "eldendwc3-compile-w30s2", OUT, cwd=ufs_cwd, env=env)
    old_dwc_obj = OUT / "EldenDwc3.old.o"
    old_dwc_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "EldenDwc3.o"]))
    assert sections(new_dwc_obj).get("__DATA/__mod_init_func", 0) == 0
    assert_zero_fp_simd_obj(new_dwc_obj, "EldenDwc3.o")
    check_zero_fp_simd_diff(old_dwc_obj, new_dwc_obj, "EldenDwc3.o")
    dwc_nm = subprocess.check_output([str(LLVM_NM), str(new_dwc_obj)], text=True)
    assert "_dwc3_set_in_ring" in dwc_nm, "Missing _dwc3_set_in_ring in EldenDwc3.o"
    new_dwc_sha = sha_file(new_dwc_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract-w30s2", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    shutil.copy2(new_dwc_obj, ufs_ar_dir / "EldenDwc3.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar-w30s2", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 2: libShengUfs.a rebuilt (#1 Phase 1 read/readpa/write + T59, 0 FP/SIMD): ufs={new_ufs_sha[:12]} dwc3={new_dwc_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    fl_idx = w30s1_lcmd.index("-filelist")
    w30s1_fl_lines = Path(w30s1_lcmd[fl_idx + 1]).read_text().splitlines()
    replaced_count = 0
    new_fl_lines = []
    rebuilt_by_name = {Path(k).name: v for k, v in rebuilt_xnu.items()}
    for line in w30s1_fl_lines:
        bname = Path(line).name
        if bname in rebuilt_by_name:
            new_fl_lines.append(str(rebuilt_by_name[bname]))
            replaced_count += 1
        else:
            new_fl_lines.append(line)
    assert replaced_count == len(rebuilt_xnu), f"Expected {len(rebuilt_xnu)} replacements, got {replaced_count}"
    new_fl_lines.append(str(bfp_obj))
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w30s1_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == ufs_arg:
            lcmd.append(f"-Wl,-force_load,{new_ufs_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w30s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE30S1_WORK / "kernel/native.macho")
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
    run(pre, "prelink-w30s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w30s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 3: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # Package FAT16 + gzip + AVB (preserving exact Wave 30s1 ADT / trustcache / gpuaddon / boot-args)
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
    w30s1_audit = json.loads((EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene-20261207/audit-stage7-fullstack-13p822g-m2v-pr84-wave30s1-kernel-hygiene.json").read_text())
    assert adt_sha == w30s1_audit["adt_sha256"], f"ADT SHA256 drift: {adt_sha} vs {w30s1_audit['adt_sha256']}"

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
        "wave": "wave30s2-hotpath-debug",
        "baseline_wave": "wave30s1-kernel-hygiene (5ecbba9)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "adt_text_fixups_match_w30s1": adt_sha == w30s1_audit["adt_sha256"],
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_delta_vs_w30s1": len(ek_bytes) - int(w30s1_audit["kernel_macho_bytes"]),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "rebuilt_xnu_objects": rebuilt_xnu_shas,
        "xnu_patch_hashes": xnu_patch_hashes,
        "ShengUfs_o_sha256": new_ufs_sha,
        "EldenDwc3_o_sha256": new_dwc_sha,
        "cs_text_fixup_total": 60 + len(W29X6_RULES),
        "prelink_original_executables": prelink_ok,
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "merged_patches": [
            "arm64-ccidx-cache-info (PR #348)",
            "arm64-pmap-remove-batch (PR #348, 128-leaf 512 KiB + l_twig clamp)",
            "arm64-hotpath-cache-idle (PR #348: PIPT IC IVAU, WIMG DMA early-out, SetIdlePop/ClearIdlePop, flush_core_tlb)",
            "arm64-ui-critical-tg-ageout (PR #348) + EldenSchedClutchPolicy.h (bucket_load<=16, critical floor)",
            "cshash-native4k-parallel (UniXNU-official@8b3aae6, 8-core parallel 4K dyld cache hash)",
            "debug-#1-phase1 (01-usb-verbs-t59.patch: read/readpa/write + default-off T59 8x512B IN ring)",
            "debug-#4-boot-fault-probe (EldenBootFaultProbe.c + sleh.c + kern_exit.c, default-off efault-probe=1)",
        ],
        "deferred_patches": [],
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 30-Sprint 2 image built & verified: {win_img}")
    print(
        f"       SESSION={session} SHA256={out_sha} "
        f"kernel={len(ek_bytes)}B (delta={len(ek_bytes)-int(w30s1_audit['kernel_macho_bytes']):+d}B) "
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
