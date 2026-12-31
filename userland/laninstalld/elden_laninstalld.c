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

/* Minimal Darwin PF_ROUTE ABI for iPhoneOS SDK (net/route.h omitted from iOS SDK) */
#ifndef NET_RT_DUMP
#define NET_RT_DUMP 1
#endif
#ifndef RTF_UP
#define RTF_UP 0x1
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

#define APPS_ROOT "/private/var/containers/Bundle/Application"
#define LEGACY_APPS_ROOT "/private/var/elden/Apps"
#define USER_CRED_PATH "/private/var/db/elden-user.cred"
#define CRED_DIR_PATH "/private/var/db/elden-fp-creds"
#define DEFAULT_CRED_PATH "/usr/libexec/TestFlight.cred"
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
            "{\"ok\":true,\"daemon\":\"elden-laninstalld\",\"ips\":\"%s\",\"active_cred\":\"%s\"}\n",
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
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"apps_root\":\"%s\",\"apps_root_ok\":%s,\"apps_root_errno\":%d,"
            "\"apps_root_mode\":\"%04o\",\"apps_root_uid\":%u,\"apps_root_flags\":\"0x%x\","
            "\"free_mb\":%lld,\"total_mb\":%lld,"
            "\"legacy_ok\":%s,\"legacy_errno\":%d,\"fpdec_rc\":%d,\"fpdec\":\"%s\"}\n",
            APPS_ROOT, rc_c == 0 ? "true" : "false", err_c,
            rc_c == 0 ? (unsigned)(st_c.st_mode & 07777) : 0u, rc_c == 0 ? (unsigned)st_c.st_uid : 0u,
            rc_c == 0 ? (unsigned)st_c.st_flags : 0u, free_mb, total_mb,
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
        const size_t cap = 65536;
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
        char *sargv[] = {
            FAIRPLAYD_PATH, "sync-apps",
            "--manifest", MANIFEST_PATH,
            "--apps-root", APPS_ROOT,
            "--cred", (char *)active_cred_path(),
            "--fpdec", FPDEC_PATH,
            "--dev", DEV_PATH, NULL
        };
        char sout[1024], sesc[2048], lesc[4096], resp[6600];
        int src_rc = run_cmd_capture(sargv, 0, sout, sizeof(sout));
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
            char *sargv[] = {
                FAIRPLAYD_PATH, "sync-apps",
                "--manifest", MANIFEST_PATH,
                "--apps-root", APPS_ROOT,
                "--cred", (char *)active_cred_path(),
                "--fpdec", FPDEC_PATH,
                "--dev", DEV_PATH, NULL
            };
            char sout[512];
            sync_rc = run_cmd_capture(sargv, 0, sout, sizeof(sout));
            pthread_mutex_unlock(&g_install_mu);
        }
        console_log("ELDEN_LANINSTALLD cred_saved path=%s bytes=%lld sync_rc=%d\n", dst_path, (long long)content_len, sync_rc);
        char resp[768];
        snprintf(resp, sizeof(resp), "{\"ok\":true,\"path\":\"%s\",\"bytes\":%lld,\"sync_rc\":%d}\n", dst_path, (long long)content_len, sync_rc);
        send_http_json(cfd, 200, "OK", resp);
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
        ssize_t n = read(sfd, rbuf, sizeof(rbuf) - 1);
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
        char *argv[] = {
            FAIRPLAYD_PATH, "sync-apps",
            "--manifest", MANIFEST_PATH,
            "--apps-root", APPS_ROOT,
            "--cred", (char *)active_cred_path(),
            "--fpdec", FPDEC_PATH,
            "--dev", DEV_PATH, NULL
        };
        char out[2048], esc[4096], resp[4608];
        int rc = run_cmd_capture(argv, 0, out, sizeof(out));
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

        char *sync_argv[] = {
            FAIRPLAYD_PATH, "sync-apps",
            "--manifest", MANIFEST_PATH,
            "--apps-root", APPS_ROOT,
            "--cred", (char *)active_cred_path(),
            "--fpdec", FPDEC_PATH,
            "--dev", DEV_PATH, NULL
        };
        char sync_out[1024], sync_esc[2048];
        int sync_rc = run_cmd_capture(sync_argv, 0, sync_out, sizeof(sync_out));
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
        char *sync_argv[] = {
            FAIRPLAYD_PATH, "sync-apps",
            "--manifest", MANIFEST_PATH,
            "--apps-root", APPS_ROOT,
            "--cred", (char *)active_cred_path(),
            "--fpdec", FPDEC_PATH,
            "--dev", DEV_PATH, NULL
        };
        char sync_out[1024], sync_esc[2048];
        int sync_rc = run_cmd_capture(sync_argv, 0, sync_out, sizeof(sync_out));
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
        char *sargv[] = {
            FAIRPLAYD_PATH, "sync-apps",
            "--manifest", MANIFEST_PATH,
            "--apps-root", APPS_ROOT,
            "--cred", (char *)active_cred_path(),
            "--fpdec", FPDEC_PATH,
            "--dev", DEV_PATH, NULL
        };
        char sout[1024], sesc[2048];
        int sync_rc = run_cmd_capture(sargv, 0, sout, sizeof(sout));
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
        extern pthread_mutex_t g_diag_mu;
        extern char g_diag_buf[65536];
        extern size_t g_diag_len;
        pthread_mutex_lock(&g_diag_mu);
        if (strstr(query, "reset=1") != NULL) {
            g_diag_len = 0;
        }
        char hdr[256];
        int hlen = snprintf(hdr, sizeof(hdr),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n",
            g_diag_len);
        if (hlen > 0) (void)write_all(cfd, hdr, (size_t)hlen);
        if (g_diag_len > 0) (void)write_all(cfd, g_diag_buf, g_diag_len);
        pthread_mutex_unlock(&g_diag_mu);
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
        if (!s_sch) {
            s_sch = dlopen("/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration", RTLD_LAZY);
            if (s_sch) {
                fn_create = (fn_SCDynamicStoreCreate)dlsym(s_sch, "SCDynamicStoreCreate");
                fn_copy = (fn_SCDynamicStoreCopyValue)dlsym(s_sch, "SCDynamicStoreCopyValue");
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
            console_log("ELDEN_LANINSTALLD boot_spawn_sapd rc=%d pid=%d\n", src, (int)spid);
        }
    }
    pthread_mutex_lock(&g_install_mu);
    (void)unlink(MANIFEST_PATH);
    char *sargv[] = {
        FAIRPLAYD_PATH, "sync-apps",
        "--manifest", MANIFEST_PATH,
        "--apps-root", APPS_ROOT,
        "--cred", (char *)active_cred_path(),
        "--fpdec", FPDEC_PATH,
        "--dev", DEV_PATH, NULL
    };
    char sout[1024];
    int rc = run_cmd_capture(sargv, 0, sout, sizeof(sout));
    pthread_mutex_unlock(&g_install_mu);
    console_log("ELDEN_LANINSTALLD boot_sync rc=%d cred=%s\n", rc, active_cred_path());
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
    console_log("ELDEN_LANINSTALLD listen=:%d\n", LISTEN_PORT);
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
