# Wave 28m（`ee7b2d8`）2/2 无人值守实机冷启动、自动化触控与真截屏 PNG 验真报告（2026-12-05）

- **测试时间**：2026-12-05 02:59 – 03:12 HKT（+08:00）
- **目标设备**：Lenovo Y700 Elden（`HA2A1PT2`，严禁触碰 `BH905ND69G`）
- **待测分支 / Commit**：`codex/stage7-fast-present-outside-20261201` @ **`ee7b2d8`**
- **待测签名镜像**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28m-enospc-wifi2of2.img`
  - SHA256：`7386a35f87f7b14a947c3bca8997dd1bde7899fc00a64e541cba458676b25263`
  - Session：`180c007546be4fc0`
  - Boot Args：`547 B`（`<= 1023 B`）
- **官方 Stock 恢复镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`
  - SHA256：`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`
- **最终裁定**：**2/2 连续冷启动 PASS（`0/0 ENOSPC`、`0/0 Panic/SError/SMMU`、全部反回归底线全绿）—— 正式晋级 Wave 28m（`ee7b2d8`）为最新 2/2 实机静音冠军基线**（取代 Wave 28j `623bd71`）。同时诚实记录下波定向攻关项：① Wi-Fi Boot #1 一次握手直通（`port=1 keys=2 RX=101 TX=75`），Boot #2 初次扫描 `bss=0 -> state=612 error=-4` 未自动重扫；② `wallpaper_any_submounts` 2/2 全绿但桌面底图仍黑（`21.38%` 非黑）；③ GPU 峰值 `13.49 / 14.26 ms` 尚未压至 `<4 ms`。

---

## 一、刷前门禁与硬件锁闭环

- **硬件锁**：开始前核验 `_relay\LOCK.json = IDLE_STOCK` → 置为 `IN_FLIGHT`（`active_wave: "Wave 28m"`）→ 完成 Stock 绿锁熄屏验收后立即复原为 `IDLE_STOCK`。
- **刷前健康门禁（全部逐条单独执行）**：
  - `adb -s HA2A1PT2 get-state`：`device`
  - `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate`：`green`
  - `adb -s HA2A1PT2 shell dumpsys battery`：`level=83%`、`voltage=4273 mV`、`temperature=24.7°C`
  - `fastboot -s HA2A1PT2 getvar battery-voltage`：`4229 mV`（`>= 3500 mV`）
  - `fastboot -s HA2A1PT2 getvar battery-soc-ok`：`yes`
- **刷机校验**：`flash_verified_boot.py --write`（`edl_work\wave28m-20261205\flash\result.json`）增量写入 `8,813` 变更扇区（`8,865` 发送扇区）并整包回读 `boot_a`（`24,576` 扇区）SHA256 全匹配 `7386a35f...`。

---

## 二、2/2 连续冷启动采集总览

| 启动轮次 | 串口日志精确路径 | 大小 / 耗时 | 断流 / Panic / SMMU / SError | 状态与结论 |

---

## 三、每帧真截屏 PNG 解码与像素统计

- **解码目录**：
  - Boot #1：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28m-20261205\boot1\frames\`（`frame-1..9.png`、`frame-1..9-3x.png`、`bar-1..9.png`）
  - Boot #2：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28m-20261205\boot2\frames\`（`frame-2..8.png`、`frame-2..8-3x.png`、`bar-1..8.png`；注：`frame-1` 的 `y=47` 行串口截断为 717 hex 字符导致缺 1 行，且 `w28m-b2-1` 首帧 RPC 因自动帧输出中返回 `rc=-3`，后续 5 步 RPC 全部 ACK）

### 3.1 Boot #1（`20261204-190324.bin`）`frame-1..9.png`（`238×380`，9/9 CRC32 PASS）

| 帧 ID | Source Frame | 尺寸 | CRC32 | 纯黑占比 (`max<=8`) | 非黑占比 | 彩色占比 (`max-min>8`) | 平均亮度 | 画面阶段 |

### 3.2 Boot #2（`20261204-190701.bin`）`frame-2..8.png`（`238×380`，7/8 CRC32 PASS）

| 帧 ID | Source Frame | 尺寸 | CRC32 | 纯黑占比 (`max<=8`) | 非黑占比 | 彩色占比 (`max-min>8`) | 平均亮度 | 画面阶段 |

- **状态栏 `bar-*.png`（`238×96`，Boot #1 9/9 & Boot #2 8/8 全部 CRC32 PASS）**：桌面状态栏 `bar-3..5`（Boot #1）非黑 `5.35%`（彩色 `1.44%`，`luma=7.92`）、`bar-3..6`（Boot #2）非黑 `5.41%`（彩色 `1.37%`，`luma=7.99`）；Settings 浅色状态栏 `bar-6..9`（Boot #1）非黑 `98.72%`（`luma=236.45`）、`bar-7..8`（Boot #2）非黑 `98.68%`（`luma=236.36`）。

---

## 四、核心硬指标与反回归底线 2/2 逐项核验

| 类别 | 核验项 | Boot #1 实测 | Boot #2 实测 | 判定 |

---

## 五、强制 Stock Android 恢复与绿锁熄屏验收

- **回刷校验**：`flash_verified_boot.py --write`（`edl_work\wave28m-20261205\restore_stock\result.json`）回刷官方 `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），增量写入 `8,813` 变更扇区并全量回读 24,576 扇区 SHA256 完全一致。
- **4 条独立 ADB 核验（逐条单独执行）**：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=80%`、`voltage=4228 mV`、`temperature=28.1°C`**（`USB powered: true, status=2`）
  4. `adb -s HA2A1PT2 shell input keyevent 223` → 已熄屏充电
- **硬件锁复原**：`_relay\LOCK.json` 已置回 `IDLE_STOCK`（`owner_agent: "none"`, `active_wave: "NONE"`）。
