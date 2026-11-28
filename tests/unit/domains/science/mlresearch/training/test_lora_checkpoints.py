"""
UNS-7, scripts/training/lora_checkpoints.py + train_lora.py --list-checkpoints: a run's export sources read from its
files (checkpoint folders, the Trainer's trainer_state.json, the final adapter, metrics/eval.json); best = the lowest
eval loss logged AT a source's own step, refused with the reason otherwise; a name, latest, final resolve; the export
plan of a checkpoint goes to <run>/export/<checkpoint>/ and never writes into the checkpoint folder, and the plan
without a checkpoint is the one of before.
"""

from __future__ import annotations

import importlib
import json

from tests.support.script_folders import add_script_folders

add_script_folders("training")
checkpoints = importlib.import_module("lora_checkpoints")
export = importlib.import_module("lora_export")
ollama = importlib.import_module("lora_ollama")


def history(*entries) -> dict:
    return {"log_history": [dict(entry) for entry in entries]}


def make_run(tmp_path, steps=(50, 100), evals=None, final=True, final_eval=None):
    """A run folder with checkpoint-<step> folders (adapter + trainer_state.json) and, when `final`, its adapter."""
    run = tmp_path / "run-1"
    log = [{"loss": 2.0 - step / 100, "step": step} for step in range(1, max(steps) + 1)]
    log += [{"eval_loss": loss, "step": step} for step, loss in (evals or {}).items()]
    for step in steps:
        folder = run / "checkpoints" / f"checkpoint-{step}"
        folder.mkdir(parents=True)
        (folder / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "/nonexistent"}))
        (folder / "adapter_model.safetensors").write_bytes(b"0" * 300_000)
        (folder / "trainer_state.json").write_text(json.dumps(history(*[e for e in log if e["step"] <= step])))
    if final:
        adapter = run / "adapter"
        adapter.mkdir()
        (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "/nonexistent"}))
        (adapter / "adapter_model.safetensors").write_bytes(b"0" * 1024)
        (run / "progress.json").write_text(json.dumps({"step": max(steps), "loss": 0.9}))
        if final_eval is not None:
            (run / "metrics").mkdir()
            (run / "metrics" / "eval.json").write_text(json.dumps({"eval_loss": final_eval}))
    return run


def test_rows_carry_step_losses_size_and_time(tmp_path):
    run = make_run(tmp_path, evals={100: 1.3}, final_eval=1.25)
    rows = checkpoints.list_checkpoints(run)
    assert [row["name"] for row in rows] == ["checkpoint-50", "checkpoint-100", "final"]
    first, second, final = rows
    assert first["step"] == 50 and first["train_loss"] == 1.5 and first["eval_loss"] is None
    assert second["eval_loss"] == 1.3 and second["size_mb"] > 0 and second["time"]
    assert final["step"] == 100 and final["train_loss"] == 0.9 and final["eval_loss"] == 1.25
    assert checkpoints.best(rows)[0]["name"] == "final"


def test_an_eval_at_another_step_is_never_moved_onto_a_checkpoint(tmp_path):
    run = make_run(tmp_path, evals={75: 1.1}, final=False)         # an epoch end between two checkpoints
    rows = checkpoints.list_checkpoints(run)
    assert all(row["eval_loss"] is None for row in rows)
    found, reason = checkpoints.resolve(run, "best")
    assert found is None and "no eval loss was logged at the step" in reason


def test_best_latest_final_and_names_resolve(tmp_path):
    run = make_run(tmp_path, steps=(50, 100, 150), evals={50: 1.4, 100: 1.2, 150: 1.3})
    assert checkpoints.resolve(run, "best")[0]["name"] == "checkpoint-100"
    assert checkpoints.resolve(run, "latest")[0]["name"] == "checkpoint-150"
    assert checkpoints.resolve(run, "")[0]["name"] == "final" == checkpoints.resolve(run, "final")[0]["name"]
    assert checkpoints.resolve(run, "50")[0]["name"] == "checkpoint-50"
    missing, reason = checkpoints.resolve(run, "checkpoint-7")
    assert missing is None and "checkpoint-50, checkpoint-100, checkpoint-150" in reason
    assert checkpoints.resolve(run, "../../etc")[0] is None              # only the run's own folders


def test_a_stopped_run_has_checkpoints_but_no_final(tmp_path):
    run = make_run(tmp_path, final=False)
    assert checkpoints.resolve(run, "final")[0] is None
    assert checkpoints.resolve(run, "latest")[0]["name"] == "checkpoint-100"
    assert checkpoints.best([])[1] == "the run has no checkpoint and no final adapter yet"


def test_the_command_line_lists_them(tmp_path, capsys):
    train_lora = importlib.import_module("train_lora")
    run = make_run(tmp_path, evals={100: 1.3})
    assert train_lora.main(["--list-checkpoints", str(run)]) == 0
    out = capsys.readouterr().out
    assert "checkpoint-50" in out and "checkpoint-100" in out and "final" in out and "best: checkpoint-100" in out
    assert train_lora.main(["--list-checkpoints", str(tmp_path / "nothing")]) == 2


def base_folder(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.json").write_text(json.dumps({"model_type": "qwen2", "num_hidden_layers": 24}))
    with (base / "model.safetensors").open("wb") as handle:
        handle.truncate(100 * 1024 * 1024)
    return base


def test_a_checkpoint_exports_into_its_own_export_folder(tmp_path):
    base = base_folder(tmp_path)
    run = make_run(tmp_path, evals={100: 1.3})
    converter = tmp_path / "convert_lora_to_gguf.py"
    converter.write_text("")
    found = ollama.LlamaCpp(convert_lora=converter)
    plan = export.plan_export(run / "adapter", "adapter", "qwen:1b", "", "", "/py", str(base), found,
                              checkpoint="best")
    target = run / "export" / "checkpoint-100"
    assert not plan.refusal and plan.folder == str(target) and plan.state == str(target / "export.json")
    assert plan.checkpoint["name"] == "checkpoint-100" and plan.checkpoint["step"] == 100
    assert plan.outputs == {"modelfile": str(target / "Modelfile"), "adapter_gguf": str(target / "adapter.gguf")}
    assert plan.commands[0][-1] == str(run / "checkpoints" / "checkpoint-100")      # read, never written
    export.write_plan(plan)
    assert (target / "Modelfile").is_file() and not (run / "checkpoints" / "checkpoint-100" / "Modelfile").exists()
    assert plan.to_dict()["checkpoint"]["name"] == "checkpoint-100"


def test_a_checkpoint_folder_named_directly_is_exported_the_same_way(tmp_path):
    run = make_run(tmp_path)
    plan = export.plan_export(run / "checkpoints" / "checkpoint-50", "adapter", "qwen:1b", "", "", "/py", None,
                              ollama.LlamaCpp())
    assert plan.folder == str(run / "export" / "checkpoint-50") and plan.checkpoint["name"] == "checkpoint-50"


def test_without_a_checkpoint_the_plan_is_the_one_of_before(tmp_path):
    base = base_folder(tmp_path)
    run = make_run(tmp_path)
    found = ollama.LlamaCpp(convert_hf=tmp_path / "convert_hf_to_gguf.py", quantize=tmp_path / "llama-quantize")
    for route in ("adapter", "merged"):
        default = export.plan_export(run / "adapter", route, "qwen:1b", "", "Q4_K_M", "/py", str(base), found)
        final = export.plan_export(run / "adapter", route, "qwen:1b", "", "Q4_K_M", "/py", str(base), found,
                                   checkpoint="final")
        assert default.to_dict() == final.to_dict() and "checkpoint" not in default.to_dict()
        assert "imatrix" not in default.to_dict() and default.folder in (str(run / "adapter"), str(run / "export"))


def test_a_missing_checkpoint_is_refused(tmp_path):
    run = make_run(tmp_path)
    plan = export.plan_export(run / "adapter", "adapter", "qwen:1b", "", "", "/py", None, ollama.LlamaCpp(),
                              checkpoint="checkpoint-999")
    assert "no checkpoint checkpoint-999" in plan.refusal and plan.commands == []
