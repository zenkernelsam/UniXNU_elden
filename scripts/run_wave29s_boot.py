import json, subprocess, sys, time
from pathlib import Path

WORKTREE = Path(r"C:\Users\Cisco He\.codex\worktrees\elden-stage7-fast-present-outside\UniXNU_elden")
WORKBENCH = Path(r"D:\Desktop\Git\Patch\Y700-Elden")
BUILD_DIR = WORKBENCH / r"edl_work\stage7-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd-20261206"
IMG = BUILD_DIR / "boot-signed-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd.img"
AUDIT = BUILD_DIR / "audit-stage7-fullstack-13p822g-m2v-pr84-wave29s-champion-wifi-bt-rot-kbd.json"
STOCK = WORKBENCH / r"signing\phase5_resign\boot_signed.img"
OUT_BASE = WORKBENCH / r"edl_work\wave29s-20261206"
FASTBOOT = Path(r"D:\Desktop\Git\SchoolBox\Tools\platform-tools_ADB\fastboot.exe")

# Lock -> Unlock -> Spotlight (frame-6) -> Home -> Settings -> General -> Keyboard -> Keyboards (frame-7) -> Back -> Text Replacement -> '+' (frame-8) -> fastboot
STEPS = [
    (52, "frame", {}),
    (57, "swipe-up", {}),
    (63, "frame", {}),
    (68, "swipe", {"x1": 16384, "y1": 10000, "x2": 16384, "y2": 22000}),  # Spotlight
    (76, "frame", {}),
    (81, "home", {}),
    (86, "tap-settings", {}),
    (93, "tap", {"x": 20000, "y": 14600}),  # General -> Keyboard
    (99, "tap", {"x": 20000, "y": 2700}),   # Keyboard -> Keyboards row
    (105, "frame", {}),                     # Capture Keyboards list!
    (110, "tap", {"x": 14500, "y": 1100}),  # Back to Keyboard
    (115, "tap", {"x": 20000, "y": 4600}),  # Keyboard -> Text Replacement
    (120, "tap", {"x": 31200, "y": 1100}),  # Tap '+' (non-Spotlight text field!)
    (127, "frame", {}),                     # Capture Text Replacement '+' keyboard!
    (132, "fastboot", {}),
]


def wait_fastboot(timeout_s: float = 90.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        r = subprocess.run([str(FASTBOOT), "devices"], capture_output=True, text=True, timeout=15)
        if "HA2A1PT2" in r.stdout:
            return
        time.sleep(1.0)
    raise TimeoutError("Timed out waiting for HA2A1PT2 in fastboot")


def run_boot(boot_name: str, do_flash: bool) -> None:
    audit_data = json.loads(AUDIT.read_text(encoding="utf-8"))
    img_sha = audit_data["image_sha256"]
    session = audit_data["session"]
    bdir = OUT_BASE / boot_name
    bdir.mkdir(parents=True, exist_ok=True)
    ctrl = bdir / "control.json"
    if ctrl.exists():
        ctrl.unlink()
    logger_cmd = [
        sys.executable, str(WORKTREE / "tools/device/elden_usb_console.py"),
        "--listen",
        "--seconds", "195",
        "--wait-seconds", "120",
        "--status-interval", "2",
        "--expect-session", session,
        "--control-file", str(ctrl),
        "--output", str(bdir),
    ]
    logger_log = (bdir / "runner_stdout.log").open("w", encoding="utf-8")
    proc = subprocess.Popen(logger_cmd, stdout=logger_log, stderr=subprocess.STDOUT)
    time.sleep(2.5)

    if do_flash:
        flash_out = OUT_BASE / "flash"
        flash_cmd = [
            sys.executable, str(WORKTREE / "tools/device/flash_verified_boot.py"),
            "--workbench", str(WORKBENCH),
            str(IMG), str(STOCK),
            "--write",
            "--expect-sha", img_sha,
            "--output", str(flash_out),
        ]
        print(f"[{boot_name}] Flashing Wave 29s image (sha={img_sha[:16]}...)...", flush=True)
        fr = subprocess.run(flash_cmd, capture_output=True, text=True, timeout=180)
        (OUT_BASE / "flash_runner.log").write_text(fr.stdout + "\n" + fr.stderr, encoding="utf-8")
        if fr.returncode != 0:
            proc.terminate()
            raise RuntimeError(f"flash_verified_boot failed: {fr.stdout}\n{fr.stderr}")
        print(f"[{boot_name}] Flash verified & reset sent.", flush=True)
    else:
        print(f"[{boot_name}] Rebooting HA2A1PT2 from fastboot...", flush=True)
        rr = subprocess.run([str(FASTBOOT), "-s", "HA2A1PT2", "reboot"], capture_output=True, text=True, timeout=30)
        if rr.returncode != 0:
            proc.terminate()
            raise RuntimeError(f"fastboot reboot failed: {rr.stdout}\n{rr.stderr}")

    open_t0 = None
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Logger exited prematurely rc={proc.returncode}")
        bins = sorted(bdir.glob("*.bin"))
        if bins and bins[-1].stat().st_size > 1024:
            open_t0 = time.monotonic()
            print(f"[{boot_name}] CDC streaming started: {bins[-1].name}", flush=True)
            break
        time.sleep(0.5)
    if open_t0 is None:
        proc.terminate()
        raise RuntimeError(f"[{boot_name}] Timed out waiting for CDC stream")

    for idx, (target_sec, cmd, extra) in enumerate(STEPS, 1):
        while time.monotonic() - open_t0 < target_sec:
            if proc.poll() is not None:
                break
            time.sleep(0.5)
        if proc.poll() is not None:
            print(f"[{boot_name}] Logger exited before step {idx} ({cmd})", flush=True)
            break
        payload = {"id": f"w29s-{boot_name}-{idx}", "session": session, "command": cmd}
        payload.update(extra)
        tmp = bdir / "control.json.tmp"
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(ctrl)
        print(f"[{boot_name}] Step {idx:02d}/{len(STEPS)} at t={time.monotonic()-open_t0:.1f}s: {cmd}", flush=True)

    proc.wait(timeout=120)
    logger_log.close()
    print(f"[{boot_name}] Logger finished rc={proc.returncode}", flush=True)


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "boot1":
        run_boot("boot1", do_flash=True)
    elif mode == "boot2":
        wait_fastboot()
        run_boot("boot2", do_flash=False)
    elif mode == "both":
        run_boot("boot1", do_flash=True)
        wait_fastboot()
        run_boot("boot2", do_flash=False)
        wait_fastboot()
        print("[both] Boot #1 & Boot #2 complete; HA2A1PT2 back in fastboot.", flush=True)
    else:
        raise SystemExit(f"Unknown mode {mode}")
