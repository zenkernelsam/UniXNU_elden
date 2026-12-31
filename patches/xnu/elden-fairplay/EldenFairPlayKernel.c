/* SPDX-License-Identifier: MPL-2.0 */
/*
 * EldenFairPlayKernel.c -- Y700 Elden XNU-10063 in-kernel FairPlay 4KB pager
 * (EFP-G1 / EFP-G2 / EFP-G3).
 *
 * Derived from NX789J hakios_fairplay.c (MPL-2.0/MIT) and adapted to Y700
 * SSOT §8.1 invariants:
 *   - Compile-time default OFF (ELDEN_FAIRPLAY_ENABLED=0).
 *   - Runtime boot-arg `efp` defaults to 0 (valid values: 0, 1, 3; invalid -> 0).
 *     * 0: zero /dev/elden_fp node, zero text_crypter_create hook, zero allocs.
 *     * 1: /dev/elden_fp control plane only (0600 root-only), no pager hook.
 *     * 3: /dev/elden_fp control plane + text_crypter_create pager hook.
 *   - EFP-C1: typed entry allocator (kalloc_type/kfree_type) separated from raw
 *     record allocator (kalloc_data/kfree_data).
 *   - EFP-C2: live/retired accounting deducted only on final entry_release.
 *   - EFP-C3: lock-held checked attach (fsid/ino/file_size/cpu) returning retained entry.
 *   - EFP-G2: per-attach typed EldenFpBinding holding retained HakiosFpEntry*;
 *     hot-path page_decrypt is lock-free, 0-alloc, 0-printf, pure integer;
 *     crypt_end frees binding and calls entry_release; abandoned binding cap
 *     (ELDEN_FP_MAX_BINDINGS=1024, fail-closed).
 *   - EFP-G3: read-only sysctl hw.elden_fp_stats (non-secret counters only).
 */

#include "EldenFairPlay.h"

#if !ELDEN_FAIRPLAY_ENABLED

void
elden_fairplay_init(void)
{
	/* Default-disabled build: zero nodes, zero hooks, zero allocations. */
}

#else /* ELDEN_FAIRPLAY_ENABLED */

#include <kern/kalloc.h>
#include <kern/locks.h>
#include <kern/page_decrypt.h>
#include <libkern/libkern.h>
#include <mach/kern_return.h>
#include <mach/mach_types.h>
#include <miscfs/devfs/devfs.h>
#include <pexpert/pexpert.h>
#include <sys/conf.h>
#include <sys/errno.h>
#include <sys/fcntl.h>
#include <sys/ioccom.h>
#include <sys/kauth.h>
#include <sys/mount.h>
#include <sys/param.h>
#include <sys/proc.h>
#include <sys/sysctl.h>
#include <sys/systm.h>
#include <sys/vnode.h>

#include "../../../drivers/EldenFairPlay/include/EldenFairPlayUapi.h"
#include "EldenFairPlayCore.h"

#define ELDEN_FP_IORETURN_NOT_PRIVILEGED ((int)0xE00002C1u)
#define ELDEN_FP_BINDING_MAGIC           0x45465042u /* "EFPB" */
#define ELDEN_FP_MAX_BINDINGS            1024u
#define ELDEN_FP_BUDGET_BYTES            (64u * 1024u * 1024u) /* 64 MiB */

typedef struct EldenFpBinding {
	uint32_t       magic;
	uint32_t       reserved;
	uint64_t       handle;
	uint64_t       generation;
	HakiosFpEntry *entry;
} EldenFpBinding;

/* Boot-arg switch: 0=off (default), 1=control plane only, 3=control+pager hook */
static TUNABLE(uint32_t, efp_mode_arg, "efp", 0);

static LCK_GRP_DECLARE(g_efp_lck_grp, "elden-fairplay");
static LCK_MTX_DECLARE(g_efp_mtx, &g_efp_lck_grp);

static HakiosFpRegistry g_efp_reg;
static uint32_t g_efp_effective_mode = 0u;
static bool g_efp_ready = false;
static bool g_efp_hook_installed = false;
static int g_efp_cdev_major = -1;
static void *g_efp_devfs_node = NULL;

static uint64_t g_efp_bindings_active = 0ULL;
static uint64_t g_efp_bindings_created = 0ULL;
static uint64_t g_efp_bindings_ended = 0ULL;
static uint64_t g_efp_binding_cap_rejects = 0ULL;

/* EFP-C1: Typed entry allocator vs raw data allocator */
static void *
elden_fp_alloc_entry_cb(void *ctx)
{
	(void)ctx;
	return kalloc_type(HakiosFpEntry, Z_WAITOK | Z_ZERO);
}

static void
elden_fp_free_entry_cb(void *ptr, void *ctx)
{
	(void)ctx;
	if (ptr != NULL) {
		kfree_type(HakiosFpEntry, ptr);
	}
}

static void *
elden_fp_alloc_raw_cb(size_t bytes, void *ctx)
{
	(void)ctx;
	if (bytes == 0u || bytes > ELDEN_FP_BUDGET_BYTES) {
		return NULL;
	}
	return kalloc_data((vm_size_t)bytes, Z_WAITOK);
}

static void
elden_fp_free_raw_cb(void *ptr, size_t bytes, void *ctx)
{
	(void)ctx;
	if (ptr != NULL && bytes > 0u) {
		kfree_data(ptr, (vm_size_t)bytes);
	}
}

static void
elden_fp_lock_cb(void *ctx)
{
	(void)ctx;
	lck_mtx_lock(&g_efp_mtx);
}

static void
elden_fp_unlock_cb(void *ctx)
{
	(void)ctx;
	lck_mtx_unlock(&g_efp_mtx);
}

static int
elden_fp_err_to_errno(int32_t rc)
{
	switch (rc) {
	case HAKIOS_FP_OK:
		return 0;
	case HAKIOS_FP_ERR_INVAL:
	case HAKIOS_FP_ERR_FORMAT:
		return EINVAL;
	case HAKIOS_FP_ERR_BOUNDS:
		return E2BIG;
	case HAKIOS_FP_ERR_NOT_FOUND:
		return ENOENT;
	case HAKIOS_FP_ERR_FULL:
		return ENOSPC;
	case HAKIOS_FP_ERR_NOMEM:
		return ENOMEM;
	case HAKIOS_FP_ERR_EXISTS:
		return EEXIST;
	case HAKIOS_FP_ERR_BUSY:
		return EBUSY;
	default:
		return EIO;
	}
}

static int32_t
elden_fp_validate_uapi_reg(const struct elden_fp_reg_req *req)
{
	if (req == NULL) {
		return HAKIOS_FP_ERR_INVAL;
	}
	if (req->magic != ELDEN_FP_ABI_MAGIC || req->version != ELDEN_FP_ABI_VERSION) {
		return HAKIOS_FP_ERR_FORMAT;
	}
	if ((req->flags & ~ELDEN_FP_VALID_FLAGS) != 0u || req->reserved0 != 0u) {
		return HAKIOS_FP_ERR_INVAL;
	}
	if (req->ino == 0ULL || req->cpu_type != ELDEN_FP_CPU_TYPE_ARM64) {
		return HAKIOS_FP_ERR_INVAL;
	}
	if ((req->slice_offset & (uint64_t)HAKIOS_FP_PAGE_MASK) != 0ULL ||
	    (req->cryptoff & HAKIOS_FP_PAGE_MASK) != 0u ||
	    req->cryptsize == 0u || (req->cryptsize & HAKIOS_FP_PAGE_MASK) != 0u) {
		return HAKIOS_FP_ERR_INVAL;
	}
	if (req->file_size == 0ULL || req->slice_offset > req->file_size ||
	    (uint64_t)req->cryptoff > req->file_size - req->slice_offset ||
	    (uint64_t)req->cryptsize > req->file_size - req->slice_offset - (uint64_t)req->cryptoff) {
		return HAKIOS_FP_ERR_BOUNDS;
	}
	uint32_t expected_pages = req->cryptsize >> HAKIOS_FP_PAGE_SHIFT;
	if (req->page_count == 0u ||
	    req->page_count > (ELDEN_FP_BUDGET_BYTES / ELDEN_FP_RECORD_BYTES) ||
	    req->page_count != expected_pages) {
		return HAKIOS_FP_ERR_INVAL;
	}
	if (req->records_user_addr == 0ULL ||
	    req->records_bytes != (uint64_t)req->page_count * (uint64_t)ELDEN_FP_RECORD_BYTES ||
	    req->records_bytes > ELDEN_FP_BUDGET_BYTES) {
		return HAKIOS_FP_ERR_BOUNDS;
	}
	return HAKIOS_FP_OK;
}

static int32_t
elden_fp_validate_uapi_unreg(const struct elden_fp_unreg_req *req)
{
	if (req == NULL) {
		return HAKIOS_FP_ERR_INVAL;
	}
	if (req->magic != ELDEN_FP_ABI_MAGIC || req->version != ELDEN_FP_ABI_VERSION) {
		return HAKIOS_FP_ERR_FORMAT;
	}
	if (req->reserved0 != 0u || req->ino == 0ULL) {
		return HAKIOS_FP_ERR_INVAL;
	}
	return HAKIOS_FP_OK;
}

/* ============================================================================
 * EFP-G2: Hot Path (lock-free, 0-alloc, 0-printf, pure integer)
 * ============================================================================ */

static int
elden_fp_page_decrypt(const void *src_vaddr, void *dst_vaddr,
    unsigned long long src_offset, void *crypt_ops)
{
	if (!g_efp_ready || src_vaddr == NULL || dst_vaddr == NULL || crypt_ops == NULL) {
		hakios_fp_note_decrypt_err(NULL, &g_efp_reg.stats);
		return KERN_MEMORY_ERROR;
	}
	EldenFpBinding *binding = (EldenFpBinding *)crypt_ops;
	if (__atomic_load_n(&binding->magic, __ATOMIC_ACQUIRE) != ELDEN_FP_BINDING_MAGIC || binding->entry == NULL) {
		hakios_fp_note_decrypt_err(NULL, &g_efp_reg.stats);
		return KERN_MEMORY_ERROR;
	}
	int32_t rc = hakios_fp_decrypt_page_at_file_offset(
	    binding->entry, (uint64_t)src_offset,
	    (const uint8_t *)src_vaddr, (uint8_t *)dst_vaddr, &g_efp_reg.stats);
	if (rc == HAKIOS_FP_ERR_UNENCRYPTED) {
		if (dst_vaddr != src_vaddr) {
			memcpy(dst_vaddr, src_vaddr, ELDEN_FP_PAGE_SIZE);
		}
		return 0;
	}
	return (rc == HAKIOS_FP_OK) ? 0 : KERN_MEMORY_ERROR;
}

static void
elden_fp_crypt_end(void *crypt_ops)
{
	if (crypt_ops == NULL) {
		return;
	}
	EldenFpBinding *binding = (EldenFpBinding *)crypt_ops;
	if (__atomic_exchange_n(&binding->magic, 0u, __ATOMIC_ACQ_REL) != ELDEN_FP_BINDING_MAGIC) {
		return;
	}
	HakiosFpEntry *entry = binding->entry;
	hakios_fp_secure_zero(binding, sizeof(*binding));
	kfree_type(EldenFpBinding, binding);
	if (entry != NULL) {
		hakios_fp_entry_release(entry);
	}
	(void)__atomic_fetch_sub(&g_efp_bindings_active, 1ULL, __ATOMIC_ACQ_REL);
	(void)__atomic_fetch_add(&g_efp_bindings_ended, 1ULL, __ATOMIC_RELAXED);
}

static int
elden_fp_text_crypter_create(struct pager_crypt_info *ci,
    const char *id, void *crypt_data)
{
	if (!g_efp_ready || g_efp_effective_mode != 3u ||
	    ci == NULL || id == NULL || crypt_data == NULL) {
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}
	if (strcmp(id, "com.apple.unfree") != 0) {
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}

	const crypt_file_data_t *cd = (const crypt_file_data_t *)crypt_data;
	if (cd->filename == NULL || cd->filename[0] != '/') {
		(void)__atomic_fetch_add(&g_efp_reg.stats.miss_attach, 1ULL, __ATOMIC_RELAXED);
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}

	vnode_t vp = NULLVP;
	vfs_context_t vctx = vfs_context_kernel();
	if (vnode_lookup(cd->filename, 0, &vp, vctx) != 0 || vp == NULLVP) {
		(void)__atomic_fetch_add(&g_efp_reg.stats.miss_attach, 1ULL, __ATOMIC_RELAXED);
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}

	struct vnode_attr va;
	VATTR_INIT(&va);
	VATTR_WANTED(&va, va_fsid);
	VATTR_WANTED(&va, va_fileid);
	VATTR_WANTED(&va, va_data_size);
	int ga_err = vnode_getattr(vp, &va, vctx);

	int32_t fsid0 = 0;
	uint64_t fileid = 0ULL;
	uint64_t file_size = 0ULL;
	bool attr_ok = false;
	if (ga_err == 0 &&
	    VATTR_IS_SUPPORTED(&va, va_fileid) &&
	    VATTR_IS_SUPPORTED(&va, va_data_size)) {
		if (VATTR_IS_SUPPORTED(&va, va_fsid)) {
			fsid0 = (int32_t)va.va_fsid;
		} else {
			mount_t mp = vnode_mount(vp);
			struct vfsstatfs *sfs = (mp != NULL) ? vfs_statfs(mp) : NULL;
			if (sfs != NULL) {
				fsid0 = sfs->f_fsid.val[0];
			}
		}
		fileid = va.va_fileid;
		file_size = va.va_data_size;
		attr_ok = true;
	}
	vnode_put(vp);

	if (!attr_ok || fileid == 0ULL) {
		(void)__atomic_fetch_add(&g_efp_reg.stats.miss_attach, 1ULL, __ATOMIC_RELAXED);
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}

	/* EFP-G2: enforce bounded active binding cap (fail-closed) */
	uint64_t cur_active = __atomic_load_n(&g_efp_bindings_active, __ATOMIC_ACQUIRE);
	for (;;) {
		if (cur_active >= ELDEN_FP_MAX_BINDINGS) {
			(void)__atomic_fetch_add(&g_efp_binding_cap_rejects, 1ULL, __ATOMIC_RELAXED);
			return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
		}
		if (__atomic_compare_exchange_n(&g_efp_bindings_active, &cur_active,
		    cur_active + 1ULL, true, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
			break;
		}
	}

	HakiosFpEntry *entry = hakios_fp_registry_attach_checked(
	    &g_efp_reg, fsid0, 0, fileid, file_size,
	    (uint32_t)cd->cputype, (uint32_t)cd->cpusubtype);
	if (entry == NULL) {
		(void)__atomic_fetch_sub(&g_efp_bindings_active, 1ULL, __ATOMIC_ACQ_REL);
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}

	EldenFpBinding *binding = kalloc_type(EldenFpBinding, Z_WAITOK | Z_ZERO);
	if (binding == NULL) {
		hakios_fp_entry_release(entry);
		(void)__atomic_fetch_sub(&g_efp_bindings_active, 1ULL, __ATOMIC_ACQ_REL);
		return ELDEN_FP_IORETURN_NOT_PRIVILEGED;
	}

	binding->magic = ELDEN_FP_BINDING_MAGIC;
	binding->handle = entry->handle;
	binding->generation = entry->generation;
	binding->entry = entry;
	(void)__atomic_fetch_add(&g_efp_bindings_created, 1ULL, __ATOMIC_RELAXED);

	ci->page_decrypt = elden_fp_page_decrypt;
	ci->crypt_end = elden_fp_crypt_end;
	ci->crypt_ops = binding;
	ci->crypt_refcnt = 0;
	return 0;
}

/* ============================================================================
 * EFP-G1: /dev/elden_fp Root-Only Control-Plane Character Device
 * ============================================================================ */

static bool
elden_fp_caller_is_root(void)
{
	return kauth_cred_getuid(kauth_cred_get()) == 0;
}

static int
elden_fp_dev_open(__unused dev_t dev, __unused int flags,
    __unused int devtype, __unused struct proc *p)
{
	if (!g_efp_ready) {
		return ENXIO;
	}
	if (!elden_fp_caller_is_root()) {
		return EPERM;
	}
	return 0;
}

static int
elden_fp_dev_close(__unused dev_t dev, __unused int flags,
    __unused int devtype, __unused struct proc *p)
{
	return 0;
}

static int
elden_fp_dev_ioctl(__unused dev_t dev, u_long cmd, caddr_t data,
    int fflag, __unused struct proc *p)
{
	if (!g_efp_ready) {
		return ENXIO;
	}
	if (!elden_fp_caller_is_root()) {
		return EPERM;
	}

	switch (cmd) {
	case ELDEN_FP_IOC_REGISTER: {
		struct elden_fp_reg_req *req = (struct elden_fp_reg_req *)data;
		if ((fflag & FWRITE) == 0) {
			hakios_fp_secure_zero(req->work16, sizeof(req->work16));
			return EPERM;
		}
		int32_t vrc = elden_fp_validate_uapi_reg(req);
		if (vrc != HAKIOS_FP_OK) {
			hakios_fp_secure_zero(req->work16, sizeof(req->work16));
			return elden_fp_err_to_errno(vrc);
		}

		size_t rec_bytes = (size_t)req->records_bytes;
		void *kbuf = kalloc_data((vm_size_t)rec_bytes, Z_WAITOK);
		if (kbuf == NULL) {
			hakios_fp_secure_zero(req->work16, sizeof(req->work16));
			return ENOMEM;
		}

		int cerr = copyin((user_addr_t)req->records_user_addr, kbuf, rec_bytes);
		if (cerr != 0) {
			hakios_fp_secure_zero(kbuf, rec_bytes);
			kfree_data(kbuf, (vm_size_t)rec_bytes);
			hakios_fp_secure_zero(req->work16, sizeof(req->work16));
			return cerr;
		}

		HakiosFpRegParams rp;
		memset(&rp, 0, sizeof(rp));
		rp.key.fsid_val0 = (int32_t)req->dev;
		rp.key.fsid_val1 = 0;
		rp.key.fileid = req->ino;
		rp.key.slice_offset = req->slice_offset;
		rp.file_size = req->file_size;
		rp.cpu_type = req->cpu_type;
		rp.cpu_subtype = req->cpu_subtype;
		rp.cryptoff = req->cryptoff;
		rp.cryptsize = req->cryptsize;
		rp.flags = req->flags;
		rp.page_count = req->page_count;
		memcpy(rp.work16, req->work16, sizeof(rp.work16));
		rp.records = (const HakiosFpPageRecord *)kbuf;

		int32_t rc = hakios_fp_registry_register_impl(&g_efp_reg, &rp, true, NULL, NULL);

		hakios_fp_secure_zero(rp.work16, sizeof(rp.work16));
		hakios_fp_secure_zero(kbuf, rec_bytes);
		kfree_data(kbuf, (vm_size_t)rec_bytes);
		hakios_fp_secure_zero(req->work16, sizeof(req->work16));
		return elden_fp_err_to_errno(rc);
	}

	case ELDEN_FP_IOC_UNREGISTER: {
		if ((fflag & FWRITE) == 0) {
			return EPERM;
		}
		const struct elden_fp_unreg_req *req = (const struct elden_fp_unreg_req *)data;
		int32_t vrc = elden_fp_validate_uapi_unreg(req);
		if (vrc != HAKIOS_FP_OK) {
			return elden_fp_err_to_errno(vrc);
		}
		struct hakios_fp_unreg_req hreq;
		memset(&hreq, 0, sizeof(hreq));
		hreq.magic = HAKIOS_FP_ABI_MAGIC;
		hreq.version = HAKIOS_FP_ABI_VERSION;
		hreq.dev = req->dev;
		hreq.cpu_type = req->cpu_type;
		hreq.ino = req->ino;
		hreq.cpu_subtype = req->cpu_subtype;
		int32_t rc = hakios_fp_registry_unregister_req(&g_efp_reg, &hreq, NULL);
		return elden_fp_err_to_errno(rc);
	}

	case ELDEN_FP_IOC_FLUSH_ALL:
		if ((fflag & FWRITE) == 0) {
			return EPERM;
		}
		(void)hakios_fp_registry_flush_all(&g_efp_reg);
		return 0;

	case ELDEN_FP_IOC_GET_STATS: {
		struct elden_fp_stats *out = (struct elden_fp_stats *)data;
		HakiosFpStats s;
		hakios_fp_registry_get_stats(&g_efp_reg, &s);
		out->magic = ELDEN_FP_ABI_MAGIC;
		out->version = ELDEN_FP_ABI_VERSION;
		out->reg_count = (uint32_t)s.reg_count;
		out->max_entries = g_efp_reg.max_entries;
		out->total_pages = s.live_pages;
		out->total_rec_bytes = s.live_record_bytes;
		out->hit_attach = s.hit_attach;
		out->miss_attach = s.miss_attach;
		out->pages_decrypted = s.pages_decrypted;
		out->decrypt_errors = s.decrypt_errors;
		out->idempotent_hits = s.idempotent_hits;
		out->unreg_count = s.reg_removed;
		return 0;
	}

	default:
		return ENOTTY;
	}
}

static const struct cdevsw elden_fp_cdevsw = {
	.d_open = elden_fp_dev_open,
	.d_close = elden_fp_dev_close,
	.d_read = eno_rdwrt,
	.d_write = eno_rdwrt,
	.d_ioctl = elden_fp_dev_ioctl,
	.d_stop = eno_stop,
	.d_reset = eno_reset,
	.d_select = eno_select,
	.d_mmap = eno_mmap,
	.d_strategy = eno_strat,
	.d_type = 0,
};

/* ============================================================================
 * EFP-G3: Read-Only Sysctl Telemetry (hw.elden_fp_stats — Non-Secret Only)
 * ============================================================================ */

static int
sysctl_elden_fp_stats(__unused struct sysctl_oid *oidp, __unused void *arg1,
    __unused int arg2, struct sysctl_req *req)
{
	char buf[320];
	HakiosFpStats s;
	memset(&s, 0, sizeof(s));
	if (g_efp_ready) {
		hakios_fp_registry_get_stats(&g_efp_reg, &s);
	}
	(void)snprintf(buf, sizeof(buf),
	    "mode=%u state=%u hook=%u reg=%llu retired=%llu live_pages=%llu live_mem=%llu "
	    "hit=%llu miss=%llu bindings=%llu created=%llu ended=%llu cap_rej=%llu "
	    "pages=%llu err=%llu idem=%llu unreg=%llu",
	    g_efp_effective_mode,
	    g_efp_ready ? 1u : 0u,
	    g_efp_hook_installed ? 1u : 0u,
	    (unsigned long long)s.reg_count,
	    (unsigned long long)s.retired_entries,
	    (unsigned long long)s.live_pages,
	    (unsigned long long)s.live_record_bytes,
	    (unsigned long long)s.hit_attach,
	    (unsigned long long)s.miss_attach,
	    (unsigned long long)__atomic_load_n(&g_efp_bindings_active, __ATOMIC_RELAXED),
	    (unsigned long long)__atomic_load_n(&g_efp_bindings_created, __ATOMIC_RELAXED),
	    (unsigned long long)__atomic_load_n(&g_efp_bindings_ended, __ATOMIC_RELAXED),
	    (unsigned long long)__atomic_load_n(&g_efp_binding_cap_rejects, __ATOMIC_RELAXED),
	    (unsigned long long)s.pages_decrypted,
	    (unsigned long long)s.decrypt_errors,
	    (unsigned long long)s.idempotent_hits,
	    (unsigned long long)s.reg_removed);
	return sysctl_io_string(req, buf, sizeof(buf), 0, NULL);
}

SYSCTL_PROC(_hw, OID_AUTO, elden_fp_stats, CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_LOCKED,
    NULL, 0, sysctl_elden_fp_stats, "A",
    "Y700 Elden in-kernel FairPlay pager non-secret telemetry");

/* ============================================================================
 * EFP-G1: Boot Initialization (called from bsd_init.c after devfs_kernel_mount)
 * Order: registry -> cdevsw_add -> devfs_make_node -> ready -> hook (rollback on err)
 * ============================================================================ */

void
elden_fairplay_init(void)
{
	if (g_efp_ready) {
		return;
	}

	/* Only 0, 1, 3 are valid; invalid values fail closed to 0. */
	uint32_t mode = efp_mode_arg;
	if (mode != 1u && mode != 3u) {
		g_efp_effective_mode = 0u;
		return;
	}
	g_efp_effective_mode = mode;

	HakiosFpMemOps mem_ops;
	memset(&mem_ops, 0, sizeof(mem_ops));
	mem_ops.alloc_entry_fn = elden_fp_alloc_entry_cb;
	mem_ops.free_entry_fn = elden_fp_free_entry_cb;
	mem_ops.alloc_raw_fn = elden_fp_alloc_raw_cb;
	mem_ops.free_raw_fn = elden_fp_free_raw_cb;

	HakiosFpLockOps lock_ops = {
		.lock_fn = elden_fp_lock_cb,
		.unlock_fn = elden_fp_unlock_cb,
		.ctx = NULL,
	};

	if (hakios_fp_registry_init(&g_efp_reg, &mem_ops, &lock_ops) != HAKIOS_FP_OK) {
		g_efp_effective_mode = 0u;
		return;
	}
	g_efp_reg.max_total_record_bytes = ELDEN_FP_BUDGET_BYTES;

	g_efp_cdev_major = cdevsw_add(-1, &elden_fp_cdevsw);
	if (g_efp_cdev_major < 0) {
		hakios_fp_registry_destroy(&g_efp_reg);
		g_efp_effective_mode = 0u;
		return;
	}

	g_efp_devfs_node = devfs_make_node(makedev(g_efp_cdev_major, 0),
	    DEVFS_CHAR, UID_ROOT, GID_WHEEL, 0600, "elden_fp");
	if (g_efp_devfs_node == NULL) {
		(void)cdevsw_remove(g_efp_cdev_major, &elden_fp_cdevsw);
		g_efp_cdev_major = -1;
		hakios_fp_registry_destroy(&g_efp_reg);
		g_efp_effective_mode = 0u;
		return;
	}

	g_efp_ready = true;

	if (mode == 3u) {
		text_crypter_create_hook_set(elden_fp_text_crypter_create);
		g_efp_hook_installed = true;
	}
}

#endif /* ELDEN_FAIRPLAY_ENABLED */
