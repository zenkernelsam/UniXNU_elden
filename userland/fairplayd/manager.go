// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"sync"
)

// ErrNotRegistered lets unregister be idempotent when the kernel registry is
// already empty (for example after a reboot).
var ErrNotRegistered = errors.New("fairplay registry entry not found")

// Artifact describes one encrypted Mach-O slice and the files needed by
// fpdec_y700 register. Only paths are stored; credential bytes never enter the
// manifest.
type Artifact struct {
	BinaryPath     string     `json:"binary_path"`
	SINFPath       string     `json:"sinf_path"`
	SUPFPath       string     `json:"supf_path"`
	CredentialPath string     `json:"credential_path"`
	Slices         []SliceKey `json:"slices"`
}

// SliceKey is the (dev, ino, cpu_type, cpu_subtype) tuple required to remove
// one registered encrypted slice from the kernel registry.
type SliceKey struct {
	Device     uint32 `json:"device"`
	Inode      uint64 `json:"inode"`
	CPUType    uint32 `json:"cpu_type"`
	CPUSubtype uint32 `json:"cpu_subtype"`
}

// Bundle is one managed application record. Generation lets an update replace
// an older registration only when the record actually changed.
type Bundle struct {
	ID         string     `json:"id"`
	AppPath    string     `json:"app_path"`
	Generation uint64     `json:"generation"`
	Artifacts  []Artifact `json:"artifacts"`
}

func ValidateBundle(b Bundle) error {
	if strings.TrimSpace(b.ID) == "" || strings.ContainsAny(b.ID, "/\\\x00") {
		return errors.New("invalid bundle id")
	}
	if !path.IsAbs(b.AppPath) || strings.Contains(b.AppPath, "..") {
		return errors.New("bundle app path must be absolute without ..")
	}
	if b.Generation == 0 {
		return errors.New("bundle generation must be nonzero")
	}
	if len(b.Artifacts) == 0 {
		return errors.New("bundle has no artifacts")
	}
	for i, a := range b.Artifacts {
		for _, p := range []string{a.BinaryPath, a.SINFPath, a.SUPFPath, a.CredentialPath} {
			if !path.IsAbs(p) || strings.Contains(p, "..") {
				return fmt.Errorf("artifact %d path must be absolute without ..", i)
			}
		}
		if len(a.Slices) == 0 {
			return fmt.Errorf("artifact %d has no slice registration keys", i)
		}
		for j, s := range a.Slices {
			if s.Device == 0 || s.Inode == 0 || s.CPUType == 0 {
				return fmt.Errorf("artifact %d slice %d has an incomplete registration key", i, j)
			}
		}
	}
	return nil
}

func cloneBundles(in map[string]Bundle) map[string]Bundle {
	out := make(map[string]Bundle, len(in))
	for k, v := range in {
		v.Artifacts = cloneArtifacts(v.Artifacts)
		out[k] = v
	}
	return out
}

func cloneArtifacts(in []Artifact) []Artifact {
	out := make([]Artifact, len(in))
	for i, a := range in {
		out[i] = a
		out[i].Slices = append([]SliceKey(nil), a.Slices...)
	}
	return out
}

func sortedBundles(in map[string]Bundle) []Bundle {
	out := make([]Bundle, 0, len(in))
	for _, v := range in {
		out = append(out, v)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	return out
}

// Registrar is the kernel registration boundary (fpdec_y700 register/unregister
// or an in-memory test fake). Register must replace an existing record for the
// same keys; Unregister returns ErrNotRegistered when nothing matched.
type Registrar interface {
	Register(ctx context.Context, b Bundle) error
	Unregister(ctx context.Context, b Bundle) error
}

// Manifest is the durable managed-app list. It must be atomic and must never
// persist credential contents.
type Manifest interface {
	Load(ctx context.Context) ([]Bundle, error)
	Save(ctx context.Context, bundles []Bundle) error
}

// Status is the non-secret runtime view for readiness checks.
type Status struct {
	ID         string
	Generation uint64
	Registered bool
	LastError  error
}

// Manager is the event-driven startup/update/uninstall state machine. It does
// not poll: Rebuild runs once at startup and lifecycle events call the other
// methods.
type Manager struct {
	mu        sync.Mutex
	registrar Registrar
	manifest  Manifest
	managed   map[string]Bundle
	status    map[string]Status
}

func NewManager(registrar Registrar, manifest Manifest) (*Manager, error) {
	if registrar == nil || manifest == nil {
		return nil, errors.New("registrar and manifest are required")
	}
	return &Manager{
		registrar: registrar,
		manifest:  manifest,
		managed:   make(map[string]Bundle),
		status:    make(map[string]Status),
	}, nil
}

// Rebuild reloads the manifest and re-registers every managed bundle after
// boot. A failure is isolated to that bundle and returned joined, so one bad
// app cannot silently hide the others.
func (m *Manager) Rebuild(ctx context.Context) error {
	if ctx == nil {
		return errors.New("context is nil")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()

	loaded, err := m.manifest.Load(ctx)
	if err != nil {
		return fmt.Errorf("load managed apps: %w", err)
	}
	next := make(map[string]Bundle, len(loaded))
	for _, b := range loaded {
		if err := ValidateBundle(b); err != nil {
			return fmt.Errorf("managed app %q: %w", b.ID, err)
		}
		if _, dup := next[b.ID]; dup {
			return fmt.Errorf("duplicate managed app %q", b.ID)
		}
		next[b.ID] = b
	}
	m.managed = cloneBundles(next)
	m.status = make(map[string]Status, len(next))
	var errs []error
	for _, b := range sortedBundles(next) {
		if err := m.registrar.Register(ctx, b); err != nil {
			m.status[b.ID] = Status{ID: b.ID, Generation: b.Generation, Registered: false, LastError: err}
			errs = append(errs, fmt.Errorf("rebuild %s: %w", b.ID, err))
			continue
		}
		m.status[b.ID] = Status{ID: b.ID, Generation: b.Generation, Registered: true}
	}
	return errors.Join(errs...)
}

// InstallOrUpdate registers a new version and then persists the manifest. If
// persistence fails, the previous registration is restored; if registration
// fails, the old registration is restored and the manifest is untouched.
func (m *Manager) InstallOrUpdate(ctx context.Context, b Bundle) error {
	if ctx == nil {
		return errors.New("context is nil")
	}
	if err := ValidateBundle(b); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()

	old, hadOld := m.managed[b.ID]
	if hadOld {
		if err := m.registrar.Unregister(ctx, old); err != nil && !errors.Is(err, ErrNotRegistered) {
			return fmt.Errorf("unregister old %s: %w", b.ID, err)
		}
	}
	if err := m.registrar.Register(ctx, b); err != nil {
		if hadOld {
			if restoreErr := m.registrar.Register(ctx, old); restoreErr != nil {
				return errors.Join(fmt.Errorf("register %s: %w", b.ID, err), fmt.Errorf("restore %s: %w", b.ID, restoreErr))
			}
		}
		return fmt.Errorf("register %s: %w", b.ID, err)
	}
	next := cloneBundles(m.managed)
	next[b.ID] = b
	if err := m.manifest.Save(ctx, sortedBundles(next)); err != nil {
		var rbErrs []error
		if unregErr := m.registrar.Unregister(ctx, b); unregErr != nil && !errors.Is(unregErr, ErrNotRegistered) {
			rbErrs = append(rbErrs, fmt.Errorf("rollback unregister %s: %w", b.ID, unregErr))
		}
		if hadOld {
			if restoreErr := m.registrar.Register(ctx, old); restoreErr != nil {
				rbErrs = append(rbErrs, fmt.Errorf("restore %s: %w", b.ID, restoreErr))
			}
		}
		return errors.Join(fmt.Errorf("persist manifest: %w", err), errors.Join(rbErrs...))
	}
	m.managed = next
	m.status[b.ID] = Status{ID: b.ID, Generation: b.Generation, Registered: true}
	return nil
}

// Uninstall removes a bundle from the registry and then from the manifest. It
// is idempotent when the registry already lost the entry (RAM-only registry).
func (m *Manager) Uninstall(ctx context.Context, id string) error {
	if ctx == nil {
		return errors.New("context is nil")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	m.mu.Lock()
	defer m.mu.Unlock()

	old, ok := m.managed[id]
	if !ok {
		return nil
	}
	if err := m.registrar.Unregister(ctx, old); err != nil && !errors.Is(err, ErrNotRegistered) {
		return fmt.Errorf("unregister %s: %w", id, err)
	}
	next := cloneBundles(m.managed)
	delete(next, id)
	if err := m.manifest.Save(ctx, sortedBundles(next)); err != nil {
		if restoreErr := m.registrar.Register(ctx, old); restoreErr != nil {
			return errors.Join(fmt.Errorf("persist manifest: %w", err), fmt.Errorf("restore %s: %w", id, restoreErr))
		}
		return fmt.Errorf("persist manifest: %w", err)
	}
	delete(m.managed, id)
	delete(m.status, id)
	return nil
}

// Statuses returns sorted non-secret readiness records. LastError is the
// underlying registration error, never a credential value.
func (m *Manager) Statuses() []Status {
	m.mu.Lock()
	defer m.mu.Unlock()
	ids := make([]string, 0, len(m.status))
	for id := range m.status {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	out := make([]Status, 0, len(ids))
	for _, id := range ids {
		out = append(out, m.status[id])
	}
	return out
}

// Managed returns a copy of the current managed set for host-side inspection.
func (m *Manager) Managed() []Bundle {
	m.mu.Lock()
	defer m.mu.Unlock()
	return sortedBundles(cloneBundles(m.managed))
}

// FileManifest stores a non-secret JSON manifest with 0700 directory and 0600
// file permissions and atomic replacement. Credential blobs must live in
// separate files referenced by path only.
type FileManifest struct {
	Path string
}

const maxManifestBytes = 4 << 20

func (f FileManifest) Load(ctx context.Context) ([]Bundle, error) {
	if ctx == nil {
		return nil, errors.New("context is nil")
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if f.Path == "" {
		return nil, errors.New("manifest path is empty")
	}
	file, err := os.Open(f.Path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, maxManifestBytes+1))
	if err != nil {
		return nil, err
	}
	if len(data) > maxManifestBytes {
		return nil, errors.New("manifest exceeds size limit")
	}
	var bundles []Bundle
	if err := json.Unmarshal(data, &bundles); err != nil {
		return nil, fmt.Errorf("decode manifest: %w", err)
	}
	return bundles, nil
}

func (f FileManifest) Save(ctx context.Context, bundles []Bundle) error {
	if ctx == nil {
		return errors.New("context is nil")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if f.Path == "" {
		return errors.New("manifest path is empty")
	}
	data, err := json.MarshalIndent(bundles, "", "  ")
	if err != nil {
		return err
	}
	if len(data) > maxManifestBytes {
		return errors.New("manifest exceeds size limit")
	}
	dir := filepath.Dir(f.Path)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	if err := os.Chmod(dir, 0o700); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, ".fairplayd-manifest-*.tmp")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	cleanup := func() {
		_ = tmp.Close()
		_ = os.Remove(tmpName)
	}
	if err := tmp.Chmod(0o600); err != nil {
		cleanup()
		return err
	}
	if _, err := tmp.Write(data); err != nil {
		cleanup()
		return err
	}
	if err := tmp.Sync(); err != nil {
		cleanup()
		return err
	}
	if err := tmp.Close(); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	if err := os.Rename(tmpName, f.Path); err != nil {
		_ = os.Remove(tmpName)
		return err
	}
	// Reassert the final mode in case an existing file was replaced.
	if err := os.Chmod(f.Path, 0o600); err != nil {
		return err
	}
	return nil
}
