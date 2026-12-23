#!/bin/bash
# SPDX-License-Identifier: MIT
# Reproducible build of the WP3 ModernADI content probe for iOS 17 ARM64.
# Requires macOS + Xcode iPhoneOS SDK + an already-built static libunicorn.a.
# No Apple runtime assets or Unicorn library are stored in this repository.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WP3_DIR="${WP3_DIR:-$SCRIPT_DIR/../../userland/modern_adi_wp3}"
OUT_DIR="${OUT_DIR:-/private/tmp/y700-wp3-ios-build}"
UNICORN_LIB="${Y700_UNICORN_STATIC_LIB:-/private/tmp/y700-unicorn-ios-arm64/libunicorn.a}"
OUT_BIN="${OUT_BIN:-$OUT_DIR/y700-content-probe-ios-arm64}"
IDENTITY="${Y700_PROBE_IDENTITY:-org.unixnu.elden.y700-content-probe}"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "error: macOS/Xcode is required" >&2
    exit 2
fi
if [ ! -f "$WP3_DIR/go.mod" ]; then
    echo "error: WP3 module not found: $WP3_DIR" >&2
    exit 2
fi
if [ ! -f "$UNICORN_LIB" ]; then
    echo "error: static libunicorn.a not found: $UNICORN_LIB" >&2
    exit 2
fi

mkdir -p "$OUT_DIR"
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

export PATH="/usr/local/go/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export GOCACHE="${GOCACHE:-/private/tmp/y700-wp3-gocache}"
export GOPATH="${GOPATH:-$HOME/go}"
export GOMODCACHE="${GOMODCACHE:-$GOPATH/pkg/mod}"
export GOPROXY="${GOPROXY:-https://proxy.golang.org,direct}"
export GOOS=ios
export GOARCH=arm64
export CGO_ENABLED=1
export CC="$WRAPPER"
unset CGO_CFLAGS
export CGO_LDFLAGS="-force_load $UNICORN_LIB"

cd "$WP3_DIR"
go build -trimpath -o "$OUT_BIN" ./cmd/y700_content_probe

codesign --force --sign - --pagesize 4096 --entitlements "$ENT" \
    --identifier "$IDENTITY" "$OUT_BIN"
codesign --verify --strict --verbose=2 "$OUT_BIN"
file "$OUT_BIN"
if ! nm -gU "$OUT_BIN" 2>/dev/null | grep '_uc_version' >/dev/null; then
    echo "error: static Unicorn symbol _uc_version missing" >&2
    exit 1
fi
shasum -a 256 "$OUT_BIN"
echo "[PASS] built signed iOS ARM64 WP3 content probe: $OUT_BIN"
