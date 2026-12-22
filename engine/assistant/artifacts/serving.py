"""
Serving an artifact's page (docs/ARTIFACTS.md §2): the address of a page, the Content-Security-Policy and headers of
every served file, a Markdown document rendered into a styled page.

  /a/<id>/[@<key>/][v/<n>/]<path>        a file of the current (or the given) version; "" = the entry file
  /a/<id>/[@<key>/]_assets/<asset id>    a file of the asset store
  /a/<id>/@<key>/_app/<name>             the AppliCE installed as an app: CarlEgid's install page, manifest and
                                         service worker (install_app.py; interface.applice_install, off by default)

The key is the share token of a shared artifact or the owner's signed key (store.ArtifactStore.view_key): it sits in
the path so the page's relative files carry it too. The policy sandboxes the page (an opaque origin: no cookie, no
storage and no API of the interface) except the owner's own page on the artifacts origin (server.artifacts_port,
engine/api/artifacts_origin.py: another origin than the interface already, its storage kept per page by
isolation.py), allows scripts, styles, images and fonts only inline or from this artifact's own
files (and from the CDN allowlist only when interface.html_preview_network is on), and no fetch / XHR / WebSocket at
all: the runtime bridge of §4 is postMessage to the framing interface.

Caching (cache_control, etag): the libraries (_vendor/), the compiled files (_build/) and the assets are immutable, so
a second open loads them from the browser's cache; the page itself is revalidated (ETag = sha256, 304 when unchanged).

Compression (gzipped): a text file of 1 KiB or more goes out gzipped to a browser that accepts it (a spreadsheet's
page, 330 KB, travels as about 70 KB to a shared link or a LAN viewer), under its own ETag; the last compressed files
are kept in memory, so a page opened again is not compressed again.

Byte ranges (byte_range, range_allowed): every file answers one `Range: bytes=...` with 206 and Content-Range (416
when no byte of it is in the file), so an audio or video player can seek; a range is always of the plain bytes, under
the plain ETag, and If-Range with another validator gets the whole file.
"""

from __future__ import annotations

import gzip
import hashlib
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass

from engine.assistant.artifacts.kinds import kind_code, vendored
from engine.assistant.artifacts.kinds.vendored import BUILD as BUILD_PREFIX
from engine.assistant.artifacts.kinds.vendored import PREFIX as VENDOR_PREFIX
from engine.assistant.artifacts.store import ENTRY_HTML, entry_path, is_text

CDN_SOURCES = ("https://cdnjs.cloudflare.com", "https://cdn.jsdelivr.net/npm/", "https://unpkg.com")
SANDBOX = "sandbox allow-scripts allow-popups allow-modals allow-downloads"     # never allow-same-origin
APP_SEGMENT = "_app"                    # /a/<id>/@<key>/_app/: the AppliCE installed as an app (install_app.py)


@dataclass(frozen=True)
class PageAddress:
    key: str | None = None
    version: int | None = None
    path: str = ""
    asset: str | None = None
    app: str | None = None              # a file of the install page (install_app.py): "" = the page itself


def parse_address(rest: str) -> PageAddress | None:
    """What follows /a/<id>/, or None when it names nothing an artifact can serve."""
    parts = str(rest or "").split("/")
    key = None
    if parts and parts[0].startswith("@"):
        key = parts.pop(0)[1:] or None
    version = None
    if parts and parts[0] == "v":
        if len(parts) < 2 or not parts[1].isdigit() or len(parts[1]) > 9:
            return None
        version, parts = int(parts[1]), parts[2:]
    if parts and parts[0] == "_assets":
        return PageAddress(key, version, "", parts[1]) if len(parts) == 2 and version is None else None
    if parts and parts[0] == APP_SEGMENT:
        return PageAddress(key, None, "", None, parts[1]) if len(parts) == 2 and version is None and key else None
    return PageAddress(key, version, "/".join(parts))


def page_prefix(artifact_id: str, key: str | None = None, version: int | None = None) -> str:
    """The address a page is served under (always ending with '/')."""
    return f"/a/{artifact_id}/" + (f"@{key}/" if key else "") + (f"v/{version}/" if version else "")


def resolve(kind: str, manifest: dict, path: str) -> tuple[str | None, bool]:
    """(the file a requested path serves, True when the address needs a trailing '/' first). Only the manifest's own
    paths are ever returned: '..', absolute paths and anything not published are simply not found."""
    if path in ("", "/"):
        return entry_path(kind, manifest), False
    if path.endswith("/"):
        index = path + ENTRY_HTML
        return (index if index in manifest else None), False
    if path in manifest:
        return path, False
    return (None, True) if f"{path}/{ENTRY_HTML}" in manifest else (None, False)


def _host_source(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def content_security_policy(origin: str, artifact_id: str, host: str, network: bool, *, sandboxed: bool = True,
                            ancestor: str | None = None) -> str:
    """The policy of every file of one artifact: `origin` is scheme://host:port of the request, `host` its name.
    sandboxed=False only on the artifacts origin for the owner's own page (§2: another origin than the interface, so
    no opaque sandbox is needed and the HTTP cache works); `ancestor` then is the one origin that may frame it."""
    own = f"{origin.rstrip('/')}/a/{artifact_id}/"
    if not sandboxed:                       # the libraries one address for every artifact (shared_vendor)
        own += f" {origin.rstrip('/')}{SHARED_VENDOR}"
    cdn = (" " + " ".join(CDN_SOURCES)) if network else ""
    name = _host_source(host)
    ancestors = ancestor if ancestor else f"'self' http://{name}:* https://{name}:*"
    return "; ".join(((SANDBOX,) if sandboxed else ()) + (
        "default-src 'none'", f"script-src {own} 'unsafe-inline'{cdn}", f"style-src {own} 'unsafe-inline'{cdn}",
        f"img-src {own} data: blob:", f"media-src {own} data: blob:", f"font-src {own} data:{cdn}", "connect-src 'none'",
        "frame-src 'none'", "worker-src 'none'", "object-src 'none'", "form-action 'none'", "base-uri 'none'",
        f"frame-ancestors {ancestors}"))


# The vendored libraries at one address for every artifact of the artifacts origin: public code (pinned by sha256,
# vendored.py), so no key; a page served there without the sandbox loads them from it, and the browser keeps one copy
# for all of them (each page's own _vendor/ copy stays served for the opaque pages and the exports). The kinds' own
# shared page code (kind_code.py: "carlegid-<kind>.<sha>.js / .css", CarlEgid's code, the current version only) too
SHARED_VENDOR_ID = "_vendor"
SHARED_VENDOR = f"/a/{SHARED_VENDOR_ID}/"
# a script, a style sheet, a file a page fetches later by one of its data-* attributes (the CodiCEBook's CodeMirror in
# data-editor, the in-page editor in data-code, a tool's code in data-run / data-tools...): every such attribute of a
# tag, each pointed on its own (only the names the shared address serves are ever changed)
VENDOR_SCRIPT = re.compile(r'(\s(?:src|href|data-[a-z][a-z0-9-]{0,30})=")_vendor/([A-Za-z0-9._-]{1,120})(")',
                           re.IGNORECASE)
VENDOR_FONT = re.compile(r"(url\()_vendor/(katex-[0-9.]+/fonts/KaTeX_[A-Za-z0-9-]{1,40}\.woff2)(\))")


def shared_vendor_file(name: str) -> tuple[bytes, str] | None:
    """(bytes, type) of a vendored library, of KaTeX's fonts or of a kind's current page code by its file name, None
    for anything else."""
    for library, filename in vendored.FILES.items():
        if filename == name:
            return vendored.data(library), "text/css" if name.endswith(".css") else "text/javascript"
    if name in vendored.KATEX_FONTS:
        return vendored.blob(name), "font/woff2"
    return kind_code.shared_file(name)


def is_shared(name: str) -> bool:
    """A file name the shared address serves (a page's own copy of an older kind code is not)."""
    return (name in vendored.FILES.values() or name in vendored.KATEX_FONTS
            or kind_code.shared_file(name) is not None)


def shared_vendor(html: str) -> str:
    """The page with its <script src="_vendor/<file>">, <link href="_vendor/<file>">, data-*="_vendor/<file>" (the
    editor, a tool) and its style's url(_vendor/<KaTeX font>) pointed at SHARED_VENDOR (the files it serves only)."""
    known: dict[str, bool] = {}

    def point(found: re.Match) -> str:
        name = found.group(2)
        if name not in known:
            known[name] = is_shared(name)
        return found.group(1) + SHARED_VENDOR + name + found.group(3) if known[name] else found.group(0)
    return VENDOR_FONT.sub(point, VENDOR_SCRIPT.sub(point, html))


def cache_control(path: str = "", asset: bool = False) -> str:
    """Immutable for what never changes at its address: a vendored library (public code, a new version gets a new
    name), a compiled file named by its sha256 (_build/) and an asset of the asset store (its id); everything else,
    the page first, is checked again at each open (no-cache: a 304 when unchanged, see etag)."""
    if path.startswith(VENDOR_PREFIX):
        return "public, max-age=31536000, immutable"
    if asset or path.startswith(BUILD_PREFIX):
        return "private, max-age=31536000, immutable"
    return "private, no-cache"


def etag(data: bytes) -> str:
    """The strong validator of a served file: its sha256 (the same bytes the content-addressed store keeps)."""
    return '"' + hashlib.sha256(data).hexdigest() + '"'


def not_modified(if_none_match: str | None, tag: str) -> bool:
    """The browser already holds these bytes (If-None-Match lists the tag, or "*")."""
    given = [part.strip().removeprefix("W/") for part in str(if_none_match or "").split(",")]
    return tag in given or "*" in given


COMPRESS_MIN_BYTES = 1024
_COMPRESSED_KEPT = 64
_compressed: OrderedDict[str, bytes] = OrderedDict()
_compressed_lock = threading.Lock()


def gzip_tag(tag: str) -> str:
    """The ETag of the gzipped bytes of a file whose ETag is `tag` (another representation, another validator)."""
    return tag[:-1] + '-gz"' if tag.endswith('"') else tag + "-gz"


def accepts_gzip(data: bytes, mime: str, accept_encoding: str | None) -> bool:
    """The file is worth gzipping (text, 1 KiB or more) and the browser accepts gzip."""
    accepted = [part.split(";")[0].strip().lower() for part in str(accept_encoding or "").split(",")]
    return len(data) >= COMPRESS_MIN_BYTES and is_text(mime) and "gzip" in accepted


def gzipped(data: bytes, tag: str) -> bytes:
    """The gzipped bytes of a file whose ETag is `tag`; the last files compressed are kept by their ETag."""
    with _compressed_lock:
        kept = _compressed.get(tag)
        if kept is not None:
            _compressed.move_to_end(tag)
            return kept
    packed = gzip.compress(data, compresslevel=6, mtime=0)
    with _compressed_lock:
        _compressed[tag] = packed
        while len(_compressed) > _COMPRESSED_KEPT:
            _compressed.popitem(last=False)
    return packed


def response_headers(policy: str, path: str = "", asset: bool = False, tag: str = "") -> dict[str, str]:
    """Headers of a served artifact file. CORS "*" lets the sandboxed page (origin "null") load its own module scripts
    and fonts: the address already carries the key, and connect-src 'none' keeps the page itself from reading any."""
    headers = {"Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
               "Cache-Control": cache_control(path, asset), "Access-Control-Allow-Origin": "*"}
    if tag:
        headers["ETag"] = tag
    return headers


UNSATISFIABLE = (-1, -1)
_RANGE = re.compile(r"bytes=(\d*)-(\d*)", re.ASCII | re.IGNORECASE)


def byte_range(header: str | None, size: int) -> tuple[int, int] | None:
    """The one byte range a Range header asks for, as (first, last) with last included; None to send the whole file
    (no header, another unit, several ranges or a malformed one: RFC 9110 lets a server ignore those); UNSATISFIABLE
    when no byte of it is in the file."""
    found = _RANGE.fullmatch("".join(str(header or "").split()))
    if found is None or found.group(1) == found.group(2) == "":
        return None
    first, last = found.group(1), found.group(2)
    if first == "":                                             # bytes=-N: the last N bytes
        length = int(last)
        return (max(0, size - length), size - 1) if length and size else UNSATISFIABLE
    start = int(first)
    if last and int(last) < start:
        return None
    return UNSATISFIABLE if start >= size else (start, min(int(last) if last else size - 1, size - 1))


def range_allowed(if_range: str | None, tag: str) -> bool:
    """A range may be sent: no If-Range, or If-Range names these very bytes (a strong ETag; a date never matches,
    no Last-Modified is sent)."""
    return if_range is None or if_range.strip() == tag


def media_type(mime: str) -> str:
    return f"{mime}; charset=utf-8" if is_text(mime) else mime


# --------------------------------------------------------------------------- #
# Markdown documents (kind document)
# --------------------------------------------------------------------------- #


def markdown_page(text: str, title: str) -> str:
    """A self-contained, printable page (light / dark) of a Markdown document stored without its rendered index.html:
    the document kind's own renderer (raw HTML shown as text, dangerous link schemes dropped)."""
    from engine.assistant.artifacts.kinds.document import render_page
    return render_page(text, title)
