# Y700 Elden FairPlay — 5GHz Wi-Fi LAN Streaming IPA Methodology, UEFI Size Ceiling & Outstanding USB Blocker (2026-12-22)

> **状态更新（2026-12-22 23:55 HKT）：** 本文档记录停留在 `r23i` 阶段；**最新实机基线已推进至 `r23o`（王者荣耀已进游戏，`TestFlight` 报 `key_mismatch`，Wi-Fi 电池门禁已放宽至 `10%/3.40V`）。** 完整规划、NX789J 审计与离线构建清单见 [`FAIRPLAY-PLAN.md`](FAIRPLAY-PLAN.md)。


- **Worktree**: `D:\Desktop\Git\Patch\Y700-Elden\worktrees\y700-fairplay-pager-spike`
- **Target Device**: Lenovo Legion Y700 Gen 4 (`TB322FC` / `HA2A1PT2`, `SM8750P`, iPadOS 17.7.11 `21H461`, XNU `10063`, ARM64 4KB pages)
- **Compliance (`NO-RISK-IPA`)**: Official Apple-encrypted IPAs (`cryptid=1`, intact `SC_Info/*.sinf`/`*.supf`, original Apple CMS/CDHash/TeamID) only. Zero decrypted (`*_砸壳.ipa`) commercial IPAs; zero secrets/passwords/OTPs/SIDB/FPSENR/keybags in Git or logs.

## 1. Active Live Silicon Baseline (`r23i`, `[CODE-VERIFIED] 2026-12-22`)

- **Image**: `edl_work/efp-b1-20261219/boot-signed-efp-r23i-h32-110g-165hz-full-lan-apps-private.img` (`100,663,296 B`)
- **SHA-256**: `a1e2f9c3dc33953e31096956dd39718df90e6cc381ed87c074805b9df49c03b5`
- **Session**: `25bd29299be83955` (`avb_props_match_stock=true`, `gpuaddon_bytes=19,093,056`, `fat_free_bytes=8,581,120`, `gzip=38,276,605 B`)
- **Kernel**: `/root/elden-r86-work/efp-b1-20261222-h32-r23c/entry/kernel.macho` (`entry_sha256=68c432c208a661ea8d0e0914011b03db14ba2f166db379a1efe9a3cefb508fe8`)
- **Stock Android Rollback**: `signing/phase5_resign/boot_signed.img` (`SHA-256: 8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`)
- **Live Boot & Installed Apps (`2026-12-22 20:44–20:47 HKT`)**:
  - `COM13` online, `ELDEN_APPREGD_LAUNCH pid=56`, `ELDEN_FAIRPLAYD_LAUNCH pid=70`, `ELDEN_LANINSTALLD listen=:17777`, `ELDEN_LANINSTALLD_IP port=17777 ips=192.168.68.55`.
  - Gate 0 `TestFlight_encrypted.ipa` (`com.apple.TestFlight`, `443 files`, `19.54 MiB`) streamed in `2.3s` (`8.4 MiB/s`), registered via `elden-appregd --register-package`, `reg_rc=0`, `sync_rc=0`.
  - Target `王者荣耀_12.1.10103_加密.ipa` (`com.tencent.smoba`, `2.70 GiB`) streamed at `~22 MiB/s` over 5GHz Wi-Fi LAN, registered via `elden-appregd --register-package`, confirmed via `POST /sync`: `scanned=2 encrypted=2 registered=true` (`com.apple.TestFlight gen=1`, `com.tencent.smoba gen=1`).

## 2. 5GHz Wi-Fi LAN Streaming IPA Installation Methodology (`[CODE-VERIFIED]`)

To completely bypass the broken USB `lockdownd` pairing stack while respecting the strict UEFI boot payload size ceiling, `r23i` introduces a pure-C LAN streaming installer:

### Architecture
- **Device Daemon**: `userland/laninstalld/elden_laninstalld.c` (~460 lines POSIX C, zero external dependencies), cross-compiled on macOS (`xcrun --sdk iphoneos clang -arch arm64 -Os`, `87,936 B`, `CDHash=893ed015ba9be54fcdd5d3accbe0293e6a367c31`, ad-hoc signed with `platform-application` + `com.apple.private.security.no-container`).
- **Bootstrap Swap (`EFP_LANINSTALLD_SWAP_BIN`)**: `launchd` bootstraps `org.unixnu.elden.fairplayd` (`/usr/libexec/elden-fairplayd`, `pid=70`). `pack_efp_fpdec_boot.py` places `elden-laninstalld` at `bin/elden-fairplayd` and moves Go `elden-fairplayd-ios-arm64-r5` (`3,170,160 B`, `CDHash=f00fe1e62d9af2c4e3a63c46eb61d418e08a1cd6`) to `bin/elden-fairplayd-sync`, adding both CDHashes to TrustCache Module 11 (re-sorted).
- **HTTP/TCP Endpoints (`:17777` on Wi-Fi `en0`, e.g. `192.168.68.55:17777`)**:
  - `GET /health` — returns daemon status, local IPv4 list, and `active_cred` (`/private/var/db/elden-user.cred` if present, else `/usr/libexec/TestFlight.cred`).
  - `POST /cred` — atomically saves a new user FairPlay credential (`0600`) to `/private/var/db/elden-user.cred` without reflashing.
  - `POST /sync` — invokes `/usr/libexec/elden-fairplayd-sync sync-apps --apps-root <APPS_ROOT> --cred <active_cred> --fpdec /usr/libexec/fpdec_y700 --dev /dev/elden_fp`.
  - `POST /install-stream?bundle_id=<id>&app_name=<App.app>` — streams unpacked IPA entries directly to APFS storage using a lightweight binary frame format:
    - Per file: `uint32_le path_len` + `uint32_le mode` + `uint64_le data_len` + `rel_path` + `raw_bytes` (symlinks detected via `0170000 == 0120000`).
    - EOF sentinel: `path_len = 0`.
    - Writes `.com.apple.mobile_container_manager.metadata.plist` (`MCMMetadataContentClass=1`), runs `/usr/libexec/elden-appregd --register-package <app_dir>` as `uid=501` (`mobile`), then runs `elden-fairplayd-sync sync-apps` as `root`.
- **Host Client**: `edl_work/efp-b1-20261219/lan_stream_ipa.py`
  - Health: `py -3.12 edl_work\efp-b1-20261219\lan_stream_ipa.py --health`
  - Stream IPA: `py -3.12 edl_work\efp-b1-20261219\lan_stream_ipa.py --ipa <path_to_encrypted.ipa>`
  - Push `.cred` & Sync: `py -3.12 edl_work\efp-b1-20261219\lan_stream_ipa.py --cred <file.cred>` followed by `--sync`
  - Measured throughput on 5GHz 80MHz Wi-Fi (`ch5210`): `8.4 MiB/s` (443 small files, `TestFlight`) and `~22 MiB/s` (`2.70 GiB` `王者荣耀_12.1.10103_加密.ipa`, ~2 minutes total, zero RAM buffering).

## 3. Hard UEFI Boot Payload Size Ceiling (`[CODE-VERIFIED]`)

Live silicon A/B testing on `HA2A1PT2` (`2026-12-22`) proved a hard UEFI/UniXNU loader payload ceiling:

| Build | Binary Added | `gpuaddon_bytes` | `boot.img` `gzip` Payload | Boot Result |
| --- | --- | --- | --- | --- |
| `r23c` | `elden-fairplayd-r5` (`3.17 MB`) | `19,084,536 B` | `38,269,701 B` (`38.27 MB`) | **PASS** (`COM13` in `<20s`) |
| `r23d` | Go `elden-fairplayd-r6` (`7.20 MB`, `net/http`) | `20,684,800 B` | `39,861,716 B` (`39.86 MB`) | **FAIL** (UniXNU `built-in configuration`, `drivers 0 loaded`, `aka.ms/devicerecovery`) |
| `r23e` | Go `elden-fairplayd-r7` (`3.88 MB`, stripped raw-socket) | `19,412,992 B` | `38,587,848 B` (`38.59 MB`) | **FAIL** (same `built-in configuration` fallback) |
| `r23i` | `elden-fairplayd-r5` + C `elden-laninstalld` (`87,936 B`) | `19,093,056 B` | `38,276,605 B` (`38.28 MB`) | **PASS** (`COM13` + Wi-Fi LAN `:17777` LIVE) |

**Engineering Rule**: Keep `gpuaddon <= ~19.1 MB` and `boot.img` gzip payload `<= ~38.3 MB`. All future on-device helper daemons packed into `gpuaddon` must be lightweight C/ObjC (`< 200 KB`), never multi-MB Go binaries.

## 4. Outstanding Issues & Root-Cause Analysis

### Issue A (Outstanding): USB `05ac:12ab` `lockdownd` Pairing Failure (`UserDeniedPairingError`)
- **Status**: `OPEN` (bypassed for IPA install via Wi-Fi LAN `elden-laninstalld`; still required if native USB `usbmuxd` / Xcode / Apple Devices sync is desired).
- **Observed on `r23c` (`2026-12-22`)**:
  - `eusb=apple` enumerates `05ac:12ab` cleanly on Windows (`Apple Devices` + `pymobiledevice3`), and live touch coexistence (`EldenAppleUsbXdci` + `WatchdogTrial`) allows tapping **Trust** on the iPadOS dialog.
  - However, `lockdownd` still rejects pairing with `UserDeniedPairingError`, reporting `UniqueDeviceID=ffffffffffffffffffffffffffffffffffffffff` and `ActivationState=None`.
- **Next Investigation**: Audit `lockdownd` / `mobileactivationd` / `MobileGestalt` UDID & activation ticket provisioning on UniXNU iPadOS `21H461`.

### Issue B (Active on `r23i`): Blank SpringBoard Icons & Immediate Crash on Tap
- **Observed on `r23i` (`2026-12-22 21:30 HKT`)**: Both `TestFlight` and `王者荣耀` appear on SpringBoard with blank/generic icons and crash immediately when tapped.
- **Root Causes**:
  1. **Sandbox / Container Path Boundary (affects BOTH `TestFlight` and `王者荣耀`)**: In `r23i`, `APPS_ROOT` was moved to `/private/var/elden/Apps` because `mkdir("/private/var/containers/Bundle/Application/...")` failed in `r23h`. On iPadOS `21H461`, `iconservicesagent` and the App Sandbox (`Sandbox.kext` / `containermanagerd`) only permit reading bundle assets and launching `@"User"` apps from `/private/var/containers/Bundle/Application/` (or `/Applications/`). Placing user bundles under `/private/var/elden/Apps` blocks icon loading (blank icons) and causes immediate sandbox/launch termination on tap.
     - **Fix (`r23j` candidate)**: Grant `elden-laninstalld` `com.apple.private.security.storage.AppBundles` (and/or inspect exact `errno` on `/private/var/containers/Bundle/Application` vs `/Applications`) so bundles install into an Apple-sandbox-permitted path.
  2. **Account Credential Mismatch (affects `王者荣耀` / main Apple ID apps)**: `r23i` ships with burner `/usr/libexec/TestFlight.cred`. Commercial encrypted IPAs purchased under the user's main Apple ID require pushing that account's own `FPSENR2` (`4184 B`) `.cred` to `/private/var/db/elden-user.cred` via `POST /cred` + `POST /sync`.

## 5. One-Command Manual Apple ID Login & LAN Credential Push (`FP-04`)

Use `worktrees/y700-fairplay-pager-spike/scripts/kernel/enroll_and_push_cred.py` to interactively sign in to your Apple ID on your own terminal (zero password/OTP/key logging) and push the resulting `.cred` directly to Y700 over 5GHz Wi-Fi LAN:

- **From Windows PowerShell (invokes interactive `ssh -t` to CiscoMac `ipadecrypt-pr69`, then pushes to Y700)**:
  ```powershell
  py -3.12 worktrees\y700-fairplay-pager-spike\scripts\kernel\enroll_and_push_cred.py --host 192.168.68.55
  ```
- **Directly on CiscoMac Terminal**:
  ```bash
  python3 enroll_and_push_cred.py --host 192.168.68.55
  ```
- **Push an existing `.cred` file directly**:
  ```powershell
  py -3.12 worktrees\y700-fairplay-pager-spike\scripts\kernel\enroll_and_push_cred.py --host 192.168.68.55 --cred-file <path_to_cred>
  ```
