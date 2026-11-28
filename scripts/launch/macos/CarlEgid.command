#!/bin/bash
# CarlEgid on macOS (double-click in Finder): starts CarlEgid when needed and opens it in an app window.
# Other commands from a terminal:  scripts/launch/macos/CarlEgid.command [start|stop|open|status] [--no-browser]
# Python: CARLEGID_PYTHON, else the conda environment "chatbot_llm" in the usual places, else python3.
# Written for the system bash 3.2 of macOS.
PROJECT_DIR="$(cd "$(dirname "$0")/../../.." && pwd)"   # scripts/launch/macos -> the repository root
PYTHON="${CARLEGID_PYTHON:-}"
if [ -z "$PYTHON" ]; then
    for base in "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/opt/miniconda3" \
                "/opt/homebrew/Caskroom/miniforge/base" "/opt/homebrew/Caskroom/miniconda/base"; do
        if [ -x "$base/envs/chatbot_llm/bin/python" ]; then PYTHON="$base/envs/chatbot_llm/bin/python"; break; fi
    done
fi
[ -n "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"
cd "$PROJECT_DIR" || exit 1
exec "$PYTHON" -m engine.launch "${1:-open}" "${@:2}"
