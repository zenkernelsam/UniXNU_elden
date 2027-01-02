"""Wave 14.1B signed launchd.plist hardening and QuartzCore 1.0x EDR lock."""
from __future__ import annotations

import copy

NEARBYD_KEY = "/System/Library/LaunchDaemons/com.apple.nearbyd.plist"
KEEPALIVE_FALSE_EXTRA_KEYS: tuple[str, ...] = (
    "/System/Library/LaunchDaemons/com.apple.backupd.plist",
    "/System/Library/LaunchDaemons/com.apple.mobileaccessoryupdater.plist",
)

PROTECTED_DAEMONS: tuple[str, ...] = (
    "/System/Library/LaunchDaemons/com.apple.driverkitd.plist",
    "/System/Library/LaunchDaemons/com.apple.followupd.plist",
    "/System/Library/LaunchDaemons/com.apple.appleidsetupd.plist",
    "/System/Library/LaunchDaemons/com.apple.dmd.plist",
    "/System/Library/LaunchDaemons/com.apple.PerfPowerServices.plist",
    "/System/Library/LaunchDaemons/com.apple.backboardd.plist",
    "/System/Library/LaunchDaemons/com.apple.SpringBoard.plist",
)

BACKBOARDD_EDR_ENV: dict[str, str] = {
    "CA_DISPLAY_EDR_HEADROOM": "1",
    "CA_FRAMEBUFFER_EDR_HEADROOM": "1",
    "CA_FP16_MIN_HEADROOM": "1e30",
    "CA_ALLOW_EDR_MIRRORING": "0",
    "CA_USE_IOMFB_EDRFACTOR": "0",
}

SPRINGBOARD_EDR_ENV: dict[str, str] = {
    "CA_DISPLAY_EDR_HEADROOM": "1",
    "CA_USE_IOMFB_EDRFACTOR": "0",
}

BACKBOARDD_KEY = "/System/Library/LaunchDaemons/com.apple.backboardd.plist"
SPRINGBOARD_KEY = "/System/Library/LaunchDaemons/com.apple.SpringBoard.plist"


def apply_h36b_launchd_policy(ld_dict: dict) -> dict:
    """Return a copy of the launchd.plist root dict with minimal Wave 14.1B hardening.

    - Leaves com.apple.driverkitd.plist (HostSpecialPort 15) and
      com.apple.powerlogHelperd.plist completely untouched.
    - For com.apple.nearbyd.plist, only sets KeepAlive=False (stops crash-loop
      respawn without disabling or stripping MachServices/LaunchEvents).
    - Asserts protected core daemons are present and not Disabled=True.
    - Injects QuartzCore 1.0x EDR headroom lock env vars on backboardd & SpringBoard
      while preserving all existing EnvironmentVariables keys (e.g. NM_V2_*, CA_ASSERT_*).
    - 100% idempotent.
    """
    if "LaunchDaemons" not in ld_dict or not isinstance(ld_dict["LaunchDaemons"], dict):
        raise ValueError("launchd.plist missing LaunchDaemons dict")

    out = copy.deepcopy(ld_dict)
    lds = out["LaunchDaemons"]

    if NEARBYD_KEY in lds:
        lds[NEARBYD_KEY]["KeepAlive"] = False
    for extra_key in KEEPALIVE_FALSE_EXTRA_KEYS:
        if extra_key in lds and isinstance(lds[extra_key], dict):
            lds[extra_key]["KeepAlive"] = False

    for key in PROTECTED_DAEMONS:
        if key not in lds:
            raise ValueError(f"Protected daemon missing from launchd.plist: {key}")
        if lds[key].get("Disabled") is True:
            raise ValueError(f"Protected daemon must not be Disabled: {key}")

    bb_env = dict(lds[BACKBOARDD_KEY].get("EnvironmentVariables") or {})
    bb_env.update(BACKBOARDD_EDR_ENV)
    lds[BACKBOARDD_KEY]["EnvironmentVariables"] = bb_env

    sb_env = dict(lds[SPRINGBOARD_KEY].get("EnvironmentVariables") or {})
    sb_env.update(SPRINGBOARD_EDR_ENV)
    lds[SPRINGBOARD_KEY]["EnvironmentVariables"] = sb_env

    return out
