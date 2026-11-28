#!/usr/bin/env bash
# =====================================================================
#  Recommended Ollama settings for CarlEgid, whatever the installation:
#    OLLAMA_FLASH_ATTENTION=1     less memory and more speed on long contexts
#    OLLAMA_KV_CACHE_TYPE=q8_0    8-bit context cache: about half the memory,
#                                 so the same VRAM holds almost twice the context
#    OLLAMA_KEEP_ALIVE=30m        models stay loaded between requests
#    OLLAMA_MAX_LOADED_MODELS=2   main model + a small helper model at most
#    OLLAMA_NUM_PARALLEL=1        one request at a time per model: the context
#                                 cache is not multiplied by parallel slots
#
#  The script finds how Ollama runs and applies the settings in the right place:
#    systemd service   drop-in /etc/systemd/system/<unit>.d/carlegid.conf (root)
#    systemd --user    drop-in ~/.config/systemd/user/<unit>.d/carlegid.conf
#    snap              snap set ollama ... (root; the snap restarts itself)
#    docker            prints the -e flags / compose lines (a container is recreated, not edited)
#    macOS app         launchctl setenv (then quit and reopen Ollama)
#    Windows           setx (then quit Ollama from the tray and start it again)
#    `ollama serve`    prints the environment to start it with
#  It never calls sudo: when root is needed it prints the exact command to run.
#
#  Usage:  scripts/install/ollama_tuning.sh [--dry-run] [--revert] [--method M]
#                                   [--keep-alive 30m] [--max-loaded 2] [--parallel 1]
#          --dry-run   show what would be done, change nothing
#          --revert    remove the settings written by this script
#          --method    force the installation type: systemd, systemd-user, snap, docker,
#                      macos, windows, manual (default: detected)
#  After applying, restart CarlEgid too: it adapts the context size by itself.
# =====================================================================
set -euo pipefail

DRY_RUN=0
REVERT=0
METHOD=""
KEEP_ALIVE="30m"
MAX_LOADED="2"
PARALLEL="1"
SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
ORIGINAL_ARGS=("$@")

usage() { awk 'NR > 2 && /^# =====/ { exit } NR > 2 { sub(/^#/, ""); sub(/^  ?/, ""); print }' "$SCRIPT"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --revert|--remove) REVERT=1 ;;
        --method) METHOD="${2:?--method needs a value}"; shift ;;
        --keep-alive) KEEP_ALIVE="${2:?--keep-alive needs a value}"; shift ;;
        --max-loaded) MAX_LOADED="${2:?--max-loaded needs a value}"; shift ;;
        --parallel) PARALLEL="${2:?--parallel needs a value}"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

KEYS=(OLLAMA_FLASH_ATTENTION OLLAMA_KV_CACHE_TYPE OLLAMA_KEEP_ALIVE OLLAMA_MAX_LOADED_MODELS OLLAMA_NUM_PARALLEL)
VALUES=(1 q8_0 "$KEEP_ALIVE" "$MAX_LOADED" "$PARALLEL")
SNAP_KEYS=(flash-attention kv-cache-type keep-alive max-loaded-models num-parallel)

say() { printf '%s\n' "$*"; }
run() {
    # Prints the command; executes it unless --dry-run
    say "+ $*"
    if [ "$DRY_RUN" -eq 0 ]; then "$@"; fi
}
is_root() { [ "$(id -u 2>/dev/null || echo 1)" -eq 0 ]; }
need_root() {
    if is_root || [ "$DRY_RUN" -eq 1 ]; then return 0; fi
    say ""
    say "Root rights are needed for this installation ($1). Run:"
    # %q: the command stays valid when the path contains spaces or quotes
    say "    sudo $(printf '%q ' "$SCRIPT" ${ORIGINAL_ARGS[@]+"${ORIGINAL_ARGS[@]}"})"
    say "(preview first with: $(printf '%q' "$SCRIPT") --dry-run)"
    exit 1
}

# ---------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------
server_pid() {
    local pid
    for pid in $(pgrep -f "ollama.* serve" 2>/dev/null || true); do
        [ "$pid" = "$$" ] && continue
        echo "$pid"; return 0
    done
    return 1
}

detect_method() {
    case "$(uname -s 2>/dev/null)" in
        Darwin) echo macos; return ;;
        MINGW*|MSYS*|CYGWIN*) echo windows; return ;;
    esac
    local pid cgroup
    if pid="$(server_pid)"; then
        cgroup="$(cat "/proc/$pid/cgroup" 2>/dev/null || true)"
        case "$cgroup" in
            *snap.ollama*) echo snap; return ;;
            *docker*|*containerd*|*libpod*|*kubepods*|*lxc*) echo docker; return ;;
            *user@*.service*ollama*.service*) echo systemd-user; return ;;
            *system.slice*ollama*.service*) echo systemd; return ;;
        esac
        echo manual; return
    fi
    # Not running: look at what is installed
    if command -v snap >/dev/null 2>&1 && snap list ollama >/dev/null 2>&1; then echo snap; return; fi
    if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files ollama.service 2>/dev/null | grep -q '^ollama\.service'; then
        echo systemd; return
    fi
    if command -v systemctl >/dev/null 2>&1 && systemctl --user list-unit-files ollama.service 2>/dev/null | grep -q '^ollama\.service'; then
        echo systemd-user; return
    fi
    if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Image}}' 2>/dev/null | grep -qi ollama; then echo docker; return; fi
    echo manual
}

systemd_unit() {
    # Unit of the running server (e.g. ollama.service), else ollama.service
    local pid unit=""
    if pid="$(server_pid)"; then
        unit="$(grep -o '[A-Za-z0-9@._-]*ollama[A-Za-z0-9@._-]*\.service' "/proc/$pid/cgroup" 2>/dev/null | grep -v '^snap\.' | tail -n 1 || true)"
    fi
    echo "${unit:-ollama.service}"
}

# ---------------------------------------------------------------------
# Methods
# ---------------------------------------------------------------------
dropin_content() {
    say "# Created by CarlEgid (scripts/install/ollama_tuning.sh)"
    say "[Service]"
    local i
    for i in "${!KEYS[@]}"; do say "Environment=\"${KEYS[$i]}=${VALUES[$i]}\""; done
}

apply_systemd() {
    local scope="$1" unit dir ctl
    unit="$(systemd_unit)"
    if [ "$scope" = system ]; then
        dir="/etc/systemd/system/${unit}.d"; ctl=(systemctl)
        need_root "systemd service $unit"
    else
        dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/${unit}.d"; ctl=(systemctl --user)
    fi
    local file="$dir/carlegid.conf"
    if [ "$REVERT" -eq 1 ]; then
        run rm -f "$file"
    else
        run mkdir -p "$dir"
        say "+ write $file:"
        dropin_content | sed 's/^/    /'
        if [ "$DRY_RUN" -eq 0 ]; then dropin_content > "$file"; chmod 644 "$file"; fi
    fi
    run "${ctl[@]}" daemon-reload
    run "${ctl[@]}" restart "$unit"
}

apply_snap() {
    need_root "snap"
    local launcher="/snap/ollama/current/bin/snap_launcher.sh" i args=()
    if [ "$REVERT" -eq 1 ]; then
        run snap unset ollama "${SNAP_KEYS[@]}"
    else
        for i in "${!SNAP_KEYS[@]}"; do
            if [ -r "$launcher" ] && ! grep -q "snapctl get ${SNAP_KEYS[$i]}" "$launcher"; then
                say "Note: this snap version does not read '${SNAP_KEYS[$i]}': skipped."
                continue
            fi
            args+=("${SNAP_KEYS[$i]}=${VALUES[$i]}")
        done
        [ ${#args[@]} -gt 0 ] && run snap set ollama "${args[@]}"
        if [ -r "$launcher" ] && ! grep -Eq 'export[^#]*OLLAMA_FLASH_ATTENTION' "$launcher"; then
            say "Note: this snap reads flash-attention but may not pass it to Ollama; recent Ollama versions"
            say "      enable flash attention by themselves on supported GPUs (the 8-bit cache needs it)."
        fi
    fi
    say "The snap restarts Ollama by itself after 'snap set' / 'snap unset'."
}

apply_docker() {
    local i
    say "Ollama runs in a container: its environment is fixed when the container is created."
    if [ "$REVERT" -eq 1 ]; then
        say "Recreate the container without the -e OLLAMA_... flags (or remove them from docker-compose.yml)."
        return
    fi
    say "Recreate it with these flags (docker run):"
    for i in "${!KEYS[@]}"; do printf '    -e %s=%s' "${KEYS[$i]}" "${VALUES[$i]}"; say " \\"; done
    say "    ... (the other flags and the image, e.g. ollama/ollama, as before)"
    say "or, in docker-compose.yml under the ollama service:"
    say "    environment:"
    for i in "${!KEYS[@]}"; do say "      - ${KEYS[$i]}=${VALUES[$i]}"; done
    say "then: docker compose up -d   (models are kept in the volume)"
}

apply_macos() {
    local i
    for i in "${!KEYS[@]}"; do
        if [ "$REVERT" -eq 1 ]; then run launchctl unsetenv "${KEYS[$i]}"; else run launchctl setenv "${KEYS[$i]}" "${VALUES[$i]}"; fi
    done
    say "Quit Ollama from the menu bar and open it again to use the new settings."
    say "launchctl settings last until the next reboot: run this script again after a restart"
    say "(or, with Homebrew 'brew services', add them to the service's plist)."
}

apply_windows() {
    local i
    for i in "${!KEYS[@]}"; do
        # a variable that was never set is not an error: the others are still removed
        if [ "$REVERT" -eq 1 ]; then run reg delete 'HKCU\Environment' /v "${KEYS[$i]}" /f || true; else run setx "${KEYS[$i]}" "${VALUES[$i]}"; fi
    done
    say "Quit Ollama from the system tray and start it again (new user variables are read at start)."
}

apply_manual() {
    local i
    say "Ollama seems to be started by hand ('ollama serve') or in a way this script does not manage."
    if [ "$REVERT" -eq 1 ]; then
        say "Start it again without these variables: ${KEYS[*]}"
        return
    fi
    say "Stop it and start it again with:"
    printf '    '
    for i in "${!KEYS[@]}"; do printf '%s=%s ' "${KEYS[$i]}" "${VALUES[$i]}"; done
    say "ollama serve"
    say "(or add 'export NAME=value' lines to the script / shell profile that starts it)."
}

# ---------------------------------------------------------------------
METHOD="${METHOD:-$(detect_method)}"
say "Ollama installation: $METHOD$([ "$DRY_RUN" -eq 1 ] && echo '   (dry run: nothing is changed)')"
say "$([ "$REVERT" -eq 1 ] && echo 'Removing' || echo 'Applying'): $(for i in "${!KEYS[@]}"; do printf '%s=%s ' "${KEYS[$i]}" "${VALUES[$i]}"; done)"
case "$METHOD" in
    systemd) apply_systemd system ;;
    systemd-user) apply_systemd user ;;
    snap) apply_snap ;;
    docker) apply_docker ;;
    macos) apply_macos ;;
    windows) apply_windows ;;
    manual) apply_manual ;;
    *) echo "Unknown method: $METHOD" >&2; exit 2 ;;
esac
if [ "$DRY_RUN" -eq 0 ] && [ "$METHOD" != docker ] && [ "$METHOD" != manual ]; then
    say "Done. Restart CarlEgid too (scripts/launch/stop_carlegid.sh && scripts/launch/start_carlegid.sh)."
fi
