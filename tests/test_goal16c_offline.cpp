// SPDX-License-Identifier: BSD-2-Clause-Patent
// Goal 16 Sprint 16C offline ASan/UBSan host regression suite.
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <vector>

#define ELDEN_DPU_SMMU_HOST_TEST 1
#define ELDEN_DPU_DIRECT_HOST_TEST 1
#include "profiles/v91/native-build/extra/288b973e992a/PersistOverlay.h"
#include "profiles/v104-display-cache/sources/EldenDpuDirectScanout.h"
#include "drivers/EldenUfsIdle/EldenUfsAh8Screen.h"
#include "drivers/EldenWifi/EldenWifiR159Keepalive.h"

struct FakeStore {
    std::vector<uint8_t> mem;
    uint32_t reads = 0, writes = 0, max_read_n = 0, max_write_n = 0, syncs = 0;
    bool read(uint64_t b, uint32_t n, void *dst) {
        uint64_t off = b * persist::kBlock;
        uint64_t bytes = uint64_t(n) * persist::kBlock;
        if (off + bytes > mem.size()) return false;
        memcpy(dst, mem.data() + off, bytes);
        reads++;
        if (n > max_read_n) max_read_n = n;
        return true;
    }
    bool write(uint64_t b, uint32_t n, const void *src) {
        uint64_t off = b * persist::kBlock;
        uint64_t bytes = uint64_t(n) * persist::kBlock;
        if (off + bytes > mem.size()) return false;
        memcpy(mem.data() + off, src, bytes);
        writes++;
        if (n > max_write_n) max_write_n = n;
        return true;
    }
    bool sync() { syncs++; return true; }
};

static void test_persist_overlay_chunked() {
    // 1,200,000 pages -> ceil(1200000 / 32768) = 37 bitmap blocks (> 32 chunk cap).
    const uint64_t pages = 1200000ULL;
    const uint64_t bb = persist::bitmapBlocks(pages);
    assert(bb == 37ULL);
    FakeStore st;
    st.mem.assign((1 + bb) * persist::kBlock, 0xCC);
    uint8_t seed[32];
    for (int i = 0; i < 32; ++i) seed[i] = uint8_t(0x10 + i);
    std::vector<uint8_t> bm(bb * persist::kBlock, 0);
    std::vector<uint8_t> scratch(32 * persist::kBlock, 0xEE);

    persist::Overlay ov;
    auto r1 = ov.open(st, pages, seed, false, bm.data(), false, scratch.data(), 32);
    assert(r1 == persist::Open::Fresh);
    assert(st.max_write_n == 32u);
    assert(st.writes == 3u); // 32 + 5 bitmap + 1 header

    // Mark two pages present in bitmap block 0 and block 36, then verify chunked Resume.
    uint8_t b0[persist::kBlock] = {};
    b0[0] = 0x01; // page 0 (block 0)
    assert(st.write(1, 1, b0));
    uint8_t b36[persist::kBlock] = {};
    b36[0] = 0x01; // page 36 * 32768 = 1179648 (block 36)
    assert(st.write(1 + 36, 1, b36));
    st.reads = 0;
    st.max_read_n = 0;
    persist::Overlay ov2;
    auto r2 = ov2.open(st, pages, seed, true, bm.data(), false, scratch.data(), 32);
    assert(r2 == persist::Open::Resumed);
    assert(ov2.present == 2ULL);
    assert(st.max_read_n == 32u);
    assert(st.reads == 3u); // 1 header + 32 + 5

    // Verify trailing bit past `pages` is rejected.
    uint8_t bLast[persist::kBlock] = {};
    const uint64_t lastBit = pages - (bb - 1) * persist::kBlock * 8ULL;
    bLast[lastBit >> 3] = uint8_t(1u << (lastBit & 7u));
    assert(st.write(1 + bb - 1, 1, bLast));
    auto r3 = ov2.open(st, pages, seed, true, bm.data(), false, scratch.data(), 32);
    assert(r3 == persist::Open::Failed);
    printf("PASS test_persist_overlay_chunked (bb=37, max_n=32, reads=3, writes=3)\n");
}

static void test_ufs_ah8_screen() {
    uint32_t ahit = 0xFFFFu;
    assert(elden_ufs_ah8_target_ahit(false, false, ELDEN_UFS_AH8_STOP, &ahit) && ahit == 0u);
    assert(!elden_ufs_ah8_target_ahit(false, true, ELDEN_UFS_AH8_SCREEN_OFF, &ahit));
    assert(!elden_ufs_ah8_target_ahit(true, false, ELDEN_UFS_AH8_SCREEN_ON, &ahit));
    assert(elden_ufs_ah8_target_ahit(true, true, ELDEN_UFS_AH8_SCREEN_OFF, &ahit) && ahit == 0x0C0AU);
    assert(elden_ufs_ah8_target_ahit(true, true, ELDEN_UFS_AH8_SCREEN_ON, &ahit) && ahit == 0x0C96U);
    assert(elden_ufs_wait_should_sleep(10, 1000, true));
    assert(!elden_ufs_wait_should_sleep(10, 1000, false));
    assert(elden_ufs_wait_should_sleep(1000, 1000, false));
    printf("PASS test_ufs_ah8_screen\n");
}

static void test_wifi_r159_keepalive() {
    EldenWifiR159State st;
    elden_wifi_r159_init(&st);
    assert(elden_wifi_r159_tx_drained(&st));
    assert(!elden_wifi_r159_tx_acquire(&st, 0, 1600));
    assert(!elden_wifi_r159_tx_acquire(&st, 1601, 1600));
    assert(elden_wifi_r159_tx_acquire(&st, 60, 1600));
    assert(!elden_wifi_r159_tx_drained(&st));
    elden_wifi_r159_tx_release(&st);
    assert(elden_wifi_r159_tx_drained(&st));

    // Craft minimal Ethernet + IPv4 + UDP (67->68) + DHCP BOOTREPLY with Option 3 = 192.168.68.1
    uint8_t pkt[14 + 20 + 8 + 250] = {};
    pkt[12] = 0x08; pkt[13] = 0x00;
    pkt[14] = 0x45; pkt[23] = 17;
    pkt[34] = 0; pkt[35] = 67; pkt[36] = 0; pkt[37] = 68;
    pkt[42] = 2; // BOOTREPLY
    pkt[42 + 236] = 99; pkt[42 + 237] = 130; pkt[42 + 238] = 83; pkt[42 + 239] = 99;
    pkt[42 + 240] = 3; pkt[42 + 241] = 4;
    pkt[42 + 242] = 192; pkt[42 + 243] = 168; pkt[42 + 244] = 68; pkt[42 + 245] = 1;
    pkt[42 + 246] = 255;
    assert(elden_wifi_r159_note_dhcp_frame(&st, pkt, sizeof(pkt)));

    uint8_t mac[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    uint8_t arp[ELDEN_WIFI_ARP_FRAME_BYTES] = {};
    uint32_t src_ip = 0x3644a8c0u; // 192.168.68.54 LE
    assert(elden_wifi_r159_maybe_build_arp(&st, true, false, true, 1000, mac, src_ip, arp) == ELDEN_WIFI_ARP_FRAME_BYTES);
    assert(arp[12] == 0x08 && arp[13] == 0x06);
    assert(arp[38] == 192 && arp[39] == 168 && arp[40] == 68 && arp[41] == 1);
    // Rate-limited within ELDEN_WIFI_ARP_KEEPALIVE_MS
    assert(elden_wifi_r159_maybe_build_arp(&st, true, false, true, 1001, mac, src_ip, arp) == 0u);
    printf("PASS test_wifi_r159_keepalive\n");
}

int main() {
    test_persist_overlay_chunked();
    test_ufs_ah8_screen();
    test_wifi_r159_keepalive();
    printf("ALL GOAL 16C OFFLINE HOST UNIT TESTS PASSED\n");
    return 0;
}
