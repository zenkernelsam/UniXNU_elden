// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
)

type fakeRegistrar struct {
	registered     map[string]Bundle
	calls          []string
	failRegister   func(Bundle) error
	failUnregister func(Bundle) error
}

func newFakeRegistrar() *fakeRegistrar {
	return &fakeRegistrar{registered: make(map[string]Bundle)}
}

func (f *fakeRegistrar) Register(_ context.Context, b Bundle) error {
	f.calls = append(f.calls, "register:"+b.ID+":"+string(rune('0'+b.Generation)))
	if f.failRegister != nil {
		if err := f.failRegister(b); err != nil {
			return err
		}
	}
	f.registered[b.ID] = b
	return nil
}

func (f *fakeRegistrar) Unregister(_ context.Context, b Bundle) error {
	f.calls = append(f.calls, "unregister:"+b.ID)
	if f.failUnregister != nil {
		if err := f.failUnregister(b); err != nil {
			return err
		}
	}
	if _, ok := f.registered[b.ID]; !ok {
		return ErrNotRegistered
	}
	delete(f.registered, b.ID)
	return nil
}

type fakeManifest struct {
	bundles  []Bundle
	failSave error
}

func (f *fakeManifest) Load(context.Context) ([]Bundle, error) {
	return append([]Bundle(nil), f.bundles...), nil
}

func (f *fakeManifest) Save(_ context.Context, bundles []Bundle) error {
	if f.failSave != nil {
		return f.failSave
	}
	f.bundles = append([]Bundle(nil), bundles...)
	return nil
}

func testBundle(id string, gen uint64) Bundle {
	return Bundle{
		ID:         id,
		AppPath:    "/Applications/" + id + ".app",
		Generation: gen,
		Artifacts: []Artifact{{
			BinaryPath:     "/Applications/" + id + ".app/" + id,
			SINFPath:       "/private/var/mobile/EldenFP/" + id + "/sinf",
			SUPFPath:       "/private/var/mobile/EldenFP/" + id + "/supf",
			CredentialPath: "/private/var/mobile/EldenFP/" + id + "/cred",
			Slices: []SliceKey{{
				Device:     0x01000004,
				Inode:      42,
				CPUType:    0x0100000c,
				CPUSubtype: 0,
			}},
		}},
	}
}

func TestValidateBundle(t *testing.T) {
	if err := ValidateBundle(testBundle("com.example.one", 1)); err != nil {
		t.Fatalf("valid bundle rejected: %v", err)
	}
	bad := []Bundle{
		{ID: "", AppPath: "/Applications/a.app", Generation: 1, Artifacts: testBundle("a", 1).Artifacts},
		{ID: "a/b", AppPath: "/Applications/a.app", Generation: 1, Artifacts: testBundle("a", 1).Artifacts},
		{ID: "a", AppPath: "relative.app", Generation: 1, Artifacts: testBundle("a", 1).Artifacts},
		{ID: "a", AppPath: "/Applications/../a.app", Generation: 1, Artifacts: testBundle("a", 1).Artifacts},
		{ID: "a", AppPath: "/Applications/a.app", Generation: 0, Artifacts: testBundle("a", 1).Artifacts},
		{ID: "a", AppPath: "/Applications/a.app", Generation: 1},
	}
	for i, b := range bad {
		if err := ValidateBundle(b); err == nil {
			t.Errorf("bad bundle %d accepted", i)
		}
	}
	b := testBundle("a", 1)
	b.Artifacts[0].CredentialPath = "relative"
	if err := ValidateBundle(b); err == nil {
		t.Error("relative artifact path accepted")
	}
	b = testBundle("a", 1)
	b.Artifacts[0].Slices = nil
	if err := ValidateBundle(b); err == nil {
		t.Error("artifact without slice registration keys accepted")
	}
	b = testBundle("a", 1)
	b.Artifacts[0].Slices[0].Inode = 0
	if err := ValidateBundle(b); err == nil {
		t.Error("incomplete slice registration key accepted")
	}
}

func TestRebuildRegistersSortedAndReportsStatus(t *testing.T) {
	reg := newFakeRegistrar()
	mf := &fakeManifest{bundles: []Bundle{testBundle("com.example.z", 1), testBundle("com.example.a", 2)}}
	m, err := NewManager(reg, mf)
	if err != nil {
		t.Fatal(err)
	}
	if err := m.Rebuild(context.Background()); err != nil {
		t.Fatalf("Rebuild: %v", err)
	}
	if got := reg.calls; !reflect.DeepEqual(got, []string{"register:com.example.a:2", "register:com.example.z:1"}) {
		t.Fatalf("register order = %v", got)
	}
	statuses := m.Statuses()
	if len(statuses) != 2 || !statuses[0].Registered || !statuses[1].Registered {
		t.Fatalf("statuses = %+v", statuses)
	}
	if statuses[0].ID != "com.example.a" || statuses[1].ID != "com.example.z" {
		t.Fatalf("status order = %+v", statuses)
	}
}

func TestRebuildIsolatesOneFailure(t *testing.T) {
	reg := newFakeRegistrar()
	boom := errors.New("bad credential record")
	reg.failRegister = func(b Bundle) error {
		if b.ID == "com.example.b" {
			return boom
		}
		return nil
	}
	mf := &fakeManifest{bundles: []Bundle{testBundle("com.example.a", 1), testBundle("com.example.b", 1), testBundle("com.example.c", 1)}}
	m, _ := NewManager(reg, mf)
	err := m.Rebuild(context.Background())
	if !errors.Is(err, boom) || !strings.Contains(err.Error(), "com.example.b") {
		t.Fatalf("Rebuild error = %v", err)
	}
	if len(reg.registered) != 2 {
		t.Fatalf("registered = %v", reg.registered)
	}
	for _, s := range m.Statuses() {
		if s.ID == "com.example.b" && (s.Registered || !errors.Is(s.LastError, boom)) {
			t.Fatalf("failed status = %+v", s)
		}
	}
}

func TestInstallUpdateAndRollbackOnSaveFailure(t *testing.T) {
	ctx := context.Background()
	reg := newFakeRegistrar()
	mf := &fakeManifest{}
	m, _ := NewManager(reg, mf)
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 1)); err != nil {
		t.Fatal(err)
	}
	if got := reg.registered["com.example.a"].Generation; got != 1 {
		t.Fatalf("registered generation = %d", got)
	}
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 2)); err != nil {
		t.Fatalf("update: %v", err)
	}
	if got := reg.registered["com.example.a"].Generation; got != 2 {
		t.Fatalf("updated generation = %d", got)
	}
	if len(mf.bundles) != 1 || mf.bundles[0].Generation != 2 {
		t.Fatalf("manifest after update = %+v", mf.bundles)
	}
	saveBoom := errors.New("disk full")
	mf.failSave = saveBoom
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 3)); !errors.Is(err, saveBoom) {
		t.Fatalf("update save error = %v", err)
	}
	if got := reg.registered["com.example.a"].Generation; got != 2 {
		t.Fatalf("rollback left generation %d", got)
	}
	if len(mf.bundles) != 1 || mf.bundles[0].Generation != 2 {
		t.Fatalf("manifest changed on failed save: %+v", mf.bundles)
	}
	if got := m.Statuses()[0].Generation; got != 2 {
		t.Fatalf("status after rollback = %d", got)
	}
}

func TestInstallFailureRestoresOldRegistration(t *testing.T) {
	ctx := context.Background()
	reg := newFakeRegistrar()
	mf := &fakeManifest{}
	m, _ := NewManager(reg, mf)
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 1)); err != nil {
		t.Fatal(err)
	}
	boom := errors.New("register failed")
	reg.failRegister = func(b Bundle) error {
		if b.Generation == 2 {
			return boom
		}
		return nil
	}
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 2)); !errors.Is(err, boom) {
		t.Fatalf("register error = %v", err)
	}
	if got := reg.registered["com.example.a"].Generation; got != 1 {
		t.Fatalf("old generation not restored: %d", got)
	}
	if len(mf.bundles) != 1 || mf.bundles[0].Generation != 1 {
		t.Fatalf("manifest changed on register failure: %+v", mf.bundles)
	}
}

func TestUninstallIdempotentWhenRegistryLost(t *testing.T) {
	ctx := context.Background()
	reg := newFakeRegistrar()
	mf := &fakeManifest{}
	m, _ := NewManager(reg, mf)
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 1)); err != nil {
		t.Fatal(err)
	}
	// Simulate reboot: the kernel registry is RAM-only and comes back empty.
	reg.registered = make(map[string]Bundle)
	if err := m.Uninstall(ctx, "com.example.a"); err != nil {
		t.Fatalf("uninstall after registry loss: %v", err)
	}
	if len(mf.bundles) != 0 || len(m.Managed()) != 0 {
		t.Fatalf("manifest/managed not cleared: %+v %+v", mf.bundles, m.Managed())
	}
	if err := m.Uninstall(ctx, "com.example.a"); err != nil {
		t.Fatalf("second uninstall: %v", err)
	}
}

func TestUninstallSaveFailureRestoresRegistration(t *testing.T) {
	ctx := context.Background()
	reg := newFakeRegistrar()
	mf := &fakeManifest{}
	m, _ := NewManager(reg, mf)
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 1)); err != nil {
		t.Fatal(err)
	}
	saveBoom := errors.New("fsync failed")
	mf.failSave = saveBoom
	if err := m.Uninstall(ctx, "com.example.a"); !errors.Is(err, saveBoom) {
		t.Fatalf("uninstall error = %v", err)
	}
	if _, ok := reg.registered["com.example.a"]; !ok {
		t.Fatal("registration not restored after manifest failure")
	}
	if len(mf.bundles) != 1 || mf.bundles[0].ID != "com.example.a" {
		t.Fatalf("manifest changed after failed save: %+v", mf.bundles)
	}
}

func TestContextCancellation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	reg := newFakeRegistrar()
	mf := &fakeManifest{bundles: []Bundle{testBundle("com.example.a", 1)}}
	m, _ := NewManager(reg, mf)
	if err := m.Rebuild(ctx); !errors.Is(err, context.Canceled) {
		t.Fatalf("Rebuild canceled error = %v", err)
	}
	if err := m.InstallOrUpdate(ctx, testBundle("com.example.a", 1)); !errors.Is(err, context.Canceled) {
		t.Fatalf("InstallOrUpdate canceled error = %v", err)
	}
	if err := m.Uninstall(ctx, "com.example.a"); !errors.Is(err, context.Canceled) {
		t.Fatalf("Uninstall canceled error = %v", err)
	}
	if len(reg.calls) != 0 {
		t.Fatalf("canceled operations called registrar: %v", reg.calls)
	}
}

func TestFileManifestRoundTripAndPermissions(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "fairplayd")
	path := filepath.Join(dir, "manifest.json")
	mf := FileManifest{Path: path}
	ctx := context.Background()
	if got, err := mf.Load(ctx); err != nil || len(got) != 0 {
		t.Fatalf("missing manifest load = %+v, %v", got, err)
	}
	in := []Bundle{testBundle("com.example.a", 1), testBundle("com.example.b", 2)}
	if err := mf.Save(ctx, in); err != nil {
		t.Fatal(err)
	}
	got, err := mf.Load(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, in) {
		t.Fatalf("round trip mismatch: %+v != %+v", got, in)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"cred_bytes", "keybag", "SIDB"} {
		if strings.Contains(string(data), secret) {
			t.Fatalf("manifest unexpectedly contains %q", secret)
		}
	}
	if runtime.GOOS != "windows" {
		di, err := os.Stat(dir)
		if err != nil {
			t.Fatal(err)
		}
		fi, err := os.Stat(path)
		if err != nil {
			t.Fatal(err)
		}
		if di.Mode().Perm() != 0o700 {
			t.Fatalf("dir mode = %o", di.Mode().Perm())
		}
		if fi.Mode().Perm() != 0o600 {
			t.Fatalf("file mode = %o", fi.Mode().Perm())
		}
	}
	if err := mf.Save(ctx, in[:1]); err != nil {
		t.Fatal(err)
	}
	got, err = mf.Load(ctx)
	if err != nil || len(got) != 1 || got[0].ID != "com.example.a" {
		t.Fatalf("replacement load = %+v, %v", got, err)
	}
	if entries, _ := os.ReadDir(dir); len(entries) != 1 {
		t.Fatalf("temporary manifest file leaked: %v", entries)
	}
}

func TestFileManifestRejectsOversize(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "manifest.json")
	if err := os.WriteFile(path, make([]byte, maxManifestBytes+1), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := (FileManifest{Path: path}).Load(context.Background()); err == nil {
		t.Fatal("oversize manifest accepted")
	}
}
