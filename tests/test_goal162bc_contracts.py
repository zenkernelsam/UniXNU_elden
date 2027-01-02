#!/usr/bin/env python3
"""Goal 16.2B/C static contract tests for kernel/driver P0/P1 fixes."""
from __future__ import annotations

import pathlib
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]


class Goal162BCContracts(unittest.TestCase):
    def test_battery_runtime_ucsi_bit19_and_warn(self) -> None:
        text = (REPO / "drivers/EldenPmicGlink/BatteryRuntime.cpp").read_text(encoding="utf-8")
        self.assertIn("&(1u<<19)", text)
        self.assertNotIn("if(eff.external) {eff.warn=false;eff.critical=false;}", text)

    def test_pcie_endpoint_devsta_w1c_mask(self) -> None:
        text = (REPO / "drivers/EldenPcie/Endpoint.c").read_text(encoding="utf-8")
        self.assertIn("uint32_t cur_ctl=devctl&0x0000ffffu;", text)
        self.assertIn("if(next!=cur_ctl&&", text)

    def test_pcie_root_clock_gate_error_cleanup(self) -> None:
        text = (REPO / "drivers/EldenPcie/Root.c").read_text(encoding="utf-8")
        self.assertGreaterEqual(text.count("(void)clock_gate(r,false);return rc;"), 6)
        self.assertIn("int grc=clock_gate(r,false);", text)

    def test_dwc3_xfercomplete_ring_reset(self) -> None:
        text = (REPO / "profiles/v91/sources/usb/Dwc3.c").read_text(encoding="utf-8")
        self.assertIn("d->in_ring_prod = 0;", text)
        self.assertIn("d->in_ring_cons = 0;", text)
        self.assertIn("d->in_ring_inflight = 0;", text)

    def test_xdci_shadow_smmu_restore(self) -> None:
        text = (REPO / "drivers/EldenUsbXdci/EldenAppleUsbXdci.cpp").read_text(encoding="utf-8")
        self.assertIn("gSmmu.va[(0xc00 + 4 * slot) / 4] = 0x0300006eu;", text)
        self.assertIn("gHadPriorSidRoute ? gSavedSmr : 0u", text)
        self.assertIn("gHadPriorSidRoute ? gSavedS2cr : 0x0300006eu", text)
        self.assertIn("gHadPriorSidRoute = false;", text)

    def test_piano_video_poll_backoff(self) -> None:
        text = (REPO / "drivers/EldenVideo/PianoVideo.cpp").read_text(encoding="utf-8")
        self.assertIn("static volatile uint32_t gNoIrqQuiet = 0u;", text)
        self.assertIn("static volatile uint32_t gNoIrqKick = 0u;", text)
        self.assertIn("__atomic_fetch_add(&gNoIrqKick, 1u, __ATOMIC_RELEASE);", text)
        self.assertIn("const uint32_t sleepMs = (q >= 400u) ? 32u : ((q >= 200u) ? 16u", text)

    def test_gpu_seqlock_acquire_fence(self) -> None:
        text = (REPO / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")
        self.assertIn("for(unsigned spin=0;spin<64u;++spin)", text)
        self.assertIn("__atomic_thread_fence(__ATOMIC_ACQUIRE);", text)

    def test_smmu_shared_rollback_and_bt_route_flag(self) -> None:
        text = (REPO / "drivers/EldenSmmu/Shared.c").read_text(encoding="utf-8")
        self.assertIn("write32(s->ops.io.cookie,0x800+4*slot,0u)", text)
        self.assertIn("else __atomic_store_n(&g_bt_dma_route_ok,0u,__ATOMIC_RELEASE);", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
