#!/usr/bin/env python3
"""Small DBRDISK1 v1 unpack/pack helper for ELDEN packed APFS seeds.

Format matches tools/build_v91_data_seed.py::pack:
  header: <8sIIQQ  (b'DBRDISK1', version=1, page=4096, logical_bytes, extent_count)
  extents: extent_count * <QQ  (byte_offset, byte_length)
  data: concatenated nonzero extent bytes
"""
from __future__ import annotations

import argparse
import os
import struct
from pathlib import Path


def unpack(src: Path, dst: Path) -> None:
    if dst.exists():
        raise SystemExit(f"refusing to overwrite {dst}")
    with src.open("rb") as f:
        head = f.read(32)
        magic, ver, page, logical, count = struct.unpack("<8sIIQQ", head)
        if (magic, ver, page) != (b"DBRDISK1", 1, 4096) or not 0 < count <= 65536:
            raise SystemExit("invalid DBRDISK1 header")
        extents = [struct.unpack("<QQ", f.read(16)) for _ in range(count)]
        if any(start + length > logical or length == 0 or length % page for start, length in extents):
            raise SystemExit("invalid extent geometry")
        with dst.open("xb") as out:
            out.truncate(logical)
            for start, length in extents:
                data = f.read(length)
                if len(data) != length:
                    raise SystemExit("truncated packed data")
                out.seek(start)
                out.write(data)
    print(f"unpacked {src} -> {dst} logical={logical} extents={count}")


def pack(src: Path, dst: Path) -> None:
    if dst.exists():
        raise SystemExit(f"refusing to overwrite {dst}")
    extents = []
    offset = 0
    with src.open("rb") as f, dst.open("xb") as out:
        zero = bytes(4096)
        data_parts = []
        while True:
            block = f.read(4096)
            if not block:
                break
            if len(block) != 4096:
                raise SystemExit("raw image size is not page aligned")
            if block != zero:
                if extents and extents[-1][0] + extents[-1][1] == offset:
                    extents[-1][1] += 4096
                else:
                    extents.append([offset, 4096])
                data_parts.append(block)
            offset += 4096
        if not extents:
            raise SystemExit("empty raw image")
        out.write(struct.pack("<8sIIQQ", b"DBRDISK1", 1, 4096, offset, len(extents)))
        for start, length in extents:
            out.write(struct.pack("<QQ", start, length))
        for block in data_parts:
            out.write(block)
    print(f"packed {src} -> {dst} logical={offset} extents={len(extents)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("unpack", "pack"):
        p = sub.add_parser(name)
        p.add_argument("src", type=Path)
        p.add_argument("dst", type=Path)
    a = ap.parse_args()
    if a.cmd == "unpack":
        unpack(a.src, a.dst)
    else:
        pack(a.src, a.dst)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
