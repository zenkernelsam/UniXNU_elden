# GB6 + PIXREG 通用全自动 ATE 脚本指南 (`scripts/gb6_ate_runner.py`)

本脚本将 `goal14-gb6-perf-sprint` 实机冲榜中验证通过的整套闭环（**ADB 安全准入 → 挂串口 → 验签刷机 → 自动解锁/定位/点击 Geekbench 6 → 轻量轮询防丢包 → 拉取 `history.db`/诊断/Perfetto → Safari 冒烟 → 自动回程恢复 Stock Android 16 绿锁 + 4 项 ADB 核验**）收敛为单一参数化 CLI：[gb6_ate_runner.py](../scripts/gb6_ate_runner.py)。

## 前置口径与安全边界
- **考核口径（报告必填）**：Stock Android 16 基线（`lab/records/geekbench6-android-20261226/`）为 **Geekbench `6.7.1`**（`SC 3,105 / MC 9,823 / GPU Vulkan 24,443`），iPadOS 为 **Geekbench `6.7.2`**。
- **硬设备锁**：仅允许 `--serial HA2A1PT2`，严禁操作 Sony `BH905ND69G` / `COM19` / `I9100`。
- **硬安全墙**：`--min-soc` 默认 `30%`（禁止 `< 10%`），`--min-mv` 默认 `3500 mV`，`--max-temp-c` 默认 `38.0°C`（禁止 `>= 45.0°C` 电池硬墙）；全流程仅刷 `boot_a` 并做全像读回 SHA 核验。
- **不触碰受保护文件**：仅调用 `tools/device/elden_usb_console.py` 与 `tools/device/flash_verified_boot.py`。

## 常用命令

```powershell
# 1. Dry-run 校验 manifest、SHA、session 与安全阈值（不触碰设备）
python scripts\gb6_ate_runner.py --mode gpu `
  --manifest D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-h35-gb6-sprint\gb6w103-m62\manifest-gb6w103-m62.json `
  --variant 165hz-full --dry-run

# 2. 单跑 GPU (Metal) + 拉取 Perfetto trace + Safari 冒烟 + 自动恢复 Stock 绿锁
python scripts\gb6_ate_runner.py --mode gpu `
  --manifest ...\gb6w103-m62\manifest-gb6w103-m62.json `
  --variant 165hz-full --pull-gpu-diag

# 3. 单跑 CPU (SC/MC)（含 SplashBoard 校准坐标与 25s 负载检测自动补点行中心）
python scripts\gb6_ate_runner.py --mode cpu `
  --manifest ...\gb6w103-m62\manifest-gb6w103-m62.json `
  --variant 165hz-full

# 4. 同一次开机连跑 CPU + GPU
python scripts\gb6_ate_runner.py --mode both `
  --manifest ...\gb6w103-m62\manifest-gb6w103-m62.json `
  --variant 165hz-full --pull-gpu-diag

# 5. 跑 120hz-pixreg-bench（默认等待连续 2x 21/21 PIXREG PASS，遇 FAIL/FAULT 立即退回）
python scripts\gb6_ate_runner.py --mode pixreg `
  --manifest ...\gb6w103-m62\manifest-gb6w103-m62.json `
  --variant 120hz-pixreg-bench --pixreg-passes 2

# 6. 复用已开机 iPadOS 会话直接跑分（跳过重刷与重启）
python scripts\gb6_ate_runner.py --mode cpu --live-session `
  --manifest ...\gb6w103-m62\manifest-gb6w103-m62.json `
  --ip 192.168.68.54 --run-dir ...\gb6w103-m62-run

# 7. 离线解析任意 history.db 并对照 Android 16 基线百分比
python scripts\gb6_ate_runner.py --mode parse-db --db ...\gb6-history-final.db

# 8. 应急手动恢复 Stock Android 16 绿锁
python scripts\gb6_ate_runner.py --mode restore-stock --reference-image ...\boot-signed-...img
```

## 关键工程设计（源自冲榜踩坑）
1. **轻量 1 KB 元数据轮询**：跑分期间每 10 秒仅查询 `:17777/app-data?bundle_id=com.primatelabs.ios.geekbench6` 目录列表（检测 `history.db` `size/mtime` 变化）及 15 秒一次 `/health` 保活，避免频繁拉取 `2.8 MB` SQLite 拖垮 Wi-Fi。
2. **SplashBoard 精确校准坐标 + 自动补点**：`orient=4`（landscape-right）下 `Run CPU/GPU Benchmark` 蓝字中心为 `(11963, 29701)`（对应 `2388×1668` 像素 `x=0.094, y=0.365`）；CPU 模式若 25 秒内 `ELDEN_CPU_GOV` 未见高负载，自动补点整行中心 `(11963, 16384)`，避免偶发误触。
3. **自动方向检测与双方向兜底**：读取串口 `ELDEN_MOTION_HID orient=...` 选择 `landscape` / `portrait`；若首方向未完成则自动切换另一方向重试。
4. **`try ... finally` 强保障恢复 Stock 绿锁**：即使跑分超时或中途异常，只要已成功刷机就会自动发送 `fastboot` 并恢复 `signing/phase5_resign/boot_signed.img`（`SHA 8b8e72dad85a65d3...`），同时输出完整 `summary.json`（含 `GPU_FAULT`/`SMMU_FAULT`/`status:53`/`WATCHDOG` 计数、CPU `pm`/`tc>=105`/`ts` 统计与 GPU DCVS 限频采样）。

## 产生物目录结构（`--run-dir`）
- `console.out.log` / `usb-console/`：完整 `COM13` 串口日志
- `flash-log-1/` / `stock-restore-log/`：`flash_verified_boot.py` 验签刷机与读回审计日志
- `pre.db` / `poll.db` / `gb6-history-final.db`（含 `-wal`/`-shm`）
- `health.json` / `diag.json` / `net-diag.json` / `crashes.json` / `crashes_post_safari.json`
- `gpu-diag.txt` / `gpu-trace.json`（指定 `--pull-gpu-diag` 时拉取）
- `summary.json`：结构化跑分 + 遥测 + 版本差声明
