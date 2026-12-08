#!/usr/bin/env python3
"""
Throttle com.apple.fairplayd.* in iPadOS 17 (21H461) launchd.plist catalog:
  - KeepAlive = False
  - ThrottleInterval = 600 (10 minutes)
Eliminates fairplayd spin-loop CPU burn when no FairPlayIOKitUserClient exists,
without touching or cracking FairPlay binaries (100% DMCA compliant).
"""
import copy
import plistlib
import unittest

FAIRPLAYD_PREFIX = "com.apple.fairplayd."
FAIRPLAYD_THROTTLE_SECONDS = 600


def throttle_fairplayd_catalog_dict(catalog: dict) -> int:
    """Mutates LaunchDaemons entries in-place; returns number of fairplayd jobs throttled."""
    daemons = catalog.get("LaunchDaemons")
    if not isinstance(daemons, dict):
        return 0
    count = 0
    for entry in daemons.values():
        if not isinstance(entry, dict):
            continue
        label = entry.get("Label")
        if isinstance(label, str) and label.startswith(FAIRPLAYD_PREFIX):
            entry["KeepAlive"] = False
            entry["ThrottleInterval"] = FAIRPLAYD_THROTTLE_SECONDS
            count += 1
    return count


def throttle_fairplayd_catalog_bytes(raw_plist: bytes) -> tuple[bytes, int]:
    """Round-trip binary plist catalog, throttling only com.apple.fairplayd.* jobs."""
    data = plistlib.loads(raw_plist)
    before = copy.deepcopy(data)
    count = throttle_fairplayd_catalog_dict(data)
    out = plistlib.dumps(data, fmt=plistlib.FMT_BINARY)
    # Verify non-fairplayd jobs were not altered
    after = plistlib.loads(out)
    for k, v in before.get("LaunchDaemons", {}).items():
        if isinstance(v, dict) and str(v.get("Label", "")).startswith(FAIRPLAYD_PREFIX):
            continue
        assert after["LaunchDaemons"][k] == v, f"Non-fairplayd job mutated: {k}"
    return out, count


class TestFairplaydThrottle(unittest.TestCase):
    def test_throttles_only_fairplayd_and_preserves_other_jobs(self):
        sample = {
            "LaunchDaemons": {
                "/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist": {
                    "Label": "com.apple.fairplayd.H2",
                    "KeepAlive": True,
                    "ProgramArguments": ["/usr/sbin/fairplayd.H2"],
                },
                "/System/Library/LaunchDaemons/com.apple.locationd.plist": {
                    "Label": "com.apple.locationd",
                    "KeepAlive": True,
                    "ProgramArguments": ["/usr/libexec/locationd"],
                },
            }
        }
        raw = plistlib.dumps(sample, fmt=plistlib.FMT_BINARY)
        patched_raw, n = throttle_fairplayd_catalog_bytes(raw)
        self.assertEqual(n, 1)
        patched = plistlib.loads(patched_raw)
        fp = patched["LaunchDaemons"]["/System/Library/LaunchDaemons/com.apple.fairplayd.H2.plist"]
        self.assertIs(fp["KeepAlive"], False)
        self.assertEqual(fp["ThrottleInterval"], 600)
        loc = patched["LaunchDaemons"]["/System/Library/LaunchDaemons/com.apple.locationd.plist"]
        self.assertIs(loc["KeepAlive"], True)
        self.assertNotIn("ThrottleInterval", loc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
