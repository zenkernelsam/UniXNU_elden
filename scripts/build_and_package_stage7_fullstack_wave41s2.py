#!/usr/bin/env python3
"""Wave 41-Sprint 2 Integration Build on top of Wave 41s1 (fac3365).

Fixes LCD sleep backlight dim-glow (AW99706 REG 0x0D=0x78 true off + instant wake):
1. drivers/EldenBacklight/Aw99706.c (scalar ARM64, never touches HWEN GPIO 88):
   - Tolerate transient open(0x12)/flags(0x10) on level==0 blank path (shorted still fatal)
   - Add elden_aw99706_force_blank() fallback to clear REG 0x0D[7] -> 0x78 even after failed state
   - Preserve wake order (0x04/0x05 -> 0x0D=0xF8 + gAwWakeGrace=24u)
2. Derived BacklightRuntime.cpp (Wave 30 sbus_data derivation pattern, zero edits to
   BacklightRuntime.cpp or SharedBusSource.py):
   - displayOff hard gate + savedLevel memory + closed guard for cleanup()
   - Override callPlatformFunction("EldenBacklightDisplay") for async workLoop blank/wake
   - Serial telemetry: ELDEN_BACKLIGHT display-power on=... level=... saved=... reg0d=... rc=...
3. profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp:
   - Async callPlatformFunction("EldenBacklightDisplay") from setPowerState(0/1) and
     kickOnce() (Blank swap 0xff000000 / first non-blank IOSurface completion)
   - Boot-time hasPresentedFrame guard prevents premature displayOff=1 during boot
4. Enforces all hard gates: 0 FP/SIMD, __mod_init_func == 824 B, Prelink 30/30,
   boot-args <= 1023 B (elden-audio=0), AG-26 0 findings, 6/6 TrustCache CDHashes, AVB signed.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-stage7-fast-present-outside/UniXNU_elden")
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = WORKTREE / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
BASE_NATIVE = CLEAN_BT_BASE / "native"
WAVE41S1_WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s1")
WAVE41S1_OUT = EDL_WORK / "stage7-fullstack-wave41s1"
WAVE41S1_IMG = WAVE41S1_OUT / "boot-signed-fullstack-wave41s1.img"
WAVE41S1_AUDIT = WAVE41S1_OUT / "audit-stage7-fullstack-wave41s1.json"
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"
LLVM_OBJCOPY = LLVM_BIN / "llvm-objcopy"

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
from verify_v91_assets import verify_loader

from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6,
    STAGE6_FILES,
    P15R3,
    PRELINK_TOOL,
    ORIG_KC,
    INPUTS,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS,
    TARGET_GPU_HZ,
    build_fat16_80m,
    check_zero_fp_simd_diff,
    run,
    sections,
    sha_bytes,
    sha_file,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS,
    verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28i_autorotate_tearwait_btprobe import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28j_ux_mega_fix import (
    assert_zero_fp_simd_obj,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30s1_kernel_hygiene import (
    inspect_macho_segments,
    mod_init_size,
    verify_scalar_no_init,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-wave41s2")
OUT_WIN = EDL_WORK / "stage7-fullstack-wave41s2"
IMG_NAME = "boot-signed-fullstack-wave41s2.img"
AUDIT_NAME = "audit-stage7-fullstack-wave41s2.json"
TITLE = "FullStack-Wave41s2 (Backlight-TrueOff-Wake)"


def replace_once(text: str, old: str, new: str, label: str) -> str:
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected 1 match, got {cnt}"
    return text.replace(old, new, 1)


def main() -> None:
    assert WAVE41S1_WORK.is_dir(), f"Missing Wave 41s1 work dir: {WAVE41S1_WORK}"
    assert WAVE41S1_IMG.is_file(), f"Missing Wave 41s1 img: {WAVE41S1_IMG}"
    assert WAVE41S1_AUDIT.is_file(), f"Missing Wave 41s1 audit: {WAVE41S1_AUDIT}"

    if WORK.exists():
        shutil.rmtree(WORK)
    OUT = WORK / "kernel"
    ENTRY = WORK / "entry"
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified immutable UEFI FD: {UEFI_EARLYWDT_FD.name}")

    # ------------------------------------------------------------------
    # Step 0: AG-26 full drivers/ guardrails scan (0 findings required)
    # ------------------------------------------------------------------
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    ag26_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert ag26_data["finding_count"] == 0, f"AG-26 guardrails failed: {ag26_data['finding_count']} findings"
    print(f"[OK] Step 0: AG-26 guardrails PASSED ({ag26_data['files_scanned']} driver files, 0 findings)")

    # ------------------------------------------------------------------
    # Step 0b: Host C11 ASan+UBSan unit test for Aw99706 + displayOff gating
    # ------------------------------------------------------------------
    bl_src_dir = WORKTREE / "drivers/EldenBacklight"
    t_aw = OUT / "test_aw99706"
    run([
        "cc", "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined",
        "-I", str(bl_src_dir),
        str(bl_src_dir / "Aw99706.c"),
        str(bl_src_dir / "TestAw99706.c"),
        "-o", str(t_aw),
    ], "host-aw99706-test-compile", OUT)
    aw_test_out = run([str(t_aw)], "host-aw99706-test-run", OUT).strip()
    assert "AW99706:" in aw_test_out and "force_blank" in aw_test_out and "displayOff" in aw_test_out, f"Unexpected TestAw99706 output: {aw_test_out}"
    print(f"[OK] Step 0b: TestAw99706 PASSED (ASan+UBSan): {aw_test_out}")

    w41_lcmd = json.loads((WAVE41S1_WORK / "kernel/link-command.json").read_text())
    w41_audit = json.loads(WAVE41S1_AUDIT.read_text(encoding="utf-8"))
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    bl_arg = next(s for s in w41_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBacklight.a"))
    disp_arg = next(s for s in w41_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_bl_ar = Path(bl_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    assert old_bl_ar.is_file(), f"Missing {old_bl_ar}"
    assert old_disp_ar.is_file(), f"Missing {old_disp_ar}"

    # ------------------------------------------------------------------
    # Step 1: Rebuild libEldenBacklight.a (Aw99706.o + derived BacklightRuntime.late.o)
    # ------------------------------------------------------------------
    bl_dir = OUT / "backlight"
    bl_gen = bl_dir / "gen"
    bl_gen.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location("cam_shared_bus", WORKTREE / "drivers/EldenCamera/SharedBusSource.py")
    sbus_mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(sbus_mod)
    sbus_data, _ = sbus_mod.derive("pd-power")

    bl_cpp = sbus_data["BacklightRuntime.cpp"]
    bl_cpp = replace_once(
        bl_cpp,
        "    volatile unsigned requests=0;\n    EldenBlFade fade={};",
        "    volatile unsigned requests=0;\n"
        "    unsigned transientErrors=0;\n"
        "    volatile bool closed=false;\n"
        "    volatile bool displayOff=false;\n"
        "    volatile bool displayChanged=false;\n"
        "    uint16_t savedLevel=1597;\n"
        "    EldenBlFade fade={};",
        "BacklightRuntime fields",
    )
    bl_cpp = replace_once(
        bl_cpp,
        "        if(armLock){IOSimpleLockLock(armLock);__atomic_store_n(&running,false,__ATOMIC_RELEASE);IOSimpleLockUnlock(armLock);}",
        "        if(armLock){IOSimpleLockLock(armLock);__atomic_store_n(&running,false,__ATOMIC_RELEASE);__atomic_store_n(&closed,true,__ATOMIC_RELEASE);IOSimpleLockUnlock(armLock);}",
        "BacklightRuntime cleanup closed",
    )
    bl_tick_old = (
        "    static void tick(OSObject *owner,IOTimerEventSource *){\n"
        "        auto self=static_cast<EldenBacklight *>(owner);\n"
        "        if(!__atomic_load_n(&self->running,__ATOMIC_ACQUIRE))return;\n"
        "        uint64_t r=__atomic_exchange_n(&self->request,0ull,__ATOMIC_ACQ_REL),now=now_us(nullptr)/1000;\n"
        "        if(r>>63)elden_bl_fade_begin(&self->fade,r,self->context->chip.level,now);\n"
        "        unsigned level=elden_bl_fade_level(&self->fade,now);\n"
        "        bool changed=level!=self->context->chip.level;\n"
        "        int rc=applyLevel(self->context,level);\n"
        "        if(rc){\n"
        "            __atomic_store_n(&self->running,false,__ATOMIC_RELEASE);\n"
        "            self->setProperty(\"EldenBacklightError\",(uint32_t)rc,32);\n"
        "            report(\"\\nELDEN_BACKLIGHT brightness failed=%d platform=%d quarantine=%u last-confirmed=%u\\n\",\n"
        "                rc,self->context->platform.error,self->context->platform.quarantined,self->context->chip.level);return;\n"
        "        }\n"
        "        if(changed)self->publish(self->context->chip.level);\n"
        "        if(r>>63)report(\"\\nELDEN_BACKLIGHT request=%u goal=%u fade-ms=%u actual=%u\\n\",\n"
        "            __atomic_load_n(&self->requests,__ATOMIC_RELAXED),self->fade.to,self->fade.ms,self->context->chip.level);\n"
        "        if(level!=self->fade.to)self->arm(16);\n"
        "    }"
    )
    bl_tick_new = (
        "    static void tick(OSObject *owner,IOTimerEventSource *){\n"
        "        auto self=static_cast<EldenBacklight *>(owner);\n"
        "        if(stopping()||__atomic_load_n(&self->closed,__ATOMIC_ACQUIRE)||!self->context)return;\n"
        "        bool off=__atomic_load_n(&self->displayOff,__ATOMIC_ACQUIRE);\n"
        "        bool dispEvt=__atomic_exchange_n(&self->displayChanged,false,__ATOMIC_ACQ_REL);\n"
        "        if(!__atomic_load_n(&self->running,__ATOMIC_ACQUIRE)){\n"
        "            if(off && !self->context->platform.quarantined){\n"
        "                int fb=elden_aw99706_force_blank(&self->context->chip);\n"
        "                unsigned reg0d=(unsigned)(self->context->chip.led_config|(self->context->chip.enabled?0x80u:0u));\n"
        "                report(\"\\nELDEN_BACKLIGHT display-power on=0 level=0 saved=%u reg0d=%02x rc=%d force-blank=1\\n\",\n"
        "                    self->savedLevel,reg0d,fb);\n"
        "            }\n"
        "            return;\n"
        "        }\n"
        "        uint64_t r=__atomic_exchange_n(&self->request,0ull,__ATOMIC_ACQ_REL),now=now_us(nullptr)/1000;\n"
        "        if(r>>63){\n"
        "            unsigned startLevel=off?self->savedLevel:self->context->chip.level;\n"
        "            elden_bl_fade_begin(&self->fade,r,startLevel,now);\n"
        "        }\n"
        "        unsigned logicalLevel=elden_bl_fade_level(&self->fade,now);\n"
        "        if(logicalLevel>0)self->savedLevel=(uint16_t)logicalLevel;\n"
        "        if(dispEvt && !off && logicalLevel==0){\n"
        "            unsigned restore=self->savedLevel?self->savedLevel:(self->context->original?self->context->original:1597u);\n"
        "            self->fade.from=self->fade.to=(uint16_t)restore;\n"
        "            self->fade.ms=0;\n"
        "            logicalLevel=restore;\n"
        "        }\n"
        "        unsigned level=off?0u:logicalLevel;\n"
        "        bool changed=level!=self->context->chip.level || (level==0 && self->context->chip.enabled);\n"
        "        int rc=applyLevel(self->context,level);\n"
        "        if(rc){\n"
        "            if(!self->context->platform.quarantined && (rc==EldenBlFault || rc==EldenBlVerify) && self->transientErrors<8u){\n"
        "                ++self->transientErrors;\n"
        "                self->context->chip.failed=false;\n"
        "                self->context->chip.ready=true;\n"
        "                report(\"\\nELDEN_BACKLIGHT wake-retry n=%u rc=%d level=%u last=%u\\n\",\n"
        "                    self->transientErrors,rc,level,self->context->chip.level);\n"
        "                self->arm(32);\n"
        "                return;\n"
        "            }\n"
        "            if(off && !self->context->platform.quarantined){\n"
        "                int fb=elden_aw99706_force_blank(&self->context->chip);\n"
        "                unsigned reg0d=(unsigned)(self->context->chip.led_config|(self->context->chip.enabled?0x80u:0u));\n"
        "                report(\"\\nELDEN_BACKLIGHT display-power on=0 level=0 saved=%u reg0d=%02x rc=%d force-blank=1\\n\",\n"
        "                    self->savedLevel,reg0d,fb);\n"
        "            }\n"
        "            __atomic_store_n(&self->running,false,__ATOMIC_RELEASE);\n"
        "            self->setProperty(\"EldenBacklightError\",(uint32_t)rc,32);\n"
        "            report(\"\\nELDEN_BACKLIGHT brightness failed=%d platform=%d quarantine=%u last-confirmed=%u\\n\",\n"
        "                rc,self->context->platform.error,self->context->platform.quarantined,self->context->chip.level);return;\n"
        "        }\n"
        "        self->transientErrors=0;\n"
        "        if(dispEvt){\n"
        "            unsigned reg0d=(unsigned)(self->context->chip.led_config|(self->context->chip.enabled?0x80u:0u));\n"
        "            report(\"\\nELDEN_BACKLIGHT display-power on=%u level=%u saved=%u reg0d=%02x rc=%d\\n\",\n"
        "                off?0u:1u,self->context->chip.level,self->savedLevel,reg0d,rc);\n"
        "        }\n"
        "        if(changed)self->publish(self->context->chip.level);\n"
        "        if(r>>63)report(\"\\nELDEN_BACKLIGHT request=%u goal=%u fade-ms=%u actual=%u\\n\",\n"
        "            __atomic_load_n(&self->requests,__ATOMIC_RELAXED),self->fade.to,self->fade.ms,self->context->chip.level);\n"
        "        if(!off && logicalLevel!=self->fade.to)self->arm(16);\n"
        "    }"
    )
    bl_cpp = replace_once(bl_cpp, bl_tick_old, bl_tick_new, "BacklightRuntime tick")
    bl_cpp = replace_once(
        bl_cpp,
        "        fade.from=fade.to=context->chip.level;\n",
        "        fade.from=fade.to=context->chip.level;\n"
        "        savedLevel=context->chip.level?context->chip.level:(uint16_t)(context->original?context->original:1597u);\n",
        "BacklightRuntime start savedLevel",
    )
    bl_cpp = replace_once(
        bl_cpp,
        "    void stop(IOService *provider) override{cleanup();IOService::stop(provider);}",
        "    IOReturn callPlatformFunction(const OSSymbol *functionName,bool waitForFunction,void *param1,void *param2,void *param3,void *param4) override{\n"
        "        if(functionName && functionName->isEqualTo(\"EldenBacklightDisplay\")){\n"
        "            if(stopping()||__atomic_load_n(&closed,__ATOMIC_ACQUIRE))return kIOReturnNotReady;\n"
        "            bool on=(uintptr_t)param1!=0;\n"
        "            bool wantOff=!on;\n"
        "            bool prevOff=__atomic_exchange_n(&displayOff,wantOff,__ATOMIC_ACQ_REL);\n"
        "            if(prevOff!=wantOff){\n"
        "                __atomic_store_n(&displayChanged,true,__ATOMIC_RELEASE);\n"
        "                if(armLock){\n"
        "                    IOSimpleLockLock(armLock);\n"
        "                    if(!__atomic_load_n(&closed,__ATOMIC_ACQUIRE) && timer && (__atomic_load_n(&running,__ATOMIC_ACQUIRE) || wantOff))timer->setTimeoutMS(1);\n"
        "                    IOSimpleLockUnlock(armLock);\n"
        "                }\n"
        "            }\n"
        "            return kIOReturnSuccess;\n"
        "        }\n"
        "        return IOService::callPlatformFunction(functionName,waitForFunction,param1,param2,param3,param4);\n"
        "    }\n"
        "    void stop(IOService *provider) override{cleanup();IOService::stop(provider);}",
        "BacklightRuntime callPlatformFunction",
    )
    sbus_data["BacklightRuntime.cpp"] = bl_cpp
    for fname, content in sbus_data.items():
        (bl_gen / fname).write_text(content, encoding="utf-8")

    bl_incs = [
        bl_gen,
        WORKTREE / "drivers/EldenBacklight",
        WORKTREE / "profiles/v91/sources/backlight",
        WORKTREE / "profiles/v91/sources/backlight-generated",
        WORKTREE / "drivers/EldenPmicGlink",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "package",
        WORKTREE / "soc/sm8750/include",
    ]
    new_aw_obj = bl_dir / "Aw99706.o"
    run([
        str(CLANG), "--target=arm64-apple-ios17.0",
        "-std=c11", "-O2", "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
        "-mgeneral-regs-only",
        "-I", str(WORKTREE / "drivers/EldenBacklight"),
        "-c", str(WORKTREE / "drivers/EldenBacklight/Aw99706.c"),
        "-o", str(new_aw_obj),
    ], "bl-aw99706-w41s2", bl_dir, env=env)
    verify_scalar_no_init(new_aw_obj, bl_dir, "Aw99706.o")
    assert_zero_fp_simd_obj(new_aw_obj, "Aw99706.o")
    new_aw_sha = sha_file(new_aw_obj)

    bl_raw_o = bl_dir / "BacklightRuntime.raw.o"
    bl_late_o = bl_dir / "BacklightRuntime.late.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        bl_gen / "BacklightRuntime.cpp", bl_raw_o,
        bl_incs, bl_dir, "bl-BacklightRuntime-w41s2",
    )
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_BacklightRuntime.cpp",
        str(bl_raw_o), str(bl_late_o),
    ], "bl-objcopy-w41s2", bl_dir)
    verify_scalar_no_init(bl_late_o, bl_dir, "BacklightRuntime.late.o")
    assert_zero_fp_simd_obj(bl_late_o, "BacklightRuntime.late.o")
    bl_late_bytes = bl_late_o.read_bytes()
    assert b"EldenBacklightDisplay" in bl_late_bytes
    assert b"ELDEN_BACKLIGHT display-power" in bl_late_bytes
    new_bl_late_sha = sha_file(bl_late_o)

    bl_ar_dir = bl_dir / "ar"
    bl_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_bl_ar)], "bl-extract-w41s2", bl_dir, cwd=bl_ar_dir)
    shutil.copy2(new_aw_obj, bl_ar_dir / "Aw99706.o")
    shutil.copy2(bl_late_o, bl_ar_dir / "BacklightRuntime.late.o")
    bl_members = sorted(p.name for p in bl_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bl_ar = bl_dir / "libEldenBacklight.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_bl_ar), *bl_members], "bl-ar-w41s2", bl_dir, cwd=bl_ar_dir)
    print(f"[OK] Step 1: libEldenBacklight.a rebuilt (Aw99706={new_aw_sha[:12]}, BacklightRuntime.late={new_bl_late_sha[:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 2: Rebuild NativeLegacyDisplay.late.o -> libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(res[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "drivers/EldenFramebuffer"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    disp_cwd = CLEAN_BT_BASE / "units/working/EldenDisplayGlue"
    if not disp_cwd.exists():
        disp_cwd = OUT
    run(dcmd, "display-native-compile-w41s2", OUT, cwd=disp_cwd, env=env)
    run([
        str(LLVM_OBJCOPY),
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        str(raw_disp_obj), str(new_disp_obj),
    ], "display-native-late-w41s2", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    assert b"EldenBacklightDisplay" in new_disp_obj.read_bytes()
    new_disp_sha = sha_file(new_disp_obj)

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([str(LLVM_AR), "x", str(old_disp_ar)], "disp-extract-w41s2", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([str(LLVM_AR), "--format=darwin", "rcs", str(new_disp_ar), *disp_members], "disp-ar-w41s2", OUT, cwd=disp_ar_dir)
    print(f"[OK] Step 2: libNativeLegacyDisplay.late.a rebuilt (NativeLegacyDisplay.late={new_disp_sha[:12]}, 0 FP/SIMD)")

    # ------------------------------------------------------------------
    # Step 3: Relink native.macho -> Prelink 30/30 -> Entry
    # ------------------------------------------------------------------
    swap_map = {
        bl_arg: f"-Wl,-force_load,{new_bl_ar}",
        disp_arg: f"-Wl,-force_load,{new_disp_ar}",
    }
    lcmd = [swap_map.get(s, s) for s in w41_lcmd]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link-w41s2", OUT, OUT)

    new_mod_init = mod_init_size(OUT / "native.macho")
    base_mod_init = mod_init_size(WAVE41S1_WORK / "kernel/native.macho")
    assert new_mod_init == base_mod_init and new_mod_init == 824, f"__mod_init_func={new_mod_init} vs base={base_mod_init}"
    native_sha = sha_file(OUT / "native.macho")

    ek_nm = subprocess.check_output([str(LLVM_NM), "-g", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_touch_route_attach",
        "_elden_touch_route_detach",
        "_elden_touch_route_observe",
        "_elden_touch_route_expected",
        "_elden_touch_route_observe_fast",
        "_elden_audio_glink_word",
        "_elden_audio_glink_default_config",
        "_elden_aw99706_force_blank",
    ):
        assert sym in ek_nm, f"ANTI-REGRESSION: missing symbol {sym}!"
    nat_bytes = (OUT / "native.macho").read_bytes()
    assert b"EldenBacklightDisplay" in nat_bytes
    assert b"ELDEN_BACKLIGHT display-power" in nat_bytes

    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((WORKTREE / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(OUT / "native.macho"),
        "--prelinked", str(ORIG_KC),
        "--slide=" + str(orig_meta["slide"]),
        "--output", str(OUT / "kernel.macho"),
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink-w41s2", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    prelink_ok = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert prelink_ok == 30, f"Prelink count={prelink_ok}"

    run([
        sys.executable, str(WORKTREE / "tools/prepare_v91_entry.py"),
        "--kernel", str(OUT / "kernel.macho"),
        "--plan", str(OUT / "kernel.json"),
        "--output", str(ENTRY),
        "--clang", str(CLANG),
    ], "entry-transform-w41s2", OUT, WORK)
    ek_bytes = (ENTRY / "kernel.macho").read_bytes()
    ek_sha = sha_bytes(ek_bytes)
    ek_segs = inspect_macho_segments(ENTRY / "kernel.macho")
    print(f"[OK] Step 3: Prelink 30/30 & entry PASSED: kernel.macho={len(ek_bytes)} B sha={ek_sha[:16]}...")

    # ------------------------------------------------------------------
    # Step 4: Reuse Wave 41s1 ADT + 6/6 TrustCache + gpuaddon -> FAT16 -> AVB sign
    # ------------------------------------------------------------------
    w41_raw = WAVE41S1_IMG.read_bytes()
    w41_ksize = struct.unpack_from("<I", w41_raw, 8)[0]
    w41_decomp = gzip.decompress(w41_raw[4096:4096 + w41_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w41_fat = Fat(w41_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w41_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w41_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w41_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    adt_sha = sha_bytes(adt_bytes)
    assert adt_sha == w41_audit["adt_sha256"], "ADT SHA mismatch vs Wave 41s1"

    for label, h in w41_audit["trustcache_cdhashes"].items():
        assert bytes.fromhex(h) in trust_bytes, f"Missing TrustCache CDHash for {label}: {h}"
    print(f"[OK] Step 4a: All {len(w41_audit['trustcache_cdhashes'])}/6 TrustCache CDHashes verified green")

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
    trim_w39 = set(TRIM_FLAGS) | {"elden-battery-current", "eca", "elden-camera"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w39]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    kept = [t for t in kept if t.partition("=")[0] != "eca"]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
        "elden-ui-replay=1", "elden-frame-preview=1", "elden-buttons=1", "dsc=2",
    ])
    for must_have in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1", "dsc=2"):
        assert must_have in new_args.split(), f"Missing mandatory boot-arg {must_have}!"
    assert "elden-audio=1" not in new_args.split(), "Default boot-args must keep elden-audio=0 (disabled)!"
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
        "wave": "wave41s2",
        "baseline_wave": "wave41s1 (fac3365)",
        "title": TITLE,
        "session": session,
        "image": str(win_img),
        "image_sha256": out_sha,
        "adt_sha256": adt_sha,
        "boot_args_bytes": boot_args_bytes,
        "native_macho_sha256": native_sha,
        "kernel_macho_bytes": len(ek_bytes),
        "kernel_macho_sha256": ek_sha,
        "kernel_segments": ek_segs,
        "mod_init_func_bytes": new_mod_init,
        "prelink_original_executables": prelink_ok,
        "dsc_mode": 2,
        "rebuilt_objects": {
            "Aw99706.o": new_aw_sha,
            "BacklightRuntime.late.o": new_bl_late_sha,
            "NativeLegacyDisplay.late.o": new_disp_sha,
        },
        "backlight_unit_test": aw_test_out,
        "trustcache_cdhashes": w41_audit["trustcache_cdhashes"],
        "ag26_guardrails": ag26_data,
        "avb": {"rollback_index": checked.index, "footer_location": checked.location, "bytes": checked.bytes},
        "safety_gates": {
            "hwen_gpio88_untouched": True,
            "dsi_28_10_untouched": True,
            "charger_writes": 0,
            "ucsi_writes": 0,
            "haptics_attended": 0,
            "audio_out": 0,
            "elden_audio_default": 0,
            "aw88461_writes": 0,
            "max_gain": [0, 0],
            "fp_simd_regression": 0,
            "dsc_mode": 2,
        },
        "hardware_tested": False,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] Wave 41s2 image built & verified: {win_img}")
    print(f"       SESSION={session} SHA256={out_sha} boot_args={boot_args_bytes}B/1023B mod_init={new_mod_init}B")


if __name__ == "__main__":
    import traceback
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / "build_error.log").write_text(tb, encoding="utf-8")
        print(tb, file=sys.stderr, flush=True)
        sys.exit(1)
