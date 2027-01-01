"""
Health check of CarlEgid's container (Dockerfile HEALTHCHECK, compose.yaml): exit 0 when the service answers.

    python healthcheck.py engine       GET /api/version of the engine (HTTPS first, then HTTP)
    python healthcheck.py interface    GET / of the web interface

The port is the one the service listens on: server.<engine|interface>_port of the container's local settings
(CARLEGID_LOCAL_CONFIG, written by seed_settings.py), else CARLEGID_<ENGINE|INTERFACE>_PORT, else 8780 / 8781.
"""

import os
import ssl
import sys
import urllib.error
import urllib.request


def service_port(service: str) -> int:
    default = {"engine": 8780, "interface": 8781}[service]
    try:
        import yaml
        with open(os.environ.get("CARLEGID_LOCAL_CONFIG", ""), encoding="utf-8") as handle:
            value = ((yaml.safe_load(handle) or {}).get("server") or {}).get(f"{service}_port")
        if value:
            return int(value)
    except Exception:          # noqa: BLE001 - no file or an unreadable one: the environment's port
        pass
    return int(os.environ.get(f"CARLEGID_{service.upper()}_PORT") or default)


def answers(port: int, path: str) -> bool:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE           # the local certificate; the request never leaves the container
    for scheme in ("https", "http"):
        try:
            with urllib.request.urlopen(f"{scheme}://127.0.0.1:{port}{path}", timeout=5,   # noqa: S310 - localhost
                                        context=context if scheme == "https" else None) as answer:
                return answer.status < 500
        except urllib.error.HTTPError as error:
            return error.code < 500
        except OSError:
            continue
    return False


if __name__ == "__main__":
    service = "interface" if sys.argv[1:2] == ["interface"] else "engine"
    path = "/" if service == "interface" else "/api/version"
    sys.exit(0 if answers(service_port(service), path) else 1)
