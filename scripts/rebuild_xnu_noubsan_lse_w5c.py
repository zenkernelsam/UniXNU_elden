#!/usr/bin/env python3
"""Rebuild the 904 non-segments UBSan-free clean-build XNU objects with -target-feature +lse (+crc +rdm? No, pure +lse!) across 32 WSL cores.
Isolated output dir: /root/elden-r86-work/gb6-p5-xnu-noubsan-lse
Only touches .c/.cpp/.m/.mm (skips .s/.S and *-segments* post-processed objects).
"""
import concurrent.futures
import json
import os
import pathlib
import subprocess
import sys
import time

OUT_DIR = pathlib.Path('/root/elden-r86-work/gb6-p5-xnu-noubsan-lse')
RESULTS = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/results.json')
CAPTURE = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/capture.json')
RECORDS_ROOT = pathlib.Path('/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records')
MAC_PREFIX = '/Users/ciscohe/Desktop/UniXNU_elden/research/'
FILELIST = pathlib.Path('/root/elden-r86-work/stage7-fullstack-h35-gb6-sprint-gb6w56-p4win-osh-ci/link.filelist')
LLVM_NM = '/root/llvm-20/bin/llvm-nm'
LLVM_OBJDUMP = '/root/llvm-20/bin/llvm-objdump'


def strip_ubsan_add_lse(cmd: list[str]) -> list[str]:
    out = []
    inserted = False
    for a in cmd:
        if a.startswith('-fsanitize') or a.startswith('-fno-sanitize'):
            continue
        out.append(a)
        if not inserted and a == '-target-cpu':
            inserted = False
    # Insert -target-feature +lse right before -o
    if '-o' in out:
        oi = out.index('-o')
        out = out[:oi] + ['-target-feature', '+lse', '-target-feature', '+crc'] + out[oi:]
    return out


def build_one(job):
    jid, out_name, cmd, cwd = job
    out_obj = OUT_DIR / out_name
    new_cmd = strip_ubsan_add_lse(cmd)
    o_idx = new_cmd.index('-o')
    new_cmd[o_idx + 1] = str(out_obj)
    while '-dependency-file' in new_cmd:
        di = new_cmd.index('-dependency-file')
        del new_cmd[di:di + 2]
    r = subprocess.run(new_cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        err = (r.stderr or r.stdout).decode('utf-8', 'replace')[-500:]
        return (out_name, False, f'rc={r.returncode}: {err}')
    nm = subprocess.run([LLVM_NM, '-u', str(out_obj)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    if 'ubsan_handle' in nm.stdout:
        return (out_name, False, 'ubsan_handle still referenced!')
    return (out_name, True, f'{out_obj.stat().st_size}B')


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    res = json.loads(RESULTS.read_text('utf-8'))
    cap_jobs = json.loads(CAPTURE.read_text('utf-8'))['jobs']
    fl = FILELIST.read_text('utf-8').splitlines()
    cb = [l for l in fl if '/clean-build-20261114/isolated/unified/xnu/build/objects/' in l and not l.endswith('/1005-attempt1.o')]
    jobs = []
    skipped = 0
    for l in cb:
        out_name = pathlib.Path(l).name
        if 'segments' in out_name:
            skipped += 1
            continue
        jid = out_name.split('-')[0]
        rec = res[jid]
        src = rec.get('source', '')
        if src.endswith('.s') or src.endswith('.S'):
            skipped += 1
            continue
        cmd = list(rec['command'])
        mac_dir = cap_jobs[int(jid)].get('directory', '')
        if mac_dir.startswith(MAC_PREFIX):
            cwd = str(RECORDS_ROOT / mac_dir[len(MAC_PREFIX):])
        else:
            cwd = '/root/elden-r86-work/clean-bt-kernel-linux2'
        if not pathlib.Path(cwd).is_dir():
            cwd = str(RECORDS_ROOT / 'cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT')
        jobs.append((jid, out_name, cmd, cwd))
    workers = min(32, max(4, os.cpu_count() or 8))
    print(f'[W5C-LSE] to_rebuild={len(jobs)} skipped={skipped} workers={workers}', flush=True)
    t0 = time.monotonic()
    ok = 0
    fail = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for i, (name, passed, info) in enumerate(ex.map(build_one, jobs), 1):
            if passed:
                ok += 1
            else:
                fail.append((name, info))
                if len(fail) <= 10:
                    print(f'[FAIL] {name}: {info}', flush=True)
            if i % 150 == 0 or i == len(jobs):
                print(f'[PROG] {i}/{len(jobs)} ok={ok} fail={len(fail)} elapsed={time.monotonic()-t0:.1f}s', flush=True)
    print(f'[DONE] ok={ok}/{len(jobs)} fail={len(fail)} elapsed={time.monotonic()-t0:.1f}s', flush=True)
    if fail:
        sys.exit(1)


if __name__ == '__main__':
    main()
