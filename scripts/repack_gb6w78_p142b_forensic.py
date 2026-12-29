#!/usr/bin/env python3
"""Goal 14.2-Perf: Repack 3 AVB-signed single-variable test images from gb6w77-p6win-ci.

No native.macho relink required (keeps exact gb6w77 champion kernel intact):
  1. boot-signed-gb6w78-forensic-q0-165hz-full.img     (gb6w27 Metal + elden-gov-quiet=0 forensic)
  2. boot-signed-gb6w78-p142b-165hz-full.img           (gb6w34 Metal + elden-gov-quiet=1 pure Wave B A/B)
  3. boot-signed-gb6w78-p142b-120hz-pixreg-bench.img   (gb6w34 Metal + 120hz-pixreg-bench 21/21 gate)

Output isolated to: edl_work/stage7-fullstack-h35-gb6-sprint/gb6w78-p142b-forensic/
Never modifies gb6w77-p6win-ci, main, or [H35..H35e]-110g.
"""
import gzip
import hashlib
import json
import pathlib
import re
import struct
import subprocess
import sys
import zlib

AGY_WT = pathlib.Path('/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden')
sys.path[:0] = [
    str(AGY_WT / 'scripts'),
    str(AGY_WT / 'tools'),
    str(AGY_WT / 'tools/device'),
    str(AGY_WT / 'tools/legacy-workbench'),
]

from avb_guard import check_image, metadata as avb_metadata
from boot_formats import Fat
from build_and_package_stage7_fullstack_wave51s2 import build_fat16_84m
from build_and_package_stage7_fullstack_wave45s2 import fat16_free_bytes

INPUTS = pathlib.Path('/root/elden-r86-inputs')
SPRINT_OUT = pathlib.Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h35-gb6-sprint')
SRC_DIR = SPRINT_OUT / 'gb6w77-p6win-ci'
OUT_DIR = SPRINT_OUT / 'gb6w78-p142b-forensic'
METAL_DIR = OUT_DIR / 'metal'

SRC_PROD = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-165hz-full.img'
SRC_BENCH = SRC_DIR / 'boot-signed-h35-gb6-gb6w77-p6win-ci-120hz-pixreg-bench.img'
SRC_MANIFEST = json.loads((SRC_DIR / 'manifest-gb6w77-p6win-ci.json').read_text('utf-8'))

METAL_META = json.loads((METAL_DIR / 'summary.json').read_text('utf-8'))
NEW_METAL_BIN = METAL_DIR / 'NativeAdrenoMetalV2_gb6w34.bundle/NativeAdrenoMetalV2'
NEW_METAL_CR = METAL_DIR / 'NativeAdrenoMetalV2_gb6w34.bundle/_CodeSignature/CodeResources'

OLD_METAL_CDHASH = bytes.fromhex(SRC_MANIFEST['metal_cdhash'])
NEW_METAL_CDHASH = bytes.fromhex(METAL_META['cdhash'])
assert len(OLD_METAL_CDHASH) == 20 and len(NEW_METAL_CDHASH) == 20 and OLD_METAL_CDHASH != NEW_METAL_CDHASH

new_metal_bytes = NEW_METAL_BIN.read_bytes()
new_cr_bytes = NEW_METAL_CR.read_bytes()
assert hashlib.sha256(new_metal_bytes).hexdigest() == METAL_META['sha256'], 'gb6w34 SHA256 mismatch!'
assert b'air-to-nir-v33s37f-p142b' in new_metal_bytes, 'Missing p142b rev token!'


def extract_boot_parts(img_path: pathlib.Path):
    raw = img_path.read_bytes()
    hdr = bytearray(raw[:4096])
    ksize = struct.unpack_from('<I', hdr, 8)[0]
    blob = gzip.decompress(raw[4096:4096 + ksize])
    # Android boot payload layout: shim (variable? locate FAT16 boot sector / EFI signature).
    # Reuse exact helper from boot_formats / scan for UEFI FV or FAT16 magic matching gb6w77.
    fat_size = 84 * 1024 * 1024
    assert len(blob) > fat_size, f'Unexpected payload size {len(blob)}'
    fat_bytes = blob[-fat_size:]
    prefix = blob[:-fat_size]
    fat = Fat(fat_bytes)
    assert fat.read('EFI/UniXNU/unixnu.toml'), 'Failed to parse FAT16 unixnu.toml'
    return hdr, prefix, fat


def repack_gpuaddon_metal(gpu_b: bytes, bin_b: bytes, cr_b: bytes) -> bytes:
    assert gpu_b[:8] == b'NGPUADD2'
    count, zero, total = struct.unpack_from('<IIQ', gpu_b, 8)
    off = 24
    entries = []
    rep_bin = rep_cr = False
    for _ in range(count):
        pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off); off += 24
        rel = gpu_b[off:off + pl - 1].decode('utf-8'); off += (pl + 7) & ~7
        packed = gpu_b[off:off + ps]; off += (ps + 7) & ~7
        if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
            packed = zlib.compress(bin_b, 9); rs = len(bin_b); rep_bin = True
        elif rel == 'addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources':
            packed = zlib.compress(cr_b, 9); rs = len(cr_b); rep_cr = True
        entries.append((rel, mode, rs, packed))
    assert off == len(gpu_b) and rep_bin and rep_cr
    body = bytearray()
    for rel, mode, rs, packed in entries:
        enc = rel.encode('utf-8') + b'\0'
        body += struct.pack('<IIQQ', len(enc), mode, rs, len(packed))
        body += enc + bytes(-len(enc) % 8)
        body += packed + bytes(-len(packed) % 8)
    return b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(body)) + bytes(body)


def replace_tc_cdhash(tc_b: bytes, old_h: bytes, new_h: bytes) -> bytes:
    assert tc_b.count(old_h) == 1, f'Expected 1 old Metal CDHash in TC, got {tc_b.count(old_h)}'
    out = tc_b.replace(old_h, new_h, 1)
    assert out.count(new_h) == 1 and old_h not in out
    return out


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = []
    for pk, pv in stock_meta['props'].items():
        prop_args += ['--prop', f'{pk}:{pv}']

    hdr_p, pfx_p, fat_p = extract_boot_parts(SRC_PROD)
    hdr_b, pfx_b, fat_b = extract_boot_parts(SRC_BENCH)

    def read_all(fat: Fat):
        return {
            'EFI/BOOT/BOOTAA64.EFI': fat.read('EFI/BOOT/BOOTAA64.EFI'),
            'EFI/UniXNU/unixnu.toml': fat.read('EFI/UniXNU/unixnu.toml'),
            'EFI/UniXNU/Payloads/kernel.macho': fat.read('EFI/UniXNU/Payloads/kernel.macho'),
            'EFI/UniXNU/Payloads/data.packed': fat.read('EFI/UniXNU/Payloads/data.packed'),
            'EFI/UniXNU/Payloads/kernel.macho.trustcache': fat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache'),
            'EFI/UniXNU/Payloads/kernel.macho.adt': fat.read('EFI/UniXNU/Payloads/kernel.macho.adt'),
            'EFI/UniXNU/Payloads/kernel.macho.gpuaddon': fat.read('EFI/UniXNU/Payloads/kernel.macho.gpuaddon'),
        }

    files_p = read_all(fat_p)
    files_b = read_all(fat_b)

    gpu_p_new = repack_gpuaddon_metal(files_p['EFI/UniXNU/Payloads/kernel.macho.gpuaddon'], new_metal_bytes, new_cr_bytes)
    tc_p_new = replace_tc_cdhash(files_p['EFI/UniXNU/Payloads/kernel.macho.trustcache'], OLD_METAL_CDHASH, NEW_METAL_CDHASH)
    gpu_b_new = repack_gpuaddon_metal(files_b['EFI/UniXNU/Payloads/kernel.macho.gpuaddon'], new_metal_bytes, new_cr_bytes)
    tc_b_new = replace_tc_cdhash(files_b['EFI/UniXNU/Payloads/kernel.macho.trustcache'], OLD_METAL_CDHASH, NEW_METAL_CDHASH)

    def build_one(name: str, hdr: bytearray, prefix: bytes, files: dict,
                  replace_args: tuple[str, str] | None, expect_cdhash: bytes,
                  expect_quiet: str, expect_bench: bool):
        f = dict(files)
        toml = f['EFI/UniXNU/unixnu.toml'].decode('utf-8')
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@', toml)
        if replace_args is not None:
            old_tok, new_tok = replace_args
            assert old_tok in toml, f'{old_tok!r} not in {name} unixnu.toml'
            toml = toml.replace(old_tok, new_tok, 1)
        m = re.search(r'id = "xnu".*?args = "([^"]+)"', toml, re.S)
        assert m, 'Failed to parse xnu args'
        args_s = m.group(1)
        args_len = len(args_s.replace('@SESSION@', '0' * 16).encode('utf-8'))
        assert args_len <= 1023, f'{name} boot-args too long: {args_len}'
        assert 'elden-audio=0' in args_s and 'elden-cs-skip=1' not in args_s and 'elden-smmu-huge=1' not in args_s
        assert expect_quiet in args_s
        ident = (
            f['EFI/UniXNU/Payloads/kernel.macho'] + toml.encode('utf-8')
            + f['EFI/UniXNU/Payloads/kernel.macho.adt']
            + hashlib.sha256(f['EFI/UniXNU/Payloads/kernel.macho.trustcache']).digest()
            + hashlib.sha256(f['EFI/UniXNU/Payloads/kernel.macho.gpuaddon']).digest()
            + hashlib.sha256(prefix).digest()
            + hashlib.sha256(f['EFI/UniXNU/Payloads/data.packed']).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        f['EFI/UniXNU/unixnu.toml'] = toml.replace('@SESSION@', sess).encode('utf-8')
        fat_img = build_fat16_84m(f)
        fr = fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288, f'{name} FAT16 free too low: {free_b}'
        payload = gzip.compress(prefix + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(payload))
        kpad = (len(payload) + 4095) & ~4095
        out_p = OUT_DIR / name
        out_p.write_bytes(bytes(nhdr) + payload + bytes(kpad - len(payload)))
        subprocess.run(
            avbtool + [
                'add_hash_footer', '--image', str(out_p),
                '--partition_size', '100663296',
                '--partition_name', 'boot', '--algorithm', 'SHA256_RSA4096',
                '--key', str(avb_key),
                '--rollback_index', '1738713600',
                '--rollback_index_location', '0',
                '--salt', stock_meta['hashes']['boot'][1].hex(),
            ] + prop_args,
            check=True,
        )
        chk = check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        # End-to-end readback from FINAL AVB-signed image
        _, _, vfat = extract_boot_parts(out_p)
        vtc = vfat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
        vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
        assert expect_cdhash in vtc, f'Readback TC missing {expect_cdhash.hex()}'
        assert sess in vtoml and expect_quiet in vtoml
        if expect_bench:
            assert 'elden-gpu-bench=1' in vtoml
        else:
            v_toks = re.search(r'args\s*=\s*"([^"]+)"', vtoml).group(1).split()
            v_keys = {t.split('=', 1)[0] for t in v_toks}
            assert 'elden-gpu-bench=1' not in v_toks and 'sh' not in v_keys
            assert 'efcc=1' not in v_toks and 'elden-dpu-panel-off=1' not in v_toks and 'elden-dpu-panel-off=2' not in v_toks
        sha = hashlib.sha256(out_p.read_bytes()).hexdigest()
        rec = {
            'file': name,
            'session': sess,
            'sha256': sha,
            'metal_cdhash': expect_cdhash.hex(),
            'args_len': args_len,
            'fat_free_bytes': free_b,
            'args': args_s,
            'avb_rollback_index': 1738713600,
        }
        print(f'[PASS] {name}: session={sess} sha256={sha[:16]}... args={args_len}B free={free_b}B', flush=True)
        return rec

    imgs = []
    # 1. Pure forensic pass on champion gb6w77/gb6w27 (single variable: elden-gov-quiet=1 -> 0)
    imgs.append(build_one(
        'boot-signed-gb6w78-forensic-q0-165hz-full.img',
        hdr_p, pfx_p, files_p,
        ('elden-gov-quiet=1', 'elden-gov-quiet=0'),
        OLD_METAL_CDHASH, 'elden-gov-quiet=0', False,
    ))
    # 2. Pure Wave 14.2-Perf-B A/B (gb6w27 -> gb6w34 Metal, keep elden-gov-quiet=1)
    files_p_b = dict(files_p)
    files_p_b['EFI/UniXNU/Payloads/kernel.macho.gpuaddon'] = gpu_p_new
    files_p_b['EFI/UniXNU/Payloads/kernel.macho.trustcache'] = tc_p_new
    imgs.append(build_one(
        'boot-signed-gb6w78-p142b-165hz-full.img',
        hdr_p, pfx_p, files_p_b,
        None,
        NEW_METAL_CDHASH, 'elden-gov-quiet=1', False,
    ))
    # 3. Wave 14.2-Perf-B 21/21 PIXREG CI bench (gb6w34 Metal)
    files_b_b = dict(files_b)
    files_b_b['EFI/UniXNU/Payloads/kernel.macho.gpuaddon'] = gpu_b_new
    files_b_b['EFI/UniXNU/Payloads/kernel.macho.trustcache'] = tc_b_new
    imgs.append(build_one(
        'boot-signed-gb6w78-p142b-120hz-pixreg-bench.img',
        hdr_b, pfx_b, files_b_b,
        None,
        NEW_METAL_CDHASH, 'elden-gov-quiet=1', True,
    ))

    manifest = {
        'wave': 'Goal14.2-Perf-gb6w78-p142b-forensic',
        'base_image': str(SRC_PROD.name),
        'note': 'Uses intact gb6w77 champion kernel (no relink needed); full Wave A 11/11 XNU relink awaits 44 missing legacy .o / v14.2-unified-base tag.',
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'metal_bundle': 'gb6w34-p142b',
        'metal_sha256': METAL_META['sha256'],
        'metal_cdhash': METAL_META['cdhash'],
        'images': imgs,
    }
    mp = OUT_DIR / 'manifest-gb6w78-p142b-forensic.json'
    mp.write_text(json.dumps(manifest, indent=2) + '\n', 'utf-8')
    print(f'[DONE] Wrote {mp}', flush=True)


if __name__ == '__main__':
    main()
