# Goal 14.2 Unified Base Live Verification Evidence (`[H37d]-110g` + `[H35e]-110g`)

> **Date**: 2026-12-30 (18:01–19:11 HKT)  
> **Device**: `HA2A1PT2` (`TB322FC` / SM8750P / Adreno 830 / iPadOS `21H461`)  
> **Tag**: `v14.2-unified-base` (on `UniXNU_elden main`)  
> **Version Delta (Mandatory)**: Stock Android 16 baseline runs **Geekbench `6.7.1`** (`SC=3,105`, `MC=9,823`, Vulkan **`24,439`**); iPadOS `21H461` runs **Geekbench `6.7.2`**.  
> **Safety Walls**: `elden-thermal-profile=0` (**`85.0°C` passive / `102.0°C` clamp / `45.0°C` battery wall**), `efcc=0`, `elden-dpu-panel-off=0`, `elden-audio=0`, `max_gain=[0,0]`, no `elden-smmu-huge=1`, DarwinBoot `timeout = 8`. Protected files (`TouchSource.py`, `SharedBusSource.py`, `data-seed.json`, `NativeKeyStoreEvents.upstream.cpp`, `UEFI-mem16g-outside-earlywdt.fd`) and `drivers/SwitchFairPlay/`: **`0 diff`**.

---

## 1. Key Fixes & Unification Summary (`24beccb` → `[H37d]-110g`)

1. **Restored `85.0°C / 102.0°C / 45.0°C` default thermal wall**: Reverted `2314749` (`tprofArg = 1u` → `0u`) in `drivers/EldenCpuPower/RuntimeFull8Core.inc:691-693` (`elden-thermal-profile=1|2` remain explicit opt-in boot-args).
2. **Wave 14.2-Pre + HW-2 + Track C unified into one kernel**:
   - `CpuPerfSurvey.o`: `85/102/45°C` default, `MemlatPolicy.h` (`govMemlatMode=0`), DRV-2 DDR BCM, `dwellArg=60u`, `0` thermal-data branches, `0 FP/SIMD`.
   - `NativeLegacyDisplay.late.o`: `cleanPoC()`, `r49-r51`, Track C `G2-DPU-04` (`elden-dpu-flip-guard=0`), `0 FP/SIMD`.
   - `NativeAdrenoUserClient.o`: Track C `G2-DPU-01` (`params_flags bits 10..11`, `186344 -> 187400 B`, exact symbol parity, `0 FP/SIMD`).
   - `EldenNvtRuntime.o`: `elden-touch-latch`, `30 ms` screen-off backoff, `0 FP/SIMD`.
   - `libEldenWave142Hw2Guards.a`: 13 pure-scalar objs incl. `EldenBtR159Guard`, `EldenDpLinkPolicy`, `EldenNativeOnce`, `Wcd9395MicCapture` (GPIO 101), `EldenTouchLatch`, `EldenUfsAh8Screen`, `EldenWifiR159Keepalive`, `EldenAudioDevice` (locked `elden-audio=0`).
   - `libArmCpu.a`: `kModeCore` + `EldenDbgSyncGuard.h` (`PSCI_IDLE c4 fail=0 late=0`).
   - `metal_gb6w27`: read-only verified (`SHA256=16b228a9...`, `CDHash=2f88694e...`, `W51-S37c + W51S37C-ROT`).
3. **6 verified `pkg-gb6t1-1421` object overrides (all `0 FP/SIMD, 0 UBSan`)** resolving live-discovered `[H37b]`/`[H37c]` regressions:
   - `kern_trustcache_fix.o`, `mac_base.o`, `ubc_subr_appsync.o`: fixed `[H37b]` AMFI rejection (`unsuitable CT policy 0` on Geekbench 6 / `smoba`, 4,772 lines → **`AMFI: finished: 1 0`**).
   - `cpuid_p4.o` + `elden-cpufamily=1`: restored **`hw.cpufamily = 131287967` (`0x07d34b9f`)** (was `0` on `[H37b]`).
   - `iokit_rpc_w96.o`, `ipc_kobject_w96.o`: fixed `[H37c]` Safari `com.apple.WebKit.GPU` crash (`IoKitError { method: 13, status: 53 }` → **`SMOKE_SAFARI st=200`, `SMOKE_NEW_CRASHES []`, `0 status: 53`**).
   - Added `elden-ui-replay=1` to `165hz-full` boot-args so `gb6_ate_runner.py` virtual `tap`/`swipe` work unattended.

---

## 2. Offline Host Tests & Image Gates

- **Host ASan/UBSan**: `test_goal14_offline` **15/15 PASS**, `test_wave142_hw2` **9/9 PASS**, `test_wave141d_guards` **PASS**, `TestGoal13Sprint0` **5/5 PASS**.
- **Binary & AVB gates (`[H37d]-110g`)**: `native.macho 34,264,024 B`, `mod_init = 824 B`, `tools/ci_kernel_check.py PASS (imports_cnt==0)`, `Prelink 30/30 (67,108,864 B)`, `AVB 1738713600/0/3`, `READBACK=OK`.
- **Signed Images** (`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-h37d-110g\`):
  - `boot-signed-h37d-110g-120hz-pixreg-bench.img`: `session=d47098f7596818ba`, `sha256=2bcab9d05310e9430671344265b3bc3bfb64b30c22d88ca4cd5090763c9a91ae`, `args=898 B`, `fat_free=1.53 MiB`
  - `boot-signed-h37d-110g-165hz-full.img`: `session=ecc16ab83001c09e`, `sha256=8c136e60e9c431ebea1e6e45af5da6b3e197bb1da8fd9ebd5775db82a242fb8c`, `args=852 B`, `fat_free=1.56 MiB`

---

## 3. Live Silicon Verification Results (`HA2A1PT2`)

### 3.1 `[H37d]-110g` `120hz-pixreg-bench` (CI Gate)
- **`4/4 × PIXREG DONE pass=21 fail=0 total=21`** (`66.1s`, incl. `04_msaa4_resolve`).
- `gpu_fault=0`, `smmu_fault=0`, `status_53=0`, `watchdog=0`, `0 panic`.
- `cpu_samples=6`, `cpu_avg_max_tc=60.8°C`, `cpu_prime_pm_avg_mhz=2265`, `ts2=2, ts3=0, ts4=0, tc_ge_105=0`.
- Clean return to fastboot (`36s`, `4068 mV`, `battery-soc-ok: yes`).

### 3.2 `[H37d]-110g` `165hz-full` (Daily + GB6 + Safari Smoke + Diagnostics)
- **Boot & Health**: Booted in `51s` (`IP=192.168.68.55`), `AMFI: finished: 1 0`, `ELDEN_CPU_GOV mode=4 phase3 sc_gate_c=85 ... release clean=1 held=0 transfers=61`.
- **Safari Smoke (`w96 kobj-grant` verified)**: `SMOKE_SAFARI st=200`, `SMOKE_NEW_CRASHES []`, `WebKit.GP` logged 110 clean probe lines, **`0 status: 53`**, `0 GPU_FAULT`, `0 SMMU_FAULT`.
- **Geekbench 6 CPU Baseline (`DOC 156`, `6.7.2` vs Android `6.7.1`)**:
  - **Single-Core**: **`1,475`** (`valid=1`, `47.5%` of Android `3,105`)
  - **Multi-Core**: **`5,974`** (`valid=1`, `60.8%` of Android `9,823`)
  - *Context*: Daily `165hz-full` intentionally enforces safe `85.0°C` default without sprint boot-args (`elden-cpu-perf=1`, `elden-sc-turbo=1`, `elden-prime-first=2`, `elden-cpu-ddr=1`, `elden-asym-dvfs=1`, `elden-thermal-profile=2`), explaining the delta vs sprint warm `2,200 / 6,657`.
  - *Honest note*: Unattended GPU run timed out after CPU completed because GB6 resumed onto the finished CPU Results screen rather than the Home tab (not a crash). Reference sprint `gb6t2-trackc` `DOC 146` Metal remains **`27,152` Valid** (`111.1%` of Vulkan `24,439`).
- **Power / Idle / Rotation / UX Markers**:
  - `ELDEN_PSCI_IDLE`: `c4 63596x 207.46s ... fail 0 late 0` (`max 198 us`).
  - `ELDEN_CHARGER_EFCC_GATE efcc=0 stop=60 resume=55 writes=0 restores=0 refused=0; charger SET=0`.
  - `ELDEN_BYPASS_ARB active=2 reason=2 efcc_req=0 ctrl_req=1 efcc_on=0 ctrl_on=1 conflict=0` (note: default `elden-charge-control` sets `ctrl_req=1` while `efcc_req=0`, `conflict=0`).
  - `ELDEN_BATTERY_DIAG` live (`fg1_mv=4033`, `fg2_mv=4031`, `delta=2 mV`, `wls_mv=30`, `wls_ua=503000`, `usb_mv=5471`, `usb_ua=503000`, `bp_mode=0`, `efcc_ua=13000000`).
  - `W51S37C-ROT cpu_flush_32w` fired live on **both** `1904×3040` and **`1668×2388`** (`WebKit.GP RP#0 2388x1402`, proving iPad 11" compat layers letterbox inside `3040×1904`!).
  - `ELDEN_UX stage_manager=1 err=0 wm_err=0`, `ELDEN_SCREEN_CLASS patched=1 class=11`.
- **Stage Manager Root Cause Captured (`[H37b]` `/ux-diag` HTTP 200)**:
  - `ProductType="iPad13,4"`, `HWModelStr="J517AP"`, `ChipID=33027 (0x8103)`, `BoardId=8`, `t8103`, `soc-generation="H14G"`, `DeviceSupportsEnhancedMultitasking=true`, `ContinuousExposeModule.bundle` present and registered in `cc_modules`.
  - **Exact conflict**: `managed_sb={"SBChamoisWindowingEnabled":true}`, **but `user_sb={"SBChamoisWindowingEnabled":false}`** overrides the managed pref!

### 3.3 `[H35e]-110g` `165hz-bypass-trial` (Test B + Test C on Long-Edge 5V USB)
- Flashed `boot-signed-h35e-110g-165hz-bypass-trial.img` (`session=657dd47408f2cb02`, `efcc=1 efcc-stop=20 efcc-resume=15`), held booted `75s`, auto-returned cleanly to fastboot (`13s`).
- **Mutual-exclusion arbiter verified live**: `ELDEN_BYPASS_ARB active=1 reason=3 efcc_req=1 ctrl_req=1 efcc_on=1 ctrl_on=0 conflict=1` (prevented dual-write!).
- **`ELDEN_CHARGER_EFCC_GATE efcc=1 stop=20 resume=15 writes=0 restores=0 refused=0; charger SET=1`**.
- **Wiring note (honest)**: Only long-edge PC 5V USB was connected (`pd=0`, `ELDEN_PD_BOOT phase=7 error=1 high=0 single=0`), so `bp_mode` safely stayed `0` (`efcc_ua=13000000`, `writes=0`, `fg1_mv=4023`, `fg2_mv=4021`, `wls_ua=503000`). **Physical short-edge 9V PD plug-in (~15W `single_short_pd` & `wls_ua` true-bypass wattage)** remains pending human cable plug-in.

### 3.4 Mandatory Stock Android 16 Green-Lock Restore
- Flashed `signing\phase5_resign\boot_signed.img` (`SHA256=8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`, `9009` sectors readback verified in `0.985s`).
- 6 individual ADB checks passed: `sys.boot_completed=1`, `ro.boot.verifiedbootstate=green`, `ro.boot.vbmeta.device_state=locked`, `dumpsys battery` (`62% / 3976 mV / 31.1°C / status=2 USB charging`), `uptime` (`up 0 min`), screen turned off (`input keyevent 223`).
- `_relay/LOCK.json` reset to `IDLE_STOCK`.

---

## 4. Remaining Human / Follow-Up Items
1. **Short-edge 9V PD physical plug-in test** on `[H35e]` / `[H37d]` (`efcc=0` ~15W fast-charge & `efcc=1` true-bypass `fg1_ma/fg2_ma ≈ 0` vs `wls_ua`).
2. **Visual eye-checks in `165hz-full`**: Safari landscape cold-boot top edge, Control Center Stage Manager toggle (after clearing/updating `user_sb.SBChamoisWindowingEnabled=false`), Honor of Kings (`com.tencent.smoba`) & GB6 landscape fullscreen letterboxing (`1668×2388` compat surface clue).
3. **Optional clean follow-up**: Re-run standalone GB6 GPU on `[H37d]` (force-quit/reset GB6 to Home tab first) to log fresh `valid=1` Metal score on the unified base.
