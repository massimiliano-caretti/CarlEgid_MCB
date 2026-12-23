"""
The container add-on's connector rules (protocol 1), shared by the route (engine/api/routes/integrations/
container_ext.py), the network gate (engine/security/auth/access_policy.py) and /api/config. Pure functions: nothing
is contacted or imported here.

    PREFIX                      the connector's route prefix on CarlEgid's engine
    kind(path)                  "api" (data: every method, the owner only), "static" (the kit's files: GET / HEAD,
                                no account) or None (404) for the part after PREFIX
    static_request(method, p)   the gate's question: a GET / HEAD of one of the kit's static files (full path)
    loopback_url(url)           the address normalised ("scheme://host[:port]"), "" when it is not a loopback
                                http(s) address
    container_url(settings)     extensions.container.url when usable, else "" (a configured address that is not
                                loopback is said once in the log)
    offered(settings, owner)    the /api/config fields: {"container": True} to the owner when configured, else {}
"""

from __future__ import annotations

import ipaddress
import logging
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

PREFIX = "/api/ext/container"
STATIC_PREFIXES = ("js/", "css/", "assets/", "i18n/pages/host_kit/")
READ_METHODS = frozenset({"GET", "HEAD"})
METHODS = ("GET", "POST", "PATCH", "DELETE", "HEAD")
LOOPBACK_NAMES = frozenset({"localhost"})
_SAID: set[str] = set()


def kind(path: str) -> str | None:
    """The part after PREFIX ("api/...", "js/kit.js"): "api", "static" or None when it may not be forwarded."""
    if not path or path.startswith("/") or "\\" in path or "\x00" in path or ":" in path.split("/", 1)[0]:
        return None
    segments = path.split("/")
    if any(segment in ("", ".", "..") for segment in segments[:-1]) or segments[-1] in (".", ".."):
        return None
    if path.startswith("api/") and len(path) > 4:
        return "api"
    if any(path.startswith(prefix) and len(path) > len(prefix) for prefix in STATIC_PREFIXES):
        return "static"
    return None


def static_request(method: str, full_path: str) -> bool:
    """True for a GET / HEAD of the kit's static files under PREFIX (they hold no data and no names)."""
    return (method.upper() in READ_METHODS and full_path.startswith(PREFIX + "/")
            and kind(full_path[len(PREFIX) + 1:]) == "static")


def loopback_url(url: str) -> str:
    """'scheme://host[:port]' of a loopback http(s) address with no path, user or query; '' for any other."""
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password or parts.query \
            or parts.fragment or parts.path not in ("", "/"):
        return ""
    if host not in LOOPBACK_NAMES:
        try:
            if not ipaddress.ip_address(host).is_loopback:
                return ""
        except ValueError:
            return ""
    shown = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown}" + (f":{port}" if port else "")


def container_url(settings: object) -> str:
    """The container's address when configured and loopback, else ''; a refused address is logged once."""
    section = getattr(getattr(settings, "extensions", None), "container", None)
    raw = str(getattr(section, "url", "") or "").strip()
    if not raw:
        return ""
    usable = loopback_url(raw)
    if not usable and raw not in _SAID:
        _SAID.add(raw)
        logger.warning("extensions.container.url is not a loopback http(s) address: the container connector stays off")
    return usable


def container_token(settings: object) -> str:
    """extensions.container.token ('' = none): for the connector's request to the container only."""
    section = getattr(getattr(settings, "extensions", None), "container", None)
    return str(getattr(section, "token", "") or "")


def offered(settings: object, owner: bool) -> dict:
    """What GET /api/config says of the add-on: {"container": True} to the owner when it is configured, else nothing."""
    return {"container": True} if owner and container_url(settings) else {}
