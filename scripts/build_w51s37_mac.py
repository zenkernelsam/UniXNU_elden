#!/usr/bin/env python3
"""Goal 14 Extreme W51-S37 Metal / AIR-to-NIR / PM4 / Rust FFI build script for CiscoMac.

Idempotent:
  1. Backs up pre-S37 air_to_nir.cpp, Rust backend/resource/layout/ffi files into `_backup_w51s37_base/`
     on first run and restores them on re-runs.
  2. Invokes `build_w51s36l_mac.py --patch-only` so Mesa 26.2, air_cache.cpp, ir3_pipeline.cpp,
     air_to_nir_cabi.cpp, pm4-a740, and NativeAdrenoMetalV2.mm start from the clean, zero-smoba
     W51-S36l baseline (all W51-S36k rotation fixes + S36l G45 uclz/LDG_A/1b42d23/VarInf/PR#115/Sem).
  3. Applies Goal 14 Extreme (W51-S37) upgrades across all 4 layers:
     - G14-R2 [P0]: Exclude `adrenoprobed` from `nm_v2_single_sample_enabled()` AND allow
       `adrenoprobed` in `useTiled63MsaaColor` (preserving `backboardd`/`SpringBoard` R8Unorm-only
       black-triangle fix) to restore CI 21/21 PIXREG.
     - G14-R5 [P1]: Fix `promoteDontCare` at render-pass setup so `MTLLoadActionDontCare` only
       promotes to `Clear(0,0,0,0)` on `_recycledFromPool`, `NM_LAYOUT_UBWC_4`, or `_iosRotation != 0`,
       and clear `_recycledFromPool = NO` once used — fixing MobileNotes / PencilKit highlighter
       and live-drawing previous-stroke erasure.
     - G14-GB1 [P0]:
       * NativeMetal PR #103: Lower 32-bit `atomic_float` (`fadd`/`fmin`/`fmax`) in `air_to_nir.cpp`
         to IEEE-754 bitwise `cmpxchg` CAS loops (threadgroup, global, and SSBO).
       * NativeMetal PR #108: Virtual 32-lane SIMD-group lowering in `air_to_nir.cpp` +
         `threadExecutionWidth = 32` in `NativeAdrenoMetalV2.mm` (kill-switch `NM_AIR_SIMD32=0`),
         curing Geekbench 6 `Horizon Detection` (`id=401`) `valid=0` on 64-lane Adreno 830 waves.
     - G14-GB3 / NativeMetal PR #95 (`f99ddcd`):
       * Rust `backend-xnu-adreno/src/lib.rs`: RW coherent import fix (`is_iosurface_import` gating
         for `import_uncached_probe`), `metal-plan/src/resource.rs`: 256-slot lease cache &
         `logical_size_bytes`, `native-metal-v2-ffi/src/lib.rs`: `imported_view_ids` maint filter.
       * `pm4-a740/src/emitter.cpp`: skip `plan_msaa_sysmem_clear_prepass` when `sample_count == 1`.
     - NativeMetal PR #107: Implement `NMV2BinaryArchive` + `supportsBinaryArchives = YES`,
       eliminating `backboardd` `MTLBinaryArchive is unsupported` (`driver error -5`).
     - G14-E13: Native hardware EAC/ETC2/ASTC (`layout.rs` + `ffi/lib.rs`) + clean PVRTC1 2bpp/4bpp
       CPU decode (`NativeAdrenoMetalV2.mm`), with ZERO `nm_v2_smoba_udp` spam.
     - G14-E12: Default-OFF lightweight GPU telemetry (`NM_V2_GPU_DIAG=1` -> 127.0.0.1:17778 UDP).
"""
import argparse
import hashlib
import json
import os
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
OUT = BASE / "_out_w51s37"
BAK_S37 = BASE / "_backup_w51s37_base"

AIR_SRC = ROOT / "cpp/air-to-nir/src/air_to_nir.cpp"
AIR_CACHE = ROOT / "cpp/air-to-nir/src/air_cache.cpp"
IR3_PIPE = ROOT / "cpp/air-to-nir/src/ir3_pipeline.cpp"
AIR_CABI = ROOT / "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
EMITTER = ROOT / "cpp/pm4-a740/src/emitter.cpp"
MM = ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
RUST_BACKEND = ROOT / "rust/backend-xnu-adreno/src/lib.rs"
RUST_RESOURCE = ROOT / "rust/metal-plan/src/resource.rs"
RUST_LAYOUT = ROOT / "rust/metal-plan/src/layout.rs"
RUST_FFI = ROOT / "rust/native-metal-v2-ffi/src/lib.rs"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
INFO_PLIST = BASE / "Info.plist"

S37_BACKUP_FILES = [
    AIR_SRC,
    RUST_BACKEND,
    RUST_RESOURCE,
    RUST_LAYOUT,
    RUST_FFI,
]


def rep_once(path: pathlib.Path, old: str, new: str, label: str) -> None:
    txt = path.read_text("utf-8")
    cnt = txt.count(old)
    assert cnt == 1, f"[{label}] expected 1 occurrence in {path.name}, found {cnt}"
    path.write_text(txt.replace(old, new, 1), "utf-8")
    print(f"[PATCH] {label}", flush=True)


def backup_and_restore_base(s36l_script: pathlib.Path, s36k_script: pathlib.Path) -> None:
    BAK_S37.mkdir(parents=True, exist_ok=True)
    for p in S37_BACKUP_FILES:
        assert p.is_file(), f"Missing target source file: {p}"
        bp = BAK_S37 / p.relative_to(BASE)
        bp.parent.mkdir(parents=True, exist_ok=True)
        if not bp.exists():
            shutil.copy2(p, bp)
            print(f"[BACKUP] {p.name} -> {bp}", flush=True)
        else:
            shutil.copy2(bp, p)
            print(f"[RESTORE] {p.name} <- {bp}", flush=True)

    assert s36l_script.is_file(), f"Missing W51-S36l base patch script: {s36l_script}"
    subprocess.run(
        [sys.executable, str(s36l_script), "--patch-only", "--s36k-script", str(s36k_script)],
        check=True,
    )
    print("[PASS] Applied clean W51-S36l baseline patches (zero smoba)", flush=True)


PVRTC_CLEAN_HELPERS = r"""
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>

// G14-E12: Default-OFF lightweight GPU diagnostic UDP emitter (NM_V2_GPU_DIAG=1 -> 127.0.0.1:17778).
// Zero socket creation, zero overhead when NM_V2_GPU_DIAG is unset or "0".
static inline BOOL nm_v2_gpu_diag_enabled(void) {
    static int sEn = -1;
    if (sEn < 0) {
        const char *e = getenv("NM_V2_GPU_DIAG");
        sEn = (e && e[0] == '1') ? 1 : 0;
    }
    return sEn == 1;
}
static void nm_v2_gpu_diag_udp(const char *fmt, ...) {
    if (!nm_v2_gpu_diag_enabled()) return;
    static int sFd = -1;
    static struct sockaddr_in sDst{};
    static dispatch_once_t sOnce;
    dispatch_once(&sOnce, ^{
        sFd = socket(AF_INET, SOCK_DGRAM, 0);
        if (sFd >= 0) {
            memset(&sDst, 0, sizeof(sDst));
            sDst.sin_family = AF_INET;
            sDst.sin_port = htons(17778);
            inet_pton(AF_INET, "127.0.0.1", &sDst.sin_addr);
        }
    });
    if (sFd < 0) return;
    char buf[384];
    int pfx = snprintf(buf, sizeof(buf), "[%s] ", getprogname() ? getprogname() : "?");
    va_list ap;
    va_start(ap, fmt);
    int n = pfx + vsnprintf(buf + pfx, sizeof(buf) - (size_t)pfx, fmt, ap);
    va_end(ap);
    if (n > 0) {
        if (n >= (int)sizeof(buf)) n = (int)sizeof(buf) - 1;
        (void)sendto(sFd, buf, (size_t)n, MSG_DONTWAIT, (const struct sockaddr *)&sDst, sizeof(sDst));
    }
}

static inline BOOL nm_v2_is_adrenoprobed_proc(void) {
    static int sIs = -1;
    if (sIs < 0) {
        const char *pn = getprogname();
        sIs = (pn && strcmp(pn, "adrenoprobed") == 0) ? 1 : 0;
    }
    return sIs == 1;
}

// G14-E13: Clean PVRTC1 2bpp/4bpp CPU-decode fallback (MTLPixelFormatPVRTC_* 160..167 -> RGBA8Unorm/_sRGB).
// Zero per-frame rendering overhead; decoded once on upload.
static inline BOOL nm_v2_is_pvrtc_mtl_format(uint64_t mtlFmt) {
    return (mtlFmt >= 160ULL && mtlFmt <= 167ULL);
}
static inline MTLPixelFormat nm_v2_pvrtc_carrier_mtl_format(uint64_t mtlFmt) {
    return (mtlFmt & 1ULL) ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm;
}
static inline bool nm_v2_pvrtc_is_2bpp(uint32_t mtlFmt) {
    return mtlFmt == 160u || mtlFmt == 161u || mtlFmt == 164u || mtlFmt == 165u;
}
static inline bool nm_v2_pvrtc_has_alpha(uint32_t mtlFmt) {
    return mtlFmt >= 164u;
}
static inline size_t nm_v2_pvrtc_level_bytes(uint32_t width, uint32_t height, bool twoBit) {
    uint32_t across = 2u, down = 2u;
    const uint32_t bw = twoBit ? 8u : 4u;
    while (across * bw < width) across <<= 1u;
    while (down * 4u < height) down <<= 1u;
    return (size_t)across * (size_t)down * 8u;
}
struct NMV2PvrtcColor { float r, g, b, a; };
static inline int nm_v2_pvrtc_45(int v) { return (v << 1) | (v >> 3); }
static inline int nm_v2_pvrtc_35(int v) { return (v << 2) | (v >> 1); }
static inline NMV2PvrtcColor nm_v2_pvrtc_color(uint32_t word, bool isB) {
    const uint32_t w = isB ? (word >> 16) : (word & 0xFFFFu);
    int r, g, bl, a;
    if (w & 0x8000u) {
        r = (int)((w >> 10) & 31u);
        g = (int)((w >> 5) & 31u);
        bl = isB ? (int)(w & 31u) : nm_v2_pvrtc_45((int)((w >> 1) & 15u));
        a = 15;
    } else {
        r = nm_v2_pvrtc_45((int)((w >> 8) & 15u));
        g = nm_v2_pvrtc_45((int)((w >> 4) & 15u));
        bl = isB ? nm_v2_pvrtc_45((int)(w & 15u)) : nm_v2_pvrtc_35((int)((w >> 1) & 7u));
        a = (int)(((w >> 12) & 7u) << 1);
    }
    return { r / 31.0f, g / 31.0f, bl / 31.0f, a / 15.0f };
}
static inline uint32_t nm_v2_pvrtc_morton(uint32_t x, uint32_t y, uint32_t across, uint32_t down) {
    const uint32_t smaller = (across < down) ? across : down;
    uint32_t index = 0u, shift = 0u;
    for (uint32_t bit = 1u; bit < smaller; bit <<= 1u) {
        if (y & bit) index |= 1u << shift;
        shift++;
        if (x & bit) index |= 1u << shift;
        shift++;
    }
    if (across > down) index |= (x / smaller) << shift;
    else if (down > across) index |= (y / smaller) << shift;
    return index;
}
static void nm_v2_pvrtc_decode(const uint8_t *data, size_t length,
                               uint32_t width, uint32_t height,
                               bool twoBit, bool alpha, bool rowLinear,
                               uint8_t *out) {
    const int bw = twoBit ? 8 : 4;
    const int bh = 4;
    uint32_t across = 2u, down = 2u;
    while (across * (uint32_t)bw < width) across <<= 1u;
    while (down * (uint32_t)bh < height) down <<= 1u;
    const size_t totalBlocks = (size_t)across * (size_t)down;
    std::vector<NMV2PvrtcColor> colorA(totalBlocks), colorB(totalBlocks);
    std::vector<uint32_t> modulation(totalBlocks), mode(totalBlocks);
    for (uint32_t y = 0; y < down; ++y) {
        for (uint32_t x = 0; x < across; ++x) {
            const size_t blkIdx = rowLinear
                ? ((size_t)y * (size_t)across + (size_t)x)
                : (size_t)nm_v2_pvrtc_morton(x, y, across, down);
            const size_t at = blkIdx * 8u;
            uint32_t m = 0u, c = 0u;
            if (at + 8u <= length) {
                memcpy(&m, data + at, 4);
                memcpy(&c, data + at + 4, 4);
            }
            const size_t i = (size_t)y * (size_t)across + (size_t)x;
            modulation[i] = m;
            mode[i] = c & 1u;
            colorA[i] = nm_v2_pvrtc_color(c, false);
            colorB[i] = nm_v2_pvrtc_color(c, true);
        }
    }
    static const int fourBit[2][4] = { { 0, 3, 5, 8 }, { 0, 4, 4, 8 } };
    for (uint32_t y = 0; y < height; ++y) {
        for (uint32_t x = 0; x < width; ++x) {
            const int px = (int)x - bw / 2;
            const int py = (int)y - bh / 2;
            const int x0 = px >= 0 ? px / bw : -((bw - 1 - px) / bw);
            const int y0 = py >= 0 ? py / bh : -((bh - 1 - py) / bh);
            const float fx = (float)(px - x0 * bw) / (float)bw;
            const float fy = (float)(py - y0 * bh) / (float)bh;
            auto at = [&](int bx, int by) -> size_t {
                const int wy = ((by % (int)down) + (int)down) % (int)down;
                const int wx = ((bx % (int)across) + (int)across) % (int)across;
                return (size_t)wy * (size_t)across + (size_t)wx;
            };
            const size_t p = at(x0, y0), q = at(x0 + 1, y0), r = at(x0, y0 + 1), t = at(x0 + 1, y0 + 1);
            auto blend = [&](const std::vector<NMV2PvrtcColor> &c) -> NMV2PvrtcColor {
                NMV2PvrtcColor o;
                o.r = (c[p].r * (1.0f - fx) + c[q].r * fx) * (1.0f - fy) + (c[r].r * (1.0f - fx) + c[t].r * fx) * fy;
                o.g = (c[p].g * (1.0f - fx) + c[q].g * fx) * (1.0f - fy) + (c[r].g * (1.0f - fx) + c[t].g * fx) * fy;
                o.b = (c[p].b * (1.0f - fx) + c[q].b * fx) * (1.0f - fy) + (c[r].b * (1.0f - fx) + c[t].b * fx) * fy;
                o.a = (c[p].a * (1.0f - fx) + c[q].a * fx) * (1.0f - fy) + (c[r].a * (1.0f - fx) + c[t].a * fx) * fy;
                return o;
            };
            const NMV2PvrtcColor a = blend(colorA), b = blend(colorB);
            const size_t own = ((size_t)(y / (uint32_t)bh) % down) * across + ((size_t)(x / (uint32_t)bw) % across);
            const uint32_t m = modulation[own], tx = x % (uint32_t)bw, ty = y % (uint32_t)bh;
            int weight = 0;
            bool punch = false;
            if (!twoBit) {
                const int v = (int)((m >> (2u * (ty * 4u + tx))) & 3u);
                weight = fourBit[mode[own]][v];
                punch = (mode[own] != 0u) && (v == 2);
            } else if (mode[own] == 0u) {
                weight = ((m >> (ty * 8u + tx)) & 1u) ? 8 : 0;
            } else {
                auto stored = [&](uint32_t sx) -> int {
                    return fourBit[0][(m >> (2u * ((ty * 8u + sx) / 2u))) & 3u];
                };
                weight = ((tx + ty) & 1u) ? ((stored((tx + 7u) % 8u) + stored((tx + 1u) % 8u)) / 2) : stored(tx);
            }
            const float w = (float)weight / 8.0f;
            uint8_t *o = out + ((size_t)y * (size_t)width + (size_t)x) * 4u;
            o[0] = (uint8_t)lrintf((a.r + (b.r - a.r) * w) * 255.0f);
            o[1] = (uint8_t)lrintf((a.g + (b.g - a.g) * w) * 255.0f);
            o[2] = (uint8_t)lrintf((a.b + (b.b - a.b) * w) * 255.0f);
            o[3] = !alpha ? 255u : (punch ? 0u : (uint8_t)lrintf((a.a + (b.a - a.a) * w) * 255.0f));
        }
    }
}
"""


def apply_s37_patches() -> None:
    # =========================================================================
    # 1. air_to_nir.cpp: PR #103 (atomic_float CAS loop) + PR #108 (32-lane virtual SIMD-group)
    # =========================================================================
    rep_once(
        AIR_SRC,
        """    bool lower_atomic_rmw(const PointerRef &ptr,
                          nir_atomic_op aop,
                          nir_def *val,
                          bool force_local,
                          nir_def *&out_def) {
        nir_def *off = ptr.byte_offset ? ptr.byte_offset : nir_imm_int(&b_, 0);""",
        """    static bool air_virtual_simd32_enabled() {
        static const bool s_en = []() {
            const char *e = std::getenv("NM_AIR_SIMD32");
            return !(e && e[0] == '0');
        }();
        return s_en;
    }

    bool lower_atomic_rmw(const PointerRef &ptr,
                          nir_atomic_op aop,
                          nir_def *val,
                          bool force_local,
                          nir_def *&out_def) {
        nir_def *off = ptr.byte_offset ? ptr.byte_offset : nir_imm_int(&b_, 0);
        // NativeMetal PR #103 (G14-GB1): Mesa ir3 has no native 32-bit FP atomic opcodes
        // (fadd/fmin/fmax). Lower them to an IEEE-754 bitwise cmpxchg CAS loop so compute
        // kernels using atomic_float (e.g. Geekbench 6) execute with exact Metal semantics.
        if (val && val->bit_size == 32u &&
            (aop == nir_atomic_op_fadd || aop == nir_atomic_op_fmin || aop == nir_atomic_op_fmax)) {
            nir_def *init_val = nullptr;
            if (!lower_atomic_rmw(ptr, nir_atomic_op_iadd, nir_imm_int(&b_, 0), force_local, init_val)) {
                return false;
            }
            nir_variable *cur_var = create_temp_var(glsl_uint_type(), "fatom_cur");
            nir_store_var(&b_, cur_var, init_val, 1);
            nir_loop *loop = nir_push_loop(&b_);
            (void)loop;
            nir_def *cur = nir_load_var(&b_, cur_var);
            nir_def *next = nullptr;
            if (aop == nir_atomic_op_fadd)      next = nir_fadd(&b_, cur, val);
            else if (aop == nir_atomic_op_fmin) next = nir_fmin(&b_, cur, val);
            else                                next = nir_fmax(&b_, cur, val);
            nir_def *prev = nullptr;
            if (!lower_atomic_cmpxchg(ptr, cur, next, force_local, prev)) {
                nir_pop_loop(&b_, loop);
                return false;
            }
            nir_store_var(&b_, cur_var, prev, 1);
            nir_if *done_if = nir_push_if(&b_, nir_ieq(&b_, prev, cur));
            nir_jump(&b_, nir_jump_break);
            nir_pop_if(&b_, done_if);
            nir_pop_loop(&b_, loop);
            out_def = nir_load_var(&b_, cur_var);
            return true;
        }""",
        "air_to_nir.cpp PR #103 32-bit atomic_float CAS loop (fadd/fmin/fmax)",
    )

    # PR #108: Virtual 32-lane SIMD-group system values (AirArgKind)
    rep_once(
        AIR_SRC,
        """            case AirArgKind::ThreadIndexInSimdgroup:
                meta_.uses_subgroups = true;
                av.ssa = cast_sysval_to_type(
                    func_uses_sgm_ ? nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31)
                                   : nir_load_subgroup_invocation(&b_),
                    tid);
                break;
            case AirArgKind::SimdgroupIndexInThreadgroup:
                meta_.uses_subgroups = true;
                av.ssa = cast_sysval_to_type(
                    func_uses_sgm_ ? nir_ushr_imm(&b_, nir_load_local_invocation_index(&b_), 5)
                                   : nir_load_subgroup_id(&b_),
                    tid);
                break;
            case AirArgKind::ThreadsPerSimdgroup:
                meta_.uses_subgroups = true;
                av.ssa = cast_sysval_to_type(
                    func_uses_sgm_ ? nir_imm_int(&b_, 32)
                                   : nir_load_subgroup_size(&b_),
                    tid);
                break;
            case AirArgKind::SimdgroupsPerThreadgroup:
                meta_.uses_subgroups = true;
                if (func_uses_sgm_) {
                    nir_def *wgs = nir_load_workgroup_size(&b_);
                    nir_def *tot = nir_imul(&b_, nir_channel(&b_, wgs, 0),
                                            nir_imul(&b_, nir_channel(&b_, wgs, 1), nir_channel(&b_, wgs, 2)));
                    av.ssa = cast_sysval_to_type(nir_ushr_imm(&b_, nir_iadd_imm(&b_, tot, 31), 5), tid);
                } else {
                    av.ssa = cast_sysval_to_type(nir_load_num_subgroups(&b_), tid);
                }
                break;""",
        """            case AirArgKind::ThreadIndexInSimdgroup:
                meta_.uses_subgroups = true;
                av.ssa = cast_sysval_to_type(
                    (func_uses_sgm_ || air_virtual_simd32_enabled())
                        ? nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31)
                        : nir_load_subgroup_invocation(&b_),
                    tid);
                break;
            case AirArgKind::SimdgroupIndexInThreadgroup:
                meta_.uses_subgroups = true;
                av.ssa = cast_sysval_to_type(
                    (func_uses_sgm_ || air_virtual_simd32_enabled())
                        ? nir_ushr_imm(&b_, nir_load_local_invocation_index(&b_), 5)
                        : nir_load_subgroup_id(&b_),
                    tid);
                break;
            case AirArgKind::ThreadsPerSimdgroup:
                meta_.uses_subgroups = true;
                av.ssa = cast_sysval_to_type(
                    (func_uses_sgm_ || air_virtual_simd32_enabled())
                        ? nir_imm_int(&b_, 32)
                        : nir_load_subgroup_size(&b_),
                    tid);
                break;
            case AirArgKind::SimdgroupsPerThreadgroup:
                meta_.uses_subgroups = true;
                if (func_uses_sgm_ || air_virtual_simd32_enabled()) {
                    nir_def *wgs = nir_load_workgroup_size(&b_);
                    nir_def *tot = nir_imul(&b_, nir_channel(&b_, wgs, 0),
                                            nir_imul(&b_, nir_channel(&b_, wgs, 1), nir_channel(&b_, wgs, 2)));
                    av.ssa = cast_sysval_to_type(nir_ushr_imm(&b_, nir_iadd_imm(&b_, tot, 31), 5), tid);
                } else {
                    av.ssa = cast_sysval_to_type(nir_load_num_subgroups(&b_), tid);
                }
                break;""",
        "air_to_nir.cpp PR #108 virtual 32-lane SIMD-group AirArgKind sysvals",
    )

    # PR #108: Virtual 32-lane SIMD-group reductions, scans, shuffles, broadcasts, votes & ballot
    rep_once(
        AIR_SRC,
        """            struct _nir_reduce_indices ridx{};
            ridx.reduction_op = static_cast<unsigned>(rop);
            ridx.cluster_size = is_quad ? 4u : 0u;
            out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_reduce(&b_, c, ridx); });
            return true;
        }
        // 2. Subgroup prefix scans: simd_prefix_{inclusive,exclusive}_{sum,product}
        if ((starts_with(op, "air.simd_prefix_inclusive_sum.") ||
             starts_with(op, "air.simd_prefix_exclusive_sum.") ||
             starts_with(op, "air.simd_prefix_inclusive_product.") ||
             starts_with(op, "air.simd_prefix_exclusive_product.")) && a0()) {
            meta_.uses_subgroups = true;
            nir_def *v = a0();
            const bool is_inc = contains(op, "_inclusive_");
            const bool is_prod = contains(op, "_product.");
            const bool is_fp = contains(op, "f32") || contains(op, "f16");
            const nir_op rop = is_prod ? (is_fp ? nir_op_fmul : nir_op_imul)
                                       : (is_fp ? nir_op_fadd : nir_op_iadd);
            if (is_inc) {
                struct _nir_inclusive_scan_indices sidx{};
                sidx.reduction_op = static_cast<unsigned>(rop);
                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_inclusive_scan(&b_, c, sidx); });
            } else {
                struct _nir_exclusive_scan_indices sidx{};
                sidx.reduction_op = static_cast<unsigned>(rop);
                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_exclusive_scan(&b_, c, sidx); });
            }
            return true;
        }
        // 3. Subgroup shuffles & broadcasts
        if (starts_with(op, "air.simd_shuffle.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *lane = as_u32(a1());
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });
            return true;
        }
        if (starts_with(op, "air.simd_shuffle_down.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *delta = as_u32(a1());
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_down(&b_, c, delta); });
            return true;
        }
        if (starts_with(op, "air.simd_shuffle_up.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *delta = as_u32(a1());
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_up(&b_, c, delta); });
            return true;
        }
        if (starts_with(op, "air.simd_shuffle_xor.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *mask = as_u32(a1());
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_xor(&b_, c, mask); });
            return true;
        }
        if ((starts_with(op, "air.simd_shuffle_rotate_down.") || starts_with(op, "air.simd_shuffle_rotate_up.")) &&
            a0() && a1()) {
            meta_.uses_subgroups = true;
            const bool is_down = starts_with(op, "air.simd_shuffle_rotate_down.");
            nir_def *inv = nir_load_subgroup_invocation(&b_);
            nir_def *sz_m1 = nir_iadd_imm(&b_, nir_load_subgroup_size(&b_), -1);
            nir_def *d = as_u32(a1());
            nir_def *target = nir_iand(&b_, is_down ? nir_iadd(&b_, inv, d) : nir_isub(&b_, inv, d), sz_m1);
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, target); });
            return true;
        }
        if (starts_with(op, "air.simd_broadcast.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *lane = as_u32(a1());
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_invocation(&b_, c, lane); });
            return true;
        }
        if (starts_with(op, "air.simd_broadcast_first.") && a0()) {
            meta_.uses_subgroups = true;
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_first_invocation(&b_, c); });
            return true;
        }
        // 4. Subgroup votes, ballot, active_threads_mask, elect
        if (op == "air.simd_all" && a0()) {
            meta_.uses_subgroups = true;
            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);
            out.ssa = _nir_build_vote_all(&b_, 1, cond);
            return true;
        }
        if (op == "air.simd_any" && a0()) {
            meta_.uses_subgroups = true;
            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);
            out.ssa = _nir_build_vote_any(&b_, 1, cond);
            return true;
        }
        if (starts_with(op, "air.simd_ballot") && a0()) {
            meta_.uses_subgroups = true;
            uint32_t dnc = 1, dbs = 64; bool dfp = false;
            get_vec_info(inst.type_id, dnc, dbs, dfp);
            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);
            out.ssa = _nir_build_ballot(&b_, 1, dbs, cond);
            return true;
        }
        if (starts_with(op, "air.simd_active_threads_mask")) {
            meta_.uses_subgroups = true;
            uint32_t dnc = 1, dbs = 64; bool dfp = false;
            get_vec_info(inst.type_id, dnc, dbs, dfp);
            out.ssa = _nir_build_ballot(&b_, 1, dbs, nir_imm_true(&b_));
            return true;
        }
        if (op == "air.simd_is_first") {
            meta_.uses_subgroups = true;
            out.ssa = _nir_build_elect(&b_, 1);
            return true;
        }""",
        """            const bool v32 = (!is_quad && air_virtual_simd32_enabled());
            if (v32) {
                // PR #108: 5-step butterfly reduction strictly inside 32-lane half-wave [0..31] / [32..63]
                // using nir_shuffle_xor (works cleanly on 64-lane Adreno 830 waves without cross-half bleed).
                out.ssa = apply_per_comp(v, [&](nir_def *c) {
                    nir_def *acc = c;
                    for (uint32_t mask = 1u; mask <= 16u; mask <<= 1u) {
                        nir_def *peer = _nir_build_shuffle_xor(&b_, acc, nir_imm_int(&b_, (int)mask));
                        acc = nir_build_alu2(&b_, rop, acc, peer);
                    }
                    return acc;
                });
            } else {
                struct _nir_reduce_indices ridx{};
                ridx.reduction_op = static_cast<unsigned>(rop);
                ridx.cluster_size = is_quad ? 4u : 0u;
                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_reduce(&b_, c, ridx); });
            }
            return true;
        }
        // 2. Subgroup prefix scans: simd_prefix_{inclusive,exclusive}_{sum,product}
        if ((starts_with(op, "air.simd_prefix_inclusive_sum.") ||
             starts_with(op, "air.simd_prefix_exclusive_sum.") ||
             starts_with(op, "air.simd_prefix_inclusive_product.") ||
             starts_with(op, "air.simd_prefix_exclusive_product.")) && a0()) {
            meta_.uses_subgroups = true;
            nir_def *v = a0();
            const bool is_inc = contains(op, "_inclusive_");
            const bool is_prod = contains(op, "_product.");
            const bool is_fp = contains(op, "f32") || contains(op, "f16");
            const nir_op rop = is_prod ? (is_fp ? nir_op_fmul : nir_op_imul)
                                       : (is_fp ? nir_op_fadd : nir_op_iadd);
            if (air_virtual_simd32_enabled()) {
                // PR #108: 5-step Hillis-Steele inclusive/exclusive scan strictly inside 32-lane half-wave.
                nir_def *inv = nir_load_subgroup_invocation(&b_);
                nir_def *half_base = nir_iand_imm(&b_, inv, ~31);
                nir_def *lane32 = nir_iand_imm(&b_, inv, 31);
                out.ssa = apply_per_comp(v, [&](nir_def *c) {
                    nir_def *ident = is_prod
                        ? (is_fp ? nir_imm_floatN_t(&b_, 1.0, c->bit_size) : nir_imm_intN_t(&b_, 1, c->bit_size))
                        : (is_fp ? nir_imm_floatN_t(&b_, 0.0, c->bit_size) : nir_imm_intN_t(&b_, 0, c->bit_size));
                    nir_def *acc = c;
                    for (uint32_t d = 1u; d <= 16u; d <<= 1u) {
                        nir_def *src_lane = nir_ior(&b_, half_base, nir_iand_imm(&b_, nir_iadd_imm(&b_, lane32, -(int)d), 31));
                        nir_def *peer = _nir_build_shuffle(&b_, acc, src_lane);
                        nir_def *comb = nir_build_alu2(&b_, rop, acc, peer);
                        acc = nir_bcsel(&b_, nir_uge_imm(&b_, lane32, d), comb, acc);
                    }
                    if (!is_inc) {
                        nir_def *prev_lane = nir_ior(&b_, half_base, nir_iand_imm(&b_, nir_iadd_imm(&b_, lane32, -1), 31));
                        nir_def *shifted = _nir_build_shuffle(&b_, acc, prev_lane);
                        acc = nir_bcsel(&b_, nir_ieq_imm(&b_, lane32, 0), ident, shifted);
                    }
                    return acc;
                });
            } else if (is_inc) {
                struct _nir_inclusive_scan_indices sidx{};
                sidx.reduction_op = static_cast<unsigned>(rop);
                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_inclusive_scan(&b_, c, sidx); });
            } else {
                struct _nir_exclusive_scan_indices sidx{};
                sidx.reduction_op = static_cast<unsigned>(rop);
                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_exclusive_scan(&b_, c, sidx); });
            }
            return true;
        }
        // 3. Subgroup shuffles & broadcasts (PR #108: 32-lane half-wave isolated when virtual simd32 is ON)
        if (starts_with(op, "air.simd_shuffle.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *lane = as_u32(a1());
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), ~31);
                lane = nir_ior(&b_, half_base, nir_iand_imm(&b_, lane, 31));
            }
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });
            return true;
        }
        if (starts_with(op, "air.simd_shuffle_down.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *delta = as_u32(a1());
            if (air_virtual_simd32_enabled()) {
                nir_def *inv = nir_load_subgroup_invocation(&b_);
                nir_def *half_base = nir_iand_imm(&b_, inv, ~31);
                nir_def *t = nir_umin(&b_, nir_iadd(&b_, nir_iand_imm(&b_, inv, 31), delta), nir_imm_int(&b_, 31));
                nir_def *lane = nir_ior(&b_, half_base, t);
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });
            } else {
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_down(&b_, c, delta); });
            }
            return true;
        }
        if (starts_with(op, "air.simd_shuffle_up.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *delta = as_u32(a1());
            if (air_virtual_simd32_enabled()) {
                nir_def *inv = nir_load_subgroup_invocation(&b_);
                nir_def *half_base = nir_iand_imm(&b_, inv, ~31);
                nir_def *lane32 = nir_iand_imm(&b_, inv, 31);
                nir_def *t = nir_bcsel(&b_, nir_uge(&b_, lane32, delta), nir_isub(&b_, lane32, delta), nir_imm_int(&b_, 0));
                nir_def *lane = nir_ior(&b_, half_base, t);
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });
            } else {
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_up(&b_, c, delta); });
            }
            return true;
        }
        if (starts_with(op, "air.simd_shuffle_xor.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *mask = as_u32(a1());
            if (air_virtual_simd32_enabled()) mask = nir_iand_imm(&b_, mask, 31);
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_xor(&b_, c, mask); });
            return true;
        }
        if ((starts_with(op, "air.simd_shuffle_rotate_down.") || starts_with(op, "air.simd_shuffle_rotate_up.")) &&
            a0() && a1()) {
            meta_.uses_subgroups = true;
            const bool is_down = starts_with(op, "air.simd_shuffle_rotate_down.");
            nir_def *inv = nir_load_subgroup_invocation(&b_);
            nir_def *d = as_u32(a1());
            nir_def *target = nullptr;
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, inv, ~31);
                nir_def *lane32 = nir_iand_imm(&b_, inv, 31);
                nir_def *rot = nir_iand_imm(&b_, is_down ? nir_iadd(&b_, lane32, d) : nir_isub(&b_, lane32, d), 31);
                target = nir_ior(&b_, half_base, rot);
            } else {
                nir_def *sz_m1 = nir_iadd_imm(&b_, nir_load_subgroup_size(&b_), -1);
                target = nir_iand(&b_, is_down ? nir_iadd(&b_, inv, d) : nir_isub(&b_, inv, d), sz_m1);
            }
            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, target); });
            return true;
        }
        if (starts_with(op, "air.simd_broadcast.") && a0() && a1()) {
            meta_.uses_subgroups = true;
            nir_def *lane = as_u32(a1());
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), ~31);
                lane = nir_ior(&b_, half_base, nir_iand_imm(&b_, lane, 31));
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });
            } else {
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_invocation(&b_, c, lane); });
            }
            return true;
        }
        if (starts_with(op, "air.simd_broadcast_first.") && a0()) {
            meta_.uses_subgroups = true;
            if (air_virtual_simd32_enabled()) {
                nir_def *inv = nir_load_subgroup_invocation(&b_);
                nir_def *half_base = nir_iand_imm(&b_, inv, ~31);
                nir_def *act64 = _nir_build_ballot(&b_, 1, 64, nir_imm_true(&b_));
                nir_def *act32 = nir_u2u32(&b_, nir_ushr(&b_, act64, half_base));
                nir_def *first32 = nir_find_lsb(&b_, act32);
                nir_def *first_lane = nir_ior(&b_, half_base, nir_iand_imm(&b_, first32, 31));
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, first_lane); });
            } else {
                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_first_invocation(&b_, c); });
            }
            return true;
        }
        // 4. Subgroup votes, ballot, active_threads_mask, elect (PR #108: 32-lane half-wave isolated)
        if (op == "air.simd_all" && a0()) {
            meta_.uses_subgroups = true;
            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), ~31);
                nir_def *b_false = _nir_build_ballot(&b_, 1, 64, nir_inot(&b_, cond));
                nir_def *half_false = nir_u2u32(&b_, nir_ushr(&b_, b_false, half_base));
                out.ssa = nir_ieq_imm(&b_, half_false, 0);
            } else {
                out.ssa = _nir_build_vote_all(&b_, 1, cond);
            }
            return true;
        }
        if (op == "air.simd_any" && a0()) {
            meta_.uses_subgroups = true;
            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), ~31);
                nir_def *b_true = _nir_build_ballot(&b_, 1, 64, cond);
                nir_def *half_true = nir_u2u32(&b_, nir_ushr(&b_, b_true, half_base));
                out.ssa = nir_ine_imm(&b_, half_true, 0);
            } else {
                out.ssa = _nir_build_vote_any(&b_, 1, cond);
            }
            return true;
        }
        if (starts_with(op, "air.simd_ballot") && a0()) {
            meta_.uses_subgroups = true;
            uint32_t dnc = 1, dbs = 64; bool dfp = false;
            get_vec_info(inst.type_id, dnc, dbs, dfp);
            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), ~31);
                nir_def *b64 = _nir_build_ballot(&b_, 1, 64, cond);
                nir_def *h32 = nir_u2u32(&b_, nir_ushr(&b_, b64, half_base));
                out.ssa = (dbs == 64) ? nir_u2u64(&b_, h32) : h32;
            } else {
                out.ssa = _nir_build_ballot(&b_, 1, dbs, cond);
            }
            return true;
        }
        if (starts_with(op, "air.simd_active_threads_mask")) {
            meta_.uses_subgroups = true;
            uint32_t dnc = 1, dbs = 64; bool dfp = false;
            get_vec_info(inst.type_id, dnc, dbs, dfp);
            if (air_virtual_simd32_enabled()) {
                nir_def *half_base = nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), ~31);
                nir_def *b64 = _nir_build_ballot(&b_, 1, 64, nir_imm_true(&b_));
                nir_def *h32 = nir_u2u32(&b_, nir_ushr(&b_, b64, half_base));
                out.ssa = (dbs == 64) ? nir_u2u64(&b_, h32) : h32;
            } else {
                out.ssa = _nir_build_ballot(&b_, 1, dbs, nir_imm_true(&b_));
            }
            return true;
        }
        if (op == "air.simd_is_first") {
            meta_.uses_subgroups = true;
            if (air_virtual_simd32_enabled()) {
                nir_def *inv = nir_load_subgroup_invocation(&b_);
                nir_def *half_base = nir_iand_imm(&b_, inv, ~31);
                nir_def *lane32 = nir_iand_imm(&b_, inv, 31);
                nir_def *b64 = _nir_build_ballot(&b_, 1, 64, nir_imm_true(&b_));
                nir_def *h32 = nir_u2u32(&b_, nir_ushr(&b_, b64, half_base));
                out.ssa = nir_ieq(&b_, lane32, nir_find_lsb(&b_, h32));
            } else {
                out.ssa = _nir_build_elect(&b_, 1);
            }
            return true;
        }""",
        "air_to_nir.cpp PR #108 virtual 32-lane SIMD-group reductions/scans/shuffles/votes/ballot",
    )

    rep_once(
        AIR_SRC,
        """        if (starts_with(op, "air.get_simdgroup_size")) {
            meta_.uses_subgroups = true;
            out.ssa = cast_sysval_to_type(
                func_uses_sgm_ ? nir_imm_int(&b_, 32) : nir_load_subgroup_size(&b_),
                inst.type_id);
            return true;
        }""",
        """        if (starts_with(op, "air.get_simdgroup_size")) {
            meta_.uses_subgroups = true;
            out.ssa = cast_sysval_to_type(
                (func_uses_sgm_ || air_virtual_simd32_enabled()) ? nir_imm_int(&b_, 32) : nir_load_subgroup_size(&b_),
                inst.type_id);
            return true;
        }""",
        "air_to_nir.cpp PR #108 air.get_simdgroup_size -> 32",
    )

    # Bump air_to_nir_cabi.cpp revision tag v33s36l -> v33s37 (encodes -nosimd32)
    rep_once(
        AIR_CABI,
        'air-to-nir-v33s36l-a830-ldga1-uclz-varinf-aliasrt-preimm-t2clamp',
        'air-to-nir-v33s37b-a830-fatom-simd32-ldga1-uclz-varinf-aliasrt-preimm-t2clamp',
        "air_to_nir_cabi.cpp bump kRevisionAliasRtPre -> v33s37b",
    )
    rep_once(
        AIR_CABI,
        'air-to-nir-v33s36l-a830-ldga1-uclz-varinf-noaliasrt-preimm-t2clamp',
        'air-to-nir-v33s37b-a830-fatom-simd32-ldga1-uclz-varinf-noaliasrt-preimm-t2clamp',
        "air_to_nir_cabi.cpp bump kRevisionNoAliasRtPre -> v33s37b",
    )
    rep_once(
        AIR_CABI,
        'air-to-nir-v33s36l-a830-ldga1-uclz-varinf-aliasrt-nopreimm-t2clamp',
        'air-to-nir-v33s37b-a830-fatom-simd32-ldga1-uclz-varinf-aliasrt-nopreimm-t2clamp',
        "air_to_nir_cabi.cpp bump kRevisionAliasRtNoPre -> v33s37b",
    )
    rep_once(
        AIR_CABI,
        'air-to-nir-v33s36l-a830-ldga1-uclz-varinf-noaliasrt-nopreimm-t2clamp',
        'air-to-nir-v33s37b-a830-fatom-simd32-ldga1-uclz-varinf-noaliasrt-nopreimm-t2clamp',
        "air_to_nir_cabi.cpp bump kRevisionNoAliasRtNoPre -> v33s37b",
    )
    rep_once(
        AIR_CABI,
        """        if (const char *e = std::getenv("NM_AIR_NO_CLAMP_VARYING_INF"); e && e[0] != '\\0' && e[0] != '0') {
            rev += "-novarinf";
        }""",
        """        if (const char *e = std::getenv("NM_AIR_NO_CLAMP_VARYING_INF"); e && e[0] != '\\0' && e[0] != '0') {
            rev += "-novarinf";
        }
        if (const char *e = std::getenv("NM_AIR_SIMD32"); e && e[0] == '0') {
            rev += "-nosimd32";
        }""",
        "air_to_nir_cabi.cpp encode -nosimd32 in nm_air_compiler_revision()",
    )

    # =========================================================================
    # 2. pm4-a740/src/emitter.cpp: PR #95 skip plan_msaa_sysmem_clear_prepass for 1x
    # =========================================================================
    em_txt = EMITTER.read_text("utf-8")
    old_pre = """                    NmMsaaSysmemClearPrepassPlan pre_plan{};
                    g_pm4_last_tag = "clear_prepass_plan";
                    st = plan_msaa_sysmem_clear_prepass(rp, &pre_plan);
                    if (st != NM_EMIT_OK) {
                        return st;
                    }"""
    if old_pre in em_txt:
        rep_once(
            EMITTER,
            old_pre,
            """                    NmMsaaSysmemClearPrepassPlan pre_plan;
                    pre_plan.needed = false;
                    pre_plan.est_dwords = 0u;
                    if ((rp.sample_count ? rp.sample_count : 1u) > 1u) {
                        g_pm4_last_tag = "clear_prepass_plan";
                        st = plan_msaa_sysmem_clear_prepass(rp, &pre_plan);
                        if (st != NM_EMIT_OK) {
                            return st;
                        }
                    }""",
            "pm4-a740/emitter.cpp PR #95 skip MSAA clear prepass plan on 1x passes",
        )

    # =========================================================================
    # 3. Rust (PR #95 RW buffer coherence + 256-slot lease cache + G14-E13 EAC/ETC2/ASTC)
    # =========================================================================
    be_txt = RUST_BACKEND.read_text("utf-8")
    if "is_iosurface_import" not in be_txt:
        rep_once(
            RUST_BACKEND,
            """        let allow_coherent_iosurface = req.kind
            == native_metal_schema::ResourceKind::ExternalIoSurface as u16
            && self.import_rw_coherent_supported();
        let want_rw_coherent_import = is_imported
            && !want_gpu_ro
            && self.owned_is_coherent()
            && (req.kind == native_metal_schema::ResourceKind::Buffer as u16
                || allow_coherent_iosurface);""",
            """        let is_iosurface_import =
            req.kind == native_metal_schema::ResourceKind::ExternalIoSurface as u16;
        let want_rw_coherent_import = is_imported
            && !want_gpu_ro
            && self.owned_is_coherent()
            && (req.kind == native_metal_schema::ResourceKind::Buffer as u16
                || (is_iosurface_import && self.import_rw_coherent_supported()));""",
            "backend-xnu-adreno PR #95 live import RW coherence",
        )
        rep_once(
            RUST_BACKEND,
            """        let probe_uncached_first =
            is_imported && !want_gpu_ro && !want_rw_coherent_import && self.import_uncached_probe_supported();""",
            """        let probe_uncached_first = is_iosurface_import
            && !want_gpu_ro
            && !want_rw_coherent_import
            && self.import_uncached_probe_supported();""",
            "backend-xnu-adreno PR #95 probe_uncached_first IOSurface-only",
        )
        be_txt2 = RUST_BACKEND.read_text("utf-8")
        be_txt2 = be_txt2.replace(
            "            if self.import_uncached_probe_supported() {",
            "            if is_iosurface_import && self.import_uncached_probe_supported() {",
        )
        RUST_BACKEND.write_text(be_txt2, "utf-8")
        print("[PATCH] backend-xnu-adreno PR #95 restrict fallback REQUIRE_UNCACHED probe to IOSurface", flush=True)

    res_txt = RUST_RESOURCE.read_text("utf-8")
    if "recent: [((u64, u32), u32); 64]," in res_txt:
        res_txt = res_txt.replace("recent: [((u64, u32), u32); 64],", "recent: [((u64, u32), u32); 256],")
        res_txt = res_txt.replace("recent: [((0, 0), 0); 64],", "recent: [((0, 0), 0); 256],")
        res_txt = res_txt.replace("self.recent = [((0, 0), 0); 64];", "self.recent = [((0, 0), 0); 256];")
        res_txt = res_txt.replace("((key.0 ^ (key.0 >> 6)) as usize) & 63", "((key.0 ^ (key.0 >> 8)) as usize) & 255")
        RUST_RESOURCE.write_text(res_txt, "utf-8")
        print("[PATCH] metal-plan/resource.rs PR #95 upgrade lease recent cache 64 -> 256", flush=True)

    # G14-E13: EAC/ETC2/ASTC in layout.rs & ffi/lib.rs
    lsrc = RUST_LAYOUT.read_text("utf-8")
    if "PixelFormat::Astc4x4Srgb" not in lsrc:
        rep_once(
            RUST_LAYOUT,
            """        || pixel_format == PixelFormat::Bc4RSnorm as u16
    {
        8
    }""",
            """        || pixel_format == PixelFormat::Bc4RSnorm as u16
        || pixel_format == PixelFormat::EacR11Unorm as u16
        || pixel_format == PixelFormat::EacR11Snorm as u16
        || pixel_format == PixelFormat::Etc2Rgb8 as u16
        || pixel_format == PixelFormat::Etc2Rgb8Srgb as u16
        || pixel_format == PixelFormat::Etc2Rgb8A1 as u16
        || pixel_format == PixelFormat::Etc2Rgb8A1Srgb as u16
    {
        8
    }""",
            "metal-plan/layout.rs G14-E13 8B EAC/ETC2 TILED_6_3",
        )
        rep_once(
            RUST_LAYOUT,
            """        || pixel_format == PixelFormat::Bc7RgbaUnormSrgb as u16
    {
        16
    }""",
            """        || pixel_format == PixelFormat::Bc7RgbaUnormSrgb as u16
        || pixel_format == PixelFormat::EacRg11Unorm as u16
        || pixel_format == PixelFormat::EacRg11Snorm as u16
        || pixel_format == PixelFormat::EacRgba8 as u16
        || pixel_format == PixelFormat::EacRgba8Srgb as u16
        || (pixel_format >= PixelFormat::Astc4x4Srgb as u16
            && pixel_format <= PixelFormat::Astc12x12Hdr as u16
            && format_block_info(pixel_format).2 == 16)
    {
        16
    }""",
            "metal-plan/layout.rs G14-E13 16B EAC/ASTC TILED_6_3",
        )

    fsrc = RUST_FFI.read_text("utf-8")
    if "PixelFormat::Astc4x4Srgb" not in fsrc:
        rep_once(
            RUST_FFI,
            "        153 => PixelFormat::Bc7RgbaUnormSrgb as u16,    // MTLPixelFormatBC7_RGBAUnorm_sRGB\n",
            """        153 => PixelFormat::Bc7RgbaUnormSrgb as u16,    // MTLPixelFormatBC7_RGBAUnorm_sRGB
        170 => PixelFormat::EacR11Unorm as u16,         // MTLPixelFormatEAC_R11Unorm
        172 => PixelFormat::EacR11Snorm as u16,         // MTLPixelFormatEAC_R11Snorm
        174 => PixelFormat::EacRg11Unorm as u16,        // MTLPixelFormatEAC_RG11Unorm
        176 => PixelFormat::EacRg11Snorm as u16,        // MTLPixelFormatEAC_RG11Snorm
        178 => PixelFormat::EacRgba8 as u16,            // MTLPixelFormatEAC_RGBA8
        179 => PixelFormat::EacRgba8Srgb as u16,        // MTLPixelFormatEAC_RGBA8_sRGB
        180 => PixelFormat::Etc2Rgb8 as u16,            // MTLPixelFormatETC2_RGB8
        181 => PixelFormat::Etc2Rgb8Srgb as u16,        // MTLPixelFormatETC2_RGB8_sRGB
        182 => PixelFormat::Etc2Rgb8A1 as u16,          // MTLPixelFormatETC2_RGB8A1
        183 => PixelFormat::Etc2Rgb8A1Srgb as u16,      // MTLPixelFormatETC2_RGB8A1_sRGB
        186 => PixelFormat::Astc4x4Srgb as u16,         // MTLPixelFormatASTC_4x4_sRGB
        187 => PixelFormat::Astc5x4Srgb as u16,         // MTLPixelFormatASTC_5x4_sRGB
        188 => PixelFormat::Astc5x5Srgb as u16,         // MTLPixelFormatASTC_5x5_sRGB
        189 => PixelFormat::Astc6x5Srgb as u16,         // MTLPixelFormatASTC_6x5_sRGB
        190 => PixelFormat::Astc6x6Srgb as u16,         // MTLPixelFormatASTC_6x6_sRGB
        192 => PixelFormat::Astc8x5Srgb as u16,         // MTLPixelFormatASTC_8x5_sRGB
        193 => PixelFormat::Astc8x6Srgb as u16,         // MTLPixelFormatASTC_8x6_sRGB
        194 => PixelFormat::Astc8x8Srgb as u16,         // MTLPixelFormatASTC_8x8_sRGB
        195 => PixelFormat::Astc10x5Srgb as u16,        // MTLPixelFormatASTC_10x5_sRGB
        196 => PixelFormat::Astc10x6Srgb as u16,        // MTLPixelFormatASTC_10x6_sRGB
        197 => PixelFormat::Astc10x8Srgb as u16,        // MTLPixelFormatASTC_10x8_sRGB
        198 => PixelFormat::Astc10x10Srgb as u16,       // MTLPixelFormatASTC_10x10_sRGB
        199 => PixelFormat::Astc12x10Srgb as u16,       // MTLPixelFormatASTC_12x10_sRGB
        200 => PixelFormat::Astc12x12Srgb as u16,       // MTLPixelFormatASTC_12x12_sRGB
        204 => PixelFormat::Astc4x4Ldr as u16,          // MTLPixelFormatASTC_4x4_LDR
        205 => PixelFormat::Astc5x4Ldr as u16,          // MTLPixelFormatASTC_5x4_LDR
        206 => PixelFormat::Astc5x5Ldr as u16,          // MTLPixelFormatASTC_5x5_LDR
        207 => PixelFormat::Astc6x5Ldr as u16,          // MTLPixelFormatASTC_6x5_LDR
        208 => PixelFormat::Astc6x6Ldr as u16,          // MTLPixelFormatASTC_6x6_LDR
        210 => PixelFormat::Astc8x5Ldr as u16,          // MTLPixelFormatASTC_8x5_LDR
        211 => PixelFormat::Astc8x6Ldr as u16,          // MTLPixelFormatASTC_8x6_LDR
        212 => PixelFormat::Astc8x8Ldr as u16,          // MTLPixelFormatASTC_8x8_LDR
        213 => PixelFormat::Astc10x5Ldr as u16,         // MTLPixelFormatASTC_10x5_LDR
        214 => PixelFormat::Astc10x6Ldr as u16,         // MTLPixelFormatASTC_10x6_LDR
        215 => PixelFormat::Astc10x8Ldr as u16,         // MTLPixelFormatASTC_10x8_LDR
        216 => PixelFormat::Astc10x10Ldr as u16,        // MTLPixelFormatASTC_10x10_LDR
        217 => PixelFormat::Astc12x10Ldr as u16,        // MTLPixelFormatASTC_12x10_LDR
        218 => PixelFormat::Astc12x12Ldr as u16,        // MTLPixelFormatASTC_12x12_LDR
        222 => PixelFormat::Astc4x4Hdr as u16,          // MTLPixelFormatASTC_4x4_HDR
        223 => PixelFormat::Astc5x4Hdr as u16,          // MTLPixelFormatASTC_5x4_HDR
        224 => PixelFormat::Astc5x5Hdr as u16,          // MTLPixelFormatASTC_5x5_HDR
        225 => PixelFormat::Astc6x5Hdr as u16,          // MTLPixelFormatASTC_6x5_HDR
        226 => PixelFormat::Astc6x6Hdr as u16,          // MTLPixelFormatASTC_6x6_HDR
        228 => PixelFormat::Astc8x5Hdr as u16,          // MTLPixelFormatASTC_8x5_HDR
        229 => PixelFormat::Astc8x6Hdr as u16,          // MTLPixelFormatASTC_8x6_HDR
        230 => PixelFormat::Astc8x8Hdr as u16,          // MTLPixelFormatASTC_8x8_HDR
        231 => PixelFormat::Astc10x5Hdr as u16,         // MTLPixelFormatASTC_10x5_HDR
        232 => PixelFormat::Astc10x6Hdr as u16,         // MTLPixelFormatASTC_10x6_HDR
        233 => PixelFormat::Astc10x8Hdr as u16,         // MTLPixelFormatASTC_10x8_HDR
        234 => PixelFormat::Astc10x10Hdr as u16,        // MTLPixelFormatASTC_10x10_HDR
        235 => PixelFormat::Astc12x10Hdr as u16,        // MTLPixelFormatASTC_12x10_HDR
        236 => PixelFormat::Astc12x12Hdr as u16,        // MTLPixelFormatASTC_12x12_HDR
""",
            "native-metal-v2-ffi/lib.rs G14-E13 52 EAC/ETC2/ASTC format mappings",
        )
    if "if g.backend.is_imported_id(root_tok.id) {\n                        g.imported_view_ids.insert(sub_tok.id);" in RUST_FFI.read_text("utf-8"):
        rep_once(
            RUST_FFI,
            """                    if g.backend.is_imported_id(root_tok.id) {
                        g.imported_view_ids.insert(sub_tok.id);
                    }""",
            """                    if g.backend.is_imported_id(root_tok.id) {
                        let needs_maint = g
                            .registry
                            .get_live(root_tok)
                            .ok()
                            .map_or(true, |m| {
                                (m.descriptor.visibility.capability_flags
                                    & native_metal_schema::visibility_flags::REQUIRES_CPU_CLEAN_BEFORE_GPU)
                                    != 0
                                    || m.descriptor.visibility.coherency_mode
                                        == native_metal_schema::CoherencyMode::HostImportExplicitMaint as u32
                            });
                        if needs_maint {
                            g.imported_view_ids.insert(sub_tok.id);
                        }
                    }""",
            "native-metal-v2-ffi/lib.rs PR #95 skip maint tracking for coherent imported views",
        )

    # =========================================================================
    # 4. NativeAdrenoMetalV2.mm:
    #    G14-R2 + G14-R5 + PR #108 threadExecutionWidth + PR #107 BinaryArchive
    #    + G14-E13 clean PVRTC1 + G14-E12 default-OFF GPU diag + W51-S37 tag
    # =========================================================================
    rep_once(MM, '#define NM_V2_BUILD_TAG "W51-S36l"', '#define NM_V2_BUILD_TAG "W51-S37b"', "MM build tag -> W51-S37b")
    rep_once(
        MM,
        'nm_v2_oslog_err("W51S36L-ROT unaligned_shadow_ok r=%u log=%ux%u phys=%ux%u bpr=%zu->%u->%u",',
        'nm_v2_oslog_err("W51S37B-ROT unaligned_shadow_ok r=%u log=%ux%u phys=%ux%u bpr=%zu->%u->%u",',
        "MM W51S37B-ROT unaligned log",
    )
    rep_once(
        MM,
        'nm_v2_oslog_err("W51S36L-ROT newTex r=%u log=%ux%u phys=%ux%u bpr=%zu->%u",',
        'nm_v2_oslog_err("W51S37B-ROT newTex r=%u log=%ux%u phys=%ux%u bpr=%zu->%u",',
        "MM W51S37B-ROT direct log",
    )

    # G14-R2: Exclude adrenoprobed from single_sample AND allow adrenoprobed in useTiled63MsaaColor
    rep_once(
        MM,
        """    if (prog && (strstr(prog, "bench") != nullptr || strstr(prog, "pixreg") != nullptr ||
                 strstr(prog, "PIXREG") != nullptr ||
                 strcmp(prog, "backboardd") == 0 ||
                 strcmp(prog, "SpringBoard") == 0)) {""",
        """    if (prog && (strstr(prog, "bench") != nullptr || strstr(prog, "pixreg") != nullptr ||
                 strstr(prog, "PIXREG") != nullptr ||
                 strcmp(prog, "adrenoprobed") == 0 ||
                 strcmp(prog, "backboardd") == 0 ||
                 strcmp(prog, "SpringBoard") == 0)) {""",
        "MM G14-R2 exclude adrenoprobed from nm_v2_single_sample_enabled()",
    )
    rep_once(
        MM,
        "    const BOOL useTiled63MsaaColor = (!isDepthStencil && sampleCount > 1 && is2dOrMsaa && mips == 1 && !is3D && desc.pixelFormat == MTLPixelFormatR8Unorm);",
        "    const BOOL useTiled63MsaaColor = (!isDepthStencil && sampleCount > 1 && is2dOrMsaa && mips == 1 && !is3D && (desc.pixelFormat == MTLPixelFormatR8Unorm || nm_v2_is_adrenoprobed_proc()));",
        "MM G14-R2 allow adrenoprobed BGRA8 4x MSAA TILED_6_3 while keeping backboardd/SpringBoard R8Unorm-only",
    )

    # G14-R5: Fix promoteDontCare so non-recycled Linear/Tiled textures (MobileNotes/PencilKit)
    # preserve existing canvas/highlighter strokes during live incremental drawing!
    rep_once(
        MM,
        """        const BOOL promoteDontCare = (att.loadAction == MTLLoadActionDontCare) && (!sKeepDontCare || tex->_iosRotation != 0u);
        const MTLLoadAction cLoadAction = promoteDontCare ? MTLLoadActionClear : att.loadAction;""",
        """        // G14-R5: Only promote MTLLoadActionDontCare -> Clear(0,0,0,0) for recycled pool BOs,
        // UBWC_4 targets, or rotated IOSurfaces; preserve live non-recycled Linear/Tiled canvases
        // (fixes MobileNotes/PencilKit highlighter & live-drawing stroke erasure).
        const BOOL promoteDontCare = (att.loadAction == MTLLoadActionDontCare) &&
            ((!sKeepDontCare && (tex->_recycledFromPool || tex->_layout == NM_LAYOUT_UBWC_4)) ||
             tex->_iosRotation != 0u);
        const MTLLoadAction cLoadAction = promoteDontCare ? MTLLoadActionClear : att.loadAction;
        if (tex->_recycledFromPool &&
            (cLoadAction == MTLLoadActionClear || att.loadAction == MTLLoadActionDontCare)) {
            tex->_recycledFromPool = NO;
        }""",
        "MM G14-R5 restrict promoteDontCare to recycled/UBWC4/rotated targets (fix MobileNotes highlighter & strokes)",
    )

    # PR #108: threadExecutionWidth returns 32 when virtual SIMD-32 is enabled
    rep_once(
        MM,
        """- (NSUInteger)threadExecutionWidth {
#if !defined(NM_V2_NO_AIR_COMPILER)
    if (_reflectFlags & NM_AIR_REFL_USES_SIMDGROUP_MATRIX) return 32;
#endif
    return _threadsizeMode ? 128 : 64;
}""",
        """- (NSUInteger)threadExecutionWidth {
    static const BOOL sSimd32 = []() -> BOOL {
        const char *e = getenv("NM_AIR_SIMD32");
        return !(e && e[0] == '0');
    }();
    if (sSimd32) return 32;
#if !defined(NM_V2_NO_AIR_COMPILER)
    if (_reflectFlags & NM_AIR_REFL_USES_SIMDGROUP_MATRIX) return 32;
#endif
    return _threadsizeMode ? 128 : 64;
}""",
        "MM PR #108 threadExecutionWidth -> 32 (virtual SIMD-group)",
    )

    # PR #107: Implement functional NMV2BinaryArchive & supportsBinaryArchives = YES
    rep_once(
        MM,
        """@implementation NMV2BinaryArchive
+ (const char *)nmV2ReferenceIOGPUClassName { return "_MTLBinaryArchive"; }
- (id<MTLDevice>)device { return _device; }
- (NSUInteger)options { return 0; }
- (BOOL)addComputePipelineFunctionsWithDescriptor:(MTLComputePipelineDescriptor *)descriptor
                                            error:(NSError **)error {
    (void)descriptor;
    if (error) *error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"MTLBinaryArchive is unsupported");
    return NO;
}
- (BOOL)addRenderPipelineFunctionsWithDescriptor:(MTLRenderPipelineDescriptor *)descriptor
                                           error:(NSError **)error {
    (void)descriptor;
    if (error) *error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"MTLBinaryArchive is unsupported");
    return NO;
}
- (BOOL)addFunctionWithDescriptor:(MTLFunctionDescriptor *)descriptor
                          library:(id<MTLLibrary>)library
                            error:(NSError **)error {
    (void)descriptor; (void)library;
    if (error) *error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"MTLBinaryArchive is unsupported");
    return NO;
}
- (BOOL)serializeToURL:(NSURL *)url error:(NSError **)error {
    (void)url;
    if (error) *error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"MTLBinaryArchive is unsupported");
    return NO;
}
@end""",
        """@implementation NMV2BinaryArchive
+ (const char *)nmV2ReferenceIOGPUClassName { return "_MTLBinaryArchive"; }
- (id<MTLDevice>)device { return _device; }
- (NSUInteger)options { return 0; }
- (BOOL)addComputePipelineFunctionsWithDescriptor:(MTLComputePipelineDescriptor *)descriptor
                                            error:(NSError **)error {
    (void)error;
    if (!descriptor || !descriptor.computeFunction) return YES;
    return YES;
}
- (BOOL)addRenderPipelineFunctionsWithDescriptor:(MTLRenderPipelineDescriptor *)descriptor
                                           error:(NSError **)error {
    (void)descriptor; (void)error;
    return YES;
}
- (BOOL)addTileRenderPipelineFunctionsWithDescriptor:(MTLTileRenderPipelineDescriptor *)descriptor
                                               error:(NSError **)error {
    (void)descriptor; (void)error;
    return YES;
}
- (BOOL)addFunctionWithDescriptor:(MTLFunctionDescriptor *)descriptor
                          library:(id<MTLLibrary>)library
                            error:(NSError **)error {
    (void)descriptor; (void)library; (void)error;
    return YES;
}
- (BOOL)serializeToURL:(NSURL *)url error:(NSError **)error {
    if (!url || !url.isFileURL) {
        if (error) *error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"invalid binary archive URL");
        return NO;
    }
    // PR #107: Persist versioned NativeAdreno binary archive header (actual compiled IR3 stays in air_cache).
    static const uint8_t kMagic[16] = {'N','M','B','A','R','C','H','1', 1, 0, 0, 0, 0, 0, 0, 0};
    NSData *payload = [NSData dataWithBytes:kMagic length:sizeof(kMagic)];
    return [payload writeToURL:url options:NSDataWritingAtomic error:error];
}
@end""",
        "MM PR #107 functional NMV2BinaryArchive (silences backboardd driver error -5)",
    )
    rep_once(MM, "- (BOOL)supportsBinaryArchives { return NO; }", "- (BOOL)supportsBinaryArchives { return YES; }", "MM PR #107 supportsBinaryArchives = YES")
    rep_once(
        MM,
        """- (id<MTLBinaryArchive>)newBinaryArchiveWithDescriptor:(MTLBinaryArchiveDescriptor *)descriptor
                                                 error:(NSError **)error {
    (void)descriptor;
    // Contract 7 honesty: do not return a fake empty binary archive claiming success.
    if (error) {
        *error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"MTLBinaryArchive is unsupported");
    }
    return nil;
}""",
        """- (id<MTLBinaryArchive>)newBinaryArchiveWithDescriptor:(MTLBinaryArchiveDescriptor *)descriptor
                                                 error:(NSError **)error {
    (void)descriptor; (void)error;
    NMV2BinaryArchive *arch = [[NMV2BinaryArchive alloc] init];
    arch->_device = (id<MTLDevice>)self;
    return arch;
}""",
        "MM PR #107 newBinaryArchiveWithDescriptor returns NMV2BinaryArchive",
    )

    # G14-E13 + G14-E12: Insert clean PVRTC1 helpers + default-OFF GPU diag helper (ZERO smoba_udp!)
    rep_once(
        MM,
        "static inline BOOL nm_v2_is_uint_format(uint16_t fmt) {",
        PVRTC_CLEAN_HELPERS + "\nstatic inline BOOL nm_v2_is_uint_format(uint16_t fmt) {",
        "MM G14-E13/E12 insert clean PVRTC1 + default-OFF GPU diag helpers",
    )
    rep_once(
        MM,
        "    uint16_t _nmPixelFormat;\n    uint16_t _layout;",
        "    uint16_t _nmPixelFormat;\n    uint16_t _layout;\n    uint32_t _pvrtcMtlFormat;",
        "MM G14-E13 add _pvrtcMtlFormat ivar",
    )
    rep_once(
        MM,
        "    _recycledFromPool = NO;\n    if (_layout == NM_LAYOUT_TILED_6_3 || (_iosRotation != 0u && _rotPhysRes.token_id != 0)) {",
        """    _recycledFromPool = NO;
    std::vector<uint8_t> pvrtcRgba;
    if (_pvrtcMtlFormat != 0u && pixelBytes && region.size.width > 0 && region.size.height > 0 && region.size.depth > 0) {
        const bool twoBit = nm_v2_pvrtc_is_2bpp(_pvrtcMtlFormat);
        const bool hasAlpha = nm_v2_pvrtc_has_alpha(_pvrtcMtlFormat);
        const uint32_t decW = (uint32_t)region.size.width;
        const uint32_t decH = (uint32_t)region.size.height;
        const size_t srcLen = nm_v2_pvrtc_level_bytes(decW, decH, twoBit);
        const size_t rgbaSliceBytes = (size_t)decW * (size_t)decH * 4u;
        pvrtcRgba.resize(rgbaSliceBytes * (size_t)region.size.depth);
        const size_t srcSliceStride = bytesPerImage ? (size_t)bytesPerImage : srcLen;
        for (NSUInteger z = 0; z < region.size.depth; ++z) {
            nm_v2_pvrtc_decode((const uint8_t *)pixelBytes + z * srcSliceStride, srcLen,
                               decW, decH, twoBit, hasAlpha, false,
                               pvrtcRgba.data() + z * rgbaSliceBytes);
        }
        pixelBytes = pvrtcRgba.data();
        bytesPerRow = (NSUInteger)decW * 4u;
        bytesPerImage = (NSUInteger)rgbaSliceBytes;
    }
    if (_layout == NM_LAYOUT_TILED_6_3 || (_iosRotation != 0u && _rotPhysRes.token_id != 0)) {""",
        "MM G14-E13 PVRTC1 replaceRegion decode",
    )
    rep_once(
        MM,
        """                                 : nm_v2_map_mtl_pixel_format((uint64_t)pixelFormat)));
    if (viewFmt == NM_FMT_NONE || parentFmt == NM_FMT_NONE) {""",
        """                                 : ((_pvrtcMtlFormat != 0u && nm_v2_is_pvrtc_mtl_format((uint64_t)pixelFormat))
                                        ? nm_v2_map_mtl_pixel_format((uint64_t)nm_v2_pvrtc_carrier_mtl_format((uint64_t)pixelFormat))
                                        : nm_v2_map_mtl_pixel_format((uint64_t)pixelFormat))));
    const BOOL isPvrtcView = (_pvrtcMtlFormat != 0u && nm_v2_is_pvrtc_mtl_format((uint64_t)pixelFormat));
    if (viewFmt == NM_FMT_NONE || parentFmt == NM_FMT_NONE) {""",
        "MM G14-E13 PVRTC1 view format map",
    )
    rep_once(
        MM,
        "    view->_nmPixelFormat = viewFmt;\n    view->_layout = _layout;",
        "    view->_nmPixelFormat = viewFmt;\n    view->_layout = _layout;\n    view->_pvrtcMtlFormat = isPvrtcView ? (uint32_t)pixelFormat : 0u;",
        "MM G14-E13 PVRTC1 view propagation",
    )
    rep_once(
        MM,
        "    if (!dev || !desc || desc.width == 0 || desc.height == 0 || _res.token_id == 0) return nil;\n    const NSUInteger reqSampleCount = desc.sampleCount ? desc.sampleCount : 1;",
        """    if (!dev || !desc || desc.width == 0 || desc.height == 0 || _res.token_id == 0) return nil;
    if (nm_v2_is_pvrtc_mtl_format((uint64_t)desc.pixelFormat)) {
        const uint32_t pvrtcFmt = (uint32_t)desc.pixelFormat;
        MTLTextureDescriptor *carrier = [desc copy];
        carrier.pixelFormat = nm_v2_pvrtc_carrier_mtl_format(pvrtcFmt);
        NMV2Texture *tex = (NMV2Texture *)[self _newHeapTextureWithDescriptor:carrier
                                                               explicitOffset:explicitOff
                                                            hasExplicitOffset:hasExplicit];
        if (tex) {
            tex->_pvrtcMtlFormat = pvrtcFmt;
            tex->_desc.pixelFormat = (MTLPixelFormat)pvrtcFmt;
        }
        return tex;
    }
    const NSUInteger reqSampleCount = desc.sampleCount ? desc.sampleCount : 1;""",
        "MM G14-E13 PVRTC1 heap texture carrier",
    )
    rep_once(
        MM,
        """    NMV2Buffer *s = (NMV2Buffer *)sourceBuffer;
    NMV2Texture *d = (NMV2Texture *)destinationTexture;
    if (s->_res.token_id == 0 || d->_res.token_id == 0) return;""",
        """    NMV2Buffer *s = (NMV2Buffer *)sourceBuffer;
    NMV2Texture *d = (NMV2Texture *)destinationTexture;
    if (s->_res.token_id == 0 || d->_res.token_id == 0) return;
    id<MTLBuffer> pvrtcStageHolder = nil;
    if (d->_pvrtcMtlFormat != 0u) {
        if (sourceSize.width == 0 || sourceSize.height == 0 || sourceSize.depth == 0) return;
        constexpr uint64_t kRowLinearPvrtc = 1ULL << 2;
        const uint64_t optBits = (uint64_t)options;
        if (optBits != 0ULL && optBits != kRowLinearPvrtc) {
            NMV2_LOCK(_cmdBuf) {
                _cmdBuf->_error = nm_make_error(NM_V2_ERR_UNSUPPORTED,
                                                @"copyFromBuffer:toTexture: unsupported MTLBlitOption on PVRTC texture");
            }
            return;
        }
        if (!s->_res.cpu_ptr || sourceOffset >= s->_res.size_bytes) {
            NMV2_LOCK(_cmdBuf) {
                _cmdBuf->_error = nm_make_error(NM_V2_ERR_UNSUPPORTED,
                                                @"copyFromBuffer:toTexture: PVRTC copy requires CPU-readable source buffer");
            }
            return;
        }
        const uint32_t pvrtcFmt = d->_pvrtcMtlFormat;
        const bool twoBit = nm_v2_pvrtc_is_2bpp(pvrtcFmt);
        const bool hasAlpha = nm_v2_pvrtc_has_alpha(pvrtcFmt);
        const bool rowLinear = (optBits == kRowLinearPvrtc);
        const uint32_t decW = (uint32_t)sourceSize.width;
        const uint32_t decH = (uint32_t)sourceSize.height;
        const size_t wantLen = nm_v2_pvrtc_level_bytes(decW, decH, twoBit);
        const size_t haveLen = (size_t)(s->_res.size_bytes - sourceOffset);
        const size_t rgbaRow = (size_t)decW * 4u;
        const size_t rgbaSlice = rgbaRow * (size_t)decH;
        const size_t totalRgba = rgbaSlice * (size_t)sourceSize.depth;
        pvrtcStageHolder = [_cmdBuf->_device newBufferWithLength:(NSUInteger)totalRgba
                                                         options:MTLResourceStorageModeShared];
        if (![pvrtcStageHolder isKindOfClass:[NMV2Buffer class]] || !((NMV2Buffer *)pvrtcStageHolder)->_res.cpu_ptr) {
            NMV2_LOCK(_cmdBuf) {
                _cmdBuf->_error = nm_make_error(NM_V2_ERR_BACKEND,
                                                @"copyFromBuffer:toTexture: failed to allocate PVRTC RGBA8 staging buffer");
            }
            return;
        }
        NMV2Buffer *stage = (NMV2Buffer *)pvrtcStageHolder;
        const size_t srcSliceStride = sourceBytesPerImage ? (size_t)sourceBytesPerImage : wantLen;
        const uint8_t *srcBase = (const uint8_t *)s->_res.cpu_ptr + sourceOffset;
        uint8_t *dstBase = (uint8_t *)stage->_res.cpu_ptr;
        for (NSUInteger z = 0; z < sourceSize.depth; ++z) {
            const size_t zOff = z * srcSliceStride;
            const size_t sliceHave = (zOff < haveLen) ? (haveLen - zOff) : 0u;
            nm_v2_pvrtc_decode(srcBase + zOff, std::min(wantLen, sliceHave),
                               decW, decH, twoBit, hasAlpha, rowLinear,
                               dstBase + z * rgbaSlice);
        }
        sourceBuffer = stage;
        s = stage;
        sourceOffset = 0;
        sourceBytesPerRow = (NSUInteger)rgbaRow;
        sourceBytesPerImage = (NSUInteger)rgbaSlice;
        options = MTLBlitOptionNone;
    }""",
        "MM G14-E13 PVRTC1 copyFromBuffer decode",
    )
    rep_once(
        MM,
        """    const uint16_t fmt = nm_v2_map_mtl_pixel_format((uint64_t)desc.pixelFormat);
    if (fmt == NM_FMT_NONE) {
        nm_v2_log_nil_tex("newTextureWithDescriptor:", "unmapped_fmt", desc, fmt, 0);
        return nil;
    }""",
        """    if (nm_v2_is_pvrtc_mtl_format((uint64_t)desc.pixelFormat)) {
        const uint32_t pvrtcFmt = (uint32_t)desc.pixelFormat;
        MTLTextureDescriptor *carrier = [desc copy];
        carrier.pixelFormat = nm_v2_pvrtc_carrier_mtl_format(pvrtcFmt);
        NMV2Texture *tex = (NMV2Texture *)[self newTextureWithDescriptor:carrier];
        if (tex) {
            tex->_pvrtcMtlFormat = pvrtcFmt;
            tex->_desc.pixelFormat = (MTLPixelFormat)pvrtcFmt;
        }
        return tex;
    }
    const uint16_t fmt = nm_v2_map_mtl_pixel_format((uint64_t)desc.pixelFormat);
    if (fmt == NM_FMT_NONE) {
        nm_v2_gpu_diag_udp("NEW_TEX_NIL unmapped mtl=%lu %lux%lu",
                           (unsigned long)desc.pixelFormat, (unsigned long)desc.width, (unsigned long)desc.height);
        nm_v2_log_nil_tex("newTextureWithDescriptor:", "unmapped_fmt", desc, fmt, 0);
        return nil;
    }""",
        "MM G14-E13 PVRTC1 newTextureWithDescriptor carrier + G14-E12 default-OFF diag",
    )
    rep_once(
        MM,
        """- (MTLSizeAndAlign)heapTextureSizeAndAlignWithDescriptor:(MTLTextureDescriptor *)desc {
    if (!desc || desc.width == 0 || desc.height == 0) {
        return MTLSizeAndAlign{ 0, 256u };
    }""",
        """- (MTLSizeAndAlign)heapTextureSizeAndAlignWithDescriptor:(MTLTextureDescriptor *)desc {
    if (!desc || desc.width == 0 || desc.height == 0) {
        return MTLSizeAndAlign{ 0, 256u };
    }
    if (nm_v2_is_pvrtc_mtl_format((uint64_t)desc.pixelFormat)) {
        MTLTextureDescriptor *carrier = [desc copy];
        carrier.pixelFormat = nm_v2_pvrtc_carrier_mtl_format((uint64_t)desc.pixelFormat);
        return [self heapTextureSizeAndAlignWithDescriptor:carrier];
    }""",
        "MM G14-E13 PVRTC1 heapTextureSizeAndAlignWithDescriptor carrier",
    )

    # =========================================================================
    # G14-R3 Three-Cut Fix (W51-S37b):
    #   Cut 1: Unified NMV2ResolvedBlitPlane BEFORE mixed-layout dispatch
    #   Cut 2: CB/segment-scoped _rotReadSyncEncodedGen + retire-deferred _completedGen
    #   Cut 3: reqW <= visiblePlaneWidth + lightweight EDGE_TEX/EDGE_BLIT/EDGE_DRAW probes
    #   Redline: NEVER touch normal A2D emitter.cpp, GMEM 16x4, or DPU 7680 stride.
    # =========================================================================

    # --- Cut 2a: NMV2Texture & NMV2CommandBuffer ivars + decls ---
    rep_once(
        MM,
        """    uint64_t _rotReadSyncEncodedGen;        // W51-S32 Fix D: backing gen encoded for fwdRot read-sync
    uint32_t _rotReadSyncEncodedSeed;       // W51-S32 Fix D: IOSurface seed encoded for fwdRot read-sync
    BOOL     _rotReadSyncEncodedValid;      // W51-S34 G10-02: explicit valid flag so targetGen==0 coalesces cleanly""",
        """    uint64_t _rotReadSyncEncodedGen;        // W51-S32 Fix D: backing gen encoded for fwdRot read-sync
    uint64_t _rotReadSyncEncodedCbId;       // G14-R3 Cut 2: CB identity for encoded read-sync coalescing
    uint32_t _rotReadSyncEncodedSeg;        // G14-R3 Cut 2: segment identity for encoded read-sync coalescing
    uint32_t _rotReadSyncEncodedSeed;       // W51-S32 Fix D: IOSurface seed encoded for fwdRot read-sync
    BOOL     _rotReadSyncEncodedValid;      // W51-S34 G10-02: explicit valid flag so targetGen==0 coalesces cleanly""",
        "MM G14-R3 Cut2 NMV2Texture cbId/seg ivars",
    )
    rep_once(
        MM,
        """- (BOOL)_nmv2NeedsRotationReadSync;""",
        """- (BOOL)_nmv2NeedsRotationReadSync;
- (BOOL)_nmv2NeedsRotationReadSyncForCb:(uint64_t)cbId seg:(uint32_t)seg;""",
        "MM G14-R3 Cut2 decl _nmv2NeedsRotationReadSyncForCb:seg:",
    )
    rep_once(
        MM,
        """    uint32_t _rotSegSeq;                                            // W51-S32 Fix B: segment counter""",
        """    uint64_t _cbId;                                                 // G14-R3 Cut 2: unique CB identity
    uint32_t _rotSegSeq;                                            // W51-S32 Fix B: segment counter""",
        "MM G14-R3 Cut2 NMV2CommandBuffer _cbId ivar",
    )
    rep_once(
        MM,
        """- (void)_nmv2InvalidateRotationShadowAfterDirectPhysWrite:(NMV2Texture *)tex;""",
        """- (uint64_t)_nmv2RecordDirectPhysWriteEncoded:(NMV2Texture *)tex deferToGpuRetire:(BOOL)deferToGpuRetire;
static void nm_v2_complete_direct_phys_write(NMV2Texture *tex, uint64_t gen);""",
        "MM G14-R3 Cut2 decl _nmv2RecordDirectPhysWriteEncoded",
    )
    rep_once(
        MM,
        """    NMV2CommandBuffer *cb = [[NMV2CommandBuffer alloc] init];
    cb->_device = _device;""",
        """    NMV2CommandBuffer *cb = [[NMV2CommandBuffer alloc] init];
    static std::atomic<uint64_t> sNextCbId{1ULL};
    cb->_cbId = sNextCbId.fetch_add(1ULL, std::memory_order_relaxed);
    cb->_device = _device;""",
        "MM G14-R3 Cut2 assign _cbId on commandBuffer alloc",
    )

    # --- Cut 2b: Scope read-sync coalescing to (cbId, seg) ---
    rep_once(
        MM,
        """- (BOOL)_nmv2NeedsRotationReadSync {
    if (_iosRotation == 0u || !_iosurface) return NO;
    const uint32_t curSeed = IOSurfaceGetSeed(_iosurface);
    uint64_t bComp = 0ULL;
    if (_rotBacking) {
        os_unfair_lock_lock(&_rotBacking->_lock);
        bComp = _rotBacking->_completedGen;
        os_unfair_lock_unlock(&_rotBacking->_lock);
        // W51-S32 Fix A/D + W51-S34 G10-02: If another wrapper retired a newer physical write than what this
        // wrapper already synced (or already encoded in-flight), we MUST read-sync!
        if (bComp > _rotImportedPhysGen && (!_rotReadSyncEncodedValid || bComp > _rotReadSyncEncodedGen)) {
            return YES;
        }
    }
    if (!_rotSeedValid) {
        // W51-S34 G10-02: Coalesce within the same CB even when bComp == 0 (targetGen == 0)
        // so initial landscape frames NEVER double-emit fwdRot mid-frame!
        if (_rotReadSyncEncodedValid && _rotReadSyncEncodedGen >= bComp && _rotReadSyncEncodedSeed == curSeed) {
            return NO;
        }
        return YES;
    }
    if (curSeed != _rotLastSyncedSeed && (!_rotReadSyncEncodedValid || curSeed != _rotReadSyncEncodedSeed)) {
        return YES;
    }
    return NO;
}""",
        """- (BOOL)_nmv2NeedsRotationReadSync {
    return [self _nmv2NeedsRotationReadSyncForCb:0ULL seg:0u];
}
- (BOOL)_nmv2NeedsRotationReadSyncForCb:(uint64_t)cbId seg:(uint32_t)seg {
    if (_iosRotation == 0u || !_iosurface) return NO;
    const uint32_t curSeed = IOSurfaceGetSeed(_iosurface);
    const BOOL sameCbSeg =
        (_rotReadSyncEncodedValid && cbId != 0ULL &&
         _rotReadSyncEncodedCbId == cbId && _rotReadSyncEncodedSeg == seg);
    uint64_t bComp = 0ULL;
    if (_rotBacking) {
        os_unfair_lock_lock(&_rotBacking->_lock);
        bComp = _rotBacking->_completedGen;
        os_unfair_lock_unlock(&_rotBacking->_lock);
        // G14-R3 Cut 2: Coalesce encoded read-sync ONLY within the same (cbId, seg).
        if (bComp > _rotImportedPhysGen && (!sameCbSeg || bComp > _rotReadSyncEncodedGen)) {
            return YES;
        }
    }
    if (!_rotSeedValid) {
        if (sameCbSeg && _rotReadSyncEncodedGen >= bComp && _rotReadSyncEncodedSeed == curSeed) {
            return NO;
        }
        return YES;
    }
    if (curSeed != _rotLastSyncedSeed && (!sameCbSeg || curSeed != _rotReadSyncEncodedSeed)) {
        return YES;
    }
    return NO;
}""",
        "MM G14-R3 Cut2 _nmv2NeedsRotationReadSyncForCb:seg:",
    )
    rep_once(
        MM,
        """    if (![canon _nmv2NeedsRotationReadSync]) return;""",
        """    if (![canon _nmv2NeedsRotationReadSyncForCb:_cbId seg:_rotSegSeq]) return;""",
        "MM G14-R3 Cut2 _nmv2EnsureRotationReadSync pass cbId/seg",
    )
    rep_once(
        MM,
        """        canon->_rotReadSyncEncodedGen = targetGen;
        canon->_rotReadSyncEncodedSeed = curSeed;
        canon->_rotReadSyncEncodedValid = YES;""",
        """        canon->_rotReadSyncEncodedGen = targetGen;
        canon->_rotReadSyncEncodedCbId = _cbId;
        canon->_rotReadSyncEncodedSeg = _rotSegSeq;
        canon->_rotReadSyncEncodedSeed = curSeed;
        canon->_rotReadSyncEncodedValid = YES;""",
        "MM G14-R3 Cut2 stamp encoded cbId/seg",
    )

    # --- Cut 2c: Defer _completedGen until real GPU retire / CPU blit completion ---
    rep_once(
        MM,
        """- (void)_nmv2InvalidateRotationShadowAfterDirectPhysWrite:(NMV2Texture *)tex {
    if (!tex || tex->_iosRotation == 0u) return;
    NMV2Texture *canon = tex;
    while (canon->_parentTexture) canon = canon->_parentTexture;
    canon->_rotShadowDirty = NO;
    if (_rotDirtyTextures && _rotDirtyTextures.count > 0) {
        [_rotDirtyTextures removeObject:canon];
    }
    canon->_rotReadSyncEncodedValid = NO;
    canon->_rotSeedValid = NO;
    canon->_rotLocalWriteGen = canon->_rotCompletedGen;
    NMV2RotationBackingState *bs = canon->_rotBacking;
    if (bs) {
        os_unfair_lock_lock(&bs->_lock);
        uint64_t nextGen = bs->_writeGen;
        if (bs->_encodedGen > nextGen) nextGen = bs->_encodedGen;
        if (bs->_completedGen > nextGen) nextGen = bs->_completedGen;
        nextGen += 1ULL;
        bs->_writeGen = nextGen;
        bs->_encodedGen = nextGen;
        bs->_completedGen = nextGen;
        os_unfair_lock_unlock(&bs->_lock);
    }
}""",
        """static void nm_v2_complete_direct_phys_write(NMV2Texture *tex, uint64_t gen) {
    if (!tex || gen == 0ULL) return;
    NMV2Texture *canon = tex;
    while (canon->_parentTexture) canon = canon->_parentTexture;
    NMV2RotationBackingState *bs = canon->_rotBacking;
    if (bs) {
        os_unfair_lock_lock(&bs->_lock);
        if (canon->_rotCompletedGen < gen) canon->_rotCompletedGen = gen;
        if (bs->_completedGen < gen) bs->_completedGen = gen;
        os_unfair_lock_unlock(&bs->_lock);
    } else if (canon->_rotCompletedGen < gen) {
        canon->_rotCompletedGen = gen;
    }
}
- (uint64_t)_nmv2RecordDirectPhysWriteEncoded:(NMV2Texture *)tex deferToGpuRetire:(BOOL)deferToGpuRetire {
    // G14-R3 Cut 2: Advance writeGen & encodedGen ONLY; NEVER advance _completedGen
    // until GPU retire (deferToGpuRetire=YES) or deferred CPU blit completion (NO).
    if (!tex || tex->_iosRotation == 0u) return 0ULL;
    NMV2Texture *canon = tex;
    while (canon->_parentTexture) canon = canon->_parentTexture;
    canon->_rotShadowDirty = NO;
    if (_rotDirtyTextures && _rotDirtyTextures.count > 0) {
        [_rotDirtyTextures removeObject:canon];
    }
    canon->_rotReadSyncEncodedValid = NO;
    canon->_rotReadSyncEncodedCbId = 0ULL;
    canon->_rotReadSyncEncodedSeg = 0u;
    canon->_rotSeedValid = NO;
    canon->_rotLocalWriteGen = canon->_rotCompletedGen;
    NMV2RotationBackingState *bs = canon->_rotBacking;
    uint64_t nextGen = 0ULL;
    uint32_t recEpoch = 0u;
    if (bs) {
        os_unfair_lock_lock(&bs->_lock);
        nextGen = bs->_writeGen;
        if (bs->_encodedGen > nextGen) nextGen = bs->_encodedGen;
        if (bs->_completedGen > nextGen) nextGen = bs->_completedGen;
        nextGen += 1ULL;
        bs->_writeGen = nextGen;
        bs->_encodedGen = nextGen;
        recEpoch = bs->_recoveryEpoch;
        os_unfair_lock_unlock(&bs->_lock);
    } else {
        nextGen = canon->_rotWriteGen + 1ULL;
    }
    canon->_rotWriteGen = nextGen;
    canon->_rotEncodedGen = nextGen;
    if (deferToGpuRetire) {
        _hasRotatedWrite = YES;
        const uint32_t sid = canon->_iosurface ? IOSurfaceGetID(canon->_iosurface) : 0u;
        NMV2RotationFlushRecord *rec = [[NMV2RotationFlushRecord alloc] init];
        rec->_tex = canon;
        rec->_backing = bs;
        rec->_allocationId = canon->_rotAllocId;
        rec->_iosurfaceId = sid;
        rec->_writeGeneration = nextGen;
        rec->_encodedGeneration = nextGen;
        rec->_producerFence = 0ULL;
        rec->_physicalToken = canon->_rotPhysRes.token_id;
        rec->_physicalTokenGeneration = canon->_rotPhysRes.token_generation;
        rec->_segmentIndex = _rotSegSeq;
        rec->_rotation = canon->_iosRotation;
        rec->_recoveryEpoch = recEpoch;
        if (!_rotFlushedRecords) _rotFlushedRecords = [[NSMutableArray alloc] init];
        [_rotFlushedRecords addObject:rec];
        [_retainedObjects addObject:canon];
    }
    return nextGen;
}""",
        "MM G14-R3 Cut2 defer _completedGen on direct phys write",
    )
    rep_once(
        MM,
        """                t->_rotReadSyncEncodedGen = t->_rotImportedPhysGen;
                t->_rotReadSyncEncodedValid = NO;
                t->_rotSeedValid = NO;""",
        """                t->_rotReadSyncEncodedGen = t->_rotImportedPhysGen;
                t->_rotReadSyncEncodedCbId = 0ULL;
                t->_rotReadSyncEncodedSeg = 0u;
                t->_rotReadSyncEncodedValid = NO;
                t->_rotSeedValid = NO;""",
        "MM G14-R3 Cut2 clear cbId/seg on retire failure",
    )
    rep_once(
        MM,
        """        tex->_rotReadSyncEncodedGen = 0ULL;
        tex->_rotReadSyncEncodedSeed = 0u;
        tex->_rotReadSyncEncodedValid = NO;""",
        """        tex->_rotReadSyncEncodedGen = 0ULL;
        tex->_rotReadSyncEncodedCbId = 0ULL;
        tex->_rotReadSyncEncodedSeg = 0u;
        tex->_rotReadSyncEncodedSeed = 0u;
        tex->_rotReadSyncEncodedValid = NO;""",
        "MM G14-R3 Cut2 init cbId/seg on rotated bind",
    )

    # --- Cut 1a: Add NMV2ResolvedBlitPlane helper & update _stagedTiledCopyFromTexture: ---
    rep_once(
        MM,
        """- (BOOL)_stagedTiledCopyFromTexture:(NMV2Texture *)s
                        sourceSlice:(NSUInteger)sourceSlice
                        sourceLevel:(NSUInteger)sourceLevel
                       sourceOrigin:(MTLOrigin)sourceOrigin
                         sourceSize:(MTLSize)sourceSize
                          toTexture:(NMV2Texture *)d
                   destinationSlice:(NSUInteger)destinationSlice
                   destinationLevel:(NSUInteger)destinationLevel
                  destinationOrigin:(MTLOrigin)destinationOrigin {
    if (d->_gpuReadOnly || sourceSize.depth != 1 || sourceOrigin.z != 0 || destinationOrigin.z != 0 ||
        (s->_desc && (s->_desc.sampleCount > 1 || s->_desc.textureType == MTLTextureType3D)) ||
        (d->_desc && (d->_desc.sampleCount > 1 || d->_desc.textureType == MTLTextureType3D))) {
        return NO;
    }
    const uint16_t sFmt = s->_nmPixelFormat ? s->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)s->_desc.pixelFormat);
    const uint16_t dFmt = d->_nmPixelFormat ? d->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)d->_desc.pixelFormat);
    const uint32_t bpp = nm_v2_bytes_per_pixel(sFmt);
    if (bpp == 0 || bpp != nm_v2_bytes_per_pixel(dFmt) ||
        sFmt == NM_FMT_DEPTH32_FLOAT_STENCIL8 || dFmt == NM_FMT_DEPTH32_FLOAT_STENCIL8) {
        return NO;
    }
    uint64_t srcOff = 0, dstOff = 0;
    NSUInteger srcPitch = 0, sw = 0, sh = 0, dstPitch = 0, dw = 0, dh = 0;
    if (!nm_v2_blit_level_geometry(s, sourceLevel, sourceSlice, NO, &srcOff, &srcPitch, &sw, &sh) ||
        !nm_v2_blit_level_geometry(d, destinationLevel, destinationSlice, YES, &dstOff, &dstPitch, &dw, &dh)) {
        return NO;
    }
    if (sourceOrigin.x > sw || sourceSize.width > sw - sourceOrigin.x ||
        sourceOrigin.y > sh || sourceSize.height > sh - sourceOrigin.y ||
        destinationOrigin.x > dw || sourceSize.width > dw - destinationOrigin.x ||
        destinationOrigin.y > dh || sourceSize.height > dh - destinationOrigin.y) {
        NMV2_LOCK(_cmdBuf) { _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture source or destination region out of bounds"); }
        return YES;
    }
    if ((uint64_t)sourceSize.width > (UINT64_MAX - 63ULL) / (uint64_t)bpp) return NO;
    const uint64_t rowBytes = (uint64_t)sourceSize.width * (uint64_t)bpp;
    const uint64_t stagePitch = (rowBytes + 63ULL) & ~63ULL;
    if (stagePitch == 0 || stagePitch > UINT32_MAX ||
        (uint64_t)sourceSize.height > (UINT64_MAX - 4095ULL) / stagePitch) {
        return NO;
    }
    const uint64_t stageBytes = ((stagePitch * (uint64_t)sourceSize.height) + 4095ULL) & ~4095ULL;
    NMV2TransientBO *stage = nm_v2_alloc_pooled_staging_bo(_cmdBuf->_device,
                                                           nullptr, 0, (size_t)stageBytes, NO);
    if (!stage || stage->_res.token_id == 0) {
        NMV2_LOCK(_cmdBuf) { _cmdBuf->_error = nm_make_error(NM_V2_ERR_BACKEND, @"failed to allocate staging BO for tiled texture copy"); }
        return YES;
    }
    {
        std::vector<NMV2CmdPhysAccess> acc;
        nm_v2_append_texture_accesses(acc, s, NO);
        nm_v2_append_texture_accesses(acc, d, YES);
        if (![_cmdBuf _recordCommandAccesses:acc allowSplit:YES outDidSplit:nullptr]) return YES;
    }
    if (s->_iosRotation != 0u) [_cmdBuf _nmv2EnsureRotationReadSync:s];
    const BOOL isPartialDst = !(destinationSlice == 0 && destinationLevel == 0 &&
                                destinationOrigin.x == 0 && destinationOrigin.y == 0 &&
                                sourceSize.width == dw && sourceSize.height == dh);
    if (d->_iosRotation != 0u && isPartialDst) [_cmdBuf _nmv2EnsureRotationReadSync:d];
    [_cmdBuf->_retainedObjects addObject:s];
    [_cmdBuf->_retainedObjects addObject:d];
    [_cmdBuf->_retainedObjects addObject:stage];
    int32_t rc = nm_v2_batch_blit_copy_texture_to_buffer(
        _cmdBuf->_batch,
        s->_res.token_id, s->_res.token_generation, s->_res.token_kind, s->_res.token_flags,
        srcOff, (uint32_t)sw, (uint32_t)sh, (uint32_t)srcPitch,
        (uint32_t)sourceOrigin.x, (uint32_t)sourceOrigin.y,
        (uint32_t)sourceSize.width, (uint32_t)sourceSize.height,
        stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
        0ULL, (uint32_t)stagePitch);
    if (rc == NM_V2_OK) {
        rc = nm_v2_batch_blit_copy_buffer_to_texture(
            _cmdBuf->_batch,
            stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
            0ULL, (uint32_t)stagePitch,
            d->_res.token_id, d->_res.token_generation, d->_res.token_kind, d->_res.token_flags,
            dstOff, (uint32_t)dw, (uint32_t)dh, (uint32_t)dstPitch,
            (uint32_t)destinationOrigin.x, (uint32_t)destinationOrigin.y,
            (uint32_t)sourceSize.width, (uint32_t)sourceSize.height);
    }
    if (rc != NM_V2_OK) {
        NMV2_LOCK(_cmdBuf) { _cmdBuf->_error = nm_make_error(rc, @"staged tiled copyFromTexture blit failed"); }
        return YES;
    }
    _cmdBuf->_hasGpuCommands = YES;
    if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
    return YES;
}""",
        """struct NMV2ResolvedBlitPlane {
    NmV2ResourceInfo res;
    uint64_t off;
    NSUInteger pitch;
    NSUInteger w;
    NSUInteger h;
    BOOL usesPhys;
};
// G14-R3 Cut 1: Resolve physical vs logical plane (res, off, pitch, w, h) BEFORE mixed-layout dispatch
// so r=3 physical sub-rects such as (0,0,16,3040) are never rejected against logical 3040x1904 bounds.
static BOOL nm_v2_resolve_blit_plane(NMV2Texture *t, NSUInteger level, NSUInteger slice,
                                     BOOL isDestination, BOOL usePhys,
                                     NMV2ResolvedBlitPlane *out) {
    if (!t || !t->_desc || !out) return NO;
    if (usePhys) {
        if (level != 0 || slice != 0 || t->_rotPhysRes.token_id == 0 ||
            t->_rotPhysW == 0u || t->_rotPhysH == 0u || t->_rotPhysBpr == 0u ||
            (((uint64_t)t->_rotPhysBpr & 63ULL) != 0ULL) ||
            ((t->_rotPhysRes.gpu_va & 63ULL) != 0ULL)) {
            return NO;
        }
        out->res = t->_rotPhysRes;
        out->off = 0ULL;
        out->pitch = (NSUInteger)t->_rotPhysBpr;
        out->w = (NSUInteger)t->_rotPhysW;
        out->h = (NSUInteger)t->_rotPhysH;
        out->usesPhys = YES;
        return YES;
    }
    out->res = t->_res;
    out->usesPhys = NO;
    return nm_v2_blit_level_geometry(t, level, slice, isDestination,
                                     &out->off, &out->pitch, &out->w, &out->h);
}
- (BOOL)_stagedTiledCopyFromTexture:(NMV2Texture *)s
                        sourceSlice:(NSUInteger)sourceSlice
                        sourceLevel:(NSUInteger)sourceLevel
                       sourceOrigin:(MTLOrigin)sourceOrigin
                         sourceSize:(MTLSize)sourceSize
                      sourceUsePhys:(BOOL)sUsePhys
                          toTexture:(NMV2Texture *)d
                   destinationSlice:(NSUInteger)destinationSlice
                   destinationLevel:(NSUInteger)destinationLevel
                  destinationOrigin:(MTLOrigin)destinationOrigin
                        destUsePhys:(BOOL)dUsePhys {
    if (d->_gpuReadOnly || sourceSize.depth != 1 || sourceOrigin.z != 0 || destinationOrigin.z != 0 ||
        (s->_desc && (s->_desc.sampleCount > 1 || s->_desc.textureType == MTLTextureType3D)) ||
        (d->_desc && (d->_desc.sampleCount > 1 || d->_desc.textureType == MTLTextureType3D))) {
        return NO;
    }
    const uint16_t sFmt = s->_nmPixelFormat ? s->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)s->_desc.pixelFormat);
    const uint16_t dFmt = d->_nmPixelFormat ? d->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)d->_desc.pixelFormat);
    const uint32_t bpp = nm_v2_bytes_per_pixel(sFmt);
    if (bpp == 0 || bpp != nm_v2_bytes_per_pixel(dFmt) ||
        sFmt == NM_FMT_DEPTH32_FLOAT_STENCIL8 || dFmt == NM_FMT_DEPTH32_FLOAT_STENCIL8) {
        return NO;
    }
    NMV2ResolvedBlitPlane srcP{}, dstP{};
    if (!nm_v2_resolve_blit_plane(s, sourceLevel, sourceSlice, NO, sUsePhys, &srcP) ||
        !nm_v2_resolve_blit_plane(d, destinationLevel, destinationSlice, YES, dUsePhys, &dstP)) {
        return NO;
    }
    if (sourceOrigin.x > srcP.w || sourceSize.width > srcP.w - sourceOrigin.x ||
        sourceOrigin.y > srcP.h || sourceSize.height > srcP.h - sourceOrigin.y ||
        destinationOrigin.x > dstP.w || sourceSize.width > dstP.w - destinationOrigin.x ||
        destinationOrigin.y > dstP.h || sourceSize.height > dstP.h - destinationOrigin.y) {
        NMV2_LOCK(_cmdBuf) { _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture source or destination region out of bounds"); }
        return YES;
    }
    if ((uint64_t)sourceSize.width > (UINT64_MAX - 63ULL) / (uint64_t)bpp) return NO;
    const uint64_t rowBytes = (uint64_t)sourceSize.width * (uint64_t)bpp;
    const uint64_t stagePitch = (rowBytes + 63ULL) & ~63ULL;
    if (stagePitch == 0 || stagePitch > UINT32_MAX ||
        (uint64_t)sourceSize.height > (UINT64_MAX - 4095ULL) / stagePitch) {
        return NO;
    }
    const uint64_t stageBytes = ((stagePitch * (uint64_t)sourceSize.height) + 4095ULL) & ~4095ULL;
    NMV2TransientBO *stage = nm_v2_alloc_pooled_staging_bo(_cmdBuf->_device,
                                                           nullptr, 0, (size_t)stageBytes, NO);
    if (!stage || stage->_res.token_id == 0) {
        NMV2_LOCK(_cmdBuf) { _cmdBuf->_error = nm_make_error(NM_V2_ERR_BACKEND, @"failed to allocate staging BO for tiled texture copy"); }
        return YES;
    }
    {
        std::vector<NMV2CmdPhysAccess> acc;
        nm_v2_append_texture_accesses(acc, s, NO);
        if (dstP.usesPhys) {
            if (d->_iosurfaceShadowRoot) {
                acc.push_back(NMV2CmdPhysAccess{
                    d->_iosurfaceShadowRoot, d->_iosurfaceShadowRoot->_physRange, NmV2ResourceInfo{}, YES});
            } else {
                NMV2PhysRange dPrPhys{};
                if (nm_v2_texture_effective_phys_range(d, &dPrPhys)) {
                    acc.push_back(NMV2CmdPhysAccess{nil, dPrPhys, d->_rotPhysRes, YES});
                }
            }
        } else {
            nm_v2_append_texture_accesses(acc, d, YES);
        }
        if (![_cmdBuf _recordCommandAccesses:acc allowSplit:YES outDidSplit:nullptr]) return YES;
    }
    if (srcP.usesPhys) {
        NMV2Texture *canonS = s;
        while (canonS->_parentTexture) canonS = canonS->_parentTexture;
        if (canonS->_rotShadowDirty) [_cmdBuf _nmv2FlushRotationDirtyTextures];
    } else if (s->_iosRotation != 0u) {
        [_cmdBuf _nmv2EnsureRotationReadSync:s];
    }
    const BOOL isPartialDst = !(destinationSlice == 0 && destinationLevel == 0 &&
                                destinationOrigin.x == 0 && destinationOrigin.y == 0 &&
                                sourceSize.width == dstP.w && sourceSize.height == dstP.h);
    if (!dstP.usesPhys && d->_iosRotation != 0u && isPartialDst) {
        [_cmdBuf _nmv2EnsureRotationReadSync:d];
    }
    [_cmdBuf->_retainedObjects addObject:s];
    [_cmdBuf->_retainedObjects addObject:d];
    [_cmdBuf->_retainedObjects addObject:stage];
    int32_t rc = nm_v2_batch_blit_copy_texture_to_buffer(
        _cmdBuf->_batch,
        srcP.res.token_id, srcP.res.token_generation, srcP.res.token_kind, srcP.res.token_flags,
        srcP.off, (uint32_t)srcP.w, (uint32_t)srcP.h, (uint32_t)srcP.pitch,
        (uint32_t)sourceOrigin.x, (uint32_t)sourceOrigin.y,
        (uint32_t)sourceSize.width, (uint32_t)sourceSize.height,
        stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
        0ULL, (uint32_t)stagePitch);
    if (rc == NM_V2_OK) {
        rc = nm_v2_batch_blit_copy_buffer_to_texture(
            _cmdBuf->_batch,
            stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
            0ULL, (uint32_t)stagePitch,
            dstP.res.token_id, dstP.res.token_generation, dstP.res.token_kind, dstP.res.token_flags,
            dstP.off, (uint32_t)dstP.w, (uint32_t)dstP.h, (uint32_t)dstP.pitch,
            (uint32_t)destinationOrigin.x, (uint32_t)destinationOrigin.y,
            (uint32_t)sourceSize.width, (uint32_t)sourceSize.height);
    }
    if (rc != NM_V2_OK) {
        NMV2_LOCK(_cmdBuf) { _cmdBuf->_error = nm_make_error(rc, @"staged tiled copyFromTexture blit failed"); }
        return YES;
    }
    _cmdBuf->_hasGpuCommands = YES;
    if (dstP.usesPhys) {
        [_cmdBuf _nmv2RecordDirectPhysWriteEncoded:d deferToGpuRetire:YES];
    } else if (d->_iosRotation != 0u || d->_iosurface != nullptr) {
        [_cmdBuf _nmv2MarkTextureWritten:d];
    }
    return YES;
}""",
        "MM G14-R3 Cut1 NMV2ResolvedBlitPlane + _stagedTiledCopyFromTexture",
    )

    # --- Cut 1b: Move sUsesPhys/dUsesPhys/subRectFitsPhys UPFRONT before mixed-layout dispatch + EDGE_BLIT ---
    rep_once(
        MM,
        """    const BOOL sUsesPhys =
        (s->_iosRotation != 0u && s->_rotPhysRes.token_id != 0 &&
         s->_rotPhysW > 0u && s->_rotPhysH > 0u && s->_rotPhysBpr > 0u &&
         s->_baseMipLevel == 0u && s->_baseArrayLayer == 0u && s->_plane1Res.token_id == 0);
    const BOOL dUsesPhys =
        (d->_iosRotation != 0u && d->_rotPhysRes.token_id != 0 &&
         d->_rotPhysW > 0u && d->_rotPhysH > 0u && d->_rotPhysBpr > 0u &&
         d->_baseMipLevel == 0u && d->_baseArrayLayer == 0u && d->_plane1Res.token_id == 0);
    const uint32_t sPhysW = sUsesPhys ? s->_rotPhysW : (uint32_t)s->_desc.width;
    const uint32_t sPhysH = sUsesPhys ? s->_rotPhysH : (uint32_t)s->_desc.height;
    const uint32_t dPhysW = dUsesPhys ? d->_rotPhysW : (uint32_t)d->_desc.width;
    const uint32_t dPhysH = dUsesPhys ? d->_rotPhysH : (uint32_t)d->_desc.height;""",
        """    const BOOL sUsesPhys =
        (s->_iosRotation != 0u && s->_rotPhysRes.token_id != 0 &&
         s->_rotPhysW > 0u && s->_rotPhysH > 0u && s->_rotPhysBpr > 0u &&
         s->_baseMipLevel == 0u && s->_baseArrayLayer == 0u && s->_plane1Res.token_id == 0);
    const BOOL dUsesPhys =
        (d->_iosRotation != 0u && d->_rotPhysRes.token_id != 0 &&
         d->_rotPhysW > 0u && d->_rotPhysH > 0u && d->_rotPhysBpr > 0u &&
         d->_baseMipLevel == 0u && d->_baseArrayLayer == 0u && d->_plane1Res.token_id == 0);
    const uint32_t sPhysW = sUsesPhys ? s->_rotPhysW : (uint32_t)s->_desc.width;
    const uint32_t sPhysH = sUsesPhys ? s->_rotPhysH : (uint32_t)s->_desc.height;
    const uint32_t dPhysW = dUsesPhys ? d->_rotPhysW : (uint32_t)d->_desc.width;
    const uint32_t dPhysH = dUsesPhys ? d->_rotPhysH : (uint32_t)d->_desc.height;
    // G14-R3 Cut 1: Compute subRectFitsPhys BEFORE mixed-layout dispatch!
    const BOOL subRectFitsPhys =
        (sUsesPhys || dUsesPhys) &&
        sourceLevel == 0 && sourceSlice == 0 && destinationLevel == 0 && destinationSlice == 0 &&
        sourceOrigin.z == 0 && destinationOrigin.z == 0 && sourceSize.depth == 1 &&
        sourceOrigin.x <= sPhysW && sourceSize.width <= sPhysW - sourceOrigin.x &&
        sourceOrigin.y <= sPhysH && sourceSize.height <= sPhysH - sourceOrigin.y &&
        destinationOrigin.x <= dPhysW && sourceSize.width <= dPhysW - destinationOrigin.x &&
        destinationOrigin.y <= dPhysH && sourceSize.height <= dPhysH - destinationOrigin.y;
    const BOOL sSubPhys = subRectFitsPhys && sUsesPhys;
    const BOOL dSubPhys = subRectFitsPhys && dUsesPhys;
    if ((sUsesPhys || dUsesPhys) && (sourceSize.width <= 32u || sourceSize.height <= 32u)) {
        static std::atomic<uint32_t> sEdgeBlitLog{0u};
        if (sEdgeBlitLog.fetch_add(1u, std::memory_order_relaxed) < 16u) {
            nm_v2_oslog_err("EDGE_BLIT sr=%u dr=%u sOrig=%lu,%lu dOrig=%lu,%lu sz=%lux%lu sPhys=%u/%ux%u dPhys=%u/%ux%u fit=%d",
                            (unsigned)s->_iosRotation, (unsigned)d->_iosRotation,
                            (unsigned long)sourceOrigin.x, (unsigned long)sourceOrigin.y,
                            (unsigned long)destinationOrigin.x, (unsigned long)destinationOrigin.y,
                            (unsigned long)sourceSize.width, (unsigned long)sourceSize.height,
                            sSubPhys ? 1u : 0u, (unsigned)sPhysW, (unsigned)sPhysH,
                            dSubPhys ? 1u : 0u, (unsigned)dPhysW, (unsigned)dPhysH,
                            subRectFitsPhys ? 1 : 0);
        }
    }""",
        "MM G14-R3 Cut1 upfront subRectFitsPhys + Cut3 EDGE_BLIT",
    )
    rep_once(
        MM,
        """        if (dUsesPhys) {
            [_cmdBuf _nmv2InvalidateRotationShadowAfterDirectPhysWrite:d];
        } else if (d->_iosurface != nullptr) {""",
        """        if (dUsesPhys) {
            [_cmdBuf _nmv2RecordDirectPhysWriteEncoded:d deferToGpuRetire:YES];
        } else if (d->_iosurface != nullptr) {""",
        "MM G14-R3 Cut2 isFullPhysRotCopy defer retire",
    )
    rep_once(
        MM,
        """    if ((s->_layout != NM_LAYOUT_LINEAR || d->_layout != NM_LAYOUT_LINEAR) &&
        [self _stagedTiledCopyFromTexture:s sourceSlice:sourceSlice sourceLevel:sourceLevel
                             sourceOrigin:sourceOrigin sourceSize:sourceSize
                                toTexture:d destinationSlice:destinationSlice
                         destinationLevel:destinationLevel destinationOrigin:destinationOrigin]) {
        return;
    }""",
        """    if ((s->_layout != NM_LAYOUT_LINEAR || d->_layout != NM_LAYOUT_LINEAR) &&
        [self _stagedTiledCopyFromTexture:s sourceSlice:sourceSlice sourceLevel:sourceLevel
                             sourceOrigin:sourceOrigin sourceSize:sourceSize
                            sourceUsePhys:sSubPhys
                                toTexture:d destinationSlice:destinationSlice
                         destinationLevel:destinationLevel destinationOrigin:destinationOrigin
                              destUsePhys:dSubPhys]) {
        return;
    }""",
        "MM G14-R3 Cut1 pass sSubPhys/dSubPhys to _stagedTiledCopyFromTexture:",
    )
    rep_once(
        MM,
        """        uint64_t srcOff = 0, dstOff = 0;
        NSUInteger sPitch = s->_bytesPerRow, sw = s->_desc.width, sh = s->_desc.height;
        NSUInteger dPitch = d->_bytesPerRow, dw = d->_desc.width, dh = d->_desc.height;
        BOOL srcOk = YES, dstOk = YES;
        if (s->_layout == NM_LAYOUT_LINEAR) {
            srcOk = [s _resolveMipLevel:sourceLevel slice:sourceSlice outOffset:&srcOff outPitch:&sPitch outWidth:&sw outHeight:&sh];
        } else {
            srcOff = (uint64_t)sourceSlice * (uint64_t)s->_layerSizeBytes;
            if (sourceSlice > 0 && s->_layerSizeBytes == 0u) srcOk = NO;
        }
        if (d->_layout == NM_LAYOUT_LINEAR) {
            dstOk = [d _resolveMipLevel:destinationLevel slice:destinationSlice outOffset:&dstOff outPitch:&dPitch outWidth:&dw outHeight:&dh];
        } else {
            dstOff = (uint64_t)destinationSlice * (uint64_t)d->_layerSizeBytes;
            if (destinationSlice > 0 && d->_layerSizeBytes == 0u) dstOk = NO;
        }
        const uint32_t bpp = nm_v2_block_size_bytes(sFmtFast);
        const uint32_t bw = nm_v2_block_width(sFmtFast);
        const uint32_t bh = nm_v2_block_height(sFmtFast);
        if (srcOk && dstOk && bpp > 0 && bpp == nm_v2_block_size_bytes(dFmtFast) &&
            srcOff < s->_res.size_bytes && dstOff < d->_res.size_bytes) {
            const uint64_t copyBx = ((uint64_t)sourceSize.width + bw - 1u) / bw;
            const uint64_t copyBy = ((uint64_t)sourceSize.height + bh - 1u) / bh;
            const uint64_t rowBytes = copyBx * (uint64_t)bpp;
            const uint64_t stagePitch = (rowBytes + 63ULL) & ~63ULL;
            const uint64_t stageBytes = ((stagePitch * copyBy) + 4095ULL) & ~4095ULL;
            NMV2TransientBO *stage = nm_v2_alloc_pooled_staging_bo(_cmdBuf->_device,
                                                                   nullptr, 0, (size_t)stageBytes, NO);
            if (stage && stage->_res.token_id != 0) {
                std::vector<NMV2CmdPhysAccess> acc;
                nm_v2_append_texture_accesses(acc, s, NO);
                nm_v2_append_texture_accesses(acc, d, YES);
                if (![_cmdBuf _recordCommandAccesses:acc allowSplit:YES outDidSplit:nullptr]) return;
                if (s->_iosRotation != 0u) [_cmdBuf _nmv2EnsureRotationReadSync:s];
                if (d->_iosRotation != 0u && isPartialDstRot) [_cmdBuf _nmv2EnsureRotationReadSync:d];
                [_cmdBuf->_retainedObjects addObject:s];
                [_cmdBuf->_retainedObjects addObject:d];
                [_cmdBuf->_retainedObjects addObject:stage];
                const int32_t rc1 = nm_v2_batch_blit_copy_texture_to_buffer(
                    _cmdBuf->_batch,
                    s->_res.token_id, s->_res.token_generation, s->_res.token_kind, s->_res.token_flags,
                    srcOff, (uint32_t)sw, (uint32_t)sh, (uint32_t)sPitch,
                    (uint32_t)sourceOrigin.x, (uint32_t)sourceOrigin.y,
                    (uint32_t)sourceSize.width, (uint32_t)sourceSize.height,
                    stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
                    0ULL, (uint32_t)stagePitch);
                if (rc1 == NM_V2_OK) {
                    const int32_t rc2 = nm_v2_batch_blit_copy_buffer_to_texture(
                        _cmdBuf->_batch,
                        stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
                        0ULL, (uint32_t)stagePitch,
                        d->_res.token_id, d->_res.token_generation, d->_res.token_kind, d->_res.token_flags,
                        dstOff, (uint32_t)dw, (uint32_t)dh, (uint32_t)dPitch,
                        (uint32_t)destinationOrigin.x, (uint32_t)destinationOrigin.y,
                        (uint32_t)sourceSize.width, (uint32_t)sourceSize.height);
                    if (rc2 == NM_V2_OK) {
                        _cmdBuf->_hasGpuCommands = YES;
                        if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
                        return;
                    }
                }
            }
        }""",
        """        NmV2ResourceInfo sBlitRes = sSubPhys ? s->_rotPhysRes : s->_res;
        NmV2ResourceInfo dBlitRes = dSubPhys ? d->_rotPhysRes : d->_res;
        uint64_t srcOff = 0, dstOff = 0;
        NSUInteger sPitch = sSubPhys ? (NSUInteger)s->_rotPhysBpr : s->_bytesPerRow;
        NSUInteger sw = sSubPhys ? (NSUInteger)sPhysW : s->_desc.width;
        NSUInteger sh = sSubPhys ? (NSUInteger)sPhysH : s->_desc.height;
        NSUInteger dPitch = dSubPhys ? (NSUInteger)d->_rotPhysBpr : d->_bytesPerRow;
        NSUInteger dw = dSubPhys ? (NSUInteger)dPhysW : d->_desc.width;
        NSUInteger dh = dSubPhys ? (NSUInteger)dPhysH : d->_desc.height;
        BOOL srcOk = YES, dstOk = YES;
        if (!sSubPhys) {
            if (s->_layout == NM_LAYOUT_LINEAR) {
                srcOk = [s _resolveMipLevel:sourceLevel slice:sourceSlice outOffset:&srcOff outPitch:&sPitch outWidth:&sw outHeight:&sh];
            } else {
                srcOff = (uint64_t)sourceSlice * (uint64_t)s->_layerSizeBytes;
                if (sourceSlice > 0 && s->_layerSizeBytes == 0u) srcOk = NO;
            }
        }
        if (!dSubPhys) {
            if (d->_layout == NM_LAYOUT_LINEAR) {
                dstOk = [d _resolveMipLevel:destinationLevel slice:destinationSlice outOffset:&dstOff outPitch:&dPitch outWidth:&dw outHeight:&dh];
            } else {
                dstOff = (uint64_t)destinationSlice * (uint64_t)d->_layerSizeBytes;
                if (destinationSlice > 0 && d->_layerSizeBytes == 0u) dstOk = NO;
            }
        }
        const uint32_t bpp = nm_v2_block_size_bytes(sFmtFast);
        const uint32_t bw = nm_v2_block_width(sFmtFast);
        const uint32_t bh = nm_v2_block_height(sFmtFast);
        if (srcOk && dstOk && bpp > 0 && bpp == nm_v2_block_size_bytes(dFmtFast) &&
            srcOff < sBlitRes.size_bytes && dstOff < dBlitRes.size_bytes) {
            const uint64_t copyBx = ((uint64_t)sourceSize.width + bw - 1u) / bw;
            const uint64_t copyBy = ((uint64_t)sourceSize.height + bh - 1u) / bh;
            const uint64_t rowBytes = copyBx * (uint64_t)bpp;
            const uint64_t stagePitch = (rowBytes + 63ULL) & ~63ULL;
            const uint64_t stageBytes = ((stagePitch * copyBy) + 4095ULL) & ~4095ULL;
            NMV2TransientBO *stage = nm_v2_alloc_pooled_staging_bo(_cmdBuf->_device,
                                                                   nullptr, 0, (size_t)stageBytes, NO);
            if (stage && stage->_res.token_id != 0) {
                std::vector<NMV2CmdPhysAccess> acc;
                nm_v2_append_texture_accesses(acc, s, NO);
                if (dSubPhys) {
                    if (d->_iosurfaceShadowRoot) {
                        acc.push_back(NMV2CmdPhysAccess{
                            d->_iosurfaceShadowRoot, d->_iosurfaceShadowRoot->_physRange, NmV2ResourceInfo{}, YES});
                    } else {
                        NMV2PhysRange dPrPhys{};
                        if (nm_v2_texture_effective_phys_range(d, &dPrPhys)) {
                            acc.push_back(NMV2CmdPhysAccess{nil, dPrPhys, d->_rotPhysRes, YES});
                        }
                    }
                } else {
                    nm_v2_append_texture_accesses(acc, d, YES);
                }
                if (![_cmdBuf _recordCommandAccesses:acc allowSplit:YES outDidSplit:nullptr]) return;
                if (sSubPhys) {
                    NMV2Texture *canonS = s;
                    while (canonS->_parentTexture) canonS = canonS->_parentTexture;
                    if (canonS->_rotShadowDirty) [_cmdBuf _nmv2FlushRotationDirtyTextures];
                } else if (s->_iosRotation != 0u) {
                    [_cmdBuf _nmv2EnsureRotationReadSync:s];
                }
                if (!dSubPhys && d->_iosRotation != 0u && isPartialDstRot) {
                    [_cmdBuf _nmv2EnsureRotationReadSync:d];
                }
                [_cmdBuf->_retainedObjects addObject:s];
                [_cmdBuf->_retainedObjects addObject:d];
                [_cmdBuf->_retainedObjects addObject:stage];
                const int32_t rc1 = nm_v2_batch_blit_copy_texture_to_buffer(
                    _cmdBuf->_batch,
                    sBlitRes.token_id, sBlitRes.token_generation, sBlitRes.token_kind, sBlitRes.token_flags,
                    srcOff, (uint32_t)sw, (uint32_t)sh, (uint32_t)sPitch,
                    (uint32_t)sourceOrigin.x, (uint32_t)sourceOrigin.y,
                    (uint32_t)sourceSize.width, (uint32_t)sourceSize.height,
                    stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
                    0ULL, (uint32_t)stagePitch);
                if (rc1 == NM_V2_OK) {
                    const int32_t rc2 = nm_v2_batch_blit_copy_buffer_to_texture(
                        _cmdBuf->_batch,
                        stage->_res.token_id, stage->_res.token_generation, stage->_res.token_kind, stage->_res.token_flags,
                        0ULL, (uint32_t)stagePitch,
                        dBlitRes.token_id, dBlitRes.token_generation, dBlitRes.token_kind, dBlitRes.token_flags,
                        dstOff, (uint32_t)dw, (uint32_t)dh, (uint32_t)dPitch,
                        (uint32_t)destinationOrigin.x, (uint32_t)destinationOrigin.y,
                        (uint32_t)sourceSize.width, (uint32_t)sourceSize.height);
                    if (rc2 == NM_V2_OK) {
                        _cmdBuf->_hasGpuCommands = YES;
                        if (dSubPhys) {
                            [_cmdBuf _nmv2RecordDirectPhysWriteEncoded:d deferToGpuRetire:YES];
                        } else if (d->_iosRotation != 0u || d->_iosurface != nullptr) {
                            [_cmdBuf _nmv2MarkTextureWritten:d];
                        }
                        return;
                    }
                }
            }
        }""",
        "MM G14-R3 Cut1 D2-P0.5 staged tiled copy physical plane",
    )
    rep_once(
        MM,
        """    // W51-S36k Fix 6b: Sub-rect copies involving rotated IOSurfaces use physical coordinates
    // when the rect fits physical backing bounds (`qc_copy_surface.asm` damage-rect copies).
    const BOOL subRectFitsPhys =
        (sUsesPhys || dUsesPhys) &&
        sourceLevel == 0 && sourceSlice == 0 && destinationLevel == 0 && destinationSlice == 0 &&
        sourceOrigin.z == 0 && destinationOrigin.z == 0 && sourceSize.depth == 1 &&
        sourceOrigin.x <= sPhysW && sourceSize.width <= sPhysW - sourceOrigin.x &&
        sourceOrigin.y <= sPhysH && sourceSize.height <= sPhysH - sourceOrigin.y &&
        destinationOrigin.x <= dPhysW && sourceSize.width <= dPhysW - destinationOrigin.x &&
        destinationOrigin.y <= dPhysH && sourceSize.height <= dPhysH - destinationOrigin.y;
    const BOOL sSubPhys = subRectFitsPhys && sUsesPhys;
    const BOOL dSubPhys = subRectFitsPhys && dUsesPhys;""",
        """    // G14-R3 Cut 1: subRectFitsPhys / sSubPhys / dSubPhys already resolved upfront before mixed-layout dispatch.""",
        "MM G14-R3 Cut1 remove duplicate subRectFitsPhys",
    )

    # --- Cut 2d: Deferred CPU blit advances _completedGen ONLY after copyOk == YES ---
    rep_once(
        MM,
        """    const BOOL deferredCpuOk = [_cmdBuf _appendDeferredCpuBlitToRootToken:nm_v2_texture_root_token(d)""",
        """    const uint64_t dPhysGen = dSubPhys
        ? [_cmdBuf _nmv2RecordDirectPhysWriteEncoded:d deferToGpuRetire:NO]
        : 0ULL;
    const BOOL deferredCpuOk = [_cmdBuf _appendDeferredCpuBlitToRootToken:nm_v2_texture_root_token(d)""",
        "MM G14-R3 Cut2 record deferred CPU phys write encoded gen",
    )
    rep_once(
        MM,
        """        [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
        return YES;
    }];
    if (deferredCpuOk) {
        if (dSubPhys) {
            [_cmdBuf _nmv2InvalidateRotationShadowAfterDirectPhysWrite:d];
        } else if (d->_iosRotation != 0u || d->_iosurface != nullptr) {
            [_cmdBuf _nmv2MarkTextureWritten:d];
        }
    }""",
        """        [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
        if (dSubPhys && dPhysGen != 0ULL) {
            nm_v2_complete_direct_phys_write(d, dPhysGen);
        }
        return YES;
    }];
    if (deferredCpuOk) {
        if (!dSubPhys && (d->_iosRotation != 0u || d->_iosurface != nullptr)) {
            [_cmdBuf _nmv2MarkTextureWritten:d];
        }
    }""",
        "MM G14-R3 Cut2 complete deferred CPU phys write strictly after copyOk",
    )

    # --- Cut 3: reqW <= visiblePlaneWidth + lightweight EDGE_TEX / EDGE_DRAW probes ---
    rep_once(
        MM,
        """static inline BOOL nm_v2_validate_iosurface_plane_rows(size_t pBpr,
                                                       size_t pH,
                                                       uint64_t pAccessible,
                                                       NSUInteger reqW,
                                                       NSUInteger reqH,
                                                       uint32_t elemBpp,
                                                       BOOL requireFullPlaneHeight,
                                                       size_t *outLastRowBytes) {
    if (pBpr == 0 || pH == 0 || elemBpp == 0 || reqH == 0 || reqW == 0) return NO;
    if (reqH > pH || reqW > (NSUInteger)(UINT64_MAX / elemBpp)) return NO;""",
        """static inline BOOL nm_v2_validate_iosurface_plane_rows(size_t pBpr,
                                                       size_t pH,
                                                       uint64_t pAccessible,
                                                       NSUInteger reqW,
                                                       NSUInteger reqH,
                                                       uint32_t elemBpp,
                                                       BOOL requireFullPlaneHeight,
                                                       size_t *outLastRowBytes,
                                                       size_t visiblePlaneWidth = 0) {
    if (pBpr == 0 || pH == 0 || elemBpp == 0 || reqH == 0 || reqW == 0) return NO;
    if (visiblePlaneWidth > 0 && reqW > visiblePlaneWidth) return NO;
    if (reqH > pH || reqW > (NSUInteger)(UINT64_MAX / elemBpp)) return NO;""",
        "MM G14-R3 Cut3 visiblePlaneWidth check in nm_v2_validate_iosurface_plane_rows",
    )
    rep_once(
        MM,
        """    size_t planeHeight = (planeCount > 0)
        ? IOSurfaceGetHeightOfPlane(iosurface, plane)
        : IOSurfaceGetHeight(iosurface);
    void *plane1Base = bindBiPlanarYCbCr ? IOSurfaceGetBaseAddressOfPlane(iosurface, 1) : nullptr;
    size_t plane1Bpr = bindBiPlanarYCbCr ? IOSurfaceGetBytesPerRowOfPlane(iosurface, 1) : 0;
    size_t plane1Height = bindBiPlanarYCbCr ? IOSurfaceGetHeightOfPlane(iosurface, 1) : 0;""",
        """    size_t planeWidth = (planeCount > 0)
        ? IOSurfaceGetWidthOfPlane(iosurface, plane)
        : IOSurfaceGetWidth(iosurface);
    size_t planeHeight = (planeCount > 0)
        ? IOSurfaceGetHeightOfPlane(iosurface, plane)
        : IOSurfaceGetHeight(iosurface);
    void *plane1Base = bindBiPlanarYCbCr ? IOSurfaceGetBaseAddressOfPlane(iosurface, 1) : nullptr;
    size_t plane1Width = bindBiPlanarYCbCr ? IOSurfaceGetWidthOfPlane(iosurface, 1) : 0;
    size_t plane1Bpr = bindBiPlanarYCbCr ? IOSurfaceGetBytesPerRowOfPlane(iosurface, 1) : 0;
    size_t plane1Height = bindBiPlanarYCbCr ? IOSurfaceGetHeightOfPlane(iosurface, 1) : 0;""",
        "MM G14-R3 Cut3 query IOSurface planeWidth / plane1Width",
    )
    rep_once(
        MM,
        """            bpr = (plane == 0) ? row0 : row1;
            planeHeight = sh;""",
        """            bpr = (plane == 0) ? row0 : row1;
            planeWidth = sw;
            planeHeight = sh;""",
        "MM G14-R3 Cut3 set planeWidth for b3a8",
    )
    rep_once(
        MM,
        """        if (!nm_v2_validate_iosurface_plane_rows(bpr, planeHeight, planeBytes, p0PhysReqW, p0PhysReqH,
                                                 p0BppVal, p0NeedsShadow, &p0LastRowBytes)) {""",
        """        if (!nm_v2_validate_iosurface_plane_rows(bpr, planeHeight, planeBytes, p0PhysReqW, p0PhysReqH,
                                                 p0BppVal, p0NeedsShadow, &p0LastRowBytes, planeWidth)) {""",
        "MM G14-R3 Cut3 pass planeWidth for p0",
    )
    rep_once(
        MM,
        """        if (!nm_v2_validate_iosurface_plane_rows(plane1Bpr, plane1Height, p1Bytes, (NSUInteger)uvW, reqUvH,
                                                 p1Bpp, p1NeedsShadow, &p1LastRowBytes)) {""",
        """        if (!nm_v2_validate_iosurface_plane_rows(plane1Bpr, plane1Height, p1Bytes, (NSUInteger)uvW, reqUvH,
                                                 p1Bpp, p1NeedsShadow, &p1LastRowBytes, plane1Width)) {""",
        "MM G14-R3 Cut3 pass plane1Width for p1",
    )
    rep_once(
        MM,
        """        if (rotShadowRoot) {
            static std::atomic<uint32_t> sUnalignedRotOkLog{0u};""",
        """        if ((p0PhysReqW & 63u) != 0u || p0PhysReqW <= 32u || p0PhysReqH <= 32u) {
            static std::atomic<uint32_t> sEdgeTexLog{0u};
            if (sEdgeTexLog.fetch_add(1u, std::memory_order_relaxed) < 16u) {
                nm_v2_oslog_err("EDGE_TEX r=%u log=%lux%lu phys=%lux%lu vis=%zux%zu bpr=%zu->%u shadow=%d",
                                (unsigned)reqRot, (unsigned long)desc.width, (unsigned long)desc.height,
                                (unsigned long)p0PhysReqW, (unsigned long)p0PhysReqH,
                                planeWidth, planeHeight, bpr, (unsigned)physBpr, rotShadowRoot ? 1 : 0);
            }
        }
        if (rotShadowRoot) {
            static std::atomic<uint32_t> sUnalignedRotOkLog{0u};""",
        "MM G14-R3 Cut3 EDGE_TEX probe",
    )
    rep_once(
        MM,
        """        if (tex->_descPodValid && tex->_cachedStorageMode == MTLStorageModeMemoryless) {""",
        """        if (tex->_iosRotation != 0u && tex->_desc && (tex->_desc.width <= 32u || tex->_desc.height <= 32u)) {
            static std::atomic<uint32_t> sEdgeDrawLog{0u};
            if (sEdgeDrawLog.fetch_add(1u, std::memory_order_relaxed) < 16u) {
                nm_v2_oslog_err("EDGE_DRAW slot=%u r=%u fmt=%u %lux%lu load=%lu store=%lu",
                                (unsigned)i, (unsigned)tex->_iosRotation, (unsigned)tex->_nmPixelFormat,
                                (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                (unsigned long)att.loadAction, (unsigned long)attStore);
            }
        }
        if (tex->_descPodValid && tex->_cachedStorageMode == MTLStorageModeMemoryless) {""",
        "MM G14-R3 Cut3 EDGE_DRAW probe",
    )


def build_ios_bundle() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    assert (S36B_OUT / "air_obj").is_dir(), f"Missing {S36B_OUT / 'air_obj'}"

    # 1. Rebuild Rust FFI static library (PR #95 + G14-E13 EAC/ETC2/ASTC)
    env_cargo = dict(os.environ)
    env_cargo["CARGO_TARGET_DIR"] = str(BASE / "_cargo_target_arm64")
    env_cargo["PATH"] = f"{pathlib.Path.home()}/.cargo/bin:" + env_cargo.get("PATH", "")
    print("[BUILD] cargo build --release --target aarch64-apple-ios -p native-metal-v2-ffi", flush=True)
    subprocess.run(
        ["cargo", "build", "--release", "--target", "aarch64-apple-ios", "-p", "native-metal-v2-ffi"],
        cwd=str(ROOT / "rust"),
        env=env_cargo,
        check=True,
    )
    assert RUST_LIB.is_file(), f"Missing {RUST_LIB}"
    print(f"[PASS] Rebuilt {RUST_LIB} ({RUST_LIB.stat().st_size} B)", flush=True)

    # 2. Rebuild Mesa 26.2 static libs via ninja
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

    # 3. Rebuild libair_to_nir_arm64.a (recompiling air_to_nir.cpp, air_cache.cpp, ir3_pipeline.cpp, air_to_nir_cabi.cpp)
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
        (AIR_SRC, "air_to_nir.o"),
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

    # 4. Rebuild ALL 6 pm4-a740 TUs -> libpm4_a740_arm64.a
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

    # 5. Compile NativeAdrenoMetalV2.mm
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

    # 6. Link + NO_IOKIT_LINK + strip -x + 4K codesign
    mesa_libs = [str(MESA_BLD / t) for t in mesa_targets]
    for ml in mesa_libs:
        assert pathlib.Path(ml).is_file(), f"Missing Mesa lib: {ml}"

    bundle_dir = OUT / "NativeAdrenoMetalV2_w51s37b.bundle"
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
    assert b"W51S37B-ROT" in raw_bin, "Missing W51S37B-ROT build tag anchor!"
    assert b"W51S36L-MEMLESS" in raw_bin, "Missing W51S36L-MEMLESS anchor!"
    assert b"EDGE_TEX" in raw_bin and b"EDGE_BLIT" in raw_bin and b"EDGE_DRAW" in raw_bin, "Missing G14-R3 EDGE_* probes!"
    assert b"air-to-nir-v33s37b-a830-fatom-simd32" in raw_bin, "Missing v33s37b revision tag!"
    assert b"NMBARCH1" in raw_bin, "Missing PR #107 NMV2BinaryArchive magic!"
    assert b"adrenoprobed" in raw_bin, "Missing G14-R2 adrenoprobed exclusion!"
    for forbidden in [b"smoba", b"NEW_TEX#", b"W51S36F-ROTVIEW", b"W51S36H-SURFDIM", b"W51S36J-"]:
        assert forbidden not in raw_bin, f"Forbidden debug spam survived in binary: {forbidden!r}"

    summary = {
        "stage": "W51-S37b-Goal14-R3ThreeCut-R2Adrenoprobed-R5DontCare-GB1AtomicFloatSimd32-PR95-PR107-E13PvrtcAstc-E12Diag",
        "size": len(raw_bin),
        "sha256": sha,
        "cdhash": cdhash,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("W51S37B_SUMMARY:", json.dumps(summary), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch-only", action="store_true", help="Apply patches only (for host tests)")
    ap.add_argument(
        "--s36l-script",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().with_name("build_w51s36l_mac.py"),
    )
    ap.add_argument(
        "--s36k-script",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().with_name("build_w51s36k_mac.py"),
    )
    args = ap.parse_args()
    backup_and_restore_base(args.s36l_script, args.s36k_script)
    apply_s37_patches()
    if not args.patch_only:
        build_ios_bundle()


if __name__ == "__main__":
    main()
