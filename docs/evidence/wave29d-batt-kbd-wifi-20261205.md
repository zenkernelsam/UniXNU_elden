# Wave 29d Hardware Acceptance Evidence (`2026-12-05`)

## Build & Static Gates
- **Base HEAD**: `41e4a2d` (`codex/stage7-fast-present-outside-20261201`)
- **Build Script**: `scripts/build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave29d_batt_kbd_wifi.py`
- **Image**: `D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave29d-batt-kbd-wifi-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave29d-batt-kbd-wifi.img`
- **Image SHA256**: `692d880e39a6a7f67debfcb9f581a16aebc09cfd92c906737cb62bda8beb68af`
- **Session**: `200f6644fa5dce48`
- **boot_args**: `563 B / 1023 B` (includes `elden-buttons=1`, `elden-ui-replay=1`, `elden-frame-preview=1`, `elden-early-wdt=1`, `elden-tear-wait=1`, `sh=600`, `ebl=6`, `m2v-lazy-staging=0`)
- **Rebuilt Objects (0 FP/SIMD, 0 new `__DATA,__mod_init_func`)**:
  - `ubc_subr.o`: `82b95fd8afcac444...` (`CS_TEXT_FIXUP_MAX=96`, 24 built-in `W29D_RULES`, all verified no 4K page crossing)
  - `Station.o` (`libEldenPcie.a`): `032b81166a1342bd...` (`TestProfileReady` READY+HTT_DRAIN+OEM_SRNG PASS; weakened 21 syms)
  - `native.macho`: `86fca19f5e948fce67d6c53ccc135d0fe73be481a44612ab41ced0b34c2149d3`
  - **Prelink**: `30/30` original executables verified; `kernel.macho` entry transform `db01a6ffd1a2386b...`
  - **Untouched Immutable Assets**: UEFI FD `22f6d1dd...`, Wave 28w ADT (zero `/chosen/text-fixups` modification), TrustCache, GPUAddon, `EldenNvtDmaRoute.o`.
  - **AVB Signature**: `floor=1738713600`, `footer_location=0`, `parent=3`, `100,663,296 B`.

## 2/2 Cold-Boot Hardware Acceptance (`HA2A1PT2`)
- **Flash Method**: `flash_verified_boot.py` 4KB sector delta flash (`8813 changed / 8865 sent sectors`, `0.97s` write + full readback verify).
- **Sequence**: 15-step standard RPC (`Unlock -> Spotlight -> Home -> Settings -> Bluetooth (5500,8250) -> Battery (5500,25150) -> Wi-Fi (5500,7100) -> fastboot`).

| Metric | Boot #1 (`20261205-122907.bin`) | Boot #2 (`20261205-123251.bin`) | Verdict |
| --- | --- | --- | --- |
| Serial Size / Frames CRC32 | `4,118,513 B` / `8/8` verified | `4,117,832 B` / `8/8` verified | **PASS (2/2)** |
| `text-fixup` Applied / Errors | `80` / `0` | `80` / `0` | **PASS (2/2)** |
| **Settings ??Battery** (`frame-7.png`) | **OPENED CLEANLY** (`Battery Percentage` ON, `Low Power Mode`, `Battery Health`) | **OPENED CLEANLY** (`Battery Percentage` ON, `Low Power Mode`, `Battery Health`) | **PASS (2/2 BREAKTHROUGH)** |
| `BatteryUsageUI` Fixups Applied | `0x28608`, `0xb5c8`, `0xcef8`, `0x24ca4` (4/4 hit) | `0x28608`, `0xb5c8`, `0xcef8`, `0x24ca4` (4/4 hit) | **PASS (2/2)** |
| **OOP Soft Keyboard** (`frame-4.png`) | `y60-90%` bright keys `0.0%` (`y90-100%` Shortcut Bar `61.0%`), `InputUI` not in `ELDEN_GPU_UC`; `.03+33997dc/7fc/b80` 3/3 applied | `y60-90%` bright keys `0.0%` (`y90-100%` Shortcut Bar `61.0%`), `InputUI` not in `ELDEN_GPU_UC`; `.03+33997dc/7fc/b80` 3/3 applied | **NOT YET (AssistantOnScreen 3 rules applied, falsified)** |
| **Wi-Fi** (`WBM_SUM` / Scan / UI) | `scan=2 bss=32`, UI shows SSIDs; `UMAC_REWAKE=0`; `EAPOL_TX msg=2` `TCL HP=8 TP=8`, `WBM HP=0 TP=0`, `WBM_SUM src=0`, `stage=717 error=-4 RX=4 TX=1` | `scan=2 bss=32`, UI shows SSIDs; `UMAC_REWAKE=0`; `EAPOL_TX msg=2` `TCL HP=8 TP=8`, `WBM HP=0 TP=0`, `WBM_SUM src=0`, `stage=717 error=-4 RX=4 TX=1` | **FALSIFIED (`umac_ensure_awake`/`EAPOL_M1_CACHE` not root cause)** |
| **Bluetooth** (`frame-6.png`) | `live client=1 ready=1 out=74 up=446 bad=0`, `withdrawn out=74 up=618 dropped=0`, `state On value 1`, 4 real BT devices | `live client=1 ready=1 out=73 up=431 bad=0`, `withdrawn out=73 up=569 dropped=0`, `state On value 1` | **PASS (2/2)** |
| **Physical Buttons** | `ELDEN_BUTTONS started spmi=v7.2 apids=896 pon=581 volup=610` | `ELDEN_BUTTONS started spmi=v7.2 apids=896 pon=581 volup=610` | **PASS (2/2)** |
| **GPU Present Spikes** | `30` (`total_max=11774us`, `lock_max=5509us`, `drain_max=5683us`, `wait_max=1166us`) | `19` (`total_max=14439us`, `lock_max=9217us`, `drain_max=13482us`, `wait_max=1047us`) | **PASS (2/2)** |
| **Touch-DMA 5 Assertions** | `attach=0`, `platform-stage=5`, `stop error=0`, `IOHIDEventDriver state=1e`, `released=0 quarantine=0` | `attach=0`, `platform-stage=5`, `stop error=0`, `IOHIDEventDriver state=1e`, `released=0 quarantine=0` | **PASS (2/2)** |
| **Safety & Anti-Regression** | `PANIC=0`, `SError=0`, `SMMU_FAULT=0`, `ENOSPC=0`, `audio_out=0`, `haptics 0/0`, `efcc=0 writes=0; charger SET=0`, `valid=0xfff` | `PANIC=0`, `SError=0`, `SMMU_FAULT=0`, `ENOSPC=0`, `audio_out=0`, `haptics 0/0`, `efcc=0 writes=0; charger SET=0`, `valid=0xfff` | **PASS (2/2)** |

## Stock Green-Lock Restoration (`HA2A1PT2`)
- Delta-flashed official Stock `boot_signed.img` (`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`) in `0.97s` + full readback verify.
- 4 serial ADB checks PASS:
  1. `sys.boot_completed` = `1`
  2. `ro.boot.verifiedbootstate` = `green`
  3. `dumpsys battery` = `88% / 4319 mV / 29.9?C` (USB charging)
  4. `input keyevent 223` (screen off)
- `_relay/LOCK.json` restored to `IDLE_STOCK`.
