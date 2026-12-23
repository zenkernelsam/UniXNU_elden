#!/usr/bin/env python3
"""Boot-args sanitization and NR-7 strict-AMFI hygiene audit helpers.

Pure stdlib module shared by pack_efp_fpdec_boot.py and verify_r11_image.py.
"""
from __future__ import annotations

import re

# Tokens that must NOT appear in strict-amfi / production NO-RISK-IPA boot-args (NR-7).
# Note: `no-lc=1` is intentionally preserved on iPadOS 21H461 (see upstream
# `patches/xnu/zzyc-owner-skip-launch-constraints.patch:17-28`): removing it causes
# Launch Constraint Violation on owner-trusted/ad-hoc platform daemons at boot.
STRICT_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("amfi_get_out_of_my_way", re.compile(r"^amfi_get_out_of_my_way(?:=.*)?$")),
    ("debug", re.compile(r"^debug=.*$")),
    ("elden-usb-debug", re.compile(r"^elden-usb-debug(?:=.*)?$")),
    ("elden-debug-session", re.compile(r"^elden-debug-session=.*$")),
    ("elden-cs-skip=1", re.compile(r"^elden-cs-skip=1$")),
    ("cs_enforcement_disable", re.compile(r"^cs_enforcement_disable(?:=.*)?$")),
)


def audit_boot_args(args: str) -> dict[str, object]:
    """Inspect boot-args string against NR-7 strict-AMFI production requirements."""
    tokens = args.split()
    forbidden: list[str] = []
    for tok in tokens:
        for _name, pat in STRICT_FORBIDDEN_PATTERNS:
            if pat.match(tok):
                forbidden.append(tok)
                break
    cs_skip_zero = "elden-cs-skip=0" in tokens
    return {
        "strict_amfi_pass": (len(forbidden) == 0) and cs_skip_zero,
        "cs_skip_zero": cs_skip_zero,
        "forbidden_tokens": forbidden,
    }


def sanitize_boot_args(
    old_args: str,
    *,
    deadline_sec: str = "300",
    cs_skip_zero: bool = False,
    boot_profile: str = "bringup",
    extra_suffix: str = "efp=3",
) -> tuple[str, list[str]]:
    """Build target boot-args from base template args.

    boot_profile:
      - "bringup": preserves historical bring-up debug flags (default).
      - "strict-amfi" / "prod": forces elden-cs-skip=0 and strips NR-7 forbidden
        AMFI-relaxation and debug tokens.
    """
    profile = boot_profile.strip().lower()
    if profile not in ("bringup", "strict-amfi", "prod"):
        raise ValueError(f"unsupported EFP_BOOT_PROFILE: {boot_profile!r}")
    strict = profile in ("strict-amfi", "prod")

    patched = re.sub(r"\belden-return-fastboot(?!=)\b", "elden-return-fastboot=1", old_args)
    if not strict:
        patched = re.sub(r"\belden-usb-debug(?!=)\b", "elden-usb-debug=1", patched)

    if deadline_sec and deadline_sec != "0":
        patched = re.sub(r"\belden-autoreturn=\d+\b", f"elden-deadline={deadline_sec}", patched)
        if "elden-deadline=" not in patched:
            patched += f" elden-deadline={deadline_sec}"

    if cs_skip_zero or strict:
        if re.search(r"\belden-cs-skip=\S+\b", patched):
            patched = re.sub(r"\belden-cs-skip=\S+\b", "elden-cs-skip=0", patched)
        else:
            patched += " elden-cs-skip=0"

    stripped: list[str] = []
    if strict:
        kept: list[str] = []
        for tok in patched.split():
            if any(pat.match(tok) for _name, pat in STRICT_FORBIDDEN_PATTERNS):
                stripped.append(tok)
            else:
                kept.append(tok)
        patched = " ".join(kept)

    if extra_suffix:
        tokens = patched.split()
        if extra_suffix not in tokens:
            patched = f"{patched} {extra_suffix}".strip()

    return patched, stripped
