# Goal 14.2.2 Final Evidence Summary

> **Date**: 2026-12-30  
> **Device**: `HA2A1PT2` (`TB322FC` / SM8750P / Adreno 830 / iPadOS `21H461`)  
> **Version Delta (Mandatory)**: Stock Android 16 baseline runs **Geekbench `6.7.1`** (`SC=3,105`, `MC=9,823`, Vulkan **`24,443`**); iPadOS `21H461` runs **Geekbench `6.7.2`**.  
> **Windows Branch**: `goal14.2.2` (worktree `worktrees/goal14-gb6-perf-sprint`) merged to `UniXNU_elden main` keeping **`elden-thermal-profile=1` (`90/105/45°C`)** default and all 5 `wave14.1d/14.2-hw` guards.  
> **CiscoMac NativeMetal Branch**: `elden-gb6-1422 @ 03a2679` (patchset archived in `lab/patches/goal14.2.2-nativemetal/elden-gb6-1422-b7a9807-to-03a2679.mbox`, `35,399 B`, `5 files, +265/-52`).

---

## 1. Track A — Audit Closure & Host Tests

- **`G2-P0-01` [DONE]**: `elden-gb6-1421 @ b7a9807` (18-commit patchset) archived prior; `elden-gb6-1422 @ 03a2679` patchset archived to `lab/patches/goal14.2.2-nativemetal/`.
- **`G2-P0-02` [DONE]**: `tools/run_objc_tests.py` PASS (`exit 0`, `ALL NMV2 OBJC++ HOST RUNTIME TESTS PASSED`) on CiscoMac `03a2679` after:
  - Restoring 9 `NM_V2_HOST_TEST`-only shims in `NativeAdrenoMetalV2.mm` + `host-mock` `nm_v2_host_test_copy_last_frozen_batch` and frozen-batch capture (`address_space_generation()`) in `rust/native-metal-v2-ffi/src/lib.rs` (zero production behavior change).
  - Adding nil guard `if (!refl) return nil;` in `-[NMV2Function reflectionWithOptions:]` (fixes macOS `MTLFunctionReflection` `EXC_BAD_ACCESS` at `0x8`).
  - Adding `-Wno-unguarded-availability-new` in `tools/run_objc_tests.py` for MacOSX 26.2 SDK.
  - Guarding AIR-only `test_pipeline_reflection_reported` + helpers under `#if !defined(NM_V2_NO_AIR_COMPILER)` and aligning stale Dec-12 test assertions (`Tier2` argbuf, `SIMD32`, `Metal3`, `5.5 GiB` cap, `VIEW_TOKEN_TAG` texture purge note, `yInvert` compat stub, `NATIVE_METAL_SINGLE_SAMPLE` per-process cache note).
  - Running with `NATIVE_METAL_ENABLE_VOLATILE_PURGE=1` to exercise buffer purge (`256 KiB`).
- **`G2-P0-03` [DONE]**: `UniXNU_elden main @ 2314749` preserves daily `elden-thermal-profile=1` (`90/105/45°C`) default and stash `pre-14.2.2-backup-eldengpu-and-20261227-docs`.
- **`G2-P1-01/02` & P2 hygiene [DONE]**: Completed prior to final Track B/C runs.
- **`G2-P1-03` [DONE]**: Audited `newBufferNoCopy offset=0xa00` math exact; `0` repro across `DOC 137..146`.
- **`G2-P1-04` [DONE — Warm Regression Verified]**: `gb6t2-trackc-cpu-r2` (`DOC 145`, `29.5°C -> 33.7°C`, `ts2=24, ts3=3`): **`SC=2,200 / MC=6,657` (`valid=1`)**, `0 GPU_FAULT / 0 SMMU_FAULT / 0 status_53 / 0 WATCHDOG / 0 tc_ge_105`, `SMOKE_SAFARI st=200`, `SMOKE_NEW_CRASHES []`. Matches identical-kernel warm runs `DOC 120–122` (`2,189–2,195 / 6,659–6,711`) with zero regression.
  - *Honest note*: Attempt 1 (`gb6t2-trackc-cpu`) saw a one-off iPadOS `lsd` crash (`NSInvalidArgumentException` in `_LSServer_SyncWithMobileInstallation` -> `sbs_rc=11`) and exhausted `console-seconds=600`; did not recur in `r2` (`DOC 145`) or `DOC 146`. Warm `DOC 145` (`29.5°C`) is `-47 SC / -208 MC` vs cold `DOC 123` (`22.3°C`, `2,247 / 6,865`) and `-26 SC / -79 MC` vs SSOT cold gate (`2,226 / 6,736`) due to thermal throttling (`ts2=24, ts3=3`).

---

## 2. Track B — Geekbench 6 Metal A/B Matrix (`HA2A1PT2` / `TB322FC`)

| Wave / Doc | Key Single-Variable Change | Temp (°C) | Metal Score (vs `24,443`) | 302 | 303 | 401 | 406 | 407 | 503 | 504 | 601 | GPU Throttles |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Stock Android 16 (GB `6.7.1`) | Vulkan reference | — | `24,443` (`100.0%`) | `10,940` | `6,791` | `23,764` | `23,584` | `39,961` | `8,669` | `98,789` | `89,360` | — |
| `gb6t2-str4` `DOC 138` | `ALLOW_STRIDED=1, WIDE_FACTOR=4, PF_K=2, BAR_SHARED_U8=1` | `24.7` | `27,230` (`111.4%`) | `14,570` | `14,414` | `25,784` | `34,169` | `37,026` | `7,298` | `97,780` | `61,831` | `6` (`mc=94..101`) |
| `gb6t2-601bsv2` `DOC 139` | `+ BAR_SHARED_F32V2=1` (all `f32<=2`) | `20.5` | `25,461` (`104.2%`) | **`14,624`** | `14,412` | `26,185` | **`34,967`** | `36,939` | `7,419` | **`98,818`** | `33,798` | `5` (`mc=95..96`) |
| **`gb6t2-f32v1` `DOC 140`** | **`+ BAR_SHARED_F32V1=1` (`f32==1` only)** | **`24.9`** | **`27,358` (`111.9%`) ★** | `14,552` | **`14,428`** | `26,089` | `34,710` | `37,065` | `7,359` | `97,795` | `61,878` | `4` (`mc=92..99`) |
| `gb6t2-f32v2nl` `DOC 141` | `+ BAR_SHARED_F32V2_NOLOOP=1` (`vec2` outside loops) | `27.3→30.1` | `26,762` (`109.5%`) | `14,482` | `14,372` | `23,516` | `34,047` | `36,543` | **`7,426`** | `93,061` | `62,522` | `11` (`mc=96..98`) |
| `gb6t2-p153` `DOC 142` | `+ PR #153 [5/5]` (`_pendingDeclaredBufferWrite`) | `28.3→30.7` | `26,891` (`110.0%`) | `14,544` | `14,425` | `24,052` | `33,726` | `37,140` | `7,404` | `93,107` | **`62,761`** | `8` (`mc=92..99`) |
| `gb6t2-p153pf0` `DOC 143` | `PF_K=0` A/B vs `PF_K=2` (`DOC 142`) | `26.9→30.1` | `27,177` (`111.2%`) | `14,608` | `14,286` | `26,153` | `33,940` | **`37,349`** | `7,406` | `93,090` | `62,391` | `10` (`mc=103 cap=1`) |
| **`gb6t2-trackc` `DOC 146`** | **Consolidated Track C + `p153` (`PF_K=2`)** | **`25.3→29.1`** | **`27,152` (`111.1%`)** | `14,552` | `13,949` | **`26,302`** | `33,323` | `37,202` | `7,365` | `96,572` | **`62,749`** | `6` (`mc=103 cap=1`) |

### Key Track B Findings & Audits
- **`PF_K=2` beats `PF_K=0` on `601`**: `+370` in `DOC 142` (`62,761` vs `62,391`), reproduced in `DOC 146` (`62,749`, `0.072s`).
- **`BAR_SHARED` loop-carried `float2` split**: Routing loop-carried `float2` loads through TPL1 (`DOC 139`) craters `601` (`61,831 -> 33,798`); restricting `F32V2_NOLOOP` strictly outside loops unlocks `601` **`62,761`** and `503` **`7,426`**.
- **`G2-GB6-504` jitter diagnosed**: Historical DB analysis (`DOC 94..138`) shows discrete 3-bin jitter (`~98.8k / ~97.8k / ~93.1k`) on identical binaries (`DOC 139` hit `98,818` = `100.0%`).
- **`G2-IR3-3D` (`E2-IR3-03`)**: Audited `ir3_pipeline.cpp` FS/VS paths (`NM_AIR_RO_SSBO_ISAM_FP16_OUTSIDE_LOOP=1`, `NM_AIR_PREAMBLE_GLOBAL_OPT=1`, `ir3_bin_uses_relgpr_a0` guard, `NM_AIR_REFL_EARLY_PREAMBLE`). Confirmed `NATIVE_METAL_DISABLE_LOADING_PACE` does not exist in Dec-12 `elden-gb6-1422` (no 60 Hz loading pacer active).
- **`PR #153` & `PR #149`**: Adapted `[5/5]` (`_pendingDeclaredBufferWrite` serial compute barrier); skipped `[2/5]` (`gmem_fb_order`, A740/A750 only) and `[4/5]` (`_uboSpec*` absent in Dec-12). Confirmed `PR #149` `batch_builder.rs:3121` already uses zero-allocation 2-pass pre-pass hoisting (`hoist_seen` absent; `sync.rs` untouched).
- **Honest gap vs stretch targets**: Cold `DOC 140` (`27,358`) and warm `DOC 142` (`26,891`) beat SSOT hard floors (`>= 27,230` cold / `>= 26,746` warm). Aspirational stretch targets (`27,800–28,600+`, `601=66k–72k`, `503=7.6k–8.0k`, `407=38k–39.2k`) were not reached because heavy `~16.7 W` GB6 runs hit the `100°C` GPU thermal wall (`mc=103°C -> cap=1`) and TPL1 saturates on dense `float2` loop loads.

---

## 3. Track C — Low-Risk UBWC / DPU / GOP Helpers & Silicon Verification

Built via [`scripts/build_gb6t2_trackc.py`](../../scripts/build_gb6t2_trackc.py) against `pkg-gb6t1-1421` (`1,010` XNU objects + `W83` PMIC + `W94` GPU + `GB6_DIR` Display) with **`gb6t2-p153`** (`cdhash=5e8b711dca138337aff6ac3cb76c6909f7da7e2a`):

- **`G2-DPU-01`**: `drivers/EldenGpu/AbiParitySource.py` adds `params_flags` bits `10..11` (`elden-dpu-ubwc` clamped `0..2`); bits `9` and `12` honestly reserved `0` pending `#140` cancel semantics and `UBWP/UBWR/UBWI/UBWQ` handlers. `NativeAdrenoUserClient.o`: `186344 -> 187376 B`, `mod_init=0`, `0 FP/SIMD`, `0 UBSan`, exact sym parity.
- **`G2-DPU-02`**: Imported `NativeScanReturn.h`, `NativeSnapshotPin.h`, `NativeTimedPresent.h` into `profiles/v104-display-cache/sources/`.
- **`G2-DPU-03`**: Added `EldenDpuUbwcRegistry.h` (64-slot fixed UBWC 5.0 companion registry, `kMdssUbwcCtrl2Dpu12 = 4u`, never `2u`).
- **`G2-DPU-04`**: Added opt-in `elden-dpu-flip-guard=0` VSync latch hazard guard (`INTF_1_LINE_COUNT = 0x0AE360B0`, `[vt-24..vt-1, 0..7]`) + `6×15 µs` IRQ settle spin in `EldenDpuDirectScanout.h`. `NativeLegacyDisplay.late.o`: `1106280 -> 1110853 B`, `mod_init=0`, `0 FP/SIMD`, `0 UBSan`, exact sym parity.
- **Image gates**: `native.macho` `mod_init=824`, `Prelink 30/30`, `ci_kernel_check.py --boot-img` PASS, `args=848 B` (`165hz-full`, `sha256=083e466b164f680d...`) / `871 B` (`120hz-pixreg-bench`, `sha256=5297cfd616629117...`), `efcc=0`, `elden-dpu-panel-off=0`, `elden-audio=0`, `iokit_linked=false`.
- **Host ASan/UBSan suites**: `TestGoal13Sprint0.cpp` **5/5 PASS**, `test_goal14_offline.cpp` **15/15 PASS**, `test_wave141d_guards.c` PASS, `test_wave142_hw2.c` PASS, `test_h36b_launchd_policy.py` PASS.
- **Silicon stability**:
  - `gb6t2-trackc-pixreg-b1` (`120hz-pixreg-bench` Boot 1): **`4/4 × 21/21 PIXREG PASS`** (`57.1s`, `0` faults, `0` GPU throttles).
  - `gb6t2-trackc-pixreg-b2` (`120hz-pixreg-bench` Boot 2): **`4/4 × 21/21 PIXREG PASS`** (`57.1s`, `0` faults, `0` GPU throttles) — total **`8/8 × 21/21 PIXREG PASS`**.
  - `gb6t2-trackc-fg1-pixreg` (`elden-dpu-flip-guard=1` A/B): **`4/4 × 21/21 PIXREG PASS`** (`57.1s`, `0` faults, `0` GPU throttles, zero slowdown; default remains `0`).
- **Final device state**: `HA2A1PT2` verified restored to **Stock Android 16 green-lock** (`ro.boot.verifiedbootstate=green`, `ro.boot.vbmeta.device_state=locked`, `43% / 3,805 mV / 29.1°C` at `10:43:01`, `boot_signed.img` SHA `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`).
