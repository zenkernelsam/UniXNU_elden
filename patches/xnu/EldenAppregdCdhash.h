/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Single Source of Truth (R7-USR-01 / G13-01) for elden-appregd 20-byte SHA-256 CDHash.
 * Shared by:
 *   1. patches/xnu/EldenIconCpuCommon.inc (kern_exec.o exact-CDHash launch admit)
 *   2. patches/xnu/EldenAppregdAmfiGrant.inc (IOUserClient.o exact-CDHash AMFI MACF grant)
 *   3. scripts/build_and_package_stage7_fullstack_h34_110g.py (TrustCache + binary verify)
 *
 * Binary: edl_work/stage7-fullstack-h35c-110g/appregd/elden-appregd
 * Size:   176592 B (pageSize=4096, DER entitlements=true, com.apple.private.security.no-sandbox=true + DataVault storage entitlements)
 * SHA256: 3a372ad2c79199053192ef10d2e36f5a5a15117de386f944fa0446a6f27f19fc
 * CDHash: cb82e489369176932f6a1c67b5a1cb9da7e9f4e1
 */
#ifndef ELDEN_APPREGD_CDHASH_H
#define ELDEN_APPREGD_CDHASH_H

#define ELDEN_APPREGD_CDHASH_HEX "cb82e489369176932f6a1c67b5a1cb9da7e9f4e1"
#define ELDEN_APPREGD_CDHASH_BYTES \
    0xcb, 0x82, 0xe4, 0x89, 0x36, 0x91, 0x76, 0x93, 0x2f, 0x6a, \
    0x1c, 0x67, 0xb5, 0xa1, 0xcb, 0x9d, 0xa7, 0xe9, 0xf4, 0xe1

#endif /* ELDEN_APPREGD_CDHASH_H */
