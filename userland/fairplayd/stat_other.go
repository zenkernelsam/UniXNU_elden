// SPDX-License-Identifier: MIT
//go:build !unix

package fairplayd

import "errors"

func defaultStatDevIno(p string) (uint32, uint64, error) {
	return 0, 0, errors.New("stat dev/ino requires unix target or explicit StatFunc")
}
