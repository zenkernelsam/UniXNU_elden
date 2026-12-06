#!/usr/bin/env python3
"""Wave 29x8 Build (TRIPLE ROOT-CAUSE FIX: Auto-Rotation 10B 0xff15/0x02 + Wi-Fi M1 Session Guard + BT Pref Reset):
1. AUTO-ROTATION 100% DISASSEMBLY-PROVEN FIX (drivers/EldenMotion/SensorPageHid.{c,h} -> libEldenMotion.a):
   - Disassembly of 21H461 CoreMotion CLOrientationNotifier::onIohidEvent (dyld_shared_cache_arm64.05
     @ 0x1941e155c -> 0x194241298 -> notifyAOO @ 0x1941e5564) proved:
       * onIohidEvent calls 0x194241298(event) which reads IOHIDEventGetChildren(event)[0],
         checks VendorDefined UsagePage==0xff15, Usage==0x02, DataLength==8, and loads uint64_t timestamp!
       * notifyAOO then compares last_ts (0) >= timestamp; without the 8-byte 0xff15/0x02 child event,
         0x194241298 returned 0 and notifyAOO dropped EVERY orientation event (0 >= 0)!
   - Restore the exact 10-byte kOrientDesc (Report 5: 1B flags 0xff0c/0x64..0x6a + 8B mach_absolute_time()
     on 0xff00/0x23 -> 0xff15/0x02) while keeping Wave 29x3's official 20B J120AP /product/product-id
     and Wave 29x4's post-SPU replay!
2. WI-FI 100% SOURCE-PROVEN FIX (drivers/EldenWifi/portable/station/StationOemEapolCritical.py -> libEldenPcie.a):
   - Previously m1_last_ms=rx_now was set BEFORE checking session!=0 / send_message()==0, so M1 #1
     (arriving before unixnu-wpa_supplicant connected) poisoned the 4000ms M1 guard, skipping M1 #2/#3/#4
     until AP sent Deauth -> 715 teardown -> REJOIN_ARM (gen=2) -> CEPWR_TX err=cafecace!
   - Guard with !session and only arm m1_last_ms when send_message()==0 -> M1 forwarded immediately
     on GEN=1 -> 4-way handshake port=1 keys=2 without hitting teardown/REJOIN_ARM!
3. BLUETOOTH PERSISTENT-OFF CLEANUP (kern_exec.o one-shot marker=w29x8):
   - Unlinks stale Bluetooth-OFF plists from /private/var once so bluetoothd boots straight into On
     (client=1), combined with Wave 29x6b's bluetoothd+0x15f248=ret + Wave 29x5's 0x2007 local reply +
     Wave 29x4's 0x2001 BIT(40) clear (v1 0x0a for Lenovo Stylus pairing).
4. Preserves 343pt Soft Keyboard (+33%, .03+0x3503b5c), Backlight wake_grace, KeyStore OK, and silent baseline.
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
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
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
from replay_xnu_objects import global_symbols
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
    pad8,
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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    STAGE7_8G_WORK,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29z_wifi_shadow_rot_fix import (
    patch_wrmb_shadow_v3,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29v_ipad71_adt_rot_wifi import (
    W29V_KBD_CLEAN_BLOCK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x3_rot_product_id import (
    J120AP_PRODUCT_ID,
    align_adt_j120ap_product_id,
    align_adt_keep_ephemeral,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29x6_bt_off_fix_kbd343 import (
    WORK as WAVE29X6_WORK,
    W29X6_RULES,
)

from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    unpack_ngpuadd2,
)
import zlib

ROT_BUNDLE_DIR = EDL_WORK / "m2v-pr84-rot-20261206"


def replace_bundle_in_ngpuadd2(base_blob: bytes, rot_dir: Path) -> bytes:
    base_entries = unpack_ngpuadd2(base_blob)
    files = []
    for name, (mode, data) in base_entries.items():
        if name.startswith("addons/NativeAdrenoMetal.bundle/"):
            continue
        files.append((name, mode, data))
    bundle_dir = rot_dir / "NativeAdrenoMetal.bundle"
    assert (bundle_dir / "_CodeSignature/CodeResources").is_file()
    assert (bundle_dir / "gpu-build.json").is_file()
    assert (bundle_dir / "Info.plist").is_file()
    for path in sorted(p for p in bundle_dir.rglob("*") if p.is_file()):
        rel = "addons/NativeAdrenoMetal.bundle/" + path.relative_to(bundle_dir).as_posix()
        mode = 0o755 if path.name in ("NativeAdrenoMetal", "libvulkan_freedreno.dylib") else 0o644
        files.append((rel, mode, path.read_bytes()))
    files.sort(key=lambda x: x[0])
    body = b""
    for name, mode, data in files:
        encoded = name.encode("utf-8") + b"\0"
        packed = zlib.compress(data, 9)
        body += struct.pack("<IIQQ", len(encoded), mode, len(data), len(packed)) + pad8(encoded) + pad8(packed)
    blob = b"NGPUADD2" + struct.pack("<IIQ", len(files), 0, 24 + len(body)) + body
    unpacked = unpack_ngpuadd2(blob)
    assert len(unpacked) == len(files)
    for name, mode, data in files:
        umode, udata = unpacked[name]
        assert umode == mode and udata == data
    return blob


WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29x8-wifi-bt-rot")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29x8-wifi-bt-rot-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29x8-wifi-bt-rot.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29x8-wifi-bt-rot.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29x8 (DirectBAR0+RadiosReset+Rot10B)"

W29X7_BT_PREF_CLEAN_BLOCK = r'''
    /* Wave 29x8: One-time cleanup of stale Bluetooth-OFF prefs saved during Wave 29z hands-on test */
    {
        static const char bt_marker[] = "/private/var/mobile/Library/Caches/.elden_bt_on_reset_w29x8";
        static const char *const bt_plists[] = {
            "/private/var/preferences/SystemConfiguration/com.apple.radios.plist",
            "/private/var/mobile/Library/Preferences/com.apple.BTServer.plist",
            "/private/var/root/Library/Preferences/com.apple.BTServer.plist",
            "/private/var/mobile/Library/Preferences/com.apple.MobileBluetooth.debug.plist",
            "/private/var/mobile/Library/Preferences/com.apple.MobileBluetooth.devices.plist",
            "/private/var/mobile/Library/Preferences/com.apple.MobileBluetooth.ledevices.plist",
            "/private/var/Library/Preferences/com.apple.bluetooth.plist",
            "/private/var/root/Library/Preferences/com.apple.bluetooth.plist",
            "/private/var/mobile/Library/Preferences/com.apple.Bluetooth.plist",
            "/private/var/Library/Database/com.apple.bluetooth-restoration-v1.plist",
        };
        int bt_clean = 0;
        int bt_ul = 0;
        if (copyout(bt_marker, scratch, sizeof(bt_marker)) == 0) {
            struct open_args om = {.path = scratch, .flags = O_RDONLY | O_NOFOLLOW, .mode = 0};
            int32_t mfd = -1;
            if (open(p, &om, &mfd) == 0) {
                struct close_args cm = {.fd = mfd};
                int32_t cr = 0;
                (void)sys_close(p, &cm, &cr);
            } else {
                bt_clean = 1;
                for (unsigned bi = 0; bi < 10u; bi++) {
                    size_t blen = strlen(bt_plists[bi]) + 1;
                    if (copyout(bt_plists[bi], scratch, blen) == 0) {
                        struct unlink_args ua = {.path = scratch};
                        int32_t ur = 0;
                        if (unlink(p, &ua, &ur) == 0) bt_ul++;
                    }
                }
                if (copyout(bt_marker, scratch, sizeof(bt_marker)) == 0) {
                    struct open_args oc = {.path = scratch, .flags = O_CREAT | O_WRONLY | O_TRUNC | O_NOFOLLOW, .mode = 0644};
                    int32_t cfd = -1;
                    if (open(p, &oc, &cfd) == 0) {
                        struct close_args cc = {.fd = cfd};
                        int32_t cr = 0;
                        (void)sys_close(p, &cc, &cr);
                    }
                }
            }
        }
        printf("ELDEN_BT_PREFS_RESET clean=%d marker=w29x7 unlinked=%d\n", bt_clean, bt_ul);
    }
    /* Wave 29x16: Clear any stale SpringBoard orientation lock on ephemeral boot */
    {
        static const char sb_plist[] = "/private/var/mobile/Library/Preferences/com.apple.springboard.plist";
        int sb_ul = 0;
        if (copyout(sb_plist, scratch, sizeof(sb_plist)) == 0) {
            struct unlink_args ua = {.path = scratch};
            int32_t ur = 0;
            if (unlink(p, &ua, &ur) == 0) sb_ul = 1;
        }
        printf("ELDEN_ROT_PREFS_RESET sb_unlinked=%d\n", sb_ul);
    }
    /* Wave 29x30: Enable com.apple.locationd.Motion Debug/Persist logging (from gts7xlwifi) */
    {
        static const char *const mdirs[] = {
            "/private/var/preferences",
            "/private/var/preferences/Logging",
            "/private/var/preferences/Logging/Subsystems",
        };
        static const char mpath[] = "/private/var/preferences/Logging/Subsystems/com.apple.locationd.Motion.plist";
        static const char mbody[] =
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<plist version=\"1.0\"><dict><key>DEFAULT-OPTIONS</key><dict><key>Level</key><dict>"
            "<key>Enable</key><string>Debug</string><key>Persist</key><string>Debug</string></dict></dict></dict></plist>\n";
        int merr = 0;
        for (unsigned mi = 0; mi < 3u && !merr; ++mi) {
            int32_t mr = 0;
            merr = copyout(mdirs[mi], scratch, strlen(mdirs[mi]) + 1);
            if (!merr) {
                struct mkdir_args md = {.path = scratch, .mode = 0755};
                merr = mkdir(p, &md, &mr);
                if (merr == EEXIST) merr = 0;
            }
        }
        if (!merr) merr = copyout(mpath, scratch, sizeof(mpath));
        if (!merr) {
            int32_t mfd = -1, mcr = 0;
            struct open_args mop = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, .mode = 0644};
            merr = open(p, &mop, &mfd);
            if (!merr) {
                merr = copyout(mbody, scratch + 0x200, sizeof(mbody) - 1);
                if (!merr) {
                    user_ssize_t mw = 0;
                    struct write_args mwr = {.fd = mfd, .cbuf = scratch + 0x200, .nbyte = sizeof(mbody) - 1};
                    merr = write(p, &mwr, &mw);
                }
                struct close_args mcl = {.fd = mfd};
                (void)sys_close(p, &mcl, &mcr);
            }
        }
        printf("ELDEN_MOTION_LOG_PLIST err=%d\n", merr);
    }
'''

W29X30_DIAG_HELPER_BLOCK = r'''
#include <sys/dirent.h>
#include <sys/sysctl.h>

/* Wave 29x32: Apple PMU monotonic clock sysctls (aligned with ios-on-switch-lmao SwitchMonotonicClock.cpp).
 * Fixes 21H461 locationd SIGABRT crash-loop inside CoreTime TMSetSourceUnavailable! */
struct w29x32_latched_time {
    uint64_t monotonic_usec;
    uint64_t mach_time;
};
static uint64_t w29x32_mono_base_usec;
static int64_t w29x32_mono_offset_usec;
static int w29x32_mono_offset_set;
static int w29x32_mono_registered;
static struct sysctl_oid w29x32_mono_oids[4];

static struct w29x32_latched_time w29x32_mono_latch(void) {
    struct w29x32_latched_time t;
    uint64_t ns = 0;
    t.mach_time = mach_absolute_time();
    absolutetime_to_nanoseconds(t.mach_time, &ns);
    t.monotonic_usec = w29x32_mono_base_usec + (ns / 1000ULL);
    return t;
}

static int w29x32_mono_sec SYSCTL_HANDLER_ARGS {
    (void)oidp; (void)arg1; (void)arg2;
    uint32_t secs = (uint32_t)(w29x32_mono_latch().monotonic_usec / 1000000ULL);
    return SYSCTL_OUT(req, &secs, sizeof(secs));
}

static int w29x32_mono_usecs SYSCTL_HANDLER_ARGS {
    (void)oidp; (void)arg1; (void)arg2;
    struct w29x32_latched_time t = w29x32_mono_latch();
    size_t len = sizeof(t);
    if (req->oldptr && req->oldlen < len) len = req->oldlen;
    return SYSCTL_OUT(req, &t, len);
}

static int w29x32_mono_rate SYSCTL_HANDLER_ARGS {
    (void)oidp; (void)arg1; (void)arg2;
    uint64_t rate = 1000ULL;
    return SYSCTL_OUT(req, &rate, sizeof(rate));
}

static int w29x32_mono_offset SYSCTL_HANDLER_ARGS {
    (void)oidp; (void)arg1; (void)arg2;
    int64_t off = 0;
    if (__atomic_load_n(&w29x32_mono_offset_set, __ATOMIC_ACQUIRE)) {
        off = __atomic_load_n(&w29x32_mono_offset_usec, __ATOMIC_RELAXED);
    } else {
        clock_sec_t cs = 0;
        clock_usec_t cu = 0;
        clock_get_calendar_microtime(&cs, &cu);
        struct w29x32_latched_time t = w29x32_mono_latch();
        uint64_t utc_usec = (uint64_t)cs * 1000000ULL + (uint64_t)cu;
        off = (int64_t)(utc_usec - t.monotonic_usec);
    }
    int err = SYSCTL_OUT(req, &off, sizeof(off));
    if (err || !req->newptr) return err;
    int64_t next = 0;
    err = SYSCTL_IN(req, &next, sizeof(next));
    if (err) return err;
    __atomic_store_n(&w29x32_mono_offset_usec, next, __ATOMIC_RELAXED);
    __atomic_store_n(&w29x32_mono_offset_set, 1, __ATOMIC_RELEASE);
    return 0;
}

static void w29x32_init_oid(struct sysctl_oid *oid, const char *name, int kind,
    int (*handler) SYSCTL_HANDLER_ARGS, const char *fmt, const char *descr) {
    memset(oid, 0, sizeof(*oid));
    oid->oid_parent = &sysctl__kern_children;
    oid->oid_number = OID_AUTO;
    oid->oid_kind = kind | CTLFLAG_OID2;
    oid->oid_name = name;
    oid->oid_handler = handler;
    oid->oid_fmt = fmt;
    oid->oid_descr = descr;
    oid->oid_version = SYSCTL_OID_VERSION;
}

static void w29x32_register_monotonic_clock(void) {
    if (__atomic_exchange_n(&w29x32_mono_registered, 1, __ATOMIC_ACQ_REL)) return;
    clock_sec_t cs = 0;
    clock_usec_t cu = 0;
    clock_get_calendar_microtime(&cs, &cu);
    if ((int64_t)cs > 946684800LL) {
        w29x32_mono_base_usec = (uint64_t)((int64_t)cs - 946684800LL) * 1000000ULL;
    } else {
        w29x32_mono_base_usec = 1000000ULL;
    }
    const int kRead = CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED;
    const int kRW = CTLFLAG_RW | CTLFLAG_KERN | CTLFLAG_LOCKED;
    w29x32_init_oid(&w29x32_mono_oids[0], "monotonicclock", CTLTYPE_INT | kRead,
        w29x32_mono_sec, "IU", "elapsed time");
    w29x32_init_oid(&w29x32_mono_oids[1], "monotonicclock_usecs", CTLTYPE_QUAD | kRead,
        w29x32_mono_usecs, "Q", "elapsed time");
    w29x32_init_oid(&w29x32_mono_oids[2], "monotonicclock_rate_usecs", CTLTYPE_QUAD | kRead,
        w29x32_mono_rate, "Q", "elapsed time rate");
    w29x32_init_oid(&w29x32_mono_oids[3], "monotoniclock_offset_usecs", CTLTYPE_QUAD | kRW,
        w29x32_mono_offset, "Q", "calendar time offset");
    for (unsigned i = 0; i < 4u; ++i) sysctl_register_oid(&w29x32_mono_oids[i]);
    printf("ELDEN_MONOTONIC_CLOCK registered=4 base_sec=%llu\n",
        (unsigned long long)(w29x32_mono_base_usec / 1000000ULL));
}

static char w29x30_dir_buf[4096];
static char w29x30_file_buf[4096];
static char w29x30_pick[4][256];

static int w29x30_has_sub(const char *s, unsigned len, const char *sub) {
    unsigned slen = (unsigned)strlen(sub);
    if (slen == 0u || len < slen) return 0;
    for (unsigned i = 0; i + slen <= len; ++i) {
        unsigned j = 0;
        while (j < slen && s[i + j] == sub[j]) ++j;
        if (j == slen) return 1;
    }
    return 0;
}

static int w29x30_is_target_ips(const char *nm, unsigned len) {
    if (len < 15u) return 0;
    if (nm[len - 4u] != '.' || nm[len - 3u] != 'i' || nm[len - 2u] != 'p' || nm[len - 1u] != 's') return 0;
    if (!w29x30_has_sub(nm, len, "2026-12-06")) return 0;
    return w29x30_has_sub(nm, len, "locationd") ||
           w29x30_has_sub(nm, len, "SpringBoard") ||
           w29x30_has_sub(nm, len, "backboardd") ||
           w29x30_has_sub(nm, len, "AegirPoster") ||
           w29x30_has_sub(nm, len, "wifid");
}

static void w29x30_dump_file(const char *path) {
    vfs_context_t ctx = vfs_context_kernel();
    vnode_t vp = NULLVP;
    int err = vnode_open(path, FREAD, 0, 0, &vp, ctx);
    if (err || !vp) {
        printf("\nELDEN_DIAG_OPEN_ERR path=%s err=%d\n", path, err);
        return;
    }
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_data_size);
    err = vnode_getattr(vp, &va, ctx);
    if (!err) {
        int len = va.va_data_size > 3840u ? 3840 : (int)va.va_data_size;
        int resid = len;
        err = vn_rdwr(UIO_READ, vp, w29x30_file_buf, len, 0, UIO_SYSSPACE,
            IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
        if (!err && resid >= 0 && resid <= len) {
            len -= resid;
            printf("\nELDEN_DIAG_FILE path=%s size=%llu head=%d\n", path, (unsigned long long)va.va_data_size, len);
            for (int at = 0; at < len;) {
                int n = 0;
                while (at + n < len && n < 120 && w29x30_file_buf[at + n] != '\n') ++n;
                if (n > 0) printf("DIAG: %.*s\n", n, w29x30_file_buf + at);
                at += n;
                if (at < len && w29x30_file_buf[at] == '\n') ++at;
            }
        }
    }
    vnode_close(vp, FREAD, ctx);
}

static void w29x30_scan_crashes(unsigned round) {
    static const char *const roots[] = {
        "/private/var/mobile/Library/Logs/CrashReporter",
        "/private/var/root/Library/Logs/CrashReporter",
        "/Library/Logs/DiagnosticReports",
    };
    vfs_context_t ctx = vfs_context_kernel();
    unsigned picked = 0, total = 0, today = 0;
    printf("\nELDEN_DIAG_SCAN_BEGIN round=%u\n", round);
    for (unsigned r = 0; r < 3u; ++r) {
        vnode_t dir = NULLVP;
        if (vnode_lookup(roots[r], 0, &dir, ctx) != 0 || !dir) continue;
        if (vnode_vtype(dir) == VDIR) {
            off_t off = 0;
            int eof = 0;
            while (!eof) {
                uio_t uio = uio_create(1, off, UIO_SYSSPACE, UIO_READ);
                if (!uio) break;
                uio_addiov(uio, CAST_USER_ADDR_T(w29x30_dir_buf), sizeof(w29x30_dir_buf));
                int count = 0;
                int err = VNOP_READDIR(dir, uio, 0, &eof, &count, ctx);
                size_t got = sizeof(w29x30_dir_buf) - (size_t)uio_resid(uio);
                off = uio_offset(uio);
                uio_free(uio);
                if (err || !got) break;
                for (size_t at = 0; at + offsetof(struct dirent, d_name) <= got;) {
                    const struct dirent *d = (const struct dirent *)(w29x30_dir_buf + at);
                    if (!d->d_reclen) { eof = 1; break; }
                    at += d->d_reclen;
                    if (!d->d_ino || d->d_type != DT_REG) continue;
                    ++total;
                    if (w29x30_has_sub(d->d_name, d->d_namlen, "2026-12-06")) {
                        ++today;
                        if (today <= 48u) {
                            printf("ELDEN_CRASH_TODAY %s/%.*s\n", roots[r], (int)d->d_namlen, d->d_name);
                        }
                    }
                    if (picked < 4u && w29x30_is_target_ips(d->d_name, d->d_namlen)) {
                        snprintf(w29x30_pick[picked], sizeof(w29x30_pick[0]), "%s/%.*s",
                            roots[r], (int)d->d_namlen, d->d_name);
                        ++picked;
                    }
                }
            }
        }
        vnode_put(dir);
    }
    printf("ELDEN_DIAG_SCAN_END round=%u total=%u today=%u picked=%u\n", round, total, today, picked);
    for (unsigned i = 0; i < picked; ++i) {
        w29x30_dump_file(w29x30_pick[i]);
    }
}

static void w29x30_diag_thread(void *arg, wait_result_t wr) {
    (void)arg; (void)wr;
    static int w29x30_chan;
    (void)tsleep(&w29x30_chan, PWAIT, "edig1", 55 * hz);
    w29x30_scan_crashes(1u);
    thread_terminate(current_thread());
}
'''


def main() -> None:
    print("===================================================================")
    print(" Wave 29x8: Auto-Rot 10B 0xff15/0x02 + Wi-Fi M1 Guard + BT On Reset")
    print("===================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    llvm_env = dict(os.environ)
    llvm_env.pop("SDKROOT", None)

    w29x6_lcmd = json.loads((WAVE29X6_WORK / "kernel/link-command.json").read_text())
    mot_arg = next(s for s in w29x6_lcmd if "libEldenMotion.a" in s)
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    disp_arg = next(s for s in w29x6_lcmd if "libNativeLegacyDisplay.late.a" in s)
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    gpu_arg = next(s for s in w29x6_lcmd if "libEldenGpu.a" in s)
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])
    w29v_lcmd = json.loads(Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29v-ipad71-adt-rot-wifi/kernel/link-command.json").read_text())
    pcie_arg = next(s for s in w29v_lcmd if "libEldenPcie.a" in s)
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])

    # ------------------------------------------------------------------
    # Step 1: Rebuild libEldenMotion.a (10B orient report with 0xff15/0x02 timestamp!)
    # ------------------------------------------------------------------
    motion_dir = WORKTREE / "drivers/EldenMotion"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"

    old_sph_obj = OUT / "mot_SensorPageHid.old.o"
    old_sph_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageHid.o"]))
    new_sph_obj = OUT / "mot_SensorPageHid.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(motion_dir),
        "-c", str(motion_dir / "SensorPageHid.c"),
        "-o", str(new_sph_obj),
    ], "mot-SensorPageHid-w29x8", OUT, env=llvm_env)
    verify_scalar_no_init(new_sph_obj, OUT, "mot_SensorPageHid.o")
    assert_zero_fp_simd_obj(new_sph_obj, "mot_SensorPageHid.o")
    check_zero_fp_simd_diff(old_sph_obj, new_sph_obj, "mot_SensorPageHid.o")
    new_sph_sha = sha_file(new_sph_obj)

    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        motion_dir / "SensorPageNativeHid.cpp", raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w29x8",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w29x8", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    new_snh_sha = sha_file(new_snh_obj)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w29x8", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_sph_obj, mot_ar_dir / "mot_SensorPageHid.o")
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w29x8", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 1 libEldenMotion.a rebuilt (10B orient 0xff15/0x02 ts, 0 FP/SIMD): sph={new_sph_sha[:12]} snh={new_snh_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 2: Rebuild libEldenPcie.a (Station.o with M1 session guard fix + 16-ring shadow_reg_v3)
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
    s4 = sta_oem.station(s3, oem_target_pdev=False, oem_tcl_v1=True, shadow_v3=True, ce_only_shadow_v3=True)
    assert b"EAPOL_M1_SKIP sess/ready/up/dt" in s4 and b"if(is_m1&&send_rc==0)" in s4
    assert b"kShadowV3[7]" in s4 and b"0x01b80400u" in s4

    dp_h_derived = sta_oem.dp_header(
        (sta_root / "upstream/WifiDp.h").read_bytes(),
        single_pdev_bank=True, oem_index_bank=True, shadow_v3=False,
    )
    ce_h_derived = sta_oem.ce_header(
        (sta_root.parent / "upstream/WifiCe.h").read_bytes(),
        shadow_v3=True, shadow_base=0x08fc,
    )
    assert b"0x08fcu + 4u * i" in ce_h_derived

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
    (sta_build_dir / "portable/upstream/WifiLink.h").write_bytes(sta_drain.link_header((sta_root.parent / "upstream/WifiLink.h").read_bytes()))
    (sta_build_dir / "portable/upstream/WifiHtt.h").write_bytes(sta_drain.oem_srng_header((sta_root.parent / "upstream/WifiHtt.h").read_bytes()))
    (sta_build_dir / "portable/upstream/WifiAssoc.h").write_bytes(sta_wire.association((sta_root.parent / "upstream/WifiAssoc.h").read_bytes()))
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
    ], "wifi-station-compile-w29x8", OUT, env=llvm_env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    assert "_elden_wifi_shadow_v3_install" in sta_defs
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_") and n != "_elden_wifi_shadow_v3_install"}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29x8", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    wrmb_weak = OUT / "WifiRuntimeMsiBinding.weak.o"
    weaken_macho_defined_symbols(wrmb_orig, wrmb_weak, sta_defs, sta_c_defs)
    patch_wrmb_shadow_v3(wrmb_weak, pcie_ar_dir / "WifiRuntimeMsiBinding.o", OUT)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29x8", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 2 libEldenPcie.a rebuilt (16-ring DP+CE shadow_reg_v3 + M1 guard, 0 FP/SIMD): {new_sta_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3: Rebuild kern_exec.o (one-shot w29x7 BT-OFF pref reset)
    # ------------------------------------------------------------------
    wd_text = (WAVE28Y_WORK / "kernel/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    start_anchor = "    elden_poster_snap_clean_w28k(p, scratch);\n"
    end_anchor = "    elden_watchdog_policy_status=error;\n"
    i0 = wd_text.index(start_anchor) + len(start_anchor)
    i1 = wd_text.index(end_anchor, i0)
    diag_spawn = (
        "    w29x32_register_monotonic_clock();\n"
        "    {\n"
        "        thread_t dth = THREAD_NULL;\n"
        "        kern_return_t dkr = kernel_thread_start(w29x30_diag_thread, NULL, &dth);\n"
        "        if (dkr == KERN_SUCCESS && dth != THREAD_NULL) thread_deallocate(dth);\n"
        "        printf(\"ELDEN_DIAG_THREAD_START kr=%d\\n\", (int)dkr);\n"
        "    }\n"
    )
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_text(
        W29X30_DIAG_HELPER_BLOCK + "\n"
        + wd_text[:i0] + W29V_KBD_CLEAN_BLOCK + W29X7_BT_PREF_CLEAN_BLOCK + diag_spawn + wd_text[i1:],
        encoding="utf-8",
    )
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

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_ke_obj = OUT / "kern_exec.o"
    ke_cmd = [x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden") for x in xres["584"]["command"]]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT), "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w29x8", OUT, cwd=ke_cwd, env=env)
    assert b"ELDEN_BT_PREFS_RESET" in new_ke_obj.read_bytes()
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 3 kern_exec.o rebuilt (one-shot w29x7 BT-OFF pref reset, 0 FP/SIMD): {new_ke_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3b: Rebuild libEldenGpu.a (NativeAdrenoPublish.o with async GPU A2D present submit/complete)
    # ------------------------------------------------------------------
    w28r_gpu_src = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28r-grand-merge/kernel/gpu_src")
    research_dir = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
    pub_text = (w28r_gpu_src / "NativeAdrenoPublish.cpp").read_text(encoding="utf-8")
    rot_inc_text = (WORKTREE / "drivers/EldenGpu/NativeAdrenoRotatePresent.inc").read_text(encoding="utf-8")
    p01_marker = "/* Wave 29x54 (P0-1):"
    assert p01_marker in rot_inc_text
    p01_block = "\n" + rot_inc_text[rot_inc_text.index(p01_marker):] + "\n"
    pub_anchor = '            dstWidth, dstHeight, (unsigned long long)dstStride, (unsigned long long)dstPhysical, fence);\n    }\n    return kIOReturnSuccess;\n}'
    assert pub_text.count(pub_anchor) == 1
    pub_cpp_local = OUT / "NativeAdrenoPublish.cpp"
    pub_cpp_local.write_text(pub_text.replace(pub_anchor, pub_anchor + p01_block, 1), encoding="utf-8")
    gpu_inc = [
        WORKTREE / "drivers/EldenGpu",
        w28r_gpu_src,
        WORKTREE / "drivers/EldenGpu/upstream",
        research_dir / "Adreno740-a830",
        research_dir / "ArmSmmu4K-night",
        research_dir / "AdrenoPM4-night",
        research_dir / "AdrenoFirmware-a830",
        research_dir / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeLegacyDisplay.cpp",
        pub_cpp_local, new_pub_obj,
        gpu_inc, OUT, "gpu-publish-w29x54", after_includes=gpu_after,
    )
    assert sections(new_pub_obj).get("__DATA/__mod_init_func") == sections(old_pub_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_pub_obj, "NativeAdrenoPublish.o")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    pub_syms = global_symbols(new_pub_obj)
    assert "_elden_gpu_rotate_present_submit" in pub_syms and "_elden_gpu_rotate_present_complete" in pub_syms
    new_pub_sha = sha_file(new_pub_obj)
    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract-w29x54", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar-w29x54", OUT, cwd=gpu_ar_dir)
    print(f"[OK] Step 3b libEldenGpu.a rebuilt (P0-1 async A2D present submit/complete, 0 FP/SIMD): {new_pub_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 3c: Rebuild libNativeLegacyDisplay.late.a (P0-1 async IRQ present + P0-2 IOMFBNumLayers=1)
    # ------------------------------------------------------------------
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
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT
    run(dcmd, "display-native-compile-w29x54", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late-w29x54", OUT)
    verify_scalar_no_init(new_disp_obj, OUT, "NativeLegacyDisplay.late.o")
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    assert b"IOMFBNumLayers" in new_disp_obj.read_bytes() and b"async=%llu irq=%llu" in new_disp_obj.read_bytes()
    new_disp_sha = sha_file(new_disp_obj)
    disp_ar_dir = OUT / "disp_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract-w29x54", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar-w29x54", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 3c libNativeLegacyDisplay.late.a rebuilt (P0-1 async IRQ + P0-2 IOMFBNumLayers=1, 0 FP/SIMD): {new_disp_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 4: Relink native.macho -> Prelink 30/30 -> Entry -> J120AP ADT -> AVB
    # ------------------------------------------------------------------
    fl_idx = w29x6_lcmd.index("-filelist")
    w29x6_fl_lines = Path(w29x6_lcmd[fl_idx + 1]).read_text().splitlines()
    new_fl_lines = [str(new_ke_obj) if l.endswith("/kern_exec.o") else l for l in w29x6_fl_lines]
    new_fl_path = OUT / "link.filelist"
    new_fl_path.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = []
    for i, s in enumerate(w29x6_lcmd):
        if i == fl_idx + 1:
            lcmd.append(str(new_fl_path))
        elif s == mot_arg:
            lcmd.append(f"-Wl,-force_load,{new_mot_ar}")
        elif s == disp_arg:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif s == gpu_arg:
            lcmd.append(f"-Wl,-force_load,{new_gpu_ar}")
        elif "libEldenPcie.a" in s:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        else:
            lcmd.append(s)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29x8", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    w29x7_native_sha = sha_file(OUT / "native.macho")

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
    run(pre, "prelink-w29x8", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29x8", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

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
    # Wave 29x20: Official 20B J120AP /product/product-id (required for CoreMotion J120AP type 62) + ephemeral-storage=1
    adt_bytes = align_adt_j120ap_product_id(orig_adt_bytes)
    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    # Wave 29x37: Repackage NativeAdrenoMetal.bundle with GPU MTLTextureDescriptor.rotation (1..4) support
    if (ROT_BUNDLE_DIR / "trust.json").is_file():
        rot_trust = json.loads((ROT_BUNDLE_DIR / "trust.json").read_text(encoding="utf-8"))
        rot_cdhash = rot_trust["cdhash"]
        if bytes.fromhex(rot_cdhash) not in trust_bytes:
            trust_bytes = append_cdhashes(trust_bytes, [rot_cdhash])
        assert bytes.fromhex(rot_cdhash) in trust_bytes
        gpuaddon_bytes = replace_bundle_in_ngpuadd2(gpuaddon_bytes, ROT_BUNDLE_DIR)
        print(f"[OK] Wave 29x37: Packaged rotated-texture NativeAdrenoMetal.bundle (cdhash={rot_cdhash}, gpuaddon={len(gpuaddon_bytes)} B)")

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
        "wave": "wave29x7-triple-fix",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": sha_bytes(adt_bytes),
        "j120ap_product_id": J120AP_PRODUCT_ID.hex(),
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": w29x7_native_sha,
        "kernel_macho_sha256": ek_sha,
        "mot_SensorPageHid_sha256": new_sph_sha,
        "mot_SensorPageNativeHid_sha256": new_snh_sha,
        "wifi_Station_sha256": new_sta_sha,
        "kern_exec_sha256": new_ke_sha,
        "cs_text_fixup_total": 60 + len(W29X6_RULES),
        "prelink_original_executables": 30,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29x8 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
