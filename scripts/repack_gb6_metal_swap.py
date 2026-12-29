#!/usr/bin/env python3
"""Reusable AVB-signed NativeAdrenoMetalV2 bundle swapper for Goal 14.2-Perf-B A/B.

Usage:
  python3 repack_gb6_metal_swap.py --base-dir <dir> --base-manifest <json> \
      --bundle-dir <NativeAdrenoMetalV2_*.bundle> --summary-json <*_summary.json> \
      --old-cdhash <40-hex> --out-dir <out_dir> --wave <wave_name>
"""
import argparse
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


def extract_boot_parts(img_path: pathlib.Path):
    raw = img_path.read_bytes()
    hdr = bytearray(raw[:4096])
    ksize = struct.unpack_from('<I', hdr, 8)[0]
    blob = gzip.decompress(raw[4096:4096 + ksize])
    fat_size = 84 * 1024 * 1024
    assert len(blob) > fat_size, f'Unexpected payload size {len(blob)}'
    fat = Fat(blob[-fat_size:])
    assert fat.read('EFI/UniXNU/unixnu.toml'), 'Failed to parse FAT16 unixnu.toml'
    return hdr, blob[:-fat_size], fat


def repack_gpuaddon_metal(gpu_b: bytes, bin_b: bytes, cr_b: bytes) -> bytes:
    assert gpu_b[:8] == b'NGPUADD2'
    count, _, _ = struct.unpack_from('<IIQ', gpu_b, 8)
    off = 24
    entries = []
    rep_bin = rep_cr = False
    for _ in range(count):
        pl, mode, rs, ps = struct.unpack_from('<IIQQ', gpu_b, off)
        off += 24
        rel = gpu_b[off:off + pl - 1].decode('utf-8')
        off += (pl + 7) & ~7
        packed = gpu_b[off:off + ps]
        off += (ps + 7) & ~7
        if rel == 'addons/NativeAdrenoMetalV2.bundle/NativeAdrenoMetalV2':
            packed = zlib.compress(bin_b, 9)
            rs = len(bin_b)
            rep_bin = True
        elif rel == 'addons/NativeAdrenoMetalV2.bundle/_CodeSignature/CodeResources':
            packed = zlib.compress(cr_b, 9)
            rs = len(cr_b)
            rep_cr = True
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
    cnt = tc_b.count(old_h)
    assert cnt == 1, f'Expected 1 old Metal CDHash in TC, got {cnt}'
    out = tc_b.replace(old_h, new_h, 1)
    assert out.count(new_h) == 1 and old_h not in out
    return out


def read_all(fat: Fat) -> dict:
    return {k: fat.read(k) for k in (
        'EFI/BOOT/BOOTAA64.EFI',
        'EFI/UniXNU/unixnu.toml',
        'EFI/UniXNU/Payloads/kernel.macho',
        'EFI/UniXNU/Payloads/data.packed',
        'EFI/UniXNU/Payloads/kernel.macho.trustcache',
        'EFI/UniXNU/Payloads/kernel.macho.adt',
        'EFI/UniXNU/Payloads/kernel.macho.gpuaddon',
    )}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base-dir', required=True)
    ap.add_argument('--base-manifest', required=True)
    ap.add_argument('--bundle-dir', required=True)
    ap.add_argument('--summary-json', required=True)
    ap.add_argument('--old-cdhash', required=True)
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--wave', required=True)
    ap.add_argument('--extra-args', default='', help='Optional space-separated extra boot-arg tokens (e.g. elden-frame-preview=1)')
    args = ap.parse_args()

    base_dir = pathlib.Path(args.base_dir)
    base_man = json.loads(pathlib.Path(args.base_manifest).read_text('utf-8'))
    bundle_dir = pathlib.Path(args.bundle_dir)
    meta = json.loads(pathlib.Path(args.summary_json).read_text('utf-8'))
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    new_bin = (bundle_dir / 'NativeAdrenoMetalV2').read_bytes()
    new_cr = (bundle_dir / '_CodeSignature/CodeResources').read_bytes()
    assert hashlib.sha256(new_bin).hexdigest() == meta['sha256'], 'Metal binary SHA mismatch!'
    old_h = bytes.fromhex(args.old_cdhash)
    new_h = bytes.fromhex(meta['cdhash'])
    assert len(old_h) == 20 and len(new_h) == 20 and old_h != new_h

    stock_boot = INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(INPUTS / 'signing/avbtool.py')]
    avb_key = INPUTS / 'signing/signing-key.pem'
    stock_meta = avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    out_imgs = []
    for img_rec in base_man['images']:
        src_img = base_dir / img_rec['file']
        hdr, pfx, fat = extract_boot_parts(src_img)
        files = read_all(fat)
        files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon'] = repack_gpuaddon_metal(
            files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon'], new_bin, new_cr)
        files['EFI/UniXNU/Payloads/kernel.macho.trustcache'] = replace_tc_cdhash(
            files['EFI/UniXNU/Payloads/kernel.macho.trustcache'], old_h, new_h)
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                      files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
        is_bench = '120hz-pixreg-bench' in img_rec['file']
        if args.extra_args and not is_bench:
            m = re.search(r'args = "([^"]+)"', toml)
            assert m
            toks = m.group(1).split()
            for xt in args.extra_args.split():
                xk = xt.split('=', 1)[0]
                toks = [t for t in toks if t.split('=', 1)[0] != xk]
                toks.append(xt)
            new_args = ' '.join(toks)
            toml, n = re.subn(r'args = "[^"]+"', f'args = "{new_args}"', toml, count=1)
            assert n == 1
        m = re.search(r'args = "([^"]+)"', toml)
        assert m
        args_tmpl = m.group(1)
        args_len = len(args_tmpl.replace('@SESSION@', '0' * 16).encode('utf-8'))
        assert args_len <= 1023, f'boot-args too long: {args_len}'
        toks_chk = args_tmpl.split()
        tok_keys = {t.split('=', 1)[0] for t in toks_chk}
        assert 'elden-audio=0' in toks_chk and 'elden-cs-skip=1' not in toks_chk and 'elden-smmu-huge=1' not in toks_chk
        assert 'efcc=1' not in toks_chk and 'elden-dpu-panel-off=1' not in toks_chk and 'elden-dpu-panel-off=2' not in toks_chk
        if not is_bench:
            assert 'sh' not in tok_keys, f'unexpected sh= token in prod args: {args_tmpl}'
        ident = (
            files['EFI/UniXNU/Payloads/kernel.macho'] + toml.encode('utf-8')
            + files['EFI/UniXNU/Payloads/kernel.macho.adt']
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.trustcache']).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon']).digest()
            + hashlib.sha256(pfx).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/data.packed']).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        files['EFI/UniXNU/unixnu.toml'] = toml.replace('@SESSION@', sess).encode('utf-8')
        fat_img = build_fat16_84m(files)
        fr = fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288, f'FAT16 free too low: {free_b}'
        payload = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(payload))
        kpad = (len(payload) + 4095) & ~4095
        suffix = '120hz-pixreg-bench' if is_bench else '165hz-full'
        out_name = f'boot-signed-{args.wave}-{suffix}.img'
        out_p = out_dir / out_name
        out_p.write_bytes(bytes(nhdr) + payload + bytes(kpad - len(payload)))
        subprocess.run(
            avbtool + [
                'add_hash_footer', '--image', str(out_p),
                '--partition_size', '100663296', '--partition_name', 'boot',
                '--algorithm', 'SHA256_RSA4096', '--key', str(avb_key),
                '--rollback_index', '1738713600', '--rollback_index_location', '0',
                '--salt', stock_meta['hashes']['boot'][1].hex(),
            ] + prop_args,
            check=True,
        )
        chk = check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        _, _, vfat = extract_boot_parts(out_p)
        vtc = vfat.read('EFI/UniXNU/Payloads/kernel.macho.trustcache')
        vtoml = vfat.read('EFI/UniXNU/unixnu.toml').decode('utf-8')
        assert new_h in vtc and old_h not in vtc and sess in vtoml
        sha = hashlib.sha256(out_p.read_bytes()).hexdigest()
        rec = {
            'file': out_name, 'session': sess, 'sha256': sha,
            'metal_cdhash': meta['cdhash'], 'args_len': args_len,
            'fat_free_bytes': free_b, 'args': args_tmpl.replace('@SESSION@', sess),
            'avb_rollback_index': 1738713600,
        }
        out_imgs.append(rec)
        print(f'[PASS] {out_name}: session={sess} sha256={sha[:16]}... args={args_len}B free={free_b}B', flush=True)

    mp = out_dir / f'manifest-{args.wave}.json'
    mp.write_text(json.dumps({
        'wave': args.wave,
        'base_dir': str(base_dir),
        'metal_stage': meta.get('stage') or f"{meta.get('tag', '')}-{meta.get('rev', '')}".strip('-'),
        'metal_sha256': meta['sha256'],
        'metal_cdhash': meta['cdhash'],
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': out_imgs,
    }, indent=2) + '\n', 'utf-8')
    print(f'[DONE] {mp}', flush=True)


if __name__ == '__main__':
    main()
