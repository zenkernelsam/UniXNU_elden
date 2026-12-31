/* SPDX-License-Identifier: MPL-2.0 */
/*
 * fpdec_y700_kernel.c -- KERNEL-only /dev/elden_fp ioctl client.
 *
 * Invariants:
 *   - Fail-closed if /dev/elden_fp cannot be opened (zero disk writes).
 *   - Preflights ALL items before emitting the first ELDEN_FP_IOC_REGISTER.
 *   - On mid-batch failure, issues reverse ELDEN_FP_IOC_UNREGISTER for every
 *     slice registered earlier in the same batch.
 *   - Wipes work16 on every exit path and never logs key/record material.
 */
#include "fpdec_y700.h"

#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static int
posix_open_cb(const char *path, int flags, void *ctx)
{
	(void)ctx;
	return open(path, flags);
}

static int
posix_ioctl_cb(int fd, unsigned long req, void *arg, void *ctx)
{
	(void)ctx;
	return ioctl(fd, req, arg);
}

static int
posix_close_cb(int fd, void *ctx)
{
	(void)ctx;
	return close(fd);
}

static void
resolve_ops(const fpdec_dev_ops_t *in, fpdec_dev_ops_t *out)
{
	if (in != NULL && in->open_fn != NULL && in->ioctl_fn != NULL && in->close_fn != NULL) {
		*out = *in;
	} else {
		out->open_fn = posix_open_cb;
		out->ioctl_fn = posix_ioctl_cb;
		out->close_fn = posix_close_cb;
		out->ctx = NULL;
	}
}

typedef struct {
	struct elden_fp_reg_req req;
} prepared_reg_t;

fpdec_err_t
fpdec_kernel_register_batch_pool(const char *dev_path, const fpdec_dev_ops_t *ops_in,
    const fpdec_reg_item_t *items, size_t item_count, const fpdec_cred_pool_t *pool,
    bool replace, bool dry_run, size_t *registered_out)
{
	if (registered_out != NULL) {
		*registered_out = 0u;
	}
	if (items == NULL || item_count == 0u || pool == NULL || pool->count == 0u) {
		return FPDEC_ERR_INVAL;
	}
	const char *path = (dev_path != NULL && dev_path[0] != '\0') ? dev_path : ELDEN_FP_DEV_PATH;
	fpdec_dev_ops_t ops;
	resolve_ops(ops_in, &ops);

	/* Phase 1: Full preflight before any kernel ioctl */
	if (item_count > SIZE_MAX / FPDEC_Y700_MAX_SLICES) {
		return FPDEC_ERR_OOM;
	}
	size_t prep_cap = item_count * FPDEC_Y700_MAX_SLICES;
	prepared_reg_t *prep = (prepared_reg_t *)calloc(prep_cap, sizeof(prepared_reg_t));
	if (prep == NULL) {
		return FPDEC_ERR_OOM;
	}
	size_t prep_count = 0u;
	fpdec_err_t rc = FPDEC_OK;
	for (size_t i = 0; i < item_count; i++) {
		const fpdec_reg_item_t *it = &items[i];
		fpdec_macho_t macho;
		fpdec_sinf_t sinf;
		fpdec_supf_t supf;

		rc = fpdec_parse_macho_buf(it->macho_buf, it->macho_len, &macho);
		if (rc != FPDEC_OK) goto cleanup_prep;
		if (macho.encrypted_count == 0u) {
			rc = FPDEC_ERR_NO_ENCRYPTED;
			goto cleanup_prep;
		}
		rc = fpdec_parse_sinf(it->sinf_buf, it->sinf_len, &sinf);
		if (rc != FPDEC_OK) goto cleanup_prep;
		rc = fpdec_parse_supf(it->supf_buf, it->supf_len, &supf);
		if (rc != FPDEC_OK) goto cleanup_prep;
		if (it->supf_v3_buf != NULL && it->supf_v3_len > 0u) {
			fpdec_supf_t supf_v3;
			rc = fpdec_parse_supf(it->supf_v3_buf, it->supf_v3_len, &supf_v3);
			if (rc != FPDEC_OK) goto cleanup_prep;
			rc = fpdec_supf_validate_pair(&supf_v3, &supf);
			if (rc != FPDEC_OK) goto cleanup_prep;
		}

		uint8_t work16[16];
		rc = fpdec_select_cred_and_derive(pool, &sinf, work16);
		if (rc != FPDEC_OK) {
			fpdec_secure_zero(work16, sizeof(work16));
			goto cleanup_prep;
		}

		size_t item_slices = 0u;
		for (size_t s = 0; s < macho.slice_count; s++) {
			const fpdec_slice_t *sl = &macho.slices[s];
			if (sl->cpu_type != ELDEN_FP_CPU_TYPE_ARM64 || sl->cryptid == 0u) {
				continue;
			}
			if ((sl->cryptoff & (FPDEC_Y700_PAGE_SIZE - 1u)) != 0u ||
			    sl->cryptsize == 0u ||
			    (sl->cryptsize & (FPDEC_Y700_PAGE_SIZE - 1u)) != 0u) {
				fpdec_secure_zero(work16, sizeof(work16));
				rc = FPDEC_ERR_BOUNDS;
				goto cleanup_prep;
			}
			const fpdec_supf_arch_t *arch = fpdec_supf_find_arch(&supf, sl->cpu_type, sl->cpu_subtype);
			if (arch == NULL || arch->page_count != (sl->cryptsize / FPDEC_Y700_PAGE_SIZE)) {
				fpdec_secure_zero(work16, sizeof(work16));
				rc = FPDEC_ERR_SUPF_MISMATCH;
				goto cleanup_prep;
			}
			rc = fpdec_verify_sig_binding(it->macho_buf, it->macho_len, sl, arch);
			if (rc != FPDEC_OK) {
				fpdec_secure_zero(work16, sizeof(work16));
				goto cleanup_prep;
			}
			struct elden_fp_reg_req *r = &prep[prep_count++].req;
			r->magic = ELDEN_FP_ABI_MAGIC;
			r->version = ELDEN_FP_ABI_VERSION;
			r->flags = replace ? ELDEN_FP_FLAG_REPLACE : ELDEN_FP_FLAG_NONE;
			r->dev = it->dev;
			r->ino = it->ino;
			r->file_size = it->file_size;
			r->slice_offset = sl->slice_offset;
			r->cpu_type = sl->cpu_type;
			r->cpu_subtype = sl->cpu_subtype;
			r->cryptoff = sl->cryptoff;
			r->cryptsize = sl->cryptsize;
			r->page_count = arch->page_count;
			r->reserved0 = 0u;
			memcpy(r->work16, work16, sizeof(r->work16));
			r->records_user_addr = (uint64_t)(uintptr_t)(it->supf_buf + arch->records_offset);
			r->records_bytes = (uint64_t)arch->page_count * (uint64_t)ELDEN_FP_RECORD_BYTES;
			item_slices++;
		}
		fpdec_secure_zero(work16, sizeof(work16));
		if (item_slices == 0u) {
			rc = FPDEC_ERR_NOT_ARM64;
			goto cleanup_prep;
		}
	}

	if (dry_run) {
		if (registered_out != NULL) *registered_out = prep_count;
		rc = FPDEC_OK;
		goto cleanup_prep;
	}

	/* Phase 2: Open /dev/elden_fp (fail-closed if absent) */
	int fd = ops.open_fn(path, O_RDWR, ops.ctx);
	if (fd < 0) {
		rc = FPDEC_ERR_DEV_MISSING;
		goto cleanup_prep;
	}

	size_t succeeded = 0u;
	for (size_t i = 0; i < prep_count; i++) {
		int io_rc = ops.ioctl_fn(fd, ELDEN_FP_IOC_REGISTER, &prep[i].req, ops.ctx);
		fpdec_secure_zero(prep[i].req.work16, sizeof(prep[i].req.work16));
		if (io_rc != 0) {
			/* Rollback previously registered items in reverse order */
			for (size_t j = succeeded; j > 0u; j--) {
				struct elden_fp_unreg_req u;
				memset(&u, 0, sizeof(u));
				u.magic = ELDEN_FP_ABI_MAGIC;
				u.version = ELDEN_FP_ABI_VERSION;
				u.dev = prep[j - 1u].req.dev;
				u.cpu_type = prep[j - 1u].req.cpu_type;
				u.ino = prep[j - 1u].req.ino;
				u.cpu_subtype = prep[j - 1u].req.cpu_subtype;
				(void)ops.ioctl_fn(fd, ELDEN_FP_IOC_UNREGISTER, &u, ops.ctx);
			}
			ops.close_fn(fd, ops.ctx);
			rc = FPDEC_ERR_IOCTL;
			goto cleanup_prep;
		}
		succeeded++;
	}

	ops.close_fn(fd, ops.ctx);
	if (registered_out != NULL) {
		*registered_out = succeeded;
	}
	rc = FPDEC_OK;

cleanup_prep:
	for (size_t i = 0; i < prep_count; i++) {
		fpdec_secure_zero(prep[i].req.work16, sizeof(prep[i].req.work16));
	}
	free(prep);
	return rc;
}

fpdec_err_t
fpdec_kernel_register_batch(const char *dev_path, const fpdec_dev_ops_t *ops_in,
    const fpdec_reg_item_t *items, size_t item_count, const fpdec_cred_t *cred,
    bool replace, bool dry_run, size_t *registered_out)
{
	if (cred == NULL) return FPDEC_ERR_INVAL;
	fpdec_cred_pool_t pool;
	memset(&pool, 0, sizeof(pool));
	pool.count = 1u;
	pool.creds[0] = *cred;
	fpdec_err_t rc = fpdec_kernel_register_batch_pool(dev_path, ops_in, items, item_count,
	    &pool, replace, dry_run, registered_out);
	fpdec_secure_zero(&pool, sizeof(pool));
	return rc;
}

fpdec_err_t
fpdec_kernel_unregister(const char *dev_path, const fpdec_dev_ops_t *ops_in,
    uint32_t dev, uint64_t ino, uint32_t cpu_type, uint32_t cpu_subtype)
{
	const char *path = (dev_path != NULL && dev_path[0] != '\0') ? dev_path : ELDEN_FP_DEV_PATH;
	fpdec_dev_ops_t ops;
	resolve_ops(ops_in, &ops);

	int fd = ops.open_fn(path, O_RDWR, ops.ctx);
	if (fd < 0) return FPDEC_ERR_DEV_MISSING;

	struct elden_fp_unreg_req u;
	memset(&u, 0, sizeof(u));
	u.magic = ELDEN_FP_ABI_MAGIC;
	u.version = ELDEN_FP_ABI_VERSION;
	u.dev = dev;
	u.cpu_type = cpu_type;
	u.ino = ino;
	u.cpu_subtype = cpu_subtype;
	errno = 0;
	int io_rc = ops.ioctl_fn(fd, ELDEN_FP_IOC_UNREGISTER, &u, ops.ctx);
	int io_errno = errno;
	ops.close_fn(fd, ops.ctx);
	if (io_rc == 0) return FPDEC_OK;
	return (io_rc < 0 && io_errno == ENOENT) ? FPDEC_ERR_NOT_FOUND : FPDEC_ERR_IOCTL;
}

fpdec_err_t
fpdec_kernel_flush_all(const char *dev_path, const fpdec_dev_ops_t *ops_in)
{
	const char *path = (dev_path != NULL && dev_path[0] != '\0') ? dev_path : ELDEN_FP_DEV_PATH;
	fpdec_dev_ops_t ops;
	resolve_ops(ops_in, &ops);

	int fd = ops.open_fn(path, O_RDWR, ops.ctx);
	if (fd < 0) return FPDEC_ERR_DEV_MISSING;
	int io_rc = ops.ioctl_fn(fd, ELDEN_FP_IOC_FLUSH_ALL, NULL, ops.ctx);
	ops.close_fn(fd, ops.ctx);
	return (io_rc == 0) ? FPDEC_OK : FPDEC_ERR_IOCTL;
}

fpdec_err_t
fpdec_kernel_get_stats(const char *dev_path, const fpdec_dev_ops_t *ops_in,
    struct elden_fp_stats *out)
{
	if (out == NULL) return FPDEC_ERR_INVAL;
	const char *path = (dev_path != NULL && dev_path[0] != '\0') ? dev_path : ELDEN_FP_DEV_PATH;
	fpdec_dev_ops_t ops;
	resolve_ops(ops_in, &ops);

	int fd = ops.open_fn(path, O_RDONLY, ops.ctx);
	if (fd < 0) return FPDEC_ERR_DEV_MISSING;
	memset(out, 0, sizeof(*out));
	int io_rc = ops.ioctl_fn(fd, ELDEN_FP_IOC_GET_STATS, out, ops.ctx);
	ops.close_fn(fd, ops.ctx);
	return (io_rc == 0) ? FPDEC_OK : FPDEC_ERR_IOCTL;
}
