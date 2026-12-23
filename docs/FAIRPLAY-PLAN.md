# Y700 Elden FairPlay 支线唯一权威总计划（FAIRPLAY-PLAN · SSOT）

> **更新日期**：2026-12-23 01:28 HKT（Batch 1–6 通宵离线构建完成，`r23p` 候选镜像 4/4 AVB 全绿待明晚上机）
> **适用范围**：Lenovo Legion Y700 四代（`TB322FC` / `HA2A1PT2` / `SM8750P` / iPadOS 17.7.11 `21H461` / XNU `10063` / ARM64 / 4KB 页）独立工作树 `D:\Desktop\Git\Patch\Y700-Elden\worktrees\y700-fairplay-pager-spike`
> **权威声明**：本文档为 FairPlay 支线（`FP-01..FP-05`、`NO-RISK-IPA`）**唯一权威状态与执行计划（SSOT）**。同目录旧阶段文档（`FAIRPLAY-LAN-INSTALL-AND-STATUS.md`、`fairplay-gate2-build-and-gate3-checklist.md`、`fairplay-daytime-offline-plan-20261221.md`、`fairplay-wp0-baseline-report.md`）仅保留历史记录，结论冲突时一律以本文档为准。

## 1. 当前实机基线与里程碑（`[CODE-VERIFIED]`）

### 1.1 `r23o` 历史性实机通关（2026-12-22 晚）
- **实机验证结果**：在 `HA2A1PT2` (`slot a`) 刷入 `r23o` 并调用 `POST http://192.168.68.55:17777/sync?reset=1` 后，点击官方加密版**《王者荣耀》（`com.tencent.smoba`）零崩溃启动并成功进入游戏**（0 份 `smoba-*.ips` 崩溃日志；游戏内画面渲染问题归属主线 GPU/Metal 分支，不属 FairPlay 支线）。
- **内核分页器实时遥测（`GET /diag`）**：
  - `ELDEN_FPDEC_STATUS ok reg=3/512 pages=3 rec_bytes=96 hit=2 miss=3 dec=2 err=0 idem=3 unreg=0`
- **`TestFlight` 行为定性**：`TestFlight_encrypted.ipa` 返回精确的 `error: key_mismatch`（其 SINF `user=0x650b6edc` 与主号 `raw16` 凭据所属 Apple ID 不同），验证了密文 `priv` 解密校验路径工作正常，也直接暴露出当前**单凭据槽位**无法同时服务多 Apple ID 已购 App 的缺口（见 Batch 1 `U3` / Batch 2 `D3`）。
- **设备安全状态（2026-12-23 00:50 HKT）**：`HA2A1PT2` 已通过 `flash_verified_boot.py --restore-stock-for-charge` 全校验恢复 Stock Android 绿锁充电（`signing\phase5_resign\boot_signed.img`，`SHA-256: 8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`，`Verified boot_a and reset HA2A1PT2`）；Sony `BH905ND69G` 与 GT-I9100 未触碰。

### 1.2 实机产物清单（`edl_work\efp-b1-20261219\`）

| 产物 | 精确字节 / 摘要 | 备注 |
| --- | --- | --- |
| `boot-signed-efp-r23p-h32-110g-165hz-full-lan-fwsinf-batt10-redwood-private.img` | `100,663,296 B`，`SHA-256: 915c10570523b4e85ace2ee9a8fb8240608700b5bb5ca45055b023b5f7a4d631`，`session=0db264242a4560fa` | **2026-12-23 离线新候选（`[EXPERIMENT-PENDING]`）**：`gzip=38,230,944 B`（距 `38,350,000 B` 余 `119,056 B`）/ `gpuaddon=19,046,400 B` / `FAT_FREE=8,628,224 B` / `avb_props_match_stock=true` / `trustcache_count=25`（全升序）；含 Batch 1 `r6` + Batch 2 `laninstalld-r2` + Batch 3 `K1–K4` + Batch 6 `EldenAppleUsbXdci` SMMU 锁序修复 |
| `fpdec_y700-ios-arm64-r6` | `88,528 B`，`CDHash=6eebe0994b29bf9b0940d5a950188d06a50793bd`，`SHA-256: 9163918184b58f30a058eb4ea98ca9a0cd5f446a04f125df0250a3fc343aabb6` | **Batch 1 完成**：`U1–U10` 全量落地；宿主 gcc+clang ASan/UBSan **11/11 PASS**（0 warnings） |
| `elden-laninstalld-ios-arm64-r2` | `88,544 B`，`CDHash=2e3c8596c1b4f32a398d3e0a806d5dbb15044ff8`，`SHA-256: 152d22748cb421d847bfad4f6a78f05dd251e498064707bd4b28694fc7db3304` | **Batch 2 完成**：`/private/var/db/elden-fp-creds/` 多账号原子写 + 自动种入 `builtin_testflight.cred` + `POST /cred` 后自动 `sync-apps` + 统一 manifest |
| `elden-fairplayd-ios-arm64-r9-slim` | `3,881,632 B`，`CDHash=ef736910b359c8d499c13019cba0bb2ae14d861e`，`SHA-256: 531f6ea8d1b0bd6b6cd4ff9b50c2782854a3b333bfa2a270ccd6842727a22e5f` | Go `D2/D4` 离线构建产物（`go test ./...` 100% PASS）；因 `r9-slim` 比 `r8-slim` 大 `927 KB` 会致 `gzip=38,601,513 B` 超 UEFI 上限，故 `r23p` 的 `elden-fairplayd-sync` 复用 `r8-slim` |
| `r23p` 内核 `entry/kernel.macho` | `67,289,192 B`，`SHA-256: 24aa0a6f8a5cc88f1ba3a5b5582ee3e199623ac68615689fb58c40da03a4073a` | **Batch 3 + Batch 6 完成**：`EldenFairPlayKernel.o` (`K1–K4`) + `EldenAppleUsbXdci.o` (4/4 COEX + SMMU 锁序修复) + `r23n` `batt10` PMIC + 34 kexts 预链 |
| `boot-signed-efp-r23o-h32-110g-165hz-full-lan-fwsinf-batt10-redwood-private.img` | `100,663,296 B`，`SHA-256: e1b4fe17a35699abc20c7bba1eb76919d849f10d5b372c14ce8b2c689b80ced3`，`session=f1a25e4315abd190` | `gzip=38,230,250 B` / `gpuaddon=19,045,952 B` / `FAT_FREE=8,628,224 B`（严格低于 UEFI 硬上限 `gzip <= 38.3 MB`、`gpuaddon <= 19.1 MB`） |
| `fpdec_y700-ios-arm64-r5-redwood` | `88,128 B`，`CDHash=5f28be072f2016ffb2ed2d387f442856b316cb71` | 移植 `validate_priv_clear_atoms()` + Path 1/Path 2、`init_identity_decode()`、`has_custom_decode`、`name_trim_len` 遇首个 `\0` 截断；宿主 9/9 PASS |
| `elden-fairplayd-ios-arm64-r8-slim` | `2,954,240 B`，`CDHash=0e868c172fc93e2cd011388a8c7a0592cb4a2698` | 含 `scanner.go` 父 `.sinf` 继承支持 embedded `*.supf` |
| `elden-laninstalld-ios-arm64` | `88,464 B`，`CDHash=f1fb57dc82f7e40d75f0e3dc5becd4adcf4907ef` | 注：`r23i` 历史文档记录的 `87,936 B` 为旧版快照，当前磁盘实存 `88,464 B` |
| `repack_r23o.py` | `6,381 B` | `NGPUADD2` 容器热替换 `bin/fpdec_y700` + TrustCache mod 24 升序重排（`ver=2 ecnt=3`，~8s） |
| `signing\phase5_resign\boot_signed.img` | `SHA-256: 8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890` | Stock Android 绿锁回滚基线 |

### 1.3 工作树边界与硬红线
- **唯一改动目录**：`D:\Desktop\Git\Patch\Y700-Elden\worktrees\y700-fairplay-pager-spike`、`edl_work\` 与 WSL `Ubuntu-22.04`。
- **严禁事项**：严禁修改 `D:\Desktop\Git\UniXNU_elden`；严禁 `git commit` / `git push`；严禁写入 `C:`；严禁触碰 `*_砸壳.ipa`（严格 `NO-RISK-IPA`）；严禁记录/提交密码、OTP、keybag/凭据内容、Apple 私有二进制或 `libunicorn.a`。
- **暂缓事项**：蓝牙 UI 转圈（`ELDEN_BT_RUNTIME prepared=1 error=0`）归属独立蓝牙支线；USB `05ac:12ab` `lockdownd` 配对（`UserDeniedPairingError`）继续由 5GHz Wi-Fi LAN `:17777` 绕过。

## 2. NX789J（`research/nx789j-hakios-ios26`）全量源码审计差距总账（`[CODE-VERIFIED]`）

以下全部条目经三路独立源码逐行比对核实，行号与符号均对照当前磁盘源码精确校准。

### 2.1 Batch 1 — `fpdec_y700` 用户态核心修补与硬化（`U1–U10`，**100% 离线可构建与宿主验证**）

| ID | 优先级 | Y700 现状（精确位置） | NX789J 参考（`userland/redwood_fpdec.{h,c}`） | 风险 / 改造动作 |
| --- | --- | --- | --- | --- |
| **U1** | **P0** | `userland/fpdec_y700/fpdec_y700_core.c:298-308` 对 `FPSENR2` 字段（`+8/+12/+48/+52`）误用 `rd_be32` | `redwood_fpdec.c:881-891` 使用 `rd_le32` | **字节序 Bug**：会导致 `FPSENR2` 模型解析 `ver/mlen/user_id/key_id` 错乱，必须改为 `rd_le32` |
| **U2** | **P0** | `fpdec_y700_core.c:313-321` 接受 `4176 B` `FPSENR1`/`FPS26A4`，但未校验 `ver == 1u`、`mlen == 4176u`、`len <= 8192`，也未调用 `validate_byte_permutations()` | `redwood_fpdec.h:35`, `redwood_fpdec.c:854-872, 881-922` 校验 16x256 双射置换表与长度上限 | 损坏或非双射模型表会被静默接受；补齐头校验 + `validate_byte_permutations()` |
| **U3** | **P0** | `fpdec_y700_main.c:205-248` 仅接受单个 `<cred>` 位置参数；`fpdec_y700_core.c:434-436` selector 不匹配直接报 `FPDEC_ERR_KEY_MISMATCH` | `redwood_fpdec.c:2002-2021, 3588-3634, 4796-4810` 支持 `--cred-dir`（最多 32 个，`<8hex>_<8hex>.cred`）+ 两遍 `select_cred_for_sinf`（先精确 selector 匹配，再无 selector 兜底） | **解决 TestFlight 与王者荣耀双账号共存的根因**；保留 `--cred` 向后兼容 |
| **U4** | **P1** | `fpdec_y700_core.c:349-396` 递归解析 SINF（depth<=4），无单根 `sinf` 全长覆盖、无 atom 唯一性、无 `priv_len == 360 + righ_len`、`righ_len in [80,256] && %8==0`、`trailer in {0,8}` 全零、`len <= 1 MiB` 检查 | `redwood_fpdec.c:1013-1091` `find_unique_atom` + 严格尺寸/尾部零字节检查 | 防止畸形/重复 atom 绕过校验 |
| **U5** | **P1** | `fpdec_y700_core.c:605-621` 仅判 `!arch->has_sig_sha1`，未把全零 `sig_sha1` 视作缺席，且无 `32 MiB` 签名上限 | `redwood_fpdec.c:1735-1763` 全零 `sig_sha1` 跳过 + `sl->slice_size` + `RW_FPDEC_MAX_SIG_BYTES` (32 MiB) | 避免合法但 `sig_sha1` 全零的 v3 SUPF 误报绑定失败 |
| **U6** | **P1** | `fpdec_y700_core.c:324-327` `hex32` 无 `len <= 128` 上限，用 `isspace()` | `redwood_fpdec.c:936-940` 限长 `<= 128 B`，仅裁剪 `' ','\t','\r','\n'` | 收紧输入边界 |
| **U7** | **P1** | `fpdec_y700_core.c:533-603` 缺少 `CPU_TYPE_ARM64` 检查、`(csz & 3) == 0`、重复 `LC_ENCRYPTION_INFO_64`/`LC_CODE_SIGNATURE`、`cryptid == 1`、`cryptoff` 页对齐与下界、`crypt` 与 `sig` 重叠检查、`pos == sizeofcmds`、FAT `off >= fat_hdr_end`/`sz > 0`/slice 互不重叠/重复 `(cpu,sub)` 拒绝 | `redwood_fpdec.c:1521-1710` 全套 Mach-O/FAT 两遍校验 | 消除解析器越界与多 slice 歧义 |
| **U8** | **P1** | `fpdec_y700_kernel.c:91-101, 160-175` 批量注册遇到**首个** ARM64 加密 slice 就 `break`（但已有逆序回滚） | `redwood_fpdec.c:3021-3095` 注册全部加密 slice（注：NX789J 无中途回滚） | 改为注册全部 ARM64 加密 slice，同时**保留 Y700 更强的逆序回滚机制** |
| **U9** | **P2** | 仅接受单个 `<supf>`；`fpdec_supf_find_arch` 会回退掩码 `cpu_subtype & 0x00FFFFFFu` | `redwood_fpdec.c:1203-1315` 支持 `SUPF v3+v5` 交叉核验并合并 v3 `sig_sha1`，精确 subtype 匹配 | 补齐可选 `--supf-v3` 交叉验证 |
| **U10** | **P2** | `fpdec_y700_main.c:44, 211-244` 用 `fopen`/`ftell`（无 `O_NOFOLLOW`/`O_NONBLOCK`/`fstat`）、无 UAPI 结构体 `_Static_assert`、`register-exec-status` 硬编码 `sleep(25)` | `redwood_fpdec.c:89-93` `_Static_assert(96/32/80)`、`O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC`、`POSIX_SPAWN_CLOEXEC_DEFAULT` | 防符号链接/FIFO 阻塞，并使延迟参数可配置 |

### 2.2 Batch 2 — 守护进程 / LAN 安装器 / 打包脚本 / LaunchDaemon（`D1–D5`，**100% 离线可构建**）

| ID | 优先级 | 现状与精确问题位置 | 改造动作 |
| --- | --- | --- | --- |
| **D1** | **P0** | **三路 manifest 路径分裂**：`userland/fairplayd/org.unixnu.elden.fairplayd.plist:12` 用 `/private/var/mobile/EldenFP/manifest.json`；`userland/laninstalld/elden_laninstalld.c:30` 与 `scripts/kernel/pack_efp_fpdec_boot.py:110,117` 用 `/private/var/db/elden-fairplayd-manifest.json`；`pack_efp_fpdec_boot.py:122` (`rebuild` 模式) 用 `/usr/libexec/fairplayd-manifest.json` | 全部统一为 `/private/var/db/elden-fairplayd-manifest.json` |
| **D2** | **P0** | **`appregd` CLI 参数分裂**：`userland/fairplayd/lan_installer.go:292` 传 `--register-app`；`userland/laninstalld/elden_laninstalld.c:461,680` 传 `--register-package` | 统一对齐实机验证通过的 `--register-package` |
| **D3** | **P0** | **单凭据覆盖 + 非原子写入 + 不自动同步**：`elden_laninstalld.c:26-27,240-245,499-521` 与 `lan_installer.go:29,57,74-81,395-413` 仅支持单一 `/private/var/db/elden-user.cred`（直接 `O_TRUNC` / `os.WriteFile` 覆盖，且 `POST /cred` 后不触发 `sync-apps`） | 升级为多账号凭据池 `/private/var/db/elden-fp-creds/`（支持 `?name=<8hex_user>_<8hex_key>.cred` 或自动命名，向后兼容 `/private/var/db/elden-user.cred`）；采用 `tmp + fsync + rename` 原子写并在 `POST /cred` 后自动触发 `sync-apps` |
| **D4** | **P1** | `scanner.go` / `container_sync.go` / `pack_efp_fpdec_boot.py:111,118` 仅传单个 `--cred` | 全链路接入 `--cred-dir /private/var/db/elden-fp-creds`（并回退 `--cred`） |
| **D5** | **P2** | `org.unixnu.elden.fairplayd.plist` 缺少 `StandardOutPath` / `StandardErrorPath` | 补齐 `/private/var/log/elden-fairplayd.{out,err}.log` 便于实机排障 |

### 2.3 Batch 3 — 内核 `EldenFairPlay` 强化与条件补丁（`K1–K6`，**K1–K5 离线可构建；K6 实机门控**）

> **严禁回退的 Y700 现有优势（`[CODE-VERIFIED]`）**：`patches/xnu/elden-fairplay/EldenFairPlayKernel.c` 已领先 NX789J 实现 ① `EFP-C1` split typed/raw 分配器（`kalloc_type`/`kalloc_data`）、② `EFP-C2` `retired_entries` 延迟扣减预算（NX789J 在 unregister 时提前释放存在并发超额风险）、③ `EFP-C3` per-attach retained `EldenFpBinding`（`1024` 上限、fail-closed）、④ `01-vm-apple-protect-kern-memory-error.patch`、⑤ `hw.elden_fp_stats` 只读 sysctl 与编译期/启动参数默认关闭。以下改动全部叠加在现有优势之上。

| ID | 优先级 | 精确位置 | 改造动作 | 离线/实机 |
| --- | --- | --- | --- | --- |
| **K1** | **P1** | `EldenFairPlayUapi.h:56-58` 仅允许 `ELDEN_FP_FLAG_REPLACE`，导致 `EldenFairPlayKernel.c:167` 拒绝已实现的 `HAKIOS_FP_FLAG_ZERO_IV`（`EldenFairPlayCore.h:90-92,1635,1701`） | 暴露 `ELDEN_FP_FLAG_ZERO_IV` (`1u << 1`) 并更新 `ELDEN_FP_VALID_FLAGS` | 离线可构 |
| **K2** | **P1** | `EldenFairPlayKernel.c:296-306` 严格要求 `VATTR_IS_SUPPORTED(&va, va_fsid)` | 移植 `hakios_fairplay.c:210-217` 的 3 行 `vfs_statfs(vnode_mount(vp))->f_fsid.val[0]` fallback | 离线可构 |
| **K3** | **P1** | `EldenFairPlayUapi.h:89` 注释称 `cpu_type == 0` 为“未来预留”，但 `EldenFairPlayCore.h:2299-2305` 已实现 `cpu_type == 0` 批量注销 | 对齐 UAPI 注释契约并在 host 测试中覆盖 `cpu_type == 0` 批量注销 | 离线可构 |
| **K4** | **P2** | `EldenFairPlayKernel.c:60,601` `ELDEN_FP_BUDGET_BYTES = 16 MiB`（NX789J 为 `64 MiB`） | 评估提升至 `64 MiB` 以支撑超大游戏加密段（保留 `retired_entries` 延迟扣减模型） | 离线可构 |
| **K5** | **P2** | `EldenFairPlayKernel.c` 并发与边界检查 | 复核 `copyin` 前 `page_count` 上限保护及 `elden_fp_crypt_end` 中 `binding->magic` 原子清理 | 离线可构 |
| **K6** | **条件** | `research/nx789j-hakios-ios26/patches/xnu-12377/{csops-entitlements-blob-t59,csops-teamid-entitlement-fallback,ubc-subr-pac-null-t58,vfs-hide-jb-apps}.patch` | **严禁盲目移植 `miniamfi`/`MiniSandbox`**（Y700 使用真 Apple `AMFI` + `Sandbox.kext`）；仅当 App Store 实机触发缺失 DER/TeamID/PAC NULL 或 `/var/jb` 检测时按需接入 | 实机门控 |

### 2.4 Batch 4 — 宿主自动化测试套件移植（`T1–T3`，**100% 离线可跑**）
- **T1 (`test_fairplay_fpdec_host.py` 精选门禁)**：clang+gcc 双编译器 ASan+UBSan、纯 Python AES-128/`fairplay-decrypt` SHA-256 对账（Thin 16K/32K、FAT32、FAT64、priv=448/440、SUPF v3/v5、raw16/hex32/FPSENR2/FPSENR1）、多凭据 `--cred-dir` E2E、8 线程 TSan 压测。
- **T2 (`test_fpdec_hardening_host.py` 精选门禁)**：畸形 Mach-O/FAT 拒绝、sig-binding fail-closed、16x256 置换表校验、FIFO/symlink `O_NOFOLLOW` 拒绝。
- **T3 (`test_hakios_fairplay_core_host.py` 精选门禁)**：`verify_zero_on_free` 释放前零化校验、FIPS-197 AES/MD5/SHA-1/SHA-256 边界长度 KAT、FAT64 双 slice + `unregister_inode`、`ZERO_IV`、8 线程 TSan 并发压测。

## 3. Stage B — App Store 登录与系统兼容栈（`A1–A4`，支线尚未完成项）

> **核心风险提示**：NX789J 目标为 **iOS 26.6.2 (`23G90`, `arm64e`)**，而 Y700 为 **iPadOS 17.7.11 (`21H461`, `arm64`)**。必须严格区分**离线可交叉编译/准备**与**必须实机验证 ObjC 符号/偏移/在线认证**的边界。

| ID | 模块 | NX789J 源码位置 | iPadOS `21H461` 兼容风险 | 离线可做 vs 实机必需 |
| --- | --- | --- | --- | --- |
| **A1** | **本地 Anisette 守护进程** (`redwood_anisetted`) | `userland/redwood_anisetted.mm` (3,297 行), `userland/redwood_anisette_util.h` (383 行), `patches/apple-auth-store-v1-md.patch` (`store_dsid`), `com.redwood.{anisetted,sapd}.plist` | 监听 `127.0.0.1:6969`，零 Apple 私有二进制（C++20 `apple-auth` + MbedTLS）；默认身份串为 `Mac OS X;26.6;25F84`，plist 路径 `/private/var/hakios_sapd/...` 需适配 Y700 | **离线**：编译 `apple-auth`(+`store_dsid` patch)+MbedTLS+`redwood_anisetted` (`arm64`, iOS 17 SDK)、跑 `redwood_anisette_util.h` 单测、准备 plist；**实机**：首次在线 GSA/Store provisioning 与 Apple ID 2FA |
| **A2** | **`MiniAppleCredentialManager`** | `patches/xnu-12377/added/iokit/Kernel/MiniAppleCredentialManager.cpp` + `MiniAppleCredentialManagerCore.h` | **澄清**：这是内核 IOKit DRCS v2 锁屏密码服务，**不是**用户态 App Store 守护进程；不阻塞 App Store 登录主线 | 按需评估（与锁屏/Keychain 联动时再立项） |
| **A3** | **App Store 注入库** (`inject_store26.m` -> `libredwood26_store.dylib`) | `userland/inject_store26.m` (14,793 行), `scripts/pack/pack_t155_full_platform.py:1402` | 挂钩 15 个商店/账号进程（`AppStore`/`appstored`/`akd`/`itunesstored`/`accountsd`/`installd` 等）及 `127.0.0.1:8099/sign`；包含大量 iOS 26 专有 ObjC 类（`ACDDatabaseInitializer`、`FKPaymentTransactionProcessor`、`PDCloudStoreContainer._queue_canInitializeContainer`、`ISAMSBagShim`、`NSPPrivateAccessTokenFetcher`） | **离线**：按 iPadOS 17 SDK 裁剪最小登录+下载子集（`akd`/`appstored`/`itunesstored` + anisette bridge）并编译；**实机**：验证 `21H461` 真实 ObjC selector、TrustCache 注入与登录下载流程 |
| **A4** | **安装器兼容注入库** (`inject_fp26.c` -> `libredwood26_fp.dylib`) | `userland/inject_fp26.c` (1,774 行) | 含 `MIFileManager` HFS→APFS 伪装、`clonefile`→copy、`validateSinfWithError:` 旁路与 `redwood_anisetted` kqueue req 唤醒；**高危点**：`MIFileManager` 结构体硬编码偏移 `0x420` | **离线**：`-DRW_FP26_HOST_TEST` 宿主验证 + 交叉编译；**实机**：核实 `21H461` `MobileInstallation` 偏移与是否需要（Y700 已是真 APFS，重点仅在 `validateSinf` / req 唤醒） |

## 4. 今晚离线构建推荐批次（明晚一次性上机测 `r23p`）

| 批次 | 覆盖项 | 预计耗时 | 产物与验收门禁 | 推荐顺序 |
| --- | --- | --- | --- | --- |
| **Batch 1** | `fpdec_y700` `U1–U10` + 宿主测试 `T1–T2` | ~25 min | 新版 `fpdec_y700-ios-arm64-r6`（LE 修复 + 置换表校验 + `--cred-dir` 多账号池 + 严格 SINF/Mach-O/FAT + 全 slice 注册），ASan/UBSan + TSan 全绿 | **必做 #1** |
| **Batch 2** | `fairplayd` / `laninstalld` / `pack_efp_fpdec_boot.py` / plist `D1–D5` | ~25 min | 统一 manifest 路径 + `appregd --register-package` 对齐 + 多账号原子 `/cred` 池 + 自动 `sync-apps`；`go test ./...` + C 交叉编译全绿 | **必做 #2** |
| **Batch 3** | 内核 `K1–K5` + 宿主测试 `T3` + WSL 增量重链 | ~20 min | `ZERO_IV` + `vfs_statfs` fallback + `cpu_type==0` 契约 + 预算评估 + `verify_zero_on_free`/TSan 宿主全绿 | **推荐 #3**（可选） |
| **Batch 4** | 打包 `r23p` 候选镜像 + 4/4 AVB 校验 | ~5 min | `boot-signed-efp-r23p-*.img`，严格满足 `gzip <= 38.3 MB`、`gpuaddon <= 19.1 MB`、TrustCache 升序与 AVB 4/4 PASS | **收口必做** |
| **Batch 5 (Stage B 预研)** | `A1` `redwood_anisetted` 离线交叉编译与 `redwood_anisette_util.h` 单测（不塞入 `r23p` 主包，避免撑爆 UEFI 38.3 MB 上限，明晚经 LAN 推送测试） | ~30 min | `redwood_anisetted-ios-arm64` + `com.redwood.anisetted.plist` 独立产物 | **加餐可选** |
