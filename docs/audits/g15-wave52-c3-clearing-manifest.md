# G15 Clearing Manifest — `wave52-*`, `C3-12..C3-25`, `S25` & `antigravity_work/`

- **Date**: 2026-12-31
- **Mode**: **Read-only manifest** (NO directories deleted or moved in Phase-1)
- **Git Baseline**: `UniXNU_elden main @ 955ed92` (certified base tag `v14.2-unified-base @ dcfac2e`)

---

## 1. Active `Y700-Elden/antigravity_work/` Directories (5 Total)

| Directory | Last Modified | Status | Evidence / Action for Sprint 15A |
|---|---|---|---|
| `flash-speedup-prep` | `2026-12-05` | `ACTIVE_PENDING_G15` | Review if superseded by `tools/device/flash_verified_boot.py`; archive to `archive/antigravity_work/` in Sprint 15A after sign-off |
| `gpu-120hz-offline` | `2026-12-03` | `MERGED_IN_MAIN` | Superseded by `H19`–`H37d` (`120hz`/`165hz` direct scanout & `metal_gb6w27`); safe candidate to archive |
| `wave38-patches` | `2026-12-07` | `MERGED_IN_MAIN` | Pre-`wave52` patches; superseded by `main @ 955ed92`; verify 0 unmerged diffs then archive |
| `wave47-patches` | `2026-12-09` | `MERGED_IN_MAIN` | Pre-`wave52` packs (`EldenWifiDeepPs.h` etc. already in `drivers/EldenWifi/portable/l45/`); safe candidate to archive |
| `wave52-s1-iris-vpu35-audit` | `2026-12-11` | `ACTIVE_PENDING_G15` | **KEEP** — feeds `G15-B2` (SM8750 Iris VPU 3.5 + `vpu35_4v.mbn` + `elden-video=4 + piano-video-vt=1` promotion) |

## 2. Historical `wave52-*` Archive Cross-Reference (`archive/antigravity_work/` vs `main`)

| Historical Item / Wave | Archive Status | `UniXNU_elden` Commit Proof | Classification |
|---|---|---|---|
| `wave52-s2` (Wi-Fi OFF→ON reconnect) | Already archived | `2322212` | `MERGED_IN_MAIN` |
| `wave52-s3` (Apple Pencil 80B + UFS WB `dswb=1` + 360Hz) | Already archived | `52751e7` | `MERGED_IN_MAIN` |
| `wave52-s5b+s7` (Safari `no-lc`, Wi-Fi rejoin/REO, BT, DT2W) | Already archived | `c18f416` | `MERGED_IN_MAIN` |
| `wave52-s9..s12` (H13+H14+H15, Wi-Fi 64M+ADDBA, Iris link, 165Hz gated) | Already archived | `1e56bdd` / `2ba2d4c` | `MERGED_IN_MAIN` |
| `wave52-s15` (`C3-05` LUN0 Data safety fix) | Already archived | `e0c953e` / `6086ed8` | `MERGED_IN_MAIN` |
| `wave52-s16` (`[H17-XMAS]` BT ACL/SCO, install-policy, T1-04 fence) | Already archived | `c292d89` / `599c63d` | `MERGED_IN_MAIN` |
| `wave52-s18` (`[H18-XMAS-FINAL]` work_interval, vmtc, SwitchAppCode, AES scrub) | Already archived | `9890144` / `52fa4bf` | `MERGED_IN_MAIN` |
| ~78 earlier `wave28*`–`wave51*` / topic dirs | Already in `archive/antigravity_work/` | — | `ARCHIVED_ALREADY` |

> Note: `archive/antigravity_work/` contains **no** remaining `wave52-*` directories (they were already integrated into `main` commits above).

## 3. Ledger Items (`C3-12..C3-25`, `S25`, `TTL`) Classification

| Ledger ID / Item | Classification | Disposition in Goal 15 |
|---|---|---|
| **`elden-ufs-adapt-spin=1` (`G1-04b`)** | `TTL_DECISION_REQUIRED` | **2-Goal TTL EXPIRED in Goal 15** — mandatory live A/B (cold-boot + `ELDEN_UFS_IRQ`) in Sprint 15B; promote `default=1` if positive or DELETE code |
| `elden-dpu-ubwc=1` / `elden-dpu-multilayer=1` | `ACTIVE_PENDING_G15` | Gated on `G15-B3` delta matrix (`0x1F` vs `0xFF`, `HBB=16`, `MDSS+0x150=4`) |
| `elden-video=4 + piano-video-vt=1` | `ACTIVE_PENDING_G15` | CI-ONLY → Sprint 15B `G15-B2` (paired with `wave52-s1-iris-vpu35-audit`) |
| `elden-gpu-llcc=1` | `ACTIVE_PENDING_G15` | Already in `main` (`355df28` SCID 9-only); pending final A/B graduation |
| `C3-12`, `C3-15`, `C3-18`, `S25`, `P1-APP` | `ACTIVE_PENDING_G15` | Re-audit remaining open items against `main @ 955ed92` during Sprint 15A–15C cleanup pass |
| `C3-02`, `C3-04`, `C3-06`, `C3-16`, `C3-17`, `C3-20..C3-25` | `ACTIVE_PENDING_G15` | Triage historical offline packs in Sprint 15A; move confirmed merged packs to archive, never permanently delete |
| `G15-A1` (`dropViews` PR #35) | `MERGED_IN_MAIN` | Confirmed in `drivers/EldenGpu/AbiParitySource.py:1602-1611` |
| `G14-A1` (Memory Freezer) | `MERGED_IN_MAIN` | Confirmed in `main` (`tools/kva_budget_audit.py:37`) |
| `G15-A8` (`supportedFrameInfo`) | `MERGED_IN_MAIN` (partial) | `supportedFrameInfo` present (`NativeLegacyDisplay.cpp:2157`); `finfoSupportIOSharedQueue` still missing |

## 4. Cleanup Safety Policy
- Zero files deleted in Phase-1.
- When Sprint 15A executes physical cleanup, move superseded dirs (`gpu-120hz-offline`, `wave38-patches`, `wave47-patches`) to `archive/antigravity_work/` (or Windows Recycle Bin for stale binary artifacts — **never** `rm -rf`).
