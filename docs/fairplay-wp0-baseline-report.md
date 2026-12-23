# Y700 Elden FairPlay — WP0 / WP1 / WP3 (Host-Only) Baseline & Acceptance Report

> **状态更新（2026-12-22 23:55 HKT）：** 本文档为 `2026-12-19` WP0 宿主基线历史归档；最新 `r23o` 实机结论与总计划见 [`FAIRPLAY-PLAN.md`](FAIRPLAY-PLAN.md)。


- **Date**: 2026-12-19
- **Worktree**: `D:\Desktop\Git\Patch\Y700-Elden\worktrees\y700-fairplay-pager-spike`
- **Branch**: `y700-fairplay-pager-spike` (created from `UniXNU_elden` clean HEAD `deae6cba9921e107da832b3ae604c9ab1d20338e`)
- **Main repo**: `D:\Desktop\Git\UniXNU_elden` untouched (preserved pre-existing dirty `.gitignore` and `drivers/EldenWifi/*` untracked files; zero commits/pushes).

## 1. Host & Toolchain Environment `[CODE-VERIFIED]`

- **Host OS**: Windows x86_64 (`DESKTOP-QXZH`), Go `go1.27.0 windows/amd64`, Python `3.13.14`, Git.
- **WSL2 (`Ubuntu-22.04`)**:
  - Host compilers: `gcc 11.4.0`, `clang 14.0.0`, `aarch64-linux-gnu-gcc`, `ld.lld`, `llvm-objdump`, `cmake`, `python3 3.10.12`.
  - Darwin/XNU cross-toolchain: `/opt/unixnu-linux/llvm/bin/clang` (`clang-24`) + `/opt/unixnu-linux/CommandLineTools/SDKs/MacOSX.sdk` + `/opt/unixnu-linux/XcodeDefault.xctoolchain/usr/bin/iig`.
  - XNU-10063 source tree present at `/root/xnu-tree-outside` (and `/root/xnu-tree`).
- **Missing on this host**: Native macOS / Xcode / `iPhoneOS.sdk` (needed for Gate 0 Mac Store flow and WP3/WP4 iOS ARM64 static `libunicorn.a` build via `scripts/kernel/build_unicorn_ios_static.sh`) — marked `[EXPERIMENT-PENDING]`.

## 2. XNU-10063.141.1 Same-Version Tree & Hook Anchors `[CODE-VERIFIED]`

- Cross-checked `research/ios-on-switch-lmao/kernel/xnu-10063.141.1` against `/root/xnu-tree-outside`:
  - `osfmk/kern/page_decrypt.h:48-77` (`pager_crypt_info`, `text_crypter_create_hook_t`, `text_crypter_create_hook_set`) & `page_decrypt.c:63`.
  - `osfmk/vm/vm_apple_protect.c:624-632` (`retval = KERN_ABORTED;`).
  - `bsd/kern/bsd_init.c:1001` (`devfs_kernel_mount(mounthere);`).
- **Dual-Mode Real XNU-10063 Compile Gate (Route A1)** (`test_elden_fairplay_host.py` Section 5):
  - `EldenFairPlayKernel.c` (`ELDEN_FAIRPLAY_ENABLED=0`): `FP/SIMD=0`, `udivti3/umodti3/divti3=0`, `__mod_init_func=0`, zero `_devfs_make_node`/`_text_crypter_create_hook_set`/`_cdevsw_add` refs.
  - `EldenFairPlayKernel.c` (`ELDEN_FAIRPLAY_ENABLED=1`): `__text=0x3e5c`, `__kalloc_type=0x100`, `__lock_grp=0x148`, `FP/SIMD=0`, `128-bit div=0`, `__mod_init_func=0`.

## 3. Switch-lmao Absorption vs. Exclusion Matrix & Asset Pin Verification `[CODE-VERIFIED]`

- **Absorbed / Forward-Ported (WP3 host-only)**:
  - `drivers/SwitchFairPlay/modern/` kept as ModernADI/Unicorn base (preserving `skipBaseImages`, `xpcSyncHandler`, `machimage.OpenShared`, XPC refcount fixes); `ipadecrypt` PR #69 (`210a974e`) `content*.go` forward-ported cleanly in `userland/modern_adi_wp3/` + Y700 enrollment/MAC/FPSENR2/assets contract tests (`8 PASS / 1 expected SKIP`).
  - **Asset Pin Reconciliation (`pins.bzl` vs PR #69)**: Both target `UniversalMac_27.0.1_26A434_Restore.ipsw`. PR #69 `v4` (`apple-assets-macos-27-26A434-arm64-v4`) = `174,733,872 B`; Switch-lmao `v5` (`apple-assets-macos-27-26A434-arm64-v5`, thinned arm64) = `78,249,168 B`. Switch-lmao `assets.go` supports both homogeneous sets; **never mix individual files between v4 and v5**.
  - **Unicorn iOS Static Build**: `majd-ipatool/tools/build-ios.sh` builds `-DUNICORN_ARCH=x86`; Y700 ModernADI MUST build `-DUNICORN_ARCH=aarch64` with `unicorn-2.1.4` + Switch-lmao `unicorn-ios.patch` (captured in `scripts/kernel/build_unicorn_ios_static.sh`).
- **Future Gate 4 Absorption Targets (Reference Only, Not Yet Integrated)**:
  - `SwitchFairPlay`: `BionicADI/Loader/POSIX/Thread`, `modern-adi.entitlements`, `sapd.plist`, `sapd.jetsam.plist`, `cmd/anisette-backend` RPC interface.
  - `SwitchAppleID`: `SwitchAppleID`, `SwitchAnisette`, `SwitchGrandSlam`, `SwitchMescal` (priority); `SwitchITunesCloud`, `SwitchPushToken` (deferred).
  - `SwitchInstallPolicy`: ONLY `MachOSignature`, `CapabilityPolicy`, `BundleDiscovery`, `EntitlementDER` + gated `cryptid=1` + provider-ready branch (NO `AdHocSign` / plaintext re-sign for encrypted apps).
  - `SwitchAppRegistration`: `package_records`, `steady_state`, `bootstrap_registration`, `installer_handler`, `appregd.mm` (cross-referenced with H19 `EldenAppRegistration`).
- **Explicitly Excluded**: Switch Tegra/Display/Audio/USB drivers; `apps/installer` `cryptid != 0` rejection (negative boundary only); `kernel/switch/translate/a64x_xnu.c` (GPL-2.0-only, not FairPlay pager).

## 4. Master Acceptance Matrix (A–H)

| Item | Criterion | Status | Evidence |
|---|---|---|---|
| **A** | Apple ID / Store login (burner account; zero secrets logged) | `[EXPERIMENT-PENDING]` | Awaits Route B (Gate 0) + Gate 3 |
| **B** | App Store download / free or owned app license (no purchases) | `[EXPERIMENT-PENDING]` | Awaits Route B (Gate 0) + Gate 3 |
| **C** | Unmodified encrypted IPA preserves SINF/SUPF/SC_Info, CMS, entitlements, TeamID | `[EXPERIMENT-PENDING]` | Host parser verified in `fpdec_y700`; live IPA awaits Gate 0/3 |
| **D** | `fpdec_y700` inspect/register + in-kernel 4KB page decryption runs unmodified binary | `[EXPERIMENT-PENDING]` | Host core + XNU-10063 dual-mode compile `[CODE-VERIFIED]`; device run awaits Gate 3 |
| **E** | On-disk `cryptid=1` unchanged; no offline decrypt / `ldid` re-sign to `cryptid=0` | `[EXPERIMENT-PENDING]` | `fpdec_y700` KERNEL-only enforced `[CODE-VERIFIED]`; device run awaits Gate 3 |
| **F** | Cold boot / reboot re-registration (`elden-fairplayd` or explicit manual phase) | `[EXPERIMENT-PENDING]` | Awaits Gate 3/4 |
| **G** | `elden-cs-skip=0` / normal AMFI verification passes; no global relaxation / AppSync | `[EXPERIMENT-PENDING]` | Awaits Gate 3/4 |
| **H** | Zero Apple binaries/credentials/SIDB/FPSENR/keybag/decrypted IPAs in Git/chat/logs | `[CODE-VERIFIED]` | Verified across all worktree files & test scripts |

## 5. Outstanding Gates

- **Route B (Gate 0 / WP2 — OUTSTANDING)**: Isolated macOS/Xcode + burner Apple ID + free App test of `ipadecrypt` PR #69 Mac Store flow (direct FPSENR2 / raw16 + independent plaintext verification). Never test on main Apple ID; stop immediately on account/TOS/2FA block.
- **WP3 iOS Static Unicorn Compile**: Run `scripts/kernel/build_unicorn_ios_static.sh` on macOS/Xcode with `iPhoneOS.sdk` (`[EXPERIMENT-PENDING]`).
- **Gate 3 (Device Write / Kernel Integration)**: Strictly gated on explicit YG approval + device backup after Gate 0 & Gate 2 pass.
