#!/usr/bin/env python3
"""
Stage Switch-lmao ModernADI (ba7e0fb0) + ipadecrypt PR #69 (210a974e) content_*.go
into userland/modern_adi_wp3 inside the isolated y700-fairplay-pager-spike worktree.
Zero Apple private binaries, zero credentials, zero Unicorn static libs.
"""
import pathlib
import shutil
import subprocess

WORKTREE = pathlib.Path(__file__).resolve().parents[2]
Y700_ROOT = WORKTREE.parent.parent
SWITCH_MODERN = Y700_ROOT / "research/ios-on-switch-lmao/drivers/SwitchFairPlay/modern"
IPADECRYPT_REPO = Y700_ROOT / "research/ipadecrypt"
DST = WORKTREE / "userland/modern_adi_wp3"

PR69_FILES = (
    "content.go",
    "content_posix.go",
    "content_rpc.go",
    "content_rpc_test.go",
    "content_streams.go",
    "content_streams_test.go",
    "content_test.go",
)


def main():
    DST.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SWITCH_MODERN / "go.mod", DST / "go.mod")
    shutil.copy2(SWITCH_MODERN / "go.sum", DST / "go.sum")
    shutil.copytree(SWITCH_MODERN / "internal/sap", DST / "internal/sap", dirs_exist_ok=True)
    for fn in PR69_FILES:
        data = subprocess.check_output(
            ["git", "-C", str(IPADECRYPT_REPO), "show", f"210a974e:internal/sap/machine/{fn}"]
        )
        (DST / "internal/sap/machine" / fn).write_bytes(data)
    go_files = sorted(p.name for p in (DST / "internal/sap/machine").glob("*.go"))
    print(f"[PASS] Staged {len(go_files)} Go files into {DST / 'internal/sap/machine'}")


if __name__ == "__main__":
    main()
