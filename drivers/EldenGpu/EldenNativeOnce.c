/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 14.2-HW-2: --native-once synchronous consume-before-activate state machine. */
#include "EldenNativeOnce.h"

static const uint8_t kArmed[ELDEN_NATIVE_ONCE_LEN]    = { 'n', 'a', 't', 'i', 'v', 'e', '1', '\n' };
static const uint8_t kDisarmed[ELDEN_NATIVE_ONCE_LEN] = { 'n', 'a', 't', 'i', 'v', 'e', '0', '\n' };

bool elden_native_once_meta_valid(const EldenNativeOnceMeta *meta) {
    if (!meta) return false;
    if (!meta->is_regular || meta->is_symlink) return false;
    if (meta->uid != 0U) return false;
    if ((meta->mode & 022U) != 0U) return false;
    if (meta->nlink != 1U) return false;
    if (meta->size != ELDEN_NATIVE_ONCE_LEN) return false;
    return true;
}

bool elden_native_once_consume(const EldenNativeOnceIo *io) {
    if (!io || !io->read_meta || !io->read_bytes || !io->write_sync_and_close) return false;
    EldenNativeOnceMeta meta;
    __builtin_memset(&meta, 0, sizeof(meta));
    if (!io->read_meta(io->ctx, &meta)) return false;
    if (!elden_native_once_meta_valid(&meta)) return false;
    uint8_t buf[ELDEN_NATIVE_ONCE_LEN];
    if (!io->read_bytes(io->ctx, buf)) return false;
    if (__builtin_memcmp(buf, kArmed, ELDEN_NATIVE_ONCE_LEN) != 0) return false;
    /* MUST persist "native0\n" synchronously BEFORE allowing activation. */
    if (!io->write_sync_and_close(io->ctx, kDisarmed)) return false;
    return true;
}
