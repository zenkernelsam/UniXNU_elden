# Y700 Elden (TB322FC / SM8750P / Adreno 830) — Geekbench 6 Android Baseline SSOT

> **Status**: AUTHORITATIVE SSOT (Locked `2026-12-25`)
> **Purpose**: Permanent hardware-ground-truth performance baseline for all future iPadOS 17.7.11 (`21H461`) CPU DVFS / Scheduler & `NativeAdrenoMetalV2` Metal optimization waves on Lenovo Legion Y700 4th Gen (`TB322FC`, serial `HA2A1PT2`).
> **Raw Evidence Archive**: `lab/records/geekbench6-android-20261225/`

---

## 1. Hardware & Test Environment (Stock Android 16 Target Baseline)

| Field | Value |
|---|---|
| **Device** | Lenovo Legion Y700 4th Gen (`TB322FC`, serial `HA2A1PT2`, board `sun`) |
| **OS** | Stock Android 16 (`signing/phase5_resign/boot_signed.img`, SHA-256 `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`) |
| **SoC** | Qualcomm Snapdragon 8 Elite (`QTI SM8750P`) |
| **CPU Topology** | 8 cores — Cluster 1: `6 × 3.53 GHz`, Cluster 2: `2 × 4.32 GHz`, Governor: `walt` |
| **GPU** | Qualcomm Adreno (TM) 830 |
| **Display** | `3040 × 1904`, `408 PPI` |
| **Benchmark App** | Geekbench `6.7.1` for Android AArch64 (`versionCode 603632`, `Geekbench+6_6.7.1_APKPure.xapk`, 21 splits) |
| **Test Conditions** | Single local run, charging (`~94–96%` battery), no thermal soak / multi-run averaging, local UI capture (not uploaded to Geekbench Browser) |

### Screenshot Evidence Integrity (SHA-256)

- `lab/records/geekbench6-android-20261225/01-cpu-result.png` (CPU `3182 / 10034`)
  - `09776d05c1d24cf96d935a51ef34efa83ce6deaa490537b55551e7797a5f0de7`
- `lab/records/geekbench6-android-20261225/02-gpu-opencl-result.png` (GPU OpenCL `17490`, reference only)
  - `5013222ea13f70464224248de5733cd86d82750d8f61fc81baed8c6a055512cb`
- `lab/records/geekbench6-android-20261225/03-gpu-vulkan-result.png` (GPU Vulkan `24439`, **TARGET**)
  - `d4a765c055d1e2622e971b0e4697c819c6fc0f287692c8e9f6f6446ee00753f0`

---

## 2. Authoritative Target Baseline vs. Current iPadOS `r24v`/`r24w` Silicon

> **Comparison Rule (Mandatory for all future waves)**:
> 1. **CPU Single-Core**: Compare iPadOS Geekbench 6 CPU Single-Core against **`3,182`**.
> 2. **CPU Multi-Core**: Compare iPadOS Geekbench 6 CPU Multi-Core against **`10,034`**.
> 3. **GPU Compute**: Compare iPadOS **Metal** GPU Compute against Android **Vulkan `24,439`** (OpenCL `17,490` is reference-only and **never** the target).
> 4. **Version Caveat**: Android baseline is Geekbench `6.7.1`; current iPadOS IPA is Geekbench `6.7.2` (1 patch delta — always note version difference when comparing, and align versions if re-baselining).

| Metric | Android 16 Stock Target (GB `6.7.1`) | iPadOS 17.7.11 `r24v` (GB `6.7.2`) | Parity (`iPadOS / Android`) | Gap & Root Cause |
|---|---:|---:|---:|---|
| **CPU Single-Core** | **3,182** | **1,173** | **36.9%** | `−63.1%` — CPU stuck at boot-default DVFS OPP (missing SM8750P CPUFREQ/EPSS dynamic boost to `4.32 GHz`) |
| **CPU Multi-Core** | **10,034** | **4,732** | **47.2%** | `−52.8%` — Same boot-default CPU OPP + cluster scheduling headroom |
| **GPU Compute (Metal vs. Vulkan)** | **24,439** (Vulkan) | **5,831** (`Invalid`) | **23.9%** (`Invalid`) | **Single-workload bug**: `Horizon Detection` (`id=401`) scored `0` (`valid=0`), dragging geometric mean down |
| **GPU Compute (7 Passing Workloads Geomean)** | **24,439** (Vulkan) | **~20,520** (excl. Horizon) | **~84.0%** | Already near-native on 7/8 compute workloads; fixing `Horizon Detection` + GPU OPP/tile tuning targets `≥ 24,439` |
| *GPU OpenCL (Reference Only)* | *17,490* | *N/A* | *N/A* | *Not a target metric* |

---

## 3. Current iPadOS `r24v`/`r24w` Detailed Breakdown (Baseline-Zero for Optimization)

- **Source Database**: `edl_work/efp-b1-20261219/gb6-r24w-history.db` (extracted via `GET /app-data?bundle_id=com.primatelabs.ios.geekbench6&file=Library/Application%20Support/history.db`)
- **Build**: `boot-signed-efp-r24v` / `r24w` (`H33c-110g + W51-S36k + PVRTC`, `165 Hz`, `NativeAdrenoMetalV2`)
- **Thermals & Stability**: Post-run `COM13` `24.7°C`, `93%` battery, `drop_nb=0/0/0`, `/gpu-diag` 0 real GPU errors (`20× 5959×3952 mtl=70 replaceRegion PASS`).

### 3.1 CPU Sub-Scores (`https://browser.geekbench.com/v6/cpu/19637084`) — 16/16 SC & 16/16 MC Valid

| Workload | Single-Core | Multi-Core | Scaling (`MC/SC`) |
|---|---:|---:|---:|
| Clang | 1,592 | 8,775 | 5.51× |
| Navigation | 1,485 | 7,404 | 4.99× |
| Horizon Detection | 1,476 | 5,828 | 3.95× |
| File Compression | 1,416 | 3,625 | 2.56× |
| HTML5 Browser | 1,286 | 6,507 | 5.06× |
| Object Remover | 1,246 | 5,394 | 4.33× |
| Ray Tracer | 1,177 | 8,021 | 6.81× |
| Asset Compression | 1,176 | 7,098 | 6.04× |
| HDR | 1,167 | 4,826 | 4.14× |
| Text Processing | 1,136 | 1,526 | 1.34× |
| Photo Filter | 1,032 | 3,489 | 3.38× |
| Background Blur | 1,014 | 5,255 | 5.18× |
| PDF Renderer | 1,003 | 5,047 | 5.03× |
| Structure from Motion | 940 | 3,238 | 3.44× |
| Object Detection | 920 | 2,834 | 3.08× |
| Photo Library | 916 | 4,057 | 4.43× |
| **Composite** | **1,173** | **4,732** | **4.03×** |

### 3.2 GPU Metal Sub-Scores (`https://browser.geekbench.com/v6/compute/7027014`) — 7/8 Valid, 1 Invalid

- **Device String**: `Qualcomm Adreno 830 (NativeMetal V2)`
- **Composite**: **5,831 (`Invalid`)**

| Workload | Score | Status | Notes |
|---|---:|---|---|
| Stereo Matching | 56,250 | Valid | Strongest compute workload |
| Edge Detection | 32,093 | Valid | — |
| Particle Physics | 31,789 | Valid | — |
| Gaussian Blur | 29,469 | Valid | — |
| Face Detection | 11,790 | Valid | — |
| Background Blur | 11,434 | Valid | — |
| Feature Matching | 5,859 | Valid | Secondary optimization candidate (compare vs. Vulkan sub-score) |
| **Horizon Detection (`id=401`)** | **0** | **INVALID (`valid=0`)** | **P0 Blocker**: Executed 19 runs in `0.02807s` (`optimize_runtime=0.0`, `transfer_runtime=0.0`) with 0 GPU faults, then failed output checksum validation. Likely MSL→NIR→IR3 compute shader miscompile, barrier/threadgroup-memory hazard, or texture/sampler edge-case in `NativeAdrenoMetalV2`. |

---

## 4. Optimization Milestones (Goal 14 & Beyond)

1. **M1 — Metal Correctness (`Horizon Detection` `valid=1`)**: Fix `id=401` output validation failure in `NativeAdrenoMetalV2` so Metal Compute flips from `5,831 (Invalid)` to **`~20,000+ (Valid)`** immediately.
2. **M2 — CPU DVFS / EPSS Scaling**: Bring SM8750P Cluster 1 (`3.53 GHz`) & Cluster 2 (`4.32 GHz`) frequency scaling online in XNU, targeting **`≥ 2,800 SC / ≥ 9,000 MC`** (`≥ 88–90%` of Android `3,182 / 10,034`).
3. **M3 — Metal Throughput Parity**: Profile `Feature Matching (5,859)`, `Background Blur (11,434)`, `Face Detection (11,790)`, and GPU OPP/GMU clocks to push Metal Compute from `~20,520` toward **`≥ 24,439`** (`100%+` of Android Vulkan).
