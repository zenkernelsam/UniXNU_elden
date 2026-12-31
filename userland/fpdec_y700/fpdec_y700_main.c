/* SPDX-License-Identifier: MPL-2.0 */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _POSIX_C_SOURCE 200809L
#endif
/*
 * fpdec_y700_main.c -- KERNEL-only CLI for Y700 Elden FairPlay pager.
 *
 * Commands:
 *   fpdec_y700 inspect <macho>
 *   fpdec_y700 register <macho> <sinf> <supf> <cred> [--replace] [--dry-run] [--dev PATH]
 *   fpdec_y700 status [--dev PATH]
 *   fpdec_y700 flush-all --confirm [--dev PATH]
 *   fpdec_y700 unregister <dev> <ino> <cpu_type> <cpu_subtype> [--dev PATH]
 */
#include "fpdec_y700.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
extern char **environ;

_Static_assert(sizeof(struct elden_fp_reg_req) == 96u, "elden_fp_reg_req ABI size must be 96");
_Static_assert(sizeof(struct elden_fp_unreg_req) == 32u, "elden_fp_unreg_req ABI size must be 32");
_Static_assert(sizeof(struct elden_fp_stats) == 80u, "elden_fp_stats ABI size must be 80");

static void
console_line(const char *s)
{
	int fd = open("/dev/console", O_WRONLY | O_NOCTTY);
	if (fd < 0) return;
	size_t n = strlen(s), off = 0;
	while (off < n) {
		ssize_t w = write(fd, s + off, n - off);
		if (w <= 0) break;
		off += (size_t)w;
	}
	(void)close(fd);
}

static uint8_t *
read_entire_file(const char *path, size_t *len_out)
{
	int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0) return NULL;
	struct stat st;
	if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) ||
	    st.st_size <= 0 || st.st_size > 64L * 1024L * 1024L) {
		(void)close(fd);
		return NULL;
	}
	size_t sz = (size_t)st.st_size;
	uint8_t *buf = (uint8_t *)malloc(sz);
	if (buf == NULL) {
		(void)close(fd);
		return NULL;
	}
	size_t off = 0u;
	while (off < sz) {
		ssize_t r = read(fd, buf + off, sz - off);
		if (r < 0) {
			if (errno == EINTR) continue;
			free(buf);
			(void)close(fd);
			return NULL;
		}
		if (r == 0) break;
		off += (size_t)r;
	}
	(void)close(fd);
	if (off != sz) {
		free(buf);
		return NULL;
	}
	*len_out = sz;
	return buf;
}

static bool
has_cred_extension(const char *name)
{
	const char *dot = strrchr(name, '.');
	if (dot == NULL) return false;
	return strcmp(dot, ".cred") == 0 || strcmp(dot, ".bin") == 0 ||
	    strcmp(dot, ".hex") == 0 || strcmp(dot, ".fpsenr2") == 0 ||
	    strcmp(dot, ".fpsenr1") == 0 || strcmp(dot, ".model") == 0;
}

static fpdec_err_t
load_cred_file_into_pool(const char *path, const char *basename, fpdec_cred_pool_t *pool)
{
	if (pool->count >= FPDEC_Y700_MAX_CREDS) return FPDEC_OK;
	size_t clen = 0u;
	uint8_t *cbuf = read_entire_file(path, &clen);
	if (cbuf == NULL) return FPDEC_ERR_IO;
	fpdec_cred_t cred;
	fpdec_err_t rc = fpdec_parse_cred(cbuf, clen, &cred);
	fpdec_secure_zero(cbuf, clen);
	free(cbuf);
	if (rc != FPDEC_OK) return rc;
	if (!cred.has_selector && basename != NULL) {
		uint32_t uid = 0u, kid = 0u;
		bool hsel = false;
		(void)fpdec_parse_cred_filename_selector(basename, &uid, &kid, &hsel);
		if (hsel) {
			cred.has_selector = true;
			cred.user_id = uid;
			cred.key_id = kid;
		}
	}
	pool->creds[pool->count++] = cred;
	fpdec_secure_zero(&cred, sizeof(cred));
	return FPDEC_OK;
}

static fpdec_err_t
load_cred_dir_into_pool(const char *dir_path, fpdec_cred_pool_t *pool)
{
	DIR *d = opendir(dir_path);
	if (d == NULL) return FPDEC_ERR_IO;
	struct dirent *ent;
	while ((ent = readdir(d)) != NULL && pool->count < FPDEC_Y700_MAX_CREDS) {
		if (ent->d_name[0] == '.') continue;
		size_t nlen = strlen(ent->d_name);
		if (nlen >= 4u && strcmp(ent->d_name + nlen - 4u, ".tmp") == 0) continue;
		if (!has_cred_extension(ent->d_name)) continue;
		char full[1024];
		int w = snprintf(full, sizeof(full), "%s/%s", dir_path, ent->d_name);
		if (w <= 0 || (size_t)w >= sizeof(full)) continue;
		(void)load_cred_file_into_pool(full, ent->d_name, pool);
	}
	closedir(d);
	return (pool->count > 0u) ? FPDEC_OK : FPDEC_ERR_NOT_FOUND;
}

static const char *
path_basename(const char *p)
{
	const char *s = strrchr(p, '/');
	return (s != NULL) ? (s + 1) : p;
}

static bool
parse_u32_strict(const char *s, uint32_t *out)
{
	if (s == NULL || s[0] == '\0') return false;
	errno = 0;
	char *end = NULL;
	unsigned long v = strtoul(s, &end, 0);
	if (errno != 0 || end == s || *end != '\0' || v > UINT32_MAX) return false;
	*out = (uint32_t)v;
	return true;
}

static bool
parse_u64_strict(const char *s, uint64_t *out)
{
	if (s == NULL || s[0] == '\0') return false;
	errno = 0;
	char *end = NULL;
	unsigned long long v = strtoull(s, &end, 0);
	if (errno != 0 || end == s || *end != '\0') return false;
	*out = (uint64_t)v;
	return true;
}

static int
report_status(const char *dev_path)
{
	struct elden_fp_stats st;
	fpdec_err_t rc = fpdec_kernel_get_stats(dev_path, NULL, &st);
	char line[256];
	if (rc != FPDEC_OK) {
		(void)snprintf(line, sizeof(line), "ELDEN_FPDEC_STATUS err=%s\n", fpdec_err_str(rc));
		fprintf(stderr, "error: %s\n", fpdec_err_str(rc));
		console_line(line);
		return 1;
	}
	(void)snprintf(line, sizeof(line),
	    "ELDEN_FPDEC_STATUS ok reg=%u/%u pages=%llu rec_bytes=%llu hit=%llu miss=%llu dec=%llu err=%llu idem=%llu unreg=%llu\n",
	    st.reg_count, st.max_entries,
	    (unsigned long long)st.total_pages, (unsigned long long)st.total_rec_bytes,
	    (unsigned long long)st.hit_attach, (unsigned long long)st.miss_attach,
	    (unsigned long long)st.pages_decrypted, (unsigned long long)st.decrypt_errors,
	    (unsigned long long)st.idempotent_hits, (unsigned long long)st.unreg_count);
	printf("%s", line);
	console_line(line);
	return 0;
}

static void
usage(void)
{
	fprintf(stderr,
	    "fpdec_y700 (KERNEL-only, fail-closed, zero disk writes)\n"
	    "  inspect <macho>\n"
	    "  register <macho> <sinf> <supf> <cred|cred_dir> [--cred-dir DIR] [--supf-v3 PATH] [--replace] [--dry-run] [--dev PATH]\n"
	    "  register-status <macho> <sinf> <supf> <cred|cred_dir> [--cred-dir DIR] [--supf-v3 PATH] [--replace] [--dev PATH]\n"
	    "  register-exec-status <macho> <sinf> <supf> <cred|cred_dir> [--cred-dir DIR] [--supf-v3 PATH] [--delay-s N] [--replace] [--dev PATH]\n"
	    "  status [--dev PATH]\n"
	    "  flush-all --confirm [--dev PATH]\n"
	    "  unregister <dev> <ino> <cpu_type> <cpu_subtype> [--dev PATH]\n");
}

int
main(int argc, char **argv)
{
	if (argc < 2) {
		usage();
		return 2;
	}
	const char *cmd = argv[1];
	const char *dev_path = ELDEN_FP_DEV_PATH;

	if (strcmp(cmd, "inspect") == 0 && argc >= 3) {
		size_t mlen = 0;
		uint8_t *mbuf = read_entire_file(argv[2], &mlen);
		if (mbuf == NULL) {
			fprintf(stderr, "error: cannot read %s\n", argv[2]);
			return 1;
		}
		fpdec_macho_t m;
		fpdec_err_t rc = fpdec_parse_macho_buf(mbuf, mlen, &m);
		free(mbuf);
		if (rc != FPDEC_OK) {
			fprintf(stderr, "error: %s\n", fpdec_err_str(rc));
			return 1;
		}
		printf("fat=%d slices=%zu encrypted=%zu\n", m.is_fat ? 1 : 0, m.slice_count, m.encrypted_count);
		for (size_t i = 0; i < m.slice_count; i++) {
			printf("  slice[%zu]: cpu=0x%x sub=0x%x off=%llu cryptoff=%u cryptsize=%u cryptid=%u\n",
			    i, m.slices[i].cpu_type, m.slices[i].cpu_subtype,
			    (unsigned long long)m.slices[i].slice_offset,
			    m.slices[i].cryptoff, m.slices[i].cryptsize, m.slices[i].cryptid);
		}
		return 0;
	}

	if (strcmp(cmd, "status") == 0) {
		for (int i = 2; i + 1 < argc; i++) {
			if (strcmp(argv[i], "--dev") == 0) dev_path = argv[++i];
		}
		return report_status(dev_path);
	}

	if (strcmp(cmd, "flush-all") == 0) {
		bool confirmed = false;
		for (int i = 2; i < argc; i++) {
			if (strcmp(argv[i], "--confirm") == 0) confirmed = true;
			else if (strcmp(argv[i], "--dev") == 0 && i + 1 < argc) dev_path = argv[++i];
		}
		if (!confirmed) {
			fprintf(stderr, "error: flush-all requires --confirm\n");
			return 2;
		}
		fpdec_err_t rc = fpdec_kernel_flush_all(dev_path, NULL);
		if (rc != FPDEC_OK) {
			fprintf(stderr, "error: %s\n", fpdec_err_str(rc));
			return 1;
		}
		printf("flushed\n");
		return 0;
	}

	if (strcmp(cmd, "unregister") == 0 && argc >= 6) {
		uint32_t dev = 0, ctype = 0, csub = 0;
		uint64_t ino = 0;
		if (!parse_u32_strict(argv[2], &dev) || !parse_u64_strict(argv[3], &ino) ||
		    !parse_u32_strict(argv[4], &ctype) || !parse_u32_strict(argv[5], &csub)) {
			fprintf(stderr, "error: invalid numeric argument for unregister\n");
			return 2;
		}
		for (int i = 6; i + 1 < argc; i++) {
			if (strcmp(argv[i], "--dev") == 0) dev_path = argv[++i];
		}
		fpdec_err_t rc = fpdec_kernel_unregister(dev_path, NULL, dev, ino, ctype, csub);
		if (rc != FPDEC_OK) {
			fprintf(stderr, "error: %s\n", fpdec_err_str(rc));
			return 1;
		}
		printf("unregistered\n");
		return 0;
	}

	if ((strcmp(cmd, "register") == 0 ||
	     strcmp(cmd, "register-status") == 0 ||
	     strcmp(cmd, "register-exec-status") == 0) && argc >= 6) {
		bool replace = false, dry_run = false;
		const char *extra_cred_dirs[4] = { NULL, NULL, NULL, NULL };
		size_t extra_cred_dir_count = 0;
		const char *supf_v3_path = NULL;
		uint32_t delay_s = 25u;
		for (int i = 6; i < argc; i++) {
			if (strcmp(argv[i], "--replace") == 0) replace = true;
			else if (strcmp(argv[i], "--dry-run") == 0) dry_run = true;
			else if (strcmp(argv[i], "--dev") == 0 && i + 1 < argc) dev_path = argv[++i];
			else if (strcmp(argv[i], "--cred-dir") == 0 && i + 1 < argc) {
				const char *cd = argv[++i];
				if (extra_cred_dir_count < 4u) extra_cred_dirs[extra_cred_dir_count++] = cd;
			}
			else if (strcmp(argv[i], "--supf-v3") == 0 && i + 1 < argc) supf_v3_path = argv[++i];
			else if (strcmp(argv[i], "--delay-s") == 0 && i + 1 < argc) (void)parse_u32_strict(argv[++i], &delay_s);
		}
		struct stat st;
		if (stat(argv[2], &st) != 0) {
			fprintf(stderr, "error: cannot stat %s\n", argv[2]);
			return 1;
		}
		size_t mlen = 0, slen = 0, ulen = 0, u3len = 0;
		uint8_t *mbuf = read_entire_file(argv[2], &mlen);
		uint8_t *sbuf = read_entire_file(argv[3], &slen);
		uint8_t *ubuf = read_entire_file(argv[4], &ulen);
		uint8_t *u3buf = supf_v3_path ? read_entire_file(supf_v3_path, &u3len) : NULL;
		fpdec_cred_pool_t pool;
		memset(&pool, 0, sizeof(pool));
		fpdec_err_t rc = FPDEC_ERR_IO;
		if (mbuf && sbuf && ubuf && (!supf_v3_path || u3buf)) {
			for (size_t di = 0; di < extra_cred_dir_count; di++) {
				(void)load_cred_dir_into_pool(extra_cred_dirs[di], &pool);
			}
			struct stat cst;
			if (stat(argv[5], &cst) == 0 && S_ISDIR(cst.st_mode)) {
				(void)load_cred_dir_into_pool(argv[5], &pool);
			} else {
				(void)load_cred_file_into_pool(argv[5], path_basename(argv[5]), &pool);
			}
			if (pool.count == 0u) {
				rc = FPDEC_ERR_FORMAT;
			} else {
				fpdec_reg_item_t item;
				memset(&item, 0, sizeof(item));
				item.dev = (uint32_t)st.st_dev;
				item.ino = (uint64_t)st.st_ino;
				item.file_size = (uint64_t)st.st_size;
				item.macho_buf = mbuf;
				item.macho_len = mlen;
				item.sinf_buf = sbuf;
				item.sinf_len = slen;
				item.supf_buf = ubuf;
				item.supf_len = ulen;
				item.supf_v3_buf = u3buf;
				item.supf_v3_len = u3len;
				size_t reg_n = 0;
				rc = fpdec_kernel_register_batch_pool(dev_path, NULL, &item, 1, &pool,
				    replace, dry_run, &reg_n);
			}
		}
		fpdec_secure_zero(&pool, sizeof(pool));
		free(u3buf);
		free(ubuf);
		free(sbuf);
		free(mbuf);
		if (rc != FPDEC_OK) {
			if (strcmp(cmd, "register-status") == 0 || strcmp(cmd, "register-exec-status") == 0) {
				char eline[160];
				(void)snprintf(eline, sizeof(eline), "ELDEN_FPDEC_REGISTER err=%s\n", fpdec_err_str(rc));
				console_line(eline);
			}
			fprintf(stderr, "error: %s\n", fpdec_err_str(rc));
			return 1;
		}
		printf("%s\n", dry_run ? "dry-run-ok" : "registered");
		if (strcmp(cmd, "register-exec-status") == 0 && !dry_run) {
			char pre_line[160];
			(void)snprintf(pre_line, sizeof(pre_line),
			    "ELDEN_FPDEC_PRE_EXEC dev=%u ino=%llu delay_s=%u\n",
			    (unsigned)st.st_dev, (unsigned long long)st.st_ino, delay_s);
			console_line(pre_line);
			struct timespec pre_ts = { (time_t)delay_s, 0L };
			while (nanosleep(&pre_ts, &pre_ts) == -1 && errno == EINTR) {
				/* complete full pre-exec delay */
			}
			pid_t cpid = -1;
			char *cargv[2] = { argv[2], NULL };
			int sp_rc = posix_spawn(&cpid, argv[2], NULL, NULL, cargv, environ);
			int wstatus = 0, waited = 0;
			if (sp_rc == 0 && cpid > 0) {
				struct timespec ts = { 0, 100000000L };
				for (int t = 0; t < 30; t++) {
					pid_t wr = waitpid(cpid, &wstatus, WNOHANG);
					if (wr == cpid) { waited = 1; break; }
					(void)nanosleep(&ts, NULL);
				}
				if (!waited) {
					(void)kill(cpid, SIGKILL);
					(void)waitpid(cpid, &wstatus, 0);
				}
			}
			char eline[256];
			(void)snprintf(eline, sizeof(eline),
			    "ELDEN_FPDEC_EXEC dev=%u ino=%llu spawn_rc=%d pid=%d waited=%d exited=%d code=%d sig=%d\n",
			    (unsigned)st.st_dev, (unsigned long long)st.st_ino,
			    sp_rc, (int)cpid, waited,
			    WIFEXITED(wstatus) ? 1 : 0,
			    WIFEXITED(wstatus) ? WEXITSTATUS(wstatus) : -1,
			    WIFSIGNALED(wstatus) ? WTERMSIG(wstatus) : 0);
			printf("%s", eline);
			console_line(eline);
			size_t post_len = 0;
			uint8_t *post_buf = read_entire_file(argv[2], &post_len);
			if (post_buf != NULL) {
				fpdec_macho_t pm;
				if (fpdec_parse_macho_buf(post_buf, post_len, &pm) == FPDEC_OK && pm.slice_count > 0) {
					(void)snprintf(eline, sizeof(eline),
					    "ELDEN_FPDEC_DISK cryptid=%u encrypted_slices=%zu\n",
					    pm.slices[0].cryptid, pm.encrypted_count);
					console_line(eline);
				}
				free(post_buf);
			}
		}
		if ((strcmp(cmd, "register-status") == 0 || strcmp(cmd, "register-exec-status") == 0) && !dry_run) {
			return report_status(dev_path);
		}
		return 0;
	}

	usage();
	return 2;
}
