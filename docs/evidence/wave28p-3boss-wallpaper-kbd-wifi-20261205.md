# Wave 28p 实机闭环验证报告：三大 Boss 联合合入（壁纸 `configurations/SNAPSHOT_*` 清理 + HID 软键盘去门控 + Wi-Fi UMAC 唤醒/HTC 信用退避）（2026-12-05）

- **测试时间**：2026-12-05 12:10 – 12:46 HKT（+08:00）
- **目标设备**：Lenovo Y700 Elden（`HA2A1PT2`，严禁触碰 `BH905ND69G`）
- **工作分支**：`codex/stage7-fast-present-outside-20261201`（基于 `c07e3e5` / Wave 28o，未动 `main`）
- **构建镜像**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28p-3boss-wallpaper-kbd-wifi-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28p-3boss-wallpaper-kbd-wifi.img`
  - SHA256：`94060d4de290c3a3dd9a7ce9eafbfa26badae37dcd927211f7310fb6b28bae7b`
  - Session：`9f91f012601ba2b0`
  - Boot Args：`547 B`（`<= 1023 B`）
  - FAT16 空间：`68.33 MiB / 80.00 MiB`（余量 `11.67 MiB`）
  - 内核与插件校验：Prelink **30/30**、重编三对象均 **0 FP/SIMD、0 新增 `__DATA,__mod_init_func`**（`kern_exec.o` `f7321b95053e11cb...`、`NativeHidInput.late.o` `b1c39d39d8795150...`、`Station.o` `b0d24339805f090b...`，`native.macho` `2eb27348329baaf8...`，`entry_kernel.macho` `f594b9594edd451d...`）、宿主 `TestProfileReady`（`READY + HTT_DRAIN + OEM_SRNG`）PASS、UEFI FD `22f6d1dd...` 未动、3/3 CiscoMac 4K Metal 插件 CDHash（`78df3b35...`、`f6f5b1bf...`、`b7a4d27c...`）完整保留。
  - 编译适配说明：Boss 2 补丁移除 `OriginalHidDeviceABI.h` 中未公开声明的 `newVendorIDNumber()`/`newProductIDNumber()` 虚函数覆写（`VendorID`/`ProductID` 已在 `NativeHidInput::start()` 通过 `setProperty` 发布）；Boss 3 `ScanHttDrain.py` 将 `static uint64_t srng_drain_rekick_ms;` 提升至 `if` 块外以修复作用域编译错误。
- **官方 Stock 恢复镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`（SHA256 `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）
- **最终诚实裁定（保留 Wave 28m `ee7b2d8` 为最新 2/2 静音冠军，绝不假绿灯）**：
  - **全量防回归 + 11/11 UI RPC + 16/16 + 16/16 PNG CRC32**：**2/2 100% PASS**（`0/0 ENOSPC`、`0/0 Panic/SError/SMMU`、`0/0` 串口断流、GPU Track A `0xF1=0`、Touch-DMA / Keystore 2 GiB / HKT / 自动旋转 / TearWait / 静音 / 马达 `0/0` / 充电只读 / 电池 12/12 全绿）。
  - **Boss 1（彩色壁纸 — 未点亮，排除快照缓存假说）**：Boot #1 实机 `ELDEN_POSTER_SNAP clean=1 marker=w28p removed=4 err=0` 成功清除了 `configurations/` 下 4 个旧快照（Boot #2 幂等 `clean=0 removed=0`），且 `bg_png_err=0` 证实 `assets/Background Light.png` 穿透 `bindfs` 可读、`CollectionsPoster ok=1`（×2）、`NBLibrary nil=0`；但锁屏 `frame-1.png` 非黑仍为 **`0.71%` / 彩色 `0.00%`**，桌面 `frame-5.png` 非黑仍为 **`21.38%` / 彩色 `0.90%`**。结论：直接指向 `REPORT.md` 第 3 层兜底——启用 `metal-archive-fallback=1`（解决 21H461 `BinaryArchiveMiss`）。
  - **Boss 2（屏幕软键盘 — 未弹出，10% 分带像素实证）**：2/2 串口确认 `ELDEN_BUTTON_PERSONALITY ... kbd-gate=0` 且移除 `HIDDefaultBehavior=true`，但 Spotlight `frame-9.png` / `frame-10.png` 按 10% 高度分带统计显示 **`y=60%–90%` 键区非黑像素仍为 `0.00%`**（`60-70%: 0.0%`、`70-80%: 0.0%`、`80-90%: 0.0%`），仅 `y=90%–100%` 快捷栏为 `63.3%`。结论：直接指向 `REPORT.md` 2.4 节备选方案 B（参照 `UniXNU-sheng/package/KeyboardCover.cpp` 在描述符加入 `0x07/0x66 Keyboard Power` Feature+Input 恒报 `0`）。
  - **Boss 3（Wi-Fi 2/2 — `stage=715` 死锁成功打破，但未达 2/2 `port=1 keys=2`）**：Boot #1 扫到 `bss=32` 并进入握手后触发 `HANDSHAKE_STALL`，`TEARDOWN_CREDIT_ABORT phase=6 cred=0 wait=13 ev=0x3e5` 成功打破 `stage=715` 永久死锁（`wait` 从 `3227` 降至 `101`），终态 `stage=717 error=-4 failed=704 RX=6 TX=1 EAPOL=6/1`；Boot #2 停在 `state=611 commands=18 events=283`。关键实证：2/2 `UMAC_REWAKE`（各 16 次）均观测到 **`oldW=0 -> newW=1` 但 `scr=0x00000000` 始终未恢复为 `2`**，证明 WCN7850 掉睡后仅写 `0x3004=1` 无法唤醒 UMAC，需要底层 MHI/PCIe 唤醒序列。

---

## 一、刷前门禁与硬件锁闭环

- `_relay\LOCK.json`：`IDLE_STOCK` → `IN_FLIGHT`（`Wave 28p`）→ 恢复 Stock 后置回 `IDLE_STOCK`。
- 刷前 ADB 门禁（逐条串行）：`get-state = device`、`ro.boot.verifiedbootstate = green`、`dumpsys battery = 99% / 4440 mV / 27.7°C`。
- 刷前 Fastboot 门禁（逐条串行）：`battery-voltage = 4395 mV`、`battery-soc-ok = yes`。
- 刷机回读校验：`edl_work\wave28p-20261205\flash\result.json` 增量写入 `8,813` 扇区并全量回读 `boot_a` SHA256 全匹配 `94060d4de290c3a3dd9a7ce9eafbfa26badae37dcd927211f7310fb6b28bae7b`（`battery_mv=4383`）。

---

## 二、Wave 28p 2/2 连续冷启动总览

| 启动轮次 | 串口日志路径 | 大小 / 耗时 | 断流 / Panic / SError / SMMU | ENOSPC | UI RPC & PNG CRC32 | GPU `lock_max / wait_max / drain_max / total_max (us)` |
| --- | --- | --- | --- | --- | --- | --- |
| **Boot #1** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28p-20261205\boot1\20261205-043340.bin` | `7,801,949 B` / `126.67s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，`16/16 frame-*.png` CRC32 PASS | `8,184 / 1,083 / 7,156 / 12,858`（17 spikes；`holder=5` 14次 max `8,837`, `holder=3` 2次 max `901`, `holder=4` 1次 `1,049`, `0xF1=0`） |
| **Boot #2** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28p-20261205\boot2\20261205-043921.bin` | `7,761,735 B` / `126.45s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，`16/16 frame-*.png` CRC32 PASS | `7,900 / 1,142 / 5,398 / 10,008`（12 spikes；`holder=5` 10次 max `14,295`, `holder=3` 2次 max `996`, `0xF1=0`） |

---

## 三、三大 Boss 硬指标定量审计

### 3.1 Boss 1 — 壁纸快照清理与 PNG 像素统计

| 指标 | Boot #1 | Boot #2 | 对比 Wave 28o 基线 |
| --- | --- | --- | --- |
| `ELDEN_POSTER_SNAP` | `clean=1 marker=w28p removed=4 err=0` | `clean=0 marker=w28p removed=0 err=0` | 首次真实清理 `configurations/` 下 4 个快照 |
| `wallpaper_any_submounts` | `wp4=5/0 wp5=5/0 bg_err=0 bg_png_err=0 fg_err=0` | `wp4=5/0 wp5=5/0 bg_err=0 bg_png_err=0 fg_err=0` | `assets/Background Light.png` 穿透 `bindfs` 可读 |
| 锁屏 `frame-1.png` | 非黑 `0.71%` / 彩色 `0.00%` / `luma=1.8` | 非黑 `0.71%` / 彩色 `0.00%` / `luma=1.7` | 持平 Wave 28o (`0.71% / 0.00%`) — 仍黑底 |
| 桌面 `frame-5.png` | 非黑 `21.38%` / 彩色 `0.90%` / `luma=49.4` | 非黑 `21.38%` / 彩色 `0.90%` / `luma=49.4` | 持平 Wave 28o (`21.37% / 0.90%`) — 仍黑底 |

### 3.2 Boss 2 — 屏幕软键盘 10% 高度分带像素审计（`frame-9.png` / `frame-10.png`）

解码目录：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28p-20261205\boot1\frames\` 与 `boot2\frames\`：

| 分带区间 | Boot #1 `frame-9/10.png` | Boot #2 `frame-9/10.png` | 说明 |
| --- | --- | --- | --- |
| `0–10%` | `53.2%` | `53.2%` | 状态栏 + Spotlight 顶部 |
| `10–20%` | `60.7%` | `60.7%` | Spotlight 搜索框 |
| `20–30%` | `44.6%` | `44.6%` | Siri 建议区 |
| `30–40%` | `15.4%` | `15.4%` | 建议区下沿 |
| `40–50%` | `32.7%` | `32.7%` | 建议卡片 |
| `50–60%` | `19.0%` | `19.0%` | 建议卡片下沿 |
| **`60–70%`** | **`0.0%`** | **`0.0%`** | **软键盘键区（未弹出）** |
| **`70–80%`** | **`0.0%`** | **`0.0%`** | **软键盘键区（未弹出）** |
| **`80–90%`** | **`0.0%`** | **`0.0%`** | **软键盘键区（未弹出）** |
| **`90–100%`** | **`63.3%`** | **`63.3%`** | **仅实体键盘 Shortcut Bar** |

### 3.3 Boss 3 — Wi-Fi 2/2 指标明细

| 指标 | Boot #1 | Boot #2 |
| --- | --- | --- |
| `bss` | `32`（`scan=2 completed=1 mgmt=146 htt=6`） | `0`（停滞于 `state=611 commands=18 events=283`） |
| `UMAC_REWAKE` | `16`（`tag=3 step=0x2ca oldW=0 scr=0 newW=1 ev=0x3e5`） | `16`（`tag=1 step=0x274 oldW=0->1 scr=0 newW=1 ev=0x11b`） |
| `HANDSHAKE_STALL` / `TEARDOWN_CREDIT_ABORT` | `1` / `1`（`phase=6 cred=0 wait=13 ev=0x3e5`） | `0` / `0` |
| `WBM_SUM` | `1`（`src=0 rsn=0 nAck=0 fwRel=0 badC=0 rx=6 exc=0`） | `0` |
| 终态 `ELDEN_STATION` / `ELDEN_PORTABLE` | `stage=717 error=-4 failed=704 port=0 keys=0 RX=6 TX=1 EAPOL=6/1` / `state=629 wait=101` | `NONE` / `state=611 commands=18 events=283 credits=12 wait=0` |

---

## 四、全量防回归指标 2/2 逐项核验

| 核验项 | Boot #1 实测 | Boot #2 实测 | 判定 |
| --- | --- | --- | --- |
| `ENOSPC` / `ELDEN_STAGED_UNION` | `0 ENOSPC` / `stage=5 status=0` | `0 ENOSPC` / `stage=5 status=0` | **PASS** |
| Keystore 2 GiB | `refused=0` / `registered=1` | `refused=0` / `registered=1` | **PASS** |
| HKT 时区 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | **PASS** |
| 自动旋屏 & TearWait | `rc=-84 = 0` / sync `41/41 timeouts=0` | `rc=-84 = 0` / sync `47/47 timeouts=0` | **PASS** |
| Touch-DMA 铁律 | `attach=0 stage=5` / `stop error=0` / `edge=1,...` / `IOHIDEventDriver state=1e` / `AUHD=0` | `attach=0 stage=5` / `stop error=0` / `edge=1,...` / `IOHIDEventDriver state=1e` / `AUHD=0` | **PASS** |
| Metal 插件 & AMFI | `ELDEN_GPU_OWNER_LAUNCH accepted exact-cdhash=1` / `CollectionsPoster ok=1` / `NBLibrary nil=0` | `ELDEN_GPU_OWNER_LAUNCH accepted exact-cdhash=1` / `CollectionsPoster ok=1` / `NBLibrary nil=0` | **PASS** |
| 静音 / 触感 / 充电 / 电池 | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | **PASS** |
| Panic / SError / SMMU fault | `0 / 0 / 0` | `0 / 0 / 0` | **PASS** |

---

## 五、强制 Stock Android 恢复与绿锁熄屏验收

- **回刷校验**：`flash_verified_boot.py --write`（`edl_work\wave28p-20261205\restore_stock\result.json`）刷回官方 `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），增量写入 `8,813` 变更扇区并全量回读 24,576 扇区 SHA256 全一致（`battery_mv=4358`）。
- **4 条独立 ADB 核验（逐条串行执行）**：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=94%`、`voltage=4392 mV`、`temperature=32.3°C`**（`USB powered: true, status=2`）
  4. `adb -s HA2A1PT2 shell input keyevent 223` → 已熄屏充电
- **硬件锁复原**：`_relay\LOCK.json` 已置回 `IDLE_STOCK`。
