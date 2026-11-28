#!/usr/bin/env bash
# Starts CarlEgid (if it is not already running) and opens it in a dedicated window, like an app.
# CARLEGID_CONFIG selects another configuration (the same one start_carlegid.sh uses).
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# the installer's choice (.carlegid-python, scripts/install/setup_carlegid.py), else the usual Miniforge environment
PYTHON="${CARLEGID_PYTHON:-$(head -n 1 "$PROJECT_DIR/.carlegid-python" 2>/dev/null || echo "$HOME/miniforge3/envs/chatbot_llm/bin/python")}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"   # no such environment: the python3 of the PATH
CONFIG_FILE="${CARLEGID_CONFIG:-$PROJECT_DIR/config/settings.yaml}"
case "$CONFIG_FILE" in /*) ;; *) CONFIG_FILE="$PWD/$CONFIG_FILE" ;; esac
if [ -n "${CARLEGID_CONFIG:-}" ]; then export CARLEGID_CONFIG="$CONFIG_FILE"; fi
"$PROJECT_DIR/scripts/launch/start_carlegid.sh" --no-browser >/dev/null
# Interface address: https when multi-user access on the local network is enabled with a certificate
URL="$("$PYTHON" -c '
import sys, yaml
server = (yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}).get("server") or {}
scheme = "https" if server.get("lan_access") and server.get("https", True) else "http"
port = server.get("interface_port", 8781)
print(f"{scheme}://127.0.0.1:{port}")' "$CONFIG_FILE")"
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
