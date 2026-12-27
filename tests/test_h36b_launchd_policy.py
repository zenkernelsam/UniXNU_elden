"""Host unit test for Wave 14.1B minimal launchd.plist hardening & EDR 1.0x lock."""
from __future__ import annotations

import copy
import plistlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "drivers/EldenGpu"))

import h36b_launchd_policy as pol  # noqa: E402
import Phase15LaunchSource as p15  # noqa: E402


def make_fixture() -> dict:
    return {
        "LaunchDaemons": {
            "/System/Library/LaunchDaemons/com.apple.nearbyd.plist": {
                "Label": "com.apple.nearbyd",
                "KeepAlive": {"Crashed": True},
                "MachServices": {"com.apple.nearbyd.xpc.beacon": True},
                "LaunchEvents": {"x": {}},
                "EnvironmentVariables": {"MallocStackLoggingDirectory": "/var/mobile/tmp/com.apple.nearbyd"},
            },
            "/System/Library/LaunchDaemons/com.apple.driverkitd.plist": {
                "Label": "com.apple.driverkitd",
                "RunAtLoad": True,
                "MachServices": {
                    "com.apple.DriverKitExtensionServer": True,
                    "com.apple.KernelManagementPingServer": {"HostSpecialPort": 15},
                },
            },
            "/System/Library/LaunchDaemons/com.apple.powerlogHelperd.plist": {
                "Label": "com.apple.powerlogHelperd",
                "MachServices": {"com.apple.PerfPowerMetricMonitor.xpc": True},
            },
            "/System/Library/LaunchDaemons/com.apple.followupd.plist": {
                "Label": "com.apple.followupd",
                "MachServices": {"com.apple.corefollowup.agent": True},
            },
            "/System/Library/LaunchDaemons/com.apple.appleidsetupd.plist": {
                "Label": "com.apple.appleidsetupd",
                "MachServices": {"com.apple.appleidsetup.xpc": True},
            },
            "/System/Library/LaunchDaemons/com.apple.dmd.plist": {
                "Label": "com.apple.dmd",
                "RunAtLoad": False,
                "MachServices": {"com.apple.dmd": True},
            },
            "/System/Library/LaunchDaemons/com.apple.PerfPowerServices.plist": {
                "Label": "com.apple.PerfPowerServices",
                "KeepAlive": True,
                "MachServices": {"com.apple.powerlog-GRRRR-Lite": True},
            },
            "/System/Library/LaunchDaemons/com.apple.backboardd.plist": {
                "Label": "com.apple.backboardd",
                "RunAtLoad": True,
                "KeepAlive": True,
                "EnvironmentVariables": {
                    "NM_V2_COHERENT_CLIENT_IOSURFACE": "0",
                    "NM_V2_GCD_COMPLETION": "0",
                    "NM_V2_GL_ASYNC_COMMIT": "0",
                    "NM_V2_SKIP_WC_IMPORT_MAINT": "1",
                    "NM_V2_ZERO_FULL_DESC_SLICE": "0",
                },
            },
            "/System/Library/LaunchDaemons/com.apple.SpringBoard.plist": {
                "Label": "com.apple.SpringBoard",
                "RunAtLoad": True,
                "KeepAlive": True,
                "EnvironmentVariables": {
                    "CA_ASSERT_MAIN_THREAD_TRANSACTIONS": "1",
                },
            },
        }
    }


def main() -> None:
    src = make_fixture()
    src_copy = copy.deepcopy(src)
    out = pol.apply_h36b_launchd_policy(src)
    assert src == src_copy, "Input dict must not be mutated"

    lds = out["LaunchDaemons"]
    # driverkitd (HostSpecialPort 15) and powerlogHelperd MUST stay byte-for-byte unchanged
    assert lds["/System/Library/LaunchDaemons/com.apple.driverkitd.plist"] == src["LaunchDaemons"]["/System/Library/LaunchDaemons/com.apple.driverkitd.plist"]
    assert lds["/System/Library/LaunchDaemons/com.apple.powerlogHelperd.plist"] == src["LaunchDaemons"]["/System/Library/LaunchDaemons/com.apple.powerlogHelperd.plist"]

    # nearbyd keeps MachServices & LaunchEvents, only KeepAlive=False
    nb = lds[pol.NEARBYD_KEY]
    assert nb["KeepAlive"] is False
    assert nb.get("Disabled") is not True
    assert nb["MachServices"] == src["LaunchDaemons"][pol.NEARBYD_KEY]["MachServices"]
    assert nb["LaunchEvents"] == src["LaunchDaemons"][pol.NEARBYD_KEY]["LaunchEvents"]

    for key in pol.PROTECTED_DAEMONS:
        assert key in lds
        assert lds[key].get("Disabled") is not True

    bb_env = lds[pol.BACKBOARDD_KEY]["EnvironmentVariables"]
    assert bb_env["NM_V2_SKIP_WC_IMPORT_MAINT"] == "1"
    assert bb_env["NM_V2_COHERENT_CLIENT_IOSURFACE"] == "0"
    for k, v in pol.BACKBOARDD_EDR_ENV.items():
        assert bb_env[k] == v, (k, bb_env.get(k))

    sb_env = lds[pol.SPRINGBOARD_KEY]["EnvironmentVariables"]
    assert sb_env["CA_ASSERT_MAIN_THREAD_TRANSACTIONS"] == "1"
    for k, v in pol.SPRINGBOARD_EDR_ENV.items():
        assert sb_env[k] == v, (k, sb_env.get(k))

    # Idempotency check
    out2 = pol.apply_h36b_launchd_policy(out)
    assert out2 == out

    # Fail-closed check when driverkitd or followupd is disabled or missing
    for bad_key in ("/System/Library/LaunchDaemons/com.apple.driverkitd.plist", "/System/Library/LaunchDaemons/com.apple.followupd.plist"):
        bad_dis = copy.deepcopy(src)
        bad_dis["LaunchDaemons"][bad_key]["Disabled"] = True
        try:
            pol.apply_h36b_launchd_policy(bad_dis)
            raise AssertionError(f"Should reject disabled {bad_key}")
        except ValueError:
            pass

    bad_miss = copy.deepcopy(src)
    del bad_miss["LaunchDaemons"]["/System/Library/LaunchDaemons/com.apple.dmd.plist"]
    try:
        pol.apply_h36b_launchd_policy(bad_miss)
        raise AssertionError("Should reject missing dmd")
    except ValueError:
        pass

    # Detached ad-hoc signature round-trip
    blob = plistlib.dumps(out, fmt=plistlib.FMT_BINARY)
    sig, cdh = p15.sign_detached_adhoc(blob, "org.unixnu.elden.p2.wireless.launchd-cache")
    assert len(sig) > 0 and len(cdh) == 40
    sig2, cdh2 = p15.sign_detached_adhoc(blob, "org.unixnu.elden.p2.wireless.launchd-cache")
    assert sig == sig2 and cdh == cdh2

    print("PASS: test_h36b_launchd_policy")


if __name__ == "__main__":
    main()
