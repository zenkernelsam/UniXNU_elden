#!/usr/bin/env python3
"""Goal 14.2-Perf-B Wave w56c/w57c/w58c/w59c: m49 + shader_uses_any_shared-gated flatten + SSA-clean K-way prefetch.

Fixes TWO bugs found in w57b/w58b offline audit:
  1. `nir->info.shared_size` is 0u at line 3477 of ir3_pipeline.cpp; uses `shader_uses_any_shared(nir)`
     (checks shared_size, nir_var_mem_shared variables, and load/store/atomic_shared intrinsics).
  2. Removes `nir_lower_phis_to_regs_block(header_blk, true)` from opt_prefetch_k_flat_ro_loop
     (which left cloned fast_loop instructions referencing non-dominating load_reg defs in header_blk
     and never stored back-edge updates inside fast_loop).
     Instead uses explicit `iv_track` + `acc_reg[m]` registers strictly around fast_loop,
     stores tail-loop exits in `brk_blk`, replaces LCSSA exit phis with `load_reg`, and preserves
     100% SSA dominance across qguard (fast_loop) and tguard (tail loop).

K=1: flatten-only (shared-gated m56c, isolates 601 +10.85% from 401/406/504)
K=2/4/8: flatten + hoisted K-way pos[j + k*step] prefetch (overlaps Kx isam.v TP L1 latency!)
"""
import hashlib, json, os, pathlib, re, shutil, subprocess, sys

PF_K = int(sys.argv[1]) if len(sys.argv) > 1 else 4
UNROLL4_RO = os.environ.get("GB6_UNROLL4_RO", "0") == "1"
UNROLL4_RO_NOIF = os.environ.get("GB6_UNROLL4_RO_NOIF", "1") == "1"
assert PF_K in (1, 2, 4, 8), f"Unsupported PF_K={PF_K}"
TAG_MAP = {1: ("gb6w62", "p142bw62-noif1flat"),
           2: ("gb6w57c", "p142bw57c-flatpf2ok"),
           4: ("gb6w58c", "p142bw58c-flatpf4ok"),
           8: ("gb6w59c", "p142bw59c-flatpf8ok")}
TAG, REV = TAG_MAP[PF_K]

BASE = pathlib.Path.home() / "w51-nmv2-build-gb6"
ORIG_BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_SRC = ORIG_BASE / "mesa-26.2"
MESA_BLD = ORIG_BASE / "mesa-build-ios17-arm64"
OUT = BASE / "_out_gb6_sprint"

W49_SCRIPT = BASE / "build_gb6_p142b_w49_actual_mac.py"
W56_SCRIPT = BASE / "build_gb6_p142b_w56_mac.py"
IR3_CPP = ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp"
IR3_BAK = BASE / "ir3_pipeline.cpp.pre_gb6w42.bak"
AIR_CABI = ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
AIR_CABI_BAK = BASE / "air_to_nir_cabi.cpp.pre_gb6w14.bak"
MM_OBJ = OUT / "NativeAdrenoMetalV2_gb6w35_arm64.o"
PM4_LIB = OUT / "libpm4_a740_gb6w36.a"
AIR_OBJ_40 = OUT / "air_obj_gb6w40"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
INFO_PLIST = BASE / "Info.plist"

for p in (IR3_CPP, IR3_BAK, AIR_CABI_BAK, W49_SCRIPT, W56_SCRIPT, MM_OBJ, PM4_LIB, AIR_OBJ_40, RUST_LIB, INFO_PLIST):
    assert p.exists(), f"Missing {p}"

shutil.copy2(IR3_BAK, IR3_CPP)
shutil.copy2(AIR_CABI_BAK, AIR_CABI)


def rep_once(path: pathlib.Path, old: str, new: str, label: str):
    t = path.read_text("utf-8")
    n = t.count(old)
    assert n == 1, f"[{label}] expected 1, got {n}"
    path.write_text(t.replace(old, new, 1), "utf-8")
    print(f"[PATCH] {label}", flush=True)


# 0. Redline enforcement: force NM_AIR_OPT_UNROLL4_RO and UNROLL4_RO_NOIF default OFF (0) unless explicitly opted in.
print(f"[CFG] UNROLL4_RO={UNROLL4_RO} UNROLL4_RO_NOIF={UNROLL4_RO_NOIF}", flush=True)
for env_name, allow in (("NM_AIR_OPT_UNROLL4_RO", UNROLL4_RO), ("NM_AIR_OPT_UNROLL4_RO_NOIF", UNROLL4_RO_NOIF)):
    if not allow:
        t_ir = IR3_CPP.read_text("utf-8")
        t_new, cnt_u = re.subn(
            rf'(std::getenv\("{env_name}"\);\s*return\s+)!e\s*\|\|\s*!e\[0\]\s*\|\|\s*e\[0\]\s*!=\s*\'0\';',
            r"\1e && e[0] == '1';",
            t_ir, count=1, flags=re.S,
        )
        if cnt_u == 1:
            IR3_CPP.write_text(t_new, "utf-8")
            print(f"[REDLINE OK] {env_name} forced default OFF (0)", flush=True)
        else:
            assert re.search(rf'std::getenv\("{env_name}"\);\s*return\s+e\s*&&\s*e\[0\]\s*==\s*\'1\';', t_ir, re.S), \
                f"Unexpected {env_name} gate in IR3_BAK!"
            print(f"[REDLINE OK] {env_name} already default OFF (0)", flush=True)

# 1. m44
rep_once(
    IR3_CPP,
    "    if (has_any_write && (!allow_disjoint_ro_isam || has_device_barrier || has_global_or_unknown_store)) {\n"
    "        return;\n"
    "    }",
    "    if (nir->info.stage == MESA_SHADER_COMPUTE) {\n"
    "        bool cs_has_mem_barrier = false;\n"
    "        nir_foreach_function_impl (impl_mb, nir) {\n"
    "            nir_foreach_block (blk_mb, impl_mb) {\n"
    "                nir_foreach_instr (ins_mb, blk_mb) {\n"
    "                    if (ins_mb->type != nir_instr_type_intrinsic) continue;\n"
    "                    const nir_intrinsic_instr *ib = nir_instr_as_intrinsic(ins_mb);\n"
    "                    if (ib->intrinsic == nir_intrinsic_barrier &&\n"
    "                        (static_cast<uint32_t>(nir_intrinsic_memory_modes(ib)) &\n"
    "                         (nir_var_mem_shared | nir_var_mem_ssbo | nir_var_mem_global)) != 0u) {\n"
    "                        cs_has_mem_barrier = true;\n"
    "                        break;\n"
    "                    }\n"
    "                }\n"
    "                if (cs_has_mem_barrier) break;\n"
    "            }\n"
    "            if (cs_has_mem_barrier) break;\n"
    "        }\n"
    "        if (cs_has_mem_barrier) return;\n"
    "    }\n"
    "    if (has_any_write && (!allow_disjoint_ro_isam || has_device_barrier || has_global_or_unknown_store)) {\n"
    "        return;\n"
    "    }",
    "m44 skip RO_SSBO_ISAM on barrier CS",
)

# 2. m45
rep_once(
    IR3_CPP,
    "    struct ir3_shader_options sh_opts{};\n"
    "    // G12-IR3-MESA: Also force single wavesize (64) for Compute shaders using subgroups so\n"
    "    // >64-thread workgroups never truncate 64-bit simd_ballot() on 128-lane double waves.\n"
    "    if (((entry.stage == AirStage::Fragment || entry.stage == AirStage::Compute) && res.meta.uses_subgroups) ||\n"
    "        (s_small_tpg_single && override_tpg_total > 0ULL && override_tpg_total <= 64ULL)) {",
    "    bool cs_nosh_mem_bar = false;\n"
    "    if (entry.stage == AirStage::Compute && nir->info.shared_size == 0u) {\n"
    "        nir_foreach_function_impl(impl_b, nir) {\n"
    "            nir_foreach_block(blk_b, impl_b) {\n"
    "                nir_foreach_instr(ins_b, blk_b) {\n"
    "                    if (ins_b->type != nir_instr_type_intrinsic) continue;\n"
    "                    nir_intrinsic_instr *bi = nir_instr_as_intrinsic(ins_b);\n"
    "                    if (bi->intrinsic == nir_intrinsic_barrier &&\n"
    "                        (static_cast<uint32_t>(nir_intrinsic_memory_modes(bi)) &\n"
    "                         (nir_var_mem_shared | nir_var_mem_ssbo | nir_var_mem_global)) != 0u) {\n"
    "                        cs_nosh_mem_bar = true;\n"
    "                        break;\n"
    "                    }\n"
    "                }\n"
    "                if (cs_nosh_mem_bar) break;\n"
    "            }\n"
    "            if (cs_nosh_mem_bar) break;\n"
    "        }\n"
    "    }\n"
    "    struct ir3_shader_options sh_opts{};\n"
    "    // G12-IR3-MESA: Also force single wavesize (64) for Compute shaders using subgroups so\n"
    "    // >64-thread workgroups never truncate 64-bit simd_ballot() on 128-lane double waves.\n"
    "    if (((entry.stage == AirStage::Fragment || entry.stage == AirStage::Compute) && res.meta.uses_subgroups) ||\n"
    "        (s_small_tpg_single && override_tpg_total > 0ULL && override_tpg_total <= 64ULL) ||\n"
    "        cs_nosh_mem_bar) {",
    "m45 W64 on barrier CS with sh=0",
)

# 3. w49 coalesce
w49_src = W49_SCRIPT.read_text("utf-8")
m_coal = re.search(r"COALESCE_FN = r'''(.*?)'''", w49_src, re.S)
assert m_coal
rep_once(
    IR3_CPP,
    "void lower_ssbo_sub16_and_unaligned(nir_shader *nir) {\n",
    m_coal.group(1) + "void lower_ssbo_sub16_and_unaligned(nir_shader *nir) {\n    coalesce_ro_u8_ssbo_to_u16_vec(nir);\n",
    "w49 coalesce_ro_u8_ssbo_to_u16_vec",
)

# 4. w56 flatten nested ine gated strictly by shader_uses_any_shared(nir)
SHARED_HELPER = r'''
static bool shader_uses_any_shared(nir_shader *nir) {
    if (nir->info.shared_size > 0u) return true;
    nir_foreach_variable_with_modes(var, nir, nir_var_mem_shared) {
        (void)var;
        return true;
    }
    nir_foreach_function_impl(impl, nir) {
        nir_foreach_block(blk, impl) {
            nir_foreach_instr(ins, blk) {
                if (ins->type != nir_instr_type_intrinsic) continue;
                const nir_intrinsic_op op = nir_instr_as_intrinsic(ins)->intrinsic;
                if (op == nir_intrinsic_load_shared || op == nir_intrinsic_store_shared ||
                    op == nir_intrinsic_shared_atomic || op == nir_intrinsic_shared_atomic_swap) {
                    return true;
                }
            }
        }
    }
    return false;
}
'''

w56_src = W56_SCRIPT.read_text("utf-8")
m_flat = re.search(r"FLAT_NESTED_FN = r'''(.*?)'''", w56_src, re.S)
assert m_flat
flat_fn = m_flat.group(1).replace(
    "if (!s_enable || nir->info.stage != MESA_SHADER_COMPUTE) return false;",
    "if (!s_enable || nir->info.stage != MESA_SHADER_COMPUTE || !shader_uses_any_shared(nir)) return false;",
    1,
)
assert "!shader_uses_any_shared(nir)" in flat_fn

# 5. SSA-clean K-way hoisted prefetch (ZERO nir_lower_phis_to_regs_block!)
PREFETCH_FN = r'''
static bool opt_prefetch_k_flat_ro_loop_ssa(nir_shader *nir, const unsigned pf_k) {
    if (nir->info.stage != MESA_SHADER_COMPUTE || !shader_uses_any_shared(nir)) return false;
    if (pf_k != 2u && pf_k != 4u && pf_k != 8u) return false;

    static const bool s_debug = []() {
        const char *e = std::getenv("NM_AIR_DEBUG_FLATPF");
        return e && e[0] == '1';
    }();

    bool any_progress = false;
    nir_foreach_function_impl(impl, nir) {
        std::vector<nir_loop *> loops;
        collect_loops_in_cf_list(&impl->body, loops, true);
        if (loops.empty()) continue;
        nir_metadata_require(impl, nir_metadata_dominance);

        bool impl_changed = false;
        nir_builder b = nir_builder_create(impl);

        for (nir_loop *loop : loops) {
            // Exact flattened loop shape: [header_blk, comb_if, tail_blk, exit_if, empty_end]
            if (exec_list_length(&loop->body) != 5) continue;
            nir_cf_node *c0 = exec_node_data(nir_cf_node, exec_list_get_head(&loop->body), node);
            nir_cf_node *c1 = nir_cf_node_next(c0);
            nir_cf_node *c2 = nir_cf_node_next(c1);
            nir_cf_node *c3 = nir_cf_node_next(c2);
            nir_cf_node *c4 = nir_cf_node_next(c3);
            if (!c0 || !c1 || !c2 || !c3 || !c4) continue;
            if (c0->type != nir_cf_node_block || c1->type != nir_cf_node_if ||
                c2->type != nir_cf_node_block || c3->type != nir_cf_node_if ||
                c4->type != nir_cf_node_block) continue;

            nir_block *header_blk = nir_cf_node_as_block(c0);
            nir_if *comb_if = nir_cf_node_as_if(c1);
            nir_block *tail_blk = nir_cf_node_as_block(c2);
            nir_if *exit_if = nir_cf_node_as_if(c3);
            nir_block *end_blk = nir_cf_node_as_block(c4);
            if (!exec_list_is_empty(&end_blk->instr_list)) continue;

            auto is_single_break = [](struct exec_list *bl) -> bool {
                if (exec_list_length(bl) != 1) return false;
                nir_cf_node *n = exec_node_data(nir_cf_node, exec_list_get_head(bl), node);
                if (n->type != nir_cf_node_block) return false;
                nir_block *blk = nir_cf_node_as_block(n);
                nir_instr *f = nir_block_first_instr(blk);
                nir_instr *l = nir_block_last_instr(blk);
                return f && f == l && f->type == nir_instr_type_jump &&
                       nir_instr_as_jump(f)->type == nir_jump_break;
            };
            auto is_empty_cf = [](struct exec_list *el) -> bool {
                if (exec_list_length(el) != 1) return false;
                nir_cf_node *n = exec_node_data(nir_cf_node, exec_list_get_head(el), node);
                if (n->type != nir_cf_node_block) return false;
                return exec_list_is_empty(&nir_cf_node_as_block(n)->instr_list);
            };
            bool break_in_then = false;
            if (is_single_break(&exit_if->then_list) && is_empty_cf(&exit_if->else_list)) {
                break_in_then = true;
            } else if (is_single_break(&exit_if->else_list) && is_empty_cf(&exit_if->then_list)) {
                break_in_then = false;
            } else {
                continue;
            }

            // Require comb_if else_list to be strictly empty (identity when !comb)
            if (!is_empty_cf(&comb_if->else_list)) continue;
            nir_block *comb_else_blk = nir_if_first_else_block(comb_if);

            // Validate pre_blk and after_blk
            nir_cf_node *pre_cf = nir_cf_node_prev(&loop->cf_node);
            nir_cf_node *after_cf = nir_cf_node_next(&loop->cf_node);
            if (!pre_cf || pre_cf->type != nir_cf_node_block ||
                !after_cf || after_cf->type != nir_cf_node_block) continue;
            nir_block *pre_blk = nir_cf_node_as_block(pre_cf);
            nir_block *after_blk = nir_cf_node_as_block(after_cf);

            // Match exit condition: iv_next >= bound (or !(iv_next < bound))
            nir_def *cond_def = exit_if->condition.ssa;
            bool has_inot = false;
            nir_instr *cins = nir_def_instr(cond_def);
            if (cins && cins->type == nir_instr_type_alu &&
                nir_instr_as_alu(cins)->op == nir_op_inot &&
                nir_instr_as_alu(cins)->src[0].swizzle[0] == 0) {
                has_inot = true;
                cond_def = nir_instr_as_alu(cins)->src[0].src.ssa;
                cins = nir_def_instr(cond_def);
            }
            if (!cins || cins->type != nir_instr_type_alu) continue;
            nir_alu_instr *cmp_alu = nir_instr_as_alu(cins);
            if (cmp_alu->src[0].swizzle[0] != 0 || cmp_alu->src[1].swizzle[0] != 0) continue;
            const nir_op cmp_op = cmp_alu->op;
            if (cmp_op != nir_op_ult && cmp_op != nir_op_uge) continue;
            const bool break_when_true = (break_in_then != has_inot);
            if (!((cmp_op == nir_op_uge && break_when_true) ||
                  (cmp_op == nir_op_ult && !break_when_true))) continue;
            nir_def *lhs = cmp_alu->src[0].src.ssa;
            nir_def *bound_def = cmp_alu->src[1].src.ssa;
            if (!def_strictly_dominates_block(bound_def, pre_blk)) continue;

            // Match IV phi with invariant step
            nir_phi_instr *iv_phi = nullptr;
            nir_def *init_def = nullptr;
            nir_def *step_def = nullptr;
            nir_foreach_phi(phi, header_blk) {
                if (phi->def.bit_size != 32 || phi->def.num_components != 1) continue;
                if (exec_list_length(&phi->srcs) != 2) continue;
                nir_phi_src *isrc = nullptr, *bsrc = nullptr;
                nir_foreach_phi_src(ps, phi) {
                    if (ps->pred == pre_blk) isrc = ps;
                    else if (is_block_in_loop(ps->pred, loop)) bsrc = ps;
                }
                if (!isrc || !bsrc || !isrc->src.ssa || !bsrc->src.ssa) continue;
                if (!def_strictly_dominates_block(isrc->src.ssa, pre_blk)) continue;
                if (lhs != bsrc->src.ssa) continue;
                nir_instr *bins = nir_def_instr(bsrc->src.ssa);
                if (!bins || bins->type != nir_instr_type_alu) continue;
                nir_alu_instr *balu = nir_instr_as_alu(bins);
                if (balu->op != nir_op_iadd) continue;
                if (balu->src[0].swizzle[0] != 0 || balu->src[1].swizzle[0] != 0) continue;
                nir_def *sdef = nullptr;
                if (balu->src[0].src.ssa == &phi->def) sdef = balu->src[1].src.ssa;
                else if (balu->src[1].src.ssa == &phi->def) sdef = balu->src[0].src.ssa;
                if (!sdef || sdef->bit_size != 32 || sdef->num_components != 1) continue;
                if (!def_strictly_dominates_block(sdef, pre_blk)) continue;
                iv_phi = phi;
                init_def = isrc->src.ssa;
                step_def = sdef;
                break;
            }
            if (!iv_phi) continue;

            // Validate ALL non-IV header phis:
            //   - 2 srcs: (pre_blk -> init_m, tail_back -> tail_phi_m)
            //   - tail_phi_m is a 2-src phi in tail_blk with else_src == &data_phi_m->def!
            //   - tail_phi_m's then_src is defined inside comb_if->then_list (or dominates then_blk)
            struct DataPhiRec {
                nir_phi_instr *hphi;
                nir_phi_src *pre_src;
                nir_def *init_val;
                nir_phi_instr *tphi;
                nir_def *then_val;
                nir_def *reg;
            };
            std::vector<DataPhiRec> dphis;
            std::unordered_set<nir_def *> data_phi_defs;
            std::unordered_map<nir_def *, nir_def *> exit_val_to_reg;
            bool dphis_ok = true;

            nir_foreach_phi(phi, header_blk) {
                if (phi == iv_phi) continue;
                if (exec_list_length(&phi->srcs) != 2) { dphis_ok = false; break; }
                nir_phi_src *isrc = nullptr, *bsrc = nullptr;
                nir_foreach_phi_src(ps, phi) {
                    if (ps->pred == pre_blk) isrc = ps;
                    else if (is_block_in_loop(ps->pred, loop)) bsrc = ps;
                }
                if (!isrc || !bsrc || !isrc->src.ssa || !bsrc->src.ssa) { dphis_ok = false; break; }
                if (!def_strictly_dominates_block(isrc->src.ssa, pre_blk)) { dphis_ok = false; break; }
                nir_instr *bi = nir_def_instr(bsrc->src.ssa);
                if (!bi || bi->type != nir_instr_type_phi || bi->block != tail_blk) {
                    dphis_ok = false; break;
                }
                nir_phi_instr *tphi = nir_instr_as_phi(bi);
                if (exec_list_length(&tphi->srcs) != 2) { dphis_ok = false; break; }
                nir_def *tval = nullptr, *eval = nullptr;
                nir_foreach_phi_src(ps, tphi) {
                    if (ps->pred == comb_else_blk) eval = ps->src.ssa;
                    else tval = ps->src.ssa;
                }
                if (!tval || !eval || eval != &phi->def) { dphis_ok = false; break; }
                dphis.push_back(DataPhiRec{phi, isrc, isrc->src.ssa, tphi, tval, nullptr});
                data_phi_defs.insert(&phi->def);
            }
            if (!dphis_ok) continue;

            // Validate tail_blk contains ONLY matched tphis + pure ALU/const (no loads/stores/calls/barriers)
            std::unordered_set<nir_phi_instr *> matched_tphis;
            for (const auto &dr : dphis) matched_tphis.insert(dr.tphi);
            bool tail_ok = true;
            nir_foreach_instr(ins, tail_blk) {
                if (ins->type == nir_instr_type_phi) {
                    if (!matched_tphis.count(nir_instr_as_phi(ins))) { tail_ok = false; break; }
                } else if (ins->type != nir_instr_type_alu &&
                           ins->type != nir_instr_type_load_const &&
                           ins->type != nir_instr_type_undef) {
                    tail_ok = false; break;
                }
            }
            if (!tail_ok) continue;

            // Validate header_blk contains 1..2 RO loads + pure ALU/const/UBO/bindless
            std::vector<nir_instr *> hdr_loads;
            bool hdr_ok = true;
            nir_foreach_instr(ins, header_blk) {
                if (ins->type == nir_instr_type_phi) continue;
                if (ins->type == nir_instr_type_intrinsic) {
                    nir_intrinsic_op op = nir_instr_as_intrinsic(ins)->intrinsic;
                    if (op == nir_intrinsic_load_ssbo || op == nir_intrinsic_load_global) {
                        hdr_loads.push_back(ins);
                    } else if (op != nir_intrinsic_load_ubo && op != nir_intrinsic_load_ubo_vec4 &&
                               op != nir_intrinsic_bindless_resource_ir3) {
                        hdr_ok = false; break;
                    }
                } else if (ins->type != nir_instr_type_alu &&
                           ins->type != nir_instr_type_load_const &&
                           ins->type != nir_instr_type_undef) {
                    hdr_ok = false; break;
                }
            }
            if (!hdr_ok || hdr_loads.size() < 1u || hdr_loads.size() > 2u) continue;

            // Check comb_if body is pure RO + ALU (no nested loops/stores/barriers/atomics/jumps/calls)
            bool comb_ok = true;
            std::function<void(struct exec_list *)> chk_cf = [&](struct exec_list *lst) {
                foreach_list_typed(nir_cf_node, n, node, lst) {
                    if (n->type == nir_cf_node_loop) { comb_ok = false; return; }
                    if (n->type == nir_cf_node_if) {
                        chk_cf(&nir_cf_node_as_if(n)->then_list);
                        chk_cf(&nir_cf_node_as_if(n)->else_list);
                        continue;
                    }
                    nir_foreach_instr(ins, nir_cf_node_as_block(n)) {
                        if (ins->type == nir_instr_type_jump || ins->type == nir_instr_type_call) {
                            comb_ok = false; return;
                        }
                        if (ins->type == nir_instr_type_intrinsic) {
                            nir_intrinsic_op op = nir_instr_as_intrinsic(ins)->intrinsic;
                            if (op == nir_intrinsic_barrier ||
                                op == nir_intrinsic_store_ssbo || op == nir_intrinsic_store_global ||
                                op == nir_intrinsic_store_shared || op == nir_intrinsic_image_store ||
                                op == nir_intrinsic_bindless_image_store ||
                                op == nir_intrinsic_ssbo_atomic || op == nir_intrinsic_global_atomic ||
                                op == nir_intrinsic_shared_atomic ||
                                op == nir_intrinsic_ssbo_atomic_swap || op == nir_intrinsic_global_atomic_swap ||
                                op == nir_intrinsic_shared_atomic_swap) {
                                comb_ok = false; return;
                            }
                        }
                    }
                }
            };
            chk_cf(&comb_if->then_list);
            if (!comb_ok) continue;

            // Verify backward slice of hdr_loads inside header_blk does NOT depend on any data_phi!
            std::unordered_set<nir_instr *> load_slice;
            bool slice_ok = true;
            std::function<void(nir_def *)> mark_slice = [&](nir_def *d) {
                if (!d) return;
                if (data_phi_defs.count(d)) { slice_ok = false; return; }
                nir_instr *ins = nir_def_instr(d);
                if (!ins || ins->block != header_blk || ins->type == nir_instr_type_phi) return;
                if (!load_slice.insert(ins).second) return;
                nir_foreach_src(ins, [](nir_src *src, void *state) -> bool {
                    auto *fn = static_cast<std::function<void(nir_def *)> *>(state);
                    (*fn)(src->ssa);
                    return true;
                }, &mark_slice);
            };
            for (nir_instr *li : hdr_loads) {
                nir_def *ld = nir_instr_def(li);
                if (!ld) { slice_ok = false; break; }
                mark_slice(ld);
            }
            if (!slice_ok || load_slice.empty()) continue;

            // Also ensure comb_if->condition.ssa is defined in header_blk or strictly dominates loop
            nir_def *comb_cond = comb_if->condition.ssa;
            nir_instr *comb_cins = nir_def_instr(comb_cond);
            if (!comb_cins) continue;
            if (comb_cins->block != header_blk && !def_strictly_dominates_block(comb_cond, pre_blk)) continue;

            // Convert loop to LCSSA and verify EVERY exit phi corresponds to a matched tphi or lhs!
            nir_convert_loop_to_lcssa(loop);
            nir_block *brk_blk = break_in_then ? nir_if_first_then_block(exit_if) : nir_if_first_else_block(exit_if);
            std::unordered_set<nir_def *> allowed_exit_defs;
            allowed_exit_defs.insert(lhs);
            for (const auto &dr : dphis) allowed_exit_defs.insert(&dr.tphi->def);
            bool exit_ok = true;
            nir_foreach_phi(ephi, after_blk) {
                if (exec_list_length(&ephi->srcs) != 1) { exit_ok = false; break; }
                nir_phi_src *es = exec_node_data(nir_phi_src, exec_list_get_head(&ephi->srcs), node);
                if (es->pred != brk_blk || !allowed_exit_defs.count(es->src.ssa)) {
                    exit_ok = false; break;
                }
            }
            if (!exit_ok) continue;

            // Split header_blk non-phi instructions into load_instrs and math_instrs (preserving order)
            std::vector<nir_instr *> load_instrs, math_instrs;
            nir_foreach_instr(ins, header_blk) {
                if (ins->type == nir_instr_type_phi) continue;
                if (load_slice.count(ins)) load_instrs.push_back(ins);
                else math_instrs.push_back(ins);
            }

            // Ensure comb_then defs only escape via matched_tphis (otherwise cloning would drop them)
            bool then_escape = false;
            std::function<void(struct exec_list *)> chk_esc = [&](struct exec_list *lst) {
                foreach_list_typed(nir_cf_node, n, node, lst) {
                    if (n->type == nir_cf_node_if) {
                        chk_esc(&nir_cf_node_as_if(n)->then_list);
                        chk_esc(&nir_cf_node_as_if(n)->else_list);
                        continue;
                    }
                    nir_foreach_instr(ins, nir_cf_node_as_block(n)) {
                        nir_def *d = nir_instr_def(ins);
                        if (!d) continue;
                        nir_foreach_use(u, d) {
                            if (nir_src_is_if(u)) {
                                nir_if *uif = nir_src_use_if(u);
                                bool in_then = false;
                                for (nir_cf_node *p = uif ? uif->cf_node.parent : nullptr; p; p = p->parent) {
                                    if (p == &comb_if->cf_node) { in_then = true; break; }
                                    if (p == &loop->cf_node) break;
                                }
                                if (!in_then) { then_escape = true; return; }
                                continue;
                            }
                            nir_instr *ui = nir_src_use_instr(u);
                            if (ui->type == nir_instr_type_phi && matched_tphis.count(nir_instr_as_phi(ui))) continue;
                            // Check if ui is inside comb_if->then_list
                            bool in_then = false;
                            for (nir_cf_node *p = &ui->block->cf_node; p; p = p->parent) {
                                if (p == &comb_if->cf_node) { in_then = true; break; }
                                if (p == &loop->cf_node) break;
                            }
                            if (!in_then) { then_escape = true; return; }
                        }
                    }
                }
            };
            chk_esc(&comb_if->then_list);
            if (then_escape) continue;

            // --- ALL CHECKS PASSED: Build SSA/dominance-clean K-way prefetch fast_loop + guarded tail loop ---
            b.cursor = nir_before_cf_node(&loop->cf_node);
            nir_def *step_k = nir_imul_imm(&b, step_def, pf_k);
            nir_def *step_span = nir_imul_imm(&b, step_def, pf_k - 1u);
            nir_def *step_nz = nir_ine_imm(&b, step_def, 0);
            nir_def *step_no_ovf = nir_uge(&b, nir_imm_int(&b, 0xFFFFFFFFu / pf_k), step_def);
            nir_def *max_bound = nir_isub(&b, nir_imm_int(&b, 0xFFFFFFFFu), step_k);
            nir_def *bound_no_ovf = nir_uge(&b, max_bound, bound_def);
            nir_def *bound_gt_span = nir_ult(&b, step_span, bound_def);
            nir_def *fast_lim = nir_isub(&b, bound_def, step_span);
            nir_def *in_fast = nir_ult(&b, init_def, fast_lim);
            nir_def *can_fast = nir_iand(&b,
                nir_iand(&b, step_nz, step_no_ovf),
                nir_iand(&b, nir_iand(&b, bound_no_ovf, bound_gt_span), in_fast));

            // Allocate and initialize tracking regs BEFORE qguard
            nir_def *iv_track = nir_decl_reg(&b, 1, 32, 0);
            nir_store_reg(&b, init_def, iv_track);
            exit_val_to_reg[lhs] = iv_track;
            for (auto &dr : dphis) {
                dr.reg = nir_decl_reg(&b, dr.hphi->def.num_components, dr.hphi->def.bit_size, 0);
                nir_store_reg(&b, dr.init_val, dr.reg);
                exit_val_to_reg[&dr.tphi->def] = dr.reg;
            }

            // Replace LCSSA exit phis in after_blk with load_reg from iv_track / acc_reg[m]
            nir_foreach_phi_safe(ephi, after_blk) {
                nir_phi_src *es = exec_node_data(nir_phi_src, exec_list_get_head(&ephi->srcs), node);
                nir_def *ereg = exit_val_to_reg.at(es->src.ssa);
                nir_builder ba = nir_builder_at(nir_after_phis(after_blk));
                nir_def_rewrite_uses(&ephi->def, nir_load_reg(&ba, ereg));
                nir_instr_remove(&ephi->instr);
            }

            // Store tail loop's updated values into iv_track / acc_reg[m] inside brk_blk (before break)
            {
                nir_builder bb = nir_builder_at(nir_before_instr(nir_block_last_instr(brk_blk)));
                nir_store_reg(&bb, lhs, iv_track);
                for (const auto &dr : dphis) {
                    nir_store_reg(&bb, &dr.tphi->def, dr.reg);
                }
            }

            // Extract comb_if->then_list into a nir_cf_list for Mesa-valid cloning (exec_list != nir_cf_list!)
            nir_cf_list then_cf;
            const bool has_then_cf = !exec_list_is_empty(&comb_if->then_list);
            if (has_then_cf) {
                nir_cf_node *th_first = exec_node_data(nir_cf_node, exec_list_get_head(&comb_if->then_list), node);
                nir_cf_node *th_last = exec_node_data(nir_cf_node, exec_list_get_tail(&comb_if->then_list), node);
                nir_cf_extract(&then_cf, nir_before_cf_node(th_first), nir_after_cf_node(th_last));
            }

            // Build `if (can_fast) { loop { Kx loads -> Kx (math + comb_then store_reg) } }`
            b.cursor = nir_before_cf_node(&loop->cf_node);
            nir_if *qguard = nir_push_if(&b, can_fast);
            nir_loop *fast_loop = nir_push_loop(&b);
            nir_builder fb = nir_builder_at(nir_after_block(nir_loop_first_block(fast_loop)));

            nir_def *j_base = nir_load_reg(&fb, iv_track);
            std::vector<nir_def *> j_vals(pf_k);
            j_vals[0] = j_base;
            for (unsigned k = 1u; k < pf_k; ++k) {
                j_vals[k] = nir_iadd(&fb, j_vals[k - 1u], step_def);
            }

            std::vector<struct hash_table *> remaps(pf_k);
            for (unsigned k = 0u; k < pf_k; ++k) {
                remaps[k] = _mesa_pointer_hash_table_create(nullptr);
                _mesa_hash_table_insert(remaps[k], &iv_phi->def, j_vals[k]);
            }

            // PHASE 1: Emit ALL K load_stages back-to-back BEFORE any (sy) wait or branch!
            for (unsigned k = 0u; k < pf_k; ++k) {
                for (nir_instr *ins : load_instrs) {
                    nir_instr *cl = nir_instr_clone_deep(nir, ins, remaps[k]);
                    nir_instr_insert(nir_after_block(nir_loop_last_block(fast_loop)), cl);
                    if (nir_def *od = nir_instr_def(ins)) {
                        if (nir_def *nd = nir_instr_def(cl)) {
                            _mesa_hash_table_insert(remaps[k], od, nd);
                        }
                    }
                }
            }

            // PHASE 2: For each lane k = 0..K-1, load current acc_reg[m], emit math_stage, and
            // guarded comb_then writing updated acc_reg[m] directly (no phis, 100% SSA-valid!)
            auto remap_def = [](struct hash_table *ht, nir_def *d) -> nir_def * {
                struct hash_entry *he = _mesa_hash_table_search(ht, d);
                return he ? static_cast<nir_def *>(he->data) : d;
            };
            for (unsigned k = 0u; k < pf_k; ++k) {
                fb.cursor = nir_after_block(nir_loop_last_block(fast_loop));
                for (const auto &dr : dphis) {
                    nir_def *cur_v = nir_load_reg(&fb, dr.reg);
                    _mesa_hash_table_insert(remaps[k], &dr.hphi->def, cur_v);
                }
                for (nir_instr *ins : math_instrs) {
                    nir_instr *cl = nir_instr_clone_deep(nir, ins, remaps[k]);
                    nir_instr_insert(nir_after_block(nir_loop_last_block(fast_loop)), cl);
                    if (nir_def *od = nir_instr_def(ins)) {
                        if (nir_def *nd = nir_instr_def(cl)) {
                            _mesa_hash_table_insert(remaps[k], od, nd);
                        }
                    }
                }
                nir_def *ck_cond = remap_def(remaps[k], comb_cond);
                fb.cursor = nir_after_block(nir_loop_last_block(fast_loop));
                nir_if *ck = nir_push_if(&fb, ck_cond);
                if (has_then_cf) {
                    nir_cf_list_clone_and_reinsert(&then_cf, &ck->cf_node,
                                                   nir_after_block(nir_if_first_then_block(ck)), remaps[k]);
                }
                fb.cursor = nir_after_block(nir_if_last_then_block(ck));
                for (const auto &dr : dphis) {
                    nir_def *upd = remap_def(remaps[k], dr.then_val);
                    nir_store_reg(&fb, upd, dr.reg);
                }
                nir_pop_if(&fb, ck);
                _mesa_hash_table_destroy(remaps[k], nullptr);
            }

            // Restore comb_if->then_list for the original tail loop
            if (has_then_cf) {
                nir_cf_reinsert(&then_cf, nir_after_block(nir_if_first_then_block(comb_if)));
            }

            // Fast loop induction step + exit test
            fb.cursor = nir_after_block(nir_loop_last_block(fast_loop));
            nir_def *nxt_iv = nir_iadd(&fb, j_base, step_k);
            nir_store_reg(&fb, nxt_iv, iv_track);
            nir_def *keep_going = nir_ult(&fb, nxt_iv, fast_lim);
            nir_if *qexit = nir_push_if(&fb, nir_inot(&fb, keep_going));
            nir_jump(&fb, nir_jump_break);
            nir_pop_if(&fb, qexit);
            nir_pop_loop(&fb, fast_loop);
            nir_pop_if(&fb, qguard);

            // Wrap original tail loop in tguard: if (!can_fast || iv_track < bound_def)
            // Update tail loop header phi pre-edge inputs to load from iv_track / acc_reg[m]!
            nir_cf_list tail_wrap;
            nir_cf_extract(&tail_wrap, nir_before_cf_node(&loop->cf_node), nir_after_cf_node(&loop->cf_node));
            b.cursor = nir_after_cf_node(&qguard->cf_node);
            nir_if *tguard = nir_push_if(&b, nir_ior(&b, nir_inot(&b, can_fast),
                                                        nir_ult(&b, nir_load_reg(&b, iv_track), bound_def)));
            nir_block *t_entry = nir_if_first_then_block(tguard);
            b.cursor = nir_before_block(t_entry);
            nir_def *iv_t_init = nir_load_reg(&b, iv_track);
            std::vector<nir_def *> d_t_inits;
            d_t_inits.reserve(dphis.size());
            for (const auto &dr : dphis) {
                d_t_inits.push_back(nir_load_reg(&b, dr.reg));
            }
            nir_cf_reinsert(&tail_wrap, nir_after_block(t_entry));
            // Re-point header phi pre_blk sources to t_entry loads
            nir_foreach_phi_src(ps, iv_phi) {
                if (ps->pred == t_entry || ps->pred == pre_blk || !ps->pred || !is_block_in_loop(ps->pred, loop)) {
                    nir_src_rewrite(&ps->src, iv_t_init);
                    ps->pred = t_entry;
                }
            }
            for (size_t m = 0; m < dphis.size(); ++m) {
                nir_foreach_phi_src(ps, dphis[m].hphi) {
                    if (ps->pred == t_entry || ps->pred == pre_blk || !ps->pred || !is_block_in_loop(ps->pred, loop)) {
                        nir_src_rewrite(&ps->src, d_t_inits[m]);
                        ps->pred = t_entry;
                    }
                }
            }
            nir_pop_if(&b, tguard);

            impl_changed = true;
            any_progress = true;
            if (s_debug) {
                std::fprintf(stderr, "[NM_AIR_FLATPF] shader=%s pf_k=%u loads=%zu dphis=%zu\n",
                             (nir->info.name && nir->info.name[0]) ? nir->info.name : "<anon>",
                             pf_k, load_instrs.size(), dphis.size());
            }
            break;
        }
        if (impl_changed) {
            nir_lower_reg_intrinsics_to_ssa_impl(impl);
            (void)nir_progress(true, impl, nir_metadata_none);
        }
    }
    if (any_progress) {
        nir_opt_copy_prop(nir);
        nir_opt_constant_folding(nir);
        nir_opt_algebraic(nir);
        nir_opt_dce(nir);
        nir_opt_cse(nir);
        nir_opt_dead_cf(nir);
        nir_opt_remove_phis(nir);
    }
    return any_progress;
}
'''

rep_once(
    IR3_CPP,
    "bool opt_partial_unroll_4x(nir_shader *nir) {\n",
    SHARED_HELPER + "\n" + flat_fn + "\n" + PREFETCH_FN + "\nbool opt_partial_unroll_4x(nir_shader *nir) {\n",
    "insert shared_helper + flat_nested + opt_prefetch_k_flat_ro_loop_ssa",
)

prefetch_call = (f"        opt_prefetch_k_flat_ro_loop_ssa(nir, {PF_K}u);\n" if PF_K > 1 else "")
rep_once(
    IR3_CPP,
    "    if (opt_partial_unroll_4x(nir)) {\n",
    "    if (opt_flatten_nested_ro_ine_if_in_loops(nir)) {\n"
    "        for (int iter = 0; iter < 2; ++iter) {\n"
    "            bool p = false;\n"
    "            p |= nir_opt_copy_prop(nir);\n"
    "            p |= nir_opt_constant_folding(nir);\n"
    "            p |= nir_opt_algebraic(nir);\n"
    "            p |= nir_opt_dce(nir);\n"
    "            p |= nir_opt_cse(nir);\n"
    "            p |= nir_opt_dead_cf(nir);\n"
    "            p |= nir_opt_remove_phis(nir);\n"
    "            if (!p) break;\n"
    "        }\n"
    f"{prefetch_call}"
    "    }\n"
    "    if (opt_partial_unroll_4x(nir)) {\n",
    f"call flat_nested(shared-gated) + prefetch_ssa({PF_K})",
)

for inc in ("#include <unordered_map>", "#include <unordered_set>"):
    if inc not in IR3_CPP.read_text("utf-8"):
        rep_once(IR3_CPP, "#include <vector>\n", f"{inc}\n#include <vector>\n", f"add {inc}")

for suffix in ("aliasrt-preimm", "noaliasrt-preimm", "aliasrt-nopreimm", "noaliasrt-nopreimm"):
    old_r = f'"air-to-nir-v33s37b-a830-fatom-simd32-ldga1-uclz-varinf-{suffix}-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d"'
    new_r = f'"air-to-nir-v33s37f-{REV}-a830-fatom-simd32-ldga1-uclz-varinf-{suffix}-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d"'
    rep_once(AIR_CABI, old_r, new_r, f"rev {suffix}")

sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
clangxx = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "clang++"], text=True).strip()
ar_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "ar"], text=True).strip()
strip_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "strip"], text=True).strip()
common_flags = ["-target", "arm64-apple-ios17.0", "-isysroot", sdk, "-miphoneos-version-min=17.0", "-O2", "-DNDEBUG", "-fstack-protector-strong"]

air_obj_dir = OUT / f"air_obj_{TAG}"
if air_obj_dir.exists():
    shutil.rmtree(air_obj_dir)
shutil.copytree(AIR_OBJ_40, air_obj_dir)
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
for src_p, obj_name in [(IR3_CPP, "ir3_pipeline.o"), (AIR_CABI, "air_to_nir_cabi.o")]:
    subprocess.run([
        clangxx, *common_flags, "-std=c++20",
        "-DHAVE_FUNC_ATTRIBUTE_PACKED=1", "-DNM_AIR_HAS_MESA=1",
        *air_incs, "-c", str(src_p), "-o", str(air_obj_dir / obj_name),
    ], check=True)
    print(f"[PASS] Recompiled {obj_name}", flush=True)

air_lib = OUT / f"libair_to_nir_{TAG}.a"
if air_lib.exists():
    air_lib.unlink()
subprocess.run([ar_bin, "rcs", str(air_lib), *[str(p) for p in sorted(air_obj_dir.glob("*.o"))]], check=True)

mesa_targets = [
    "src/freedreno/ir3/libfreedreno_ir3.a", "src/freedreno/isa/libir3encode.a", "src/freedreno/isa/libir3decode.a",
    "src/freedreno/common/libfreedreno_common.a", "src/compiler/nir/libnir.a", "src/compiler/isaspec/libisaspec.a",
    "src/compiler/libcompiler.a", "src/util/libmesa_util.a", "src/c11/impl/libmesa_util_c11.a",
    "src/util/libmesa_util_simd.a", "src/util/blake3/libblake3.a",
]
mesa_libs = [str(MESA_BLD / t) for t in mesa_targets]
bundle_dir = OUT / f"NativeAdrenoMetalV2_{TAG}.bundle"
if bundle_dir.exists():
    shutil.rmtree(bundle_dir)
bundle_dir.mkdir(parents=True)
bundle_bin = bundle_dir / "NativeAdrenoMetalV2"
subprocess.run([
    clangxx, *common_flags[:5], "-bundle", "-Wl,-dead_strip", "-o", str(bundle_bin),
    str(MM_OBJ), str(RUST_LIB), str(PM4_LIB), str(air_lib), *mesa_libs,
    "-framework", "Foundation", "-framework", "Metal", "-framework", "IOSurface", "-framework", "CoreFoundation", "-lz",
], check=True)
subprocess.run([strip_bin, "-x", str(bundle_bin)], check=True)
shutil.copyfile(INFO_PLIST, bundle_dir / "Info.plist")
subprocess.run(["codesign", "--force", "--sign", "-", "--pagesize", "4096",
                "--identifier", "org.blu-sharky.NativeAdrenoMetalV2", str(bundle_dir)], check=True)
subprocess.run(["codesign", "--verify", "--strict", str(bundle_dir)], check=True)
cs_out = subprocess.check_output(["codesign", "-dvvv", str(bundle_dir)], stderr=subprocess.STDOUT, text=True)
cdhash = re.search(r"CDHash=([0-9a-f]{40})", cs_out).group(1)
raw_bin = bundle_bin.read_bytes()
sha = hashlib.sha256(raw_bin).hexdigest()
summary = {"stage": f"{TAG}-{REV}", "base": "gb6w49 (26,935 Valid)", "unroll4_ro": UNROLL4_RO, "air_patch": f"m49_shared_gated_flat_prefetch_ssa_{PF_K}", "size": len(raw_bin), "sha256": sha, "cdhash": cdhash}
(OUT / f"{TAG}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("SUMMARY:", json.dumps(summary), flush=True)
