# 文档入口

| 需要查什么 | 当前入口 |
| --- | --- |
| Devin worker 协同与交接 | [DEVIN-WORKER-WORKFLOW](DEVIN-WORKER-WORKFLOW.md) |
| 当前实机状态与唯一权威计划 | [PLAN](PLAN.md)（全项目唯一权威路线图）、[CURRENT-STATUS](CURRENT-STATUS.md)（Goal 16 `[H39b]/[H39c]`）、[Goal 16B 实证](evidence/goal16-sprint16b-h39b-report.md) |
| WSL 增量编译与双机构建 | [WSL-BUILD-STATUS](WSL-BUILD-STATUS.md) |
| FairPlay 支线唯一权威计划（SSOT） | [FAIRPLAY-PLAN](FAIRPLAY-PLAN.md)（`r23o` 王者荣耀实机进游戏 PASS、NX789J 全量审计差距清单、App Store 登录与离线构建批次，2026-12-23） |
| FairPlay 历史阶段文档（已由 `FAIRPLAY-PLAN` 取代） | [FAIRPLAY-LAN-INSTALL-AND-STATUS](FAIRPLAY-LAN-INSTALL-AND-STATUS.md)（`r23i` 历史现状与 LAN 流式安装方法论）、[Gate 2/3 清单](fairplay-gate2-build-and-gate3-checklist.md)、[2026-12-21 离线总账](fairplay-daytime-offline-plan-20261221.md)、[WP0 基线报告](fairplay-wp0-baseline-report.md) |
| Wi-Fi | [WIFI-STATUS](WIFI-STATUS.md)、[本机WMI格式](../drivers/EldenWifi/portable/station/OEM-WIRE.md)、[HTT/TCL数据路径](../drivers/EldenWifi/portable/station/OEM-TX-METADATA.md)（历史审核已归档：[SM8750审核](archive/20261130/SM8750-WIFI-REUSE-AUDIT-20261120.md)、[全组织复用审核](archive/20261130/UNIXNU-ORG-REUSE-AUDIT-20261115.md)） |
| 充电／双口／保护 | [CHARGING-STATUS](CHARGING-STATUS.md)、[双口接口契约](DUAL-INPUT-CONTRACT.md)（历史验收核对已归档：[20261119](archive/20261130/CHARGING-ACCEPTANCE-REVIEW-20261119.md)） |
| 用户态容量／卡顿 | [USER-GUI-STORAGE](USER-GUI-STORAGE.md)、[Data所有权](DATA-SEED-OWNERSHIP.md)、[INPUT-STATUS](INPUT-STATUS.md)、[显示拷贝](FRAMEBUFFER-WC.md)、[MEMORY-EXPANSION](MEMORY-EXPANSION.md) |
| 触控／用户态初始化来源 | [触控参考核对](TOUCH-REFERENCE-CHECK.md)、[About网络服务初始化](NETWORK-INITIALIZATION.md) |
| 蓝牙／共享无线电源来源 | [BlueTool生命周期](BLUETOOL-LIFECYCLE.md)、[WCN共享供电](WCN-SHARED-POWER.md)、[WLAN原生接入](WLAN-POWER-NATIVE.md)、[父时钟](WCN-PARENT-CLOCK.md) |
| 无人值守／真实回程来源 | [WCN停止](WCN-SHUTDOWN.md)、[PCI平台shutdown和物理fence](WIFI-PLATFORM-SHUTDOWN.md)、当前[Wi-Fi回程结果](WIFI-STATUS.md) |
| 从零复现／外部输入 | [CLEAN-BUILD](CLEAN-BUILD.md)、[CLEAN-INPUTS](CLEAN-INPUTS.md)、[REPRODUCIBILITY](REPRODUCIBILITY.md) |
| 目录／回收／恢复 | [MAINTENANCE](MAINTENANCE.md) |
| 板级刷机与工作台手册（跨仓） | `D:\Desktop\Git\Patch\Y700-Elden\doc\`（含 `GOAL-16-SSOT.md` / `FLASHING-RECOVERY-GUIDE.md`） |
| 历史审计与阶段归档 | [20261130归档](archive/20261130/)（外设可行性/交付核对/复用审计/充电核对）、[20261121原样历史](archive/20261121/README.md)、[pre-cleanup-20261111](archive/pre-cleanup-20261111/) |
| 2026-12-02 纯离线外设与系统调研 | [OFFLINE-RESEARCH-20261202](OFFLINE-RESEARCH-20261202.md)（76 仓同步、电量消失根因、手写笔、双马达波形、SpringBoard One-Shot、麦克风、DP Alt Mode、前后摄评估） |
| 实证JSON | evidence/各轮记录，区分hardware_tested与host/model |

当前入口不按日期逐段累加。新实证改写当前结论，旧材料留在对应历史文件或evidence；
不改历史JSON的原始路径／SHA，用维护迁移表解析。

本索引覆盖 `docs/` 根目录全部活跃主题文档（含主线与 FairPlay 支线）。`PLAN.md`、`CURRENT-STATUS.md`、`FAIRPLAY-PLAN.md` 和 `WIFI-STATUS.md` 给出当前
主线与支线结论；已完成阶段的历史审计与可行性探索已移入 `docs/archive/20261130/`（保留 Git 历史，不永久删除）。
冻结profiles与历史文档的字节/路径不改；新的实机结果只更新当前入口并新增独立evidence。
