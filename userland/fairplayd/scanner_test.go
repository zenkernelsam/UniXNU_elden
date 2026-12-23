// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeFile(t *testing.T, p, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", p, err)
	}
	if err := os.WriteFile(p, []byte(content), 0o644); err != nil {
		t.Fatalf("write %s: %v", p, err)
	}
}

func TestParseInspectOutputFiltersEncryptedSlices(t *testing.T) {
	out := "fat=1 slices=2 encrypted=1\n" +
		"  slice[0]: cpu=0x100000c sub=0x0 off=16384 cryptoff=16384 cryptsize=4210688 cryptid=1\n" +
		"  slice[1]: cpu=0x1000007 sub=0x3 off=4096000 cryptoff=0 cryptsize=0 cryptid=0\n"
	slices, err := ParseInspectOutput(out)
	if err != nil {
		t.Fatalf("ParseInspectOutput: %v", err)
	}
	if len(slices) != 1 {
		t.Fatalf("expected 1 encrypted slice, got %d", len(slices))
	}
	if slices[0].CPUType != 0x100000c || slices[0].CPUSubtype != 0 || slices[0].CryptID != 1 {
		t.Fatalf("unexpected slice: %+v", slices[0])
	}
}

func TestScanAppBundleMainAndNestedFramework(t *testing.T) {
	root := t.TempDir()
	appDir := filepath.Join(root, "TestFlight.app")
	writeFile(t, filepath.Join(appDir, "Info.plist"),
		`<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.apple.TestFlight</string></dict></plist>`)
	writeFile(t, filepath.Join(appDir, "TestFlight"), "macho-main")
	writeFile(t, filepath.Join(appDir, "SC_Info", "TestFlight.sinf"), "sinf-main")
	writeFile(t, filepath.Join(appDir, "SC_Info", "TestFlight.supf"), "supf-main")

	fwDir := filepath.Join(appDir, "Frameworks", "CoreHelper.framework")
	writeFile(t, filepath.Join(fwDir, "CoreHelper"), "macho-fw")
	writeFile(t, filepath.Join(fwDir, "SC_Info", "CoreHelper.sinf"), "sinf-fw")
	writeFile(t, filepath.Join(fwDir, "SC_Info", "CoreHelper.supf"), "supf-fw")

	// Unencrypted PlugIn should be skipped cleanly.
	plugDir := filepath.Join(appDir, "PlugIns", "Widget.appex")
	writeFile(t, filepath.Join(plugDir, "Widget"), "macho-plain")
	writeFile(t, filepath.Join(plugDir, "SC_Info", "Widget.sinf"), "sinf-plain")
	writeFile(t, filepath.Join(plugDir, "SC_Info", "Widget.supf"), "supf-plain")

	outputs := []string{
		"fat=0 slices=1 encrypted=1\n  slice[0]: cpu=0x100000c sub=0x0 off=0 cryptoff=16384 cryptsize=4210688 cryptid=1\n",
		"fat=0 slices=1 encrypted=1\n  slice[0]: cpu=0x100000c sub=0x2 off=0 cryptoff=16384 cryptsize=65536 cryptid=1\n",
		"fat=0 slices=1 encrypted=0\n  slice[0]: cpu=0x100000c sub=0x0 off=0 cryptoff=0 cryptsize=0 cryptid=0\n",
	}
	idx := 0
	runner := scanTestRunner(func(ctx context.Context, exe string, args ...string) (string, string, error) {
		if idx >= len(outputs) {
			t.Fatalf("unexpected extra runner call: %s %v", exe, args)
		}
		out := outputs[idx]
		idx++
		return out, "", nil
	})
	var inoSeq uint64 = 100
	b, err := ScanAppBundle(context.Background(), ScanOptions{
		AppPath:        "/private/var/containers/Bundle/Application/UUID/TestFlight.app",
		LocalRoot:      appDir,
		Generation:     3,
		CredentialPath: "/private/var/mobile/EldenFP/creds/burner.cred",
		Executable:     "/usr/libexec/fpdec_y700",
		Runner:         runner,
		StatFunc: func(string) (uint32, uint64, error) {
			inoSeq++
			return 7, inoSeq, nil
		},
	})
	if err != nil {
		t.Fatalf("ScanAppBundle: %v", err)
	}
	if b.ID != "com.apple.TestFlight" || b.Generation != 3 {
		t.Fatalf("unexpected bundle header: %+v", b)
	}
	if len(b.Artifacts) != 2 {
		t.Fatalf("expected 2 encrypted artifacts, got %d", len(b.Artifacts))
	}
	if b.Artifacts[0].BinaryPath != "/private/var/containers/Bundle/Application/UUID/TestFlight.app/TestFlight" {
		t.Fatalf("unexpected main binary path: %s", b.Artifacts[0].BinaryPath)
	}
	if b.Artifacts[1].BinaryPath != "/private/var/containers/Bundle/Application/UUID/TestFlight.app/Frameworks/CoreHelper.framework/CoreHelper" {
		t.Fatalf("unexpected fw binary path: %s", b.Artifacts[1].BinaryPath)
	}
	if b.Artifacts[1].Slices[0].CPUSubtype != 2 || b.Artifacts[1].Slices[0].Device != 7 || b.Artifacts[1].Slices[0].Inode != 102 {
		t.Fatalf("unexpected fw slice key: %+v", b.Artifacts[1].Slices[0])
	}
}

func TestScanAppBundleRejectsBinaryPlistWithoutExplicitID(t *testing.T) {
	root := t.TempDir()
	appDir := filepath.Join(root, "Bin.app")
	writeFile(t, filepath.Join(appDir, "Info.plist"), "bplist00binary")
	writeFile(t, filepath.Join(appDir, "Bin"), "x")
	writeFile(t, filepath.Join(appDir, "SC_Info", "Bin.sinf"), "x")
	writeFile(t, filepath.Join(appDir, "SC_Info", "Bin.supf"), "x")

	_, err := ScanAppBundle(context.Background(), ScanOptions{
		AppPath:        "/Applications/Bin.app",
		LocalRoot:      appDir,
		Generation:     1,
		CredentialPath: "/private/var/mobile/EldenFP/creds/c.cred",
	})
	if err == nil || !strings.Contains(err.Error(), "binary Info.plist") {
		t.Fatalf("expected binary Info.plist error, got %v", err)
	}
}

type scanTestRunner func(ctx context.Context, exe string, args ...string) (string, string, error)

func (f scanTestRunner) Run(ctx context.Context, exe string, args ...string) (string, string, error) {
	return f(ctx, exe, args...)
}
