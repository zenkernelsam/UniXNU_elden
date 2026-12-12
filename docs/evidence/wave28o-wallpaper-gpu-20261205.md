# Wave 28o 实机闭环验证报告：CiscoMac 4K `NativeAdrenoMetal` 插件合入 + GPU Track A 锁外预排空与慢锁归因（2026-12-05）

- **测试时间**：2026-12-05 11:25 – 11:47 HKT（+08:00）
- **目标设备**：Lenovo Y700 Elden（`HA2A1PT2`，严禁触碰 `BH905ND69G`）
- **工作分支**：`codex/stage7-fast-present-outside-20261201`（基于 `72c9ab3` / Wave 28n，未动 `main`）
- **构建镜像**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28o-wallpaper-gpu.img`
  - SHA256：`54a943236a76f2bb26e4b4226711bb5a6d99bc59e708f951f1dda52899034658`
  - Session：`d87b70ae7da1d0f7`
  - Boot Args：`547 B`（`<= 1023 B`）
  - FAT16 空间：`68.33 MiB / 80.00 MiB`（余量 `11.67 MiB`）
  - 内核与插件校验：Prelink **30/30**、`kern_exec.o` (`c6096276fdf5e203...`) 与 `NativeAdrenoPublish.o` (`615643a27657bed4...`) 均 **0 FP/SIMD**、**0 新增 `__DATA,__mod_init_func`**、UEFI FD `22f6d1dd...` 未动；3 个 4K 签名 CDHash（`NativeAdrenoMetal` `78df3b35...`、`libvulkan_freedreno.dylib` `f6f5b1bf...`、`adrenoprobed` `b7a4d27c...`）3/3 注册进 trustcache（`62,016 B`）及 `ADRENOPROBED_COMPAT_CDHASHES`。
- **官方 Stock 恢复镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`（SHA256 `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）
- **最终裁定**：
  - **2/2 冷启动全量防回归 + 11/11 UI 自动化 + 17/17 PNG CRC32 100% PASS**。
  - **CiscoMac 4K `NativeAdrenoMetal` 插件实机零拒载验证 PASS**：`ELDEN_GPU_OWNER_LAUNCH accepted pid=57 exact-cdhash=1 fs=bindfs category6-volume-only`，`adrenoprobed` 与 `CollectionsPoster`（×2）均 `ok=1` 挂载成功，串口日志中 **`0` 条 `NBLibrary` `pipelineLibrary:error: answered nil`** 与 **`0` 条插件 AMFI 拒载**。
  - **彩色壁纸像素实证（诚实结论：尚未点亮，保留 Wave 28m `ee7b2d8` 为 2/2 静音冠军）**：锁屏 `frame-1.png` 非黑 `0.71%` / 彩色 `0.00%`，桌面 `frame-5.png` 非黑 `21.37%` / 彩色 `0.90%`（与 Wave 28n 黑底桌面 `21.38%` / `1.01%` 一致）。原因：`ELDEN_POSTER_SNAP clean=1 marker=w28o removed=0 err=0` 仅清理 `descriptors/staticdescriptors` 下的 `SNAPSHOT_GALLERY*`（此前已清空），而活动锁屏/桌面壁纸的旧黑底快照位于 `configurations/` 或 `CollectionsPoster` 自身快照缓存中未被触发重建。
  - **GPU Track A（`0001-gpu-present-lock-drain.patch`）实证有效并锁定残余瓶颈**：`clientClose()`（`holder=0xF1`）在 2/2 启动中 **`0` 次**成为慢锁持有者；Boot #1 `lock_max` 较 Wave 28m（`11.62 ms`）降至 **`3.97 ms`（`-65.8%`）**（仅 7 次尖峰），Boot #2 `lock_max = 6.23 ms`。新增标量 `holder=tag/us` 遥测 100% 锁定剩余慢锁元凶为 **`holder=5`（`NativeAdrenoMethodBoImport`，单次持锁高达 `14,237–14,307 us`）** 与 `holder=3`（`BoAlloc`，`684–992 us`），为下阶段 Track B（`importBo` 锁外页钉住）提供决定性实测依据。

---

## 一、刷前门禁与硬件锁闭环

- `_relay\LOCK.json`：`IDLE_STOCK` → `IN_FLIGHT`（`Wave 28o`）→ 恢复 Stock 后置回 `IDLE_STOCK`。
- 刷前 ADB 门禁（逐条串行）：`get-state = device`、`ro.boot.verifiedbootstate = green`、`dumpsys battery = 96% / 4424 mV / 27.9°C`。
- 刷前 Fastboot 门禁（逐条串行）：`battery-voltage = 4384 mV`、`battery-soc-ok = yes`。
- 刷机回读校验：`edl_work\wave28o-20261205\flash\result.json` 增量写入 `8,813` 扇区（`36.03 MiB/s`）并全量回读 `boot_a` SHA256 全匹配 `54a943236a76f2bb26e4b4226711bb5a6d99bc59e708f951f1dda52899034658`。

---

## 二、Wave 28o 2/2 连续冷启动总览

| 启动轮次 | 串口日志路径 | 大小 / 耗时 | 断流 / Panic / SError / SMMU | ENOSPC | UI RPC & PNG CRC32 | GPU `lock_max / wait_max / drain_max / total_max (us)` |
| --- | --- | --- | --- | --- | --- | --- |
| **Boot #1** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28o-20261205\boot1\20261205-033916.bin` | `8,259,074 B` / `126.06s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，`17/17 frame-*.png` CRC32 PASS | `3,971 / 1,120 / 5,060 / 11,427`（7 spikes；`holder=5` 4次 max `14,237`, `holder=3` 3次 max `992`, `0xF1=0`） |
| **Boot #2** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28o-20261205\boot2\20261205-034303.bin` | `8,261,100 B` / `126.23s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，`17/17 frame-*.png` CRC32 PASS | `6,231 / 1,060 / 11,450 / 18,650`（21 spikes；`holder=5` 19次 max `14,307`, `holder=3` 2次 max `936`, `0xF1=0`） |

---

## 三、彩色壁纸与自动化 UI PNG 像素实证

解码目录：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28o-20261205\boot1\frames\` 与 `boot2\frames\`（2/2 共 34 张 `238×380` PNG 100% CRC32 PASS）：

| 阶段 | 触发动作 | Boot #1 关键帧与像素统计 | Boot #2 关键帧与像素统计 | 对比 Wave 28n 结论 |
| --- | --- | --- | --- | --- |
| **锁屏** | `frame` | `frame-1.png`：非黑 `0.71%`，彩色 `0.00%`，`luma=1.8` | `frame-1.png`：非黑 `0.71%`，彩色 `0.00%`，`luma=1.8` | 黑底锁屏（壁纸快照未重建） |
| **桌面** | `swipe-up` → `frame` | `frame-5.png`：非黑 `21.37%`，彩色 `0.90%`，`luma=49.4`，底40% `7.75%` | `frame-5.png`：非黑 `21.37%`，彩色 `0.90%`，`luma=49.4`，底40% `7.75%` | 与 Wave 28n（`21.38%` / `1.01%`）持平，尚未点亮彩色壁纸 |
| **Spotlight + 虚拟键盘** | `swipe(16384,10000→22000)` → `frame` | `frame-9..10.png`：非黑 `28.89%`，彩色 `1.27%`，`luma=64.3`，**底40% `7.75% → 15.83%`** | `frame-9..10.png`：非黑 `28.89%`，彩色 `1.27%`，`luma=64.3`，**底40% `7.75% → 15.83%`** | 虚拟键盘稳定弹出 |
| **Settings 主页** | `tap-settings` → `frame` | `frame-14.png` (`raw_sha=3bbaf246c048`)：非黑 `99.12%`，彩色 `2.15%`，`luma=244.1` | `frame-14.png` (`raw_sha=c1697f389477`)：非黑 `99.12%`，彩色 `2.15%`，`luma=244.1` | `Preferences` GPU 挂载 `ok=1` |
| **Settings → Battery** | `tap(5500,25050)` → `frame` | `frame-17.png` (`raw_sha=35cbfd47baf6`)：非黑 `99.12%`，`luma=243.8` | `frame-16..17.png` (`raw_sha=4cdb102eb85d`)：非黑 `99.13%`，`luma=243.8` | 电池页响应流畅无死锁 |

---

## 四、全量防回归指标 2/2 逐项核验

| 核验项 | Boot #1 实测 | Boot #2 实测 | 判定 |
| --- | --- | --- | --- |
| `ENOSPC` / `ELDEN_STAGED_UNION` | `0 ENOSPC` / `stage=5 status=0` | `0 ENOSPC` / `stage=5 status=0` | **PASS** |
| Keystore 2 GiB | `refused=0` / `registered=1` | `refused=0` / `registered=1` | **PASS** |
| HKT 时区 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | **PASS** |
| 虚拟键盘门控 | `kbd-gate=1` / `before=12,1 = 0` | `kbd-gate=1` / `before=12,1 = 0` | **PASS** |
| 自动旋屏 & TearWait | `rc=-84 = 0` / sync `44/44 timeouts=0` | `rc=-84 = 0` / sync `46/46 timeouts=0` | **PASS** |
| Touch-DMA 铁律 | `attach=0 stage=5` / `stop error=0` / `edge=1,...` / `IOHIDEventDriver state=1e` / `AUHD=0` | `attach=0 stage=5` / `stop error=0` / `edge=1,...` / `IOHIDEventDriver state=1e` / `AUHD=0` | **PASS** |
| Metal 插件 & AMFI | `ELDEN_GPU_OWNER_LAUNCH accepted exact-cdhash=1` / `CollectionsPoster ok=1` / `NBLibrary nil=0` | `ELDEN_GPU_OWNER_LAUNCH accepted exact-cdhash=1` / `CollectionsPoster ok=1` / `NBLibrary nil=0` | **PASS** |
| Wallpaper 子挂载 & Resnap | `wp4=5/0 wp5=5/0 bg_err=0 fg_err=0` / `clean=1 marker=w28o removed=0 err=0` | `wp4=5/0 wp5=5/0 bg_err=0 fg_err=0` / `clean=0 marker=w28o removed=0 err=0` | **PASS** |
| 静音 / 触感 / 充电 / 电池 | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | **PASS** |
| Panic / SError / SMMU fault | `0 / 0 / 0` | `0 / 0 / 0` | **PASS** |

---

## 五、强制 Stock Android 恢复与绿锁熄屏验收

- **回刷校验**：`flash_verified_boot.py --write`（`edl_work\wave28o-20261205\restore_stock\result.json`）刷回官方 `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），增量写入 `8,813` 变更扇区并全量回读 24,576 扇区 SHA256 全一致。
- **4 条独立 ADB 核验（逐条串行执行）**：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=93%`、`voltage=4357 mV`、`temperature=32.1°C`**（`USB powered: true, status=2`）
  4. `adb -s HA2A1PT2 shell input keyevent 223` → 已熄屏充电
- **硬件锁复原**：`_relay\LOCK.json` 已置回 `IDLE_STOCK`。
