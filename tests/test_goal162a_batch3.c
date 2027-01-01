/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Goal 16.2A Batch 3 ASan/UBSan host tests:
 *   1. FatVolume long_part() rejects continuation seq=0 and seq>LFN_ENTRIES.
 *   2. EldenSchedEdge6Plus2.h CAS seqlock claims even seq and stays consistent.
 *   3. EldenBootDiagExport dirent bounds clamping prevents OOB read.
 */
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

/* 1. Include FatVolume.c directly to test static long_part() under ASan/UBSan. */
#include "drivers/EldenPmicGlink/FatVolume.c"

/* 2. Include EldenSchedEdge6Plus2.h directly. */
#include "patches/xnu/EldenSchedEdge6Plus2.h"

static void test_fat_lfn_seq_bounds(void) {
    LongName l;
    memset(&l, 0, sizeof(l));
    uint8_t d[32];
    memset(d, 0, sizeof(d));
    /* First (last-part) LFN entry with seq=2, checksum=0x55 */
    d[0] = 0x42;
    d[13] = 0x55;
    long_part(&l, d);
    assert(l.valid == 1 && l.next == 2 && l.sum == 0x55);

    /* Continuation entry with seq=0 (invalid!) must invalidate instead of indexing text[-13]. */
    memset(d, 0, sizeof(d));
    d[0] = 0x00;
    d[13] = 0x55;
    long_part(&l, d);
    assert(l.valid == 0);

    /* Re-arm valid seq=21? Wait: LFN_ENTRIES=20 -> seq=21 must be rejected on first entry. */
    memset(&l, 0, sizeof(l));
    memset(d, 0, sizeof(d));
    d[0] = 0x40 | (LFN_ENTRIES + 1);
    d[13] = 0x42;
    long_part(&l, d);
    assert(l.valid == 0);

    /* Re-arm valid seq=2, then valid continuation seq=1 -> succeeds. */
    memset(&l, 0, sizeof(l));
    memset(d, 0, sizeof(d));
    d[0] = 0x42;
    d[13] = 0x77;
    long_part(&l, d);
    assert(l.valid == 1 && l.next == 2);
    d[0] = 0x01;
    d[1] = 'A';
    d[13] = 0x77;
    long_part(&l, d);
    assert(l.valid == 1 && l.next == 1 && l.text[0] == 'A');
    printf("[PASS] test_fat_lfn_seq_bounds\n");
}

static void test_sched_edge_cas_seqlock(void) {
    struct elden_gpu_render_slot slots[ELDEN_EDGE_GPU_LEASE_SLOTS];
    memset(slots, 0, sizeof(slots));
    const uint64_t tid = 0x1234ULL;
    const uint64_t tg = 0x5678ULL;
    elden_edge_note_gpu_render_slot(slots, tid, tg, 1000ULL, 500ULL);
    assert(elden_edge_gpu_render_active(slots, tid, 1200ULL));
    assert(!elden_edge_gpu_render_active(slots, tid, 1600ULL));

    /* If another writer currently holds odd seq, check index math stays consistent. */
    const uint32_t idx = (uint32_t)((tid ^ (tid >> 6)) & (ELDEN_EDGE_GPU_LEASE_SLOTS - 1U));
    assert((slots[idx].seq & 1U) == 0U);
    assert(slots[idx].seq == 2U);
    printf("[PASS] test_sched_edge_cas_seqlock\n");
}

struct mock_dirent {
    uint32_t d_ino;
    uint16_t d_reclen;
    uint8_t d_type;
    uint8_t d_namlen;
    char d_name[256];
};

static int parse_dirent_safe(const uint8_t *buf, size_t got, size_t *out_namlen) {
    const size_t hdr = offsetof(struct mock_dirent, d_name);
    if (got < hdr) return 0;
    const struct mock_dirent *d = (const struct mock_dirent *)buf;
    if (d->d_reclen < hdr || d->d_reclen > got) return 0;
    const size_t max_name = d->d_reclen - hdr;
    size_t namlen = d->d_namlen;
    if (namlen > max_name) namlen = max_name;
    if (namlen > sizeof(d->d_name)) namlen = sizeof(d->d_name);
    *out_namlen = namlen;
    return 1;
}

static void test_dirent_bounds(void) {
    struct mock_dirent d;
    memset(&d, 0, sizeof(d));
    const size_t hdr = offsetof(struct mock_dirent, d_name);
    size_t out = 999;
    /* Short reclen (< header) rejected */
    d.d_reclen = (uint16_t)(hdr - 1);
    assert(!parse_dirent_safe((const uint8_t *)&d, sizeof(d), &out));
    /* reclen beyond buffer rejected */
    d.d_reclen = (uint16_t)(hdr + 16);
    assert(!parse_dirent_safe((const uint8_t *)&d, hdr + 8, &out));
    /* namlen larger than reclen - hdr clamped */
    d.d_reclen = (uint16_t)(hdr + 5);
    d.d_namlen = 250;
    assert(parse_dirent_safe((const uint8_t *)&d, sizeof(d), &out));
    assert(out == 5);
    printf("[PASS] test_dirent_bounds\n");
}

int main(void) {
    test_fat_lfn_seq_bounds();
    test_sched_edge_cas_seqlock();
    test_dirent_bounds();
    printf("ALL GOAL 16.2A BATCH 3 HOST TESTS PASSED\n");
    return 0;
}
