#!/usr/bin/env bash
# Reproducible Y700 iOS 17.0 ARM64 static libunicorn.a build script (WP3 / Gate 2).
# Adapts majd-ipatool/tools/build-ios.sh to ModernADI's AArch64 guest requirement
# (-DUNICORN_ARCH=aarch64 instead of legacy x86) using Switch-lmao's unicorn-ios.patch.
#
# NOTE: Requires macOS + Xcode iPhoneOS SDK (xcrun --sdk iphoneos) OR an iOS 17.0 SDK sysroot.
# Do NOT commit the resulting libunicorn.a into git.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKTREE="$(cd "$SCRIPT_DIR/../.." && pwd)"
Y700_ROOT="$(cd "$WORKTREE/../.." && pwd)"
PATCH_FILE="${UNICORN_IOS_PATCH:-$Y700_ROOT/research/ios-on-switch-lmao/drivers/SwitchFairPlay/modern/unicorn-ios.patch}"
OUT_DIR="${1:-$WORKTREE/build/unicorn-ios-arm64}"

UNICORN_VER="2.1.4"
UNICORN_URL="https://github.com/unicorn-engine/unicorn/archive/refs/tags/${UNICORN_VER}.tar.gz"
UNICORN_SHA256="ea8863f095a0136388694e5a6063afd9bb7650e30243dd6251af59c5ce5601f4"

if [[ ! -f "$PATCH_FILE" ]]; then
  echo "ERROR: missing unicorn-ios.patch at $PATCH_FILE" >&2
  exit 1
fi

if [[ -z "${IOS_SDKROOT:-}" ]]; then
  if command -v xcrun >/dev/null 2>&1; then
    IOS_SDKROOT="$(xcrun --sdk iphoneos --show-sdk-path)"
  else
    echo "ERROR: IOS_SDKROOT not set and xcrun unavailable (run on macOS/Xcode or supply iPhoneOS17.x.sdk)." >&2
    exit 2
  fi
fi

mkdir -p "$OUT_DIR"
BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/y700-unicorn-ios.XXXXXX")"
trap 'rm -rf "$BUILD_DIR"' EXIT

curl -fL --retry 3 "$UNICORN_URL" -o "$BUILD_DIR/unicorn.tar.gz"
if command -v sha256sum >/dev/null 2>&1; then
  echo "${UNICORN_SHA256}  ${BUILD_DIR}/unicorn.tar.gz" | sha256sum -c -
elif command -v shasum >/dev/null 2>&1; then
  echo "${UNICORN_SHA256}  ${BUILD_DIR}/unicorn.tar.gz" | shasum -a 256 -c -
else
  echo "ERROR: neither sha256sum nor shasum found" >&2
  exit 3
fi
tar -xzf "$BUILD_DIR/unicorn.tar.gz" -C "$BUILD_DIR"
tr -d '\r' < "$PATCH_FILE" | patch -d "$BUILD_DIR/unicorn-${UNICORN_VER}" -p1

# On Intel x86_64 macOS hosts cross-compiling to iOS arm64, Unicorn's CMakeLists.txt
# appends host x86_64 flag -mcx16 which AppleClang rejects for arm64-apple-ios.
sed -i.bak 's/-mcx16//g' "$BUILD_DIR/unicorn-${UNICORN_VER}/CMakeLists.txt"

IOS_CC="${IOS_CC:-}"
if [[ -z "$IOS_CC" ]] && command -v xcrun >/dev/null 2>&1; then
  IOS_CC="$(xcrun --sdk iphoneos -f clang)"
fi

# Wrapper ensures Unicorn's internal qemu/configure probe passes iOS arm64 sysroot + min-version.
CC_WRAP="$BUILD_DIR/ios-arm64-clang.sh"
cat > "$CC_WRAP" <<EOF
#!/usr/bin/env bash
exec "${IOS_CC:-clang}" -target arm64-apple-ios17.0 -isysroot "$IOS_SDKROOT" "\$@"
EOF
chmod +x "$CC_WRAP"

export SDKROOT="$IOS_SDKROOT"
export CC="$CC_WRAP"
export IPHONEOS_DEPLOYMENT_TARGET="17.0"

ARCHFLAGS='-arch arm64' UNICORN_QEMU_FLAGS="--cpu=aarch64" cmake -S "$BUILD_DIR/unicorn-${UNICORN_VER}" -B "$BUILD_DIR/build" \
  -DCMAKE_SYSTEM_NAME=iOS \
  -DCMAKE_SYSTEM_PROCESSOR=aarch64 \
  -DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY \
  -DCMAKE_C_COMPILER="$CC_WRAP" \
  -DCMAKE_OSX_SYSROOT="$IOS_SDKROOT" \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=17.0 \
  -DCMAKE_C_FLAGS="-target arm64-apple-ios17.0 -isysroot $IOS_SDKROOT -DCONFIG_INT128=1 -DCONFIG_DARWIN=1 -DCONFIG_POSIX=1 -DCONFIG_POSIX_MEMALIGN=1 -D_DARWIN_C_SOURCE" \
  -DCMAKE_EXE_LINKER_FLAGS="-target arm64-apple-ios17.0 -isysroot $IOS_SDKROOT" \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF \
  -DUNICORN_ARCH=aarch64 \
  -DUNICORN_BUILD_TESTS=OFF \
  -DUNICORN_INSTALL=OFF

# Cross-compiling from an Intel macOS host can skip qemu/configure's target
# config generation. Provide the same minimal aarch64 target profile used by
# Switch-lmao's unicorn.BUILD.bazel before compiling.
mkdir -p "$BUILD_DIR/build/aarch64-softmmu"
cat > "$BUILD_DIR/build/aarch64-softmmu/config-target.h" <<'EOF'
#define TARGET_AARCH64 1
#define TARGET_NAME "aarch64"
#define TARGET_ARM 1
#define HOST_VARIANT_DIR darwin
#define CONFIG_SOFTMMU 1
#define TARGET_SUPPORTS_MTTCG 1
EOF

cmake --build "$BUILD_DIR/build" --parallel "$(nproc 2>/dev/null || sysctl -n hw.ncpu)"
cp "$BUILD_DIR/build/libunicorn.a" "$OUT_DIR/libunicorn.a"
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$OUT_DIR/libunicorn.a"
elif command -v shasum >/dev/null 2>&1; then
  shasum -a 256 "$OUT_DIR/libunicorn.a"
fi
echo "[PASS] Built $OUT_DIR/libunicorn.a (arm64-apple-ios17.0, UNICORN_ARCH=aarch64)"
