"""
The kinds / templates of artifacts (docs/ARTIFACTS.md §5): pure renderers the artifact core calls.

  KINDS            {name: Kind}: document, slides, dashboard, design, react, mermaid, svg, code, spreadsheet,
                   whiteboard, voice, tracker, quiz, infographic, conceptmap, timeline, form, board, projectmap,
                   audiosummary, explainer, notebook (CodiCEBook)
                   ("page", the default, is plain HTML that the core serves as given and has no entry here)
  kind(name)       the Kind, or None
  render(name, source, title="")   the files of a version ({path: bytes}, index.html plus the sources)
  render_parts(...)       the same and the simple source files the kind folded into its own (removed from the version)
  export(name, fmt, source, title="")   ExportResult (ok=False with the reason when a tool is missing)
  blank(name, title="")   the source files {path: text} of an empty artifact of the kind ("page" too), ValueError
                          for an unknown kind
  declared(name, given, files=None)   the capabilities an artifact of the kind declares: what it was given plus the
                          kind's own plus what the given source files need (Kind.needs; a list of names is merged)
Kind, Export, ExportResult and Source are defined in base.py; the libraries react and mermaid ship are in vendored.py.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator, Mapping

from engine.assistant.artifacts.kinds.base import Export, ExportResult, Files, Kind, Source
from engine.assistant.artifacts.kinds.lenient import short

# name -> module of the kind, in the order the kinds are listed. A kind's module (and what it imports) is loaded the
# first time that kind is used, not at start-up: the names are known at once (test_kinds_registry checks each module's
# KIND.name matches its key).
MODULES = {"document": "document", "slides": "slides", "dashboard": "dashboard", "design": "design", "react": "react",
           "mermaid": "mermaid", "svg": "svg", "code": "code", "spreadsheet": "spreadsheet", "whiteboard": "whiteboard",
           "voice": "voice", "tracker": "tracker", "quiz": "quiz", "infographic": "infographic",
           "conceptmap": "conceptmap", "timeline": "timeline", "form": "form", "board": "kanban",
           "projectmap": "projectmap", "audiosummary": "audiosummary", "explainer": "explainer",
           "notebook": "notebook"}


class _Kinds(Mapping):
    """{name: Kind}, each Kind imported on first use."""

    def __getitem__(self, name: str) -> Kind:
        if name not in MODULES:
            raise KeyError(name)
        return importlib.import_module(f"{__name__}.{MODULES[name]}").KIND

    def __iter__(self) -> Iterator[str]:
        return iter(MODULES)

    def __len__(self) -> int:
        return len(MODULES)

    def __contains__(self, name: object) -> bool:
        return name in MODULES


KINDS: Mapping[str, Kind] = _Kinds()


def kind(name: str) -> Kind | None:
    return KINDS.get(name)


def render_parts(name: str, source: Source, title: str = "") -> tuple[Files, list[str]]:
    """(the files of a version, the source files the kind folded into its own: a simple sheet.csv / board.txt made
    into sheet.json / board.json, removed from the version). ValueError for an unknown kind or a source its validate
    refuses (at most 3 short problems)."""
    found = KINDS.get(name)
    if found is None:
        raise ValueError(f"unknown artifact kind: {name}")
    problems = found.validate(source)
    if problems:
        raise ValueError("; ".join(short(problems)))
    files = found.render(source, title=title)
    return {path: data for path, data in files.items() if data is not None}, \
        [path for path, data in files.items() if data is None]


def render(name: str, source: Source, title: str = "") -> Files:
    """The files of a version; raises ValueError for an unknown kind or a source its validate refuses."""
    return render_parts(name, source, title)[0]


def blank(name: str, title: str = "", language: str = "") -> dict[str, str]:
    """The source files of an empty artifact of kind `name`; its sample words (a subtitle, a sheet's name, a chart's
    labels) in the interface `language` ("" or unknown: English)."""
    from engine.assistant.artifacts.kinds.blanks import BLANKS

    found = KINDS.get(name)
    make = found.blank if found is not None and found.blank is not None else BLANKS.get(name)
    if make is None:
        raise ValueError(f"unknown artifact kind: {name}")
    return make(title, language)


def _merged(value, extra):
    if isinstance(value, list) and isinstance(extra, list):
        return value + [item for item in extra if item not in value]
    return value if value not in (None, False, True) or extra in (None, False) else extra


def declared(name: str, given, files=None):
    """The capabilities `given` (a dict, a list of names or None) with the kind's own added (voice -> speech) and
    those the source files need (`files` {path: text}: a dashboard's connectors)."""
    found = KINDS.get(name)
    own = dict(found.capabilities) if found is not None else {}
    if found is not None and found.needs is not None and files:
        own.update(found.needs(files))
    if not own:
        return given
    if isinstance(given, (list, tuple)):
        given = {str(item): True for item in given}
    if not isinstance(given, dict):
        return own
    return {**own, **given, **{key: _merged(given[key], own[key]) for key in own if key in given}}


def export(name: str, fmt: str, source: Source, title: str = "") -> ExportResult:
    found = KINDS.get(name)
    if found is None:
        return ExportResult(False, message=f"unknown artifact kind: {name}")
    chosen = found.exports.get(fmt)
    if chosen is None:
        return ExportResult(False, message=f"{name} exports {', '.join(found.exports)}, not {fmt}")
    missing = chosen.missing()
    return ExportResult(False, message=missing) if missing else chosen.run(source, title)


__all__ = ["KINDS", "Export", "ExportResult", "Files", "Kind", "Source", "blank", "declared", "export", "kind", "render",
           "render_parts"]
