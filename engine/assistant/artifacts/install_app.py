"""
"Install this AppliCE as an app" (RG-11, docs/ARTIFACTS.md §2): one AppliCE installed on the device as an app of its
own, usable offline. Off by default (interface.applice_install); only on the artifacts origin (server.artifacts_port):
a worker at the engine's or the interface's own address would share their storage.

  /a/<id>/@<key>/_app/                      the install page: CarlEgid's own code, never the AppliCE's
  /a/<id>/@<key>/_app/manifest.webmanifest  the AppliCE's manifest: scope and start_url = /a/<id>/@<key>/
  /a/<id>/@<key>/_app/sw.js                 its service worker (app_shell/worker.js), scope /a/<id>/@<key>/
  /a/<id>/@<key>/_app/install.js            the install page's script (app_shell/install.js)
  /a/<id>/@<key>/_app/icon-192.png, icon-512.png

As strict as before: the AppliCE's own pages are served by the page route unchanged (the same sandbox, the policy
with worker-src 'none' and connect-src 'none', the isolation script that hides navigator.serviceWorker); the worker
answers them with the bytes AND headers the engine sent. Only the install page gets manifest-src and worker-src, for
its own two files; the worker's own policy lets it reach the AppliCE's address and /a/_vendor/ only.

What is kept (one cache per AppliCE and key, named without the key): the AppliCE's own files and the public vendored
libraries; never another AppliCE's, never an answer of the API (the artifacts origin serves none). The owner's key
leaves the opaque sandbox there, so the whole AppliCE works offline; a share link or a member's key keeps it, and a
sandboxed page's own files do not pass through a worker: offline, only its page opens (the install page says so).

The address of an installed app must outlive the 12-hour key of the viewer: app_key() gives the owner (or a member) a
key of the same kind valid APP_KEY_DAYS days (the install page says until when); a share link is stable until the
owner stops sharing it or makes a new link.
"""

from __future__ import annotations

import hashlib
import html
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from engine.assistant.artifacts import serving
from engine.assistant.artifacts.kinds import vendored
from engine.assistant.artifacts.limits import VIEW_KEY_SECONDS
from engine.assistant.artifacts.store import ENTRY_HTML, entry_path
from engine.core.i18n import catalog_codes, localized, msg

APP_DIR = serving.APP_SEGMENT
APP_KEY_DAYS = 90
DAY_SECONDS = 86400
MAX_FILE_BYTES = 10 * 1024 * 1024           # a larger file is not kept for offline use (the worker skips it too)
MAX_TOTAL_BYTES = 25 * 1024 * 1024
MAX_FILES = 300
SHELL_DIR = Path(__file__).resolve().with_name("app_shell")
ICON_DIR = Path(__file__).resolve().parents[3] / "interface" / "assets"
ICONS = {"icon-192.png": "carlegid-192.png", "icon-512.png": "carlegid-512.png"}
THEME = "#262624"


@dataclass(frozen=True)
class AppFile:
    body: bytes
    mime: str
    headers: dict[str, str]


def enabled(interface: Any) -> bool:
    """interface.applice_install (the interface settings view)."""
    return getattr(interface, "applice_install", False) is True


def app_key(store: Any, record: dict, member: str | None = None, now: float | None = None) -> str:
    """The owner's (or a member's) key for an installed app: valid APP_KEY_DAYS days, the same one all day long."""
    day = int((time.time() if now is None else now) // DAY_SECONDS * DAY_SECONDS)
    return store.view_key(record, now=day + APP_KEY_DAYS * DAY_SECONDS - VIEW_KEY_SECONDS, member=member)


def key_expiry(key: str | None) -> int | None:
    """The expiry (epoch seconds) of a signed key, None for a share link's token."""
    first = str(key or "").split(".")[0]
    return int(first) if first.isdigit() and "." in str(key) else None


def language(accept_language: str | None) -> str:
    """The first language of Accept-Language the interface has a catalog for, else English."""
    codes = set(catalog_codes())
    for part in str(accept_language or "").split(","):
        code = part.split(";")[0].strip().lower().split("-")[0]
        if code == "en" or code in codes:
            return code
    return "en"


def cache_name(prefix: str) -> str:
    return "carlegid-applice-" + hashlib.sha256(prefix.encode()).hexdigest()[:16]


def offline_files(store: Any, record: dict, version: int, prefix: str, full: bool) -> list[str]:
    """The addresses kept at install: the page; with the whole AppliCE offline (full) also its files and the vendored
    libraries its page loads, within MAX_FILES / MAX_FILE_BYTES / MAX_TOTAL_BYTES."""
    files = [prefix]
    if not full:
        return files
    manifest = store.manifest(record["id"], version)
    total = 0
    for path, entry in sorted(manifest.items()):
        size = int(entry.get("size") or 0)
        if len(files) >= MAX_FILES or size > MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES:
            continue
        total += size
        files.append(prefix + path)
    entry = entry_path(record["kind"], manifest)
    if entry == ENTRY_HTML:
        page, _ = store.read_file(record["id"], version, entry)
        known = set(vendored.FILES.values())
        for match in serving.VENDOR_SCRIPT.finditer(page.decode("utf-8", "replace")):
            if match.group(2) in known:
                files.append(serving.SHARED_VENDOR + match.group(2))
    return files


def _texts(code: str, full: bool, expires: int | None) -> dict[str, str]:
    def say(text: Any) -> str:
        return localized(text, code)

    until = datetime.fromtimestamp(expires, tz=timezone.utc).strftime("%Y-%m-%d") if expires else ""
    return {
        "install": say(msg("Install as an app")), "open": say(msg("Open the AppliCE")),
        "remove": say(msg("Remove the offline copy")),
        "preparing": say(msg("Preparing the offline copy...")),
        "ready": say(msg("Ready: {count} files kept on this device for offline use", count="{count}")),
        "failed": say(msg("The offline copy could not be prepared: the AppliCE still opens online")),
        "unsupported": say(msg("This browser cannot keep an offline copy: the AppliCE opens online only")),
        "installed": say(msg("Installed: open it from your home screen or apps")),
        "removed": say(msg("Offline copy removed from this device")),
        "manual": say(msg("No Install button? Use your browser's menu: \"Install app\" or \"Add to Home Screen\".")),
        "offline_note": say(msg("Offline it opens the copy saved on this device, with a banner saying since when.")
                            if full else msg("It was shared with you, so it keeps its sandbox: offline, only its page "
                                             "opens; its other files need CarlEgid.")),
        "runtime_note": say(msg("Opened as an app it runs on its own: what it asks of CarlEgid (saved data, "
                                "answers) works only inside CarlEgid.")),
        "until": say(msg("This app's address works until {date}; then install it again from CarlEgid.", date=until)
                     if until else msg("This app's address works while the AppliCE is shared with this link.")),
        "offline": say(msg("Saved copy from {date}: CarlEgid cannot be reached, so it may be out of date.",
                           date="{date}")),
        "unknown": say(msg("an unknown time")),
    }


def _shell(record: dict, prefix: str, texts: dict[str, str], code: str) -> bytes:
    def attr(name: str) -> str:
        return f'data-{name}="{html.escape(texts[name])}"'

    title = html.escape(record.get("title") or "AppliCE")
    about = html.escape(record.get("description") or "")
    data = " ".join(attr(name) for name in ("preparing", "ready", "failed", "unsupported", "installed", "removed"))
    page = f"""<!doctype html>
<html lang="{code}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><link rel="manifest" href="manifest.webmanifest"><link rel="icon" href="icon-192.png">
<meta name="theme-color" content="{THEME}">
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: {THEME}; color: #ece8e0; }}
main {{ max-width: 520px; margin: 24px; padding: 28px; border-radius: 18px; background: #302f2c;
  box-shadow: 0 12px 32px rgba(0,0,0,.35); text-align: center; }}
img {{ border-radius: 14px; }} h1 {{ margin: 12px 0 4px; font-size: 1.5rem; }}
p {{ line-height: 1.45; }} .note {{ font-size: .9rem; color: #c2bcb1; }} #state {{ font-weight: 600; }}
.actions {{ display: flex; flex-wrap: wrap; gap: 10px; justify-content: center; margin-top: 18px; }}
button, a.button {{ font: inherit; padding: 10px 18px; border-radius: 10px; border: 1px solid #48453f;
  background: #383632; color: inherit; text-decoration: none; cursor: pointer; }}
#install {{ background: #d9825b; border-color: #d9825b; color: #1c1714; font-weight: 600; }}
</style></head>
<body data-scope="{html.escape(prefix)}" data-cache="{cache_name(prefix)}" {data}>
<main>
<img src="icon-192.png" alt="" width="72" height="72">
<h1>{title}</h1>
{f'<p class="note">{about}</p>' if about else ''}
<p id="state" role="status" aria-live="polite"></p>
<p class="note">{html.escape(texts["offline_note"])}</p>
<p class="note">{html.escape(texts["runtime_note"])}</p>
<p class="note">{html.escape(texts["until"])}</p>
<div class="actions">
<button id="install" type="button" hidden>{html.escape(texts["install"])}</button>
<a class="button" id="open" href="../">{html.escape(texts["open"])}</a>
<button id="remove" type="button" hidden>{html.escape(texts["remove"])}</button>
</div>
<p class="note" id="manual" hidden>{html.escape(texts["manual"])}</p>
</main>
<script src="install.js"></script>
</body></html>
"""
    return page.encode("utf-8")


def _manifest(record: dict, prefix: str, code: str) -> bytes:
    title = str(record.get("title") or "AppliCE")
    data = {"id": prefix, "name": title, "short_name": title[:24], "description": str(record.get("description") or ""),
            "start_url": prefix, "scope": prefix, "display": "standalone", "background_color": THEME,
            "theme_color": THEME, "lang": code,
            "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                      {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}]}
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


@lru_cache(maxsize=4)
def _static(name: str) -> bytes:
    return (ICON_DIR / ICONS[name]).read_bytes() if name in ICONS else (SHELL_DIR / name).read_bytes()


def policies(origin: str, prefix: str) -> dict[str, str]:
    """The policies of the install page and of the worker (the AppliCE's own pages keep theirs: serving.py)."""
    own = f"{origin.rstrip('/')}{prefix}"
    app = f"{own}{APP_DIR}/"
    page = "; ".join(("default-src 'none'", f"script-src {app}install.js", "style-src 'unsafe-inline'",
                      f"img-src {app}", f"manifest-src {app}", f"worker-src {app}sw.js", "connect-src 'none'",
                      "frame-src 'none'", "object-src 'none'", "form-action 'none'", "base-uri 'none'",
                      "frame-ancestors 'none'"))
    worker = f"default-src 'none'; connect-src {own} {origin.rstrip('/')}{serving.SHARED_VENDOR}"
    return {"page": page, "worker": worker}


def app_file(store: Any, record: dict, key: str, name: str, origin: str, accept_language: str | None,
             version: int | None = None) -> AppFile | None:
    """A file of the install page of `record` opened with `key` (already checked by the page route), or None (404).
    `version`: the version a share link shows (None = the current one)."""
    prefix = serving.page_prefix(record["id"], key)
    full = store.is_owner_key(record, key)          # the owner's key: no opaque sandbox, the whole AppliCE offline
    code = language(accept_language)
    rules = policies(origin, prefix)
    common = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-cache",
              "Vary": "Accept-Language"}
    if name == "":
        texts = _texts(code, full, key_expiry(key))
        return AppFile(_shell(record, prefix, texts, code), "text/html; charset=utf-8",
                       {**common, "Content-Security-Policy": rules["page"], "X-Frame-Options": "DENY"})
    if name == "manifest.webmanifest":
        return AppFile(_manifest(record, prefix, code), "application/manifest+json", common)
    if name == "sw.js":
        texts = _texts(code, full, key_expiry(key))
        files = offline_files(store, record, int(version or record["current_version"]), prefix, full)
        config = {"prefix": prefix, "cache": cache_name(prefix), "files": files, "maxBytes": MAX_FILE_BYTES,
                  "lang": code, "texts": {"offline": texts["offline"], "unknown": texts["unknown"]}}
        source = _static("worker.js").decode("utf-8").replace("__CARLEGID_APP_CONFIG__", json.dumps(config), 1)
        return AppFile(source.encode("utf-8"), "text/javascript; charset=utf-8",
                       {**common, "Content-Security-Policy": rules["worker"], "Service-Worker-Allowed": prefix})
    if name == "install.js":
        return AppFile(_static(name), "text/javascript; charset=utf-8", common)
    if name in ICONS:
        return AppFile(_static(name), "image/png", {**common, "Cache-Control": "public, max-age=86400"})
    return None
