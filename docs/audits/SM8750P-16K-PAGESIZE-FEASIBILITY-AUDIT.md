# SM8750P (Y700 Elden / TB322FC) 16 KiB Native CPU Page-Table Feasibility Offline Audit

- **Date**: 2026-12-20 (+08:00 HKT)
- **Branch**: `audit/sm8750-16k-pagesize-feasibility` (strictly isolated from 4K `main` / `[H29]-110g`)
- **Baseline**: `UniXNU_elden main @ 333895a` (`[H28b]-110g` + `W51-S30b`), iPadOS 17.7 (`21H461`, XNU 10063.141.1), Qualcomm SM8750P (Oryon, Adreno 830, WCN7850, Iris VPU 3.5)
- **Verdict**: **DO NOT MERGE INTO `[H29]-110g` 4K MAINLINE (HOLD / PHASE 3+ EXPERIMENTAL ONLY)**

## Executive Summary

Moving `UniXNU_elden` from 4 KiB (`PAGE_SHIFT=12`) to 16 KiB (`PAGE_SHIFT=14`, hybrid 16K CPU + 4K SMMU/UFS/DMA) on TB322FC requires clearing **4 hard engineering gates**. While SM8750P Oryon supports 16 KiB Stage-1 granules in hardware (`ID_AA64MMFR0_EL1.TGran16`), our current `21H461` 4K production stack has explicit 4K invariants in code signing, DMA/SMMU subsystems, and prelink layout, plus unmitigated upstream 16K visual/thermal regressions reported by the community (`sheng` / `marble`).

---

## Gate 1: Code Signing & AppSync / TrustCache (`EldenInstallPolicyCore.h`, `EldenAppCodeBlob.h`, `ubc_subr.c`)

- **`drivers/EldenAppleIdCompat/EldenInstallPolicyCore.h:27-28,53-54`**:
  - Hard-locks `#define ELDEN_CS_PAGE_SHIFT_4K 12U` and `#define ELDEN_CS_PAGE_SIZE_4K 4096U`.
  - `elden_cs_needs_resign()` explicitly forces re-signing whenever `page_shift != 12`!
  - All current userspace addons (`NativeAdrenoMetalV2`, `elden-appregd`, `libEldenInstallPolicy.dylib`, `bench-s29`) are 4K ad-hoc signed (`codesign --pagesize 4096`) and pinned in `kernel.macho.trustcache`.
- **`drivers/EldenAppleIdCompat/EldenAppCodeBlob.h:73,112`**:
  - Uses `PAGE_SHIFT` (`cd->pageSize = PAGE_SHIFT; blob.csb_hash_pageshift = PAGE_SHIFT;`), which automatically shifts to 14 on a 16K kernel — **creating an immediate mismatch with `EldenInstallPolicyCore.h` (`12U`) and every 4K-signed binary in `NGPUADD2` / `TrustCache`**.
- **XNU `ubc_subr.c` / `UniXNU PR #398`**:
  - On 16K kernels with `timebase-user=1` (5/4 scaling), `/usr/lib/dyld`'s initial 16 KiB page contains `mach_absolute_time` at `+0x2574`, requiring `PR #398` (`cs_text_fixup_hash` + `blob->csb_vnode` fallback) to avoid `EBADEXEC (85)` on PID 2. (Not triggered on 4K `21H461` with native 19.2 MHz timer.)
- **Gate 1 Status**: **BLOCKED** unless `EldenInstallPolicyCore.h`, `NGPUADD2` signing pipeline (`build_w51s31_mac.py`), and `TrustCache` are dual-profiled for `PAGE_SHIFT=14`.

---

## Gate 2: Hardware DMA / SMMU / Peripheral 4K Coupling

1. **`ArmSmmu4K` (`ArmSmmu4KLive.c`)**:
   - Qualcomm SM8750P SMMU-500 (`0x15000000`) uses **4 KiB hardware translation granules** (L1/L2/L3 tables).
   - Adopting `Adreno740 PR #39` (`29ae992` 16K/4K hybrid) requires every `NativeAdrenoVm` / `DmaMemory` page walk to split each 16 KiB CPU page into 4 contiguous 4 KiB SMMU sub-pages (or use `ArmSmmu4K PR #6` 64 KiB L3 Contiguous / 2 MiB L2 blocks, which we ALREADY ship safely on 4K via `elden-smmu-huge=1` in `[H29]-110g`!).
2. **WCN7850 Wi-Fi 96 MiB DMA & `EldenPcie` (`smmu_DmaMemory.o`, `DmaArena.o`)**:
   - WCN7850 MHI/CE/HTT rings and BDF/DMA buffers assume 4 KiB page alignment (`4096 B` ring descriptors, `PAGE_SIZE` bounce allocations). Under 16K CPU pages, per-descriptor alignment/internal fragmentation quadruples unless MHI pool allocators sub-allocate 4K chunks inside 16K pages.
3. **DPU Direct Scanout (`EldenDpuDirectScanout.h`, `NativeLegacyDisplay.cpp`)**:
   - `1904 x 3040 x 4` (`stride = 7680`) = `23,347,200 B` (`5,700` × 4K pages = `1,425` × 16K pages — exact 16K multiple, good!).
   - However, `NativeLegacyDisplay::gpuWrote()` queries `first_pa`, `mid_pa`, `last_pa` via 4K-granule `IOMemoryDescriptor::getPhysicalSegment`, which must remain 4K-aligned with `NativeAdrenoSubmit`'s `NativeAdrenoWriteTarget` keys.
4. **Iris VPU 3.5 (`drivers/EldenVideo/VideoSmmu.h:66,131,153,178,190-193`)**:
   - Hardware SMMU context banks (`(pages + bank) * 4096`), UC window (`kUcRegionBytes / 4096`), and 4-page L1/L2/L3 SMMU tables are strictly 4 KiB hardware granule. Must explicitly separate `kSmmuPage = 4096` from kernel `PAGE_SIZE`.
5. **UFS 4.0 (`drivers/EldenUfsQueue/upstream/RootCommands.h:473-491`, `ShengUfs PR #21`)**:
   - UFS logical block size is 4096 B (`hostRead4k`/`hostWrite4k`), and `ShengUfs PR #21` fixes `configureVerification()` (`4096 -> PAGE_SIZE`). PRDT streaming (`ShengUfs PR #22`, already merged in `[H29]-110g`) handles 4K physical runs cleanly, but zero-copy `hostDmaAddress` walks must step in 4K units if CPU pages are 16K.
- **Gate 2 Status**: **HIGH EFFORT / HYBRID SHIM REQUIRED** across 5 subsystems (`EldenGpu`, `EldenPcie`, `EldenVideo`, `EldenDspMemory`, `ShengUfs`).

---

## Gate 3: Community Known Regressions on 16K Snapdragon Builds

Upstream community testing (Dec 2026 `UniXNU-sheng` / `UniXNU_marble` reports recorded in `GOAL-7-SSOT.md §5.2`):
- `sheng 16K`: Weather raindrop mosaic artifacts, intermittent black screens, Apple Maps tile/rendering regressions.
- `marble 16K`: Noticeably elevated thermal/power draw under daily UI load.
- Required boot-loader changes (`DarwinBoot PR #13` `SIZE_32MB`, `XnuPrelink 573d87d`, `QcaBluetooth PR #10`) are **16K-exclusive** and explicitly NO-GO for 4K mainline.

---

## Gate 4: Offline Kernel Build, Prelink 30/30, and 0 FP/SIMD Gate

- Our current `21H461` XNU kernel (`ORIG_KC`, `emit_prelink.py`, `link.filelist` objects) is pre-compiled for `ARM64_16K=0` (`PAGE_SHIFT=12`, 30 original Apple kexts linked against 4K VM/CS/KPI assumptions).
- Switching `PAGE_SHIFT=14` requires:
  1. Full XNU clean rebuild (`xnu-10063` / or `xnu-12377` migration) with `-Os` (`UniXNU-sheng #211 847bdf2`) to preserve `__TEXT_EXEC` prelink headroom;
  2. Re-auditing all 30 Apple exec regions + `0 FP/SIMD` + `0` new `__DATA,__mod_init_func` + `Prelink 30/30`;
  3. Switching from `emit_prelink.py` to `XnuPrelink PR #13` (`fileset_layout.py` + `fileset_segmented.py`).

---

## Recommendation

1. **Keep `[H29]-110g` strictly 4K (`PAGE_SHIFT=12`)** — zero 16K/4K hybrid code (`Adreno740 29ae992`, `DarwinBoot #13`, `QcaBluetooth #10`) enters `main`.
2. **Harvest 90% of the TLB benefit safely on 4K today** via **`ArmSmmu4K PR #6` (`elden-smmu-huge=1`)** — 2 MiB L2 blocks + 64 KiB L3 Contiguous (`1<<52`) + partial-unmap split + `TLBIASID` directly on Adreno 830's 4K SMMU without disturbing XNU's 4K CPU page tables!
3. Revisit native 16K CPU pages only in **Phase 3+ / iPadOS 27 (`24A446` / XNU 12377)** once upstream resolves the `sheng`/`marble` 16K visual & thermal regressions.
