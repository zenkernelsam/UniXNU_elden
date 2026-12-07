/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Pure-scalar C11 NIST P-256 (IANA Group 19) finite-field, scalar, and
 * constant-time elliptic-curve primitives for PianoWifi WPA3-SAE Dragonfly.
 * Zero external crypto libraries, zero FP/SIMD, zero secret-dependent branches.
 */
#ifndef PIANO_WIFI_SAE_EC_H
#define PIANO_WIFI_SAE_EC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct {
  uint64_t d[4]; /* little-endian limbs: d[0] = LSB, d[3] = MSB */
} p256_u256;

typedef struct {
  p256_u256 x;
  p256_u256 y;
  bool infinity;
} p256_affine;

typedef struct {
  p256_u256 x;
  p256_u256 y;
  p256_u256 z;
} p256_jac;

/* NIST P-256 prime p = 2^256 - 2^224 + 2^192 + 2^96 - 1 */
static const p256_u256 P256_P = {
  { 0xffffffffffffffffULL, 0x00000000ffffffffULL, 0x0000000000000000ULL, 0xffffffff00000001ULL }
};

/* NIST P-256 group order r */
static const p256_u256 P256_R = {
  { 0xf3b9cac2fc632551ULL, 0xbce6faada7179e84ULL, 0xffffffffffffffffULL, 0xffffffff00000000ULL }
};

/* Curve parameter b (a = -3 mod p) */
static const p256_u256 P256_B = {
  { 0x3bce3c3e27d2604bULL, 0x651d06b0cc53b0f6ULL, 0xb3ebbd55769886bcULL, 0x5ac635d8aa3a93e7ULL }
};

/* Generator G = (Gx, Gy) */
static const p256_u256 P256_GX = {
  { 0xf4a13945d898c296ULL, 0x77037d812deb33a0ULL, 0xf8bce6e563a440f2ULL, 0x6b17d1f2e12c4247ULL }
};

static const p256_u256 P256_GY = {
  { 0xcbb6406837bf51f5ULL, 0x2bce33576b315eceULL, 0x8ee7eb4a7c0f9e16ULL, 0x4fe342e2fe1a7f9bULL }
};

static const uint8_t P256_P_BE[32] = {
  0xff, 0xff, 0xff, 0xff, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
  0x00, 0x00, 0x00, 0x00, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff
};

static inline uint64_t p256_ct_is_nonzero_u64(uint64_t x)
{
  return (x | (0ULL - x)) >> 63;
}

static inline uint64_t p256_ct_mask_from_bit(uint64_t bit)
{
  return 0ULL - (bit & 1ULL);
}

static inline uint64_t p256_u256_is_zero_bit(const p256_u256 *a)
{
  uint64_t acc = a->d[0] | a->d[1] | a->d[2] | a->d[3];
  return 1ULL ^ p256_ct_is_nonzero_u64(acc);
}

static inline uint64_t p256_u256_eq_bit(const p256_u256 *a, const p256_u256 *b)
{
  uint64_t diff = (a->d[0] ^ b->d[0]) | (a->d[1] ^ b->d[1]) | (a->d[2] ^ b->d[2]) | (a->d[3] ^ b->d[3]);
  return 1ULL ^ p256_ct_is_nonzero_u64(diff);
}

static inline void p256_u256_cselect(p256_u256 *out, const p256_u256 *a, const p256_u256 *b, uint64_t take_b)
{
  uint64_t mask = p256_ct_mask_from_bit(take_b);
  for (int i = 0; i < 4; i++) out->d[i] = (a->d[i] & ~mask) | (b->d[i] & mask);
}

static inline void p256_u256_cswap(p256_u256 *a, p256_u256 *b, uint64_t swap)
{
  uint64_t mask = p256_ct_mask_from_bit(swap);
  for (int i = 0; i < 4; i++) {
    uint64_t t = mask & (a->d[i] ^ b->d[i]);
    a->d[i] ^= t;
    b->d[i] ^= t;
  }
}

static inline void p256_u256_from_be(p256_u256 *out, const uint8_t in[32])
{
  for (int i = 0; i < 4; i++) {
    const uint8_t *p = in + (3 - i) * 8;
    out->d[i] = ((uint64_t)p[0] << 56) | ((uint64_t)p[1] << 48) | ((uint64_t)p[2] << 40) | ((uint64_t)p[3] << 32) |
                ((uint64_t)p[4] << 24) | ((uint64_t)p[5] << 16) | ((uint64_t)p[6] << 8) | (uint64_t)p[7];
  }
}

static inline void p256_u256_to_be(uint8_t out[32], const p256_u256 *in)
{
  for (int i = 0; i < 4; i++) {
    uint64_t v = in->d[3 - i];
    uint8_t *p = out + i * 8;
    p[0] = (uint8_t)(v >> 56);
    p[1] = (uint8_t)(v >> 48);
    p[2] = (uint8_t)(v >> 40);
    p[3] = (uint8_t)(v >> 32);
    p[4] = (uint8_t)(v >> 24);
    p[5] = (uint8_t)(v >> 16);
    p[6] = (uint8_t)(v >> 8);
    p[7] = (uint8_t)v;
  }
}

/* Constant-time raw add: out = a + b, returns carry bit (0 or 1). */
static inline uint64_t p256_raw_add(p256_u256 *out, const p256_u256 *a, const p256_u256 *b)
{
  unsigned __int128 c = 0;
  for (int i = 0; i < 4; i++) {
    c += (unsigned __int128)a->d[i] + (unsigned __int128)b->d[i];
    out->d[i] = (uint64_t)c;
    c >>= 64;
  }
  return (uint64_t)c;
}

/* Constant-time raw sub: out = a - b, returns borrow bit (0 or 1). */
static inline uint64_t p256_raw_sub(p256_u256 *out, const p256_u256 *a, const p256_u256 *b)
{
  unsigned __int128 borrow = 0;
  for (int i = 0; i < 4; i++) {
    unsigned __int128 ai = (unsigned __int128)a->d[i];
    unsigned __int128 bi = (unsigned __int128)b->d[i] + borrow;
    out->d[i] = (uint64_t)(ai - bi);
    borrow = (ai < bi) ? 1 : 0;
  }
  return (uint64_t)borrow;
}

/* Returns 1 if a < b, 0 if a >= b (constant-time). */
static inline uint64_t p256_u256_lt_bit(const p256_u256 *a, const p256_u256 *b)
{
  p256_u256 tmp;
  return p256_raw_sub(&tmp, a, b);
}

/* Field arithmetic modulo P256_P */
static inline void p256_fe_add(p256_u256 *out, const p256_u256 *a, const p256_u256 *b)
{
  p256_u256 sum, reduced;
  uint64_t carry = p256_raw_add(&sum, a, b);
  uint64_t borrow = p256_raw_sub(&reduced, &sum, &P256_P);
  uint64_t use_reduced = carry | (1ULL ^ borrow);
  p256_u256_cselect(out, &sum, &reduced, use_reduced);
}

static inline void p256_fe_sub(p256_u256 *out, const p256_u256 *a, const p256_u256 *b)
{
  p256_u256 diff, fixed;
  uint64_t borrow = p256_raw_sub(&diff, a, b);
  (void)p256_raw_add(&fixed, &diff, &P256_P);
  p256_u256_cselect(out, &diff, &fixed, borrow);
}

static inline void p256_fe_neg(p256_u256 *out, const p256_u256 *a)
{
  p256_u256 zero = { { 0, 0, 0, 0 } };
  p256_fe_sub(out, &zero, a);
}

/* NIST P-256 Solinas reduction of a 512-bit product (8x 64-bit limbs) mod P256_P. */
static void p256_fe_reduce512(p256_u256 *out, const uint64_t t[8])
{
  uint32_t c[16];
  for (int i = 0; i < 8; i++) {
    c[2 * i] = (uint32_t)t[i];
    c[2 * i + 1] = (uint32_t)(t[i] >> 32);
  }
  int64_t acc[8];
  acc[0] = (int64_t)c[0] + (int64_t)c[8] + (int64_t)c[9] - (int64_t)c[11] - (int64_t)c[12] - (int64_t)c[13] - (int64_t)c[14];
  acc[1] = (int64_t)c[1] + (int64_t)c[9] + (int64_t)c[10] - (int64_t)c[12] - (int64_t)c[13] - (int64_t)c[14] - (int64_t)c[15];
  acc[2] = (int64_t)c[2] + (int64_t)c[10] + (int64_t)c[11] - (int64_t)c[13] - (int64_t)c[14] - (int64_t)c[15];
  acc[3] = (int64_t)c[3] + 2 * (int64_t)c[11] + 2 * (int64_t)c[12] + (int64_t)c[13] - (int64_t)c[15] - (int64_t)c[8] - (int64_t)c[9];
  acc[4] = (int64_t)c[4] + 2 * (int64_t)c[12] + 2 * (int64_t)c[13] + (int64_t)c[14] - (int64_t)c[9] - (int64_t)c[10];
  acc[5] = (int64_t)c[5] + 2 * (int64_t)c[13] + 2 * (int64_t)c[14] + (int64_t)c[15] - (int64_t)c[10] - (int64_t)c[11];
  acc[6] = (int64_t)c[6] + 2 * (int64_t)c[14] + 2 * (int64_t)c[15] + (int64_t)c[14] + (int64_t)c[13] - (int64_t)c[8] - (int64_t)c[9];
  acc[7] = (int64_t)c[7] + 2 * (int64_t)c[15] + (int64_t)c[15] + (int64_t)c[8] - (int64_t)c[10] - (int64_t)c[11] - (int64_t)c[12] - (int64_t)c[13];

  /* Propagate signed carries across 32-bit limbs */
  int64_t carry = 0;
  uint32_t w[8];
  for (int i = 0; i < 8; i++) {
    int64_t v = acc[i] + carry;
    w[i] = (uint32_t)(v & 0xffffffffLL);
    carry = v >> 32;
  }
  /* Fold final carry using 2^256 == 2^224 - 2^192 - 2^96 + 1 (mod p) */
  for (int pass = 0; pass < 2; pass++) {
    int64_t k = carry;
    int64_t t0 = (int64_t)w[0] + k;
    w[0] = (uint32_t)(t0 & 0xffffffffLL);
    int64_t cr = t0 >> 32;

    int64_t t1 = (int64_t)w[1] + cr;
    w[1] = (uint32_t)(t1 & 0xffffffffLL);
    cr = t1 >> 32;

    int64_t t2 = (int64_t)w[2] + cr;
    w[2] = (uint32_t)(t2 & 0xffffffffLL);
    cr = t2 >> 32;

    int64_t t3 = (int64_t)w[3] - k + cr;
    w[3] = (uint32_t)(t3 & 0xffffffffLL);
    cr = t3 >> 32;

    int64_t t4 = (int64_t)w[4] + cr;
    w[4] = (uint32_t)(t4 & 0xffffffffLL);
    cr = t4 >> 32;

    int64_t t5 = (int64_t)w[5] + cr;
    w[5] = (uint32_t)(t5 & 0xffffffffLL);
    cr = t5 >> 32;

    int64_t t6 = (int64_t)w[6] - k + cr;
    w[6] = (uint32_t)(t6 & 0xffffffffLL);
    cr = t6 >> 32;

    int64_t t7 = (int64_t)w[7] + k + cr;
    w[7] = (uint32_t)(t7 & 0xffffffffLL);
    carry = t7 >> 32;
  }

  p256_u256 res;
  for (int i = 0; i < 4; i++) {
    res.d[i] = (uint64_t)w[2 * i] | ((uint64_t)w[2 * i + 1] << 32);
  }
  /* Final constant-time normalization */
  p256_u256 plus_p, minus_p;
  (void)p256_raw_add(&plus_p, &res, &P256_P);
  uint64_t neg = (uint64_t)(carry < 0 ? 1 : 0);
  p256_u256_cselect(&res, &res, &plus_p, neg);
  uint64_t pos = (uint64_t)(carry > 0 ? 1 : 0);
  uint64_t borrow = p256_raw_sub(&minus_p, &res, &P256_P);
  p256_u256_cselect(&res, &res, &minus_p, pos | (1ULL ^ borrow));
  borrow = p256_raw_sub(&minus_p, &res, &P256_P);
  p256_u256_cselect(out, &res, &minus_p, 1ULL ^ borrow);
}

static void p256_fe_mul(p256_u256 *out, const p256_u256 *a, const p256_u256 *b)
{
  uint64_t prod[8] = { 0 };
  for (int i = 0; i < 4; i++) {
    unsigned __int128 carry = 0;
    for (int j = 0; j < 4; j++) {
      unsigned __int128 v = (unsigned __int128)a->d[i] * (unsigned __int128)b->d[j] +
                            (unsigned __int128)prod[i + j] + carry;
      prod[i + j] = (uint64_t)v;
      carry = v >> 64;
    }
    prod[i + 4] = (uint64_t)carry;
  }
  p256_fe_reduce512(out, prod);
}

static inline void p256_fe_sqr(p256_u256 *out, const p256_u256 *a)
{
  p256_fe_mul(out, a, a);
}

/* Constant-time field exponentiation: out = base^exp mod P256_P */
static void p256_fe_pow(p256_u256 *out, const p256_u256 *base, const p256_u256 *exp)
{
  p256_u256 acc = { { 1, 0, 0, 0 } };
  p256_u256 cur = *base;
  for (int limb = 0; limb < 4; limb++) {
    for (int bit = 0; bit < 64; bit++) {
      p256_u256 prod;
      p256_fe_mul(&prod, &acc, &cur);
      uint64_t take = (exp->d[limb] >> bit) & 1ULL;
      p256_u256_cselect(&acc, &acc, &prod, take);
      p256_fe_sqr(&cur, &cur);
    }
  }
  *out = acc;
}

/* Constant-time modular inverse: a^(p-2) mod p (returns 0 for a == 0) */
static void p256_fe_inv(p256_u256 *out, const p256_u256 *a)
{
  static const p256_u256 exp = {
    { 0xfffffffffffffffdULL, 0x00000000ffffffffULL, 0x0000000000000000ULL, 0xffffffff00000001ULL }
  };
  p256_fe_pow(out, a, &exp);
}

/* Constant-time square root mod p: a^((p+1)/4) mod p (valid when p == 3 mod 4).
 * Returns 1 if a is a quadratic residue (including 0), 0 otherwise. */
static uint64_t p256_fe_sqrt(p256_u256 *out, const p256_u256 *a)
{
  static const p256_u256 exp = {
    { 0x0000000000000000ULL, 0x0000000040000000ULL, 0x4000000000000000ULL, 0x3fffffffc0000000ULL }
  };
  p256_u256 r, sq;
  p256_fe_pow(&r, a, &exp);
  p256_fe_sqr(&sq, &r);
  *out = r;
  return p256_u256_eq_bit(&sq, a);
}

/* Reduce an arbitrary big-endian byte string modulo m (constant-time bit shift-sub). */
static void p256_reduce_be_mod(p256_u256 *out, const uint8_t *in, size_t in_len, const p256_u256 *m)
{
  p256_u256 r = { { 0, 0, 0, 0 } };
  for (size_t i = 0; i < in_len; i++) {
    uint8_t byte = in[i];
    for (int bit = 7; bit >= 0; bit--) {
      uint64_t carry = r.d[3] >> 63;
      r.d[3] = (r.d[3] << 1) | (r.d[2] >> 63);
      r.d[2] = (r.d[2] << 1) | (r.d[1] >> 63);
      r.d[1] = (r.d[1] << 1) | (r.d[0] >> 63);
      r.d[0] = (r.d[0] << 1) | ((uint64_t)(byte >> bit) & 1ULL);
      p256_u256 sub;
      uint64_t borrow = p256_raw_sub(&sub, &r, m);
      p256_u256_cselect(&r, &r, &sub, carry | (1ULL ^ borrow));
    }
  }
  *out = r;
}

/* Scalar arithmetic modulo P256_R */
static inline void p256_sc_add(p256_u256 *out, const p256_u256 *a, const p256_u256 *b)
{
  p256_u256 sum, reduced;
  uint64_t carry = p256_raw_add(&sum, a, b);
  uint64_t borrow = p256_raw_sub(&reduced, &sum, &P256_R);
  p256_u256_cselect(out, &sum, &reduced, carry | (1ULL ^ borrow));
}

/* Check 1 <= a < P256_R */
static inline bool p256_sc_in_range_1(const p256_u256 *a)
{
  return !p256_u256_is_zero_bit(a) && p256_u256_lt_bit(a, &P256_R);
}

/* Check 2 <= a < P256_R (IEEE 802.11 SAE peer scalar validation) */
static inline bool p256_sc_in_range_2(const p256_u256 *a)
{
  p256_u256 two = { { 2, 0, 0, 0 } };
  return !p256_u256_lt_bit(a, &two) && p256_u256_lt_bit(a, &P256_R);
}

/* -------------------------------------------------------------------------
 * Elliptic Curve Operations on NIST P-256 (y^2 = x^3 - 3x + b mod p)
 * ------------------------------------------------------------------------- */

static inline void p256_jac_cselect(p256_jac *out, const p256_jac *a, const p256_jac *b, uint64_t take_b)
{
  p256_u256_cselect(&out->x, &a->x, &b->x, take_b);
  p256_u256_cselect(&out->y, &a->y, &b->y, take_b);
  p256_u256_cselect(&out->z, &a->z, &b->z, take_b);
}

static inline void p256_jac_cswap(p256_jac *a, p256_jac *b, uint64_t swap)
{
  p256_u256_cswap(&a->x, &b->x, swap);
  p256_u256_cswap(&a->y, &b->y, swap);
  p256_u256_cswap(&a->z, &b->z, swap);
}

static void p256_compute_rhs(p256_u256 *rhs, const p256_u256 *x)
{
  p256_u256 x2, x3, three_x, t;
  p256_fe_sqr(&x2, x);
  p256_fe_mul(&x3, &x2, x);
  p256_fe_add(&t, x, x);
  p256_fe_add(&three_x, &t, x);
  p256_fe_sub(&t, &x3, &three_x);
  p256_fe_add(rhs, &t, &P256_B);
}

static bool p256_point_is_on_curve(const p256_affine *p)
{
  if (p->infinity) return false;
  if (!p256_u256_lt_bit(&p->x, &P256_P) || !p256_u256_lt_bit(&p->y, &P256_P)) return false;
  p256_u256 y2, rhs;
  p256_fe_sqr(&y2, &p->y);
  p256_compute_rhs(&rhs, &p->x);
  return p256_u256_eq_bit(&y2, &rhs) != 0;
}

static inline void p256_point_neg(p256_affine *out, const p256_affine *p)
{
  out->x = p->x;
  p256_fe_neg(&out->y, &p->y);
  out->infinity = p->infinity;
}

static void p256_affine_to_jac(p256_jac *out, const p256_affine *p)
{
  p256_u256 zero = { { 0, 0, 0, 0 } };
  p256_u256 one = { { 1, 0, 0, 0 } };
  uint64_t inf = p->infinity ? 1ULL : 0ULL;
  p256_u256_cselect(&out->x, &p->x, &zero, inf);
  p256_u256_cselect(&out->y, &p->y, &one, inf);
  p256_u256_cselect(&out->z, &one, &zero, inf);
}

static void p256_jac_to_affine(p256_affine *out, const p256_jac *p)
{
  if (p256_u256_is_zero_bit(&p->z)) {
    memset(out, 0, sizeof *out);
    out->infinity = true;
    return;
  }
  p256_u256 zinv, zinv2, zinv3;
  p256_fe_inv(&zinv, &p->z);
  p256_fe_sqr(&zinv2, &zinv);
  p256_fe_mul(&zinv3, &zinv2, &zinv);
  p256_fe_mul(&out->x, &p->x, &zinv2);
  p256_fe_mul(&out->y, &p->y, &zinv3);
  out->infinity = false;
}

/* Constant-time Jacobian doubling for a = -3 */
static void p256_jac_double(p256_jac *out, const p256_jac *p)
{
  p256_u256 delta, gamma, beta, alpha, t1, t2, x3, y3, z3;
  p256_fe_sqr(&delta, &p->z);
  p256_fe_sqr(&gamma, &p->y);
  p256_fe_mul(&beta, &p->x, &gamma);
  p256_fe_sub(&t1, &p->x, &delta);
  p256_fe_add(&t2, &p->x, &delta);
  p256_fe_mul(&alpha, &t1, &t2);
  p256_fe_add(&t1, &alpha, &alpha);
  p256_fe_add(&alpha, &t1, &alpha); /* alpha = 3*(X - Z^2)*(X + Z^2) */

  p256_fe_sqr(&x3, &alpha);
  p256_fe_add(&t1, &beta, &beta);
  p256_fe_add(&t1, &t1, &t1);       /* 4*beta */
  p256_fe_add(&t2, &t1, &t1);       /* 8*beta */
  p256_fe_sub(&x3, &x3, &t2);       /* X3 = alpha^2 - 8*beta */

  p256_fe_add(&z3, &p->y, &p->z);
  p256_fe_sqr(&z3, &z3);
  p256_fe_sub(&z3, &z3, &gamma);
  p256_fe_sub(&z3, &z3, &delta);    /* Z3 = (Y + Z)^2 - Y^2 - Z^2 = 2*Y*Z */

  p256_fe_sub(&t2, &t1, &x3);       /* 4*beta - X3 */
  p256_fe_mul(&y3, &alpha, &t2);
  p256_fe_sqr(&t1, &gamma);         /* Y^4 */
  p256_fe_add(&t1, &t1, &t1);       /* 2*Y^4 */
  p256_fe_add(&t1, &t1, &t1);       /* 4*Y^4 */
  p256_fe_add(&t1, &t1, &t1);       /* 8*Y^4 */
  p256_fe_sub(&y3, &y3, &t1);

  p256_jac inf = { { { 0, 0, 0, 0 } }, { { 1, 0, 0, 0 } }, { { 0, 0, 0, 0 } } };
  p256_jac res = { x3, y3, z3 };
  uint64_t is_inf = p256_u256_is_zero_bit(&p->z) | p256_u256_is_zero_bit(&p->y);
  p256_jac_cselect(out, &res, &inf, is_inf);
}

/* Complete constant-time Jacobian addition (handles infinity, P == Q, P == -Q). */
static void p256_jac_add(p256_jac *out, const p256_jac *p, const p256_jac *q)
{
  uint64_t p_inf = p256_u256_is_zero_bit(&p->z);
  uint64_t q_inf = p256_u256_is_zero_bit(&q->z);

  p256_u256 z1z1, z2z2, u1, u2, s1, s2, h, i_val, j, r, v, t1, t2;
  p256_fe_sqr(&z1z1, &p->z);
  p256_fe_sqr(&z2z2, &q->z);
  p256_fe_mul(&u1, &p->x, &z2z2);
  p256_fe_mul(&u2, &q->x, &z1z1);
  p256_fe_mul(&t1, &q->z, &z2z2);
  p256_fe_mul(&s1, &p->y, &t1);
  p256_fe_mul(&t2, &p->z, &z1z1);
  p256_fe_mul(&s2, &q->y, &t2);

  p256_fe_sub(&h, &u2, &u1);
  p256_fe_sub(&r, &s2, &s1);
  uint64_t h_zero = p256_u256_is_zero_bit(&h);
  uint64_t r_zero = p256_u256_is_zero_bit(&r);

  p256_fe_add(&i_val, &h, &h);
  p256_fe_sqr(&i_val, &i_val);      /* (2*H)^2 */
  p256_fe_mul(&j, &h, &i_val);      /* H * I */
  p256_fe_add(&r, &r, &r);          /* 2*(S2 - S1) */
  p256_fe_mul(&v, &u1, &i_val);     /* U1 * I */

  p256_jac add_res;
  p256_fe_sqr(&add_res.x, &r);
  p256_fe_sub(&add_res.x, &add_res.x, &j);
  p256_fe_add(&t1, &v, &v);
  p256_fe_sub(&add_res.x, &add_res.x, &t1);

  p256_fe_sub(&t1, &v, &add_res.x);
  p256_fe_mul(&add_res.y, &r, &t1);
  p256_fe_mul(&t2, &s1, &j);
  p256_fe_add(&t2, &t2, &t2);
  p256_fe_sub(&add_res.y, &add_res.y, &t2);

  p256_fe_add(&t1, &p->z, &q->z);
  p256_fe_sqr(&t1, &t1);
  p256_fe_sub(&t1, &t1, &z1z1);
  p256_fe_sub(&t1, &t1, &z2z2);
  p256_fe_mul(&add_res.z, &t1, &h);

  p256_jac dbl_res;
  p256_jac_double(&dbl_res, p);
  p256_jac inf = { { { 0, 0, 0, 0 } }, { { 1, 0, 0, 0 } }, { { 0, 0, 0, 0 } } };

  /* Select: if h_zero && r_zero -> dbl_res; if h_zero && !r_zero -> inf; else add_res */
  p256_jac res = add_res;
  p256_jac_cselect(&res, &res, &inf, h_zero & (1ULL ^ r_zero));
  p256_jac_cselect(&res, &res, &dbl_res, h_zero & r_zero);
  /* Handle p_inf or q_inf */
  p256_jac_cselect(&res, &res, p, q_inf);
  p256_jac_cselect(&res, &res, q, p_inf);
  *out = res;
}

static void p256_point_add(p256_affine *out, const p256_affine *p, const p256_affine *q)
{
  p256_jac jp, jq, jr;
  p256_affine_to_jac(&jp, p);
  p256_affine_to_jac(&jq, q);
  p256_jac_add(&jr, &jp, &jq);
  p256_jac_to_affine(out, &jr);
}

/* Constant-time Montgomery ladder scalar multiplication: out = scalar * base. */
static void p256_point_mul(p256_affine *out, const p256_affine *base, const p256_u256 *scalar)
{
  p256_jac r0 = { { { 0, 0, 0, 0 } }, { { 1, 0, 0, 0 } }, { { 0, 0, 0, 0 } } };
  p256_jac r1;
  p256_affine_to_jac(&r1, base);
  for (int i = 255; i >= 0; i--) {
    uint64_t bit = (scalar->d[i >> 6] >> (i & 63)) & 1ULL;
    p256_jac_cswap(&r0, &r1, bit);
    p256_jac_add(&r1, &r0, &r1);
    p256_jac_double(&r0, &r0);
    p256_jac_cswap(&r0, &r1, bit);
  }
  p256_jac_to_affine(out, &r0);
}

/* Simplified SWU map-to-curve for NIST P-256 (RFC 9380 §6.6.2 / IEEE 802.11-2020 §12.4.4.2.3).
 * Curve P-256: A = -3 mod p, B = P256_B, Z = -10 mod p. Constant-time. */
static void p256_map_to_curve_sswu(p256_affine *out, const p256_u256 *u)
{
  p256_u256 zero = { { 0, 0, 0, 0 } };
  p256_u256 one = { { 1, 0, 0, 0 } };
  p256_u256 three = { { 3, 0, 0, 0 } };
  p256_u256 ten = { { 10, 0, 0, 0 } };
  p256_u256 A, Z;
  p256_fe_sub(&A, &zero, &three); /* A = -3 mod p */
  p256_fe_sub(&Z, &zero, &ten);   /* Z = -10 mod p */

  p256_u256 u2, tv1, tv2, x1_num, x1_den, inv_den, x1, x2, gx1, gx2, y1, y2, x, y;
  p256_fe_sqr(&u2, u);
  p256_fe_mul(&tv1, &Z, &u2);           /* Z * u^2 */
  p256_fe_sqr(&tv2, &tv1);              /* Z^2 * u^4 */
  p256_fe_add(&tv2, &tv2, &tv1);        /* Z^2 * u^4 + Z * u^2 */

  /* x1 = (-B/A) * (1 + 1/tv2) if tv2 != 0, else B / (Z * A) */
  uint64_t tv2_zero = p256_u256_is_zero_bit(&tv2);
  p256_fe_add(&x1_num, &tv2, &one);     /* tv2 + 1 */
  p256_fe_neg(&x1_num, &x1_num);
  p256_fe_mul(&x1_num, &x1_num, &P256_B); /* -B * (tv2 + 1) */
  p256_fe_mul(&x1_den, &A, &tv2);       /* A * tv2 */
  p256_u256 alt_den;
  p256_fe_mul(&alt_den, &A, &Z);        /* A * Z */
  p256_u256_cselect(&x1_num, &x1_num, &P256_B, tv2_zero);
  p256_u256_cselect(&x1_den, &x1_den, &alt_den, tv2_zero);
  p256_fe_inv(&inv_den, &x1_den);
  p256_fe_mul(&x1, &x1_num, &inv_den);

  p256_compute_rhs(&gx1, &x1);
  p256_fe_mul(&x2, &tv1, &x1);          /* x2 = Z * u^2 * x1 */
  p256_compute_rhs(&gx2, &x2);

  uint64_t gx1_sq = p256_fe_sqrt(&y1, &gx1);
  (void)p256_fe_sqrt(&y2, &gx2);

  p256_u256_cselect(&x, &x2, &x1, gx1_sq);
  p256_u256_cselect(&y, &y2, &y1, gx1_sq);

  /* IEEE 802.11-2020 §12.4.4.2.3: if lsb(u) != lsb(y), negate y */
  p256_u256 neg_y;
  p256_fe_neg(&neg_y, &y);
  uint64_t flip = (u->d[0] ^ y.d[0]) & 1ULL;
  p256_u256_cselect(&y, &y, &neg_y, flip);

  out->x = x;
  out->y = y;
  out->infinity = false;
}

#endif /* PIANO_WIFI_SAE_EC_H */
