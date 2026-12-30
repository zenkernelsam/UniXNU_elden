# G15-B3 SM8750P Delta Matrix — DPU 12.0 & Adreno 830 UBWC 5.0 / HBB

- **Date**: 2026-12-31
- **Scope**: Source-verified UBWC / HBB / DPU Delta Matrix before promoting `elden-dpu-ubwc=1` or `elden-dpu-multilayer=1`
- **Primary Sources Audited**:
  - `worktrees/elden-g15-prep/profiles/v104-display-cache/sources/EldenDpuDirectScanout.h`
  - `worktrees/elden-g15-prep/profiles/v104-display-cache/sources/EldenDpuUbwcRegistry.h`
  - `research/UniXNU-caihong/docs/caihong-dpu.md` (lines 1–165)
  - CiscoMac `elden-g15-sccp`: `cpp/pm4-a740/src/ubwc_a740.cpp`, `rust/metal-plan/src/layout.rs`
  - `doc/UPSTREAM-WATCHLIST.md` (`UniXNU/NativeMetal` PR #85 `9086d24` discovered in offline delta scan)

---

## 1. Cross-Generation DPU & UBWC Delta Matrix

| Parameter / Register | SM8550 (DPU 9.0 / A740) | SM8650 (`UniXNU-caihong` / A750) | SM8750P (`TB322FC` DPU 12.0 / A830) | Status / Source |
|---|---|---|---|---|
| **UBWC Generation** | UBWC 4.0 | UBWC 4.0 (`0x102e/3/1`) | **UBWC 5.0** | VERIFIED (`EldenDpuDirectScanout.h:68-73`) |
| **`MDSS` Base** | SM8550 MDSS | SM8650 MDSS | **`0x0AE00000`** (`+0x1000`); `MDP=0x0AE01000` (`+0x93000`) | VERIFIED (`EldenDpuDirectScanout.h:62,75`) |
| **`MDSS + 0x144` (`UBWC_STATIC`)** | — | `0x102E` (HBB=15) | **`0x0000103E`** (L2/L3 swizzle + bank spread + **HBB=16** + macrotile) | VERIFIED (`EldenDpuDirectScanout.h:69,72`, `caihong-dpu.md:33`) |
| **`MDSS + 0x150` (`UBWC_CTRL_2`)** | **`2`** (FORBIDDEN on SM8750!) | `3` | **`4`** (UBWC 5.0 — **NEVER write `2`!**) | VERIFIED (`EldenDpuDirectScanout.h:70,73`, `EldenDpuUbwcRegistry.h:25`) |
| **`MDSS + 0x154` (`PRED_MODE`)** | — | `1` | **`1`** | VERIFIED (`EldenDpuDirectScanout.h:71,74`) |
| **`SSPP FETCH_CONFIG (+0x48)`** | — | — | **`0x000C0087`** (`HBB=16` = `3 << 18 | 0x87`) | VERIFIED (`EldenDpuDirectScanout.h:98,108`) |
| **`SSPP UBWC_STATIC (+0x44)`** | — | — | **`0xC0000000`** | VERIFIED (`EldenDpuDirectScanout.h:97,107`) |
| **`SSPP UNPACK (+0x34)`** | — | — | **`0x03010002`** (R,G,B,A required by UBWC decoder) | VERIFIED (`EldenDpuDirectScanout.h:95,106`) |
| **`SSPP CDP_CNTL (+0x134)`** | — | — | **`0x0000000F`** | VERIFIED (`EldenDpuDirectScanout.h:101,109`) |
| **`SSPP CREQ_LUT_0 / 1 (+0x74/+0x78)`** | — | — | **`0x44556677` / `0x00112233`** | VERIFIED (`EldenDpuDirectScanout.h:99-100,110-111`) |
| **`SSPP UBWC_ERROR (+0x138)`** | — | — | Clear with `0x80000000` | VERIFIED (`EldenDpuDirectScanout.h:102,112`) |
| **Layer Mixers & CTL0** | DPU 9.0 | DPU 10.x | `LM0=0x44000`, `LM1=0x45000`, `CTL0=0x15000`, `CTL0_FLUSH=0x15018`, `VIG0=0x4000`, `VIG1=0x6000` | VERIFIED (`EldenDpuDirectScanout.h:87-88,118-127`) |
| **VSync Line-Wait Guard** | — | — | `INTF1=0x35000`, `INTF2=0x36000`, `LINE_COUNT=+0xB0`, `vtotal=3120`, lead `24` / trail `8`, `6×15 us` settle | VERIFIED (`EldenDpuDirectScanout.h:136-144`) |
| **DPU SMMU Bank / SID** | — | 4K leaf pages | `APPS_SMMU=0x15000000`, SID `0x800`, `grp=2 → bank=2` (in-place LPAE; NEVER write SMR/S2CR) | VERIFIED (`EldenDpuDirectScanout.h:13-15`) |
| **NativeMetal `UNCOMPRESSED_BYTE`** | `0xFF` (legacy) | PR #85 synced **`0x1F`** (`9086d24`) | **MISMATCH**: `elden-g15-sccp` `layout.rs:42` still has **`0xFF`** | **AUDIT FINDING — reconcile before enabling `elden-dpu-ubwc=1`!** |
| **NativeMetal `ubwc_a740.cpp` Target** | UBWC 4.0 (`0x43050a01`) | UBWC 4.0 | Still implements **UBWC 4.0** (`flag_pitch` align `64`, `flag_height` align `16`, `base` align `4096`, `has_8bpp_ubwc=false`) | **AUDIT FINDING — verify A830 UBWC 5.0 HBB=16 metadata flags vs `ubwc_a740.cpp` before live UBWC scanout** |

---

## 2. Critical Findings Discovered During Offline Audit

1. **NativeMetal `layout.rs:42` vs `UniXNU/NativeMetal` PR #85 (`9086d24`)**:
   - Local `check_upstreams.py` flagged `UniXNU/NativeMetal` PR #85 (`9086d24 fix(ubwc): sync NM_A740_UBWC_UNCOMPRESSED_BYTE to 0x1F`).
   - Current CiscoMac `elden-g15-sccp` tree (`rust/metal-plan/src/layout.rs:42`) still defines `ADRENO740_UBWC_UNCOMPRESSED_BYTE: u8 = 0xFF`.
   - **Action (Sprint 15B)**: Audit `0x1F` vs `0xFF` against Adreno 830 (`0x44050001`) hardware decompression tests before flipping `elden-dpu-ubwc=1`.
2. **SM8750P `HBB=16` vs SM8650 `HBB=15` (`caihong-dpu.md:33`)**:
   - `caihong` proved HBB mismatch causes hardware UBWC decompression errors on every 12,288-byte tile group.
   - `TB322FC` hardware state uses `HBB=16` (`MDSS+0x144=0x103E`, `FETCH_CONFIG=0x000C0087`). Never copy `caihong`'s `0x102E`!
3. **Per-surface SMMU overlap protection (`caihong-dpu.md:15-56`)**:
   - Track `v374/v386` per-surface overlap checks (dropped fence fallbacks `1,371 → 0`) and `v382` reverse-write reservation (`padReserveScanout`) as architectural blueprints for `G2-DPU-01..03`.
4. **`EldenDpuUbwcRegistry.h`**:
   - Fixed 64-slot registry already enforces `kMdssUbwcCtrl2Dpu12 = 4u`, `flagPitch % 64 == 0`, `pixelPitch % 256 == 0`, `pixelOffset` 4K-aligned, and non-eviction refcounting.

---

## 3. Mandatory Redlines & Regression Guards
- **`MDSS+0x150 == 4u`** (UBWC 5.0) — strictly forbid `2u` (SM8550) or `3u` (SM8650).
- **`elden-dpu-panel-off=0u`**, preserve `mmcx.lvl`, keep `DDR/SVS` above floor during active scanout.
- **PERMANENT NO-GO**: `TU_MUTABLE_UBWC`, `NM_A830_MUTABLE_UBWC=1`, mixing `TurnipMetal` bundle binaries, `NativeMetal PR #95` (`f99ddcd` dynamic UBWC flicker).
- **Regression guard (`OCR-07`)**: `Horizon Detection` (`id=401`) is healthy at **`24,177`** on `c123` (`DOC 162 = 27,752 Valid`); any UBWC/DPU change MUST preserve `21/21 PIXREG` + `0` DPU underrun + `0` `UBWC_ERROR`.
