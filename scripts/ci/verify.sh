#!/usr/bin/env bash
# =====================================================================
#  Local verification pipeline of CarlEgid (no hosted CI): stage 1 fast offline gate, stage 2 full suite in shards
#  compared with the last recorded run, stage 3 benchmarks only when asked. The logic is scripts/ci/verify.py;
#  each run writes data/ci/<commit>-<env-hash>.json.
#
#  Usage: scripts/ci/verify.sh [--stage all|fast|suite|bench] [--shards N] [--jobs N] [--only PATTERN]
#                              [--baseline FILE] [--fresh] [-- <release_gate arguments>]
#  The engine's Python: $CARLEGID_PYTHON, else ~/miniforge3/envs/chatbot_llm, else python3 of the PATH.
#  Nothing is installed or downloaded; no model is called (except stage 3, which needs a free GPU).
# =====================================================================
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${CARLEGID_PYTHON:-$HOME/miniforge3/envs/chatbot_llm/bin/python}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"
cd "$PROJECT_DIR"
exec "$PYTHON" scripts/ci/verify.py "$@"
