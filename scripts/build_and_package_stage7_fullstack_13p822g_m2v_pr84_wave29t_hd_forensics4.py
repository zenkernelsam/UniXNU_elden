#!/usr/bin/env python3
"""Wave 29t Build (ELDEN_FRAME2 v2 HD/ROI + 4 Forensics Root-Cause Fixes):
1. HD/ROI Screenshot Upgrade (ShengUfs.o + EldenDisplayGlue.o):
   - EldenUsbDebugXnu.inc: static gEldenUsb.txScratch[4096] (4x USB throughput, 0 stack growth)
     + frame-hd <session> <2|4> & frame-roi <session> <x> <y> <w> <h> RPCs.
   - EldenDisplayGlue.cpp: streaming pure-scalar RLE16 + Base64 + dual CRC32 (ELDEN_FRAME2_*),
     zero MiB IOMalloc (only 3808B rowBuf), 0 FP/SIMD, 0 new __mod_init_func.
   - Host C/Python RLE16+Base64 round-trip unit test before packaging.
2. Auto-Rotate Fix (mot_SensorPageNativeHid.o inside libEldenMotion.a):
   - SensorPageNativeHid.cpp: keep 25 Hz ADSP accel demand floor when orient HID service exists
     and iOS sets accel ReportInterval to hz=0; suppress raw accel HID forwarding when last_hz==0.
3. Wi-Fi SSID Tap 3-5s Stall Fix (Station.o + EldenWifiNet17.late.o inside libEldenPcie.a):
   - Net17Source.py: fast-cache kEvScanDone in 50ms (100ms while joined) when BSS cache non-empty.
   - StationOemEapolCritical.py: drain scan_pending even when link.step != kLinkHandOff (if scan.count > 0).
4. BT Pairing "pairing took too long" Fix (BtBridge.o + WcnPower.o inside libEldenBluetooth.a):
   - Intercept HCI_LE_Set_Event_Mask (0x2001): force OR BIT(0)|BIT(9) + log mask.
   - Log 0x2043/0x2001/0x200d/0x0405 hex payloads & non-adv 0x3e sub-events.
   - Downgrade 0x2043 RPA Own_Address_Type (0x02->0x00, 0x03->0x01) + auto-cancel 0x200e before repeat 0x2043.
5. Soft Keyboard Root Fix (ubc_subr.o):
   - Add backboardd+0x4ae84 (21008052 -> 01008052, _GSKeyboardSetHardwareKeyboardAttached(kb, 0))
     + restore dyld_shared_cache_arm64.21+0x6b145cc (_GSEventIsHardwareKeyboardAttached -> 0)
     + keep .03+0x3503478 + Battery 5 + BT Pairing 4 = 12 rules (60+12=72 <= 96, 0 ADT edits).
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
BASE_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
CLANGXX = LLVM_BIN / "clang++"
OBJDUMP = LLVM_BIN / "llvm-objdump"
OBJCOPY = LLVM_BIN / "llvm-objcopy"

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
from replay_xnu_objects import global_symbols, sections
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6,
    STAGE6_FILES,
    P15R3,
    BASE_NATIVE,
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    LLVM_AR,
    LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
    build_fat16_80m,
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
    WORK as WAVE19_WORK,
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
    BT_SOURCES_MAP,
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    WORK as WAVE28J_WORK,
    assert_zero_fp_simd_obj,
    load_py_module,
    weaken_macho_defined_symbols,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28s_ux_perf_kbd_pwr_wifi import (
    WORK as WAVE28S_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28w_bt_adt_mac import (
    OUT_WIN as WAVE28W_OUT_WIN,
    IMG_NAME as WAVE28W_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28y_textfixup96_bt_kbd import (
    WORK as WAVE28Y_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29r_wifi_bank_dscp_softkbd_clean import (
    W29R_KBD_CLEAN_BLOCK,
    W29R_RULES,
    verify_rules_no_page_cross,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29s_champion_wifi_bt_rot_kbd import (
    BT_PAIRING_GUARD_RULES,
    patch_bt_text_guard_h,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave33a_wifi_spsc_nvram import (
    build_wifi_net17_late,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4-20261206"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave29t-hd-forensics4.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave29t (HdFrame2+Forensics4)"

W29T_RULES = list(W29R_RULES) + [
    # Wave 29t SoftKbd root fix: backboardd _GSKeyboardSetHardwareKeyboardAttached(kb, 0) + GS double-insurance
    "backboardd,4ae84,21008052,01008052",
    "dyld_shared_cache_arm64.21,6b145cc,ffc300d1f44f01a9,00008052c0035fd6",
]

FRAME2_CPP_BLOCK = r'''
struct Preview2Job {
    unsigned id, sourceFrame, x, y, w, h, scale;
    bool isRoi;
    char session[24];
    uintptr_t vramBase;
};

static inline uint32_t crc32Update(uint32_t crc, const uint8_t *p, unsigned n) {
    for (unsigned i = 0; i < n; ++i) {
        crc ^= p[i];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    }
    return crc;
}

static unsigned b64Encode(const uint8_t *in, unsigned len, char *out) {
    static const char tab[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    unsigned i = 0, o = 0;
    while (i + 3 <= len) {
        uint32_t v = ((uint32_t)in[i] << 16) | ((uint32_t)in[i + 1] << 8) | in[i + 2];
        out[o++] = tab[(v >> 18) & 63]; out[o++] = tab[(v >> 12) & 63];
        out[o++] = tab[(v >> 6) & 63];  out[o++] = tab[v & 63];
        i += 3;
    }
    if (i < len) {
        uint32_t v = (uint32_t)in[i] << 16;
        if (i + 1 < len) v |= (uint32_t)in[i + 1] << 8;
        out[o++] = tab[(v >> 18) & 63]; out[o++] = tab[(v >> 12) & 63];
        out[o++] = (i + 1 < len) ? tab[(v >> 6) & 63] : '=';
        out[o++] = '=';
    }
    out[o] = 0;
    return o;
}

static void preview2Worker(void *argument, wait_result_t) {
    Preview2Job *job = static_cast<Preview2Job *>(argument);
    uint16_t *rowBuf = static_cast<uint16_t *>(IOMalloc(1904u * sizeof(uint16_t)));
    uint64_t hz; __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    const uint64_t began = previewCounter();
    auto send = [&](const char *text) -> bool {
        while (previewCounter() - began < hz * 30ULL) {
            if (elden_usb_preview_line(text, (unsigned)strlen(text))) return true;
            IOSleep(1);
        }
        return false;
    };

    char line[1088];
    uint8_t compBuf[720];
    unsigned compLen = 0, seq = 0, totalComp = 0;
    uint32_t rawCrc = 0xffffffffU, compCrc = 0xffffffffU;
    bool ok = rowBuf != nullptr && hz == 19200000;

    auto flushChunk = [&]() -> bool {
        if (!compLen) return true;
        compCrc = crc32Update(compCrc, compBuf, compLen);
        totalComp += compLen;
        int n = snprintf(line, sizeof(line), "\nELDEN_FRAME2_CHUNK id=%u seq=%u b64=", job->id, seq++);
        n += (int)b64Encode(compBuf, compLen, line + n);
        line[n++] = '\n'; line[n] = 0;
        compLen = 0;
        return send(line);
    };
    auto emitByte = [&](uint8_t b) -> bool {
        compBuf[compLen++] = b;
        return (compLen == sizeof(compBuf)) ? flushChunk() : true;
    };

    if (ok) {
        snprintf(line, sizeof(line),
            "\nELDEN_FRAME2_BEGIN session=%s id=%u source=%u mode=%s x=%u y=%u width=%u height=%u scale=%u format=rgb565le codec=rle16b64\n",
            job->session, job->id, job->sourceFrame, job->isRoi ? "roi" : "hd",
            job->x, job->y, job->w, job->h, job->scale);
        ok = send(line);
    }

    __asm__ volatile("dsb sy" ::: "memory");
    for (unsigned ry = 0; ry < job->h && ok; ++ry) {
        const uintptr_t rowPtr = job->vramBase + (uintptr_t)(job->y + ry * job->scale) * 7616u;
        for (unsigned rx = 0; rx < job->w; ++rx) {
            uint32_t px = *reinterpret_cast<volatile const uint32_t *>(rowPtr + (uintptr_t)(job->x + rx * job->scale) * 4u);
            rowBuf[rx] = (uint16_t)(((px >> 19) & 31u) << 11 | ((px >> 10) & 63u) << 5 | ((px >> 3) & 31u));
        }
        rawCrc = crc32Update(rawCrc, reinterpret_cast<const uint8_t *>(rowBuf), job->w * 2u);
        unsigned i = 0;
        while (i < job->w && ok) {
            unsigned run = 1;
            while (i + run < job->w && run < 129u && rowBuf[i + run] == rowBuf[i]) ++run;
            if (run >= 2u) {
                uint16_t p = rowBuf[i];
                ok = emitByte((uint8_t)(0x80u | (run - 2u))) && emitByte((uint8_t)(p & 0xffu)) && emitByte((uint8_t)(p >> 8));
                i += run;
            } else {
                unsigned start = i++;
                while (i < job->w && (i - start) < 128u && !(i + 1 < job->w && rowBuf[i] == rowBuf[i + 1])) ++i;
                unsigned cnt = i - start;
                ok = emitByte((uint8_t)(cnt - 1u));
                for (unsigned k = start; k < i && ok; ++k) {
                    uint16_t p = rowBuf[k];
                    ok = emitByte((uint8_t)(p & 0xffu)) && emitByte((uint8_t)(p >> 8));
                }
            }
        }
    }
    if (ok) ok = flushChunk();
    if (ok) {
        snprintf(line, sizeof(line),
            "\nELDEN_FRAME2_END id=%u seqs=%u raw_bytes=%u raw_crc32=%08x comp_bytes=%u comp_crc32=%08x\n",
            job->id, seq, job->w * job->h * 2u, rawCrc ^ 0xffffffffU, totalComp, compCrc ^ 0xffffffffU);
        ok = send(line);
    }
    if (!ok) report("\nELDEN_FRAME2_ABORT id=%u\n", job->id);
    if (rowBuf) IOFree(rowBuf, 1904u * sizeof(uint16_t));
    __atomic_store_n(&previewInFlight, 0u, __ATOMIC_RELEASE);
    IOFree(job, sizeof(Preview2Job));
    thread_terminate(current_thread());
}

static int startPreview2Capture(bool isRoi, unsigned x, unsigned y, unsigned w, unsigned h, unsigned scale) {
    unsigned enabled = 0; PE_parse_boot_argn("elden-frame-preview", &enabled, sizeof(enabled));
    const bool replay = previewReplayEnabled();
    const unsigned maxPreviews = replay ? 64u : 12u;
    IOMemoryMap *mapping = __atomic_load_n(&qualifiedMapping, __ATOMIC_ACQUIRE);
    if (enabled != 1 || !replay || !mapping || mapping->getLength() != 23152640 ||
        !__atomic_load_n(&hasPresented, __ATOMIC_ACQUIRE) ||
        ml_at_interrupt_context() || !ml_get_interrupts_enabled()) return -1;
    if (w < 16u || h < 16u || x + w * scale > 1904u || y + h * scale > 3040u || (uint64_t)w * h > 2400000ULL) return -6;
    if (!__sync_bool_compare_and_swap(&previewInFlight, 0u, 1u)) return -3;
    if (__atomic_load_n(&previewCaptured, __ATOMIC_ACQUIRE) >= maxPreviews) {
        __atomic_store_n(&previewInFlight, 0u, __ATOMIC_RELEASE); return -2;
    }
    char session[24]; bzero(session, sizeof(session));
    PE_parse_boot_argn("elden-debug-session", session, sizeof(session));
    if (strlen(session) != 16) { __atomic_store_n(&previewInFlight, 0u, __ATOMIC_RELEASE); return -5; }
    Preview2Job *job = static_cast<Preview2Job *>(IOMalloc(sizeof(Preview2Job)));
    if (!job) { __atomic_store_n(&previewInFlight, 0u, __ATOMIC_RELEASE); return -4; }
    job->id = __atomic_add_fetch(&previewCaptured, 1u, __ATOMIC_ACQ_REL);
    job->sourceFrame = __atomic_load_n(&frames, __ATOMIC_ACQUIRE);
    job->x = x; job->y = y; job->w = w; job->h = h; job->scale = scale; job->isRoi = isRoi;
    memcpy(job->session, session, sizeof(job->session));
    job->vramBase = mapping->getVirtualAddress();
    thread_t worker = nullptr;
    if (kernel_thread_start(preview2Worker, job, &worker) == KERN_SUCCESS) {
        thread_deallocate(worker);
        return (int)job->id;
    }
    __atomic_store_n(&previewInFlight, 0u, __ATOMIC_RELEASE);
    IOFree(job, sizeof(Preview2Job));
    return -4;
}

extern "C" int elden_preview_request_hd(unsigned scale) {
    if (scale != 2u && scale != 4u) return -6;
    return startPreview2Capture(false, 0u, 0u, 1904u / scale, 3040u / scale, scale);
}
extern "C" int elden_preview_request_roi(unsigned x, unsigned y, unsigned w, unsigned h) {
    return startPreview2Capture(true, x, y, w, h, 1u);
}
'''

BT_W29T_HELPERS = r'''
static uint8_t gW29tLeInitiating;
static uint8_t gW29tOwnCancel;
static uint32_t gW29tCmdLogCount;
static uint32_t gW29tMetaLogCount;

static void w29t_log_hex(PbBridge *b, const char *tag, uint16_t op, const uint8_t *data, uint32_t len)
{
    if (!b || !b->io || !b->io->log) return;
    static const char hx[] = "0123456789abcdef";
    char line[160];
    uint32_t o = 0;
    for (const char *s = tag; *s && o < 40u; ++s) line[o++] = *s;
    line[o++] = ' '; line[o++] = '0'; line[o++] = 'x';
    line[o++] = hx[(op >> 12) & 15u]; line[o++] = hx[(op >> 8) & 15u];
    line[o++] = hx[(op >> 4) & 15u];  line[o++] = hx[op & 15u];
    line[o++] = ' '; line[o++] = '[';
    const uint32_t lim = len > 32u ? 32u : len;
    for (uint32_t i = 0; i < lim && o + 3u < sizeof(line); ++i) {
        line[o++] = hx[data[i] >> 4];
        line[o++] = hx[data[i] & 15u];
    }
    line[o++] = ']'; line[o] = 0;
    b->io->log(b->io->ctx, line);
}
'''


def render_builtin_rules_c() -> str:
    lines = [
        "\t/* Wave 29t: Battery(5) + BT pairing(4) + SoftKbd(.03+3503478 + backboardd+4ae84 + .21+6b145cc) = 12 rules (60+12=72<=96) */",
        "\tstatic const char *const w29t_rules[] = {",
    ]
    for r in W29T_RULES:
        lines.append(f'\t\t"{r}",')
    lines += [
        "\t};",
        "\tfor (unsigned wi = 0; wi < sizeof(w29t_rules) / sizeof(w29t_rules[0]); wi++) {",
        "\t\tif (cs_text_fixup_count < CS_TEXT_FIXUP_MAX &&",
        "\t\t    cs_text_fixup_parse(w29t_rules[wi], &cs_text_fixups[cs_text_fixup_count])) {",
        "\t\t\tcs_text_fixup_count++;",
        "\t\t}",
        "\t}",
        "",
    ]
    return "\n".join(lines)


def patch_bt_bridge_w29t(btb_text: str) -> str:
    anchor_hdr = "static void from_client_packet(PbBridge *b)"
    assert btb_text.count(anchor_hdr) == 1
    btb_text = btb_text.replace(anchor_hdr, BT_W29T_HELPERS + "\n" + anchor_hdr, 1)

    old_p = "    const uint8_t *p = b->from_client.buf;"
    assert btb_text.count(old_p) == 1
    btb_text = btb_text.replace(old_p, "    uint8_t *p = b->from_client.buf;", 1)

    old_cmd_hook = "        if (is_le_pair_cmd(op)) {"
    assert btb_text.count(old_cmd_hook) == 1
    w29t_cmd_hook = """        if (op == 0x2001u && bytes >= 12u) {
            if (gW29tCmdLogCount < 32u) { gW29tCmdLogCount++; w29t_log_hex(b, "[bt-w29t] mask-in", op, p + 4, 8u); }
            p[4] |= 0x01u; /* BIT(0): LE Connection Complete */
            p[5] |= 0x02u; /* BIT(9): LE Enhanced Connection Complete */
            if (gW29tCmdLogCount < 32u) { gW29tCmdLogCount++; w29t_log_hex(b, "[bt-w29t] mask-out", op, p + 4, 8u); }
        } else if (op == 0x2043u && bytes >= 14u) {
            if (gW29tCmdLogCount < 32u) { gW29tCmdLogCount++; w29t_log_hex(b, "[bt-w29t] ext-conn", op, p + 4, bytes - 4u); }
            if (p[5] == 0x02u || p[5] == 0x03u) {
                p[5] = (p[5] == 0x03u) ? 0x01u : 0x00u;
                if (gW29tCmdLogCount < 32u) { gW29tCmdLogCount++; w29t_log_hex(b, "[bt-w29t] rpa-down", op, p + 4, 10u); }
            }
            if (gW29tLeInitiating && b->link == PbLinkUp) {
                static const uint8_t cancel_cmd[4] = { 0x01u, 0x0eu, 0x20u, 0x00u };
                if (room_for(b, &b->to_uart, 4u) && ring_put(&b->to_uart, cancel_cmd, 4u)) {
                    gW29tOwnCancel = 1u;
                    gW29tLeInitiating = 0u;
                    if (gW29tCmdLogCount < 32u) { gW29tCmdLogCount++; w29t_log_hex(b, "[bt-w29t] auto-cancel", 0x200eu, cancel_cmd, 4u); }
                }
            }
        } else if ((op == 0x200du || op == 0x0405u) && bytes >= 4u) {
            if (gW29tCmdLogCount < 32u) { gW29tCmdLogCount++; w29t_log_hex(b, "[bt-w29t] conn-cmd", op, p + 4, bytes - 4u); }
        }
        if (is_le_pair_cmd(op)) {"""
    btb_text = btb_text.replace(old_cmd_hook, w29t_cmd_hook, 1)

    old_rsp_hook = "    if (is_le_pair_cmd(opcode)) {"
    assert btb_text.count(old_rsp_hook) == 1
    w29t_rsp_hook = """    if ((opcode == 0x2043u || opcode == 0x200du) && f[1] == PbEvtCommandStatus && status == 0u) {
        gW29tLeInitiating = 1u;
    } else if (opcode == 0x200eu) {
        gW29tLeInitiating = 0u;
        if (gW29tOwnCancel) {
            gW29tOwnCancel = 0u;
            if (b->pending && b->pending_opcode == opcode) b->pending--;
            return 1;
        }
    }
    if (is_le_pair_cmd(opcode)) {"""
    btb_text = btb_text.replace(old_rsp_hook, w29t_rsp_hook, 1)

    old_meta = "        const uint32_t sub = f[3];"
    assert btb_text.count(old_meta) == 1
    w29t_meta = """        const uint32_t sub = f[3];
        if (sub == PbLeConnComplete || sub == PbLeEnhConnComplete) gW29tLeInitiating = 0u;
        if (sub != 0x02u && sub != 0x0du && gW29tMetaLogCount < 32u) {
            gW29tMetaLogCount++;
            w29t_log_hex(b, "[bt-w29t] le-meta", (uint16_t)sub, f + 3, bytes - 3u);
        }"""
    btb_text = btb_text.replace(old_meta, w29t_meta, 1)
    return btb_text


def run_host_rle16_test(out_dir: Path) -> None:
    """Host round-trip test verifying C RLE16 + Base64 + dual CRC32 matches decode_frame_preview.py."""
    import decode_frame_preview as dfp
    test_c = out_dir / "test_rle16.c"
    test_c.write_text(r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t crc32Update(uint32_t crc, const uint8_t *p, unsigned n) {
    for (unsigned i = 0; i < n; ++i) {
        crc ^= p[i];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
    }
    return crc;
}
static unsigned b64Encode(const uint8_t *in, unsigned len, char *out) {
    static const char tab[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    unsigned i = 0, o = 0;
    while (i + 3 <= len) {
        uint32_t v = ((uint32_t)in[i] << 16) | ((uint32_t)in[i+1] << 8) | in[i+2];
        out[o++] = tab[(v >> 18) & 63]; out[o++] = tab[(v >> 12) & 63];
        out[o++] = tab[(v >> 6) & 63];  out[o++] = tab[v & 63];
        i += 3;
    }
    if (i < len) {
        uint32_t v = (uint32_t)in[i] << 16;
        if (i + 1 < len) v |= (uint32_t)in[i+1] << 8;
        out[o++] = tab[(v >> 18) & 63]; out[o++] = tab[(v >> 12) & 63];
        out[o++] = (i + 1 < len) ? tab[(v >> 6) & 63] : '=';
        out[o++] = '=';
    }
    out[o] = 0;
    return o;
}

int main(void) {
    const unsigned W = 1904, H = 4;
    uint16_t rowBuf[1904];
    uint8_t compBuf[720];
    char line[1088];
    unsigned compLen = 0, seq = 0, totalComp = 0;
    uint32_t rawCrc = 0xffffffffU, compCrc = 0xffffffffU;
    printf("ELDEN_FRAME2_BEGIN session=0123456789abcdef id=1 source=99 mode=roi x=0 y=1800 width=%u height=%u scale=1 format=rgb565le codec=rle16b64\n", W, H);
    for (unsigned ry = 0; ry < H; ++ry) {
        for (unsigned rx = 0; rx < W; ++rx) {
            if (ry == 0) rowBuf[rx] = 0x1234u; // solid run
            else if (ry == 1) rowBuf[rx] = (uint16_t)((rx * 131u + 17u) & 0xffffu); // noise
            else if (ry == 2) rowBuf[rx] = (rx % 7 < 4) ? 0xffffu : (uint16_t)rx; // mixed
            else rowBuf[rx] = (rx < 130) ? 0x001fu : 0xf800u; // >129 run boundary
        }
        rawCrc = crc32Update(rawCrc, (const uint8_t *)rowBuf, W * 2u);
        unsigned i = 0;
        while (i < W) {
            unsigned run = 1;
            while (i + run < W && run < 129u && rowBuf[i + run] == rowBuf[i]) ++run;
            if (run >= 2u) {
                uint8_t b3[3] = { (uint8_t)(0x80u | (run - 2u)), (uint8_t)(rowBuf[i] & 0xffu), (uint8_t)(rowBuf[i] >> 8) };
                for (int k = 0; k < 3; ++k) {
                    compBuf[compLen++] = b3[k];
                    if (compLen == sizeof(compBuf)) {
                        compCrc = crc32Update(compCrc, compBuf, compLen); totalComp += compLen;
                        int n = snprintf(line, sizeof(line), "ELDEN_FRAME2_CHUNK id=1 seq=%u b64=", seq++);
                        n += (int)b64Encode(compBuf, compLen, line + n);
                        if (n >= 1050) return 2;
                        printf("%s\n", line); compLen = 0;
                    }
                }
                i += run;
            } else {
                unsigned start = i++;
                while (i < W && (i - start) < 128u && !(i + 1 < W && rowBuf[i] == rowBuf[i + 1])) ++i;
                unsigned cnt = i - start;
                uint8_t hdr = (uint8_t)(cnt - 1u);
                compBuf[compLen++] = hdr;
                if (compLen == sizeof(compBuf)) {
                    compCrc = crc32Update(compCrc, compBuf, compLen); totalComp += compLen;
                    int n = snprintf(line, sizeof(line), "ELDEN_FRAME2_CHUNK id=1 seq=%u b64=", seq++);
                    n += (int)b64Encode(compBuf, compLen, line + n);
                    if (n >= 1050) return 2;
                    printf("%s\n", line); compLen = 0;
                }
                for (unsigned k = start; k < i; ++k) {
                    uint8_t b2[2] = { (uint8_t)(rowBuf[k] & 0xffu), (uint8_t)(rowBuf[k] >> 8) };
                    for (int m = 0; m < 2; ++m) {
                        compBuf[compLen++] = b2[m];
                        if (compLen == sizeof(compBuf)) {
                            compCrc = crc32Update(compCrc, compBuf, compLen); totalComp += compLen;
                            int n = snprintf(line, sizeof(line), "ELDEN_FRAME2_CHUNK id=1 seq=%u b64=", seq++);
                            n += (int)b64Encode(compBuf, compLen, line + n);
                            if (n >= 1050) return 2;
                            printf("%s\n", line); compLen = 0;
                        }
                    }
                }
            }
        }
    }
    if (compLen) {
        compCrc = crc32Update(compCrc, compBuf, compLen); totalComp += compLen;
        int n = snprintf(line, sizeof(line), "ELDEN_FRAME2_CHUNK id=1 seq=%u b64=", seq++);
        n += (int)b64Encode(compBuf, compLen, line + n);
        if (n >= 1050) return 2;
        printf("%s\n", line);
    }
    printf("ELDEN_FRAME2_END id=1 seqs=%u raw_bytes=%u raw_crc32=%08x comp_bytes=%u comp_crc32=%08x\n",
           seq, W * H * 2u, rawCrc ^ 0xffffffffU, totalComp, compCrc ^ 0xffffffffU);
    return 0;
}
''', encoding="utf-8")
    test_bin = out_dir / "test_rle16"
    run(["/usr/bin/gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", str(test_c), "-o", str(test_bin)], "host-rle16-compile", out_dir)
    out = subprocess.check_output([str(test_bin)])
    frames = dfp.decode_v2(out, "0123456789abcdef", max_preview_id=64)
    assert len(frames) == 1 and len(frames[0][2]) == 1904 * 4 * 2
    max_line = max(len(l) for l in out.splitlines())
    assert max_line <= 1024, f"ELDEN_FRAME2 line too long: {max_line}"
    print(f"[OK] Host RLE16+Base64+CRC32 round-trip PASSED (max_line={max_line}B <= 1024B)")


def main() -> None:
    print("===================================================================")
    print(" Wave 29t: ELDEN_FRAME2 HD/ROI + 4 Forensics Root-Cause Fixes")
    print("===================================================================")
    assert len(W29T_RULES) == 12 and 60 + len(W29T_RULES) <= 96
    for r in W29T_RULES:
        parts = r.split(",")
        off = int(parts[1], 16)
        nbytes = len(parts[2]) // 2
        assert (off & 0xfff) + nbytes <= 0x1000, f"Rule crosses 4K page: {r}"
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    run_host_rle16_test(OUT)

    w28y_lcmd = json.loads((WAVE28Y_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28y_lcmd.index("-filelist")
    w28y_filelist_lines = Path(w28y_lcmd[fl_idx + 1]).read_text().splitlines()
    pcie_arg = next(s for s in w28y_lcmd if "libEldenPcie.a" in s)
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    bt_arg = next(s for s in w28y_lcmd if "libEldenBluetooth.a" in s)
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    ufs_arg = next(s for s in w28y_lcmd if "libShengUfs.a" in s)
    old_ufs_ar = Path(ufs_arg.split(",", 2)[2])
    disp_arg = next(s for s in w28y_lcmd if "libNativeLegacyDisplay.late.a" in s)
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    mot_arg = next(s for s in w28y_lcmd if "libEldenMotion.a" in s)
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    for p in (old_pcie_ar, old_bt_ar, old_ufs_ar, old_disp_ar, old_mot_ar):
        assert p.is_file(), f"Missing archive {p}"

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    llvm_env = dict(os.environ, PATH=f"{LLVM_BIN}:{os.environ['PATH']}")

    # ------------------------------------------------------------------
    # Step 1a: Rebuild ubc_subr.o (EldenBtTextGuard +4 BT + W29T_RULES=12)
    # ------------------------------------------------------------------
    orig_guard_h = (WAVE28J_WORK / "kernel/EldenBtTextGuard.h").read_text(encoding="utf-8")
    patched_guard_h = patch_bt_text_guard_h(orig_guard_h)
    guard_h_out = OUT / "EldenBtTextGuard.h"
    guard_h_out.write_text(patched_guard_h, encoding="utf-8")

    orig_ubc_c = (WAVE28J_WORK / "kernel/ubc_subr.c").read_text(encoding="utf-8")
    parsed_anchor = "\tcs_text_fixup_parsed = cs_text_fixup_count;"
    log_anchor = "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 16) {"
    patched_ubc_c = (
        orig_ubc_c
        .replace("#define CS_TEXT_FIXUP_MAX 40", "#define CS_TEXT_FIXUP_MAX 96", 1)
        .replace(parsed_anchor, render_builtin_rules_c() + parsed_anchor, 1)
        .replace(log_anchor, "if (os_atomic_inc(&cs_text_fixup_applied, relaxed) <= 96) {", 1)
    )
    ubc_c_out = OUT / "ubc_subr.c"
    ubc_c_out.write_text(patched_ubc_c, encoding="utf-8")

    ubc_ov = json.loads((WAVE28J_WORK / "kernel/ubc_subr.overlay.json").read_text())
    for item in ubc_ov["roots"]:
        if item["name"].endswith("/ubc_subr.c"):
            item["external-contents"] = str(ubc_c_out)
        elif item["name"].endswith("/EldenBtTextGuard.h"):
            item["external-contents"] = str(guard_h_out)
    ubc_ov_path = OUT / "ubc_subr.overlay.json"
    ubc_ov_path.write_text(json.dumps(ubc_ov, indent=2) + "\n")

    ubc_row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["ubc_subr"]
    ucmd = list(ubc_row["command"])
    new_ubc_obj = OUT / "ubc_subr.o"
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ubc_ov_path)
    ucmd[ucmd.index("-o") + 1] = str(new_ubc_obj)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + ucmd[ins_u:]
    run(ucmd, "compile-ubc-subr-w29t", OUT, cwd=CLEAN_BT_BASE / "units/working/ubc_subr", env=env)
    assert sections(new_ubc_obj).get("__DATA/__mod_init_func") == sections(WAVE28J_WORK / "kernel/ubc_subr.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ubc_obj, "ubc_subr.o")
    check_zero_fp_simd_diff(WAVE28J_WORK / "kernel/ubc_subr.o", new_ubc_obj, "ubc_subr.o")
    ubc_raw = new_ubc_obj.read_bytes()
    for r in W29T_RULES:
        assert r.encode("ascii") in ubc_raw
    new_ubc_sha = sha_file(new_ubc_obj)
    print(f"[OK] Step 1a ubc_subr.o rebuilt (60+12=72<=96, backboardd+4ae84 + .21+6b145cc, 0 FP/SIMD): {new_ubc_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 1b: Rebuild kern_exec.o (Wave 29r clean kbd baseline)
    # ------------------------------------------------------------------
    wd_text = (WAVE28Y_WORK / "kernel/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    start_anchor = "    elden_poster_snap_clean_w28k(p, scratch);\n"
    end_anchor = "    elden_watchdog_policy_status=error;\n"
    i0 = wd_text.index(start_anchor) + len(start_anchor)
    i1 = wd_text.index(end_anchor, i0)
    wd_patched = wd_text[:i0] + W29R_KBD_CLEAN_BLOCK + wd_text[i1:]
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_text(wd_patched, encoding="utf-8")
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
    ke_cmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w29t", OUT, cwd=ke_cwd, env=env)
    assert sections(new_ke_obj).get("__DATA/__mod_init_func") == sections(WAVE28Y_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ke_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28Y_WORK / "kernel/kern_exec.o", new_ke_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_ke_obj)
    print(f"[OK] Step 1b kern_exec.o rebuilt (0 FP/SIMD): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 2: libEldenBluetooth.a (WcnPower.o debounce + BtBridge.o 0x2001/0x2043/RPA/0x200e)
    # ------------------------------------------------------------------
    bt_dir = WORKTREE / "drivers/EldenBluetooth"
    test_wcn_bin = OUT / "TestWcnPower"
    run([
        "/usr/bin/gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Wno-misleading-indentation", "-Werror",
        "-I", str(bt_dir), str(bt_dir / "TestWcnPower.c"), str(bt_dir / "WcnPower.c"), "-o", str(test_wcn_bin),
    ], "host-test-wcn-power-compile-w29t", OUT, env=dict(os.environ))
    run([str(test_wcn_bin)], "host-test-wcn-power-run-w29t", OUT, env=dict(os.environ))

    old_wcn_obj = OUT / "WcnPower.old.o"
    old_wcn_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "WcnPower.o"]))
    new_wcn_obj = OUT / "WcnPower.o"
    bt_fs_inc = OUT / "bt_freestanding"
    bt_fs_inc.mkdir(exist_ok=True)
    (bt_fs_inc / "string.h").write_text(
        "#pragma once\n#include <stddef.h>\n"
        "void *memset(void *, int, size_t);\nvoid *memcpy(void *, const void *, size_t);\n"
        "int strcmp(const char *, const char *);\nsize_t strlen(const char *);\n",
        encoding="utf-8",
    )
    run([
        str(CLANG), "--target=arm64-apple-ios17.0", "-std=c11", "-O2",
        "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-nostdinc", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-isystem", "/root/llvm-20/lib/clang/20/include",
        "-I", str(bt_fs_inc), "-I", str(bt_dir),
        "-c", str(bt_dir / "WcnPower.c"), "-o", str(new_wcn_obj),
    ], "bt-wcn-power-compile-w29t", OUT, env=env)
    verify_scalar_no_init(new_wcn_obj, OUT, "WcnPower.o")
    assert_zero_fp_simd_obj(new_wcn_obj, "WcnPower.o")
    check_zero_fp_simd_diff(old_wcn_obj, new_wcn_obj, "WcnPower.o")
    new_wcn_sha = sha_file(new_wcn_obj)

    bt_inc_dir = OUT / "bt_inc"
    bt_inc_dir.mkdir()
    for fname, srcp in BT_SOURCES_MAP.items():
        shutil.copy2(srcp, bt_inc_dir / fname)
    btb_text = (bt_inc_dir / "BtBridge.c").read_text(encoding="utf-8")
    old_ready = "    if (!status && f[1] == PbEvtCommandComplete && opcode == PbOpErroneousData) stack_ready(b, now);"
    btb_text = btb_text.replace(old_ready, "    /* Native init completion now decides ready; optional0c5b may be absent. */", 1)
    disc_inc = (bt_dir / "Discovery.inc").read_text(encoding="utf-8")
    btb_text = btb_text.replace("static uint32_t ring_used", disc_inc + "\nstatic uint32_t ring_used", 1)
    btb_text = btb_text.replace("    b->io = io;", "    b->io = io;\n    discovery_init(b);", 1)
    btb_text = btb_text.replace("        else b->frames_up++;", "        else {b->frames_up++;discovery_up(b,b->scratch,bytes);}", 1)
    btb_text = btb_text.replace("    if (opcode == PbOpHostCompleted) return;", "    discovery_tx(b,opcode);\n    if (opcode == PbOpHostCompleted) return;", 1)
    btb_text = patch_bt_bridge_w29t(btb_text)
    derived_btb_c = OUT / "BtBridge.derived.c"
    derived_btb_c.write_text(btb_text, encoding="utf-8")

    old_btb_obj = OUT / "BtBridge.old.o"
    old_btb_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "BtBridge.o"]))
    new_btb_obj = OUT / "BtBridge.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0", "-std=c11", "-O2",
        "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-I", str(bt_inc_dir),
        "-c", str(derived_btb_c), "-o", str(new_btb_obj),
    ], "bt-bridge-compile-w29t", OUT, env=env)
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    btb_raw = new_btb_obj.read_bytes()
    for m in (b"[bt-w29t] mask-out", b"[bt-w29t] ext-conn", b"[bt-w29t] le-meta"):
        assert m in btb_raw, f"Missing marker {m!r} in BtBridge.o"
    new_btb_sha = sha_file(new_btb_obj)

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract-w29t", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_wcn_obj, bt_ar_dir / "WcnPower.o")
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar-w29t", OUT, cwd=bt_ar_dir)
    print(f"[OK] Step 2 libEldenBluetooth.a rebuilt (WcnPower + BtBridge 0x2001/0x2043/RPA/0x200e, 0 FP/SIMD): {new_btb_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 3: libShengUfs.a (ShengUfs.o with txScratch[4096] + frame-hd/frame-roi + EldenMotion W4)
    # ------------------------------------------------------------------
    w19_sdam = WAVE19_WORK / "ufs/EldenSdamRecovery.inc"
    wt_usb_inc = WORKTREE / "scripts/driver-patches/EldenUsbDebugXnu.inc"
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
    }
    for fname, fdata in ufs_files.items():
        if fname not in ("EldenSdamRecovery.inc", "EldenPowerStartup.inc"):
            (ufs_src_dir / fname).write_bytes(fdata)
    pds_mod = load_py_module("patch_elden_data_store", WORKTREE / "scripts/patch-elden-data-store.py")
    pds_mod.patch_ufs(ufs_src_dir)
    (ufs_src_dir / "EldenSdamRecovery.inc").write_bytes(w19_sdam.read_bytes())
    (ufs_src_dir / "EldenPowerStartup.inc").write_bytes(patched_pwr.encode("utf-8"))

    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    ufs_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ufs_cmd = list(res[str(ufs_idx)]["command"])
    ufs_ov = json.loads(Path(ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1]).read_text())
    def patch_ufs_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ufs_files:
                    n["external-contents"] = str(ufs_src_dir / bn)
            if "contents" in n:
                patch_ufs_ov(n["contents"])
    patch_ufs_ov(ufs_ov["roots"])
    ufs_ov["fallthrough"] = True
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))

    new_ufs_obj = OUT / "ShengUfs.o"
    ufs_cmd[ufs_cmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    ufs_cmd[ufs_cmd.index("-o") + 1] = str(new_ufs_obj)
    ins_ufs = ufs_cmd.index("-cc1") + 1
    ufs_cmd = ufs_cmd[:ins_ufs] + [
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
    run(ufs_cmd, "shengufs-compile-w29t", OUT, cwd=ufs_cwd, env=env)
    old_ufs_obj = OUT / "ShengUfs.old.o"
    old_ufs_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_ufs_ar), "ShengUfs.o"]))
    assert sections(new_ufs_obj).get("__DATA/__mod_init_func") == sections(old_ufs_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_ufs_obj, "ShengUfs.o")
    check_zero_fp_simd_diff(old_ufs_obj, new_ufs_obj, "ShengUfs.o")
    ufs_raw = new_ufs_obj.read_bytes()
    for m in (b"ELDEN ACK FRAME_HD", b"ELDEN ACK FRAME_ROI", b"ELDEN ACK TAP", b"ELDEN_EARLY_WDT handoff_disable"):
        assert m in ufs_raw, f"Missing marker {m!r} in ShengUfs.o"
    ufs_nm_u = subprocess.check_output([str(LLVM_NM), "-u", str(new_ufs_obj)], text=True)
    for sym in ("_elden_preview_request_hd", "_elden_preview_request_roi", "_elden_motion_w2_start"):
        assert sym in ufs_nm_u, f"Missing expected symbol ref {sym} in ShengUfs.o!"
    new_ufs_sha = sha_file(new_ufs_obj)

    ufs_ar_dir = OUT / "ufs_ar"
    ufs_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract-w29t", OUT, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_obj, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_ar_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar-w29t", OUT, cwd=ufs_ar_dir)
    print(f"[OK] Step 3 libShengUfs.a rebuilt (txScratch[4096] + frame-hd/roi + Motion W4, 0 FP/SIMD): {new_ufs_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 4: libNativeLegacyDisplay.late.a (EldenDisplayGlue.o with ELDEN_FRAME2 v2)
    # ------------------------------------------------------------------
    old_disp_obj = OUT / "EldenDisplayGlue.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenDisplayGlue.o"]))
    disp_src_text = (WAVE28S_WORK / "kernel/EldenDisplayGlue.cpp").read_text(encoding="utf-8")
    f2_anchor = 'extern "C" int elden_preview_request_now(void) {return startPreviewCapture(true);}'
    assert disp_src_text.count(f2_anchor) == 1
    disp_src_text = disp_src_text.replace(f2_anchor, f2_anchor + "\n" + FRAME2_CPP_BLOCK, 1)
    disp_glue_src = OUT / "EldenDisplayGlue.cpp"
    disp_glue_src.write_text(disp_src_text, encoding="utf-8")

    w28k_disp_dir = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto/kernel")
    dglue_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenDisplayGlue.cpp"))
    dcmd = list(res[str(dglue_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "EldenDisplayGlue.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/EldenDisplayGlue.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_glue_src)
    new_disp_obj = OUT / "EldenDisplayGlue.o"
    dcmd[dcmd.index("-o") + 1] = str(new_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        "-D", "ELDEN_WCN_POWER_BUILD=1",
        "-D", "ELDEN_BLUETOOTH_BUILD=1",
        "-I", str(WORKTREE / "drivers/EldenGpu"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-I", str(w28k_disp_dir),
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT
    run(dcmd, "compile-disp-glue-w29t", OUT, cwd=disp_cwd, env=llvm_env)
    assert sections(new_disp_obj).get("__DATA/__mod_init_func") == sections(old_disp_obj).get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_disp_obj, "EldenDisplayGlue.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "EldenDisplayGlue.o")
    disp_nm_def = subprocess.check_output([str(LLVM_NM), "-g", "--defined-only", str(new_disp_obj)], text=True)
    assert "_elden_preview_request_hd" in disp_nm_def and "_elden_preview_request_roi" in disp_nm_def
    disp_nm_u = subprocess.check_output([str(LLVM_NM), "-u", str(new_disp_obj)], text=True)
    assert "_elden_wcn_power_start" in disp_nm_u and "_elden_bluetooth_inspect_start" in disp_nm_u
    new_disp_sha = sha_file(new_disp_obj)

    disp_ar_dir = OUT / "disp_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract-w29t", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "EldenDisplayGlue.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar-w29t", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 4 libNativeLegacyDisplay.late.a rebuilt (ELDEN_FRAME2 v2 RLE16+B64, 0 FP/SIMD): {new_disp_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 5: libEldenMotion.a (mot_SensorPageNativeHid.o 25 Hz accel floor)
    # ------------------------------------------------------------------
    motion_dir = WORKTREE / "drivers/EldenMotion"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        motion_dir / "SensorPageNativeHid.cpp", raw_snh_obj,
        [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"], OUT, "mot-SensorPageNativeHid-w29t",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "--redefine-sym=__ZN11IOHIDDevice9getReportEP18IOMemoryDescriptorjj=__ZN11IOHIDDevice9opaque182Ev",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late-w29t", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    assert b"hz=%u->%u eff=%u" in new_snh_obj.read_bytes()
    new_snh_sha = sha_file(new_snh_obj)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract-w29t", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar-w29t", OUT, cwd=mot_ar_dir)
    print(f"[OK] Step 5 libEldenMotion.a rebuilt (25Hz accel floor for orient, 0 FP/SIMD): {new_snh_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 6: libEldenPcie.a (Station.o + EldenWifiNet17.late.o fast-cache scan)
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
    assert b"if(link.step!=kLinkHandOff&&link.scan.count>0)" in s4

    dp_h_derived = sta_oem.dp_header((sta_root / "upstream/WifiDp.h").read_bytes(), single_pdev_bank=True, oem_index_bank=True)
    ce_h_derived = sta_oem.ce_header((sta_root.parent / "upstream/WifiCe.h").read_bytes())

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
    ], "host-test-profile-ready-compile-w29t", OUT, env=dict(os.environ))
    run([str(test_pr_bin)], "host-test-profile-ready-run-w29t", OUT, env=llvm_env)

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
    ], "wifi-station-compile-w29t", OUT, env=llvm_env)
    old_sta_obj = OUT / "Station.old.o"
    old_sta_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Station.o"]))
    verify_scalar_no_init(new_sta_obj, OUT, "Station.o")
    assert_zero_fp_simd_obj(new_sta_obj, "Station.o")
    check_zero_fp_simd_diff(old_sta_obj, new_sta_obj, "Station.o")
    new_sta_sha = sha_file(new_sta_obj)

    net17_dir = OUT / "wifi_net17"
    net17_dir.mkdir()
    new_net17_obj = build_wifi_net17_late(net17_dir)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    old_net17_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "EldenWifiNet17.late.o"]))
    assert_zero_fp_simd_obj(new_net17_obj, "EldenWifiNet17.late.o")
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    assert b"fast-cache (state=%u ssidLen=%u)" in new_net17_obj.read_bytes()
    new_net17_sha = sha_file(new_net17_obj)

    sta_defs = {n for n, v in global_symbols(new_sta_obj).items() if v[0] & 0x0E}
    sta_c_defs = {n for n in sta_defs if n.startswith("_elden_wifi_")}
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract-w29t", OUT, cwd=pcie_ar_dir)
    wrmb_orig = OUT / "WifiRuntimeMsiBinding.orig.o"
    shutil.copy2(pcie_ar_dir / "WifiRuntimeMsiBinding.o", wrmb_orig)
    weaken_macho_defined_symbols(wrmb_orig, pcie_ar_dir / "WifiRuntimeMsiBinding.o", sta_defs, sta_c_defs)
    shutil.copy2(new_sta_obj, pcie_ar_dir / "Station.o")
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar-w29t", OUT, cwd=pcie_ar_dir)
    print(f"[OK] Step 6 libEldenPcie.a rebuilt (Station + WifiNet17 50ms fast-cache, 0 FP/SIMD): sta={new_sta_sha[:12]} net17={new_net17_sha[:12]}")

    # ------------------------------------------------------------------
    # Step 7: Relink native.macho -> Prelink 30/30 -> entry/kernel.macho -> AVB boot_a
    # ------------------------------------------------------------------
    new_filelist_lines = []
    for l in w28y_filelist_lines:
        if l.endswith("/ubc_subr.o"):
            new_filelist_lines.append(str(new_ubc_obj))
        elif l.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_ke_obj))
        else:
            new_filelist_lines.append(l)
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    swap_map = {
        pcie_arg: f"-Wl,-force_load,{new_pcie_ar}",
        bt_arg: f"-Wl,-force_load,{new_bt_ar}",
        ufs_arg: f"-Wl,-force_load,{new_ufs_ar}",
        disp_arg: f"-Wl,-force_load,{new_disp_ar}",
        mot_arg: f"-Wl,-force_load,{new_mot_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w28y_lcmd]
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w29t", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28Y_WORK / "kernel/native.macho")
    native_bytes = (OUT / "native.macho").read_bytes()
    for req_b in (
        b"ELDEN_FRAME2_BEGIN",
        b"ELDEN ACK FRAME_HD",
        b"ELDEN ACK FRAME_ROI",
        b"backboardd,4ae84,21008052,01008052",
        b"dyld_shared_cache_arm64.21,6b145cc,",
        b"hz=%u->%u eff=%u",
        b"[bt-w29t] mask-out",
        b"fast-cache (state=%u ssidLen=%u)",
    ):
        assert req_b in native_bytes, f"Missing expected token in native.macho: {req_b!r}"
    w29t_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 7 native.macho linked & verified (0 new mod_init): {w29t_native_sha}")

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
    run(pre, "prelink-w29t", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, WORKTREE / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w29t", OUT, WORK)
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
    adt_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28w_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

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
        "wave": "wave29t-hd-forensics4",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "ubc_subr_sha256": new_ubc_sha,
        "kern_exec_sha256": new_ke_sha,
        "wcn_power_o_sha256": new_wcn_sha,
        "bt_bridge_o_sha256": new_btb_sha,
        "sheng_ufs_o_sha256": new_ufs_sha,
        "display_glue_o_sha256": new_disp_sha,
        "motion_snh_o_sha256": new_snh_sha,
        "station_o_sha256": new_sta_sha,
        "wifi_net17_o_sha256": new_net17_sha,
        "native_macho_sha256": w29t_native_sha,
        "kernel_macho_sha256": ek_sha,
        "cs_text_fixup_max": 96,
        "w29t_rules_count": len(W29T_RULES),
        "w29t_rules": W29T_RULES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 29t image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
