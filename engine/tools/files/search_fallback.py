"""
search_code's pure-Python text search, used when ripgrep is not installed (engine/tools/files/search.py run_search).

  SearchOptions     the options of one text search beyond the pattern (lines around, multiline, file type, hidden
                    files, how many result lines to collect), shared by the ripgrep and the Python paths
  python_search     ripgrep's output lines ("path:line:text", "path", "path:count") from a walk of the files: the
                    same skips (dependency / build folders, hidden files unless asked, never .git) and the same
                    meaning of every option; a file type from FILE_TYPES (a common subset of `rg --type-list`)
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from engine.core import foreign_dirs
from engine.coding.workspace.paths import IGNORED_DIRS

MAX_FILE_BYTES = 2_000_000
DEFAULT_COLLECT = 240               # result lines collected before the walk stops (2 x search_code's 120-line page)

# --------------------------------------------------------------------------- #
# Options and file types
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class SearchOptions:
    before: int = 0                 # lines shown before each match (content mode)
    after: int = 0                  # lines shown after each match
    multiline: bool = False         # the pattern may span lines ("." matches a newline too)
    file_type: str | None = None    # a ripgrep file type (py, js, rust...)
    hidden: bool = False            # dotfiles and dot folders too (never .git and the other ignored folders)
    collect: int = DEFAULT_COLLECT  # the Python walk stops after this many result lines


# The common types of `rg --type-list` (ripgrep 15), by file name; ripgrep itself knows many more
FILE_TYPES: dict[str, tuple[str, ...]] = {
    "c": ("*.[chH]",), "cpp": ("*.[ChH]", "*.[ch]pp", "*.[ch]xx", "*.cc", "*.hh", "*.inl"), "cs": ("*.cs",),
    "css": ("*.css", "*.scss"), "go": ("*.go",), "html": ("*.ejs", "*.htm", "*.html"),
    "java": ("*.java", "*.jsp", "*.jspx", "*.properties"), "js": ("*.cjs", "*.js", "*.jsx", "*.mjs", "*.vue"),
    "json": ("*.json", "*.sarif", "composer.lock"), "julia": ("*.jl",), "kotlin": ("*.kt", "*.kts"),
    "lua": ("*.lua",), "md": ("*.markdown", "*.md", "*.mdown", "*.mdwn", "*.mdx", "*.mkd", "*.mkdn"),
    "php": ("*.php", "*.php[345678]", "*.pht", "*.phtml"), "py": ("*.py", "*.pyi"),
    "r": ("*.[Rr]", "*.[Rr]md", "*.[Rr]nw"), "ruby": ("*.gemspec", "*.rake", "*.rb", "*.rbw", "Gemfile", "Rakefile"),
    "rust": ("*.rs",), "scala": ("*.sbt", "*.scala"), "sh": ("*.bash", "*.sh", "*.zsh", "*.ksh", ".bashrc", ".profile"),
    "sql": ("*.psql", "*.sql"), "swift": ("*.swift",), "tex": ("*.bib", "*.cls", "*.sty", "*.tex", "*.ltx"),
    "toml": ("*.toml", "Cargo.lock"), "ts": ("*.cts", "*.mts", "*.ts", "*.tsx"), "vue": ("*.vue",),
    "xml": ("*.xml", "*.xsd", "*.xsl", "*.xslt", "*.xhtml", "*.dtd"), "yaml": ("*.yaml", "*.yml"),
}
FILE_TYPES["markdown"] = FILE_TYPES["md"]


def unknown_type_problem(file_type: str, ripgrep: bool) -> str:
    """The error of a file type the search does not know: ripgrep's list, or the subset known without it."""
    if ripgrep:
        return f"unknown file type '{file_type}' (ripgrep's list: rg --type-list); or use glob, e.g. '*.py'"
    return (f"unknown file type '{file_type}' without ripgrep (known: {', '.join(sorted(FILE_TYPES))}); "
            "or use glob, e.g. '*.py'")


# --------------------------------------------------------------------------- #
# The walk and the search
# --------------------------------------------------------------------------- #

def _walk(root: Path, glob: str | None, options: SearchOptions):
    """Text files under root, skipping the ignored folders and (unless options.hidden) the hidden files."""
    if root.is_file():
        yield root
        return
    names = FILE_TYPES.get(options.file_type or "", ())
    inside = foreign_dirs.checker(root)                  # a foreign folder (foreign_dirs.py) is never searched
    for path in root.rglob(glob or "*"):
        parts = path.relative_to(root).parts
        folders = parts[:-1]
        if any(part in IGNORED_DIRS or (part.startswith(".") and not options.hidden) for part in folders):
            continue
        if inside(parts):
            continue
        if path.name.startswith(".") and (not options.hidden or path.name in IGNORED_DIRS):
            continue
        if names and not any(fnmatch(path.name, name) for name in names):
            continue
        try:
            if path.is_file() and path.stat().st_size <= MAX_FILE_BYTES:
                yield path
        except OSError:                                  # unreadable or deleted meanwhile: skipped, like ripgrep does
            continue


def _multiline_hits(text: str, pattern: re.Pattern) -> tuple[list[int], int]:
    """(the 0-based lines covered by the matches of a pattern over the whole text, the number of matches)."""
    starts = [0] + [newline.end() for newline in re.finditer("\n", text)]
    covered: set[int] = set()
    count = 0
    for match in pattern.finditer(text):
        count += 1
        first = bisect.bisect_right(starts, match.start()) - 1
        last = bisect.bisect_right(starts, max(match.end() - 1, match.start())) - 1
        covered.update(range(first, last + 1))
    return sorted(covered), count


def python_search(root: Path, pattern: re.Pattern, glob: str | None, mode: str,
                  options: SearchOptions = SearchOptions()) -> list[str]:
    """Fallback search when ripgrep is not available (multiline: the pattern compiled with re.DOTALL | re.MULTILINE)."""
    lines_out: list[str] = []
    for path in _walk(root, glob, options):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if options.multiline:                    # lines split at "\n" only: the line numbers of _multiline_hits
            lines = [line.rstrip("\r") for line in text.removesuffix("\n").split("\n")]
            hits, count = _multiline_hits(text, pattern)
            hits = [i for i in hits if i < len(lines)]
        else:
            lines = text.splitlines()
            hits = [i for i, line in enumerate(lines) if pattern.search(line)]
            count = len(hits)
        if not hits:
            continue
        if mode == "files":
            lines_out.append(str(path))
        elif mode == "count":
            lines_out.append(f"{path}:{count}")
        else:
            hit_set, shown = set(hits), set()
            for i in hits:
                for j in range(max(0, i - options.before), min(len(lines), i + options.after + 1)):
                    if j not in shown:
                        shown.add(j)
                        lines_out.append(f"{path}:{j + 1}{':' if j in hit_set else '-'}{lines[j]}")
        if len(lines_out) > options.collect:
            break
    return lines_out
