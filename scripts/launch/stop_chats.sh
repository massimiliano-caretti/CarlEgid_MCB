#!/usr/bin/env bash
# =====================================================================
#  Stops every chat turn running now (every user's), CarlEgid itself keeps running:
#  python -m engine.app.stop_chats (POST /api/chat-active/all/stop, the owner from this computer).
#  CARLEGID_CONFIG selects another configuration, as for stop_carlegid.sh.
# =====================================================================
set -uo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# the installer's choice (.carlegid-python, scripts/install/setup_carlegid.py), else the usual Miniforge environment
PYTHON="${CARLEGID_PYTHON:-$(head -n 1 "$PROJECT_DIR/.carlegid-python" 2>/dev/null || echo "$HOME/miniforge3/envs/chatbot_llm/bin/python")}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"
cd "$PROJECT_DIR" && exec "$PYTHON" -m engine.app.stop_chats
