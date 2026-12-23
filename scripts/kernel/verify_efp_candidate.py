#!/usr/bin/env python3
"""Verify an EFP kernel candidate output directory (prelink 30/30 + hashes)."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from link_v91_kernel import verify_original_executables  # type: ignore


def main() -> int:
    out = Path(sys.argv[1])
    meta = json.loads((out / "kernel.json").read_text())
    orig = json.loads(Path("/root/elden-r86-work/stage6-r2/kernel/kernel.json").read_text())
    print("prelink_original_executables=", verify_original_executables(out / "kernel.macho", meta, orig["original_executable_sha256"]))
    for name in ("native.macho", "kernel.macho", "kernel.json", "entry/kernel.macho"):
        p = out / name
        if p.exists():
            print(name, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
