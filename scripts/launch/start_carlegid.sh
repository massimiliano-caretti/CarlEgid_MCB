#!/usr/bin/env bash
# =====================================================================
#  Starts CarlEgid: engine (API) + web interface, then opens the browser.
#  Usage:  scripts/launch/start_carlegid.sh [--no-browser]
#  The processes write their PID in <data_dir>/run/ and their log in <data_dir>/logs/.
#  CARLEGID_CONFIG selects another configuration (e.g. a staging copy with other ports
#  and its own data folder); the engine and the interface read the same file.
# =====================================================================
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# the installer's choice (.carlegid-python, scripts/install/setup_carlegid.py), else the usual Miniforge environment
PYTHON="${CARLEGID_PYTHON:-$(head -n 1 "$PROJECT_DIR/.carlegid-python" 2>/dev/null || echo "$HOME/miniforge3/envs/chatbot_llm/bin/python")}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"   # no such environment: the python3 of the PATH
CONFIG_FILE="${CARLEGID_CONFIG:-$PROJECT_DIR/config/settings.yaml}"
case "$CONFIG_FILE" in /*) ;; *) CONFIG_FILE="$PWD/$CONFIG_FILE" ;; esac
# The processes start from the project folder: they get the absolute path
if [ -n "${CARLEGID_CONFIG:-}" ]; then export CARLEGID_CONFIG="$CONFIG_FILE"; fi

read_setting() {  # a value of the server section, settings.local.yaml over settings.yaml as the engine reads them
    "$PYTHON" -c '
import os, sys, yaml
from pathlib import Path
config = yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}
local = Path(os.environ.get("CARLEGID_LOCAL_CONFIG") or Path(sys.argv[1]).with_name("settings.local.yaml"))
server = dict(config.get("server") or {})
if local.is_file():
    server.update(((yaml.safe_load(local.read_text(encoding="utf-8")) or {}).get("server")) or {})
print(str(server.get(sys.argv[2], sys.argv[3])).lower())' "$CONFIG_FILE" "$1" "$2"
}
data_dir() {  # paths.data_dir, settings.local.yaml over settings.yaml (relative paths are relative to the project)
    "$PYTHON" -c '
import os, sys, yaml
from pathlib import Path
config = yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}
local = Path(os.environ.get("CARLEGID_LOCAL_CONFIG") or Path(sys.argv[1]).with_name("settings.local.yaml"))
paths = dict(config.get("paths") or {})
if local.is_file():
    paths.update(((yaml.safe_load(local.read_text(encoding="utf-8")) or {}).get("paths")) or {})
path = Path(os.path.expanduser(str(paths.get("data_dir", "data"))))
print(path if path.is_absolute() else (Path(sys.argv[2]) / path).resolve())' "$CONFIG_FILE" "$PROJECT_DIR"
}
DATA_DIR="$(data_dir)"
RUN_DIR="$DATA_DIR/run"
LOG_DIR="$DATA_DIR/logs"
mkdir -p "$RUN_DIR" "$LOG_DIR"
ENGINE_PORT="$(read_setting engine_port 8780)"
INTERFACE_PORT="$(read_setting interface_port 8781)"
LAN_ACCESS="$(read_setting lan_access false)"
SCHEME="http"
if [ "$LAN_ACCESS" = "true" ] && [ "$(read_setting https true)" = "true" ]; then
    SCHEME="https"
    # Self-signed HTTPS certificate (created or updated when the addresses of the computer change)
    (cd "$PROJECT_DIR" && "$PYTHON" -m engine.core.platform.tls)
fi

is_running() {  # name: the PID file names a live process that is really that CarlEgid process
    local pid pattern cmdline
    pid="$(cat "$RUN_DIR/$1.pid" 2>/dev/null || true)"
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    case "$1" in engine) pattern="engine.main" ;; *) pattern="serve_interface.py" ;; esac
    kill -0 "$pid" 2>/dev/null || return 1
    if [ -r "/proc/$pid/cmdline" ]; then
        cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
    else
        cmdline="$(ps -p "$pid" -o command= 2>/dev/null || true)"     # systems without /proc (macOS)
    fi
    case "$cmdline" in *"$pattern"*) return 0 ;; esac
    return 1                                       # stale PID file: the PID now belongs to another process
}

start_process() {  # name, command...
    local name="$1"; shift
    if is_running "$name"; then
        echo "  $name already running (PID $(cat "$RUN_DIR/$name.pid"))"
        return
    fi
    # exec: the saved PID is the one of the Python process (not of a subshell)
    (cd "$PROJECT_DIR" && exec nohup "$@" >> "$LOG_DIR/$name.log" 2>&1) &
    echo $! > "$RUN_DIR/$name.pid"
    echo "  $name started (PID $(cat "$RUN_DIR/$name.pid")), log: $LOG_DIR/$name.log"
}

wait_for_url() {
    for _ in $(seq 1 60); do
        curl -sfk "$1" >/dev/null 2>&1 && return 0
        sleep 0.5
    done
    return 1
}

echo "Starting CarlEgid..."
start_process engine "$PYTHON" -m engine.main
start_process interface "$PYTHON" interface/serve_interface.py

if wait_for_url "$SCHEME://127.0.0.1:$ENGINE_PORT/api/health"; then
    echo "  engine answering on $SCHEME://127.0.0.1:$ENGINE_PORT (components: $SCHEME://127.0.0.1:$ENGINE_PORT/api/ready)"
else
    echo "  WARNING: the engine is not responding, check $LOG_DIR/engine.log"
fi
wait_for_url "$SCHEME://127.0.0.1:$INTERFACE_PORT/" || true

URL="$SCHEME://127.0.0.1:$INTERFACE_PORT"
echo "CarlEgid is ready: $URL"
# Addresses of this computer: `hostname -I` on Linux; macOS has no -I, its interfaces are asked one by one
local_addresses() {
    if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
        for interface in en0 en1 en2; do ipconfig getifaddr "$interface" 2>/dev/null || true; done
    else
        hostname -I 2>/dev/null || true
    fi
}
if [ "$LAN_ACCESS" = "true" ]; then
    for ip in $(local_addresses); do
        case "$ip" in 192.168.*|10.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*)
            [ "${ip#172.17.}" = "$ip" ] && echo "  from the other devices on the network: $SCHEME://$ip:$INTERFACE_PORT";;
        esac
    done
fi
if [ "${1:-}" != "--no-browser" ]; then
    # With the local owner proof on (server.local_owner_proof) the address carries a one-time code for this browser
    # (engine/app/launch.py url); otherwise it is the address above
    OPEN_URL="$(cd "$PROJECT_DIR" && "$PYTHON" -m engine.launch url 2>/dev/null || true)"
    [ -n "$OPEN_URL" ] || OPEN_URL="$URL"
    if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
        open "$OPEN_URL" >/dev/null 2>&1 || true            # macOS: the default browser
    else
        xdg-open "$OPEN_URL" >/dev/null 2>&1 || true
    fi
fi
