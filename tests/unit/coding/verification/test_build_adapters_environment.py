"""
Environment facts (engine/coding/workspace/environment.py) and the build adapters in a real chat:

  - environment facts on this machine, version constraints, "newer API than installed" warnings, the environment
    turn note once per chat
  - a MULTI-TURN chat through the real chat runner with a fake model: turn 1 runs the tests of a synthetic Dart
    project with run_tests, turn 2 continues (environment note once per chat, prefix stable)
  - the same fake Dart project through a verification session (impact selection, per-test ids)
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace


from engine.coding.workspace import environment as env
from engine.coding.verification import frameworks as fw

from tests.support.fake_build_tools import fake_tool, write


# --------------------------------------------------------------------------- #
# Environment facts
# --------------------------------------------------------------------------- #

def test_version_constraints():
    assert env.satisfies((18, 19, 1), ">=20") is False
    assert env.satisfies((20, 11, 0), ">=18.0.0") is True
    assert env.satisfies((3, 12, 3), ">=3.10,<4") is True
    assert env.satisfies((3, 9, 1), ">= 3.10") is False
    assert env.satisfies((18, 2, 0), "^18.0.0") is True and env.satisfies((19, 0, 0), "^18") is False
    assert env.satisfies((16, 1, 0), ">=14 <16 || >=18") is False
    assert env.satisfies((20, 0, 0), "18.x || 20.x") is True
    assert env.satisfies((3, 12), "~=3.10") is True and env.satisfies((1, 3, 0), "~1.2.3") is False
    assert env.satisfies((1, 5), "1.0.0 - 2.0.0") is True and env.satisfies((2, 1), "1.0.0 - 2.0.0") is False
    assert env.satisfies((1, 0), "workspace:*") is None


def test_environment_facts_of_a_synthetic_project(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    fake_tool(bin_dir, "node", "print('v18.19.1')\n")
    fake_tool(bin_dir, "npm", "print('10.2.4')\n")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    fw._detection_cache.clear()
    root = write(tmp_path / "web", {
        "package.json": json.dumps({"name": "web", "engines": {"node": ">=20"}, "scripts": {"test": "node --test"},
                                    "dependencies": {"express": "^4.18.0", "left-pad": "^1.3.0"}}),
        "package-lock.json": json.dumps({"packages": {"node_modules/left-pad": {"version": "1.3.0"}}}),
        "node_modules/express/package.json": json.dumps({"version": "4.19.2"}),
        ".nvmrc": "20\n",
        "pyproject.toml": "[project]\nname = 'x'\nrequires-python = '>=3.99'\ndependencies = ['pytest>=7', 'nothere']\n",
        "uv.lock": "version = 1\n[[package]]\nname = 'nothere'\nversion = '2.0.0'\n",
    })
    facts = env.collect_facts(root, sys.executable)
    note = facts.note()
    assert note.startswith(env.NOTE_TITLE)
    assert "Node v18.19.1; project requires engines.node >=20" in note
    assert "express 4.19.2" in note and "left-pad 1.3.0 (locked, not installed)" in note
    assert f"Python {'.'.join(map(str, sys.version_info[:3]))}" in note and "pytest " in note
    assert "nothere 2.0.0 (locked, not installed)" in note
    assert "npm 10.2.4 (package-lock.json)" in note and "uv (uv.lock)" in note
    assert any("engines.node" in w and "v18.19.1" in w for w in facts.warnings)
    assert any("requires-python is >=3.99" in w for w in facts.warnings)
    assert any(".nvmrc" in w for w in facts.warnings)
    assert "Tests: node" in note
    assert env.collect_facts(root, sys.executable) is facts                  # cached
    write(root, {"package.json": json.dumps({"name": "web", "dependencies": {}})})
    os.utime(root / "package.json", (time.time() + 5, time.time() + 5))
    assert env.collect_facts(root, sys.executable) is not facts              # manifest changed: collected again


def test_environment_facts_on_this_machine(tmp_path):
    """Real tools of this machine (whatever is installed): never raises, reports what is missing."""
    root = write(tmp_path / "multi", {
        "CMakeLists.txt": "cmake_minimum_required(VERSION 3.10)\nproject(x C)\n",
        "Calc.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                       '</PropertyGroup><ItemGroup><PackageReference Include="Newtonsoft.Json" Version="13.0.3" />'
                       '</ItemGroup></Project>',
        "go.mod": "module example.com/x\n\ngo 1.22\n", "requirements.txt": "requests==2.31.0\n"})
    facts = env.collect_facts(root, sys.executable)
    note = facts.note()
    assert "System: " in note and platform_word() in note
    assert "Python " in note and "requests" in note
    assert "C/C++ " in note and (".NET SDK " in note) and "Go " in note
    if shutil.which("dotnet"):
        assert facts.versions.get("dotnet") and "Newtonsoft.Json 13.0.3" in note
    if not shutil.which("go"):
        assert "Go not installed" in note
    assert len(note) < 2500


def platform_word() -> str:
    import platform
    return platform.machine()


def test_version_warnings_python_node_go():
    facts = env.EnvironmentFacts("/x", versions={"python": (3, 9, 18), "node": (18, 19, 1)}, go_language=(1, 20))
    code = ("import tomllib\nfrom typing import Self\nimport asyncio as aio\n\nasync def main():\n"
            "    async with aio.TaskGroup() as group:\n        pass\n\n"
            "def kind(x):\n    match x:\n        case 1:\n            return 'one'\n")
    warnings = env.version_warnings("app.py", code, facts)
    text = "\n".join(warnings)
    assert "syntax not available in Python 3.9" in text
    assert "tomllib needs Python 3.11" in text and "typing.Self needs Python 3.11" in text
    assert "asyncio.TaskGroup needs Python 3.11" in text
    assert env.version_warnings("ok.py", "import json\nprint(json.dumps({}))\n", facts) == []
    # only what the edit introduced
    original = "import tomllib\n"
    new = env.new_version_warnings("app.py", "import tomllib\nimport itertools\nitertools.batched([1], 1)\n", original, facts)
    assert len(new) == 1 and "itertools.batched needs Python 3.12" in new[0]
    js = env.version_warnings("server.mjs", "const s = arr.toSorted();\nconst g = Object.groupBy(xs, f);\n", facts)
    assert any("toSorted" in w and "Node 20" in w for w in js) and any("Object.groupBy" in w for w in js)
    go = env.version_warnings("main.go", 'import "slices"\nfunc f() {\n\tfor i := range 10 {\n\t}\n}\n', facts)
    assert any("slices" in w for w in go) and any("range over an integer" in w for w in go)


def test_environment_turn_note_once_per_chat(tmp_path):
    root = write(tmp_path / "p", {"requirements.txt": "requests\n"})
    first = env.environment_turn_note(root, sys.executable, [])
    assert first.startswith(env.NOTE_TITLE)
    assert env.environment_turn_note(root, sys.executable, ["## Current time\n...\n\n" + first]) == ""
    assert env.environment_turn_note(None, sys.executable, []) == ""


# --------------------------------------------------------------------------- #
# MULTI-TURN chat through the real chat runner (fake model, fake dart tool)
# --------------------------------------------------------------------------- #

DART_PROJECT = {
    "pubspec.yaml": "name: calc\nenvironment:\n  sdk: '>=3.0.0 <4.0.0'\ndev_dependencies:\n  test: ^1.24.0\n",
    "pubspec.lock": "packages:\n  test:\n    dependency: \"direct dev\"\n    description:\n      name: test\n"
                    "    source: hosted\n    version: \"1.25.2\"\n",
    "lib/calc.dart": "int add(int a, int b) => a + b;\nint sub(int a, int b) => a - b;\n",
    "test/calc_test.dart": "import 'package:test/test.dart';\nimport 'package:calc/calc.dart';\n\nvoid main() {\n"
                           "  group('calc', () {\n    test('adds', () => expect(add(2, 3), 5));\n"
                           "    test('subtracts', () => expect(sub(3, 2), 1));\n  });\n}\n",
}
DART_BROKEN = "int add(int a, int b) => a + b;\nint sub(int a, int b) => a + b;\n"

FAKE_DART = r'''
import json, os, sys
args = sys.argv[1:]
if args[:1] == ["--version"]:
    print("Dart SDK version: 3.4.0 (stable) on \"linux_x64\"")
    sys.exit(0)
if args[:1] != ["test"]:
    sys.exit(64)
broken = "sub(int a, int b) => a + b" in open("lib/calc.dart").read()
events = [{"type": "start"}, {"type": "suite", "suite": {"id": 0, "path": "test/calc_test.dart"}},
          {"type": "testStart", "test": {"id": 1, "name": "loading test/calc_test.dart", "suiteID": 0}},
          {"type": "testDone", "testID": 1, "result": "success", "hidden": True, "skipped": False},
          {"type": "testStart", "test": {"id": 2, "name": "calc adds", "suiteID": 0}},
          {"type": "testDone", "testID": 2, "result": "success", "hidden": False, "skipped": False},
          {"type": "testStart", "test": {"id": 3, "name": "calc subtracts", "suiteID": 0}}]
if broken:
    events += [{"type": "error", "testID": 3, "error": "Expected: <1>\n  Actual: <5>", "stackTrace": "test/calc_test.dart 7:33"},
               {"type": "testDone", "testID": 3, "result": "failure", "hidden": False, "skipped": False}]
else:
    events += [{"type": "testDone", "testID": 3, "result": "success", "hidden": False, "skipped": False}]
events.append({"type": "done", "success": not broken})
for event in events:
    print(json.dumps(event))
sys.exit(1 if broken else 0)
'''


def fake_dart(bin_dir: Path) -> None:
    fake_tool(bin_dir, "dart", FAKE_DART)


MODEL = "m-build"


class ChatModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: run the tests."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def tool_call(name: str, arguments: dict) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


def text(content: str) -> dict:
    return {"message": {"content": content}, "done": True}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    fake = ChatModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get(n) for n in ("read_file", "write_file", "run_tests")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.sandbox = "off"
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    for name in ("write_file", "run_tests", "read_file"):
        services.permissions.set_policy(name, "auto")
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def test_multi_turn_chat_runs_adapter_tests_and_gives_the_environment_once(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.llm.context.context_builder import TURN_NOTE_LABEL

    bin_dir = tmp_path / "bin"
    fake_dart(bin_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    fw._detection_cache.clear()
    env._cache.clear()
    # the environment note alone: the Dart language pack's note would make this small window drop the turn-1 notes
    # by design (tests/unit/coding/language_packs/test_langpacks_packs.py covers the packs)
    services.settings.langpacks.enabled = False
    project = write(tmp_path / "calc", {**DART_PROJECT, "lib/calc.dart": DART_BROKEN})
    runner, fake = offline_runner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    first = "Run the tests of the Dart project and tell me what fails."
    second = "Fix sub in lib/calc.dart so that the tests pass."

    async def scenario():
        fake.scripts = [tool_call("run_tests", {}), text("One test fails: calc subtracts (sub adds instead).")]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en", verification="off")))
        calls_before = len(fake.calls)
        fake.scripts = [tool_call("read_file", {"path": "lib/calc.dart"}),
                        tool_call("write_file", {"path": "lib/calc.dart", "content": DART_PROJECT["lib/calc.dart"]}),
                        tool_call("run_tests", {"target": "test/calc_test.dart"}),
                        text("Fixed: all tests pass.")]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    turn1 = json.dumps(fake.calls[:calls_before])
    assert "Tests (dart): THERE ARE FAILURES - 1 passed, 1 failed" in turn1
    assert "test/calc_test.dart::calc subtracts" in turn1 and "Expected: <1>" in turn1
    # the environment note: in the turn note of turn 1 only, with the installed Dart and the locked package
    first_step = next(c for c in fake.calls if any(first in str(m.get("content")) for m in c))
    first_user = next(str(m["content"]) for m in first_step if m["role"] == "user" and first in str(m["content"]))
    assert TURN_NOTE_LABEL in first_user and env.NOTE_TITLE in first_user
    assert "Dart 3.4.0" in first_user and "test 1.25.2" in first_user and "dart via" in first_user
    second_steps = [c for c in fake.calls[calls_before:] if any(second in str(m.get("content")) for m in c)]
    assert second_steps
    messages = second_steps[0]
    users = [str(m["content"]) for m in messages if m["role"] == "user"]
    current = [u for u in users if second in u][-1]
    assert env.NOTE_TITLE not in current                      # not repeated in turn 2
    earlier = [u for u in users if first in u]
    assert earlier and env.NOTE_TITLE in earlier[0]           # turn 1 renders byte-identical (prefix stable)
    assert earlier[0] == first_user
    turn2 = json.dumps(fake.calls[calls_before:])
    assert "Tests (dart): ALL PASSED - 2 passed, 0 failed" in turn2
    assert "a - b" in (project / "lib/calc.dart").read_text()


def test_session_runs_an_adapter_framework_end_to_end(tmp_path, monkeypatch):
    """Impact selection -> fake dart run -> per-test ids in the evidence (no real Dart needed)."""
    from engine.coding.verification import VerificationSession

    bin_dir = tmp_path / "bin"
    fake_dart(bin_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    fw._detection_cache.clear()
    root = write(tmp_path / "dartproj", DART_PROJECT)
    session = VerificationSession(root, level="standard", python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work")
    assert asyncio.run(session.framework()).name == "dart"
    asyncio.run(session.before_edit([root / "lib/calc.dart"]))
    write(root, {"lib/calc.dart": DART_BROKEN})
    session.note_edit(root / "lib/calc.dart")
    report = asyncio.run(session.run_impact())
    record = report.records[0]
    assert record.framework == "dart" and record.selection == ["test/calc_test.dart"]
    assert record.failed == ["test/calc_test.dart::calc subtracts"] and "test/calc_test.dart::calc adds" in record.passed
    assert any(f.kind == "regression" for f in report.findings)
    session.cleanup()
