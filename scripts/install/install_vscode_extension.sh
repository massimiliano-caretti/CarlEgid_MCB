#!/usr/bin/env bash
# =====================================================================
#  Installs the CarlEgid extension in VS Code (no build step and no dependencies are needed), or removes it.
#  The same install as Settings > Integrations > "CarlEgid in VS Code": engine/integrations/vscode_extension.py
#  packs the extension into a .vsix with this engine's ports inside (so its "auto" address finds THIS engine)
#  and installs it with VS Code's `code` command; without `code` (older VS Code) it copies the folder.
#  CARLEGID_VSCODE_CLI picks the command (empty = always copy). Then in VS Code, if a window was open:
#  Ctrl+Shift+P -> "Developer: Reload Window".
#  Usage: scripts/install/install_vscode_extension.sh [--remove]
# =====================================================================
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${CARLEGID_PYTHON:-$HOME/miniforge3/envs/chatbot_llm/bin/python}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"
cd "$PROJECT_DIR"
exec "$PYTHON" -m engine.integrations.vscode_extension "$@"
