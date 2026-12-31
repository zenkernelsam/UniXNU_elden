/* SPDX-License-Identifier: MPL-2.0 */
/*
 * Host test suite for fpdec_y700 (KERNEL-only):
 *   - AES-128 / MD5 / SHA-1 / SHA-256 KAT
 *   - 4 credential formats (raw16, hex32, FPSENR1, FPSENR2)
 *   - SINF parsing & work16 derivation + selector mismatch
 *   - SUPF v3 & v5 parsing
 *   - Mach-O Thin & FAT32 parsing
 *   - Signature SHA-1 binding pass & fail-closed
 *   - Missing /dev/elden_fp fail-closed, --dry-run, batch reverse-UNREGISTER rollback
 */
#include "fpdec_y700.h"

#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void wr_be32(uint8_t *p, uint32_t v) {
	p[0]=(uint8_t)(v>>24); p[1]=(uint8_t)(v>>16); p[2]=(uint8_t)(v>>8); p[3]=(uint8_t)v;
}
static void wr_le32(uint8_t *p, uint32_t v) {
	p[0]=(uint8_t)v; p[1]=(uint8_t)(v>>8); p[2]=(uint8_t)(v>>16); p[3]=(uint8_t)(v>>24);
}

static void
test_crypto_kat(void)
{
	/* FIPS-197 AES-128-ECB KAT */
	const uint8_t key[16] = {
		0x00,0x01,0x02,0x03,0x04,0x05,0x06,0x07,
		0x08,0x09,0x0a,0x0b,0x0c,0x0d,0x0e,0x0f
	};
	const uint8_t pt[16] = {
		0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77,
		0x88,0x99,0xaa,0xbb,0xcc,0xdd,0xee,0xff
	};
	const uint8_t exp_ct[16] = {
		0x69,0xc4,0xe0,0xd8,0x6a,0x7b,0x04,0x30,
		0xd8,0xcd,0xb7,0x80,0x70,0xb4,0xc5,0x5a
	};
	uint8_t ct[16];
	assert(fpdec_aes128_ecb_encrypt(key, pt, ct) == 0);
	assert(memcmp(ct, exp_ct, 16) == 0);

	/* MD5("abc") = 900150983cd24fb0d6963f7d28e17f72 */
	uint8_t md5[16];
	const uint8_t exp_md5[16] = {
		0x90,0x01,0x50,0x98,0x3c,0xd2,0x4f,0xb0,
		0xd6,0x96,0x3f,0x7d,0x28,0xe1,0x7f,0x72
	};
	fpdec_md5((const uint8_t *)"abc", 3, md5);
	assert(memcmp(md5, exp_md5, 16) == 0);

	/* SHA1("abc") = a9993e364706816aba3e25717850c26c9cd0d89d */
	uint8_t sha1[20];
	const uint8_t exp_sha1[20] = {
		0xa9,0x99,0x3e,0x36,0x47,0x06,0x81,0x6a,0xba,0x3e,
		0x25,0x71,0x78,0x50,0xc2,0x6c,0x9c,0xd0,0xd8,0x9d
	};
	fpdec_sha1((const uint8_t *)"abc", 3, sha1);
	assert(memcmp(sha1, exp_sha1, 20) == 0);

	/* SHA256("abc") = ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad */
	uint8_t sha256[32];
	const uint8_t exp_sha256[32] = {
		0xba,0x78,0x16,0xbf,0x8f,0x01,0xcf,0xea,0x41,0x41,0x40,0xde,0x5d,0xae,0x22,0x23,
		0xb0,0x03,0x61,0xa3,0x96,0x17,0x7a,0x9c,0xb4,0x10,0xff,0x61,0xf2,0x00,0x15,0xad
	};
	fpdec_sha256((const uint8_t *)"abc", 3, sha256);
	assert(memcmp(sha256, exp_sha256, 32) == 0);
	printf("[PASS] Crypto KAT (AES-128, MD5, SHA-1, SHA-256)\n");
}

static void
fill_identity_perm(uint8_t *dst)
{
	for (unsigned pos = 0u; pos < 16u; pos++) {
		for (unsigned b = 0u; b < 256u; b++) dst[pos * 256u + b] = (uint8_t)b;
	}
}

static void
test_four_cred_formats(void)
{
	fpdec_cred_t c;
	uint8_t raw16[16];
	for (int i = 0; i < 16; i++) raw16[i] = (uint8_t)(0x30 ^ (0x10 + i));
	assert(fpdec_parse_cred(raw16, 16, &c) == FPDEC_OK);
	assert(c.kind == FPDEC_CRED_RAW16 && c.aes_key[0] == 0x10 && c.aes_key[15] == 0x1F);

	const char *hex32 = " 202122232425262728292a2b2c2d2e2f \n";
	assert(fpdec_parse_cred((const uint8_t *)hex32, strlen(hex32), &c) == FPDEC_OK);
	assert(c.kind == FPDEC_CRED_HEX32 && c.aes_key[0] == (0x20 ^ 0x30));

	/* Oversized hex32 (>128 B) must be rejected */
	uint8_t big_hex[140];
	memset(big_hex, ' ', sizeof(big_hex));
	memcpy(big_hex + 100, "202122232425262728292a2b2c2d2e2f", 32);
	assert(fpdec_parse_cred(big_hex, sizeof(big_hex), &c) == FPDEC_ERR_FORMAT);

	uint8_t m1[FPDEC_Y700_MODEL_V1_BYTES];
	memset(m1, 0, sizeof(m1));
	memcpy(m1, "FPSENR1\0", 8);
	wr_le32(m1 + 8, 1u);
	wr_le32(m1 + 12, FPDEC_Y700_MODEL_V1_BYTES);
	m1[48] = 0xAA;
	/* Zeroed permutation table must be rejected */
	assert(fpdec_parse_cred(m1, sizeof(m1), &c) == FPDEC_ERR_FORMAT);
	fill_identity_perm(m1 + 80);
	assert(fpdec_parse_cred(m1, sizeof(m1), &c) == FPDEC_OK);
	assert(c.kind == FPDEC_CRED_FPSENR1 && c.aes_key[0] == 0xAA);

	uint8_t m2[FPDEC_Y700_MODEL_V2_BYTES];
	memset(m2, 0, sizeof(m2));
	memcpy(m2, "FPSENR2\0", 8);
	/* Big-endian ver/len must be rejected */
	wr_be32(m2 + 8, 2u);
	wr_be32(m2 + 12, FPDEC_Y700_MODEL_V2_BYTES);
	fill_identity_perm(m2 + 88);
	assert(fpdec_parse_cred(m2, sizeof(m2), &c) == FPDEC_ERR_FORMAT);
	/* Proper little-endian FPSENR2 */
	wr_le32(m2 + 8, 2u);
	wr_le32(m2 + 12, FPDEC_Y700_MODEL_V2_BYTES);
	wr_le32(m2 + 48, 0x12345678u);
	wr_le32(m2 + 52, 8u);
	m2[56] = 0xBB;
	assert(fpdec_parse_cred(m2, sizeof(m2), &c) == FPDEC_OK);
	assert(c.kind == FPDEC_CRED_FPSENR2 && c.has_selector && c.user_id == 0x12345678u && c.key_id == 8u && c.aes_key[0] == 0xBB);

	/* Filename selector parser */
	uint32_t fuid = 0, fkid = 0;
	bool fhas = false;
	assert(fpdec_parse_cred_filename_selector("650b6edc_00000001.cred", &fuid, &fkid, &fhas) == FPDEC_OK);
	assert(fhas && fuid == 0x650b6edcu && fkid == 1u);
	printf("[PASS] 4 credential formats (raw16, hex32, FPSENR1, FPSENR2)\n");
}

static void
mock_aes128_cbc_encrypt(const uint8_t key[16], const uint8_t iv[16],
    const uint8_t *in, uint8_t *out, size_t len)
{
	uint8_t prev[16];
	memcpy(prev, iv, 16);
	for (size_t off = 0; off < len; off += 16u) {
		uint8_t x[16];
		for (size_t i = 0; i < 16u; i++) x[i] = (uint8_t)(in[off + i] ^ prev[i]);
		fpdec_aes128_ecb_encrypt(key, x, out + off);
		memcpy(prev, out + off, 16u);
	}
}

static size_t
build_mock_sinf_with_cred(uint8_t *buf, uint32_t user_id, uint32_t key_id,
    const uint8_t raw16[16], const uint8_t exp_work16[16])
{
	/* sinf -> schi -> (user, key , iviv, righ[88], name[256], priv[448]) */
	uint8_t iviv[16];
	memset(iviv, 0x55, sizeof(iviv));
	uint8_t righ[88];
	memset(righ, 0x33, sizeof(righ));
	uint8_t name[256];
	memset(name, 0, sizeof(name));
	memcpy(name, "TestApp", 7);

	/* Build clear priv: itun(16) + key(24) + iviv(24) + tmpr(24) + righ(96) + name(264) = 448 */
	uint8_t clear[448];
	memset(clear, 0, sizeof(clear));
	memcpy(clear, "itun", 4);
	size_t cpos = 16;
	wr_be32(clear + cpos, 24); memcpy(clear + cpos + 4, "key ", 4); memcpy(clear + cpos + 8, exp_work16, 16); cpos += 24;
	wr_be32(clear + cpos, 24); memcpy(clear + cpos + 4, "iviv", 4); memcpy(clear + cpos + 8, iviv, 16); cpos += 24;
	wr_be32(clear + cpos, 24); memcpy(clear + cpos + 4, "tmpr", 4); memset(clear + cpos + 8, 0x11, 16); cpos += 24;
	wr_be32(clear + cpos, 96); memcpy(clear + cpos + 4, "righ", 4); memcpy(clear + cpos + 8, righ, 88); cpos += 96;
	wr_be32(clear + cpos, 264); memcpy(clear + cpos + 4, "name", 4); memcpy(clear + cpos + 8, name, 256); cpos += 264;
	assert(cpos == 448u);

	uint8_t iv_src[7 + 16];
	memcpy(iv_src, name, 7);
	memcpy(iv_src + 7, iviv, 16);
	uint8_t iv[16];
	fpdec_md5(iv_src, sizeof(iv_src), iv);
	uint8_t aes_key[16];
	for (int i = 0; i < 16; i++) aes_key[i] = (uint8_t)(raw16[i] ^ 0x30u);
	uint8_t priv[448];
	mock_aes128_cbc_encrypt(aes_key, iv, clear, priv, 448u);

	uint8_t *p = buf + 16; /* leave 8B sinf + 8B schi */
	wr_be32(p, 12); memcpy(p + 4, "user", 4); wr_be32(p + 8, user_id); p += 12;
	wr_be32(p, 12); memcpy(p + 4, "key ", 4); wr_be32(p + 8, key_id); p += 12;
	wr_be32(p, 24); memcpy(p + 4, "iviv", 4); memcpy(p + 8, iviv, 16); p += 24;
	wr_be32(p, 96); memcpy(p + 4, "righ", 4); memcpy(p + 8, righ, 88); p += 96;
	wr_be32(p, 264); memcpy(p + 4, "name", 4); memcpy(p + 8, name, 256); p += 264;
	wr_be32(p, 456); memcpy(p + 4, "priv", 4); memcpy(p + 8, priv, 448); p += 456;
	size_t schi_len = (size_t)(p - (buf + 8));
	wr_be32(buf + 8, (uint32_t)schi_len); memcpy(buf + 12, "schi", 4);
	size_t sinf_len = (size_t)(p - buf);
	wr_be32(buf, (uint32_t)sinf_len); memcpy(buf + 4, "sinf", 4);
	return sinf_len;
}

static size_t
build_mock_sinf(uint8_t *buf, uint32_t user_id, uint32_t key_id)
{
	uint8_t raw16[16], work16[16];
	memset(raw16, 0x41, sizeof(raw16));
	memset(work16, 0x99, sizeof(work16));
	return build_mock_sinf_with_cred(buf, user_id, key_id, raw16, work16);
}

static size_t
build_mock_thin_macho(uint8_t *buf, size_t total_len, uint32_t cryptoff, uint32_t cryptsize,
    uint32_t sig_off, uint32_t sig_sz)
{
	memset(buf, 0, total_len);
	wr_le32(buf + 0, 0xFEEDFACFu);
	wr_le32(buf + 4, ELDEN_FP_CPU_TYPE_ARM64);
	wr_le32(buf + 8, 0u);
	wr_le32(buf + 16, 2u);     /* ncmds */
	wr_le32(buf + 20, 40u);    /* sizeofcmds = 24 + 16 */
	/* LC_ENCRYPTION_INFO_64 */
	wr_le32(buf + 32, 0x2Cu);
	wr_le32(buf + 36, 24u);
	wr_le32(buf + 40, cryptoff);
	wr_le32(buf + 44, cryptsize);
	wr_le32(buf + 48, 1u);
	/* LC_CODE_SIGNATURE */
	wr_le32(buf + 56, 0x1Du);
	wr_le32(buf + 60, 16u);
	wr_le32(buf + 64, sig_off);
	wr_le32(buf + 68, sig_sz);
	memset(buf + sig_off, 0xCC, sig_sz);
	return total_len;
}

static size_t
build_mock_supf(uint8_t *buf, uint8_t variant, uint32_t pages, const uint8_t sig_sha1[20])
{
	uint32_t hdr_extra = (variant == 3u) ? 20u : 0u;
	uint32_t arch_len = 8u + hdr_extra + 4u + pages * 32u;
	uint32_t outer_payload = 4u + 4u + arch_len;
	memset(buf, 0, 8u + outer_payload);
	buf[0] = variant;
	wr_be32(buf + 4, outer_payload);
	wr_be32(buf + 8, 1u);
	wr_be32(buf + 12, arch_len);
	wr_be32(buf + 16, ELDEN_FP_CPU_TYPE_ARM64);
	wr_be32(buf + 20, 0u);
	if (variant == 3u && sig_sha1 != NULL) {
		memcpy(buf + 24, sig_sha1, 20);
	}
	wr_be32(buf + 24 + hdr_extra, pages);
	return (size_t)(8u + outer_payload);
}

typedef struct {
	int fail_on_reg_index;
	int reg_calls;
	int unreg_calls;
	uint64_t unreg_inos[8];
	int unreg_errno;
	bool work16_nonzero_on_call;
} MockDevCtx;

static int mock_open(const char *p, int f, void *ctx) { (void)p; (void)f; (void)ctx; return 42; }
static int mock_close(int fd, void *ctx) { (void)fd; (void)ctx; return 0; }
static int mock_open_missing(const char *p, int f, void *ctx) { (void)p; (void)f; (void)ctx; return -1; }

static int
mock_ioctl(int fd, unsigned long req, void *arg, void *ctx)
{
	(void)fd;
	MockDevCtx *m = (MockDevCtx *)ctx;
	if (req == ELDEN_FP_IOC_REGISTER) {
		struct elden_fp_reg_req *r = (struct elden_fp_reg_req *)arg;
		assert(r->magic == ELDEN_FP_ABI_MAGIC && r->version == ELDEN_FP_ABI_VERSION);
		for (size_t i = 0; i < sizeof(r->work16); i++) {
			if (r->work16[i] != 0u) {
				m->work16_nonzero_on_call = true;
				break;
			}
		}
		int idx = m->reg_calls++;
		if (idx == m->fail_on_reg_index) {
			return -1;
		}
		return 0;
	}
	if (req == ELDEN_FP_IOC_UNREGISTER) {
		struct elden_fp_unreg_req *u = (struct elden_fp_unreg_req *)arg;
		if (m->unreg_calls < 8) {
			m->unreg_inos[m->unreg_calls] = u->ino;
		}
		m->unreg_calls++;
		if (m->unreg_errno != 0) {
			if (m->unreg_errno > 0) errno = m->unreg_errno;
			return -1;
		}
		return 0;
	}
	return -1;
}

int
main(void)
{
	test_crypto_kat();
	test_four_cred_formats();

	/* SINF + work16 derivation & selector mismatch */
	uint8_t sinf_buf[1200];
	size_t sinf_len = build_mock_sinf(sinf_buf, 0x11112222u, 8u);
	fpdec_sinf_t sinf;
	assert(fpdec_parse_sinf(sinf_buf, sinf_len, &sinf) == FPDEC_OK);
	assert(sinf.user_id == 0x11112222u && sinf.key_id == 8u);

	uint8_t raw16[16];
	memset(raw16, 0x41, sizeof(raw16));
	fpdec_cred_t cred;
	assert(fpdec_parse_cred(raw16, 16, &cred) == FPDEC_OK);
	uint8_t work16[16];
	assert(fpdec_derive_work16(&cred, &sinf, work16) == FPDEC_OK);
	uint8_t exp_work[16];
	memset(exp_work, 0x99, sizeof(exp_work));
	assert(memcmp(work16, exp_work, 16) == 0);
	/* Wrong raw16 key must fail closed with FPDEC_ERR_KEY_MISMATCH */
	uint8_t bad_raw16[16];
	memset(bad_raw16, 0x42, sizeof(bad_raw16));
	fpdec_cred_t bad_cred;
	assert(fpdec_parse_cred(bad_raw16, 16, &bad_cred) == FPDEC_OK);
	assert(fpdec_derive_work16(&bad_cred, &sinf, work16) == FPDEC_ERR_KEY_MISMATCH);

	/* Selector mismatch must fail closed */
	cred.has_selector = true;
	cred.user_id = 0xDEADBEEFu;
	cred.key_id = 8u;
	assert(fpdec_derive_work16(&cred, &sinf, work16) == FPDEC_ERR_KEY_MISMATCH);
	cred.user_id = 0x11112222u;
	printf("[PASS] SINF parse, work16 derivation & selector mismatch check\n");

	/* Thin Mach-O parse + sig SHA-1 binding */
	uint8_t *macho = (uint8_t *)malloc(16384);
	assert(macho != NULL);
	build_mock_thin_macho(macho, 16384, 4096, 8192, 12288, 256);
	fpdec_macho_t pm;
	assert(fpdec_parse_macho_buf(macho, 16384, &pm) == FPDEC_OK);
	assert(!pm.is_fat && pm.slice_count == 1 && pm.encrypted_count == 1);
	assert(pm.slices[0].cryptoff == 4096 && pm.slices[0].cryptsize == 8192);

	uint8_t sig_sha1[20];
	fpdec_sha1(macho + 12288, 256, sig_sha1);
	fpdec_supf_arch_t arch;
	memset(&arch, 0, sizeof(arch));
	arch.has_sig_sha1 = true;
	memcpy(arch.sig_sha1, sig_sha1, 20);
	assert(fpdec_verify_sig_binding(macho, 16384, &pm.slices[0], &arch) == FPDEC_OK);
	arch.sig_sha1[0] ^= 0xFFu;
	assert(fpdec_verify_sig_binding(macho, 16384, &pm.slices[0], &arch) == FPDEC_ERR_SIG_BINDING);
	printf("[PASS] Mach-O Thin parse & signature SHA-1 binding\n");

	/* FAT32 Mach-O parse (1 arm64 slice at offset 4096) */
	uint8_t *fat = (uint8_t *)calloc(1, 20480);
	assert(fat != NULL);
	wr_be32(fat + 0, 0xCAFEBABEu);
	wr_be32(fat + 4, 1u);
	wr_be32(fat + 8, ELDEN_FP_CPU_TYPE_ARM64);
	wr_be32(fat + 12, 0u);
	wr_be32(fat + 16, 4096u);
	wr_be32(fat + 20, 16384u);
	wr_be32(fat + 24, 12u);
	memcpy(fat + 4096, macho, 16384);
	fpdec_macho_t pm_fat;
	assert(fpdec_parse_macho_buf(fat, 20480, &pm_fat) == FPDEC_OK);
	assert(pm_fat.is_fat && pm_fat.slice_count == 1 && pm_fat.encrypted_count == 1);
	assert(pm_fat.slices[0].slice_offset == 4096u && pm_fat.slices[0].cryptoff == 4096u &&
	    pm_fat.slices[0].cryptsize == 8192u);
	free(fat);
	printf("[PASS] Mach-O FAT32 parse (arm64 slice offset=4096)\n");

	/* SUPF v3 & v5 parsing */
	uint8_t supf_v3[256], supf_v5[256];
	size_t v3_len = build_mock_supf(supf_v3, 3u, 2u, sig_sha1);
	size_t v5_len = build_mock_supf(supf_v5, 5u, 2u, NULL);
	fpdec_supf_t parsed_v3, parsed_v5;
	assert(fpdec_parse_supf(supf_v3, v3_len, &parsed_v3) == FPDEC_OK);
	assert(parsed_v3.variant == 3u && parsed_v3.arch_count == 1u && parsed_v3.archs[0].has_sig_sha1);
	assert(fpdec_parse_supf(supf_v5, v5_len, &parsed_v5) == FPDEC_OK);
	assert(parsed_v5.variant == 5u && parsed_v5.arch_count == 1u && !parsed_v5.archs[0].has_sig_sha1);
	printf("[PASS] SUPF v3 & v5 parse\n");

	/* Missing device fail-closed check via get_stats */
	fpdec_dev_ops_t missing_ops = { mock_open_missing, mock_ioctl, mock_close, NULL };
	struct elden_fp_stats st;
	assert(fpdec_kernel_get_stats("/dev/elden_fp", &missing_ops, &st) == FPDEC_ERR_DEV_MISSING);
	assert(fpdec_kernel_flush_all("/dev/elden_fp", &missing_ops) == FPDEC_ERR_DEV_MISSING);

	/* Batch dry-run + reverse-UNREGISTER rollback on mid-batch ioctl failure */
	fpdec_reg_item_t batch[3];
	for (int i = 0; i < 3; i++) {
		batch[i].dev = 0x10u;
		batch[i].ino = (uint64_t)(100 + i);
		batch[i].file_size = 16384ULL;
		batch[i].macho_buf = macho;
		batch[i].macho_len = 16384u;
		batch[i].sinf_buf = sinf_buf;
		batch[i].sinf_len = sinf_len;
		batch[i].supf_buf = supf_v3;
		batch[i].supf_len = v3_len;
		batch[i].supf_v3_buf = NULL;
		batch[i].supf_v3_len = 0u;
	}
	size_t reg_n = 0;
	assert(fpdec_kernel_register_batch("/dev/elden_fp", &missing_ops, batch, 3, &cred, false, true, &reg_n) == FPDEC_OK);
	assert(reg_n == 3u);

	MockDevCtx mctx;
	memset(&mctx, 0, sizeof(mctx));
	mctx.fail_on_reg_index = 2; /* item 0, 1 succeed; item 2 fails -> rollback 1 then 0 */
	fpdec_dev_ops_t mock_ops = { mock_open, mock_ioctl, mock_close, &mctx };
	assert(fpdec_kernel_register_batch("/dev/elden_fp", &mock_ops, batch, 3, &cred, false, false, &reg_n) == FPDEC_ERR_IOCTL);
	assert(mctx.reg_calls == 3 && mctx.unreg_calls == 2);
	assert(mctx.work16_nonzero_on_call);
	assert(mctx.unreg_inos[0] == 101ULL && mctx.unreg_inos[1] == 100ULL);
	printf("[PASS] Batch --dry-run & reverse-UNREGISTER rollback on mid-batch failure\n");
	printf("[PASS] Missing /dev/elden_fp fail-closed (zero disk writes)\n");

	MockDevCtx missing_ctx;
	memset(&missing_ctx, 0, sizeof(missing_ctx));
	fpdec_dev_ops_t missing_ops2 = { mock_open, mock_ioctl, mock_close, &missing_ctx };
	missing_ctx.unreg_errno = ENOENT;
	assert(fpdec_kernel_unregister("/dev/elden_fp", &missing_ops2, 1u, 7ULL, 0x0100000cu, 0u) == FPDEC_ERR_NOT_FOUND);
	missing_ctx.unreg_errno = EIO;
	assert(fpdec_kernel_unregister("/dev/elden_fp", &missing_ops2, 1u, 7ULL, 0x0100000cu, 0u) == FPDEC_ERR_IOCTL);
	missing_ctx.unreg_errno = -1; /* fail without setting errno */
	assert(fpdec_kernel_unregister("/dev/elden_fp", &missing_ops2, 1u, 7ULL, 0x0100000cu, 0u) == FPDEC_ERR_IOCTL);
	assert(strcmp(fpdec_err_str(FPDEC_ERR_NOT_FOUND), "not_registered") == 0);
	printf("[PASS] Unregister ENOENT maps to not_registered; EIO/unset errno remain ioctl_failed\n");

	/* Multi-cred pool two-pass selection (selector match + selector-less fallback) */
	fpdec_cred_pool_t *pool = (fpdec_cred_pool_t *)calloc(1, sizeof(*pool));
	assert(pool != NULL);
	uint8_t wrong_raw[16];
	memset(wrong_raw, 0x77, sizeof(wrong_raw));
	assert(fpdec_parse_cred(wrong_raw, 16, &pool->creds[0]) == FPDEC_OK);
	pool->creds[0].has_selector = true;
	pool->creds[0].user_id = 0x650b6edcu;
	pool->creds[0].key_id = 1u;
	pool->creds[1] = cred; /* selector-less matching cred */
	pool->count = 2u;
	uint8_t pool_work[16];
	fpdec_sinf_t sinf_parsed;
	assert(fpdec_parse_sinf(sinf_buf, sinf_len, &sinf_parsed) == FPDEC_OK);
	assert(fpdec_select_cred_and_derive(pool, &sinf_parsed, pool_work) == FPDEC_OK);
	free(pool);
	printf("[PASS] Multi-cred pool two-pass selection (selector + fallback)\n");

	/* All-zero sig_sha1 treated as absent; >32 MiB sig rejected */
	fpdec_supf_arch_t zarch;
	memset(&zarch, 0, sizeof(zarch));
	zarch.has_sig_sha1 = true; /* all-zero sig_sha1 */
	fpdec_slice_t zsl;
	memset(&zsl, 0, sizeof(zsl));
	zsl.slice_size = 16384u;
	assert(fpdec_verify_sig_binding(macho, 16384u, &zsl, &zarch) == FPDEC_OK);
	zarch.sig_sha1[0] = 0x01;
	zsl.sig_size = FPDEC_Y700_MAX_SIG_BYTES + 1u;
	assert(fpdec_verify_sig_binding(macho, 16384u, &zsl, &zarch) == FPDEC_ERR_SIG_BINDING);
	printf("[PASS] Hardening: all-zero sig_sha1 skip & 32 MiB sig cap\n");

	/* U9: SUPF v5+v3 cross-verification & sig_sha1 merge + exact subtype rejection */
	fpdec_supf_t pv5_merge = parsed_v5;
	assert(!pv5_merge.archs[0].has_sig_sha1);
	assert(fpdec_supf_validate_pair(&parsed_v3, &pv5_merge) == FPDEC_OK);
	assert(pv5_merge.archs[0].has_sig_sha1 && memcmp(pv5_merge.archs[0].sig_sha1, sig_sha1, 20u) == 0);
	/* Mismatched sig_sha1 rejected */
	fpdec_supf_t pv5_bad_sig = parsed_v5;
	pv5_bad_sig.archs[0].has_sig_sha1 = true;
	memset(pv5_bad_sig.archs[0].sig_sha1, 0xEE, 20u);
	assert(fpdec_supf_validate_pair(&parsed_v3, &pv5_bad_sig) == FPDEC_ERR_SUPF_MISMATCH);
	/* Exact cpu_subtype required (no masked fallback) */
	fpdec_supf_t pv5_bad_sub = parsed_v5;
	pv5_bad_sub.archs[0].cpu_subtype ^= 0x80000000u;
	assert(fpdec_supf_validate_pair(&parsed_v3, &pv5_bad_sub) == FPDEC_ERR_SUPF_MISMATCH);
	/* Batch dry-run with optional supf_v3_buf */
	fpdec_reg_item_t pair_item = batch[0];
	pair_item.supf_buf = supf_v5;
	pair_item.supf_len = v5_len;
	pair_item.supf_v3_buf = supf_v3;
	pair_item.supf_v3_len = v3_len;
	assert(fpdec_kernel_register_batch("/dev/elden_fp", &missing_ops, &pair_item, 1, &cred, false, true, &reg_n) == FPDEC_OK);
	printf("[PASS] U9 SUPF v5+v3 cross-verification, sig_sha1 merge & exact subtype reject\n");

	free(macho);
	printf("ALL FPDEC_Y700 HOST TESTS PASSED\n");
	return 0;
}
