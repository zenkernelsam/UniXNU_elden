package main

import (
	"context"
	"fmt"
	"os"
	"time"

	"github.com/londek/ipadecrypt/internal/macstore"
)

func main() {
	root := os.Getenv("Y700_MACSTORE_ROOT")
	if root == "" {
		fmt.Println("missing Y700_MACSTORE_ROOT")
		os.Exit(2)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
	defer cancel()

	s, err := macstore.Open(root)
	if err != nil {
		fmt.Println("session_open_failed")
		os.Exit(2)
	}
	defer func() { _ = s.Close() }()

	info, err := s.API.AccountInfo()
	if err != nil || info.Account.DirectoryServicesID == "" || info.Account.PasswordToken == "" {
		fmt.Println("account_info_failed")
		os.Exit(2)
	}
	acc := info.Account
	fmt.Printf("account_loaded dsid_present=%t token_present=%t storefront_present=%t\n",
		acc.DirectoryServicesID != "", acc.PasswordToken != "", acc.StoreFront != "")

	catalog, err := macstore.Resolve(ctx, "899247664", acc.StoreFront)
	if err != nil {
		fmt.Printf("catalog_failed: %v\n", macstore.SafeError(err))
		os.Exit(3)
	}
	fmt.Printf("catalog_resolved app_id=%d bundle_present=%t version_present=%t\n",
		catalog.App.ID, catalog.App.BundleID != "", catalog.ExternalVersionID != "")

	sidb, hardware, err := s.Enroll(ctx, acc, catalog)
	if err != nil {
		fmt.Printf("enroll_failed: %v\n", macstore.SafeError(err))
		os.Exit(3)
	}
	defer clear(sidb)
	defer clear(hardware)
	fmt.Printf("enroll_ok sidb_len=%d sidb_nonempty=%t hardware_len=%d\n",
		len(sidb), len(sidb) > 0, len(hardware))
}
