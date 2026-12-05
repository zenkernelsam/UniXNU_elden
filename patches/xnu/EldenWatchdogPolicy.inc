// SPDX-License-Identifier: MIT
// Adapted from UniXNU's BootWatchdogPolicy.c: normal launchd overrides on RAM Data.
// Explicit board bring-up switch; no executable, trust, or critical-exit patches.
#include <sys/fcntl.h>
#include <sys/stat.h>
static volatile int elden_watchdog_policy_status = -1;

/* Wave 28p: One-shot idempotent PosterBoard SNAPSHOT_* cleanup on persistent Data.
 * Pure-scalar ARM64, zero FP/SIMD, never hardcodes UUID; unlinks SNAPSHOT_* regular files only
 * (preserves contents/, metadata plists, and PBFPosterExtensionDataStoreSQLiteDatabase.sqlite3). */
static int
elden_psnap_contains(const char *hay, size_t hlen, const char *needle, size_t nlen)
{
    if (!hay || !needle || nlen == 0 || hlen < nlen) return 0;
    for (size_t i = 0; i + nlen <= hlen; ++i) {
        size_t j = 0;
        while (j < nlen && hay[i + j] == needle[j]) ++j;
        if (j == nlen) return 1;
    }
    return 0;
}

static int
elden_psnap_list_dir(proc_t p, user_addr_t scratch, const char *dir_path, uint8_t *kbuf,
    char *out_names, size_t stride, unsigned max_items, unsigned *out_count, int dirs_only)
{
    *out_count = 0;
    size_t plen = strlen(dir_path) + 1;
    if (plen > 0x200) return ENAMETOOLONG;
    int err = copyout(dir_path, scratch, plen);
    if (err) return err;
    int32_t fd = -1, cl_res = 0;
    struct open_args op = {.path = scratch, .flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW, .mode = 0};
    err = open(p, &op, &fd);
    if (err) return err;
    int64_t pos = 0;
    err = copyout(&pos, scratch + 0x200, sizeof(pos));
    for (unsigned iter = 0; !err && iter < 32 && *out_count < max_items; ++iter) {
        user_ssize_t nread = 0;
        struct getdirentries64_args gd = {
            .fd = fd, .buf = scratch + 0x210, .bufsize = 2048, .position = scratch + 0x200
        };
        err = getdirentries64(p, &gd, &nread);
        if (err || nread <= 0 || nread > 2048) break;
        err = copyin(scratch + 0x210, kbuf, (size_t)nread);
        if (err) break;
        size_t off = 0;
        while (off + 21 <= (size_t)nread && *out_count < max_items) {
            uint16_t reclen = 0, namlen = 0;
            memcpy(&reclen, kbuf + off + 16, sizeof(reclen));
            memcpy(&namlen, kbuf + off + 18, sizeof(namlen));
            uint8_t dtype = kbuf[off + 20];
            if (reclen < 21 || off + reclen > (size_t)nread) break;
            if (namlen > 0 && (size_t)namlen < (size_t)reclen - 21 && (size_t)namlen + 1 <= stride) {
                const char *nm = (const char *)(kbuf + off + 21);
                int is_dot = (namlen == 1 && nm[0] == '.') || (namlen == 2 && nm[0] == '.' && nm[1] == '.');
                if (!is_dot && (!dirs_only || dtype == 4 || dtype == 0)) {
                    char *dst = out_names + ((size_t)(*out_count) * stride);
                    memcpy(dst, nm, namlen);
                    dst[namlen] = '\0';
                    (*out_count)++;
                }
            }
            off += reclen;
        }
    }
    struct close_args cl = {.fd = fd};
    (void)sys_close(p, &cl, &cl_res);
    return err;
}

static void
elden_psnap_unlink_all_reg(proc_t p, user_addr_t scratch, const char *dir_path,
    uint8_t *kbuf, char *pbuf, size_t pbuf_sz, unsigned *removed)
{
    size_t plen = strlen(dir_path) + 1;
    if (plen > 0x200) return;
    if (copyout(dir_path, scratch, plen)) return;
    int32_t fd = -1, res = 0;
    struct open_args op = {.path = scratch, .flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW, .mode = 0};
    if (open(p, &op, &fd)) return;
    int64_t pos = 0;
    int err = copyout(&pos, scratch + 0x200, sizeof(pos));
    for (unsigned iter = 0; !err && iter < 32; ++iter) {
        user_ssize_t nread = 0;
        struct getdirentries64_args gd = {
            .fd = fd, .buf = scratch + 0x210, .bufsize = 2048, .position = scratch + 0x200
        };
        err = getdirentries64(p, &gd, &nread);
        if (err || nread <= 0 || nread > 2048) break;
        if (copyin(scratch + 0x210, kbuf, (size_t)nread)) break;
        size_t off = 0;
        while (off + 21 <= (size_t)nread) {
            uint16_t reclen = 0, namlen = 0;
            memcpy(&reclen, kbuf + off + 16, sizeof(reclen));
            memcpy(&namlen, kbuf + off + 18, sizeof(namlen));
            uint8_t dtype = kbuf[off + 20];
            if (reclen < 21 || off + reclen > (size_t)nread) break;
            if (dtype != 4 && namlen > 0 && (size_t)namlen < (size_t)reclen - 21) {
                const char *nm = (const char *)(kbuf + off + 21);
                int is_dot = (namlen == 1 && nm[0] == '.') || (namlen == 2 && nm[0] == '.' && nm[1] == '.');
                if (!is_dot) {
                    int n = snprintf(pbuf, pbuf_sz, "%s/%.*s", dir_path, (int)namlen, nm);
                    if (n > 0 && (size_t)n + 1 <= 0x200 && copyout(pbuf, scratch, (size_t)n + 1) == 0) {
                        struct unlink_args ul = {.path = scratch};
                        if (unlink(p, &ul, &res) == 0) (*removed)++;
                    }
                }
            }
            off += reclen;
        }
    }
    struct close_args cl = {.fd = fd};
    (void)sys_close(p, &cl, &res);
}

static void
elden_psnap_unlink_gallery(proc_t p, user_addr_t scratch, const char *ver_dir,
    uint8_t *kbuf, char *pbuf, size_t pbuf_sz, unsigned *removed, unsigned *rt_removed)
{
    size_t plen = strlen(ver_dir) + 1;
    if (plen > 0x200) return;
    if (copyout(ver_dir, scratch, plen)) return;
    int32_t fd = -1, res = 0;
    struct open_args op = {.path = scratch, .flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW, .mode = 0};
    if (open(p, &op, &fd)) return;
    int64_t pos = 0;
    int err = copyout(&pos, scratch + 0x200, sizeof(pos));
    for (unsigned iter = 0; !err && iter < 32; ++iter) {
        user_ssize_t nread = 0;
        struct getdirentries64_args gd = {
            .fd = fd, .buf = scratch + 0x210, .bufsize = 2048, .position = scratch + 0x200
        };
        err = getdirentries64(p, &gd, &nread);
        if (err || nread <= 0 || nread > 2048) break;
        if (copyin(scratch + 0x210, kbuf, (size_t)nread)) break;
        size_t off = 0;
        while (off + 21 <= (size_t)nread) {
            uint16_t reclen = 0, namlen = 0;
            memcpy(&reclen, kbuf + off + 16, sizeof(reclen));
            memcpy(&namlen, kbuf + off + 18, sizeof(namlen));
            uint8_t dtype = kbuf[off + 20];
            if (reclen < 21 || off + reclen > (size_t)nread) break;
            if (dtype != 4 && namlen >= 9 && (size_t)namlen < (size_t)reclen - 21) {
                const char *nm = (const char *)(kbuf + off + 21);
                int is_snap = (strncmp(nm, "SNAPSHOT_", 9) == 0);
                int is_rt = (namlen >= 16 && strncmp(nm, "RuntimeSnapshot-", 16) == 0) ||
                    (namlen >= 24 && strncmp(nm, "RuntimeSnapshotMetadata-", 24) == 0);
                if (is_snap || is_rt) {
                    int n = snprintf(pbuf, pbuf_sz, "%s/%.*s", ver_dir, (int)namlen, nm);
                    if (n > 0 && (size_t)n + 1 <= 0x200 && copyout(pbuf, scratch, (size_t)n + 1) == 0) {
                        struct unlink_args ul = {.path = scratch};
                        if (unlink(p, &ul, &res) == 0) {
                            if (is_rt) (*rt_removed)++;
                            else (*removed)++;
                        }
                    }
                }
            }
            off += reclen;
        }
    }
    struct close_args cl = {.fd = fd};
    (void)sys_close(p, &cl, &res);
}

struct elden_psnap_ctx {
    uint8_t dirbuf[2048];
    char meta[2048];
    char pbuf[512];
    char store_root[512];
    char app_uuids[128][64];
    char ver_names[8][32];
    char ext_names[32][128];
    char desc_names[64][64];
    char dver_names[16][32];
    char bundle_names[32][96];
};

static void
elden_poster_snap_clean_w28k(proc_t p, user_addr_t scratch)
{
    static const char marker_dir[] = "/private/var/mobile/Library/Caches";
    static const char marker_path[] = "/private/var/mobile/Library/Caches/.elden_poster_snap_clean_w28r";
    static const char apps_dir[] = "/private/var/mobile/Containers/Data/Application";
    static const char poster_id[] = "com.apple.PosterBoard";
    static const char *const desc_kinds[3] = {"descriptors", "staticdescriptors", "configurations"};
    int32_t res = 0;
    int resnap = 0;
    PE_parse_boot_argn("elden-poster-resnap", &resnap, sizeof(resnap));
    if (resnap != 1 && copyout(marker_path, scratch, sizeof(marker_path)) == 0) {
        struct open_args chk = {.path = scratch, .flags = O_RDONLY | O_NOFOLLOW, .mode = 0};
        if (open(p, &chk, &res) == 0) {
            struct close_args cl = {.fd = res};
            (void)sys_close(p, &cl, &res);
            printf("ELDEN_POSTER_SNAP clean=0 marker=w28r removed=0 runtime=0 bundles=0 err=0\n");
            return;
        }
    }
    struct elden_psnap_ctx *c = (struct elden_psnap_ctx *)kalloc_data(sizeof(*c), Z_WAITOK);
    if (!c) {
        printf("ELDEN_POSTER_SNAP clean=1 marker=w28r removed=0 runtime=0 bundles=0 err=%d\n", ENOMEM);
        return;
    }
    unsigned removed = 0, rt_removed = 0, bundle_removed = 0;
    unsigned app_cnt = 0;
    int clean_err = elden_psnap_list_dir(p, scratch, apps_dir, c->dirbuf,
        &c->app_uuids[0][0], sizeof(c->app_uuids[0]), 128, &app_cnt, 1);
    int found_poster = 0;
    for (unsigned i = 0; !clean_err && i < app_cnt && !found_poster; ++i) {
        int n = snprintf(c->store_root, sizeof(c->store_root),
            "%s/%s/Library/Application Support/PRBPosterExtensionDataStore", apps_dir, c->app_uuids[i]);
        if (n <= 0 || (size_t)n + 1 > 0x200) continue;
        if (copyout(c->store_root, scratch, (size_t)n + 1) != 0) continue;
        struct open_args dop = {.path = scratch, .flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW, .mode = 0};
        if (open(p, &dop, &res) != 0) continue;
        struct close_args dcl = {.fd = res};
        (void)sys_close(p, &dcl, &res);
        int mn = snprintf(c->pbuf, sizeof(c->pbuf),
            "%s/%s/.com.apple.mobile_container_manager.metadata.plist", apps_dir, c->app_uuids[i]);
        if (mn > 0 && (size_t)mn + 1 <= 0x200 && copyout(c->pbuf, scratch, (size_t)mn + 1) == 0) {
            struct open_args mop = {.path = scratch, .flags = O_RDONLY | O_NOFOLLOW, .mode = 0};
            int32_t mfd = -1;
            if (open(p, &mop, &mfd) == 0) {
                user_ssize_t mr = 0;
                struct read_args mrd = {.fd = mfd, .cbuf = scratch + 0x210, .nbyte = sizeof(c->meta)};
                if (read(p, &mrd, &mr) == 0 && mr > 0 && mr <= (user_ssize_t)sizeof(c->meta)) {
                    if (copyin(scratch + 0x210, c->meta, (size_t)mr) == 0 &&
                        elden_psnap_contains(c->meta, (size_t)mr, poster_id, sizeof(poster_id) - 1)) {
                        found_poster = 1;
                    }
                }
                struct close_args mcl = {.fd = mfd};
                (void)sys_close(p, &mcl, &res);
            }
        }
    }
    if (found_poster) {
        unsigned ver_cnt = 0;
        (void)elden_psnap_list_dir(p, scratch, c->store_root, c->dirbuf,
            &c->ver_names[0][0], sizeof(c->ver_names[0]), 8, &ver_cnt, 1);
        for (unsigned v = 0; v < ver_cnt; ++v) {
            int en = snprintf(c->pbuf, sizeof(c->pbuf), "%s/%s/Extensions", c->store_root, c->ver_names[v]);
            if (en <= 0 || (size_t)en >= sizeof(c->pbuf)) continue;
            unsigned ext_cnt = 0;
            (void)elden_psnap_list_dir(p, scratch, c->pbuf, c->dirbuf,
                &c->ext_names[0][0], sizeof(c->ext_names[0]), 32, &ext_cnt, 1);
            for (unsigned e = 0; e < ext_cnt; ++e) {
                for (unsigned k = 0; k < 3; ++k) {
                    int dn = snprintf(c->pbuf, sizeof(c->pbuf), "%s/%s/Extensions/%s/%s",
                        c->store_root, c->ver_names[v], c->ext_names[e], desc_kinds[k]);
                    if (dn <= 0 || (size_t)dn >= sizeof(c->pbuf)) continue;
                    unsigned desc_cnt = 0;
                    (void)elden_psnap_list_dir(p, scratch, c->pbuf, c->dirbuf,
                        &c->desc_names[0][0], sizeof(c->desc_names[0]), 64, &desc_cnt, 1);
                    for (unsigned d = 0; d < desc_cnt; ++d) {
                        int vn = snprintf(c->pbuf, sizeof(c->pbuf), "%s/%s/Extensions/%s/%s/%s/versions",
                            c->store_root, c->ver_names[v], c->ext_names[e], desc_kinds[k], c->desc_names[d]);
                        if (vn <= 0 || (size_t)vn >= sizeof(c->pbuf)) continue;
                        unsigned dver_cnt = 0;
                        (void)elden_psnap_list_dir(p, scratch, c->pbuf, c->dirbuf,
                            &c->dver_names[0][0], sizeof(c->dver_names[0]), 16, &dver_cnt, 1);
                        for (unsigned dv = 0; dv < dver_cnt; ++dv) {
                            char leaf[512];
                            int ln = snprintf(leaf, sizeof(leaf), "%s/%s/Extensions/%s/%s/%s/versions/%s",
                                c->store_root, c->ver_names[v], c->ext_names[e], desc_kinds[k],
                                c->desc_names[d], c->dver_names[dv]);
                            if (ln > 0 && (size_t)ln < sizeof(leaf)) {
                                elden_psnap_unlink_gallery(p, scratch, leaf, c->dirbuf, c->pbuf, sizeof(c->pbuf), &removed, &rt_removed);
                                /* iOS 17 active lock/home snapshots live under
                                 * scratch/SnapshotCache.cachedb/PosterSnapshotCache.bundle/SnapshotBundles/<id>/Snapshot.pks/{Contents,Resources} */
                                int bn = snprintf(c->pbuf, sizeof(c->pbuf),
                                    "%s/scratch/SnapshotCache.cachedb/PosterSnapshotCache.bundle/SnapshotBundles", leaf);
                                if (bn > 0 && (size_t)bn < sizeof(c->pbuf)) {
                                    unsigned bcnt = 0;
                                    (void)elden_psnap_list_dir(p, scratch, c->pbuf, c->dirbuf,
                                        &c->bundle_names[0][0], sizeof(c->bundle_names[0]), 32, &bcnt, 1);
                                    for (unsigned b = 0; b < bcnt; ++b) {
                                        char sub[512];
                                        int rn = snprintf(sub, sizeof(sub),
                                            "%s/scratch/SnapshotCache.cachedb/PosterSnapshotCache.bundle/SnapshotBundles/%s/Snapshot.pks/Resources",
                                            leaf, c->bundle_names[b]);
                                        if (rn > 0 && (size_t)rn < sizeof(sub)) {
                                            elden_psnap_unlink_all_reg(p, scratch, sub, c->dirbuf, c->pbuf, sizeof(c->pbuf), &bundle_removed);
                                        }
                                        int cn = snprintf(sub, sizeof(sub),
                                            "%s/scratch/SnapshotCache.cachedb/PosterSnapshotCache.bundle/SnapshotBundles/%s/Snapshot.pks/Contents",
                                            leaf, c->bundle_names[b]);
                                        if (cn > 0 && (size_t)cn < sizeof(sub)) {
                                            elden_psnap_unlink_all_reg(p, scratch, sub, c->dirbuf, c->pbuf, sizeof(c->pbuf), &bundle_removed);
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    kfree_data(c, sizeof(*c));
    if (clean_err == 0 || clean_err == ENOENT) {
        if (copyout(marker_dir, scratch, sizeof(marker_dir)) == 0) {
            struct mkdir_args md = {.path = scratch, .mode = 0755};
            (void)mkdir(p, &md, &res);
        }
        if (copyout(marker_path, scratch, sizeof(marker_path)) == 0) {
            struct open_args mk = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_NOFOLLOW, .mode = 0644};
            int32_t mfd = -1;
            if (open(p, &mk, &mfd) == 0) {
                struct fsync_args sy = {.fd = mfd};
                (void)fsync(p, &sy, &res);
                struct close_args cl = {.fd = mfd};
                (void)sys_close(p, &cl, &res);
            }
        }
    }
    printf("ELDEN_POSTER_SNAP clean=1 marker=w28r removed=%u runtime=%u bundles=%u err=%d\n", removed, rt_removed, bundle_removed, clean_err);
}

static int
elden_watchdog_policy(proc_t p, user_addr_t scratch)
{
    int enabled = 0;
    PE_parse_boot_argn("elden-disable-watchdogd", &enabled, sizeof(enabled));
    if (enabled != 1) return 0;
    if (native_owner_data_status != 0 || native_owner_data_readonly != 0 ||
        native_owner_data_seed_size != UINT64_C(536870912)) return EINVAL;
    static const char directory[] = "/private/var/db/com.apple.xpc.launchd";
    static const char path[] = "/private/var/db/com.apple.xpc.launchd/disabled.plist";
    static const char marker[] = "/private/var/db/com.apple.xpc.launchd/disabled.migrated";
    static const char policy_basic[] = "<?xml version=\"1.0\"?><plist version=\"1.0\"><dict>"
        "<key>com.apple.watchdogd</key><true/></dict></plist>\n";
    static const char policy_unported[] = "<?xml version=\"1.0\"?><plist version=\"1.0\"><dict>"
        "<key>com.apple.watchdogd</key><true/>"
        "<key>com.apple.nehelper</key><true/>"
        "<key>com.apple.locationd</key><true/></dict></plist>\n";
    int unported = 0;
    if (!PE_parse_boot_argn("elden-disable-unported-services", &unported, sizeof(unported)))
        PE_parse_boot_argn("edus", &unported, sizeof(unported));
    if (unported != 0 && unported != 1) return EINVAL;
    const char *policy = unported ? policy_unported : policy_basic;
    size_t policy_bytes = strlen(policy);
    if (policy_bytes > 0x600) return EINVAL;

    int error = 0, fd = -1;
    int32_t result = 0;
    if ((error = copyout(directory, scratch, sizeof(directory)))) goto done;
    struct mkdir_args md = {.path=scratch, .mode=0755};
    error = mkdir(p, &md, &result);
    if (error && error != EEXIST) goto done;
    if ((error = copyout(path, scratch, sizeof(path)))) goto done;
    // A fresh RAM seed is required. Never replace a pre-existing policy or follow a link.
    int reused = 0;
    struct open_args op = {.path=scratch, .flags=O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, .mode=0644};
    if ((error = open(p, &op, &result))) {
        extern volatile uint32_t native_data_persist_state;
        if (error == EEXIST && native_data_persist_state == 2) {
            struct open_args op_upd = {.path=scratch, .flags=O_WRONLY|O_TRUNC|O_NOFOLLOW, .mode=0644};
            if ((error = open(p, &op_upd, &result))) goto done;
            reused = 1;
        } else {
            goto done;
        }
    }
    fd = result;
    if ((error = copyout(policy, scratch+0x200, policy_bytes))) goto done;
    struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=policy_bytes};
    user_ssize_t written = 0;
    if ((error = write(p, &wr, &written))) goto done;
    if (written != (user_ssize_t)(policy_bytes)) { error=EIO; goto done; }
    struct fchown_args owner = {.fd=fd, .uid=0, .gid=0};
    if ((error = fchown(p, &owner, &result))) goto done;
    struct fchmod_args mode = {.fd=fd, .mode=0644};
    if ((error = fchmod(p, &mode, &result))) goto done;
    struct fsync_args sync = {.fd=fd};
    if ((error = fsync(p, &sync, &result))) goto done;
    struct stat64 st = {0};
    struct fstat64_args sa = {.fd=fd, .ub=scratch+0x800};
    if ((error=sys_fstat64(p,&sa,&result)) || (error=copyin(sa.ub,&st,sizeof(st)))) goto done;
    if (st.st_uid || st.st_gid || !S_ISREG(st.st_mode) || (st.st_mode&0777)!=0644 ||
        st.st_size != (off_t)(policy_bytes)) error=EINVAL;
done:
    if (fd>=0) { struct close_args cl={.fd=fd}; int e=sys_close(p,&cl,&result); if(!error)error=e; }
    if (!error) {
        error=copyout(marker,scratch,sizeof(marker));
        if (!error) {
            struct open_args mark={.path=scratch,.flags=O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,.mode=0644};
            error=open(p,&mark,&result);
            if(!error){struct close_args cl={.fd=result};error=sys_close(p,&cl,&result);}
            else if(error==EEXIST && reused){error=0;}
        }
    }
    static const char mg_cache[] =
        "/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist";
    int mg_unlink_err = copyout(mg_cache, scratch, sizeof(mg_cache));
    if (!mg_unlink_err) {
        struct unlink_args ul = {.path = scratch};
        mg_unlink_err = unlink(p, &ul, &result);
    }
    printf("ELDEN_BOOT mobilegestalt cache cleanup unlink=%d (%s)\n",
        mg_unlink_err,
        mg_unlink_err == 0 ? "removed" : (mg_unlink_err == ENOENT ? "absent" : "err"));
    static const char tz_dir[] = "/private/var/db/timezone";
    static const char tz_zi_link[] = "/private/var/db/timezone/zoneinfo";
    static const char tz_zi_target[] = "/usr/share/zoneinfo.default";
    static const char tz_def_hk[] = "/usr/share/zoneinfo.default/Asia/Hong_Kong";
    static const char tz_link[] = "/private/var/db/timezone/localtime";
    static const char tz_target[] = "/var/db/timezone/zoneinfo/Asia/Hong_Kong";
    int tz_err = copyout(tz_dir, scratch, sizeof(tz_dir));
    int tz_zi_err = 0;
    int tz_def_ok = 0;
    if (!tz_err) {
        struct mkdir_args tz_md = {.path = scratch, .mode = 0755};
        tz_err = mkdir(p, &tz_md, &result);
        if (tz_err == EEXIST) tz_err = 0;
    }
    if (!tz_err) {
        int def_e = copyout(tz_def_hk, scratch, sizeof(tz_def_hk));
        if (!def_e) {
            struct open_args def_op = {.path = scratch, .flags = O_RDONLY, .mode = 0};
            def_e = open(p, &def_op, &result);
            if (!def_e) {
                tz_def_ok = 1;
                struct close_args cl = {.fd = result};
                (void)sys_close(p, &cl, &result);
            }
        }
        tz_zi_err = copyout(tz_zi_link, scratch, sizeof(tz_zi_link));
        if (!tz_zi_err) {
            tz_zi_err = copyout(tz_zi_target, scratch + 0x100, sizeof(tz_zi_target));
            if (!tz_zi_err) {
                struct symlink_args zi_sl = {.path = scratch + 0x100, .link = scratch};
                tz_zi_err = symlink(p, &zi_sl, &result);
                if (tz_zi_err == EEXIST) tz_zi_err = 0;
            }
        }
    }
    if (!tz_err) {
        tz_err = copyout(tz_link, scratch, sizeof(tz_link));
        if (!tz_err) {
            struct unlink_args tz_ul = {.path = scratch};
            int ul_e = unlink(p, &tz_ul, &result);
            if (ul_e && ul_e != ENOENT) tz_err = ul_e;
        }
    }
    if (!tz_err) {
        tz_err = copyout(tz_target, scratch + 0x100, sizeof(tz_target));
        if (!tz_err) {
            struct symlink_args tz_sl = {.path = scratch + 0x100, .link = scratch};
            tz_err = symlink(p, &tz_sl, &result);
        }
    }
    printf("ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d zi_err=%d def_ok=%d\n",
        (tz_err == 0 && tz_zi_err == 0) ? 1 : 0, tz_err, tz_zi_err, tz_def_ok);
    elden_poster_snap_clean_w28k(p, scratch);
    /* Wave 28t: Seed exact 21H461 TextInput/UIKitCore preference keys (extracted from
     * dyld_shared_cache_arm64.05/.03: AutomaticMinimizationEnabled=false,
     * SuppressAutomaticMinimization=true, SoftwareKeyboardShownByTouch=true,
     * HardwareKeyboardLastSeen=false, KeyboardIsFloating=false, RivenKeyboard=false,
     * UIKeyboardPersistentSplitLock=false, KeyboardUseProLayout=false) in BOTH
     * com.apple.keyboard.preferences AND com.apple.Preferences Managed Preferences
     * before cfprefsd starts. Pure-scalar, zero FP/SIMD. */
    {
        static const char mp_root[] = "/private/var/Managed Preferences";
        static const char mp_mob[] = "/private/var/Managed Preferences/mobile";
        static const char mp_kbd[] = "/private/var/Managed Preferences/mobile/com.apple.keyboard.preferences.plist";
        static const char mp_pref[] = "/private/var/Managed Preferences/mobile/com.apple.Preferences.plist";
        static const char mp_ti[] = "/private/var/Managed Preferences/mobile/com.apple.TextInput.preferences.plist";
        static const char mp_gp[] = "/private/var/Managed Preferences/mobile/.GlobalPreferences.plist";
        static const char gp_body[] =
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
            "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">"
            "<plist version=\"1.0\"><dict>"
            "<key>AppleKeyboards</key><array><string>en_US@hw=Automatic;sw=QWERTY</string></array>"
            "<key>AppleKeyboardsExpanded</key><integer>1</integer>"
            "</dict></plist>\n";
        static const char usr_kbd[] = "/private/var/mobile/Library/Preferences/com.apple.keyboard.preferences.plist";
        static const char usr_pref[] = "/private/var/mobile/Library/Preferences/com.apple.Preferences.plist";
        static const char kbd_marker[] = "/private/var/mobile/Library/Caches/.elden_kbd_prefs_clean_w28u";
        static const char mp_body[] =
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
            "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">"
            "<plist version=\"1.0\"><dict>"
            "<key>AutomaticMinimizationEnabled</key><false/>"
            "<key>SuppressAutomaticMinimization</key><true/>"
            "<key>SoftwareKeyboardShownByTouch</key><true/>"
            "<key>HardwareKeyboardLastSeen</key><false/>"
            "<key>KeyboardIsFloating</key><false/>"
            "<key>RivenKeyboard</key><false/>"
            "<key>UIKeyboardPersistentSplitLock</key><false/>"
            "<key>KeyboardUseProLayout</key><false/>"
            "<key>AutomaticMinimization</key><false/>"
            "<key>KeyboardMinimized</key><false/>"
            "</dict></plist>\n";
        static const char pref_body[] =
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
            "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">"
            "<plist version=\"1.0\"><dict>"
            "<key>AutomaticMinimizationEnabled</key><false/>"
            "<key>SuppressAutomaticMinimization</key><true/>"
            "<key>SoftwareKeyboardShownByTouch</key><true/>"
            "<key>HardwareKeyboardLastSeen</key><false/>"
            "<key>KeyboardIsFloating</key><false/>"
            "<key>RivenKeyboard</key><false/>"
            "<key>UIKeyboardPersistentSplitLock</key><false/>"
            "<key>AutomaticMinimization</key><false/>"
            "<key>KeyboardMinimized</key><false/>"
            "</dict></plist>\n";
        int mp_err = 0, pref_err = 0, ti_err = 0, usr_ul = -1, pref_ul = -1, kbd_clean = 0;
        int32_t kres = 0;
        if (copyout(mp_root, scratch, sizeof(mp_root)) == 0) {
            struct mkdir_args m1 = {.path = scratch, .mode = 0755};
            int e = mkdir(p, &m1, &kres);
            if (e && e != EEXIST) mp_err = e;
        }
        if (!mp_err && copyout(mp_mob, scratch, sizeof(mp_mob)) == 0) {
            struct mkdir_args m2 = {.path = scratch, .mode = 0755};
            int e = mkdir(p, &m2, &kres);
            if (e && e != EEXIST) mp_err = e;
        }
        if (!mp_err && copyout(mp_kbd, scratch, sizeof(mp_kbd)) == 0) {
            struct open_args ko = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, .mode = 0644};
            int32_t kfd = -1;
            mp_err = open(p, &ko, &kfd);
            if (!mp_err) {
                size_t klen = sizeof(mp_body) - 1;
                for (size_t sent = 0; sent < klen && !mp_err;) {
                    size_t piece = (klen - sent) < 0x1f0 ? (klen - sent) : 0x1f0;
                    mp_err = copyout(mp_body + sent, scratch + 0x200, piece);
                    if (!mp_err) {
                        struct write_args kw = {.fd = kfd, .cbuf = scratch + 0x200, .nbyte = piece};
                        user_ssize_t kwr = 0;
                        mp_err = write(p, &kw, &kwr);
                        if (!mp_err && kwr != (user_ssize_t)piece) mp_err = EIO;
                    }
                    sent += piece;
                }
                if (!mp_err) { struct fchown_args ko2 = {.fd = kfd, .uid = 0, .gid = 0}; (void)fchown(p, &ko2, &kres); }
                if (!mp_err) { struct fchmod_args km2 = {.fd = kfd, .mode = 0644}; (void)fchmod(p, &km2, &kres); }
                if (!mp_err) { struct fsync_args ks = {.fd = kfd}; (void)fsync(p, &ks, &kres); }
                struct close_args kc = {.fd = kfd};
                (void)sys_close(p, &kc, &kres);
            }
        }
        if (!mp_err && copyout(mp_pref, scratch, sizeof(mp_pref)) == 0) {
            struct open_args po = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, .mode = 0644};
            int32_t pfd = -1;
            pref_err = open(p, &po, &pfd);
            if (!pref_err) {
                size_t plen = sizeof(pref_body) - 1;
                for (size_t sent = 0; sent < plen && !pref_err;) {
                    size_t piece = (plen - sent) < 0x1f0 ? (plen - sent) : 0x1f0;
                    pref_err = copyout(pref_body + sent, scratch + 0x200, piece);
                    if (!pref_err) {
                        struct write_args pw = {.fd = pfd, .cbuf = scratch + 0x200, .nbyte = piece};
                        user_ssize_t pwr = 0;
                        pref_err = write(p, &pw, &pwr);
                        if (!pref_err && pwr != (user_ssize_t)piece) pref_err = EIO;
                    }
                    sent += piece;
                }
                if (!pref_err) { struct fchown_args po2 = {.fd = pfd, .uid = 0, .gid = 0}; (void)fchown(p, &po2, &kres); }
                if (!pref_err) { struct fchmod_args pm2 = {.fd = pfd, .mode = 0644}; (void)fchmod(p, &pm2, &kres); }
                if (!pref_err) { struct fsync_args ps = {.fd = pfd}; (void)fsync(p, &ps, &kres); }
                struct close_args pc = {.fd = pfd};
                (void)sys_close(p, &pc, &kres);
            }
        } else {
            pref_err = mp_err;
        }
        if (!mp_err && copyout(mp_ti, scratch, sizeof(mp_ti)) == 0) {
            struct open_args to = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, .mode = 0644};
            int32_t tfd = -1;
            ti_err = open(p, &to, &tfd);
            if (!ti_err) {
                size_t tlen = sizeof(mp_body) - 1;
                for (size_t sent = 0; sent < tlen && !ti_err;) {
                    size_t piece = (tlen - sent) < 0x1f0 ? (tlen - sent) : 0x1f0;
                    ti_err = copyout(mp_body + sent, scratch + 0x200, piece);
                    if (!ti_err) {
                        struct write_args tw = {.fd = tfd, .cbuf = scratch + 0x200, .nbyte = piece};
                        user_ssize_t twr = 0;
                        ti_err = write(p, &tw, &twr);
                        if (!ti_err && twr != (user_ssize_t)piece) ti_err = EIO;
                    }
                    sent += piece;
                }
                if (!ti_err) { struct fchown_args to2 = {.fd = tfd, .uid = 0, .gid = 0}; (void)fchown(p, &to2, &kres); }
                if (!ti_err) { struct fchmod_args tm2 = {.fd = tfd, .mode = 0644}; (void)fchmod(p, &tm2, &kres); }
                if (!ti_err) { struct fsync_args ts = {.fd = tfd}; (void)fsync(p, &ts, &kres); }
                struct close_args tc = {.fd = tfd};
                (void)sys_close(p, &tc, &kres);
            }
        } else {
            ti_err = mp_err;
        }
        int gp_err = 0;
        if (!mp_err && copyout(mp_gp, scratch, sizeof(mp_gp)) == 0) {
            struct open_args go = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, .mode = 0644};
            int32_t gfd = -1;
            gp_err = open(p, &go, &gfd);
            if (!gp_err) {
                size_t glen = sizeof(gp_body) - 1;
                for (size_t sent = 0; sent < glen && !gp_err;) {
                    size_t piece = (glen - sent) < 0x1f0 ? (glen - sent) : 0x1f0;
                    gp_err = copyout(gp_body + sent, scratch + 0x200, piece);
                    if (!gp_err) {
                        struct write_args gw = {.fd = gfd, .cbuf = scratch + 0x200, .nbyte = piece};
                        user_ssize_t gwr = 0;
                        gp_err = write(p, &gw, &gwr);
                        if (!gp_err && gwr != (user_ssize_t)piece) gp_err = EIO;
                    }
                    sent += piece;
                }
                if (!gp_err) { struct fchown_args go2 = {.fd = gfd, .uid = 0, .gid = 0}; (void)fchown(p, &go2, &kres); }
                if (!gp_err) { struct fchmod_args gm2 = {.fd = gfd, .mode = 0644}; (void)fchmod(p, &gm2, &kres); }
                if (!gp_err) { struct fsync_args gs = {.fd = gfd}; (void)fsync(p, &gs, &kres); }
                struct close_args gc = {.fd = gfd};
                (void)sys_close(p, &gc, &kres);
            }
            printf("ELDEN_KBD_GP err=%d\n", gp_err);
        }
        int marker_exists = 0;
        if (copyout(kbd_marker, scratch, sizeof(kbd_marker)) == 0) {
            struct open_args chk = {.path = scratch, .flags = O_RDONLY | O_NOFOLLOW, .mode = 0};
            if (open(p, &chk, &kres) == 0) {
                marker_exists = 1;
                struct close_args kc = {.fd = kres};
                (void)sys_close(p, &kc, &kres);
            }
        }
        if (!marker_exists) {
            kbd_clean = 1;
            if (copyout(usr_kbd, scratch, sizeof(usr_kbd)) == 0) {
                struct unlink_args kul = {.path = scratch};
                usr_ul = unlink(p, &kul, &kres);
            }
            if (copyout(usr_pref, scratch, sizeof(usr_pref)) == 0) {
                struct unlink_args pul = {.path = scratch};
                pref_ul = unlink(p, &pul, &kres);
            }
            if (copyout(kbd_marker, scratch, sizeof(kbd_marker)) == 0) {
                struct open_args km = {.path = scratch, .flags = O_WRONLY | O_CREAT | O_NOFOLLOW, .mode = 0644};
                int32_t mfd = -1;
                if (open(p, &km, &mfd) == 0) {
                    struct fsync_args ms = {.fd = mfd};
                    (void)fsync(p, &ms, &kres);
                    struct close_args mc = {.fd = mfd};
                    (void)sys_close(p, &mc, &kres);
                }
            }
        }
        printf("ELDEN_KBD_PREFS clean=%d marker=w28u managed_err=%d pref_err=%d ti_err=%d user_unlink=%d pref_unlink=%d\n", kbd_clean, mp_err, pref_err, ti_err, usr_ul, pref_ul);
    }
    elden_watchdog_policy_status=error;
    printf("ELDEN_BOOT watchdog launch policy status=%d reused=%d unported-services=%d (nehelper; locationd=disabled)\n",error,reused,unported);
    return error;
}
