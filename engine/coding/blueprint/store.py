"""
Where blueprints live in a project and how they are read and written.

    <project>/.carlegid/blueprints/<slug>.yaml   one blueprint per feature
    <project>/.carlegid/charter.yaml             the project's principles (charter.py)
    <project>/.carlegid/cache/                    the trace index (trace.py): rebuilt at will, never needed

Written atomically (engine/core/atomic_write.py) with a stable key and list order, so an unchanged
blueprint is byte-identical after a save and a diff shows only what moved. YAML is read with safe_load only.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import yaml

from engine.coding.blueprint.model import Blueprint
from engine.core.atomic_write import atomic_write

HOME = ".carlegid"
FOLDER = "blueprints"
CHARTER_FILE = "charter.yaml"
CACHE = "cache"
SUFFIX = ".yaml"


class BlueprintError(ValueError):
    """A blueprint that cannot be read (its file, its YAML) or a slug that is not one."""


def home(project: Path | str) -> Path:
    return Path(project) / HOME


def ensure_ignored(project: Path | str) -> None:
    """The project's git never sees .carlegid/ (its LOCAL exclude file, .git/info/exclude: nothing committed, nothing
    in the person's diff to review). Measured 2026-11-07: the blueprints, caches and proofs made 136 review lines of a
    58-line rename and its failing proofs sent the agent from 17 to 52 steps."""
    info = Path(project) / ".git" / "info"
    if not info.parent.is_dir():
        return
    exclude = info / "exclude"
    try:
        text = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        if not any(line.strip() in (f"{HOME}/", HOME, f"/{HOME}/") for line in text.splitlines()):
            info.mkdir(parents=True, exist_ok=True)
            exclude.write_text(text + ("" if not text or text.endswith("\n") else "\n") + f"{HOME}/\n", encoding="utf-8")
    except OSError:
        pass                                             # a read-only repository: the files stay visible, nothing breaks


def folder(project: Path | str) -> Path:
    return home(project) / FOLDER


def cache_dir(project: Path | str) -> Path:
    return home(project) / CACHE


def charter_path(project: Path | str) -> Path:
    return home(project) / CHARTER_FILE


def slugify(title: str) -> str:
    """"Esporta il report in PDF" -> "esporta-il-report-in-pdf" (ascii, at most 48 characters)."""
    text = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:48].strip("-")
    if not slug:
        raise BlueprintError("a blueprint needs a title with at least one letter or digit")
    return slug


def path_of(project: Path | str, slug: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", slug or ""):
        raise BlueprintError(f"not a blueprint name: {slug!r}")
    return folder(project) / f"{slug}{SUFFIX}"


def dump(blueprint: Blueprint) -> str:
    return yaml.safe_dump(blueprint.to_dict(), sort_keys=False, allow_unicode=True, width=120, default_flow_style=False)


def save(project: Path | str, blueprint: Blueprint) -> Path:
    ensure_ignored(project)
    path = path_of(project, blueprint.slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = dump(blueprint)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return path                                       # unchanged: not even its mtime moves
    return atomic_write(path, text)


def load_file(path: Path) -> Blueprint:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise BlueprintError(f"{path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise BlueprintError(f"{path.name}: a blueprint is a mapping")
    blueprint = Blueprint.from_dict(data)
    blueprint.slug = blueprint.slug or path.stem
    return blueprint


def load(project: Path | str, slug: str) -> Blueprint:
    path = path_of(project, slug)
    if not path.is_file():
        raise BlueprintError(f"no blueprint {slug!r} in {folder(project)}")
    return load_file(path)


def slugs(project: Path | str) -> list[str]:
    where = folder(project)
    return sorted(path.stem for path in where.glob(f"*{SUFFIX}")) if where.is_dir() else []


def draft(project: Path | str, title: str, intent: str = "") -> Blueprint:
    """A new, empty blueprint saved under the title's slug; an existing one is never overwritten."""
    blueprint = Blueprint(slugify(title), title.strip(), intent.strip())
    if path_of(project, blueprint.slug).exists():
        raise BlueprintError(f"blueprint {blueprint.slug!r} exists already")
    save(project, blueprint)
    return blueprint


__all__ = ["BlueprintError", "cache_dir", "charter_path", "draft", "dump", "folder", "home", "load", "load_file",
           "path_of", "save", "slugify", "slugs"]
