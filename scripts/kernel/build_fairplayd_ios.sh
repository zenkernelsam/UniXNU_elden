#!/usr/bin/env bash
# Reproducible iOS ARM64 cross-compile + adhoc SHA-256 sign for elden-fairplayd.
# Requires macOS + Xcode iPhoneOS.sdk + Go 1.24+. No secrets or Apple private binaries.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORKTREE_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FAIRPLAYD_DIR="${FAIRPLAYD_DIR:-${WORKTREE_DIR}/userland/fairplayd}"
OUT_BIN="${OUT_BIN:-/private/tmp/y700-fairplayd/elden-fairplayd-ios-arm64}"
OUT_DIR="$(dirname "${OUT_BIN}")"
ENT_PLIST="${OUT_DIR}/elden-fairplayd.entitlements.plist"

mkdir -p "${OUT_DIR}"

SDK_PATH="$(xcrun --sdk iphoneos --show-sdk-path)"
CC_BIN="$(xcrun --sdk iphoneos --find clang)"
MIN_IOS="${MIN_IOS:-17.0}"

cat > "${ENT_PLIST}" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>platform-application</key>
    <true/>
    <key>com.apple.private.security.no-container</key>
    <true/>
</dict>
</plist>
EOF

CGO_ENABLED=1 \
GOOS=ios \
GOARCH=arm64 \
CC="${CC_BIN}" \
CGO_CFLAGS="-arch arm64 -isysroot ${SDK_PATH} -miphoneos-version-min=${MIN_IOS}" \
CGO_LDFLAGS="-arch arm64 -isysroot ${SDK_PATH} -miphoneos-version-min=${MIN_IOS}" \
go build -C "${FAIRPLAYD_DIR}" -trimpath -ldflags="-s -w" -o "${OUT_BIN}" ./cmd/elden-fairplayd

codesign --force --sign - --entitlements "${ENT_PLIST}" --identifier org.unixnu.elden.fairplayd "${OUT_BIN}"
codesign -dvvv "${OUT_BIN}" 2>&1 | grep -E '^(Executable|Identifier|Format|CodeDirectory|CDHash)=' || true
shasum -a 256 "${OUT_BIN}"
