"""
The interface's web manifest as the interface server sends it (RG-11): interface/manifest.webmanifest, plus

  - its shortcuts (New chat, To do for you, Showcase: addresses the interface already handles, #/command/new,
    #/command/todo, #/artifacts) named in the browser's language, from the interface's own catalogs (interface/i18n);
  - share_target, only with interface.share_target on (off by default): the phone's share sheet then offers CarlEgid
    and POSTs the link, text or files to /share-target. The service worker keeps them in the browser and the page shows
    them in a card (service-worker.js, js/components/share_inbox.js). Nothing of it is kept by this server: without the
    worker (never installed, or cleared) the POST is answered with a redirect to #/share/unavailable, its body dropped.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

INTERFACE_DIR = Path(__file__).resolve().parent
MANIFEST_FILE = INTERFACE_DIR / "manifest.webmanifest"
CATALOG_DIR = INTERFACE_DIR / "i18n"
SHARE_PATH = "/share-target"
SHARE_UNAVAILABLE = "/#/share/unavailable"
SHARE_TARGET = {
    "action": SHARE_PATH, "method": "POST", "enctype": "multipart/form-data",
    "params": {"title": "title", "text": "text", "url": "url", "files": [{"name": "files", "accept": ["*/*"]}]},
}
DRAINED_BYTES = 64 * 1024 * 1024        # a larger POST to /share-target is not read: the connection is closed instead

_lock = threading.Lock()
_names: dict[tuple[str, int], dict[str, str]] = {}


def share_target_on(settings: dict) -> bool:
    return (settings.get("interface") or {}).get("share_target") is True


def language(accept_language: str | None) -> str:
    """The first language of Accept-Language that has a catalog here ("en" when none)."""
    for part in str(accept_language or "").split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code == "en":
            return "en"
        if code.isalpha() and len(code) <= 3 and (CATALOG_DIR / f"{code}.json").is_file():
            return code
    return "en"


def _translations(code: str, keys: list[str]) -> dict[str, str]:
    """The catalog's translations of `keys`, read once per version of the catalog file."""
    path = CATALOG_DIR / f"{code}.json"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _lock:
        if (code, stamp) in _names:
            return _names[(code, stamp)]
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        catalog = {}
    found = {key: catalog[key] for key in keys if isinstance(catalog, dict) and isinstance(catalog.get(key), str)}
    with _lock:
        _names[(code, stamp)] = found
    return found


def manifest(share_target: bool, accept_language: str | None = None) -> bytes:
    """The manifest for this browser: shortcuts in its language, the share target only when it is on."""
    data = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    code = language(accept_language)
    shortcuts = data.get("shortcuts") or []
    if code != "en":
        names = _translations(code, [item.get("name", "") for item in shortcuts])
        for item in shortcuts:
            item["name"] = names.get(item.get("name", ""), item.get("name", ""))
        data["lang"] = code
    if share_target:
        data["share_target"] = SHARE_TARGET
    return json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
