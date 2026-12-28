#!/usr/bin/env python3
"""Goal 14.2-Perf-B Wave w45: m44 + IR3_SINGLE_ONLY (W64) on barrier compute shaders with sh=0.

Note: m42 never triggered on cs_042_particle.ir3 because m42 checked only
(nir_var_mem_ssbo | nir_var_mem_global), while particle uses nir_var_mem_shared barriers.
Now that m44 (24,775 Valid, 101.4% of Android 16 Vulkan 24,443!) switched particle from
cat5/TP `isam` to cat6/UCHE `ldib` (+72.7%, 32,471 -> 56,069), testing W64 on
cs_has_mem_barrier && shared_size==0 cleanly tests halving wave barrier latency and doubling
waves per SP on 601 Particle Physics and 503 Feature Matching (cs_034/035).
"""
import hashlib, json, pathlib, re, shutil, subprocess

TAG = "gb6w45"
REV = "p142bw45-nbiw64"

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

# 1. Exact proven m44 patch: skip RO_SSBO_ISAM on compute shaders with memory barriers.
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

# 2. Single-variable w45 addition: W64 (IR3_SINGLE_ONLY) for compute shaders with mem barrier & sh==0.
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
    "IR3_SINGLE_ONLY for Compute with shared/ssbo/global barrier & sh=0",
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
summary = {"stage": f"{TAG}-{REV}", "base": "gb6w44", "air_patch": "m44_plus_w64_cs_nosh_mem_bar", "size": len(raw_bin), "sha256": sha, "cdhash": cdhash}
(OUT / f"{TAG}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("SUMMARY:", json.dumps(summary), flush=True)
