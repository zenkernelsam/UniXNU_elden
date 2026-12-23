#!/usr/bin/env python3
"""Inspect ELDEN TrustCache modules and optionally compare two caches."""
import gzip
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from boot_formats import Fat  # type: ignore


def tc_from_image(p: Path) -> bytes:
    raw = p.read_bytes()
    ks = struct.unpack_from("<I", raw, 8)[0]
    dec = gzip.decompress(raw[4096:4096 + ks])
    off = dec.find(b"ELDENRAM   ") - 43
    return Fat(dec[off:]).read("EFI/UniXNU/Payloads/kernel.macho.trustcache")


def parse(tc: bytes):
    n = struct.unpack_from("<I", tc, 0)[0]
    offs = list(struct.unpack_from(f"<{n}I", tc, 4))
    mods = [tc[o:(offs[i + 1] if i + 1 < n else len(tc))] for i, o in enumerate(offs)]
    print("bytes", len(tc), "count", n, "hdr_end", (4 + 4 * n + 15) & ~15, "first_off", offs[0])
    for i, (o, m) in enumerate(zip(offs, mods)):
        kind = struct.unpack_from("<I", m, 0)[0]
        uuid = m[4:20].hex()
        length = struct.unpack_from("<I", m, 20)[0]
        print(i, "off", o, "len", len(m), "kind", kind, "uuid", uuid[:12], "hdrlen", length, "hash", m[24:44].hex(), "tail", m[44:].hex())
    return mods


def main():
    for arg in sys.argv[1:]:
        p = Path(arg)
        print("===", p)
        if p.is_dir():
            for name in ("tc-base.bin", "tc-new.bin", "tc-h26.bin"):
                if (p / name).exists():
                    print("--", name)
                    parse((p / name).read_bytes())
        elif p.is_file() and p.suffix in (".img",):
            parse(tc_from_image(p))
        elif p.is_file():
            parse(p.read_bytes())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
