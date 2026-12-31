#!/usr/bin/env python3
"""Strictly read-only parser/exporter for SHNGDATA PersistOverlay (110g) windows.

Validates:
  - Magic bytes ("SHNGDATA")
  - Version (1), header length (64), CRC32 (bytes 0..59 -> uint32 LE at 60)
  - Optional expected page count / seed SHA-256 hex match
  - Bitmap trailing-zero invariant (no bit set >= pages)
Exports either a JSON summary or extracted present 4 KiB pages into an explicit
output directory. Contains ZERO device/block-write functionality.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import struct
import zlib

MAGIC = b"SHNGDATA"
BLOCK_SIZE = 4096
HEADER_BYTES = 64
VERSION = 1


def bitmap_blocks(pages: int) -> int:
    return (pages + (BLOCK_SIZE * 8 - 1)) // (BLOCK_SIZE * 8)


def window_blocks(pages: int) -> int:
    return 1 + bitmap_blocks(pages) + pages


def parse_header(hdr_block: bytes) -> dict:
    if len(hdr_block) < HEADER_BYTES:
        raise ValueError(f"header block too short: {len(hdr_block)} < {HEADER_BYTES}")
    if hdr_block[:8] != MAGIC:
        raise ValueError(f"bad magic: {hdr_block[:8]!r}")
    ver, hlen = struct.unpack_from("<II", hdr_block, 8)
    pages = struct.unpack_from("<Q", hdr_block, 16)[0]
    seed = hdr_block[24:56]
    gen, stored_crc = struct.unpack_from("<II", hdr_block, 56)
    calc_crc = zlib.crc32(hdr_block[:60]) & 0xFFFFFFFF
    if ver != VERSION:
        raise ValueError(f"unsupported version: {ver}")
    if hlen != HEADER_BYTES:
        raise ValueError(f"unexpected header length: {hlen}")
    if stored_crc != calc_crc:
        raise ValueError(f"header CRC mismatch: stored=0x{stored_crc:08x} calc=0x{calc_crc:08x}")
    if pages == 0:
        raise ValueError("overlay header declares 0 pages")
    return {
        "magic": MAGIC.decode("ascii"),
        "version": ver,
        "header_bytes": hlen,
        "pages": pages,
        "seed_sha256": seed.hex(),
        "generation": gen,
        "crc32": f"0x{stored_crc:08x}",
        "bitmap_blocks": bitmap_blocks(pages),
        "window_blocks": window_blocks(pages),
    }


def export_overlay_readonly(
    src_path: pathlib.Path,
    out_dir: pathlib.Path | None = None,
    expect_pages: int | None = None,
    expect_seed_hex: str | None = None,
) -> dict:
    size = src_path.stat().st_size
    if size < BLOCK_SIZE:
        raise ValueError(f"overlay image too small: {size} B")
    with src_path.open("rb") as f:
        hdr_block = f.read(BLOCK_SIZE)
        info = parse_header(hdr_block)
        pages = info["pages"]
        if expect_pages is not None and pages != expect_pages:
            raise ValueError(f"page count mismatch: got {pages}, expected {expect_pages}")
        if expect_seed_hex is not None and info["seed_sha256"] != expect_seed_hex.lower():
            raise ValueError(f"seed mismatch: got {info['seed_sha256']}, expected {expect_seed_hex.lower()}")
        bb = info["bitmap_blocks"]
        min_bytes = (1 + bb) * BLOCK_SIZE
        if size < min_bytes:
            raise ValueError(f"overlay truncated before bitmap end: {size} < {min_bytes}")
        bitmap = f.read(bb * BLOCK_SIZE)
        # Enforce trailing-zero invariant beyond `pages`.
        for bit_idx in range(pages, bb * BLOCK_SIZE * 8):
            if (bitmap[bit_idx >> 3] >> (bit_idx & 7)) & 1:
                raise ValueError(f"bitmap trailing bit set at index {bit_idx} >= {pages}")
        present_indices = [
            i for i in range(pages) if (bitmap[i >> 3] >> (i & 7)) & 1
        ]
        info["source_bytes"] = size
        info["present_pages"] = len(present_indices)
        info["exported_pages"] = 0
        info["present_sha256"] = []
        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            data_base = (1 + bb) * BLOCK_SIZE
            for i in present_indices:
                off = data_base + i * BLOCK_SIZE
                if off + BLOCK_SIZE > size:
                    raise ValueError(f"overlay truncated at present page {i}: need {off + BLOCK_SIZE}, have {size}")
                f.seek(off)
                page_bytes = f.read(BLOCK_SIZE)
                (out_dir / f"page-{i:08d}.bin").write_bytes(page_bytes)
                info["present_sha256"].append({
                    "page": i,
                    "sha256": hashlib.sha256(page_bytes).hexdigest(),
                })
                info["exported_pages"] += 1
            (out_dir / "summary.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


def build_synthetic_overlay(path: pathlib.Path, pages: int, seed: bytes, present: dict[int, bytes], gen: int = 1) -> None:
    """Helper used exclusively by --selftest on a temp file."""
    assert len(seed) == 32
    bb = bitmap_blocks(pages)
    hdr = bytearray(BLOCK_SIZE)
    hdr[:8] = MAGIC
    struct.pack_into("<IIQ", hdr, 8, VERSION, HEADER_BYTES, pages)
    hdr[24:56] = seed
    struct.pack_into("<I", hdr, 56, gen)
    crc = zlib.crc32(hdr[:60]) & 0xFFFFFFFF
    struct.pack_into("<I", hdr, 60, crc)
    bm = bytearray(bb * BLOCK_SIZE)
    for idx in present:
        assert 0 <= idx < pages
        bm[idx >> 3] |= 1 << (idx & 7)
    data = bytearray(pages * BLOCK_SIZE)
    for idx, blob in present.items():
        assert len(blob) == BLOCK_SIZE
        data[idx * BLOCK_SIZE:(idx + 1) * BLOCK_SIZE] = blob
    path.write_bytes(bytes(hdr) + bytes(bm) + bytes(data))


def selftest() -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tdir = pathlib.Path(td)
        img = tdir / "ov.bin"
        out = tdir / "out"
        seed = bytes(range(32))
        p0 = b"\xA5" * BLOCK_SIZE
        p7 = b"\x5A" * BLOCK_SIZE
        build_synthetic_overlay(img, pages=16, seed=seed, present={0: p0, 7: p7}, gen=3)
        info = export_overlay_readonly(img, out, expect_pages=16, expect_seed_hex=seed.hex())
        assert info["generation"] == 3
        assert info["present_pages"] == 2
        assert info["exported_pages"] == 2
        assert (out / "page-00000000.bin").read_bytes() == p0
        assert (out / "page-00000007.bin").read_bytes() == p7
        # Negative test: corrupt trailing bit past `pages`.
        raw = bytearray(img.read_bytes())
        raw[BLOCK_SIZE + (16 >> 3)] |= 1 << (16 & 7)
        bad = tdir / "bad.bin"
        bad.write_bytes(raw)
        try:
            export_overlay_readonly(bad)
            raise AssertionError("expected trailing-bit rejection")
        except ValueError:
            pass
    print("PASS export_persist_overlay_110g selftest")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=pathlib.Path, help="Read-only SHNGDATA overlay image file")
    ap.add_argument("--out-dir", type=pathlib.Path, help="Optional export directory for present 4 KiB pages + summary.json")
    ap.add_argument("--expect-pages", type=int)
    ap.add_argument("--expect-seed-hex", type=str)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.input:
        ap.error("--input is required unless --selftest is given")
    info = export_overlay_readonly(args.input, args.out_dir, args.expect_pages, args.expect_seed_hex)
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
