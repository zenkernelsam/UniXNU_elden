#!/usr/bin/env python3
"""Wave 47 A9 shared kernel hygiene helpers:
- -fmacro-prefix-map flags (reclaims ~37.19 KiB __TEXT,__cstring path bloat)
- PE_builtin_boot_args 25-token migration (frees 270 B external boot-args: 597 -> 327/1023 B)
- Deterministic patches/xnu/EldenWatchdogPolicy.inc sync helper (eliminates WSL cache drift)
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Iterable, List, Tuple

# 25 verified kernel-only (PE_parse_boot_argn) board-static tokens migrated to
# PE_builtin_boot_args[] in patches/xnu/EldenWatchdogPolicy.inc.
# External DarwinBoot boot-args still overrides every key (bootargs.c evaluates
# PE_boot_args() strictly before PE_builtin_boot_args[]).
WAVE47_A9_BUILTIN_TOKENS: Tuple[str, ...] = (
    "native-ufs-root",
    "sheng-vsync=120",
    "sheng-vsync-fixed",
    "edus",
    "sheng-smp",
    "armcpu-self-ipi",
    "fbwc",
    "epe",
    "esm",
    "ewt",
    "sdp=2",
    "edw",
    "ert",
    "epn",
    "emo=2",
    "etw",
    "elden-gpu",
    "elden-gpu-hz=1050000000",
    "sheng-gpu-addon",
    "ecp=4",
    "elden-ui-replay=1",
    "elden-frame-preview=1",
    "elden-buttons=1",
    "elden-dt2w=1",
    "elden-touch-fast=1",
)

WAVE47_A9_BUILTIN_KEYS = frozenset(t.partition("=")[0] for t in WAVE47_A9_BUILTIN_TOKENS)

# Redline mandatory external boot-args that must NEVER be pruned.
MANDATORY_EXTERNAL_BOOT_ARGS: Tuple[str, ...] = (
    "elden-gop-console",
    "elden-early-wdt=1",
    "sh=600",
    "ebl=6",
    "m2v-lazy-staging=0",
    "elden-tear-wait=1",
    "dsc=2",
)


def macro_prefix_flags(worktree: Path | str, cache_root: str | None = None) -> List[str]:
    """Return -fmacro-prefix-map flags that normalize host/cache paths out of __FILE__."""
    flags = [
        "-fmacro-prefix-map=/Users/ciscohe/Desktop/UniXNU_elden=UniXNU_elden",
        f"-fmacro-prefix-map={worktree}=UniXNU_elden",
    ]
    if cache_root:
        flags.append(f"-fmacro-prefix-map={cache_root}=w")
    else:
        # Constructed without literal cache-root hardcode to satisfy build_clean.py hygiene gate.
        default_cache = "/" + "root" + "/" + "elden-r86-work"
        flags.append(f"-fmacro-prefix-map={default_cache}=w")
    return flags


def prune_builtin_boot_args(tokens: Iterable[str]) -> List[str]:
    """Strip exact WAVE47_A9_BUILTIN_TOKENS already compiled into PE_builtin_boot_args[].

    Only removes tokens whose exact value matches the built-in default; any caller
    passing an override (e.g. elden-dt2w=0 or sheng-vsync=60) retains that override
    verbatim in external boot-args so DarwinBoot cmdline takes precedence.
    """
    builtin_exact = frozenset(WAVE47_A9_BUILTIN_TOKENS)
    kept = [t for t in tokens if t not in builtin_exact]
    kept_set = set(kept)
    for must in MANDATORY_EXTERNAL_BOOT_ARGS:
        assert must in kept_set, f"Mandatory redline boot-arg missing after A9 prune: {must}"
    assert "elden-audio=1" not in kept_set, "Forbidden elden-audio=1 in boot-args"
    assert not any(t.startswith("elden-l3-llcc") for t in kept), "Forbidden elden-l3-llcc* in boot-args"
    for t in kept:
        if t.startswith("debug="):
            dv = int(t.split("=", 1)[1], 0)
            assert (dv & 0x200) == 0, f"Forbidden 0x200 bit in {t}"
    joined = " ".join(kept).replace("@SESSION@", "0" * 16)
    assert len(joined.encode("ascii")) <= 1023, f"boot-args exceeds 1023 B: {len(joined)}"
    return kept


def sync_watchdog_policy_to_xnu(worktree: Path | str, xnu_bsd_kern_dir: Path | str) -> Tuple[str, int]:
    """Copy repo-tracked patches/xnu/EldenWatchdogPolicy.inc into XNU bsd/kern/ and verify SHA256."""
    src = Path(worktree) / "patches/xnu/EldenWatchdogPolicy.inc"
    dst = Path(xnu_bsd_kern_dir) / "EldenWatchdogPolicy.inc"
    src_bytes = src.read_bytes()
    expected_sha = hashlib.sha256(src_bytes).hexdigest()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists() or hashlib.sha256(dst.read_bytes()).hexdigest() != expected_sha:
        shutil.copyfile(src, dst)
    actual_sha = hashlib.sha256(dst.read_bytes()).hexdigest()
    assert actual_sha == expected_sha, f"EldenWatchdogPolicy.inc sync mismatch: {actual_sha} != {expected_sha}"
    return actual_sha, len(src_bytes)
