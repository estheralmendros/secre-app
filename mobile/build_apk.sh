#!/usr/bin/env bash
# Build the signed release APK and copy it to mobile/dist/secre-<versionName>.apk (run via `make apk`).
# Signing comes from SECRE_KEYSTORE* env vars or mobile/keystore.properties; Gradle aborts without it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
version="$(tr -d '[:space:]' < ../version.txt)"
./gradlew --no-daemon testDebugUnitTest assembleRelease
src=app/build/outputs/apk/release/app-release.apk
[ -f "$src" ] || { echo "Release APK not found at mobile/$src (unsigned output is app-release-unsigned.apk: not shipped)"; exit 1; }
mkdir -p dist
cp "$src" "dist/secre-$version.apk"
echo "APK: mobile/dist/secre-$version.apk"
if command -v sha256sum >/dev/null 2>&1; then sha256sum "dist/secre-$version.apk"; else shasum -a 256 "dist/secre-$version.apk"; fi
