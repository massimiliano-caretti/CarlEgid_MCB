"""
UNS-27: Hugging Face folders of the models folder (engine/llm/loaders) with fake folders and fake conversion tools:

  - a folder is read from its files only: exact parameters and dtype from the safetensors headers, chat or why not,
    MLX-quantised, already converted; the scan is cached per folder change; pickles are never read;
  - the model list is unchanged while model_folders.scan is off; on, the chat folders appear as "convertible" (never a
    chat model), and disappear once converted;
  - the plan states the commands, the output beside the source (never inside it), the sizes, the disk, the time and
    what is missing; its token binds the consent;
  - a run (fake converter and quantizer) writes .partial files renamed only at the end, at low priority and offline,
    records its speed, and a stopped run sends its partial file to the Trash (never deleted).
"""

from __future__ import annotations

import asyncio
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.llm.catalogue.model_registry import ModelRegistry, runs_locally
from engine.llm.loaders import hf_folder, plan as plans
from engine.llm.loaders.folders import CONVERTIBLE_SOURCE, ModelFolders
from engine.llm.loaders.jobs import DONE, FAILED, STOPPED, ConversionJobs, low_priority_command
from engine.llm.loaders.tools import ConversionTools, converter_architectures, find_python


def safetensors(path: Path, tensors: dict[str, tuple[str, list[int]]]) -> None:
    header = {name: {"dtype": dtype, "shape": shape, "data_offsets": [0, 0]} for name, (dtype, shape) in tensors.items()}
    header["__metadata__"] = {"format": "pt"}
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0" * 64)


def hf_model(root: Path, name="Tiny-Llama", architecture="LlamaForCausalLM", tokenizer=True, extra=None) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"architectures": [architecture], "model_type": "llama",
                                                    "max_position_embeddings": 4096, **(extra or {})}))
    safetensors(folder / "model-00001-of-00002.safetensors", {"a": ("BF16", [1000, 1000]), "b": ("BF16", [1000])})
    safetensors(folder / "model-00002-of-00002.safetensors", {"c": ("F32", [10, 10])})
    if tokenizer:
        (folder / "tokenizer.json").write_text("{}")
        (folder / "tokenizer_config.json").write_text(json.dumps({"chat_template": "{{ x }}"}))
    return folder


def test_a_folder_is_read_from_its_files(tmp_path):
    found = hf_folder.inspect(hf_model(tmp_path))
    assert found.chat and found.kind == "text" and found.parameter_count == 1_001_100 and found.dtype == "BF16"
    assert found.files == 2 and found.tokenizer and found.chat_template and not found.converted
    audio = hf_folder.inspect(hf_model(tmp_path, "Voice", "Qwen3TTSForConditionalGeneration"))
    assert not audio.chat and audio.problem.key == "Not a chat model ({architecture})"
    vision = hf_folder.inspect(hf_model(tmp_path, "Vlm", "Gemma3ForConditionalGeneration", extra={"text_config": {}}))
    assert vision.kind == "vision" and vision.chat
    mlx = hf_folder.inspect(hf_model(tmp_path, "Mlx", extra={"quantization": {"bits": 4, "group_size": 64}}))
    assert mlx.mlx_quantized
    bare = hf_model(tmp_path, "NoTok", tokenizer=False)
    assert hf_folder.inspect(bare).problem.key == "No tokenizer file"
    pickled = tmp_path / "Pickle"
    pickled.mkdir()
    (pickled / "config.json").write_text("{}")
    (pickled / "pytorch_model.bin").write_bytes(b"not read")
    assert hf_folder.inspect(pickled) is None                          # no safetensors: not a folder of ours
    broken = hf_model(tmp_path, "Broken")
    (broken / "model-00002-of-00002.safetensors").write_bytes(b"\xff" * 16)
    assert "not a readable safetensors file" in hf_folder.inspect(broken).problem


def test_the_scan_is_cached_and_the_model_list_unchanged_while_off(tmp_path):
    hf_model(tmp_path)
    (tmp_path / "Q-GGUF").mkdir()
    folders = ModelFolders(tmp_path)
    calls = []
    real = hf_folder.inspect

    def counted(folder):
        calls.append(folder.name)
        return real(folder)

    import engine.llm.loaders.folders as module
    module.inspect, saved = counted, module.inspect
    try:
        assert [f.name for f in folders.scan()] == ["Tiny-Llama"]
        folders.scan()
    finally:
        module.inspect = saved
    assert calls == ["Tiny-Llama"]                                     # once: nothing changed; -GGUF folders skipped
    assert folders.model_infos() == []                                 # model_folders.scan off: nothing listed

    class Client:
        async def list_models(self):
            return []

    registry = ModelRegistry(Client(), tmp_path)
    listed = ModelFolders(tmp_path, listed=True)
    registry.extra_sources.append(listed.model_infos)
    registry.refresh_hooks.append(listed.refresh)
    (entry,) = asyncio.run(registry.refresh())
    assert entry.name == "tiny-llama:hf" and entry.source == CONVERTIBLE_SOURCE and not runs_locally(entry)
    assert entry.parameter_size == "1M" and entry.size_bytes > 0 and registry.known_names() == set()
    out = tmp_path / "Tiny-Llama-GGUF"
    out.mkdir()
    (out / "Tiny-Llama-q8_0.gguf").write_bytes(b"GGUF")
    assert [info.name for info in asyncio.run(registry.refresh()) if info.source == CONVERTIBLE_SOURCE] == []


TOOLS = ConversionTools(converter="/llama/convert_hf_to_gguf.py", python="/env/bin/python",
                        quantize="/llama/llama-quantize", quantize_types=["Q4_K_M", "Q8_0"], ollama="/bin/ollama",
                        architectures=["LlamaForCausalLM"])


def test_the_plan_says_everything_before_anything_runs(tmp_path):
    source = hf_model(tmp_path)
    found = hf_folder.inspect(source)
    plan = plans.make_plan(found, TOOLS, plans.GGUF, "Q4_K_M", disk_free=10 * 1024 ** 3)
    out = tmp_path / "Tiny-Llama-GGUF"
    assert plan["output_dir"] == str(out) and not plan["problems"]
    assert plan["commands"] == [
        ["/env/bin/python", "/llama/convert_hf_to_gguf.py", str(source), "--outfile",
         f"{out / 'Tiny-Llama-f16.gguf'}.partial", "--outtype", "f16"],
        ["/llama/llama-quantize", str(out / "Tiny-Llama-f16.gguf"), f"{out / 'Tiny-Llama-Q4_K_M.gguf'}.partial", "Q4_K_M"]]
    assert plan["output_bytes"] == int(1_001_100 * 4.89 / 8) + 16 * 1024 ** 2
    assert plan["seconds"] > 0 and not plan["measured_speed"]
    assert [note.key for note in plan["notes"]] == ["The f16 GGUF ({size} GB) stays beside the {type} one"]
    assert all(not str(path).startswith(str(source) + "/") for path in plan["outputs"])   # never inside the source
    again = plans.make_plan(found, TOOLS, plans.GGUF, "Q4_K_M", disk_free=10 * 1024 ** 3)
    assert again["token"] == plan["token"] != plans.make_plan(found, TOOLS, plans.GGUF, "q8_0")["token"]
    full = plans.make_plan(found, TOOLS, plans.GGUF, "q8_0", disk_free=1024 ** 3)
    assert [p.key for p in full["problems"]] == ["Not enough free disk: about {needed} GB needed (+2 GB kept free), "
                                                 "{free} GB free"]
    bare = ConversionTools(ollama="/bin/ollama", architectures=None)
    keys = [p.key for p in plans.make_plan(found, bare, plans.GGUF, "Q4_K_M", disk_free=10 ** 12)["problems"]]
    assert keys[0].startswith("llama.cpp's convert_hf_to_gguf.py was not found") and "{type} needs llama-quantize, " \
        "which was not found" in keys
    ollama = plans.make_plan(found, bare, plans.OLLAMA, "q8_0", disk_free=10 ** 12)
    assert not ollama["problems"] and ollama["commands"][0][:3] == ["/bin/ollama", "create", "tiny-llama-q8_0:local"]
    assert ollama["commands"][0][-2:] == ["--quantize", "q8_0"]
    other = hf_folder.inspect(hf_model(tmp_path, "Odd", "OddForCausalLM"))
    assert [p.key for p in plans.make_plan(other, TOOLS, plans.GGUF, "q8_0", disk_free=10 ** 12)["problems"]] == [
        "This converter does not know the {architecture} architecture"]


def test_the_converter_and_its_python_are_found_by_looking(tmp_path):
    llama = tmp_path / "llama.cpp"
    (llama / "conversion").mkdir(parents=True)
    (llama / "gguf-py").mkdir()
    (llama / "convert_hf_to_gguf.py").write_text('@ModelBase.register("LlamaForCausalLM", "MistralForCausalLM")\n')
    (llama / "conversion" / "qwen.py").write_text("@ModelBase.register('Qwen3ForCausalLM')\nclass Q: ...\n")
    assert converter_architectures(str(llama / "convert_hf_to_gguf.py")) == [
        "LlamaForCausalLM", "MistralForCausalLM", "Qwen3ForCausalLM"]
    envs = tmp_path / "conda" / "envs"
    for name, modules in (("plain", ["numpy"]), ("ml", ["torch", "transformers", "numpy"]),
                          ("ml_sp", ["torch", "transformers", "numpy", "sentencepiece"])):
        site = envs / name / "lib" / "python3.12" / "site-packages"
        for module in modules:
            (site / module).mkdir(parents=True)
        (envs / name / "bin").mkdir(parents=True)
        (envs / name / "bin" / "python").write_text("")
    current = str(envs / "plain" / "bin" / "python")
    assert find_python(str(llama / "convert_hf_to_gguf.py"), current=current) == str(envs / "ml_sp" / "bin" / "python")
    assert find_python(None, current=current) is None                  # no gguf anywhere and no gguf-py beside it


def test_llama_quantize_is_found_beside_the_server_carlegid_runs(tmp_path):
    """llamacpp.binary "" + a release under ~/.local/opt (on no PATH): the search starts from the server in use."""
    from engine.llm.loaders.tools import find_tools

    release = tmp_path / "opt" / "llama-b1"
    release.mkdir(parents=True)
    (release / "llama-server").write_text("")
    (release / "llama-quantize").write_text("")
    seen = []

    def find_llamacpp(binary):
        seen.append(binary)
        root = Path(binary).parent if binary else None
        quantize = root / "llama-quantize" if root and (root / "llama-quantize").is_file() else None
        return SimpleNamespace(convert_hf=None, quantize=quantize)

    lora = SimpleNamespace(find_llamacpp=find_llamacpp, installed_types=lambda path: ["Q4_K_M", "Q8_0"])
    settings = SimpleNamespace(model_folders=SimpleNamespace(converter="", converter_python=""),
                               llamacpp=SimpleNamespace(binary=""))
    none = lambda name: None                                                            # noqa: E731
    assert find_tools(settings, lora, which=none).quantize is None                      # as before: not found
    found = find_tools(settings, lora, which=none, server_binary=str(release / "llama-server"))
    assert found.quantize == str(release / "llama-quantize") and found.quantize_types == ["Q4_K_M", "Q8_0"]
    assert plans.types_for(plans.GGUF, found) == ["f16", "bf16", "q8_0", "Q4_K_M"]      # Q8_0 = q8_0, once
    settings.llamacpp.binary = "/configured/llama-server"                               # the setting still wins
    find_tools(settings, lora, which=none, server_binary=str(release / "llama-server"))
    assert seen[-1] == "/configured/llama-server"


FAKE_TOOL = """
import os, sys, time
args = sys.argv[1:]
out = args[args.index("--outfile") + 1] if "--outfile" in args else args[1]
mode = os.environ.get("FAKE_MODE", "")
for percent in (10, 50, 90):
    sys.stdout.write(f"Writing: {percent}%|####| \\r"); sys.stdout.flush()
    time.sleep(0.01)
if mode == "slow":
    open(out, "wb").write(b"half"); time.sleep(30)
if mode == "fail":
    print("KeyError: unknown tensor"); sys.exit(3)
open(out, "wb").write(b"GGUF" + b"\\0" * 100)
"""


def _run_plan(tmp_path, kind="Q4_K_M", mode="", stop_after=None):
    import os

    tmp_path.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "fake_tool.py"
    script.write_text(FAKE_TOOL)
    found = hf_folder.inspect(hf_model(tmp_path))
    tools = ConversionTools(converter=str(script), python=sys.executable, quantize=str(script), quantize_types=[kind],
                            architectures=None)
    plan = plans.make_plan(found, tools, plans.GGUF, kind, disk_free=10 ** 12)
    plan["commands"] = [[sys.executable, str(script), *command[2:]] if index == 0 else [sys.executable, *command]
                        for index, command in enumerate(plan["commands"])]
    launched, trashed, done = [], [], []

    async def launcher(command):
        launched.append(command)
        return await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, env={**os.environ, "FAKE_MODE": mode})

    async def main():
        jobs = ConversionJobs(tmp_path / "data" / "speeds.json", launcher=launcher, trash=lambda p: trashed.append(p) or True,
                              on_done=lambda: done.append(True))
        job = jobs.start(plan)
        if stop_after is not None:
            await asyncio.sleep(stop_after)
            partial = Path(f"{plan['outputs'][0]}.partial")
            for _ in range(1500):                                   # the slow tool has begun its file (a loaded machine)
                if partial.exists():
                    break
                await asyncio.sleep(0.02)
            assert jobs.stop(job.id)
        for _ in range(1500):                                       # 30 s: a loaded machine starts Pythons slowly
            if job.state not in ("waiting", "running"):
                break
            await asyncio.sleep(0.02)
        return job, jobs

    job, jobs = asyncio.run(main())
    return job, jobs, plan, launched, trashed, done


def test_a_run_renames_its_outputs_only_when_complete(tmp_path, monkeypatch):
    import engine.llm.loaders.jobs as jobs_module

    # a frozen clock: the run lasts 0 s however loaded the machine is, so it is never kept as a speed measure
    monkeypatch.setattr(jobs_module, "time", SimpleNamespace(monotonic=lambda: 0.0, time=jobs_module.time.time))
    job, jobs, plan, launched, trashed, done = _run_plan(tmp_path)
    assert job.state == DONE and job.percent == 100 and done == [True] and not trashed
    assert job.outputs == plan["outputs"] and all(Path(p).read_bytes().startswith(b"GGUF") for p in plan["outputs"])
    assert not list((tmp_path / "Tiny-Llama-GGUF").glob("*.partial"))
    assert len(launched) == 2 and jobs.listed()[0]["state"] == DONE and "plan" not in jobs.listed()[0]
    assert not (tmp_path / "data" / "speeds.json").exists()          # too short to be a measure
    jobs._record_speed(job, 10.0)
    assert "gguf" in json.loads((tmp_path / "data" / "speeds.json").read_text())
    assert sorted(p.name for p in (tmp_path / "Tiny-Llama").iterdir()) == [
        "config.json", "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors", "tokenizer.json",
        "tokenizer_config.json"]                                       # the source is never written


def test_a_two_step_run_learns_the_converter_and_quantize_speeds_apart(tmp_path, monkeypatch):
    import engine.llm.loaders.jobs as jobs_module

    monkeypatch.setattr(jobs_module, "time", SimpleNamespace(monotonic=lambda: 0.0, time=jobs_module.time.time))
    job, jobs, plan, *_ = _run_plan(tmp_path)                       # Q4_K_M: f16 by the converter, then quantize
    mb = 1024 ** 2                                                  # sizes of a real 1.7B: 4 GB in, 4 GB f16, 1.2 GB out
    sizes = dict(zip(job.outputs, (4000 * mb, 1200 * mb)))
    monkeypatch.setattr(jobs_module.os.path, "getsize", lambda path: sizes[path])
    plan["source_bytes"] = 4000 * mb
    jobs._record_speed(job, 30.0, [20.0, 10.0])
    speeds = json.loads((tmp_path / "data" / "speeds.json").read_text())
    assert speeds == {"gguf": 400.0, "quantize": 520.0}
    assert plans.read_speeds(tmp_path / "data" / "speeds.json") == speeds   # what the next plan's estimate reads
    jobs._record_speed(job, 30.0, [20.0, 0.5])                      # a step too short to measure is not kept
    assert json.loads((tmp_path / "data" / "speeds.json").read_text())["quantize"] == speeds["quantize"]


def test_a_failed_or_stopped_run_keeps_nothing_half_made(tmp_path):
    failed, *_ = _run_plan(tmp_path / "a", kind="q8_0", mode="fail")
    assert failed.state == FAILED and "ended with code 3" in failed.error and "unknown tensor" in failed.error
    stopped, _, plan, _, trashed, _ = _run_plan(tmp_path / "b", kind="q8_0", mode="slow", stop_after=0.6)
    assert stopped.state == STOPPED and [str(p) for p in trashed] == [f"{plan['outputs'][0]}.partial"]
    assert not Path(plan["outputs"][0]).exists()


def test_low_priority_wrappers():
    which = {"ionice": "/usr/bin/ionice", "nice": "/usr/bin/nice"}.get
    assert low_priority_command(["x"], platform="linux", which=which) == ["ionice", "-c", "3", "nice", "-n", "19", "x"]
    assert low_priority_command(["x"], platform="darwin", which=which) == ["nice", "-n", "19", "x"]
    assert low_priority_command(["x"], platform="win32", which=which) == ["x"]      # IDLE_PRIORITY_CLASS instead


def test_settings_defaults_are_off():
    from engine.core.settings import ModelFoldersSettings, RemoteModelsSettings

    folders, remote = ModelFoldersSettings(), RemoteModelsSettings()
    assert not folders.scan and not folders.mlx and folders.low_priority and folders.gguf_type == "q8_0"
    assert not remote.anthropic and not remote.openrouter
    assert SimpleNamespace is not None
