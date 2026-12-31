# Goal 15 Phase-2 Closure Report — `[H38]-110g` (`v15.0-goal15-closed`)

- **Date**: 2026-12-31 HKT
- **Device**: Lenovo Legion Y700 Gen 4 (`TB322FC` / `HA2A1PT2` / `SM8750P` / Adreno 830 `0x44050001` / WCN7850 / iPadOS 17.7 `21H461` 4K)
- **Kernel Base**: `UniXNU_elden main @ ff62371` (atop `v14.2.5-unified-closed @ 780b5e1`) + `[H38]-110g` Phase-2 deltas
- **Metal Bundle**: CiscoMac `elden-g15-sccp @ b23dc6d` (atop frozen `v14.2.5-champion-c123 @ 6bb443d`, `NM_AIR_OPT_SCCP_FULL_V1_DEFAULT=1`, `cdhash=a0505c93aca6a3530670b26cbc726ee9ba6aae33`, `sha256=64a6fbdd58557fe424eeda164ec62da6bc6fefb9da45eecd4ed233afd175535d`)
- **Daemon**: `elden-laninstalld` (`G15-OBS-01`, `cdhash=122cbcaff68b2c1204824b946736de82fd50adda`, `sha256=f23921e9ab3415e5e909a084b3e68f387480a9fc585c730bf21af120c96c6f49`)
- **Stock Restore Verified**: `boot_signed.img` (`sha256=8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`, `restore_stock/stock-restore-log/result.json` `full_readback_sha256` match, `battery_mv=4200`), followed by live ADB check: `verifiedbootstate=green`, `vbmeta.device_state=locked`, `flash.locked=1`, `mWakefulness=Dozing`, USB charging (`status=2`, `79% / 4180 mV / 28.1°C` at `08:39:41` restore check → `79% / 4220 mV / 28.5°C` after `input keyevent 223` Dozing check).
- **Benchmark Version Delta (Mandatory)**: Android 16 baseline uses **Geekbench `6.7.1`**; iPadOS live runs use **Geekbench `6.7.2`**. Official Vulkan baseline = **`24,439`** (`2026-12-25` screenshot `03-gpu-vulkan-result.png`; `2026-12-26 history.db` recorded `24,443`). Daily thermal default = **`elden-thermal-profile=0` (`85.0°C` passive / `102.0°C` clamp / `45.0°C` battery)**; `c123` `DOC 162 = 27,752 Valid (113.6%)` was captured with `elden-thermal-profile=2`.

---

## 1. Build, Signing & Offline Verification

| Artifact / Check | Result |
| --- | --- |
| `kern_exec.o` (job `584`, `EldenWatchdogPolicy.inc`: `:sc%u` MG invalidation + `G15-B6` `ELDEN_CPU_MMFR0`) | PASS (`12,334,616 B`, exact sym parity, `0 FP/SIMD`, `mod_init=0`) |
| `vm_compressor.o` (job `189`, `G15-A3`: `native-apfs-root \|\| native-ufs-root` + `vm-swapin-io` + `SCALABLE_COUNTER_DEFINE`) | PASS (`332,424 B`, `0 FP/SIMD`, `mod_init=0`; 4 stripped UBSan undefs removed) |
| `vm_unix.o` (job `677`, dynamic `mov w8, #cls` + `vm.swapin_iotier_boost` / `vm.swapin_iotier_grants` sysctls) | PASS (`392,912 B`, `0 FP/SIMD`, `mod_init=0`) |
| `ArmDTPlatform.o` -> `libArmDTPlatform.a` (job `540`, `sc=14 -> subtype=2732`) | PASS (`219,264 B`, `0 FP/SIMD`, `mod_init=8 B`) |
| `native.macho` + `tools/ci_kernel_check.py` + `Prelink 30/30` | PASS (`34,265,760 B`, `mod_init=824 B`, `imports_cnt==0`, `Prelink 30/30` `67,108,864 B`) |
| WSL ASan/UBSan Host Tests | PASS: `test_wave142_hw2.c` (ALL PASS), `test_wave141d_guards.c` (PASS), `TestThermalLevel.c` (44 checks), `test_erhai_bootargs.c` (PASS), `test_h36b_launchd_policy.py` (PASS) |
| CiscoMac `elden-g15-sccp @ b23dc6d` | PASS: `NM_AIR_OPT_SCCP_FULL_V1_DEFAULT` tested `0` & `1` under ASan/UBSan; `test_air_sccp_full` Phase-1 5/5 PASS (`754→503` BBs, `1,768→513` insts, `2.41×`) |
| 5 Protected Files + `drivers/SwitchFairPlay/` | `0 diff` verified |
| AVB Images (`1738713600/0/3`, `boot-args <= 1023 B`) | 3/3 PASS (see below) |

| Image | Session | SHA-256 | `boot-args` |
| --- | --- | --- | --- |
| `boot-signed-h38-110g-120hz-pixreg-bench.img` | `01066e6e8c5ea0ac` | `c77cedd2ab2f033022388c9d322f803e0564487e01fc4500c1f6c3574c20a0c8` | `898 B` (`125 B` headroom) |
| `boot-signed-h38-110g-165hz-full.img` | `25fed702c7d834c5` | `28488b5189d62dcef39203e065e474623bdf525286e046bbf4d16567a255c493` | `874 B` (`149 B` headroom) |
| `boot-signed-h38-110g-165hz-ufs-ab.img` | `6f57021d74956011` | `7067c3c2eb2f3190f6f2e7e51adeb3fc928c578d58da1cdf34d93091e7ba1e7e` | `897 B` (`126 B` headroom) |

---

## 2. Live Silicon Verification (`-s HA2A1PT2`)

### 2.1 `12/12 × 21/21 PIXREG` Gate (`c123 + SCCP`, `b23dc6d`)
Three consecutive cold boots of `boot-signed-h38-110g-120hz-pixreg-bench.img` (`01066e6e8c5ea0ac`):

| Boot | Passes | `PIXREG_OK` Elapsed (`flash→ctrl` Wall) | CDC Drops | Faults (`GPU / SMMU / status:53 / WDT / panic`) | Avg Max `Tc` | Prime `pm_avg` |
| --- | :---: | :---: | :---: | :---: | :---: | :---: |
| `ci1` | `4/4 × 21/21 PASS` | `66.1 s` (`69.21 s`) | `116` | `0 / 0 / 0 / 0 / 0` | `61.5°C` | `1,113 MHz` |
| `ci2` | `4/4 × 21/21 PASS` | `69.1 s` (`73.92 s`) | `325` | `0 / 0 / 0 / 0 / 0` | `55.0°C` | `1,448 MHz` |
| `ci3` | `4/4 × 21/21 PASS` | `84.1 s` (`88.86 s`) | `101` | `0 / 0 / 0 / 0 / 0` | `57.2°C` | `3,073 MHz` |
| **Total** | **`12/12 × 21/21 (252/252)`** | — | — | **`0 / 0 / 0 / 0 / 0`** | — | — |

Key silicon markers verified in `ci1`:
- `vm: Demand swap-in transient I/O priority enabled` (`G15-A3` auto-enabled from `native-ufs-root` in `PE_builtin_boot_args`)
- `ELDEN_CPU_MMFR0 raw=0x2100122100001024 tgran16=0` (`G15-B6`: SM8750P Oryon confirms `TGran16=0` — 16K page size is architecturally unsupported on this SoC)
- `ELDEN_LANINSTALLD ready port=17777 mode=mainline-diag` (`G15-OBS-01` daemon CDHash accepted)
- `ELDEN_CHARGER_EFCC_GATE efcc=0 stop=60 resume=55 writes=0 restores=0 refused=0; charger SET=0`
- `ELDEN_CPU_GOV mode=4 ... sc_gate_c=85 ... cap1=4320000`
- `PianoVideo: V3 evidence complete: first-HFI PASS resumes 10/10 collapses 11 teardown 0 watchdog 0 fsr 00000000` (honest caveat: `vt attach: piano-video-vt=1 result=-1`)

### 2.2 Daily `165hz-full` (`25fed702c7d834c5`, `profile=0`, `elden-screen-class=14`)
- **Boot-to-LAN**: `52 s` (`full165`, `08:18:56 → 08:19:48`) / `51.33 s` (`ufs_base` controlled capture)
- **MobileGestalt Cache Invalidation FIXED (`:sc14`)**:
  - Serial: `ELDEN_BOOT mobilegestalt cache cleanup unlink=0 (removed) model=ipad13,4-v6:sc14 changed=1`
  - Serial: `ELDEN_SCREEN_CLASS patched=1 class=14`
  - `/ux-diag` (`full165/ux-diag.json`):
    - **`MGCopyAnswer["main-screen-class"] = 14`** (was `11` in `H37e`)
    - **`MGCopyAnswer["oPeik/9e8lQWMszEjbPzng"].ArtworkDeviceSubType = 2732`** (was `2388` in `H37e`)
    - `ProductType = "iPad13,4"`, `HWModelStr = "J517AP"`, `5pYKlGnYYBzGvAlIU8RjEQ = "t8103"`
    - `DeviceSupportsEnhancedMultitasking = true`, `qeaj75wk3HF4DwQ8qbIi7g = true`, `managed_sb.SBChamoisWindowingEnabled = true`, `user_sb = {}`, `ContinuousExposeModule` present.
- **`G15-OBS-01` Perfetto JSON (`/gpu-diag?format=perfetto`)**:
  - Strict valid JSON (`225 B`), emitting:
    - `{"name":"vm.swapin_iotier_boost","cat":"telemetry","ph":"C","ts":0,"pid":1,"tid":0,"args":{"value":1}}`
    - `{"name":"vm.swapin_iotier_grants","cat":"telemetry","ph":"C","ts":0,"pid":1,"tid":0,"args":{"value":0}}`
  - *Post-live source hardening (Sprint 15D Red-Team)*: `drivers/EldenLanDiag/elden_laninstalld.c` buffer guard raised `pos + 640 < cap` → `pos + 1024 < cap`, `last_ts` made monotonic with overflow clamp, and `sysctlbyname()` checks `blen == sizeof(boost)` / `glen == sizeof(grants)` (takes effect on next daemon rebuild; live `H38` binary ran `pos + 640 < cap` and returned valid `225 B` JSON).
- **GB6 CPU `DOC 164` (`profile=0` `85°C`, GB `6.7.2` vs Android `6.7.1`)**:
  - **Single-Core**: **`1,487`** (`valid=1`, `47.9%` of Android `3,105`)
  - **Multi-Core**: **`6,200`** (`valid=1`, `63.1%` of Android `9,823`, **`+79` vs `H37e` `6,121`**, **`+226` vs `H37d` `5,974`**)
  - Thermal/faults across `2.515 MiB` (`2,637,328 B` / `2.637 MB`) serial log: `gpu_fault=0`, `smmu_fault=0`, `status_53=0`, `watchdog=0`, `avg_max_tc=48.4°C`, `tc_ge_105=0`, `ts2=8 / ts3=4 / ts4=3`.
- **GB6 GPU live tap miss caveat**: After `:sc14` MG invalidation took effect (`main-screen-class=14`, `ArtworkDeviceSubType=2732`), `gb6_ate_runner.py` GPU tab taps missed in both `landscape` (`151s` unchanged) and `portrait` (`151s` unchanged) with `0` GPU crashes (`meta_after_gpu_{landscape,portrait}.json`: `history.db` unchanged `[4063232, 1798676766]`, `cpu=56 gpu=108`). `c123 + SCCP` (`b23dc6d`) passed `12/12 × 21/21 PIXREG`, while live GB6 GPU score comparison vs `c123` `DOC 162 = 27,752` remains to be recalibrated in Goal 16.
- **Safari smoke**: Task log recorded `SMOKE_SAFARI st=200` (`crashes_post_safari.json` added only `SiriSearchFeedback-2026-12-31-083232.ips`, 344 B diagnostic note; `0` `WebKit.GPU` crash; total `pre_crashes=79` → `82` including earlier `ExcUserFault_siriactionsd-082015` and `Geekbench 6.cpu_resource-082305`).

### 2.3 2-Goal TTL Mandatory Live A/B — `elden-ufs-adapt-spin=1` (`G1-04b`)
Controlled shutdown captures on `HA2A1PT2` (same Safari smoke, identical `H38` kernel; note `ufs_ab` ran first at `08:34:46–08:36:16` after an initial CLI-flag retry on `console.err.log`, `gov_end t=112499 ms`; `ufs_base` ran second at `08:38:27–08:38:37`, `gov_end t=29203 ms`):

| Metric | `elden-ufs-adapt-spin=0` (`ufs_base`) | `elden-ufs-adapt-spin=1` (`ufs_ab`) | Delta |
| --- | ---: | ---: | ---: |
| `commands` | `399,970` | `425,007` | `+6.26%` |
| `wait-us` total | `27,365,781 µs` | `31,467,538 µs` | `+14.99%` |
| **`avg wait-us / cmd`** | **`68.42 µs`** | **`74.04 µs`** | **`+5.62 µs (+8.2% slower)`** |
| **`sleeps` (`%` of cmds)** | **`5,816` (`1.45%`)** | **`68,268` (`16.06%`)** | **`11.7×` more** |
| `wakes` | `5,813` | `68,266` | `11.7×` more |
| `timeouts` / `spurious` | `3 / 0` | `2 / 0` | `-1 / 0` |
| `SMOKE_SAFARI` / faults | `st=200` / `0` | `st=200` / `0` | — |

**TTL Verdict**: **DO NOT PROMOTE — `RETIRE / KEEP OFF`**. `elden-ufs-adapt-spin=1` incurs an **`+8.2%` per-command wait latency regression** and **`11.7×` more IRQ sleep/wake transitions** with zero boot/throughput win. Remove dead opt-in path during Goal 16 refinement.

---

## 3. Sprint 15C Housekeeping & Honest Open Boundaries

- **Archived** (moved, never deleted) from `Y700-Elden/antigravity_work/` to `archive/antigravity_work/`: `gpu-120hz-offline`, `wave38-patches`, `wave47-patches`. Retained: `flash-speedup-prep`, `wave52-s1-iris-vpu35-audit`.
- **Fixed** 3 broken archive links in `Y700-Elden/doc/PLAN.md` (`14` total markdown links: `12` local with `0` broken + `2` `https://`).
- **Honest Boundaries (Not Claimed Passed)**:
  1. **`G15-B1` (`GDSC_SLEEP_ENA_VOTE`)**: `[UNVERIFIED_ON_SM8750P — DO NOT GUESS]` — absent from all pinned local SM8750P sources.
  2. **`G15-B2` (Iris VPU 3.5 VT playback)**: `PianoVideo` HFI `10/10` resumes & `11` collapses PASS in `ci1`, but `vt attach: piano-video-vt=1 result=-1`; human video playback not yet tested.
  3. **`G15-B3` (PR #85 UBWC `0x1F` vs `0xFF`)**: Audited only; kept `0xFF` unchanged in `[H38]` to avoid mixing variables with `G15-SHADER-SCCP-01`.
  4. **Live GB6 GPU score under `c123 + SCCP`**: `12/12 × 21/21 PIXREG PASS` verified; live GB6 GPU run missed taps after `:sc14` MG resolution shift (needs `gb6_ate_runner.py` recalibration for `sc=14` / `2732`).
  5. **Duplicate `com.tencent.smoba` `12.1.10103`**: Intentionally **NOT deleted** per user instruction; `120Hz` launch test awaits user confirmation.
  6. **Phase 4A/4B (`efcc=1` short-edge 9V PD real bypass, hardware power meter)**: Kept `efcc=0 writes=0`; remains `PENDING_PHASE4A`.
  7. **PDCA Consolidation Counter**: **`3/3` reached** with Goal 15 closure → **triggers Goal 16 full-stack refinement**.
