"""
Lint of the project's instruction files: CarlEgid.md / CLAUDE.md / AGENTS.md / .cursorrules / .clinerules at the
root and in subfolders, and CarlEgid.chat.md (the general notes of every turn) at the root, checked deterministically (no model call) against the project as it is now:

  missing_path      a file or folder the instructions name (inline code, links, the path argument of a command)
                    that does not exist, relative to the project root or to the instruction file's folder
  missing_script    "npm / yarn / pnpm run X" (or "npm test") without that script in package.json
  missing_target    "make X" without that target in the Makefile
  truncated         a file longer than what the model is shown (its cap in the prompt): the rest is never read
  blocked_import    an `@path` import CarlEgid refuses to read (outside the project, hidden, a secret, its own data);
                    an import of a file that does not exist is a missing_path ("import")

The project panel lists the findings; the project notes in the prompt get ONE short line when there are some (the
findings of CarlEgid.chat.md go on the line of its own section, read in conversation turns too; none
when everything is fine or agent.instruction_lint is off: the prompt stays byte-identical). Placeholders (<name>,
{x}, $VAR, *.py, ~/...), URLs and fenced example code that is not a command are not checked: a false alarm costs more
than a missed one here.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from engine.core import foreign_dirs

MISSING_PATH, MISSING_SCRIPT, MISSING_TARGET, TRUNCATED = "missing_path", "missing_script", "missing_target", "truncated"
BLOCKED_IMPORT = "blocked_import"
INSTRUCTION_FILES = ("CarlEgid.md", "CLAUDE.md", "AGENTS.md", ".cursorrules", ".clinerules")
CHAT_FILE = "CarlEgid.chat.md"     # root only: the general notes read in every turn (engine/coding/workspace/project.py)
MAX_FILES = 40                     # instruction files read in one project (nearest to the root first)
MAX_FINDINGS = 30
SKIPPED_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".tox", ".mypy_cache", "data"}

INLINE_CODE = re.compile(r"`([^`\n]{2,200})`")
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.M | re.S)
PATH_LIKE = re.compile(r"^(?:\./|\.\./)?[\w@.+-]+(?:/[\w@.+-]+)*/?$")
KNOWN_SUFFIX = re.compile(r"\.(py|js|mjs|ts|tsx|jsx|json|ya?ml|toml|md|txt|sh|cfg|ini|sql|rs|go|java|kt|c|h|cpp|hpp|css|"
                          r"html|lock|env|xml|csv)$", re.I)
RUN_SCRIPT = re.compile(r"\b(npm|yarn|pnpm)\s+(?:run\s+)?([\w:.-]+)")
MAKE_TARGET = re.compile(r"\bmake\s+([\w.-]+)")
SCRIPT_COMMAND = re.compile(r"(?:^|[\s;&|(])(?:python3?|bash|sh|node|\./)\s*((?:\./)?[\w./-]+\.(?:py|sh|js|mjs))\b")
NPM_BUILTINS = {"install", "i", "ci", "add", "remove", "uninstall", "update", "init", "publish", "link", "exec", "dlx",
                "audit", "outdated", "ls", "list", "why", "cache", "config", "login", "version", "help", "x", "create"}
NPM_LIFECYCLE = {"test", "start", "stop", "restart"}       # "npm test" = scripts.test (npm start falls back to server.js)
PLACEHOLDER = re.compile(r"[<>{}$*?\[\]~]|^-|://|\s")


@dataclass
class LintFinding:
    kind: str
    file: str                      # the instruction file, relative to the root
    line: int
    subject: str                   # the path / script / target / the file itself
    detail: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


MAX_DIRS = 4000                    # folders visited looking for instruction files (large repositories stay fast)
_CACHE: dict[str, tuple[tuple, list]] = {}


def instruction_files(root: Path) -> list[Path]:
    """
    The instruction files of the project, the root first (CarlEgid.chat.md last of them), then the subfolders (ignored
    folders skipped, bounded).
    """
    root = Path(root)
    found = [root / name for name in INSTRUCTION_FILES + (CHAT_FILE,) if (root / name).is_file()]
    visited = 0
    for current, directories, names in foreign_dirs.walk(root):
        visited += 1
        directories[:] = sorted(d for d in directories if d not in SKIPPED_DIRS and not d.startswith("."))
        if Path(current) != root:
            found.extend(Path(current) / name for name in INSTRUCTION_FILES if name in names)
        if visited >= MAX_DIRS or len(found) >= MAX_FILES:
            break
    return found[:MAX_FILES]


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _package_scripts(root: Path) -> set[str] | None:
    try:
        return set((json.loads((root / "package.json").read_text(encoding="utf-8")).get("scripts") or {}).keys())
    except (OSError, ValueError, AttributeError):
        return None


def _make_targets(root: Path) -> set[str] | None:
    makefile = next((root / name for name in ("Makefile", "makefile", "GNUmakefile") if (root / name).is_file()), None)
    if makefile is None:
        return None
    try:
        text = makefile.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return {match.group(1) for match in re.finditer(r"^([\w.-]+)\s*:(?!=)", text, re.M)}


def _exists(candidate: str, root: Path, folder: Path) -> bool:
    clean = candidate.rstrip("/").split(":")[0]           # "src/app.py:12" -> the file
    if not clean:
        return True
    path = Path(clean)
    if path.is_absolute():
        return path.exists()
    return (root / path).exists() or (folder / path).exists()


def _looks_like_project_path(text: str) -> bool:
    """A relative or absolute path the instructions point at (not a placeholder, a URL, a module or a version)."""
    if PLACEHOLDER.search(text) or len(text) > 160:
        return False
    if text.startswith("/"):
        return PATH_LIKE.match(text[1:]) is not None and "/" in text[1:]
    if not PATH_LIKE.match(text):
        return False
    return "/" in text.rstrip("/") or bool(KNOWN_SUFFIX.search(text))


def lint_file(path: Path, root: Path, cap: int | None, scripts: set[str] | None, targets: set[str] | None) -> list[LintFinding]:
    """The findings of one instruction file (cap: the characters the model is shown, None = not capped)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    relative = path.relative_to(root).as_posix()
    folder = path.parent
    findings: list[LintFinding] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, index: int, subject: str, detail: str = "") -> None:
        if (kind, subject) not in seen:
            seen.add((kind, subject))
            findings.append(LintFinding(kind, relative, _line_of(text, index), subject, detail))

    fenced = [(m.start(1), m.group(1)) for m in FENCE.finditer(text)]
    commands = [(m.start(1), m.group(1)) for m in INLINE_CODE.finditer(text)] + fenced
    # Paths: inline code and link targets (fenced blocks are examples unless they are commands, checked below)
    for match in INLINE_CODE.finditer(text):
        candidate = match.group(1).strip()
        if _looks_like_project_path(candidate) and not _exists(candidate, root, folder):
            add(MISSING_PATH, match.start(1), candidate)
    for match in MARKDOWN_LINK.finditer(text):
        target = match.group(1).split("#")[0]
        if target and _looks_like_project_path(target) and not _exists(target, root, folder):
            add(MISSING_PATH, match.start(1), target)
    for offset, block in commands:
        for match in SCRIPT_COMMAND.finditer(block):
            script = match.group(1)
            if not PLACEHOLDER.search(script) and not _exists(script, root, folder):
                add(MISSING_PATH, offset + match.start(1), script, "script of a command")
        if scripts is not None:
            for match in RUN_SCRIPT.finditer(block):
                name = match.group(2)
                explicit_run = " run " in f" {match.group(0)} "
                if name in NPM_BUILTINS and not explicit_run:
                    continue
                if (explicit_run or name in NPM_LIFECYCLE) and name not in scripts and not PLACEHOLDER.search(name):
                    add(MISSING_SCRIPT, offset + match.start(2), name, f"{match.group(1)} script not in package.json")
        if targets is not None:
            for match in MAKE_TARGET.finditer(block):
                name = match.group(1)
                if name not in targets and not PLACEHOLDER.search(name) and not name.startswith("-"):
                    add(MISSING_TARGET, offset + match.start(1), name, "target not in the Makefile")
    if path.name not in (".cursorrules", ".clinerules"):          # editor rule files have no `@path` imports
        from engine.coding.knowledge.imports import MISSING, carlegid_data_dir, walk_imports

        for issue in walk_imports(text, path, root, data_dir=carlegid_data_dir(), nested=False).issues:
            if not Path(issue.token).suffix:
                continue                                  # "@scope/package" in prose: not surely a file, no alarm
            if issue.kind == MISSING:
                add(MISSING_PATH, issue.index, issue.token, "import")
            else:
                add(BLOCKED_IMPORT, issue.index, issue.token, issue.reason)
    if cap is not None and len(text.strip()) > cap:
        add(TRUNCATED, 0, relative, f"{len(text.strip())} characters, the model is shown {cap}")
    return findings


def caps(root: Path, settings=None) -> dict[str, int]:
    """
    The characters of each instruction file the model is shown (engine/coding/workspace/project.py and folder_instructions):
    the main notes file of the root, the other root files, the files of the subfolders.
    """
    from engine.coding.knowledge.folder_instructions import FOLDER_FILES
    from engine.coding.workspace.project import MAX_NOTES_CHARS, NOTES_FILES

    agent = getattr(settings, "agent", None)
    folder_cap = min(1500, int(getattr(agent, "folder_instructions_max_chars", 3000) or 3000))
    result: dict[str, int] = {}
    primary = next((name for name in NOTES_FILES if (Path(root) / name).is_file()), None)
    for name in FOLDER_FILES:
        if (Path(root) / name).is_file():
            result[name] = MAX_NOTES_CHARS if name == primary else 1500
    if (Path(root) / CHAT_FILE).is_file():
        result[CHAT_FILE] = MAX_NOTES_CHARS                  # read in full up to the same cap as CarlEgid.md
    result["*"] = folder_cap
    return result


def _fingerprint(root: Path, files: list[Path]) -> tuple:
    stamps = []
    for path in [*files, root / "package.json", root / "Makefile"]:
        try:
            stamps.append((str(path), path.stat().st_mtime))
        except OSError:
            stamps.append((str(path), None))
    return tuple(stamps)


def lint_project_cached(root: Path, settings=None) -> list[LintFinding]:
    """lint_project, reused while the instruction files, package.json and the Makefile are unchanged."""
    root = Path(root)
    files = instruction_files(root)
    key = _fingerprint(root, files)
    cached = _CACHE.get(str(root))
    if cached and cached[0] == key:
        return list(cached[1])
    findings = lint_project(root, settings, files)
    _CACHE[str(root)] = (key, findings)
    return list(findings)


def lint_project(root: Path, settings=None, files: list[Path] | None = None) -> list[LintFinding]:
    """Every finding of the project's instruction files (bounded), the root files first."""
    root = Path(root)
    limits = caps(root, settings)
    scripts, targets = _package_scripts(root), _make_targets(root)
    findings: list[LintFinding] = []
    for path in files if files is not None else instruction_files(root):
        cap = limits.get(path.name) if path.parent == root else limits["*"]
        findings.extend(lint_file(path, root, cap, scripts, targets))
        if len(findings) >= MAX_FINDINGS:
            break
    return findings[:MAX_FINDINGS]


def prompt_line(findings: list[LintFinding], limit: int = 4) -> str:
    """One short line for the project notes ("" without findings)."""
    if not findings:
        return ""
    parts = []
    for finding in findings[:limit]:
        if finding.kind == TRUNCATED:
            parts.append(f"{finding.subject} is longer than what you are shown (cut)")
        elif finding.kind == MISSING_SCRIPT:
            parts.append(f"script '{finding.subject}' ({finding.file})")
        elif finding.kind == MISSING_TARGET:
            parts.append(f"make target '{finding.subject}' ({finding.file})")
        elif finding.kind == BLOCKED_IMPORT:
            parts.append(f"import @{finding.subject} not read: {finding.detail} ({finding.file})")
        else:
            parts.append(f"{finding.subject} ({finding.file})")
    more = f" and {len(findings) - limit} more" if len(findings) > limit else ""
    return ("[Instruction check] The project's instruction files mention things that do not exist now, or are cut: "
            + "; ".join(parts) + more + ". Check before relying on them.")
