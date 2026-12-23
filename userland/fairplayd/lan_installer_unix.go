// SPDX-License-Identifier: MIT
//go:build unix

package fairplayd

import (
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
)

func chownMobileRecursive(root string) {
	if os.Geteuid() != 0 {
		return
	}
	_ = filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		_ = os.Lchown(p, 501, 501)
		return nil
	})
}

func configureMobileCmd(cmd *exec.Cmd) {
	if os.Geteuid() != 0 {
		return
	}
	cmd.SysProcAttr = &syscall.SysProcAttr{
		Credential: &syscall.Credential{Uid: 501, Gid: 501},
	}
	cmd.Env = append(os.Environ(), "HOME=/private/var/mobile", "USER=mobile")
}
