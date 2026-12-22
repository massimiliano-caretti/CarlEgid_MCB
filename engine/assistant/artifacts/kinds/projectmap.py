"""
The project map kind ("Mappa del progetto"): the modules of a code project on this computer, their imports, the
packages they use and the entry points, as a diagram to zoom, move, fold by folder and search; a node opens its file's
details (path, size, lines, its first lines, its imports and who imports it), and the whole map saves as an SVG or a
PNG picture. The page never reads the disk: to read the folder again the user asks CarlEgid in the chat (the page
says so).

  projectmap.md    the simple source (projectmap_text.parse): '# Title', 'folder: ~/code/my_app', optional
                   'exclude: tests, docs'. The model only names the folder
  projectmap.json  the map's data, written by CarlEgid's scan when the AppliCE is published
                   (engine/tools/artifacts/project_scan.py: Python imports, then JS / TS imports, read with code; never
                   guessed). A kind is pure, so it never reads the folder itself: without the data the page says how
                   to get it
  render           {"index.html": the page, the sources kept}: every folder and file is listed here, escaped, with its
                   imports (the page without the script, and its outline); assets/projectmap_layout.js lays the
                   diagram out in columns (who imports on the left, what is imported on the right; cycles drawn
                   below), assets/projectmap.js draws it: folders folded when the map is large, zoom and move with
                   the mouse, a finger or the keys, search, a details panel with links to the related files and the
                   file's first lines (the scan's "h": secrets masked, never an env file), assets/projectmap_export.js
                   saves the drawing as it is (open folders open) as SVG or PNG (assets/image_export.js)
  EXPORTS          html (the page), md (projectmap.md), json (the data), csv (one row a file)
"""

from __future__ import annotations

import csv
import io
import json
from functools import cache
from html import escape
from pathlib import PurePosixPath

from engine.assistant.artifacts.kinds import kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, kept_sources, size_problems,
                                                   text_export, text_of)
from engine.assistant.artifacts.kinds.page_text import NO_DOWNLOAD, span
from engine.assistant.artifacts.kinds.projectmap_text import data as checked, parse, to_markdown
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

ENTRY = "projectmap.md"
DATA = "projectmap.json"
LABELS = (
    mark("Project map"), mark("Search files"), mark("{n} matches"), mark("No match"), mark("Zoom in"),
    mark("Zoom out"), mark("Fit to screen"), mark("Expand all"), mark("Collapse all"), mark("Outline"), mark("Keys"),
    mark("Imports"), mark("Imported by"), mark("Packages"), mark("Standard library"), mark("Entry point"),
    mark("{count} files"), mark("{n} lines"), mark("Open the folder"), mark("Fold the folder"), mark("Close"),
    mark("Details"), mark("Files"), mark("move around"), mark("details / open"), mark("search"), mark("zoom"), mark("fit"),
    mark("{files} files, {imports} imports"), mark("Read on {date}"), mark("{n} files over the limit of {max}"),
    mark("{n} files too big to read their imports"), mark("{n} files left out by your rules"),
    mark("{n} files in virtual environments"), mark("{n} files excluded"), mark("{n} files not read"),
    mark("This map has no files yet: name the project's folder and ask CarlEgid to map it."), mark("First lines"),
    mark("Download"), mark("Download as SVG"), mark("Download as PNG"), mark("The image could not be made"),
    mark("To read the folder again, ask CarlEgid in the chat to update this map."), NO_DOWNLOAD,
)
REFRESH = "To read the folder again, ask CarlEgid in the chat to update this map."
EMPTY = "This map has no files yet: name the project's folder and ask CarlEgid to map it."
LEFT_LABELS = {"cap": "{n} files over the limit of {max}", "big": "{n} files too big to read their imports",
               "rules": "{n} files left out by your rules", "venv": "{n} files in virtual environments",
               "excluded": "{n} files excluded", "time": "{n} files not read", "unread": "{n} files not read"}
MAX_SHOWN_FILES = 1500                       # the scan's limit (project_scan.MAX_FILES), named in the "left out" note


def read(source: Source) -> tuple[dict, dict | None, list[str]]:
    """(the source's lines, the scan's data or None, problems that stop it)."""
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source and DATA not in source:
        return parse(""), None, [f"a project map needs {ENTRY}: 'folder: <the project's folder>' (~/code/my_app)"]
    lines = parse(text)
    found = None
    if DATA in source:
        value, problems = lenient.loads(text_of(source, DATA), DATA)
        if problems:
            return lines, None, problems
        found = checked(value)
        if found is None:
            return lines, None, [f"{DATA}: not a project map's data (it is written by CarlEgid's scan)"]
    plain = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", "<!--"))]
    if found is None and plain and not lines["folder"]:
        return lines, None, [f"{ENTRY}: name the project's folder: 'folder: ~/code/my_app'"]
    return lines, found, []


def folder(source: Source) -> str:
    """The folder projectmap.md names ("" none): what the scan reads."""
    return read(source)[0]["folder"]


def excluded(source: Source) -> tuple[str, ...]:
    return tuple(read(source)[0]["exclude"])


def _tree(files: list[dict]) -> dict:
    """{"": {"dirs": {name: subtree}, "files": [index]}} of the files' folders."""
    root: dict = {"dirs": {}, "files": []}
    for index, item in enumerate(files):
        node = root
        for part in PurePosixPath(item["p"]).parts[:-1]:
            node = node["dirs"].setdefault(part, {"dirs": {}, "files": []})
        node["files"].append(index)
    return root


def _outline(node: dict, files: list[dict]) -> str:
    items = []
    for name in sorted(node["dirs"]):
        items.append(f'<li class="pm-o-dir"><span>{escape(name)}/</span>{_outline(node["dirs"][name], files)}</li>')
    for index in node["files"]:
        item = files[index]
        imports = ", ".join(PurePosixPath(files[other]["p"]).name for other in item["i"][:12])
        more = f' <span class="pm-o-imp">→ {escape(imports)}</span>' if imports else ""
        entry = ' <span class="pm-o-entry">▶</span>' if item["e"] else ""
        items.append(f'<li><code>{escape(PurePosixPath(item["p"]).name)}</code>{entry}{more}</li>')
    return f"<ul>{''.join(items)}</ul>" if items else ""


def _left(found: dict) -> str:
    left = dict(found["left"])
    left["time"] = left.get("time", 0) + left.pop("unread", 0)
    notes = [span(LEFT_LABELS[key], n=count, **({"max": MAX_SHOWN_FILES} if key == "cap" else {}))
             for key, count in left.items() if count]
    return f'<p class="pm-left">{" · ".join(notes)}</p>' if notes else ""


def render_page(source: Source, title: str = "", shared: bool = False) -> str:
    """The page; `shared`: its code as the kind's shared files (page_code(), kind_code.py), else inline (the
    export)."""
    lines, found, _problems = read(source)
    name = lines["title"] or title.strip() or (found or {}).get("name") or "Project map"
    files = (found or {}).get("files") or []
    root = (found or {}).get("root") or lines["folder"]
    imports = sum(len(item["i"]) for item in files)
    facts = [f'<span class="pm-root">{escape(root)}</span>'] if root else []
    if files:
        facts.append(span("{files} files, {imports} imports", files=len(files), imports=imports))
    if found and found.get("scanned"):
        facts.append(f'<span class="pm-when" data-iso="{escape(found["scanned"])}">'
                     f'{span("Read on {date}", date=found["scanned"][:10])}</span>')
    subtitle = f'<p class="pm-sub">{escape(lines["subtitle"])}</p>' if lines["subtitle"] else ""
    tool = '<button type="button" class="pm-{0}" data-t-label="{1}" data-t-title="{1}" aria-label="{1}" title="{1}">{2}</button>'
    tools = ('<label class="pm-search"><span class="pm-vh" data-t="Search files">Search files</span>'
             '<input type="search" autocomplete="off" spellcheck="false" data-t-label="Search files"></label>'
             '<span class="pm-count" aria-live="polite"></span>'
             + tool.format("zoom-out", "Zoom out", "−") + tool.format("fit", "Fit to screen", "⤢")
             + tool.format("zoom-in", "Zoom in", "+") + '<span class="pm-sep" aria-hidden="true"></span>'
             + tool.format("open-all", "Expand all", "⊕") + tool.format("close-all", "Collapse all", "⊖")
             + '<details class="pm-export"><summary data-t-label="Download" data-t-title="Download" aria-label="Download"'
             ' title="Download">⤓</summary><div class="pm-menu">'
             f'<button type="button" data-export="svg">{span("Download as SVG")}</button>'
             f'<button type="button" data-export="png">{span("Download as PNG")}</button></div></details>')
    keys = (f'<p class="pm-keys" aria-hidden="true" hidden>{span("Keys")}: <kbd>←</kbd><kbd>↑</kbd><kbd>↓</kbd>'
            f'<kbd>→</kbd> {span("move around")} · <kbd>Enter</kbd> {span("details / open")} · <kbd>/</kbd> '
            f'{span("search")} · <kbd>+</kbd><kbd>−</kbd> {span("zoom")} · <kbd>0</kbd> {span("fit")}</p>')
    if files:
        stage = ('<div class="pm-main"><div class="pm-stage"><svg class="pm-svg" xmlns="http://www.w3.org/2000/svg" '
                 'role="presentation"></svg></div><aside class="pm-panel" role="region" data-t-label="Details" '
                 'aria-label="Details" hidden></aside></div>')
        outline = (f'<details class="pm-outline"><summary>{span("Outline")}</summary><div class="pm-list">'
                   f'{_outline(_tree(files), files)}</div></details>')
    else:
        stage = (f'<div class="pm-main pm-none"><p class="pm-empty">'
                 f'{span(EMPTY)}</p></div>')
        outline = ""
    refresh = f'<p class="pm-refresh">{span(REFRESH)}</p>' if files else ""
    payload = json.dumps({"title": name, "files": files}, ensure_ascii=False, separators=(",", ":"))
    body = (f'<div class="pm"><header class="pm-head"><div class="pm-titles"><h1>{escape(name)}</h1>{subtitle}'
            f'<p class="pm-facts">{" · ".join(facts)}</p></div><div class="pm-tools" role="toolbar" hidden>{tools}</div>'
            f'</header>{stage}<footer class="pm-foot">{_left(found) if found else ""}{refresh}{outline}{keys}'
            f'<p class="pm-status" role="status"></p><p class="pm-live" aria-live="polite"></p></footer></div>'
            f'<script type="application/json" id="pm-data">{json_island(payload)}</script>')
    return kind_code.page(page_code(), name, body, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every project map page (kind_code.py): its scripts and labels and its style
    sheet; the same bytes for every map."""
    script = "\n".join(asset(name) for name in ("applice_kit.js", "readable_view.js", "projectmap_layout.js",
                                                  "projectmap.js", "image_export.js", "projectmap_export.js"))
    return kind_code.build("projectmap", script, asset("projectmap.css"), LABELS, common=False)


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, shared=True).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Project map'}\n"}


def _data(source: Source) -> dict:
    lines, found, _problems = read(source)
    return {**lines, **(found or {"files": []})}


def _csv(source: Source, title: str) -> bytes:
    files = _data(source)["files"]
    importers: dict[int, list[int]] = {}
    for index, item in enumerate(files):
        for other in item["i"]:
            importers.setdefault(other, []).append(index)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["path", "language", "bytes", "lines", "entry point", "imports", "imported by", "packages",
                     "standard library"])
    for index, item in enumerate(files):
        writer.writerow([item["p"], item["l"], item["s"], item["n"], "yes" if item["e"] else "",
                         " ".join(files[other]["p"] for other in item["i"]),
                         " ".join(files[other]["p"] for other in importers.get(index, [])),
                         " ".join(item["x"]), " ".join(item["d"])])
    return out.getvalue().encode("utf-8")


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(read(source)[0]).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(_data(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "csv": text_export("csv", "text/csv; charset=utf-8", _csv),
}

KIND = Kind("projectmap", ENTRY, render, validate, EXPORTS,
            "a project map: the modules of a code project on this computer, their imports, packages and entry "
            "points, read by CarlEgid's scan; zoom, fold by folder, search (projectmap.md: 'folder: <path>')",
            blank=blank)
