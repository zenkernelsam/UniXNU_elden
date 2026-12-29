#!/usr/bin/env python3
"""Automated Geekbench 6 CPU & GPU (Metal) benchmark runner & telemetry collector
for Y700-Elden (HA2A1PT2 / TB322FC).

Supports both:
  - Unmodified H35c-110g (COM13 kernel HID + frame-hd + :17777 read-only pulls)
  - Goal 14 GB6 sprint images (:17777 /unlock, /launch, /tap, /swipe, /screen with COM13 fallback)

Enforces strict 5-minute hard timeouts per benchmark stage and never touches
Sony BH905ND69G / COM19 / I9100 or protected files.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

GB6_BUNDLE = "com.primatelabs.ios.geekbench6"
HISTORY_REL = "Library/Application Support/history.db"
ANDROID_BASELINE = {
    "cpu_sc": 3182,
    "cpu_mc": 10034,
    "gpu_vulkan": 24439,
    "gpu_opencl_ref": 17490,
    "version": "6.7.1",
}
TARGETS_90 = {
    "cpu_sc": 2864,
    "cpu_mc": 9031,
    "gpu_metal_min": 22000,
    "gpu_metal_target": 24439,
}

# Logical landscape-right (3040x1904) default coordinate helpers.
# Physical HID space (0..32767) is fixed to portrait 1904x3040:
#   orient=4 (landscape-right): hx = v * 32767, hy = (1 - u) * 32767.
def norm_to_hid(u: float, v: float, orient: str = "landscape-right") -> tuple[int, int]:
    u = max(0.0, min(1.0, u))
    v = max(0.0, min(1.0, v))
    if orient == "portrait":
        hx, hy = u, v
    elif orient == "landscape-left":
        hx, hy = 1.0 - v, u
    else:
        hx, hy = v, 1.0 - u
    return int(round(hx * 32767)), int(round(hy * 32767))


def http_get(url: str, timeout: float = 8.0) -> tuple[int, bytes, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, resp.read(), ctype
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc).encode("utf-8", errors="replace"), "text/plain"


def parse_history_db(db_path: pathlib.Path) -> dict:
    out: dict = {"cpu": None, "gpu": None, "cpu_runs": 0, "gpu_runs": 0, "all_docs": []}
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return out
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        rows = list(cur.execute("SELECT id, type, description, json, created_at FROM documents ORDER BY id ASC"))
        for doc_id, doc_type, desc, raw_json, created_at in rows:
            d = json.loads(raw_json)
            entry: dict = {
                "id": doc_id,
                "type": doc_type,
                "description": desc,
                "created_at": created_at,
                "version": d.get("version"),
                "score": d.get("score"),
                "multicore_score": d.get("multicore_score"),
                "valid": d.get("valid"),
                "url": (d.get("browser") or {}).get("url"),
                "sections": [],
            }
            for s in d.get("sections") or []:
                sec = {
                    "name": s.get("name"),
                    "score": s.get("score"),
                    "valid": s.get("valid"),
                    "workloads": [],
                }
                for w in s.get("workloads") or []:
                    sec["workloads"].append({
                        "id": w.get("id"),
                        "name": w.get("name"),
                        "score": w.get("score"),
                        "valid": w.get("valid"),
                        "runtime": w.get("runtime"),
                        "optimize_runtime": w.get("optimize_runtime"),
                        "transfer_runtime": w.get("transfer_runtime"),
                        "thermal_state": w.get("thermal_state"),
                    })
                entry["sections"].append(sec)
            out["all_docs"].append(entry)
            if doc_type == 0:
                out["cpu"] = entry
                out["cpu_runs"] += 1
            elif doc_type == 1:
                out["gpu"] = entry
                out["gpu_runs"] += 1
    finally:
        conn.close()
    return out


def parse_com13_log(log_path: pathlib.Path) -> dict:
    summary: dict = {
        "gov_lines": 0,
        "gov_last": None,
        "gov_peak_khz": [0, 0],
        "gov_transient_skips": 0,
        "gov_confirmed": 0,
        "gov_sets": 0,
        "gov_ts_max": [0, 0],
        "gov_ts1_ge6": 0,
        "gov_tc_max": 0,
        "gov_pm_samples": [],
        "gov_sc_hits": 0,
        "gov_mc_hits": 0,
        "dcvs_votes": 0,
        "dcvs_max_opp": 0,
        "dcvs_last": None,
        "llcc_lines": [],
        "smmu_huge_lines": [],
        "ux_lines": [],
        "battery_first": None,
        "battery_last": None,
        "tsens_max_cpu_mc": None,
        "gpu_faults": 0,
        "smmu_faults": 0,
        "panics": 0,
        "ip_detected": None,
    }
    if not log_path.is_file():
        return summary
    text = log_path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if "ELDEN_LANDIAGD_IP " in line:
            m = re.search(r"ips=([0-9.,]+)", line)
            if m:
                summary["ip_detected"] = m.group(1).split(",")[0]
        if "ELDEN_CPU_GOV mode=4" in line or "ELDEN_CPU_GOV m=4 " in line:
            summary["gov_lines"] += 1
            if "phase=running" in line or "phase=end" in line or " m=4 running " in line or " m=4 end " in line:
                summary["gov_last"] = line.strip()
                mp = re.search(r"(?:peak-khz|pk)=(\d+),(\d+)", line)
                if mp:
                    summary["gov_peak_khz"] = [
                        max(summary["gov_peak_khz"][0], int(mp.group(1))),
                        max(summary["gov_peak_khz"][1], int(mp.group(2))),
                    ]
                ms = re.search(r"(?:sets=(\d+)\s+confirmed=(\d+)|sc=(\d+)/(\d+))", line)
                if ms:
                    summary["gov_sets"] = int(ms.group(1) or ms.group(3))
                    summary["gov_confirmed"] = int(ms.group(2) or ms.group(4))
                mt = re.search(r"(?:transient|\be)=(\d+)", line)
                if mt:
                    summary["gov_transient_skips"] = max(summary["gov_transient_skips"], int(mt.group(1)))
                mts = re.search(r"\bts=(\d+),(\d+)", line)
                if mts:
                    t0, t1 = int(mts.group(1)), int(mts.group(2))
                    summary["gov_ts_max"] = [max(summary["gov_ts_max"][0], t0), max(summary["gov_ts_max"][1], t1)]
                    if t1 >= 6:
                        summary["gov_ts1_ge6"] += 1
                mtc = re.search(r"\btc=(-?\d+),(-?\d+),(-?\d+)", line)
                if mtc:
                    hi = max(int(mtc.group(1)), int(mtc.group(2)), int(mtc.group(3)))
                    summary["gov_tc_max"] = max(summary["gov_tc_max"], hi)
                mpm = re.search(r"\bpm=(\d+)", line)
                if mpm and int(mpm.group(1)) > 0:
                    summary["gov_pm_samples"].append(int(mpm.group(1)))
            if "sc_hits=" in line:
                msh = re.search(r"sc_hits=(\d+)\s+mc_hits=(\d+)", line)
                if msh:
                    summary["gov_sc_hits"] = int(msh.group(1))
                    summary["gov_mc_hits"] = int(msh.group(2))
        if "ELDEN_GPU_DCVS_TUNE vote=" in line:
            summary["dcvs_votes"] += 1
            summary["dcvs_last"] = line.strip()
            mo = re.search(r"opp=\d+->(\d+)", line)
            if mo:
                summary["dcvs_max_opp"] = max(summary["dcvs_max_opp"], int(mo.group(1)))
        if "ELDEN_GPU_LLCC" in line and len(summary["llcc_lines"]) < 10:
            summary["llcc_lines"].append(line.strip())
        if "ELDEN_SMMU_HUGE" in line and len(summary["smmu_huge_lines"]) < 10:
            summary["smmu_huge_lines"].append(line.strip())
        if "ELDEN_UX " in line and len(summary["ux_lines"]) < 10:
            summary["ux_lines"].append(line.strip())
        if "ELDEN_BATTERY published" in line:
            if summary["battery_first"] is None:
                summary["battery_first"] = line.strip()
            summary["battery_last"] = line.strip()
        if "ELDEN_THERMAL_LEVEL " in line:
            mc = re.search(r"cpu_d0=(-?\d+)\s+cpu_d1=(-?\d+)", line)
            if mc:
                hi = max(int(mc.group(1)), int(mc.group(2)))
                if summary["tsens_max_cpu_mc"] is None or hi > summary["tsens_max_cpu_mc"]:
                    summary["tsens_max_cpu_mc"] = hi
        if re.search(r"\bGPU_FAULT\b", line):
            summary["gpu_faults"] += 1
        if re.search(r"\bSMMU_FAULT\b", line):
            summary["smmu_faults"] += 1
        if re.search(r"\bpanic\s*\(|kernel data abort", line, re.I):
            summary["panics"] += 1
    return summary


def format_report_md(label: str, db_info: dict, log_info: dict, session: str) -> str:
    lines = [
        f"### {label} (`session={session}`)",
        "> Version note: Stock Android 16 baseline is Geekbench `6.7.1`; iPadOS 17.7.11 is Geekbench `6.7.2` (1 patch delta).",
        "",
    ]
    cpu = db_info.get("cpu")
    if cpu:
        sc = cpu.get("score") or 0
        mc = cpu.get("multicore_score") or 0
        lines.append(
            f"- **CPU**: SC **`{sc}`** ({sc / ANDROID_BASELINE['cpu_sc'] * 100:.1f}% of `3,182`), "
            f"MC **`{mc}`** ({mc / ANDROID_BASELINE['cpu_mc'] * 100:.1f}% of `10,034`), "
            f"valid=`{cpu.get('valid')}`, ver=`{cpu.get('version')}`"
        )
    else:
        lines.append("- **CPU**: *(no CPU run found)*")
    gpu = db_info.get("gpu")
    if gpu:
        gs = gpu.get("score") or 0
        lines.append(
            f"- **GPU Metal**: **`{gs}`** ({gs / ANDROID_BASELINE['gpu_vulkan'] * 100:.1f}% of Vulkan `24,439`), "
            f"valid=`{gpu.get('valid')}`, ver=`{gpu.get('version')}`"
        )
        for sec in gpu.get("sections") or []:
            lines.append("")
            lines.append("| Workload | ID | Score | Valid | Runtime (s) | Opt (s) | Xfer (s) |")
            lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
            for w in sec.get("workloads") or []:
                lines.append(
                    f"| {w['name']} | {w['id']} | {w['score']} | {w['valid']} | "
                    f"{w['runtime']:.5f} | {w['optimize_runtime']:.5f} | {w['transfer_runtime']:.5f} |"
                )
    else:
        lines.append("- **GPU Metal**: *(no GPU run found)*")
    lines.append("")
    pm_info = f"pm={log_info.get('gov_pm_samples')[-6:]}" if log_info.get("gov_pm_samples") else "pm=quiet"
    lines.append(
        f"- **Telemetry**: `ELDEN_CPU_GOV` peak=`{log_info.get('gov_peak_khz')}` kHz, "
        f"sets/confirmed=`{log_info.get('gov_sets')}/{log_info.get('gov_confirmed')}`, "
        f"errors/transient=`{log_info.get('gov_transient_skips')}`, "
        f"ts_max=`{log_info.get('gov_ts_max')}` ts1>=6=`{log_info.get('gov_ts1_ge6')}` "
        f"tc_max=`{log_info.get('gov_tc_max')}C` {pm_info} "
        f"sc/mc_hits=`{log_info.get('gov_sc_hits')}/{log_info.get('gov_mc_hits')}`, "
        f"DCVS votes=`{log_info.get('dcvs_votes')}` maxOPP=`{log_info.get('dcvs_max_opp')}`, "
        f"GPU_FAULT=`{log_info.get('gpu_faults')}`, SMMU_FAULT=`{log_info.get('smmu_faults')}`, "
        f"panics=`{log_info.get('panics')}`"
    )
    if log_info.get("battery_last"):
        lines.append(f"- **Battery (end)**: `{log_info['battery_last']}`")
    if log_info.get("ux_lines"):
        lines.append(f"- **G14-UX**: `{log_info['ux_lines']}`")
    return "\n".join(lines) + "\n"


def pull_all_artifacts(ip: str, out_dir: pathlib.Path, pull_crashes: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict = {}
    targets = {
        "health.json": f"http://{ip}:17777/health",
        "diag.json": f"http://{ip}:17777/diag",
        "net-diag.json": f"http://{ip}:17777/net-diag",
        "crashes.json": f"http://{ip}:17777/crashes",
        "gb6-history.db": f"http://{ip}:17777/app-data?bundle_id={GB6_BUNDLE}&file={urllib.parse.quote(HISTORY_REL, safe='')}",
        "gpu-trace.json": f"http://{ip}:17777/gpu-diag?format=perfetto",
    }
    for fname, url in targets.items():
        code, body, _ = http_get(url, timeout=15.0)
        results[fname] = {"code": code, "bytes": len(body)}
        if code == 200:
            (out_dir / fname).write_bytes(body)
        else:
            (out_dir / (fname + ".err")).write_bytes(body)
    if pull_crashes and (out_dir / "crashes.json").is_file():
        try:
            cdata = json.loads((out_dir / "crashes.json").read_text("utf-8", errors="replace"))
            cdir = out_dir / "crashes"
            for item in (cdata.get("files") or [])[:12]:
                name = item.get("name", "")
                if any(k in name for k in ("Geekbench", "SpringBoard", "backboardd", "panic", "Jetsam")):
                    cdir.mkdir(exist_ok=True)
                    u = f"http://{ip}:17777/crash?name={urllib.parse.quote(name)}&dir={urllib.parse.quote(item.get('dir','root'))}"
                    cc, cb, _ = http_get(u, timeout=10.0)
                    if cc == 200:
                        (cdir / name).write_bytes(cb)
        except Exception as exc:  # noqa: BLE001
            results["crash_pull_err"] = str(exc)
    return results


def send_control_cmd(ctrl_path: pathlib.Path, session: str, cmd: str, **kwargs) -> None:
    ident = f"{cmd}-{int(time.time() * 1000) % 1000000000}"
    payload = {"id": ident, "session": session, "command": cmd, **kwargs}
    tmp = ctrl_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, ctrl_path)


def capture_screen(ip: str, out_path: pathlib.Path, scale: int = 4) -> tuple[bool, str]:
    code, body, ctype = http_get(f"http://{ip}:17777/screen?scale={scale}", timeout=12.0)
    if code == 200 and body[:2] == b"BM":
        out_path.write_bytes(body)
        return True, str(out_path)
    return False, body.decode("utf-8", errors="replace")[:200]


def wait_for_new_doc(ip: str, doc_type: int, prev_count: int, timeout_s: int, out_db: pathlib.Path) -> tuple[bool, dict]:
    deadline = time.monotonic() + timeout_s
    url = f"http://{ip}:17777/app-data?bundle_id={GB6_BUNDLE}&file={urllib.parse.quote(HISTORY_REL, safe='')}"
    last_info: dict = {}
    while time.monotonic() < deadline:
        code, body, _ = http_get(url, timeout=10.0)
        if code == 200 and len(body) > 4096:
            tmp = out_db.with_suffix(".poll.db")
            tmp.write_bytes(body)
            try:
                info = parse_history_db(tmp)
                last_info = info
                key = "cpu_runs" if doc_type == 0 else "gpu_runs"
                if info.get(key, 0) > prev_count:
                    os.replace(tmp, out_db)
                    return True, info
            except Exception:  # noqa: BLE001
                pass
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
        time.sleep(5.0)
    return False, last_info


def run_selftest(db_path: pathlib.Path, log_path: pathlib.Path) -> int:
    db_info = parse_history_db(db_path)
    log_info = parse_com13_log(log_path)
    assert db_info["cpu"] is not None and db_info["gpu"] is not None, "Expected CPU & GPU docs"
    assert db_info["cpu"]["score"] == 1173 and db_info["cpu"]["multicore_score"] == 4732
    assert db_info["gpu"]["score"] == 5831 and db_info["gpu"]["valid"] == 0
    assert log_info["gov_peak_khz"] == [3532800, 4320000], f"Bad peak kHz: {log_info['gov_peak_khz']}"
    hx, hy = norm_to_hid(0.5, 0.99, "landscape-right")
    assert 32000 <= hx <= 32767 and 16000 <= hy <= 17000, f"Bad HID unlock map: {(hx, hy)}"
    print(format_report_md("SELFTEST r24w + H35c", db_info, log_info, "f55e88042faf2111"))
    print("SELFTEST PASS")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    ps = sub.add_parser("selftest")
    ps.add_argument("--db", type=pathlib.Path, required=True)
    ps.add_argument("--log", type=pathlib.Path, required=True)

    pp = sub.add_parser("pull")
    pp.add_argument("--ip", required=True)
    pp.add_argument("--out", type=pathlib.Path, required=True)
    pp.add_argument("--log", type=pathlib.Path)
    pp.add_argument("--session", default="unknown")
    pp.add_argument("--label", default="Run")

    pr = sub.add_parser("parse")
    pr.add_argument("--db", type=pathlib.Path, required=True)
    pr.add_argument("--log", type=pathlib.Path, required=True)
    pr.add_argument("--session", default="unknown")
    pr.add_argument("--label", default="Run")

    pa = sub.add_parser("auto")
    pa.add_argument("--ip", required=True)
    pa.add_argument("--session", required=True)
    pa.add_argument("--out", type=pathlib.Path, required=True)
    pa.add_argument("--label", default="AutoRun")
    pa.add_argument("--timeout-s", type=int, default=300)
    pa.add_argument("--cpu-xy", default="0.80,0.68", help="normalized u,v for Run CPU Benchmark")
    pa.add_argument("--gpu-tab-xy", default="0.12,0.22", help="normalized u,v for GPU sidebar tab")
    pa.add_argument("--gpu-run-xy", default="0.80,0.72", help="normalized u,v for Run GPU Benchmark")
    pa.add_argument("--ctrl-file", type=pathlib.Path, help="optional COM13 control-file JSON for kernel home wake")
    pa.add_argument("--skip-cpu", action="store_true")
    pa.add_argument("--skip-gpu", action="store_true")

    a = p.parse_args()
    if a.cmd == "selftest":
        return run_selftest(a.db, a.log)
    if a.cmd == "parse":
        db_info = parse_history_db(a.db)
        log_info = parse_com13_log(a.log)
        print(format_report_md(a.label, db_info, log_info, a.session))
        return 0
    if a.cmd == "pull":
        res = pull_all_artifacts(a.ip, a.out)
        print(json.dumps(res, indent=2))
        db_info = parse_history_db(a.out / "gb6-history.db")
        log_info = parse_com13_log(a.log) if a.log else {}
        md = format_report_md(a.label, db_info, log_info, a.session)
        (a.out / "report.md").write_text(md, encoding="utf-8")
        (a.out / "summary.json").write_text(json.dumps({"artifacts": res, "db": db_info, "log": log_info}, indent=2), encoding="utf-8")
        print(md)
        return 0
    if a.cmd == "auto":
        a.out.mkdir(parents=True, exist_ok=True)
        # 1. Health + baseline history snapshot
        hc, hb, _ = http_get(f"http://{a.ip}:17777/health", timeout=8.0)
        if hc != 200:
            print(f"ERROR: :17777/health unreachable on {a.ip} (code={hc})")
            return 2
        health = json.loads(hb.decode("utf-8", errors="replace"))
        print(f"HEALTH: {health}", flush=True)
        pull_all_artifacts(a.ip, a.out / "pre", pull_crashes=False)
        pre_db = parse_history_db(a.out / "pre/gb6-history.db")
        prev_cpu = pre_db.get("cpu_runs", 0)
        prev_gpu = pre_db.get("gpu_runs", 0)
        print(f"PRE_RUNS: cpu={prev_cpu} gpu={prev_gpu}", flush=True)

        # 2. Unlock (prefer COM13 kernel home wake if --ctrl-file supplied) + launch Geekbench 6
        if a.ctrl_file:
            send_control_cmd(a.ctrl_file, a.session, "home")
            print(f"CTRL_HOME sent via {a.ctrl_file}", flush=True)
            time.sleep(3.5)
        else:
            uc, ub, _ = http_get(f"http://{a.ip}:17777/unlock", timeout=12.0)
            print(f"UNLOCK ({uc}): {ub.decode('utf-8', errors='replace').strip()}", flush=True)
            time.sleep(1.0)
        lc, lb, _ = http_get(f"http://{a.ip}:17777/launch?bundle_id={GB6_BUNDLE}", timeout=30.0)
        print(f"LAUNCH ({lc}): {lb.decode('utf-8', errors='replace').strip()}", flush=True)
        time.sleep(3.5)
        pc, pb, _ = http_get(f"http://{a.ip}:17777/proc?q=Geekbench", timeout=8.0)
        print(f"PROC ({pc}): {pb.decode('utf-8', errors='replace').strip()}", flush=True)
        ok_s, s_msg = capture_screen(a.ip, a.out / "screen-gb6-home.bmp", scale=2)
        print(f"SCREEN_HOME ({ok_s}): {s_msg}", flush=True)

        def tap_uv(uv_str: str, tag: str) -> None:
            u, v = (float(p) for p in uv_str.split(","))
            tc, tb, _ = http_get(f"http://{a.ip}:17777/tap?x={u:.4f}&y={v:.4f}&coord=norm&orient=landscape-right", timeout=8.0)
            print(f"TAP {tag} ({u:.3f},{v:.3f}) -> ({tc}): {tb.decode('utf-8', errors='replace').strip()}", flush=True)

        if not a.skip_cpu:
            tap_uv(a.cpu_xy, "run_cpu")
            ok_c, info_c = wait_for_new_doc(a.ip, 0, prev_cpu, a.timeout_s, a.out / "gb6-cpu.db")
            if not ok_c:
                capture_screen(a.ip, a.out / "screen-cpu-timeout.bmp", scale=2)
                print(f"TIMEOUT: CPU benchmark did not finish in {a.timeout_s}s. IP={a.ip} screenshot={a.out / 'screen-cpu-timeout.bmp'}", flush=True)
            else:
                print(f"CPU_DONE: SC={info_c['cpu']['score']} MC={info_c['cpu']['multicore_score']}", flush=True)
                time.sleep(2.0)

        if not a.skip_gpu:
            tap_uv(a.gpu_tab_xy, "gpu_tab")
            time.sleep(1.0)
            tap_uv(a.gpu_run_xy, "run_gpu")
            ok_g, info_g = wait_for_new_doc(a.ip, 1, prev_gpu, a.timeout_s, a.out / "gb6-gpu.db")
            if not ok_g:
                capture_screen(a.ip, a.out / "screen-gpu-timeout.bmp", scale=2)
                print(f"TIMEOUT: GPU benchmark did not finish in {a.timeout_s}s. IP={a.ip} screenshot={a.out / 'screen-gpu-timeout.bmp'}", flush=True)
            else:
                print(f"GPU_DONE: score={info_g['gpu']['score']} valid={info_g['gpu']['valid']}", flush=True)

        res = pull_all_artifacts(a.ip, a.out)
        print(json.dumps(res, indent=2), flush=True)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
