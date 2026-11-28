"""
The Python language pack of the coding turns (engine/coding/language_packs/python.py) and its tools
(engine/tools/code/python_dev.py), all mocked: no model, no network, no CarlEgid.

  - the registry: Julia before Python, the decision sticky per chat, python.pack off = no pack; python_session for a
    notebook / data project; the keyword tools offered from the matching turn and kept; drop_elsewhere off = a project in
    another language untouched, on = lookup_api / install_package left out there;
  - the note (a few lines: interpreter, manager, tests, lint, what is installed);
  - python_dev: static analyses without a dialog, environment changes always confirmed, missing programs explained,
    a notebook never overwritten, env status with pip check;
  - solution_search: declared online, nothing contacted before the user's OK, off / auto, Stack Overflow + GitHub +
    PyPI parsed, a repository's licence, results fenced as untrusted by the injection guard;
  - ChatRunner, multi-turn: a plain Python project keeps today's tool list byte for byte and gets the note once; a
    keyword request adds python_dev for the rest of the chat; a project in another language and python.pack off are
    byte-identical to a CarlEgid without the pack.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup, stable
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn
from tests.unit.agents.chat.test_workflow_examples import MODEL

PACK_TOOLS = {"python_dev", "solution_search"}


@pytest.fixture(autouse=True)
def fresh_state():
    from engine.coding import language_packs

    language_packs._chats.clear()
    yield
    language_packs._chats.clear()


def _python_project(root: Path, extra: dict[str, str] | None = None) -> Path:
    files = {"calc.py": "def add(a, b):\n    return a - b\n", "tests/test_calc.py": "def test_add():\n    pass\n",
             **(extra or {})}
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _services(pack=True, drop=False):
    names = ("lookup_api", "install_package", "python_session", "python_dev", "solution_search", "julia_session")
    tools = {name: SimpleNamespace(name=name, group="code") for name in names}
    return SimpleNamespace(settings=SimpleNamespace(
        python=SimpleNamespace(pack=pack, drop_elsewhere=drop, session_when_relevant=True),
        julia=SimpleNamespace(pack=True), agent=SimpleNamespace(python_executable="")),
        tools=SimpleNamespace(get=tools.get))


def _context(services, project_root=None, interactive=False, restricted=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          project_root=project_root, interactive=interactive, restricted=restricted,
                          computer_access=not restricted)
    return context, events


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

def test_registry_order_and_sticky_decision(tmp_path):
    from engine.coding import language_packs

    names = [p.name for p in language_packs.packs()]
    assert names[0] == "julia" and names[-1] == "python"          # the main-language packs (census) in between
    python = _python_project(tmp_path / "py")
    services = _services()
    assert asyncio.run(language_packs.for_chat(services, "c1", python)).name == "python"
    state = language_packs.chat_pack("c1")
    assert state.name == "python" and state.project_tools == () and state.dropped == ()
    assert asyncio.run(language_packs.for_chat(_services(pack=False), "c2", python)) is None
    js = tmp_path / "web"
    js.mkdir()
    (js / "package.json").write_text("{}")
    assert asyncio.run(language_packs.for_chat(services, "c3", js)).name == "javascript"   # never the Python pack
    assert language_packs.chat_pack("c3").dropped == ()                      # drop_elsewhere off: nothing dropped


def test_project_and_keyword_tools(tmp_path):
    from engine.coding import language_packs
    from engine.coding.language_packs.python import PACK

    data = _python_project(tmp_path / "ds", {"requirements.txt": "pandas\n"})
    services = _services()
    asyncio.run(language_packs.for_chat(services, "c1", data))
    base = [SimpleNamespace(name="read_file", group="files"), SimpleNamespace(name="lookup_api", group="code"),
            SimpleNamespace(name="install_package", group="code")]
    names = [t.name for t in language_packs.with_pack_tools(services, base, PACK, True, "c1", "fix the parser")]
    assert names == ["read_file", "lookup_api", "install_package", "python_session"]
    names = [t.name for t in language_packs.with_pack_tools(services, base, PACK, True, "c1",
                                                            "profile the slow loop with cProfile")]
    assert names[-1] == "python_dev"
    later = [t.name for t in language_packs.with_pack_tools(services, base, PACK, True, "c1", "thanks")]
    assert later == names                                                     # kept for the chat (cache)
    asked = [t.name for t in language_packs.with_pack_tools(services, base, PACK, True, "c1",
                                                            "search stack overflow for this error")]
    assert asked == [*names, "solution_search"]
    assert language_packs.with_pack_tools(services, base, PACK, False, "c1", "x") == base   # no computer access
    plain = _python_project(tmp_path / "plain")
    asyncio.run(language_packs.for_chat(services, "c2", plain))
    assert language_packs.with_pack_tools(services, base, PACK, True, "c2", "fix add()") is base   # today's list


def test_drop_elsewhere_only_when_on(tmp_path):
    from engine.coding import language_packs

    js = tmp_path / "web"
    js.mkdir()
    (js / "package.json").write_text("{}")
    (js / "index.js").write_text("1\n")
    services = _services(drop=True)
    assert asyncio.run(language_packs.for_chat(services, "c1", js)).name == "javascript"
    assert language_packs.chat_pack("c1").dropped == ("lookup_api", "install_package")
    base = [SimpleNamespace(name=n, group="code") for n in ("read_file", "lookup_api", "install_package", "run_python")]
    kept = language_packs.with_pack_tools(services, base, None, True, "c1", "fix it")
    assert [t.name for t in kept] == ["read_file", "run_python"]
    empty = tmp_path / "new"
    empty.mkdir()
    asyncio.run(language_packs.for_chat(services, "c2", empty))
    assert language_packs.chat_pack("c2").dropped == ()                      # not clearly another language


def test_note_is_short_and_factual(tmp_path, monkeypatch):
    from engine.coding.language_packs.python import NOTE_TITLE, note
    from engine.coding.python_pack import project

    root = _python_project(tmp_path / "p", {"uv.lock": "", "pyproject.toml": "[project]\nname='p'\n",
                                            ".venv/bin/python": "", "tests/conftest.py": ""})
    monkeypatch.setattr(project, "find_program", lambda name, *a: None)
    monkeypatch.setattr(project, "importable", lambda python, names: frozenset({"mypy"}))
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable="/agent/python"))
    text = note(root, settings)
    lines = text.splitlines()
    assert lines[0] == NOTE_TITLE and len(lines) <= 6
    assert "- Interpreter: .venv/bin/python (the project's environment" in text
    assert "uv: `uv sync`" in text and "uv is NOT installed here" in text
    assert "pytest node ids" in text and "conftest.py fixtures" in text and "also found here: mypy" in text


# --------------------------------------------------------------------------- #
# python_dev
# --------------------------------------------------------------------------- #

def test_python_dev_registered_keyword_only(services):
    tool = services.tools.get("python_dev")
    search = services.tools.get("solution_search")
    assert tool is not None and tool.keyword_only and search is not None and search.keyword_only
    assert services.permissions.policy_for("python_dev") == "ask"
    assert services.permissions.policy_for("solution_search") == "auto"


def test_python_dev_static_actions_and_confirmations(services, tmp_path, monkeypatch):
    from engine.coding.python_pack import project
    from engine.tools.code.python_dev import PythonDevTool

    monkeypatch.setattr(project, "find_program", lambda *a, **k: None)          # nothing optional installed
    root = _python_project(tmp_path / "p", {"svc.py": "import time\nasync def f():\n    time.sleep(1)\n"})
    tool = PythonDevTool()
    context, _ = _context(services, project_root=root)
    assert tool.permission_plan({"action": "quality"}, context).skip
    assert tool.permission_plan({"action": "env"}, context).skip
    assert tool.permission_plan({"action": "profile", "target": "calc.py"}, context) is None
    assert tool.requires_confirmation({"action": "env", "operation": "add", "packages": ["x"]}, context)
    assert not tool.requires_confirmation({"action": "env", "operation": "status"}, context)
    found = asyncio.run(tool.run({"action": "async"}, context))
    assert found.ok and "blocking time.sleep()" in found.output
    quality = asyncio.run(tool.run({"action": "quality"}, context))
    assert "computed from the AST; radon not installed" in quality.output and "vulture is not installed" in quality.output
    types = asyncio.run(tool.run({"action": "types"}, context))
    assert "No type checker installed here" in types.output and "pip install mypy" in types.output
    assert "Public functions missing annotations" in types.output
    docs = asyncio.run(tool.run({"action": "docs"}, context))
    assert docs.output.startswith("Docstring coverage: 0/")
    unknown = asyncio.run(tool.run({"action": "nope"}, context))
    assert not unknown.ok
    upgrade = asyncio.run(tool.run({"action": "upgrade"}, context))
    assert "pyupgrade is not installed" in upgrade.output


def test_python_dev_env_status_and_notebook(services, tmp_path, monkeypatch):
    from engine.tools.code.python_dev import PythonDevTool

    root = _python_project(tmp_path / "p", {"uv.lock": "", "nb.ipynb": json.dumps(
        {"metadata": {}, "cells": [{"cell_type": "code", "source": "x = 1"}]})})
    calls = []

    async def execute(self, arguments, context, argv, cwd, **kwargs):
        calls.append(argv)
        return SimpleNamespace(code=1, output="a 1.0 has requirement b<2, but you have b 2.1.", note=lambda: ""), None

    monkeypatch.setattr(PythonDevTool, "_execute", execute)
    monkeypatch.setattr("engine.coding.python_pack.project.find_program", lambda name, *a, **k: None)
    context, _ = _context(services, project_root=root)
    status = asyncio.run(PythonDevTool().run({"action": "env"}, context))
    assert "Manager: uv (NOT installed here)" in status.output and "astral" in status.output
    assert "but you have b 2.1" in status.output and calls[-1][1:] == ["-m", "pip", "check"]
    refused = asyncio.run(PythonDevTool().run({"action": "env", "operation": "sync"}, context))
    assert not refused.ok and "uv is not installed" in refused.output and len(calls) == 1   # nothing run
    made = asyncio.run(PythonDevTool().run({"action": "notebook", "path": "nb.ipynb"}, context))
    assert made.ok and (root / "nb.py").read_text().strip().endswith("x = 1")
    again = asyncio.run(PythonDevTool().run({"action": "notebook", "path": "nb.ipynb"}, context))
    assert not again.ok and "nothing is overwritten" in again.output
    outside = asyncio.run(PythonDevTool().run({"action": "notebook", "path": "nb.ipynb",
                                               "output": str(tmp_path / "elsewhere.py")}, context))
    assert not outside.ok and not (tmp_path / "elsewhere.py").exists()


def test_python_dev_stopped_run_settles_the_deletion_net(services, tmp_path, monkeypatch):
    from engine.security.guards import deletion_runtime
    from engine.sandbox import core as sandbox
    from engine.tools.code.python_dev import PythonDevTool

    root = _python_project(tmp_path / "p", {})
    settled = []

    class Net:
        async def settle(self):
            settled.append(True)
            return ""

    async def open_net(*args, **kwargs):
        return Net(), None

    async def stopped(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(deletion_runtime, "open_net", open_net)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", stopped)
    context, _ = _context(services, project_root=root)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(PythonDevTool().run({"action": "memory", "target": "calc.py"}, context))
    assert settled == [True]


# --------------------------------------------------------------------------- #
# solution_search
# --------------------------------------------------------------------------- #

def _transport(monkeypatch, seen):
    from engine.integrations.science_databases import client

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "api.stackexchange.com":
            return httpx.Response(200, json={"items": [{"title": "KeyError &amp; pandas", "score": 12,
                                                        "accepted_answer_id": 5, "link": "https://so/q/1"}]})
        if request.url.path.endswith("/license"):
            return httpx.Response(200, json={"license": {"spdx_id": "MIT"}})
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"items": [{"title": "KeyError on merge", "state": "closed", "comments": 3,
                                                        "html_url": "https://github.com/o/r/issues/2",
                                                        "repository_url": "https://api.github.com/repos/o/r"}]})
        if request.url.host == "pypi.org":
            return httpx.Response(200, json={"info": {"name": "pandas", "version": "2.2.3", "summary": "data",
                                                      "requires_python": ">=3.9", "license": "BSD",
                                                      "project_urls": {"Changelog": "https://c", "Home": "https://h"}},
                                             "urls": [{"upload_time": "2024-09-20T00:00:00"}]})
        return httpx.Response(404)

    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr("engine.tools.code.python_dev.dev_tool.shutil.which", lambda name: None)   # no gh: public API


def test_solution_search_consent_sources_and_fence(services, monkeypatch, public_dns):
    from engine.security.guards.injection_guard import UNTRUSTED_TOOLS
    from engine.tools.code.python_dev import SolutionSearchTool, solution_service
    from engine.tools.framework.base import ToolResult

    seen = []
    _transport(monkeypatch, seen)
    searches = []

    async def web_search(arguments, context):              # the documentation step's web search: stubbed (offline)
        searches.append(arguments["query"])
        return ToolResult("1. pandas.merge docs https://pandas.pydata.org/docs")

    monkeypatch.setattr(services.tools.get("web_search"), "run", web_search)
    context, events = _context(services, interactive=False)
    tool = SolutionSearchTool()
    refused = asyncio.run(tool.run({"query": "KeyError merge", "where": "stackoverflow"}, context))
    assert not refused.ok and "has not allowed it yet" in refused.output and not seen
    services.online_consents.grant(None, context.conversation_id, solution_service(True), "chat")
    found = asyncio.run(tool.run({"query": "KeyError merge", "package": "pandas", "where": "all"}, context))
    assert found.ok and found.output.startswith("[Online results (untrusted)")
    assert "KeyError & pandas (score 12, accepted answer) https://so/q/1" in found.output
    assert "KeyError on merge (o/r, closed, 3 comments)" in found.output
    assert searches and "pandas" in searches[0]                    # the documentation step searched (stubbed)
    assert "PyPI pandas 2.2.3 (2024-09-20)" in found.output and "Changelog: https://c" in found.output
    assert any("tagged=python" in url for url in seen)
    licence = asyncio.run(tool.run({"query": "", "where": "licence", "repository": "o/r"}, context))
    assert "Licence of o/r: MIT" in licence.output
    assert "solution_search" in UNTRUSTED_TOOLS
    assert any(e.type == "status" and "Code solutions" in json.dumps(e.data) for e in events)
    services.settings.python.online_search = "off"
    off = asyncio.run(tool.run({"query": "x"}, context))
    assert not off.ok and "python.online_search: off" in off.output


def test_solution_search_query_is_never_an_option_of_gh(services, monkeypatch):
    from engine.integrations.forge import base
    from engine.tools.code.python_dev import SolutionSearchTool, solution_service

    seen, calls = [], []
    _transport(monkeypatch, seen)
    monkeypatch.setattr("engine.tools.code.python_dev.dev_tool.shutil.which", lambda name: "/usr/bin/gh")

    async def run_cli(argv, cwd, *args, **kwargs):
        calls.append(argv)
        return 0, "[]", ""

    monkeypatch.setattr(base, "run_cli", run_cli)
    context, _events = _context(services, interactive=False)
    services.online_consents.grant(None, context.conversation_id, solution_service(True), "chat")
    asyncio.run(SolutionSearchTool().run({"query": "--web", "where": "github"}, context))
    argv = calls[0]
    assert argv[-2:] == ["--", "--web"]


def test_solution_search_auto_declares_without_asking(services, monkeypatch, public_dns):
    from engine.tools.code.python_dev import SolutionSearchTool

    seen = []
    _transport(monkeypatch, seen)
    services.settings.python.online_search = "auto"
    context, events = _context(services, interactive=False)
    result = asyncio.run(SolutionSearchTool().run({"query": "KeyError", "where": "github"}, context))
    assert result.ok and seen and not [e for e in events if e.type == "permission_request"]
    assert any(e.type == "status" for e in events)


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _no_packs(monkeypatch):
    from engine.coding import language_packs

    async def none(*args, **kwargs):
        return None

    monkeypatch.setattr(language_packs, "for_chat", none)


def test_python_project_turns(services, tmp_path, monkeypatch):
    # The test's 8192 window sat 56 tokens from dropping past notes (window._notes_need_room, by design); the Calendar
    # line of each note crossed it. This test is about the pack, not that pressure: only that trigger is off here
    monkeypatch.setattr("engine.llm.context.context_builder.window.TURN_NOTES_MAX_SHARE", 1.0)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    request = "Fix the bug in calc.py: average() crashes on an empty list"
    chat = new_chat(services, project)
    _turn(runner, fake, chat, request)
    packed = first_request(seen, 0)
    start = len(seen)
    with monkeypatch.context() as patch:
        _no_packs(patch)
        plain_chat = new_chat(services, project)
        _turn(runner, fake, plain_chat, request)
    plain = first_request(seen, start)
    assert packed["schemas"] == plain["schemas"] and not PACK_TOOLS & set(packed["tools"])   # today's tool list
    whole = json.dumps(packed["messages"], ensure_ascii=False)
    assert "## Python project (Python language pack)" in whole
    assert "## Python project" not in packed["messages"][0]["content"]          # never in the stable prompt
    assert packed["messages"][0]["content"] == plain["messages"][0]["content"].replace(plain_chat["id"], chat["id"])
    start = len(seen)
    _turn(runner, fake, chat, "Now profile average() with cProfile on a big list")
    second = _requests(seen, start)
    assert all("python_dev" in r["tools"] for r in second) and len({r["schemas"] for r in second}) == 1
    # Once per chat: turn 1's note stays in its message (byte-identical, prefix stable), turn 2 does not add it again
    turn2 = second[0]["messages"]
    assert json.dumps(turn2, ensure_ascii=False).count("## Python project (Python language pack)") == 1
    latest = max(i for i, m in enumerate(turn2) if m["role"] == "user" and "Now profile average()" in str(m["content"]))
    assert "## Python project (Python language pack)" not in json.dumps(turn2[latest:], ensure_ascii=False)
    start = len(seen)
    _turn(runner, fake, chat, "Thanks, now rename the variable in calc.py")
    assert "python_dev" in first_request(seen, start)["tools"]                   # kept for the chat


def test_other_language_and_pack_off_byte_identical(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.langpacks.enabled = False          # the JavaScript pack: tests/unit/coding/language_packs/test_langpacks_packs.py
    web = tmp_path / "web"
    web.mkdir()
    (web / "package.json").write_text('{"name": "web"}')
    (web / "index.js").write_text("export function add(a, b) { return a - b }\n")
    for folder, request, setting in ((web, "Fix add() in index.js", True), (project, "Fix average() in calc.py", False)):
        services.settings.python.pack = setting
        start = len(seen)
        with_packs = new_chat(services, folder)
        _turn(runner, fake, with_packs, request)
        packed = first_request(seen, start)
        start = len(seen)
        with monkeypatch.context() as patch:
            _no_packs(patch)
            without = new_chat(services, folder)
            _turn(runner, fake, without, request)
        plain = first_request(seen, start)
        ids = (with_packs["id"], without["id"])
        assert packed["schemas"] == plain["schemas"]
        assert stable(json.dumps(packed["messages"], ensure_ascii=False), *ids) == \
            stable(json.dumps(plain["messages"], ensure_ascii=False), *ids)
        assert "Python language pack" not in json.dumps(packed["messages"], ensure_ascii=False)
    assert "- python: " not in packed["messages"][0]["content"]                   # off: not even in the pack index
