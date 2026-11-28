"""
engine/integrations/mcp_web.py (L5.3c): the MCP-W switch (options, enabled, saved file 0600, load at start, install
folder) and RemoteMcp's long-lived session over a fake MCP SDK (no network): one handshake for many calls, failures
and exception groups reaching the caller as their cause, a stuck call closing the session, a new session after close.
"""

from __future__ import annotations

import asyncio
import json
import stat
from types import SimpleNamespace

import pytest

from engine.integrations import mcp_web


def _settings(tmp_path, section=None):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path)),
                           integrations={} if section is None else {"mcp_web": section})


# --------------------------------------------------------------------------- #
# The switch
# --------------------------------------------------------------------------- #

def test_enabled_by_default_and_off_when_the_options_cannot_be_read(tmp_path):
    assert mcp_web.enabled(_settings(tmp_path)) is True
    assert mcp_web.enabled(_settings(tmp_path, {"enabled": False})) is False
    assert mcp_web.enabled(SimpleNamespace()) is False                    # no integrations at all: off, no error


def test_install_dir_default_and_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert mcp_web.install_dir(_settings(tmp_path)) == tmp_path / mcp_web.FOLDER
    configured = _settings(tmp_path, {"install_dir": "~/servers"})
    assert mcp_web.install_dir(configured) == tmp_path / "home" / "servers"


def test_set_enabled_saves_privately_and_load_saved_applies_it(tmp_path):
    settings = _settings(tmp_path / "data")
    assert mcp_web.set_enabled(settings, 0) is False
    saved = tmp_path / "data" / mcp_web.FILE_NAME
    assert json.loads(saved.read_text()) == {"enabled": False}
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert not saved.with_suffix(".tmp").exists() and settings.integrations["mcp_web"]["enabled"] is False
    fresh = _settings(tmp_path / "data", {"enabled": True})
    assert mcp_web.load_saved(fresh) is True and mcp_web.enabled(fresh) is False


@pytest.mark.parametrize("content", [None, "not json", "[1, 2]", '{"enabled": "yes"}'])
def test_load_saved_ignores_missing_or_malformed_files(tmp_path, content):
    if content is not None:
        (tmp_path / mcp_web.FILE_NAME).write_text(content)
    settings = _settings(tmp_path, {"enabled": True})
    assert mcp_web.load_saved(settings) is False and settings.integrations["mcp_web"] == {"enabled": True}


# --------------------------------------------------------------------------- #
# RemoteMcp over a fake SDK
# --------------------------------------------------------------------------- #

class FakeServer:
    """What the fake MCP SDK records and how it answers."""

    def __init__(self):
        self.opened = 0
        self.initialized = 0
        self.calls: list[tuple[str, dict]] = []
        self.answer = lambda name, arguments: {"name": name, "arguments": arguments}
        self.connect_error: BaseException | None = None


@pytest.fixture
def server(monkeypatch):
    import mcp
    import mcp.client.streamable_http as streamable

    fake = FakeServer()

    class Streams:
        def __init__(self, url):
            self.url = url

        async def __aenter__(self):
            fake.opened += 1
            if fake.connect_error is not None:
                raise fake.connect_error
            return ("read", "write", "session-id")

        async def __aexit__(self, *exc):
            return False

    class Session:
        def __init__(self, read, write, read_timeout_seconds=None):
            assert (read, write) == ("read", "write")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def initialize(self):
            fake.initialized += 1

        async def call_tool(self, name, arguments, read_timeout_seconds=None):
            fake.calls.append((name, arguments))
            answer = fake.answer(name, arguments)
            if asyncio.iscoroutine(answer):
                answer = await answer
            return answer

    monkeypatch.setattr(streamable, "streamable_http_client", Streams)
    monkeypatch.setattr(mcp, "ClientSession", Session)
    return fake


def test_label_from_the_host_or_given():
    assert mcp_web.RemoteMcp("https://search.example.org/mcp").label == "search.example.org"
    assert mcp_web.RemoteMcp("https://x.org/mcp", label="Search").label == "Search"
    assert mcp_web.RemoteMcp("not a url").label == "not a url"


def test_one_handshake_serves_many_calls_and_close_opens_a_new_session(server):
    remote = mcp_web.RemoteMcp("https://search.example.org/mcp", timeout_s=2)

    async def scenario():
        first = await remote.call("web_search", {"q": "a"})
        second = await remote.call("web_fetch", {"url": "b"})
        remote.close()
        third = await remote.call("web_search", {"q": "c"})
        remote.close()
        return first, second, third

    first, second, third = asyncio.run(scenario())
    assert first == {"name": "web_search", "arguments": {"q": "a"}} and second["name"] == "web_fetch"
    assert third["arguments"] == {"q": "c"}
    assert server.opened == 2 and server.initialized == 2 and len(server.calls) == 3


def test_a_tool_failure_reaches_the_caller_and_the_next_call_reconnects(server):
    remote = mcp_web.RemoteMcp("https://search.example.org/mcp", timeout_s=2)

    def failing(name, arguments):
        if name == "broken":
            raise ConnectionError("server went away")
        return "fine"

    server.answer = failing

    async def scenario():
        with pytest.raises(ConnectionError, match="server went away"):
            await remote.call("broken", {})
        return await remote.call("ok", {})

    assert asyncio.run(scenario()) == "fine" and server.opened == 2


def test_an_exception_group_is_unwrapped_to_its_cause(server):
    server.connect_error = BaseExceptionGroup("tasks", [ExceptionGroup("inner", [TimeoutError("handshake")])])
    remote = mcp_web.RemoteMcp("https://search.example.org/mcp", timeout_s=2)
    with pytest.raises(TimeoutError, match="handshake"):
        asyncio.run(remote.call("web_search", {}))


def test_a_base_exception_cause_becomes_a_runtime_error(server):
    server.connect_error = KeyboardInterrupt("stopped")
    remote = mcp_web.RemoteMcp("https://search.example.org/mcp", timeout_s=2)
    with pytest.raises(RuntimeError, match="stopped"):
        asyncio.run(remote.call("web_search", {}))


def test_a_stuck_call_times_out_and_closes_the_session(server, monkeypatch):
    remote = mcp_web.RemoteMcp("https://search.example.org/mcp", timeout_s=0.05)
    real_wait_for = asyncio.wait_for

    async def short_wait(awaitable, timeout):
        return await real_wait_for(awaitable, min(timeout, 0.2))        # the caller's +15 s margin, shortened

    async def never(name, arguments):
        await asyncio.sleep(30)

    server.answer = never
    monkeypatch.setattr(mcp_web.asyncio, "wait_for", short_wait)

    async def scenario():
        with pytest.raises(asyncio.TimeoutError):
            await remote.call("slow", {})
        return remote._worker

    assert asyncio.run(scenario()) is None


def test_an_idle_session_closes_by_itself(server, monkeypatch):
    monkeypatch.setattr(mcp_web, "IDLE_S", 0.01)
    remote = mcp_web.RemoteMcp("https://search.example.org/mcp", timeout_s=2)

    async def scenario():
        await remote.call("web_search", {})
        await asyncio.sleep(0.1)
        idle_done = remote._worker.done()
        await remote.call("web_search", {})
        remote.close()
        return idle_done

    assert asyncio.run(scenario()) is True and server.opened == 2


def test_drain_and_root_cause_helpers():
    queue: asyncio.Queue = asyncio.Queue()
    for item in (1, 2):
        queue.put_nowait(item)
    assert mcp_web._drain(queue) == [1, 2] and mcp_web._drain(None) == []
    plain = ValueError("x")
    assert mcp_web._root_cause(plain) is plain
    assert mcp_web._root_cause(ExceptionGroup("g", [plain])) is plain

