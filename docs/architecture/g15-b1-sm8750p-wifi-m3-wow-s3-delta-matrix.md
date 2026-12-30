# G15-B1 SM8750P Delta Matrix — WCN7850 Wi-Fi WoW / MHI M3 Sleep & S3

- **Date**: 2026-12-31
- **Scope**: Source-verified register & state-machine Delta Matrix (SM8550 vs SM8750P / `TB322FC`)
- **Primary Sources Audited**:
  - `worktrees/elden-g15-prep/drivers/EldenWifi/portable/l45/upstream/WifiHw.h`
  - `worktrees/elden-g15-prep/drivers/EldenWifi/portable/l45/{EldenWifiAspm.h,EldenWifiDeepPs.h}`
  - `worktrees/elden-g15-prep/soc/sm8750/include/{EldenWifiResources.h,EldenPowerResources.h}`
  - `research/Ath12kWifi` (commit `7a7ea62`, PR #20 `feat(mhi): add a queued MHI M3 enter/leave for platform sleep`, HEAD `aa9a1b0`)
  - `research/UniXNU-sheng/package/{BootDiagExport.c,ShengSleep.cpp,WifiNet.cpp}`
  - `research/UniXNU-xiaomipad8pro-lenzhang/docs/drivers/wifi.md:419`

> [!IMPORTANT]
> Any register offset not directly verified inside local SM8750 DTS/driver sources is explicitly tagged **`[UNVERIFIED_ON_SM8750P — DO NOT GUESS]`**.

---

## 1. SM8550 vs SM8750P (`TB322FC`) Hardware Delta Matrix

| Domain / Item | SM8550 (`UniXNU-sheng`) | SM8750P (`TB322FC` / `Y700-Elden`) | Verification Status & Notes |
|---|---|---|---|
| **Wi-Fi PCIe ID / Topology** | WCN7850 (`17cb:1107` / PCIe0) | WCN7861 / WCN7850 family `17cb:110e`, RID `0x100`, SID `0x1401` (RP `0x1400`) | VERIFIED (`EldenWifiResources.h`, `WifiHw.h`) |
| **PCIe0 PARF / DBI / ATU** | SM8550 `cfg_1_9_0` | `PARF=0x01c00000 (+0x3000)`, `DBI=0x40000000 (+0x1000)`, `ATU=0x40001000 (+0x1000)`, `MEM32=0x40300000 (+0x3d00000)` | VERIFIED (`WifiHw.h:43-48`) |
| **PCIe0 QMP PHY Layout** | v6 (`PCS` at `+0x200`) | **v7** (`PHY=0x01c06000 +0x2000`, `PCS` at **`+0x400`**, `SW_RESET=+0x00`, `STATUS1=+0x14`, `POWER_DOWN=+0x40`, `START=+0x44`) | VERIFIED (`WifiHw.h:65-72`) — **NEVER copy SM8550 v6 PCS offset!** |
| **GCC Base & Power Domains** | SM8550 GCC | `GCC=0x00100000`, `PCIE_0_GDSC=0x6b004`, `PCIE_0_PHY_GDSC=0x6c000`, `kGccCollapse=0x5214c` (bit 0 PCIe0, bit 2 PHY) | VERIFIED (`WifiHw.h:75-80`, `wifi.md:419`) |
| **GCC Vote & Branch Registers** | SM8550 vote layout | `kGccVote8=0x52008`, `kGccVote0=0x52000` (12 branches incl. `slv_axi=0x6b020`, `mstr_axi=0x6b030`, `cfg_ahb=0x6b040`, `aux=0x6b044`, `pipe=0x6b054`, `slv_q2a=0x6b01c`) | VERIFIED (`WifiHw.h:88-96`) |
| **GCC `GDSC_SLEEP_ENA_VOTE`** | Referenced in `sheng#325` summary | Not present in local `WifiHw.h`, `UniXNU-xiaomipad8pro-lenzhang`, `UniXNU-Pagani-Drivers`, or `legion-y700-gen4-macos` (`gcc-sm8750.c` absent locally) | **`[UNVERIFIED_ON_SM8750P — DO NOT GUESS]`** — extract directly from `TB322FC` Linux `gcc-sm8750.c` before coding |
| **TCSR Ref Clock** | SM8550 TCSR | `kTcsrPcie0ClkRef=0x0f204008` (bit 0 `tcsr_pcie_0_clkref_en`) | VERIFIED (`WifiHw.h:102`) |
| **TLMM GPIOs** | Board-specific | `WLAN_EN=16`, `SW_CTRL=18`, `PERST#=102` (active-low), `CLKREQ#=103`, `WAKE#=104` (active-low) | VERIFIED (`WifiHw.h:112-116`, `EldenWifiResources.h`) |
| **SMMU** | SM8550 SMMU | `APPS_SMMU=0x15000000 (+0x100000)`, Root=`0x1400`, EP=`0x1401` | VERIFIED (`WifiHw.h:121-122`) |
| **RPMh / AOSS / CMD_DB** | SM8550 RSC | `APPS_RSC_DRV2=0x16520000`, `AOSS=0x0c300000`, `CMD_DB=0x81c60000`, `SMEM=0x81d00000` (use active **TCS 2**, never sleep TCS 3; no IRQ bit 2 while polling) | VERIFIED (`EldenPowerResources.h`) |
| **PSCI Deep Wait `power_state`** | `0x40000004` core power-down (`0x41000044` **resets to fastboot on lid wake**, `ShengSleep.cpp:214`) | Core retention `PSCI 0x4` / `0x40000004` (NO cluster collapse `0x41000044`, NO Baldur `CL5 0x01000054` / `SS3 0x0200c354` during runtime idle) | VERIFIED (`ShengSleep.cpp:214`, Goal 14.1/15 redline) |
| **ASPM Policy** | L1-only | **L1-only** (`LNKCTL` bit 1 = 1, bit 0 L0s = 0), strict order RP→EP enable / EP→RP disable, W1C high-16 written as 0, `PORT_DEBUG0=0x728` (`0x11=L0`, `0x14=L1 idle`) | VERIFIED (`EldenWifiAspm.h:24-32,140-156`) |
| **MHI Sleep State Machine** | `sheng` `kern.unixnu_wifi_sleep_off` (`0=keep, 1=radio off, 2=also MHI M3`), `Ath12kWifi` PR #20 (`7a7ea62`) `nw_wifi_m3_request` | `EldenWifiDeepPs.h` currently implements **Tier 2 M1→M2** (`DEV_WAKE=0` idle release, 500 ms idle, 200 ms wake timeout, boot-latch `blocked=1`) + **Tier 3 L1ss** (Ext Cap `0x001E`, default OFF) | VERIFIED (`EldenWifiDeepPs.h`, `Ath12kWifi` `7a7ea62`) |
| **WMI WoW Suspend/Resume** | `Ath12kWifi` PR #20 (`7a7ea62`): WMI WoW enable → wait HTC suspend (≤10 tries) → IRQ off → `ath12k_hif_suspend` (MHI M3) → `ath12k_hif_resume` → IRQ on → WoW wakeup indication; NO FW reload | Not yet wired into `EldenWifi` platform sleep hook; requires `arm64_platform_sleep_hook` (`UniXNU#437`) + IPv4/ARP handoff + interruptible sleep-prep abort | PENDING `G15-B1` (Sprint 15C) |
| **Firmware Binary** | Board-specific | **Lenovo `6,959,168 B`** (NEVER OnePlus `6,840,384 B`) | REDLINE |

---

## 2. Sprint 15C Bring-Up Sequence & Mandatory Redlines

1. **Before coding**: Obtain SM8750 `gcc-sm8750.c` / `TB322FC` vendor DT to confirm exact `GDSC_SLEEP_ENA_VOTE` register/bit (replace `[UNVERIFIED_ON_SM8750P — DO NOT GUESS]`).
2. **Keep ASPM L1 + MHI M3**: Strictly forbid PCIe L2 / `PERST#` toggle during sleep (breaks no-reload resume and adds 3–5 s reconnect delay).
3. **Preserve `mmcx.lvl`**: Never write `0x4100c344` or `PSCI mode 5`.
4. **Wake-before-touch invariant**: Reuse `mhiDeepPsEnsureAwake()` boot-latch pattern before any BAR0 / TCL / WMI / QRTR register access.
5. **Link with `R1-PM-03`**: Measure PMIC GLINK 20 Hz abnormal wakeup count alongside WoW/M3 idle wattage (`target < 1.35 W`, baseline all-0 in OCR = `2.35 W`).
6. **Verify live**: `KEV_DL_IF_ATTACHED`, reconnect latency (`< 500 ms` target vs `3–5 s`), wake drop count = 0, and `Settings/CC Wi-Fi OFF->ON` regression clean.
