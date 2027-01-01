# Y700 Elden FairPlay 支线唯一权威总计划（FAIRPLAY-PLAN · SSOT）

> **更新日期**：2026-12-29 20:55 HKT（Stage B 已推进至 **`r26l-stageb`** 离线就绪 `SHA-256: 215f675170373dc89cec91155be516aa473f84dd1e483a58a42a313c46ba7298`，待设备跑分释放后实机抓取 `buyProduct` #1/#2 差异定位 HTTP 500；同步完成 **2026-12-29 上游三仓（红魔哥 `nx789j-hakios-ios26`、`UniXNU/AppleAuthStore` `#5–#10` + Open PR `#12`、`UniXNU/AppleKeyStoreState` `#12–#13`）最新待吸收清单入账**，见第 6 节）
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
| **`boot-signed-efp-r24b-h33c-110g-s36k-165hz-full-lan-fwsinf-redwood-private.img`** | `100,663,296 B`，`SHA-256: 4303a9c1adea06faf3f77ab81a279cc0707a588a012ca096a1e339e3774e3c28`，`session=57e58983e7ade953` | **2026-12-24 今晚首选实机候选（`[EXPERIMENT-PENDING]`）**：基于主线 **`W51-S36k + H33c-110g`**（`7f4cad8`，横屏渲染 bug 彻底修复 + 9V PD / 1.5A USB_ICL + 全部 10 份 12/24 H33c 驱动归档）+ FairPlay `fpdec r6` + `laninstalld r2` + 内核 `K1–K4` + USB SMMU 锁序修复；`gzip=38,241,688 B`（距 `38,350,000 B` 余 `108,312 B`）/ `gpuaddon=19,057,400 B` / `FAT_FREE=8,613,888 B` / `avb_props_match_stock=true` / `trustcache_count=25`（全升序） |
| `stage-b-appleauthstore/libunixnu_apple_auth_store-ios17-arm64-4k.dylib` | `471,744 B`，`CDHash=f772cb395585f318cf28359b47773a1be958ea28`，`SHA-256: 2336ef55c2dd77c3c7abb6154ea2914fd72397ba6fde3a86911c058bbb2aa205` | **Stage B 独立产物（`[CODE-VERIFIED]`）**：`UniXNU/AppleAuthStore` (`f10880f`) 交叉编译 Y700 `arm64-apple-ios17.0` / `pagesize=4096`（`hashes=110+2`，ad-hoc 签名，未塞入 `r24b` 以保护 UEFI 38.35 MB 上限） |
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

### 3.1 `UniXNU/AppleAuthStore`（`research/AppleAuthStore` @ `f10880f`, MPL-2.0）深度吸收对照表（2026-12-24 `[CODE-VERIFIED]`）

`UniXNU/AppleAuthStore` 已将原先分散在 NX789J 中的 `inject_store26.m` + `redwood_anisetted` + `FairPlayPager` + XNU 注入补丁整理为面向**原生 stock AMFI / Sandbox / APFS** 的统一开源组件库（与 Y700 架构 100% 契合）。逐模块吸收结论如下：

| 模块 | `UniXNU/AppleAuthStore` (`f10880f`) | Y700 现状对比 | 吸收与炼化决议 |
| --- | --- | --- | --- |
| **1. 内核分页器** (`kernel-pager/FairPlayPager.c` + `FairPlayPagerCore.h`) | `/dev/unixnu_fp`、`unixnu-fp-pager=0/1`、32 MiB 预算、每次 page-fault 持 `lck_rw_lock_shared` 拷 224B 快照 | Y700 `EldenFairPlayKernel.c` 已有 `EFP-C1` split typed/raw、`EFP-C2` `retired_entries` 延迟扣减、`EFP-G2` **0-锁热路径 `page_decrypt`**、64 MiB 预算、`efp=0/1/3` | **保持 Y700 内核分页器领先架构**，不回退为 shared-lock 快照模式 |
| **2. 统一兼容注入库** (`compat/AppleAuthStoreCompat.mm` 15,359 行 + `compat_policy.h` 611 行) | 单库 `/usr/lib/libunixnu_apple_auth_store.dylib` 覆盖 Keychain `akpu->cku`、AuthKit/Anisette (`.icloud.com` + `.icloud.com.cn`)、`mobileactivationd`、App Store/AMS/Mescal、`installd` 同步解密、iCloud/APNs/Passwords；**`f10880f` 新增 IOKit 三态 `AppleSEPManager`+`FairPlayIOKit` 探测**（无硬件 SEP 时即使 `fp-pager=0` 也保持 FairPlay IPC guard 生效） | Y700 现有 `drivers/EldenAppleIdCompat/dylibs/{EldenAppleID,EldenActivation,EldenLocation}.mm` 仅覆盖基础 9 路径，缺完整 Store/iCloud/APNs/Keychain 与非 SEP IOKit 探测 | **已完成 Y700 `arm64-apple-ios17.0` / `pagesize=4096` 零报错交叉编译**（`471,744 B`，`CDHash=f772cb395585f318cf28359b47773a1be958ea28`），作为 Stage B 独立产物暂存 `edl_work/efp-b1-20261219/stage-b-appleauthstore/` |
| **3. XNU 注入与 AMFI-90 补丁** (`patches/xnu/apple-auth-store-inject.patch`) | `ios-auth-compat=1` (23 进程) + `ios-store-compat=1` (25 进程) 共 48 个平台进程；**冒号追加 `DYLD_INSERT_LIBRARIES=`**（不覆盖已有变量）；`__mac_syscall('AMFI', 90)` 按 `csblob_get_platform_binary` + 精确 `csblob_get_identity` 置 `flags |= 0xbfULL` | Y700 `EldenCompatInject.c` 仅 9 路径且靠 `ELDEN_P_LCOMPAT` 位 | **Stage B 直接吸收**：将 `EldenCompatInject.c` / XNU 注入层升级对齐 48 进程白名单、冒号追加与精确 `csblob_get_identity` 门控 |
| **4. XNU `csops` XML 回退补丁** (`patches/xnu/csops-entitlements-teamid.patch`) | ad-hoc 重签用户 App 缺 `csb_os_entitlements`/`cd_teamid` 时从已校验嵌入式 XML 回退提供 `CS_OPS_ENTITLEMENTS_BLOB` 与 `CS_OPS_TEAMID`（不动 `CS_PLATFORM_BINARY`） | Y700 尚未合入（原计划 `K6` 条件项） | **Stage B 按需合入**：当 App Store 下载/重签后第三方 App 查询自身 TeamID/Entitlements 失败时直接合入 |
| **5. 本地 Anisette 守护进程** (`anisetted/` + `scripts/build-anisetted.py`) | `unixnu_anisetted.mm` + `apple-auth v0.1.3` (+`store-v1-md.patch`) + MbedTLS 3.6.2 + `kqueue` `.fpdec_req_*` 热唤醒；**已定位构建坑点**：`build-anisetted.py:125` 硬编码 `-DCMAKE_OSX_ARCHITECTURES=arm64e`，Y700 需改为 `arm64` | Y700 已有 `fpdec_y700 r6` + `laninstalld r2` 解决离线/LAN 安装，缺本地 `:6969` Anisette | **Stage B 下一离线批次**：修 `build-anisetted.py` 架构参数为 `arm64`，在 CiscoMac 交叉编译 `unixnu-anisetted`（独立于 boot.img，通过 LAN 推送到 `/usr/libexec/` 测试） |
| **6. 宿主 ASan+UBSan 测试** (`tests/test_*.c`) | 5 项宿主测试（Linux 需 `-D_POSIX_C_SOURCE=200809L`） | 已在 WSL 实跑：`test_anisetted_http` / `test_absinthe_nac` / `test_fairplay_pager` / `test_compat_policy` **4/4 PASS**（`test_fpdec_crypto` 在 ASan 下 exit 139 待查栈大小） | 纳入 Stage B 回归门禁 |

## 4. 今晚离线构建推荐批次（明晚一次性上机测 `r23p`）

| 批次 | 覆盖项 | 预计耗时 | 产物与验收门禁 | 推荐顺序 |
| --- | --- | --- | --- | --- |
| **Batch 1** | `fpdec_y700` `U1–U10` + 宿主测试 `T1–T2` | ~25 min | 新版 `fpdec_y700-ios-arm64-r6`（LE 修复 + 置换表校验 + `--cred-dir` 多账号池 + 严格 SINF/Mach-O/FAT + 全 slice 注册），ASan/UBSan + TSan 全绿 | **必做 #1** |
| **Batch 2** | `fairplayd` / `laninstalld` / `pack_efp_fpdec_boot.py` / plist `D1–D5` | ~25 min | 统一 manifest 路径 + `appregd --register-package` 对齐 + 多账号原子 `/cred` 池 + 自动 `sync-apps`；`go test ./...` + C 交叉编译全绿 | **必做 #2** |
| **Batch 3** | 内核 `K1–K5` + 宿主测试 `T3` + WSL 增量重链 | ~20 min | `ZERO_IV` + `vfs_statfs` fallback + `cpu_type==0` 契约 + 预算评估 + `verify_zero_on_free`/TSan 宿主全绿 | **推荐 #3**（可选） |
| **Batch 4** | 打包 `r23p` 候选镜像 + 4/4 AVB 校验 | ~5 min | `boot-signed-efp-r23p-*.img`，严格满足 `gzip <= 38.3 MB`、`gpuaddon <= 19.1 MB`、TrustCache 升序与 AVB 4/4 PASS | **收口必做** |
| **Batch 5 (Stage B 预研)** | `A1` `redwood_anisetted` 离线交叉编译与 `redwood_anisette_util.h` 单测（不塞入 `r23p` 主包，避免撑爆 UEFI 38.3 MB 上限，明晚经 LAN 推送测试） | ~30 min | `redwood_anisetted-ios-arm64` + `com.redwood.anisetted.plist` 独立产物 | **加餐可选** |

## 5. Stage B 实机推进与社区 131 仓深度吸收总账（2026-12-27 `[CODE-VERIFIED]`）

### 5.1 Stage B 当前实机水位与 `r25t-stageb` 待测候选
- **已实机通关（`r25m` → `r25r` → `r25s`）**：
  - `unixnu-sapd-s2`（`:8099`，Unicorn + Apple Music Android `libCoreFP.so`/`libstoreapi.so`）实机 `sap_ready=true`，App Store `amp-api-edge` / `amp-api-search-edge` 全程 HTTP 200，`mescal signData` `20 -> 501 B`。
  - `r25r-stageb` 通过 `method_getTypeEncoding()` 守卫的 `MIUserManagement` + `IXApplicationIdentity` Personal Persona 兼容，**100% 清零 `IXErrorDomain:56` / `MIInstallerErrorDomain:191` / `NSCocoaErrorDomain:4097`**；`appstored` 成功生成 `kbsync`（`212 B`）并命中 Apple `MZBuy.woa/wa/buyProduct`。
  - `r25s-stageb` 实机验证 vphone（iOS 26）的 4 个 `SPKPaymentSheet` selector 在 iPadOS `21H461` 上全部未命中（`spk=0 scene=2`），确认 `21H461` 走 PassKit（`PKPaymentAuthorizationCoordinator` → `passd` → `PassbookUIService`）在无 SEP 硬件上必然失败并返回 `AMSErrorDomain:6 / 10 (Payment Sheet Failed)`（`MZCommerce.ConfirmPaymentSheet.Auth`，`akd -7075/-7013`）。
- **明早首选实机候选（`r25u-stageb`，`OFFLINE PASS`，严禁在主线释放刷机权前刷机）**：
  - 镜像：`edl_work/efp-b1-20261219/boot-signed-efp-r25u-stageb.img`（`100,663,296 B`）
  - `SHA-256`：`f2be2174912f93b398e9303c5def930fac984704a3ab97dee2edce686a25bc67` | `session=52a5689323f663a2`
  - `entry/kernel.macho`：`6acb3aca52062e375654ad2b5b3cab1c8215f586bc964824ab1b0a029c92df71`（增量合入 **`csops-entitlements-teamid.patch`**，`kern_proc.o` `360,488 B` 0 FP/SIMD / 0 mod_init，保留 48 进程注入 + AMFI-90 `0xff` + `EldenFairPlayKernel` 0-锁 Pager）
  - `DYLIB_CDH`：`152924325d2fe04f7a66114b99654c68d3b23df4`（`AMSPaymentSheetTask perform` 旁路 + `MIExecutableBundle`/`MIInstallableBundle` `method_getTypeEncoding` 守卫与 armed 诊断日志）
  - `gzip=36,708,452 B`（上限 `38,350,000`，余 `1,641,548 B`）| `gpuaddon=17,550,400 B` | `fat_free=10,121,216 B` | `avb=True` | `trustcache_count=25`
  - `org.unixnu.anisetted.plist`（`EnablePressuredExit=false` / `JetsamPriority=100` / `ThrottleInterval=1`）+ `org.unixnu.sapd.plist`（`ThrottleInterval=1` 收紧对齐）
  - 上一候选 `r25t-stageb`（`414877e8...`）保留作为纯 dylib 对照回滚点。

### 5.2 `r25t-stageb` 现有方案 vs. 社区 `AppleAuthStore` + 内核 Pager 整合矩阵

> 分类标准：**`可直接复用`**（与 Y700 `21H461`/arm64/4KB 架构兼容或可直接移植代码/参数）｜**`需按 iPadOS 17.7.11 (21H461) 核对符号`**（源自 iOS 26 需在 `21H461` DSC/实机确认 selector/偏移）｜**`暂不需要`**（Y700 已有更强实现或当前阶段不阻塞）。

| 模块 / 能力 | 社区权威源码路径 | `r25t-stageb` 现有状态 | 整合判定 | 吸收落地动作与约束 |
| --- | --- | --- | --- | --- |
| **1. 内核态透明逐页 FairPlay Pager** | `research/AppleAuthStore/kernel-pager/FairPlayPager.c`；`research/buhuo666-xiaomi-pad5-nabu-ipad-os/docs/fairplay-pager-nabu.md` | Y700 `EldenFairPlayKernel.c` 已领先实现 `EFP-C1/C2/G2` **0-锁热路径 `page_decrypt`** + 64 MiB 预算 + `efp=0/1/3`（保留磁盘 `cryptid=1`/CMS/CD/Entitlements/TeamID） | **`暂不需要`（保留 Y700 领先实现）** | 不回退为 `lck_rw_lock_shared` 快照模式；继续保留 `efp=0` 逃生开关与 `01-vm-apple-protect-kern-memory-error.patch` |
| **2. `vm_apple_protect` 返回 `KERN_MEMORY_ERROR`** | `research/AppleAuthStore/kernel-pager/patches/vm-apple-protect-decrypt-err.patch` | Y700 已内置 `01-vm-apple-protect-kern-memory-error.patch`（防 `KERN_ABORTED` 缺页死循环） | **`可直接复用`（已落地对齐）** | 保持现状，合并主线时确认不丢失 |
| **3. `csops` 重签 App Entitlements / TeamID 回退** | `research/AppleAuthStore/patches/xnu/csops-entitlements-teamid.patch`（`bsd/kern/kern_proc.c`） | 尚未合入 Y700 XNU（原 `K6` 条件项） | **`可直接复用`** | **Stage B2 必合入**：从已校验嵌入式 XML 提取 `CS_OPS_ENTITLEMENTS_BLOB` 与 `CS_OPS_TEAMID`（`com.apple.developer.team-identifier` / `application-identifier` 前缀），修复重签 App 的 Keychain Access Groups / App Groups / Push 权限，且绝不伪造 `CS_PLATFORM_BINARY` |
| **4. XNU 48 进程注入 + 冒号追加 `DYLD_INSERT_LIBRARIES` + AMFI-90** | `research/AppleAuthStore/patches/xnu/apple-auth-store-inject.patch` | Y700 `EldenCompatInject` 已覆盖核心 Store/Auth 进程，待完整核对 iCloud/APNs/passd 列表 | **`可直接复用`** | 对齐 `ios-auth-compat=1` (23) + `ios-store-compat=1` (25) 进程白名单、冒号追加环境变量、`csblob_get_identity` 精确门控；**红线**：`appstored` 保持干净，严禁注入 fpkb7/fprecon/fpcap（Nabu 踩坑） |
| **5. `AMSPaymentSheetTask` 支付弹窗旁路** | `research/vphone-icloud/guest/AnisetteRemote.tweak/AnisetteRemote.m` (`ARInstallPaymentSheetFix`) | `r25s` 实测 `SPKPaymentSheet` 在 `21H461` 上 `spk=0`；`r25t` 已改为直接 hook `-[AMSPaymentSheetTask perform]` 返回合成 `AMSPaymentSheetResult` | **`需按 iPadOS 17.7.11 (21H461) 核对符号`** | `r25t` 实机验证 `perform` 旁路是否推进到 IPA 下载或触发 `AMSAuthenticateTask` 密码框；vphone `SPKPaymentSheet` 仅留作兼容兜底 |
| **6. App Store Variant B 下载改写 + `.sinf` 透传 + `installd` 80% 同步解密重签** | `research/nx789j-hakios-ios26/docs/fairplay_appstore_guide.md`；`userland/inject_store26.m`、`inject_fp26.c`；`research/AppleAuthStore/compat/AppleAuthStoreCompat.mm` | `AppleAuthStoreCompat_diag.mm` 已内置 `AppInstallDownloadTask`/`AppInstallInstallTask`/`MIExecutableBundle validateSinfWithError:`/`MIInstallableBundle finalizeInstallationWithError:`，尚未在实机触发到 80% 阶段 | **`需按 iPadOS 17.7.11 (21H461) 核对符号`** | 待 `r25t` 冲过 `buyProduct` 后实机核验 `AppInstallDownloadTask`/`AppInstallInstallTask`/`MIInstallableBundle` selector 命中情况；**严禁照搬 `inject_fp26.c` 的 `MIFileManager` `0x420` 硬编码偏移**（Y700 已是真 APFS） |
| **7. `21H461` 同版无 SEP 激活与 Keychain 最小钩子** | `research/ios-on-switch-lmao/drivers/SwitchAppleID/SwitchActivation.mm`、`SwitchAppleID.mm` | `AppleAuthStoreCompat_diag.mm` 已有 `DeviceType`/`GestaltHlpr` + `SecItem*` 钩子 | **`可直接复用`** | 吸收 Switch `21H461` 实证黄金准则：**`MGCopyAnswer` 仅在 image 0 重绑定 GOT，绝不触碰 `dyld_shared_cache` `__DATA_CONST` 页**；`SecItemAdd`/`SecItemUpdate` 剥离 `kSecAttrTokenID`/`kSecAttrAccessControl`；`ACDKeychain`/`ACDKeychainManager` + `ISAMSBagShim` + `AMSUserAgent` 已在 `21H461` 同版验证 |
| **8. `anisetted` / `apsd` / `cloudd` Jetsam 调优红线** | `research/nx789j-hakios-ios26/docs/icloud_apns_guide.md`；`research/AppleAuthStore/anisetted/org.unixnu.anisetted.plist` | 当前 `org.unixnu.anisetted.plist` 需核对 Jetsam 键；`apsd`/`SecureBackupDaemon`/`ckdiscretionaryd` 尚未调优 | **`可直接复用`** | **硬红线**：`unixnu-anisetted` 必须设 `EnablePressuredExit=false`、`JetsamPriority=100`、`ThrottleInterval=1`（防被 Jetsam SIGKILL 引发 `AKAnisetteError -8025`）；阶段 C 启用 iCloud/APNs 时将 `apsd` / `SecureBackupDaemon` / `ckdiscretionaryd` Jetsam 上限从 `24 MiB` 提至 `48 / 32 MiB`（防 `apsd` RSS ~`26.6 MiB` 被杀） |
| **9. iCloud / GSA / Keychain `akpu→cku` / `cloudd` HTTP/3 / `cdpd` / `akd cmd=100`** | `research/AppleAuthStore/compat/AppleAuthStoreCompat.mm`；`research/nx789j-hakios-ios26/docs/icloud_apns_guide.md` | `AppleAuthStoreCompat_diag.mm` 已携带全部源码逻辑，但 iCloud/APNs 进程尚未纳入 Stage B 主测范围 | **`需按 iPadOS 17.7.11 (21H461) 核对符号`** | Stage C 推进 iCloud 时启用：对齐 GSA/`*.icloud.com`/`*.icloud.com.cn`/`cloudd` 四元组（`X-MMe-Client-Info`、`X-Mme-Device-Id`、`X-Apple-I-Provisioning-Device-Id`、`X-Apple-I-MD-LU`）消 `HTTP 401` 死循环；Keychain `akpu`→`cku`；`cloudd` 禁 `icloud-content.com` HTTP/3；`akd` 仅屏蔽 `cmd=100`（`AKPushMessageCommandShowLoginCode`）消 `-8004`；`cdpd` 拦截非 SEP 修复弹窗 |
| **10. 独立 `apsd` + `apns_identity.p12`（`0600`）推送身份** | `research/AppleAuthStore/scripts/mint_macos_apns_identity.sh`；`compat/AppleAuthStoreCompat.mm` (`APSIdentityUtilities` / `APSKeychainClientIdentityProvider`) | 尚未铸造设备专属 `.p12`（零秘密入库红线） | **`需按 iPadOS 17.7.11 (21H461) 核对符号`** | Stage C 按需执行：在关 SIP 的 macOS VM 用 `mint_macos_apns_identity.sh`（空密码 + 兼容 PBE）铸造 `apns_identity.p12`，设备上 `chown 501:501 && chmod 0600`，核验 `21H461` `apsd` 的 `APSIdentityUtilities` / `APSKeychainClientIdentityProvider` selector |
| **11. `e2e` 抓包/导入实操坑与 `key_id` 1–8 枚举** | `research/buhuo666-xiaomi-pad5-nabu-ipad-os/analysis/fairplay-store-port-20261210/HANDOFF-20261212-FULL.md`；`research/AppleAuthStore/scripts/fairplay/probe_export.go` | Y700 已有 `fpdec_y700 r6` + 多账号凭据池 `/private/var/db/elden-fp-creds/` | **`可直接复用`** | 若需为新 Apple ID 提取 16B `credential.bin`：① `e2e` 进程必须在生成 `kbsync` 到 `FPImportDiversityBag`/`FPImportKeybag` 全程存活（中途重启必报 `-42052`）；② `probe_export` 必须枚举 `key_id ∈ 1..8`（备用号 SINF 常见 `key_id=8`，仅查 `1..2` 会 `0 hits`） |
| **12. `vphone-icloud` / `apple-auth` 辅助参考** | `research/apple-auth`；`research/vphone-icloud/docs/FAIRPLAY-DEVICE.md` | Y700 `unixnu-anisetted` 已基于 `apple-auth` + `store-v1-md.patch` 编译通过 | **`暂不需要`（持续作为算法/协议参考）** | `FAIRPLAY-DEVICE.md` 用于对照 ADI/FairPlay 协议细节；`apple-auth` 保持与 `AppleAuthStore` 补丁同步 |

### 5.3 iPadOS 17.7.11（`21H461`）实机 / DSC 必核验 ObjC Selector 与符号清单

> **硬规则（来自 `r25q` `NSCocoaErrorDomain:4097` 血泪教训）**：所有 ObjC hook 必须先检查 `class_getInstanceMethod` / `class_getClassMethod` + `method_getTypeEncoding()` 返回值类型（`@` vs `B`/`c`），严禁盲目按 iOS 26 签名强制挂钩。

| 分组 | 目标进程 | ObjC 类 / 符号 | 需核验的关键 Selector / 签名 | `21H461` 当前核验状态 |
| --- | --- | --- | --- | --- |
| **Store / 购买与支付弹窗** | `AppStore` / `appstored` / `storekitd` | `AMSPaymentSheetTask` / `AMSPaymentSheetResult` / `AMSPromise` | `perform`（返回 `@`）、`request`、`presentingSceneIdentifier`、`presentingSceneBundleIdentifier`、`+promiseWithResult:`；注：`*SPKPaymentSheet` 在 `21H461` 已证伪（`spk=0`） | **待 `r25t` 实机核验** |
| **Store / 下载与 SINF** | `appstored` | `AppInstallDownloadTask` / `AppInstallInstallTask` / `AMSPurchaseRequestEncoder` / `AMSKeybag` / `AMSMescalFairPlay` | `mainWithCompletionHandler:`、`main`、`encodeRequest`、`keybagSyncDataWithAccountID:transactionType:error:`、`signData:error:` | `AMSKeybag`/`AMSMescalFairPlay` **已实机 PASS**；`AppInstall*Task` **待 `r25t` 过支付后核验** |
| **Installd / Persona** | `installd` / `installcoordinationd` | `MIExecutableBundle` / `MIInstallableBundle` / `MICapabilitiesManager` / `MIUserManagement` / `IXApplicationIdentity` | `validateSinfWithError:`、`finalizeInstallationWithError:`、`checkCapabilities:withOptions:error:`、`resolvePersonaWithError:`（已证实 `21H461` 返回 `B` 非 `@`！） | `MIUserManagement`/`IXApplicationIdentity` **已实机 PASS**；`validateSinf`/`finalizeInstallation` **待 `r25t` 下载阶段核验** |
| **激活与 Keychain** | `mobileactivationd` / `accountsd` / `securityd` | `DeviceType` / `GestaltHlpr` / `GestaltHlprMobileActivation` / `ACDKeychain` / `ACDKeychainManager` / `SecItemAdd` / `SecItemUpdate` / `MGCopyAnswer` | `should_hactivate`、`addItemWithServiceName:...`、`_keychainLock_addItem:...`（`akpu→cku`）；`MGCopyAnswer` 仅 image 0 GOT 重绑定 | **Switch `21H461` 同版已证实可用**，持续核验 `akpu→cku` |
| **iCloud / GSA / CDP** | `akd` / `cloudd` / `cdpd` / `appleaccountd` | `AKAnisetteProvisioningController` / `AKAppleIDPushHelperService` / `CDPDClientHandler` / `CDPDStateMachine` / `CKDAccountStore` / `CKPersona` | `_shouldProcessPushMessage:withAccount:`（仅屏蔽 `cmd=100`）、`handleCloudDataProtectionStateWithContext:uiProvider:completion:`、`repairCloudDataProtectionStateWithContext:uiProvider:completion:`、`shouldAllowCDPEnrollment`、`primaryAccountWithPersonaIdentifier:`、`personaWithIdentifier:error:` | `AKAnisetteProvisioningController` **已实机 PASS**；`AKAppleIDPushHelperService` / `CDPD*` / `CK*` **待 Stage C 核验** |
| **APNs 独立推送** | `apsd` | `APSIdentityUtilities` / `APSKeychainClientIdentityProvider` | `albertIdentitySupported`、`_copyClientIdentityFromKeychain:`、`hasUnderlyingIdentityChanged` | **待 Stage C 在 `21H461` DSC/实机核验** |
| **PassKit / Passd** | `passd` | `PDCloudStoreContainer` / `PDPassCloudStoreContainer` / `PDPassSyncCloudStoreContainer` / `PDApplePayCloudStoreContainer` / `PDFinanceSyncManager` / `PDMerchantTokenMetadataCache` | `_queue_canInitializeContainer`、`setNeedsSync`、`syncIfNeeded`、`sync`、`startRefreshingMetadata` | **待核验**（先确认 `passd` 在 `21H461` 是否随 XNU 白名单注入） |
| **XNU 内核符号** | `kernel.macho` (`XNU 10063`) | `bsd/kern/kern_proc.c` (`csops_internal`) | `csblob_os_entitlements_get`、`csblob_get_entitlements`、`amfi->OSEntitlements_get_xml`、`csops_copy_token`、`CS_OPS_ENTITLEMENTS_BLOB`、`CS_OPS_TEAMID` | **今晚离线可直接对照 `XNU 10063` 源码核验并合入** |

### 5.4 后续 Stage 路线图（今晚离线准备 → 明早一口气实机验收）
1. **今晚离线批次（不碰设备、不碰 `_relay/LOCK.json`）**：
   - **O1（高优）**：核对并把 `csops-entitlements-teamid.patch` 适配进 Y700 `XNU 10063` `bsd/kern/kern_proc.c`（确保 App Store 下载重签后的 App 拥有完整 Keychain Access Groups / TeamID）。
   - **O2（高优）**：核对 `org.unixnu.anisetted.plist` 的 Jetsam 红线配置（`EnablePressuredExit=false`、`JetsamPriority=100`、`ThrottleInterval=1`），并在 `AppleAuthStoreCompat_diag.mm` 中为 `AppInstallDownloadTask` / `AppInstallInstallTask` / `MIInstallableBundle` 补齐 `21H461` 诊断日志，方便明早 `r25t`（或整合后的 `r25u`）一把看穿从 `buyProduct` → 下载 → 80% 解密重签 → 桌面启动的全链路。
   - **O3（中优）**：同步 `AppleAuthStore` 48 进程注入清单中的 `passd` / `apsd` / `cdpd` / `cloudd` 映射与 `akd cmd=100` / `cdpd` 钩子检查，为 Stage C（iCloud + APNs）铺好地基。
2. **明早实机一口气验收（待主线释放刷机权后）**：
   - 刷入 `r25t-stageb`（或今晚整合 O1+O2 的 `r25u-stageb`）→ App Store 点 **Get** → 验 `AMSPaymentSheetTask perform` 旁路 → 验 `buyProduct` 返回下载 URL + `.sinf` → 验 `installd` 80% 同步解密重签 → 验桌面启动免费 App → 验重签 App Keychain/TeamID 正常。
3. **后续合入主线策略**：
   - 将 `y700-fairplay-pager-spike` 全部未提交工具与 `elden_laninstalld` 全套 `:17777` 路由（保留 `goal14-gb6-perf-sprint` 的 `drivers/EldenLanDiag/elden_laninstalld.c` `/dcim` + 增强版 `/app-data` 底座）完整合入 `goal14-gb6-perf-sprint`，确保清理 worktree 时零工具丢失。

## 6. 2026-12-29 上游最新进展与待吸收清单（红魔哥 / `AppleAuthStore` / `AppleKeyStoreState`）

> **排查基准（2026-12-29 20:55 HKT，只读校验远端 GitHub HEAD）**：
> - `UniXNU/AppleAuthStore`：本地 `research/AppleAuthStore` 停在 `f10880f`（PR `#3`），远端 `main` 已推进至 **`6721554`**（PR `#5–#10`），并新增重磅 Open PR **`#12`**（2026-12-28，作者 `Allenwdk`）。
> - `GIT-LINCC/nx789j-hakios-ios26`（红魔哥）：本地 `research/nx789j-hakios-ios26` 停在 `2399474`，远端 `main` 已推进至 **`3eb1d04`**（2026-12-28）。
> - `UniXNU/AppleKeyStoreState`：本地 `research/AppleKeyStoreState` 停在 `6ff4f11`，远端 `main` 已推进至 **`25b0619`**（2026-12-28，PR `#7–#13`）。
> - **当前执行纪律**：先完成手头 **`r26l-stageb`** 实机抓取 `buyProduct` #1 (`blen=2794`) vs #2 (`blen=2830`, HTTP 500) 差异并打通 Stage B `Get -> Download -> Install -> Launch` 闭环；以下条目按优先级分批吸收，不在单变量排障期混入大改。

### 6.1 `UniXNU/AppleAuthStore` 已合入 `main`（PR `#5` → `#10`，`6721554`）

| ID | 上游 PR / Commit | 核心内容 | 对 Y700 (`21H461`) 价值与动作 | 优先级 |
| --- | --- | --- | --- | --- |
| **U29-1** | `AppleAuthStore#5` | 修复 App Store `0x8BADF00D` 卡死、fake media token、Anisette `EPERM` fallback、Fake-IP DNS | 核对 `AppleAuthStoreCompat_diag.mm` 是否已含相关守卫；若 `r26l` 后续遇到商店卡死或代理/DNS 异常直接合入 | **P1（Stage B 必核对）** |
| **U29-2** | `AppleAuthStore#6` + `#7` (`0331a48`) | 修复 `hook_fp_xpc_create_mach` 主线程自 IPC 死锁；匿名 `NSXPCListener` 改到私有 dead queue 销毁 | 防 App Store / FairPlay XPC 清理期主线程死锁，Stage B 稳定化合入 | **P1** |
| **U29-3** | `AppleAuthStore#8` (`f3639ac`) | `sapd` 修复 `pthread_once` 返回值、新增 fallback lib 目录、支持从 Apple CDN 拉取 `fp-engines` | 检查咱们 `unixnu-sapd-s2` 的 `pthread_once` 路径，避免偶发初始化竞态 | **P1** |
| **U29-4** | `AppleAuthStore#9` (`ceacc01`) + `#10` (`6721554`) | `akd` Autobox 环回 socket 用阻塞 `SO_SNDTIMEO`/`SO_RCVTIMEO` 替代 `poll()`；修复 `AKAppleIDServerResourceLoadDelegate` completion block 签名与 GSA webview keys | 提升 Apple ID / GSA WebView 登录稳定性（需按 `21H461` 核对 block 签名） | **P2（Stage B2/C）** |

### 6.2 `UniXNU/AppleAuthStore` Open PR `#12`（2026-12-28，重磅）

- **标题**：`feat: add zero-VM iCloud NAC/APNs, self-2FA, and App Store FairPlay authorization`（20 files，已在 Xiaomi 13 SM8550 iOS 27.0.1 实机通过 Apple ID 登录、App Store 下载启动、APNs 注册与 2FA）。

| ID | 模块 | 核心能力 | 对 Y700 (`21H461`) 价值与动作 | 优先级 |
| --- | --- | --- | --- | --- |
| **U29-5** | `anisetted/redwood_fp_enroll.{h,cpp,_assets.h}` | **App Store FairPlay 机器自动授权**（按 DSID 在未 armed 时自动触发一次 auto-enroll） | **高价值**：若 `r26l` 过 `buyProduct` 后进入下载/授权环节或需要脱离手工导 `.cred`，直接评估移植；注意检查与 Y700 4KB/arm64 内核分页器契合度 | **P0（紧盯合并/按需速吸）** |
| **U29-6** | `apple-auth v0.1.6`（对齐红魔哥 `0bebe78`） | 原生 iOS ADI `platform=3`、Mac profile 自动检测、`/login_code` 自签 2FA 端点 | **高价值**：比当前 `v0.1.3` 原生度更高；若 `r26l` 证实 `buyProduct` #2 HTTP 500 与 ADI/Anisette 形态有关，立即优先升级验证 | **P0/P1** |
| **U29-7** | `nacd/` (`unixnu-nacd`) + `test_apns_zero_vm_host.cpp` | 零 VM、零 SEP 铸造 NAC 证书与 APNs 身份（运行 pinned macOS 27.0.1 `AppleAccount`/`apsd` slice） | 替代 Stage C 原计划的 macOS VM 手工铸造 `apns_identity.p12`（需确认 Y700 arm64 非 arm64e 兼容性） | **P2（Stage C）** |
| **U29-8** | `patches/xnu/apple-auth-store-inject.patch` 增量 | 补充 `syncdefaultsd` / `gamed` / `icloudmailagent` 进程名与 `com.apple.*` CSID | Stage C 推进 iCloud / Game Center 时同步补齐 XNU 注入白名单 | **P2（Stage C）** |

### 6.3 红魔哥 `GIT-LINCC/nx789j-hakios-ios26`（2026-12-28 `3eb1d04`）

| ID | Commit | 核心内容 | 对 Y700 (`21H461`) 价值与动作 | 优先级 |
| --- | --- | --- | --- | --- |
| **U29-9** | `0bebe78` | 升级 `apple-auth v0.1.6` 原生 iOS ADI + 抑制 SpringBoard 运营商 OTA 激活弹窗 | 与 `U29-6` 联动，纳入 `unixnu-anisetted` 升级计划 | **P1** |
| **U29-10** | `3f05fa1` | 将 iCloud 身份对齐与 BAA 豁免扩展到全部 sync/CDP 守护进程，收紧 `cdpd` FollowUp 守卫 | Stage C iCloud 联调时对照吸收（注意校验 `21H461` ObjC selector） | **P2（Stage C）** |

### 6.4 `UniXNU/AppleKeyStoreState`（2026-12-28 `25b0619`，PR `#7–#13`）

| ID | PR / Commit | 核心内容 | 对 Y700 (`21H461`) 价值与动作 | 优先级 |
| --- | --- | --- | --- | --- |
| **U29-11** | `#7–#9` + `#12` (`1c71b83`) + `#13` (`2405e49`, `25b0619`) | macOS 27.3 软件 keybag (`aks-keybag=1`)、DER SEQUENCE 修复、iOS 26/27 sel 105/57、per-user/BioUnlock/sel 42 与弱符号链接修复 | **暂缓跟进**：上游 `aks-keybag=1` 目前仅在 macOS 27.3 启用且仍在修 `-25308` 锁态问题，iPadOS 保持无密码 `aks-sls=3` 最稳；待 Stage B 端到端通关后再评估是否按需挑拣 sel 57/105/42 | **P3（暂缓）** |

## 7. 2026-12-31 群分享包评审：`fairplay-fix-delivery.zip`（只读，不吸收代码）

> **样本**：`D:\Downloads\fairplay-fix-delivery.zip`，94,216 B，SHA-256 `3f815ec7bb51bf4479de452b6981352757a1ed0eba0fdc5bde099f0af1bc0d06`。
> **评审方式**：解压至 D 盘临时目录，只读核对 README、脚本、kext 源码、shim 与构建产物；未执行包内任何脚本/二进制，未将任何代码、目标文件或脚本并入 Y700 工作树、镜像或配置。
> **包适用环境**：Apple Silicon arm64e、macOS 27.3（26C62）/ XNU 25.5.0、预链接内核集合（KC）、Erhai 移植环境；与 Y700（SM8750P / arm64 / iPadOS 17.7.11 `21H461` / XNU 10063）不是同一平台。

### 7.1 包实际内容

| 部分 | 内容 | 性质 |
| --- | --- | --- |
| `kernel-fix/hakios/src/HakiosFairPlay.c`、`HakiosFairPlayCore.h` | 上游 `GIT-LINCC/nx789j-hakios-ios26 @ 3eb1d04` 的 `HakiosFairPlay` kext（XNU-12377 arm64e），实现缺页透明解密与 `/dev/hakios_fp` 控制面 | macOS 外部 kext 适配 |
| `kernel-fix/hakios/{kc_append.py,lib,shim,build}` | 将 kext 静态预链接进 macOS `BOOT.BIN` 内嵌 KC 的构建/链接工具与 arm64e `.o` | 仅适用于该 macOS 预链接 KC 布局 |
| `scripts/fp-patch-image.sh`、`fp-install-userland.sh`、`fp-register.sh`、`fp-verify.sh`、`files/elden-fairplay-register.sh` | 主机侧生成 `BOOT.BIN`；设备侧安装 `redwood_fpdec`、Root LaunchDaemon、`--kernel-register` 注册 `/Applications/*.app/Wrapper/*.app` | macOS 路径、`elden-ota` 与 macOS launchd 语义 |
| 凭据/工具 | 包内**不含** `redwood_fpdec` 可执行文件与 FairPlay 凭据；README 要求接收方自备 `*.fpsenr2`（由本机 `fpsd`/`unfairplay` 恢复） | 与 Y700 的 `.cred`/auto-enroll 管线不同 |

### 7.2 与 Y700 FairPlay 支线对照结论

| 维度 | 分享包 | Y700 现有实现 | 判定 |
| --- | --- | --- | --- |
| **内核透明解密 pager** | `HakiosFairPlay` XNU-12377 kext，从上游 `3eb1d04` 派生，面向 macOS 外部 kext | `patches/xnu/elden-fairplay/EldenFairPlayCore.h` + `EldenFairPlayKernel.c` 同源，已适配 XNU 10063、4K 页、arm64 非 SEP，并增加 **EFP-C1/C2/C3/G2**（typed entry/raw 分离、live/retired 记账、checked attach、锁外热路径、绑定释放） | **Y700 版本更先进；不替换、不回退** |
| **镜像/刷写链** | 修改 macOS `BOOT.BIN` 内嵌 KC（`kc_append.py`），经 `elden-ota` 写入 ESP | Y700 使用 `boot_a` AVB 镜像与 `flash_verified_boot.py` 受控刷写；内核为独立 `kernel.macho` + `/dev/unixnu_fp` | **平台不同，无移植入口** |
| **用户态注册/凭据** | macOS `redwood_fpdec --kernel-register` + `*.fpsenr2` + launchd WatchPaths 扫描 `/Applications/*.app/Wrapper/*.app` | `unixnu-anisetted` 零 VM auto-enroll 写 `/private/var/db/unixnu-auth/fairplay/*.cred`，由 `UnixnuFpdecWatcher` / `elden-fairplayd sync-apps` 注册 `fpdec_y700` | **格式/ABI/流程均不同；不得混用凭据与守护脚本** |
| **当前 r29 Store 阻塞** | 包内只有文本解密 pager 与注册工具，**没有** `AMSEncodedBuy`、Stage6a/6b、`AMSURLRequestEncoder`、Anisette、Store MD 或购买相关代码 | 当前阻塞在 `AppStore/appstored` 的 Store companion 显式初始化与购买/下载链（r29d 已补 UDP 日志镜像，待实机抓取 `redwood_store` 日志） | **对 `buyProduct`/Store 购买无直接帮助；不改变 r29d 下一步** |

### 7.3 可保留的经验与排雷项

1. **设计理念一致**：保留磁盘上原始加密的 App 二进制、仅在缺页时 RAM 解密、由内核注册表按二进制授权；Y700 已是这一路线，无需再引入一套 macOS kext。
2. **验收思路可借鉴**：其 `fp-verify.sh` 用「目标进程存活 + 解密页数持续增长 + `err=0`」作为 pager 生效判据，和 Y700 `fpdec_y700`/pager 的验收方向一致；仅在后续回归 pager 时可作对照，不是当前高优项。
3. **shim 排雷**：包内 `shim/kern/kalloc.h` 的 `Z_WAITOK=0x0000`（旧版误写 `0x0001=Z_NOWAIT` 会导致 >32KB 记录表分配失败 `out_of_memory`）；该注意点仅适用于包内 macOS 外部 kext 构建，**不得把该 shim 或 arm64e `.o` 用于 Y700**。
4. **结论**：本包是 macOS 预链接 KC 文本解密缺口的成熟修复交付，不是 Y700 Store 授权/购买缺口的新增上游；本次仅入账 SSOT 评审结论，VCS 中不新增该包文件。后续重复遇到此包时直接引用本节，不再重复拆包审计。

## 8. 2026-12-31 FairPlay-on-H39c Game v2（Stage B `r29b`）实机闭环记录

- **底座与镜像**：基于 `main @ 5614cb4`（`v16.0-goal16-closed` / `[H39c]-110g`）+ Goal 16 Champion Metal（`45cc2a56e1dffe692626a8583848211812289151`）+ Stage B `r29b` 双库 companion（4K `f8afc305e20bf7d2fcdbfe1c64b8d36a8c6aba10`）+ 合体 `:17777` `elden-laninstalld`（4K `154c8d1037e2de5dc2d51fc6e35c2af5e078fba0`）+ `fpdec_y700` r7（4K `38e89c52f7cf2cec1730fbeed0073df120268e60`）；产物 `edl_work/efp-b1-20261219/boot-signed-efp-h39c-game-stageb.img`（SHA-256 `e07fbb29c5c1fdf8fc1db65fbb67aa3071785a352ec3169c067dc59ac3ccc0da`，`session=88146018a0b50365`）。离线门禁全绿（`ci_kernel_check.py` / Prelink 31/31 / `mod_init=824 B` / `0 FP/SIMD` / AVB `1738713600/0/3` / 5 大受保护与 `45.0°C` 电池红线文件相对 `5614cb4` 保持 `0 diff`）。
- **Wi-Fi 已连无网根因与实机修复**：二分证实 `9ebc3be`（`Native.o` 写入 `/chosen/mac-address-wifi0`）导致 `configd`/`IPMonitor` 无法将 `en0` 提升为 `State:/Network/Global/IPv4` + `Global/DNS`，全局默认路由锁死 `RTF_IFSCOPE (0x41010803)`；同时 `h39a..h39c` 遗漏 `Net17Source.py` 的 `KEV_DL_IF_ATTACHED`。已恢复 `KEV_DL_IF_ATTACHED` 并用无 `chosen-wifi-mac` 的 `Native.o` 重建 `libEldenPcie.a`；实机确认 `0.0.0.0 (flags=0x40010803)`、`Global/IPv4` 与 `Global/DNS` 就绪、`tcp 1.1.1.1:443 -> OK`、`dns www.apple.com -> OK (23.197.225.61)`。
- **横屏黑边 / 台前调度缓存自愈**：`patches/xnu/EldenWatchdogPolicy.inc` 升至 `ipad13,4-v7:sc14`，读取 `com.apple.MobileGestalt.plist` 自检残留 `iPad7,1`/`J120AP` 自动清缓存，并升级 `sm_sentinel` v2 重置 `user_sb`。实机 `/ux-diag` 确认为 `iPad13,4` / `J517AP` / `ChipID=0x8103` / `main-screen-class=14` / `ArtworkDeviceSubType=2732` / `DeviceSupportsEnhancedMultitasking=True` / `managed_sb={SBChamoisWindowingEnabled: True}` / `user_sb={}`。
- **上游 FairPlay 同步与缺陷修复**：拉齐 `research/nx789j-hakios-ios26`（`806c753`）与 `research/AppleAuthStore`（`5dcd67f`）；`AppleAuthStoreCompat_r29b.mm` 移植 PR `#6/#7` XPC 死锁修复；`elden_laninstalld.c` 改为原生 `sync_apps_native()` 绕过旧 helper AMFI `rc=-2`；`fpdec_y700` 支持多 `--cred-dir`；`EldenCompatInjectKernel.inc` 补齐 `syncdefaultsd`/`gamed`/`icloudmailagent`；宿主单测（ASan/UBSan、TSan、Go 29/29、WP1 静态门禁）全绿。
- **旧 `r29d` 重启根因（`JetsamEvent-2026-12-31-222057.ips`）**：记录于旧 `iPad7,1` 镜像，`bug_type=298`，`largestProcess=com.apple.WebKit.WebContent`（470.3 MB），`backboardd` 220.6 MB、`SpringBoard` 99.2 MB、`smoba` 挂起仅 0.9 MB，当时空闲页 `2,560,958`（约 10 GB）；切换至 H39c J317 16 GB 底座后未再复现。
- **实机验证汇总（v2，保留运行供用户游玩）**：Wi-Fi/DNS/Safari（`MobileSafari` pid 370，0 崩溃）、FairPlay 加密王者启动（`smoba` pid 302，`ELDEN_FPDEC_STATUS ok reg=6/512 pages=1611 hit=3 miss=0 dec=172 err=0`）、全部 12 个 `:17777` 端点 HTTP 200（`/apps` 仅唯一 `com.tencent.smoba 12.2.10104`）、串口遥测（`ELDEN_CPU_GOV mode=4`、`sc_turbo=0`、`cap1=4320000`、`pm_max=3805 MHz`、`tc_max=103°C`、`tc_ge_105=0`、电池 `27.1–31.3°C`、`efcc=0 writes=0`、`gpu_dcvs_throttled=0`、0 `GPU_FAULT`/`SMMU_FAULT`/`WATCHDOG`/`panic`/新增 `AegirPoster` 崩溃）均通过。按用户要求不刷机、保留实机运行（`_relay/LOCK.json = LIVE_EFP_H39C_GAME`）；GB6 CPU 跑分与王者全屏肉眼复核顺延。

### 8.1 2027-01-01 FairPlay-on-H39c Game v3/v4 热修与实机验证记录

- **v4 镜像**：`edl_work/efp-b1-20261219/boot-signed-efp-h39c-game-stageb.img`（`SHA-256: e6d8287edce1888cb5bc7789222c7e6d50cdfe02f7770b6ef07560f914f5b533`，`session=e90b95fc7c4d125e`，`args_len=882 B`，`mod_init=824 B`，`gzip=36,929,691 B`，`fat_free=1,423,360 B`，AVB `1738713600/0/3`）。`ci_kernel_check.py` 4/4 PASS；全部受保护与 SHA 锁定文件相对 `5614cb4` 保持 `0 diff`。
- **Wi-Fi 38.0°C 断网 + DHCP `Global/IPv4` 双修复**：从源码重编 `Native.o`（去 `chosen-wifi-mac`，`fresh()` 恢复 `45.0°C` / `#-0x1195`）与 `WcnPowerNative.o`（`root_power_fresh()` 恢复 `45.0°C` / `#-0x1195`），取代旧归档内硬编码的 `38.0°C` (`#0xed9`)；`v3` 使用 `elden-wifi-aspm=2` 在 DHCP 期间触发 L1 切换致 `Global/IPv4 = <NULL>` (`0x41010803`)，`v4` 改为 `elden-wifi-aspm=0`（常驻 L0）后实机立刻恢复 `0.0.0.0 (flags=0x40010803)`、`tcp 1.1.1.1:443 -> OK`、`dns www.apple.com -> OK (23.56.25.51)`、`ELDEN_WIFI_IRQ_STAT msi_en=1 irq_mode=1 vec=1 msi_ev=4712`、`drop_nb=0/0/0`。
- **游戏发热与帧率振荡修复**：`drivers/EldenGpu/RuntimeSource.py` 将 `elden_gpu_note_render_lease()` 单次提交墙钟信用上限从 `16 ms` 收紧至 `2.5 ms`（消除 60–120 fps 轻度游戏误判 `busyPct=100%` 死锁 `OPP 14 / 1100 MHz`），新增 `elden-gpu-max-opp`（v4 `elden-gpu-max-opp=9` / `734 MHz`、`gpu-dcvs-active-min=5` / `443 MHz`）；`drivers/EldenCpuPower/GovernorControl.h` 将持续触控与 GPU 帧底频降至 `1.55/1.85 GHz`（真实负载仍按需求平滑上冲），`RuntimeFull8Core.inc` 新增 `elden-cpu-cap0/1`（v4 `2496000/2841600`、`elden-thermal-profile=0` / `85°C` 被动墙）。实机 `ELDEN_GPU_DCVS_TUNE vote=1..12` 平滑伸缩 `13->9->8->9->8->9->7->5->8->9->7->5->1`，待机电池 `24.1°C` / `-897 mA` (~3.9 W)，CPU `tc=38,37,38°C`，`efcc=0 writes=0`，0 `GPU_FAULT`/`SMMU_FAULT`/`WATCHDOG`/`panic`。
- **台前调度 MDM 解锁**：`patches/xnu/EldenWatchdogPolicy.inc`（`elden_sm_user_sb_v3`）在 `elden-stage-manager=0/1` 均移除 `/private/var/Managed Preferences/mobile/com.apple.{springboard,WindowManager}.plist`，实机 `/ux-diag` 确认 `managed_sb=None`、`managed_wm=None`、`user_sb={SBChamoisWindowingEnabled: false, SBChamoisWindowingEverEnabled: true}`，可自由开关台前调度与使用 `•••` / 上滑后台。
- **FairPlay 与横屏黑边采样（待下轮）**：实机 `ELDEN_FPDEC_STATUS ok reg=6/512 pages=1611 rec_bytes=51552 hit=1 miss=0 dec=0 err=0 idem=6 unreg=0`（`native_sync scanned=14 ok=12 fail=2` 待查）；`/sapd-health`、`/fp-engine`、`/stageb-diag`、`/diag`、`/health` 全 200。`/ux-diag` 确认 `main-screen-class=14`、`oPeik.ArtworkDeviceSubType=2732`（12.9″ 4:3），`com.tencent.smoba` 声明 `DTPlatformVersion=27.1`、`UIDeviceFamily=[1,2]`、`UIRequiresFullScreen=true`，`com.primatelabs.ios.geekbench6` 声明 `DTPlatformVersion=26.4`、`UIDeviceFamily=[1,2]`，均与物理 16:10 (`3040×1904`) 存在纵横比差。

### 8.2 2027-01-01 Live v4 王者实战遥测与 v5 离线准备（未刷机，保留 v4 供当晚游玩）

- **Live v4 实战遥测（`cdc-v4-smoba-gameplay-20270101/20261231-170452.bin`，`36,692` 行 / `2.07 MB`，全程只读捕获）**：
  - **功耗与温升**：`ELDEN_BATTERY_DIAG`（`n=186` 局内样本）`fg1=-1055 mA`、`fg2=-877 mA`，电池净放电 `8.33 W` + USB 输入 `2.80 W` = **整机平均 `11.13 W`（峰值 `12.76 W`）**；末段双电芯平衡 `4297/4297 mV`，电池温度 `24.50°C -> 39.10°C`（未触及 `45.0°C` 硬墙）。
  - **CPU 调频钉死根因实证**：`ELDEN_CPU_GOV`（`n=102`，`t=979..1485 s`，`errs=0`，`tc_max=71°C`）中 `lv=(5,3)`（`1363/1689 MHz`）占 **`66/102`（64.7%）**、`k1=1689 MHz` 占 **`101/102`（99.0%）**；根因在于 `RuntimeFull8Core.inc` 将原始 `native_touch_seq` 直喂 `<2 ms` early-wake `fcSet` 与 `governorStep(input.touches)`，持续摇杆拖移把双簇钉在触控底频，叠加 `domain.gpu` 底频仍为 `1.55/1.85 GHz`。
  - **稳定性**：`ELDEN_WIFI_RUNTIME live stage=4 error=0 sw_lost=0`（`295,447` rounds / `96,714` IRQs，**`0` 异常**）；`ELDEN_DPU_DIRECT flip=1280..52224 fb_max=0`；`ELDEN_TOUCH frames=848896 reports=59408 hid=59408 edge=1,744,58,0`；**`0 GPU_FAULT / SMMU_FAULT / WATCHDOG / panic`**。
- **v5 离线构建（纯离线，未刷机；v4 产物已备份为 `*-v4-backup.*`）**：
  - 镜像：`edl_work/efp-b1-20261219/boot-signed-efp-h39c-game-stageb.img`（`SHA-256: 0e63471ff87428ab2174be570b8f5eda5819ca4a6c49f8d2e6f8158f7b7b9584`，`session=3f302b4911cae2d2`，`args_len=907 B`，`mod_init=824 B`，`gzip=36,927,333 B`，`fat_free=1,427,456 B`，AVB `1738713600/0/3`）。
  - **Apple 交互优先 + 省电调频**：`drivers/EldenCpuPower/GovernorControl.h` 新增纯内联 `TouchBurstState` / `touchBurstFilter()`（新触控/加指/空窗 `>=250 ms` 给予 `180 ms` 瞬态提频响应，持续摇杆拖移抑制回真实负载；`elden-touch-burst-ms=0` 可回滚）并将连续 `domain.gpu` 底频降至 `1.15/1.40 GHz`；`RuntimeFull8Core.inc` 同时接入 early-wake `fcSet` 与 `governorStep` 并附加 `tb=%u/%u` 统计。宿主 ASan/UBSan：`test_cpu_governor.py` `163/237,051` PASS，`test_touch_burst` PASS。
  - **v5 能效 boot-args**：`elden-dpu-hz=120`（由 `165` 下调）、`elden-gpu-max-opp=8`（由 `9` 下调）、`gpu-dcvs-active-min=3`（由 `5` 下调）、`elden-touch-burst-ms=180`；继续保持 `elden-thermal-profile=0`（`85°C` 被动墙）、`45.0°C` 电池墙、`elden-wifi-aspm=0`、`efcc=0`、`elden-audio=0`、`elden-dpu-panel-off=0`。
  - **FairPlay 诊断与审计**：`userland/laninstalld/elden_laninstalld.c` 补齐脱敏 `ELDEN_LANINSTALLD native_sync_fail` 日志与 `/sync` `fails=[...]` 列表（零敏感凭据），在 CiscoMac 重编签名 `elden-laninstalld-h39c-game-arm64`（`159,472 B`，`CDHash=4ef7482880f20d556d9f0f1a90883e5095d491e4`）；确认 `AppleAuthStoreCompat_r29b.mm` 已含 PR `#6/#7/#9/#10`，`unixnu-sapd-s2-ios17-arm64-4k` 仍缺 PR `#8` (`once_lr_stack`/`fallback_lib_dir`，因 CiscoMac `/private/tmp/aas-y700` unicorn 缓存已清理待后续重建)。
  - **诚实保留项（未盲改）**：① **Dock 误回主页**：确认 `h39c` `NativeHidInput.late.o` 含 `PoseHook`/`PressureHook` 笔倾角逻辑，缺 `In Range (0x32)`、物理尺寸 (`190×118 mm`) 与 `ScanTime (0x56)`，且其重编脚本 `NativeHidInputPen80B.py` 在 `antigravity_work/wave38-patches/01-apple-pencil-mode/` 缺失，未强行替换以保笔功能；② **横屏黑边**：`sc=14`/`subtype=2732` 与 `sc=11`/`subtype=2388` 此前均出现 `smoba` 居中黑边，待明天在 v5 后做单变量 A/B。

### 8.3 2027-01-01 明日优化大清单（基于 v4 王者实战 722 秒全量遥测）

- **补充实测基线（`run1` 2.15 MB + `run2` 持续抓取中 + `:17777` `/proc` `/crashes` `/net-diag` `smoba.cpu_resource`）**：
  - **功耗与温升（`n=209` 局内样本，`cycles=336..596`）**：电池净放电均 `8.45 W`（`fg1=-1072 mA`, `fg2=-889 mA`）+ USB 输入均 `2.77 W` = **整机均 `11.22 W`（`p50=11.13 W`、`p95=12.27 W`、`max=13.54 W`；`run2` 后段均 `12.29 W`）**；电池温度 `24.50°C → 40.10°C`（全程 `+0.58°C/min`，近 5 分钟稳态 `+0.28°C/min`，按线性外推距 `45.0°C` 硬墙约 `17.2 min`）。
  - **帧率与 DPU（`n=132`，`t=979..1701 s`）**：`flip=22528..65792` → **实测仅 `60.0 fps`**（`latch_us` `p50=4503 µs` / `p95=5732 µs` / `max=6016 µs`，`fb_max=0`，`rel_max=8`），而面板跑在 `165 Hz`（2.75× 冗余刷新）。
  - **关键反转证据 — `smoba` 本身只用 `0.51` 个核**：拉回的 `smoba.cpu_resource-2027-01-01-010456.ips` 显示 `pid 315` 在 `176 s` 内仅耗 **`90 s` CPU（均值 51% = `0.51` 核）**，而同期 `ELDEN_CPU_GOV` 录得 **`core0..7` 全核均值 `43.5%–69.2%`、`p95=100%`**（`tc_max=71°C`，`lv=(5,3)` 占 `77/115`，`k1=1689 MHz` 占 `114/115`）——证明 `11.2–12.3 W` 大头来自**内核/驱动高频轮询唤醒 + GPU/DDR/165 Hz 显示轨常醒 + 持续触控底频钉死**，而非游戏本体 CPU 计算。
  - **高频唤醒源量化（`dt=722 s`）**：
    - **Touch**：`frames/s = 575.4`（SPI DMA 持续 `poll-ms=1` 轮询！）、`reports/s = 93.9`、`edge=1,876,73,0`。
    - **Wi-Fi**：`rounds/s = 253.0`、`irq/s = 83.3`、**`sw_wakes/s = 189.7`**（软件唤醒是硬中断的 2.3×），`sw_lost=0`，`error=0`（`0` 断连）。
  - **后台守护进程与异常噪声（`/proc` 340 进程 + `/crashes` 37 份）**：`ExcUserFault_apsd` **`19` 次**、`ExcUserFault_siriactionsd` **`5` 次**、`ExcUserFault_imagent` **`2` 次**（均 `EXC_GUARD / LIBXPC XPC_EXIT_REASON_FAULT`），以及 `SiriSearchFeedback` `7` 份；同时确认 `net-diag` `en0` 默认路由 `0x40010803` 正常，`/stageb-diag` `anisetted` HTTP 200。
  - **回答「40–80 fps 与是否锁 60 Hz 屏」+ 卡顿/冻屏新实锤（`:17777` 持续采集中）**：
    - **物理屏幕并未锁 60 Hz**：v4 启动日志明确打印 `ELDEN_DISPLAY vsync event=5 hz=120`（内置 `sheng-vsync=120`）→ `ELDEN_DPU_165HZ switch=1 hz=120->165` → `ELDEN_DISPLAY vsync event=4 hz=165`（`6060 µs`）；v5（`elden-dpu-hz=120`）同样继承内置 `sheng-vsync=120`，输出 `120 Hz` 而非 `60 Hz`。
    - **卡顿/冻屏高嫌疑实锤 — 局内实时 Metal 着色器冷编译**：从 `GET /app-data?bundle_id=com.tencent.smoba`（489 项）实查 `Library/Caches/com.apple.metal/NativeAdrenoMetalV2-msl-cache/libraries*.data` 在 **`01:00:32–01:05:03`（`mtime 1798736432..1798736703`）局内连续生成数十份新缓存**，与 `smoba.cpu_resource-2027-01-01-010456.ips` 采样窗（`01:01:57–01:04:53`）**完全重合**；说明对局中大量着色器仍在冷编译，是突然掉帧/卡屏/冻屏的重要诱因。
    - **瞬时帧率分布（`n=218` 间隔）**：`p10=51.0` / `p50=51.1` / `p90=51.2 fps`（受 `256` flip 打印粒度量化，实际跨 722 s 均 `60.0 fps`），高段出现 `63.0 / 76.7 / 102.3 fps`，无长时间 DPU 死锁（`fb_max=0`）。
    - **持续采集任务**：`COM13` 只读监听（`cdc-v4-smoba-gameplay-20270101-run2`）与 `:17777` 持续采样（`v4-smoba-telemetry-20270101-continuous`，每 30 s 抓 `/crashes` 新 IPS + `/proc` + `/gpu-diag` + `/net-diag`）均保持后台运行。

| 优先级 | 编号 | 优化项 | 预期收益 / 验收目标 | 状态 |
| --- | --- | --- | --- | --- |
| **P0** | **T-01** | 刷测 **v5（`1fbe4a0`）**：`elden-touch-burst-ms=180` + `domain.gpu` 底频 `1.15/1.40 GHz` + `elden-dpu-hz=120` + `elden-gpu-max-opp=8` + `gpu-dcvs-active-min=3` | 与 v4 同局 A/B：验证整机功耗从 `11.2–12.3 W` 明显回落、`lv=(5,3)` 钉死解除、温度上升放缓且触控依旧跟手 | **已编好待刷** |
| **P0** | **T-02** | **Touch 轮询降频**：实测 `575.4 frames/s` 持续占核；在不改动 SHA 锁定 `TouchSource.py`/`Runtime.cpp` 前提下评估基于 `elden-touch-latch=1` 中断门控或退避，目标仅在有触摸/IRQ 时高频采样 | 消除无手/稳态 575 Hz 空转 SPI 唤醒，压低整机功耗与 `b8` 噪声 | 待查（明日） |
| **P0** | **T-03** | **Wi-Fi 软件唤醒治理**：排查 `sw_wakes/s=189.7`（vs `irq/s=83.3`），在保持 `elden-wifi-aspm=0` 与 `0` 断连前提下收紧无效周期唤醒 | 降低 Wi-Fi 线程唤醒功耗，同时保持低延迟不丢包 | 待查（明日） |
| **P0** | **T-04** | **GPU 局内实时遥测 + `120 fps` 解锁排查**：给 `EldenGpu` 加 5 s 周期性精简 `ELDEN_GPU_STAT opp/busy/clk`（当前局内 `0` 条 GPU 日志）；排查为何 `smoba` 锁定 `60.0 fps`（vs `elden-dpu-hz=120`）以及是否因 Metal 呈现/VSync/游戏内画质设置导致 | 实测 Adreno 830 功耗占比，朝 Android `~3–5 W @ 120 fps` 靠拢 | 待查（明日） |
| **P0** | **T-05** | **Dock 一滑出误回主页（横竖屏同现）**：定位或重建含 `PoseHook`/`PressureHook` 的 `NativeHidInput` 源码，补齐 `In Range (0x32)`、物理尺寸 (`190×118 mm`) 与 `ScanTime (0x56)` 后单变量验证 | 轻滑出 Dock 不误跳回桌面，且保留 Apple Pencil 倾角/压感 | 待查（明日） |
| **P0** | **T-06** | **横屏左右黑边（王者 / GB6）**：在 v5 后做单变量 A/B（`elden-subtype` / `compatible-app-variant` / `DeviceCornerRadius` / `thin-bezel` 与 `UIRequiresFullScreen`），避免破坏台前调度 | 横屏铺满 `3040×1904` 无左右黑边 | 待查（明日） |
| **P1** | **T-07** | **FairPlay `native_sync fail=2` 闭环**：直接从 v5 启动日志 `ELDEN_LANINSTALLD native_sync_fail` 与 `/sync` `fails=[...]` 定位失败项并修复（零敏感泄漏） | `native_sync` 0 误报失败 | v5 已埋点待测 |
| **P1** | **T-08** | **FairPlay `sapd` PR `#8`（`once_lr_stack`/`fallback_lib_dir`）**：在 CiscoMac 重建 unicorn 缓存，重编 `unixnu-sapd`（4K arm64 签名并同步 CDHash） | 消除 `pthread_once` 返回值竞态，稳固 Stage B | 待重建（明日） |
| **P1** | **T-09** | **采样 `run1`/`run2` 与 `/proc` 核查 `b8` 10ms tick 量化误差 + `100%` 尖峰归属**；必要时给 `elden-laninstalld` `/proc` 增加每进程 CPU 时间（`proc_pidinfo` `PROC_PIDTASKINFO`），定位除 `smoba` (`0.51` 核) 外的后台大户 | 一眼看清 Top CPU 消耗进程，不再盲猜 | 待做（明日） |
| **P2** | **T-10** | **后台 `EXC_GUARD / LIBXPC` 崩溃循环治理**：定位 `apsd`（19×）、`siriactionsd`（5×）、`imagent`（2×）重复 fault 原因，减少无效重启与唤醒消耗 | 消除后台周期性 fault 风暴与额外功耗 | 待查（明日） |
| **P2** | **T-11** | **后台常驻内存/功耗裁剪**：`/proc` 显示 `340` 个进程（含 `Books`/`VoiceMemos`/`FindMy`/`Freeform`/`homeenergyd`/`backupd` 等），评估无害停用策略与 `smoba` 期间 `WebKit` 挂起 | 降低后台待机与游戏期内存/功耗底噪 | 待评估 |
| **P0** | **T-12** | **局内着色器冷编译冻屏治理（`G16.1-FPS-01`）**：在 CiscoMac 独立分支排查 `NativeAdrenoMetalV2-msl-cache/libraries*.data` 局内连续编译（缓存键/持久化、`R7-MTL-01` 信号量、`CADisplayLink` `120 Hz` 与 `max-opp` A/B） | 二次进局不再大批新建 `libraries*.data`，消除掉帧/冻屏 | 已入 `GOAL-16.1-SSOT` |
| **P0** | **T-13** | **自动回切 Fastboot 闭环（`G16.1-AUTO-01`）**：修复 `EldenSdamRecovery.inc:148-180` `/private/var` `UNMOUNT_WARN err=2 → REBOOT_FENCE refused (rc=16)`（确保 `errors==0` 且 UFS 同步后可靠复位） | 无人值守连续 2 次自动回 `fastboot -s HA2A1PT2` | 已入 `GOAL-16.1-SSOT` |
| **P0** | **T-14** | **偶发无法上滑进多任务（`G16.1-UX-01`）**：随 `T-05` 一并复用 `archive\antigravity_work\wave38-patches\01-apple-pencil-mode\NativeHidInputPen80B.py` 补齐 `In Range`/`190×118 mm`/`ScanTime` 并查 `nx789j` Wave-79 `19.2 MHz` 定时 | 慢滑出 Dock、停顿进多任务、快滑回桌面区分清晰 | 已入 `GOAL-16.1-SSOT` |
| **P1** | **T-15** | **Stage B 全端点终验（`G16.1-FP-03`）**：验证 `/health`/`/fp-engine`/`/sapd-health`/`/stageb-diag` 全 200 与 `smoba` `ELDEN_FPDEC_STATUS err=0`（零敏感凭据落日志） | 全端点 200 + `err=0` | 已入 `GOAL-16.1-SSOT` |

> **唯一无人值守执行总纲**：全部 `11` 项已整合封板为 **[`D:\Desktop\Git\Patch\Y700-Elden\doc\GOAL-16.1-SSOT.md`](../../../doc/GOAL-16.1-SSOT.md)**（`[SEALED / READY FOR UNATTENDED EXECUTION]`，Wave `16.1-A..16.1-E`）。

#### 8.3.1 2027-01-01 完整 22:33 对局结案数据（v4）

- **用户体感与耗时**：整局 **`22:33`**，电量下降 **`16–17%`**（日志尾段 `percent=82%`，`v_start=4320/4317 mV → v_end=4242/4230 mV`，`full=7400 / design=7600 mAh = 98%`）。
- **合并采集规模**：`run1 + run2` 共 **`85,862` 行 / `4.69 MB`** CDC 串口日志 + `:17777` 持续 **`8` 轮**采样（下载 **`3` 份** IPS：`JetsamEvent` + 2 份 `smoba.cpu_resource`）；全程 **`0` 次 `GPU_FAULT / SMMU_FAULT / WATCHDOG / panic`**。
- **功耗与温度**：`ELDEN_BATTERY_DIAG`（`n=479` 局内样本）`fg1=-1045 mA`、`fg2=-842 mA`，电池净放电均 **`8.07 W`** + USB 输入均 **`2.78 W`** = **整机均 `10.85 W`（峰值 `13.54 W`）**；电池温度 `24.50°C →` **峰值 `40.90°C`**（局末回落 `37.50°C`，停驱动时 `35.10°C`）。
- **各子系统终值**：
  - **CPU**（`n=266`，`t=979..2448 s`，`tc_max=71°C`）：`lv=(5,3)` 占 **`177/266`（66.5%）**；
  - **DPU**：`flip=1280..104448`、`fb_max=0`、`rel_max=8`；
  - **Wi-Fi**：`488,377` rounds / `165,893` IRQs / `367,023` sw_wakes / `sw_lost=0` / `error=0` / **`0` 异常**；
  - **Touch**：`1,399,808` frames / `104,069` reports / `104,069` hid / `edge=1,1318,122,0`。
- **回切 Stock Android 16 状态**：**已完成并 4/4 ADB 验收通过** — 手动进 fastboot 后经 `flash_verified_boot.py --write`（`9020/9020` sectors 读回校验 OK）刷回 `signing\phase5_resign\boot_signed.img`（`SHA-256: 8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`）；ADB 实测 `verifiedbootstate=green`、`vbmeta.device_state=locked`、`flash.locked=1`、`sys.boot_completed=1`、`mWakefulness=Dozing`、`level=81%`、`voltage=4229 mV`、`temperature=30.5°C`、`status=2 (USB charging)`；`_relay/LOCK.json = IDLE_STOCK`。*(注：软重启 RPC 此前触发 `ELDEN_DATA UNMOUNT_WARN path=/private/var err=2 → REBOOT_FENCE refused (rc=16)`，已登记为 `G16.1-AUTO-01` P0 首修项。)*

### 8.4 2027-01-01 Goal 16.1 元旦夜无人值守执行结案与未完成总账（`v5b` / `v6` / `v7` / `v7b`）

- **总状态**：**Goal 16.1 未全部完成**（`5 PASS / 1 PARTIAL / 1 BLOCKED / 5 DEFERRED` + 辅助项 `G16.1-NET-01`）；完整总账见 `D:\Desktop\Git\Patch\Y700-Elden\doc\GOAL-16.1-SSOT.md §5`。
- **主线与受保护文件**：`UniXNU_elden main == origin/main == 5614cb4` 保持零改动；全部 12 个受保护/SHA 锁定文件相对 `5614cb4` 保持 `0 diff`。
- **实机验证通过（5 项）**：
  - `G16.1-AUTO-01`：`libShengUfs.a` 重建 + 幂等 `elden_data_fence_reset_ready()` + halt 期同步，实机 **`6/6` 连续干净回 Fastboot**（`v5b` ×2、`v6→v7`、`v7→v7b`、`v7b→v6`、`v6→Stock`）。
  - `G16.1-PWR-01`：`ELDEN_GPU_STAT`（5 s）+ `/proc` `proc_pidinfo`（`cpu_ms`/`rss_mb`/`thr`/`csw`/`flt`）实机生效。
  - `G16.1-PWR-02`：`v6` 开启 `elden-touch-fast=0 elden-touch-latch=1` → 空载 Touch 帧 `33,024 → 1,536`（`21.5×`）、`kernel_task csw` `-44.0%`、亮屏待机 `~2.92 W @ 23.3°C`、息屏待机 `~1.4 W`；`v7` 夜间连续浸泡 `9+` 小时 **`0 GPU_FAULT / 0 SMMU_FAULT / 0 WATCHDOG / 0 panic`**。
  - `G16.1-FP-01`：`native_sync scanned=14 ok=12 skip=2 fail=0`、`boot_sync rc=0`。
  - `G16.1-FP-03`：`/health`、`/fp-engine`、`/sapd-health`、`/stageb-diag`、`/net-diag`（`1.1.1.1:443 -> OK`, `dns www.apple.com -> OK`）、`/ux-diag`、`/apps`（唯一 `com.tencent.smoba 12.2.10104`）全部 HTTP 200。*(注：`ELDEN_FPDEC_STATUS err=0` 沿用 `v2`/`v4` 实测，本轮 `v6`/`v7` 未重复拉起 `smoba`。)*
- **未完成事项（1 PARTIAL + 1 BLOCKED + 5 DEFERRED + 1 辅助缺陷）**：
  - `G16.1-UX-01` [`PARTIAL`]：`v7b`（`635f5bc`）修复 `ScanTime` Push/Pop 单位泄漏缺陷（`0xa4`/`0xb4`），通过 `ci_kernel_check.py 4/4`、`0 FP/SIMD`、`mod_init=824 B` 与实机启动（`ELDEN_PEN report3=82`, `range=1→0`, `0` 故障）；真机手指慢滑 Dock / 多任务 / Pencil 手感待人工复核。
  - `G16.1-FP-04`（App Store 自动搜索并点击 `V2Box` 已购云图标）[`BLOCKED`]：复核 `gb6t2-combo-gpu` 与 `v6` 日志证实解锁与拉起流程完全一致（`tap(30000,16384)` → `Home` → `swipe-landscape` → `LAUNCH_SBS sbs_rc=0` → `ELDEN_GPU_UC mount proc=AppStore ok=1`）；真正阻塞视觉自动化的是 **`frame-hd`（`preview2Worker`）读取旧 GOP `vramBase`（stride `7616`）而非 `DPU Direct` 当前扫描缓冲（`iova=0x10000000/0x12000000`, stride `7680`），且 `/screen` 报 `iosurface_create` 500**（`v6`/`v7`/`v7b` 上 `frame-hd` 均停在旧暗屏锁屏帧，非 `v7` HID 回归）。*(未有真屏截图前仍不 100% 排除锁屏未划开/密码情况。)*
  - `G16.1-NET-01` [`PARTIAL`]：`/usr/sbin/ipconfig` 缺失（`/net-renew` 返 `errno=2`），但 `en0` 可在 ~30–60 s 自动恢复 `0.0.0.0`。
  - `G16.1-FP-02`（CiscoMac 缺 `/private/tmp/aas-y700/unicorn-cache`）、`G16.1-PWR-03`（`sw_wakes=65,184` vs `irq=33,127`, `1.97×`）、`G16.1-PWR-04`（`EXC_GUARD` / 340 进程）、`G16.1-FPS-01`（`libraries*.data` 冷编译冻屏 / `120 Hz` 功耗比未改冻结 Metal 未复测）、`G16.1-UX-02`（`artwork-device-subtype=2732` vs 16:10 黑边）均为 **`DEFERRED`**。
- **Stock Android 16 绿锁恢复**：**4/4 ADB PASS** — `boot_signed.img`（`8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890`, `9020/9020` sectors）；`green` / `locked` / `flash.locked=1` / `sys.boot_completed=1` / `mWakefulness=Dozing` / `52%` / `3931 mV` / `22.3°C` / `USB charging`；`_relay/LOCK.json = IDLE_STOCK`。

