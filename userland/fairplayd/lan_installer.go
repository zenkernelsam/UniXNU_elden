// SPDX-License-Identifier: MIT
package fairplayd

import (
	"bufio"
	"archive/zip"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

// LANServerOptions configures the LAN-only HTTP IPA installer & sync server.
type LANServerOptions struct {
	ListenAddr         string
	AppsRoot           string
	DataContainersRoot string
	CredentialPath     string
	CredDirPath        string
	UserCredPath       string
	AppRegdPath        string
	TempDir            string
	Executable         string
	Runner             Runner
	StrictNoRisk       bool
	LogFunc            func(string)
}

// LANServer exposes /health, /sync, /cred, and /install over LAN HTTP.
type LANServer struct {
	mu      sync.Mutex
	manager *Manager
	opts    LANServerOptions
}

func NewLANServer(m *Manager, opts LANServerOptions) *LANServer {
	if opts.ListenAddr == "" {
		opts.ListenAddr = ":17777"
	}
	if opts.AppsRoot == "" {
		opts.AppsRoot = "/private/var/containers/Bundle/Application"
	}
	if opts.AppRegdPath == "" {
		opts.AppRegdPath = "/usr/libexec/elden-appregd"
	}
	if opts.TempDir == "" {
		opts.TempDir = "/private/var/tmp"
	}
	if opts.CredDirPath == "" {
		opts.CredDirPath = "/private/var/db/elden-fp-creds"
	}
	if opts.UserCredPath == "" {
		opts.UserCredPath = "/private/var/db/elden-user.cred"
	}
	return &LANServer{manager: m, opts: opts}
}

func (s *LANServer) logf(format string, args ...any) {
	if s.opts.LogFunc != nil {
		s.opts.LogFunc(fmt.Sprintf(format, args...))
	}
}

func (s *LANServer) activeCredPath(override string) string {
	if strings.TrimSpace(override) != "" {
		return strings.TrimSpace(override)
	}
	if s.opts.CredDirPath != "" {
		if entries, err := os.ReadDir(s.opts.CredDirPath); err == nil {
			for _, e := range entries {
				if !e.IsDir() && !strings.HasPrefix(e.Name(), ".") && !strings.HasSuffix(e.Name(), ".tmp") {
					return s.opts.CredDirPath
				}
			}
		}
	}
	if s.opts.UserCredPath != "" {
		if fi, err := os.Stat(s.opts.UserCredPath); err == nil && fi.Mode().IsRegular() && fi.Size() > 0 {
			return s.opts.UserCredPath
		}
	}
	return s.opts.CredentialPath
}

func (s *LANServer) syncLocked(ctx context.Context, credOverride string) (ContainerSyncResult, error) {
	return SyncAppContainer(ctx, s.manager, ContainerSyncOptions{
		AppsRoot:           s.opts.AppsRoot,
		DataContainersRoot: s.opts.DataContainersRoot,
		CredentialPath:     s.activeCredPath(credOverride),
		Executable:         s.opts.Executable,
		Runner:             s.opts.Runner,
		StrictNoRisk:       s.opts.StrictNoRisk,
	})
}

func LocalIPv4s() []string {
	addrs, err := net.InterfaceAddrs()
	if err != nil {
		return nil
	}
	var out []string
	for _, a := range addrs {
		ipNet, ok := a.(*net.IPNet)
		if !ok || ipNet.IP == nil || ipNet.IP.IsLoopback() {
			continue
		}
		if v4 := ipNet.IP.To4(); v4 != nil {
			out = append(out, v4.String())
		}
	}
	return out
}

func newUpperUUID() (string, error) {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		return "", err
	}
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	h := strings.ToUpper(hex.EncodeToString(b[:]))
	return fmt.Sprintf("%s-%s-%s-%s-%s", h[0:8], h[8:12], h[12:16], h[16:20], h[20:32]), nil
}

func xmlEscape(s string) string {
	r := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;", "'", "&apos;")
	return r.Replace(s)
}

func writeMCMMetadata(containerDir, bundleID, uuid string) error {
	plist := fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>MCMMetadataContentClass</key>
	<integer>1</integer>
	<key>MCMMetadataIdentifier</key>
	<string>%s</string>
	<key>MCMMetadataSchemaVersion</key>
	<integer>1</integer>
	<key>MCMMetadataUUID</key>
	<string>%s</string>
</dict>
</plist>
`, xmlEscape(bundleID), xmlEscape(uuid))
	return os.WriteFile(filepath.Join(containerDir, ".com.apple.mobile_container_manager.metadata.plist"), []byte(plist), 0o644)
}

func (s *LANServer) removeExistingBundleContainer(bundleID, appName string) {
	entries, err := os.ReadDir(s.opts.AppsRoot)
	if err != nil {
		return
	}
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		dir := filepath.Join(s.opts.AppsRoot, e.Name())
		if bundleID != "" {
			if meta, err := os.ReadFile(filepath.Join(dir, ".com.apple.mobile_container_manager.metadata.plist")); err == nil {
				if extractPlistString(meta, "MCMMetadataIdentifier") == bundleID {
					_ = os.RemoveAll(dir)
					continue
				}
			}
		}
		if appName != "" {
			if _, err := os.Stat(filepath.Join(dir, appName)); err == nil {
				_ = os.RemoveAll(dir)
			}
		}
	}
}

func extractIPA(ipaPath, appsRoot, hintBundleID, hintExec string) (containerDir, appPath, bundleID string, filesExtracted int, err error) {
	zr, err := zip.OpenReader(ipaPath)
	if err != nil {
		return "", "", "", 0, fmt.Errorf("open ipa zip: %w", err)
	}
	defer zr.Close()

	var appPrefix, appName string
	var infoFile *zip.File
	for _, f := range zr.File {
		name := strings.ReplaceAll(f.Name, "\\", "/")
		if !strings.HasPrefix(name, "Payload/") {
			continue
		}
		rest := strings.TrimPrefix(name, "Payload/")
		parts := strings.SplitN(rest, "/", 2)
		if len(parts) >= 1 && strings.HasSuffix(parts[0], ".app") && parts[0] != ".app" {
			if appName == "" {
				appName = parts[0]
				appPrefix = "Payload/" + appName + "/"
			}
			if name == appPrefix+"Info.plist" {
				infoFile = f
			}
		}
	}
	if appName == "" {
		return "", "", "", 0, errors.New("ipa missing Payload/*.app")
	}

	bundleID = strings.TrimSpace(hintBundleID)
	execName := strings.TrimSpace(hintExec)
	if (bundleID == "" || execName == "") && infoFile != nil {
		if rc, openErr := infoFile.Open(); openErr == nil {
			if data, readErr := io.ReadAll(io.LimitReader(rc, 2<<20)); readErr == nil {
				if bundleID == "" {
					bundleID = extractPlistString(data, "CFBundleIdentifier")
				}
				if execName == "" {
					execName = extractPlistString(data, "CFBundleExecutable")
				}
			}
			_ = rc.Close()
		}
	}
	if bundleID == "" {
		bundleID = strings.TrimSuffix(appName, ".app")
	}

	uuid, err := newUpperUUID()
	if err != nil {
		return "", "", "", 0, err
	}
	if err := os.MkdirAll(appsRoot, 0o755); err != nil {
		return "", "", "", 0, fmt.Errorf("mkdir appsRoot: %w", err)
	}
	containerDir = filepath.Join(appsRoot, uuid)
	appPath = filepath.Join(containerDir, appName)
	if err := os.MkdirAll(appPath, 0o755); err != nil {
		return "", "", "", 0, fmt.Errorf("mkdir appPath: %w", err)
	}

	cleanContainer := filepath.Clean(containerDir) + string(os.PathSeparator)
	for _, f := range zr.File {
		name := strings.ReplaceAll(f.Name, "\\", "/")
		var dst string
		if strings.HasPrefix(name, appPrefix) {
			rel := strings.TrimPrefix(name, appPrefix)
			if rel == "" {
				continue
			}
			dst = filepath.Join(appPath, filepath.FromSlash(rel))
		} else if name == "iTunesMetadata.plist" {
			dst = filepath.Join(containerDir, "iTunesMetadata.plist")
		} else {
			continue
		}
		cleanDst := filepath.Clean(dst)
		if !strings.HasPrefix(cleanDst, cleanContainer) {
			return "", "", "", filesExtracted, fmt.Errorf("zip path traversal rejected: %s", f.Name)
		}
		if f.FileInfo().IsDir() || strings.HasSuffix(name, "/") {
			if err := os.MkdirAll(cleanDst, 0o755); err != nil {
				return "", "", "", filesExtracted, err
			}
			continue
		}
		if err := os.MkdirAll(filepath.Dir(cleanDst), 0o755); err != nil {
			return "", "", "", filesExtracted, err
		}
		if f.Mode()&os.ModeSymlink != 0 {
			rc, openErr := f.Open()
			if openErr != nil {
				return "", "", "", filesExtracted, openErr
			}
			targetBytes, readErr := io.ReadAll(io.LimitReader(rc, 4096))
			_ = rc.Close()
			if readErr != nil {
				return "", "", "", filesExtracted, readErr
			}
			_ = os.Remove(cleanDst)
			if err := os.Symlink(string(targetBytes), cleanDst); err != nil {
				return "", "", "", filesExtracted, err
			}
			filesExtracted++
			continue
		}
		mode := f.Mode().Perm()
		if mode == 0 {
			mode = 0o644
		}
		if strings.HasSuffix(cleanDst, ".dylib") {
			mode |= 0o755
		}
		rc, openErr := f.Open()
		if openErr != nil {
			return "", "", "", filesExtracted, openErr
		}
		outF, createErr := os.OpenFile(cleanDst, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, mode)
		if createErr != nil {
			_ = rc.Close()
			return "", "", "", filesExtracted, createErr
		}
		_, copyErr := io.Copy(outF, rc)
		closeErr := outF.Close()
		_ = rc.Close()
		if copyErr != nil {
			return "", "", "", filesExtracted, copyErr
		}
		if closeErr != nil {
			return "", "", "", filesExtracted, closeErr
		}
		filesExtracted++
	}

	if execName != "" {
		_ = os.Chmod(filepath.Join(appPath, execName), 0o755)
	}
	if err := writeMCMMetadata(containerDir, bundleID, uuid); err != nil {
		return "", "", "", filesExtracted, err
	}
	chownMobileRecursive(containerDir)
	return containerDir, appPath, bundleID, filesExtracted, nil
}

func (s *LANServer) runAppRegd(ctx context.Context, appPath string) (string, error) {
	if s.opts.AppRegdPath == "" {
		return "", nil
	}
	if _, err := os.Stat(s.opts.AppRegdPath); err != nil {
		return "", fmt.Errorf("appregd missing: %w", err)
	}
	cmd := exec.CommandContext(ctx, s.opts.AppRegdPath, "--register-package", appPath)
	configureMobileCmd(cmd)
	out, err := cmd.CombinedOutput()
	return strings.TrimSpace(string(out)), err
}

func writeHTTPJSON(w io.Writer, code int, statusText string, v any) {
	body, _ := json.Marshal(v)
	body = append(body, '\n')
	fmt.Fprintf(w, "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n", code, statusText, len(body))
	_, _ = w.Write(body)
}

func (s *LANServer) handleConn(ctx context.Context, conn net.Conn) {
	defer conn.Close()
	br := bufio.NewReaderSize(conn, 64*1024)
	reqLine, err := br.ReadString('\n')
	if err != nil {
		return
	}
	parts := strings.Fields(strings.TrimSpace(reqLine))
	if len(parts) < 2 {
		writeHTTPJSON(conn, 400, "Bad Request", map[string]any{"ok": false, "error": "bad request line"})
		return
	}
	method := parts[0]
	rawTarget := parts[1]
	var contentLen int64 = -1
	for {
		line, err := br.ReadString('\n')
		if err != nil {
			return
		}
		line = strings.TrimRight(line, "\r\n")
		if line == "" {
			break
		}
		if k, v, ok := strings.Cut(line, ":"); ok {
			if strings.EqualFold(strings.TrimSpace(k), "Content-Length") {
				if n, perr := strconv.ParseInt(strings.TrimSpace(v), 10, 64); perr == nil {
					contentLen = n
				}
			}
		}
	}
	u, err := url.ParseRequestURI(rawTarget)
	if err != nil {
		writeHTTPJSON(conn, 400, "Bad Request", map[string]any{"ok": false, "error": "bad target"})
		return
	}
	q := u.Query()
	var bodyReader io.Reader = br
	if contentLen >= 0 {
		bodyReader = io.LimitReader(br, contentLen)
	}

	switch u.Path {
	case "/health":
		s.mu.Lock()
		statuses := s.manager.Statuses()
		cred := s.activeCredPath("")
		s.mu.Unlock()
		writeHTTPJSON(conn, 200, "OK", map[string]any{
			"ok":          true,
			"apps_root":   s.opts.AppsRoot,
			"active_cred": cred,
			"ips":         LocalIPv4s(),
			"statuses":    statuses,
		})
	case "/sync":
		if method != "POST" {
			writeHTTPJSON(conn, 405, "Method Not Allowed", map[string]any{"ok": false, "error": "method not allowed"})
			return
		}
		s.mu.Lock()
		res, serr := s.syncLocked(ctx, q.Get("cred"))
		statuses := s.manager.Statuses()
		s.mu.Unlock()
		if serr != nil {
			writeHTTPJSON(conn, 500, "Internal Server Error", map[string]any{"ok": false, "error": serr.Error(), "sync": res, "statuses": statuses})
			return
		}
		writeHTTPJSON(conn, 200, "OK", map[string]any{"ok": true, "sync": res, "statuses": statuses})
	case "/cred":
		if method != "POST" {
			writeHTTPJSON(conn, 405, "Method Not Allowed", map[string]any{"ok": false, "error": "method not allowed"})
			return
		}
		data, rerr := io.ReadAll(io.LimitReader(bodyReader, 1<<20))
		if rerr != nil || len(data) == 0 {
			writeHTTPJSON(conn, 400, "Bad Request", map[string]any{"ok": false, "error": "empty or unreadable cred body"})
			return
		}
		if err := os.MkdirAll(filepath.Dir(s.opts.UserCredPath), 0o755); err != nil {
			writeHTTPJSON(conn, 500, "Internal Server Error", map[string]any{"ok": false, "error": err.Error()})
			return
		}
		if err := os.WriteFile(s.opts.UserCredPath, data, 0o600); err != nil {
			writeHTTPJSON(conn, 500, "Internal Server Error", map[string]any{"ok": false, "error": err.Error()})
			return
		}
		s.logf("ELDEN_FAIRPLAYD_HTTP cred_saved bytes=%d\n", len(data))
		writeHTTPJSON(conn, 200, "OK", map[string]any{"ok": true, "path": s.opts.UserCredPath, "bytes": len(data)})
	case "/install":
		if method != "POST" {
			writeHTTPJSON(conn, 405, "Method Not Allowed", map[string]any{"ok": false, "error": "method not allowed"})
			return
		}
		hintBundleID := q.Get("bundle_id")
		hintExec := q.Get("exec")
		credOverride := q.Get("cred")
		if err := os.MkdirAll(s.opts.TempDir, 0o755); err != nil {
			writeHTTPJSON(conn, 500, "Internal Server Error", map[string]any{"ok": false, "error": err.Error()})
			return
		}
		tmpF, cerr := os.CreateTemp(s.opts.TempDir, "elden-install-*.ipa")
		if cerr != nil {
			writeHTTPJSON(conn, 500, "Internal Server Error", map[string]any{"ok": false, "error": cerr.Error()})
			return
		}
		tmpPath := tmpF.Name()
		defer os.Remove(tmpPath)

		start := time.Now()
		n, copyErr := io.Copy(tmpF, bodyReader)
		closeErr := tmpF.Close()
		if copyErr != nil || closeErr != nil {
			writeHTTPJSON(conn, 400, "Bad Request", map[string]any{"ok": false, "error": fmt.Sprintf("upload failed: %v / %v", copyErr, closeErr)})
			return
		}
		s.logf("ELDEN_FAIRPLAYD_HTTP install_rx bytes=%d dur=%s\n", n, time.Since(start).Round(time.Millisecond))

		s.mu.Lock()
		defer s.mu.Unlock()
		if hintBundleID != "" {
			s.removeExistingBundleContainer(hintBundleID, "")
		}
		containerDir, appPath, bundleID, filesExtracted, extErr := extractIPA(tmpPath, s.opts.AppsRoot, hintBundleID, hintExec)
		if extErr != nil {
			s.logf("ELDEN_FAIRPLAYD_HTTP install_extract_err=%q\n", extErr.Error())
			writeHTTPJSON(conn, 400, "Bad Request", map[string]any{"ok": false, "error": extErr.Error()})
			return
		}
		_ = os.Remove(tmpPath)
		regOut, regErr := s.runAppRegd(ctx, appPath)
		regErrStr := ""
		if regErr != nil {
			regErrStr = regErr.Error()
		}
		syncRes, syncErr := s.syncLocked(ctx, credOverride)
		syncErrStr := ""
		if syncErr != nil {
			syncErrStr = syncErr.Error()
		}
		statuses := s.manager.Statuses()
		s.logf("ELDEN_FAIRPLAYD_HTTP install_done id=%s files=%d reg_err=%q sync_err=%q encrypted=%d\n",
			bundleID, filesExtracted, regErrStr, syncErrStr, syncRes.EncryptedBundles)
		writeHTTPJSON(conn, 200, "OK", map[string]any{
			"ok":              regErr == nil && syncErr == nil,
			"bundle_id":       bundleID,
			"container_dir":   containerDir,
			"app_path":        appPath,
			"bytes":           n,
			"files_extracted": filesExtracted,
			"appregd_output":  regOut,
			"appregd_error":   regErrStr,
			"sync":            syncRes,
			"sync_error":      syncErrStr,
			"statuses":        statuses,
		})
	default:
		writeHTTPJSON(conn, 404, "Not Found", map[string]any{"ok": false, "error": "not found"})
	}
}

// Serve runs initial SyncAppContainer and listens on ListenAddr until ctx is canceled.
func (s *LANServer) Serve(ctx context.Context) error {
	s.mu.Lock()
	res, err := s.syncLocked(ctx, "")
	s.mu.Unlock()
	if err != nil {
		s.logf("ELDEN_FAIRPLAYD_SERVE init_sync_err=%q\n", err.Error())
	} else {
		s.logf("ELDEN_FAIRPLAYD_SERVE init_sync ok scanned=%d encrypted=%d\n", res.ScannedBundles, res.EncryptedBundles)
	}

	ln, err := net.Listen("tcp", s.opts.ListenAddr)
	if err != nil {
		return err
	}
	s.logf("ELDEN_FAIRPLAYD_HTTP listen=%s ips=%s\n", s.opts.ListenAddr, strings.Join(LocalIPv4s(), ","))

	go func() {
		for i := 0; i < 30; i++ {
			ips := LocalIPv4s()
			if len(ips) > 0 {
				s.logf("ELDEN_FAIRPLAYD_HTTP_IP listen=%s ips=%s\n", s.opts.ListenAddr, strings.Join(ips, ","))
				return
			}
			select {
			case <-ctx.Done():
				return
			case <-time.After(2 * time.Second):
			}
		}
	}()

	go func() {
		<-ctx.Done()
		_ = ln.Close()
	}()
	for {
		conn, aerr := ln.Accept()
		if aerr != nil {
			if errors.Is(aerr, net.ErrClosed) || ctx.Err() != nil {
				return nil
			}
			continue
		}
		go s.handleConn(ctx, conn)
	}
}
