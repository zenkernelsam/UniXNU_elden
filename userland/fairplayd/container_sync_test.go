// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeDummyApp(t *testing.T, appDir, bundleID, binName string, withSCInfo bool, frameworks ...string) {
	t.Helper()
	if err := os.MkdirAll(appDir, 0o755); err != nil {
		t.Fatalf("mkdir app: %v", err)
	}
	plist := `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>` + bundleID + `</string>
</dict></plist>`
	if err := os.WriteFile(filepath.Join(appDir, "Info.plist"), []byte(plist), 0o644); err != nil {
		t.Fatalf("write Info.plist: %v", err)
	}
	if err := os.WriteFile(filepath.Join(appDir, binName), []byte("macho"), 0o755); err != nil {
		t.Fatalf("write binary: %v", err)
	}
	if withSCInfo {
		sc := filepath.Join(appDir, "SC_Info")
		if err := os.MkdirAll(sc, 0o755); err != nil {
			t.Fatalf("mkdir SC_Info: %v", err)
		}
		_ = os.WriteFile(filepath.Join(sc, binName+".sinf"), []byte("sinf"), 0o600)
		_ = os.WriteFile(filepath.Join(sc, binName+".supf"), []byte("supf"), 0o600)
	}
	for _, fw := range frameworks {
		fwDir := filepath.Join(appDir, "Frameworks", fw+".framework")
		_ = os.MkdirAll(filepath.Join(fwDir, "SC_Info"), 0o755)
		_ = os.WriteFile(filepath.Join(fwDir, fw), []byte("fwmacho"), 0o755)
		_ = os.WriteFile(filepath.Join(fwDir, "SC_Info", fw+".sinf"), []byte("sinf"), 0o600)
		_ = os.WriteFile(filepath.Join(fwDir, "SC_Info", fw+".supf"), []byte("supf"), 0o600)
	}
}

type containerSyncRunner struct {
	inspectMap map[string]string
	registered int
	unregCount int
}

func (r *containerSyncRunner) Run(_ context.Context, _ string, args ...string) (string, string, error) {
	if len(args) >= 2 && args[0] == "inspect" {
		for k, v := range r.inspectMap {
			if strings.HasSuffix(filepath.ToSlash(args[1]), k) {
				return v, "", nil
			}
		}
		return "fat=0 slices=1\nslice[0] cpu=0x100000c sub=0x0 cryptid=0\n", "", nil
	}
	if len(args) >= 1 && args[0] == "register" {
		r.registered++
		return "registered\n", "", nil
	}
	if len(args) >= 1 && args[0] == "unregister" {
		r.unregCount++
		return "unregistered\n", "", nil
	}
	return "", "", nil
}

func TestSyncAppContainerLifecycle(t *testing.T) {
	tmp := t.TempDir()
	appsRoot := filepath.Join(tmp, "Application")
	_ = os.MkdirAll(appsRoot, 0o755)
	manifestPath := filepath.Join(tmp, "manifest.json")

	// 1) Encrypted app with encrypted framework
	app1 := filepath.Join(appsRoot, "UUID-1111", "TestFlight.app")
	writeDummyApp(t, app1, "com.apple.TestFlight", "TestFlight", true, "TFKit")

	// 2) Plaintext app (no SC_Info) -> must be skipped cleanly
	appPlain := filepath.Join(appsRoot, "UUID-2222", "PlainApp.app")
	writeDummyApp(t, appPlain, "com.example.Plain", "PlainApp", false)

	// 3) App with SC_Info but cryptid=0 -> must be skipped cleanly
	appDec := filepath.Join(appsRoot, "UUID-3333", "Decrypted.app")
	writeDummyApp(t, appDec, "com.example.Decrypted", "Decrypted", true)

	runner := &containerSyncRunner{
		inspectMap: map[string]string{
			"/TestFlight": "fat=0 slices=1\nslice[0] cpu=0x100000c sub=0x0 cryptid=1\n",
			"/TFKit":      "fat=0 slices=1\nslice[0] cpu=0x100000c sub=0x0 cryptid=1\n",
			"/Decrypted":  "fat=0 slices=1\nslice[0] cpu=0x100000c sub=0x0 cryptid=0\n",
		},
	}
	statFn := func(localPath string) (uint32, uint64, error) {
		if strings.HasSuffix(filepath.ToSlash(localPath), "/TFKit") {
			return 1, 2002, nil
		}
		return 1, 1001, nil
	}

	mf := FileManifest{Path: manifestPath}
	reg := &CLIRegistrar{Executable: "fpdec_y700", DevicePath: "/dev/elden_fp", Runner: runner}
	m, err := NewManager(reg, mf)
	if err != nil {
		t.Fatalf("NewManager: %v", err)
	}

	opts := ContainerSyncOptions{
		AppsRoot:       "/private/var/containers/Bundle/Application",
		LocalAppsRoot:  appsRoot,
		CredentialPath: "/var/db/elden-fairplay/cred.bin",
		Runner:         runner,
		StatFunc:       statFn,
	}

	// Pass 1: discover & register TestFlight (2 artifacts: main + TFKit)
	res1, err := SyncAppContainer(context.Background(), m, opts)
	if err != nil {
		t.Fatalf("SyncAppContainer pass 1: %v", err)
	}
	if res1.ScannedBundles != 3 || res1.EncryptedBundles != 1 || res1.Added != 1 || res1.Removed != 0 {
		t.Fatalf("unexpected pass 1 result: %+v", res1)
	}
	if runner.registered != 2 {
		t.Fatalf("expected 2 fpdec register calls (main + framework), got %d", runner.registered)
	}

	// Pass 2: idempotent second sync -> unchanged=1, added=0, updated=0
	res2, err := SyncAppContainer(context.Background(), m, opts)
	if err != nil {
		t.Fatalf("SyncAppContainer pass 2: %v", err)
	}
	if res2.Unchanged != 1 || res2.Added != 0 || res2.Updated != 0 || res2.Removed != 0 {
		t.Fatalf("unexpected pass 2 result: %+v", res2)
	}

	// Pass 3: remove TestFlight -> must unregister & remove from manifest
	if err := os.RemoveAll(filepath.Join(appsRoot, "UUID-1111")); err != nil {
		t.Fatalf("remove app1: %v", err)
	}
	res3, err := SyncAppContainer(context.Background(), m, opts)
	if err != nil {
		t.Fatalf("SyncAppContainer pass 3: %v", err)
	}
	if res3.Removed != 1 || res3.EncryptedBundles != 0 {
		t.Fatalf("unexpected pass 3 result: %+v", res3)
	}
	if runner.unregCount != 2 {
		t.Fatalf("expected 2 fpdec unregister calls, got %d", runner.unregCount)
	}
	if len(m.Statuses()) != 0 {
		t.Fatalf("expected 0 remaining managed bundles, got %d", len(m.Statuses()))
	}
}

func TestSyncAppContainerStrictNoRiskPolicy(t *testing.T) {
	writeTestFile := func(t *testing.T, p, body string) {
		t.Helper()
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatalf("mkdir %s: %v", p, err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatalf("write %s: %v", p, err)
		}
	}
	tmp := t.TempDir()
	appsRoot := filepath.Join(tmp, "Application")

	// 1) Valid App Store bundle: SC_Info/*.sinf + StoreKit/receipt, no embedded.mobileprovision
	validContainer := filepath.Join(appsRoot, "UUID-VALID")
	validApp := filepath.Join(validContainer, "ValidApp.app")
	writeTestFile(t, filepath.Join(validApp, "Info.plist"),
		`<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.valid</string><key>CFBundleExecutable</key><string>ValidApp</string></dict></plist>`)
	writeTestFile(t, filepath.Join(validApp, "ValidApp"), "macho-enc")
	writeTestFile(t, filepath.Join(validApp, "SC_Info", "ValidApp.sinf"), "sinf")
	writeTestFile(t, filepath.Join(validApp, "SC_Info", "ValidApp.supf"), "supf")
	writeTestFile(t, filepath.Join(validContainer, "StoreKit", "receipt"), "pkcs7-receipt-bytes")

	// 2) Re-signed bundle with embedded.mobileprovision -> must be skipped in strict mode
	resignedContainer := filepath.Join(appsRoot, "UUID-RESIGNED")
	resignedApp := filepath.Join(resignedContainer, "Resigned.app")
	writeTestFile(t, filepath.Join(resignedApp, "Info.plist"),
		`<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.resigned</string><key>CFBundleExecutable</key><string>Resigned</string></dict></plist>`)
	writeTestFile(t, filepath.Join(resignedApp, "Resigned"), "macho-enc")
	writeTestFile(t, filepath.Join(resignedApp, "SC_Info", "Resigned.sinf"), "sinf")
	writeTestFile(t, filepath.Join(resignedApp, "embedded.mobileprovision"), "profile")
	writeTestFile(t, filepath.Join(resignedContainer, "StoreKit", "receipt"), "pkcs7-receipt-bytes")

	// 3) Encrypted bundle missing StoreKit/receipt -> must be skipped in strict mode
	noReceiptApp := filepath.Join(appsRoot, "UUID-NORECEIPT", "NoReceipt.app")
	writeTestFile(t, filepath.Join(noReceiptApp, "Info.plist"),
		`<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.noreceipt</string><key>CFBundleExecutable</string><string>NoReceipt</string></dict></plist>`)
	writeTestFile(t, filepath.Join(noReceiptApp, "NoReceipt"), "macho-enc")
	writeTestFile(t, filepath.Join(noReceiptApp, "SC_Info", "NoReceipt.sinf"), "sinf")

	runner := &containerSyncRunner{
		inspectMap: map[string]string{
			"ValidApp.app/ValidApp": "fat=0 slices=1\nslice[0] cpu=0x100000c sub=0x0 cryptid=1\n",
		},
	}
	mf := FileManifest{Path: filepath.Join(tmp, "manifest.json")}
	reg := &CLIRegistrar{Executable: "/usr/libexec/fpdec_y700", DevicePath: "/dev/elden_fp", Runner: runner}
	m, err := NewManager(reg, mf)
	if err != nil {
		t.Fatalf("NewManager: %v", err)
	}

	res, err := SyncAppContainer(context.Background(), m, ContainerSyncOptions{
		AppsRoot:       "/private/var/containers/Bundle/Application",
		LocalAppsRoot:  appsRoot,
		CredentialPath: "/private/var/root/fp.cred",
		Executable:     "/usr/libexec/fpdec_y700",
		Runner:         runner,
		StatFunc: func(localPath string) (uint32, uint64, error) {
			return 7, uint64(len(localPath)), nil
		},
		StrictNoRisk: true,
	})
	if err != nil {
		t.Fatalf("SyncAppContainer strict: %v", err)
	}
	if res.ScannedBundles != 3 || res.EncryptedBundles != 1 || res.Added != 1 || res.SkippedPolicy != 2 {
		t.Fatalf("unexpected strict result: %+v", res)
	}
	if runner.registered != 1 {
		t.Fatalf("expected 1 register call for valid bundle only, got %d", runner.registered)
	}
}

func TestSyncAppContainerStrictNoRiskDataContainerReceipt(t *testing.T) {
	tmp := t.TempDir()
	appsRoot := filepath.Join(tmp, "Bundle", "Application")
	dataRoot := filepath.Join(tmp, "Data", "Application")
	writeTestFile := func(t *testing.T, p, body string) {
		t.Helper()
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatalf("mkdir %s: %v", p, err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatalf("write %s: %v", p, err)
		}
	}

	// 1) Encrypted bundle whose receipt lives in the matching iOS Data container
	matchedApp := filepath.Join(appsRoot, "UUID-BUNDLE-1", "DataReceiptApp.app")
	writeTestFile(t, filepath.Join(matchedApp, "Info.plist"),
		`<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.datareceipt</string><key>CFBundleExecutable</string><string>DataReceiptApp</string></dict></plist>`)
	writeTestFile(t, filepath.Join(matchedApp, "DataReceiptApp"), "macho-enc")
	writeTestFile(t, filepath.Join(matchedApp, "SC_Info", "DataReceiptApp.sinf"), "sinf")
	writeTestFile(t, filepath.Join(matchedApp, "SC_Info", "DataReceiptApp.supf"), "supf")

	matchedData := filepath.Join(dataRoot, "UUID-DATA-1")
	writeTestFile(t, filepath.Join(matchedData, ".com.apple.mobile_container_manager.metadata.plist"),
		`<?xml version="1.0"?><plist version="1.0"><dict><key>MCMMetadataIdentifier</key><string>com.example.datareceipt</string></dict></plist>`)
	writeTestFile(t, filepath.Join(matchedData, "StoreKit", "receipt"), "pkcs7-data-receipt")

	// 2) Encrypted bundle whose bundle ID does NOT match any Data container receipt
	unmatchedApp := filepath.Join(appsRoot, "UUID-BUNDLE-2", "NoMatchApp.app")
	writeTestFile(t, filepath.Join(unmatchedApp, "Info.plist"),
		`<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.nomatch</string><key>CFBundleExecutable</string><string>NoMatchApp</string></dict></plist>`)
	writeTestFile(t, filepath.Join(unmatchedApp, "NoMatchApp"), "macho-enc")
	writeTestFile(t, filepath.Join(unmatchedApp, "SC_Info", "NoMatchApp.sinf"), "sinf")

	runner := &containerSyncRunner{
		inspectMap: map[string]string{
			"DataReceiptApp.app/DataReceiptApp": "fat=0 slices=1\nslice[0] cpu=0x100000c sub=0x0 cryptid=1\n",
		},
	}
	mf := FileManifest{Path: filepath.Join(tmp, "manifest.json")}
	reg := &CLIRegistrar{Executable: "/usr/libexec/fpdec_y700", DevicePath: "/dev/elden_fp", Runner: runner}
	m, err := NewManager(reg, mf)
	if err != nil {
		t.Fatalf("NewManager: %v", err)
	}

	res, err := SyncAppContainer(context.Background(), m, ContainerSyncOptions{
		AppsRoot:           "/private/var/containers/Bundle/Application",
		LocalAppsRoot:      appsRoot,
		DataContainersRoot: dataRoot,
		CredentialPath:     "/private/var/root/fp.cred",
		Executable:         "/usr/libexec/fpdec_y700",
		Runner:             runner,
		StatFunc: func(localPath string) (uint32, uint64, error) {
			return 9, uint64(len(localPath)), nil
		},
		StrictNoRisk: true,
	})
	if err != nil {
		t.Fatalf("SyncAppContainer data-container receipt: %v", err)
	}
	if res.ScannedBundles != 2 || res.EncryptedBundles != 1 || res.Added != 1 || res.SkippedPolicy != 1 {
		t.Fatalf("unexpected result: %+v", res)
	}
	if runner.registered != 1 {
		t.Fatalf("expected 1 register call, got %d", runner.registered)
	}
}
