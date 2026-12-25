/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Single Source of Truth (R7-USR-01 / G13-01) for elden-appregd 20-byte SHA-256 CDHash.
 * Shared by:
 *   1. patches/xnu/EldenIconCpuCommon.inc (kern_exec.o exact-CDHash launch admit)
 *   2. patches/xnu/EldenAppregdAmfiGrant.inc (IOUserClient.o exact-CDHash AMFI MACF grant)
 *   3. scripts/build_and_package_stage7_fullstack_h34_110g.py (TrustCache + binary verify)
 *
 * Binary: edl_work/stage7-fullstack-h35-110g/appregd/elden-appregd
 * Size:   175664 B (pageSize=4096, DER entitlements=true, com.apple.private.security.no-sandbox=true)
 * SHA256: b7967082beb38678bcddc9825b5ef432089bd7619c579bfe567b2021e7a7598e
 * CDHash: e0da2457a1ff67cad8b2467f1f95d37f0036577f
 */
#ifndef ELDEN_APPREGD_CDHASH_H
#define ELDEN_APPREGD_CDHASH_H

#define ELDEN_APPREGD_CDHASH_HEX "e0da2457a1ff67cad8b2467f1f95d37f0036577f"
#define ELDEN_APPREGD_CDHASH_BYTES \
    0xe0, 0xda, 0x24, 0x57, 0xa1, 0xff, 0x67, 0xca, 0xd8, 0xb2, \
    0x46, 0x7f, 0x1f, 0x95, 0xd3, 0x7f, 0x00, 0x36, 0x57, 0x7f

#endif /* ELDEN_APPREGD_CDHASH_H */
