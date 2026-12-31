/* SPDX-License-Identifier: MPL-2.0 */
/*
 * fpdec_y700_core.c -- Pure-C FairPlay parsers, crypto primitives, and
 * Mach-O / SINF / SUPF / credential validation for Y700 Elden (KERNEL-only).
 */
#include "fpdec_y700.h"
#include "../../patches/xnu/elden-fairplay/EldenFairPlayCore.h"

#include <ctype.h>
#include <stdlib.h>
#include <string.h>

/* Mach-O constants */
#define MH_MAGIC_64          0xFEEDFACFu
#define FAT_MAGIC            0xCAFEBABEu
#define FAT_CIGAM            0xBEBAFECAu
#define FAT_MAGIC_64         0xCAFEBABFu
#define FAT_CIGAM_64         0xBFBAFECAu
#define LC_CODE_SIGNATURE    0x1Du
#define LC_ENCRYPTION_INFO   0x21u
#define LC_ENCRYPTION_INFO64 0x2Cu

static uint32_t
rd_be32(const uint8_t *p)
{
	return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
	    ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static uint64_t
rd_be64(const uint8_t *p)
{
	return ((uint64_t)rd_be32(p) << 32) | (uint64_t)rd_be32(p + 4);
}

static uint32_t
rd_le32(const uint8_t *p)
{
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
	    ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint32_t
rol32(uint32_t x, uint32_t n)
{
	return (x << n) | (x >> (32u - n));
}

static uint32_t
ror32(uint32_t x, uint32_t n)
{
	return (x >> n) | (x << (32u - n));
}

void
fpdec_secure_zero(void *ptr, size_t len)
{
	hakios_fp_secure_zero(ptr, len);
}

const char *
fpdec_err_str(fpdec_err_t err)
{
	switch (err) {
	case FPDEC_OK: return "ok";
	case FPDEC_ERR_INVAL: return "invalid_arg";
	case FPDEC_ERR_IO: return "io_error";
	case FPDEC_ERR_FORMAT: return "format_error";
	case FPDEC_ERR_BOUNDS: return "bounds_error";
	case FPDEC_ERR_CRYPTO: return "crypto_error";
	case FPDEC_ERR_KEY_MISMATCH: return "key_mismatch";
	case FPDEC_ERR_NOT_ARM64: return "not_arm64";
	case FPDEC_ERR_NO_ENCRYPTED: return "no_encrypted_slice";
	case FPDEC_ERR_SUPF_MISMATCH: return "supf_mismatch";
	case FPDEC_ERR_SIG_BINDING: return "sig_binding_mismatch";
	case FPDEC_ERR_DEV_MISSING: return "device_missing_fail_closed";
	case FPDEC_ERR_IOCTL: return "ioctl_failed";
	case FPDEC_ERR_OOM: return "out_of_memory";
	case FPDEC_ERR_NOT_FOUND: return "not_registered";
	default: return "unknown";
	}
}

const char *
fpdec_cred_kind_str(fpdec_cred_kind_t kind)
{
	switch (kind) {
	case FPDEC_CRED_RAW16: return "raw16";
	case FPDEC_CRED_HEX32: return "hex32";
	case FPDEC_CRED_FPSENR1: return "FPSENR1";
	case FPDEC_CRED_FPSENR2: return "FPSENR2";
	default: return "none";
	}
}

int
fpdec_aes128_ecb_encrypt(const uint8_t key[16], const uint8_t in[16], uint8_t out[16])
{
	uint8_t rk[HAKIOS_FP_AES128_RK_BYTES];
	hakios_fp_aes128_expand_key(key, rk);
	hakios_fp_aes128_encrypt_block_rk(rk, in, out);
	fpdec_secure_zero(rk, sizeof(rk));
	return 0;
}

int
fpdec_aes128_cbc_decrypt(const uint8_t key[16], const uint8_t iv[16],
    const uint8_t *in, uint8_t *out, size_t len)
{
	if (in == NULL || out == NULL || (len & 15u) != 0u) {
		return -1;
	}
	uint8_t rk[HAKIOS_FP_AES128_RK_BYTES];
	hakios_fp_aes128_expand_key(key, rk);
	hakios_fp_aes128_cbc_decrypt(rk, iv, in, out, len);
	fpdec_secure_zero(rk, sizeof(rk));
	return 0;
}

void
fpdec_md5(const uint8_t *in, size_t len, uint8_t out[16])
{
	hakios_fp_md5(in, len, out);
}

void
fpdec_sha1(const uint8_t *in, size_t len, uint8_t out[20])
{
	uint32_t h[5] = {
		0x67452301u, 0xEFCDAB89u, 0x98BADCFEu, 0x10325476u, 0xC3D2E1F0u
	};
	size_t full_blocks = len / 64u;
	uint8_t tail[128];
	memset(tail, 0, sizeof(tail));
	size_t rem = len % 64u;
	if (rem > 0u) {
		memcpy(tail, in + full_blocks * 64u, rem);
	}
	tail[rem] = 0x80u;
	size_t tail_blocks = (rem + 9u <= 64u) ? 1u : 2u;
	uint64_t bit_len = (uint64_t)len * 8ULL;
	size_t len_off = tail_blocks * 64u - 8u;
	for (size_t i = 0; i < 8u; i++) {
		tail[len_off + i] = (uint8_t)(bit_len >> (56u - i * 8u));
	}

	size_t total_blocks = full_blocks + tail_blocks;
	for (size_t b = 0; b < total_blocks; b++) {
		const uint8_t *blk = (b < full_blocks) ? (in + b * 64u)
		    : (tail + (b - full_blocks) * 64u);
		uint32_t w[80];
		for (int i = 0; i < 16; i++) {
			w[i] = rd_be32(blk + i * 4);
		}
		for (int i = 16; i < 80; i++) {
			w[i] = rol32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1u);
		}
		uint32_t a = h[0], bb = h[1], c = h[2], d = h[3], e = h[4];
		for (int i = 0; i < 80; i++) {
			uint32_t f, k;
			if (i < 20) {
				f = (bb & c) | ((~bb) & d);
				k = 0x5A827999u;
			} else if (i < 40) {
				f = bb ^ c ^ d;
				k = 0x6ED9EBA1u;
			} else if (i < 60) {
				f = (bb & c) | (bb & d) | (c & d);
				k = 0x8F1BBCDCu;
			} else {
				f = bb ^ c ^ d;
				k = 0xCA62C1D6u;
			}
			uint32_t tmp = rol32(a, 5u) + f + e + k + w[i];
			e = d;
			d = c;
			c = rol32(bb, 30u);
			bb = a;
			a = tmp;
		}
		h[0] += a; h[1] += bb; h[2] += c; h[3] += d; h[4] += e;
	}
	for (int i = 0; i < 5; i++) {
		out[i * 4 + 0] = (uint8_t)(h[i] >> 24);
		out[i * 4 + 1] = (uint8_t)(h[i] >> 16);
		out[i * 4 + 2] = (uint8_t)(h[i] >> 8);
		out[i * 4 + 3] = (uint8_t)(h[i]);
	}
}

void
fpdec_sha256(const uint8_t *in, size_t len, uint8_t out[32])
{
	static const uint32_t k[64] = {
		0x428a2f98u,0x71374491u,0xb5c0fbcfu,0xe9b5dba5u,0x3956c25bu,0x59f111f1u,0x923f82a4u,0xab1c5ed5u,
		0xd807aa98u,0x12835b01u,0x243185beu,0x550c7dc3u,0x72be5d74u,0x80deb1feu,0x9bdc06a7u,0xc19bf174u,
		0xe49b69c1u,0xefbe4786u,0x0fc19dc6u,0x240ca1ccu,0x2de92c6fu,0x4a7484aau,0x5cb0a9dcu,0x76f988dau,
		0x983e5152u,0xa831c66du,0xb00327c8u,0xbf597fc7u,0xc6e00bf3u,0xd5a79147u,0x06ca6351u,0x14292967u,
		0x27b70a85u,0x2e1b2138u,0x4d2c6dfcu,0x53380d13u,0x650a7354u,0x766a0abbu,0x81c2c92eu,0x92722c85u,
		0xa2bfe8a1u,0xa81a664bu,0xc24b8b70u,0xc76c51a3u,0xd192e819u,0xd6990624u,0xf40e3585u,0x106aa070u,
		0x19a4c116u,0x1e376c08u,0x2748774cu,0x34b0bcb5u,0x391c0cb3u,0x4ed8aa4au,0x5b9cca4fu,0x682e6ff3u,
		0x748f82eeu,0x78a5636fu,0x84c87814u,0x8cc70208u,0x90befffau,0xa4506cebu,0xbef9a3f7u,0xc67178f2u
	};
	uint32_t h[8] = {
		0x6a09e667u,0xbb67ae85u,0x3c6ef372u,0xa54ff53au,
		0x510e527fu,0x9b05688cu,0x1f83d9abu,0x5be0cd19u
	};
	size_t full_blocks = len / 64u;
	uint8_t tail[128];
	memset(tail, 0, sizeof(tail));
	size_t rem = len % 64u;
	if (rem > 0u) {
		memcpy(tail, in + full_blocks * 64u, rem);
	}
	tail[rem] = 0x80u;
	size_t tail_blocks = (rem + 9u <= 64u) ? 1u : 2u;
	uint64_t bit_len = (uint64_t)len * 8ULL;
	size_t len_off = tail_blocks * 64u - 8u;
	for (size_t i = 0; i < 8u; i++) {
		tail[len_off + i] = (uint8_t)(bit_len >> (56u - i * 8u));
	}

	size_t total_blocks = full_blocks + tail_blocks;
	for (size_t b = 0; b < total_blocks; b++) {
		const uint8_t *blk = (b < full_blocks) ? (in + b * 64u)
		    : (tail + (b - full_blocks) * 64u);
		uint32_t w[64];
		for (int i = 0; i < 16; i++) {
			w[i] = rd_be32(blk + i * 4);
		}
		for (int i = 16; i < 64; i++) {
			uint32_t s0 = ror32(w[i - 15], 7u) ^ ror32(w[i - 15], 18u) ^ (w[i - 15] >> 3);
			uint32_t s1 = ror32(w[i - 2], 17u) ^ ror32(w[i - 2], 19u) ^ (w[i - 2] >> 10);
			w[i] = w[i - 16] + s0 + w[i - 7] + s1;
		}
		uint32_t a=h[0], bb=h[1], c=h[2], d=h[3], e=h[4], f=h[5], g=h[6], hh=h[7];
		for (int i = 0; i < 64; i++) {
			uint32_t S1 = ror32(e, 6u) ^ ror32(e, 11u) ^ ror32(e, 25u);
			uint32_t ch = (e & f) ^ ((~e) & g);
			uint32_t t1 = hh + S1 + ch + k[i] + w[i];
			uint32_t S0 = ror32(a, 2u) ^ ror32(a, 13u) ^ ror32(a, 22u);
			uint32_t maj = (a & bb) ^ (a & c) ^ (bb & c);
			uint32_t t2 = S0 + maj;
			hh = g; g = f; f = e; e = d + t1;
			d = c; c = bb; bb = a; a = t1 + t2;
		}
		h[0]+=a; h[1]+=bb; h[2]+=c; h[3]+=d;
		h[4]+=e; h[5]+=f; h[6]+=g; h[7]+=hh;
	}
	for (int i = 0; i < 8; i++) {
		out[i * 4 + 0] = (uint8_t)(h[i] >> 24);
		out[i * 4 + 1] = (uint8_t)(h[i] >> 16);
		out[i * 4 + 2] = (uint8_t)(h[i] >> 8);
		out[i * 4 + 3] = (uint8_t)(h[i]);
	}
}

static int
hex_val(int c)
{
	if (c >= '0' && c <= '9') return c - '0';
	if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
	if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
	return -1;
}

static void
init_identity_decode(uint8_t tbl[16u * 256u])
{
	for (unsigned pos = 0u; pos < 16u; pos++) {
		for (unsigned b = 0u; b < 256u; b++) {
			tbl[pos * 256u + b] = (uint8_t)b;
		}
	}
}

static bool
is_identity_decode(const uint8_t tbl[16u * 256u])
{
	for (unsigned pos = 0u; pos < 16u; pos++) {
		for (unsigned b = 0u; b < 256u; b++) {
			if (tbl[pos * 256u + b] != (uint8_t)b) return false;
		}
	}
	return true;
}

static bool
validate_byte_permutations(const uint8_t tbl[16u * 256u])
{
	for (unsigned pos = 0u; pos < 16u; pos++) {
		uint8_t seen[256];
		memset(seen, 0, sizeof(seen));
		const uint8_t *row = tbl + pos * 256u;
		for (unsigned b = 0u; b < 256u; b++) {
			if (seen[row[b]] != 0u) {
				return false;
			}
			seen[row[b]] = 1u;
		}
	}
	return true;
}

static bool
is_zero_whitening(const uint8_t w[16])
{
	for (unsigned i = 0u; i < 16u; i++) {
		if (w[i] != 0u) return false;
	}
	return true;
}

fpdec_err_t
fpdec_parse_cred(const uint8_t *buf, size_t len, fpdec_cred_t *out)
{
	if (buf == NULL || out == NULL || len == 0u || len > FPDEC_Y700_MAX_CRED_BYTES) {
		return FPDEC_ERR_INVAL;
	}
	memset(out, 0, sizeof(*out));

	/* 1) Raw 16-byte credential: modelKey = raw16 ^ 0x30 */
	if (len == 16u) {
		out->kind = FPDEC_CRED_RAW16;
		for (size_t i = 0; i < 16u; i++) {
			out->aes_key[i] = (uint8_t)(buf[i] ^ 0x30u);
		}
		init_identity_decode(out->input_decode);
		out->has_custom_decode = false;
		return FPDEC_OK;
	}

	/* 2) FPSENR2 (4184 B): magic(8)+ver(4)+len(4)+identity(32)+selector(8)+key(16)+whitening(16)+decode(4096) */
	if (len == FPDEC_Y700_MODEL_V2_BYTES && memcmp(buf, "FPSENR2\0", 8) == 0) {
		uint32_t ver = rd_le32(buf + 8);
		uint32_t mlen = rd_le32(buf + 12);
		if (ver != 2u || mlen != FPDEC_Y700_MODEL_V2_BYTES) {
			return FPDEC_ERR_FORMAT;
		}
		out->kind = FPDEC_CRED_FPSENR2;
		out->has_selector = true;
		out->user_id = rd_le32(buf + 48);
		out->key_id = rd_le32(buf + 52);
		memcpy(out->aes_key, buf + 56, 16);
		memcpy(out->whitening, buf + 72, 16);
		memcpy(out->input_decode, buf + 88, 4096);
		if (!validate_byte_permutations(out->input_decode)) {
			fpdec_secure_zero(out, sizeof(*out));
			return FPDEC_ERR_FORMAT;
		}
		out->has_custom_decode = (!is_zero_whitening(out->whitening)) || (!is_identity_decode(out->input_decode));
		return FPDEC_OK;
	}

	/* 3) FPSENR1 / FPS26A4 (4176 B): magic(8)+ver(4)+len(4)+identity(32)+key(16)+whitening(16)+decode(4096) */
	if (len == FPDEC_Y700_MODEL_V1_BYTES &&
	    (memcmp(buf, "FPSENR1\0", 8) == 0 || memcmp(buf, "FPS26A4\0", 8) == 0)) {
		uint32_t ver = rd_le32(buf + 8);
		uint32_t mlen = rd_le32(buf + 12);
		if (ver != 1u || mlen != FPDEC_Y700_MODEL_V1_BYTES) {
			return FPDEC_ERR_FORMAT;
		}
		out->kind = FPDEC_CRED_FPSENR1;
		memcpy(out->aes_key, buf + 48, 16);
		memcpy(out->whitening, buf + 64, 16);
		memcpy(out->input_decode, buf + 80, 4096);
		if (!validate_byte_permutations(out->input_decode)) {
			fpdec_secure_zero(out, sizeof(*out));
			return FPDEC_ERR_FORMAT;
		}
		out->has_custom_decode = (!is_zero_whitening(out->whitening)) || (!is_identity_decode(out->input_decode));
		return FPDEC_OK;
	}

	/* 4) 32-hex ASCII credential (capped at 128 B, explicit ASCII whitespace trim) */
	if (len > 128u) {
		return FPDEC_ERR_FORMAT;
	}
	size_t s = 0, e = len;
	while (s < e && (buf[s] == ' ' || buf[s] == '\t' || buf[s] == '\r' || buf[s] == '\n')) s++;
	while (e > s && (buf[e - 1] == ' ' || buf[e - 1] == '\t' || buf[e - 1] == '\r' || buf[e - 1] == '\n')) e--;
	if (e - s == 32u) {
		uint8_t raw[16];
		for (size_t i = 0; i < 16u; i++) {
			int hi = hex_val(buf[s + i * 2]);
			int lo = hex_val(buf[s + i * 2 + 1]);
			if (hi < 0 || lo < 0) {
				fpdec_secure_zero(raw, sizeof(raw));
				return FPDEC_ERR_FORMAT;
			}
			raw[i] = (uint8_t)((hi << 4) | lo);
		}
		out->kind = FPDEC_CRED_HEX32;
		for (size_t i = 0; i < 16u; i++) {
			out->aes_key[i] = (uint8_t)(raw[i] ^ 0x30u);
		}
		fpdec_secure_zero(raw, sizeof(raw));
		init_identity_decode(out->input_decode);
		out->has_custom_decode = false;
		return FPDEC_OK;
	}

	return FPDEC_ERR_FORMAT;
}

static bool
parse_hex8_u32(const char *p, uint32_t *out)
{
	uint32_t v = 0u;
	for (size_t i = 0; i < 8u; i++) {
		int hv = hex_val((uint8_t)p[i]);
		if (hv < 0) return false;
		v = (v << 4) | (uint32_t)hv;
	}
	*out = v;
	return true;
}

fpdec_err_t
fpdec_parse_cred_filename_selector(const char *basename, uint32_t *user_id_out,
    uint32_t *key_id_out, bool *has_selector_out)
{
	if (has_selector_out != NULL) *has_selector_out = false;
	if (user_id_out != NULL) *user_id_out = 0u;
	if (key_id_out != NULL) *key_id_out = 0u;
	if (basename == NULL) return FPDEC_ERR_INVAL;
	size_t n = strlen(basename);
	/* Pattern: <8hex_user>_<8hex_key>.<ext> */
	if (n >= 18u && basename[8] == '_' && basename[17] == '.') {
		uint32_t uid = 0u, kid = 0u;
		if (parse_hex8_u32(basename, &uid) && parse_hex8_u32(basename + 9, &kid)) {
			if (user_id_out != NULL) *user_id_out = uid;
			if (key_id_out != NULL) *key_id_out = kid;
			if (has_selector_out != NULL) *has_selector_out = true;
		}
	}
	return FPDEC_OK;
}

fpdec_err_t
fpdec_select_cred_and_derive(const fpdec_cred_pool_t *pool, const fpdec_sinf_t *sinf,
    uint8_t work16_out[16])
{
	if (pool == NULL || sinf == NULL || work16_out == NULL || pool->count == 0u) {
		return FPDEC_ERR_INVAL;
	}
	/* Pass 1: exact selector match */
	for (size_t i = 0; i < pool->count; i++) {
		const fpdec_cred_t *c = &pool->creds[i];
		if (!c->has_selector) continue;
		if (c->user_id == sinf->user_id && c->key_id == sinf->key_id) {
			if (fpdec_derive_work16(c, sinf, work16_out) == FPDEC_OK) {
				return FPDEC_OK;
			}
		}
	}
	/* Pass 2: selector-less credentials fallback */
	for (size_t i = 0; i < pool->count; i++) {
		const fpdec_cred_t *c = &pool->creds[i];
		if (c->has_selector) continue;
		if (fpdec_derive_work16(c, sinf, work16_out) == FPDEC_OK) {
			return FPDEC_OK;
		}
	}
	return FPDEC_ERR_KEY_MISMATCH;
}

static fpdec_err_t
parse_sinf_atoms(const uint8_t *buf, size_t len, fpdec_sinf_t *out, uint32_t *seen_mask, int depth)
{
	if (depth > 4) {
		return FPDEC_ERR_FORMAT;
	}
	size_t off = 0;
	while (off + 8u <= len) {
		uint32_t sz = rd_be32(buf + off);
		if (sz < 8u || (size_t)sz > len - off) {
			return FPDEC_ERR_FORMAT;
		}
		const uint8_t *tag = buf + off + 4u;
		const uint8_t *body = buf + off + 8u;
		size_t blen = (size_t)sz - 8u;

		if (memcmp(tag, "sinf", 4) == 0 || memcmp(tag, "schi", 4) == 0) {
			fpdec_err_t rc = parse_sinf_atoms(body, blen, out, seen_mask, depth + 1);
			if (rc != FPDEC_OK) return rc;
		} else if (memcmp(tag, "frma", 4) == 0) {
			if (blen < 4u) return FPDEC_ERR_FORMAT;
			memcpy(out->frma, body, 4);
			out->frma[4] = '\0';
		} else if (memcmp(tag, "schm", 4) == 0) {
			if (blen < 8u) return FPDEC_ERR_FORMAT;
			memcpy(out->schm, body + 4, 4);
			out->schm[4] = '\0';
		} else if (memcmp(tag, "user", 4) == 0) {
			if (blen != 4u || (*seen_mask & 1u) != 0u) return FPDEC_ERR_FORMAT;
			*seen_mask |= 1u;
			out->user_id = rd_be32(body);
		} else if (memcmp(tag, "key ", 4) == 0) {
			if (blen != 4u || (*seen_mask & 2u) != 0u) return FPDEC_ERR_FORMAT;
			*seen_mask |= 2u;
			out->key_id = rd_be32(body);
		} else if (memcmp(tag, "iviv", 4) == 0) {
			if (blen != 16u || (*seen_mask & 4u) != 0u) return FPDEC_ERR_FORMAT;
			*seen_mask |= 4u;
			memcpy(out->iviv, body, 16);
		} else if (memcmp(tag, "name", 4) == 0) {
			if (blen == 0u || blen > sizeof(out->name) || (*seen_mask & 8u) != 0u) return FPDEC_ERR_FORMAT;
			*seen_mask |= 8u;
			memcpy(out->name, body, blen);
			out->name_len = blen;
			size_t ntrim = 0u;
			while (ntrim < blen && out->name[ntrim] != 0u) ntrim++;
			out->name_trim_len = ntrim;
		} else if (memcmp(tag, "righ", 4) == 0) {
			if (blen < 80u || blen > sizeof(out->righ) || (blen & 7u) != 0u || (*seen_mask & 16u) != 0u) {
				return FPDEC_ERR_FORMAT;
			}
			*seen_mask |= 16u;
			memcpy(out->righ, body, blen);
			out->righ_len = blen;
		} else if (memcmp(tag, "priv", 4) == 0) {
			if (blen < 440u || blen > sizeof(out->priv) || (*seen_mask & 32u) != 0u) return FPDEC_ERR_FORMAT;
			*seen_mask |= 32u;
			memcpy(out->priv, body, blen);
			out->priv_len = blen;
		}
		off += sz;
	}
	return (off == len) ? FPDEC_OK : FPDEC_ERR_FORMAT;
}

fpdec_err_t
fpdec_parse_sinf(const uint8_t *buf, size_t len, fpdec_sinf_t *out)
{
	if (buf == NULL || out == NULL || len < 16u || len > 1024u * 1024u) {
		return FPDEC_ERR_INVAL;
	}
	/* Root atom must be a single 'sinf' spanning [0, len) */
	if (rd_be32(buf) != (uint32_t)len || memcmp(buf + 4, "sinf", 4) != 0) {
		return FPDEC_ERR_FORMAT;
	}
	memset(out, 0, sizeof(*out));
	uint32_t seen_mask = 0u;
	fpdec_err_t rc = parse_sinf_atoms(buf, len, out, &seen_mask, 0);
	if (rc != FPDEC_OK) {
		return rc;
	}
	if ((seen_mask & (1u | 2u | 4u | 8u | 16u | 32u)) != (1u | 2u | 4u | 8u | 16u | 32u)) {
		return FPDEC_ERR_FORMAT;
	}
	size_t expected_priv = 360u + out->righ_len;
	if (out->priv_len == expected_priv) {
		/* exact */
	} else if (out->priv_len == expected_priv + 8u) {
		for (size_t i = expected_priv; i < out->priv_len; i++) {
			if (out->priv[i] != 0u) return FPDEC_ERR_FORMAT;
		}
	} else {
		return FPDEC_ERR_FORMAT;
	}
	return FPDEC_OK;
}

static bool
validate_priv_clear_atoms(const uint8_t *atoms, size_t atoms_len,
    const uint8_t *vis_righ, size_t vis_righ_len, uint8_t work16_out[16])
{
	/* Expected exact sequence: key (24), iviv (24), tmpr (24), righ (8+vis_righ_len), name (264) */
	if (atoms_len != 24u + 24u + 24u + 8u + vis_righ_len + 264u) {
		return false;
	}
	size_t pos = 0u;
	if (rd_be32(atoms + pos) != 24u || memcmp(atoms + pos + 4u, "key ", 4u) != 0) return false;
	const uint8_t *cand_work = atoms + pos + 8u;
	pos += 24u;

	if (rd_be32(atoms + pos) != 24u || memcmp(atoms + pos + 4u, "iviv", 4u) != 0) return false;
	pos += 24u;

	if (rd_be32(atoms + pos) != 24u || memcmp(atoms + pos + 4u, "tmpr", 4u) != 0) return false;
	pos += 24u;

	uint32_t righ_atom_sz = rd_be32(atoms + pos);
	if (righ_atom_sz != (uint32_t)(8u + vis_righ_len) || memcmp(atoms + pos + 4u, "righ", 4u) != 0) {
		return false;
	}
	if (vis_righ_len > 0u && memcmp(atoms + pos + 8u, vis_righ, vis_righ_len) != 0) {
		return false;
	}
	pos += (size_t)righ_atom_sz;

	if (rd_be32(atoms + pos) != 264u || memcmp(atoms + pos + 4u, "name", 4u) != 0) return false;
	pos += 264u;
	if (pos != atoms_len) return false;

	memcpy(work16_out, cand_work, 16u);
	return true;
}

fpdec_err_t
fpdec_derive_work16(const fpdec_cred_t *cred, const fpdec_sinf_t *sinf,
    uint8_t work16_out[16])
{
	if (cred == NULL || sinf == NULL || work16_out == NULL ||
	    cred->kind == FPDEC_CRED_NONE || sinf->priv_len < 48u ||
	    sinf->priv_len > sizeof(sinf->priv) ||
	    sinf->name_trim_len > sizeof(sinf->name) ||
	    sinf->righ_len > sizeof(sinf->righ)) {
		return FPDEC_ERR_INVAL;
	}
	if (cred->has_selector && (cred->user_id != sinf->user_id || cred->key_id != sinf->key_id)) {
		return FPDEC_ERR_KEY_MISMATCH;
	}
	size_t trailer = sinf->priv_len % 16u;
	if (trailer != 0u && trailer != 8u) {
		return FPDEC_ERR_FORMAT;
	}
	size_t enc_len = sinf->priv_len - trailer;
	if (enc_len < 48u) {
		return FPDEC_ERR_FORMAT;
	}

	/* Path 1: whitening + input_decode + CBC(logical[16:], model.key, logical[0:16]) */
	uint8_t logical[624];
	uint8_t dec1[624];
	uint8_t work_a[16];
	memset(logical, 0, sizeof(logical));
	memset(dec1, 0, sizeof(dec1));
	memset(work_a, 0, sizeof(work_a));

	for (size_t i = 0u; i < enc_len; i++) {
		unsigned pos = (unsigned)(i & 15u);
		uint8_t ext = (uint8_t)(sinf->priv[i] ^ cred->whitening[pos]);
		logical[i] = cred->input_decode[pos * 256u + (unsigned)ext];
	}
	bool path1_ok = false;
	if (fpdec_aes128_cbc_decrypt(cred->aes_key, logical, logical + 16u, dec1, enc_len - 16u) == 0) {
		path1_ok = validate_priv_clear_atoms(dec1, sinf->priv_len - 16u,
		    sinf->righ, sinf->righ_len, work_a);
	}

	/* Path 2: iv = MD5(name_trim || iviv), CBC over full priv, expect "itun" header */
	uint8_t iv_src[256u + 16u];
	uint8_t iv[16];
	uint8_t clear2[624];
	uint8_t work_b[16];
	memset(iv_src, 0, sizeof(iv_src));
	memset(iv, 0, sizeof(iv));
	memset(clear2, 0, sizeof(clear2));
	memset(work_b, 0, sizeof(work_b));

	if (sinf->name_trim_len > 0u) {
		memcpy(iv_src, sinf->name, sinf->name_trim_len);
	}
	memcpy(iv_src + sinf->name_trim_len, sinf->iviv, 16u);
	fpdec_md5(iv_src, sinf->name_trim_len + 16u, iv);

	bool path2_ok = false;
	if (fpdec_aes128_cbc_decrypt(cred->aes_key, iv, sinf->priv, clear2, enc_len) == 0) {
		if (memcmp(clear2, "itun", 4u) == 0 &&
		    validate_priv_clear_atoms(clear2 + 16u, sinf->priv_len - 16u,
		        sinf->righ, sinf->righ_len, work_b)) {
			path2_ok = true;
		}
	}

	fpdec_err_t res = FPDEC_ERR_KEY_MISMATCH;
	if (!cred->has_custom_decode) {
		if (path1_ok && path2_ok && memcmp(work_a, work_b, 16u) == 0) {
			memcpy(work16_out, work_a, 16u);
			res = FPDEC_OK;
		}
	} else {
		if (path1_ok) {
			memcpy(work16_out, work_a, 16u);
			res = FPDEC_OK;
		} else if (path2_ok) {
			memcpy(work16_out, work_b, 16u);
			res = FPDEC_OK;
		}
	}

	fpdec_secure_zero(logical, sizeof(logical));
	fpdec_secure_zero(dec1, sizeof(dec1));
	fpdec_secure_zero(clear2, sizeof(clear2));
	fpdec_secure_zero(iv_src, sizeof(iv_src));
	fpdec_secure_zero(iv, sizeof(iv));
	fpdec_secure_zero(work_a, sizeof(work_a));
	fpdec_secure_zero(work_b, sizeof(work_b));
	return res;
}

fpdec_err_t
fpdec_parse_supf(const uint8_t *buf, size_t len, fpdec_supf_t *out)
{
	if (buf == NULL || out == NULL || len < 16u) {
		return FPDEC_ERR_INVAL;
	}
	memset(out, 0, sizeof(*out));
	HakiosFpSupf hsupf;
	int32_t rc = hakios_fp_parse_supf(buf, len, &hsupf);
	if (rc != HAKIOS_FP_OK) {
		return (rc == HAKIOS_FP_ERR_BOUNDS) ? FPDEC_ERR_BOUNDS : FPDEC_ERR_FORMAT;
	}
	out->variant = hsupf.variant;
	out->arch_count = (hsupf.arch_count <= FPDEC_Y700_MAX_SUPF_ARCHS)
	    ? hsupf.arch_count : FPDEC_Y700_MAX_SUPF_ARCHS;
	for (size_t i = 0; i < out->arch_count; i++) {
		out->archs[i].cpu_type = hsupf.archs[i].cpu_type;
		out->archs[i].cpu_subtype = hsupf.archs[i].cpu_subtype;
		out->archs[i].page_count = hsupf.archs[i].page_count;
		out->archs[i].records_offset = hsupf.archs[i].records_offset;
		out->archs[i].has_sig_sha1 = hsupf.archs[i].has_sig_sha1;
		memcpy(out->archs[i].sig_sha1, hsupf.archs[i].sig_sha1, 20);
	}
	return FPDEC_OK;
}

const fpdec_supf_arch_t *
fpdec_supf_find_arch(const fpdec_supf_t *supf, uint32_t cpu_type, uint32_t cpu_subtype)
{
	if (supf == NULL) {
		return NULL;
	}
	const fpdec_supf_arch_t *masked = NULL;
	uint32_t msub = cpu_subtype & 0x00FFFFFFu;
	for (size_t i = 0; i < supf->arch_count; i++) {
		if (supf->archs[i].cpu_type != cpu_type) continue;
		if (supf->archs[i].cpu_subtype == cpu_subtype) return &supf->archs[i];
		if (masked == NULL && (supf->archs[i].cpu_subtype & 0x00FFFFFFu) == msub) {
			masked = &supf->archs[i];
		}
	}
	return masked;
}

static const fpdec_supf_arch_t *
fpdec_supf_find_arch_exact(const fpdec_supf_t *supf, uint32_t cpu_type, uint32_t cpu_subtype)
{
	if (supf == NULL) {
		return NULL;
	}
	for (size_t i = 0; i < supf->arch_count; i++) {
		if (supf->archs[i].cpu_type == cpu_type && supf->archs[i].cpu_subtype == cpu_subtype) {
			return &supf->archs[i];
		}
	}
	return NULL;
}

fpdec_err_t
fpdec_supf_validate_pair(const fpdec_supf_t *v3, fpdec_supf_t *v5)
{
	if (v3 == NULL || v5 == NULL || v3->variant != 3u || v5->variant != 5u) {
		return FPDEC_ERR_INVAL;
	}
	if (v3->arch_count != v5->arch_count) {
		return FPDEC_ERR_SUPF_MISMATCH;
	}
	for (size_t i = 0; i < v5->arch_count; i++) {
		const fpdec_supf_arch_t *a3 = fpdec_supf_find_arch_exact(v3, v5->archs[i].cpu_type, v5->archs[i].cpu_subtype);
		if (a3 == NULL || a3->page_count != v5->archs[i].page_count) {
			return FPDEC_ERR_SUPF_MISMATCH;
		}
		if (a3->has_sig_sha1 && v5->archs[i].has_sig_sha1 &&
		    memcmp(a3->sig_sha1, v5->archs[i].sig_sha1, 20u) != 0) {
			return FPDEC_ERR_SUPF_MISMATCH;
		}
		if (a3->has_sig_sha1 && !v5->archs[i].has_sig_sha1) {
			v5->archs[i].has_sig_sha1 = true;
			memcpy(v5->archs[i].sig_sha1, a3->sig_sha1, 20u);
		}
	}
	return FPDEC_OK;
}

static fpdec_err_t
parse_macho_slice(const uint8_t *buf, size_t len, uint64_t slice_off, uint64_t slice_sz,
    fpdec_slice_t *out)
{
	if (slice_off > (uint64_t)len || (uint64_t)len - slice_off < 32ULL ||
	    slice_sz < 32ULL || slice_sz > (uint64_t)len - slice_off) {
		return FPDEC_ERR_BOUNDS;
	}
	const uint8_t *hdr = buf + slice_off;
	uint32_t magic = rd_le32(hdr + 0);
	if (magic != MH_MAGIC_64) {
		return FPDEC_ERR_NOT_ARM64;
	}
	memset(out, 0, sizeof(*out));
	out->slice_offset = slice_off;
	out->slice_size = slice_sz;
	out->cpu_type = rd_le32(hdr + 4);
	out->cpu_subtype = rd_le32(hdr + 8);
	uint32_t ncmds = rd_le32(hdr + 16);
	uint32_t sizeofcmds = rd_le32(hdr + 20);
	if (ncmds > FPDEC_Y700_MAX_NCMDS || sizeofcmds > FPDEC_Y700_MAX_SIZEOFCMDS ||
	    32ULL + sizeofcmds > slice_sz) {
		return FPDEC_ERR_BOUNDS;
	}

	size_t off = 32u;
	bool seen_enc = false, seen_sig = false;
	for (uint32_t i = 0; i < ncmds; i++) {
		if (off + 8u > 32u + sizeofcmds) return FPDEC_ERR_FORMAT;
		uint32_t cmd = rd_le32(hdr + off);
		uint32_t cmdsize = rd_le32(hdr + off + 4);
		if (cmdsize < 8u || (cmdsize & 3u) != 0u || off + cmdsize > 32u + sizeofcmds) {
			return FPDEC_ERR_FORMAT;
		}
		if ((cmd == LC_ENCRYPTION_INFO64 && cmdsize >= 24u) ||
		    (cmd == LC_ENCRYPTION_INFO && cmdsize >= 20u)) {
			if (seen_enc) return FPDEC_ERR_FORMAT;
			seen_enc = true;
			out->cryptoff = rd_le32(hdr + off + 8);
			out->cryptsize = rd_le32(hdr + off + 12);
			out->cryptid = rd_le32(hdr + off + 16);
		} else if (cmd == LC_CODE_SIGNATURE && cmdsize >= 16u) {
			if (seen_sig) return FPDEC_ERR_FORMAT;
			seen_sig = true;
			out->sig_offset = rd_le32(hdr + off + 8);
			out->sig_size = rd_le32(hdr + off + 12);
		}
		off += cmdsize;
	}
	if (off != 32u + sizeofcmds) {
		return FPDEC_ERR_FORMAT;
	}
	if (out->cryptid != 0u) {
		if (out->cryptid != 1u) return FPDEC_ERR_FORMAT;
		if (out->cryptoff < 32u + sizeofcmds ||
		    ((slice_off + (uint64_t)out->cryptoff) & (FPDEC_Y700_PAGE_SIZE - 1u)) != 0u ||
		    out->cryptsize == 0u ||
		    (uint64_t)out->cryptoff > slice_sz ||
		    (uint64_t)out->cryptsize > slice_sz - (uint64_t)out->cryptoff) {
			return FPDEC_ERR_BOUNDS;
		}
		if (out->sig_size > 0u) {
			uint64_t c_start = out->cryptoff;
			uint64_t c_end = c_start + out->cryptsize;
			uint64_t s_start = out->sig_offset;
			uint64_t s_end = s_start + out->sig_size;
			if (s_end < s_start || s_end > slice_sz) return FPDEC_ERR_BOUNDS;
			if (c_start < s_end && s_start < c_end) return FPDEC_ERR_FORMAT;
		}
	}
	return FPDEC_OK;
}

fpdec_err_t
fpdec_parse_macho_buf(const uint8_t *buf, size_t len, fpdec_macho_t *out)
{
	if (buf == NULL || out == NULL || len < 32u) {
		return FPDEC_ERR_INVAL;
	}
	memset(out, 0, sizeof(*out));
	uint32_t magic_be = rd_be32(buf);
	uint32_t magic_le = rd_le32(buf);

	if (magic_le == MH_MAGIC_64) {
		fpdec_err_t rc = parse_macho_slice(buf, len, 0ULL, (uint64_t)len, &out->slices[0]);
		if (rc != FPDEC_OK) return rc;
		out->is_fat = false;
		out->slice_count = 1u;
		if (out->slices[0].cryptid != 0u) out->encrypted_count = 1u;
		return FPDEC_OK;
	}
	if (magic_be == FAT_MAGIC || magic_be == FAT_MAGIC_64) {
		bool is64 = (magic_be == FAT_MAGIC_64);
		uint32_t nfat = rd_be32(buf + 4);
		if (nfat == 0u || nfat > FPDEC_Y700_MAX_SLICES) return FPDEC_ERR_BOUNDS;
		size_t ent_sz = is64 ? 32u : 20u;
		uint64_t fat_hdr_end = 8ULL + (uint64_t)nfat * (uint64_t)ent_sz;
		if (fat_hdr_end > (uint64_t)len) return FPDEC_ERR_BOUNDS;
		uint64_t offs[FPDEC_Y700_MAX_SLICES];
		uint64_t szs[FPDEC_Y700_MAX_SLICES];
		for (uint32_t i = 0; i < nfat; i++) {
			const uint8_t *e = buf + 8u + i * ent_sz;
			offs[i] = is64 ? rd_be64(e + 8) : (uint64_t)rd_be32(e + 8);
			szs[i] = is64 ? rd_be64(e + 16) : (uint64_t)rd_be32(e + 12);
			if (offs[i] < fat_hdr_end || szs[i] == 0ULL ||
			    offs[i] > (uint64_t)len || szs[i] > (uint64_t)len - offs[i]) {
				return FPDEC_ERR_BOUNDS;
			}
			for (uint32_t j = 0; j < i; j++) {
				if (offs[i] < offs[j] + szs[j] && offs[j] < offs[i] + szs[i]) {
					return FPDEC_ERR_FORMAT;
				}
			}
		}
		out->is_fat = true;
		for (uint32_t i = 0; i < nfat; i++) {
			fpdec_slice_t sl;
			fpdec_err_t src = parse_macho_slice(buf, len, offs[i], szs[i], &sl);
			if (src == FPDEC_OK) {
				for (size_t k = 0; k < out->slice_count; k++) {
					if (out->slices[k].cpu_type == sl.cpu_type &&
					    out->slices[k].cpu_subtype == sl.cpu_subtype) {
						return FPDEC_ERR_FORMAT;
					}
				}
				out->slices[out->slice_count++] = sl;
				if (sl.cryptid != 0u) out->encrypted_count++;
			} else if (src != FPDEC_ERR_NOT_ARM64) {
				return src;
			}
		}
		return (out->slice_count > 0u) ? FPDEC_OK : FPDEC_ERR_NOT_ARM64;
	}
	return FPDEC_ERR_FORMAT;
}

static bool
bytes_all_zero(const uint8_t *p, size_t n)
{
	for (size_t i = 0; i < n; i++) {
		if (p[i] != 0u) return false;
	}
	return true;
}

fpdec_err_t
fpdec_verify_sig_binding(const uint8_t *macho_buf, size_t macho_len,
    const fpdec_slice_t *slice, const fpdec_supf_arch_t *arch)
{
	if (macho_buf == NULL || slice == NULL || arch == NULL) {
		return FPDEC_ERR_INVAL;
	}
	if (!arch->has_sig_sha1 || bytes_all_zero(arch->sig_sha1, 20u)) {
		return FPDEC_OK;
	}
	if (slice->sig_size == 0u || slice->sig_size > FPDEC_Y700_MAX_SIG_BYTES ||
	    slice->slice_offset > (uint64_t)macho_len ||
	    (uint64_t)slice->sig_offset > slice->slice_size ||
	    (uint64_t)slice->sig_size > slice->slice_size - (uint64_t)slice->sig_offset ||
	    (uint64_t)slice->sig_offset > (uint64_t)macho_len - slice->slice_offset ||
	    (uint64_t)slice->sig_size >
	        (uint64_t)macho_len - slice->slice_offset - (uint64_t)slice->sig_offset) {
		return FPDEC_ERR_SIG_BINDING;
	}
	uint8_t digest[20];
	fpdec_sha1(macho_buf + slice->slice_offset + slice->sig_offset, slice->sig_size, digest);
	int eq = memcmp(digest, arch->sig_sha1, 20);
	return (eq == 0) ? FPDEC_OK : FPDEC_ERR_SIG_BINDING;
}
