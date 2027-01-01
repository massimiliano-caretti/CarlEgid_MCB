#!/usr/bin/env bash
# =====================================================================
#  Declarative install of CarlEgid's Python environments (Linux / macOS):
#    1. the conda environments from requirements/*.conda.yml (engine "chatbot_llm", agent "chatbot_agent"),
#       created when missing, left as they are when present;
#    2. the exact versions of requirements/<set>.lock.txt installed into each (--hashes: the hash-locked copies
#       <set>.hashes.txt with --require-hashes, when they exist); --dev adds requirements/dev.lock.txt to the engine;
#    3. the optional system programs: found / missing (CarlEgid never installs them).
#  --profile minimal | coding installs only that profile's packages into the engine environment (I217 M6): the lock
#  group requirements/engine-<profile>.lock.txt (scripts/install/profile_locks.py); full (the default) is engine.lock.txt.
#  The profile itself is chosen in config/settings.local.yaml (features: profile: <name>).
#  No model, voice or browser is downloaded (Ollama models, Piper voices, ComfyUI checkpoints are the owner's choice:
#  README "Requirements"). No version is changed: the locks are the versions known to work.
#
#  Usage: scripts/install/install_engine.sh [--dry-run] [--dev] [--hashes] [--engine-only] [--profile NAME]
#    --dry-run      print the commands, run nothing
#  Conda: $CONDA_EXE, else conda / mamba on the PATH, else ~/miniforge3/bin/conda.
# =====================================================================
set -euo pipefail
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REQ="$PROJECT_DIR/requirements"
DRY=0; DEV=0; HASHES=0; SETS=(engine agent); PROFILE=full; NEXT_PROFILE=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY=1 ;;
        --dev) DEV=1 ;;
        --hashes) HASHES=1 ;;
        --engine-only) SETS=(engine) ;;
        --profile=*) PROFILE="${arg#--profile=}" ;;
        --profile) NEXT_PROFILE=1; continue ;;
        -h|--help) sed -n '2,17p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) if [ "${NEXT_PROFILE:-0}" -eq 1 ]; then PROFILE="$arg"; else echo "Unknown option: $arg" >&2; exit 2; fi ;;
    esac
    NEXT_PROFILE=0
done
case "$PROFILE" in
    full|minimal|coding) ;;
    *) echo "Unknown profile: $PROFILE (full, minimal or coding)" >&2; exit 2 ;;
esac

run() {                                   # prints the command; runs it unless --dry-run
    echo "+ $*"
    if [ "$DRY" -eq 0 ]; then "$@"; fi
}

CONDA="${CONDA_EXE:-}"
[ -n "$CONDA" ] || CONDA="$(command -v conda || command -v mamba || true)"
[ -n "$CONDA" ] || { [ -x "$HOME/miniforge3/bin/conda" ] && CONDA="$HOME/miniforge3/bin/conda"; } || true
if [ -z "$CONDA" ]; then
    if [ "$DRY" -eq 1 ]; then
        CONDA="conda"
        echo "(conda not found: the plan below uses 'conda')"
    else
        echo "conda / mamba not found: install Miniforge (https://github.com/conda-forge/miniforge), then run this again." >&2
        exit 2
    fi
fi

env_name() {                              # the "name:" line of a conda.yml
    sed -n 's/^name:[[:space:]]*//p' "$1" | head -n 1
}

env_python() {                            # the Python of a conda environment (by name)
    local base
    base="$("$CONDA" info --base 2>/dev/null || echo "$HOME/miniforge3")"
    echo "$base/envs/$1/bin/python"
}

for set in "${SETS[@]}"; do
    yml="$REQ/$set.conda.yml"
    name="$(env_name "$yml")"
    echo "== $set environment: $name ($yml)"
    if "$CONDA" env list 2>/dev/null | awk '{print $1}' | grep -qx "$name"; then
        echo "   already present: left as it is"
    else
        run "$CONDA" env create -f "$yml"
    fi
    python="$(env_python "$name")"
    group="$set"
    if [ "$set" = engine ] && [ "$PROFILE" != full ]; then
        group="engine-$PROFILE"           # the profile's lock group (I217 M6)
        echo "   profile $PROFILE: set it in config/settings.local.yaml (features: profile: $PROFILE)"
    fi
    lock="$REQ/$group.lock.txt"
    if [ "$HASHES" -eq 1 ] && [ -f "$REQ/$group.hashes.txt" ]; then
        run "$python" -m pip install --require-hashes --no-deps -r "$REQ/$group.hashes.txt"
    else
        run "$python" -m pip install -r "$lock"
    fi
    if [ "$set" = engine ] && [ "$DEV" -eq 1 ]; then
        run "$python" -m pip install -r "$REQ/dev.lock.txt"
    fi
done

echo "== Optional system programs (CarlEgid never installs them; the doctor lists them too: Settings > Health)"
BASE="$("$CONDA" info --base 2>/dev/null || echo "$HOME/miniforge3")"
for program in ollama rg bwrap git node pandoc ffmpeg fluidsynth djvutxt dot lilypond readpst blender; do
    found="$(command -v "$program" 2>/dev/null || true)"
    for env in chatbot_llm chatbot_agent carlegid_tools; do      # where CarlEgid looks after the PATH
        [ -n "$found" ] || { [ -x "$BASE/envs/$env/bin/$program" ] && found="$BASE/envs/$env/bin/$program"; } || true
    done
    if [ -n "$found" ]; then
        printf '   found    %-12s %s\n' "$program" "$found"
    else
        printf '   missing  %s\n' "$program"
    fi
done
echo "Models are not downloaded by this script: choose and pull them yourself (README \"Requirements\")."
