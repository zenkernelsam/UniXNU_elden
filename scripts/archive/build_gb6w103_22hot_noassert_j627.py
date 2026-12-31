#!/usr/bin/env python3
"""Goal 14.2-Perf offline build: gb6w103-22hot-noassert-j627-m49.

Expands gb6w102 (8 hot VM/IPC/sched objects, 1,365 _Assert->0) with:
  - 13 more hot Mach/VM/IPC/pthread objects from gb6-p5-xnu-noubsan-lse:
      24 (ipc_importance), 48 (coalition), 80 (ipc_tt), 84 (ledger),
      111 (smr), 118 (task), 123 (thread), 127 (thread_policy),
      132 (waitq), 207 (vm_purgeable), 209 (vm_shared_region),
      264 (vm_apple_protect), 563 (pthread_workqueue)
  - j627 (sys_generic.c): strips remaining 21 UBSan sites (LSE 0->6) + NO_ASSERT
All compiled with `-target-feature +lse -target-feature +crc`, 0 FP/SIMD, 0 UBSan,
exact defined-symbol parity, mod_init=824, prelink=30/30.
"""
import gzip, hashlib, json, os, pathlib, re, secrets, shutil, struct, subprocess, sys

sys.path.insert(0, '/mnt/d/Desktop/Git/Patch/Y700-Elden/worktrees/goal14-gb6-perf-sprint/scripts')
import build_gb6w79c_w81b_w82b as base
import build_gb6w81_p142a_clean as w81
import build_gb6w86_gpu_dcvs as w86
import repack_gb6_metal_swap as rm

WORK = pathlib.Path('/root/elden-r86-work/gb6-w103-22hot-noassert-j627')
OBJ_OUT = WORK / 'objs'
W102_OBJS = pathlib.Path('/root/elden-r86-work/gb6-w102-8hot-noassert-lse/objs')
W96_DIR = pathlib.Path('/root/elden-r86-work/gb6-w96-kobj-grant')
W94_DIR = pathlib.Path('/root/elden-r86-work/gb6-w94-gpu-hardening')
W83_DIR = w86.WORK_W83
GB6_DIR = w86.GB6_DIR
W96_FL = W96_DIR / 'pkg-gb6w96-kobj-grant-m49/link.filelist'
OV_OUT = WORK / 'no_assert_vfs.json'
ASSERT_OUT = WORK / 'assert_noassert.h'
SLIM_DROP_BOOT_ARGS = (
    'elden-t104-lockless-fence',
    'elden-cpu-cap1',
    'elden-mc-cap1',
    'elden-gov-quiet',
    'elden-ucsi-init',
    'elden-usb-icl',
    'elden-thermal',
)
SLIM_PROD_ONLY_DROP = ('elden-gov-quiet',)
ABI_KEEP_DEFINES = ('PROC_REF_DEBUG', 'IMPORTANCE_TRACE', 'IOKITSTATS', 'CONFIG_IOTRACE')


def ensure_no_assert_vfs() -> None:
    """E1-P1-06: Deterministically generate ABI-preserving assert_noassert.h and VFS overlay."""
    src_assert = w81.XNU / 'osfmk/kern/assert.h'
    assert src_assert.is_file(), f'Missing source assert.h: {src_assert}'
    txt = src_assert.read_text('utf-8')
    old1 = '#if     MACH_ASSERT\n'
    old2 = '#elif APPLE_KEXT_ASSERTIONS && !XNU_KERNEL_PRIVATE      /* MACH_ASSERT */\n'
    assert txt.count(old1) == 1 and txt.count(old2) == 1, 'Unexpected assert.h structure'
    patched = txt.replace(old1, '#if     0 /* ELDEN ABI-preserving NO_ASSERT */\n', 1)
    patched = patched.replace(old2, '#elif 0 /* ELDEN ABI-preserving NO_ASSERT */\n', 1)
    ASSERT_OUT.write_text(patched, encoding='utf-8')
    targets = [
        '/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/cpu-full-20261111/tree/.cache/xnu-work/osfmk/kern/assert.h',
        '/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS/osfmk/kern/assert.h',
        '/Users/ciscohe/Desktop/UniXNU_elden/research/cpu-guard-20261111/tree/.cache/xnu-work/osfmk/kern/assert.h',
        '/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/cpu-guard-20261111/tree/.cache/xnu-work/osfmk/kern/assert.h',
        '/Users/ciscohe/Desktop/UniXNU_elden/research/cpu-guard-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS/osfmk/kern/assert.h',
        '/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS/osfmk/kern/assert.h',
        '/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/cpu-guard-20261111/tree/.cache/xnu-work/osfmk/kern/assert.h',
    ]
    vfs = {
        'version': 0,
        'case-sensitive': True,
        'fallthrough': True,
        'roots': [{'type': 'file', 'name': n, 'external-contents': str(ASSERT_OUT)} for n in targets],
    }
    OV_OUT.write_text(json.dumps(vfs, indent=2) + '\n', encoding='utf-8')
REUSE_JIDS = [26, 27, 31, 33, 107, 130, 201, 208]
NEW_JIDS = [24, 48, 80, 84, 111, 118, 123, 127, 132, 207, 209, 264, 563, 627]


def nm_syms(obj: pathlib.Path, flags: list[str]) -> set[str]:
    out = subprocess.check_output([base.LLVM_NM, *flags, str(obj)], text=True)
    return {ln.split()[-1] for ln in out.splitlines() if ln.strip()}


def count_reloc(obj: pathlib.Path, sym: str) -> int:
    dr = subprocess.check_output([base.LLVM_OBJDUMP, '-dr', str(obj)], text=True)
    return sum(1 for ln in dr.splitlines() if 'ARM64_RELOC_BRANCH26' in ln and ln.rstrip().endswith(sym))


def count_ubsan(obj: pathlib.Path) -> int:
    dr = subprocess.check_output([base.LLVM_OBJDUMP, '-dr', str(obj)], text=True)
    return sum(1 for ln in dr.splitlines() if 'ARM64_RELOC_BRANCH26' in ln and 'ubsan_handle' in ln)


def count_lse(obj: pathlib.Path) -> int:
    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(obj)], text=True)
    ops = ('\tcas', '\tldadd', '\tldset', '\tldclr', '\tswp', '\tstadd', '\tstset', '\tstclr')
    return sum(1 for ln in dis.splitlines() if any(op in ln for op in ops))


def compile_cc1_no_assert_lse(jid: int, out_obj: pathlib.Path, orig_obj: pathlib.Path, cwd: str, res: dict):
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
        if a == '-o' and i + 1 < len(cmd):
            out += ['-o', str(out_obj)]
            i += 2
            continue
        out.append(a)
        i += 1
    oi = out.index('-o')
    orig_set = set(cmd)
    new_set = set(out)
    for kd in ABI_KEEP_DEFINES:
        if kd in orig_set:
            assert kd in new_set, f'E1-P0-02 ABI violation: dropped {kd} in jid={jid}'
    out = out[:oi] + ['-target-feature', '+lse', '-target-feature', '+crc', '-ivfsoverlay', str(OV_OUT)] + out[oi:]
    r = subprocess.run(out, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (WORK / f'compile-{out_obj.stem}.log').write_text(r.stdout + r.stderr, encoding='utf-8')
    if r.returncode != 0:
        raise RuntimeError(f'job {jid} failed rc={r.returncode}:\n{(r.stderr or r.stdout)[-1500:]}')

    dis = subprocess.check_output([base.LLVM_OBJDUMP, '-d', str(out_obj)], text=True)
    assert not w86.FP_RE.findall(dis), f'FP/SIMD leak in {out_obj.name}'
    assert 'ubsan_handle' not in dis and '___ubsan' not in dis, f'UBSan leak in {out_obj.name}'
    assert base.mod_init_sz(out_obj) == base.mod_init_sz(orig_obj), f'mod_init mismatch in {out_obj.name}'

    def_old = nm_syms(orig_obj, ['-g', '--defined-only'])
    def_new = nm_syms(out_obj, ['-g', '--defined-only'])
    assert def_old == def_new, f'def sym diff in j{jid}: -{def_old - def_new} +{def_new - def_old}'

    und_old = nm_syms(orig_obj, ['-u'])
    und_new = nm_syms(out_obj, ['-u'])
    extra_u = und_new - und_old
    assert extra_u <= {'_memcpy', '_memset', '_memmove'}, f'unexpected extra und syms in j{jid}: {sorted(extra_u)}'

    a_old, a_new = count_reloc(orig_obj, '_Assert'), count_reloc(out_obj, '_Assert')
    u_old, u_new = count_ubsan(orig_obj), count_ubsan(out_obj)
    l_old, l_new = count_lse(orig_obj), count_lse(out_obj)
    assert l_new >= l_old, f'LSE regression in j{jid}: {l_old} -> {l_new}'
    assert a_new == 0 and u_new == 0, f'Assert/UBSan not zeroed in j{jid}: a={a_new} u={u_new}'
    print(f'[PASS] jid={jid:>3} {out_obj.name}: {orig_obj.stat().st_size}->{out_obj.stat().st_size} B, '
          f'_Assert {a_old}->{a_new}, UBSan {u_old}->{u_new}, LSE {l_old}->{l_new}, extra_u={sorted(extra_u)}', flush=True)
    return a_old, u_old


def main():
    assert W102_OBJS.is_dir()
    OBJ_OUT.mkdir(parents=True, exist_ok=True)
    ensure_no_assert_vfs()

    res = json.loads(w81.RES_PATH.read_text('utf-8'))
    cap = json.loads(w81.CAP_PATH.read_text('utf-8'))['jobs']

    def cwd_for(jid: int) -> str:
        md = cap[jid].get('directory', '')
        p = w81.RECORDS / md[len(w81.MAC_PREFIX):] if md.startswith(w81.MAC_PREFIX) else w81.DEV_BASE / 'osfmk/DEVELOPMENT'
        return str(p if p.is_dir() else w81.DEV_BASE / 'osfmk/DEVELOPMENT')

    fl_objs = [ln.strip() for ln in W96_FL.read_text('utf-8').splitlines() if ln.strip()]
    assert len(fl_objs) == 1010

    tot_a = 0
    tot_u = 0
    for jid in REUSE_JIDS:
        tname = f'{jid}-attempt1.o'
        hits = [(i, pathlib.Path(p)) for i, p in enumerate(fl_objs) if pathlib.Path(p).name == tname]
        assert len(hits) == 1, f'Expected 1 {tname}, got {hits}'
        idx, orig_obj = hits[0]
        reused = W102_OBJS / f'j{jid}_noassert_lse.o'
        assert reused.is_file(), f'Missing reused {reused}'
        a_old = count_reloc(orig_obj, '_Assert')
        tot_a += a_old
        fl_objs[idx] = str(reused)
        print(f'[REUSE] jid={jid:>3} {reused.name}: _Assert {a_old}->0', flush=True)

    for jid in NEW_JIDS:
        tname = 'sys_generic.o' if jid == 627 else f'{jid}-attempt1.o'
        hits = [(i, pathlib.Path(p)) for i, p in enumerate(fl_objs) if pathlib.Path(p).name == tname]
        assert len(hits) == 1, f'Expected 1 {tname}, got {hits}'
        idx, orig_obj = hits[0]
        new_obj = OBJ_OUT / f'j{jid}_noassert_lse.o'
        if new_obj.is_file() and new_obj.stat().st_size > 0 and jid != 627:
            a_old, u_old = count_reloc(orig_obj, '_Assert'), count_ubsan(orig_obj)
            print(f'[CACHED] jid={jid:>3} {new_obj.name}: _Assert {a_old}->0, UBSan {u_old}->0', flush=True)
        else:
            a_old, u_old = compile_cc1_no_assert_lse(jid, new_obj, orig_obj, cwd_for(jid), res)
        tot_a += a_old
        tot_u += u_old
        fl_objs[idx] = str(new_obj)

    print(f'[SUM] Zeroed {tot_a} _Assert + {tot_u} UBSan sites across {len(REUSE_JIDS) + len(NEW_JIDS)} objects (ALL LSE preserved)', flush=True)

    tag = os.environ.get('ELDEN_BUILD_TAG', 'gb6w103-22hot-noassert-j627-m49')
    gpu_ar_override = pathlib.Path(os.environ['ELDEN_GPU_AR']) if os.environ.get('ELDEN_GPU_AR') else (W94_DIR / 'gpu_ar/libEldenGpu.a')
    assert gpu_ar_override.is_file(), f'Missing GPU archive: {gpu_ar_override}'
    print(f'[CFG] tag={tag} gpu_ar={gpu_ar_override}', flush=True)
    subw = WORK / f'pkg-{tag}'
    if subw.exists():
        shutil.rmtree(subw)
    subw.mkdir(parents=True)
    out_dir = base.SPRINT_OUT / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    fl_p = subw / 'link.filelist'
    fl_p.write_text('\n'.join(fl_objs) + '\n', encoding='utf-8')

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
        'libEldenPmicClient.a': W83_DIR / 'pmic_ar/libEldenPmicClient.a',
        'libEldenGpu.a': gpu_ar_override,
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

    w96_man = json.loads((base.SPRINT_OUT / 'gb6w96-kobj-grant-m49/manifest-gb6w96-kobj-grant-m49.json').read_text('utf-8'))
    out_imgs = []
    for rec in w96_man['images']:
        is_bench = '120hz-pixreg-bench' in rec['file']
        src_img = base.SPRINT_OUT / 'gb6w96-kobj-grant-m49' / rec['file']
        hdr, pfx, base_fat = rm.extract_boot_parts(src_img)
        files = rm.read_all(base_fat)
        files['EFI/UniXNU/Payloads/kernel.macho'] = ek_b
        toml_tmpl = re.sub(r'elden-debug-session=[0-9a-f]{16}', 'elden-debug-session=@SESSION@',
                           files['EFI/UniXNU/unixnu.toml'].decode('utf-8'), count=1)
        m = re.search(r'args\s*=\s*"([^"]+)"', toml_tmpl)
        assert m
        toks = m.group(1).split()
        # §5.1 zero-risk redundant boot-args slimming (-141 B on m62 prod: 989 -> 848 B).
        slim_skip = set(SLIM_DROP_BOOT_ARGS)
        if is_bench:
            slim_skip.discard('elden-gov-quiet')  # bench keeps elden-gov-quiet=1
        toks = [t for t in toks if t.split('=', 1)[0] not in slim_skip]
        new_args_tmpl = ' '.join(toks)
        tok_keys = {t.split('=', 1)[0] for t in toks}
        assert 'elden-audio=0' in toks and 'egdw=0' in toks and 'egds=2' in toks
        assert 'elden-cs-skip=1' not in toks and 'elden-smmu-huge=1' not in toks
        assert 'efcc=1' not in toks and 'elden-dpu-panel-off=1' not in toks and 'elden-dpu-panel-off=2' not in toks
        assert 'efcc=0' in toks and 'elden-dpu-panel-off=0' in toks
        if not is_bench:
            assert 'sh' not in tok_keys, f'unexpected sh= token in prod args: {new_args_tmpl}'
        toml_tmpl, rn = re.subn(r'args\s*=\s*"[^"]+"', f'args = "{new_args_tmpl}"', toml_tmpl, count=1)
        assert rn == 1
        ident = (
            ek_b + toml_tmpl.encode('utf-8')
            + files['EFI/UniXNU/Payloads/kernel.macho.adt']
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.trustcache']).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/kernel.macho.gpuaddon']).digest()
            + hashlib.sha256(pfx).digest()
            + hashlib.sha256(files['EFI/UniXNU/Payloads/data.packed']).digest()
        )
        sess = hashlib.sha256(ident).hexdigest()[:16]
        final_args = new_args_tmpl.replace('@SESSION@', sess)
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
            'metal_cdhash': rec['metal_cdhash'],
            'args_len': len(final_args.encode('utf-8')), 'fat_free_bytes': free_b,
            'args': final_args, 'avb_rollback_index': 1738713600,
        })
        print(f'[PASS] {out_p.name}: session={sess} sha256={sha[:16]}... args={len(final_args)}B free={free_b}B', flush=True)

    (out_dir / f'manifest-{tag}.json').write_text(json.dumps({
        'wave': tag, 'base': 'gb6w96-kobj-grant-m49 (26,935 Valid, status53=0)',
        'single_variable': f'ABI-preserving NO_ASSERT (+lse +crc) on 22 hot VM/IPC/sched/pthread/syscall objects ({tot_a} _Assert->0, {tot_u} UBSan->0 on j627)',
        'gb_version_delta': 'Android 16 baseline GB 6.7.1 vs iPadOS GB 6.7.2',
        'images': out_imgs,
    }, indent=2) + '\n', encoding='utf-8')
    print(f'[ALL PASS] {tag}', flush=True)


if __name__ == '__main__':
    main()
