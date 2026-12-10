#!/bin/sh
# =====================================================================
#  Entry point of CarlEgid's image (Dockerfile): brings the container's local settings to the installer's choices
#  (seed_settings.py: ports, LAN access and Ollama's address from the environment, written whole at the first start,
#  later only a choice that changed; the rest of the file is the owner's), then runs one service:
#    engine      python -m engine.main            (the API; healthy when /api/version answers)
#    interface   python interface/serve_interface.py   (the web interface)
#    anything else is run as given (e.g. python -m carlegid_cli doctor)
# =====================================================================
set -eu
STATE="${CARLEGID_STATE:-/var/lib/carlegid}"
mkdir -p "$STATE/data"
python /opt/carlegid/scripts/install/docker/seed_settings.py "$CARLEGID_LOCAL_CONFIG"
cd /opt/carlegid
case "${1:-engine}" in
    engine) exec python -m engine.main ;;
    interface) exec python interface/serve_interface.py ;;
    *) exec "$@" ;;
esac
