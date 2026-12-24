#!/usr/bin/env python3
"""Goal 13 Sprint 13.0 W51-S36l Metal / AIR-to-NIR / PM4 / Mesa ir3 build script for CiscoMac.

Idempotent:
  1. Backs up clean pre-S36l Mesa / air-to-nir / pm4-a740 files into `_backup_w51s36l_base/`
     on first run and restores them on re-runs.
  2. Invokes `build_w51s36k_mac.py --patch-only` so `NativeAdrenoMetalV2.mm`, `emitter.cpp`,
     and `sysmem_3d.cpp` start from the silicon-certified W51-S36k baseline (all 6 rotation
     root-cause fixes + fast CCU barrier + zero probe spam).
  3. Applies W51-S36l Goal 13 Sprint 13.0 upgrades across all 4 C/C++/ObjC++ layers:
     - Mesa 26.2 `ir3_compiler_nir.c`: `G45` `nir_op_uclz` 2-instruction lowering
       (`ir3_CLZ_B_rpt` + `ir3_SEL_B32_rpt(..., 32)`) preventing `clz(0)` compiler aborts.
     - Mesa 26.2 `ir3_nir_lower_64b.c`: promote `G1-03a` `ir3_bda_ldg_a_mode()` default
       `0 -> 1` (preserving instant `NM_A830_LDG_A=0` / `TU_IR3_LDG_A_MODE=0` kill-switch).
     - `air_cache.cpp`: `NativeMetal` PR #114 (`stat`-before-`mkdir` in `mkdir_p()`) +
       PR #115 / #117 (skip `F_FULLFSYNC` on `!TARGET_OS_OSX` and tolerate `EPERM`/`EROFS`
       on rebuildable atomic-rename shader cache `fsync`).
     - `ir3_pipeline.cpp`:
       * Restore missing write/barrier/slot/vec4-count pre-scan in `promote_readonly_ssbo_can_reorder()`
         + `FoXLinne 1b42d23` `slot >= 64u` guard & `ACCESS_COHERENT | ACCESS_VOLATILE` skip.
       * Port `FoXLinne 1b42d23` `sink_diamond_shared_stores()`, `flatten_nested_ro_if_chains()`,
         `opt_lower_addr_imul_to_24bit()` `iadd`/`ishl`/const-`imul`/`b2i32`/`bcsel` bounds
         propagation, and `spill_retry_nir` equal-spill smaller-code tie-breaker.
       * Add `@minjeg` `clamp_vs_varying_infinities()` post-opt VS pass clamping `±Inf -> ±FLT_MAX`
         on `VARYING_SLOT_VAR0+` float32 outputs (`NM_AIR_NO_CLAMP_VARYING_INF=1` kill-switch).
     - `air_to_nir_cabi.cpp`:
       * `R7-MTL-01` `nm_air_shader_clone` `dup_raw_array` multiply-overflow & `dup_cstr`
         `SIZE_MAX` guards.
       * Mandatory cache-key revision bump `v33s31 -> v33s36l` encoding `-noldga`/`-ldga2`,
         `-noroisam`, and `-novarinf` in `nm_air_compiler_revision()`.
     - `pm4-a740` (all 6 TUs rebuilt):
       * `FoXLinne eceb8e2`: lift `BRANCHSTACK` limit `63u -> NM_MAX_BRANCHSTACK_HW (64u)` in
         `ib_writer.hpp`, `emitter.cpp`, `ib_writer.cpp`, and `sysmem_3d.cpp`.
       * `R7-MTL-03`: explicit `|| a.buffer_index >= 16u` defense-in-depth check in `sysmem_3d.cpp`.
     - `NativeAdrenoMetalV2.mm`:
       * Bump `NM_V2_BUILD_TAG` -> `W51-S36l` and `W51S36K-ROT` -> `W51S36L-ROT`.
       * PR #115/#114 iOS cache directory preference (`com.apple.metal` container path first).
       * `R7-MTL-01` bounded compile concurrency semaphore (`sCompileSem`, default 4, env
         `NATIVE_METAL_MAX_CONCURRENT_COMPILES` clamped `[1, 8]`) acquired strictly around
         `nm_air_compile(...)` via RAII guard (never under `_airInFlightMu`, never blocking
         `_airInFlight` waiter threads).
       * One-shot telemetry anchor if any iPadOS caller attaches an explicit
         `MTLStorageModeMemoryless` color target despite `supportsMemorylessRenderTargets == NO`.
"""
import argparse
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys

BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_SRC = BASE / "mesa-26.2"
MESA_BLD = BASE / "mesa-build-ios17-arm64"
S36B_OUT = BASE / "_out_w51s36b"
OUT = BASE / "_out_w51s36l"
BAK_S36L = BASE / "_backup_w51s36l_base"

IR3_COMP = MESA_SRC / "src/freedreno/ir3/ir3_compiler_nir.c"
IR3_64B = MESA_SRC / "src/freedreno/ir3/ir3_nir_lower_64b.c"
AIR_CACHE = ROOT / "cpp/air-to-nir/src/air_cache.cpp"
IR3_PIPE = ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp"
AIR_CABI = ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
IB_HPP = ROOT / "cpp/pm4-a740/include/pm4_a740/ib_writer.hpp"
IB_CPP = ROOT / "cpp/pm4-a740/src/ib_writer.cpp"
EMITTER = ROOT / "cpp/pm4-a740/src/emitter.cpp"
SYS3D = ROOT / "cpp/pm4-a740/src/sysmem_3d.cpp"
MM = ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
INFO_PLIST = BASE / "Info.plist"

S36L_BACKUP_FILES = [
    IR3_COMP,
    IR3_64B,
    AIR_CACHE,
    IR3_PIPE,
    AIR_CABI,
    IB_HPP,
    IB_CPP,
]


def rep_once(path: pathlib.Path, old: str, new: str, label: str) -> None:
    txt = path.read_text("utf-8")
    cnt = txt.count(old)
    assert cnt == 1, f"[{label}] expected 1 occurrence in {path.name}, found {cnt}"
    path.write_text(txt.replace(old, new, 1), "utf-8")
    print(f"[PATCH] {label}", flush=True)


def backup_and_restore_base(s36k_script: pathlib.Path) -> None:
    BAK_S36L.mkdir(parents=True, exist_ok=True)
    for p in S36L_BACKUP_FILES:
        assert p.is_file(), f"Missing target source file: {p}"
        bp = BAK_S36L / p.relative_to(BASE)
        bp.parent.mkdir(parents=True, exist_ok=True)
        if not bp.exists():
            shutil.copy2(p, bp)
            print(f"[BACKUP] {p.name} -> {bp}", flush=True)
        else:
            shutil.copy2(bp, p)
            print(f"[RESTORE] {p.name} <- {bp}", flush=True)

    assert s36k_script.is_file(), f"Missing W51-S36k base patch script: {s36k_script}"
    subprocess.run([sys.executable, str(s36k_script), "--patch-only"], check=True)
    print("[PASS] Applied clean W51-S36k baseline patches", flush=True)


def apply_s36l_patches() -> None:
    # =========================================================================
    # 1. Mesa 26.2 ir3: G45 nir_op_uclz + G1-03a NM_A830_LDG_A default 1
    # =========================================================================
    rep_once(
        IR3_COMP,
        """   case nir_op_ufind_msb:
      dst = ir3_CLZ_B_rpt(b, dst_sz, src[0], 0);""",
        """   case nir_op_uclz:
      /* G45: hardware CLZ_B(0) == -1 whereas NIR uclz(0) == 32; SEL_B32 tests src[0] != 0. */
      dst = ir3_CLZ_B_rpt(b, dst_sz, src[0], 0);
      dst = ir3_SEL_B32_rpt(
         b, dst_sz, dst, 0, src[0], 0,
         create_immed_shared_rpt(b, dst_sz, 32, use_shared), 0);
      break;
   case nir_op_ufind_msb:
      dst = ir3_CLZ_B_rpt(b, dst_sz, src[0], 0);""",
        "Mesa ir3_compiler_nir.c G45 nir_op_uclz 2-insn lowering",
    )

    rep_once(
        IR3_64B,
        """      } else {
         /* RM-2 g26 opt-in default 0 (safe fallback); set NM_A830_LDG_A=1 or TU_IR3_LDG_A_MODE=1. */
         mode = 0;
      }""",
        """      } else {
         /* W51-S36l / G1-03a: default ON (mode=1); kill-switch via NM_A830_LDG_A=0 or TU_IR3_LDG_A_MODE=0. */
         mode = 1;
      }""",
        "Mesa ir3_nir_lower_64b.c G1-03a default LDG_A mode 0 -> 1",
    )

    # =========================================================================
    # 2. air_cache.cpp: NativeMetal PR #114 + PR #115 + PR #117
    # =========================================================================
    rep_once(
        AIR_CACHE,
        """#ifdef __APPLE__
#include <sys/param.h>
#include <sys/mount.h>
#else""",
        """#ifdef __APPLE__
#include <TargetConditionals.h>
#include <sys/param.h>
#include <sys/mount.h>
#else""",
        "air_cache.cpp include TargetConditionals.h for TARGET_OS_OSX check",
    )

    rep_once(
        AIR_CACHE,
        """            if (::mkdir(cur.c_str(), 0755) == 0) {
                struct stat dst{};
                if (::stat(cur.c_str(), &dst) == 0 && (dst.st_mode & 0555) != 0555) {
                    (void)::chmod(cur.c_str(), 0755);
                }
            } else if (errno != EEXIST) {
                struct stat st{};
                if (::stat(cur.c_str(), &st) != 0 || !S_ISDIR(st.st_mode)) return false;
            }""",
        """            struct stat existing{};
            if (::stat(cur.c_str(), &existing) == 0 && S_ISDIR(existing.st_mode)) {
                // PR #114: ancestor directory already exists; avoid sandbox EPERM on mkdir.
            } else if (::mkdir(cur.c_str(), 0755) == 0) {
                struct stat dst{};
                if (::stat(cur.c_str(), &dst) == 0 && (dst.st_mode & 0555) != 0555) {
                    (void)::chmod(cur.c_str(), 0755);
                }
            } else if (errno != EEXIST) {
                struct stat st{};
                if (::stat(cur.c_str(), &st) != 0 || !S_ISDIR(st.st_mode)) return false;
            }""",
        "air_cache.cpp PR #114 stat-before-mkdir in mkdir_p()",
    )

    rep_once(
        AIR_CACHE,
        """bool fsync_fd(int fd) {
#ifdef F_FULLFSYNC
    if (::fcntl(fd, F_FULLFSYNC) == 0) return true;
#endif
    return ::fsync(fd) == 0;
}""",
        """bool fsync_fd(int fd) {
    // PR #115 / #117: Skip expensive F_FULLFSYNC storage barrier flushes on iOS/iPadOS
    // rebuildable shader caches (which already rely on temp-file + atomic rename()), and
    // tolerate sandbox EPERM/EROFS/EINVAL/ENOTSUP from fsync().
#if defined(F_FULLFSYNC) && (!defined(__APPLE__) || (defined(TARGET_OS_OSX) && TARGET_OS_OSX))
    if (::fcntl(fd, F_FULLFSYNC) == 0) return true;
#endif
#if defined(__APPLE__) && !(defined(TARGET_OS_OSX) && TARGET_OS_OSX)
    (void)fd;
    return true;
#else
    if (::fsync(fd) == 0) return true;
    return (errno == EPERM || errno == EROFS || errno == EINVAL || errno == ENOTSUP);
#endif
}""",
        "air_cache.cpp PR #115/#117 skip F_FULLFSYNC on iOS air-cache",
    )

    # =========================================================================
    # 3. ir3_pipeline.cpp: restore promote_readonly_ssbo pre-scan + 1b42d23 +
    #    @minjeg clamp_vs_varying_infinities
    # =========================================================================
    rep_once(
        IR3_PIPE,
        """    uint32_t fp32_vec4_ro_loads = 0u;
    uint64_t written_ssbo_slots = 0ULL;

    nir_foreach_function_impl (impl, nir) {
        nir_foreach_block (block, impl) {
            nir_foreach_instr (instr, block) {
                if (instr->type != nir_instr_type_intrinsic) continue;
                nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
                if (intr->intrinsic != nir_intrinsic_load_ssbo) continue;
                const enum gl_access_qualifier acc = nir_intrinsic_access(intr);
                if (!(acc & ACCESS_CAN_REORDER) && ((acc & ACCESS_NON_WRITEABLE) || allow_unwritten_ro_isam)) {
                    if (has_any_write || !(acc & ACCESS_NON_WRITEABLE)) {
                        uint32_t slot = 0u;
                        if (!extract_const_ssbo_slot(intr->src[0], slot) ||
                            (written_ssbo_slots & (1ULL << slot)) != 0ULL) {
                            continue;
                        }""",
        """    uint32_t fp32_vec4_ro_loads = 0u;
    uint64_t written_ssbo_slots = 0ULL;

    // W51-S36l: Populate write/barrier/slot/vec4-load facts before promotion (fixes missing
    // pre-scan + incorporates FoXLinne 1b42d23 slot >= 64u and ACCESS_VOLATILE guards).
    nir_foreach_function_impl (impl, nir) {
        nir_foreach_block (block, impl) {
            nir_foreach_instr (instr, block) {
                if (instr->type != nir_instr_type_intrinsic) continue;
                const nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
                switch (intr->intrinsic) {
                    case nir_intrinsic_store_ssbo: {
                        has_any_write = true;
                        uint32_t slot = 0u;
                        if (extract_const_ssbo_slot(intr->src[1], slot) && slot < 64u) {
                            written_ssbo_slots |= (1ULL << slot);
                        } else {
                            has_global_or_unknown_store = true;
                        }
                        break;
                    }
                    case nir_intrinsic_ssbo_atomic:
                    case nir_intrinsic_ssbo_atomic_swap: {
                        has_any_write = true;
                        uint32_t slot = 0u;
                        if (extract_const_ssbo_slot(intr->src[0], slot) && slot < 64u) {
                            written_ssbo_slots |= (1ULL << slot);
                        } else {
                            has_global_or_unknown_store = true;
                        }
                        break;
                    }
                    case nir_intrinsic_store_global:
                    case nir_intrinsic_store_global_ir3: {
                        has_any_write = true;
                        uint32_t va_slot = 0u;
                        if (try_extract_va_table_slot(intr->src[1].ssa, va_slot) && va_slot < 64u) {
                            written_ssbo_slots |= (1ULL << va_slot);
                        } else {
                            has_global_or_unknown_store = true;
                        }
                        break;
                    }
                    case nir_intrinsic_global_atomic:
                    case nir_intrinsic_global_atomic_swap:
                        has_any_write = true;
                        has_global_or_unknown_store = true;
                        break;
                    case nir_intrinsic_image_store:
                    case nir_intrinsic_image_atomic:
                    case nir_intrinsic_image_atomic_swap:
                    case nir_intrinsic_bindless_image_store:
                    case nir_intrinsic_bindless_image_atomic:
                    case nir_intrinsic_bindless_image_atomic_swap:
                        has_any_write = true;
                        break;
                    case nir_intrinsic_barrier: {
                        const uint32_t modes = static_cast<uint32_t>(nir_intrinsic_memory_modes(intr));
                        if (modes & (nir_var_mem_ssbo | nir_var_mem_global)) {
                            has_device_barrier = true;
                        }
                        break;
                    }
                    case nir_intrinsic_load_workgroup_id:
                    case nir_intrinsic_load_global_invocation_id:
                        shader_uses_wg_xy = true;
                        break;
                    case nir_intrinsic_load_ssbo:
                        if (intr->def.bit_size == 32u && intr->def.num_components == 4u) {
                            ++fp32_vec4_ro_loads;
                        }
                        break;
                    default:
                        break;
                }
            }
        }
    }
    if (has_any_write && (!allow_disjoint_ro_isam || has_device_barrier || has_global_or_unknown_store)) {
        return;
    }
    const bool allow_unwritten_cs = allow_unwritten_ro_isam && (nir->info.stage == MESA_SHADER_COMPUTE);

    nir_foreach_function_impl (impl, nir) {
        nir_foreach_block (block, impl) {
            nir_foreach_instr (instr, block) {
                if (instr->type != nir_instr_type_intrinsic) continue;
                nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
                if (intr->intrinsic != nir_intrinsic_load_ssbo) continue;
                const enum gl_access_qualifier acc = nir_intrinsic_access(intr);
                if (acc & (ACCESS_COHERENT | ACCESS_VOLATILE)) continue;
                if (!(acc & ACCESS_CAN_REORDER) && ((acc & ACCESS_NON_WRITEABLE) || allow_unwritten_cs)) {
                    if (has_any_write || !(acc & ACCESS_NON_WRITEABLE)) {
                        uint32_t slot = 0u;
                        if (!extract_const_ssbo_slot(intr->src[0], slot) ||
                            slot >= 64u ||
                            (written_ssbo_slots & (1ULL << slot)) != 0ULL) {
                            continue;
                        }""",
        "ir3_pipeline.cpp restore promote_readonly_ssbo_can_reorder pre-scan + 1b42d23 guards",
    )

    # Extend opt_lower_addr_imul_to_24bit with bounded iadd/ishl/const-imul/b2i32/bcsel (1b42d23)
    rep_once(
        IR3_PIPE,
        """                case nir_op_u2u32: {
                    const uint32_t sb = alu->src[0].src.ssa ? alu->src[0].src.ssa->bit_size : 32u;
                    return sb <= 16u;
                }
                default:
                    return false;
            }
        }
        return false;
    };""",
        """                case nir_op_u2u32: {
                    const uint32_t sb = alu->src[0].src.ssa ? alu->src[0].src.ssa->bit_size : 32u;
                    return sb <= 16u;
                }
                case nir_op_b2i32:
                    return true;
                case nir_op_bcsel:
                    return is_known_nonneg_24bit_index(alu->src[1].src.ssa, depth + 1) &&
                           is_known_nonneg_24bit_index(alu->src[2].src.ssa, depth + 1);
                case nir_op_iadd: {
                    // 1b42d23: bounded addition of small constants/u16/masked terms stays within 24-bit unsigned.
                    const auto is_small_u23 = [](nir_def *sd) -> bool {
                        if (!sd) return false;
                        const nir_instr *si = nir_def_instr(sd);
                        if (!si) return false;
                        if (si->type == nir_instr_type_load_const) {
                            const nir_load_const_instr *lc = nir_instr_as_load_const(si);
                            return lc->def.bit_size <= 32u && lc->value[0].u32 <= 0x007FFFFFu;
                        }
                        if (si->type == nir_instr_type_intrinsic) {
                            switch (nir_instr_as_intrinsic(si)->intrinsic) {
                                case nir_intrinsic_load_local_invocation_id:
                                case nir_intrinsic_load_local_invocation_index:
                                case nir_intrinsic_load_workgroup_size:
                                case nir_intrinsic_load_subgroup_invocation:
                                    return true;
                                default:
                                    return false;
                            }
                        }
                        if (si->type == nir_instr_type_alu) {
                            const nir_alu_instr *sa = nir_instr_as_alu(si);
                            if (sa->op == nir_op_iand) {
                                for (unsigned i = 0; i < 2; ++i) {
                                    if (nir_src_is_const(sa->src[i].src) &&
                                        nir_src_as_uint(sa->src[i].src) <= 0x007FFFFFu) {
                                        return true;
                                    }
                                }
                            } else if (sa->op == nir_op_u2u32 && sa->src[0].src.ssa &&
                                       sa->src[0].src.ssa->bit_size <= 16u) {
                                return true;
                            }
                        }
                        return false;
                    };
                    return d->bit_size == 32u &&
                           is_small_u23(alu->src[0].src.ssa) &&
                           is_small_u23(alu->src[1].src.ssa);
                }
                case nir_op_ishl: {
                    if (d->bit_size == 32u && nir_src_is_const(alu->src[1].src)) {
                        const uint32_t sh = nir_src_as_uint(alu->src[1].src) & 31u;
                        if (sh > 0u && sh <= 8u) {
                            const nir_instr *si = alu->src[0].src.ssa ? nir_def_instr(alu->src[0].src.ssa) : nullptr;
                            if (si && si->type == nir_instr_type_intrinsic) {
                                switch (nir_instr_as_intrinsic(si)->intrinsic) {
                                    case nir_intrinsic_load_local_invocation_id:
                                    case nir_intrinsic_load_local_invocation_index:
                                    case nir_intrinsic_load_subgroup_invocation:
                                        return true;
                                    default:
                                        break;
                                }
                            } else if (si && si->type == nir_instr_type_alu) {
                                const nir_alu_instr *sa = nir_instr_as_alu(si);
                                if (sa->op == nir_op_u2u32 && sa->src[0].src.ssa &&
                                    sa->src[0].src.ssa->bit_size <= 16u) {
                                    return true;
                                }
                            }
                        }
                    }
                    return false;
                }
                default:
                    return false;
            }
        }
        return false;
    };""",
        "ir3_pipeline.cpp 1b42d23 extend opt_lower_addr_imul_to_24bit index bounds",
    )

    # Add sink_diamond_shared_stores, flatten_nested_ro_if_chains (1b42d23) +
    # clamp_vs_varying_infinities (@minjeg) right before opt_sink_loop_sfu_into_if
    rep_once(
        IR3_PIPE,
        """    opt_sink_loop_sfu_into_if(nir);

    // Sink constants, copies, and UBO loads into their consuming basic blocks to shorten live""",
        """    // FoXLinne 1b42d23: flatten diamond shared-memory boundary loads and nested RO if chains
    // into speculatable TP L1 isam.v loads + bcsel / combined iand condition (Compute only).
    if (nir->info.stage == MESA_SHADER_COMPUTE) {
        auto is_safe_spec_ro_instr = [](const nir_instr *ins) -> bool {
            switch (ins->type) {
                case nir_instr_type_alu:
                case nir_instr_type_load_const:
                case nir_instr_type_undef:
                    return true;
                case nir_instr_type_intrinsic: {
                    const nir_intrinsic_instr *intr = nir_instr_as_intrinsic(ins);
                    if (intr->intrinsic == nir_intrinsic_bindless_resource_ir3) return true;
                    if (intr->intrinsic == nir_intrinsic_load_ssbo) {
                        const enum gl_access_qualifier acc = nir_intrinsic_access(intr);
                        return ((acc & ACCESS_NON_WRITEABLE) != 0) &&
                               ((acc & ACCESS_CAN_REORDER) != 0) &&
                               ((acc & (ACCESS_COHERENT | ACCESS_VOLATILE)) == 0);
                    }
                    return false;
                }
                default:
                    return false;
            }
        };
        auto def_used_outside_blk = [](const nir_def *def, const nir_block *blk) -> bool {
            nir_foreach_use (u, def) {
                if (nir_src_is_if(u)) return true;
                if (nir_src_use_instr(u)->block != blk) return true;
            }
            return false;
        };
        auto same_store_shared_meta = [](const nir_intrinsic_instr *a, const nir_intrinsic_instr *b) -> bool {
            return a->intrinsic == nir_intrinsic_store_shared &&
                   b->intrinsic == nir_intrinsic_store_shared &&
                   nir_intrinsic_base(a) == nir_intrinsic_base(b) &&
                   nir_intrinsic_write_mask(a) == nir_intrinsic_write_mask(b) &&
                   nir_intrinsic_align_mul(a) == nir_intrinsic_align_mul(b) &&
                   nir_intrinsic_align_offset(a) == nir_intrinsic_align_offset(b) &&
                   a->src[0].ssa->bit_size == b->src[0].ssa->bit_size &&
                   a->src[0].ssa->num_components == b->src[0].ssa->num_components;
        };
        auto same_addr_expr = [](auto &&self, const nir_def *a, const nir_def *b, int depth) -> bool {
            if (a == b) return true;
            if (!a || !b || depth > 8) return false;
            if (a->bit_size != b->bit_size || a->num_components != b->num_components) return false;
            const nir_instr *ia = nir_def_instr(a);
            const nir_instr *ib = nir_def_instr(b);
            if (!ia || !ib || ia->type != ib->type) return false;
            if (ia->type == nir_instr_type_load_const) {
                const nir_load_const_instr *la = nir_instr_as_load_const(ia);
                const nir_load_const_instr *lb = nir_instr_as_load_const(ib);
                for (unsigned c = 0; c < a->num_components; ++c) {
                    if (la->value[c].u64 != lb->value[c].u64) return false;
                }
                return true;
            }
            if (ia->type == nir_instr_type_alu) {
                const nir_alu_instr *aa = nir_instr_as_alu(ia);
                const nir_alu_instr *ab = nir_instr_as_alu(ib);
                if (aa->op != ab->op) return false;
                const unsigned n = nir_op_infos[aa->op].num_inputs;
                for (unsigned i = 0; i < n; ++i) {
                    for (unsigned c = 0; c < nir_ssa_alu_instr_src_components(aa, i); ++c) {
                        if (aa->src[i].swizzle[c] != ab->src[i].swizzle[c]) return false;
                    }
                    if (!self(self, aa->src[i].src.ssa, ab->src[i].src.ssa, depth + 1)) return false;
                }
                return true;
            }
            return false;
        };
        auto empty_else_no_merge_phi = [](nir_if *nif) -> bool {
            nir_block *e_first = nir_if_first_else_block(nif);
            if (e_first != nir_if_last_else_block(nif)) return false;
            if (!exec_list_is_empty(&e_first->instr_list)) return false;
            nir_cf_node *next_cf = nir_cf_node_next(&nif->cf_node);
            if (!next_cf || next_cf->type != nir_cf_node_block) return false;
            nir_block *merge = nir_cf_node_as_block(next_cf);
            nir_foreach_phi (phi, merge) { (void)phi; return false; }
            return true;
        };

        bool s36l_cf_progress = false;
        nir_foreach_function_impl (impl, nir) {
            bool impl_changed = false;
            std::vector<nir_if *> ifs;
            auto collect_ifs = [&](auto &&self, struct exec_list *cf_list) -> void {
                foreach_list_typed (nir_cf_node, node, node, cf_list) {
                    if (node->type == nir_cf_node_if) {
                        nir_if *nif = nir_cf_node_as_if(node);
                        ifs.push_back(nif);
                        self(self, &nif->then_list);
                        self(self, &nif->else_list);
                    } else if (node->type == nir_cf_node_loop) {
                        self(self, &nir_cf_node_as_loop(node)->body);
                    }
                }
            };
            collect_ifs(collect_ifs, &impl->body);

            nir_builder b = nir_builder_create(impl);
            // 1) sink_diamond_shared_stores
            for (auto it = ifs.rbegin(); it != ifs.rend(); ++it) {
                nir_if *nif = *it;
                nir_block *then_blk = nir_if_first_then_block(nif);
                nir_block *else_blk = nir_if_first_else_block(nif);
                if (!then_blk || !else_blk ||
                    then_blk != nir_if_last_then_block(nif) || else_blk != nir_if_last_else_block(nif)) {
                    continue;
                }
                if (exec_list_is_empty(&then_blk->instr_list) || exec_list_is_empty(&else_blk->instr_list)) {
                    continue;
                }
                nir_cf_node *next_cf = nir_cf_node_next(&nif->cf_node);
                if (!next_cf || next_cf->type != nir_cf_node_block) continue;
                nir_block *merge_blk = nir_cf_node_as_block(next_cf);
                if (nir_block_ends_in_jump(then_blk) || nir_block_ends_in_jump(else_blk)) continue;
                bool has_phi = false;
                nir_foreach_phi (phi, merge_blk) { (void)phi; has_phi = true; break; }
                if (has_phi) continue;

                nir_instr *t_last = nir_block_last_instr(then_blk);
                nir_instr *e_last = nir_block_last_instr(else_blk);
                if (!t_last || !e_last ||
                    t_last->type != nir_instr_type_intrinsic ||
                    e_last->type != nir_instr_type_intrinsic) {
                    continue;
                }
                nir_intrinsic_instr *t_st = nir_instr_as_intrinsic(t_last);
                nir_intrinsic_instr *e_st = nir_instr_as_intrinsic(e_last);
                if (!same_store_shared_meta(t_st, e_st)) continue;
                if (!same_addr_expr(same_addr_expr, t_st->src[1].ssa, e_st->src[1].ssa, 0)) continue;

                bool ok = true;
                unsigned t_ro_loads = 0u, e_ro_loads = 0u;
                nir_foreach_instr (ins, then_blk) {
                    if (ins == t_last) break;
                    if (!is_safe_spec_ro_instr(ins)) { ok = false; break; }
                    if (ins->type == nir_instr_type_intrinsic &&
                        nir_instr_as_intrinsic(ins)->intrinsic == nir_intrinsic_load_ssbo) {
                        ++t_ro_loads;
                    }
                    const nir_def *def = nir_instr_def(ins);
                    if (def && def_used_outside_blk(def, then_blk)) { ok = false; break; }
                }
                if (!ok) continue;
                nir_foreach_instr (ins, else_blk) {
                    if (ins == e_last) break;
                    if (!is_safe_spec_ro_instr(ins)) { ok = false; break; }
                    if (ins->type == nir_instr_type_intrinsic &&
                        nir_instr_as_intrinsic(ins)->intrinsic == nir_intrinsic_load_ssbo) {
                        ++e_ro_loads;
                    }
                    const nir_def *def = nir_instr_def(ins);
                    if (def && def_used_outside_blk(def, else_blk)) { ok = false; break; }
                }
                if (!ok || (t_ro_loads + e_ro_loads) == 0u || (t_ro_loads + e_ro_loads) > 2u) continue;

                nir_foreach_instr_safe (ins, then_blk) {
                    if (ins == t_last) break;
                    nir_instr_move(nir_before_cf_node(&nif->cf_node), ins);
                }
                nir_foreach_instr_safe (ins, else_blk) {
                    if (ins == e_last) break;
                    nir_instr_move(nir_before_cf_node(&nif->cf_node), ins);
                }
                b.cursor = nir_before_cf_node(&nif->cf_node);
                nir_def *sel = nir_bcsel(&b, nif->condition.ssa, t_st->src[0].ssa, e_st->src[0].ssa);
                nir_intrinsic_instr *new_st = nir_intrinsic_instr_create(nir, nir_intrinsic_store_shared);
                new_st->num_components = t_st->num_components;
                new_st->src[0] = nir_src_for_ssa(sel);
                new_st->src[1] = nir_src_for_ssa(t_st->src[1].ssa);
                nir_intrinsic_set_base(new_st, nir_intrinsic_base(t_st));
                nir_intrinsic_set_write_mask(new_st, nir_intrinsic_write_mask(t_st));
                nir_intrinsic_set_align_mul(new_st, nir_intrinsic_align_mul(t_st));
                nir_intrinsic_set_align_offset(new_st, nir_intrinsic_align_offset(t_st));
                nir_builder_instr_insert(&b, &new_st->instr);
                nir_cf_node_remove(&nif->cf_node);
                impl_changed = true;
                s36l_cf_progress = true;
            }

            // 2) flatten_nested_ro_if_chains
            for (int pass = 0; pass < 16; ++pass) {
                bool pass_changed = false;
                ifs.clear();
                collect_ifs(collect_ifs, &impl->body);
                for (auto it = ifs.rbegin(); it != ifs.rend(); ++it) {
                    nir_if *outer = *it;
                    if (!empty_else_no_merge_phi(outer)) continue;
                    nir_cf_node *t0 = exec_node_data(nir_cf_node, exec_list_get_head(&outer->then_list), node);
                    if (!t0 || t0->type != nir_cf_node_block) continue;
                    nir_cf_node *t1 = nir_cf_node_next(t0);
                    if (!t1 || t1->type != nir_cf_node_if) continue;
                    nir_cf_node *t2 = nir_cf_node_next(t1);
                    if (!t2 || t2->type != nir_cf_node_block || nir_cf_node_next(t2) != nullptr) continue;
                    nir_block *b0 = nir_cf_node_as_block(t0);
                    nir_if *inner = nir_cf_node_as_if(t1);
                    nir_block *b1 = nir_cf_node_as_block(t2);
                    if (!exec_list_is_empty(&b1->instr_list)) continue;
                    if (!empty_else_no_merge_phi(inner)) continue;

                    unsigned ro_loads = 0u, total_ins = 0u;
                    bool ok = true;
                    nir_foreach_instr (ins, b0) {
                        if (++total_ins > 16u || !is_safe_spec_ro_instr(ins)) { ok = false; break; }
                        if (ins->type == nir_instr_type_intrinsic &&
                            nir_instr_as_intrinsic(ins)->intrinsic == nir_intrinsic_load_ssbo) {
                            ++ro_loads;
                        }
                    }
                    if (!ok || ro_loads == 0u || ro_loads > 2u) continue;

                    nir_foreach_instr_safe (ins, b0) {
                        nir_instr_move(nir_before_cf_node(&outer->cf_node), ins);
                    }
                    b.cursor = nir_before_cf_node(&outer->cf_node);
                    nir_def *comb = nir_iand(&b, outer->condition.ssa, inner->condition.ssa);
                    nir_src_rewrite(&outer->condition, comb);

                    nir_cf_list extracted;
                    nir_cf_extract(&extracted, nir_before_cf_list(&inner->then_list),
                                   nir_after_cf_list(&inner->then_list));
                    nir_cf_reinsert(&extracted, nir_before_cf_node(&inner->cf_node));
                    nir_cf_node_remove(&inner->cf_node);

                    pass_changed = true;
                    impl_changed = true;
                    s36l_cf_progress = true;
                    break;
                }
                if (!pass_changed) break;
            }
            if (impl_changed) {
                nir_progress(true, impl, nir_metadata_none);
            }
        }
        if (s36l_cf_progress) {
            nir_opt_copy_prop(nir);
            nir_opt_cse(nir);
            nir_opt_dce(nir);
        }
    }

    // @minjeg varying +/-Inf clamp (Honor of Kings / smooth bary.f NaN prevention):
    // Adreno smooth interpolation of all-infinite f32 varyings yields canonical NaN, whereas
    // Apple Metal saturates to +/-FLT_MAX (preserving finite values, subnormals, and NaNs).
    static const bool s_clamp_var_inf = []() {
        const char *e = std::getenv("NM_AIR_NO_CLAMP_VARYING_INF");
        return !(e && e[0] != '\\0' && e[0] != '0');
    }();
    if (s_clamp_var_inf && nir->info.stage == MESA_SHADER_VERTEX) {
        nir_foreach_function_impl (impl, nir) {
            bool clamped_any = false;
            nir_builder b = nir_builder_create(impl);
            nir_foreach_block (block, impl) {
                nir_foreach_instr_safe (instr, block) {
                    if (instr->type != nir_instr_type_intrinsic) continue;
                    nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
                    if (intr->intrinsic != nir_intrinsic_store_output) continue;
                    const struct nir_io_semantics sem = nir_intrinsic_io_semantics(intr);
                    if (sem.location < VARYING_SLOT_VAR0) continue;
                    if (nir_alu_type_get_base_type(nir_intrinsic_src_type(intr)) != nir_type_float) continue;
                    nir_def *v = intr->src[0].ssa;
                    if (!v || v->bit_size != 32u) continue;
                    b.cursor = nir_before_instr(instr);
                    nir_def *is_pos = nir_ieq_imm(&b, v, 0x7f800000u);
                    nir_def *is_neg = nir_ieq_imm(&b, v, 0xff800000u);
                    nir_def *clamped = nir_bcsel(
                        &b, is_pos, nir_imm_int(&b, 0x7f7fffffu),
                        nir_bcsel(&b, is_neg, nir_imm_int(&b, 0xff7fffffu), v));
                    nir_src_rewrite(&intr->src[0], clamped);
                    clamped_any = true;
                }
            }
            if (clamped_any) {
                nir_progress(true, impl, nir_metadata_control_flow);
            }
        }
    }

    opt_sink_loop_sfu_into_if(nir);

    // Sink constants, copies, and UBO loads into their consuming basic blocks to shorten live""",
        "ir3_pipeline.cpp 1b42d23 diamond shared-store & nested RO-if flattening + @minjeg varying +/-Inf clamp",
    )

    rep_once(
        IR3_PIPE,
        """                const bool better_spill = v2 && v2->pvtmem_size < v->pvtmem_size;""",
        """                const bool better_spill =
                    v2 && ((v2->pvtmem_size < v->pvtmem_size) ||
                           (v2->pvtmem_size == v->pvtmem_size && v2->pvtmem_size > 0u &&
                            v2->info.size + 64u < v->info.size));""",
        "ir3_pipeline.cpp 1b42d23 equal-spill smaller-code tie-breaker",
    )

    # =========================================================================
    # 4. air_to_nir_cabi.cpp: cache-key rev bump + R7-MTL-01 overflow guards
    # =========================================================================
    rep_once(
        AIR_CABI,
        """constexpr const char *kRevisionAliasRtPre =
    "air-to-nir-v33s31-a750r3-up81-aliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
constexpr const char *kRevisionNoAliasRtPre =
    "air-to-nir-v33s31-a750r3-up81-noaliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
constexpr const char *kRevisionAliasRtNoPre =
    "air-to-nir-v33s31-a750r3-up81-aliasrt-nopreimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
constexpr const char *kRevisionNoAliasRtNoPre =
    "air-to-nir-v33s31-a750r3-up81-noaliasrt-nopreimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";""",
        """constexpr const char *kRevisionAliasRtPre =
    "air-to-nir-v33s36l-a830-ldga1-uclz-varinf-aliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
constexpr const char *kRevisionNoAliasRtPre =
    "air-to-nir-v33s36l-a830-ldga1-uclz-varinf-noaliasrt-preimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
constexpr const char *kRevisionAliasRtNoPre =
    "air-to-nir-v33s36l-a830-ldga1-uclz-varinf-aliasrt-nopreimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";
constexpr const char *kRevisionNoAliasRtNoPre =
    "air-to-nir-v33s36l-a830-ldga1-uclz-varinf-noaliasrt-nopreimm-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d";""",
        "air_to_nir_cabi.cpp bump kRevision* -> v33s36l",
    )

    rep_once(
        AIR_CABI,
        """const char *nm_air_compiler_revision(void) {
    const bool no_alias = alias_rt_disabled();
    const bool no_pre = preamble_consts_disabled();
    if (no_pre) return no_alias ? kRevisionNoAliasRtNoPre : kRevisionAliasRtNoPre;
    return no_alias ? kRevisionNoAliasRtPre : kRevisionAliasRtPre;
}""",
        """const char *nm_air_compiler_revision(void) {
    static const std::string sRevision = []() {
        const bool no_alias = alias_rt_disabled();
        const bool no_pre = preamble_consts_disabled();
        std::string rev = no_pre
            ? (no_alias ? kRevisionNoAliasRtNoPre : kRevisionAliasRtNoPre)
            : (no_alias ? kRevisionNoAliasRtPre : kRevisionAliasRtPre);
        int ldga_mode = 1;
        if (const char *m = std::getenv("TU_IR3_LDG_A_MODE"); m && m[0]) {
            ldga_mode = std::atoi(m);
        } else if (const char *e = std::getenv("NM_A830_LDG_A"); e && e[0]) {
            ldga_mode = std::atoi(e);
        }
        if (ldga_mode == 0) rev += "-noldga";
        else if (ldga_mode == 2) rev += "-ldga2";
        if (const char *e = std::getenv("NM_AIR_RO_SSBO_ISAM"); e && e[0] == '0') {
            rev += "-noroisam";
        }
        if (const char *e = std::getenv("NM_AIR_NO_CLAMP_VARYING_INF"); e && e[0] != '\\0' && e[0] != '0') {
            rev += "-novarinf";
        }
        return rev;
    }();
    return sRevision.c_str();
}""",
        "air_to_nir_cabi.cpp encode LDG_A / RO_SSBO / VARINF flags in nm_air_compiler_revision()",
    )

    rep_once(
        AIR_CABI,
        """    auto dup_raw_array = [](const void *ptr, size_t elem_size, size_t count, bool &oom) -> void * {
        if (!ptr || count == 0) return nullptr;
        void *p = std::malloc(elem_size * count);
        if (!p) {
            oom = true;
            return nullptr;
        }
        std::memcpy(p, ptr, elem_size * count);
        return p;
    };
    auto dup_cstr = [](const char *s, size_t len, bool &oom) -> char * {
        if (!s) return nullptr;
        const size_t n = (len > 0) ? len : std::strlen(s);
        char *p = static_cast<char *>(std::malloc(n + 1));""",
        """    auto dup_raw_array = [](const void *ptr, size_t elem_size, size_t count, bool &oom) -> void * {
        if (!ptr || count == 0) return nullptr;
        if (elem_size != 0 && count > SIZE_MAX / elem_size) {
            oom = true;
            return nullptr;
        }
        const size_t total = elem_size * count;
        void *p = std::malloc(total);
        if (!p) {
            oom = true;
            return nullptr;
        }
        std::memcpy(p, ptr, total);
        return p;
    };
    auto dup_cstr = [](const char *s, size_t len, bool &oom) -> char * {
        if (!s) return nullptr;
        const size_t n = (len > 0) ? len : std::strlen(s);
        if (n == SIZE_MAX) {
            oom = true;
            return nullptr;
        }
        char *p = static_cast<char *>(std::malloc(n + 1));""",
        "air_to_nir_cabi.cpp R7-MTL-01 dup_raw_array multiply-overflow & dup_cstr SIZE_MAX guards",
    )

    # =========================================================================
    # 5. pm4-a740: FoXLinne eceb8e2 NM_MAX_BRANCHSTACK_HW=64 + R7-MTL-03 guard
    # =========================================================================
    rep_once(
        IB_HPP,
        """constexpr uint32_t NM_CS_REFLECT_ROUND_ROBIN    = 1u << 8;

struct PersistentComputeState {""",
        """constexpr uint32_t NM_CS_REFLECT_ROUND_ROBIN    = 1u << 8;

// FoXLinne eceb8e2: ir3_shader_branchstack_hw() is align(MIN2(branchstack, 64), 2) and
// SP_*_CNTL_0.BRANCHSTACK is a 7-bit field, so 64 is valid on A740/A750/A830.
constexpr uint32_t NM_MAX_BRANCHSTACK_HW = 64u;

struct PersistentComputeState {""",
        "pm4-a740/ib_writer.hpp define NM_MAX_BRANCHSTACK_HW = 64u",
    )

    rep_once(
        EMITTER,
        """                if (cs.constlen_vec4s > 512u || cs.full_regs > 63u ||
                    cs.half_regs > 63u || cs.branchstack > 63u) {""",
        """                if (cs.constlen_vec4s > 512u || cs.full_regs > 63u ||
                    cs.half_regs > 63u || cs.branchstack > NM_MAX_BRANCHSTACK_HW) {""",
        "pm4-a740/emitter.cpp eceb8e2 accept compute branchstack 64",
    )

    rep_once(
        IB_CPP,
        """        state.half_regs > 63u || state.branchstack > 63u) {""",
        """        state.half_regs > 63u || state.branchstack > NM_MAX_BRANCHSTACK_HW) {""",
        "pm4-a740/ib_writer.cpp eceb8e2 accept compute pipeline branchstack 64",
    )

    rep_once(
        SYS3D,
        """    if (pl.vs_constlen_vec4s > 512u || pl.fs_constlen_vec4s > 512u ||
        pl.vs_full_regs > 63u || pl.vs_half_regs > 63u || pl.vs_branchstack > 63u ||
        pl.fs_full_regs > 63u || pl.fs_half_regs > 63u || pl.fs_branchstack > 63u ||""",
        """    if (pl.vs_constlen_vec4s > 512u || pl.fs_constlen_vec4s > 512u ||
        pl.vs_full_regs > 63u || pl.vs_half_regs > 63u || pl.vs_branchstack > NM_MAX_BRANCHSTACK_HW ||
        pl.fs_full_regs > 63u || pl.fs_half_regs > 63u || pl.fs_branchstack > NM_MAX_BRANCHSTACK_HW ||""",
        "pm4-a740/sysmem_3d.cpp eceb8e2 accept VS/FS branchstack 64",
    )

    rep_once(
        SYS3D,
        """        if (a.buffer_index >= pl.binding_count || a.offset > 0xFFFu || (a.dst_regid & ~0xFFFu) != 0u) {""",
        """        if (a.buffer_index >= pl.binding_count || a.buffer_index >= 16u || a.offset > 0xFFFu || (a.dst_regid & ~0xFFFu) != 0u) {""",
        "pm4-a740/sysmem_3d.cpp R7-MTL-03 explicit a.buffer_index >= 16u bound check",
    )

    # =========================================================================
    # 6. NativeAdrenoMetalV2.mm: tag bump + PR #115 cache dir + R7-MTL-01 sem
    # =========================================================================
    rep_once(
        MM,
        '#define NM_V2_BUILD_TAG "W51-S36k"',
        '#define NM_V2_BUILD_TAG "W51-S36l"',
        "NativeAdrenoMetalV2.mm bump NM_V2_BUILD_TAG -> W51-S36l",
    )
    rep_once(
        MM,
        'nm_v2_oslog_err("W51S36K-ROT unaligned_shadow_ok r=%u log=%ux%u phys=%ux%u bpr=%zu->%u->%u",',
        'nm_v2_oslog_err("W51S36L-ROT unaligned_shadow_ok r=%u log=%ux%u phys=%ux%u bpr=%zu->%u->%u",',
        "NativeAdrenoMetalV2.mm stamp W51S36L-ROT unaligned log",
    )
    rep_once(
        MM,
        'nm_v2_oslog_err("W51S36K-ROT newTex r=%u log=%ux%u phys=%ux%u bpr=%zu->%u",',
        'nm_v2_oslog_err("W51S36L-ROT newTex r=%u log=%ux%u phys=%ux%u bpr=%zu->%u",',
        "NativeAdrenoMetalV2.mm stamp W51S36L-ROT direct log",
    )

    # PR #115 / #114: On iOS (!TARGET_OS_OSX), prefer sandbox-whitelisted com.apple.metal subtree first.
    rep_once(
        MM,
        """    // 1. Unsandboxed reboot-persistent DARWIN_USER_CACHE_DIR/<subName> first.
    if (darwinCache.length > 0) {
        NSString *topDir = [darwinCache stringByAppendingPathComponent:subName];
        if (tryDir(topDir, nullptr, NO)) return topDir;

        // 2. Sandbox-whitelisted Apple Metal shader cache subtree:
        //    <DARWIN_USER_CACHE_DIR>/<bundleId>/com.apple.metal/<subName>/{libraries,functions}<N>.data(.tmp)
        //    Explicitly granted by Chromium gpu.sb (allow-metal-shader-cache) and macOS app sandboxes.
        if (metalSandboxPrefix && metalSandboxPrefix[0] != '\\0') {
            if (bundleId.length > 0) {
                NSString *bundleMetal = [[[darwinCache stringByAppendingPathComponent:bundleId]
                                          stringByAppendingPathComponent:@"com.apple.metal"]
                                         stringByAppendingPathComponent:subName];
                if (tryDir(bundleMetal, metalSandboxPrefix, YES)) return bundleMetal;
            }
            NSString *rootMetal = [[darwinCache stringByAppendingPathComponent:@"com.apple.metal"]
                                   stringByAppendingPathComponent:subName];
            if (tryDir(rootMetal, metalSandboxPrefix, YES)) return rootMetal;
        }
    }""",
        """    // PR #115 / #114: On iOS/iPadOS prefer sandbox-whitelisted com.apple.metal cache dirs
    // before probing top-level DARWIN_USER_CACHE_DIR to avoid spurious container sandbox denials.
    if (darwinCache.length > 0) {
#if !defined(TARGET_OS_OSX) || !TARGET_OS_OSX
        if (metalSandboxPrefix && metalSandboxPrefix[0] != '\\0') {
            if (bundleId.length > 0) {
                NSString *bundleMetal = [[[darwinCache stringByAppendingPathComponent:bundleId]
                                          stringByAppendingPathComponent:@"com.apple.metal"]
                                         stringByAppendingPathComponent:subName];
                if (tryDir(bundleMetal, metalSandboxPrefix, YES)) return bundleMetal;
            }
            NSString *rootMetal = [[darwinCache stringByAppendingPathComponent:@"com.apple.metal"]
                                   stringByAppendingPathComponent:subName];
            if (tryDir(rootMetal, metalSandboxPrefix, YES)) return rootMetal;
        }
        NSString *topDir = [darwinCache stringByAppendingPathComponent:subName];
        if (tryDir(topDir, nullptr, NO)) return topDir;
#else
        NSString *topDir = [darwinCache stringByAppendingPathComponent:subName];
        if (tryDir(topDir, nullptr, NO)) return topDir;

        if (metalSandboxPrefix && metalSandboxPrefix[0] != '\\0') {
            if (bundleId.length > 0) {
                NSString *bundleMetal = [[[darwinCache stringByAppendingPathComponent:bundleId]
                                          stringByAppendingPathComponent:@"com.apple.metal"]
                                         stringByAppendingPathComponent:subName];
                if (tryDir(bundleMetal, metalSandboxPrefix, YES)) return bundleMetal;
            }
            NSString *rootMetal = [[darwinCache stringByAppendingPathComponent:@"com.apple.metal"]
                                   stringByAppendingPathComponent:subName];
            if (tryDir(rootMetal, metalSandboxPrefix, YES)) return rootMetal;
        }
#endif
    }""",
        "NativeAdrenoMetalV2.mm PR #115/#114 iOS com.apple.metal cache dir preference",
    )

    # R7-MTL-01: Bounded AIR->NIR->IR3 compile semaphore (never held across _airInFlightMu
    # and never blocking _airInFlight waiter threads).
    rep_once(
        MM,
        """static void nm_v2_dispatch_async_compile(dispatch_block_t block) {
    if (!block) return;
    dispatch_async(nm_v2_async_compile_queue(), [block copy]);
}""",
        """static dispatch_semaphore_t nm_v2_compile_sem(void) {
    static dispatch_semaphore_t sCompileSem = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        long maxConc = 4;
        const char *env = getenv("NATIVE_METAL_MAX_CONCURRENT_COMPILES");
        if (env && env[0] != '\\0') {
            const long v = strtol(env, nullptr, 10);
            if (v >= 1 && v <= 8) maxConc = v;
        }
        sCompileSem = dispatch_semaphore_create(maxConc);
    });
    return sCompileSem;
}

struct NMV2CompileSemGuard {
    dispatch_semaphore_t sem = nil;
    NMV2CompileSemGuard() {
        sem = nm_v2_compile_sem();
        if (sem) dispatch_semaphore_wait(sem, DISPATCH_TIME_FOREVER);
    }
    ~NMV2CompileSemGuard() {
        if (sem) dispatch_semaphore_signal(sem);
    }
    NMV2CompileSemGuard(const NMV2CompileSemGuard &) = delete;
    NMV2CompileSemGuard &operator=(const NMV2CompileSemGuard &) = delete;
};

static void nm_v2_dispatch_async_compile(dispatch_block_t block) {
    if (!block) return;
    dispatch_async(nm_v2_async_compile_queue(), [block copy]);
}""",
        "NativeAdrenoMetalV2.mm R7-MTL-01 define bounded compile concurrency semaphore + RAII guard",
    )

    rep_once(
        MM,
        """                } else {
                    std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
                    if (comp) {
                        ast = nm_air_compile(comp.get(), &req, &compiled);
                        [st _releaseAirCompiler:std::move(comp)];
                    } else {
                        ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
                    }""",
        """                } else {
                    {
                        NMV2CompileSemGuard semGuard;
                        std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
                        if (comp) {
                            ast = nm_air_compile(comp.get(), &req, &compiled);
                            [st _releaseAirCompiler:std::move(comp)];
                        } else {
                            ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
                        }
                    }""",
        "NativeAdrenoMetalV2.mm R7-MTL-01 guard cached non-waiter nm_air_compile with sCompileSem",
    )

    rep_once(
        MM,
        """            std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
            if (comp) {
                ast = nm_air_compile(comp.get(), &req, &compiled);
                [st _releaseAirCompiler:std::move(comp)];
            } else {
                ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
            }""",
        """            {
                NMV2CompileSemGuard semGuard;
                std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
                if (comp) {
                    ast = nm_air_compile(comp.get(), &req, &compiled);
                    [st _releaseAirCompiler:std::move(comp)];
                } else {
                    ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
                }
            }""",
        "NativeAdrenoMetalV2.mm R7-MTL-01 guard non-cached nm_air_compile with sCompileSem",
    )

    # Data-driven one-shot telemetry if any iPadOS caller explicitly attaches a memoryless color target
    rep_once(
        MM,
        """        if (attStore == MTLStoreActionUnknown) {
            cStore = (tex->_descPodValid && tex->_cachedStorageMode == MTLStorageModeMemoryless)
                ? NM_STORE_ACTION_DONT_CARE
                : NM_STORE_ACTION_STORE;
        }""",
        """        if (tex->_descPodValid && tex->_cachedStorageMode == MTLStorageModeMemoryless) {
            static std::atomic<uint32_t> sMemlessColorSeen{0u};
            if (sMemlessColorSeen.fetch_add(1u, std::memory_order_relaxed) == 0u) {
                nm_v2_oslog_err("W51S36L-MEMLESS color slot=%u fmt=%u %ux%u load=%lu store=%lu",
                                (unsigned)i, (unsigned)tex->_nmPixelFormat,
                                (unsigned)tex->_desc.width, (unsigned)tex->_desc.height,
                                (unsigned long)att.loadAction, (unsigned long)attStore);
            }
        }
        if (attStore == MTLStoreActionUnknown) {
            cStore = (tex->_descPodValid && tex->_cachedStorageMode == MTLStorageModeMemoryless)
                ? NM_STORE_ACTION_DONT_CARE
                : NM_STORE_ACTION_STORE;
        }""",
        "NativeAdrenoMetalV2.mm W51S36L-MEMLESS 1-shot color attachment telemetry",
    )


def build_ios_bundle() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    assert RUST_LIB.is_file(), f"Missing {RUST_LIB}"
    assert (S36B_OUT / "air_obj").is_dir(), f"Missing {S36B_OUT / 'air_obj'}"

    # 1. Rebuild Mesa 26.2 static libs via ninja
    ninja_bin = shutil.which("ninja") or str(BASE / "meson-venv/bin/ninja")
    if not pathlib.Path(ninja_bin).exists():
        for cand in ("/opt/homebrew/bin/ninja", "/usr/local/bin/ninja"):
            if pathlib.Path(cand).exists():
                ninja_bin = cand
                break
    mesa_targets = [
        "src/freedreno/ir3/libfreedreno_ir3.a",
        "src/freedreno/isa/libir3encode.a",
        "src/freedreno/isa/libir3decode.a",
        "src/freedreno/common/libfreedreno_common.a",
        "src/compiler/nir/libnir.a",
        "src/compiler/isaspec/libisaspec.a",
        "src/compiler/libcompiler.a",
        "src/util/libmesa_util.a",
        "src/c11/impl/libmesa_util_c11.a",
        "src/util/libmesa_util_simd.a",
        "src/util/blake3/libblake3.a",
    ]
    subprocess.run([ninja_bin, "-C", str(MESA_BLD), *mesa_targets], check=True)
    print("[PASS] Rebuilt Mesa 26.2 static libs via ninja", flush=True)

    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    clangxx = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "clang++"], text=True).strip()
    strip_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "strip"], text=True).strip()
    ar_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "ar"], text=True).strip()
    common_flags = [
        "-target", "arm64-apple-ios17.0", "-isysroot", sdk,
        "-miphoneos-version-min=17.0", "-O2", "-DNDEBUG", "-fstack-protector-strong",
    ]

    # 2. Rebuild libair_to_nir_arm64.a (recompiling air_cache.cpp, ir3_pipeline.cpp, air_to_nir_cabi.cpp)
    air_obj_dir = OUT / "air_obj"
    if air_obj_dir.exists():
        shutil.rmtree(air_obj_dir)
    shutil.copytree(S36B_OUT / "air_obj", air_obj_dir)
    air_incs = [
        "-I", str(ROOT / "cpp/air-to-nir/include"),
        "-I", str(ROOT / "cpp/air-to-nir/src"),
        "-I", str(ROOT / "schema/include"),
        "-isystem", str(MESA_SRC / "include"),
        "-isystem", str(MESA_SRC / "src"),
        "-isystem", str(MESA_SRC / "src/compiler"),
        "-isystem", str(MESA_SRC / "src/compiler/nir"),
        "-isystem", str(MESA_SRC / "src/freedreno"),
        "-isystem", str(MESA_SRC / "src/freedreno/ir3"),
        "-isystem", str(MESA_SRC / "src/freedreno/common"),
        "-isystem", str(MESA_SRC / "src/util"),
        "-isystem", str(MESA_BLD / "src"),
        "-isystem", str(MESA_BLD / "src/compiler"),
        "-isystem", str(MESA_BLD / "src/compiler/nir"),
        "-isystem", str(MESA_BLD / "src/freedreno/ir3"),
        "-isystem", str(MESA_BLD / "src/freedreno/isa"),
        "-isystem", str(MESA_BLD / "src/util"),
    ]
    for src_p, obj_name in [
        (AIR_CACHE, "air_cache.o"),
        (IR3_PIPE, "ir3_pipeline.o"),
        (AIR_CABI, "air_to_nir_cabi.o"),
    ]:
        target_o = air_obj_dir / obj_name
        subprocess.run([
            clangxx, *common_flags, "-std=c++20",
            "-DHAVE_FUNC_ATTRIBUTE_PACKED=1", "-DNM_AIR_HAS_MESA=1",
            *air_incs, "-c", str(src_p), "-o", str(target_o),
        ], check=True)
        print(f"[PASS] Recompiled air-to-nir/{src_p.name} -> {target_o.name}", flush=True)
    air_lib = OUT / "libair_to_nir_arm64.a"
    if air_lib.exists():
        air_lib.unlink()
    subprocess.run([ar_bin, "rcs", str(air_lib), *map(str, sorted(air_obj_dir.glob("*.o")))], check=True)
    print(f"[PASS] Rebuilt {air_lib} ({air_lib.stat().st_size} B)", flush=True)

    # 3. Rebuild ALL 6 pm4-a740 TUs -> libpm4_a740_arm64.a
    pm4_obj_dir = OUT / "pm4_obj"
    if pm4_obj_dir.exists():
        shutil.rmtree(pm4_obj_dir)
    pm4_obj_dir.mkdir(parents=True)
    pm4_incs = [
        "-I", str(ROOT / "cpp/pm4-a740/include"),
        "-I", str(ROOT / "cpp/pm4-a740/src"),
        "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
        "-I", str(ROOT / "schema/include"),
    ]
    pm4_srcs = sorted((ROOT / "cpp/pm4-a740/src").glob("*.cpp"))
    assert len(pm4_srcs) == 6, f"Expected 6 pm4-a740 TUs, got {[p.name for p in pm4_srcs]}"
    for src_p in pm4_srcs:
        target_o = pm4_obj_dir / (src_p.stem + ".o")
        subprocess.run([
            clangxx, *common_flags, "-std=c++20", *pm4_incs,
            "-c", str(src_p), "-o", str(target_o),
        ], check=True)
        print(f"[PASS] Compiled pm4-a740/{src_p.name} -> {target_o.name}", flush=True)
    pm4_lib = OUT / "libpm4_a740_arm64.a"
    if pm4_lib.exists():
        pm4_lib.unlink()
    subprocess.run([ar_bin, "rcs", str(pm4_lib), *map(str, sorted(pm4_obj_dir.glob("*.o")))], check=True)

    # 4. Compile NativeAdrenoMetalV2.mm
    mm_obj = OUT / "NativeAdrenoMetalV2_arm64.o"
    subprocess.run([
        clangxx, *common_flags, "-fobjc-arc", "-std=c++20",
        "-Wall", "-Wextra", "-Wno-missing-field-initializers", "-Wno-deprecated-declarations",
        "-DNATIVE_METAL_IOKIT_DLOPEN=1",
        "-I", str(ROOT / "objc/NativeAdrenoMetalV2"),
        "-I", str(ROOT / "cpp/pm4-a740/include"),
        "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
        "-I", str(ROOT / "cpp/air-to-nir/include"),
        "-I", str(ROOT / "schema/include"),
        "-I", str(ROOT / "rust/metal-plan/include"),
        "-c", str(MM), "-o", str(mm_obj),
    ], check=True)
    print(f"[PASS] Compiled {mm_obj} ({mm_obj.stat().st_size} B)", flush=True)

    # 5. Link + NO_IOKIT_LINK + strip -x + 4K codesign
    mesa_libs = [str(MESA_BLD / t) for t in mesa_targets]
    for ml in mesa_libs:
        assert pathlib.Path(ml).is_file(), f"Missing Mesa lib: {ml}"

    bundle_dir = OUT / "NativeAdrenoMetalV2_w51s36l.bundle"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True)
    bundle_bin = bundle_dir / "NativeAdrenoMetalV2"

    subprocess.run([
        clangxx, *common_flags[:5], "-bundle", "-Wl,-dead_strip",
        "-o", str(bundle_bin),
        str(mm_obj), str(RUST_LIB), str(pm4_lib), str(air_lib), *mesa_libs,
        "-framework", "Foundation", "-framework", "Metal",
        "-framework", "IOSurface", "-framework", "CoreFoundation", "-lz",
    ], check=True)
    otool_out = subprocess.check_output(["otool", "-L", str(bundle_bin)], text=True)
    assert "IOKit" not in otool_out, f"Unexpected IOKit link: {otool_out}"
    subprocess.run([strip_bin, "-x", str(bundle_bin)], check=True)
    shutil.copyfile(INFO_PLIST, bundle_dir / "Info.plist")
    subprocess.run([
        "codesign", "--force", "--sign", "-", "--pagesize", "4096",
        "--identifier", "org.blu-sharky.NativeAdrenoMetalV2",
        str(bundle_dir),
    ], check=True)
    subprocess.run(["codesign", "--verify", "--strict", str(bundle_dir)], check=True)
    cs_out = subprocess.check_output(["codesign", "-dvvv", str(bundle_dir)], stderr=subprocess.STDOUT, text=True)
    cdhash = re.search(r"CDHash=([0-9a-f]{40})", cs_out).group(1)
    raw_bin = bundle_bin.read_bytes()
    sha = hashlib.sha256(raw_bin).hexdigest()

    assert b"/usr/lib/libLLVM.dylib" in raw_bin, "Missing /usr/lib/libLLVM.dylib!"
    assert b"W51S36L-ROT" in raw_bin, "Missing W51S36L-ROT build tag anchor!"
    assert b"air-to-nir-v33s36l-a830-ldga1-uclz-varinf" in raw_bin, "Missing v33s36l revision tag!"
    assert b"W51S36L-MEMLESS" in raw_bin, "Missing W51S36L-MEMLESS telemetry anchor!"
    for forbidden in [b"W51S36F-ROTVIEW", b"W51S36H-SURFDIM", b"W51S36J-"]:
        assert forbidden not in raw_bin, f"Unexpected probe spam survived in binary: {forbidden!r}"

    summary = {
        "stage": "W51-S36l-Goal13-Sprint13_0-MesaUclzLdga-Air1b42d23-VarInf-Branchstack64-PR115-CompileSem",
        "size": len(raw_bin),
        "sha256": sha,
        "cdhash": cdhash,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("W51S36L_SUMMARY:", json.dumps(summary), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch-only", action="store_true", help="Apply patches only (for host tests)")
    ap.add_argument(
        "--s36k-script",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().with_name("build_w51s36k_mac.py"),
        help="Path to build_w51s36k_mac.py",
    )
    args = ap.parse_args()
    backup_and_restore_base(args.s36k_script)
    apply_s36l_patches()
    if not args.patch_only:
        build_ios_bundle()


if __name__ == "__main__":
    main()
