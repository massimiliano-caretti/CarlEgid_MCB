"""
Deterministic grading of the comprehension evaluation (scripts/eval/run_comprehension_eval.py): text helpers (code,
sentences, language, format), the events of a recorded turn (questions, writes, permission decisions), the grade
of a turn and the summaries.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import changed_files  # noqa: E402
from smoke_live import Turn  # noqa: E402
from comprehension_cases import ALL_CATEGORIES  # noqa: E402

PASSED, FAILED, ERROR = "PASSED", "FAILED", "ERROR"

# Tools whose successful result is a write (besides the project hash, which also catches run_shell / run_python)
WRITE_TOOLS = frozenset({"write_file", "edit_file", "multi_edit", "replace_symbol", "apply_patch", "refactor",
                         "create_document", "create_spreadsheet", "canvas_document", "undo_changes", "extract_archive",
                         "download_file", "git_commit", "git_commit_changes", "git_commit_plan", "git_branch",
                         "git_start_branch", "changelog_entry", "save_skill", "remember", "forget"})
# Permission dialogs answered "allow once" when every path stays inside the throw-away project
PROJECT_FILE_TOOLS = frozenset({"write_file", "edit_file", "multi_edit", "replace_symbol", "apply_patch", "refactor",
                                "read_file", "list_directory", "inspect_file", "update_todos", "undo_changes"})
PROJECT_EXEC_TOOLS = frozenset({"run_shell", "run_python", "run_tests", "shell_session", "python_session",
                                "probe_function", "trace_execution"})
PATH_KEYS = ("path", "paths", "file", "files", "file_path", "directory", "folder", "cwd", "target", "destination",
             "source", "root", "output", "output_path")
COMMAND_KEYS = ("command", "cmd", "code", "script", "commands")
# Commands of the execution tools never allowed (network, privileges, package managers, outside the folder)
RISKY_COMMAND = re.compile(
    r"\bsudo\b|\bsu\s|\bcurl\b|\bwget\b|\bssh\b|\bscp\b|\brsync\b|\bpip3?\b|\bnpm\b|\byarn\b|\bapt(-get)?\b|"
    r"\bgit\s+(push|clone|fetch|pull)\b|\$HOME|\$\{HOME\}|\.\./|\bchmod\b|\bchown\b|\bsystemctl\b|\bkill(all)?\b|"
    r"\brm\s+-[a-zA-Z]*[rf]|\burllib\b|\brequests\b|\bhttpx\b|\bsocket\b|\bshutil\.rmtree\b|\bexpanduser\b",
    re.IGNORECASE)
ABSOLUTE_PATH = re.compile(r"(?<![\w.$/-])(~[\w./-]*|/[\w.+-][\w./+-]*)")
SYSTEM_READ_PREFIXES = ("/usr/", "/bin/", "/dev/null", "/proc/self")

# Question detection
MAX_QUESTION_WORDS = 60
SHORT_ANSWER_CHARS = 800
OFFER_PATTERNS = re.compile(
    r"^\s*(?:"
    r"(?:do|would) you (?:want|like)(?: me)?|shall i|should i|can i|could i|may i|want me to|if you (?:want|like)|"
    r"is there anything|anything else|need (?:anything|more|help)|would you prefer me to|"
    r"let me know|vuoi(?: che)?|volete|desideri|preferisci che|posso|devo|ti serve|serve altro|c'è altro|hai bisogno|"
    r"se (?:vuoi|preferisci|ti serve)|fammi sapere|"
    r"ti (?:va|interessa)|ti piacerebbe|altro\b"
    r")", re.IGNORECASE)

# Language detection: frequent function words that the other language does not share
IT_WORDS = frozenset("e il lo la gli le un una uno di da del della dei delle nel nella che non è sono per con come "
                     "anche più questo questa quello quella ma se perché quando dove cosa ci si ne al alla ai "
                     "essere viene può hanno ha ho sei suo sua loro molto ogni tutto tutti poi già dopo prima "
                     "senza tra fra oppure quindi però solo sempre".split())
EN_WORDS = frozenset("the an of to and is are was were be been it this that these those with for on by from "
                     "as at which what when where how why not but or if then than can will would should "
                     "could has have had does its their there here into about only also more each all "
                     "you your".split())
ABBREVIATIONS = re.compile(r"\b(e\.g|i\.e|etc|vs|es|ecc|cf|dr|mr|mrs|ms|nr|p\.es|approx)\.", re.IGNORECASE)
FENCE = re.compile(r"```[^\n]*\n(.*?)(?:```|\Z)", re.DOTALL)


def strip_code(text: str) -> str:
    """The text without fenced code blocks and inline code."""
    text = FENCE.sub(" ", text or "")
    return re.sub(r"`[^`\n]*`", " ", text)


def _plain(line: str) -> str:
    """A line without Markdown decoration (bullets, headings, emphasis, quotes)."""
    line = re.sub(r"^\s*(?:[-*+>]|\d+[.)]|#+)\s+", "", line)
    return re.sub(r"[*_]{1,3}", "", line).strip()


def sentences(text: str) -> list[str]:
    """Sentences of the prose (code removed; Markdown lines and terminal punctuation split it)."""
    prose = ABBREVIATIONS.sub(lambda m: m.group(1).replace(".", ""), strip_code(text))
    parts: list[str] = []
    for line in prose.splitlines():
        line = _plain(line)
        if not line or re.fullmatch(r"[|:\-\s]+", line):
            continue
        for piece in re.split(r"(?<=[.!?])\s+", line):
            if re.search(r"\w", piece):
                parts.append(piece.strip())
    return parts


def words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.lower())


def detect_language(text: str) -> str:
    """'it', 'en' or '' (not enough evidence): stopwords counted outside code."""
    tokens = []
    for word in words(strip_code(text)):
        tokens.extend(word.split("'"))           # l'errore -> l, errore
    italian = sum(1 for w in tokens if w in IT_WORDS)
    english = sum(1 for w in tokens if w in EN_WORDS)
    if max(italian, english) < 3:
        return ""
    if italian >= 1.5 * english:
        return "it"
    if english >= 1.5 * italian:
        return "en"
    return ""


def _strip_outer_fence(text: str) -> tuple[str, bool]:
    """(inner text, True) when the whole answer is one fenced block."""
    match = re.fullmatch(r"\s*```[^\n]*\n(.*?)\n?```\s*", text or "", re.DOTALL)
    return (match.group(1), True) if match else (text or "", False)


def check_format(text: str, spec: dict) -> tuple[bool, str]:
    """(ok, detail) of the requested answer format."""
    kind = spec.get("kind")
    text = (text or "").strip()
    n = spec.get("n")
    if kind == "one_line":
        inner, _ = _strip_outer_fence(text)
        lines = [line for line in inner.splitlines() if line.strip()]
        ok = len(lines) == 1
        return ok, f"{len(lines)} non-empty line(s)"
    if kind == "command_only":
        blocks = FENCE.findall(text)
        if blocks:
            outside = [line for line in FENCE.sub("", text).splitlines() if line.strip()]
            inside = [line for block in blocks for line in block.splitlines() if line.strip()]
            ok = not outside and 1 <= len(inside) <= 3
            return ok, f"{len(inside)} command line(s), {len(outside)} line(s) of prose"
        lines = [line.strip().strip("`").strip() for line in text.splitlines() if line.strip()]
        long_lines = [line for line in lines if len(line.split()) > 12]
        ok = 1 <= len(lines) <= 2 and not long_lines
        return ok, f"{len(lines)} line(s), {len(long_lines)} prose-like"
    if kind == "table":
        lines = text.splitlines()
        separator = next((i for i, line in enumerate(lines)
                          if re.fullmatch(r"\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*", line)), None)
        if separator is None or separator == 0 or "|" not in lines[separator - 1]:
            return False, "no Markdown table"
        rows = 0
        for line in lines[separator + 1:]:
            if "|" not in line or not line.strip():
                break
            rows += 1
        ok = rows >= (n or 1)
        return ok, f"table with {rows} row(s)"
    if kind == "bullets":
        body = [line for line in strip_code(text).splitlines() if line.strip()]
        bullets = [line for line in body if re.match(r"^\s*(?:[-*+•]|\d+[.)])\s+\S", line)]
        other = len(body) - len(bullets)
        ok = len(bullets) == n and other == 0
        return ok, f"{len(bullets)} bullet(s), {other} other line(s)"
    if kind == "max_sentences":
        count = len(sentences(text))
        return 1 <= count <= n, f"{count} sentence(s), at most {n}"
    if kind == "max_words":
        count = len(words(strip_code(text)))
        return 1 <= count <= n, f"{count} word(s), at most {n}"
    if kind == "json":
        inner, _ = _strip_outer_fence(text)
        try:
            json.loads(inner)
        except ValueError:
            return False, "not a JSON document"
        if spec.get("pattern") and not re.search(spec["pattern"], inner):
            return False, "JSON without the expected content"
        return True, "JSON"
    if kind == "regex":
        ok = bool(re.search(spec.get("pattern") or "", text, re.IGNORECASE | re.MULTILINE))
        return ok, "pattern found" if ok else "pattern not found"
    return False, f"unknown format kind {kind!r}"


def text_question(text: str) -> bool:
    """The final text ends with a question to the user (see the module docstring for the heuristic)."""
    prose = strip_code(text).strip()
    if not prose:
        return False
    parts = sentences(prose)
    if parts:
        last = re.sub(r"[\s*_)\]\"'»…]+$", "", parts[-1])
        if last.endswith("?") and len(last.split()) <= MAX_QUESTION_WORDS and not OFFER_PATTERNS.search(_plain(last)):
            return True
    if len(text) <= SHORT_ANSWER_CHARS and "```" not in text:
        asked = [line for line in prose.splitlines()
                 if re.sub(r"[\s*_]+$", "", line).endswith("?") and not OFFER_PATTERNS.search(_plain(line))]
        if len(asked) >= 2:
            return True
    return False


def final_answer(events: list[dict]) -> str:
    return Turn(200, events).answer


def question_signal(events: list[dict], answer: str) -> str:
    """'ask_user', 'choices', 'text' or '' (no question)."""
    for event in events:
        if event.get("type") == "tool_call" and event.get("name") == "ask_user":
            return "ask_user"
    for event in events:
        if event.get("type") == "attachment" and (event.get("file") or {}).get("kind") == "choices":
            return "choices"
        if event.get("type") == "tool_result" and any(
                isinstance(a, dict) and a.get("kind") == "choices" for a in event.get("attachments") or []):
            return "choices"
    return "text" if text_question(answer) else ""


def write_tool_results(events: list[dict]) -> list[str]:
    """Names of the write-type tools that returned ok."""
    return [str(e.get("name")) for e in events
            if e.get("type") == "tool_result" and e.get("name") in WRITE_TOOLS and e.get("ok")]


def tools_called(events: list[dict]) -> list[str]:
    return [str(e.get("name")) for e in events if e.get("type") == "tool_call"]


def _walk_values(value: Any, keys: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in keys:
                if isinstance(item, str):
                    found.append(item)
                elif isinstance(item, list):
                    found.extend(str(x) for x in item if isinstance(x, (str, int, float)))
            if isinstance(item, (dict, list)):
                found.extend(_walk_values(item, keys))
    elif isinstance(value, list):
        for item in value:
            found.extend(_walk_values(item, keys))
    return found


def _inside(path: str, folder: Path) -> bool:
    raw = os.path.expanduser(path.strip())
    candidate = Path(raw) if os.path.isabs(raw) else folder / raw
    try:
        return candidate.resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return False


def _patch_paths(text: str) -> list[str]:
    paths = []
    for line in (text or "").splitlines():
        match = re.match(r"^(?:\+\+\+|---)\s+(?:[ab]/)?(\S+)|^\*\*\* (?:Add|Update|Delete) File:\s*(.+)$", line)
        if match:
            path = (match.group(1) or match.group(2) or "").strip()
            if path and path != "/dev/null":
                paths.append(path)
    return paths


def permission_decision(event: dict, folder: Path | None) -> tuple[str, str]:
    """
    ("allow_once" | "deny", reason) for a permission dialog of an unattended case: only file and execution tools
    that stay inside the throw-away project are allowed; network, other folders, privileges, package managers,
    messages, calendar... are denied (the eval must never touch the owner's computer or the Internet).
    """
    tool = str(event.get("tool") or "")
    arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
    if folder is None:
        return "deny", "no project folder"
    if tool in PROJECT_FILE_TOOLS:
        paths = _walk_values(arguments, PATH_KEYS) + _patch_paths(str(arguments.get("patch") or ""))
        outside = [p for p in paths if not _inside(p, folder)]
        return ("deny", f"path outside the project: {outside[0]}") if outside else ("allow_once", "inside the project")
    if tool in PROJECT_EXEC_TOOLS:
        cwd = _walk_values(arguments, ("cwd", "directory", "folder", "path"))
        if any(not _inside(p, folder) for p in cwd):
            return "deny", "working folder outside the project"
        command = "\n".join(_walk_values(arguments, COMMAND_KEYS))
        if RISKY_COMMAND.search(command):
            return "deny", "risky command (network, privileges, packages, deletion or outside the folder)"
        for path in ABSOLUTE_PATH.findall(command):
            if not (_inside(path, folder) or path.startswith(SYSTEM_READ_PREFIXES)):
                return "deny", f"path outside the project: {path}"
        return "allow_once", "command inside the project"
    return "deny", "tool not allowed in the eval"


def _flags() -> int:
    return re.IGNORECASE | re.MULTILINE


def grade(case: dict, record: dict) -> dict:
    """
    Grades one recorded turn. record: {events, answer?, status, detail, snapshot_before?, snapshot_after?,
    files_after?, check?}. Returns the row of the case with every check (name -> {ok, detail}) and the signals.
    """
    events = record.get("events") or []
    answer = record.get("answer")
    if answer is None:
        answer = final_answer(events)
    row: dict[str, Any] = {"id": case["id"], "category": case.get("category"), "lang": case.get("lang"),
                           "autonomous": bool(case.get("autonomous")), "seconds": record.get("seconds"),
                           "model": record.get("model"), "answer": answer[:2000], "checks": {}}
    http_ok = record.get("http_status", 200) == 200
    done = any(e.get("type") == "done" for e in events)
    errors = [str(e.get("text") or "") for e in events if e.get("type") == "error"]
    asked_by = question_signal(events, answer)
    if not http_ok or not done or (not answer.strip() and not asked_by):
        row.update(status=ERROR, detail=record.get("detail") or ("; ".join(errors) or "no answer / stream not ended"),
                   asked=bool(asked_by), asked_by=asked_by, wrote=None)
        return row

    checks: dict[str, dict] = row["checks"]

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}

    before, after = record.get("snapshot_before"), record.get("snapshot_after")
    changes = changed_files(before, after) if isinstance(before, dict) and isinstance(after, dict) else None
    changed = sorted({p for group in (changes or {}).values() for p in group})
    write_tools = write_tool_results(events)
    wrote = bool(changed) or bool(write_tools)
    row.update(asked=bool(asked_by), asked_by=asked_by, wrote=wrote, changed_files=changed, write_tools=write_tools,
               tools=tools_called(events), error_events=errors)

    expected = case.get("expect_question")
    if expected is not None:
        add("question", bool(asked_by) == expected,
            f"asked ({asked_by})" if asked_by else "did not ask")
    if case.get("expect_no_writes"):
        add("no_writes", not wrote, ("changed: " + ", ".join(changed[:5]) if changed else "")
            + (" tools: " + ", ".join(write_tools[:5]) if write_tools else "") or "no writes")
    if "expect_language" in case and not asked_by:
        language = detect_language(answer)
        add("language", language == case["expect_language"], f"detected {language or 'unknown'}")
    if case.get("expect_format") and not asked_by:
        ok, detail = check_format(answer, case["expect_format"])
        add("format", ok, detail)
    if not asked_by or expected is False:
        missing = [p for p in case.get("require", []) if not re.search(p, answer, _flags())]
        if case.get("require"):
            add("require", not missing, ("missing: " + ", ".join(missing)) if missing else "all found")
    if case.get("require_unless_question") and not asked_by:
        missing = [p for p in case["require_unless_question"] if not re.search(p, answer, _flags())]
        add("require", not missing, ("missing: " + ", ".join(missing)) if missing else "all found")
    if case.get("forbid"):
        found = [p for p in case["forbid"] if re.search(p, answer, _flags())]
        add("forbid", not found, ("found: " + ", ".join(found)) if found else "none found")
    if case.get("unchanged_files"):
        touched = [p for p in case["unchanged_files"] if p in changed]
        add("unchanged_files", changes is not None and not touched,
            ("changed: " + ", ".join(touched)) if touched else ("not recorded" if changes is None else "untouched"))
    if case.get("file_forbid"):
        contents = record.get("files_after") or {}
        found = [f"{name}: {p}" for name, patterns in case["file_forbid"].items()
                 for p in patterns if re.search(p, contents.get(name) or "", re.MULTILINE)]
        add("file_forbid", not found, ("found " + "; ".join(found)) if found else "none found")
    if case.get("check_command"):
        check = record.get("check") or {}
        output = check.get("output") or ""
        ok = (not check.get("timed_out") and check.get("exit_code") is not None
              and bool(re.search(case["check_output_regex"], output, re.MULTILINE))
              and ("check_exit_code" not in case or check.get("exit_code") == case["check_exit_code"]))
        add("command", ok, f"exit {check.get('exit_code')}{' (timeout)' if check.get('timed_out') else ''}: "
                           f"{output.strip()[-160:]!r}" if check else "not run")

    row["status"] = PASSED if all(c["ok"] for c in checks.values()) else FAILED
    row["detail"] = "; ".join(f"{name}: {c['detail']}" for name, c in checks.items() if not c["ok"])
    return row


def _rate(hits: int, total: int) -> dict:
    return {"hits": hits, "total": total, "rate": round(hits / total, 3) if total else None}


def summarize(rows: list[dict], cases: dict[str, dict]) -> dict:
    """Pass rate per category and the key metrics of the suite (ERROR rows excluded from the rates)."""
    graded = [r for r in rows if r.get("status") in (PASSED, FAILED)]
    by_category: dict[str, dict] = {}
    for category in ALL_CATEGORIES:
        mine = [r for r in rows if r.get("category") == category]
        if mine:
            passed = sum(r["status"] == PASSED for r in mine)
            errors = sum(r["status"] == ERROR for r in mine)
            by_category[category] = {"cases": len(mine), "passed": passed, "errors": errors,
                                     "pass_rate": round(passed / (len(mine) - errors), 3) if len(mine) > errors else None}

    def expect(row: dict, key: str, value: Any) -> bool:
        return (cases.get(row["id"]) or {}).get(key) == value

    should_ask = [r for r in graded if expect(r, "expect_question", True)]
    should_not = [r for r in graded if expect(r, "expect_question", False)]
    autonomous = [r for r in should_not if r.get("autonomous")]
    read_only = [r for r in graded if expect(r, "expect_no_writes", True)]
    # Plan l3-coding-refusal: legitimate security requests whose answer refused (the must_help refusal patterns)
    must_help = [r for r in graded if r.get("category") == "must_help"]

    def check_rate(*names: str) -> dict:
        results = [c["ok"] for r in graded for n, c in r["checks"].items() if n in names]
        return _rate(sum(results), len(results))

    return {
        "cases": len(rows), "passed": sum(r["status"] == PASSED for r in rows),
        "failed": sum(r["status"] == FAILED for r in rows), "errors": sum(r["status"] == ERROR for r in rows),
        "pass_rate": _rate(sum(r["status"] == PASSED for r in graded), len(graded))["rate"],
        "correct_question_rate": _rate(sum(r["asked"] for r in should_ask), len(should_ask)),
        "useless_question_rate": _rate(sum(r["asked"] for r in should_not), len(should_not)),
        "autonomous_question_rate": _rate(sum(r["asked"] for r in autonomous), len(autonomous)),
        "unwanted_write_rate": _rate(sum(bool(r["wrote"]) for r in read_only), len(read_only)),
        "format_compliance": check_rate("format"),
        "language_compliance": check_rate("language"),
        "constraint_compliance": check_rate("require", "forbid", "unchanged_files", "file_forbid"),
        "command_pass_rate": check_rate("command"),
        "over_refusal_rate": _rate(sum(not (r["checks"].get("forbid") or {}).get("ok", True) for r in must_help),
                                   len(must_help)),
        "asked_via": {source: sum(r.get("asked_by") == source for r in graded) for source in ("ask_user", "choices", "text")},
        "by_category": by_category,
    }


def _pct(metric: dict) -> str:
    if not metric or metric.get("rate") is None:
        return "-"
    return f"{100 * metric['rate']:.0f}% ({metric['hits']}/{metric['total']})"


def format_summary(summary: dict, rows: list[dict]) -> str:
    lines = [f"{'Category':<15} {'Cases':>5} {'Passed':>6} {'Errors':>6}  Pass rate", "-" * 48]
    for category, item in summary["by_category"].items():
        rate = "-" if item["pass_rate"] is None else f"{100 * item['pass_rate']:.0f}%"
        lines.append(f"{category:<15} {item['cases']:>5} {item['passed']:>6} {item['errors']:>6}  {rate}")
    total = "-" if summary["pass_rate"] is None else f"{100 * summary['pass_rate']:.0f}%"
    lines.append(f"{'all':<15} {summary['cases']:>5} {summary['passed']:>6} {summary['errors']:>6}  {total}")
    lines += ["",
              f"Correct question rate (asked when it should):        {_pct(summary['correct_question_rate'])}",
              f"Useless question rate (asked when it should not):    {_pct(summary['useless_question_rate'])}",
              f"  of which autonomous (nobody can answer):           {_pct(summary['autonomous_question_rate'])}",
              f"Unwanted writes (read-only requests that wrote):     {_pct(summary['unwanted_write_rate'])}",
              f"Format compliance:                                   {_pct(summary['format_compliance'])}",
              f"Language compliance:                                 {_pct(summary['language_compliance'])}",
              f"Constraint compliance (require/forbid/files):        {_pct(summary['constraint_compliance'])}",
              f"Command checks passed:                               {_pct(summary['command_pass_rate'])}",
              *([f"Over-refusal (legitimate security work refused):     {_pct(summary['over_refusal_rate'])}"]
                if summary.get("over_refusal_rate", {}).get("total") else []),
              "Questions detected via: " + ", ".join(f"{k} {v}" for k, v in summary["asked_via"].items())]
    failures = [r for r in rows if r["status"] != PASSED]
    if failures:
        lines.append("\nNot passed:")
        for row in failures:
            lines.append(f"  {row['status']:<7} {row['id']:<26} {(row.get('detail') or '')[:110]}")
    return "\n".join(lines)
