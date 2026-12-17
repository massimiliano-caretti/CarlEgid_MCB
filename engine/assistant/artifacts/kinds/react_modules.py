"""
The react kind's own files: a component may be split over several files of the artifact, imported by relative path
("./components/Chart", "../lib/data.js", "./styles.css"), as in a React project or a Claude.ai multi-file component.

  imported_modules(code)   the modules a file imports, re-exports or requires, in order (comments ignored)
  graph(source, entry)     the files reachable from the entry, each local import resolved to its file, the outside
                           modules (libraries, UI components) of all of them, and the problems found

Resolution, done once here (the page only looks names up): a name starting with "./" or "../" is joined to the
importing file's folder; it may name the file itself or leave out its extension (.jsx .tsx .js .ts), or name a folder
with an index file. A path that leaves the artifact, a missing file, more than MAX_MODULES files: a problem with the
file, the import and the files there are. A .css file is a style sheet: its text goes into the page, its import gives
an empty object. Files that no import reaches are kept with the version but never shipped to the page.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

from engine.assistant.artifacts.kinds.base import Source, text_of

CODE_SUFFIXES = (".jsx", ".tsx", ".js", ".ts")
STYLE_SUFFIX = ".css"
MAX_MODULES = 40

_COMMENTS = re.compile(r"/\*.*?\*/|(?<![:\"'\w])//[^\n]*", re.S)
# a statement starts a line or follows a ";" / "}" on the same line (a one-line component: import ...; export default ...)
START = r"(?:^|(?<=[;}]))\s*"
_START = START
_IMPORTS = (
    re.compile(_START + r"""import\s+(?:type\s+)?(?:[\w$*{}\s,]+?\s+from\s+)?["']([^"']+)["']""", re.M),
    re.compile(_START + r"""export\s+(?:type\s+)?(?:\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s+from\s+["']([^"']+)["']""", re.M),
    re.compile(r"""(?<![\w$.])(?:require|import)\s*\(\s*["']([^"']+)["']\s*\)"""),
)


def imported_modules(code: str) -> list[str]:
    """The modules a file imports, re-exports or requires, in order, each once (comments ignored)."""
    text = _COMMENTS.sub(" ", code)
    found = sorted(((match.start(), match.group(1)) for pattern in _IMPORTS for match in pattern.finditer(text)))
    return list(dict.fromkeys(name for _, name in found))


def is_local(name: str) -> bool:
    return name.startswith(("./", "../"))


def is_code(path: str) -> bool:
    return path.endswith(CODE_SUFFIXES)


def resolve(importer: str, name: str, source: Source) -> str | None:
    """The artifact file a relative import names, None when there is none (or it would leave the artifact)."""
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(importer), name))
    if joined.startswith("../") or joined in ("..", ".") or joined.startswith("/"):
        return None
    candidates = [joined] if joined.endswith((*CODE_SUFFIXES, STYLE_SUFFIX)) else []
    candidates += [joined + suffix for suffix in CODE_SUFFIXES]
    candidates += [f"{joined}/index{suffix}" for suffix in CODE_SUFFIXES]
    return next((path for path in candidates if path in source), None)


@dataclass
class Graph:
    order: list[str] = field(default_factory=list)                 # code files, the entry first, then as reached
    styles: list[str] = field(default_factory=list)                # .css files imported, in order
    links: dict[str, dict[str, str]] = field(default_factory=dict)  # file -> {import name: artifact file}
    outside: list[str] = field(default_factory=list)               # libraries / UI components, in order, each once
    problems: list[str] = field(default_factory=list)

    def code(self, source: Source) -> dict[str, str]:
        return {path: text_of(source, path) for path in self.order}


def _available(source: Source) -> str:
    files = sorted(path for path in source if is_code(path) or path.endswith(STYLE_SUFFIX))
    return ", ".join(files[:20]) + (", ..." if len(files) > 20 else "")


def graph(source: Source, entry: str) -> Graph:
    found = Graph()
    pending, seen = [entry], {entry}
    while pending:
        path = pending.pop(0)
        found.order.append(path)
        for name in imported_modules(text_of(source, path)):
            if not is_local(name):
                if name not in found.outside:
                    found.outside.append(name)
                continue
            target = resolve(path, name, source)
            if target is None:
                found.problems.append(f'{path} imports "{name}": no such file in the artifact '
                                      f"(files: {_available(source)})")
                continue
            found.links.setdefault(path, {})[name] = target
            if target in seen:
                continue
            seen.add(target)
            if target.endswith(STYLE_SUFFIX):
                found.styles.append(target)
            elif len(seen) > MAX_MODULES:
                found.problems.append(f"more than {MAX_MODULES} component files: join some of them")
                return found
            else:
                pending.append(target)
    return found
