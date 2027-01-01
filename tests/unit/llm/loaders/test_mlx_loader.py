"""
UNS-27: MLX folders (engine/llm/loaders/mlx.py), Apple silicon only, tested with fakes on any machine:

  - on this kind of machine (not macOS arm64) the status is "not available here", cleanly, and nothing is attached;
  - on a fake Mac: without mlx-lm it says so (never installed); with it, every chat folder is "<folder>:mlx";
  - the server is started on the first request only (lazy, the exact mlx_lm.server command on 127.0.0.1), reused for
    the same model, restarted for another, stopped when idle and never under a running request;
  - the chat goes through the OpenAI wire to that local server; never the remote gate.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from engine.llm.catalogue.model_registry import runs_locally
from engine.llm.loaders import mlx


def settings(tmp_path: Path, on=True) -> SimpleNamespace:
    return SimpleNamespace(model_folders=SimpleNamespace(mlx=on, mlx_python="", mlx_idle_timeout_s=600,
                                                         mlx_startup_timeout_s=5),
                           paths=SimpleNamespace(models_dir=tmp_path, data_dir=tmp_path / "data"),
                           ollama=SimpleNamespace(num_ctx=8192))


def test_not_available_here_off_apple_silicon(tmp_path):
    status = mlx.mlx_status(settings(tmp_path), system="linux", machine="x86_64")
    assert status == {"available": False, "python": None,
                      "reason": "Not available here: MLX runs only on macOS with Apple silicon"}
    assert not mlx.apple_silicon("darwin", "x86_64") and not mlx.apple_silicon("win32", "arm64")
    services = SimpleNamespace(settings=settings(tmp_path))
    assert mlx.attach_mlx(services, status=status) is None


def test_a_mac_without_mlx_lm_says_so_and_one_with_it_is_available(tmp_path):
    missing = mlx.mlx_status(settings(tmp_path), system="darwin", machine="arm64", finder=lambda configured: None)
    assert not missing["available"] and "never installs it" in missing["reason"]
    off = mlx.mlx_status(settings(tmp_path, on=False), system="darwin", machine="arm64", finder=lambda c: "/py")
    assert not off["available"] and off["python"] == "/py"
    on = mlx.mlx_status(settings(tmp_path), system="darwin", machine="arm64", finder=lambda c: "/py")
    assert on == {"available": True, "python": "/py", "reason": ""}
    env = tmp_path / "envs" / "m" / "lib" / "python3.12" / "site-packages" / "mlx_lm"
    env.mkdir(parents=True)
    (tmp_path / "envs" / "m" / "bin").mkdir(parents=True)
    (tmp_path / "envs" / "m" / "bin" / "python").write_text("")
    current = tmp_path / "base" / "bin" / "python"
    current.parent.mkdir(parents=True)
    current.write_text("")
    (tmp_path / "base" / "envs").symlink_to(tmp_path / "envs")
    assert mlx.find_mlx_python(current=str(current)) == str(tmp_path / "base" / "envs" / "m" / "bin" / "python")


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.terminated = False

    def terminate(self):
        self.terminated, self.returncode = True, 0

    def kill(self):
        self.returncode = -9

    async def wait(self):
        return self.returncode


def chat_server():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "x"}]})
        chunk = {"choices": [{"index": 0, "delta": {"content": "ciao"}, "finish_reason": "stop"}]}
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
    return seen, httpx.MockTransport(handler)


def test_lazy_server_one_model_at_a_time_and_the_chat(tmp_path):
    from tests.unit.llm.loaders.test_model_folders import hf_model

    hf_model(tmp_path, "Tiny-Llama")
    hf_model(tmp_path, "Other-Llama")
    seen, transport = chat_server()
    launched, processes = [], []

    async def launcher(command):
        launched.append(command)
        processes.append(FakeProcess())
        return processes[-1]

    class Registry:
        extra_sources: list = []

    class Client:
        def __init__(self):
            self.backends = []

        def add_backend(self, backend):
            self.backends.append(backend)

    services = SimpleNamespace(settings=settings(tmp_path), models=Registry(), ollama=Client())
    backend = mlx.attach_mlx(services, status={"available": True, "python": "/mac/python", "reason": ""},
                             launcher=launcher, transport=transport)
    assert services.ollama.backends == [backend] and not launched              # nothing started yet
    names = sorted(info.name for info in backend.model_infos())
    assert names == ["other-llama:mlx", "tiny-llama:mlx"]
    info = backend.model_infos()[0]
    assert info.source == "mlx" and runs_locally(info) and info.context_length == 4096
    assert backend.handles("tiny-llama:mlx") and not backend.is_remote("tiny-llama:mlx")
    assert not backend.handles("qwen3.5:9b")

    async def main():
        chunks = [c async for c in backend.chat_stream("tiny-llama:mlx", [{"role": "user", "content": "hi"}])]
        [c async for c in backend.chat_stream("tiny-llama:mlx", [{"role": "user", "content": "again"}])]
        port = backend.server.port
        [c async for c in backend.chat_stream("other-llama:mlx", [{"role": "user", "content": "hi"}])]
        backend.server.idle_s = 0
        backend.server.busy = 1
        kept = await backend.server.stop_if_idle()
        backend.server.busy = 0
        stopped = await backend.server.stop_if_idle()
        return chunks, port, kept, stopped

    chunks, port, kept, stopped = asyncio.run(main())
    assert "".join(c["message"]["content"] for c in chunks) == "ciao"
    assert launched[0] == ["/mac/python", "-m", "mlx_lm.server", "--model", str(tmp_path / "Tiny-Llama"),
                           "--host", "127.0.0.1", "--port", str(port)]
    assert len(launched) == 2 and processes[0].terminated                      # restarted only for another model
    assert not kept and stopped and processes[1].terminated
    posts = [r for r in seen if r.method == "POST"]
    assert posts[0].url.host == "127.0.0.1" and json.loads(posts[0].content)["model"] == str(tmp_path / "Tiny-Llama")
    assert backend.server.busy == 0
