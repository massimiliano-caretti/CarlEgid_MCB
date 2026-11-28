"""
Python side of the API cards (engine/coding/assist/api_cards.py): the ApiInfo of a RESOLVE_SCRIPT record and the
installed versions of the declared dependencies read from a virtual environment without running it. The resolution
itself (resolve_python, run_json_script) stays in api_cards.py.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from engine.coding.assist.api.model import ApiInfo

logger = logging.getLogger(__name__)


def _python_info(record: dict) -> ApiInfo:
    return ApiInfo(
        name=str(record.get("name", "")), language="python", status=str(record.get("status", "unknown")),
        package=str(record.get("top", "")), kind=str(record.get("kind", "")),
        signature=str(record.get("signature", "")), doc=str(record.get("doc", "")),
        version=str(record.get("version", "")), stdlib=bool(record.get("stdlib")), callable=bool(record.get("callable")),
        params=[str(p) for p in record["params"]] if isinstance(record.get("params"), list) else None,
        var_keyword=bool(record.get("var_keyword")),
        members=[str(m) for m in record.get("members") or []], similar=[str(m) for m in record.get("similar") or []],
        parent=str(record.get("parent", "")), missing=str(record.get("missing", "")), error=str(record.get("error", "")))


def _python_declared(root: Path) -> list[str]:
    try:
        from engine.coding.workspace.environment import _python_direct_dependencies
        return _python_direct_dependencies(root)
    except Exception as exc:
        logger.debug("declared Python dependencies not read: %s", exc)
        return []


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _static_versions(python: str, names: list[str]) -> dict[str, str]:
    """{declared name: version} from the dist-info folders of a virtual environment, without running it."""
    base = Path(os.path.abspath(python)).parent.parent
    wanted = {_normalized(name): name for name in names}
    found: dict[str, str] = {}
    for site in [*base.glob("lib/python*/site-packages"), base / "Lib" / "site-packages"]:
        try:
            entries = list(os.scandir(site))
        except OSError:
            continue
        for entry in entries:
            if entry.name.endswith(".dist-info"):
                distribution, _, version = entry.name[:-len(".dist-info")].partition("-")
                name = wanted.get(_normalized(distribution))
                if name and version:
                    found.setdefault(name, version)
    return found


def _site_folders(python: str) -> list[Path]:
    base = Path(os.path.abspath(python)).parent.parent
    return [*base.glob("lib/python*/site-packages"), base / "Lib" / "site-packages"]


def _top_level_names(dist_info: Path) -> set[str]:
    """The importable top-level names of one installed distribution (top_level.txt, else its RECORD)."""
    try:
        listed = (dist_info / "top_level.txt").read_text(encoding="utf-8").split()
        if listed:
            return {name.strip() for name in listed if name.strip()}
    except OSError:
        pass
    names = set()
    try:
        for line in (dist_info / "RECORD").read_text(encoding="utf-8").splitlines():
            first = line.split(",", 1)[0].split("/", 1)[0]
            if first and not first.endswith((".dist-info", ".data")) and first != "__pycache__":
                names.add(first[:-3] if first.endswith(".py") else first)
    except OSError:
        pass
    return names


def static_import_versions(python: str, imports: list[str]) -> dict[str, tuple[str, str]]:
    """
    {import name: (distribution, version)} of the given top-level imports, read from the environment's dist-info
    folders without starting it (cv2 -> opencv-python 5.0.0). An import missing from the result is not installed
    there (or installed in a way that leaves no record, e.g. a bare module copied by hand).
    """
    wanted = set(imports)
    found: dict[str, tuple[str, str]] = {}
    for site in _site_folders(python):
        try:
            entries = [entry for entry in os.scandir(site) if entry.name.endswith(".dist-info")]
        except OSError:
            continue
        for entry in entries:
            distribution, _, version = entry.name[:-len(".dist-info")].partition("-")
            for name in _top_level_names(Path(entry.path)) & wanted:
                found.setdefault(name, (distribution, version))
        for name in wanted - set(found):                 # a package without dist-info (e.g. installed by conda)
            if (site / name / "__init__.py").exists() or (site / f"{name}.py").exists():
                found[name] = (name, "")
    return found
