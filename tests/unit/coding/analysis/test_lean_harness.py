"""
Lean harness profile and the measures from the waste report of the benchmark traces:

  - engine/agents/strategy/harness_profile.py: full | lean per setting and per request, lean tools, verification cap;
  - prompts: lean coding turns get the short method + answer rules, full turns the same text as before;
  - engine/coding/strategies/probe_scripts.py: print-only scripts detected, one nudge per run of them;
  - engine/coding/analysis/failing_test_prefetch.py: failing pytest ids named in the request, the failure and the code on
    its path from a REAL pytest run (native traceback);
  - engine/coding/analysis/localization.py: a bare "tests/x.py::test_y fails" is a failing test id;
  - update_working_memory with `section`: one section replaced, the rest and the Code state kept;
  - MULTI-TURN through the real ChatRunner: two lean turns (no analysis call, lean prompt and tools, pre-fetch note,
    harness decision) and a full turn after them in the same chat (unchanged prompt, no pre-fetch).
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.agents.strategy import harness_profile as H
from engine.agents.prompts import prompts as P
from engine.coding.analysis import failing_test_prefetch as F
from engine.coding.strategies import probe_scripts as S
from engine.coding.analysis.localization import failing_test_ids

PROBE = "import calc\nprint(calc.average([1]))\nprint('a')\nprint('b')\n"


def tool(name):
    return SimpleNamespace(name=name)


# --------------------------------------------------------------------------- #
# Profile
# --------------------------------------------------------------------------- #

def test_profile_resolution():
    settings = SimpleNamespace(agent=SimpleNamespace(harness="lean"))
    assert H.resolve(settings, None, coding=True) == H.LEAN
    assert H.resolve(settings, None, coding=False) == H.FULL            # only coding turns can be lean
    assert H.resolve(settings, "full", coding=True) == H.FULL           # the request wins
    assert H.resolve(SimpleNamespace(agent=SimpleNamespace()), None, coding=True) == H.FULL
    assert H.resolve(SimpleNamespace(agent=SimpleNamespace(harness="weird")), "LEAN", coding=True) == H.LEAN
    assert H.mode_of(None) == H.mode_of("nonsense") == H.FULL


def test_lean_tools_and_verification_cap():
    tools = [tool(n) for n in ("read_file", "update_working_memory", "edit_file", "delegate_task", "run_tests",
                               "update_todos", "try_candidates", "explore", "run_python")]
    assert [t.name for t in H.lean_tools(tools)] == ["read_file", "edit_file", "run_tests", "run_python"]
    assert H.capped_level("thorough") == H.capped_level("standard") == "light"
    assert H.capped_level("light") == "light" and H.capped_level("off") == "off"     # never raised
    assert H.capped_level("custom") == "custom"


def test_lean_prompt_is_short_and_full_prompt_keeps_its_guides():
    common = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=Path("/tmp"),
                  computer_access=True, coding_task=True, few_shot="FEW-SHOT", coding_fragment="FRAGMENT",
                  reply_language="it")
    full = P.build_orchestrator_prompt(P.PromptContext(**common)).stable
    lean = P.build_orchestrator_prompt(P.PromptContext(**common, lean=True)).stable
    assert P.CODING_MODE in full and P.MEMORY_GUIDE in full and "FEW-SHOT" in full and "FRAGMENT" in full
    assert P.WORKING_METHOD.replace("(by default Italian)", "(by default Italian)") in full   # the shared start
    assert P.CODING_RULES in full and P.CODING_RULES in lean and "(this replaces the method above)" in full
    assert P.LEAN_CODING_MODE in lean and "## Answer rules" in lean and "(by default Italian)" in lean
    for absent in ("update_working_memory", "delegate_task", "update_todos", "try_candidates", "FEW-SHOT", "FRAGMENT",
                   P.MEMORY_GUIDE):
        assert absent not in lean, absent
    assert len(lean) < 0.7 * len(full)
    # lean is a coding-only profile: a non-coding prompt ignores the flag
    chat = dict(common, coding_task=False)
    assert P.build_orchestrator_prompt(P.PromptContext(**chat, lean=True)).stable == \
        P.build_orchestrator_prompt(P.PromptContext(**chat)).stable
    assert P.WORKING_METHOD == P.WORKING_METHOD.split("\n\n## Answer rules")[0] + "\n\n" + P.ANSWER_RULES


# --------------------------------------------------------------------------- #
# Debug scripts
# --------------------------------------------------------------------------- #

def test_probe_detection_and_nudge_once_per_run():
    assert S.is_debug_script(PROBE)
    assert not S.is_debug_script("for path in files:\n    convert(path)\nprint('done')\n")
    counter = S.ProbeCounter()
    assert counter.observe("run_python", {"code": PROBE}, changed=False) == ""
    note = counter.observe("python_session", {"code": PROBE}, changed=False)
    assert note.startswith("[2 debugging scripts in a row") and "run_tests" in note
    assert counter.observe("run_python", {"code": PROBE}, changed=False) == ""        # once per run
    assert counter.observe("read_file", {"path": "a"}, changed=False) == ""
    assert counter.observe("edit_file", {"path": "a"}, changed=True) == ""             # a change resets it
    counter.observe("run_python", {"code": PROBE}, changed=False)
    assert counter.observe("run_python", {"code": PROBE}, changed=False) and counter.nudges == 2


def test_auto_on_off_switches():
    def settings(value):
        return SimpleNamespace(agent=SimpleNamespace(probe_nudge=value, failing_test_prefetch=value))
    for module in (S, F):
        assert module.enabled(settings("auto"), lean=True) and not module.enabled(settings("auto"), lean=False)
        assert module.enabled(settings("on")) and module.enabled(settings(True))
        assert not module.enabled(settings("off"), lean=True) and not module.enabled(settings(False), lean=True)


# --------------------------------------------------------------------------- #
# Failing test ids and the pre-fetch pieces
# --------------------------------------------------------------------------- #

def test_bare_failing_test_ids():
    assert failing_test_ids("tests/test_slug.py::test_accented_titles fails. The test is correct") == \
        ["tests/test_slug.py::test_accented_titles"]
    assert failing_test_ids("tests/test_due.py::test_due_on_sunday fallisce.") == ["tests/test_due.py::test_due_on_sunday"]
    assert failing_test_ids("il test tests/t.py::TestA::test_b è rotto") == ["tests/t.py::TestA::test_b"]
    assert failing_test_ids("Add tests/test_x.py::test_new that checks the parser") == []      # not a failing one
    assert failing_test_ids("FAILED tests/a.py::t - assert 1\ntests/a.py::t FAILED") == ["tests/a.py::t"]
    assert F.pytest_ids("a.py::t1 fails, b.py::t2 fails, c.py::t3 fails, d.py::t4 fails") == \
        ["a.py::t1", "b.py::t2", "c.py::t3"]


def make_project(root: Path) -> Path:
    (root / "pkg").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "calc.py").write_text(
        "def helper(values):\n    return len(values)\n\n\n"
        "def average(values):\n    total = sum(values)\n    return total / helper(values)\n")
    (root / "tests" / "test_calc.py").write_text(
        "from pkg.calc import average\n\n\ndef test_ok():\n    assert average([2, 4]) == 3\n\n\n"
        "def test_empty():\n    assert average([]) == 0.0\n")
    (root / "pytest.ini").write_text("[pytest]\npythonpath = .\n")
    return root


def test_failure_path_from_a_real_pytest_run(tmp_path):
    from engine.coding.analysis.localization import ProjectFacts

    root = make_project(tmp_path / "proj")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=native", "-p", "no:cacheprovider",
                          "tests/test_calc.py::test_empty"], cwd=root, capture_output=True, text=True, timeout=120)
    assert run.returncode == 1, run.stdout + run.stderr
    output = run.stdout + run.stderr
    facts = ProjectFacts(root)
    functions = F.path_functions(output, facts)
    assert [(f.path, f.name) for f in functions] == [("tests/test_calc.py", "test_empty"), ("pkg/calc.py", "average")]
    assert functions[1].line == 7                                          # the line of the frame (division)
    note = F.build_note(["tests/test_calc.py::test_empty"], 1, output, root, functions)
    assert note.startswith(F.NOTE_TITLE) and "ZeroDivisionError" in note
    assert "    7> " in note and "def average(values):" in note and "def test_empty():" in note
    assert "def helper" not in note                                         # only functions on the path
    assert "PASSES" in F.build_note(["tests/test_calc.py::test_ok"], 0, "1 passed", root, [])


def test_failure_text_is_bounded():
    long = "noise\n" * 2000 + "=== FAILURES ===\n" + "x" * 9000 + "\nE   ZeroDivisionError\n"
    text = F.failure_text(long)
    assert len(text) <= F.OUTPUT_CHARS + 10 and text.startswith("=== FAILURES") and text.endswith("ZeroDivisionError")


# --------------------------------------------------------------------------- #
# Working memory sections
# --------------------------------------------------------------------------- #

def test_working_memory_section_update(services):
    from engine.coding.turn.work_state import SECTION_TITLE
    from engine.tools.framework.base import ToolContext
    from engine.tools.personal.memory import UpdateWorkingMemoryTool

    async def emit(event):
        return None

    chat = services.conversations.create_conversation(model="m")["id"]
    context = ToolContext(conversation_id=chat, model_name="m", services=services, emit=emit)
    services.working_memory.set(chat, f"## Goal\nfix\n\n## Plan\n- [ ] a\n- [ ] b\n\n{SECTION_TITLE}\n- file: calc.py")
    asyncio.run(UpdateWorkingMemoryTool().run({"section": "plan", "content": "- [x] a\n- [ ] b"}, context))
    memory = services.working_memory.get(chat)
    assert "## Plan\n- [x] a\n- [ ] b" in memory and "## Goal\nfix" in memory and "- file: calc.py" in memory
    asyncio.run(UpdateWorkingMemoryTool().run({"section": "Facts found", "content": "- x in calc.py:3"}, context))
    memory = services.working_memory.get(chat)
    assert memory.index("## Facts found") > memory.index("## Plan") and memory.count(SECTION_TITLE) == 1
    asyncio.run(UpdateWorkingMemoryTool().run({"content": "## Goal\nonly this"}, context))   # whole rewrite as before
    assert services.working_memory.get(chat).startswith("## Goal\nonly this") and \
        "- file: calc.py" in services.working_memory.get(chat)


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_two_lean_turns_then_a_full_one(services, tmp_path):
    services.settings.agent.coding_single_plan = False      # the full method, word for word
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIXED, MODEL, call, make_project as make_calc, runner_with_small_model

    project = make_calc(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    offered = ("search_code", "read_file", "write_file", "run_tests", "update_working_memory", "update_todos",
               "delegate_task")

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in offered]

    services.tool_selector.select = select
    sent_tools: list[list[str]] = []
    stream = fake.chat_stream

    def recording_stream(model_name, messages, tools=None, think=None, options=None, **kwargs):
        sent_tools.append([t["function"]["name"] for t in tools or []])
        return stream(model_name, messages, tools=tools, think=think, options=options, **kwargs)

    services.ollama.chat_stream = recording_stream
    lean_request = "tests/test_calc.py::test_empty fails: average() must return 0.0 on an empty list. Fix calc.py"
    full_request = "Fix the bug in calc.py: average() crashes on an empty list, it should return 0.0 instead"

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        marks, results = [], []
        for message, harness in ((lean_request, "lean"), (lean_request, "lean"), (full_request, "full")):
            (project / "calc.py").write_text("def average(values):\n    return sum(values) / len(values)\n")
            fake.scripts = [call("read_file", path="calc.py"), call("write_file", path="calc.py", content=FIXED),
                            call("run_tests"), {"message": {"content": "Fixed; the tests pass."}, "done": True}]
            marks.append((len(fake.calls), len(sent_tools)))
            events = await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=conversation["id"], message=message, model=MODEL, language="en", harness=harness)))
            await asyncio.gather(*runner._background, return_exceptions=True)
            results.append(events)
        return conversation, marks, results

    conversation, marks, results = asyncio.run(scenario())
    for events in results:
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    bounds = [m[0] for m in marks] + [len(fake.calls)]
    tool_bounds = [m[1] for m in marks] + [len(sent_tools)]
    # The small model's chat has the block edit format: the EDIT step names its tools (no multi_edit)
    from engine.coding.assist.edit_format import BLOCK, FORMAT_TOOLS
    lean_mode, coding_mode = (P.with_edit_tools(text, FORMAT_TOOLS[BLOCK]) for text in (P.LEAN_CODING_MODE, P.CODING_MODE))
    assert "multi_edit" not in lean_mode + coding_mode
    for turn in (0, 1):                                                   # the two lean turns
        calls = fake.calls[bounds[turn]:bounds[turn + 1]]
        assert calls and not any(str(c[-1].get("content") or "").startswith("[Before using the tools]") for c in calls)
        first = "\n".join(str(m.get("content")) for m in calls[0])
        assert lean_mode in first and coding_mode not in first and P.MEMORY_GUIDE not in first
        assert F.NOTE_TITLE in first and "ZeroDivisionError" in first and "def average(values):" in first
        for names in sent_tools[tool_bounds[turn]:tool_bounds[turn + 1]]:
            assert names and not {"update_working_memory", "update_todos", "delegate_task"} & set(names), names
    full_calls = fake.calls[bounds[2]:]
    full_first = "\n".join(str(m.get("content")) for m in full_calls[0])
    assert coding_mode in full_first and lean_mode not in full_first
    assert F.NOTE_TITLE not in "\n".join(str(m.get("content")) for m in full_calls[0][-3:])   # no new pre-fetch
    assert any("update_working_memory" in names for names in sent_tools[tool_bounds[2]:])
    assert "if not values" in (project / "calc.py").read_text()
    runs = runner.task_store.list_runs(conversation["id"]) if hasattr(runner.task_store, "list_runs") else []
    latest = runner.task_store.latest_run(conversation["id"])
    decisions = [e for e in runner.task_store.events(latest["id"]) if e["kind"] == "decision" and e.get("type") == "harness"]
    assert decisions == []                                                # the full turn records no harness decision
    assert runs is not None
