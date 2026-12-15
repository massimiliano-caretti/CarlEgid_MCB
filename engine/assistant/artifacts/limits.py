"""
The named constants of the artifacts store (docs/ARTIFACTS.md §1): the kinds, the capabilities, the limits and the
file types an artifact may hold. store.py imports them from here (and they stay importable from store.py).
"""

from __future__ import annotations

import re

KINDS = ("page", "document", "slides", "dashboard", "design", "react", "mermaid", "svg", "code", "spreadsheet",
         "whiteboard", "voice", "tracker", "quiz", "infographic", "conceptmap",
         "timeline", "form", "board", "projectmap", "audiosummary", "explainer", "notebook")
DEFAULT_KIND = "page"
# A kind a setting turns off (interface.<switch>: false): not offered by GET /api/artifacts/kinds, refused when created
KIND_SWITCHES = {"notebook": "notebook"}
KIND_NAMES = {"notebook": "CodiCEBook"}
# The project's own names keep their exact capitals in titles and descriptions, whoever wrote them (a model, a
# lower-cased label): "codicebook", "Codice Book", "applice" -> CodiCEBook, AppliCE. Whole words only.
_NAMES = ((re.compile(r"(?<![\w/.-])codice[ -]?book(s?)(?![\w/.-])", re.IGNORECASE), r"CodiCEBook\1"),
          (re.compile(r"(?<![\w/.-])applice(?![\w/.-])", re.IGNORECASE), "AppliCE"))


def spelled(text):
    """`text` with CodiCEBook and AppliCE spelled exactly; anything that is not a string is returned as it is."""
    if not isinstance(text, str):
        return text
    for pattern, name in _NAMES:
        text = pattern.sub(name, text)
    return text


def switched_off(settings: object, kind: str) -> str:
    """Why `kind` may not be created under these settings ("" = it may)."""
    switch = KIND_SWITCHES.get(kind)
    if switch is None or getattr(getattr(settings, "interface", None), switch, True) is not False:
        return ""
    return f"{KIND_NAMES.get(kind, kind)} is switched off in the settings (interface.{switch})"


def offered_kinds(settings: object) -> list[str]:
    """The kinds these settings let a user create."""
    return [kind for kind in KINDS if not switched_off(settings, kind)]
PRIVATE, SHARED = "private", "shared"
VISIBILITIES = (PRIVATE, SHARED)
AUTHORS = ("assistant", "user", "page", "kernel")   # kernel: a CodiCEBook run written in (runtime/kernel_results.py)
CAPABILITIES = ("storage", "db", "viewer", "ask", "files", "comments", "connectors", "chat_files", "speech",
                "kernel")   # §4, served by ART-C (kernel: a CodiCEBook only, runtime/kernel.py)
ENTRY_HTML, ENTRY_MARKDOWN = "index.html", "index.md"
RUNTIME_TABLES = ("artifact_kv", "artifact_db", "artifact_comments", "artifact_permissions", "artifact_seen",
                  "artifact_members", "artifact_grants")  # 15, 16, 17, 19

# Limits (§1)
MAX_TEXT_FILE_BYTES = 16 * 1024 * 1024          # the page and every text file
MAX_BINARY_FILE_BYTES = 15 * 1024 * 1024
MAX_FILES_PER_PUBLISH = 255
MAX_FILES_PER_VERSION = 511
MAX_VERSION_BYTES = 256 * 1024 * 1024
MAX_ASSETS = 255
MAX_ASSETS_BYTES = 256 * 1024 * 1024
MAX_PATH_CHARS = 512
MAX_TITLE_CHARS = 200
MAX_DESCRIPTION_CHARS = 1000
MAX_ICON_CHARS = 40
MAX_LABEL_CHARS = 60
MAX_CAPABILITIES_CHARS = 8000
MAX_LISTED = 200
VIEW_KEY_SECONDS = 12 * 3600                    # the owner's signed key in a page address (serving.py)
VIEW_KEY_STEP_SECONDS = 3600                    # its expiry rounded up to the hour: one address (one cache entry) per hour

# First segments a file may not use: /a/<id>/v/<n>/ names a version, /a/<id>/_assets/<asset> an asset, /a/<id>/@<key>/
# _app/ the install page of the AppliCE as an app (install_app.py), "@..." a key
RESERVED_FIRST_SEGMENTS = frozenset({"v", "_assets", "_app"})

TEXT_TYPES = {
    ".html": "text/html", ".htm": "text/html", ".css": "text/css", ".js": "text/javascript",
    ".mjs": "text/javascript", ".json": "application/json", ".map": "application/json", ".md": "text/markdown",
    ".txt": "text/plain", ".csv": "text/csv", ".tsv": "text/tab-separated-values", ".svg": "image/svg+xml",
    ".xml": "application/xml", ".jsx": "text/plain", ".tsx": "text/plain", ".ts": "text/plain", ".mmd": "text/plain",
    ".ipynb": "application/x-ipynb+json",                     # the notebook kind's source (CodiCEBook)
}
BINARY_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".avif": "image/avif", ".ico": "image/x-icon", ".bmp": "image/bmp", ".woff": "font/woff", ".woff2": "font/woff2",
    ".ttf": "font/ttf", ".otf": "font/otf", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".m4a": "audio/mp4", ".mp4": "video/mp4", ".webm": "video/webm", ".pdf": "application/pdf",
    ".wasm": "application/wasm",
}
TEXT_MIME = frozenset(TEXT_TYPES.values())
BINARY_MIME = frozenset(BINARY_TYPES.values())
ASSET_MIME_PREFIXES = ("image/", "video/", "audio/", "font/", "application/pdf")
