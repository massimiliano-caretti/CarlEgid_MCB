#!/usr/bin/env bash
# =====================================================================
#  Release gate of the coding benchmark (To-do list 2, C8): the whole suite three times, compared with the
#  previous release label, and the overall pass rate above the threshold. Exit code 1 on any gate failure.
#
#  Usage: scripts/release/release_gate.sh <label> [baseline-label] [min-pass-rate]
#    label             the label recorded for this run (e.g. release-2026.10)
#    baseline-label    the label to compare with (default: none)
#    min-pass-rate     overall pass rate required, 0-1 (default 0.7)
#  Needs a free GPU and nobody using CarlEgid (the benchmark refuses a busy GPU). ~10-14 h with 3 repeats.
# =====================================================================
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${CARLEGID_PYTHON:-$HOME/miniforge3/envs/chatbot_llm/bin/python}"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3 || echo python3)"   # no such environment: the python3 of the PATH
LABEL="${1:?label}"
BASELINE="${2:-}"
MIN_RATE="${3:-0.7}"
REPORT="$PROJECT_DIR/data/bench/release_${LABEL}.html"
ARGS=(--suite all --repeat 3 --label "$LABEL" --gate-pass-rate "$MIN_RATE" --html "$REPORT")
if [ -n "$BASELINE" ]; then ARGS+=(--baseline "$BASELINE" --gate); fi
cd "$PROJECT_DIR"
"$PYTHON" scripts/bench/run_coding_bench.py "${ARGS[@]}"
echo "Release gate passed for $LABEL (report: $REPORT)"
