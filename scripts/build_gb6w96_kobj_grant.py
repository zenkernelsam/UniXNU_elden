#!/usr/bin/env python3
"""Goal 14.2-Perf: gb6w96-kobj-grant-m49 (restore wave14b native_kobj_map_grant dropped in h37/w87).

Forensic symbol diff of gb6w77 vs gb6w94 proved the ONLY non-audio, non-ramblock symbol dropped
since gb6w77 was _native_kobj_map_grant (iokit_rpc.c + ipc_kobject.c), causing Sandbox.kext's
mac_task_kobj_msg_evaluate() to deny io_connect_map_memory (2863/2864) with KERN_DENIED (53)
for com.apple.WebKit.GPU on EVERY BO_CPU_MAP (newRenderPSO, newBuffer, submit_ibs)!

Builds strictly on top of gb6w94-gpu-hardening + gb6w49 Metal bundle (26,695 Valid champion):
  - Recompiles ONLY iokit_rpc.o and ipc_kobject.o from the exact wave14b patched sources in
    reconstruct-h37-deps/xnu_objs/src/osfmk/{iokit/iokit_rpc.c,ipc/ipc_kobject.c} with 0-UBSan
    and 0-FP/SIMD.
  - Verifies exact symbol parity (adds ONLY _native_kobj_map_grant), mod_init=824, prelink=30/30.
  - Packages AVB-signed 165hz-full and 120hz-pixreg-bench directly onto gb6w94-m49 (preserves
    m49 Metal bundle cdhash=1c305f9951da4264b4badf35f6197d3045dca22e).
"""
import gzip, hashlib, json, os, pathlib, re, secrets, shutil, struct, subprocess, sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base
import build_gb6w81_p142a_clean as w81
import build_gb6w86_gpu_dcvs as w86
import repack_gb6_metal_swap as rm

WORK = pathlib.Path('/root/elden-r86-work/gb6-w96-kobj-grant')
OBJ_OUT = WORK / 'objs'
W94_DIR = pathlib.Path('/root/elden-r86-work/gb6-w94-gpu-hardening')
W83_DIR = w86.WORK_W83
GB6_DIR = w86.GB6_DIR
W94_FL = W94_DIR / 'pkg-gb6w94-gpu-hardening/link.filelist'

PATCHED_IOKIT_RPC = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps/xnu_objs/src/osfmk/iokit/iokit_rpc.c')
PATCHED_IPC_KOBJ = pathlib.Path('/root/elden-r86-work/reconstruct-h37-deps/xnu_objs/src/osfmk/ipc/ipc_kobject.c')


def nm_syms(obj: pathlib.Path, flags: list[str]) -> set[str]:
    out = subprocess.check_output([base.LLVM_NM, *flags, str(obj)], text=True)
    return {ln.split()[-1] for ln in out.splitlines() if ln.strip()}


def find_jid(res: dict, basename: str) -> int:
    hits = []
    for jid_s, info in res.items():
        cmd = info['command']
        if any(a.endswith('/' + basename) for a in cmd):
            hits.append(int(jid_s))
    assert len(hits) == 1, f'Expected 1 job for {basename}, got {hits}'
    return hits[0]


def make_patched_overlay(orig_ov: pathlib.Path, match_suffix: str, target_src: pathlib.Path, out_ov: pathlib.Path):
    d = json.loads(orig_ov.read_text('utf-8'))
    replaced = 0
    for r in d.get('roots', []):
        if r.get('name', '').endswith(match_suffix):
            r['external-contents'] = str(target_src)
            replaced += 1
    assert replaced >= 1, f'Failed to replace {match_suffix} in {orig_ov}'
    out_ov.write_text(json.dumps(d) + '\n', encoding='utf-8')
    print(f'[VFS] {out_ov.name}: redirected {replaced} entries of {match_suffix} -> {target_src.name}', flush=True)


def compile_cc1_patched(jid: int, out_obj: pathlib.Path, orig_obj: pathlib.Path,
                        cwd: str, res: dict, ov_out: pathlib.Path,
                        expect_add_def: set[str], expect_add_und: set[str]):
    cmd = list(res[str(jid)]['command'])
    out = []
    i = 0
    while i < len(cmd):
        a = cmd[i]
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            i += 1
            continue
        if a == '-D' and i + 1 < len(cmd) and cmd[i + 1] == 'CONFIG_UBSAN_MINIMAL':
            i += 2
            continue
        if a == '-target-feature' and i + 1 < len(cmd) and cmd[i + 1] in ('+fp-armv8', '+neon'):
            out += ['-target-feature', '-' + cmd[i + 1][1:]]
            i += 2
            continue
        if a in ('-vectorize-loops', '-vectorize-slp'):
            i += 1
            continue
        if a == '-dependency-file' and i + 1 < len(cmd):
            i += 2
            continue
        if a == '-ivfsoverlay' and i + 1 < len(cmd):
            out += ['-ivfsoverlay', str(ov_out)]
            i += 2
            continue
        if a == '-o' and i + 1 < len(cmd):
            out += ['-o', str(out_obj)]
            i += 2
            continue
        out.append(a)
        i += 1
    r = subprocess.run(out, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK / f'compile-{out_obj.stem}.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'job {jid} ({out_obj.name}) failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-2000:]}')

    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    assert not w86.FP_RE.findall(dis), f'FP/SIMD leak in {out_obj.name}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, f'UBSan leak in {out_obj.name}'
    assert base.mod_init_sz(out_obj) == base.mod_init_sz(orig_obj), f'mod_init mismatch in {out_obj.name}'

    d_old, d_new = nm_syms(orig_obj, ['-g', '--defined-only']), nm_syms(out_obj, ['-g', '--defined-only'])
    assert d_old - d_new == set(), f'def dropped in {out_obj.name}: {d_old - d_new}'
    assert d_new - d_old == expect_add_def, f'def added mismatch in {out_obj.name}: {d_new - d_old} != {expect_add_def}'
    u_old, u_new = nm_syms(orig_obj, ['-u']), nm_syms(out_obj, ['-u'])
    assert u_old - u_new == set(), f'und dropped in {out_obj.name}: {u_old - u_new}'
    assert u_new - u_old == expect_add_und, f'und added mismatch in {out_obj.name}: {u_new - u_old} != {expect_add_und}'
    print(f'[PASS] {out_obj.name}: {orig_obj.stat().st_size}->{out_obj.stat().st_size} B, 0 FP/SIMD, 0 UBSan, +def={sorted(d_new-d_old)} +und={sorted(u_new-u_old)}', flush=True)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    OBJ_OUT.mkdir(parents=True)

    assert PATCHED_IOKIT_RPC.is_file() and PATCHED_IPC_KOBJ.is_file()
    res = json.loads(w81.RES_PATH.read_text('utf-8'))
    cap = json.loads(w81.CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: int) -> str:
        md = cap[jid].get('directory', '')
        p = w81.RECORDS / md[len(w81.MAC_PREFIX):] if md.startswith(w81.MAC_PREFIX) else w81.DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else w81.DEV_BASE / 'osfmk/DEVELOPMENT')

    j_iokit = find_jid(res, 'iokit_rpc.c')
    j_ipck = find_jid(res, 'ipc_kobject.c')
    print(f'[MAP] iokit_rpc.c -> jid={j_iokit}, ipc_kobject.c -> jid={j_ipck}', flush=True)

    ov_iokit = WORK / 'iokit_rpc.overlay.json'
    ov_ipck = WORK / 'ipc_kobject.overlay.json'
    make_patched_overlay(pathlib.Path('/root/elden-r86-work/gb6-w87-0ubsan/objs/iokit_rpc.overlay.json'),
                         '/osfmk/device/iokit_rpc.c', PATCHED_IOKIT_RPC, ov_iokit)
    make_patched_overlay(pathlib.Path('/root/elden-r86-work/gb6-w87-0ubsan/objs/ipc_kobject.overlay.json'),
                         '/osfmk/kern/ipc_kobject.c', PATCHED_IPC_KOBJ, ov_ipck)

    fl_objs = [ln.strip() for ln in W94_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010

    def find_fl(name: str):
        hits = [(i, pathlib.Path(p)) for i, p in enumerate(fl_objs) if pathlib.Path(p).name == name]
        assert len(hits) == 1, f'Expected 1 {name}, got {hits}'
        return hits[0]

    idx_io, orig_io = find_fl('iokit_rpc.o')
    idx_ip, orig_ip = find_fl('ipc_kobject.o')

    new_io = OBJ_OUT / 'iokit_rpc_w96.o'
    new_ip = OBJ_OUT / 'ipc_kobject_w96.o'
    compile_cc1_patched(j_iokit, new_io, orig_io, cwd_for(j_iokit), res, ov_iokit,
                        {'_native_kobj_map_grant'}, {'_native_adreno_connect_granted', '_iokit_remove_connect_reference'})
    compile_cc1_patched(j_ipck, new_ip, orig_ip, cwd_for(j_ipck), res, ov_ipck,
                        set(), {'_native_kobj_map_grant'})

    fl_objs[idx_io] = str(new_io)
    fl_objs[idx_ip] = str(new_ip)

    tag = 'gb6w96-kobj-grant-m49'
    subw = WORK / f'pkg-{tag}'
    subw.mkdir(parents=True)
    out_dir = base.SPRINT_OUT / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    fl_p = subw / 'link.filelist'
    fl_p.write_text('\n'.join(fl_objs) + '\n', encoding='utf-8')

    new_gpu_ar = W94_DIR / 'gpu_ar/libEldenGpu.a'
    new_pmic_ar = W83_DIR / 'pmic_ar/libEldenPmicClient.a'
    orig_lc = json.loads((GB6_DIR / 'link_cmd.json').read_text('utf-8'))
    rec_arch_map = {
        'libArmCpu.a': base.REC / 'archives/armcpu_ar/libArmCpu.a',
        'libRamBlock.a': base.REC / 'archives/ram_ar/libRamBlock.a',
        'libEldenAdspRuntime.a': base.REC / 'archives/adsp_ar/libEldenAdspRuntime.a',
        'libEldenPmicTransport.a': base.REC / 'archives/pmic_tr_ar/libEldenPmicTransport.a',
        'TransactionGate.o': base.REC / 'archives/TransactionGate.o',
        'libEldenRtc.a': base.REC / 'archives/rtc_ar/libEldenRtc.a',
        'libEldenPen.a': base.REC / 'archives/pen_ar/libEldenPen.a',
        'libEldenMotion.a': pathlib.Path('/root/elden-r86-work/stage7-fullstack-h37-110g/motion_ar/libEldenMotion.a'),
        'libEldenPmicClient.a': new_pmic_ar,
        'libEldenGpu.a': new_gpu_ar,
    }
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option')
    env.pop('SDKROOT', None)
    env['PATH'] = f"/root/llvm-20/bin:{env.get('PATH', '')}"

    native_macho = subw / 'native.macho'
    new_lc = []
    skip = False
    for a in orig_lc:
        if skip:
            skip = False
            continue
        if a == '-o':
            new_lc += ['-o', str(native_macho)]
            skip = True
        elif a == '-filelist':
            new_lc += ['-filelist', str(fl_p)]
            skip = True
        else:
            is_fl = a.startswith('-Wl,-force_load,')
            p_str = a[len('-Wl,-force_load,'):] if is_fl else a
            bn = os.path.basename(p_str)
            if bn in rec_arch_map:
                new_lc.append(f'-Wl,-force_load,{rec_arch_map[bn]}' if is_fl else str(rec_arch_map[bn]))
            else:
                new_lc.append(a)
    base.run(new_lc, f'relink-{tag}', cwd=subw, env=env)
    assert base.mod_init_sz(native_macho) == 824
    nm_out = subprocess.check_output([base.LLVM_NM, str(native_macho)], text=True)
    assert '_native_kobj_map_grant' in nm_out and '_native_adreno_connect_granted' in nm_out

    k_macho = subw / 'kernel.macho'
    k_json = subw / 'kernel.json'
    orig_meta = json.loads((base.STAGE6 / 'kernel.json').read_text('utf-8'))
    pplan = json.loads((base.AGY_WT / 'profiles/v91/image-build/plan.json').read_text('utf-8'))['prelink']
    pre = [sys.executable, str(base.PRELINK_TOOL / 'emit_prelink.py'),
           '--kernel', str(native_macho), '--prelinked', str(base.ORIG_KC),
           '--slide=' + str(orig_meta['slide']), '--output', str(k_macho)]
    for n in pplan['roots']:
        pre += ['--root', n]
    for n in pplan['early-security-initializers' if 'early-security-initializers' in pplan else 'early_security_initializers']:
        pre += ['--early-security-init', n]
    base.run(pre, f'prelink-{tag}', cwd=subw, env=env)
    meta = json.loads(k_json.read_text('utf-8'))
    assert base.verify_original_executables(k_macho, meta, orig_meta['original_executable_sha256']) == 30

    entry_dir = subw / 'entry'
    base.run([sys.executable, str(base.AGY_WT / 'tools/prepare_v91_entry.py'),
              '--kernel', str(k_macho), '--plan', str(k_json),
              '--output', str(entry_dir), '--clang', base.CLANG], f'entry-{tag}', cwd=subw, env=env)
    ek_b = (entry_dir / 'kernel.macho').read_bytes()

    stock_boot = base.INPUTS / 'signing/stock-boot.img'
    avbtool = [sys.executable, str(base.INPUTS / 'signing/avbtool.py')]
    avb_key = base.INPUTS / 'signing/signing-key.pem'
    stock_meta = base.avb_metadata(stock_boot)
    prop_args = [x for pk, pv in stock_meta['props'].items() for x in ('--prop', f'{pk}:{pv}')]

    m49_man = json.loads((base.SPRINT_OUT / 'gb6w94-m49/manifest-gb6w94-m49.json').read_text('utf-8'))
    out_imgs = []
    for rec in m49_man['images']:
        is_bench = '120hz-pixreg-bench' in rec['file']
        src_img = base.SPRINT_OUT / 'gb6w94-m49' / rec['file']
        hdr, pfx, base_fat = rm.extract_boot_parts(src_img)
        files = rm.read_all(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml_tmpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                           files['EFI/UniXNU/unixnu.toml'].decode('utf-8'), count=1)
        m = re.search(r'args\s*=\s*"([^"]+)"', toml_tmpl)
        assert m
        args_tmpl = m.group(1)
        toks = args_tmpl.split()
        tok_keys = {t.split('=', 1)[0] for t in toks}
        assert 'elden-audio=0' in toks and 'egdw=0' in toks and 'egds=2' in toks
        assert 'elden-cs-skip=1' not in toks and 'elden-smmu-huge=1' not in toks
        assert 'efcc=1' not in toks and 'elden-dpu-panel-off=1' not in toks and 'elden-dpu-panel-off=2' not in toks
        if not is_bench:
            assert 'sh' not in tok_keys, f'unexpected sh= token in prod args: {args_tmpl}'
        ident = (
            ek_b + toml_tmpl.encode('utf-8')
            + files['EFI/UniXNU/Payloads/kernel.macho.adt']
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.trustcache']).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon']).digest()
            + hashlib.sha256(pfx).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/data.packed']).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        final_args = args_tmpl.replace('@SESSION@', sess)
        assert len(final_args.encode('utf-8')) <= 1023
        files['EFI/UniXNU/unixnu.toml'] = toml_tmpl.replace('@SESSION@', sess).encode('utf-8')
        fat_img = rm.build_fat16_84m(files)
        fr = rm.fat16_free_bytes(fat_img)
        free_b = fr[0] if isinstance(fr, tuple) else fr
        assert free_b > 524288
        gz = gzip.compress(pfx + fat_img, compresslevel=6, mtime=0)
        nhdr = bytearray(hdr)
        struct.pack_into('<I', nhdr, 8, len(gz))
        suffix = '120hz-pixreg-bench' if is_bench else '165hz-full'
        out_p = out_dir / f'boot-signed-{tag}-{suffix}.img'
        out_p.write_bytes(bytes(nhdr) + gz + bytes(-len(gz) % 4096))
        base.run([*avbtool, 'add_hash_footer', '--image', str(out_p), '--partition_size', '100663296',
                  '--partition_name', 'boot', '--key', str(avb_key), '--algorithm', 'SHA256_RSA4096',
                  '--rollback_index', '1738713600', '--rollback_index_location', '0',
                  '--salt', stock_meta['hashes']['boot'][1].hex(), *prop_args], f'avb-{out_p.stem}')
        chk = rm.check_image(out_p, 'boot_a')
        assert dict(chk.props) == stock_meta['props']
        sha = hashlib.sha256(out_p.read_bytes()).hexdigest()
        out_imgs.append({
            'file': out_p.name, 'session': sess, 'sha256': sha,
            'metal_cdhash': m49_man['metal_cdhash'],
            'args_len': len(final_args.encode('utf-8')), 'fat_free_bytes': free_b,
            'args': final_args, 'avb_rollback_index': 1738713600,
        })
        print(f'[PASS] {out_p.name}: session={sess} sha256={sha[:16]}... args={len(final_args)}B free={free_b}B', flush=True)

    (out_dir / f'manifest-{tag}.json').write_text(json.dumps({
        'wave': tag, 'base': 'gb6w94-m49 (26,695 Valid)',
        'fix': 'Restore wave14b _native_kobj_map_grant in iokit_rpc.o + ipc_kobject.o (0-UBSan, 0-FP/SIMD)',
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': out_imgs,
    }, indent=2) + '\n', encoding='utf-8')
    print(f'[ALL PASS] {tag} mod_init=824 prelink=30/30 _native_kobj_map_grant=RESTORED', flush=True)


if __name__ == '__main__':
    main()
