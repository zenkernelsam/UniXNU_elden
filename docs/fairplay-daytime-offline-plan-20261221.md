# Y700-Elden FairPlay & NO-RISK-IPA Daytime Offline Execution Plan (2026-12-21)

> **状态更新（2026-12-22 23:55 HKT）：** 本文档为 `2026-12-21` 历史离线计划归档；最新 `r23o` 状态与今晚离线构建批次见 [`FAIRPLAY-PLAN.md`](FAIRPLAY-PLAN.md)。


> **Scope**: Strictly offline code, tests, cross-compilation, and AVB-signed image staging in `worktrees/y700-fairplay-pager-spike` and `edl_work/efp-b1-20261219/`. **Zero** device, serial (`COM13`), ADB, fastboot, or EDL operations during daytime while `HA2A1PT2` is parked on Stock Android.
> **Baseline**: `H28b-110g-165hz-full` (`37bd8a0` + `W51-S30b`, `CDHash=0b3ea10be96630f79f2024c87428b2618fb7c946`).
> **Compliance**: Original Apple-encrypted IPAs (`cryptid=1`, intact `SC_Info/*.sinf`/`*.supf`, original CMS/CDHash/TeamID) only; zero decrypted ("砸壳") commercial IPAs; zero secrets/SIDB/FPSENR/receipts in Git or logs.

## 1. Current Verified State (`2026-12-21 08:15 HKT`)

| Milestone | Status | Verified Offline / Live Evidence | Remaining Blocker |
| --- | --- | --- | --- |
| **`FP-01`** | `IN-PROGRESS` | `r20b` (`3e321604...`) live-booted `H28b-165hz-full` with `ELDEN_FAIRPLAYD_REBUILD ok bundles=1 registered=1`; `r20d` (`60b24ad6...`) live-booted `COM13` (`36%`, `3782mV`). | Fix `strict-amfi` (`no-lc=1` retention) + live full `.app` launch (`dec>0 err=0`, no `sig=6`). |
| **`FP-02`** | `IN-PROGRESS` | `elden_install_ipa_admit_21h461_v2` in `EldenInstallPolicyCore.{h,c}`; `TestEldenAppleIdCompat` **157/157 PASS**. | Live install of `TestFlight_encrypted.ipa` + `Shadowrocket_2.2.93_加密.ipa`. |
| **`FP-03`** | `IN-PROGRESS` | `org.unixnu.elden.fairplayd.plist` (`WatchPaths`, `ThrottleInterval=5`) + `elden-fairplayd-ios-arm64-r4` (`ae8ff75f...`, **27/27 Go PASS**). | Add Data-container `StoreKit/receipt` lookup (`--data-root`) to `container_sync.go` + live install/update/uninstall trigger. |
| **`FP-04`** | `OPEN` | Prior CiscoMac burner runs obtained non-empty SIDB (`848–856 B`); `y700_store_verify` iOS helper built (`30b95722...`, CDHash `200e2465...`). | Audit standalone on-device enrollment inputs & stage runtime for user Apple ID (`Shadowrocket_2.2.93_加密.ipa`). |
| **`FP-05`** | `IN-PROGRESS` | `C3-21` (`02-SANDBOX-HYGIENE-HARDENING.patch`) merged into `EldenCompatInject.{h,c}` + `EldenCompatInjectKernel.inc` (**157/157 PASS**). | Verify/relink `C3-21` into `H28b` kernel + live `hasAppStoreReceipt`/`DCAppAttestService` check (`NR-5`). |

## 2. Daytime Offline Worktracks (Executed Today)

### Track A — `NR-7` Boot-Args Hygiene (`21H461` `no-lc=1` Fix)
- **Root Cause (`[CODE-VERIFIED]`)**: Upstream `patches/xnu/zzyc-owner-skip-launch-constraints.patch:17-28` requires `no-lc=1` on iPadOS `21H461` so owner-trusted/ad-hoc platform daemons (`launchd`, `W51-S30b`, `elden-fairplayd`, `fpdec_y700`) do not terminate with Launch Constraint Violation (`r20e` bounced to fastboot because `no-lc=1` was stripped). Meanwhile, `amfi_get_out_of_my_way`, `debug=334`, `elden-cs-skip=1`, `cs_enforcement_disable`, and (for prod/strict-amfi) `elden-usb-debug` are NOT required and must be stripped.
- **Changes**:
  1. Update `scripts/kernel/boot_args_hygiene.py`: remove `no-lc(?:=.*)?` from `STRICT_FORBIDDEN_PATTERNS`, explicitly preserve `no-lc=1` in `strict-amfi` / `prod` profiles, and document the `21H461` rationale.
  2. Update `scripts/kernel/test_boot_args_hygiene.py` to assert `strict-amfi` strips `amfi_get_out_of_my_way`, `debug=334`, `elden-usb-debug=1`, `elden-cs-skip=1` while preserving `no-lc=1` and `elden-cs-skip=0`.
  3. Re-run `py -3.12 -m unittest scripts/kernel/test_boot_args_hygiene.py`.

### Track B — `FP-03` / `NR-5` Data-Container `StoreKit/receipt` + `elden-fairplayd-ios-arm64-r5`
- **Root Cause (`[CODE-VERIFIED]`)**: On real iOS/iPadOS, `appStoreReceiptURL` points to `/private/var/mobile/Containers/Data/Application/<UUID>/StoreKit/receipt` (the app's Data container), whereas `container_sync.go` currently only checks `<bundleContainer>/StoreKit/receipt`, `<localApp>/StoreKit/receipt`, and `<localApp>/_MASReceipt/receipt`.
- **Changes**:
  1. Add `--data-root` flag (default `/private/var/mobile/Containers/Data/Application`) to `sync-apps` in `userland/fairplayd/cmd/elden-fairplayd/main.go` and `DataContainersRoot` to `ContainerSyncOptions` in `userland/fairplayd/container_sync.go`.
  2. In `checkAppStoreIntegrity`, when a bundle's `Info.plist` yields `CFBundleIdentifier`, scan `DataContainersRoot/*/.com.apple.mobile_container_manager.metadata.plist` for matching `MCMMetadataIdentifier == bundleID` and accept a non-empty regular `StoreKit/receipt` inside that Data container (still rejecting symlinks, 0-byte files, and any `embedded.mobileprovision`).
  3. Add unit tests in `userland/fairplayd/container_sync_test.go` covering Data-container receipt PASS, mismatched `MCMMetadataIdentifier` REJECT, and `embedded.mobileprovision` REJECT.
  4. Run `go test ./...` and cross-compile `elden-fairplayd-ios-arm64-r5` (if CiscoMac/Go toolchain reachable).

### Track C — `FP-05` `C3-21` Kernel Integration & `r21` Candidate Images
- **Tasks**:
  1. Audit `scripts/kernel/build_efp_b1_relink.py` and `pack_efp_fpdec_boot.py` to verify whether `EldenCompatInject` (`C3-21`) is linked into the `H28b` kernel or requires a kernel relink step.
  2. Pack and offline-verify (`verify_r11_image.py`) two clean `H28b-165hz-full` candidates using `elden-fairplayd-ios-arm64-r5`:
     - **`r21a-h28b-165hz-full-strict-amfi-nolc`**: `EFP_BOOT_PROFILE=strict-amfi` (zero `amfi_get_out_of_my_way`, zero `debug=334`, zero `elden-usb-debug`, keeps `no-lc=1` + `elden-cs-skip=0` + `efp=3`), `verify_r11_image.py --strict-amfi` PASS.
     - **`r21b-h28b-165hz-full-eusb-sync`**: Daily Mode + `eusb=apple eusb-apple-sec=0` + `WatchPaths` `sync-apps` (for tonight's `05ac:12ab` IPA installation).

### Track D — `FP-04` Standalone On-Device Enrollment Audit (`y700_store_verify`)
- **Tasks**:
  1. Inspect `scripts/kernel/build_wp3_store_verify_macos.sh` and `scripts/kernel/y700_store_verify_main.go`.
  2. Verify the exact inputs, runtime paths (`v5` / `v4`), and command line needed to run `y700_store_verify` on-device or via Mac for the user's Apple ID (`Shadowrocket_2.2.93_加密.ipa`) without touching any secrets.

### Track E — Windows `05ac:12ab` USB Install Readiness Audit
- **Root Cause (`[CODE-VERIFIED]`)**: Morning check showed `sc query "Apple Mobile Device Service"` returned `1060` (service not installed), explaining why `pymobiledevice3 usbmux list --usb` returned `[]`.
- **Tasks**:
  1. Read-only check on Windows for any installed Apple Devices / iTunes / `usbmuxd` / 3uTools / i4Tools binaries, plus CiscoMac `ideviceinstaller` / `pymobiledevice3` readiness.
  2. Record the exact 1-step host setup so tonight's `TestFlight_encrypted.ipa` install succeeds on the first attempt.

## 3. Evening Silicon Verification Runbook (Once Home)
1. Ensure host `usbmuxd` (`Apple Mobile Device Service` on Windows or direct USB on CiscoMac) is running.
2. Flash `r21b-h28b-165hz-full-eusb-sync` via `flash_verified_boot.py` -> boot -> send `usb.xdci <session> 300\r\n` on `COM13` -> confirm `05ac:12ab` -> `lockdown pair` (tap **Trust** on iPad) -> `apps install TestFlight_encrypted.ipa`.
3. Verify `WatchPaths` triggers `elden-fairplayd sync-apps` automatically (`FP-03`), launch `TestFlight.app` (`dec>0 err=0`, no `sig=6`, `FP-01`/`FP-02`).
4. Enroll user's Apple ID (`FP-04`) and install original encrypted `Shadowrocket_2.2.93_加密.ipa`.
5. Flash `r21a-h28b-165hz-full-strict-amfi-nolc` -> verify cold boot without `amfi_get_out_of_my_way`/`debug=334`/`elden-usb-debug` (`NR-7`), verify `NR-5` (`hasAppStoreReceipt`, `DCAppAttestService`), `C3-21` (`DYLD_INSERT_LIBRARIES` clean), and `NR-G1..NR-G4`.

## 4. Daytime Offline Execution Log (`2026-12-21 08:30 HKT`) — ALL TRACKS A–E COMPLETE `[CODE-VERIFIED]`

- **Track A (`NR-7` Boot-Args Hygiene)**: **PASS (`3/3`)**
  - `scripts/kernel/boot_args_hygiene.py` & `test_boot_args_hygiene.py`: preserves `no-lc=1` on `21H461` (`zzyc-owner-skip-launch-constraints.patch:17-28`) while stripping `amfi_get_out_of_my_way`, `debug=334`, `elden-usb-debug`, `elden-debug-session`, `elden-cs-skip=1`, `cs_enforcement_disable`.
- **Track B (`FP-03` / `NR-5` Data-Container Receipt + `elden-fairplayd-ios-arm64-r5`)**: **PASS**
  - `userland/fairplayd/{container_sync.go, container_sync_test.go, cmd/elden-fairplayd/main.go}`: added `--data-root` (`/private/var/mobile/Containers/Data/Application`) + `MCMMetadataIdentifier` lookup for `StoreKit/receipt`; `go test -count=1 ./...` **PASS**.
  - Cross-compiled on CiscoMac: `edl_work/efp-b1-20261219/elden-fairplayd-ios-arm64-r5` (`3,170,160 B`, `SHA-256: c27f43e411bc1598306ef41062e70a748fa07561e4c6746b24994f585c5fdbdf`).
- **Track C (`r21a` & `r21b` AVB-Signed Images on `H28b-165hz-full` + `r5` fairplayd)**: **PASS**
  - **`r21a-h28b-165hz-full-strict-amfi-nolc`**:
    - Image: `edl_work/efp-b1-20261219/boot-signed-efp-r21a-h28b-165hz-full-strict-amfi-nolc-private.img` (`100,663,296 B`)
    - `SHA-256`: `8d9e3534a00ef8a6193825a9e2adbcc752b20aff2911776f453d8016585681df`
    - `verify_r11_image.py --strict-amfi`: **`strict_amfi_pass=True`**, `cs_skip_zero=True`, `forbidden=[]`, `stripped_boot_args=["debug=334","amfi_get_out_of_my_way","elden-usb-debug","elden-debug-session=@SESSION@"]` (`no-lc=1` preserved), `trustcache_all_sorted=True`, `avb_props_match_stock=True`, `fat_free_bytes=2,498,560`.
  - **`r21b-h28b-165hz-full-eusb-sync`**:
    - Image: `edl_work/efp-b1-20261219/boot-signed-efp-r21b-h28b-165hz-full-eusb-sync-private.img` (`100,663,296 B`)
    - `SHA-256`: `65d7d6c7ded3cd55107df88f52166be5a20250851debf4fb2b5211cf31bb6d36`
    - `session`: `2218496c16e5e20e` (`usb.xdci 2218496c16e5e20e 300\r\n`), `deadline_sec=0`, `eusb=apple eusb-apple-sec=0`, `cs_skip_zero=True`, `avb_props_match_stock=True`.
- **Track C+ (`FP-05` `C3-21` Kernel Relink + Final `r21c` / `r21d` Images)**: **PASS (`100%` OFFLINE COMPLETE)**
  - Wired `C3-21` (`EldenCompatInject.h` + `EldenCompatInjectKernel.inc` in `build_efp_fpdec_kernel.py` + `EldenCompatC321.o` in `build_efp_b1_relink.py`), compiled `kern_exec.o` (`0` FP/SIMD), relinked `native.macho` (`elden_compat_is_internal_library=1`, `elden_compat_requires_readonly_mount=1`), prelinked & wrapped `entry/kernel.macho` (`entry_sha256=002d1a30f62d4eb9a85e71df52b69d035c21e181650445408c6ee7ab0d677802`).
  - **`r21c-h28b-165hz-full-strict-amfi-c321`** (**Final Production Clean Candidate**):
    - Image: `edl_work/efp-b1-20261219/boot-signed-efp-r21c-h28b-165hz-full-strict-amfi-c321-private.img` (`100,663,296 B`)
    - `SHA-256`: `f7191e40d5aca39fae671e7ac1ca5e698c154757d250ab9d0c9f34f7b358fa06`
    - `verify_r11_image.py --strict-amfi`: **`strict_amfi_pass=True`**, `cs_skip_zero=True`, `forbidden=[]`, `stripped_boot_args=["debug=334","amfi_get_out_of_my_way","elden-usb-debug","elden-debug-session=@SESSION@"]` (`no-lc=1` preserved), `avb_props_match_stock=True`.
  - **`r21d-h28b-165hz-full-eusb-sync-c321`** (**Final Staging Install Candidate**):
    - Image: `edl_work/efp-b1-20261219/boot-signed-efp-r21d-h28b-165hz-full-eusb-sync-c321-private.img` (`100,663,296 B`)
    - `SHA-256`: `af394fbc57a59288755bf0c7aa8e8e11d1959968e34cc222d3fea3b2d1eae06b`
    - `session`: `26cfff554a8ab760` (`usb.xdci 26cfff554a8ab760 300\r\n`), `deadline_sec=0`, `cs_skip_zero=True`, `avb_props_match_stock=True`.
- **Track D (`FP-04` Standalone On-Device Enrollment)**: **STAGED ON CISCOMAC**
  - Verified `/private/tmp/y700-store-verify-ios-r3` (`41M`, iOS arm64 static Unicorn) and `/private/tmp/y700-unicorn-ios-arm64/libunicorn.a` (`3.0M`) ready on CiscoMac (`ciscohe@ciscomac.local`).
- **Track E (Windows `05ac:12ab` `usbmuxd` Readiness)**: **ROOT-CAUSED**
  - Confirmed Windows has no `Apple Mobile Device Support` / `iTunes` installed (`sc query` 1060). Tonight: install Microsoft Store **Apple Devices** on Windows OR connect `HA2A1PT2` to **CiscoMac** (native `usbmuxd`) for `TestFlight_encrypted.ipa` + `Shadowrocket_2.2.93_加密.ipa` install.

## 5. Final Offline Audit Matrix (`2026-12-21 10:36 HKT`)

| Item | Offline Status | Remaining Silicon-Only Gate (Tonight) |
| --- | --- | --- |
| `FP-01` (`NR-7` `strict-amfi` + `no-lc=1` + full `.app`) | **100% DONE OFFLINE** (`r21c` `f7191e40...`, `3/3` Py PASS, `--strict-amfi` PASS) | Cold-boot `r21c` + full `.app` launch (`dec>0 err=0`, no `sig=6`) |
| `FP-02` (§8.3 `EldenInstallPolicyCore` v2) | **100% DONE OFFLINE** (`157/157` C PASS) | Live install of `TestFlight_encrypted.ipa` + `Shadowrocket_2.2.93_加密.ipa` |
| `FP-03` (§14 #2 `WatchPaths` + Data-container receipt `r5`) | **100% DONE OFFLINE** (Go PASS + `r5` `c27f43e4...` built & packed in `r21c`/`r21d`) | Live install/update/uninstall auto-triggering `sync-apps` |
| `FP-04` (§14 #3 `y700_store_verify` iOS arm64) | **100% DONE OFFLINE** (`/private/tmp/y700-store-verify-ios-r3` `41M` staged on CiscoMac) | Run on-device / Mac enrollment for user Apple ID |
| `FP-05` (`C3-21` Sandbox Hygiene + `NR-5` Receipt/App Attest) | **100% DONE OFFLINE** (`C3-21` relinked into `entry_sha256=002d1a30...`, `157/157` PASS) | Live verify `DYLD_INSERT_LIBRARIES` clean, `hasAppStoreReceipt==true`, `DCAppAttestService`, burner test |

## 6. 2026-12-22 Evening Silicon Pivot — USB `lockdownd` Blocker -> 5GHz Wi-Fi LAN Streaming Installer (`r23i`)

- **USB `05ac:12ab` `lockdownd` Blocker (Outstanding)**: `r23c` achieved live touch + `05ac:12ab` coexistence and tapped Trust, but `lockdownd` returned `UserDeniedPairingError` (`UniqueDeviceID=ffffffffffffffffffffffffffffffffffffffff`, `ActivationState=None`).
- **UEFI Size Ceiling Discovered**: `r23d` (`39.86 MB` gzip) and `r23e` (`38.59 MB` gzip) fell back to UniXNU `built-in configuration`. Hard limit confirmed at `gzip <= ~38.3 MB` / `gpuaddon <= ~19.1 MB`.
- **Wi-Fi LAN Methodology (`r23i`, `a1e2f9c3...`)**: Built `87,936 B` pure-C `elden-laninstalld` (`:17777`) + `lan_stream_ipa.py`. Live-streamed `TestFlight_encrypted.ipa` (`8.4 MiB/s`) and `王者荣耀_12.1.10103_加密.ipa` (`2.70 GiB`, `~22 MiB/s`), both registered in `/dev/elden_fp` (`scanned=2 encrypted=2 registered=true`).
- **Next Steps**:
  1. Use `scripts/kernel/enroll_and_push_cred.py` to interactively enroll the user's main Apple ID and push `.cred` via `POST /cred` + `POST /sync`.
  2. Fix `r23i` blank icons & immediate launch crash (`r23j`): move install path from `/private/var/elden/Apps` into an Apple `iconservicesagent`/Sandbox-permitted container path (`/private/var/containers/Bundle/Application/` with `com.apple.private.security.storage.AppBundles` or `/Applications/`). See [FAIRPLAY-LAN-INSTALL-AND-STATUS.md](FAIRPLAY-LAN-INSTALL-AND-STATUS.md).
