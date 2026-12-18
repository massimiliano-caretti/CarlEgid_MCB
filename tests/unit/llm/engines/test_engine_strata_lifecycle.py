"""
A Strata server started, unloaded and stopped by CarlEgid (engine/llm/engines/lifecycle.py, identity.py), with the
fake operating system and /health of test_engine_lifecycle.py: no process, no GPU, no Strata.

  - a run config (strata-<model>.json) names its model file (--native / --model; --pack) and whether it is a Strata
    pack; a folder of them is read, other files ignored; the installed engine components are listed for the
    calibration's build;
  - the start command is the run config serving the wanted model, `--offline`, on the url's loopback port;
  - a Strata CarlEgid started gives the GPU back with POST /unload and keeps running; used again, the GPU is freed
    first (it is cold), with no second start; an unload that is refused or fails stops it instead ("busy" never:
    test_runtime_faults.py);
  - starting another engine unloads CarlEgid's Strata instead of stopping it;
  - a Strata CarlEgid did not start is used as it is, never unloaded nor stopped;
  - HttpProbe.loaded / unload read GET /health "loaded" and POST /unload (Content-Type JSON, the key, ?wait).
"""

from __future__ import annotations

import asyncio
import json
import signal

import httpx
import pytest

from engine.core.settings.models import STRATA_START_COMMAND, StrataSettings
from engine.llm.engines import identity
from engine.llm.engines.lifecycle import HttpProbe
from tests.unit.llm.engines.test_engine_lifecycle import FakeProbe, make, owned_file

URL = "http://127.0.0.1:8797/v1"
PACK = "quill-sq-10"


def run_config(folder, name, model_name, args, exe="component:strata-inkling", **extra) -> str:
    path = folder / f"strata-{name}.json"
    path.write_text(json.dumps({"exe": exe, "args": args, "model_name": model_name, "cwd": "/s/terminal/0.1.78",
                                **extra}), encoding="utf-8")
    return str(path)


class StrataProbe(FakeProbe):
    """FakeProbe, plus Strata's GET /health "loaded" and POST /unload (`unload_answer`)."""

    def __init__(self, host):
        super().__init__(host)
        self.unload_answer, self.loaded_answer, self.unloads = "unloaded", None, []

    async def served(self, url, key=""):
        if self.external and self.external[0] == url:
            return list(self.external[1])
        return [PACK, "other-q4"] if ":8797/" in url else await super().served(url, key)

    async def loaded(self, url, key=""):
        return self.loaded_answer

    async def unload(self, url, key="", wait_s=0.0):
        self.unloads.append((url, wait_s))
        return self.unload_answer


def make_strata(tmp_path, **overrides):
    life, host, _, ollama, settings = make(tmp_path)
    install = tmp_path / "install"
    install.mkdir()
    models = tmp_path / "strata-models"
    models.mkdir()
    (models / "Quill-SQ-10.strata").write_bytes(b"STRATA-pack" + b"\0" * 4096)
    run_config(install, PACK, PACK, ["--native", str(models / "Quill-SQ-10.strata"), "--max-context", "131072"])
    run_config(install, "other", "other-q4", ["--model", str(models / "other.gguf")])
    (install / "strata-broken.json").write_text("{", encoding="utf-8")
    (install / "notes.json").write_text("{}", encoding="utf-8")
    settings.remote_models.strata = StrataSettings(enabled=True, model_path=str(install), **overrides)
    probe = StrataProbe(host)
    life.probe = probe
    return life, host, probe, ollama, settings


def signalled(host, pid) -> list:
    return [number for group, number in host.signals if group == pid]


# --------------------------------------------------------------------------- #
# Run configs
# --------------------------------------------------------------------------- #

def test_a_run_config_names_its_model_file_and_whether_it_is_a_pack(tmp_path):
    gguf = tmp_path / "Quill-Q4_K_M.gguf"
    gguf.write_bytes(b"GGUF" + b"\0" * 2048)
    native = identity.strata_config(run_config(tmp_path, "a", "a-sq-10", ["--native", str(tmp_path / "A.strata")]))
    assert native.model_id == "a-sq-10" and native.pack and native.weights is None             # the file is missing
    assert native.exe == "component:strata-inkling" and native.cwd == "/s/terminal/0.1.78"
    own = identity.strata_config(run_config(tmp_path, "b", "b-q4", ["--model", str(gguf), "--max-context", "8"]))
    assert not own.pack and own.model_file == str(gguf) and own.weights.size == gguf.stat().st_size
    packed = identity.strata_config(run_config(tmp_path, "c", "c", ["--pack", "/p/c-pack", "--model", str(gguf)]))
    assert packed.pack and packed.model_file == "/p/c-pack"
    assert identity.strata_config(run_config(tmp_path, "d", "d", ["--model", str(gguf)]), "renamed").model_id == \
        "renamed"
    assert identity.strata_config(run_config(tmp_path, "e", "e", ["--model", "x"], exe="")) is None
    (tmp_path / "strata-f.json").write_text(json.dumps({"exe": "x", "model_name": "f"}), encoding="utf-8")
    (tmp_path / "strata-g.json").write_text("not json", encoding="utf-8")
    assert identity.strata_config(tmp_path / "strata-f.json") is None
    assert identity.strata_config(tmp_path / "strata-g.json") is None
    assert identity.strata_config(tmp_path / "missing.json") is None
    assert [item.model_id for item in identity.strata_configs(str(tmp_path))] == ["a-sq-10", "b-q4", "c", "d"]
    assert [item.model_id for item in identity.strata_configs(str(tmp_path / "strata-b.json"), "x")] == ["x"]
    assert identity.strata_configs("") == [] and identity.strata_configs(str(tmp_path / "none")) == []
    note = identity.pack_note("quill:9b", native)
    assert note.startswith("Strata reads another file of quill:9b: A.strata (a Strata pack, another quantisation)")
    assert "Its answers differ" in note and "another GGUF" in identity.pack_note("quill:9b", own)


def test_the_installed_engine_components_name_the_engines_version(tmp_path):
    components = tmp_path / "components"
    (components / "shapes" / "inkling2" / "engine" / "0.1.73-linux-x86_64-cuda-cuda13").mkdir(parents=True)
    (components / "engine" / "0.1.70").mkdir(parents=True)
    (components / "engine" / "notes.txt").write_text("", encoding="utf-8")
    expected = ["engine/0.1.70", "shapes/inkling2/engine/0.1.73-linux-x86_64-cuda-cuda13"]
    assert identity.strata_engine_versions({"STRATA_COMPONENTS_DIR": str(components)}) == expected
    (tmp_path / "xdg" / "strata").mkdir(parents=True)
    (tmp_path / "xdg" / "strata" / "components").symlink_to(components)
    assert identity.strata_engine_versions({"XDG_DATA_HOME": str(tmp_path / "xdg")}) == expected
    assert identity.strata_engine_versions({"STRATA_COMPONENTS_DIR": str(tmp_path / "none")}) == []


# --------------------------------------------------------------------------- #
# Start
# --------------------------------------------------------------------------- #

def test_the_start_is_the_run_config_serving_the_model_offline_on_the_loopback_port(tmp_path):
    life, _, _, _, settings = make_strata(tmp_path)
    argv, cwd, values = life.plan("strata", PACK)
    assert cwd is None and argv[1:3] == ["serve", "--profile"] and argv[0].endswith("/strata/bin/strata")
    assert argv[3] == str(tmp_path / "install" / f"strata-{PACK}.json") and values["model_id"] == PACK
    assert argv[4:] == ["--host", "127.0.0.1", "--port", "8797", "--offline"] and "{" not in " ".join(argv)
    assert life.plan("strata", "other-q4")[2]["model_path"].endswith("strata-other.json")
    assert life.plan("strata", "nope") == "no Strata run config serving nope in remote_models.strata.model_path"
    assert STRATA_START_COMMAND.startswith("~/strata/bin/strata serve --profile {model_path}")
    settings.remote_models.strata = StrataSettings(enabled=False, model_path=str(tmp_path / "install"))
    assert life.plan("strata", PACK) == "Strata is off (remote_models.strata.enabled)"
    settings.remote_models.strata = StrataSettings(enabled=True)
    assert "remote_models.strata.model_path" in life.plan("strata", PACK)


def test_a_started_strata_unloads_instead_of_stopping_and_wakes_without_a_start(tmp_path):
    life, host, probe, ollama, _ = make_strata(tmp_path)
    started = asyncio.run(life.ensure("strata", PACK))
    assert started.ok and started.started and started.cold and started.model_id == PACK
    pid = life.owned("strata").pid
    assert owned_file(tmp_path)["strata"]["model_path"].endswith(f"strata-{PACK}.json")
    released = asyncio.run(life.release("strata"))
    assert released.ok and probe.unloads == [(URL, 5.0)]                     # engines.stop_timeout_s
    assert host.alive(pid) and life.owned("strata") is not None and not signalled(host, pid)
    assert life.released == {"strata"} and life.state("strata")["released"] is True
    ollama.load("qwen3.5:9b")                                                # CarlEgid's model, loaded meanwhile
    unloaded = len(ollama.unloaded)
    woken = asyncio.run(life.ensure("strata", PACK))
    assert woken.ok and not woken.started and woken.cold and len(host.started) == 1
    assert ollama.unloaded[unloaded:] == ["qwen3.5:9b"] and life.released == set()   # the GPU freed first
    probe.loaded_answer = True
    again = asyncio.run(life.ensure("strata", PACK))
    assert again.ok and not again.cold and not again.started


def test_loaded_false_is_cold_too(tmp_path):
    life, host, probe, _, _ = make_strata(tmp_path)
    asyncio.run(life.ensure("strata", PACK))
    probe.loaded_answer = False                                              # unloaded by Strata's own idle timer
    assert asyncio.run(life.ensure("strata", PACK)).cold and len(host.started) == 1


@pytest.mark.parametrize("answer", ["unsupported", "HTTP 503", "ConnectError: connection refused"])   # busy: RT-1
def test_an_unload_refused_or_failed_stops_it_instead(tmp_path, answer):
    life, host, probe, _, _ = make_strata(tmp_path)
    asyncio.run(life.ensure("strata", PACK))
    pid = life.owned("strata").pid
    probe.unload_answer = answer
    assert asyncio.run(life.release("strata")).ok
    assert signalled(host, pid) == [signal.SIGINT] and life.owned("strata") is None and life.released == set()
    assert owned_file(tmp_path) == {}


def test_starting_another_engine_unloads_carlegids_strata_and_leaves_it_running(tmp_path):
    life, host, probe, _, _ = make_strata(tmp_path)
    asyncio.run(life.ensure("strata", PACK))
    strata_pid = life.owned("strata").pid
    colibri = asyncio.run(life.ensure("colibri", "Inkling-Q4"))
    assert colibri.ok and colibri.started and probe.unloads == [(URL, 5.0)]
    assert host.alive(strata_pid) and not signalled(host, strata_pid) and life.released == {"strata"}
    colibri_pid = life.owned("colibri").pid
    back = asyncio.run(life.ensure("strata", PACK))                         # colibrì cannot unload: stopped
    assert back.ok and back.cold and not back.started and signalled(host, colibri_pid) == [signal.SIGINT]
    assert life.owned("colibri") is None and len(host.started) == 2


def test_a_strata_carlegid_did_not_start_is_never_unloaded_or_stopped(tmp_path):
    life, host, probe, _, _ = make_strata(tmp_path)
    probe.external, probe.loaded_answer = (URL, [PACK]), False
    used = asyncio.run(life.ensure("strata", PACK))
    assert used.ok and not used.started and used.cold and not host.started  # the GPU freed for it, itself untouched
    for refused in (asyncio.run(life.release("strata")), asyncio.run(life.stop("strata"))):
        assert not refused.ok and refused.reason == "Strata was not started by CarlEgid: left alone"
    probe.external = (URL, ["someone-elses"])
    other = asyncio.run(life.ensure("strata", PACK))
    assert not other.ok and "left alone" in other.reason
    assert probe.unloads == [] and host.signals == [] and not host.started


def test_a_released_strata_holds_no_gpu_for_the_automatic_choice(tmp_path):
    from types import SimpleNamespace

    from engine.llm.engines import routing

    life, _, _, _, _ = make_strata(tmp_path)
    selector = SimpleNamespace(lifecycle=life, _services=SimpleNamespace(llamacpp=None))
    asyncio.run(life.ensure("strata", PACK))
    assert asyncio.run(routing._loaded_engine(selector)) == "strata"
    asyncio.run(life.release("strata"))
    assert asyncio.run(routing._loaded_engine(selector)) == ""


def test_the_shutdown_stops_a_released_strata(tmp_path):
    life, host, _, _, _ = make_strata(tmp_path)
    asyncio.run(life.ensure("strata", PACK))
    pid = life.owned("strata").pid
    asyncio.run(life.release("strata"))
    asyncio.run(life.shutdown())
    assert signalled(host, pid) == [signal.SIGINT] and life.owned("strata") is None and life.released == set()


# --------------------------------------------------------------------------- #
# HttpProbe
# --------------------------------------------------------------------------- #

@pytest.fixture()
def strata_http(monkeypatch):
    from engine.core.platform import http_client

    seen, answers = [], {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = answers[request.url.path]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def fake_client(kind, pinned=False, *, check=None, timeout=None, **options):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout, **options)

    monkeypatch.setattr(http_client, "make_client", fake_client)
    return seen, answers


def test_the_probe_reads_loaded_from_health(strata_http):
    seen, answers = strata_http
    for body, expected in (({"status": "ok", "loaded": True}, True), ({"loaded": False}, False),
                           ({"status": "ok"}, None)):
        answers["/health"] = httpx.Response(200, json=body)
        assert asyncio.run(HttpProbe().loaded(URL, "k1")) is expected
    assert str(seen[-1].url) == "http://127.0.0.1:8797/health" and seen[-1].headers["authorization"] == "Bearer k1"
    answers["/health"] = httpx.ConnectError("refused")
    assert asyncio.run(HttpProbe().loaded(URL)) is None


def test_the_probe_unloads_with_a_json_post(strata_http):
    seen, answers = strata_http
    answers["/unload"] = httpx.Response(200, json={"status": "unloaded"})
    assert asyncio.run(HttpProbe().unload(URL, "k1", 5.0)) == "unloaded"
    post = seen[-1]
    assert post.method == "POST" and str(post.url) == "http://127.0.0.1:8797/unload?wait=5"
    assert post.headers["content-type"] == "application/json" and post.headers["authorization"] == "Bearer k1"
    assert asyncio.run(HttpProbe().unload(URL)) == "unloaded" and "wait" not in str(seen[-1].url)
    answers["/unload"] = httpx.Response(409, json={"status": "busy"})
    assert asyncio.run(HttpProbe().unload(URL)) == "busy"
    answers["/unload"] = httpx.Response(503, text="stuck")
    assert asyncio.run(HttpProbe().unload(URL)) == "HTTP 503"
    answers["/unload"] = httpx.ConnectError("refused")
    assert asyncio.run(HttpProbe().unload(URL)).startswith("ConnectError")
