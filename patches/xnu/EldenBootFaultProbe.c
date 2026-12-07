// SPDX-License-Identifier: MIT
// Adapted from UniXNU-sheng/package/BootFaultProbe.c for Y700-Elden (SM8750 / iPadOS 21H461 / xnu-10063.141.1).
// Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func, 0 UCSI/MMIO writes.
// Default-off: enabled only when boot-arg `efault-probe=1` is present.
// No allocation, process traversal, user-memory access or blocking in the EL0 trap path.
#include <kern/task.h>
#include <kern/thread.h>
#include <arm/thread.h>
#include <kern/misc_protos.h>
#include <kdp/kdp_dyld.h>
#include <pexpert/pexpert.h>
#include <string.h>
#include <vm/vm_map.h>
#include <vm/vm_shared_region.h>
#if __has_include(<vm/vm_map_xnu.h>)
#include <vm/vm_map_xnu.h>
#endif
#if __has_include(<vm/vm_map_internal.h>)
#include <vm/vm_map_internal.h>
#endif

extern int proc_selfpid(void);
extern void proc_selfname(char *, int);
extern void elden_usb_log_putc(char c) __attribute__((weak_import));

static int elden_fault_probe_enabled(void)
{
    static int cached = -1;
    if (cached < 0) {
        unsigned val = 0;
        cached = (PE_parse_boot_argn("efault-probe", &val, sizeof(val)) && val == 1u) ? 1 : 0;
    }
    return cached;
}

static void elden_fault_emit(const char *s)
{
    if (!s || !&elden_usb_log_putc) return;
    while (*s) elden_usb_log_putc(*s++);
}

static uint64_t elden_current_shared_slide(void)
{
    vm_shared_region_t sr = vm_shared_region_get(current_task());
    uint64_t slide = 0;
    if (sr) {
        slide = (uint64_t)sr->sr_slide;
        vm_shared_region_deallocate(sr);
    }
    return slide;
}

struct elden_fault_record {
    unsigned valid;
    int pid;
    char name[32];
    uint64_t pc, lr, sp, fp, esr, far, slide, x[29];
};

static struct elden_fault_record g_faults[8];
static unsigned g_fault_lock, g_fault_count;

static void capture_exception(void *saved, unsigned esr, uint64_t far)
{
    if (!elden_fault_probe_enabled()) return;
    arm_saved_state_t *state = (arm_saved_state_t *)saved;
    if (!state || !is_saved_state64(state)) return;
    if (__atomic_exchange_n(&g_fault_lock, 1u, __ATOMIC_ACQUIRE)) return;
    struct elden_fault_record *f = &g_faults[g_fault_count++ & 7u];
    f->valid = 0;
    f->pid = proc_selfpid();
    proc_selfname(f->name, sizeof(f->name));
    f->pc = (uint64_t)get_saved_state_pc(state);
    f->lr = (uint64_t)get_saved_state_lr(state);
    f->sp = (uint64_t)get_saved_state_sp(state);
    f->fp = (uint64_t)get_saved_state_fp(state);
    f->esr = esr;
    f->far = far;
    f->slide = 0; /* Populated safely outside trap path in exit_fault(). */
    for (unsigned i = 0; i < 29u; ++i) {
        f->x[i] = (uint64_t)get_saved_state_reg(state, i);
    }
    f->valid = 1;
    __atomic_store_n(&g_fault_lock, 0u, __ATOMIC_RELEASE);
}

void elden_fault_user_breakpoint(void *saved, unsigned esr) { capture_exception(saved, esr, 0); }
void elden_fault_user_abort(void *saved, unsigned esr, uint64_t far) { capture_exception(saved, esr, far); }

/* Format saved trap + up to 12 FP backtrace frames for the exiting task. */
void elden_fault_exit_report(int pid, unsigned signal, char *out, unsigned long capacity)
{
    if (!capacity) return;
    out[0] = 0;
    if (!elden_fault_probe_enabled()) return;
    struct elden_fault_record f;
    memset(&f, 0, sizeof(f));
    if (__atomic_exchange_n(&g_fault_lock, 1u, __ATOMIC_ACQUIRE)) return;
    for (unsigned n = 0; n < 8u && n < g_fault_count; ++n) {
        struct elden_fault_record *cand = &g_faults[(g_fault_count - 1u - n) & 7u];
        if (cand->valid && cand->pid == pid) {
            f = *cand;
            break;
        }
    }
    __atomic_store_n(&g_fault_lock, 0u, __ATOMIC_RELEASE);

    if (!f.valid && pid == proc_selfpid()) {
        arm_saved_state_t *state = find_user_regs(current_thread());
        if (state && is_saved_state64(state)) {
            f.valid = 1;
            f.pid = pid;
            proc_selfname(f.name, sizeof(f.name));
            f.pc = (uint64_t)get_saved_state_pc(state);
            f.lr = (uint64_t)get_saved_state_lr(state);
            f.sp = (uint64_t)get_saved_state_sp(state);
            f.fp = (uint64_t)get_saved_state_fp(state);
        }
    }
    if (!f.valid) return;
    if (pid == proc_selfpid()) {
        f.slide = elden_current_shared_slide();
    }

    int n = snprintf(out, capacity,
        "ELDEN_FAULT_EXIT p%d %.20s sig%u PC%llx LR%llx E%llx F%llx +%llx bt",
        f.pid, f.name, signal,
        (unsigned long long)f.pc, (unsigned long long)f.lr,
        (unsigned long long)f.esr, (unsigned long long)f.far,
        (unsigned long long)f.slide);
    if (n < 0 || (unsigned long)n >= capacity) return;

    if (pid == proc_selfpid()) {
        uint64_t frame = f.fp;
        unsigned long pos = (unsigned long)n;
        for (unsigned depth = 0; depth < 12u && frame && !(frame & 15u) && pos + 18u < capacity; ++depth) {
            uint64_t pair[2];
            if (copyin(frame, pair, sizeof(pair))) break;
            int w = snprintf(out + pos, capacity - pos, " %llx", (unsigned long long)pair[1]);
            if (w <= 0) break;
            pos += (unsigned long)w;
            if (pair[0] <= frame || pair[0] - frame > 1048576u) break;
            frame = pair[0];
        }
    }
}

/* Scan writable malloc regions (user_tag 1..11, max 160 MiB) on SIGABRT (6) to extract
 * ObjC "*** Terminating app due to uncaught exception 'X', reason: 'Y'" and SHENGTHROW lines. */
#define ELDEN_REASON_CHUNK 65536u
static char g_reason_chunk[ELDEN_REASON_CHUNK + 1u];
static volatile int g_reason_busy;
char elden_fault_throw_text[330];

void elden_fault_exit_reason(int pid, unsigned signal, char *out, unsigned long capacity)
{
    if (!capacity) return;
    out[0] = 0;
    if (!elden_fault_probe_enabled()) return;
    if (signal != 6u || pid != proc_selfpid() ||
        __atomic_exchange_n(&g_reason_busy, 1, __ATOMIC_ACQUIRE)) {
        return;
    }
    vm_map_t map = current_map();
    vm_map_offset_t addr = 0;
    uint64_t scanned = 0;
    int best = 0;
    int thrown = 0;
    elden_fault_throw_text[0] = 0;

    while (scanned < (160ULL << 20) && (best < 2 || !thrown)) {
        vm_map_size_t size = 0;
        natural_t depth = 0;
        vm_region_submap_info_data_64_t info;
        mach_msg_type_number_t count = VM_REGION_SUBMAP_INFO_V2_COUNT_64;
        if (vm_map_region_recurse_64(map, &addr, &size, &depth,
                (vm_region_submap_info_64_t)&info, &count) != KERN_SUCCESS) {
            break;
        }
        vm_map_offset_t base = addr;
        addr += size;
        if (info.is_submap ||
            (info.protection & (VM_PROT_READ | VM_PROT_WRITE)) != (VM_PROT_READ | VM_PROT_WRITE) ||
            info.user_tag < 1 || info.user_tag > 11) {
            continue;
        }
        for (vm_map_offset_t off = 0; off < size && (best < 2 || !thrown); off += ELDEN_REASON_CHUNK) {
            unsigned long len = (size - off) < ELDEN_REASON_CHUNK
                ? (unsigned long)(size - off) : ELDEN_REASON_CHUNK;
            if (copyin((user_addr_t)(base + off), g_reason_chunk, len)) continue;
            scanned += len;
            unsigned long start = 0;
            for (unsigned long i = 0; i <= len; ++i) {
                int ok = (i < len) &&
                         ((unsigned char)g_reason_chunk[i] >= 0x20u) &&
                         ((unsigned char)g_reason_chunk[i] < 0x7fu);
                if (ok) continue;
                unsigned long run = i - start;
                if (run >= 24u) {
                    char saved = g_reason_chunk[i];
                    g_reason_chunk[i] = 0;
                    if (!thrown && run >= 32u && !strncmp(g_reason_chunk + start, "SHENGTHROW ", 11)) {
                        unsigned long m = run < sizeof(elden_fault_throw_text) - 1u
                            ? run : sizeof(elden_fault_throw_text) - 1u;
                        memcpy(elden_fault_throw_text, g_reason_chunk + start, m);
                        elden_fault_throw_text[m] = 0;
                        thrown = 1;
                    }
                    int rank = strnstr(g_reason_chunk + start, "uncaught exception", run) ? 2 :
                               strnstr(g_reason_chunk + start, "reason: ", run) ? 1 : 0;
                    if (rank > best) {
                        unsigned long m = run < capacity - 1u ? run : capacity - 1u;
                        memcpy(out, g_reason_chunk + start, m);
                        out[m] = 0;
                        best = rank;
                    }
                    g_reason_chunk[i] = saved;
                    if (best >= 2 && thrown) break;
                }
                start = i + 1u;
            }
        }
    }
    __atomic_store_n(&g_reason_busy, 0, __ATOMIC_RELEASE);
}

/* Unified entry called from bsd/kern/kern_exit.c:proc_prepareexit(). */
void elden_fault_proc_exit(int pid, unsigned signal)
{
    if (!elden_fault_probe_enabled() || signal == 0u) return;
    char line[384];
    elden_fault_exit_report(pid, signal, line, sizeof(line));
    if (line[0]) {
        elden_fault_emit("\n");
        elden_fault_emit(line);
        elden_fault_emit("\n");
    }
    if (signal == 6u) {
        char reason[320];
        elden_fault_exit_reason(pid, signal, reason, sizeof(reason));
        if (reason[0]) {
            char rline[384];
            snprintf(rline, sizeof(rline), "ELDEN_FAULT_REASON p%d %.320s\n", pid, reason);
            elden_fault_emit(rline);
        }
        if (elden_fault_throw_text[0]) {
            char tline[384];
            snprintf(tline, sizeof(tline), "ELDEN_FAULT_THROW p%d %.320s\n", pid, elden_fault_throw_text);
            elden_fault_emit(tline);
        }
    }
}
