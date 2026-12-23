#!/usr/bin/env python3
"""Unit tests for NR-7 strict-amfi boot-args sanitization and verification."""
from __future__ import annotations

import unittest
from boot_args_hygiene import audit_boot_args, sanitize_boot_args

SAMPLE_BRINGUP_ARGS = (
    "-v elden-return-fastboot elden-panic-delay=180 serial=3 debug=334 "
    "-no_slto_panic security-mode-change-enable amfi_get_out_of_my_way "
    "elden-gop-console elden-usb-debug elden-debug-session=@SESSION@ "
    "no-lc=1 elden-audio=0 elden-cs-skip=1 elden-autoreturn=600"
)


class TestBootArgsHygiene(unittest.TestCase):
    def test_bringup_profile_flags_forbidden_tokens(self) -> None:
        args, stripped = sanitize_boot_args(
            SAMPLE_BRINGUP_ARGS,
            deadline_sec="180",
            cs_skip_zero=True,
            boot_profile="bringup",
        )
        self.assertEqual(stripped, [])
        self.assertIn("elden-cs-skip=0", args)
        self.assertIn("amfi_get_out_of_my_way", args)
        self.assertIn("debug=334", args)
        audit = audit_boot_args(args)
        self.assertFalse(audit["strict_amfi_pass"])
        self.assertTrue(audit["cs_skip_zero"])
        self.assertIn("amfi_get_out_of_my_way", audit["forbidden_tokens"])
        self.assertIn("debug=334", audit["forbidden_tokens"])
        self.assertIn("elden-usb-debug=1", audit["forbidden_tokens"])
        self.assertNotIn("no-lc=1", audit["forbidden_tokens"])

    def test_strict_amfi_profile_strips_all_forbidden_tokens(self) -> None:
        args, stripped = sanitize_boot_args(
            SAMPLE_BRINGUP_ARGS,
            deadline_sec="180",
            cs_skip_zero=False,
            boot_profile="strict-amfi",
        )
        self.assertTrue(args.endswith(" efp=3"))
        self.assertIn("elden-cs-skip=0", args)
        self.assertIn("elden-audio=0", args)
        self.assertIn("elden-deadline=180", args)
        self.assertNotIn("amfi_get_out_of_my_way", args)
        self.assertNotIn("debug=334", args)
        self.assertNotIn("elden-usb-debug", args)
        self.assertNotIn("elden-debug-session", args)
        self.assertIn("no-lc=1", args)
        self.assertGreaterEqual(len(stripped), 4)
        audit = audit_boot_args(args)
        self.assertTrue(audit["strict_amfi_pass"])
        self.assertEqual(audit["forbidden_tokens"], [])

    def test_audit_rejects_missing_cs_skip_zero(self) -> None:
        audit = audit_boot_args("-v elden-audio=0 efp=3")
        self.assertFalse(audit["strict_amfi_pass"])
        self.assertFalse(audit["cs_skip_zero"])


if __name__ == "__main__":
    unittest.main()
