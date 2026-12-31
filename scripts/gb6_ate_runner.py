#!/usr/bin/env python3
"""Unified unattended Geekbench 6 + PIXREG ATE runner for Y700 Elden (HA2A1PT2 / TB322FC).

End-to-end 6-step closed loop (zero manual clicks, guaranteed Stock green-lock recovery):
  1. Pre-flash safety admission via ADB (serial=HA2A1PT2, green/locked, SOC >= --min-soc,
     voltage >= --min-mv, battery temp <= --max-temp-c, hard refuse >= 45.0 C).
  2. Attach tools/device/elden_usb_console.py (--expect-session) and flash boot_a via
     tools/device/flash_verified_boot.py --write (full readback SHA verification).
  3. Discover LAN IP from ELDEN_LANDIAGD_IP + orientation from ELDEN_MOTION_HID, unlock,
     swipe home, launch Geekbench 6 (:17777/launch), tap CPU/GPU tab and Run button
     (with SplashBoard-calibrated coords + 25s load-check retry on row center), and poll
     1 KB /app-data directory metadata (no multi-MB DB polling spam during runs).
  4. Pull history.db (+ -wal/-shm), health, diag, net-diag, crashes, optional gpu-diag /
     Perfetto trace, run Safari launch smoke test (0 new crash .ips check), and summarize
     scores alongside COM13 CPU/GPU thermal/fault telemetry.
  5. Send fastboot control command, wait for fastboot, restore Stock Android 16 green-lock
     via flash_verified_boot.py --write, and run 4-command ADB verification.
  6. Emit structured summary.json (always citing Android 16 GB 6.7.1 vs iPadOS GB 6.7.2).

Modes:
  cpu            - Flash (unless --live-session), run CPU SC/MC, Safari smoke, pull, restore
  gpu            - Flash (unless --live-session), run GPU (Metal), Safari smoke, pull, restore
  both           - Flash once, run CPU then GPU in sequence, Safari smoke, pull, restore
  pixreg         - Flash 120hz-pixreg-bench, wait for N consecutive 21/21 PIXREG PASS, restore
  restore-stock  - Restore Stock Android 16 green-lock from --reference-image
  parse-db       - Offline score & Android-baseline comparison of an existing history.db

Safety:
  - Strictly bound to --serial HA2A1PT2 (refuses Sony BH905ND69G / I9100).
  - Never modifies boot_b, AVB rollback index, or protected files.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

# Authoritative baseline: lab/records/geekbench6-android-20261226 (GB 6.7.1 vs iPadOS GB 6.7.2)
STOCK_ANDROID_BOOT_SHA256 = "8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890"
ALLOWED_SERIAL = "HA2A1PT2"
GB6_BUNDLE_ID = "com.primatelabs.ios.geekbench6"
SAFARI_BUNDLE_ID = "com.apple.mobilesafari"
GB_VERSION_DELTA = "Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2"
BASELINE_ANDROID = {
    "sc": 3105,
    "mc": 9823,
    "gpu_vulkan": 24439,  # 2026-12-25 screenshot 03-gpu-vulkan-result.png; 2026-12-26 history.db recorded 24443
    "gpu_workloads": {
        "302": 10940,
        "303": 6791,
        "401": 23764,
        "406": 23584,
        "407": 39961,
        "503": 8669,
        "504": 98789,
        "601": 89360,
    },
}

# Coordinates in normalized 0..32768 HID digitizer space (calibrated from GB 6.7.2 layouts).
# In orient=4 (landscape-right): x_raw = y_img * 32768, y_raw = (1 - x_img) * 32768.
# In orient=3 (landscape-left, 180 deg rotated): (x_raw, y_raw) -> (32768 - x_raw, 32768 - y_raw).
LAYOUT_COORDS: dict[str, dict[str, dict[str, Any]]] = {
    "sc14_2732": {
        "portrait": {
            "swipe": ("swipe", {"x1": 16384, "y1": 32500, "x2": 16384, "y2": 12000}),
            "back": (1638, 1638),
            "cpu": (16384, 12007),
            "gpu": (16384, 13085),
            "run": (4406, 9226),
            "run_alt": (16384, 9226),
            "keepalive": (16384, 30000),
        },
        "landscape": {
            "swipe": ("swipe-landscape", {}),
            "back": (1638, 31457),
            # Calibrated for :sc14 (main-screen-class=14, ArtworkDeviceSubType=2732)
            "cpu": (11471, 16384),
            "gpu": (12679, 16384),
            "run": (8356, 16384),
            "run_cpu": (8356, 16384),
            # Verified in h37e/full165-gpu2 (x=16712/2=8356): GPU description wraps to fewer lines in landscape.
            "run_gpu": (8356, 16384),
            "run_alt": (8356, 22000),
            "keepalive": (30000, 16384),
        },
    },
    "1668x2388": {
        "portrait": {
            "swipe": ("swipe", {"x1": 16384, "y1": 32500, "x2": 16384, "y2": 12000}),
            "back": (1638, 1638),
            "cpu": (16384, 12007),
            "gpu": (16384, 13085),
            "run": (4406, 9226),
            "run_alt": (16384, 9226),
            "keepalive": (16384, 30000),
        },
        "landscape": {
            "swipe": ("swipe-landscape", {}),
            "back": (1638, 31457),
            # Legacy pre-sc14 1668x2388 (main-screen-class=11, ArtworkDeviceSubType=2388)
            "cpu": (16520, 16384),
            "gpu": (18173, 20000),
            "run": (11963, 29701),
            "run_cpu": (11963, 29701),
            "run_gpu": (11963, 29701),
            "run_alt": (11963, 16384),
            "keepalive": (30000, 16384),
        },
    },
}
COORDS: dict[str, dict[str, Any]] = LAYOUT_COORDS["sc14_2732"]

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_WORKBENCH = pathlib.Path(r"D:\Desktop\Git\Patch\Y700-Elden")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def http_get(url: str, timeout: float = 15.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read()
        except Exception:
            return e.code, str(e).encode("utf-8", "replace")
    except Exception as e:
        return 0, str(e).encode("utf-8", "replace")


def send_ctrl(ctrl_path: pathlib.Path, session: str, command: str, **kw: Any) -> dict[str, Any]:
    payload = {"id": f"{command}-{int(time.time() * 1000) % 1000000000}", "session": session, "command": command, **kw}
    tmp = ctrl_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
    os.replace(tmp, ctrl_path)
    log(f"CTRL {payload}")
    return payload


def read_serial_text(run_dir: pathlib.Path) -> str:
    parts: list[str] = []
    for log_name in ("console.out.log", "console2.out.log"):
        p = run_dir / log_name
        if p.is_file() and p.stat().st_size > 0:
            try:
                parts.append(p.read_bytes().decode("utf-8", "replace"))
            except Exception:
                pass
    if parts:
        return "\n".join(parts)
    for fp in sorted(glob.glob(str(run_dir / "usb-console*" / "*.bin"))):
        try:
            parts.append(pathlib.Path(fp).read_bytes().decode("utf-8", "replace"))
        except Exception:
            pass
    return "\n".join(parts)


def find_ip(run_dir: pathlib.Path) -> str | None:
    ms = re.findall(r"ELDEN_LANDIAGD_IP[^\r\n]*ips=([0-9.]+)", read_serial_text(run_dir))
    return ms[-1] if ms else None


def detect_orient_code(run_dir: pathlib.Path) -> tuple[str, int]:
    ms = re.findall(r"ELDEN_MOTION_HID[^\r\n]*orient=([0-9]+)\(([^)]+)\)", read_serial_text(run_dir))
    if ms:
        code, name = ms[-1]
        log(f"ORIENT_RAW orient={code}({name})")
        c = int(code)
        return ("landscape" if (c in (3, 4) or "landscape" in name) else "portrait"), c
    log("ORIENT_RAW none found, defaulting to portrait")
    return "portrait", 1


def detect_orient(run_dir: pathlib.Path) -> str:
    return detect_orient_code(run_dir)[0]


def detect_layout(run_dir: pathlib.Path, requested: str = "auto") -> str:
    if requested in LAYOUT_COORDS:
        return requested
    txt = read_serial_text(run_dir)
    if ":sc14" in txt or "elden-screen-class=14" in txt or "ELDEN_SCREEN_CLASS patched=1 class=14" in txt:
        return "sc14_2732"
    return "1668x2388"


def orient_xy(xy: tuple[int, int], orient_code: int) -> tuple[int, int]:
    if orient_code == 3:
        return (32768 - xy[0], 32768 - xy[1])
    return xy


def doc_counts(db_path: pathlib.Path) -> tuple[int, int]:
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return 0, 0
    conn = sqlite3.connect(str(db_path))
    try:
        c = conn.execute("SELECT COUNT(*) FROM documents WHERE type=0").fetchone()[0]
        g = conn.execute("SELECT COUNT(*) FROM documents WHERE type=1").fetchone()[0]
        return int(c), int(g)
    except Exception:
        return 0, 0
    finally:
        conn.close()


def get_hist_meta(ip: str) -> dict[str, tuple[int, int]] | None:
    st, body = http_get(f"http://{ip}:17777/app-data?bundle_id={GB6_BUNDLE_ID}", 12.0)
    if st != 200 or not body:
        return None
    try:
        files = json.loads(body).get("files", [])
    except Exception:
        return None
    return {
        f["path"]: (int(f.get("size", 0)), int(f.get("mtime", 0)))
        for f in files
        if "history.db" in f.get("path", "")
    }


def pull_db(ip: str, run_dir: pathlib.Path, fname: str) -> tuple[bool, int, int, int]:
    hist_url = (
        f"http://{ip}:17777/app-data?bundle_id={GB6_BUNDLE_ID}&file="
        + urllib.parse.quote("Library/Application Support/history.db", safe="")
    )
    st, body = http_get(hist_url, 30.0)
    if st != 200 or not body:
        return False, 0, 0, st
    dp = run_dir / fname
    dp.write_bytes(body)
    for sfx in ("-wal", "-shm"):
        ws, wb = http_get(hist_url + urllib.parse.quote(sfx, safe=""), 12.0)
        wp = run_dir / f"{fname}{sfx}"
        if ws == 200 and wb:
            wp.write_bytes(wb)
        elif wp.exists():
            wp.unlink()
    c, g = doc_counts(dp)
    return True, c, g, st


def parse_latest_doc(db_path: pathlib.Path, mode: str) -> dict[str, Any] | None:
    if not db_path.is_file():
        return None
    dtype = 1 if mode == "gpu" else 0
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT id, json FROM documents WHERE type=? ORDER BY id DESC LIMIT 1", (dtype,)).fetchone()
        if not row:
            return None
        rid, raw = row
        d = json.loads(raw)
    finally:
        conn.close()

    res: dict[str, Any] = {
        "doc_id": rid,
        "mode": mode,
        "score": d.get("score"),
        "multicore_score": d.get("multicore_score"),
        "valid": d.get("valid"),
        "gb_version_delta": GB_VERSION_DELTA,
        "sections": [],
    }
    log(f"=== DOC {rid} ({mode.upper()}): score={d.get('score')} mc={d.get('multicore_score')} valid={d.get('valid')} ===")
    for sec in d.get("sections", []):
        sname = sec.get("name", "")
        sscore = sec.get("score")
        svalid = sec.get("valid")
        sec_out: dict[str, Any] = {"name": sname, "score": sscore, "valid": svalid, "workloads": []}
        pct = ""
        if mode == "cpu" and sname == "Single-Core" and sscore:
            pct = f" ({sscore * 100.0 / BASELINE_ANDROID['sc']:.1f}% of Android {BASELINE_ANDROID['sc']})"
        elif mode == "cpu" and sname == "Multi-Core" and sscore:
            pct = f" ({sscore * 100.0 / BASELINE_ANDROID['mc']:.1f}% of Android {BASELINE_ANDROID['mc']})"
        elif mode == "gpu" and sscore:
            pct = f" ({sscore * 100.0 / BASELINE_ANDROID['gpu_vulkan']:.1f}% of Android Vulkan {BASELINE_ANDROID['gpu_vulkan']})"
        log(f"  [{sname}] score={sscore} valid={svalid}{pct}")
        for w in sec.get("workloads", []):
            wid = str(w.get("id"))
            wscore = w.get("score")
            wvalid = w.get("valid")
            wtime = float(w.get("runtime", 0.0))
            sec_out["workloads"].append({"id": wid, "name": w.get("name"), "score": wscore, "valid": wvalid, "runtime_s": wtime})
            ref = BASELINE_ANDROID["gpu_workloads"].get(wid) if mode == "gpu" else None
            rstr = f" [{wscore * 100.0 / ref:.1f}%]" if (ref and wscore) else ""
            log(f"    {wid:>4} {str(w.get('name')):<32} {str(wscore):>6} v={wvalid} ({wtime:.3f}s){rstr}")
        res["sections"].append(sec_out)
    return res


def analyze_serial_telemetry(run_dir: pathlib.Path) -> dict[str, Any]:
    txt = read_serial_text(run_dir)
    lines = txt.splitlines()
    faults = {
        "gpu_fault": sum(1 for l in lines if "GPU_FAULT" in l),
        "smmu_fault": sum(1 for l in lines if "SMMU_FAULT" in l),
        "status_53": sum(1 for l in lines if ("status: 53" in l or "status=53" in l)),
        "watchdog": sum(1 for l in lines if "WATCHDOG" in l),
        "pixreg_done": [l.strip() for l in lines if l.strip().startswith("PIXREG DONE pass=")],
        "pixreg_fail": [l.strip() for l in lines if "PIXREG FAIL" in l],
    }
    pms: list[int] = []
    tcs: list[int] = []
    ts_counts = {"ts2": 0, "ts3": 0, "ts4": 0, "tc_ge_105": 0}
    for l in lines:
        if "ELDEN_CPU_GOV m=4 running" not in l:
            continue
        m_pm = re.search(r"pm=(\d+)", l)
        m_pc = re.search(r"pc=(\d+)", l)
        m_tc = re.search(r"tc=(\d+),(\d+),(\d+)", l)
        m_ts = re.search(r"ts=(\d+),(\d+)", l)
        if m_tc:
            tmax = max(int(m_tc.group(1)), int(m_tc.group(2)), int(m_tc.group(3)))
            tcs.append(tmax)
            if tmax >= 105:
                ts_counts["tc_ge_105"] += 1
        if m_ts:
            s1 = int(m_ts.group(2))
            if s1 >= 2:
                ts_counts["ts2"] += 1
            if s1 >= 3:
                ts_counts["ts3"] += 1
            if s1 >= 4:
                ts_counts["ts4"] += 1
        if m_pm and m_pc and int(m_pc.group(1)) >= 6:
            pms.append(int(m_pm.group(1)))

    gpu_throttled = [
        l.strip() for l in lines if "ELDEN_GPU_DCVS" in l and re.search(r"cap=([1-9]|1[0-2])\b", l)
    ]
    return {
        "serial_bytes": len(txt.encode("utf-8", "replace")),
        "faults": faults,
        "cpu_samples": len(tcs),
        "cpu_avg_max_tc": round(sum(tcs) / len(tcs), 1) if tcs else None,
        "cpu_prime_pm_avg_mhz": round(sum(pms) / len(pms), 0) if pms else None,
        "cpu_thermal_counts": ts_counts,
        "gpu_dcvs_throttled_count": len(gpu_throttled),
        "gpu_dcvs_throttled_sample": gpu_throttled[:10],
    }


def resolve_image_args(args: argparse.Namespace) -> tuple[pathlib.Path, str, str]:
    if args.manifest:
        mp = pathlib.Path(args.manifest)
        data = json.loads(mp.read_text(encoding="utf-8"))
        matches = [im for im in data.get("images", []) if args.variant in im.get("file", "")]
        if len(matches) != 1:
            raise SystemExit(f"Expected exactly 1 image matching variant={args.variant!r} in {mp}, got {len(matches)}")
        im = matches[0]
        return mp.parent / im["file"], im["sha256"], im["session"]
    if not (args.image and args.expect_sha and args.session):
        raise SystemExit("Provide either --manifest (+ --variant) or all of --image, --expect-sha, --session")
    return pathlib.Path(args.image), args.expect_sha, args.session


def adb_preflight(serial: str, min_soc: int, min_mv: int, max_temp_c: float) -> dict[str, Any]:
    if serial != ALLOWED_SERIAL:
        raise SystemExit(f"Refusing device serial {serial!r}; only {ALLOWED_SERIAL!r} is permitted.")
    if min_soc < 10:
        raise SystemExit(f"--min-soc {min_soc} violates BatteryAdmission.h 10% hard floor.")
    if max_temp_c >= 45.0:
        raise SystemExit(f"--max-temp-c {max_temp_c} violates 45.0 C battery hard wall.")

    out = subprocess.check_output(
        [
            "adb", "-s", serial, "shell",
            "getprop ro.boot.verifiedbootstate; getprop ro.boot.vbmeta.device_state; dumpsys battery; uptime",
        ],
        text=True,
        stderr=subprocess.STDOUT,
    )
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    vbs = lines[0] if lines else ""
    dev_state = lines[1] if len(lines) > 1 else ""
    m_lvl = re.search(r"^\s*level:\s*(\d+)", out, re.M)
    m_mv = re.search(r"^\s*voltage:\s*(\d+)", out, re.M)
    m_tmp = re.search(r"^\s*temperature:\s*(-?\d+)", out, re.M)
    soc = int(m_lvl.group(1)) if m_lvl else -1
    mv = int(m_mv.group(1)) if m_mv else -1
    temp_c = int(m_tmp.group(1)) / 10.0 if m_tmp else 999.0
    info = {"verifiedbootstate": vbs, "device_state": dev_state, "soc": soc, "voltage_mv": mv, "temp_c": temp_c}
    log(f"PREFLIGHT {info}")
    if vbs != "green" or dev_state != "locked":
        raise SystemExit(f"Stock green-lock check failed: {info}")
    if temp_c >= 45.0:
        raise SystemExit(f"HARD WALL: battery temp {temp_c:.1f} C >= 45.0 C")
    if soc < min_soc:
        raise SystemExit(f"Battery SOC {soc}% < --min-soc {min_soc}%")
    if mv < min_mv:
        raise SystemExit(f"Battery voltage {mv} mV < --min-mv {min_mv} mV")
    if temp_c > max_temp_c:
        raise SystemExit(f"Battery temp {temp_c:.1f} C > --max-temp-c {max_temp_c:.1f} C (cool down first)")
    return info


def wait_for_fastboot(serial: str, timeout_s: int = 65) -> bool:
    for i in range(timeout_s):
        out = subprocess.run(["fastboot", "devices"], capture_output=True, text=True).stdout
        if serial in out:
            log(f"FASTBOOT_READY ({i}s): {out.strip()}")
            return True
        time.sleep(1.0)
    return False


def ensure_fastboot(serial: str, allow_already: bool) -> None:
    fb = subprocess.run(["fastboot", "devices"], capture_output=True, text=True).stdout
    if serial in fb:
        if not allow_already:
            raise SystemExit("Device is in fastboot; pass --allow-from-fastboot to bypass ADB preflight.")
        log(f"Already in fastboot: {fb.strip()}")
        return
    log(f"Rebooting {serial} to bootloader ...")
    subprocess.run(["adb", "-s", serial, "reboot", "bootloader"], check=True)
    if not wait_for_fastboot(serial, 35):
        raise SystemExit(f"{serial} did not enter fastboot within 35s")


def flash_image(workbench: pathlib.Path, img: pathlib.Path, ref_img: pathlib.Path, expect_sha: str, out_dir: pathlib.Path) -> int:
    tool = REPO_ROOT / "tools" / "device" / "flash_verified_boot.py"
    if out_dir.exists():
        out_dir = out_dir.with_name(f"{out_dir.name}-{time.strftime('%H%M%S')}")
    cmd = [
        sys.executable, str(tool), "--workbench", str(workbench),
        str(img), str(ref_img), "--write", "--expect-sha", expect_sha, "--output", str(out_dir),
    ]
    log(f"FLASH {img.name} -> {out_dir.name}")
    r = subprocess.run(cmd)
    log(f"FLASH_RC={r.returncode}")
    return r.returncode


def restore_stock_and_verify(workbench: pathlib.Path, stock_img: pathlib.Path, ref_img: pathlib.Path, run_dir: pathlib.Path, serial: str) -> int:
    rc = flash_image(workbench, stock_img, ref_img, STOCK_ANDROID_BOOT_SHA256, run_dir / "stock-restore-log")
    if rc != 0:
        return rc
    for _ in range(45):
        d = subprocess.run(["adb", "devices"], capture_output=True, text=True).stdout
        if re.search(rf"{re.escape(serial)}\s+device\b", d):
            time.sleep(8.0)
            ver = subprocess.run(
                [
                    "adb", "-s", serial, "shell",
                    "getprop ro.boot.verifiedbootstate; getprop ro.boot.vbmeta.device_state; "
                    "dumpsys battery | grep -E 'level|voltage|temperature|status|powered'; uptime",
                ],
                capture_output=True, text=True,
            ).stdout
            log("STOCK_VERIFY:\n" + ver.strip())
            return 0
        time.sleep(2.0)
    log("WARN: Stock restored but ADB did not return within 90s")
    return 2


def snapshot_log_offsets(run_dir: pathlib.Path) -> dict[str, int]:
    offsets: dict[str, int] = {}
    for log_name in ("console.out.log", "console2.out.log"):
        p = run_dir / log_name
        if p.is_file():
            offsets[log_name] = p.stat().st_size
    return offsets


def has_high_cpu_load(run_dir: pathlib.Path, offsets: dict[str, int] | None = None) -> bool:
    for log_name in ("console.out.log", "console2.out.log"):
        p = run_dir / log_name
        if not p.is_file():
            continue
        raw = p.read_bytes()
        start = offsets.get(log_name, 0) if offsets is not None else 0
        chunk = raw[start:] if start < len(raw) else b""
        lines = chunk.decode("utf-8", "replace").splitlines()
        if offsets is None:
            lines = lines[-200:]
        for l in lines:
            if "ELDEN_CPU_GOV m=4 running" in l:
                if re.search(r"b8=(?:[0-9]+,)*(?:[6-9]\d|100)", l) or re.search(r"tc=(?:8[5-9]|9\d|1\d\d)", l):
                    return True
    return False


def parse_crashes_set(raw: bytes) -> set[tuple[str, str, int]]:
    try:
        items = json.loads(raw).get("files", [])
    except Exception:
        return set()
    return {(str(f.get("dir", "root")), str(f.get("name", "")), int(f.get("mtime", 0))) for f in items if f.get("name")}


def pull_new_crashes(
    ip: str,
    run_dir: pathlib.Path,
    pre_set: set[tuple[str, str, int]] | None,
    crashes_raw: bytes,
    tag: str,
    max_files: int = 5,
) -> list[dict[str, Any]]:
    try:
        files = json.loads(crashes_raw).get("files", [])
    except Exception as exc:
        log(f"WARN: CRASH_PULL[{tag}] failed to parse crashes json: {exc}")
        return []
    new_files = [
        f for f in files
        if f.get("name") and (pre_set is None or (str(f.get("dir", "root")), str(f["name"]), int(f.get("mtime", 0))) not in pre_set)
    ]
    if not new_files:
        return []
    def _prio(f: dict[str, Any]) -> tuple[int, int]:
        n = str(f.get("name", "")).lower()
        for idx, pat in enumerate(("geekbench", "webkit.gpu", "backboardd", "springboard", "lsd", "jetsam")):
            if pat in n:
                return (idx, -int(f.get("mtime", 0)))
        return (99, -int(f.get("mtime", 0)))
    new_files.sort(key=_prio)
    out_dir = run_dir / "crashes_pulled" / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    pulled: list[dict[str, Any]] = []
    if len(new_files) > max_files:
        log(f"WARN: CRASH_PULL[{tag}] truncated {len(new_files)} -> {max_files} files")
    for f in new_files[:max_files]:
        name = str(f["name"])
        dname = str(f.get("dir", "root"))
        qs = urllib.parse.urlencode({"name": name, "dir": dname})
        st, body = http_get(f"http://{ip}:17777/crash?{qs}", 15.0)
        entry = {"dir": dname, "name": name, "size": int(f.get("size", 0)), "http": st, "saved": None}
        if st == 200 and body:
            safe_dname = re.sub(r"[^A-Za-z0-9._-]", "_", dname)
            safe_name = f"{safe_dname}__{re.sub(r'[^A-Za-z0-9._-]', '_', name)}"
            dst = out_dir / safe_name
            dst.write_bytes(body)
            entry["saved"] = str(dst)
        pulled.append(entry)
        log(f"CRASH_PULL[{tag}] {dname}/{name} http={st} bytes={len(body) if st == 200 else 0}")
    return pulled


def run_gb6_mode(
    ip: str,
    session: str,
    run_dir: pathlib.Path,
    ctrl: pathlib.Path,
    mode: str,
    orient_order: list[str],
    pre_c: int,
    pre_g: int,
    timeout_s: float,
    pre_crashes: set[tuple[str, str, int]] | None = None,
    reset_to_home: bool = False,
    layout: str = "sc14_2732",
    orient_code: int = 4,
) -> tuple[bool, int, int, dict[str, Any] | None]:
    pre_meta = get_hist_meta(ip) or {}
    layout_map = LAYOUT_COORDS[layout]
    for ori in orient_order:
        st_h, _ = http_get(f"http://{ip}:17777/health", 6.0)
        if st_h != 200:
            log(f"ABORT :17777 unreachable before {mode}/{ori} (st={st_h})")
            break
        cfg = layout_map[ori]
        oc = orient_code if ori == "landscape" else 1
        sw_cmd, sw_kw = cfg["swipe"]
        log(f"TRY mode={mode} layout={layout} orient={ori}({oc}) pre={pre_c}/{pre_g} meta={pre_meta}")
        ka = orient_xy(cfg["keepalive"], oc)
        send_ctrl(ctrl, session, "tap", x=ka[0], y=ka[1])
        time.sleep(1.0)
        send_ctrl(ctrl, session, "home")
        time.sleep(2.0)
        send_ctrl(ctrl, session, sw_cmd, **sw_kw)
        time.sleep(3.5)
        st, body = http_get(f"http://{ip}:17777/launch?bundle_id={GB6_BUNDLE_ID}&method=sbs", 20.0)
        log(f"LAUNCH {ori} st={st} {body.decode('utf-8', 'replace').strip()}")
        if not (st == 200 and b'"ok":true' in body):
            st, body = http_get(f"http://{ip}:17777/launch?bundle_id={GB6_BUNDLE_ID}&method=auto", 20.0)
            log(f"LAUNCH_AUTO {ori} st={st} {body.decode('utf-8', 'replace').strip()}")
        time.sleep(7.0)
        if reset_to_home and "back" in cfg:
            # GB6 after CPU/GPU sits 2 nav levels deep (Home -> Bench -> Results).
            # In landscape with :sc14, GB6 may be full-screen, 4:3 letterboxed (~8% bar), or portrait-in-landscape (~28% bar).
            if ori == "landscape" and layout == "sc14_2732":
                bks = [
                    orient_xy((1450, 31200), oc),
                    orient_xy((1450, 29000), oc),
                    orient_xy((1450, 22200), oc),
                    orient_xy((1450, 22200), oc),
                    orient_xy((1450, 31200), oc),
                    orient_xy((1450, 29000), oc),
                ]
            else:
                bks = [orient_xy(cfg["back"], oc), orient_xy(cfg["back"], oc)]
            log(f"RESET_TO_HOME {mode}/{ori} tapping back sequence: {bks}")
            for bx, by in bks:
                send_ctrl(ctrl, session, "tap", x=bx, y=by)
                time.sleep(1.0)
            time.sleep(0.5)
        tab_xy = orient_xy(cfg[mode], oc)
        send_ctrl(ctrl, session, "tap", x=tab_xy[0], y=tab_xy[1])
        time.sleep(3.0)
        run_offsets = snapshot_log_offsets(run_dir)
        run_xy = orient_xy(cfg.get(f"run_{mode}", cfg["run"]), oc)
        send_ctrl(ctrl, session, "tap", x=run_xy[0], y=run_xy[1])

        t1 = time.monotonic()
        last_ka = t1
        last_ping = t1
        last_meta = dict(pre_meta)
        retried_alt = False
        dead_polls = 0
        min_wait = 70.0 if mode == "gpu" else 200.0
        while time.monotonic() - t1 < timeout_s:
            time.sleep(10.0)
            el = time.monotonic() - t1
            if time.monotonic() - last_ka >= 45.0:
                ka_xy = orient_xy(cfg["keepalive"], oc)
                send_ctrl(ctrl, session, "tap", x=ka_xy[0], y=ka_xy[1])
                last_ka = time.monotonic()
            # SplashBoard-calibrated retry: only tap full row center if NO new high CPU load since Run tap
            if mode == "cpu" and not retried_alt and el >= 25.0:
                if not has_high_cpu_load(run_dir, run_offsets):
                    alt_xy = orient_xy(cfg["run_alt"], oc)
                    log(f"RETRY_ALT el={int(el)}s no high CPU load -> tapping row center {alt_xy}")
                    send_ctrl(ctrl, session, "tap", x=alt_xy[0], y=alt_xy[1])
                else:
                    log(f"RUN_ACTIVE el={int(el)}s high CPU load confirmed; skipping RETRY_ALT")
                retried_alt = True
            if mode == "gpu" and not retried_alt and el >= 35.0:
                cur_m = get_hist_meta(ip) or {}
                if cur_m == pre_meta and not has_high_cpu_load(run_dir, run_offsets):
                    fb_xy = orient_xy((8960, 16384) if ori == "landscape" and layout == "sc14_2732" else cfg["run_alt"], oc)
                    log(f"GPU_RETRY el={int(el)}s no GPU activity -> re-tapping {run_xy} then fallback {fb_xy}")
                    send_ctrl(ctrl, session, "tap", x=run_xy[0], y=run_xy[1])
                    time.sleep(2.0)
                    if not has_high_cpu_load(run_dir, run_offsets):
                        send_ctrl(ctrl, session, "tap", x=fb_xy[0], y=fb_xy[1])
                retried_alt = True
            if el < min_wait:
                if time.monotonic() - last_ping >= 15.0:
                    http_get(f"http://{ip}:17777/health", 4.0)
                    last_ping = time.monotonic()
                continue
            cur_meta = get_hist_meta(ip)
            if cur_meta is None:
                dead_polls += 1
                log(f"POLL_DEAD {mode}/{ori} el={int(el)}s streak={dead_polls}")
                if dead_polls >= 4:
                    break
                continue
            dead_polls = 0
            if cur_meta != last_meta:
                log(f"META_CHG {mode}/{ori} el={int(el)}s {cur_meta}")
                last_meta = cur_meta
                ok, c, g, _ = pull_db(ip, run_dir, "poll.db")
                if ok and ((mode == "gpu" and g > pre_g) or (mode == "cpu" and c > pre_c)):
                    final_db = run_dir / "gb6-history-final.db"
                    final_db.write_bytes((run_dir / "poll.db").read_bytes())
                    log(f"{mode.upper()}_DONE {ori} in {el:.1f}s cpu={c} gpu={g}")
                    return True, c, g, parse_latest_doc(final_db, mode)
            elif int(el) % 30 < 10:
                log(f"POLL {mode}/{ori} el={int(el)}s unchanged")

        ok, c, g, _ = pull_db(ip, run_dir, "poll.db")
        if ok and ((mode == "gpu" and g > pre_g) or (mode == "cpu" and c > pre_c)):
            final_db = run_dir / "gb6-history-final.db"
            final_db.write_bytes((run_dir / "poll.db").read_bytes())
            log(f"{mode.upper()}_DONE_FINAL {ori} cpu={c} gpu={g}")
            return True, c, g, parse_latest_doc(final_db, mode)
        # Preserve crash & app-data metadata (and pull newly created .ips) before switching orientation on timeout
        st_c, body_c = http_get(f"http://{ip}:17777/crashes", 10.0)
        if st_c == 200 and body_c:
            (run_dir / f"crashes_after_{mode}_{ori}.json").write_bytes(body_c)
            pull_new_crashes(ip, run_dir, pre_crashes, body_c, f"miss_{mode}_{ori}")
        meta_end = get_hist_meta(ip)
        (run_dir / f"meta_after_{mode}_{ori}.json").write_text(
            json.dumps({"ori": ori, "pre_meta": pre_meta, "end_meta": meta_end, "cpu": c, "gpu": g}, indent=2) + "\n",
            encoding="utf-8",
        )
        log(f"MISS {mode}/{ori}: cpu={c} gpu={g} end_meta={meta_end} (saved crashes_after_{mode}_{ori}.json)")
    return False, pre_c, pre_g, None


def pull_diagnostics_and_safari_smoke(ip: str, run_dir: pathlib.Path, pull_gpu_diag: bool) -> list[dict[str, Any]]:
    endpoints = [
        ("health.json", f"http://{ip}:17777/health"),
        ("diag.json", f"http://{ip}:17777/diag"),
        ("ux-diag.json", f"http://{ip}:17777/ux-diag"),
        ("net-diag.json", f"http://{ip}:17777/net-diag"),
        ("crashes.json", f"http://{ip}:17777/crashes"),
    ]
    if pull_gpu_diag:
        endpoints.append(("gpu-trace.json", f"http://{ip}:17777/gpu-diag?format=perfetto"))
        endpoints.append(("gpu-diag.txt", f"http://{ip}:17777/gpu-diag"))
    for fname, url in endpoints:
        st, body = http_get(url, 15.0)
        if st == 200 and body:
            (run_dir / fname).write_bytes(body)

    before: set[tuple[str, str, int]] | None = None
    cp = run_dir / "crashes.json"
    if cp.is_file():
        try:
            before = {
                (str(f.get("dir", "root")), str(f["name"]), int(f.get("mtime", 0)))
                for f in json.loads(cp.read_bytes()).get("files", [])
                if f.get("name")
            }
        except Exception as exc:
            log(f"WARN: failed to parse pre-safari crashes.json: {exc}")
    st, body = http_get(f"http://{ip}:17777/launch?bundle_id={SAFARI_BUNDLE_ID}&method=sbs", 15.0)
    log(f"SMOKE_SAFARI st={st} {body.decode('utf-8', 'replace').strip()}")
    time.sleep(10.0)
    new_crashes: list[dict[str, Any]] = []
    st2, c2 = http_get(f"http://{ip}:17777/crashes", 10.0)
    if st2 == 200 and c2:
        (run_dir / "crashes_post_safari.json").write_bytes(c2)
        if before is not None:
            try:
                post_files = json.loads(c2).get("files", [])
                new_crashes = [
                    f for f in post_files
                    if f.get("name") and (str(f.get("dir", "root")), str(f["name"]), int(f.get("mtime", 0))) not in before
                ]
                if new_crashes:
                    pull_new_crashes(ip, run_dir, before, c2, "post_safari")
            except Exception as exc:
                log(f"WARN: failed to parse post-safari crashes json: {exc}")
    log(f"SMOKE_NEW_CRASHES {new_crashes}")
    return new_crashes


def watch_pixreg(run_dir: pathlib.Path, need_passes: int, timeout_s: float, log_name: str = "console.out.log") -> int:
    logp = run_dir / log_name
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if logp.is_file():
            txt = logp.read_bytes().decode("utf-8", "replace")
            fails = [l.strip() for l in txt.splitlines() if "PIXREG FAIL" in l or "GPU_FAULT" in l or "SMMU_FAULT" in l]
            if fails:
                log(f"PIXREG_FAIL_HIT {fails[:5]}")
                return 4
            passes = [l.strip() for l in txt.splitlines() if l.strip() == "PIXREG DONE pass=21 fail=0 total=21"]
            if len(passes) >= need_passes:
                log(f"PIXREG_OK elapsed={time.monotonic() - t0:.1f}s count={len(passes)}")
                for l in passes:
                    log("  " + l)
                return 0
        time.sleep(3.0)
    log(f"PIXREG_TIMEOUT after {timeout_s:.0f}s")
    return 3


def main() -> int:
    ap = argparse.ArgumentParser(description="Unified unattended Geekbench 6 + PIXREG ATE runner (HA2A1PT2).")
    ap.add_argument("--mode", required=True, choices=["cpu", "gpu", "both", "pixreg", "restore-stock", "parse-db"])
    ap.add_argument("--workbench", default=str(DEFAULT_WORKBENCH))
    ap.add_argument("--serial", default=ALLOWED_SERIAL)
    ap.add_argument("--manifest", help="Path to wave manifest-*.json")
    ap.add_argument("--variant", default="165hz-full", help="Image variant substring in manifest (e.g. 165hz-full, 120hz-pixreg-bench)")
    ap.add_argument("--image", help="Explicit signed boot image path")
    ap.add_argument("--expect-sha", help="Explicit expected SHA-256")
    ap.add_argument("--session", help="Explicit 16-hex elden-debug-session")
    ap.add_argument("--reference-image", help="Reference image for --mode restore-stock")
    ap.add_argument("--stock-image", help="Override Stock Android boot_signed.img path")
    ap.add_argument("--run-dir", help="Output directory for logs, DB, diagnostics, and summary.json")
    ap.add_argument("--db", help="Input history.db path for --mode parse-db")
    ap.add_argument("--min-soc", type=int, default=30, help="Pre-flash min battery SOC %% (hard floor 10)")
    ap.add_argument("--min-mv", type=int, default=3500, help="Pre-flash min fresh battery voltage (mV)")
    ap.add_argument("--max-temp-c", type=float, default=38.0, help="Pre-flash max battery temp C (hard wall <45.0)")
    ap.add_argument("--allow-from-fastboot", action="store_true")
    ap.add_argument("--live-session", action="store_true", help="Attach to already-booted iPadOS session (no flash/reboot)")
    ap.add_argument("--ip", help="Override LAN IP for --live-session")
    ap.add_argument("--pixreg-passes", type=int, default=2, help="Consecutive 21/21 PIXREG PASS count")
    ap.add_argument("--console-seconds", type=int, default=540)
    ap.add_argument("--gpu-timeout", type=float, default=170.0)
    ap.add_argument("--cpu-timeout", type=float, default=400.0)
    ap.add_argument("--pull-gpu-diag", action="store_true", help="Also pull /gpu-diag & /gpu-diag?format=perfetto")
    ap.add_argument("--gpu-first", action="store_true", help="In --mode both, run GPU before CPU so GPU starts from fresh Home")
    ap.add_argument("--layout", choices=["auto", "sc14_2732", "1668x2388"], default="auto", help="GB6 UI coordinate layout profile")
    ap.add_argument("--no-restore", action="store_true", help="Skip automatic Stock green-lock restore (debug only)")
    ap.add_argument("--dry-run", action="store_true", help="Validate args/manifest and print plan without touching device")
    args = ap.parse_args()

    wb = pathlib.Path(args.workbench)
    stock_img = pathlib.Path(args.stock_image) if args.stock_image else (wb / "signing" / "phase5_resign" / "boot_signed.img")

    if args.mode == "parse-db":
        if not args.db:
            raise SystemExit("--db is required for --mode parse-db")
        dp = pathlib.Path(args.db)
        c, g = doc_counts(dp)
        log(f"DB {dp}: cpu_docs={c} gpu_docs={g} ({GB_VERSION_DELTA})")
        if c:
            parse_latest_doc(dp, "cpu")
        if g:
            parse_latest_doc(dp, "gpu")
        return 0

    if args.mode == "restore-stock":
        if not args.reference_image:
            raise SystemExit("--reference-image is required for --mode restore-stock")
        run_dir = pathlib.Path(args.run_dir or (wb / "edl_work" / "ate-restore-stock"))
        run_dir.mkdir(parents=True, exist_ok=True)
        if args.dry_run:
            log(f"DRY_RUN restore-stock: {stock_img} ref={args.reference_image} out={run_dir}")
            return 0
        ensure_fastboot(args.serial, True)
        return restore_stock_and_verify(wb, stock_img, pathlib.Path(args.reference_image), run_dir, args.serial)

    if args.mode == "pixreg" and args.variant == "165hz-full" and not args.image:
        args.variant = "120hz-pixreg-bench"

    img, expect_sha, session = resolve_image_args(args)
    if not img.is_file():
        raise SystemExit(f"Image not found: {img}")
    if not stock_img.is_file():
        raise SystemExit(f"Stock image not found: {stock_img}")
    run_dir = pathlib.Path(args.run_dir or (img.parent.parent / f"{img.parent.name}-{args.mode}-run"))

    if args.dry_run:
        log(json.dumps({
            "dry_run": True,
            "mode": args.mode,
            "serial": args.serial,
            "image": str(img),
            "expect_sha": expect_sha,
            "session": session,
            "run_dir": str(run_dir),
            "stock_image": str(stock_img),
            "min_soc": args.min_soc,
            "min_mv": args.min_mv,
            "max_temp_c": args.max_temp_c,
            "live_session": args.live_session,
            "gb_version_delta": GB_VERSION_DELTA,
        }, indent=2))
        return 0

    run_dir.mkdir(parents=True, exist_ok=True)
    usb_dir = run_dir / ("usb-console-2" if args.live_session else "usb-console")
    usb_dir.mkdir(parents=True, exist_ok=True)
    ctrl = run_dir / "ctrl.json"
    ctrl.unlink(missing_ok=True)

    preflight: dict[str, Any] = {}
    if not args.live_session:
        fb_now = subprocess.run(["fastboot", "devices"], capture_output=True, text=True).stdout
        if args.serial in fb_now:
            if not args.allow_from_fastboot:
                raise SystemExit("Device in fastboot; pass --allow-from-fastboot or boot Stock Android for preflight.")
        else:
            preflight = adb_preflight(args.serial, args.min_soc, args.min_mv, args.max_temp_c)
        ensure_fastboot(args.serial, args.allow_from_fastboot)

    cons_out_p = run_dir / ("console2.out.log" if args.live_session else "console.out.log")
    cons_err_p = run_dir / ("console2.err.log" if args.live_session else "console.err.log")
    cons_out = open(cons_out_p, "w", encoding="utf-8")
    cons_err = open(cons_err_p, "w", encoding="utf-8")
    console_secs = args.console_seconds
    if args.mode == "both" and console_secs < 900:
        console_secs = 900
    cons = subprocess.Popen(
        [
            sys.executable, str(REPO_ROOT / "tools" / "device" / "elden_usb_console.py"),
            "--listen", "--query", "status", "--status-interval", "5",
            "--expect-session", session, "--control-file", str(ctrl),
            "--output", str(usb_dir), "--seconds", str(console_secs),
        ],
        stdout=cons_out,
        stderr=cons_err,
    )
    time.sleep(2.5)
    if cons.poll() is not None:
        cons_out.close()
        cons_err.close()
        raise SystemExit("elden_usb_console.py exited early")

    exit_code = 1
    results: dict[str, Any] = {
        "mode": args.mode,
        "image": str(img),
        "session": session,
        "expect_sha": expect_sha,
        "gb_version_delta": GB_VERSION_DELTA,
        "preflight": preflight,
    }
    try:
        if not args.live_session:
            frc = flash_image(wb, img, stock_img, expect_sha, run_dir / "flash-log-1")
            results["flash_rc"] = frc
            if frc != 0:
                return 10

        if args.mode == "pixreg":
            exit_code = watch_pixreg(run_dir, args.pixreg_passes, min(args.console_seconds - 40, 280), cons_out_p.name)
            send_ctrl(ctrl, session, "fastboot")
            time.sleep(4.0)
        else:
            t0 = time.monotonic()
            ip = None
            while time.monotonic() - t0 < 200.0:
                cand = args.ip or find_ip(run_dir)
                if cand:
                    st, body = http_get(f"http://{cand}:17777/health", 5.0)
                    if st == 200:
                        ip = cand
                        log(f"IP {ip} {body.decode('utf-8', 'replace').strip()}")
                        break
                time.sleep(2.0)
            if not ip:
                log("ABORT: no :17777 IP within 200s")
                send_ctrl(ctrl, session, "fastboot")
                exit_code = 2
            else:
                ok_pre, pre_c, pre_g, pst = pull_db(ip, run_dir, "pre.db")
                log(f"PRE_DB ok={ok_pre} st={pst} cpu={pre_c} gpu={pre_g}")
                pre_crashes: set[tuple[str, str, int]] | None = None
                st_pc, body_pc = http_get(f"http://{ip}:17777/crashes", 10.0)
                if st_pc == 200 and body_pc:
                    (run_dir / "pre_crashes.json").write_bytes(body_pc)
                    pre_crashes = parse_crashes_set(body_pc)
                    log(f"PRE_CRASHES count={len(pre_crashes)}")
                time.sleep(8.0)
                ori0, ori0_code = detect_orient_code(run_dir)
                layout = detect_layout(run_dir, args.layout)
                log(f"LAYOUT selected={layout} (requested={args.layout})")
                order = ["landscape", "portrait"] if ori0 == "landscape" else ["portrait", "landscape"]
                modes_to_run = (["gpu", "cpu"] if args.gpu_first else ["cpu", "gpu"]) if args.mode == "both" else [args.mode]
                all_ok = True
                bench_docs: dict[str, Any] = {}
                for m in modes_to_run:
                    tmo = args.gpu_timeout if m == "gpu" else args.cpu_timeout
                    ok_m, pre_c, pre_g, doc_m = run_gb6_mode(
                        ip, session, run_dir, ctrl, m, order, pre_c, pre_g, tmo,
                        pre_crashes=pre_crashes,
                        reset_to_home=(len(bench_docs) > 0),
                        layout=layout,
                        orient_code=ori0_code,
                    )
                    bench_docs[m] = doc_m
                    all_ok = all_ok and ok_m
                results["benchmarks"] = bench_docs
                results["safari_new_crashes"] = pull_diagnostics_and_safari_smoke(ip, run_dir, args.pull_gpu_diag)
                send_ctrl(ctrl, session, "fastboot")
                exit_code = 0 if all_ok else 3
    finally:
        cons_out.flush()
        cons_err.flush()
        results["telemetry"] = analyze_serial_telemetry(run_dir)
        if not args.no_restore and results.get("flash_rc", 0) == 0:
            fb_ok = wait_for_fastboot(args.serial, 65)
            if cons.poll() is None:
                time.sleep(2.0)
                cons.terminate()
                try:
                    cons.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    cons.kill()
                    cons.wait(timeout=5)
            results["fastboot_return"] = fb_ok
            if fb_ok:
                stock_rc = restore_stock_and_verify(wb, stock_img, img, run_dir, args.serial)
                results["stock_restore_rc"] = stock_rc
                if stock_rc != 0 and exit_code == 0:
                    exit_code = 5
            else:
                log("WARN: device did not return to fastboot within 65s; Stock restore skipped")
                results["stock_restore_rc"] = -1
                if exit_code == 0:
                    exit_code = 5
        elif cons.poll() is None:
            time.sleep(2.5)
            cons.terminate()
            try:
                cons.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cons.kill()
                cons.wait(timeout=5)
        cons_out.close()
        cons_err.close()
        (run_dir / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        log(f"SUMMARY saved to {run_dir / 'summary.json'} (exit_code={exit_code})")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
