#!/usr/bin/env python3
"""Goal 16.2A Batch 4 contract tests (Display / GPU / CPU Profile 0 defaults)."""
from __future__ import annotations

import pathlib
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]


class Goal162ABatch4Contracts(unittest.TestCase):
    def test_dpu_refresh165_sleep_after_2ms(self) -> None:
        text = (REPO / "profiles/v104-display-cache/sources/EldenDpuRefresh165.h").read_text(encoding="utf-8")
        self.assertIn("if (elapsed > 2000u) IOSleep(1u);", text)
        self.assertIn("else IODelay(50u);", text)

    def test_dpu_mm0_peak_and_wake_force_revote(self) -> None:
        text = (REPO / "profiles/v104-display-cache/sources/EldenDpuMm0Vote.h").read_text(encoding="utf-8")
        self.assertIn("kMm0PeakKBps           = 3800000u;", text)
        self.assertNotIn("if (gMm0.lastAbVote != 0u) return;", text)
        self.assertIn("voteKBps(scanoutAvgKBps(kVtotal120, kBaseHz), kMm0PeakKBps, true);", text)

    def test_dpu_dark_vfp_verify_cadence_first_only(self) -> None:
        text = (REPO / "profiles/v104-display-cache/sources/EldenDpuDarkVfp.h").read_text(encoding="utf-8")
        self.assertIn("executeSwitch(gDarkVfp, gDarkVfp.currentHz, gDarkVfp.darkHz, gDarkVfp.downCount == 0u);", text)

    def test_gpu_runtime_source_hardening(self) -> None:
        text = (REPO / "drivers/EldenGpu/RuntimeSource.py").read_text(encoding="utf-8")
        self.assertIn("__atomic_compare_exchange_n(&slot->seq,&seq,seq+1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED)", text)
        self.assertIn("if(streak>=3u)", text)
        self.assertIn("if(now>=began && now-began>=timeoutUs)break;", text)

    def test_cpu_profile0_defaults_preserved(self) -> None:
        text = (REPO / "drivers/EldenCpuPower/RuntimeFull8Core.inc").read_text(encoding="utf-8")
        self.assertIn("unsigned tprofArg = 0u;", text)
        self.assertIn("85000", text)
        self.assertIn("4500", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
