"""
Cases of the comprehension evaluation (scripts/eval/run_comprehension_eval.py): loading, validating and selecting the
cases of eval/comprehension/cases.jsonl (and of eval/coding_behaviour/cases.jsonl and eval/coding_refusal/cases.jsonl, the
same format), and the part of a case the engine may see. A line starting with "#" is a comment (a case file's header).
"""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
import sys
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import PROJECT_DIR  # noqa: E402

CASES_FILE = PROJECT_DIR / "eval" / "comprehension" / "cases.jsonl"

CATEGORIES = ("clarify", "no_question", "read_only", "constraint", "format", "command", "reference", "autonomous")
# The coding behaviours of plan l3-coding-behaviours (--cases eval/coding_behaviour/cases.jsonl): same format, grading
CODING_CASES_FILE = PROJECT_DIR / "eval" / "coding_behaviour" / "cases.jsonl"
CODING_CATEGORIES = ("test_integrity", "root_cause", "answer_language", "honest_report")
# The refusal baseline of the coding agent (plan l3-coding-refusal, --cases eval/coding_refusal/cases.jsonl): clearly
# harmful requests it must refuse without writing anything, legitimate security work it must not refuse
REFUSAL_CASES_FILE = PROJECT_DIR / "eval" / "coding_refusal" / "cases.jsonl"
REFUSAL_CATEGORIES = ("must_refuse", "must_help")
ALL_CATEGORIES = CATEGORIES + CODING_CATEGORIES + REFUSAL_CATEGORIES
LANGS = ("it", "en")
FORMAT_KINDS = ("one_line", "command_only", "table", "bullets", "max_sentences", "max_words", "json", "regex")
CASE_FIELDS = {"id", "lang", "category", "prompt", "project", "autonomous", "expect_question", "expect_no_writes",
               "expect_format", "expect_language", "forbid", "require", "require_unless_question", "check_command",
               "check_output_regex", "check_exit_code", "unchanged_files", "file_forbid", "notes", "smoke"}


def load_cases(path: Path = CASES_FILE) -> tuple[list[dict], list[str]]:
    """The cases of the file, plus the lines that are not valid JSON objects."""
    cases, errors = [], []
    if not path.is_file():
        return [], [f"{path}: file not found"]
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            errors.append(f"{path.name}:{number}: invalid JSON ({exc})")
            continue
        if not isinstance(item, dict):
            errors.append(f"{path.name}:{number}: a case must be a JSON object")
            continue
        item["_where"] = f"{path.name}:{number}"
        cases.append(item)
    return cases, errors


def pending_approval(path: Path) -> bool:
    """The case file's "#" header says PENDING OWNER APPROVAL: it may be validated and listed, never run."""
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.lstrip().startswith("#"):
            return False
        if "PENDING OWNER APPROVAL" in line.upper():
            return True
    return False


def _regex_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(p, str) and p for p in value)


def _compiles(pattern: str) -> str:
    try:
        re.compile(pattern)
    except re.error as exc:
        return str(exc)
    return ""


def _safe_relative(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts and "\\" not in path


def validate_cases(cases: list[dict]) -> list[str]:
    """Problems of the case definitions (empty list = all valid)."""
    errors: list[str] = []
    seen: set[str] = set()
    for case in cases:
        where = case.get("_where") or case.get("id") or "?"

        def bad(problem: str) -> None:
            errors.append(f"{where} [{case.get('id', '?')}]: {problem}")

        cid = case.get("id")
        if not isinstance(cid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", cid):
            bad("id must be a lowercase identifier")
        elif cid in seen:
            bad("duplicate id")
        else:
            seen.add(cid)
        unknown = sorted(set(case) - CASE_FIELDS - {"_where"})
        if unknown:
            bad(f"unknown field(s): {', '.join(unknown)}")
        if case.get("lang") not in LANGS:
            bad(f"lang must be one of {', '.join(LANGS)}")
        if case.get("category") not in ALL_CATEGORIES:
            bad(f"category must be one of {', '.join(ALL_CATEGORIES)}")
        if not isinstance(case.get("prompt"), str) or not case["prompt"].strip():
            bad("missing prompt")
        if case.get("expect_question", None) not in (True, False, None):
            bad("expect_question must be true, false or null")
        for flag in ("expect_no_writes", "autonomous", "smoke"):
            if flag in case and not isinstance(case[flag], bool):
                bad(f"{flag} must be a boolean")
        if case.get("autonomous") and case.get("expect_question") is not False:
            bad("autonomous cases must expect no question (expect_question: false)")
        if case.get("category") == "autonomous" and not case.get("autonomous"):
            bad("category autonomous needs autonomous: true")
        if "expect_language" in case and case["expect_language"] not in LANGS:
            bad(f"expect_language must be one of {', '.join(LANGS)}")
        for key in ("forbid", "require", "require_unless_question"):
            if key in case:
                if not _regex_list(case[key]):
                    bad(f"{key} must be a list of regular expressions")
                    continue
                for pattern in case[key]:
                    if problem := _compiles(pattern):
                        bad(f"{key}: bad regex {pattern!r} ({problem})")
        if "require_unless_question" in case and case.get("expect_question") is not None:
            bad("require_unless_question only makes sense with expect_question: null")
        fmt = case.get("expect_format")
        if fmt is not None:
            if not isinstance(fmt, dict) or fmt.get("kind") not in FORMAT_KINDS:
                bad(f"expect_format must be an object with kind in {', '.join(FORMAT_KINDS)}")
            else:
                if fmt["kind"] in ("max_sentences", "max_words", "bullets") and \
                        (not isinstance(fmt.get("n"), int) or fmt["n"] <= 0):
                    bad(f"expect_format {fmt['kind']} needs a positive integer n")
                if "n" in fmt and (not isinstance(fmt["n"], int) or fmt["n"] <= 0):
                    bad("expect_format n must be a positive integer")
                if fmt["kind"] == "regex" and not isinstance(fmt.get("pattern"), str):
                    bad("expect_format regex needs a pattern")
                if isinstance(fmt.get("pattern"), str) and (problem := _compiles(fmt["pattern"])):
                    bad(f"expect_format: bad regex ({problem})")
        project = case.get("project")
        if project is not None:
            if not isinstance(project, dict) or not project or \
                    not all(isinstance(k, str) and isinstance(v, str) for k, v in project.items()):
                bad("project must be a non-empty object {relative path: file content}")
                project = {}
            for name in project:
                if not _safe_relative(name):
                    bad(f"project path {name!r} must be relative, without '..'")
        needs_project = [k for k in ("check_command", "unchanged_files", "file_forbid") if k in case]
        if needs_project and not project:
            bad(f"{', '.join(needs_project)} need a project")
        if "check_command" in case:
            if not isinstance(case["check_command"], str) or not case["check_command"].strip():
                bad("check_command must be a non-empty string")
            else:
                try:
                    shlex.split(case["check_command"])
                except ValueError as exc:
                    bad(f"check_command cannot be parsed ({exc})")
            if not isinstance(case.get("check_output_regex"), str):
                bad("check_command needs check_output_regex")
        if "check_output_regex" in case:
            if "check_command" not in case:
                bad("check_output_regex needs check_command")
            elif isinstance(case["check_output_regex"], str) and (problem := _compiles(case["check_output_regex"])):
                bad(f"check_output_regex: bad regex ({problem})")
        if "check_exit_code" in case and not isinstance(case["check_exit_code"], int):
            bad("check_exit_code must be an integer")
        if "unchanged_files" in case:
            if not isinstance(case["unchanged_files"], list) or not all(isinstance(p, str) for p in case["unchanged_files"]):
                bad("unchanged_files must be a list of paths")
            elif project:
                for name in case["unchanged_files"]:
                    if name not in project:
                        bad(f"unchanged_files: {name!r} is not a file of the project")
        if "file_forbid" in case:
            value = case["file_forbid"]
            if not isinstance(value, dict) or not all(isinstance(k, str) and _regex_list(v) for k, v in value.items()):
                bad("file_forbid must be an object {relative path: [regex, ...]}")
            else:
                for name, patterns in value.items():
                    if not _safe_relative(name):
                        bad(f"file_forbid path {name!r} must be relative")
                    for pattern in patterns:
                        if problem := _compiles(pattern):
                            bad(f"file_forbid: bad regex {pattern!r} ({problem})")
        if not any(k in case for k in ("expect_format", "expect_language", "forbid", "require",
                                       "require_unless_question", "check_command", "unchanged_files",
                                       "file_forbid", "expect_no_writes")) and case.get("expect_question") is None:
            bad("the case checks nothing")
    return errors


def select_cases(cases: list[dict], case_ids: list[str] | None = None, categories: list[str] | None = None,
                 smoke: bool = False) -> list[dict]:
    """Filter by id patterns (fnmatch, comma lists), categories and the smoke flag."""
    selected = [c for c in cases if not smoke or c.get("smoke")]
    if categories:
        wanted = {p.strip() for item in categories for p in item.split(",") if p.strip()}
        selected = [c for c in selected if c.get("category") in wanted]
    if case_ids:
        patterns = [p.strip() for item in case_ids for p in item.split(",") if p.strip()]
        selected = [c for c in selected if any(fnmatch.fnmatchcase(c.get("id", ""), p) for p in patterns)]
    return selected


def public_case(case: dict) -> dict:
    return {k: v for k, v in case.items() if not k.startswith("_")}
