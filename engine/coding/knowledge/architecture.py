"""
Architecture (top-level folders, entry points, purpose) and critical modules (repository index centrality, import
scan fallback) of the knowledge base. Part of engine/coding/turn/project_knowledge.py (the facade re-exports every name).
"""

from __future__ import annotations

import ast
import logging
from collections import Counter
from pathlib import Path

from engine.coding.knowledge.base import (LANGUAGE_NAMES, _json, _read, _strip_front_matter, is_test_path,
                                          walk_sources)

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Architecture and critical modules
# --------------------------------------------------------------------------- #

def _first_line(text: str) -> str:
    """First sentence-like line of a README / docstring (a title only when there is nothing else)."""
    title = ""
    for line in _strip_front_matter(text).splitlines():
        line = line.strip()
        if not line or line.startswith(("<!--", "[!", "![", "```", "---", "===")):
            continue
        if line.startswith("#"):
            title = title or line.lstrip("#").strip()
            continue
        return line[:160]
    return title[:160]


def _folder_summary(folder: Path) -> str:
    for name in ("README.md", "README.rst", "README.txt", "README"):
        if (folder / name).is_file():
            return _first_line(_read(folder / name, 4000))
    init = folder / "__init__.py"
    if init.is_file():
        try:
            doc = ast.get_docstring(ast.parse(_read(init, 20_000)))
        except (SyntaxError, ValueError):
            doc = None
        if doc:
            return doc.strip().splitlines()[0][:160]
    return ""


ENTRY_NAMES = ("main.py", "__main__.py", "app.py", "manage.py", "cli.py", "server.py", "index.js", "index.ts",
               "main.go", "main.rs", "Main.java", "Program.cs")


def describe_architecture(root: Path, files: list[Path]) -> list[str]:
    root = Path(root)
    lines: list[str] = []
    purpose = _first_line(_read(root / "README.md", 6000)) if (root / "README.md").is_file() else ""
    if purpose:
        lines.append(f"Purpose (README): {purpose}")
    folders: dict[str, Counter] = {}
    for relative in files:
        top = relative.parts[0] if len(relative.parts) > 1 else "."
        folders.setdefault(top, Counter())[LANGUAGE_NAMES.get(relative.suffix.lower(), "other")] += 1
    for top, languages in sorted(folders.items(), key=lambda item: -sum(item[1].values()))[:10]:
        count = sum(languages.values())
        language = languages.most_common(1)[0][0]
        summary = _folder_summary(root / top) if top != "." else ""
        label = "(root files)" if top == "." else f"{top}/"
        lines.append(f"{label} - {count} {language} files" + (f": {summary}" if summary else ""))
    entries = sorted({str(relative) for relative in files if relative.name in ENTRY_NAMES and len(relative.parts) <= 3})
    package = _json(root / "package.json")
    if isinstance(package.get("main"), str):
        entries.append(package["main"])
    if isinstance(package.get("bin"), dict):
        entries += [str(value) for value in package["bin"].values()]
    if entries:
        lines.append("Entry points: " + ", ".join(entries[:8]))
    return lines


def _python_module_map(root: Path, files: list[Path]) -> dict[str, str]:
    modules: dict[str, str] = {}
    for relative in files:
        if relative.suffix != ".py":
            continue
        for base in ((), ("src",)):
            if base and relative.parts[:1] != base:
                continue
            parts = list(relative.with_suffix("").parts[len(base):])
            if parts and parts[-1] == "__init__":
                parts = parts[:-1]
            if parts:
                modules[".".join(parts)] = str(relative)
    return modules


def _fallback_centrality(root: Path, files: list[Path]) -> dict[str, dict]:
    """Python-only import in-degree (no index available)."""
    modules = _python_module_map(root, files)
    importers: dict[str, set[str]] = {}
    for relative in files[:3000]:
        if relative.suffix != ".py":
            continue
        try:
            tree = ast.parse(_read(root / relative, 200_000))
        except (SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
            for name in names:
                target = modules.get(name)
                if target and target != str(relative):
                    importers.setdefault(target, set()).add(str(relative))
    return {path: {"importers": len(users), "calls": 0, "churn": 0} for path, users in importers.items()}


def critical_modules(root: Path, files: list[Path] | None = None, limit: int = 8) -> list[str]:
    """The most depended-upon / most changed source files, with the reason."""
    root = Path(root)
    facts: dict[str, dict] = {}
    try:
        from engine.coding.repo_index import existing_index
        index = existing_index(root)
    except Exception:
        index = None
    if index is not None:
        try:
            rows = index.query(
                "SELECT f.path, f.churn, "
                "(SELECT COUNT(DISTINCT i.file_id) FROM imports i WHERE i.target_file_id = f.id AND i.file_id != f.id), "
                "(SELECT COUNT(*) FROM refs r JOIN symbols s ON s.id = r.target_id WHERE s.file_id = f.id AND r.file_id != f.id) "
                "FROM files f WHERE f.is_test = 0")
            facts = {row[0]: {"churn": int(row[1] or 0), "importers": int(row[2] or 0), "calls": int(row[3] or 0)}
                     for row in rows}
        except Exception as exc:
            logger.debug("Index centrality query failed: %s", exc)
            facts = {}
    if not facts:
        facts = _fallback_centrality(root, walk_sources(root) if files is None else files)
    scored = sorted(((info["importers"] * 2 + info["calls"] * 0.25 + info["churn"] * 0.5, path, info)
                     for path, info in facts.items() if not is_test_path(path)), key=lambda item: (-item[0], item[1]))
    lines = []
    for score, path, info in scored[:limit]:
        if score <= 0:
            break
        reasons = []
        if info["importers"]:
            reasons.append(f"imported by {info['importers']} files")
        if info["calls"]:
            reasons.append(f"{info['calls']} calls from other files")
        if info["churn"]:
            reasons.append(f"changed in {info['churn']} recent commits")
        lines.append(f"{path} - {', '.join(reasons)}")
    return lines
