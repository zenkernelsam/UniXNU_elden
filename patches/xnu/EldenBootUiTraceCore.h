// SPDX-License-Identifier: MIT
// Adapted from UniXNU-sheng/package/BootUiTraceCore.h for Y700-Elden (21H461 / ARM64 / Wave 45s2).
// Pure scalar, bounded stack slices, zero heap allocation in core helpers.
#ifndef ELDEN_BOOT_UI_TRACE_CORE_H
#define ELDEN_BOOT_UI_TRACE_CORE_H
#include <stdint.h>
#include <string.h>

#define ELDEN_BT_MAX_THREADS 64u
#define ELDEN_BT_FRAMES      12u
#define ELDEN_BT_KFRAMES     12u
#define ELDEN_BT_ROLES       4u

#ifndef ELDEN_BT_USER_BITS
#define ELDEN_BT_USER_BITS 39u
#endif
#ifndef ELDEN_BT_STRIP_PC
#define ELDEN_BT_STRIP_PC(v) (v)
#endif

struct elden_bt_entry {
    uint64_t pc, lr, fp;
    uint64_t frames[ELDEN_BT_FRAMES];
    uint64_t regs[8];
    uint64_t trap;
    int peer;
    unsigned peer_code;
    unsigned index, error;
    char role;
};

typedef int (*elden_bt_reader)(void *ctx, uint64_t addr, void *dst, unsigned size);

static inline int elden_bt_user_ok(uint64_t addr, unsigned size)
{
    const uint64_t lim = UINT64_C(1) << ELDEN_BT_USER_BITS;
    return addr >= 4096u && addr < lim && size <= lim - addr;
}

static inline void elden_bt_walk(struct elden_bt_entry *e, elden_bt_reader read_fn, void *ctx)
{
    uint64_t fp = e->fp;
    for (unsigned i = 0; i < ELDEN_BT_FRAMES && fp; ++i) {
        uint64_t pair[2] = {0, 0};
        if (!elden_bt_user_ok(fp, sizeof(pair)) || (fp & 15u)) {
            e->error = 2u;
            break;
        }
        if (read_fn(ctx, fp, pair, sizeof(pair))) {
            e->error = 1u;
            break;
        }
        pair[1] = ELDEN_BT_STRIP_PC(pair[1]);
        if (pair[1] && !elden_bt_user_ok(pair[1], 4u)) {
            e->error = 2u;
            break;
        }
        e->frames[i] = pair[1];
        if (!pair[0]) break;
        if (pair[0] <= fp || pair[0] - fp > 1048576u) {
            e->error = 3u;
            break;
        }
        fp = pair[0];
    }
}

#endif /* ELDEN_BOOT_UI_TRACE_CORE_H */
