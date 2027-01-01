"""
The owner's recipes: one YAML file each in <training_root>/data_builder/recipes/, written to a temporary file and
renamed into place; an existing recipe is replaced only when the caller says so, and a deleted one goes to CarlEgid's
Trash (engine/storage/trash.py: recoverable), never removed for good. The examples shipped with CarlEgid
(data_builder/examples/) are read-only: opening one gives its recipe with its seed path made absolute, ready to save
under the owner's own name.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView
from engine.domains.science.mlresearch.data_builder import recipe as recipes
from engine.domains.science.mlresearch.data_builder.run_files import RECIPES, owner_only, root

EXAMPLES = Path(__file__).with_name("examples")
SUFFIX = ".yaml"


class RecipeExists(FileExistsError):
    pass


def folder(settings: Any) -> Path:
    return root(settings) / RECIPES


def path_of(base: Path, name: str) -> Path:
    if not recipes.valid_name(name):
        raise ValueError(f"{name!r}: a recipe name of letters, digits, '-', '_' and '.' (64 at most)")
    return base / f"{name}{SUFFIX}"


def _row(path: Path, example: bool) -> dict:
    try:
        data = recipes.parse(path.read_text(encoding="utf-8"))
    except (OSError, recipes.RecipeError) as exc:
        return {"name": path.stem, "example": example, "problem": str(exc)}
    blocks = data.get("blocks") if isinstance(data.get("blocks"), list) else []
    return {"name": path.stem, "example": example, "summary": str(data.get("summary") or ""),
            "blocks": len(blocks), "modified": path.stat().st_mtime}


def listing(settings: Any) -> list[dict]:
    """The owner's recipes (newest first), then the examples."""
    base = folder(settings)
    own = sorted(base.glob(f"*{SUFFIX}"), key=lambda p: p.stat().st_mtime, reverse=True) if base.is_dir() else []
    return [_row(p, False) for p in own] + [_row(p, True) for p in sorted(EXAMPLES.glob(f"*{SUFFIX}"))]


def read(settings: Any, name: str, example: bool = False) -> tuple[dict, Path]:
    """(recipe, the folder its relative paths start from); FileNotFoundError when there is none."""
    base = EXAMPLES if example else folder(settings)
    path = path_of(base, name)
    data = recipes.parse(path.read_text(encoding="utf-8"))
    if example:
        for block in data.get("blocks") or []:
            if isinstance(block, dict) and block.get("kind") == "seed" and isinstance(block.get("path"), str):
                block["path"] = str((EXAMPLES / block["path"]).resolve())
    return data, base


def save(settings: Any, name: str, data: dict, overwrite: bool = False) -> Path:
    base = folder(settings)
    path = path_of(base, name)
    if path.exists() and not overwrite:
        raise RecipeExists(f"a recipe named {name} exists: replace it only with overwrite")
    base.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(recipes.dump({**data, "name": name}), encoding="utf-8")
    owner_only(temporary)
    os.replace(temporary, path)
    return path


def to_trash(settings: Any, services: SettingsView, name: str) -> bool:
    """The recipe moved to CarlEgid's Trash; False when there is none (or the Trash could not keep it)."""
    from engine.storage.trash import Trash

    path = path_of(folder(settings), name)
    if not path.is_file():
        return False
    entry = Trash.for_services(services).keep(path, reason="recipe deleted on the Synthetic data page",
                                              source="data_builder")
    return entry is not None
