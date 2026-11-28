#!/usr/bin/env bash
# =====================================================================
#  Stops CarlEgid (engine and interface) using the PIDs in <data_dir>/run/.
#  ComfyUI, if started by the engine, is closed by the engine itself.
#  Waits for each process to exit (CARLEGID_STOP_TIMEOUT seconds, default 30),
#  then forces it: `stop && start` never runs two engines at the same time.
#  CARLEGID_CONFIG selects another configuration (e.g. a staging copy with its own data folder).
#  Refused (exit 3) while a chat turn runs or a person sleeps or rests in her night
#  (python -m engine.app.stop_guard); --force or CARLEGID_STOP_FORCE=1 stops anyway.
# =====================================================================
set -uo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# the installer's choice (.carlegid-python, scripts/install/setup_carlegid.py), else the usual Miniforge environment
PYTHON="${CARLEGID_PYTHON:-$(head -n 1 "$PROJECT_DIR/.carlegid-python" 2>/dev/null || echo "$HOME/miniforge3/envs/chatbot_llm/bin/python")}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"   # no such environment: the python3 of the PATH
CONFIG_FILE="${CARLEGID_CONFIG:-$PROJECT_DIR/config/settings.yaml}"
case "$CONFIG_FILE" in /*) ;; *) CONFIG_FILE="$PWD/$CONFIG_FILE" ;; esac
STOP_TIMEOUT="${CARLEGID_STOP_TIMEOUT:-30}"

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
print(path if path.is_absolute() else (Path(sys.argv[2]) / path).resolve())' "$CONFIG_FILE" "$PROJECT_DIR" 2>/dev/null \
        || echo "$PROJECT_DIR/data"
}
RUN_DIR="$(data_dir)/run"

is_carlegid_process() {  # name pid: alive AND really that CarlEgid process (a stale PID may have been reused)
    local name="$1" pid="$2" pattern cmdline
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    case "$name" in engine) pattern="engine.main" ;; *) pattern="serve_interface.py" ;; esac
    kill -0 "$pid" 2>/dev/null || return 1
    if [ -r "/proc/$pid/cmdline" ]; then
        cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)"
    else
        cmdline="$(ps -p "$pid" -o command= 2>/dev/null)"       # systems without /proc (macOS)
    fi
    case "$cmdline" in *"$pattern"*) return 0 ;; esac
    return 1
}

FORCE=""
for argument in "$@"; do [ "$argument" = "--force" ] && FORCE="--force"; done
engine_pid="$(cat "$RUN_DIR/engine.pid" 2>/dev/null || true)"
if is_carlegid_process engine "$engine_pid"; then
    # Every stop through one guard: only its "busy" answer (3) refuses; a guard that cannot run lets the stop go on
    (cd "$PROJECT_DIR" && "$PYTHON" -m engine.app.stop_guard $FORCE)
    [ "$?" -eq 3 ] && exit 3
fi

for name in interface engine; do
    pid_file="$RUN_DIR/$name.pid"
    pid="$(cat "$pid_file" 2>/dev/null || true)"
    if is_carlegid_process "$name" "$pid"; then
        kill "$pid" 2>/dev/null
        waited=0
        while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt $((STOP_TIMEOUT * 4)) ]; do
            sleep 0.25
            waited=$((waited + 1))
        done
        if kill -0 "$pid" 2>/dev/null; then
            kill -KILL "$pid" 2>/dev/null
            for _ in $(seq 1 50); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
            echo "$name did not stop within ${STOP_TIMEOUT}s: killed"
        else
            echo "$name stopped"
        fi
    elif [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        echo "$name was not running (PID $pid now belongs to another process: left alone)"
    else
        echo "$name was not running"
    fi
    rm -f "$pid_file"
done
