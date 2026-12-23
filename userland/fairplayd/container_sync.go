// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
)

// ContainerSyncOptions configures dynamic discovery and synchronization of
// encrypted FairPlay .app bundles under an iOS application container root
// (such as /private/var/containers/Bundle/Application).
type ContainerSyncOptions struct {
	// AppsRoot is the POSIX container root recorded in manifest paths
	// (e.g. "/private/var/containers/Bundle/Application").
	AppsRoot string
	// LocalAppsRoot optionally overrides the host filesystem directory to scan
	// while still emitting POSIX AppsRoot-based paths.
	LocalAppsRoot string
	// DataContainersRoot optionally specifies the iOS Data containers root
	// (e.g. "/private/var/mobile/Containers/Data/Application") used in
	// StrictNoRisk mode to locate per-app StoreKit/receipt files via
	// .com.apple.mobile_container_manager.metadata.plist.
	DataContainersRoot string
	// CredentialPath is the POSIX path to the private FairPlay credential file.
	// Credential bytes are never read by fairplayd.
	CredentialPath string
	// Executable is the fpdec_y700 binary path (default "fpdec_y700").
	Executable string
	// Runner executes fpdec_y700 inspect (default ExecRunner{}).
	Runner Runner
	// StatFunc resolves (dev, ino) for a binary path (default OS unix stat).
	StatFunc func(localPath string) (dev uint32, ino uint64, err error)
	// StrictNoRisk enforces NR-1/NR-4/NR-5 App Store bundle invariants before
	// registering: rejects bundles containing embedded.mobileprovision and
	// requires a real non-empty StoreKit/receipt or _MASReceipt/receipt file.
	StrictNoRisk bool
}

// ContainerSyncResult summarizes one SyncAppContainer pass.
type ContainerSyncResult struct {
	ScannedBundles   int
	EncryptedBundles int
	Added            int
	Updated          int
	Removed          int
	Unchanged        int
	SkippedPolicy    int
}

type appLocation struct {
	localApp string
	posixApp string
}

func isRealDirNoSymlink(p string) bool {
	fi, err := os.Lstat(p)
	if err != nil {
		return false
	}
	return fi.Mode().IsDir() && (fi.Mode()&os.ModeSymlink == 0)
}

func isNonEmptyRegularFile(p string) bool {
	fi, err := os.Lstat(p)
	if err != nil {
		return false
	}
	return fi.Mode().IsRegular() && fi.Size() > 0
}

// checkAppStoreIntegrity verifies NR-1/NR-5 App Store bundle invariants:
// 1) no embedded.mobileprovision (preserves isAppStore semantics);
// 2) a real non-empty receipt file exists under the app's container StoreKit/receipt
//    (or bundle-local StoreKit/receipt / _MASReceipt/receipt).
func extractPlistString(data []byte, key string) string {
	s := string(data)
	needle := "<key>" + key + "</key>"
	idx := strings.Index(s, needle)
	if idx < 0 {
		return ""
	}
	rest := s[idx+len(needle):]
	sStart := strings.Index(rest, "<string>")
	if sStart < 0 {
		return ""
	}
	rest = rest[sStart+len("<string>"):]
	sEnd := strings.Index(rest, "</string>")
	if sEnd < 0 {
		return ""
	}
	return strings.TrimSpace(rest[:sEnd])
}

func readBundleID(localApp string) string {
	data, err := os.ReadFile(filepath.Join(localApp, "Info.plist"))
	if err != nil {
		return ""
	}
	return extractPlistString(data, "CFBundleIdentifier")
}

func hasDataContainerReceipt(dataRoot, bundleID string) bool {
	if dataRoot == "" || bundleID == "" || !isRealDirNoSymlink(dataRoot) {
		return false
	}
	entries, err := os.ReadDir(dataRoot)
	if err != nil {
		return false
	}
	for _, e := range entries {
		if !e.IsDir() {
			continue
		}
		dir := filepath.Join(dataRoot, e.Name())
		if !isRealDirNoSymlink(dir) {
			continue
		}
		metaBytes, err := os.ReadFile(filepath.Join(dir, ".com.apple.mobile_container_manager.metadata.plist"))
		if err != nil {
			continue
		}
		if extractPlistString(metaBytes, "MCMMetadataIdentifier") != bundleID {
			continue
		}
		if isNonEmptyRegularFile(filepath.Join(dir, "StoreKit", "receipt")) {
			return true
		}
	}
	return false
}

func checkAppStoreIntegrity(localApp, dataRoot string) (bool, string) {
	if _, err := os.Lstat(filepath.Join(localApp, "embedded.mobileprovision")); err == nil {
		return false, "embedded.mobileprovision present"
	}
	containerDir := filepath.Dir(localApp)
	receiptCandidates := []string{
		filepath.Join(containerDir, "StoreKit", "receipt"),
		filepath.Join(localApp, "StoreKit", "receipt"),
		filepath.Join(localApp, "_MASReceipt", "receipt"),
	}
	for _, rc := range receiptCandidates {
		if isNonEmptyRegularFile(rc) {
			return true, ""
		}
	}
	if hasDataContainerReceipt(dataRoot, readBundleID(localApp)) {
		return true, ""
	}
	return false, "missing App Store receipt"
}

func hasAnySINF(localApp string) bool {
	check := func(dir string) bool {
		entries, err := os.ReadDir(filepath.Join(dir, "SC_Info"))
		if err != nil {
			return false
		}
		for _, e := range entries {
			if !e.IsDir() && strings.HasSuffix(e.Name(), ".sinf") {
				return true
			}
		}
		return false
	}
	if check(localApp) {
		return true
	}
	for _, sub := range []string{"Frameworks", "PlugIns"} {
		subDir := filepath.Join(localApp, sub)
		if !isRealDirNoSymlink(subDir) {
			continue
		}
		entries, err := os.ReadDir(subDir)
		if err != nil {
			continue
		}
		for _, e := range entries {
			child := filepath.Join(subDir, e.Name())
			if isRealDirNoSymlink(child) && check(child) {
				return true
			}
		}
	}
	return false
}

func discoverAppBundles(localRoot, posixRoot string) ([]appLocation, error) {
	if !isRealDirNoSymlink(localRoot) {
		return nil, fmt.Errorf("apps root is not a real directory: %s", localRoot)
	}
	top, err := os.ReadDir(localRoot)
	if err != nil {
		return nil, fmt.Errorf("read apps root: %w", err)
	}
	var found []appLocation
	for _, e := range top {
		name := e.Name()
		if name == "." || name == ".." || strings.ContainsAny(name, "/\\\x00") {
			continue
		}
		childLocal := filepath.Join(localRoot, name)
		if !isRealDirNoSymlink(childLocal) {
			continue
		}
		if strings.HasSuffix(name, ".app") {
			found = append(found, appLocation{
				localApp: childLocal,
				posixApp: path.Join(posixRoot, name),
			})
			continue
		}
		// Standard iOS container layout: <AppsRoot>/<UUID>/<Name>.app
		inner, readErr := os.ReadDir(childLocal)
		if readErr != nil {
			continue
		}
		for _, ie := range inner {
			iname := ie.Name()
			if !strings.HasSuffix(iname, ".app") || strings.ContainsAny(iname, "/\\\x00") {
				continue
			}
			appLocal := filepath.Join(childLocal, iname)
			if !isRealDirNoSymlink(appLocal) {
				continue
			}
			found = append(found, appLocation{
				localApp: appLocal,
				posixApp: path.Join(posixRoot, name, iname),
			})
		}
	}
	sort.Slice(found, func(i, j int) bool { return found[i].posixApp < found[j].posixApp })
	return found, nil
}

func bundlesContentEqual(a, b Bundle) bool {
	return a.ID == b.ID && a.AppPath == b.AppPath && reflect.DeepEqual(a.Artifacts, b.Artifacts)
}

func pathUnderRoot(p, root string) bool {
	cleanRoot := path.Clean(root)
	cleanP := path.Clean(p)
	if cleanRoot == "/" {
		return strings.HasPrefix(cleanP, "/")
	}
	return cleanP == cleanRoot || strings.HasPrefix(cleanP, cleanRoot+"/")
}

// SyncAppContainer reconciles all encrypted FairPlay .app bundles under
// opts.AppsRoot against Manager's persisted manifest and kernel registry:
//   - newly discovered encrypted apps are registered and persisted;
//   - updated apps (changed path/slices/artifacts) bump generation and re-register;
//   - removed apps under opts.AppsRoot are unregistered and purged from the manifest;
//   - plaintext (cryptid=0) or non-SC_Info apps are skipped cleanly.
func SyncAppContainer(ctx context.Context, m *Manager, opts ContainerSyncOptions) (ContainerSyncResult, error) {
	var res ContainerSyncResult
	if m == nil {
		return res, errors.New("manager is required")
	}
	appsRoot := path.Clean(opts.AppsRoot)
	if !path.IsAbs(appsRoot) || strings.Contains(appsRoot, "..") || strings.ContainsRune(appsRoot, 0) {
		return res, errors.New("apps_root must be an absolute POSIX path without ..")
	}
	credPath := path.Clean(opts.CredentialPath)
	if opts.CredentialPath == "" || !path.IsAbs(credPath) || strings.Contains(credPath, "..") || strings.ContainsRune(credPath, 0) {
		return res, errors.New("credential_path must be an absolute POSIX path without ..")
	}
	localRoot := opts.LocalAppsRoot
	if localRoot == "" {
		localRoot = filepath.FromSlash(appsRoot)
	}

	if err := m.Rebuild(ctx); err != nil {
		return res, fmt.Errorf("initial rebuild: %w", err)
	}

	m.mu.Lock()
	existing := cloneBundles(m.managed)
	existingReg := make(map[string]bool, len(m.status))
	for id, st := range m.status {
		existingReg[id] = st.Registered
	}
	m.mu.Unlock()

	apps, err := discoverAppBundles(localRoot, appsRoot)
	if err != nil {
		return res, err
	}
	res.ScannedBundles = len(apps)

	seenIDs := make(map[string]struct{}, len(apps))
	var errs []error

	for _, loc := range apps {
		if err := ctx.Err(); err != nil {
			return res, err
		}
		if !hasAnySINF(loc.localApp) {
			continue
		}
		if opts.StrictNoRisk {
			dataRoot := opts.DataContainersRoot
			if dataRoot == "" && opts.LocalAppsRoot == "" {
				dataRoot = "/private/var/mobile/Containers/Data/Application"
			}
			if ok, _ := checkAppStoreIntegrity(loc.localApp, dataRoot); !ok {
				res.SkippedPolicy++
				continue
			}
		}
		scanned, scanErr := ScanAppBundle(ctx, ScanOptions{
			AppPath:        loc.posixApp,
			LocalRoot:      loc.localApp,
			Generation:     1,
			CredentialPath: credPath,
			Executable:     opts.Executable,
			Runner:         opts.Runner,
			StatFunc:       opts.StatFunc,
		})
		if scanErr != nil {
			if strings.Contains(scanErr.Error(), "no encrypted FairPlay artifacts") ||
				strings.Contains(scanErr.Error(), "no FairPlay SC_Info artifacts") {
				continue
			}
			errs = append(errs, fmt.Errorf("scan %s: %w", loc.posixApp, scanErr))
			continue
		}
		res.EncryptedBundles++
		seenIDs[scanned.ID] = struct{}{}

		prev, had := existing[scanned.ID]
		if had && bundlesContentEqual(prev, scanned) && existingReg[scanned.ID] {
			res.Unchanged++
			continue
		}
		if had {
			scanned.Generation = prev.Generation + 1
		} else {
			scanned.Generation = 1
		}
		if instErr := m.InstallOrUpdate(ctx, scanned); instErr != nil {
			errs = append(errs, fmt.Errorf("sync %s: %w", scanned.ID, instErr))
			continue
		}
		if had {
			res.Updated++
		} else {
			res.Added++
		}
	}

	// Remove bundles under AppsRoot that are no longer present on disk.
	var removeIDs []string
	for id, b := range existing {
		if !pathUnderRoot(b.AppPath, appsRoot) {
			continue
		}
		if _, ok := seenIDs[id]; !ok {
			removeIDs = append(removeIDs, id)
		}
	}
	sort.Strings(removeIDs)
	for _, id := range removeIDs {
		if unErr := m.Uninstall(ctx, id); unErr != nil {
			errs = append(errs, fmt.Errorf("uninstall %s: %w", id, unErr))
			continue
		}
		res.Removed++
	}

	return res, errors.Join(errs...)
}
