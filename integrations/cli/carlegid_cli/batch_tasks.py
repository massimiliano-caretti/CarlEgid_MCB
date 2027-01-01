"""
The tasks of `carlegid batch` (carlegid_cli/batch.py): a file of prompts and / or issue numbers.

  tasks.txt     one prompt per line; empty lines and lines starting with # are skipped
  tasks.jsonl   one JSON value per line: a string (the prompt) or {"prompt": ..., "title": ...} or {"issue": 12}
  tasks.json    a JSON list of the same values (or {"tasks": [...]})
  tasks.yaml    a YAML list of the same values (or {"tasks": [...]}); needs PyYAML (CarlEgid's environment has it)
  -             the same formats read from stdin (one prompt per line unless it starts with [ or {)
  --issue 12 --issue 14,15    issues of the repository, read by the engine through the forge integration

ValueError names the line or entry that is wrong; nothing runs before every task was read.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

MAX_TASKS = 200
MAX_PROMPT_CHARS = 20_000
SLUG = re.compile(r"[^a-z0-9]+")


@dataclass
class Task:
    prompt: str = ""
    title: str = ""
    issue: int | None = None


def slug(text: str, size: int = 28) -> str:
    """a-z, 0-9 and single dashes (a branch name's part); "task" when nothing is left."""
    return SLUG.sub("-", str(text).lower()).strip("-")[:size].strip("-") or "task"


def title_of(prompt: str) -> str:
    first = next((line.strip() for line in prompt.splitlines() if line.strip()), "")
    return first[:80] + ("…" if len(first) > 80 else "")


def _task(value: Any, where: str) -> Task:
    if isinstance(value, str):
        value = {"prompt": value}
    if not isinstance(value, dict):
        raise ValueError(f"{where}: a task is a prompt (text) or an object with prompt / issue")
    issue, prompt = value.get("issue"), str(value.get("prompt") or "").strip()
    if issue is not None:
        if isinstance(issue, bool) or not str(issue).lstrip("#").isdigit() or int(str(issue).lstrip("#")) < 1:
            raise ValueError(f"{where}: issue must be a number, not {issue!r}")
        return Task(prompt=prompt, title=str(value.get("title") or "").strip(), issue=int(str(issue).lstrip("#")))
    if not prompt:
        raise ValueError(f"{where}: empty prompt")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"{where}: a prompt holds at most {MAX_PROMPT_CHARS} characters")
    return Task(prompt=prompt, title=str(value.get("title") or "").strip() or title_of(prompt))


def _listed(data: Any, name: str) -> list[Task]:
    if isinstance(data, dict) and "tasks" in data:
        data = data["tasks"]
    if not isinstance(data, list):
        raise ValueError(f"{name}: expected a list of tasks")
    return [_task(value, f"{name} entry {index}") for index, value in enumerate(data, 1)]


def parse(text: str, name: str) -> list[Task]:
    """The tasks of one file's text; the format from the name's suffix (or the first character for stdin)."""
    suffix = Path(name).suffix.lower()
    stripped = text.lstrip()
    if suffix in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError as exc:
            raise ValueError(f"{name}: YAML needs PyYAML; write the tasks as JSONL or one per line") from exc
        try:
            return _listed(yaml.safe_load(text), name)
        except yaml.YAMLError as exc:
            raise ValueError(f"{name}: not valid YAML ({exc})") from exc
    if suffix == ".json" or (suffix not in (".jsonl", ".txt") and stripped.startswith("[")):
        try:
            return _listed(json.loads(text), name)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{name}: not valid JSON ({exc})") from exc
    jsonl = suffix == ".jsonl" or (suffix != ".txt" and stripped.startswith("{"))
    tasks = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or (not jsonl and line.startswith("#")):
            continue
        if jsonl:
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{name} line {number}: not valid JSON ({exc.msg})") from exc
        else:
            value = line
        tasks.append(_task(value, f"{name} line {number}"))
    return tasks


def issue_numbers(values: list[str] | None) -> list[int]:
    numbers = []
    for value in values or []:
        for part in re.split(r"[,\s]+", str(value).strip()):
            if not part:
                continue
            if not part.lstrip("#").isdigit() or int(part.lstrip("#")) < 1:
                raise ValueError(f"--issue: not an issue number: {part}")
            numbers.append(int(part.lstrip("#")))
    return list(dict.fromkeys(numbers))


def load(file: str | None, issues: list[str] | None, stdin: TextIO) -> list[Task]:
    """Every task of the command line, file first, then the issues (ValueError when none or too many)."""
    tasks: list[Task] = []
    if file:
        if file == "-":
            tasks += parse(stdin.read(), "stdin")
        else:
            path = Path(file).expanduser()
            try:
                tasks += parse(path.read_text(encoding="utf-8"), path.name)
            except OSError as exc:
                raise ValueError(f"tasks file not read: {exc}") from exc
    known = {task.issue for task in tasks if task.issue}
    tasks += [Task(issue=number) for number in issue_numbers(issues) if number not in known]
    if not tasks:
        raise ValueError("no tasks: give a file of prompts (one per line, JSONL or YAML) and / or --issue N")
    if len(tasks) > MAX_TASKS:
        raise ValueError(f"at most {MAX_TASKS} tasks in one batch ({len(tasks)} given)")
    return tasks
