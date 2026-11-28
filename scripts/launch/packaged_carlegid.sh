#!/usr/bin/env bash
# =====================================================================
#  The `carlegid` command of a packaged install (the Homebrew formula, scripts/install/homebrew): the release tree
#  is CARLEGID_HOME (read-only for CarlEgid), its Python CARLEGID_PYTHON (both set by the formula). Data and local
#  settings live in CARLEGID_STATE, default ~/Library/Application Support/CarlEgid on macOS and
#  ${XDG_DATA_HOME:-~/.local/share}/carlegid elsewhere, so an upgrade or an uninstall never touches them:
#  the first run writes CARLEGID_STATE/settings.local.yaml with paths.data_dir there (CARLEGID_LOCAL_CONFIG wins).
#  Then it runs the terminal client: carlegid open | start | stop | status | ask | chat | doctor ...
# =====================================================================
set -euo pipefail

CARLEGID_HOME="${CARLEGID_HOME:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")")/../.." && pwd)}"
if [ -z "${CARLEGID_STATE:-}" ]; then
    if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
        CARLEGID_STATE="$HOME/Library/Application Support/CarlEgid"
    else
        CARLEGID_STATE="${XDG_DATA_HOME:-$HOME/.local/share}/carlegid"
    fi
fi
CARLEGID_PYTHON="${CARLEGID_PYTHON:-$CARLEGID_HOME/venv/bin/python}"
if [ ! -x "$CARLEGID_PYTHON" ]; then
    echo "CarlEgid's Python was not found ($CARLEGID_PYTHON): reinstall the package, or set CARLEGID_PYTHON." >&2
    exit 1
fi
export CARLEGID_LOCAL_CONFIG="${CARLEGID_LOCAL_CONFIG:-$CARLEGID_STATE/settings.local.yaml}"
if [ ! -f "$CARLEGID_LOCAL_CONFIG" ]; then
    mkdir -p "$(dirname "$CARLEGID_LOCAL_CONFIG")" "$CARLEGID_STATE/data"
    data="${CARLEGID_STATE//\\/\\\\}/data"; data="${data//\"/\\\"}"        # a double-quoted YAML string
    printf '# CarlEgid local settings of this computer (written once by packaged_carlegid.sh; yours to edit)\npaths:\n  data_dir: "%s"\n' \
        "$data" > "$CARLEGID_LOCAL_CONFIG"
fi
export CARLEGID_HOME CARLEGID_PYTHON CARLEGID_STATE
export PYTHONPATH="$CARLEGID_HOME/integrations/cli${PYTHONPATH:+:$PYTHONPATH}"
exec "$CARLEGID_PYTHON" -m carlegid_cli "$@"
