"""
colibrì / vLLM started and stopped by CarlEgid (engine/llm/engines/lifecycle.py), with a fake operating system and a
fake /health: no process is started, no GPU used. Only the processes CarlEgid started are ever signalled (same pid AND
start time); the GPU is freed first (the other owned engine, the idle llama-server, CarlEgid's own Ollama models;
another program's model on Ollama is never unloaded: nothing starts); a start that exits or never answers is stopped
and reported; a server of another program is left alone.
"""

from __future__ import annotations

import asyncio
import json
import signal
from types import SimpleNamespace

import pytest

from engine.core.settings.models import COLIBRI_START_COMMAND, ColibriSettings, EnginesSettings, VllmSettings
from engine.llm.engines.lifecycle import EngineLifecycle, ProcessHost, command_line
from tests.support.ollama_owner_fakes import LoadedModels


class FakeHost(ProcessHost):
    def __init__(self):
        super().__init__()
        self.next_pid, self.started, self.signals = 4000, [], []
        self.procs: dict[int, dict] = {}                # pid -> {create, alive, dies_on}
        self.exit_at_start = False

    def spawn(self, argv, cwd, log):
        self.next_pid += 1
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("loading\nCUDA out of memory\n" if self.exit_at_start else "loading\n")
        named = next((argv[i + 1] for i, part in enumerate(argv[:-1]) if part in ("--model-id",
                                                                                   "--served-model-name")), "")
        self.procs[self.next_pid] = {"create": 1000.0 + self.next_pid, "alive": not self.exit_at_start,
                                     "dies_on": {signal.SIGINT}, "port": argv[argv.index("--port") + 1],
                                     "answers": True, "model": named}     # answers: GET /health (alive, not stuck)
        self.started.append((argv, cwd))
        return self.next_pid

    def create_time(self, pid):
        proc = self.procs.get(pid)
        return proc["create"] if proc else None

    def alive(self, pid):
        return bool(self.procs.get(pid, {}).get("alive"))

    def signal_group(self, pgid, number):
        self.signals.append((pgid, number))
        proc = self.procs.get(pgid)
        if proc and number in proc["dies_on"]:
            proc["alive"] = False

    def program_found(self, program, cwd):
        return True


class FakeProbe:
    """/health, /v1/models and one chat request of the fake servers (RT-3: `answer` is what a real request gets)."""

    def __init__(self, host: FakeHost):
        self.host, self.up_after_start, self.external = host, True, None    # external: (url, [ids]) not CarlEgid's
        self.answer = (200, {"choices": [{"message": {"content": "ready"}}], "usage": {"completion_tokens": 2}})
        self.rows: dict[str, dict] = {}                 # model id -> extra fields of its /v1/models row (root ...)
        self.inferred: list[tuple[str, dict]] = []

    async def healthy(self, url):
        if self.external and self.external[0] == url:
            return True
        return self.up_after_start and bool(self._on(url))

    def _on(self, url) -> list[dict]:
        """The fake processes answering at `url`."""
        return [p for p in self.host.procs.values() if p["alive"] and p.get("answers", True)
                and f":{p['port']}/" in url]

    async def served(self, url, key=""):
        if self.external and self.external[0] == url:
            return list(self.external[1])
        return [p["model"] for p in self._on(url) if p.get("model")] or ["Inkling-Q4"]   # its --model-id

    async def models(self, url, key=""):
        return [{"id": name, "object": "model", **self.rows.get(name, {})} for name in await self.served(url, key)]

    async def infer(self, url, key, payload, timeout_s):
        self.inferred.append((url, payload))
        return self.answer


class FakeOllama(LoadedModels):
    def __init__(self):
        super().__init__()
        self.load("qwen3.5:9b")                         # CarlEgid's chat model, idle


class FakeLlama:
    def __init__(self, busy=False):
        self._server, self.busy, self.yields = SimpleNamespace(model="qwen3-coder:30b"), busy, []

    async def yield_to_chat(self, model, idle_s):
        self.yields.append((model, idle_s))
        if not self.busy:
            self._server = None


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


def make(tmp_path, *, selector=True, model_path=None, llama=None, **overrides):
    model_path = str(tmp_path / "Inkling-Q4.colibri") if model_path is None else model_path
    (tmp_path / "Inkling-Q4.colibri").mkdir(exist_ok=True)
    (tmp_path / "Qwen3-4B").mkdir(exist_ok=True)
    program = tmp_path / "colibri" / "c"                 # the default command's folder, here (not this computer's)
    program.mkdir(parents=True, exist_ok=True)
    (program / "coli").write_text("")
    overrides.setdefault("start_command", COLIBRI_START_COMMAND.replace("~/colibri/c", str(program)))
    settings = SimpleNamespace(
        engines=EnginesSettings(selector=selector, start_timeout_s=30, stop_timeout_s=5),
        remote_models=SimpleNamespace(
            colibri=ColibriSettings(enabled=True, url="http://127.0.0.1:8788/v1", model_path=model_path, **overrides),
            vllm=VllmSettings(enabled=True, model_path=str(tmp_path / "Qwen3-4B"))))
    host, clock, ollama = FakeHost(), Clock(), FakeOllama()
    probe = FakeProbe(host)

    async def gpu():                                    # an 8 GB card: what Ollama's /api/ps holds is used
        used = sum(int(entry.get("size_vram") or 0) for entry in ollama.ps.values()) >> 20
        return SimpleNamespace(available=True, total_mb=8192, free_mb=8192 - used)
    life = EngineLifecycle(tmp_path / "data", lambda: settings, ollama=ollama, llamacpp=lambda: llama, host=host,
                           probe=probe, sleep=clock.sleep, clock=clock, gpu=gpu)
    return life, host, probe, ollama, settings


def owned_file(tmp_path) -> dict:
    path = tmp_path / "data" / "engines" / "owned.json"
    return json.loads(path.read_text()) if path.exists() else {}


def test_the_command_is_one_program_without_a_shell():
    argv, cwd = command_line("cd ~/colibri/c && /usr/bin/python3 ./coli serve --model {model_path} --port {port} "
                             "--model-id {model_id}", {"model_path": "/m/My Model.colibri", "port": 8788,
                                                       "model_id": "ink"})
    assert cwd.endswith("/colibri/c") and not cwd.startswith("~")
    assert argv == ["/usr/bin/python3", "./coli", "serve", "--model", "/m/My Model.colibri", "--port", "8788",
                    "--model-id", "ink"]
    argv, cwd = command_line("~/env/bin/vllm serve {model_path}", {"model_path": "/x"})
    assert cwd is None and not argv[0].startswith("~") and argv[-1] == "/x"
    for bad in ("vllm serve x; rm -rf ~", "a | b", "cd x && a && b", "a > log", "", "a $(b)"):
        with pytest.raises(ValueError):
            command_line(bad, {})


def test_a_start_frees_the_gpu_and_records_the_owned_process(tmp_path):
    llama = FakeLlama()
    life, host, probe, ollama, _ = make(tmp_path, llama=llama)
    outcome = asyncio.run(life.ensure("colibri", "Inkling-Q4"))
    assert outcome.ok and outcome.started and outcome.model_id == "Inkling-Q4"
    assert ollama.unloaded == ["qwen3.5:9b"] and llama.yields == [("\x00engine-selector", 0.0)]
    assert llama._server is None
    argv, cwd = host.started[0]
    assert cwd.endswith("colibri/c") and "--host" in argv and argv[argv.index("--host") + 1] == "127.0.0.1"
    assert argv[argv.index("--port") + 1] == "8788" and argv[argv.index("--model-id") + 1] == "Inkling-Q4"
    entry = owned_file(tmp_path)["colibri"]
    assert entry["pid"] == 4001 and entry["create_time"] == 5001.0 and entry["model_id"] == "Inkling-Q4"
    assert life.state("colibri")["pid"] == 4001
    again = asyncio.run(life.ensure("colibri", "Inkling-Q4"))     # running with that model: nothing started again
    assert again.ok and not again.started and len(host.started) == 1


def test_a_busy_llama_server_starts_nothing(tmp_path):
    life, host, _, ollama, _ = make(tmp_path, llama=FakeLlama(busy=True))
    outcome = asyncio.run(life.ensure("colibri", "Inkling-Q4"))
    assert not outcome.ok and "llama-server" in outcome.reason and not host.started and ollama.unloaded == []


def test_another_programs_model_on_ollama_is_never_unloaded_nothing_starts(tmp_path):
    llama = FakeLlama()
    life, host, _, ollama, _ = make(tmp_path, llama=llama)
    ollama.load("judge:7b", owner="other")              # another application keeps it warm on the same Ollama
    outcome = asyncio.run(life.ensure("colibri", "Inkling-Q4"))
    assert not outcome.ok and "another program's model judge:7b" in outcome.reason and "not started" in outcome.reason
    assert ollama.unloaded == [] and llama.yields == [] and not host.started
    ollama.leaving("judge:7b")                          # it leaves by itself: CarlEgid's own idle model moves
    read = ollama.loaded_models

    async def leaves(max_age=0):                        # ... and is gone at Ollama's next report (RT-1: confirmed)
        found = await read(max_age)
        ollama.ps.pop("judge:7b", None)
        return found
    ollama.loaded_models = leaves
    assert asyncio.run(life.ensure("colibri", "Inkling-Q4")).ok and ollama.unloaded == ["qwen3.5:9b"]


def test_a_start_that_exits_is_reported_and_forgotten(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    host.exit_at_start = True
    outcome = asyncio.run(life.ensure("colibri"))
    assert not outcome.ok and "exited at start" in outcome.reason and "CUDA out of memory" in outcome.reason
    assert owned_file(tmp_path) == {} and not host.signals


def test_a_start_that_never_answers_is_stopped(tmp_path):
    life, host, probe, _, _ = make(tmp_path)
    probe.up_after_start = False
    outcome = asyncio.run(life.ensure("colibri"))
    assert not outcome.ok and "did not answer GET /health within 30 s" in outcome.reason
    assert host.signals == [(4001, signal.SIGINT)] and owned_file(tmp_path) == {}


def test_sigterm_follows_when_sigint_is_not_enough(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    asyncio.run(life.ensure("colibri"))
    host.procs[4001]["dies_on"] = {signal.SIGTERM}
    outcome = asyncio.run(life.stop("colibri"))
    assert outcome.ok and host.signals == [(4001, signal.SIGINT), (4001, signal.SIGTERM)]
    assert owned_file(tmp_path) == {}


def test_a_process_that_survives_both_signals_is_reported_never_killed(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    asyncio.run(life.ensure("colibri"))
    host.procs[4001]["dies_on"] = set()
    outcome = asyncio.run(life.stop("colibri"))
    assert not outcome.ok and "still runs" in outcome.reason
    assert [number for _, number in host.signals] == [signal.SIGINT, signal.SIGTERM]
    assert "colibri" in owned_file(tmp_path)


def test_never_a_process_carlegid_did_not_start(tmp_path):
    life, host, probe, _, _ = make(tmp_path)
    assert not asyncio.run(life.stop("colibri")).ok and not host.signals        # nothing recorded
    probe.external = ("http://127.0.0.1:8788/v1", ["SomeoneElse"])
    outcome = asyncio.run(life.ensure("colibri", "Inkling-Q4"))
    assert not outcome.ok and "left alone" in outcome.reason and not host.started and not host.signals
    probe.external = ("http://127.0.0.1:8788/v1", ["Inkling-Q4"])
    assert asyncio.run(life.ensure("colibri", "Inkling-Q4")).ok and not host.started   # the right model: used


def test_a_reused_pid_is_not_carlegids(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    asyncio.run(life.ensure("colibri"))
    host.procs[4001]["create"] = 9999.0                 # the pid now belongs to another program
    assert life.owned("colibri") is None and owned_file(tmp_path) == {}
    assert not asyncio.run(life.stop("colibri")).ok and not host.signals


def test_one_gpu_engine_at_a_time(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    asyncio.run(life.ensure("colibri"))
    outcome = asyncio.run(life.ensure("vllm", "Qwen3-4B"))
    assert outcome.ok and outcome.started and (4001, signal.SIGINT) in host.signals
    assert set(owned_file(tmp_path)) == {"vllm"}
    argv, _ = host.started[1]
    assert argv[argv.index("--port") + 1] == "8787" and argv[argv.index("--served-model-name") + 1] == "Qwen3-4B"
    asyncio.run(life.shutdown())
    assert owned_file(tmp_path) == {} and host.signals[-1] == (4002, signal.SIGINT)


@pytest.mark.parametrize("change, reason", [
    (lambda s: setattr(s.engines, "selector", False), "engines.selector"),
    (lambda s: setattr(s.remote_models.colibri, "enabled", False), "remote_models.colibri.enabled"),
    (lambda s: setattr(s.remote_models.colibri, "model_path", ""), "model_path"),
    (lambda s: setattr(s.remote_models.colibri, "url", "http://192.168.1.5:8788/v1"), "loopback"),
    (lambda s: setattr(s.remote_models.colibri, "start_command", "coli serve; reboot"), "start_command"),
    (lambda s: setattr(s.remote_models.colibri, "model_path", "/no/such.colibri"), "does not exist"),
])
def test_what_cannot_be_started_says_why(tmp_path, change, reason):
    life, host, _, ollama, settings = make(tmp_path)
    change(settings)
    outcome = asyncio.run(life.ensure("colibri"))
    assert not outcome.ok and reason in outcome.reason and not host.started and ollama.unloaded == []


def test_a_missing_program_is_not_installed(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    host.program_found = lambda program, cwd: False
    assert "not installed" in life.plan("vllm")


def test_a_missing_script_is_not_installed(tmp_path):
    life, _, _, _, _ = make(tmp_path)
    (tmp_path / "colibri" / "c" / "coli").unlink()
    assert "./coli not found" in life.plan("colibri")


def test_a_folder_of_imports_starts_the_one_asked_for(tmp_path):
    root = tmp_path / "colibri-models"
    for name in ("A-Q4", "B-Q8"):
        (root / f"{name}.colibri").mkdir(parents=True)
    life, host, _, _, _ = make(tmp_path, model_path=str(root))
    assert asyncio.run(life.ensure("colibri", "B-Q8")).ok
    argv, _ = host.started[0]
    assert argv[argv.index("--model") + 1] == str(root / "B-Q8.colibri")
    assert argv[argv.index("--model-id") + 1] == "B-Q8"
    assert "no colibrì import named C" in life.plan("colibri", "C")
