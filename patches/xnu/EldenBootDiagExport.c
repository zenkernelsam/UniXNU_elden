// SPDX-License-Identifier: MIT
// Adapted from UniXNU-sheng/package/BootDiagExport.c for Y700-Elden (SM8750 / 21H461 / Wave 45s2).
// Pure scalar ARM64 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func, 0 UCSI writes.
// Stack-hardened for -fwarn-stack-size=512 (Wave 43s1+ gate): struct vnode_attr allocated on heap,
// all line buffers <= 192 B, keeping every function frame well below 300 B.
// Default-off:
//   - `cache-log=1`: tails /private/var/log/com.apple.xpc.launchd/launchd_cache_loader.log every 4s (stops at 120s)
//   - `ediag-export=1`: enables VFS CrashReporter / DiagnosticReports listing & bounded CDC tail
//   - `elat1=1`: allocates LAT1 binary latency ring (72 B/row, compatible with sheng-springboard-profile.py)
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/proc.h>
#include <sys/vnode.h>
#include <sys/uio.h>
#include <sys/dirent.h>
#include <sys/fcntl.h>
#include <sys/kauth.h>
#include <sys/sysctl.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <stdint.h>
#include <string.h>

extern void elden_usb_log_putc(char c) __attribute__((weak_import));
extern uint64_t mach_absolute_time(void);
extern void absolutetime_to_nanoseconds(uint64_t, uint64_t *);

static void elden_diag_emit(const char *s)
{
    if (!s || !&elden_usb_log_putc) return;
    while (*s) elden_usb_log_putc(*s++);
}

static void elden_diag_emitf(const char *prefix, const char *data, int len)
{
    if (!&elden_usb_log_putc) return;
    if (prefix) elden_diag_emit(prefix);
    for (int i = 0; i < len; ++i) elden_usb_log_putc(data[i]);
    elden_usb_log_putc('\n');
}

/* 1) Opt-in VFS tail of launchd_cache_loader.log (`cache-log=1`). Zero I/O when disabled. */
void elden_cache_loader_log_tick(unsigned now_sec)
{
    static int enabled = -1, last_err = -1;
    static unsigned next_read = 0;
    static uint64_t last_size = UINT64_MAX;
    static struct timespec last_mtime;
    static char *buf = NULL;
    static char hdr[160];
    enum { kCap = 8192 };

    if (enabled < 0) {
        uint32_t v = 0;
        enabled = (PE_parse_boot_argn("cache-log", &v, sizeof(v)) && v == 1u) ? 1 : 0;
    }
    if (!enabled || !&elden_usb_log_putc) return;
    if (now_sec > 120u) {
        if (buf) { IOFreeData(buf, kCap); buf = NULL; }
        return;
    }
    if (now_sec < 10u || now_sec < next_read) return;
    next_read = now_sec + 4u;

    struct vnode_attr *va = (struct vnode_attr *)IOMallocData(sizeof(*va));
    if (!va) return;
    vfs_context_t ctx = vfs_context_kernel();
    vnode_t vp = NULLVP;
    const char *path = "/private/var/log/com.apple.xpc.launchd/launchd_cache_loader.log";
    int err = vnode_open(path, FREAD, 0, 0, &vp, ctx);
    VATTR_INIT(va);
    VATTR_WANTED(va, va_data_size);
    VATTR_WANTED(va, va_modify_time);
    if (!err) err = vnode_getattr(vp, va, ctx);
    if (!err && (va->va_data_size != last_size ||
                 va->va_modify_time.tv_sec != last_mtime.tv_sec ||
                 va->va_modify_time.tv_nsec != last_mtime.tv_nsec)) {
        if (!buf) buf = (char *)IOMallocData(kCap);
        if (!buf) {
            err = ENOMEM;
        } else {
            uint64_t off = va->va_data_size > kCap ? va->va_data_size - kCap : 0;
            int len = (int)(va->va_data_size - off);
            int resid = len;
            err = vn_rdwr(UIO_READ, vp, buf, len, (off_t)off, UIO_SYSSPACE,
                IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
            if (!err && resid >= 0 && resid <= len) {
                len -= resid;
                last_size = va->va_data_size;
                last_mtime = va->va_modify_time;
                snprintf(hdr, sizeof(hdr),
                    "\nELDEN_CACHE_LOG size=%llu off=%llu bytes=%d\n",
                    (unsigned long long)last_size, (unsigned long long)off, len);
                elden_diag_emit(hdr);
                for (int at = 0; at < len;) {
                    int n = 0;
                    while (at + n < len && n < 96 && buf[at + n] != '\n') ++n;
                    if (n > 0) elden_diag_emitf("CLOG: ", buf + at, n);
                    at += n;
                    if (at < len && buf[at] == '\n') ++at;
                }
            } else if (!err) {
                err = EIO;
            }
        }
    }
    if (vp) vnode_close(vp, FREAD, ctx);
    IOFreeData(va, sizeof(*va));
    if (err != last_err) {
        last_err = err;
        snprintf(hdr, sizeof(hdr), "\nELDEN_CACHE_LOG status=%d\n", err);
        elden_diag_emit(hdr);
    }
}

/* 2) On-demand VFS CrashReporter / DiagnosticReports tail over CDC (`ediag-export=1`). */
static const char *const kCrashRoots[] = {
    "/private/var/mobile/Library/Logs/CrashReporter",
    "/private/var/root/Library/Logs/CrashReporter",
    "/Library/Logs/DiagnosticReports",
};

int elden_diag_dump_file_tail(const char *path, unsigned max_bytes)
{
    uint32_t en = 0;
    if (!PE_parse_boot_argn("ediag-export", &en, sizeof(en)) || en != 1u) return EPERM;
    if (!path || path[0] != '/' || max_bytes == 0) return EINVAL;
    if (max_bytes > 16384u) max_bytes = 16384u;

    struct vnode_attr *va = (struct vnode_attr *)IOMallocData(sizeof(*va));
    if (!va) return ENOMEM;
    vfs_context_t ctx = vfs_context_kernel();
    vnode_t vp = NULLVP;
    int err = vnode_open(path, FREAD, 0, 0, &vp, ctx);
    if (err) {
        IOFreeData(va, sizeof(*va));
        return err;
    }
    VATTR_INIT(va);
    VATTR_WANTED(va, va_data_size);
    err = vnode_getattr(vp, va, ctx);
    if (!err) {
        char *buf = (char *)IOMallocData(max_bytes);
        if (!buf) {
            err = ENOMEM;
        } else {
            uint64_t off = va->va_data_size > max_bytes ? va->va_data_size - max_bytes : 0;
            int len = (int)(va->va_data_size - off);
            int resid = len;
            err = vn_rdwr(UIO_READ, vp, buf, len, (off_t)off, UIO_SYSSPACE,
                IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
            if (!err && resid >= 0 && resid <= len) {
                len -= resid;
                char hdr[192];
                snprintf(hdr, sizeof(hdr), "\nELDEN_DIAG_FILE path=%.112s size=%llu tail=%d\n",
                    path, (unsigned long long)va->va_data_size, len);
                elden_diag_emit(hdr);
                for (int at = 0; at < len;) {
                    int n = 0;
                    while (at + n < len && n < 120 && buf[at + n] != '\n') ++n;
                    if (n > 0) elden_diag_emitf("DIAG: ", buf + at, n);
                    at += n;
                    if (at < len && buf[at] == '\n') ++at;
                }
            }
            IOFreeData(buf, max_bytes);
        }
    }
    vnode_close(vp, FREAD, ctx);
    IOFreeData(va, sizeof(*va));
    return err;
}

void elden_diag_list_crash_roots(void)
{
    uint32_t en = 0;
    if (!PE_parse_boot_argn("ediag-export", &en, sizeof(en)) || en != 1u) return;
    vfs_context_t ctx = vfs_context_kernel();
    char *buf = (char *)IOMallocData(4096);
    if (!buf) return;
    for (unsigned r = 0; r < sizeof(kCrashRoots) / sizeof(kCrashRoots[0]); ++r) {
        vnode_t dir = NULLVP;
        if (vnode_lookup(kCrashRoots[r], 0, &dir, ctx) != 0) continue;
        if (vnode_vtype(dir) == VDIR) {
            off_t off = 0;
            int eof = 0;
            while (!eof) {
                uio_t uio = uio_create(1, off, UIO_SYSSPACE, UIO_READ);
                if (!uio) break;
                uio_addiov(uio, CAST_USER_ADDR_T(buf), 4096);
                int count = 0;
                int err = VNOP_READDIR(dir, uio, 0, &eof, &count, ctx);
                size_t got = 4096u - (size_t)uio_resid(uio);
                off = uio_offset(uio);
                uio_free(uio);
                if (err || !got) break;
                for (size_t at = 0; at + offsetof(struct dirent, d_name) <= got;) {
                    const struct dirent *d = (const struct dirent *)(buf + at);
                    if (!d->d_reclen) { eof = 1; break; }
                    at += d->d_reclen;
                    if (!d->d_ino || d->d_type != DT_REG) continue;
                    char line[192];
                    snprintf(line, sizeof(line), "CRASH_FILE %s/%.*s\n",
                        kCrashRoots[r], (int)d->d_namlen, d->d_name);
                    elden_diag_emit(line);
                }
            }
        }
        vnode_put(dir);
    }
    IOFreeData(buf, 4096);
}

/* 3) LAT1 binary latency ring (72B/row, 16B header "LAT1") compatible with sheng-springboard-profile.py.
 *    Default-off: allocated only when boot-arg `elat1=1` is present. */
struct elden_lat1_header {
    char magic[4];
    uint32_t total, count, dropped;
};
struct elden_lat1_row {
    uint64_t us, tid;
    uint32_t kind, pid;
    uint64_t a, b, c, d, e, f;
};
_Static_assert(sizeof(struct elden_lat1_header) == 16, "LAT1 header");
_Static_assert(sizeof(struct elden_lat1_row) == 72, "LAT1 row");

enum { kLat1Slots = 65536u }; /* 4.5 MiB default-off ring */
static struct elden_lat1_row *g_lat1_ring;
static volatile uint32_t g_lat1_total, g_lat1_dropped;
static int g_lat1_enabled = -1;

void elden_lat1_start(void)
{
    if (g_lat1_enabled >= 0) return;
    uint32_t v = 0;
    if (!PE_parse_boot_argn("elat1", &v, sizeof(v)) || v != 1u) {
        g_lat1_enabled = 0;
        return;
    }
    g_lat1_ring = (struct elden_lat1_row *)IOMallocAligned(
        sizeof(struct elden_lat1_row) * kLat1Slots, PAGE_SIZE);
    if (g_lat1_ring) {
        memset(g_lat1_ring, 0, sizeof(struct elden_lat1_row) * kLat1Slots);
        g_lat1_enabled = 1;
    } else {
        g_lat1_enabled = 0;
    }
}

void elden_lat1_record(uint32_t kind, int pid, uint64_t tid,
                       uint64_t a, uint64_t b, uint64_t c, uint64_t d, uint64_t e, uint64_t f)
{
    if (g_lat1_enabled != 1 || !g_lat1_ring) return;
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    uint32_t idx = __atomic_fetch_add(&g_lat1_total, 1u, __ATOMIC_RELAXED);
    struct elden_lat1_row *row = &g_lat1_ring[idx & (kLat1Slots - 1u)];
    row->us = ns / 1000u;
    row->tid = tid;
    row->kind = kind;
    row->pid = (uint32_t)pid;
    row->a = a; row->b = b; row->c = c; row->d = d; row->e = e; row->f = f;
}

uint32_t elden_lat1_snapshot(void *out, uint32_t max_bytes)
{
    if (g_lat1_enabled != 1 || !g_lat1_ring || !out || max_bytes < 16u) return 0;
    uint32_t total = __atomic_load_n(&g_lat1_total, __ATOMIC_ACQUIRE);
    uint32_t count = total > kLat1Slots ? kLat1Slots : total;
    uint32_t max_rows = (max_bytes - 16u) / (uint32_t)sizeof(struct elden_lat1_row);
    if (count > max_rows) count = max_rows;
    struct elden_lat1_header hdr = { {'L','A','T','1'}, total, count, g_lat1_dropped };
    memcpy(out, &hdr, sizeof(hdr));
    struct elden_lat1_row *dst = (struct elden_lat1_row *)((uint8_t *)out + sizeof(hdr));
    uint32_t start = total - count;
    for (uint32_t i = 0; i < count; ++i) {
        dst[i] = g_lat1_ring[(start + i) & (kLat1Slots - 1u)];
    }
    return (uint32_t)sizeof(hdr) + count * (uint32_t)sizeof(struct elden_lat1_row);
}
