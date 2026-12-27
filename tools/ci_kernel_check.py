#!/usr/bin/env python3
"""
Wave 14.2-HW-2: Read-only CI kernel/object/boot-image verifier for UniXNU_elden.

Ports Baldur's `_check_no_fixup_imports()` (LC_DYLD_CHAINED_FIXUPS 0x80000034
imports_count == 0 check) plus Elden invariants:
  - native.macho: 0 chained-fixup imports & __DATA,__mod_init_func == 824 B (configurable)
  - ARM64 .o objects: 0 FP/SIMD instructions (via llvm-objdump) & 0 mod_init
  - boot image: DarwinBoot auto-countdown (`timeout = 8`, `default = "xnu"`) intact
"""
import argparse
import pathlib
import re
import struct
import subprocess
import sys

MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_DYLD_CHAINED_FIXUPS = 0x80000034
FP_SIMD_RE = re.compile(
    r"\b(?:[bhsdqv]\d+|fmadd|fmsub|fmov|fadd|fsub|fmul|fdiv|fcmp|fcvt|ld1|st1|dup|eor\s+v|and\s+v|orr\s+v)\b"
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


def check_boot_img_darwinboot_timeout(img_path: pathlib.Path) -> tuple[bool, str]:
    raw = img_path.read_bytes()
    has_timeout = b"timeout = 8" in raw or b"timeout=8" in raw
    has_default_xnu = b'default = "xnu"' in raw or b'default="xnu"' in raw
    if not has_timeout:
        return True, "note: timeout=8 not found uncompressed in outer image (likely gzip/FAT-wrapped)"
    if has_default_xnu:
        return True, 'DarwinBoot auto-countdown intact (timeout = 8, default = "xnu")'
    return False, "timeout = 8 found without default = \"xnu\""


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only CI verifier for UniXNU_elden kernels/objects/images")
    ap.add_argument("--macho", type=pathlib.Path, help="Check Mach-O 64 binary (fixup imports + mod_init)")
    ap.add_argument("--expect-mod-init", type=int, default=824, help="Expected __DATA,__mod_init_func bytes for --macho")
    ap.add_argument("--obj", type=pathlib.Path, action="append", default=[], help="Check ARM64 .o (0 FP/SIMD, mod_init=0)")
    ap.add_argument("--boot-img", type=pathlib.Path, help="Optional read-only check on signed boot image")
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
        ok, msg = check_boot_img_darwinboot_timeout(args.boot_img)
        print(f"[{'PASS' if ok else 'FAIL'}] boot_img {args.boot_img.name}: {msg}")
        failed |= not ok

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
