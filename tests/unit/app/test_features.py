"""
engine/app/features.py (I217 M2): every HTTP router belongs to one feature; the profile `full` (the default) builds
the same application as before (docs/openapi.json, test_openapi_contract.py); minimal / coding / custom / disabled
include only their features' routers; unknown names are reported and change nothing; GET /api/features reads it.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from engine.app import features

ROOT = Path(__file__).resolve().parents[3]
LOCAL = ("127.0.0.1", 50000)


def _settings(profile="full", custom=(), disabled=()):
    return SimpleNamespace(features=SimpleNamespace(profile=profile, custom=list(custom), disabled=list(disabled)))


def test_every_router_of_the_engine_has_a_feature():
    listed = {spec for _, spec in features.ROUTERS}
    assert {feature for feature, _ in features.ROUTERS} <= set(features.FEATURES)
    found = set()
    for path in sorted((ROOT / "engine" / "api").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and \
                    getattr(node.value.func, "id", "") == "APIRouter":
                found |= {f"{module}:{target.id}" for target in node.targets if isinstance(target, ast.Name)}
    assert found == listed, f"routers without a feature: {sorted(found - listed)}; stale: {sorted(listed - found)}"
    for spec in listed:
        module, attribute = spec.split(":")
        assert hasattr(importlib.import_module(module), attribute)


def test_profiles_choose_the_features():
    assert features.active(_settings()) == set(features.FEATURES)
    assert features.active(_settings("minimal")) == {"core"}
    assert features.active(_settings("coding")) == {"core", "memory", "knowledge", "coding"}
    assert features.active(_settings("custom", ["voice", "nope"])) == {"core", "voice"}
    assert features.active(_settings("full", disabled=["channels", "core"])) == set(features.FEATURES) - {"channels"}
    assert features.active(_settings("weird")) == set(features.FEATURES)            # an unknown profile = full
    assert features.problems(_settings("weird", ["nope"], ["core"])) == [
        "features.profile: unknown profile 'weird' (one of full, minimal, coding, custom)",
        "features.custom: unknown feature 'nope'", "features.disabled: \"core\" cannot be turned off"]
    assert features.problems(_settings()) == []


def test_a_minimal_engine_serves_only_its_routes(isolated_settings):
    from engine.main import create_app

    isolated_settings.features.profile = "minimal"
    try:
        app = create_app()
        paths = set(app.openapi()["paths"])
        with TestClient(app, client=LOCAL) as owner:
            listed = owner.get("/api/features").json()
            config = owner.get("/api/config")
            voice = owner.get("/api/personas")
    finally:
        isolated_settings.features.profile = "full"
    assert listed["profile"] == "minimal" and listed["problems"] == []
    assert [f["name"] for f in listed["features"] if f["active"]] == ["core"]
    assert config.status_code == 200 and voice.status_code == 404
    assert "/api/chat" in paths and not any(path.startswith("/v1/") for path in paths)
    full_paths = set(create_app().openapi()["paths"])
    assert paths < full_paths and len(full_paths) - len(paths) > 100


# --------------------------------------------------------------------------- #
# Tools per feature (catalogue) and a real minimal engine in a fresh process
# --------------------------------------------------------------------------- #

def test_every_catalogue_tool_has_a_feature_and_the_full_order_is_kept():
    from engine.tools.framework import catalogue
    from engine.tools.framework.registry import default_tools

    assert {feature for feature, _ in catalogue.TOOLS} <= set(features.FEATURES)
    every = default_tools()
    assert [type(tool).__name__ for tool in every] == [spec.split(":")[1] for _, spec in catalogue.TOOLS]
    core = default_tools(["core"])
    assert 20 < len(core) < len(every) and {t.name for t in core} >= {"read_file", "web_search", "find_tools"}


MINIMAL_CHILD = r"""
import asyncio, os, sys, json
from pathlib import Path
sys.path.insert(0, os.getcwd())
from tests.support import network_guard
network_guard.install()
import tests.conftest as setup
folder = Path(sys.argv[1]); folder.mkdir(parents=True, exist_ok=True)
config = setup.write_isolated_config(folder)
config.write_text(config.read_text(encoding="utf-8") + "\nfeatures:\n  profile: minimal\n", encoding="utf-8")
os.environ["CARLEGID_CONFIG"] = str(config)
from engine.core import settings as settings_module
settings_module.get_settings.cache_clear()
settings = settings_module.get_settings()
settings.ensure_directories()
from engine.app.container import build_services
services = build_services(settings)
from tests.support.reliability_chat import MODEL, ScriptedModel, drain, final_chunk
from engine.llm.catalogue.model_registry import ModelInfo
from types import SimpleNamespace

async def model_of(name):
    return ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192) if name == MODEL else None

async def nothing(*args, **kwargs):
    return []

async def num_ctx(*args, **kwargs):
    return {"num_ctx": 8192}

async def where():
    return SimpleNamespace(short=lambda: "")

async def title(*args, **kwargs):
    return "Title"

async def side(*args, **kwargs):
    return {"content": ""}

services.models.get, services.models.list_models = model_of, nothing
services.memory_planner.options_for, services.location.current = num_ctx, where
services.title_generator.generate, services.ollama.chat, services.ollama.embed = title, side, nothing
services.settings.memory.auto_extract = False
services.ollama.chat_stream = ScriptedModel([[final_chunk("One.")], [final_chunk("Two.")]])
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
runner = ChatRunner(services)
chat = services.conversations.create_conversation(model=MODEL)

async def turns():
    for text in ("hello", "again"):
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=text, model=MODEL)))

asyncio.run(turns())
from fastapi.testclient import TestClient
from engine.main import create_app
with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:     # the real lifespan: jobs, warm-up, stop
    ready = client.get("/api/ready").json()
ABSENT = ("engine.knowledge.knowledge_index", "engine.llm.backends.llamacpp", "engine.llm.activation_steering",
          "engine.domains.computing", "engine.formats.midi", "engine.integrations.forge",
          "engine.integrations.homeassistant", "engine.assistant.scheduler.batch_jobs", "engine.tools.media.generation",
          "engine.integrations.comfyui.server_manager", "engine.assistant.speech.speech_override",
          "engine.domains.everyday.presence",
          "engine.coding.verification.session", "engine.coding.verification.app_check")
print(json.dumps({"absent_but_loaded": sorted(n for n in sys.modules for p in ABSENT if n == p or n.startswith(p + ".")),
                  "comfyui_loaded": "engine.integrations.comfyui.server_manager" in sys.modules,
                  "ready_comfyui": ready["components"]["comfyui"],
"tools": sorted(t.name for t in services.tools.all()),
                  "answers": [m["content"] for m in services.conversations.list_messages(chat["id"]) if m["role"] == "assistant"],
                  "media_loaded": "engine.tools.media.generation" in sys.modules,
                  "domain_agents_loaded": any(n.startswith("engine.domains.") and n.endswith(".agent") for n in sys.modules)}))
"""


def test_a_minimal_engine_builds_only_core_tools_and_chats(tmp_path):
    import json
    import subprocess
    import sys

    from engine.tools.framework.registry import default_tools

    import os

    # the code is measured, never this machine: no local overlay, as on any other computer
    child_env = {**os.environ, "CARLEGID_LOCAL_CONFIG": str(tmp_path / "no-local-overlay.yaml")}
    done = subprocess.run([sys.executable, "-c", MINIMAL_CHILD, str(tmp_path / "carlegid")], cwd=ROOT,
                          capture_output=True, text=True, timeout=300, env=child_env)
    assert done.returncode == 0, done.stderr[-3000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    core = {t.name for t in default_tools(["core"])}
    others = {t.name for t in default_tools()} - core
    assert core <= set(result["tools"]) and not others & set(result["tools"])   # + the runner's own chat tools
    assert result["answers"] == ["One.", "Two."]
    assert result["media_loaded"] is False and result["domain_agents_loaded"] is False
    assert result["comfyui_loaded"] is False and "not in this profile" in str(result["ready_comfyui"])
    assert result["absent_but_loaded"] == []        # the packages a minimal engine no longer loads (I217 M3)


FULL_JOBS = ["Daily backup", "Database checkpoint", "Document index refresh", "Document index upgrade",
             "Close idle Python sessions", "Close idle Julia sessions", "Close idle terminals",
             "Close idle browser sessions", "Arena worktree cleanup", "Conversation indexing",
             "Chat topics for the archive", "Temporary chat cleanup", "Trash retention", "Learning from feedback",
             "Nightly batch jobs", "To-do reminders", "Briefing cards", "Presence",
             "Pull request reviews", "@carlegid bot"]


def test_system_jobs_follow_the_profile(isolated_settings):
    """Full: the 20 jobs, in order; minimal: only the core's (backup, checkpoint, chats, trash, to-dos)."""
    from engine.main import create_app

    def jobs(profile: str) -> list[str]:
        isolated_settings.features.profile = profile
        try:
            with TestClient(create_app(), client=LOCAL) as owner:
                return [job["name"] for job in owner.get("/api/jobs/system").json()]
        finally:
            isolated_settings.features.profile = "full"

    assert jobs("full") == FULL_JOBS
    assert jobs("minimal") == ["Daily backup", "Database checkpoint", "Chat topics for the archive",
                               "Temporary chat cleanup", "Trash retention", "To-do reminders"]


def test_every_route_is_warmed_at_start_up(isolated_settings):
    """I219-18: the first request to a late route built ~324 route schemas on the loop (250 ms); warmed in a thread."""
    from engine.app.warm_up import warm_routes
    from engine.main import create_app

    app = create_app()
    assert warm_routes(app) == len(app.router.routes) > 50


def test_a_request_during_the_route_walk_awaits_it_off_the_loop():
    """PERF1: a request arriving while the thread walks the routes awaits the walk's end (the loop stays free) instead
    of building the routes itself on the loop; with no walk (no event) or after it, nothing waits."""
    import asyncio
    from types import SimpleNamespace

    from engine.app.warm_up import RoutesWarmGate

    async def scenario():
        reached = []

        async def inner(scope, receive, send):
            reached.append(scope["path"])

        app = SimpleNamespace(state=SimpleNamespace(routes_warm=asyncio.Event()))
        gate = RoutesWarmGate(inner)
        waiting = asyncio.create_task(gate({"type": "http", "path": "/a", "app": app}, None, None))
        beats = 0
        for _ in range(5):                                    # the loop runs while the request waits
            await asyncio.sleep(0)
            beats += 1
        before = list(reached)
        app.state.routes_warm.set()
        await waiting
        await gate({"type": "http", "path": "/b", "app": app}, None, None)
        await gate({"type": "lifespan", "path": "", "app": SimpleNamespace(state=SimpleNamespace())}, None, None)
        return before, reached, beats

    before, reached, beats = asyncio.run(scenario())
    assert before == [] and reached == ["/a", "/b", ""] and beats == 5
