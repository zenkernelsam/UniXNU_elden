import hashlib, json, pathlib, re, shutil, subprocess, sys

# Usage: build_gb6_p6_mac.py <tag> <rev_mid> <comma_flags>
# flags subset of: pack_uchar4, fp32_noshared, fp32_small_vec4, wg_invariant
TAG = sys.argv[1]
REV = sys.argv[2]
FLAGS = set(x.strip() for x in sys.argv[3].split(",") if x.strip())

BASE = pathlib.Path.home() / "w51-nmv2-build-gb6"
ORIG_BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_SRC = ORIG_BASE / "mesa-26.2"
MESA_BLD = ORIG_BASE / "mesa-build-ios17-arm64"
S37B_OUT = BASE / "_out_w51s37_base"
OUT = BASE / "_out_gb6_sprint"
OUT.mkdir(parents=True, exist_ok=True)

MM = ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
MM_BAK = BASE / "NativeAdrenoMetalV2.mm.pre_gb6w4.bak"
EMITTER = ROOT / "cpp/pm4-a740/src/emitter.cpp"
EMITTER_BAK = BASE / "emitter.cpp.pre_gb6w8.bak"
IB = ROOT / "cpp/pm4-a740/src/ib_writer.cpp"
IB_BAK = BASE / "ib_writer.cpp.pre_gb6w13.bak"
IR3_PIPE = ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp"
IR3_PIPE_BAK = BASE / "ir3_pipeline.cpp.pre_gb6w14.bak"
AIR_CABI = ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
AIR_CABI_BAK = BASE / "air_to_nir_cabi.cpp.pre_gb6w14.bak"
AIR_CPP = ROOT / "cpp/air-to-nir/src/air_to_nir.cpp"
AIR_CPP_BAK = BASE / "air_to_nir.cpp.pre_gb6w19.bak"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
INFO_PLIST = BASE / "Info.plist"

for dst, src in ((MM, MM_BAK), (EMITTER, EMITTER_BAK), (IB, IB_BAK), (IR3_PIPE, IR3_PIPE_BAK), (AIR_CABI, AIR_CABI_BAK), (AIR_CPP, AIR_CPP_BAK)):
    shutil.copy2(src, dst)

def rep_re_once(path, pat, repl, label):
    txt = path.read_text("utf-8")
    new_txt, n = re.subn(pat, repl, txt, count=2, flags=re.S)
    assert n == 1, f"[{label}] expected 1 regex match, got {n}"
    path.write_text(new_txt, "utf-8")
    print(f"[PATCH] {label}", flush=True)

# 1. Sound opt_lower_addr_imul_to_24bit() from gb6w14
rep_re_once(
    IR3_PIPE,
    r"case nir_op_imax:\s*return \(nir_src_is_const\(alu->src\[0\]\.src\).*?;",
    "case nir_op_imax:\n                    return is_known_nonneg_24bit_index(alu->src[0].src.ssa, depth + 1) &&\n                           is_known_nonneg_24bit_index(alu->src[1].src.ssa, depth + 1);",
    "imax upper-bound soundness",
)
rep_re_once(
    IR3_PIPE,
    r"if \(\(wgid0 && wgs1\) \|\| \(wgid1 && wgs0\) \|\| lid0 \|\| lid1\) \{",
    "if ((wgid0 && wgs1) || (wgid1 && wgs0) ||\n                    (lid0 && is_known_nonneg_24bit_index(s1, 0)) ||\n                    (lid1 && is_known_nonneg_24bit_index(s0, 0))) {",
    "lid umul24 companion bound",
)
rep_re_once(
    IR3_PIPE,
    r"if \(imul_flows_safely_to_addr\(&alu->def\)\) \{\s*if \(is_known_nonneg_24bit_index\(s0, 0\) &&\s*is_known_nonneg_24bit_index\(s1, 0\)\) \{\s*alu->op = nir_op_umul24;\s*\+\+cnt_umul24;\s*\} else \{\s*alu->op = nir_op_imul24;\s*\+\+cnt_imul24;\s*\}\s*impl_changed = true;\s*any_progress = true;\s*\}",
    "if (imul_flows_safely_to_addr(&alu->def)) {\n                    if (is_known_nonneg_24bit_index(s0, 0) &&\n                        is_known_nonneg_24bit_index(s1, 0)) {\n                        alu->op = nir_op_umul24;\n                        ++cnt_umul24;\n                        impl_changed = true;\n                        any_progress = true;\n                    }\n                }",
    "remove unsound imul24 fallback",
)

# 2. Selective Phase 6 compute defaults
if "fp32_noshared" in FLAGS:
    rep_re_once(IR3_PIPE,
        r"const bool allow_fp32_noshared = \(env_fp32_nosh && env_fp32_nosh\[0\] == '1'\);",
        "const bool allow_fp32_noshared = (!env_fp32_nosh || !env_fp32_nosh[0] || env_fp32_nosh[0] != '0');",
        "FP32_NOSHARED=1")
if "fp32_small_vec4" in FLAGS:
    rep_re_once(IR3_PIPE,
        r"const bool allow_fp32_small_vec4 = \(env_fp32_small_v4 && env_fp32_small_v4\[0\] == '1'\);",
        "const bool allow_fp32_small_vec4 = (!env_fp32_small_v4 || !env_fp32_small_v4[0] || env_fp32_small_v4[0] != '0');",
        "FP32_SMALL_VEC4=1")
if "wg_invariant" in FLAGS:
    rep_re_once(IR3_PIPE,
        r"const bool allow_wg_inv_isam = \(env_wg_inv && env_wg_inv\[0\] == '1'\);",
        "const bool allow_wg_inv_isam = (!env_wg_inv || !env_wg_inv[0] || env_wg_inv[0] != '0');",
        "WG_INVARIANT=1")
if "pack_uchar4" in FLAGS:
    rep_re_once(AIR_CPP,
        r'(std::getenv\("NM_AIR_PACK_UCHAR4_STORE"\);\s*)return e && e\[0\] == \'1\';',
        r"\1return !e || !e[0] || e[0] != '0';",
        "PACK_UCHAR4_STORE=1")

if "ro_global_perslot" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'std::getenv\("NM_AIR_RO_GLOBAL_PER_SLOT"\);\s*return e && e\[0\] == .1.;',
        "std::getenv(\"NM_AIR_RO_GLOBAL_PER_SLOT\");\n        return !e || !e[0] || e[0] != '0';",
        "RO_GLOBAL_PER_SLOT=1")
if "unroll_wide4" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'(std::getenv\("NM_AIR_UNROLL_RO_WIDE_FACTOR"\);\s*if \(e && e\[0\] == .4.\) return 4u;\s*)return 2u;',
        "\\1if (e && e[0] == '2') return 2u; return 4u;",
        "UNROLL_RO_WIDE_FACTOR=4")
if "unroll4_ro" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'std::getenv\("NM_AIR_OPT_UNROLL4_RO"\);\s*return e && e\[0\] == .1.;',
        "std::getenv(\"NM_AIR_OPT_UNROLL4_RO\");\n        return !e || !e[0] || e[0] != '0';",
        "OPT_UNROLL4_RO=1")

if "unroll_wide_max24" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'if \(has_wide_ro_load && loop_nonconst_cnt >= 10u && s_wide_factor == 2u\) \{',
        "if (has_wide_ro_load && loop_nonconst_cnt >= 24u && s_wide_factor == 2u) {",
        "UNROLL_WIDE_MAX=24")
if "unroll_wide_max18" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'if \(has_wide_ro_load && loop_nonconst_cnt >= 10u && s_wide_factor == 2u\) \{',
        "if (has_wide_ro_load && loop_nonconst_cnt >= 18u && s_wide_factor == 2u) {",
        "UNROLL_WIDE_MAX=18")
if "unroll_wide_1load" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'bool has_wide_ro_load = false;',
        "unsigned wide_ro_load_cnt = 0u; bool has_wide_ro_load = false;",
        "WIDE_CNT decl")
    rep_re_once(IR3_PIPE,
        r'has_wide_ro_load = true;',
        "has_wide_ro_load = true; ++wide_ro_load_cnt;",
        "WIDE_CNT inc")
    rep_re_once(IR3_PIPE,
        r'if \(has_wide_ro_load && loop_nonconst_cnt >= 10u && s_wide_factor == 2u\) \{',
        "if (has_wide_ro_load && (wide_ro_load_cnt >= 2u || loop_nonconst_cnt >= 24u) && s_wide_factor == 2u) {",
        "UNROLL_WIDE_1LOAD_24")

if "unroll_ro_if_only" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'std::getenv\("NM_AIR_OPT_UNROLL4_RO"\);\s*return e && e\[0\] == .1.;',
        "std::getenv(\"NM_AIR_OPT_UNROLL4_RO\");\n        return !e || !e[0] || e[0] != '0';",
        "ROIF_ONLY OPT_UNROLL4_RO=1")
    rep_re_once(IR3_PIPE,
        r'if \(gate_ro_noif\) \{\s*static const uint32_t s_wide_factor',
        "if (ro_only) {\n                static const uint32_t s_wide_factor",
        "ROIF_ONLY gate->ro_only")
    rep_re_once(IR3_PIPE,
        r'bool has_wide_ro_load = false;',
        "bool has_wide_ro_load = false; bool body_has_if = false;",
        "ROIF_ONLY decl body_has_if")
    rep_re_once(IR3_PIPE,
        r'nir_if \*nif = nir_cf_node_as_if\(node\);(\s*count_wide\(&nif->then_list\);)',
        "nir_if *nif = nir_cf_node_as_if(node); if (nif != exit_if) body_has_if = true;\\1",
        "ROIF_ONLY set body_has_if")
    rep_re_once(IR3_PIPE,
        r'if \(has_wide_ro_load && loop_nonconst_cnt >= 10u && s_wide_factor == 2u\) \{',
        "if (has_wide_ro_load && !body_has_if && loop_nonconst_cnt >= 10u && s_wide_factor == 2u) {",
        "ROIF_ONLY keep no-if wide loops at 2x")

if "unroll_wide4_keep_128" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'intr->def\.num_components >= 2u\)',
        "(intr->def.num_components * intr->def.bit_size) >= 128u)",
        "WIDE4_KEEP_128")
if "unroll_wide4_keep_tex" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'if \(ins->type == nir_instr_type_intrinsic\) \{\s*nir_intrinsic_instr \*intr = nir_instr_as_intrinsic\(ins\);\s*if \(\(intr->intrinsic == nir_intrinsic_load_ssbo \|\|\s*intr->intrinsic == nir_intrinsic_load_global\) &&\s*intr->def\.num_components >= 2u\) \{\s*has_wide_ro_load = true;\s*\}\s*\}',
        "if (ins->type == nir_instr_type_tex) { has_wide_ro_load = true; }",
        "WIDE4_KEEP_TEX")

if "unroll_wide4_keep_128_or_tex" in FLAGS:
    rep_re_once(IR3_PIPE,
        r'if \(ins->type == nir_instr_type_intrinsic\) \{\s*nir_intrinsic_instr \*intr = nir_instr_as_intrinsic\(ins\);\s*if \(\(intr->intrinsic == nir_intrinsic_load_ssbo \|\|\s*intr->intrinsic == nir_intrinsic_load_global\) &&\s*intr->def\.num_components >= 2u\) \{\s*has_wide_ro_load = true;\s*\}\s*\}',
        "if (ins->type == nir_instr_type_tex) { has_wide_ro_load = true; } else if (ins->type == nir_instr_type_intrinsic) { nir_intrinsic_instr *intr = nir_instr_as_intrinsic(ins); if ((intr->intrinsic == nir_intrinsic_load_ssbo || intr->intrinsic == nir_intrinsic_load_global) && (intr->def.num_components * intr->def.bit_size) >= 128u) { has_wide_ro_load = true; } }",
        "WIDE4_KEEP_128_OR_TEX")

# 3. Bump compiler revision & build tag
for suffix in ("aliasrt-preimm", "noaliasrt-preimm", "aliasrt-nopreimm", "noaliasrt-nopreimm"):
    old_r = f'"air-to-nir-v33s37b-a830-fatom-simd32-ldga1-uclz-varinf-{suffix}-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d"'
    new_r = f'"air-to-nir-v33s37f-{REV}-a830-fatom-simd32-ldga1-uclz-varinf-{suffix}-t2clamp+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d"'
    rep_re_once(AIR_CABI, re.escape(old_r), new_r, f"rev {suffix}")
rep_re_once(MM, re.escape('#define NM_V2_BUILD_TAG "W51-S37c"'), f'#define NM_V2_BUILD_TAG "W51-S37f-{REV}"', "MM build tag")

sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
clangxx = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "clang++"], text=True).strip()
ar_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "ar"], text=True).strip()
strip_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "strip"], text=True).strip()
common_flags = ["-target", "arm64-apple-ios17.0", "-isysroot", sdk, "-miphoneos-version-min=17.0", "-O2", "-DNDEBUG", "-fstack-protector-strong"]

air_obj_dir = OUT / f"air_obj_{TAG}"
if air_obj_dir.exists(): shutil.rmtree(air_obj_dir)
shutil.copytree(S37B_OUT / "air_obj", air_obj_dir)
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
    (AIR_CPP, "air_to_nir.o"),
    (IR3_PIPE, "ir3_pipeline.o"),
    (AIR_CABI, "air_to_nir_cabi.o"),
]:
    target_o = air_obj_dir / obj_name
    subprocess.run([
        clangxx, *common_flags, "-std=c++20",
        "-DHAVE_FUNC_ATTRIBUTE_PACKED=1", "-DNM_AIR_HAS_MESA=1",
        *air_incs, "-c", str(src_p), "-o", str(target_o),
    ], check=True)
    print(f"[PASS] Recompiled {src_p.name} -> {target_o.name}", flush=True)

air_lib = OUT / f"libair_to_nir_{TAG}.a"
if air_lib.exists(): air_lib.unlink()
subprocess.run([ar_bin, "rcs", str(air_lib), *[str(p) for p in sorted(air_obj_dir.glob("*.o"))]], check=True)
pm4_lib = S37B_OUT / "libpm4_a740_arm64.a"
mm_obj = OUT / f"NativeAdrenoMetalV2_{TAG}_arm64.o"
subprocess.run([
    clangxx, *common_flags, "-fobjc-arc", "-std=c++20", "-Wall", "-Wextra", "-Wno-missing-field-initializers", "-Wno-deprecated-declarations",
    "-DNATIVE_METAL_IOKIT_DLOPEN=1",
    "-I", str(ROOT / "objc/NativeAdrenoMetalV2"), "-I", str(ROOT / "cpp/pm4-a740/include"),
    "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"), "-I", str(ROOT / "cpp/air-to-nir/include"),
    "-I", str(ROOT / "schema/include"), "-I", str(ROOT / "rust/metal-plan/include"),
    "-c", str(MM), "-o", str(mm_obj),
], check=True)

mesa_targets = [
    "src/freedreno/ir3/libfreedreno_ir3.a", "src/freedreno/isa/libir3encode.a", "src/freedreno/isa/libir3decode.a",
    "src/freedreno/common/libfreedreno_common.a", "src/compiler/nir/libnir.a", "src/compiler/isaspec/libisaspec.a",
    "src/compiler/libcompiler.a", "src/util/libmesa_util.a", "src/c11/impl/libmesa_util_c11.a",
    "src/util/libmesa_util_simd.a", "src/util/blake3/libblake3.a",
]
mesa_libs = [str(MESA_BLD / t) for t in mesa_targets]
bundle_dir = OUT / f"NativeAdrenoMetalV2_{TAG}.bundle"
if bundle_dir.exists(): shutil.rmtree(bundle_dir)
bundle_dir.mkdir(parents=True)
bundle_bin = bundle_dir / "NativeAdrenoMetalV2"
subprocess.run([
    clangxx, *common_flags[:5], "-bundle", "-Wl,-dead_strip", "-o", str(bundle_bin),
    str(mm_obj), str(RUST_LIB), str(pm4_lib), str(air_lib), *mesa_libs,
    "-framework", "Foundation", "-framework", "Metal", "-framework", "IOSurface", "-framework", "CoreFoundation", "-lz",
], check=True)
assert "IOKit" not in subprocess.check_output(["otool", "-L", str(bundle_bin)], text=True)
subprocess.run([strip_bin, "-x", str(bundle_bin)], check=True)
shutil.copyfile(INFO_PLIST, bundle_dir / "Info.plist")
subprocess.run(["codesign", "--force", "--sign", "-", "--pagesize", "4096", "--identifier", "org.blu-sharky.NativeAdrenoMetalV2", str(bundle_dir)], check=True)
subprocess.run(["codesign", "--verify", "--strict", str(bundle_dir)], check=True)
cs_out = subprocess.check_output(["codesign", "-dvvv", str(bundle_dir)], stderr=subprocess.STDOUT, text=True)
cdhash = re.search(r"CDHash=([0-9a-f]{40})", cs_out).group(1)
raw_bin = bundle_bin.read_bytes()
sha = hashlib.sha256(raw_bin).hexdigest()
rev_tok = f"air-to-nir-v33s37f-{REV}".encode()
assert rev_tok in raw_bin, f"Missing {rev_tok!r}"
summary = {"stage": f"{TAG}-{REV}", "flags": sorted(FLAGS), "size": len(raw_bin), "sha256": sha, "cdhash": cdhash}
(OUT / f"{TAG}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("SUMMARY:", json.dumps(summary), flush=True)