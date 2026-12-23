#!/usr/bin/env python3
"""Print selected job metadata from the embedded ELDEN launchd cache header."""
from __future__ import annotations

import plistlib
import re
import sys
from pathlib import Path


def main() -> int:
    p = Path(sys.argv[1])
    txt = p.read_text("utf-8")
    m = re.search(r"const\s+uint8_t\s+elden_wifi_launch_cache\s*\[\s*\d*\s*\]\s*=\s*\{([^}]+)\};", txt, re.S)
    if not m:
        raise SystemExit("cache array not found")
    data = bytes(int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]+|\d+", m.group(1)))
    d = plistlib.loads(data)
    jobs = d.get("LaunchDaemons", {})
    print("cache_bytes", len(data), "jobs", len(jobs))
    for key, job in jobs.items():
        label = str(job.get("Label", ""))
        args = job.get("ProgramArguments", job.get("Program", []))
        if isinstance(args, str):
            args = [args]
        text = " ".join(map(str, args)) if isinstance(args, list) else str(args)
        if any(tok in (label + " " + text).lower() for tok in ("unixnu", "elden", "bluetool", "appregd", "adrenoprobe", "fpdec")):
            print("KEY", key)
            print("  Label", label, "UserName", job.get("UserName", "<root/default>"), "RunAtLoad", job.get("RunAtLoad"))
            print("  Args", text[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
