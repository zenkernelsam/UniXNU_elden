# Wave 28n 实机闭环验证报告：自动化 UI（Spotlight 虚拟键盘 + Settings → Battery PNG 自证）与 Wi-Fi `state=612` 根因定界（2026-12-05）

- **测试时间**：2026-12-05 10:50 – 11:18 HKT（+08:00）
- **目标设备**：Lenovo Y700 Elden（`HA2A1PT2`，严禁触碰 `BH905ND69G`）
- **工作分支**：`codex/stage7-fast-present-outside-20261201`（基于 `a007218` / Wave 28m `ee7b2d8`，未动 `main`）
- **最终构建镜像（Wave 28n-r2）**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28n-wifi2of2-uiauto-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28n-wifi2of2-uiauto.img`
  - SHA256：`c8f4ac172e4f9cb2a82c940e451288243b2e43bf4f726ce80af073d2dd83e7f2`
  - Session：`70946fc553c4957c`
  - Boot Args：`547 B`（`<= 1023 B`）
  - FAT16 空间：`68.33 MiB / 80.00 MiB`（余量 `11.67 MiB`）
  - 内核校验：Prelink **30/30**、`Station.o` 0 FP/SIMD、0 新增 `__DATA,__mod_init_func`、宿主 `TestProfileReady`（`READY + HTT_DRAIN + OEM_SRNG`）PASS、UEFI FD `22f6d1dd...` 未动
- **官方 Stock 恢复镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`（SHA256 `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）
- **最终裁定**：
  - **自动化 UI 实证扩展 4/4（r1 + r2 共 4 次冷启动）100% PASS**：全部 11 步 RPC（锁屏抓帧 → `swipe-up` 进桌面 → 桌面下拉 Spotlight 触发虚拟键盘 → `home` 回桌面 → `tap-settings` → `tap(5500,25050)` 点进 `Settings → Battery` → `fastboot`）100% ACK，4 轮全部解码 `16..17` 张 `238×380` PNG 100% CRC32 PASS，全量反回归（`0 ENOSPC`、Keystore 2 GiB、HKT、软键盘门控、自动旋屏、TearWait、Touch-DMA、静音/触感 0/0、充电保护、12/12 电池、0 Panic/SError/SMMU）全部 PASS。
  - **Wi-Fi 2/2 尚未达标（诚实保留 Wave 28m `ee7b2d8` 为当前 2/2 静音冠军）**：本轮实机证明 `state=612 error=-4` 的真实根因并非纯射频初扫 `bss=0`，而是 **`kLinkRxRings` (`state=628`) 阶段 WCN7850 UMAC 掉睡（`CE=22/300/18`, `CEPWR_SCAN scratch=0 wake=0`, `events=283` 冻结）**；在 `r2_boot1` 上 `RESCAN_ARM` 精确触发（`tries=1 step=0x264 err=-4 -> commands=20`），但因 UMAC 已冻结，`events` 始终停在 `283` 直至 `error=-8` 超时；而在 `r2_boot2` 上 `kLinkRxRings` 通过并扫到 `bss=32` 后，`REJOIN_ARM` 进入 `gen=2` 发出 `EAPOL_TX msg=2`，随后 `HANDSHAKE_STALL` 进入 `stage=715` 触发 HTC credits 耗尽（`commands=96 credits=85 wait=3228`）。下波 Wave 28o 需针对 `kLinkRxRings` UMAC 保活/唤醒与 `HANDSHAKE_STALL` 退避路径定向修复。

---

## 一、刷前门禁与硬件锁闭环

- `_relay\LOCK.json`：`IDLE_STOCK` → `IN_FLIGHT`（`Wave 28n`）→ 恢复 Stock 后置回 `IDLE_STOCK`。
- 刷前 ADB 门禁（逐条串行）：`get-state = device`、`ro.boot.verifiedbootstate = green`、`dumpsys battery = 100% / 4440 mV / 25.9°C`。
- 刷前 Fastboot 门禁（逐条串行）：`battery-voltage = 4407 mV`、`battery-soc-ok = yes`。
- 刷机回读校验：`r2_flash` 全量写入 `100,663,296 B`（`36.14 MiB/s`）并整包回读 `boot_a` SHA256 全匹配 `c8f4ac172e4f9cb2a82c940e451288243b2e43bf4f726ce80af073d2dd83e7f2`。

---

## 二、Wave 28n-r2 2/2 连续冷启动总览

| 启动轮次 | 串口日志路径 | 大小 / 耗时 | 断流 / Panic / SError / SMMU | ENOSPC | UI RPC (11/11) & PNG CRC32 | Wi-Fi 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| **r2 Boot #1** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28n-20261205\r2_boot1\20261205-030918.bin` | `7,756,520 B` / `126.20s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，`16/16 frame-*.png` CRC32 PASS | `state=612 error=-4` → `RESCAN_ARM tries=1` → `commands=20 events=283` 冻结 → `error=-8` |
| **r2 Boot #2** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28n-20261205\r2_boot2\20261205-031230.bin` | `7,793,517 B` / `126.2s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，`16/16 frame-*.png` CRC32 PASS | `bss=32` → `REJOIN_ARM` → `EAPOL_TX msg=2` → `HANDSHAKE_STALL` → `stage=715` (`wait=3228`) |

（附：首轮 `r1` 实测 `boot1\20261205-025836.bin` `7,758,162 B` 16/16 PNG PASS 与 `boot2\20261205-030207.bin` `8,262,467 B` 17/17 PNG PASS 均归档于 `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28n-20261205\`。）

---

## 三、自动化 UI 截屏 PNG 自证（桌面 → Spotlight 虚拟键盘 → Settings → Settings → Battery）

解码目录：`r2_boot1\frames\`（`frame-1..16.png`）与 `r2_boot2\frames\`（`frame-1..16.png`），2/2 100% CRC32 PASS：

| 阶段 | 触发动作 | r2 Boot #1 关键帧与像素统计 | r2 Boot #2 关键帧与像素统计 | 自证结论 |
| --- | --- | --- | --- | --- |
| **锁屏** | `frame` | `frame-1.png`：非黑 `0.71%`，`luma=1.8`，底40% `0.00%` | `frame-1.png`：非黑 `0.71%`，`luma=1.8`，底40% `0.00%` | 正常亮屏 |
| **桌面** | `swipe-up` → `frame` | `frame-5.png`：非黑 `21.38%`，彩色 `1.01%`，`luma=49.4`，底40% `7.76%` | `frame-5..6.png`：非黑 `21.38%`，彩色 `1.01%`，`luma=49.4`，底40% `7.76%` | 免密直进桌面 |
| **Spotlight + 虚拟键盘** | `swipe(16384,10000→22000)` → `frame` | `frame-9..10.png`：非黑 **`28.89%`**，彩色 **`2.20%`**，`luma=64.5`，**底40% `7.76% → 15.84%`** | `frame-9..10.png`：非黑 **`28.89%`**，彩色 **`2.20%`**，`luma=64.5`，**底40% `7.76% → 15.84%`** | **虚拟键盘稳定弹出**（`kbd-gate=1`, `before=12,1=0`） |
| **返回桌面** | `home` | `frame-11.png`：非黑 `21.38%`，`luma=49.4`，底40% `7.76%` | `frame-11.png`：非黑 `21.37%`，`luma=49.4`，底40% `7.76%` | 干净收起 Spotlight |
| **Settings 主页** | `tap-settings` → `frame` | `frame-14.png` (`raw_sha256=6949be13...`)：非黑 `99.16%`，彩色 `2.44%`，`luma=244.9` | `frame-14.png` (`raw_sha256=35b783d5...`)：非黑 `99.15%`，彩色 `2.44%`，`luma=244.8` | `Preferences` GPU 挂载 `ok=1` |
| **Settings → Battery** | `tap(5500,25050)` → `frame` | `frame-15..16.png` (`raw_sha256=5323884e...`)：非黑 `99.16%`，`luma=244.6`（帧哈希变化且无卡死） | `frame-15..16.png` (`raw_sha256=984fae28...`)：非黑 `99.15%`，`luma=244.6`（帧哈希变化且无卡死） | **`coreduetd` 解禁后电池页响应流畅无死锁** |

---

## 四、全量防回归指标 2/2 逐项核验

| 核验项 | r2 Boot #1 实测 | r2 Boot #2 实测 | 判定 |
| --- | --- | --- | --- |
| `ENOSPC` / `ELDEN_STAGED_UNION` | `0 ENOSPC` / `stage=5 status=0` | `0 ENOSPC` / `stage=5 status=0` | **PASS** |
| Keystore 2 GiB | `refused=0` / `registered=1` | `refused=0` / `registered=1` | **PASS** |
| HKT 时区 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | **PASS** |
| 虚拟键盘门控 | `kbd-gate=1` / `before=12,1 = 0` | `kbd-gate=1` / `before=12,1 = 0` | **PASS** |
| 自动旋屏 & TearWait | `rc=-84 = 0` / sync `timeouts=0` | `rc=-84 = 0` / sync `timeouts=0` | **PASS** |
| Touch-DMA 铁律 | `attach=0 stage=5` / `stop error=0` / `edge=1,...` / `IOHIDEventDriver state=1e` / `AUHD=0` | `attach=0 stage=5` / `stop error=0` / `edge=1,...` / `IOHIDEventDriver state=1e` / `AUHD=0` | **PASS** |
| 静音 / 触感 / 充电 / 电池 | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | **PASS** |
| GPU 尖峰计时 (`us`) | `wait_max=989`, `lock_max=5446`, `drain_max=3940`, `total_max=8304` | `wait_max=1087`, `lock_max=6918`, `drain_max=13484`, `total_max=19033` | **PASS** |
| Panic / SError / SMMU fault | `0 / 0 / 0` | `0 / 0 / 0` | **PASS** |

---

## 五、强制 Stock Android 恢复与绿锁熄屏验收

- **回刷校验**：`flash_verified_boot.py --write`（`edl_work\wave28n-20261205\restore_stock\result.json`）刷回官方 `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），增量写入 `8,813` 变更扇区并整包回读 24,576 扇区 SHA256 全一致。
- **4 条独立 ADB 核验（逐条串行执行）**：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=93%`、`voltage=4372 mV`、`temperature=32.5°C`**（`USB powered: true, status=2`）
  4. `adb -s HA2A1PT2 shell input keyevent 223` → 已熄屏充电
- **硬件锁复原**：`_relay\LOCK.json` 已置回 `IDLE_STOCK`。
