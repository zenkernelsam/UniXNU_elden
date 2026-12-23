// SPDX-License-Identifier: MIT
//
// Build/link probe for the WP3 ModernADI content-enrollment code on iOS arm64.
// It deliberately performs no Apple account operation, no network request and
// no enrollment in normal mode. The guarded "enroll" path only demonstrates
// that machine.EnrollContent is linked; it needs a real runtime provider to do
// anything useful and is not run by this probe without explicit review.
package main

import (
	"context"
	"errors"
	"fmt"
	"os"

	"github.com/londek/ipadecrypt/internal/sap/machine"
)

func main() {
	if len(os.Args) > 1 && os.Args[1] == "enroll" {
		sidb, err := machine.EnrollContent(
			context.Background(),
			[]byte{0x02, 0x11, 0x22, 0x33, 0x44, 0x55},
			1,
			func(context.Context, []byte) ([]byte, error) {
				return nil, errors.New("probe has no Apple Store callback configured")
			},
		)
		if err != nil {
			fmt.Printf("content probe unavailable: %v\n", err)
			os.Exit(2)
		}
		fmt.Printf("content probe produced %d bytes\n", len(sidb))
		return
	}
	fmt.Println("y700-content-probe: iOS arm64 build/link probe; no account operation performed")
}
