// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"errors"
	"reflect"
	"strings"
	"testing"
)

type recordedCall struct {
	executable string
	args       []string
}

type scriptedRunner struct {
	calls []recordedCall
	fn    func(call int, executable string, args []string) (string, string, error)
}

func (s *scriptedRunner) Run(_ context.Context, executable string, args ...string) (string, string, error) {
	s.calls = append(s.calls, recordedCall{executable: executable, args: append([]string(nil), args...)})
	return s.fn(len(s.calls)-1, executable, args)
}

func failRunner(err error) (string, string, error) { return "", "error: ioctl_failed", err }

func TestCLIRegistrarRegisterArgsAndSuccess(t *testing.T) {
	runner := &scriptedRunner{fn: func(int, string, []string) (string, string, error) {
		return "registered\n", "", nil
	}}
	reg := &CLIRegistrar{Executable: "/fake/fpdec_y700", DevicePath: "/dev/test_fp", Runner: runner}
	b := testBundle("com.example.a", 1)
	if err := reg.Register(context.Background(), b); err != nil {
		t.Fatalf("Register: %v", err)
	}
	if len(runner.calls) != 1 {
		t.Fatalf("calls = %d", len(runner.calls))
	}
	call := runner.calls[0]
	if call.executable != "/fake/fpdec_y700" {
		t.Fatalf("executable = %q", call.executable)
	}
	want := []string{
		"register", b.Artifacts[0].BinaryPath, b.Artifacts[0].SINFPath,
		b.Artifacts[0].SUPFPath, b.Artifacts[0].CredentialPath,
		"--replace", "--dev", "/dev/test_fp",
	}
	if !reflect.DeepEqual(call.args, want) {
		t.Fatalf("args = %v, want %v", call.args, want)
	}
}

func TestCLIRegistrarRegisterSecondFailureRollsBackFirst(t *testing.T) {
	b := testBundle("com.example.a", 1)
	second := b.Artifacts[0]
	second.BinaryPath = "/Applications/com.example.a.app/helper"
	second.Slices = []SliceKey{{Device: 0x01000004, Inode: 99, CPUType: 0x0100000c}}
	b.Artifacts = append(b.Artifacts, second)
	boom := errors.New("exit status 1")
	runner := &scriptedRunner{fn: func(_ int, _ string, args []string) (string, string, error) {
		switch {
		case args[0] == "register" && args[1] == second.BinaryPath:
			return "", "error: ioctl_failed", boom
		case args[0] == "register":
			return "registered\n", "", nil
		case args[0] == "unregister":
			return "unregistered\n", "", nil
		default:
			return "", "", errors.New("unexpected command")
		}
	}}
	reg := &CLIRegistrar{DevicePath: "/dev/test_fp", Runner: runner}
	err := reg.Register(context.Background(), b)
	if !errors.Is(err, boom) {
		t.Fatalf("Register error = %v", err)
	}
	if len(runner.calls) != 3 {
		t.Fatalf("calls = %d: %+v", len(runner.calls), runner.calls)
	}
	rb := runner.calls[2]
	if rb.args[0] != "unregister" || rb.args[2] != "0x2a" {
		t.Fatalf("rollback call = %v", rb.args)
	}
	for _, a := range rb.args {
		if a == b.Artifacts[0].CredentialPath {
			t.Fatal("credential path leaked into unregister args")
		}
	}
}

func TestCLIRegistrarRegisterUnexpectedStdout(t *testing.T) {
	runner := &scriptedRunner{fn: func(int, string, []string) (string, string, error) {
		return "dry-run-ok\n", "", nil
	}}
	reg := &CLIRegistrar{Runner: runner}
	if err := reg.Register(context.Background(), testBundle("com.example.a", 1)); err == nil {
		t.Fatal("unexpected stdout accepted as registered")
	}
}

func TestCLIRegistrarUnregisterReverseSliceArgs(t *testing.T) {
	b := testBundle("com.example.a", 1)
	b.Artifacts[0].Slices = []SliceKey{
		{Device: 0x01000004, Inode: 11, CPUType: 0x0100000c, CPUSubtype: 0},
		{Device: 0x01000004, Inode: 22, CPUType: 0x0100000c, CPUSubtype: 2},
	}
	runner := &scriptedRunner{fn: func(int, string, []string) (string, string, error) {
		return "unregistered\n", "", nil
	}}
	reg := &CLIRegistrar{Executable: "/fake/fpdec_y700", DevicePath: "/dev/test_fp", Runner: runner}
	if err := reg.Unregister(context.Background(), b); err != nil {
		t.Fatalf("Unregister: %v", err)
	}
	if len(runner.calls) != 2 {
		t.Fatalf("calls = %d", len(runner.calls))
	}
	wantFirst := []string{"unregister", "0x1000004", "0x16", "0x100000c", "0x2", "--dev", "/dev/test_fp"}
	wantSecond := []string{"unregister", "0x1000004", "0xb", "0x100000c", "0x0", "--dev", "/dev/test_fp"}
	if !reflect.DeepEqual(runner.calls[0].args, wantFirst) || !reflect.DeepEqual(runner.calls[1].args, wantSecond) {
		t.Fatalf("unregister args order = %v then %v", runner.calls[0].args, runner.calls[1].args)
	}
}

func TestCLIRegistrarUnregisterNotFoundMapping(t *testing.T) {
	runner := &scriptedRunner{fn: func(int, string, []string) (string, string, error) {
		return "", "error: not_registered\n", errors.New("exit status 1")
	}}
	reg := &CLIRegistrar{Runner: runner}
	err := reg.Unregister(context.Background(), testBundle("com.example.a", 1))
	if !errors.Is(err, ErrNotRegistered) {
		t.Fatalf("Unregister error = %v", err)
	}
}

func TestCLIRegistrarUnregisterMixedMissingSucceeds(t *testing.T) {
	b := testBundle("com.example.a", 1)
	b.Artifacts[0].Slices = []SliceKey{
		{Device: 1, Inode: 11, CPUType: 0x0100000c},
		{Device: 1, Inode: 22, CPUType: 0x0100000c},
	}
	runner := &scriptedRunner{fn: func(call int, _ string, _ []string) (string, string, error) {
		if call == 0 {
			return "unregistered\n", "", nil
		}
		return "", "error: not_registered\n", errors.New("exit status 1")
	}}
	reg := &CLIRegistrar{Runner: runner}
	if err := reg.Unregister(context.Background(), b); err != nil {
		t.Fatalf("mixed unregister error = %v", err)
	}
}

func TestCLIRegistrarUnregisterRealError(t *testing.T) {
	b := testBundle("com.example.a", 1)
	b.Artifacts[0].Slices = []SliceKey{
		{Device: 1, Inode: 11, CPUType: 0x0100000c},
		{Device: 1, Inode: 22, CPUType: 0x0100000c},
	}
	runner := &scriptedRunner{fn: func(call int, _ string, _ []string) (string, string, error) {
		if call == 0 {
			return "", "error: not_registered\n", errors.New("exit status 1")
		}
		return "", "error: ioctl_failed", errors.New("exit status 1")
	}}
	reg := &CLIRegistrar{Runner: runner}
	if err := reg.Unregister(context.Background(), b); err == nil || errors.Is(err, ErrNotRegistered) {
		t.Fatalf("real ioctl failure mapped incorrectly: %v", err)
	}
}

func TestCLIRegistrarCanceledNoCall(t *testing.T) {
	runner := &scriptedRunner{fn: func(int, string, []string) (string, string, error) {
		t.Fatal("runner called after cancel")
		return "", "", nil
	}}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	reg := &CLIRegistrar{Runner: runner}
	if err := reg.Register(ctx, testBundle("com.example.a", 1)); !errors.Is(err, context.Canceled) {
		t.Fatalf("Register canceled error = %v", err)
	}
	if err := reg.Unregister(ctx, testBundle("com.example.a", 1)); !errors.Is(err, context.Canceled) {
		t.Fatalf("Unregister canceled error = %v", err)
	}
}

func TestCLIRegistrarCredentialDirPassed(t *testing.T) {
	b := testBundle("com.example.a", 1)
	var gotArgs []string
	runner := &scriptedRunner{fn: func(_ int, _ string, args []string) (string, string, error) {
		gotArgs = append([]string(nil), args...)
		return "registered\n", "", nil
	}}
	reg := &CLIRegistrar{
		Executable:    "/usr/libexec/fpdec_y700",
		DevicePath:    "/dev/elden_fp",
		CredentialDir: "/private/var/db/elden-fp-creds",
		Runner:        runner,
	}
	if err := reg.Register(context.Background(), b); err != nil {
		t.Fatalf("Register error = %v", err)
	}
	joined := strings.Join(gotArgs, " ")
	if !strings.Contains(joined, "--cred-dir /private/var/db/elden-fp-creds") {
		t.Fatalf("expected --cred-dir in args, got: %v", gotArgs)
	}
}
