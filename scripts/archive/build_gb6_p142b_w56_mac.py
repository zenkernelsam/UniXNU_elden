#!/usr/bin/env python3
"""Goal 14.2-Perf-B Wave w56: m49 + opt_flatten_nested_ro_ine_if_in_loops.

Targets cs_042_particle (601 Particle Physics, 56,033 vs Android 89,360):
  Original inner loop:
    if (j != i) {
        float2 pj = pos[j];             // RO, unwritten slot 2, always in-bounds (j < N)
        float d2 = dot(pi - pj, pi - pj);
        if (d2 < radius2) { ... }       // loads vel[j], rsq(d2), updates fx, fy, hit
        collided |= hit;
    }
  Because `if (j != i)` wraps a nested `if (d2 < radius2)`, `opt_flatten_ro_ine_guard_in_loops`
  skips it completely, leaving a divergent outer branch before the serial `isam.v pos[j]` -> `(sy)`
  stall. Flattening turns it into:
    float2 pj = pos[j];
    float d2 = dot(pi - pj, pi - pj);
    if ((j != i) && (d2 < radius2)) { ...; collided |= hit_t; }
  Strictly bit-identical (when j == i, inner body / rsq(0) / vel[i] never execute and all loop
  state is unchanged). Strictly single-variable over champion gb6w49 (26,935 Valid).
"""
import hashlib, json, pathlib, re, shutil, subprocess

TAG = "gb6w56"
REV = "p142bw56-flatine2"

BASE = pathlib.Path.home() / "w51-nmv2-build-gb6"
ORIG_BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_SRC = ORIG_BASE / "mesa-26.2"
MESA_BLD = ORIG_BASE / "mesa-build-ios17-arm64"
OUT = BASE / "_out_gb6_sprint"

# Reuse exact m49 base transformations cleanly from pre_gb6w42.bak
W49_SCRIPT = BASE / "build_gb6_p142b_w49_actual_mac.py"
IR3_CPP = ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp"
IR3_BAK = BASE / "ir3_pipeline.cpp.pre_gb6w42.bak"
AIR_CABI = ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
AIR_CABI_BAK = BASE / "air_to_nir_cabi.cpp.pre_gb6w14.bak"
MM_OBJ = OUT / "NativeAdrenoMetalV2_gb6w35_arm64.o"
PM4_LIB = OUT / "libpm4_a740_gb6w36.a"
AIR_OBJ_40 = OUT / "air_obj_gb6w40"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
INFO_PLIST = BASE / "Info.plist"

for p in (IR3_CPP, IR3_BAK, AIR_CABI_BAK, MM_OBJ, PM4_LIB, AIR_OBJ_40, RUST_LIB, INFO_PLIST):
    assert p.exists(), f"Missing {p}"

# First run exact m49 source patches from pre_gb6w42.bak
shutil.copy2(IR3_BAK, IR3_CPP)
shutil.copy2(AIR_CABI_BAK, AIR_CABI)

def rep_once(path: pathlib.Path, old: str, new: str, label: str):
    t = path.read_text("utf-8")
    n = t.count(old)
    assert n == 1, f"[{label}] expected 1, got {n}"
    path.write_text(t.replace(old, new, 1), "utf-8")
    print(f"[PATCH] {label}", flush=True)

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

# 3. w49 coalesce_ro_u8_ssbo_to_u16_vec — import exact block from W49 script text
w49_src = W49_SCRIPT.read_text("utf-8")
m_coal = re.search(r"COALESCE_FN = r'''(.*?)'''", w49_src, re.S)
assert m_coal, "Could not extract COALESCE_FN from w49 script"
rep_once(
    IR3_CPP,
    "void lower_ssbo_sub16_and_unaligned(nir_shader *nir) {\n",
    m_coal.group(1) + "void lower_ssbo_sub16_and_unaligned(nir_shader *nir) {\n    coalesce_ro_u8_ssbo_to_u16_vec(nir);\n",
    "w49 coalesce_ro_u8_ssbo_to_u16_vec",
)

# 4. w56 single-variable addition: opt_flatten_nested_ro_ine_if_in_loops
FLAT_NESTED_FN = r'''
static bool opt_flatten_nested_ro_ine_if_in_loops(nir_shader *nir) {
    static const bool s_enable = []() {
        const char *e = std::getenv("NM_AIR_FLATTEN_NESTED_INE");
        return !e || !e[0] || e[0] != '0';
    }();
    static const bool s_debug = []() {
        const char *e = std::getenv("NM_AIR_DEBUG_FLAT2");
        return e && e[0] == '1';
    }();
    if (!s_enable || nir->info.stage != MESA_SHADER_COMPUTE) return false;

    bool has_unknown_write = false;
    uint64_t written_ssbo_slots = 0ULL;
    nir_foreach_function_impl(impl, nir) {
        nir_foreach_block(block, impl) {
            nir_foreach_instr(instr, block) {
                if (instr->type != nir_instr_type_intrinsic) continue;
                nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
                switch (intr->intrinsic) {
                    case nir_intrinsic_store_ssbo: {
                        uint32_t slot = 0u;
                        if (extract_const_ssbo_slot(intr->src[1], slot)) {
                            written_ssbo_slots |= (1ULL << slot);
                        } else {
                            has_unknown_write = true;
                        }
                        break;
                    }
                    case nir_intrinsic_ssbo_atomic:
                    case nir_intrinsic_ssbo_atomic_swap: {
                        uint32_t slot = 0u;
                        if (extract_const_ssbo_slot(intr->src[0], slot)) {
                            written_ssbo_slots |= (1ULL << slot);
                        } else {
                            has_unknown_write = true;
                        }
                        break;
                    }
                    case nir_intrinsic_store_global: {
                        uint32_t va_slot = 0u;
                        if (try_extract_va_table_slot(intr->src[1].ssa, va_slot)) {
                            written_ssbo_slots |= (1ULL << va_slot);
                        } else {
                            has_unknown_write = true;
                        }
                        break;
                    }
                    case nir_intrinsic_store_global_ir3:
                    case nir_intrinsic_global_atomic:
                    case nir_intrinsic_global_atomic_swap:
                        has_unknown_write = true;
                        break;
                    default:
                        break;
                }
            }
        }
    }
    if (has_unknown_write) return false;

    std::function<bool(struct exec_list *)> cf_has_dev_barrier = [&](struct exec_list *lst) -> bool {
        foreach_list_typed(nir_cf_node, node, node, lst) {
            if (node->type == nir_cf_node_block) {
                nir_foreach_instr(ins, nir_cf_node_as_block(node)) {
                    if (ins->type != nir_instr_type_intrinsic) continue;
                    const nir_intrinsic_instr *intr = nir_instr_as_intrinsic(ins);
                    if (intr->intrinsic == nir_intrinsic_barrier &&
                        (static_cast<uint32_t>(nir_intrinsic_memory_modes(intr)) &
                         (nir_var_mem_ssbo | nir_var_mem_global)) != 0u) {
                        return true;
                    }
                }
            } else if (node->type == nir_cf_node_if) {
                nir_if *nif = nir_cf_node_as_if(node);
                if (cf_has_dev_barrier(&nif->then_list) || cf_has_dev_barrier(&nif->else_list)) return true;
            } else if (node->type == nir_cf_node_loop) {
                if (cf_has_dev_barrier(&nir_cf_node_as_loop(node)->body)) return true;
            }
        }
        return false;
    };

    auto is_ine_guard = [](nir_def *cond_ssa, bool body_is_then) -> bool {
        bool negated = false;
        nir_def *cur = cond_ssa;
        for (int depth = 0; depth < 4 && cur; ++depth) {
            nir_instr *ci = nir_def_instr(cur);
            if (!ci || ci->type != nir_instr_type_alu) return false;
            nir_alu_instr *calu = nir_instr_as_alu(ci);
            if (calu->op == nir_op_inot || calu->op == nir_op_b2b1) {
                if (calu->op == nir_op_inot) negated = !negated;
                cur = calu->src[0].src.ssa;
                continue;
            }
            if (calu->op == nir_op_ine) return (body_is_then != negated);
            if (calu->op == nir_op_ieq) return (body_is_then == negated);
            return false;
        }
        return false;
    };

    auto is_const_zero = [](const nir_def *d) -> bool {
        if (!d) return false;
        const nir_instr *ins = nir_def_instr(d);
        if (!ins || ins->type != nir_instr_type_load_const) return false;
        const nir_load_const_instr *lc = nir_instr_as_load_const(ins);
        for (unsigned c = 0; c < lc->def.num_components; ++c) {
            if (lc->value[c].u64 != 0ULL) return false;
        }
        return true;
    };

    auto is_ro_mem_ok = [&](nir_instr *ins, unsigned &ro_loads) -> bool {
        if (ins->type == nir_instr_type_jump || ins->type == nir_instr_type_call ||
            ins->type == nir_instr_type_tex || ins->type == nir_instr_type_phi) {
            return false;
        }
        if (ins->type == nir_instr_type_intrinsic) {
            nir_intrinsic_instr *intr = nir_instr_as_intrinsic(ins);
            if (intr->intrinsic == nir_intrinsic_load_ssbo) {
                uint32_t slot = 0u;
                if (!extract_const_ssbo_slot(intr->src[0], slot) ||
                    (written_ssbo_slots & (1ULL << slot)) != 0ULL) return false;
                ++ro_loads;
            } else if (intr->intrinsic == nir_intrinsic_load_global) {
                uint32_t va_slot = 0u;
                if (!try_extract_va_table_slot(intr->src[0].ssa, va_slot) ||
                    va_slot >= 64u || (written_ssbo_slots & (1ULL << va_slot)) != 0ULL) return false;
                ++ro_loads;
            } else if (intr->intrinsic != nir_intrinsic_load_ubo &&
                       intr->intrinsic != nir_intrinsic_load_ubo_vec4) {
                return false;
            }
        }
        return true;
    };

    auto is_pure_alu_or_const = [](const nir_instr *ins) -> bool {
        return ins->type == nir_instr_type_alu ||
               ins->type == nir_instr_type_load_const ||
               ins->type == nir_instr_type_undef;
    };

    bool any_progress = false;
    unsigned flat_cnt = 0u;
    nir_foreach_function_impl(impl, nir) {
        std::vector<nir_loop *> loops;
        collect_loops_in_cf_list(&impl->body, loops, true);
        if (loops.empty()) continue;

        bool impl_changed = false;
        nir_builder b = nir_builder_create(impl);

        for (nir_loop *loop : loops) {
            if (cf_has_dev_barrier(&loop->body)) continue;
            std::vector<nir_if *> outers;
            foreach_list_typed(nir_cf_node, node, node, &loop->body) {
                if (node->type == nir_cf_node_if) outers.push_back(nir_cf_node_as_if(node));
            }
            for (nir_if *outer : outers) {
                const bool t_len1 = exec_list_length(&outer->then_list) == 1;
                const bool e_len1 = exec_list_length(&outer->else_list) == 1;
                bool outer_body_is_then = false;
                struct exec_list *body_list = nullptr;
                nir_block *outer_empty = nullptr;
                if (e_len1 && exec_list_length(&outer->then_list) == 3) {
                    nir_cf_node *en = exec_node_data(nir_cf_node, exec_list_get_head(&outer->else_list), node);
                    if (en->type == nir_cf_node_block && exec_list_is_empty(&nir_cf_node_as_block(en)->instr_list)) {
                        outer_body_is_then = true;
                        body_list = &outer->then_list;
                        outer_empty = nir_cf_node_as_block(en);
                    }
                } else if (t_len1 && exec_list_length(&outer->else_list) == 3) {
                    nir_cf_node *tn = exec_node_data(nir_cf_node, exec_list_get_head(&outer->then_list), node);
                    if (tn->type == nir_cf_node_block && exec_list_is_empty(&nir_cf_node_as_block(tn)->instr_list)) {
                        outer_body_is_then = false;
                        body_list = &outer->else_list;
                        outer_empty = nir_cf_node_as_block(tn);
                    }
                }
                if (!body_list || !outer_empty) continue;
                if (!is_ine_guard(outer->condition.ssa, outer_body_is_then)) continue;

                // Body must be [prelude_blk, inner_if, post_blk]
                nir_cf_node *n0 = exec_node_data(nir_cf_node, exec_list_get_head(body_list), node);
                nir_cf_node *n1 = nir_cf_node_next(n0);
                nir_cf_node *n2 = nir_cf_node_next(n1);
                if (!n0 || !n1 || !n2 ||
                    n0->type != nir_cf_node_block ||
                    n1->type != nir_cf_node_if ||
                    n2->type != nir_cf_node_block) {
                    continue;
                }
                nir_block *prelude_blk = nir_cf_node_as_block(n0);
                nir_if *inner = nir_cf_node_as_if(n1);
                nir_block *post_blk = nir_cf_node_as_block(n2);

                // Validate prelude: 1..2 RO unwritten loads + pure ALU, <=32 non-const instrs
                unsigned pre_loads = 0u, pre_nc = 0u;
                bool pre_ok = true;
                nir_foreach_instr(ins, prelude_blk) {
                    if (!is_ro_mem_ok(ins, pre_loads)) { pre_ok = false; break; }
                    if (ins->type != nir_instr_type_load_const && ins->type != nir_instr_type_undef) ++pre_nc;
                }
                if (!pre_ok || pre_loads == 0u || pre_loads > 2u || pre_nc > 32u) continue;

                // Validate inner: single-block then and single-block else
                if (exec_list_length(&inner->then_list) != 1 || exec_list_length(&inner->else_list) != 1) continue;
                nir_cf_node *itn = exec_node_data(nir_cf_node, exec_list_get_head(&inner->then_list), node);
                nir_cf_node *ien = exec_node_data(nir_cf_node, exec_list_get_head(&inner->else_list), node);
                if (!itn || !ien || itn->type != nir_cf_node_block || ien->type != nir_cf_node_block) continue;
                nir_block *itb = nir_cf_node_as_block(itn);
                nir_block *ieb = nir_cf_node_as_block(ien);

                auto only_const_or_undef = [&](nir_block *blk) -> bool {
                    nir_foreach_instr(ins, blk) {
                        if (ins->type != nir_instr_type_load_const &&
                            ins->type != nir_instr_type_undef) {
                            if (ins->type == nir_instr_type_alu &&
                                nir_instr_as_alu(ins)->op == nir_op_mov) {
                                continue;
                            }
                            return false;
                        }
                    }
                    return true;
                };
                bool inner_body_is_then = true;
                nir_block *inner_body = nullptr;
                nir_block *inner_alt = nullptr;
                if (only_const_or_undef(ieb) && !only_const_or_undef(itb)) {
                    inner_body_is_then = true; inner_body = itb; inner_alt = ieb;
                } else if (only_const_or_undef(itb) && !only_const_or_undef(ieb)) {
                    inner_body_is_then = false; inner_body = ieb; inner_alt = itb;
                } else {
                    continue;
                }

                // inner_body must have only RO loads + pure ALU (no stores/barriers/atomics/jumps)
                unsigned body_loads = 0u;
                bool body_ok = true;
                nir_foreach_instr(ins, inner_body) {
                    if (!is_ro_mem_ok(ins, body_loads)) { body_ok = false; break; }
                }
                if (!body_ok) continue;

                // Validate post_blk: only 2-src phis (inner_body, inner_alt) + pure ALU/const/undef
                // Map every def in post_blk when taking inner_alt!
                std::unordered_map<const nir_def *, const nir_def *> alt_val;
                auto resolve_alt = [&](const nir_def *d) -> const nir_def * {
                    for (int k = 0; k < 4 && d; ++k) {
                        auto it = alt_val.find(d);
                        if (it != alt_val.end()) { d = it->second; continue; }
                        const nir_instr *ins = nir_def_instr(d);
                        if (ins && ins->type == nir_instr_type_alu &&
                            nir_instr_as_alu(ins)->op == nir_op_mov) {
                            d = nir_instr_as_alu(ins)->src[0].src.ssa;
                            continue;
                        }
                        break;
                    }
                    return d;
                };

                bool post_ok = true;
                nir_foreach_instr(ins, post_blk) {
                    if (ins->type == nir_instr_type_phi) {
                        nir_phi_instr *p = nir_instr_as_phi(ins);
                        if (exec_list_length(&p->srcs) != 2) { post_ok = false; break; }
                        const nir_def *bval = nullptr, *aval = nullptr;
                        nir_foreach_phi_src(ps, p) {
                            if (ps->pred == inner_body) bval = ps->src.ssa;
                            else if (ps->pred == inner_alt) aval = ps->src.ssa;
                        }
                        if (!bval || !aval) { post_ok = false; break; }
                        alt_val[&p->def] = resolve_alt(aval);
                    } else if (!is_pure_alu_or_const(ins)) {
                        post_ok = false;
                        break;
                    }
                }
                if (!post_ok) continue;

                // Verify outer_after_blk phis are ALL identities on inner_alt!
                nir_cf_node *next_cf = nir_cf_node_next(&outer->cf_node);
                if (!next_cf || next_cf->type != nir_cf_node_block) continue;
                nir_block *after_outer = nir_cf_node_as_block(next_cf);

                // Compute identity equivalence for simple ALU ops in post_blk
                nir_foreach_instr(ins, post_blk) {
                    if (ins->type != nir_instr_type_alu) continue;
                    nir_alu_instr *alu = nir_instr_as_alu(ins);
                    if (alu->op == nir_op_mov) {
                        alt_val[&alu->def] = resolve_alt(alu->src[0].src.ssa);
                    } else if (alu->op == nir_op_ior || alu->op == nir_op_iadd || alu->op == nir_op_ixor) {
                        const nir_def *s0 = resolve_alt(alu->src[0].src.ssa);
                        const nir_def *s1 = resolve_alt(alu->src[1].src.ssa);
                        if (is_const_zero(s0)) alt_val[&alu->def] = s1;
                        else if (is_const_zero(s1)) alt_val[&alu->def] = s0;
                    }
                }

                struct OuterPhiRec {
                    nir_phi_instr *phi;
                    nir_def *body_v;
                    nir_def *empty_v;
                };
                std::vector<OuterPhiRec> ophis;
                bool ophis_ok = true;
                nir_foreach_phi(op, after_outer) {
                    if (exec_list_length(&op->srcs) != 2) { ophis_ok = false; break; }
                    nir_def *bv = nullptr, *ev = nullptr;
                    nir_foreach_phi_src(ps, op) {
                        if (ps->pred == post_blk) bv = ps->src.ssa;
                        else if (ps->pred == outer_empty) ev = ps->src.ssa;
                    }
                    if (!bv || !ev) { ophis_ok = false; break; }
                    if (resolve_alt(bv) != resolve_alt(ev)) { ophis_ok = false; break; }
                    ophis.push_back(OuterPhiRec{op, bv, ev});
                }
                if (!ophis_ok) continue;

                // Ensure no def from inner_alt is used outside post_blk's phis
                bool alt_escape = false;
                nir_foreach_instr(ins, inner_alt) {
                    nir_def *d = nir_instr_def(ins);
                    if (!d) continue;
                    nir_foreach_use(u, d) {
                        if (nir_src_is_if(u) || nir_src_use_instr(u)->type != nir_instr_type_phi ||
                            nir_src_use_instr(u)->block != post_blk) {
                            alt_escape = true;
                            break;
                        }
                    }
                    if (alt_escape) break;
                }
                if (alt_escape) continue;

                // Safe! Ensure inner_body defs only used in inner_body / post_blk (checked: dominated by new_if?
                // post_blk moves into new_then; outer_phi srcs rewritten to np in join_blk!).
                // Perform rewrite:
                b.cursor = nir_before_cf_node(&outer->cf_node);
                nir_foreach_instr_safe(ins, prelude_blk) {
                    nir_instr_move(nir_before_cf_node(&outer->cf_node), ins);
                }
                nir_def *oc = outer_body_is_then ? outer->condition.ssa : nir_inot(&b, outer->condition.ssa);
                nir_def *ic = inner_body_is_then ? inner->condition.ssa : nir_inot(&b, inner->condition.ssa);
                nir_def *comb = nir_iand(&b, oc, ic);
                nir_if *new_if = nir_push_if(&b, comb);
                nir_pop_if(&b, new_if);
                nir_block *new_then = nir_if_first_then_block(new_if);
                nir_block *new_else = nir_if_first_else_block(new_if);
                nir_block *join_blk = nir_cf_node_as_block(nir_cf_node_next(&new_if->cf_node));

                // Move inner_body into new_then
                nir_foreach_instr_safe(ins, inner_body) {
                    nir_instr_move(nir_after_block(new_then), ins);
                }
                // Collapse post_blk phis to their inner_body values, then move post_blk instrs into new_then
                std::unordered_map<nir_def *, nir_def *> phi_to_body;
                nir_foreach_phi_safe(ip, post_blk) {
                    nir_def *bval = nullptr;
                    nir_foreach_phi_src(ps, ip) {
                        if (ps->pred == inner_body) bval = ps->src.ssa;
                    }
                    phi_to_body[&ip->def] = bval;
                    nir_def_rewrite_uses(&ip->def, bval);
                    nir_instr_remove(&ip->instr);
                }
                nir_foreach_instr_safe(ins, post_blk) {
                    nir_instr_move(nir_after_block(new_then), ins);
                }
                // Create replacement phis in join_blk with preds (new_then, new_else)
                for (const auto &r : ophis) {
                    nir_def *bv = r.body_v;
                    auto it = phi_to_body.find(bv);
                    if (it != phi_to_body.end()) bv = it->second;
                    nir_phi_instr *np = nir_phi_instr_create(nir);
                    nir_def_init(&np->instr, &np->def, r.phi->def.num_components, r.phi->def.bit_size);
                    nir_phi_instr_add_src(np, new_then, bv);
                    nir_phi_instr_add_src(np, new_else, r.empty_v);
                    nir_instr_insert(nir_before_block(join_blk), &np->instr);
                    nir_def_rewrite_uses(&r.phi->def, &np->def);
                    nir_instr_remove(&r.phi->instr);
                }
                nir_cf_node_remove(&outer->cf_node);
                impl_changed = true;
                any_progress = true;
                ++flat_cnt;
                if (s_debug) {
                    std::fprintf(stderr, "[NM_AIR_FLAT2] shader=%s flattened_nested=%u\n",
                                 (nir->info.name && nir->info.name[0]) ? nir->info.name : "<anon>",
                                 flat_cnt);
                }
                break; // CFG mutated; handle 1 outer_if per loop safely
            }
        }
        if (impl_changed) {
            (void)nir_progress(true, impl, nir_metadata_none);
        }
    }
    return any_progress;
}
'''

rep_once(
    IR3_CPP,
    "bool opt_partial_unroll_4x(nir_shader *nir) {\n",
    FLAT_NESTED_FN + "\nbool opt_partial_unroll_4x(nir_shader *nir) {\n",
    "insert opt_flatten_nested_ro_ine_if_in_loops",
)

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
    "    }\n"
    "    if (opt_partial_unroll_4x(nir)) {\n",
    "call opt_flatten_nested_ro_ine_if_in_loops before opt_partial_unroll_4x",
)

# Check <unordered_map> is included
if "#include <unordered_map>" not in IR3_CPP.read_text("utf-8"):
    rep_once(IR3_CPP, "#include <vector>\n", "#include <unordered_map>\n#include <vector>\n", "add <unordered_map>")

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
summary = {"stage": f"{TAG}-{REV}", "base": "gb6w49 (26,935 Valid)", "air_patch": "m49_plus_flatten_nested_ro_ine_if", "size": len(raw_bin), "sha256": sha, "cdhash": cdhash}
(OUT / f"{TAG}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("SUMMARY:", json.dumps(summary), flush=True)
