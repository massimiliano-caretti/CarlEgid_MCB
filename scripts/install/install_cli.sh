#!/usr/bin/env bash
# =====================================================================
#  Installs the `carlegid` terminal command: a launcher in ~/.local/bin
#  that runs the CLI (integrations/cli/carlegid_cli) with CarlEgid's Python.
#  Usage:  scripts/install/install_cli.sh            (installs)
#          scripts/install/install_cli.sh --remove   (removes)
#  Then:   carlegid ask "question" | carlegid chat | carlegid run --project PATH "task"
#          carlegid start | stop | open | status   (this engine folder's launchers)
# =====================================================================
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# the installer's choice (.carlegid-python, scripts/install/setup_carlegid.py), else the usual Miniforge environment
PYTHON="${CARLEGID_PYTHON:-$(head -n 1 "$PROJECT_DIR/.carlegid-python" 2>/dev/null || echo "$HOME/miniforge3/envs/chatbot_llm/bin/python")}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"   # no such environment: the python3 of the PATH
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/carlegid"

if [ "${1:-}" = "--remove" ]; then
    rm -f "$LAUNCHER"
    echo "carlegid command removed."
    exit 0
fi

mkdir -p "$BIN_DIR"
# %q: the launcher stays valid when the project path holds spaces, quotes or "$" (it is shell code, not text)
{
    printf '#!/usr/bin/env bash\n'
    printf '# CarlEgid terminal client (created by scripts/install/install_cli.sh of %s)\n' "$PROJECT_DIR"
    printf 'export PYTHONPATH=%q"${PYTHONPATH:+:$PYTHONPATH}"\n' "$PROJECT_DIR/integrations/cli"
    printf 'exec %q -m carlegid_cli "$@"\n' "$PYTHON"
} > "$LAUNCHER"
chmod +x "$LAUNCHER"
# The engine folder of `carlegid start | stop | open | status`: "engine_dir" of the CLI configuration
# (~/.config/carlegid/cli.json or CARLEGID_CLI_CONFIG, private, its other keys kept); CARLEGID_HOME overrides it
PYTHONPATH="$PROJECT_DIR/integrations/cli" "$PYTHON" -c '
import sys
from carlegid_cli.client import load_cli_config, save_cli_config
config = load_cli_config()
config["engine_dir"] = sys.argv[1]
save_cli_config(config)' "$PROJECT_DIR"
echo "Installed: $LAUNCHER (engine folder: $PROJECT_DIR)"
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Note: $BIN_DIR is not in PATH; add it, e.g. in ~/.profile: export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
