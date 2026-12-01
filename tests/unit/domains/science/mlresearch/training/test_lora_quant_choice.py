"""
I213 E1, scripts/training/lora_quant_choice.py + lora_export.py `quantize: auto`: the GGUF quantisation chosen by
measured perplexity, without any binary, merge or GPU. llama-perplexity's 'Final estimate' line is parsed, the
pre-registered rule picks the smallest file within the margin of f16 (else the lowest perplexity), a fake runner
plays llama-quantize / llama-perplexity (the chosen file becomes model-auto.gguf, the others are removed unless kept,
quant_choice.json records everything, -ngl 0 hides the CUDA devices); the export plan with auto measures before
`ollama create`, and a plan without auto is the same as before (no new field).
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.training.test_lora_imatrix import merged_run

add_script_folders("training")
choice = importlib.import_module("lora_quant_choice")
export = importlib.import_module("lora_export")

# The tail of a llama-perplexity run (b12359 prints its chunks, then this line)
OUTPUT = """perplexity: calculating perplexity over 40 chunks, n_ctx=512, batch_size=2048, n_seq=4
[1]9.8812,[2]11.2042,[3]10.9921,[4]11.0410,
Final estimate: PPL = 11.0418 +/- 0.24512
"""


def test_the_final_estimate_is_parsed():
    assert choice.parse_perplexity(OUTPUT) == (11.0418, 0.24512)
    assert choice.parse_perplexity("Final estimate: PPL = 7.5") == (7.5, None)
    assert choice.parse_perplexity("[1]9.88,[2]11.2") == (None, None)
    assert choice.parse_perplexity("") == (None, None)


def test_candidates_are_the_installed_ones_smallest_first():
    listed = ("Q8_0", "Q4_K_M", "Q6_K", "IQ4_XS")
    assert choice.candidate_types(listed) == ["Q4_K_M", "Q6_K", "Q8_0"]               # Q5_K_M not installed
    assert choice.candidate_types(listed, ["q8_0", "IQ4_XS", "Q2_K", "Q8_0"]) == ["IQ4_XS", "Q8_0"]
    assert choice.candidate_types(()) == []


def rows(*items):
    return [{"type": kind, "ppl": ppl, "bytes": size} for kind, ppl, size in items]


def test_the_rule_smallest_within_the_margin_else_the_lowest():
    measured = rows(("Q4_K_M", 10.5, 100), ("Q5_K_M", 10.15, 120), ("Q6_K", 10.05, 140), ("Q8_0", 10.01, 180))
    picked = choice.choose(measured, 10.0)
    assert picked["type"] == "Q5_K_M" and picked["within_margin"] and picked["limit_ppl"] == 10.2
    assert choice.choose(measured, 10.0, margin=0.06)["type"] == "Q4_K_M"
    assert choice.choose(measured, 10.0, margin=0.0)["type"] is not None
    none = choice.choose(rows(("Q4_K_M", 12.0, 100), ("Q8_0", 11.0, 180)), 10.0)
    assert none["type"] == "Q8_0" and not none["within_margin"] and "lowest" in none["why"]
    assert choice.choose(rows(("Q4_K_M", None, 100)), 10.0)["type"] is None
    assert choice.choose(measured, None)["type"] is None


class Fake:
    """llama-quantize writes the output file (its size by type); llama-perplexity answers from a table."""

    def __init__(self, table, fail=()):
        self.table, self.fail, self.calls = table, set(fail), []

    def __call__(self, command, env):
        self.calls.append((command, env))
        name = Path(command[0]).name
        if name == "llama-quantize":
            kind = command[-1]
            if kind in self.fail:
                return 1, "error: cannot quantize"
            Path(command[-2]).write_bytes(b"0" * {"Q4_K_M": 30, "Q5_K_M": 36, "Q6_K": 41, "Q8_0": 53}[kind])
            return 0, ""
        model = Path(command[command.index("-m") + 1]).name
        kind = "F16" if model.endswith("f16.gguf") else model[len(choice.CANDIDATE_PREFIX):].split("-")[0].split(".")[0]
        if kind in self.fail:
            return 1, "out of memory"
        return 0, f"Final estimate: PPL = {self.table[kind]} +/- 0.1\n"


def setup(tmp_path):
    f16 = tmp_path / "export" / "model-f16.gguf"
    f16.parent.mkdir()
    f16.write_bytes(b"0" * 100)
    text = tmp_path / "held.txt"
    text.write_text("held out " * 100)
    return f16, text


def quiet(*args, **kwargs):
    return None


def test_measure_quantizes_measures_and_keeps_the_chosen_file(tmp_path):
    f16, text = setup(tmp_path)
    fake = Fake({"F16": 10.0, "Q4_K_M": 10.6, "Q5_K_M": 10.15, "Q6_K": 10.05, "Q8_0": 10.01})
    result = choice.measure(f16, text, Path("/b/llama-quantize"), Path("/b/llama-perplexity"),
                            ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"], threads=3, runner=fake, log=quiet)
    assert result["choice"]["type"] == "Q5_K_M" and result["f16_ppl"] == 10.0
    folder = f16.parent
    assert (folder / choice.CHOSEN_NAME).read_bytes() == b"0" * 36
    assert sorted(p.name for p in folder.iterdir()) == ["model-auto.gguf", "model-f16.gguf", "quant_choice.json"]
    written = json.loads((folder / choice.CHOICE_FILE).read_text())
    assert written["choice"] == result["choice"] and [r["type"] for r in written["rows"]] == result["types"]
    assert all(r.get("removed") for r in written["rows"] if r["type"] != "Q5_K_M")
    assert written["rows"][0]["ppl_vs_f16"] == 0.06 and written["rule"] == choice.RULE
    ppl = [c for c, _ in fake.calls if Path(c[0]).name == "llama-perplexity"]
    assert len(ppl) == 5 and all(c[c.index("-t") + 1] == "3" and c[c.index("-ngl") + 1] == "0" for c in ppl)
    assert all(env.get("CUDA_VISIBLE_DEVICES") == "" for _, env in fake.calls)       # the CPU only at -ngl 0


def test_candidates_can_be_kept_and_failures_are_recorded(tmp_path):
    f16, text = setup(tmp_path)
    fake = Fake({"F16": 10.0, "Q6_K": 10.1, "Q8_0": 10.01}, fail={"Q4_K_M"})
    result = choice.measure(f16, text, Path("/b/llama-quantize"), Path("/b/llama-perplexity"),
                            ["Q4_K_M", "Q6_K", "Q8_0"], imatrix=Path("/m.gguf"), ngl=99, keep_candidates=True,
                            runner=fake, log=quiet)
    assert result["choice"]["type"] == "Q6_K" and "llama-quantize failed" in result["rows"][0]["error"]
    assert (f16.parent / "model-candidate-Q8_0.gguf").is_file() and (f16.parent / "model-auto.gguf").is_file()
    quantized = [c for c, _ in fake.calls if Path(c[0]).name == "llama-quantize"]
    assert quantized[1][1:3] == ["--imatrix", "/m.gguf"] and "--imatrix" not in quantized[2]    # not for Q8_0
    assert all("CUDA_VISIBLE_DEVICES" not in env or env["CUDA_VISIBLE_DEVICES"] != "" for _, env in fake.calls)


def test_an_earlier_fixed_type_export_file_is_never_removed(tmp_path):
    f16, text = setup(tmp_path)
    earlier = f16.parent / "model-Q4_K_M.gguf"                     # a --quantize Q4_K_M export of before
    earlier.write_bytes(b"earlier")
    fake = Fake({"F16": 10.0, "Q4_K_M": 10.6, "Q8_0": 10.01})
    result = choice.measure(f16, text, Path("/b/llama-quantize"), Path("/b/llama-perplexity"), ["Q4_K_M", "Q8_0"],
                            runner=fake, log=quiet)
    assert result["choice"]["type"] == "Q8_0" and earlier.read_bytes() == b"earlier"
    assert not (f16.parent / "model-candidate-Q4_K_M.gguf").exists()


def test_no_f16_perplexity_means_no_choice(tmp_path):
    f16, text = setup(tmp_path)
    result = choice.measure(f16, text, Path("/b/llama-quantize"), Path("/b/llama-perplexity"), ["Q8_0"],
                            runner=Fake({}, fail={"F16"}), log=quiet)
    assert result["choice"]["type"] is None and "f16" in result["choice"]["why"]
    assert not (f16.parent / "model-auto.gguf").exists() and (f16.parent / choice.CHOICE_FILE).is_file()


def auto_run(tmp_path):
    run, base, llama, root = merged_run(tmp_path)
    (root / "llama-perplexity").write_text("")
    data = Path(json.loads((run / "plan.json").read_text())["data_dir"])
    (data / "validation.jsonl").write_text("\n".join(json.dumps(
        {"messages": [{"role": "user", "content": f"v{i}"}, {"role": "assistant", "content": "answer " * 40}]})
        for i in range(20)) + "\n")
    return run, llama, root


def test_the_export_plan_measures_before_ollama_create(tmp_path):
    run, llama, root = auto_run(tmp_path)
    plan = export.plan_export(run / "adapter", "merged", "", "", "auto", "/py", None, llama)
    assert not plan.refusal, plan.refusal
    folder = run / "export"
    assert plan.modelfile == "FROM ./model-auto.gguf\n" and plan.outputs["gguf"] == str(folder / "model-auto.gguf")
    step = plan.commands[2]
    assert step[1] == str(export.CHOOSER) and step[step.index("--f16") + 1] == str(folder / "model-f16.gguf")
    assert step[step.index("--types") + 1] == "Q4_K_M,Q5_K_M,Q6_K,Q8_0" and step[step.index("--margin") + 1] == "0.02"
    assert plan.commands[3][:2] == ["ollama", "create"] and "--quantize" not in plan.commands[3]
    assert len(plan.commands) == len(plan.steps) == 4 and "perplexity" in plan.steps[2]
    public = plan.to_dict()["quant_choice"]
    assert public["types"] == ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"] and public["text"]["source"] == "training data"
    assert public["text"]["bytes"] <= choice.TEXT_BYTES and "2%" in public["rule"]
    assert any(note.startswith("quantize auto:") for note in plan.notes)
    plain = export.plan_export(run / "adapter", "merged", "", "", "Q4_K_M", "/py", None, llama)
    assert "quant_choice" not in plain.to_dict() and plain.modelfile == "FROM ./model-Q4_K_M.gguf\n"
    assert plan.disk_mb > plain.disk_mb                         # every candidate exists before the choice
    export.write_plan(plan)
    assert Path(public["text"]["path"]).is_file() and Path(public["text"]["path"]).parent == folder / "quant_choice"


def test_auto_with_an_importance_matrix_and_a_named_text(tmp_path):
    run, llama, root = auto_run(tmp_path)
    own = tmp_path / "held.txt"
    own.write_text("held out text " * 300)
    plan = export.plan_export(run / "adapter", "merged", "", "", "AUTO", "/py", None, llama, imatrix=True,
                              perplexity_text=str(own), quant_margin=0.05, quant_types=("Q8_0", "Q4_K_M"))
    assert not plan.refusal, plan.refusal
    step = plan.commands[3]
    assert plan.commands[2][1].endswith("lora_imatrix_run.py") and step[1] == str(export.CHOOSER)
    assert step[step.index("--imatrix") + 1] == plan.outputs["imatrix"] and step[step.index("--text") + 1] == str(own)
    assert plan.quant_choice["types"] == ["Q4_K_M", "Q8_0"] and plan.quant_choice["margin"] == 0.05
    assert plan.imatrix["type"] == "auto" and "5%" in plan.quant_choice["rule"]


def test_auto_refusals_say_what_is_missing(tmp_path):
    run, llama, root = auto_run(tmp_path)
    refusal = lambda route="merged", found=llama, **extra: export.plan_export(   # noqa: E731
        run / "adapter", route, "q:1b", "", "auto", "/py", None, found, **extra).refusal
    assert "merged route only" in refusal("adapter")
    assert "margin" in refusal(quant_margin=0.9)
    assert "does not exist" in refusal(perplexity_text=str(tmp_path / "none.txt"))
    assert "no candidate type" in refusal(quant_types=("IQ2_XXS",))
    short = tmp_path / "short.txt"
    short.write_text("too short " * 50)                             # ~125 tokens: llama-perplexity would fail
    assert "at least" in refusal(perplexity_text=str(short))
    (Path(json.loads((run / "plan.json").read_text())["data_dir"]) / "validation.jsonl").unlink()
    assert "held-out text" in refusal() and "missing" in refusal()
    (root / "llama-perplexity").unlink()
    assert "llama-perplexity" in refusal() and "nothing is installed" in refusal()


def test_the_command_line_passes_auto_only_when_asked(tmp_path, monkeypatch):
    train_lora = importlib.import_module("train_lora")
    run, llama, _ = auto_run(tmp_path)
    monkeypatch.setattr(export, "find_llamacpp", lambda binary="": llama)
    seen = []
    monkeypatch.setattr(train_lora, "export_ollama", lambda *args, **kwargs: seen.append(kwargs) or 0)
    assert train_lora.main(["--export-ollama", str(run / "adapter"), "--route", "merged", "--quantize", "auto",
                            "--perplexity-text", "/h.txt", "--quant-margin", "0.03", "--python", "/py"]) == 0
    assert seen[0]["quantize"] == "auto" and seen[0]["perplexity_text"] == "/h.txt" and seen[0]["quant_margin"] == 0.03
    assert train_lora.main(["--export-ollama", str(run / "adapter"), "--route", "merged", "--quantize", "Q8_0",
                            "--python", "/py"]) == 0
    assert "perplexity_text" not in seen[1] and "quant_margin" not in seen[1]     # the call of before
