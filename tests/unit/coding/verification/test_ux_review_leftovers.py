"""
I10: the small items the code review of 2026-10-08 left open, each with a regression test.

  - push: the endpoint of a network user's subscription is checked again at send time (DNS rebinding after subscribe);
  - verification history: one shared ProjectHistory per project (no last-save-wins), the save off the event loop,
    an older slower write never replaces a newer one;
  - app check: `_Cdp.read` fails the pending calls when the socket closes cleanly (not at their timeout);
  - `parse_workspace_output` with spaces in the folder names;
  - bounded per-process state: `code_map._symbol_cache` (LRU), the per-chat localization registry, finished background
    processes;
  - `model_registry.import_gguf` has a time limit that grows with the file;
  - interface: attachments without an id are all shown; camera / wake word / voice input races.
"""

from __future__ import annotations

import asyncio
import json
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

SUBSCRIPTION = {"endpoint": "https://push.example.org/sub/1", "keys": {"p256dh": "key", "auth": "secret"}}


# --------------------------------------------------------------------------- #
# Push: endpoint re-checked at send time for network users
# --------------------------------------------------------------------------- #

def _push(services, tmp_path, monkeypatch, verdicts):
    from engine.integrations import push_notifications
    from engine.integrations.push_notifications import PushService

    service = PushService(services.database, tmp_path / "push", backend="builtin")
    sent: list[str] = []
    monkeypatch.setattr(service, "public_key", lambda: "k")
    monkeypatch.setattr(service, "_send_one", lambda row, payload, address=None: sent.append(row["endpoint"]))
    checked: list[str] = []

    async def fake_check(url):
        checked.append(url)
        return verdicts.get(url), None if verdicts.get(url) else "93.184.216.34"

    monkeypatch.setattr(push_notifications, "resolve_public_url", fake_check)
    return service, sent, checked


def test_network_user_endpoint_rechecked_at_send_and_skipped_when_now_internal(services, tmp_path, monkeypatch):
    user = services.users.register("lan_user", "a long password 1", role="user")
    service, sent, checked = _push(services, tmp_path, monkeypatch,
                                   {SUBSCRIPTION["endpoint"]: "internal network address: not allowed"})
    service.subscribe(user["id"], SUBSCRIPTION, restricted=True)
    assert asyncio.run(service.send(user["id"], "t", "b")) == 0
    assert checked == [SUBSCRIPTION["endpoint"]] and sent == []          # the name now points into the LAN: no POST
    assert service.count(user["id"]) == 1                                # not removed: it may become public again


def test_network_user_public_endpoint_still_delivered(services, tmp_path, monkeypatch):
    user = services.users.register("lan_user2", "a long password 1", role="user")
    service, sent, checked = _push(services, tmp_path, monkeypatch, {})
    service.subscribe(user["id"], SUBSCRIPTION)                           # legacy row (restricted=0): role decides
    assert asyncio.run(service.send(user["id"], "t", "b")) == 1
    assert checked == [SUBSCRIPTION["endpoint"]] and sent == [SUBSCRIPTION["endpoint"]]


def test_owner_subscription_is_not_rechecked(services, tmp_path, monkeypatch):
    service, sent, checked = _push(services, tmp_path, monkeypatch, {})
    service.subscribe(None, SUBSCRIPTION)
    assert asyncio.run(service.send(None, "t", "b")) == 1
    assert checked == [] and sent == [SUBSCRIPTION["endpoint"]]


def test_subscribe_route_marks_network_subscriptions(services):
    from engine.api.routes.devices import push as routes_push
    from engine.security.auth.access_policy import Access

    calls = []
    services.push.subscribe = lambda user_id, subscription, restricted=False: calls.append(restricted)

    async def no_problem(url):
        return None

    routes_push.check_public_url, original = no_problem, routes_push.check_public_url
    try:
        body = routes_push.SubscriptionBody(subscription=SUBSCRIPTION)
        services.push.count = lambda user_id: 1
        asyncio.run(routes_push.subscribe(body, Access({"id": "u", "role": "user"}, local=False), services))
        asyncio.run(routes_push.subscribe(body, Access(None, local=True), services))
    finally:
        routes_push.check_public_url = original
    assert calls == [True, False]


# --------------------------------------------------------------------------- #
# Verification history
# --------------------------------------------------------------------------- #

def test_history_is_shared_per_project_so_no_save_drops_the_other(tmp_path):
    from engine.coding.verification.history import ProjectHistory

    root = tmp_path / "proj"
    root.mkdir()
    store = tmp_path / "store"
    first = ProjectHistory.for_project(store, root)
    second = ProjectHistory.for_project(store, root)
    assert first is second                                           # two chats on one project: one object
    first.data["full"]["pytest"] = 10.0
    asyncio.run(first.save_async())
    second.data["full"]["jest"] = 20.0
    asyncio.run(second.save_async())
    saved = json.loads(next(store.glob("*.json")).read_text())
    assert saved["full"] == {"pytest": 10.0, "jest": 20.0}           # before: the last save won
    other = ProjectHistory.for_project(store, tmp_path)              # another project: its own history
    assert other is not first
    assert ProjectHistory.for_project(None, root) is not ProjectHistory.for_project(None, root)   # in memory: private


def test_history_save_runs_off_the_event_loop_and_older_write_never_wins(tmp_path, monkeypatch):
    from engine.coding.verification.history import ProjectHistory

    root = tmp_path / "p"
    root.mkdir()
    history = ProjectHistory(tmp_path / "store", root)
    threads = []
    original = ProjectHistory._write

    def spy(self, text, generation):
        threads.append(threading.current_thread() is threading.main_thread())
        original(self, text, generation)

    monkeypatch.setattr(ProjectHistory, "_write", spy)
    history.data["full"]["x"] = 1.0
    asyncio.run(history.save_async())
    assert threads == [False]                                        # written in a worker thread
    old_text, old_generation = history._snapshot()                   # an older snapshot written late
    history.data["full"]["x"] = 2.0
    history.save()
    history._write(old_text, old_generation)
    assert json.loads(history._path.read_text())["full"]["x"] == 2.0


def test_verification_session_uses_the_shared_history(tmp_path):
    from engine.coding.verification.session import VerificationSession

    root = tmp_path / "proj"
    root.mkdir()
    one = VerificationSession(root, store_dir=tmp_path / "store", work_dir=tmp_path / "w1")
    two = VerificationSession(root, store_dir=tmp_path / "store", work_dir=tmp_path / "w2")
    assert one.history is two.history


# --------------------------------------------------------------------------- #
# App check: a clean close fails the pending calls at once
# --------------------------------------------------------------------------- #

class _ClosingSocket:
    def __init__(self):
        self.sent = []
        self.close_now = asyncio.Event()

    async def send(self, text):
        self.sent.append(text)

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self.close_now.wait()
        raise StopAsyncIteration                                    # clean close: the iteration simply ends


def test_cdp_pending_call_fails_when_the_socket_closes_cleanly():
    from engine.coding.verification.app_check import _Cdp

    async def scenario():
        socket = _ClosingSocket()
        cdp = _Cdp(socket)
        reader = asyncio.create_task(cdp.read())
        call = asyncio.create_task(cdp.call("Page.navigate", {"url": "about:blank"}, timeout=30))
        await asyncio.sleep(0)
        started = time.monotonic()
        socket.close_now.set()
        with pytest.raises(RuntimeError, match="browser connection closed"):
            await call
        await reader
        with pytest.raises(RuntimeError, match="browser connection closed"):
            await cdp.call("Runtime.evaluate")                       # later calls fail at once too
        return time.monotonic() - started

    assert asyncio.run(scenario()) < 5                               # not the 30 s timeout


# --------------------------------------------------------------------------- #
# Workspace output with spaces in the folder names
# --------------------------------------------------------------------------- #

def test_parse_workspace_output_with_spaces_in_folder_names():
    from engine.coding.verification.adapters.common import PACKAGE_MARK
    from engine.coding.verification.adapters.results import parse_workspace_output
    from engine.coding.verification.evidence import FAILED, PASSED

    # The real shell output of the markers commands.py writes (quoted folder, unquoted by echo)
    script = "\n".join(f"echo {PACKAGE_MARK} begin {shlex.quote(folder)}; echo 'AssertionError: x'; "
                       f"echo {PACKAGE_MARK} end {shlex.quote(folder)} {code}"
                       for folder, code in (("packages/my app", 1), ("packages/plain", 0), ("a  b", 0)))
    output = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, timeout=30).stdout
    outcome = parse_workspace_output(output)
    assert outcome.statuses == {"packages/my app::test": FAILED, "packages/plain::test": PASSED, "a  b::test": PASSED}
    assert "AssertionError" in outcome.failures["packages/my app::test"]


# --------------------------------------------------------------------------- #
# Bounded per-process state
# --------------------------------------------------------------------------- #

def test_symbol_cache_is_a_bounded_lru(tmp_path, monkeypatch):
    from engine.coding.analysis import code_map

    monkeypatch.setattr(code_map, "SYMBOL_CACHE_FILES", 3)
    monkeypatch.setattr(code_map, "_symbol_cache", code_map.OrderedDict())
    files = []
    for index in range(5):
        path = tmp_path / f"m{index}.py"
        path.write_text(f"def f{index}():\n    return {index}\n")
        files.append(path)
    for path in files[:3]:
        code_map.file_symbols(path)
    code_map.file_symbols(files[0])                                  # used again: most recent
    code_map.file_symbols(files[3])
    code_map.file_symbols(files[4])
    assert list(code_map._symbol_cache) == [files[0], files[3], files[4]]
    assert code_map.SYMBOL_CACHE_FILES == 3 and len(code_map._symbol_cache) <= 3
    assert [s.name for s in code_map.file_symbols(files[1])] == ["f1"]   # evicted files are simply parsed again


def test_symbol_cache_bound_is_relative_to_the_map_scan():
    from engine.coding.analysis import code_map

    assert code_map.SYMBOL_CACHE_FILES >= code_map.MAX_FILES_SCANNED


def test_localization_registry_keeps_the_most_recent_chats(monkeypatch):
    from engine.coding.analysis import localization

    monkeypatch.setattr(localization.model, "MAX_REMEMBERED_CHATS", 2)

    class Services:
        pass

    services = Services()
    for chat in ("a", "b", "c"):
        localization.remember(services, chat, f"result-{chat}")
    registry = getattr(services, localization.REGISTRY_ATTRIBUTE)
    assert list(registry) == ["b", "c"]
    localization.remember(services, "b", "again")
    localization.remember(services, "d", "result-d")
    assert list(registry) == ["b", "d"] and registry["b"] == "again"


class _Done:
    def __init__(self, returncode):
        self.returncode = returncode
        self.pid = 0


def test_finished_background_processes_are_forgotten(tmp_path, monkeypatch):
    from engine.coding.workspace import shell_sessions
    from engine.coding.workspace.shell_sessions import BackgroundProcess, ShellSessionManager

    monkeypatch.setattr(shell_sessions, "MAX_FINISHED_PER_CHAT", 2)
    manager = ShellSessionManager()
    now = time.time()
    processes = {f"p{i}": BackgroundProcess(f"p{i}", "cmd", _Done(0), tmp_path / f"p{i}.log", started=now - 10 + i)
                 for i in range(4)}
    processes["server"] = BackgroundProcess("server", "serve", _Done(None), tmp_path / "s.log", started=now - 99999)
    manager._background["chat"] = processes
    manager._forget_finished("chat")
    assert sorted(manager.background("chat")) == ["p2", "p3", "server"]      # oldest finished dropped; running kept
    for process in manager.background("chat").values():
        process.started = now - shell_sessions.IDLE_TIMEOUT_S - 10
    asyncio.run(manager.close_idle())
    assert list(manager.background("chat")) == ["server"]                    # a running process is never dropped
    manager._background["other"] = {"old": BackgroundProcess("old", "x", _Done(1), tmp_path / "o.log",
                                                             started=now - shell_sessions.IDLE_TIMEOUT_S - 10)}
    asyncio.run(manager.close_idle())
    assert "other" not in manager._background                                # an empty chat entry goes too


# --------------------------------------------------------------------------- #
# Import of a GGUF: generous time limit
# --------------------------------------------------------------------------- #

def test_import_timeout_grows_with_the_file():
    from engine.llm.catalogue.model_registry import IMPORT_BASE_S, import_timeout_s

    assert import_timeout_s(0) == IMPORT_BASE_S
    assert import_timeout_s(20 * 1024 ** 3) > import_timeout_s(4 * 1024 ** 3) > IMPORT_BASE_S + 60
    assert import_timeout_s(-1) == IMPORT_BASE_S


def test_import_gguf_stuck_create_is_killed(tmp_path, monkeypatch):
    from engine.llm.catalogue import model_registry
    from engine.llm.catalogue.model_registry import ModelInfo, ModelRegistry

    gguf = tmp_path / "m.gguf"
    gguf.write_bytes(b"GGUF" + b"\0" * 64)
    registry = ModelRegistry.__new__(ModelRegistry)

    async def get(name):
        return ModelInfo(name=name, source="importable", gguf_path=str(gguf), size_bytes=68)

    registry.get = get
    killed = []

    class Stuck:
        returncode = None

        async def communicate(self):
            await asyncio.sleep(3600)

        def kill(self):
            killed.append(True)
            self.returncode = -9

        async def wait(self):
            return -9

    async def fake_exec(*args, **kwargs):
        return Stuck()

    monkeypatch.setattr(model_registry.shutil, "which", lambda name: "/usr/bin/ollama")
    monkeypatch.setattr(model_registry.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(model_registry, "import_timeout_s", lambda size: 0.05)
    monkeypatch.setattr(model_registry, "build_modelfile", lambda *args: "FROM x\n")
    with pytest.raises(RuntimeError, match="did not finish"):
        asyncio.run(registry.import_gguf("m"))
    assert killed == [True]


# --------------------------------------------------------------------------- #
# Interface
# --------------------------------------------------------------------------- #

@needs_node
def test_attachments_without_id_are_all_shown():
    out = run_node("""
const { AssistantTurnView: AssistantTurn } = await import("__JS__/components/turn_views.js");
const turn = Object.create(AssistantTurn.prototype);
Object.assign(turn, { attachments: document.createElement("div"), attachmentIds: new Set(), segments: [],
  context: { client: { fileUrl: (f) => f.url } } });
turn.addAttachment({ kind: "file", name: "a.txt", url: "/a" });
turn.addAttachment({ kind: "file", name: "b.txt", url: "/b" });
turn.addAttachment({ id: "x", kind: "file", name: "c.txt", url: "/c" });
turn.addAttachment({ id: "x", kind: "file", name: "c.txt", url: "/c" });       // same id: once
console.log(JSON.stringify({ shown: turn.attachments.children.length }));
""")
    assert out == {"shown": 3}


@needs_node
def test_camera_turned_off_while_the_permission_is_asked_stays_off():
    out = run_node("""
const { CameraMode } = await import("__JS__/components/camera_mode.js");
const permission = deferred();
let released = 0;
globalThis.isSecureContext = true;
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: () => permission.p, enumerateDevices: async () => [] } };
const camera = Object.create(CameraMode.prototype);
Object.assign(camera, { devices: [], deviceIndex: 0, facingMode: "user", stream: null, snapshot: null,
  commentary: false, client: {}, updateIndicators() {}, buildPanel() { this.panel = {}; this.video = { play: async () => {} }; } });
const starting = camera.start();
camera.start();                                   // second click while asking: ignored
camera.stop();                                    // turned off before the browser answered
permission.resolve({ getTracks: () => [{ stop: () => { released += 1; } }], getVideoTracks: () => [] });
await starting;
const toasts = document.getElementById("toast-layer").children.map((n) => n.textContent);
console.log(JSON.stringify({ active: camera.active, released, starting: camera.starting, toasts: toasts.length }));
""")
    assert out == {"active": False, "released": 1, "starting": False, "toasts": 0}


@needs_node
def test_camera_stopped_during_device_listing_does_not_crash():
    out = run_node("""
const { CameraMode } = await import("__JS__/components/camera_mode.js");
const devices = deferred();
globalThis.isSecureContext = true;
const track = { stop() {}, addEventListener() {}, getSettings: () => ({}) };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [track], getVideoTracks: () => [track] }),
  enumerateDevices: () => devices.p } };
const camera = Object.create(CameraMode.prototype);
Object.assign(camera, { devices: [], deviceIndex: 0, facingMode: "user", stream: null, snapshot: null,
  commentary: false, client: {}, updateIndicators() {}, buildPanel() { this.panel = {}; this.video = { play: async () => {} }; } });
const starting = camera.start();
await tick(); await tick();
camera.stop();
devices.resolve([]);
await starting;
const toasts = document.getElementById("toast-layer").children.map((n) => n.textContent);
console.log(JSON.stringify({ active: camera.active, toasts }));
""")
    assert out == {"active": False, "toasts": []}


@needs_node
def test_wake_word_permission_refused_can_start_again():
    out = run_node("""
const { WakeWordListener } = await import("__JS__/components/wake_word.js");
let asked = 0;
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: async () => { asked += 1; throw new Error("NotAllowedError"); } } };
const listener = new WakeWordListener({ withToken: (u) => u, baseUrl: "http://x" }, () => {});
let errors = 0;
await listener.start().catch(() => { errors += 1; });
await listener.start().catch(() => { errors += 1; });
console.log(JSON.stringify({ asked, errors, active: listener.active }));
""")
    assert out == {"asked": 2, "errors": 2, "active": False}


@needs_node
def test_wake_word_restart_within_the_reconnect_delay_keeps_one_connection():
    out = run_node("""
const { WakeWordListener } = await import("__JS__/components/wake_word.js");
const timers = [];
globalThis.setTimeout = (fn) => { timers.push(fn); return timers.length; };
const sockets = [];
globalThis.WebSocket = class { constructor() { sockets.push(this); this.readyState = 1; } close() { this.closed = true; } };
globalThis.WebSocket.OPEN = 1;
const listener = new WakeWordListener({ withToken: (u) => u, baseUrl: "http://x" }, () => { woke += 1; });
let woke = 0;
listener.active = true; listener.session = 1;
listener.connect();
const first = sockets[0];
first.onclose();                                  // engine restarted: reconnection scheduled
listener.stop();                                  // stopped ...
listener.active = true; listener.session += 1;    // ... and started again before the delay
listener.connect();
timers.forEach((fn) => fn());                     // the old reconnection fires
first.onmessage({ data: JSON.stringify({ event: "wake" }) });       // the replaced socket never wakes
sockets[1].onmessage({ data: JSON.stringify({ event: "wake" }) });
console.log(JSON.stringify({ sockets: sockets.length, woke }));
""")
    assert out == {"sockets": 2, "woke": 1}


@needs_node
def test_voice_input_recorder_failing_to_start_releases_the_microphone():
    out = run_node("""
const { VoiceInput } = await import("__JS__/components/voice_input.js");
let released = 0;
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ stop: () => { released += 1; } }] }) } };
globalThis.MediaRecorder = class { constructor() { this.state = "inactive"; } static isTypeSupported() { return true; }
  addEventListener() {} start() { throw new Error("track ended"); } };
globalThis.EventTarget = class { dispatchEvent() {} addEventListener() {} };
const voice = new VoiceInput({});
let error = "";
await voice.listen().catch((e) => { error = e.message; });
console.log(JSON.stringify({ error, released, stream: voice.stream }));
""")
    assert out == {"error": "track ended", "released": 1, "stream": None}


@needs_node
def test_changed_javascript_syntax():
    for name in ("components/turn_views.js", "components/camera_mode.js", "components/wake_word.js",
                 "components/voice_input.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)
