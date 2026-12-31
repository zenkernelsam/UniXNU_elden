# Goal 16 Sprint 16B (`[H39b]-110g`) Verification & Red-Team Report

- **Date**: 2026-12-31 (HKT)
- **Status**: `SPRINT 16B CLOSED (hardware_qualified: false; CI 12/12 + post-RT 4/4 x 21/21 PIXREG PASS)`
- **Kernel Base**: `v16.0-sprint16a-closed (5f7047f)` + Goal 16 Sprint 16B deltas
- **Metal Bundle (reused read-only)**: `elden-g16a-xr10 @ bce974f` (`cdhash=45cc2a56e1dffe692626a8583848211812289151`, `sha256=f178e8a0a6323f44a50d31c80c82880c34be48ab99238fa0573450c389bbc13c`)
- **Daemon (reused read-only)**: `elden-laninstalld` (`cdhash=4f72acdec9c9027281957fb54ee0a9d9b89bf980`, `sha256=a15f26a71129c48cf00c2a8458b86dab0974e3edb9061dc0c41c3923994c8864`)
- **Target Device**: Lenovo Legion Y700 Gen 4 (`HA2A1PT2` / `TB322FC`), `boot_a` only (`AVB 1738713600/0/3`)

---

## Mandatory Performance-Limiting Defaults Disclosure

The final `[H39b]-110g` `165hz-full` daily image (`boot-signed-h39b-110g-165hz-full.img`, `session=c819641a14e68380`, `args=773 B`) ships with the following active defaults and limits:

- **`elden-thermal-profile=1`** (promoted from `0` after live A/B): `90 / 95 / 100 / 105 °C` passive/clamp ladder (`sc_gate_c=90`, battery hard wall unchanged at `45.0 °C`; kill-switch `elden-thermal-profile=0`).
- **`kDefaultFloor=C1`**: Silver OPP 1 (`556.8 MHz`) / Prime OPP 0 (`1017.6 MHz`), lowered from Sprint 16A `kDefaultFloor=3` to cut idle heat/power.
- **`elden-prime-first=1`** (promoted from `0` after live A/B; kill-switch `elden-prime-first=0`).
- **`elden-sc-turbo=0`** (A/B rejected as default: `+12 SC / -53 MC` vs `p0`).
- **Safety locks unchanged**: `elden-audio=0`, `max_gain=[0,0]`, `efcc=0` (`PENDING_PHASE4A`), `elden-dpu-panel-off=0`, `4K` pages, `0 FP/SIMD`, `mod_init=824 B`, `Prelink 30/30`, zero `amfi_get_out_of_my_way` across ALL `[[entry]]` menu items.
- **Pending opt-in gates NOT enabled in daily default**: `elden-gpu-llcc=1`, `elden-dpu-ubwc=1`, `elden-dpu-multilayer=1`, `elden-video=4` (CI only; daily=`1`), `elden-sc-turbo=1`, `efcc=1` (`PENDING_PHASE4A`).
- **Benchmark version delta (mandatory)**: Stock Android 16 baseline uses **Geekbench `6.7.1`** (`SC=3,105 / MC=9,823`, Vulkan `24,439` screenshot / `24,443` DB). iPadOS live runs use **Geekbench `6.7.2`** (verified in `ux-diag.json` and `gb6-history-final.db`).

---

## 1. Final `[H39b]-110g` Signed Images (Post Red-Team A P1 Fixes)

Built via `scripts/build_and_package_stage7_fullstack_h39b_110g.py --default-profile 1 --default-prime-first 1 --sign-ab-variants` (`54s`, `native.macho 34,317,808 B`, `mod_init=824 B`, `Prelink 30/30` `67,162,112 B`, `0 FP/SIMD`, real FAT16 `ci_kernel_check.py PASS` across ALL `[[entry]]`):

| File | Session | SHA-256 | `boot-args` | FAT Free |
|---|---|---|---|---|
| `boot-signed-h39b-110g-120hz-pixreg-bench.img` | `9f6a059dcab5b660` | `870b65a6f72bcf7bebe066fb17ef571bcd3d63572cb7e71419a66cfa8f4a6518` | `753 B` | `1.41 MiB` |
| `boot-signed-h39b-110g-165hz-full.img` | `c819641a14e68380` | `fa1ba1d58308c849bcea61f5702131b0c05f2ba53543d3aab5c8855df0cdeea4` | `773 B` | `1.44 MiB` |
| `boot-signed-h39b-110g-ab-prof1.img` | `522f1fdf0f75be29` | `af57e8707724165631636185b6de49cec9763d551ba6ada916c211a2105dddd9` | `753 B` | `1.44 MiB` |
| `boot-signed-h39b-110g-ab-pf1.img` | `0dd4fd1e497c8f29` | `3f6c07a2aa633d9dc80846a3f884989ea5848157b84ad2288b1fc19d481196dc` | `749 B` | `1.44 MiB` |
| `boot-signed-h39b-110g-ab-sct1.img` | `8394f208deb759ef` | `65b142a16de380bc63599b88343f6abe816010dd76fb4f7ffc5fc38f62b6d86c` | `746 B` | `1.44 MiB` |

*(Directory: `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-h39b-110g\`)*

---

## 2. Live Verification Results (`-s HA2A1PT2`)

### 2.1 CI PIXREG Gates
- **Pre-RT `[H39b]` (`7a34918ae2c8d777`, `ci1`/`ci2`/`ci3`)**: **`12/12 × 21/21 PIXREG PASS`** (`66.1 / 84.1 / 66.1 s`), `0` `GPU_FAULT`, `0` `SMMU_FAULT`, `0` `status_53`, `0` `WATCHDOG`, `0` `gpu_dcvs_throttled`, `ELDEN_GPU_PROBE` = `40 / 40 / 40`, `ELDEN_PREFS_POLICY unban=1 audiomxd=1 svcs=10`, `ELDEN_WIFI_MSI ring_program rc=0`, `ELDEN_LANINSTALLD ready port=17777`, `0` `amfi_get_out_of_my_way`.
- **Post-RT final binary (`9f6a059dcab5b660`, `ci_post_rt`)**: **`4/4 × 21/21 PIXREG PASS`** (`63.1 s`), `0` `GPU_FAULT`, `0` `SMMU_FAULT`, `0` `status_53`, `0` `WATCHDOG`, `0` `gpu_dcvs_throttled`, `ELDEN_GPU_PROBE = 40`, `ELDEN_CPU_GOV` clean runtime (`e=0`, final `m=4 end ... e=8` RPC stop with `r=2/2` restore), `0` `amfi_get_out_of_my_way`.

### 2.2 CPU A/B Matrix (Geekbench `6.7.2` vs Android 16 `6.7.1` Baseline `3,105 / 9,823`, `n=1` per variant)

| Run | Config | DOC | SC (% of 3105) | MC (% of 9823) | Raw `avgTc` | Apples-to-apples `t=195–355s avgTc` (n=32) | Max `tc` (`>=100` / `>=105`) | `ts1` Distribution | Battery C (start→max/end) | Faults | `AegirPoster` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `full165_p0_boot2` | `prof=0, pf=0, sct=0` | 166 | `1,469` (47.3%) | `6,028` (61.4%) | `50.7 °C`* | **`62.2 °C`** | `95 °C` (0 / 0) | `{0:156,1:1,2:5,3:2,4:1}` | `28.7→32.1/31.9` | `0/0/0/0` | `0` |
| `ab_prof1_cpu` | `prof=1, pf=0, sct=0` | 167 | `1,470` (+1) | `6,169` (+141) | `64.2 °C` | **`67.5 °C`** | **`104 °C`** (3 / 0) | `{0:70,1:3,2:1,3:6}` | `31.7→33.9/33.9` | `0/0/0/0` | `0` |
| `ab_pf1` | `prof=0, pf=1, sct=0` | 168 | `1,574` (+105) | `5,992` (-36) | `65.1 °C` | **`66.1 °C`** | `102 °C` (1 / 0) | `{0:59,1:4,2:5,3:3,4:4,5:3,6:1}` | `33.1→35.1/34.9` | `0/0/0/0` | `0` |
| `ab_sct1` | `prof=0, pf=0, sct=1` | 169 | `1,481` (+12) | `5,975` (-53) | `64.4 °C` | **`65.4 °C`** | `102 °C` (1 / 0) | `{0:72,1:1,2:1,3:2,4:3,5:1,6:1}` | `33.9→35.1/34.9` | `0/0/0/0` | `0` |
| **`full165_prof1_pf1`** | **`prof=1, pf=1, sct=0`** | **170** | **`1,612` (+143, +9.7%)** | **`6,200` (+172, +2.9%)** | `69.7 °C` | **`69.6 °C`** | **`104 °C`** (10 / 0) | `{0:60,1:6,2:2,3:8,4:1}` | `33.3→35.1/35.1` | `0/0/0/0` | `0` |

*(\*`full165_p0_boot2` raw `avgTc=50.7 °C` is diluted by ~85 idle/GPU-miss samples; use the `t=195–355s` column for apples-to-apples thermal comparison. All A/B runs achieved `SMOKE_SAFARI st=200` and `tc_ge_105=0`.)*

---

## 3. Host ASan/UBSan Regression Suites (WSL, post Red-Team A fixes)

- `tools/test_cpu_governor.py`: **`PASS 163 scenarios / 275842 checks`** (restored `what < 7` checking lower bound `capKhz[1]=1017599`).
- `tests/test_goal16b_regressions.cpp`: **`PASS (4/4)`**.
- `patches/xnu/TestSchedClutchPolicy.c`: **`ALL WAVE 30B SCHED_CLUTCH POLICY HOST UNIT TESTS PASSED`**.
- `tests/test_goal14_offline.cpp`: **`ALL GOAL 14 OFFLINE HOST UNIT TESTS PASSED`**.
- `tools/guardrails/jetsam_overlay.py` & `jetsam_16g_scale.py`: `py_compile` & packaging check PASS (`J317.plist` `45,059 → 45,077 B`, `<= 8192 MB`).

---

## 4. Red-Team Audit Summary & Fixes Applied

- **Red-Team A (Kernel/Drivers/Redlines)**: `0 P0 / 5 P1 / 6 P2`; all protected & SHA-locked files `0 diff`.
  - **Fixed in final `[H39b]-110g` binary**:
    1. `drivers/EldenCpuPower/RuntimeFull8Core.inc`: eliminated touch-wake busy-spin when `!canTouchWake` (falls back to `IOSleep`); preserved `govLastThermalCapKhz` when `elden_tsens_read_groups_seqlock()` returns `false`; gated early-wake `fcSet()` on `nextSet[d]` and updated `level`/`nextSet[d]` using `rateLimitUs`; added stop-path `minTicks` guard.
    2. `drivers/EldenGpu/AbiParitySource.py` + `build_and_package_stage7_fullstack_h39b_110g.py`: added `swapLock` CAS serialization (`bool locked = false`) to `native_adreno_register_display_wake()`, moved `inFlight++` ahead of `CAS(armed)` in `fireDisplayWatchIfClaimed()`, and used `IOSleep(1)` outside interrupt context.
    3. `patches/xnu/EldenBootDiagExport.c`: atomic CAS init guard (`-1 -> -2`) in `elden_lat1_start()`, atomic CAS even-claim in `elden_lat1_record()` (drops on contention instead of wedging odd), skip torn/zero rows in `elden_lat1_snapshot()` and rewrite `hdr.count`/`hdr.dropped`.
    4. `drivers/EldenCpuPower/TestGovernor.cpp`: restored `what < 7` (`capKhz[1]=1017599`).
    5. `scripts/build_and_package_stage7_fullstack_h39b_110g.py`: corrected docstring on frozen `libEldenHaptics.a` and added `elden-sc-turbo=1` to `PENDING_OPT_IN_GATES`.
    6. `scripts/gb6_ate_runner.py`: fixed `cur_m.get("gpu_rows", ...)` bug (`cur_m == pre_meta`), added `ux-diag.json`, added `--gpu-first`.
- **Red-Team B (Evidence/Honesty)**: `0` hardware faults; all caveats integrated into Section 5 below.

---

## 5. Honest Caveats & Known Boundaries

1. **`hardware_qualified: false`**; `n=1` per CPU A/B variant (no variance bars).
2. **Monotonic battery temp drift**: back-to-back runs (~2 min cooldown) started at `28.7 → 31.7 → 33.1 → 33.9 → 33.3 °C`. `ELDEN_THERMAL_LEVEL batt=-2147483648` is unpopulated; true battery temps come from `ELDEN_BATTERY published ... temp-centi-C=`.
3. **Thermal peaks & step escalation**: `tc_ge_105=0` in all runs, **but** `ab_prof1_cpu` and `full165_prof1_pf1` reached **`104 °C`** (`>=100 °C`: 3 and 10 samples respectively); `ab_pf1` / `ab_sct1` reached `102 °C` and **`ts1=5/6`**.
4. **No Sprint 16B GB6 GPU Metal score captured**: 3/3 `:sc14` automated GPU tap misses (`full165_p0_boot2`, `ab_prof1`, `ab_prof1_r2`; `/screen` returns `iosurface_create errno=2` on `1904×3040`, preventing unattended visual recalibration). Metal bundle `elden-g16a-xr10 @ bce974f` is byte-identical to `[H39a]` and qualified by **`12/12 × 21/21` + `4/4 × 21/21 PIXREG PASS`**.
5. **`gpu-trace.json` is 225 B non-GPU**: contains only `vm.swapin_iotier_boost=1` and `vm.swapin_iotier_grants=0` (zero GPU frame/timing events).
6. **Crash disclosure**: **`0` `AegirPoster` crashes** across all Sprint 16B runs (all 54+ crash entries inspected). However, **`root/lsd-2026-12-31-182530.ips` (118,328 B)** fired during `ci2`, **`ExcUserFault_apsd`** fires on every boot (10 new files hidden before `pre_crashes.json`), plus `SiriSearchFeedback`, `ExcUserFault_siriactionsd`, and `Geekbench 6.cpu_resource`.
7. **First-boot CDC miss**: `full165_p0` failed with `CDC not detected` (`serial_bytes=0`); recovered immediately on `full165_p0_boot2` (no `flash-log-1` / `ux-diag.json` in boot2).
8. **Missing per-run preflight/restore fields**: `summary.json` files from `--allow-from-fastboot --no-restore` runs show `preflight: {}` and omit `fastboot_return`/`stock_restore_rc` (final Stock green-lock restore is executed at the end of Sprint 16C).
9. **Source-fixed-but-NOT-linked & deferred items**:
   - `drivers/EldenHaptics/Native.cpp`: screen-off `250 ms` backoff is NOT rebuilt into frozen `stage6-r2/kernel/libEldenHaptics.a` (default OFF `elden-haptics=0`, `max_gain=[0,0]`).
   - `drivers/EldenWifi/UmacRegisterAccess.inc`: NOT linked into active `libEldenPcie.a`.
   - `elden_key_event_seq` / `elden_exec_launch_seq` (`RuntimeFull8Core.inc`): initialized to `0u` and not yet written (deferred hooks).
   - `elden-prime-first=1` lacks a dedicated kernel init log line; `ux-diag.json` reports `DeviceSupportsEnhancedMultitasking=true`, `bool:DeviceSupportsChamois=false`, `DeviceSupportsChamois=null`.
   - `elden-prime-first=2` is unimplemented (`== mode 1`); `df_ttl_live=true` is hardcoded in `elden_baldur_edge_want_prime()`.
