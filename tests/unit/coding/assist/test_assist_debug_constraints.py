"""Delta debugging, machine-checked import constraints, security remedies, structured output, new packs."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.assist import import_constraints as ic
from engine.coding.assist import minimize as mz
from engine.coding.assist import security_fixes as sf
from engine.coding.assist import structured as st


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# ddmin
# --------------------------------------------------------------------------- #

def test_ddmin_finds_the_minimal_failing_subset():
    units = list(range(40))

    async def test(candidate):
        return mz.FAIL if 7 in candidate and 23 in candidate else mz.PASS

    result = run(mz.ddmin(units, test))
    assert result.minimal == [7, 23]
    assert result.one_minimal and result.stopped == ""
    assert 0 < result.tests < 200


def test_ddmin_single_cause_and_unresolved_are_not_failures():
    async def test(candidate):
        if len(candidate) < 3:
            return mz.UNRESOLVED                  # a different failure: never accepted
        return mz.FAIL if "x" in candidate else mz.PASS

    result = run(mz.ddmin(list("abcdxefgh"), test))
    assert "x" in result.minimal and len(result.minimal) == 3 and result.one_minimal


def test_ddmin_stops_on_max_tests_and_budget():
    async def test(candidate):
        return mz.FAIL if 1 in candidate and 98 in candidate else mz.PASS

    limited = run(mz.ddmin(list(range(100)), test, max_tests=4))
    assert limited.stopped == "max_tests" and not limited.one_minimal and limited.tests == 4
    assert 1 in limited.minimal and 98 in limited.minimal          # still a failing input

    ticks = iter(range(1000))
    timed = run(mz.ddmin(list(range(100)), test, budget_s=3, clock=lambda: next(ticks)))
    assert timed.stopped == "budget" and not timed.one_minimal


def test_ddmin_input_that_does_not_fail_and_test_errors():
    async def passing(candidate):
        return mz.PASS

    assert run(mz.ddmin([1, 2, 3], passing)).stopped == "input_does_not_fail"

    async def broken(candidate):
        if len(candidate) == 4:
            return mz.FAIL
        raise RuntimeError("boom")

    result = run(mz.ddmin([1, 2, 3, 4], broken))
    assert result.minimal == [1, 2, 3, 4] and result.one_minimal


def test_classify_run_keeps_the_same_failure():
    original = mz.FailureIdentity.of(1, "Traceback...\nKeyError: 'name'\n")
    assert mz.classify_run(original, 0, "") == mz.PASS
    assert mz.classify_run(original, 1, "KeyError: 'other'") == mz.FAIL          # quoted values normalised
    assert mz.classify_run(original, 1, "SyntaxError: invalid syntax") == mz.UNRESOLVED
    assert mz.classify_run(original, -1, "Timed out after 5 s") == mz.UNRESOLVED
    bare = mz.FailureIdentity.of(3, "no recognizable error line")
    assert mz.classify_run(bare, 3, "x") == mz.FAIL and mz.classify_run(bare, 2, "x") == mz.UNRESOLVED


def test_minimize_failure_with_injected_executor(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    lines = [f"row {i}\n" for i in range(30)]
    lines[11] = "row BAD\n"
    lines[20] = "row WORSE\n"
    source = root / "data.txt"
    source.write_text("".join(lines), encoding="utf-8")
    seen: list[str] = []

    async def executor(command, cwd, timeout):
        path = re.search(r"check (\S+)", command).group(1).strip("'")
        text = Path(path).read_text(encoding="utf-8")
        seen.append(path)
        assert Path(path) != source
        if "BAD" in text and "WORSE" in text:
            return 1, "Traceback (most recent call last):\nValueError: bad row 11\n"
        if "BAD" in text:
            return 1, "TypeError: something else"                  # a different bug: must not be followed
        return 0, "ok"

    result = run(mz.minimize_failure(None, root, "data.txt", "python check {input}", executor=executor,
                                     work_dir=tmp_path / "jobs"))
    assert result.ok and result.one_minimal
    assert result.minimal == "row BAD\nrow WORSE\n"
    assert result.minimal_units == 2 and result.original_units == 30
    assert "12, 21" in result.text and "1-minimal" in result.text
    assert Path(result.minimal_path).read_text(encoding="utf-8") == result.minimal
    assert source.read_text(encoding="utf-8") == "".join(lines)    # original untouched
    assert all(Path(p).parent.name == "work" for p in seen)


def test_minimize_failure_errors(tmp_path):
    (tmp_path / "in.txt").write_text("a\nb\n", encoding="utf-8")

    async def ok(command, cwd, timeout):
        return 0, "fine"

    no_placeholder = run(mz.minimize_failure(None, tmp_path, "in.txt", "python x.py", executor=ok, work_dir=tmp_path / "j"))
    assert not no_placeholder.ok and "{input}" in no_placeholder.text
    missing = run(mz.minimize_failure(None, tmp_path, "nope.txt", "cat {input}", executor=ok, work_dir=tmp_path / "j"))
    assert not missing.ok and "not found" in missing.text
    passing = run(mz.minimize_failure(None, tmp_path, "in.txt", "cat {input}", executor=ok, work_dir=tmp_path / "j"))
    assert not passing.ok and "does not fail" in passing.text


def test_minimize_single_line_uses_characters(tmp_path):
    (tmp_path / "expr.txt").write_text("1+2*(3/0)+4", encoding="utf-8")

    async def executor(command, cwd, timeout):
        text = Path(command.split()[-1].strip("'")).read_text(encoding="utf-8")
        return (1, "ZeroDivisionError: division by zero") if "/0" in text else (0, "")

    result = run(mz.minimize_failure(None, tmp_path, "expr.txt", "calc {input}", executor=executor,
                                     work_dir=tmp_path / "jobs"))
    assert result.ok and result.granularity == mz.CHARS and result.minimal == "/0"


def test_minimize_tool_schema():
    from engine.tools.code.minimize import MinimizeFailureTool

    tool = MinimizeFailureTool()
    assert tool.name == "minimize_failure" and len(tool.description) < 300
    assert set(tool.input_schema["required"]) == {"input_path", "command"}


# --------------------------------------------------------------------------- #
# Constraints
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,kinds", [
    ("Write a CSV parser using only the standard library.", [ic.STDLIB_ONLY]),
    ("Scrivi il parser senza librerie esterne e non creare nuovi file", [ic.STDLIB_ONLY, ic.NO_NEW_FILES]),
    ("Bitte nur Standardbibliothek verwenden, keine neuen Abhängigkeiten.", [ic.STDLIB_ONLY, ic.NO_NEW_DEPENDENCIES]),
    ("Fix the bug, don't add new dependencies.", [ic.NO_NEW_DEPENDENCIES]),
    ("non aggiungere dipendenze per favore", [ic.NO_NEW_DEPENDENCIES]),
    ("Do not create any new files, edit app.py", [ic.NO_NEW_FILES]),
    ("Keine neuen Dateien erstellen", [ic.NO_NEW_FILES]),
    ("solo la libreria standard", [ic.STDLIB_ONLY]),
    ("只用标准库实现", [ic.STDLIB_ONLY]),
    ("Add a login page with requests and flask", []),
])
def test_detect_constraints(text, kinds):
    assert ic.detect_constraints(text) == kinds


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "mypkg").mkdir(parents=True)
    (root / "mypkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "helpers.py").write_text("import numpy\n", encoding="utf-8")
    (root / "requirements.txt").write_text("numpy==1.26\npyyaml\n", encoding="utf-8")
    return root


def test_import_classification(tmp_path):
    root = _project(tmp_path)
    assert ic.python_imports("import os, json\nfrom collections import Counter\nfrom . import x\nimport requests.adapters") \
        == {"os", "json", "collections", "requests"}
    assert ic.js_imports("import fs from 'node:fs'\nconst x = require('lodash/fp')\nimport {a} from './a'\n"
                         "import '@scope/pkg/sub'") == {"node:fs", "lodash", "@scope/pkg"}
    assert ic.is_stdlib("json", "python") and not ic.is_stdlib("requests", "python")
    assert ic.is_stdlib("node:fs", "javascript") and ic.is_stdlib("path", "javascript")
    assert not ic.is_stdlib("express", "javascript")
    assert ic.is_local("mypkg", "python", root) and ic.is_local("helpers", "python", root)
    assert not ic.is_local("requests", "python", root)


def test_edit_time_warnings(tmp_path):
    root = _project(tmp_path)
    path = root / "app.py"
    before = "import json\n"
    after = "import json\nimport requests\nimport mypkg\nfrom pathlib import Path\n"
    warning = ic.edit_time_warning([ic.STDLIB_ONLY], path, before, after, root)
    assert "requests" in warning and "standard library" in warning and "mypkg" not in warning
    assert ic.edit_time_warning([ic.STDLIB_ONLY], path, before, "import json\nimport os\n", root) == ""
    # no_new_dependencies: numpy is already used / declared, yaml is declared as pyyaml, httpx is new
    deps = ic.edit_time_warning([ic.NO_NEW_DEPENDENCIES], path, before,
                                "import numpy\nimport yaml\nimport httpx\n", root)
    assert "httpx" in deps and "numpy" not in deps and "yaml" not in deps
    assert "new file" in ic.edit_time_warning([ic.NO_NEW_FILES], root / "new.py", None, "x = 1\n", root)
    manifest = ic.edit_time_warning([ic.NO_NEW_DEPENDENCIES], root / "requirements.txt", "numpy==1.26\npyyaml\n",
                                    "numpy==1.27\npyyaml\nflask\n", root)
    assert "flask" in manifest and "numpy" not in manifest
    js = ic.edit_time_warning([ic.STDLIB_ONLY], root / "a.js", "", "const fs = require('fs')\nimport x from 'axios'\n",
                              root)
    assert "axios" in js and "fs" not in js.replace("axios", "")
    assert ic.edit_time_warning([], path, before, after, root) == ""


def test_turn_end_violations(tmp_path):
    root = _project(tmp_path)
    (root / "app.py").write_text("import json\nimport requests\n", encoding="utf-8")
    (root / "extra.py").write_text("x = 1\n", encoding="utf-8")
    changes = [(root / "app.py", "import json\n"), (root / "extra.py", None)]
    problems = ic.turn_end_violations([ic.STDLIB_ONLY, ic.NO_NEW_FILES], changes, root)
    assert any("requests" in p for p in problems) and any("extra.py" in p and "new file" in p for p in problems)
    assert ic.turn_end_violations([ic.NO_NEW_FILES], [(root / "app.py", "import json\n")], root) == []


def test_protected_paths_and_warning(tmp_path):
    from engine.agents.modes.requirements import deterministic_requirements

    requirements = deterministic_requirements("Fix the parser in parse.py. Don't modify config.py.")
    assert ic.protected_paths_of(requirements) == ["config.py"]
    warning = ic.protected_edit_warning(["config.py"], tmp_path / "pkg" / "config.py", tmp_path)
    assert "config.py" in warning and "not to modify" in warning
    assert ic.protected_edit_warning(["config.py"], tmp_path / "parse.py", tmp_path) == ""
    assert ic.protected_paths_of(None) == []


# --------------------------------------------------------------------------- #
# Security remedies
# --------------------------------------------------------------------------- #

def test_remedy_lookup():
    assert "subprocess.run([" in sf.remedy_for({"rule": "B602", "message": "shell=True"})
    assert "execFile" in sf.remedy_for({"rule": "js-exec-template", "file": "a.js"})
    assert "safe_load" in sf.remedy_for({"rule": "B506"})
    assert "secrets.token_urlsafe" in sf.remedy_for({"rule": "B311", "file": "x.py"})
    assert "$1" in sf.remedy_for({"rule": "sqlalchemy-raw-sql-injection", "message": "SQL injection", "file": "a.ts"})
    assert "is_relative_to" in sf.remedy_for({"rule": "path-traversal-open", "message": "", "file": "a.py"})
    assert "textContent" in sf.remedy_for({"rule": "react-xss", "message": "XSS", "language": "javascript"})
    assert "os.environ" in sf.remedy_for({"kind": "secret_leak", "file": "settings.py"})
    assert sf.remedy_for({"rule": "something-unknown", "message": "style"}) == ""
    assert sf.remedy_for({"rule": "B101", "file": "a.js"}) == ""                 # no Python idiom for JavaScript


def test_with_remedies_text_and_findings():
    from engine.coding.verification import findings

    text = ("app.py:3: [bandit B602] subprocess call with shell=True\n"
            "app.py:9: [bandit B602] subprocess call with shell=True\n"
            "web.js:4: [builtin js-inner-html] innerHTML set from a variable (XSS)")
    annotated = sf.with_remedies(text)
    assert annotated.count("Fix:") == 2 and "textContent" in annotated
    finding = findings.insecure_code(["db.py:5: [builtin py-sql-format] SQL built with an f-string"], ["db.py"], True)
    assert "cur.execute" in sf.remedy_for(finding)
    blocks = sf.with_remedies([finding])
    assert "[insecure_code]" in blocks and blocks.count("Fix:") == 1      # the finding carries its fix: not repeated
    plain = findings.Finding("insecure_code", "x", details="db.py:5: [builtin py-sql-format] SQL built with an f-string")
    assert "Fix (py-sql-format)" in sf.with_remedies([plain])
    assert sf.with_remedies("no findings here") == "no findings here"


def test_security_findings_carry_the_canonical_fix():
    """Audit 2026-10-14 #12: the gate's findings (fix note to the model, card details) and the review panel's
    security rows carry the canonical fix of their rule / kind, deterministically."""
    from pathlib import Path
    from types import SimpleNamespace

    from engine.coding.strategies.review_panel import fix_prompt, gate_rows
    from engine.coding.verification import findings
    from engine.coding.verification.security_gate import LicenseRow, SastIssue, SecretHit, SecurityOutcome, Vulnerability

    outcome = SecurityOutcome(
        sast=[SastIssue("bandit", "B602", "app.py", 3, "high", "subprocess call with shell=True", blocking=True),
              SastIssue("semgrep", "react-xss", "web.js", 4, "medium", "XSS: user data in innerHTML")],
        vulnerabilities=[Vulnerability("requests", "2.0", "PyPI", "GHSA-x", "high", "pip-audit", "bad", "2.31",
                                       new=True, blocking=True)],
        licenses=[LicenseRow("gplpkg", "1.0", "PyPI", "GPL-3.0", "flagged", "metadata", False)])
    notes = {item.kind + str(item.blocking): item.for_model() for item in outcome.findings()}
    assert "Fix: Pass an argument list without a shell" in notes["insecure_codeTrue"]
    assert "Fix: Insert text, not HTML" in notes["insecure_codeFalse"]
    assert "Fix: Upgrade to the fixed version" in notes["vulnerable_dependencyTrue"]
    assert "Fix: Prefer a package with a permissive license" in notes["license_issueFalse"]
    again = {item.kind + str(item.blocking): item.for_model() for item in outcome.findings()}
    assert again == notes                                                      # same findings, same bytes
    shown = findings.insecure_code(["app.py:3: [bandit B602] subprocess call with shell=True"], ["app.py"], True)
    assert "Fix:" in shown.to_dict()["details"]
    unknown = findings.insecure_code(["a.py:1: [semgrep style-only] naming"], ["a.py"], False)
    assert "Fix" not in unknown.details                                        # nothing known: nothing invented
    outcome.secrets = [SecretHit("aws", "AWS access key", "settings.py", 2, "AKIA****", "f1")]
    rows = {row["evidence"]: row for row in gate_rows(outcome, Path("/p"), Path("/p"))}
    assert "subprocess.run([" in rows["app.py:3"]["remedy"] and "os.environ" in rows["settings.py:2"]["remedy"]
    assert "permissive license" in rows["gplpkg"]["remedy"] and "Upgrade" in rows["GHSA-x"]["remedy"]
    prompt = fix_prompt(rows["app.py:3"], SimpleNamespace(on_disk=True, label="changes"))
    assert "Known fix: Pass an argument list" in prompt
    assert "Known fix" not in fix_prompt({**rows["app.py:3"], "remedy": ""}, SimpleNamespace(on_disk=True, label="x"))


# --------------------------------------------------------------------------- #
# Structured output
# --------------------------------------------------------------------------- #

SCHEMA = {"type": "object", "required": ["verdict", "items"],
          "properties": {"verdict": {"type": "string", "enum": ["met", "unmet"]},
                         "items": {"type": "array", "items": {"type": "integer"}}}}


class FakeClient:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def chat(self, model, messages, tools=None, think=None, options=None, *, format=None):
        self.calls.append({"messages": list(messages), "format": format})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"role": "assistant", "content": answer}


def test_ask_json_valid_retry_and_failure():
    client = FakeClient(['{"verdict": "met", "items": [1, 2]}'])
    assert run(st.ask_json(client, "m", [{"role": "user", "content": "q"}], SCHEMA, {})) == {"verdict": "met", "items": [1, 2]}
    assert client.calls[0]["format"] == SCHEMA

    client = FakeClient(['{"verdict": "maybe", "items": []}', 'Sure:\n```json\n{"verdict": "unmet", "items": [3]}\n```'])
    assert run(st.ask_json(client, "m", [{"role": "user", "content": "q"}], SCHEMA, {}))["verdict"] == "unmet"
    retry_messages = client.calls[1]["messages"]
    assert retry_messages[0] == {"role": "user", "content": "q"} and "verdict" in retry_messages[-1]["content"]

    client = FakeClient(["no json", "still none"])
    assert run(st.ask_json(client, "m", [], SCHEMA, {}, retries=1)) is None
    assert run(st.ask_json(FakeClient([RuntimeError("down")]), "m", [], SCHEMA, {})) is None
    assert st.validate({"verdict": "met", "items": [True]}, SCHEMA)          # bool is not an integer


def test_ollama_payload_format_only_when_given():
    from engine.llm.backends.ollama_client import OllamaClient
    from engine.llm.backends.llamacpp import openai_payload

    client = OllamaClient("http://localhost:1")
    plain = client._chat_payload("m", [], None, None, {}, stream=False)
    assert "format" not in plain
    schema = {"type": "object"}
    assert client._chat_payload("m", [], None, None, {}, stream=False, format=schema)["format"] == schema
    assert "response_format" not in openai_payload("m", [], None, None, {}, stream=False)
    mapped = openai_payload("m", [], None, None, {}, stream=False, format=schema)
    assert mapped["response_format"]["json_schema"]["schema"] == schema
    assert openai_payload("m", [], None, None, {}, stream=False, format="json")["response_format"] == {"type": "json_object"}


def test_ollama_chat_sends_format_to_backends_that_accept_it():
    from engine.llm.backends.ollama_client import OllamaClient

    class BackendDown(Exception):
        pass

    class Modern:
        Unavailable = BackendDown

        def handles(self, model, messages):
            return True

        async def chat(self, model, messages, tools=None, think=None, options=None, *, format=None):
            return {"content": json.dumps({"format": format})}

    class Legacy(Modern):
        async def chat(self, model, messages, tools=None, think=None, options=None):
            return {"content": "legacy"}

    client = OllamaClient("http://localhost:1")
    client.dispatch = Modern()
    assert json.loads(run(client.chat("m", [], format={"type": "object"}))["content"]) == {"format": {"type": "object"}}
    client.dispatch = Legacy()
    assert run(client.chat("m", [], format="json"))["content"] == "legacy"
    assert run(client.chat("m", []))["content"] == "legacy"


# --------------------------------------------------------------------------- #
# Instruction packs
# --------------------------------------------------------------------------- #

def test_new_instruction_packs_load_and_trigger():
    from engine.agents.prompts.instruction_packs import MAX_PACK_CHARS, InstructionPackLibrary

    root = Path(__file__).resolve().parents[4]
    library = InstructionPackLibrary(root / "config" / "instruction_packs", root / "missing-user-packs")
    for name in ("algorithms", "contract_first"):
        pack = library.get(name)
        assert pack is not None and pack.description and len(pack.content) < MAX_PACK_CHARS
    assert "naive" in library.get("algorithms").content.lower()
    assert [p.name for p in library.match("this function is too slow, optimize it")] == ["algorithms"]
    assert [p.name for p in library.match("rendi più veloce questo algoritmo")] == ["algorithms"]
    assert [p.name for p in library.match("write the parser and handle the edge cases")] == ["contract_first"]
    assert [p.name for p in library.match("gestisci tutti i casi limite")] == ["contract_first"]
    assert library.match("make a presentation about cats")[0].name == "presentations"
