#!/usr/bin/env bash
# =====================================================================
#  Automatic check of the interface: opens CarlEgid in headless Chrome
#  and reports JavaScript errors in the console. Requires CarlEgid to be running.
#  Usage: scripts/dev/check_ui.sh [url]      (exit code 1 if there are errors)
# =====================================================================
set -uo pipefail
URL="${1:-http://127.0.0.1:8771/}"
PROFILE="$(mktemp -d)"
trap 'rm -rf "$PROFILE"' EXIT
OUTPUT="$(timeout 90 google-chrome --headless=new --disable-gpu --no-sandbox --user-data-dir="$PROFILE" \
    --enable-logging=stderr --v=0 --virtual-time-budget=10000 --dump-dom "$URL" 2>&1)"
ERRORS="$(echo "$OUTPUT" | grep -iE "Uncaught|CONSOLE\(.*(error|failed)" | grep -v "favicon" || true)"
if ! grep -q 'id="chat-column"' <<<"$OUTPUT"; then      # no pipe: grep -q quitting early must not fail the check
    echo "ERROR: the interface did not load ($URL)"; exit 1
fi
if [ -n "$ERRORS" ]; then
    echo "JavaScript errors found:"; echo "$ERRORS"; exit 1
fi
echo "Interface OK: no JavaScript errors ($URL)"
