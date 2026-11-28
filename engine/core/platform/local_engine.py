"""
Asking the engine on THIS computer from a helper process (the checkup, the persons manager, scripts): over HTTPS when
it serves HTTPS (server.https with lan_access: the usual case now), over HTTP otherwise. Live 2026-11-06: helpers
that asked only http://127.0.0.1:8780 found an HTTPS engine "off" and went on as if nobody were chatting.

    fetch(path, port) -> bytes     the body; OSError when neither answers (the engine is off)

The certificate is not checked for 127.0.0.1 (the connection never leaves this computer; the local authority's
certificate may not be installed for this process).
"""

from __future__ import annotations

import ssl
import urllib.error
import urllib.request

DEFAULT_PORT = 8780


def _context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def fetch(path: str, port: int = DEFAULT_PORT, timeout: float = 3.0) -> bytes:
    """GET `path` from the local engine, HTTPS first then HTTP; OSError when the engine answers neither."""
    errors: list[str] = []
    for scheme in ("https", "http"):
        try:
            with urllib.request.urlopen(f"{scheme}://127.0.0.1:{port}{path}", timeout=timeout,   # noqa: S310 - localhost
                                        context=_context() if scheme == "https" else None) as answer:
                return answer.read()
        except urllib.error.HTTPError:                 # it answered (an error status is still an engine that runs)
            raise
        except (OSError, ssl.SSLError) as exc:
            errors.append(f"{scheme}: {exc}")
    raise OSError("; ".join(errors))


def running(port: int = DEFAULT_PORT) -> bool:
    try:
        fetch("/api/health", port)
        return True
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False


__all__ = ["fetch", "running"]
