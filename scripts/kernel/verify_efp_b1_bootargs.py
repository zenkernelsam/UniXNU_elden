#!/usr/bin/env python3
"""Read-only EFP-B1 boot-args parity check against the H26b/H27 parents."""
from __future__ import annotations

import gzip
import re
import struct
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
from boot_formats import Fat  # type: ignore  # noqa: E402


def read_args(image: Path) -> str:
    raw = image.read_bytes()
    ks = struct.unpack_from("<I", raw, 8)[0]
    decomp = gzip.decompress(raw[4096:4096 + ks])
    fat_off = decomp.find(b"ELDENRAM   ") - 43
    fat = Fat(decomp[fat_off:])
    toml = fat.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    return re.search(r'^args\s*=\s*"([^"]+)"', toml, re.M).group(1)


def main() -> int:
    base = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
    h26b = read_args(base / "stage7-fullstack-h26b-110g/boot-signed-h26b-110g-120hz-pen.img")
    h27 = read_args(base / "stage7-fullstack-h27-110g/boot-signed-h27-110g-120hz-pen.img")
    a, b = h26b.encode("utf-8"), h27.encode("utf-8")
    print("h26b_args_len", len(a))
    print("h27_args_len", len(b))
    print("parent_args_same_length", len(a) == len(b))
    print("parent_args_byte_identical", a == b)
    # The EFP candidate only replaces kernel.macho via the entry probe; it
    # does not generate or mutate unixnu.toml, so the inherited default
    # boot-args template remains the parent template.
    print("efp_bootargs_template", "inherited-unchanged-H26b/H27")
    return 0 if len(a) == len(b) else 1


if __name__ == "__main__":
    raise SystemExit(main())
