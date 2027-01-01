"""
The live checks (#/live-checks, interface/js/components/live_checks_page.js; routes in
engine/api/routes/system/live_checks.py): the features that are built and tested but still wait for a person to try
them once in the real browser or with real models. The owner walks the list and marks each row; the developer reads
the answers from the export and fixes what failed.

  config/live_checks.yaml        the items (versioned, never personal data): id (the TODO id), area, route, needs,
                                 title / steps / expected in English and Italian; the areas and the needs
  <data>/live_checks/answers.json   the owner's answers: {item id: {state, note, at, version}}, written atomically

  catalog()                      the items, read again only when the file changes
  read_answers(data_dir)         the answers ({} before the first one)
  save_answer(data_dir, ...)     one answer set (state works | fails | skip, a note) or cleared (state "")
  needs_state(...)               which needs are not available right now and why (the page greys those rows)
  export_markdown / export_json  the answers for the developer: failures first, each with its note, time and version
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from engine.core.atomic_write import atomic_write
from engine.core.i18n import mark

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CATALOG_FILE = ROOT / "config" / "live_checks.yaml"
FOLDER = "live_checks"
ANSWERS_FILE = "answers.json"
STATES = ("works", "fails", "skip")
NOTE_MAX = 2000
STATE_TITLES = {"fails": "Does not work", "works": "Works", "skip": "Skipped", "": "To do"}

_lock = threading.Lock()
_cached: tuple[float, dict] | None = None


# ------------------------------------------------------------------------------------------------- the items

def catalog(path: Path = CATALOG_FILE) -> dict:
    """The parsed config/live_checks.yaml ({version, areas, needs, items}), read again when its time changes."""
    global _cached
    from engine.core.yaml_fast import safe_load

    stamp = path.stat().st_mtime
    if path == CATALOG_FILE and _cached is not None and _cached[0] == stamp:
        return _cached[1]
    data = safe_load(path.read_text(encoding="utf-8")) or {}
    data.setdefault("areas", [])
    data.setdefault("needs", {})
    data.setdefault("items", [])
    if path == CATALOG_FILE:
        _cached = (stamp, data)
    return data


def item_ids(data: dict) -> set[str]:
    return {item["id"] for item in data["items"]}


# ------------------------------------------------------------------------------------------------- the answers

def answers_path(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER / ANSWERS_FILE


def read_answers(data_dir: Path) -> dict[str, dict]:
    """The answers kept, {} before the first. An unreadable file is kept aside (renamed, never deleted) and named
    in the log, so a broken file never loses the answers by being written over."""
    path = answers_path(data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        aside = path.with_name(f"{path.name}.unreadable-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}")
        try:
            path.rename(aside)
        except OSError:
            pass
        logger.warning("live checks: %s could not be read (%s); kept as %s", path, exc, aside.name)
        return {}
    answers = data.get("answers") if isinstance(data, dict) else None
    return {key: value for key, value in (answers or {}).items() if isinstance(value, dict)}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save_answer(data_dir: Path, item_id: str, state: str, note: str, version: str) -> dict:
    """Sets (or with state "" and no note, clears) the answer of one item; the file is replaced atomically.
    Returns the answer as stored ({"id", "state": ""} when cleared)."""
    if state not in (*STATES, ""):
        raise ValueError(state)
    note = note.strip()[:NOTE_MAX]
    path = answers_path(data_dir)
    with _lock:
        answers = read_answers(data_dir)
        if not state and not note:
            answers.pop(item_id, None)
            answer = {"state": ""}
        else:
            answer = {"state": state, "note": note, "at": _now(), "version": version}
            answers[item_id] = answer
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps({"format": 1, "answers": answers}, ensure_ascii=False, indent=1, sort_keys=True))
    return {"id": item_id, **answer}


# ------------------------------------------------------------------------------------------------- the needs

def needs_state(data: dict, *, probes: dict[str, bool | None], features: set[str], gpu: bool, container: bool) -> dict:
    """For every need: {available, reason, detect}. available False only when a check says so right now; None when
    the engine cannot tell (the page checks the microphone and the camera itself, the others are only shown)."""
    found: dict[str, dict] = {}
    for name, need in data["needs"].items():
        detect = str(need.get("detect") or "")
        available: bool | None = None
        reason = ""
        if detect in ("ollama", "comfyui"):
            answered = probes.get(detect)
            available = answered is True
            missing = mark("Ollama does not answer") if detect == "ollama" else mark("ComfyUI does not answer")
            reason = "" if available else missing
        elif detect.startswith("feature:"):
            available = detect.split(":", 1)[1] in features
            reason = "" if available else mark("This feature is off in this profile")
        elif detect == "gpu":
            available = gpu
            reason = "" if gpu else mark("No NVIDIA GPU found (nvidia-smi is missing)")
        elif detect == "container":
            available = container
            reason = "" if container else mark("Neither Podman nor Docker is installed")
        found[name] = {"available": available, "reason": reason, "detect": detect}
    return found


# ------------------------------------------------------------------------------------------------- the export

def _rows(data: dict, answers: dict[str, dict]) -> list[dict]:
    areas = {area["id"]: area["title"]["en"] for area in data["areas"]}
    rows = []
    for item in data["items"]:
        answer = answers.get(item["id"], {})
        rows.append({"id": item["id"], "area": item["area"], "area_title": areas.get(item["area"], item["area"]),
                     "title": item["title"]["en"], "route": item["route"], "state": answer.get("state", ""),
                     "note": answer.get("note", ""), "at": answer.get("at", ""), "version": answer.get("version", "")})
    return rows


def export_json(data: dict, answers: dict[str, dict], version: str) -> dict:
    rows = _rows(data, answers)
    counts = {state: sum(row["state"] == state for row in rows) for state in (*STATES, "")}
    return {"format": 1, "exported_at": _now(), "carlegid_version": version, "total": len(rows),
            "counts": {"works": counts["works"], "fails": counts["fails"], "skip": counts["skip"], "todo": counts[""]},
            "items": rows}


def export_markdown(data: dict, answers: dict[str, dict], version: str) -> str:
    """The answers as Markdown: the failures first (with their notes), then the working, skipped and open ones."""
    report = export_json(data, answers, version)
    counts = report["counts"]
    lines = [f"# CarlEgid live checks ({version}, exported {report['exported_at']})", "",
             f"{report['total'] - counts['todo']} of {report['total']} checked: {counts['works']} work, "
             f"{counts['fails']} do not work, {counts['skip']} skipped, {counts['todo']} to do.", ""]
    for state in ("fails", "works", "skip", ""):
        rows = [row for row in report["items"] if row["state"] == state]
        if not rows:
            continue
        lines += [f"## {STATE_TITLES[state]} ({len(rows)})", ""]
        for row in rows:
            when = f" ({row['version']}, {row['at']})" if row["at"] else ""
            lines.append(f"- **{row['id']}** {row['title']} [{row['area_title']}; {row['route']}]{when}")
            if row["note"]:
                lines += [f"  > {part}" for part in row["note"].splitlines() or [""]]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
