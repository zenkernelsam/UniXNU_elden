# Wave 28t–28w Hardware Evidence (2026-12-05)

## Scope
Unattended hardware iteration on Lenovo Y700 Elden (`TB322FC` / `SM8750` / `HA2A1PT2` / iPadOS `21H461`) across 4 waves (`28t-v2`, `28u`, `28v`, `28w`), each verified **2/2 cold boots** with full-image readback SHA verification, clean Fastboot return, and official Stock Android green-lock restore (`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`, `ro.boot.verifiedbootstate=green`, `sys.boot_completed=1`, screen off charging).

## Wave Summary Table

| Wave | Session | Image SHA256 (prefix) | Boot Args | Key Changes | 2/2 Result & Findings |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **28t-v2** | `969ad844a307d8c4` | `3a3b4f2b8f1bfc0d` | `563B/1023B` | Unban `nehelper`, `CommCenter`, `identityservicesd`, `adid`, `email.maild`, `financed`, `passd`, `bluetoothd` (12 disabled); seed exact `21H461` `TextInput`/`Preferences` Managed Prefs + unlink stale user plists | **PASS 2/2**: **`Settings → Wi-Fi` fixed & opens cleanly** (`frame-6.png`). Caught Wave 28s radio regression (`PCIE=0, WCN=1`). |
| **28u** | `686bd9dbd7360018` | `fab676ec1cdb2b9e` | `563B/1023B` | Restore `-DELDEN_WCN_POWER_BUILD=1 -DELDEN_BLUETOOTH_BUILD=1` on `EldenDisplayGlue.o` (100% symbol parity with Wave 28r); unban `PerfPowerServices*` (9 disabled); add `ELDEN_BTD_OWNER_LAUNCH` & `ELDEN_KBD_DIAG` diagnostics | **PASS 2/2**: **Wi-Fi + BT radios restored** (`ELDEN_PCIE worker-ready`, `ELDEN_WCN hci=0 ready=1 patch=80ab segments=958 native-host=0`, `ELDEN_STATION auth=1 assoc=1`, `TCL_CONFIG HP=8 TP=8`, `Bluetooth` row visible in Settings). Caught exact `bluetoothd` respawn blocker: `mac=0 lt=1 cs=0x300 fs=apfs cd_err=0 cd_ok=1 msg_ok=1`. |
| **28v** | `af01008e2bc0fa43` | `f7901367998fc1ce` | `563B/1023B` | Admit exact-CDHash `/usr/sbin/bluetoothd` with `cs==0x300` (`in-tc-with-constraint-category`); dump `.GlobalPreferences.plist` & `com.apple.UIKit.plist` keys (`ELDEN_KBD_KEYS`) | **PASS 2/2**: **`ELDEN_BTD_OWNER_LAUNCH accepted pid=210 exact-cdhash=1 fs=apfs cs=0x300`** (2/2). **`ELDEN_KBD_KEYS`** proved `.GlobalPreferences.plist` (149B) and `com.apple.UIKit.plist` (135B) contain **zero** hardware-keyboard keys. Proved `PerfPowerServices` running (`pid 75`) still does not unblock `Settings → Battery` (`(5500, 25150)` highlights grey and stalls). |
| **28w** | `7635a51b97d1922a` | `5db297878b906b69` | `563B/1023B` | Patch `/arm-io/bluetooth` `local-mac-address=02:70:32:2f:c0:02`, `/chosen/mac-address-bluetooth0`, and `/product/bluetooth-le=1` in `kernel.macho.adt` (matching `ios-on-switch-lmao`) | **PASS 2/2**: **`bluetoothd` PID 82 now reads `bluetooth: Got local-mac-address: 81:7d:ee:dc:0c:26`** and passes `FindLocalMacAddress` (no more `all 00s` / `No bluetooth on this device.`). Also hardware-verified **`ELDEN_BUTTONS` physical Power button** (`mask=0x2 pwr=1` -> `slide to power off` in `boot1/frames/frame-5.png`). |

## Verified Safety & Invariant Gates (All 4 Waves)
- Pure-scalar ARM64: `0 FP/SIMD`, `0 new __DATA,__mod_init_func`, Prelink `30/30`.
- UEFI FD `22f6d1dd...` untouched; AVB `floor=1738713600 / footer=0 / parent=3`.
- Default silent: `audio_out=0`, `speaker_writes=0`, `haptics 0/0`, `efcc=0 writes=0; charger SET=0`.
- `SharedBusSource.py`, `TouchSource.py`, `main`, and `BH905ND69G` untouched.
- Post-Wave 28w Stock restore: `ro.boot.verifiedbootstate=green`, `sys.boot_completed=1`, `level=92%`, `voltage=4305mV`, `temp=32.5C`, screen off.

## Remaining Open Items (Exact Next Technical Leads)
1. **Bluetooth (`bluetoothd` post-`FindLocalMacAddress` exit)**:
   - `ELDEN_BT_HOST` publishes `com.apple.uart.sk.bluetooth` (`ELDEN_BT_REGISTRY device-tree=1 platform-service=1 encoding=1 speed=8000000`), and `bluetoothd` PID 82 now passes `FindLocalMacAddress` (`Got local-mac-address: 81:7d:ee:dc:0c:26`), then exits at `pc=1010c6fc0` (`return=100dff378`, `100dff2d0`) with `ELDEN_BT_HOST live client=0`.
   - Next: disassemble `21H461` `bluetoothd` around `0x100dff378` (unslid offset) and check `BT_HCI_TRANSPORT` env injection (as in `ios-on-switch-lmao` `kern_exec.c:6040`).
2. **Wi-Fi (`WBM_SUM src=0`)**:
   - Gemini Web's MHI/WBM patch eliminated double-M2 and TCL half-consumption (`EAPOL_M1_SKIP`, `TCL_CONFIG HP=8 TP=8`, `MHIcontrol=0x200 MHIstatus=0x201`), yet `WBM_SUM` remained `src=0` (`WBM_CONFIG HP=0 TP=0`) across 28u/28v/28w. Needs diff of WBM/TCL bank & ring state vs `Wave 28m` PASS (`port=1 keys=2`).
3. **Soft Keyboard (Shortcut Bar only)**:
   - All 6 preference plists on persistent LUN0 Data are now proven clean (`.GlobalPreferences`, `UIKit`, `InputUI`, `keyboard.preferences`, `Preferences`, `TextInput.preferences`), and `NativeHidInput` is pure `0x0c/0x01`, yet even the "Enter Passcode" modal hides the number pad and shows only the bottom Shortcut Bar.
   - Next: trace `backboardd` / `IOHIDEventSystem` `GSEventIsHardwareKeyboardAttached()` on `21H461` and A/B test `NativeHidInput` button device properties (`OfflineInputProbe` / `newVendorIDNumber` / boot `Menu` report).
4. **Settings → Battery (`BatteryUsageUI`)**:
   - Proved `PerfPowerServices` running (`pid 75`) still freezes `Preferences` on tapping `Battery` `(5500, 25150)` and triggers thread-count watermark (32). Restore `PerfPowerServices*` to `disabled.plist` (12-service list) and trace `BatteryUsageUI` against `IOPMPowerSource` / `powerd`.
