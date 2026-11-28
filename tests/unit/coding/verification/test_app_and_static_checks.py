"""
Run-and-observe app check and static checks of the changed files (engine/coding/verification/app_check.py,
static_checks.py, their session integration, the check_app tool and the verification card data).

The app check scenarios serve tiny static sites with `python -m http.server` in tmp_path and open them in the
local headless Chrome (skipped when no browser is installed). The lint comparison uses ruff or pyflakes when
installed (skipped otherwise). The multi-turn test goes through the real chat runner with a fake model.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import VerificationSession
from engine.coding.verification import findings as F
from engine.coding.verification.app_check import (AppCheckResult, PageReport, detect_app, is_frontend_file,
                                                  printed_urls, run_app_check, same_origin)
from engine.coding.verification.static_checks import (Problem, StaticChecker, builtin_problems, diff_problems,
                                                      parse_pyflakes, parse_ruff, ruff_executable, _sibling_or_path)
from engine.tools.web.headless_browser import find_browser

GOOD_PAGE = "<!doctype html><html><head><title>Good</title></head><body><h1>Hello</h1><p>It works.</p></body></html>\n"
BAD_PAGE = ("<!doctype html><html><head><title>Bad</title><script src=\"missing.js\"></script></head>"
            "<body><div id=\"root\"></div><script>console.error('boom'); notDefinedAnywhere();</script></body></html>\n")

needs_browser = pytest.mark.skipif(find_browser() is None, reason="no Chrome/Chromium installed")


@pytest.fixture(autouse=True)
def _browser_devtools_port_allowed(monkeypatch):
    """The headless browser is a server another process opens: its DevTools port is registered with the network guard."""
    from engine.coding.verification import app_check
    from tests.support.network_guard import allow_port

    original = app_check._devtools_url

    async def registered(*args, **kwargs):
        url = await original(*args, **kwargs)
        allow_port(int(url.split(":")[2].split("/")[0]))
        return url

    monkeypatch.setattr(app_check.browser, "_devtools_url", registered)


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def new_session(root: Path, tmp_path: Path, **options) -> VerificationSession:
    options.setdefault("level", "standard")
    return VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store", work_dir=tmp_path / "work",
                               **options)


def edit(session: VerificationSession, root: Path, relative: str, text: str) -> None:
    asyncio.run(session.before_edit([root / relative]))
    write(root, {relative: text})
    session.note_edit(root / relative)


# --------------------------------------------------------------------------- #
# App check with a real headless browser
# --------------------------------------------------------------------------- #

@needs_browser
def test_static_site_without_errors_renders_clean(tmp_path):
    site = write(tmp_path / "good", {"index.html": GOOD_PAGE})
    shot = tmp_path / "good.png"
    result = asyncio.run(run_app_check(site, screenshot_path=shot, budget_s=90))
    assert result.applicable and result.kind == "static" and result.started, result.text_for_model()
    assert result.page.title == "Good" and not result.page.blank
    assert not result.page.exceptions and not result.page.console_errors and not result.page.failed_requests
    assert result.findings() == [] and shot.is_file() and shot.read_bytes()[:4] == b"\x89PNG"
    card = result.to_card()
    assert card["ok"] and card["url"].startswith("http://")


@needs_browser
def test_static_site_with_a_js_error_is_blocking(tmp_path):
    site = write(tmp_path / "bad", {"index.html": BAD_PAGE})
    result = asyncio.run(run_app_check(site, screenshot_path=tmp_path / "bad.png", budget_s=90))
    page = result.page
    assert any("notDefinedAnywhere" in e for e in page.exceptions)
    assert any("boom" in e for e in page.console_errors)
    assert any(r.startswith("404") and r.endswith("/missing.js") for r in page.failed_requests)
    assert page.blank                                                    # nothing visible in the body
    kinds = {(f.kind, f.blocking) for f in result.findings()}
    assert ("app_error", True) in kinds and ("app_warning", False) in kinds
    assert not result.to_card()["ok"]
    # the app was stopped: its port answers no more
    from engine.coding.verification.app_check import _answers
    assert not _answers(result.url)


def test_app_that_does_not_start_is_not_blocking(tmp_path):
    root = write(tmp_path / "broken", {"CarlEgid.md": "---\nverification:\n  app:\n    command: \"exit 3\"\n---\n"})
    result = asyncio.run(run_app_check(root, screenshot_path=tmp_path / "x.png", budget_s=30))
    if result.not_run:                                       # no browser on this machine: reported as not run
        assert "browser" in result.not_run
        return
    assert not result.started and "exited with code 3" in result.failure
    [finding] = result.findings()
    assert finding.kind == "app_error" and not finding.blocking and finding.to_dict()["blocking"] is False


# --------------------------------------------------------------------------- #
# Detection and helpers
# --------------------------------------------------------------------------- #

def test_web_app_detection(tmp_path):
    assert detect_app(write(tmp_path / "none", {"lib.py": "x = 1\n"})) is None
    static = detect_app(write(tmp_path / "static", {"public/index.html": GOOD_PAGE}))
    assert static.kind == "static" and "http.server" in static.command and "{port}" in static.command
    node = write(tmp_path / "node", {"package.json": json.dumps({"scripts": {"dev": "vite"},
                                                                 "dependencies": {"react": "18"}})})
    spec = detect_app(node)
    assert spec.kind == "node" and "--port {port}" in spec.command and "node_modules" in spec.reason
    (node / "node_modules").mkdir()
    assert detect_app(node).reason in ("", "npm is not installed")
    plain = write(tmp_path / "cli", {"package.json": json.dumps({"scripts": {"start": "node cli.js"}})})
    assert detect_app(plain) is None                                      # no web framework: not a web app
    flask = detect_app(write(tmp_path / "flask", {"app.py": "from flask import Flask\napp = Flask(__name__)\n"}))
    assert flask.kind == "flask" and "--app app run" in flask.command
    fastapi = detect_app(write(tmp_path / "api", {"main.py": "from fastapi import FastAPI\napi = FastAPI()\n"}))
    assert fastapi.kind == "fastapi" and "main:api" in fastapi.command
    django = detect_app(write(tmp_path / "dj", {"manage.py": "import django\n"}))
    assert django.kind == "django" and "runserver" in django.command
    configured = detect_app(write(tmp_path / "conf", {
        "CarlEgid.md": "---\nverification:\n  app:\n    command: \"make serve PORT={port}\"\n    ready_text: ready\n---\n",
        "index.html": GOOD_PAGE}))
    assert configured.kind == "configured" and configured.ready_text == "ready"
    command, url, env = configured.resolved(4567)
    assert command == "make serve PORT=4567" and url == "http://127.0.0.1:4567/" and env["PORT"] == "4567"


def test_frontend_files_urls_and_origins():
    assert is_frontend_file("src/App.tsx") and is_frontend_file("templates/index.jinja") and is_frontend_file("a.css")
    assert is_frontend_file("static/data.txt") and not is_frontend_file("engine/core.py")
    log = "\x1b[32m  ➜  Local:   http://localhost:5173/\x1b[0m\nListening on http://0.0.0.0:8000, ok."
    assert printed_urls(log.replace("\x1b[32m", "").replace("\x1b[0m", "")) == ["http://localhost:5173/",
                                                                                 "http://127.0.0.1:8000"]
    assert same_origin("http://127.0.0.1:3000/app.js", "http://localhost:3000/")
    assert not same_origin("http://127.0.0.1:3001/app.js", "http://localhost:3000/")
    assert not same_origin("https://cdn.example.org/lib.js", "http://localhost:3000/")


# --------------------------------------------------------------------------- #
# Finding classification
# --------------------------------------------------------------------------- #

def test_finding_classification():
    page = PageReport("http://x/", exceptions=["TypeError: a is undefined"], console_errors=[], failed_requests=["500 http://x/api"])
    result = AppCheckResult(kind="static", url="http://x/", started=True, page=page)
    found = {f.kind: f for f in result.findings()}
    assert found["app_error"].blocking and not found["app_warning"].blocking
    blank_only = AppCheckResult(kind="static", url="http://x/", started=True, page=PageReport("http://x/", blank=True))
    assert [f.blocking for f in blank_only.findings()] == [True]
    console_only = AppCheckResult(kind="static", url="http://x/", started=True,
                                  page=PageReport("http://x/", console_errors=["warning-ish"]))
    assert [(f.kind, f.blocking) for f in console_only.findings()] == [("app_warning", False)]
    assert AppCheckResult(applicable=False).findings() == []
    assert [f.kind for f in AppCheckResult(not_run="no browser").findings()] == ["not_run"]
    assert F.static_error("ruff", ["a.py:1: [ruff F821] x"], ["a.py"]).blocking
    warning = F.static_warning("ruff", ["a.py:1: [ruff F401] y"], ["a.py"])
    assert not warning.blocking and warning.to_dict()["message_key"]
    # The review layer keeps the package's decision: a non-blocking "error" is not sent back to the agent
    from engine.agents.review.coordinator import _verification_findings
    from engine.agents.review.evidence_port import TurnEvidence
    evidence = TurnEvidence(findings=[F.app_not_started("exited with code 1").to_dict(),
                                      F.app_blank("http://x/").to_dict(), warning.to_dict()])
    mapped = _verification_findings(evidence)
    assert [m.blocking for m in mapped] == [False, True, False]


# --------------------------------------------------------------------------- #
# Static checks
# --------------------------------------------------------------------------- #

def test_json_yaml_toml_syntax_errors_and_pre_existing(tmp_path):
    assert builtin_problems("a.json", '{"a": 1}')[1] == []
    [problem] = builtin_problems("a.json", '{"a": 1,}')[1]
    assert problem.severity == "error" and problem.line == 1 and "JSON" in problem.message
    [problem] = builtin_problems("conf.yaml", "a: [1, 2\nb: 3\n")[1]
    assert problem.tool == "yaml" and problem.severity == "error"
    assert builtin_problems("k8s.yaml", "a: !Ref Thing\n")[1] == []          # custom tags are not syntax errors
    assert builtin_problems("tsconfig.json", "{// comment\n}") is None        # JSON with comments: not checked
    assert builtin_problems("p.toml", "a = \n")[1][0].tool == "toml"
    assert builtin_problems("m.py", "def f(:\n")[1][0].severity == "error"

    root = write(tmp_path / "proj", {"good.json": '{"a": 1}\n', "old.json": "{broken\n"})
    session = new_session(root, tmp_path, level="light")
    edit(session, root, "good.json", '{"a": 1,,}\n')                         # broken by the turn
    edit(session, root, "old.json", "{still broken\n")                       # already broken before
    edit(session, root, "new.yaml", "a: [1\n")                               # new file, broken
    report = asyncio.run(session.finalize())
    errors = report.of_kind("static_error")
    files = sorted(f for finding in errors for f in finding.files)
    assert files == ["good.json", "new.yaml"] and all(f.blocking for f in errors) and not report.ok
    assert session.static_outcome.pre_existing == 1
    card = session.static_card()
    assert {p["file"] for p in card["problems"]} == {"good.json", "new.yaml"} and card["pre_existing"] == 1
    lint = session.evidence.last_run("lint")
    assert lint is not None and lint.source == "static" and not lint.ok
    session.cleanup()


LINT_ORIGINAL = "import os\n\n\ndef f():\n    return 1\n"
LINT_CHANGED = "import os\nimport json\n\n\ndef f():\n    return undefined_thing + 1\n"


@pytest.mark.skipif(not (ruff_executable() or _sibling_or_path("pyflakes")), reason="neither ruff nor pyflakes installed")
def test_only_new_lint_problems_are_reported(tmp_path):
    root = write(tmp_path / "proj", {"mod.py": LINT_ORIGINAL})
    session = new_session(root, tmp_path, level="standard")
    edit(session, root, "mod.py", LINT_CHANGED)
    report = asyncio.run(session.finalize())
    outcome = session.static_outcome
    tool = "ruff" if ruff_executable() else "pyflakes"
    assert tool in outcome.checked
    messages = " ".join(p.message for p in outcome.new)
    assert "json" in messages and "undefined_thing" in messages and "'os'" not in messages and "`os`" not in messages
    assert outcome.pre_existing == 1                                        # the unused os import was already there
    assert any(f.kind == "static_error" and f.blocking for f in report.findings)      # undefined name
    assert any(f.kind == "static_warning" and not f.blocking for f in report.findings)  # unused import json
    note = report.note_for_model(fix=True)
    assert "undefined_thing" in note and "mod.py:6" in note
    session.cleanup()


def test_problem_diff_and_parsers():
    old = [Problem("ruff", "a.py", 3, "F401", "`os` imported but unused", "warning")]
    new = [Problem("ruff", "a.py", 5, "F401", "`os` imported but unused", "warning"),           # moved: same problem
           Problem("ruff", "a.py", 9, "F821", "Undefined name `x`", "error")]
    fresh, before = diff_problems(new, old)
    assert [p.code for p in fresh] == ["F821"] and before == 1
    ruff_json = json.dumps([{"code": "F821", "message": "Undefined name `x`", "location": {"row": 4, "column": 1}},
                            {"code": None, "message": "SyntaxError: Expected an expression", "location": {"row": 2}},
                            {"code": "F401", "message": "`os` imported but unused", "location": {"row": 1}}])
    parsed = parse_ruff(ruff_json, "a.py")
    assert [p.severity for p in parsed] == ["error", "error", "warning"] and parsed[0].line == 4
    flakes = parse_pyflakes("<stdin>:1:1: 'os' imported but unused\n<stdin>:4:12: undefined name 'x'\n", "a.py")
    assert [p.severity for p in flakes] == ["warning", "error"]


def test_intermediate_static_note_through_the_loop_hooks(tmp_path):
    from engine.coding.verification.loop_hooks import before_tool_calls

    root = write(tmp_path / "proj", {"data.json": '{"a": 1}\n'})
    session = new_session(root, tmp_path, level="light")
    notes: list[str] = []
    loop = SimpleNamespace(verification=session, add_note=notes.append, _ctx=SimpleNamespace(code_root=root))
    edit(session, root, "data.json", '{"a": }\n')
    asyncio.run(before_tool_calls(loop, [{"name": "read_file", "arguments": {"path": "data.json"}}]))
    assert notes and "[Automatic static checks after your edits]" in notes[-1] and "data.json:1" in notes[-1]
    count = len(notes)
    asyncio.run(before_tool_calls(loop, [{"name": "read_file", "arguments": {"path": "data.json"}}]))
    assert len(notes) == count                                               # nothing new since the last check
    session.cleanup()


# --------------------------------------------------------------------------- #
# Levels and budget
# --------------------------------------------------------------------------- #

def fake_app_check(calls: list):
    async def fake(root, *, budget_s, screenshot_path=None, **kwargs):
        calls.append(budget_s)
        if screenshot_path is not None:
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            screenshot_path.write_bytes(b"\x89PNG fake")
        return AppCheckResult(kind="static", url="http://127.0.0.1:1/", started=True,
                              page=PageReport("http://127.0.0.1:1/", title="ok", screenshot=screenshot_path))
    return fake


def test_levels_and_budget_gate_the_checks(tmp_path, monkeypatch):
    calls: list[float] = []
    monkeypatch.setattr("engine.coding.verification.session_checks.run_app_check", fake_app_check(calls))
    site = {"index.html": GOOD_PAGE, "tool.py": "x = 1\n"}

    light = new_session(write(tmp_path / "light", site), tmp_path / "l", level="light")
    edit(light, tmp_path / "light", "index.html", GOOD_PAGE.replace("Hello", "Hi"))
    asyncio.run(light.finalize())
    assert calls == [] and light.app_card() is None                         # light: never the app
    assert "ruff" not in light.static_outcome.checked if light.static_outcome else True

    standard = new_session(write(tmp_path / "std", site), tmp_path / "s", level="standard")
    edit(standard, tmp_path / "std", "tool.py", "x = 2\n")
    asyncio.run(standard.finalize())
    assert calls == []                                                       # standard: no frontend change, no app
    edit(standard, tmp_path / "std", "index.html", GOOD_PAGE.replace("Hello", "Hey"))
    asyncio.run(standard.finalize())
    assert len(calls) == 1 and standard.app_card()["ok"]

    registered = []
    thorough = new_session(write(tmp_path / "th", site), tmp_path / "t", level="thorough",
                           register_file=lambda path: registered.append(path) or {"id": "f1", "url": "/api/files/f1",
                                                                                 "kind": "image", "name": path.name})
    edit(thorough, tmp_path / "th", "tool.py", "x = 3\n")
    asyncio.run(thorough.finalize())
    assert len(calls) == 2 and registered                                    # thorough: always for a web project
    assert thorough.app_card()["screenshot"]["url"] == "/api/files/f1"

    starved = new_session(write(tmp_path / "budget", {"mod.py": "x = 1\n", "a.sh": "echo 1\n"}), tmp_path / "b",
                          level="standard", max_seconds=1)
    edit(starved, tmp_path / "budget", "a.sh", "if then\n")
    edit(starved, tmp_path / "budget", "mod.py", "x = (\n")
    report = asyncio.run(starved.finalize())
    assert any(f.kind == "static_error" and "mod.py" in f.files for f in report.findings)   # built-in parser: free
    assert any("no time left" in reason for reason in report.skipped)                       # subprocess tools skipped
    for session in (light, standard, thorough, starved):
        session.cleanup()


def test_app_check_budget_too_small_is_reported(tmp_path):
    site = write(tmp_path / "site", {"index.html": GOOD_PAGE})
    result = asyncio.run(run_app_check(site, budget_s=3))
    assert result.not_run and "budget" in result.not_run and not result.started
    assert [f.kind for f in result.findings()] == ["not_run"]


# --------------------------------------------------------------------------- #
# The tool and network users
# --------------------------------------------------------------------------- #

def test_check_app_tool_refuses_network_users_and_is_registered(services, tmp_path):
    from engine.tools.code.app_check import CheckAppTool
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    tool = CheckAppTool()
    for options in ({"restricted": True}, {"computer_access": False}):
        context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit, **options)
        result = asyncio.run(tool.run({"url": "http://127.0.0.1:9/"}, context))
        assert not result.ok and "not available" in result.output
    assert services.tools.get("check_app") is not None
    assert "check_app" not in [t.name for t in services.tools.select(computer_access=False)]
    assert services.settings.agent.permissions["check_app"] == "auto"
    empty = write(tmp_path / "empty", {"lib.py": "x = 1\n"})
    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit, project_root=empty)
    result = asyncio.run(tool.run({}, context))
    assert not result.ok and "no web app recognised" in result.output


@needs_browser
def test_check_app_tool_on_a_static_site(services, tmp_path):
    from engine.tools.code.app_check import CheckAppTool
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.sandbox = "off"
    site = write(tmp_path / "site", {"index.html": BAD_PAGE})
    context = ToolContext(conversation_id="c2", model_name="m", services=services, emit=emit, project_root=site)
    result = asyncio.run(CheckAppTool().run({}, context))
    assert result.ok and "notDefinedAnywhere" in result.output and "Fix these problems" in result.output
    assert result.files and result.files[0].is_file()
    assert services.shells.background("c2") == {}                           # the app was stopped


# --------------------------------------------------------------------------- #
# MULTI-TURN: two turns in the same chat through the real chat runner
# --------------------------------------------------------------------------- #

MODEL = "m-test"


class ChatModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: edit the files."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def write_call(path, content):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "write_file",
                                                                     "arguments": {"path": path, "content": content}}}]},
            "done": True}


def read_call(path):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": path}}}]},
            "done": True}


def text(content):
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
        return [services.tools.get("read_file"), services.tools.get("write_file")]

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
    services.permissions.set_policy("write_file", "auto")
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def test_multi_turn_chat_with_static_and_app_card(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest

    calls: list[float] = []
    monkeypatch.setattr("engine.coding.verification.session_checks.run_app_check", fake_app_check(calls))
    project = write(tmp_path / "site", {"index.html": GOOD_PAGE, "settings.json": '{"title": "Hello"}\n'})
    runner, fake = offline_runner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    first = "Change the page title in index.html to Welcome and set title Welcome in settings.json of the project."
    second = "Now also change the heading text in index.html of the project to Welcome back."

    async def scenario():
        # Turn 1: breaks settings.json -> static_error sent back once -> fixed
        fake.scripts = [read_call("index.html"), read_call("settings.json"),
                        write_call("index.html", GOOD_PAGE.replace("Good", "Welcome")),
                        write_call("settings.json", '{"title": "Welcome",}\n'),
                        text("Done: title changed."),
                        write_call("settings.json", '{"title": "Welcome"}\n'),
                        text("Fixed the JSON, done.")]
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=first,
                                                                 model=MODEL, language="en", verification="standard")))
        fake.scripts = [read_call("index.html"),
                        write_call("index.html", GOOD_PAGE.replace("Good", "Welcome").replace("Hello", "Welcome back")),
                        text("Heading changed.")]
        calls_before = len(fake.calls)
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation_id, message=second,
                                                                 model=MODEL, language="en", verification="standard")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    # Turn 1: the broken JSON was given back to the model with its location, then fixed
    flattened = json.dumps(fake.calls[:calls_before])
    assert "settings.json:1" in flattened and "static_error" in flattened
    assert json.loads((project / "settings.json").read_text()) == {"title": "Welcome"}
    messages = services.conversations.list_messages(conversation_id)
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "verification"]
    assert len(cards) >= 2
    card = cards[0]
    assert card["static"] and "json" in card["static"]["checked"] and card["static"]["problems"] == []
    assert card["app"]["ok"] and card["app"]["screenshot"]["kind"] == "image" and card["app"]["screenshot"]["url"]
    assert len(calls) == 3              # each verified state of a turn with a frontend change: 2 in turn 1 (fix round), 1 in turn 2
    # Turn 2 saw turn 1 (history with the card converted) and finished
    second_calls = fake.calls[calls_before:]
    assert second_calls
    main_steps = [call for call in second_calls if any(second in str(m.get("content")) for m in call)]
    assert main_steps
    user_texts = [str(m["content"]) for m in main_steps[0] if m["role"] == "user"]
    assert any(first in t for t in user_texts) and any(second in t for t in user_texts)
    assert "Welcome back" in (project / "index.html").read_text()


def test_project_scope_check_compares_with_an_original_copy(tmp_path):
    from engine.coding.verification.static_checks import _ProjectTool, parse_mypy

    script = ("import pathlib\n"
              "for path in sorted(pathlib.Path('.').glob('*.py')):\n"
              "    for number, line in enumerate(path.read_text().splitlines(), 1):\n"
              "        if 'BAD' in line:\n"
              "            print(f'{path.name}:{number}: error: {line.strip()} is bad  [bad-thing]')\n")
    root = write(tmp_path / "proj", {"mod.py": "x = 'BAD old'\n", "other.py": "y = 1\n"})
    checker = StaticChecker(root, level="standard", python=sys.executable, work_dir=tmp_path / "work")
    tool = _ProjectTool("fake-typecheck", [sys.executable, "-c", script], parse_mypy)
    checker.project_tools = lambda files: [(tool, [f for f in files if f.endswith(".py")])]
    write(root, {"mod.py": "z = 0\nx = 'BAD old'\n", "other.py": "y = 'BAD new'\n"})
    originals = {"mod.py": "x = 'BAD old'\n", "other.py": "y = 1\n"}
    outcome = asyncio.run(checker.check(["mod.py", "other.py"], originals, allowance=lambda: 60.0))
    assert "fake-typecheck" in outcome.checked and outcome.pre_existing == 1
    assert [(p.file, p.line, p.severity) for p in outcome.new] == [("other.py", 1, "error")]
    assert not (tmp_path / "work" / "static-original").exists()                 # the copy is removed
    # per-file only (after a batch of edits): the project-scope tool waits for the end of the turn
    later = asyncio.run(checker.check(["other.py"], originals, allowance=lambda: 60.0, project_scope=False))
    assert "fake-typecheck" not in later.checked


def test_more_output_parsers():
    from engine.coding.verification.static_checks import (parse_bash_n, parse_cargo_check, parse_go_vet,
                                                          parse_node_check, parse_shellcheck, parse_tsc)
    root = Path("/p")
    [tsc] = parse_tsc("src/a.ts(3,7): error TS2322: Type 'string' is not assignable to type 'number'.\n", root, root)
    assert (tsc.file, tsc.line, tsc.code, tsc.severity) == ("src/a.ts", 3, "TS2322", "error")
    vet = parse_go_vet("# example.com/x\n./main.go:5:2: fmt.Printf format %d has arg s of wrong type string\n"
                       "vet: ./util.go:3:9: undefined: foo\n", root, root)
    assert [(p.file, p.severity) for p in vet] == [("main.go", "warning"), ("util.go", "error")]
    cargo = parse_cargo_check("src/main.rs:3:5: error[E0425]: cannot find value `x` in this scope\n"
                              "src/lib.rs:1:5: warning: unused import: `std::fs`\n", root, root)
    assert [(p.code, p.severity) for p in cargo] == [("E0425", "error"), ("", "warning")]
    shell = parse_shellcheck("a.sh:3:1: error: Couldn't parse this if expression. [SC1009]\n"
                             "a.sh:4:6: warning: Quote this to prevent word splitting. [SC2046]\n", "a.sh")
    assert [p.severity for p in shell] == ["error", "warning"]
    assert parse_bash_n("a.sh: line 2: syntax error near unexpected token `fi'\n", "a.sh")[0].line == 2
    node = parse_node_check("/tmp/x/a.js:3\n  let = ;\n      ^\n\nSyntaxError: Unexpected token '='\n", "a.js")
    assert node[0].line == 3 and node[0].message.startswith("SyntaxError")


def test_static_note_lists_a_fixed_number_of_problems():
    """The note after a batch of edits lists at most NOTE_MAX_ERRORS errors and NOTE_MAX_WARNINGS warnings (15 / 8)."""
    from engine.coding.verification.static_checks import NOTE_MAX_ERRORS, NOTE_MAX_WARNINGS, StaticOutcome, note_for_model

    outcome = StaticOutcome(new=[Problem("ruff", "a.py", n, "F821", f"undefined name x{n}", "error") for n in range(20)]
                            + [Problem("ruff", "a.py", n, "F401", f"unused import m{n}", "warning") for n in range(12)])
    note = note_for_model(outcome)
    assert (NOTE_MAX_ERRORS, NOTE_MAX_WARNINGS) == (15, 8)
    assert note.count("[ruff F821]") == NOTE_MAX_ERRORS and note.count("[ruff F401]") == NOTE_MAX_WARNINGS
    assert note.startswith("[Automatic static checks after your edits] 20 new error(s), 12 new warning(s)")
    assert note.endswith("Fix the errors before going on.") and note_for_model(StaticOutcome()) == ""


def test_static_note_names_the_project_lint_rules():
    """With a config-aware linter (ruff / eslint) the warnings are the project's rules: the note says so."""
    from engine.coding.verification.static_checks import StaticOutcome, note_for_model

    error = Problem("ruff", "mod.py", 6, "F821", "Undefined name `x`", "error")
    warning = Problem("ruff", "mod.py", 2, "F401", "`json` imported but unused", "warning")
    assert note_for_model(StaticOutcome()) == ""
    both = note_for_model(StaticOutcome(new=[error, warning], checked=["ruff"]))
    assert both.startswith("[Automatic static checks after your edits] 1 new error(s), 1 new warning(s)")
    assert both.endswith("Fix the errors; the warnings are the project's own lint rules: fix the ones on lines you wrote.")
    only_warnings = note_for_model(StaticOutcome(new=[warning], checked=["ruff"]))
    assert only_warnings.endswith("The warnings are the project's own lint rules: fix the ones on lines you wrote.")
    assert note_for_model(StaticOutcome(new=[error], checked=["ruff"])).endswith("Fix the errors before going on.")
    # pyflakes has no project configuration: the note as before
    flakes = [Problem("pyflakes", "mod.py", 6, "", "undefined name 'x'", "error"),
              Problem("pyflakes", "mod.py", 2, "", "'json' imported but unused", "warning")]
    plain = note_for_model(StaticOutcome(new=flakes, checked=["pyflakes"]))
    assert plain.endswith("Fix the errors before going on.") and "project's own lint rules" not in plain
