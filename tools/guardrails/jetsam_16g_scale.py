#!/usr/bin/env python3
"""
Goal 16 Sprint 16B: 16 GiB Jetsam scaler for Version4 com.apple.jetsamproperties.J317.plist.
Preserves MAX_LIMIT_MB = 8192 leak ceiling and existing SpringBoard/backboardd/adrenoprobed overrides,
while lifting conservative J207 (4-6 GB) limits for third-party Apps and WebKit XPC services.
"""
from __future__ import annotations

import copy
import plistlib
import unittest

MAX_LIMIT_MB = 8192
MAX_PLIST_BYTES = 262144  # EldenWave30eUiOverlays.inc write limit

# Explicit 13.822 GiB RAM profile overrides (all strictly <= MAX_LIMIT_MB = 8192)
APP_GLOBAL_OVERRIDES = {
    "ActiveSoftMemoryLimit": 4096,
    "InactiveHardMemoryLimit": 4096,
    "ThreadLimit": 1024,
}

DAEMON_OVERRIDES = {
    "com.apple.SpringBoard": {"ActiveSoftMemoryLimit": 1536, "InactiveHardMemoryLimit": 2048},
    "com.apple.backboardd": {"ActiveSoftMemoryLimit": 1024, "InactiveHardMemoryLimit": 1536},
    "org.blu-sharky.adrenoprobed": {"ActiveSoftMemoryLimit": 1024, "InactiveHardMemoryLimit": 1536},
}

XPCSERVICE_OVERRIDES = {
    "com.apple.WebKit.GPU": {"ActiveSoftMemoryLimit": 1024, "InactiveHardMemoryLimit": 1024},
    "com.apple.WebKit.GPU.Development": {"ActiveSoftMemoryLimit": 1024, "InactiveHardMemoryLimit": 1024},
    "com.apple.WebKit.Networking": {"ActiveSoftMemoryLimit": 1024, "InactiveHardMemoryLimit": 1024},
    "com.apple.WebKit.Networking.Development": {"ActiveSoftMemoryLimit": 1024, "InactiveHardMemoryLimit": 1024},
    "com.apple.WebKit.WebContent": {"ActiveSoftMemoryLimit": 4096, "InactiveHardMemoryLimit": 4096},
    "com.apple.WebKit.WebContent.CaptivePortal": {"ActiveSoftMemoryLimit": 2048, "InactiveHardMemoryLimit": 2048},
    "com.apple.WebKit.WebContent.Development": {"ActiveSoftMemoryLimit": 4096, "InactiveHardMemoryLimit": 4096},
    "com.apple.SafariServices.ContentBlockerLoader": {"ActiveSoftMemoryLimit": 256, "InactiveHardMemoryLimit": 256},
}

SYSTEM_APP_OVERRIDES = {
    "com.apple.chrono.WidgetRenderer-Default": {"ActiveSoftMemoryLimit": 256, "InactiveSoftMemoryLimit": 128},
}

EXTENSION_OVERRIDES = {
    "com.apple.Safari.web-extension": {"ActiveHardMemoryLimit": 256, "InactiveHardMemoryLimit": 256},
}


def _validate_limits(proc: str, limits: dict[str, int]) -> None:
    for k, v in limits.items():
        if not isinstance(v, int) or v <= 0:
            raise ValueError(f"{proc}: invalid {k}={v}")
        if k.endswith("MemoryLimit") and v > MAX_LIMIT_MB:
            raise ValueError(f"{proc}: {k}={v} exceeds MAX_LIMIT_MB={MAX_LIMIT_MB}")


def scale_jetsam_v4_16g(base_plist: bytes) -> bytes:
    data = plistlib.loads(base_plist)
    if not isinstance(data, dict) or not isinstance(data.get("Version4"), dict):
        raise ValueError("Invalid Version4 Jetsam plist structure")
    out = copy.deepcopy(data)
    v4 = out["Version4"]

    def apply(section: str, mapping: dict[str, dict[str, int]]) -> None:
        sec = v4.setdefault(section, {})
        ov = sec.setdefault("Override", {})
        for proc, limits in sorted(mapping.items()):
            _validate_limits(f"{section}.{proc}", limits)
            entry = ov.setdefault(proc, {})
            entry.update(limits)

    apply("App", {"Global": APP_GLOBAL_OVERRIDES})
    apply("Daemon", DAEMON_OVERRIDES)
    apply("XPCService", XPCSERVICE_OVERRIDES)
    apply("SystemApp", SYSTEM_APP_OVERRIDES)
    apply("Extension", EXTENSION_OVERRIDES)

    blob = plistlib.dumps(out, fmt=plistlib.FMT_BINARY, sort_keys=True)
    if len(blob) > MAX_PLIST_BYTES:
        raise ValueError(f"Scaled J317 plist too large: {len(blob)} > {MAX_PLIST_BYTES}")
    return blob


class TestJetsam16gScale(unittest.TestCase):
    def test_scale_and_ceiling(self) -> None:
        base = plistlib.dumps({
            "Version4": {
                "App": {"Override": {"Global": {"LogicalWritesLimit": 1024, "ThreadLimit": 512}}},
                "Daemon": {"Override": {"com.apple.SpringBoard": {"ActiveSoftMemoryLimit": 512}}},
                "XPCService": {"Override": {
                    "com.apple.WebKit.GPU": {"ActiveSoftMemoryLimit": 300, "InactiveHardMemoryLimit": 300},
                    "com.apple.WebKit.WebContent": {"ActiveSoftMemoryLimit": -1, "InactiveHardMemoryLimit": -1},
                }},
                "SystemApp": {"Override": {"com.apple.chrono.WidgetRenderer-Default": {"ActiveSoftMemoryLimit": 98}}},
                "Extension": {"Override": {"com.apple.Safari.web-extension": {"ActiveHardMemoryLimit": 80}}},
            }
        }, fmt=plistlib.FMT_BINARY)
        res = plistlib.loads(scale_jetsam_v4_16g(base))["Version4"]
        self.assertEqual(res["App"]["Override"]["Global"]["ActiveSoftMemoryLimit"], 4096)
        self.assertEqual(res["App"]["Override"]["Global"]["LogicalWritesLimit"], 1024)
        self.assertEqual(res["XPCService"]["Override"]["com.apple.WebKit.GPU"]["ActiveSoftMemoryLimit"], 1024)
        self.assertEqual(res["XPCService"]["Override"]["com.apple.WebKit.WebContent"]["ActiveSoftMemoryLimit"], 4096)
        self.assertEqual(res["Daemon"]["Override"]["com.apple.SpringBoard"]["ActiveSoftMemoryLimit"], 1536)
        self.assertEqual(res["SystemApp"]["Override"]["com.apple.chrono.WidgetRenderer-Default"]["ActiveSoftMemoryLimit"], 256)
        self.assertEqual(res["Extension"]["Override"]["com.apple.Safari.web-extension"]["ActiveHardMemoryLimit"], 256)
        with self.assertRaises(ValueError):
            _validate_limits("bad", {"ActiveSoftMemoryLimit": MAX_LIMIT_MB + 1})


if __name__ == "__main__":
    unittest.main(verbosity=2)
