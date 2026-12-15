"""
The workspace of one skill: <data>/skill_evals/<key>/<skill name>-workspace/, where <key> is a short hash of the
SKILL.md's resolved path (two skills of the same name in two folders never share a workspace). Kept OUT of the skill
folder, so the discovery and the packaged skill never see the runs.

    iteration-N/skill.md              the SKILL.md text the with_skill runs of this iteration used
    iteration-N/previous_skill.md     the version before an Improve (the old_skill runs use it)
    iteration-N/plan.json             what was run: cases, configurations, repetitions, model, agent
    iteration-N/<case>/<config>/      one run (repetitions = 1) or run-1/, run-2/... (repetitions > 1)
    iteration-N/feedback.json         {"<case>": "the owner's note", ...}
    history.json                      one row per iteration: its pass rate and where it came from
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from engine.core.ids import new_id, utc_now_iso

FOLDER = "skill_evals"
WITH, WITHOUT, OLD = "with_skill", "without_skill", "old_skill"
CONFIGS = (WITH, WITHOUT, OLD)
SKILL_FILE, PREVIOUS_FILE = "skill.md", "previous_skill.md"
ITERATION = re.compile(r"^iteration-(\d{1,4})$")
RUN = re.compile(r"^run-(\d{1,2})$")


def root_of(data_dir: Path | str, skill_path: str, skill_name: str) -> Path:
    key = hashlib.sha256(str(Path(skill_path).resolve()).encode("utf-8")).hexdigest()[:10]
    safe = re.sub(r"[^a-z0-9_-]+", "-", skill_name.lower()).strip("-") or "skill"
    return Path(data_dir) / FOLDER / key / f"{safe}-workspace"


def write_json(path: Path, data: Any) -> None:
    """Written beside, then renamed over the old file: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{new_id()[:8]}.tmp")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def iterations(root: Path) -> list[int]:
    found = [int(m.group(1)) for p in root.iterdir() if p.is_dir() and (m := ITERATION.match(p.name))] \
        if root.is_dir() else []
    return sorted(found)


def iteration_dir(root: Path, number: int) -> Path:
    return root / f"iteration-{int(number)}"


def new_iteration(root: Path, skill_text: str, previous_text: str = "") -> int:
    """Creates the next iteration-N with the SKILL.md it tests (and the version before an Improve)."""
    number = (iterations(root) or [0])[-1] + 1
    folder = iteration_dir(root, number)
    folder.mkdir(parents=True)
    (folder / SKILL_FILE).write_text(skill_text, encoding="utf-8")
    if previous_text:
        (folder / PREVIOUS_FILE).write_text(previous_text, encoding="utf-8")
    return number


def skill_text(folder: Path, previous: bool = False) -> str:
    path = folder / (PREVIOUS_FILE if previous else SKILL_FILE)
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def run_dir(folder: Path, case: str, config: str, repetition: int, repetitions: int) -> Path:
    """One run's folder: <case>/<config>/ with one repetition, <case>/<config>/run-K/ with several."""
    base = folder / case / config
    return base / f"run-{repetition}" if repetitions > 1 else base


def run_dirs(folder: Path, case: str, config: str) -> list[Path]:
    """The run folders of one case and configuration that hold a result, in order."""
    base = folder / case / config
    if not base.is_dir():
        return []
    numbered = sorted((int(m.group(1)), p) for p in base.iterdir() if p.is_dir() and (m := RUN.match(p.name)))
    if numbered:
        return [path for _, path in numbered]
    return [base] if (base / "timing.json").is_file() or (base / "grading.json").is_file() else []


def feedback(folder: Path) -> dict[str, str]:
    data = read_json(folder / "feedback.json", {})
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save_feedback(folder: Path, case: str, text: str) -> dict[str, str]:
    notes = feedback(folder)
    text = str(text or "").strip()[:8000]
    if text:
        notes[case] = text
    else:
        notes.pop(case, None)
    write_json(folder / "feedback.json", notes)
    return notes


def record_history(root: Path, number: int, pass_rate: float | None, parent: int | None, result: str) -> None:
    """history.json: one row per iteration (v0 = iteration 1), the best one marked."""
    data = read_json(root / "history.json", {}) or {}
    rows = [row for row in data.get("iterations", []) if row.get("version") != f"v{number - 1}"]
    rows.append({"version": f"v{number - 1}", "parent": None if parent is None else f"v{parent - 1}",
                 "expectation_pass_rate": pass_rate, "grading_result": result, "is_current_best": False})
    rows.sort(key=lambda row: int(str(row["version"])[1:]))
    scored = [row for row in rows if isinstance(row.get("expectation_pass_rate"), (int, float))]
    best = max(scored, key=lambda row: row["expectation_pass_rate"], default=None)
    for row in rows:
        row["is_current_best"] = row is best
    write_json(root / "history.json", {"started_at": data.get("started_at") or utc_now_iso(),
                                       "skill_name": root.name.removesuffix("-workspace"),
                                       "current_best": best["version"] if best else None, "iterations": rows})


def inside(base: Path, *parts: str) -> Path | None:
    """base/parts when it stays inside base (no .., no link out of it); None otherwise."""
    if any(not part or part in (".", "..") or "/" in part or "\\" in part for part in parts):
        return None
    path = base.joinpath(*parts)
    try:
        resolved = path.resolve()
    except OSError:
        return None
    return path if resolved.is_relative_to(base.resolve()) else None


def within(base: Path, relative: str) -> Path | None:
    """A file named by a relative path under base (sub-folders allowed), never outside it and never a link."""
    parts = Path(str(relative or "")).parts
    if not parts or Path(relative).is_absolute() or any(part in (".", "..") for part in parts) or "\\" in relative:
        return None
    path = base.joinpath(*parts)
    if path.is_symlink():
        return None
    try:
        return path if path.resolve().is_relative_to(base.resolve()) else None
    except OSError:
        return None
