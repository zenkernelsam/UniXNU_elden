#!/usr/bin/env python3
"""
Wave 14.2-HW-2 / Goal 16 Sprint 16A: Read-only CI kernel/object/boot-image verifier for UniXNU_elden.

Ports Baldur's `_check_no_fixup_imports()` (LC_DYLD_CHAINED_FIXUPS 0x80000034
imports_count == 0 check) plus Elden invariants:
  - native.macho: 0 chained-fixup imports & __DATA,__mod_init_func == 824 B (configurable)
  - ARM64 .o objects: 0 FP/SIMD instructions (via llvm-objdump) & 0 mod_init
  - boot image: REAL gzip + FAT16 decompression of ANDROID! boot image to inspect
    EFI/UniXNU/unixnu.toml (`timeout = 8`, `default = "xnu"`, `len(args) <= 1023`,
    FAT1 == FAT2, and zero forbidden boot-args such as `amfi_get_out_of_my_way` or
    retired `elden-ufs-adapt-spin=1`).
"""
import argparse
import gzip
import pathlib
import re
import struct
import subprocess
import sys

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback (WSL Ubuntu 22.04)
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        class _MiniToml:
            @staticmethod
            def _strip_comment(line: str) -> str:
                in_s = False
                in_d = False
                esc = False
                for idx, ch in enumerate(line):
                    if esc:
                        esc = False
                        continue
                    if ch == "\\" and in_d:
                        esc = True
                        continue
                    if ch == "'" and not in_d:
                        in_s = not in_s
                    elif ch == '"' and not in_s:
                        in_d = not in_d
                    elif ch == "#" and not in_s and not in_d:
                        return line[:idx]
                return line

            @staticmethod
            def _set_nested(root: dict, dotted: str, is_array: bool) -> dict:
                parts = [p.strip() for p in dotted.split(".") if p.strip()]
                cur = root
                for part in parts[:-1]:
                    nxt = cur.get(part)
                    if isinstance(nxt, list):
                        cur = nxt[-1]
                    elif isinstance(nxt, dict):
                        cur = nxt
                    else:
                        cur[part] = {}
                        cur = cur[part]
                leaf = parts[-1]
                if is_array:
                    lst = cur.setdefault(leaf, [])
                    tbl: dict = {}
                    lst.append(tbl)
                    return tbl
                tbl = cur.get(leaf)
                if not isinstance(tbl, dict):
                    tbl = {}
                    cur[leaf] = tbl
                return tbl

            @classmethod
            def loads(cls, text: str) -> dict:
                data: dict = {}
                cur: dict = data
                lines = text.splitlines()
                i = 0
                while i < len(lines):
                    raw_line = lines[i]
                    i += 1
                    line = cls._strip_comment(raw_line).strip()
                    if not line:
                        continue
                    if line.startswith("[[") and line.endswith("]]"):
                        cur = cls._set_nested(data, line[2:-2].strip(), is_array=True)
                        continue
                    if line.startswith("[") and line.endswith("]"):
                        cur = cls._set_nested(data, line[1:-1].strip(), is_array=False)
                        continue
                    if "=" not in line:
                        continue
                    k, v = [p.strip() for p in line.split("=", 1)]
                    if v.startswith('"""'):
                        rest = v[3:]
                        if '"""' in rest:
                            val = rest.split('"""', 1)[0]
                        else:
                            buf = [rest] if rest else []
                            while i < len(lines):
                                ln = lines[i]
                                i += 1
                                if '"""' in ln:
                                    head = ln.split('"""', 1)[0]
                                    buf.append(head)
                                    break
                                buf.append(ln)
                            val = "\n".join(buf)
                        cur[k] = val
                    elif (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                        cur[k] = v[1:-1]
                    elif v.lower() == "true":
                        cur[k] = True
                    elif v.lower() == "false":
                        cur[k] = False
                    else:
                        try:
                            cur[k] = int(v, 0)
                        except ValueError:
                            cur[k] = v
                return data
        tomllib = _MiniToml()  # type: ignore[assignment]

TOOLS_DIR = pathlib.Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
from boot_formats import Fat  # noqa: E402

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_DYLD_CHAINED_FIXUPS = 0x80000034
FP_SIMD_RE = re.compile(
    r"\b(?:[bhsdqv]\d+|fmadd|fmsub|fmov|fadd|fsub|fmul|fdiv|fcmp|fcvt|ld1|st1|dup|eor\s+v|and\s+v|orr\s+v)\b"
)
FAT_OFFSET_AFTER_SHIM_UEFI = 0x400080

FORBIDDEN_BOOT_ARGS = (
    "amfi_get_out_of_my_way",
    "cs_enforcement_disable",
    "amfi_allow_any_signature",
    "elden-ufs-adapt-spin=1",
    "elden-smmu-huge=1",
    "elden-cs-skip=1",
    "elden-dpu-panel-off=1",
    "elden-dpu-panel-off=2",
)


def parse_macho64_header_and_cmds(data: bytes):
    if len(data) < 32:
        raise ValueError("Mach-O too small")
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, _ = struct.unpack_from("<IIIIIIII", data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(f"Unsupported Mach-O magic: 0x{magic:08x}")
    off = 32
    cmds = []
    for _ in range(ncmds):
        if off + 8 > len(data):
            raise ValueError("Truncated load command")
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        cmds.append((cmd, data[off:off + cmdsize]))
        off += cmdsize
    return cmds


def check_no_fixup_imports(data: bytes) -> tuple[bool, str]:
    cmds = parse_macho64_header_and_cmds(data)
    found = 0
    for cmd, payload in cmds:
        if cmd == LC_DYLD_CHAINED_FIXUPS:
            found += 1
            if len(payload) < 16:
                return False, "Truncated LC_DYLD_CHAINED_FIXUPS"
            dataoff, datasize = struct.unpack_from("<II", payload, 8)
            if dataoff + 28 > len(data) or datasize < 28:
                return False, "Invalid chained fixups payload bounds"
            _ver, _starts, _imports, _syms, imports_count = struct.unpack_from("<IIIII", data, dataoff)
            if imports_count != 0:
                return False, f"LC_DYLD_CHAINED_FIXUPS imports_count={imports_count} (expected 0)"
    if found == 0:
        return True, "no LC_DYLD_CHAINED_FIXUPS (0 imports)"
    return True, f"{found} LC_DYLD_CHAINED_FIXUPS header(s), imports_count=0"


def get_mod_init_size(data: bytes) -> int:
    cmds = parse_macho64_header_and_cmds(data)
    total = 0
    for cmd, payload in cmds:
        if cmd != LC_SEGMENT_64 or len(payload) < 72:
            continue
        nsects = struct.unpack_from("<I", payload, 64)[0]
        off = 72
        for _ in range(nsects):
            if off + 80 > len(payload):
                break
            sectname = payload[off:off + 16].split(b"\x00", 1)[0]
            segname = payload[off + 16:off + 32].split(b"\x00", 1)[0]
            size = struct.unpack_from("<Q", payload, off + 40)[0]
            if segname in (b"__DATA", b"__DATA_CONST") and sectname == b"__mod_init_func":
                total += int(size)
            off += 80
    return total


def check_obj_zero_fp_simd(obj_path: pathlib.Path, llvm_objdump: str) -> tuple[bool, str]:
    dis = subprocess.check_output([llvm_objdump, "-d", str(obj_path)], text=True)
    hits = []
    for line in dis.splitlines():
        if "\t" not in line:
            continue
        parts = line.split("\t", 2)
        if len(parts) < 3:
            continue
        insn = parts[2].split("//", 1)[0].strip()
        if FP_SIMD_RE.search(insn):
            hits.append(insn)
    if hits:
        return False, f"FP/SIMD hits={len(hits)} sample={hits[:3]}"
    return True, "0 FP/SIMD"


def read_unixnu_toml_from_boot_img(img_path: pathlib.Path) -> tuple[bool, dict | str]:
    raw = img_path.read_bytes()
    if len(raw) < 4096 or raw[:8] != b"ANDROID!":
        return False, "not an ANDROID! boot image"
    ksize = struct.unpack_from("<I", raw, 8)[0]
    if ksize == 0 or 4096 + ksize > len(raw):
        return False, f"invalid kernel_size={ksize} (img={len(raw)})"
    try:
        payload = gzip.decompress(raw[4096:4096 + ksize])
    except Exception as exc:
        return False, f"gzip decompress failed: {exc}"
    if len(payload) <= FAT_OFFSET_AFTER_SHIM_UEFI:
        return False, f"decompressed payload too small: {len(payload)}"
    fat_bytes = payload[FAT_OFFSET_AFTER_SHIM_UEFI:]
    if fat_bytes[:3] != b"\xeb\x3c\x90":
        alt_off = payload.find(b"\xeb\x3c\x90", 0x1000)
        if alt_off < 0:
            return False, "FAT16 boot sector not found in decompressed payload"
        fat_bytes = payload[alt_off:]
    try:
        fat = Fat(fat_bytes)
        if fat.bits != 16:
            return False, f"expected FAT16, got FAT{fat.bits}"
        if fat.data[510:512] != b"\x55\xaa":
            return False, f"invalid FAT16 boot signature: {fat.data[510:512].hex()}"
        if fat.fats != 2:
            return False, f"expected 2 FAT copies, got {fat.fats}"
        fat_len = fat.fat_sectors * fat.bps
        f1_off = fat.reserved * fat.bps
        f2_off = f1_off + fat_len
        if fat.data[f1_off:f1_off + fat_len] != fat.data[f2_off:f2_off + fat_len]:
            return False, "FAT1 != FAT2 mirror mismatch"
        toml_raw = fat.read("EFI/UniXNU/unixnu.toml")
        cfg = tomllib.loads(toml_raw.decode("utf-8"))
        return True, cfg
    except Exception as exc:
        return False, f"FAT16/TOML parse failed: {exc}"


def check_boot_img_darwinboot_timeout(img_path: pathlib.Path, cfg: dict | None = None) -> tuple[bool, str]:
    if cfg is None:
        ok, res = read_unixnu_toml_from_boot_img(img_path)
        if not ok:
            return False, str(res)
        cfg = res  # type: ignore[assignment]
    boot_sec = cfg.get("boot", {})
    timeout = boot_sec.get("timeout")
    default = boot_sec.get("default")
    if timeout != 8:
        return False, f"DarwinBoot timeout={timeout!r} (expected 8)"
    if default != "xnu":
        return False, f'DarwinBoot default={default!r} (expected "xnu")'
    return True, 'DarwinBoot FAT16 verified (timeout=8, default="xnu", FAT1==FAT2)'


def _parse_int_val(val: str) -> int | None:
    try:
        return int(val, 0)
    except ValueError:
        return None


def check_boot_img_avb_footer(img_path: pathlib.Path, require_avb: bool = False) -> tuple[bool, str]:
    raw = img_path.read_bytes()
    has_footer = (len(raw) >= 64 and raw[-64:-60] == b"AVBf")
    if not has_footer:
        if require_avb:
            return False, "missing AVB footer"
        return True, "no AVB footer (skipping; pass --require-avb to enforce)"
    device_dir = TOOLS_DIR / "device"
    if str(device_dir) not in sys.path:
        sys.path.insert(0, str(device_dir))
    try:
        import avb_guard  # type: ignore
        meta = avb_guard.metadata(img_path)
    except Exception as exc:
        return False, f"AVB metadata parse failed: {exc}"
    idx = meta.get("rollback_index")
    loc = meta.get("rollback_index_location")
    if idx != 1738713600:
        return False, f"AVB rollback_index={idx!r} (expected 1738713600)"
    if loc != 0:
        return False, f"AVB rollback_index_location={loc!r} (expected 0)"
    return True, f"AVB footer valid (rollback_index={idx}, location={loc})"


def check_boot_img_forbidden_boot_args(
    img_path: pathlib.Path,
    cfg: dict | None = None,
    allow_efcc1: bool = False,
    max_args_bytes: int = 1023,
) -> tuple[bool, str]:
    if cfg is None:
        ok, res = read_unixnu_toml_from_boot_img(img_path)
        if not ok:
            return False, str(res)
        cfg = res  # type: ignore[assignment]
    entries = cfg.get("entry", [])
    xnu_entries = [e for e in entries if e.get("id") == "xnu"]
    if len(xnu_entries) != 1:
        return False, f"expected 1 xnu entry, got {len(xnu_entries)}"

    bad: list[str] = []
    max_seen = 0
    xnu_gop_enabled = False
    for entry in entries:
        eid = entry.get("id", "?")
        args_str = entry.get("args", "")
        args_bytes = len(args_str.encode("utf-8"))
        if args_bytes > max_seen:
            max_seen = args_bytes
        if args_bytes > max_args_bytes:
            bad.append(f"{eid}:len={args_bytes}>{max_args_bytes}")
        tokens = args_str.split()
        gop_state: bool | None = None
        for tok in tokens:
            if "=" in tok:
                key, val = tok.split("=", 1)
            else:
                key, val = tok, None
            # Track effective ordered value of elden-gop-console (last occurrence wins).
            if key == "elden-gop-console":
                if val is None:
                    gop_state = True
                else:
                    vlow = val.lower()
                    gop_state = vlow not in ("0", "false", "")
            # Forbidden exact or key=value tokens
            for ftok in FORBIDDEN_BOOT_ARGS:
                if "=" in ftok:
                    if tok == ftok:
                        bad.append(f"{eid}:{tok}")
                elif key == ftok:
                    bad.append(f"{eid}:{tok}")
            # Reject ANY nonzero efcc=... (e.g. efcc=1, efcc=0x1, efcc=2, non-numeric) unless allowed.
            if key == "efcc" and not allow_efcc1:
                if val is None:
                    bad.append(f"{eid}:{tok}")
                else:
                    iv = _parse_int_val(val)
                    if iv is None or iv != 0:
                        bad.append(f"{eid}:{tok}")
        if eid == "xnu":
            xnu_gop_enabled = bool(gop_state)
    if not xnu_gop_enabled:
        return False, "default xnu entry missing effective enabled elden-gop-console (pe_init.c:533 early crash guard)"
    if bad:
        return False, f"forbidden/invalid boot-args present: {bad}"
    return True, f"boot-args clean (max {max_seen} B <= {max_args_bytes} B, all {len(entries)} entries checked in order, 0 forbidden tokens)"


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only CI verifier for UniXNU_elden kernels/objects/images")
    ap.add_argument("--macho", type=pathlib.Path, help="Check Mach-O 64 binary (fixup imports + mod_init)")
    ap.add_argument("--expect-mod-init", type=int, default=824, help="Expected __DATA,__mod_init_func bytes for --macho")
    ap.add_argument("--obj", type=pathlib.Path, action="append", default=[], help="Check ARM64 .o (0 FP/SIMD, mod_init=0)")
    ap.add_argument("--boot-img", type=pathlib.Path, help="Read-only REAL FAT16 check on signed boot image")
    ap.add_argument("--max-boot-args", type=int, default=1023, help="Max boot-args bytes for --boot-img")
    ap.add_argument("--allow-efcc1", action="store_true", help="Allow efcc=1 for explicit bypass-trial image")
    ap.add_argument("--require-avb", action="store_true", help="Fail if --boot-img lacks a valid AVB footer")
    ap.add_argument("--llvm-objdump", default="/root/llvm-20/bin/llvm-objdump")
    args = ap.parse_args()

    failed = False
    if args.macho:
        data = args.macho.read_bytes()
        ok, msg = check_no_fixup_imports(data)
        print(f"[{'PASS' if ok else 'FAIL'}] fixup_imports {args.macho.name}: {msg}")
        failed |= not ok
        mi = get_mod_init_size(data)
        ok_mi = (mi == args.expect_mod_init)
        print(f"[{'PASS' if ok_mi else 'FAIL'}] mod_init {args.macho.name}: {mi} B (expected {args.expect_mod_init} B)")
        failed |= not ok_mi

    for op in args.obj:
        data = op.read_bytes()
        mi = get_mod_init_size(data)
        if mi != 0:
            print(f"[FAIL] obj mod_init {op.name}: {mi} B != 0")
            failed = True
            continue
        ok, msg = check_obj_zero_fp_simd(op, args.llvm_objdump)
        print(f"[{'PASS' if ok else 'FAIL'}] obj {op.name}: {msg}, mod_init=0")
        failed |= not ok

    if args.boot_img:
        ok_cfg, res = read_unixnu_toml_from_boot_img(args.boot_img)
        if not ok_cfg:
            print(f"[FAIL] boot_img {args.boot_img.name}: {res}")
            failed = True
        else:
            cfg = res  # type: ignore[assignment]
            ok_t, msg_t = check_boot_img_darwinboot_timeout(args.boot_img, cfg=cfg)
            print(f"[{'PASS' if ok_t else 'FAIL'}] boot_img timeout {args.boot_img.name}: {msg_t}")
            failed |= not ok_t
            ok_a, msg_a = check_boot_img_forbidden_boot_args(
                args.boot_img, cfg=cfg, allow_efcc1=args.allow_efcc1, max_args_bytes=args.max_boot_args
            )
            print(f"[{'PASS' if ok_a else 'FAIL'}] boot_img args {args.boot_img.name}: {msg_a}")
            failed |= not ok_a
            ok_v, msg_v = check_boot_img_avb_footer(args.boot_img, require_avb=args.require_avb)
            print(f"[{'PASS' if ok_v else 'FAIL'}] boot_img avb {args.boot_img.name}: {msg_v}")
            failed |= not ok_v

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
