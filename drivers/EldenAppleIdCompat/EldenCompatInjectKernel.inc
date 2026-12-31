/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (SM8750 / 21H461) Stage 2B Kernel Hook Helper (included by kern_exec.c).
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 *
 * Enforces:
 *   - _Static_assert that ELDEN_P_LCOMPAT (0x02000000U) has zero overlap with XNU p_lflag.
 *   - Exact 7-daemon + AppStore.app whitelist via elden_compat_library_for_path().
 *   - Unconditional skip of 3rd-party non-platform binaries (csproc_get_platform_binary(p)).
 *   - Default-off 0 B boot-arg kill-switches: elden-no-location-fix=1, elden-no-appleid-fix=1.
 */
#include "EldenCompatInject.h"

_Static_assert(
    (ELDEN_P_LCOMPAT & (P_LVMRSRCOWNER | P_LTERM_DECRYPTFAIL | P_LTERM_JETSAM |
                        P_JETSAM_MASK | P_LNSPACE_RESOLVER)) == 0U,
    "ELDEN_P_LCOMPAT collides with XNU proc_internal.h p_lflag bit"
);

static bool
elden_compat_boot_flag_disabled(const char *arg_name)
{
    uint32_t disabled = 0U;
    return PE_parse_boot_argn(arg_name, &disabled, sizeof(disabled)) && disabled != 0U;
}

static bool
elden_compat_is_apple_auth_store_token(const char *token, size_t token_len)
{
    static const char kLib[] = ELDEN_COMPAT_APPLE_AUTH_STORE_LIB;
    const size_t kLen = sizeof(kLib) - 1U;
    return token != NULL && token_len == kLen && strncmp(token, kLib, kLen) == 0;
}

static bool
elden_compat_is_any_internal_library(const char *token, size_t token_len)
{
    return elden_compat_is_internal_library(token, token_len) ||
        elden_compat_is_apple_auth_store_token(token, token_len);
}

static const char *
elden_compat_resolve_apple_auth_store(struct image_params *imgp, const char *path)
{
    static const char kIosAuthArg[] = "ios-auth-compat";
    static const char kIosStoreArg[] = "ios-store-compat";
    static const char *const kIosAuthNames[] = {
        "mobileactivationd", "akd", "accountsd", "appleaccountd",
        "Preferences", "Family", "Setup", "PurpleBuddy",
        "ind", "familycircled", "cdpd", "cloudd",
        "bird", "cloudphotod", "photolibraryd", "dataaccessd",
        "calaccessd", "com.apple.sbd", "ProtectedCloudKeySyncing", "ckdiscretionaryd",
        "fileproviderd", "identityservicesd", "syncdefaultsd", "gamed",
        "icloudmailagent", "apsd",
    };
    static const char *const kIosStoreNames[] = {
        "AppStore", "appstored", "itunesstored", "amsaccountsd",
        "amsengagementd", "storekitd", "jetpackassetd", "itunescloudd",
        "MobileStore", "Music", "Podcasts", "Weather",
        "weatherd", "WeatherWidget", "Stocks", "StocksWidget",
        "installd", "installcoordinationd", "amsondevicestoraged", "adprivacyd",
        "promotedcontentd", "absd", "passd", "nehelper",
        "Passwords",
    };
    static int ios_auth_enabled = -1;
    static int ios_store_enabled = -1;

    if (imgp == NULL || path == NULL || path[0] != '/') {
        return NULL;
    }
    if (imgp->ip_vattr != NULL && imgp->ip_origvattr != NULL &&
        ((imgp->ip_vattr->va_mode | imgp->ip_origvattr->va_mode) & (VSUID | VSGID))) {
        return NULL;
    }
    const char *base = strrchr(path, '/');
    base = (base != NULL) ? (base + 1) : path;
    bool matched = false;
    for (size_t i = 0; i < sizeof(kIosAuthNames) / sizeof(kIosAuthNames[0]); i++) {
        if (strcmp(base, kIosAuthNames[i]) == 0) {
            int en = __atomic_load_n(&ios_auth_enabled, __ATOMIC_RELAXED);
            if (en < 0) {
                int v = 1;
                PE_parse_boot_argn(kIosAuthArg, &v, sizeof(v));
                en = (v != 0) ? 1 : 0;
                __atomic_store_n(&ios_auth_enabled, en, __ATOMIC_RELAXED);
            }
            matched = (en != 0);
            break;
        }
    }
    if (!matched) {
        for (size_t i = 0; i < sizeof(kIosStoreNames) / sizeof(kIosStoreNames[0]); i++) {
            if (strcmp(base, kIosStoreNames[i]) == 0) {
                int en = __atomic_load_n(&ios_store_enabled, __ATOMIC_RELAXED);
                if (en < 0) {
                    int v = 1;
                    PE_parse_boot_argn(kIosStoreArg, &v, sizeof(v));
                    en = (v != 0) ? 1 : 0;
                    __atomic_store_n(&ios_store_enabled, en, __ATOMIC_RELAXED);
                }
                matched = (en != 0);
                break;
            }
        }
    }
    if (!matched) {
        return NULL;
    }
    vnode_t dvp = NULLVP;
    bool is_reg = false;
    if (imgp->ip_vfs_context != NULL &&
        vnode_lookup(ELDEN_COMPAT_APPLE_AUTH_STORE_LIB, 0, &dvp, imgp->ip_vfs_context) == 0) {
        is_reg = vnode_isreg(dvp);
        vnode_put(dvp);
    }
    return is_reg ? ELDEN_COMPAT_APPLE_AUTH_STORE_LIB : NULL;
}

static const char *
elden_compat_resolve_target_library(struct image_params *imgp, bool is_third_party_app)
{
    if (imgp == NULL || is_third_party_app) {
        return NULL;
    }
    const bool loc_off = elden_compat_boot_flag_disabled("elden-no-location-fix");
    const bool aid_off = elden_compat_boot_flag_disabled("elden-no-appleid-fix");
    const bool inst_on = elden_compat_boot_flag_disabled(ELDEN_COMPAT_INSTALL_POLICY_ARG);
    if (loc_off && aid_off && !inst_on) {
        return NULL;
    }

    const char *path = NULL;
    char *vnbuf = NULL;
    bool vp_readonly = false;
    if (imgp->ip_vp != NULLVP) {
        mount_t mp = vnode_mount(imgp->ip_vp);
        vp_readonly = (mp != NULL) && ((vfs_flags(mp) & MNT_RDONLY) != 0U);
        vnbuf = kalloc_data(MAXPATHLEN, Z_WAITOK);
        if (vnbuf != NULL) {
            int vnlen = MAXPATHLEN;
            if (vn_getpath(imgp->ip_vp, vnbuf, &vnlen) == 0 && vnbuf[0] == '/') {
                path = vnbuf;
            }
        }
        /* Never fall back to untrusted ip_strings when a live vnode failed vn_getpath(). */
        if (path == NULL) {
            if (vnbuf != NULL) {
                kfree_data(vnbuf, MAXPATHLEN);
            }
            return NULL;
        }
    } else if (imgp->ip_strings != NULL) {
        const size_t key_len = sizeof(EXECUTABLE_KEY) - 1U;
        if (strncmp(imgp->ip_strings, EXECUTABLE_KEY, key_len) == 0) {
            path = imgp->ip_strings + key_len;
        }
    }

    const char *lib = NULL;
    if (!aid_off) {
        lib = elden_compat_resolve_apple_auth_store(imgp, path);
    }
    if (lib == NULL) {
        lib = elden_compat_library_for_path_v2(path, is_third_party_app, loc_off, aid_off, inst_on);
        if (lib != NULL && imgp->ip_vp != NULLVP &&
            elden_compat_requires_readonly_mount(path) && !vp_readonly) {
            lib = NULL;
        }
    }
    if (vnbuf != NULL) {
        kfree_data(vnbuf, MAXPATHLEN);
    }
    return lib;
}

static bool
elden_compat_env_list_contains(const char *list, const char *needle)
{
    const size_t nlen = strlen(needle);
    const char *p = list;
    while (p != NULL && *p != '\0') {
        const char *colon = strchr(p, ':');
        const size_t seg_len = colon ? (size_t)(colon - p) : strlen(p);
        if (seg_len == nlen && strncmp(p, needle, nlen) == 0) {
            return true;
        }
        p = colon ? (colon + 1) : NULL;
    }
    return false;
}

static bool
elden_compat_env_has_internal_dyld(struct image_params *imgp)
{
    static const char prefix[] = "DYLD_INSERT_LIBRARIES=";
    const size_t prefix_len = sizeof(prefix) - 1U;
    char *entry = imgp->ip_endargv;
    while (entry < imgp->ip_strendp) {
        const size_t size = strlen(entry) + 1U;
        if (strncmp(entry, prefix, prefix_len) == 0) {
            const char *p = entry + prefix_len;
            while (p != NULL && *p != '\0') {
                const char *colon = strchr(p, ':');
                const size_t seg_len = colon ? (size_t)(colon - p) : strlen(p);
                if (elden_compat_is_any_internal_library(p, seg_len)) {
                    return true;
                }
                p = colon ? (colon + 1) : NULL;
            }
        }
        entry += size;
    }
    return false;
}

static void
elden_compat_append_filtered_tokens(char *dst, size_t capacity, size_t prefix_len, const char *list)
{
    const char *p = list;
    while (p != NULL && *p != '\0') {
        const char *colon = strchr(p, ':');
        const size_t seg_len = colon ? (size_t)(colon - p) : strlen(p);
        if (seg_len > 0U && !elden_compat_is_any_internal_library(p, seg_len)) {
            size_t cur = strlen(dst);
            if (cur > prefix_len && cur + 1U < capacity) {
                dst[cur++] = ':';
                dst[cur] = '\0';
            }
            const size_t avail = (cur + 1U < capacity) ? (capacity - 1U - cur) : 0U;
            const size_t copy_len = (seg_len < avail) ? seg_len : avail;
            if (copy_len > 0U) {
                memcpy(dst + cur, p, copy_len);
                dst[cur + copy_len] = '\0';
            }
        }
        p = colon ? (colon + 1) : NULL;
    }
}

static int
elden_compat_inject_env(struct image_params *imgp, int pointer_size)
{
    if (pointer_size != 8) {
        return 0;
    }
    const char *library = elden_compat_resolve_target_library(imgp, false);
    if (library == NULL && !elden_compat_env_has_internal_dyld(imgp)) {
        return 0;
    }

    static const char prefix[] = "DYLD_INSERT_LIBRARIES=";
    const size_t prefix_len = sizeof(prefix) - 1U;
    const size_t env_span = (size_t)(imgp->ip_strendp - imgp->ip_endargv);
    const size_t lib_len = (library != NULL) ? strlen(library) : 0U;
    const size_t capacity = env_span + sizeof(prefix) + lib_len + 2U;
    char *value = kalloc_data(capacity, Z_WAITOK);
    if (value == NULL) {
        return ENOMEM;
    }
    memcpy(value, prefix, sizeof(prefix));

    char *entry = imgp->ip_endargv;
    while (entry < imgp->ip_strendp) {
        const size_t size = strlen(entry) + 1U;
        if (strncmp(entry, prefix, prefix_len) != 0) {
            entry += size;
            continue;
        }
        /* Scrub any inherited internal libElden*.dylib tokens so child processes
         * and 3rd-party apps never inherit parent daemon injections. */
        elden_compat_append_filtered_tokens(value, capacity, prefix_len, entry + prefix_len);
        memmove(entry, entry + size, (size_t)(imgp->ip_strendp - entry) - size);
        imgp->ip_strendp -= size;
        imgp->ip_strspace += size;
        imgp->ip_argspace += size + pointer_size;
        imgp->ip_envc--;
    }

    if (library != NULL && !elden_compat_env_list_contains(value + prefix_len, library)) {
        if (value[prefix_len] != '\0') {
            strlcat(value, ":", capacity);
        }
        strlcat(value, library, capacity);
    }

    if (value[prefix_len] == '\0') {
        kfree_data(value, capacity);
        return 0;
    }

    int error = exec_add_user_string(imgp, CAST_USER_ADDR_T(value), UIO_SYSSPACE, TRUE);
    kfree_data(value, capacity);
    if (error != 0) {
        return error;
    }
    if (imgp->ip_argspace < pointer_size) {
        return E2BIG;
    }
    imgp->ip_argspace -= pointer_size;
    imgp->ip_envc++;
    return 0;
}

static void
elden_compat_mark_proc(proc_t p, struct image_params *imgp)
{
    if (p == PROC_NULL) {
        return;
    }
    const bool is_platform = csproc_get_platform_binary(p) != 0;
    const bool enable = is_platform &&
        (elden_compat_resolve_target_library(imgp, !is_platform) != NULL);

    proc_lock(p);
    if (enable) {
        p->p_lflag |= ELDEN_P_LCOMPAT;
    } else {
        p->p_lflag &= ~ELDEN_P_LCOMPAT;
    }
    proc_unlock(p);
}
