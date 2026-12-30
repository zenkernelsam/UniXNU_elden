# G15-SHADER-SCCP-01 Offline Implementation & Benchmark Report

- **Date**: 2026-12-31
- **Branch (CiscoMac isolated worktree)**: `elden-g15-sccp @ 4e3a245` (`/Users/ciscohe/w51-nmv2-build-g15-sccp/NativeMetal`, base `6bb443d` / `v14.2.5-champion-c123`)
- **Opt-In Gate**: **`NM_AIR_OPT_SCCP_FULL_V1=1`** (default **`0`**, zero impact on existing `c123` path or cache keys)
- **Patch Artifact**: `docs/patches/g15-shader-sccp-01/0001-feat-g15-sccp-add-opt-in-NM_AIR_OPT_SCCP_FULL_V1-1-s.patch` (`96,632 B`, exported via `git format-patch 6bb443d..HEAD`)

---

## 1. Root-Cause Blind Spots Fixed (`air_to_nir.cpp:10865-11412`)

| # | Blind Spot in Baseline SCCP (`=0`) | Fix in `air_sccp_full.hpp` (`NM_AIR_OPT_SCCP_FULL_V1=1`) | Bounds / Soundness Guards |
|---|---|---|---|
| 1 | **Struct / Array Aggregates** (`L11040` skipped `av.is_agg`; `InsertValue`/`ExtractValue` fell to `default: Bottom`) | Unified flattened leaf lattice (`agg_vals`) supporting `InsertValue`, `ExtractValue`, `Phi`, `Select`, `ConstStruct`, `ConstArray`, `ConstNull` | `kMaxAggScalars=64`, `kMaxAggDepth=4`; `ConstUndef`/`ConstPoison` stay `Bottom` |
| 2 | **Vector / Vec4** (`L11040` required `num_components == 1`; vector ops fell to `Bottom`) | Componentwise `BinOp`, `Cmp`, `Cast`, `Select`, `Phi`, plus `InsertElement`, `ExtractElement`, `ShuffleVector`, and `nir_load_const_instr` seeding via `nir_def_instr()` | `kMaxVecLanes=16`; out-of-range or dynamic indices become `Bottom` |
| 3 | **Interprocedural Pure `Call`** (`L11312` only handled `air.is_function_constant_defined` & `air.normalize_function_constant_predicate`) | Recursive SCCP on internal defined pure callees, meeting all reachable `Ret` leaves with per-root memoization | `kMaxCallDepth=4`, `kMaxCalleeBlocks=128`, `kMaxIpMemoEntries=256`, active-stack cycle guard; rejects `AtomicRmw`/`CmpXchg`/`Fence`, non-local `Store`, mutated-global `Load`, and unknown callees |

---

## 2. Cache-Key Isolation Proof (`nm_air_compiler_revision()`)

Verified with `/tmp/test_rev_probe` linking `air_to_nir_cabi.cpp`:

| `NM_AIR_OPT_SCCP_FULL_V1` | Revision String |
|---|---|
| Unset (`None`) | `air-to-nir-v33s37f-p142bw62-noif1flat-a830-fatom-simd32-ldga1-uclz-varinf-aliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d` |
| `0` | `air-to-nir-v33s37f-p142bw62-noif1flat-a830-fatom-simd32-ldga1-uclz-varinf-aliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d` |
| `1` | `air-to-nir-v33s37f-p142bw62-noif1flat-a830-fatom-simd32-ldga1-uclz-varinf-aliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d-sccpfull1` |

When `=0` or unset, the compiler revision and disk `.nmir3` cache keys are **100% bit-identical** to `c123`.

---

## 3. Verification Results

### 3.1 Real iOS 17.0 arm64 + Mesa 26.2 Cross-Compile Check
Compiled into isolated `/Users/ciscohe/w51-nmv2-build-g15-sccp/_obj_check/` (zero touch to `_out_gb6_sprint/`):
- `air_to_nir.cpp` → `air_to_nir.o` (`1.1M`, **0 errors, 0 warnings**)
- `air_to_nir_cabi.cpp` → `air_to_nir_cabi.o` (`164K`, **0 errors, 0 warnings**)

### 3.2 Host ASan/UBSan 5-Suite Test & 754-BB Uber-Shader Benchmark
Command: `clang++ -std=c++20 -O2 -g -Wall -Wextra -Werror -fsanitize=address,undefined -Icpp/air-to-nir/include -Icpp/air-to-nir/src mtlb_parser.cpp bitcode_reader.cpp air_metadata.cpp tests/test_air_sccp_full.cpp -o /tmp/test_air_sccp_full && /tmp/test_air_sccp_full`

```
[PASS] test_struct_aggregate (baseline live_bb1=1, full live_bb1=0, folded_agg=2)
[PASS] test_vec4_operations (baseline live_bb2=1, full live_bb2=0, folded_vec=4)
[PASS] test_interprocedural_call (folded=4, memo_hits=3, dead_bb2=0)
[PASS] test_soundness_negative (all 5 unsafe folds stayed Bottom, both BBs preserved)
[PASS] test_uber_shader_754bb_benchmark
  total_bbs=754 total_insts=1768
  SCCP_FULL=0: live_bbs=754 live_insts=1768 pruned_bbs=0 pruned_edges=0 iters=2 time=1.286ms
  SCCP_FULL=1: live_bbs=503 live_insts=513 pruned_bbs=251 pruned_edges=251 iters=2 time=0.534ms
  stats(full): agg_folded=3 vec_folded=1 ip_calls_folded=2 memo_hits=1
ALL 5/5 G15-SHADER-SCCP-01 TESTS PASSED!
```

| Metric (754-BB QuartzCore-like DAG) | `NM_AIR_OPT_SCCP_FULL_V1=0` | `NM_AIR_OPT_SCCP_FULL_V1=1` | Delta |
|---|---:|---:|---:|
| Live Basic Blocks | `754` | `503` | **`-251` (`-33.3%`)** |
| Live Instructions | `1,768` | `513` | **`-1,255` (`-71.0%`)** |
| Pruned Conditional Edges | `0` | `251` | **`+251`** |
| SCCP Pre-Pass Wall Time | `1.286 ms` | `0.534 ms` | **`2.41× faster`** |
| Iterations | `2` | `2` | unchanged |

### 3.3 ObjC++ Host Runtime Tests (`tools/run_objc_tests.py`)
- Executed with `CARGO_TARGET_DIR=/Users/ciscohe/w51-nmv2-build-g15-sccp/_cargo_target_host` and `NATIVE_METAL_ENABLE_VOLATILE_PURGE=1` (via wrapper adding `-Wno-unguarded-availability-new -Wno-unused-function` for macOS 26.2 SDK without modifying `tools/run_objc_tests.py` in git).
- Result: **EXIT 0 — `ALL NMV2 OBJC++ HOST RUNTIME TESTS PASSED`**.

---

## 4. Next Steps (After `[H37e]-110g` Unlocks Merge Window)
1. Apply exported patch on a candidate integration branch atop `v14.2.5-champion-c123` (`6bb443d`).
2. Run real-metallib IR3 shader dump comparison (`=0` vs `=1`) and `12/12 × 21/21 PIXREG` on `HA2A1PT2`.
3. Measure live game first-frame shader compile latency before deciding default-ON promotion.
