#!/bin/sh
# Builds Sage.app into the folder given (default: build/ next to this script), ad-hoc signed, with the Xcode
# command line tools only. Nothing is installed or started.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
app=${1:-$here/build}/Sage.app
rm -rf "$app" && mkdir -p "$app/Contents/MacOS"
cp "$here/Info.plist" "$app/Contents/"
swiftc -O -parse-as-library -target arm64-apple-macos13 -o "$app/Contents/MacOS/Sage" "$here/Sage.swift"
# The hardened runtime: no injected libraries; the microphone is allowed by the entitlement.
codesign --force --options runtime --entitlements "$here/Sage.entitlements" -s - "$app"
echo "built: $app"
