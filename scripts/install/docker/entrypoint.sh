#!/bin/sh
# =====================================================================
#  Entry point of CarlEgid's image (Dockerfile): seeds the local settings of the container once (never overwrites
#  them: they are the owner's afterwards), then runs one service:
#    engine      python -m engine.main            (the API; healthy when /api/version answers)
#    interface   python interface/serve_interface.py   (the web interface)
#    anything else is run as given (e.g. python -m carlegid_cli doctor)
# =====================================================================
set -eu
STATE="${CARLEGID_STATE:-/var/lib/carlegid}"
mkdir -p "$STATE/data"
if [ ! -f "$CARLEGID_LOCAL_CONFIG" ]; then
    cp /opt/carlegid/scripts/install/docker/settings.docker.yaml "$CARLEGID_LOCAL_CONFIG"
fi
cd /opt/carlegid
case "${1:-engine}" in
    engine) exec python -m engine.main ;;
    interface) exec python interface/serve_interface.py ;;
    *) exec "$@" ;;
esac
