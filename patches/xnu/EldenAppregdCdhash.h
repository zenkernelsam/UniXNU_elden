/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Single Source of Truth (R7-USR-01 / G13-01) for elden-appregd 20-byte SHA-256 CDHash.
 * Shared by:
 *   1. patches/xnu/EldenIconCpuCommon.inc (kern_exec.o exact-CDHash launch admit)
 *   2. patches/xnu/EldenAppregdAmfiGrant.inc (IOUserClient.o exact-CDHash AMFI MACF grant)
 *   3. scripts/build_and_package_stage7_fullstack_h34_110g.py (TrustCache + binary verify)
 *
 * Binary: edl_work/stage7-fullstack-h34-110g/appregd/elden-appregd
 * Size:   175568 B (pageSize=4096, DER entitlements=true)
 * SHA256: 760e5ab191e0d3b3a9836499ddb0bdda84075d9281c0e43a047e5fe0604669e9
 * CDHash: c785d02d786e548130e3083e5b5acbca4f25214e
 */
#ifndef ELDEN_APPREGD_CDHASH_H
#define ELDEN_APPREGD_CDHASH_H

#define ELDEN_APPREGD_CDHASH_HEX "c785d02d786e548130e3083e5b5acbca4f25214e"
#define ELDEN_APPREGD_CDHASH_BYTES \
    0xc7, 0x85, 0xd0, 0x2d, 0x78, 0x6e, 0x54, 0x81, 0x30, 0xe3, \
    0x08, 0x3e, 0x5b, 0x5a, 0xcb, 0xca, 0x4f, 0x25, 0x21, 0x4e

#endif /* ELDEN_APPREGD_CDHASH_H */
