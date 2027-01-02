#!/usr/bin/env python3
"""Goal 16.2A Batch 3 static contract tests for kernel/driver files not directly runnable on host."""
from __future__ import annotations

import pathlib
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]


class Goal162ABatch3Contracts(unittest.TestCase):
    def test_watchdog_policy_typo_and_bootuuid(self) -> None:
        text = (REPO / "patches/xnu/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
        self.assertNotIn("monotoniclock_offset_usecs", text)
        self.assertIn('"monotonicclock_offset_usecs"', text)
        self.assertIn("memcmp(last_uuid, bootsessionuuid_string, uuid_len) == 0", text)

    def test_user_wait_probe_snprintf_guard(self) -> None:
        text = (REPO / "scripts/driver-patches/EldenUserWaitProbe.c").read_text(encoding="utf-8")
        self.assertNotIn("n+=snprintf(", text)
        self.assertIn("if(w>0)n+=((size_t)w<rem?w:(int)(rem-1));", text)

    def test_haptics_native_idle_backoff(self) -> None:
        text = (REPO / "drivers/EldenHaptics/Native.cpp").read_text(encoding="utf-8")
        self.assertIn("work?1:(screenOff?250:50)", text)
        self.assertIn("assert_wait_timeout((event_t)&c->wake_seq,THREAD_UNINT,sleepMs,kMillisecondScale)", text)
        self.assertIn("ELDEN_HAPTICS_HAS_LIMITS", text)

    def test_wifinet_traffic_log_stop_and_screenoff(self) -> None:
        text = (REPO / "drivers/EldenWifi/net/upstream17/WifiNet.cpp").read_text(encoding="utf-8")
        self.assertIn("static volatile uint32_t gTrafficStop;", text)
        self.assertIn("elden_screen_off_state", text)
        self.assertIn("elden_reboot_in_progress", text)
        self.assertIn("thread_terminate(current_thread());", text)

    def test_boot_diag_dirent_bounds(self) -> None:
        text = (REPO / "patches/xnu/EldenBootDiagExport.c").read_text(encoding="utf-8")
        self.assertIn("d->d_reclen < offsetof(struct dirent, d_name)", text)
        self.assertIn("d->d_reclen > got - at", text)
        self.assertIn("if (namlen > max_name) namlen = max_name;", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
