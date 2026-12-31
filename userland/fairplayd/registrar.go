// SPDX-License-Identifier: MIT
package fairplayd

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os/exec"
	"strings"
)

// Runner executes one fpdec_y700 command and returns captured stdout/stderr.
// Credential contents are read by fpdec_y700 itself; they never appear on the
// command line or in this package's manifests.
type Runner interface {
	Run(ctx context.Context, executable string, args ...string) (stdout string, stderr string, err error)
}

type ExecRunner struct{}

func (ExecRunner) Run(ctx context.Context, executable string, args ...string) (string, string, error) {
	cmd := exec.CommandContext(ctx, executable, args...)
	var out, errb bytes.Buffer
	cmd.Stdout = &out
	cmd.Stderr = &errb
	err := cmd.Run()
	return out.String(), errb.String(), err
}

// CLIRegistrar adapts Manager's Registrar interface to the fpdec_y700 CLI.
type CLIRegistrar struct {
	Executable    string
	DevicePath    string
	CredentialDir string
	Runner        Runner
}

func (r *CLIRegistrar) executable() string {
	if r.Executable != "" {
		return r.Executable
	}
	return "fpdec_y700"
}

func (r *CLIRegistrar) devicePath() string {
	if r.DevicePath != "" {
		return r.DevicePath
	}
	return "/dev/elden_fp"
}

func (r *CLIRegistrar) runner() Runner {
	if r.Runner != nil {
		return r.Runner
	}
	return ExecRunner{}
}

func briefStderr(stderr string) string {
	s := strings.TrimSpace(stderr)
	const max = 240
	if len(s) > max {
		s = s[:max] + "..."
	}
	return s
}

func (r *CLIRegistrar) registerArtifact(ctx context.Context, a Artifact) error {
	args := []string{
		"register", a.BinaryPath, a.SINFPath, a.SUPFPath, a.CredentialPath,
	}
	if r.CredentialDir != "" {
		args = append(args, "--cred-dir", r.CredentialDir)
	}
	args = append(args, "--replace", "--dev", r.devicePath())
	stdout, stderr, err := r.runner().Run(ctx, r.executable(), args...)
	if err != nil {
		return fmt.Errorf("fpdec register %s: %w (stderr %q)", a.BinaryPath, err, briefStderr(stderr))
	}
	if got := strings.TrimSpace(stdout); got != "registered" {
		return fmt.Errorf("fpdec register %s: unexpected stdout %q", a.BinaryPath, got)
	}
	return nil
}

func unregisterArgs(a SliceKey, devicePath string) []string {
	return []string{
		"unregister",
		fmt.Sprintf("0x%x", a.Device),
		fmt.Sprintf("0x%x", a.Inode),
		fmt.Sprintf("0x%x", a.CPUType),
		fmt.Sprintf("0x%x", a.CPUSubtype),
		"--dev", devicePath,
	}
}

func isNotRegistered(stderr string) bool {
	return strings.Contains(strings.TrimSpace(stderr), "error: not_registered")
}

func (r *CLIRegistrar) unregisterArtifact(ctx context.Context, a Artifact) error {
	missing := 0
	total := len(a.Slices)
	for i := len(a.Slices) - 1; i >= 0; i-- {
		args := unregisterArgs(a.Slices[i], r.devicePath())
		stdout, stderr, err := r.runner().Run(ctx, r.executable(), args...)
		if err != nil {
			if isNotRegistered(stderr) {
				missing++
				continue
			}
			return fmt.Errorf("fpdec unregister %s slice %d: %w (stderr %q)", a.BinaryPath, i, err, briefStderr(stderr))
		}
		if got := strings.TrimSpace(stdout); got != "unregistered" {
			return fmt.Errorf("fpdec unregister %s slice %d: unexpected stdout %q", a.BinaryPath, i, got)
		}
	}
	if total > 0 && missing == total {
		return ErrNotRegistered
	}
	return nil
}

// Register registers every artifact of a bundle with --replace. If an artifact
// fails, artifacts already registered in this call are removed in reverse order.
func (r *CLIRegistrar) Register(ctx context.Context, b Bundle) error {
	if ctx == nil {
		return errors.New("context is nil")
	}
	if err := ValidateBundle(b); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	var done []Artifact
	for _, a := range b.Artifacts {
		if err := r.registerArtifact(ctx, a); err != nil {
			var rollbackErrs []error
			for i := len(done) - 1; i >= 0; i-- {
				if rbErr := r.unregisterArtifact(ctx, done[i]); rbErr != nil && !errors.Is(rbErr, ErrNotRegistered) {
					rollbackErrs = append(rollbackErrs, rbErr)
				}
			}
			return errors.Join(err, errors.Join(rollbackErrs...))
		}
		done = append(done, a)
	}
	return nil
}

// Unregister removes all slices of every artifact in reverse order. If every
// slice reports not_registered it returns ErrNotRegistered; a mix of removed
// and already-missing slices is a successful removal.
func (r *CLIRegistrar) Unregister(ctx context.Context, b Bundle) error {
	if ctx == nil {
		return errors.New("context is nil")
	}
	if err := ValidateBundle(b); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	total := 0
	missing := 0
	var firstErr error
	for i := len(b.Artifacts) - 1; i >= 0; i-- {
		a := b.Artifacts[i]
		total += len(a.Slices)
		err := r.unregisterArtifact(ctx, a)
		if err == nil {
			continue
		}
		if errors.Is(err, ErrNotRegistered) {
			missing += len(a.Slices)
			continue
		}
		if firstErr == nil {
			firstErr = err
		}
	}
	if firstErr != nil {
		return firstErr
	}
	if total > 0 && missing == total {
		return ErrNotRegistered
	}
	return nil
}
