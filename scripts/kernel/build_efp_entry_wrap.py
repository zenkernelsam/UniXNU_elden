#!/usr/bin/env python3
"""Generate entry_plan.json and run prepare_v91_entry.py for an EFP relink dir."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    out_dir = Path(os.environ["EFP_OUT"])
    k = out_dir / "kernel.macho"
    if not k.exists():
        raise SystemExit(f"missing {k}")
    plan = out_dir / "kernel.json"
    if not plan.exists():
        raise SystemExit(f"missing {plan}")
    prep = Path(__file__).resolve().parents[2] / "tools" / "prepare_v91_entry.py"
    subprocess.run(
        [sys.executable, str(prep), "--kernel", str(k), "--plan", str(plan), "--output", str(out_dir / "entry")],
        check=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
