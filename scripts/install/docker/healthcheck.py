"""
Health check of CarlEgid's container (Dockerfile HEALTHCHECK, compose.yaml): exit 0 when the service answers.

    python healthcheck.py engine       GET /api/version of the engine (HTTPS first, then HTTP; port CARLEGID_ENGINE_PORT)
    python healthcheck.py interface    GET / of the web interface (port CARLEGID_INTERFACE_PORT)
"""

import os
import ssl
import sys
import urllib.error
import urllib.request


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
    service = sys.argv[1] if len(sys.argv) > 1 else "engine"
    if service == "interface":
        ok = answers(int(os.environ.get("CARLEGID_INTERFACE_PORT", "8771")), "/")
    else:
        ok = answers(int(os.environ.get("CARLEGID_ENGINE_PORT", "8770")), "/api/version")
    sys.exit(0 if ok else 1)
