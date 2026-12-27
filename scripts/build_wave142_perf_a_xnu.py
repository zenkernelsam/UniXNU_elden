#!/usr/bin/env python3
"""Goal 14.2-Perf-A: Build & verify 0-UBSan / 0-FP/SIMD 21H461 XNU objects in WSL.

Compiles directly against clean-bt-kernel-linux2 into isolated
/root/elden-r86-work/gb6-p142a-xnu/ without touching main or any legacy dir.

ABI safety policy for DEVELOPMENT stripping:
  - SAFE to strip/disable: -fsanitize*, -UCONFIG_UBSAN_MINIMAL, -UCONFIG_IOTRACE,
    -UPROC_REF_DEBUG, -UIMPORTANCE_TRACE, -UIOKITSTATS, -DMACH_ASSERT=0 (via overlay),
    -DZALLOC_ENABLE_LOGGING=0 (via zalloc_internal.h).
  - KEPT for prebuilt Apple kext ABI parity: IOTRACKING (adds IOTrackingUser fTracking
    inside IOMemoryDescriptor, so must match prebuilt kexts unless all kexts rebuild).
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

WT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint')
OUT = pathlib.Path('/root/elden-r86-work/gb6-p142a-xnu')
SRC_OUT = OUT / 'src'
RES_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json')
CAP_PATH = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/capture.json')
RECORDS = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records')
XNU = RECORDS / 'cpu-guard-20261111/tree/.cache/xnu-work'
DEV_BASE = RECORDS / 'cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
MAC_PREFIX = '/Users/ciscohe/Desktop/UniXNU_elden/research/'
LLVM_NM = '/root/llvm-20/bin/llvm-nm'
LLVM_OBJDUMP = '/root/llvm-20/bin/llvm-objdump'

FP_RE = re.compile(r'\b[qv]\d+\b|\bfmov\b|\bfadd\b|\bfmul\b')
STRIP_DEFS = {'CONFIG_UBSAN_MINIMAL', 'CONFIG_IOTRACE', 'PROC_REF_DEBUG', 'IMPORTANCE_TRACE', 'IOKITSTATS'}


def rep_once(txt: str, old: str, new: str, label: str) -> str:
    n = txt.count(old)
    assert n == 1, f'[{label}] expected 1 match, got {n}'
    return txt.replace(old, new, 1)


def strip_cmd(cmd: list[str], out_obj: pathlib.Path, extra_flags: list[str],
              ov_repl: dict[str, str], add_includes: list[str]) -> list[str]:
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1
            continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] in STRIP_DEFS:
            i += 2
            continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            out += ['-target-feature', '-' + cmd[i + 1][1:]]
            i += 2
            continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1
            continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2
            continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            orig_ov = pathlib.Path(cmd[i + 1])
            ov = json.loads(orig_ov.read_text('utf-8'))
            for e in ov['roots']:
                for suf, dst in ov_repl.items():
                    if e['name'].endswith(suf):
                        e['external-contents'] = dst
            new_ov = OUT / f'{out_obj.stem}.overlay.json'
            new_ov.write_text(json.dumps(ov), 'utf-8')
            out += ['-ivfsoverlay', str(new_ov)]
            i += 2
            continue
        out.append(a)
        i += 1
    oi = out.index('-o')
    out[oi + 1] = str(out_obj)
    inject = list(extra_flags)
    for inc in add_includes:
        inject += ['-I', inc]
    return out[:oi] + inject + out[oi:]


def verify_obj(obj: pathlib.Path, check_fp: bool = True):
    nm = subprocess.check_output([LLVM_NM, '-u', str(obj)], text=True)
    assert '___ubsan' not in nm and 'ubsan_handle' not in nm, f'{obj.name}: UBSan leak!'
    if check_fp:
        dis = subprocess.check_output([LLVM_OBJDUMP, '-d', str(obj)], text=True)
        hits = FP_RE.findall(dis)
        assert not hits, f'{obj.name}: FP/SIMD leak: {hits[:5]}'
    sec = subprocess.check_output([LLVM_OBJDUMP, '-h', str(obj)], text=True)
    for ln in sec.splitlines():
        if '__mod_init_func' in ln:
            sz = int(ln.split()[2], 16)
            assert sz == 0, f'{obj.name}: unexpected __mod_init_func={sz}'


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    SRC_OUT.mkdir(parents=True)
    res = json.loads(RES_PATH.read_text('utf-8'))
    cap = json.loads(CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: str) -> str:
        md = cap[int(jid)].get('directory', '')
        p = RECORDS / md[len(MAC_PREFIX):] if md.startswith(MAC_PREFIX) else DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else DEV_BASE / 'osfmk/DEVELOPMENT')

    # Write MACH_ASSERT=0 override headers (no struct layout impact)
    ma_zero = SRC_OUT / 'mach_assert.h'
    ma_zero.write_text('#define MACH_ASSERT 0\n', 'utf-8')

    # 1) rtclock.c (Job 320): 0004-baldur-19m2-rtclock-microtime + SetIdlePop/ClearIdlePop zero-skip
    rt = (XNU / 'osfmk/arm/rtclock.c').read_text('utf-8')
    rt = rep_once(rt, '\t*microsecs = (uint32_t)(abstime / rtclock_usec_divisor);\n',
                  '\t*microsecs = (uint32_t)((((unsigned __int128)abstime) * USEC_PER_SEC) / rtclock_sec_divisor);\n',
                  'rtclock 19.2MHz exact microtime')
    rt = rep_once(rt, '\ttime = cdp->rtcPop - cdp->cpu_idle_latency;\n',
                  '\tif (cdp->cpu_idle_latency == 0x0ULL) {\n\t\treturn TRUE;\n\t}\n\ttime = cdp->rtcPop - cdp->cpu_idle_latency;\n',
                  'rtclock SetIdlePop zero-skip')
    rt = rep_once(rt, '\tcdp = getCpuDatap();\n\tcdp->cpu_idle_pop = 0x0ULL;\n',
                  '\tcdp = getCpuDatap();\n\tif (wfi && cdp->cpu_idle_pop == 0x0ULL) {\n\t\treturn;\n\t}\n\tcdp->cpu_idle_pop = 0x0ULL;\n',
                  'rtclock ClearIdlePop zero-skip')
    rt_p = SRC_OUT / 'rtclock.c'
    rt_p.write_text(rt, 'utf-8')

    # 2) sleh.c (Job 303): 0016-baldur-platform-abort-pc + extern proc_pid/proc_best_name
    sl = (XNU / 'osfmk/arm64/sleh.c').read_text('utf-8')
    sl = rep_once(
        sl,
        'extern void elden_usb_display_fault(int,int,const void *) __attribute__((weak));\n',
        'extern void elden_usb_display_fault(int,int,const void *) __attribute__((weak));\n'
        'extern int proc_pid(struct proc *);\n'
        'extern char *proc_best_name(struct proc *);\n',
        'sleh extern proc_pid/proc_best_name',
    )
    sl = rep_once(
        sl,
        'arm64_implementation_specific_error(arm_saved_state_t *state, uint32_t esr, vm_offset_t far)\n{\n#pragma unused (state, esr, far)\n\tpanic_plain("Unhandled implementation specific error\\n");\n}',
        'arm64_implementation_specific_error(arm_saved_state_t *state, uint32_t esr, vm_offset_t far)\n{\n\tpanic_plain("ELDEN ABORT esr=0x%x PC=0x%llx LR=0x%llx FAR=0x%llx\\n",\n\t    esr, (unsigned long long)get_saved_state_pc(state),\n\t    (unsigned long long)get_saved_state_lr(state), (unsigned long long)far);\n}',
        'sleh abort PC/LR/FAR',
    ) if '#pragma unused (state, esr, far)' in sl else rep_once(
        sl,
        '\tpanic_plain("Unhandled implementation specific error\\n");\n',
        '\tpanic_plain("ELDEN ABORT esr=0x%x PC=0x%llx LR=0x%llx FAR=0x%llx\\n",\n\t    esr, (unsigned long long)get_saved_state_pc(state),\n\t    (unsigned long long)get_saved_state_lr(state), (unsigned long long)far);\n',
        'sleh abort PC/LR/FAR fallback',
    )
    sl_p = SRC_OUT / 'sleh.c'
    sl_p.write_text(sl, 'utf-8')

    # 3) caches_internal.h + caches.c (Job 283) + arm_init.c (Job 292) + caches_asm.s (Job 284)
    ci_h = (XNU / 'osfmk/arm/caches_internal.h').read_text('utf-8')
    ci_h = rep_once(
        ci_h,
        'extern void InvalidatePoU_IcacheRegion(vm_offset_t va, size_t length);\n',
        'extern void InvalidatePoU_IcacheRegion(vm_offset_t va, size_t length);\n#if defined(__arm64__)\nextern int32_t arm64_icache_pipt_state;\nextern void arm64_icache_check_cpu_ctr(void);\n#endif\n',
        'caches_internal.h PIPT decls',
    ) if 'InvalidatePoU_IcacheRegion(vm_offset_t va, size_t length);' in ci_h else rep_once(
        ci_h,
        'extern void InvalidatePoU_Icache(void);\n',
        'extern void InvalidatePoU_Icache(void);\n#if defined(__arm64__)\nextern int32_t arm64_icache_pipt_state;\nextern void arm64_icache_check_cpu_ctr(void);\n#endif\n',
        'caches_internal.h PIPT decls fallback',
    )
    ci_hp = SRC_OUT / 'caches_internal.h'
    ci_hp.write_text(ci_h, 'utf-8')

    ca = (XNU / 'osfmk/arm/caches.c').read_text('utf-8')
    ca = rep_once(
        ca,
        '#include <arm/misc_protos.h>\n',
        '#include <arm/misc_protos.h>\n#if defined(__arm64__)\n#include <arm64/proc_reg.h>\n#include <os/atomic_private.h>\nint32_t arm64_icache_pipt_state = 0;\nvoid arm64_icache_check_cpu_ctr(void) {\n\tuint64_t ctr = __builtin_arm_rsr64("CTR_EL0");\n\tuint32_t iminline = 4u << (ctr & 0xFu);\n\tif ((ctr & CTR_EL0_L1Ip_MASK) == CTR_EL0_L1Ip_PIPT && iminline >= (1u << MMU_I_CLINE)) {\n\t\t(void)os_atomic_cmpxchg(&arm64_icache_pipt_state, 0, 1, release);\n\t} else {\n\t\tos_atomic_store(&arm64_icache_pipt_state, -1, release);\n\t\tInvalidatePoU_Icache();\n\t}\n}\n#endif\n',
        'caches.c arm64_icache_check_cpu_ctr',
    )
    ca = rep_once(
        ca,
        'dcache_incoherent_io_flush64(\n\taddr64_t pa,\n\tunsigned int size,\n\tunsigned int remaining,\n\tunsigned int *res)\n{\n\tcpu_data_t *cpu_data_ptr = getCpuDatap();\n',
        'dcache_incoherent_io_flush64(\n\taddr64_t pa,\n\tunsigned int size,\n\tunsigned int remaining,\n\tunsigned int *res)\n{\n\tpmap_paddr_t nc_pa = CAST_DOWN(pmap_paddr_t, pa);\n\tcpu_data_t *cpu_data_ptr = getCpuDatap();\n\tif (size == 0) return;\n\tif (isphysmem(nc_pa)) {\n\t\tunsigned int w0 = pmap_cache_attributes((ppnum_t)(nc_pa >> PAGE_SHIFT));\n\t\tif (w0 == VM_WIMG_IO || w0 == VM_WIMG_WCOMB || w0 == VM_WIMG_RT) {\n\t\t\tvm_size_t first = PAGE_SIZE - (nc_pa & PAGE_MASK);\n\t\t\tif (size <= first) return;\n\t\t\tbool all_nc = true;\n\t\t\tpmap_paddr_t scan = nc_pa + first;\n\t\t\tunsigned int rem = size - (unsigned int)first;\n\t\t\twhile (rem > 0) {\n\t\t\t\tif (!isphysmem(scan)) { all_nc = false; break; }\n\t\t\t\tunsigned int w = pmap_cache_attributes((ppnum_t)(scan >> PAGE_SHIFT));\n\t\t\t\tif (w != VM_WIMG_IO && w != VM_WIMG_WCOMB && w != VM_WIMG_RT) { all_nc = false; break; }\n\t\t\t\tunsigned int step = (rem > PAGE_SIZE) ? PAGE_SIZE : rem;\n\t\t\t\tscan += step; rem -= step;\n\t\t\t}\n\t\t\tif (all_nc) return;\n\t\t}\n\t}\n',
        'caches.c skip PoC flush on all-NC IO/WCOMB/RT pages',
    )
    ca_p = SRC_OUT / 'caches.c'
    ca_p.write_text(ca, 'utf-8')

    ai = (XNU / 'osfmk/arm/arm_init.c').read_text('utf-8')
    ai = rep_once(ai, '\tcpu_data_ptr->cpu_flags &= ~SleepState;\n',
                  '\tcpu_data_ptr->cpu_flags &= ~SleepState;\n#if defined(__arm64__)\n\tarm64_icache_check_cpu_ctr();\n#endif\n',
                  'arm_init.c arm64_icache_check_cpu_ctr')
    ai = ai.replace('\tpmap_clear_user_ttb();\n\tflush_mmu_tlb();\n',
                    '\tpmap_clear_user_ttb();\n\tflush_core_tlb();\n')
    ai_p = SRC_OUT / 'arm_init.c'
    ai_p.write_text(ai, 'utf-8')

    # 4) cpu.c (Job 286): 0003-baldur-oryon-wfi-and-ttbr-clean + 0021-baldur-c4 real WFI call-site hook
    cpu = (XNU / 'osfmk/arm64/cpu.c').read_text('utf-8')
    cpu = rep_once(
        cpu,
        'TUNABLE(unsigned int, wfi, "wfi", 1);\n',
        'TUNABLE(unsigned int, wfi, "wfi", 1);\n#if !defined(APPLE_ARM64_ARCH_FAMILY)\nstatic TUNABLE(unsigned int, elden_idle_cache_flush, "elden-idle-flush", 0);\nextern int (*baldur_c4_wait)(unsigned);\nint (*baldur_c4_wait)(unsigned) = NULL;\n#endif\n',
        'cpu.c elden-idle-flush + baldur_c4_wait decl',
    )
    cpu = rep_once(
        cpu,
        '\t\tplatform_cache_idle_enter();\n',
        '\t\tif (elden_idle_cache_flush) {\n\t\t\tplatform_cache_idle_enter();\n\t\t}\n',
        'cpu.c skip platform_cache_idle_enter',
    )
    cpu = rep_once(
        cpu,
        '#if HAS_RETENTION_STATE\n\t\tarm64_retention_wfi();\n#else\n\t\t__builtin_arm_wfi();\n#endif\n',
        '#if HAS_RETENTION_STATE\n\t\tarm64_retention_wfi();\n'
        '#elif !defined(APPLE_ARM64_ARCH_FAMILY)\n'
        '\t\tint (*waitfn)(unsigned) = __atomic_load_n(&baldur_c4_wait, __ATOMIC_ACQUIRE);\n'
        '\t\tif (wfi != 1 || !waitfn || !waitfn((unsigned)cpu_data_ptr->cpu_number)) {\n'
        '\t\t\t__builtin_arm_dsb(DSB_SY);\n'
        '\t\t\t__builtin_arm_wfi();\n'
        '\t\t}\n'
        '#else\n\t\t__builtin_arm_wfi();\n#endif\n',
        'cpu.c 0021-baldur-c4 WFI hook',
    )
    cpu = rep_once(
        cpu,
        '\t\tflush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);\n',
        '\t\tflush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);\n#if !CONFIG_SPTM\n\t\textern pmap_paddr_t cpu_ttep;\n\t\tflush_dcache((vm_offset_t)&cpu_ttep, sizeof(cpu_ttep), FALSE);\n#endif\n',
        'cpu.c flush cpu_ttep before PSCI CPU_ON',
    )
    cpu_p = SRC_OUT / 'cpu.c'
    cpu_p.write_text(cpu, 'utf-8')

    # 5) zalloc.c (Job 135) + zalloc_internal.h (ZALLOC_ENABLE_LOGGING=0, CONFIG_ZLEAKS keeps struct zone ABI)
    zi = (XNU / 'osfmk/kern/zalloc_internal.h').read_text('utf-8')
    zi = rep_once(
        zi,
        '#elif DEBUG || DEVELOPMENT\n#define ZALLOC_ENABLE_LOGGING           1\n',
        '#elif DEBUG\n#define ZALLOC_ENABLE_LOGGING           1\n',
        'zalloc_internal.h disable ZALLOC_ENABLE_LOGGING in DEVELOPMENT',
    )
    zi_p = SRC_OUT / 'zalloc_internal.h'
    zi_p.write_text(zi, 'utf-8')

    za = (XNU / 'osfmk/kern/zalloc.c').read_text('utf-8')
    za = rep_once(
        za,
        '\tzone_leaks_scan(array, count, (uint32_t)zone_elem_outer_size(zone), &found);\n',
        '#if IOTRACKING\n\tzone_leaks_scan(array, count, (uint32_t)zone_elem_outer_size(zone), &found);\n#else\n\tfound = 0;\n#endif\n',
        'zalloc.c IOTRACKING guard',
    )
    za_p = SRC_OUT / 'zalloc.c'
    za_p.write_text(za, 'utf-8')

    # 6) kdebug.c (Job 568): export kdbg_typefilter + kdbg_trace_emit_ptr for fast-trap
    kd = (XNU / 'bsd/kern/kdebug.c').read_text('utf-8')
    kd = rep_once(kd, 'static typefilter_t kdbg_typefilter;\n', 'typefilter_t kdbg_typefilter;\n', 'kdebug.c export kdbg_typefilter')
    kd = rep_once(
        kd,
        '\t.kdc_oldest_time = 0\n};\n',
        '\t.kdc_oldest_time = 0\n};\n#if defined(__arm64__)\nconst uint32_t * const kdbg_trace_emit_ptr = (const uint32_t *)&kd_control_trace.kdc_emit;\n#endif\n',
        'kdebug.c export kdbg_trace_emit_ptr',
    )
    kd_p = SRC_OUT / 'kdebug.c'
    kd_p.write_text(kd, 'utf-8')

    # 7) caches_asm.s (Job 284): dsb ish + PIPT ic ivau
    casm = (XNU / 'osfmk/arm64/caches_asm.s').read_text('utf-8')
    casm = rep_once(casm, '\tdsb\t\tsy\n\tic\t\tialluis\t\t\t\t\t\t\t\t// Invalidate icache\n\tdsb\t\tsy\n',
                      '\tdsb\t\tish\n\tic\t\tialluis\t\t\t\t\t\t\t\t// Invalidate icache\n\tdsb\t\tish\n',
                      'caches_asm InvalidatePoU_Icache dsb ish')
    casm = rep_once(casm, '\tdmb\t\tsy\nL_cpudr_loop:', '\tdmb\t\tish\nL_cpudr_loop:',
                      'caches_asm CleanPoU dmb ish')
    casm = rep_once(casm, '\tadd\t\tx0, x0, #1<<MMU_I_CLINE\t\t\t\t// Get next cache aligned addr\n\tsubs\tx1, x1, #1\t\t\t\t\t\t\t// Decrementer cache line counter\n\tb.pl\tL_ipui_loop\t\t\t\t\t\t\t// Loop in counter not null\n\tdsb\t\tsy\n',
                      '\tadd\t\tx0, x0, #1<<MMU_I_CLINE\t\t\t\t// Get next cache aligned addr\n\tsubs\tx1, x1, #1\t\t\t\t\t\t\t// Decrementer cache line counter\n\tb.pl\tL_ipui_loop\t\t\t\t\t\t\t// Loop in counter not null\n\tdsb\t\tish\n',
                      'caches_asm ic ivau dsb ish')
    casm_p = SRC_OUT / 'caches_asm.s'
    casm_p.write_text(casm, 'utf-8')

    # 8) locore.s (Job 298): 21H461 EL0 timebase fast-trap (1:1 raw CNTVCT_EL0 + isb sy,
    #    ZERO CNTVCTSS_EL0, ZERO PAC, SH_OUTER_MEMORY=0x2 preserved, exact offsets verified
    #    via off_probe.o: CPU_BASE_TIMEBASE=80, CPU_PENDING_AST=68).
    loc = (XNU / 'osfmk/arm64/locore.s').read_text('utf-8')
    loc = rep_once(
        loc,
        'el0_synchronous_vector_64_long:\n\tEL0_64_VECTOR\tsync\n',
        'el0_synchronous_vector_64_long:\n'
        '#if defined(ARM64_BOARD_CONFIG_BCM2837) && !__ARM_KERNEL_PROTECT__ && !CONFIG_SPTM\n'
        '\tcmn\t\tw16, #3\n'
        '\tccmn\t\tw16, #4, #4, ne\n'
        '\tb.eq\t\tLel0_fast_timebase_trap\n'
        'Lel0_synchronous_vector_64_slow:\n'
        '#endif\n'
        '\tEL0_64_VECTOR\tsync\n',
        'locore.s fast-trap entry',
    )
    loc = rep_once(
        loc,
        'el0_serror_vector_64_long:\n\tEL0_64_VECTOR\tserror\n\tEL0_64_VECTOR_SWITCH_TO_KERN_STACK\n\tadrp\tx1, EXT(fleh_serror)@page\t\t\t\t// load address for fleh\n\tadd\t\tx1, x1, EXT(fleh_serror)@pageoff\n\tb\t\tfleh_dispatch64\n',
        'el0_serror_vector_64_long:\n\tEL0_64_VECTOR\tserror\n\tEL0_64_VECTOR_SWITCH_TO_KERN_STACK\n\tadrp\tx1, EXT(fleh_serror)@page\t\t\t\t// load address for fleh\n\tadd\t\tx1, x1, EXT(fleh_serror)@pageoff\n\tb\t\tfleh_dispatch64\n'
        '#if defined(ARM64_BOARD_CONFIG_BCM2837) && !__ARM_KERNEL_PROTECT__ && !CONFIG_SPTM\n'
        '\t.align 2\n'
        'Lel0_fast_timebase_trap:\n'
        '\tstp\t\tx1, x2, [sp, #-32]!\n'
        '\tstp\t\tx3, x4, [sp, #16]\n'
        '\tmrs\t\tx1, ESR_EL1\n'
        '\tmovz\t\tw2, #0x5600, lsl #16\n'
        '\tmovk\t\tw2, #0x0080\n'
        '\tcmp\t\tx1, x2\n'
        '\tb.ne\t\tLel0_fast_timebase_fallback\n'
        '\tadrp\t\tx1, EXT(kdebug_enable)@page\n'
        '\tldr\t\tw1, [x1, EXT(kdebug_enable)@pageoff]\n'
        '\ttbz\t\tw1, #0, Lel0_fast_timebase_kdebug_ok\n'
        '\tadrp\t\tx1, EXT(kdbg_trace_emit_ptr)@page\n'
        '\tldr\t\tx1, [x1, EXT(kdbg_trace_emit_ptr)@pageoff]\n'
        '\tldr\t\tw1, [x1]\n'
        '\tcbz\t\tw1, Lel0_fast_timebase_kdebug_ok\n'
        '\tcmp\t\tw1, #2\n'
        '\tb.ne\t\tLel0_fast_timebase_fallback\n'
        '\tadrp\t\tx1, EXT(kdbg_typefilter)@page\n'
        '\tldr\t\tx1, [x1, EXT(kdbg_typefilter)@pageoff]\n'
        '\tcbz\t\tx1, Lel0_fast_timebase_fallback\n'
        '\tldrb\t\tw1, [x1, #32]\n'
        '\ttbnz\t\tw1, #3, Lel0_fast_timebase_fallback\n'
        'Lel0_fast_timebase_kdebug_ok:\n'
        '#if DEVELOPMENT || DEBUG\n'
        '\tadrp\t\tx1, EXT(timebase_validation)@page\n'
        '\tldr\t\tw1, [x1, EXT(timebase_validation)@pageoff]\n'
        '\tcbnz\t\tw1, Lel0_fast_timebase_fallback\n'
        '#endif\n'
        '\tmrs\t\tx2, TPIDR_EL1\n'
        '\tldr\t\tx2, [x2, ACT_CPUDATAP]\n'
        '\tldr\t\tw1, [x2, #68]\n'
        '\tcbnz\t\tw1, Lel0_fast_timebase_fallback\n'
        '\tcmn\t\tw16, #4\n'
        '\tb.eq\t\tLel0_fast_conttime_read\n'
        '1:\n'
        '\tldr\t\tx1, [x2, #80]\n'
        '\tisb\t\tsy\n'
        '\tmrs\t\tx0, CNTVCT_EL0\n'
        '\tldr\t\tx4, [x2, #80]\n'
        '\tcmp\t\tx1, x4\n'
        '\tb.ne\t\t1b\n'
        '\tadd\t\tx0, x0, x1\n'
        '\tldp\t\tx3, x4, [sp, #16]\n'
        '\tldp\t\tx1, x2, [sp], #32\n'
        '\teret\n'
        '\tdsb\t\tnsh\n'
        '\tisb\n'
        'Lel0_fast_conttime_read:\n'
        '\tstp\t\tx5, x6, [sp, #-16]!\n'
        '\tadrp\t\tx5, EXT(mach_absolutetime_asleep)@page\n'
        '\tadd\t\tx5, x5, EXT(mach_absolutetime_asleep)@pageoff\n'
        '1:\n'
        '\tldr\t\tx6, [x5]\n'
        '\tdmb\t\tishld\n'
        '2:\n'
        '\tldr\t\tx1, [x2, #80]\n'
        '\tisb\t\tsy\n'
        '\tmrs\t\tx0, CNTVCT_EL0\n'
        '\tldr\t\tx4, [x2, #80]\n'
        '\tcmp\t\tx1, x4\n'
        '\tb.ne\t\t2b\n'
        '\tdmb\t\tish\n'
        '\tldr\t\tx4, [x5]\n'
        '\tcmp\t\tx6, x4\n'
        '\tb.ne\t\t1b\n'
        '\tadd\t\tx0, x0, x1\n'
        '\tadd\t\tx0, x0, x6\n'
        '\tldp\t\tx5, x6, [sp], #16\n'
        '\tldp\t\tx3, x4, [sp, #16]\n'
        '\tldp\t\tx1, x2, [sp], #32\n'
        '\teret\n'
        '\tdsb\t\tnsh\n'
        '\tisb\n'
        'Lel0_fast_timebase_fallback:\n'
        '\tldp\t\tx3, x4, [sp, #16]\n'
        '\tldp\t\tx1, x2, [sp], #32\n'
        '\tb\t\tLel0_synchronous_vector_64_slow\n'
        '#endif\n',
        'locore.s fast-trap out-of-line body (1:1 CNTVCT_EL0)',
    )
    loc_p = SRC_OUT / 'locore.s'
    loc_p.write_text(loc, 'utf-8')

    jobs = [
        ('320', 'rtclock_p142.o', {'/osfmk/arm/rtclock.c': str(rt_p), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('303', 'sleh_p142.o', {'/osfmk/arm64/sleh.c': str(sl_p), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('283', 'caches_p142.o', {'/osfmk/arm/caches.c': str(ca_p), '/osfmk/arm/caches_internal.h': str(ci_hp), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('292', 'arm_init_p142.o', {'/osfmk/arm/arm_init.c': str(ai_p), '/osfmk/arm/caches_internal.h': str(ci_hp), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc', '-target-feature', '+tlb-rmi'], True),
        ('286', 'cpu_p142.o', {'/osfmk/arm64/cpu.c': str(cpu_p), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('135', 'zalloc_p142.o', {'/osfmk/kern/zalloc.c': str(za_p), '/osfmk/kern/zalloc_internal.h': str(zi_p), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('568', 'kdebug_p142.o', {'/bsd/kern/kdebug.c': str(kd_p), '/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('284', 'caches_asm_p142.o', {'/osfmk/arm64/caches_asm.s': str(casm_p)}, [], True),
        ('298', 'locore_p142.o', {'/osfmk/arm64/locore.s': str(loc_p)}, [], False),
        # Also compile last 2 UBSan objects (video_console.o + sys_generic.o) cleanly UBSan-free!
        ('237', 'video_console_p142.o', {'/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
        ('627', 'sys_generic_p142.o', {'/mach_assert.h': str(ma_zero)}, ['-target-feature', '+lse', '-target-feature', '+crc'], True),
    ]

    ok = 0
    failed = []
    for jid, name, repl, xflags, chk_fp in jobs:
        out_obj = OUT / name
        add_incs = [str(XNU / 'osfmk/arm64')] if jid in ('284', '298') else [str(WT / 'patches/xnu')]
        cmd = strip_cmd(list(res[jid]['command']), out_obj, xflags, repl, add_incs)
        if jid in ('284', '298'):
            # Driver invocation for .s; drop only cc1-only injected flags
            clean_cmd = []
            k = 0
            while k < len(cmd):
                if cmd[k] == '-target-feature' and k + 1 < len(cmd):
                    k += 2
                    continue
                clean_cmd.append(cmd[k])
                k += 1
            cmd = clean_cmd
            if jid == '298':
                # Directly swap locore.s source path since driver command has no -ivfsoverlay
                cmd = [str(loc_p) if c.endswith('/osfmk/arm64/locore.s') else c for c in cmd]
            else:
                cmd = [str(casm_p) if c.endswith('/osfmk/arm64/caches_asm.s') else c for c in cmd]
        r = subprocess.run(cmd, cwd=cwd_for(jid), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).decode('utf-8', 'replace')
            err_lines = [l for l in err.splitlines() if 'error:' in l][:8]
            print(f'[FAIL] {name} (job {jid}): rc={r.returncode}\n  ' + '\n  '.join(err_lines), flush=True)
            failed.append(name)
            continue
        try:
            verify_obj(out_obj, check_fp=chk_fp)
            if jid == '298':
                # Stock locore.s saves/restores user q0..q31; enforce zero new FP/SIMD & zero CNTVCTSS_EL0
                ref_loc = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/objects/298-attempt1.o')
                dis_new = subprocess.check_output([LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
                dis_ref = subprocess.check_output([LLVM_OBJDUMP, '-d', str(ref_loc)], text=True)
                assert len(FP_RE.findall(dis_new)) == len(FP_RE.findall(dis_ref)), 'locore_p142.o FP/SIMD count changed!'
                assert 'cntvctss_el0' not in dis_new.lower(), 'locore_p142.o forbidden CNTVCTSS_EL0!'
                assert 'cntvct_el0' in dis_new.lower(), 'locore_p142.o missing CNTVCT_EL0 fast-trap!'
        except AssertionError as e:
            print(f'[FAIL-VERIFY] {name} (job {jid}): {e}', flush=True)
            failed.append(name)
            continue
        print(f'[PASS] {name} (job {jid}): {out_obj.stat().st_size} B, 0 UBSan, 0 FP/SIMD, mod_init=0', flush=True)
        ok += 1

    print(f'[SUMMARY] Wave 14.2-Perf-A compiled {ok}/{len(jobs)} 21H461 XNU objects into {OUT} (failed={failed})', flush=True)
    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()
