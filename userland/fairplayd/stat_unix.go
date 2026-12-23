// SPDX-License-Identifier: MIT
//go:build unix

package fairplayd

import (
	"fmt"
	"os"
	"syscall"
)

func defaultStatDevIno(p string) (uint32, uint64, error) {
	fi, err := os.Stat(p)
	if err != nil {
		return 0, 0, err
	}
	st, ok := fi.Sys().(*syscall.Stat_t)
	if !ok || st == nil {
		return 0, 0, fmt.Errorf("stat %s: unavailable unix stat_t", p)
	}
	return uint32(st.Dev), uint64(st.Ino), nil
}
