/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 14.2-HW-2: --native-once synchronous consume-before-activate A/B plugin switcher.
 *
 * Mirrors Baldur BootWatchdogPolicy.c:176-215:
 *   - Strictly accepts only regular file, uid==0, (mode & 022)==0, nlink==1, size==8, no symlink.
 *   - Requires content "native1\n"; synchronously overwrites to "native0\n" (IO_SYNC + close==0)
 *     BEFORE returning true so a crash/panic automatically reverts on the next boot.
 *   - Any alternate 21H461 plugin bundle must still have its CDHash in StaticTrustCache.
 */
#ifndef ELDEN_NATIVE_ONCE_H
#define ELDEN_NATIVE_ONCE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_NATIVE_ONCE_PATH "/private/var/db/elden-native-once"
#define ELDEN_NATIVE_ONCE_LEN  8U

typedef struct {
    bool     is_regular;
    bool     is_symlink;
    uint32_t uid;
    uint32_t mode;
    uint32_t nlink;
    uint64_t size;
} EldenNativeOnceMeta;

typedef struct {
    void *ctx;
    bool (*read_meta)(void *ctx, EldenNativeOnceMeta *out_meta);
    bool (*read_bytes)(void *ctx, uint8_t buf[ELDEN_NATIVE_ONCE_LEN]);
    /* Must perform synchronous IO_SYNC write and verify close() == 0. */
    bool (*write_sync_and_close)(void *ctx, const uint8_t buf[ELDEN_NATIVE_ONCE_LEN]);
} EldenNativeOnceIo;

bool elden_native_once_meta_valid(const EldenNativeOnceMeta *meta);
bool elden_native_once_consume(const EldenNativeOnceIo *io);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_NATIVE_ONCE_H */
