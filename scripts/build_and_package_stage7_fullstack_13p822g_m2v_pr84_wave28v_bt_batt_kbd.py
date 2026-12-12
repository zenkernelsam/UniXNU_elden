#!/usr/bin/env python3
"""
Wave 28v: Bluetooth AMFI cs=0x300 Fix + Settings Battery Verify + Kbd Plist Dump
================================================================================
Built directly on top of Wave 28u (which restored ELDEN_WCN + ELDEN_PCIE +
PerfPowerServices):
- Bluetooth AMFI Fix (EldenIconCpuCommon.inc):
  Wave 28u proved 2/2 on hardware that respawned /usr/sbin/bluetoothd hits
  c[8]p[1]m[5]e[5] (in-tc-with-constraint-category) with:
    mac=0 lt=1 cs=0x300 fs=apfs cd_err=0 cd_ok=1 msg_ok=1
  (ip_csflags is 0x300 = CS_HARD|CS_KILL without CS_SIGNED, while proc_getcdhash
  matches the exact 20-byte 21H461 bluetoothd CDHash fe7bc182...3564!).
  Accept (cs == 0x300 || (cs & CS_SIGNED)) with exact path + exact 20-byte CDHash
  so respawned bluetoothd runs cleanly after WcnPowerNative publishes BT MAC.
- Soft Keyboard Root-Cause Diagnostic (EldenWatchdogPolicy.inc):
  Dump printable ASCII key runs from .GlobalPreferences.plist and
  com.apple.UIKit.plist (read-only) so we can see exact persisted keyboard keys.

Safety invariants preserved: 0 FP/SIMD, 0 new __mod_init_func, Prelink 30/30,
UEFI FD 22f6d1dd..., AVB floor=1738713600 / footer=0 / parent=3, boot_args <= 1023 B.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
OBJDUMP = LLVM_BIN / "llvm-objdump"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(WORKTREE / "tools/device"),
    str(REPO / "tools/device"),
    str(WORKTREE / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    load_py_module,
    assert_zero_fp_simd_obj,
    verify_wave28j_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28s_ux_perf_kbd_pwr_wifi import (
    W28S_BUILTIN_BOOT_ARGS_STR,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28u_wifi_bt_batt_kbd import (
    WORK as WAVE28U_WORK,
    OUT_WIN as WAVE28U_OUT_WIN,
    IMG_NAME as WAVE28U_IMG_NAME,
    W28U_DISABLED_SERVICES,
    build_wave28u_watchdog_policy,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28v-bt-batt-kbd")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28v-bt-batt-kbd-20261205"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28v-bt-batt-kbd.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28v-bt-batt-kbd.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28v (BT+Batt+Kbd)"

BLUETOOTHD_OWNER_LAUNCH_V_C = r'''
extern int elden_reboot_in_progress(void) __attribute__((weak_import));
static int elden_bluetoothd_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)
{
    if(!p || !imgp || !imgp->ip_vp)return 0;
    char path[MAXPATHLEN];int length=sizeof(path);
    if(vn_getpath(imgp->ip_vp,path,&length) || strcmp(path,"/usr/sbin/bluetoothd"))return 0;
    if(elden_reboot_in_progress && elden_reboot_in_progress()){
        printf("ELDEN_BTD_OWNER_LAUNCH refused pid=%d reason=shutdown\n",proc_pid(p));
        return 0;
    }
    if(error!=EPERM || !reason || reason->osr_namespace!=OS_REASON_CODESIGNING ||
       reason->osr_code!=CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION)return 0;
    int lt=(imgp->ip_px_sa)?((struct _posix_spawnattr *)imgp->ip_px_sa)->psa_launch_type:-1;
    mount_t mount=vnode_mount(imgp->ip_vp);
    const char *fstype=(mount)?vfs_statfs(mount)->f_fstypename:"none";
    static const unsigned char expected[20]={0xfe,0x7b,0xc1,0x82,0x38,0x6a,0x27,0x66,0xc7,0x57,0x4f,0x8b,0x48,0x41,0x2f,0xf9,0xdf,0x11,0x35,0x64};
    unsigned char actual[20];
    int cd_err=proc_getcdhash(p,actual);
    int cd_ok=(!cd_err && !memcmp(actual,expected,sizeof(expected)));
    char *message=exit_reason_get_string_desc(reason);
    int msg_ok=(message && strnlen(message,1024)<1024 &&
        (strnstr(message,"c[8]p[1]m[5]e[5], (in-tc-with-constraint-category)",1024) ||
         strnstr(message,"c[8]p[1]m[1]e[6], (Constraint not matched)",1024)));
    unsigned csf=(unsigned)imgp->ip_csflags;
    if(!imgp->ip_mac_return && lt==1 && (csf==0x300u || (csf&CS_SIGNED)) &&
       mount && vnode_vtype(imgp->ip_vp)==VREG &&
       (!strcmp(fstype,"apfs") || !strcmp(fstype,"bindfs")) && cd_ok && msg_ok) {
        printf("ELDEN_BTD_OWNER_LAUNCH accepted pid=%d exact-cdhash=1 fs=%s cs=0x%x\n",
            proc_pid(p),fstype,csf);
        return 1;
    }
    printf("ELDEN_BTD_OWNER_LAUNCH diag pid=%d mac=%d lt=%d cs=0x%x fs=%s cd_err=%d cd_ok=%d msg_ok=%d\n",
        proc_pid(p),imgp->ip_mac_return,lt,csf,fstype,cd_err,cd_ok,msg_ok);
    return 0;
}
'''

KBD_KEY_DUMP_C = r'''
        for (int ki = 0; ki < 2; ki++) {
            const char *kp = (ki == 0)
                ? "/private/var/mobile/Library/Preferences/.GlobalPreferences.plist"
                : "/private/var/mobile/Library/Preferences/com.apple.UIKit.plist";
            const char *kn = (ki == 0) ? "global" : "uikit";
            size_t klen = strlen(kp) + 1;
            if (copyout(kp, scratch, klen) == 0) {
                struct open_args kop = {.path = scratch, .flags = O_RDONLY | O_NOFOLLOW, .mode = 0};
                int32_t kfd = -1;
                if (open(p, &kop, &kfd) == 0) {
                    static char kbuf[512];
                    static char kout[320];
                    struct read_args kra = {.fd = kfd, .cbuf = scratch + 0x200, .nbyte = 480};
                    user_ssize_t krd = 0;
                    if (read(p, &kra, &krd) == 0 && krd > 0) {
                        if (krd > 480) krd = 480;
                        if (copyin(scratch + 0x200, kbuf, (size_t)krd) == 0) {
                            size_t op = 0;
                            int in_run = 0;
                            for (user_ssize_t bi = 0; bi < krd && op + 2 < sizeof(kout); bi++) {
                                unsigned char ch = (unsigned char)kbuf[bi];
                                if (ch >= 0x20 && ch <= 0x7e) {
                                    kout[op++] = (char)ch;
                                    in_run = 1;
                                } else if (in_run) {
                                    kout[op++] = '|';
                                    in_run = 0;
                                }
                            }
                            kout[op] = '\0';
                            printf("ELDEN_KBD_KEYS %s bytes=%lld text=%s\n", kn, (long long)krd, kout);
                        }
                    }
                    struct close_args kcl = {.fd = kfd};
                    (void)sys_close(p, &kcl, &kres);
                }
            }
        }
'''


def main():
    print("=================================================================")
    print(" Wave 28v: Bluetooth AMFI cs=0x300 Fix + Battery + Kbd Keys Dump")
    print("=================================================================")
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    w28u_lcmd = json.loads((WAVE28U_WORK / "kernel/link-command.json").read_text())
    fl_idx = w28u_lcmd.index("-filelist")
    w28u_filelist_lines = Path(w28u_lcmd[fl_idx + 1]).read_text().splitlines()

    # 1. Rebuild kern_exec.o
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_text, _ = build_wave28u_watchdog_policy(
        wd_src.read_text(encoding="utf-8"), W28S_BUILTIN_BOOT_ARGS_STR
    )
    diag_anchor = '        printf("ELDEN_KBD_DIAG global=%d uikit=%d inputui=%d kbd=%d prefs=%d ti=%d\\n",\n            dex[0], dex[1], dex[2], dex[3], dex[4], dex[5]);'
    assert diag_anchor in wd_text
    wd_text = wd_text.replace(diag_anchor, diag_anchor + "\n" + KBD_KEY_DUMP_C, 1)
    wd_bytes, wd_n = guard_mod.patch(wd_text.encode("utf-8"))
    assert wd_n == 1
    wd_out = OUT / "EldenWatchdogPolicy.inc"
    wd_out.write_bytes(wd_bytes)

    orig_icon_inc = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu/kernel/EldenIconCpuCommon.inc").read_text(encoding="utf-8")
    anchor = "    if(elden_bt_owner_launch(p,imgp,error,reason))return 1;"
    fn_anchor = "static int elden_icon_cpu_owner_launch(proc_t p,struct image_params *imgp,int error,os_reason_t reason)\n{"
    assert orig_icon_inc.count(anchor) == 1 and fn_anchor in orig_icon_inc
    patched_icon_inc = orig_icon_inc.replace(
        fn_anchor, BLUETOOTHD_OWNER_LAUNCH_V_C + "\n" + fn_anchor, 1
    ).replace(
        anchor, anchor + "\n    if(elden_bluetoothd_owner_launch(p,imgp,error,reason))return 1;", 1
    )
    icon_out = OUT / "EldenIconCpuCommon.inc"
    icon_out.write_text(patched_icon_inc, encoding="utf-8")

    shutil.copy2(WAVE28U_WORK / "kernel/EldenWave30eUiPayload.h", OUT / "EldenWave30eUiPayload.h")

    ke_ov = json.loads((WAVE28U_WORK / "kernel/kern_exec.overlay.json").read_text())
    swapped_wd = swapped_ic = 0
    def patch_ke_ov(nodes):
        nonlocal swapped_wd, swapped_ic
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(wd_out)
                    swapped_wd += 1
                elif bn == "EldenIconCpuCommon.inc":
                    n["external-contents"] = str(icon_out)
                    swapped_ic += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ke_ov["roots"])
    assert swapped_wd >= 1 and swapped_ic >= 1
    ke_ov["fallthrough"] = True
    ke_ov_path = OUT / "kern_exec.overlay.json"
    ke_ov_path.write_text(json.dumps(ke_ov, indent=2) + "\n")

    ke_env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    ke_env.pop("SDKROOT", None)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_kern_exec_obj = OUT / "kern_exec.o"
    ke_cmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    ke_cmd[ke_cmd.index("-ivfsoverlay") + 1] = str(ke_ov_path)
    ke_cmd[ke_cmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = ke_cmd.index("-cc1") + 1
    ke_cmd = ke_cmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + ke_cmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = CLEAN_BT_BASE / "units/working/kern_exec"
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(ke_cmd, "compile-kern-exec-w28v", OUT, cwd=ke_cwd, env=ke_env)
    assert sections(new_kern_exec_obj).get("__DATA/__mod_init_func") == sections(WAVE28U_WORK / "kernel/kern_exec.o").get("__DATA/__mod_init_func")
    assert_zero_fp_simd_obj(new_kern_exec_obj, "kern_exec.o")
    check_zero_fp_simd_diff(WAVE28U_WORK / "kernel/kern_exec.o", new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (b"ELDEN_KBD_KEYS %s bytes=%lld text=%s", b"ELDEN_BTD_OWNER_LAUNCH accepted"):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] Step 1 kern_exec.o rebuilt (BT AMFI cs=0x300 fix + Kbd keys dump, 0 FP/SIMD): {new_ke_sha[:16]}...")

    # 2. Relink native.macho -> kernel.macho (Prelink 30/30) -> entry/kernel.macho
    new_filelist_lines = [
        str(new_kern_exec_obj) if l.endswith("/kern_exec.o") else l
        for l in w28u_filelist_lines
    ]
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w28u_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w28v", OUT, OUT)

    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    assert mod_init_size(OUT / "native.macho") == mod_init_size(WAVE28U_WORK / "kernel/native.macho")
    w28v_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] Step 2 native.macho linked & verified (0 new mod_init): {w28v_native_sha}")

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, PRELINK_TOOL / "emit_prelink.py",
        "--kernel", OUT / "native.macho",
        "--prelinked", ORIG_KC,
        "--slide=" + str(orig_meta["slide"]),
        "--output", OUT / "kernel.macho",
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w28v", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    assert verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"]) == 30

    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", ENTRY,
        "--clang", str(CLANG),
    ], "entry-transform-w28v", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {ek_sha[:16]}...")

    # 3. Package FAT16 80 MiB + AVB sign
    w28u_img = WAVE28U_OUT_WIN / WAVE28U_IMG_NAME
    w28u_raw = w28u_img.read_bytes()
    w28u_ksz = struct.unpack_from("<I", w28u_raw, 8)[0]
    w28u_decomp = gzip.decompress(w28u_raw[4096:4096 + w28u_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28u_fat = Fat(w28u_decomp[len(shim) + len(uefi_bytes):])
    trust_bytes = w28u_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    adt_bytes = w28u_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    gpuaddon_bytes = w28u_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    verify_wave28j_adt(adt_bytes, adt_bytes, "reused ADT")

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    assert metadata(stock_vbmeta)["chains"]["boot"][0] == 3

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w28 = set(TRIM_FLAGS) | {"elden-battery-current"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w28]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023
    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )
    loader_bytes = loader_path.read_bytes()
    data_bytes = data_path.read_bytes()
    identity = (
        ek_bytes + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_img = build_fat16_80m({
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_bytes,
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    })
    compressed = gzip.compress(shim + uefi_bytes + fat_img, mtime=0)
    spec = json.loads((PROFILE / "android-header.json").read_text())
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / IMG_NAME
    signed.write_bytes(boot)
    cmd = [
        sys.executable, str(avbtool), "add_hash_footer",
        "--image", str(signed), "--partition_name", "boot", "--partition_size", "100663296",
        "--algorithm", "SHA256_RSA4096", "--key", str(key_path),
        "--rollback_index", "1738713600", "--salt", meta_avb["hashes"]["boot"][1].hex(),
    ]
    for k, v in meta_avb["props"].items():
        cmd += ["--prop", f"{k}:{v}"]
    subprocess.run(cmd, check=True)

    win_img = OUT_WIN / IMG_NAME
    shutil.copyfile(signed, win_img)
    checked = check_image(win_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    out_sha = sha_file(win_img)

    audit = {
        "wave": "wave28v-bt-batt-kbd",
        "title": TITLE,
        "session": session,
        "image_path_win": str(win_img),
        "image_sha256": out_sha,
        "boot_args_bytes": boot_args_bytes,
        "kern_exec_sha256": new_ke_sha,
        "native_macho_sha256": w28v_native_sha,
        "kernel_macho_sha256": ek_sha,
        "disabled_services_count": len(W28U_DISABLED_SERVICES),
        "disabled_services": W28U_DISABLED_SERVICES,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 28v image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B")


if __name__ == "__main__":
    main()
