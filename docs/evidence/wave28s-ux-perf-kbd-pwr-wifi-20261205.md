# Wave 28s (`wave28s-ux-perf-kbd-pwr-wifi`) 2/2 实机验收证据报告

- **日期**：`2026-12-05`
- **目标设备**：Lenovo Y700 Elden (`TB322FC` / `SM8750` / `HA2A1PT2` / iPadOS `21H461`)
- **镜像**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28s-ux-perf-kbd-pwr-wifi-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28s-ux-perf-kbd-pwr-wifi.img`
- **镜像 SHA256**：`6df0b1a20234d15248bfb6c4863c534b3b5e538aaa8f7272ab1b3ad792e7c145`
- **Session**：`8fc0d439437a447e`
- **boot_args 长度**：`563 B / 1023 B`
- **编译与静态门禁**：`0 FP/SIMD`、`0 new __DATA,__mod_init_func`、`Prelink 30/30`、`EldenNvtDmaRoute.o` 4 符号完整、`EldenSpmi` 宿主单测 PASS（20,000 次并发事务）、`TestProfileReady`（`READY + HTT_DRAIN + OEM_SRNG`）PASS、AVB `floor=1738713600 / footer=0 / parent=3`。

## 1. 本轮合入改动

1. **P0 整体帧率与 CPU 减负（`kern_exec.o` + `EldenDisplayGlue.o`）**
   - `PE_builtin_boot_args` 追加 `UniXNU-sheng` 开发核去开销参数（0 cmdline 字节）：`sched_preemption_disable_debug_mode=0 interrupt-masked-debug-mode=0 validation_disables=0x11040`。
   - `disabled.plist`（33 项）：重新停用 `PerfPowerServices`、`PerfPowerServicesExtended`、`perfpowermetricd`、`coreduetd`（释放约 2.3 核 CPU 并消除 `PerfPowerService[73]` 32 线程卡死），并停用 `bluetoothd`（消除 8 次 AMFI 崩溃循环）与 `audiomxd`（消除 520/s `BTAudioHALPlugin.xpc` 空转风暴）；严格维持 `liveactivitiesd`/`duetexpertd`/`biomesyncd` 禁用与 `locationd`/`chronod` 启用。
   - `EldenDisplayGlue.cpp`：当 `elden-ui-replay=1` 时门控非按需自动 `afterInput` GOP VRAM 截屏（仅保留首帧与显式 `RPC FRAME`），彻底消除交互期间 113,288 像素非缓存 VRAM 同步读取卡顿。
2. **P1 物理电源键（锁屏/亮屏）+ 音量加/减键（`TransactionGate.o` + `EldenHidGlue.o` + `elden-buttons=1`）**
   - 合入 `wave28-physical-buttons-prep/0001-physical-power-volume-buttons.patch`：SM8750 SPMI Bus 0 / EE 0 (`0x0c400000`) 纯只读 Observer 轮询（20ms + 2 拍消抖 + 熔断，经 `EldenSpmi` `TransactionGate` 串行，零 `chnls` 写映射），映射 Power (`0x013` bit 7 → `0x0C/0x30`)、Vol- (`0x013` bit 6 → `0x0C/0xEA`)、Vol+ (`0x18D` bit 0 active-low → `0x0C/0xE9`)。
3. **P1 屏幕软键盘双域 Managed Preferences（`EldenWatchdogPolicy.inc`）**
   - 保持纯 `0x0c/0x01` Consumer Control（无 Keyboard collection），并在 `cfprefsd` 启动前同时落盘 `/private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist` 与 `/private/var/Managed Preferences/mobile/com.apple.Preferences.plist`（`HardwareKeyboardLastSeen=false`、`KeyboardMinimized=false`、`KeyboardAutomaticMinimizationEnabled=false`、`UIKeyboardAutomaticMinimizationEnabled=false`、`KeyboardFloating=false`、`KeyboardSplit=false`，marker `w28s`）。
4. **P0 Wi-Fi WBM/MHI 状态机修复（`Station.o`）**
   - 合入 `wave28s-wifi-wbm-bit-prep/0001-wifi-wbm-misc-fix.patch`：修正 MHI `M0=2/M1=3/M2=4/M3=5` 解码、移除 `0x3004 1->0->1` 撤票与启动期 `chdb+8*127` 写、恢复 350ms settle + 4000ms M1 single-flight。

## 2. 2/2 实机冷启动验证结果

| 验收项 | Boot #1 (`20261205-080601.bin`) | Boot #2 (`20261205-080851.bin`) | 结论 |
|---|---|---|---|
| 安全红线（ENOSPC/PANIC/SError/SMMU Fault） | `0 / 0 / 0 / 0` | `0 / 0 / 0 / 0` | **PASS (2/2)** |
| 默认静音与电源门禁（audio_out/haptics/charger SET） | `0 / 0/0 / SET=0` | `0 / 0/0 / SET=0` | **PASS (2/2)** |
| Touch-DMA（released/quarantine/memory-release） | `0 / 0 / 0` | `0 / 0 / 0` | **PASS (2/2)** |
| 物理电源/音量键初始化（`ELDEN_BUTTONS`） | `spmi=v7.2 apids=896 pon=581 volup=610 poll=20ms debounce=2`（0 err） | 同左（0 err） | **PASS (2/2)** |
| 默认冷启动彩色壁纸（Lock `frame-2` / Home `frame-3`） | `100.0% / 99.82%` & `100.0% / 81.37%` | `100.0% / 99.82%` & `100.0% / 81.37%` | **PASS (2/2)** |
| P0 性能减负（`bluetoothd` AMFI / `PerfPower` / 串口体积） | `0 / 0 / 3.50 MB`（较 28r 7.33 MB 减半） | `0 / 0 / 3.50 MB` | **PASS (2/2)** |
| 13/13 UI RPC 与快速回程 Fastboot | `rc=0` 全部完成 | `rc=0` 全部完成 | **PASS (2/2)** |
| 软键盘（Spotlight `frame-4.png`） | 仍仅底部 Shortcut Bar（无按键区） | 同左 | **未解决（证伪双域 Managed Prefs）** |
| Settings 子页切换（`frame-6.png`） | 去蓝牙后 `(5500,25050)` 点中 `Privacy & Security` 且右栏未切换 | 同左 | **未解决（Settings 左侧选行未切右栏）** |
| Wi-Fi 关联握手 | Settings 中 Wi-Fi 开关处于 `Off`（上次用户手测遗留状态），未触发扫描/关联 | 同左 | **待在 Wi-Fi=On 状态实机复验** |

## 3. Stock Android 绿锁恢复确认

- 已通过 `flash_verified_boot.py` 差分回刷官方 Stock `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），全像回读校验通过并自动重启。
- 4 项串行 ADB 核验全部通过：`sys.boot_completed=1`、`ro.boot.verifiedbootstate=green`、`dumpsys battery`（`level=96%`、`voltage=4392 mV`、`temperature=32.1°C`、`USB powered=true`）、`input keyevent 223` 息屏充电。
