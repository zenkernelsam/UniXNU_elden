/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../patches/xnu/erhai_bootargs_policy.h"

int main(void) {
    char name[ERHAI_BOOT_ARGS_NAME_SIZE];
    assert(erhai_bootargs_property(NULL, name) == 0);
    assert(strcmp(name, "erhai-boot-args") == 0);

    assert(erhai_bootargs_property("0", name) == SM8750_BA_OFF);
    assert(name[0] == '\0');

    assert(erhai_bootargs_property("daily-1.0_a", name) == 0);
    assert(strcmp(name, "erhai-boot-args-daily-1.0_a") == 0);

    assert(erhai_bootargs_property("", name) == SM8750_BA_BAD_SET);
    assert(erhai_bootargs_property("1234567890123456", name) == SM8750_BA_BAD_SET);
    assert(erhai_bootargs_property("bad/name", name) == SM8750_BA_BAD_SET);

    char out[ERHAI_BOOT_ARGS_SIZE];
    size_t tail = 0, total = 0;
    const unsigned char val1[] = "  foo=1 bar=2  \0ignored";
    int rc = erhai_bootargs_merge(out, sizeof(out), "-v serial=3", 1024, val1, sizeof(val1), &tail, &total);
    assert(rc == SM8750_BA_APPENDED);
    assert(strcmp(out, "-v serial=3 foo=1 bar=2") == 0);
    assert(tail == 11 && total == 23);

    const unsigned char bad_char[] = "ok\x01" "bad";
    assert(erhai_bootargs_merge(out, sizeof(out), "-v", 1024, bad_char, sizeof(bad_char), &tail, &total) == SM8750_BA_BAD_CHAR);

    const unsigned char empty_val[] = "   \0x";
    assert(erhai_bootargs_merge(out, sizeof(out), "-v", 1024, empty_val, sizeof(empty_val), &tail, &total) == SM8750_BA_EMPTY);

    char small[16];
    const unsigned char long_val[] = "abcdefghij";
    assert(erhai_bootargs_merge(small, sizeof(small), "123456", 1024, long_val, sizeof(long_val) - 1, &tail, &total) == SM8750_BA_TOO_LONG);

    char exact[16];
    const unsigned char exact_val[] = "12345678";
    assert(erhai_bootargs_merge(exact, sizeof(exact), "abcdef", 1024, exact_val, sizeof(exact_val) - 1, &tail, &total) == SM8750_BA_APPENDED);
    assert(strcmp(exact, "abcdef 12345678") == 0);

    char clipped[16];
    size_t clen = erhai_bootargs_clip(clipped, sizeof(clipped), "aaa bbbbb cccccccc ddd");
    assert(clen == 9 && strcmp(clipped, "aaa bbbbb") == 0);

    clen = erhai_bootargs_clip(clipped, sizeof(clipped), "aaa bbb ccccccc");
    assert(clen == 15 && strcmp(clipped, "aaa bbb ccccccc") == 0);

    printf("PASS test_erhai_bootargs (all checks ok)\n");
    return 0;
}
