"""
RT-5 on the real start paths: CarlEgid's llama-server (the fake binary of the llama.cpp tests, a real child process)
and the colibrì / vLLM / Strata lifecycle (its fake host and probe). With engines.load_profile on, each start is
measured once, failed starts too, and its first answered request completes the same profile; with it off nothing is
measured and nothing of RT-5 is imported by the start; a start that never happened is not a load.
"""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from engine.llm.engines import load_watching
from engine.llm.engines.identity import COLIBRI_FORMAT
from engine.llm.speeds import inference_metrics
from engine.llm.speeds.store import forget_stores, store_in
from tests.unit.llm.backends.test_llamacpp_backend import (  # noqa: F401  (fixtures)
    collect, fake_binary, fake_ollama_url, gguf, no_conventional_binaries, run_with_fake_server)
from tests.unit.llm.engines.test_engine_lifecycle import make
from tests.unit.llm.engines.test_load_profile import FakeProbe


@pytest.fixture(autouse=True)
def fresh():
    forget_stores()
    inference_metrics.reset()
    yield
    inference_metrics.reset()


def test_a_llama_server_start_is_measured_and_its_first_request_completes_it(tmp_path, gguf, fake_binary,
                                                                              fake_ollama_url):
    async def scenario(client, backend):
        backend.load_profile_on = lambda: True
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}]))
        await collect(client.chat_stream("moe", [{"role": "user", "content": "again"}]))
        return backend

    run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    store = inference_metrics.metrics()
    assert len(store.loads) == 1
    found = store.loads[0]
    assert found["engine"] == "llamacpp" and found["model"] == "moe" and found["ok"] is True
    assert found["weights"] == [str(gguf)] and found["weights_mb"] is not None and found["load_s"] > 0
    assert found["cached_before"] is not None and found["read_mb"] is not None     # a real process's /proc
    assert found["first"]["prompt_tokens"] == 123                                   # the fake server's usage
    records = [record for record in store.records if record["engine"] == "llama-server"]
    assert [record.get("load_profile") for record in records] == [found["id"], None]
    saved = store_in(tmp_path / "data").loads()
    assert [row["id"] for row in saved] == [found["id"]] and saved[0]["first"]["prompt_tokens"] == 123


def test_with_the_switch_off_a_llama_server_start_measures_nothing(tmp_path, gguf, fake_binary, fake_ollama_url):
    async def scenario(client, backend):
        backend.load_profile_on = lambda: False
        await collect(client.chat_stream("moe", [{"role": "user", "content": "hi"}]))
        return backend._server

    server = run_with_fake_server(tmp_path, gguf, fake_binary, fake_ollama_url, scenario)
    assert server is None or server.load_watch is None
    assert not inference_metrics.metrics().loads and not inference_metrics.metrics().first_pending


def lifecycle(tmp_path, *, on=True):
    life, host, probe, ollama, settings = make(tmp_path)
    settings.engines.load_profile = on
    life.load_probe = FakeProbe()
    return life, host, probe, settings


def test_a_colibri_start_is_measured_over_its_process_group(tmp_path):
    life, host, probe, settings = lifecycle(tmp_path)
    outcome = asyncio.run(life.ensure("colibri"))
    assert outcome.ok and outcome.started
    found = inference_metrics.metrics().loads[0]
    assert found["engine"] == "colibri" and found["ok"] and found["model"] == "Inkling-Q4"
    pid = max(host.procs)
    assert life.load_probe.groups and set(life.load_probe.groups) == {pid}
    assert found["health_s"] is not None and found["cached_before"] == 0.1
    assert inference_metrics.metrics().first_pending["colibri"].model == "Inkling-Q4"
    machine = store_in(tmp_path / "data").loads()[0]
    assert machine["id"] == found["id"]                       # saved with the card's machine key (the fake 8 GB)


def test_a_failed_lifecycle_start_is_measured_and_waits_for_no_request(tmp_path):
    life, host, probe, settings = lifecycle(tmp_path)
    host.exit_at_start = True
    outcome = asyncio.run(life.ensure("colibri"))
    assert not outcome.ok
    found = inference_metrics.metrics().loads[0]
    assert found["ok"] is False and "exited at start" in found["reason"]
    assert inference_metrics.metrics().first_pending == {}


def test_a_start_that_never_happened_is_not_a_load_and_the_switch_off_measures_nothing(tmp_path):
    life, host, probe, settings = lifecycle(tmp_path, on=False)
    assert asyncio.run(life.ensure("colibri")).ok
    assert not inference_metrics.metrics().loads

    class Never:
        finished, pid, engine = False, None, "colibri"

        def finish(self, *args):
            raise AssertionError("never finished: it never started")
    asyncio.run(load_watching.end(life, Never(), None))


def test_the_weights_each_engine_reads(tmp_path):
    gguf_file = tmp_path / "Inkling.gguf"
    gguf_file.write_bytes(b"GGUF" + b"\0" * 64)
    colibri = tmp_path / "Inkling.colibri"
    colibri.mkdir()
    (colibri / "experts.bin").write_bytes(b"x")
    hf = tmp_path / "Qwen3-4B"
    hf.mkdir()
    (hf / "config.json").write_text("{}")
    for name in ("model-00001.safetensors", "model-00002.safetensors"):
        (hf / name).write_bytes(b"x")
    config = tmp_path / "strata-inkling.json"
    config.write_text(json.dumps({"exe": "component:engine", "args": ["--native", str(gguf_file)]}))
    (colibri / "gguf.json").write_text(json.dumps({"format": COLIBRI_FORMAT, "gguf": str(gguf_file), "size": 68}))
    assert load_watching.weights_of("colibri", str(colibri)) == [str(gguf_file), str(colibri / "experts.bin")]
    assert load_watching.weights_of("vllm", str(hf)) == [str(hf / "model-00001.safetensors"),
                                                         str(hf / "model-00002.safetensors")]
    assert load_watching.weights_of("strata", str(config)) == [str(gguf_file)]
    assert load_watching.weights_of("vllm", str(tmp_path / "missing")) == [] == load_watching.weights_of("vllm", "")


def test_the_start_imports_nothing_of_rt5_with_the_switch_off():
    """The llama.cpp backend's hook reads the switch first: off, load_profile is never imported by a start."""
    from engine.llm.backends.llamacpp.server_lifecycle import ServerLifecycleMixin

    class Backend(ServerLifecycleMixin):
        load_profile_on = staticmethod(lambda: False)

    class Server:
        load_watch = None
    saved = sys.modules.pop("engine.llm.engines.load_profile", None)
    try:
        asyncio.run(Backend()._watch_load(Server(), None))
        assert "engine.llm.engines.load_profile" not in sys.modules
    finally:
        if saved is not None:
            sys.modules["engine.llm.engines.load_profile"] = saved
