// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"

	fp "github.com/londek/ipadecrypt/elden-fairplayd"
)

func usage(w io.Writer) {
	fmt.Fprintln(w, "elden-fairplayd (host/Gate-4 prototype; no polling)")
	fmt.Fprintln(w, "  rebuild     --manifest PATH [--cred-dir DIR] [--fpdec PATH] [--dev PATH]")
	fmt.Fprintln(w, "  install     --manifest PATH --record PATH [--cred-dir DIR] [--fpdec PATH] [--dev PATH]")
	fmt.Fprintln(w, "  install-app --manifest PATH --app PATH --cred PATH [--cred-dir DIR] --gen N [--id BUNDLE_ID] [--fpdec PATH] [--dev PATH]")
	fmt.Fprintln(w, "  scan        --app PATH --cred PATH --gen N [--id BUNDLE_ID] [--fpdec PATH]")
	fmt.Fprintln(w, "  sync-apps   --manifest PATH --apps-root PATH --cred PATH [--cred-dir DIR] [--strict-no-risk] [--fpdec PATH] [--dev PATH]")
	fmt.Fprintln(w, "  serve       --manifest PATH --apps-root PATH --cred PATH [--cred-dir DIR] [--listen :17777] [--appregd PATH] [--strict-no-risk] [--fpdec PATH] [--dev PATH]")
	fmt.Fprintln(w, "  uninstall   --manifest PATH --id BUNDLE_ID [--fpdec PATH] [--dev PATH]")
}

func newFlags(name string, stderr io.Writer) (*flag.FlagSet, *string, *string, *string) {
	fs := flag.NewFlagSet(name, flag.ContinueOnError)
	fs.SetOutput(stderr)
	manifest := fs.String("manifest", "", "managed-app JSON manifest path")
	fpdec := fs.String("fpdec", "fpdec_y700", "fpdec_y700 executable")
	dev := fs.String("dev", "/dev/elden_fp", "elden_fp character device")
	return fs, manifest, fpdec, dev
}

func printStatuses(w io.Writer, statuses []fp.Status) {
	for _, s := range statuses {
		if s.LastError != nil {
			fmt.Fprintf(w, "%s gen=%d registered=%t error=%q\n", s.ID, s.Generation, s.Registered, s.LastError.Error())
		} else {
			fmt.Fprintf(w, "%s gen=%d registered=%t\n", s.ID, s.Generation, s.Registered)
		}
	}
}

func consoleLine(s string) {
	f, err := os.OpenFile("/dev/console", os.O_WRONLY, 0)
	if err != nil {
		return
	}
	defer f.Close()
	_, _ = io.WriteString(f, s)
}

func run(ctx context.Context, args []string, stdout, stderr io.Writer, runner fp.Runner) int {
	if len(args) == 0 {
		usage(stderr)
		return 2
	}
	name := args[0]
	fs, manifest, fpdec, dev := newFlags(name, stderr)
	var recordPath, id, appPath, credPath, credDir, appsRoot, dataRoot, listenAddr, appregdPath string
	fs.StringVar(&credDir, "cred-dir", "", "optional multi-account FairPlay credential directory")
	var gen uint64
	var strictNoRisk bool
	if name == "install" {
		fs.StringVar(&recordPath, "record", "", "bundle JSON record path")
	}
	if name == "install-app" || name == "scan" {
		fs.StringVar(&appPath, "app", "", ".app bundle directory path")
		fs.StringVar(&credPath, "cred", "", "private FairPlay credential file path")
		fs.Uint64Var(&gen, "gen", 1, "bundle generation (nonzero)")
	}
	if name == "sync-apps" || name == "serve" {
		fs.StringVar(&appsRoot, "apps-root", "/private/var/containers/Bundle/Application", "iOS application container root")
		fs.StringVar(&dataRoot, "data-root", "/private/var/mobile/Containers/Data/Application", "iOS Data containers root for StoreKit/receipt lookup")
		fs.StringVar(&credPath, "cred", "", "private FairPlay credential file path")
		fs.BoolVar(&strictNoRisk, "strict-no-risk", false, "enforce NR-1/NR-5 App Store receipt & no embedded.mobileprovision guard")
	}
	if name == "serve" {
		fs.StringVar(&listenAddr, "listen", ":17777", "LAN HTTP listen address")
		fs.StringVar(&appregdPath, "appregd", "/usr/libexec/elden-appregd", "elden-appregd executable path")
	}
	if name == "uninstall" || name == "install-app" || name == "scan" {
		fs.StringVar(&id, "id", "", "bundle ID")
	}
	if err := fs.Parse(args[1:]); err != nil {
		return 2
	}
	if name != "scan" && *manifest == "" {
		fmt.Fprintln(stderr, "error: --manifest is required")
		return 2
	}
	if name == "install" && recordPath == "" {
		fmt.Fprintln(stderr, "error: --record is required")
		return 2
	}
	if name == "uninstall" && strings.TrimSpace(id) == "" {
		fmt.Fprintln(stderr, "error: --id is required")
		return 2
	}
	if (name == "install-app" || name == "scan") && (appPath == "" || credPath == "" || gen == 0) {
		fmt.Fprintln(stderr, "error: --app, --cred, and nonzero --gen are required")
		return 2
	}
	if (name == "sync-apps" || name == "serve") && (appsRoot == "" || credPath == "") {
		fmt.Fprintln(stderr, "error: --apps-root and --cred are required")
		return 2
	}
	if fs.NArg() != 0 {
		fmt.Fprintf(stderr, "error: unexpected arguments: %v\n", fs.Args())
		return 2
	}
	if name != "rebuild" && name != "install" && name != "install-app" && name != "scan" && name != "sync-apps" && name != "serve" && name != "uninstall" {
		fmt.Fprintf(stderr, "error: unknown command %q\n", name)
		usage(stderr)
		return 2
	}

	var r fp.Runner = runner
	if r == nil {
		r = fp.ExecRunner{}
	}
	if name == "scan" {
		b, scanErr := fp.ScanAppBundle(ctx, fp.ScanOptions{
			AppPath:        appPath,
			BundleID:       id,
			Generation:     gen,
			CredentialPath: credPath,
			Executable:     *fpdec,
			Runner:         r,
		})
		if scanErr != nil {
			fmt.Fprintf(stderr, "error: %v\n", scanErr)
			return 1
		}
		enc := json.NewEncoder(stdout)
		enc.SetIndent("", "  ")
		if encErr := enc.Encode(b); encErr != nil {
			fmt.Fprintf(stderr, "error: %v\n", encErr)
			return 1
		}
		return 0
	}

	mf := fp.FileManifest{Path: *manifest}
	reg := &fp.CLIRegistrar{Executable: *fpdec, DevicePath: *dev, CredentialDir: credDir, Runner: r}
	m, err := fp.NewManager(reg, mf)
	if err != nil {
		fmt.Fprintf(stderr, "error: %v\n", err)
		return 1
	}

	if name == "install" || name == "install-app" || name == "uninstall" {
		// One-shot CLI hydration: a long-running daemon runs Rebuild once at
		// startup, then receives install/uninstall events on the same Manager.
		err = m.Rebuild(ctx)
	}
	if err == nil {
		switch name {
		case "rebuild":
			err = m.Rebuild(ctx)
		case "install":
			const maxRecordBytes = 1 << 20
			rf, openErr := os.Open(recordPath)
			if openErr != nil {
				err = fmt.Errorf("read record: %w", openErr)
				break
			}
			data, readErr := io.ReadAll(io.LimitReader(rf, maxRecordBytes+1))
			_ = rf.Close()
			if readErr != nil {
				err = fmt.Errorf("read record: %w", readErr)
				break
			}
			if len(data) > maxRecordBytes {
				err = errors.New("record exceeds 1 MiB limit")
				break
			}
			var b fp.Bundle
			if decErr := json.Unmarshal(data, &b); decErr != nil {
				err = fmt.Errorf("decode record: %w", decErr)
				break
			}
			err = m.InstallOrUpdate(ctx, b)
		case "install-app":
			b, scanErr := fp.ScanAppBundle(ctx, fp.ScanOptions{
				AppPath:        appPath,
				BundleID:       id,
				Generation:     gen,
				CredentialPath: credPath,
				Executable:     *fpdec,
				Runner:         r,
			})
			if scanErr != nil {
				err = scanErr
				break
			}
			err = m.InstallOrUpdate(ctx, b)
		case "sync-apps":
			var syncRes fp.ContainerSyncResult
			syncRes, err = fp.SyncAppContainer(ctx, m, fp.ContainerSyncOptions{
				AppsRoot:           appsRoot,
				DataContainersRoot: dataRoot,
				CredentialPath:     credPath,
				Executable:         *fpdec,
				Runner:             r,
				StrictNoRisk:       strictNoRisk,
			})
			fmt.Fprintf(stdout, "sync scanned=%d encrypted=%d added=%d updated=%d removed=%d unchanged=%d skipped_policy=%d\n",
				syncRes.ScannedBundles, syncRes.EncryptedBundles, syncRes.Added, syncRes.Updated, syncRes.Removed, syncRes.Unchanged, syncRes.SkippedPolicy)
			if err == nil {
				consoleLine(fmt.Sprintf("ELDEN_FAIRPLAYD_SYNC_APPS ok scanned=%d encrypted=%d added=%d updated=%d removed=%d unchanged=%d skipped_policy=%d\n",
					syncRes.ScannedBundles, syncRes.EncryptedBundles, syncRes.Added, syncRes.Updated, syncRes.Removed, syncRes.Unchanged, syncRes.SkippedPolicy))
			}
		case "serve":
			srv := fp.NewLANServer(m, fp.LANServerOptions{
				ListenAddr:         listenAddr,
				AppsRoot:           appsRoot,
				DataContainersRoot: dataRoot,
				CredentialPath:     credPath,
				AppRegdPath:        appregdPath,
				Executable:         *fpdec,
				Runner:             r,
				StrictNoRisk:       strictNoRisk,
				LogFunc:            consoleLine,
			})
			if err = srv.Serve(ctx); err != nil {
				consoleLine(fmt.Sprintf("ELDEN_FAIRPLAYD_SERVE err=%q\n", err.Error()))
				fmt.Fprintf(stderr, "error: %v\n", err)
				return 1
			}
			return 0
		case "uninstall":
			err = m.Uninstall(ctx, id)
		}
	}
	statuses := m.Statuses()
	printStatuses(stdout, statuses)
	regOK := 0
	for _, s := range statuses {
		if s.Registered {
			regOK++
		}
	}
	if err != nil {
		consoleLine(fmt.Sprintf("ELDEN_FAIRPLAYD_%s err=%q bundles=%d registered=%d\n", strings.ToUpper(name), err.Error(), len(statuses), regOK))
	} else {
		consoleLine(fmt.Sprintf("ELDEN_FAIRPLAYD_%s ok bundles=%d registered=%d\n", strings.ToUpper(name), len(statuses), regOK))
	}
	if err != nil {
		fmt.Fprintf(stderr, "error: %v\n", err)
		return 1
	}
	return 0
}

func main() {
	os.Exit(run(context.Background(), os.Args[1:], os.Stdout, os.Stderr, nil))
}
