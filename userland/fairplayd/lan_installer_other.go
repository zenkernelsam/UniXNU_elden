// SPDX-License-Identifier: MIT
//go:build !unix

package fairplayd

import "os/exec"

func chownMobileRecursive(string)  {}
func configureMobileCmd(*exec.Cmd) {}
