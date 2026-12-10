#!/usr/bin/env bash
# =====================================================================
#  Local smoke test of the server install (PC-4.1): builds CarlEgid's image, starts engine + interface with
#  scripts/install/server_install.sh as its own Compose project (carlegid-smoke, image carlegid:smoke, ports
#  18780 / 18781 / 18782, CPU, no Ollama service), checks them, then removes the project, its volumes and the image.
#    scripts/ci/docker_smoke.sh [--profile full|minimal|coding] [--keep-image]
#  A live trial launched by the owner, never by CI (no tests on GitHub): it downloads the base image and the
#  hash-locked packages. Expected duration (profile full): 12-20 minutes the first time (the build), 3-5 minutes
#  when the build layers are cached. Needs Docker with the compose plugin 2.24+, and curl.
#  It never touches a running CarlEgid: other ports (SMOKE_ENGINE_PORT, SMOKE_INTERFACE_PORT, SMOKE_ARTIFACTS_PORT
#  change them), its own volumes (carlegid-smoke_*), and Ollama pointed at a closed port so that no model is loaded.
#  Checks: GET /api/version and the interface answer; both containers healthy; the engine runs unprivileged; the
#  first start wrote the chosen ports into the state volume; a file in data/ survives a restart; a second install
#  run changes nothing and the engine still answers; nothing listens beyond the loopback without --lan.
# =====================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DOCKER="${CARLEGID_DOCKER:-docker}"
PROJECT=carlegid-smoke
TAG=smoke
PROFILE=full
KEEP_IMAGE=0
ENGINE_PORT="${SMOKE_ENGINE_PORT:-18780}"
INTERFACE_PORT="${SMOKE_INTERFACE_PORT:-18781}"
ARTIFACTS_PORT="${SMOKE_ARTIFACTS_PORT:-18782}"
while [ $# -gt 0 ]; do
    case "$1" in
        --profile) PROFILE="${2:?--profile needs a value}"; shift ;;
        --keep-image) KEEP_IMAGE=1 ;;
        -h|--help) sed -n '3,15p' "${BASH_SOURCE[0]}" | sed 's/^#  \{0,1\}//'; exit 0 ;;
        *) echo "docker_smoke: unknown option $1" >&2; exit 2 ;;
    esac
    shift
done

WORK="$(mktemp -d)"
export CARLEGID_SERVER_ENV="$WORK/server.env"
COMPOSE=("$DOCKER" compose -p "$PROJECT" --env-file "$CARLEGID_SERVER_ENV"
         -f "$ROOT/scripts/install/docker/compose.yaml" -f "$ROOT/scripts/install/docker/compose.host-ollama.yaml")
INSTALL=("$ROOT/scripts/install/server_install.sh" --project "$PROJECT" --tag "$TAG" --profile "$PROFILE" --gpu none
         --ollama host --ollama-url http://127.0.0.1:9 --no-lan --engine-port "$ENGINE_PORT"
         --interface-port "$INTERFACE_PORT" --artifacts-port "$ARTIFACTS_PORT" --wait-timeout 600)
STARTED=$(date +%s)

cleanup() {
    local status=$?
    echo "== teardown: the $PROJECT project and its volumes$([ "$KEEP_IMAGE" = 1 ] || printf ', the image')"
    [ -f "$CARLEGID_SERVER_ENV" ] && "${COMPOSE[@]}" down -v --remove-orphans || true
    [ "$KEEP_IMAGE" = 1 ] || "$DOCKER" image rm -f "carlegid:$TAG" >/dev/null 2>&1 || true
    rm -rf "$WORK"
    echo "== $([ "$status" = 0 ] && echo PASSED || echo FAILED) in $(( $(date +%s) - STARTED )) s"
}
trap cleanup EXIT

step() { echo "== $*"; }
fail() { echo "FAILED: $*" >&2; exit 1; }
answers() { curl -fsS --max-time 10 "$1"; }
healthy() {
    local states
    states="$("${COMPOSE[@]}" ps --format '{{.Service}}={{.Health}}' engine interface)"
    [[ "$states" == *"engine=healthy"* && "$states" == *"interface=healthy"* ]]
}
wait_healthy() {
    for _ in $(seq 1 60); do healthy && return 0; sleep 5; done
    "${COMPOSE[@]}" ps; "${COMPOSE[@]}" logs --tail 80; return 1
}

step "install (build + start): ${INSTALL[*]}"
"${INSTALL[@]}" || { "${COMPOSE[@]}" logs --tail 120 || true; fail "the installer"; }

step "the engine answers GET /api/version"
answers "http://127.0.0.1:$ENGINE_PORT/api/version" | grep -q '"version"' || fail "/api/version"
step "the interface answers"
answers "http://127.0.0.1:$INTERFACE_PORT/" | grep -qi '<html' || fail "the interface page"
step "both containers healthy"
wait_healthy || fail "health checks"

step "the engine runs unprivileged"
[ "$("${COMPOSE[@]}" exec -T engine id -u | tr -d '\r')" != 0 ] || fail "the engine runs as root"
step "the first start wrote the chosen ports into the state volume"
"${COMPOSE[@]}" exec -T engine cat /var/lib/carlegid/settings.local.yaml | grep -q "engine_port: $ENGINE_PORT" \
    || fail "settings.local.yaml has not the smoke ports"

step "nothing listens beyond the loopback"
address="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [ -n "$address" ]; then
    ! curl -fsS --max-time 5 "http://$address:$ENGINE_PORT/api/version" >/dev/null 2>&1 \
        || fail "the engine answers on $address without --lan"
fi

step "data survive a restart"
"${COMPOSE[@]}" exec -T engine sh -c 'echo smoke > /var/lib/carlegid/data/smoke-marker'
"${COMPOSE[@]}" restart engine interface
wait_healthy || fail "health after the restart"
[ "$("${COMPOSE[@]}" exec -T engine cat /var/lib/carlegid/data/smoke-marker | tr -d '\r')" = smoke ] \
    || fail "data/ lost at the restart"

step "a second install run is harmless"
"${INSTALL[@]}" || fail "the second installer run"
answers "http://127.0.0.1:$ENGINE_PORT/api/version" | grep -q '"version"' || fail "/api/version after the rerun"
