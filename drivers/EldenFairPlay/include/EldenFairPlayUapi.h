/* SPDX-License-Identifier: MPL-2.0 */
/*
 * Elden FairPlay UAPI v1 (canonical single definition for /dev/elden_fp)
 *
 * Derived from the UAPI/record layout design in NX789J:
 *   research/nx789j-hakios-ios26/patches/xnu-12377/added/bsd/dev/HakiosFairPlayCore.h
 *   research/nx789j-hakios-ios26/userland/redwood_fpdec.c
 * (NX789J project is MPL-2.0; source/license attribution preserved.)
 *
 * Only fixed-width integers, fixed structs, ioctl codes and compile-time
 * layout assertions live here. No crypto, policy, pointers to kernel
 * objects or userland helper code.
 *
 * records_user_addr is valid only for the duration of the REGISTER ioctl.
 * The kernel must copy the records synchronously; it must never retain the
 * user pointer. work16 is write-only and must be wiped by both sides.
 */
#ifndef ELDEN_FAIRPLAY_UAPI_H
#define ELDEN_FAIRPLAY_UAPI_H

#include <stddef.h>
#include <stdint.h>

#if defined(__APPLE__) || defined(KERNEL)
#include <sys/ioccom.h>
#define ELDEN_FP_IO(g, n)      _IO((g), (n))
#define ELDEN_FP_IOR(g, n, t)  _IOR((g), (n), t)
#define ELDEN_FP_IOW(g, n, t)  _IOW((g), (n), t)
#else
/*
 * Portable Darwin-compatible ioctl encoding for non-Darwin host tests only.
 * Matches XNU <sys/ioccom.h> (IOC_VOID=0x20000000, IOC_OUT=0x40000000,
 * IOC_IN=0x80000000, IOCPARM_MASK=0x1fff) without colliding with Linux
 * <sys/ioctl.h> _IOW/_IOR macros.
 */
#define ELDEN_FP_IOCPARM_MASK  0x1fffu
#define ELDEN_FP_IOC_VOID      0x20000000u
#define ELDEN_FP_IOC_OUT       0x40000000u
#define ELDEN_FP_IOC_IN        0x80000000u
#define ELDEN_FP_IOC(inout, group, num, len) \
	((unsigned long)((inout) | (((unsigned long)(len) & ELDEN_FP_IOCPARM_MASK) << 16) | \
	    (((unsigned long)(group)) << 8) | ((unsigned long)(num))))
#define ELDEN_FP_IO(g, n)      ELDEN_FP_IOC(ELDEN_FP_IOC_VOID, (g), (n), 0)
#define ELDEN_FP_IOR(g, n, t)  ELDEN_FP_IOC(ELDEN_FP_IOC_OUT,  (g), (n), sizeof(t))
#define ELDEN_FP_IOW(g, n, t)  ELDEN_FP_IOC(ELDEN_FP_IOC_IN,   (g), (n), sizeof(t))
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_FP_ABI_MAGIC        0x454C4650u /* "ELFP" */
#define ELDEN_FP_ABI_VERSION      1u
#define ELDEN_FP_DEV_PATH         "/dev/elden_fp"

#define ELDEN_FP_FLAG_NONE        0u
#define ELDEN_FP_FLAG_REPLACE     (1u << 0)
#define ELDEN_FP_FLAG_ZERO_IV     (1u << 1)
#define ELDEN_FP_VALID_FLAGS      (ELDEN_FP_FLAG_REPLACE | ELDEN_FP_FLAG_ZERO_IV)

#define ELDEN_FP_RECORD_BYTES     32u  /* wrapped16[16] | page_iv[16] */
#define ELDEN_FP_PAGE_SIZE        4096u
#define ELDEN_FP_CPU_TYPE_ARM64   0x0100000Cu

/* 96 bytes; natural alignment; all offsets are asserted below. */
struct elden_fp_reg_req {
	uint32_t magic;             /* +0  ELDEN_FP_ABI_MAGIC */
	uint32_t version;           /* +4  ELDEN_FP_ABI_VERSION */
	uint32_t flags;             /* +8  ELDEN_FP_FLAG_* */
	uint32_t dev;               /* +12 fstat st_dev / vnode va_fsid low 32 bits */
	uint64_t ino;               /* +16 fstat st_ino / va_fileid */
	uint64_t file_size;         /* +24 full container file size */
	uint64_t slice_offset;      /* +32 FAT slice file offset; 0 for thin */
	uint32_t cpu_type;          /* +40 ELDEN_FP_CPU_TYPE_ARM64 for this port */
	uint32_t cpu_subtype;       /* +44 original Mach-O subtype */
	uint32_t cryptoff;          /* +48 slice-relative encrypted offset, 4K aligned */
	uint32_t cryptsize;         /* +52 encrypted byte count, 4K multiple, non-zero */
	uint32_t page_count;        /* +56 must equal cryptsize / 4096 */
	uint32_t reserved0;         /* +60 must be zero */
	uint8_t  work16[16];        /* +64 SINF-derived work key; write-only */
	uint64_t records_user_addr; /* +80 user pointer, valid only for this ioctl */
	uint64_t records_bytes;     /* +88 must equal page_count * 32 */
};

/* 32 bytes; registration identity key is (dev, ino, cpu_type, cpu_subtype). */
struct elden_fp_unreg_req {
	uint32_t magic;             /* +0 */
	uint32_t version;           /* +4 */
	uint32_t dev;               /* +8 */
	uint32_t cpu_type;          /* +12; 0 unregisters all slices for (dev, ino) */
	uint64_t ino;               /* +16 */
	uint32_t cpu_subtype;       /* +24 */
	uint32_t reserved0;         /* +28 must be zero */
};

/* 80 bytes; non-secret counters only. */
struct elden_fp_stats {
	uint32_t magic;             /* +0 */
	uint32_t version;           /* +4 */
	uint32_t reg_count;         /* +8 */
	uint32_t max_entries;       /* +12 */
	uint64_t total_pages;       /* +16 includes retired entries */
	uint64_t total_rec_bytes;   /* +24 includes retired entries */
	uint64_t hit_attach;        /* +32 */
	uint64_t miss_attach;       /* +40 */
	uint64_t pages_decrypted;   /* +48 */
	uint64_t decrypt_errors;    /* +56 */
	uint64_t idempotent_hits;   /* +64 */
	uint64_t unreg_count;       /* +72 */
};

#define ELDEN_FP_IOC_REGISTER \
	ELDEN_FP_IOW('E', 1, struct elden_fp_reg_req)
#define ELDEN_FP_IOC_UNREGISTER \
	ELDEN_FP_IOW('E', 2, struct elden_fp_unreg_req)
#define ELDEN_FP_IOC_FLUSH_ALL \
	ELDEN_FP_IO('E', 3)
#define ELDEN_FP_IOC_GET_STATS \
	ELDEN_FP_IOR('E', 4, struct elden_fp_stats)

#if defined(__cplusplus)
#define ELDEN_FP_STATIC_ASSERT(cond, msg) static_assert(cond, msg)
#else
#define ELDEN_FP_STATIC_ASSERT(cond, msg) _Static_assert(cond, msg)
#endif

ELDEN_FP_STATIC_ASSERT(sizeof(struct elden_fp_reg_req) == 96u, "reg_req size");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, magic) == 0u, "reg.magic");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, version) == 4u, "reg.version");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, flags) == 8u, "reg.flags");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, dev) == 12u, "reg.dev");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, ino) == 16u, "reg.ino");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, file_size) == 24u, "reg.file_size");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, slice_offset) == 32u, "reg.slice_offset");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, cpu_type) == 40u, "reg.cpu_type");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, cpu_subtype) == 44u, "reg.cpu_subtype");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, cryptoff) == 48u, "reg.cryptoff");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, cryptsize) == 52u, "reg.cryptsize");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, page_count) == 56u, "reg.page_count");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, reserved0) == 60u, "reg.reserved0");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, work16) == 64u, "reg.work16");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, records_user_addr) == 80u, "reg.records_user_addr");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_reg_req, records_bytes) == 88u, "reg.records_bytes");

ELDEN_FP_STATIC_ASSERT(sizeof(struct elden_fp_unreg_req) == 32u, "unreg_req size");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, magic) == 0u, "unreg.magic");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, version) == 4u, "unreg.version");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, dev) == 8u, "unreg.dev");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, cpu_type) == 12u, "unreg.cpu_type");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, ino) == 16u, "unreg.ino");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, cpu_subtype) == 24u, "unreg.cpu_subtype");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_unreg_req, reserved0) == 28u, "unreg.reserved0");

ELDEN_FP_STATIC_ASSERT(sizeof(struct elden_fp_stats) == 80u, "stats size");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, magic) == 0u, "stats.magic");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, version) == 4u, "stats.version");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, reg_count) == 8u, "stats.reg_count");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, max_entries) == 12u, "stats.max_entries");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, total_pages) == 16u, "stats.total_pages");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, total_rec_bytes) == 24u, "stats.total_rec_bytes");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, hit_attach) == 32u, "stats.hit_attach");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, miss_attach) == 40u, "stats.miss_attach");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, pages_decrypted) == 48u, "stats.pages_decrypted");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, decrypt_errors) == 56u, "stats.decrypt_errors");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, idempotent_hits) == 64u, "stats.idempotent_hits");
ELDEN_FP_STATIC_ASSERT(offsetof(struct elden_fp_stats, unreg_count) == 72u, "stats.unreg_count");

#undef ELDEN_FP_STATIC_ASSERT

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_FAIRPLAY_UAPI_H */
