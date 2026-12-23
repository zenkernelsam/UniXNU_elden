/* SPDX-License-Identifier: MPL-2.0 */
/*
 * EldenFairPlay.h -- Y700 Elden XNU-10063 FairPlay pager entry points.
 *
 * Compile-time default is OFF (ELDEN_FAIRPLAY_ENABLED=0). Even when compiled
 * with ELDEN_FAIRPLAY_ENABLED=1, runtime boot-arg `efp` defaults to 0
 * (zero /dev/elden_fp node, zero text_crypter_create hook, zero boot-args delta).
 */
#ifndef _ELDEN_FAIRPLAY_H_
#define _ELDEN_FAIRPLAY_H_

#ifndef ELDEN_FAIRPLAY_ENABLED
#define ELDEN_FAIRPLAY_ENABLED 0
#endif

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Called from bsd_init.c immediately after devfs_kernel_mount().
 * Safe to call unconditionally: when ELDEN_FAIRPLAY_ENABLED == 0 or efp == 0,
 * performs zero allocations, zero devfs node creation, and zero hook install.
 */
void elden_fairplay_init(void);

#ifdef __cplusplus
}
#endif

#endif /* _ELDEN_FAIRPLAY_H_ */
