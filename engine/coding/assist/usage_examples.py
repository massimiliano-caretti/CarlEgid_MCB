"""
Real usage examples of a library symbol, for the long tail of libraries a small model barely saw in training.

A signature (api_cards / lookup_api) says WHAT the parameters are; an example says how they are combined in
practice. Examples are taken, in this order, from places that are true for the INSTALLED version:

  1. project    the project's own code calling the name (repository index refs when a build exists, else a
                bounded walk of the source files); a file must mention the package to count, definitions skipped
  2. docstring  doctest blocks (`>>>`) of the installed object's docstring, read by ONE subprocess of the
                project's interpreter (it imports the module, so it runs in the chat's sandbox, or restricted to the
                standard library and packages installed outside the project: api_cards.run_json_script); that
                subprocess also reports where the package lives and the README shipped in its distribution metadata
  3. package    the installed package's own tests/, examples/, docs/ folders and README code blocks
                (Python: the package folder in site-packages; JS/TS: node_modules/<pkg>)

Everything is bounded: time budget, file caps, byte caps, a char budget on the result. Nothing raises into the
caller: failures give fewer (or no) examples.

    examples = find_usage_examples(root, "polars.DataFrame.group_by", python)
    text = render_examples("polars.DataFrame.group_by", examples)
"""

from __future__ import annotations

import logging
import re
import sys
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.assist.api_cards import package_dir, package_version, run_json_script
from engine.coding.turn.project_knowledge import walk_sources
from engine.coding.strategies.test_runner import project_python
from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_CHARS = 1500
DEFAULT_TIMEOUT_S = 8.0
PROJECT_SEARCH_S = 2.0              # wall-clock budget of the project search
PACKAGE_SEARCH_S = 2.0              # wall-clock budget of the installed package search
MAX_PROJECT_FILES = 3000
MAX_PACKAGE_FILES = 400
MAX_FILE_BYTES = 300_000
MAX_SNIPPET_LINES = 8
MAX_SNIPPET_LINE_CHARS = 160
MAX_README_CHARS = 100_000
EXAMPLE_FOLDERS = ("examples", "example", "tests", "test", "docs", "doc", "samples")
PACKAGE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".md", ".rst", ".txt"}
DEFINITION = re.compile(r"^\s*(?:async\s+)?(?:def|function|func|class|fn)\s")
COMMENT = re.compile(r"^\s*(?:#|//|\*|/\*)")

# Runs in the PROJECT's interpreter. stdin: {"name": dotted}. Prints ONE JSON object: doctest blocks of the object's
# docstring, the folder of the top-level package and the README of its distribution (metadata long description).
DOCS_SCRIPT = textwrap.dedent('''
    import importlib, inspect, json, os, sys, warnings
    warnings.simplefilter("ignore")
    OUT = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    request = json.loads(sys.stdin.read() or "{}")
    parts = str(request.get("name", "")).split(".")
    result = {"doctests": [], "package_dir": "", "readme": "", "version": ""}
    obj = None
    for used in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:used]))
        except BaseException:
            continue
        try:
            for attr in parts[used:]:
                obj = getattr(obj, attr)
        except BaseException:
            obj = None
        break
    top = sys.modules.get(parts[0])
    if top is not None and getattr(top, "__file__", None):
        path = os.path.dirname(top.__file__) if top.__file__.endswith("__init__.py") else top.__file__
        result["package_dir"] = path
    blocks, current = [], []
    for line in (inspect.getdoc(obj) or "").splitlines() if obj is not None else []:
        stripped = line.strip()
        if stripped.startswith((">>>", "...")) or (current and stripped):
            current.append(line)
        elif current:
            blocks.append("\\n".join(current)); current = []
    if current:
        blocks.append("\\n".join(current))
    result["doctests"] = [b for b in blocks if ">>>" in b][:6]
    try:
        from importlib import metadata
        dist = None
        try:
            dist = metadata.distribution(parts[0])
        except Exception:
            names = getattr(metadata, "packages_distributions", lambda: {})().get(parts[0], [])
            dist = metadata.distribution(names[0]) if names else None
        if dist is not None:
            result["version"] = dist.version
            meta = dist.metadata
            readme = meta.get_payload() if hasattr(meta, "get_payload") else ""
            result["readme"] = (readme or meta.get("Description") or "")[:100000]
    except Exception:
        pass
    OUT.write(json.dumps(result) + "\\n")
    OUT.flush()
''')


@dataclass
class Example:
    """A real usage example: where it comes from and a few lines of code."""
    source: str                     # "project: app/x.py:12" | "docstring of pkg.f" | "package pkg 1.2: tests/t.py:40"
    snippet: str
    kind: str                       # "project" | "docstring" | "package"


# --------------------------------------------------------------------------- #
# Matching and snippets
# --------------------------------------------------------------------------- #

def call_pattern(name: str) -> re.Pattern:
    """A call of the name's last part (`x.last(` / `last(`); for a bare package name, any `pkg.member(` call."""
    parts = name.split(".")
    if len(parts) == 1:
        return re.compile(rf"(?<![\w$]){re.escape(parts[0])}\.[A-Za-z_$][\w$]*\s*\(")
    return re.compile(rf"(?<![\w$]){re.escape(parts[-1])}\s*\(")


def _extent(lines: list[str], index: int) -> int:
    """Index after the call that starts on lines[index] (its parentheses balanced), at most MAX_SNIPPET_LINES."""
    depth, end = 0, index
    for end in range(index, min(len(lines), index + MAX_SNIPPET_LINES)):
        depth += lines[end].count("(") + lines[end].count("[") - lines[end].count(")") - lines[end].count("]")
        if depth <= 0:
            break
    return end + 1


def snippet_at(lines: list[str], index: int) -> str:
    """The matched line with one line of context before and the rest of the call after it, dedented and capped."""
    start = index - 1 if index > 0 and lines[index - 1].strip() and not DEFINITION.match(lines[index - 1]) else index
    end = min(_extent(lines, index) + 1, start + MAX_SNIPPET_LINES, len(lines))
    chunk = [line.rstrip()[:MAX_SNIPPET_LINE_CHARS] for line in lines[start:end]]
    while chunk and not chunk[-1].strip():
        chunk.pop()
    return textwrap.dedent("\n".join(chunk))


def matching_lines(text: str, pattern: re.Pattern) -> list[int]:
    """0-based indexes of the lines calling the name (definitions and comments skipped)."""
    found = []
    for index, line in enumerate(text.splitlines()):
        if pattern.search(line) and not DEFINITION.match(line) and not COMMENT.match(line):
            found.append(index)
    return found


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# 1. The project's own code
# --------------------------------------------------------------------------- #

def _indexed_files(root: Path, last: str) -> list[str]:
    """Relative files that call `last` according to an existing repository index ([] when none is built)."""
    try:
        from engine.coding.repo_index import existing_index
        index = existing_index(root)
        if index is None:
            return []
        rows = index.query("SELECT DISTINCT f.path FROM refs r JOIN files f ON f.id = r.file_id "
                           "WHERE r.callee = ? LIMIT 60", (last,))
        return [str(row[0]) for row in rows]
    except Exception as exc:
        logger.debug("usage examples: repository index not usable: %s", exc)
        return []


def _mentions_package(text: str, package: str) -> bool:
    return re.search(rf"(?<![\w$@/.-]){re.escape(package)}(?![\w$-])", text) is not None


def project_examples(root: Path, name: str, package: str, limit: int, exclude: set[str] | None = None,
                     time_budget_s: float = PROJECT_SEARCH_S) -> list[Example]:
    """Calls of the name in the project's files that mention its package (one example per file first)."""
    pattern = call_pattern(name)
    last = name.split(".")[-1]
    deadline = time.monotonic() + time_budget_s
    indexed = _indexed_files(root, last)
    candidates = indexed + [str(p) for p in walk_sources(root, MAX_PROJECT_FILES) if str(p) not in indexed]
    examples: list[Example] = []
    for relative in candidates:
        if len(examples) >= limit or time.monotonic() > deadline:
            break
        if exclude and relative in exclude:
            continue
        text = _read(root / relative)
        if not text or last not in text or not _mentions_package(text, package):
            continue
        lines = text.splitlines()
        hits = matching_lines(text, pattern)
        if hits:
            examples.append(Example(f"project: {Path(relative).as_posix()}:{hits[0] + 1}", snippet_at(lines, hits[0]),
                                    "project"))
    return examples


# --------------------------------------------------------------------------- #
# 2. Docstring doctests (+ where the package lives)
# --------------------------------------------------------------------------- #

def python_docs(root: Path, name: str, python: str, timeout_s: float, *, context: "ToolContext | None" = None,
                trusted: bool = False) -> dict:
    """{"doctests", "package_dir", "readme", "version"} from the project's interpreter ({} on failure)."""
    records = run_json_script(python, DOCS_SCRIPT, {"name": name}, root, timeout_s, context=context, trusted=trusted,
                              label="usage examples")
    return records[-1] if records else {}


def docstring_examples(name: str, doctests: list[str], limit: int) -> list[Example]:
    """Doctest blocks, those mentioning the name's last part first."""
    last = name.split(".")[-1]
    ranked = sorted(doctests, key=lambda block: last not in block)
    examples = []
    for block in ranked[:limit]:
        lines = textwrap.dedent(block).splitlines()[:MAX_SNIPPET_LINES]
        examples.append(Example(f"docstring of {name}", "\n".join(l[:MAX_SNIPPET_LINE_CHARS] for l in lines),
                                "docstring"))
    return examples


# --------------------------------------------------------------------------- #
# 3. The installed package's examples / tests / docs / README
# --------------------------------------------------------------------------- #

FENCE = re.compile(r"^```[\w+-]*\n(.*?)^```", re.MULTILINE | re.DOTALL)


def readme_examples(readme: str, name: str, label: str, limit: int) -> list[Example]:
    """Fenced code blocks of a README that call the name."""
    pattern = call_pattern(name)
    examples = []
    for match in FENCE.finditer(readme[:MAX_README_CHARS]):
        block = match.group(1)
        hits = matching_lines(block, pattern)
        if hits:
            examples.append(Example(label, snippet_at(block.splitlines(), hits[0]), "package"))
            if len(examples) >= limit:
                break
    return examples


def _example_files(base: Path, deadline: float) -> list[Path]:
    """Files under the example / test / docs folders of an installed package (bounded walk)."""
    found: list[Path] = []
    for directory, subdirs, files in foreign_dirs.walk(base):
        if time.monotonic() > deadline or len(found) >= MAX_PACKAGE_FILES:
            break
        subdirs[:] = sorted(d for d in subdirs if not d.startswith(".") and d not in ("node_modules", "__pycache__"))
        inside = any(part in EXAMPLE_FOLDERS for part in Path(directory).relative_to(base).parts)
        if not inside:
            continue
        found += [Path(directory) / f for f in sorted(files) if Path(f).suffix.lower() in PACKAGE_SUFFIXES]
    return found[:MAX_PACKAGE_FILES]


def package_file_examples(base: Path, name: str, label: str, limit: int,
                          time_budget_s: float = PACKAGE_SEARCH_S) -> list[Example]:
    """Calls of the name in the package's own examples / tests / docs (one per file)."""
    pattern = call_pattern(name)
    last = name.split(".")[-1]
    deadline = time.monotonic() + time_budget_s
    examples: list[Example] = []
    for path in _example_files(base, deadline):
        if len(examples) >= limit or time.monotonic() > deadline:
            break
        text = _read(path)
        if last not in text:
            continue
        hits = matching_lines(text, pattern)
        if hits:
            relative = path.relative_to(base.parent).as_posix()
            examples.append(Example(f"{label}: {relative}:{hits[0] + 1}", snippet_at(text.splitlines(), hits[0]),
                                    "package"))
    return examples


def js_package_of(root: Path, name: str) -> str:
    """The node_modules package a dotted name starts with ("" when none is installed)."""
    parts = name.split(".")
    for used in range(len(parts), 0, -1):
        candidate = ".".join(parts[:used])
        if package_dir(root, candidate):
            return candidate
    return ""


def _readme_of(folder: Path) -> str:
    for candidate in ("README.md", "readme.md", "Readme.md", "README.markdown"):
        text = _read(folder / candidate)
        if text:
            return text
    return ""


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def _fits(examples: list[Example], extra: Example, budget_chars: int) -> bool:
    used = sum(len(e.source) + len(e.snippet) + 8 for e in examples)
    return used + len(extra.source) + len(extra.snippet) + 8 <= budget_chars


def find_usage_examples(root: Path | str, name: str, python: str | None = None, max_examples: int = 3,
                        budget_chars: int = DEFAULT_BUDGET_CHARS, timeout_s: float = DEFAULT_TIMEOUT_S,
                        exclude_files: set[str] | None = None, *, context: "ToolContext | None" = None,
                        trusted: bool = False) -> list[Example]:
    """
    Up to max_examples real examples of `name` (dotted: "polars.DataFrame.group_by", "lodash.debounce"), project
    code first, then docstring doctests, then the installed package's files. exclude_files: project-relative paths
    to skip (e.g. the file being edited). `context`: the chat's tool context, whose sandbox runs the docstring
    lookup (see run_json_script; `trusted` only for callers that isolate the run themselves). Never raises.
    """
    try:
        return _find(Path(root), name.strip(), python, max_examples, budget_chars, timeout_s, exclude_files,
                     context, trusted)
    except Exception as exc:
        logger.warning("usage examples failed for %s: %s", name, exc)
        return []


def _find(root: Path, name: str, python: str | None, max_examples: int, budget_chars: int, timeout_s: float,
          exclude_files: set[str] | None, context: "ToolContext | None" = None, trusted: bool = False) -> list[Example]:
    if not name or max_examples <= 0:
        return []
    js_package = js_package_of(root, name)
    package = js_package or name.split(".")[0]
    candidates: list[Example] = project_examples(root, name, package, max_examples, exclude_files)
    if len(candidates) < max_examples:
        if js_package:
            folder = package_dir(root, js_package)
            label = f"package {js_package} {package_version(folder)}".strip()
            candidates += readme_examples(_readme_of(folder), name, f"{label} README", max_examples)
            candidates += package_file_examples(folder, name, label, max_examples)
        else:
            docs = python_docs(root, name, python or project_python(root, sys.executable), timeout_s,
                               context=context, trusted=trusted)
            candidates += docstring_examples(name, [str(b) for b in docs.get("doctests") or []], max_examples)
            label = f"package {package} {docs.get('version') or ''}".strip()
            if len(candidates) < max_examples:
                candidates += readme_examples(str(docs.get("readme") or ""), name, f"{label} README", max_examples)
            base = Path(str(docs.get("package_dir") or ""))
            if len(candidates) < max_examples and docs.get("package_dir") and base.is_dir():
                candidates += package_file_examples(base, name, label, max_examples)
    chosen: list[Example] = []
    for example in candidates:
        if len(chosen) >= max_examples:
            break
        if example.snippet.strip() and example.snippet not in {e.snippet for e in chosen} and \
                _fits(chosen, example, budget_chars):
            chosen.append(example)
    return chosen


def render_examples(name: str, examples: list[Example], budget_chars: int = DEFAULT_BUDGET_CHARS) -> str:
    """Compact text for the model ("" when there are no examples); within the budget."""
    if not examples:
        return ""
    parts = [f"[Usage examples of {name} (real code, installed version)]"]
    used = len(parts[0])
    for number, example in enumerate(examples, 1):
        block = f"{number}. {example.source}\n" + textwrap.indent(example.snippet, "    ")
        if used + len(block) + 1 > budget_chars:
            break
        parts.append(block)
        used += len(block) + 1
    return "\n".join(parts) if len(parts) > 1 else ""
