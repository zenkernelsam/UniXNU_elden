#!/usr/bin/env python3
import gzip, hashlib, os, plistlib, re, struct, sys, zlib
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "tools")]
from boot_formats import Fat  # type: ignore
from boot_args_hygiene import audit_boot_args  # type: ignore

cli_args = [a for a in sys.argv[1:] if a != "--strict-amfi"]
strict_amfi = ("--strict-amfi" in sys.argv[1:]) or (os.environ.get("VERIFY_STRICT_AMFI") == "1")
img = Path(cli_args[0]) if cli_args else Path("/root/elden-r86-work/efp-b1-20261220-consoleout-r1/boot-image-r11/boot-signed-efp-fpdec-r1-h27-120hz-pen-efp3.img")
raw = img.read_bytes(); ks = struct.unpack_from("<I", raw, 8)[0]
dec = gzip.decompress(raw[4096:4096 + ks]); off = dec.find(b"ELDENRAM   ") - 43
fat = Fat(dec[off:])
tc = fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
n = struct.unpack_from("<I", tc, 0)[0]; offs = list(struct.unpack_from(f"<{n}I", tc, 4))
mods = [tc[o:(offs[i+1] if i+1 < n else len(tc))] for i, o in enumerate(offs)]
print("trustcache_count", n)
# Multi-hash modules store additional CDHashes after the first one; scan all
# TrustCache bytes rather than only each module's first 20-byte slot.
launchd_expect = bytes.fromhex(os.environ.get("EXPECT_LAUNCHD", "8f29b26d29e38e87884a54019988b029374b4a23"))
fpdec_expect = bytes.fromhex(os.environ.get("EXPECT_FPDEC", "b3bea446c77c5bf55732fc75622c381e899fc5c9"))
print("has_launchd_fullscan", launchd_expect in tc)
print("has_fpdec_fullscan", fpdec_expect in tc)
for hx in [x.strip() for x in os.environ.get("EXPECT_EXTRA", "").split(",") if x.strip()]:
    ok = bytes.fromhex(hx) in tc
    print(f"has_extra_{hx[:8]}", ok)
    if not ok:
        raise SystemExit(1)
all_sorted = True
for i, mod in enumerate(mods):
    ver, _uuid, ecnt = struct.unpack_from("<I16sI", mod, 0)
    esz = 22 if ver == 1 else 24
    if ver in (1, 2) and 24 + ecnt * esz == len(mod):
        hashes = [mod[24 + j * esz:24 + j * esz + 20] for j in range(ecnt)]
        if hashes != sorted(hashes) or len(set(hashes)) != len(hashes):
            print(f"ERROR trustcache_module_{i}_unsorted", [h.hex()[:8] for h in hashes])
            all_sorted = False
print("trustcache_all_sorted", all_sorted)
if not all_sorted:
    raise SystemExit(1)
g = fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
count, _, _ = struct.unpack_from("<IIQ", g, 8); p = 24; entries = {}
for _ in range(count):
    pl, mode, rs, ps = struct.unpack_from("<IIQQ", g, p); p += 24
    rel = g[p:p+pl-1].decode(); p += (pl + 7) & ~7
    packed = g[p:p+ps]; p += (ps + 7) & ~7
    entries[rel] = (mode, rs, zlib.decompress(packed))
plist_rel = "daemons/org.unixnu.elden.fairplayd.plist" if "daemons/org.unixnu.elden.fairplayd.plist" in entries else "daemons/org.unixnu.elden.fpdec-test.plist"
check_rels = ["bin/fpdec_y700", plist_rel]
for opt in ("bin/elden-fairplayd", "bin/fairplayd-manifest.json"):
    if opt in entries:
        check_rels.append(opt)
for rel in check_rels:
    mode, rs, body = entries[rel]
    print(rel, "mode", oct(mode), "bytes", len(body), "sha256", hashlib.sha256(body).hexdigest())
job = plistlib.loads(entries[plist_rel][2])
print("job_keys", sorted(job))
print("job_args", job.get("ProgramArguments"))
print("job_user", job.get("UserName"), "RunAtLoad", job.get("RunAtLoad"))
toml = fat.read("EFI/UniXNU/unixnu.toml").decode()
m = re.search(r'^args\s*=\s*"([^"]+)"', toml, re.M)
boot_args = m.group(1)
audit = audit_boot_args(boot_args)
print("boot_args_len", len(boot_args.encode()), "ends_efp3", boot_args.endswith(" efp=3"))
print("boot_args_cs_skip_zero", audit["cs_skip_zero"], "strict_amfi_pass", audit["strict_amfi_pass"], "forbidden", audit["forbidden_tokens"])
if strict_amfi and not audit["strict_amfi_pass"]:
    print("ERROR strict-amfi verification failed")
    raise SystemExit(1)
print("fpdec_has_console_string", b"/dev/console" in entries["bin/fpdec_y700"][2])
