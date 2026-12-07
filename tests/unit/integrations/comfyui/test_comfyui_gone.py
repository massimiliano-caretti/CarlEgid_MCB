"""
A ComfyUI that dies during a generation (killed, crashed, out of memory on 8 GB) takes its prompt with it: the wait
for the outputs must fail at once, never poll /history until generation_timeout_s (30 minutes by default) for a
prompt that no longer exists.

  - the ComfyUI CarlEgid started has exited (server_manager.ended_here): the first refused connection fails the wait;
  - a ComfyUI someone else started stops answering (its port refuses connections): the wait fails after
    SERVER_GONE_S;
  - a slow answer or a short refusal followed by an answer is not a death: the wait goes on (the transient errors of
    test_comfyui_wait_survives_a_transient_history_error stay tolerated).

The ComfyUI of the first test is tests/support/fake_comfyui_server.py, a real child process of the real server
manager, killed with SIGKILL as a crash would.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import socket
import sys
import time
from pathlib import Path

import httpx
import pytest

from engine.core.settings import ComfyUISettings
from engine.integrations.comfyui import comfyui_client
from engine.integrations.comfyui.comfyui_client import ComfyUIClient, ComfyUIError
from engine.integrations.comfyui.server_manager import ComfyUIServerManager

FAKE = Path(__file__).resolve().parents[3] / "support" / "fake_comfyui_server.py"
WORKFLOW = {"1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "model.gguf"}}}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL of a process group")
def test_a_comfyui_killed_mid_generation_fails_the_wait_at_once(tmp_path):
    root = tmp_path / "ComfyUI"
    root.mkdir()
    shutil.copy(FAKE, root / "main.py")
    (root / "scenario.json").write_text(json.dumps({"refuse_starts": [], "refusal": {}}))
    settings = ComfyUISettings(base_url=f"http://127.0.0.1:{_free_port()}", root_dir=root,
                               python_executable=Path(sys.executable), startup_timeout_s=30)
    manager = ComfyUIServerManager(settings, tmp_path / "data" / "comfyui.log")
    client = ComfyUIClient(settings.base_url)

    async def scenario() -> float:
        await manager.ensure_running()
        assert manager.ended_here() is False
        prompt_id = await client.queue_workflow(WORKFLOW)
        # the fake never completes a prompt: without the check this would poll until timeout_s
        waiting = asyncio.create_task(client.wait_for_outputs(prompt_id, timeout_s=120, ended=manager.ended_here))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        os.killpg(manager._process.pid, signal.SIGKILL)          # started in its own session: the whole group
        killed = time.monotonic()
        with pytest.raises(ComfyUIError, match="ComfyUI stopped during the generation"):
            await asyncio.wait_for(waiting, 20)
        return time.monotonic() - killed

    try:
        assert asyncio.run(scenario()) < comfyui_client.SERVER_GONE_S / 4      # the poll after the kill, not 60 s
        assert manager.ended_here() is True
    finally:
        manager.stop_and_wait(5)


def _mock(monkeypatch, handler) -> ComfyUIClient:
    real_client = httpx.AsyncClient
    monkeypatch.setattr(comfyui_client.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(comfyui_client, "POLL_INTERVAL_S", 0.01)
    return ComfyUIClient("http://comfy.invalid")


def test_a_comfyui_of_someone_else_that_stops_answering_fails_after_the_grace(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(comfyui_client, "SERVER_GONE_S", 0.2)
    client = _mock(monkeypatch, handler)
    started = time.monotonic()
    with pytest.raises(ComfyUIError, match="ComfyUI stopped during the generation"):
        asyncio.run(client.wait_for_outputs("p1", timeout_s=30))
    assert time.monotonic() - started < 5


def test_a_short_refusal_followed_by_an_answer_is_not_a_death(monkeypatch):
    answers = iter(["refused", "refused", "running", "refused", "done"])

    def handler(request: httpx.Request) -> httpx.Response:
        answer = next(answers)
        if answer == "refused":
            raise httpx.ConnectError("connection refused", request=request)
        if answer == "running":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"p1": {"status": {"completed": True}, "outputs": {
            "9": {"images": [{"filename": "a.png"}]}}}})

    monkeypatch.setattr(comfyui_client, "SERVER_GONE_S", 0.5)
    client = _mock(monkeypatch, handler)
    still_running = asyncio.run(client.wait_for_outputs("p1", timeout_s=30, ended=lambda: False))
    assert still_running == [{"filename": "a.png"}]


def test_a_comfyui_of_someone_else_answering_after_ours_died_is_not_reported_as_ended(tmp_path, monkeypatch):
    """Ours exited, then another ComfyUI answers on the port: a refused connection gets the grace, not a failure."""
    settings = ComfyUISettings(base_url="http://127.0.0.1:1", root_dir=tmp_path, python_executable=Path(sys.executable))
    manager = ComfyUIServerManager(settings, tmp_path / "data" / "comfyui.log")

    class Exited:
        def poll(self):
            return -9

    manager._process = Exited()
    assert manager.ended_here() is True

    async def answers() -> bool:
        return True

    monkeypatch.setattr(manager, "is_running", answers)
    asyncio.run(manager.ensure_running())
    assert manager.ended_here() is False and manager.started_here() is False
