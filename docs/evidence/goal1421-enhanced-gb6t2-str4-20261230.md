# Goal 14.2.1 Enhanced — Final Evidence Record (`gb6t2-str4`, 2026-12-30)

> **Version delta (mandatory)**: Stock Android 16 baseline is **Geekbench `6.7.1`** (`SC=3,105`, `MC=9,823`, Vulkan **`24,443`**). iPadOS `21H461` (`HA2A1PT2` / `TB322FC`) runs **Geekbench `6.7.2`**.

## 1. Winner Artifacts & Exact Source Commits

- **Windows worktree** `goal14.2.1-enhanced` (branch based on `main @ 4224939`, preserving all 5 `wave14.1d`/`wave14.2-hw` guards; `D:\Desktop\Git\UniXNU_elden` untouched):
  - Track 1 sealed at `a71f511` (`f34f5a6`, `b463066`, `a71f511`), all 4 P0 (`E1-P0-01..04`) and 6 P1 groups (`E1-P1-01..06`) closed.
  - Runner enhancements: `3afb957` (auto crash snapshot/pull on `MISS` and Safari smoke) + `watch_pixreg()` `--live-session` `console2.out.log` fix.
- **CiscoMac `NativeMetal`** (`~/w51-nmv2-build-gb6/NativeMetal`, branch `elden-gb6-1421 @ 1e6eef5`, `git_dirty: false`, `iokit_linked: false`, 4K `codesign --verify --strict`, zero `.bak` patches):
  - `db588c4`: `E2-IR3-01` (`PF_K=2`, `6/6` `particle` hit keeping `w32 g6`) + `E2-IR3-02` (`NM_AIR_RO_SSBO_ISAM_BAR_SHARED_U8_DEFAULT=1`, `cs_034` `w26 g7 -> w32 g6`).
  - `3ce3a90` / `ab1fe99` / `edb72d8`: adapted upstream `PR #146`, `PR #152` (all 4 §3.2 adaptations: 8 MiB cap, memory-pressure clear, `sAirCacheMemHits`, full `approxBytes`, `chip_id != 0`), `PR #139` (`WebKit.GPU`/`ANGLE` `Apple4..7` + `NMV2MslMemCache` 16 MiB + `-fmodules-cache-path` retry).
  - `1e6eef5`: gated temporary `fp` probe behind `NM_AIR_FPF_DIAG` (default OFF), added `NM_AIR_UNROLL4_ALLOW_STRIDED_DEFAULT` (0) and `NM_AIR_UNROLL_RO_WIDE_FACTOR_DEFAULT` (2).
- **Winner bundle**: `NativeAdrenoMetalV2_gb6t2str4.bundle` (`sha256=69360a7316dbd555ea7720932c9872c4fa5db8cbd1d5e1fcb417a0b240a8dc7e`, `cdhash=5a42d62d169ac7b80ff822cbeb0e751b5f40be15`, flags: `NOIF=1`, `FLATPF_K=2`, `BAR_SHARED_U8=1`, `ALLOW_STRIDED=1`, `WIDE_FACTOR=4`, strictly keeping `UNROLL4=0`, `UNROLL4_RO=0`, `max_inner_ifs=0`).
- **Signed boot images** (`AVB 1738713600/0/3`, `gb6t1-1421` kernel base, `ci_kernel_check.py --boot-img` PASS):
  - `boot-signed-gb6t2-str4-165hz-full.img`: `session=cc4e83814e0f2657`, `sha256=f067a672fd62c6f106d4fbf1599570c63f25ab728dc82408101de61f7452732f`, `args=848 B`
  - `boot-signed-gb6t2-str4-120hz-pixreg-bench.img`: `session=4b8a8e6799935df5`, `sha256=60a8b2acaaa2926e6266ffb16483942ee099bf7bb39b548c14430a333fabd73b`, `args=871 B`

## 2. Silicon Results (`HA2A1PT2` / `TB322FC`)

| Run | Doc | Temp | Score | Valid | 302 | 303 | 401 | 406 | 407 | 503 | 504 | 601 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stock Android 16 (GB `6.7.1` Vulkan) | — | — | `24,443` | 1 | `10,940` | `6,791` | `23,764` | `23,584` | `39,961` | `8,669` | `98,789` | `89,360` |
| `gb6w96-kobj-grant-m49` (prev cold record) | 99 | cold | `26,935` | 1 | `14,588` | `14,379` | `25,499` | `34,892` | `37,318` | `7,179` | `98,883` | `56,033` |
| `gb6t2-w2u8` (warm, `db588c4`) | 136 | `28.3°C` | `26,746` | 1 | `12,948` | `14,470` | `24,825` | `34,334` | `36,883` | `7,310` | `98,701` | `61,625` |
| `gb6t2-combo-r2` (cold, `edb72d8`) | 137 | `25.9°C` | `26,583` | 1 | `13,036` | `13,994` | `24,867` | `33,594` | `36,649` | **`7,311`** | `98,646` | **`61,906`** |
| **`gb6t2-str4` (cold, `1e6eef5`)** | **138** | **`24.7°C`** | **`27,230` (`111.4%`)** | **1** | **`14,570`** | `14,414` | **`25,784`** | `34,169` | `37,026` | `7,298` | `97,780` | `61,831` |

- **CPU (`gb6t1-1421`, identical kernel, `DOC 123`)**: `SC=2,247` (`72.4%` of `3,105`), `MC=6,865` (`69.9%` of `9,823`) — exceeds `>= 2,226 / 6,736` gate.
- **`gb6t2-combo` r1 note**: transient `newBufferNoCopy -> nil (root rc=-2 addr=0x146846a00 len=3840)` did not recur in `gb6t2-combo-r2` (`DOC 137`) or `gb6t2-str4` (`DOC 138`).
- **`gb6t2-str4` telemetry (`DOC 138`)**: `0 GPU_FAULT`, `0 SMMU_FAULT`, `0 status_53`, `0 WATCHDOG`, `0 ts3/ts4`, `0 tc_ge_105`, `0 fp` probe spam, `SMOKE_SAFARI st=200` (`0 WebKit.GPU` crash; pulled `ExcUserFault_siriactionsd` is routine `is_simulated=1` `LIBXPC` notice).

## 3. `2×4 = 8` Independent `PIXREG` Exit Gate (`gb6t2-str4-120hz-pixreg-bench`)

- **Boot 1** (`gb6t2-str4-pixreg-b1`, `30%`, `3,825 mV`, `23.9°C`): `4/4` `PIXREG DONE pass=21 fail=0 total=21` (`57.1s`), `0 GPU_FAULT / 0 SMMU_FAULT / 0 status_53 / 0 WATCHDOG / 0 gpu_dcvs_throttled`.
- **Boot 2** (`gb6t2-str4-pixreg-b2`, independent `fastboot reboot`, `console2.out.log` `960,929 B`): `4/4` `PIXREG DONE pass=21 fail=0 total=21`, `0 GPU_FAULT / 0 SMMU_FAULT / 0 status_53 / 0 WATCHDOG / 0 gpu_dcvs_throttled`.
- **Stock Android 16 green-lock restored & verified**: `boot_signed.img` SHA `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`, `ro.boot.verifiedbootstate=green`, `ro.boot.vbmeta.device_state=locked`.

## 4. Audits & Deferred Notes

- **`E2-IR3-04`**: `UCHE_CACHE_WAYS` (`DOC 129`), `TPL1_DBG_ECO_CNTL` (`DOC 130`), `SCID 11 HTW` (`DOC 118`) rejected. `GBIF_QSB_SIDE0..3` (`0x71e20`), `GBIF_CX_CONFIG` (`0x20023000`), `GMU_MRC_GBIF_QOS_CTRL` (`0x33`) already programmed in `Sm8750Gmu.c:163-165`. `cs_instrlen_wa` already gated `!writer.is_a830()` (`emitter.cpp:4670,4863`). `pvtmem` `6ULL` matches Mesa 26.2 A830 `num_ccu=6` + `QCTDD10982019`. Compute `fast_sync` barrier already single-WFI coalesced.
- **Rust / Host-Test Notes**: `rust/metal-plan/src/sync.rs:89-91` omits `ResourceKind::Texture` in the Dec-12 source (must fix before any future `libnative_metal_v2_ffi.a` rebuild, `#149`); `rust/native-metal-v2-ffi/src/lib.rs:8098` lacks `not(feature = "host-mock")` guard around `nm_pm4_a740_take_w51s14_stats` (only affects `tools/run_objc_tests.py`).
- **Daily `main` merge requirement**: set `elden-thermal-profile=1` (`90/105/45°C`, `GovernorControl.h:78-79`) instead of sprint `ThermalProfile 2` (`98/108/45°C`).
