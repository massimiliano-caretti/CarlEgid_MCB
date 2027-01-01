#!/usr/bin/env bash
# =====================================================================
#  Install CarlEgid (Linux, macOS): one command, one question.
#      LINUX/install.sh              the plan, one question, then everything
#      LINUX/install.sh --yes        no question
#      LINUX/install.sh --dry-run    only the plan
#  On macOS you can also double-click "MAC_OS/Install CarlEgid.command".
#  It finds conda (or installs Miniforge into ~/miniforge3, no administrator rights), then hands over to
#  scripts/install/setup_carlegid.py, the same installer on every system. Run it again to repair or update.
# =====================================================================
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
YES=0; DRY=0
for arg in "$@"; do
    case "$arg" in --yes|-y) YES=1 ;; --dry-run) DRY=1 ;; esac
done

find_conda() {
    for candidate in "${CONDA_EXE:-}" "$(command -v conda 2>/dev/null || true)" "$(command -v mamba 2>/dev/null || true)" \
                     "$HOME/miniforge3/bin/conda" "$HOME/mambaforge/bin/conda" "$HOME/miniconda3/bin/conda" \
                     "$HOME/anaconda3/bin/conda" "/opt/homebrew/Caskroom/miniforge/base/bin/conda"; do
        if [ -n "$candidate" ] && [ -x "$candidate" ]; then echo "$candidate"; return 0; fi
    done
    return 1
}

CONDA="$(find_conda || true)"
if [ -z "$CONDA" ]; then
    system="$(uname -s)"; machine="$(uname -m)"
    [ "$system" = "Darwin" ] && system="MacOSX"
    url="https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-$system-$machine.sh"
    echo "CarlEgid will install, for you only and without administrator rights:"
    echo "  - Miniforge (Python and its package manager, about 0.1 GB, free and open source) into $HOME/miniforge3;"
    echo "  - then its own Python environments, Ollama when missing, an AI model that fits this computer, and"
    echo "    its icon; the full list with every size is shown next. Your files are never touched."
    if [ "$DRY" -eq 1 ]; then
        echo "(dry run: Miniforge would be downloaded from $url)"
        exec python3 "$ROOT/scripts/install/setup_carlegid.py" --dry-run --conda conda "$@"
    fi
    if [ "$YES" -eq 0 ]; then
        read -r -p "Install CarlEgid? [Y/n] " answer || answer="n"
        case "${answer:-y}" in [Yy]*|[Ss]*) ;; *) echo "Nothing was changed."; exit 1 ;; esac
        set -- "$@" --yes                         # one question only: the plan below goes ahead
    fi
    installer="$(mktemp -t miniforge.XXXXXX).sh"
    fetch() { if command -v curl >/dev/null; then curl -fsSL "$1" -o "$2"; else wget -qO "$2" "$1"; fi; }
    fetch "$url" "$installer"
    # the SHA-256 GitHub lists for that release file (the API's "digest" of the asset)
    fetch "https://api.github.com/repos/conda-forge/miniforge/releases/latest" "$installer.json"
    expected="$(awk -v name="\"Miniforge3-$system-$machine.sh\"" 'index($0, "\"name\": " name) {found=1}
        found && /"digest":/ {sub(/.*sha256:/, ""); sub(/".*/, ""); print; exit}' "$installer.json")"
    if command -v sha256sum >/dev/null; then actual="$(sha256sum "$installer" | awk '{print $1}')"
    else actual="$(shasum -a 256 "$installer" | awk '{print $1}')"; fi
    if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
        rm -f "$installer" "$installer.json"
        echo "The Miniforge download does not match its published SHA-256: nothing was installed." >&2
        exit 1
    fi
    rm -f "$installer.json"
    bash "$installer" -b -p "$HOME/miniforge3"
    rm -f "$installer"
    CONDA="$HOME/miniforge3/bin/conda"
fi

BASE="$("$CONDA" info --base 2>/dev/null || dirname "$(dirname "$CONDA")")"
exec "$BASE/bin/python" "$ROOT/scripts/install/setup_carlegid.py" --conda "$CONDA" "$@"
