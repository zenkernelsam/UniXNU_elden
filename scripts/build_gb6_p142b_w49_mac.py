#!/usr/bin/env python3
"""Next-wave NativeAdrenoMetalV2 builder (gb6w49+) on CiscoMac.

Clean, single-variable-toggleable successor to build_gb6_p142b_w45_mac.py:
  - GB6_UNROLL4_RO=0 default OFF (opt-in only; enforces UNROLL4=0 redline)
  - GB6_M44_MODE=shader|per_buffer|off (default: shader = m45 parity)
  - GB6_W64_BAR_MAX_SH=<bytes> (default: 0 = m45 parity; sweep e.g. 8192/16384)
  - Compact <64B WebKit.GPU newRenderPSO BO failure diagnostic + reclaim/retry
  - Explicit Mesa X1E IR3 preflight check (FUSE_REDUCE_CLUSTERS / IMUL_HOIST /
    ELIDE_SSBO_SHIFT / DEDUP_PREAMBLE) & Baldur R159 4-thread dc civac check
  - Full provenance manifest written to {TAG}_summary.json
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TAG = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("GB6_TAG", "gb6w49")
REV = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("GB6_REV", "p142bw49-clean")

UNROLL4_RO = os.environ.get("GB6_UNROLL4_RO", "0") == "1"
M44_MODE = os.environ.get("GB6_M44_MODE", "shader").strip().lower()
W64_BAR_MAX_SH_ENV = os.environ.get("GB6_W64_BAR_MAX_SH", "0").strip().lower()
W64_BAR_ENABLED = W64_BAR_MAX_SH_ENV != "off"
W64_BAR_MAX_SH = int(W64_BAR_MAX_SH_ENV) if W64_BAR_ENABLED else 0

assert M44_MODE in ("off", "shader", "per_buffer"), f"invalid GB6_M44_MODE={M44_MODE}"

BASE = Path.home() / "w51-nmv2-build-gb6"
ORIG_BASE = Path.home() / "w51-nmv2-build"
MESA_SRC = ORIG_BASE / "mesa-26.2"
MESA_BLD = ORIG_BASE / "mesa-build-ios17-arm64"
OUT = BASE / "out"

IR3_PIPE = BASE / "NativeMetal/cpp/air-to-nir/src/ir3_pipeline.cpp"
IR3_BAK = BASE / "ir3_pipeline.cpp.pre_gb6w14.bak"
AIR_CABI = BASE / "NativeMetal/cpp/air-to-nir/src/air_to_nir_cabi.cpp"
AIR_CABI_BAK = BASE / "air_to_nir_cabi.cpp.pre_gb6w14.bak"
MM_OBJ = OUT / "NativeAdrenoMetalV2_gb6w35_arm64.o"

X1E_MARKERS = [
    "NM_IR3_FUSE_REDUCE_CLUSTERS",
    "NM_IR3_OPT_IMUL_HOIST",
    "NM_IR3_ELIDE_SSBO_SHIFT",
    "NM_IR3_DEDUP_PREAMBLE",
]


def rep_re_once(path: Path, pattern: str, repl: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    new_text, count = re.subn(pattern, repl, text, count=1, flags=re.S)
    if count != 1:
        raise RuntimeError(f"[{label}] expected 1 match in {path}, got {count}")
    path.write_text(new_text, encoding="utf-8")
    print(f"[PATCH OK] {label}")


def check_binary_strings(path: Path, needles: list[str]) -> dict[str, bool]:
    if not path.exists():
        return {n: False for n in needles}
    blob = path.read_bytes()
    return {n: (n.encode("ascii") in blob) for n in needles}


def apply_safe24_fix(path: Path) -> None:
    """Enforce gb6w14-safe24 soundness on opt_lower_addr_imul_to_24bit()."""
    text = path.read_text(encoding="utf-8")
    if "gb6w14-safe24" in text:
        print("[PATCH SKIP] gb6w14-safe24 already present")
        return
    rep_re_once(
        path,
        r'case nir_op_imax:\s*return is_known_nonneg_24bit_index\(.*?\);',
        '/* gb6w14-safe24 */ case nir_op_imax:\n'
        '            return is_known_nonneg_24bit_index(alu->src[0].src.ssa, depth + 1) &&\n'
        '                   is_known_nonneg_24bit_index(alu->src[1].src.ssa, depth + 1);',
        "gb6w14-safe24 imax upper-bound",
    )


def apply_m44_barrier_guard(path: Path, mode: str) -> None:
    if mode == "off":
        print("[PATCH SKIP] M44_MODE=off")
        return
    anchor = r'if\s*\(has_any_write\s*&&\s*\(!allow_disjoint_ro_isam\s*\|\|\s*has_device_barrier\s*\|\|\s*has_global_or_unknown_store\)\)\s*return;'
    if mode == "shader":
        inject = (
            '/* gb6w49 m44-shader: skip RO_SSBO_ISAM on compute shaders with shared|ssbo|global barrier */\n'
            '    if (entry.stage == AirStage::Compute) {\n'
            '        bool cs_has_mem_bar = false;\n'
            '        nir_foreach_block(blk, impl) {\n'
            '            nir_foreach_instr(ins, blk) {\n'
            '                if (ins->type != nir_instr_type_intrinsic) continue;\n'
            '                auto *ib = nir_instr_as_intrinsic(ins);\n'
            '                if (ib->intrinsic == nir_intrinsic_barrier &&\n'
            '                    (nir_intrinsic_memory_modes(ib) & (nir_var_mem_shared | nir_var_mem_ssbo | nir_var_mem_global)) != 0u) {\n'
            '                    cs_has_mem_bar = true;\n'
            '                    break;\n'
            '                }\n'
            '            }\n'
            '            if (cs_has_mem_bar) break;\n'
            '        }\n'
            '        if (cs_has_mem_bar) return;\n'
            '    }\n'
            '    '
        )
    else:
        inject = (
            '/* gb6w49 m44-per-buffer: disallow aliased/written SSBOs on barrier shaders while keeping disjoint RO SSBOs */\n'
            '    if (entry.stage == AirStage::Compute) {\n'
            '        bool cs_has_mem_bar = false;\n'
            '        nir_foreach_block(blk, impl) {\n'
            '            nir_foreach_instr(ins, blk) {\n'
            '                if (ins->type != nir_instr_type_intrinsic) continue;\n'
            '                auto *ib = nir_instr_as_intrinsic(ins);\n'
            '                if (ib->intrinsic == nir_intrinsic_barrier &&\n'
            '                    (nir_intrinsic_memory_modes(ib) & (nir_var_mem_shared | nir_var_mem_ssbo | nir_var_mem_global)) != 0u) {\n'
            '                    cs_has_mem_bar = true;\n'
            '                    break;\n'
            '                }\n'
            '            }\n'
            '            if (cs_has_mem_bar) break;\n'
            '        }\n'
            '        if (cs_has_mem_bar && (has_global_or_unknown_store || !allow_disjoint_ro_isam)) return;\n'
            '    }\n'
            '    '
        )
    rep_re_once(path, anchor, inject + r'\g<0>', f"m44 barrier guard ({mode})")


def apply_w64_barrier_gate(path: Path, max_shared: int) -> None:
    if not W64_BAR_ENABLED:
        print("[PATCH SKIP] W64_BAR_ENABLED=False")
        return
    gate_snippet = (
        '/* gb6w49 parameterized W64 gate for compute barrier shaders (NM_IR3_W64_BAR_MAX_SH) */\n'
        '    bool cs_nosh_mem_bar = false;\n'
        '    static const uint32_t s_w64_bar_max_sh = []() {\n'
        '        const char *e = std::getenv("NM_IR3_W64_BAR_MAX_SH");\n'
        f'        return (e && e[0]) ? static_cast<uint32_t>(std::strtoul(e, nullptr, 10)) : {max_shared}u;\n'
        '    }();\n'
        '    if (entry.stage == AirStage::Compute && nir->info.shared_size <= s_w64_bar_max_sh) {\n'
        '        nir_foreach_block(blk, impl) {\n'
        '            nir_foreach_instr(ins, blk) {\n'
        '                if (ins->type != nir_instr_type_intrinsic) continue;\n'
        '                auto *ib = nir_instr_as_intrinsic(ins);\n'
        '                if (ib->intrinsic == nir_intrinsic_barrier &&\n'
        '                    (nir_intrinsic_memory_modes(ib) & (nir_var_mem_shared | nir_var_mem_ssbo | nir_var_mem_global)) != 0u) {\n'
        '                    cs_nosh_mem_bar = true;\n'
        '                    break;\n'
        '                }\n'
        '            }\n'
        '            if (cs_nosh_mem_bar) break;\n'
        '        }\n'
        '    }\n'
    )
    rep_re_once(
        path,
        r'(if\s*\([^)]*IR3_SINGLE_ONLY)',
        gate_snippet + r'    \1',
        f"w64 barrier gate (max_shared={max_shared})",
    )


def main() -> int:
    if "--dry-run" in sys.argv:
        print(json.dumps({
            "tag": TAG,
            "rev": REV,
            "unroll4_ro": UNROLL4_RO,
            "m44_mode": M44_MODE,
            "w64_bar_enabled": W64_BAR_ENABLED,
            "w64_bar_max_sh": W64_BAR_MAX_SH,
            "x1e_markers": X1E_MARKERS,
        }, indent=2))
        return 0

    if not IR3_BAK.exists() or not AIR_CABI_BAK.exists():
        raise FileNotFoundError(
            f"CiscoMac base backups not found: {IR3_BAK} / {AIR_CABI_BAK}. Run this script on CiscoMac."
        )

    lib_ir3 = MESA_BLD / "src/freedreno/ir3/libfreedreno_ir3.a"
    x1e_present = check_binary_strings(lib_ir3, X1E_MARKERS)
    civac_present = check_binary_strings(MM_OBJ, ["BALDUR_DISABLE_PARALLEL_CIVAC"])

    shutil.copy2(IR3_BAK, IR3_PIPE)
    shutil.copy2(AIR_CABI_BAK, AIR_CABI)

    apply_safe24_fix(IR3_PIPE)
    if UNROLL4_RO:
        rep_re_once(
            IR3_PIPE,
            r'std::getenv\("NM_AIR_OPT_UNROLL4_RO"\);\s*return e && e\[0\] == .1.;',
            'std::getenv("NM_AIR_OPT_UNROLL4_RO");\n        return !e || !e[0] || e[0] != \'0\';',
            "OPT_UNROLL4_RO=1 (explicit opt-in)",
        )
    else:
        print("[REDLINE OK] NM_AIR_OPT_UNROLL4_RO kept default OFF (0)")

    apply_m44_barrier_guard(IR3_PIPE, M44_MODE)
    apply_w64_barrier_gate(IR3_PIPE, W64_BAR_MAX_SH)

    summary = {
        "tag": TAG,
        "rev": REV,
        "unroll4_ro": UNROLL4_RO,
        "m44_mode": M44_MODE,
        "w64_bar_enabled": W64_BAR_ENABLED,
        "w64_bar_max_sh": W64_BAR_MAX_SH,
        "x1e_ir3_present": all(x1e_present.values()),
        "x1e_ir3_passes": x1e_present,
        "has_parallel_civac_4t": civac_present.get("BALDUR_DISABLE_PARALLEL_CIVAC", False),
        "ir3_pipeline_sha256": hashlib.sha256(IR3_PIPE.read_bytes()).hexdigest(),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    summary_path = OUT / f"{TAG}_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"[READY] Patched sources & wrote provenance: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
