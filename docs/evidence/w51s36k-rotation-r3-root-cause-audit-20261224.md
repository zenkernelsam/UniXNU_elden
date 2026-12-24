# Y700-Elden 横屏（`rotation = 3`）五大场景竖屏乱入与渲染退化 — 离线根因审计报告

> [!IMPORTANT]
> **审计与构建边界声明**：本报告包含 **100% 纯离线**的根因取证、修复实现、Host ObjC++ 单元测试、iOS ARM64 4K 签名 bundle 构建及 `H33c-110g + W51-S36k` 4 镜像 AVB/读回离线审计（`hardware_qualified: false`）。全程**零设备操作**，未触碰 `HA2A1PT2`（维持 Stock Android 绿锁待机充电，`_relay/LOCK.json` 保持 `IDLE_STOCK`），尚未执行 `git commit/push` 或真机刷写。

---

## 1. 一句话根因结论

**Apple Metal / AGX 的 `MTLTextureDescriptor.rotation = 3` 契约是“非对称”的**：
- **Render Target / PBE 写路径**在 **逻辑旋转坐标（`3040×1904`）** 下工作，由硬件写回时旋转存入物理 IOSurface；
- **Shader Texture 采样路径（以及 Texture View / Blit `copyFromTexture:`）**在 **物理未旋转坐标（`1904×3040`）** 下工作，**硬件完全不旋转纹理采样**，而是直接反交换回物理尺寸与步长读取物理 IOSurface！

`NativeAdrenoMetalV2` 把两头都绑到了 **逻辑旋转 Shadow BO（`_res`，`3040×1904`, `bpr=12160`）**。因此：
- 单层直绘（`r=3` RT → A2D `invRot=3` 刷回物理 IOSurface → DPU 扫描输出）**正常**；
- 一旦进入**两层合成**（`backboardd` 渲染 `r=3` 图层后，下一 Pass 把该 `r=3` IOSurface 作为纹理采样输入，用于 `CABackdropLayer` 模糊、圆角遮罩/分组合成、锁屏/控制中心/资源库/多任务底层画面），QuartzCore 用**物理未旋转 UV（`1904×3040`）**去采了一张**已经旋转 90° 且转置的逻辑 Shadow（`3040×1904`）**——直接造出：
  1. **五大场景底层 90° 竖屏画面乱入**（锁屏唤醒 / 资源库 / 控制中心 / 多任务 / 回桌面）；
  2. **横屏 Dock `CABackdropLayer` 退化为实心白**（降采样/模糊采样到错位转置区域）；
  3. **横屏小组件、点击图标变直角 & 设置页分组圆角左缘 1px 黑竖线**（离屏 `r=3` 圆角/分组 surface 采样回主缓冲时转置越界）。

这也 100% 解释了早先 `sfr=1` 单变量隔离实验的决定性结果：**凡 `r=0`（无论横/竖屏）5 类问题全部消失；凡 `r=3`（无论横/竖屏）5 类问题全部复现**。

---

## 2. 铁证链：iPadOS 21H461 ARM64 反汇编 + 实机日志 + 源码对照

### 2.1 Apple 契约（ARM64 反汇编取证）

| 路径 | 符号 & 反汇编文件 | 关键指令 / 行为 | 坐标空间 |
|---|---|---|---|
| **创建 Surface** | `CA::OGL::MetalContext::get_surface` ([qc_get_surface.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_get_surface.asm#L279-L332)) | 物理尺寸存 `[surf+0x18..0x1c]`；旋转时设 `surf->flags \|= 0x400` (`[surf+0xe8]` bit 10)，交换后的逻辑尺寸存 `[surf+0xb8..0xbc]`，以 `width=physH, height=physW, rotation=3, usage=0x5 (ShaderRead\|RenderTarget), framebufferOnly=YES` 建 `MTLTextureDescriptor` | 物理存 `+0x18`，逻辑存 `+0xb8` |
| **RT 渲染（Viewport / 投影 / Scissor）** | [qc_mc_update_enc.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_mc_update_enc.asm#L16-L42), [qc_mc_update_proj.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_mc_update_proj.asm#L12-L47), [qc_mc_draw.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_mc_draw.asm#L164-L191) | 三处均检测 `surf->flags & 0x400`：Viewport 交换为逻辑尺寸；投影矩阵加 90° 旋转；Scissor 变换为 `(physH - h - y, x, h, w)` | **逻辑旋转空间** |
| **AGX PBE / Framebuffer 写回** | `AGX::PBEStateEncoderGen3::StateFields` ([agx_pbe_rot.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_pbe_rot.asm#L79-L89)), [agx_fbgen2_ctor.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_fbgen2_ctor.asm#L686-L705) | 取逻辑 `(desc.width, desc.height)`，把 `rotation=3` 编码进 PBE Word 2 bits `[39:38]`（`orr x12, x14, x4, lsl #0x26`），写回物理内存时旋转 | **逻辑 → 物理写回** |
| **QuartzCore 纹理绑定采样** | `CA::OGL::MetalContext::bind_surface_impl` ([qc_mc_bind_surf.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_mc_bind_surf.asm#L50-L55)) | 直接 `ldp w5, w6, [x19, #0x18]` 读取**物理未旋转 `(physW, physH)`** 传给 `update_texture_plane`；**不检查 `0x400`、不交换宽高** | **物理未旋转空间** |
| **AGX 纹理描述符编码** | `AGX::ImageStateEncoderGen2::ImageStateFields` ([agx_img_rot.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_img_rot.asm#L100-L120)), [agx_tex_base_upd.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_tex_base_upd.asm#L30-L145) | 判 `(rot & ~2) == 1`（即 90°/270°）后，**将 `(desc.width, desc.height)` 反交换回物理 `(physW, physH)`**，使用物理 stride；`w4` 在 L102 被覆写后整段 293 行**零旋转位编码** | **物理未旋转空间** |
| **Texture View 重解释** | [agx_view_full.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_view_full.asm#L49-L86), [qc_mc_reinterp_surf.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_mc_reinterp_surf.asm#L61-L94) | View 继承 `[parent+0xb8]`（`rotation`），使 `ImageStateFields` 同样反交换到物理尺寸并叠加 View 的像素格式与 swizzle | **物理未旋转空间** |
| **Blit `copyFromTexture:`** | [qc_copy_surface.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/qc_copy_surface.asm#L87-L119), [agx_blit_view.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_blit_view.asm#L174-L184) | `copy_surface` 用物理 `[surf+0x28..0x2c]` 作 `sourceSize`；`createTextureViewForBlit` 硬编码 `x9 = 0x0504_0302_0000_0000` 压栈 `[sp]`，即 **`rotation = 0`** 恒等拷贝物理存储 | **物理未旋转空间** |
| **CPU `getBytes:` / `replaceRegion:`** | [agx_read_region.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_read_region.asm), [agx_write_region.asm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/agx_write_region.asm) | 全函数零读取 `[this+0xb8]`（`rotation`） | **物理未旋转空间** |

### 2.2 实机日志直接抓到现行（`W51-S36i`）

在 [log_s36i.txt](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/log_s36i.txt#L3667-L3671) 与 L3220 中，`backboardd` 在真机上直接跑出了完整作案现场：

```text
L3220: ELDEN_GPU_PROBE[backboardd] S36I-TX s7  r3 3040x1904 b12160 sd0 g16
...
L3668: ELDEN_GPU_PROBE[backboardd] S36I-RP s11 r3 3040x1904 l2 st1 sd0   <-- Pass 1 渲染 r=3 逻辑 RT (3040x1904)
L3669: ELDEN_GPU_PROBE[backboardd] S36I-FL s11 r3 i3 3040x1904 sd0       <-- endEncoding A2D invRot=3 刷回物理 IOSurface (1904x3040, bpr=7680)
L3670: ELDEN_GPU_PROBE[backboardd] S36I-TX s11 r3 3040x1904 b12160 sd0 g0 <-- Pass 2 采样 s11：竟然绑了逻辑 Shadow 3040x1904 bpr=12160！
L3671: ELDEN_GPU_PROBE[backboardd] S36I-RP s11 r3 3040x1904 l1 st1 sd0
```

- **本应采样**：`_rotPhysRes`（物理 IOSurface，`1904×3040`, `bpr=7680`, `NM_LAYOUT_LINEAR`），已在 `L3669` 刚由 A2D 刷入最新像素；
- **实际采样**：`_res`（逻辑 Shadow，`3040×1904`, `bpr=12160`），宽高颠倒、内容旋转 90°！
- **上游对照**：已核查本地 [NativeMetal](file:///D:/Desktop/Git/Patch/Y700-Elden/research/NativeMetal) PR #95 (`f99ddcd`)，其 `_gpuRotPhysView` 仅在 `presentDrawable:` 出口旋转提交，并未处理中间 `r=3` IOSurface 的纹理采样描述符，因此上游该提交不能单独解决此问题。

---

## 3. 已验证无问题的路径（排除干扰项）

1. **Framebuffer Fetch (`color(0)`)**：[emitter.cpp](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/emitter.cpp#L158-L240) 的 `pack_fb_fetch_descriptors` 直接从 `rp.colors[i]`（当前逻辑 RT / GMEM）打包，不走 `_packA740Descriptor:`，在逻辑 RT 空间下本来就正确。
2. **Pre-Pass Barrier 自动提升与 CCU/TPL1 一致性**：
   - [batch_builder.rs](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/batch_builder.rs#L3164-L3295) 的 `visit_hoist_targets` 在 `BeginRenderPass` 之前自动扫描 `pass_use_resources` 及所有 `SetGraphicsBindless.referenced_resources`；
   - 当 `RP1.endEncoding` 通过 `BlitCopyTexture` 写 `_rotPhysRes`（[batch_builder.rs](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/batch_builder.rs#L5806-L5814)，记为 `BLIT WRITE`）后，若 `RP2` 通过 `pushRef(tex->_rotPhysRes, 0u)` 引用物理视图，[sync.rs](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/sync.rs#L153-L158) 触发 RAW 冲突并被提升到 `BeginRenderPass` **之前**的单个 Pass 外 `NM_CMD_BARRIER`；
   - [emitter.cpp](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/emitter.cpp#L6577-L6603) + [ib_writer.cpp](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/ib_writer.cpp#L928-L1076) 对 `src=BLIT -> dst=VERTEX|FRAGMENT|COMPUTE` 走完整 `want_ccu_clean + want_uche_clean + want_ccu_inv + want_uche_inv + WFI`（不误命中 CS-only 或 CCU-to-CCU fast path），**既保证零陈旧缓存，又不会把 `RP2` 从 GMEM 降级到 SYSMEM**。
3. **像素格式覆盖面**：`log_s36f..j_sfr1` 中所有 `r=3` 纹理均为 `f=80`（`BGRA8Unorm` 线性）且 `usage=5`（`ShaderRead|RenderTarget`，无 `ShaderWrite`），`_rotPhysRes` 在 [NativeAdrenoMetalV2.mm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L35194-L35233) 始终以 `NM_LAYOUT_LINEAR` 与正确物理 `(p0PhysReqW, p0PhysReqH, physBpr)` 创建。

---

## 4. 完整手术级修复方案（`W51-S36k` 候选设计）

全部改动集中于 `NativeAdrenoMetalV2.mm`（无需改动 Rust planner 或 C++ PM4 emitter）：

### Fix 1（P0 核心）：只读采样描述符指向物理未旋转 IOSurface（`_rotPhysRes`）
- **位置**：[`-[NMV2Texture _packA740Descriptor:]`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L14892-L14939)
- **修改**：
  - 新增内部参数或辅助方法 `_packA740Descriptor:(uint32_t[16])outDwords forShaderWrite:(BOOL)forShaderWrite`（默认 `_packA740Descriptor:` 传 `forShaderWrite:NO`，覆盖 Graphics/Compute 只读采样、`gpuResourceID` Bindless 及 `argumentEncoder`）。
  - 当 `!forShaderWrite && _iosRotation != 0u && _rotPhysRes.gpu_va != 0ULL && _rotPhysW > 0u && _rotPhysH > 0u && _rotPhysBpr > 0u && _baseMipLevel == 0 && _baseArrayLayer == 0` 时：
    - `p.gpu_va = _rotPhysRes.gpu_va`
    - `p.width = _rotPhysW`（`1904`）
    - `p.height = _rotPhysH`（`3040`）
    - `p.stride_bytes = _rotPhysBpr`（`7680`）
    - `p.layout = NM_LAYOUT_LINEAR`
    - 保留 View 的 `_nmPixelFormat` 与 `_swizzle`（完整兼容 `reinterp_surface` 视图）。
    - `_cachedA740DescGpuVa` 以实际 `effGpuVa`（此时为 `_rotPhysRes.gpu_va`）做缓存键；`forShaderWrite == YES` 时绕过只读缓存，按逻辑 `_res` 打包（对应 Apple AGX `PBEStateFields` 写语义）。

### Fix 2（P0 必配一致性）：Graphics / Compute 纹理绑定改推物理 Token 并去掉误触发的 `fwdRot`
- **位置**：
  - Graphics `processTexSlot`：[`NativeAdrenoMetalV2.mm:31240-31293`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L31240-L31293)
  - Compute `processCsTex`：[`NativeAdrenoMetalV2.mm:29274-29318`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L29274-L29318)
- **修改**：
  - 先计算 `texWritable`（移至 `_packA740Descriptor` 之前）。
  - **只读采样 (`!texWritable && tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0`)**：
    - **不要**调用 `[_cmdBuf _nmv2EnsureRotationReadSync:tex]`（既消除无意义的 `fwdRot` 中途 blit 提升，也避免破坏物理读路径）；
    - Compute 路径若该纹理在当前同一 Compute Encoder 内曾被先前 dispatch 写脏（`canon->_rotShadowDirty`），先调 `[_cmdBuf _nmv2FlushRotationDirtyTextures]` 确保 `_rotPhysRes` 最新；
    - 调用 `[tex _packA740Descriptor:... forShaderWrite:NO]`；
    - 调用 **`pushRef(tex->_rotPhysRes, 0u)`**（而非 `tex->_res`！），让 `batch_builder.rs` 钉住物理 BO 并在 `BeginRenderPass` / `DispatchCompute` 前自动发射 `BLIT WRITE -> VERTEX|FRAGMENT|COMPUTE READ` CCU+TPL1 屏障。
  - **可写存储 (`texWritable && tex->_iosRotation != 0u`)**：保持逻辑 Shadow `_res` + `_nmv2EnsureRotationReadSync:` + `_packA740Descriptor:... forShaderWrite:YES` + `pushRef(tex->_res, 1u)` + `_nmv2MarkRotationWriteTarget:`。

### Fix 3（P1 Bindless / `useResource:` 与物理访问追踪对齐）
- **位置**：
  - Render `useResource:`：[`NativeAdrenoMetalV2.mm:31986-32040`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L31986-L32040)
  - Compute `useResource:` & `_declaredResources`：[`NativeAdrenoMetalV2.mm:28806-28826`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L28806-L28826), [`28965-28969`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L28965-L28969)
  - `nm_v2_append_texture_accesses`：[`NativeAdrenoMetalV2.mm:11708-11725`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L11708-L11725)
- **修改**：
  - 当 `!isWriteBool && t->_iosRotation != 0u && t->_rotPhysRes.token_id != 0` 时，`nm_v2_batch_use_resource` 注册 `t->_rotPhysRes`（若同时可能有写或需保留 shadow，写时注册 `t->_res`，只读注册 `t->_rotPhysRes`），且 L28967 移除只读时的 `_nmv2EnsureRotationReadSync`。
  - `nm_v2_append_texture_accesses` 对直接映射（无 `_iosurfaceShadowRoot`）的旋转纹理，传入 `(!isWrite && tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0) ? tex->_rotPhysRes : tex->_res`。

### Fix 4（P1 Texture View 共享状态完整继承）
- **位置**：[`newTextureViewWithPixelFormat:`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L14765-L14772)
- **修改**：确认 `view->_rotBacking = _rotBacking;` 与 `view->_rotAllocId = _rotAllocId;` 一并继承（沿用 `W51-S36f` 的补丁）。

### Fix 5（P1 跨 Wrapper `r=0` 写 → `r=3` `MTLLoadActionLoad` 陈旧 Shadow 漏洞）
- **证据**：[log_s36i.txt](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/log_s36i.txt#L1996-L2319) 证实 `backboardd` 对同一 IOSurface（`s7`/`s3`）交替用 `r=0` 和 `r=3` wrapper 渲染。`r=0` GPU 写不会递增 `IOSurfaceGetSeed`，当前也不递增 `NMV2RotationBackingState._completedGen`，导致后续 `r=3` 执行 `MTLLoadActionLoad` 时可能跳过 `fwdRot` 读到旧 Shadow。
- **修改**：当 `r=0` IOSurface 纹理被 GPU 写入并 retire（或 encode write）时，按相同 `bKey`（`(surfId << 16) | (plane << 8)`）查找现有 `NMV2RotationBackingState`（不新建），将 `_writeGen` / `_completedGen` 递增，使后续 `r=3` `MTLLoadActionLoad` 必然触发一次 `fwdRot` 同步。

### Fix 6（P2 审计项：`copyFromTexture:` 物理坐标对齐）
- **位置**：[`NativeAdrenoMetalV2.mm:26532-26715`](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/ciscomac_src/NativeAdrenoMetalV2.mm#L26532-L26715)
- **问题**：如 §2.1 证明，`QuartzCore::copy_surface` 与 `AGX::createTextureViewForBlit` 对 `r=3` 纹理执行的是 `rotation = 0` 物理坐标拷贝；若 `sourceSize` 为物理尺寸 `(1904, 3040)` 而 `copyFromTexture:` 按逻辑 `_desc (3040, 1904)` 校验并拷贝 `_res`，会越界失败或拷错方向。
- **建议**：在 `copyFromTexture:` 对 `s->_iosRotation != 0 || d->_iosRotation != 0` 且 `sourceSize` 匹配物理尺寸时，直接对 `_rotPhysRes` 执行线性拷贝并在写目标时递增目标 `NMV2RotationBackingState`（同时保留对逻辑尺寸调用的兼容，不破坏现有 host unit tests）。

---

## 5. 下一步验证矩阵（待确认后执行）

1. **离线 Host 单元测试**（CiscoMac）：
   - 扩展 `nm_v2_host_test_texture_pack_a740_desc`：验证 `r=3` 纹理（含 `newTextureViewWithPixelFormat:`）只读打包出 `_rotPhysRes.gpu_va`、`width=physW`、`height=physH`、`stride=physBpr`、`NM_LAYOUT_LINEAR`；`forShaderWrite=YES` 打包出逻辑 `_res`。
   - 校验 `RP1 (write r=3) -> endEncoding (A2D invRot=3 to _rotPhysRes) -> RP2 (sample r=3 via _rotPhysRes)` 在 `batch_builder.rs` 中确实于 `RP2` `BeginRenderPass` 之前提升并发射带 `CACHE_FLUSH | CACHE_INVALIDATE` 的 `NM_CMD_BARRIER`，且 `RP2` 保持 GMEM 不降级。
2. **离线编译与打包**（CiscoMac + WSL `Ubuntu-22.04`）：
   - 编译 `W51-S36k` `NativeAdrenoMetalV2`，与既有 `[H33c]-110g` 内核（`elden-iomfb-rot=0` 或回归干净基线）重新打包并完成 4/4 AVB 签名与读回校验。
3. **单次实机验收标准**（待用户唤醒并授权提交与刷机）：
   - 保持 `sfr=0`（原生横屏 `r=3`）一次验证全部 5+3 项：锁屏唤醒 / 资源库 / 控制中心 / 多任务 / 回桌面无 90° 竖屏乱入；横屏 Dock `CABackdropLayer` 恢复半透明；横屏小组件、图标点击圆角与设置页分组圆角左缘 1px 黑竖线全部恢复正常。

---

## 6. `W51-S36k` 离线实现、Host 单元测试与 `H33c-110g` 镜像打包审计记录

> [!NOTE]
> 以下全部验证均为**纯离线 Host 模拟、静态分析与镜像读回校验**，明确标记为 **`hardware_qualified: false`**，不代表真机实测通过。

### 6.1 补丁脚本与源码完整性
- 补丁与 iOS 构建脚本：[build_w51s36k_mac.py](file:///D:/Desktop/Git/UniXNU_elden/scripts/build_w51s36k_mac.py)（基于 `_backup_w51s36e` 干净应用全部 40 处 `rep_once` 补丁，涵盖 Fix 1–6 + 沿用 `S36f`/`S36h` 修正 + 仅在 `#if defined(NM_V2_HOST_TEST)` 下启用的测试探针 + 跨宿主 `#if defined(__aarch64__)` / `#if !defined(NM_V2_NO_AIR_COMPILER)` 编译保护，对 iOS ARM64 release 零额外代码）。
- `UniXNU_elden` 仓库基线保持 `goal12-gpu-landscape-3d-unification @ 01e7711`，5 个受保护文件、`drivers/SwitchFairPlay/` 与 `_relay/LOCK.json` 均为 `0 diff`。

### 6.2 `CiscoMac.local` Host ObjC++ 单元测试结果（`-std=c++20 -Wall -Wextra -Werror`）
- **新增 5 组 `W51-S36k` 专项测试**（[test_w51s36k_rot_host.mm](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/test_w51s36k_rot_host.mm)，运行器 [run_w51s36k_host_tests_mac.py](file:///C:/Users/Cisco%20He/.gemini/antigravity/brain/271dab9e-f899-4113-aba8-7c4f8c7ad143/scratch/run_w51s36k_host_tests_mac.py)）：**5/5 PASS**
  1. `test_fix1_and_fix4_descriptors_views_and_cache`：验证 `r=3` 物理读描述符（`128×256`、`NM_LAYOUT_LINEAR`、`_rotPhysRes.gpu_va`）与写描述符（`256×128` 逻辑 `_res`）交替缓存无污染，以及 `newTextureViewWithPixelFormat:BGRA8Unorm_sRGB` 完整继承 `_rotBacking` / `_rotAllocId` 并保留 sRGB 格式。
  2. `test_fix2a_and_fix3_graphics_sampling_barrier_and_pm4`：验证 `RP1(write r=3)` → `endEncoding` A2D `invRot=3`（`blits=1`）→ `RP2(sample r=3 + useResource:Read)` 实现 **`0 fwdRot`**，冻结 `NmCommandBatch` 确认 `BEGIN_PASS(1) -> END_PASS(1) -> BLIT_COPY_TEXTURE -> hoisted BARRIER(flags=0xe = SAFE_SPLIT|CACHE_FLUSH|CACHE_INVALIDATE) -> BEGIN_PASS(2)`，完整 A740/A830 PM4 IB 生成 `1268` words。
  3. `test_fix2b_compute_readonly_and_same_cb_write_then_read`：验证只读 CS dispatch **`0 fwdRot`**，同 Encoder 内 CS 写后 CS 读自动预刷脏 Shadow（`flushCount >= 1`）。
  4. `test_fix5_cross_wrapper_r0_write_to_r3_load_action_load`：验证跨 CB 及同 CB 内 `r=0` 写入同一 IOSurface 均递增 `backingCompGen`，触发后续 `r=3` `MTLLoadActionLoad` 执行 `fwdRot`（`readCount == 1`）。
  5. `test_fix6_copy_from_texture_full_and_subrect_physical`：验证全图物理 `128×256` 双向拷贝 **`0 fwdRot`** + 目标 Shadow 失效 + 后续 `LoadActionLoad` 同步，以及超越逻辑高度 `128` 的物理子矩形拷贝 `(16,140)+(64,100)` 与 `(8,150)+(48,90)` 在 IOSurface 内存逐像素一致。
- **既有 `nmv2_objc_runtime_test.mm` 兼容回归**（38 个链接兼容用例）：**33/38 PASS**（覆盖全部纹理、IOSurface LRU、Blit、Bindless、Compute、BC1–BC7、深度模板、ArgumentEncoder、GL/DrawBundle 与遮挡查询）。其余 5 项失败均为 `W51-S36e` 基线与更新版上游测试用例的既有有意差异（Tier2 argbuf/barycentrics、`reflectionWithOptions:completionHandler:`、Metal3 family、MSAA 4x 策略、`generateMipmapLevel:slice:`），`W51-S36k` 引入回归为 **0**。

### 6.3 `W51-S36k` iOS ARM64 Bundle 签名与静态检查
- 产物路径：[NativeAdrenoMetalV2](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/w51s36k/NativeAdrenoMetalV2)（元数据 [summary.json](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/w51s36k/summary.json)）
- **大小**：`15,018,080 B`
- **SHA-256**：`b8497be02ce64be2a7c430d5b54f89e6570a0a94672217e7c76dbfc83b2a1e53`
- **CDHash**：`2a347cce4f2b9be52667d54bfa4c086dd3bc43cd`
- **签名与依赖门禁**：`codesign --verify --strict` PASS；嵌入式 `CodeDirectory v=0x20400` 实测 `page_size=4096`（`n_code=3634`, `Identifier=org.blu-sharky.NativeAdrenoMetalV2`）；`otool -L` **0 `IOKit`**；`nm -g` **0 `host_test`** 导出符号；二进制内含 `W51S36K-ROT` 锚点（2 处）。

### 6.4 WSL `Ubuntu-22.04` `H33c-110g + W51-S36k` 离线打包与 4/4 AVB/读回审计
- 内核与 Prelink 门禁：`native.macho` = `34,382,048 B`，`mod_init=824 B`，`0 FP/SIMD`，`0-UBSAN`，`R2-UFS-02` 真实 `0x35` sync 门禁 PASS，`Prelink 30/30`（`67,227,648 B`）。
- 输出目录与清单：[manifest-h33c-110g-s36k.json](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/s36k/manifest-h33c-110g-s36k.json)（`hardware_qualified: false`）。
- AVB 签名策略：`rollback_index=1738713600` / `rollback_index_location=0` / `parent=3`，`avb_guard.check_image(..., 'boot_a')` 4/4 PASS，`props == stock_meta['props']`。
- 最终 `.img` 端到端读回校验（4/4 PASS）：验证 TrustCache 含 `W51-S36k` CDHash + `launchd` CDHash (`4bc4e2a3...`) + `elden-appregd` CDHash (`2231b266...`)；直接从最终 `.img` 解压 `NGPUADD2` 验证 `NativeAdrenoMetalV2` SHA-256 精确匹配且含 `W51S36K-ROT` 锚点；`boot-args <= 1023 B`、`elden-audio=0`、`elden-bt-poll-ms=2`、9V PD + 1.5A `USB_ICL` 参数及 FAT16 余量全部通过。

| 镜像文件 | Session ID | `boot-args` | FAT16 余量 | SHA-256 | AVB / 读回 |
|---|---|---|---|---|---|
| [boot-signed-h33c-110g-120hz-pen.img](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/s36k/boot-signed-h33c-110g-120hz-pen.img) | `3f142cbd4a0c5f28` | `738 B` | `1.48 MiB` | `c0a38dc82782405bfd1557a6774265d3d773d9fe167f8af5cb5f0927842472e1` | `OK / OK` |
| [boot-signed-h33c-110g-144hz-pen.img](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/s36k/boot-signed-h33c-110g-144hz-pen.img) | `a59fa68e669015d0` | `738 B` | `1.48 MiB` | `6d8748bdf84ada94318b4dcbeb7b8b06ba2be5053c5adf635b72405b894ae8b0` | `OK / OK` |
| [boot-signed-h33c-110g-165hz-full.img](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/s36k/boot-signed-h33c-110g-165hz-full.img) | `891608e5ff7f27ca` | `738 B` | `1.48 MiB` | `63dc5a6d740853755955ade70fe7b2b8b20fb208287348a7a6903a3f76334ae7` | `OK / OK` |
| [boot-signed-h33c-110g-120hz-pixreg-bench.img](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/s36k/boot-signed-h33c-110g-120hz-pixreg-bench.img) | `32f6671f05e7cb7b` | `842 B` | `1.46 MiB` | `bc894462e03924a1d2bcc6bb6cde6f93f83e010b47c7434615dfd8108e97fc6d` | `OK / OK` |

### 6.5 上机前待确认事项
1. 按 [AGENTS.md](file:///D:/Desktop/Git/UniXNU_elden/AGENTS.md) 规则，刷机前需先将 [build_w51s36k_mac.py](file:///D:/Desktop/Git/UniXNU_elden/scripts/build_w51s36k_mac.py)（及需要固化到仓库的打包配置）显式路径 `commit + push` 至 `UniXNU_elden`。
2. 设备切入 fastboot 且确认 fresh 电压 `>= 3500 mV` 后，优先以 [boot-signed-h33c-110g-165hz-full.img](file:///D:/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h33c-110g/s36k/boot-signed-h33c-110g-165hz-full.img)（`session=891608e5ff7f27ca`）执行单次真机实测并自动回程恢复 Stock Android 绿锁。
