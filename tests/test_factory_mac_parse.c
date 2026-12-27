#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "../drivers/EldenWifi/FactoryMacParse.h"

int main(void) {
    uint8_t mac[6] = {0};

    /* Valid compact uppercase */
    const char *s1 = "Intf0MacAddress=02112233AABB\n";
    assert(elden_wifi_parse_factory_mac(s1, strlen(s1), mac) == 0);
    const uint8_t e1[6] = {0x02, 0x11, 0x22, 0x33, 0xAA, 0xBB};
    assert(memcmp(mac, e1, 6) == 0);

    /* Valid colon-separated lowercase on second line */
    const char *s2 = "END=1\nIntf0MacAddress=06:aa:bb:cc:dd:ee\r\n";
    assert(elden_wifi_parse_factory_mac(s2, strlen(s2), mac) == 0);
    const uint8_t e2[6] = {0x06, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE};
    assert(memcmp(mac, e2, 6) == 0);

    /* Valid without trailing newline */
    const char *s3 = "Intf0MacAddress=a0b1c2d3e4f5";
    assert(elden_wifi_parse_factory_mac(s3, strlen(s3), mac) == 0);
    const uint8_t e3[6] = {0xA0, 0xB1, 0xC2, 0xD3, 0xE4, 0xF5};
    assert(memcmp(mac, e3, 6) == 0);

    /* Reject all-zero */
    const char *sz = "Intf0MacAddress=000000000000\n";
    assert(elden_wifi_parse_factory_mac(sz, strlen(sz), mac) == -22);

    /* Reject multicast / broadcast */
    const char *sm = "Intf0MacAddress=01:22:33:44:55:66\n";
    assert(elden_wifi_parse_factory_mac(sm, strlen(sm), mac) == -22);
    const char *sb = "Intf0MacAddress=FFFFFFFFFFFF\n";
    assert(elden_wifi_parse_factory_mac(sb, strlen(sb), mac) == -22);

    /* Reject short, trailing garbage, mixed separator, wrong key prefix, null */
    const char *bad[] = {
        "Intf0MacAddress=02112233AA\n",
        "Intf0MacAddress=02112233AABBCC\n",
        "Intf0MacAddress=02:1122:33:44:55\n",
        "Intf0MacAddress=02112233AABZ\n",
        "XIntf0MacAddress=02112233AABB\n",
        "Intf1MacAddress=02112233AABB\n",
        "",
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i) {
        assert(elden_wifi_parse_factory_mac(bad[i], strlen(bad[i]), mac) == -22);
    }
    assert(elden_wifi_parse_factory_mac(NULL, 32, mac) == -22);
    assert(elden_wifi_parse_factory_mac(s1, strlen(s1), NULL) == -22);

    /* Ensure out buffer is untouched on failure */
    memset(mac, 0x5A, 6);
    assert(elden_wifi_parse_factory_mac(sz, strlen(sz), mac) == -22);
    for (int i = 0; i < 6; ++i) assert(mac[i] == 0x5A);

    puts("PASS: test_factory_mac_parse");
    return 0;
}
