#!/bin/bash
# SPDX-License-Identifier: MIT
# Build a host-only verification harness that overlays the fixed WP3 runtime
# with PR #69's Store packages in a temporary macOS directory.
# It does not read credentials, Apple runtime assets, or any private state.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WP3_DIR="${WP3_DIR:-$SCRIPT_DIR/../../userland/modern_adi_wp3}"
PR69_SRC="${PR69_SRC:-$HOME/Y700Gate0/pr69}"
OUT_DIR="${OUT_DIR:-/private/tmp/y700-wp3-storeport-r2}"
OUT_BIN="${OUT_BIN:-/private/tmp/y700-store-verify-r2}"
VERIFY_SRC="${VERIFY_SRC:-$SCRIPT_DIR/y700_store_verify_main.go}"
TARGET="${TARGET:-host}"
UNICORN_LIB="${Y700_UNICORN_STATIC_LIB:-/private/tmp/y700-unicorn-ios-arm64/libunicorn.a}"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "error: macOS is required" >&2
    exit 2
fi
if [ ! -f "$WP3_DIR/go.mod" ]; then
    echo "error: WP3 module not found: $WP3_DIR" >&2
    exit 2
fi
if [ ! -f "$VERIFY_SRC" ]; then
    echo "error: verify source not found: $VERIFY_SRC" >&2
    exit 2
fi
for p in apphttp appstore macstore storeauth store anisette fridarpc srp; do
    if [ ! -d "$PR69_SRC/internal/$p" ]; then
        echo "error: PR #69 internal package missing: $PR69_SRC/internal/$p" >&2
        exit 2
    fi
done
case "$OUT_DIR" in
    /private/tmp/y700-wp3-storeport*) ;;
    *)
        echo "error: OUT_DIR must be under /private/tmp/y700-wp3-storeport*" >&2
        exit 2
        ;;
esac

rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR"
cp -R "$WP3_DIR/." "$OUT_DIR/"
for p in apphttp appstore macstore storeauth store anisette fridarpc srp; do
    cp -R "$PR69_SRC/internal/$p" "$OUT_DIR/internal/$p"
done
mkdir -p "$OUT_DIR/cmd/y700_store_verify"
cp "$VERIFY_SRC" "$OUT_DIR/cmd/y700_store_verify/main.go"

export PATH="/usr/local/go/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export GOCACHE="${GOCACHE:-/private/tmp/y700-wp3-gocache}"
export GOPATH="${GOPATH:-$HOME/go}"
export GOMODCACHE="${GOMODCACHE:-$GOPATH/pkg/mod}"
export GOPROXY="${GOPROXY:-https://proxy.golang.org,direct}"

cd "$OUT_DIR"
go mod edit \
    -require=github.com/majd/ipatool/v2@v2.8.1 \
    -require=github.com/schollz/progressbar/v3@v3.19.1 \
    -require=github.com/DrWhax/unfairplay@v0.0.0-20261107023706-c1753f4076fc
go mod tidy
go build ./internal/macstore
if [ "$TARGET" = "ios" ]; then
    if [ ! -f "$UNICORN_LIB" ]; then
        echo "error: static libunicorn.a not found: $UNICORN_LIB" >&2
        exit 2
    fi
    CLANG="$(xcrun --sdk iphoneos -f clang)"
    SDK="$(xcrun --sdk iphoneos --show-sdk-path)"
    WRAPPER="$OUT_DIR/y700-ios-clang"
    ENT="$OUT_DIR/modern-adi.entitlements"
    cat > "$WRAPPER" <<EOF
#!/bin/bash
exec "$CLANG" -target arm64-apple-ios17.0 -isysroot "$SDK" -miphoneos-version-min=17.0 "\$@"
EOF
    chmod +x "$WRAPPER"
    cat > "$ENT" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
	<key>platform-application</key>
	<true/>
	<key>com.apple.private.security.no-container</key>
	<true/>
	<key>dynamic-codesigning</key>
	<true/>
</dict>
</plist>
EOF
    export GOOS=ios
    export GOARCH=arm64
    export CGO_ENABLED=1
    export CC="$WRAPPER"
    export CGO_LDFLAGS="-force_load $UNICORN_LIB"
    unset CGO_CFLAGS
    go build -trimpath -o "$OUT_BIN" ./cmd/y700_store_verify
    codesign --force --sign - --pagesize 4096 --entitlements "$ENT" \
        --identifier org.unixnu.elden.y700-store-verify "$OUT_BIN"
    codesign --verify --strict --verbose=2 "$OUT_BIN"
else
    go build -trimpath -o "$OUT_BIN" ./cmd/y700_store_verify
fi
file "$OUT_BIN"
if [ "$TARGET" = "ios" ]; then
    if ! nm -gU "$OUT_BIN" 2>/dev/null | grep '_uc_version' >/dev/null; then
        echo "error: static Unicorn symbol _uc_version missing" >&2
        exit 1
    fi
fi
shasum -a 256 "$OUT_BIN"
echo "[PASS] built host Store verification harness: $OUT_BIN"
echo "Run with Y700_MACSTORE_ROOT=<private burner state/mac-store> $OUT_BIN"
echo "Outputs only presence booleans, app id, SIDB length, and error class."
