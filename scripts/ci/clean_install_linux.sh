#!/usr/bin/env bash
# =====================================================================
#  A clean-machine Linux install, scripted (INST-CLEAN): a fresh Ubuntu container, a non-root user with sudo,
#  then, as that user, exactly what a new user does:
#    ./install.sh --yes --no-models --no-llamacpp --no-start
#  then the engine is started, its /api/health must answer, and CarlEgid is removed again; whatever the install
#  left in the user's home after the removal is listed (it must be nothing).
#    scripts/ci/clean_install_linux.sh --dry-run      the plan: the image, every command, the downloads; runs nothing
#    scripts/ci/clean_install_linux.sh --run          the real trial (downloads: needs the owner's yes)
#  Options: --image IMAGE (default ubuntu:24.04), --keep (leave the container for a look), --log DIR.
#  A live trial launched by the owner, never by CI: --run downloads the image (~0.03 GB), apt packages (~0.1 GB),
#  Miniforge (~0.1 GB), Ollama (~1.5 GB) and the hash-locked Python packages (several GB). Expected duration:
#  25-45 minutes. Needs Docker. It never touches a running CarlEgid: the container has its own network namespace
#  and publishes no port, the source is a `git archive` of HEAD copied in (the checkout and its data/ are never
#  mounted), and the container is removed at the end unless --keep.
# =====================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DOCKER="${CARLEGID_DOCKER:-docker}"
IMAGE="ubuntu:24.04"
MODE=""
KEEP=0
LOG_DIR=""
NAME="carlegid-clean-install-$$"
INSTALL_FLAGS=(--yes --no-models --no-llamacpp --no-start)
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) MODE=dry ;;
        --run) MODE=run ;;
        --image) IMAGE="${2:?--image needs a value}"; shift ;;
        --keep) KEEP=1 ;;
        --log) LOG_DIR="${2:?--log needs a folder}"; shift ;;
        -h|--help) sed -n '3,15p' "${BASH_SOURCE[0]}" | sed 's/^#  \{0,1\}//'; exit 0 ;;
        *) echo "clean_install_linux: unknown option $1" >&2; exit 2 ;;
    esac
    shift
done
if [ -z "$MODE" ]; then
    echo "clean_install_linux: say --dry-run (the plan) or --run (the real trial, it downloads)" >&2
    exit 2
fi

# --- what runs inside the container, as root, then as the user "tester" -----------------------------------------
read -r -d '' AS_ROOT <<'ROOTSCRIPT' || true
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends ca-certificates curl git sudo bzip2 python3 procps >/dev/null
useradd --create-home --shell /bin/bash tester
echo 'tester ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/tester && chmod 440 /etc/sudoers.d/tester
mkdir -p /home/tester/CarlEgid && tar -xf /tmp/source.tar -C /home/tester/CarlEgid && rm /tmp/source.tar
chown -R tester:tester /home/tester/CarlEgid
ROOTSCRIPT

read -r -d '' AS_USER <<'USERSCRIPT' || true
set -uo pipefail
cd "$HOME"
step() { printf '\n=== %s (%s)\n' "$1" "$(date +%T)"; }
seconds() { echo $(( $(date +%s) - $1 )); }
fail() { echo "RESULT install=$INSTALL health=$HEALTH uninstall=$UNINSTALL leftovers=$LEFTOVERS reason=$1"; exit 1; }
INSTALL=not-run; HEALTH=not-run; UNINSTALL=not-run; LEFTOVERS=not-measured
find "$HOME" -mindepth 1 -not -path "$HOME/CarlEgid*" | sort > /tmp/home-before.txt

step "install: ./install.sh __FLAGS__"
t=$(date +%s)
if (cd CarlEgid && ./install.sh __FLAGS__); then INSTALL="ok:$(seconds "$t")s"; else INSTALL="failed:$(seconds "$t")s"; fail install; fi

step "health: start the engine, GET /api/health"
t=$(date +%s)
port="$(sed -n 's/^  engine_port: *\([0-9]*\).*/\1/p' CarlEgid/config/settings.yaml | head -n 1)"
CarlEgid/scripts/launch/start_carlegid.sh --no-browser >/tmp/start.log 2>&1 || true
HEALTH="failed:no-answer-in-120s"
for _ in $(seq 1 60); do
    if curl -fsS --max-time 3 "http://127.0.0.1:${port:-8780}/api/health" >/dev/null 2>&1; then
        HEALTH="ok:$(seconds "$t")s"; break
    fi
    sleep 2
done
case "$HEALTH" in ok:*) ;; *) tail -n 40 /tmp/start.log; ls CarlEgid/data/logs 2>/dev/null; fail health ;; esac

step "uninstall: stop, remove the command, the icons, the environments, Miniforge and the folder"
t=$(date +%s)
CarlEgid/scripts/launch/stop_carlegid.sh --force || true
rm -f "$HOME/.local/bin/carlegid" "$HOME/.local/share/applications/carlegid.desktop" \
      "$HOME/.config/autostart/carlegid-engine.desktop" "$HOME/Desktop/carlegid.desktop"
"$HOME/miniforge3/bin/conda" env remove -y -q -n chatbot_llm >/dev/null 2>&1 || true
"$HOME/miniforge3/bin/conda" env remove -y -q -n chatbot_agent >/dev/null 2>&1 || true
rm -rf "$HOME/miniforge3" "$HOME/CarlEgid"
UNINSTALL="ok:$(seconds "$t")s"

step "leftovers: what the install added to the home and the removal did not take away"
find "$HOME" -mindepth 1 | sort > /tmp/home-after.txt
comm -13 /tmp/home-before.txt /tmp/home-after.txt > /tmp/leftovers.txt
LEFTOVERS="$(wc -l < /tmp/leftovers.txt)"
head -n 50 /tmp/leftovers.txt
echo "RESULT install=$INSTALL health=$HEALTH uninstall=$UNINSTALL leftovers=$LEFTOVERS reason=none"
[ "$LEFTOVERS" -eq 0 ]
USERSCRIPT
AS_USER="${AS_USER//__FLAGS__/${INSTALL_FLAGS[*]}}"

if [ "$MODE" = dry ]; then
    echo "clean_install_linux --dry-run: nothing is downloaded, no container is started."
    echo "image:      $IMAGE (fresh, removed at the end$([ "$KEEP" -eq 1 ] && echo ', kept: --keep'))"
    echo "docker:     $(command -v "$DOCKER" >/dev/null 2>&1 && echo "found ($DOCKER)" || echo "MISSING ($DOCKER): --run would stop here")"
    echo "source:     git archive HEAD ($(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo 'not a git checkout')), copied in, never mounted"
    echo "network:    the container's own (downloads); no port published, the host's CarlEgid ports untouched"
    echo "downloads:  image ~0.03 GB, apt ~0.1 GB, Miniforge ~0.1 GB, Ollama ~1.5 GB, Python packages several GB"
    echo "duration:   25-45 minutes (estimate, never measured)"
    echo
    echo "--- 1. as root ---"
    echo "$AS_ROOT"
    echo
    echo "--- 2. as the user tester (sudo without password, as on a personal computer) ---"
    echo "$AS_USER"
    exit 0
fi

command -v "$DOCKER" >/dev/null 2>&1 || { echo "clean_install_linux: $DOCKER not found" >&2; exit 2; }
WORK="$(mktemp -d)"
LOG_DIR="${LOG_DIR:-$WORK}"
mkdir -p "$LOG_DIR"
cleanup() {
    if [ "$KEEP" -eq 0 ]; then "$DOCKER" rm -f "$NAME" >/dev/null 2>&1 || true; fi
    rm -f "$WORK/source.tar"
}
trap cleanup EXIT
git -C "$ROOT" archive --format=tar -o "$WORK/source.tar" HEAD
"$DOCKER" run -d --name "$NAME" "$IMAGE" sleep infinity >/dev/null
"$DOCKER" cp "$WORK/source.tar" "$NAME:/tmp/source.tar"
"$DOCKER" exec "$NAME" bash -c "$AS_ROOT" 2>&1 | tee "$LOG_DIR/root.log"
set +e
"$DOCKER" exec -u tester -e HOME=/home/tester -w /home/tester "$NAME" bash -c "$AS_USER" 2>&1 | tee "$LOG_DIR/user.log"
status="${PIPESTATUS[0]}"
set -e
echo "clean_install_linux: logs in $LOG_DIR; $(grep '^RESULT' "$LOG_DIR/user.log" | tail -n 1 || echo 'RESULT missing')"
exit "$status"
