"""
The test cases of a skill: the folders evals/<case>/ (read, validated strictly, written) and the older evals/evals.json
(read only). A case is a dict:

    {"name", "prompt", "settings": {tags, max_turns, timeout_seconds, allowed_tools}, "expected_outcome",
     "graders": [{"id", "type", "statement", "weight", ...the type's keys}], "files": [relative paths],
     "source": "folder" | "legacy", "errors": [...], "warnings": [...]}

A grader's "id" is the name of its own file; "file" is only the output it reads (contains, regex, json_field).
A case with errors is listed (so the owner sees why) but never run. The grader types CarlEgid checks itself are
DETERMINISTIC; `llm` and the other tools' types (tool_used, tool_order, baseline, or a check missing its key) are
graded by the model from the outputs.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import yaml

EVALS = "evals"
LEGACY_FILE = "evals.json"
SCHEMA_VERSION = "1.1"
NAME = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
RESERVED = {"results", "mocks", "node_modules", "files", "true", "false", "null"}
PROMPT_KEYS = {"tags": list, "max_turns": int, "timeout_seconds": int, "allowed_tools": list}
CASE_KEYS = {"schema_version", "name", "expected_outcome", "context"}
DEFAULT_SETTINGS = {"tags": [], "max_turns": 20, "timeout_seconds": 600,
                    "allowed_tools": ["Read", "Glob", "Grep", "Skill", "Write", "Edit", "Bash"]}
MODEL_TYPE = "llm"
CHECK_KEYS = {"file_exists": {"path"}, "contains": {"text"}, "regex": {"pattern"}, "json_field": {"file", "field"},
              "script": {"script"}}
OPTIONAL_KEYS = {"contains": {"file", "ignore_case"}, "regex": {"file"}, "json_field": {"equals"},
                 "script": {"timeout_seconds"}, "file_exists": set()}
COMMON_KEYS = {"type", "focus", "weight"}
OTHER_TYPES = {"tool_used", "tool_order", "baseline"}     # written for another tool: graded by the model
MAX_PROMPT_CHARS = 20_000
MAX_STATEMENT_CHARS = 2_000
MAX_GRADERS = 30
MAX_CASES = 100
MAX_FILES = 50
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PATTERN = 300
FRONTMATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


class CaseError(ValueError):
    """A case that cannot be written (the message names the field)."""


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _front(text: str) -> tuple[dict | None, str, str]:
    """(frontmatter mapping or None, body, error)."""
    match = FRONTMATTER.match(text or "")
    if not match:
        return None, (text or "").strip(), ""
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        return None, text[match.end():].strip(), f"unreadable settings block: {str(exc).splitlines()[0]}"
    if not isinstance(data, dict):
        return None, text[match.end():].strip(), "the settings block is not a mapping"
    return data, text[match.end():].strip(), ""


def prompt_settings(data: dict) -> tuple[dict, list[str]]:
    """The prompt.md settings with their errors (an unknown key fails the case, as in the other tools)."""
    errors, settings = [], {}
    for key, value in data.items():
        kind = PROMPT_KEYS.get(key)
        if kind is None:
            errors.append(f"prompt.md: unknown setting {key!r}")
        elif kind is int and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
            errors.append(f"prompt.md: {key} is a positive whole number")
        elif kind is list and (not isinstance(value, list) or not all(isinstance(item, str) for item in value)):
            errors.append(f"prompt.md: {key} is a list of names")
        else:
            settings[key] = value
    return settings, errors


def grader_problem(spec: dict) -> tuple[str, str]:
    """(error, warning) of one grader's block: an error fails the case; a warning means the model grades it."""
    kind = str(spec.get("type") or "")
    if not kind:
        return "no type", ""
    weight = spec.get("weight", 1)
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight < 0:
        return "weight is a number >= 0", ""
    if kind == MODEL_TYPE or kind in OTHER_TYPES:
        return "", (f"type {kind}: written for another tool, graded by the model" if kind in OTHER_TYPES else "")
    if kind not in CHECK_KEYS:
        return f"unknown type {kind!r}", ""
    unknown = set(spec) - COMMON_KEYS - CHECK_KEYS[kind] - OPTIONAL_KEYS[kind] - {"statement", "file"}
    if unknown:
        return f"type {kind}: unknown key {sorted(unknown)[0]!r}", ""
    missing = CHECK_KEYS[kind] - set(spec)
    if missing:
        return "", f"type {kind} without {sorted(missing)[0]}: graded by the model"
    for key in ("path", "file", "script"):
        value = spec.get(key)
        if value is not None and (not isinstance(value, str) or not _relative(value)):
            return f"type {kind}: {key} is a relative path inside the folder", ""
    if kind == "regex":
        pattern = spec.get("pattern")
        if not isinstance(pattern, str) or not 0 < len(pattern) <= MAX_PATTERN:
            return f"regex: a pattern of 1 to {MAX_PATTERN} characters", ""
        try:
            re.compile(pattern)
        except re.error as exc:
            return f"regex: {exc}", ""
    if kind == "contains" and (not isinstance(spec.get("text"), str) or not spec["text"]):
        return "contains: text is the words to find", ""
    if kind == "json_field" and not isinstance(spec.get("field"), str):
        return "json_field: field is a dotted path such as totals.revenue", ""
    return "", ""


def deterministic(grader: dict) -> bool:
    """The grader is checked by CarlEgid itself (no model)."""
    return grader.get("type") in CHECK_KEYS and not grader.get("warning")


def _relative(path: str) -> bool:
    parts = Path(path).parts
    return bool(path) and not Path(path).is_absolute() and ".." not in parts and "\\" not in path


def _graders(folder: Path) -> tuple[list[dict], list[str], list[str]]:
    graders, errors, warnings = [], [], []
    directory = folder / "graders"
    for path in sorted(directory.glob("*.md")) if directory.is_dir() else []:
        try:
            data, body, problem = _front(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            errors.append(f"graders/{path.name}: {exc}")
            continue
        if problem:
            errors.append(f"graders/{path.name}: {problem}")
            continue
        if data is None:
            warnings.append(f"graders/{path.name}: no settings block, ignored")
            continue
        error, warning = grader_problem(data)
        if error:
            errors.append(f"graders/{path.name}: {error}")
            continue
        if not body:
            errors.append(f"graders/{path.name}: no statement")
            continue
        grader = {key: value for key, value in data.items() if key != "statement"}
        grader.update(id=path.name, statement=body[:MAX_STATEMENT_CHARS], weight=data.get("weight", 1),
                      warning=warning)
        if warning:
            warnings.append(f"graders/{path.name}: {warning}")
        graders.append(grader)
    if not graders:
        errors.append("no grader: write at least one statement in graders/")
    return graders[:MAX_GRADERS], errors, warnings


def case_files(folder: Path) -> list[str]:
    """The input files of a case (relative to its files/ folder; links and hidden entries left out)."""
    root = folder / "files"
    if not root.is_dir() or root.is_symlink():
        return []
    found = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts) or path.is_symlink() or not path.is_file():
            continue
        found.append(relative.as_posix())
        if len(found) >= MAX_FILES:
            break
    return found


def read_case(folder: Path) -> dict[str, Any]:
    """One case folder, with its errors and warnings (never raises for a bad case)."""
    errors: list[str] = []
    warnings: list[str] = []
    case: dict[str, Any] = {"name": folder.name, "prompt": "", "settings": {}, "expected_outcome": "", "graders": [],
                            "files": [], "source": "folder", "folder": str(folder), "scaffold_script": ""}
    if not NAME.match(folder.name) or folder.name in RESERVED:
        errors.append("the folder name: lowercase letters, digits and hyphens, starting with a letter, not reserved")
    prompt_path = folder / "prompt.md"
    if not prompt_path.is_file():
        errors.append("no prompt.md")
    else:
        data, body, problem = _front(prompt_path.read_text(encoding="utf-8", errors="replace"))
        if problem:
            errors.append(f"prompt.md: {problem}")
        settings, found = prompt_settings(data or {})
        errors += found
        case.update(prompt=body[:MAX_PROMPT_CHARS], settings=settings)
        if not body:
            errors.append("prompt.md: the prompt is empty")
    yaml_path = folder / "case.yaml"
    if not yaml_path.is_file():
        errors.append("no case.yaml")
    else:
        try:
            meta = yaml.safe_load(yaml_path.read_text(encoding="utf-8", errors="replace")) or {}
        except yaml.YAMLError as exc:
            meta = {}
            errors.append(f"case.yaml: {str(exc).splitlines()[0]}")
        if not isinstance(meta, dict):
            meta = {}
            errors.append("case.yaml is not a mapping")
        if meta and not isinstance(meta.get("schema_version"), str):
            errors.append('case.yaml: schema_version is a quoted text such as "1.1"')
        if meta and meta.get("name") != folder.name:
            errors.append("case.yaml: name differs from the folder's name")
        outcome = meta.get("expected_outcome", "")
        if not isinstance(outcome, str):
            errors.append("case.yaml: expected_outcome is a text")
            outcome = ""
        extra = sorted(set(meta) - CASE_KEYS)
        if extra:
            warnings.append(f"case.yaml: keys not read here: {', '.join(map(str, extra))}")
        context = meta.get("context") if isinstance(meta.get("context"), dict) else {}
        case.update(expected_outcome=outcome.strip(), scaffold_script=str(context.get("scaffold_script") or ""))
    graders, grader_errors, grader_warnings = _graders(folder)
    case.update(graders=graders, files=case_files(folder))
    case["errors"], case["warnings"] = errors + grader_errors, warnings + grader_warnings
    return case


# --------------------------------------------------------------------------- #
# The older evals.json (read, never rewritten)
# --------------------------------------------------------------------------- #

def slug(text: Any) -> str:
    """The case-name slug of a text: lowercase, its first 8 words, other characters as one hyphen, 48 at most."""
    words = " ".join(str(text if text is not None else "").lower().split()[:8])
    return re.sub(r"[^a-z0-9]+", "-", words)[:48].strip("-")


def legacy_cases(skill_folder: Path, skill_name: str) -> tuple[list[dict], list[str]]:
    """The entries of evals/evals.json as cases (named by the slug rules), and the file's errors."""
    path = skill_folder / EVALS / LEGACY_FILE
    if not path.is_file():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [], [f"{EVALS}/{LEGACY_FILE}: {exc}"]
    if not isinstance(data, dict) or not isinstance(data.get("evals"), list):
        return [], [f"{EVALS}/{LEGACY_FILE}: no evals list"]
    prefix = slug(data.get("skill_name")) or slug(skill_name) or "eval"
    seen: dict[str, int] = {}
    cases = []
    for position, entry in enumerate(data["evals"][:MAX_CASES], 1):
        entry = entry if isinstance(entry, dict) else {}
        label = slug(entry.get("eval_name") if "eval_name" in entry else entry.get("name")) or slug(entry.get("id")) \
            or f"{position:03d}"
        name = f"{prefix}-{label}"
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            name = f"{name}-{seen[name]}"
        expectations = entry.get("expectations", entry.get("assertions")) or []
        graders = [{"id": f"{index:02d}", "type": MODEL_TYPE, "statement": str(text)[:MAX_STATEMENT_CHARS],
                    "weight": 1, "warning": ""} for index, text in enumerate(expectations, 1) if str(text).strip()]
        files = [str(item) for item in entry.get("files") or [] if isinstance(item, str) and _relative(item)]
        errors = [] if str(entry.get("prompt") or "").strip() else ["no prompt"]
        if not graders:
            outcome = str(entry.get("expected_output") or "").strip()
            statement = (f"The result matches this description: {outcome}" if outcome
                         else "The response completes the task the prompt asks for.")
            graders = [{"id": "01", "type": MODEL_TYPE, "statement": statement, "weight": 1, "warning": ""}]
        cases.append({"name": name, "prompt": str(entry.get("prompt") or "")[:MAX_PROMPT_CHARS], "settings": {},
                      "expected_outcome": str(entry.get("expected_output") or "").strip(), "graders": graders,
                      "files": files, "source": "legacy", "folder": "", "scaffold_script": "", "errors": errors,
                      "warnings": []})
    return cases, []


def load_cases(skill_folder: Path, skill_name: str) -> dict[str, Any]:
    """Every case folder plus every legacy entry whose name is not already a folder: {"cases", "errors"}."""
    root = skill_folder / EVALS
    folders = sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink() and p.name != "files"
                     and not p.name.startswith(".") and p.name not in RESERVED) if root.is_dir() else []
    cases = [read_case(folder) for folder in folders[:MAX_CASES]]
    names = {case["name"] for case in cases}
    legacy, errors = legacy_cases(skill_folder, skill_name)
    cases += [case for case in legacy if case["name"] not in names]
    return {"cases": cases, "errors": errors}


def legacy_file_path(skill_folder: Path, relative: str) -> Path | None:
    """A legacy entry's file (relative to the skill root), never outside the skill folder."""
    path = (skill_folder / relative).resolve()
    return path if path.is_file() and path.is_relative_to(skill_folder.resolve()) else None


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def _dump_block(data: dict) -> str:
    """A YAML block, one top-level key per line (lists inline: `tags: [a, b]`)."""
    lines = []
    for key, value in data.items():
        if isinstance(value, list):
            flow = yaml.safe_dump(value, allow_unicode=True, default_flow_style=True, width=1_000_000).strip()
            lines.append(f"{key}: {flow}")
        else:
            lines.append(yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=False,
                                        width=1_000_000).strip())
    return "\n".join(lines)


def grader_file_text(grader: dict) -> str:
    """One grader file: its block (type, focus, weight, the check's keys), then the statement."""
    kind = str(grader.get("type") or MODEL_TYPE)
    block: dict[str, Any] = {"type": kind}
    if kind == MODEL_TYPE:
        block["focus"] = grader.get("focus") or "trace"
    block["weight"] = grader.get("weight", 1)
    for key in sorted(CHECK_KEYS.get(kind, set()) | OPTIONAL_KEYS.get(kind, set())):
        if grader.get(key) not in (None, ""):
            block[key] = grader[key]
    return f"---\n{_dump_block(block)}\n---\n\n{str(grader.get('statement') or '').strip()}\n"


def grader_file_name(index: int, statement: str) -> str:
    words = slug(statement)[:40].strip("-") or "check"
    return f"{index:02d}-{words}.md"


def case_yaml_text(case: dict, folder: Path) -> str:
    """case.yaml: the version quoted, the name, the expected outcome as an indented block (nothing to escape); the
    context block of an earlier file (a scaffold script written for the other tool) kept."""
    lines = [f'schema_version: "{SCHEMA_VERSION}"', f"name: {case['name']}"]
    if case["expected_outcome"]:
        lines.append("expected_outcome: |")
        lines += [f"  {line}".rstrip() for line in case["expected_outcome"].splitlines()]
    try:
        old = yaml.safe_load((folder / "case.yaml").read_text(encoding="utf-8")) if (folder / "case.yaml").is_file() \
            else {}
    except (OSError, yaml.YAMLError):
        old = {}
    if isinstance(old, dict) and isinstance(old.get("context"), dict):
        lines.append(_dump_block({"context": old["context"]}))
    return "\n".join(lines) + "\n"


def validate_new(case: dict) -> dict:
    """A case as the page sends it, checked before anything is written; CaseError names the first problem."""
    name = str(case.get("name") or "").strip()
    if not NAME.match(name) or name in RESERVED:
        raise CaseError("name: lowercase letters, digits and hyphens, starting with a letter (not a reserved name)")
    prompt = str(case.get("prompt") or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_CHARS:
        raise CaseError(f"prompt: 1 to {MAX_PROMPT_CHARS} characters")
    if prompt.startswith("---"):
        raise CaseError("prompt: it cannot start with a --- line (that is the settings block)")
    settings, errors = prompt_settings({**DEFAULT_SETTINGS, **(case.get("settings") or {})})
    if errors:
        raise CaseError(errors[0])
    graders = list(case.get("graders") or [])
    if not graders or len(graders) > MAX_GRADERS:
        raise CaseError(f"graders: 1 to {MAX_GRADERS} statements")
    clean = []
    for grader in graders:
        grader = {key: value for key, value in dict(grader).items() if value not in (None, "")}
        statement = str(grader.get("statement") or "").strip()
        if not statement or len(statement) > MAX_STATEMENT_CHARS:
            raise CaseError(f"grader: a statement of 1 to {MAX_STATEMENT_CHARS} characters")
        spec = {key: value for key, value in grader.items() if key not in ("statement", "id", "warning")}
        spec.setdefault("type", MODEL_TYPE)
        error, warning = grader_problem(spec)
        if error or warning:
            raise CaseError(f"grader {statement[:40]!r}: {error or warning}")
        clean.append({**spec, "statement": statement})
    files = []
    for item in case.get("files") or []:
        relative = str(item.get("name") or "").strip()
        if not _relative(relative) or any(part.startswith(".") for part in Path(relative).parts):
            raise CaseError(f"file {relative!r}: a relative name inside files/")
        text = str(item.get("text") or "")
        if len(text.encode("utf-8")) > MAX_FILE_BYTES:
            raise CaseError(f"file {relative}: larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        files.append((relative, text))
    return {"name": name, "prompt": prompt, "settings": settings,
            "expected_outcome": str(case.get("expected_outcome") or "").strip(), "graders": clean, "files": files}


def write_case(skill_folder: Path, case: dict, skill_name: str) -> dict:
    """Writes (or rewrites) evals/<name>/: prompt.md, case.yaml, the graders (the ones it had before replaced) and
    the text input files sent; other input files stay. Returns the case read back."""
    case = validate_new(case)
    folder = skill_folder / EVALS / case["name"]
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise CaseError("the case's folder is not a plain folder")
    settings = {**case["settings"], "tags": case["settings"].get("tags") or [skill_name]}
    graders_dir = folder / "graders"
    graders_dir.mkdir(parents=True, exist_ok=True)
    (folder / "prompt.md").write_text(f"---\n{_dump_block(settings)}\n---\n\n{case['prompt']}\n", encoding="utf-8")
    (folder / "case.yaml").write_text(case_yaml_text(case, folder), encoding="utf-8")
    for path in graders_dir.glob("*.md"):                       # the graders the page showed: replaced as a whole
        if _front(path.read_text(encoding="utf-8", errors="replace"))[0] is not None:
            path.unlink()
    for index, grader in enumerate(case["graders"], 1):
        (graders_dir / grader_file_name(index, grader["statement"])).write_text(grader_file_text(grader),
                                                                                  encoding="utf-8")
    for relative, text in case["files"]:
        target = folder / "files" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            raise CaseError(f"file {relative}: a link")
        target.write_text(text, encoding="utf-8")
    return read_case(folder)


def remove_case(skill_folder: Path, name: str) -> bool:
    """Removes the case folder evals/<name>/ (the owner confirmed it). False when there is none."""
    if not NAME.match(name or "") or name in RESERVED:
        return False
    folder = skill_folder / EVALS / name
    if folder.is_symlink() or not folder.is_dir():
        return False
    shutil.rmtree(folder)
    return True


def runnable(cases: list[dict], names: list[str] | None = None) -> list[dict]:
    """The cases to run: the ones named (all when none), without errors."""
    wanted = set(names or [])
    return [case for case in cases if not case["errors"] and (not wanted or case["name"] in wanted)]
