"""
The procedure faults of a coding chat (qwen3.5:9b, then qwen3-coder:30b): two
Python interpreters, installs of what was there, no plan, 28 edits before the first test run, 20 files on libraries
that were NOT INSTALLED, re-reads, empty duplicate folders, the bare step-limit notice, /investigate on a missing
library, done said with 0 of 29 tests passing, ignored messages sent during the turn, English after the handoff.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import coding_close
from engine.agents.review.claims import extract_claims, judge
from engine.coding.assist import escalation
from engine.coding.assist.next_step import LoopFacts, advise
from engine.coding.strategies import procedure_gates
from engine.coding.workspace.folder_layout import creates_folders, duplicate_note
from engine.tools.code import install_check, python_shims


def _context(tmp_path: Path, python: str, root: Path | None = None):
    agent = SimpleNamespace(python_executable=python)
    return SimpleNamespace(workspace=tmp_path / "chat", code_root=root,
                           services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))


# --------------------------------------------------------------------------- one interpreter

def test_shell_python_and_pip_run_the_interpreter_of_the_tests(tmp_path):
    context = _context(tmp_path, sys.executable)
    env = python_shims.shell_env(context)
    folder = env["PATH"].split(os.pathsep)[0]
    assert env["PATH"].endswith(os.environ.get("PATH", ""))
    for name in ("python", "python3", "pip", "pip3"):
        assert os.access(Path(folder) / name, os.X_OK)
    shown = subprocess.run(["python3", "-c", "import sys; print(sys.executable)"], capture_output=True, text=True,
                           env={**os.environ, "PATH": env["PATH"]}).stdout.strip()
    assert Path(shown).resolve() == Path(sys.executable).resolve()
    pip = subprocess.run(["pip", "--version"], capture_output=True, text=True, env={**os.environ, "PATH": env["PATH"]})
    assert pip.returncode == 0 and "(python {}.{})".format(*sys.version_info[:2]) in pip.stdout


def test_the_project_venv_wins_as_for_run_tests(tmp_path):
    root = tmp_path / "project"
    venv_python = root / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\n", encoding="utf-8")
    assert python_shims.interpreter(_context(tmp_path, sys.executable, root)) == str(venv_python)
    assert python_shims.interpreter(_context(tmp_path, sys.executable, tmp_path)) == sys.executable


def test_no_shims_where_they_cannot_apply(tmp_path):
    assert python_shims.shell_env(_context(tmp_path, "python3")) == {}          # not an absolute path
    assert python_shims.shell_env(_context(tmp_path, sys.executable), SimpleNamespace(container_engine="podman")) == {}


def test_the_environment_note_names_the_one_interpreter():
    note = python_shims.interpreter_note("/envs/agent/bin/python", "3.12.14")
    assert "/envs/agent/bin/python (Python 3.12.14)" in note and "install_package" in note and "run_shell" in note
    assert python_shims.version_of(sys.executable) == ".".join(map(str, sys.version_info[:3]))


# --------------------------------------------------------------------------- install_package

def test_already_installed_packages_are_not_downloaded_again():
    present = install_check.installed(sys.executable, ["pytest", "surely-not-a-package-xyz", "numpy>=1"])
    assert "pytest" in present and "surely-not-a-package-xyz" not in present
    assert "numpy" not in present                                  # a specifier: pip decides
    text = install_check.already_text(sys.executable, present)
    assert "Nothing downloaded" in text and "do not install them again" in text


@pytest.mark.asyncio
async def test_install_package_downloads_nothing_already_there(tmp_path, monkeypatch):
    from engine.tools.code import execution

    async def status(text):
        return None

    def no_run(*args, **kwargs):
        raise AssertionError("pip must not run")
    monkeypatch.setattr(execution, "run_sandboxed", no_run)
    context = _context(tmp_path, sys.executable)
    context.services.settings.agent.one_python = True
    context.status = status
    result = await execution.InstallPackageTool().run({"packages": ["pytest"]}, context)
    assert result.ok and result.output.startswith(f"Already installed in {sys.executable}: pytest ")


def test_a_stopped_download_is_explained():
    text = install_check.after_text(-1, "Timed out after 600 seconds: process terminated.\nDownloading torch",
                                    "/envs/a/bin/python", ["torch"], 600)
    assert "NOT installed" in text and "pip's cache" in text and "lighter library" in text
    assert "no network" in install_check.after_text(1, "NameResolutionError(...)", "py", ["x"], 600)
    assert "opencv-python" in install_check.after_text(1, "No matching distribution found for cv2", "py", ["cv2"], 9)
    assert "Installed into /p" in install_check.after_text(0, "Successfully installed", "/p", ["x"], 9)


def test_import_names_map_to_distributions():
    assert install_check.package_for_module("cv2.data") == "opencv-python"
    assert install_check.package_for_module("ultralytics") == "ultralytics"
    assert install_check.name_of("Opencv_Python[contrib]>=4") == "opencv-python"


# --------------------------------------------------------------------------- next-step hints

def test_a_missing_library_is_installed_not_read():
    facts = LoopFacts(tools_available={"run_tests", "run_python", "install_package", "read_file", "trace_execution"})
    advise(facts, "run_tests", {}, False, "FAILED")
    hint = advise(facts, "run_tests", {}, False, "src/core/shape_counter.py:16: in <module>\n"
                                                 "E   ModuleNotFoundError: No module named 'torch'")
    assert "install_package ['torch']" in hint and "read_file" not in hint
    hint = advise(facts, "run_python", {}, False, "ModuleNotFoundError: No module named 'cv2'")
    assert "opencv-python" in hint


def test_many_untested_edits_ask_for_run_tests_now():
    facts = LoopFacts(tools_available={"run_tests"}, tests_known=True, edits_before_test_hint=3)
    hints = [advise(facts, "write_file", {"path": f"f{i}.py"}, True, "ok") for i in range(7)]
    assert "run_tests now" in hints[2] and "NOW, before the next edit" in hints[6]


def test_reading_the_same_unchanged_lines_again_is_pointed_out():
    facts = LoopFacts(tools_available={"read_file"})
    assert advise(facts, "read_file", {"path": "src/web/app.py"}, True, "...") == ""
    assert "already read these lines" in advise(facts, "read_file", {"path": "src/web/app.py"}, True, "...")
    advise(facts, "edit_file", {"path": "src/web/app.py"}, True, "ok")
    assert "already read" not in advise(facts, "read_file", {"path": "src/web/app.py"}, True, "...")


# --------------------------------------------------------------------------- gates

class FakeLoop:
    def __init__(self, tools, root=None, tests_known=False):
        self._tools = {name: None for name in tools}
        self._hidden_tools = {}
        self._ctx = SimpleNamespace(code_root=root)
        self.assist = SimpleNamespace(facts=SimpleNamespace(tests_known=tests_known))
        self.verification = None
        self.notes = []
        self._trace = SimpleNamespace(event=lambda *a, **k: None)

    def add_note(self, note):
        self.notes.append(note)


TOOLS = {"write_file", "edit_file", "update_todos", "install_package", "run_tests", "run_python"}


def _call(name, path="a.py"):
    return {"name": name, "arguments": {"path": path}}


def test_a_large_task_writes_no_file_before_its_plan():
    gates = procedure_gates.ProcedureGates(plan_required=True, tests_limit=0, library_gate=False)
    loop = FakeLoop(TOOLS)
    assert gates.refuse(loop, _call("write_file")).startswith("NOT WRITTEN: this task needs the plan first")
    assert gates.refuse(loop, _call("run_python")) == ""             # reading and checking stay free
    gates.after_call("update_todos", {}, True, "", False)
    assert gates.refuse(loop, _call("write_file")) == ""


def test_a_gate_never_locks_a_model_that_cannot_comply():
    gates = procedure_gates.ProcedureGates(plan_required=True, tests_limit=0, library_gate=False)
    loop = FakeLoop(TOOLS)
    assert gates.refuse(loop, _call("write_file")) and gates.refuse(loop, _call("write_file"))
    assert gates.refuse(loop, _call("write_file")) == "" and "let through" in loop.notes[-1]
    assert gates.refuse(loop, _call("write_file")) == ""


def test_no_plan_gate_without_the_todo_tool():
    gates = procedure_gates.ProcedureGates(plan_required=True, tests_limit=0, library_gate=False)
    assert gates.refuse(FakeLoop(TOOLS - {"update_todos"}), _call("write_file")) == ""


def test_a_not_installed_library_stops_the_other_files(tmp_path):
    gates = procedure_gates.ProcedureGates(plan_required=False, tests_limit=0, library_gate=True, python="/env/python")
    loop = FakeLoop(TOOLS, root=tmp_path)
    card = ("[API card: installed signatures of the names this edit uses]\n- ultralytics.YOLO: module 'ultralytics' is "
            "NOT INSTALLED for the project's Python 3.12.14 (install it or fix the import)")
    note = gates.observe_card(tmp_path / "src/core/shape_counter.py", card)
    assert note.startswith("STOP: ultralytics NOT INSTALLED") and "install_package ['ultralytics']" in note
    refusal = gates.refuse(loop, _call("write_file", "src/mcp/server.py"))
    assert refusal.startswith("NOT WRITTEN: shape_counter.py import ultralytics")
    assert gates.refuse(loop, _call("edit_file", "src/core/shape_counter.py")) == ""    # dropping the import is allowed
    gates.after_call("install_package", {}, True, "Successfully installed", False)
    assert gates.refuse(loop, _call("write_file", "src/mcp/server.py")) == ""


def test_a_write_without_the_library_clears_it(tmp_path):
    gates = procedure_gates.ProcedureGates(plan_required=False, tests_limit=0, library_gate=True)
    gates.observe_card(tmp_path / "a.py", "module 'flask' is NOT INSTALLED for")
    gates.observe_card(tmp_path / "a.py", "- stdlib  http.server.HTTPServer")
    assert gates.refuse(FakeLoop(TOOLS, root=tmp_path), _call("write_file", "b.py")) == ""


def test_untested_edits_stop_until_run_tests():
    gates = procedure_gates.ProcedureGates(plan_required=False, tests_limit=3, library_gate=False)
    loop = FakeLoop(TOOLS, tests_known=True)
    for _ in range(3):
        assert gates.refuse(loop, _call("write_file")) == ""
        gates.after_call("write_file", {}, True, "", True)
    assert gates.refuse(loop, _call("write_file")).startswith("NOT WRITTEN: 3 edits since the last run_tests")
    gates.after_call("run_tests", {}, False, "0 passed, 29 failed", False)
    assert gates.refuse(loop, _call("write_file")) == ""
    assert procedure_gates.ProcedureGates(plan_required=False, tests_limit=3, library_gate=False).refuse(
        FakeLoop(TOOLS, tests_known=False), _call("write_file")) == ""


def test_a_project_with_no_test_to_run_is_never_asked_for_a_run(tmp_path):
    """The 13th file of a new project was refused until run_tests, which had nothing to run."""
    gates = procedure_gates.ProcedureGates(plan_required=False, tests_limit=3, library_gate=False)
    loop = FakeLoop(TOOLS, root=tmp_path, tests_known=True)
    for _ in range(9):
        assert gates.refuse(loop, _call("write_file")) == ""
        gates.after_call("write_file", {}, True, "", True)
    (tmp_path / "test_a.py").write_text("def test_a(): pass\n")
    refused = []
    for _ in range(4):
        refused.append(gates.refuse(loop, _call("write_file")))
        gates.after_call("write_file", {}, True, "", True)
    assert any(text.startswith("NOT WRITTEN") for text in refused)


def test_gates_follow_the_settings():
    settings = SimpleNamespace(agent=SimpleNamespace(plan_gate=True, untested_edits_limit=12, missing_library_gate=True))
    gates = procedure_gates.for_turn(settings, coding=True, plan_suggested=True, read_only=False)
    assert gates.plan_required and gates.tests_limit == 12 and gates.library_gate
    assert procedure_gates.for_turn(settings, coding=False, plan_suggested=True, read_only=False) is None
    assert procedure_gates.for_turn(settings, coding=True, plan_suggested=True, read_only=True) is None
    off = SimpleNamespace(agent=SimpleNamespace(plan_gate=False, untested_edits_limit=0, missing_library_gate=False))
    assert procedure_gates.for_turn(off, coding=True, plan_suggested=True, read_only=False) is None


def test_a_request_for_agents_and_the_network_gets_them_named():
    text = ("PREPARA UN PROGRAMMA ... procedi con ordine usa gli agenti adatti e quando occorre cerca "
            "in rete.  poi consegna")
    notes = procedure_gates.request_notes(text, {"delegate_task", "delegate_parallel", "web_search"})
    assert len(notes) == 2 and "delegate_parallel / delegate_task" in notes[0] and "web_search" in notes[1]
    assert procedure_gates.request_notes(text, {"read_file"}) == []
    assert procedure_gates.request_notes("correggi il bug in parser.py", {"delegate_task", "web_search"}) == []


# --------------------------------------------------------------------------- layout, report, claims

def test_an_empty_same_named_folder_is_reported(tmp_path):
    for folder in ("src/mcp", "src/schemas", "src/core", "mcp", "schemas", "tests/core", "outputs"):
        (tmp_path / folder).mkdir(parents=True)
    note = duplicate_note(tmp_path)
    assert "mcp/ (empty), src/mcp/ (empty)" in note and "schemas/" in note and "core" not in note
    assert creates_folders('mkdir -p "/x/GARDEN_APP/"{src,tests}') and not creates_folders("ls mkdir_notes")


def test_the_step_limit_report_is_built_on_the_facts(tmp_path):
    loop = SimpleNamespace(
        _ctx=SimpleNamespace(code_root=tmp_path), modified_files=[tmp_path / "src/core/shape_counter.py"],
        tool_log=[("write_file", True), ("run_tests", False), ("edit_file", True), ("install_package", False)],
        tool_outputs=["File created", "Tests (pytest): THERE ARE FAILURES - 0 passed, 29 failed\n"
                      "ModuleNotFoundError: No module named 'torch'", "ok", "Exit code: -1\nDownloading torch"],
        procedure=SimpleNamespace(missing={"x": {"ultralytics"}}))
    facts = coding_close.facts(loop)
    assert facts[0] == "- Files changed in this turn: src/core/shape_counter.py"
    assert "Last test run: FAILED - Tests (pytest): THERE ARE FAILURES - 0 passed, 29 failed" in facts[1]
    assert "No module named 'torch'" in facts[1] and "1 edits made after it" in facts[1]
    assert facts[2] == "- Last failed call: install_package: Exit code: -1"
    assert "ultralytics" in facts[3]
    request = coding_close.report_request(loop)
    assert "NOT finished" in request and "never 'complete'" in request
    assert coding_close.fallback("Limit reached.", loop).startswith("Limit reached.\n\n- Files changed")


def test_a_work_declared_complete_is_checked():
    claims = extract_claims("**Stato attuale:**\n- Codice scritto: ✅ Completo e strutturato modularmente\n"
                            "- Test: ❌ Fallenti a causa delle dipendenze mancanti")
    assert [c.kind for c in claims] == ["complete"]
    evidence = SimpleNamespace(last_run=None, verified_after_last_change=False, tests_run=False, edits=0,
                               empty_runs=0, regressions=[])
    assert judge(claims[0], evidence).status == "unsupported"
    assert extract_claims("Creo un sistema completo di book lending.") == []
    assert extract_claims("Non è ancora completo.") == []


def test_the_bigger_model_keeps_the_chat_language():
    note = escalation.handoff_note("qwen3.5:9b", "- run_tests -> FAILED", "", "it")
    assert "language of the chat (Italian)" in note
    assert "language of the chat" not in escalation.handoff_note("qwen3.5:9b", "- x")


# --------------------------------------------------------------------------- the next turn

class FakeStore:
    def __init__(self, runs, states):
        self._runs, self._states = runs, states

    def runs(self, conversation_id):
        return self._runs

    def state(self, run_id):
        return self._states.get(run_id, {})


def test_a_question_after_an_unfinished_run_gets_its_facts():
    from engine.coding.turn.work_question import facts_note
    store = FakeStore([{"id": "r1", "coding": 1, "status": "step_limit"}, {"id": "r2", "coding": 1, "status": "running"}],
                      {"r1": {"closing_facts": ["- Last test run: FAILED - 0 passed, 14 failed"]}})
    note = facts_note(SimpleNamespace(task_store=store), "c")
    assert "stopped at its step limit, NOT finished" in note and "0 passed, 14 failed" in note
    assert "Never call the work complete" in note
    done = FakeStore([{"id": "r1", "coding": 1, "status": "finished"}],
                     {"r1": {"closing_facts": ["- Last test run: passed - 5 passed"]}})
    assert facts_note(SimpleNamespace(task_store=done), "c") == ""
    assert facts_note(SimpleNamespace(), "c") == ""


@pytest.mark.asyncio
async def test_no_investigation_offer_at_the_wall_of_a_coding_turn():
    from engine.agents.modes import investigation_turn

    finished = []

    async def finish(text):
        finished.append(text)

    def turn(coding):
        loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True, coding=coding), stop_reason="step_limit",
                               _closed_by_time=False, _finish_with=finish)
        return SimpleNamespace(loop=loop, conversation_id="c", request=SimpleNamespace(language="it", autonomous=False),
                               investigation=None, user_text="COMINCIA A SCRIVERE UN PROGRAMMA MODULARE",
                               plan_turn=False)
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(investigation=True,
                                                                               investigation_suggest=True)),
                               investigations=SimpleNamespace(suggest_once=lambda cid: True, get=lambda cid: None))
    await investigation_turn.after_turn(services, turn(coding=True))
    assert finished == []
    await investigation_turn.after_turn(services, turn(coding=False))
    assert len(finished) == 1


def test_a_message_sent_during_the_turn_is_confirmed_and_its_rule_kept():
    from engine.agents.loop import turn_notices
    mixin = next(value for value in vars(turn_notices).values()
                 if isinstance(value, type) and hasattr(value, "_note_delivered_messages"))
    notes = []
    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True), add_note=notes.append,
                           _on_safe_point=SimpleNamespace(user_delivered=1, rule_notes=["[Rule saved: Italian]"]))
    mixin._note_delivered_messages(loop)
    assert "confirm it in one short line" in notes[0] and notes[1] == "[Rule saved: Italian]"
    notes.clear()
    loop._on_safe_point = SimpleNamespace(user_delivered=0, rule_notes=[])      # only a message from another chat
    mixin._note_delivered_messages(loop)
    assert notes == []
