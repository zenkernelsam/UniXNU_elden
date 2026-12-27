#!/usr/bin/env python3
"""Goal 14.2-Perf-B: Build NativeAdrenoMetalV2_gb6w34.bundle on CiscoMac.

Builds on top of the winning Phase 6 gb6w27 flags (pack_uchar4, wg_invariant, unroll4_ro ->
23,103 Valid, 21/21 PIXREG PASS) and adds:
  1. Baldur PR #100 256-slot direct-mapped ensure_res_dm cache (in Rust libnative_metal_v2_ffi.a).
  2. Baldur owned-cache Layer 1 clean-read narrowing (in Rust metal-plan/sync.rs).
  3. Baldur R159 8x unrolled dc cvac/civac in Rust backend-xnu-adreno + 4-thread parallel
     dc civac (>= 4 MiB) outside Rust device mutex in NativeAdrenoMetalV2.mm
     (rollback: BALDUR_DISABLE_PARALLEL_CIVAC=1).

Strict isolation: operates only inside ~/w51-nmv2-build-gb6 and _out_gb6_sprint.
"""
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys

TAG = sys.argv[1] if len(sys.argv) > 1 else "gb6w34"
REV = sys.argv[2] if len(sys.argv) > 2 else "p142b"
FLAGS = {"pack_uchar4", "wg_invariant", "unroll4_ro"}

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

for dst, src in (
    (MM, MM_BAK),
    (EMITTER, EMITTER_BAK),
    (IB, IB_BAK),
    (IR3_PIPE, IR3_PIPE_BAK),
    (AIR_CABI, AIR_CABI_BAK),
    (AIR_CPP, AIR_CPP_BAK),
):
    shutil.copy2(src, dst)


def rep_re_once(path: pathlib.Path, pat: str, repl: str, label: str):
    txt = path.read_text("utf-8")
    new_txt, n = re.subn(pat, repl, txt, count=2, flags=re.S)
    assert n == 1, f"[{label}] expected 1 regex match, got {n}"
    path.write_text(new_txt, "utf-8")
    print(f"[PATCH] {label}", flush=True)


def rep_once(path: pathlib.Path, old: str, new: str, label: str):
    txt = path.read_text("utf-8")
    n = txt.count(old)
    assert n == 1, f"[{label}] expected 1 exact match, got {n}"
    path.write_text(txt.replace(old, new, 1), "utf-8")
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

# 2. Winning Phase 6 gb6w27 flags (pack_uchar4 + wg_invariant + unroll4_ro)
rep_re_once(
    IR3_PIPE,
    r"const bool allow_wg_inv_isam = \(env_wg_inv && env_wg_inv\[0\] == '1'\);",
    "const bool allow_wg_inv_isam = (!env_wg_inv || !env_wg_inv[0] || env_wg_inv[0] != '0');",
    "WG_INVARIANT=1",
)
rep_re_once(
    AIR_CPP,
    r'(std::getenv\("NM_AIR_PACK_UCHAR4_STORE"\);\s*)return e && e\[0\] == \'1\';',
    r"\1return !e || !e[0] || e[0] != '0';",
    "PACK_UCHAR4_STORE=1",
)
rep_re_once(
    IR3_PIPE,
    r'std::getenv\("NM_AIR_OPT_UNROLL4_RO"\);\s*return e && e\[0\] == .1.;',
    "std::getenv(\"NM_AIR_OPT_UNROLL4_RO\");\n        return !e || !e[0] || e[0] != '0';",
    "OPT_UNROLL4_RO=1",
)

# 3. Baldur R159 8x unrolled + 4-thread parallel dc civac (>=4 MiB) outside Rust device mutex
CIVAC_HELPER = """
struct NmV2CivacCtx {
    uintptr_t base;
    uintptr_t end;
    size_t chunkBytes;
};

static void nm_v2_arm64_civac_span(uintptr_t start, uintptr_t end) {
#if defined(__aarch64__)
    constexpr uintptr_t kLine = 64u;
    uintptr_t cur = start & ~(kLine - 1u);
    while (end > cur && (end - cur) >= (8u * kLine)) {
        __asm__ volatile(
            "dc civac, %0\\n\\t"
            "dc civac, %1\\n\\t"
            "dc civac, %2\\n\\t"
            "dc civac, %3\\n\\t"
            "dc civac, %4\\n\\t"
            "dc civac, %5\\n\\t"
            "dc civac, %6\\n\\t"
            "dc civac, %7\\n\\t"
            :
            : "r"(cur + 0u * kLine), "r"(cur + 1u * kLine),
              "r"(cur + 2u * kLine), "r"(cur + 3u * kLine),
              "r"(cur + 4u * kLine), "r"(cur + 5u * kLine),
              "r"(cur + 6u * kLine), "r"(cur + 7u * kLine)
            : "memory");
        cur += 8u * kLine;
    }
    while (cur < end) {
        __asm__ volatile("dc civac, %0" : : "r"(cur) : "memory");
        cur += kLine;
    }
    __asm__ volatile("dsb sy" : : : "memory");
#else
    (void)start;
    (void)end;
#endif
}

static void nm_v2_arm64_civac_slice(void *rawCtx, size_t idx) {
    const NmV2CivacCtx *ctx = static_cast<const NmV2CivacCtx *>(rawCtx);
    const uintptr_t s = ctx->base + idx * ctx->chunkBytes;
    if (s >= ctx->end) return;
    uintptr_t e = s + ctx->chunkBytes;
    if (e > ctx->end) e = ctx->end;
    nm_v2_arm64_civac_span(s, e);
}

static void nm_v2_arm64_civac_fast(const void *ptr, uint64_t len) {
#if defined(__aarch64__)
    if (!ptr || len == 0ULL) return;
    constexpr uintptr_t kLine = 64u;
    const uintptr_t start = reinterpret_cast<uintptr_t>(ptr) & ~(kLine - 1u);
    const uintptr_t end = reinterpret_cast<uintptr_t>(ptr) + static_cast<uintptr_t>(len);
    if (end <= start) return;
    static const bool sDisableParallelCivac = []() {
        const char *e = getenv("BALDUR_DISABLE_PARALLEL_CIVAC");
        return e && e[0] != '\\0' && e[0] != '0';
    }();
    const size_t total = static_cast<size_t>(end - start);
    if (!sDisableParallelCivac && total >= (4u << 20)) {
        constexpr size_t kThreads = 4u;
        const size_t chunk = ((total + kThreads - 1u) / kThreads + (kLine - 1u)) & ~(kLine - 1u);
        NmV2CivacCtx ctx{start, end, chunk};
        dispatch_apply_f(kThreads, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0),
                         &ctx, nm_v2_arm64_civac_slice);
        return;
    }
    nm_v2_arm64_civac_span(start, end);
#else
    (void)ptr;
    (void)len;
#endif
}

static __attribute__((noinline)) int32_t nm_v2_prepare_cpu_read_fast_rc(
    NmV2Device *dev, uint64_t tokId, uint32_t tokGen, uint16_t tokKind, uint16_t tokFlags) {
    const void *cpuPtr = nullptr;
    uint64_t sizeBytes = 0ULL;
    const int32_t rc = nm_v2_resource_prepare_cpu_read_range(
        dev, tokId, tokGen, tokKind, tokFlags, &cpuPtr, &sizeBytes);
    if (rc == NM_V2_OK && cpuPtr != nullptr && sizeBytes != 0ULL) {
        nm_v2_arm64_civac_fast(cpuPtr, sizeBytes);
    }
    return rc;
}

- (void)_endInFlightDirectLease:(uint64_t)leaseId fenceRetired:(BOOL)fenceRetired {"""

rep_once(
    MM,
    "- (void)_endInFlightDirectLease:(uint64_t)leaseId fenceRetired:(BOOL)fenceRetired {",
    CIVAC_HELPER,
    "MM inject nm_v2_arm64_civac_fast",
)
rep_once(
    MM,
    "if (nm_v2_resource_prepare_cpu_read(dev, _res.token_id, _res.token_generation,\n"
    "                                                _res.token_kind, _res.token_flags) != NM_V2_OK)",
    "if (nm_v2_prepare_cpu_read_fast_rc(dev, _res.token_id, _res.token_generation,\n"
    "                                               _res.token_kind, _res.token_flags) != NM_V2_OK)",
    "MM getBytes fast civac",
)
rep_once(
    MM,
    "const int32_t prepRc = nm_v2_resource_prepare_cpu_read(\n"
    "                    st->_dev, tex->_res.token_id, tex->_res.token_generation,\n"
    "                    tex->_res.token_kind, tex->_res.token_flags);",
    "const int32_t prepRc = nm_v2_prepare_cpu_read_fast_rc(\n"
    "                    st->_dev, tex->_res.token_id, tex->_res.token_generation,\n"
    "                    tex->_res.token_kind, tex->_res.token_flags);",
    "MM cpu rot flush fast civac",
)
rep_once(
    MM,
    "const int32_t prepRc = nm_v2_resource_prepare_cpu_read(\n"
    "            st->_dev, stage->_res.token_id, stage->_res.token_generation,\n"
    "            stage->_res.token_kind, stage->_res.token_flags);",
    "const int32_t prepRc = nm_v2_prepare_cpu_read_fast_rc(\n"
    "            st->_dev, stage->_res.token_id, stage->_res.token_generation,\n"
    "            stage->_res.token_kind, stage->_res.token_flags);",
    "MM deferred staged readback fast civac",
)

# 4. Bump compiler revision & build tag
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
if air_obj_dir.exists():
    shutil.rmtree(air_obj_dir)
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
if air_lib.exists():
    air_lib.unlink()
subprocess.run([ar_bin, "rcs", str(air_lib), *[str(p) for p in sorted(air_obj_dir.glob("*.o"))]], check=True)
pm4_lib = S37B_OUT / "libpm4_a740_arm64.a"
mm_obj = OUT / f"NativeAdrenoMetalV2_{TAG}_arm64.o"
subprocess.run([
    clangxx, *common_flags, "-fobjc-arc", "-std=c++20", "-Wall", "-Wextra",
    "-Wno-missing-field-initializers", "-Wno-deprecated-declarations",
    "-DNATIVE_METAL_IOKIT_DLOPEN=1",
    "-I", str(ROOT / "objc/NativeAdrenoMetalV2"),
    "-I", str(ROOT / "cpp/pm4-a740/include"),
    "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
    "-I", str(ROOT / "cpp/air-to-nir/include"),
    "-I", str(ROOT / "schema/include"),
    "-I", str(ROOT / "rust/metal-plan/include"),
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
if bundle_dir.exists():
    shutil.rmtree(bundle_dir)
bundle_dir.mkdir(parents=True)
bundle_bin = bundle_dir / "NativeAdrenoMetalV2"
subprocess.run([
    clangxx, *common_flags[:5], "-bundle", "-Wl,-dead_strip", "-o", str(bundle_bin),
    str(mm_obj), str(RUST_LIB), str(pm4_lib), str(air_lib), *mesa_libs,
    "-framework", "Foundation", "-framework", "Metal", "-framework", "IOSurface", "-framework", "CoreFoundation", "-lz",
], check=True)
otool = subprocess.check_output(["otool", "-L", str(bundle_bin)], text=True)
assert "IOKit" not in otool, f"Unexpected IOKit link:\n{otool}"
subprocess.run([strip_bin, "-x", str(bundle_bin)], check=True)
shutil.copyfile(INFO_PLIST, bundle_dir / "Info.plist")
subprocess.run(["codesign", "--force", "--sign", "-", "--pagesize", "4096",
                "--identifier", "org.blu-sharky.NativeAdrenoMetalV2", str(bundle_dir)], check=True)
subprocess.run(["codesign", "--verify", "--strict", str(bundle_dir)], check=True)
cs_out = subprocess.check_output(["codesign", "-dvvv", str(bundle_dir)], stderr=subprocess.STDOUT, text=True)
cdhash = re.search(r"CDHash=([0-9a-f]{40})", cs_out).group(1)
raw_bin = bundle_bin.read_bytes()
sha = hashlib.sha256(raw_bin).hexdigest()
rev_tok = f"air-to-nir-v33s37f-{REV}".encode()
assert rev_tok in raw_bin, f"Missing {rev_tok!r}"
summary = {
    "stage": f"{TAG}-{REV}",
    "flags": sorted(FLAGS),
    "rust_opts": ["ensure_res_dm_256", "owned_cache_layer1", "civac_cvac_unroll8", "prepare_cpu_read_range"],
    "mm_opts": ["parallel_civac_4t_4m"],
    "size": len(raw_bin),
    "sha256": sha,
    "cdhash": cdhash,
}
(OUT / f"{TAG}_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print("SUMMARY:", json.dumps(summary), flush=True)
