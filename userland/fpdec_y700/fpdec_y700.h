/* SPDX-License-Identifier: MPL-2.0 */
/*
 * fpdec_y700.h -- Y700 Elden KERNEL-only FairPlay pager registration client.
 *
 * Trimmed from NX789J redwood_fpdec.h (MPL-2.0):
 *   - Retains: pure-C crypto (AES-128, MD5, SHA-1, SHA-256), credential parsing
 *     (raw16, hex32, FPSENR1, FPSENR2), SINF/work16 derivation, SUPF v3/v5,
 *     Mach-O Thin/FAT32/FAT64, signature SHA-1 binding, /dev/elden_fp ioctl.
 *   - Removes: AUTO/OFFLINE disk decryption, ldid, resign, import, daemon.
 *   - Fail-closed: if /dev/elden_fp cannot be opened, returns error immediately
 *     with zero disk writes. work16 is wiped on every exit path and never logged.
 */
#ifndef FPDEC_Y700_H
#define FPDEC_Y700_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "../../drivers/EldenFairPlay/include/EldenFairPlayUapi.h"

#ifdef __cplusplus
extern "C" {
#endif

#define FPDEC_Y700_PAGE_SIZE        4096u
#define FPDEC_Y700_MAX_SLICES       16u
#define FPDEC_Y700_MAX_SUPF_ARCHS   32u
#define FPDEC_Y700_MODEL_V1_BYTES   4176u
#define FPDEC_Y700_MODEL_V2_BYTES   4184u
#define FPDEC_Y700_MAX_CRED_BYTES   8192u
#define FPDEC_Y700_MAX_CREDS        32u
#define FPDEC_Y700_MAX_SIG_BYTES    (32u * 1024u * 1024u)
#define FPDEC_Y700_MAX_NCMDS        1000u
#define FPDEC_Y700_MAX_SIZEOFCMDS   (1024u * 1024u)

typedef enum {
	FPDEC_OK = 0,
	FPDEC_ERR_INVAL = -1,
	FPDEC_ERR_IO = -2,
	FPDEC_ERR_FORMAT = -3,
	FPDEC_ERR_BOUNDS = -4,
	FPDEC_ERR_CRYPTO = -5,
	FPDEC_ERR_KEY_MISMATCH = -6,
	FPDEC_ERR_NOT_ARM64 = -7,
	FPDEC_ERR_NO_ENCRYPTED = -8,
	FPDEC_ERR_SUPF_MISMATCH = -9,
	FPDEC_ERR_SIG_BINDING = -10,
	FPDEC_ERR_DEV_MISSING = -11,
	FPDEC_ERR_IOCTL = -12,
	FPDEC_ERR_OOM = -13,
	FPDEC_ERR_NOT_FOUND = -14,
} fpdec_err_t;

typedef enum {
	FPDEC_CRED_NONE = 0,
	FPDEC_CRED_RAW16 = 1,
	FPDEC_CRED_HEX32 = 2,
	FPDEC_CRED_FPSENR1 = 3,
	FPDEC_CRED_FPSENR2 = 4,
} fpdec_cred_kind_t;

typedef struct {
	fpdec_cred_kind_t kind;
	bool has_selector;
	uint32_t user_id;
	uint32_t key_id;
	uint8_t aes_key[16];          /* model.key == raw16 ^ 0x30 */
	uint8_t whitening[16];
	bool has_custom_decode;
	uint8_t input_decode[16u * 256u];
} fpdec_cred_t;

typedef struct {
	size_t count;
	fpdec_cred_t creds[FPDEC_Y700_MAX_CREDS];
} fpdec_cred_pool_t;

typedef struct {
	uint32_t user_id;
	uint32_t key_id;
	char frma[5];
	char schm[5];
	uint8_t iviv[16];
	uint8_t name[256];
	size_t name_len;
	size_t name_trim_len;
	uint8_t righ[256];
	size_t righ_len;
	uint8_t priv[624];
	size_t priv_len;
} fpdec_sinf_t;

typedef struct {
	uint32_t cpu_type;
	uint32_t cpu_subtype;
	uint32_t page_count;
	size_t records_offset;
	bool has_sig_sha1;
	uint8_t sig_sha1[20];
} fpdec_supf_arch_t;

typedef struct {
	uint8_t variant; /* 3 or 5 */
	size_t arch_count;
	fpdec_supf_arch_t archs[FPDEC_Y700_MAX_SUPF_ARCHS];
} fpdec_supf_t;

typedef struct {
	uint64_t slice_offset;
	uint64_t slice_size;
	uint32_t cpu_type;
	uint32_t cpu_subtype;
	uint32_t cryptoff;
	uint32_t cryptsize;
	uint32_t cryptid;
	uint32_t sig_offset;
	uint32_t sig_size;
} fpdec_slice_t;

typedef struct {
	bool is_fat;
	size_t slice_count;
	size_t encrypted_count;
	fpdec_slice_t slices[FPDEC_Y700_MAX_SLICES];
} fpdec_macho_t;

/* Injectable transport for host mock testing vs real /dev/elden_fp */
typedef struct {
	int (*open_fn)(const char *path, int flags, void *ctx);
	int (*ioctl_fn)(int fd, unsigned long req, void *arg, void *ctx);
	int (*close_fn)(int fd, void *ctx);
	void *ctx;
} fpdec_dev_ops_t;

typedef struct {
	uint32_t dev;
	uint64_t ino;
	uint64_t file_size;
	const uint8_t *macho_buf;
	size_t macho_len;
	const uint8_t *sinf_buf;
	size_t sinf_len;
	const uint8_t *supf_buf;
	size_t supf_len;
	const uint8_t *supf_v3_buf;
	size_t supf_v3_len;
} fpdec_reg_item_t;

void fpdec_secure_zero(void *ptr, size_t len);
const char *fpdec_err_str(fpdec_err_t err);
const char *fpdec_cred_kind_str(fpdec_cred_kind_t kind);

/* Portable crypto primitives */
int fpdec_aes128_ecb_encrypt(const uint8_t key[16], const uint8_t in[16], uint8_t out[16]);
int fpdec_aes128_cbc_decrypt(const uint8_t key[16], const uint8_t iv[16],
    const uint8_t *in, uint8_t *out, size_t len);
void fpdec_md5(const uint8_t *in, size_t len, uint8_t out[16]);
void fpdec_sha1(const uint8_t *in, size_t len, uint8_t out[20]);
void fpdec_sha256(const uint8_t *in, size_t len, uint8_t out[32]);

/* Parsers & validators */
fpdec_err_t fpdec_parse_cred(const uint8_t *buf, size_t len, fpdec_cred_t *out);
fpdec_err_t fpdec_parse_cred_filename_selector(const char *basename, uint32_t *user_id_out,
    uint32_t *key_id_out, bool *has_selector_out);
fpdec_err_t fpdec_select_cred_and_derive(const fpdec_cred_pool_t *pool, const fpdec_sinf_t *sinf,
    uint8_t work16_out[16]);
fpdec_err_t fpdec_parse_sinf(const uint8_t *buf, size_t len, fpdec_sinf_t *out);
fpdec_err_t fpdec_derive_work16(const fpdec_cred_t *cred, const fpdec_sinf_t *sinf,
    uint8_t work16_out[16]);
fpdec_err_t fpdec_parse_supf(const uint8_t *buf, size_t len, fpdec_supf_t *out);
const fpdec_supf_arch_t *fpdec_supf_find_arch(const fpdec_supf_t *supf,
    uint32_t cpu_type, uint32_t cpu_subtype);
fpdec_err_t fpdec_supf_validate_pair(const fpdec_supf_t *v3, fpdec_supf_t *v5);
fpdec_err_t fpdec_parse_macho_buf(const uint8_t *buf, size_t len, fpdec_macho_t *out);
fpdec_err_t fpdec_verify_sig_binding(const uint8_t *macho_buf, size_t macho_len,
    const fpdec_slice_t *slice, const fpdec_supf_arch_t *arch);

/* KERNEL-only /dev/elden_fp client */
fpdec_err_t fpdec_kernel_register_batch(const char *dev_path, const fpdec_dev_ops_t *ops,
    const fpdec_reg_item_t *items, size_t item_count, const fpdec_cred_t *cred,
    bool replace, bool dry_run, size_t *registered_out);
fpdec_err_t fpdec_kernel_register_batch_pool(const char *dev_path, const fpdec_dev_ops_t *ops,
    const fpdec_reg_item_t *items, size_t item_count, const fpdec_cred_pool_t *pool,
    bool replace, bool dry_run, size_t *registered_out);
fpdec_err_t fpdec_kernel_unregister(const char *dev_path, const fpdec_dev_ops_t *ops,
    uint32_t dev, uint64_t ino, uint32_t cpu_type, uint32_t cpu_subtype);
fpdec_err_t fpdec_kernel_flush_all(const char *dev_path, const fpdec_dev_ops_t *ops);
fpdec_err_t fpdec_kernel_get_stats(const char *dev_path, const fpdec_dev_ops_t *ops,
    struct elden_fp_stats *out);

#ifdef __cplusplus
}
#endif

#endif /* FPDEC_Y700_H */
