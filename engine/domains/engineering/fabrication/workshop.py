"""
The user's workshop, kept by CarlEgid per user (data/fabrication/workshop_<user>.json, written atomically):

  machines     what the user declared at setup: name, kind (fdm / resin / cnc / laser), make and model, build volume
               or travel, nozzle, controller / firmware (marlin, klipper, prusalink, octoprint, bambu, grbl, fluidnc,
               linuxcnc, mach3), address on the local network, power (W), spindle range, rigidity, acceleration,
               rapid rate, hotend / bed temperature limits (max_hotend_c / max_bed_c, checked before a print starts).
               Support is generic: the tools take their limits from here, so any make works.
               API keys are NEVER stored here: they live in CarlEgid's secrets folder (machines.py key_store).
  inventory    spools and resin bottles: material, colour, brand, remaining grams / ml, price; "use" subtracts what a
               print took (from the G-code analysis) and warns when a spool runs low
  maintenance  tasks with an interval in printing hours and / or days (nozzle, belts, lubrication, FEP film,
               spindle bearings...), what was done when; "due" computes which tasks are due now

Nothing here is ever deleted without the user's request: removing an entry is an explicit action of the tool.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from engine.domains.engineering.fabrication import FabricationError

KINDS = ("fdm", "resin", "cnc", "laser")
CONTROLLERS = ("marlin", "klipper", "moonraker", "octoprint", "prusalink", "bambu", "grbl", "fluidnc", "linuxcnc",
               "mach3", "other")
MACHINE_FIELDS = {"name": str, "kind": str, "make": str, "model": str, "size_mm": list, "nozzle_mm": float,
                  "controller": str, "address": str, "power_w": float, "spindle_min_rpm": float,
                  "spindle_max_rpm": float, "spindle_power_w": float, "rigidity": str, "accel_mm_s2": float,
                  "rapid_mm_min": float, "max_feed_mm_min": float, "laser_power_w": float, "camera_url": str, "notes": str,
                  "max_hotend_c": float, "max_bed_c": float}
LOW_STOCK_G = 100.0
_lock = threading.Lock()


def path_for(data_dir: str | Path, user_id: str | None) -> Path:
    who = re.sub(r"[^\w.-]+", "_", user_id or "owner").strip("._") or "owner"
    return Path(data_dir) / "fabrication" / f"workshop_{who}.json"


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, json.JSONDecodeError) as exc:
        raise FabricationError(f"the workshop file {path} cannot be read: {exc}") from exc
    data.setdefault("machines", [])
    data.setdefault("inventory", [])
    data.setdefault("maintenance", [])
    return data


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


def _clean_machine(raw: dict) -> dict:
    machine = {}
    for key, kind in MACHINE_FIELDS.items():
        if key not in raw or raw[key] in (None, ""):
            continue
        value = raw[key]
        try:
            if kind is float:
                value = float(value)
            elif kind is list:
                value = [float(v) for v in value][:3]
                if len(value) != 3 or min(value) <= 0:
                    raise ValueError("three positive sizes (x, y, z) in mm")
            else:
                value = str(value).strip()[:200]
        except (TypeError, ValueError) as exc:
            raise FabricationError(f"machine field {key}: {exc}") from exc
        machine[key] = value
    if not machine.get("name"):
        raise FabricationError("a machine needs a name (e.g. 'Ender 3', 'resin', 'router')")
    if machine.get("kind") not in KINDS:
        raise FabricationError(f"kind must be one of {', '.join(KINDS)}")
    controller = machine.get("controller", "").lower()
    if controller and controller not in CONTROLLERS:
        raise FabricationError(f"controller must be one of {', '.join(CONTROLLERS)}")
    if controller:
        machine["controller"] = controller
    if machine.get("rigidity") and machine["rigidity"] not in ("light", "medium", "rigid"):
        raise FabricationError("rigidity: light (desktop 3018-style), medium (hobby router), rigid (steel mill)")
    return machine


def _find(items: list[dict], name: str) -> dict | None:
    key = str(name or "").strip().lower()
    return next((item for item in items if str(item.get("name", "")).lower() == key), None)


def machine(data: dict, name: str = "", kind: str = "") -> dict | None:
    """The machine by name; without a name, the only one of that kind (or the only one at all)."""
    if name:
        return _find(data["machines"], name)
    candidates = [m for m in data["machines"] if not kind or m.get("kind") == kind]
    return candidates[0] if len(candidates) == 1 else None


def set_machine(path: Path, raw: dict) -> dict:
    with _lock:
        data = load(path)
        clean = _clean_machine(raw)
        existing = _find(data["machines"], clean["name"])
        if existing:
            existing.update(clean)
        else:
            data["machines"].append(clean)
        save(path, data)
        return existing or clean


def remove_entry(path: Path, section: str, name: str) -> bool:
    with _lock:
        data = load(path)
        entry = _find(data[section], name)
        if entry is None:
            return False
        data[section].remove(entry)
        save(path, data)
        return True


def add_stock(path: Path, raw: dict) -> dict:
    name = str(raw.get("name") or "").strip()
    material = str(raw.get("material") or "").strip()
    if not name or not material:
        raise FabricationError("a spool / bottle needs a name and a material")
    entry = {"name": name, "material": material, "colour": str(raw.get("colour") or ""),
             "brand": str(raw.get("brand") or ""), "kind": "resin" if raw.get("ml") is not None else "filament",
             "remaining": float(raw.get("grams") if raw.get("grams") is not None else raw.get("ml") or 0.0),
             "unit": "ml" if raw.get("ml") is not None else "g", "price": raw.get("price"),
             "added": time.strftime("%Y-%m-%d")}
    if entry["remaining"] < 0:
        raise FabricationError("the quantity must not be negative")
    with _lock:
        data = load(path)
        existing = _find(data["inventory"], name)
        if existing:
            existing.update(entry)
        else:
            data["inventory"].append(entry)
        save(path, data)
    return entry


def use_stock(path: Path, name: str, amount: float) -> dict:
    if amount <= 0:
        raise FabricationError("the amount used must be positive")
    with _lock:
        data = load(path)
        entry = _find(data["inventory"], name)
        if entry is None:
            raise FabricationError(f"no spool / bottle named '{name}' in the inventory")
        before = float(entry.get("remaining") or 0.0)
        entry["remaining"] = round(max(0.0, before - amount), 2)
        save(path, data)
    result = {"name": entry["name"], "before": before, "used": amount, "remaining": entry["remaining"],
              "unit": entry.get("unit", "g")}
    if amount > before:
        result["warning"] = f"the print needs {amount:g} {result['unit']} but only {before:g} are left: change the spool"
    elif entry["remaining"] < LOW_STOCK_G:
        result["warning"] = "running low"
    return result


def add_task(path: Path, raw: dict) -> dict:
    name = str(raw.get("name") or "").strip()
    if not name:
        raise FabricationError("a maintenance task needs a name")
    hours, days = raw.get("every_hours"), raw.get("every_days")
    if not hours and not days:
        raise FabricationError("give every_hours (printing / spindle hours) and / or every_days")
    task = {"name": name, "machine": str(raw.get("machine") or ""), "every_hours": float(hours) if hours else None,
            "every_days": float(days) if days else None, "done_at": raw.get("done_at") or time.time(),
            "hours_at_done": float(raw.get("hours_now") or 0.0), "log": []}
    with _lock:
        data = load(path)
        existing = _find(data["maintenance"], name)
        if existing:
            existing.update({k: v for k, v in task.items() if k != "log"})
        else:
            data["maintenance"].append(task)
        save(path, data)
    return task


def task_done(path: Path, name: str, hours_now: float | None = None, note: str = "") -> dict:
    with _lock:
        data = load(path)
        task = _find(data["maintenance"], name)
        if task is None:
            raise FabricationError(f"no maintenance task named '{name}'")
        task["done_at"] = time.time()
        if hours_now is not None:
            task["hours_at_done"] = float(hours_now)
        task.setdefault("log", []).append({"date": time.strftime("%Y-%m-%d %H:%M"), "hours": hours_now,
                                           "note": note[:300]})
        task["log"] = task["log"][-50:]
        save(path, data)
    return task


def due(data: dict, machine_hours: dict[str, float] | None = None, now: float | None = None) -> list[dict]:
    """Tasks due now: days since done >= every_days, or machine hours since done >= every_hours."""
    now = now or time.time()
    machine_hours = machine_hours or {}
    out = []
    for task in data["maintenance"]:
        reasons = []
        if task.get("every_days"):
            days = (now - float(task.get("done_at") or 0)) / 86400
            if days >= task["every_days"]:
                reasons.append(f"{days:.0f} days since last done (every {task['every_days']:g})")
        hours_now = machine_hours.get(task.get("machine") or "")
        if task.get("every_hours") and hours_now is not None:
            used = hours_now - float(task.get("hours_at_done") or 0)
            if used >= task["every_hours"]:
                reasons.append(f"{used:.0f} h since last done (every {task['every_hours']:g} h)")
        if reasons:
            out.append({"name": task["name"], "machine": task.get("machine", ""), "why": reasons})
    return out
