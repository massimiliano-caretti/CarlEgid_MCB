"""
The "mlresearch" (AI / ML Research) domain agent in the framework (engine/domains/science/mlresearch/agent.py,
engine/domains/science/mlresearch/tools.py), all mocked: no GPU, no PyTorch run, no model, no network, no CarlEgid instance.

  - declaration valid and built in; offered on its IT / EN triggers, its file formats and "@mlresearch"; near-miss
    sentences (a train to Florence, LoRa radio, a fine-tuned email) are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; an ML turn offers it with
    the same enum and turn note in every request; the next unrelated turn is back to identical;
  - owner only: a network user's turn never offers it and run_specialist refuses it;
  - a delegated run: its tools (no delegation except its mathematics helper), the playbook, the online services,
    a statistic computed by ml_stats;
  - dependencies: install hints per OS, bitsandbytes only where it exists, the "not installed" message (with the
    other Python that has PyTorch suggested);
  - safety: ml_free_vram always asks; training starts ask and are refused when the MEASURED free VRAM is not
    enough (Ollama models named, never unloaded); a started job records its run (git, seed, tracker, network off);
    Hugging Face downloads refused without consent (no contact) and pickle files never downloaded;
  - the tools compute: a safetensors header, a registry comparison, a profile through the (mocked) helper.
"""

from __future__ import annotations

import asyncio
import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def no_gpu(monkeypatch):
    """nvidia-smi is never run: 8 GB card with 2 GB free unless a test says otherwise; no git / GPU probes."""
    from engine.domains.framework import dependencies
    from engine.llm.residency import gpu_memory
    from engine.domains.science.mlresearch import repro

    async def query():
        return gpu_memory.GpuMemory(8192, 6192, 2000, True)

    monkeypatch.setattr(gpu_memory, "query_gpu_memory", query)
    monkeypatch.setattr(repro, "gpus", lambda: [])
    monkeypatch.setattr("engine.domains.science.mlresearch.torch_elsewhere", lambda settings: "")
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("mlresearch")


def _context(services, restricted=False, interactive=False, project_root=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive, project_root=project_root,
                          computer_access=not restricted)
    return context, events


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry
    from engine.domains.science.mlresearch.agent import AGENT

    assert "engine.domains.science.mlresearch.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert registry.validate(AGENT) == [] and registry.get("mlresearch") is AGENT
    assert AGENT.owner_only and AGENT.can_call == ("mathematics",) and AGENT.boundary
    tools = {factory().name: factory() for factory in AGENT.agent_tools}
    assert set(AGENT.auto_tools) <= set(tools) and all(tools[name].read_only for name in AGENT.auto_tools)
    for name in ("ml_free_vram", "ml_train", "ml_hub", "ml_log", "ml_profile"):
        assert name not in AGENT.auto_tools and not tools[name].read_only
    assert tools["ml_inspect"].reads_external_files and tools["ml_data"].reads_external_files
    prompt = registry.role_prompt(AGENT, None)
    assert "GOLDEN RULE" in prompt and "Hugging Face Hub (downloads)" in prompt and "Your scope:" in prompt
    assert ".safetensors" in prompt and "restricted unpickler" in prompt


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    async def embed(model, texts):
        raise RuntimeError("no embeddings in this test")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="e")),
                               ollama=SimpleNamespace(embed=embed))
    candidates = [c for c in registry.candidates(SimpleNamespace(agent=SimpleNamespace(
        domain_agents=True, domain_agents_disabled=[])), False) if c.name == "mlresearch"]
    decision = asyncio.run(on_demand.decide(services, candidates, text, files or []))
    return [(o.name, o.reason) for o in decision.offered]


@pytest.mark.parametrize("text", [
    "addestra la rete neurale e salva i checkpoint", "confronta i modelli su seed diversi",
    "quanta memoria della GPU per l'addestramento serve?", "è sovradattamento?", "fai lo studio di ablazione",
    "calcola il campo recettivo", "voglio fare il fine-tuning del modello", "abbassa il tasso di apprendimento",
    "train the classifier for 10 epochs", "the training loss became NaN", "plot the loss curves",
    "use gradient checkpointing and mixed precision", "count the FLOPs", "fine-tune a LoRA adapter",
    "log it to MLflow", "my CNN overfits", "check leakage between train and test splits"])
def test_triggers_offer_the_agent(text):
    assert _decide(text) == [("mlresearch", "trigger")]


@pytest.mark.parametrize("text", [
    "the train to Florence leaves at nine", "my data leaked in a breach", "fine-tune the wording of this email",
    "the seeds of the tomatoes are sprouting", "la loss del mio fondo d'investimento", "a model railway project",
    "LoRa radio module range with an ESP32", "the test set of questions for the interview",
    "what is the number of parameters of this function?"])
def test_near_misses_do_not_offer_it(text):
    assert _decide(text) == []


def test_files_and_mention_offer_it():
    for name in ("model.safetensors", "Qwen3-8B-Q4_K_M.gguf", "yolo.onnx", "best.ckpt", "weights.pth",
                 "events.out.tfevents.1728.host", "adapter_config.json"):
        assert _decide("what is this?", files=[name]) == [("mlresearch", "file")], name
    assert _decide("open weights.pth please") == [("mlresearch", "file")]
    assert _decide("read data.csv and notes.txt") == []
    assert _decide("@mlresearch compare the runs") == [("mlresearch", "mention")]


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn and access
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_ml_turn_offered(services, tmp_path, monkeypatch):
    # A 16k window: the prefix of the ML turn must stay put while there is room (with 8k, a day whose time note is
    # longer filled the window and the compaction dropped the past note at step 2, by design: window.py)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch, context_length=16384)
    from engine.domains.framework import registry
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"mlresearch"})
    services.tool_selector.select = _with_delegation(services)
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "mlresearch" not in _enum(plain) and not any(n.startswith("ml_") for n in plain["tools"])

    start = len(seen)
    _turn(runner, fake, chat, "compare my two neural networks across seeds and tell me if it is significant",
          scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
    requests = _requests(seen, start)
    assert len(requests) >= 2 and all("mlresearch" in _enum(r) for r in requests)
    assert len({r["schemas"] for r in requests}) == 1
    assert len({json.dumps(r["messages"][1:2], ensure_ascii=False) for r in requests}) == 1
    assert "- mlresearch: domain agent (AI / ML Research): AI / ML research lab" in json.dumps(
        requests[0]["messages"], ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "train my neural network on the GPU", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "mlresearch" not in request["schemas"] and not any(n.startswith("ml_") for n in request["tools"])
    context, _ = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("mlresearch", "compare runs", context))
    assert report.startswith("Unknown agent")


def test_delegated_run_statistic_computed(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("ml_stats", "auto")
    services.settings.agent.task_state_compaction = False
    context, _ = _context(services)
    start = len(seen)
    fake.scripts = [call("ml_stats", operation="paired", args={"a": [0.812, 0.807, 0.821, 0.815, 0.809, 0.818],
                                                                "b": [0.801, 0.804, 0.806, 0.811, 0.799, 0.808]}),
                    {"message": {"content": "Significant (p = 0.005)."}, "done": True}]
    report, _ = asyncio.run(run_specialist("mlresearch", "is A better than B over 6 seeds?", context))
    assert report == "Significant (p = 0.005)."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"ml_stats", "ml_arch", "ml_budget", "ml_train", "ml_runs", "ml_log", "ml_hub", "run_python"} <= tools
    assert not tools & {"delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "AI / ML Research" agent' in system and "carlegid_ml import Tracker" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "computed by CarlEgid" in result and "0.005009935" in result and "Wilcoxon" in result
    assert services.tools.get("ml_stats") is None                                   # agent-only tool


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed" in text and dependencies.install_command(dep, os_name) and dep.licence
    by_key = {dep.key: dep for dep in _agent().dependencies}
    assert "whl/cu124" in dependencies.install_command(by_key["torch"], "linux")
    assert "MPS" in dependencies.install_command(by_key["torch"], "macos")
    assert not dependencies.applies(by_key["bitsandbytes"], "macos")
    assert not dependencies.applies(by_key["nvidia_smi"], "macos")


def test_libraries_are_probed_in_the_training_python(monkeypatch):
    """The helpers run in mlresearch.python: the dependency report (and the tools' torch check) probes THAT
    interpreter when it is set, the agent's Python otherwise; other PYTHON dependencies keep the agent's."""
    from engine.domains.framework import dependencies
    from engine.domains.framework.spec import PYTHON, Dependency

    probed = {}

    def fake_modules(python, names):
        probed[python] = names
        return frozenset({"torch", "fvcore"}) if python.endswith("training/bin/python") else frozenset({"numpy"})

    monkeypatch.setattr(dependencies, "_agent_modules", fake_modules)
    other = Dependency("numpy", "NumPy", PYTHON, "numpy", "arrays", "BSD-3-Clause", {"any": "pip install numpy"})
    deps = [d for d in _agent().dependencies if d.key in ("torch", "fvcore", "mlflow")] + [other]
    assert all(d.python_setting == "mlresearch.python" for d in deps[:3])
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable="/envs/agent/bin/python"),
                               mlresearch=SimpleNamespace(python="~/training/bin/python"))
    dependencies.clear_cache()
    status = {s.dependency.key: (s.installed, s.found) for s in dependencies.check(deps, settings)}
    training = str(Path("~/training/bin/python").expanduser())
    assert set(probed) == {training, "/envs/agent/bin/python"}
    assert status == {"torch": (True, "mlresearch.python environment"),
                      "fvcore": (True, "mlresearch.python environment"), "mlflow": (False, ""),
                      "numpy": (True, "agent environment")}
    settings.mlresearch.python = ""                       # unset: the agent's Python, as before
    dependencies.clear_cache()
    probed.clear()
    assert not dict((s.dependency.key, s.installed) for s in dependencies.check(deps, settings))["torch"]
    assert set(probed) == {"/envs/agent/bin/python"}
    dependencies.clear_cache()


def test_missing_torch_is_reported_with_the_other_python(services, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.mlresearch.tools import MlBudgetTool, MlProfileTool

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    monkeypatch.setattr("engine.domains.science.mlresearch.torch_elsewhere", lambda settings: "/envs/torch/bin/python")
    context, _ = _context(services)
    result = asyncio.run(MlBudgetTool().run({"operation": "measure"}, context))
    assert not result.ok and "PyTorch is not installed" in result.output
    assert "/envs/torch/bin/python" in result.output and "mlresearch.python" in result.output
    profiled = asyncio.run(MlProfileTool().run({"script": "train.py"}, context))
    assert not profiled.ok and "PyTorch is not installed" in profiled.output


# --------------------------------------------------------------------------- #
# Safety: VRAM, training jobs, downloads
# --------------------------------------------------------------------------- #

def test_free_vram_always_asks(services):
    from engine.domains.science.mlresearch.tools import MlFreeVramTool

    tool = MlFreeVramTool()
    context, _ = _context(services)
    assert tool.always_confirm({}, context) and tool.requires_confirmation({}, context)
    assert "qwen3:8b" in tool.permission_summary({"models": ["qwen3:8b"], "reason": "training"})


def _ollama(services, monkeypatch, loaded, unloaded=None):
    async def running():
        return [{"name": name, "size_vram": mb * 2**20} for name, mb in loaded]

    async def unload(name):
        if unloaded is not None:
            unloaded.append(name)

    monkeypatch.setattr(services.ollama, "list_running", running, raising=False)
    monkeypatch.setattr(services.ollama, "unload_model", unload, raising=False)


def test_training_refused_when_the_measured_vram_is_short(services, tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.tools import MlTrainTool

    unloaded, started = [], []
    _ollama(services, monkeypatch, [("qwen3.5:4b", 4100)], unloaded)

    async def start_background(*args, **kwargs):
        started.append(args)

    monkeypatch.setattr(services.shells, "start_background", start_background)
    (tmp_path / "train.py").write_text("print('hi')\n")
    context, _ = _context(services, project_root=tmp_path)
    tool = MlTrainTool()
    assert tool.requires_confirmation({"action": "start"}, context)
    assert not tool.requires_confirmation({"action": "status"}, context)
    result = asyncio.run(tool.run({"action": "start", "script": str(tmp_path / "train.py"), "name": "big",
                                   "args": {"needed_mb": 6000}}, context))
    assert not result.ok and "6000 MB" in result.output and "qwen3.5:4b (4100 MB)" in result.output
    assert "ask the user" in result.output and not unloaded and not started
    assert not (tmp_path / "mlruns").exists()


def test_training_job_started_with_its_run_recorded(services, tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.tools import MlTrainTool

    _ollama(services, monkeypatch, [])
    launched = {}

    async def start_background(conversation, name, command, cwd, log_dir, plan=None):
        launched.update(name=name, command=command, cwd=cwd, plan=plan)
        log_dir.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(process=SimpleNamespace(pid=4_194_305, returncode=None),   # never a live PID
                                   log_path=log_dir / f"{name}.log")

    monkeypatch.setattr(services.shells, "start_background", start_background)
    (tmp_path / "train.py").write_text("import torch\ntorch.manual_seed(0)\n")
    context, _ = _context(services, project_root=tmp_path)
    result = asyncio.run(MlTrainTool().run({"action": "start", "script": str(tmp_path / "train.py"), "name": "toy",
                                            "args": {"seed": 3, "config": {"lr": 0.001}, "needed_mb": 500}},
                                           context))
    assert result.ok and "job 'ml_toy'" in result.output and "Network: off" in result.output
    run_dir = next((tmp_path / "mlruns").glob("*/*/carlegid_ml.py")).parent
    assert (run_dir / "params" / "lr").read_text() == "0.001" and (run_dir / "params" / "seed").read_text() == "3"
    assert json.loads((run_dir / "artifacts" / "reproducibility.json").read_text())["seeds"] == [3]
    assert f"CARLEGID_ML_RUN_DIR={run_dir}" in launched["command"] or str(run_dir) in launched["command"]
    assert "PYTHONHASHSEED=3" in launched["command"] and "HF_HUB_OFFLINE=1" in launched["command"]
    assert launched["plan"].gpu and not launched["plan"].network
    assert "DataLoader workers seeded" in result.output                         # determinism gaps listed
    (run_dir / "metrics" / "loss").write_text("1 2.0 0\n2 1.0 1\n3 nan 2\n")
    (run_dir / "STOPPED").write_text("loss = nan at step 2: the run diverged (NaN / inf)\n")
    monkeypatch.setattr(services.shells, "background", lambda conversation: {}, raising=False)
    status = asyncio.run(MlTrainTool().run({"action": "status", "name": "toy"}, context))
    assert status.ok and "the run diverged" in status.output and '"non_finite": 1' in status.output


def test_hub_download_needs_consent_and_never_fetches_pickles(services, monkeypatch):
    from engine.domains.science.mlresearch import tools as mlresearch_tools
    from engine.domains.science.mlresearch.tools import HF_DOWNLOAD, MlHubTool

    contacted = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None):
            contacted.append(url)
            return SimpleNamespace(status_code=200, json=lambda: {
                "cardData": {"license": "apache-2.0"}, "siblings": [{"rfilename": "model.safetensors", "size": 10}],
                "sha": "abc"})

    monkeypatch.setattr(mlresearch_tools.hub, "_client", FakeClient)
    tool = MlHubTool()
    context, events = _context(services, interactive=False)
    assert tool.always_confirm({"action": "download"}, context) and not tool.always_confirm({"action": "info"},
                                                                                              context)
    pickles = asyncio.run(tool.run({"action": "download", "repo": "org/model", "files": ["pytorch_model.bin"]},
                                   context))
    assert not pickles.ok and "pickle" in pickles.output and not contacted
    refused = asyncio.run(tool.run({"action": "download", "repo": "org/model", "files": ["model.safetensors"]},
                                   context))
    assert not refused.ok and "has not allowed it yet" in refused.output and not contacted
    info = asyncio.run(tool.run({"action": "info", "repo": "org/model"}, context))
    assert info.ok and contacted == ["https://huggingface.co/api/models/org/model"]
    assert '"class": "permissive"' in info.output
    assert any(e.type == "status" and "Hugging Face" in json.dumps(e.data) for e in events)
    services.online_consents.grant(None, context.conversation_id, HF_DOWNLOAD, "chat")
    bad = asyncio.run(tool.run({"action": "download", "repo": "org/model", "files": ["missing.safetensors"]},
                               context))
    assert not bad.ok and "not in org/model" in bad.output and len(contacted) == 2


# --------------------------------------------------------------------------- #
# Tools compute
# --------------------------------------------------------------------------- #

def test_inspect_registry_and_profile_tools(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.mlresearch import registry
    from engine.domains.science.mlresearch.tools import MlInspectTool, MlProfileTool, MlRunsTool

    header = json.dumps({"w": {"dtype": "F16", "shape": [8, 8], "data_offsets": [0, 128]}}).encode()
    (tmp_path / "m.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + bytes(128))
    context, _ = _context(services, project_root=tmp_path)
    inspected = asyncio.run(MlInspectTool().run({"operation": "file", "path": str(tmp_path / "m.safetensors")},
                                                context))
    assert inspected.ok and '"params": 64' in inspected.output
    store = registry.store_of(tmp_path)
    for seed, (a, b) in enumerate(zip([0.81, 0.83, 0.82, 0.84], [0.80, 0.80, 0.81, 0.82])):
        registry.log_run(store, "exp", f"a{seed}", {"method": "new"}, {"acc": a}, seed)
        registry.log_run(store, "exp", f"b{seed}", {"method": "old"}, {"acc": b}, seed)
    compared = asyncio.run(MlRunsTool().run({"operation": "compare", "args": {"metric": "acc",
                                                                               "baseline": "method=old"}}, context))
    assert compared.ok and '"paired_by_seed": true' in compared.output and "method=new" in compared.output

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset({"torch"}))
    asked = []

    async def helper(context, operation, args, **kwargs):
        asked.append((operation, args, kwargs))
        return {"ok": True, "result": {"bottleneck": "data loading", "shares": {"data_loading_cpu_percent": 61.0}},
                "files": []}

    monkeypatch.setattr("engine.domains.science.mlresearch.run_helper", helper)
    (tmp_path / "train.py").write_text("print(1)\n")
    profiled = asyncio.run(MlProfileTool().run({"script": str(tmp_path / "train.py")}, context))
    assert profiled.ok and "data loading" in profiled.output and asked[0][0] == "profile"
    assert asked[0][2]["gpu"] and asked[0][2]["cwd"] == tmp_path


def test_default_seeds_says_how_many_runs_are_missing(services):
    import asyncio

    from engine.domains.science.mlresearch.tools.stats import MlStatsTool

    services.settings.mlresearch.default_seeds = 5
    context, _ = _context(services)
    arguments = {"operation": "seeds", "args": {"values": [0.8, 0.81, 0.79]}}
    result = asyncio.run(MlStatsTool().run(arguments, context))
    assert result.ok and '"seeds_to_run": 2' in result.output.replace("\n", " ") or "seeds_to_run" in result.output
    arguments["args"]["values"] = [0.8, 0.81, 0.79, 0.82, 0.78]
    assert "seeds_to_run" not in asyncio.run(MlStatsTool().run(arguments, context)).output
