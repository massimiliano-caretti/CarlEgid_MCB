"""
The cameras domain agent (engine/domains/everyday/cameras/agent.py + engine/domains/everyday/cameras/tools/), all mocked: no real
camera, no Blink, no model, no CarlEgid instance.

  - declaration valid and built in; offered on its Italian / English triggers, its files and "@cameras"; never on
    near-misses ("guardami dalla telecamera" is the user's webcam, "in the blink of an eye", "camera da letto");
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off, a camera turn offers the
    agent with the same enum in every request, the next unrelated turn is back to identical;
  - a delegated run: its tools (no delegation), the playbook, Blink declared online, the dependency report, a
    snapshot computed by (mocked) ffmpeg, kept in the archive and copied to the chat's outputs;
  - dependencies: install hints per OS; a missing ffmpeg / blinkpy is reported, nothing is contacted;
  - Blink (D41): no contact before the user's OK, unattended turns refused, the grant scope remembered, arming asks
    the tool confirmation AND the online consent;
  - owner only: a network user's turn never offers it, its main-loop tools and routes are refused;
  - main-loop tools keyword-only; safety confirmations; secrets masked; local vision analysis stored in the archive;
    the Home Assistant module is only a stub hook.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"


@pytest.fixture(autouse=True)
def fresh_dependency_cache():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _context(services, conversation_id=None, interactive=True, restricted=False, user_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted, user_id=user_id,
                       computer_access=not restricted), events


def _fake_ffmpeg(monkeypatch, calls=None):
    """ffmpeg.run writes a JPEG / MP4 to the output path (the last argument); nothing contacts a camera."""
    from engine.domains.everyday.cameras import ffmpeg as ff

    async def run(args, timeout):
        if calls is not None:
            calls.append(args)
        target = Path(args[-1])
        if target.suffix:
            target.write_bytes(JPEG if target.suffix in (".jpg", ".png") else b"\x00\x00\x00\x18ftypmp42")
        return b""

    monkeypatch.setattr(ff, "run", run)


def _run(tool_class, arguments, context):
    return asyncio.run(tool_class().run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.domains.everyday.cameras.agent import AGENT

    assert "engine.domains.everyday.cameras.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert registry.validate(AGENT) == [] and registry.get("cameras") is AGENT
    assert AGENT.owner_only and set(AGENT.auto_tools) <= {"camera_list", "camera_events", "camera_live",
                                                          "camera_read_events"}
    tools = {factory().name: factory() for factory in AGENT.agent_tools + AGENT.main_tools}
    assert all(tools[name].read_only for name in AGENT.auto_tools)              # auto = read-only only
    assert "Blink (Amazon cloud)" in registry.role_prompt(AGENT, None)


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    async def embed(model, texts):
        raise RuntimeError("no embeddings in this test")                        # deterministic matches only

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="e")),
                               ollama=SimpleNamespace(embed=embed))
    candidates = [c for c in registry.candidates(SimpleNamespace(agent=SimpleNamespace(domain_agents=True,
                                                                                         domain_agents_disabled=[])),
                                                  False) if c.name == "cameras"]
    decision = asyncio.run(on_demand.decide(services, candidates, text, files or []))
    return [(o.name, o.reason) for o in decision.offered]


@pytest.mark.parametrize("text", [
    "le telecamere di sorveglianza hanno visto qualcosa stanotte?", "cosa ha visto la telecamera del cancello?",
    "controlla la videosorveglianza", "il videocitofono ha registrato?", "mostrami le clip di movimento",
    "il modulo sync è offline", "telecamere blink: armale", "check my security cameras", "any CCTV footage?",
    "add an IP camera", "my video doorbell saw someone", "download the motion clips", "arm the Blink cameras",
    "add this RTSP stream", "find ONVIF devices", "the blink sync module is offline"])
def test_triggers_offer_the_agent(text):
    assert _decide(text) == [("cameras", "trigger")]


@pytest.mark.parametrize("text", [
    "guardami dalla telecamera", "dimmi cosa vedi nella webcam", "take a photo with the camera",
    "in the blink of an eye", "blink twice if you agree", "la camera da letto è fredda",
    "quanto costa una fotocamera reflex?", "the camera of my phone is broken"])
def test_near_misses_do_not_offer_it(text):
    assert _decide(text) == []


def test_files_and_mention_offer_it():
    assert _decide("what is in this file?", files=["door_onvif_events.xml"]) == [("cameras", "file")]
    assert _decide("summarise camera_events_20261010_220000.csv") == [("cameras", "file")]
    assert _decide("@cameras what happened tonight?") == [("cameras", "mention")]
    assert _decide("summarise events.xml") == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_camera_turn_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    from engine.domains.framework import registry
    # The other built-in agents stay out: with the test embeddings their similarity to any sentence is noise
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"cameras"})
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "cameras" not in _enum(plain)

    start = len(seen)
    _turn(runner, fake, chat, "did the security cameras record anything tonight?",
          scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
    requests = _requests(seen, start)
    assert len(requests) >= 2 and all("cameras" in _enum(r) for r in requests)
    assert len({r["schemas"] for r in requests}) == 1
    notes = {json.dumps(r["messages"][1:2], ensure_ascii=False) for r in requests}
    assert len(notes) == 1                                                      # the same turn note every request
    assert "- cameras: domain agent (Cameras): security cameras of the home" in json.dumps(
        requests[0]["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent_nor_its_tools(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "check the security cameras and the CCTV", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "cameras" not in request["schemas"] and "camera_list" not in request["schemas"]
    context, _ = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("cameras", "list the cameras", context))
    assert report.startswith("Unknown agent")
    tool = services.tools.get("camera_list")
    refusal = asyncio.run(check_restricted_call(tool, {}, context))
    assert refusal and "reserved to the owner" in refusal


def test_main_loop_tools_keyword_only(services):
    selector = services.tool_selector
    for name in ("camera_list", "camera_events"):
        tool = services.tools.get(name)
        assert tool.keyword_only and tool.owner_only and tool.read_only and selector._keyword_only(name)
    assert selector._optional_keyword_tools("show me the security cameras") == ["camera_list", "camera_events"]
    assert selector._optional_keyword_tools("cosa ha visto la telecamera del cancello?") == ["camera_list",
                                                                                             "camera_events"]
    assert selector._optional_keyword_tools("guardami dalla telecamera") == []
    assert selector._optional_keyword_tools("what is the weather?") == []
    assert services.permissions.policy_for("camera_list") == "auto"
    assert services.tools.get("camera_snapshot") is None                         # agent-only tools stay out


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_snapshot_computed_and_archived(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.everyday.cameras.archive import CameraArchive
    from engine.domains.everyday.cameras.store import CameraStore

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    CameraStore.for_services(services).add("Front door", rtsp_url="rtsp://admin:Zq9pw@10.0.0.5/live")
    calls = []
    _fake_ffmpeg(monkeypatch, calls)
    services.permissions.set_policy("camera_snapshot", "auto")
    context, _ = _context(services)
    start = len(seen)
    fake.scripts = [call("camera_snapshot", camera="front door"), {"message": {"content": "Snapshot taken."}, "done": True}]
    report, _ = asyncio.run(run_specialist("cameras", "take a snapshot of the front door", context))
    assert report == "Snapshot taken."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"camera_snapshot", "camera_analyze", "blink_arm", "camera_list", "camera_events"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Cameras" agent' in system and "NO face recognition" in system
    assert "Blink (Amazon cloud): Blink cameras and sync modules" in system and "needs the user's OK" in system
    if importlib.util.find_spec("blinkpy") is None:          # the report lists only what is missing (I180)
        assert "- blinkpy (" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Snapshot of Front door saved" in result and "Zq9pw" not in result
    assert calls and "rtsp://admin:Zq9pw@10.0.0.5/live" in calls[0]                # credentials only to ffmpeg
    item = CameraArchive.for_services(services).items()[-1]
    assert item.camera == "front-door" and item.kind == "snapshot" and Path(item.files[0]).read_bytes() == JPEG
    shown = context.workspace / "outputs" / Path(item.files[0]).name
    assert shown.read_bytes() == JPEG


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_install_hints_per_os_and_missing_ffmpeg(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.cameras.agent import AGENT
    from engine.domains.everyday.cameras.store import CameraStore
    from engine.domains.everyday.cameras.tools import CameraClipTool, CameraSnapshotTool

    ffmpeg = next(d for d in AGENT.dependencies if d.key == "ffmpeg")
    for os_name, command in (("linux", "sudo apt install ffmpeg"), ("windows", "winget install Gyan.FFmpeg"),
                             ("macos", "brew install ffmpeg")):
        assert f"`{command}`" in dependencies.missing_message(ffmpeg, os_name)
    blinkpy = next(d for d in AGENT.dependencies if d.key == "blinkpy")
    assert "pip install blinkpy" in dependencies.missing_message(blinkpy, "windows") and blinkpy.licence == "MIT"

    CameraStore.for_services(services).add("Garden", rtsp_url="rtsp://10.0.0.6/live")
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    called = []
    _fake_ffmpeg(monkeypatch, called)
    context, _ = _context(services)
    for tool in (CameraSnapshotTool, CameraClipTool):
        result = _run(tool, {"camera": "garden", "seconds": 5}, context)
        assert not result.ok and "FFmpeg is not installed: ask the user to install it" in result.output
        assert dependencies.install_command(ffmpeg) in result.output
    assert called == []


# --------------------------------------------------------------------------- #
# Blink: online after the user's OK (D41)
# --------------------------------------------------------------------------- #

class FakeSync:
    def __init__(self):
        self.arm, self.online, self.local_storage = False, True, False

    async def async_arm(self, value):
        self.arm = value


class FakeCamera:
    battery, temperature_c, wifi_strength, last_record = "ok", 21, -55, "2026-10-09 22:14"

    def __init__(self):
        self.arm = True

    async def async_arm(self, value):
        self.arm = value


class FakeBlink:
    made: list = []

    def __init__(self, auth_data):
        FakeBlink.made.append(auth_data)
        self.auth = SimpleNamespace(login_attributes={"token": "t0k", "refresh_token": "r"})
        self.sync = {"Home": FakeSync()}
        self.cameras = {"Porch": FakeCamera()}

    async def start(self):
        return True


@pytest.fixture()
def blink(services, monkeypatch):
    """blinkpy 'installed' (probe mocked) with a fake client; a login already saved."""
    from engine.domains.framework import dependencies
    from engine.domains.everyday.cameras import blink as blink_module

    real = dependencies._engine_module
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name == "blinkpy" or real(name))
    FakeBlink.made = []
    monkeypatch.setattr(blink_module, "default_factory", FakeBlink)
    blink_module.secret_store(services.settings.paths.data_dir).save(json.dumps({"token": "old"}))
    return FakeBlink


def _answering(services, events, decision):
    async def scenario(coroutine):
        task = asyncio.ensure_future(coroutine)
        while not task.done():
            await asyncio.sleep(0.005)
            for event in events:
                if event.type == "permission_request" and not event.data.get("_answered"):
                    event.data["_answered"] = True
                    services.permissions.resolve(event.data["request_id"], decision)
        return await task
    return scenario


def _dialogs(events):
    return [e.data for e in events if e.type == "permission_request"]


def test_blink_unattended_turn_refused_without_contact(services, blink):
    from engine.domains.everyday.cameras.tools import BlinkStatusTool

    context, events = _context(services, interactive=False)
    result = _run(BlinkStatusTool, {}, context)
    assert not result.ok and "has not allowed it yet" in result.output and "Nothing was sent" in result.output
    assert blink.made == [] and _dialogs(events) == []


def test_blink_denied_then_allowed_for_the_chat(services, blink):
    from engine.domains.everyday.cameras.tools import BlinkStatusTool

    context, events = _context(services)
    denied = asyncio.run(_answering(services, events, "deny")(BlinkStatusTool().run({}, context)))
    assert not denied.ok and "did not allow Blink" in denied.output and blink.made == []
    dialog = _dialogs(events)[0]
    assert dialog["tool"] == "online:blink" and dialog["online"]["label"] == "Blink (Amazon cloud)"
    assert "CarlEgid contacts it only with your OK" in dialog["summary"] and "Unofficial API" in dialog["summary"]

    allowed = asyncio.run(_answering(services, events, "allow_always")(BlinkStatusTool().run({}, context)))
    status = json.loads(allowed.output)
    assert status["cameras"][0]["name"] == "Porch" and status["cameras"][0]["temperature_c"] == 21
    assert status["sync_modules"] == [{"name": "Home", "armed": False, "online": True, "local_storage": False}]
    assert blink.made == [{"token": "old"}]
    assert services.online_consents.granted(None, context.conversation_id, "blink").scope == "chat"
    again = _run(BlinkStatusTool, {}, context)                                      # same chat: no new dialog
    assert again.ok and len(_dialogs(events)) == 2
    other, other_events = _context(services)
    asyncio.run(_answering(services, other_events, "deny")(BlinkStatusTool().run({}, other)))
    assert len(_dialogs(other_events)) == 1                                          # another chat asks again


def test_blink_arm_asks_confirmation_and_consent(services, blink, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.everyday.cameras.tools import BlinkArmTool

    assert BlinkArmTool().requires_confirmation({"target": "system", "armed": True}, None)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("blink_arm", "auto")                            # even "auto" asks
    context, events = _context(services)
    fake.scripts = [call("blink_arm", target="system", armed=True), {"message": {"content": "Armed."}, "done": True}]
    report, _ = asyncio.run(_answering(services, events, "allow_once")(run_specialist("cameras", "arm blink", context)))
    assert report == "Armed."
    assert [d["tool"] for d in _dialogs(events)] == ["blink_arm", "online:blink"]
    assert "Blink: Home armed" in json.dumps(seen[-1]["messages"])


def test_blink_login_two_factor_and_secrets_masked(services, blink, monkeypatch):
    from engine.domains.everyday.cameras.agent import BLINK
    from engine.domains.everyday.cameras import blink as blink_module
    from engine.domains.everyday.cameras.tools import BlinkLoginTool

    class NeedsCode(FakeBlink):
        async def start(self):
            self.key_required = True

        async def send_2fa_code(self, code):
            self.code = code

    monkeypatch.setattr(blink_module, "default_factory", NeedsCode)
    tool = BlinkLoginTool()
    arguments = {"action": "login", "email": "me@example.org"}
    assert tool.requires_confirmation(arguments, None) and tool.always_confirm(arguments, None)
    assert tool.redact_arguments({**arguments, "code": "123456"}, None)["code"] == "***"
    services.online_consents.grant(None, "x", BLINK, "always")                    # the user's permanent OK
    context, _ = _context(services)
    missing = _run(BlinkLoginTool, arguments, context)                            # no password saved yet
    assert not missing.ok and "CARLEGID_BLINK_PASSWORD" in missing.output
    blink_module.account_secrets(services.settings.paths.data_dir)[1].save("hunter2")   # the user's secret file
    first = _run(BlinkLoginTool, arguments, context)
    assert first.ok and "Blink sent a code" in first.output
    second = _run(BlinkLoginTool, {"action": "verify", "code": "123456"}, context)
    assert second.ok and "set up" in second.output
    stored = blink_module.secret_store(services.settings.paths.data_dir).token()
    assert json.loads(stored) == {"token": "t0k", "refresh_token": "r"} and "hunter2" not in stored
    assert _run(BlinkLoginTool, {"action": "logout"}, context).ok
    assert blink_module.secret_store(services.settings.paths.data_dir).token() == ""


def test_blinkpy_missing_is_reported_before_any_contact(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.everyday.cameras import blink as blink_module
    from engine.domains.everyday.cameras.tools import BlinkStatusTool

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    made = []
    monkeypatch.setattr(blink_module, "default_factory", lambda data: made.append(data))
    context, events = _context(services)
    result = _run(BlinkStatusTool, {}, context)
    assert not result.ok and "blinkpy is not installed" in result.output and made == [] and not _dialogs(events)


# --------------------------------------------------------------------------- #
# Safety, analysis, notifications, modules, routes
# --------------------------------------------------------------------------- #

def test_actions_that_change_something_always_ask(services):
    from engine.domains.everyday.cameras import tools

    assert tools.CameraConfigureTool().requires_confirmation({"action": "add", "name": "x"}, None)
    assert tools.CameraPtzTool().requires_confirmation({"camera": "x"}, None)
    assert tools.CameraArchiveCleanupTool().requires_confirmation({"apply": True}, None)
    assert not tools.CameraArchiveCleanupTool().requires_confirmation({}, None)
    notify = tools.CameraNotifyTool()
    assert notify.requires_confirmation({"text": "x", "channel": "telegram"}, None)
    assert notify.remote_destination({"text": "x", "channel": "telegram"}, None) == "telegram"
    assert not notify.requires_confirmation({"text": "x"}, None)
    safe = tools.CameraConfigureTool().redact_arguments(
        {"action": "add", "name": "x", "rtsp_url": "rtsp://admin:pw@cam/s", "password": "pw"}, None)
    assert safe["password"] == "***" and safe["rtsp_url"] == "rtsp://***@cam/s"


def test_configure_list_and_the_home_assistant_module(services):
    from engine.domains.everyday.cameras.tools import CameraConfigureTool, CameraListTool

    context, _ = _context(services)
    saved = _run(CameraConfigureTool, {"action": "add", "name": "Garage", "rtsp_url": "rtsp://u:pw@10.0.0.9/s",
                                       "place": "garage"}, context)
    assert saved.ok and "pw" not in saved.output and '"credentials": "stored"' in saved.output
    listed = json.loads(_run(CameraListTool, {}, context).output)
    assert [c["id"] for c in listed["cameras"]] == ["garage"]
    modules = {m["module"]: m for m in listed["modules"]}
    assert modules["homeassistant"]["available"] is False and "your Home Assistant server" in modules["homeassistant"]["note"]
    assert modules["blink"]["online"] and not modules["rtsp"]["online"]
    assert _run(CameraConfigureTool, {"action": "remove", "name": "garage"}, context).ok


def test_analysis_by_the_local_model_updates_the_archive(services, monkeypatch):
    from engine.domains.everyday.cameras.archive import CameraArchive
    from engine.domains.everyday.cameras.tools import CameraAnalyzeTool, CameraEventsTool
    from engine.llm.catalogue.model_registry import ModelInfo

    archive = CameraArchive.for_services(services)
    path = archive.media_path("front-door", "snapshot", "jpg")
    path.write_bytes(JPEG)
    item = archive.add("front-door", "snapshot", [path])
    asked = []

    async def first_with(capability, preferred=None):
        return ModelInfo(name="local-vl:4b", capabilities=["vision"])

    async def chat(model, messages, think=None, **kwargs):
        asked.append(model)
        return {"content": '{"relevant": true, "subjects": ["courier", "parcel"], "false_alarm": "none", '
                           '"description": "A courier leaves a parcel at the door."}'}

    monkeypatch.setattr(services.models, "first_with", first_with)
    monkeypatch.setattr(services.ollama, "chat", chat)
    monkeypatch.setattr("engine.formats.photos.convert.vision_bytes", lambda p: None)
    context, _ = _context(services)
    result = _run(CameraAnalyzeTool, {"item_ids": [item.id], "focus": "when did the courier come?"}, context)
    assert result.ok and "no face recognition" in result.output and asked == ["local-vl:4b"]
    stored = archive.get(item.id)
    assert stored.subjects == ["courier", "parcel"] and stored.relevant is True
    found = _run(CameraEventsTool, {"text": "courier"}, context)
    assert "A courier leaves a parcel" in found.output and item.id in found.output

    async def cloud(capability, preferred=None):
        return ModelInfo(name="big-vl:cloud", capabilities=["vision"])

    monkeypatch.setattr(services.models, "first_with", cloud)
    refused = _run(CameraAnalyzeTool, {"item_ids": [item.id]}, context)
    assert not refused.ok and "only locally" in refused.output and asked == ["local-vl:4b"]


def test_notify_goes_to_the_owner_notifications(services, monkeypatch):
    from engine.domains.everyday.cameras.tools import CameraNotifyTool

    sent = []
    monkeypatch.setattr(services, "scheduler", SimpleNamespace(tasks=SimpleNamespace(
        notify=lambda *args, **kwargs: sent.append(args))))
    context, _ = _context(services)
    assert _run(CameraNotifyTool, {"text": "A courier is at the door."}, context).ok
    assert sent and sent[0][2] == "A courier is at the door."


def test_clip_length_is_bounded(services, monkeypatch):
    from engine.domains.everyday.cameras.store import CameraStore
    from engine.domains.everyday.cameras.tools import CameraClipTool

    CameraStore.for_services(services).add("Garden", rtsp_url="rtsp://10.0.0.6/live")
    _fake_ffmpeg(monkeypatch)
    context, _ = _context(services)
    too_long = _run(CameraClipTool, {"camera": "garden", "seconds": 3600}, context)
    assert not too_long.ok and "does not record continuously" in too_long.output
    clip = _run(CameraClipTool, {"camera": "garden", "seconds": 5}, context)
    assert clip.ok and clip.files and clip.files[0].suffix == ".mp4"


def test_routes_owner_only(isolated_settings, monkeypatch):
    from engine.api.routes.devices import security_cameras as routes_cameras
    from engine.domains.everyday.cameras.store import CameraStore
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        CameraStore.for_services(services).add("Porch", rtsp_url="rtsp://u:pw@10.0.0.7/s")
        listed = local.get("/api/cameras").json()
        assert [c["id"] for c in listed["cameras"]] == ["porch"] and "pw" not in json.dumps(listed)
        network = TestClient(app, client=("192.168.1.50", 50000))
        assert network.get("/api/cameras").status_code in (401, 403)
        assert network.get("/api/cameras/porch/live").status_code in (401, 403)
        assert local.get("/api/cameras/nope/live").status_code == 404
        monkeypatch.setattr(routes_cameras, "_ffmpeg", lambda: "")
        assert local.get("/api/cameras/porch/live").status_code == 503


def test_live_views_opened_together_never_exceed_the_limit_and_a_silent_camera_times_out():
    import sys
    import time

    from engine.api.routes.devices import security_cameras as routes_cameras

    # A "camera" that sends one frame, then nothing (a stuck RTSP stream)
    silent = [sys.executable, "-c", "import sys, time; sys.stdout.write('frame'); sys.stdout.flush(); time.sleep(30)"]

    async def drain(seconds):
        return [chunk async for chunk in routes_cameras._stream(silent, seconds)]

    async def together():
        return await asyncio.gather(*(drain(0.5) for _ in range(routes_cameras.MAX_LIVE + 1)))

    started = time.monotonic()
    results = asyncio.run(together())
    assert time.monotonic() - started < 10                         # the deadline holds although no frame comes
    assert sum(1 for chunks in results if chunks) == routes_cameras.MAX_LIVE      # the extra view got nothing
    assert all(chunks in ([], [b"frame"]) for chunks in results)
    assert not routes_cameras._live                                # every slot released


def test_the_home_assistant_module_loads_without_the_agent_module():
    """In a fresh process: the lazy manifests never import homeassistant/agent.py, the real module must still come."""
    code = ("import sys\n"
            "from engine.domains.everyday.cameras import modules\n"
            "module = modules.get_module('homeassistant')\n"
            "assert 'engine.domains.everyday.homeassistant.agent' not in sys.modules\n"
            "assert module.snapshot is not None and module.list_cameras is not None\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                            cwd=Path(__file__).resolve().parents[5])
    assert result.returncode == 0, result.stderr
