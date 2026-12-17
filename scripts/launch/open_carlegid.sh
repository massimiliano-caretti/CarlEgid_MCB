#!/usr/bin/env bash
# Starts CarlEgid (if it is not already running) and opens it, by default in a dedicated window, like an app.
#   --tab   opens it in a tab of the default browser instead (the desktop icon, install_desktop.sh --desktop-icon);
#           CARLEGID_OPEN=tab does the same
# CARLEGID_CONFIG selects another configuration (the same one start_carlegid.sh uses).
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MODE="${CARLEGID_OPEN:-window}"
for arg in "$@"; do
    case "$arg" in
        --tab) MODE=tab ;;
        --window) MODE=window ;;
    esac
done
# the installer's choice (.carlegid-python, scripts/install/setup_carlegid.py), else the usual Miniforge environment
PYTHON="${CARLEGID_PYTHON:-$(head -n 1 "$PROJECT_DIR/.carlegid-python" 2>/dev/null || echo "$HOME/miniforge3/envs/chatbot_llm/bin/python")}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"   # no such environment: the python3 of the PATH
CONFIG_FILE="${CARLEGID_CONFIG:-$PROJECT_DIR/config/settings.yaml}"
case "$CONFIG_FILE" in /*) ;; *) CONFIG_FILE="$PWD/$CONFIG_FILE" ;; esac
if [ -n "${CARLEGID_CONFIG:-}" ]; then export CARLEGID_CONFIG="$CONFIG_FILE"; fi
# Interface address, settings.local.yaml over settings.yaml as the engine reads them: https when multi-user access on
# the local network is enabled with a certificate
URL="$("$PYTHON" -c '
import os, sys, yaml
from pathlib import Path
server = dict(((yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}).get("server")) or {})
local = Path(os.environ.get("CARLEGID_LOCAL_CONFIG") or Path(sys.argv[1]).with_name("settings.local.yaml"))
if local.is_file():
    server.update(((yaml.safe_load(local.read_text(encoding="utf-8")) or {}).get("server")) or {})
scheme = "https" if server.get("lan_access") and server.get("https", True) else "http"
port = server.get("interface_port", 8781)
print(f"{scheme}://127.0.0.1:{port}")' "$CONFIG_FILE")"
# Not answering yet (a cold start takes a while): say so, so a click on the icon is never met by silence
if ! curl -fsk --max-time 2 -o /dev/null "$URL/" 2>/dev/null && command -v notify-send >/dev/null; then
    notify-send -a CarlEgid -i "$PROJECT_DIR/interface/assets/carlegid-512.png" "CarlEgid" \
        "Starting... the page opens as soon as it is ready." >/dev/null 2>&1 || true
fi
"$PROJECT_DIR/scripts/launch/start_carlegid.sh" --no-browser >/dev/null
# With the local owner proof on (server.local_owner_proof) the address carries a one-time code for this browser
OWNER_URL="$(cd "$PROJECT_DIR" && "$PYTHON" -m engine.launch url 2>/dev/null || true)"
[ -n "$OWNER_URL" ] && URL="$OWNER_URL"
if [ "$MODE" = tab ]; then
    [ "$(uname -s 2>/dev/null)" = "Darwin" ] && exec open "$URL"    # macOS: a tab of the default browser
    exec xdg-open "$URL"
fi
if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
    # macOS: a Chrome / Chromium app window when one is installed, otherwise the default browser
    for app in "Google Chrome" "Chromium"; do
        if [ -d "/Applications/$app.app" ] || [ -d "$HOME/Applications/$app.app" ]; then
            exec open -na "$app" --args --app="$URL"
        fi
    done
    exec open "$URL"
fi
for browser in google-chrome google-chrome-stable chromium chromium-browser; do
    if command -v "$browser" >/dev/null; then
        exec "$browser" --app="$URL" --class=carlegid
    fi
done
exec xdg-open "$URL"
