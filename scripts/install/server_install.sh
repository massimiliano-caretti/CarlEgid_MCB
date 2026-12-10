#!/usr/bin/env bash
# =====================================================================
#  CarlEgid on a server in one command (Docker): the engine, the web interface and, unless Ollama already runs
#  here, Ollama, from scripts/install/docker/compose*.yaml.
#    scripts/install/server_install.sh [--dry-run]      install, or update after `git pull` (run it again: idempotent)
#    scripts/install/server_install.sh --stop           stop the containers (the data volumes stay)
#    scripts/install/server_install.sh --status         the containers and their health
#  It looks for an NVIDIA GPU (nvidia-smi and the NVIDIA Container Toolkit: compose.nvidia.yaml, else the CPU), for an
#  Ollama already answering on 127.0.0.1:11434 (then compose.host-ollama.yaml), checks that the ports are free,
#  keeps its choices in scripts/install/docker/.env (never versioned; a flag changes one, the others stay), builds the
#  image and starts the stack, waiting until the engine answers GET /api/version (docker compose up --wait).
#  Safe by default: CarlEgid listens on this computer's loopback only; --lan opens it to the local network, where an
#  account (with the owner's invite code) is always needed and the Internet is refused. The first account created
#  from this computer (or through an SSH tunnel to it) becomes the owner (administrator).
#  Options: --gpu auto|nvidia|none  --ollama auto|bundled|host  --ollama-url URL  --lan | --no-lan
#           --engine-port N  --interface-port N  --artifacts-port N  --profile full|minimal|coding
#           --project NAME  --tag TAG  --wait-timeout SECONDS
#  Nothing is downloaded but the image's base, its packages (hash-locked) and Ollama's image: never a model.
# =====================================================================
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCKER_DIR="$HERE/docker"
ENV_FILE="${CARLEGID_SERVER_ENV:-$DOCKER_DIR/.env}"
DOCKER="${CARLEGID_DOCKER:-docker}"
NVIDIA_SMI="${CARLEGID_NVIDIA_SMI:-nvidia-smi}"
NVIDIA_CTK="${CARLEGID_NVIDIA_CTK:-nvidia-ctk}"
MIN_COMPOSE="2.24"                       # --wait and the !reset tag of compose.host-ollama.yaml
KEYS=(COMPOSE_PROJECT_NAME CARLEGID_TAG CARLEGID_PROFILE CARLEGID_GPU CARLEGID_OLLAMA CARLEGID_OLLAMA_URL
      CARLEGID_LAN_ACCESS CARLEGID_ENGINE_PORT CARLEGID_INTERFACE_PORT CARLEGID_ARTIFACTS_PORT)
declare -A CONF=([COMPOSE_PROJECT_NAME]=carlegid [CARLEGID_TAG]=local [CARLEGID_PROFILE]=full [CARLEGID_GPU]=auto
                 [CARLEGID_OLLAMA]=auto [CARLEGID_OLLAMA_URL]="" [CARLEGID_LAN_ACCESS]=0
                 [CARLEGID_ENGINE_PORT]=8780 [CARLEGID_INTERFACE_PORT]=8781 [CARLEGID_ARTIFACTS_PORT]=8782)
declare -A FLAGS=()
ACTION=install
DRY=0
WAIT_TIMEOUT=900
NOTES=()

say() { printf '%s\n' "$*"; }
die() { printf 'server_install: %s\n' "$*" >&2; exit 2; }
usage() { sed -n '3,18p' "${BASH_SOURCE[0]}" | sed 's/^#  \{0,1\}//'; }

need_value() { [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value"; }
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY=1 ;;
        --stop) ACTION=stop ;;
        --status) ACTION=status ;;
        --lan) FLAGS[CARLEGID_LAN_ACCESS]=1 ;;
        --no-lan) FLAGS[CARLEGID_LAN_ACCESS]=0 ;;
        --gpu) need_value "$@"; FLAGS[CARLEGID_GPU]="$2"; shift ;;
        --ollama) need_value "$@"; FLAGS[CARLEGID_OLLAMA]="$2"; shift ;;
        --ollama-url) need_value "$@"; FLAGS[CARLEGID_OLLAMA_URL]="$2"; shift ;;
        --engine-port) need_value "$@"; FLAGS[CARLEGID_ENGINE_PORT]="$2"; shift ;;
        --interface-port) need_value "$@"; FLAGS[CARLEGID_INTERFACE_PORT]="$2"; shift ;;
        --artifacts-port) need_value "$@"; FLAGS[CARLEGID_ARTIFACTS_PORT]="$2"; shift ;;
        --profile) need_value "$@"; FLAGS[CARLEGID_PROFILE]="$2"; shift ;;
        --project) need_value "$@"; FLAGS[COMPOSE_PROJECT_NAME]="$2"; shift ;;
        --tag) need_value "$@"; FLAGS[CARLEGID_TAG]="$2"; shift ;;
        --wait-timeout) need_value "$@"; WAIT_TIMEOUT="$2"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown option $1 (--help)" ;;
    esac
    shift
done

# --- The saved choices (KEY=VALUE lines, read as text, never sourced), then the flags --------------------------------
if [ -f "$ENV_FILE" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
        [[ "$line" =~ ^[A-Z_]+= ]] || continue
        key="${line%%=*}"
        [ -n "${CONF[$key]+set}" ] && CONF[$key]="${line#*=}"
    done < "$ENV_FILE"
fi
for key in "${!FLAGS[@]}"; do CONF[$key]="${FLAGS[$key]}"; done

valid_port() {
    local name="$1" value="${CONF[$1]}"
    [[ "$value" =~ ^[0-9]{4,5}$ ]] && [ "$value" -ge 1024 ] && [ "$value" -le 65535 ] \
        || die "$name=$value: a port between 1024 and 65535"
    if [ "$value" -ge 8770 ] && [ "$value" -le 8779 ]; then die "$name=$value: ports 8770-8779 are never CarlEgid's"; fi
}
for key in CARLEGID_ENGINE_PORT CARLEGID_INTERFACE_PORT CARLEGID_ARTIFACTS_PORT; do valid_port "$key"; done
PORTS=("${CONF[CARLEGID_ENGINE_PORT]}" "${CONF[CARLEGID_INTERFACE_PORT]}" "${CONF[CARLEGID_ARTIFACTS_PORT]}")
[ "$(printf '%s\n' "${PORTS[@]}" | sort -u | wc -l)" -eq 3 ] || die "the three ports must differ: ${PORTS[*]}"
[[ "${CONF[COMPOSE_PROJECT_NAME]}" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "--project: lowercase letters, digits, - and _"
[[ "${CONF[CARLEGID_TAG]}" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]] || die "--tag: letters, digits, '.', '-' and '_'"
case "${CONF[CARLEGID_PROFILE]}" in full|minimal|coding) ;; *) die "--profile: full, minimal or coding" ;; esac
case "${CONF[CARLEGID_GPU]}" in auto|nvidia|none) ;; *) die "--gpu: auto, nvidia or none" ;; esac
case "${CONF[CARLEGID_OLLAMA]}" in auto|bundled|host) ;; *) die "--ollama: auto, bundled or host" ;; esac
case "${CONF[CARLEGID_LAN_ACCESS]}" in 0|1) ;; *) die "CARLEGID_LAN_ACCESS: 0 or 1" ;; esac
URL_SHAPE='^https?://[][A-Za-z0-9.:@%_~/-]+$'
[ -z "${CONF[CARLEGID_OLLAMA_URL]}" ] || [[ "${CONF[CARLEGID_OLLAMA_URL]}" =~ $URL_SHAPE ]] \
    || die "--ollama-url: an http(s) address such as http://127.0.0.1:11434"
[[ "$WAIT_TIMEOUT" =~ ^[0-9]+$ ]] || die "--wait-timeout: seconds"

port_open() { timeout 2 bash -c "exec 3<>/dev/tcp/127.0.0.1/$1" >/dev/null 2>&1; }
compose_ok() { "$DOCKER" compose version >/dev/null 2>&1; }
version_at_least() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -1)" = "$2" ]; }

# --- Docker and Compose ---------------------------------------------------------------------------------------------
COMPOSE_VERSION=""
if command -v "$DOCKER" >/dev/null 2>&1 && compose_ok; then
    COMPOSE_VERSION="$("$DOCKER" compose version --short 2>/dev/null | sed 's/^v//')"
    version_at_least "$COMPOSE_VERSION" "$MIN_COMPOSE" \
        || die "Docker Compose $COMPOSE_VERSION is too old: $MIN_COMPOSE or newer is needed"
elif [ "$DRY" = 1 ]; then
    NOTES+=("Docker with the compose plugin ($MIN_COMPOSE+) is missing: install it before the real run")
else
    die "Docker with the compose plugin ($MIN_COMPOSE or newer) is needed: https://docs.docker.com/engine/install/"
fi

# --- GPU: NVIDIA only with the Container Toolkit, else the CPU -------------------------------------------------------
if [ "${CONF[CARLEGID_GPU]}" = auto ]; then
    CONF[CARLEGID_GPU]=none
    if "$NVIDIA_SMI" -L >/dev/null 2>&1; then
        runtimes="$("$DOCKER" info --format '{{range $k, $v := .Runtimes}}{{$k}} {{end}}' 2>/dev/null || true)"
        if [[ " $runtimes " == *" nvidia "* ]] || command -v "$NVIDIA_CTK" >/dev/null 2>&1; then
            CONF[CARLEGID_GPU]=nvidia
        else
            NOTES+=("an NVIDIA GPU is here, but not the NVIDIA Container Toolkit: CPU for now (install it, then run
        again with --gpu auto)")
        fi
    fi
fi

# --- Ollama: the one of this computer when it answers, else the bundled service --------------------------------------
if [ "${CONF[CARLEGID_OLLAMA]}" = auto ]; then
    if [ -n "${CONF[CARLEGID_OLLAMA_URL]}" ] || port_open 11434; then CONF[CARLEGID_OLLAMA]=host
    else CONF[CARLEGID_OLLAMA]=bundled; fi
fi
[ "${CONF[CARLEGID_OLLAMA]}" = host ] || CONF[CARLEGID_OLLAMA_URL]=""

PROJECT="${CONF[COMPOSE_PROJECT_NAME]}"
FILES=(-f "$DOCKER_DIR/compose.yaml")
[ "${CONF[CARLEGID_GPU]}" = nvidia ] && FILES+=(-f "$DOCKER_DIR/compose.nvidia.yaml")
[ "${CONF[CARLEGID_OLLAMA]}" = host ] && FILES+=(-f "$DOCKER_DIR/compose.host-ollama.yaml")
[ -f "$DOCKER_DIR/compose.override.yaml" ] && FILES+=(-f "$DOCKER_DIR/compose.override.yaml")
SERVICES=()
[ "${CONF[CARLEGID_OLLAMA]}" = host ] && SERVICES=(engine interface)
COMPOSE=("$DOCKER" compose -p "$PROJECT" --env-file "$ENV_FILE" "${FILES[@]}")

run() {
    if [ "$DRY" = 1 ]; then printf 'would run:'; printf ' %q' "$@"; printf '\n'; else "$@"; fi
}

env_text() {
    say "# CarlEgid's server install (scripts/install/server_install.sh): its choices, read again at every run."
    say "# Change one with a flag (e.g. --lan); the container applies a changed one at its next start."
    for key in "${KEYS[@]}"; do say "$key=${CONF[$key]}"; done
}

if [ "$ACTION" != install ]; then
    [ -f "$ENV_FILE" ] || [ "$DRY" = 1 ] || die "nothing installed here yet ($ENV_FILE is missing)"
    if [ "$ACTION" = stop ]; then run "${COMPOSE[@]}" down; else run "${COMPOSE[@]}" ps; fi
    exit 0
fi

# --- Ports: free, or already this stack's ----------------------------------------------------------------------------
ours=""
if [ -n "$COMPOSE_VERSION" ] && [ -f "$ENV_FILE" ]; then
    ours="$("${COMPOSE[@]}" ps -q --status running engine 2>/dev/null || true)"
fi
if [ -z "$ours" ]; then
    for port in "${PORTS[@]}"; do
        port_open "$port" && die "port $port is taken by another program: choose others with --engine-port," \
            "--interface-port, --artifacts-port"
    done
fi

say "CarlEgid server install$([ "$DRY" = 1 ] && printf ' (dry run: nothing is changed)')"
say "  project ${PROJECT}, image carlegid:${CONF[CARLEGID_TAG]}, profile ${CONF[CARLEGID_PROFILE]}"
OLLAMA_AT="${CONF[CARLEGID_OLLAMA_URL]:-http://127.0.0.1:11434}"
say "  GPU: ${CONF[CARLEGID_GPU]}; Ollama: ${CONF[CARLEGID_OLLAMA]} ($OLLAMA_AT)"
say "  ports: engine ${PORTS[0]}, interface ${PORTS[1]}, artifacts ${PORTS[2]}"
if [ "${CONF[CARLEGID_LAN_ACCESS]}" = 1 ]; then
    say "  network: the local network too (an account with an invite code; the Internet is refused)"
else
    say "  network: this computer only (--lan opens it to the local network)"
fi
for note in "${NOTES[@]}"; do say "  note: $note"; done

if [ "$DRY" = 1 ]; then
    say "would write $ENV_FILE:"
    env_text | sed 's/^/    /'
else
    mkdir -p "$(dirname "$ENV_FILE")"
    env_text > "$ENV_FILE.partial"
    mv "$ENV_FILE.partial" "$ENV_FILE"
fi
run "${COMPOSE[@]}" up -d --build --remove-orphans --wait --wait-timeout "$WAIT_TIMEOUT" "${SERVICES[@]}"

scheme=http
[ "${CONF[CARLEGID_LAN_ACCESS]}" = 1 ] && scheme=https
cat <<EOF

$([ "$DRY" = 1 ] && say "Then:" || say "CarlEgid is running.")
  Open ${scheme}://127.0.0.1:${PORTS[1]} on this computer. From another one, through SSH:
    ssh -L ${PORTS[1]}:127.0.0.1:${PORTS[1]} <user>@<this-server>    then ${scheme}://127.0.0.1:${PORTS[1]}
  The first account created from this computer (or through that tunnel) is the owner (administrator).
  Models: $([ "${CONF[CARLEGID_OLLAMA]}" = bundled ] \
    && printf '%s' "${COMPOSE[*]} exec ollama ollama pull qwen3.5:4b" || printf '%s' "the Ollama of this computer")
  Data: the Docker volume ${PROJECT}_carlegid-state (kept by --stop and by updates).
  Update: git pull, then this command again.    Stop: $0 --stop
EOF
