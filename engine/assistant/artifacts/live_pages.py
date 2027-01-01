"""
A version's page as it is served, for the viewers that change in place (docs/ARTIFACTS.md §7 "Live versions") and for
the rendered comparison of two versions (visual_diff.py).

    page_of(service, artifact_id, user, version, against=None)
        {version, against, kind, path, html, morph, scope, reason}: the entry page's HTML (a document stored without
        its index.html: the page the engine renders from its Markdown; the kind's shared style sheet, a file of the
        version, kinds/kind_code.py, written in), without the runtime bridge, and whether the viewer may change the
        page it shows (version `against`) into this one IN PLACE (morph) instead of loading it:

          morph    only these kinds (MORPH_SCOPES), only when the entry page is the one file that changed, and for a
                   page (whose scripts may have drawn parts of it) only when neither version has a script; the
                   document and svg kinds' own scripts (the editor) are the same in every version and never draw the
                   content, so only their content element (scope) is changed
          reason   why not: "kind", "files", "scripts", "size", "" (morph allowed)

The page in the frame does the morph itself (runtime/bridge_live.py) when the interface asks; anything it refuses or
fails ends in the usual full reload.
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts import serving
from engine.assistant.artifacts.kinds import kind_code
from engine.assistant.artifacts.members import VIEWER
from engine.assistant.artifacts.store import ArtifactInvalid, entry_path
from engine.core.i18n import msg

MAX_PAGE_CHARS = 1_500_000            # a page longer than this is never sent (the viewer reloads it)
MAX_MORPH_CHARS = 600_000             # nor morphed
# kind -> the element changed in place ("" = the whole head and body)
MORPH_SCOPES = {"page": "", "document": "main.document", "svg": ".svg-view"}     # svg: the drawing's box (a div in
                                                                                  # the viewer, the main before it)
SCRIPT = re.compile(r"<script\b(?P<attributes>[^>]*)>", re.IGNORECASE)
DATA_TYPE = re.compile(r"""\btype\s*=\s*["']?(?:application/(?:ld\+)?json|text/(?:template|plain))""", re.IGNORECASE)


def has_script(html: str) -> bool:
    """A script that runs (a JSON island or a template does not)."""
    return any(not DATA_TYPE.search(found.group("attributes")) for found in SCRIPT.finditer(html or ""))


def entry_html(service: Any, record: dict, version: int) -> tuple[str, str, dict]:
    """(the entry page's HTML, its path, the version's manifest); ("", "", manifest) when it has no HTML entry."""
    manifest = service.store.manifest(record["id"], int(version))
    path = entry_path(record["kind"], manifest)
    if not path:
        return "", "", manifest
    data, _ = service.store.read_file(record["id"], int(version), path)
    text = data.decode("utf-8", "replace")
    if path.endswith(".md"):
        text = serving.markdown_page(text, record["title"])
    styles = [found for found in kind_code.linked(text, scripts=False) if found in manifest]
    if styles:                  # the kind's style sheet, a file of the version: written in (the page is shown alone)
        text = kind_code.inline_files(text, {found: service.store.read_file(record["id"], int(version), found)[0]
                                             for found in styles}, scripts=False)
    return text, path, manifest


def _others(manifest: dict, kind: str) -> dict[str, str]:
    """The files besides the entry page and the kind's source (what a morph cannot carry over), by their hash."""
    from engine.assistant.artifacts import rendering
    source = rendering.source_entry(kind, manifest)
    return {path: str(entry.get("sha256", "")) for path, entry in manifest.items()
            if path not in ("index.html", "index.md", source)}


def morph_reason(kind: str, html: str, manifest: dict, old_html: str | None, old_manifest: dict | None) -> str:
    if kind not in MORPH_SCOPES or old_html is None or old_manifest is None:
        return "kind"
    if _others(manifest, kind) != _others(old_manifest, kind):
        return "files"
    if len(html) > MAX_MORPH_CHARS or len(old_html) > MAX_MORPH_CHARS:
        return "size"
    if kind == "page" and (has_script(html) or has_script(old_html)):
        return "scripts"
    return ""


def page_of(service: Any, artifact_id: str, user: Any, version: int, against: int | None = None) -> dict[str, Any]:
    record = service.get_as(artifact_id, user, VIEWER)
    html, path, manifest = entry_html(service, record, int(version))
    if not path:
        raise ArtifactInvalid(msg("This version has no page"))
    old_html, old_manifest = None, None
    if against is not None and int(against) >= 1 and int(against) != int(version):
        old_html, _, old_manifest = entry_html(service, record, int(against))
    reason = morph_reason(record["kind"], html, manifest, old_html, old_manifest)
    too_long = len(html) > MAX_PAGE_CHARS
    return {"version": int(version), "against": int(against) if against is not None else None, "kind": record["kind"],
            "path": path, "html": "" if too_long else html, "truncated": too_long,
            "morph": not reason and not too_long, "scope": MORPH_SCOPES.get(record["kind"], ""),
            "reason": reason or ("size" if too_long else "")}


__all__ = ["MORPH_SCOPES", "entry_html", "has_script", "morph_reason", "page_of"]
