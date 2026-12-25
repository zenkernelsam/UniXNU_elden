// SPDX-License-Identifier: BSD-2-Clause-Patent
// Mainline Y700-Elden LAN Diagnostic Daemon (G14-R6 + G14-E12).
// Purely read-only diagnostics & container data extraction over LAN TCP :17777 +
// local UDP :17778 telemetry sink for Metal GPU diagnostics (opt-in NM_V2_GPU_DIAG=1).
// Strictly ZERO FairPlay / AppleAuth / IPA-install endpoints (those remain isolated on spike).

#include <arpa/inet.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <limits.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/time.h>
#include <unistd.h>
#include <CoreFoundation/CoreFoundation.h>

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

struct elden_rt_metrics {
    uint32_t rmx_locks, rmx_mtu, rmx_hopcount;
    int32_t rmx_expire;
    uint32_t rmx_recvpipe, rmx_sendpipe, rmx_ssthresh, rmx_rtt, rmx_rttvar, rmx_pksent, rmx_state, rmx_filler[3];
};
struct elden_rt_msghdr {
    uint16_t rtm_msglen;
    uint8_t rtm_version, rtm_type;
    uint16_t rtm_index;
    int32_t rtm_flags, rtm_addrs;
    pid_t rtm_pid;
    int32_t rtm_seq, rtm_errno, rtm_use;
    uint32_t rtm_inits;
    struct elden_rt_metrics rtm_rmx;
};

typedef const void *EldenSCDynamicStoreRef;
typedef EldenSCDynamicStoreRef (*fn_SCDynamicStoreCreate)(CFAllocatorRef, CFStringRef, void *, void *);
typedef CFPropertyListRef (*fn_SCDynamicStoreCopyValue)(EldenSCDynamicStoreRef, CFStringRef);

#define LISTEN_PORT 17777
#define DIAG_UDP_PORT 17778
#define DATA_CONTAINERS_ROOT "/private/var/mobile/Containers/Data/Application"
#define APPS_ROOT "/private/var/containers/Bundle/Application"
#define DCIM_ROOT "/private/var/mobile/Media/DCIM/100APPLE"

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

static pthread_mutex_t g_diag_mu = PTHREAD_MUTEX_INITIALIZER;
static char g_diag_buf[65536];
static size_t g_diag_len = 0;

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

static void console_log(const char *fmt, ...) {
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n <= 0) return;
    int fd = open("/dev/console", O_WRONLY | O_NONBLOCK);
    if (fd >= 0) {
        size_t len = (size_t)(n < (int)sizeof(buf) ? n : (int)sizeof(buf) - 1);
        (void)write(fd, buf, len);
        close(fd);
    }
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
            char raw[512];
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

/* Hardened G14-R6 exact MCMMetadataIdentifier lookup (XML <string> + bplist fallback). */
static int find_data_container(const char *bundle_id, char *out_dir, size_t cap) {
    if (!valid_bundle_id(bundle_id)) return -1;
    DIR *d = opendir(DATA_CONTAINERS_ROOT);
    if (!d) return -1;
    char xml_needle[320];
    snprintf(xml_needle, sizeof(xml_needle), "<string>%s</string>", bundle_id);
    struct dirent *e;
    int found = -1;
    while ((e = readdir(d)) != NULL) {
        if (e->d_name[0] == '.') continue;
        char meta[1024];
        if (snprintf(meta, sizeof(meta), "%s/%s/.com.apple.mobile_container_manager.metadata.plist",
                     DATA_CONTAINERS_ROOT, e->d_name) >= (int)sizeof(meta)) continue;
        int fd = open(meta, O_RDONLY | O_NOFOLLOW);
        if (fd < 0) continue;
        char buf[8192];
        ssize_t n = read(fd, buf, sizeof(buf) - 1);
        close(fd);
        if (n <= 0) continue;
        buf[n] = '\0';
        int matched = 0;
        if (strstr(buf, xml_needle) != NULL) {
            matched = 1;
        } else if (n >= 8 && memcmp(buf, "bplist00", 8) == 0) {
            CFDataRef data = CFDataCreate(kCFAllocatorDefault, (const UInt8 *)buf, (CFIndex)n);
            if (data) {
                CFPropertyListRef pl = CFPropertyListCreateWithData(kCFAllocatorDefault, data, kCFPropertyListImmutable, NULL, NULL);
                if (pl && CFGetTypeID(pl) == CFDictionaryGetTypeID()) {
                    CFStringRef id_val = (CFStringRef)CFDictionaryGetValue((CFDictionaryRef)pl, CFSTR("MCMMetadataIdentifier"));
                    if (id_val && CFGetTypeID(id_val) == CFStringGetTypeID()) {
                        char id_cstr[320] = {0};
                        if (CFStringGetCString(id_val, id_cstr, sizeof(id_cstr), kCFStringEncodingUTF8) &&
                            strcmp(id_cstr, bundle_id) == 0) {
                            matched = 1;
                        }
                    }
                }
                if (pl) CFRelease(pl);
                CFRelease(data);
            }
        }
        if (matched) {
            snprintf(out_dir, cap, "%s/%s", DATA_CONTAINERS_ROOT, e->d_name);
            found = 0;
            break;
        }
    }
    closedir(d);
    return found;
}

static void walk_data_container(const char *base, const char *rel, int depth,
                                char *out, size_t cap, size_t *pos, int *first) {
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

static void *ip_announcer_thread(void *arg) {
    (void)arg;
    char ips[256];
    for (int i = 0; i < 30; i++) {
        get_local_ipv4s(ips, sizeof(ips));
        if (ips[0] != '\0') {
            console_log("ELDEN_LANDIAGD_IP port=%d ips=%s\n", LISTEN_PORT, ips);
            return NULL;
        }
        sleep(2);
    }
    return NULL;
}

static void *diag_udp_thread(void *arg) {
    (void)arg;
    int ufd = socket(AF_INET, SOCK_DGRAM, 0);
    if (ufd < 0) return NULL;
    struct sockaddr_in sin;
    memset(&sin, 0, sizeof(sin));
    sin.sin_family = AF_INET;
    sin.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    sin.sin_port = htons(DIAG_UDP_PORT);
    if (bind(ufd, (struct sockaddr *)&sin, sizeof(sin)) != 0) {
        close(ufd);
        return NULL;
    }
    char pkt[512];
    for (;;) {
        ssize_t n = recv(ufd, pkt, sizeof(pkt) - 1, 0);
        if (n <= 0) continue;
        pthread_mutex_lock(&g_diag_mu);
        if (g_diag_len + (size_t)n + 2 >= sizeof(g_diag_buf)) {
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

static void handle_gpu_diag(int cfd, const char *query) {
    const int want_perfetto = (strstr(query, "format=perfetto") != NULL);
    const int want_reset = (strstr(query, "reset=1") != NULL);
    pthread_mutex_lock(&g_diag_mu);
    if (want_reset) {
        g_diag_len = 0;
    }
    if (!want_perfetto) {
        char hdr[256];
        int hlen = snprintf(hdr, sizeof(hdr),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %zu\r\nConnection: close\r\n\r\n",
            g_diag_len);
        if (hlen > 0) (void)write_all(cfd, hdr, (size_t)hlen);
        if (g_diag_len > 0) (void)write_all(cfd, g_diag_buf, g_diag_len);
        pthread_mutex_unlock(&g_diag_mu);
        return;
    }
    /* G14-E12: Wrap buffered telemetry lines into Chrome/Perfetto Trace Event JSON. */
    size_t cap = 131072;
    char *json = (char *)calloc(1, cap);
    size_t pos = 0;
    if (json) {
        append_fmt(json, cap, &pos, "{\"traceEvents\":[");
        int first = 1;
        size_t start = 0;
        uint64_t idx = 0;
        while (start < g_diag_len && pos + 512 < cap) {
            char *nl = (char *)memchr(g_diag_buf + start, '\n', g_diag_len - start);
            size_t end = nl ? (size_t)(nl - g_diag_buf) : g_diag_len;
            size_t len = end - start;
            if (len > 0) {
                char line[512], esc[768];
                if (len >= sizeof(line)) len = sizeof(line) - 1;
                memcpy(line, g_diag_buf + start, len);
                line[len] = '\0';
                json_escape(line, esc, sizeof(esc));
                append_fmt(json, cap, &pos,
                    "%s{\"name\":\"gpu_diag\",\"cat\":\"metal\",\"ph\":\"i\",\"ts\":%llu,\"pid\":1,\"tid\":1,\"args\":{\"msg\":\"%s\"}}",
                    first ? "" : ",", (unsigned long long)(idx++ * 1000ULL), esc);
                first = 0;
            }
            start = nl ? (end + 1) : g_diag_len;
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

static void handle_client(int cfd) {
    struct timeval tv = { 5, 0 };
    setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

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
    char *qmark = strchr(target, '?');
    const char *query = "";
    if (qmark) { *qmark = '\0'; query = qmark + 1; }

    if (strcmp(target, "/health") == 0 && strcmp(method, "GET") == 0) {
        char ips[256], resp[1024];
        get_local_ipv4s(ips, sizeof(ips));
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"daemon\":\"elden-laninstalld\",\"mode\":\"mainline-diag\",\"ips\":\"%s\"}\n",
            ips);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    if (strcmp(target, "/diag") == 0 && strcmp(method, "GET") == 0) {
        struct stat st_c, st_d;
        int rc_c = stat(APPS_ROOT, &st_c);
        int err_c = rc_c == 0 ? 0 : errno;
        int rc_d = stat(DATA_CONTAINERS_ROOT, &st_d);
        int err_d = rc_d == 0 ? 0 : errno;
        char model[64] = {0};
        size_t mlen = sizeof(model) - 1;
        (void)sysctlbyname("hw.machine", model, &mlen, NULL, 0);
        char resp[1024];
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"apps_root_ok\":%s,\"apps_root_errno\":%d,"
            "\"data_root_ok\":%s,\"data_root_errno\":%d,\"hw_machine\":\"%s\"}\n",
            rc_c == 0 ? "true" : "false", err_c,
            rc_d == 0 ? "true" : "false", err_d, model);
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
        append_fmt(buf, 32768, &pos, "{\"ok\":true,\"files\":[");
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
                if (lstat(full, &st) != 0 || !S_ISREG(st.st_mode)) continue;
                char esc[512];
                json_escape(e->d_name, esc, sizeof(esc));
                append_fmt(buf, 32768, &pos,
                    "%s{\"dir\":\"%s\",\"name\":\"%s\",\"size\":%lld,\"mtime\":%lld}",
                    first ? "" : ",", di == 0 ? "root" : "retired", esc,
                    (long long)st.st_size, (long long)st.st_mtime);
                first = 0;
            }
            closedir(d);
        }
        append_fmt(buf, 32768, &pos, "]}\n");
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
        int fd = open(full, O_RDONLY | O_NOFOLLOW);
        struct stat st;
        if (fd < 0 || fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
            if (fd >= 0) close(fd);
            send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"not found\"}\n");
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
        if (!valid_bundle_id(bundle_id)) {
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
        char full[1280], real_base[PATH_MAX], real_target[PATH_MAX];
        snprintf(full, sizeof(full), "%s/%s", cdir, file_rel);
        if (!realpath(cdir, real_base) || !realpath(full, real_target)) {
            send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"file not found\"}\n");
            close(cfd);
            return;
        }
        size_t blen = strlen(real_base);
        if (strncmp(real_target, real_base, blen) != 0 || real_target[blen] != '/') {
            send_http_json(cfd, 403, "Forbidden", "{\"ok\":false,\"error\":\"path escapes container\"}\n");
            close(cfd);
            return;
        }
        struct stat st;
        int fd = open(real_target, O_RDONLY | O_NOFOLLOW);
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

    if (strcmp(target, "/gpu-diag") == 0 && strcmp(method, "GET") == 0) {
        handle_gpu_diag(cfd, query);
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
                        if (CFStringGetCString(desc, dbuf, sizeof(dbuf), kCFStringEncodingUTF8))
                            append_fmt(out, cap, &pos, "%s\n", dbuf);
                        else
                            append_fmt(out, cap, &pos, "<non-utf8>\n");
                        CFRelease(desc);
                    }
                    CFRelease(val);
                } else {
                    append_fmt(out, cap, &pos, "<NULL>\n");
                }
                if (k) CFRelease(k);
            }
            CFRelease(store);
        }
        char hdr_out[256];
        int hlen = snprintf(hdr_out, sizeof(hdr_out),
            "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %zu\r\nConnection: close\r\n\r\n", pos);
        if (hlen > 0) (void)write_all(cfd, hdr_out, (size_t)hlen);
        if (pos > 0) (void)write_all(cfd, out, pos);
        free(out);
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

    send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"not found\"}\n");
    close(cfd);
}

int main(void) {
    signal(SIGPIPE, SIG_IGN);
    pthread_t th_ip, th_udp;
    (void)pthread_create(&th_ip, NULL, ip_announcer_thread, NULL);
    (void)pthread_detach(th_ip);
    (void)pthread_create(&th_udp, NULL, diag_udp_thread, NULL);
    (void)pthread_detach(th_udp);

    int sfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sfd < 0) return 1;
    int one = 1;
    setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in sin;
    memset(&sin, 0, sizeof(sin));
    sin.sin_family = AF_INET;
    sin.sin_addr.s_addr = htonl(INADDR_ANY);
    sin.sin_port = htons(LISTEN_PORT);
    if (bind(sfd, (struct sockaddr *)&sin, sizeof(sin)) != 0 || listen(sfd, 16) != 0) {
        console_log("ELDEN_LANINSTALLD bind/listen failed errno=%d\n", errno);
        close(sfd);
        return 1;
    }
    console_log("ELDEN_LANINSTALLD ready port=%d mode=mainline-diag\n", LISTEN_PORT);
    for (;;) {
        int cfd = accept(sfd, NULL, NULL);
        if (cfd < 0) {
            if (errno == EINTR) continue;
            usleep(50000);
            continue;
        }
        handle_client(cfd);
    }
    return 0;
}
