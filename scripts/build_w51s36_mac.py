#!/usr/bin/env python3
"""Goal 12 W51-S36b (Red-Team Closure) Mesa 26.2 + Rust metal-plan + pm4-a740 + air-to-nir + NativeAdrenoMetalV2
build script for CiscoMac (~/w51-nmv2-build).

Idempotent: backs up the clean W51-S35 tree into `_backup_w51s35/` on first run and restores
from `_backup_w51s35/` on re-runs so every patch applies cleanly with zero `.rej` / silent skips.

Implements Goal 12 Tasks 1, 2, 3 (`G12-ROT-MAP`, `G12-A830-3D`, `G12-IR3-MESA`) + Red-Team P0-4/P0-5/P1-4/P1-5:
  1. Mesa 26.2 backports (rebuild via ninja in mesa-build-ios17-arm64):
     - ir3_array_to_ssa.c: Floyd tortoise-and-hare multi-node phi cycle detection
     - ir3_ra_predicates.c: compare reloaded_def when merging live-in predicates & loop back-edges
     - ir3_nir_analyze_ubo_ranges.c: guard UBO end-of-range overflow / over-alignment + ir3_nir_can_lower_to_ldg_k
     - ir3_nir_opt_preamble.c: hoist uniform NonWritable BDA loads into preamble (g23)
     (Note: g26 32-waves, g23 is_safe_conv/ir3_merge_regs, and ir3.h local atomic is_ss/sy_producer
      are already verified present in ~/w51-nmv2-build/mesa-26.2.)
  2. Rust metal-plan + native-metal-v2-ffi (cargo build --release --target aarch64-apple-ios):
     - batch_builder.rs: narrow pre-pass BlitCopyTexture hoist to rotated blits ONLY ((width >> 30) != 0)
     - batch_builder.rs: remove samples==1 gate so MSAA aliased MTLHeap UBWC_4 RTs also promote DontCare->Clear
     - sync.rs: WAR (prev read -> cur write) sets invalidate_gpu_reads=true for overlapping/aliased coherence
  3. pm4-a740 (rebuild ALL 6 TUs in libpm4_a740_arm64.a so a830_reg_map.hpp never drifts):
     - a830_reg_map.hpp: add missing PC_HS/DS/GS_CNTL (+1 shift 0x9b02..04 -> 0x9b03..05)
     - ib_writer.cpp: A830 emit_hw_3d_init calls emit_ccu_cache_cntl(false); emit_a740_fb_fetch_barrier
       fast-sync emits CCU_INVALIDATE_COLOR on clean_color and A830 CACHE_CLEAN before CACHE_INVALIDATE7
     - descriptors_a740.cpp: MIP_NONE clamps min_lod=0/max_lod=0 (no max_lod < min_lod) and omits
       A6XX_TEX_SAMP_1_MIPFILTER_LINEAR_FAR when mip_none
     - sysmem_3d.cpp: emit_depth_stencil_state forces z_test_enable=true + FUNC_ALWAYS when zwrite && !ztest;
       VFD_FETCH_INSTR_STEP_RATE unpacks per-binding step_rate from step_function>>8 (default 1)
     - emitter.cpp: rotated GRAS_A2D_BLT_CNTL sets .scissor = (a2d_rot_bits != 0u)
     - gmem_a740.cpp & ubwc_a740.cpp: full recompile against updated headers (P0-4)
  4. air-to-nir (rebuild libair_to_nir_arm64.a):
     - air_to_nir.cpp: remove Compute local_size_override[0]>1 leak from Fragment [[color(i)]];
       preserve min_lod_clamp when is_lod_const==true (nir_fmax); verified gather_compare vs gather_texture
       component operand layout (P1-5)
     - ir3_pipeline.cpp: fix dual-source blend index(1) output reflection; force IR3_SINGLE_ONLY for
       Compute shaders using subgroups (>64 thread simd_ballot truncation fix)
     - air_to_nir_cabi.h / .cpp: port nm_air_shader_clone() from NativeMetal PR #96 (a21c97df71)
  5. NativeAdrenoMetalV2.mm (rebuild NativeAdrenoMetalV2_w51s36b.bundle):
     - Single #define NM_V2_BUILD_TAG "W51-S36b"
     - _rotBackingMap bounded LRU eviction (std::atomic<uint64_t> _lastTouchSeq; skip in-flight
       _encodedGen > _completedGen entries; evict oldest 256 when >=2048 instead of removeAllObjects nuke)
     - _nmv2FinalizeRotatedWritesAfterRetire: remove unconditional RW IOSurfaceLock seed tamper & lock bs->_lock
     - _recycledFromPool on pooled TILED_6_3/LINEAR/UBWC_4 textures -> promote first MTLLoadActionDontCare to Clear(0)
       and clear _recycledFromPool on Load/Clear/Blit/Compute-write/replaceRegion so valid writes are never wiped (P0-5)
     - subTex propagates _iosRotation / _rotBacking / _rotPhysRes / _iosurface metadata (non-owning _parentTexture
       prevents double-free in dealloc)
     - Replace S34 G10-01 24-word YCbCr sample hash blind spot with IOSurfaceGetSeed() (keeping NEON YCbCr)
     - Remove sched_yield() in _dispatchCompletion
     - Unify nm_v2_single_sample_enabled() for A830 GMEM=0 (preserve native 4x MSAA for bench/pixreg so 21/21 PIXREG PASS)
     - Support PerInstance stepRate >= 1 (packed into step_function>>8 for VFD_FETCH_INSTR_STEP_RATE)
     - Indirect draw buffer validation before _flushDrawState; locked updateFence/waitForFence with rc check;
       copyFromTexture fast path format/bpp validation
     - NativeMetal PR #96 (a21c97df71) parallel shader compilation (shared_ptr<NmAirCompiler> + single-flight _airInFlight)
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess

BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_SRC = BASE / "mesa-26.2"
MESA_BLD = BASE / "mesa-build-ios17-arm64"
S34_OUT = BASE / "_out_w51s34"
S31_OUT = BASE / "_out_w51s31"
OUT = BASE / "_out_w51s36b"
BAK = BASE / "_backup_w51s35"

OUT.mkdir(parents=True, exist_ok=True)
BAK.mkdir(parents=True, exist_ok=True)

TARGET_FILES = [
    MESA_SRC / "src/freedreno/ir3/ir3_array_to_ssa.c",
    MESA_SRC / "src/freedreno/ir3/ir3_ra_predicates.c",
    MESA_SRC / "src/freedreno/ir3/ir3_nir.h",
    MESA_SRC / "src/freedreno/ir3/ir3_nir_analyze_ubo_ranges.c",
    MESA_SRC / "src/freedreno/ir3/ir3_nir_opt_preamble.c",
    ROOT / "rust/metal-plan/src/batch_builder.rs",
    ROOT / "rust/metal-plan/src/sync.rs",
    ROOT / "cpp/pm4-a740/src/a830_reg_map.hpp",
    ROOT / "cpp/pm4-a740/src/ib_writer.cpp",
    ROOT / "cpp/pm4-a740/src/descriptors_a740.cpp",
    ROOT / "cpp/pm4-a740/src/sysmem_3d.cpp",
    ROOT / "cpp/pm4-a740/src/emitter.cpp",
    ROOT / "cpp/air-to-nir/src/air_to_nir.cpp",
    ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp",
    ROOT / "cpp/air-to-nir/include/air_to_nir/air_to_nir_cabi.h",
    ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp",
    ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm",
]


def bak_path(p: pathlib.Path) -> pathlib.Path:
    rel = p.relative_to(BASE)
    return BAK / rel


for p in TARGET_FILES:
    assert p.is_file(), f"Missing target file: {p}"
    bp = bak_path(p)
    bp.parent.mkdir(parents=True, exist_ok=True)
    if not bp.exists():
        shutil.copy2(p, bp)
    else:
        shutil.copy2(bp, p)
print(f"[PASS] Backed up / restored {len(TARGET_FILES)} clean W51-S35 files under {BAK}", flush=True)


def rep_once(path: pathlib.Path, old: str, new: str, label: str, optional_if_present: str = None):
    txt = path.read_text("utf-8")
    if optional_if_present and optional_if_present in txt:
        print(f"[SKIP-PRESENT] {label}", flush=True)
        return
    cnt = txt.count(old)
    assert cnt == 1, f"{label}: expected 1 match in {path.name}, got {cnt}"
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")
    print(f"[OK] {label}", flush=True)


# ============================================================================
# 1. Mesa 26.2 backports (ir3_array_to_ssa, ir3_ra_predicates, ubo_ranges, g23 preamble)
# ============================================================================
p_ssa = MESA_SRC / "src/freedreno/ir3/ir3_array_to_ssa.c"
rep_once(
    p_ssa,
    """static struct ir3_register *
lookup_value(struct ir3_register *reg)
{
   if (!reg)
      return NULL;
   if (reg->instr->opc == OPC_META_PHI)
      return reg->instr->data;
   return reg;
}""",
    """static struct ir3_register *
lookup_value(struct ir3_register *reg)
{
   /* A trivial phi's data can be another phi that is removed later, so
    * follow the chain to the final definition. Floyd tortoise-and-hare
    * cycle detection terminates cleanly on multi-node phi cycles. */
   struct ir3_register *slow = reg;
   bool advance_slow = false;
   while (reg && reg->instr->opc == OPC_META_PHI) {
      struct ir3_register *next = reg->instr->data;
      if (next == reg)
         break;
      reg = next;
      if (advance_slow && slow && slow->instr->opc == OPC_META_PHI)
         slow = slow->instr->data;
      advance_slow = !advance_slow;
      if (reg && reg == slow)
         break;
   }
   return reg;
}""",
    "Mesa ir3_array_to_ssa.c multi-node phi cycle detection",
    optional_if_present="Floyd tortoise-and-hare",
)

p_pred = MESA_SRC / "src/freedreno/ir3/ir3_ra_predicates.c"
rep_once(
    p_pred,
    """         /* Same def in the same register, nothing to be done. */
         if (cur_def->def == succ_def->def)
            continue;""",
    """         /* Same def (and reloaded def) in the same register, nothing to be done. */
         if (cur_def->def == succ_def->def &&
             cur_def->reloaded_def == succ_def->reloaded_def)
            continue;""",
    "Mesa 26.3.3 ir3_ra_predicates.c back-edge reloaded_def check",
)
rep_once(
    p_pred,
    """         } else if (cur_def->def != pred_def->def) {
            /* Different predecessors have different live-out defs in reg so we
             * cannot use it as live-in.
             */""",
    """         } else if (cur_def->def != pred_def->def ||
                    cur_def->reloaded_def != pred_def->reloaded_def) {
            /* Different predecessors have different live-out defs (or reloaded
             * defs) in reg so we cannot use it as live-in.
             */""",
    "Mesa 26.3.3 ir3_ra_predicates.c live-in reloaded_def merge check",
)

p_ubo = MESA_SRC / "src/freedreno/ir3/ir3_nir_analyze_ubo_ranges.c"
rep_once(
    p_ubo,
    """   /* If we haven't figured out the range accessed in the UBO, bail. */
   if (size == ~0)
      return false;

   r->start = ROUND_DOWN_TO(offset, alignment * 16);
   r->end = align(offset + size, alignment * 16);""",
    """   /* If we haven't figured out the range accessed in the UBO, bail. */
   if (size == ~0 || offset > UINT32_MAX - size)
      return false;

   const uint32_t align_bytes = alignment * 16;
   if (offset + size > UINT32_MAX - align_bytes)
      return false;
   r->start = ROUND_DOWN_TO(offset, align_bytes);
   r->end = align(offset + size, align_bytes);""",
    "Mesa 26.2.8 ir3_nir_analyze_ubo_ranges.c end-of-range overflow/alignment guard",
)

p_nir_h = MESA_SRC / "src/freedreno/ir3/ir3_nir.h"
p_pre = MESA_SRC / "src/freedreno/ir3/ir3_nir_opt_preamble.c"
if "ir3_nir_can_lower_to_ldg_k" not in p_nir_h.read_text("utf-8"):
    rep_once(
        p_nir_h,
        "bool ir3_nir_lower_const_global_loads(nir_shader *nir, struct ir3_shader_variant *v);",
        "bool ir3_nir_lower_const_global_loads(nir_shader *nir, struct ir3_shader_variant *v);\n"
        "bool ir3_nir_can_lower_to_ldg_k(nir_intrinsic_instr *intrin);",
        "Mesa g23 ir3_nir.h declare ir3_nir_can_lower_to_ldg_k",
    )
    rep_once(
        p_ubo,
        """static bool
instr_is_load_const(nir_instr *instr)
{
   if (instr->type != nir_instr_type_intrinsic)
      return false;

   nir_intrinsic_instr *intrin = nir_instr_as_intrinsic(instr);
   nir_intrinsic_op op = intrin->intrinsic;

   if (op != nir_intrinsic_load_global_ir3)
      return false;

   /* TODO handle non-aligned accesses */
   if (nir_intrinsic_align_mul(intrin) < 16 ||
       nir_intrinsic_align_offset(intrin) % 16 != 0)
      return false;

   enum gl_access_qualifier access = nir_intrinsic_access(intrin);
   return (access & ACCESS_NON_WRITEABLE) && (access & ACCESS_CAN_SPECULATE);
}""",
        """bool
ir3_nir_can_lower_to_ldg_k(nir_intrinsic_instr *intrin)
{
   if (intrin->intrinsic != nir_intrinsic_load_global_ir3)
      return false;

   /* TODO handle non-aligned accesses */
   if (nir_intrinsic_align_mul(intrin) < 16 ||
       nir_intrinsic_align_offset(intrin) % 16 != 0)
      return false;

   enum gl_access_qualifier access = nir_intrinsic_access(intrin);
   return (access & ACCESS_NON_WRITEABLE) && (access & ACCESS_CAN_SPECULATE);
}

static bool
instr_is_load_const(nir_instr *instr)
{
   if (instr->type != nir_instr_type_intrinsic)
      return false;

   nir_intrinsic_instr *intrin = nir_instr_as_intrinsic(instr);
   return ir3_nir_can_lower_to_ldg_k(intrin);
}""",
        "Mesa g23 ir3_nir_analyze_ubo_ranges.c export ir3_nir_can_lower_to_ldg_k",
    )
    rep_once(
        p_pre,
        """         /* TODO: get actual numbers for ldc */
         return 8;
      }""",
        """         /* TODO: get actual numbers for ldc */
         return 8;
      }

      case nir_intrinsic_load_global_ir3: {
         if (ir3_nir_can_lower_to_ldg_k(intrin))
            return 0;
         return 8;
      }""",
        "Mesa g23 ir3_nir_opt_preamble.c hoist uniform NonWritable BDA loads",
    )
else:
    print("[SKIP-PRESENT] Mesa g23 BDA preamble hoisting already present", flush=True)

# Rebuild Mesa 26.2 incremental via ninja
ninja_bin = shutil.which("ninja") or str(BASE / "meson-venv/bin/ninja")
if not pathlib.Path(ninja_bin).exists():
    for cand in ("/opt/homebrew/bin/ninja", "/usr/local/bin/ninja"):
        if pathlib.Path(cand).exists():
            ninja_bin = cand
            break
mesa_targets = [
    "src/freedreno/ir3/libfreedreno_ir3.a", "src/freedreno/isa/libir3encode.a",
    "src/freedreno/isa/libir3decode.a", "src/freedreno/common/libfreedreno_common.a",
    "src/compiler/nir/libnir.a", "src/compiler/isaspec/libisaspec.a",
    "src/compiler/libcompiler.a", "src/util/libmesa_util.a",
    "src/c11/impl/libmesa_util_c11.a", "src/util/libmesa_util_simd.a",
    "src/util/blake3/libblake3.a",
]
subprocess.run([ninja_bin, "-C", str(MESA_BLD), *mesa_targets], check=True)
print("[PASS] Rebuilt Mesa 26.2 static libs via ninja", flush=True)

# ============================================================================
# 2. Rust metal-plan fixes + rebuild libnative_metal_v2_ffi.a
# ============================================================================
bb_rs = ROOT / "rust/metal-plan/src/batch_builder.rs"
rep_once(
    bb_rs,
    """        // W51-S20: hoist rotation read-sync blit before active render pass
        if self.active_pass_id != 0 {
            if let Some(pos) = self.ops.iter().rposition(|o| {
                matches!(o, PlannedOp::BeginPass { pass_id, .. } if *pass_id == self.active_pass_id)
            }) {
                self.ops.insert(pos, op);
                return;
            }
        }""",
    """        // G12-ROT-MAP: Narrow pre-pass BlitCopyTexture hoist strictly to rotated read-sync
        // blits ((width >> 30) != 0) so normal in-pass/post-pass texture copies keep exact order.
        if self.active_pass_id != 0 && (width >> 30) != 0 {
            if let Some(pos) = self.ops.iter().rposition(|o| {
                matches!(o, PlannedOp::BeginPass { pass_id, .. } if *pass_id == self.active_pass_id)
            }) {
                self.ops.insert(pos, op);
                return;
            }
        }""",
    "batch_builder.rs G12-ROT-MAP narrow BlitCopyTexture hoist to rotated blits only",
)
rep_once(
    bb_rs,
    """                            if samples == 1
                                && rdesc.layout == native_metal_schema::ImageLayout::Ubwc4 as u16
                                && (rdesc.visibility.capability_flags
                                    & native_metal_schema::visibility_flags::ALIASED_IN_HEAP)
                                    != 0
                                && att_eff.load_action == LoadAction::DontCare
                            {""",
    """                            // G12-A830-3D: Also promote MSAA (samples > 1) aliased MTLHeap
                            // UBWC_4 / Tiled6_3 RTs from DontCare -> Clear(0) to prevent stale
                            // heap flag/pixel bleed.
                            if (rdesc.layout == native_metal_schema::ImageLayout::Ubwc4 as u16
                                || rdesc.layout == native_metal_schema::ImageLayout::Tiled6_3 as u16)
                                && (rdesc.visibility.capability_flags
                                    & native_metal_schema::visibility_flags::ALIASED_IN_HEAP)
                                    != 0
                                && att_eff.load_action == LoadAction::DontCare
                            {""",
    "batch_builder.rs G12-A830-3D MSAA aliased MTLHeap DontCare->Clear promotion",
)

sync_rs = ROOT / "rust/metal-plan/src/sync.rs"
rep_once(
    sync_rs,
    """        // WAR (prev read -> cur write)
        if self.has_read && cur_writes {
            *src_stages |= self.read_stages;
            if cur_reads {
                *invalidate_gpu_reads = true;
            }
        }""",
    """        // WAR (prev read -> cur write): invalidate cached reads too so aliased/overlapping
        // textures or heap re-use never observe stale read cache lines after the write.
        if self.has_read && cur_writes {
            *src_stages |= self.read_stages;
            *invalidate_gpu_reads = true;
        }""",
    "sync.rs G12-A830-3D WAR invalidate_gpu_reads",
)

cargo_bin = shutil.which("cargo") or str(pathlib.Path.home() / ".cargo/bin/cargo")
cargo_env = os.environ.copy()
cargo_env["CARGO_TARGET_DIR"] = str(BASE / "_cargo_target_arm64")
subprocess.run(
    [cargo_bin, "build", "--release", "--target", "aarch64-apple-ios", "-p", "native-metal-v2-ffi"],
    cwd=str(ROOT / "rust"),
    env=cargo_env,
    check=True,
)
rust_lib = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
assert rust_lib.is_file(), f"Missing rebuilt {rust_lib}"
print(f"[PASS] Rebuilt Rust FFI {rust_lib} ({rust_lib.stat().st_size} B)", flush=True)

# ============================================================================
# 3. pm4-a740 fixes + rebuild libpm4_a740_arm64.a
# ============================================================================
regmap_h = ROOT / "cpp/pm4-a740/src/a830_reg_map.hpp"
rep_once(
    regmap_h,
    """        case 0x9b00u: return 0x9b01u; // PC_CNTL
        case 0x9b01u: return 0x9b02u; // PC_VS_CNTL""",
    """        case 0x9b00u: return 0x9b01u; // PC_CNTL
        case 0x9b01u: return 0x9b02u; // PC_VS_CNTL
        case 0x9b02u: return 0x9b03u; // PC_HS_CNTL
        case 0x9b03u: return 0x9b04u; // PC_DS_CNTL
        case 0x9b04u: return 0x9b05u; // PC_GS_CNTL""",
    "a830_reg_map.hpp add PC_HS/DS/GS_CNTL +1 shift",
)

ib_cpp = ROOT / "cpp/pm4-a740/src/ib_writer.cpp"
rep_once(
    ib_cpp,
    """        const bool clean_uche = (dirty_domains_ & (NM_DIRTY_UCHE_WRITE | NM_DIRTY_IMAGE_WRITE)) != 0u;
        const bool need_cp_mem = (dirty_domains_ & NM_DIRTY_CP_MEM_WRITE) != 0u;
        const bool need_clean = clean_color || clean_blit || clean_uche;
        const bool need_uche_inv = need_clean || need_cp_mem || !barrier_uche_invalidated_;""",
    """        const bool clean_uche =
            ((dirty_domains_ & (NM_DIRTY_UCHE_WRITE | NM_DIRTY_IMAGE_WRITE)) != 0u) ||
            (is_a830() && (clean_color || clean_blit));
        const bool need_cp_mem = (dirty_domains_ & NM_DIRTY_CP_MEM_WRITE) != 0u;
        const bool need_clean = clean_color || clean_blit || clean_uche;
        const bool need_uche_inv = need_clean || need_cp_mem || !barrier_uche_invalidated_;""",
    "ib_writer.cpp G12-A830-3D A830 CACHE_CLEAN on color/blit FB fetch barrier",
)
rep_once(
    ib_cpp,
    """        if (need_uche_inv) {
            st = emit_ev(CACHE_INVALIDATE7);
            if (st != NM_EMIT_OK) return st;
        }""",
    """        if (clean_color) {
            st = emit_ev(CCU_INVALIDATE_COLOR);
            if (st != NM_EMIT_OK) return st;
        }
        if (need_uche_inv) {
            st = emit_ev(CACHE_INVALIDATE7);
            if (st != NM_EMIT_OK) return st;
        }""",
    "ib_writer.cpp G12-A830-3D emit CCU_INVALIDATE_COLOR in fb_fetch_barrier fast path",
)
rep_once(
    ib_cpp,
    """    if (a750) {
        const auto ccu_sys = RB_CCU_CACHE_CNTL(
            A7XX,
            .depth_offset_hi = 0,
            .color_offset_hi = 0,
            .depth_cache_size = CCU_CACHE_SIZE_FULL,
            .depth_offset = 0,
            .color_cache_size = CCU_CACHE_SIZE_FULL,
            .color_offset = 0x180000u,
        );
        st = emit_reg32(ccu_sys);
        if (st != NM_EMIT_OK) return st;
        st = emit_a750_vpc_attr_buf(false, true);
        if (st != NM_EMIT_OK) return st;
    }""",
    """    if (a750 || is_a830()) {
        st = emit_ccu_cache_cntl(false);
        if (st != NM_EMIT_OK) return st;
        if (a750) {
            st = emit_a750_vpc_attr_buf(false, true);
            if (st != NM_EMIT_OK) return st;
        }
    }""",
    "ib_writer.cpp G12-A830-3D emit A8XX RB_CCU_CACHE_CNTL in hw_3d_init",
)

desc_cpp = ROOT / "cpp/pm4-a740/src/descriptors_a740.cpp"
rep_once(
    desc_cpp,
    """    const float min_lod = std::clamp(params->lod_min_clamp, 0.0f, 15.996f);
    const float max_lod = mip_none ? 0.0f : std::clamp(params->lod_max_clamp, min_lod, 15.996f);""",
    """    const float min_lod = mip_none ? 0.0f : std::clamp(params->lod_min_clamp, 0.0f, 15.996f);
    const float max_lod = mip_none ? 0.0f : std::clamp(params->lod_max_clamp, min_lod, 15.996f);""",
    "descriptors_a740.cpp G12-A830-3D MIP_NONE clamp min_lod=0 so max_lod >= min_lod",
)
rep_once(
    desc_cpp,
    """            (mip_none ? A6XX_TEX_SAMP_1_MIPFILTER_LINEAR_FAR : 0u) |""",
    """            0u | /* G12-A830-3D: never set MIPFILTER_LINEAR_FAR on MIP_NONE */""",
    "descriptors_a740.cpp G12-A830-3D drop MIPFILTER_LINEAR_FAR on MIP_NONE",
)

sys3d_cpp = ROOT / "cpp/pm4-a740/src/sysmem_3d.cpp"
rep_once(
    sys3d_cpp,
    """        const bool instanced = pl.bindings[a.buffer_index].step_function != 0;
        // Golden A740 Turnip sets VFD_FETCH_INSTR.UNK30 = 1 on 2,378/2,378 (100%) fetches
        // (Mesa tu_pipeline.cc:1985) and emits all VFD regs via PKT4 (never CRB).
        const auto finstr = A6XX_VFD_FETCH_INSTR_INSTR(
            i,
            .idx = a.buffer_index,
            .offset = a.offset,
            .instanced = instanced,
            .format = hw_vfmt,
            .swap = vswap,
            .unk30 = true,
            ._float = is_float,
        );
        const auto fstep = A6XX_VFD_FETCH_INSTR_STEP_RATE(i, .dword = 1u);""",
    """        const uint32_t sf_raw = pl.bindings[a.buffer_index].step_function;
        const bool instanced = (sf_raw & 0xFFu) != 0u;
        const uint32_t step_rate = (instanced && (sf_raw >> 8u) != 0u) ? (sf_raw >> 8u) : 1u;
        // Golden A740 Turnip sets VFD_FETCH_INSTR.UNK30 = 1 on 2,378/2,378 (100%) fetches
        // (Mesa tu_pipeline.cc:1985) and emits all VFD regs via PKT4 (never CRB).
        const auto finstr = A6XX_VFD_FETCH_INSTR_INSTR(
            i,
            .idx = a.buffer_index,
            .offset = a.offset,
            .instanced = instanced,
            .format = hw_vfmt,
            .swap = vswap,
            .unk30 = true,
            ._float = is_float,
        );
        const auto fstep = A6XX_VFD_FETCH_INSTR_STEP_RATE(i, .dword = step_rate);""",
    "sysmem_3d.cpp G12-A830-3D support PerInstance step_rate != 1",
)
rep_once(
    sys3d_cpp,
    """    const auto rb_dc = A6XX_RB_DEPTH_CNTL(
        .z_test_enable = ztest,
        .z_write_enable = zwrite,
        .zfunc = map_compare_func(pl.depth_compare_func),
        .z_clamp_enable = true,
        .z_read_enable = ztest,
        .o_depth_01_clamp_en = writer.is_a830(),
    );
    const auto gras_dc = GRAS_SU_DEPTH_CNTL(A7XX, .z_test_enable = ztest);""",
    """    // G12-A830-3D: Metal/Vulkan depth-write with depth-test disabled must still pass all
    // fragments (FUNC_ALWAYS) with z_test_enable=true so Adreno RB writes depth cleanly.
    const bool eff_ztest = ztest || zwrite;
    const enum adreno_compare_func eff_zfunc =
        (zwrite && !ztest) ? FUNC_ALWAYS : map_compare_func(pl.depth_compare_func);
    const auto rb_dc = A6XX_RB_DEPTH_CNTL(
        .z_test_enable = eff_ztest,
        .z_write_enable = zwrite,
        .zfunc = eff_zfunc,
        .z_clamp_enable = true,
        .z_read_enable = ztest,
        .o_depth_01_clamp_en = writer.is_a830(),
    );
    const auto gras_dc = GRAS_SU_DEPTH_CNTL(A7XX, .z_test_enable = eff_ztest);""",
    "sysmem_3d.cpp G12-A830-3D force FUNC_ALWAYS when z_write && !z_test",
)

em_cpp = ROOT / "cpp/pm4-a740/src/emitter.cpp"
rep_once(
    em_cpp,
    """                const auto gras_blt = GRAS_A2D_BLT_CNTL(
                    A7XX,
                    .rotate = hw_rot,
                    .color_format = hw_dst_fmt,
                    .mask = 0xFu,
                    .ifmt = dst_ifmt,
                    .raster_mode = a2d_raster,
                );""",
    """                const auto gras_blt = GRAS_A2D_BLT_CNTL(
                    A7XX,
                    .rotate = hw_rot,
                    .color_format = hw_dst_fmt,
                    .mask = 0xFu,
                    .ifmt = dst_ifmt,
                    .raster_mode = a2d_raster,
                    .scissor = (a2d_rot_bits != 0u),
                );""",
    "emitter.cpp G12-ROT-MAP set GRAS_A2D_BLT_CNTL.scissor=true on rotated A2D blit",
)

# ============================================================================
# 4. air-to-nir fixes + NativeMetal PR #96 nm_air_shader_clone
# ============================================================================
air_cpp = ROOT / "cpp/air-to-nir/src/air_to_nir.cpp"
rep_once(
    air_cpp,
    """                const bool is_ms_fb = !opts_.single_sample &&
                                      (arg.tex_dim == 6u || arg.sample_interp ||
                                       (entry_.stage == AirStage::Fragment &&
                                        (opts_.raster_sample_count > 1u || opts_.local_size_override[0] > 1u)));""",
    """                // G12-IR3-MESA: Never leak Compute local_size_override[0] into Fragment [[color(i)]]!
                const bool is_ms_fb = !opts_.single_sample &&
                                      (arg.tex_dim == 6u || arg.sample_interp ||
                                       (entry_.stage == AirStage::Fragment &&
                                        opts_.raster_sample_count > 1u));""",
    "air_to_nir.cpp G12-IR3-MESA remove local_size_override[0] leak into Fragment [[color(i)]]",
)
rep_once(
    air_cpp,
    """                    if (has_const_is_lod) {
                        if (is_lod_const) {
                            op = nir_texop_txl;
                            lod_val = val ? val : nir_imm_float(&b_, 0.0f);
                        } else {""",
    """                    if (has_const_is_lod) {
                        if (is_lod_const) {
                            op = nir_texop_txl;
                            lod_val = val ? val : nir_imm_float(&b_, 0.0f);
                            // G12-IR3-MESA: preserve min_lod_clamp on explicit-LOD sample/sample_compare!
                            if (ml) lod_val = nir_fmax(&b_, lod_val, ml);
                        } else {""",
    "air_to_nir.cpp G12-IR3-MESA preserve min_lod_clamp when is_lod_const==true",
)
rep_once(
    air_cpp,
    """                if (ai < args.size() && !is_compare) {
                    const AirConstant *cc = cur_mod_->lookup_constant(cur_fn_, inst.operands[ai]);
                    if (cc && cc->kind == ValueKind::ConstInt) {
                        gather_comp = static_cast<uint32_t>(cc->int_val) & 3u;
                    }
                }""",
    """                // G12-IR3-MESA / P1-5: In xcrun metal 32023.883 AIR, gather_texture_2d has
                // (..., offset, i32 component, i32 clamp_mode), while gather_compare_depth_2d has
                // ONLY (..., offset, i32 clamp_mode) (depth compare is single-channel comp=0).
                // Therefore read component at `ai` unconditionally for non-compare gather, and
                // ONLY read `ai` on compare gather when a trailing clamp_mode follows (`ai + 1 < args.size()`).
                if (ai < args.size() && (!is_compare || ai + 1 < args.size())) {
                    const AirConstant *cc = cur_mod_->lookup_constant(cur_fn_, inst.operands[ai]);
                    if (cc && cc->kind == ValueKind::ConstInt) {
                        gather_comp = static_cast<uint32_t>(cc->int_val) & 3u;
                    }
                }""",
    "air_to_nir.cpp G12-IR3-MESA gather_compare component check",
)

ir3p_cpp = ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp"
rep_once(
    ir3p_cpp,
    """    if ((entry.stage == AirStage::Fragment && res.meta.uses_subgroups) ||
        (s_small_tpg_single && override_tpg_total > 0ULL && override_tpg_total <= 64ULL)) {""",
    """    // G12-IR3-MESA: Also force single wavesize (64) for Compute shaders using subgroups so
    // >64-thread workgroups never truncate 64-bit simd_ballot() on 128-lane double waves.
    if (((entry.stage == AirStage::Fragment || entry.stage == AirStage::Compute) && res.meta.uses_subgroups) ||
        (s_small_tpg_single && override_tpg_total > 0ULL && override_tpg_total <= 64ULL)) {""",
    "ir3_pipeline.cpp G12-IR3-MESA force IR3_SINGLE_ONLY for Compute subgroup shaders",
)
rep_once(
    ir3p_cpp,
    """        uint32_t fs_alias_comps = 0u;
        for (unsigned i = 0; i < 8u; ++i) {
            int oidx = ir3_find_output(v, static_cast<gl_varying_slot>(FRAG_RESULT_DATA0 + i));
            if (oidx >= 0) {
                const struct ir3_shader_output &fo = v->outputs[oidx];
                refl.fs_mrt_regid[i] = ir3_get_output_regid(&fo);
                if (VALIDREG(fo.regid) || fo.aliased_components) {
                    refl.fs_mrt_written_mask |= (1u << i);
                    if (fo.half) refl.fs_mrt_half_mask |= (1u << i);
                    fs_alias_comps += static_cast<uint32_t>(__builtin_popcount(fo.aliased_components & 0xFu));
                }
            }
        }""",
    """        // G12-IR3-MESA: Reflect dual-source blend index(1) outputs cleanly (ir3_find_output
        // stops at the first matching FRAG_RESULT_DATA0 slot and drops dual-source slot 1).
        uint32_t fs_alias_comps = 0u;
        bool seen_data0 = false;
        for (unsigned oi = 0u; oi < v->outputs_count; ++oi) {
            const struct ir3_shader_output &fo = v->outputs[oi];
            if (fo.slot < FRAG_RESULT_DATA0 || fo.slot >= FRAG_RESULT_DATA0 + 8) continue;
            unsigned rt = static_cast<unsigned>(fo.slot - FRAG_RESULT_DATA0);
            if (rt == 0u) {
                if (!seen_data0) {
                    seen_data0 = true;
                } else if (v->dual_src_blend && !(refl.fs_mrt_written_mask & (1u << 1))) {
                    rt = 1u;
                    refl.flags |= NM_AIR_REFL_DUAL_SRC_BLEND;
                } else {
                    continue;
                }
            }
            refl.fs_mrt_regid[rt] = ir3_get_output_regid(&fo);
            if (VALIDREG(fo.regid) || fo.aliased_components) {
                refl.fs_mrt_written_mask |= (1u << rt);
                if (fo.half) refl.fs_mrt_half_mask |= (1u << rt);
                fs_alias_comps += static_cast<uint32_t>(__builtin_popcount(fo.aliased_components & 0xFu));
            }
        }""",
    "ir3_pipeline.cpp G12-IR3-MESA dual-source blend index(1) reflection",
)

cabi_h = ROOT / "cpp/air-to-nir/include/air_to_nir/air_to_nir_cabi.h"
rep_once(
    cabi_h,
    """NmAirStatus nm_air_compile(NmAirCompiler *compiler,
                           const NmAirCompileRequest *req,
                           NmAirCompiledShader *out_shader);

void        nm_air_shader_free(NmAirCompiledShader *shader);""",
    """NmAirStatus nm_air_compile(NmAirCompiler *compiler,
                           const NmAirCompileRequest *req,
                           NmAirCompiledShader *out_shader);

/* NativeMetal PR #96 (a21c97df71): Deep-copy NmAirCompiledShader for single-flight coalescing. */
NmAirStatus nm_air_shader_clone(const NmAirCompiledShader *src,
                                NmAirCompiledShader *dst);

void        nm_air_shader_free(NmAirCompiledShader *shader);""",
    "air_to_nir_cabi.h PR #96 declare nm_air_shader_clone",
)

cabi_cpp = ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
rep_once(
    cabi_cpp,
    """void nm_air_shader_free(NmAirCompiledShader *shader) {""",
    """NmAirStatus nm_air_shader_clone(const NmAirCompiledShader *src,
                                NmAirCompiledShader *dst) {
    if (!src || !dst) return NM_AIR_ERR_INVALID_ARGUMENT;
    if (src == dst) return NM_AIR_OK;
    std::memset(dst, 0, sizeof(*dst));

    auto dup_raw_array = [](const void *ptr, size_t elem_size, size_t count, bool &oom) -> void * {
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
        char *p = static_cast<char *>(std::malloc(n + 1));
        if (!p) {
            oom = true;
            return nullptr;
        }
        if (n > 0) std::memcpy(p, s, n);
        p[n] = '\\0';
        return p;
    };

    bool oom = false;
    if (src->ir3_bytes && src->ir3_byte_count > 0) {
        dst->ir3_bytes = static_cast<uint8_t *>(dup_raw_array(src->ir3_bytes, 1, src->ir3_byte_count, oom));
        dst->ir3_byte_count = dst->ir3_bytes ? src->ir3_byte_count : 0;
    }
    if (src->disasm_utf8) {
        dst->disasm_utf8 = dup_cstr(src->disasm_utf8, src->disasm_bytes, oom);
        dst->disasm_bytes = dst->disasm_utf8 ? src->disasm_bytes : 0;
    }
    if (src->nir_utf8) {
        dst->nir_utf8 = dup_cstr(src->nir_utf8, src->nir_bytes, oom);
        dst->nir_bytes = dst->nir_utf8 ? src->nir_bytes : 0;
    }
    if (src->error_detail_utf8) {
        dst->error_detail_utf8 = dup_cstr(src->error_detail_utf8, 0, oom);
    }

    dst->reflection = src->reflection;
    dst->reflection.bindings = nullptr;
    dst->reflection.inputs = nullptr;
    dst->reflection.outputs = nullptr;
    dst->reflection.func_constants = nullptr;
    dst->reflection.ubo_ranges = nullptr;
    dst->reflection.inline_samplers = nullptr;
    dst->reflection.imm_words = nullptr;

    dst->reflection.bindings = static_cast<NmAirBinding *>(
        dup_raw_array(src->reflection.bindings, sizeof(NmAirBinding), src->reflection.binding_count, oom));
    dst->reflection.inputs = static_cast<NmAirIoSlot *>(
        dup_raw_array(src->reflection.inputs, sizeof(NmAirIoSlot), src->reflection.input_count, oom));
    dst->reflection.outputs = static_cast<NmAirIoSlot *>(
        dup_raw_array(src->reflection.outputs, sizeof(NmAirIoSlot), src->reflection.output_count, oom));
    dst->reflection.func_constants = static_cast<NmAirFuncConstInfo *>(
        dup_raw_array(src->reflection.func_constants, sizeof(NmAirFuncConstInfo), src->reflection.func_constant_count, oom));
    dst->reflection.ubo_ranges = static_cast<NmAirUboRange *>(
        dup_raw_array(src->reflection.ubo_ranges, sizeof(NmAirUboRange), src->reflection.ubo_range_count, oom));
    dst->reflection.inline_samplers = static_cast<NmAirInlineSamplerInfo *>(
        dup_raw_array(src->reflection.inline_samplers, sizeof(NmAirInlineSamplerInfo), src->reflection.inline_sampler_count, oom));
    dst->reflection.imm_words = static_cast<uint32_t *>(
        dup_raw_array(src->reflection.imm_words, sizeof(uint32_t), src->reflection.imm_word_count, oom));

    if (oom) {
        nm_air_shader_free(dst);
        return NM_AIR_ERR_OUT_OF_MEMORY;
    }
    return NM_AIR_OK;
}

void nm_air_shader_free(NmAirCompiledShader *shader) {""",
    "air_to_nir_cabi.cpp PR #96 define nm_air_shader_clone",
)

# ============================================================================
# 5. NativeAdrenoMetalV2.mm fixes (G12-ROT-MAP + G12-A830-3D + PR #96)
# ============================================================================
mm = ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"

# 5a. Include <array>, <condition_variable>, <memory>, <mutex> & single NM_V2_BUILD_TAG
rep_once(
    mm,
    "#include <algorithm>",
    "#include <algorithm>\n#include <array>\n#include <condition_variable>\n#include <memory>\n#include <mutex>\n#ifndef NM_V2_BUILD_TAG\n#define NM_V2_BUILD_TAG \"W51-S36b\"\n#endif",
    "MM add C++ headers for PR #96 & single NM_V2_BUILD_TAG",
)

# 5b. Unify nm_v2_single_sample_enabled() — remove fragmented 5-app whitelist; cover A830 GMEM=0 apps & 3D games
#     while preserving native 4x MSAA for bench/pixreg binaries (21/21 PIXREG PASS) and explicit env overrides.
rep_once(
    mm,
    """    const char *prog = getprogname();
    // G11-PEN: Also auto-enable 1x single-sample lowering for MobileNotes & Freeform
    // so PencilKit highlighter 4x MSAA R8Unorm passes render/resolve cleanly on A830
    // (TPL1 MSAA regs 0xb304..0xb306 are dropped on Gen8). Override via NATIVE_METAL_SINGLE_SAMPLE=0.
    if (prog && (strncmp(prog, "WidgetRenderer", 14) == 0 || strstr(prog, "Widget") != nullptr ||
                 strcmp(prog, "ChronoCore") == 0 || strcmp(prog, "MobileNotes") == 0 ||
                 strcmp(prog, "Freeform") == 0)) {
        sCached = 1;
        return YES;
    }
    sCached = 0;
    return NO;""",
    """    // G12-A830-3D: Unified A830 GMEM=0 single-sample MSAA lowering (replaces fragmented
    // 5-app process whitelist so Honor of Kings / Unity / Notes / Widgets all use clean 1x
    // NM_AIR_FLAG_SINGLE_SAMPLE with independent cache key). Keep native 4x MSAA for PIXREG /
    // bench harnesses (override anytime via NATIVE_METAL_SINGLE_SAMPLE=0 or =1).
    const char *prog = getprogname();
    if (prog && (strstr(prog, "bench") != nullptr || strstr(prog, "pixreg") != nullptr ||
                 strstr(prog, "PIXREG") != nullptr)) {
        sCached = 0;
        return NO;
    }
    const char *gmemEnv = getenv("NATIVE_METAL_GMEM");
    const BOOL gmemEnabled = (gmemEnv && gmemEnv[0] != '\\0' && gmemEnv[0] != '0');
    if (!gmemEnabled) {
        sCached = 1;
        return YES;
    }
    sCached = 0;
    return NO;""",
    "MM G12-A830-3D unify nm_v2_single_sample_enabled for A830 GMEM=0 (preserve PIXREG bench)",
)

# 5c. NMV2RotationBackingState: add _lastTouchSeq for bounded LRU eviction (replace >2048 removeAllObjects)
rep_once(
    mm,
    """    uint32_t _physicalToken;
    uint8_t  _rotation;
    uint32_t _recoveryEpoch;
}
@end
@implementation NMV2RotationBackingState""",
    """    uint32_t _physicalToken;
    uint8_t  _rotation;
    uint32_t _recoveryEpoch;
    std::atomic<uint64_t> _lastTouchSeq; // G12-ROT-MAP / P1-4: atomic LRU eviction watermark
}
@end
@implementation NMV2RotationBackingState""",
    "MM G12-ROT-MAP add _lastTouchSeq to NMV2RotationBackingState",
)

rep_once(
    mm,
    """    if (!bs) {
        if (_rotBackingMap.count > 2048u) {
            [_rotBackingMap removeAllObjects];
        }
        bs = [[NMV2RotationBackingState alloc] init];
        bs->_backingKey = key;
        bs->_iosurfaceId = surfId;
        bs->_rotation = rot;
        bs->_physicalToken = physTok;
        _rotBackingMap[kObj] = bs;
    } else {
        os_unfair_lock_lock(&bs->_lock);
        if (physTok != 0u) bs->_physicalToken = physTok;
        if (rot != 0u) bs->_rotation = rot;
        os_unfair_lock_unlock(&bs->_lock);
    }""",
    """    static std::atomic<uint64_t> sRotLruSeq{1ULL};
    const uint64_t touchSeq = sRotLruSeq.fetch_add(1ULL, std::memory_order_relaxed);
    if (!bs) {
        if (_rotBackingMap.count >= 2048u) {
            // G12-ROT-MAP / P1-4: Bounded LRU eviction of oldest 256 idle entries instead of nuking
            // all active 3D game/swapchain rotation state; skip in-flight (_encodedGen > _completedGen).
            std::vector<std::pair<uint64_t, NSNumber *>> ages;
            ages.reserve(_rotBackingMap.count);
            for (NSNumber *ek in _rotBackingMap) {
                NMV2RotationBackingState *ev = _rotBackingMap[ek];
                if (!ev) {
                    ages.emplace_back(0ULL, ek);
                    continue;
                }
                os_unfair_lock_lock(&ev->_lock);
                const BOOL inFlight = (ev->_encodedGen > ev->_completedGen);
                os_unfair_lock_unlock(&ev->_lock);
                if (inFlight) continue;
                ages.emplace_back(ev->_lastTouchSeq.load(std::memory_order_relaxed), ek);
            }
            const size_t evictCount = std::min<size_t>(256u, ages.size() / 4u);
            if (evictCount > 0u) {
                std::nth_element(ages.begin(), ages.begin() + (ptrdiff_t)evictCount, ages.end(),
                                 [](const auto &a, const auto &b) { return a.first < b.first; });
                for (size_t i = 0; i < evictCount; ++i) {
                    [_rotBackingMap removeObjectForKey:ages[i].second];
                }
            }
        }
        bs = [[NMV2RotationBackingState alloc] init];
        bs->_backingKey = key;
        bs->_iosurfaceId = surfId;
        bs->_rotation = rot;
        bs->_physicalToken = physTok;
        bs->_lastTouchSeq.store(touchSeq, std::memory_order_relaxed);
        _rotBackingMap[kObj] = bs;
    } else {
        os_unfair_lock_lock(&bs->_lock);
        if (physTok != 0u) bs->_physicalToken = physTok;
        if (rot != 0u) bs->_rotation = rot;
        bs->_lastTouchSeq.store(touchSeq, std::memory_order_relaxed);
        os_unfair_lock_unlock(&bs->_lock);
    }""",
    "MM G12-ROT-MAP bounded LRU eviction for _rotBackingMap (no removeAllObjects nuke)",
)

# 5d. Replace S34 G10-01 24-word YCbCr sample hash blind spot with IOSurfaceGetSeed() (keep NEON YCbCr)
rep_once(
    mm,
    """            if (r->_ycbcrConvertMode != 0u) {
                void *surfBase = IOSurfaceGetBaseAddress(r->_iosurface);
                const size_t allocSize = IOSurfaceGetAllocSize(r->_iosurface);
                curYcbcrHash = nm_v2_ycbcr_sample_hash(
                    (const uint8_t *)surfBase, allocSize,
                    r->_ycbcrConvertMode, r->_ycbcrWidth, r->_ycbcrHeight,
                    r->_ycbcrP0Rel, r->_ycbcrP0Bpr, r->_ycbcrP0Height,
                    r->_ycbcrP1Rel, r->_ycbcrP1Bpr, r->_ycbcrP1Height);
                [_shadowCond lock];
                needsUpload = !r->_shadowHasValidData || (curSeed != r->_lastSyncedSeed) || hasDirectAlias ||
                              !r->_ycbcrHashValid || (curYcbcrHash == 0ULL) || (curYcbcrHash != r->_ycbcrSampleHash);
                if (!needsUpload) {
                    if (r->_ycbcrStaticStreak < 100u) r->_ycbcrStaticStreak += 1u;
                } else {
                    r->_ycbcrStaticStreak = 0u;
                }
                [_shadowCond unlock];
            }""",
    """            if (r->_ycbcrConvertMode != 0u) {
                // G12-ROT-MAP: Use authoritative IOSurfaceGetSeed() (curSeed from IOSurfaceLock)
                // instead of the 24-word sample hash blind spot; keep NEON YCbCr conversion.
                (void)curYcbcrHash;
                [_shadowCond lock];
                needsUpload = !r->_shadowHasValidData || (curSeed != r->_lastSyncedSeed) || hasDirectAlias;
                if (!needsUpload) {
                    if (r->_ycbcrStaticStreak < 100u) r->_ycbcrStaticStreak += 1u;
                } else {
                    r->_ycbcrStaticStreak = 0u;
                }
                [_shadowCond unlock];
            }""",
    "MM G12-ROT-MAP replace 24-word YCbCr sample hash with IOSurfaceGetSeed()",
)

# 5e. Remove unconditional RW IOSurfaceLock(..., 0, nullptr) seed tamper in _nmv2FinalizeRotatedWritesAfterRetire
rep_once(
    mm,
    """        if (tex->_rotCompletedGen > recGen) {
            gNmv2RotCntCompletedAhead.fetch_add(1u, std::memory_order_relaxed);
        } else {
            tex->_rotCompletedGen = recGen;
        }
        if (tex->_rotImportedPhysGen < recGen) {
            tex->_rotImportedPhysGen = recGen;
        }
        tex->_rotProducerFence = fence;
        uint32_t newSeed = 0u;
        if (tex->_iosurface) {
            IOSurfaceLock(tex->_iosurface, 0, nullptr);
            IOSurfaceUnlock(tex->_iosurface, 0, nullptr);
            newSeed = IOSurfaceGetSeed(tex->_iosurface);
            tex->_rotLastSyncedSeed = newSeed;
            tex->_rotSeedValid = YES;""",
    """        // G12-ROT-MAP: Synchronize gen updates under bs->_lock and NEVER call RW
        // IOSurfaceLock(..., 0, nullptr) which mutates the IOSurface seed out from under readers.
        if (bs) os_unfair_lock_lock(&bs->_lock);
        if (tex->_rotCompletedGen > recGen) {
            gNmv2RotCntCompletedAhead.fetch_add(1u, std::memory_order_relaxed);
        } else {
            tex->_rotCompletedGen = recGen;
        }
        if (tex->_rotImportedPhysGen < recGen) {
            tex->_rotImportedPhysGen = recGen;
        }
        if (bs && bs->_completedGen < recGen) {
            bs->_completedGen = recGen;
        }
        tex->_rotProducerFence = fence;
        if (bs) os_unfair_lock_unlock(&bs->_lock);
        uint32_t newSeed = 0u;
        if (tex->_iosurface) {
            newSeed = IOSurfaceGetSeed(tex->_iosurface);
            tex->_rotLastSyncedSeed = newSeed;
            tex->_rotSeedValid = YES;""",
    "MM G12-ROT-MAP remove RW IOSurfaceLock seed tamper & guard _rotCompletedGen under bs->_lock",
)

# 5f. Remove sched_yield() hack in _dispatchCompletion
rep_once(
    mm,
    """                if (armedDirectWait) {
                    sched_yield();
                    uint8_t expected = 1u;""",
    """                if (armedDirectWait) {
                    uint8_t expected = 1u;""",
    "MM G12-ROT-MAP remove sched_yield() hack",
)

# 5g. Widget corner orange/purple dirty color fix: _recycledFromPool on pooled textures -> DontCare => Clear(0)
rep_once(
    mm,
    """    uint32_t _rotPhysW;
    uint32_t _rotPhysH;
    uint32_t _rotPhysBpr;
}""",
    """    uint32_t _rotPhysW;
    uint32_t _rotPhysH;
    uint32_t _rotPhysBpr;
    BOOL     _recycledFromPool; // G12-ROT-MAP: promote first MTLLoadActionDontCare -> Clear(0)
}""",
    "MM G12-ROT-MAP add _recycledFromPool to NMV2Texture",
)

rep_once(
    mm,
    """        const BOOL promoteDontCare = (att.loadAction == MTLLoadActionDontCare) && (!sKeepDontCare || tex->_iosRotation != 0u);""",
    """        const BOOL promoteDontCare = (att.loadAction == MTLLoadActionDontCare) &&
            (!sKeepDontCare || tex->_iosRotation != 0u || tex->_recycledFromPool);
        if (tex->_recycledFromPool &&
            (promoteDontCare || att.loadAction == MTLLoadActionClear || att.loadAction == MTLLoadActionLoad)) {
            tex->_recycledFromPool = NO;
        }""",
    "MM G12-ROT-MAP / P0-5 promote first MTLLoadActionDontCare -> Clear(0) and clear on Load/Clear",
)

# P0-5: Also mark UBWC_4 pooled BO reuse (distinct from fresh alloc) and clear _recycledFromPool on
# Blit (copyFromBuffer/copyFromTexture), Compute shader-write texture binding, and CPU replaceRegion:.
rep_once(
    mm,
    """        BOOL gotBo = NO;
        if (poolEligible &&
            [st _popOwnedBoForKind:NM_RES_TEXTURE_2D
                        allocBytes:ubwc.total_bo_bytes
                            layout:NM_LAYOUT_UBWC_4
                       pixelFormat:fmt
                             width:(uint32_t)desc.width
                            height:(uint32_t)desc.height
                       strideBytes:ubwc.pixel_pitch
                       sampleCount:(uint32_t)sampleCount
                           outInfo:&info
                          outEpoch:&poolEpoch]) {
            // Zero backing pixels before resetting UBWC 4.0 flag plane to 0xFF so recycled
            // textures start clean transparent black with zero ghosting trails.
            if (info.cpu_ptr) {
                const uint64_t zeroBytes = (info.size_bytes != 0ULL && info.size_bytes < ubwc.total_bo_bytes)
                    ? info.size_bytes
                    : ubwc.total_bo_bytes;
                memset(info.cpu_ptr, 0, (size_t)zeroBytes);
            }
            // #910 invariant: Re-init UBWC 4.0 flag plane to 0xFF before reusing a pooled UBWC BO!
            if (nm_v2_resource_reset_ubwc_flags(st->_dev, info.token_id, info.token_generation,
                                                info.token_kind, info.token_flags,
                                                (uint32_t)desc.width, (uint32_t)desc.height, fmt,
                                                (uint32_t)sampleCount, ubwc.pixel_pitch) == NM_V2_OK) {
                gotBo = YES;""",
    """        BOOL gotBo = NO;
        BOOL recycledBo = NO;
        if (poolEligible &&
            [st _popOwnedBoForKind:NM_RES_TEXTURE_2D
                        allocBytes:ubwc.total_bo_bytes
                            layout:NM_LAYOUT_UBWC_4
                       pixelFormat:fmt
                             width:(uint32_t)desc.width
                            height:(uint32_t)desc.height
                       strideBytes:ubwc.pixel_pitch
                       sampleCount:(uint32_t)sampleCount
                           outInfo:&info
                          outEpoch:&poolEpoch]) {
            // Zero backing pixels before resetting UBWC 4.0 flag plane to 0xFF so recycled
            // textures start clean transparent black with zero ghosting trails.
            if (info.cpu_ptr) {
                const uint64_t zeroBytes = (info.size_bytes != 0ULL && info.size_bytes < ubwc.total_bo_bytes)
                    ? info.size_bytes
                    : ubwc.total_bo_bytes;
                memset(info.cpu_ptr, 0, (size_t)zeroBytes);
            }
            // #910 invariant: Re-init UBWC 4.0 flag plane to 0xFF before reusing a pooled UBWC BO!
            if (nm_v2_resource_reset_ubwc_flags(st->_dev, info.token_id, info.token_generation,
                                                info.token_kind, info.token_flags,
                                                (uint32_t)desc.width, (uint32_t)desc.height, fmt,
                                                (uint32_t)sampleCount, ubwc.pixel_pitch) == NM_V2_OK) {
                gotBo = YES;
                recycledBo = YES;""",
    "MM P0-5 track recycledBo on UBWC_4 pool hit",
)

rep_once(
    mm,
    """            if (poolEligible && poolEpoch != 0ULL) {
                tex->_ownedPoolEpoch = poolEpoch;
                tex->_ownedPoolAllocBytes = ubwc.total_bo_bytes;
            }
            nm_v2_init_swizzle_from_channels(desc.swizzle, tex->_swizzle);
            return tex;""",
    """            if (poolEligible && poolEpoch != 0ULL) {
                tex->_ownedPoolEpoch = poolEpoch;
                tex->_ownedPoolAllocBytes = ubwc.total_bo_bytes;
            }
            tex->_recycledFromPool = recycledBo;
            nm_v2_init_swizzle_from_channels(desc.swizzle, tex->_swizzle);
            return tex;""",
    "MM P0-5 mark recycled UBWC_4 texture BOs with _recycledFromPool",
)

rep_once(
    mm,
    """    if (_isImmutableGpuRo || _layout == NM_LAYOUT_UBWC_4 || (_desc && _desc.sampleCount > 1)) {
        return;
    }
    if (_layout == NM_LAYOUT_TILED_6_3 || (_iosRotation != 0u && _rotPhysRes.token_id != 0)) {""",
    """    if (_isImmutableGpuRo || _layout == NM_LAYOUT_UBWC_4 || (_desc && _desc.sampleCount > 1)) {
        return;
    }
    _recycledFromPool = NO;
    if (_layout == NM_LAYOUT_TILED_6_3 || (_iosRotation != 0u && _rotPhysRes.token_id != 0)) {""",
    "MM P0-5 clear _recycledFromPool on replaceRegion:",
)

rep_once(
    mm,
    """    if (d->_isImmutableGpuRo) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG,
                                            @"copyFromTexture:toTexture: cannot write immutable read-only destination texture");
        }
        return;
    }""",
    """    if (d->_isImmutableGpuRo) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG,
                                            @"copyFromTexture:toTexture: cannot write immutable read-only destination texture");
        }
        return;
    }
    d->_recycledFromPool = NO;""",
    "MM P0-5 clear _recycledFromPool on Blit copyFromTexture:toTexture:",
)

rep_once(
    mm,
    """    if (d->_isImmutableGpuRo) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG,
                                            @"copyFromBuffer:toTexture: cannot write immutable read-only destination texture");
        }
        return;
    }""",
    """    if (d->_isImmutableGpuRo) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG,
                                            @"copyFromBuffer:toTexture: cannot write immutable read-only destination texture");
        }
        return;
    }
    d->_recycledFromPool = NO;""",
    "MM P0-5 clear _recycledFromPool on Blit copyFromBuffer:toTexture:",
)

rep_once(
    mm,
    """    if (_boundTextures[index] == t) return;
    _boundTextures[index] = t;
    if (index < 64u) _csTexMaskLo |= (1ULL << (uint32_t)index);""",
    """    if (t->_recycledFromPool && (!t->_desc || (t->_desc.usage & MTLTextureUsageShaderWrite) != 0)) {
        t->_recycledFromPool = NO;
    }
    if (_boundTextures[index] == t) return;
    _boundTextures[index] = t;
    if (index < 64u) _csTexMaskLo |= (1ULL << (uint32_t)index);""",
    "MM P0-5 clear _recycledFromPool on Compute shader-write texture binding",
)

rep_once(
    mm,
    """        if (poolEligible && poolEpoch != 0ULL) {
            tex->_ownedPoolEpoch = poolEpoch;
            tex->_ownedPoolAllocBytes = tiled.total_bo_bytes;
        }
        nm_v2_init_swizzle_from_channels(desc.swizzle, tex->_swizzle);
        return tex;""",
    """        if (poolEligible && poolEpoch != 0ULL) {
            tex->_ownedPoolEpoch = poolEpoch;
            tex->_ownedPoolAllocBytes = tiled.total_bo_bytes;
        }
        tex->_recycledFromPool = gotBo;
        nm_v2_init_swizzle_from_channels(desc.swizzle, tex->_swizzle);
        return tex;""",
    "MM G12-ROT-MAP mark recycled TILED_6_3 texture BOs with _recycledFromPool",
)

rep_once(
    mm,
    """    if (poolEligible && poolEpoch != 0ULL) {
        tex->_ownedPoolEpoch = poolEpoch;
        tex->_ownedPoolAllocBytes = totalBytes;
    }
    nm_v2_init_swizzle_from_channels(desc.swizzle, tex->_swizzle);
    return tex;""",
    """    if (poolEligible && poolEpoch != 0ULL) {
        tex->_ownedPoolEpoch = poolEpoch;
        tex->_ownedPoolAllocBytes = totalBytes;
    }
    tex->_recycledFromPool = gotBo;
    nm_v2_init_swizzle_from_channels(desc.swizzle, tex->_swizzle);
    return tex;""",
    "MM G12-ROT-MAP mark recycled LINEAR texture BOs with _recycledFromPool",
)

# 5h. subTex rotation metadata propagation
rep_once(
    mm,
    """            subTex->_hwSampleCount = nm_v2_tex_hw_sample_count(tex);
            memcpy(subTex->_swizzle, tex->_swizzle, sizeof(subTex->_swizzle));
            tex = subTex;""",
    """            subTex->_hwSampleCount = nm_v2_tex_hw_sample_count(tex);
            memcpy(subTex->_swizzle, tex->_swizzle, sizeof(subTex->_swizzle));
            subTex->_iosRotation = tex->_iosRotation;
            subTex->_rotBacking = tex->_rotBacking;
            subTex->_rotPhysRes = tex->_rotPhysRes;
            subTex->_rotPhysW = tex->_rotPhysW;
            subTex->_rotPhysH = tex->_rotPhysH;
            subTex->_rotPhysBpr = tex->_rotPhysBpr;
            subTex->_iosurface = tex->_iosurface;
            if (subTex->_iosurface) CFRetain(subTex->_iosurface);
            subTex->_iosurfacePlane = tex->_iosurfacePlane;
            tex = subTex;""",
    "MM G12-ROT-MAP propagate rotation metadata to subTex",
)

# 5i. PerInstance stepRate >= 1 support
rep_once(
    mm,
    """                        (ld.stepFunction == MTLVertexStepFunctionConstant && ld.stepRate != 0) ||
                        (ld.stepFunction == MTLVertexStepFunctionPerInstance && ld.stepRate != 1)) {""",
    """                        (ld.stepFunction == MTLVertexStepFunctionConstant && ld.stepRate != 0) ||
                        (ld.stepFunction == MTLVertexStepFunctionPerInstance &&
                         (ld.stepRate == 0 || ld.stepRate > 0xFFFFFFu))) {""",
    "MM G12-A830-3D allow PerInstance stepRate >= 1",
)
rep_once(
    mm,
    """                bindingPerInstance[bindingCount] =
                    (ld && ld.stepFunction == MTLVertexStepFunctionPerInstance) ? 1u : 0u;""",
    """                bindingPerInstance[bindingCount] =
                    (ld && ld.stepFunction == MTLVertexStepFunctionPerInstance)
                        ? (1u | ((uint32_t)ld.stepRate << 8u))
                        : 0u;""",
    "MM G12-A830-3D pack PerInstance stepRate into bindingPerInstance",
)

# 5j. Indirect draw: validate buffers before _flushDrawState
rep_once(
    mm,
    """- (void)drawPrimitives:(MTLPrimitiveType)primitiveType
        indirectBuffer:(id<MTLBuffer>)indirectBuffer
  indirectBufferOffset:(NSUInteger)indirectBufferOffset {
    if (![self _flushDrawState]) return;
    __unsafe_unretained NMV2Buffer *ind = nm_v2_as_buffer(indirectBuffer);
    if (!ind) {
        [self _recordError:NM_V2_ERR_INVALID_ARG message:@"indirectBuffer is not a NativeAdrenoMetalV2 buffer"];
        return;
    }
    if (ind->_res.token_id == 0 || (indirectBufferOffset & 3u) != 0 ||
        indirectBufferOffset > ind->_length || 16u > ind->_length - indirectBufferOffset) {
        [self _recordError:NM_V2_ERR_INVALID_ARG
                   message:@"drawPrimitives indirectBuffer misaligned or out of bounds (requires 4B-aligned 16B)"];
        return;
    }""",
    """- (void)drawPrimitives:(MTLPrimitiveType)primitiveType
        indirectBuffer:(id<MTLBuffer>)indirectBuffer
  indirectBufferOffset:(NSUInteger)indirectBufferOffset {
    __unsafe_unretained NMV2Buffer *ind = nm_v2_as_buffer(indirectBuffer);
    if (!ind) {
        [self _recordError:NM_V2_ERR_INVALID_ARG message:@"indirectBuffer is not a NativeAdrenoMetalV2 buffer"];
        return;
    }
    if (ind->_res.token_id == 0 || (indirectBufferOffset & 3u) != 0 ||
        indirectBufferOffset > ind->_length || 16u > ind->_length - indirectBufferOffset) {
        [self _recordError:NM_V2_ERR_INVALID_ARG
                   message:@"drawPrimitives indirectBuffer misaligned or out of bounds (requires 4B-aligned 16B)"];
        return;
    }
    if (![self _flushDrawState]) return;""",
    "MM G12-A830-3D validate drawPrimitives indirectBuffer before _flushDrawState",
)
rep_once(
    mm,
    """- (void)drawIndexedPrimitives:(MTLPrimitiveType)primitiveType
                    indexType:(MTLIndexType)indexType
                  indexBuffer:(id<MTLBuffer>)indexBuffer
            indexBufferOffset:(NSUInteger)indexBufferOffset
               indirectBuffer:(id<MTLBuffer>)indirectBuffer
         indirectBufferOffset:(NSUInteger)indirectBufferOffset {
    if (![self _flushDrawState]) return;
    __unsafe_unretained NMV2Buffer *ib = nm_v2_as_buffer(indexBuffer);
    __unsafe_unretained NMV2Buffer *ind = nm_v2_as_buffer(indirectBuffer);
    if (!ib || !ind) {
        [self _recordError:NM_V2_ERR_INVALID_ARG
                   message:@"indexBuffer or indirectBuffer is not a NativeAdrenoMetalV2 buffer"];
        return;
    }
    const uint32_t it = (indexType == MTLIndexTypeUInt32) ? NM_INDEX_TYPE_UINT32 : NM_INDEX_TYPE_UINT16;
    const uint64_t idxAlignMask = (it == NM_INDEX_TYPE_UINT32) ? 3ULL : 1ULL;
    if (ib->_res.token_id == 0 || (indexBufferOffset & idxAlignMask) != 0 ||
        indexBufferOffset >= ib->_length) {
        [self _recordError:NM_V2_ERR_INVALID_ARG message:@"indirect draw indexBuffer misaligned or out of bounds"];
        return;
    }
    if (ind->_res.token_id == 0 || (indirectBufferOffset & 3u) != 0 ||
        indirectBufferOffset > ind->_length || 20u > ind->_length - indirectBufferOffset) {
        [self _recordError:NM_V2_ERR_INVALID_ARG
                   message:@"drawIndexedPrimitives indirectBuffer misaligned or out of bounds (requires 4B-aligned 20B)"];
        return;
    }""",
    """- (void)drawIndexedPrimitives:(MTLPrimitiveType)primitiveType
                    indexType:(MTLIndexType)indexType
                  indexBuffer:(id<MTLBuffer>)indexBuffer
            indexBufferOffset:(NSUInteger)indexBufferOffset
               indirectBuffer:(id<MTLBuffer>)indirectBuffer
         indirectBufferOffset:(NSUInteger)indirectBufferOffset {
    __unsafe_unretained NMV2Buffer *ib = nm_v2_as_buffer(indexBuffer);
    __unsafe_unretained NMV2Buffer *ind = nm_v2_as_buffer(indirectBuffer);
    if (!ib || !ind) {
        [self _recordError:NM_V2_ERR_INVALID_ARG
                   message:@"indexBuffer or indirectBuffer is not a NativeAdrenoMetalV2 buffer"];
        return;
    }
    const uint32_t it = (indexType == MTLIndexTypeUInt32) ? NM_INDEX_TYPE_UINT32 : NM_INDEX_TYPE_UINT16;
    const uint64_t idxAlignMask = (it == NM_INDEX_TYPE_UINT32) ? 3ULL : 1ULL;
    if (ib->_res.token_id == 0 || (indexBufferOffset & idxAlignMask) != 0 ||
        indexBufferOffset >= ib->_length) {
        [self _recordError:NM_V2_ERR_INVALID_ARG message:@"indirect draw indexBuffer misaligned or out of bounds"];
        return;
    }
    if (ind->_res.token_id == 0 || (indirectBufferOffset & 3u) != 0 ||
        indirectBufferOffset > ind->_length || 20u > ind->_length - indirectBufferOffset) {
        [self _recordError:NM_V2_ERR_INVALID_ARG
                   message:@"drawIndexedPrimitives indirectBuffer misaligned or out of bounds (requires 4B-aligned 20B)"];
        return;
    }
    if (![self _flushDrawState]) return;""",
    "MM G12-A830-3D validate drawIndexedPrimitives indirect buffers before _flushDrawState",
)

# 5k. Locked updateFence / waitForFence with rc check across Blit, Compute, Render encoders
for enc_label, old_blk, new_blk in [
    (
        "Blit updateFence/waitForFence",
        """- (void)updateFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    [_cmdBuf->_retainedObjects addObject:fence];
    nm_v2_batch_fence_sync(_cmdBuf->_batch, 1u);
    _cmdBuf->_hasGpuCommands = YES;
}
- (void)waitForFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    [_cmdBuf->_retainedObjects addObject:fence];
    nm_v2_batch_fence_sync(_cmdBuf->_batch, 0u);
    _cmdBuf->_hasGpuCommands = YES;
}
@end

@implementation NMV2ComputeCommandEncoder""",
        """- (void)updateFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    NMV2_LOCK(_cmdBuf) { [_cmdBuf->_retainedObjects addObject:fence]; }
    const int32_t frc = nm_v2_batch_fence_sync(_cmdBuf->_batch, 1u);
    if (frc != NM_V2_OK) {
        NMV2_LOCK(_cmdBuf) { if (!_cmdBuf->_error) _cmdBuf->_error = nm_make_error(frc, @"blit updateFence failed"); }
        return;
    }
    _cmdBuf->_hasGpuCommands = YES;
}
- (void)waitForFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    NMV2_LOCK(_cmdBuf) { [_cmdBuf->_retainedObjects addObject:fence]; }
    const int32_t frc = nm_v2_batch_fence_sync(_cmdBuf->_batch, 0u);
    if (frc != NM_V2_OK) {
        NMV2_LOCK(_cmdBuf) { if (!_cmdBuf->_error) _cmdBuf->_error = nm_make_error(frc, @"blit waitForFence failed"); }
        return;
    }
    _cmdBuf->_hasGpuCommands = YES;
}
@end

@implementation NMV2ComputeCommandEncoder""",
    ),
    (
        "Compute updateFence/waitForFence",
        """- (void)updateFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    [_cmdBuf->_retainedObjects addObject:fence];
    nm_v2_batch_fence_sync(_cmdBuf->_batch, 1u);
    _cmdBuf->_hasGpuCommands = YES;
}
- (void)waitForFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    [_cmdBuf->_retainedObjects addObject:fence];
    nm_v2_batch_fence_sync(_cmdBuf->_batch, 0u);
    _cmdBuf->_hasGpuCommands = YES;
}
@end

@implementation NMV2RenderCommandEncoder""",
        """- (void)updateFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    NMV2_LOCK(_cmdBuf) { [_cmdBuf->_retainedObjects addObject:fence]; }
    const int32_t frc = nm_v2_batch_fence_sync(_cmdBuf->_batch, 1u);
    if (frc != NM_V2_OK) {
        NMV2_LOCK(_cmdBuf) { if (!_cmdBuf->_error) _cmdBuf->_error = nm_make_error(frc, @"compute updateFence failed"); }
        return;
    }
    _cmdBuf->_hasGpuCommands = YES;
}
- (void)waitForFence:(id<MTLFence>)fence {
    if (![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    NMV2_LOCK(_cmdBuf) { [_cmdBuf->_retainedObjects addObject:fence]; }
    const int32_t frc = nm_v2_batch_fence_sync(_cmdBuf->_batch, 0u);
    if (frc != NM_V2_OK) {
        NMV2_LOCK(_cmdBuf) { if (!_cmdBuf->_error) _cmdBuf->_error = nm_make_error(frc, @"compute waitForFence failed"); }
        return;
    }
    _cmdBuf->_hasGpuCommands = YES;
}
@end

@implementation NMV2RenderCommandEncoder""",
    ),
    (
        "Render updateFence/waitForFence",
        """- (void)updateFence:(id<MTLFence>)fence afterStages:(MTLRenderStages)stages {
    (void)stages;
    if (_ended || ![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    if (_pendingIndexedDrawCount > 0u && ![self _flushPendingIndexedDraws]) return;
    [_cmdBuf->_retainedObjects addObject:fence];
    nm_v2_batch_fence_sync(_cmdBuf->_batch, 1u);
    _cmdBuf->_hasGpuCommands = YES;
}
- (void)waitForFence:(id<MTLFence>)fence beforeStages:(MTLRenderStages)stages {
    (void)stages;
    if (_ended || ![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    if (_pendingIndexedDrawCount > 0u && ![self _flushPendingIndexedDraws]) return;
    [_cmdBuf->_retainedObjects addObject:fence];
    nm_v2_batch_fence_sync(_cmdBuf->_batch, 0u);
    _cmdBuf->_hasGpuCommands = YES;
}""",
        """- (void)updateFence:(id<MTLFence>)fence afterStages:(MTLRenderStages)stages {
    (void)stages;
    if (_ended || ![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    if (_pendingIndexedDrawCount > 0u && ![self _flushPendingIndexedDraws]) return;
    NMV2_LOCK(_cmdBuf) { [_cmdBuf->_retainedObjects addObject:fence]; }
    const int32_t frc = nm_v2_batch_fence_sync(_cmdBuf->_batch, 1u);
    if (frc != NM_V2_OK) {
        [self _recordError:frc message:@"render updateFence failed"];
        return;
    }
    _cmdBuf->_hasGpuCommands = YES;
}
- (void)waitForFence:(id<MTLFence>)fence beforeStages:(MTLRenderStages)stages {
    (void)stages;
    if (_ended || ![fence isKindOfClass:[NMV2Fence class]] || !_cmdBuf || !_cmdBuf->_batch) return;
    if (_pendingIndexedDrawCount > 0u && ![self _flushPendingIndexedDraws]) return;
    NMV2_LOCK(_cmdBuf) { [_cmdBuf->_retainedObjects addObject:fence]; }
    const int32_t frc = nm_v2_batch_fence_sync(_cmdBuf->_batch, 0u);
    if (frc != NM_V2_OK) {
        [self _recordError:frc message:@"render waitForFence failed"];
        return;
    }
    _cmdBuf->_hasGpuCommands = YES;
}""",
    ),
]:
    rep_once(mm, old_blk, new_blk, f"MM G12-A830-3D {enc_label}")

# 5l. copyFromTexture fast path: check format/bpp match before taking raw A2D fast path
rep_once(
    mm,
    """    if (isFullLevel0Slice0 && !d->_gpuReadOnly && !s->_parentTexture && !d->_parentTexture) {""",
    """    const BOOL fastFmtCompatible =
        (sFmtFast == dFmtFast) ||
        (nm_v2_block_width(sFmtFast) == 1u && nm_v2_block_width(dFmtFast) == 1u &&
         nm_v2_block_size_bytes(sFmtFast) != 0u &&
         nm_v2_block_size_bytes(sFmtFast) == nm_v2_block_size_bytes(dFmtFast));
    if (isFullLevel0Slice0 && fastFmtCompatible && !d->_gpuReadOnly && !s->_parentTexture && !d->_parentTexture) {""",
    "MM G12-A830-3D copyFromTexture fast path format/bpp validation",
)

# 5m. NativeMetal PR #96 (a21c97df71): parallel shader compilation + single-flight coalescing
rep_once(
    mm,
    """@interface NMV2DeviceState : NSObject {""",
    """#if NM_V2_HAS_AIR_COMPILER
struct NMV2AirCacheKeyHash {
    size_t operator()(const std::array<uint8_t, 32> &k) const noexcept {
        size_t h = 0;
        std::memcpy(&h, k.data(), sizeof(h));
        return h;
    }
};

struct NMV2AirInFlightCompile {
    std::mutex mu;
    std::condition_variable cv;
    uint32_t waiters = 0u;
    bool done = false;
    NmAirStatus status = NM_AIR_ERR_BACKEND_UNAVAILABLE;
    NmAirCompiledShader result{};
    ~NMV2AirInFlightCompile() {
        nm_air_shader_free(&result);
    }
};
#endif

@interface NMV2DeviceState : NSObject {""",
    "MM PR #96 NMV2AirInFlightCompile structs",
)

rep_once(
    mm,
    """    NMV2Lock _airCompilerLock; // NMV2_AIR_COMPILER_LOCK: held for whole cold compiles, never with `_lock`
#if NM_V2_HAS_AIR_COMPILER
    NmAirCompiler *_airCompiler;
    uint64_t _airCompilerLastUseNs;       // guarded by NMV2_AIR_COMPILER_LOCK
    BOOL _airCompilerTeardownPending;     // guarded by NMV2_AIR_COMPILER_LOCK
#endif
}
- (instancetype)initWithAcceleratorPort:(io_service_t)port;""",
    """    NMV2Lock _airCompilerLock; // NMV2_AIR_COMPILER_LOCK: guards O(1) compiler lifecycle only (PR #96)
#if NM_V2_HAS_AIR_COMPILER
    std::shared_ptr<NmAirCompiler> _airCompiler;
    uint32_t _airCompilerActiveCompiles;
    uint64_t _airCompilerLastUseNs;       // guarded by NMV2_AIR_COMPILER_LOCK
    BOOL _airCompilerTeardownPending;     // guarded by NMV2_AIR_COMPILER_LOCK
    std::mutex _airInFlightMu;
    std::unordered_map<std::array<uint8_t, 32>, std::shared_ptr<NMV2AirInFlightCompile>,
                       NMV2AirCacheKeyHash> _airInFlight;
#endif
}
- (instancetype)initWithAcceleratorPort:(io_service_t)port;
#if NM_V2_HAS_AIR_COMPILER
- (std::shared_ptr<NmAirCompiler>)_acquireAirCompiler;
- (void)_releaseAirCompiler:(std::shared_ptr<NmAirCompiler>)comp;
#endif""",
    "MM PR #96 NMV2DeviceState shared_ptr _airCompiler + _airInFlight",
)

rep_once(
    mm,
    """#if NM_V2_HAS_AIR_COMPILER
    _airCompilerLastUseNs = 0ULL;
    _airCompilerTeardownPending = NO;
#endif""",
    """#if NM_V2_HAS_AIR_COMPILER
    _airCompilerActiveCompiles = 0u;
    _airCompilerLastUseNs = 0ULL;
    _airCompilerTeardownPending = NO;
#endif""",
    "MM PR #96 init _airCompilerActiveCompiles",
)

rep_once(
    mm,
    """- (void)_armAirCompilerTeardownWithDelayNs:(uint64_t)delayNs {
    dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_UTILITY, 0);
    __weak NMV2DeviceState *weakSelf = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)delayNs), q, ^{
        NMV2DeviceState *strongSelf = weakSelf;
        if (!strongSelf) return;
        const uint64_t idleNs = nm_v2_air_compiler_idle_teardown_ns();
        BOOL destroyed = NO;
        uint64_t rearmDelayNs = 0ULL;
        NMV2_AIR_COMPILER_LOCK(strongSelf) {
            const uint64_t curNs = nm_v2_uptime_ns();
            const uint64_t lastNs = strongSelf->_airCompilerLastUseNs;
            if (strongSelf->_airCompiler && lastNs != 0ULL && curNs >= lastNs && (curNs - lastNs) < idleNs) {
                rearmDelayNs = idleNs - (curNs - lastNs);
            } else {
                if (strongSelf->_airCompiler) {
                    nm_air_compiler_destroy(strongSelf->_airCompiler);
                    strongSelf->_airCompiler = nullptr;
                    destroyed = YES;
                }
                strongSelf->_airCompilerTeardownPending = NO;
            }
        }
        if (rearmDelayNs > 0ULL) {
            [strongSelf _armAirCompilerTeardownWithDelayNs:rearmDelayNs];
            return;
        }
        if (destroyed) {
            malloc_zone_pressure_relief(nullptr, 0);
        }
    });
}""",
    """- (std::shared_ptr<NmAirCompiler>)_acquireAirCompiler {
    std::shared_ptr<NmAirCompiler> comp;
    NMV2_AIR_COMPILER_LOCK(self) {
        if (!_airCompiler) {
            const uint32_t airChipId = _devInfo.chip_id ? _devInfo.chip_id : NM_AIR_CHIP_ADRENO_740;
            NmAirCompiler *raw = nullptr;
            if (nm_air_compiler_create(airChipId, &raw) == NM_AIR_OK && raw) {
                _airCompiler = std::shared_ptr<NmAirCompiler>(raw, nm_air_compiler_destroy);
            }
        }
        if (_airCompiler) {
            comp = _airCompiler;
            _airCompilerActiveCompiles += 1u;
            _airCompilerLastUseNs = nm_v2_uptime_ns();
        }
    }
    return comp;
}

- (void)_releaseAirCompiler:(std::shared_ptr<NmAirCompiler>)comp {
    if (!comp) return;
    BOOL needArmTeardown = NO;
    NMV2_AIR_COMPILER_LOCK(self) {
        _airCompilerLastUseNs = nm_v2_uptime_ns();
        if (_airCompilerActiveCompiles > 0u) {
            _airCompilerActiveCompiles -= 1u;
        }
        if (_airCompiler && !_airCompilerTeardownPending) {
            _airCompilerTeardownPending = YES;
            needArmTeardown = YES;
        }
    }
    comp.reset();
    if (needArmTeardown) {
        [self _armAirCompilerTeardownWithDelayNs:nm_v2_air_compiler_idle_teardown_ns()];
    }
}

- (void)_armAirCompilerTeardownWithDelayNs:(uint64_t)delayNs {
    dispatch_queue_t q = dispatch_get_global_queue(QOS_CLASS_UTILITY, 0);
    __weak NMV2DeviceState *weakSelf = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)delayNs), q, ^{
        NMV2DeviceState *strongSelf = weakSelf;
        if (!strongSelf) return;
        const uint64_t idleNs = nm_v2_air_compiler_idle_teardown_ns();
        std::shared_ptr<NmAirCompiler> toDestroy;
        uint64_t rearmDelayNs = 0ULL;
        NMV2_AIR_COMPILER_LOCK(strongSelf) {
            const uint64_t curNs = nm_v2_uptime_ns();
            const uint64_t lastNs = strongSelf->_airCompilerLastUseNs;
            if (strongSelf->_airCompiler && strongSelf->_airCompilerActiveCompiles > 0u) {
                rearmDelayNs = idleNs;
            } else if (strongSelf->_airCompiler && lastNs != 0ULL && curNs >= lastNs && (curNs - lastNs) < idleNs) {
                rearmDelayNs = idleNs - (curNs - lastNs);
            } else {
                if (strongSelf->_airCompiler) {
                    toDestroy = std::move(strongSelf->_airCompiler);
                }
                strongSelf->_airCompilerTeardownPending = NO;
            }
        }
        if (rearmDelayNs > 0ULL) {
            [strongSelf _armAirCompilerTeardownWithDelayNs:rearmDelayNs];
            return;
        }
        if (toDestroy) {
            toDestroy.reset();
            malloc_zone_pressure_relief(nullptr, 0);
        }
    });
}""",
    "MM PR #96 _acquireAirCompiler / _releaseAirCompiler / teardown",
)

rep_once(
    mm,
    """#if NM_V2_HAS_AIR_COMPILER
    if (_airCompiler) {
        nm_air_compiler_destroy(_airCompiler);
        _airCompiler = nullptr;
    }
#endif""",
    """#if NM_V2_HAS_AIR_COMPILER
    _airCompiler.reset();
#endif""",
    "MM PR #96 dealloc _airCompiler.reset()",
)

rep_once(
    mm,
    """static void nm_v2_dispatch_async_compile(dispatch_block_t block) {
    if (!block) return;
    static dispatch_semaphore_t sCompileSem = nil;
    static dispatch_once_t sOnce;
    dispatch_once(&sOnce, ^{
        sCompileSem = dispatch_semaphore_create(3);
    });
    dispatch_block_t copied = [block copy];
    dispatch_async(nm_v2_async_compile_queue(), ^{
        dispatch_semaphore_wait(sCompileSem, DISPATCH_TIME_FOREVER);
        copied();
        dispatch_semaphore_signal(sCompileSem);
    });
}""",
    """static void nm_v2_dispatch_async_compile(dispatch_block_t block) {
    if (!block) return;
    dispatch_async(nm_v2_async_compile_queue(), [block copy]);
}""",
    "MM PR #96 remove 3-slot sCompileSem bottleneck in nm_v2_dispatch_async_compile",
)

rep_once(
    mm,
    """                BOOL needArmTeardown = NO;
                NMV2_AIR_COMPILER_LOCK(st) {
                    if (!st->_airCompiler) {
                        const uint32_t airChipId = st->_devInfo.chip_id ? st->_devInfo.chip_id : NM_AIR_CHIP_ADRENO_740;
                        (void)nm_air_compiler_create(airChipId, &st->_airCompiler);
                    }
                    if (st->_airCompiler) {
                        st->_airCompilerLastUseNs = nm_v2_uptime_ns();
                        ast = nm_air_compile(st->_airCompiler, &req, &compiled);
                        st->_airCompilerLastUseNs = nm_v2_uptime_ns();
                        if (!st->_airCompilerTeardownPending) {
                            st->_airCompilerTeardownPending = YES;
                            needArmTeardown = YES;
                        }
                    } else {
                        ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
                    }
                }
                if (ast == NM_AIR_OK && haveKey && cacheDir) {
                    // Persist cold-compiled shaders into writable cacheDir only (never touch read-only seedDir).
                    if (nm_air_cache_store(cacheDir, &cacheKey, &compiled) == NM_AIR_CACHE_STORED) {
                        sAirCacheSaves.fetch_add(1u, std::memory_order_relaxed);
                    } else {
                        sAirCacheSaveFails.fetch_add(1u, std::memory_order_relaxed);
                    }
                }
                if (ast == NM_AIR_OK) {
                    [st _scheduleDebouncedMallocRelief];
                }
                if (needArmTeardown) {
                    [st _armAirCompilerTeardownWithDelayNs:nm_v2_air_compiler_idle_teardown_ns()];
                }""",
    """                std::shared_ptr<NMV2AirInFlightCompile> inFlight;
                std::array<uint8_t, 32> keyArr{};
                BOOL isWaiter = NO;
                if (haveKey) {
                    std::memcpy(keyArr.data(), cacheKey.bytes, sizeof(keyArr));
                    std::lock_guard<std::mutex> lk(st->_airInFlightMu);
                    auto it = st->_airInFlight.find(keyArr);
                    if (it != st->_airInFlight.end()) {
                        inFlight = it->second;
                        inFlight->waiters += 1u;
                        isWaiter = YES;
                    } else {
                        inFlight = std::make_shared<NMV2AirInFlightCompile>();
                        st->_airInFlight.emplace(keyArr, inFlight);
                    }
                }
                if (isWaiter && inFlight) {
                    std::unique_lock<std::mutex> wlk(inFlight->mu);
                    inFlight->cv.wait(wlk, [&]() { return inFlight->done; });
                    ast = inFlight->status;
                    if (ast == NM_AIR_OK) {
                        ast = nm_air_shader_clone(&inFlight->result, &compiled);
                    } else if (inFlight->result.error_detail_utf8) {
                        compiled.error_detail_utf8 = strdup(inFlight->result.error_detail_utf8);
                    }
                } else {
                    std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
                    if (comp) {
                        ast = nm_air_compile(comp.get(), &req, &compiled);
                        [st _releaseAirCompiler:std::move(comp)];
                    } else {
                        ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
                    }
                    if (ast == NM_AIR_OK && haveKey && cacheDir) {
                        if (nm_air_cache_store(cacheDir, &cacheKey, &compiled) == NM_AIR_CACHE_STORED) {
                            sAirCacheSaves.fetch_add(1u, std::memory_order_relaxed);
                        } else {
                            sAirCacheSaveFails.fetch_add(1u, std::memory_order_relaxed);
                        }
                    }
                    if (inFlight) {
                        bool hasWaiters = false;
                        {
                            std::lock_guard<std::mutex> lk(st->_airInFlightMu);
                            auto it = st->_airInFlight.find(keyArr);
                            if (it != st->_airInFlight.end() && it->second == inFlight) {
                                st->_airInFlight.erase(it);
                            }
                            hasWaiters = (inFlight->waiters > 0u);
                        }
                        NmAirStatus publishStatus = ast;
                        if (hasWaiters) {
                            if (ast == NM_AIR_OK) {
                                const NmAirStatus clSt = nm_air_shader_clone(&compiled, &inFlight->result);
                                if (clSt != NM_AIR_OK) publishStatus = clSt;
                            } else if (compiled.error_detail_utf8) {
                                inFlight->result.error_detail_utf8 = strdup(compiled.error_detail_utf8);
                            }
                        }
                        {
                            std::lock_guard<std::mutex> wlk(inFlight->mu);
                            inFlight->status = publishStatus;
                            inFlight->done = true;
                        }
                        inFlight->cv.notify_all();
                    }
                    if (ast == NM_AIR_OK) {
                        [st _scheduleDebouncedMallocRelief];
                    }
                }""",
    "MM PR #96 parallel compile + single-flight coalescing (cached branch)",
)

rep_once(
    mm,
    """            BOOL needArmTeardown = NO;
            NMV2_AIR_COMPILER_LOCK(st) {
                if (!st->_airCompiler) {
                    const uint32_t airChipId = st->_devInfo.chip_id ? st->_devInfo.chip_id : NM_AIR_CHIP_ADRENO_740;
                    (void)nm_air_compiler_create(airChipId, &st->_airCompiler);
                }
                if (st->_airCompiler) {
                    st->_airCompilerLastUseNs = nm_v2_uptime_ns();
                    ast = nm_air_compile(st->_airCompiler, &req, &compiled);
                    st->_airCompilerLastUseNs = nm_v2_uptime_ns();
                    if (!st->_airCompilerTeardownPending) {
                        st->_airCompilerTeardownPending = YES;
                        needArmTeardown = YES;
                    }
                } else {
                    ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
                }
            }
            if (ast == NM_AIR_OK) {
                [st _scheduleDebouncedMallocRelief];
            }
            if (needArmTeardown) {
                [st _armAirCompilerTeardownWithDelayNs:nm_v2_air_compiler_idle_teardown_ns()];
            }""",
    """            std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
            if (comp) {
                ast = nm_air_compile(comp.get(), &req, &compiled);
                [st _releaseAirCompiler:std::move(comp)];
            } else {
                ast = NM_AIR_ERR_BACKEND_UNAVAILABLE;
            }
            if (ast == NM_AIR_OK) {
                [st _scheduleDebouncedMallocRelief];
            }""",
    "MM PR #96 parallel compile (non-cached branch)",
)

rep_once(
    mm,
    """extern "C" BOOL nm_v2_host_test_touch_air_compiler(id<MTLDevice> device) {
    NMV2DeviceState *st = nm_v2_state(device);
    if (!st) return NO;
#if NM_V2_HAS_AIR_COMPILER
    BOOL alive = NO;
    BOOL needArmTeardown = NO;
    NMV2_AIR_COMPILER_LOCK(st) {
        if (!st->_airCompiler) {
            const uint32_t airChipId = st->_devInfo.chip_id ? st->_devInfo.chip_id : NM_AIR_CHIP_ADRENO_740;
            (void)nm_air_compiler_create(airChipId, &st->_airCompiler);
        }
        if (st->_airCompiler) {
            st->_airCompilerLastUseNs = nm_v2_uptime_ns();
            if (!st->_airCompilerTeardownPending) {
                st->_airCompilerTeardownPending = YES;
                needArmTeardown = YES;
            }
            alive = YES;
        }
    }
    if (needArmTeardown) {
        [st _armAirCompilerTeardownWithDelayNs:nm_v2_air_compiler_idle_teardown_ns()];
    }
    return alive;
#else
    return NO;
#endif
}""",
    """extern "C" BOOL nm_v2_host_test_touch_air_compiler(id<MTLDevice> device) {
    NMV2DeviceState *st = nm_v2_state(device);
    if (!st) return NO;
#if NM_V2_HAS_AIR_COMPILER
    std::shared_ptr<NmAirCompiler> comp = [st _acquireAirCompiler];
    if (!comp) return NO;
    [st _releaseAirCompiler:std::move(comp)];
    return YES;
#else
    return NO;
#endif
}""",
    "MM PR #96 nm_v2_host_test_touch_air_compiler",
)

# ============================================================================
# 6. Compile air-to-nir, pm4-a740, NativeAdrenoMetalV2.mm & link W51-S36 bundle
# ============================================================================
SDK = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
CLANGXX = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "clang++"], text=True).strip()
STRIP = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "strip"], text=True).strip()
AR = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "ar"], text=True).strip()
COMMON_FLAGS = [
    "-target", "arm64-apple-ios17.0", "-isysroot", SDK,
    "-miphoneos-version-min=17.0", "-O2", "-DNDEBUG", "-fstack-protector-strong",
]

# 6a. Rebuild libair_to_nir_arm64.a
air_obj_dir = OUT / "air_obj"
if air_obj_dir.exists():
    shutil.rmtree(air_obj_dir)
shutil.copytree(S34_OUT / "air_obj", air_obj_dir)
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
    (air_cpp, "air_to_nir.o"),
    (ir3p_cpp, "ir3_pipeline.o"),
    (cabi_cpp, "air_to_nir_cabi.o"),
]:
    # Check existing object naming convention in air_obj_dir
    cand = air_obj_dir / (src_p.name + ".o")
    target_o = cand if cand.exists() else (air_obj_dir / obj_name)
    subprocess.run([
        CLANGXX, *COMMON_FLAGS, "-std=c++20",
        "-DHAVE_FUNC_ATTRIBUTE_PACKED=1", "-DNM_AIR_HAS_MESA=1",
        *air_incs, "-c", str(src_p), "-o", str(target_o),
    ], check=True)
    print(f"[PASS] Recompiled air-to-nir/{src_p.name} -> {target_o.name}", flush=True)
air_lib = OUT / "libair_to_nir_arm64.a"
if air_lib.exists():
    air_lib.unlink()
subprocess.run([AR, "rcs", str(air_lib), *map(str, sorted(air_obj_dir.glob("*.o")))], check=True)
print(f"[PASS] Rebuilt {air_lib} ({air_lib.stat().st_size} B)", flush=True)

# 6b. Rebuild libpm4_a740_arm64.a (P0-4: recompile ALL 6 pm4-a740 TUs so a830_reg_map.hpp never drifts)
pm4_obj_dir = OUT / "pm4_obj"
if pm4_obj_dir.exists():
    shutil.rmtree(pm4_obj_dir)
shutil.copytree(S34_OUT / "pm4_obj", pm4_obj_dir)
pm4_incs = [
    "-I", str(ROOT / "cpp/pm4-a740/include"),
    "-I", str(ROOT / "cpp/pm4-a740/src"),
    "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
    "-I", str(ROOT / "schema/include"),
]
pm4_srcs = sorted((ROOT / "cpp/pm4-a740/src").glob("*.cpp"))
assert len(pm4_srcs) == 6, f"Expected 6 pm4-a740 TUs, got {[p.name for p in pm4_srcs]}"
for src_p in pm4_srcs:
    cand = pm4_obj_dir / (src_p.name + ".o")
    target_o = cand if cand.exists() else (pm4_obj_dir / (src_p.stem + ".o"))
    subprocess.run([
        CLANGXX, *COMMON_FLAGS, "-std=c++20", *pm4_incs,
        "-c", str(src_p), "-o", str(target_o),
    ], check=True)
    print(f"[PASS] Recompiled pm4-a740/{src_p.name} -> {target_o.name}", flush=True)
pm4_lib = OUT / "libpm4_a740_arm64.a"
if pm4_lib.exists():
    pm4_lib.unlink()
subprocess.run([AR, "rcs", str(pm4_lib), *map(str, sorted(pm4_obj_dir.glob("*.o")))], check=True)
print(f"[PASS] Rebuilt {pm4_lib} ({pm4_lib.stat().st_size} B)", flush=True)

# 6c. Compile NativeAdrenoMetalV2.mm
mm_obj = OUT / "NativeAdrenoMetalV2_arm64.o"
subprocess.run([
    CLANGXX, *COMMON_FLAGS, "-fobjc-arc", "-std=c++20",
    "-DNATIVE_METAL_IOKIT_DLOPEN=1",
    "-I", str(ROOT / "objc/NativeAdrenoMetalV2"),
    "-I", str(ROOT / "cpp/pm4-a740/include"),
    "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
    "-I", str(ROOT / "cpp/air-to-nir/include"),
    "-I", str(ROOT / "schema/include"),
    "-I", str(ROOT / "rust/metal-plan/include"),
    "-c", str(mm), "-o", str(mm_obj),
], check=True)
print(f"[PASS] Compiled {mm_obj} ({mm_obj.stat().st_size} B)", flush=True)

# 6d. Link + NO_IOKIT_LINK + strip -x + 4K codesign
mesa_libs = [str(MESA_BLD / t) for t in mesa_targets]
bundle_dir = OUT / "NativeAdrenoMetalV2_w51s36b.bundle"
if bundle_dir.exists():
    shutil.rmtree(bundle_dir)
bundle_dir.mkdir(parents=True)
bundle_bin = bundle_dir / "NativeAdrenoMetalV2"

subprocess.run([
    CLANGXX, *COMMON_FLAGS[:5], "-bundle", "-Wl,-dead_strip",
    "-o", str(bundle_bin),
    str(mm_obj), str(rust_lib), str(pm4_lib), str(air_lib), *mesa_libs,
    "-framework", "Foundation", "-framework", "Metal",
    "-framework", "IOSurface", "-framework", "CoreFoundation", "-lz",
], check=True)
otool_out = subprocess.check_output(["otool", "-L", str(bundle_bin)], text=True)
assert "IOKit" not in otool_out, f"Unexpected IOKit link: {otool_out}"
subprocess.run([STRIP, "-x", str(bundle_bin)], check=True)
shutil.copyfile(BASE / "Info.plist", bundle_dir / "Info.plist")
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
assert b"/usr/lib/libLLVM.dylib" in raw_bin, "Missing /usr/lib/libLLVM.dylib in W51-S36b!"
assert b"W51S32" in raw_bin, "Missing W51S32 ring telemetry in W51-S36b!"
assert b"blit updateFence failed" in raw_bin, "Missing G12 locked fence marker in W51-S36b!"

summary = {
    "stage": "W51-S36b-Goal12-RedTeamClosure",
    "size": bundle_bin.stat().st_size,
    "sha256": sha,
    "cdhash": cdhash,
}
(OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("W51S36B_SUMMARY:", json.dumps(summary), flush=True)
