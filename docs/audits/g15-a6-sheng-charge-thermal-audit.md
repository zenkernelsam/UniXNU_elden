# G15-A6 Audit — `ShengChargeThermal` Mis-Feed & Mesa `ir3` `!ctx->last_dst`

- **Date**: 2026-12-31
- **Scope**: Read-only offline audit for Goal 15 Sprint 15A (`G15-A6`)
- **Targets**:
  1. `UniXNU-sheng` `ShengChargeThermal.h` / `ThermalLevel.cpp:162-164` vs `UniXNU_elden` `EldenTsensLevel.cpp` & `[H37d]-110g` linked symbols.
  2. Chrome/ANGLE `NativeAdrenoMetal +0x3867bc` → Mesa 26.2 `ir3` `compile_assert(ctx, !ctx->last_dst)`.

---

## 1. `ShengChargeThermal` → `OSThermalPressureLevel` Mis-Feed Audit

### 1.1 Upstream `UniXNU-sheng` Behavior (Verified)
- `research/UniXNU-sheng/package/ShengChargeThermal.h`:
  - Implements `[MONITOR-BAT]` 12-step hysteresis table (`0..15`) targeting ADSP `BATT_CHG_CTRL_LIM` (prop 10).
- `research/UniXNU-sheng/package/ThermalLevel.cpp:162-164`:
  ```cpp
  if (&native_charger_stats[0]) {
      extIn.charger_level = thermal_level_charger_from_stats(native_charger_stats[10]);
  }
  ```
  `native_charger_stats[10]` carries the charging current-limit throttle level (`BATT_CHG_CTRL_LIM`, 0..15), NOT a SoC die thermal trip. Feeding it directly into `thermal_level_step_multi()` allows charging-thermal skin limits to escalate macOS/iPadOS `OSThermalPressureLevel` prematurely.

### 1.2 `Y700-Elden` Behavior (Verified by Source + Linked Binary Symbol Proof)
- `drivers/EldenThermal/EldenTsensLevel.cpp:26,84-90`:
  ```cpp
  extern volatile int32_t elden_charger_thermal_level __attribute__((weak_import));
  ...
  /* R8-PWR-05: Fuse charger thermal level when exported by charger/thermal runtime. */
  if (&elden_charger_thermal_level) {
      const int32_t chgLvl = __atomic_load_n(&elden_charger_thermal_level, __ATOMIC_ACQUIRE);
      if (chgLvl >= 0 && chgLvl <= 10) {
          extIn.chg_valid = 1;
          extIn.chg_thermal_level = chgLvl;
      }
  }
  ```
- **WSL `llvm-nm` symbol verification** on `[H37d]-110g` (`/root/elden-r86-work/stage7-fullstack-h37d-110g/`):
  - `native.macho`:
    ```
    fffffff008942abc S _elden_thermal_now
    fffffff008942af4 S _elden_thermal_seq
    ```
    **`_elden_charger_thermal_level` is NOT present.**
  - `kernel.macho`:
    ```
    fffffff008942abc S _elden_thermal_now
    fffffff008942af4 S _elden_thermal_seq
    ```
    **`_elden_charger_thermal_level` is NOT present.**
  - `libEldenPmicClient.a`:
    Contains `_elden_thermal_control_step`, `_elden_usb_thermal_decision`, `_elden_thermal_level_stats`, `_elden_thermal_now`, `_elden_thermal_seq`, etc., **and ZERO definition of `_elden_charger_thermal_level`.**

### 1.3 Verdict & Permanent Guardrail
- **PASS (No active mis-feed in `[H37d]-110g`)**: Because `_elden_charger_thermal_level` is undefined in all linked archives and images, the weak import in `EldenTsensLevel.cpp:84` evaluates to `nullptr`, so `extIn.chg_valid` stays `0` at runtime.
- **No change to real thermal protection walls**: CPU passive `85.0°C`, clamp `102.0°C`, battery `45.0°C`, TSENS stall fail-closed (`R8-PWR-01`), and monotonic `105°C TRAPPING < 108°C SLEEPING` (`R8-PWR-04`) remain untouched and verified in `drivers/EldenThermal/TestThermalLevel.c`.
- **Mandatory guardrail for future charger thermal publishers**: If any future sprint exports `_elden_charger_thermal_level`, it MUST be derived strictly from verified board/charger die temperature thresholds — NEVER from ADSP `BATT_CHG_CTRL_LIM` (prop 10) charging-limit tiers — and `TestThermalLevel.c` must include a negative unit test asserting that `BATT_CHG_CTRL_LIM`-only throttling does not raise `OSThermalPressureLevel` to `TRAPPING`/`SLEEPING`.

---

## 2. Chrome/ANGLE `!ctx->last_dst` IR3 Assertion Audit

### 2.1 Verified Locations on CiscoMac (`mesa-26.2/src/freedreno/ir3/`)
No references to `last_dst` exist in `NativeMetal/{cpp,rust,objc}`. All occurrences reside inside Mesa 26.2 `src/freedreno/ir3/`:

| File:Line | Code | Role |
|---|---|---|
| `ir3_context.h:113-114` | `struct ir3_instruction **last_dst; unsigned last_dst_n;` | Tracks the pending instruction destination array awaiting `ir3_put_def()` |
| `ir3_context.c:247-249` | `compile_assert(ctx, !ctx->last_dst); ctx->last_dst = value; ctx->last_dst_n = n;` | `ir3_get_def()` asserts no prior `ir3_get_def()` is still open without a matching `ir3_put_def()` |
| `ir3_context.c:321-334` | `for (i = 0; i < ctx->last_dst_n; i++) ... ctx->last_dst = NULL; ctx->last_dst_n = 0;` | `ir3_put_def()` applies half-precision fixups and clears `last_dst` |
| `ir3_compiler_nir.c:5138` | `cp_instrs(ctx->last_dst, instr.rpts, ncomp);` | Consumes pending `last_dst` during NIR emission |
| `ir3_compiler_nir.c:5181` | `ctx->last_dst[i] = ctx->inputs[idx];` | Populates pending `last_dst` for input defs |

### 2.2 Root-Cause Hypothesis & Sprint 15A Follow-Up
- Hitting `compile_assert(ctx, !ctx->last_dst)` at `ir3_context.c:247` happens if any NIR→IR3 emitter path calls `ir3_get_def(ctx, def, n)` and returns/breaks early (or calls a second `ir3_get_def()`) before calling `ir3_put_def(ctx, def)`.
- Action for Sprint 15A when Chrome/ANGLE reproducer shader is captured: audit custom `air-to-nir` / Mesa 26.2 patches touching `ir3_get_def()` in `ir3_compiler_nir.c` and ensure every early exit pairs with `ir3_put_def()` (do NOT delete the `compile_assert` — that would hide silent half-precision corruption).

---

## 3. Protection Redlines Confirmed
- `elden-thermal-profile=0` default (`85.0°C / 102.0°C / 45.0°C`) untouched.
- `efcc=0`, `writes=0`, `elden-audio=0`, `max_gain=[0,0]`, `elden-dpu-panel-off=0u` untouched.
