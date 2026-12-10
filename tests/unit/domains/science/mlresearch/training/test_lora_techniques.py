"""
PC-5.1, CarlEgid's own training techniques (scripts/training/lora_techniques.py), each OFF by default: the plan's
choice and its notes, the settings that reach it, the decision of the measured checkpointing for given budgets, the
step's normaliser, the runtime hooks (pass-through when off), the kernels' fallback counter; then, with torch, the
compacted rows and the precise loss against the path of before and against a float64 reference, and the worker on a
tiny CPU model with every technique off (identical to a plan without them) and on. No GPU is ever used.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tests.support.script_folders import add_script_folders

SCRIPTS = add_script_folders("training")
techniques = importlib.import_module("lora_techniques")
backends = importlib.import_module("lora_backends")
trainer = importlib.import_module("train_lora")

GIB, MIB = 1 << 30, 1 << 20
ALL_ON = {name: True for name in techniques.NAMES}


def options(**on):
    return backends.TrainingOptions(**on)


@pytest.fixture(autouse=True)
def _switches_of_before():
    """A Techniques object sets module-wide switches (one run per process): put them back for the next test."""
    yield
    for name in ("lora_loss", "carlegid_kernels.runtime"):
        module = sys.modules.get(name)
        if module is not None and name == "lora_loss":
            module.configure()
        elif module is not None:
            module.COUNTING = False
            module.FALLBACKS.clear()


# --------------------------------------------------------------------------- #
# Planning and settings (no torch)
# --------------------------------------------------------------------------- #

def test_every_technique_is_off_by_default_and_the_plan_of_before_has_none():
    from engine.core.settings import MlResearchSettings

    settings = MlResearchSettings()
    for name in techniques.NAMES:
        assert getattr(settings, f"training_{name}") is False and getattr(backends.TrainingOptions(), name) is False
    assert settings.training_nonfinite_limit == 3 and settings.training_merge_rounding == "auto"
    notes: list = []
    assert techniques.choose(options(), "carlegid_triton", True, "auto", "cuda", ["cross_entropy"], notes) == {}
    assert notes == []
    chosen = backends.choose(options(), trainer.EnvFacts("/py", {"torch": "2.11"}),
                             trainer.HardwareFacts(vendor="nvidia", gpus=[], ram_mb=1, backend="cuda"))
    assert chosen.techniques == {}


def test_each_technique_applies_only_where_it_can_and_says_why_not():
    notes: list = []
    assert techniques.choose(options(**ALL_ON), "carlegid", True, "auto", "cuda", [], notes) == ALL_ON
    assert notes == ["own techniques on (PC-5.1, not measured yet on this GPU): " + ", ".join(techniques.NAMES)]
    notes = []
    assert techniques.choose(options(**ALL_ON), "peft", False, "all", "cuda", [], notes) == {"step_report": True}
    assert len(notes) == 4 and all(" off: " in note for note in notes[:3]) and notes[3].endswith(": step_report")
    notes = []
    assert "recompute_measured" not in techniques.choose(options(**ALL_ON), "carlegid", True, "auto", "cpu", [], notes)
    notes = []
    chosen = techniques.choose(options(compact_rows=True, precise_loss=True), "carlegid_triton", True, "auto", "cuda",
                               ["cross_entropy"], notes)
    assert chosen == {"compact_rows": True, "precise_loss": True}
    assert len(notes) == 3 and all("fused head already does it" in note for note in notes[:2])
    assert techniques.choose(options(nonfinite_limit=5), "peft", False, "all", "cuda", [], []) == {"nonfinite_limit": 5}


def test_the_settings_reach_the_options_and_bad_values_fall_back():
    ml = SimpleNamespace(training_compact_rows=True, training_recompute_measured=True, training_nonfinite_limit=0,
                         training_merge_rounding="stochastic")
    found = backends.options_of(SimpleNamespace(mlresearch=ml))
    assert found.compact_rows and found.recompute_measured and not found.precise_loss
    assert found.nonfinite_limit == 3 and found.merge_rounding == "stochastic"
    odd = backends.options_of(SimpleNamespace(mlresearch=SimpleNamespace(training_nonfinite_limit=True,
                                                                         training_merge_rounding="odd")))
    assert odd.nonfinite_limit == 3 and odd.merge_rounding == "auto"
    assert backends.MERGE_ROUNDINGS == ("auto", *importlib.import_module("lora_merge").ROUNDINGS)


def test_the_limit_of_a_plan():
    assert techniques.limit({}) == techniques.LIMIT == 3
    assert techniques.limit({"techniques": {"nonfinite_limit": 7}}) == 7
    assert techniques.limit({"techniques": {"nonfinite_limit": -2}}) == 1


# --------------------------------------------------------------------------- #
# The measured checkpointing decision (5.3, beyond Unsloth)
# --------------------------------------------------------------------------- #

def test_the_room_follows_the_rule_free_plus_unused_minus_twice_the_transient_minus_the_margin():
    # 8 GiB card: margin 1 GiB (5 % is 0.4 GiB); 2 GiB free, 1 GiB reserved unused, a 0.5 GiB transient
    room = techniques.measured_room(free=2 * GIB, total=8 * GIB, reserved=5 * GIB, allocated=4 * GIB,
                                    peak=4.5 * GIB)
    assert room == 2 * GIB + 1 * GIB - 1 * GIB - 1 * GIB
    big = techniques.measured_room(free=40 * GIB, total=80 * GIB, reserved=10 * GIB, allocated=10 * GIB, peak=12 * GIB)
    assert big == 40 * GIB - 4 * GIB - 4 * GIB                                     # margin 5 % of 80 GiB
    capped = techniques.measured_room(free=40 * GIB, total=80 * GIB, reserved=10 * GIB, allocated=10 * GIB,
                                      peak=12 * GIB, fraction=0.25)
    assert capped == 20 * GIB - 10 * GIB - 4 * GIB - 4 * GIB                       # a quarter of the card at most


@pytest.mark.parametrize("room_mib, kept, expected", [
    (-500, 4, 4),            # no room: the plan's layers, never fewer
    (99, 4, 4),              # less than one layer
    (100, 4, 5),
    (1050, 4, 14),
    (10_000, 4, 28),         # at most every layer
    (3000, 0, 28)])
def test_the_layers_kept_for_given_budgets(room_mib, kept, expected):
    assert techniques.measured_keep(28, kept, 100 * MIB, room_mib * MIB) == expected


def test_qwen3_1_7b_on_an_8_gb_card_keeps_what_the_measured_room_holds():
    memory = importlib.import_module("lora_memory")
    per_layer = memory.layer_working_bytes(SimpleNamespace(hidden=2048), 2048, "carlegid_triton")
    assert round(per_layer / MIB) == 120                                           # 15 bytes x 2048 x 2048 x 2
    room = techniques.measured_room(free=1.6 * GIB, total=8 * GIB, reserved=4.2 * GIB, allocated=2.6 * GIB,
                                    peak=3.1 * GIB)
    assert round(room / MIB) == 1229                                               # 1.6 + 1.6 - 1.0 - 1.0 GiB
    assert techniques.measured_keep(28, 4, per_layer, room) == 14                  # 10 more layers of 120 MiB


# --------------------------------------------------------------------------- #
# The runtime hooks: nothing changes when every technique is off
# --------------------------------------------------------------------------- #

class FakeTrainer:
    def __init__(self, processes=1, average=True):
        self.args = SimpleNamespace(average_tokens_across_devices=average)
        self.accelerator = SimpleNamespace(num_processes=processes)
        self.model_accepts_loss_kwargs, self._loss_shifts_labels = False, False


def test_off_every_hook_passes_through():
    off = techniques.Techniques({"seq_len": 8}, torch=None)
    loss, flag, fake = object(), object(), FakeTrainer(processes=4)
    assert off.seen(loss) is loss and off.flag(flag) is flag and off.loss_finite() is True
    assert off.across_ranks(FakeTrainer(processes=1), loss, 10) is loss
    assert off.callbacks(object, None, None, [0], True) == []
    off.attach(fake, chunked=True)
    assert fake.model_accepts_loss_kwargs is False and fake._loss_shifts_labels is False
    assert off.empty_step(object(), 0, 1) is False and off.report() == {} and off.limit == 3


def test_precise_loss_counts_the_whole_step_and_scales_across_processes():
    pytest.importorskip("torch")                                       # it configures lora_loss
    on = techniques.Techniques({"techniques": {"precise_loss": True}}, torch=None)
    fake = FakeTrainer(processes=4)
    on.attach(fake, chunked=True)
    assert fake.model_accepts_loss_kwargs is True and fake._loss_shifts_labels is True
    assert on.across_ranks(fake, 2.0, 10) == 8.0 and on.across_ranks(fake, 2.0, None) == 2.0
    assert on.across_ranks(FakeTrainer(processes=1), 2.0, 10) == 2.0
    assert on.across_ranks(FakeTrainer(processes=4, average=False), 2.0, 10) == 2.0
    plain = FakeTrainer()
    on.attach(plain, chunked=False)                                    # the plain HF loss: left as it was
    assert plain.model_accepts_loss_kwargs is False


# --------------------------------------------------------------------------- #
# With torch (the training Python): the loss and the worker
# --------------------------------------------------------------------------- #

@pytest.fixture()
def torch():
    return pytest.importorskip("torch")


def test_the_step_normaliser_counts_shifted_targets_over_every_micro_batch(torch):
    first = {"labels": torch.tensor([[5, -100, 7, 8], [9, 9, -100, -100]])}       # shifted: 2 + 1
    second = {"labels": torch.tensor([[-100, -100, -100, 4]])}                     # shifted: 1
    assert techniques.step_targets([first, second]) == 4
    assert techniques.step_targets([{"labels": torch.full((2, 3), -100)}]) == 0
    transformers = pytest.importorskip("transformers")
    if hasattr(transformers.Trainer, "_get_num_items_in_batch"):                 # the Trainer's own count agrees
        fake = SimpleNamespace(model_accepts_loss_kwargs=True, compute_loss_func=None, _loss_shifts_labels=True,
                               args=SimpleNamespace(average_tokens_across_devices=False, n_gpu=1, world_size=1),
                               get_tp_size=lambda: 1, get_cp_size=lambda: 1, get_sp_size=lambda: 1)
        counted = transformers.Trainer._get_num_items_in_batch(fake, [first, second], torch.device("cpu"))
        assert int(counted) == 4


def test_the_step_report_joins_a_non_finite_loss_and_counts_it(torch):
    on = techniques.Techniques({"techniques": {"step_report": True}}, torch)
    assert on.seen(torch.tensor(1.5)) is not None and on.flag(torch.tensor(0.0)).item() == 0.0
    assert on.step_end() is False
    on.seen(torch.tensor(float("nan")))
    on.seen(torch.tensor(2.0))                                         # a later micro-step does not clear it
    assert on.flag(torch.tensor(0.0)).item() == 1.0 and on.step_end() is True
    on.seen(torch.tensor(float("inf")))
    assert on.loss_finite() is False and on.step_end() is True
    assert on.loss_finite() is True and on.flag(None) is None
    report = on.report()
    assert report["on"] == ["step_report"] and report["nonfinite_loss_steps"] == 2 and report["fallbacks"] == {}


def test_the_kernels_count_their_fallbacks_only_while_asked(torch):
    runtime = importlib.import_module("carlegid_kernels.runtime")
    rmsnorm = importlib.import_module("carlegid_kernels.rmsnorm")
    runtime.FALLBACKS.clear()
    was = runtime.COUNTING
    try:
        runtime.COUNTING = False
        rmsnorm.rms_norm(torch.randn(2, 8), torch.ones(8), 1e-6)                # the CPU: the PyTorch fallback
        assert runtime.FALLBACKS == {}
        runtime.COUNTING = True
        rmsnorm.rms_norm(torch.randn(2, 8), torch.ones(8), 1e-6)
        rmsnorm.rms_norm(torch.randn(2, 8), torch.ones(8), 1e-6)
        assert runtime.FALLBACKS == {"rmsnorm": 2}
    finally:
        runtime.COUNTING = was
        runtime.FALLBACKS.clear()


def test_a_step_with_no_target_is_dropped_not_applied(torch):
    layer = torch.nn.Linear(3, 2)
    layer(torch.ones(1, 3)).sum().backward()
    on = techniques.Techniques({"techniques": {"precise_loss": True}}, torch)
    on.attach(FakeTrainer(), chunked=True)
    assert on.empty_step(layer, 5, 1) is False and layer.weight.grad is not None
    assert on.empty_step(layer, 0, 2) is True and layer.weight.grad is None
    assert on.report()["empty_steps"] == 1
    several = techniques.Techniques({"techniques": {"precise_loss": True}}, torch, distributed=True)
    several.attach(FakeTrainer(), chunked=True)
    layer(torch.ones(1, 3)).sum().backward()
    assert several.empty_step(layer, 0, 3) is False and layer.weight.grad is not None     # DDP ranks must agree


def run_worker(tmp_path, name, extra):
    """train_lora.py --worker on the tiny model, as tests/.../test_lora_worker_cpu.py runs it."""
    from tests.support import tiny_causal_lm as tiny

    base = tmp_path / "model"
    if not base.is_dir():
        tiny.model_folder(base)
        tiny.write_dataset(tmp_path / "data")
    run_dir = tmp_path / name
    run_dir.mkdir()
    plan = {"method": "lora", "device": "cpu", "dtype": "fp32", "seq_len": 64, "batch_size": 2, "grad_accum": 2,
            "lora_rank": 4, "lora_alpha": 8, "epochs": 2, "learning_rate": 1e-3, **extra}
    job = {"plan": plan, "base_model": str(base), "data_dir": str(tmp_path / "data"), "out_dir": str(run_dir),
           "seed": 3, "limits": {"keep_checkpoints": 1, "checkpoint_steps": 100}}
    (run_dir / "plan.json").write_text(json.dumps(job))
    done = subprocess.run([sys.executable, str(SCRIPTS / "training" / "train_lora.py"), "--worker",
                           str(run_dir / "plan.json")], capture_output=True, text=True, timeout=300)
    progress = json.loads((run_dir / "progress.json").read_text())
    curve = (run_dir / "metrics" / "eval_curve.jsonl")
    weights = run_dir / "adapter" / "adapter_model.safetensors"
    return done, progress, curve.read_text() if curve.is_file() else "", \
        weights.read_bytes() if weights.is_file() else b""


@pytest.fixture()
def training_python():
    for name in ("torch", "transformers", "peft", "tokenizers"):
        pytest.importorskip(name)


def test_the_worker_with_every_technique_off_is_the_run_of_before_byte_for_byte(tmp_path, training_python):
    own = {"backend": "carlegid", "chunked_loss": True}
    done, before, curve, weights = run_worker(tmp_path, "before", own)
    assert done.returncode == 0, done.stderr[-2000:]
    done, off, off_curve, off_weights = run_worker(tmp_path, "off", {**own, "techniques": {}})
    assert done.returncode == 0 and off_curve == curve and off_weights == weights and off["loss"] == before["loss"]
    assert "techniques" not in off and not (tmp_path / "off" / "metrics" / "techniques.json").exists()


def test_the_worker_with_the_techniques_on_trains_alike_and_reports_them(tmp_path, training_python):
    own = {"backend": "carlegid", "chunked_loss": True}
    done, before, curve, _ = run_worker(tmp_path, "before", own)
    on = {"compact_rows": True, "precise_loss": True, "step_report": True}
    done, progress, on_curve, weights = run_worker(tmp_path, "on", {**own, "techniques": on})
    assert done.returncode == 0, done.stderr[-2000:]
    assert weights and abs(progress["loss"] - before["loss"]) <= 1e-5
    curves = [[json.loads(line)["eval_loss"] for line in text.splitlines()] for text in (curve, on_curve)]
    assert len(curves[1]) == 2 and all(abs(a - b) <= 1e-5 for a, b in zip(*curves))
    report = progress["techniques"]
    assert report["on"] == sorted(on) and report["nonfinite_loss_steps"] == 0 and report["empty_steps"] == 0
    assert json.loads((tmp_path / "on" / "metrics" / "techniques.json").read_text()) == report


def test_a_diverging_run_stops_after_the_limit_set_by_the_owner(tmp_path, training_python):
    done, progress, _, _ = run_worker(tmp_path, "diverge", {"learning_rate": 1e30, "backend": "carlegid",
                                                           "chunked_loss": True,
                                                           "techniques": {"step_report": True, "nonfinite_limit": 2}})
    assert progress["exit"]["reason"].startswith("training diverged"), (progress, done.stderr[-2000:])
    assert progress["nonfinite_steps"] == 2 and progress["techniques"]["nonfinite_limit"] == 2


def test_the_scale_across_processes_applies_with_every_switch_off():
    """Owner 2026-12-10: the chunked loss of a DDP run gets the Trainer's scale on the default path too."""
    off = techniques.Techniques({"seq_len": 8}, torch=None)
    assert off.across_ranks(FakeTrainer(processes=4), 2.0, 10) == 8.0
    assert off.across_ranks(FakeTrainer(processes=4), 2.0, None) == 2.0           # no summed count: as HF
    assert off.across_ranks(FakeTrainer(processes=4, average=False), 2.0, 10) == 2.0
    assert off.across_ranks(FakeTrainer(processes=1), 2.0, 10) == 2.0             # one process: unchanged
