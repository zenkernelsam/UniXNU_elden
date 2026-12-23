// SPDX-License-Identifier: MIT
package fairplayd

import (
	"context"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// ScanOptions configures automatic discovery of encrypted FairPlay Mach-O
// artifacts inside an iOS .app bundle. Credential bytes are never read.
type ScanOptions struct {
	// AppPath is the POSIX path recorded in the resulting Bundle manifest.
	// When LocalRoot is empty, AppPath is also used as the filesystem directory
	// to scan (standard on-device iOS mode).
	AppPath string
	// LocalRoot optionally overrides the host filesystem directory to scan
	// while still emitting POSIX AppPath-based paths in the resulting Bundle.
	LocalRoot string
	// BundleID optionally overrides CFBundleIdentifier from Info.plist.
	BundleID string
	// Generation is the nonzero bundle generation recorded in the manifest.
	Generation uint64
	// CredentialPath is the POSIX path to the private credential file.
	CredentialPath string
	// Executable is the fpdec_y700 binary path (default "fpdec_y700").
	Executable string
	// Runner executes fpdec_y700 inspect (default ExecRunner{}).
	Runner Runner
	// StatFunc resolves (dev, ino) for a binary path (default OS unix stat).
	StatFunc func(localPath string) (dev uint32, ino uint64, err error)
}

type inspectSlice struct {
	CPUType    uint32
	CPUSubtype uint32
	CryptID    uint32
}

// ParseInspectOutput parses the stdout of `fpdec_y700 inspect <macho>` and
// returns only slices with cryptid != 0.
func ParseInspectOutput(stdout string) ([]inspectSlice, error) {
	var slices []inspectSlice
	sawHeader := false
	for _, rawLine := range strings.Split(stdout, "\n") {
		line := strings.TrimSpace(rawLine)
		if line == "" {
			continue
		}
		if strings.HasPrefix(line, "fat=") {
			sawHeader = true
			continue
		}
		if !strings.HasPrefix(line, "slice[") {
			continue
		}
		var s inspectSlice
		var gotCPU, gotSub, gotCrypt bool
		for _, tok := range strings.Fields(line) {
			k, v, ok := strings.Cut(tok, "=")
			if !ok {
				continue
			}
			switch k {
			case "cpu":
				u, err := strconv.ParseUint(v, 0, 32)
				if err != nil {
					return nil, fmt.Errorf("parse inspect cpu %q: %w", v, err)
				}
				s.CPUType = uint32(u)
				gotCPU = true
			case "sub":
				u, err := strconv.ParseUint(v, 0, 32)
				if err != nil {
					return nil, fmt.Errorf("parse inspect sub %q: %w", v, err)
				}
				s.CPUSubtype = uint32(u)
				gotSub = true
			case "cryptid":
				u, err := strconv.ParseUint(v, 0, 32)
				if err != nil {
					return nil, fmt.Errorf("parse inspect cryptid %q: %w", v, err)
				}
				s.CryptID = uint32(u)
				gotCrypt = true
			}
		}
		if !gotCPU || !gotSub || !gotCrypt {
			return nil, fmt.Errorf("malformed inspect slice line: %q", line)
		}
		if s.CryptID != 0 {
			slices = append(slices, s)
		}
	}
	if !sawHeader {
		return nil, errors.New("unexpected fpdec inspect output: missing fat= header")
	}
	return slices, nil
}

// parseXMLPlistBundleID extracts CFBundleIdentifier from an XML Info.plist.
func parseXMLPlistBundleID(plistPath string) (string, error) {
	const maxPlistBytes = 1 << 20
	f, err := os.Open(plistPath)
	if err != nil {
		return "", err
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, maxPlistBytes+1))
	if err != nil {
		return "", err
	}
	if len(data) > maxPlistBytes {
		return "", errors.New("Info.plist exceeds 1 MiB limit")
	}
	if len(data) >= 6 && string(data[:6]) == "bplist" {
		return "", errors.New("binary Info.plist requires explicit --id")
	}
	dec := xml.NewDecoder(strings.NewReader(string(data)))
	var wantValue bool
	var depth int
	for {
		tok, err := dec.Token()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return "", fmt.Errorf("parse Info.plist: %w", err)
		}
		switch t := tok.(type) {
		case xml.StartElement:
			switch t.Name.Local {
			case "dict":
				depth++
			case "key":
				if depth == 1 {
					var k string
					if err := dec.DecodeElement(&k, &t); err != nil {
						return "", fmt.Errorf("parse Info.plist key: %w", err)
					}
					wantValue = (k == "CFBundleIdentifier")
				}
			case "string":
				if depth == 1 && wantValue {
					var v string
					if err := dec.DecodeElement(&v, &t); err != nil {
						return "", fmt.Errorf("parse Info.plist value: %w", err)
					}
					return strings.TrimSpace(v), nil
				}
				wantValue = false
			default:
				if depth == 1 && wantValue {
					wantValue = false
				}
			}
		case xml.EndElement:
			if t.Name.Local == "dict" && depth > 0 {
				depth--
			}
		}
	}
	return "", errors.New("CFBundleIdentifier not found in Info.plist")
}

type discoveredCandidate struct {
	relDir    string // POSIX relative dir inside .app ("" for main bundle)
	binName   string
	localBin  string
	posixBin  string
	posixSINF string
	posixSUPF string
}

func isRegularFileNoSymlink(p string) bool {
	fi, err := os.Lstat(p)
	if err != nil {
		return false
	}
	return fi.Mode().IsRegular()
}

func collectSCInfoCandidates(localRoot, appPath, relDir, fallbackSINF string) ([]discoveredCandidate, error) {
	localDir := localRoot
	if relDir != "" {
		localDir = filepath.Join(localRoot, filepath.FromSlash(relDir))
	}
	scDir := filepath.Join(localDir, "SC_Info")
	entries, err := os.ReadDir(scDir)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil, nil
		}
		return nil, fmt.Errorf("read SC_Info %s: %w", scDir, err)
	}
	var out []discoveredCandidate
	for _, e := range entries {
		if e.IsDir() {
			continue
		}
		name := e.Name()
		if !strings.HasSuffix(name, ".supf") {
			continue
		}
		base := strings.TrimSuffix(name, ".supf")
		if base == "" || strings.Contains(base, ".") || strings.ContainsAny(base, "/\\\x00") || base == ".." {
			continue
		}
		localSINF := filepath.Join(scDir, base+".sinf")
		localSUPF := filepath.Join(scDir, base+".supf")
		localBin := filepath.Join(localDir, base)
		if !isRegularFileNoSymlink(localSUPF) || !isRegularFileNoSymlink(localBin) {
			continue
		}
		posixDir := appPath
		if relDir != "" {
			posixDir = path.Join(appPath, relDir)
		}
		posixSINF := ""
		if isRegularFileNoSymlink(localSINF) {
			posixSINF = path.Join(posixDir, "SC_Info", base+".sinf")
		} else if fallbackSINF != "" {
			posixSINF = fallbackSINF
		} else {
			continue
		}
		out = append(out, discoveredCandidate{
			relDir:    relDir,
			binName:   base,
			localBin:  localBin,
			posixBin:  path.Join(posixDir, base),
			posixSINF: posixSINF,
			posixSUPF: path.Join(posixDir, "SC_Info", base+".supf"),
		})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].posixBin < out[j].posixBin })
	return out, nil
}

// ScanAppBundle discovers encrypted FairPlay artifacts inside an iOS .app
// bundle (main executable plus nested Frameworks/*.framework and
// PlugIns/*.appex with matching SC_Info/*.sinf + *.supf) and builds a
// validated Bundle record without reading credential bytes.
func ScanAppBundle(ctx context.Context, opts ScanOptions) (Bundle, error) {
	if ctx == nil {
		return Bundle{}, errors.New("context is nil")
	}
	if err := ctx.Err(); err != nil {
		return Bundle{}, err
	}
	appPath := path.Clean(opts.AppPath)
	if !path.IsAbs(appPath) || strings.Contains(opts.AppPath, "..") {
		return Bundle{}, errors.New("app path must be absolute without ..")
	}
	if !path.IsAbs(opts.CredentialPath) || strings.Contains(opts.CredentialPath, "..") {
		return Bundle{}, errors.New("credential path must be absolute without ..")
	}
	if opts.Generation == 0 {
		return Bundle{}, errors.New("generation must be nonzero")
	}
	localRoot := opts.LocalRoot
	if localRoot == "" {
		localRoot = opts.AppPath
	}
	fi, err := os.Stat(localRoot)
	if err != nil {
		return Bundle{}, fmt.Errorf("stat app bundle: %w", err)
	}
	if !fi.IsDir() {
		return Bundle{}, errors.New("app path is not a directory")
	}

	bundleID := strings.TrimSpace(opts.BundleID)
	if bundleID == "" {
		bundleID, err = parseXMLPlistBundleID(filepath.Join(localRoot, "Info.plist"))
		if err != nil {
			return Bundle{}, err
		}
	}

	var candidates []discoveredCandidate
	mainCands, err := collectSCInfoCandidates(localRoot, appPath, "", "")
	if err != nil {
		return Bundle{}, err
	}
	candidates = append(candidates, mainCands...)
	fallbackSINF := ""
	if len(mainCands) > 0 {
		fallbackSINF = mainCands[0].posixSINF
	}

	for _, sub := range []struct {
		dir    string
		suffix string
	}{
		{dir: "Frameworks", suffix: ".framework"},
		{dir: "PlugIns", suffix: ".appex"},
	} {
		entries, readErr := os.ReadDir(filepath.Join(localRoot, sub.dir))
		if readErr != nil {
			if errors.Is(readErr, os.ErrNotExist) {
				continue
			}
			return Bundle{}, fmt.Errorf("read %s: %w", sub.dir, readErr)
		}
		var names []string
		for _, e := range entries {
			if e.IsDir() && strings.HasSuffix(e.Name(), sub.suffix) {
				names = append(names, e.Name())
			}
		}
		sort.Strings(names)
		for _, n := range names {
			rel := path.Join(sub.dir, n)
			nested, nestedErr := collectSCInfoCandidates(localRoot, appPath, rel, fallbackSINF)
			if nestedErr != nil {
				return Bundle{}, nestedErr
			}
			candidates = append(candidates, nested...)
		}
	}

	if len(candidates) == 0 {
		return Bundle{}, errors.New("no FairPlay SC_Info artifacts found in bundle")
	}

	exe := opts.Executable
	if exe == "" {
		exe = "fpdec_y700"
	}
	runner := opts.Runner
	if runner == nil {
		runner = ExecRunner{}
	}
	statFn := opts.StatFunc
	if statFn == nil {
		statFn = defaultStatDevIno
	}

	var artifacts []Artifact
	for _, c := range candidates {
		if err := ctx.Err(); err != nil {
			return Bundle{}, err
		}
		stdout, stderr, runErr := runner.Run(ctx, exe, "inspect", c.localBin)
		if runErr != nil {
			return Bundle{}, fmt.Errorf("fpdec inspect %s: %w (stderr %q)", c.posixBin, runErr, briefStderr(stderr))
		}
		encSlices, parseErr := ParseInspectOutput(stdout)
		if parseErr != nil {
			return Bundle{}, fmt.Errorf("fpdec inspect %s: %w", c.posixBin, parseErr)
		}
		if len(encSlices) == 0 {
			continue
		}
		dev, ino, statErr := statFn(c.localBin)
		if statErr != nil {
			return Bundle{}, fmt.Errorf("stat %s: %w", c.posixBin, statErr)
		}
		keys := make([]SliceKey, 0, len(encSlices))
		for _, s := range encSlices {
			keys = append(keys, SliceKey{
				Device:     dev,
				Inode:      ino,
				CPUType:    s.CPUType,
				CPUSubtype: s.CPUSubtype,
			})
		}
		artifacts = append(artifacts, Artifact{
			BinaryPath:     c.posixBin,
			SINFPath:       c.posixSINF,
			SUPFPath:       c.posixSUPF,
			CredentialPath: opts.CredentialPath,
			Slices:         keys,
		})
	}

	if len(artifacts) == 0 {
		return Bundle{}, errors.New("no encrypted FairPlay artifacts found in bundle")
	}

	b := Bundle{
		ID:         bundleID,
		AppPath:    appPath,
		Generation: opts.Generation,
		Artifacts:  artifacts,
	}
	if err := ValidateBundle(b); err != nil {
		return Bundle{}, err
	}
	return b, nil
}
