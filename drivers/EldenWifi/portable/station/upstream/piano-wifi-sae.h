/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * IEEE 802.11-2020 WPA3-SAE Dragonfly (IANA Group 19 / NIST P-256)
 * Hunting-and-Pecking (40 constant iterations) + Hash-to-Element (H2E / SSWU),
 * Anti-Clogging Token, Commit/Confirm scalar exchange, KCK/PMK/PMKID derivation.
 * Pure scalar C11; zero external EC libraries; zero FP/SIMD.
 */
#ifndef PIANO_WIFI_SAE_H
#define PIANO_WIFI_SAE_H

#include "piano-wifi-sae-ec.h"

#define PIANO_SAE_GROUP_P256          19u
#define PIANO_SAE_STATUS_SUCCESS      0u
#define PIANO_SAE_STATUS_ANTI_CLOG    76u
#define PIANO_SAE_STATUS_H2E          126u
#define PIANO_SAE_COMMIT_BODY_MIN     98u   /* 2B group + 32B scalar + 64B element */
#define PIANO_SAE_CONFIRM_BODY_LEN    34u   /* 2B send_confirm + 32B confirm_hash */
#define PIANO_SAE_HP_ITERATIONS       40u

enum {
  PIANO_SAE_RC_OK = 0,
  PIANO_SAE_RC_RETRY_TOKEN = 1,
  PIANO_SAE_RC_DONE = 2,
  PIANO_SAE_RC_BAD_KEY = -14,
  PIANO_SAE_RC_ERR = -1
};

#ifndef PIANO_SAE_CUSTOM_CRYPTO
#include <CommonCrypto/CommonHMAC.h>
#include <stdlib.h>
static inline void piano_sae_hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data, size_t data_len,
                                         uint8_t out[32])
{
  CCHmac(kCCHmacAlgSHA256, key, key_len, data, data_len, out);
}
static inline void piano_sae_random_bytes(uint8_t *buf, size_t len)
{
  arc4random_buf(buf, len);
}
#endif

static inline void piano_sae_wipe(void *p, size_t n)
{
  volatile uint8_t *v = (volatile uint8_t *)p;
  while (n--) *v++ = 0;
}

static inline uint16_t piano_sae_le16(const uint8_t *p)
{
  return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static inline void piano_sae_put_le16(uint8_t *p, uint16_t v)
{
  p[0] = (uint8_t)(v & 0xffu);
  p[1] = (uint8_t)((v >> 8) & 0xffu);
}

static inline bool piano_sae_ct_eq(const uint8_t *a, const uint8_t *b, size_t n)
{
  uint8_t diff = 0;
  for (size_t i = 0; i < n; i++) diff |= (uint8_t)(a[i] ^ b[i]);
  return diff == 0;
}

/* IEEE 802.11-2020 §12.7.1.7.2: KDF-SHA256-Length(K, label, context) */
static void piano_sae_kdf_sha256(const uint8_t *key, size_t key_len, const char *label, const uint8_t *ctx, size_t ctx_len,
                                 uint8_t *out, size_t out_len)
{
  size_t label_len = strlen(label);
  uint8_t buf[256];
  uint16_t bits = (uint16_t)(out_len * 8u);
  size_t done = 0;
  for (uint16_t iter = 1; done < out_len; iter++) {
    size_t n = 0;
    piano_sae_put_le16(buf + n, iter); n += 2;
    memcpy(buf + n, label, label_len); n += label_len;
    if (ctx_len) { memcpy(buf + n, ctx, ctx_len); n += ctx_len; }
    piano_sae_put_le16(buf + n, bits); n += 2;
    uint8_t digest[32];
    piano_sae_hmac_sha256(key, key_len, buf, n, digest);
    size_t take = out_len - done < 32 ? out_len - done : 32;
    memcpy(out + done, digest, take);
    done += take;
    piano_sae_wipe(digest, sizeof digest);
  }
  piano_sae_wipe(buf, sizeof buf);
}

/* RFC 5869 HKDF-Extract(salt, IKM) using SHA-256 */
static void piano_sae_hkdf_extract(const uint8_t *salt, size_t salt_len, const uint8_t *ikm, size_t ikm_len,
                                   uint8_t prk[32])
{
  uint8_t zero_salt[32] = { 0 };
  if (!salt || !salt_len) {
    salt = zero_salt;
    salt_len = sizeof zero_salt;
  }
  piano_sae_hmac_sha256(salt, salt_len, ikm, ikm_len, prk);
}

/* RFC 5869 HKDF-Expand(PRK, info, L) using SHA-256 (L <= 128) */
static void piano_sae_hkdf_expand(const uint8_t prk[32], const uint8_t *info, size_t info_len, uint8_t *okm, size_t okm_len)
{
  uint8_t prev[32];
  size_t prev_len = 0, done = 0;
  uint8_t buf[256];
  for (uint8_t ctr = 1; done < okm_len; ctr++) {
    size_t n = 0;
    if (prev_len) { memcpy(buf + n, prev, prev_len); n += prev_len; }
    if (info_len) { memcpy(buf + n, info, info_len); n += info_len; }
    buf[n++] = ctr;
    piano_sae_hmac_sha256(prk, 32, buf, n, prev);
    prev_len = 32;
    size_t take = okm_len - done < 32 ? okm_len - done : 32;
    memcpy(okm + done, prev, take);
    done += take;
  }
  piano_sae_wipe(prev, sizeof prev);
  piano_sae_wipe(buf, sizeof buf);
}

static void piano_sae_sort_macs(uint8_t out[12], const uint8_t a[6], const uint8_t b[6])
{
  if (memcmp(a, b, 6) >= 0) {
    memcpy(out, a, 6);
    memcpy(out + 6, b, 6);
  } else {
    memcpy(out, b, 6);
    memcpy(out + 6, a, 6);
  }
}

/* IEEE 802.11-2020 §12.4.4.2.2: Hunting-and-Pecking PWE (40 constant iterations). */
static bool piano_sae_derive_pwe_hp(p256_affine *pwe, const uint8_t addr1[6], const uint8_t addr2[6],
                                    const char *password, size_t password_len)
{
  if (!password || !password_len || password_len > 64) return false;
  uint8_t addrs[12];
  piano_sae_sort_macs(addrs, addr1, addr2);
  uint8_t msg[80];
  memcpy(msg, password, password_len);

  p256_u256 best_x = { { 0, 0, 0, 0 } }, best_y = { { 0, 0, 0, 0 } };
  uint64_t found = 0;
  for (uint8_t counter = 1; counter <= PIANO_SAE_HP_ITERATIONS; counter++) {
    msg[password_len] = counter;
    uint8_t pwd_seed[32], pwd_value[32];
    piano_sae_hmac_sha256(addrs, sizeof addrs, msg, password_len + 1, pwd_seed);
    piano_sae_kdf_sha256(pwd_seed, 32, "SAE Hunting and Pecking", P256_P_BE, 32, pwd_value, 32);
    p256_u256 x, rhs, y, neg_y;
    p256_u256_from_be(&x, pwd_value);
    uint64_t lt_p = p256_u256_lt_bit(&x, &P256_P);
    p256_compute_rhs(&rhs, &x);
    uint64_t is_sq = p256_fe_sqrt(&y, &rhs);
    p256_fe_neg(&neg_y, &y);
    uint64_t flip = (y.d[0] ^ (uint64_t)pwd_seed[31]) & 1ULL;
    p256_u256_cselect(&y, &y, &neg_y, flip);
    uint64_t valid = lt_p & is_sq;
    uint64_t take = valid & (1ULL ^ found);
    p256_u256_cselect(&best_x, &best_x, &x, take);
    p256_u256_cselect(&best_y, &best_y, &y, take);
    found |= valid;
    piano_sae_wipe(pwd_seed, sizeof pwd_seed);
    piano_sae_wipe(pwd_value, sizeof pwd_value);
  }
  piano_sae_wipe(msg, sizeof msg);
  pwe->x = best_x;
  pwe->y = best_y;
  pwe->infinity = (found == 0);
  return found != 0 && p256_point_is_on_curve(pwe);
}

/* IEEE 802.11-2020 §12.4.4.2.3: Hash-to-Element (H2E) PWE via SSWU on P-256. */
static bool piano_sae_derive_pwe_h2e(p256_affine *pwe, const uint8_t addr1[6], const uint8_t addr2[6],
                                     const uint8_t *ssid, size_t ssid_len, const char *password, size_t password_len)
{
  if (!ssid || !ssid_len || ssid_len > 32 || !password || !password_len || password_len > 64) return false;
  uint8_t pwd_seed[32], raw1[48], raw2[48];
  piano_sae_hkdf_extract(ssid, ssid_len, (const uint8_t *)password, password_len, pwd_seed);
  piano_sae_hkdf_expand(pwd_seed, (const uint8_t *)"SAE Hash to Element u1 P1", 25, raw1, sizeof raw1);
  piano_sae_hkdf_expand(pwd_seed, (const uint8_t *)"SAE Hash to Element u2 P2", 25, raw2, sizeof raw2);
  p256_u256 u1, u2;
  p256_reduce_be_mod(&u1, raw1, sizeof raw1, &P256_P);
  p256_reduce_be_mod(&u2, raw2, sizeof raw2, &P256_P);
  p256_affine p1, p2, pt;
  p256_map_to_curve_sswu(&p1, &u1);
  p256_map_to_curve_sswu(&p2, &u2);
  p256_point_add(&pt, &p1, &p2);

  uint8_t addrs[12], val_prk[32], val_raw[48];
  piano_sae_sort_macs(addrs, addr1, addr2);
  piano_sae_hkdf_extract(NULL, 0, addrs, sizeof addrs, val_prk);
  piano_sae_hkdf_expand(val_prk, (const uint8_t *)"SAE-H2E PWE", 11, val_raw, sizeof val_raw);

  p256_u256 one = { { 1, 0, 0, 0 } }, r_m1, val_sc;
  (void)p256_raw_sub(&r_m1, &P256_R, &one);
  p256_reduce_be_mod(&val_sc, val_raw, sizeof val_raw, &r_m1);
  (void)p256_raw_add(&val_sc, &val_sc, &one); /* 1 <= val_sc <= r - 1 */
  p256_point_mul(pwe, &pt, &val_sc);

  piano_sae_wipe(pwd_seed, sizeof pwd_seed);
  piano_sae_wipe(raw1, sizeof raw1);
  piano_sae_wipe(raw2, sizeof raw2);
  piano_sae_wipe(val_prk, sizeof val_prk);
  piano_sae_wipe(val_raw, sizeof val_raw);
  piano_sae_wipe(&pt, sizeof pt);
  return p256_point_is_on_curve(pwe);
}

struct piano_sae_ctx {
  uint32_t generation;
  bool active;
  bool h2e;
  bool commit_ready;
  bool key_ready;
  bool confirmed;
  uint16_t send_confirm;
  p256_affine pwe;
  p256_u256 rand_val;
  p256_u256 mask_val;
  p256_u256 own_scalar;
  p256_affine own_elem;
  p256_u256 peer_scalar;
  p256_affine peer_elem;
  uint8_t kck[32];
  uint8_t pmk[32];
  uint8_t pmkid[16];
};

static inline void piano_sae_reset(struct piano_sae_ctx *ctx)
{
  piano_sae_wipe(ctx, sizeof *ctx);
}

static bool piano_sae_rand_scalar(p256_u256 *out)
{
  for (int tries = 0; tries < 64; tries++) {
    uint8_t buf[32];
    piano_sae_random_bytes(buf, sizeof buf);
    p256_u256_from_be(out, buf);
    piano_sae_wipe(buf, sizeof buf);
    if (p256_sc_in_range_1(out)) return true;
  }
  return false;
}

static bool piano_sae_init(struct piano_sae_ctx *ctx, uint32_t generation, bool h2e,
                           const uint8_t own[6], const uint8_t bssid[6],
                           const uint8_t *ssid, size_t ssid_len, const char *password, size_t password_len)
{
  piano_sae_reset(ctx);
  ctx->generation = generation;
  ctx->h2e = h2e;
  bool ok = h2e ? piano_sae_derive_pwe_h2e(&ctx->pwe, own, bssid, ssid, ssid_len, password, password_len)
                : piano_sae_derive_pwe_hp(&ctx->pwe, own, bssid, password, password_len);
  if (!ok) {
    piano_sae_reset(ctx);
    return false;
  }
  ctx->active = true;
  return true;
}

static int piano_sae_build_commit(struct piano_sae_ctx *ctx, uint8_t *out, size_t cap, size_t *out_len,
                                  uint16_t *auth_status_out, const uint8_t *token, size_t token_len)
{
  if (!ctx->active) return PIANO_SAE_RC_ERR;
  if (!ctx->commit_ready) {
    for (int tries = 0; tries < 32; tries++) {
      if (!piano_sae_rand_scalar(&ctx->rand_val) || !piano_sae_rand_scalar(&ctx->mask_val))
        return PIANO_SAE_RC_ERR;
      p256_sc_add(&ctx->own_scalar, &ctx->rand_val, &ctx->mask_val);
      if (!p256_sc_in_range_2(&ctx->own_scalar)) continue;
      p256_affine mpwe;
      p256_point_mul(&mpwe, &ctx->pwe, &ctx->mask_val);
      if (mpwe.infinity) continue;
      p256_point_neg(&ctx->own_elem, &mpwe);
      if (p256_point_is_on_curve(&ctx->own_elem)) {
        ctx->commit_ready = true;
        break;
      }
    }
    if (!ctx->commit_ready) return PIANO_SAE_RC_ERR;
  }
  size_t need = PIANO_SAE_COMMIT_BODY_MIN + token_len;
  if (!out || cap < need) return PIANO_SAE_RC_ERR;
  size_t at = 0;
  piano_sae_put_le16(out + at, (uint16_t)PIANO_SAE_GROUP_P256); at += 2;
  if (token_len && token) { memcpy(out + at, token, token_len); at += token_len; }
  p256_u256_to_be(out + at, &ctx->own_scalar); at += 32;
  p256_u256_to_be(out + at, &ctx->own_elem.x); at += 32;
  p256_u256_to_be(out + at, &ctx->own_elem.y); at += 32;
  *out_len = at;
  if (auth_status_out) *auth_status_out = ctx->h2e ? PIANO_SAE_STATUS_H2E : PIANO_SAE_STATUS_SUCCESS;
  return PIANO_SAE_RC_OK;
}

static int piano_sae_process_commit(struct piano_sae_ctx *ctx, uint16_t status, const uint8_t *body, size_t body_len,
                                    uint8_t *token_out, size_t token_cap, size_t *token_len_out)
{
  if (!ctx->active || !ctx->commit_ready || !body || body_len < 2) return PIANO_SAE_RC_ERR;
  uint16_t group = piano_sae_le16(body);
  if (group != PIANO_SAE_GROUP_P256) return PIANO_SAE_RC_ERR;
  if (status == PIANO_SAE_STATUS_ANTI_CLOG) {
    size_t tlen = body_len - 2;
    if (!tlen || !token_out || tlen > token_cap) return PIANO_SAE_RC_ERR;
    memcpy(token_out, body + 2, tlen);
    if (token_len_out) *token_len_out = tlen;
    return PIANO_SAE_RC_RETRY_TOKEN;
  }
  if (ctx->h2e ? (status != PIANO_SAE_STATUS_H2E) : (status != PIANO_SAE_STATUS_SUCCESS)) return PIANO_SAE_RC_ERR;
  if (body_len < PIANO_SAE_COMMIT_BODY_MIN) return PIANO_SAE_RC_ERR;

  p256_u256_from_be(&ctx->peer_scalar, body + 2);
  p256_u256_from_be(&ctx->peer_elem.x, body + 34);
  p256_u256_from_be(&ctx->peer_elem.y, body + 66);
  ctx->peer_elem.infinity = false;
  if (!p256_sc_in_range_2(&ctx->peer_scalar) || !p256_point_is_on_curve(&ctx->peer_elem)) return PIANO_SAE_RC_ERR;

  /* Reflection attack check */
  if (p256_u256_eq_bit(&ctx->peer_scalar, &ctx->own_scalar) &&
      p256_u256_eq_bit(&ctx->peer_elem.x, &ctx->own_elem.x) &&
      p256_u256_eq_bit(&ctx->peer_elem.y, &ctx->own_elem.y))
    return PIANO_SAE_RC_ERR;

  /* K = x(rand * (peer_scalar * PWE + peer_element)) */
  p256_affine spwe, sum_pt, k_pt;
  p256_point_mul(&spwe, &ctx->pwe, &ctx->peer_scalar);
  p256_point_add(&sum_pt, &spwe, &ctx->peer_elem);
  p256_point_mul(&k_pt, &sum_pt, &ctx->rand_val);
  if (k_pt.infinity) return PIANO_SAE_RC_ERR;

  uint8_t k_be[32], keyseed[32], sum_be[32], kck_pmk[64];
  p256_u256_to_be(k_be, &k_pt.x);
  piano_sae_hkdf_extract(NULL, 0, k_be, sizeof k_be, keyseed);
  p256_u256 scalar_sum;
  p256_sc_add(&scalar_sum, &ctx->own_scalar, &ctx->peer_scalar);
  p256_u256_to_be(sum_be, &scalar_sum);
  piano_sae_kdf_sha256(keyseed, sizeof keyseed, "SAE KCK and PMK", sum_be, sizeof sum_be, kck_pmk, sizeof kck_pmk);
  memcpy(ctx->kck, kck_pmk, 32);
  memcpy(ctx->pmk, kck_pmk + 32, 32);
  memcpy(ctx->pmkid, sum_be, 16);
  ctx->key_ready = true;

  piano_sae_wipe(k_be, sizeof k_be);
  piano_sae_wipe(keyseed, sizeof keyseed);
  piano_sae_wipe(kck_pmk, sizeof kck_pmk);
  piano_sae_wipe(&ctx->rand_val, sizeof ctx->rand_val);
  piano_sae_wipe(&ctx->mask_val, sizeof ctx->mask_val);
  return PIANO_SAE_RC_OK;
}

static void piano_sae_compute_confirm(const uint8_t kck[32], uint16_t send_confirm,
                                      const p256_u256 *s1, const p256_affine *e1,
                                      const p256_u256 *s2, const p256_affine *e2,
                                      uint8_t out[32])
{
  uint8_t msg[2 + 32 + 64 + 32 + 64];
  size_t at = 0;
  piano_sae_put_le16(msg + at, send_confirm); at += 2;
  p256_u256_to_be(msg + at, s1); at += 32;
  p256_u256_to_be(msg + at, &e1->x); at += 32;
  p256_u256_to_be(msg + at, &e1->y); at += 32;
  p256_u256_to_be(msg + at, s2); at += 32;
  p256_u256_to_be(msg + at, &e2->x); at += 32;
  p256_u256_to_be(msg + at, &e2->y); at += 32;
  piano_sae_hmac_sha256(kck, 32, msg, at, out);
  piano_sae_wipe(msg, sizeof msg);
}

static int piano_sae_build_confirm(struct piano_sae_ctx *ctx, uint8_t *out, size_t cap, size_t *out_len)
{
  if (!ctx->active || !ctx->key_ready || !out || cap < PIANO_SAE_CONFIRM_BODY_LEN) return PIANO_SAE_RC_ERR;
  if (ctx->send_confirm < 0xffffu) ctx->send_confirm++;
  piano_sae_put_le16(out, ctx->send_confirm);
  piano_sae_compute_confirm(ctx->kck, ctx->send_confirm, &ctx->own_scalar, &ctx->own_elem,
                            &ctx->peer_scalar, &ctx->peer_elem, out + 2);
  *out_len = PIANO_SAE_CONFIRM_BODY_LEN;
  return PIANO_SAE_RC_OK;
}

static int piano_sae_verify_confirm(struct piano_sae_ctx *ctx, uint16_t status, const uint8_t *body, size_t body_len)
{
  if (!ctx->active || !ctx->key_ready) return PIANO_SAE_RC_ERR;
  if (status != PIANO_SAE_STATUS_SUCCESS || !body || body_len < PIANO_SAE_CONFIRM_BODY_LEN)
    return PIANO_SAE_RC_BAD_KEY;
  uint16_t peer_sc = piano_sae_le16(body);
  uint8_t expected[32];
  piano_sae_compute_confirm(ctx->kck, peer_sc, &ctx->peer_scalar, &ctx->peer_elem,
                            &ctx->own_scalar, &ctx->own_elem, expected);
  bool match = piano_sae_ct_eq(expected, body + 2, 32);
  piano_sae_wipe(expected, sizeof expected);
  if (!match) return PIANO_SAE_RC_BAD_KEY;
  ctx->confirmed = true;
  return PIANO_SAE_RC_DONE;
}

#endif /* PIANO_WIFI_SAE_H */
