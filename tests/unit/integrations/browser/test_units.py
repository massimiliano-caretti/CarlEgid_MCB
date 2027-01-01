"""
Wave 2 review (F-C1), module side: openssl timeout, tabular cache under threads, atomic JSON writes, malformed
behaviour profiles, background tasks kept alive, ComfyUI file names, Signal texts starting with "-", batch outputs
of sources sharing a stem and the browser's address policy on WebSockets.
"""

import asyncio
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def test_openssl_hang_is_an_error_not_a_hang(tmp_path, monkeypatch):
    from engine.core.platform import tls

    seen = {}

    def fake_run(command, **kwargs):
        seen.update(kwargs)
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))

    monkeypatch.setattr(tls.shutil, "which", lambda name: "/usr/bin/openssl")
    monkeypatch.setattr(tls.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="did not finish"):
        tls.ensure_certificate(tmp_path)
    assert seen.get("timeout") == tls.OPENSSL_TIMEOUT_S


def test_tabular_cache_eviction_is_safe_across_threads(tmp_path, monkeypatch):
    from engine.formats import tabular

    class SlowDict(dict):
        """Makes the race window of the eviction wide: two threads pick the same oldest key."""
        def __iter__(self):
            keys = list(super().__iter__())
            time.sleep(0.05)
            return iter(keys)

    cache = SlowDict()
    monkeypatch.setattr(tabular, "_cache", cache)
    monkeypatch.setattr(tabular, "CACHE_SIZE", 2)
    files = []
    for index in range(4):
        path = tmp_path / f"t{index}.csv"
        path.write_text("a,b\n1,2\n", encoding="utf-8")
        files.append(path)
    tabular.read_table(files[0])
    tabular.read_table(files[1])
    errors = []

    def read(path):
        try:
            tabular.read_table(path)
        except Exception as exc:          # KeyError of the double eviction without the lock
            errors.append(exc)

    threads = [threading.Thread(target=read, args=(path,)) for path in files[2:]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == [] and len(cache) == 2


def _failing_write_text(self, *args, **kwargs):
    """A crash in the middle of a non-atomic write: the file is truncated, then the write fails."""
    open(self, "w").close()
    raise OSError("disk full")


def test_editor_review_state_survives_a_failed_write(tmp_path, monkeypatch):
    from engine.integrations import editor_review

    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)))
    conversation_id = "0123456789abcdef0123456789abcdef"
    editor_review.add_note(services, conversation_id, "first")
    monkeypatch.setattr(Path, "write_text", _failing_write_text)
    editor_review.add_note(services, conversation_id, "second")
    monkeypatch.undo()
    assert editor_review.pending_notes(services, conversation_id) == ["first", "second"]


def test_behavior_profiles_are_written_atomically(tmp_path, monkeypatch):
    from engine.assistant.style.behavior_profiles import BehaviorProfileStore

    store = BehaviorProfileStore(tmp_path / "behavior_profiles.json")
    store.upsert("Mine", "", "be brief", {})
    monkeypatch.setattr(Path, "write_text", _failing_write_text)
    store.upsert("Second", "", "be kind", {})
    monkeypatch.undo()
    ids = {p.id for p in BehaviorProfileStore(tmp_path / "behavior_profiles.json").list()}
    assert {"mine", "second"} <= ids


def test_malformed_behavior_profiles_are_skipped_at_start_up(tmp_path):
    from engine.assistant.style.behavior_profiles import BehaviorProfileStore

    file = tmp_path / "behavior_profiles.json"
    file.write_text(json.dumps([{"label": "no id"}, "not a dict", {"id": "good", "label": "Good"},
                                {"id": "x", "label": "X", "unknown": 1}, 42]), encoding="utf-8")
    store = BehaviorProfileStore(file)
    ids = {p.id for p in store.list()}
    assert "good" in ids and "x" in ids and "balanced" in ids


def test_scheduled_push_is_kept_until_it_ends(services):
    from engine.core.background_tasks import background

    async def scenario():
        started = asyncio.Event()

        async def slow_send(*args, **kwargs):
            started.set()
            await asyncio.sleep(0.05)
            return 1

        services.push.send = slow_send
        services.push.schedule_send(None, "t", "b")
        assert len(background.pending()) == 1
        await started.wait()
        await asyncio.sleep(0.1)
        assert not background.pending()

    asyncio.run(scenario())


def test_cloned_voice_idle_shutdown_task_is_kept(monkeypatch):
    from engine.assistant.speech import cloned_voice
    from engine.core.background_tasks import background

    async def scenario():
        synthesizer = cloned_voice.ClonedVoiceSynthesizer.__new__(cloned_voice.ClonedVoiceSynthesizer)
        done = asyncio.Event()

        async def shutdown():
            await asyncio.sleep(0.01)
            done.set()

        synthesizer.shutdown = shutdown
        synthesizer._start_idle_shutdown()
        assert len(background.pending()) == 1
        await done.wait()
        await asyncio.sleep(0)
        assert not background.pending()

    asyncio.run(scenario())


@pytest.mark.parametrize("name", ["../../escaped.png", "/tmp/abs.png", "sub/inner.png", "..\\..\\win.png"])
def test_comfyui_download_stays_in_the_target_folder(tmp_path, monkeypatch, name):
    from engine.integrations.comfyui import comfyui_client

    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"PNG"))
    monkeypatch.setattr(comfyui_client.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport))
    target_dir = tmp_path / "out" / "deep"
    client = comfyui_client.ComfyUIClient("http://comfy.invalid")
    path = asyncio.run(client.download_output({"filename": name}, target_dir))
    assert path.parent == target_dir and path.read_bytes() == b"PNG"


def test_comfyui_download_refuses_a_dot_dot_name(tmp_path, monkeypatch):
    from engine.integrations.comfyui import comfyui_client

    client = comfyui_client.ComfyUIClient("http://comfy.invalid")
    with pytest.raises(comfyui_client.ComfyUIError):
        asyncio.run(client.download_output({"filename": ".."}, tmp_path))


def test_signal_text_starting_with_a_dash_is_not_an_option(tmp_path):
    from engine.integrations.channels.signal import SignalCli

    cli = SignalCli("signal-cli", "+391234", tmp_path)
    calls = []

    async def fake_run(arguments, timeout_s, stdin=None):
        calls.append((arguments, stdin))
        return 0, "", ""

    cli.run = fake_run
    asyncio.run(cli.send("+390000", "-v --help", [tmp_path / "a.png", tmp_path / "b.pdf"]))
    arguments, stdin = calls[0]
    assert stdin == "-v --help" and not any("-v --help" in item for item in arguments)   # not in `ps` (review 2026-10-29)
    assert arguments == ["-a", "+391234", "send", "+390000", "--message-from-stdin",
                         "--attachment", str(tmp_path / "a.png"), str(tmp_path / "b.pdf")]   # the recipient never swallowed


def test_batch_outputs_of_sources_with_the_same_stem_do_not_collide(tmp_path, monkeypatch):
    from engine.assistant.scheduler.batch_jobs import BatchJobRunner

    source_dir, out_dir = tmp_path / "in", tmp_path / "out"
    source_dir.mkdir()
    sources = [source_dir / "notes.txt", source_dir / "notes.pdf", source_dir / "other.txt"]
    runner = BatchJobRunner.__new__(BatchJobRunner)
    runner.store = SimpleNamespace(files=lambda job_id: [{"path": str(p)} for p in sources])
    monkeypatch.setattr(runner, "_output_dir", lambda job: out_dir)
    job = {"id": "j1", "folder": str(source_dir), "preset": "summarize"}
    written = [runner._write_output(job, source, f"text of {source.name}") for source in sources]
    assert len(set(written)) == 3
    assert out_dir / "other.summarize.md" in written                     # no collision: name unchanged
    assert {p.read_text(encoding="utf-8").strip() for p in written} == {f"text of {p.name}" for p in sources}


def test_websocket_route_applies_the_address_policy():
    from engine.integrations.browser.backend import LaunchOptions, PlaywrightPage

    checked = []

    async def policy(url):
        checked.append(url)
        return "internal address" if "127.0.0.1" in url else None

    class FakeRoute:
        def __init__(self, url):
            self.url, self.closed, self.connected = url, False, False

        async def close(self, code=None, reason=None):
            self.closed = True

        def connect_to_server(self):
            self.connected = True

    page = PlaywrightPage(LaunchOptions(request_filter=policy))
    internal, public = FakeRoute("ws://127.0.0.1:9/x"), FakeRoute("wss://example.org/socket")
    asyncio.run(page._route_web_socket(internal))
    asyncio.run(page._route_web_socket(public))
    assert internal.closed and not internal.connected and page.blocked
    assert public.connected and not public.closed
    assert checked == ["http://127.0.0.1:9/x", "https://example.org/socket"]


@pytest.mark.skipif(not shutil.which("google-chrome"), reason="needs a Chrome executable")
def test_real_browser_websocket_to_an_internal_address_is_blocked():
    from engine.integrations.browser.backend import LaunchOptions, PlaywrightPage

    async def policy(url):
        return "internal address" if "127.0.0.1" in url else None

    async def scenario():
        page = await PlaywrightPage(LaunchOptions(request_filter=policy)).start(shutil.which("google-chrome"))
        try:
            await page._page.evaluate("""() => new Promise(resolve => {
                const ws = new WebSocket('ws://127.0.0.1:9/probe');
                ws.onclose = () => resolve(true); ws.onerror = () => resolve(true);
                setTimeout(() => resolve(false), 5000);
            })""")
            return list(page.blocked)
        finally:
            await page.close()

    blocked = asyncio.run(scenario())
    assert any("ws://127.0.0.1:9/probe" in entry for entry in blocked)


def test_the_first_page_is_watched_once():
    """The context's "page" event fires for new_page() too: its dialog handler ran twice (review 2026-10-29)."""
    from engine.integrations.browser.backend import LaunchOptions, PlaywrightPage

    class Page:
        def __init__(self):
            self.handlers = []

        def on(self, event, handler):
            self.handlers.append(event)

        async def wait_for_load_state(self, state, timeout=None):
            return None

    browser = PlaywrightPage(LaunchOptions())
    first, opened = Page(), Page()
    WATCHED = ["dialog", "console", "pageerror"]          # each event once (console: the preview action, T41)
    browser._page = first
    browser._watch(first)
    browser._new_pages.append(first)                     # what the "page" event of new_page() leaves behind
    asyncio.run(browser._settle())
    assert browser.page is first and first.handlers == WATCHED
    browser._new_pages.append(opened)                    # a tab the page opened
    asyncio.run(browser._settle())
    assert browser.page is opened and opened.handlers == WATCHED
