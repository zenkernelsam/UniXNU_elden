#!/usr/bin/env python3
import gzip, hashlib, struct, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from boot_formats import Fat  # type: ignore

IMAGES = {
    "r8_good": "/root/elden-r86-work/efp-b1-20261220-adhoc-r1/boot-image-r8/boot-signed-efp-fpdec-r1-h27-120hz-pen-efp3.img",
    "r9_fail": "/root/elden-r86-work/efp-b1-20261220-adhoc-console-r1/boot-image-r9/boot-signed-efp-fpdec-r1-h27-120hz-pen-efp3.img",
    "r10_diag": "/root/elden-r86-work/efp-b1-20261220-adhoc-stats-r1/boot-image-r10/boot-signed-efp-fpdec-r1-h27-120hz-pen-efp3.img",
    "r11_console": "/root/elden-r86-work/efp-b1-20261220-consoleout-r1/boot-image-r11/boot-signed-efp-fpdec-r1-h27-120hz-pen-efp3.img",
}

def files(fat):
    out = {}
    def walk(cluster, prefix):
        for name, (c, size, flags) in fat.directory(cluster).items():
            if name in (".", "..") or name.startswith("."):
                continue
            rel = (prefix + "/" + name).lstrip("/")
            if flags & 0x10:
                walk(c, rel)
                out[rel + "/"] = b"DIR"
            else:
                out[rel] = fat.read(rel)
    walk(fat.root_cluster, "")
    return out

allsets = {}
for label, path in IMAGES.items():
    raw = Path(path).read_bytes()
    ks = struct.unpack_from("<I", raw, 8)[0]
    dec = gzip.decompress(raw[4096:4096 + ks])
    off = dec.find(b"ELDENRAM   ") - 43
    allsets[label] = files(Fat(dec[off:]))
    print(label, "files", len(allsets[label]))

base = allsets["r8_good"]
for label in ("r9_fail", "r10_diag", "r11_console"):
    cur = allsets[label]
    diffs = []
    for rel in sorted(set(base) | set(cur)):
        if base.get(rel) != cur.get(rel):
            diffs.append(rel)
    print("== diff r8 vs", label, "==")
    for rel in diffs:
        bh = hashlib.sha256(base[rel]).hexdigest()[:12] if rel in base else "-"
        ch = hashlib.sha256(cur[rel]).hexdigest()[:12] if rel in cur else "-"
        bl = len(base.get(rel, b"")); cl = len(cur.get(rel, b""))
        print(f"  {rel}: r8={bh}/{bl} {label}={ch}/{cl}")
