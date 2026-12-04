# Wave 28j Mega-UX (`623bd71`) 2/2 无人值守实机冷启动与自动化触控验收报告

- **验收日期**：2026-12-05（+08:00）
- **目标设备**：Lenovo Y700 Elden (`TB322FC` / `HA2A1PT2`，严禁触碰 `BH905ND69G`)
- **待测 Commit**：`623bd71`（`codex/stage7-fast-present-outside-20261201`）
- **AVB 签名镜像**：`D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-13p822g-m2v-pr84-wave28j-ux-mega-fix-20261205\boot-signed-fullstack-13p822g-m2v-pr84-wave28j-ux-mega-fix.img`
  - **SHA256**：`d26bdc60cc20accb76dfaf30377506b3565e5065315f12b07c7345367f02f7cd`（刷写与整包回读 100% 匹配）
  - **Session**：`18c2bb76e85eb75b`
- **总体结论**：**2/2 实机冷启动 + 自动化免密解锁/打开设置 PASS（核心阻断全清，0 Panic / 0 SMMU fault / 0 SError，晋级最新实机冠军基线）**。
  - 彻底修复 Wave 28i 的 Keystore 2 GiB P0 阻断回归（`0 refused`、`AppleKeyStore` 注册成功，2/2 自动化 `swipe-up` 免密进桌面 + `tap-settings` 拉起 `Preferences`）；
  - `tzinit` 香港时区 HKT 彻底生效（`0` 次重置 `America/Los_Angeles`）；
  - 虚拟软键盘 HID 门控落地（`built-in=1 kbd-gate=1`，彻底消除 `before=12,1`）；
  - 黑壁纸 `FE iosurf nil (f=550/554)` 彻底清零（`0/0`）；
  - `kSrcSlots=32` 消除稳态映射淘汰（`map_us=0, miss=0, evict=0`），分段计时精准定位切页剩余尖峰来自 `lock_us + wait_us`；
  - Wi-Fi `EAPOL_M1_SKIP` 单飞去重生效（消除 3× M2 突发），但当前仍停在 `stage=716 EAPOL=4/0 TX=0 keys=0 port=0`（待下一波定位 M2 TX 未入队原因）；`PerfPowerService[73]` 仍各有 1 次 32 线程高水位抑制日志（无死锁/无崩溃）；
  - 本版镜像 `boot-args` 启用了 `elden-ui-replay=1`，未启用 GOP 串口帧回读（`ELDEN_FRAME_BEGIN` / `ELDEN_BAR_BEGIN` 为 0 帧，故无 PNG 像素统计）。

---

## 一、刷前健康门禁与刷机回读校验

| 检查项 | 命令（均单条独立执行） | 实测结果 | 门禁要求 |
| --- | --- | --- | --- |
| ADB 状态 | `adb -s HA2A1PT2 get-state` | `device` | `device` ✅ |
| AVB 绿锁 | `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` | `green` | `green` ✅ |
| 刷前电池 | `adb -s HA2A1PT2 shell dumpsys battery` | `81% / 4245 mV / 24.9°C` | `>=40%`, `<42°C` ✅ |
| Fastboot 电压（Boot #1 前） | `fastboot -s HA2A1PT2 getvar battery-voltage` | `4202 mV` | `>=3500 mV` ✅ |
| Fastboot SOC（Boot #1 前） | `fastboot -s HA2A1PT2 getvar battery-soc-ok` | `yes` | `yes` ✅ |
| 刷入 Wave 28j + 回读 | `flash_verified_boot.py --write` (`boot_a` delta `8813/8865` sectors) | `full_readback_sha256 = d26bdc60...f7cd` | 100% 匹配 ✅ |
| Fastboot 电压/SOC（Boot #2 前） | `getvar battery-voltage` / `getvar battery-soc-ok` | `4188 mV` / `yes` | `>=3500 mV` & `yes` ✅ |

---

## 二、2/2 串口采集与自动化触控闭环（`control.json`）

| 轮次 | 串口原始日志路径 | 字节数 / 行数 / 断流 | 自动化触控指令与 ACK 实证 |
| --- | --- | --- | --- |
| **Boot #1** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28j-20261205\boot1\20261204-170039.bin` | `407,690 B` / `7,213` 行 / `0` discontinuities | 1) `w28j-1` (`swipe-up`): `ELDEN ACK SWIPE_UP` + `ELDEN_UI_REPLAY swipe-up sent=25 error=0 release=0`<br>2) `w28j-2` (`tap-settings`): `ELDEN ACK TAP_SETTINGS` + `ELDEN_UI_REPLAY settings down=0 up=0 normalized=27285,12934` → 触发 `ELDEN_GPU_UC mount proc=Preferences ok=1`<br>3) `w28j-3` (`fastboot`): `ELDEN ACK FASTBOOT mode=quick-sync`，安全回 fastboot (`4188 mV`) |
| **Boot #2** | `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28j-20261205\boot2\20261204-170553.bin` | `294,890 B` / `5,503` 行 / `0` discontinuities | 1) `w28j-b2-1` (`swipe-up`): `ELDEN ACK SWIPE_UP` + `ELDEN_UI_REPLAY swipe-up sent=25 error=0 release=0`<br>2) `w28j-b2-2` (`tap-settings`): `ELDEN ACK TAP_SETTINGS` + `ELDEN_UI_REPLAY settings down=0 up=0 normalized=27285,12934` → 触发 `ELDEN_GPU_UC mount proc=Preferences ok=1`<br>3) `w28j-b2-3` (`fastboot`): `ELDEN ACK FASTBOOT mode=quick-sync`，安全回 fastboot (`4181 mV`) |

- **GOP 帧解码说明**：对 Boot #1 与 Boot #2 均运行了 `decode_frame_preview.py` 与 `decode_statusbar_preview.py`，输出均为 `[]`（0 帧）。核查实机 `boot-args` 确认本版镜像启用了 `elden-ui-replay=1`，未启用 GOP 串口帧回读参数，因此无解码 PNG 文件与像素统计。

---

## 三、Wave 28j 新特性与全套反回归硬指标（2/2 逐项核验）

| 验收维度 | Boot #1 实测 | Boot #2 实测 | 结论 |
| --- | --- | --- | --- |
| **Keystore 2 GiB 复活** | `refused=0`、`ELDEN_KEY_EVENTS registered AppleKeyStore notification service; state-client=2 key-operations=software`、`STATE=56`、`OP=32`、`ERR=20` (`last call=738 sel=31 0xe00002c7`) | `refused=0`、`registered=1`、`STATE=56`、`OP=32`、`ERR=19` (`last call=695 sel=31 0xe00002c7`) | **PASS (2/2)** |
| **`tzinit` 香港时区 HKT** | `ELDEN_BOOT timezone=Asia/Hong_Kong ok=1 err=0 zi_err=0 def_ok=1`；`localtime link invalid` / `America/Los_Angeles` = **0**；`launchd` 时间 `2026-12-05 01:01:19` | `ELDEN_BOOT timezone=Asia/Hong_Kong ok=1 err=0 zi_err=0 def_ok=1`；重置洛杉矶 = **0**；`launchd` 时间 `2026-12-05 01:06:34` | **PASS (2/2)** |
| **`coreduetd` 解禁 & `PerfPowerService`** | `coreduetd=enabled`，`SpringBoard` 零死锁；`PerfPowerService[73]` 仍 1 次 `crossed thread count high watermark (32)`（已抑制无崩溃） | `coreduetd=enabled`，`SpringBoard` 零死锁；`PerfPowerService[73]` 仍 1 次 32 线程高水位抑制 | **核心 PASS / 高水位待后续观察** |
| **虚拟软键盘 HID 门控** | `ELDEN_BUTTON_PERSONALITY vid=0x17ef pid=0x5102 usage=0x0c,0x01 built-in=1 kbd-gate=1`；`ELDEN_TOUCH_HID before=13,4 usage=13,4 built-in=1 integrated=1`；**`before=12,1` = 0** | 同左，**`before=12,1` = 0** | **PASS (2/2)** |
| **Wi-Fi EAPOL 单飞去重** | `en0 attached`、`bss=32`、`mgmt=157`、`CE=63/1755/63 dropped=0`；`EAPOL_M1_SKIP` 3 次 + `EAPOL_RX` 1 次（无 3× M2 突发）；终态 `stage=716 auth=1 assoc=1 RX=4 TX=0 EAPOL=4/0 keys=0 port=0`（无 `WBM_SUM`） | `en0 attached`、`bss=32`、`mgmt=140`、`CE=63/1343/63 dropped=0`；`EAPOL_M1_SKIP` 3 次 + `EAPOL_RX` 1 次；终态 `stage=716 RX=4 TX=0 EAPOL=4/0 keys=0 port=0` | **去重 PASS / M2 TX=0 待后续跟进** |
| **GPU `kSrcSlots=32` & 分段计时** | `accepted=128 declined=0 flips=128`；16 次 spike，全量 `map_us=0 miss=0 evict=0`；最大尖峰 `29660 us` (`lock=14295 map=0 submit=664 wait=14701 fence=789`)；`Preferences` / `CollectionsPoster` / `WidgetRenderer_Defa` 均 `ok=1` | `accepted=128 declined=0 flips=128`；22 次 spike，除首帧 `fence=8` 冷映射 `miss=1 map_us=7606` 外全量 `map_us=0 miss=0 evict=0`；最大尖峰 `17379 us` (`lock=8150 map=0 submit=463 wait=8766 fence=892`) | **槽位淘汰清零 PASS / 锁+等待尖峰已精准定位** |
| **黑壁纸 `sRGB` & `FE iosurf nil`** | `FE iosurf nil (f=550/554)` = **0**；`CollectionsPoster` GPU 挂载 `ok=1` | `FE iosurf nil (f=550/554)` = **0**；`CollectionsPoster` GPU 挂载 `ok=1` | **PASS (2/2)** |
| **自动旋屏 (`SscCodec` + `125Hz`)** | `rc=-84 = 0`、`max_abs_q16=2287636/10283018`、`hz=125 hooked=1`、`sent=3264/3264/7 err=0/0/0 cl=1/1/1 orient=5(face-up)` | `rc=-84 = 0`、`max_abs_q16=2287636/10283018`、`hz=125 hooked=1`、`sent=3429/3429/7 err=0/0/0 cl=1/1/1 orient=5(face-up)` | **PASS (2/2)** |
| **非阻塞 `ELDEN_TEAR_WAIT`** | 同步短忙等 `call=400 waited=88 timeouts=0`；`tearTimer` defer `384` 次 `max_us=5958 timeouts=72` | 同步短忙等 `call=352 waited=118 timeouts=0`；`tearTimer` defer `352` 次 `max_us=5943 timeouts=78` | **PASS (2/2)** |
| **触控 DMA & HID 树** | `DMA attach=0 stage=5 writes=2 held=1 poison=0`；`stop error=0 protocol-stage=8 platform-stage=5`；`edge=1,2,1,0`；`depth=2 IOHIDEventDriver state=1e`；`AUHD=0` | `DMA attach=0 stage=5`；`stop error=0 stage=8/5`；`edge=1,2,1,0`；`IOHIDEventDriver state=1e`；`AUHD=0` | **PASS (2/2)** |
| **静音 / 马达 / 充电 / 电池健康** | `audio_out=0`、`speaker_writes=0`；`has_limits=0 max_gain=0/0 starts=0/0 hw_writes=0`；`efcc=0 writes=0; charger SET=0`；`write_back_pmic=0`；`ELDEN_BATTERY_HEALTH_RO valid=0xfff err=0x0`、`max_cap_pct=98%` | 全部完全一致（`valid=0xfff err=0x0`、`max_cap_pct=98%`、`writes=0`、`SET=0`） | **PASS (2/2)** |
| **稳定性红线** | **0 Panic / 0 SMMU fault / 0 SError** | **0 Panic / 0 SMMU fault / 0 SError** | **PASS (2/2)** |

---

## 四、强制 Stock Android 恢复与绿锁熄屏验收

- **回刷 Stock 镜像**：`D:\Desktop\Git\Patch\Y700-Elden\signing\phase5_resign\boot_signed.img`（SHA256 `8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`），`flash_verified_boot.py --write` 写入并全量回读 100% 匹配（输出目录 `D:\Desktop\Git\Patch\Y700-Elden\edl_work\wave28j-20261205\restore-stock`）。
- **4 条独立 ADB 核验（全部单条执行）**：
  1. `adb -s HA2A1PT2 shell getprop sys.boot_completed` → `1`
  2. `adb -s HA2A1PT2 shell getprop ro.boot.verifiedbootstate` → `green`
  3. `adb -s HA2A1PT2 shell dumpsys battery` → **`level=77%`、`voltage=4186 mV`、`temperature=29.3°C`**（`USB powered: true`, `status: 2` 充电中）
  4. `adb -s HA2A1PT2 shell input keyevent 223` → exit `0`（已熄屏）
- **硬件锁释放**：`D:\Desktop\Git\Patch\Y700-Elden\_relay\LOCK.json` 已复原为 `IDLE_STOCK`（`owner_agent: "none"`, `active_wave: "NONE"`）。
