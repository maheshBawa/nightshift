#!/bin/bash
# Installs or updates Night Shift: the app in ~/Applications and the `nightshift` command in ~/.local/bin.
#   gh api repos/maheshBawa/nightshift/contents/install.sh -H "Accept: application/vnd.github.raw" | bash
# From a clone, ./install.sh installs that clone's version.
set -euo pipefail
for tool in git gh claude swiftc python3; do
  command -v $tool >/dev/null || missing="${missing:-} $tool"
done
if [ -n "${missing:-}" ]; then
  echo "Night Shift needs these first:$missing" >&2
  echo "  git, swiftc, python3: xcode-select --install" >&2
  echo "  gh: brew install gh, then gh auth login" >&2
  echo "  claude: https://code.claude.com/docs" >&2
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]:-/nowhere/x}")" 2>/dev/null && pwd || true)"
if [ ! -f "$SOURCE/mac/App.swift" ]; then
  SOURCE="$TMP/source"
  gh repo clone maheshBawa/nightshift "$SOURCE" -- --quiet --depth 1
fi

# Everything that can go wrong comes first, so a version that's broken leaves the one you have running.
/usr/bin/python3 "$SOURCE/test_nightshift.py" >/dev/null
"$SOURCE/mac/build.sh" "$TMP/Night Shift.app"

APP="$HOME/Applications/Night Shift.app"
# The open app, and the page's server if the schedule is on; both come back below. -a: an update from the page runs under them.
pkill -ax NightShift || true
pkill -af 'Night Shift.app/Contents/Resources/nightshift.py (ui|serve)' || true
for _ in {1..50}; do pgrep -aqf 'MacOS/NightShift$' || break; sleep .1; done  # `open` does nothing for an app that's still quitting
mkdir -p "$HOME/Applications" "$HOME/.local/bin"
rm -rf "$APP"
mv "$TMP/Night Shift.app" "$APP"
rm -f "$HOME/.local/bin/nightshift"
cat > "$HOME/.local/bin/nightshift" <<X
#!/bin/sh
exec /usr/bin/python3 "$APP/Contents/Resources/nightshift.py" "\$@"
X
chmod +x "$HOME/.local/bin/nightshift"
# An update: restart the schedule so it runs the new version. Tasks that are running carry on.
if launchctl print "gui/$(id -u)/com.revocare.nightshift" >/dev/null 2>&1; then
  "$HOME/.local/bin/nightshift" install || echo "Couldn't restart the schedule. Turn it on again in the app." >&2
fi
open "$APP"
echo "Night Shift is open. You'll find it in Spotlight, and in the terminal as: nightshift"
