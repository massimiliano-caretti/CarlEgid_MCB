"""
UNS-10: the per-run choice of training logs (training/run_logging.py) through the YAML configuration, the plan
script (train_lora.py --log-to, lora_fit.log_facts) and the tools (finetune_read plan / finetune_run start): none by
default and then nothing changes; a missing library is named with its install command and the start is refused;
the command carries --log-to only when chosen. The last test writes a REAL TensorBoard event file through the worker's
sink and reads it back (skipped unless the Python running it has torch and tensorboard: the training Python does).
"""

from __future__ import annotations

import importlib
import shlex
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.training import run_config, run_logging
from tests.support.script_folders import add_script_folders
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora, run, shells, start_args  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context

add_script_folders("training")
lora_fit = importlib.import_module("lora_fit")
lora_scalars = importlib.import_module("lora_scalars")


def test_the_choices_and_what_each_needs():
    assert run_logging.validate(None) == run_logging.validate("") == "none"
    with pytest.raises(ValueError, match="log_to: one of none, tensorboard, wandb_offline, both"):
        run_logging.validate("online")
    assert run_logging.sinks("none") == [] and run_logging.sinks("both") == ["tensorboard", "wandb_offline"]
    assert run_logging.missing("both", {"tensorboardX": "2.6"}) == ["wandb"]
    assert run_logging.missing("tensorboard", {"tensorboard": None}) == ["tensorboard"]
    facts = run_logging.check("wandb_offline", "/env/bin/python", {})
    assert facts["install"] == "/env/bin/python -m pip install wandb"
    assert "choose log_to none" in run_logging.refusal(facts) and run_logging.refusal(run_logging.check(
        "wandb_offline", "/p", {"wandb": "0.18"})) == ""


def test_open_logs_names_only_the_folders_the_run_wrote(tmp_path):
    assert run_logging.view(tmp_path) == {"folder": "", "tensorboard": "", "wandb": "", "commands": []}
    (tmp_path / "logs" / "tensorboard").mkdir(parents=True)
    view = run_logging.view(tmp_path)
    assert view["folder"] == str(tmp_path / "logs") and view["wandb"] == ""
    assert view["commands"] == [f'tensorboard --logdir "{tmp_path / "logs" / "tensorboard"}"']


def test_the_yaml_configuration_keeps_and_checks_the_choice(tmp_path):
    saved = run_config.save(tmp_path, "logged", {"rank": 8, "log_to": "both"})
    assert run_config.load_file(saved) == {"rank": 8, "log_to": "both"}
    with pytest.raises(ValueError, match="log_to: one of"):
        run_config.validate({"log_to": "cloud"})
    assert "log_to" not in run_config.dump({"rank": 8})


def test_the_plan_script_checks_the_libraries_only_when_logs_are_chosen():
    asked = []

    def versions(python, names):
        asked.append(names)
        return {"wandb": "0.18.7"}

    assert lora_fit.log_facts("none", "/p", versions) == {} and asked == []
    facts = lora_fit.log_facts("both", "/p", versions)
    assert asked == [("tensorboard", "tensorboardX", "wandb")] and facts["missing"] == ["tensorboard"]
    assert lora_fit.log_facts("tensorboard", None, versions)["install"] == "python -m pip install tensorboard"


def test_the_run_record_carries_the_choice(tmp_path):
    plan = {"lora_rank": 8, "lora_alpha": 16, "epochs": 1, "seed": 1, "learning_rate": 2e-4, "grad_accum": 4}
    path = lora_fit.record_config(tmp_path, {"plan": plan, "base_model": "/m", "data_dir": "/d",
                                             "logging": {"to": "tensorboard"}}, 0)
    assert run_config.load_file(path)["log_to"] == "tensorboard"
    other = tmp_path / "plain"
    other.mkdir()
    assert "log_to" not in run_config.load_file(lora_fit.record_config(other, {"plan": plan, "base_model": "/m",
                                                                                "data_dir": "/d"}, 0))


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def test_the_plan_says_what_to_install(services, lora, folders, tmp_path):  # noqa: F811
    context, _ = _context(services, project_root=tmp_path)
    base, data = folders
    plain = run({"operation": "plan", "args": {"base_model": str(base), "data": str(data)}}, context)
    assert plain.ok and "logging" not in plain.structured
    logged = run({"operation": "plan", "args": {"base_model": str(base), "data": str(data), "log_to": "both"}},
                 context)
    assert logged.ok and logged.structured["logging"]["missing"] == ["tensorboard", "wandb"]
    assert logged.structured["logging"]["install"] == "/env/bin/python -m pip install tensorboard wandb"


def test_start_is_refused_while_a_library_is_missing_and_passes_the_choice(services, lora, folders, shells,  # noqa: F811
                                                                          tmp_path, monkeypatch):
    started, _ = shells
    context, _ = _context(services, project_root=tmp_path)
    refused = run(start_args(*folders, log_to="tensorboard"), context)
    assert not refused.ok and "pip install tensorboard" in refused.output and started == []
    assert run(start_args(*folders), context).ok and "--log-to" not in started[0]["command"]
    monkeypatch.setattr(lora, "package_versions", lambda python, names: {"tensorboard": "2.18"})
    assert run(start_args(*folders, name="toy2", log_to="tensorboard"), context).ok
    words = shlex.split(started[1]["command"])
    assert words[words.index("--log-to") + 1] == "tensorboard"


def test_the_command_line_accepts_only_the_choices(lora):  # noqa: F811
    parser = lora.build_parser()
    assert parser.parse_args([]).log_to == "none"
    assert parser.parse_args(["--log-to", "wandb_offline"]).log_to == "wandb_offline"
    with pytest.raises(SystemExit):
        parser.parse_args(["--log-to", "online"])
    choices = next(action.choices for action in parser._actions if action.dest == "log_to")
    assert tuple(choices) == run_logging.TARGETS                    # the script and the engine name the same choices


# --------------------------------------------------------------------------- #
# A real event file (the training Python has tensorboard 2.21)
# --------------------------------------------------------------------------- #

class _CallbackBase:
    """The part of transformers' TrainerCallback the worker's callback relies on (its hooks are plain methods)."""


def test_a_real_tensorboard_event_file_is_written_and_read_back(tmp_path):
    pytest.importorskip("torch.utils.tensorboard")
    accumulator = pytest.importorskip("tensorboard.backend.event_processing.event_accumulator")
    now = [100.0]                                    # perf_counter never reads 0
    meter = SimpleNamespace(last_tokens=300, last_allocated=128.0, last_used=None)
    (callback,) = lora_scalars.callbacks(_CallbackBase, tmp_path, {"logging": {"to": "tensorboard"}}, meter,
                                         lambda: now[0])
    callback.on_train_begin(None, None, None)
    for step in range(1, 6):
        now[0] += 0.5
        state = SimpleNamespace(global_step=step)
        callback.on_step_end(None, state, None)
        callback.on_log(None, state, None, logs={"loss": 3.0 / step, "learning_rate": 1e-4 * step})
    callback.on_log(None, SimpleNamespace(global_step=5), None, logs={"eval_loss": 0.75})
    callback.on_train_end(None, None, None)

    folder = run_logging.sink_folder(tmp_path, run_logging.TENSORBOARD)
    assert list(folder.glob("events.out.tfevents.*"))                      # the file the owner's tensorboard opens
    events = accumulator.EventAccumulator(str(folder))
    events.Reload()
    assert {"train/loss", "train/learning_rate", "train/step_time_s", "train/tokens_per_s",
            "system/vram_allocated_mb", "eval/loss"} <= set(events.Tags()["scalars"])
    loss = events.Scalars("train/loss")
    assert [item.step for item in loss] == [1, 2, 3, 4, 5]
    assert [item.value for item in loss] == pytest.approx([3.0, 1.5, 1.0, 0.75, 0.6])
    assert [item.value for item in events.Scalars("train/learning_rate")] == pytest.approx(
        [1e-4, 2e-4, 3e-4, 4e-4, 5e-4])
    assert [item.value for item in events.Scalars("train/tokens_per_s")] == pytest.approx([600.0] * 5)
    assert [(item.step, item.value) for item in events.Scalars("eval/loss")] == [(5, pytest.approx(0.75))]
    assert run_logging.view(tmp_path)["commands"] == [f'tensorboard --logdir "{folder}"']
