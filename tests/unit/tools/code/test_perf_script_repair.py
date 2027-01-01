"""
Failed run_python scripts repaired with edits instead of rewrites (agent.script_repair_by_edit, engine/tools/code/script_repair.py):
  - the `edits` argument is applied to the chat's last script (the newest file run_python saved), all or none;
  - the edits become the full code BEFORE the permission checks (expand_arguments in the agent loop), while the
    call stored in the conversation keeps what the model wrote (prompt cache);
  - a failed run ends with the edits hint; a failed near-copy rewrite says so;
  - off: the tool's schema is byte-identical to before and nothing is added to its results.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.code import script_repair
from engine.tools.code.execution import RunPythonTool
from engine.tools.framework.tool_variants import sync_tool_variants

ORIGINAL_SCHEMA = json.dumps(RunPythonTool().schema(), sort_keys=True)


def make_context(services, conversation_id: str = "repair"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.fixture()
def agent_services(services, monkeypatch):
    monkeypatch.setattr(services.settings.agent, "python_executable", sys.executable)
    return services


def write_script(folder: Path, name: str, text: str, age: float = 0.0) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


# --------------------------------------------------------------------------- #
# The module
# --------------------------------------------------------------------------- #

def test_last_script_is_the_newest_run_python_file(tmp_path):
    scripts = tmp_path / "scripts"
    write_script(scripts, "20261011_100000_old.py", "a = 1\n", age=60)
    newest = write_script(scripts, "20261011_100100_clean_data_2.py", "b = 2\n", age=10)
    write_script(scripts, "notes.py", "c = 3\n")                       # not saved by run_python: ignored
    write_script(scripts, "last_tests.xml", "<x/>")
    assert script_repair.last_script(tmp_path) == newest
    assert script_repair.script_stem(newest) == "clean_data"
    assert script_repair.last_script(tmp_path / "missing") is None


def test_expand_applies_the_edits_all_or_none(tmp_path):
    source = write_script(tmp_path / "scripts", "20261011_100000_report.py", "import csv\nprint(totl)\nprint('end')\n")
    call = {"edits": [{"old_text": "print(totl)", "new_text": "print(total)"}]}
    expanded = script_repair.expand(call, tmp_path)
    assert expanded is not call and "edits" in call and "code" not in call         # the model's call is untouched
    assert expanded["code"] == "import csv\nprint(total)\nprint('end')\n"
    assert expanded["filename"] == "report.py" and expanded[script_repair.SOURCE_KEY] == source.name
    assert not script_repair.wants_repair(expanded)                                   # expanded once, never twice

    bad = script_repair.expand({"edits": [{"old_text": "print(totl)", "new_text": "print(total)"},
                                          {"old_text": "not in the script", "new_text": "x"}]}, tmp_path)
    assert "edit 2 of 2" in bad[script_repair.ERROR_KEY] and source.name in bad[script_repair.ERROR_KEY]
    assert source.read_text() == "import csv\nprint(totl)\nprint('end')\n"           # the script is never changed

    assert "no earlier script" in script_repair.expand(call, tmp_path / "empty")[script_repair.ERROR_KEY]
    plain = {"code": "print(1)", "edits": [{"old_text": "a", "new_text": "b"}]}
    assert script_repair.expand(plain, tmp_path) is plain                              # code wins over edits


def test_near_copy_is_measured_by_lines():
    script = "".join(f"value_{i} = compute({i})\n" for i in range(40))
    assert script_repair.near_copy(script, script.replace("compute(3)", "compute(30)"))
    assert not script_repair.near_copy(script, "".join(f"other_{i} = {i}\n" for i in range(40)))
    assert not script_repair.near_copy("a = 1\n", "a = 1\n")                           # short scripts: never flagged


# --------------------------------------------------------------------------- #
# The tool: schema on / off
# --------------------------------------------------------------------------- #

def test_schema_off_is_byte_identical_and_on_adds_only_edits_and_path(services):
    tool = services.tools.get("run_python")
    services.settings.agent.script_repair_by_edit = False
    sync_tool_variants(services)
    assert json.dumps(tool.schema(), sort_keys=True) == ORIGINAL_SCHEMA and tool.repair_edits is False
    services.settings.agent.script_repair_by_edit = True
    sync_tool_variants(services)
    on = tool.schema()["function"]["parameters"]
    assert set(on["properties"]) - set(RunPythonTool.input_schema["properties"]) == {"edits", "path"}
    assert on["required"] == [] and RunPythonTool.input_schema["required"] == ["code"]     # the class is never mutated
    added = len(json.dumps(tool.schema())) - len(ORIGINAL_SCHEMA)
    assert added < 400                                                                # ~100 tokens of definition
    services.settings.agent.script_repair_by_edit = False
    sync_tool_variants(services)
    assert json.dumps(tool.schema(), sort_keys=True) == ORIGINAL_SCHEMA


def test_failed_script_is_fixed_with_edits_and_runs_again(agent_services):
    tool = RunPythonTool()
    tool.set_repair_edits(True)
    context = make_context(agent_services)
    code = "values = [1, 2, 3]\nprint('total', sum(valuez))\n"
    first = asyncio.run(tool.run({"code": code, "filename": "totals.py"}, context))
    assert not first.ok and "NameError" in first.output
    assert "run_python(edits=" in first.output and "totals.py" in first.output

    fixed = asyncio.run(tool.run({"edits": [{"old_text": "sum(valuez)", "new_text": "sum(values)"}]}, context))
    assert fixed.ok, fixed.output
    assert "Script fixed with 1 edit(s)" in fixed.output and "total 6" in fixed.output
    scripts = sorted((context.workspace / "scripts").glob("*_totals*.py"))
    assert len(scripts) == 2                                                          # the failed one is kept
    assert "sum(valuez)" in scripts[0].read_text() + scripts[1].read_text()

    wrong = asyncio.run(tool.run({"edits": [{"old_text": "not there", "new_text": "x"}]}, context))
    assert not wrong.ok and "edit 1 of 1" in wrong.output


def test_failed_near_copy_rewrite_is_told_to_use_edits(agent_services):
    tool = RunPythonTool()
    tool.set_repair_edits(True)
    context = make_context(agent_services, "repair-copy")
    body = "".join(f"step_{i} = {i} * 2\n" for i in range(30))
    asyncio.run(tool.run({"code": body + "print(missing_a)\n", "filename": "steps.py"}, context))
    again = asyncio.run(tool.run({"code": body + "print(missing_b)\n", "filename": "steps.py"}, context))
    assert not again.ok and "repeated most of the previous one" in again.output


def test_off_adds_nothing_to_the_result(agent_services):
    tool = RunPythonTool()                                   # repair_edits False: the old tool
    context = make_context(agent_services, "repair-off")
    failed = asyncio.run(tool.run({"code": "print(nothing_here)\n"}, context))
    assert not failed.ok and "run_python(edits=" not in failed.output
    ignored = asyncio.run(tool.run({"edits": [{"old_text": "a", "new_text": "b"}]}, context))
    assert not ignored.ok and ignored.output == "ERROR: empty code"                   # exactly as before


# --------------------------------------------------------------------------- #
# The agent loop: expanded before the checks, the stored call unchanged
# --------------------------------------------------------------------------- #

class ScriptedOllama:
    def __init__(self, steps):
        self.steps, self.requests = steps, []
        self.gpu = SimpleNamespace(generation_busy=False)

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        message = self.steps[min(len(self.requests), len(self.steps)) - 1]
        yield {"message": message, "done": True, "prompt_eval_count": 0, "eval_count": 0, "done_reason": "stop"}

    async def list_running(self):
        return []


def test_loop_runs_the_expanded_script_and_keeps_the_models_call(services, monkeypatch):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import PersistentTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext, ToolResult

    services.settings.agent.script_repair_by_edit = True
    services.settings.agent.first_token_warning_s = 0
    sync_tool_variants(services)
    edits = [{"old_text": "sum(valuez)", "new_text": "sum(values)"}]
    fake = ScriptedOllama([
        {"content": "", "tool_calls": [{"function": {"name": "run_python", "arguments": {"edits": edits}}}]},
        {"content": "Fixed: the total is 6."},
    ])
    services.ollama = fake
    conversation = services.conversations.create_conversation()
    executed = []

    async def fake_run(self, call):
        executed.append(copy.deepcopy(call["arguments"]))
        return ToolResult("Exit code: 0\n--- output ---\ntotal 6"), False

    monkeypatch.setattr(AgentLoop, "_run_tool_safely", fake_run)

    async def emit(event):
        return None

    async def build_prompt():
        return PromptParts("You are an agent.", "[Context of the turn] none")

    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    write_script(context.workspace / "scripts", "20261011_100000_totals.py", "values = [1, 2, 3]\nprint(sum(valuez))\n")
    services.conversations.add_message(conversation["id"], "user", "Compute the total")
    model = ModelInfo(name="coder:30b", capabilities=["tools"], context_length=16384)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("run_python")], max_steps=4),
                     PersistentTranscript(services, conversation["id"]), context, build_prompt)
    final = asyncio.run(loop.run())
    assert final.startswith("Fixed")
    # The permission checks and the tool saw the full fixed script
    assert executed and executed[0]["code"] == "values = [1, 2, 3]\nprint(sum(values))\n"
    # The history sent back to the model keeps the call as the model wrote it (prompt cache contract)
    second = fake.requests[1]["messages"]
    calls = [c for m in second if m["role"] == "assistant" for c in m.get("tool_calls") or []]
    assert calls[0]["function"]["arguments"] == {"edits": edits}
    assert "edits" in json.dumps(fake.requests[0]["tools"])
    services.settings.agent.script_repair_by_edit = False
    sync_tool_variants(services)



# --------------------------------------------------------------------------- #
# run_python(path=...): a script just written is not typed again (G12, v2 task 12: 1,357 then 1,350 chars)
# --------------------------------------------------------------------------- #

def test_a_written_file_runs_by_path_with_its_neighbours_importable(agent_services):
    tool = RunPythonTool()
    tool.set_repair_edits(True)
    context = make_context(agent_services)
    write_script(context.workspace / "scratch", "helper_mod.py", "VALUE = 41\n")
    write_script(context.workspace / "scratch", "probe.py", "import helper_mod\nprint(helper_mod.VALUE + 1)\n")
    result = asyncio.run(tool.run({"path": "scratch/probe.py"}, context))
    assert result.ok and "42" in result.output


def test_the_permission_checks_see_the_file_code(agent_services):
    context = make_context(agent_services)
    write_script(context.workspace / "scratch", "probe.py", "print('x')\n")
    expanded = script_repair.expand_call({"path": "scratch/probe.py"}, context)
    assert expanded["code"] == "print('x')\n" and expanded["filename"] == "probe.py"


@pytest.mark.parametrize("raw", ["/etc/hostname", "scratch/notes.txt", "scratch/missing.py"])
def test_a_path_call_refuses_what_is_no_script_of_the_chat(agent_services, raw):
    context = make_context(agent_services)
    write_script(context.workspace / "scratch", "notes.txt", "x")
    tool = RunPythonTool()
    tool.set_repair_edits(True)
    result = asyncio.run(tool.run({"path": raw}, context))
    assert not result.ok and raw in result.output


def test_a_successful_near_copy_is_told_too(agent_services):
    tool = RunPythonTool()
    tool.set_repair_edits(True)
    context = make_context(agent_services)
    code = "".join(f"value_{i} = {i}\n" for i in range(20))
    asyncio.run(tool.run({"code": code}, context))
    time.sleep(0.01)
    assert script_repair.REPEAT_HINT in asyncio.run(tool.run({"code": code + "print(value_3)\n"}, context)).output


def test_the_result_names_the_script_by_a_short_path(agent_services):
    """G40: every result opened with the long absolute path of the chat folder."""
    agent_services.settings.agent.coding_compact_results = False     # on, a script that worked names no path at all
    context = make_context(agent_services)
    output = asyncio.run(RunPythonTool().run({"code": "print(1)\n"}, context)).output
    assert output.startswith("Script saved in: scripts/") and str(context.workspace) not in output.splitlines()[0]


def test_only_a_failed_script_names_its_path_in_compact_results(agent_services):
    agent_services.settings.agent.coding_compact_results = True
    context = make_context(agent_services)
    assert "Script saved in" not in asyncio.run(RunPythonTool().run({"code": "print(1)\n"}, context)).output
    assert "Script saved in: scripts/" in asyncio.run(RunPythonTool().run({"code": "raise ValueError\n"}, context)).output
