"""Ripple items: tests and documents that name the changed surface."""

from __future__ import annotations

import re
from pathlib import Path

from engine.core.i18n import msg

from engine.coding.analysis.ripple.model import (
    CODE_SUFFIXES,
    DOCS,
    RippleItem,
    TESTS,
    WORD,
    _mentions,
    _suffix,
    is_doc_path,
    is_test_path,
    logger,
)
from engine.coding.analysis.ripple.surface import _bare
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.ripple.model import Repo
    from engine.coding.analysis.ripple.surface import TurnSurface


def _index_test_users(repo: Repo, surface: TurnSurface) -> dict[str, list[str]] | None:
    """
    name -> test files whose calls resolve to the symbol defined in its file, from the repository index
    (engine/coding/repo_index) when a complete index of the project already exists; None otherwise.
    """
    try:
        from engine.coding.repo_index import existing_index
        index = existing_index(repo.root)
        if index is None:
            return None
        targets = {**surface.added_functions, **surface.changed_signatures, **surface.changed_bodies}
        index.update_paths([Path(repo.root) / rel for rel in set(targets.values())])
        users: dict[str, list[str]] = {}
        for name, rel in targets.items():
            rows = index.query(
                "SELECT DISTINCT tf.path FROM symbols t JOIN files f ON f.id = t.file_id JOIN refs r ON r.target_id = t.id "
                "JOIN files tf ON tf.id = r.file_id WHERE f.path = ? AND t.name = ? AND tf.is_test = 1 ORDER BY tf.path "
                "LIMIT 20", (rel, _bare(name)))
            users[name] = [row["path"] for row in rows]
        return users
    except Exception as exc:                                 # the index is an optional, more precise source
        logger.debug("Ripple: repository index not used: %s", exc)
        return None


def _tests_items(repo: Repo, surface: TurnSurface) -> list[RippleItem]:
    test_files = [rel for rel in repo.files if is_test_path(rel) and _suffix(rel) in CODE_SUFFIXES]
    if not test_files:
        return []                                            # the project has no tests: nothing to keep in step
    changed_tests = {rel for rel in test_files if repo.changed(rel)}
    items: list[RippleItem] = []
    index_users = _index_test_users(repo, surface)
    known_tests = set(test_files)

    def mentioning(name: str) -> list[str]:
        bare = _bare(name)
        text = [rel for rel in test_files if _mentions(repo.text(rel) or "", bare)]
        indexed = [rel for rel in (index_users or {}).get(name, []) if rel in known_tests]
        if not indexed:
            return text
        if not _distinctive(bare):                           # a plain word: only the resolved calls are reliable
            return indexed
        return text + [rel for rel in indexed if rel not in text]

    for name, rel in surface.added_functions.items():
        if name not in surface.moved_functions and not mentioning(name):
            items.append(RippleItem(TESTS, name, msg("New public function {name} has no test", name=name), [rel]))
    for name, rel in surface.changed_signatures.items():
        users = mentioning(name)
        if users and not changed_tests & set(users):
            items.append(RippleItem(TESTS, name, msg("The signature of {name} changed but the tests that call it were not updated",
                                                     name=name), users[:3]))
    for name, rel in surface.removed_functions.items():
        users = mentioning(name)
        if users:
            items.append(RippleItem(TESTS, name, msg("Tests still use {name}, which was removed or renamed", name=name), users[:3]))
    if not changed_tests:
        for name, rel in surface.changed_bodies.items():
            users = mentioning(name)
            if users:
                items.append(RippleItem(TESTS, name, msg("{name} changed but no test was updated or added in this turn",
                                                         name=name), users[:3]))
    return items


def _doc_files(repo: Repo) -> list[str]:
    return [rel for rel in repo.files if is_doc_path(rel)]


def _code_mention(text: str, name: str) -> bool:
    """Unambiguous mention of a code name: in backticks, called, or a distinctive identifier."""
    bare = _bare(name)
    if re.search(r"`[^`\n]*" + re.escape(bare) + r"[^`\n]*`", text) or re.search(WORD.format(re.escape(bare)) + r"\(", text):
        return True
    return _distinctive(bare) and _mentions(text, bare)


def _distinctive(name: str) -> bool:
    return "_" in name.strip("_") or re.search(r"[a-z][A-Z]", name) is not None or any(ch.isdigit() for ch in name) \
        or name.startswith("--") or name.startswith("/")


def _excerpt(text: str, name: str) -> str:
    for line in text.splitlines():
        if _mentions(line, _bare(name)):
            return line.strip()[:200]
    return ""


def _docs_items(repo: Repo, surface: TurnSurface, ambiguous: list[tuple[RippleItem, str]]) -> list[RippleItem]:
    docs = _doc_files(repo)
    if not docs:
        return []
    items: list[RippleItem] = []
    removed: list[tuple[str, str]] = [(flag, "flag") for flag in surface.removed_flags]
    removed += [(name, "function") for name in surface.removed_functions]
    removed += [(path, "endpoint") for (_, path) in surface.removed_routes]
    removed += [(key, "setting") for key in surface.removed_settings]
    removed += [(var, "setting") for var in surface.removed_env]
    for name, kind in removed:
        for rel in docs:
            text = repo.text(rel) or ""
            if kind == "endpoint":
                found = re.search(re.escape(name) + r"(?![\w/-])", text) is not None
            elif kind == "flag":
                found = re.search(re.escape(name) + r"(?![\w-])", text) is not None
            else:
                found = _code_mention(text, name)
            item = RippleItem(DOCS, name, msg("{file} still mentions {name}, which was removed or renamed", file=rel, name=name), [rel])
            if found:
                items.append(item)
            elif kind in ("function", "setting") and _mentions(text, _bare(name)):
                ambiguous.append((item, _excerpt(text, name)))
    # New CLI options: docs that document the other options of the same program but not the new one
    for flag, rel in surface.added_flags.items():
        known = surface.old_flags.get(rel, set())
        for doc in docs:
            text = repo.text(doc) or ""
            if sum(1 for old in known if old in text) >= 1 and flag not in text:
                items.append(RippleItem(DOCS, flag, msg("{file} documents the other options but not the new {name}",
                                                        file=doc, name=flag), [doc]))
    for route, rel in surface.added_routes.items():
        known = surface.old_routes.get(rel, set())
        for doc in docs:
            text = repo.text(doc) or ""
            if sum(1 for _, old in known if old in text) >= 2 and route[1] not in text:
                items.append(RippleItem(DOCS, route[1], msg("{file} lists the other endpoints but not the new {name}",
                                                            file=doc, name=f"{route[0]} {route[1]}"), [doc]))
    return items
