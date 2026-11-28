#!/usr/bin/env bash
# =====================================================================
#  Browser extension "Explain with CarlEgid" (integrations/browser-carlegid).
#  Packs the extension in a zip (dist/) and explains how to load it as an
#  unpacked extension in Chrome/Chromium/Brave/Edge or as a temporary
#  add-on in Firefox. Then: CarlEgid Settings > Integrations > Generate a
#  token, and paste it in the options of the extension.
#  Usage: scripts/install/install_browser_extension.sh [--open] [--zip-only]
#    --open      also opens the extensions page of the installed browser
#    --zip-only  only creates the zip
# =====================================================================
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SOURCE="$PROJECT_DIR/integrations/browser-carlegid"
DIST="$PROJECT_DIR/dist"
VERSION="$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['version'])" "$SOURCE/manifest.json")"
ZIP="$DIST/browser-carlegid-$VERSION.zip"

# Syntax check of the scripts when node is available
if command -v node >/dev/null 2>&1; then
    for file in "$SOURCE"/*.js; do node --check "$file"; done
fi

mkdir -p "$DIST"
python3 - "$SOURCE" "$ZIP" <<'PY'
import pathlib, sys, zipfile
source, target = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_file() and not path.name.startswith(".") and relative.parts[0] != "test":   # node tests stay out
            archive.write(path, path.relative_to(source).as_posix())
PY
echo "Extension packed: $ZIP"
[ "${1:-}" = "--zip-only" ] && exit 0

cat <<TEXT

Chrome / Chromium / Brave / Edge
  1. open chrome://extensions (edge://extensions, brave://extensions)
  2. turn on "Developer mode" (top right)
  3. "Load unpacked" -> choose the folder:
       $SOURCE
  4. the options page opens: paste the token from
       CarlEgid Settings > Integrations > Generate a token
     and press "Test the connection".

Firefox (121 or later)
  1. open about:debugging#/runtime/this-firefox
  2. "Load Temporary Add-on..." -> choose $SOURCE/manifest.json
     (temporary add-ons are removed when Firefox closes; a permanent install
      needs the zip to be signed by Mozilla)
  3. in about:addons > CarlEgid > Options paste the token.

Use: select text on a page, right-click > "Explain with CarlEgid" (also Summarize,
Translate, Ask CarlEgid...); right-click an image or a link; or click the toolbar icon
to ask about the current page. Nothing is read until you click: then the selection, or the text of the page when "Send the text of the page" is on.
TEXT

if [ "${1:-}" = "--open" ]; then
    for browser in google-chrome google-chrome-stable chromium chromium-browser brave-browser microsoft-edge; do
        if command -v "$browser" >/dev/null 2>&1; then
            "$browser" chrome://extensions >/dev/null 2>&1 &
            echo "Opened chrome://extensions in $browser"
            exit 0
        fi
    done
    if command -v firefox >/dev/null 2>&1; then
        firefox "about:debugging#/runtime/this-firefox" >/dev/null 2>&1 &
        echo "Opened about:debugging in Firefox"
        exit 0
    fi
    echo "No supported browser found in PATH: open the extensions page by hand."
fi
