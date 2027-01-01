"""
EV-6 (EV26-11): impact before the edit. Before the first edit of a coding turn, a cheap list of what may depend on the
files about to change, built only from what is already there (no model call, no extra tool):

  importer         a file that imports the edited module: impact.py's Python / JS import graphs and the repository
                   index's resolved imports (observed)
  reference        a file that calls a symbol the edit touches: the index's references (observed when that file also
                   imports the edited module, inferred when the index matched the call by its name only, or the call
                   is unresolved and only the name matches)
  settings_reader  a file that reads a settings key the edited file holds (a YAML section / key, a settings class
                   field, a `settings.<section>.<key>` access): a text match, always inferred
  generated        a file whose header says it is generated and names the edited file as its source or its generator
                   (observed), or names its stem only (inferred); the regeneration command when the header gives one

Every link is labelled observed (seen in the index / graph) or inferred (name match); what could not be looked at is
said in `unknown` (no complete repository index, a file not in it, a capped graph, a language without an import graph).
The tests of the non-test consumers (impact.select_tests, the same selection the turn's runs use) feed the session's
impact and final runs (session_runs._selection_for). The model sees one short note, only when the list is not empty.

  preview(root, edited, words, framework, index)   -> ImpactList
  before_first_edit(loop, session, calls)          the loop hook (agent.impact_preview, off by default)
  tally(result, known, needed_tests, own_tests)    misses and needless checks against a fixture's known consumers
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

logger = logging.getLogger(__name__)

OBSERVED, INFERRED = "observed", "inferred"
IMPORTER, REFERENCE, SETTINGS_READER, GENERATED = "importer", "reference", "settings_reader", "generated"
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
CODE_SUFFIXES = {".py", *JS_SUFFIXES}
TEXT_SUFFIXES = {*CODE_SUFFIXES, ".md", ".rst", ".txt", ".json", ".yaml", ".yml", ".toml", ".html", ".css", ".go",
                 ".rs", ".java", ".kt", ".proto", ".sql", ".sh"}
YAML_SUFFIXES = {".yaml", ".yml"}
MAX_FILES = 5000                       # impact.MAX_GRAPH_FILES: the same cap as the import graphs
MAX_LINKS = 40
MAX_NOTE_LINKS = 8
MAX_TESTS = 8
MAX_KEYS = 60
MAX_NAME_FILES = 3                     # a name defined in more files than this is too common to match by name
HEADER_CHARS = 1200
MIN_NAME = 4
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
SETTINGS_ACCESS = re.compile(r"\bsettings\.([A-Za-z_]\w*)\.([A-Za-z_]\w*)")
CLASS_FIELD = re.compile(r"^\s{4}([a-z_][a-z0-9_]*)\s*:\s*[^=\n]+=", re.MULTILINE)
GENERATED_MARK = re.compile(r"(?:@generated|auto-?generated|\bgenerated\s+(?:by|from|with)\b|do not edit|"
                            r"never edit it by hand)", re.IGNORECASE)
PATH_TOKEN = re.compile(r"[\w.-]+(?:/[\w.-]+)+|[\w-]+\.(?:py|js|ts|json|yaml|yml|proto|sql|md)\b")
COMMAND = re.compile(r"\b(?:python3?|node)\s+([\w.-]+(?:/[\w.-]+)+\.(?:py|js|mjs|cjs))\b(?:\s+--?[\w-]+)*")
NOTE_TITLE = "[Impact before the edit] What may depend on the files you are about to change:"
FILE_SELECTING = {"pytest", "unittest", "node", "jest", "vitest", ""}


@dataclass
class Link:
    source: str                        # the file about to be edited
    consumer: str                      # the file that may depend on it
    kind: str                          # IMPORTER | REFERENCE | SETTINGS_READER | GENERATED
    basis: str                         # OBSERVED | INFERRED
    why: str


@dataclass
class ImpactList:
    links: list[Link] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    tests: dict[str, str] = field(default_factory=dict)        # test file -> why (the tests of the consumers)
    regenerate: list[str] = field(default_factory=list)        # commands the generated files' headers name
    elapsed_ms: float = 0.0

    @property
    def consumers(self) -> list[str]:
        return list(dict.fromkeys(link.consumer for link in self.links))

    def note(self) -> str:
        """The short note for the model ("" when nothing was found)."""
        if not self.links:
            return ""
        lines = [NOTE_TITLE]
        for link in self.links[:MAX_NOTE_LINKS]:
            lines.append(f"- {link.consumer}: {link.why} ({link.basis})")
        if len(self.links) > MAX_NOTE_LINKS:
            lines.append(f"- ... and {len(self.links) - MAX_NOTE_LINKS} more")
        if self.regenerate:
            lines.append("Regenerate after the change: " + "; ".join(self.regenerate[:3]))
        if self.tests:
            lines.append("Their tests run with yours: " + ", ".join(list(self.tests)[:MAX_TESTS]))
        if self.unknown:
            lines.append("Unknown: " + "; ".join(self.unknown[:3]))
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"links": [asdict(link) for link in self.links], "unknown": list(self.unknown), "tests": dict(self.tests),
                "regenerate": list(self.regenerate), "elapsed_ms": self.elapsed_ms}


class _Found:
    """The links found so far: one per (source, consumer), the first kind found kept unless an observed link comes
    after an inferred one (importers are looked at first: "imports it" says more than "calls a name in it")."""

    def __init__(self, edited: list[str]):
        self.edited = set(edited)
        self.links: dict[tuple[str, str], Link] = {}

    def add(self, source: str, consumer: str, kind: str, basis: str, why: str) -> None:
        if consumer in self.edited or consumer == source:
            return
        key = (source, consumer)
        known = self.links.get(key)
        if known is None or (known.basis == INFERRED and basis == OBSERVED):
            self.links[key] = Link(source, consumer, kind, basis, why)

    def ordered(self) -> list[Link]:
        rank = {OBSERVED: 0, INFERRED: 1}
        return sorted(self.links.values(), key=lambda link: (rank[link.basis], link.kind, link.consumer))[:MAX_LINKS]


def _read(root: Path, relative: str, limit: int | None = None) -> str:
    try:
        with open(root / relative, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit) if limit else handle.read()
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# Importers (impact.py's graphs) and references (the repository index)
# --------------------------------------------------------------------------- #

def _graph_importers(root: Path, edited: list[str], files: list[str], found: _Found, unknown: list[str]) -> None:
    from engine.coding.verification.impact import is_test_file, js_reverse_graph, python_reverse_graph

    python = [f for f in files if f.endswith(".py")]
    js = [f for f in files if PurePosixPath(f).suffix in JS_SUFFIXES]
    py_graph = python_reverse_graph(root, python) if any(e.endswith(".py") for e in edited) else {}
    js_graph = js_reverse_graph(root, js) if any(PurePosixPath(e).suffix in JS_SUFFIXES for e in edited) else {}
    for source in edited:
        suffix = PurePosixPath(source).suffix
        if suffix not in CODE_SUFFIXES:
            if suffix not in YAML_SUFFIXES and suffix not in (".md", ".json", ".txt", ".toml"):
                unknown.append(f"importers of {source}: no import graph for this kind of file")
            continue
        graph = py_graph if suffix == ".py" else js_graph
        for consumer in sorted(graph.get(source, ())):
            if not is_test_file(consumer):
                found.add(source, consumer, IMPORTER, OBSERVED, f"imports {source}")


def _index_links(index: Any, edited: list[str], words: set[str], found: _Found, unknown: list[str]) -> None:
    from engine.coding.verification.impact import is_test_file

    for source in edited:
        if PurePosixPath(source).suffix not in CODE_SUFFIXES:
            continue
        file_id = index.file_id(source)
        if file_id is None:
            unknown.append(f"{source} is not in the repository index: its references were not looked at")
            continue
        importers = {row["path"] for row in index.query(
            "SELECT DISTINCT f.path FROM imports i JOIN files f ON f.id = i.file_id WHERE i.target_file_id = ?",
            (file_id,))}
        for consumer in sorted(importers):
            if not is_test_file(consumer):
                found.add(source, consumer, IMPORTER, OBSERVED, f"imports {source}")
        symbols = [row for row in index.query("SELECT id, name FROM symbols WHERE file_id = ? AND exported = 1",
                                              (file_id,))]
        focus = [row for row in symbols if row["name"] in words] or symbols
        for symbol in focus[:MAX_KEYS]:
            name = symbol["name"]
            for row in index.query(
                    "SELECT DISTINCT f.path, r.target_id FROM refs r JOIN files f ON f.id = r.file_id "
                    "WHERE (r.target_id = ? OR (r.target_id IS NULL AND r.callee = ?)) AND r.file_id != ? "
                    "ORDER BY f.path LIMIT 200", (symbol["id"], name, file_id)):
                consumer = row["path"]
                if is_test_file(consumer):
                    continue
                if row["target_id"] is not None and consumer in importers:
                    found.add(source, consumer, REFERENCE, OBSERVED, f"calls {name}")
                elif row["target_id"] is not None:
                    found.add(source, consumer, REFERENCE, INFERRED, f"calls {name} (matched by name, no import seen)")
                elif len(name) >= MIN_NAME and _defined_in(index, name) <= MAX_NAME_FILES:
                    found.add(source, consumer, REFERENCE, INFERRED, f"calls a {name} (name match, unresolved)")


def _defined_in(index: Any, name: str) -> int:
    rows = index.query("SELECT COUNT(DISTINCT file_id) AS n FROM symbols WHERE name = ?", (name,))
    return int(rows[0]["n"]) if rows else 0


# --------------------------------------------------------------------------- #
# Settings keys and their readers
# --------------------------------------------------------------------------- #

def _yaml_keys(text: str) -> set[tuple[str, str]]:
    import yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return set()
    keys: set[tuple[str, str]] = set()
    for section, body in (data.items() if isinstance(data, dict) else ()):
        if isinstance(body, dict):
            keys |= {(str(section), str(key)) for key in body}
    return keys


def settings_keys(relative: str, text: str, words: set[str]) -> tuple[set[tuple[str, str]], set[str]]:
    """((section, key) pairs, field names whose section is unknown) the file holds, narrowed to the edit's words."""
    pairs: set[tuple[str, str]] = set()
    fields: set[str] = set()
    path = PurePosixPath(relative)
    if path.suffix in YAML_SUFFIXES:
        pairs = _yaml_keys(text)
        pairs = {pair for pair in pairs if pair[1] in words} or pairs        # the file holds them: all when unsure
    elif path.suffix in CODE_SUFFIXES:
        # a file that only READS a key links its other readers when the edit touches that access
        pairs = {(m.group(1), m.group(2)) for m in SETTINGS_ACCESS.finditer(text) if m.group(2) in words}
        if path.suffix == ".py" and any(part in ("settings", "config", "conf") or part.startswith(("settings", "config"))
                                        for part in path.parts):
            fields = set(CLASS_FIELD.findall(text))
    named = {name for name in fields if name in words} or fields
    return set(sorted(pairs)[:MAX_KEYS]), set(sorted(named)[:MAX_KEYS])


def _settings_readers(root: Path, edited: list[str], files: list[str], words: set[str], found: _Found) -> None:
    wanted: dict[str, list[tuple[re.Pattern, str]]] = {}
    for source in edited:
        pairs, fields = settings_keys(source, _read(root, source), words)
        patterns = [(re.compile(rf"\bsettings\.{re.escape(s)}\.{re.escape(k)}\b"), f"reads settings.{s}.{k}")
                    for s, k in sorted(pairs)]
        patterns += [(re.compile(rf"\bsettings\.\w+\.{re.escape(name)}\b|getattr\([^()]*settings[^()]*,\s*"
                                 rf"[\"']{re.escape(name)}[\"']"), f"reads the setting {name}")
                     for name in sorted(fields) if len(name) >= MIN_NAME]
        if patterns:
            wanted[source] = patterns
    if not wanted:
        return
    for consumer in files:
        if PurePosixPath(consumer).suffix not in CODE_SUFFIXES or consumer in wanted:
            continue
        text = _read(root, consumer)
        if "settings" not in text:
            continue
        for source, patterns in wanted.items():
            for pattern, why in patterns:
                if pattern.search(text):
                    found.add(source, consumer, SETTINGS_READER, INFERRED, why)
                    break


# --------------------------------------------------------------------------- #
# Generated files
# --------------------------------------------------------------------------- #

def _generated(root: Path, edited: list[str], files: list[str], found: _Found, regenerate: list[str]) -> None:
    stems = {source: PurePosixPath(source).stem for source in edited}
    for consumer in files:
        if PurePosixPath(consumer).suffix not in TEXT_SUFFIXES or consumer in stems:
            continue
        header = _read(root, consumer, HEADER_CHARS)
        if not GENERATED_MARK.search(header):
            continue
        named = set(PATH_TOKEN.findall(header))
        for source, stem in stems.items():
            if source in named or any(token.endswith("/" + source) for token in named):
                found.add(source, consumer, GENERATED, OBSERVED, f"generated from or by {source} (its header)")
            elif len(stem) >= MIN_NAME and re.search(rf"\b{re.escape(stem)}\b", header):
                found.add(source, consumer, GENERATED, INFERRED, f"generated, its header names {stem}")
            else:
                continue
            command = COMMAND.search(header)                  # only a generator script of this project
            if command and (root / command.group(1)).is_file():
                text = " ".join(command.group(0).split())
                if text not in regenerate:
                    regenerate.append(text)


# --------------------------------------------------------------------------- #
# The list
# --------------------------------------------------------------------------- #

def _project_text_files(root: Path) -> tuple[list[str], bool]:
    """The text files looked at: at most MAX_FILES Python, JS / TS and other files each (impact.py's graph cap)."""
    from engine.coding.workspace.worktrees import walk_project

    groups: dict[str, list[str]] = {"python": [], "js": [], "other": []}
    for path in walk_project(root):
        if path.suffix in TEXT_SUFFIXES:
            kind = "python" if path.suffix == ".py" else "js" if path.suffix in JS_SUFFIXES else "other"
            groups[kind].append(path.as_posix())
    capped = any(len(files) > MAX_FILES for files in groups.values())
    return [file for files in groups.values() for file in files[:MAX_FILES]], capped


def _tests_of(root: Path, consumers: list[str], framework: str) -> dict[str, str]:
    from engine.coding.verification.impact import is_test_file, select_tests

    sources = [c for c in consumers if PurePosixPath(c).suffix in CODE_SUFFIXES and not is_test_file(c)]
    if not sources or framework not in FILE_SELECTING:
        return {}
    selection = select_tests(root, sources, framework)
    return {test: f"{selection.reasons.get(test, 'related')} (impact before the edit)"
            for test in selection.files[:MAX_TESTS]}


def preview(root: Path, edited: list[str], words: set[str] | None = None, framework: str = "",
            index: Any = None) -> ImpactList:
    """The impact list of the files about to change (relative paths; module docstring). Never raises."""
    started = time.perf_counter()
    root = Path(root)
    edited = [e for e in dict.fromkeys(edited) if e and (root / e).is_file()]
    result = ImpactList()
    if not edited:
        return result
    words = set(words or ())
    found = _Found(edited)
    try:
        files, capped = _project_text_files(root)
        if capped:
            result.unknown.append(f"more than {MAX_FILES} files of one kind: the rest were not looked at")
        _graph_importers(root, edited, files, found, result.unknown)
        if index is None:
            from engine.coding.repo_index import existing_index
            index = existing_index(root)
        if index is None:
            result.unknown.append("no complete repository index: symbol references were not looked at")
        else:
            _index_links(index, edited, words, found, result.unknown)
        _settings_readers(root, edited, files, words, found)
        _generated(root, edited, files, found, result.regenerate)
        result.links = found.ordered()
        result.tests = _tests_of(root, result.consumers, framework)
    except Exception as exc:                              # a help before the edit: never breaks the turn
        logger.warning("Impact before the edit not computed: %s", exc)
        result.unknown.append(f"the impact list failed: {exc}")
    result.elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    return result


def edit_words(calls: list[dict]) -> set[str]:
    """The identifiers in the edit calls' texts (old / new text, content, symbol): the symbols and keys touched."""
    words: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, str):
            words.update(IDENTIFIER.findall(value[:200_000]))
        elif isinstance(value, dict):
            for key, item in value.items():
                if key != "path":
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    for call in calls:
        visit(call.get("arguments") or {})
    return words


# --------------------------------------------------------------------------- #
# The loop hook and the fixture tally
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "impact_preview", False))


async def before_first_edit(loop: Any, session: Any, calls: list[dict], paths: list[Path]) -> ImpactList | None:
    """
    At the first edit batch of the turn: the list, its tests given to the session, one note when not empty (it reaches
    the model with the batch's results: the first edit call is already written when its file becomes known). The
    caller runs it beside the baseline (loop_hooks.before_tool_calls), the framework detected before both.
    """
    settings = getattr(getattr(loop, "_services", None), "settings", None)
    if session is None or session.changed or getattr(session, "impact_preview", None) is not None \
            or not enabled(settings):
        return None
    session.impact_preview = ImpactList()                     # once per turn, even when it fails below
    try:                                                      # never raises: the baseline runs beside it
        edited = [r for r in (session.relative(p) for p in paths) if r]
        framework = getattr(session, "_framework", None)
        result = await asyncio.to_thread(preview, session.root, edited, edit_words(calls),
                                         framework.name if framework is not None else "")
        session.impact_preview = result
        session.preview_tests = dict(result.tests)
        note = result.note()
        if note:
            loop.add_note(note)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("impact_preview", f"{len(result.links)} links, {len(result.tests)} tests, "
                        f"{len(result.unknown)} unknown in {result.elapsed_ms} ms")
        return result
    except Exception as exc:
        logger.warning("Impact before the edit failed: %s", exc)
        return None


def tally(result: ImpactList, known: set[str], needed_tests: set[str], own_tests: set[str] | None = None) -> dict:
    """Against a fixture's known consumers and needed tests: what was listed, missed, extra and run needlessly."""
    listed = set(result.consumers)
    selected = set(result.tests) | set(own_tests or ())
    return {"listed": sorted(listed & known), "missed": sorted(known - listed), "extra": sorted(listed - known),
            "needless_checks": sorted(set(result.tests) - needed_tests), "missed_tests": sorted(needed_tests - selected),
            "observed": sum(1 for link in result.links if link.basis == OBSERVED),
            "inferred": sum(1 for link in result.links if link.basis == INFERRED)}


__all__ = ["ImpactList", "Link", "before_first_edit", "edit_words", "enabled", "preview", "settings_keys", "tally"]
