"""
The user's electronics bench, kept by CarlEgid per user (data/electronics/bench_<user>.json, written atomically):

  parts      the parts inventory: part (type), value, package, quantity, location, notes — added by hand or from a
             photo the model read (the user confirms); "use" subtracts, "missing" compares a BOM with it
  projects   project notebooks: board, description, a BOM, and dated entries (notes, measurements with unit,
             files, photos, versions). A "version" entry copies the file into CarlEgid's data folder
             (data/electronics/projects/<project>/) so a later change of the user's file never loses it.

Nothing is ever deleted without the user's request: removing a part or a project is an explicit action of the tool.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from engine.domains.engineering.electronics import ElectronicsError
from engine.domains.engineering.electronics.values import parse_value
from engine.storage.output_names import free_file

ENTRY_KINDS = ("note", "measurement", "file", "photo", "version", "code", "bom")
_lock = threading.Lock()


def _who(user_id: str | None) -> str:
    return re.sub(r"[^\w.-]+", "_", user_id or "owner").strip("._") or "owner"


def path_for(data_dir: str | Path, user_id: str | None) -> Path:
    return Path(data_dir) / "electronics" / f"bench_{_who(user_id)}.json"


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, json.JSONDecodeError) as exc:
        raise ElectronicsError(f"the bench file {path} cannot be read: {exc}") from exc
    data.setdefault("parts", [])
    data.setdefault("projects", [])
    return data


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def _normal_value(value: str) -> str:
    """"4k7", "4.7k", "4700" -> the same key; non-numeric values (ATmega328P) lower-cased."""
    text = str(value or "").strip()
    try:
        return f"{parse_value(text):.6g}"
    except ElectronicsError:
        return text.lower()


def _key(part: str, value: str, package: str = "") -> tuple:
    return (str(part or "").strip().lower(), _normal_value(value), str(package or "").strip().lower())


def _find_part(items: list[dict], part: str, value: str, package: str = "") -> dict | None:
    wanted = _key(part, value, package)
    exact = next((i for i in items if _key(i["part"], i.get("value", ""), i.get("package", "")) == wanted), None)
    if exact or package:
        return exact
    loose = [i for i in items if _key(i["part"], i.get("value", ""))[:2] == wanted[:2]]
    return loose[0] if len(loose) == 1 else None


def _quantity(value) -> int:
    """A quantity as given: 0 stays 0, only a missing one is 1 (review 2026-10-29)."""
    return 1 if value is None or value == "" else int(value)


def add_part(path: Path, raw: dict) -> dict:
    part = str(raw.get("part") or "").strip()
    if not part:
        raise ElectronicsError("a part needs its type (resistor, LED, ESP32 DevKit, DHT22...)")
    quantity = _quantity(raw.get("quantity"))
    if quantity < 0:
        raise ElectronicsError("the quantity must not be negative")
    entry = {"part": part[:80], "value": str(raw.get("value") or "")[:40], "package": str(raw.get("package") or "")[:40],
             "quantity": quantity, "location": str(raw.get("location") or "")[:80],
             "notes": str(raw.get("notes") or "")[:300], "updated": time.strftime("%Y-%m-%d")}
    with _lock:
        data = load(path)
        existing = _find_part(data["parts"], entry["part"], entry["value"], entry["package"])
        if existing and raw.get("set_quantity"):
            existing.update(entry)
        elif existing:
            existing["quantity"] = int(existing.get("quantity", 0)) + quantity
            existing.update({k: v for k, v in entry.items() if k not in ("quantity",) and v})
            entry = existing
        else:
            data["parts"].append(entry)
        save(path, data)
    return entry


def use_part(path: Path, part: str, value: str, quantity: int, package: str = "") -> dict:
    if quantity <= 0:
        raise ElectronicsError("the quantity used must be positive")
    with _lock:
        data = load(path)
        entry = _find_part(data["parts"], part, value, package)
        if entry is None:
            raise ElectronicsError(f"no {part} {value} in the inventory")
        before = int(entry.get("quantity", 0))
        entry["quantity"] = max(0, before - quantity)
        save(path, data)
    result = {"part": entry["part"], "value": entry["value"], "before": before, "remaining": entry["quantity"]}
    if quantity > before:
        result["warning"] = f"needed {quantity}, only {before} were in stock"
    return result


def remove_part(path: Path, part: str, value: str, package: str = "") -> bool:
    with _lock:
        data = load(path)
        entry = _find_part(data["parts"], part, value, package)
        if entry is None:
            return False
        data["parts"].remove(entry)
        save(path, data)
        return True


def missing(data: dict, bom: list[dict]) -> dict:
    """A BOM ([{part, value, quantity}]) against the inventory: what is there, what is short, what to buy."""
    have, short = [], []
    for row in bom:
        need = _quantity(row.get("quantity"))
        entry = _find_part(data["parts"], row.get("part", ""), row.get("value", ""), row.get("package", ""))
        stock = int(entry.get("quantity", 0)) if entry else 0
        item = {"part": row.get("part", ""), "value": row.get("value", ""), "need": need, "in_stock": stock}
        if entry and entry.get("location"):
            item["location"] = entry["location"]
        if stock >= need:
            have.append(item)
        else:
            item["to_buy"] = need - stock
            short.append(item)
    return {"available": have, "missing": short, "complete": not short}


# --------------------------------------------------------------------------- #
# Project notebooks
# --------------------------------------------------------------------------- #

def _project(data: dict, name: str) -> dict | None:
    key = str(name or "").strip().lower()
    return next((p for p in data["projects"] if p["name"].lower() == key), None)


def new_project(path: Path, raw: dict) -> dict:
    name = str(raw.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ElectronicsError("a project needs a name (at most 80 characters)")
    with _lock:
        data = load(path)
        if _project(data, name):
            raise ElectronicsError(f"a project named '{name}' already exists")
        project = {"name": name, "board": str(raw.get("board") or ""), "description": str(raw.get("description") or "")[:500],
                   "created": time.strftime("%Y-%m-%d %H:%M"), "bom": [], "entries": []}
        data["projects"].append(project)
        save(path, data)
    return project


def add_entry(path: Path, project_name: str, raw: dict, data_dir: str | Path, user_id: str | None,
              source: Path | None = None) -> dict:
    kind = str(raw.get("kind") or "note")
    if kind not in ENTRY_KINDS:
        raise ElectronicsError("kind: " + ", ".join(ENTRY_KINDS))
    entry = {"time": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, "text": str(raw.get("text") or "")[:2000]}
    if kind == "measurement":
        if raw.get("value") in (None, ""):
            raise ElectronicsError("a measurement needs a value (and its unit)")
        entry.update({"value": float(raw["value"]), "unit": str(raw.get("unit") or ""), "where": str(raw.get("where") or "")})
    if kind == "bom":
        rows = raw.get("bom") or []
        if not isinstance(rows, list) or not rows:
            raise ElectronicsError("bom: a list of {part, value, quantity}")
        entry["rows"] = len(rows)
    with _lock:
        data = load(path)
        project = _project(data, project_name)
        if project is None:
            raise ElectronicsError(f"no project named '{project_name}'")
        if kind == "bom":
            project["bom"] = [{"part": str(r.get("part", "")), "value": str(r.get("value", "")),
                               "quantity": _quantity(r.get("quantity")), "package": str(r.get("package", ""))}
                              for r in rows][:300]
        if source is not None:
            entry["file"] = str(source)
            if kind == "version":
                # one safe folder name ("..", "." or "a/b" never leave the projects folder)
                folder_name = re.sub(r"[^\w.-]+", "_", project["name"]).strip("._") or "project"
                # a copy of his project's file: his account's media (engine/storage/media_places.py)
                from engine.storage import media_places

                below = Path(_who(user_id)) / folder_name
                home = media_places.user_or_owner(user_id)
                folder = media_places.new(Path(media_places.ELECTRONICS) / below,
                                          Path(data_dir) / "electronics" / "projects" / below, home=home)
                folder.mkdir(parents=True, exist_ok=True)
                number = 1 + sum(1 for e in project["entries"] if e["kind"] == "version")
                # two project names can share a folder: never overwrite
                copy = free_file(folder, f"v{number}", f"_{source.name}", mkdir=False)
                shutil.copy2(source, copy)
                entry["copy"] = str(copy)
                entry["version"] = number
        project["entries"].append(entry)
        save(path, data)
    return entry


def show_project(data: dict, name: str, last: int = 40) -> dict:
    project = _project(data, name)
    if project is None:
        raise ElectronicsError(f"no project named '{name}'")
    measurements = [e for e in project["entries"] if e["kind"] == "measurement"]
    return {**{k: v for k, v in project.items() if k != "entries"}, "entries": project["entries"][-last:],
            "total_entries": len(project["entries"]), "measurements": len(measurements),
            "versions": [e for e in project["entries"] if e["kind"] == "version"][-10:]}
