"""Call sites that no longer fit a changed signature, from the repository index or a bounded scan."""

from __future__ import annotations

import ast
import time
from pathlib import Path

from engine.coding.assist.signature_watch.signatures import (
    CALL_LOOKAHEAD_LINES,
    CERTAIN,
    COMMENT_LINE,
    CallSite,
    DEFINITION_LINE,
    MAX_LINE_CHARS,
    SITE_TEXT_CHARS,
    _suffixes,
    logger,
    matching_close,
    split_top_level,
)
from engine.coding.assist.signature_watch.facts import _call_pattern, _qualifier, file_facts, resolve_call
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.assist.signature_watch.signatures import Signature, SignatureChange
    from engine.coding.assist.signature_watch.facts import _FileFacts

MAX_SCAN_FILES = 3000            # source files read by the fallback scan
MAX_FILE_BYTES = 400_000
SCAN_BUDGET_S = 2.0              # wall time of one call_sites() scan


def _arguments_text(lines: list[str], index: int, opening: int) -> str | None:
    """Text between the brackets of the call opened at lines[index][opening] (None: not closed nearby)."""
    chunk = "\n".join(lines[index:index + CALL_LOOKAHEAD_LINES])
    closing = matching_close(chunk, opening)
    return chunk[opening + 1:closing] if closing >= 0 else None


def _python_call_fits(arguments: str, signature: Signature) -> bool | None:
    try:
        call = ast.parse(f"_f({arguments})", mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        return None
    if not isinstance(call, ast.Call):
        return None
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return None                                   # *args / **kwargs at the call: cannot tell
    positional = signature.positional()
    if len(call.args) > len(positional) and not signature.has("vararg"):
        return False
    bound = {p.name for p in positional[:len(call.args)]}
    by_name = {p.name: p for p in signature.params}
    for keyword in call.keywords:
        param = by_name.get(keyword.arg)
        if param is not None and param.kind == "posonly":
            param = None                              # never bound by keyword: the name goes to **kwargs (or fails)
        if param is not None and keyword.arg in bound:
            return False
        if param is None or param.kind in ("vararg", "varkw"):
            if not signature.has("varkw"):
                return False
            continue
        bound.add(keyword.arg)
    return all(p.name in bound for p in signature.required())


def _arity_call_fits(arguments: str, signature: Signature) -> bool | None:
    parts = split_top_level(arguments)
    if any(part.startswith("...") or part.endswith("...") for part in parts):
        return None
    required = len([p for p in signature.positional() if not p.has_default])
    maximum = None if signature.has("vararg") else len(signature.positional())
    return len(parts) >= required and (maximum is None or len(parts) <= maximum)


def call_fits(arguments: str | None, signature: Signature | None) -> bool | None:
    """True / False: the call arguments fit the signature; None: cannot tell (multi-line, *args...)."""
    if signature is None:
        return False                                  # the symbol was removed: every call breaks
    if arguments is None:
        return None
    if signature.language == "python":
        return _python_call_fits(arguments, signature)
    return _arity_call_fits(arguments, signature)


def scan_file(path: Path, text: str, change: SignatureChange, rel: str = "", root: Path | None = None) -> list[CallSite]:
    """
    Calls in `text` of the changed symbol that do not fit (or cannot be checked against) the new signature. A site is
    `certain` when the call resolves to the symbol through the file's imports / self AND the mismatch is certain;
    same-name calls of other objects are not returned at all.
    """
    pattern = _call_pattern(change.old)
    lines = text.splitlines()
    facts: _FileFacts | None = None
    sites: list[CallSite] = []
    for index, line in enumerate(lines):
        if change.old.bare not in line or COMMENT_LINE.match(line) or DEFINITION_LINE.match(line) \
                or len(line) > MAX_LINE_CHARS:
            continue                                  # (a minified line is never attributed with certainty)
        for match in pattern.finditer(line):
            facts = facts or file_facts(text, path, change, root)
            resolved = resolve_call(facts, change, _qualifier(match.group("qual")), lines, index)
            if resolved is None:
                continue
            fits = call_fits(_arguments_text(lines, index, match.end() - 1), change.new)
            if fits is not True:
                sites.append(CallSite(path, index + 1, line.strip()[:SITE_TEXT_CHARS], rel,
                                      certain=resolved == CERTAIN and fits is False))
                break
    return sites


def _index_candidates(root: Path, change: SignatureChange) -> list[str] | None:
    """Files with a reference to the symbol according to the repository index (None: no complete index)."""
    try:
        from engine.coding import repo_index
        index = repo_index.existing_index(root)
        if index is None:
            return None
        languages = {"python": ("python",), "js": ("javascript", "typescript", "tsx"), "go": ("go",)}[change.old.language]
        marks = ",".join("?" * len(languages))
        rows = index.query(f"SELECT DISTINCT f.path FROM refs r JOIN files f ON f.id = r.file_id WHERE r.callee = ? "
                           f"AND f.is_test = 0 AND f.language IN ({marks}) LIMIT 500", (change.old.bare, *languages))
        return [row["path"] for row in rows]
    except Exception as exc:
        logger.debug("Repository index lookup failed for %s: %s", change.name, exc)
        return None


def _scan_candidates(root: Path, language: str) -> list[str]:
    from engine.coding.repo_index import walker
    suffixes = _suffixes(language)
    if walker.git_toplevel(root):
        files, _ = walker.list_source_files(root, MAX_SCAN_FILES * 3)
    else:                                         # a plain walk bounded by the scan budget (not the 30 s of a build)
        files = [rel for rel in walker._walk_files(root, MAX_SCAN_FILES * 3, SCAN_BUDGET_S) if rel]
    return [rel for rel in files if Path(rel).suffix.lower() in suffixes][:MAX_SCAN_FILES]


def _is_test(rel: str) -> bool:
    from engine.coding.analysis.ripple import is_test_path
    return is_test_path(rel)


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def call_sites(root: Path | str | None, change: SignatureChange, exclude: set[Path] | None = None,
               limit: int = 15) -> list[CallSite]:
    """Non-test call sites in the project that do not fit the new signature (at most `limit`). Never raises."""
    if root is None or not Path(root).is_dir():
        return []
    try:
        root = Path(root).resolve()
        excluded = {Path(p).resolve() for p in (exclude or set())}
        candidates = _index_candidates(root, change)
        own = _relative(change.path, root)
        if candidates is None:
            candidates = _scan_candidates(root, change.old.language)
        elif not own.startswith("/") and own not in candidates:
            candidates.append(own)                    # the index may predate the edit of the changed file itself
        deadline = time.monotonic() + SCAN_BUDGET_S
        # the changed file first: its own callers are the easiest to fix
        ordered = sorted(dict.fromkeys(candidates), key=lambda rel: (rel != own, rel))
        sites: list[CallSite] = []
        for rel in ordered:
            if time.monotonic() > deadline or len(sites) >= limit:
                break
            path = root / rel
            if path.resolve() in excluded or _is_test(rel):
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if change.old.bare in text:
                sites.extend(scan_file(path, text, change, rel, root))
        return sites[:limit]
    except Exception as exc:
        logger.warning("Call-site search failed for %s: %s", change.name, exc)
        return []
