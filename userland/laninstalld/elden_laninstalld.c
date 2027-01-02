// SPDX-License-Identifier: MIT
// Minimal LAN-only HTTP IPA stream installer for Y700 Elden (~35 KB Mach-O).
// Streams pre-unpacked app files over LAN TCP into /private/var/containers/Bundle/Application/<UUID>/,
// registers with /usr/libexec/elden-appregd (uid 501), and triggers /usr/libexec/elden-fairplayd sync-apps.

#include <arpa/inet.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <unistd.h>
#include <CoreFoundation/CoreFoundation.h>
#include <limits.h>
#include <strings.h>
#include <sys/time.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <mach-o/loader.h>
#include <mach-o/dyld_images.h>
#include <dispatch/dispatch.h>

/* Minimal Darwin PF_ROUTE ABI for iPhoneOS SDK (net/route.h omitted from iOS SDK) */
#ifndef NET_RT_DUMP
#define NET_RT_DUMP 1
#endif
#ifndef RTM_VERSION
#define RTM_VERSION 5
#endif
#ifndef RTM_ADD
#define RTM_ADD 0x1
#endif
#ifndef RTF_UP
#define RTF_UP 0x1
#endif
#ifndef RTF_GATEWAY
#define RTF_GATEWAY 0x2
#endif
#ifndef RTF_STATIC
#define RTF_STATIC 0x800
#endif
#ifndef RTA_DST
#define RTA_DST 0x1
#endif
#ifndef RTA_GATEWAY
#define RTA_GATEWAY 0x2
#endif
#ifndef RTA_NETMASK
#define RTA_NETMASK 0x4
#endif
#define RTAX_DST 0
#define RTAX_GATEWAY 1
#define RTAX_NETMASK 2
#define RTAX_MAX 8
struct elden_rt_metrics { uint32_t rmx_locks, rmx_mtu, rmx_hopcount; int32_t rmx_expire; uint32_t rmx_recvpipe, rmx_sendpipe, rmx_ssthresh, rmx_rtt, rmx_rttvar, rmx_pksent, rmx_state, rmx_filler[3]; };
struct elden_rt_msghdr {
    uint16_t rtm_msglen; uint8_t rtm_version, rtm_type;
    uint16_t rtm_index; int32_t rtm_flags, rtm_addrs;
    pid_t rtm_pid; int32_t rtm_seq, rtm_errno, rtm_use;
    uint32_t rtm_inits; struct elden_rt_metrics rtm_rmx;
};
typedef const void *EldenSCDynamicStoreRef;
typedef EldenSCDynamicStoreRef (*fn_SCDynamicStoreCreate)(CFAllocatorRef, CFStringRef, void *, void *);
typedef CFPropertyListRef (*fn_SCDynamicStoreCopyValue)(EldenSCDynamicStoreRef, CFStringRef);
typedef CFArrayRef (*fn_SCDynamicStoreCopyKeyList)(EldenSCDynamicStoreRef, CFStringRef);
typedef Boolean (*fn_SCDynamicStoreSetValue)(EldenSCDynamicStoreRef, CFStringRef, CFPropertyListRef);
typedef Boolean (*fn_SCDynamicStoreNotifyValue)(EldenSCDynamicStoreRef, CFStringRef);
typedef Boolean (*fn_SCDynamicStoreRemoveValue)(EldenSCDynamicStoreRef, CFStringRef);

static void append_fmt(char *out, size_t cap, size_t *pos, const char *fmt, ...) {
    if (!out || !pos || *pos + 1 >= cap) return;
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(out + *pos, cap - *pos, fmt, ap);
    va_end(ap);
    if (n <= 0) return;
    size_t avail = cap - *pos - 1;
    *pos += ((size_t)n > avail) ? avail : (size_t)n;
}

static pthread_mutex_t g_store_log_mu = PTHREAD_MUTEX_INITIALIZER;
static char g_store_log_ring[65536];
static size_t g_store_log_len = 0;

static const char *const kStoreLogRedactTokens[] = {
    "passwordToken", "X-Apple-GS-Token", "X-Token",
    "Cookie", "Set-Cookie", "Authorization",
    "dsid", "X-Dsid", "pwd",
};

static void store_log_ring_append_bytes(const char *s, size_t n) {
    if (!s || n == 0) return;
    if (n > sizeof(g_store_log_ring)) {
        s += (n - sizeof(g_store_log_ring));
        n = sizeof(g_store_log_ring);
    }
    if (g_store_log_len + n > sizeof(g_store_log_ring)) {
        size_t drop = (g_store_log_len + n) - sizeof(g_store_log_ring);
        if (drop >= g_store_log_len) {
            g_store_log_len = 0;
        } else {
            memmove(g_store_log_ring, g_store_log_ring + drop, g_store_log_len - drop);
            g_store_log_len -= drop;
        }
    }
    memcpy(g_store_log_ring + g_store_log_len, s, n);
    g_store_log_len += n;
}

#define APPS_ROOT "/private/var/containers/Bundle/Application"
#define LEGACY_APPS_ROOT "/private/var/elden/Apps"
#define USER_CRED_PATH "/private/var/db/elden-user.cred"
#define CRED_DIR_PATH "/private/var/db/elden-fp-creds"
#define DEFAULT_CRED_PATH "/usr/libexec/TestFlight.cred"
#define DATA_CONTAINERS_ROOT "/private/var/mobile/Containers/Data/Application"
#define DCIM_ROOT "/private/var/mobile/Media/DCIM/100APPLE"
#define DIAG_UDP_PORT 17778
static void *g_iokit_h = NULL;
extern pthread_mutex_t g_diag_mu;
extern char g_diag_buf[65536];
extern size_t g_diag_len;
#define APPREGD_PATH "/usr/libexec/elden-appregd"
#define FAIRPLAYD_PATH "/usr/libexec/elden-fairplayd-sync"
#define MANIFEST_PATH "/private/var/db/elden-fairplayd-manifest.json"
#define FPDEC_PATH "/usr/libexec/fpdec_y700"
#define DEV_PATH "/dev/elden_fp"
#define LISTEN_PORT 17777

static pthread_mutex_t g_install_mu = PTHREAD_MUTEX_INITIALIZER;

static void console_log(const char *fmt, ...) {
    char buf[1024];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n <= 0) return;
    int fd = open("/dev/console", O_WRONLY | O_NONBLOCK);
    if (fd >= 0) {
        (void)write(fd, buf, (size_t)(n < (int)sizeof(buf) ? n : (int)sizeof(buf) - 1));
        close(fd);
    }
}

static void get_local_ipv4s(char *out, size_t cap) {
    out[0] = '\0';
    struct ifaddrs *ifas = NULL;
    if (getifaddrs(&ifas) != 0) return;
    size_t pos = 0;
    for (struct ifaddrs *ifa = ifas; ifa; ifa = ifa->ifa_next) {
        if (!ifa->ifa_addr || ifa->ifa_addr->sa_family != AF_INET) continue;
        struct sockaddr_in *sin = (struct sockaddr_in *)ifa->ifa_addr;
        char ip[INET_ADDRSTRLEN];
        if (!inet_ntop(AF_INET, &sin->sin_addr, ip, sizeof(ip))) continue;
        if (strcmp(ip, "127.0.0.1") == 0) continue;
        if (pos > 0 && pos + 1 < cap) out[pos++] = ',';
        size_t len = strlen(ip);
        if (pos + len < cap) {
            memcpy(out + pos, ip, len);
            pos += len;
            out[pos] = '\0';
        }
    }
    freeifaddrs(ifas);
}

static void *ip_announcer_thread(void *arg) {
    (void)arg;
    char ips[256];
    for (int i = 0; i < 30; i++) {
        get_local_ipv4s(ips, sizeof(ips));
        if (ips[0] != '\0') {
            console_log("ELDEN_LANINSTALLD_IP port=%d ips=%s\n", LISTEN_PORT, ips);
            return NULL;
        }
        sleep(2);
    }
    return NULL;
}

static int read_exact(int fd, void *buf, size_t n) {
    uint8_t *p = (uint8_t *)buf;
    size_t got = 0;
    while (got < n) {
        ssize_t r = read(fd, p + got, n - got);
        if (r <= 0) {
            if (r < 0 && errno == EINTR) continue;
            return -1;
        }
        got += (size_t)r;
    }
    return 0;
}

static int write_all(int fd, const void *buf, size_t n) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t sent = 0;
    while (sent < n) {
        ssize_t w = write(fd, p + sent, n - sent);
        if (w <= 0) {
            if (w < 0 && errno == EINTR) continue;
            return -1;
        }
        sent += (size_t)w;
    }
    return 0;
}

static void send_http_json(int fd, int code, const char *status, const char *json) {
    char hdr[512];
    size_t blen = strlen(json);
    int hlen = snprintf(hdr, sizeof(hdr),
        "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
        code, status, blen);
    if (hlen > 0) (void)write_all(fd, hdr, (size_t)hlen);
    (void)write_all(fd, json, blen);
}

static int mkdir_p_err(const char *path, mode_t mode, int chown_mobile, char *fail_path, size_t fail_cap) {
    char tmp[1024];
    size_t len = strlen(path);
    if (len == 0 || len >= sizeof(tmp)) {
        errno = ENAMETOOLONG;
        if (fail_path && fail_cap) snprintf(fail_path, fail_cap, "%s", path ? path : "");
        return -1;
    }
    memcpy(tmp, path, len + 1);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            struct stat st;
            if (stat(tmp, &st) != 0) {
                if (mkdir(tmp, mode) != 0 && errno != EEXIST) {
                    int e = errno;
                    if (fail_path && fail_cap) snprintf(fail_path, fail_cap, "%s", tmp);
                    errno = e;
                    return -1;
                }
                if (chown_mobile) (void)lchown(tmp, 501, 501);
            }
            *p = '/';
        }
    }
    struct stat st;
    if (stat(tmp, &st) != 0) {
        if (mkdir(tmp, mode) != 0 && errno != EEXIST) {
            int e = errno;
            if (fail_path && fail_cap) snprintf(fail_path, fail_cap, "%s", tmp);
            errno = e;
            return -1;
        }
        if (chown_mobile) (void)lchown(tmp, 501, 501);
    }
    if (stat(tmp, &st) == 0 && S_ISDIR(st.st_mode)) return 0;
    if (fail_path && fail_cap) snprintf(fail_path, fail_cap, "%s", tmp);
    return -1;
}

static int mkdir_p(const char *path, mode_t mode, int chown_mobile) {
    return mkdir_p_err(path, mode, chown_mobile, NULL, 0);
}

static int rm_rf_rc(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0) {
        return (errno == ENOENT) ? 0 : -1;
    }
    int rc = 0;
    if (S_ISDIR(st.st_mode)) {
        (void)chmod(path, 0755);
        DIR *d = opendir(path);
        if (d) {
            struct dirent *e;
            char child[1024];
            while ((e = readdir(d)) != NULL) {
                if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0) continue;
                if (snprintf(child, sizeof(child), "%s/%s", path, e->d_name) < (int)sizeof(child)) {
                    if (rm_rf_rc(child) != 0) rc = -1;
                } else {
                    rc = -1;
                }
            }
            closedir(d);
        } else {
            rc = -1;
        }
        if (rmdir(path) != 0 && errno != ENOENT) rc = -1;
    } else {
        if (unlink(path) != 0 && errno != ENOENT) rc = -1;
    }
    return rc;
}

static void rm_rf(const char *path) {
    (void)rm_rf_rc(path);
}

/* Parse XML or binary plist (bplist00) via CoreFoundation and extract a string value for key. */
static int plist_copy_string_key(const char *plist_path, const char *key, char *out, size_t cap) {
    if (!plist_path || !key || !out || cap == 0) return -1;
    out[0] = '\0';
    int fd = open(plist_path, O_RDONLY);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size <= 0 || st.st_size > 2 * 1024 * 1024) {
        close(fd);
        return -1;
    }
    uint8_t *buf = (uint8_t *)malloc((size_t)st.st_size);
    if (!buf) {
        close(fd);
        return -1;
    }
    ssize_t n = read(fd, buf, (size_t)st.st_size);
    close(fd);
    if (n <= 0) {
        free(buf);
        return -1;
    }
    CFDataRef data = CFDataCreateWithBytesNoCopy(kCFAllocatorDefault, buf, n, kCFAllocatorNull);
    if (!data) {
        free(buf);
        return -1;
    }
    CFPropertyListRef plist = CFPropertyListCreateWithData(kCFAllocatorDefault, data, kCFPropertyListImmutable, NULL, NULL);
    CFRelease(data);
    free(buf);
    if (!plist) return -1;
    int found = -1;
    if (CFGetTypeID(plist) == CFDictionaryGetTypeID()) {
        CFStringRef cf_key = CFStringCreateWithCString(kCFAllocatorDefault, key, kCFStringEncodingUTF8);
        if (cf_key) {
            CFTypeRef val = CFDictionaryGetValue((CFDictionaryRef)plist, cf_key);
            if (val && CFGetTypeID(val) == CFStringGetTypeID()) {
                if (CFStringGetCString((CFStringRef)val, out, (CFIndex)cap, kCFStringEncodingUTF8) && out[0] != '\0') {
                    found = 0;
                }
            }
            CFRelease(cf_key);
        }
    }
    CFRelease(plist);
    return found;
}

static int container_matches_bundle_id(const char *container_dir, const char *bundle_id, const char *app_name,
                                       char *matched_via, size_t via_cap) {
    if (!container_dir || !bundle_id || !bundle_id[0]) return 0;
    char meta[1024], id_val[256];
    if (snprintf(meta, sizeof(meta), "%s/.com.apple.mobile_container_manager.metadata.plist", container_dir) < (int)sizeof(meta)) {
        if (plist_copy_string_key(meta, "MCMMetadataIdentifier", id_val, sizeof(id_val)) == 0 &&
            strcmp(id_val, bundle_id) == 0) {
            if (matched_via && via_cap) snprintf(matched_via, via_cap, "mcm_plist");
            return 1;
        }
    }
    DIR *ad = opendir(container_dir);
    if (ad) {
        struct dirent *ae;
        while ((ae = readdir(ad)) != NULL) {
            size_t nlen = strlen(ae->d_name);
            if (nlen <= 4 || strcmp(ae->d_name + nlen - 4, ".app") != 0) continue;
            char info_p[1024];
            if (snprintf(info_p, sizeof(info_p), "%s/%s/Info.plist", container_dir, ae->d_name) < (int)sizeof(info_p)) {
                if (plist_copy_string_key(info_p, "CFBundleIdentifier", id_val, sizeof(id_val)) == 0 &&
                    strcmp(id_val, bundle_id) == 0) {
                    closedir(ad);
                    if (matched_via && via_cap) snprintf(matched_via, via_cap, "info_plist");
                    return 1;
                }
            }
        }
        closedir(ad);
    }
    if (app_name && app_name[0]) {
        char app_p[1024];
        struct stat st;
        if (snprintf(app_p, sizeof(app_p), "%s/%s", container_dir, app_name) < (int)sizeof(app_p) &&
            stat(app_p, &st) == 0 && S_ISDIR(st.st_mode)) {
            char info_p[1024];
            if (snprintf(info_p, sizeof(info_p), "%s/Info.plist", app_p) < (int)sizeof(info_p) &&
                plist_copy_string_key(info_p, "CFBundleIdentifier", id_val, sizeof(id_val)) != 0) {
                if (matched_via && via_cap) snprintf(matched_via, via_cap, "app_name_fallback");
                return 1;
            }
        }
    }
    return 0;
}

static void json_escape(const char *src, char *dst, size_t cap);

static int find_data_container(const char *bundle_id, char *out_dir, size_t cap) {
    if (!bundle_id || !bundle_id[0]) return -1;
    const char *root = "/private/var/mobile/Containers/Data/Application";
    DIR *d = opendir(root);
    if (!d) return -1;
    struct dirent *e;
    int found = -1;
    while ((e = readdir(d)) != NULL) {
        if (e->d_name[0] == '.') continue;
        char meta[1024], id_val[256];
        snprintf(meta, sizeof(meta), "%s/%s/.com.apple.mobile_container_manager.metadata.plist", root, e->d_name);
        if (plist_copy_string_key(meta, "MCMMetadataIdentifier", id_val, sizeof(id_val)) == 0 &&
            strcmp(id_val, bundle_id) == 0) {
            snprintf(out_dir, cap, "%s/%s", root, e->d_name);
            found = 0;
            break;
        }
    }
    closedir(d);
    return found;
}

static void walk_data_container(const char *base, const char *rel, int depth, char *out, size_t cap, size_t *pos, int *first) {
    if (depth > 4 || *pos + 512 >= cap) return;
    char dirpath[1024];
    if (rel[0]) snprintf(dirpath, sizeof(dirpath), "%s/%s", base, rel);
    else snprintf(dirpath, sizeof(dirpath), "%s", base);
    DIR *d = opendir(dirpath);
    if (!d) return;
    struct dirent *e;
    while ((e = readdir(d)) != NULL && *pos + 512 < cap) {
        if (e->d_name[0] == '.') continue;
        char child_rel[768], child_full[1024];
        if (rel[0]) snprintf(child_rel, sizeof(child_rel), "%s/%s", rel, e->d_name);
        else snprintf(child_rel, sizeof(child_rel), "%s", e->d_name);
        snprintf(child_full, sizeof(child_full), "%s/%s", base, child_rel);
        struct stat st;
        if (lstat(child_full, &st) != 0) continue;
        if (S_ISDIR(st.st_mode)) {
            walk_data_container(base, child_rel, depth + 1, out, cap, pos, first);
        } else if (S_ISREG(st.st_mode)) {
            char esc[1024];
            json_escape(child_rel, esc, sizeof(esc));
            append_fmt(out, cap, pos, "%s{\"path\":\"%s\",\"size\":%lld,\"mtime\":%lld}",
                *first ? "" : ",", esc, (long long)st.st_size, (long long)st.st_mtime);
            *first = 0;
        }
    }
    closedir(d);
}

static int remove_bundles_matching(const char *bundle_id, const char *app_name, const char *keep_uuid,
                                   int *out_removed, int *out_errors) {
    if (out_removed) *out_removed = 0;
    if (out_errors) *out_errors = 0;
    if (!bundle_id || !bundle_id[0]) return 0;
    const char *roots[2] = { APPS_ROOT, LEGACY_APPS_ROOT };
    for (int ri = 0; ri < 2; ri++) {
        DIR *d = opendir(roots[ri]);
        if (!d) continue;
        struct dirent *e;
        while ((e = readdir(d)) != NULL) {
            if (e->d_name[0] == '.') continue;
            if (ri == 0 && keep_uuid && keep_uuid[0] && strcmp(e->d_name, keep_uuid) == 0) continue;
            char dir[1024], via[32] = "";
            if (snprintf(dir, sizeof(dir), "%s/%s", roots[ri], e->d_name) >= (int)sizeof(dir)) continue;
            if (!container_matches_bundle_id(dir, bundle_id, app_name, via, sizeof(via))) continue;
            int rrc = rm_rf_rc(dir);
            console_log("ELDEN_LANINSTALLD remove_bundle id=%s root=%s uuid=%s via=%s rc=%d\n",
                bundle_id, ri == 0 ? "apps" : "legacy", e->d_name, via, rrc);
            if (rrc == 0) {
                if (out_removed) (*out_removed)++;
            } else {
                if (out_errors) (*out_errors)++;
            }
        }
        closedir(d);
    }
    return (out_errors && *out_errors > 0) ? -1 : 0;
}

static int remove_data_containers_matching(const char *bundle_id, int *out_data_removed, int *out_plugins_removed,
                                           int *out_errors) {
    if (out_data_removed) *out_data_removed = 0;
    if (out_plugins_removed) *out_plugins_removed = 0;
    if (out_errors) *out_errors = 0;
    if (!bundle_id || !bundle_id[0]) return 0;
    const char *roots[2] = {
        "/private/var/mobile/Containers/Data/Application",
        "/private/var/mobile/Containers/Data/PluginKitPlugin"
    };
    size_t blen = strlen(bundle_id);
    for (int ri = 0; ri < 2; ri++) {
        DIR *d = opendir(roots[ri]);
        if (!d) continue;
        struct dirent *e;
        while ((e = readdir(d)) != NULL) {
            if (e->d_name[0] == '.') continue;
            char dir[1024], meta[1024], id_val[256];
            if (snprintf(dir, sizeof(dir), "%s/%s", roots[ri], e->d_name) >= (int)sizeof(dir)) continue;
            if (snprintf(meta, sizeof(meta), "%s/.com.apple.mobile_container_manager.metadata.plist", dir) >= (int)sizeof(meta)) continue;
            if (plist_copy_string_key(meta, "MCMMetadataIdentifier", id_val, sizeof(id_val)) != 0) continue;
            int match = (ri == 0)
                ? (strcmp(id_val, bundle_id) == 0)
                : (strcmp(id_val, bundle_id) == 0 || (strncmp(id_val, bundle_id, blen) == 0 && id_val[blen] == '.'));
            if (!match) continue;
            int rrc = rm_rf_rc(dir);
            console_log("ELDEN_LANINSTALLD remove_data id=%s kind=%s uuid=%s mcm_id=%s rc=%d\n",
                bundle_id, ri == 0 ? "app" : "plugin", e->d_name, id_val, rrc);
            if (rrc == 0) {
                if (ri == 0 && out_data_removed) (*out_data_removed)++;
                if (ri == 1 && out_plugins_removed) (*out_plugins_removed)++;
            } else {
                if (out_errors) (*out_errors)++;
            }
        }
        closedir(d);
    }
    return (out_errors && *out_errors > 0) ? -1 : 0;
}

static void gen_uuid_upper(char out[37]) {
    uint8_t b[16];
    arc4random_buf(b, sizeof(b));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    snprintf(out, 37,
        "%02X%02X%02X%02X-%02X%02X-%02X%02X-%02X%02X-%02X%02X%02X%02X%02X%02X",
        b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7],
        b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
}

static int run_cmd_capture(char *const argv[], int as_mobile, char *out, size_t out_cap) {
    out[0] = '\0';
    int pfd[2];
    if (pipe(pfd) != 0) return -1;
    pid_t pid = fork();
    if (pid < 0) {
        close(pfd[0]); close(pfd[1]);
        return -1;
    }
    if (pid == 0) {
        close(pfd[0]);
        dup2(pfd[1], STDOUT_FILENO);
        dup2(pfd[1], STDERR_FILENO);
        close(pfd[1]);
        if (as_mobile) {
            (void)setgid(501);
            (void)setuid(501);
            setenv("HOME", "/private/var/mobile", 1);
            setenv("USER", "mobile", 1);
        }
        execv(argv[0], argv);
        _exit(127);
    }
    close(pfd[1]);
    size_t pos = 0;
    while (pos + 1 < out_cap) {
        ssize_t r = read(pfd[0], out + pos, out_cap - 1 - pos);
        if (r <= 0) break;
        pos += (size_t)r;
    }
    out[pos] = '\0';
    close(pfd[0]);
    int status = 0;
    waitpid(pid, &status, 0);
    return WIFEXITED(status) ? WEXITSTATUS(status) : -2;
}

static int has_nonempty_cred_dir(void) {
    DIR *d = opendir(CRED_DIR_PATH);
    if (!d) return 0;
    int found = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (e->d_name[0] == '.') continue;
        size_t nl = strlen(e->d_name);
        if (nl >= 4 && strcmp(e->d_name + nl - 4, ".tmp") == 0) continue;
        found = 1;
        break;
    }
    closedir(d);
    return found;
}

static const char *active_cred_path(void) {
    if (has_nonempty_cred_dir())
        return CRED_DIR_PATH;
    struct stat st;
    if (stat(USER_CRED_PATH, &st) == 0 && S_ISREG(st.st_mode) && st.st_size > 0)
        return USER_CRED_PATH;
    return DEFAULT_CRED_PATH;
}

static int write_file_atomic(const char *dst_path, const uint8_t *buf, size_t len) {
    char tmp_path[512];
    snprintf(tmp_path, sizeof(tmp_path), "%s.tmp.%d", dst_path, (int)getpid());
    int fd = open(tmp_path, O_CREAT | O_WRONLY | O_TRUNC | O_NOFOLLOW, 0600);
    if (fd < 0) return -1;
    if (write_all(fd, buf, len) != 0 || fsync(fd) != 0) {
        close(fd);
        (void)unlink(tmp_path);
        return -1;
    }
    if (close(fd) != 0) {
        (void)unlink(tmp_path);
        return -1;
    }
    if (rename(tmp_path, dst_path) != 0) {
        (void)unlink(tmp_path);
        return -1;
    }
    return 0;
}

static void url_decode(const char *src, char *dst, size_t cap) {
    size_t i = 0;
    while (*src && i + 1 < cap) {
        if (*src == '%' && src[1] && src[2]) {
            char hx[3] = { src[1], src[2], 0 };
            dst[i++] = (char)strtol(hx, NULL, 16);
            src += 3;
        } else if (*src == '+') {
            dst[i++] = ' ';
            src++;
        } else {
            dst[i++] = *src++;
        }
    }
    dst[i] = '\0';
}

static void get_query_param(const char *query, const char *key, char *dst, size_t cap) {
    dst[0] = '\0';
    if (!query) return;
    size_t klen = strlen(key);
    const char *p = query;
    while (*p) {
        const char *amp = strchr(p, '&');
        size_t seg = amp ? (size_t)(amp - p) : strlen(p);
        if (seg > klen + 1 && strncmp(p, key, klen) == 0 && p[klen] == '=') {
            char raw[256];
            size_t vlen = seg - klen - 1;
            if (vlen >= sizeof(raw)) vlen = sizeof(raw) - 1;
            memcpy(raw, p + klen + 1, vlen);
            raw[vlen] = '\0';
            url_decode(raw, dst, cap);
            return;
        }
        if (!amp) break;
        p = amp + 1;
    }
}

static void json_escape(const char *src, char *dst, size_t cap) {
    size_t j = 0;
    for (size_t i = 0; src[i] && j + 2 < cap; i++) {
        unsigned char c = (unsigned char)src[i];
        if (c == '"' || c == '\\') { dst[j++] = '\\'; dst[j++] = (char)c; }
        else if (c == '\n') { dst[j++] = '\\'; dst[j++] = 'n'; }
        else if (c == '\r') { dst[j++] = '\\'; dst[j++] = 'r'; }
        else if (c < 0x20) { dst[j++] = ' '; }
        else { dst[j++] = (char)c; }
    }
    dst[j] = '\0';
}



static int find_first_sinf(const char *sc_info_dir, char *out_path, size_t cap) {
    DIR *d = opendir(sc_info_dir);
    if (!d) return -1;
    struct dirent *e;
    int found = -1;
    while ((e = readdir(d)) != NULL) {
        size_t n = strlen(e->d_name);
        if (n > 5 && strcmp(e->d_name + n - 5, ".sinf") == 0) {
            if (snprintf(out_path, cap, "%s/%s", sc_info_dir, e->d_name) < (int)cap) {
                found = 0;
                break;
            }
        }
    }
    closedir(d);
    return found;
}

static int dir_has_cred_files(const char *dir_path) {
    DIR *d = opendir(dir_path);
    if (!d) return 0;
    struct dirent *e;
    int has = 0;
    while ((e = readdir(d)) != NULL) {
        size_t n = strlen(e->d_name);
        if (n > 5 && strcmp(e->d_name + n - 5, ".cred") == 0) {
            has = 1;
            break;
        }
    }
    closedir(d);
    return has;
}

static int fpdec_register_one(const char *macho, const char *sinf, const char *supf, char *log_out, size_t log_cap) {
    const char *cred_arg = active_cred_path();
    char out1[256] = {0};
    int rc = -1;
    if (dir_has_cred_files(CRED_DIR_PATH) && dir_has_cred_files("/private/var/db/unixnu-auth/fairplay")) {
        char *argv[] = {
            FPDEC_PATH, "register", (char *)macho, (char *)sinf, (char *)supf,
            (char *)cred_arg, "--cred-dir", CRED_DIR_PATH,
            "--cred-dir", "/private/var/db/unixnu-auth/fairplay",
            "--replace", "--dev", DEV_PATH, NULL
        };
        rc = run_cmd_capture(argv, 0, out1, sizeof(out1));
    } else if (dir_has_cred_files(CRED_DIR_PATH)) {
        char *argv[] = {
            FPDEC_PATH, "register", (char *)macho, (char *)sinf, (char *)supf,
            (char *)cred_arg, "--cred-dir", CRED_DIR_PATH, "--replace", "--dev", DEV_PATH, NULL
        };
        rc = run_cmd_capture(argv, 0, out1, sizeof(out1));
    } else {
        char *argv[] = {
            FPDEC_PATH, "register", (char *)macho, (char *)sinf, (char *)supf,
            (char *)cred_arg, "--replace", "--dev", DEV_PATH, NULL
        };
        rc = run_cmd_capture(argv, 0, out1, sizeof(out1));
    }
    if (rc != 0 && dir_has_cred_files("/private/var/db/unixnu-auth/fairplay")) {
        char out2[256] = {0};
        char *argv2[] = {
            FPDEC_PATH, "register", (char *)macho, (char *)sinf, (char *)supf,
            "/private/var/db/unixnu-auth/fairplay", "--replace", "--dev", DEV_PATH, NULL
        };
        int rc2 = run_cmd_capture(argv2, 0, out2, sizeof(out2));
        if (rc2 == 0) {
            rc = 0;
            snprintf(out1, sizeof(out1), "%s", out2);
        }
    }
    if (log_out && log_cap > 0) snprintf(log_out, log_cap, "%s", out1);
    return rc;
}

static void sanitize_sync_msg(const char *src, char *dst, size_t cap) {
    if (!dst || cap == 0) return;
    size_t j = 0;
    for (size_t i = 0; src && src[i] && j + 1 < cap; i++) {
        unsigned char c = (unsigned char)src[i];
        if (c == '\r' || c == '\n') break;
        /* Keep printable ASCII only; redact long hex blobs / secrets defensively. */
        if (c >= 0x20 && c < 0x7f && c != '"' && c != '\\') dst[j++] = (char)c;
        else dst[j++] = ' ';
    }
    dst[j] = '\0';
}

static int sync_bundle_dir_supfs(const char *bundle_dir, const char *fallback_sinf,
                                 int *scanned, int *ok_cnt, int *skip_cnt, int *fail_cnt,
                                 char *fail_buf, size_t fail_cap) {
    char sc_dir[1024], local_sinf[1024] = {0};
    if (snprintf(sc_dir, sizeof(sc_dir), "%s/SC_Info", bundle_dir) >= (int)sizeof(sc_dir)) return 0;
    const char *use_sinf = fallback_sinf;
    if (find_first_sinf(sc_dir, local_sinf, sizeof(local_sinf)) == 0) use_sinf = local_sinf;
    if (!use_sinf || !use_sinf[0]) return 0;

    char exec_name[256] = {0}, info_path[1024];
    if (snprintf(info_path, sizeof(info_path), "%s/Info.plist", bundle_dir) < (int)sizeof(info_path)) {
        (void)plist_copy_string_key(info_path, "CFBundleExecutable", exec_name, sizeof(exec_name));
    }
    DIR *sd = opendir(sc_dir);
    if (!sd) return 0;
    struct dirent *se;
    while ((se = readdir(sd)) != NULL) {
        size_t n = strlen(se->d_name);
        if (n <= 5 || strcmp(se->d_name + n - 5, ".supf") != 0) continue;
        char stem[256];
        size_t sl = n - 5;
        if (sl == 0 || sl >= sizeof(stem)) continue;
        memcpy(stem, se->d_name, sl);
        stem[sl] = '\0';
        char supf_path[1024], macho_path[1024];
        if (snprintf(supf_path, sizeof(supf_path), "%s/%s", sc_dir, se->d_name) >= (int)sizeof(supf_path)) continue;
        if (snprintf(macho_path, sizeof(macho_path), "%s/%s", bundle_dir, stem) >= (int)sizeof(macho_path)) continue;
        struct stat mst;
        if (stat(macho_path, &mst) != 0 || !S_ISREG(mst.st_mode)) {
            if (exec_name[0] && snprintf(macho_path, sizeof(macho_path), "%s/%s", bundle_dir, exec_name) < (int)sizeof(macho_path) &&
                stat(macho_path, &mst) == 0 && S_ISREG(mst.st_mode)) {
                /* matched via CFBundleExecutable */
            } else {
                continue;
            }
        }
        (*scanned)++;
        char rlog[256] = {0};
        int rrc = fpdec_register_one(macho_path, use_sinf, supf_path, rlog, sizeof(rlog));
        if (rrc == 0) {
            (*ok_cnt)++;
        } else {
            const char *bname = strrchr(bundle_dir, '/');
            bname = bname ? (bname + 1) : bundle_dir;
            char clean_msg[128] = {0};
            sanitize_sync_msg(rlog, clean_msg, sizeof(clean_msg));
            if (strstr(clean_msg, "no_encrypted_slice") != NULL) {
                if (skip_cnt) (*skip_cnt)++;
                console_log("ELDEN_LANINSTALLD native_sync_skip bundle=%s stem=%s msg=%s\n",
                            bname, stem, clean_msg);
                continue;
            }
            (*fail_cnt)++;
            console_log("ELDEN_LANINSTALLD native_sync_fail bundle=%s stem=%s rc=%d msg=%s\n",
                        bname, stem, rrc, clean_msg[0] ? clean_msg : "(empty)");
            if (fail_buf && fail_cap > 0) {
                size_t cur = strlen(fail_buf);
                if (cur + 1 < fail_cap) {
                    (void)snprintf(fail_buf + cur, fail_cap - cur,
                                   "%s%s:%s(rc=%d:%s)",
                                   cur ? "," : "", bname, stem, rrc,
                                   clean_msg[0] ? clean_msg : "err");
                }
            }
        }
    }
    closedir(sd);
    return 0;
}

static int sync_apps_native(char *out, size_t out_cap) {
    int scanned = 0, ok_cnt = 0, skip_cnt = 0, fail_cnt = 0;
    char fail_buf[512] = {0};
    DIR *ad = opendir(APPS_ROOT);
    if (!ad) {
        if (out && out_cap > 0) snprintf(out, out_cap, "native_sync opendir_err=%d", errno);
        return -1;
    }
    struct dirent *ae;
    while ((ae = readdir(ad)) != NULL) {
        if (ae->d_name[0] == '.') continue;
        char udir[512];
        if (snprintf(udir, sizeof(udir), "%s/%s", APPS_ROOT, ae->d_name) >= (int)sizeof(udir)) continue;
        DIR *bd = opendir(udir);
        if (!bd) continue;
        struct dirent *be;
        while ((be = readdir(bd)) != NULL) {
            size_t bl = strlen(be->d_name);
            if (bl < 5 || strcmp(be->d_name + bl - 4, ".app") != 0) continue;
            char app_dir[768], app_sc[1024], parent_sinf[1024] = {0};
            if (snprintf(app_dir, sizeof(app_dir), "%s/%s", udir, be->d_name) >= (int)sizeof(app_dir)) continue;
            if (snprintf(app_sc, sizeof(app_sc), "%s/SC_Info", app_dir) < (int)sizeof(app_sc)) {
                (void)find_first_sinf(app_sc, parent_sinf, sizeof(parent_sinf));
            }
            (void)sync_bundle_dir_supfs(app_dir, parent_sinf, &scanned, &ok_cnt, &skip_cnt, &fail_cnt, fail_buf, sizeof(fail_buf));
            static const char *const kSubDirs[] = { "Frameworks", "PlugIns", NULL };
            for (int si = 0; kSubDirs[si]; si++) {
                char sdir[896];
                if (snprintf(sdir, sizeof(sdir), "%s/%s", app_dir, kSubDirs[si]) >= (int)sizeof(sdir)) continue;
                DIR *subd = opendir(sdir);
                if (!subd) continue;
                struct dirent *sube;
                while ((sube = readdir(subd)) != NULL) {
                    if (sube->d_name[0] == '.') continue;
                    size_t el = strlen(sube->d_name);
                    int is_fw = (el > 10 && strcmp(sube->d_name + el - 10, ".framework") == 0);
                    int is_ext = (el > 6 && strcmp(sube->d_name + el - 6, ".appex") == 0);
                    if (!is_fw && !is_ext) continue;
                    char bsub[1024];
                    if (snprintf(bsub, sizeof(bsub), "%s/%s", sdir, sube->d_name) >= (int)sizeof(bsub)) continue;
                    (void)sync_bundle_dir_supfs(bsub, parent_sinf, &scanned, &ok_cnt, &skip_cnt, &fail_cnt, fail_buf, sizeof(fail_buf));
                }
                closedir(subd);
            }
        }
        closedir(bd);
    }
    closedir(ad);
    console_log("ELDEN_LANINSTALLD native_sync scanned=%d ok=%d skip=%d fail=%d\n", scanned, ok_cnt, skip_cnt, fail_cnt);
    if (out && out_cap > 0) {
        if (fail_buf[0]) {
            snprintf(out, out_cap, "native_sync scanned=%d ok=%d skip=%d fail=%d fails=[%s]",
                     scanned, ok_cnt, skip_cnt, fail_cnt, fail_buf);
        } else {
            snprintf(out, out_cap, "native_sync scanned=%d ok=%d skip=%d fail=%d", scanned, ok_cnt, skip_cnt, fail_cnt);
        }
    }
    return (fail_cnt == 0) ? 0 : 1;
}

static int run_sync_apps(char *out, size_t out_cap) {
    /* Always use native C scanner so a stale /usr/libexec/elden-fairplayd-sync on
     * persistent Data (rejected by AMFI with rc=-2) can never block registration. */
    return sync_apps_native(out, out_cap);
}

/* === Merged Mainline H39c Game/UI/Perfetto Diag Helpers === */
static CFDictionaryRef read_plist_dict(const char *path, size_t max_bytes) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0 || (size_t)st.st_size > max_bytes) {
        close(fd);
        return NULL;
    }
    size_t sz = (size_t)st.st_size;
    uint8_t *buf = (uint8_t *)malloc(sz);
    if (!buf) { close(fd); return NULL; }
    size_t got = 0;
    while (got < sz) {
        ssize_t r = read(fd, buf + got, sz - got);
        if (r <= 0) break;
        got += (size_t)r;
    }
    close(fd);
    if (got != sz) { free(buf); return NULL; }
    CFDataRef data = CFDataCreate(kCFAllocatorDefault, buf, (CFIndex)sz);
    free(buf);
    if (!data) return NULL;
    CFPropertyListRef pl = CFPropertyListCreateWithData(kCFAllocatorDefault, data, kCFPropertyListImmutable, NULL, NULL);
    CFRelease(data);
    if (!pl || CFGetTypeID(pl) != CFDictionaryGetTypeID()) {
        if (pl) CFRelease(pl);
        return NULL;
    }
    return (CFDictionaryRef)pl;
}

static void append_dict_filtered_json(char *out, size_t cap, size_t *pos, CFDictionaryRef dict, int mode);

static void append_cf_json(char *out, size_t cap, size_t *pos, CFTypeRef v) {
    if (!v) { append_fmt(out, cap, pos, "null"); return; }
    CFTypeID tid = CFGetTypeID(v);
    if (tid == CFBooleanGetTypeID()) {
        append_fmt(out, cap, pos, CFBooleanGetValue((CFBooleanRef)v) ? "true" : "false");
    } else if (tid == CFNumberGetTypeID()) {
        long long lv = 0;
        double dv = 0.0;
        if (CFNumberIsFloatType((CFNumberRef)v) && CFNumberGetValue((CFNumberRef)v, kCFNumberDoubleType, &dv)) {
            append_fmt(out, cap, pos, "%.4f", dv);
        } else if (CFNumberGetValue((CFNumberRef)v, kCFNumberLongLongType, &lv)) {
            append_fmt(out, cap, pos, "%lld", lv);
        } else {
            append_fmt(out, cap, pos, "null");
        }
    } else if (tid == CFStringGetTypeID()) {
        char raw[512] = {0}, esc[1024] = {0};
        CFStringGetCString((CFStringRef)v, raw, sizeof(raw), kCFStringEncodingUTF8);
        json_escape(raw, esc, sizeof(esc));
        append_fmt(out, cap, pos, "\"%s\"", esc);
    } else if (tid == CFDataGetTypeID()) {
        const UInt8 *p = CFDataGetBytePtr((CFDataRef)v);
        CFIndex n = CFDataGetLength((CFDataRef)v);
        if (n > 64) n = 64;
        append_fmt(out, cap, pos, "\"");
        for (CFIndex i = 0; i < n; ++i) append_fmt(out, cap, pos, "%02x", p[i]);
        append_fmt(out, cap, pos, "\"");
    } else if (tid == CFArrayGetTypeID()) {
        CFIndex n = CFArrayGetCount((CFArrayRef)v);
        if (n > 32) n = 32;
        append_fmt(out, cap, pos, "[");
        for (CFIndex i = 0; i < n; ++i) {
            if (i) append_fmt(out, cap, pos, ",");
            append_cf_json(out, cap, pos, CFArrayGetValueAtIndex((CFArrayRef)v, i));
        }
        append_fmt(out, cap, pos, "]");
    } else if (tid == CFDictionaryGetTypeID()) {
        append_dict_filtered_json(out, cap, pos, (CFDictionaryRef)v, 2);
    } else {
        append_fmt(out, cap, pos, "\"<cf>\"");
    }
}

static void append_dict_keys_json(char *out, size_t cap, size_t *pos, CFDictionaryRef dict, const char *const *keys, size_t nkeys) {
    append_fmt(out, cap, pos, "{");
    int first = 1;
    for (size_t i = 0; dict && i < nkeys; ++i) {
        CFStringRef ks = CFStringCreateWithCString(kCFAllocatorDefault, keys[i], kCFStringEncodingUTF8);
        if (!ks) continue;
        const void *val = NULL;
        if (CFDictionaryGetValueIfPresent(dict, ks, &val)) {
            if (!first) append_fmt(out, cap, pos, ",");
            first = 0;
            append_fmt(out, cap, pos, "\"%s\":", keys[i]);
            append_cf_json(out, cap, pos, val);
        }
        CFRelease(ks);
    }
    append_fmt(out, cap, pos, "}");
}

typedef struct {
    char *out;
    size_t cap;
    size_t *pos;
    int first;
    int mode; /* 0 = Chamois/Stage/Window/SubType/Chip/Board/Product/Screen, 1 = SBChamois*, 2 = all */
} UxDictCtx;

static void ux_dict_cb(const void *key, const void *val, void *ctx_p) {
    UxDictCtx *c = (UxDictCtx *)ctx_p;
    if (*c->pos + 256 >= c->cap) return;
    if (CFGetTypeID(key) != CFStringGetTypeID()) return;
    char kbuf[256] = {0}, kesc[512] = {0};
    if (!CFStringGetCString((CFStringRef)key, kbuf, sizeof(kbuf), kCFStringEncodingUTF8)) return;
    int take = 0;
    if (c->mode == 2) take = 1;
    else if (c->mode == 1) take = (strstr(kbuf, "Chamois") != NULL || strstr(kbuf, "Stage") != NULL ||
                                   strstr(kbuf, "Window") != NULL || strstr(kbuf, "Zoom") != NULL ||
                                   strstr(kbuf, "Classic") != NULL || strstr(kbuf, "Scale") != NULL);
    else take = (strstr(kbuf, "Chamois") || strstr(kbuf, "Stage") || strstr(kbuf, "Window") ||
                 strstr(kbuf, "SubType") || strstr(kbuf, "ChipID") || strstr(kbuf, "BoardId") ||
                 strstr(kbuf, "ProductType") || strstr(kbuf, "HWModelStr") || strstr(kbuf, "DeviceClass") ||
                 strstr(kbuf, "MainScreen") || strstr(kbuf, "Artwork"));
    if (!take) return;
    json_escape(kbuf, kesc, sizeof(kesc));
    if (!c->first) append_fmt(c->out, c->cap, c->pos, ",");
    c->first = 0;
    append_fmt(c->out, c->cap, c->pos, "\"%s\":", kesc);
    append_cf_json(c->out, c->cap, c->pos, val);
}

static void append_dict_filtered_json(char *out, size_t cap, size_t *pos, CFDictionaryRef dict, int mode) {
    if (!dict) { append_fmt(out, cap, pos, "null"); return; }
    append_fmt(out, cap, pos, "{");
    UxDictCtx ctx = {out, cap, pos, 1, mode};
    CFDictionaryApplyFunction(dict, ux_dict_cb, &ctx);
    append_fmt(out, cap, pos, "}");
}

static void append_ioreg_props(char *out, size_t cap, size_t *pos, const char *path, const char *const *keys, size_t nkeys) {
    if (!g_iokit_h) g_iokit_h = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_LAZY);
    typedef unsigned int (*fn_entry_from_path)(unsigned int, const char *);
    typedef CFTypeRef (*fn_create_prop)(unsigned int, CFStringRef, CFAllocatorRef, unsigned int);
    typedef int (*fn_obj_release)(unsigned int);
    fn_entry_from_path p_from_path = g_iokit_h ? (fn_entry_from_path)dlsym(g_iokit_h, "IORegistryEntryFromPath") : NULL;
    fn_create_prop p_create_prop = g_iokit_h ? (fn_create_prop)dlsym(g_iokit_h, "IORegistryEntryCreateCFProperty") : NULL;
    fn_obj_release p_release = g_iokit_h ? (fn_obj_release)dlsym(g_iokit_h, "IOObjectRelease") : NULL;
    if (!p_from_path || !p_create_prop || !p_release) { append_fmt(out, cap, pos, "null"); return; }
    unsigned int entry = p_from_path(0, path);
    if (!entry) { append_fmt(out, cap, pos, "null"); return; }
    append_fmt(out, cap, pos, "{");
    int first = 1;
    for (size_t i = 0; i < nkeys; ++i) {
        CFStringRef ks = CFStringCreateWithCString(kCFAllocatorDefault, keys[i], kCFStringEncodingUTF8);
        if (!ks) continue;
        CFTypeRef v = p_create_prop(entry, ks, kCFAllocatorDefault, 0);
        if (v) {
            if (!first) append_fmt(out, cap, pos, ",");
            first = 0;
            append_fmt(out, cap, pos, "\"%s\":", keys[i]);
            append_cf_json(out, cap, pos, v);
            CFRelease(v);
        }
        CFRelease(ks);
    }
    append_fmt(out, cap, pos, "}");
    p_release(entry);
}

static void append_dir_listing(char *out, size_t cap, size_t *pos, const char *dir_path) {
    DIR *d = opendir(dir_path);
    if (!d) { append_fmt(out, cap, pos, "{\"ok\":false,\"errno\":%d}", errno); return; }
    append_fmt(out, cap, pos, "[");
    int first = 1;
    struct dirent *e;
    while ((e = readdir(d)) != NULL && *pos + 256 < cap) {
        if (e->d_name[0] == '.') continue;
        char full[1024], esc[512];
        snprintf(full, sizeof(full), "%s/%s", dir_path, e->d_name);
        struct stat st;
        if (lstat(full, &st) != 0) continue;
        json_escape(e->d_name, esc, sizeof(esc));
        if (!first) append_fmt(out, cap, pos, ",");
        first = 0;
        append_fmt(out, cap, pos, "{\"name\":\"%s\",\"size\":%lld,\"mtime\":%lld,\"dir\":%s}",
                   esc, (long long)st.st_size, (long long)st.st_mtime, S_ISDIR(st.st_mode) ? "true" : "false");
    }
    closedir(d);
    append_fmt(out, cap, pos, "]");
}

static const char *dcim_content_type(const char *name) {
    const char *dot = strrchr(name, '.');
    if (!dot) return "application/octet-stream";
    if (strcasecmp(dot, ".png") == 0) return "image/png";
    if (strcasecmp(dot, ".jpg") == 0 || strcasecmp(dot, ".jpeg") == 0) return "image/jpeg";
    if (strcasecmp(dot, ".heic") == 0 || strcasecmp(dot, ".heif") == 0) return "image/heic";
    return "application/octet-stream";
}

static int valid_dcim_name(const char *name) {
    if (!name || !name[0] || name[0] == '.') return 0;
    if (strchr(name, '/') || strchr(name, '\\') || strstr(name, "..")) return 0;
    return 1;
}

static int valid_bundle_id(const char *id) {
    if (!id || !id[0]) return 0;
    for (const char *p = id; *p; ++p) {
        unsigned char c = (unsigned char)*p;
        int ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                 (c >= '0' && c <= '9') || c == '.' || c == '-' || c == '_';
        if (!ok) return 0;
    }
    return strstr(id, "..") == NULL;
}


typedef void *EldenHIDClientRef;
typedef void *EldenHIDEventRef;
typedef void *EldenIOSurfaceRef;
typedef EldenHIDClientRef (*fn_IOHIDEventSystemClientCreateSimpleClient)(CFAllocatorRef);
typedef EldenHIDClientRef (*fn_IOHIDEventSystemClientCreate)(CFAllocatorRef);
typedef void (*fn_IOHIDEventSystemClientDispatchEvent)(EldenHIDClientRef, EldenHIDEventRef);
typedef EldenHIDEventRef (*fn_IOHIDEventCreateKeyboardEvent)(CFAllocatorRef, uint64_t, uint16_t, uint16_t, Boolean, uint32_t);
typedef EldenHIDEventRef (*fn_IOHIDEventCreateDigitizerFingerEvent)(
    CFAllocatorRef, uint64_t, uint32_t, uint32_t, uint32_t,
    double, double, double, double, double, Boolean, Boolean, uint32_t);
typedef EldenHIDEventRef (*fn_IOHIDEventCreateDigitizerEvent)(
    CFAllocatorRef, uint64_t, uint32_t, uint32_t, uint32_t,
    uint32_t, uint32_t, double, double, double, double, double,
    Boolean, Boolean, uint32_t);
typedef void (*fn_IOHIDEventAppendEvent)(EldenHIDEventRef, EldenHIDEventRef);
typedef int (*fn_SBSLaunchApplicationWithIdentifier)(CFStringRef, Boolean);
typedef void (*fn_SBSUndimScreen)(void);
typedef EldenIOSurfaceRef (*fn_IOSurfaceCreate)(CFDictionaryRef);
typedef int (*fn_IOSurfaceLock)(EldenIOSurfaceRef, uint32_t, uint32_t *);
typedef int (*fn_IOSurfaceUnlock)(EldenIOSurfaceRef, uint32_t, uint32_t *);
typedef void *(*fn_IOSurfaceGetBaseAddress)(EldenIOSurfaceRef);
typedef size_t (*fn_IOSurfaceGetBytesPerRow)(EldenIOSurfaceRef);
typedef int (*fn_CARenderServerRenderDisplay)(int, CFStringRef, EldenIOSurfaceRef, int, int);

/* Objective-C runtime types for FBSOpenApplicationService / explicit LSW (pure C + blocks). */
typedef void *(*fn_objc_getClass)(const char *);
typedef void *(*fn_sel_registerName)(const char *);
typedef void *(*fn_msg_id)(void *, void *);
typedef void *(*fn_msg_id_obj)(void *, void *, void *);
typedef long (*fn_msg_long)(void *, void *);
typedef const char *(*fn_msg_cstr)(void *, void *);
typedef Boolean (*fn_msg_bool_obj)(void *, void *, void *);
typedef void (*fn_msg_fbs_open)(void *, void *, void *, void *, void (^)(void *, void *));

static pthread_mutex_t g_hid_mu = PTHREAD_MUTEX_INITIALIZER;
/* g_iokit_h forward-declared at top */
static void *g_sbs_h = NULL;
static void *g_fbs_h = NULL;
static void *g_objc_h = NULL;
static void *g_iosurf_h = NULL;
static void *g_qc_h = NULL;
static EldenHIDClientRef g_hid_client = NULL;
static fn_IOHIDEventSystemClientDispatchEvent g_hid_dispatch = NULL;
static fn_IOHIDEventCreateKeyboardEvent g_hid_kbd = NULL;
static fn_IOHIDEventCreateDigitizerFingerEvent g_hid_finger = NULL;
static fn_IOHIDEventCreateDigitizerEvent g_hid_hand = NULL;
static fn_IOHIDEventAppendEvent g_hid_append = NULL;
static fn_SBSLaunchApplicationWithIdentifier g_sbs_launch = NULL;
static fn_SBSUndimScreen g_sbs_undim = NULL;
static fn_IOSurfaceCreate g_iosurf_create = NULL;
static fn_IOSurfaceLock g_iosurf_lock = NULL;
static fn_IOSurfaceUnlock g_iosurf_unlock = NULL;
static fn_IOSurfaceGetBaseAddress g_iosurf_base = NULL;
static fn_IOSurfaceGetBytesPerRow g_iosurf_bpr = NULL;
static fn_CARenderServerRenderDisplay g_ca_render = NULL;

static int ensure_hid_client(void) {
    pthread_mutex_lock(&g_hid_mu);
    if (!g_iokit_h) {
        g_iokit_h = dlopen("/System/Library/Frameworks/IOKit.framework/IOKit", RTLD_LAZY);
    }
    if (g_iokit_h && (!g_hid_client || !g_hid_dispatch || !g_hid_finger)) {
        if (!g_hid_dispatch) g_hid_dispatch = (fn_IOHIDEventSystemClientDispatchEvent)dlsym(g_iokit_h, "IOHIDEventSystemClientDispatchEvent");
        if (!g_hid_kbd) g_hid_kbd = (fn_IOHIDEventCreateKeyboardEvent)dlsym(g_iokit_h, "IOHIDEventCreateKeyboardEvent");
        if (!g_hid_finger) g_hid_finger = (fn_IOHIDEventCreateDigitizerFingerEvent)dlsym(g_iokit_h, "IOHIDEventCreateDigitizerFingerEvent");
        if (!g_hid_hand) g_hid_hand = (fn_IOHIDEventCreateDigitizerEvent)dlsym(g_iokit_h, "IOHIDEventCreateDigitizerEvent");
        if (!g_hid_append) g_hid_append = (fn_IOHIDEventAppendEvent)dlsym(g_iokit_h, "IOHIDEventAppendEvent");
        if (!g_hid_client) {
            fn_IOHIDEventSystemClientCreateSimpleClient fn_simple =
                (fn_IOHIDEventSystemClientCreateSimpleClient)dlsym(g_iokit_h, "IOHIDEventSystemClientCreateSimpleClient");
            fn_IOHIDEventSystemClientCreate fn_create =
                (fn_IOHIDEventSystemClientCreate)dlsym(g_iokit_h, "IOHIDEventSystemClientCreate");
            if (fn_simple) g_hid_client = fn_simple(kCFAllocatorDefault);
            if (!g_hid_client && fn_create) g_hid_client = fn_create(kCFAllocatorDefault);
        }
    }
    int ok = (g_hid_client && g_hid_dispatch && g_hid_finger) ? 1 : 0;
    pthread_mutex_unlock(&g_hid_mu);
    return ok;
}

static void ensure_sbs(void) {
    pthread_mutex_lock(&g_hid_mu);
    if (!g_sbs_h) {
        g_sbs_h = dlopen("/System/Library/PrivateFrameworks/SpringBoardServices.framework/SpringBoardServices", RTLD_LAZY);
        if (g_sbs_h) {
            g_sbs_launch = (fn_SBSLaunchApplicationWithIdentifier)dlsym(g_sbs_h, "SBSLaunchApplicationWithIdentifier");
            g_sbs_undim = (fn_SBSUndimScreen)dlsym(g_sbs_h, "SBSUndimScreen");
        }
    }
    pthread_mutex_unlock(&g_hid_mu);
}

static double clamp01(double v) {
    if (v < 0.0) return 0.0;
    if (v > 1.0) return 1.0;
    return v;
}

/* Convert user coordinates into physical portrait [0..1, 0..1] for IOHID digitizer events.
 * coord=hid: x,y in 0..32767 (physical portrait, identical to COM13 HID).
 * coord=norm (default): x,y in 0..1 in logical orientation (orient=landscape-right default:
 *   phys_x = y, phys_y = 1.0 - x).
 * coord=px: pixel coords in logical orientation (3040x1904 landscape or 1904x3040 portrait). */
static void to_phys_norm(const char *coord, const char *orient, double ix, double iy, double *ox, double *oy) {
    if (strcmp(coord, "hid") == 0) {
        *ox = clamp01(ix / 32767.0);
        *oy = clamp01(iy / 32767.0);
        return;
    }
    double u = ix, v = iy;
    if (strcmp(coord, "px") == 0) {
        if (strcmp(orient, "portrait") == 0) {
            u = ix / 1904.0;
            v = iy / 3040.0;
        } else {
            u = ix / 3040.0;
            v = iy / 1904.0;
        }
    }
    u = clamp01(u);
    v = clamp01(v);
    if (strcmp(orient, "portrait") == 0) {
        *ox = u;
        *oy = v;
    } else if (strcmp(orient, "landscape-left") == 0) {
        *ox = 1.0 - v;
        *oy = u;
    } else {
        /* landscape-right (default Y700 Elden boot orient=4) */
        *ox = v;
        *oy = 1.0 - u;
    }
}

static int g_raw_finger = 0;

static int dispatch_finger_event(uint32_t event_mask, double nx, double ny, Boolean range, Boolean touch) {
    if (!ensure_hid_client()) return -1;
    uint64_t ts = mach_absolute_time();
    pthread_mutex_lock(&g_hid_mu);
    EldenHIDEventRef finger = g_hid_finger(
        kCFAllocatorDefault, ts,
        1u, 2u, event_mask,
        nx, ny, 0.0,
        touch ? 1.0 : 0.0, 0.0,
        range, touch, 0u);
    int rc = -2;
    if (finger) {
        if (!g_raw_finger && g_hid_hand && g_hid_append) {
            EldenHIDEventRef hand = g_hid_hand(
                kCFAllocatorDefault, ts,
                3u /* kIOHIDDigitizerTransducerTypeHand */, 0u, 0u,
                event_mask, 0u,
                nx, ny, 0.0, 0.0, 0.0,
                range, touch, 0u);
            if (hand) {
                g_hid_append(hand, finger);
                g_hid_dispatch(g_hid_client, hand);
                CFRelease((CFTypeRef)hand);
                CFRelease((CFTypeRef)finger);
                rc = 0;
            } else {
                g_hid_dispatch(g_hid_client, finger);
                CFRelease((CFTypeRef)finger);
                rc = 0;
            }
        } else {
            g_hid_dispatch(g_hid_client, finger);
            CFRelease((CFTypeRef)finger);
            rc = 0;
        }
    }
    pthread_mutex_unlock(&g_hid_mu);
    return rc;
}

static int dispatch_key_tap(uint16_t page, uint16_t usage, useconds_t hold_us) {
    if (!ensure_hid_client() || !g_hid_kbd) return -1;
    pthread_mutex_lock(&g_hid_mu);
    EldenHIDEventRef dn = g_hid_kbd(kCFAllocatorDefault, mach_absolute_time(), page, usage, true, 0u);
    if (dn) { g_hid_dispatch(g_hid_client, dn); CFRelease((CFTypeRef)dn); }
    pthread_mutex_unlock(&g_hid_mu);
    usleep(hold_us);
    pthread_mutex_lock(&g_hid_mu);
    EldenHIDEventRef up = g_hid_kbd(kCFAllocatorDefault, mach_absolute_time(), page, usage, false, 0u);
    if (up) { g_hid_dispatch(g_hid_client, up); CFRelease((CFTypeRef)up); }
    pthread_mutex_unlock(&g_hid_mu);
    return (dn && up) ? 0 : -2;
}

static int do_swipe_phys(double x1, double y1, double x2, double y2, int ms, int steps) {
    if (steps < 2) steps = 2;
    if (steps > 60) steps = 60;
    if (ms < 40) ms = 40;
    if (ms > 3000) ms = 3000;
    /* kIOHIDDigitizerEventRange=1, kIOHIDDigitizerEventTouch=2, kIOHIDDigitizerEventPosition=4 */
    if (dispatch_finger_event(7u, x1, y1, true, true) != 0) return -1;
    useconds_t dt = (useconds_t)((ms * 1000) / steps);
    for (int i = 1; i <= steps; i++) {
        usleep(dt);
        double t = (double)i / (double)steps;
        double cx = x1 + (x2 - x1) * t;
        double cy = y1 + (y2 - y1) * t;
        if (dispatch_finger_event(4u, cx, cy, true, true) != 0) return -2;
    }
    usleep(30000);
    return dispatch_finger_event(3u, x2, y2, false, false);
}

static int fbs_launch_app(CFStringRef cfid, long *out_code, char *out_domain, size_t dom_cap, char *out_desc, size_t desc_cap) {
    *out_code = -1;
    out_domain[0] = '\0';
    out_desc[0] = '\0';
    pthread_mutex_lock(&g_hid_mu);
    if (!g_objc_h) g_objc_h = dlopen("/usr/lib/libobjc.A.dylib", RTLD_LAZY);
    if (!g_fbs_h) g_fbs_h = dlopen("/System/Library/PrivateFrameworks/FrontBoardServices.framework/FrontBoardServices", RTLD_LAZY);
    void *oh = g_objc_h;
    void *fh = g_fbs_h;
    pthread_mutex_unlock(&g_hid_mu);
    if (!oh || !fh) { snprintf(out_desc, desc_cap, "dlopen_failed"); return -1; }
    fn_objc_getClass get_cls = (fn_objc_getClass)dlsym(oh, "objc_getClass");
    fn_sel_registerName reg_sel = (fn_sel_registerName)dlsym(oh, "sel_registerName");
    fn_msg_id msg_id = (fn_msg_id)dlsym(oh, "objc_msgSend");
    fn_msg_id_obj msg_id_obj = (fn_msg_id_obj)dlsym(oh, "objc_msgSend");
    fn_msg_long msg_long = (fn_msg_long)dlsym(oh, "objc_msgSend");
    fn_msg_cstr msg_cstr = (fn_msg_cstr)dlsym(oh, "objc_msgSend");
    fn_msg_fbs_open msg_open = (fn_msg_fbs_open)dlsym(oh, "objc_msgSend");
    if (!get_cls || !reg_sel || !msg_id || !msg_id_obj || !msg_long || !msg_cstr || !msg_open) {
        snprintf(out_desc, desc_cap, "objc_sym_missing"); return -2;
    }
    void *svc_cls = get_cls("FBSOpenApplicationService");
    void *svc = svc_cls ? msg_id(svc_cls, reg_sel("serviceWithDefaultShellEndpoint")) : NULL;
    if (!svc) { snprintf(out_desc, desc_cap, "no_fbs_service"); return -3; }

    CFMutableDictionaryRef dict = CFDictionaryCreateMutable(kCFAllocatorDefault, 4,
        &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFStringRef *k_unlock = (CFStringRef *)dlsym(fh, "FBSOpenApplicationOptionKeyUnlockDevice");
    CFStringRef *k_susp = (CFStringRef *)dlsym(fh, "FBSOpenApplicationOptionKeyActivateSuspended");
    if (dict && k_unlock && *k_unlock) CFDictionarySetValue(dict, *k_unlock, kCFBooleanTrue);
    if (dict && k_susp && *k_susp) CFDictionarySetValue(dict, *k_susp, kCFBooleanFalse);
    void *opts_cls = get_cls("FBSOpenApplicationOptions");
    void *opts = (opts_cls && dict) ? msg_id_obj(opts_cls, reg_sel("optionsWithDictionary:"), (void *)dict) : NULL;
    if (dict) CFRelease(dict);

    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    struct fbs_res {
        int refs;
        int done_rc;
        long err_code;
        char err_dom[96];
        char err_msg[256];
    };
    struct fbs_res *res = (struct fbs_res *)calloc(1, sizeof(*res));
    if (!res) {
        *out_code = -12;
        snprintf(out_desc, desc_cap, "oom");
        return -12;
    }
    res->refs = 2;
    res->done_rc = -99;
    void *sel_dom = reg_sel("domain");
    void *sel_code = reg_sel("code");
    void *sel_desc = reg_sel("localizedDescription");
    void *sel_utf8 = reg_sel("UTF8String");
    msg_open(svc, reg_sel("openApplication:withOptions:completion:"), (void *)cfid, opts, ^(void *proc, void *err) {
        (void)proc;
        if (!err) {
            res->done_rc = 0;
        } else {
            res->done_rc = 1;
            res->err_code = msg_long(err, sel_code);
            void *dstr = msg_id(err, sel_dom);
            const char *ds = dstr ? msg_cstr(dstr, sel_utf8) : NULL;
            if (ds) snprintf(res->err_dom, sizeof(res->err_dom), "%s", ds);
            void *mstr = msg_id(err, sel_desc);
            const char *ms = mstr ? msg_cstr(mstr, sel_utf8) : NULL;
            if (ms) snprintf(res->err_msg, sizeof(res->err_msg), "%s", ms);
        }
        dispatch_semaphore_signal(sem);
        if (__atomic_sub_fetch(&res->refs, 1, __ATOMIC_ACQ_REL) == 0) free(res);
    });
    long timed_out = dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 12LL * 1000000000LL));
    if (timed_out != 0) {
        *out_code = -110;
        snprintf(out_desc, desc_cap, "fbs_timeout_12s");
        if (__atomic_sub_fetch(&res->refs, 1, __ATOMIC_ACQ_REL) == 0) free(res);
        return -110;
    }
    int done_rc = res->done_rc;
    *out_code = res->err_code;
    snprintf(out_domain, dom_cap, "%s", res->err_dom);
    snprintf(out_desc, desc_cap, "%s", res->err_msg);
    if (__atomic_sub_fetch(&res->refs, 1, __ATOMIC_ACQ_REL) == 0) free(res);
    return done_rc;
}

static void handle_launch(int cfd, const char *query) {
    char bundle_id[256] = {0}, req_method[16] = {0};
    get_query_param(query, "bundle_id", bundle_id, sizeof(bundle_id));
    get_query_param(query, "method", req_method, sizeof(req_method));
    if (!req_method[0]) snprintf(req_method, sizeof(req_method), "auto");
    if (!valid_bundle_id(bundle_id)) {
        send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid bundle_id\"}\n");
        return;
    }
    ensure_sbs();
    CFStringRef cfid = CFStringCreateWithCString(kCFAllocatorDefault, bundle_id, kCFStringEncodingUTF8);
    if (!cfid) {
        send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"cfstring failed\"}\n");
        return;
    }
    int rc = -1, sbs_rc = -1, fbs_rc = -1;
    long fbs_code = 0;
    char fbs_dom[96] = {0}, fbs_desc[256] = {0};
    const char *method = "none";

    if (strcmp(req_method, "auto") == 0 || strcmp(req_method, "sbs") == 0) {
        if (g_sbs_launch) {
            sbs_rc = g_sbs_launch(cfid, false);
            rc = sbs_rc;
            method = "sbs";
        }
    }
    if ((strcmp(req_method, "fbs") == 0) || (strcmp(req_method, "auto") == 0 && rc != 0)) {
        fbs_rc = fbs_launch_app(cfid, &fbs_code, fbs_dom, sizeof(fbs_dom), fbs_desc, sizeof(fbs_desc));
        rc = fbs_rc;
        method = "fbs";
    }
    if (strcmp(req_method, "lsw") == 0) {
        pthread_mutex_lock(&g_hid_mu);
        if (!g_objc_h) g_objc_h = dlopen("/usr/lib/libobjc.A.dylib", RTLD_LAZY);
        void *oh = g_objc_h;
        pthread_mutex_unlock(&g_hid_mu);
        rc = -2;
        method = "lsw";
        if (oh) {
            fn_objc_getClass get_cls = (fn_objc_getClass)dlsym(oh, "objc_getClass");
            fn_sel_registerName reg_sel = (fn_sel_registerName)dlsym(oh, "sel_registerName");
            fn_msg_id msg_id = (fn_msg_id)dlsym(oh, "objc_msgSend");
            fn_msg_bool_obj msg_open = (fn_msg_bool_obj)dlsym(oh, "objc_msgSend");
            if (get_cls && reg_sel && msg_id && msg_open) {
                void *cls = get_cls("LSApplicationWorkspace");
                void *ws = cls ? msg_id(cls, reg_sel("defaultWorkspace")) : NULL;
                if (ws) rc = msg_open(ws, reg_sel("openApplicationWithBundleID:"), (void *)cfid) ? 0 : 1;
            }
        }
    }
    CFRelease(cfid);
    char esc[320], edom[128], edesc[384], resp[1280];
    json_escape(bundle_id, esc, sizeof(esc));
    json_escape(fbs_dom, edom, sizeof(edom));
    json_escape(fbs_desc, edesc, sizeof(edesc));
    snprintf(resp, sizeof(resp),
        "{\"ok\":%s,\"bundle_id\":\"%s\",\"rc\":%d,\"sbs_rc\":%d,\"fbs_rc\":%d,\"fbs_code\":%ld,\"fbs_domain\":\"%s\",\"fbs_desc\":\"%s\",\"method\":\"%s\"}\n",
        rc == 0 ? "true" : "false", esc, rc, sbs_rc, fbs_rc, fbs_code, edom, edesc, method);
    send_http_json(cfd, rc == 0 ? 200 : 500, rc == 0 ? "OK" : "Internal Server Error", resp);
}

static void handle_open_url(int cfd, const char *query) {
    char url[512] = {0};
    get_query_param(query, "url", url, sizeof(url));
    if (!url[0] || strlen(url) >= 500 ||
        (strncmp(url, "itms-apps://", 12) != 0 &&
         strncmp(url, "itms-appss://", 13) != 0 &&
         strncmp(url, "https://", 8) != 0 &&
         strncmp(url, "http://", 7) != 0)) {
        send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_url_scheme\"}\n");
        return;
    }
    for (size_t i = 0; url[i]; i++) {
        if ((unsigned char)url[i] < 0x20 || (unsigned char)url[i] >= 0x7f) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"bad_url_char\"}\n");
            return;
        }
    }
    pthread_mutex_lock(&g_hid_mu);
    if (!g_objc_h) g_objc_h = dlopen("/usr/lib/libobjc.A.dylib", RTLD_LAZY);
    void *oh = g_objc_h;
    pthread_mutex_unlock(&g_hid_mu);
    int opened = 0, used_sens = 0, st_ns = 0, st_url = 0, st_ws = 0, r_sens = -1, r_open = -1;
    if (oh) {
        fn_objc_getClass get_cls = (fn_objc_getClass)dlsym(oh, "objc_getClass");
        fn_sel_registerName reg_sel = (fn_sel_registerName)dlsym(oh, "sel_registerName");
        fn_msg_id msg_id = (fn_msg_id)dlsym(oh, "objc_msgSend");
        typedef void *(*fn_msg_id_obj)(void *, void *, void *);
        typedef bool (*fn_msg_bool_obj_obj)(void *, void *, void *, void *);
        fn_msg_id_obj msg_id_obj = (fn_msg_id_obj)dlsym(oh, "objc_msgSend");
        fn_msg_bool_obj msg_bool_obj = (fn_msg_bool_obj)dlsym(oh, "objc_msgSend");
        fn_msg_bool_obj_obj msg_bool_oo = (fn_msg_bool_obj_obj)dlsym(oh, "objc_msgSend");
        if (get_cls && reg_sel && msg_id && msg_id_obj && msg_bool_obj && msg_bool_oo) {
            void *nsstr_cls = get_cls("NSString");
            void *nsurl_cls = get_cls("NSURL");
            void *lsw_cls = get_cls("LSApplicationWorkspace");
            void *cfstr = nsstr_cls ? msg_id_obj(nsstr_cls, reg_sel("stringWithUTF8String:"), url) : NULL;
            st_ns = cfstr ? 1 : 0;
            void *nsurl = (nsurl_cls && cfstr) ? msg_id_obj(nsurl_cls, reg_sel("URLWithString:"), cfstr) : NULL;
            st_url = nsurl ? 1 : 0;
            void *ws = lsw_cls ? msg_id(lsw_cls, reg_sel("defaultWorkspace")) : NULL;
            st_ws = ws ? 1 : 0;
            if (ws && nsurl) {
                r_sens = msg_bool_oo(ws, reg_sel("openSensitiveURL:withOptions:"), nsurl, NULL) ? 1 : 0;
                if (r_sens == 1) { opened = 1; used_sens = 1; }
                else {
                    r_open = msg_bool_obj(ws, reg_sel("openURL:"), nsurl) ? 1 : 0;
                    if (r_open == 1) opened = 1;
                }
            }
        }
    }
    char esc[640], resp[960];
    json_escape(url, esc, sizeof(esc));
    snprintf(resp, sizeof(resp),
        "{\"ok\":%s,\"sensitive\":%d,\"st_ns\":%d,\"st_url\":%d,\"st_ws\":%d,\"r_sens\":%d,\"r_open\":%d,\"url\":\"%s\"}\n",
        opened ? "true" : "false", used_sens, st_ns, st_url, st_ws, r_sens, r_open, esc);
    send_http_json(cfd, opened ? 200 : 500, opened ? "OK" : "Internal Server Error", resp);
}

struct elden_sc_api {
    void *h;
    fn_SCDynamicStoreCreate create;
    fn_SCDynamicStoreCopyValue copy;
    fn_SCDynamicStoreCopyKeyList keys;
    fn_SCDynamicStoreSetValue set;
    fn_SCDynamicStoreNotifyValue notify;
    fn_SCDynamicStoreRemoveValue remove;
};

static int elden_sc_load(struct elden_sc_api *api) {
    static struct elden_sc_api s_api;
    static int s_loaded = 0;
    if (!s_loaded) {
        s_api.h = dlopen("/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration", RTLD_LAZY);
        if (s_api.h) {
            s_api.create = (fn_SCDynamicStoreCreate)dlsym(s_api.h, "SCDynamicStoreCreate");
            s_api.copy = (fn_SCDynamicStoreCopyValue)dlsym(s_api.h, "SCDynamicStoreCopyValue");
            s_api.keys = (fn_SCDynamicStoreCopyKeyList)dlsym(s_api.h, "SCDynamicStoreCopyKeyList");
            s_api.set = (fn_SCDynamicStoreSetValue)dlsym(s_api.h, "SCDynamicStoreSetValue");
            s_api.notify = (fn_SCDynamicStoreNotifyValue)dlsym(s_api.h, "SCDynamicStoreNotifyValue");
            s_api.remove = (fn_SCDynamicStoreRemoveValue)dlsym(s_api.h, "SCDynamicStoreRemoveValue");
        }
        s_loaded = 1;
    }
    if (api) *api = s_api;
    return (s_api.create && s_api.copy && s_api.keys && s_api.set && s_api.notify) ? 0 : -1;
}

static int elden_en0_has_non_ll_ipv4(void) {
    struct ifaddrs *ifa = NULL;
    int has = 0;
    if (getifaddrs(&ifa) == 0 && ifa) {
        for (struct ifaddrs *p = ifa; p; p = p->ifa_next) {
            if (p->ifa_name && strcmp(p->ifa_name, "en0") == 0 &&
                p->ifa_addr && p->ifa_addr->sa_family == AF_INET) {
                uint32_t ip = ntohl(((struct sockaddr_in *)p->ifa_addr)->sin_addr.s_addr);
                if (ip != 0u && (ip & 0xFFFF0000u) != 0xA9FE0000u) {
                    has = 1;
                    break;
                }
            }
        }
        freeifaddrs(ifa);
    }
    return has;
}

static int elden_global_route_reachable(int *out_errno) {
    struct sockaddr_in probe;
    memset(&probe, 0, sizeof(probe));
    probe.sin_family = AF_INET;
    probe.sin_port = htons(443);
    (void)inet_pton(AF_INET, "1.1.1.1", &probe.sin_addr);
    int ps = socket(AF_INET, SOCK_STREAM, 0);
    int ok = 0, err = 0;
    if (ps >= 0) {
        struct timeval tv = { 1, 0 };
        setsockopt(ps, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        if (connect(ps, (struct sockaddr *)&probe, sizeof(probe)) == 0) {
            ok = 1;
        } else {
            err = errno;
            if (err != ENETUNREACH && err != EHOSTUNREACH) ok = 1;
        }
        close(ps);
    } else {
        err = errno;
    }
    if (out_errno) *out_errno = err;
    return ok;
}

static int elden_global_ipv4_present(struct elden_sc_api *sc, EldenSCDynamicStoreRef store) {
    if (!sc || !sc->copy || !store) return 0;
    CFPropertyListRef g4 = sc->copy(store, CFSTR("State:/Network/Global/IPv4"));
    if (!g4) return 0;
    int ok = (CFGetTypeID(g4) == CFDictionaryGetTypeID()) ? 1 : 0;
    CFRelease(g4);
    return ok;
}

static int elden_pf_route_add_default(const char *router_ip, int *out_errno) {
    struct in_addr gw;
    if (!router_ip || inet_pton(AF_INET, router_ip, &gw) != 1) {
        if (out_errno) *out_errno = EINVAL;
        return -1;
    }
    int rs = socket(PF_ROUTE, SOCK_RAW, AF_INET);
    if (rs < 0) {
        if (out_errno) *out_errno = errno;
        return -1;
    }
    struct {
        struct elden_rt_msghdr rtm;
        struct sockaddr_in dst;
        struct sockaddr_in gw;
        struct sockaddr_in mask;
    } msg;
    static int s_seq = 1;
    memset(&msg, 0, sizeof(msg));
    msg.rtm.rtm_msglen = (uint16_t)sizeof(msg);
    msg.rtm.rtm_version = RTM_VERSION;
    msg.rtm.rtm_type = RTM_ADD;
    msg.rtm.rtm_flags = RTF_UP | RTF_GATEWAY | RTF_STATIC;
    msg.rtm.rtm_addrs = RTA_DST | RTA_GATEWAY | RTA_NETMASK;
    msg.rtm.rtm_seq = s_seq++;
    msg.rtm.rtm_pid = getpid();
    msg.dst.sin_len = (uint8_t)sizeof(struct sockaddr_in);
    msg.dst.sin_family = AF_INET;
    msg.gw.sin_len = (uint8_t)sizeof(struct sockaddr_in);
    msg.gw.sin_family = AF_INET;
    msg.gw.sin_addr = gw;
    msg.mask.sin_len = (uint8_t)sizeof(struct sockaddr_in);
    msg.mask.sin_family = AF_INET;
    ssize_t nw = write(rs, &msg, sizeof(msg));
    int e = (nw < 0) ? errno : 0;
    close(rs);
    if (out_errno) *out_errno = e;
    return (nw > 0 || e == EEXIST) ? 0 : -1;
}

static int do_net_renew(char *out, size_t cap) {
    struct elden_sc_api sc;
    if (elden_sc_load(&sc) != 0) {
        if (out && cap) snprintf(out, cap, "sc_load_failed");
        return -1;
    }
    EldenSCDynamicStoreRef store = sc.create(NULL, CFSTR("elden-net-selfheal"), NULL, NULL);
    if (!store) {
        if (out && cap) snprintf(out, cap, "sc_create_failed");
        return -1;
    }
    char sid[128] = {0}, router_ip[64] = {0};
    CFArrayRef arr = sc.keys(store, CFSTR("State:/Network/Service/.*/IPv4"));
    if (arr) {
        CFIndex cnt = CFArrayGetCount(arr);
        for (CFIndex i = 0; i < cnt && !sid[0]; i++) {
            CFStringRef k = (CFStringRef)CFArrayGetValueAtIndex(arr, i);
            if (!k || CFGetTypeID(k) != CFStringGetTypeID()) continue;
            char kbuf[256] = {0};
            if (!CFStringGetCString(k, kbuf, sizeof(kbuf), kCFStringEncodingUTF8)) continue;
            const char *prefix = "State:/Network/Service/";
            size_t plen = strlen(prefix);
            if (strncmp(kbuf, prefix, plen) != 0) continue;
            const char *end = strstr(kbuf + plen, "/IPv4");
            if (!end || end == kbuf + plen || (size_t)(end - (kbuf + plen)) >= sizeof(sid)) continue;
            CFPropertyListRef pl = sc.copy(store, k);
            if (!pl || CFGetTypeID(pl) != CFDictionaryGetTypeID()) {
                if (pl) CFRelease(pl);
                continue;
            }
            CFDictionaryRef d = (CFDictionaryRef)pl;
            CFStringRef ifn = (CFStringRef)CFDictionaryGetValue(d, CFSTR("InterfaceName"));
            CFStringRef rtr = (CFStringRef)CFDictionaryGetValue(d, CFSTR("Router"));
            CFArrayRef addrs = (CFArrayRef)CFDictionaryGetValue(d, CFSTR("Addresses"));
            char ifbuf[32] = {0}, rbuf[64] = {0}, abuf[64] = {0};
            int valid = 0;
            if (ifn && CFGetTypeID(ifn) == CFStringGetTypeID() &&
                CFStringGetCString(ifn, ifbuf, sizeof(ifbuf), kCFStringEncodingUTF8) &&
                strcmp(ifbuf, "en0") == 0 &&
                rtr && CFGetTypeID(rtr) == CFStringGetTypeID() &&
                CFStringGetCString(rtr, rbuf, sizeof(rbuf), kCFStringEncodingUTF8) &&
                rbuf[0] &&
                addrs && CFGetTypeID(addrs) == CFArrayGetTypeID() &&
                CFArrayGetCount(addrs) > 0) {
                CFStringRef a0 = (CFStringRef)CFArrayGetValueAtIndex(addrs, 0);
                if (a0 && CFGetTypeID(a0) == CFStringGetTypeID() &&
                    CFStringGetCString(a0, abuf, sizeof(abuf), kCFStringEncodingUTF8) &&
                    strncmp(abuf, "169.254.", 8) != 0 && abuf[0]) {
                    valid = 1;
                }
            }
            if (valid) {
                size_t slen = (size_t)(end - (kbuf + plen));
                memcpy(sid, kbuf + plen, slen);
                sid[slen] = '\0';
                snprintf(router_ip, sizeof(router_ip), "%s", rbuf);
            }
            CFRelease(pl);
        }
        CFRelease(arr);
    }
    if (!sid[0] || !router_ip[0]) {
        CFRelease(store);
        if (out && cap) snprintf(out, cap, "no_en0_service_ipv4");
        return -2;
    }

    char svc_key[192], ip4_key[192], dns_key[192];
    snprintf(svc_key, sizeof(svc_key), "State:/Network/Service/%s", sid);
    snprintf(ip4_key, sizeof(ip4_key), "State:/Network/Service/%s/IPv4", sid);
    snprintf(dns_key, sizeof(dns_key), "State:/Network/Service/%s/DNS", sid);
    CFStringRef cf_svc_key = CFStringCreateWithCString(NULL, svc_key, kCFStringEncodingUTF8);
    CFStringRef cf_ip4_key = CFStringCreateWithCString(NULL, ip4_key, kCFStringEncodingUTF8);
    CFStringRef cf_dns_key = CFStringCreateWithCString(NULL, dns_key, kCFStringEncodingUTF8);
    CFStringRef cf_sid = CFStringCreateWithCString(NULL, sid, kCFStringEncodingUTF8);
    CFStringRef cf_rtr = CFStringCreateWithCString(NULL, router_ip, kCFStringEncodingUTF8);

    /* Phase 1: clear Scoped PrimaryRank (if present) and kick IPMonitor via NotifyValue. */
    int kicked = 0;
    if (cf_svc_key && sc.remove) {
        CFPropertyListRef sv = sc.copy(store, cf_svc_key);
        if (sv && CFGetTypeID(sv) == CFDictionaryGetTypeID()) {
            CFStringRef pr = (CFStringRef)CFDictionaryGetValue((CFDictionaryRef)sv, CFSTR("PrimaryRank"));
            if (pr && CFGetTypeID(pr) == CFStringGetTypeID() &&
                CFStringCompare(pr, CFSTR("Scoped"), 0) == kCFCompareEqualTo) {
                (void)sc.remove(store, cf_svc_key);
                kicked = 1;
            }
        }
        if (sv) CFRelease(sv);
    }
    if (cf_ip4_key) {
        (void)sc.notify(store, cf_ip4_key);
        kicked = 1;
    }
    sleep(1);

    int g4_ok = elden_global_ipv4_present(&sc, store);
    int rerr = 0;
    int reach_ok = elden_global_route_reachable(&rerr);
    int rtm_ok = reach_ok ? 1 : 0, rtm_err = 0, dns_ok = 0, promoted = 0;

    /* Phase 2: deterministic native promotion if still missing Global/IPv4 or ENETUNREACH. */
    if (!g4_ok || !reach_ok) {
        promoted = 1;
        if (cf_sid && cf_rtr) {
            CFMutableDictionaryRef g4 = CFDictionaryCreateMutable(
                NULL, 4, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
            if (g4) {
                CFDictionarySetValue(g4, CFSTR("PrimaryInterface"), CFSTR("en0"));
                CFDictionarySetValue(g4, CFSTR("PrimaryService"), cf_sid);
                CFDictionarySetValue(g4, CFSTR("Router"), cf_rtr);
                if (sc.set(store, CFSTR("State:/Network/Global/IPv4"), g4)) {
                    (void)sc.notify(store, CFSTR("State:/Network/Global/IPv4"));
                    g4_ok = 1;
                }
                CFRelease(g4);
            }
        }
        if (cf_dns_key) {
            CFPropertyListRef dpl = sc.copy(store, cf_dns_key);
            if (dpl && CFGetTypeID(dpl) == CFDictionaryGetTypeID()) {
                CFDictionaryRef dd = (CFDictionaryRef)dpl;
                CFArrayRef saddrs = (CFArrayRef)CFDictionaryGetValue(dd, CFSTR("ServerAddresses"));
                if (saddrs && CFGetTypeID(saddrs) == CFArrayGetTypeID() && CFArrayGetCount(saddrs) > 0) {
                    CFMutableDictionaryRef gd = CFDictionaryCreateMutable(
                        NULL, 4, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
                    if (gd) {
                        CFDictionarySetValue(gd, CFSTR("ServerAddresses"), saddrs);
                        CFTypeRef sd = CFDictionaryGetValue(dd, CFSTR("SearchDomains"));
                        if (sd) CFDictionarySetValue(gd, CFSTR("SearchDomains"), sd);
                        CFTypeRef dn = CFDictionaryGetValue(dd, CFSTR("DomainName"));
                        if (dn) CFDictionarySetValue(gd, CFSTR("DomainName"), dn);
                        if (sc.set(store, CFSTR("State:/Network/Global/DNS"), gd)) {
                            (void)sc.notify(store, CFSTR("State:/Network/Global/DNS"));
                            dns_ok = 1;
                        }
                        CFRelease(gd);
                    }
                }
            }
            if (dpl) CFRelease(dpl);
        }
        if (!reach_ok) {
            rtm_ok = (elden_pf_route_add_default(router_ip, &rtm_err) == 0) ? 1 : 0;
            reach_ok = elden_global_route_reachable(&rerr);
        }
    } else {
        dns_ok = 1;
    }

    if (cf_svc_key) CFRelease(cf_svc_key);
    if (cf_ip4_key) CFRelease(cf_ip4_key);
    if (cf_dns_key) CFRelease(cf_dns_key);
    if (cf_sid) CFRelease(cf_sid);
    if (cf_rtr) CFRelease(cf_rtr);
    CFRelease(store);

    console_log("ELDEN_LANINSTALLD net_selfheal sid=%s router=%s kick=%d prom=%d g4=%d dns=%d rtm=%d rtm_err=%d reach=%d reach_err=%d\n",
                sid, router_ip, kicked, promoted, g4_ok, dns_ok, rtm_ok, rtm_err, reach_ok, rerr);
    if (out && cap) {
        snprintf(out, cap, "sid=%s router=%s kick=%d prom=%d g4=%d dns=%d rtm=%d rtm_err=%d reach=%d reach_err=%d",
                 sid, router_ip, kicked, promoted, g4_ok, dns_ok, rtm_ok, rtm_err, reach_ok, rerr);
    }
    return (g4_ok && reach_ok) ? 0 : -3;
}

static void handle_unlock(int cfd, const char *query) {
    char orient[32] = {0};
    get_query_param(query, "orient", orient, sizeof(orient));
    if (!orient[0]) snprintf(orient, sizeof(orient), "landscape-right");
    ensure_sbs();
    int undim = 0;
    if (g_sbs_undim) {
        g_sbs_undim();
        undim = 1;
    }
    /* Consumer page 0x0C, Menu/Home 0x40 wake */
    int krc = dispatch_key_tap(0x0Cu, 0x40u, 80000);
    usleep(350000);
    double x1 = 0.0, y1 = 0.0, x2 = 0.0, y2 = 0.0;
    to_phys_norm("norm", orient, 0.5, 0.99, &x1, &y1);
    to_phys_norm("norm", orient, 0.5, 0.42, &x2, &y2);
    int src = do_swipe_phys(x1, y1, x2, y2, 320, 16);
    usleep(250000);
    int ok = (src == 0) ? 1 : 0;
    char resp[384];
    snprintf(resp, sizeof(resp),
        "{\"ok\":%s,\"undim\":%d,\"home_rc\":%d,\"swipe_rc\":%d,\"orient\":\"%s\"}\n",
        ok ? "true" : "false", undim, krc, src, orient);
    send_http_json(cfd, ok ? 200 : 501, ok ? "OK" : "Not Implemented", resp);
}

static void handle_tap(int cfd, const char *query) {
    char xs[64] = {0}, ys[64] = {0}, coord[16] = {0}, orient[32] = {0}, mss[32] = {0}, raws[16] = {0};
    get_query_param(query, "x", xs, sizeof(xs));
    get_query_param(query, "y", ys, sizeof(ys));
    get_query_param(query, "coord", coord, sizeof(coord));
    get_query_param(query, "orient", orient, sizeof(orient));
    get_query_param(query, "ms", mss, sizeof(mss));
    get_query_param(query, "raw", raws, sizeof(raws));
    if (!xs[0] || !ys[0]) {
        send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing x or y\"}\n");
        return;
    }
    if (!coord[0]) snprintf(coord, sizeof(coord), "hid");
    if (!orient[0]) snprintf(orient, sizeof(orient), "landscape-right");
    int hold_ms = mss[0] ? atoi(mss) : 60;
    if (hold_ms < 10) hold_ms = 10;
    if (hold_ms > 1000) hold_ms = 1000;
    g_raw_finger = (raws[0] == '1') ? 1 : 0;
    double ix = atof(xs), iy = atof(ys), nx = 0.0, ny = 0.0;
    to_phys_norm(coord, orient, ix, iy, &nx, &ny);
    int rc1 = dispatch_finger_event(7u, nx, ny, true, true);
    usleep((useconds_t)(hold_ms * 1000));
    int rc2 = (rc1 == 0) ? dispatch_finger_event(3u, nx, ny, false, false) : rc1;
    g_raw_finger = 0;
    char resp[384];
    snprintf(resp, sizeof(resp),
        "{\"ok\":%s,\"rc\":%d,\"phys_x\":%.4f,\"phys_y\":%.4f,\"coord\":\"%s\",\"orient\":\"%s\",\"hand\":%d}\n",
        (rc1 == 0 && rc2 == 0) ? "true" : "false", (rc1 != 0) ? rc1 : rc2, nx, ny, coord, orient, (raws[0] == '1') ? 0 : 1);
    send_http_json(cfd, (rc1 == 0 && rc2 == 0) ? 200 : 501, (rc1 == 0 && rc2 == 0) ? "OK" : "Not Implemented", resp);
}

static void handle_swipe(int cfd, const char *query) {
    char x1s[64] = {0}, y1s[64] = {0}, x2s[64] = {0}, y2s[64] = {0};
    char coord[16] = {0}, orient[32] = {0}, mss[32] = {0}, stepss[32] = {0}, raws[16] = {0};
    get_query_param(query, "x1", x1s, sizeof(x1s));
    get_query_param(query, "y1", y1s, sizeof(y1s));
    get_query_param(query, "x2", x2s, sizeof(x2s));
    get_query_param(query, "y2", y2s, sizeof(y2s));
    get_query_param(query, "coord", coord, sizeof(coord));
    get_query_param(query, "orient", orient, sizeof(orient));
    get_query_param(query, "ms", mss, sizeof(mss));
    get_query_param(query, "steps", stepss, sizeof(stepss));
    get_query_param(query, "raw", raws, sizeof(raws));
    if (!x1s[0] || !y1s[0] || !x2s[0] || !y2s[0]) {
        send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing swipe coords\"}\n");
        return;
    }
    if (!coord[0]) snprintf(coord, sizeof(coord), "hid");
    if (!orient[0]) snprintf(orient, sizeof(orient), "landscape-right");
    int ms = mss[0] ? atoi(mss) : 300;
    int steps = stepss[0] ? atoi(stepss) : 14;
    g_raw_finger = (raws[0] == '1') ? 1 : 0;
    double nx1 = 0.0, ny1 = 0.0, nx2 = 0.0, ny2 = 0.0;
    to_phys_norm(coord, orient, atof(x1s), atof(y1s), &nx1, &ny1);
    to_phys_norm(coord, orient, atof(x2s), atof(y2s), &nx2, &ny2);
    int rc = do_swipe_phys(nx1, ny1, nx2, ny2, ms, steps);
    g_raw_finger = 0;
    char resp[384];
    snprintf(resp, sizeof(resp),
        "{\"ok\":%s,\"rc\":%d,\"phys\":[%.4f,%.4f,%.4f,%.4f],\"hand\":%d}\n",
        rc == 0 ? "true" : "false", rc, nx1, ny1, nx2, ny2, (raws[0] == '1') ? 0 : 1);
    send_http_json(cfd, rc == 0 ? 200 : 501, rc == 0 ? "OK" : "Not Implemented", resp);
}

static EldenIOSurfaceRef create_capture_surface(int W, int H, int bpr, int sz, int *used_global) {
    const int bpp = 4;
    const int fmt = 0x42475241; /* 'BGRA' */
    for (int attempt = 0; attempt < 2; attempt++) {
        int want_global = (attempt == 0) ? 1 : 0;
        CFStringRef keys[7] = {
            CFSTR("IOSurfaceWidth"), CFSTR("IOSurfaceHeight"),
            CFSTR("IOSurfaceBytesPerElement"), CFSTR("IOSurfaceBytesPerRow"),
            CFSTR("IOSurfaceAllocSize"), CFSTR("IOSurfacePixelFormat"),
            CFSTR("IOSurfaceIsGlobal")
        };
        int vals[6] = { W, H, bpp, bpr, sz, fmt };
        CFTypeRef objs[7];
        for (int i = 0; i < 6; i++) objs[i] = CFNumberCreate(kCFAllocatorDefault, kCFNumberIntType, &vals[i]);
        objs[6] = want_global ? kCFBooleanTrue : kCFBooleanFalse;
        CFDictionaryRef props = CFDictionaryCreate(kCFAllocatorDefault,
            (const void **)keys, (const void **)objs, want_global ? 7 : 6,
            &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
        for (int i = 0; i < 6; i++) if (objs[i]) CFRelease(objs[i]);
        if (!props) continue;
        EldenIOSurfaceRef surf = g_iosurf_create(props);
        CFRelease(props);
        if (surf) {
            if (used_global) *used_global = want_global;
            return surf;
        }
    }
    if (used_global) *used_global = -1;
    return NULL;
}

static void handle_screen(int cfd, const char *query) {
    char scales[16] = {0}, tests[16] = {0};
    get_query_param(query, "scale", scales, sizeof(scales));
    get_query_param(query, "test", tests, sizeof(tests));
    int scale = scales[0] ? atoi(scales) : 4;
    if (scale != 1 && scale != 2 && scale != 4) scale = 4;
    int is_test = (tests[0] == '1');

    pthread_mutex_lock(&g_hid_mu);
    if (!g_iosurf_h) {
        g_iosurf_h = dlopen("/System/Library/Frameworks/IOSurface.framework/IOSurface", RTLD_LAZY);
        if (g_iosurf_h) {
            g_iosurf_create = (fn_IOSurfaceCreate)dlsym(g_iosurf_h, "IOSurfaceCreate");
            g_iosurf_lock = (fn_IOSurfaceLock)dlsym(g_iosurf_h, "IOSurfaceLock");
            g_iosurf_unlock = (fn_IOSurfaceUnlock)dlsym(g_iosurf_h, "IOSurfaceUnlock");
            g_iosurf_base = (fn_IOSurfaceGetBaseAddress)dlsym(g_iosurf_h, "IOSurfaceGetBaseAddress");
            g_iosurf_bpr = (fn_IOSurfaceGetBytesPerRow)dlsym(g_iosurf_h, "IOSurfaceGetBytesPerRow");
        }
    }
    if (!g_qc_h) {
        g_qc_h = dlopen("/System/Library/Frameworks/QuartzCore.framework/QuartzCore", RTLD_LAZY);
        if (g_qc_h) {
            g_ca_render = (fn_CARenderServerRenderDisplay)dlsym(g_qc_h, "CARenderServerRenderDisplay");
        }
    }
    pthread_mutex_unlock(&g_hid_mu);

    if (!g_iosurf_create || !g_iosurf_lock || !g_iosurf_unlock || !g_iosurf_base || !g_iosurf_bpr || !g_ca_render) {
        send_http_json(cfd, 501, "Not Implemented",
            "{\"ok\":false,\"error\":\"screen_capture_unavailable\",\"fallback\":\"com13-frame-hd\"}\n");
        return;
    }

    const int W = is_test ? 64 : 1904;
    const int H = is_test ? 64 : 3040;
    const int bpr = ((W * 4 + 63) & ~63);
    const int sz = bpr * H;
    int used_global = -1;
    EldenIOSurfaceRef surf = create_capture_surface(W, H, bpr, sz, &used_global);
    if (!surf) {
        char err[256];
        snprintf(err, sizeof(err),
            "{\"ok\":false,\"error\":\"iosurface_create\",\"w\":%d,\"h\":%d,\"bpr\":%d,\"sz\":%d,\"errno\":%d}\n",
            W, H, bpr, sz, errno);
        send_http_json(cfd, 500, "Internal Server Error", err);
        return;
    }
    int kr = g_ca_render(0, CFSTR("LCD"), surf, 0, 0);
    if (is_test) {
        int lrc = g_iosurf_lock(surf, 1u, NULL);
        const void *base = g_iosurf_base(surf);
        size_t src_bpr = g_iosurf_bpr(surf);
        (void)g_iosurf_unlock(surf, 1u, NULL);
        CFRelease((CFTypeRef)surf);
        char resp[320];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"test\":1,\"w\":%d,\"h\":%d,\"bpr\":%d,\"sz\":%d,\"global\":%d,\"ca_rc\":%d,\"lock_rc\":%d,\"base_ok\":%d,\"src_bpr\":%zu}\n",
            kr == 0 ? "true" : "false", W, H, bpr, sz, used_global, kr, lrc, base ? 1 : 0, src_bpr);
        send_http_json(cfd, kr == 0 ? 200 : 501, kr == 0 ? "OK" : "Not Implemented", resp);
        return;
    }
    if (kr != 0) {
        CFRelease((CFTypeRef)surf);
        char err[224];
        snprintf(err, sizeof(err),
            "{\"ok\":false,\"error\":\"ca_render_failed\",\"rc\":%d,\"global\":%d,\"fallback\":\"com13-frame-hd\"}\n", kr, used_global);
        send_http_json(cfd, 501, "Not Implemented", err);
        return;
    }
    (void)g_iosurf_lock(surf, 1u /* readOnly */, NULL);
    const uint8_t *base = (const uint8_t *)g_iosurf_base(surf);
    size_t src_bpr = g_iosurf_bpr(surf);
    const int ow = W / scale, oh = H / scale;
    const size_t row_stride = ((size_t)ow * 3u + 3u) & ~3u;
    const size_t pix_bytes = row_stride * (size_t)oh;
    const size_t bmp_bytes = 54u + pix_bytes;
    uint8_t *bmp = (uint8_t *)calloc(1, bmp_bytes);
    if (bmp && base && src_bpr >= (size_t)W * 4u) {
        bmp[0] = 'B'; bmp[1] = 'M';
        uint32_t fsz = (uint32_t)bmp_bytes, off = 54u, ihdr = 40u, biw = (uint32_t)ow;
        int32_t bih = -oh; /* top-down */
        uint16_t planes = 1u, bpp24 = 24u;
        uint32_t img_sz = (uint32_t)pix_bytes;
        memcpy(bmp + 2, &fsz, 4);
        memcpy(bmp + 10, &off, 4);
        memcpy(bmp + 14, &ihdr, 4);
        memcpy(bmp + 18, &biw, 4);
        memcpy(bmp + 22, &bih, 4);
        memcpy(bmp + 26, &planes, 2);
        memcpy(bmp + 28, &bpp24, 2);
        memcpy(bmp + 34, &img_sz, 4);
        for (int y = 0; y < oh; y++) {
            const uint8_t *sr = base + (size_t)(y * scale) * src_bpr;
            uint8_t *dr = bmp + 54u + (size_t)y * row_stride;
            for (int x = 0; x < ow; x++) {
                const uint8_t *p = sr + (size_t)(x * scale) * 4u;
                dr[x * 3 + 0] = p[0]; /* B */
                dr[x * 3 + 1] = p[1]; /* G */
                dr[x * 3 + 2] = p[2]; /* R */
            }
        }
    }
    (void)g_iosurf_unlock(surf, 1u, NULL);
    CFRelease((CFTypeRef)surf);
    if (!bmp) {
        send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
        return;
    }
    char hdr_out[256];
    int hlen = snprintf(hdr_out, sizeof(hdr_out),
        "HTTP/1.1 200 OK\r\nContent-Type: image/bmp\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
        bmp_bytes);
    if (hlen > 0) (void)write_all(cfd, hdr_out, (size_t)hlen);
    (void)write_all(cfd, bmp, bmp_bytes);
    free(bmp);
    (void)sz;
}

static void handle_gpu_diag(int cfd, const char *query) {
    const int want_perfetto = (strstr(query, "format=perfetto") != NULL);
    const int want_reset = (strstr(query, "reset=1") != NULL);
    pthread_mutex_lock(&g_diag_mu);
    if (want_reset) {
        g_diag_len = 0;
    }
    if (!want_perfetto) {
        if (g_diag_len > 0) {
            char hdr[256];
            int hlen = snprintf(hdr, sizeof(hdr),
                "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                "Content-Length: %zu\r\nConnection: close\r\n\r\n",
                g_diag_len);
            if (hlen > 0) (void)write_all(cfd, hdr, (size_t)hlen);
            (void)write_all(cfd, g_diag_buf, g_diag_len);
        } else {
            int boost = -1;
            size_t blen = sizeof(boost);
            if (sysctlbyname("vm.swapin_iotier_boost", &boost, &blen, NULL, 0) != 0 || blen != sizeof(boost)) {
                boost = -1;
            }
            uint64_t grants = 0;
            size_t glen = sizeof(grants);
            if (sysctlbyname("vm.swapin_iotier_grants", &grants, &glen, NULL, 0) != 0 || glen != sizeof(grants)) {
                grants = 0;
            }
            char body[256];
            int bl = snprintf(body, sizeof(body),
                "ok=1 buffered_bytes=0 vm.swapin_iotier_boost=%d vm.swapin_iotier_grants=%llu\n",
                boost, (unsigned long long)grants);
            if (bl < 0) bl = 0;
            char hdr[256];
            int hlen = snprintf(hdr, sizeof(hdr),
                "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                "Content-Length: %d\r\nConnection: close\r\n\r\n",
                bl);
            if (hlen > 0) (void)write_all(cfd, hdr, (size_t)hlen);
            if (bl > 0) (void)write_all(cfd, body, (size_t)bl);
        }
        pthread_mutex_unlock(&g_diag_mu);
        return;
    }
    /* G14-E12 + G15-OBS-01: Emit Perfetto Trace Event JSON with:
     *   - CB_SPAN ts_us=<u64> dur_us=<u64> tid=<u32> tag=<str> enc=<u32> -> ph:"X"
     *   - GOV_CTR ts_us=<u64> name=<str> val=<i64>                        -> ph:"C"
     *   - Live sysctl counter snapshot (swapin_iotier_boost/grants)       -> ph:"C"
     *   - All other buffered lines                                        -> ph:"i"
     */
    size_t cap = 131072;
    char *json = (char *)calloc(1, cap);
    size_t pos = 0;
    if (json) {
        append_fmt(json, cap, &pos, "{\"traceEvents\":[");
        int first = 1;
        size_t start = 0;
        uint64_t idx = 0;
        uint64_t last_ts = 0;
        while (start < g_diag_len && pos + 1024 < cap) {
            char *nl = (char *)memchr(g_diag_buf + start, '\n', g_diag_len - start);
            size_t end = nl ? (size_t)(nl - g_diag_buf) : g_diag_len;
            size_t len = end - start;
            if (len > 0) {
                char line[512], esc[768];
                if (len >= sizeof(line)) len = sizeof(line) - 1;
                memcpy(line, g_diag_buf + start, len);
                line[len] = '\0';
                unsigned long long ts_us = 0, dur_us = 0;
                unsigned tid = 1, enc = 0;
                char tag[96] = {0};
                long long cval = 0;
                if (sscanf(line, "CB_SPAN ts_us=%llu dur_us=%llu tid=%u tag=%95s enc=%u",
                           &ts_us, &dur_us, &tid, tag, &enc) >= 4) {
                    json_escape(tag, esc, sizeof(esc));
                    uint64_t end_ts = (UINT64_MAX - ts_us < dur_us) ? UINT64_MAX : (uint64_t)(ts_us + dur_us);
                    if (end_ts > last_ts) last_ts = end_ts;
                    append_fmt(json, cap, &pos,
                        "%s{\"name\":\"%s\",\"cat\":\"metal_cb\",\"ph\":\"X\",\"ts\":%llu,\"dur\":%llu,\"pid\":1,\"tid\":%u,\"args\":{\"encoder_count\":%u}}",
                        first ? "" : ",", esc, ts_us, dur_us, tid, enc);
                } else if (sscanf(line, "GOV_CTR ts_us=%llu name=%95s val=%lld",
                                  &ts_us, tag, &cval) == 3) {
                    json_escape(tag, esc, sizeof(esc));
                    if ((uint64_t)ts_us > last_ts) last_ts = (uint64_t)ts_us;
                    append_fmt(json, cap, &pos,
                        "%s{\"name\":\"%s\",\"cat\":\"telemetry\",\"ph\":\"C\",\"ts\":%llu,\"pid\":1,\"tid\":0,\"args\":{\"value\":%lld}}",
                        first ? "" : ",", esc, ts_us, cval);
                } else {
                    json_escape(line, esc, sizeof(esc));
                    uint64_t cur_ts = idx++ * 1000ULL;
                    if (cur_ts > last_ts) last_ts = cur_ts;
                    append_fmt(json, cap, &pos,
                        "%s{\"name\":\"gpu_diag\",\"cat\":\"metal\",\"ph\":\"i\",\"ts\":%llu,\"pid\":1,\"tid\":1,\"args\":{\"msg\":\"%s\"}}",
                        first ? "" : ",", (unsigned long long)cur_ts, esc);
                }
                first = 0;
            }
            start = nl ? (end + 1) : g_diag_len;
        }
        /* Append live zero-overhead counter snapshot for Perfetto completeness. */
        if (pos + 512 < cap) {
            int boost = -1;
            size_t blen = sizeof(boost);
            if (sysctlbyname("vm.swapin_iotier_boost", &boost, &blen, NULL, 0) == 0 && blen == sizeof(boost)) {
                append_fmt(json, cap, &pos,
                    "%s{\"name\":\"vm.swapin_iotier_boost\",\"cat\":\"telemetry\",\"ph\":\"C\",\"ts\":%llu,\"pid\":1,\"tid\":0,\"args\":{\"value\":%d}}",
                    first ? "" : ",", (unsigned long long)last_ts, boost);
                first = 0;
            }
            uint64_t grants = 0;
            size_t glen = sizeof(grants);
            if (sysctlbyname("vm.swapin_iotier_grants", &grants, &glen, NULL, 0) == 0 && glen == sizeof(grants)) {
                append_fmt(json, cap, &pos,
                    "%s{\"name\":\"vm.swapin_iotier_grants\",\"cat\":\"telemetry\",\"ph\":\"C\",\"ts\":%llu,\"pid\":1,\"tid\":0,\"args\":{\"value\":%llu}}",
                    first ? "" : ",", (unsigned long long)last_ts, (unsigned long long)grants);
                first = 0;
            }
        }
        append_fmt(json, cap, &pos, "]}\n");
    }
    pthread_mutex_unlock(&g_diag_mu);
    if (json) {
        send_http_json(cfd, 200, "OK", json);
        free(json);
    } else {
        send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
    }
}

/* === End Merged Helpers === */

static void handle_client(int cfd) {
    char hdr[4096];
    size_t hpos = 0;
    int hdr_end = -1;
    while (hpos + 1 < sizeof(hdr)) {
        ssize_t r = read(cfd, hdr + hpos, 1);
        if (r <= 0) break;
        hpos += (size_t)r;
        hdr[hpos] = '\0';
        if (hpos >= 4 && memcmp(hdr + hpos - 4, "\r\n\r\n", 4) == 0) {
            hdr_end = (int)hpos;
            break;
        }
    }
    if (hdr_end < 0) { close(cfd); return; }

    char method[16] = {0}, target[512] = {0};
    if (sscanf(hdr, "%15s %511s", method, target) != 2) {
        send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"bad request\"}\n");
        close(cfd);
        return;
    }
    int64_t content_len = -1;
    char *cl = strcasestr(hdr, "\r\nContent-Length:");
    if (cl) content_len = strtoll(cl + 17, NULL, 10);

    char *qmark = strchr(target, '?');
    const char *query = "";
    if (qmark) { *qmark = '\0'; query = qmark + 1; }

    if (strcmp(target, "/health") == 0) {
        char ips[256], resp[1024];
        get_local_ipv4s(ips, sizeof(ips));
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"daemon\":\"elden-laninstalld\",\"mode\":\"efp-h39c-game\",\"automation\":true,\"ips\":\"%s\",\"active_cred\":\"%s\"}\n",
            ips, active_cred_path());
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/diag") == 0) {
        struct stat st_c, st_l;
        int rc_c = stat(APPS_ROOT, &st_c);
        int err_c = rc_c == 0 ? 0 : errno;
        int rc_l = stat(LEGACY_APPS_ROOT, &st_l);
        int err_l = rc_l == 0 ? 0 : errno;
        struct statvfs vfs;
        long long free_mb = -1, total_mb = -1;
        if (statvfs(APPS_ROOT, &vfs) == 0) {
            free_mb = (long long)((uint64_t)vfs.f_bavail * (uint64_t)vfs.f_frsize / (1024ULL * 1024ULL));
            total_mb = (long long)((uint64_t)vfs.f_blocks * (uint64_t)vfs.f_frsize / (1024ULL * 1024ULL));
        }
        char *st_argv[] = { FPDEC_PATH, "status", "--dev", DEV_PATH, NULL };
        char st_out[1024], st_esc[2048], resp[3072];
        int fp_rc = run_cmd_capture(st_argv, 0, st_out, sizeof(st_out));
        json_escape(st_out, st_esc, sizeof(st_esc));
        struct stat st_d;
        int rc_d = stat(DATA_CONTAINERS_ROOT, &st_d);
        int err_d = rc_d == 0 ? 0 : errno;
        char hw_mach[64] = {0};
        size_t hw_mlen = sizeof(hw_mach) - 1;
        (void)sysctlbyname("hw.machine", hw_mach, &hw_mlen, NULL, 0);
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"apps_root\":\"%s\",\"apps_root_ok\":%s,\"apps_root_errno\":%d,"
            "\"apps_root_mode\":\"%04o\",\"apps_root_uid\":%u,\"apps_root_flags\":\"0x%x\","
            "\"data_root_ok\":%s,\"data_root_errno\":%d,\"hw_machine\":\"%s\","
            "\"free_mb\":%lld,\"total_mb\":%lld,"
            "\"legacy_ok\":%s,\"legacy_errno\":%d,\"fpdec_rc\":%d,\"fpdec\":\"%s\"}\n",
            APPS_ROOT, rc_c == 0 ? "true" : "false", err_c,
            rc_c == 0 ? (unsigned)(st_c.st_mode & 07777) : 0u, rc_c == 0 ? (unsigned)st_c.st_uid : 0u,
            rc_c == 0 ? (unsigned)st_c.st_flags : 0u,
            rc_d == 0 ? "true" : "false", err_d, hw_mach, free_mb, total_mb,
            rc_l == 0 ? "true" : "false", err_l, fp_rc, st_esc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/crashes") == 0 && strcmp(method, "GET") == 0) {
        const char *dirs[2] = {
            "/private/var/mobile/Library/Logs/CrashReporter",
            "/private/var/mobile/Library/Logs/CrashReporter/Retired"
        };
        char *buf = (char *)malloc(32768);
        if (!buf) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t pos = 0;
        pos += (size_t)snprintf(buf + pos, 32768 - pos, "{\"ok\":true,\"files\":[");
        int first = 1;
        for (int di = 0; di < 2; di++) {
            DIR *d = opendir(dirs[di]);
            if (!d) continue;
            struct dirent *e;
            while ((e = readdir(d)) != NULL && pos < 31000) {
                if (e->d_name[0] == '.') continue;
                char full[1024];
                snprintf(full, sizeof(full), "%s/%s", dirs[di], e->d_name);
                struct stat st;
                if (stat(full, &st) != 0 || !S_ISREG(st.st_mode)) continue;
                char esc[512];
                json_escape(e->d_name, esc, sizeof(esc));
                pos += (size_t)snprintf(buf + pos, 32768 - pos,
                    "%s{\"dir\":\"%s\",\"name\":\"%s\",\"size\":%lld,\"mtime\":%lld}",
                    first ? "" : ",", di == 0 ? "root" : "retired", esc,
                    (long long)st.st_size, (long long)st.st_mtime);
                first = 0;
            }
            closedir(d);
        }
        pos += (size_t)snprintf(buf + pos, 32768 - pos, "]}\n");
        send_http_json(cfd, 200, "OK", buf);
        free(buf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/crash") == 0 && strcmp(method, "GET") == 0) {
        char name[256] = {0}, dirp[32] = {0};
        get_query_param(query, "name", name, sizeof(name));
        get_query_param(query, "dir", dirp, sizeof(dirp));
        if (!name[0] || strchr(name, '/') || strstr(name, "..")) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid name\"}\n");
            close(cfd);
            return;
        }
        const char *base = (strcmp(dirp, "retired") == 0)
            ? "/private/var/mobile/Library/Logs/CrashReporter/Retired"
            : "/private/var/mobile/Library/Logs/CrashReporter";
        char full[1024];
        snprintf(full, sizeof(full), "%s/%s", base, name);
        int fd = open(full, O_RDONLY);
        if (fd < 0) {
            char eresp[256];
            snprintf(eresp, sizeof(eresp), "{\"ok\":false,\"error\":\"open failed\",\"errno\":%d}\n", errno);
            send_http_json(cfd, 404, "Not Found", eresp);
            close(cfd);
            return;
        }
        int want_tail = (strstr(query, "tail=1") != NULL);
        struct stat cst;
        const size_t cap = 65536;
        if (want_tail && fstat(fd, &cst) == 0 && (size_t)cst.st_size > cap - 1) {
            (void)lseek(fd, (off_t)((size_t)cst.st_size - (cap - 1)), SEEK_SET);
        }
        char *buf = (char *)malloc(cap);
        ssize_t n = buf ? read(fd, buf, cap - 1) : -1;
        close(fd);
        if (!buf || n < 0) {
            free(buf);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"read failed\"}\n");
            close(cfd);
            return;
        }
        buf[n] = '\0';
        char hdr_out[256];
        int hn = snprintf(hdr_out, sizeof(hdr_out),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %zd\r\nConnection: close\r\n\r\n", n);
        (void)write_all(cfd, hdr_out, (size_t)hn);
        if (n > 0) (void)write_all(cfd, buf, (size_t)n);
        free(buf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/app-data") == 0 && strcmp(method, "GET") == 0) {
        char bundle_id[256] = {0}, file_rel[512] = {0};
        get_query_param(query, "bundle_id", bundle_id, sizeof(bundle_id));
        get_query_param(query, "file", file_rel, sizeof(file_rel));
        if (!bundle_id[0] || strchr(bundle_id, '/') || strstr(bundle_id, "..")) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing or invalid bundle_id\"}\n");
            close(cfd);
            return;
        }
        char cdir[768] = {0};
        if (find_data_container(bundle_id, cdir, sizeof(cdir)) != 0) {
            send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"data container not found\"}\n");
            close(cfd);
            return;
        }
        if (!file_rel[0]) {
            char *out = (char *)calloc(1, 65536);
            if (!out) {
                send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
                close(cfd);
                return;
            }
            size_t pos = 0, cap = 65536;
            char cesc[1024];
            json_escape(cdir, cesc, sizeof(cesc));
            append_fmt(out, cap, &pos, "{\"ok\":true,\"container\":\"%s\",\"files\":[", cesc);
            int first = 1;
            walk_data_container(cdir, "", 0, out, cap, &pos, &first);
            append_fmt(out, cap, &pos, "]}\n");
            send_http_json(cfd, 200, "OK", out);
            free(out);
            close(cfd);
            return;
        }
        if (file_rel[0] == '/' || strstr(file_rel, "..")) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid file path\"}\n");
            close(cfd);
            return;
        }
        char full[1280];
        snprintf(full, sizeof(full), "%s/%s", cdir, file_rel);
        struct stat st;
        int fd = open(full, O_RDONLY);
        if (fd < 0 || fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
            if (fd >= 0) close(fd);
            send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"file not found\"}\n");
            close(cfd);
            return;
        }
        char hdr_out[256];
        int hn = snprintf(hdr_out, sizeof(hdr_out),
            "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
            "Content-Length: %lld\r\nConnection: close\r\n\r\n", (long long)st.st_size);
        (void)write_all(cfd, hdr_out, (size_t)hn);
        uint8_t *io = (uint8_t *)malloc(65536);
        if (io) {
            ssize_t n;
            while ((n = read(fd, io, 65536)) > 0) {
                if (write_all(cfd, io, (size_t)n) != 0) break;
            }
            free(io);
        }
        close(fd);
        close(cfd);
        return;
    }

    if (strcmp(target, "/stageb-diag") == 0 && strcmp(method, "GET") == 0) {
        struct stat st_lib, st_bin, st_pl, st_adi;
        int r_lib = stat("/usr/lib/libunixnu_apple_auth_store.dylib", &st_lib);
        int r_bin = stat("/usr/libexec/unixnu-anisetted", &st_bin);
        int r_pl = stat("/System/Library/LaunchDaemons/org.unixnu.anisetted.plist", &st_pl);
        int r_adi = stat("/private/var/db/unixnu-auth/adi", &st_adi);

        int do_start = (strstr(query, "start=1") != NULL);
        int spawn_rc = -999;
        pid_t spawn_pid = -1;
        if (do_start) {
            (void)mkdir_p("/private/var/db/unixnu-auth/adi", 0755, 0);
            posix_spawn_file_actions_t fa;
            posix_spawn_file_actions_init(&fa);
            posix_spawn_file_actions_addopen(&fa, STDOUT_FILENO, "/private/var/db/unixnu-auth/anisetted.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
            posix_spawn_file_actions_addopen(&fa, STDERR_FILENO, "/private/var/db/unixnu-auth/anisetted.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
            char *aargv[] = { "/usr/libexec/unixnu-anisetted", "--state-dir", "/private/var/db/unixnu-auth/adi", NULL };
            spawn_rc = posix_spawn(&spawn_pid, aargv[0], &fa, NULL, aargv, NULL);
            posix_spawn_file_actions_destroy(&fa);
            if (spawn_rc == 0) {
                usleep(800000);
            }
        }

        char ani_resp[2048] = {0};
        int ani_err = 0;
        int s = socket(AF_INET, SOCK_STREAM, 0);
        if (s >= 0) {
            struct timeval tv = { 3, 0 };
            setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
            setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
            struct sockaddr_in sa;
            memset(&sa, 0, sizeof(sa));
            sa.sin_family = AF_INET;
            sa.sin_port = htons(6969);
            sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            if (connect(s, (struct sockaddr *)&sa, sizeof(sa)) == 0) {
                const char *req = "GET / HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n";
                (void)write_all(s, req, strlen(req));
                ssize_t nr = read(s, ani_resp, sizeof(ani_resp) - 1);
                if (nr > 0) ani_resp[nr] = '\0';
            } else {
                ani_err = errno;
            }
            close(s);
        }

        char log_raw[2048] = {0};
        int lfd = open("/private/var/db/unixnu-auth/anisetted.log", O_RDONLY);
        if (lfd >= 0) {
            ssize_t ln = read(lfd, log_raw, sizeof(log_raw) - 1);
            if (ln > 0) log_raw[ln] = '\0';
            close(lfd);
        }
        char ani_esc[4096], log_esc[4096], resp[9000];
        json_escape(ani_resp, ani_esc, sizeof(ani_esc));
        json_escape(log_raw, log_esc, sizeof(log_esc));
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"stat\":{\"dylib\":%d,\"dylib_sz\":%lld,\"anisetted\":%d,\"anisetted_sz\":%lld,"
            "\"plist\":%d,\"adi_dir\":%d},\"spawn_rc\":%d,\"spawn_pid\":%d,"
            "\"ani_connect_errno\":%d,\"ani_resp\":\"%s\",\"anisetted_log\":\"%s\"}\n",
            r_lib, r_lib == 0 ? (long long)st_lib.st_size : -1LL,
            r_bin, r_bin == 0 ? (long long)st_bin.st_size : -1LL,
            r_pl, r_adi, spawn_rc, (int)spawn_pid,
            ani_err, ani_esc, log_esc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/proc-env") == 0 && strcmp(method, "GET") == 0) {
        int pid = 0;
        const char *pp = strstr(query, "pid=");
        if (pp) pid = atoi(pp + 4);
        char out[8192];
        size_t opos = 0;
        struct stat st_dis;
        int r_dis = stat("/private/var/db/unixnu-auth/disable_auth_compat", &st_dis);
        append_fmt(out, sizeof(out), &opos, "disable_sentinel=%d\n", r_dis);
        if (strstr(query, "dltest=1") != NULL) {
            (void)dlerror();
            void *h = dlopen("/usr/lib/libunixnu_apple_auth_store.dylib", RTLD_LAZY);
            if (h != NULL) {
                append_fmt(out, sizeof(out), &opos, "dlopen=OK\n");
            } else {
                const char *e = dlerror();
                append_fmt(out, sizeof(out), &opos, "dlopen=FAIL err=%s\n", e ? e : "(null)");
            }
        }
        if (pid > 0) {
            int mib[3] = { CTL_KERN, KERN_PROCARGS2, pid };
            size_t sz = 0;
            if (sysctl(mib, 3, NULL, &sz, NULL, 0) != 0 || sz == 0 || sz > 65536) {
                append_fmt(out, sizeof(out), &opos, "sysctl size err=%d sz=%zu\n", errno, sz);
            } else {
                char *buf = (char *)malloc(sz);
                if (!buf) {
                    append_fmt(out, sizeof(out), &opos, "oom\n");
                } else if (sysctl(mib, 3, buf, &sz, NULL, 0) != 0) {
                    append_fmt(out, sizeof(out), &opos, "sysctl read err=%d\n", errno);
                    free(buf);
                } else {
                    int argc = 0;
                    if (sz >= sizeof(int)) memcpy(&argc, buf, sizeof(int));
                    size_t off = sizeof(int);
                    append_fmt(out, sizeof(out), &opos, "pid=%d argc=%d sz=%zu\n", pid, argc, sz);
                    while (off < sz && buf[off] != '\0') off++;
                    if (off > sizeof(int)) append_fmt(out, sizeof(out), &opos, "exec=%.*s\n", (int)(off - sizeof(int)), buf + sizeof(int));
                    while (off < sz && buf[off] == '\0') off++;
                    for (int a = 0; a < argc && off < sz; a++) {
                        while (off < sz && buf[off] != '\0') off++;
                        while (off < sz && buf[off] == '\0') off++;
                    }
                    while (off < sz && opos + 128 < sizeof(out)) {
                        if (buf[off] == '\0') { off++; continue; }
                        const char *kv = buf + off;
                        size_t klen = strnlen(kv, sz - off);
                        if (strncmp(kv, "DYLD_", 5) == 0 || strncmp(kv, "TMPDIR=", 7) == 0 ||
                            strncmp(kv, "HOME=", 5) == 0 || strncmp(kv, "CFFIXED_", 8) == 0 ||
                            strncmp(kv, "RW_", 3) == 0 || strncmp(kv, "UNIXNU_", 7) == 0 ||
                            strncmp(kv, "XPC_", 4) == 0) {
                            append_fmt(out, sizeof(out), &opos, "ENV: %.*s\n", (int)klen, kv);
                        }
                        off += klen + 1;
                    }
                    free(buf);
                }
            }
            if (strstr(query, "regions=1") != NULL) {
                typedef int (*fn_ppi_t)(int, int, uint64_t, void *, int);
                fn_ppi_t ppi = (fn_ppi_t)dlsym(RTLD_DEFAULT, "proc_pidinfo");
                if (!ppi) {
                    append_fmt(out, sizeof(out), &opos, "regions: no proc_pidinfo\n");
                } else {
                    unsigned char rbuf[1272];
                    uint64_t addr = 0;
                    int rcnt = 0, hits = 0, lib_shown = 0;
                    for (int iter = 0; iter < 1024 && opos + 256 < sizeof(out); iter++) {
                        memset(rbuf, 0, sizeof(rbuf));
                        int rn = ppi(pid, 8 /* PROC_PIDREGIONPATHINFO */, addr, rbuf, (int)sizeof(rbuf));
                        if (rn <= 0) break;
                        uint64_t raddr = 0, rsize = 0;
                        memcpy(&raddr, rbuf + 80, sizeof(raddr));
                        memcpy(&rsize, rbuf + 88, sizeof(rsize));
                        const char *rpath = (const char *)(rbuf + 248);
                        rbuf[sizeof(rbuf) - 1] = '\0';
                        rcnt++;
                        if (rpath[0] == '/' && (strstr(rpath, "unixnu") || strstr(rpath, "Elden") || strstr(rpath, "auth_store"))) {
                            append_fmt(out, sizeof(out), &opos, "MAP_HIT: 0x%llx %s\n", (unsigned long long)raddr, rpath);
                            hits++;
                        } else if (rpath[0] == '/' && lib_shown < 5 && strstr(rpath, "/usr/lib/")) {
                            append_fmt(out, sizeof(out), &opos, "MAP_LIB: 0x%llx %s\n", (unsigned long long)raddr, rpath);
                            lib_shown++;
                        }
                        if (rsize == 0 || raddr + rsize <= addr) break;
                        addr = raddr + rsize;
                    }
                    append_fmt(out, sizeof(out), &opos, "regions_scanned=%d map_hits=%d\n", rcnt, hits);
                }
            }
        }
        char hdr_out[256];
        int hlen = snprintf(hdr_out, sizeof(hdr_out),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %zu\r\nConnection: close\r\n\r\n", opos);
        if (hlen > 0) (void)write_all(cfd, hdr_out, (size_t)hlen);
        (void)write_all(cfd, out, opos);
        close(cfd);
        return;
    }

    if (strcmp(target, "/store-log-ingest") == 0 && strcmp(method, "POST") == 0) {
        size_t blen = (content_len > 0) ? (size_t)content_len : 0;
        if (blen > 4096) blen = 4096;
        char body[4097];
        if (blen > 0 && read_exact(cfd, (uint8_t *)body, blen) != 0) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"read body failed\"}\n");
            close(cfd);
            return;
        }
        body[blen] = '\0';
        pthread_mutex_lock(&g_store_log_mu);
        char *p = body;
        while (*p) {
            char *nl = strchr(p, '\n');
            size_t llen = nl ? (size_t)(nl - p) : strlen(p);
            char saved = p[llen];
            p[llen] = '\0';
            int redact = 0;
            for (size_t k = 0; k < sizeof(kStoreLogRedactTokens) / sizeof(kStoreLogRedactTokens[0]); k++) {
                if (strcasestr(p, kStoreLogRedactTokens[k]) != NULL) { redact = 1; break; }
            }
            if (redact) {
                store_log_ring_append_bytes("[REDACTED]\n", 11);
            } else {
                store_log_ring_append_bytes(p, llen);
                store_log_ring_append_bytes("\n", 1);
            }
            p[llen] = saved;
            if (!nl) break;
            p = nl + 1;
        }
        pthread_mutex_unlock(&g_store_log_mu);
        send_http_json(cfd, 200, "OK", "{\"ok\":true}\n");
        close(cfd);
        return;
    }

    if (strcmp(target, "/store-log") == 0 && strcmp(method, "GET") == 0) {
        static const unsigned char g_laninstalld_apfs_pad[40960] __attribute__((used)) = { 1, 2, 3, 4 };
        const size_t kOutCap = 98304;
        char *out = (char *)malloc(kOutCap);
        if (!out) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t opos = 0;
        pthread_mutex_lock(&g_store_log_mu);
        if (g_store_log_len > 0) {
            append_fmt(out, kOutCap, &opos, "=== RING (%zu B) ===\n", g_store_log_len);
            size_t cpy = g_store_log_len;
            if (opos + cpy >= kOutCap) cpy = kOutCap - opos - 1;
            memcpy(out + opos, g_store_log_ring, cpy);
            opos += cpy;
            out[opos] = '\0';
        }
        pthread_mutex_unlock(&g_store_log_mu);
        static const char *const kFixedFiles[] = {
            "/private/var/tmp/unixnu_store.log",
            "/tmp/unixnu_store.log",
            "/private/var/tmp/store_console.log",
            "/private/var/mobile/Library/Caches/com.apple.appstored/unixnu_store.log",
            "/private/var/mobile/tmp/unixnu_store.log",
        };
        for (size_t fi = 0; fi < sizeof(kFixedFiles) / sizeof(kFixedFiles[0]) && opos + 256 < kOutCap; fi++) {
            const char *full = kFixedFiles[fi];
            int fd = open(full, O_RDONLY | O_NOFOLLOW);
            if (fd >= 0) {
                if (fd < 0) continue;
                struct stat st;
                if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode)) {
                    char raw[8193];
                    off_t off = st.st_size > 8192 ? st.st_size - 8192 : 0;
                    if (off > 0) (void)lseek(fd, off, SEEK_SET);
                    ssize_t r = read(fd, raw, 8192);
                    if (r > 0) {
                        raw[r] = '\0';
                        append_fmt(out, kOutCap, &opos, "=== %s (%lld B) ===\n", full, (long long)st.st_size);
                        char *p = raw;
                        while (*p && opos + 64 < kOutCap) {
                            char *nl = strchr(p, '\n');
                            size_t llen = nl ? (size_t)(nl - p) : strlen(p);
                            char sv = p[llen]; p[llen] = '\0';
                            int red = 0;
                            for (size_t k = 0; k < sizeof(kStoreLogRedactTokens)/sizeof(kStoreLogRedactTokens[0]); k++) {
                                if (strcasestr(p, kStoreLogRedactTokens[k]) != NULL) { red = 1; break; }
                            }
                            append_fmt(out, kOutCap, &opos, "%s\n", red ? "[REDACTED]" : p);
                            p[llen] = sv;
                            if (!nl) break;
                            p = nl + 1;
                        }
                    }
                }
                close(fd);
            }
        }
        static const char *const kScanRoots[] = {
            "/private/var/mobile/Containers/Data/InternalDaemon",
            "/private/var/mobile/Containers/Data/Application",
            "/private/var/mobile/Containers/Data/PluginKitPlugin",
            "/private/var/containers/Data/System",
            "/private/var/containers/Data/InternalDaemon",
            "/private/var/containers/Data/Application",
        };
        for (size_t ri = 0; ri < sizeof(kScanRoots) / sizeof(kScanRoots[0]); ri++) {
            DIR *d = opendir(kScanRoots[ri]);
            if (!d) continue;
            struct dirent *de;
            while ((de = readdir(d)) != NULL && opos + 256 < kOutCap) {
                if (de->d_name[0] == '.') continue;
                char full[512];
                snprintf(full, sizeof(full), "%s/%s/tmp/unixnu_store.log", kScanRoots[ri], de->d_name);
                int fd = open(full, O_RDONLY | O_NOFOLLOW);
                if (fd < 0) continue;
                struct stat st;
                if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode)) {
                    char raw[8193];
                    off_t off = st.st_size > 8192 ? st.st_size - 8192 : 0;
                    if (off > 0) (void)lseek(fd, off, SEEK_SET);
                    ssize_t r = read(fd, raw, 8192);
                    if (r > 0) {
                        raw[r] = '\0';
                        append_fmt(out, kOutCap, &opos, "=== %s (%lld B) ===\n", full, (long long)st.st_size);
                        char *p = raw;
                        while (*p && opos + 64 < kOutCap) {
                            char *nl = strchr(p, '\n');
                            size_t llen = nl ? (size_t)(nl - p) : strlen(p);
                            char sv = p[llen]; p[llen] = '\0';
                            int red = 0;
                            for (size_t k = 0; k < sizeof(kStoreLogRedactTokens)/sizeof(kStoreLogRedactTokens[0]); k++) {
                                if (strcasestr(p, kStoreLogRedactTokens[k]) != NULL) { red = 1; break; }
                            }
                            append_fmt(out, kOutCap, &opos, "%s\n", red ? "[REDACTED]" : p);
                            p[llen] = sv;
                            if (!nl) break;
                            p = nl + 1;
                        }
                    }
                }
                close(fd);
            }
            closedir(d);
        }
        if (opos == 0) append_fmt(out, kOutCap, &opos, "[empty]\n");

        char hdr_out[256];
        int hlen = snprintf(hdr_out, sizeof(hdr_out),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %zu\r\nConnection: close\r\n\r\n", opos);
        if (hlen > 0) (void)write_all(cfd, hdr_out, (size_t)hlen);
        (void)write_all(cfd, out, opos);
        free(out);
        close(cfd);
        return;
    }

    if (strcmp(target, "/manifest") == 0 && strcmp(method, "GET") == 0) {
        int fd = open(MANIFEST_PATH, O_RDONLY);
        if (fd < 0) {
            send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"manifest missing\"}\n");
            close(cfd);
            return;
        }
        char buf[16384];
        ssize_t n = read(fd, buf, sizeof(buf) - 1);
        close(fd);
        if (n < 0) n = 0;
        buf[n] = '\0';
        send_http_json(cfd, 200, "OK", buf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/migrate") == 0 && strcmp(method, "POST") == 0) {
        pthread_mutex_lock(&g_install_mu);
        int mk = mkdir_p(APPS_ROOT, 0755, 0);
        int mk_err = mk == 0 ? 0 : errno;
        int moved = 0, reg_ok = 0;
        char logbuf[2048] = {0};
        size_t lpos = 0;
        if (mk == 0) {
            DIR *d = opendir(LEGACY_APPS_ROOT);
            if (d) {
                struct dirent *e;
                while ((e = readdir(d)) != NULL) {
                    if (e->d_name[0] == '.') continue;
                    char src[768], dst[768];
                    snprintf(src, sizeof(src), "%s/%s", LEGACY_APPS_ROOT, e->d_name);
                    snprintf(dst, sizeof(dst), "%s/%s", APPS_ROOT, e->d_name);
                    if (rename(src, dst) == 0) {
                        moved++;
                        DIR *ad = opendir(dst);
                        if (ad) {
                            struct dirent *ae;
                            while ((ae = readdir(ad)) != NULL) {
                                size_t nlen = strlen(ae->d_name);
                                if (nlen > 4 && strcmp(ae->d_name + nlen - 4, ".app") == 0) {
                                    char app_path[1024], rout[512];
                                    snprintf(app_path, sizeof(app_path), "%s/%s", dst, ae->d_name);
                                    char *rargv[] = { APPREGD_PATH, "--register-package", app_path, NULL };
                                    int rrc = run_cmd_capture(rargv, 1, rout, sizeof(rout));
                                    if (rrc == 0) reg_ok++;
                                    lpos += (size_t)snprintf(logbuf + lpos, sizeof(logbuf) - lpos,
                                        "%s:rc=%d;", ae->d_name, rrc);
                                }
                            }
                            closedir(ad);
                        }
                    } else {
                        lpos += (size_t)snprintf(logbuf + lpos, sizeof(logbuf) - lpos,
                            "mv_%s:errno=%d;", e->d_name, errno);
                    }
                }
                closedir(d);
            }
        }
        (void)unlink(MANIFEST_PATH);
        char sout[1024], sesc[2048], lesc[4096], resp[6600];
        int src_rc = run_sync_apps(sout, sizeof(sout));
        pthread_mutex_unlock(&g_install_mu);
        json_escape(sout, sesc, sizeof(sesc));
        json_escape(logbuf, lesc, sizeof(lesc));
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"mkdir_rc\":%d,\"mkdir_errno\":%d,\"moved\":%d,\"reg_ok\":%d,"
            "\"log\":\"%s\",\"sync_rc\":%d,\"sync_out\":\"%s\"}\n",
            (mk == 0 && src_rc == 0) ? "true" : "false", mk, mk_err, moved, reg_ok, lesc, src_rc, sesc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/cred") == 0 && strcmp(method, "POST") == 0) {
        if (content_len <= 0 || content_len > (1 << 20)) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid cred length\"}\n");
            close(cfd);
            return;
        }
        uint8_t *buf = (uint8_t *)malloc((size_t)content_len);
        if (!buf || read_exact(cfd, buf, (size_t)content_len) != 0) {
            free(buf);
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"read cred failed\"}\n");
            close(cfd);
            return;
        }
        char cname[128];
        get_query_param(query, "name", cname, sizeof(cname));
        char dst_path[512];
        (void)mkdir_p(CRED_DIR_PATH, 0700, 0);
        if (cname[0] != '\0') {
            if (strchr(cname, '/') != NULL || strchr(cname, '\\') != NULL || cname[0] == '.') {
                free(buf);
                send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid cred name\"}\n");
                close(cfd);
                return;
            }
            if (strchr(cname, '.') == NULL) {
                snprintf(dst_path, sizeof(dst_path), "%s/%s.cred", CRED_DIR_PATH, cname);
            } else {
                snprintf(dst_path, sizeof(dst_path), "%s/%s", CRED_DIR_PATH, cname);
            }
        } else {
            snprintf(dst_path, sizeof(dst_path), "%s/default.cred", CRED_DIR_PATH);
        }
        if (write_file_atomic(dst_path, buf, (size_t)content_len) != 0) {
            free(buf);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"write cred failed\"}\n");
            close(cfd);
            return;
        }
        /* Seed builtin TestFlight cred into pool if absent so multi-account coexistence works out of the box */
        char tf_dst[512];
        snprintf(tf_dst, sizeof(tf_dst), "%s/builtin_testflight.cred", CRED_DIR_PATH);
        struct stat tst;
        if (stat(tf_dst, &tst) != 0) {
            int sfd = open(DEFAULT_CRED_PATH, O_RDONLY);
            if (sfd >= 0) {
                uint8_t tbuf[8192];
                ssize_t tr = read(sfd, tbuf, sizeof(tbuf));
                close(sfd);
                if (tr > 0) (void)write_file_atomic(tf_dst, tbuf, (size_t)tr);
            }
        }
        free(buf);
        int sync_rc = 0;
        if (strstr(query, "sync=0") == NULL) {
            pthread_mutex_lock(&g_install_mu);
            (void)unlink(MANIFEST_PATH);
            char sout[512];
            sync_rc = run_sync_apps(sout, sizeof(sout));
            pthread_mutex_unlock(&g_install_mu);
        }
        console_log("ELDEN_LANINSTALLD cred_saved path=%s bytes=%lld sync_rc=%d\n", dst_path, (long long)content_len, sync_rc);
        char resp[768];
        snprintf(resp, sizeof(resp), "{\"ok\":true,\"path\":\"%s\",\"bytes\":%lld,\"sync_rc\":%d}\n", dst_path, (long long)content_len, sync_rc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/fp-engine") == 0 && strcmp(method, "GET") == 0) {
        static const char kEngDir[] = "/private/var/db/unixnu-auth/fp-engines";
        char *buf = (char *)malloc(16384);
        if (!buf) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t pos = 0;
        DIR *d = opendir(kEngDir);
        if (!d) {
            snprintf(buf, 16384, "{\"ok\":true,\"dir\":\"%s\",\"exists\":false,\"errno\":%d,\"engines\":[]}\n", kEngDir, errno);
            send_http_json(cfd, 200, "OK", buf);
            free(buf);
            close(cfd);
            return;
        }
        append_fmt(buf, 16384, &pos, "{\"ok\":true,\"dir\":\"%s\",\"exists\":true,\"engines\":[", kEngDir);
        int first = 1;
        struct dirent *e;
        while ((e = readdir(d)) != NULL && pos + 512 < 16384) {
            if (e->d_name[0] == '.') continue;
            char full[1024], esc[512];
            if (snprintf(full, sizeof(full), "%s/%s", kEngDir, e->d_name) >= (int)sizeof(full)) continue;
            struct stat st;
            if (lstat(full, &st) != 0) continue;
            json_escape(e->d_name, esc, sizeof(esc));
            append_fmt(buf, 16384, &pos, "%s{\"name\":\"%s\",\"size\":%lld,\"mtime\":%lld}",
                first ? "" : ",", esc, (long long)st.st_size, (long long)st.st_mtime);
            first = 0;
        }
        closedir(d);
        append_fmt(buf, 16384, &pos, "]}\n");
        send_http_json(cfd, 200, "OK", buf);
        free(buf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/fp-engine") == 0 && strcmp(method, "POST") == 0) {
        if (content_len <= 0 || content_len > (16 << 20)) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid fp-engine length\"}\n");
            close(cfd);
            return;
        }
        char fname[128];
        get_query_param(query, "name", fname, sizeof(fname));
        if (fname[0] == '\0' || strchr(fname, '/') != NULL || strchr(fname, '\\') != NULL || fname[0] == '.') {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid fp-engine name\"}\n");
            close(cfd);
            return;
        }
        (void)mkdir_p("/private/var/db/unixnu-auth/fp-engines", 0755, 0);
        (void)mkdir_p("/private/var/db/unixnu-auth/adi", 0755, 0);
        char dst_path[512], tmp_path[540];
        snprintf(dst_path, sizeof(dst_path), "/private/var/db/unixnu-auth/fp-engines/%s", fname);
        snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", dst_path);
        int wfd = open(tmp_path, O_CREAT | O_WRONLY | O_TRUNC, 0755);
        if (wfd < 0) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"open fp-engine failed\"}\n");
            close(cfd);
            return;
        }
        uint8_t chunk[65536];
        long long rem = content_len;
        int io_err = 0;
        while (rem > 0) {
            size_t want = rem > (long long)sizeof(chunk) ? sizeof(chunk) : (size_t)rem;
            if (read_exact(cfd, chunk, want) != 0 || write_all(wfd, chunk, want) != 0) {
                io_err = 1;
                break;
            }
            rem -= (long long)want;
        }
        close(wfd);
        if (io_err || rename(tmp_path, dst_path) != 0) {
            (void)unlink(tmp_path);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"stream fp-engine failed\"}\n");
            close(cfd);
            return;
        }
        (void)chmod(dst_path, 0755);
        char resp[512];
        snprintf(resp, sizeof(resp), "{\"ok\":true,\"path\":\"%s\",\"bytes\":%lld}\n", dst_path, (long long)content_len);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/sapd-health") == 0 && strcmp(method, "GET") == 0) {
        if (strstr(query, "spawn=1") != NULL) {
            struct stat sst, dst_st;
            if (stat("/private/var/db/unixnu-auth/fp-engines/unixnu-sapd", &sst) == 0) {
                if (stat("/usr/libexec/unixnu-sapd", &dst_st) != 0 || dst_st.st_size != sst.st_size) {
                    int rfd = open("/private/var/db/unixnu-auth/fp-engines/unixnu-sapd", O_RDONLY);
                    int wfd = open("/usr/libexec/unixnu-sapd", O_CREAT | O_WRONLY | O_TRUNC, 0755);
                    if (rfd >= 0 && wfd >= 0) {
                        uint8_t cbuf[65536];
                        ssize_t nr;
                        while ((nr = read(rfd, cbuf, sizeof(cbuf))) > 0) (void)write_all(wfd, cbuf, (size_t)nr);
                    }
                    if (rfd >= 0) close(rfd);
                    if (wfd >= 0) close(wfd);
                    (void)chmod("/usr/libexec/unixnu-sapd", 0755);
                }
                posix_spawn_file_actions_t fa;
                posix_spawn_file_actions_init(&fa);
                posix_spawn_file_actions_addopen(&fa, STDOUT_FILENO, "/private/var/db/unixnu-auth/sapd.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
                posix_spawn_file_actions_addopen(&fa, STDERR_FILENO, "/private/var/db/unixnu-auth/sapd.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
                char *sargv[] = {
                    "/usr/libexec/unixnu-sapd",
                    "--lib-dir", "/private/var/db/unixnu-auth/fp-engines",
                    "--state-dir", "/private/var/db/unixnu-auth/adi",
                    "--port", "8099", NULL
                };
                pid_t spid = -1;
                int src = posix_spawn(&spid, sargv[0], &fa, NULL, sargv, NULL);
                posix_spawn_file_actions_destroy(&fa);
                console_log("ELDEN_LANINSTALLD spawn_sapd rc=%d pid=%d\n", src, (int)spid);
                usleep(400000);
            }
        }
        int sfd = socket(AF_INET, SOCK_STREAM, 0);
        struct sockaddr_in sa;
        memset(&sa, 0, sizeof(sa));
        sa.sin_family = AF_INET;
        sa.sin_port = htons(8099);
        sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        struct timeval tv = { 3, 0 };
        if (sfd >= 0) {
            (void)setsockopt(sfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
            (void)setsockopt(sfd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        }
        if (sfd < 0 || connect(sfd, (struct sockaddr *)&sa, sizeof(sa)) != 0) {
            int cerr = errno;
            if (sfd >= 0) close(sfd);
            char lbuf[1024] = "", lesc[2048] = "", resp[3072];
            int lfd = open("/private/var/db/unixnu-auth/sapd.log", O_RDONLY);
            if (lfd >= 0) {
                ssize_t lr = read(lfd, lbuf, sizeof(lbuf) - 1);
                if (lr > 0) lbuf[lr] = '\0';
                close(lfd);
            }
            json_escape(lbuf, lesc, sizeof(lesc));
            snprintf(resp, sizeof(resp), "{\"ok\":false,\"error\":\"sapd unreachable\",\"errno\":%d,\"log\":\"%s\"}\n", cerr, lesc);
            send_http_json(cfd, 503, "Service Unavailable", resp);
            close(cfd);
            return;
        }
        const char *req = "GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n";
        (void)write_all(sfd, req, strlen(req));
        char rbuf[4096];
        size_t got = 0;
        while (got < sizeof(rbuf) - 1) {
            ssize_t r = read(sfd, rbuf + got, sizeof(rbuf) - 1 - got);
            if (r > 0) {
                got += (size_t)r;
                if (strstr(rbuf, "\r\n\r\n") != NULL && got > 32) {
                    /* Stop if socket has no more immediate bytes; otherwise read until EOF */
                    struct pollfd pfd = { .fd = sfd, .events = POLLIN };
                    if (poll(&pfd, 1, 200) <= 0) break;
                }
            } else {
                break;
            }
        }
        ssize_t n = (ssize_t)got;
        close(sfd);
        if (n <= 0) {
            send_http_json(cfd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"sapd empty\"}\n");
            close(cfd);
            return;
        }
        rbuf[n] = '\0';
        char *body = strstr(rbuf, "\r\n\r\n");
        send_http_json(cfd, 200, "OK", body ? (body + 4) : rbuf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/sync") == 0 && strcmp(method, "POST") == 0) {
        pthread_mutex_lock(&g_install_mu);
        if (strstr(query, "reset=1") != NULL) {
            (void)unlink(MANIFEST_PATH);
        }
        char out[2048], esc[4096], resp[4608];
        int rc = run_sync_apps(out, sizeof(out));
        pthread_mutex_unlock(&g_install_mu);
        json_escape(out, esc, sizeof(esc));
        snprintf(resp, sizeof(resp), "{\"ok\":%s,\"rc\":%d,\"output\":\"%s\"}\n", rc == 0 ? "true" : "false", rc, esc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/install-stream") == 0 && strcmp(method, "POST") == 0) {
        char bundle_id[256], app_name[256];
        get_query_param(query, "bundle_id", bundle_id, sizeof(bundle_id));
        get_query_param(query, "app_name", app_name, sizeof(app_name));
        if (!bundle_id[0] || !app_name[0] || strstr(app_name, "/") || strstr(app_name, "..")) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing or invalid bundle_id/app_name\"}\n");
            close(cfd);
            return;
        }
        pthread_mutex_lock(&g_install_mu);
        (void)mkdir_p(APPS_ROOT, 0755, 0);

        char uuid[37];
        gen_uuid_upper(uuid);
        char container_dir[512], app_dir[768];
        snprintf(container_dir, sizeof(container_dir), "%s/%s", APPS_ROOT, uuid);
        snprintf(app_dir, sizeof(app_dir), "%s/%s", container_dir, app_name);
        char fail_path[768] = {0};
        if (mkdir_p_err(app_dir, 0755, 1, fail_path, sizeof(fail_path)) != 0) {
            int e = errno;
            pthread_mutex_unlock(&g_install_mu);
            char esc_p[1024], eresp[1400];
            json_escape(fail_path, esc_p, sizeof(esc_p));
            snprintf(eresp, sizeof(eresp),
                "{\"ok\":false,\"error\":\"mkdir app_dir failed\",\"errno\":%d,\"strerror\":\"%s\",\"path\":\"%s\"}\n",
                e, strerror(e), esc_p);
            send_http_json(cfd, 500, "Internal Server Error", eresp);
            close(cfd);
            return;
        }
        (void)lchown(container_dir, 501, 501);
        (void)lchown(app_dir, 501, 501);

        uint8_t *io_buf = (uint8_t *)malloc(65536);
        int files = 0;
        uint64_t total_bytes = 0;
        int stream_ok = 1;
        char err_msg[256] = {0};

        while (io_buf) {
            uint32_t path_len = 0, mode = 0;
            uint64_t data_len = 0;
            if (read_exact(cfd, &path_len, 4) != 0) {
                stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "eof reading path_len"); break;
            }
            if (path_len == 0) break; /* clean EOF sentinel */
            if (path_len > 700) {
                stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "path_len too large"); break;
            }
            if (read_exact(cfd, &mode, 4) != 0 || read_exact(cfd, &data_len, 8) != 0) {
                stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "eof reading header"); break;
            }
            char rel[768];
            if (read_exact(cfd, rel, path_len) != 0) {
                stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "eof reading rel path"); break;
            }
            rel[path_len] = '\0';
            if (rel[0] == '/' || strstr(rel, "..") != NULL) {
                stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "bad rel path"); break;
            }
            char full[1280];
            if (strcmp(rel, "iTunesMetadata.plist") == 0)
                snprintf(full, sizeof(full), "%s/iTunesMetadata.plist", container_dir);
            else
                snprintf(full, sizeof(full), "%s/%s", app_dir, rel);

            char *slash = strrchr(full, '/');
            if (slash) {
                *slash = '\0';
                (void)mkdir_p(full, 0755, 1);
                *slash = '/';
            }
            if ((mode & 0170000) == 0120000) {
                char target_ln[1024];
                if (data_len >= sizeof(target_ln) || read_exact(cfd, target_ln, (size_t)data_len) != 0) {
                    stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "symlink read failed"); break;
                }
                target_ln[data_len] = '\0';
                unlink(full);
                (void)symlink(target_ln, full);
                (void)lchown(full, 501, 501);
                files++;
                continue;
            }
            mode_t fmode = (mode_t)(mode & 07777);
            if (fmode == 0) fmode = 0644;
            int out_fd = open(full, O_CREAT | O_WRONLY | O_TRUNC, fmode);
            if (out_fd < 0) {
                stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "open failed errno=%d", errno); break;
            }
            uint64_t rem = data_len;
            while (rem > 0) {
                size_t chunk = rem > 65536 ? 65536 : (size_t)rem;
                if (read_exact(cfd, io_buf, chunk) != 0 || write_all(out_fd, io_buf, chunk) != 0) {
                    stream_ok = 0; snprintf(err_msg, sizeof(err_msg), "stream io failed"); break;
                }
                rem -= chunk;
                total_bytes += chunk;
            }
            (void)fchmod(out_fd, fmode);
            (void)fchown(out_fd, 501, 501);
            close(out_fd);
            if (!stream_ok) break;
            files++;
        }
        free(io_buf);

        if (!stream_ok) {
            rm_rf(container_dir);
            pthread_mutex_unlock(&g_install_mu);
            char resp[512];
            snprintf(resp, sizeof(resp), "{\"ok\":false,\"error\":\"%s\"}\n", err_msg);
            send_http_json(cfd, 400, "Bad Request", resp);
            close(cfd);
            return;
        }

        char meta_path[768], meta_xml[1024];
        snprintf(meta_path, sizeof(meta_path), "%s/.com.apple.mobile_container_manager.metadata.plist", container_dir);
        int mlen = snprintf(meta_xml, sizeof(meta_xml),
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
            "<plist version=\"1.0\">\n<dict>\n"
            "\t<key>MCMMetadataContentClass</key>\n\t<integer>1</integer>\n"
            "\t<key>MCMMetadataIdentifier</key>\n\t<string>%s</string>\n"
            "\t<key>MCMMetadataSchemaVersion</key>\n\t<integer>1</integer>\n"
            "\t<key>MCMMetadataUUID</key>\n\t<string>%s</string>\n"
            "</dict>\n</plist>\n", bundle_id, uuid);
        int mfd = open(meta_path, O_CREAT | O_WRONLY | O_TRUNC, 0644);
        if (mfd >= 0) {
            (void)write_all(mfd, meta_xml, (size_t)mlen);
            (void)fchown(mfd, 501, 501);
            close(mfd);
        }

        /* Atomic official-style upgrade: register the newly staged bundle first, then remove all older
         * bundle containers for the same bundle_id (never touching Data containers), and rebuild manifest. */
        char *reg_argv[] = { APPREGD_PATH, "--register-package", app_dir, NULL };
        char reg_out[1024], reg_esc[2048];
        int reg_rc = run_cmd_capture(reg_argv, 1, reg_out, sizeof(reg_out));
        json_escape(reg_out, reg_esc, sizeof(reg_esc));

        int removed_old = 0, remove_errs = 0;
        if (reg_rc == 0) {
            (void)remove_bundles_matching(bundle_id, app_name, uuid, &removed_old, &remove_errs);
            /* Reset FairPlay manifest so stale old-UUID entries are purged cleanly */
            (void)unlink(MANIFEST_PATH);
        }

        char sync_out[1024], sync_esc[2048];
        int sync_rc = run_sync_apps(sync_out, sizeof(sync_out));
        json_escape(sync_out, sync_esc, sizeof(sync_esc));

        pthread_mutex_unlock(&g_install_mu);

        console_log("ELDEN_LANINSTALLD install_done id=%s uuid=%s files=%d bytes=%llu reg_rc=%d removed_old=%d rm_err=%d sync_rc=%d\n",
            bundle_id, uuid, files, (unsigned long long)total_bytes, reg_rc, removed_old, remove_errs, sync_rc);

        char resp[6144];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"bundle_id\":\"%s\",\"uuid\":\"%s\",\"app_path\":\"%s\",\"files\":%d,\"bytes\":%llu,"
            "\"removed_old_bundles\":%d,\"remove_errors\":%d,"
            "\"reg_rc\":%d,\"reg_out\":\"%s\",\"sync_rc\":%d,\"sync_out\":\"%s\"}\n",
            (reg_rc == 0 && sync_rc == 0 && remove_errs == 0) ? "true" : "false",
            bundle_id, uuid, app_dir, files, (unsigned long long)total_bytes,
            removed_old, remove_errs,
            reg_rc, reg_esc, sync_rc, sync_esc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/uninstall") == 0 && strcmp(method, "POST") == 0) {
        char bundle_id[256] = {0}, keep_data_s[16] = {0};
        get_query_param(query, "bundle_id", bundle_id, sizeof(bundle_id));
        get_query_param(query, "keep_data", keep_data_s, sizeof(keep_data_s));
        if (!bundle_id[0] || strchr(bundle_id, '/') || strstr(bundle_id, "..")) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing or invalid bundle_id\"}\n");
            close(cfd);
            return;
        }
        int keep_data = (strcmp(keep_data_s, "1") == 0 || strcmp(keep_data_s, "true") == 0);
        pthread_mutex_lock(&g_install_mu);

        char *unreg_argv[] = { APPREGD_PATH, "--unregister-id", bundle_id, NULL };
        char unreg_out[1024], unreg_esc[2048];
        int unreg_rc = run_cmd_capture(unreg_argv, 1, unreg_out, sizeof(unreg_out));
        json_escape(unreg_out, unreg_esc, sizeof(unreg_esc));

        int bundles_rm = 0, b_err = 0, data_rm = 0, plug_rm = 0, d_err = 0;
        (void)remove_bundles_matching(bundle_id, NULL, NULL, &bundles_rm, &b_err);
        if (!keep_data) {
            (void)remove_data_containers_matching(bundle_id, &data_rm, &plug_rm, &d_err);
        }

        (void)unlink(MANIFEST_PATH);
        char sync_out[1024], sync_esc[2048];
        int sync_rc = run_sync_apps(sync_out, sizeof(sync_out));
        json_escape(sync_out, sync_esc, sizeof(sync_esc));

        pthread_mutex_unlock(&g_install_mu);

        console_log("ELDEN_LANINSTALLD uninstall_done id=%s keep_data=%d unreg_rc=%d bundles_rm=%d data_rm=%d plug_rm=%d errs=%d sync_rc=%d\n",
            bundle_id, keep_data, unreg_rc, bundles_rm, data_rm, plug_rm, b_err + d_err, sync_rc);

        char resp[6144];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"bundle_id\":\"%s\",\"keep_data\":%s,\"unreg_rc\":%d,\"unreg_out\":\"%s\","
            "\"bundles_removed\":%d,\"data_removed\":%d,\"plugins_removed\":%d,\"remove_errors\":%d,"
            "\"sync_rc\":%d,\"sync_out\":\"%s\"}\n",
            (b_err == 0 && d_err == 0 && sync_rc == 0) ? "true" : "false",
            bundle_id, keep_data ? "true" : "false", unreg_rc, unreg_esc,
            bundles_rm, data_rm, plug_rm, b_err + d_err, sync_rc, sync_esc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/dedupe") == 0 && strcmp(method, "POST") == 0) {
        char bundle_id[256] = {0}, keep_uuid[64] = {0};
        get_query_param(query, "bundle_id", bundle_id, sizeof(bundle_id));
        get_query_param(query, "keep_uuid", keep_uuid, sizeof(keep_uuid));
        if (!bundle_id[0] || !keep_uuid[0] || strchr(bundle_id, '/') || strstr(bundle_id, "..") ||
            strchr(keep_uuid, '/') || strstr(keep_uuid, "..")) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing or invalid bundle_id/keep_uuid\"}\n");
            close(cfd);
            return;
        }
        char keep_dir[512];
        snprintf(keep_dir, sizeof(keep_dir), "%s/%s", APPS_ROOT, keep_uuid);
        struct stat kst;
        if (stat(keep_dir, &kst) != 0 || !S_ISDIR(kst.st_mode)) {
            send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"keep_uuid not found\"}\n");
            close(cfd);
            return;
        }
        pthread_mutex_lock(&g_install_mu);
        int removed = 0, errs = 0;
        (void)remove_bundles_matching(bundle_id, NULL, keep_uuid, &removed, &errs);
        /* Re-register the kept bundle to refresh LaunchServices */
        char reg_out[1024] = "", reg_esc[2048] = "";
        int reg_rc = -1;
        DIR *kd = opendir(keep_dir);
        if (kd) {
            struct dirent *ke;
            while ((ke = readdir(kd)) != NULL) {
                size_t nl = strlen(ke->d_name);
                if (nl > 4 && strcmp(ke->d_name + nl - 4, ".app") == 0) {
                    char app_dir[768];
                    snprintf(app_dir, sizeof(app_dir), "%s/%s", keep_dir, ke->d_name);
                    char *rargv[] = { APPREGD_PATH, "--register-package", app_dir, NULL };
                    reg_rc = run_cmd_capture(rargv, 1, reg_out, sizeof(reg_out));
                    break;
                }
            }
            closedir(kd);
        }
        json_escape(reg_out, reg_esc, sizeof(reg_esc));
        (void)unlink(MANIFEST_PATH);
        char sout[1024], sesc[2048];
        int sync_rc = run_sync_apps(sout, sizeof(sout));
        json_escape(sout, sesc, sizeof(sesc));
        pthread_mutex_unlock(&g_install_mu);
        char resp[6144];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"bundle_id\":\"%s\",\"keep_uuid\":\"%s\",\"removed_old_bundles\":%d,\"remove_errors\":%d,"
            "\"reg_rc\":%d,\"reg_out\":\"%s\",\"sync_rc\":%d,\"sync_out\":\"%s\"}\n",
            (errs == 0 && reg_rc == 0 && sync_rc == 0) ? "true" : "false",
            bundle_id, keep_uuid, removed, errs, reg_rc, reg_esc, sync_rc, sesc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }
    if (strcmp(target, "/gpu-diag") == 0 && strcmp(method, "GET") == 0) {
        handle_gpu_diag(cfd, query);
        close(cfd);
        return;
    }
    if (strcmp(target, "/signal") == 0 && strcmp(method, "POST") == 0) {
        char pid_s[32] = {0}, sig_s[32] = {0}, confirm_s[16] = {0};
        get_query_param(query, "pid", pid_s, sizeof(pid_s));
        get_query_param(query, "sig", sig_s, sizeof(sig_s));
        get_query_param(query, "confirm", confirm_s, sizeof(confirm_s));
        int pid = pid_s[0] ? atoi(pid_s) : 0;
        int sig = sig_s[0] ? atoi(sig_s) : 0;
        if (strcmp(confirm_s, "1") != 0 || pid <= 1 || (sig != SIGABRT && sig != SIGTERM)) {
            send_http_json(cfd, 400, "Bad Request",
                "{\"ok\":false,\"error\":\"require confirm=1, pid>1, sig in {6,15}\"}\n");
            close(cfd);
            return;
        }
        errno = 0;
        int rc = kill((pid_t)pid, sig);
        int err = errno;
        char resp[192];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"pid\":%d,\"sig\":%d,\"rc\":%d,\"errno\":%d}\n",
            rc == 0 ? "true" : "false", pid, sig, rc, err);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }
    if (strcmp(target, "/stack") == 0 && strcmp(method, "GET") == 0) {
        char pid_s[32] = {0};
        get_query_param(query, "pid", pid_s, sizeof(pid_s));
        int pid = pid_s[0] ? atoi(pid_s) : 0;
        if (pid <= 0) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"missing_or_invalid_pid\"}\n");
            close(cfd);
            return;
        }
        typedef int (*fn_proc_pidinfo)(int, int, uint64_t, void *, int);
        typedef kern_return_t (*fn_task_for_pid)(mach_port_t, int, mach_port_t *);
        typedef kern_return_t (*fn_mach_vm_read_overwrite)(vm_map_t, uint64_t, uint64_t, uint64_t, uint64_t *);
        static fn_proc_pidinfo s_st_pidinfo = NULL;
        static fn_task_for_pid s_st_tfp = NULL;
        static fn_mach_vm_read_overwrite s_st_vmro = NULL;
        static int s_st_resolved = 0;
        if (!s_st_resolved) {
            s_st_pidinfo = (fn_proc_pidinfo)dlsym(RTLD_DEFAULT, "proc_pidinfo");
            s_st_tfp = (fn_task_for_pid)dlsym(RTLD_DEFAULT, "task_for_pid");
            s_st_vmro = (fn_mach_vm_read_overwrite)dlsym(RTLD_DEFAULT, "mach_vm_read_overwrite");
            s_st_resolved = 1;
        }
        if (!s_st_tfp) {
            send_http_json(cfd, 501, "Not Implemented", "{\"ok\":false,\"error\":\"no_task_for_pid\"}\n");
            close(cfd);
            return;
        }
        mach_port_t task = MACH_PORT_NULL;
        kern_return_t kr = s_st_tfp(mach_task_self(), pid, &task);
        if (kr != KERN_SUCCESS || task == MACH_PORT_NULL) {
            char ebuf[160];
            snprintf(ebuf, sizeof(ebuf),
                "{\"ok\":false,\"pid\":%d,\"error\":\"task_for_pid\",\"kr\":%d}\n", pid, (int)kr);
            send_http_json(cfd, 200, "OK", ebuf);
            close(cfd);
            return;
        }
        char *out = (char *)calloc(1, 131072);
        if (!out) {
            mach_port_deallocate(mach_task_self(), task);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        struct elden_st_threadinfo {
            uint64_t pth_user_time;
            uint64_t pth_system_time;
            int32_t  pth_cpu_usage;
            int32_t  pth_policy;
            int32_t  pth_run_state;
            int32_t  pth_flags;
            int32_t  pth_sleep_time;
            int32_t  pth_curpri;
            int32_t  pth_priority;
            int32_t  pth_maxpriority;
            char     pth_name[64];
        };
        size_t pos = 0, cap = 131072;
        uint64_t sc_slide = 0, sc_base = 0;
        uint32_t dyld_ver = 0, img_count = 0;
        uint64_t img_arr_addr = 0;
        struct task_dyld_info dyld_info;
        memset(&dyld_info, 0, sizeof(dyld_info));
        mach_msg_type_number_t dcnt = TASK_DYLD_INFO_COUNT;
        if (task_info(task, TASK_DYLD_INFO, (task_info_t)&dyld_info, &dcnt) == KERN_SUCCESS &&
            dyld_info.all_image_info_addr != 0) {
            struct dyld_all_image_infos aii;
            memset(&aii, 0, sizeof(aii));
            uint64_t got = 0;
            vm_size_t vgot = 0;
            kern_return_t rkr = s_st_vmro
                ? s_st_vmro(task, (uint64_t)dyld_info.all_image_info_addr, (uint64_t)sizeof(aii), (uint64_t)(uintptr_t)&aii, &got)
                : vm_read_overwrite(task, (vm_address_t)dyld_info.all_image_info_addr, (vm_size_t)sizeof(aii), (vm_address_t)&aii, &vgot);
            if (rkr == KERN_SUCCESS) {
                dyld_ver = aii.version;
                img_count = aii.infoArrayCount;
                img_arr_addr = (uint64_t)(uintptr_t)aii.infoArray;
                sc_slide = (uint64_t)aii.sharedCacheSlide;
                sc_base = (uint64_t)aii.sharedCacheBaseAddress;
            }
        }
        append_fmt(out, cap, &pos,
            "{\"ok\":true,\"pid\":%d,\"dyld_version\":%u,\"image_count\":%u,"
            "\"shared_cache_base\":\"0x%llx\",\"shared_cache_slide\":\"0x%llx\",\"images\":[",
            pid, dyld_ver, img_count, (unsigned long long)sc_base, (unsigned long long)sc_slide);
        if (img_arr_addr != 0 && img_count > 0) {
            uint32_t to_read = img_count > 48u ? 48u : img_count;
            struct dyld_image_info imgs[48];
            memset(imgs, 0, sizeof(imgs));
            uint64_t got = 0;
            vm_size_t vgot = 0;
            uint64_t bytes = (uint64_t)to_read * sizeof(struct dyld_image_info);
            kern_return_t rkr = s_st_vmro
                ? s_st_vmro(task, img_arr_addr, bytes, (uint64_t)(uintptr_t)imgs, &got)
                : vm_read_overwrite(task, (vm_address_t)img_arr_addr, (vm_size_t)bytes, (vm_address_t)imgs, &vgot);
            if (rkr == KERN_SUCCESS) {
                int emitted = 0;
                for (uint32_t i = 0; i < img_count && emitted < 32 && pos + 256 < cap; i++) {
                    struct dyld_image_info cur;
                    if (i < to_read) {
                        cur = imgs[i];
                    } else {
                        uint64_t g1 = 0;
                        vm_size_t vg1 = 0;
                        uint64_t ea = img_arr_addr + (uint64_t)i * sizeof(struct dyld_image_info);
                        kern_return_t ek = s_st_vmro
                            ? s_st_vmro(task, ea, (uint64_t)sizeof(cur), (uint64_t)(uintptr_t)&cur, &g1)
                            : vm_read_overwrite(task, (vm_address_t)ea, (vm_size_t)sizeof(cur), (vm_address_t)&cur, &vg1);
                        if (ek != KERN_SUCCESS) break;
                    }
                    char ipath[256];
                    memset(ipath, 0, sizeof(ipath));
                    if (cur.imageFilePath != NULL) {
                        uint64_t g2 = 0;
                        vm_size_t vg2 = 0;
                        (void)(s_st_vmro
                            ? s_st_vmro(task, (uint64_t)(uintptr_t)cur.imageFilePath, sizeof(ipath) - 1, (uint64_t)(uintptr_t)ipath, &g2)
                            : vm_read_overwrite(task, (vm_address_t)cur.imageFilePath, sizeof(ipath) - 1, (vm_address_t)ipath, &vg2));
                        ipath[sizeof(ipath) - 1] = '\0';
                    }
                    const char *base = strrchr(ipath, '/');
                    base = base ? (base + 1) : ipath;
                    int important = (i < 24u) ||
                        strstr(base, "NativeAdrenoMetalV2") != NULL ||
                        strstr(base, "QuartzCore") != NULL ||
                        strstr(base, "IOMobileFramebuffer") != NULL ||
                        strcmp(base, "Metal") == 0;
                    if (!important) continue;
                    char besc[256];
                    json_escape(base, besc, sizeof(besc));
                    append_fmt(out, cap, &pos, "%s{\"idx\":%u,\"addr\":\"0x%llx\",\"name\":\"%s\"}",
                        emitted ? "," : "", i, (unsigned long long)(uintptr_t)cur.imageLoadAddress, besc);
                    emitted++;
                }
            }
        }
        append_fmt(out, cap, &pos, "],\"threads\":[");
        thread_act_array_t threads = NULL;
        mach_msg_type_number_t tcount = 0;
        kr = task_threads(task, &threads, &tcount);
        if (kr == KERN_SUCCESS && threads != NULL) {
            mach_msg_type_number_t limit = tcount > 64u ? 64u : tcount;
            int temitted = 0;
            for (mach_msg_type_number_t i = 0; i < limit && pos + 1024 < cap; i++) {
                thread_identifier_info_data_t idinfo;
                memset(&idinfo, 0, sizeof(idinfo));
                mach_msg_type_number_t icnt = THREAD_IDENTIFIER_INFO_COUNT;
                uint64_t tid = 0;
                if (thread_info(threads[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&idinfo, &icnt) == KERN_SUCCESS) {
                    tid = idinfo.thread_id;
                }
                struct elden_st_threadinfo ti;
                memset(&ti, 0, sizeof(ti));
                if (tid != 0 && s_st_pidinfo) {
                    (void)s_st_pidinfo(pid, 15 /* PROC_PIDTHREADID64INFO */, tid, &ti, (int)sizeof(ti));
                    ti.pth_name[sizeof(ti.pth_name) - 1] = '\0';
                }
                arm_thread_state64_t st;
                memset(&st, 0, sizeof(st));
                mach_msg_type_number_t scnt = ARM_THREAD_STATE64_COUNT;
                kern_return_t skr = thread_get_state(threads[i], ARM_THREAD_STATE64, (thread_state_t)&st, &scnt);
                uint64_t pc = 0, lr = 0, fp = 0, sp = 0;
                uint32_t cpsr = 0;
                if (skr == KERN_SUCCESS) {
                    pc = (uint64_t)st.__pc;
                    lr = (uint64_t)st.__lr;
                    fp = (uint64_t)st.__fp;
                    sp = (uint64_t)st.__sp;
                    cpsr = st.__cpsr;
                }
                char nesc[192];
                json_escape(ti.pth_name, nesc, sizeof(nesc));
                uint64_t pc_s = pc & 0x0000007fffffffffULL;
                uint64_t lr_s = lr & 0x0000007fffffffffULL;
                append_fmt(out, cap, &pos,
                    "%s{\"tid\":%llu,\"name\":\"%s\",\"cpu_usage\":%d,\"run_state\":%d,"
                    "\"user_ms\":%llu,\"sys_ms\":%llu,\"state_kr\":%d,"
                    "\"pc\":\"0x%llx\",\"lr\":\"0x%llx\",\"fp\":\"0x%llx\",\"sp\":\"0x%llx\",\"cpsr\":\"0x%x\",\"frames\":[",
                    temitted ? "," : "", (unsigned long long)tid, nesc,
                    ti.pth_cpu_usage, ti.pth_run_state,
                    (unsigned long long)(ti.pth_user_time / 1000000ULL),
                    (unsigned long long)(ti.pth_system_time / 1000000ULL),
                    (int)skr,
                    (unsigned long long)pc_s, (unsigned long long)lr_s,
                    (unsigned long long)fp, (unsigned long long)sp, cpsr);
                if (skr == KERN_SUCCESS) {
                    uint64_t cur_fp = fp & 0x0000007fffffffffULL;
                    for (int f = 0; f < 12; f++) {
                        if (cur_fp == 0 || (cur_fp & 7ULL) != 0) break;
                        uint64_t pair[2] = {0, 0};
                        uint64_t got = 0;
                        vm_size_t vgot = 0;
                        kern_return_t fkr = s_st_vmro
                            ? s_st_vmro(task, cur_fp, 16ULL, (uint64_t)(uintptr_t)pair, &got)
                            : vm_read_overwrite(task, (vm_address_t)cur_fp, 16, (vm_address_t)pair, &vgot);
                        if (fkr != KERN_SUCCESS || (s_st_vmro ? got : (uint64_t)vgot) != 16ULL) break;
                        uint64_t nfp = pair[0] & 0x0000007fffffffffULL;
                        uint64_t ret = pair[1] & 0x0000007fffffffffULL;
                        if (ret == 0) break;
                        append_fmt(out, cap, &pos, "%s\"0x%llx\"", f ? "," : "", (unsigned long long)ret);
                        if (nfp <= cur_fp || nfp - cur_fp > (16ULL << 20)) break;
                        cur_fp = nfp;
                    }
                }
                append_fmt(out, cap, &pos, "]}");
                temitted++;
                mach_port_deallocate(mach_task_self(), threads[i]);
            }
            for (mach_msg_type_number_t i = limit; i < tcount; i++) {
                mach_port_deallocate(mach_task_self(), threads[i]);
            }
            vm_deallocate(mach_task_self(), (vm_address_t)threads, (vm_size_t)tcount * sizeof(thread_act_t));
        }
        append_fmt(out, cap, &pos, "]}\n");
        mach_port_deallocate(mach_task_self(), task);
        send_http_json(cfd, 200, "OK", out);
        free(out);
        close(cfd);
        return;
    }
    if (strcmp(target, "/kthreads") == 0 && strcmp(method, "GET") == 0) {
        char pid_s[32] = {0};
        get_query_param(query, "pid", pid_s, sizeof(pid_s));
        int pid = pid_s[0] ? atoi(pid_s) : 0;
        if (pid < 0) pid = 0;
        typedef int (*fn_proc_pidinfo)(int, int, uint64_t, void *, int);
        static fn_proc_pidinfo s_kt_pidinfo = NULL;
        static int s_kt_resolved = 0;
        if (!s_kt_resolved) {
            s_kt_pidinfo = (fn_proc_pidinfo)dlsym(RTLD_DEFAULT, "proc_pidinfo");
            s_kt_resolved = 1;
        }
        if (!s_kt_pidinfo) {
            send_http_json(cfd, 501, "Not Implemented", "{\"ok\":false,\"error\":\"no_proc_pidinfo\"}\n");
            close(cfd);
            return;
        }
        /* Match Darwin XNU <sys/proc_info.h> struct proc_threadinfo layout exactly. */
        struct elden_proc_threadinfo {
            uint64_t pth_user_time;
            uint64_t pth_system_time;
            int32_t  pth_cpu_usage;
            int32_t  pth_policy;
            int32_t  pth_run_state;
            int32_t  pth_flags;
            int32_t  pth_sleep_time;
            int32_t  pth_curpri;
            int32_t  pth_priority;
            int32_t  pth_maxpriority;
            char     pth_name[64];
        };
        enum {
            kMaxTids = 512,
            kFlavorThreadInfo = 5,
            kFlavorListThreads = 6,
            kFlavorThreadId64Info = 15,
            kFlavorListThreadIds = 28
        };
        uint64_t tids[kMaxTids];
        memset(tids, 0, sizeof(tids));
        int list_flavor = kFlavorListThreadIds;
        int info_flavor = kFlavorThreadId64Info;
        errno = 0;
        int list_bytes = s_kt_pidinfo(pid, list_flavor, 0, tids, (int)sizeof(tids));
        int list_errno = errno;
        if (list_bytes <= 0) {
            list_flavor = kFlavorListThreads;
            info_flavor = kFlavorThreadInfo;
            memset(tids, 0, sizeof(tids));
            errno = 0;
            list_bytes = s_kt_pidinfo(pid, list_flavor, 0, tids, (int)sizeof(tids));
            list_errno = errno;
        }
        if (list_bytes <= 0) {
            char err_buf[192];
            snprintf(err_buf, sizeof(err_buf),
                "{\"ok\":false,\"pid\":%d,\"error\":\"listthreads\",\"rc\":%d,\"errno\":%d}\n",
                pid, list_bytes, list_errno);
            send_http_json(cfd, 200, "OK", err_buf);
            close(cfd);
            return;
        }
        int ntids = list_bytes / (int)sizeof(uint64_t);
        if (ntids > kMaxTids) ntids = kMaxTids;
        struct elden_kt_row {
            uint64_t tid;
            uint64_t user_ms;
            uint64_t sys_ms;
            uint64_t cpu_ms;
            int32_t  cpu_usage;
            int32_t  pri;
            int32_t  run_state;
            int32_t  flags;
            char     name[64];
        };
        struct elden_kt_row *rows = (struct elden_kt_row *)calloc((size_t)ntids, sizeof(*rows));
        char *out = (char *)calloc(1, 65536);
        if (!rows || !out) {
            free(rows);
            free(out);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        int nrows = 0, info_fails = 0, last_err = 0;
        for (int i = 0; i < ntids; i++) {
            struct elden_proc_threadinfo ti;
            memset(&ti, 0, sizeof(ti));
            errno = 0;
            int got = s_kt_pidinfo(pid, info_flavor, tids[i], &ti, (int)sizeof(ti));
            if (got != (int)sizeof(ti)) {
                info_fails++;
                last_err = errno;
                continue;
            }
            struct elden_kt_row *r = &rows[nrows++];
            r->tid = tids[i];
            /* XNU bsd_kern.c:1094-1095 already returns pth_user_time/pth_system_time in ns. */
            r->user_ms = ti.pth_user_time / 1000000ULL;
            r->sys_ms = ti.pth_system_time / 1000000ULL;
            r->cpu_ms = r->user_ms + r->sys_ms;
            r->cpu_usage = ti.pth_cpu_usage;
            r->pri = ti.pth_curpri;
            r->run_state = ti.pth_run_state;
            r->flags = ti.pth_flags;
            memcpy(r->name, ti.pth_name, sizeof(r->name) - 1);
            r->name[sizeof(r->name) - 1] = '\0';
        }
        for (int i = 1; i < nrows; i++) {
            struct elden_kt_row cur = rows[i];
            int j = i - 1;
            while (j >= 0 && rows[j].cpu_ms < cur.cpu_ms) {
                rows[j + 1] = rows[j];
                j--;
            }
            rows[j + 1] = cur;
        }
        size_t pos = 0, cap = 65536;
        append_fmt(out, cap, &pos,
            "{\"ok\":true,\"pid\":%d,\"count\":%d,\"info_fails\":%d,\"last_errno\":%d,\"threads\":[",
            pid, nrows, info_fails, last_err);
        for (int i = 0; i < nrows && pos + 320 < cap; i++) {
            char nesc[192];
            json_escape(rows[i].name, nesc, sizeof(nesc));
            append_fmt(out, cap, &pos,
                "%s{\"tid\":%llu,\"name\":\"%s\",\"user_ms\":%llu,\"sys_ms\":%llu,"
                "\"cpu_ms\":%llu,\"cpu_usage\":%d,\"pri\":%d,\"run_state\":%d,\"flags\":%d}",
                i ? "," : "", (unsigned long long)rows[i].tid, nesc,
                (unsigned long long)rows[i].user_ms, (unsigned long long)rows[i].sys_ms,
                (unsigned long long)rows[i].cpu_ms, rows[i].cpu_usage,
                rows[i].pri, rows[i].run_state, rows[i].flags);
        }
        append_fmt(out, cap, &pos, "]}\n");
        send_http_json(cfd, 200, "OK", out);
        free(rows);
        free(out);
        close(cfd);
        return;
    }
    if (strcmp(target, "/net-diag") == 0 && strcmp(method, "GET") == 0) {
        char *out = (char *)calloc(1, 32768);
        size_t pos = 0, cap = 32768;
        if (!out) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false}\n");
            close(cfd);
            return;
        }
        /* 1. Interfaces via getifaddrs */
        append_fmt(out, cap, &pos, "=== INTERFACES ===\n");
        struct ifaddrs *ifas = NULL;
        if (getifaddrs(&ifas) == 0) {
            for (struct ifaddrs *ifa = ifas; ifa && pos + 256 < cap; ifa = ifa->ifa_next) {
                if (!ifa->ifa_addr || ifa->ifa_addr->sa_family != AF_INET) continue;
                char ip[INET_ADDRSTRLEN] = "", mask[INET_ADDRSTRLEN] = "";
                inet_ntop(AF_INET, &((struct sockaddr_in *)ifa->ifa_addr)->sin_addr, ip, sizeof(ip));
                if (ifa->ifa_netmask)
                    inet_ntop(AF_INET, &((struct sockaddr_in *)ifa->ifa_netmask)->sin_addr, mask, sizeof(mask));
                append_fmt(out, cap, &pos, "%s flags=0x%x ip=%s mask=%s\n",
                    ifa->ifa_name, ifa->ifa_flags, ip, mask);
            }
            freeifaddrs(ifas);
        }
        /* 2. IPv4 Routing table via sysctl NET_RT_DUMP */
        append_fmt(out, cap, &pos, "\n=== ROUTES (AF_INET) ===\n");
        int mib[6] = { CTL_NET, PF_ROUTE, 0, AF_INET, NET_RT_DUMP, 0 };
        size_t rlen = 0;
        if (sysctl(mib, 6, NULL, &rlen, NULL, 0) == 0 && rlen > 0 && rlen < 512 * 1024) {
            char *rbuf = (char *)malloc(rlen);
            if (rbuf && sysctl(mib, 6, rbuf, &rlen, NULL, 0) == 0) {
                char *lim = rbuf + rlen;
                for (char *next = rbuf; next < lim && pos + 256 < cap; ) {
                    struct elden_rt_msghdr *rtm = (struct elden_rt_msghdr *)next;
                    if (rtm->rtm_msglen == 0) break;
                    next += rtm->rtm_msglen;
                    if (!(rtm->rtm_flags & RTF_UP)) continue;
                    struct sockaddr *sa = (struct sockaddr *)(rtm + 1);
                    char dst[64] = "-", gw[64] = "-", msk[64] = "-", ifn[IF_NAMESIZE] = "?";
                    if_indextoname(rtm->rtm_index, ifn);
                    for (int i = 0; i < RTAX_MAX; i++) {
                        if (!(rtm->rtm_addrs & (1 << i))) continue;
                        char tmp[64] = "";
                        if (sa->sa_family == AF_INET) {
                            inet_ntop(AF_INET, &((struct sockaddr_in *)sa)->sin_addr, tmp, sizeof(tmp));
                        } else if (sa->sa_family == AF_LINK) {
                            snprintf(tmp, sizeof(tmp), "link#%d", ((struct sockaddr_dl *)sa)->sdl_index);
                        }
                        if (i == RTAX_DST && tmp[0]) snprintf(dst, sizeof(dst), "%s", tmp);
                        else if (i == RTAX_GATEWAY && tmp[0]) snprintf(gw, sizeof(gw), "%s", tmp);
                        else if (i == RTAX_NETMASK && tmp[0]) snprintf(msk, sizeof(msk), "%s", tmp);
                        size_t step = sa->sa_len ? ((sa->sa_len + sizeof(uint32_t) - 1) & ~(sizeof(uint32_t) - 1)) : sizeof(uint32_t);
                        sa = (struct sockaddr *)((char *)sa + step);
                    }
                    append_fmt(out, cap, &pos, "dst=%-15s gw=%-15s mask=%-15s if=%s flags=0x%x\n",
                        dst, gw, msk, ifn, rtm->rtm_flags);
                }
            }
            free(rbuf);
        }
        /* 3. SCDynamicStore (configd) keys */
        append_fmt(out, cap, &pos, "\n=== SCDYNAMICSTORE ===\n");
        static void *s_sch = NULL;
        static fn_SCDynamicStoreCreate fn_create = NULL;
        static fn_SCDynamicStoreCopyValue fn_copy = NULL;
        static fn_SCDynamicStoreCopyKeyList fn_keys = NULL;
        if (!s_sch) {
            s_sch = dlopen("/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration", RTLD_LAZY);
            if (s_sch) {
                fn_create = (fn_SCDynamicStoreCreate)dlsym(s_sch, "SCDynamicStoreCreate");
                fn_copy = (fn_SCDynamicStoreCopyValue)dlsym(s_sch, "SCDynamicStoreCopyValue");
                fn_keys = (fn_SCDynamicStoreCopyKeyList)dlsym(s_sch, "SCDynamicStoreCopyKeyList");
            }
        }
        EldenSCDynamicStoreRef store = (fn_create && fn_copy) ? fn_create(NULL, CFSTR("elden-netdiag"), NULL, NULL) : NULL;
        if (store) {
            const char *keys[] = {
                "State:/Network/Global/IPv4",
                "State:/Network/Global/DNS",
                "State:/Network/Interface/en0/IPv4",
                "State:/Network/Interface/en0/Link",
                "Setup:/Network/Global/IPv4",
                NULL
            };
            for (int i = 0; keys[i] && pos + 512 < cap; i++) {
                CFStringRef k = CFStringCreateWithCString(NULL, keys[i], kCFStringEncodingUTF8);
                CFPropertyListRef val = k ? fn_copy(store, k) : NULL;
                append_fmt(out, cap, &pos, "[%s] = ", keys[i]);
                if (val) {
                    CFStringRef desc = CFCopyDescription(val);
                    if (desc) {
                        char dbuf[2048];
                        if (CFStringGetCString(desc, dbuf, sizeof(dbuf), kCFStringEncodingUTF8)) {
                            append_fmt(out, cap, &pos, "%s\n", dbuf);
                        } else {
                            append_fmt(out, cap, &pos, "<non-utf8>\n");
                        }
                        CFRelease(desc);
                    }
                    CFRelease(val);
                } else {
                    append_fmt(out, cap, &pos, "<NULL>\n");
                }
                if (k) CFRelease(k);
            }
            if (fn_keys && pos + 1024 < cap) {
                append_fmt(out, cap, &pos, "\n=== SCDYNAMICSTORE KEYS ===\n");
                CFArrayRef arr = fn_keys(store, CFSTR("(State|Setup):/Network/.*"));
                if (arr) {
                    CFIndex cnt = CFArrayGetCount(arr);
                    for (CFIndex i = 0; i < cnt && pos + 512 < cap; i++) {
                        CFStringRef k = (CFStringRef)CFArrayGetValueAtIndex(arr, i);
                        if (!k || CFGetTypeID(k) != CFStringGetTypeID()) continue;
                        char kbuf[256];
                        if (!CFStringGetCString(k, kbuf, sizeof(kbuf), kCFStringEncodingUTF8)) continue;
                        if (strstr(kbuf, "/Service/") || strstr(kbuf, "/en0/") || strstr(kbuf, "/Global/")) {
                            append_fmt(out, cap, &pos, "[%s] = ", kbuf);
                            CFPropertyListRef val = fn_copy(store, k);
                            if (val) {
                                CFStringRef desc = CFCopyDescription(val);
                                if (desc) {
                                    char dbuf[1024];
                                    if (CFStringGetCString(desc, dbuf, sizeof(dbuf), kCFStringEncodingUTF8)) {
                                        append_fmt(out, cap, &pos, "%.512s\n", dbuf);
                                    } else {
                                        append_fmt(out, cap, &pos, "<non-utf8>\n");
                                    }
                                    CFRelease(desc);
                                }
                                CFRelease(val);
                            } else {
                                append_fmt(out, cap, &pos, "<NULL>\n");
                            }
                        }
                    }
                    CFRelease(arr);
                }
            }
            CFRelease(store);
        } else {
            append_fmt(out, cap, &pos, "SCDynamicStoreCreate FAILED\n");
        }
        /* 4. TCP connect probes + DNS lookup */
        if (strstr(query, "probes=0") == NULL) {
            append_fmt(out, cap, &pos, "\n=== PROBES ===\n");
            const char *targets[4][2] = {
                {"192.168.68.1", "53"},
                {"192.168.68.1", "80"},
                {"223.5.5.5", "53"},
                {"1.1.1.1", "443"}
            };
            for (int i = 0; i < 4 && pos + 128 < cap; i++) {
                int s = socket(AF_INET, SOCK_STREAM, 0);
                int res = -1, err = 0;
                if (s >= 0) {
                    fcntl(s, F_SETFL, O_NONBLOCK);
                    struct sockaddr_in dst;
                    memset(&dst, 0, sizeof(dst));
                    dst.sin_family = AF_INET;
                    dst.sin_port = htons((uint16_t)atoi(targets[i][1]));
                    inet_pton(AF_INET, targets[i][0], &dst.sin_addr);
                    res = connect(s, (struct sockaddr *)&dst, sizeof(dst));
                    if (res < 0 && errno == EINPROGRESS) {
                        struct pollfd pfd = { .fd = s, .events = POLLOUT };
                        int pr = poll(&pfd, 1, 800);
                        if (pr > 0) {
                            socklen_t el = sizeof(err);
                            getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &el);
                            res = (err == 0) ? 0 : -1;
                        } else {
                            err = (pr == 0) ? ETIMEDOUT : errno;
                        }
                    } else if (res < 0) {
                        err = errno;
                    }
                    close(s);
                }
                append_fmt(out, cap, &pos, "tcp %s:%s -> %s (err=%d)\n",
                    targets[i][0], targets[i][1], res == 0 ? "OK" : "FAIL", err);
            }
            if (strstr(query, "dns=0") == NULL) {
                struct addrinfo hints, *ai = NULL;
                memset(&hints, 0, sizeof(hints));
                hints.ai_family = AF_INET;
                int grc = getaddrinfo("www.apple.com", "443", &hints, &ai);
                if (grc == 0 && ai) {
                    char aip[INET_ADDRSTRLEN] = "";
                    inet_ntop(AF_INET, &((struct sockaddr_in *)ai->ai_addr)->sin_addr, aip, sizeof(aip));
                    append_fmt(out, cap, &pos, "dns www.apple.com -> OK (%s)\n", aip);
                    freeaddrinfo(ai);
                } else {
                    append_fmt(out, cap, &pos, "dns www.apple.com -> FAIL (rc=%d %s)\n", grc, gai_strerror(grc));
                }
            }
        }
        char hdr[256];
        int hlen = snprintf(hdr, sizeof(hdr),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n", pos);
        if (hlen > 0) (void)write_all(cfd, hdr, (size_t)hlen);
        if (pos > 0) (void)write_all(cfd, out, pos);
        free(out);
        close(cfd);
        return;
    }


    /* === Merged Mainline H39c Game/UI Routes === */
    if (strcmp(target, "/launch") == 0 && strcmp(method, "GET") == 0) {
        handle_launch(cfd, query);
        close(cfd);
        return;
    }

    if (strcmp(target, "/open-url") == 0 && strcmp(method, "GET") == 0) {
        handle_open_url(cfd, query);
        close(cfd);
        return;
    }

    if (strcmp(target, "/net-renew") == 0 && strcmp(method, "GET") == 0) {
        char detail[256] = {0};
        int rc = do_net_renew(detail, sizeof(detail));
        char resp[384];
        snprintf(resp, sizeof(resp), "{\"ok\":%s,\"rc\":%d,\"detail\":\"%s\"}\n",
                 rc == 0 ? "true" : "false", rc, detail);
        send_http_json(cfd, rc == 0 ? 200 : 500, rc == 0 ? "OK" : "Internal Server Error", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/unlock") == 0 && strcmp(method, "GET") == 0) {
        handle_unlock(cfd, query);
        close(cfd);
        return;
    }

    if (strcmp(target, "/tap") == 0 && strcmp(method, "GET") == 0) {
        handle_tap(cfd, query);
        close(cfd);
        return;
    }

    if (strcmp(target, "/swipe") == 0 && strcmp(method, "GET") == 0) {
        handle_swipe(cfd, query);
        close(cfd);
        return;
    }

    if (strcmp(target, "/screen") == 0 && strcmp(method, "GET") == 0) {
        handle_screen(cfd, query);
        close(cfd);
        return;
    }

    if (strcmp(target, "/proc") == 0 && strcmp(method, "GET") == 0) {
        char q[128] = {0}, sort_mode[16] = {0};
        get_query_param(query, "q", q, sizeof(q));
        get_query_param(query, "sort", sort_mode, sizeof(sort_mode));
        int sort_cpu = (strcmp(sort_mode, "cpu") == 0);
        int sort_rss = (strcmp(sort_mode, "rss") == 0);
        int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
        size_t sz = 0;
        if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0 || sz == 0 || sz > 8u * 1024u * 1024u) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"sysctl_size\"}\n");
            close(cfd);
            return;
        }
        size_t alloc_sz = sz + 16384u;
        struct kinfo_proc *procs = (struct kinfo_proc *)malloc(alloc_sz);
        if (!procs || sysctl(mib, 4, procs, &alloc_sz, NULL, 0) != 0) {
            free(procs);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"sysctl_read\"}\n");
            close(cfd);
            return;
        }
        size_t count = alloc_sz / sizeof(struct kinfo_proc);
        struct elden_proc_taskinfo {
            uint64_t pti_virtual_size;
            uint64_t pti_resident_size;
            uint64_t pti_total_user;
            uint64_t pti_total_system;
            uint64_t pti_threads_user;
            uint64_t pti_threads_system;
            int32_t pti_policy;
            int32_t pti_faults;
            int32_t pti_pageins;
            int32_t pti_cow_faults;
            int32_t pti_messages_sent;
            int32_t pti_messages_received;
            int32_t pti_syscalls_mach;
            int32_t pti_syscalls_unix;
            int32_t pti_csw;
            int32_t pti_threadnum;
            int32_t pti_numrunning;
            int32_t pti_priority;
        };
        typedef int (*fn_proc_pidinfo)(int, int, uint64_t, void *, int);
        static fn_proc_pidinfo s_proc_pidinfo = NULL;
        static int s_proc_pidinfo_resolved = 0;
        if (!s_proc_pidinfo_resolved) {
            s_proc_pidinfo = (fn_proc_pidinfo)dlsym(RTLD_DEFAULT, "proc_pidinfo");
            s_proc_pidinfo_resolved = 1;
        }
        mach_timebase_info_data_t tb = { 1, 1 };
        (void)mach_timebase_info(&tb);
        if (tb.denom == 0) { tb.numer = 1; tb.denom = 1; }
        struct elden_proc_row {
            int pid;
            char name[32];
            uint64_t cpu_ms;
            uint64_t rss_mb;
            int32_t threads;
            int32_t csw;
            int32_t faults;
        };
        struct elden_proc_row *rows = (struct elden_proc_row *)calloc(count ? count : 1, sizeof(*rows));
        if (!rows) {
            free(procs);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t nrows = 0;
        for (size_t i = 0; i < count; i++) {
            const char *name = procs[i].kp_proc.p_comm;
            if (q[0] && strcasestr(name, q) == NULL) continue;
            struct elden_proc_row *r = &rows[nrows++];
            r->pid = (int)procs[i].kp_proc.p_pid;
            strlcpy(r->name, name, sizeof(r->name));
            if (s_proc_pidinfo) {
                struct elden_proc_taskinfo ti;
                memset(&ti, 0, sizeof(ti));
                if (s_proc_pidinfo(r->pid, 4 /* PROC_PIDTASKINFO */, 0, &ti, (int)sizeof(ti)) == (int)sizeof(ti)) {
                    uint64_t ticks = ti.pti_total_user + ti.pti_total_system;
                    __uint128_t ns = ((__uint128_t)ticks * (__uint128_t)tb.numer) / (__uint128_t)tb.denom;
                    r->cpu_ms = (uint64_t)(ns / 1000000ULL);
                    r->rss_mb = ti.pti_resident_size >> 20;
                    r->threads = ti.pti_threadnum;
                    r->csw = ti.pti_csw;
                    r->faults = ti.pti_faults;
                }
            }
        }
        free(procs);
        if ((sort_cpu || sort_rss) && nrows > 1) {
            for (size_t i = 0; i < nrows - 1; i++) {
                size_t best = i;
                for (size_t j = i + 1; j < nrows; j++) {
                    uint64_t av = sort_cpu ? rows[j].cpu_ms : rows[j].rss_mb;
                    uint64_t bv = sort_cpu ? rows[best].cpu_ms : rows[best].rss_mb;
                    if (av > bv) best = j;
                }
                if (best != i) {
                    struct elden_proc_row tmp = rows[i];
                    rows[i] = rows[best];
                    rows[best] = tmp;
                }
            }
        }
        size_t cap = 65536u;
        char *buf = (char *)malloc(cap);
        if (!buf) {
            free(rows);
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t pos = 0;
        append_fmt(buf, cap, &pos, "{\"ok\":true,\"count\":%zu,\"proc_pidinfo\":%d,\"procs\":[",
            nrows, s_proc_pidinfo ? 1 : 0);
        int first = 1;
        for (size_t i = 0; i < nrows && pos < cap - 256u; i++) {
            char esc[128];
            json_escape(rows[i].name, esc, sizeof(esc));
            append_fmt(buf, cap, &pos,
                "%s{\"pid\":%d,\"name\":\"%s\",\"cpu_ms\":%llu,\"rss_mb\":%llu,\"thr\":%d,\"csw\":%d,\"flt\":%d}",
                first ? "" : ",", rows[i].pid, esc,
                (unsigned long long)rows[i].cpu_ms,
                (unsigned long long)rows[i].rss_mb,
                (int)rows[i].threads, (int)rows[i].csw, (int)rows[i].faults);
            first = 0;
        }
        append_fmt(buf, cap, &pos, "]}\n");
        free(rows);
        send_http_json(cfd, 200, "OK", buf);
        free(buf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/sysinfo") == 0 && strcmp(method, "GET") == 0) {
        static const char *const kStrKeys[] = {
            "hw.machine", "hw.model", "kern.osversion", "kern.version", NULL
        };
        static const char *const kNumKeys[] = {
            "hw.ncpu", "hw.activecpu", "hw.physicalcpu", "hw.logicalcpu",
            "hw.pagesize", "hw.cachelinesize", "hw.l1icachesize", "hw.l1dcachesize",
            "hw.l2cachesize", "hw.memsize", "hw.cpufamily", "hw.cpusubfamily",
            "hw.cpufrequency", "hw.cpufrequency_max",
            "hw.optional.arm64", "hw.optional.floatingpoint", "hw.optional.neon",
            "hw.optional.neon_hpfp", "hw.optional.neon_fp16", "hw.optional.AdvSIMD",
            "hw.optional.AdvSIMD_HPFPCvt", "hw.optional.armv8_1_atomics",
            "hw.optional.armv8_2_fhm", "hw.optional.armv8_2_sha512",
            "hw.optional.armv8_2_sha3", "hw.optional.armv8_3_compnum",
            "hw.optional.armv8_crc32", "hw.optional.armv8_gpi",
            "hw.optional.ucnormal_mem", "hw.optional.ptrauth",
            "hw.optional.arm.FEAT_FlagM", "hw.optional.arm.FEAT_FlagM2",
            "hw.optional.arm.FEAT_FHM", "hw.optional.arm.FEAT_DotProd",
            "hw.optional.arm.FEAT_SHA3", "hw.optional.arm.FEAT_RDM",
            "hw.optional.arm.FEAT_LSE", "hw.optional.arm.FEAT_LSE2",
            "hw.optional.arm.FEAT_SHA256", "hw.optional.arm.FEAT_SHA512",
            "hw.optional.arm.FEAT_SHA1", "hw.optional.arm.FEAT_AES",
            "hw.optional.arm.FEAT_PMULL", "hw.optional.arm.FEAT_SPECRES",
            "hw.optional.arm.FEAT_SB", "hw.optional.arm.FEAT_FRINTTS",
            "hw.optional.arm.FEAT_LRCPC", "hw.optional.arm.FEAT_LRCPC2",
            "hw.optional.arm.FEAT_FCMA", "hw.optional.arm.FEAT_JSCVT",
            "hw.optional.arm.FEAT_PAuth", "hw.optional.arm.FEAT_PAuth2",
            "hw.optional.arm.FEAT_FPAC", "hw.optional.arm.FEAT_DPB",
            "hw.optional.arm.FEAT_DPB2", "hw.optional.arm.FEAT_BF16",
            "hw.optional.arm.FEAT_I8MM", "hw.optional.arm.FEAT_RPRES",
            "hw.optional.arm.FEAT_ECV", "hw.optional.arm.FEAT_AFP",
            "hw.optional.arm.FEAT_CSV2", "hw.optional.arm.FEAT_CSV3",
            "hw.optional.arm.FEAT_DIT", "hw.optional.arm.FEAT_FP16",
            "hw.optional.arm.FEAT_SSBS", "hw.optional.arm.FEAT_BTI",
            "hw.optional.arm.FP_SyncExceptions", NULL
        };
        char *buf = (char *)malloc(16384);
        if (!buf) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t pos = 0;
        append_fmt(buf, 16384, &pos, "{\"ok\":true");
        for (int i = 0; kStrKeys[i]; i++) {
            char val[256] = {0}, esc[512];
            size_t len = sizeof(val) - 1;
            if (sysctlbyname(kStrKeys[i], val, &len, NULL, 0) == 0) {
                json_escape(val, esc, sizeof(esc));
                append_fmt(buf, 16384, &pos, ",\"%s\":\"%s\"", kStrKeys[i], esc);
            }
        }
        for (int i = 0; kNumKeys[i]; i++) {
            int64_t v = 0;
            size_t len = sizeof(v);
            if (sysctlbyname(kNumKeys[i], &v, &len, NULL, 0) == 0) {
                if (len == 4) {
                    int32_t v32 = 0;
                    memcpy(&v32, &v, 4);
                    append_fmt(buf, 16384, &pos, ",\"%s\":%d", kNumKeys[i], (int)v32);
                } else {
                    append_fmt(buf, 16384, &pos, ",\"%s\":%lld", kNumKeys[i], (long long)v);
                }
            } else {
                append_fmt(buf, 16384, &pos, ",\"%s\":null", kNumKeys[i]);
            }
        }
        append_fmt(buf, 16384, &pos, "}\n");
        send_http_json(cfd, 200, "OK", buf);
        free(buf);
        close(cfd);
        return;
    }

    if (strcmp(target, "/apps") == 0 && strcmp(method, "GET") == 0) {
        char *buf = (char *)calloc(1, 65536);
        if (!buf) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t pos = 0, cap = 65536;
        append_fmt(buf, cap, &pos, "{\"ok\":true,\"apps\":[");
        int first = 1;
        DIR *d = opendir(APPS_ROOT);
        if (d) {
            struct dirent *e;
            while ((e = readdir(d)) != NULL && pos + 1024 < cap) {
                if (e->d_name[0] == '.') continue;
                char udir[512];
                if (snprintf(udir, sizeof(udir), "%s/%s", APPS_ROOT, e->d_name) >= (int)sizeof(udir)) continue;
                DIR *ad = opendir(udir);
                if (!ad) continue;
                struct dirent *ae;
                while ((ae = readdir(ad)) != NULL && pos + 1024 < cap) {
                    size_t nlen = strlen(ae->d_name);
                    if (nlen < 5 || strcmp(ae->d_name + nlen - 4, ".app") != 0) continue;
                    char ipath[768], bid[256] = {0}, ver[64] = {0}, exe[128] = {0};
                    snprintf(ipath, sizeof(ipath), "%s/%s/Info.plist", udir, ae->d_name);
                    int fd = open(ipath, O_RDONLY | O_NOFOLLOW);
                    if (fd >= 0) {
                        uint8_t *pbuf = (uint8_t *)malloc(262144);
                        if (pbuf) {
                            ssize_t pn = read(fd, pbuf, 262144);
                            if (pn > 0) {
                                CFDataRef pdata = CFDataCreate(kCFAllocatorDefault, pbuf, (CFIndex)pn);
                                if (pdata) {
                                    CFPropertyListRef pl = CFPropertyListCreateWithData(kCFAllocatorDefault, pdata, kCFPropertyListImmutable, NULL, NULL);
                                    if (pl && CFGetTypeID(pl) == CFDictionaryGetTypeID()) {
                                        CFStringRef s;
                                        s = (CFStringRef)CFDictionaryGetValue((CFDictionaryRef)pl, CFSTR("CFBundleIdentifier"));
                                        if (s && CFGetTypeID(s) == CFStringGetTypeID()) CFStringGetCString(s, bid, sizeof(bid), kCFStringEncodingUTF8);
                                        s = (CFStringRef)CFDictionaryGetValue((CFDictionaryRef)pl, CFSTR("CFBundleShortVersionString"));
                                        if (s && CFGetTypeID(s) == CFStringGetTypeID()) CFStringGetCString(s, ver, sizeof(ver), kCFStringEncodingUTF8);
                                        s = (CFStringRef)CFDictionaryGetValue((CFDictionaryRef)pl, CFSTR("CFBundleExecutable"));
                                        if (s && CFGetTypeID(s) == CFStringGetTypeID()) CFStringGetCString(s, exe, sizeof(exe), kCFStringEncodingUTF8);
                                    }
                                    if (pl) CFRelease(pl);
                                    CFRelease(pdata);
                                }
                            }
                            free(pbuf);
                        }
                        close(fd);
                    }
                    long long exesz = -1, exemtime = -1;
                    int exemode = -1;
                    if (exe[0]) {
                        char epath[1024];
                        struct stat est;
                        if (snprintf(epath, sizeof(epath), "%s/%s/%s", udir, ae->d_name, exe) < (int)sizeof(epath) &&
                            lstat(epath, &est) == 0) {
                            exesz = (long long)est.st_size;
                            exemtime = (long long)est.st_mtime;
                            exemode = (int)(est.st_mode & 07777);
                        }
                    }
                    char ebid[320], eapp[320], ever[128], eexe[192], euuid[128];
                    json_escape(e->d_name, euuid, sizeof(euuid));
                    json_escape(ae->d_name, eapp, sizeof(eapp));
                    json_escape(bid, ebid, sizeof(ebid));
                    json_escape(ver, ever, sizeof(ever));
                    json_escape(exe, eexe, sizeof(eexe));
                    append_fmt(buf, cap, &pos,
                        "%s{\"uuid\":\"%s\",\"app\":\"%s\",\"bundle_id\":\"%s\",\"version\":\"%s\",\"exec\":\"%s\",\"exec_size\":%lld,\"exec_mtime\":%lld,\"exec_mode\":%d}",
                        first ? "" : ",", euuid, eapp, ebid, ever, eexe, exesz, exemtime, exemode);
                    first = 0;
                }
                closedir(ad);
            }
            closedir(d);
        }
        char qbid[256] = {0}, ls_bundle[768] = {0}, ls_data[768] = {0};
        get_query_param(query, "bundle_id", qbid, sizeof(qbid));
        if (qbid[0] && valid_bundle_id(qbid)) {
            pthread_mutex_lock(&g_hid_mu);
            if (!g_objc_h) g_objc_h = dlopen("/usr/lib/libobjc.A.dylib", RTLD_LAZY);
            void *oh = g_objc_h;
            pthread_mutex_unlock(&g_hid_mu);
            CFStringRef cfq = CFStringCreateWithCString(kCFAllocatorDefault, qbid, kCFStringEncodingUTF8);
            if (oh && cfq) {
                typedef void *(*fn_msg_id_obj)(void *, void *, void *);
                fn_objc_getClass get_cls = (fn_objc_getClass)dlsym(oh, "objc_getClass");
                fn_sel_registerName reg_sel = (fn_sel_registerName)dlsym(oh, "sel_registerName");
                fn_msg_id msg_id = (fn_msg_id)dlsym(oh, "objc_msgSend");
                fn_msg_id_obj msg_id_obj = (fn_msg_id_obj)dlsym(oh, "objc_msgSend");
                void *cls = get_cls ? get_cls("LSApplicationProxy") : NULL;
                void *proxy = (cls && reg_sel && msg_id_obj) ? msg_id_obj(cls, reg_sel("applicationProxyForIdentifier:"), (void *)cfq) : NULL;
                if (proxy) {
                    void *bu = msg_id(proxy, reg_sel("bundleURL"));
                    void *bp = bu ? msg_id(bu, reg_sel("path")) : NULL;
                    if (bp) CFStringGetCString((CFStringRef)bp, ls_bundle, sizeof(ls_bundle), kCFStringEncodingUTF8);
                    void *du = msg_id(proxy, reg_sel("dataContainerURL"));
                    void *dp = du ? msg_id(du, reg_sel("path")) : NULL;
                    if (dp) CFStringGetCString((CFStringRef)dp, ls_data, sizeof(ls_data), kCFStringEncodingUTF8);
                }
            }
            if (cfq) CFRelease(cfq);
        }
        char elb[1024], eld[1024];
        json_escape(ls_bundle, elb, sizeof(elb));
        json_escape(ls_data, eld, sizeof(eld));
        append_fmt(buf, cap, &pos, "],\"ls_bundle\":\"%s\",\"ls_data\":\"%s\"}\n", elb, eld);
        send_http_json(cfd, 200, "OK", buf);
        free(buf);
        close(cfd);
        return;
    }

    if ((strcmp(target, "/dcim") == 0 || strncmp(target, "/dcim/", 6) == 0) && strcmp(method, "GET") == 0) {
        char fname[256] = {0};
        if (strncmp(target, "/dcim/", 6) == 0) {
            url_decode(target + 6, fname, sizeof(fname));
        } else {
            get_query_param(query, "file", fname, sizeof(fname));
        }
        if (!fname[0]) {
            DIR *d = opendir(DCIM_ROOT);
            if (!d) {
                char errbuf[192];
                snprintf(errbuf, sizeof(errbuf), "{\"ok\":false,\"dir\":\"100APPLE\",\"errno\":%d}\n", errno);
                send_http_json(cfd, 500, "Internal Server Error", errbuf);
                close(cfd);
                return;
            }
            char *buf = (char *)malloc(32768);
            if (!buf) {
                closedir(d);
                send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
                close(cfd);
                return;
            }
            size_t pos = 0;
            append_fmt(buf, 32768, &pos, "{\"ok\":true,\"dir\":\"100APPLE\",\"files\":[");
            int first = 1;
            struct dirent *e;
            while ((e = readdir(d)) != NULL && pos < 31000) {
                if (e->d_name[0] == '.') continue;
                char full[1024];
                if (snprintf(full, sizeof(full), "%s/%s", DCIM_ROOT, e->d_name) >= (int)sizeof(full)) continue;
                struct stat st;
                if (lstat(full, &st) != 0 || !S_ISREG(st.st_mode)) continue;
                char esc[512];
                json_escape(e->d_name, esc, sizeof(esc));
                append_fmt(buf, 32768, &pos,
                    "%s{\"name\":\"%s\",\"size\":%lld,\"mtime\":%lld}",
                    first ? "" : ",", esc, (long long)st.st_size, (long long)st.st_mtime);
                first = 0;
            }
            closedir(d);
            append_fmt(buf, 32768, &pos, "]}\n");
            send_http_json(cfd, 200, "OK", buf);
            free(buf);
            close(cfd);
            return;
        }
        if (!valid_dcim_name(fname)) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid filename\"}\n");
            close(cfd);
            return;
        }
        char full[1024];
        if (snprintf(full, sizeof(full), "%s/%s", DCIM_ROOT, fname) >= (int)sizeof(full)) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"path too long\"}\n");
            close(cfd);
            return;
        }
        int fd = open(full, O_RDONLY | O_NOFOLLOW);
        struct stat st;
        if (fd < 0 || fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
            if (fd >= 0) close(fd);
            char errbuf[192];
            snprintf(errbuf, sizeof(errbuf), "{\"ok\":false,\"error\":\"not found\",\"errno\":%d}\n", errno);
            send_http_json(cfd, 404, "Not Found", errbuf);
            close(cfd);
            return;
        }
        char hdr_out[384];
        int hlen = snprintf(hdr_out, sizeof(hdr_out),
            "HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %lld\r\nConnection: close\r\n\r\n",
            dcim_content_type(fname), (long long)st.st_size);
        if (hlen > 0) (void)write_all(cfd, hdr_out, (size_t)hlen);
        char chunk[65536];
        for (;;) {
            ssize_t nr = read(fd, chunk, sizeof(chunk));
            if (nr <= 0) break;
            if (write_all(cfd, chunk, (size_t)nr) != 0) break;
        }
        close(fd);
        close(cfd);
        return;
    }

    if (strcmp(target, "/ux-diag") == 0 && strcmp(method, "GET") == 0) {
        char *body = (char *)malloc(65536);
        if (!body) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        size_t pos = 0;
        append_fmt(body, 65536, &pos, "{\"ok\":true,\"ioreg_dt\":{");
        static const char *const kRootKeys[] = {"model", "compatible", "target-type", "target-sub-type"};
        static const char *const kChosenKeys[] = {"chip-id", "board-id", "display-scale", "display-rotation"};
        static const char *const kProdKeys[] = {"product-name", "product-description", "artwork-device-subtype", "compatible-device-fallback", "thin-bezel", "device-perf-memory-class", "artwork-dynamic-displaymode", "compatible-app-variant"};
        static const char *const kArmIoKeys[] = {"soc-generation", "name", "compatible"};
        append_fmt(body, 65536, &pos, "\"root\":");
        append_ioreg_props(body, 65536, &pos, "IODeviceTree:/", kRootKeys, sizeof(kRootKeys)/sizeof(kRootKeys[0]));
        append_fmt(body, 65536, &pos, ",\"chosen\":");
        append_ioreg_props(body, 65536, &pos, "IODeviceTree:/chosen", kChosenKeys, sizeof(kChosenKeys)/sizeof(kChosenKeys[0]));
        append_fmt(body, 65536, &pos, ",\"product\":");
        append_ioreg_props(body, 65536, &pos, "IODeviceTree:/product", kProdKeys, sizeof(kProdKeys)/sizeof(kProdKeys[0]));
        append_fmt(body, 65536, &pos, ",\"arm_io\":");
        append_ioreg_props(body, 65536, &pos, "IODeviceTree:/arm-io", kArmIoKeys, sizeof(kArmIoKeys)/sizeof(kArmIoKeys[0]));
        append_fmt(body, 65536, &pos, "},\"mg_live\":{");
        {
            void *mgh = dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_LAZY);
            typedef CFTypeRef (*fn_mg_copy)(CFStringRef);
            typedef Boolean (*fn_mg_bool)(CFStringRef);
            fn_mg_copy p_copy = mgh ? (fn_mg_copy)dlsym(mgh, "MGCopyAnswer") : NULL;
            fn_mg_bool p_bool = mgh ? (fn_mg_bool)dlsym(mgh, "MGGetBoolAnswer") : NULL;
            static const char *const kMgCopyKeys[] = {
                "ProductType", "HWModelStr", "ChipID", "BoardId", "DeviceClass",
                "ArtworkDeviceSubType", "MainScreenWidth", "MainScreenHeight",
                "MainScreenScale", "DeviceCornerRadius", "HomeButtonType",
                "DeviceSupportsChamois", "HasExtendedColorDisplay", "thin-bezel",
                "ArtworkDeviceProductDescription", "ModelNumber", "DeviceVariant",
                "main-screen-class", "main-screen-width", "main-screen-height",
                "main-screen-scale", "screen-dimensions",
                "DeviceSupportsEnhancedMultitasking", "5pYKlGnYYBzGvAlIU8RjEQ",
                "qeaj75wk3HF4DwQ8qbIi7g", "oPeik/9e8lQWMszEjbPzng",
                "8S7ydMJ4DlCUF38/hI/fJA", "B8sJ5zzPY3TAcesMjTHbwQ"
            };
            int mg_first = 1;
            if (p_copy) {
                for (size_t i = 0; i < sizeof(kMgCopyKeys)/sizeof(kMgCopyKeys[0]); ++i) {
                    CFStringRef ks = CFStringCreateWithCString(kCFAllocatorDefault, kMgCopyKeys[i], kCFStringEncodingUTF8);
                    if (!ks) continue;
                    CFTypeRef v = p_copy(ks);
                    if (!mg_first) append_fmt(body, 65536, &pos, ",");
                    mg_first = 0;
                    append_fmt(body, 65536, &pos, "\"%s\":", kMgCopyKeys[i]);
                    append_cf_json(body, 65536, &pos, v);
                    if (v) CFRelease(v);
                    CFRelease(ks);
                }
            }
            if (p_bool) {
                static const char *const kMgBoolKeys[] = {
                    "DeviceSupportsChamois", "SupportsChamois", "ipad", "thin-bezel",
                    "DeviceSupportsEnhancedMultitasking", "DeviceSupportsDynamicIsland",
                    "qeaj75wk3HF4DwQ8qbIi7g"
                };
                for (size_t i = 0; i < sizeof(kMgBoolKeys)/sizeof(kMgBoolKeys[0]); ++i) {
                    CFStringRef ks = CFStringCreateWithCString(kCFAllocatorDefault, kMgBoolKeys[i], kCFStringEncodingUTF8);
                    if (!ks) continue;
                    Boolean bv = p_bool(ks);
                    if (!mg_first) append_fmt(body, 65536, &pos, ",");
                    mg_first = 0;
                    append_fmt(body, 65536, &pos, "\"bool:%s\":%s", kMgBoolKeys[i], bv ? "true" : "false");
                    CFRelease(ks);
                }
            }
            if (!mgh) append_fmt(body, 65536, &pos, "\"dlopen_err\":true");
        }
        append_fmt(body, 65536, &pos, "},\"mg_probe\":{");
        {
            void *mgh = dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_LAZY);
            void *sym = mgh ? dlsym(mgh, "MGCopyAnswer") : NULL;
            Dl_info dli;
            memset(&dli, 0, sizeof(dli));
            int ok_dl = (sym && dladdr(sym, &dli) && dli.dli_fbase);
            append_fmt(body, 65536, &pos, "\"dladdr\":%s", ok_dl ? "true" : "false");
            if (ok_dl) {
                const struct mach_header_64 *mh = (const struct mach_header_64 *)dli.dli_fbase;
                append_fmt(body, 65536, &pos, ",\"fname\":\"%s\",\"fbase\":\"0x%llx\",\"sym\":\"0x%llx\",\"magic\":\"0x%x\"",
                           dli.dli_fname ? dli.dli_fname : "",
                           (unsigned long long)(uintptr_t)dli.dli_fbase,
                           (unsigned long long)(uintptr_t)sym,
                           mh->magic);
                if (mh->magic == MH_MAGIC_64 && mh->ncmds > 0 && mh->ncmds < 128) {
                    const uint8_t *cmdp = (const uint8_t *)(mh + 1);
                    const uint8_t *text_base = NULL;
                    size_t text_sz = 0;
                    const uint8_t *data_bases[4] = {0};
                    size_t data_szs[4] = {0};
                    int ndata = 0;
                    append_fmt(body, 65536, &pos, ",\"segs\":[");
                    int sfirst = 1;
                    for (uint32_t ci = 0; ci < mh->ncmds; ++ci) {
                        const struct load_command *lc = (const struct load_command *)cmdp;
                        if (lc->cmdsize < 8) break;
                        if (lc->cmd == LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct segment_command_64)) {
                            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
                            if (!sfirst) append_fmt(body, 65536, &pos, ",");
                            sfirst = 0;
                            append_fmt(body, 65536, &pos, "{\"name\":\"%.16s\",\"vm\":\"0x%llx\",\"sz\":%llu}",
                                       sg->segname, (unsigned long long)sg->vmaddr, (unsigned long long)sg->vmsize);
                            if (strcmp(sg->segname, "__TEXT") == 0) {
                                text_base = (const uint8_t *)mh;
                                text_sz = (size_t)(sg->vmsize > 16 * 1024 * 1024 ? 16 * 1024 * 1024 : sg->vmsize);
                            } else if (strncmp(sg->segname, "__DATA", 6) == 0 && ndata < 4) {
                                /* Note: in dyld shared cache slide = dli_fbase - __TEXT.vmaddr, computed below */
                                data_bases[ndata] = (const uint8_t *)(uintptr_t)sg->vmaddr;
                                data_szs[ndata] = (size_t)(sg->vmsize > 8 * 1024 * 1024 ? 8 * 1024 * 1024 : sg->vmsize);
                                ndata++;
                            }
                        }
                        cmdp += lc->cmdsize;
                    }
                    append_fmt(body, 65536, &pos, "]");
                    /* Compute slide from __TEXT vmaddr */
                    uint64_t text_vm = 0;
                    cmdp = (const uint8_t *)(mh + 1);
                    for (uint32_t ci = 0; ci < mh->ncmds; ++ci) {
                        const struct load_command *lc = (const struct load_command *)cmdp;
                        if (lc->cmd == LC_SEGMENT_64) {
                            const struct segment_command_64 *sg = (const struct segment_command_64 *)lc;
                            if (strcmp(sg->segname, "__TEXT") == 0) { text_vm = sg->vmaddr; break; }
                        }
                        cmdp += lc->cmdsize;
                    }
                    int64_t slide = (int64_t)(uintptr_t)mh - (int64_t)text_vm;
                    append_fmt(body, 65536, &pos, ",\"slide\":\"0x%llx\"", (unsigned long long)slide);
                    if (text_base && text_sz > 0) {
                        static const char *const kNeedles[] = {
                            "qeaj75wk3HF4DwQ8qbIi7g",
                            "DeviceSupportsEnhancedMultitasking",
                            "device-perf-memory-class",
                            "main-screen-class"
                        };
                        append_fmt(body, 65536, &pos, ",\"hits\":{");
                        int hfirst = 1;
                        for (size_t ni = 0; ni < sizeof(kNeedles)/sizeof(kNeedles[0]); ++ni) {
                            const char *nd = kNeedles[ni];
                            size_t nlen = strlen(nd);
                            const uint8_t *hit = (const uint8_t *)memmem(text_base, text_sz, nd, nlen);
                            if (!hfirst) append_fmt(body, 65536, &pos, ",");
                            hfirst = 0;
                            if (hit) {
                                uint64_t hva = (uint64_t)(uintptr_t)hit;
                                append_fmt(body, 65536, &pos, "\"%s\":{\"va\":\"0x%llx\",\"off\":%llu,\"ptrs\":[",
                                           nd, (unsigned long long)hva, (unsigned long long)(hva - (uint64_t)(uintptr_t)text_base));
                                int pfirst = 1, pcnt = 0;
                                for (int di = 0; di < ndata && pcnt < 4; ++di) {
                                    const uint8_t *db = (const uint8_t *)((int64_t)(uintptr_t)data_bases[di] + slide);
                                    size_t dsz = data_szs[di];
                                    for (size_t off = 0; off + 8 <= dsz && pcnt < 4; off += 8) {
                                        uint64_t pv = 0;
                                        memcpy(&pv, db + off, 8);
                                        if (pv == hva) {
                                            if (!pfirst) append_fmt(body, 65536, &pos, ",");
                                            pfirst = 0;
                                            pcnt++;
                                            append_fmt(body, 65536, &pos, "{\"seg\":%d,\"va\":\"0x%llx\",\"off\":%llu,\"qwords\":[",
                                                       di, (unsigned long long)(uintptr_t)(db + off), (unsigned long long)off);
                                            for (int qi = -1; qi <= 4; ++qi) {
                                                if (qi > -1) append_fmt(body, 65536, &pos, ",");
                                                int64_t qoff = (int64_t)off + qi * 8;
                                                uint64_t qv = 0;
                                                if (qoff >= 0 && (size_t)qoff + 8 <= dsz) memcpy(&qv, db + qoff, 8);
                                                append_fmt(body, 65536, &pos, "\"0x%llx\"", (unsigned long long)qv);
                                            }
                                            append_fmt(body, 65536, &pos, "]}");
                                        }
                                    }
                                }
                                append_fmt(body, 65536, &pos, "]}");
                            } else {
                                append_fmt(body, 65536, &pos, "\"%s\":null", nd);
                            }
                        }
                        append_fmt(body, 65536, &pos, "}");
                    }
                }
            }
            /* Also record hw.cpufamily / hw.cpusubfamily */
            int cf = 0, csf = 0;
            size_t cfl = sizeof(cf), csfl = sizeof(csf);
            sysctlbyname("hw.cpufamily", &cf, &cfl, NULL, 0);
            sysctlbyname("hw.cpusubfamily", &csf, &csfl, NULL, 0);
            append_fmt(body, 65536, &pos, ",\"cpufamily\":\"0x%x\",\"cpusubfamily\":\"0x%x\"", (unsigned)cf, (unsigned)csf);
        }
        append_fmt(body, 65536, &pos, "},\"mobilegestalt\":");
        CFDictionaryRef mg = read_plist_dict("/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist", 4 * 1024 * 1024);
        if (mg) {
            CFDictionaryRef extra = (CFDictionaryRef)CFDictionaryGetValue(mg, CFSTR("CacheExtra"));
            if (extra && CFGetTypeID(extra) == CFDictionaryGetTypeID()) {
                append_dict_filtered_json(body, 65536, &pos, extra, 0);
            } else {
                append_fmt(body, 65536, &pos, "{\"no_cache_extra\":true}");
            }
            CFRelease(mg);
        } else {
            append_fmt(body, 65536, &pos, "{\"open_errno\":%d}", errno);
        }
        append_fmt(body, 65536, &pos, ",\"cc_bundles\":");
        append_dir_listing(body, 65536, &pos, "/System/Library/ControlCenter/Bundles");
        append_fmt(body, 65536, &pos, ",\"cc_bundle_ids\":{");
        {
            DIR *cd = opendir("/System/Library/ControlCenter/Bundles");
            if (cd) {
                int cfirst = 1;
                struct dirent *ce;
                while ((ce = readdir(cd)) != NULL && pos + 512 < 65536) {
                    if (ce->d_name[0] == '.') continue;
                    char ip[1024];
                    snprintf(ip, sizeof(ip), "/System/Library/ControlCenter/Bundles/%s/Info.plist", ce->d_name);
                    CFDictionaryRef ci = read_plist_dict(ip, 262144);
                    if (!ci) continue;
                    CFStringRef bid = (CFStringRef)CFDictionaryGetValue(ci, CFSTR("CFBundleIdentifier"));
                    if (bid && CFGetTypeID(bid) == CFStringGetTypeID()) {
                        char bstr[256] = {0}, besc[512] = {0}, nesc[512] = {0};
                        CFStringGetCString(bid, bstr, sizeof(bstr), kCFStringEncodingUTF8);
                        json_escape(ce->d_name, nesc, sizeof(nesc));
                        json_escape(bstr, besc, sizeof(besc));
                        if (!cfirst) append_fmt(body, 65536, &pos, ",");
                        cfirst = 0;
                        append_fmt(body, 65536, &pos, "\"%s\":\"%s\"", nesc, besc);
                    }
                    CFRelease(ci);
                }
                closedir(cd);
            }
        }
        append_fmt(body, 65536, &pos, "},\"prefs\":{");
        CFDictionaryRef d;
        d = read_plist_dict("/private/var/Managed Preferences/mobile/com.apple.springboard.plist", 262144);
        append_fmt(body, 65536, &pos, "\"managed_sb\":");
        append_dict_filtered_json(body, 65536, &pos, d, 2);
        if (d) CFRelease(d);
        d = read_plist_dict("/private/var/mobile/Library/Preferences/com.apple.springboard.plist", 262144);
        append_fmt(body, 65536, &pos, ",\"user_sb\":");
        append_dict_filtered_json(body, 65536, &pos, d, 1);
        if (d) CFRelease(d);
        d = read_plist_dict("/private/var/Managed Preferences/mobile/com.apple.WindowManager.plist", 262144);
        append_fmt(body, 65536, &pos, ",\"managed_wm\":");
        append_dict_filtered_json(body, 65536, &pos, d, 2);
        if (d) CFRelease(d);
        d = read_plist_dict("/private/var/mobile/Library/Preferences/com.apple.WindowManager.plist", 262144);
        append_fmt(body, 65536, &pos, ",\"user_wm\":");
        append_dict_filtered_json(body, 65536, &pos, d, 2);
        if (d) CFRelease(d);
        d = read_plist_dict("/private/var/mobile/Library/ControlCenter/ModuleConfiguration.plist", 262144);
        append_fmt(body, 65536, &pos, ",\"cc_modules\":");
        append_dict_filtered_json(body, 65536, &pos, d, 2);
        if (d) CFRelease(d);
        append_fmt(body, 65536, &pos, "},\"apps_info\":{");
        int first_app = 1;
        DIR *ad = opendir(APPS_ROOT);
        if (ad) {
            static const char *const kAppKeys[] = {
                "CFBundleIdentifier", "CFBundleShortVersionString", "UIDeviceFamily",
                "UIRequiresFullScreen", "UISupportedInterfaceOrientations",
                "UISupportedInterfaceOrientations~ipad", "UILaunchStoryboardName",
                "UILaunchImages", "UILaunchScreen", "UIApplicationSceneManifest",
                "DTPlatformVersion", "DTSDKName", "MinimumOSVersion"
            };
            struct dirent *ae;
            while ((ae = readdir(ad)) != NULL && pos + 1024 < 65536) {
                if (ae->d_name[0] == '.') continue;
                char uuid_dir[512];
                snprintf(uuid_dir, sizeof(uuid_dir), "%s/%s", APPS_ROOT, ae->d_name);
                DIR *bd = opendir(uuid_dir);
                if (!bd) continue;
                struct dirent *be;
                while ((be = readdir(bd)) != NULL && pos + 1024 < 65536) {
                    const char *dot = strrchr(be->d_name, '.');
                    if (!dot || strcmp(dot, ".app") != 0) continue;
                    char plist_p[1024];
                    snprintf(plist_p, sizeof(plist_p), "%s/%s/Info.plist", uuid_dir, be->d_name);
                    CFDictionaryRef info = read_plist_dict(plist_p, 1024 * 1024);
                    if (!info) continue;
                    CFStringRef bid = (CFStringRef)CFDictionaryGetValue(info, CFSTR("CFBundleIdentifier"));
                    char bstr[256] = {0};
                    if (bid && CFGetTypeID(bid) == CFStringGetTypeID())
                        CFStringGetCString(bid, bstr, sizeof(bstr), kCFStringEncodingUTF8);
                    if (strcmp(bstr, "com.primatelabs.ios.geekbench6") == 0 ||
                        strcmp(bstr, "com.tencent.smoba") == 0 ||
                        strcmp(bstr, "com.apple.TestFlight") == 0) {
                        if (!first_app) append_fmt(body, 65536, &pos, ",");
                        first_app = 0;
                        append_fmt(body, 65536, &pos, "\"%s\":", bstr);
                        append_dict_keys_json(body, 65536, &pos, info, kAppKeys, sizeof(kAppKeys)/sizeof(kAppKeys[0]));
                    }
                    CFRelease(info);
                }
                closedir(bd);
            }
            closedir(ad);
        }
        append_fmt(body, 65536, &pos, "},\"splashboard\":{");
        append_fmt(body, 65536, &pos, "\"settings\":");
        append_dir_listing(body, 65536, &pos, "/private/var/mobile/Library/SplashBoard/Snapshots/com.apple.Preferences");
        append_fmt(body, 65536, &pos, ",\"settings_default\":");
        append_dir_listing(body, 65536, &pos, "/private/var/mobile/Library/SplashBoard/Snapshots/com.apple.Preferences/com.apple.Preferences - {DEFAULT GROUP}");
        append_fmt(body, 65536, &pos, ",\"safari\":");
        append_dir_listing(body, 65536, &pos, "/private/var/mobile/Library/SplashBoard/Snapshots/com.apple.mobilesafari");
        append_fmt(body, 65536, &pos, ",\"safari_container_snaps\":");
        {
            char sc_path[512] = {0};
            DIR *dd = opendir(DATA_CONTAINERS_ROOT);
            int found = 0;
            if (dd) {
                struct dirent *de;
                while ((de = readdir(dd)) != NULL && !found) {
                    if (de->d_name[0] == '.') continue;
                    char mp[768];
                    snprintf(mp, sizeof(mp), "%s/%s/.com.apple.mobile_container_manager.metadata.plist", DATA_CONTAINERS_ROOT, de->d_name);
                    CFDictionaryRef md = read_plist_dict(mp, 65536);
                    if (!md) continue;
                    CFStringRef id = (CFStringRef)CFDictionaryGetValue(md, CFSTR("MCMMetadataIdentifier"));
                    if (id && CFGetTypeID(id) == CFStringGetTypeID() &&
                        CFStringCompare(id, CFSTR("com.apple.mobilesafari"), 0) == kCFCompareEqualTo) {
                        snprintf(sc_path, sizeof(sc_path), "%s/%s/Library/SplashBoard/Snapshots", DATA_CONTAINERS_ROOT, de->d_name);
                        found = 1;
                    }
                    CFRelease(md);
                }
                closedir(dd);
            }
            if (found) append_dir_listing(body, 65536, &pos, sc_path);
            else append_fmt(body, 65536, &pos, "{\"found\":false}");
        }
        append_fmt(body, 65536, &pos, ",\"prefs_info\":");
        {
            static const char *const kPKeys[] = {
                "CFBundleIdentifier", "CFBundleShortVersionString", "UIDeviceFamily",
                "UIRequiresFullScreen", "UISupportedInterfaceOrientations",
                "UISupportedInterfaceOrientations~ipad", "UILaunchStoryboardName",
                "UILaunchScreen", "UIApplicationSceneManifest"
            };
            CFDictionaryRef pi = read_plist_dict("/Applications/Preferences.app/Info.plist", 1024 * 1024);
            if (pi) {
                append_dict_keys_json(body, 65536, &pos, pi, kPKeys, sizeof(kPKeys)/sizeof(kPKeys[0]));
                CFRelease(pi);
            } else {
                append_fmt(body, 65536, &pos, "null");
            }
        }
        append_fmt(body, 65536, &pos, "},\"model_state\":");
        int msfd = open("/private/var/db/.elden_model_state", O_RDONLY | O_NOFOLLOW);
        if (msfd >= 0) {
            char ms[64] = {0}, msesc[128] = {0};
            ssize_t mr = read(msfd, ms, sizeof(ms) - 1);
            close(msfd);
            if (mr > 0) ms[mr] = '\0';
            json_escape(ms, msesc, sizeof(msesc));
            append_fmt(body, 65536, &pos, "\"%s\"", msesc);
        } else {
            append_fmt(body, 65536, &pos, "null");
        }
        append_fmt(body, 65536, &pos, "}\n");
        send_http_json(cfd, 200, "OK", body);
        free(body);
        close(cfd);
        return;
    }

    if (strcmp(target, "/cleanup-stale-gb6") == 0 && strcmp(method, "POST") == 0) {
        static const char kBadUuid[] = "B14B332D-3554-48C1-ABA9-A01B227038EC";
        static const char kBadRoot[] = "/private/var/containers/Bundle/Application/B14B332D-3554-48C1-ABA9-A01B227038EC";
        static const char kBadExec[] = "/private/var/containers/Bundle/Application/B14B332D-3554-48C1-ABA9-A01B227038EC/Geekbench 6.app/Geekbench 6";
        static const char kGoodExec[] = "/private/var/containers/Bundle/Application/3F2D72A9-27EE-4BA8-831E-0B3A68B90EA9/Geekbench 6.app/Geekbench 6";
        static const long long kBadSize = 53251008LL;
        static const long long kBadMtime = 1798120134LL;
        static const long long kGoodSize = 52337088LL;
        static const long long kGoodMtime = 1798176314LL;
        char confirm[128] = {0};
        get_query_param(query, "confirm", confirm, sizeof(confirm));
        if (strcmp(confirm, kBadUuid) != 0) {
            send_http_json(cfd, 400, "Bad Request", "{\"ok\":false,\"error\":\"confirm uuid mismatch\"}\n");
            close(cfd);
            return;
        }
        struct stat gst, bst;
        if (lstat(kGoodExec, &gst) != 0 || !S_ISREG(gst.st_mode) ||
            (long long)gst.st_size != kGoodSize || (long long)gst.st_mtime != kGoodMtime) {
            send_http_json(cfd, 409, "Conflict", "{\"ok\":false,\"error\":\"good container 3F2D72A9 check failed\"}\n");
            close(cfd);
            return;
        }
        if (lstat(kBadExec, &bst) != 0 || !S_ISREG(bst.st_mode) ||
            (long long)bst.st_size != kBadSize || (long long)bst.st_mtime != kBadMtime) {
            char msg[256];
            snprintf(msg, sizeof(msg),
                "{\"ok\":false,\"error\":\"stale container guard mismatch\",\"errno\":%d,\"size\":%lld,\"mtime\":%lld}\n",
                errno, (long long)bst.st_size, (long long)bst.st_mtime);
            send_http_json(cfd, 409, "Conflict", msg);
            close(cfd);
            return;
        }
        /* Strictly unlink/rmdir kBadRoot without following symlinks (iterative stack, depth <= 16). */
        int files_rm = 0, dirs_rm = 0, failed = 0, last_err = 0;
        typedef struct { char p[1024]; int post; int d; } RmItem;
        RmItem *stk = (RmItem *)calloc(2048, sizeof(RmItem));
        if (!stk) {
            send_http_json(cfd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"oom\"}\n");
            close(cfd);
            return;
        }
        int sp = 0;
        snprintf(stk[sp].p, sizeof(stk[sp].p), "%s", kBadRoot);
        stk[sp].post = 0;
        stk[sp].d = 0;
        sp++;
        while (sp > 0) {
            RmItem cur = stk[--sp];
            size_t rlen = strlen(kBadRoot);
            if (strncmp(cur.p, kBadRoot, rlen) != 0 || (cur.p[rlen] != '\0' && cur.p[rlen] != '/') ||
                strstr(cur.p, "/..") != NULL || cur.d > 16) {
                failed++;
                last_err = EPERM;
                continue;
            }
            if (cur.post) {
                if (rmdir(cur.p) == 0) dirs_rm++;
                else { failed++; last_err = errno; }
                continue;
            }
            struct stat st;
            if (lstat(cur.p, &st) != 0) {
                failed++;
                last_err = errno;
                continue;
            }
            if (!S_ISDIR(st.st_mode)) {
                if (unlink(cur.p) == 0) files_rm++;
                else { failed++; last_err = errno; }
                continue;
            }
            if (sp >= 2047) { failed++; last_err = ENOMEM; continue; }
            stk[sp] = cur;
            stk[sp].post = 1;
            sp++;
            DIR *rd = opendir(cur.p);
            if (!rd) { failed++; last_err = errno; continue; }
            struct dirent *de;
            while ((de = readdir(rd)) != NULL) {
                if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
                if (sp >= 2047) { failed++; last_err = ENOMEM; break; }
                int nw = snprintf(stk[sp].p, sizeof(stk[sp].p), "%s/%s", cur.p, de->d_name);
                if (nw <= 0 || nw >= (int)sizeof(stk[sp].p)) { failed++; last_err = ENAMETOOLONG; break; }
                stk[sp].post = 0;
                stk[sp].d = cur.d + 1;
                sp++;
            }
            closedir(rd);
        }
        free(stk);
        int bad_gone = (lstat(kBadRoot, &bst) != 0 && errno == ENOENT) ? 1 : 0;
        console_log("ELDEN_LANINSTALLD cleanup-stale-gb6 uuid=%s files=%d dirs=%d failed=%d last_err=%d gone=%d\n",
            kBadUuid, files_rm, dirs_rm, failed, last_err, bad_gone);
        char resp[384];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"uuid\":\"%s\",\"files_removed\":%d,\"dirs_removed\":%d,\"failed\":%d,\"last_errno\":%d,\"gone\":%s}\n",
            (failed == 0 && bad_gone) ? "true" : "false", kBadUuid,
            files_rm, dirs_rm, failed, last_err, bad_gone ? "true" : "false");
        send_http_json(cfd, (failed == 0 && bad_gone) ? 200 : 500,
            (failed == 0 && bad_gone) ? "OK" : "Internal Server Error", resp);
        close(cfd);
        return;
    }

    /* === End Merged Routes === */

    send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"not found\"}\n");
    close(cfd);
}

pthread_mutex_t g_diag_mu = PTHREAD_MUTEX_INITIALIZER;
char g_diag_buf[65536];
size_t g_diag_len = 0;

static void *diag_udp_thread(void *arg) {
    (void)arg;
    int ufd = socket(AF_INET, SOCK_DGRAM, 0);
    if (ufd < 0) return NULL;
    struct sockaddr_in sin;
    memset(&sin, 0, sizeof(sin));
    sin.sin_family = AF_INET;
    sin.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    sin.sin_port = htons(17778);
    if (bind(ufd, (struct sockaddr *)&sin, sizeof(sin)) != 0) { close(ufd); return NULL; }
    char pkt[512];
    for (;;) {
        ssize_t n = recv(ufd, pkt, sizeof(pkt) - 1, 0);
        if (n <= 0) continue;
        pthread_mutex_lock(&g_diag_mu);
        if (g_diag_len + (size_t)n + 2 >= sizeof(g_diag_buf)) {
            /* Roll over oldest half instead of freezing log capture forever */
            size_t half = g_diag_len / 2;
            char *nl = (char *)memchr(g_diag_buf + half, '\n', g_diag_len - half);
            size_t drop = nl ? (size_t)(nl - g_diag_buf) + 1 : half;
            memmove(g_diag_buf, g_diag_buf + drop, g_diag_len - drop);
            g_diag_len -= drop;
        }
        if (g_diag_len + (size_t)n + 2 < sizeof(g_diag_buf)) {
            memcpy(g_diag_buf + g_diag_len, pkt, (size_t)n);
            g_diag_len += (size_t)n;
            g_diag_buf[g_diag_len++] = '\n';
        }
        pthread_mutex_unlock(&g_diag_mu);
    }
    return NULL;
}

static void *boot_sync_thread(void *arg) {
    (void)arg;
    sleep(3);
    {
        struct stat sst, dst_st;
        int sapd_up = 0;
        {
            int ts = socket(AF_INET, SOCK_STREAM, 0);
            if (ts >= 0) {
                struct sockaddr_in ssa;
                memset(&ssa, 0, sizeof(ssa));
                ssa.sin_family = AF_INET;
                ssa.sin_port = htons(8099);
                ssa.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
                if (connect(ts, (struct sockaddr *)&ssa, sizeof(ssa)) == 0) sapd_up = 1;
                close(ts);
            }
        }
        if (!sapd_up && stat("/private/var/db/unixnu-auth/fp-engines/unixnu-sapd", &sst) == 0) {
            if (stat("/usr/libexec/unixnu-sapd", &dst_st) != 0 || dst_st.st_size != sst.st_size) {
                int rfd = open("/private/var/db/unixnu-auth/fp-engines/unixnu-sapd", O_RDONLY);
                int wfd = open("/usr/libexec/unixnu-sapd", O_CREAT | O_WRONLY | O_TRUNC, 0755);
                if (rfd >= 0 && wfd >= 0) {
                    uint8_t cbuf[65536];
                    ssize_t nr;
                    while ((nr = read(rfd, cbuf, sizeof(cbuf))) > 0) (void)write_all(wfd, cbuf, (size_t)nr);
                }
                if (rfd >= 0) close(rfd);
                if (wfd >= 0) close(wfd);
                (void)chmod("/usr/libexec/unixnu-sapd", 0755);
            }
            posix_spawn_file_actions_t fa;
            posix_spawn_file_actions_init(&fa);
            posix_spawn_file_actions_addopen(&fa, STDOUT_FILENO, "/private/var/db/unixnu-auth/sapd.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
            posix_spawn_file_actions_addopen(&fa, STDERR_FILENO, "/private/var/db/unixnu-auth/sapd.log", O_WRONLY | O_CREAT | O_APPEND, 0644);
            char *sargv[] = {
                "/usr/libexec/unixnu-sapd",
                "--lib-dir", "/private/var/db/unixnu-auth/fp-engines",
                "--state-dir", "/private/var/db/unixnu-auth/adi",
                "--port", "8099", NULL
            };
            pid_t spid = -1;
            int src = posix_spawn(&spid, sargv[0], &fa, NULL, sargv, NULL);
            posix_spawn_file_actions_destroy(&fa);
            console_log("ELDEN_LANINSTALLD boot_spawn_sapd rc=%d pid=%d\n", src, (int)spid);
        }
    }
    pthread_mutex_lock(&g_install_mu);
    (void)unlink(MANIFEST_PATH);
    char sout[1024] = {0};
    int rc = run_sync_apps(sout, sizeof(sout));
    pthread_mutex_unlock(&g_install_mu);
    console_log("ELDEN_LANINSTALLD boot_sync rc=%d detail=%s\n", rc, sout);
    /* G16.1-NET-01: Persistent lightweight monitor that promotes en0 via native
     * SCDynamicStore + PF_ROUTE whenever configd leaves Global/IPv4 NULL or ENETUNREACH. */
    struct elden_sc_api sc;
    int sc_ok = (elden_sc_load(&sc) == 0);
    unsigned elapsed = 0u, unreach_streak = 0u, heal_try = 0u;
    time_t last_heal = 0;
    for (;;) {
        unsigned step = (elapsed < 120u) ? 2u : 15u;
        sleep(step);
        elapsed += step;
        if (!elden_en0_has_non_ll_ipv4()) {
            unreach_streak = 0u;
            continue;
        }
        int g4_ok = 1;
        if (sc_ok) {
            EldenSCDynamicStoreRef store = sc.create(NULL, CFSTR("elden-netmon"), NULL, NULL);
            if (store) {
                g4_ok = elden_global_ipv4_present(&sc, store);
                CFRelease(store);
            }
        }
        int rerr = 0;
        int reach_ok = elden_global_route_reachable(&rerr);
        if (g4_ok && reach_ok) {
            unreach_streak = 0u;
            heal_try = 0u;
            continue;
        }
        unreach_streak++;
        time_t now = time(NULL);
        if (unreach_streak >= 2u && (last_heal == 0 || (now - last_heal) >= 10)) {
            char nd[256] = {0};
            heal_try++;
            int hrc = do_net_renew(nd, sizeof(nd));
            last_heal = now;
            console_log("ELDEN_LANINSTALLD net_selfheal try=%u rc=%d detail=%s\n", heal_try, hrc, nd);
            if (hrc == 0) unreach_streak = 0u;
        }
    }
    return NULL;
}

int main(void) {
    signal(SIGPIPE, SIG_IGN);
    int sfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sfd < 0) {
        console_log("ELDEN_LANINSTALLD socket err=%d\n", errno);
        return 1;
    }
    int one = 1;
    setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in sin;
    memset(&sin, 0, sizeof(sin));
    sin.sin_family = AF_INET;
    sin.sin_addr.s_addr = htonl(INADDR_ANY);
    sin.sin_port = htons(LISTEN_PORT);
    if (bind(sfd, (struct sockaddr *)&sin, sizeof(sin)) != 0 || listen(sfd, 8) != 0) {
        console_log("ELDEN_LANINSTALLD bind/listen err=%d\n", errno);
        close(sfd);
        return 1;
    }
    console_log("ELDEN_LANINSTALLD ready port=%d mode=efp-h39c-game\n", LISTEN_PORT);
    pthread_t th;
    if (pthread_create(&th, NULL, ip_announcer_thread, NULL) == 0)
        pthread_detach(th);
    pthread_t bth;
    if (pthread_create(&bth, NULL, boot_sync_thread, NULL) == 0)
        pthread_detach(bth);
    pthread_t dth;
    if (pthread_create(&dth, NULL, diag_udp_thread, NULL) == 0)
        pthread_detach(dth);
    for (;;) {
        int cfd = accept(sfd, NULL, NULL);
        if (cfd < 0) {
            if (errno == EINTR) continue;
            sleep(1);
            continue;
        }
        handle_client(cfd);
    }
    return 0;
}
