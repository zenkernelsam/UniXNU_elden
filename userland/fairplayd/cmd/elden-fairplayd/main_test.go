// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	fp "github.com/londek/ipadecrypt/elden-fairplayd"
)

type fakeRunner struct {
	fn func(args []string) (string, string, error)
}

func (f fakeRunner) Run(_ context.Context, _ string, args ...string) (string, string, error) {
	return f.fn(args)
}

func bundle() fp.Bundle {
	return fp.Bundle{
		ID:         "com.example.a",
		AppPath:    "/Applications/com.example.a.app",
		Generation: 1,
		Artifacts: []fp.Artifact{{
			BinaryPath:     "/Applications/com.example.a.app/com.example.a",
			SINFPath:       "/private/var/mobile/EldenFP/com.example.a/sinf",
			SUPFPath:       "/private/var/mobile/EldenFP/com.example.a/supf",
			CredentialPath: "/private/var/mobile/EldenFP/com.example.a/cred",
			Slices:         []fp.SliceKey{{Device: 0x01000004, Inode: 42, CPUType: 0x0100000c}},
		}},
	}
}

func writeRecord(t *testing.T, dir string) string {
	t.Helper()
	path := filepath.Join(dir, "record.json")
	data, err := json.Marshal(bundle())
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func okRunner() fakeRunner {
	return fakeRunner{fn: func(args []string) (string, string, error) {
		switch args[0] {
		case "register":
			return "registered\n", "", nil
		case "unregister":
			return "unregistered\n", "", nil
		default:
			return "", "", errors.New("unexpected command")
		}
	}}
}

func TestLifecycleInstallRebuildUninstall(t *testing.T) {
	dir := t.TempDir()
	manifest := filepath.Join(dir, "fairplayd", "manifest.json")
	record := writeRecord(t, dir)
	var stdout, stderr bytes.Buffer
	code := run(context.Background(), []string{"install", "--manifest", manifest, "--record", record}, &stdout, &stderr, okRunner())
	if code != 0 {
		t.Fatalf("install code=%d stderr=%s", code, stderr.String())
	}
	if !strings.Contains(stdout.String(), "com.example.a gen=1 registered=true") {
		t.Fatalf("install stdout=%q", stdout.String())
	}
	stdout.Reset()
	stderr.Reset()
	code = run(context.Background(), []string{"rebuild", "--manifest", manifest}, &stdout, &stderr, okRunner())
	if code != 0 || !strings.Contains(stdout.String(), "com.example.a gen=1 registered=true") {
		t.Fatalf("rebuild code=%d stdout=%q stderr=%q", code, stdout.String(), stderr.String())
	}
	stdout.Reset()
	stderr.Reset()
	code = run(context.Background(), []string{"uninstall", "--manifest", manifest, "--id", "com.example.a"}, &stdout, &stderr, okRunner())
	if code != 0 {
		t.Fatalf("uninstall code=%d stderr=%s", code, stderr.String())
	}
	got, err := (fp.FileManifest{Path: manifest}).Load(context.Background())
	if err != nil || len(got) != 0 {
		t.Fatalf("manifest after uninstall=%+v err=%v", got, err)
	}
}

func TestUninstallIdempotentAfterRegistryLoss(t *testing.T) {
	dir := t.TempDir()
	manifest := filepath.Join(dir, "manifest.json")
	record := writeRecord(t, dir)
	var stdout, stderr bytes.Buffer
	if code := run(context.Background(), []string{"install", "--manifest", manifest, "--record", record}, &stdout, &stderr, okRunner()); code != 0 {
		t.Fatalf("install failed: %d %s", code, stderr.String())
	}
	runner := fakeRunner{fn: func(args []string) (string, string, error) {
		if args[0] == "register" {
			return "registered\n", "", nil
		}
		return "", "error: not_registered\n", errors.New("exit status 1")
	}}
	stdout.Reset()
	stderr.Reset()
	if code := run(context.Background(), []string{"uninstall", "--manifest", manifest, "--id", "com.example.a"}, &stdout, &stderr, runner); code != 0 {
		t.Fatalf("uninstall code=%d stderr=%s", code, stderr.String())
	}
	got, err := (fp.FileManifest{Path: manifest}).Load(context.Background())
	if err != nil || len(got) != 0 {
		t.Fatalf("manifest after idempotent uninstall=%+v err=%v", got, err)
	}
}

func TestInstallRegisterFailureFailsClosed(t *testing.T) {
	dir := t.TempDir()
	manifest := filepath.Join(dir, "manifest.json")
	record := writeRecord(t, dir)
	runner := fakeRunner{fn: func(args []string) (string, string, error) {
		return "", "error: ioctl_failed", errors.New("exit status 1")
	}}
	var stdout, stderr bytes.Buffer
	code := run(context.Background(), []string{"install", "--manifest", manifest, "--record", record}, &stdout, &stderr, runner)
	if code != 1 || !strings.Contains(stderr.String(), "error:") {
		t.Fatalf("code=%d stdout=%q stderr=%q", code, stdout.String(), stderr.String())
	}
	got, err := (fp.FileManifest{Path: manifest}).Load(context.Background())
	if err != nil || len(got) != 0 {
		t.Fatalf("manifest changed after failed install: %+v err=%v", got, err)
	}
}

func TestUsageErrors(t *testing.T) {
	cases := [][]string{
		{},
		{"unknown"},
		{"rebuild"},
		{"install", "--manifest", "x"},
		{"uninstall", "--manifest", "x"},
		{"rebuild", "--manifest", "x", "extra"},
	}
	for _, args := range cases {
		var stdout, stderr bytes.Buffer
		if code := run(context.Background(), args, &stdout, &stderr, okRunner()); code != 2 {
			t.Errorf("args=%v code=%d stderr=%q", args, code, stderr.String())
		}
	}
}
