# `[H35e]-110g` 实机验真检查表（待 `HA2A1PT2` 空闲后执行）

> **当前状态**：`hardware_qualified: false`（100% 纯离线构建、ASan/UBSan 单测与 AVB 验签就绪；严禁在隔壁 GB6 冲榜持有设备锁期间刷机）。
>
> **唯一目标设备**：`HA2A1PT2` / `TB322FC`（严禁碰 Sony `BH905ND69G` / `COM19` / `I9100`）。
>
> **回滚基线**：Stock Android `signing\phase5_resign\boot_signed.img`（`sha256=8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`，AVB `1738713600/0/3`，验完必须恢复绿锁并完成 4 命令 ADB 复核）。

---

## 0. 刷机前置检查（每轮必做）

- [ ] 确认 `_relay/LOCK.json` 为 `IDLE_STOCK` 且隔壁任务已释放 `HA2A1PT2`。
- [ ] 先在 `COM13` 启动 `elden_usb_console.py --listen --expect-session <SESSION>`，再调用 `tools/device/flash_verified_boot.py --write` 刷入 `boot_a`（写前新鲜电压 `>= 3500 mV`、`battery-soc-ok: yes`、全像读回 SHA-256 核对）。
- [ ] **原厂 80% / 40–60% 电池保护开关预检（`armadaos-freedom` PR #312 `f64ebd0031` 脚注）**：`ChargePolicy` 与 `elden_bypass_arbitrate()` 在试验 A（`efcc=0`）与试验 B（`efcc=1`）下不会读取或清除原厂 `PMIC GLINK owner=32778 GET 0x60 prop=29/30`（TB322FC 独立保护开关：`en*100000 + low*1000 + high`，如 `176080`=`en=1, 76/80%`、`140060`=`en=1, 40/60%`）。刷机前必须在 Stock Android 确认「80% / 40–60% 电池保护」处于**关闭**状态，并在进入 UniXNU 后记录 `prop=29/30` 读数，防止原厂固件独立置 `charging_enable=0` 干扰净充或真旁路判定。
- [ ] 确认串口启动出现 `ELDEN_BYPASS_ARB` 与 `ELDEN_CHARGER_EFCC_GATE`，且 **0 GPU_FAULT / 0 SMMU_FAULT / 0 Panic**。

---

## 1. 试验 A：标准版 `boot-signed-h35e-110g-165hz-full.img`（`efcc=0`）

**重点验证**：低电量（~30% SOC）单插短边 9V PD 快充解锁、瓦数与温升，根治 `H35c` `percent=32 / mv=3742 / pd=0` 掉电。

- [ ] **物理接线**：**仅短边插入 9V PD 充电器**（长边拔出不接 PC；记录适配器型号与外接电流表读数）。
- [ ] **准入门禁核验（串口日志）**：
  - [ ] `ELDEN_BYPASS_ARB active=0 reason=0 efcc_req=0 ctrl_req=0 efcc_on=0 ctrl_on=0 conflict=0`
  - [ ] `ELDEN_CHARGER_EFCC_GATE efcc=0 ... charger SET=0`（默认 100% 只读）
  - [ ] `ELDEN_PD_BOOT phase=6 error=0 pulse=0 high=1 single=1 ... restored=1`（短边单口直通，**无需**热脉冲、`UsbIcl 500 mA` 或 `port[0]` 在线）
  - [ ] 无 `3.8V / 40%` 误拦：在 `SOC=30..35%`、`V >= 3.50V`、`10.0°C <= T <= 42.0°C`、`|\Delta V_{FG1,FG2}| <= 200 mV` 下正常放行。
- [ ] **功率与温升采样（连续 ≥ 3 分钟）**：
  - [ ] 确认已按 §0 关闭 Stock Android 80%/40–60% 电池保护并记录 `GET 0x60 prop=29/30`（若跨真实 80% SOC 循环验收，必须同时核对独立保护开关 `en` 位与阈值，仅设 `80/75` 未开开关时原厂固件仍可能继续充电）。
  - [ ] 记录 `ELDEN_BATTERY published ... net-charging=? usb-mv=? usb-ma=? ibus-ma=? usb-w=? usb-mw=? pd=?`
  - [ ] 记录 `ELDEN_BATTERY_DIAG ... fg1_mv=? fg2_mv=? fg1_ma=? fg2_ma=? wls_mv=? wls_ua=? usb_mv=? usb_ua=? bp_mode=0 efcc_ua=13000000`
  - [ ] 与外接 USB 电流表对比（预期短边单口 PD 自然跑 `~14–16 W` 量级，而非双口 SDP `500 mA` 限幅）。
  - [ ] 核实双电芯压差 `|fg1_mv - fg2_mv| <= 200 mV`，电池温度 `< 45.0°C`、CPU 温控墙 `85.0°C` 正常。

---

## 2. 试验 B：旁路试验版 `boot-signed-h35e-110g-165hz-bypass-trial.img`（`efcc=1 efcc-stop=20 efcc-resume=15`）

**重点验证**：区分“仅禁充”还是“MM8013 双路电流 `≈ 0 mA` 而 `wls_ua` 承接整机负载的真旁路”。

- [ ] **物理接线**：短边接 9V PD 充电器，可选双口对照（长边 PC 抓 `COM13` 日志）。确认初始 SOC `> 20%`（高于 `efcc-stop=20`）且 `T < 42.0°C`。
- [ ] **互斥仲裁核验**：
  - [ ] 确认 `GET 0x60 prop=29/30` 未处于启用态（否则 `charging_enable=0` 可能由原厂保护阈值触发而非 `efcc=1` 真旁路）。
  - [ ] `ELDEN_BYPASS_ARB active=1 reason=1 efcc_req=1 ctrl_req=0 efcc_on=1 ctrl_on=0 conflict=0`
  - [ ] 确认未同时向 `0x31 prop=10` 与 `0x61 prop=28` 双写。
- [ ] **旁路进入与 IOPMPowerSource 上报**：
  - [ ] `ELDEN_FCC_LIM send=1 act=1 val=0 fault=0x0 ...`
  - [ ] `ELDEN_FCC_LIM ack=1 req=0 ret=0 dirty=1 ... bp_mode=1 efcc_ua=0`
  - [ ] `ELDEN_BATTERY published ... external=1 raw-ext=1 net-charging=0`（系统 UI 保持外接电源态且 `IsCharging=false`）
- [ ] **真旁路判定（连续采样 ≥ 60 秒 / ≥ 12 周期）**：
  - [ ] 观测 `ELDEN_BATTERY_DIAG` 中的 `fg1_ma`、`fg2_ma`、`wls_mv`、`wls_ua` 与外接电流表：
    - 若 `fg1_ma ≈ 0 mA` 且 `fg2_ma ≈ 0 mA`（`±50 mA` 波动），同时 `wls_ua` 稳定承接整机负载 → **真旁路通过**。
    - 若 `fg1_ma / fg2_ma` 持续明显负电流（电池仍显著放电）而 `wls_ua ≈ 0` → 判定为**仅禁充（非真供电旁路）**，如实记录，不得宣称真旁路通过。
  - [ ] 核验 `ELDEN_VOTE fcc_1` 显示 `plat=0` 或对应原厂聚合值。

---

## 3. 试验 C：故障安全回滚与 `StepChgJeit` 恢复核验

- [ ] **拔线 / 停机触发回滚**：
  - [ ] 触发正常回程 `fastboot`（或拔除短边 PD 适配器后复插）
  - [ ] 验证串口输出 `ELDEN_FCC_LIM send=1 act=restore val=13000000` 与 `ack=1 req=13000000 ret=0 dirty=0 restore_fcc=0`
  - [ ] 验证串口输出 `ELDEN_FCC_RESTORE_28 send=1` 与 `ack=1 ret=0 restore_28=0`
  - [ ] 验证 `ELDEN_VOTE fcc_1` 恢复 `winner=StepChgJeit`、`plat=13000`（原厂温控接管未破坏）。
- [ ] **（按需，绝不人为加热）超温 / 低电边界确认**：确认代码门禁与日志显示 `temp >= 42.0°C` / `|fg1-fg2| > 200 mV` / `SOC < 10%` 均已在 ASan/UBSan 主机单测验证 100% 回滚 `13A + SET28=1`。
- [ ] **Stock Android 绿锁恢复**：
  - [ ] `flash_verified_boot.py --write` 刷回 `boot_signed.img`（`8b8e72...65890`）
  - [ ] 4 命令 ADB 验证：`ro.boot.verifiedbootstate=green`、`ro.boot.vbmeta.device_state=locked`、`dumpsys battery`（确认 `Charge counter` / `status` / `temperature` 正常、充电恢复正常）、`uptime`。

---

## 4. 严禁事项复核

- 严禁直写 SC8541 / SC7603 / MM8013 / AW35615 底层寄存器。
- 严禁发送 UCSI `SET_SINK_PATH`（`0x14` / `0x1c`）。
- 严禁在 USB 2.0 High-Speed（`descriptor-ma=500`）下伪造 `900 mA` `USB_ICL`。
- 严禁假设或创建 `/sys/class/power_supply/battery/bypass_setting`。
