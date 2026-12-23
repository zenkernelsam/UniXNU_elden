// SPDX-License-Identifier: MIT
// Minimal LAN-only HTTP IPA stream installer for Y700 Elden (~35 KB Mach-O).
// Streams pre-unpacked app files over LAN TCP into /private/var/containers/Bundle/Application/<UUID>/,
// registers with /usr/libexec/elden-appregd (uid 501), and triggers /usr/libexec/elden-fairplayd sync-apps.

#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <netinet/in.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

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

static int mkdir_p(const char *path, mode_t mode, int chown_mobile) {
    char tmp[1024];
    size_t len = strlen(path);
    if (len == 0 || len >= sizeof(tmp)) return -1;
    memcpy(tmp, path, len + 1);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, mode) == 0 && chown_mobile) (void)lchown(tmp, 501, 501);
            *p = '/';
        }
    }
    if (mkdir(tmp, mode) == 0 && chown_mobile) (void)lchown(tmp, 501, 501);
    struct stat st;
    return (stat(tmp, &st) == 0 && S_ISDIR(st.st_mode)) ? 0 : -1;
}

static void rm_rf(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0) return;
    if (S_ISDIR(st.st_mode)) {
        DIR *d = opendir(path);
        if (d) {
            struct dirent *e;
            char child[1024];
            while ((e = readdir(d)) != NULL) {
                if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0) continue;
                if (snprintf(child, sizeof(child), "%s/%s", path, e->d_name) < (int)sizeof(child))
                    rm_rf(child);
            }
            closedir(d);
        }
        rmdir(path);
    } else {
        unlink(path);
    }
}

static void remove_existing_bundle(const char *bundle_id) {
    if (!bundle_id || !bundle_id[0]) return;
    DIR *d = opendir(APPS_ROOT);
    if (!d) return;
    char needle[256];
    snprintf(needle, sizeof(needle), "<string>%s</string>", bundle_id);
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (e->d_name[0] == '.') continue;
        char meta[1024], dir[1024];
        if (snprintf(dir, sizeof(dir), "%s/%s", APPS_ROOT, e->d_name) >= (int)sizeof(dir)) continue;
        if (snprintf(meta, sizeof(meta), "%s/.com.apple.mobile_container_manager.metadata.plist", dir) >= (int)sizeof(meta)) continue;
        int fd = open(meta, O_RDONLY);
        if (fd < 0) continue;
        char buf[4096];
        ssize_t n = read(fd, buf, sizeof(buf) - 1);
        close(fd);
        if (n > 0) {
            buf[n] = '\0';
            if (strstr(buf, needle) != NULL) rm_rf(dir);
        }
    }
    closedir(d);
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
    const char *query = NULL;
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
        char *st_argv[] = { FPDEC_PATH, "status", "--dev", DEV_PATH, NULL };
        char st_out[1024], st_esc[2048], resp[3072];
        int fp_rc = run_cmd_capture(st_argv, 0, st_out, sizeof(st_out));
        json_escape(st_out, st_esc, sizeof(st_esc));
        snprintf(resp, sizeof(resp),
            "{\"ok\":true,\"apps_root\":\"%s\",\"apps_root_ok\":%s,\"apps_root_errno\":%d,"
            "\"legacy_ok\":%s,\"legacy_errno\":%d,\"fpdec_rc\":%d,\"fpdec\":\"%s\"}\n",
            APPS_ROOT, rc_c == 0 ? "true" : "false", err_c,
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
        remove_existing_bundle(bundle_id);

        char uuid[37];
        gen_uuid_upper(uuid);
        char container_dir[512], app_dir[768];
        snprintf(container_dir, sizeof(container_dir), "%s/%s", APPS_ROOT, uuid);
        snprintf(app_dir, sizeof(app_dir), "%s/%s", container_dir, app_name);
        if (mkdir_p(app_dir, 0755, 1) != 0) {
            int e = errno;
            pthread_mutex_unlock(&g_install_mu);
            char eresp[256];
            snprintf(eresp, sizeof(eresp), "{\"ok\":false,\"error\":\"mkdir app_dir failed\",\"errno\":%d}\n", e);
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

        char *reg_argv[] = { APPREGD_PATH, "--register-package", app_dir, NULL };
        char reg_out[1024], reg_esc[2048];
        int reg_rc = run_cmd_capture(reg_argv, 1, reg_out, sizeof(reg_out));
        json_escape(reg_out, reg_esc, sizeof(reg_esc));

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

        console_log("ELDEN_LANINSTALLD install_done id=%s files=%d bytes=%llu reg_rc=%d sync_rc=%d\n",
            bundle_id, files, (unsigned long long)total_bytes, reg_rc, sync_rc);

        char resp[6144];
        snprintf(resp, sizeof(resp),
            "{\"ok\":%s,\"bundle_id\":\"%s\",\"app_path\":\"%s\",\"files\":%d,\"bytes\":%llu,"
            "\"reg_rc\":%d,\"reg_out\":\"%s\",\"sync_rc\":%d,\"sync_out\":\"%s\"}\n",
            (reg_rc == 0 && sync_rc == 0) ? "true" : "false",
            bundle_id, app_dir, files, (unsigned long long)total_bytes,
            reg_rc, reg_esc, sync_rc, sync_esc);
        send_http_json(cfd, 200, "OK", resp);
        close(cfd);
        return;
    }

    send_http_json(cfd, 404, "Not Found", "{\"ok\":false,\"error\":\"not found\"}\n");
    close(cfd);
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
