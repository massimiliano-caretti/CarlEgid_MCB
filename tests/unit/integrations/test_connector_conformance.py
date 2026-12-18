"""
Conformance of every chat channel and every native connector to the contract of docs/EXTENDING.md:

  - start / stop idempotent: stop before start and twice is a no-op, start twice gives one worker;
  - failures reported, never raised: a failing service ends up in the component's state (last_error, status, the
    doctor) and the engine's caller (start-up, scheduler, shutdown) never sees an exception;
  - off = no network: a component turned off (integrations.<name>.enabled false, a disabled entry, not paired /
    configured) opens no connection, resolves no name and starts no process.

Channels: every class of engine/integrations/channels/manager.adapter_classes() plus the example of
tests/support/examples/channel.py. Native connectors: the integration components with an engine life cycle (MCP
bridge, ComfyUI server, CarlEgid's own avatar instance, Garmin live session), the scheduled / per-event ones (forge
watcher, webhooks) and the example of tests/support/examples/connector.py. A census test fails when a new shutdown step or system job of
engine/app/main.py is not classified (connector or engine-internal), so a new connector cannot skip this file.
"""

from __future__ import annotations

import asyncio
import re
import socket
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations.channels.common import ChannelApiError
from engine.integrations.channels.manager import ChannelManager, adapter_classes
from tests.support.examples import mcp_connector
from tests.support.examples.channel import LoopbackChannel
from tests.support.examples.connector import StatusConnector
from tests.unit.integrations.channels.test_channels import FakeRunner

ROOT = Path(__file__).resolve().parents[3]
CHANNELS = [*adapter_classes(), LoopbackChannel]


class Activity:
    """Records every outbound connection, name lookup and process started while it is installed."""

    def __init__(self, monkeypatch):
        self.connections: list = []
        self.lookups: list = []
        self.processes: list = []
        connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
        create_connection, getaddrinfo = socket.create_connection, socket.getaddrinfo
        popen = subprocess.Popen
        record = self

        def recorded_connect(sock, address):
            record.connections.append(address)
            return connect(sock, address)

        def recorded_connect_ex(sock, address):
            record.connections.append(address)
            return connect_ex(sock, address)

        def recorded_create_connection(address, *args, **kwargs):
            record.connections.append(address)
            return create_connection(address, *args, **kwargs)

        def recorded_getaddrinfo(host, *args, **kwargs):
            record.lookups.append(host)
            return getaddrinfo(host, *args, **kwargs)

        class RecordedPopen(popen):
            def __init__(self, args, *rest, **kwargs):
                record.processes.append(args)
                super().__init__(args, *rest, **kwargs)

        monkeypatch.setattr(socket.socket, "connect", recorded_connect)
        monkeypatch.setattr(socket.socket, "connect_ex", recorded_connect_ex)
        monkeypatch.setattr(socket, "create_connection", recorded_create_connection)
        monkeypatch.setattr(socket, "getaddrinfo", recorded_getaddrinfo)
        monkeypatch.setattr(subprocess, "Popen", RecordedPopen)

    def none(self) -> bool:
        return not (self.connections or self.lookups or self.processes)


async def _until(condition, timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "condition not reached in time"
        await asyncio.sleep(0.01)


# --------------------------------------------------------------------------- #
# Chat channels
# --------------------------------------------------------------------------- #

def _channel(services, cls, **integration):
    if integration:
        services.settings.integrations[cls.name] = {**(services.settings.integrations.get(cls.name) or {}), **integration}
    adapter = cls(services, FakeRunner())
    adapter.backoff_steps = lambda: (0.01,)
    return adapter


def _pairing_in_progress(adapter) -> None:
    """The state a channel polls in: enabled with a pending one-time code (no credentials needed)."""
    state = adapter.load_state()
    state.enabled, state.pairing_hash, state.pairing_expires_at = True, "pending", time.time() + 600
    adapter.save_state(state)


async def _blocked(state):
    await asyncio.Event().wait()                     # a long poll that never returns: stop() must cancel it


@pytest.mark.parametrize("cls", CHANNELS, ids=lambda cls: cls.name)
def test_channel_start_and_stop_are_idempotent(services, cls):
    adapter = _channel(services, cls)
    adapter.fetch = _blocked
    _pairing_in_progress(adapter)

    async def scenario():
        await adapter.stop()                         # never started: a no-op
        await adapter.stop()
        assert not adapter.running
        await adapter.start()
        poller = adapter._poller
        await adapter.start()                        # already running: the same worker
        assert adapter.running and adapter._poller is poller
        await adapter.stop()
        assert not adapter.running and poller.done()
        await adapter.stop()                         # twice: a no-op

    asyncio.run(scenario())


@pytest.mark.parametrize("cls", CHANNELS, ids=lambda cls: cls.name)
def test_channel_failures_are_recorded_not_raised(services, cls):
    adapter = _channel(services, cls)
    rounds = []

    async def failing(state):
        rounds.append(state)
        if len(rounds) == 1:
            raise RuntimeError("service unreachable")                     # anything: the poller survives it
        if len(rounds) == 2:
            raise ChannelApiError("rate limited", status_code=429)           # a service error: retried
        raise ChannelApiError("credentials refused", status_code=401)        # refused: polling stops, said so

    adapter.fetch = failing
    _pairing_in_progress(adapter)

    async def scenario():
        await adapter.start()
        await _until(lambda: not adapter.running)
        assert adapter._poller.exception() is None   # it ended by itself, nothing raised to the engine
        await adapter.stop()

    asyncio.run(scenario())
    assert len(rounds) == 3
    status = adapter.status()
    assert status["last_error"] == "credentials refused" and status["running"] is False


def test_channel_manager_one_failing_channel_never_stops_the_others(services):
    good, broken = LoopbackChannel(services, FakeRunner()), _channel(services, adapter_classes()[0])
    good.fetch = _blocked
    _pairing_in_progress(good)

    async def explode():
        raise RuntimeError("cannot start")

    async def explode_stop():
        raise RuntimeError("cannot stop")

    broken.start_if_configured, broken.stop = explode, explode_stop
    asyncio.run(good.configure(None, {}))
    manager = ChannelManager(services, None, adapters=[broken, good])

    async def scenario():
        await manager.start_all()                    # the broken one is logged, the next one starts
        assert good.running
        await manager.stop_all()                     # same on the way down
        assert not good.running

    asyncio.run(scenario())


def test_channel_errors_reach_the_doctor(services):
    from engine.maintenance.doctor_capabilities import channel_checks

    assert channel_checks(services) == []                      # no manager (scripts, tests): nothing listed
    idle, broken, live = (LoopbackChannel(services, FakeRunner()) for _ in range(3))
    broken.name, live.name = "broken", "live"
    services.channels = ChannelManager(services, None, adapters=[idle, broken, live])
    assert channel_checks(services) == []                      # none in use: the report is unchanged
    broken._record_error("credentials refused")
    state = live.load_state()
    state.enabled, state.peer_id = True, "max"
    live.save_state(state)
    rows = {row["id"]: row for row in channel_checks(services)}
    assert set(rows) == {"channel_broken", "channel_live"}
    assert rows["channel_broken"]["status"] == "info" and "credentials refused" in rows["channel_broken"]["detail"]
    assert rows["channel_live"]["status"] == "warn" and "not running" in rows["channel_live"]["detail"]
    assert all(row["group"] == "connectors" for row in rows.values())


def test_activity_records_connections_lookups_and_processes(monkeypatch):
    from tests.support import network_guard

    activity = Activity(monkeypatch)
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", network_guard.refused_port())) != 0
    subprocess.run(["true"], check=False)
    assert activity.connections and activity.processes and not activity.none()


@pytest.mark.parametrize("cls", CHANNELS, ids=lambda cls: cls.name)
def test_channel_turned_off_makes_no_connection(services, monkeypatch, cls):
    adapter = _channel(services, cls, enabled=False)
    opened = []

    async def record_open():
        opened.append(True)

    adapter.open = record_open
    adapter.configured = lambda: True                # credentials and programs present: only the switch is off
    adapter.availability = lambda: (True, "")
    _pairing_in_progress(adapter)
    state = adapter.load_state()
    state.enabled = True
    adapter.save_state(state)
    activity = Activity(monkeypatch)

    async def scenario():
        await adapter.start_if_configured()
        with pytest.raises(ValueError, match="turned off"):
            await adapter.begin_pairing(None)
        with pytest.raises(ValueError, match="turned off"):
            await adapter.set_active(True)
        await ChannelManager(services, None, adapters=[adapter]).start_all()
        await adapter.stop()

    asyncio.run(scenario())
    assert not adapter.running and not opened and activity.none(), vars(activity)
    assert adapter.status()["allowed"] is False


@pytest.mark.parametrize("cls", CHANNELS, ids=lambda cls: cls.name)
def test_channel_not_paired_or_not_configured_makes_no_connection(services, monkeypatch, cls):
    adapter = _channel(services, cls)
    activity = Activity(monkeypatch)

    async def scenario():
        await adapter.start_if_configured()          # fresh state: nothing configured, nothing paired
        adapter.configured = lambda: True
        adapter.availability = lambda: (True, "")
        await adapter.start_if_configured()          # configured but never paired and no pairing in progress
        await adapter.stop()

    asyncio.run(scenario())
    assert not adapter.running and activity.none(), vars(activity)


# --------------------------------------------------------------------------- #
# Native connectors
# --------------------------------------------------------------------------- #

class McpDriver:
    """engine/integrations/mcp_bridge.McpBridge: the engine starts it once, reload() applies a new configuration."""

    name = "mcp"
    lifecycle = True

    def _bridge(self, servers):
        from engine.integrations import mcp_bridge
        from engine.tools.framework.registry import ToolRegistry

        policies: dict[str, str] = {}
        return (mcp_bridge.McpBridge(servers, options={"reconnect": False}), ToolRegistry([]),
                SimpleNamespace(set_policy=policies.__setitem__))

    async def idempotent(self, services, tmp_path):
        pytest.importorskip("mcp.types")
        bridge, registry, permissions = self._bridge(mcp_connector.servers())
        await bridge.stop()
        await bridge.start(registry, permissions)
        (first,) = bridge.connections
        await bridge.start(registry, permissions)              # already started: no second process
        assert bridge.connections == [first]
        await bridge.stop()
        assert bridge.connections == []
        await bridge.stop()

    async def failure(self, services, tmp_path):
        from engine.integrations import mcp_bridge
        from engine.maintenance.doctor import mcp_checks

        entry = {**mcp_connector.connector_entry(), "command": str(tmp_path / "no-such-server")}
        bridge, registry, permissions = self._bridge({"broken": entry})
        await bridge.start(registry, permissions)               # the missing program is not raised...
        try:
            (connection,) = bridge.connections
            assert connection.status == mcp_bridge.STATUS_ERROR and connection.error
            services.mcp = bridge                               # ...it is in describe() and in the doctor
            services.settings.mcp_servers = {"broken": entry}
            (row,) = [row for row in await mcp_checks(services) if row["id"] == "mcp_broken"]
            assert row["status"] == "warn" and row["group"] == "connectors"
        finally:
            await bridge.stop()

    async def off(self, services, tmp_path):
        bridge, registry, permissions = self._bridge(mcp_connector.servers(enabled=False))
        await bridge.start(registry, permissions)
        assert bridge.connections == []
        await bridge.stop()


class ComfyDriver:
    """engine/integrations/comfyui/server_manager.ComfyUIServerManager: started on demand, stopped with the engine."""

    name = "comfyui"
    lifecycle = True

    def _manager(self, services, tmp_path, **options):
        from dataclasses import replace

        from engine.integrations.comfyui.server_manager import ComfyUIServerManager

        settings = replace(services.settings.comfyui, root_dir=tmp_path / "ComfyUI", **options)
        return ComfyUIServerManager(settings, tmp_path / "comfyui.log")

    async def idempotent(self, services, tmp_path):
        manager = self._manager(services, tmp_path)
        manager.stop()                                          # nothing started here: nothing to stop
        manager.stop()
        assert not manager.started_here()

    async def failure(self, services, tmp_path):
        manager = self._manager(services, tmp_path, autostart=False)
        assert await manager.is_running() is False              # nothing listening: an answer, not an exception
        with pytest.raises(RuntimeError, match="automatic start is disabled"):
            await manager.ensure_running()                      # the one documented error the media tools report

    async def off(self, services, tmp_path):
        manager = self._manager(services, tmp_path, autostart=False)
        manager.stop()
        assert not manager.started_here()


class AvatarInstanceDriver:
    """engine/integrations/avatar_instance.AvatarInstance: CarlEgid's own avatar instance, started when the animated
    photograph is on, stopped with the engine."""

    name = "avatar_instance"
    lifecycle = True

    @staticmethod
    def _found(**options):
        from engine.integrations import avatar_photo

        return {**avatar_photo.DEFAULTS, "enabled": True, **options}

    async def idempotent(self, services, tmp_path):
        from engine.integrations.avatar_instance import AvatarInstance

        instance = AvatarInstance()
        await instance.stop()                                   # nothing started here: nothing to stop
        await instance.stop()
        assert not instance.running()

    async def failure(self, services, tmp_path):
        from engine.integrations.avatar_instance import AvatarInstance

        instance = AvatarInstance()                             # not installed: an answer, not an exception
        assert await instance.ensure(self._found(command="no-such-avatar-program"), tmp_path) is False
        assert not instance.running()

    async def off(self, services, tmp_path):
        from engine.integrations.avatar_instance import AvatarInstance

        instance = AvatarInstance()
        assert await instance.ensure(self._found(enabled=False), tmp_path) is False
        await instance.stop()


class GarminLiveDriver:
    """engine/domains/everyday/garmin/live.LiveManager: one live session, stopped with the engine."""

    name = "garmin_live"
    lifecycle = True

    async def idempotent(self, services, tmp_path):
        from engine.domains.everyday.garmin.live import LiveManager

        manager = LiveManager()
        assert await manager.stop() is None and await manager.stop() is None
        assert not manager.running

    async def failure(self, services, tmp_path):
        from engine.domains.everyday.garmin.live import LiveManager, LiveSession

        def no_radio():
            raise OSError("no ANT+ stick")

        manager = LiveManager()
        await manager.start("ant", LiveSession(), module=SimpleNamespace(Node=no_radio, HeartRate=None,
                                                                         ANTPLUS_NETWORK_KEY=b""))
        await _until(lambda: not manager.running)
        assert manager.error == "OSError: no ANT+ stick"          # recorded for the status, never raised
        await manager.stop()

    async def off(self, services, tmp_path):
        from engine.domains.everyday.garmin.live import LiveManager

        manager = LiveManager()                                  # nothing runs until the owner starts a session
        assert not manager.running and manager.session is None


class ForgeWatchDriver:
    """engine/integrations/forge/watcher.ForgeWatcher: a scheduler job (integrations.forge_watch.enabled)."""

    name = "forge_watch"
    lifecycle = False

    def _watcher(self, services, tmp_path, factory, enabled):
        from engine.integrations.forge.watcher import ForgeWatcher

        services.settings.integrations["forge_watch"] = {"enabled": enabled, "interval_s": 0}
        watcher = ForgeWatcher(services, client_factory=factory)
        (tmp_path / "repo").mkdir(exist_ok=True)
        watcher.store.add_repo(str(tmp_path / "repo"), None, "github")
        return watcher

    async def failure(self, services, tmp_path):
        from engine.integrations.forge.base import ForgeUnavailable

        async def unavailable(repo):
            raise ForgeUnavailable("gh is not signed in")

        watcher = self._watcher(services, tmp_path, unavailable, enabled=True)
        await watcher.tick(wait=True)                            # the scheduler sees no exception...
        (entry,) = watcher.store.repos().values()
        assert entry["last_error"] == "gh is not signed in"      # ...the repository's row says why

    async def off(self, services, tmp_path):
        asked = []

        async def recording(repo):
            asked.append(repo)
            raise AssertionError("a forge client was created while the watcher is off")

        watcher = self._watcher(services, tmp_path, recording, enabled=False)
        await watcher.tick(wait=True)
        await watcher.poll(force=True)
        assert asked == []


class WebhooksDriver:
    """engine/integrations/webhooks: per event at the end of an automation (integrations.webhooks.enabled)."""

    name = "webhooks"
    lifecycle = False

    def _task(self, services, enabled):
        services.settings.integrations["webhooks"] = {"enabled": enabled, "max_attempts": 1}
        endpoint, _ = services.webhooks.create("ci", "https://hooks.example.com/carlegid")
        return {"id": "t1", "title": "nightly", "user_id": None, "webhooks": [endpoint["id"]]}

    async def failure(self, services, tmp_path):
        import httpx

        from engine.integrations import webhooks

        async def public(url, allow_lan, own_ports):
            return None, "93.184.216.34"

        def refuse(request):
            raise httpx.ConnectError("connection refused", request=request)

        task = self._task(services, enabled=True)
        original = webhooks.resolve_target
        webhooks.resolve_target = public
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
                outcomes = await webhooks.notify_automation(services, task, "completed", None, client=client)
        finally:
            webhooks.resolve_target = original
        assert outcomes == ["error: ConnectError"]               # returned and recorded on the endpoint
        assert services.webhooks.list()[0]["last_status"] == "error: ConnectError"

    async def off(self, services, tmp_path):
        from engine.integrations import webhooks

        task = self._task(services, enabled=False)
        assert await webhooks.notify_automation(services, task, "completed", None) == []
        webhooks.schedule_automation_webhooks(services, task, "completed", None)


class ExampleDriver:
    """tests/support/examples/connector.StatusConnector (the documented example)."""

    name = "example_status"
    lifecycle = True

    async def idempotent(self, services, tmp_path):
        connector = StatusConnector({"enabled": True, "url": "http://127.0.0.1:9", "interval_s": 60})
        connector.poll_once = _no_poll
        await connector.stop()
        await connector.start()
        task = connector._task
        await connector.start()
        assert connector._task is task
        await connector.stop()
        await connector.stop()
        assert not connector.running

    async def failure(self, services, tmp_path):
        from tests.support import network_guard

        connector = StatusConnector({"enabled": True, "url": network_guard.refused_url(), "interval_s": 60})
        await connector.start()
        await _until(lambda: connector.last_error != "")
        assert connector.running and connector.doctor_row()["status"] == "warn"
        await connector.stop()

    async def off(self, services, tmp_path):
        connector = StatusConnector({"enabled": False, "url": "http://127.0.0.1:9"})
        await connector.start()
        await connector.stop()
        assert connector.polls == 0


async def _no_poll():
    return None


CONNECTORS = [McpDriver(), ComfyDriver(), AvatarInstanceDriver(), GarminLiveDriver(), ForgeWatchDriver(), WebhooksDriver(), ExampleDriver()]
WITH_LIFECYCLE = [driver for driver in CONNECTORS if driver.lifecycle]


@pytest.mark.parametrize("driver", WITH_LIFECYCLE, ids=lambda driver: driver.name)
def test_connector_start_and_stop_are_idempotent(services, tmp_path, driver):
    asyncio.run(driver.idempotent(services, tmp_path))


@pytest.mark.parametrize("driver", CONNECTORS, ids=lambda driver: driver.name)
def test_connector_failures_are_reported_not_raised(services, tmp_path, driver):
    asyncio.run(driver.failure(services, tmp_path))


@pytest.mark.parametrize("driver", CONNECTORS, ids=lambda driver: driver.name)
def test_connector_turned_off_makes_no_connection(services, tmp_path, monkeypatch, driver):
    activity = Activity(monkeypatch)
    asyncio.run(driver.off(services, tmp_path))
    assert activity.none(), vars(activity)


# --------------------------------------------------------------------------- #
# Census: every component the engine starts or schedules is classified
# --------------------------------------------------------------------------- #

# Shutdown steps and system jobs of engine/app/main.py -> the conformance entry above, or None = engine-internal
SHUTDOWN_STEPS = {
    "chat channels": "channels", "Garmin live session": "garmin_live", "MCP connectors": "mcp", "ComfyUI": "comfyui",
    "Avatar instance": "avatar_instance",
    "session containers": None,              # engine/sandbox/session: local Podman / Docker, off by default
    "remote background processes": None,     # engine/coding/remote/background: the chat's own SSH jobs
    "scheduler": None, "chat turns": None, "background tasks": None, "Python kernels": None, "CodiCEBook kernels": None,
    "Julia sessions": None, "terminals": None, "browser sessions": None, "language servers": None,
    "llama.cpp server": None, "colibrì / vLLM": None, "reranker server": None, "helper workers": None,
    "steering worker": None, "Ollama client": None, "memory files": None, "database": None,
}
SYSTEM_JOBS = {
    "Pull request reviews": "forge_watch",
    "@carlegid bot": "forge_watch",           # the same watched repositories and forge CLIs, its own poll
    "Deep review": None,                      # RG-7: local projects only, no connector
    "API batches and events": "webhooks",     # A63-07: its lifecycle events go out through the webhooks sender
    "Daily backup": None, "Database checkpoint": None, "Document index refresh": None, "Document index upgrade": None,
    "Close idle Python sessions": None, "Close idle Julia sessions": None, "Close idle CodiCEBook kernels": None, "Close idle terminals": None,
    "Close idle browser sessions": None, "Arena worktree cleanup": None, "Conversation indexing": None,
    "Chat topics for the archive": None, "Temporary chat cleanup": None, "Trash retention": None,
    "Learning from feedback": None, "Nightly batch jobs": None, "To-do reminders": None, "Briefing cards": None,
    "Presence": None,
    "Update check": None,                     # engine/maintenance: off by default, one GitHub read, WEB button
    "Session containers": None,               # engine/sandbox/session: stops idle containers, off by default
    "Engine calibration": None,               # engine/llm/engines: engines.selector off by default, local engines only
    "Security checks": None,                  # engine/maintenance (SR26-38): sandbox self-test and audit checkpoint, local only
    "Expire API Python sessions": None,       # engine/api/compat: integrations.openai_api.python_sessions, off by default
    "Resume long project runs": None,         # engine/agents/projects: agent.project_long_runs (A63-01), off by default
}


def test_every_started_component_is_classified():
    source = (ROOT / "engine" / "app" / "main.py").read_text(encoding="utf-8")
    steps = set(re.findall(r'await step\("([^"]+)"', source))
    jobs = set(re.findall(r'add_system_job\(mark\("([^"]+)"\)', source))
    assert steps == set(SHUTDOWN_STEPS), f"classify the new shutdown steps: {steps ^ set(SHUTDOWN_STEPS)}"
    assert jobs == set(SYSTEM_JOBS), f"classify the new system jobs: {jobs ^ set(SYSTEM_JOBS)}"
    covered = {driver.name for driver in CONNECTORS} | {"channels"}
    named = {value for value in (*SHUTDOWN_STEPS.values(), *SYSTEM_JOBS.values()) if value}
    assert named <= covered, named - covered
