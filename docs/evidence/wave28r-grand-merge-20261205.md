# Wave 28r 终极合体主线实机闭环验收报告（三大 Boss Neon 补丁 + Wi-Fi Early-M1 缓存 + GPU Track B `BoImport` 锁外页钉住）（2026-12-05）

- **测试时间**：2026-12-05 14:20 – 14:55 HKT（+08:00）
- **目标设备**：Lenovo Y700 Elden（`HA2A1PT2`，严禁触碰 `BH905ND69G`）
- **工作分支**：`codex/stage7-fast-present-outside-20261201`（基于 `eb1b9d8`，未动 `main`，未动 `SharedBusSource.py` / `TouchSource.py`）
- **构建镜像**：
  - 路径：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28r-grand-merge-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28r-grand-merge.img`
  - SHA256：`d6e1b3f37a6d7403a2d5383ae0d27655bef0f5d95f5ccca19efe2266c6053861`
  - Session：`5e55235ff249a5c1`
  - Boot Args：`547 B`（`<= 1023 B`，已移除无效 `metal-archive-fallback=1`）
  - FAT16 空间：`68.34 MiB / 80.00 MiB`（余量 `11.66 MiB`）
  - 内核与插件校验：Prelink **30/30**、重编 6 对象均 **0 FP/SIMD、0 新增 `__DATA,__mod_init_func`**：
    - `kern_exec.o`: `b30f04200937b03d9cebdb386686bd7cebd231c84ac54cc96a265ff67b7d2bd6`
    - `NativeHidInput.late.o`: `4542d3e27b209671373a8318d544786b905b2c93805230beb52098cbd2d2bd03`
    - `Station.o`: `bd4d6d4896f6b1f336772adf86f6fbbdfd8b8b61d2375d366ce90fc60d2ddcd6`
    - `NativeAdrenoMemory.o`: `412709e009ed214ef2e9d224f65ed270b252517f622a72ec0219e74bdec86ff2`
    - `NativeAdrenoUserClient.o`: `4f50e169617420f6d7c01e4a63f07999b3d03f1b46e4424e3b4a3c2a3ff530ce`
    - `NativeAdrenoPublish.o`: `431fc9ccaf95b2ca0c7049993064d46b54996af66d0e7e4daf72353ce5d0386f`
    - `native.macho`: `6cb6806c3f752e573ad55397d91cc58e791a93cf92a0f010cbcf9ea6347be438`
    - `entry_kernel.macho`: `1162d5f9873d9b64d138095147cca0d6572f3c6421ff068713e8234f2c6cfaf5`
  - 宿主 `TestProfileReady`（`READY + HTT_DRAIN + OEM_SRNG`）PASS、UEFI FD `22f6d1dd...` 未动、3/3 CiscoMac 4K Metal 插件 CDHash（`78df3b35...`、`f6f5b1bf...`、`b7a4d27c...`）完整保留。
- **官方 Stock 恢复镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`（SHA256 `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）
- **最终诚实裁定（保留 Wave 28m `ee7b2d8` 为最新 2/2 静音冠军，绝不假绿灯）**：
  - **GPU Track B + 全量防回归 + 100% PNG CRC32**：**2/2 100% PASS**！GPU Track B 将 23 MiB `BoImport` 页钉住移出 `g.lock` 后，**`holder=4` (`BoImport`) 在 2/2 实机慢锁归因中彻底清零（0 次！）**；`0/0 ENOSPC`、`0/0 Panic/SError/SMMU`、`0/0` 串口断流；Boot #1 **15/15**、Boot #2 **17/17** PNG 100% CRC32 PASS（同步修复 `decode_frame_preview.py` 剥离插队 `ELDEN ERR` 控制回复）。
  - **Boss 1（彩色壁纸 — `RuntimeSnapshot-*` 真实删除 `runtime=4`，仍黑底）**：Boot #1 `ELDEN_POSTER_SNAP clean=1 marker=w28r removed=0 runtime=4 bundles=0 err=0`（Boot #2 幂等 `clean=0`），`bg_png_err=0`、`CollectionsPoster ok=1`、`NBLibrary nil=0`，但锁屏 `frame-1.png` 仍为 **`0.71%` / 彩色 `0.00%`**，桌面 `frame-5.png` 仍为 **`21.37–21.38%` / 彩色 `0.90%`** — 实证排除了“旧 `RuntimeSnapshot-*` 缓存残留”假说。
  - **Boss 2（屏幕软键盘 — Managed Preferences + 旧用户 plist 删除成功，10% 分带仍 `0.0%`）**：Boot #1 `ELDEN_KBD_PREFS clean=1 marker=w28r managed_err=0 user_unlink=0`（Boot #2 `clean=0 managed_err=0 user_unlink=-1`），纯 `0x0c/0x01` Consumer Control（`kbd-gate=0`），但 Spotlight `frame-9.png` / `frame-10.png` 10% 分带实证 **`y=60%–90%` 仍为 `0.0%`**（仅 `y=90%–100%` 快捷栏 `63.3%`）。
  - **Boss 3（Wi-Fi 2/2 — Early-M1 缓存/重放 + `MHIcontrol=0x200` 保护均实机生效，但 `WBM_SUM src=0` 仍存在）**：2/2 实机触发 `EAPOL_M1_CACHE → EAPOL_M1_REPLAY` 且 `gen=1` 均通过 `EAPOL_PORT_RX gen=1 len=0x79 state=5 err=0`，2/2 `TX_CONTRACT` 与 Wave 28m PASS 逐位一致（`MHIcontrol=00000200 MHIstatus=00000201 wake=1`），2/2 `max_bss=32` 且 `TEARDOWN_CREDIT_ABORT` 打破 `stage=715`，但 2/2 `WBM_CONFIG` 仍为 `misc=000000c0 HP=0 TP=0`（`WBM_SUM src=0`），终态 `stage=717 error=-4 port=0 keys=0`（`RX=4 TX=2` / `RX=5 TX=1`）。

---

## 一、刷前门禁与提速刷机/恢复闭环

- `_relay\LOCK.json`：`IDLE_STOCK` → `IN_FLIGHT`（`Wave 28r Grand Merge`）→ Boot #2 一回 Fastboot 立刻先刷回 Stock Android 并完成 4 条串行 ADB 核验后置回 `IDLE_STOCK`（再离线解码 PNG 与分析日志）。
- 刷前 ADB 门禁（逐条串行）：`get-state = device`、`ro.boot.verifiedbootstate = green`、`dumpsys battery = 99% / 4468 mV / 28.5°C`。
- 刷前 Fastboot 门禁（逐条串行）：`battery-voltage = 4443 mV`、`battery-soc-ok = yes`。
- 提速 `flash_verified_boot.py`（`eb1b9d8`）刷机与回读校验：`edl_work\wave28r-20261205\flash\result.json` 与 `restore_stock\result.json` 均增量写入 `8,813` 变更扇区并全量回读 24,576 扇区 SHA256 100% 一致。

---

## 二、Wave 28r 2/2 连续冷启动总览

| 启动轮次 | 串口日志路径 | 大小 / 耗时 | 断流 / Panic / SError / SMMU | ENOSPC | UI RPC & PNG CRC32 | GPU `wait_max / lock_max / drain_max / total_max (us)` & `holders` |
| --- | --- | --- | --- | --- | --- | --- |
| **Boot #1** | `edl_work\wave28r-20261205\boot1\20261205-064132.bin` | `7,333,120 B` / `126.88s` | `0 / 0 / 0 / 0` | `0` | 10/11 ACK（Step 1 自动预览并发 `ERR rc=-3`），**15/15 PNG 100% CRC32 PASS** | `1,119 / 6,007 / 4,843 / 11,420`；`{3: 2 (957us), 5: 21 (6,211us)}`（**`holder=4 BoImport = 0`**） |
| **Boot #2** | `edl_work\wave28r-20261205\boot2\20261205-064458.bin` | `8,272,648 B` / `127.03s` | `0 / 0 / 0 / 0` | `0` | **11/11 ACK**，**17/17 PNG 100% CRC32 PASS** | `1,097 / 11,793 / 4,070 / 13,647`；`{3: 2 (920us), 5: 7 (14,241us)}`（**`holder=4 BoImport = 0`**） |

---

## 三、三大 Boss 与 GPU Track B 硬指标定量审计

### 3.1 Boss 1 — 壁纸 `RuntimeSnapshot` / `SnapshotBundles` 清理与像素审计

| 指标 | Boot #1 | Boot #2 | 对比黑底基线 (`0.71% / 21.38%`) |
| --- | --- | --- | --- |
| `ELDEN_POSTER_SNAP` | `clean=1 marker=w28r removed=0 runtime=4 bundles=0 err=0` | `clean=0 marker=w28r removed=0 runtime=0 bundles=0 err=0` | 首次真实删除 4 个 `RuntimeSnapshot-*` |
| `wallpaper_any_submounts` | `wp4=5/0 wp5=5/0 bg_err=0 bg_png_err=0 fg_err=0` | 同左 | PNG 穿透可读，`NBLibrary nil=0`，`CollectionsPoster ok=1` |
| 锁屏 `frame-1.png` | 非黑 `0.71%` / 彩色 `0.00%` / `luma=1.8` | 非黑 `0.71%` / 彩色 `0.00%` / `luma=1.8` | 仍黑底（未达彩色壁纸门槛） |
| 桌面 `frame-5.png` | 非黑 `21.37%` / 彩色 `0.90%` / `luma=49.4` | 非黑 `21.38%` / 彩色 `0.90%` / `luma=49.4` | 仍黑底（未达彩色壁纸门槛） |

### 3.2 Boss 2 — 屏幕软键盘 10% 高度分带像素审计

解码目录：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28r-20261205\boot1\frames\` 与 `boot2\frames\`：
- `ELDEN_KBD_PREFS`：Boot #1 `clean=1 marker=w28r managed_err=0 user_unlink=0`；Boot #2 `clean=0 marker=w28r managed_err=0 user_unlink=-1`。
- `ELDEN_BUTTON_PERSONALITY`：2/2 `add=1 score=10000 vid=0x17ef pid=0x5102 usage=0x0c,0x01 built-in=1 kbd-gate=0`。

| 分带区间 | Boot #1 `frame-9.png` (Spotlight) | Boot #2 `frame-9.png` / `frame-10.png` (Spotlight) | 说明 |
| --- | --- | --- | --- |
| `0–10%` | `53.2%` | `53.2%` / `53.2%` | 状态栏 + Spotlight 顶部 |
| `10–20%` | `60.7%` | `60.7%` / `60.7%` | Spotlight 搜索框 |
| `20–30%` | `44.6%` | `44.6%` / `44.6%` | Siri 建议区 |
| `30–40%` | `15.4%` | `15.4%` / `15.4%` | 建议区下沿 |
| `40–50%` | `32.7%` | `32.7%` / `32.7%` | 建议卡片 |
| `50–60%` | `19.0%` | `19.0%` / `19.0%` | 建议卡片下沿 |
| **`60–70%`** | **`0.0%`** | **`0.0%` / `0.0%`** | **软键盘键区（未达 `>50%` 门槛）** |
| **`70–80%`** | **`0.0%`** | **`0.0%` / `0.0%`** | **软键盘键区（未达 `>50%` 门槛）** |
| **`80–90%`** | **`0.0%`** | **`0.0%` / `0.0%`** | **软键盘键区（未达 `>50%` 门槛）** |
| **`90–100%`** | **`63.3%`** | **`63.3%` / `63.3%`** | **仅底部 Shortcut Bar** |

### 3.3 Boss 3 — Wi-Fi 2/2 指标明细（Early-M1 缓存/重放 + `MHIcontrol=0x200` 保护）

| 指标 | Boot #1 | Boot #2 |
| --- | --- | --- |
| `max_bss` / `RESCAN_ARM` | `32` / `0` | `32` / `0` |
| `EAPOL_M1_CACHE` → `EAPOL_M1_REPLAY` | `1` → `1`（`ready=0 up=0 bytes=0x71 gen=1` → `msg=1 bytes=0x63 TXready=1 up=1`） | `2` → `2`（同左） |
| `EAPOL_PORT_RX` | `2`（`gen=1 len=0x79 state=5 err=0`） | `3`（`gen=1 len=0x79 state=5 err=0`） |
| `TX_CONTRACT` | `bank=0x204 freq=0x1464 up=1 RSN=1 HTT=3.0x8a wake=1 MHIcontrol=00000200 MHIstatus=00000201` | 同左（与 Wave 28m PASS 逐位一致） |
| `UMAC_REWAKE` / `REJOIN_ARM` | `16`（`mhi=02000201`） / `3`（`gen=2..4`） | `16`（`mhi=02000201`） / `3`（`gen=2..4`） |
| `HANDSHAKE_STALL` / `TEARDOWN_CREDIT_ABORT` | `1` / `1`（`phase=6 cred=0 wait=0x0d`） | `1` / `1`（`phase=6 cred=0 wait=0x0e`） |
| `WBM_CONFIG` & `WBM_SUM` | `misc=000000c0 HP=0 TP=0` / `src=0 rsn=0 nAck=0 fwRel=0 rx=4` | `misc=000000c0 HP=0 TP=0` / `src=0 rsn=0 nAck=0 fwRel=0 rx=5` |
| 终态 `ELDEN_STATION` / `ELDEN_PORTABLE` | `stage=717 error=-4 failed=704 port=0 keys=0 RX=4 TX=2 EAPOL=4/2` / `state=629 wait=145` | `stage=717 error=-4 failed=704 port=0 keys=0 RX=5 TX=1 EAPOL=5/1` / `state=629 wait=102` |

### 3.4 GPU Track B — `BoImport` 锁外页钉住实证

- `BoImport`（`holder=4`）在 Boot #1 与 Boot #2 中均 **0 次**出现在 `ELDEN_GPU_PRESENT` 慢锁归因中（较 Wave 28o–28q 彻底消除 `BoImport` 持锁尖峰）。
- 剩余 `GPU_HOLDERS` 仅由 `holder=3`（`BoAlloc/Free`，`957 / 920 us`）与 `holder=5`（`Submit`，`6,211 / 14,241 us`）构成，`0` SMMU fault，`0` Panic。

---

## 四、全量防回归指标 2/2 逐项核验

| 核验项 | Boot #1 实测 | Boot #2 实测 | 判定 |
| --- | --- | --- | --- |
| `ENOSPC` / `ELDEN_STAGED_UNION` | `0 ENOSPC` / `stage=5 status=0` | `0 ENOSPC` / `stage=5 status=0` | **PASS** |
| Keystore 2 GiB | `refused=0` / `registered=1` | `refused=0` / `registered=1` | **PASS** |
| HKT 时区 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | `Asia/Hong_Kong ok=1` / `0` LA 重置 | **PASS** |
| 自动旋屏 & TearWait | `rc=-84 = 0` / sync `11/11 timeouts=0` | `rc=-84 = 0` / sync `47/47 timeouts=0` | **PASS** |
| Touch-DMA 铁律 | `attach=0 stage=5` / `stop error=0` / `edge=1,0,0,0` / `IOHIDEventDriver state=1e` / `AUHD=0` | `attach=0 stage=5` / `stop error=0` / `edge=1,0,0,0` / `IOHIDEventDriver state=1e` / `AUHD=0` | **PASS** |
| Metal 插件 & AMFI | `ELDEN_GPU_OWNER_LAUNCH accepted exact-cdhash=1` / `CollectionsPoster ok=1` / `NBLibrary nil=0` | `ELDEN_GPU_OWNER_LAUNCH accepted exact-cdhash=1` / `CollectionsPoster ok=1` / `NBLibrary nil=0` | **PASS** |
| 静音 / 触感 / 充电 / 电池 | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | `audio_out=0` / `max_gain=0/0` / `efcc=0 writes=0; charger SET=0` / `write_back_pmic=0` / `valid=0xfff` | **PASS** |
| Panic / SError / SMMU fault | `0 / 0 / 0` | `0 / 0 / 0` | **PASS** |

---

## 五、强制 Stock Android 恢复与绿锁熄屏验收（优先执行）

- **优先回刷校验**：Boot #2 一回 Fastboot 立刻使用提速版 `flash_verified_boot.py --write`（`edl_work\wave28r-20261205\restore_stock\result.json`）刷回官方 `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），增量写入 `8,813` 变更扇区并全量回读 24,576 扇区 SHA256 全一致（< 10s 完成）。
- **4 条独立 ADB 核验（逐条串行执行）**：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=97%`、`voltage=4413 mV`、`temperature=32.5°C`**（`USB powered: true, status=2`）
  4. `adb -s HA2A1PT2 shell input keyevent 223` → 已熄屏充电
- **硬件锁复原**：`_relay\LOCK.json` 已置回 `IDLE_STOCK`。
