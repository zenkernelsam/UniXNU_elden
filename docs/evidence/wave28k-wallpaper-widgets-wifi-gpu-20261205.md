# Wave 28k+28l（`b04285a`）实机冷启动、自动化触控与真截屏 PNG 验真报告（2026-12-05）

- **测试时间**：2026-12-05 02:01 – 02:26 HKT（+08:00）
- **目标设备**：Lenovo Y700 Elden（`HA2A1PT2`，严禁触碰 `BH905ND69G`）
- **待测分支 / Commit**：`codex/stage7-fast-present-outside-20261201` @ **`b04285a`**
- **待测签名镜像**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28k-wallpaper-widgets-uiauto.img`
  - SHA256：`3770703b50018dd7cceb408aed16df54593f2a8d247ddec471e696ef3f25b78c`
  - Session：`b47900c53a32fd37`
- **官方 Stock 恢复镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`
  - SHA256：`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`

---

## 一、刷前门禁与硬件锁闭环

- **硬件锁**：开始前核验 `_relay\LOCK.json = IDLE_STOCK` → 置为 `IN_FLIGHT`（`active_wave: "Wave 28k+28l"`）→ Stock 绿锁熄屏验收后立即复原为 `IDLE_STOCK`。
- **刷前健康门禁（逐条单独执行）**：
  - `adb -s HA2A1PT2 get-state`：`device`
  - `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate`：`green`
  - `adb -s HA2A1PT2 shell dumpsys battery`：`level=84%`、`voltage=4282 mV`、`temperature=24.7°C`
  - `fastboot -s HA2A1PT2 getvar battery-voltage`：`4235 mV`（`>= 3500 mV`）
  - `fastboot -s HA2A1PT2 getvar battery-soc-ok`：`yes`
- **刷机校验**：`flash_verified_boot.py --write`（`edl_work\wave28k-20261205\flash\result.json`）增量写入 8,813 变更扇区并整包回读 24,576 扇区 SHA256 全匹配。

---

## 二、冷启动采集总览（1 次首启异常 + 2/2 连续完整实机 PASS）

| 启动轮次 | 串口日志精确路径 | 大小 / 耗时 | 断流 / Panic / SMMU / SError | 状态与结论 |
| --- | --- | --- | --- | --- |
| **Boot #1（首启异常）** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28k-20261205\boot1\20261204-180622.bin` | `43,338 B` / `70.06s` | `0` / `0` / `0` / `0` | **FAIL（首启 `ENOSPC` + `init` 前挂起，`ELDEN_VDOG` 自动回 fastboot）**：`sheng-staged-apps=1` 写满 2 GiB `disk1s1` 触发 32 次 `ENOSPC`（`free_blocks 5052 -> 4935`, `threshold_blocks 4000`），完成 `timezone=Asia/Hong_Kong` 与 `cpu 1..7 online` 后未打印 `ELDEN_POSTER_SNAP` 与 `init exec`，CDC 于 `70.06s` `Write timeout`，早看门狗安全复原至 fastboot（`4215 mV`、`soc-ok=yes`） |
| **Boot #2（有效冷启 #1）** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28k-20261205\boot2\20261204-181159.bin` | `4,725,231 B` / `281.67s` | `0` / `0` / `0` / `0` | **PASS**：6 步 RPC 全 ACK、9/9 `frame-*.png` + 9/9 `bar-*.png` CRC32 全过、**Wi-Fi 首次完整 4-Way EAPOL 握手打通 `port=1 keys=2 RX=80 TX=182`**、`ELDEN_POSTER_SNAP clean=1 removed=4` |
| **Boot #3（有效冷启 #2）** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28k-20261205\boot3\20261204-181832.bin` | `4,631,305 B` / `260.55s` | `0` / `0` / `0` / `0` | **PASS**：6 步 RPC 全 ACK、9/9 `frame-*.png` + 9/9 `bar-*.png` CRC32 全过、Wi-Fi `REJOIN_ARM` + `EAPOL_TX msg=2` 稳定复现、`ELDEN_POSTER_SNAP clean=0` 幂等跳过 |

---

## 三、每帧真截屏 PNG 解码与像素统计（2/2 100% CRC32 PASS）

- **解码目录**：
  - Boot #2：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28k-20261205\boot2\frames\`（`frame-1..9.png`、`frame-1..9-3x.png`、`bar-1..9.png`）
  - Boot #3：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28k-20261205\boot3\frames\`（`frame-1..9.png`、`frame-1..9-3x.png`、`bar-1..9.png`）

### 3.1 Boot #2（`20261204-181159.bin`）`frame-1..9.png`（`238×380`）

| 帧 ID | Source Frame | 尺寸 | CRC32 | 纯黑占比 (`max<=8`) | 非黑占比 | 彩色占比 (`max-min>8`) | 平均亮度 | 画面阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `frame-1.png` | 8 | 238×380 | `5d2aeb91` | 99.29% | 0.71% | 0.00% | 1.75 | 启动首帧 |
| `frame-2.png` | 80 | 238×380 | `8480f0cd` | 98.86% | 1.14% | 0.00% | 2.59 | `w28k-1` 锁屏按需截帧 |
| `frame-3.png` | 144 | 238×380 | `e5e93243` | 96.72% | 3.28% | 0.76% | 3.73 | `swipe-up` 解锁过渡 |
| `frame-4.png` | 240 | 238×380 | `670d893d` | 78.81% | 21.19% | 1.00% | 48.84 | 桌面图标/小组件首帧 |
| `frame-5.png` | 336 | 238×380 | `443d8e7a` | 78.62% | 21.38% | 1.01% | 49.36 | `w28k-3` 桌面按需截帧 |
| `frame-6.png` | 336 | 238×380 | `f5e837dd` | 78.62% | 21.38% | 0.96% | 49.23 | `tap-settings` 触发前帧 |
| `frame-7.png` | 384 | 238×380 | `e50088fd` | 0.03% | 99.97% | 0.01% | 243.40 | Settings 亮屏过渡 |
| `frame-8.png` | 432 | 238×380 | `42c50871` | 0.03% | 99.97% | 0.01% | 243.28 | Settings 渲染中 |
| `frame-9.png` | 528 | 238×380 | `48eede60` | 0.85% | 99.15% | 2.44% | 244.09 | `w28k-5` Settings 稳态 |

### 3.2 Boot #3（`20261204-181832.bin`）`frame-1..9.png`（`238×380`）

| 帧 ID | Source Frame | 尺寸 | CRC32 | 纯黑占比 (`max<=8`) | 非黑占比 | 彩色占比 (`max-min>8`) | 平均亮度 | 画面阶段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `frame-1.png` | 8 | 238×380 | `28d931bb` | 99.29% | 0.71% | 0.00% | 1.75 | 启动首帧 |
| `frame-2.png` | 80 | 238×380 | `27733167` | 98.79% | 1.21% | 0.00% | 2.78 | `w28k-1` 锁屏按需截帧 |
| `frame-3.png` | 96 | 238×380 | `855536c2` | 96.14% | 3.86% | 0.71% | 5.28 | `swipe-up` 解锁过渡 |
| `frame-4.png` | 176 | 238×380 | `cabbbd28` | 79.06% | 20.94% | 0.98% | 48.23 | 桌面图标/小组件首帧 |
| `frame-5.png` | 288 | 238×380 | `fe014f63` | 78.62% | 21.38% | 1.01% | 49.35 | 桌面稳态 |
| `frame-6.png` | 304 | 238×380 | `f67c56de` | 78.62% | 21.38% | 1.01% | 49.35 | `w28k-3` 桌面按需截帧 |
| `frame-7.png` | 320 | 238×380 | `c73e2c0a` | 78.63% | 21.37% | 0.96% | 49.23 | `tap-settings` 触发前帧 |
| `frame-8.png` | 368 | 238×380 | `e7b6eaa1` | 0.03% | 99.97% | 0.01% | 243.39 | Settings 亮屏过渡 |
| `frame-9.png` | 496 | 238×380 | `92794d6d` | 0.84% | 99.16% | 2.44% | 244.11 | `w28k-5` Settings 稳态 |

- **状态栏 `bar-1..9.png`（`238×96`，2/2 9/9 CRC32 PASS）**：锁屏状态栏 `bar-2` 非黑 `7.82% / 7.84%`（彩色 `1.37%`）、桌面状态栏 `bar-4..7` 非黑 `5.10–5.17%`（彩色 `1.30–1.37%`）、Settings 浅色状态栏 `bar-8..9` 非黑 `98.77%`（`mean_luma=236.81`）。

---

## 四、核心指标与反回归底线 2/2 逐项核验

| 类别 | 核验项 | Boot #2 实测 | Boot #3 实测 | 判定 |
| --- | --- | --- | --- | --- |
| **Wave 28k 壁纸/小组件** | `ELDEN_W30E_OVERLAY name=wallpaper_any` | `stage=5 error=0 bytes=466` | `stage=5 error=0 bytes=466` | PASS |
| | `native_gpu_addon4/5` & `ELDEN_GPU_ADDON` | `files=27 written=2 same=25 failed=0 err=0 ext=5/0 daemons=5/0 bin=5/0`；`wallpaper-834-bg/fg` bindfs 挂载成功 | 同左 | PASS |
| | `ELDEN_POSTER_SNAP` 清理 | `clean=1 marker=w28k removed=4 err=0` | `clean=0 marker=w28k removed=0 err=0`（幂等跳过） | PASS |
| | `sheng-staged-apps=1` & `disk1s1 ENOSPC` | Boot #1 32× `ENOSPC` 挂起；Boot #2 56× `ENOSPC`（含 `PosterBoard`/`lsd`/`securityd`） | `0`× `ENOSPC`（完成收敛） | **WARN（首启 2 GiB 空间吃紧）** |
| | `bindfs_vget` 异常 | `0` 异常（仅 2 条既有 `preboot`/`factorydata` `ENOENT`） | 同左 | PASS |
| | `FE iosurf nil (f=550/554)` | `0` | `0` | PASS |
| | `CollectionsPoster` / `WidgetRenderer_Defa` / `Preferences` GPU 挂载 | 全部 `ok=1`（各 2×） | 全部 `ok=1`（各 2×） | PASS |
| | `AKS sel 35 / 17` | `selector=17 result=0`（12×），`sel=35` 未触发，`ELDEN_KEY_ERR=20`（`sel=8/31`） | `selector=17 result=0`（12×），`ELDEN_KEY_ERR=19` | PASS |
| | **真截屏壁纸彩色占比** | 锁屏 `0.00–0.76%`（黑 `98.86%`）；桌面 `0.96–1.01%`（非黑 `21.38%`，背景仍黑）；Settings 非黑 `99.15%` 彩色 `2.44%` | 锁屏 `0.00–0.71%`；桌面 `0.96–1.01%`（非黑 `21.38%`）；Settings 非黑 `99.16%` 彩色 `2.44%` | **未点亮彩色壁纸底图（图标/小组件/Settings 正常）** |
| **Wave 28l Wi-Fi EAPOL** | `REJOIN_ARM` + `EAPOL_PORT_RX` + `EAPOL_TX` | `REJOIN_ARM tries=1 gen=2` → `EAPOL_TX msg=2 & msg=4` 全通 | `REJOIN_ARM tries=1 gen=2` → `EAPOL_TX msg=2` 成功（`WBM_SUM rx=6 exc=0`） | **重大突破** |
| | 终态 `stage / port / keys / RX / TX / EAPOL` | **`stage=714 port=1 keys=2 RX=80 TX=182 EAPOL=7/2 done=27 ack=13`** | `stage=714 port=0 keys=0 RX=6 TX=1 EAPOL=6/1 done=0 ack=0` | **1/2 完整握手通网，2/2 M2 TX 解锁** |
| **Wave 28l GPU 锁外排空** | 最大尖峰 `total_us`（目标 `< 4000 us`） | **`9,216 us`**（较 28j `29,660 us` 降 69%） | **`16,165 us`**（较 28j 降 46%） | **显著改善，未达 `< 4 ms`** |
| | 分段峰值 `lock / drain / map / submit / wait` | `7,751 / 4,385 / 5,576 / 118 / 1,037 us` | `8,799 / 6,346 / 9,205 / 330 / 1,095 us` | `wait_us` 已压至 ~1 ms；剩余瓶颈在 `lock_us` + `drain_us` |
| **Wave 28k RPC 触控/截帧** | `ACK FRAME / SWIPE_UP / TAP_SETTINGS / FASTBOOT` | 6/6 全 ACK，9/9 `frame` + 9/9 `bar` CRC32 全过 | 6/6 全 ACK，9/9 `frame` + 9/9 `bar` CRC32 全过 | **2/2 PASS** |
| **反回归底线** | Keystore 2 GiB | `216064 adopted, 0 refused`, `registered=1` | 同左 | PASS |
| | `tzinit` HKT | `Asia/Hong_Kong ok=1`, `0` 次重置洛杉矶 | 同左 | PASS |
| | 虚拟软键盘 HID 门控 | `built-in=1 kbd-gate=1`, `before=12,1 = 0` | 同左 | PASS |
| | 自动旋屏 | `rc=-84 = 0`, `ELDEN_MOTION_EMO2 stopped ok=1` | 同左 | PASS |
| | 非阻塞 `ELDEN_TEAR_WAIT` | 同步 `timeouts=0`；`defer max_us=5965` | 同步 `timeouts=0`；`defer max_us=5958` | PASS |
| | 触控 DMA & HID | `attach=0 stage=5`, `stop error=0`, `edge=1,2,1,0`, `IOHIDEventDriver state=1e`, `AUHD=0` | 同左 | PASS |
| | 静音/马达/充电/电池 | `audio_out=0`, `max_gain=0/0`, `efcc=0 writes=0; charger SET=0`, `valid=0xfff err=0x0` `98%` | 同左 | PASS |

---

## 五、Stock Android 强制恢复与绿锁熄屏验收

- `flash_verified_boot.py --write` 回刷官方 `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），整包回读 SHA256 全匹配（`edl_work\wave28k-20261205\restore_stock\result.json`）。
- 4 条独立 ADB 核验：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=78%`、`voltage=4192 mV`、`temperature=30.3°C`**
  4. `adb -s HA2A1PT2 shell input keyevent 223` → 熄屏成功
- `_relay\LOCK.json` 已置回 `IDLE_STOCK`。
