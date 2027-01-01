"""
UNS-7 / I213 E1, scripts/training/lora_imatrix.py + lora_calibration.py + lora_imatrix_run.py: the importance-matrix
GGUF of the merged route, planned and checked without any heavy run. The types come from a RECORDED
`llama-quantize --help` (b12359); the calibration text is the run's train.jsonl (capped) or a local file, never a
download; the cache key reuses a matrix; the refusals name what is missing; the supervised pass is driven by a fake
process and a lease file. No llama.cpp binary, merge, conversion or GPU is ever run.
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("training")
imatrix = importlib.import_module("lora_imatrix")
calibration = importlib.import_module("lora_calibration")
runner = importlib.import_module("lora_imatrix_run")
export = importlib.import_module("lora_export")
ollama = importlib.import_module("lora_ollama")

# Recorded from llama.cpp b12359 `llama-quantize --help` ("allowed quantization types", shortened)
QUANTIZE_HELP = """usage: llama-quantize [--help] [--allow-requantize] [--imatrix] model-f32.gguf [model-quant.gguf] type [nthreads]
  --imatrix file_name
                                      use data in file_name as importance matrix for quant optimizations
 allowed quantization types
   2  or  Q4_0    :  4.34G, +0.4685 ppl @ Llama-3-8B
  19  or  IQ2_XXS :  2.06 bpw quantization
  23  or  IQ3_XXS :  3.06 bpw quantization
  27  or  IQ3_M   :  3.66 bpw quantization mix
  12  or  Q3_K    : alias for Q3_K_M
  12  or  Q3_K_M  :  3.74G, +0.6569 ppl @ Llama-3-8B
  25  or  IQ4_NL  :  4.50 bpw non-linear quantization
  30  or  IQ4_XS  :  4.25 bpw non-linear quantization
  15  or  Q4_K    : alias for Q4_K_M
  14  or  Q4_K_S  :  4.37G, +0.2689 ppl @ Llama-3-8B
  15  or  Q4_K_M  :  4.58G, +0.1754 ppl @ Llama-3-8B
  16  or  Q5_K_S  :  5.21G, +0.1049 ppl @ Llama-3-8B
  17  or  Q5_K_M  :  5.33G, +0.0569 ppl @ Llama-3-8B
  18  or  Q6_K    :  6.14G, +0.0217 ppl @ Llama-3-8B
   7  or  Q8_0    :  7.96G, +0.0026 ppl @ Llama-3-8B
   1  or  F16     : 14.00G, +0.0020 ppl @ Mistral-7B
"""


class Done:
    def __init__(self, stdout: str):
        self.stdout, self.stderr = stdout, ""


def test_the_types_are_read_from_the_installed_help_once(tmp_path):
    binary = tmp_path / "llama-quantize"
    binary.write_text("")
    calls = []

    def run(command, **_):
        calls.append(command)
        return Done(QUANTIZE_HELP)

    assert "Q3_K" not in imatrix.parse_types(QUANTIZE_HELP) and "IQ2_XXS" in imatrix.parse_types(QUANTIZE_HELP)
    listed = imatrix.installed_types(binary, run)
    assert listed == ("Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "Q3_K_M", "Q4_K_S", "Q5_K_S", "IQ3_XXS", "IQ3_M",
                      "IQ4_XS", "IQ4_NL")
    assert imatrix.installed_types(binary, run) == listed and calls == [[str(binary), "--help"]]
    assert imatrix.installed_types(None) == ()
    assert {"Q4_K_M", "Q5_K_M", "Q6_K", "IQ4_XS"} <= set(imatrix.IMATRIX_TYPES) and "Q8_0" not in imatrix.IMATRIX_TYPES


def test_offload_follows_the_vram_left_never_one_gpu():
    assert imatrix.offload_layers(0, 14000, 28) == 0                   # nothing usable: the CPU
    assert imatrix.offload_layers(20000, 14000, 28) == 999             # it all fits
    assert imatrix.offload_layers(7000, 14000, 28) == 14               # half the layers
    assert imatrix.offload_layers(3000, 14000, 0) == 0                 # layers unknown: the CPU
    assert imatrix.default_threads() >= 1


def train_rows(folder, count=50, size=300):
    folder.mkdir(parents=True, exist_ok=True)
    rows = [{"messages": [{"role": "user", "content": f"q{i} " + "x" * size},
                          {"role": "assistant", "content": "", "tool_calls": [
                              {"function": {"name": "read_file", "arguments": {"path": f"f{i}.py"}}}]}]}
            for i in range(count)]
    (folder / "train.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    return folder / "train.jsonl"


def test_the_calibration_is_the_training_data_as_plain_text_capped(tmp_path):
    made = calibration.from_training(train_rows(tmp_path / "data"), tmp_path / "cache", max_bytes=2000)
    assert not made.refusal and 0 < made.bytes <= 2000 and made.rows < 50
    assert made.text.startswith("user: q0 ") and '"name": "read_file"' in made.text and "assistant:" in made.text
    again = calibration.from_training(tmp_path / "data" / "train.jsonl", tmp_path / "cache", max_bytes=2000)
    assert again.sha256 == made.sha256 and made.path.endswith(f"calibration-{made.sha256[:16]}.txt")
    calibration.write_text(made)
    assert (tmp_path / "cache").glob("calibration-*.txt") and made.public()["tokens_estimate"] == made.bytes // 4
    assert "missing" in calibration.from_training(tmp_path / "none.jsonl", tmp_path).refusal
    assert "does not exist" in calibration.from_file(tmp_path / "none.txt").refusal
    own = tmp_path / "own.txt"
    own.write_text("calibration words " * 100)
    assert calibration.from_file(own).sha256 and calibration.from_file(own).source == "file"


def merged_run(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 28}))
    with (base / "model.safetensors").open("wb") as handle:
        handle.truncate(1000 * 1024 * 1024)
    run = tmp_path / "run-1"
    adapter = run / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(base)}))
    (adapter / "adapter_model.safetensors").write_bytes(b"0" * 4096)
    data = train_rows(tmp_path / "data").parent
    (run / "plan.json").write_text(json.dumps({"data_dir": str(data), "base_model": str(base)}))
    root = tmp_path / "llama"
    root.mkdir()
    for name in ("convert_hf_to_gguf.py", "llama-quantize", "llama-imatrix"):
        (root / name).write_text("")
    imatrix._types_cache[(str(root / "llama-quantize"), (root / "llama-quantize").stat().st_mtime_ns)] = \
        tuple(name for name in imatrix.OFFERED if name in imatrix.parse_types(QUANTIZE_HELP))   # the recorded --help
    llama = ollama.LlamaCpp(root=root, convert_hf=root / "convert_hf_to_gguf.py", quantize=root / "llama-quantize")
    return run, base, llama, root


def test_the_merged_route_plans_the_importance_matrix(tmp_path):
    run, base, llama, root = merged_run(tmp_path)
    plan = export.plan_export(run / "adapter", "merged", "", "", "IQ4_XS", "/py", None, llama, imatrix=True,
                              offload={"ngl": 14, "threads": 6, "lease": True})
    assert not plan.refusal, plan.refusal
    assert plan.steps == ["merge the adapter into a 16-bit copy of the base (CPU)", "convert the merged model to GGUF f16",
                          "compute the importance matrix (llama-imatrix, waits for the GPU lease)",
                          "quantize to IQ4_XS with the importance matrix", "ollama create"]
    folder, key = run / "export", plan.imatrix["key"]
    matrix = run / "export" / "imatrix" / f"imatrix-{key}.gguf"
    step = plan.commands[2]
    assert step[1].endswith("lora_imatrix_run.py") and step[step.index("--") + 1] == str(root / "llama-imatrix")
    assert step[step.index("--lease") + 1] == str(folder / "lease.json")
    assert step[step.index("-ngl") + 1] == "14" and step[step.index("-t") + 1] == "6" and "--no-ppl" in step
    assert step[step.index("-o") + 1] == str(matrix.with_name(matrix.stem + ".partial.gguf"))
    assert step[step.index("-m") + 1] == str(folder / "model-f16.gguf")
    assert plan.commands[3] == [str(root / "llama-quantize"), "--imatrix", str(matrix), str(folder / "model-f16.gguf"),
                                str(folder / "model-IQ4_XS-imatrix.gguf"), "IQ4_XS"]
    assert plan.modelfile == "FROM ./model-IQ4_XS-imatrix.gguf\n" and plan.outputs["imatrix"] == str(matrix)
    assert plan.imatrix["calibration"]["source"] == "training data" and plan.imatrix["seconds_estimate"] > 0
    plain = export.plan_export(run / "adapter", "merged", "", "", "IQ4_XS", "/py", None, llama)
    assert plan.disk_mb > plain.disk_mb and "imatrix" not in plain.to_dict()
    export.write_plan(plan)                                         # the calibration text written once
    assert list((run / "export" / "imatrix").glob("calibration-*.txt"))


def test_a_second_export_reuses_the_cached_matrix(tmp_path):
    run, base, llama, _ = merged_run(tmp_path)
    first = export.plan_export(run / "adapter", "merged", "", "", "Q4_K_M", "/py", None, llama, imatrix=True)
    matrix = run / "export" / "imatrix" / f"imatrix-{first.imatrix['key']}.gguf"
    matrix.parent.mkdir(parents=True, exist_ok=True)
    matrix.write_bytes(b"GGUF")
    again = export.plan_export(run / "adapter", "merged", "", "", "Q4_K_M", "/py", None, llama, imatrix=True)
    assert again.imatrix["reused"] and len(again.commands) == len(first.commands) - 1
    assert "--lease" not in first.commands[2]                          # the command line keeps no lease
    (run / "adapter" / "adapter_model.safetensors").write_bytes(b"1" * 8192)   # another adapter: another matrix
    assert export.plan_export(run / "adapter", "merged", "", "", "Q4_K_M", "/py", None, llama,
                              imatrix=True).imatrix["key"] != first.imatrix["key"]


def test_the_refusals_say_what_is_missing(tmp_path, monkeypatch):
    run, base, llama, root = merged_run(tmp_path)
    plan = lambda route="merged", q="Q4_K_M", found=llama, **extra: export.plan_export(   # noqa: E731
        run / "adapter", route, "q:1b", "", q, "/py", None, found, imatrix=True, **extra).refusal
    assert "merged route only" in plan("adapter")
    assert "does not use an importance matrix" in plan(q="Q8_0") and "choose a quantisation" in plan(q="")
    assert "convert_hf_to_gguf.py" in plan(found=ollama.LlamaCpp(quantize=root / "llama-quantize"))
    assert "calibration file" in plan(calibration=str(tmp_path / "none.txt"))
    (run / "plan.json").write_text("{}")
    assert "names no training data folder" in plan()
    (root / "llama-imatrix").unlink()
    monkeypatch.setattr(imatrix.shutil, "which", lambda name: None)
    assert "llama-imatrix was not found" in plan() and "nothing is installed" in plan()
    listed = export.plan_export(run / "adapter", "merged", "", "", "IQ2_XXS", "/py", None, llama).refusal
    assert "quantize IQ2_XXS: one of" in listed
    llama.quantize = tmp_path / "other-quantize"
    (tmp_path / "other-quantize").write_text("")
    imatrix._types_cache[(str(llama.quantize), llama.quantize.stat().st_mtime_ns)] = ("Q4_K_M", "Q8_0")
    narrow = export.plan_export(run / "adapter", "merged", "", "", "IQ4_XS", "/py", None, llama).refusal
    assert "the installed llama-quantize offers Q4_K_M, Q8_0" in narrow


def test_the_command_line_threads_every_choice(tmp_path, monkeypatch):
    train_lora = importlib.import_module("train_lora")
    run, base, llama, _ = merged_run(tmp_path)
    monkeypatch.setattr(export, "find_llamacpp", lambda binary="": llama)
    seen = []
    monkeypatch.setattr(train_lora, "export_ollama", lambda *args, **kwargs: seen.append(kwargs) or 0)
    assert train_lora.main(["--export-ollama", str(run / "adapter"), "--route", "merged", "--quantize", "IQ4_XS",
                            "--checkpoint", "best", "--imatrix", "--imatrix-ngl", "9", "--threads", "3",
                            "--calibration", "/c.txt", "--gpu-lease", "--python", "/py"]) == 0
    assert seen[0]["checkpoint"] == "best" and seen[0]["imatrix"] and seen[0]["calibration"] == "/c.txt"
    assert seen[0]["offload"] == {"ngl": 9, "threads": 3, "lease": True} and seen[0]["quantize"] == "IQ4_XS"


def test_a_run_goes_through_the_commands_in_order(tmp_path):
    run, base, llama, _ = merged_run(tmp_path)
    plan = export.plan_export(run / "adapter", "merged", "", "", "Q5_K_M", "/py", None, llama, imatrix=True)
    export.write_plan(plan)
    ran = []
    assert export.run_export(plan, lambda command: ran.append(command) or 0) == 0
    assert ran == plan.commands and json.loads((run / "export" / "export.json").read_text())["status"] == "finished"


# --------------------------------------------------------------------------- #
# The supervised pass (lora_imatrix_run.py)
# --------------------------------------------------------------------------- #

class FakeProcess:
    def __init__(self, polls: int, code: int, partial=None):
        self.left, self.code, self.partial, self.returncode, self.stopped = polls, code, partial, None, False

    def poll(self):
        if self.stopped:
            return self.returncode
        self.left -= 1
        if self.left <= 0:
            self.returncode = self.code
            if self.code == 0 and self.partial is not None:
                self.partial.write_bytes(b"GGUF")
        return self.returncode

    def terminate(self):
        self.stopped, self.returncode = True, -15

    def wait(self, timeout=None):
        return self.returncode


def test_the_pass_waits_yields_and_renames_only_a_finished_matrix(tmp_path):
    state, lease = tmp_path / "gpu.json", tmp_path / "lease.json"
    partial, output = tmp_path / "m.partial.gguf", tmp_path / "m.gguf"
    lease.write_text(json.dumps({"state": "pause", "reason": "waiting for the owner to be away"}))
    started, script = [], iter(["pause", "run", "run", "pause", "run", "run", "run", "run", "run", "run"])
    states = []

    def sleep(_):
        states.append(json.loads(state.read_text()))
        lease.write_text(json.dumps({"state": next(script)}))

    def start(argv):
        started.append(argv)
        return FakeProcess(polls=10 if len(started) == 1 else 2, code=0, partial=partial)

    assert runner.supervise(["llama-imatrix", "-o", str(partial)], state, lease, partial, output, start, sleep) == 0
    assert len(started) == 2                                           # stopped by a pause, started again
    assert states[0]["holds_gpu"] is False and "away" in states[0]["reason"]
    assert output.read_bytes() == b"GGUF" and not partial.exists()
    final = json.loads(state.read_text())
    assert final["status"] == "finished" and final["restarts"] == 1 and final["holds_gpu"] is False


def test_a_failed_pass_leaves_no_matrix_and_no_lease_means_go(tmp_path):
    state, partial, output = tmp_path / "gpu.json", tmp_path / "m.partial.gguf", tmp_path / "m.gguf"
    code = runner.supervise(["x"], state, None, partial, output, lambda argv: FakeProcess(1, 3), lambda _: None)
    assert code == 3 and not output.exists()
    assert json.loads(state.read_text())["status"] == "failed"
    assert runner.main(["--state", str(state)]) == 2                    # no command after --
