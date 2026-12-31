# Goal 16 Sprint 16C (`[H39c]-110g`) Final Closure Report (`v16.0-goal16-closed`)

> [!IMPORTANT]
> **Mandatory Performance-Limiting Defaults Disclosure**
> - `elden-thermal-profile=1` (`90/95/100/105°C`, battery hard wall `45.0°C`; kill-switch `=0`).
> - `kDefaultFloor=C1` (Silver OPP 1 `556.8 MHz` / Prime OPP 0 `1017.6 MHz`).
> - `elden-prime-first=1` (promoted in Sprint 16B; kill-switch `=0`).
> - `elden-sc-turbo=0` (A/B rejected in Sprint 16B; kept off).
> - `efcc=0` (`PENDING_PHASE4A`), `elden-audio=0` (`max_gain=[0,0]`), `elden-dpu-panel-off=0`.
> - `elden-video=1` in daily (`=4` CI only); `elden-gpu-llcc=0`, `elden-dpu-ubwc=0`, `elden-dpu-multilayer=0`.
> - **Geekbench version delta**: Stock Android 16 baseline is **GB `6.7.1`** (`3,105 / 9,823` CPU, `24,439` Vulkan); iPadOS live runs are **GB `6.7.2`** (`n=1`).

## 1. Goal 16 Evolution Summary (16A → 16B → 16C)
| Milestone | Tag / Wave | PIXREG CI | GB6 CPU (`6.7.2` vs `6.7.1` `3,105/9,823`) | Key Wins |
| --- | --- | --- | --- | --- |
| Sprint 16A | `v16.0-sprint16a-closed` (`[H39a]-110g`, `5f7047f`) | `12/12 × 21/21 PASS` | `DOC 165`: `1,485 / 5,984` (`valid=1`) | `AegirPoster` XR10 fix, R3b `<85°C` soft-rearm, `BOOTSTRAP_TABLE_SIZE 36→48`, `dswb=1 FUA=0`, `boot_b` GPT guard |
| Sprint 16B | `v16.0-sprint16b-closed` (`[H39b]-110g`, `9d6efc0`) | `12/12 + 4/4 × 21/21 PASS` | `DOC 170` (`prof1+pf1`): `1,612 / 6,200` (`valid=1`) | Real OPPs + C1–C5 + `gpu/keys/LaunchInput`, touch-wake IRQ, `J317` Jetsam, `sched_clutch`, `rtclock`/fast-trap, `ELDEN_GPU_PROBE=40`, 0 `amfi` |
| **Sprint 16C** | **`v16.0-goal16-closed` (`[H39c]-110g`)** | **`12/12` pre-RT + `4/4` post-RT (`16/16 × 21/21 PASS`)** | **`DOC 171`: `1,616 / 6,265` (`valid=1`, `52.0% / 63.8%`)** | HW VSync IRQ PLL anchor + gate-serialized screen-off cancel + `5000µs`, `PersistOverlay` 32-block chunking, `PmicClient` screen-off `7500/6000ms`, `Net17 gRxBatch` lock/drain, `-v`-only removal w/ mandatory `elden-gop-console` guardrail, 58 scripts archived, `run_host_tests.py`, read-only `export_persist_overlay_110g.py` |

## 2. Final `[H39c]-110g` Artifacts (`hardware_qualified: true`, `AVB 1738713600/0/3`)
Output directory: `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-h39c-110g\`
- `native.macho`: `34,318,048 B`, `mod_init=824 B`, `Prelink 30/30` (`67,162,112 B`), `0 FP/SIMD`, zero `amfi_get_out_of_my_way`.
- `boot-signed-h39c-110g-120hz-pixreg-bench.img`: `session=dcfc4a5632f6ae09`, `sha256=908bbda54121d0486e7b4e1f560f092c57c2cc5fc990b4bf6ca4c497dc0a9974`, `args=753 B`, `fat_free=1.41 MiB`, `AVB=OK`, `CI_FAT16=PASS`.
- `boot-signed-h39c-110g-165hz-full.img`: `session=911b8e5c0f576a4b`, `sha256=34ada6a69e396627d806c4ae1fde06147f9da54ea71a5947590b958f416de155`, `args=770 B`, `fat_free=1.44 MiB`, `AVB=OK`, `CI_FAT16=PASS` (removes `-v` ONLY; retains mandatory `elden-gop-console` per `pe_init.c:533`).

## 3. Live Silicon Verification (`-s HA2A1PT2`)
- **Pre-RT CI (`ed5dcc0dade2fe61`)**: `ci1_r2` (`66.1s`), `ci2_r2` (`66.1s`), `ci3` (`84.1s`) — **`12/12 × 21/21 PIXREG PASS`**, `0` faults, `ELDEN_GPU_PROBE=40/40/40`, `0 amfi`, `0 AegirPoster`, `tc_ge_105=0`. *(Honest note: `ci1` hit transient Windows `CDC not detected`; `ci2` hit Windows `COM13` `ClearCommError` PermissionError 22 at `55.2s`; `ci3` burst `dropped=358`.)*
- **Post-RT Confirmation CI (`ci_post_rt`, `dcfc4a5632f6ae09`)**: **`4/4 × 21/21 PIXREG PASS`** (`66.1s`), `serial=425,027 B`, `gpu_fault=0`, `smmu_fault=0`, `status_53=0`, `watchdog=0`, `panic=0`, `amfi=0`, `ELDEN_GPU_PROBE=40`, `AegirPoster=0`, `gpu_dcvs_throttled=0`, `cpu_avg_max_tc=59.7°C`, `prime_pm=1,209 MHz`, `tc_ge_105=0`.
- **Post-RT `165hz-full` (`full165_post_rt`, `911b8e5c0f576a4b`)**:
  - Boot-to-LAN (`:17777` `ok:true`): **`52 s`** (`serial=1,783,290 B` full COM13 streaming without `-v`).
  - **GB6 CPU `DOC 171`**: **`1,616 / 6,265 (valid=1)`** (`+4 SC / +65 MC` vs H39b `1,612 / 6,200`; `avgTc=65.7°C`, `prime_pm=2,229 MHz`, `ts1={ts2:13, ts3:9, ts4:1, tc_ge_105:0}`).
  - `ELDEN_DATA_STORE open mode=2 ok=1 first=218624000 blocks=28836721 why=ok` (32-block chunked `PersistOverlay`).
  - `SMOKE_SAFARI st=200`, `SMOKE_NEW_CRASHES []`, `0` `AegirPoster`, `0` new `lsd` crashes (`4→4→4`).
  - `ux-diag.json`: `ok=true`, `main-screen-class=14`, `1904×3040`, `DeviceSupportsEnhancedMultitasking=true`, `model_state=ipad13,4-v6:sc14`.
  - `gpu-trace.json` & `net-diag.json` pulled valid; `gpu_fault=0`, `smmu_fault=0`, `status_53=0`, `watchdog=0`, `panic=0`, `gpu_dcvs_throttled=0`, `amfi=0`, `ELDEN_GPU_PROBE=40`.
  - *(Honest note: 2 harmless Siri background logs `ExcUserFault_siriactionsd` / `SiriSearchFeedback` appeared during the GB6 CPU run.)*

## 4. Dual Red-Team Audit Summary (`0 [P0] / 3 [P1] / 6 [P2]`) — All `[P1]` Fixed & Re-Verified
1. **`[P1]` `NativeLegacyDisplay.cpp` cross-thread VSync race**: wrapped `updateScreenPowerState()` VSync pause/cancel/re-arm in `getWorkLoop()->runAction(...)`, cancelled pending `200ms` backoff on wake, removed concurrent `200ms` re-arm in `vsyncTick()`.
2. **`[P1]` `PdHighIclSource.py` / `PmicClient.cpp` expiry margin**: moved `ucsiGapMs` inside `EldenUcsiCycle`; lowered screen-off charge poll backoff to `6000ms` when `ageMs < 1000u` (`>=3000ms` margin before `committedExpiry`).
3. **`[P1]` Docs & script comment contradictions**: updated `docs/CURRENT-STATUS.md`, `docs/PLAN.md`, `scripts/build_and_package_stage7_fullstack_h39c_110g.py` (mandatory `elden-gop-console`, PLL-anchor-only VSync, verified file SHAs `f178e8a0...`/`a15f26a7...`).
4. **`[P2]` Hardening**: `tools/ci_kernel_check.py` rejects `elden-gop-console=0`/`=false`; `tools/device/export_persist_overlay_110g.py` rejects `pages == 0`; `tests/test_ci_fat16_gate.py` updated + negative tests; `docs/INDEX.md` link/`36` count fixed.

## 5. Host Tests & Protected-File Gate
- `scripts/run_host_tests.py`: **ALL PASS** (`libEldenWave142Hw2Guards.a` `176` global symbols).
- `tests/test_ci_fat16_gate.py`: **ALL PASS** (including `missing_gop_console`, `gop_console_zero`, `boot_a`/`boot_b` GPT guard).
- Protected / SHA-locked files: **`0 diff`** (`TouchSource.py`, `EldenNvt36536/Runtime.cpp`, `SharedBusSource.py`, `BacklightRuntime.cpp`, `Platform.{c,h}`, `NativeKeyStoreEvents.upstream.cpp`, `data-seed.json`, `UEFI-mem16g-outside-earlywdt.fd`, `upstream/CpuFreqGovernor.h`, `drivers/SwitchFairPlay/`, `profiles/v91/sources/xnu/bindfs/bind_vnops.c`).

## 6. Source-Only / Frozen / DEFERRED / Human-Verified Items
- **Earlier `full165` root cause (`5875a8a9` / `4065501573892a20`)**: removed `elden-gop-console`, triggering `pe_init.c:533` `check_for_panic_log()` physical-VA dereference crash. Fixed, welded into `ci_kernel_check.py`, and replaced by `911b8e5c0f576a4b`.
- **Single-source HW-ISR-only 165Hz VSync**: `DEFERRED` (current H39c anchors soft `vsyncTimer` PLL to HW VSync IRQ timestamp).
- **Source-only / unlinked / frozen (NOT rebuilt into H39c)**: `EldenUfsAh8Screen.c`, `EldenWifiR159Keepalive.c`, `UmacRegisterAccess.inc` (fixed in `5f7047f`, unlinked), `EldenHaptics/Native.cpp`, `EldenAppleUsbXdci.cpp:368-375,426-432`, `PowerOwner.c:101-104`, `TouchCoordinator.inc`, `BridgeSource.py:249-256` (`PbIbsFailed` auto-fuse intentionally kept).
- **SHA-locked / human-supervised**: screen-off `30ms` touch polling (`TouchSource.py:7` lock), backlight gamma/ALS (`SharedBusSource.py` lock), `efcc=1` (`PENDING_PHASE4A`), audio/haptics (`0/0`), `quiet-therm` ADC sampling, RTC persistent NVMEM + alarm, `PianoVideo=6` & real-user 120Hz app/game feel, automated `:sc14` GB6 GPU tap (stopped per 2-failure stop-loss; Metal qualified via `16/16 × 21/21 PIXREG PASS`).

## 7. Mandatory Stock Android 16 Green-Lock Restore (`live_logs/restore_stock/adb_4checks.txt`)
- `boot_a` restored to `D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img` (`sha256=8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`, `9012` changed sectors readback-verified, `FLASH_RC=0`).
- Raw 4 ADB checks (`2026-12-31T21:47:45+08:00`):
  - `ro.boot.verifiedbootstate`: `green`
  - `ro.boot.vbmeta.device_state`: `locked`
  - `ro.boot.flash.locked`: `1`
  - `mWakefulness=Dozing`, `level: 57`, `voltage: 3966`, `temperature: 321` (`32.1°C`), `USB powered: true`
- `D:\Desktop\Git\Patch\Y700-Elden\_relay\LOCK.json`: `IDLE_STOCK`.
