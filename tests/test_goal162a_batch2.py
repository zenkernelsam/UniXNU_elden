#!/usr/bin/env python3
"""Goal 16.2A Batch 2 static contract tests:
- EldenSdamRecovery.inc: /usr/lib overlay, 2-phase 12 s deadline, weak_import stop hooks,
  panic wait <= 20 s when elden-early-wdt is enabled.
- AdspProbe.cpp: sm8750_rpmh_drv2_owner released on !done timeout (gTcsUncertain retained);
  sm8750_aoss_qmp_owner released on both QMP failure paths.
"""
from __future__ import annotations

import pathlib
import re
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]


class Goal162ABatch2Tests(unittest.TestCase):
    def test_sdam_recovery_contracts(self) -> None:
        text = (REPO / "scripts/driver-patches/EldenSdamRecovery.inc").read_text(encoding="utf-8")
        # 1. /usr/lib overlay unmounted before /private/var APFS
        idx_lib = text.find('"/usr/lib"')
        idx_var = text.find('eldenUnmountMountPath("/private/var"')
        self.assertGreater(idx_lib, 0, "/usr/lib missing from overlays[]")
        self.assertGreater(idx_var, idx_lib, "/usr/lib must be unmounted before /private/var")
        # 2. weak_import hooks present
        for sym in (
            "elden_camera_stop_for_reboot",
            "elden_wake_stop_for_reboot",
            "elden_video_stop_for_reboot",
            "elden_audio_stop_for_reboot",
        ):
            self.assertIn(f"int {sym}(void) __attribute__((weak_import));", text, sym)
        # 3. 2-phase parallel fan-out with <= 12 s global deadline
        m = re.search(r"kGlobalDeadlineSec\s*=\s*(\d+)ULL", text)
        self.assertIsNotNone(m, "kGlobalDeadlineSec missing")
        self.assertLessEqual(int(m.group(1)), 12)
        self.assertIn("kernel_thread_start(eldenStopWorker", text)
        self.assertIn("ELDEN_RPC SHUTDOWN_DEADLINE_EXPIRED", text)
        # GPU quiesce strictly before Phase 2 / persistent data unmount
        idx_gpu = text.find("elden_gpu_quiesce_for_reboot(2000000u)")
        idx_fanout = text.find("kernel_thread_start(eldenStopWorker")
        idx_umount = text.find("eldenShutdownPersistentData();")
        self.assertTrue(0 < idx_gpu < idx_fanout < idx_umount)
        # 4. Panic wait capped <= 20 s when elden-early-wdt enabled (default 1)
        self.assertIn('PE_parse_boot_argn("elden-early-wdt"', text)
        mp = re.search(r"waitSec\s*=\s*\(earlyWdt\s*!=\s*0u\)\s*\?\s*(\d+)ULL\s*:\s*180ULL", text)
        self.assertIsNotNone(mp, "waitSec cap missing")
        self.assertLessEqual(int(mp.group(1)), 20)

    def test_adsp_probe_owner_lock_release(self) -> None:
        text = (REPO / "drivers/EldenPmicGlink/AdspProbe.cpp").read_text(encoding="utf-8")
        # 1. vote() timeout releases sm8750_rpmh_drv2_owner while keeping gTcsUncertain = true
        m_vote = re.search(r"if\s*\(!done\)\s*\{([^}]+)\}", text)
        self.assertIsNotNone(m_vote, "vote() !done block not found")
        body = m_vote.group(1)
        self.assertIn("gTcsUncertain = true;", body)
        self.assertIn("__atomic_store_n(&sm8750_rpmh_drv2_owner, 0u, __ATOMIC_RELEASE);", body)
        self.assertIn("return -60;", body)
        # 2. QMP open failure releases sm8750_aoss_qmp_owner
        m_qmp1 = re.search(r"if\s*\(gQmp\.state\s*!=\s*QcomQmpOpen\)\s*\{([^}]+)\}", text)
        self.assertIsNotNone(m_qmp1, "gQmp.state != QcomQmpOpen block not found")
        self.assertIn("__atomic_store_n(&sm8750_aoss_qmp_owner,0u,__ATOMIC_RELEASE);", m_qmp1.group(1))
        # 3. QMP send waitUntil failure releases sm8750_aoss_qmp_owner
        m_qmp2 = re.search(r"qcom_qmp_abandon\(&gQmp\);([^}]+)\}", text)
        self.assertIsNotNone(m_qmp2, "qcom_qmp_abandon block not found")
        self.assertIn("__atomic_store_n(&sm8750_aoss_qmp_owner,0u,__ATOMIC_RELEASE);", m_qmp2.group(1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
