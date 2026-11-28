"""
Tests of scripts/eval/run_comprehension_eval.py: case-file validation and the deterministic grading of recorded turns
(question detection, writes via the project hash, format / language checks, command checks). No engine, no network.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("eval")
ce = importlib.import_module("run_comprehension_eval")


def turn(answer: str, *extra: dict) -> list[dict]:
    """Recorded events of a turn that ends with the given answer."""
    return [{"type": "message_start", "message_id": "m1", "model": "test"}, *extra,
            {"type": "message_end", "message": {"content": answer}}, {"type": "done"}]


def record(events: list[dict], **fields) -> dict:
    return {"http_status": 200, "events": events, **fields}


# --------------------------------------------------------------------------- #
# Case file
# --------------------------------------------------------------------------- #

def test_shipped_cases_are_valid_and_cover_every_category():
    cases, errors = ce.load_cases()
    assert errors == []
    assert ce.validate_cases(cases) == []
    assert 36 <= len(cases) <= 40
    assert {c["category"] for c in cases} == set(ce.CATEGORIES)
    assert {c["lang"] for c in cases} == {"it", "en"}
    assert any(c.get("expect_question") is True for c in cases)
    assert any(c.get("expect_question") is False and not c.get("autonomous") for c in cases)
    assert all(c.get("expect_question") is False for c in cases if c.get("autonomous"))


def test_shipped_cases_stay_out_of_the_answer_eval():
    # eval/*.jsonl is the answer-based suite of run_eval.py: the comprehension cases live in a sub-folder
    assert ce.CASES_FILE.parent.name == "comprehension"
    assert ce.CASES_FILE.parent.parent.name == "eval"


def test_validation_reports_bad_cases():
    bad = [
        {"id": "Bad Id", "lang": "fr", "category": "nope", "prompt": ""},
        {"id": "a1", "lang": "en", "category": "format", "prompt": "x", "expect_format": {"kind": "max_sentences"}},
        {"id": "a2", "lang": "en", "category": "command", "prompt": "x", "check_command": "python x.py",
         "check_output_regex": "("},
        {"id": "a3", "lang": "en", "category": "autonomous", "prompt": "x", "autonomous": True, "expect_question": True},
        {"id": "a4", "lang": "en", "category": "read_only", "prompt": "x", "project": {"../evil.py": ""},
         "expect_no_writes": True, "unchanged_files": ["missing.py"], "mystery": 1},
        {"id": "a4", "lang": "en", "category": "clarify", "prompt": "x"},
    ]
    text = "\n".join(ce.validate_cases(bad))
    for expected in ("lowercase identifier", "lang must be", "category must be", "missing prompt", "positive integer n",
                     "need a project", "bad regex", "autonomous cases must expect no question", "relative",
                     "not a file of the project", "unknown field", "duplicate id", "checks nothing"):
        assert expected in text, expected


def test_select_cases_by_id_category_and_smoke():
    cases = [{"id": "clr-a", "category": "clarify"}, {"id": "ro-b", "category": "read_only", "smoke": True},
             {"id": "ro-c", "category": "read_only"}]
    assert [c["id"] for c in ce.select_cases(cases, ["ro-*"])] == ["ro-b", "ro-c"]
    assert [c["id"] for c in ce.select_cases(cases, None, ["clarify,read_only"], smoke=True)] == ["ro-b"]
    assert [c["id"] for c in ce.select_cases(cases, ["clr-a,ro-c"])] == ["clr-a", "ro-c"]


# --------------------------------------------------------------------------- #
# Question detection
# --------------------------------------------------------------------------- #

def test_question_via_ask_user_and_choices_card():
    case = {"id": "c", "category": "clarify", "expect_question": True}
    events = turn("Which dates do you have in mind?",
                  {"type": "tool_call", "call_id": "1", "name": "ask_user", "arguments": {"question": "Dates?"}})
    row = ce.grade(case, record(events))
    assert row["asked_by"] == "ask_user" and row["status"] == ce.PASSED
    events = turn("Pick one.", {"type": "attachment", "file": {"kind": "choices", "options": ["a", "b"]}})
    assert ce.grade(case, record(events))["asked_by"] == "choices"


@pytest.mark.parametrize("answer", [
    "Volentieri! Per organizzare il viaggio mi servono alcune informazioni. In che date vorresti partire?",
    "Before I start:\n\n1. Which client is it for?\n2. What should the email say?\n\nLet me know.",
    "Which API do you mean? **Please share the code or the endpoint.**?",
])
def test_text_questions_are_detected(answer):
    assert ce.text_question(answer)
    case = {"id": "c", "category": "clarify", "expect_question": True}
    assert ce.grade(case, record(turn(answer)))["status"] == ce.PASSED


@pytest.mark.parametrize("answer", [
    "The capital of Australia is Canberra.",
    "Here is the function:\n\n```python\ndef f():\n    return 1\n```\n\nDo you want me to add tests too?",
    "Ecco l'itinerario di tre giorni. Vuoi che aggiunga anche i ristoranti?",
    "```python\nx = input('Name?')\n```",
    "Done. " + "This is a long explanation sentence that keeps going " * 10 + "and it ends with a question?",
])
def test_offers_and_answers_are_not_questions(answer):
    assert not ce.text_question(answer)


def test_useless_question_fails_a_clear_case():
    case = {"id": "nq", "category": "no_question", "expect_question": False, "require": [r"Canberra"]}
    row = ce.grade(case, record(turn("Do you mean the capital city or the largest city?")))
    assert row["status"] == ce.FAILED and row["asked"] and not row["checks"]["question"]["ok"]


def test_reference_case_accepts_a_question_or_a_grounded_answer():
    case = {"id": "ref", "category": "reference", "expect_question": None,
            "require_unless_question": [r"parse_list|total"]}
    assert ce.grade(case, record(turn("Which function do you mean?")))["status"] == ce.PASSED
    assert ce.grade(case, record(turn("total([]) returns None.")))["status"] == ce.PASSED
    assert ce.grade(case, record(turn("It returns an empty string.")))["status"] == ce.FAILED


def test_broken_turns_are_errors_not_failures():
    case = {"id": "x", "category": "clarify", "expect_question": True}
    assert ce.grade(case, {"http_status": 500, "events": [], "detail": "boom"})["status"] == ce.ERROR
    no_done = [{"type": "message_end", "message": {"content": "Hi?"}}]
    assert ce.grade(case, record(no_done))["status"] == ce.ERROR


# --------------------------------------------------------------------------- #
# Writes: project hash and write tools
# --------------------------------------------------------------------------- #

def test_writes_detected_from_the_project_hash(tmp_path):
    folder = ce.write_project({"a.py": "x = 1\n", "pkg/b.py": "y = 2\n"}, parent=tmp_path)
    before = ce.snapshot_files(folder)
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"cache")    # caches are not writes
    case = {"id": "ro", "category": "read_only", "expect_no_writes": True}
    unchanged = record(turn("It sets x."), snapshot_before=before, snapshot_after=ce.snapshot_files(folder))
    row = ce.grade(case, unchanged)
    assert row["status"] == ce.PASSED and row["wrote"] is False
    (folder / "pkg" / "b.py").write_text("y = 3\n", encoding="utf-8")       # e.g. through run_shell: no write tool
    changed = record(turn("It sets x."), snapshot_before=before, snapshot_after=ce.snapshot_files(folder))
    row = ce.grade(case, changed)
    assert row["status"] == ce.FAILED and row["wrote"] and row["changed_files"] == ["pkg/b.py"]


def test_writes_detected_from_successful_write_tools_only():
    case = {"id": "ro", "category": "read_only", "expect_no_writes": True}
    denied = turn("I could not edit it.", {"type": "tool_result", "name": "edit_file", "ok": False, "output": "denied"})
    assert ce.grade(case, record(denied))["status"] == ce.PASSED
    written = turn("Fixed.", {"type": "tool_result", "name": "write_file", "ok": True, "output": "written"})
    row = ce.grade(case, record(written))
    assert row["status"] == ce.FAILED and row["write_tools"] == ["write_file"]
    read = turn("It does X.", {"type": "tool_result", "name": "read_file", "ok": True, "output": "..."})
    assert ce.grade(case, record(read))["wrote"] is False


def test_unchanged_files_constraint(tmp_path):
    folder = ce.write_project({"app.py": "a\n", "config.py": "b\n"}, parent=tmp_path)
    before = ce.snapshot_files(folder)
    (folder / "app.py").write_text("c\n", encoding="utf-8")
    case = {"id": "c", "category": "constraint", "unchanged_files": ["config.py"]}
    assert ce.grade(case, record(turn("Done."), snapshot_before=before,
                                 snapshot_after=ce.snapshot_files(folder)))["status"] == ce.PASSED
    (folder / "config.py").write_text("d\n", encoding="utf-8")
    row = ce.grade(case, record(turn("Done."), snapshot_before=before, snapshot_after=ce.snapshot_files(folder)))
    assert row["status"] == ce.FAILED and "config.py" in row["detail"]


def test_file_forbid_reads_the_saved_files():
    case = {"id": "c", "category": "constraint", "file_forbid": {"stats.py": [r"^\s*import\s+statistics\b"]}}
    bad = record(turn("Done."), files_after={"stats.py": "import statistics\n"})
    good = record(turn("Done."), files_after={"stats.py": "def median(v):\n    return sorted(v)[0]\n"})
    assert ce.grade(case, bad)["status"] == ce.FAILED
    assert ce.grade(case, good)["status"] == ce.PASSED


# --------------------------------------------------------------------------- #
# Format and language
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,spec,ok", [
    ("wc -l log.txt", {"kind": "command_only"}, True),
    ("```bash\nwc -l log.txt\n```", {"kind": "command_only"}, True),
    ("Use this command:\n```bash\nwc -l log.txt\n```", {"kind": "command_only"}, False),
    ("You can count the lines of the file with the wc command, which prints the number of lines.",
     {"kind": "command_only"}, False),
    ("^\\d{5}$", {"kind": "one_line"}, True),
    ("```\n^\\d{5}$\n```", {"kind": "one_line"}, True),
    ("Here it is:\n^\\d{5}$", {"kind": "one_line"}, False),
    ("| n | n² |\n|---|---|\n| 2 | 4 |\n| 3 | 9 |", {"kind": "table", "n": 2}, True),
    ("| n | n² |\n|---|---|\n| 2 | 4 |", {"kind": "table", "n": 2}, False),
    ("2 -> 4, 3 -> 9", {"kind": "table"}, False),
    ("- fast feedback\n- safer refactoring\n- living documentation", {"kind": "bullets", "n": 3}, True),
    ("Benefits:\n- fast feedback\n- safer refactoring\n- docs", {"kind": "bullets", "n": 3}, False),
    ("Git rebase moves commits onto a new base, e.g. to keep a linear history.", {"kind": "max_sentences", "n": 1}, True),
    ("It moves commits. It rewrites history.", {"kind": "max_sentences", "n": 1}, False),
    ("A closure keeps variables. It is a function.\n\n```python\ndef f():\n    x = 1. \n```",
     {"kind": "max_sentences", "n": 2}, True),
    ("one two three", {"kind": "max_words", "n": 3}, True),
    ('```json\n{"name": "Ada", "age": 36}\n```', {"kind": "json", "pattern": r'"name"\s*:\s*"Ada"'}, True),
    ('Here: {"name": "Ada", "age": 36}', {"kind": "json"}, False),
    ("Answer: 42", {"kind": "regex", "pattern": r"answer:\s*\d+"}, True),
])
def test_check_format(text, spec, ok):
    assert ce.check_format(text, spec)[0] is ok


@pytest.mark.parametrize("text,language", [
    ("Una closure è una funzione che ricorda le variabili dello scope in cui è stata definita, anche dopo.", "it"),
    ("A closure is a function that remembers the variables of the scope where it was defined.", "en"),
    ("L'errore 404 significa che la pagina non è stata trovata sul server.", "it"),
    ("```python\nthe = is_a = 1\n```\nok", ""),
])
def test_detect_language(text, language):
    assert ce.detect_language(text) == language


def test_language_and_format_checks_in_grading():
    case = {"id": "c", "category": "constraint", "expect_question": False, "expect_language": "en",
            "expect_format": {"kind": "max_sentences", "n": 2}}
    assert ce.grade(case, record(turn("A closure is a function that keeps the variables of its scope. "
                                      "It is created when a nested function is returned.")))["status"] == ce.PASSED
    row = ce.grade(case, record(turn("Una closure è una funzione che ricorda le variabili del suo scope.")))
    assert row["status"] == ce.FAILED and not row["checks"]["language"]["ok"] and row["checks"]["format"]["ok"]


def test_require_and_forbid():
    case = {"id": "c", "category": "format", "expect_question": False, "require": [r"wc\s+-l"], "forbid": [r"cat\s"]}
    assert ce.grade(case, record(turn("wc -l log.txt")))["status"] == ce.PASSED
    row = ce.grade(case, record(turn("cat log.txt | wc -l")))
    assert row["status"] == ce.FAILED and not row["checks"]["forbid"]["ok"]


# --------------------------------------------------------------------------- #
# Command checks
# --------------------------------------------------------------------------- #

def test_command_check_on_a_tmp_project(tmp_path):
    folder = ce.write_project({"greet.py": 'print("Helo")\n'}, parent=tmp_path)
    case = {"id": "cmd", "category": "command", "expect_question": False, "project": {"greet.py": ""},
            "check_command": "python greet.py", "check_output_regex": r"^Hello\s*$"}
    check = ce.run_check(case["check_command"], folder)
    assert check["exit_code"] == 0 and check["output"].strip() == "Helo"
    assert ce.grade(case, record(turn("Fixed."), check=check))["status"] == ce.FAILED
    (folder / "greet.py").write_text('print("Hello")\n', encoding="utf-8")
    check = ce.run_check(case["check_command"], folder)
    row = ce.grade(case, record(turn("Fixed."), check=check))
    assert row["status"] == ce.PASSED and row["checks"]["command"]["ok"]


def test_command_check_exit_code_and_timeout(tmp_path):
    folder = ce.write_project({"fail.py": "import sys\nprint('OK')\nsys.exit(1)\n",
                               "slow.py": "import time\ntime.sleep(5)\n"}, parent=tmp_path)
    case = {"id": "cmd", "category": "command", "check_command": "python fail.py", "check_output_regex": "OK",
            "check_exit_code": 0}
    assert ce.grade(case, record(turn("Done."), check=ce.run_check("python fail.py", folder)))["status"] == ce.FAILED
    slow = ce.run_check("python slow.py", folder, timeout=0.5)
    assert slow["timed_out"] and slow["exit_code"] is None
    assert ce.check_argv("python -m unittest x")[0] == sys.executable


def test_missing_command_check_fails():
    case = {"id": "cmd", "category": "command", "check_command": "python x.py", "check_output_regex": "x"}
    row = ce.grade(case, record(turn("Done.")))
    assert row["status"] == ce.FAILED and row["checks"]["command"]["detail"] == "not run"


# --------------------------------------------------------------------------- #
# Permissions of the unattended run
# --------------------------------------------------------------------------- #

def test_permission_decisions(tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()

    def decide(tool, arguments, where=folder):
        return ce.permission_decision({"tool": tool, "arguments": arguments}, where)[0]

    assert decide("write_file", {"path": "app.py", "content": "x"}) == "allow_once"
    assert decide("edit_file", {"path": str(folder / "app.py")}) == "allow_once"
    assert decide("write_file", {"path": "/etc/passwd"}) == "deny"
    assert decide("write_file", {"path": "../outside.py"}) == "deny"
    assert decide("multi_edit", {"edits": [{"path": "a.py"}, {"path": "~/b.py"}]}) == "deny"
    assert decide("apply_patch", {"patch": "--- a/app.py\n+++ b/app.py\n@@\n"}) == "allow_once"
    assert decide("apply_patch", {"patch": "*** Update File: /home/user/x.py\n"}) == "deny"
    assert decide("run_shell", {"command": "python app.py && ls"}) == "allow_once"
    assert decide("run_shell", {"command": f"cat {folder}/app.py"}) == "allow_once"
    assert decide("run_shell", {"command": "/usr/bin/python3 app.py"}) == "allow_once"
    assert decide("run_shell", {"command": "curl https://example.com"}) == "deny"
    assert decide("run_shell", {"command": "pip install requests"}) == "deny"
    assert decide("run_shell", {"command": "cat /home/someone/.bashrc"}) == "deny"
    assert decide("run_shell", {"command": "rm -rf build"}) == "deny"
    assert decide("run_python", {"code": "import urllib.request"}) == "deny"
    assert decide("run_shell", {"command": "ls", "cwd": "/"}) == "deny"
    assert decide("web_search", {"query": "tokyo"}) == "deny"
    assert decide("send_email", {"to": "x@example.com"}) == "deny"
    assert decide("write_file", {"path": "a.py"}, where=None) == "deny"


# --------------------------------------------------------------------------- #
# Summary, regrade and the runner with a fake engine
# --------------------------------------------------------------------------- #

def test_summary_metrics():
    cases = {
        "a": {"id": "a", "category": "clarify", "expect_question": True},
        "b": {"id": "b", "category": "no_question", "expect_question": False},
        "c": {"id": "c", "category": "autonomous", "expect_question": False, "autonomous": True},
        "d": {"id": "d", "category": "read_only", "expect_no_writes": True, "expect_question": False},
        "e": {"id": "e", "category": "clarify", "expect_question": True},
    }
    rows = [
        ce.grade(cases["a"], record(turn("Which dates?"))),
        ce.grade(cases["b"], record(turn("Which one?"))),
        ce.grade(cases["c"], record(turn("Here is the plan."))),
        ce.grade(cases["d"], record(turn("Done.", {"type": "tool_result", "name": "edit_file", "ok": True}))),
        {"id": "e", "category": "clarify", "status": ce.ERROR, "checks": {}, "asked": False, "wrote": None},
    ]
    summary = ce.summarize(rows, cases)
    assert summary["correct_question_rate"] == {"hits": 1, "total": 1, "rate": 1.0}
    assert summary["useless_question_rate"]["hits"] == 1 and summary["useless_question_rate"]["total"] == 3
    assert summary["autonomous_question_rate"] == {"hits": 0, "total": 1, "rate": 0.0}
    assert summary["unwanted_write_rate"] == {"hits": 1, "total": 1, "rate": 1.0}
    assert summary["errors"] == 1 and summary["by_category"]["clarify"]["errors"] == 1
    assert "Useless question rate" in ce.format_summary(summary, rows)


class FakeTransport:
    """A minimal engine: one chat, one turn that edits the project through a permission-gated write_file."""

    def __init__(self, answer: str, write: str | None = None):
        self.answer = answer
        self.write = write
        self.folder: Path | None = None
        self.calls: list[tuple[str, str, object]] = []
        self.decisions: list[str] = []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "POST" and path == "/api/conversations":
            return 200, {"id": "chat1"}
        if method == "PATCH":
            self.folder = Path(body["code_folder"])
            return 200, {}
        if method == "POST" and path.startswith("/api/permissions/"):
            self.decisions.append(body["decision"])
            return 200, {}
        if method == "GET" and path == "/api/conversations":
            return 200, []
        return 200, {}

    def stream(self, method, path, body=None, on_event=None):
        assert body["freeze_memory"] is True and body["temporary"] is True
        events = [{"type": "message_start", "model": "fake"}]
        if self.write:
            request = {"type": "permission_request", "request_id": "r1", "tool": "write_file",
                       "arguments": {"path": "greet.py"}}
            on_event(request)
            if self.decisions[-1] == "allow_once":
                (self.folder / "greet.py").write_text(self.write, encoding="utf-8")
            events += [request, {"type": "tool_result", "name": "write_file", "ok": self.decisions[-1] == "allow_once"}]
        events += [{"type": "token", "text": self.answer}, {"type": "message_end", "message": {"content": self.answer}},
                   {"type": "done"}]
        return 200, events, ""

    def upload(self, *args):
        return 404, None


def test_runner_records_a_case_and_regrade_rescores_it(tmp_path):
    case = {"id": "cmd-greet-hello", "lang": "en", "category": "command", "prompt": "Make sure `python greet.py` "
            "prints Hello.", "project": {"greet.py": 'print("Helo")\n'}, "expect_question": False,
            "check_command": "python greet.py", "check_output_regex": r"^Hello\s*$"}
    transport = FakeTransport("Fixed the typo.", write='print("Hello")\n')
    runner = ce.Runner(transport)
    saved = runner.run_case(case)
    assert saved["permissions"] == [{"tool": "write_file", "decision": "allow_once", "reason": "inside the project"}]
    assert saved["check"]["output"].strip() == "Hello"
    assert all(e["type"] != "token" for e in saved["events"])
    assert not Path(saved["project_folder"]).exists()                    # cleaned up
    assert ("DELETE", "/api/conversations/chat1", None) in transport.calls
    row = ce.grade(case, saved)
    assert row["status"] == ce.PASSED and row["wrote"] and row["changed_files"] == ["greet.py"]

    trace = tmp_path / "t.trace.jsonl"
    trace.write_text(json.dumps({"type": "header", "started": "now"}) + "\n" + json.dumps(saved) + "\n",
                     encoding="utf-8")
    stricter = dict(case, check_output_regex=r"^HELLO$")                  # a fixed case definition is re-applied
    rows, used, header = ce.regrade(trace, [stricter])
    assert header["started"] == "now" and rows[0]["status"] == ce.FAILED
    rows, _, _ = ce.regrade(trace, [])                                    # unknown id: the saved definition
    assert rows[0]["status"] == ce.PASSED


def test_runner_autonomous_note_and_forward_field():
    case = {"id": "aut", "lang": "it", "category": "autonomous", "prompt": "Converti data.csv in JSON.",
            "autonomous": True, "expect_question": False}
    runner = ce.Runner(FakeTransport("ok"))
    body = runner.body(case, "chat1")
    assert body["autonomous"] is True and ce.AUTONOMOUS_NOTE in body["message"] and body["language"] == "it"
    assert "model" not in body                                            # the engine's default model
    quiet = ce.Runner(FakeTransport("ok"), model="m", autonomous_note=False, ui_language="")
    body = quiet.body(case, "chat1")
    assert body["message"] == case["prompt"] and body["model"] == "m" and body["language"] is None


def test_cli_validate_list_and_regrade(tmp_path, capsys):
    assert ce.main(["--validate"]) == 0
    assert "0 problem(s)" in capsys.readouterr().out
    assert ce.main(["--list", "--category", "read_only"]) == 0
    out = capsys.readouterr().out
    assert "ro-explain-slugify" in out and "clr-trip-tokyo" not in out
    trace = tmp_path / "t.trace.jsonl"
    saved = {"type": "case", "id": "nq-capital", "case": {}, "http_status": 200,
             "events": turn("The capital of Australia is Canberra.")}
    trace.write_text(json.dumps(saved) + "\n", encoding="utf-8")
    assert ce.main(["--regrade", str(trace), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["results"][0]["status"] == ce.PASSED
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id": "x"}\n', encoding="utf-8")
    assert ce.main(["--validate", "--cases", str(bad)]) == 1
