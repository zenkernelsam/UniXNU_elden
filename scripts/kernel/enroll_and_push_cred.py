#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
One-command interactive Apple ID enrollment + LAN credential push for Y700 Elden (r23i+).

Security & Privacy guarantees:
- Never asks for, stores, echoes, or logs Apple ID passwords, 2FA OTPs, or credential bytes.
- Runs Apple Store login strictly interactively in the user's own terminal via ipadecrypt-pr69
  (`bootstrap --flow mac`), either locally on macOS or over interactive `ssh -t` to CiscoMac.
- Validates credential format (FPSENR2 4184B / FPSENR1 4176B / raw16 / hex32) by magic/length only,
  then pushes directly to Y700 `elden-laninstalld` (`POST /cred` + `POST /sync`).
"""

import argparse
import http.client
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

DEFAULT_HOST = "192.168.68.55"
DEFAULT_PORT = 17777
DEFAULT_MAC = "ciscohe@ciscomac.local"
DEFAULT_MAC_BIN = "~/Y700Gate0/ipadecrypt-pr69"
DEFAULT_MAC_ROOT = "~/Y700Gate0-main-account"


def classify_cred(data: bytes) -> Optional[str]:
    if len(data) == 4184 and data[:8] == b"FPSENR2\x00":
        return "FPSENR2"
    if len(data) == 4176 and data[:8] in (b"FPSENR1\x00", b"FPS26A4\x00"):
        return "FPSENR1"
    if len(data) == 16:
        return "raw16"
    stripped = data.strip()
    if len(stripped) == 32:
        try:
            bytes.fromhex(stripped.decode("ascii"))
            return "hex32"
        except Exception:
            pass
    return None


def find_newest_cred_local(root_dir: Path) -> Optional[Tuple[Path, str]]:
    candidates = []
    for p in root_dir.rglob("*"):
        if not p.is_file():
            continue
        try:
            sz = p.stat().st_size
            if sz not in (16, 32, 33, 34, 4176, 4184):
                continue
            kind = classify_cred(p.read_bytes())
            if kind:
                candidates.append((p.stat().st_mtime, p, kind))
        except OSError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    _, path, kind = candidates[0]
    return path, kind


def http_call(host: str, port: int, method: str, path: str, body: Optional[bytes] = None, timeout: int = 60) -> Tuple[int, str]:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    headers = {}
    if body is not None:
        headers["Content-Length"] = str(len(body))
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    text = resp.read().decode("utf-8", errors="replace")
    conn.close()
    return resp.status, text


def push_cred_and_sync(host: str, port: int, cred_bytes: bytes, kind: str) -> None:
    print(f"[push] Validated credential: format={kind} bytes={len(cred_bytes)} (contents redacted)")
    code, health = http_call(host, port, "GET", "/health", timeout=5)
    if code != 200:
        sys.exit(f"[error] Y700 health check failed: HTTP {code} {health}")
    print(f"[push] Y700 online: {health.strip()}")

    code, resp = http_call(host, port, "POST", "/cred", body=cred_bytes, timeout=30)
    if code != 200:
        sys.exit(f"[error] POST /cred failed: HTTP {code} {resp}")
    print(f"[push] POST /cred -> HTTP {code} {resp.strip()}")

    print("[push] Triggering POST /sync to re-register encrypted apps with new credential...")
    code, sresp = http_call(host, port, "POST", "/sync", timeout=90)
    print(f"[push] POST /sync -> HTTP {code} {sresp.strip()}")
    if code != 200:
        sys.exit(1)
    try:
        parsed = json.loads(sresp)
        if not parsed.get("ok"):
            sys.exit("[warn] /sync returned ok=false; check output above.")
    except Exception:
        pass
    print("[done] Credential updated and /dev/elden_fp re-synced over 5GHz Wi-Fi LAN.")


def run_local_macos(args: argparse.Namespace) -> Tuple[bytes, str]:
    ipadecrypt_bin = Path(os.path.expanduser(args.mac_bin))
    root_dir = Path(os.path.expanduser(args.root_dir))
    if not ipadecrypt_bin.exists():
        sys.exit(f"[error] ipadecrypt binary not found at {ipadecrypt_bin}")
    root_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(root_dir, 0o700)

    if not args.skip_login:
        cmd = [str(ipadecrypt_bin), "--root-dir", str(root_dir), "--redact", "bootstrap", "--flow", "mac"]
        print("[login] Starting interactive Apple ID sign-in (input stays strictly local)...")
        rc = subprocess.call(cmd)
        if rc != 0:
            sys.exit(f"[error] ipadecrypt bootstrap exited with code {rc}")

    found = find_newest_cred_local(root_dir)
    if not found:
        sys.exit(f"[error] No valid FPSENR2/FPSENR1/raw16/hex32 credential found under {root_dir}")
    cred_path, kind = found
    print(f"[local] Located credential file: {cred_path.name} ({kind})")
    return cred_path.read_bytes(), kind


def run_via_mac_ssh(args: argparse.Namespace) -> Tuple[bytes, str]:
    mac = args.via_mac
    mac_bin = args.mac_bin
    mac_root = args.root_dir

    if not args.skip_login:
        print(f"[ssh] Opening interactive Apple ID login on {mac} (password/2FA stay strictly on your terminal)...")
        remote_cmd = f"mkdir -p {mac_root} && chmod 700 {mac_root} && {mac_bin} --root-dir {mac_root} --redact bootstrap --flow mac"
        rc = subprocess.call(["ssh", "-t", mac, remote_cmd])
        if rc != 0:
            sys.exit(f"[error] Interactive SSH login exited with code {rc}")

    print(f"[ssh] Fetching newly generated credential from {mac}:{mac_root} (in-memory only, zero disk copy on Windows)...")
    py_finder = (
        "import os, sys, pathlib\n"
        f"root = pathlib.Path(os.path.expanduser({mac_root!r}))\n"
        "cands = []\n"
        "for p in root.rglob('*'):\n"
        "    if not p.is_file(): continue\n"
        "    sz = p.stat().st_size\n"
        "    if sz not in (16, 32, 33, 34, 4176, 4184): continue\n"
        "    b = p.read_bytes()\n"
        "    if (sz==4184 and b[:8]==b'FPSENR2\\x00') or (sz==4176 and b[:8] in (b'FPSENR1\\x00', b'FPS26A4\\x00')) or sz==16:\n"
        "        cands.append((p.stat().st_mtime, p))\n"
        "    elif len(b.strip())==32:\n"
        "        try:\n"
        "            bytes.fromhex(b.strip().decode('ascii'))\n"
        "            cands.append((p.stat().st_mtime, p))\n"
        "        except Exception:\n"
        "            pass\n"
        "cands.sort(reverse=True)\n"
        "if not cands: sys.exit(3)\n"
        "sys.stdout.buffer.write(cands[0][1].read_bytes())\n"
    )
    proc = subprocess.run(["ssh", mac, "python3", "-"], input=py_finder.encode("utf-8"), capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        sys.exit(f"[error] Could not locate generated credential on {mac}:{mac_root} (rc={proc.returncode})")
    kind = classify_cred(proc.stdout)
    if not kind:
        sys.exit(f"[error] Retrieved bytes ({len(proc.stdout)} B) did not match FPSENR2/FPSENR1/raw16/hex32")
    return proc.stdout, kind


def main() -> None:
    ap = argparse.ArgumentParser(description="Interactive Apple ID login -> .cred -> Y700 LAN push")
    ap.add_argument("--host", default=DEFAULT_HOST, help=f"Y700 LAN IP (default {DEFAULT_HOST})")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"elden-laninstalld port (default {DEFAULT_PORT})")
    ap.add_argument("--cred-file", type=Path, help="Skip login and push an existing local .cred file")
    ap.add_argument("--via-mac", default=None, help=f"Run interactive login on macOS via SSH (default {DEFAULT_MAC} on Windows)")
    ap.add_argument("--mac-bin", default=DEFAULT_MAC_BIN, help=f"Path to ipadecrypt-pr69 on macOS (default {DEFAULT_MAC_BIN})")
    ap.add_argument("--root-dir", default=DEFAULT_MAC_ROOT, help=f"Private state directory on macOS (default {DEFAULT_MAC_ROOT})")
    ap.add_argument("--skip-login", action="store_true", help="Skip bootstrap login and reuse newest credential in --root-dir")
    args = ap.parse_args()

    if args.cred_file:
        if not args.cred_file.is_file():
            sys.exit(f"[error] Credential file not found: {args.cred_file}")
        data = args.cred_file.read_bytes()
        kind = classify_cred(data)
        if not kind:
            sys.exit(f"[error] Unsupported credential format ({len(data)} B); expected FPSENR2(4184B)/FPSENR1(4176B)/raw16/hex32")
        push_cred_and_sync(args.host, args.port, data, kind)
        return

    if platform.system() == "Darwin" and not args.via_mac:
        data, kind = run_local_macos(args)
    else:
        if not args.via_mac:
            args.via_mac = DEFAULT_MAC
        data, kind = run_via_mac_ssh(args)

    push_cred_and_sync(args.host, args.port, data, kind)


if __name__ == "__main__":
    main()
