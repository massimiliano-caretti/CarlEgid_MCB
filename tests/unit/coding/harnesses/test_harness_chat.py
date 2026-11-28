"""
delegate_to_harness inside a real chat (ChatRunner, scripted model, a fake harness program): asked every time, run in
the open project, its summary and diff reach the next model call and the chat, its key revoked, a denied second
call runs nothing; the live progress, a new file's diff, a workspace inside a repository, and the local aliases
the harnesses call are all served by CarlEgid's own llama-server.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.coding.harnesses.opencode import OpenCodeHarness
from engine.coding.harnesses.progress import ProgressTicker, describe
from engine.coding.harnesses.runner import before_run, changes
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

# A stand-in for `opencode run --format json`: needs its config and key, fixes calc.py, adds a test, prints events
FAKE = r'''
import json, os, sys
assert os.path.isfile(os.environ["OPENCODE_CONFIG"]), "config missing"
assert os.environ.get("CARLEGID_HARNESS_API_KEY"), "key missing"
open("calc.py", "w").write("def div(a, b):\n    return a / b if b else 0\n")
open("test_calc.py", "w").write("from calc import div\n\ndef test_zero():\n    assert div(1, 0) == 0\n")
for event in ({"type": "step_start"}, {"type": "tool_use", "part": {"tool": "edit"}},
              {"type": "text", "part": {"text": "Division by zero now returns 0."}},
              {"type": "step_finish", "part": {"tokens": {"input": 200, "output": 40}}}):
    print(json.dumps(event), flush=True)
'''


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


def _project(tmp_path: Path) -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    (repo / "calc.py").write_text("def div(a, b):\n    return a / b\n")
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "start")
    return repo


def _fake(tmp_path: Path) -> Path:
    program = tmp_path / "bin" / "opencode"
    program.parent.mkdir()
    program.write_text(f"#!{sys.executable}\n{FAKE}")
    program.chmod(0o755)
    return program


# --------------------------------------------------------------------------- #
# Two turns through the ChatRunner
# --------------------------------------------------------------------------- #

def test_two_turns_asked_run_shown_then_denied(services, tmp_path):
    repo, program = _project(tmp_path), _fake(tmp_path)
    services.settings.coding_harnesses = replace(services.settings.coding_harnesses, enabled=True,
                                                 binaries={"opencode": str(program)}, timeout_s=120)
    runner = ChatRunner(services)                                     # registers the tool (switched on)
    tool = services.tools.get("delegate_to_harness")
    task = {"task": "Make div return 0 when b is 0 and add a test", "harness": "opencode"}
    scripted = offline(services, [[call_chunk(tool.name, task)], [final_chunk("OpenCode fixed div and added a test.")],
                                  [call_chunk(tool.name, {"task": "Also handle negative numbers"})],
                                  [final_chunk("Not delegated: you said no.")]], [tool])
    chat = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(chat["id"], code_folder=str(repo))
    asked: list[dict] = []
    answers = iter(["allow_once", "deny"])

    def answer(event):
        asked.append(event)
        services.permissions.resolve(event["request_id"], next(answers))

    def turn(message):
        return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message=message, model=MODEL, language="en")), on_permission=answer))

    first = turn("fix the division with OpenCode")
    shown = next(e for e in first if e["type"] == "tool_result")
    assert shown["ok"], shown["output"]
    assert "opencode (qwen3.8:27b-opencode) finished" in shown["output"] and "calc.py" in shown["output"]
    assert "+    return a / b if b else 0" in shown["output"]                 # the tracked file's diff
    assert "+++ b/test_calc.py" in shown["output"]                           # the new file as an added diff
    assert "Division by zero now returns 0." in shown["output"]
    statuses = [e.get("text") or e.get("message") or "" for e in first if e["type"] == "status"]
    assert any("opencode" in str(text) for text in statuses)
    assert (repo / "calc.py").read_text().endswith("if b else 0\n")
    # The next model call sees the run's summary and diff
    seen = "\n".join(str(m.get("content")) for m in scripted.calls[1] if m["role"] == "tool")
    assert "files changed" in seen and "return a / b if b else 0" in seen
    # The one-day key of the run is gone
    assert not [k for k in services.api_keys.list(None) if "coding harness" in str(k.get("name"))]

    before = (repo / "calc.py").read_text()
    second = turn("now also negative numbers")
    assert [e["tool"] for e in asked] == [tool.name] * 2 and "negative" in asked[1]["summary"]  # asked each time
    refused = next(e for e in second if e["type"] == "tool_result")
    assert not refused["ok"] and (repo / "calc.py").read_text() == before
    stored = [m for m in services.conversations.list_messages(chat["id"]) if m["role"] == "tool"]
    assert len(stored) == 2 and "files changed" in stored[0]["content"]


def test_registered_only_when_switched_on_and_offered_by_name(services):
    from engine.tools.code.harness_delegation import register_harness_tool

    assert not register_harness_tool(services) and services.tools.get("delegate_to_harness") is None
    services.settings.coding_harnesses = replace(services.settings.coding_harnesses, enabled=True)
    assert register_harness_tool(services) and services.tools.get("delegate_to_harness") is not None
    offered = services.tool_selector.optional_keyword_tools
    for text in ("fallo con opencode", "do it with pi", "use the hermes agent", "hand it to a harness"):
        assert offered(text) == ["delegate_to_harness"], text
    for text in ("area with pi = 3.14", "moltiplica con pi greco", "the pi of 2 digits", "open the code folder"):
        assert offered(text) == [], text


# --------------------------------------------------------------------------- #
# Pieces: progress, the diff of new files, a workspace inside a repository
# --------------------------------------------------------------------------- #

def test_progress_is_throttled_and_names_the_events():
    sent: list[str] = []
    now = [0.0]

    async def send(text):
        sent.append(text)

    async def scenario():
        ticker = ProgressTicker("opencode", send, interval_s=2.0, clock=lambda: now[0])
        ticker.feed(b'{"type":"step_start"}\n{"type":"tool_use","part":{"tool":"bash"}}\n{"type":"te')
        now[0] = 1.0
        ticker.feed(b'xt"}\n')                                       # inside the interval: counted, not sent
        now[0] = 3.0
        ticker.feed(b"plain log line\n")
        await ticker.close()
        return ticker
    ticker = asyncio.run(scenario())
    assert sent == ["opencode: 2 event(s), last tool_use, tool bash", "opencode: 4 event(s), last plain log line"]
    assert ticker.events == 4 and describe("   ") == ""


def test_a_workspace_inside_a_repository_reports_its_own_changes(tmp_path):
    repo = _project(tmp_path)
    sub = repo / "pkg"
    sub.mkdir()
    (sub / "mod.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "pkg")
    (repo / "calc.py").write_text("dirty = True\n")                      # dirty before, untouched by the run
    start = before_run(sub)
    (sub / "mod.py").write_text("x = 2\n")
    (sub / "new.py").write_text("y = 1\n")
    files, diff = changes(sub, start, 12000)
    assert files == ["pkg/mod.py", "pkg/new.py"]
    assert "+x = 2" in diff and "+++ b/pkg/new.py" in diff and "dirty" not in diff


def test_every_alias_the_harnesses_call_is_served_by_carlegids_own_server(tmp_path):
    from engine.api.compat.local_forward import is_local_alias
    from engine.core.settings.coding_harnesses import CodingHarnessesSettings
    from engine.core.settings import LlamaCppSettings
    from engine.llm.backends import llamacpp as lb
    from engine.llm.backends.llamacpp.local_models import local_aliases, parse_local_models

    adapters = {name: str(tmp_path / f"{name}.gguf") for name in ("pi", "opencode", "hermes")}
    local = {"qwen3.8:27b": {"gguf": str(tmp_path / "m.gguf"), "adapters": adapters, "default_adapter": "opencode"}}
    names = list(local_aliases(parse_local_models(local)))
    assert names == ["qwen3.8:27b", "qwen3.8:27b-pi", "qwen3.8:27b-opencode", "qwen3.8:27b-hermes", "qwen3.8:27b-base"]
    stub = SimpleNamespace(gpu=None, dispatch=None)
    backend = lb.LlamaCppBackend(replace(LlamaCppSettings(), binary="", local_models=local), stub, tmp_path / "data",
                                 default_context=4096, which=lambda name: None)
    services = SimpleNamespace(llamacpp=backend)
    assert all(backend.handles(name) and is_local_alias(services, name) for name in names)
    assert set(CodingHarnessesSettings().models.values()) <= set(names)
    assert not backend.handles("qwen3.8:27b-other") and not is_local_alias(services, "qwen3.8:27b-other")
    assert OpenCodeHarness().name in CodingHarnessesSettings().models
