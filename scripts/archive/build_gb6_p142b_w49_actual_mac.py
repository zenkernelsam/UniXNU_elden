#!/usr/bin/env python3
"""Goal 14.2-Perf-B Wave w49: m45 + coalesce_ro_u8_ssbo_to_u16_vec (isam.v u16x2/3/4).

Disassembly of gb6w4 CS dumps via /tmp/dis_ir3 proved:
  - 17/43 GB6 CS kernels emit scalar 1-byte-per-fetch `isam.v.base0 (u16)(x)`:
    cs_020_hysteresis (17), cs_034_compute_keypoints (13),
    cs_040_compute_disparity_buffer [504 Stereo Matching, 58.0%!] (11, 8 in 4x inner loop),
    cs_018_gradient (8), cs_032_fast_corners (6), cs_017_blur_gray (6),
    cs_037_convolve_1d_vertical_grayscale (6), cs_031_scale_pyramid (5),
    cs_036_convolve_1d_horizontal_grayscale (4), cs_024_image_rotate (4),
    cs_003_bilinear_grayscale (4), cs_038_calculate_descriptors (2), ...
  - Mesa ir3_nir.c:194 blocks vectorizing 8-bit load_ssbo, and NativeMetal's
    lower_ssbo_sub16_and_unaligned() lowers each 8-bit load independently onto the
    FMT6_16_UINT buffer descriptor (elem_size=2).
  - Coalescing adjacent RO/CAN_REORDER scalar u8 load_ssbo ops in the same basic block
    into a single u16 vec2/vec3/vec4 load_ssbo (span 1->nc=2, 2..3->nc=3, 4..5->nc=4)
    shrinks cs_040's 8 scalar (u16)(x) fetches in its 4x SAD loop down to 2 (u16)(xyz)
    fetches while using the exact existing FMT6_16_UINT descriptor (zero descriptor change,
    zero Mesa recompile, strict single variable over m45 24,788).
"""
import hashlib, json, pathlib, re, shutil, subprocess

TAG = "gb6w49"
REV = "p142bw49-u8vec"

BASE = pathlib.Path.home() / "w51-nmv2-build-gb6"
ORIG_BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_SRC = ORIG_BASE / "mesa-26.2"
MESA_BLD = ORIG_BASE / "mesa-build-ios17-arm64"
OUT = BASE / "_out_gb6_sprint"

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

shutil.copy2(IR3_BAK, IR3_CPP)
shutil.copy2(AIR_CABI_BAK, AIR_CABI)

def rep_once(path: pathlib.Path, old: str, new: str, label: str):
    t = path.read_text("utf-8")
    n = t.count(old)
    assert n == 1, f"[{label}] expected 1, got {n}"
    path.write_text(t.replace(old, new, 1), "utf-8")
    print(f"[PATCH] {label}", flush=True)

# 1. Exact proven m44 patch: skip RO_SSBO_ISAM on compute shaders with mem barrier.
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
    "skip RO_SSBO_ISAM on compute shaders with mem barrier (m44)",
)

# 2. Exact proven m45 patch: W64 on barrier compute shaders with sh==0.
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
    "IR3_SINGLE_ONLY for Compute with shared/ssbo/global barrier & sh=0 (m45)",
)

# 3. w49 single-variable addition: coalesce adjacent RO/CAN_REORDER scalar u8 load_ssbo -> u16 vec2/3/4.
COALESCE_FN = r'''
void coalesce_ro_u8_ssbo_to_u16_vec(nir_shader *nir) {
    static const bool s_enable = []() {
        const char *e = std::getenv("NM_AIR_COALESCE_U8_ISAM");
        return !e || !e[0] || e[0] != '0';
    }();
    if (!s_enable || nir->info.stage != MESA_SHADER_COMPUTE) return;

    struct AddTerm {
        const nir_def *def;
        int32_t coeff;
    };
    struct SlotKey {
        bool is_const = false;
        bool is_bindless = false;
        uint32_t desc_set = 0u;
        uint64_t val = 0ULL;
        const nir_def *ptr = nullptr;
        bool operator==(const SlotKey &o) const {
            if (is_const != o.is_const || is_bindless != o.is_bindless) return false;
            if (is_const) return val == o.val;
            if (is_bindless) return desc_set == o.desc_set && val == o.val;
            return ptr == o.ptr;
        }
    };
    struct LoadCand {
        nir_intrinsic_instr *intr;
        uint32_t order;
        SlotKey slot;
        std::vector<AddTerm> terms;
        int64_t const_sum;
    };

    auto make_slot_key = [](const nir_def *d) -> SlotKey {
        SlotKey k{};
        if (!d) return k;
        const nir_instr *ins = nir_def_instr(d);
        if (ins && ins->type == nir_instr_type_load_const) {
            k.is_const = true;
            k.val = nir_instr_as_load_const(ins)->value[0].u64;
            return k;
        }
        if (ins && ins->type == nir_instr_type_intrinsic) {
            const nir_intrinsic_instr *ri = nir_instr_as_intrinsic(ins);
            if (ri->intrinsic == nir_intrinsic_bindless_resource_ir3 &&
                nir_src_is_const(ri->src[0])) {
                k.is_bindless = true;
                k.desc_set = nir_intrinsic_desc_set(ri);
                k.val = nir_src_as_uint(ri->src[0]);
                return k;
            }
        }
        k.ptr = d;
        return k;
    };

    auto collect_terms = [](auto &&self, const nir_def *d, int32_t sign, int depth,
                            std::vector<AddTerm> &out, int64_t &const_sum) -> void {
        if (!d || d->bit_size != 32u || d->num_components != 1u) return;
        const nir_instr *ins = nir_def_instr(d);
        if (!ins || depth >= 6) {
            out.push_back(AddTerm{d, sign});
            return;
        }
        if (ins->type == nir_instr_type_load_const) {
            const int32_t v = static_cast<int32_t>(nir_instr_as_load_const(ins)->value[0].u32);
            if (v >= -65536 && v <= 65536) {
                const_sum += static_cast<int64_t>(sign) * static_cast<int64_t>(v);
                return;
            }
            out.push_back(AddTerm{d, sign});
            return;
        }
        if (ins->type == nir_instr_type_alu) {
            const nir_alu_instr *alu = nir_instr_as_alu(ins);
            if (alu->op == nir_op_mov) {
                self(self, alu->src[0].src.ssa, sign, depth + 1, out, const_sum);
                return;
            }
            if (alu->op == nir_op_iadd) {
                self(self, alu->src[0].src.ssa, sign, depth + 1, out, const_sum);
                self(self, alu->src[1].src.ssa, sign, depth + 1, out, const_sum);
                return;
            }
            if (alu->op == nir_op_isub) {
                self(self, alu->src[0].src.ssa, sign, depth + 1, out, const_sum);
                self(self, alu->src[1].src.ssa, -sign, depth + 1, out, const_sum);
                return;
            }
        }
        out.push_back(AddTerm{d, sign});
    };

    auto same_terms = [](const std::vector<AddTerm> &a, const std::vector<AddTerm> &b) -> bool {
        if (a.size() != b.size()) return false;
        for (size_t i = 0; i < a.size(); ++i) {
            if (a[i].def != b[i].def || a[i].coeff != b[i].coeff) return false;
        }
        return true;
    };

    bool any_changed = false;
    nir_foreach_function_impl (impl, nir) {
        bool impl_changed = false;
        nir_foreach_block (block, impl) {
            std::vector<LoadCand> cands;
            uint32_t ord = 0u;
            nir_foreach_instr (instr, block) {
                ++ord;
                if (instr->type != nir_instr_type_intrinsic) continue;
                nir_intrinsic_instr *intr = nir_instr_as_intrinsic(instr);
                if (intr->intrinsic != nir_intrinsic_load_ssbo) continue;
                if (intr->def.bit_size != 8u || intr->def.num_components != 1u) continue;
                const enum gl_access_qualifier acc = nir_intrinsic_access(intr);
                if ((acc & (ACCESS_NON_WRITEABLE | ACCESS_CAN_REORDER)) !=
                    (ACCESS_NON_WRITEABLE | ACCESS_CAN_REORDER)) continue;
                if ((acc & (ACCESS_COHERENT | ACCESS_VOLATILE | ACCESS_NON_UNIFORM)) != 0) continue;
                nir_def *off = intr->src[1].ssa;
                if (!off || off->bit_size != 32u || off->num_components != 1u) continue;

                LoadCand lc{};
                lc.intr = intr;
                lc.order = ord;
                lc.slot = make_slot_key(intr->src[0].ssa);
                lc.const_sum = 0;
                collect_terms(collect_terms, off, 1, 0, lc.terms, lc.const_sum);
                std::sort(lc.terms.begin(), lc.terms.end(), [](const AddTerm &x, const AddTerm &y) {
                    return reinterpret_cast<uintptr_t>(x.def) < reinterpret_cast<uintptr_t>(y.def);
                });
                std::vector<AddTerm> merged;
                merged.reserve(lc.terms.size());
                for (const auto &t : lc.terms) {
                    if (!merged.empty() && merged.back().def == t.def) {
                        merged.back().coeff += t.coeff;
                        if (merged.back().coeff == 0) merged.pop_back();
                    } else {
                        merged.push_back(t);
                    }
                }
                lc.terms.swap(merged);
                cands.push_back(std::move(lc));
            }
            if (cands.size() < 2u) continue;

            std::vector<bool> used(cands.size(), false);
            std::vector<nir_intrinsic_instr *> to_remove;
            for (size_t i = 0; i < cands.size(); ++i) {
                if (used[i]) continue;
                std::vector<size_t> group;
                group.push_back(i);
                used[i] = true;
                for (size_t j = i + 1; j < cands.size(); ++j) {
                    if (used[j]) continue;
                    if (cands[j].slot == cands[i].slot && same_terms(cands[j].terms, cands[i].terms)) {
                        group.push_back(j);
                        used[j] = true;
                    }
                }
                if (group.size() < 2u) continue;
                std::sort(group.begin(), group.end(), [&](size_t a, size_t b) {
                    if (cands[a].const_sum != cands[b].const_sum)
                        return cands[a].const_sum < cands[b].const_sum;
                    return cands[a].order < cands[b].order;
                });

                size_t p = 0;
                while (p < group.size()) {
                    const int64_t c_min = cands[group[p]].const_sum;
                    size_t q = p + 1;
                    while (q < group.size() && (cands[group[q]].const_sum - c_min) <= 5) {
                        ++q;
                    }
                    const int64_t c_max = cands[group[q - 1]].const_sum;
                    const int64_t span = c_max - c_min;
                    if ((q - p) >= 2u && span >= 1 && span <= 5) {
                        const unsigned nc = (span <= 1) ? 2u : ((span <= 3) ? 3u : 4u);
                        size_t earliest_idx = group[p];
                        for (size_t r = p + 1; r < q; ++r) {
                            if (cands[group[r]].order < cands[earliest_idx].order) {
                                earliest_idx = group[r];
                            }
                        }
                        nir_intrinsic_instr *earliest = cands[earliest_idx].intr;
                        const int64_t adj = c_min - cands[earliest_idx].const_sum;

                        nir_builder b = nir_builder_at(nir_before_instr(&earliest->instr));
                        nir_def *base_off = (adj == 0)
                            ? earliest->src[1].ssa
                            : nir_iadd_imm(&b, earliest->src[1].ssa, static_cast<int32_t>(adj));
                        nir_def *off_aligned = nir_iand_imm(&b, base_off, ~1u);
                        nir_def *byte_bit = nir_iand_imm(&b, base_off, 1u);
                        nir_def *shift = nir_ishl_imm(&b, byte_bit, 3u);

                        struct _nir_load_ssbo_indices idx{};
                        idx.access = static_cast<enum gl_access_qualifier>(
                            ACCESS_NON_WRITEABLE | ACCESS_CAN_REORDER);
                        idx.align_mul = 2u;
                        idx.align_offset = 0u;
                        nir_def *vec = _nir_build_load_ssbo(&b, nc, 16u, earliest->src[0].ssa, off_aligned, idx);

                        nir_def *u16[4]{};
                        for (unsigned k = 0u; k < nc; ++k) {
                            u16[k] = nir_channel(&b, vec, k);
                        }
                        nir_def *shifted_pair[3]{};
                        for (size_t r = p; r < q; ++r) {
                            const unsigned d = static_cast<unsigned>(cands[group[r]].const_sum - c_min);
                            const unsigned pair_idx = d / 2u;
                            if (!shifted_pair[pair_idx]) {
                                nir_def *lo = nir_u2u32(&b, u16[pair_idx]);
                                nir_def *hi = nir_u2u32(&b, u16[pair_idx + 1u]);
                                nir_def *packed = nir_ior(&b, lo, nir_ishl_imm(&b, hi, 16u));
                                shifted_pair[pair_idx] = nir_ushr(&b, packed, shift);
                            }
                            nir_def *w = shifted_pair[pair_idx];
                            if ((d & 1u) != 0u) {
                                w = nir_ushr_imm(&b, w, 8u);
                            }
                            nir_def *res_u8 = nir_u2u8(&b, w);
                            nir_def_rewrite_uses(&cands[group[r]].intr->def, res_u8);
                            to_remove.push_back(cands[group[r]].intr);
                        }
                        impl_changed = true;
                        any_changed = true;
                    }
                    p = q;
                }
            }
            for (nir_intrinsic_instr *rm : to_remove) {
                nir_instr_remove(&rm->instr);
            }
        }
        if (impl_changed) {
            (void)nir_progress(true, impl, nir_metadata_control_flow);
        }
    }

    if (any_changed) {
        nir_opt_copy_prop(nir);
        nir_opt_constant_folding(nir);
        nir_opt_algebraic(nir);
        nir_opt_cse(nir);
        nir_opt_dce(nir);
        nir_shader_gather_info(nir, nir_shader_get_entrypoint(nir));
    }
}

'''

rep_once(
    IR3_CPP,
    "void lower_ssbo_sub16_and_unaligned(nir_shader *nir) {\n",
    COALESCE_FN + "void lower_ssbo_sub16_and_unaligned(nir_shader *nir) {\n    coalesce_ro_u8_ssbo_to_u16_vec(nir);\n",
    "insert coalesce_ro_u8_ssbo_to_u16_vec before lower_ssbo_sub16_and_unaligned",
)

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
summary = {"stage": f"{TAG}-{REV}", "base": "gb6w45", "air_patch": "m45_plus_coalesce_ro_u8_ssbo_to_u16_vec", "size": len(raw_bin), "sha256": sha, "cdhash": cdhash}
(OUT / f"{TAG}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("SUMMARY:", json.dumps(summary), flush=True)
