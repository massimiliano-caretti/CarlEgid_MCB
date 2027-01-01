"""
The RAG reranker on llama-server --reranking (engine/knowledge/reranker_server.py, the "llamacpp" backend of
engine/knowledge/reranker.py), with fakes only (no server is started): GGUF detection, the auto order, the command
line (CPU: GPUs hidden), the /v1/rerank request and its mapping back, truncation, idle stop, fallback, status.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.knowledge import reranker as reranker_module
from engine.knowledge.reranker import LLAMACPP, Reranker, RerankerStatus, install_guide
from engine.knowledge.reranker_server import (CPU_ENV, SLOT_TOKENS, LlamaRerankConfig, RerankerServer,
                                              find_reranker_gguf, passage_limit, scores_from)

HELP = """
-t,    --threads N        number of CPU threads
-dev,  --device <dev1,dev2,..>  comma-separated list of devices
-cram, --cache-ram N      set the maximum cache size in MiB
--ui,  --webui, --no-ui, --no-webui    whether to enable the web UI
--rerank, --reranking     enable reranking endpoint on server (default: disabled)
"""


def run(coro):
    return asyncio.run(coro)


def write(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


class FakeProcess:
    def __init__(self, args, env, fail=False):
        self.args, self.env, self.fail = args, env, fail
        self.base_url = "http://127.0.0.1:9999"
        self.started = self.stopped = False

    @property
    def alive(self):
        return self.started and not self.stopped

    def start(self):
        self.started = True

    async def wait_ready(self, timeout_s):
        if self.fail:
            raise RuntimeError("exited at startup")

    async def stop(self):
        self.stopped = True


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def fake_server(tmp_path, *, gpu_layers=0, idle_s=300.0, reply=None, help_text=HELP, fail_start=False, gpu=None,
                context=4096):
    processes, posts = [], []

    def factory(args, log_file, port, model, context_, env):
        processes.append(FakeProcess(args, env, fail_start))
        return processes[-1]

    async def post(url, payload, timeout_s):
        posts.append((url, payload))
        if reply is not None:
            return reply(payload)
        count = len(payload["documents"])         # in reverse order, as llama-server sorts by score
        return {"results": [{"index": i, "relevance_score": float(i)} for i in reversed(range(count))]}

    async def help_(binary, env):
        return help_text

    clock = Clock()
    config = LlamaRerankConfig(binary=lambda: "/opt/llama/llama-server", log_file=tmp_path / "r.log", context=context,
                               threads=4, gpu_layers=gpu_layers, idle_s=idle_s)
    server = RerankerServer("/models/qwen3-reranker-0.6b-q8_0.gguf", config, gpu, post=post, help_text=help_,
                            process_factory=factory, port_finder=lambda: 8787, clock=clock)
    return server, processes, posts, clock


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def test_finds_the_reranker_gguf_q8_first_never_a_projector_or_another_model(tmp_path):
    models = tmp_path / "models"
    write(models / "Qwen3-Reranker-0.6B" / "qwen3-reranker-0.6b-f16.gguf", 5)
    q8 = write(models / "Qwen3-Reranker-0.6B" / "qwen3-reranker-0.6b-q8_0.gguf", 50)
    write(models / "Qwen3-Reranker-0.6B" / "mmproj-model.gguf", 1)
    write(models / "qwen3.5-9b" / "qwen3.5-9b-q4_k_m.gguf", 1)
    assert find_reranker_gguf("", [models]) == str(q8)
    assert find_reranker_gguf("", [tmp_path / "missing"]) is None
    assert find_reranker_gguf("", [models / "qwen3.5-9b"]) is None          # no "rerank" in its name
    hub = tmp_path / "hub"
    cached = write(hub / "models--ggml-org--Qwen3-Reranker-0.6B-Q8_0-GGUF" / "snapshots" / "abc" / "model-q8_0.gguf")
    assert find_reranker_gguf("", [hub]) == str(cached)                      # the Hub cache layout, 4 levels down


def test_configured_gguf_file_or_folder_wins(tmp_path):
    own = write(tmp_path / "mine" / "anything.gguf")
    assert find_reranker_gguf(str(own), [tmp_path / "elsewhere"]) == str(own)
    assert find_reranker_gguf(str(tmp_path / "mine"), []) == str(own)
    assert find_reranker_gguf(str(tmp_path / "nope.gguf"), [tmp_path]) is None


def llama_config(tmp_path, binary="/opt/llama/llama-server", gpu_layers=0):
    write(tmp_path / "models" / "Qwen3-Reranker-0.6B" / "qwen3-reranker-0.6b-q8_0.gguf")
    return LlamaRerankConfig(binary=lambda: binary, models_dirs=[tmp_path / "models"], log_file=tmp_path / "r.log",
                             gpu_layers=gpu_layers)


class Ollama:
    def __init__(self, names=()):
        self.names = list(names)

    async def list_models(self):
        return [{"name": name} for name in self.names]


def test_auto_order_llamacpp_then_local_then_ollama(tmp_path, monkeypatch):
    monkeypatch.setattr(reranker_module, "local_library", lambda: "sentence_transformers")
    monkeypatch.setattr(reranker_module, "find_local_reranker", lambda configured="": "BAAI/bge-reranker-v2-m3")
    ollama = Ollama(["dengcao/qwen3-reranker:0.6b"])
    status = run(Reranker("auto", client=ollama, llama=llama_config(tmp_path, gpu_layers=-1)).status())
    assert (status.backend, status.model, status.device) == (LLAMACPP, "qwen3-reranker-0.6b-q8_0", "gpu")
    assert status.path.endswith("qwen3-reranker-0.6b-q8_0.gguf") and status.to_dict()["path"] == status.path
    # On the CPU (about 1.5 s a passage) auto skips it; `reranker: llamacpp` still uses it there
    assert run(Reranker("auto", client=ollama, llama=llama_config(tmp_path)).status()).backend == "local"
    assert run(Reranker("llamacpp", client=ollama, llama=llama_config(tmp_path)).status()).device == "cpu"
    monkeypatch.setattr(reranker_module, "local_library", lambda: None)
    slow = run(Reranker("auto", client=Ollama(), llama=llama_config(tmp_path)).status())
    assert not slow.available and "only with knowledge.reranker: llamacpp" in slow.reason
    monkeypatch.setattr(reranker_module, "local_library", lambda: "sentence_transformers")
    # No llama-server: the local library; without it, Ollama; the reason names the GGUF without a server
    no_server = llama_config(tmp_path, binary=None, gpu_layers=-1)
    assert run(Reranker("auto", client=ollama, llama=no_server).status()).backend == "local"
    monkeypatch.setattr(reranker_module, "local_library", lambda: None)
    assert run(Reranker("auto", client=ollama, llama=no_server).status()).backend == "ollama"
    none = run(Reranker("auto", client=Ollama(), llama=no_server).status())
    assert not none.available and "found but no llama-server" in none.reason
    # Not wired (the tests' indexes, a profile without it): never looked for
    assert run(Reranker("auto", client=ollama).status()).backend == "ollama"


def test_an_explicit_mode_uses_only_that_backend(tmp_path, monkeypatch):
    monkeypatch.setattr(reranker_module, "local_library", lambda: None)
    ollama = Ollama(["x-reranker"])
    assert run(Reranker("ollama", client=ollama, llama=llama_config(tmp_path)).status()).backend == "ollama"
    assert run(Reranker("llamacpp", client=ollama, llama=llama_config(tmp_path)).status()).backend == LLAMACPP
    assert not run(Reranker("llamacpp", client=ollama, llama=llama_config(tmp_path, binary=None)).status()).available
    assert Reranker("bogus").mode == "auto" and run(Reranker("off").status()).reason == "off"
    # A Hub id configured for the local library is not a GGUF: the llamacpp backend steps aside
    configured = Reranker("auto", "BAAI/bge-reranker-v2-m3", client=Ollama(), llama=llama_config(tmp_path))
    assert not run(configured.status()).available


# --------------------------------------------------------------------------- #
# The server: command line, request and mapping, truncation
# --------------------------------------------------------------------------- #

def test_cpu_command_line_hides_the_gpus_and_one_request_scores_every_passage(tmp_path):
    server, processes, posts, _ = fake_server(tmp_path)
    scores = run(server.rerank("q", ["a", "b", "c"]))
    assert scores == [0.0, 1.0, 2.0]                       # mapped back by index, whatever the order of the results
    args = processes[0].args
    assert args[:3] == ["/opt/llama/llama-server", "-m", "/models/qwen3-reranker-0.6b-q8_0.gguf"]
    assert "--reranking" in args and args[args.index("--port") + 1] == "8787"
    assert args[args.index("-ngl") + 1] == "0" and args[args.index("--device") + 1] == "none"
    assert args[args.index("-c") + 1] == "4096" and args[args.index("-np") + 1] == "2"
    assert args[args.index("-ub") + 1] == str(SLOT_TOKENS) and args[args.index("-t") + 1] == "4"
    assert args[args.index("--cache-ram") + 1] == "0" and "--no-webui" in args
    assert all(processes[0].env[key] == value for key, value in CPU_ENV.items())
    assert len(posts) == 1 and posts[0][0].endswith("/v1/rerank")
    assert posts[0][1] == {"query": "q", "documents": ["a", "b", "c"], "top_n": 3}
    run(server.rerank("q2", ["a", "b"]))
    assert len(processes) == 1                             # started once, reused


def test_gpu_layers_offload_take_a_shared_gpu_use_and_yield_to_a_generation(tmp_path):
    class Gpu:
        def __init__(self):
            self.hooks, self.shared_uses = [], 0

        def add_release_hook(self, hook):
            self.hooks.append(hook)

        def remove_release_hook(self, hook):
            self.hooks.remove(hook)

        @asynccontextmanager
        async def shared(self):
            self.shared_uses += 1
            yield

    gpu = Gpu()
    server, processes, _, _ = fake_server(tmp_path, gpu_layers=-1, gpu=gpu)
    run(server.rerank("q", ["a", "b"]))
    args = processes[0].args
    assert args[args.index("-ngl") + 1] == "999" and "--device" not in args and processes[0].env is None
    assert gpu.shared_uses == 2 and gpu.hooks == [server.stop]     # the start (in the background), the request
    run(server.rerank("q", ["a", "b"]))
    assert gpu.shared_uses == 3 and len(processes) == 1            # running: the request only
    run(gpu.hooks[0]())                                    # a ComfyUI generation takes the GPU: the server stops
    assert processes[0].stopped and gpu.hooks == []
    cpu_gpu = Gpu()
    cpu_server, _, _, _ = fake_server(tmp_path, gpu=cpu_gpu)
    run(cpu_server.rerank("q", ["a", "b"]))
    assert cpu_gpu.shared_uses == 0 and cpu_gpu.hooks == []   # on the CPU: no GPU use at all


def test_scores_mapping_refuses_a_partial_answer():
    assert scores_from({"results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "score": 0.1}]}, 2) == [0.1, 0.9]
    with pytest.raises(ValueError):
        scores_from({"results": [{"index": 0, "relevance_score": 0.5}]}, 2)
    with pytest.raises(ValueError):
        scores_from({"error": "input is too large"}, 1)


def test_passages_and_query_are_cut_to_fit_one_slot(tmp_path):
    assert passage_limit(4096, "q" * 400, 1200) == 1200
    assert passage_limit(1024, "q" * 400, 1200) == 1024 - 160 - 400        # a small context: shorter passages
    assert passage_limit(512, "q" * 600, 1200) == 200                       # never below 200 characters
    seen = {}

    class Server:
        gguf = str(tmp_path / "models" / "Qwen3-Reranker-0.6B" / "qwen3-reranker-0.6b-q8_0.gguf")

        def __init__(self, gguf, config, gpu):
            seen["gpu"] = gpu

        async def rerank(self, query, passages, timeout_s=None):
            seen["query"], seen["passages"] = query, passages
            return [float(len(p) == 5) for p in passages]

        async def shutdown(self):
            seen["shutdown"] = True

    reranker = Reranker("llamacpp", client=SimpleNamespace(gpu="the coordinator", list_models=Ollama().list_models),
                        llama=llama_config(tmp_path), server_factory=Server)
    order = run(reranker.rerank("q" * 900, [("a", "x" * 5000), ("b", "short"), ("c", "y" * 10)]))
    assert order == ["b", "a", "c"] and seen["gpu"] == "the coordinator"
    assert len(seen["query"]) == 600 and [len(p) for p in seen["passages"]] == [900, 5, 10]
    run(reranker.shutdown())
    assert seen["shutdown"]


def test_cpu_limits_the_candidates_reranked(tmp_path, monkeypatch):
    monkeypatch.setattr(reranker_module, "LLAMACPP_CPU_MAX_CANDIDATES", 2)
    reranker = Reranker("llamacpp", client=Ollama(), llama=llama_config(tmp_path), max_candidates=24)

    class Server:
        gguf = ""

        def __init__(self, gguf, config, gpu):
            self.gguf = gguf

        async def rerank(self, query, passages, timeout_s=None):
            return [0.0, 1.0][:len(passages)]

    reranker._server_factory = Server
    assert run(reranker.rerank("q", [("a", "1"), ("b", "2"), ("c", "3")])) == ["b", "a", "c"]


# --------------------------------------------------------------------------- #
# Lifecycle: lazy start, idle stop, failures
# --------------------------------------------------------------------------- #

def test_started_lazily_and_stopped_when_idle(tmp_path):
    server, processes, _, clock = fake_server(tmp_path, idle_s=300)
    assert processes == [] and not server.running             # nothing at construction (engine start-up)

    async def scenario():
        await server.rerank("q", ["a", "b"])
        assert server.running and server._watcher is not None
        clock.now += 299
        assert not await server.stop_if_idle() and server.running
        clock.now += 2
        assert await server.stop_if_idle() and not server.running and processes[0].stopped
        await server.rerank("q", ["a", "b"])                  # the next rerank starts it again
        assert len(processes) == 2 and server.running
        await server.shutdown()
        await asyncio.sleep(0)
        assert processes[1].stopped and server._watcher.done()

    run(scenario())
    never, _, _, never_clock = fake_server(tmp_path, idle_s=0)
    run(never.rerank("q", ["a"]))
    never_clock.now += 10 ** 6
    assert not run(never.stop_if_idle()) and never._watcher is None   # 0 = only with the engine


def test_start_failures_raise_and_leave_nothing_running(tmp_path):
    server, processes, _, _ = fake_server(tmp_path, fail_start=True)
    with pytest.raises(RuntimeError):
        run(server.rerank("q", ["a", "b"]))
    assert processes[0].stopped and not server.running
    old, _, _, _ = fake_server(tmp_path, help_text="--threads N  threads\n")
    with pytest.raises(RuntimeError, match="no --reranking"):
        run(old.rerank("q", ["a"]))
    config = LlamaRerankConfig(binary=lambda: None)
    with pytest.raises(RuntimeError, match="not found"):
        run(RerankerServer("x.gguf", config).rerank("q", ["a"]))


def test_a_failing_server_falls_back_to_the_next_backend_once_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(reranker_module, "local_library", lambda: None)
    calls = []

    class Broken:
        gguf = ""

        def __init__(self, gguf, config, gpu):
            self.gguf = gguf

        async def rerank(self, query, passages, timeout_s=None):
            calls.append(len(passages))
            raise RuntimeError("llama-server exited at startup")

        async def shutdown(self):
            pass

    client = SimpleNamespace(list_models=Ollama(["x-reranker"]).list_models, chat_calls=[])

    async def chat(model, messages, think=None, options=None):
        client.chat_calls.append(model)
        return {"content": "yes" if "second" in messages[0]["content"] else "no"}

    client.chat = chat
    reranker = Reranker("auto", client=client, llama=llama_config(tmp_path, gpu_layers=-1),
                        server_factory=Broken)
    with caplog.at_level("WARNING"):
        assert run(reranker.rerank("q", [("a", "first"), ("b", "second")])) == ["b", "a"]   # Ollama, same search
        assert run(reranker.status()).backend == "ollama"                                 # left out for a while
        reranker._failed[LLAMACPP] = 0.0
        run(reranker.status(refresh=True))
        assert run(reranker.rerank("q", [("a", "first"), ("b", "second")])) == ["b", "a"]
    assert len(calls) == 2 and sum("llama-server failed" in r.message for r in caplog.records) == 1
    alone = Reranker("llamacpp", client=client, llama=llama_config(tmp_path), server_factory=Broken)
    assert run(alone.rerank("q", [("a", "first"), ("b", "second")])) is None              # no other: fused order


def test_the_time_budget_takes_fewer_candidates_at_the_measured_speed(tmp_path):
    server, _, posts, clock = fake_server(tmp_path)
    passages = ["p" * 600] * 10
    assert server.affordable("q", passages, 5.0) == 10                      # nothing measured: all of them
    server.chars_per_s = 1000.0                                            # 1001 characters a pair: 1 s each
    assert server.affordable("q", passages, 5.0) == 4 and server.affordable("q", passages, 0) == 10
    assert server.affordable("q", passages, 1.0) == 4                       # never fewer than 4
    server.chars_per_s, server.measured_at = 100.0, clock.now               # 10 s a pair: 4 would take 40 s
    assert server.affordable("q", passages, 5.0, timeout_s=15.0) == 0       # too busy now: no request at all
    clock.now += 121
    assert server.affordable("q", passages, 5.0, timeout_s=15.0) == 4       # two minutes later: measured again
    server.chars_per_s = 0.0

    async def slow_post(url, payload, timeout_s):
        clock.now += 2.0                                                   # 2 s for the call
        return {"results": [{"index": i, "relevance_score": 1.0} for i in range(len(payload["documents"]))]}

    server._post = slow_post
    run(server.rerank("q", ["a" * 599, "b" * 599]))
    assert server.chars_per_s == pytest.approx(2 * 1000 / 2.0)             # (1 + 599 + 400) x 2 characters in 2 s
    seen = {}

    class Measured:
        gguf = ""
        chars_per_s, measured_at = 1000.0, 0.0
        _clock = staticmethod(lambda: 0.0)

        def __init__(self, gguf, config, gpu):
            self.gguf = gguf

        affordable = RerankerServer.affordable

        async def rerank(self, query, passages, timeout_s=None):
            seen["count"], seen["timeout"] = len(passages), timeout_s
            return [float(i) for i in range(len(passages))]

    reranker = Reranker("llamacpp", client=Ollama(), llama=llama_config(tmp_path), server_factory=Measured)
    candidates = [(str(i), "x" * 600) for i in range(8)]
    order = run(reranker.rerank("q", candidates))
    assert seen == {"count": 4, "timeout": 15.0}                           # 5 s budget: 4 pairs; timeout 3x, >= 15
    assert order == ["3", "2", "1", "0", "4", "5", "6", "7"]               # the rest keep the fused order
    reranker._server.chars_per_s = 10.0                                    # far too slow: no request, fused order
    seen.clear()
    assert run(reranker.rerank("q", candidates)) is None and seen == {}


def test_a_slow_answer_keeps_the_fused_order_and_the_server(tmp_path, caplog):
    server, processes, _, clock = fake_server(tmp_path)

    async def never(url, payload, timeout_s):
        await asyncio.sleep(10)

    server._post = never
    from engine.knowledge.reranker_server import RerankTimeout
    with pytest.raises(RerankTimeout):
        run(server.rerank("q", ["a", "b"], timeout_s=0.01))
    assert server.chars_per_s > 0 and not processes[0].stopped             # measured as slow, still running

    class Slow:
        gguf = ""

        def __init__(self, gguf, config, gpu):
            self.gguf = gguf

        async def rerank(self, query, passages, timeout_s=None):
            raise RerankTimeout("no answer within 15 s")

    reranker = Reranker("llamacpp", client=Ollama(), llama=llama_config(tmp_path), server_factory=Slow)
    with caplog.at_level("WARNING"):
        assert run(reranker.rerank("q", [("a", "x"), ("b", "y")])) is None
    assert not reranker._failed and run(reranker.status()).backend == LLAMACPP   # not left out: only slow now
    assert any("too slow" in record.message for record in caplog.records)


# --------------------------------------------------------------------------- #
# Wiring and the guide
# --------------------------------------------------------------------------- #

def test_the_index_passes_the_wired_configuration(tmp_path):
    from engine.core.settings import KnowledgeSettings
    from engine.knowledge.knowledge_index import KnowledgeIndex
    from engine.storage.database import Database

    index = KnowledgeIndex(Database(tmp_path / "db.sqlite"), Ollama(), "fake", [], options=KnowledgeSettings())
    assert index.reranker._llama is None
    config = llama_config(tmp_path)
    index._reranker, index.reranker_llama = None, lambda: config
    assert index.reranker._llama is config
    run(index.shutdown_reranker())


def test_llama_config_reads_the_settings(tmp_path):
    from engine.core.settings import KnowledgeSettings
    from engine.knowledge.reranker_server import llama_config as from_settings

    knowledge = KnowledgeSettings(reranker_gpu_layers=-1, reranker_threads=6, reranker_context=8192, reranker_idle_s=0)
    settings = SimpleNamespace(knowledge=knowledge, paths=SimpleNamespace(models_dir=tmp_path, data_dir=tmp_path),
                               llamacpp=SimpleNamespace(binary=""))
    backend = SimpleNamespace(binary=lambda: "/the/backend/choice")
    config = from_settings(settings, backend)
    assert config.models_dirs[0] == tmp_path and config.log_file == tmp_path / "llamacpp-reranker.log"
    assert (config.gpu_layers, config.threads, config.context, config.idle_s) == (-1, 6, 8192, 0.0)
    assert config.binary() == "/the/backend/choice" and not config.on_cpu


def test_install_guide_suggests_the_qwen3_reranker_gguf(tmp_path):
    guide = install_guide(16000, 500, models_dir=str(tmp_path), llama_server=False)
    assert guide["model"] == "ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF" and guide["memory_mb"] == 640
    assert guide["license"] == "Apache-2.0" and guide["backend"] == LLAMACPP
    assert guide["steps"][0].startswith("huggingface-cli download ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF")
    assert str(tmp_path) in guide["steps"][0] and "llama-server" in guide["explanation"]
    assert guide["alternative"]["steps"][0] == "pip install sentence-transformers"
    assert RerankerStatus(LLAMACPP, "m", "cpu").to_dict()["backend"] == "llamacpp"
