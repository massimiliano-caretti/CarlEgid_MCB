"""
The bridge between the artifact store and the kinds (engine/assistant/artifacts/kinds, docs/ARTIFACTS.md §5).

  rendered_changes(kind, title, manifest, changes, read, systems)   the files a kind adds to a version (its
                                                index.html, ..., the snapshot of a design system it imports)
  export(kind, fmt, manifest, read, title, assets)   a version exported by its kind (pdf, pptx, md, ...)
  source_entry(kind, manifest)                             the source file a version is written in (diffs, reads)

A "page" has no kind entry: its files are served as given (exported as html, or as mp4: its animation recorded by
kinds/page_media.py). Every other kind keeps the sources the assistant (or the page) gave and renders index.html from
them at each publish; a restore copies a version and does not render again.
"""

from __future__ import annotations

from collections.abc import Callable

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import design_tokens
from engine.assistant.artifacts.kinds.base import ExportResult, slug
from engine.assistant.artifacts.kinds.page_media import page_mp4
from engine.assistant.artifacts.kinds.vendored import is_vendored

Read = Callable[[str, dict], bytes]          # (path, manifest entry) -> the file's bytes
Systems = Callable[[str], "dict | None"]     # a design system's id -> {"title", "tokens"} when the owner may use it
ENTRY_HTML = "index.html"
PAGE_MEDIA = {"mp4": lambda files, title: page_mp4(files, f"{slug(title or 'animation')}.mp4")}


def _sources(manifest: dict, read: Read, given: dict[str, bytes] | None = None) -> dict[str, bytes]:
    """The version's source files: everything but the rendered index.html and the vendored libraries (_vendor/,
    written again by the kind at each render: never read back)."""
    given = given or {}
    return {path: given[path] if path in given else read(path, entry)
            for path, entry in manifest.items() if path != ENTRY_HTML and not is_vendored(path)}


def rendered_changes(kind: str, title: str, manifest: dict, changes: list, read: Read,
                     systems: Systems | None = None) -> list[tuple[str, bytes | None]]:
    """(path, bytes) of the files the kind renders that differ from the sources, (path, None) for a simple source
    it folded into its own file (sheet.csv into sheet.json...); [] for a page.
    The generated files of the previous version this render no longer makes (a library the component stopped
    importing, the previous _build/ file) are removed from `manifest` itself, the new version's manifest.
    `systems` reads a design system the sources import (design_systems.py): its snapshot goes in the version.
    Raises ValueError with the kind's reasons when the sources are refused."""
    if kinds.kind(kind) is None:
        return []
    given = {change.path: change.data for change in changes if change.data is not None}
    source = _sources(manifest, read, given)
    before = dict(source)
    dropped = _attach_system(kind, source, systems) if systems is not None else []
    files, removed = kinds.render_parts(kind, source, title=title)
    removed = removed + dropped
    for path in [path for path in manifest if is_vendored(path) and path not in files]:
        del manifest[path]
    return [(path, data) for path, data in files.items() if before.get(path) != data] + [(path, None) for path in removed]


def _attach_system(kind: str, source: dict, systems: Systems) -> list[str]:
    """The snapshot of the design system the sources import put into `source` (refreshed when the system can be
    read, kept when it was this system's and now cannot); the paths to drop (an import removed or changed)."""
    wanted = design_tokens.wanted_system(kind, source)
    held = design_tokens.snapshot(source)
    if not wanted:
        if design_tokens.SYSTEM_FILE in source:
            del source[design_tokens.SYSTEM_FILE]
            return [design_tokens.SYSTEM_FILE]
        return []
    found = systems(wanted)
    if found is not None:
        source[design_tokens.SYSTEM_FILE] = design_tokens.snapshot_bytes(wanted, found["title"], found["tokens"])
    elif held and held.get("id") != wanted:
        del source[design_tokens.SYSTEM_FILE]
        return [design_tokens.SYSTEM_FILE]
    return []


def export(kind: str, fmt: str, manifest: dict, read: Read, title: str = "",
           assets: dict[str, bytes] | None = None) -> ExportResult:
    """`assets`: files of the asset store the export may need ({"_assets/<id>": bytes}: a deck's uploaded pictures)."""
    if kinds.kind(kind) is None:
        if fmt == "html" and ENTRY_HTML in manifest:
            return ExportResult(True, filename="index.html", media_type="text/html",
                                content=read(ENTRY_HTML, manifest[ENTRY_HTML]))
        if fmt in PAGE_MEDIA and ENTRY_HTML in manifest:            # a page's picture or animation (page_media.py)
            return PAGE_MEDIA[fmt]({path: read(path, entry) for path, entry in manifest.items()}, title)
        return ExportResult(False, message="a page downloads as its own files (html)")
    source = _sources(manifest, read)
    source.update(assets or {})
    return kinds.export(kind, fmt, source, title=title)


def export_assets(kind: str, fmt: str, manifest: dict, read: Read) -> tuple[str, ...]:
    """The asset store's files an export of this version needs, by id (a voice studio's newest audio, an animated
    explanation's narration under its video, the large figures of a CodiCEBook's outputs)."""
    if kind == "notebook" and fmt in ("ipynb", "html"):
        from engine.assistant.artifacts.kinds import notebook
        return notebook.output_assets(_sources(manifest, read))
    if kind == "explainer" and fmt == "mp4":
        from engine.assistant.artifacts.kinds import explainer
        return explainer.audio_assets(_sources(manifest, read))
    if kind != "voice" or fmt not in ("wav", "mp3"):
        return ()
    from engine.assistant.artifacts.kinds import voice
    return voice.audio_assets(_sources(manifest, read))


def formats(kind: str) -> list[str]:
    found = kinds.kind(kind)
    return sorted(found.exports) if found is not None else ["html", *PAGE_MEDIA]


def source_entry(kind: str, manifest: dict) -> str | None:
    """The file a version is written in: the kind's source (index.md, slides.md / slides.json, ...) when present, else
    a file with the entry's name and another extension (App.tsx for App.jsx, snippet.py for snippet.txt)."""
    found = kinds.kind(kind)
    if found is not None:
        if found.entry in manifest:
            return found.entry
        stem = found.entry.rsplit(".", 1)[0] + "."
        for path in sorted(manifest):
            if path.startswith(stem) and path != ENTRY_HTML:
                return path
        for path in sorted(manifest):
            if path != ENTRY_HTML and path.rsplit(".", 1)[-1] in ("md", "json", "csv"):
                return path
    return ENTRY_HTML if ENTRY_HTML in manifest else None
