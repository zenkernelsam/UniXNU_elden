# Wave 29e Evidence: Wi-Fi ARM64 DSB/Write-Combine Barrier Fix + SoftKbd iPad Assistant Full Seal (2026-12-05)

## 1. Build & Static Gate Verification

- **Worktree**: `C:\Users\Cisco He\.codex\worktrees\elden-stage7-fast-present-outside\UniXNU_elden` (base HEAD `9c61f87`, branch `codex/stage7-fast-present-outside-20261201`)
- **Build Script**: `scripts/build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29e_wifi_dsb_kbd_ipad.py`
- **Signed Image**: `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave29e-wifi-dsb-kbd-ipad-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave29e-wifi-dsb-kbd-ipad.img`
- **Image SHA256**: `58aaf9f39c563a7fca91eadf7487e452c1744814352601385352d906ba4f1a37`
- **Session**: `9df766c450a85d55`
- **`boot_args`**: `563 B / 1023 B`
- **UEFI FD**: `22f6d1dd69372c45a249e88ad90619fe43819bd6ae1376a7ac42276c6f37ebc5` (immutable, verified)
- **ADT / TrustCache / GPUAddon**: reused untouched from Wave 28w (zero `/chosen/text-fixups` edit)
- **Host Unit Test**: `TestProfileReady` (`READY + HTT_DRAIN + OEM_SRNG`) **PASSED**
- **Static Gates**:
  - `ubc_subr.o` (`cab8176ee6a8d36a...`): `CS_TEXT_FIXUP_MAX=96`, `W29E_RULES=29` (`<= 30`, 0 cross-4K-page, 0 FP/SIMD, 0 new `__DATA,__mod_init_func`)
  - `Station.o` (`f25bb15716d04948...`): verified `dsb oshst`, `dmb oshld`, `dsb osh`, `*(volatile uint32_t *)at = v;` in ARM64 disassembly; 0 FP/SIMD, 0 new `__DATA,__mod_init_func`
  - `native.macho` (`8963784da036b82c7641631d3082bfe68f7775d09aa7df3e610dc33186051313`): 0 new `__mod_init_func`
  - Prelink: **30/30** original executables verified; entry `kernel.macho` (`3e1bd827f92c0625...`)
  - AVB: `floor=1738713600 / footer=0 / size=100,663,296 B / parent=3` PASS

## 2. Code Changes Summary

1. **Wi-Fi ARM64 DMA / Write-Combine Barriers (`drivers/EldenWifi/portable/station/StationOemEapolCritical.py`)**:
   - Replaced `dmb oshst` with `dsb oshst` in `WifiDp.h` `publishBarrier()` and `Station.cpp` `barrier_io_write()`.
   - Replaced byte-wise `dpdetail::put32()` in `WifiDp.h` with single aligned 32-bit `*(volatile uint32_t *)at = v;`.
   - Added `#if defined(__aarch64__) __asm__ volatile("dmb oshld" ::: "memory");` in both `dpdetail::load()` (`WifiDp.h`) and `cedetail::load()` (`WifiCe.h` via new `ce_header()`).
   - Added `#if defined(__aarch64__) __asm__ volatile("dsb osh" ::: "memory");` before `WBM2SW0` tail pointer update (`r.r2 + 4`) in `dpPoll()`.
   - Removed `txAge > 120` forced `dp.tx[bi].busy = false` reuse (replaced with non-destructive `TX_SLOT_AGED` logging at age 120) and added `TX_DESC_W01 busLo/hiRbmCookie` logging in `tx_diagnostic()`.
2. **Built-in `W29E_RULES` (`29 <= 30`, `CS_TEXT_FIXUP_MAX=96`)**:
   - Retained all 5 `BatteryUsageUI` rules (`28608`, `cef8`, `b5c8`, `24ca4`, `ad30`).
   - Retained `_GSEventIsHardwareKeyboardAttached=0` (`.21+0x6b145cc`), 12 core `UIKitCore` hardware-keyboard/minimization rules, and 3 Wave 29d `AssistantOnScreen` breaker rules (dropped `3e3ebf4`, `3b88cc8`, `374c538`).
   - Added 8 new `UIKitCore` (`.03`) rules: `3399b4c`, `3399be8`, `3e9df40`, `3b88f20`, `339bfa0`, `3e3c214`, `3e3c2e0`, `36cae00`.

## 3. 2/2 Live Cold-Boot Acceptance Results (`HA2A1PT2`)

- **Pre-Flash Gate**: `ro.boot.verifiedbootstate=green`, `93% / 4382 mV / 25.9°C`.
- **Delta Flash Speed**: Wave 29e flashed in **0.968s** (`8813` changed sectors, 4 writes, verified); Stock restored in **0.969s** (`8813` changed sectors, 4 writes, verified).

| Metric | Boot #1 (`20261205-131656.bin`) | Boot #2 (`20261205-132059.bin`) |
| --- | --- | --- |
| Raw Serial Log | `4,122,101 B` (`14,560` lines) | `4,119,785 B` (`14,534` lines) |
| UI RPC & GOP PNGs | 15/15 steps -> Fastboot; **8/8** PNG CRC32 PASS | 15/15 steps -> Fastboot; **8/8** PNG CRC32 PASS |
| Safety / Anti-Regression | `PANIC=0`, `SError=0`, `SMMU=0`, `ENOSPC=0` | `PANIC=0`, `SError=0`, `SMMU=0`, `ENOSPC=0` |
| Peripherals Guard | `audio_out=0`, `haptics=0/0`, `charger SET=0`, `valid=0xfff` | `audio_out=0`, `haptics=0/0`, `charger SET=0`, `valid=0xfff` |
| Touch-DMA 5 Assertions | `attach=0`, `stage=5`, `stop error=0`, `state=1e`, `AUHD=0` | `attach=0`, `stage=5`, `stop error=0`, `state=1e`, `AUHD=0` |
| Physical Buttons | `ELDEN_BUTTONS started spmi=v7.2 apids=896 pon=581 volup=610` | `ELDEN_BUTTONS started spmi=v7.2 apids=896 pon=581 volup=610` |
| GPU Present Max Spike | `10.87 ms` (`10874 us`) | `6.23 ms` (`6232 us`) |
| Bluetooth | `ELDEN_BT_HOST withdrawn guard=1 out=73 up=627 dropped=0`, `state On value 1`, `frame-6` `99.7%` white / `73px` green | `ELDEN_BT_HOST withdrawn guard=1 out=73 up=548 dropped=0`, `state On value 1`, `frame-6` `99.7%` white / `73px` green |
| Settings -> Battery | `BatteryUsageUI` 4/4 applied (`28608/b5c8/cef8/24ca4`), `frame-7` `99.5%` white / `78px` green | `BatteryUsageUI` 4/4 applied (`28608/b5c8/cef8/24ca4`), `frame-7` `99.5%` white / `78px` green |
| `text-fixup` Total & New 8 | `86` applied (`err=0`), **8/8** new rules hit | `86` applied (`err=0`), **8/8** new rules hit |
| Soft Keyboard (`frame-4.png`) | `y=60-90%` neutral keyboard = **0.0%** (exposed rainbow wallpaper), `y=90-100%` = `50.6%` (Shortcut Bar); `InputUI` `ELDEN_GPU_UC` = **0** | `y=60-90%` neutral keyboard = **0.0%** (exposed rainbow wallpaper), `y=90-100%` = `50.6%` (Shortcut Bar); `InputUI` `ELDEN_GPU_UC` = **0** |
| Wi-Fi (`TCL`/`WBM`/`EAPOL`) | `TX_DESC_W01=11de0000 00001500`, `TCL HP=8 TP=8`, `WBM HP=0 TP=0`, `WBM_SUM src=0`, `TX_SLOT_AGED bi=0 age=120 txF=1 txC=0`, `EAPOL=4/1`, `EN0_TX=0`, `stage=717 error=-4` (no freeze) | `TX_DESC_W01=11de0000 00001500`, `TCL HP=8 TP=8`, `WBM HP=0 TP=0`, `WBM_SUM src=0`, `TX_SLOT_AGED bi=0 age=120 txF=1 txC=0`, `EAPOL=4/1`, `EN0_TX=0`, `stage=717 error=-4` (no freeze) |

## 4. Key Falsifications & Next Targets

1. **Wi-Fi `WBM_SUM src=0` Falsification**: Upgrading barriers to `dsb oshst` / `dmb oshld` / `dsb osh` + single 32-bit aligned `put32()` + removing `txAge > 120` forced busy clear ran cleanly with zero freeze and confirmed `TX_DESC_W01 = 11de0000 00001500` (`rbm=5`, `cookie=1`) and `TCL HP=8 TP=8` (hardware consumed the TCL descriptor), yet `WBM2SW0` still produced `0` completions (`WBM HP=0 TP=0`, `WBM_SUM src=0`). This rules out Normal-NC WC reordering / doorbell overtaking as the cause of `WBM_SUM src=0`; the frame is dropped/stalled downstream of TCL fetch (TQM/FW/bank/peer-map/SMMU-IOVA path).
2. **Soft Keyboard Falsification**: All 8 new iPad `AssistantOnScreen` exit redirects and `+[UIKeyboard]` / `-[UIDevice _isHardwareKeyboardAvailable]` gates hit **8/8** in both boots (`86` total fixups, `err=0`), yet Spotlight `frame-4.png` still shows exposed wallpaper across `y=60%–90%` (`0.0%` keyboard pixels) with only the bottom Shortcut Bar (`y=90%–100%`) and `InputUI` never opening `ELDEN_GPU_UC`. The blocker is therefore inside `InputUI` / `UIKeyboardArbiter` / `RTIInputSystemService` remote scene hosting or keyboard bundle/layout loading rather than `UIKitCore` placement or hardware-keyboard flags.

## 5. Stock Android Green-Lock Restoration

- Delta-flashed `D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img` (`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`) in **0.969s**.
- Serial ADB verification (4/4 PASS):
  1. `sys.boot_completed` = `1`
  2. `ro.boot.verifiedbootstate` = `green`
  3. `dumpsys battery` = `89%`, `4330 mV`, `30.3°C` (USB charging)
  4. `input keyevent 223` (screen off)
- `_relay/LOCK.json` released to `IDLE_STOCK`.
