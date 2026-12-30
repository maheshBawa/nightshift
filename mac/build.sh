#!/bin/bash
# Builds Night Shift.app with the Command Line Tools (no Xcode project).
#   mac/build.sh [path/to/Night Shift.app]      default: ~/Applications/Night Shift.app
set -euo pipefail
cd "$(dirname "$0")"
OUT="${1:-$HOME/Applications/Night Shift.app}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
APP="$TMP/Night Shift.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/commands" "$TMP/AppIcon.iconset" "$(dirname "$OUT")"

swiftc -O -parse-as-library -target "$(uname -m)-apple-macos13.0" App.swift Permissions.swift -o "$APP/Contents/MacOS/NightShift" &
swiftc -parse-as-library -target "$(uname -m)-apple-macos13.0" Icon.swift -o "$TMP/icon"
"$TMP/icon" "$TMP/icon.png"
for s in 16 32 128 256 512; do
  sips -z $s $s "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s * 2)) $((s * 2)) "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$TMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"
wait $!

cp Info.plist "$APP/Contents/"
VERSION="$(git log -1 --format=%cd --date=format:%Y.%-m.%-d)"
COMMIT="$(git rev-parse HEAD)"  # how the app finds out what's new on GitHub
plutil -replace CFBundleShortVersionString -string "$VERSION" "$APP/Contents/Info.plist"
plutil -replace Commit -string "$COMMIT" "$APP/Contents/Info.plist"
cp ../nightshift.py ../ui.py ../ui.html "$APP/Contents/Resources/"
cp ../commands/nightshift-plan.md "$APP/Contents/Resources/commands/"
# Ad-hoc signature: Apple silicon needs one. The app is built on this Mac, so Gatekeeper doesn't get involved.
# The requirement is how macOS recognises the app you gave permissions to. By default it's this exact build, so every
# update would ask again; going by the identifier keeps them.
codesign --force --sign - --requirements '=designated => identifier "com.revocare.nightshift.app"' "$APP"
rm -rf "$OUT"
mv "$APP" "$OUT"
echo "Built $OUT"
