"""
Dependency card: what an edited function relies on and who relies on it (gap item 13, distant dependencies).

A large model editing `checkout()` keeps in mind that `apply_discount(cart, code)` takes the code second, that `Cart`
has `items` and `owner` but no `total`, and that `api/routes.py` calls `checkout(cart)` with one argument. A small
model reads one file and guesses. The card puts those facts next to the edit result, once per function per turn:

  calls       project-local callees of the edited function: one signature line each + file:line
  called by   its callers: file:line, enclosing function and the call line
  fields      the fields of the project classes it uses (Python: annotated class attributes and `self.x =` of
              __init__), from parameter annotations and constructor calls

Edited functions: the changed line ranges of the edit (difflib before -> after) mapped to the innermost enclosing
function / method of the new text (repo_index extractors: ast for Python, tree-sitter / regex with line ranges for the
other languages). Callees resolve to the same file first, then to the repository index when a complete index exists
(never built here), else (Python) through the file's `from x import name` statements. Callers come from the index
references plus the same file.

Deterministic, bounded by a character budget; never raises into the caller.
"""

from __future__ import annotations

import ast
import difflib
import logging
from dataclasses import dataclass
from pathlib import Path

from engine.coding.repo_index import extractors

logger = logging.getLogger(__name__)

DEFAULT_BUDGET_CHARS = 800
MAX_FUNCTIONS_PER_EDIT = 2
MAX_CALLEES = 8
MAX_CALLERS = 5
MAX_CLASSES = 3
MAX_FIELDS = 10
MAX_FILE_BYTES = 400_000
LINE_CHARS = 150
FUNCTION_KINDS = {"function", "method"}
CALLABLE_KINDS = {"function", "method", "class", "struct", "interface", "type"}


@dataclass
class _Entry:
    name: str
    signature: str
    where: str                    # "rel:line"
    kind: str = ""
    path: Path | None = None
    line: int = 0


# --------------------------------------------------------------------------- #
# Edited functions
# --------------------------------------------------------------------------- #

def changed_lines(before: str | None, after: str) -> set[int]:
    """1-based lines of `after` written by the edit (a pure deletion marks the line where it happened)."""
    after_lines = after.splitlines()
    if before is None:
        return set(range(1, len(after_lines) + 1))
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after_lines, autojunk=False)
    lines: set[int] = set()
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        lines.update(range(j1 + 1, j2 + 1) if j2 > j1 else {max(1, j1)})
    return lines


def edited_functions(facts: extractors.FileFacts, lines: set[int]) -> list[extractors.SymbolFact]:
    """Innermost function / method enclosing each changed line, in file order."""
    functions = [s for s in facts.symbols if s.kind in FUNCTION_KINDS and s.end_line >= s.line]
    found: dict[str, extractors.SymbolFact] = {}
    for line in sorted(lines):
        enclosing = [s for s in functions if s.line <= line <= s.end_line]
        if enclosing:
            inner = min(enclosing, key=lambda s: s.end_line - s.line)
            found.setdefault(inner.qualname, inner)
    return list(found.values())


# --------------------------------------------------------------------------- #
# Resolution helpers
# --------------------------------------------------------------------------- #

def _short_signature(signature: str, name: str) -> str:
    text = " ".join((signature or name).split())
    for prefix in ("async def ", "def "):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text[:LINE_CHARS]


def _relative(path: Path, root: Path | None) -> str:
    if root is None:
        return path.name
    try:
        return path.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return str(path)


def _index(root: Path | None):
    if root is None:
        return None
    try:
        from engine.coding import repo_index
        return repo_index.existing_index(root)
    except Exception as exc:
        logger.debug("Repository index not available for the dependency card: %s", exc)
        return None


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _python_import_targets(root: Path | None, path: Path, facts: extractors.FileFacts) -> dict[str, Path]:
    """name -> project file defining it, from `from module import name` (relative imports included)."""
    if root is None:
        return {}
    targets: dict[str, Path] = {}
    for item in facts.imports:
        if not item.names or item.names == ["*"]:
            continue
        base = path.parent
        for _ in range(max(0, item.level - 1)):
            base = base.parent
        folder = base if item.level else root
        module = folder.joinpath(*item.module.split(".")) if item.module else folder
        for candidate in (module.with_suffix(".py"), module / "__init__.py"):
            if candidate.is_file():
                for name in item.names:
                    targets.setdefault(name, candidate)
                break
    return targets


class _Resolver:
    """Finds project symbols by name: same file, then the repository index, then (Python) the file's imports."""

    def __init__(self, root: Path | None, path: Path, facts: extractors.FileFacts):
        self.root, self.path, self.facts = root, path, facts
        self.index = _index(root)
        self.imports = _python_import_targets(root, path, facts) if facts.language == "python" else {}
        self._facts_cache: dict[Path, extractors.FileFacts] = {}

    def facts_of(self, path: Path) -> extractors.FileFacts | None:
        if path.resolve() == self.path.resolve():
            return self.facts
        if path not in self._facts_cache:
            text = _read(path)
            if text is None:
                return None
            self._facts_cache[path] = extractors.extract(path.name, text)
        return self._facts_cache[path]

    def _entry(self, symbol: extractors.SymbolFact, path: Path) -> _Entry:
        return _Entry(symbol.qualname, _short_signature(symbol.signature, symbol.name),
                      f"{_relative(path, self.root)}:{symbol.line}", symbol.kind, path, symbol.line)

    def resolve(self, name: str, qualifier: str = "", container: str = "") -> _Entry | None:
        local = [s for s in self.facts.symbols if s.name == name and s.kind in CALLABLE_KINDS]
        if qualifier in ("self", "cls", "this") and container:
            local = [s for s in local if s.container == container] or local
        if len(local) == 1 or (local and qualifier in ("self", "cls", "this")):
            return self._entry(local[0], self.path)
        if self.index is not None:
            try:
                rows = self.index.query(
                    "SELECT s.name, s.kind, s.line, s.container, s.signature, f.path FROM symbols s "
                    "JOIN files f ON f.id = s.file_id WHERE s.name = ? AND f.is_test = 0 AND f.path != ? LIMIT 4",
                    (name, _relative(self.path, self.root)))
            except Exception:
                rows = []
            rows = [r for r in rows if r["kind"] in CALLABLE_KINDS]
            if qualifier and len(rows) > 1:     # utils.slugify(...): prefer the file named like the qualifier
                rows = [r for r in rows if Path(r["path"]).stem == qualifier] or rows
            if len(rows) == 1:
                row = rows[0]
                qualname = f"{row['container']}.{row['name']}" if row["container"] else row["name"]
                return _Entry(qualname, _short_signature(row["signature"], row["name"]), f"{row['path']}:{row['line']}",
                              row["kind"], self.root / row["path"], row["line"])
            if rows:
                return None
        target = self.imports.get(name)
        if target is not None:
            facts = self.facts_of(target)
            match = [s for s in (facts.symbols if facts else []) if s.name == name and not s.container]
            if match:
                return self._entry(match[0], target)
        return None


# --------------------------------------------------------------------------- #
# Card sections
# --------------------------------------------------------------------------- #

def _callees(resolver: _Resolver, function: extractors.SymbolFact) -> list[_Entry]:
    entries: dict[str, _Entry] = {}
    for ref in resolver.facts.refs:
        if ref.caller != function.qualname or ref.kind != "call" or ref.callee == function.name:
            continue
        if len(entries) >= MAX_CALLEES:
            break
        key = f"{ref.qualifier}.{ref.callee}"
        if key in entries:
            continue
        entry = resolver.resolve(ref.callee, ref.qualifier, function.container)
        if entry is not None and entry.where not in {e.where for e in entries.values()}:
            entries[key] = entry
    return list(entries.values())


def _line_text(path: Path, line: int, cache: dict[Path, list[str]]) -> str:
    if path not in cache:
        cache[path] = (_read(path) or "").splitlines()
    lines = cache[path]
    return lines[line - 1].strip()[:90] if 0 < line <= len(lines) else ""


def _callers(resolver: _Resolver, function: extractors.SymbolFact, after: str) -> list[str]:
    rel = _relative(resolver.path, resolver.root)
    found: list[tuple[str, int, str, str]] = []          # (rel, line, caller, text)
    after_lines = after.splitlines()
    for ref in resolver.facts.refs:                       # same file
        if ref.callee == function.name and ref.caller != function.qualname and ref.kind == "call":
            text = after_lines[ref.line - 1].strip()[:90] if 0 < ref.line <= len(after_lines) else ""
            found.append((rel, ref.line, ref.caller or "<module>", text))
    if resolver.index is not None:
        try:
            rows = resolver.index.query(
                "SELECT f.path, r.line, s.name AS caller, s.container AS caller_container FROM refs r "
                "JOIN files f ON f.id = r.file_id LEFT JOIN symbols s ON s.id = r.caller_id "
                "WHERE r.target_id IN (SELECT t.id FROM symbols t JOIN files tf ON tf.id = t.file_id "
                "WHERE tf.path = ? AND t.name = ? AND t.container = ?) AND f.path != ? ORDER BY f.is_test, f.path LIMIT ?",
                (rel, function.name, function.container, rel, MAX_CALLERS * 2))
        except Exception:
            rows = []
        cache: dict[Path, list[str]] = {}
        for row in rows:
            caller = (f"{row['caller_container']}.{row['caller']}" if row["caller_container"] else row["caller"]) or "<module>"
            found.append((row["path"], row["line"], caller,
                          _line_text(resolver.root / row["path"], row["line"], cache)))
    lines = []
    for path, line, caller, text in found[:MAX_CALLERS]:
        lines.append(f"{path}:{line} in {caller}: {text}" if text else f"{path}:{line} in {caller}")
    if len(found) > MAX_CALLERS:
        lines.append(f"... +{len(found) - MAX_CALLERS} more (find_related {function.name})")
    return lines


def _annotation_names(node) -> set[str]:
    names: set[str] = set()
    if node is None:
        return names
    if isinstance(node, ast.Constant) and isinstance(node.value, str):     # "Cart" forward reference
        try:
            node = ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return names
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.add(child.id)
        elif isinstance(child, ast.Attribute):
            names.add(child.attr)
    return names


def _class_fields(node: ast.ClassDef) -> list[str]:
    fields: list[str] = []
    for child in node.body:
        if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            fields.append(f"{child.target.id}: {ast.unparse(child.annotation)}"[:60])
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == "__init__":
            for statement in ast.walk(child):
                targets = statement.targets if isinstance(statement, ast.Assign) else (
                    [statement.target] if isinstance(statement, ast.AnnAssign) else [])
                for target in targets:
                    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) \
                            and target.value.id == "self" and target.attr not in {f.split(":")[0] for f in fields}:
                        fields.append(target.attr)
    return fields


def _python_fields(resolver: _Resolver, function: extractors.SymbolFact, after: str,
                   callees: list[_Entry]) -> list[str]:
    try:
        tree = ast.parse(after)
    except (SyntaxError, ValueError, RecursionError):
        return []
    node = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and n.name == function.name and n.lineno == function.line), None)
    if node is None:
        return []
    candidates: list[str] = []
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        candidates.extend(sorted(_annotation_names(arg.annotation)))
    candidates.extend(sorted(_annotation_names(node.returns)))
    candidates.extend(e.name for e in callees if e.kind == "class")
    lines: list[str] = []
    for name in dict.fromkeys(c for c in candidates if c[:1].isupper()):
        if len(lines) >= MAX_CLASSES:
            break
        entry = resolver.resolve(name)
        if entry is None or entry.kind != "class" or entry.path is None:
            continue
        text = after if entry.path.resolve() == resolver.path.resolve() else _read(entry.path)
        try:
            module = ast.parse(text or "")
        except (SyntaxError, ValueError, RecursionError):
            continue
        cls = next((n for n in ast.walk(module) if isinstance(n, ast.ClassDef) and n.name == name
                    and n.lineno == entry.line), None)
        fields = _class_fields(cls) if cls is not None else []
        if fields:
            more = f", ... (+{len(fields) - MAX_FIELDS})" if len(fields) > MAX_FIELDS else ""
            lines.append(f"{name} fields ({entry.where}): {', '.join(fields[:MAX_FIELDS])}{more}")
    return lines


def _card(resolver: _Resolver, function: extractors.SymbolFact, after: str, budget: int) -> str:
    callees = _callees(resolver, function)
    callers = _callers(resolver, function, after)
    fields = _python_fields(resolver, function, after, callees) if resolver.facts.language == "python" else []
    if not (callees or callers or fields):
        return ""
    rel = _relative(resolver.path, resolver.root)
    out = [f"Dependency card of {function.qualname} ({rel}:{function.line}); keep these consistent:"]
    if callees:
        out.append("  calls: " + "; ".join(f"{e.signature} [{e.where}]" for e in callees))
    if callers:
        out.append("  called by: " + "; ".join(callers))
    out.extend(f"  {line}" for line in fields)
    text, kept = "", []
    for line in out:
        line = line if len(line) <= budget else line[:budget - 3] + "..."
        if len(text) + len(line) + 1 > budget:
            break
        kept.append(line)
        text = "\n".join(kept)
    return text if len(kept) > 1 else ""


def dependency_card(root: Path | str | None, path: Path | str, before: str | None, after: str | None,
                    seen: set[str], budget_chars: int = DEFAULT_BUDGET_CHARS) -> str:
    """
    Card of the functions touched by an edit ("" when none, already shown this turn, or nothing to say).
    `seen` holds the "rel::qualname" keys already shown (the per-turn tracker); it is updated. Never raises.
    """
    try:
        if after is None or len(after) > MAX_FILE_BYTES:
            return ""
        path = Path(path).resolve()
        root_path = Path(root).resolve() if root else None
        language = extractors.language_of(path.name)
        if not language:
            return ""
        facts = extractors.extract(path.name, after)
        if facts.error:
            return ""
        functions = edited_functions(facts, changed_lines(before, after))
        rel = _relative(path, root_path)
        pending = [f for f in functions if f"{rel}::{f.qualname}" not in seen][:MAX_FUNCTIONS_PER_EDIT]
        if not pending:
            return ""
        resolver = _Resolver(root_path, path, facts)
        cards = []
        share = max(200, budget_chars // len(pending))
        for function in pending:
            seen.add(f"{rel}::{function.qualname}")
            card = _card(resolver, function, after, share)
            if card:
                cards.append(card)
        return "\n".join(cards)[:budget_chars]
    except Exception as exc:
        logger.warning("Dependency card failed for %s: %s", path, exc, exc_info=True)
        return ""


class DependencyCardTracker:
    """Per-turn wrapper: one card per function per turn (`on_edit` after each successful edit)."""

    def __init__(self, root: Path | str | None, budget_chars: int = DEFAULT_BUDGET_CHARS):
        self.root = root
        self.budget_chars = budget_chars
        self.seen: set[str] = set()

    def on_edit(self, path: Path | str, before: str | None, after: str | None) -> str:
        return dependency_card(self.root, path, before, after, self.seen, self.budget_chars)
