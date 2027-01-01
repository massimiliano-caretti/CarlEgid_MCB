"""
Work grouped by system boundary (part of the task ledger, agent.task_ledger).

A broad change listed file by file hides what it crosses: a change to a persisted format needs its migration, its
serialization, the API that exposes it and the callers that read it, even when the edited function is small. When
the plan of a coding turn names enough files (BROAD_MIN_FILES, or files of two boundaries or more), the ledger
groups them by boundary:

    api            routes, endpoints, contracts, public interfaces, CLI entry points
    persistence    storage, schema, models, repositories, serializers
    migrations     migration folders and files, schema versions
    integrations   clients, adapters, connectors, webhooks, plugins
    tests          test files
    code           everything else
    callers        files that import a planned file (repository index, engine/coding/repo_index), not planned

The classification is path-based and deterministic; the callers come from the `imports` table of an index that is
already complete (existing_index: never starts a build, never waits). Pure apart from that one read.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

BROAD_MIN_FILES = 3
MAX_CALLERS = 8
MAX_FILES = 30
BOUNDARIES = (
    ("migrations", re.compile(r"(^|/)(migrations?|alembic|migrate|db/versions?)(/|$)|(^|/)\d{3,}_[^/]+\.(py|sql)$"
                              r"|migration|schema_version", re.I)),
    ("tests", re.compile(r"(^|/)(tests?|spec|__tests__)/|(^|/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$", re.I)),
    ("api", re.compile(r"(^|/)(api|routes?|endpoints?|views?|controllers?|contracts?|handlers?|cli|commands?)(/|\.|$)"
                       r"|openapi|graphql|\.proto$|(^|/)(__init__|public|interface)\.py$", re.I)),
    ("persistence", re.compile(r"(^|/)(storage|stores?|db|database|models?|schemas?|repositor(y|ies)|persistence|"
                               r"dao|orm|serializ\w*)(/|\.|_|$)|\.sql$", re.I)),
    ("integrations", re.compile(r"(^|/)(integrations?|clients?|adapters?|connectors?|webhooks?|plugins?|"
                                r"providers?|external|channels?)(/|\.|_|$)", re.I)),
)
ORDER = ("api", "persistence", "migrations", "callers", "integrations", "tests", "code")
PATH_TOKEN = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|js|ts|tsx|jsx|go|rs|java|kt|rb|php|cs|sql|proto|"
                        r"ya?ml|json|toml|md|html|css|vue|c|h|cpp|hpp|swift))\b")


def boundary_of(path: str) -> str:
    text = str(path).replace("\\", "/")
    return next((name for name, pattern in BOUNDARIES if pattern.search(text)), "code")


def paths_in(text: str) -> list[str]:
    """File paths named in a plan text (in order, once each)."""
    return list(dict.fromkeys(match.group(1).lstrip("./") for match in PATH_TOKEN.finditer(text or "")))


def is_broad(paths: list[str]) -> bool:
    return len(paths) >= BROAD_MIN_FILES or len({boundary_of(p) for p in paths}) >= 2


def callers_of(index, paths: list[str], limit: int = MAX_CALLERS) -> list[str]:
    """Files of the index that import one of `paths` (relative to the index root), tests and planned files left out."""
    if index is None or not paths:
        return []
    marks = ",".join("?" for _ in paths)
    try:
        rows = index.query(
            f"SELECT DISTINCT f.path FROM imports i JOIN files t ON t.id = i.target_file_id "
            f"JOIN files f ON f.id = i.file_id WHERE t.path IN ({marks}) AND f.is_test = 0 LIMIT ?",
            (*paths, limit + len(paths)))
    except Exception as exc:
        logger.debug("Callers not read from the repository index: %s", exc)
        return []
    planned = set(paths)
    return [row[0] for row in rows if row[0] not in planned][:limit]


def relative_paths(paths: list[str], root: Path | None) -> list[str]:
    """Paths relative to the project root when they are under it (the index's own form)."""
    result = []
    for raw in paths:
        text = str(raw).replace("\\", "/")
        if root is not None:
            try:
                text = Path(text).resolve().relative_to(Path(root).resolve()).as_posix() if Path(text).is_absolute() \
                    else text
            except (ValueError, OSError):
                pass
        result.append(text.lstrip("./"))
    return list(dict.fromkeys(result))


def group(paths: list[str], index=None) -> dict[str, list[str]]:
    """The planned files by boundary, plus their callers from the index; {} when the change is not broad."""
    paths = list(dict.fromkeys(paths))[:MAX_FILES]
    if not is_broad(paths):
        return {}
    groups: dict[str, list[str]] = {name: [] for name in ORDER}
    for path in paths:
        groups[boundary_of(path)].append(path)
    groups["callers"] = callers_of(index, [p for p in paths if boundary_of(p) != "tests"])
    named = {"callers": "callers (repository index)"}
    return {named.get(name, name): items for name, items in groups.items() if items}


def project_index(root: Path | None):
    """The complete repository index of the project, or None (never builds, never waits)."""
    if root is None:
        return None
    try:
        from engine.coding import repo_index
        return repo_index.existing_index(root)
    except Exception as exc:
        logger.debug("Repository index not available for the boundaries: %s", exc)
        return None
