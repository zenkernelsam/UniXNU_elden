#!/usr/bin/env python3
"""W51-S36k clean root-cause fix & build script for CiscoMac (~/w51-nmv2-build).

Applies cleanly and idempotently on top of:
  - `_backup_w51s36e/NativeMetal/objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm`
  - `_backup_w51s36e/NativeMetal/cpp/pm4-a740/src/emitter.cpp` (zero X-ray probe spam)
  - `_backup_w51s36f/NativeMetal/cpp/pm4-a740/src/sysmem_3d.cpp` (fast CCU barrier)

Carried-forward non-probe S36f/S36h hygiene fixes:
  - nm_v2_resource_mark_cpu_written() after rotated shadow BO memset(0).
  - Async retire guard aligned with sync path.
  - _rotBackingMap keyed by (surfId, physW, physH, plane); reset only on rotation change.

W51-S36k 6 surgical root-cause fixes (Apple AGX / QuartzCore rotation semantics):
  1. `_packA740Descriptor:forShaderWrite:`: read-only shader sampling of a rotated
     IOSurface texture binds physical `_rotPhysRes` (`_rotPhysW x _rotPhysH`, linear)
     preserving view pixelFormat/swizzle/minLod; writable bindings pack logical `_res`
     and bypass the descriptor cache so read & write descriptors never alias.
  2. Graphics `processTexSlot` + Compute `_dispatchInternalWithGrid:` / `processCsTex`:
     read-only rotated textures bind `_rotPhysRes` with ZERO `fwdRot` read-sync blit;
     same-CB compute write -> read flushes dirty rotated shadow before dispatch.
  3. `nm_v2_append_texture_accesses`, compute `_replayDeclaredResourcesToCurrentBatch` /
     `useResource:usage:`, and render `useResource:usage:stages:` track `_rotPhysRes`
     for read-only rotated textures so Rust sync/barrier & direct-lease alias tracking
     matches actual hardware bindings.
  4. `newTextureViewWithPixelFormat:` propagates `_rotBacking` & `_rotAllocId`; 3D
     depthPlane `subTex` propagates `_rotAllocId`.
  5. Cross-wrapper `r=0` write -> `r=3` `MTLLoadActionLoad` coherence: non-rotated
     IOSurface writes bump any existing `NMV2RotationBackingState` generation (gated
     by lock-free `_hasAnyRotationBacking`), and `_nmv2EnsureRotationReadSync:` no
     longer suppresses `fwdRot` when `bComp > canon->_rotLocalWriteGen` (same-CB
     `r=3 -> r=0 -> r=3` coherence).
  6. `copyFromTexture:` physical backing alignment for rotated IOSurface textures
     (full-surface GPU A2D direct copy between physical BOs + sub-rect physical copy,
     with dirty-shadow pre-flush on source and shadow invalidation + backing gen bump
     on destination).

Supports `--patch-only` to apply patches for host unit testing before iOS ARM64 build.
"""
import argparse
import hashlib
import json
import pathlib
import re
import shutil
import subprocess

BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
S36B_OUT = BASE / "_out_w51s36b"
OUT = BASE / "_out_w51s36k"
BAK_S36E = BASE / "_backup_w51s36e"
BAK_S36F = BASE / "_backup_w51s36f"

MM = ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
EMITTER = ROOT / "cpp/pm4-a740/src/emitter.cpp"
SYS3D = ROOT / "cpp/pm4-a740/src/sysmem_3d.cpp"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
AIR_LIB = S36B_OUT / "libair_to_nir_arm64.a"
MESA_BLD = BASE / "mesa-build-ios17-arm64"
INFO_PLIST = BASE / "Info.plist"


def rep_once(path: pathlib.Path, old: str, new: str, label: str) -> None:
    txt = path.read_text("utf-8")
    cnt = txt.count(old)
    assert cnt == 1, f"[{label}] expected 1 occurrence in {path.name}, found {cnt}"
    path.write_text(txt.replace(old, new, 1), "utf-8")
    print(f"[PATCH] {label}", flush=True)


def apply_patches() -> None:
    # 1. Restore clean baseline files (zero S36f/S36h/S36j probe spam; clean fast CCU barrier).
    for src_bak, dst in [
        (BAK_S36E / MM.relative_to(BASE), MM),
        (BAK_S36E / EMITTER.relative_to(BASE), EMITTER),
        (BAK_S36F / SYS3D.relative_to(BASE), SYS3D),
    ]:
        assert src_bak.is_file(), f"Missing clean backup {src_bak}"
        shutil.copy2(src_bak, dst)
        print(f"[RESTORE] {dst.name} <- {src_bak.parent.parent.parent.parent.name if dst == MM else src_bak}", flush=True)

    # 2. Bump build tag + single-shot creation log anchor (zero extra probe spam).
    rep_once(
        MM,
        '#define NM_V2_BUILD_TAG "W51-S36c"',
        '#define NM_V2_BUILD_TAG "W51-S36k"',
        "Bump NM_V2_BUILD_TAG -> W51-S36k",
    )
    rep_once(
        MM,
        'nm_v2_oslog_err("W51S28-ROT unaligned_shadow_ok r=%u log=%ux%u phys=%ux%u bpr=%zu->%u->%u",',
        'nm_v2_oslog_err("W51S36K-ROT unaligned_shadow_ok r=%u log=%ux%u phys=%ux%u bpr=%zu->%u->%u",',
        "Stamp W51S36K-ROT in unaligned rotated creation log",
    )
    rep_once(
        MM,
        'nm_v2_oslog_err("W51S15-ROT newTex r=%u log=%ux%u phys=%ux%u bpr=%zu->%u",',
        'nm_v2_oslog_err("W51S36K-ROT newTex r=%u log=%ux%u phys=%ux%u bpr=%zu->%u",',
        "Stamp W51S36K-ROT in direct rotated creation log",
    )

    # 3. Single-source-of-truth rotation backing key helper + DeviceState ivar/method (Fix 5).
    rep_once(
        MM,
        """    os_unfair_lock _rotBackingLock;
    NSMutableDictionary<NSNumber *, NMV2RotationBackingState *> *_rotBackingMap;""",
        """    os_unfair_lock _rotBackingLock;
    NSMutableDictionary<NSNumber *, NMV2RotationBackingState *> *_rotBackingMap;
    std::atomic<bool> _hasAnyRotationBacking;""",
        "Fix 5: add _hasAnyRotationBacking atomic flag on NMV2DeviceState",
    )
    rep_once(
        MM,
        """@interface NMV2DeviceState : NSObject {""",
        """static inline uint64_t nm_v2_rot_backing_key(uint32_t surfId,
                                             IOSurfaceRef iosurface,
                                             uint32_t physW,
                                             uint32_t physH,
                                             NSUInteger plane) {
    return (surfId != 0u)
        ? (((uint64_t)surfId << 32) |
           (((uint64_t)physW & 0x1FFFULL) << 19) |
           (((uint64_t)physH & 0x1FFFULL) << 6) |
           ((uint64_t)plane & 0x3FULL))
        : ((uint64_t)(uintptr_t)iosurface ^ ((uint64_t)plane << 48));
}

@interface NMV2DeviceState : NSObject {""",
        "Fix 5 / S36h: add nm_v2_rot_backing_key helper",
    )
    rep_once(
        MM,
        """- (NMV2RotationBackingState *)_acquireRotationBackingForKey:(uint64_t)key
                                                iosurfaceId:(uint32_t)surfId
                                                   rotation:(uint8_t)rot
                                                  physToken:(uint32_t)physTok;""",
        """- (NMV2RotationBackingState *)_acquireRotationBackingForKey:(uint64_t)key
                                                iosurfaceId:(uint32_t)surfId
                                                   rotation:(uint8_t)rot
                                                  physToken:(uint32_t)physTok;
- (void)_bumpExistingRotationBackingForKey:(uint64_t)key;""",
        "Fix 5: declare _bumpExistingRotationBackingForKey: on NMV2DeviceState",
    )
    rep_once(
        MM,
        """    _rotBackingLock = OS_UNFAIR_LOCK_INIT;
    _rotBackingMap = [[NSMutableDictionary alloc] init];""",
        """    _rotBackingLock = OS_UNFAIR_LOCK_INIT;
    _rotBackingMap = [[NSMutableDictionary alloc] init];
    _hasAnyRotationBacking.store(false, std::memory_order_relaxed);""",
        "Fix 5: initialize _hasAnyRotationBacking to false",
    )
    rep_once(
        MM,
        """        _rotBackingMap[kObj] = bs;
    } else {
        os_unfair_lock_lock(&bs->_lock);
        if (physTok != 0u) bs->_physicalToken = physTok;
        if (rot != 0u) bs->_rotation = rot;
        bs->_lastTouchSeq.store(touchSeq, std::memory_order_relaxed);
        os_unfair_lock_unlock(&bs->_lock);
    }
    os_unfair_lock_unlock(&_rotBackingLock);
    return bs;
}""",
        """        _rotBackingMap[kObj] = bs;
    } else {
        os_unfair_lock_lock(&bs->_lock);
        const uint8_t oldRot = bs->_rotation;
        if (oldRot != 0u && rot != 0u && oldRot != rot) {
            bs->_writeGen = 0ULL;
            bs->_encodedGen = 0ULL;
            bs->_completedGen = 0ULL;
            bs->_producerFence = 0ULL;
            bs->_physicalSeed = 0u;
            bs->_seedValid = NO;
            bs->_recoveryEpoch += 1u;
        }
        if (physTok != 0u) bs->_physicalToken = physTok;
        if (rot != 0u) bs->_rotation = rot;
        bs->_lastTouchSeq.store(touchSeq, std::memory_order_relaxed);
        os_unfair_lock_unlock(&bs->_lock);
    }
    _hasAnyRotationBacking.store(true, std::memory_order_release);
    os_unfair_lock_unlock(&_rotBackingLock);
    return bs;
}

- (void)_bumpExistingRotationBackingForKey:(uint64_t)key {
    if (!_hasAnyRotationBacking.load(std::memory_order_acquire)) return;
    NSNumber *kObj = @(key);
    NMV2RotationBackingState *bs = nil;
    os_unfair_lock_lock(&_rotBackingLock);
    if (_rotBackingMap) {
        bs = _rotBackingMap[kObj];
    }
    os_unfair_lock_unlock(&_rotBackingLock);
    if (!bs) return;
    os_unfair_lock_lock(&bs->_lock);
    uint64_t nextGen = bs->_writeGen;
    if (bs->_encodedGen > nextGen) nextGen = bs->_encodedGen;
    if (bs->_completedGen > nextGen) nextGen = bs->_completedGen;
    nextGen += 1ULL;
    bs->_writeGen = nextGen;
    bs->_encodedGen = nextGen;
    bs->_completedGen = nextGen;
    os_unfair_lock_unlock(&bs->_lock);
}""",
        "Fix 5 / S36h: reset backing only on rotation change + _bumpExistingRotationBackingForKey:",
    )

    # 4. NMV2Texture predicate + _packA740Descriptor:forShaderWrite: declaration (Fix 1).
    rep_once(
        MM,
        """- (BOOL)_packA740Descriptor:(uint32_t[16])outDwords;
- (BOOL)_nmv2NeedsRotationReadSync;
- (void)_nmv2MarkRotationSeedSynced;
- (void)_nmv2MarkRotationShadowDirty;
@end

static inline uint32_t nm_v2_tex_hw_sample_count(NMV2Texture *tex) {
    if (!tex) return 1u;
    if (tex->_hwSampleCount != 0u) return tex->_hwSampleCount;
    return (tex->_desc && tex->_desc.sampleCount) ? (uint32_t)tex->_desc.sampleCount : 1u;
}""",
        """- (BOOL)_packA740Descriptor:(uint32_t[16])outDwords;
- (BOOL)_packA740Descriptor:(uint32_t[16])outDwords forShaderWrite:(BOOL)forShaderWrite;
- (BOOL)_nmv2NeedsRotationReadSync;
- (void)_nmv2MarkRotationSeedSynced;
- (void)_nmv2MarkRotationShadowDirty;
@end

static inline uint32_t nm_v2_tex_hw_sample_count(NMV2Texture *tex) {
    if (!tex) return 1u;
    if (tex->_hwSampleCount != 0u) return tex->_hwSampleCount;
    return (tex->_desc && tex->_desc.sampleCount) ? (uint32_t)tex->_desc.sampleCount : 1u;
}

static inline BOOL nm_v2_tex_uses_rot_phys_for_read(__unsafe_unretained NMV2Texture *tex, BOOL isWrite) {
    return (tex != nil && !isWrite && tex->_iosRotation != 0u &&
            tex->_rotPhysRes.token_id != 0 && tex->_rotPhysRes.gpu_va != 0ULL &&
            tex->_rotPhysW > 0u && tex->_rotPhysH > 0u && tex->_rotPhysBpr > 0u &&
            tex->_baseMipLevel == 0u && tex->_baseArrayLayer == 0u &&
            tex->_plane1Res.gpu_va == 0ULL);
}""",
        "Fix 1: declare _packA740Descriptor:forShaderWrite: and nm_v2_tex_uses_rot_phys_for_read",
    )

    # 5. Declare new NMV2CommandBuffer helpers on @interface (Fix 5 & Fix 6).
    rep_once(
        MM,
        """- (void)_deliverPresentsAndFinishCompletion:(NSArray<NMV2PendingPresent *> *)presents
                              shouldPresent:(BOOL)shouldPresent
                                   waitCode:(int32_t)wrc
                               fenceRetired:(BOOL)fenceRetired
                                deviceState:(NMV2DeviceState *)capturedState;
@end""",
        """- (void)_deliverPresentsAndFinishCompletion:(NSArray<NMV2PendingPresent *> *)presents
                              shouldPresent:(BOOL)shouldPresent
                                   waitCode:(int32_t)wrc
                               fenceRetired:(BOOL)fenceRetired
                                deviceState:(NMV2DeviceState *)capturedState;
- (void)_nmv2MarkTextureWritten:(NMV2Texture *)tex;
- (void)_nmv2InvalidateRotationShadowAfterDirectPhysWrite:(NMV2Texture *)tex;
@end""",
        "Fix 5/6: declare _nmv2MarkTextureWritten: and _nmv2InvalidateRotationShadowAfterDirectPhysWrite:",
    )

    # 6. Fix 3a: nm_v2_append_texture_accesses records _rotPhysRes on rotated read-only accesses.
    rep_once(
        MM,
        """    } else {
        NMV2PhysRange pr{};
        if (nm_v2_texture_effective_phys_range(tex, &pr)) {
            out.push_back(NMV2CmdPhysAccess{nil, pr, tex->_res, isWrite});
        }
    }""",
        """    } else {
        NMV2PhysRange pr{};
        if (nm_v2_texture_effective_phys_range(tex, &pr)) {
            const NmV2ResourceInfo &accRes =
                nm_v2_tex_uses_rot_phys_for_read(tex, isWrite) ? tex->_rotPhysRes : tex->_res;
            out.push_back(NMV2CmdPhysAccess{nil, pr, accRes, isWrite});
        }
    }""",
        "Fix 3a: nm_v2_append_texture_accesses uses _rotPhysRes for rotated read-only accesses",
    )

    # 7. Fix 4a: newTextureViewWithPixelFormat: propagates _rotBacking and _rotAllocId.
    rep_once(
        MM,
        """    view->_iosRotation = _iosRotation;
    view->_rotPhysRes = _rotPhysRes;
    view->_rotPhysW = _rotPhysW;
    view->_rotPhysH = _rotPhysH;
    view->_rotPhysBpr = _rotPhysBpr;
    view->_rotLastSyncedSeed = _rotLastSyncedSeed;
    view->_rotSeedValid = _rotSeedValid;
    view->_rotShadowDirty = _rotShadowDirty;
    view->_iosurfaceShadowRoot = _iosurfaceShadowRoot;
    view->_plane1ShadowRoot = _plane1ShadowRoot;
    view->_ownsShadowRootRef = NO; // Parent texture strongly retained via _parentTexture owns the root refcount.""",
        """    view->_iosRotation = _iosRotation;
    view->_rotBacking = _rotBacking;
    view->_rotAllocId = _rotAllocId;
    view->_rotPhysRes = _rotPhysRes;
    view->_rotPhysW = _rotPhysW;
    view->_rotPhysH = _rotPhysH;
    view->_rotPhysBpr = _rotPhysBpr;
    view->_rotLastSyncedSeed = _rotLastSyncedSeed;
    view->_rotSeedValid = _rotSeedValid;
    view->_rotShadowDirty = _rotShadowDirty;
    view->_iosurfaceShadowRoot = _iosurfaceShadowRoot;
    view->_plane1ShadowRoot = _plane1ShadowRoot;
    view->_ownsShadowRootRef = NO; // Parent texture strongly retained via _parentTexture owns the root refcount.""",
        "Fix 4a: newTextureViewWithPixelFormat: propagates _rotBacking & _rotAllocId",
    )

    # 8. Fix 1b: _packA740Descriptor:forShaderWrite: implementation (cache-safe physical read packing).
    rep_once(
        MM,
        """- (BOOL)_packA740Descriptor:(uint32_t[16])outDwords {
    if (!outDwords || !_desc || _res.gpu_va == 0) return NO;
    if (_cachedA740DescState.load(std::memory_order_acquire) == 2u && _cachedA740DescGpuVa == _res.gpu_va) {
        memcpy(outDwords, _cachedA740Descriptor, sizeof(_cachedA740Descriptor));
        return YES;
    }
    NmA740TextureDescParams p{};
    p.gpu_va = _res.gpu_va;
    p.plane1_gpu_va = _plane1Res.gpu_va;
    p.width = _hwDescWidth ? _hwDescWidth : (uint32_t)_desc.width;
    p.height = _hwDescHeight ? _hwDescHeight : (uint32_t)_desc.height;
    p.depth_or_layers =
        (_desc.textureType == MTLTextureType3D)
            ? (uint32_t)(_desc.depth ? _desc.depth : 1)
            : (uint32_t)nm_v2_total_slices_for_desc(_desc);
    p.stride_bytes = _hwDescStride ? _hwDescStride : (uint32_t)_bytesPerRow;
    p.plane1_stride_bytes = (uint32_t)_plane1BytesPerRow;
    p.mip_levels = _hwDescMips ? _hwDescMips : (uint32_t)(_desc.mipmapLevelCount ? _desc.mipmapLevelCount : 1);
    const uint32_t hwSamples = nm_v2_tex_hw_sample_count(self);
    p.sample_count = hwSamples;
    p.pixel_format = _nmPixelFormat ? _nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)_desc.pixelFormat);
    p.layout = _layout;
    p.tex_type = nm_v2_map_tex_type(_desc.textureType);
    if (hwSamples == 1u && p.tex_type == NM_A740_TEX_2D_MS) {
        p.tex_type = NM_A740_TEX_2D;
    }
    const BOOL needsExplicitArrayPitch =
        (p.depth_or_layers > 1u) || (p.tex_type == NM_A740_TEX_3D) ||
        (p.tex_type == NM_A740_TEX_CUBE) || (_layout != NM_LAYOUT_LINEAR);
    p.array_pitch_bytes = needsExplicitArrayPitch ? _layerSizeBytes : 0u;
    p.chroma_midpoint_x = 1;
    p.chroma_midpoint_y = 1;
    // Pack into a local buffer: encoders on different threads can pack the same texture at once, and
    // must never write the shared cache while another thread copies it.
    uint32_t localDesc[16];
    if (nm_a740_pack_texture_descriptor_ex(&p, _swizzle, _minLodClamp, localDesc) != NM_EMIT_OK) {
        return NO;
    }
    uint8_t expected = 0u;
    if (_cachedA740DescState.compare_exchange_strong(expected, 1u, std::memory_order_acq_rel,
                                                     std::memory_order_relaxed)) {
        memcpy(_cachedA740Descriptor, localDesc, sizeof(localDesc));
        _cachedA740DescGpuVa = _res.gpu_va;
        _cachedA740DescState.store(2u, std::memory_order_release);
    }
    memcpy(outDwords, localDesc, sizeof(localDesc));
    return YES;
}""",
        """- (BOOL)_packA740Descriptor:(uint32_t[16])outDwords {
    return [self _packA740Descriptor:outDwords forShaderWrite:NO];
}
- (BOOL)_packA740Descriptor:(uint32_t[16])outDwords forShaderWrite:(BOOL)forShaderWrite {
    if (!outDwords || !_desc) return NO;
    const BOOL useRotPhys = nm_v2_tex_uses_rot_phys_for_read(self, forShaderWrite);
    const uint64_t effGpuVa = useRotPhys ? _rotPhysRes.gpu_va : _res.gpu_va;
    if (effGpuVa == 0ULL) return NO;
    const BOOL canUseCache = !(forShaderWrite && _iosRotation != 0u && _rotPhysRes.gpu_va != 0ULL);
    if (canUseCache &&
        _cachedA740DescState.load(std::memory_order_acquire) == 2u &&
        _cachedA740DescGpuVa == effGpuVa) {
        memcpy(outDwords, _cachedA740Descriptor, sizeof(_cachedA740Descriptor));
        return YES;
    }
    NmA740TextureDescParams p{};
    if (useRotPhys) {
        // W51-S36k: Apple AGX / QuartzCore samples rotated IOSurface textures from the
        // physical unrotated backing (QuartzCore rotates shader UVs); only render-target
        // writes and writable shader images operate in rotated logical shadow space.
        p.gpu_va = _rotPhysRes.gpu_va;
        p.plane1_gpu_va = 0ULL;
        p.width = _rotPhysW;
        p.height = _rotPhysH;
        p.depth_or_layers = 1u;
        p.stride_bytes = _rotPhysBpr;
        p.plane1_stride_bytes = 0u;
        p.mip_levels = 1u;
        p.sample_count = 1u;
        p.pixel_format = _nmPixelFormat ? _nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)_desc.pixelFormat);
        p.layout = NM_LAYOUT_LINEAR;
        p.tex_type = nm_v2_map_tex_type(_desc.textureType);
        if (p.tex_type == NM_A740_TEX_2D_MS) {
            p.tex_type = NM_A740_TEX_2D;
        }
        p.array_pitch_bytes = 0u;
    } else {
        p.gpu_va = _res.gpu_va;
        p.plane1_gpu_va = _plane1Res.gpu_va;
        p.width = _hwDescWidth ? _hwDescWidth : (uint32_t)_desc.width;
        p.height = _hwDescHeight ? _hwDescHeight : (uint32_t)_desc.height;
        p.depth_or_layers =
            (_desc.textureType == MTLTextureType3D)
                ? (uint32_t)(_desc.depth ? _desc.depth : 1)
                : (uint32_t)nm_v2_total_slices_for_desc(_desc);
        p.stride_bytes = _hwDescStride ? _hwDescStride : (uint32_t)_bytesPerRow;
        p.plane1_stride_bytes = (uint32_t)_plane1BytesPerRow;
        p.mip_levels = _hwDescMips ? _hwDescMips : (uint32_t)(_desc.mipmapLevelCount ? _desc.mipmapLevelCount : 1);
        const uint32_t hwSamples = nm_v2_tex_hw_sample_count(self);
        p.sample_count = hwSamples;
        p.pixel_format = _nmPixelFormat ? _nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)_desc.pixelFormat);
        p.layout = _layout;
        p.tex_type = nm_v2_map_tex_type(_desc.textureType);
        if (hwSamples == 1u && p.tex_type == NM_A740_TEX_2D_MS) {
            p.tex_type = NM_A740_TEX_2D;
        }
        const BOOL needsExplicitArrayPitch =
            (p.depth_or_layers > 1u) || (p.tex_type == NM_A740_TEX_3D) ||
            (p.tex_type == NM_A740_TEX_CUBE) || (_layout != NM_LAYOUT_LINEAR);
        p.array_pitch_bytes = needsExplicitArrayPitch ? _layerSizeBytes : 0u;
    }
    p.chroma_midpoint_x = 1;
    p.chroma_midpoint_y = 1;
    // Pack into a local buffer: encoders on different threads can pack the same texture at once, and
    // must never write the shared cache while another thread copies it.
    uint32_t localDesc[16];
    if (nm_a740_pack_texture_descriptor_ex(&p, _swizzle, _minLodClamp, localDesc) != NM_EMIT_OK) {
        return NO;
    }
    if (canUseCache) {
        uint8_t expected = 0u;
        if (_cachedA740DescState.compare_exchange_strong(expected, 1u, std::memory_order_acq_rel,
                                                         std::memory_order_relaxed)) {
            memcpy(_cachedA740Descriptor, localDesc, sizeof(localDesc));
            _cachedA740DescGpuVa = effGpuVa;
            _cachedA740DescState.store(2u, std::memory_order_release);
        }
    }
    memcpy(outDwords, localDesc, sizeof(localDesc));
    return YES;
}""",
        "Fix 1b: _packA740Descriptor:forShaderWrite: packs physical backing on rotated reads (cache-safe)",
    )

    # 9. Fix 5b: _nmv2EnsureRotationReadSync: same-CB r=3 -> r=0 -> r=3 guard + _nmv2MarkTextureWritten:
    #    and _nmv2InvalidateRotationShadowAfterDirectPhysWrite:.
    rep_once(
        MM,
        """    // W51-S32 Fix A/D: Do not overwrite THIS wrapper's logical shadow BO while it has
    // unretired local writes. If a DIFFERENT wrapper has un-flushed writes on the shared
    // backing, flush our own dirty list first (if any) and note the cross-wrapper hazard.
    if (canon->_rotShadowDirty || canon->_rotLocalWriteGen > canon->_rotCompletedGen) return;
    NMV2RotationBackingState *bs = canon->_rotBacking;
    uint64_t bWrite = 0ULL, bEnc = 0ULL, bComp = 0ULL;
    if (bs) {
        os_unfair_lock_lock(&bs->_lock);
        bWrite = bs->_writeGen;
        bEnc = bs->_encodedGen;
        bComp = bs->_completedGen;
        os_unfair_lock_unlock(&bs->_lock);
        if (bWrite > bEnc && _rotDirtyTextures && _rotDirtyTextures.count > 0) {
            // Another wrapper in the same CB wrote to the same backing — flush it first!
            BOOL sameBackingDirty = NO;
            for (NMV2Texture *dt in _rotDirtyTextures) {
                if (dt && dt->_rotBacking == bs) { sameBackingDirty = YES; break; }
            }
            if (sameBackingDirty) {
                [self _nmv2FlushRotationDirtyTextures];
                os_unfair_lock_lock(&bs->_lock);
                bWrite = bs->_writeGen;
                bEnc = bs->_encodedGen;
                bComp = bs->_completedGen;
                os_unfair_lock_unlock(&bs->_lock);
            }
        }
        if (bWrite > bComp) {
            gNmv2RotCntPhysReadBeforeFlush.fetch_add(1u, std::memory_order_relaxed);
            nm_v2_rot_ring_emit(kNMV2RotEvDump, canon->_rotAllocId,
                                canon->_iosurface ? IOSurfaceGetID(canon->_iosurface) : 0u,
                                canon->_rotPhysRes.token_id, canon->_iosRotation,
                                (uint8_t)canon->_iosurfacePlane,
                                (uint16_t)(canon->_desc ? canon->_desc.width : 0u),
                                (uint16_t)(canon->_desc ? canon->_desc.height : 0u),
                                bWrite, bComp, 0ULL, 2u, 2u);
        }
    }""",
        """    // W51-S32 Fix A/D + W51-S36k Fix 5: Do not overwrite THIS wrapper's logical shadow BO
    // while it is still dirty or has the latest unretired write on the shared backing.
    // However, if another wrapper (e.g. a non-rotated r=0 render pass or physical blit in the
    // SAME CB) advanced `bs->_completedGen` beyond `canon->_rotLocalWriteGen`, we MUST allow
    // `fwdRot` to re-import the newer physical pixels into the logical shadow BO!
    if (canon->_rotShadowDirty) return;
    NMV2RotationBackingState *bs = canon->_rotBacking;
    uint64_t bWrite = 0ULL, bEnc = 0ULL, bComp = 0ULL;
    if (bs) {
        os_unfair_lock_lock(&bs->_lock);
        bWrite = bs->_writeGen;
        bEnc = bs->_encodedGen;
        bComp = bs->_completedGen;
        os_unfair_lock_unlock(&bs->_lock);
        if (bWrite > bEnc && _rotDirtyTextures && _rotDirtyTextures.count > 0) {
            // Another wrapper in the same CB wrote to the same backing — flush it first!
            BOOL sameBackingDirty = NO;
            for (NMV2Texture *dt in _rotDirtyTextures) {
                if (dt && dt->_rotBacking == bs) { sameBackingDirty = YES; break; }
            }
            if (sameBackingDirty) {
                [self _nmv2FlushRotationDirtyTextures];
                os_unfair_lock_lock(&bs->_lock);
                bWrite = bs->_writeGen;
                bEnc = bs->_encodedGen;
                bComp = bs->_completedGen;
                os_unfair_lock_unlock(&bs->_lock);
            }
        }
        if (canon->_rotLocalWriteGen > canon->_rotCompletedGen && bComp <= canon->_rotLocalWriteGen) {
            return;
        }
        if (bWrite > bComp) {
            gNmv2RotCntPhysReadBeforeFlush.fetch_add(1u, std::memory_order_relaxed);
            nm_v2_rot_ring_emit(kNMV2RotEvDump, canon->_rotAllocId,
                                canon->_iosurface ? IOSurfaceGetID(canon->_iosurface) : 0u,
                                canon->_rotPhysRes.token_id, canon->_iosRotation,
                                (uint8_t)canon->_iosurfacePlane,
                                (uint16_t)(canon->_desc ? canon->_desc.width : 0u),
                                (uint16_t)(canon->_desc ? canon->_desc.height : 0u),
                                bWrite, bComp, 0ULL, 2u, 2u);
        }
    } else if (canon->_rotLocalWriteGen > canon->_rotCompletedGen) {
        return;
    }""",
        "Fix 5b: allow fwdRot when same-CB r=0/phys write bumped bComp > _rotLocalWriteGen",
    )

    rep_once(
        MM,
        """    nm_v2_rot_ring_emit(kNMV2RotEvWrite, canon->_rotAllocId, sid, canon->_rotPhysRes.token_id,
                        canon->_iosRotation, (uint8_t)canon->_iosurfacePlane,
                        (uint16_t)(canon->_desc ? canon->_desc.width : 0u),
                        (uint16_t)(canon->_desc ? canon->_desc.height : 0u),
                        canon->_rotWriteGen, canon->_rotEncodedGen, 0ULL, _rotSegSeq, 0u);
}""",
        """    nm_v2_rot_ring_emit(kNMV2RotEvWrite, canon->_rotAllocId, sid, canon->_rotPhysRes.token_id,
                        canon->_iosRotation, (uint8_t)canon->_iosurfacePlane,
                        (uint16_t)(canon->_desc ? canon->_desc.width : 0u),
                        (uint16_t)(canon->_desc ? canon->_desc.height : 0u),
                        canon->_rotWriteGen, canon->_rotEncodedGen, 0ULL, _rotSegSeq, 0u);
}
- (void)_nmv2MarkTextureWritten:(NMV2Texture *)tex {
    if (!tex) return;
    if (tex->_iosRotation != 0u) {
        [self _nmv2MarkRotationWriteTarget:tex];
        return;
    }
    NMV2Texture *canon = tex;
    while (canon->_parentTexture) canon = canon->_parentTexture;
    if (!canon->_iosurface || !canon->_desc) return;
    NMV2DeviceState *st = nm_v2_state(_device);
    if (!st || !st->_hasAnyRotationBacking.load(std::memory_order_acquire)) return;
    const uint32_t surfId = IOSurfaceGetID(canon->_iosurface);
    const uint64_t bKey = nm_v2_rot_backing_key(
        surfId, canon->_iosurface,
        (uint32_t)canon->_desc.width, (uint32_t)canon->_desc.height,
        canon->_iosurfacePlane);
    [st _bumpExistingRotationBackingForKey:bKey];
}
- (void)_nmv2InvalidateRotationShadowAfterDirectPhysWrite:(NMV2Texture *)tex {
    if (!tex || tex->_iosRotation == 0u) return;
    NMV2Texture *canon = tex;
    while (canon->_parentTexture) canon = canon->_parentTexture;
    canon->_rotShadowDirty = NO;
    if (_rotDirtyTextures && _rotDirtyTextures.count > 0) {
        [_rotDirtyTextures removeObject:canon];
    }
    canon->_rotReadSyncEncodedValid = NO;
    canon->_rotSeedValid = NO;
    canon->_rotLocalWriteGen = canon->_rotCompletedGen;
    NMV2RotationBackingState *bs = canon->_rotBacking;
    if (bs) {
        os_unfair_lock_lock(&bs->_lock);
        uint64_t nextGen = bs->_writeGen;
        if (bs->_encodedGen > nextGen) nextGen = bs->_encodedGen;
        if (bs->_completedGen > nextGen) nextGen = bs->_completedGen;
        nextGen += 1ULL;
        bs->_writeGen = nextGen;
        bs->_encodedGen = nextGen;
        bs->_completedGen = nextGen;
        os_unfair_lock_unlock(&bs->_lock);
    }
}""",
        "Fix 5/6: implement _nmv2MarkTextureWritten: and _nmv2InvalidateRotationShadowAfterDirectPhysWrite:",
    )

    # 10. Carried-forward S36f Fix: align async rotated retire guard with sync path.
    rep_once(
        MM,
        """            if (self->_rotReadSyncRecs && self->_rotReadSyncRecs.count > 0) {
                [self _nmv2FinalizeRotatedWritesAfterRetire:(asyncFinalRc == NM_V2_OK && tailCommitOk && asyncAllRetired)
                                                      fence:submittedFence];
            }""",
        """            if (self->_hasRotatedWrite ||
                (self->_rotFlushedRecords && self->_rotFlushedRecords.count > 0) ||
                (self->_rotDirtyTextures && self->_rotDirtyTextures.count > 0) ||
                (self->_rotReadSyncRecs && self->_rotReadSyncRecs.count > 0)) {
                [self _nmv2FinalizeRotatedWritesAfterRetire:(asyncFinalRc == NM_V2_OK && tailCommitOk && asyncAllRetired)
                                                      fence:submittedFence];
            }""",
        "S36f Fix: align async rotated retire guard with sync path",
    )

    # 11. Fix 4b: 3D depthPlane subTex propagates _rotAllocId.
    rep_once(
        MM,
        """            subTex->_iosRotation = tex->_iosRotation;
            subTex->_rotBacking = tex->_rotBacking;
            subTex->_rotPhysRes = tex->_rotPhysRes;""",
        """            subTex->_iosRotation = tex->_iosRotation;
            subTex->_rotBacking = tex->_rotBacking;
            subTex->_rotAllocId = tex->_rotAllocId;
            subTex->_rotPhysRes = tex->_rotPhysRes;""",
        "Fix 4b: 3D subTex propagates _rotAllocId",
    )

    # 12. Fix 5c: renderCommandEncoderWithDescriptor: mark BOTH rotated and r=0 IOSurface writes.
    rep_once(
        MM,
        """    for (NSUInteger i = 0; i < 8; ++i) {
        NMV2Texture *ct = colorTextures[i];
        if (ct && ct->_iosRotation != 0u && ct->_rotPhysRes.token_id != 0 &&
            rp.colors[i].store_action != NM_STORE_ACTION_DONT_CARE) {
            [self _nmv2MarkRotationWriteTarget:ct];
        }
        NMV2Texture *rt = resolveTextures[i];
        if (rt && (resolveMask & (1u << (uint32_t)i)) != 0u &&
            rt->_iosRotation != 0u && rt->_rotPhysRes.token_id != 0) {
            [self _nmv2MarkRotationWriteTarget:rt];
        }
    }""",
        """    for (NSUInteger i = 0; i < 8; ++i) {
        NMV2Texture *ct = colorTextures[i];
        if (ct && rp.colors[i].store_action != NM_STORE_ACTION_DONT_CARE &&
            ((ct->_iosRotation != 0u && ct->_rotPhysRes.token_id != 0) || ct->_iosurface != nullptr)) {
            [self _nmv2MarkTextureWritten:ct];
        }
        NMV2Texture *rt = resolveTextures[i];
        if (rt && (resolveMask & (1u << (uint32_t)i)) != 0u &&
            ((rt->_iosRotation != 0u && rt->_rotPhysRes.token_id != 0) || rt->_iosurface != nullptr)) {
            [self _nmv2MarkTextureWritten:rt];
        }
    }""",
        "Fix 5c: renderCommandEncoderWithDescriptor: notifies _nmv2MarkTextureWritten: for r=0 & rotated",
    )

    # 13. Fix 5d + Fix 6: copyFromTexture: physical backing alignment (full GPU A2D + sub-rect) & write hooks.
    rep_once(
        MM,
        """    _cmdBuf->_hasGpuCommands = YES;
    if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
    return YES;
}""",
        """    _cmdBuf->_hasGpuCommands = YES;
    if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
    return YES;
}""",
        "Fix 5d (staged tiled copyFromTexture): _nmv2MarkTextureWritten:",
    )

    rep_once(
        MM,
        """            _cmdBuf->_hasGpuCommands = YES;
            if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
            return;
        }
    }

    const BOOL fastFmtCompatible =
        (sFmtFast == dFmtFast) ||
        (nm_v2_block_width(sFmtFast) == 1u && nm_v2_block_width(dFmtFast) == 1u &&
         nm_v2_block_size_bytes(sFmtFast) != 0u &&
         nm_v2_block_size_bytes(sFmtFast) == nm_v2_block_size_bytes(dFmtFast));
    if (isFullLevel0Slice0 && fastFmtCompatible && !d->_gpuReadOnly && !s->_parentTexture && !d->_parentTexture) {""",
        """            _cmdBuf->_hasGpuCommands = YES;
            if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
            return;
        }
    }

    const BOOL fastFmtCompatible =
        (sFmtFast == dFmtFast) ||
        (nm_v2_block_width(sFmtFast) == 1u && nm_v2_block_width(dFmtFast) == 1u &&
         nm_v2_block_size_bytes(sFmtFast) != 0u &&
         nm_v2_block_size_bytes(sFmtFast) == nm_v2_block_size_bytes(dFmtFast));

    // W51-S36k Fix 6: Apple AGX / QuartzCore `copyFromTexture:` operates in physical IOSurface
    // coordinates on rotated textures (`qc_copy_surface.asm`). When a full-surface copy matches
    // physical dimensions (`_rotPhysW x _rotPhysH`), copy directly between physical BOs with 0
    // rotation, pre-flushing any dirty source shadow and invalidating destination logical shadow.
    const BOOL sUsesPhys =
        (s->_iosRotation != 0u && s->_rotPhysRes.token_id != 0 &&
         s->_rotPhysW > 0u && s->_rotPhysH > 0u && s->_rotPhysBpr > 0u &&
         s->_baseMipLevel == 0u && s->_baseArrayLayer == 0u && s->_plane1Res.token_id == 0);
    const BOOL dUsesPhys =
        (d->_iosRotation != 0u && d->_rotPhysRes.token_id != 0 &&
         d->_rotPhysW > 0u && d->_rotPhysH > 0u && d->_rotPhysBpr > 0u &&
         d->_baseMipLevel == 0u && d->_baseArrayLayer == 0u && d->_plane1Res.token_id == 0);
    const uint32_t sPhysW = sUsesPhys ? s->_rotPhysW : (uint32_t)s->_desc.width;
    const uint32_t sPhysH = sUsesPhys ? s->_rotPhysH : (uint32_t)s->_desc.height;
    const uint32_t dPhysW = dUsesPhys ? d->_rotPhysW : (uint32_t)d->_desc.width;
    const uint32_t dPhysH = dUsesPhys ? d->_rotPhysH : (uint32_t)d->_desc.height;
    const BOOL isFullPhysRotCopy =
        (sUsesPhys || dUsesPhys) &&
        sourceSlice == 0 && sourceLevel == 0 && destinationSlice == 0 && destinationLevel == 0 &&
        sourceOrigin.x == 0 && sourceOrigin.y == 0 && sourceOrigin.z == 0 &&
        destinationOrigin.x == 0 && destinationOrigin.y == 0 && destinationOrigin.z == 0 &&
        sourceSize.depth == 1 &&
        sourceSize.width == sPhysW && sourceSize.height == sPhysH &&
        sourceSize.width == dPhysW && sourceSize.height == dPhysH &&
        fastFmtCompatible && !isMsaaOrDsCopy && !d->_gpuReadOnly &&
        (sUsesPhys || !s->_parentTexture) && (dUsesPhys || !d->_parentTexture);
    if (isFullPhysRotCopy) {
        const NmV2ResourceInfo sPhysRes = sUsesPhys ? s->_rotPhysRes : s->_res;
        const NmV2ResourceInfo dPhysRes = dUsesPhys ? d->_rotPhysRes : d->_res;
        std::vector<NMV2CmdPhysAccess> acc;
        nm_v2_append_texture_accesses(acc, s, NO);
        if (dUsesPhys) {
            if (d->_iosurfaceShadowRoot) {
                acc.push_back(NMV2CmdPhysAccess{
                    d->_iosurfaceShadowRoot, d->_iosurfaceShadowRoot->_physRange, NmV2ResourceInfo{}, YES});
            } else {
                NMV2PhysRange dPrPhys{};
                if (nm_v2_texture_effective_phys_range(d, &dPrPhys)) {
                    acc.push_back(NMV2CmdPhysAccess{nil, dPrPhys, d->_rotPhysRes, YES});
                }
            }
        } else {
            nm_v2_append_texture_accesses(acc, d, YES);
        }
        if (![_cmdBuf _recordCommandAccesses:acc allowSplit:YES outDidSplit:nullptr]) return;
        if (sUsesPhys) {
            NMV2Texture *canonS = s;
            while (canonS->_parentTexture) canonS = canonS->_parentTexture;
            if (canonS->_rotShadowDirty) {
                [_cmdBuf _nmv2FlushRotationDirtyTextures];
            }
        }
        [_cmdBuf->_retainedObjects addObject:s];
        [_cmdBuf->_retainedObjects addObject:d];
        const int32_t crc = nm_v2_batch_blit_copy_texture(
            _cmdBuf->_batch, sPhysRes.token_id, sPhysRes.token_generation,
            sPhysRes.token_kind, sPhysRes.token_flags,
            dPhysRes.token_id, dPhysRes.token_generation,
            dPhysRes.token_kind, dPhysRes.token_flags,
            (uint32_t)sourceSize.width, (uint32_t)sourceSize.height);
        if (crc != NM_V2_OK) {
            NMV2_LOCK(_cmdBuf) {
                _cmdBuf->_error = nm_make_error(crc, @"nm_v2_batch_blit_copy_texture (rot phys) failed");
            }
            return;
        }
        _cmdBuf->_hasGpuCommands = YES;
        if (dUsesPhys) {
            [_cmdBuf _nmv2InvalidateRotationShadowAfterDirectPhysWrite:d];
        } else if (d->_iosurface != nullptr) {
            [_cmdBuf _nmv2MarkTextureWritten:d];
        }
        return;
    }

    if (isFullLevel0Slice0 && fastFmtCompatible && !d->_gpuReadOnly && !s->_parentTexture && !d->_parentTexture) {""",
        "Fix 6a: add isFullPhysRotCopy fast path in copyFromTexture:",
    )

    rep_once(
        MM,
        """        _cmdBuf->_hasGpuCommands = YES;
        if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
        return;
    }

    // Phase 5 `import ro` safety:""",
        """        _cmdBuf->_hasGpuCommands = YES;
        if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
        return;
    }

    // Phase 5 `import ro` safety:""",
        "Fix 5d (isFullLevel0Slice0 copyFromTexture): _nmv2MarkTextureWritten:",
    )

    rep_once(
        MM,
        """            [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
            return YES;
        }];
        if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
        return;
    }""",
        """            [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
            return YES;
        }];
        if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
        return;
    }""",
        "Fix 5d (gpuReadOnly deferred copyFromTexture): _nmv2MarkTextureWritten:",
    )

    rep_once(
        MM,
        """                    if (rc2 == NM_V2_OK) {
                        _cmdBuf->_hasGpuCommands = YES;
                        if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
                        return;
                    }""",
        """                    if (rc2 == NM_V2_OK) {
                        _cmdBuf->_hasGpuCommands = YES;
                        if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
                        return;
                    }""",
        "Fix 5d (D32FS8 copyFromTexture): _nmv2MarkTextureWritten:",
    )

    # Fix 6b: linear sub-rect copyFromTexture: physical backing alignment for rotated IOSurfaces.
    rep_once(
        MM,
        """    uint64_t srcBase = 0, dstBase = 0;
    NSUInteger srcPitch = 0, sw = 0, sh = 0, dstPitch = 0, dw = 0, dh = 0;
    if (![s _resolveMipLevel:sourceLevel slice:sourceSlice outOffset:&srcBase outPitch:&srcPitch
                    outWidth:&sw outHeight:&sh] ||
        ![d _resolveMipLevel:destinationLevel slice:destinationSlice outOffset:&dstBase outPitch:&dstPitch
                    outWidth:&dw outHeight:&dh]) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture mip level or slice out of range");
        }
        return;
    }
    const NSUInteger sd = (s->_desc && s->_desc.textureType == MTLTextureType3D)
        ? ((s->_desc.depth >> sourceLevel) ? (s->_desc.depth >> sourceLevel) : 1) : 1;
    const NSUInteger dd = (d->_desc && d->_desc.textureType == MTLTextureType3D)
        ? ((d->_desc.depth >> destinationLevel) ? (d->_desc.depth >> destinationLevel) : 1) : 1;
    if (sourceOrigin.x > sw || sourceSize.width > sw - sourceOrigin.x ||
        sourceOrigin.y > sh || sourceSize.height > sh - sourceOrigin.y ||
        sourceOrigin.z > sd || sourceSize.depth > sd - sourceOrigin.z ||
        destinationOrigin.x > dw || sourceSize.width > dw - destinationOrigin.x ||
        destinationOrigin.y > dh || sourceSize.height > dh - destinationOrigin.y ||
        destinationOrigin.z > dd || sourceSize.depth > dd - destinationOrigin.z) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture source or destination region out of bounds");
        }
        return;
    }
    const uint16_t sFmt = s->_nmPixelFormat ? s->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)s->_desc.pixelFormat);
    const uint16_t dFmt = d->_nmPixelFormat ? d->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)d->_desc.pixelFormat);
    const uint32_t bw = nm_v2_block_width(sFmt);
    const uint32_t bh = nm_v2_block_height(sFmt);
    const uint32_t bpp = nm_v2_block_size_bytes(sFmt);
    if (bpp == 0 || bpp != nm_v2_block_size_bytes(dFmt) ||
        nm_v2_is_bc_format(sFmt) != nm_v2_is_bc_format(dFmt)) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"copyFromTexture mismatched or unsupported pixelFormat");
        }
        return;
    }
    if ((bw > 1u && ((sourceOrigin.x % bw) != 0u || (destinationOrigin.x % bw) != 0u)) ||
        (bh > 1u && ((sourceOrigin.y % bh) != 0u || (destinationOrigin.y % bh) != 0u))) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture BC origin must be 4x4 aligned");
        }
        return;
    }
    if (!s->_res.cpu_ptr || !d->_res.cpu_ptr) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"sub-rect linear copyFromTexture requires CPU-mapped textures");
        }
        return;
    }
    const uint64_t copyBx = ((uint64_t)sourceSize.width + (uint64_t)bw - 1ULL) / (uint64_t)bw;
    const uint64_t copyBy = ((uint64_t)sourceSize.height + (uint64_t)bh - 1ULL) / (uint64_t)bh;
    const uint64_t rowBytes = copyBx * (uint64_t)bpp;
    const uint64_t srcSliceStride = [s _sliceStrideForMipLevel:sourceLevel pitch:srcPitch height:sh];
    const uint64_t dstSliceStride = [d _sliceStrideForMipLevel:destinationLevel pitch:dstPitch height:dh];
    [_cmdBuf->_retainedObjects addObject:s];
    [_cmdBuf->_retainedObjects addObject:d];
    NMV2PhysRange sPr{}, dPr{};
    const BOOL hasSPr = nm_v2_texture_effective_phys_range(s, &sPr);
    const BOOL hasDPr = nm_v2_texture_effective_phys_range(d, &dPr);
    NSMutableArray<NMV2IoSurfaceShadowRoot *> *readShadows =
        nm_v2_collect_cpu_blit_shadow_roots_one(s);
    NSMutableArray<NMV2IoSurfaceShadowRoot *> *writeShadows =
        nm_v2_collect_cpu_blit_shadow_roots_one(d);
    if (s->_iosRotation != 0u) [_cmdBuf _nmv2EnsureRotationReadSync:s];
    if (d->_iosRotation != 0u && isPartialDstRot) [_cmdBuf _nmv2EnsureRotationReadSync:d];
    const BOOL deferredCpuOk = [_cmdBuf _appendDeferredCpuBlitToRootToken:nm_v2_texture_root_token(d)
                                   iosurfaceId:(d->_iosurface ? IOSurfaceGetID(d->_iosurface) : 0u)
                                  srcPhysRange:(hasSPr ? &sPr : nullptr)
                                  dstPhysRange:(hasDPr ? &dPr : nullptr)
                               readShadowRoots:readShadows
                              writeShadowRoots:writeShadows
                                         block:^BOOL(NMV2DeviceState *st, uint64_t selfLeaseId, NSError **outErr) {
        if (!st || !st->_dev) {
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"deferred copyFromTexture unavailable");
            return NO;
        }
        NMV2IoSurfaceShadowRoot *sSr = (s->_iosRotation == 0u) ? s->_iosurfaceShadowRoot : nil;
        NMV2IoSurfaceShadowRoot *dSr = (d->_iosRotation == 0u) ? d->_iosurfaceShadowRoot : nil;
        if ((!sSr && !s->_res.cpu_ptr) || (!dSr && !d->_res.cpu_ptr)) {
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"deferred copyFromTexture cpu_ptr unavailable");
            return NO;
        }
        std::vector<NMV2PhysRange> allRanges;
        std::vector<NMV2PhysRange> dstRanges;
        std::vector<NmV2ResourceInfo> prepTokens;
        std::vector<NmV2ResourceInfo> dstTokens;
        if (sSr) {
            allRanges.push_back(sSr->_physRange);
        } else {
            if (hasSPr) allRanges.push_back(sPr);
            if (s->_res.token_id != 0) prepTokens.push_back(s->_res);
        }
        if (dSr) {
            allRanges.push_back(dSr->_physRange);
            dstRanges.push_back(dSr->_physRange);
        } else {
            if (hasDPr) {
                allRanges.push_back(dPr);
                dstRanges.push_back(dPr);
            }
            if (d->_res.token_id != 0) {
                prepTokens.push_back(d->_res);
                dstTokens.push_back(d->_res);
            }
        }
        NMV2DirectRootCpuScope cpuScope{};
        const int32_t prepRc = [st _beginDirectCpuCacheScopeForRanges:allRanges
                                                          extraTokens:prepTokens
                                                          skipLeaseId:selfLeaseId
                                                           isCpuWrite:YES
                                                     doPrepareCpuRead:YES
                                                             outScope:&cpuScope
                                                          outHasAlias:nullptr];
        if (prepRc != NM_V2_OK) {
            if (outErr) *outErr = nm_make_error(prepRc, @"prepare_cpu_read failed on copyFromTexture");
            return NO;
        }
        IOSurfaceRef sSurf = sSr ? sSr->_iosurface : [s _effectiveIoSurface];
        IOSurfaceRef dSurf = dSr ? dSr->_iosurface : [d _effectiveIoSurface];
        NMV2IoSurfaceLockPair lockPair{};
        if (!nm_v2_lock_iosurface_pair(sSurf, dSurf, &lockPair)) {
            [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"IOSurfaceLock failed on copyFromTexture");
            return NO;
        }
        const uint8_t *sp = nullptr;
        uint64_t sLimit = 0ULL;
        uint64_t sEffBase = srcBase;
        NSUInteger sEffPitch = srcPitch;
        uint64_t sEffSliceStride = srcSliceStride;
        if (sSr) {
            void *sb = IOSurfaceGetBaseAddress(sSurf);
            const size_t sa = IOSurfaceGetAllocSize(sSurf);
            if (!sb || sSr->_physRange.relOffset > (uint64_t)sa ||
                sSr->_physRange.byteExtent > (uint64_t)sa - sSr->_physRange.relOffset) {
                nm_v2_unlock_iosurface_pair(lockPair);
                [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"shadowed IOSurface source bounds invalid");
                return NO;
            }
            sp = (const uint8_t *)sb + sSr->_physRange.relOffset;
            sLimit = sSr->_physRange.byteExtent;
            sEffBase = 0ULL;
            sEffPitch = sSr->_origBpr;
            sEffSliceStride = (uint64_t)sSr->_origBpr * (uint64_t)sSr->_planeHeight;
        } else {
            sp = (const uint8_t *)s->_res.cpu_ptr;
            sLimit = s->_res.size_bytes;
        }
        uint8_t *dp = nullptr;
        uint64_t dLimit = 0ULL;
        uint64_t dEffBase = dstBase;
        NSUInteger dEffPitch = dstPitch;
        uint64_t dEffSliceStride = dstSliceStride;
        if (dSr) {
            void *db = IOSurfaceGetBaseAddress(dSurf);
            const size_t da = IOSurfaceGetAllocSize(dSurf);
            if (!db || dSr->_physRange.relOffset > (uint64_t)da ||
                dSr->_physRange.byteExtent > (uint64_t)da - dSr->_physRange.relOffset) {
                nm_v2_unlock_iosurface_pair(lockPair);
                [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"shadowed IOSurface destination bounds invalid");
                return NO;
            }
            dp = (uint8_t *)db + dSr->_physRange.relOffset;
            dLimit = dSr->_physRange.byteExtent;
            dEffBase = 0ULL;
            dEffPitch = dSr->_origBpr;
            dEffSliceStride = (uint64_t)dSr->_origBpr * (uint64_t)dSr->_planeHeight;
        } else {
            dp = (uint8_t *)d->_res.cpu_ptr;
            dLimit = d->_res.size_bytes;
        }
        // #510 P1 #10 / P2 #18 / F8: Exception-safe row copy using verified physical identity
        // (IOSurfaceID + vm_object_id) and forced bounce copy on unverified host provenance.
        const uint64_t sStartOff = sEffBase + (uint64_t)sourceOrigin.z * sEffSliceStride +
            (uint64_t)(sourceOrigin.y / bh) * (uint64_t)sEffPitch + (uint64_t)(sourceOrigin.x / bw) * (uint64_t)bpp;
        const uint64_t dStartOff = dEffBase + (uint64_t)destinationOrigin.z * dEffSliceStride +
            (uint64_t)(destinationOrigin.y / bh) * (uint64_t)dEffPitch + (uint64_t)(destinationOrigin.x / bw) * (uint64_t)bpp;
        const NMV2PhysRange effSPr = sSr ? sSr->_physRange : sPr;
        const NMV2PhysRange effDPr = dSr ? dSr->_physRange : dPr;
        BOOL samePhysSurf = NO;
        BOOL forceBounce = NO;
        uint64_t sPhysStart = 0ULL, dPhysStart = 0ULL;
        nm_v2_resolve_copy_phys_backing(
            lockPair.samePhysicalSurface, (sSr != nil || hasSPr), effSPr, sStartOff,
            (dSr != nil || hasDPr), effDPr, dStartOff,
            &samePhysSurf, &sPhysStart, &dPhysStart, &forceBounce);
        const BOOL copyOk = nm_v2_copy_2d_rows_safe(
            dp, dLimit, dStartOff, (uint64_t)dEffPitch, dEffSliceStride, dPhysStart,
            sp, sLimit, sStartOff, (uint64_t)sEffPitch, sEffSliceStride, sPhysStart,
            samePhysSurf, (size_t)rowBytes, (size_t)copyBy, (size_t)sourceSize.depth,
            forceBounce);
        nm_v2_unlock_iosurface_pair(lockPair);
        if (!copyOk) {
            [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"copyFromTexture row copy failed or out of bounds");
            return NO;
        }
        if (dSr) {
            [st->_shadowCond lock];
            dSr->_shadowHasValidData = NO;
            dSr->_directNeedsCpuClean = YES;
            [st->_shadowCond unlock];
        } else if (hasDPr) {
            [st _invalidateShadowRootsOverlappingRange:dPr];
        }
        [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
        return YES;
    }];
    if (deferredCpuOk && d->_iosRotation != 0u) {
        [_cmdBuf _nmv2MarkRotationWriteTarget:d];
    }""",
        """    uint64_t srcBase = 0, dstBase = 0;
    NSUInteger srcPitch = 0, sw = 0, sh = 0, dstPitch = 0, dw = 0, dh = 0;
    if (![s _resolveMipLevel:sourceLevel slice:sourceSlice outOffset:&srcBase outPitch:&srcPitch
                    outWidth:&sw outHeight:&sh] ||
        ![d _resolveMipLevel:destinationLevel slice:destinationSlice outOffset:&dstBase outPitch:&dstPitch
                    outWidth:&dw outHeight:&dh]) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture mip level or slice out of range");
        }
        return;
    }
    const NSUInteger sd = (s->_desc && s->_desc.textureType == MTLTextureType3D)
        ? ((s->_desc.depth >> sourceLevel) ? (s->_desc.depth >> sourceLevel) : 1) : 1;
    const NSUInteger dd = (d->_desc && d->_desc.textureType == MTLTextureType3D)
        ? ((d->_desc.depth >> destinationLevel) ? (d->_desc.depth >> destinationLevel) : 1) : 1;
    // W51-S36k Fix 6b: Sub-rect copies involving rotated IOSurfaces use physical coordinates
    // when the rect fits physical backing bounds (`qc_copy_surface.asm` damage-rect copies).
    const BOOL subRectFitsPhys =
        (sUsesPhys || dUsesPhys) &&
        sourceLevel == 0 && sourceSlice == 0 && destinationLevel == 0 && destinationSlice == 0 &&
        sourceOrigin.z == 0 && destinationOrigin.z == 0 && sourceSize.depth == 1 &&
        sourceOrigin.x <= sPhysW && sourceSize.width <= sPhysW - sourceOrigin.x &&
        sourceOrigin.y <= sPhysH && sourceSize.height <= sPhysH - sourceOrigin.y &&
        destinationOrigin.x <= dPhysW && sourceSize.width <= dPhysW - destinationOrigin.x &&
        destinationOrigin.y <= dPhysH && sourceSize.height <= dPhysH - destinationOrigin.y;
    const BOOL sSubPhys = subRectFitsPhys && sUsesPhys;
    const BOOL dSubPhys = subRectFitsPhys && dUsesPhys;
    if (sSubPhys) {
        sw = sPhysW;
        sh = sPhysH;
        srcPitch = s->_rotPhysBpr;
        srcBase = 0ULL;
    }
    if (dSubPhys) {
        dw = dPhysW;
        dh = dPhysH;
        dstPitch = d->_rotPhysBpr;
        dstBase = 0ULL;
    }
    if (sourceOrigin.x > sw || sourceSize.width > sw - sourceOrigin.x ||
        sourceOrigin.y > sh || sourceSize.height > sh - sourceOrigin.y ||
        sourceOrigin.z > sd || sourceSize.depth > sd - sourceOrigin.z ||
        destinationOrigin.x > dw || sourceSize.width > dw - destinationOrigin.x ||
        destinationOrigin.y > dh || sourceSize.height > dh - destinationOrigin.y ||
        destinationOrigin.z > dd || sourceSize.depth > dd - destinationOrigin.z) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture source or destination region out of bounds");
        }
        return;
    }
    const uint16_t sFmt = s->_nmPixelFormat ? s->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)s->_desc.pixelFormat);
    const uint16_t dFmt = d->_nmPixelFormat ? d->_nmPixelFormat : nm_v2_map_mtl_pixel_format((uint64_t)d->_desc.pixelFormat);
    const uint32_t bw = nm_v2_block_width(sFmt);
    const uint32_t bh = nm_v2_block_height(sFmt);
    const uint32_t bpp = nm_v2_block_size_bytes(sFmt);
    if (bpp == 0 || bpp != nm_v2_block_size_bytes(dFmt) ||
        nm_v2_is_bc_format(sFmt) != nm_v2_is_bc_format(dFmt)) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"copyFromTexture mismatched or unsupported pixelFormat");
        }
        return;
    }
    if ((bw > 1u && ((sourceOrigin.x % bw) != 0u || (destinationOrigin.x % bw) != 0u)) ||
        (bh > 1u && ((sourceOrigin.y % bh) != 0u || (destinationOrigin.y % bh) != 0u))) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_INVALID_ARG, @"copyFromTexture BC origin must be 4x4 aligned");
        }
        return;
    }
    const BOOL sHasCpuBacking = sSubPhys ? (s->_iosurfaceShadowRoot != nil || s->_rotPhysRes.cpu_ptr != nullptr)
                                         : (s->_res.cpu_ptr != nullptr);
    const BOOL dHasCpuBacking = dSubPhys ? (d->_iosurfaceShadowRoot != nil || d->_rotPhysRes.cpu_ptr != nullptr)
                                         : (d->_res.cpu_ptr != nullptr);
    if (!sHasCpuBacking || !dHasCpuBacking) {
        NMV2_LOCK(_cmdBuf) {
            _cmdBuf->_error = nm_make_error(NM_V2_ERR_UNSUPPORTED, @"sub-rect linear copyFromTexture requires CPU-mapped textures");
        }
        return;
    }
    const uint64_t copyBx = ((uint64_t)sourceSize.width + (uint64_t)bw - 1ULL) / (uint64_t)bw;
    const uint64_t copyBy = ((uint64_t)sourceSize.height + (uint64_t)bh - 1ULL) / (uint64_t)bh;
    const uint64_t rowBytes = copyBx * (uint64_t)bpp;
    const uint64_t srcSliceStride = sSubPhys ? ((uint64_t)srcPitch * (uint64_t)sh)
                                             : [s _sliceStrideForMipLevel:sourceLevel pitch:srcPitch height:sh];
    const uint64_t dstSliceStride = dSubPhys ? ((uint64_t)dstPitch * (uint64_t)dh)
                                             : [d _sliceStrideForMipLevel:destinationLevel pitch:dstPitch height:dh];
    [_cmdBuf->_retainedObjects addObject:s];
    [_cmdBuf->_retainedObjects addObject:d];
    NMV2PhysRange sPr{}, dPr{};
    const BOOL hasSPr = nm_v2_texture_effective_phys_range(s, &sPr);
    const BOOL hasDPr = nm_v2_texture_effective_phys_range(d, &dPr);
    NSMutableArray<NMV2IoSurfaceShadowRoot *> *readShadows =
        nm_v2_collect_cpu_blit_shadow_roots_one(s);
    NSMutableArray<NMV2IoSurfaceShadowRoot *> *writeShadows =
        nm_v2_collect_cpu_blit_shadow_roots_one(d);
    if (sSubPhys || dSubPhys) {
        BOOL needFlush = NO;
        if (sSubPhys) {
            NMV2Texture *canonS = s;
            while (canonS->_parentTexture) canonS = canonS->_parentTexture;
            if (canonS->_rotShadowDirty) needFlush = YES;
        }
        if (dSubPhys) {
            NMV2Texture *canonD = d;
            while (canonD->_parentTexture) canonD = canonD->_parentTexture;
            if (canonD->_rotShadowDirty) needFlush = YES;
        }
        if (needFlush) [_cmdBuf _nmv2FlushRotationDirtyTextures];
    }
    if (!sSubPhys && s->_iosRotation != 0u) [_cmdBuf _nmv2EnsureRotationReadSync:s];
    if (!dSubPhys && d->_iosRotation != 0u && isPartialDstRot) [_cmdBuf _nmv2EnsureRotationReadSync:d];
    const BOOL deferredCpuOk = [_cmdBuf _appendDeferredCpuBlitToRootToken:nm_v2_texture_root_token(d)
                                   iosurfaceId:(d->_iosurface ? IOSurfaceGetID(d->_iosurface) : 0u)
                                  srcPhysRange:(hasSPr ? &sPr : nullptr)
                                  dstPhysRange:(hasDPr ? &dPr : nullptr)
                               readShadowRoots:readShadows
                              writeShadowRoots:writeShadows
                                         block:^BOOL(NMV2DeviceState *st, uint64_t selfLeaseId, NSError **outErr) {
        if (!st || !st->_dev) {
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"deferred copyFromTexture unavailable");
            return NO;
        }
        NMV2IoSurfaceShadowRoot *sSr = (sSubPhys || s->_iosRotation == 0u) ? s->_iosurfaceShadowRoot : nil;
        NMV2IoSurfaceShadowRoot *dSr = (dSubPhys || d->_iosRotation == 0u) ? d->_iosurfaceShadowRoot : nil;
        const NmV2ResourceInfo sCpuRes = sSubPhys ? s->_rotPhysRes : s->_res;
        const NmV2ResourceInfo dCpuRes = dSubPhys ? d->_rotPhysRes : d->_res;
        if ((!sSr && !sCpuRes.cpu_ptr) || (!dSr && !dCpuRes.cpu_ptr)) {
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"deferred copyFromTexture cpu_ptr unavailable");
            return NO;
        }
        std::vector<NMV2PhysRange> allRanges;
        std::vector<NMV2PhysRange> dstRanges;
        std::vector<NmV2ResourceInfo> prepTokens;
        std::vector<NmV2ResourceInfo> dstTokens;
        if (sSr) {
            allRanges.push_back(sSr->_physRange);
        } else {
            if (hasSPr) allRanges.push_back(sPr);
            if (sCpuRes.token_id != 0) prepTokens.push_back(sCpuRes);
        }
        if (dSr) {
            allRanges.push_back(dSr->_physRange);
            dstRanges.push_back(dSr->_physRange);
        } else {
            if (hasDPr) {
                allRanges.push_back(dPr);
                dstRanges.push_back(dPr);
            }
            if (dCpuRes.token_id != 0) {
                prepTokens.push_back(dCpuRes);
                dstTokens.push_back(dCpuRes);
            }
        }
        NMV2DirectRootCpuScope cpuScope{};
        const int32_t prepRc = [st _beginDirectCpuCacheScopeForRanges:allRanges
                                                          extraTokens:prepTokens
                                                          skipLeaseId:selfLeaseId
                                                           isCpuWrite:YES
                                                     doPrepareCpuRead:YES
                                                             outScope:&cpuScope
                                                          outHasAlias:nullptr];
        if (prepRc != NM_V2_OK) {
            if (outErr) *outErr = nm_make_error(prepRc, @"prepare_cpu_read failed on copyFromTexture");
            return NO;
        }
        IOSurfaceRef sSurf = sSr ? sSr->_iosurface : [s _effectiveIoSurface];
        IOSurfaceRef dSurf = dSr ? dSr->_iosurface : [d _effectiveIoSurface];
        NMV2IoSurfaceLockPair lockPair{};
        if (!nm_v2_lock_iosurface_pair(sSurf, dSurf, &lockPair)) {
            [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"IOSurfaceLock failed on copyFromTexture");
            return NO;
        }
        const uint8_t *sp = nullptr;
        uint64_t sLimit = 0ULL;
        uint64_t sEffBase = srcBase;
        NSUInteger sEffPitch = srcPitch;
        uint64_t sEffSliceStride = srcSliceStride;
        if (sSr) {
            void *sb = IOSurfaceGetBaseAddress(sSurf);
            const size_t sa = IOSurfaceGetAllocSize(sSurf);
            if (!sb || sSr->_physRange.relOffset > (uint64_t)sa ||
                sSr->_physRange.byteExtent > (uint64_t)sa - sSr->_physRange.relOffset) {
                nm_v2_unlock_iosurface_pair(lockPair);
                [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"shadowed IOSurface source bounds invalid");
                return NO;
            }
            sp = (const uint8_t *)sb + sSr->_physRange.relOffset;
            sLimit = sSr->_physRange.byteExtent;
            sEffBase = 0ULL;
            sEffPitch = sSr->_origBpr;
            sEffSliceStride = (uint64_t)sSr->_origBpr * (uint64_t)sSr->_planeHeight;
        } else {
            sp = (const uint8_t *)sCpuRes.cpu_ptr;
            sLimit = sCpuRes.size_bytes;
        }
        uint8_t *dp = nullptr;
        uint64_t dLimit = 0ULL;
        uint64_t dEffBase = dstBase;
        NSUInteger dEffPitch = dstPitch;
        uint64_t dEffSliceStride = dstSliceStride;
        if (dSr) {
            void *db = IOSurfaceGetBaseAddress(dSurf);
            const size_t da = IOSurfaceGetAllocSize(dSurf);
            if (!db || dSr->_physRange.relOffset > (uint64_t)da ||
                dSr->_physRange.byteExtent > (uint64_t)da - dSr->_physRange.relOffset) {
                nm_v2_unlock_iosurface_pair(lockPair);
                [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"shadowed IOSurface destination bounds invalid");
                return NO;
            }
            dp = (uint8_t *)db + dSr->_physRange.relOffset;
            dLimit = dSr->_physRange.byteExtent;
            dEffBase = 0ULL;
            dEffPitch = dSr->_origBpr;
            dEffSliceStride = (uint64_t)dSr->_origBpr * (uint64_t)dSr->_planeHeight;
        } else {
            dp = (uint8_t *)dCpuRes.cpu_ptr;
            dLimit = dCpuRes.size_bytes;
        }
        // #510 P1 #10 / P2 #18 / F8: Exception-safe row copy using verified physical identity
        // (IOSurfaceID + vm_object_id) and forced bounce copy on unverified host provenance.
        const uint64_t sStartOff = sEffBase + (uint64_t)sourceOrigin.z * sEffSliceStride +
            (uint64_t)(sourceOrigin.y / bh) * (uint64_t)sEffPitch + (uint64_t)(sourceOrigin.x / bw) * (uint64_t)bpp;
        const uint64_t dStartOff = dEffBase + (uint64_t)destinationOrigin.z * dEffSliceStride +
            (uint64_t)(destinationOrigin.y / bh) * (uint64_t)dEffPitch + (uint64_t)(destinationOrigin.x / bw) * (uint64_t)bpp;
        const NMV2PhysRange effSPr = sSr ? sSr->_physRange : sPr;
        const NMV2PhysRange effDPr = dSr ? dSr->_physRange : dPr;
        BOOL samePhysSurf = NO;
        BOOL forceBounce = NO;
        uint64_t sPhysStart = 0ULL, dPhysStart = 0ULL;
        nm_v2_resolve_copy_phys_backing(
            lockPair.samePhysicalSurface, (sSr != nil || hasSPr), effSPr, sStartOff,
            (dSr != nil || hasDPr), effDPr, dStartOff,
            &samePhysSurf, &sPhysStart, &dPhysStart, &forceBounce);
        const BOOL copyOk = nm_v2_copy_2d_rows_safe(
            dp, dLimit, dStartOff, (uint64_t)dEffPitch, dEffSliceStride, dPhysStart,
            sp, sLimit, sStartOff, (uint64_t)sEffPitch, sEffSliceStride, sPhysStart,
            samePhysSurf, (size_t)rowBytes, (size_t)copyBy, (size_t)sourceSize.depth,
            forceBounce);
        nm_v2_unlock_iosurface_pair(lockPair);
        if (!copyOk) {
            [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
            if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"copyFromTexture row copy failed or out of bounds");
            return NO;
        }
        if (dSr) {
            [st->_shadowCond lock];
            dSr->_shadowHasValidData = NO;
            dSr->_directNeedsCpuClean = YES;
            [st->_shadowCond unlock];
        } else if (hasDPr) {
            [st _invalidateShadowRootsOverlappingRange:dPr];
        }
        [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
        return YES;
    }];
    if (deferredCpuOk) {
        if (dSubPhys) {
            [_cmdBuf _nmv2InvalidateRotationShadowAfterDirectPhysWrite:d];
        } else if (d->_iosRotation != 0u || d->_iosurface != nullptr) {
            [_cmdBuf _nmv2MarkTextureWritten:d];
        }
    }""",
        "Fix 6b: sub-rect linear copyFromTexture: physical backing alignment for rotated IOSurfaces",
    )

    # 14. Fix 5d: remaining copyFromBuffer:toTexture: write hooks.
    rep_once(
        MM,
        """        _cmdBuf->_hasGpuCommands = YES;
        if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
        return;
    }

    if (!s->_res.cpu_ptr) {""",
        """        _cmdBuf->_hasGpuCommands = YES;
        if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
        return;
    }

    if (!s->_res.cpu_ptr) {""",
        "Fix 5d (GPU copyFromBuffer:toTexture:): _nmv2MarkTextureWritten:",
    )
    rep_once(
        MM,
        """        if (deferredB2TOk && d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];""",
        """        if (deferredB2TOk && (d->_iosRotation != 0u || d->_iosurface != nullptr)) [_cmdBuf _nmv2MarkTextureWritten:d];""",
        "Fix 5d (deferred CPU copyFromBuffer:toTexture:): _nmv2MarkTextureWritten:",
    )
    rep_once(
        MM,
        """    _cmdBuf->_hasGpuCommands = YES;
    if (d->_iosRotation != 0u) [_cmdBuf _nmv2MarkRotationWriteTarget:d];
}
- (void)copyFromBuffer:(id<MTLBuffer>)sourceBuffer""",
        """    _cmdBuf->_hasGpuCommands = YES;
    if (d->_iosRotation != 0u || d->_iosurface != nullptr) [_cmdBuf _nmv2MarkTextureWritten:d];
}
- (void)copyFromBuffer:(id<MTLBuffer>)sourceBuffer""",
        "Fix 5d (staged copyFromBuffer:toTexture:): _nmv2MarkTextureWritten:",
    )

    # 15. Fix 3b: Compute _replayDeclaredResourcesToCurrentBatch & useResource:usage:.
    rep_once(
        MM,
        """    for (NMV2DeclaredResourceEntry *entry in _declaredResources) {
        if (!entry || !entry->_resource) continue;
        const uint32_t isWrite = (entry->_usage & MTLResourceUsageWrite) ? 1u : 0u;
        if ([entry->_resource isKindOfClass:[NMV2Buffer class]]) {
            NMV2Buffer *b = (NMV2Buffer *)entry->_resource;
            if (b->_res.token_id != 0) {
                nm_v2_batch_use_resource(_cmdBuf->_batch, b->_res.token_id, b->_res.token_generation,
                                         b->_res.token_kind, b->_res.token_flags, isWrite);
            }
        } else if ([entry->_resource isKindOfClass:[NMV2Texture class]]) {
            NMV2Texture *t = (NMV2Texture *)entry->_resource;
            if (t->_res.token_id != 0) {
                const int32_t rc = nm_v2_batch_use_resource(
                    _cmdBuf->_batch, t->_res.token_id, t->_res.token_generation,
                    t->_res.token_kind, t->_res.token_flags, isWrite);""",
        """    for (NMV2DeclaredResourceEntry *entry in _declaredResources) {
        if (!entry || !entry->_resource) continue;
        const BOOL isWriteBool = ((entry->_usage & MTLResourceUsageWrite) != 0) &&
            !nm_v2_resource_is_gpu_ro(entry->_resource);
        const uint32_t isWrite = isWriteBool ? 1u : 0u;
        if ([entry->_resource isKindOfClass:[NMV2Buffer class]]) {
            NMV2Buffer *b = (NMV2Buffer *)entry->_resource;
            if (b->_res.token_id != 0) {
                nm_v2_batch_use_resource(_cmdBuf->_batch, b->_res.token_id, b->_res.token_generation,
                                         b->_res.token_kind, b->_res.token_flags, isWrite);
            }
        } else if ([entry->_resource isKindOfClass:[NMV2Texture class]]) {
            NMV2Texture *t = (NMV2Texture *)entry->_resource;
            const NmV2ResourceInfo &useRes =
                nm_v2_tex_uses_rot_phys_for_read(t, isWriteBool) ? t->_rotPhysRes : t->_res;
            if (useRes.token_id != 0) {
                const int32_t rc = nm_v2_batch_use_resource(
                    _cmdBuf->_batch, useRes.token_id, useRes.token_generation,
                    useRes.token_kind, useRes.token_flags, isWrite);""",
        "Fix 3b: compute _replayDeclaredResourcesToCurrentBatch uses _rotPhysRes for read-only rotated tex",
    )

    rep_once(
        MM,
        """    } else if ([resource isKindOfClass:[NMV2Texture class]]) {
        NMV2Texture *t = (NMV2Texture *)resource;
        const int32_t rc = nm_v2_batch_use_resource(
            _cmdBuf->_batch, t->_res.token_id, t->_res.token_generation,
            t->_res.token_kind, t->_res.token_flags, isWrite);""",
        """    } else if ([resource isKindOfClass:[NMV2Texture class]]) {
        NMV2Texture *t = (NMV2Texture *)resource;
        const NmV2ResourceInfo &useRes =
            nm_v2_tex_uses_rot_phys_for_read(t, isWriteBool) ? t->_rotPhysRes : t->_res;
        const int32_t rc = nm_v2_batch_use_resource(
            _cmdBuf->_batch, useRes.token_id, useRes.token_generation,
            useRes.token_kind, useRes.token_flags, isWrite);""",
        "Fix 3c: compute useResource:usage: uses _rotPhysRes for read-only rotated tex",
    )

    # 16. Fix 2B: Compute _dispatchInternalWithGrid: & processCsTex + post-dispatch mark.
    rep_once(
        MM,
        """    {
        auto computeTexWritable = [&](__unsafe_unretained NMV2Texture *tex, uint32_t t) -> BOOL {
            if (!_pipeline->_hasBindingReflection) {
                return (tex->_desc.usage == MTLTextureUsageUnknown) ||
                       ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0);
            }
            return (t < 64u) ? ((_pipeline->_rwTexSlotMaskLo & (1ULL << t)) != 0ULL)
                             : ((_pipeline->_rwTexSlotMaskHi & (1ULL << (t - 64u))) != 0ULL);
        };
        _scratchPhysAcc.clear();
        uint64_t tmLo = _csTexMaskLo;
        while (tmLo != 0ULL) {
            const uint32_t t = (uint32_t)__builtin_ctzll(tmLo);
            tmLo &= (tmLo - 1ULL);
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (tex) nm_v2_append_texture_accesses(_scratchPhysAcc, tex, computeTexWritable(tex, t));
        }
        uint64_t tmHi = _csTexMaskHi;
        while (tmHi != 0ULL) {
            const uint32_t t = 64u + (uint32_t)__builtin_ctzll(tmHi);
            tmHi &= (tmHi - 1ULL);
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (tex) nm_v2_append_texture_accesses(_scratchPhysAcc, tex, computeTexWritable(tex, t));
        }
        uint32_t bmAcc = _csBufMask & _pipeline->_usedBufSlotMask;
        while (bmAcc != 0u) {
            const uint32_t slot = (uint32_t)__builtin_ctz(bmAcc);
            bmAcc &= (bmAcc - 1u);
            __unsafe_unretained NMV2Buffer *b = _boundBuffers[slot];
            if (!b || b->_res.token_id == 0 || b->_physRange.byteExtent == 0ULL) continue;
            const BOOL isUbo = (_pipeline->_uboSlotMask & (1u << slot)) != 0u;
            const BOOL bw = !isUbo &&
                (!_pipeline->_hasBindingReflection || ((_pipeline->_rwBufSlotMask & (1u << slot)) != 0u));
            const uint64_t subSz = _boundSizes[slot] ? _boundSizes[slot] : (b->_length - _boundOffsets[slot]);
            nm_v2_append_buffer_subrange_access(_scratchPhysAcc, b, _boundOffsets[slot], subSz, bw);
        }
        if (indirectBuf && indirectBuf->_physRange.byteExtent != 0ULL) {
            nm_v2_append_buffer_subrange_access(_scratchPhysAcc, indirectBuf, (uint64_t)indirectOffset, 12ULL, NO);
        }
        if (_declaredResources && _declaredResources.count > 0) {
            for (NMV2DeclaredResourceEntry *entry in _declaredResources) {
                if (!entry || !entry->_resource) continue;
                const BOOL dw = (entry->_usage & MTLResourceUsageWrite) != 0;
                if ([entry->_resource isKindOfClass:[NMV2Buffer class]]) {
                    NMV2Buffer *db = (NMV2Buffer *)entry->_resource;
                    if (db->_physRange.byteExtent != 0ULL) {
                        nm_v2_append_buffer_subrange_access(_scratchPhysAcc, db, 0ULL, (uint64_t)db->_length, dw);
                    }
                } else if ([entry->_resource isKindOfClass:[NMV2Texture class]]) {
                    NMV2Texture *dt = (NMV2Texture *)entry->_resource;
                    if (!dw && dt->_iosRotation != 0u && dt->_rotPhysRes.token_id != 0 && _cmdBuf) {
                        [_cmdBuf _nmv2EnsureRotationReadSync:dt]; // W51-S32 Fix P1 declaredResource read
                    }
                    nm_v2_append_texture_accesses(_scratchPhysAcc, dt, dw);
                }
            }
        }
        if (!_scratchPhysAcc.empty()) {
            BOOL didSplit = NO;
            if (![_cmdBuf _recordCommandAccesses:_scratchPhysAcc allowSplit:YES outDidSplit:&didSplit]) {
                return;
            }
            if (didSplit) {
                [self _resetComputeBatchStateOnSplit];
                [self _replayDeclaredResourcesToCurrentBatch];
            }
        }
    }""",
        """    {
        auto computeTexWritable = [&](__unsafe_unretained NMV2Texture *tex, uint32_t t) -> BOOL {
            const BOOL texRo = tex->_gpuReadOnly || tex->_isImmutableGpuRo;
            if (!_pipeline->_hasBindingReflection) {
                return !texRo && ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                                  ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0));
            }
            return (t < 64u) ? ((_pipeline->_rwTexSlotMaskLo & (1ULL << t)) != 0ULL)
                             : ((_pipeline->_rwTexSlotMaskHi & (1ULL << (t - 64u))) != 0ULL);
        };
        BOOL needFlushDirtyRotBeforeCs = NO;
        NSMutableArray<NMV2Texture *> *csWriteRotSyncTexs = nil;
        auto noteCsRotTex = [&](__unsafe_unretained NMV2Texture *tex, BOOL isW) {
            if (!tex || tex->_iosRotation == 0u || tex->_rotPhysRes.token_id == 0) return;
            if (nm_v2_tex_uses_rot_phys_for_read(tex, isW)) {
                NMV2Texture *canon = tex;
                while (canon->_parentTexture) canon = canon->_parentTexture;
                if (canon->_rotShadowDirty) {
                    needFlushDirtyRotBeforeCs = YES;
                }
            } else if (isW) {
                if (!csWriteRotSyncTexs) csWriteRotSyncTexs = [[NSMutableArray alloc] init];
                if (![csWriteRotSyncTexs containsObject:tex]) {
                    [csWriteRotSyncTexs addObject:tex];
                }
            }
        };
        _scratchPhysAcc.clear();
        uint64_t tmLo = _csTexMaskLo;
        while (tmLo != 0ULL) {
            const uint32_t t = (uint32_t)__builtin_ctzll(tmLo);
            tmLo &= (tmLo - 1ULL);
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (tex) {
                const BOOL isW = computeTexWritable(tex, t);
                noteCsRotTex(tex, isW);
                nm_v2_append_texture_accesses(_scratchPhysAcc, tex, isW);
            }
        }
        uint64_t tmHi = _csTexMaskHi;
        while (tmHi != 0ULL) {
            const uint32_t t = 64u + (uint32_t)__builtin_ctzll(tmHi);
            tmHi &= (tmHi - 1ULL);
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (tex) {
                const BOOL isW = computeTexWritable(tex, t);
                noteCsRotTex(tex, isW);
                nm_v2_append_texture_accesses(_scratchPhysAcc, tex, isW);
            }
        }
        uint32_t bmAcc = _csBufMask & _pipeline->_usedBufSlotMask;
        while (bmAcc != 0u) {
            const uint32_t slot = (uint32_t)__builtin_ctz(bmAcc);
            bmAcc &= (bmAcc - 1u);
            __unsafe_unretained NMV2Buffer *b = _boundBuffers[slot];
            if (!b || b->_res.token_id == 0 || b->_physRange.byteExtent == 0ULL) continue;
            const BOOL isUbo = (_pipeline->_uboSlotMask & (1u << slot)) != 0u;
            const BOOL bw = !isUbo &&
                (!_pipeline->_hasBindingReflection || ((_pipeline->_rwBufSlotMask & (1u << slot)) != 0u));
            const uint64_t subSz = _boundSizes[slot] ? _boundSizes[slot] : (b->_length - _boundOffsets[slot]);
            nm_v2_append_buffer_subrange_access(_scratchPhysAcc, b, _boundOffsets[slot], subSz, bw);
        }
        if (indirectBuf && indirectBuf->_physRange.byteExtent != 0ULL) {
            nm_v2_append_buffer_subrange_access(_scratchPhysAcc, indirectBuf, (uint64_t)indirectOffset, 12ULL, NO);
        }
        if (_declaredResources && _declaredResources.count > 0) {
            for (NMV2DeclaredResourceEntry *entry in _declaredResources) {
                if (!entry || !entry->_resource) continue;
                const BOOL dw = ((entry->_usage & MTLResourceUsageWrite) != 0) &&
                    !nm_v2_resource_is_gpu_ro(entry->_resource);
                if ([entry->_resource isKindOfClass:[NMV2Buffer class]]) {
                    NMV2Buffer *db = (NMV2Buffer *)entry->_resource;
                    if (db->_physRange.byteExtent != 0ULL) {
                        nm_v2_append_buffer_subrange_access(_scratchPhysAcc, db, 0ULL, (uint64_t)db->_length, dw);
                    }
                } else if ([entry->_resource isKindOfClass:[NMV2Texture class]]) {
                    NMV2Texture *dt = (NMV2Texture *)entry->_resource;
                    noteCsRotTex(dt, dw);
                    nm_v2_append_texture_accesses(_scratchPhysAcc, dt, dw);
                }
            }
        }
        if (!_scratchPhysAcc.empty()) {
            BOOL didSplit = NO;
            if (![_cmdBuf _recordCommandAccesses:_scratchPhysAcc allowSplit:YES outDidSplit:&didSplit]) {
                return;
            }
            if (didSplit) {
                [self _resetComputeBatchStateOnSplit];
                [self _replayDeclaredResourcesToCurrentBatch];
            }
        }
        if (needFlushDirtyRotBeforeCs && _cmdBuf) {
            [_cmdBuf _nmv2FlushRotationDirtyTextures];
        }
        if (csWriteRotSyncTexs && _cmdBuf) {
            for (NMV2Texture *wt in csWriteRotSyncTexs) {
                [_cmdBuf _nmv2EnsureRotationReadSync:wt];
            }
        }
    }""",
        "Fix 2B (pre-dispatch): flush dirty rotated shadow before CS read & sync only writable CS rot texs",
    )

    rep_once(
        MM,
        """        auto processCsTex = [&](uint32_t t) -> BOOL {
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (!tex) return YES;
            if (tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0 && _cmdBuf) {
                [_cmdBuf _nmv2EnsureRotationReadSync:tex]; // W51-S20-CSREAD
            }
            anyBoundTex = YES;
            if (![tex _packA740Descriptor:slotPtr(NM_A740_SLOT_TEXTURE_BASE + t)]) {
                nm_v2_oslog_err("cs.packTexDesc FAIL slot=%u fmt=%u mtlFmt=%lu type=%lu %lux%lu stride=%lu va=0x%llx lay=%u",
                                t, (unsigned)tex->_nmPixelFormat, (unsigned long)tex->_desc.pixelFormat,
                                (unsigned long)tex->_desc.textureType,
                                (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                (unsigned long)tex->_bytesPerRow, (unsigned long long)tex->_res.gpu_va,
                                (unsigned)tex->_layout);
                if (tex->_iosurfaceShadowRoot || tex->_plane1ShadowRoot) {
                    NMV2_LOCK(_cmdBuf) {
                        _cmdBuf->_error = nm_make_error(
                            NM_V2_ERR_INVALID_ARG,
                            [NSString stringWithFormat:@"compute shadowed texture slot %u descriptor pack failed", t]);
                    }
                    return NO;
                }
            }
            BOOL texWritable = !_pipeline->_hasBindingReflection
                ? ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                   ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0))
                : ((t < 64u) ? ((_pipeline->_rwTexSlotMaskLo & (1ULL << t)) != 0ULL)
                             : ((_pipeline->_rwTexSlotMaskHi & (1ULL << (t - 64u))) != 0ULL));
            if ((tex->_gpuReadOnly || tex->_isImmutableGpuRo) && texWritable && !_pipeline->_hasBindingReflection) {
                texWritable = NO;
            }
            if ((tex->_gpuReadOnly || tex->_isImmutableGpuRo) && texWritable) {
                NMV2_LOCK(_cmdBuf) {
                    _cmdBuf->_error = nm_make_error(
                        NM_V2_ERR_INVALID_ARG,
                        [NSString stringWithFormat:@"compute shader attempts GPU write to read-only texture at slot %u", t]);
                }
                return NO;
            }
            const uint8_t tw = texWritable ? 1u : 0u;
            pushRef(tex->_res, tw);
            if (tex->_plane1Res.token_id != 0) pushRef(tex->_plane1Res, tw);
            // W51-S32 Fix C: Defer rotation dirty mark until strictly AFTER dispatch succeeds!
            return YES;
        };""",
        """        auto processCsTex = [&](uint32_t t) -> BOOL {
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (!tex) return YES;
            BOOL texWritable = !_pipeline->_hasBindingReflection
                ? ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                   ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0))
                : ((t < 64u) ? ((_pipeline->_rwTexSlotMaskLo & (1ULL << t)) != 0ULL)
                             : ((_pipeline->_rwTexSlotMaskHi & (1ULL << (t - 64u))) != 0ULL));
            if ((tex->_gpuReadOnly || tex->_isImmutableGpuRo) && texWritable && !_pipeline->_hasBindingReflection) {
                texWritable = NO;
            }
            if ((tex->_gpuReadOnly || tex->_isImmutableGpuRo) && texWritable) {
                NMV2_LOCK(_cmdBuf) {
                    _cmdBuf->_error = nm_make_error(
                        NM_V2_ERR_INVALID_ARG,
                        [NSString stringWithFormat:@"compute shader attempts GPU write to read-only texture at slot %u", t]);
                }
                return NO;
            }
            const BOOL useRotPhys = nm_v2_tex_uses_rot_phys_for_read(tex, texWritable);
            anyBoundTex = YES;
            if (![tex _packA740Descriptor:slotPtr(NM_A740_SLOT_TEXTURE_BASE + t) forShaderWrite:texWritable]) {
                nm_v2_oslog_err("cs.packTexDesc FAIL slot=%u fmt=%u mtlFmt=%lu type=%lu %lux%lu stride=%lu va=0x%llx lay=%u",
                                t, (unsigned)tex->_nmPixelFormat, (unsigned long)tex->_desc.pixelFormat,
                                (unsigned long)tex->_desc.textureType,
                                (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                (unsigned long)tex->_bytesPerRow, (unsigned long long)(useRotPhys ? tex->_rotPhysRes.gpu_va : tex->_res.gpu_va),
                                (unsigned)tex->_layout);
                if (tex->_iosurfaceShadowRoot || tex->_plane1ShadowRoot) {
                    NMV2_LOCK(_cmdBuf) {
                        _cmdBuf->_error = nm_make_error(
                            NM_V2_ERR_INVALID_ARG,
                            [NSString stringWithFormat:@"compute shadowed texture slot %u descriptor pack failed", t]);
                    }
                    return NO;
                }
            }
            const uint8_t tw = texWritable ? 1u : 0u;
            pushRef(useRotPhys ? tex->_rotPhysRes : tex->_res, tw);
            if (tex->_plane1Res.token_id != 0) pushRef(tex->_plane1Res, tw);
            // W51-S32 Fix C: Defer rotation dirty mark until strictly AFTER dispatch succeeds!
            return YES;
        };""",
        "Fix 2B (processCsTex): bind physical descriptor & ref for read-only rotated CS textures",
    )

    rep_once(
        MM,
        """        auto markCsRotSlot = [&](uint32_t t) {
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (!tex || tex->_iosRotation == 0u || tex->_rotPhysRes.token_id == 0) return;
            const BOOL texRo = tex->_gpuReadOnly || tex->_isImmutableGpuRo;
            const BOOL texWritable = (_pipeline && _pipeline->_hasBindingReflection)
                ? ((t < 64u) ? ((_pipeline->_rwTexSlotMaskLo & (1ULL << t)) != 0ULL)
                             : ((_pipeline->_rwTexSlotMaskHi & (1ULL << (t - 64u))) != 0ULL))
                : (!texRo && ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                              ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0)));
            if (texWritable) [_cmdBuf _nmv2MarkRotationWriteTarget:tex];
        };""",
        """        auto markCsRotSlot = [&](uint32_t t) {
            __unsafe_unretained NMV2Texture *tex = _boundTextures[t];
            if (!tex || !((tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0) || tex->_iosurface != nullptr)) return;
            const BOOL texRo = tex->_gpuReadOnly || tex->_isImmutableGpuRo;
            const BOOL texWritable = (_pipeline && _pipeline->_hasBindingReflection)
                ? ((t < 64u) ? ((_pipeline->_rwTexSlotMaskLo & (1ULL << t)) != 0ULL)
                             : ((_pipeline->_rwTexSlotMaskHi & (1ULL << (t - 64u))) != 0ULL))
                : (!texRo && ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                              ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0)));
            if (texWritable) [_cmdBuf _nmv2MarkTextureWritten:tex];
        };""",
        "Fix 5d (compute slot post-mark): _nmv2MarkTextureWritten:",
    )
    rep_once(
        MM,
        """                if ([entry->_resource isKindOfClass:[NMV2Texture class]]) {
                    NMV2Texture *dt = (NMV2Texture *)entry->_resource;
                    if (dt->_iosRotation != 0u && dt->_rotPhysRes.token_id != 0) {
                        [_cmdBuf _nmv2MarkRotationWriteTarget:dt];
                    }
                }""",
        """                if ([entry->_resource isKindOfClass:[NMV2Texture class]]) {
                    NMV2Texture *dt = (NMV2Texture *)entry->_resource;
                    if ((dt->_iosRotation != 0u && dt->_rotPhysRes.token_id != 0) || dt->_iosurface != nullptr) {
                        [_cmdBuf _nmv2MarkTextureWritten:dt];
                    }
                }""",
        "Fix 5d (compute declaredResource post-mark): _nmv2MarkTextureWritten:",
    )

    # 17. Fix 2A: Graphics processTexSlot binds _rotPhysRes for read-only rotated textures (0 fwdRot!).
    rep_once(
        MM,
        """            auto processTexSlot = [&](uint32_t t) -> BOOL {
                __unsafe_unretained NMV2Texture *tex =
                    (texs && texs[t]) ? texs[t] : ((fallbackTexs && fallbackTexs[t]) ? fallbackTexs[t] : nil);
                if (!tex) return YES;
                if (tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0 && _cmdBuf) {
                    [_cmdBuf _nmv2EnsureRotationReadSync:tex]; // W51-S20-GFXREAD
                }
                if ([tex _packA740Descriptor:slotPtr(NM_A740_SLOT_TEXTURE_BASE + t)]) {
                    markWritten(NM_A740_SLOT_TEXTURE_BASE + t);
                } else {
                    if (!zeroInitFull) {
                        memset(slotPtr(NM_A740_SLOT_TEXTURE_BASE + t), 0, NM_A740_BINDLESS_DESC_BYTES);
                    }
                    nm_v2_oslog_err("gfx.packTexDesc FAIL set=%u slot=%u fmt=%u mtlFmt=%lu type=%lu %lux%lu stride=%lu va=0x%llx lay=%u",
                                    bindlessSlot, t, (unsigned)tex->_nmPixelFormat,
                                    (unsigned long)tex->_desc.pixelFormat, (unsigned long)tex->_desc.textureType,
                                    (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                    (unsigned long)tex->_bytesPerRow, (unsigned long long)tex->_res.gpu_va,
                                    (unsigned)tex->_layout);
                    nm_v2_diag_logf("graphics set %u texture slot %u descriptor pack failed fmt=%u %lux%lu stride=%lu layer=%u",
                                    bindlessSlot, t, (unsigned)tex->_nmPixelFormat,
                                    (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                    (unsigned long)tex->_bytesPerRow, (unsigned)tex->_layerSizeBytes);
                    if (tex->_iosurfaceShadowRoot || tex->_plane1ShadowRoot) {
                        [self _recordError:NM_V2_ERR_INVALID_ARG
                                   message:[NSString stringWithFormat:@"graphics set %u shadowed texture slot %u descriptor pack failed",
                                                                      bindlessSlot, t]];
                        return NO;
                    }
                }
                const BOOL texRo = tex->_gpuReadOnly || tex->_isImmutableGpuRo;
                const BOOL texWritable = hasRefl
                    ? ((t < 64u) ? ((rwTexLo & (1ULL << t)) != 0ULL)
                                 : ((rwTexHi & (1ULL << (t - 64u))) != 0ULL))
                    : (!texRo && ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                                  ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0)));
                if (texWritable && (tex->_gpuReadOnly || tex->_isImmutableGpuRo)) {
                    [self _recordError:NM_V2_ERR_INVALID_ARG
                               message:[NSString stringWithFormat:@"graphics set %u shader attempts GPU write to read-only texture at slot %u",
                                                                  bindlessSlot, t]];
                    return NO;
                }
                if (tex->_isBufferShadow || tex->_iosurfaceShadowRoot || tex->_plane1ShadowRoot ||
                    tex->_iosurfaceRoot || tex->_parentBuffer || tex->_parentTexture) {
                    nm_v2_append_texture_accesses(_scratchPhysAcc, tex, texWritable);
                }
                const uint8_t tw = texWritable ? 1u : 0u;
                pushRef(tex->_res, tw);
                if (tex->_plane1Res.token_id != 0) pushRef(tex->_plane1Res, tw);
                if (tw != 0u && tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0 && _cmdBuf) {
                    [_cmdBuf _nmv2MarkRotationWriteTarget:tex]; // W51-S32 Fix P1 gfx writable tex
                }
                return YES;
            };""",
        """            auto processTexSlot = [&](uint32_t t) -> BOOL {
                __unsafe_unretained NMV2Texture *tex =
                    (texs && texs[t]) ? texs[t] : ((fallbackTexs && fallbackTexs[t]) ? fallbackTexs[t] : nil);
                if (!tex) return YES;
                const BOOL texRo = tex->_gpuReadOnly || tex->_isImmutableGpuRo;
                const BOOL texWritable = hasRefl
                    ? ((t < 64u) ? ((rwTexLo & (1ULL << t)) != 0ULL)
                                 : ((rwTexHi & (1ULL << (t - 64u))) != 0ULL))
                    : (!texRo && ((tex->_desc.usage == MTLTextureUsageUnknown) ||
                                  ((tex->_desc.usage & MTLTextureUsageShaderWrite) != 0)));
                if (texWritable && texRo) {
                    [self _recordError:NM_V2_ERR_INVALID_ARG
                               message:[NSString stringWithFormat:@"graphics set %u shader attempts GPU write to read-only texture at slot %u",
                                                                  bindlessSlot, t]];
                    return NO;
                }
                const BOOL useRotPhys = nm_v2_tex_uses_rot_phys_for_read(tex, texWritable);
                if (!useRotPhys && texWritable && tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0 && _cmdBuf) {
                    [_cmdBuf _nmv2EnsureRotationReadSync:tex];
                }
                if ([tex _packA740Descriptor:slotPtr(NM_A740_SLOT_TEXTURE_BASE + t) forShaderWrite:texWritable]) {
                    markWritten(NM_A740_SLOT_TEXTURE_BASE + t);
                } else {
                    if (!zeroInitFull) {
                        memset(slotPtr(NM_A740_SLOT_TEXTURE_BASE + t), 0, NM_A740_BINDLESS_DESC_BYTES);
                    }
                    nm_v2_oslog_err("gfx.packTexDesc FAIL set=%u slot=%u fmt=%u mtlFmt=%lu type=%lu %lux%lu stride=%lu va=0x%llx lay=%u",
                                    bindlessSlot, t, (unsigned)tex->_nmPixelFormat,
                                    (unsigned long)tex->_desc.pixelFormat, (unsigned long)tex->_desc.textureType,
                                    (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                    (unsigned long)tex->_bytesPerRow, (unsigned long long)(useRotPhys ? tex->_rotPhysRes.gpu_va : tex->_res.gpu_va),
                                    (unsigned)tex->_layout);
                    nm_v2_diag_logf("graphics set %u texture slot %u descriptor pack failed fmt=%u %lux%lu stride=%lu layer=%u",
                                    bindlessSlot, t, (unsigned)tex->_nmPixelFormat,
                                    (unsigned long)tex->_desc.width, (unsigned long)tex->_desc.height,
                                    (unsigned long)tex->_bytesPerRow, (unsigned)tex->_layerSizeBytes);
                    if (tex->_iosurfaceShadowRoot || tex->_plane1ShadowRoot) {
                        [self _recordError:NM_V2_ERR_INVALID_ARG
                                   message:[NSString stringWithFormat:@"graphics set %u shadowed texture slot %u descriptor pack failed",
                                                                      bindlessSlot, t]];
                        return NO;
                    }
                }
                if (tex->_isBufferShadow || tex->_iosurfaceShadowRoot || tex->_plane1ShadowRoot ||
                    tex->_iosurfaceRoot || tex->_parentBuffer || tex->_parentTexture || tex->_iosRotation != 0u) {
                    nm_v2_append_texture_accesses(_scratchPhysAcc, tex, texWritable);
                }
                const uint8_t tw = texWritable ? 1u : 0u;
                pushRef(useRotPhys ? tex->_rotPhysRes : tex->_res, tw);
                if (tex->_plane1Res.token_id != 0) pushRef(tex->_plane1Res, tw);
                if (tw != 0u && _cmdBuf &&
                    ((tex->_iosRotation != 0u && tex->_rotPhysRes.token_id != 0) || tex->_iosurface != nullptr)) {
                    [_cmdBuf _nmv2MarkTextureWritten:tex];
                }
                return YES;
            };""",
        "Fix 2A: graphics processTexSlot binds _rotPhysRes on read-only rotated textures with zero fwdRot",
    )

    # 18. Fix 3d: Render useResource:usage:stages:.
    rep_once(
        MM,
        """            const BOOL memoSafe = !(t->_isBufferShadow || t->_iosurfaceShadowRoot ||
                                    t->_plane1ShadowRoot || t->_iosurfaceRoot || t->_iosurface ||
                                    t->_parentBuffer || t->_parentTexture);
            if (memoSafe && __builtin_expect(
                    _useMemo[memoIdx].ptr == rPtr &&
                    _useMemo[memoIdx].tokenId == t->_res.token_id &&
                    _useMemo[memoIdx].tokenGen == t->_res.token_generation &&
                    _useMemo[memoIdx].plane1TokenId == t->_plane1Res.token_id &&
                    _useMemo[memoIdx].plane1TokenGen == t->_plane1Res.token_generation &&
                    (_useMemo[memoIdx].usageBits & reqBit) == reqBit, 1)) {
                return;
            }
            if (!memoSafe) {
                std::vector<NMV2CmdPhysAccess> acc;
                nm_v2_append_texture_accesses(acc, t, isWriteBool);
                if (![_cmdBuf _recordCommandAccesses:acc allowSplit:NO outDidSplit:nullptr]) return;
            }
            const int32_t rc = nm_v2_batch_use_resource(
                _cmdBuf->_batch, t->_res.token_id, t->_res.token_generation,
                t->_res.token_kind, t->_res.token_flags, isWrite);""",
        """            const BOOL memoSafe = !(t->_isBufferShadow || t->_iosurfaceShadowRoot ||
                                    t->_plane1ShadowRoot || t->_iosurfaceRoot || t->_iosurface ||
                                    t->_parentBuffer || t->_parentTexture || t->_iosRotation != 0u);
            if (memoSafe && __builtin_expect(
                    _useMemo[memoIdx].ptr == rPtr &&
                    _useMemo[memoIdx].tokenId == t->_res.token_id &&
                    _useMemo[memoIdx].tokenGen == t->_res.token_generation &&
                    _useMemo[memoIdx].plane1TokenId == t->_plane1Res.token_id &&
                    _useMemo[memoIdx].plane1TokenGen == t->_plane1Res.token_generation &&
                    (_useMemo[memoIdx].usageBits & reqBit) == reqBit, 1)) {
                return;
            }
            if (!memoSafe) {
                std::vector<NMV2CmdPhysAccess> acc;
                nm_v2_append_texture_accesses(acc, t, isWriteBool);
                if (![_cmdBuf _recordCommandAccesses:acc allowSplit:NO outDidSplit:nullptr]) return;
            }
            const NmV2ResourceInfo &useRes =
                nm_v2_tex_uses_rot_phys_for_read(t, isWriteBool) ? t->_rotPhysRes : t->_res;
            const int32_t rc = nm_v2_batch_use_resource(
                _cmdBuf->_batch, useRes.token_id, useRes.token_generation,
                useRes.token_kind, useRes.token_flags, isWrite);""",
        "Fix 3d: render useResource:usage:stages: uses _rotPhysRes for read-only rotated tex",
    )

    # 19. Carried-forward S36f/S36h fixes in newTextureWithDescriptor:iosurface:plane:.
    rep_once(
        MM,
        """        if (shadowInfo.cpu_ptr != nullptr && shadowAlloc > 0ULL) {
            memset(shadowInfo.cpu_ptr, 0, (size_t)shadowAlloc);
        }""",
        """        if (shadowInfo.cpu_ptr != nullptr && shadowAlloc > 0ULL) {
            memset(shadowInfo.cpu_ptr, 0, (size_t)shadowAlloc);
            nm_v2_resource_mark_cpu_written(st->_dev, shadowInfo.token_id, shadowInfo.token_generation,
                                            shadowInfo.token_kind, shadowInfo.token_flags);
        }""",
        "S36f Fix: nm_v2_resource_mark_cpu_written after rotated shadow BO memset(0)",
    )
    rep_once(
        MM,
        """        const uint64_t bKey = (surfId != 0u)
            ? (((uint64_t)surfId << 16) | (((uint64_t)plane & 0xFFULL) << 8))
            : ((uint64_t)(uintptr_t)iosurface ^ ((uint64_t)plane << 48));""",
        """        const uint64_t bKey = nm_v2_rot_backing_key(
            surfId, iosurface, (uint32_t)p0PhysReqW, (uint32_t)p0PhysReqH, plane);""",
        "S36h / Fix 5: key _rotBackingMap via nm_v2_rot_backing_key(surfId, physW, physH, plane)",
    )

    # 20. Host-test compile guards (0-diff on iOS ARM64 release build where __aarch64__=1 and
    # NM_V2_NO_AIR_COMPILER is NOT defined).
    rep_once(
        MM,
        """        __asm__ volatile("dsb sy" ::: "memory"); // W51-S20-G27-BARRIER1""",
        """#if defined(__aarch64__)
        __asm__ volatile("dsb sy" ::: "memory"); // W51-S20-G27-BARRIER1
#else
        std::atomic_thread_fence(std::memory_order_seq_cst);
#endif""",
        "Host test: guard ARM64 dsb sy barrier1 under __aarch64__",
    )
    rep_once(
        MM,
        """    __asm__ volatile("dsb sy" ::: "memory"); // W51-S20-G27-BARRIER2""",
        """#if defined(__aarch64__)
    __asm__ volatile("dsb sy" ::: "memory"); // W51-S20-G27-BARRIER2
#else
    std::atomic_thread_fence(std::memory_order_seq_cst);
#endif""",
        "Host test: guard ARM64 dsb sy barrier2 under __aarch64__",
    )
    rep_once(
        MM,
        """- (NSUInteger)threadExecutionWidth {
    if (_reflectFlags & NM_AIR_REFL_USES_SIMDGROUP_MATRIX) return 32;
    return _threadsizeMode ? 128 : 64;
}""",
        """- (NSUInteger)threadExecutionWidth {
#if !defined(NM_V2_NO_AIR_COMPILER)
    if (_reflectFlags & NM_AIR_REFL_USES_SIMDGROUP_MATRIX) return 32;
#endif
    return _threadsizeMode ? 128 : 64;
}""",
        "Host test: guard NM_AIR_REFL_USES_SIMDGROUP_MATRIX under !NM_V2_NO_AIR_COMPILER",
    )

    # 21. Host-test observability exports (compiled ONLY under -DNM_V2_HOST_TEST=1; 0 B in iOS bundle).
    rep_once(
        MM,
        """extern "C" BOOL nm_v2_host_test_texture_pack_a740_desc(id<MTLTexture> tex, uint32_t outDwords[16]) {
    if (![(id)tex isKindOfClass:[NMV2Texture class]] || !outDwords) return NO;
    return [(NMV2Texture *)tex _packA740Descriptor:outDwords];
}""",
        """extern "C" BOOL nm_v2_host_test_texture_pack_a740_desc(id<MTLTexture> tex, uint32_t outDwords[16]) {
    if (![(id)tex isKindOfClass:[NMV2Texture class]] || !outDwords) return NO;
    return [(NMV2Texture *)tex _packA740Descriptor:outDwords];
}

extern "C" BOOL nm_v2_host_test_texture_pack_a740_desc_ex(id<MTLTexture> tex,
                                                          BOOL forShaderWrite,
                                                          uint32_t outDwords[16]) {
    if (![(id)tex isKindOfClass:[NMV2Texture class]] || !outDwords) return NO;
    return [(NMV2Texture *)tex _packA740Descriptor:outDwords forShaderWrite:forShaderWrite];
}

extern "C" void nm_v2_host_test_texture_rot_info(id<MTLTexture> texObj,
                                                 uint8_t *outRot,
                                                 uint64_t *outLogicalVa,
                                                 uint64_t *outPhysVa,
                                                 uint32_t *outPhysW,
                                                 uint32_t *outPhysH,
                                                 uint32_t *outPhysBpr,
                                                 uint64_t *outAllocId,
                                                 uint64_t *outBackingPtr,
                                                 uint64_t *outBackingCompGen,
                                                 BOOL *outShadowDirty) {
    if (![(id)texObj isKindOfClass:[NMV2Texture class]]) return;
    NMV2Texture *t = (NMV2Texture *)texObj;
    if (outRot) *outRot = t->_iosRotation;
    if (outLogicalVa) *outLogicalVa = t->_res.gpu_va;
    if (outPhysVa) *outPhysVa = t->_rotPhysRes.gpu_va;
    if (outPhysW) *outPhysW = t->_rotPhysW;
    if (outPhysH) *outPhysH = t->_rotPhysH;
    if (outPhysBpr) *outPhysBpr = t->_rotPhysBpr;
    if (outAllocId) *outAllocId = t->_rotAllocId;
    if (outBackingPtr) *outBackingPtr = (uint64_t)(uintptr_t)t->_rotBacking;
    if (outBackingCompGen) {
        uint64_t g = 0ULL;
        if (t->_rotBacking) {
            os_unfair_lock_lock(&t->_rotBacking->_lock);
            g = t->_rotBacking->_completedGen;
            os_unfair_lock_unlock(&t->_rotBacking->_lock);
        }
        *outBackingCompGen = g;
    }
    if (outShadowDirty) *outShadowDirty = t->_rotShadowDirty;
}

extern "C" void nm_v2_host_test_rot_ring_counts(uint32_t fromHead,
                                                uint32_t *outNewHead,
                                                uint32_t *outRead,
                                                uint32_t *outWrite,
                                                uint32_t *outFlush,
                                                uint32_t *outDone) {
    const uint32_t curHead = gNmv2RotRingHead.load(std::memory_order_acquire);
    uint32_t r = 0u, w = 0u, f = 0u, d = 0u;
    const uint32_t delta = curHead - fromHead;
    const uint32_t n = (delta < kNMV2RotRingCap) ? delta : kNMV2RotRingCap;
    const uint32_t start = curHead - n;
    for (uint32_t i = 0u; i < n; ++i) {
        const uint8_t k = gNmv2RotRing[(start + i) & (kNMV2RotRingCap - 1u)].kind;
        if (k == kNMV2RotEvRead) ++r;
        else if (k == kNMV2RotEvWrite) ++w;
        else if (k == kNMV2RotEvFlush) ++f;
        else if (k == kNMV2RotEvDone) ++d;
    }
    if (outNewHead) *outNewHead = curHead;
    if (outRead) *outRead = r;
    if (outWrite) *outWrite = w;
    if (outFlush) *outFlush = f;
    if (outDone) *outDone = d;
}""",
        "Host test: export rot_info, pack_a740_desc_ex, and rot_ring_counts under NM_V2_HOST_TEST",
    )


def build_ios_bundle() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    assert RUST_LIB.is_file(), f"Missing {RUST_LIB}"
    assert AIR_LIB.is_file(), f"Missing {AIR_LIB}"

    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    clangxx = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "clang++"], text=True).strip()
    strip_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "strip"], text=True).strip()
    ar_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "ar"], text=True).strip()
    common_flags = [
        "-target", "arm64-apple-ios17.0", "-isysroot", sdk,
        "-miphoneos-version-min=17.0", "-O2", "-DNDEBUG", "-fstack-protector-strong",
    ]

    # Compile ALL 6 pm4-a740 TUs -> libpm4_a740_arm64.a
    pm4_obj_dir = OUT / "pm4_obj"
    if pm4_obj_dir.exists():
        shutil.rmtree(pm4_obj_dir)
    pm4_obj_dir.mkdir(parents=True)
    pm4_incs = [
        "-I", str(ROOT / "cpp/pm4-a740/include"),
        "-I", str(ROOT / "cpp/pm4-a740/src"),
        "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
        "-I", str(ROOT / "schema/include"),
    ]
    pm4_srcs = sorted((ROOT / "cpp/pm4-a740/src").glob("*.cpp"))
    assert len(pm4_srcs) == 6, f"Expected 6 pm4-a740 TUs, got {[p.name for p in pm4_srcs]}"
    for src_p in pm4_srcs:
        target_o = pm4_obj_dir / (src_p.stem + ".o")
        subprocess.run([
            clangxx, *common_flags, "-std=c++20", *pm4_incs,
            "-c", str(src_p), "-o", str(target_o),
        ], check=True)
        print(f"[PASS] Compiled pm4-a740/{src_p.name} -> {target_o.name}", flush=True)
    pm4_lib = OUT / "libpm4_a740_arm64.a"
    if pm4_lib.exists():
        pm4_lib.unlink()
    subprocess.run([ar_bin, "rcs", str(pm4_lib), *map(str, sorted(pm4_obj_dir.glob("*.o")))], check=True)

    # Compile NativeAdrenoMetalV2.mm
    mm_obj = OUT / "NativeAdrenoMetalV2_arm64.o"
    subprocess.run([
        clangxx, *common_flags, "-fobjc-arc", "-std=c++20",
        "-Wall", "-Wextra", "-Wno-missing-field-initializers", "-Wno-deprecated-declarations",
        "-DNATIVE_METAL_IOKIT_DLOPEN=1",
        "-I", str(ROOT / "objc/NativeAdrenoMetalV2"),
        "-I", str(ROOT / "cpp/pm4-a740/include"),
        "-I", str(ROOT / "cpp/pm4-a740/third_party/mesa-registers/generated"),
        "-I", str(ROOT / "cpp/air-to-nir/include"),
        "-I", str(ROOT / "schema/include"),
        "-I", str(ROOT / "rust/metal-plan/include"),
        "-c", str(MM), "-o", str(mm_obj),
    ], check=True)
    print(f"[PASS] Compiled {mm_obj} ({mm_obj.stat().st_size} B)", flush=True)

    # Link + NO_IOKIT_LINK + strip -x + 4K codesign
    mesa_targets = [
        "src/freedreno/ir3/libfreedreno_ir3.a",
        "src/freedreno/isa/libir3encode.a",
        "src/freedreno/isa/libir3decode.a",
        "src/freedreno/common/libfreedreno_common.a",
        "src/compiler/nir/libnir.a",
        "src/compiler/isaspec/libisaspec.a",
        "src/compiler/libcompiler.a",
        "src/util/libmesa_util.a",
        "src/c11/impl/libmesa_util_c11.a",
        "src/util/libmesa_util_simd.a",
        "src/util/blake3/libblake3.a",
    ]
    mesa_libs = [str(MESA_BLD / t) for t in mesa_targets]
    for ml in mesa_libs:
        assert pathlib.Path(ml).is_file(), f"Missing Mesa lib: {ml}"

    bundle_dir = OUT / "NativeAdrenoMetalV2_w51s36k.bundle"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True)
    bundle_bin = bundle_dir / "NativeAdrenoMetalV2"

    subprocess.run([
        clangxx, *common_flags[:5], "-bundle", "-Wl,-dead_strip",
        "-o", str(bundle_bin),
        str(mm_obj), str(RUST_LIB), str(pm4_lib), str(AIR_LIB), *mesa_libs,
        "-framework", "Foundation", "-framework", "Metal",
        "-framework", "IOSurface", "-framework", "CoreFoundation", "-lz",
    ], check=True)
    otool_out = subprocess.check_output(["otool", "-L", str(bundle_bin)], text=True)
    assert "IOKit" not in otool_out, f"Unexpected IOKit link: {otool_out}"
    subprocess.run([strip_bin, "-x", str(bundle_bin)], check=True)
    shutil.copyfile(INFO_PLIST, bundle_dir / "Info.plist")
    subprocess.run([
        "codesign", "--force", "--sign", "-", "--pagesize", "4096",
        "--identifier", "org.blu-sharky.NativeAdrenoMetalV2",
        str(bundle_dir),
    ], check=True)
    subprocess.run(["codesign", "--verify", "--strict", str(bundle_dir)], check=True)
    cs_out = subprocess.check_output(["codesign", "-dvvv", str(bundle_dir)], stderr=subprocess.STDOUT, text=True)
    cdhash = re.search(r"CDHash=([0-9a-f]{40})", cs_out).group(1)
    raw_bin = bundle_bin.read_bytes()
    sha = hashlib.sha256(raw_bin).hexdigest()
    assert b"/usr/lib/libLLVM.dylib" in raw_bin, "Missing /usr/lib/libLLVM.dylib!"
    assert b"W51S36K-ROT" in raw_bin, "Missing W51S36K-ROT build tag anchor!"
    for forbidden in [b"W51S36F-ROTVIEW", b"W51S36H-SURFDIM", b"W51S36J-"]:
        assert forbidden not in raw_bin, f"Unexpected probe spam survived in binary: {forbidden!r}"

    summary = {
        "stage": "W51-S36k-RotPhysSampling-CrossWrapperCoherence-PhysCopy",
        "size": len(raw_bin),
        "sha256": sha,
        "cdhash": cdhash,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("W51S36K_SUMMARY:", json.dumps(summary), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch-only", action="store_true", help="Apply clean W51-S36k patches only (for host tests)")
    args = ap.parse_args()
    apply_patches()
    if not args.patch_only:
        build_ios_bundle()


if __name__ == "__main__":
    main()
