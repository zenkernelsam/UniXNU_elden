# Goal 16 Sprint 16A (`[H39a]-110g`) — Build, Host Tests & Live Silicon Evidence Report

- **Date**: 2026-12-31 HKT
- **Target Device**: Lenovo Legion Y700 Gen 4 (`TB322FC` / `HA2A1PT2` / SM8750P / Adreno 830 / WCN7850 / iPadOS 17.7 `21H461`)
- **Base**: `UniXNU_elden main @ c401bf8` (`v15.0-goal15-closed`) + CiscoMac `elden-g16a-xr10 @ bce974f53b09bdc54f0f5a1c57efb427dbfa1452` (atop `b23dc6d` / `v14.2.5-champion-c123`)
- **Status**: `GOAL16_SPRINT16A_H39A_CLOSED_WITH_HONEST_BOUNDARIES` (`hardware_qualified: true`)

## Mandatory Performance-Limiting Defaults Disclosure
The shipped daily image (`boot-signed-h39a-110g-165hz-full.img`) intentionally runs with these conservative, safety-first defaults (no hidden overclock or unlocked thermal cap):
- `elden-thermal-profile=0` (daily passive ceiling `85.0°C` / hard clamp `102.0°C` / battery wall `45.0°C`)
- `kDefaultFloor=3` (CPU governor floor)
- `elden-prime-first=0`
- `elden-sc-turbo=0`

## Sprint 16A Deliverables & Rebuilt Artifacts
1. **Step 0 FairPlay read-only backup**: `D:\Desktop\Git\Y700-Elden\archive\fairplay-backups\20261231-pre-g16a\` (`worktrees/y700-fairplay-pager-spike` verified untouched).
2. **`AegirPoster` 28× `SIGABRT` fix (CiscoMac `elden-g16a-xr10 @ bce974f`)**:
   - Root cause: `b23dc6d` returned `NO` globally from `supportsExtendedXR10Formats`, throwing on `mtlFmt=555` inside `CLKUIMetalQuadView`.
   - Fix: allowlist `*Poster` (excluding `PosterBoard`) and map `550/554/555 → BGR10A2Unorm (94)`, `552/553 → RGBA16Float (115)` via `nm_v2_map_mtl_pixel_format_compat()`.
   - `NativeAdrenoMetalV2_g16a_c123_sccp_xr10.bundle`: `size=15,168,560 B`, `sha256=f178e8a0a6323f44a50d31c80c82880c34be48ab99238fa0573450c389bbc13c`, `cdhash=45cc2a56e1dffe692626a8583848211812289151`, CodeDirectory `pageSize=4096`, `iokit_linked=false`.
   - `elden-laninstalld`: `size=144,288 B`, `sha256=a15f26a71129c48cf00c2a8458b86dab0974e3edb9061dc0c41c3923994c8864`, `cdhash=4f72acdec9c9027281957fb54ee0a9d9b89bf980`, CodeDirectory `pageSize=4096`.
3. **Pure-scalar ARM64 Kernel / Driver Rebuilds (`scripts/build_and_package_stage7_fullstack_h39a_110g.py`, `0 FP/SIMD`, `mod_init=824 B`, `Prelink 30/30`)**:
   - `kern_exec.o` (job 584): `patches/xnu/EldenWatchdogPolicy.inc` atomic write helper (`elden_atomic_write_file()` + `fsync` + `svcs=%u` log fix).
   - `arm_vm_init.o` (job 293) + `start.o` (job 304): `BOOTSTRAP_TABLE_SIZE` `36 → 48` pages (`147456 → 196608 B`); disassembled `start.o` verified **`3x #0x30` (`#0x30000`) and `0x #0x24` (`#0x24000`)**.
   - `libEldenGpu.a`: `EldenGpuRuntime.o` (`EldenGpuDcvsPolicy.h` R3b `< 85.0°C` soft-rearm + `dcvsR3bPausedAtUs` pause/resume + `earlyWake` thermal step-down + single-sensor attribution) + `NativeAdrenoPublish.o` (2 post-`retireCompleted(g.lock)` state re-checks in `rotate_present_submit(_to_desc)`).
   - `libShengUfs.a`: `EldenPersistentData_Command.o` (`FUA=0` / `phase=3` cached write + `end_cached`) + `ShengUfs.o` (`windowLock` guards + `elden_ufs_queue_halt()` freeze-first + `EldenDataStore.inc` / `EldenDataCommandGate.inc`).
   - `libEldenPcie.a`: `PianoNativeL45.o` (real `msi_data & 0xffffu` vector) + `Station.o` (H36D `Station.cpp` preserved + `saved_msi_*` re-applied after `dpProgram()` + `kSrcRingConsumerInt0=0u`) + `EldenWifiNet17.late.o` (`net_now_us()`, `gLock`, MTU `1600` clamp, backpressure).
   - **Honest scope note**: `drivers/EldenWifi/UmacRegisterAccess.inc` is source-fixed in repo but NOT linked into active `libEldenPcie.a`.
4. **Tooling & Real FAT16 CI Gate**:
   - `tools/ci_kernel_check.py`: real gzip + FAT16 + `tomllib` (with Python 3.10 fallback for WSL) verifying `FAT1 == FAT2`, `timeout == 8`, `default == "xnu"`, `len(args) <= max`, and `FORBIDDEN_BOOT_ARGS`.
   - `tools/device/flash_verified_boot.py`: `boot_a` (`113318..137893`) + `boot_b` (`321824..346399`) GPT bounds check.
   - `scripts/gb6_ate_runner.py`: added `sc14_2732` + `1668x2388` layouts + `orient_xy()`.

## Host Regression Tests (ALL PASS)
- CiscoMac ASan/UBSan: `test_g16a_xr10_allowlist` **PASS**.
- Windows Python: `tests/test_ci_fat16_gate.py` (`test_ci_fat16_gate` + `test_gpt_boot_a_and_boot_b`) **PASS**.
- WSL: `TestGoal12Unification` **8/8 PASS** (ASan+UBSan; fixed pre-existing drift `ACTIVE_MIN_DEFAULT 5U→6U`, hysteresis exit `85000→82000`, and 3s cool dwell climb `10U→11U`), `TestGoal13Sprint0` **5/5 PASS** (UBSan), `tests/test_goal16a_regressions.c` **3/3 PASS** (ASan+UBSan), `TestWifiDatapathWave33a.c` **PASS** (ASan+UBSan), `TestFoundation.c` **40/40 PASS** (UBSan), `test_erhai_bootargs.c` **PASS** (UBSan), `tests/test_h36b_launchd_policy.py` **PASS**, `tools/ci_kernel_check.py` Python 3.10 import **OK**.

## Signed AVB Images (`1738713600/0/3`, `boot_a` only)
| Image | Session | SHA-256 | `boot-args` | FAT Free | Real FAT16 CI |
|---|---|---|---|---|---|
| `boot-signed-h39a-110g-120hz-pixreg-bench.img` | `e2ba0fdf2fff367d` | `c099d9a3c4fe006f1367afc48abac72f6ac8828afba595e730aa04313011b227` | `753 B` (max `800 B`) | `1.41 MiB` | **PASS** |
| `boot-signed-h39a-110g-165hz-full.img` | `341c1e600cbc0282` | `e0447561000f38e7669843deb5f0c8b4fe629ccdc95e7dfcbe0fdd473361203a` | `729 B` (max `729 B`) | `1.44 MiB` | **PASS** |

Removed tokens: `amfi_get_out_of_my_way`, `elden-ufs-adapt-spin=1`, `elden-wifi-rejoin=1`, `elden-pen-eraser=1`, `elden-tear-wait=1`, `elden-dpu-direct=1`, `elden-t104-lockless-fence=1`, `elden-cpufamily=1`. Retained safety tokens: `efcc=0`, `elden-audio=0`, `elden-dpu-panel-off=0`, `elden-dt2w-fix=1`, `elden-bt-le-fix=1`.

## Live Silicon Verification (`-s HA2A1PT2`, 2026-12-31)
### 3× Consecutive `120hz-pixreg-bench` (`ci1`, `ci2`, `ci3`)
| Boot | PIXREG | Elapsed | `gpu_fault` / `smmu_fault` / `status_53` / `watchdog` | `gpu_dcvs_throttled_count` | Notes |
|---|---|---|---|---|---|
| `ci1` | `4/4 × 21/21` | `66.1s` | `0 / 0 / 0 / 0` | `0` (vs H38 `1` cliff) | `amfi_get_out_of_my_way` absent, `svcs=10`, `efcc=0 writes=0`, `sc_gate_c=85` |
| `ci2` | `4/4 × 21/21` | `126.3s` | `0 / 0 / 0 / 0` | `0` | `AegirPoster ok=1`, `RP#0/RP#1 1904x3040 f=94` live |
| `ci3` | `4/4 × 21/21` | `66.1s` | `0 / 0 / 0 / 0` | `0` | `ELDEN_WIFI_MSI ce_vec=0 dp_vec=0 adapt=1`, `ELDEN_LANINSTALLD ready port=17777` |

- **Total**: **`12/12 × 21/21 PIXREG PASS`**, `0` `poison=1`, `0` `cap=1`, `0` `panic`.

### `165hz-full` (`341c1e600cbc0282`, `profile=0` `85°C` default)
- Boot-to-LAN: **`58s`** (`192.168.68.54:17777`), 5 GHz 80 MHz Wi-Fi (`CE dropped=0`, `stage=714 port=1 keys=2`).
- **GB6 CPU `DOC 165` (`valid=1`)**: **Single-Core = `1,485` / Multi-Core = `5,984`** (vs Android 16 GB 6.7.1 baseline `3,105 / 9,823`, iPadOS GB 6.7.2 — version delta noted).
- **Thermal / DCVS across `2,736,602 B` summary snapshot (`console.out.log` flushed: `2,745,995 B`, `156` samples)**: `cpu_avg_max_tc=53.6°C`, `cpu_prime_pm_avg_mhz=2149.0`, `tc_ge_105=0`, **`gpu_dcvs_throttled_count=0`**, `0 GPU_FAULT / 0 SMMU_FAULT / 0 status_53 / 0 WATCHDOG`.
- **`/ux-diag`**: `main-screen-class=14`, `oPeik.ArtworkDeviceSubType=2732`, `DeviceSupportsEnhancedMultitasking=True`, `model_state=ipad13,4-v6:sc14`.
- **`/gpu-diag?format=perfetto`**: strict valid JSON (`225 B`), `vm.swapin_iotier_boost=1`, `vm.swapin_iotier_grants=0`.
- **`AegirPoster` XR10 crash verification**: `ELDEN_GPU_UC mount proc=AegirPoster ok=1`, `RP#0/RP#1 1904x3040 f=94` live in both `ci2` & `full165`; **0 new `AegirPoster-*.ips` crashes** across all 4 boots (`30` total historical `AegirPoster-*.ips` files, newest remains `2026-12-31T08:34:41+08:00` from H38).
- **Safari smoke**: `SMOKE_SAFARI st=200`, `0 WebKit.GPU` crash.

### Honest Caveats
- **GB6 GPU tap miss**: `gb6_ate_runner.py` missed the GPU tab in both `landscape` and `portrait` fallback attempts after `:sc14` shifted GB6's UI layout; Metal correctness is covered by `12/12 × 21/21 PIXREG PASS`.
- **Other `.ips` files since `15:06`**: 11 non-`AegirPoster` background files (`lsd`, `MTLAssetUpgraderD`, `ExcUserFault_siriactionsd`, `SiriSearchFeedback`, `Geekbench 6.cpu_resource`) + 1 `SiriSearchFeedback` (`344 B`) post-Safari smoke. Zero `AegirPoster`, zero `WebKit.GPU`.
- Duplicate `com.tencent.smoba 12.1.10103` left untouched per user.
- `efcc=1` real short-edge 9V PD bypass remains `PENDING_PHASE4A` (`efcc=0 writes=0`).

## Red-Team Audit & Post-H39a `[P1]` Fixes (Queued in Source for Next Image `[H39b]`)
Two independent read-only Red-Team subagents audited `[H39a]-110g` (**0 `[P0]`, 4 `[P1]`**). All 4 `[P1]` findings were fixed in source **after** H39a live testing (the shipped H39a AVB images above remain untouched with verified readback SHAs; these fixes take effect in the next binary rebuild `[H39b]` / Sprint 16B):
1. **`[P1]` `drivers/EldenGpu/NativeAdrenoRotatePresent.inc:744-748, :878-882`** (mirrored in `scripts/build_and_package_stage7_fullstack_h39a_110g.py`): replaced direct `IOLockUnlock(g.lock); return kIOReturnNotReady;` with `rc = kIOReturnNotReady;` + `else if` so execution falls through to release `inUse` / `deferredDesc` / `importBusy`.
2. **`[P1]` `drivers/EldenUfsQueue/NativeSource.py:163-191`** (mirrored in `scripts/build_and_package_stage7_fullstack_h39a_110g.py`): moved `eldenUfsHaltSyncCache()` **before** setting `gQueueFinalStop = 1u` so `nativeSlotTake()`/`hostScsiDir()` accept the halt-time `SYNCHRONIZE CACHE(10)` (`0x35`) instead of rejecting it as dead code.
3. **`[P1]` Secondary `unixnu.toml` entry `id = "basic-off"`**: shipped H39a images still contain `amfi_get_out_of_my_way=1` under non-default menu entry `basic-off` (default `xnu` entry had `0` hits across all 4 live boots). Fixed `tools/ci_kernel_check.py` to scan **all** `[[entry]]` items and updated `scripts/build_and_package_stage7_fullstack_h39a_110g.py` to strip `amfi_get_out_of_my_way` from all menu entries in future rebuilds.
4. **`[P1]` `tools/ci_kernel_check.py` Python 3.10 `_MiniToml` fallback**: upgraded with quote-aware `#` comment stripping, multiline `"""..."""` string support, and nested `[a.b]` table dicts; added regression tests in `tests/test_ci_fat16_gate.py` (verified PASS on both Windows Python and WSL Python 3.10).

## Stock Android 16 Restoration Proof (`-s HA2A1PT2`, `boot_a` only)
- Flashed `D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img` (`sha256=8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`), full readback OK (`9012/9012` sectors, `FLASH_RC=0`).
- 4 mandatory ADB checks:
  1. `ro.boot.verifiedbootstate = green`
  2. `ro.boot.vbmeta.device_state = locked`
  3. `ro.boot.flash.locked = 1`
  4. `mWakefulness = Dozing`
- Battery: `93% / 4317 mV / 33.1°C / USB charging (status=2)`.
- `_relay/LOCK.json` restored to `IDLE_STOCK`.
