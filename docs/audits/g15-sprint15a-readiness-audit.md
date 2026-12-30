# Goal 15 Sprint 15A Readiness Audit (Read-Only)

- **Date**: 2026-12-31
- **Baseline**: `UniXNU_elden main @ 955ed92`, `manifest-h37d-110g.json`, CiscoMac `elden-gb6-1425-c123 @ 6bb443d`

---

## 1. `G15-A1` — `NativeAdreno` PR #35 (`dropViews` `IOMemoryMap*` Leak)
- **Status**: **`ALREADY_MERGED`**
- **Verified location**: `drivers/EldenGpu/AbiParitySource.py:1602-1611`
  ```python
  # NativeAdreno PR #35 (6ef4b94): Fix 100% IOMemoryMap* leak in AGXDeviceUserClient::dropViews().
  # IOUserClient::removeMappingForDescriptor(view) returns a +1 retained IOMemoryMap* that ...
  '        while(IOMemoryMap *map=removeMappingForDescriptor(view)) {\n'
  ```
- **Sprint 15A action**: Close as already present (zero code change needed).

## 2. `G15-A3` — `macos-swapin-io-priority.patch` (`native-ufs-root=1` Bug)
- **Status**: **`CONFIRMED_BUG — NEEDS 2-LINE FIX BEFORE MERGE`**
- **Verified location**: `research/UniXNU-official/profiles/os/macos-27.3-26C5035r/patches/xnu-12377/macos-swapin-io-priority.patch:16-18`
  ```c
  int native_apfs = 0;
  PE_parse_boot_argn("native-apfs-root", &native_apfs, sizeof(native_apfs));
  vm_swapin_iotier_boost_enabled = native_apfs != 0;
  ```
- **Problem**: `TB322FC` boots with `native-ufs-root=1` (not `native-apfs-root=1`), so the patch silently defaults `vm_swapin_iotier_boost_enabled = 0` unless explicitly overridden via `vm-swapin-io=1`.
- **Exact Sprint 15A fix spec**:
  ```c
  int native_apfs = 0, native_ufs = 0;
  PE_parse_boot_argn("native-apfs-root", &native_apfs, sizeof(native_apfs));
  PE_parse_boot_argn("native-ufs-root", &native_ufs, sizeof(native_ufs));
  vm_swapin_iotier_boost_enabled = (native_apfs != 0 || native_ufs != 0);
  ```

## 3. `G15-A8` — `MTL_HUD_ENABLED=1` (`UniXNU-caihong v206`)
- **Status**: **`PARTIALLY_PRESENT`**
- **Verified location**: `profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp:2157-2160`
  - `supportedFrameInfo(uint32_t, uint32_t *count, char *key, uint32_t *mask)` is **already implemented** (`*count=0; *mask=0; bzero(key,64); return kIOReturnUnsupported;`).
  - `finfoSupportIOSharedQueue()` is **NOT present** in `NativeLegacyDisplay.cpp`.
- **Sprint 15A action**: Verify whether `21H461` `IOMobileFramebufferLegacy` vtable exposes `finfoSupportIOSharedQueue`; if present, add a minimal `return false;` override (strictly exclude `caihong` 16K page changes and `defb82b` thermal bypass).

## 4. `G15-OBS-01` — `:17777/gpu-diag?format=perfetto` Schema Upgrade Spec
- **Status**: **`READY_TO_IMPLEMENT` (default OFF, 0 runtime overhead)**
- **Verified current code**: `drivers/EldenLanDiag/elden_laninstalld.c:1146-1200`
  - Already supports `/gpu-diag`, `/gpu-diag?format=perfetto`, and `?reset=1`.
  - Currently wraps raw text lines strictly as discrete instant events:
    `{"name":"gpu_diag","cat":"metal","ph":"i","ts":<idx*1000>,"pid":1,"tid":1,"args":{"msg":"..."}}`
- **Target opt-in schema (backward-compatible)**:
  - `ph:"X"` complete duration event for Metal CommandBuffer submit→complete (preserving `ts` in µs, `dur` in µs, `tid`=queue/ring id, `args.tag`, `args.encoder_count`).
  - `ph:"C"` counter event for `ELDEN_CPU_GOV` (core freqs / peak temp mC) and `ELDEN_GPU_DCVS` (OPP / BW / busy%).
  - Keep existing raw text lines mapped to `ph:"i"` so old callers never break.
  - Guard emission on client/diagnostic enable flag so default daily gameplay incurs `0` overhead and `0` extra `boot-args`.

## 5. `boot-args` Length Budget & Security Audit (`<= 1023 B` Hard Cap)

| Profile / Image | Measured `args_len` | Headroom to `1023 B` | Source |
|---|---:|---:|---|
| `[H37d]-110g` `165hz-full` | **852 B** | **171 B** | `manifest-h37d-110g.json` (`session=ecc16ab83001c09e`) |
| `[H37d]-110g` `120hz-pixreg-bench` | **898 B** | **125 B** | `manifest-h37d-110g.json` (`session=d47098f7596818ba`) |
| `c123` champion profile | **877–900 B** | **146–123 B** | `doc/GOAL-15-SSOT.md` §4.4 |

> [!WARNING]
> **Security Observation (Read-Only)**: `manifest-h37d-110g.json` shows `amfi_get_out_of_my_way` is currently present in both `165hz-full` and `120hz-pixreg-bench` `boot-args` (inherited from `h36d`). Goal 15 §4.5 classifies `amfi_get_out_of_my_way` in the security/compliance exclusion list. Track removal separately during **Goal 14.3 Gate Retirement** once AMFI/CDHash parity is confirmed (do NOT remove blindly during offline prep).

- **Budget guidance**: Keep all new Goal 15 Tier C switches **default `0` (+0 B in `boot-args`)** until `boot-args` 4096 B expansion (`0066`/`0076`) is verified live on `TB322FC` or legacy bring-up flags are retired.
