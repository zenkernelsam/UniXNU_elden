// SPDX-License-Identifier: MIT
// Adapted from UniXNU-sheng/package/BootUiTraceProbe.c for Y700-Elden (SM8750 / 21H461 / Wave 45s2).
// Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func, 0 UCSI writes.
// Stack-hardened for -fwarn-stack-size=512 (Wave 43s1+ gate): all large scratch buffers live in
// lock-protected static storage, keeping every function frame well below 256 B.
// Default-off: requires boot-arg `eui-trace=1` (and optionally `epmu-trace=1`).
#include <kern/task.h>
#include <kern/thread.h>
#include <kern/simple_lock.h>
#include <kern/clock.h>
#include <kern/processor.h>
#include <kern/misc_protos.h>
#include <pexpert/pexpert.h>
#include <machine/machine_routines.h>
#include <arm/thread.h>
#include <vm/vm_map.h>
#include <vm/vm_shared_region.h>
#include <ipc/ipc_space.h>
#include <ipc/ipc_port.h>
#include <string.h>
#include "EldenBootUiTraceCore.h"
#define ELDEN_PMU_IMPL 1
#include "EldenSpringBoardPmu.h"

extern void proc_name(int pid, char *buf, int size);
struct proc;
extern char *proc_best_name(struct proc *p);
extern void elden_usb_log_putc(char c) __attribute__((weak_import));

static int elden_ui_trace_enabled(void)
{
    static int cached = -1;
    if (cached < 0) {
        unsigned val = 0;
        cached = (PE_parse_boot_argn("eui-trace", &val, sizeof(val)) && val == 1u) ? 1 : 0;
    }
    return cached;
}

static void elden_ui_emit(const char *s)
{
    if (!s || !&elden_usb_log_putc) return;
    while (*s) elden_usb_log_putc(*s++);
}

static int elden_read_user(void *ctx, uint64_t addr, void *dst, unsigned size)
{
    return vm_map_read_user((vm_map_t)ctx, addr, dst, size) != KERN_SUCCESS;
}

/* Resolve the Mach IPC receiver PID for a thread blocked in mach_msg2_trap (-47 == UINT64_MAX - 46). */
static void elden_lookup_peer(struct elden_bt_entry *e, ipc_space_t space)
{
    e->peer = -1;
    e->peer_code = 1u;
    if (e->trap != UINT64_MAX - 46ULL) return;
    e->peer_code = 2u;
    unsigned remote_name = (unsigned)e->regs[3];
    if (!remote_name) return;
    e->peer_code = 3u;
    if (!space) return;
    ipc_port_t port = IP_NULL;
    e->peer_code = 4u;
    if (ipc_port_translate_send(space, remote_name, &port) != KERN_SUCCESS) return;
    e->peer = ipc_port_get_receiver_task_locked(port, NULL);
    e->peer_code = (e->regs[1] & 1u) ? 0u : 5u;
    ip_mq_unlock(port);
}

/* Caller must hold thread->sched_lock with interrupts disabled. */
static void elden_kernel_stack_locked(thread_t thread, uint64_t *out, unsigned count)
{
    memset(out, 0, count * sizeof(uint64_t));
    if ((thread->state & (TH_WAIT | TH_RUN | TH_TERMINATE | TH_TERMINATE2)) != TH_WAIT) return;
    const uintptr_t low = thread->kernel_stack;
    const uintptr_t size = kernel_stack_size;
    if (!low) return;
    thread_kernel_state_t state = thread_get_kernel_state(thread);
    if (!state || size < sizeof(*state) || (uintptr_t)state < low ||
        (uintptr_t)state - low > size - sizeof(*state)) {
        return;
    }
    uint64_t fp = state->machine.ss.fp;
    out[0] = state->machine.ss.lr;
    for (unsigned i = 1u; i < count && fp >= low && fp - low <= size - 16u && !(fp & 15u); ++i) {
        const uint64_t *frame = (const uint64_t *)fp;
        out[i] = frame[1];
        const uint64_t next = frame[0];
        if (next <= fp) break;
        fp = next;
    }
}

/* Static scratch protected by g_ui_lock so elden_ui_trace_sample_task stays < 160 B stack. */
static struct elden_bt_entry g_samples[ELDEN_BT_MAX_THREADS];
static uint64_t g_sample_k[ELDEN_BT_MAX_THREADS][ELDEN_BT_KFRAMES];
static unsigned g_sample_state[ELDEN_BT_MAX_THREADS];
static uint64_t g_sample_event[ELDEN_BT_MAX_THREADS];
static char g_ui_hdr[128];
static char g_ui_line[256];
static char g_ui_peer_name[20];
static unsigned g_ui_lock;

/* Sample all threads (up to 64) of `task`, resolve Mach IPC peers, and emit compact CDC lines. */
void elden_ui_trace_sample_task(task_t task, int pid, const char *name, char role_tag)
{
    if (!elden_ui_trace_enabled() || !task || !ml_get_interrupts_enabled()) return;
    if (__atomic_exchange_n(&g_ui_lock, 1u, __ATOMIC_ACQUIRE)) return;
    if (!task_lock_try(task)) {
        __atomic_store_n(&g_ui_lock, 0u, __ATOMIC_RELEASE);
        return;
    }
    vm_map_t map = task->map;
    if (!map) {
        task_unlock(task);
        __atomic_store_n(&g_ui_lock, 0u, __ATOMIC_RELEASE);
        return;
    }
    vm_map_reference(map);
    ipc_space_t space = task->itk_space;
    if (space) is_reference(space);

    unsigned count = 0, visited = 0;
    thread_t thread;
    queue_iterate(&task->threads, thread, thread_t, task_threads) {
        if (visited++ >= ELDEN_BT_MAX_THREADS) break;
        bool irq = ml_set_interrupts_enabled(false);
        if (!simple_lock_try(&thread->sched_lock, &thread_lck_grp)) {
            ml_set_interrupts_enabled(irq);
            continue;
        }
        arm_saved_state_t *state = thread->machine.upcb;
        if (state && is_saved_state64(state)) {
            struct elden_bt_entry *e = &g_samples[count];
            memset(e, 0, sizeof(*e));
            e->index = visited;
            e->role = role_tag;
            e->pc = ELDEN_BT_STRIP_PC((uint64_t)get_saved_state_pc(state));
            e->lr = ELDEN_BT_STRIP_PC((uint64_t)get_saved_state_lr(state));
            e->fp = (uint64_t)get_saved_state_fp(state);
            e->trap = (uint64_t)get_saved_state_reg(state, 16);
            for (unsigned r = 0; r < 8u; ++r) {
                e->regs[r] = (uint64_t)get_saved_state_reg(state, r);
            }
            if ((e->pc && !elden_bt_user_ok(e->pc, 4u)) || (e->lr && !elden_bt_user_ok(e->lr, 4u))) {
                e->error = 2u;
            }
            elden_kernel_stack_locked(thread, g_sample_k[count], ELDEN_BT_KFRAMES);
            g_sample_state[count] = (unsigned)thread->state;
            g_sample_event[count] = (uint64_t)thread->wait_event;
            ++count;
        }
        thread_unlock(thread);
        ml_set_interrupts_enabled(irq);
    }
    task_unlock(task);

    uint32_t slide = 0;
    vm_shared_region_t sr = vm_shared_region_get(task);
    if (sr) {
        slide = sr->sr_slide;
        vm_shared_region_deallocate(sr);
    }

    snprintf(g_ui_hdr, sizeof(g_ui_hdr), "\nELDEN_UITRACE %c pid=%d name=%.24s slide=%x threads=%u\n",
        role_tag, pid, name ? name : "?", slide, count);
    elden_ui_emit(g_ui_hdr);

    for (unsigned i = 0; i < count; ++i) {
        struct elden_bt_entry *e = &g_samples[i];
        elden_lookup_peer(e, space);
        if (!e->error) elden_bt_walk(e, elden_read_user, map);
        /* Emit main thread (index==1) and any thread blocked on another peer PID. */
        if (e->index != 1u && (e->peer <= 1 || e->peer == pid)) continue;
        memset(g_ui_peer_name, 0, sizeof(g_ui_peer_name));
        if (e->peer > 0) proc_name(e->peer, g_ui_peer_name, sizeof(g_ui_peer_name));
        int at = snprintf(g_ui_line, sizeof(g_ui_line),
            "UIT%c#%u st=%x peer=%d(%.16s)/e%u pc=%llx lr=%llx bt",
            e->role, e->index, g_sample_state[i], e->peer, g_ui_peer_name, e->peer_code,
            (unsigned long long)e->pc, (unsigned long long)e->lr);
        for (unsigned f = 0; f < 6u && e->frames[f] && at > 0 && at < (int)sizeof(g_ui_line) - 20; ++f) {
            at += snprintf(g_ui_line + at, sizeof(g_ui_line) - (size_t)at, " %llx",
                (unsigned long long)e->frames[f]);
        }
        if (at > 0 && at < (int)sizeof(g_ui_line) - 2) {
            g_ui_line[at++] = '\n';
            g_ui_line[at] = 0;
        }
        elden_ui_emit(g_ui_line);
    }

    if (space) is_release(space);
    vm_map_deallocate(map);
    __atomic_store_n(&g_ui_lock, 0u, __ATOMIC_RELEASE);
}

/* Pure scalar ASCII case-insensitive substring check (bounded, 0 FP/SIMD). */
static int elden_ascii_lower(int c)
{
    return (c >= 'A' && c <= 'Z') ? (c + ('a' - 'A')) : c;
}

static int elden_str_contains_ci(const char *haystack, const char *needle)
{
    if (!haystack || !needle || !needle[0]) return 0;
    for (unsigned i = 0; i < 128u && haystack[i]; ++i) {
        unsigned j = 0;
        while (j < 64u && needle[j] && haystack[i + j] &&
               elden_ascii_lower((unsigned char)haystack[i + j]) ==
               elden_ascii_lower((unsigned char)needle[j])) {
            ++j;
        }
        if (!needle[j]) return 1;
    }
    return 0;
}

static __attribute__((noinline)) int elden_kthread_format(
    char *out, unsigned size, int pid, const char *label, unsigned tcount,
    unsigned state, int pri, uint64_t pc, uint64_t lr, uint64_t event,
    const uint64_t *kframes, unsigned nk)
{
    if (!out || size < 16u) return -1;
    const unsigned lim = size - 3u; /* reserve space for "\r\n\0" */
    int at = snprintf(out, lim,
        "ELDEN_KTHREAD p%d %.24s t=%u st=%x pri=%d pc=%llx lr=%llx ev=%llx k",
        pid, (label && label[0]) ? label : "?", tcount, state, pri,
        (unsigned long long)pc, (unsigned long long)lr,
        (unsigned long long)VM_KERNEL_UNSLIDE_OR_PERM(event));
    if (at < 0) at = 0;
    if ((unsigned)at >= lim) at = (int)(lim - 1u);
    for (unsigned i = 0; i < nk && kframes[i] && (unsigned)at + 18u < lim; ++i) {
        int w = snprintf(out + at, lim - (unsigned)at, " %llx",
            (unsigned long long)VM_KERNEL_UNSLIDE(kframes[i]));
        if (w <= 0) break;
        at += w;
        if ((unsigned)at >= lim) { at = (int)(lim - 1u); break; }
    }
    out[at++] = '\r';
    out[at++] = '\n';
    out[at] = 0;
    return 0;
}

/* Phase 1: Match kernel_task threads by exact #<tid>, exact/substring name, or kernel_task itself. */
static __attribute__((noinline)) int elden_kthread_scan_kernel(
    const char *needle, int want_ktask, char *out, unsigned size)
{
    if (!kernel_task || !task_lock_try(kernel_task)) return -1;
    uint64_t target_tid = 0ull;
    if (needle[0] == '#' && needle[1] >= '0' && needle[1] <= '9') {
        uint64_t parsed = 0ull;
        unsigned i = 1u;
        for (; needle[i] >= '0' && needle[i] <= '9' && i < 21u; ++i) {
            parsed = parsed * 10ull + (uint64_t)(needle[i] - '0');
        }
        if (needle[i] == 0) target_tid = parsed;
    }
    uint64_t best_frames[6] = {0};
    char tn[48];
    char best_name[48];
    best_name[0] = 0;
    unsigned best_state = 0, tcount = 0, visited = 0;
    int best_pri = 0, best_rank = 0;
    uint64_t best_event = 0;
    thread_t thread;

    queue_iterate(&kernel_task->threads, thread, thread_t, task_threads) {
        if (++visited > 256u) break;
        ++tcount;
        tn[0] = 0;
        thread_get_thread_name(thread, tn);
        int rank = 0;
        if (target_tid != 0ull && thread->thread_id == target_tid) {
            rank = 4; /* exact kernel thread_id */
        } else if (target_tid == 0ull && tn[0] && strcmp(tn, needle) == 0) {
            rank = 3; /* exact kernel thread name */
        } else if (target_tid == 0ull && tn[0] && elden_str_contains_ci(tn, needle)) {
            rank = 2; /* substring kernel thread name */
        } else if (target_tid == 0ull && want_ktask && best_rank == 0) {
            rank = 1; /* kernel_task representative thread */
        }
        if (rank <= best_rank) continue;

        uint64_t frames[6] = {0};
        unsigned state = 0;
        int pri = 0;
        uint64_t event = 0;
        int got = 0;
        bool irq = ml_set_interrupts_enabled(false);
        if (simple_lock_try(&thread->sched_lock, &thread_lck_grp)) {
            elden_kernel_stack_locked(thread, frames, 6u);
            state = (unsigned)thread->state;
            pri = thread->sched_pri;
            event = (uint64_t)thread->wait_event;
            thread_unlock(thread);
            got = 1;
        }
        ml_set_interrupts_enabled(irq);
        if (!got) continue;

        best_rank = rank;
        best_state = state;
        best_pri = pri;
        best_event = event;
        memcpy(best_frames, frames, sizeof(best_frames));
        strlcpy(best_name,
                (rank == 4) ? (tn[0] ? tn : needle) :
                ((rank == 1 && !tn[0]) ? "kernel_task" : (tn[0] ? tn : "kernel_task")),
                sizeof(best_name));
        if (best_rank >= 3) break;
    }
    task_unlock(kernel_task);

    if (best_rank == 0) return -1;
    const uint64_t kpc = best_frames[0] ? (uint64_t)VM_KERNEL_UNSLIDE(best_frames[0]) : 0ull;
    const uint64_t klr = best_frames[1] ? (uint64_t)VM_KERNEL_UNSLIDE(best_frames[1]) : 0ull;
    return elden_kthread_format(out, size, 0, best_name, tcount,
        best_state, best_pri, kpc, klr, best_event, best_frames, 6u);
}

/* Phase 2: Match any XNU task by exact #<tid> OR exact/substring BSD proc name without holding long locks. */
static __attribute__((noinline)) int elden_kthread_scan_tasks(
    const char *needle, char *out, unsigned size)
{
    uint64_t target_tid = 0ull;
    if (needle[0] == '#' && needle[1] >= '0' && needle[1] <= '9') {
        uint64_t parsed = 0ull;
        unsigned i = 1u;
        for (; needle[i] >= '0' && needle[i] <= '9' && i < 21u; ++i) {
            parsed = parsed * 10ull + (uint64_t)(needle[i] - '0');
        }
        if (needle[i] == 0) target_tid = parsed;
    }

    if (target_tid != 0ull) {
        if (!lck_mtx_try_lock(&tasks_threads_lock)) return -1;
        uint64_t kframes[4] = {0};
        uint64_t upc = 0, ulr = 0, event = 0;
        unsigned state = 0, tcount = 0, visited = 0;
        int pri = 0, matched_pid = -1, got = 0;
        char matched_name[32];
        matched_name[0] = 0;
        task_t t;
        queue_iterate(&tasks, t, task_t, tasks) {
            if (++visited > 256u) break;
            if (!t || t == kernel_task) continue;
            if (!task_lock_try(t)) continue;
            unsigned tvis = 0, tc = 0;
            int found = 0;
            thread_t thread;
            queue_iterate(&t->threads, thread, thread_t, task_threads) {
                if (++tvis > 64u) break;
                ++tc;
                if (thread->thread_id != target_tid) continue;
                bool irq = ml_set_interrupts_enabled(false);
                if (simple_lock_try(&thread->sched_lock, &thread_lck_grp)) {
                    arm_saved_state_t *st = thread->machine.upcb;
                    if (st && is_saved_state64(st)) {
                        upc = ELDEN_BT_STRIP_PC((uint64_t)get_saved_state_pc(st));
                        ulr = ELDEN_BT_STRIP_PC((uint64_t)get_saved_state_lr(st));
                    }
                    elden_kernel_stack_locked(thread, kframes, 4u);
                    state = (unsigned)thread->state;
                    pri = thread->sched_pri;
                    event = (uint64_t)thread->wait_event;
                    thread_unlock(thread);
                    got = 1;
                }
                ml_set_interrupts_enabled(irq);
                found = 1;
                break;
            }
            if (found) {
                struct proc *p = (struct proc *)get_bsdtask_info(t);
                const char *pname = p ? proc_best_name(p) : NULL;
                strlcpy(matched_name, (pname && pname[0]) ? pname : "?", sizeof(matched_name));
                matched_pid = task_pid(t);
                tcount = tc;
            }
            task_unlock(t);
            if (found) break;
        }
        lck_mtx_unlock(&tasks_threads_lock);
        if (!got) return -1;
        return elden_kthread_format(out, size, matched_pid, matched_name, tcount,
            state, pri, upc, ulr, event, kframes, 4u);
    }

    if (!lck_mtx_try_lock(&tasks_threads_lock)) return -1;
    task_t matched = TASK_NULL;
    int matched_pid = -1;
    int best_rank = 0;
    char matched_name[32];
    matched_name[0] = 0;
    unsigned visited = 0;
    task_t t;

    queue_iterate(&tasks, t, task_t, tasks) {
        if (++visited > 256u) break;
        if (!t || t == kernel_task) continue;
        struct proc *p = (struct proc *)get_bsdtask_info(t);
        const char *pname = p ? proc_best_name(p) : NULL;
        if (!pname || !pname[0]) continue;
        int rank = 0;
        if (strcmp(pname, needle) == 0) {
            rank = 2; /* exact proc name */
        } else if (elden_str_contains_ci(pname, needle)) {
            rank = 1; /* substring proc name */
        }
        if (rank <= best_rank) continue;
        best_rank = rank;
        matched = t;
        strlcpy(matched_name, pname, sizeof(matched_name));
        matched_pid = task_pid(t);
        if (best_rank == 2) break;
    }
    if (matched != TASK_NULL) task_reference(matched);
    lck_mtx_unlock(&tasks_threads_lock);

    if (matched == TASK_NULL) return -1;

    uint64_t kframes[4] = {0};
    uint64_t upc = 0, ulr = 0, event = 0;
    unsigned state = 0, tcount = 0, tvis = 0;
    int pri = 0, got = 0;

    if (task_lock_try(matched)) {
        thread_t thread;
        queue_iterate(&matched->threads, thread, thread_t, task_threads) {
            if (++tvis > 64u) break;
            ++tcount;
            if (got) continue;
            bool irq = ml_set_interrupts_enabled(false);
            if (simple_lock_try(&thread->sched_lock, &thread_lck_grp)) {
                arm_saved_state_t *st = thread->machine.upcb;
                if (st && is_saved_state64(st)) {
                    upc = ELDEN_BT_STRIP_PC((uint64_t)get_saved_state_pc(st));
                    ulr = ELDEN_BT_STRIP_PC((uint64_t)get_saved_state_lr(st));
                }
                elden_kernel_stack_locked(thread, kframes, 4u);
                state = (unsigned)thread->state;
                pri = thread->sched_pri;
                event = (uint64_t)thread->wait_event;
                thread_unlock(thread);
                got = 1;
            }
            ml_set_interrupts_enabled(irq);
        }
        task_unlock(matched);
    }
    task_deallocate(matched);

    if (!got) return -1;
    return elden_kthread_format(out, size, matched_pid, matched_name, tcount,
        state, pri, upc, ulr, event, kframes, 4u);
}

/* Inspect a named kernel thread OR user-space process (exact or substring) without halting. */
int elden_kthread_report(const char *name, char *out, unsigned size)
{
    if (!name || !out || size < 16u) return -1;
    out[0] = 0;

    while (*name == ' ' || *name == '\t') ++name;
    char needle[48];
    unsigned nlen = 0;
    while (name[nlen] && name[nlen] != '\r' && name[nlen] != '\n' && nlen < sizeof(needle) - 1u) {
        needle[nlen] = name[nlen];
        ++nlen;
    }
    while (nlen > 0 && (needle[nlen - 1u] == ' ' || needle[nlen - 1u] == '\t')) --nlen;
    needle[nlen] = 0;
    if (nlen == 0) return -1;

    const int want_ktask = (nlen >= 4u && elden_str_contains_ci("kernel_task", needle)) ? 1 : 0;
    if (elden_kthread_scan_kernel(needle, want_ktask, out, size) == 0) return 0;
    return elden_kthread_scan_tasks(needle, out, size);
}
