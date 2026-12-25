#!/usr/bin/env python3
"""Goal 14 Addendum (G14-R3 / W51-S37c): Fix A830 A2D ROTATE_90/270 partial-32px-column hazard.

Root cause (proven by lossless IMG_0004.PNG + IMG_0002.PNG + com13-h35c-165hz-full-20261226.log):
- IMG_0004.PNG (Safari 3040x1904 landscape launch snapshot): y=0..7 solid black (8 rows),
  y=8..15 discrete 16x8 pure-black blocks aligned to x%16==0, y=16..1903 clean, +1/256 TPL1
  bilinear edge ringing proves backboardd sampled an already-corrupted 3040x1904 texture.
- IMG_0002.PNG (Settings 3040x1904 mid-launch snapshot): strictly inside y=0..15 (y=0..2 solid
  black clipped by rounded corners, y=3..7 & y=8..10 x%16==0 blocks, y=8 exact boundary).
- backboardd renders landscape snapshots into s=10 (phys=3040x1904, bpr=12288) via r=3
  log=1904x3040 -> _nmv2FlushRotationDirtyTextures -> A830 A2D ROTATE_270 (1904x3040 -> 3040x1904).
- 1904 = 59*32 + 16 (srcW % 32 == 16), whereas normal 165Hz scanout has srcW=3040 = 95*32 + 0.
  Under ROTATE_270 (px=ly, py=1903-lx), the partial 32-px tail lx=1888..1903 maps straight to
  py=0..15 (lx=1896..1903 -> py=0..7; lx=1888..1895 -> py=8..15).

Fix (W51-S37c):
- In _nmv2FlushRotationDirtyTextures, route Adreno 830 ROTATE_90/270 flushes with (logW & 31) != 0
  (e.g. 1904x3040 landscape snapshots and 1904x2289 Safari layers) through a 32x32 cache-blocked
  deferred CPU rotation writeback into the physical IOSurface/view, with full cache maintenance.
- Keep normal 165Hz scanout (logW=3040, 3040 & 31 == 0) on the zero-overhead hardware A2D path.
- Reuse W51-S37b compiled Rust FFI / air-to-nir / pm4-a740 / Mesa libs (read-only) and build
  strictly into ~/w51-nmv2-build/_out_w51s37c/ (never touching _out_w51s37 or gb6 sprint dirs).
"""
import hashlib
import json
import pathlib
import re
import shutil
import subprocess

BASE = pathlib.Path.home() / "w51-nmv2-build"
ROOT = BASE / "NativeMetal"
MESA_BLD = BASE / "mesa-build-ios17-arm64"
S37_OUT = BASE / "_out_w51s37"
OUT = BASE / "_out_w51s37c"
BAK_DIR = BASE / "_backup_w51s37b"
MM = ROOT / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
RUST_LIB = BASE / "_cargo_target_arm64/aarch64-apple-ios/release/libnative_metal_v2_ffi.a"
INFO_PLIST = BASE / "Info.plist"


def rep_once(path: pathlib.Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text and old not in text:
        print(f"[SKIP] Already applied: {label}", flush=True)
        return
    cnt = text.count(old)
    assert cnt == 1, f"{label}: expected exactly 1 match, got {cnt}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"[PATCH] {label}", flush=True)


HELPER_CODE = r"""
// W51-S37c (G14-R3): Adreno 830 A2D ROTATE_90/270 partial-32px-column hazard workaround.
// IMG_0004.PNG (Safari) + IMG_0002.PNG (Settings) + H35c log L4080/L4727/L4752 prove that
// A830 hardware A2D ROTATE_270 with (srcW & 31) != 0 (e.g. logW=1904 = 59*32+16) corrupts the
// tail columns lx=1888..1903, mapping directly to py=0..15 (y=0..7 solid, y=8..15 16x8 blocks).
// Normal 165Hz scanout (logW=3040 = 95*32) stays 100% on hardware A2D.
static inline BOOL nm_v2_a830_rot_needs_cpu_writeback(uint32_t srcW, uint32_t rot, uint32_t bpp) {
    if (!sNmV2IsA830Chip.load(std::memory_order_relaxed)) return NO;
    static const BOOL sAllowUnalignedA2d = []() -> BOOL {
        const char *e = getenv("NM_V2_A830_ROT_ALLOW_UNALIGNED_A2D");
        return (e && e[0] == '1' && e[1] == '\0') ? YES : NO;
    }();
    if (sAllowUnalignedA2d) return NO;
    if (rot != 1u && rot != 3u) return NO;
    if ((srcW & 31u) == 0u) return NO;
    return (bpp == 1u || bpp == 2u || bpp == 4u || bpp == 8u) ? YES : NO;
}

static void nm_v2_cpu_rotate_plane(uint8_t *dstPhys, size_t physBpr, uint32_t physW, uint32_t physH,
                                   const uint8_t *srcLog, size_t logBpr, uint32_t logW, uint32_t logH,
                                   uint32_t bpp, uint8_t rot) {
    if (!dstPhys || !srcLog || logW == 0u || logH == 0u || physW == 0u || physH == 0u) return;
    if (rot != 1u && rot != 3u) return;
    if (physW != logH || physH != logW) return;
    if (logBpr < (size_t)logW * (size_t)bpp || physBpr < (size_t)physW * (size_t)bpp) return;
    constexpr uint32_t kTile = 32u;
    if (bpp == 4u) {
        for (uint32_t ty = 0u; ty < logH; ty += kTile) {
            const uint32_t yEnd = (ty + kTile < logH) ? (ty + kTile) : logH;
            for (uint32_t tx = 0u; tx < logW; tx += kTile) {
                const uint32_t xEnd = (tx + kTile < logW) ? (tx + kTile) : logW;
                for (uint32_t ly = ty; ly < yEnd; ++ly) {
                    const uint32_t *srcRow = (const uint32_t *)(srcLog + (size_t)ly * logBpr);
                    const uint32_t px = (rot == 1u) ? (physW - 1u - ly) : ly;
                    if (rot == 3u) {
                        for (uint32_t lx = tx; lx < xEnd; ++lx) {
                            const uint32_t py = physH - 1u - lx;
                            *(uint32_t *)(dstPhys + (size_t)py * physBpr + (size_t)px * 4u) = srcRow[lx];
                        }
                    } else {
                        for (uint32_t lx = tx; lx < xEnd; ++lx) {
                            *(uint32_t *)(dstPhys + (size_t)lx * physBpr + (size_t)px * 4u) = srcRow[lx];
                        }
                    }
                }
            }
        }
        return;
    }
    for (uint32_t ty = 0u; ty < logH; ty += kTile) {
        const uint32_t yEnd = (ty + kTile < logH) ? (ty + kTile) : logH;
        for (uint32_t tx = 0u; tx < logW; tx += kTile) {
            const uint32_t xEnd = (tx + kTile < logW) ? (tx + kTile) : logW;
            for (uint32_t ly = ty; ly < yEnd; ++ly) {
                const uint8_t *srcRow = srcLog + (size_t)ly * logBpr;
                const uint32_t px = (rot == 1u) ? (physW - 1u - ly) : ly;
                for (uint32_t lx = tx; lx < xEnd; ++lx) {
                    const uint32_t py = (rot == 1u) ? lx : (physH - 1u - lx);
                    memcpy(dstPhys + (size_t)py * physBpr + (size_t)px * (size_t)bpp,
                           srcRow + (size_t)lx * (size_t)bpp,
                           (size_t)bpp);
                }
            }
        }
    }
}

"""

OLD_FLUSH = r"""- (void)_nmv2FlushRotationDirtyTextures {
    if (!_batch || !_rotDirtyTextures || _rotDirtyTextures.count == 0) return;
    NSArray<NMV2Texture *> *dirty = [_rotDirtyTextures copy];
    NSMutableArray<NMV2Texture *> *remaining = nil;
    const uint32_t curSeg = _rotSegSeq;
    for (NMV2Texture *tex in dirty) {
        if (!tex || tex->_iosRotation == 0u || tex->_res.token_id == 0) continue;
        if (tex->_rotPhysRes.token_id == 0) {
            gNmv2RotCntMissingPhysView.fetch_add(1u, std::memory_order_relaxed);
            continue;
        }
        const uint64_t snapWriteGen = tex->_rotLocalWriteGen ? tex->_rotLocalWriteGen : tex->_rotWriteGen;
        if (tex->_rotEncodedGen >= snapWriteGen) {
            tex->_rotShadowDirty = NO;
            continue;
        }
        // W51-S15c: H10 silicon proved Adreno A2D rotate matches _iosRotation sign directly.
        const uint32_t invRot = (uint32_t)(tex->_iosRotation & 3u);
        const uint32_t logW = (uint32_t)(tex->_desc ? tex->_desc.width : 0);
        const uint32_t logH = (uint32_t)(tex->_desc ? tex->_desc.height : 0);
        if (logW == 0 || logH == 0) continue;
        const uint32_t sid = tex->_iosurface ? IOSurfaceGetID(tex->_iosurface) : 0u;
        if (tex->_iosurfaceShadowRoot) {
            std::vector<NMV2CmdPhysAccess> rotAcc;
            nm_v2_append_texture_accesses(rotAcc, tex, YES);
            if (![self _recordCommandAccesses:rotAcc allowSplit:NO outDidSplit:nullptr]) {
                if (!remaining) remaining = [[NSMutableArray alloc] init];
                [remaining addObject:tex];
                nm_v2_rot_probe_direct("ANOMALY_FACC", sid, tex->_iosRotation, snapWriteGen, tex->_rotEncodedGen, curSeg);
                continue;
            }
        }
        const uint32_t wRot = logW | ((invRot & 3u) << 30);
        const int32_t rc = nm_v2_batch_blit_copy_texture(
            _batch,
            tex->_res.token_id, tex->_res.token_generation,
            tex->_res.token_kind, tex->_res.token_flags,
            tex->_rotPhysRes.token_id, tex->_rotPhysRes.token_generation,
            tex->_rotPhysRes.token_kind, tex->_rotPhysRes.token_flags,
            wRot, logH);
        if (rc == NM_V2_OK) {
            tex->_rotEncodedGen = snapWriteGen;
            tex->_rotShadowDirty = NO;
            NMV2RotationBackingState *bs = tex->_rotBacking;
            uint32_t recEpoch = 0u;
            if (bs) {
                os_unfair_lock_lock(&bs->_lock);
                if (bs->_encodedGen < snapWriteGen) bs->_encodedGen = snapWriteGen;
                recEpoch = bs->_recoveryEpoch;
                os_unfair_lock_unlock(&bs->_lock);
            }
            // W51-S32 Fix B: Record immutable snapshot for retire verification!
            NMV2RotationFlushRecord *rec = [[NMV2RotationFlushRecord alloc] init];
            rec->_tex = tex;
            rec->_backing = bs;
            rec->_allocationId = tex->_rotAllocId;
            rec->_iosurfaceId = sid;
            rec->_writeGeneration = snapWriteGen;
            rec->_encodedGeneration = snapWriteGen;
            rec->_producerFence = 0ULL;
            rec->_physicalToken = tex->_rotPhysRes.token_id;
            rec->_physicalTokenGeneration = tex->_rotPhysRes.token_generation;
            rec->_segmentIndex = curSeg;
            rec->_rotation = tex->_iosRotation;
            rec->_recoveryEpoch = recEpoch;
            if (!_rotFlushedRecords) _rotFlushedRecords = [[NSMutableArray alloc] init];
            [_rotFlushedRecords addObject:rec];
            [_retainedObjects addObject:tex];
            _hasGpuCommands = YES;
            nm_v2_rot_ring_emit(kNMV2RotEvFlush, tex->_rotAllocId, sid, tex->_rotPhysRes.token_id,
                                tex->_iosRotation, (uint8_t)tex->_iosurfacePlane,
                                (uint16_t)logW, (uint16_t)logH,
                                snapWriteGen, (uint64_t)curSeg, 0ULL, 0u, (uint8_t)invRot);
        } else {
            if (!remaining) remaining = [[NSMutableArray alloc] init];
            [remaining addObject:tex];
            nm_v2_rot_probe_direct("ANOMALY_FRC", sid, tex->_iosRotation, snapWriteGen, (uint64_t)(int64_t)rc, curSeg);
        }
    }
    if (remaining && remaining.count > 0) {
        _rotDirtyTextures = remaining;
    } else {
        [_rotDirtyTextures removeAllObjects];
    }
}"""

NEW_FLUSH = r"""- (void)_nmv2FlushRotationDirtyTextures {
    if (!_batch || !_rotDirtyTextures || _rotDirtyTextures.count == 0) return;
    NSArray<NMV2Texture *> *dirty = [_rotDirtyTextures copy];
    NSMutableArray<NMV2Texture *> *remaining = nil;
    struct NMV2CpuRotFlushItem {
        NMV2Texture *tex;
        NMV2RotationBackingState *bs;
        uint32_t sid;
        uint32_t invRot;
        uint32_t logW;
        uint32_t logH;
        uint32_t bpp;
        uint64_t snapWriteGen;
        uint64_t prevEncodedGen;
        uint64_t prevBackingEncodedGen;
        BOOL prevShadowDirty;
        uint32_t curSeg;
    };
    std::vector<NMV2CpuRotFlushItem> cpuRotItems;
    const uint32_t curSeg = _rotSegSeq;
    for (NMV2Texture *tex in dirty) {
        if (!tex || tex->_iosRotation == 0u || tex->_res.token_id == 0) continue;
        if (tex->_rotPhysRes.token_id == 0) {
            gNmv2RotCntMissingPhysView.fetch_add(1u, std::memory_order_relaxed);
            continue;
        }
        const uint64_t snapWriteGen = tex->_rotLocalWriteGen ? tex->_rotLocalWriteGen : tex->_rotWriteGen;
        if (tex->_rotEncodedGen >= snapWriteGen) {
            tex->_rotShadowDirty = NO;
            continue;
        }
        // W51-S15c: H10 silicon proved Adreno A2D rotate matches _iosRotation sign directly.
        const uint32_t invRot = (uint32_t)(tex->_iosRotation & 3u);
        const uint32_t logW = (uint32_t)(tex->_desc ? tex->_desc.width : 0);
        const uint32_t logH = (uint32_t)(tex->_desc ? tex->_desc.height : 0);
        if (logW == 0 || logH == 0) continue;
        const uint32_t sid = tex->_iosurface ? IOSurfaceGetID(tex->_iosurface) : 0u;
        const uint16_t texFmt = tex->_nmPixelFormat
            ? tex->_nmPixelFormat
            : (tex->_desc ? nm_v2_map_mtl_pixel_format((uint64_t)tex->_desc.pixelFormat) : 0u);
        const uint32_t bpp = nm_v2_bytes_per_pixel(texFmt);
        if (nm_v2_a830_rot_needs_cpu_writeback(logW, invRot, bpp) &&
            tex->_res.cpu_ptr != nullptr &&
            (tex->_rotPhysRes.cpu_ptr != nullptr || tex->_iosurface != nullptr) &&
            tex->_rotPhysW == logH && tex->_rotPhysH == logW) {
            if (_inRenderPass) {
                if (!remaining) remaining = [[NSMutableArray alloc] init];
                [remaining addObject:tex];
                continue;
            }
            NMV2RotationBackingState *bs = tex->_rotBacking;
            uint64_t prevBackingEnc = 0ULL;
            if (bs) {
                os_unfair_lock_lock(&bs->_lock);
                prevBackingEnc = bs->_encodedGen;
                if (bs->_encodedGen < snapWriteGen) bs->_encodedGen = snapWriteGen;
                os_unfair_lock_unlock(&bs->_lock);
            }
            const uint64_t prevEnc = tex->_rotEncodedGen;
            const BOOL prevDirty = tex->_rotShadowDirty;
            // Mark clean BEFORE calling _appendDeferredCpuBlitToRootToken: to prevent recursion
            // when _sealCurrentBatchSegment re-enters _nmv2FlushRotationDirtyTextures.
            tex->_rotEncodedGen = snapWriteGen;
            tex->_rotShadowDirty = NO;
            cpuRotItems.push_back(NMV2CpuRotFlushItem{
                tex, bs, sid, invRot, logW, logH, bpp, snapWriteGen, prevEnc, prevBackingEnc, prevDirty, curSeg
            });
            continue;
        }
        if (tex->_iosurfaceShadowRoot) {
            std::vector<NMV2CmdPhysAccess> rotAcc;
            nm_v2_append_texture_accesses(rotAcc, tex, YES);
            if (![self _recordCommandAccesses:rotAcc allowSplit:NO outDidSplit:nullptr]) {
                if (!remaining) remaining = [[NSMutableArray alloc] init];
                [remaining addObject:tex];
                nm_v2_rot_probe_direct("ANOMALY_FACC", sid, tex->_iosRotation, snapWriteGen, tex->_rotEncodedGen, curSeg);
                continue;
            }
        }
        const uint32_t wRot = logW | ((invRot & 3u) << 30);
        const int32_t rc = nm_v2_batch_blit_copy_texture(
            _batch,
            tex->_res.token_id, tex->_res.token_generation,
            tex->_res.token_kind, tex->_res.token_flags,
            tex->_rotPhysRes.token_id, tex->_rotPhysRes.token_generation,
            tex->_rotPhysRes.token_kind, tex->_rotPhysRes.token_flags,
            wRot, logH);
        if (rc == NM_V2_OK) {
            tex->_rotEncodedGen = snapWriteGen;
            tex->_rotShadowDirty = NO;
            NMV2RotationBackingState *bs = tex->_rotBacking;
            uint32_t recEpoch = 0u;
            if (bs) {
                os_unfair_lock_lock(&bs->_lock);
                if (bs->_encodedGen < snapWriteGen) bs->_encodedGen = snapWriteGen;
                recEpoch = bs->_recoveryEpoch;
                os_unfair_lock_unlock(&bs->_lock);
            }
            // W51-S32 Fix B: Record immutable snapshot for retire verification!
            NMV2RotationFlushRecord *rec = [[NMV2RotationFlushRecord alloc] init];
            rec->_tex = tex;
            rec->_backing = bs;
            rec->_allocationId = tex->_rotAllocId;
            rec->_iosurfaceId = sid;
            rec->_writeGeneration = snapWriteGen;
            rec->_encodedGeneration = snapWriteGen;
            rec->_producerFence = 0ULL;
            rec->_physicalToken = tex->_rotPhysRes.token_id;
            rec->_physicalTokenGeneration = tex->_rotPhysRes.token_generation;
            rec->_segmentIndex = curSeg;
            rec->_rotation = tex->_iosRotation;
            rec->_recoveryEpoch = recEpoch;
            if (!_rotFlushedRecords) _rotFlushedRecords = [[NSMutableArray alloc] init];
            [_rotFlushedRecords addObject:rec];
            [_retainedObjects addObject:tex];
            _hasGpuCommands = YES;
            nm_v2_rot_ring_emit(kNMV2RotEvFlush, tex->_rotAllocId, sid, tex->_rotPhysRes.token_id,
                                tex->_iosRotation, (uint8_t)tex->_iosurfacePlane,
                                (uint16_t)logW, (uint16_t)logH,
                                snapWriteGen, (uint64_t)curSeg, 0ULL, 0u, (uint8_t)invRot);
        } else {
            if (!remaining) remaining = [[NSMutableArray alloc] init];
            [remaining addObject:tex];
            nm_v2_rot_probe_direct("ANOMALY_FRC", sid, tex->_iosRotation, snapWriteGen, (uint64_t)(int64_t)rc, curSeg);
        }
    }
    if (remaining && remaining.count > 0) {
        _rotDirtyTextures = remaining;
    } else {
        [_rotDirtyTextures removeAllObjects];
    }
    for (const NMV2CpuRotFlushItem &item : cpuRotItems) {
        NMV2Texture *tex = item.tex;
        NMV2RotationBackingState *bs = item.bs;
        const uint32_t sid = item.sid;
        const uint32_t invRot = item.invRot;
        const uint32_t logW = item.logW;
        const uint32_t logH = item.logH;
        const uint32_t bpp = item.bpp;
        const uint64_t snapWriteGen = item.snapWriteGen;
        const uint32_t itemSeg = item.curSeg;
        static std::atomic<uint32_t> sRotCpuFlushLog{0u};
        if (sRotCpuFlushLog.fetch_add(1u, std::memory_order_relaxed) < 8u) {
            nm_v2_oslog_err("W51S37C-ROT cpu_flush_32w r=%u log=%ux%u phys=%ux%u bpp=%u",
                            (unsigned)invRot, logW, logH, tex->_rotPhysW, tex->_rotPhysH, bpp);
        }
        NMV2IoSurfaceShadowRoot *sr = tex->_iosurfaceShadowRoot;
        NMV2PhysRange dstPr{};
        const BOOL hasDstPr = nm_v2_texture_effective_phys_range(tex, &dstPr);
        NSArray<NMV2IoSurfaceShadowRoot *> *writeShadows = sr ? @[sr] : nil;
        const uint64_t dstRootToken = tex->_rotPhysRes.token_id;
        BOOL queued = [self _appendDeferredCpuBlitToRootToken:dstRootToken
                                                 iosurfaceId:sid
                                                srcPhysRange:nullptr
                                                dstPhysRange:(hasDstPr ? &dstPr : nullptr)
                                             readShadowRoots:nil
                                            writeShadowRoots:writeShadows
                                                       block:^BOOL(NMV2DeviceState *st, uint64_t selfLeaseId, NSError **outErr) {
            if (!st || !st->_dev || !tex->_res.cpu_ptr) {
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"W51-S37c cpu rot flush missing device/src");
                return NO;
            }
            const uint64_t logBpr = (uint64_t)tex->_bytesPerRow;
            if (logBpr < (uint64_t)logW * (uint64_t)bpp ||
                (tex->_res.size_bytes != 0ULL && tex->_res.size_bytes < logBpr * (uint64_t)logH)) {
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_INVALID_ARG, @"W51-S37c cpu rot flush src bounds invalid");
                return NO;
            }
            if (tex->_res.token_id != 0) {
                const int32_t prepRc = nm_v2_resource_prepare_cpu_read(
                    st->_dev, tex->_res.token_id, tex->_res.token_generation,
                    tex->_res.token_kind, tex->_res.token_flags);
                if (prepRc != NM_V2_OK) {
                    if (outErr) *outErr = nm_make_error(prepRc, @"W51-S37c prepare_cpu_read failed");
                    return NO;
                }
            }
            std::vector<NMV2PhysRange> dstRanges;
            if (hasDstPr) dstRanges.push_back(dstPr);
            std::vector<NmV2ResourceInfo> dstTokens;
            if (!sr && tex->_rotPhysRes.token_id != 0) dstTokens.push_back(tex->_rotPhysRes);
            NMV2DirectRootCpuScope cpuScope{};
            const int32_t scopeRc = [st _beginDirectCpuCacheScopeForRanges:dstRanges
                                                                extraTokens:dstTokens
                                                                skipLeaseId:selfLeaseId
                                                                 isCpuWrite:YES
                                                           doPrepareCpuRead:NO
                                                                   outScope:&cpuScope
                                                                outHasAlias:nullptr];
            if (scopeRc != NM_V2_OK) {
                if (outErr) *outErr = nm_make_error(scopeRc, @"W51-S37c beginDirectCpuCacheScope failed");
                return NO;
            }
            BOOL locked = NO;
            if (tex->_iosurface) {
                if (IOSurfaceLock(tex->_iosurface, 0, nullptr) != kIOReturnSuccess) {
                    [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
                    if (outErr) *outErr = nm_make_error(NM_V2_ERR_BACKEND, @"W51-S37c IOSurfaceLock failed");
                    return NO;
                }
                locked = YES;
            }
            uint8_t *dstPtr = nullptr;
            size_t dstBpr = 0;
            BOOL dstOk = NO;
            if (sr) {
                void *surfBase = tex->_iosurface ? IOSurfaceGetBaseAddress(tex->_iosurface) : nullptr;
                const size_t allocSize = tex->_iosurface ? IOSurfaceGetAllocSize(tex->_iosurface) : 0;
                if (surfBase && sr->_physRange.relOffset <= (uint64_t)allocSize &&
                    sr->_physRange.byteExtent <= (uint64_t)allocSize - sr->_physRange.relOffset &&
                    sr->_origBpr >= (size_t)tex->_rotPhysW * (size_t)bpp &&
                    sr->_planeHeight >= (size_t)tex->_rotPhysH &&
                    (uint64_t)sr->_origBpr * (uint64_t)tex->_rotPhysH <= sr->_physRange.byteExtent) {
                    dstPtr = (uint8_t *)surfBase + sr->_physRange.relOffset;
                    dstBpr = sr->_origBpr;
                    dstOk = YES;
                }
            } else {
                const uint64_t physBpr = (uint64_t)tex->_rotPhysBpr;
                if (tex->_rotPhysRes.cpu_ptr != nullptr &&
                    physBpr >= (uint64_t)tex->_rotPhysW * (uint64_t)bpp &&
                    (tex->_rotPhysRes.size_bytes == 0ULL ||
                     tex->_rotPhysRes.size_bytes >= physBpr * (uint64_t)tex->_rotPhysH)) {
                    dstPtr = (uint8_t *)tex->_rotPhysRes.cpu_ptr;
                    dstBpr = (size_t)physBpr;
                    dstOk = YES;
                } else if (tex->_iosurface) {
                    const size_t pc = IOSurfaceGetPlaneCount(tex->_iosurface);
                    void *pBase = (pc > 0)
                        ? IOSurfaceGetBaseAddressOfPlane(tex->_iosurface, tex->_iosurfacePlane)
                        : IOSurfaceGetBaseAddress(tex->_iosurface);
                    const size_t pBpr = (pc > 0)
                        ? IOSurfaceGetBytesPerRowOfPlane(tex->_iosurface, tex->_iosurfacePlane)
                        : IOSurfaceGetBytesPerRow(tex->_iosurface);
                    const size_t pH = (pc > 0)
                        ? IOSurfaceGetHeightOfPlane(tex->_iosurface, tex->_iosurfacePlane)
                        : IOSurfaceGetHeight(tex->_iosurface);
                    if (pBase && pBpr >= (size_t)tex->_rotPhysW * (size_t)bpp && pH >= (size_t)tex->_rotPhysH) {
                        dstPtr = (uint8_t *)pBase;
                        dstBpr = pBpr;
                        dstOk = YES;
                    }
                }
            }
            if (dstOk) {
                nm_v2_cpu_rotate_plane(dstPtr, dstBpr, tex->_rotPhysW, tex->_rotPhysH,
                                       (const uint8_t *)tex->_res.cpu_ptr, (size_t)logBpr,
                                       logW, logH, bpp, (uint8_t)invRot);
            }
            if (locked) {
                IOSurfaceUnlock(tex->_iosurface, 0, nullptr);
            }
            if (!dstOk) {
                [st _endDirectCpuCacheScope:cpuScope writeRanges:{} writeExtraTokens:{}];
                if (outErr) *outErr = nm_make_error(NM_V2_ERR_INVALID_ARG, @"W51-S37c cpu rot flush dst bounds invalid");
                return NO;
            }
            if (sr) {
                [st->_shadowCond lock];
                sr->_shadowHasValidData = NO;
                sr->_directNeedsCpuClean = YES;
                [st->_shadowCond unlock];
            } else if (hasDstPr) {
                [st _invalidateShadowRootsOverlappingRange:dstPr];
            }
            [st _endDirectCpuCacheScope:cpuScope writeRanges:dstRanges writeExtraTokens:dstTokens];
            if (tex->_rotCompletedGen < snapWriteGen) tex->_rotCompletedGen = snapWriteGen;
            if (bs) {
                os_unfair_lock_lock(&bs->_lock);
                if (bs->_completedGen < snapWriteGen) bs->_completedGen = snapWriteGen;
                os_unfair_lock_unlock(&bs->_lock);
            }
            nm_v2_rot_ring_emit(kNMV2RotEvFlush, tex->_rotAllocId, sid, tex->_rotPhysRes.token_id,
                                tex->_iosRotation, (uint8_t)tex->_iosurfacePlane,
                                (uint16_t)logW, (uint16_t)logH,
                                snapWriteGen, (uint64_t)itemSeg, 0ULL, 1u, (uint8_t)invRot);
            return YES;
        }];
        if (queued) {
            [_retainedObjects addObject:tex];
            continue;
        }
        // Fallback: restore dirty state and emit hardware A2D so no frame is ever dropped.
        tex->_rotEncodedGen = item.prevEncodedGen;
        tex->_rotShadowDirty = item.prevShadowDirty;
        if (bs) {
            os_unfair_lock_lock(&bs->_lock);
            bs->_encodedGen = item.prevBackingEncodedGen;
            os_unfair_lock_unlock(&bs->_lock);
        }
        const uint32_t wRot = logW | ((invRot & 3u) << 30);
        const int32_t rc = nm_v2_batch_blit_copy_texture(
            _batch,
            tex->_res.token_id, tex->_res.token_generation,
            tex->_res.token_kind, tex->_res.token_flags,
            tex->_rotPhysRes.token_id, tex->_rotPhysRes.token_generation,
            tex->_rotPhysRes.token_kind, tex->_rotPhysRes.token_flags,
            wRot, logH);
        if (rc == NM_V2_OK) {
            tex->_rotEncodedGen = snapWriteGen;
            tex->_rotShadowDirty = NO;
            uint32_t recEpoch = 0u;
            if (bs) {
                os_unfair_lock_lock(&bs->_lock);
                if (bs->_encodedGen < snapWriteGen) bs->_encodedGen = snapWriteGen;
                recEpoch = bs->_recoveryEpoch;
                os_unfair_lock_unlock(&bs->_lock);
            }
            NMV2RotationFlushRecord *rec = [[NMV2RotationFlushRecord alloc] init];
            rec->_tex = tex;
            rec->_backing = bs;
            rec->_allocationId = tex->_rotAllocId;
            rec->_iosurfaceId = sid;
            rec->_writeGeneration = snapWriteGen;
            rec->_encodedGeneration = snapWriteGen;
            rec->_producerFence = 0ULL;
            rec->_physicalToken = tex->_rotPhysRes.token_id;
            rec->_physicalTokenGeneration = tex->_rotPhysRes.token_generation;
            rec->_segmentIndex = itemSeg;
            rec->_rotation = tex->_iosRotation;
            rec->_recoveryEpoch = recEpoch;
            if (!_rotFlushedRecords) _rotFlushedRecords = [[NSMutableArray alloc] init];
            [_rotFlushedRecords addObject:rec];
            [_retainedObjects addObject:tex];
            _hasGpuCommands = YES;
        } else {
            if (!_rotDirtyTextures) _rotDirtyTextures = [[NSMutableArray alloc] init];
            if (![_rotDirtyTextures containsObject:tex]) [_rotDirtyTextures addObject:tex];
            nm_v2_rot_probe_direct("ANOMALY_FRC", sid, tex->_iosRotation, snapWriteGen, (uint64_t)(int64_t)rc, itemSeg);
        }
    }
}"""


def main() -> None:
    assert S37_OUT.is_dir(), f"Missing W51-S37b output dir: {S37_OUT}"
    assert RUST_LIB.is_file(), f"Missing Rust FFI lib: {RUST_LIB}"
    assert INFO_PLIST.is_file(), f"Missing Info.plist: {INFO_PLIST}"
    assert (S37_OUT / "libair_to_nir_arm64.a").is_file(), "Missing libair_to_nir_arm64.a"
    assert (S37_OUT / "libpm4_a740_arm64.a").is_file(), "Missing libpm4_a740_arm64.a"

    # 1. Backup W51-S37b NativeAdrenoMetalV2.mm once
    BAK_DIR.mkdir(parents=True, exist_ok=True)
    bak_mm = BAK_DIR / "NativeAdrenoMetalV2.mm"
    if not bak_mm.exists():
        shutil.copy2(MM, bak_mm)
        print(f"[BACKUP] Saved {bak_mm} ({bak_mm.stat().st_size} B)", flush=True)
    else:
        print(f"[BACKUP] Already exists: {bak_mm}", flush=True)

    # 2. Patch NativeAdrenoMetalV2.mm
    rep_once(MM, '#define NM_V2_BUILD_TAG "W51-S37b"', '#define NM_V2_BUILD_TAG "W51-S37c"', "MM build tag -> W51-S37c")
    rep_once(MM, OLD_FLUSH, HELPER_CODE + NEW_FLUSH, "MM W51-S37c A830 unaligned-32px rotated CPU flush")

    # 3. Prepare isolated output dir _out_w51s37c (NEVER touch _out_w51s37)
    OUT.mkdir(parents=True, exist_ok=True)
    air_lib = OUT / "libair_to_nir_arm64.a"
    pm4_lib = OUT / "libpm4_a740_arm64.a"
    shutil.copy2(S37_OUT / "libair_to_nir_arm64.a", air_lib)
    shutil.copy2(S37_OUT / "libpm4_a740_arm64.a", pm4_lib)

    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    clangxx = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "clang++"], text=True).strip()
    strip_bin = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "-f", "strip"], text=True).strip()
    common_flags = [
        "-target", "arm64-apple-ios17.0", "-isysroot", sdk,
        "-miphoneos-version-min=17.0", "-O2", "-DNDEBUG", "-fstack-protector-strong",
    ]

    # 4. Compile NativeAdrenoMetalV2.mm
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

    # 5. Link + NO_IOKIT_LINK + strip -x + 4K codesign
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

    bundle_dir = OUT / "NativeAdrenoMetalV2_w51s37c.bundle"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True)
    bundle_bin = bundle_dir / "NativeAdrenoMetalV2"

    subprocess.run([
        clangxx, *common_flags[:5], "-bundle", "-Wl,-dead_strip",
        "-o", str(bundle_bin),
        str(mm_obj), str(RUST_LIB), str(pm4_lib), str(air_lib), *mesa_libs,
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
    assert b"W51-S37c" in raw_bin, "Missing W51-S37c build tag!"
    assert b"W51S37C-ROT cpu_flush_32w" in raw_bin, "Missing W51S37C-ROT cpu_flush_32w anchor!"
    assert b"W51S37B-ROT" in raw_bin, "Missing W51S37B-ROT anchor!"
    assert b"W51S36L-MEMLESS" in raw_bin, "Missing W51S36L-MEMLESS anchor!"
    assert b"EDGE_TEX" in raw_bin and b"EDGE_BLIT" in raw_bin and b"EDGE_DRAW" in raw_bin, "Missing G14-R3 EDGE_* probes!"
    assert b"air-to-nir-v33s37b-a830-fatom-simd32" in raw_bin, "Missing v33s37b revision tag!"
    assert b"NMBARCH1" in raw_bin, "Missing PR #107 NMV2BinaryArchive magic!"
    assert b"adrenoprobed" in raw_bin, "Missing G14-R2 adrenoprobed exclusion!"
    for forbidden in [b"smoba", b"NEW_TEX#", b"W51S36F-ROTVIEW", b"W51S36H-SURFDIM", b"W51S36J-"]:
        assert forbidden not in raw_bin, f"Forbidden debug spam survived in binary: {forbidden!r}"

    summary = {
        "stage": "W51-S37c-Goal14-Addendum-A830Unaligned32RotCpuFlush",
        "size": len(raw_bin),
        "sha256": sha,
        "cdhash": cdhash,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("W51S37C_SUMMARY:", json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
