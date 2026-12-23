/* SPDX-License-Identifier: MPL-2.0 */
/*
 * Host unit tests for Y700 EldenFairPlayCore (EFP-C1/C2/C3/G2) and UAPI v1.
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../../../drivers/EldenFairPlay/include/EldenFairPlayUapi.h"
#include "EldenFairPlayCore.h"

typedef struct TestAllocState {
	uint32_t entry_allocs;
	uint32_t entry_frees;
	uint32_t raw_allocs;
	uint32_t raw_frees;
	bool fail_next_entry;
	bool fail_next_raw;
} TestAllocState;

static void *
test_alloc_entry(void *ctx)
{
	TestAllocState *s = (TestAllocState *)ctx;
	if (s->fail_next_entry) {
		s->fail_next_entry = false;
		return NULL;
	}
	s->entry_allocs++;
	return calloc(1, sizeof(HakiosFpEntry));
}

static void
test_free_entry(void *ptr, void *ctx)
{
	TestAllocState *s = (TestAllocState *)ctx;
	s->entry_frees++;
	free(ptr);
}

static void *
test_alloc_raw(size_t bytes, void *ctx)
{
	TestAllocState *s = (TestAllocState *)ctx;
	if (s->fail_next_raw) {
		s->fail_next_raw = false;
		return NULL;
	}
	s->raw_allocs++;
	return calloc(1, bytes);
}

static void
test_free_raw(void *ptr, size_t bytes, void *ctx)
{
	(void)bytes;
	TestAllocState *s = (TestAllocState *)ctx;
	s->raw_frees++;
	free(ptr);
}

static void
make_sample_params(HakiosFpRegParams *p, HakiosFpPageRecord *recs, uint32_t page_count,
    uint64_t ino, uint8_t key_seed)
{
	memset(p, 0, sizeof(*p));
	p->key.fsid_val0 = 0x11223344;
	p->key.fsid_val1 = 0;
	p->key.fileid = ino;
	p->key.slice_offset = 0ULL;
	p->file_size = 4096ULL + (uint64_t)page_count * 4096ULL;
	p->cpu_type = ELDEN_FP_CPU_TYPE_ARM64;
	p->cpu_subtype = 0u;
	p->cryptoff = 4096u;
	p->cryptsize = page_count * 4096u;
	p->flags = ELDEN_FP_FLAG_NONE;
	p->page_count = page_count;
	for (size_t i = 0; i < 16; i++) {
		p->work16[i] = (uint8_t)(key_seed + i);
	}
	for (uint32_t i = 0; i < page_count; i++) {
		memset(recs[i].wrapped16, (int)(key_seed ^ (uint8_t)i), 16);
		memset(recs[i].page_iv, (int)(0xA0u + (i & 0x3Fu)), 16);
	}
	p->records = recs;
}

static void
test_efp_c1_split_alloc_and_oom(void)
{
	TestAllocState st;
	memset(&st, 0, sizeof(st));

	/* Partial mem_ops must be rejected */
	HakiosFpRegistry reg;
	HakiosFpMemOps bad_ops;
	memset(&bad_ops, 0, sizeof(bad_ops));
	bad_ops.alloc_entry_fn = test_alloc_entry;
	assert(hakios_fp_registry_init(&reg, &bad_ops, NULL) == HAKIOS_FP_ERR_INVAL);

	HakiosFpMemOps ops;
	memset(&ops, 0, sizeof(ops));
	ops.alloc_entry_fn = test_alloc_entry;
	ops.free_entry_fn = test_free_entry;
	ops.alloc_raw_fn = test_alloc_raw;
	ops.free_raw_fn = test_free_raw;
	ops.ctx = &st;
	assert(hakios_fp_registry_init(&reg, &ops, NULL) == HAKIOS_FP_OK);

	HakiosFpPageRecord recs[4];
	HakiosFpRegParams rp;
	make_sample_params(&rp, recs, 4, 1001ULL, 0x10);

	/* Entry OOM */
	st.fail_next_entry = true;
	assert(hakios_fp_registry_register(&reg, &rp, NULL) == HAKIOS_FP_ERR_NOMEM);
	assert(st.entry_allocs == 0u && st.raw_allocs == 0u);

	/* Raw OOM must free the already-allocated typed entry */
	st.fail_next_raw = true;
	assert(hakios_fp_registry_register(&reg, &rp, NULL) == HAKIOS_FP_ERR_NOMEM);
	assert(st.entry_allocs == 1u && st.entry_frees == 1u && st.raw_allocs == 0u);

	/* Normal register + flush */
	assert(hakios_fp_registry_register(&reg, &rp, NULL) == HAKIOS_FP_OK);
	assert(st.entry_allocs == 2u && st.raw_allocs == 1u);
	assert(hakios_fp_registry_flush_all(&reg) == 1u);
	assert(st.entry_frees == 2u && st.raw_frees == 1u);
	printf("[PASS] EFP-C1 split typed/raw allocator & OOM rollback\n");
}

static void
test_efp_c2_retired_accounting_and_budget(void)
{
	TestAllocState st;
	memset(&st, 0, sizeof(st));
	HakiosFpMemOps ops;
	memset(&ops, 0, sizeof(ops));
	ops.alloc_entry_fn = test_alloc_entry;
	ops.free_entry_fn = test_free_entry;
	ops.alloc_raw_fn = test_alloc_raw;
	ops.free_raw_fn = test_free_raw;
	ops.ctx = &st;

	HakiosFpRegistry reg;
	assert(hakios_fp_registry_init(&reg, &ops, NULL) == HAKIOS_FP_OK);
	/* Set tight budget: 8 pages = 256 bytes */
	reg.max_total_record_bytes = 8u * sizeof(HakiosFpPageRecord);

	HakiosFpPageRecord recs[6];
	HakiosFpRegParams rp1;
	make_sample_params(&rp1, recs, 6, 2001ULL, 0x20);
	assert(hakios_fp_registry_register(&reg, &rp1, NULL) == HAKIOS_FP_OK);

	/* Retain entry (simulates active EldenFpBinding) */
	HakiosFpEntry *held = hakios_fp_registry_attach_checked(
	    &reg, 0x11223344, 0, 2001ULL, rp1.file_size, ELDEN_FP_CPU_TYPE_ARM64, 0u);
	assert(held != NULL);

	/* Unregister: slot removed, but entry is retired and STILL counted in live budget! */
	assert(hakios_fp_registry_unregister(&reg, &rp1.key) == HAKIOS_FP_OK);
	HakiosFpStats s;
	hakios_fp_registry_get_stats(&reg, &s);
	assert(s.reg_count == 0ULL);
	assert(s.retired_entries == 1ULL);
	assert(s.live_pages == 6ULL);
	assert(s.live_record_bytes == 6ULL * sizeof(HakiosFpPageRecord));

	/* Trying to register 4 more pages (6 + 4 > 8) MUST fail-closed with BOUNDS! */
	HakiosFpRegParams rp2;
	make_sample_params(&rp2, recs, 4, 2002ULL, 0x30);
	assert(hakios_fp_registry_register(&reg, &rp2, NULL) == HAKIOS_FP_ERR_BOUNDS);

	/* Final release of retired entry frees memory AND deducts live_pages/live_record_bytes */
	hakios_fp_entry_release(held);
	hakios_fp_registry_get_stats(&reg, &s);
	assert(s.retired_entries == 0ULL);
	assert(s.live_pages == 0ULL);
	assert(s.live_record_bytes == 0ULL);

	/* Now 4 pages fit cleanly */
	assert(hakios_fp_registry_register(&reg, &rp2, NULL) == HAKIOS_FP_OK);
	assert(hakios_fp_registry_flush_all(&reg) == 1u);
	assert(st.entry_allocs == st.entry_frees && st.raw_allocs == st.raw_frees);
	printf("[PASS] EFP-C2 retired entry accounting & budget enforcement\n");
}

static void
test_efp_c3_attach_checked_and_decrypt(void)
{
	HakiosFpRegistry reg;
	assert(hakios_fp_registry_init(&reg, NULL, NULL) == HAKIOS_FP_OK);

	HakiosFpPageRecord recs[2];
	HakiosFpRegParams rp;
	make_sample_params(&rp, recs, 2, 3001ULL, 0x42);
	assert(hakios_fp_registry_register(&reg, &rp, NULL) == HAKIOS_FP_OK);

	/* Wrong file_size must fail closed */
	assert(hakios_fp_registry_attach_checked(
	    &reg, 0x11223344, 0, 3001ULL, rp.file_size + 4096ULL,
	    ELDEN_FP_CPU_TYPE_ARM64, 0u) == NULL);

	/* Exact match returns retained entry */
	HakiosFpEntry *e = hakios_fp_registry_attach_checked(
	    &reg, 0x11223344, 0, 3001ULL, rp.file_size,
	    ELDEN_FP_CPU_TYPE_ARM64, 0u);
	assert(e != NULL);

	/* Flush while retained; entry must still decrypt page 0 cleanly (delayed reclamation) */
	assert(hakios_fp_registry_flush_all(&reg) == 1u);
	uint8_t src[4096], dst[4096];
	memset(src, 0x5A, sizeof(src));
	memset(dst, 0x00, sizeof(dst));
	assert(hakios_fp_decrypt_page_at_file_offset(e, 4096ULL, src, dst, &reg.stats) == HAKIOS_FP_OK);
	/* Unencrypted page (< cryptoff) returns HAKIOS_FP_ERR_UNENCRYPTED */
	assert(hakios_fp_decrypt_page_at_file_offset(e, 0ULL, src, dst, &reg.stats) == HAKIOS_FP_ERR_UNENCRYPTED);

	hakios_fp_entry_release(e);
	HakiosFpStats s;
	hakios_fp_registry_get_stats(&reg, &s);
	assert(s.pages_decrypted == 1ULL);
	assert(s.live_pages == 0ULL);
	printf("[PASS] EFP-C3 checked attach, delayed reclamation & lock-free decrypt\n");
}

static void
test_uapi_abi_and_ioctls(void)
{
	printf("[INFO] UAPI ioctls: REG=0x%08lx UNREG=0x%08lx FLUSH=0x%08lx STATS=0x%08lx\n",
	    (unsigned long)ELDEN_FP_IOC_REGISTER,
	    (unsigned long)ELDEN_FP_IOC_UNREGISTER,
	    (unsigned long)ELDEN_FP_IOC_FLUSH_ALL,
	    (unsigned long)ELDEN_FP_IOC_GET_STATS);
	assert((unsigned long)ELDEN_FP_IOC_REGISTER == 0x80604501UL);
	assert((unsigned long)ELDEN_FP_IOC_UNREGISTER == 0x80204502UL);
	assert((unsigned long)ELDEN_FP_IOC_FLUSH_ALL == 0x20004503UL);
	assert((unsigned long)ELDEN_FP_IOC_GET_STATS == 0x40504504UL);
	printf("[PASS] UAPI v1 ABI layout & Darwin ioctl encoding\n");
}

int
main(void)
{
	test_uapi_abi_and_ioctls();
	test_efp_c1_split_alloc_and_oom();
	test_efp_c2_retired_accounting_and_budget();
	test_efp_c3_attach_checked_and_decrypt();
	printf("ALL ELDEN_FP_CORE HOST TESTS PASSED\n");
	return 0;
}
