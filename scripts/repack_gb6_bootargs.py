#!/usr/bin/env python3
"""Boot-arg-only AVB-signed repack helper on top of an existing verified image directory."""
import argparse
import gzip
import hashlib
import json
import pathlib
import re
import secrets
import struct
import subprocess
import sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import repack_gb6_metal_swap as rm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base-dir', required=True)
    ap.add_argument('--base-manifest', required=True)
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--wave', required=True)
    ap.add_argument('--set-args', required=True, help='Space-separated key=val replacements')
    ap.add_argument('--drop-args', default='', help='Space-separated arg keys to drop')
    ap.add_argument('--note', default='')
    args = ap.parse_args()

    base_dir = pathlib.Path(args.base_dir)
    base_man = json.loads(pathlib.Path(args.base_manifest).read_text('utf-8'))
    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    stock_boot = rm.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(rm.INPUTS / 'signing/avbtool.py')]
    avb_key = rm.INPUTS / 'signing/signing-key.pem'
    stock_meta = rm.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    out_imgs = []
    for rec in base_man['images']:
        is_bench = '120hz-pixreg-bench' in rec['file']
        src = base_dir / rec['file']
        hdr, pfx, fat = rm.extract_boot_parts(src)
        files = rm.read_all(fat)
        toml = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                      files['EFI/UniXNU/unixnu.toml'].decode('utf-8'))
        m = re.search(r'args = "([^"]+)"', toml)
        assert m
        toks = m.group(1).split()
        drop_keys = {d.split('=', 1)[0] for d in args.drop_args.split() if d.strip()}
        if drop_keys:
            toks = [t for t in toks if t.split('=', 1)[0] not in drop_keys]
        for kv in args.set_args.split():
            k = kv.split('=', 1)[0]
            toks = [t for t in toks if t.split('=', 1)[0] != k]
            toks.append(kv)
        new_args = ' '.join(toks)
        tok_keys = {t.split('=', 1)[0] for t in toks}
        assert len(new_args.replace('@SESSION@', '0' * 16).encode('utf-8')) <= 1023
        assert 'elden-audio=0' in toks and 'elden-cs-skip=1' not in toks and 'elden-smmu-huge=1' not in toks
        assert 'efcc=1' not in toks and 'elden-dpu-panel-off=1' not in toks and 'elden-dpu-panel-off=2' not in toks
        if not is_bench:
            assert 'sh' not in tok_keys, f'unexpected sh= token in prod args: {new_args}'
        toml, n = re.subn(r'args = "[^"]+"', f'args = "{new_args}"', toml, count=1)
        assert n == 1
        ident = (
            files['EFI/UniXNU/Payloads/kernel.macho'] + toml.encode('utf-8')
            + files['EFI/UniXNU/Payloads/kernel.macho.adt']
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.trustcache']).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon']).digest()
            + hashlib.sha256(pfx).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/data.packed']).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        toml = toml.replace('@SESSION@', sess)
        assert '@SESSION@' not in toml
        files['EFI/UniXNU/unixnu.toml'] = toml.encode('utf-8')
        fat_img = rm.build_fat16_84m(files)
        fr = rm.fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288
        gz = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(gz))
        kpad = (len(gz) + 4095) & ~4095
        suffix = '120hz-pixreg-bench' if is_bench else '165hz-full'
        out_name = f'boot-signed-{args.wave}-{suffix}.img'
        out_p = out_dir / out_name
        out_p.write_bytes(bytes(nhdr) + gz + bytes(kpad - len(gz)))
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
        chk = rm.check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        sha = hashlib.sha256(out_p.read_bytes()).hexdigest()
        final_args = new_args.replace('@SESSION@', sess)
        out_imgs.append({
            'file': out_name, 'session': sess, 'sha256': sha,
            'args_len': len(final_args.encode('utf-8')), 'fat_free_bytes': free_b,
            'args': final_args, 'avb_rollback_index': 1738713600,
        })
        print(f'[PASS] {out_name}: session={sess} sha={sha[:16]} args={len(final_args)}B free={free_b}B', flush=True)

    mp = out_dir / f'manifest-{args.wave}.json'
    mp.write_text(json.dumps({
        'wave': args.wave, 'base_dir': str(base_dir), 'note': args.note,
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': out_imgs,
    }, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
