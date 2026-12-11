"""
Trial gpu-media-lora (scripts/trials/trial_media_lora.py) with fakes only: no GPU, no model loaded, no worker started.
The pre-registered rule (adopt / keep_off / not_measured), the wait for the card, the choice of the training Python,
the worker's job, the whole trial on header-only model folders with a fake worker and a fake card, and its spec and
preconditions in plan_cpu_extra.gpu_trials().
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "scripts" / "trials"
sys.path.insert(0, str(HERE))
import plan_cpu_extra  # noqa: E402
import trial_media_lora as media  # noqa: E402
import trial_plan  # noqa: E402

from tests.unit.domains.science.mlresearch.training.test_media_local import (_wan22_folder,  # noqa: E402
                                                                             _zimage_folder)

CARD = {"used_mb": 300.0, "free_mb": 7800.0, "total_mb": 8192.0}


def _result(**changes) -> dict:
    base = {"exit": 0, "adapter": __file__, "probe_before": 0.9, "probe_after": 0.8, "peak_used_mb": 7100,
            "estimate_mb": 6500, "seconds": 120, "steps": 12}
    return {**base, **changes}


def test_the_rule_adopts_only_a_clean_learning_run_within_the_card():
    adopt = media.verdict("zimage", _result(), 8192, "e")
    assert (adopt["switch"], adopt["verdict"]) == ("mlresearch.training_image_transformer", "adopt")
    assert "no model of theirs here" in adopt["reason"] and "7100 MB" in adopt["reason"]
    oom = media.verdict("wan22", _result(exit=1, error="torch.OutOfMemoryError: CUDA out of memory"), 8192, "e")
    assert (oom["switch"], oom["verdict"]) == ("mlresearch.training_video", "keep_off") and "out of memory" in \
        oom["reason"]
    assert media.verdict("zimage", _result(probe_after=0.95), 8192, "e")["verdict"] == "keep_off"
    assert media.verdict("zimage", _result(adapter="/nowhere"), 8192, "e")["verdict"] == "keep_off"
    edge = media.verdict("zimage", _result(peak_used_mb=8192 - media.MARGIN_MB + 1), 8192, "e")
    assert edge["verdict"] == "keep_off" and "too close" in edge["reason"]
    timeout = media.verdict("zimage", _result(exit=None, error="did not finish within 330 s"), 8192, "e")
    assert timeout["verdict"] == "keep_off"
    skipped = media.verdict("wan22", {"skipped": "the GPU is not free"}, 8192, "e")
    assert skipped["verdict"] == "not_measured"


def test_the_card_is_waited_for_never_freed():
    readings = iter([{**CARD, "free_mb": 2000.0}, {**CARD, "free_mb": 3000.0}, CARD])
    now = iter([0, 10, 20, 30])
    slept = []
    ok, reading = media.wait_for_card(lambda: next(readings), sleep=slept.append, clock=lambda: next(now))
    assert ok and reading == CARD and slept == [media.POLL_S, media.POLL_S]
    times = iter([0, media.WAIT_S + 1])
    ok, reading = media.wait_for_card(lambda: {**CARD, "free_mb": 100.0}, sleep=lambda _: None,
                                      clock=lambda: next(times))
    assert not ok and reading["free_mb"] == 100.0
    assert media.wait_for_card(lambda: None, sleep=lambda _: None) == (False, None)
    assert media.card(run=lambda *a, **k: subprocess.CompletedProcess(a, 0, "512, 7680, 8192\n")) == \
        {"used_mb": 512.0, "free_mb": 7680.0, "total_mb": 8192.0}
    assert media.card(run=lambda *a, **k: (_ for _ in ()).throw(OSError("no nvidia-smi"))) is None


def test_the_training_python_is_the_first_with_the_modules(tmp_path):
    good, bad = tmp_path / "good", tmp_path / "bad"
    good.write_text("")
    bad.write_text("")
    assert media.media_python(["", str(bad), str(good)], lambda python: python == str(good)) == str(good)
    assert media.media_python([str(tmp_path / "missing")], lambda python: True) == ""


def test_the_job_is_the_workers_own_plan(tmp_path):
    facts = {"media": "video", "path": "/m/wan", "text_tokens": 512, "shift": 5.0}
    job = media.job_for("wan22", facts, tmp_path / "d", tmp_path / "r")
    plan = job["plan"]
    assert (plan["family"], plan["quantize"], plan["resolution"], plan["frames"], plan["lora_rank"], plan["device"],
            plan["text_device"], plan["samples"]) == ("wan22", "gguf", 256, 17, 4, "cuda", "cpu", False)
    assert plan["total_steps"] == media.RUNS["wan22"]["examples"] * media.RUNS["wan22"]["epochs"]
    assert job["base_model"] == "/m/wan" and job["limits"]["disk_margin_mb"] == 2048
    made = media.make_examples(tmp_path / "clips", "video", 2, 64, 5)
    assert sorted(path.name for path in made.iterdir()) == ["clip0.gif", "clip0.txt", "clip1.gif", "clip1.txt"]


def _python(tmp_path: Path) -> str:
    path = tmp_path / "python"
    path.write_text("")
    return str(path)


def _fake_worker(peak_allocated: float = 6100.0, before: float = 1.0, after: float = 0.7, code: int = 0):
    calls = []

    def run(command, **options):
        calls.append(command)
        job = json.loads(Path(command[-1]).read_text())
        run_dir = Path(job["out_dir"])
        (run_dir / "metrics").mkdir(parents=True, exist_ok=True)
        (run_dir / "lora").mkdir(exist_ok=True)
        adapter = run_dir / "lora" / "pytorch_lora_weights.safetensors"
        adapter.write_bytes(b"x")
        (run_dir / "metrics" / "image.json").write_text(json.dumps({
            "steps": job["plan"]["total_steps"], "probe_loss": {"before": before, "after": after},
            "files": {"diffusers": str(adapter)}}))
        (run_dir / "metrics" / "segments.jsonl").write_text(json.dumps({"peak_vram_allocated_mb": peak_allocated})
                                                            + "\n")
        assert options["timeout"] == media.RUN_TIMEOUT_S and options["env"]["HF_HUB_OFFLINE"] == "1"
        return subprocess.CompletedProcess(command, code, "", "" if code == 0 else "CUDA out of memory")
    return run, calls


def test_the_trial_runs_each_family_and_writes_its_verdicts(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    models = {"zimage": _zimage_folder(tmp_path / "Z-Image-Turbo"), "wan22": _wan22_folder(tmp_path / "Wan2.2")}
    run, calls = _fake_worker()
    rows, numbers = media.trial(tmp_path / "out", [_python(tmp_path)], read=lambda: CARD, run=run, sleep=lambda _: None,
                                models=models, probe=lambda python: True)
    assert [row["verdict"] for row in rows] == ["adopt", "adopt"], rows
    assert [row["switch"] for row in rows] == ["mlresearch.training_image_transformer", "mlresearch.training_video"]
    assert len(calls) == 2 and all(command[1].endswith("train_kinds.py") for command in calls)
    assert numbers["zimage"]["peak_allocated_mb"] == 6100.0 and numbers["zimage"]["estimate_mb"] > 6000
    assert numbers["python"] == _python(tmp_path) and (tmp_path / "out" / "runs.json").is_file()
    failing, _ = _fake_worker(code=1)
    rows, _ = media.trial(tmp_path / "out2", [_python(tmp_path)], read=lambda: CARD, run=failing, sleep=lambda _: None,
                          models=models, probe=lambda python: True)
    assert {row["verdict"] for row in rows} == {"keep_off"} and "out of memory" in rows[0]["reason"]


def test_the_trial_measures_nothing_without_its_preconditions(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    models = {"zimage": _zimage_folder(tmp_path / "Z-Image-Turbo"), "wan22": tmp_path / "absent"}
    run, calls = _fake_worker()
    times = iter(range(0, 10_000, 100))
    rows, numbers = media.trial(tmp_path / "out", [_python(tmp_path)], read=lambda: {**CARD, "free_mb": 900.0}, run=run,
                                sleep=lambda _: None, clock=lambda: next(times), models=models,
                                probe=lambda python: True)
    assert [row["verdict"] for row in rows] == ["not_measured", "not_measured"] and calls == []
    assert "not free" in rows[0]["reason"] and "the model" in rows[1]["reason"]
    rows, _ = media.trial(tmp_path / "out3", [_python(tmp_path)], read=lambda: CARD, run=run, sleep=lambda _: None,
                          models=models, probe=lambda python: False)
    assert "no training Python" in rows[0]["reason"]


def test_main_writes_facts_and_both_verdict_files(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "trial", lambda out, pythons: ([media.verdict("zimage", _result(), 8192, "e")],
                                                              {"python": "/py"}))
    monkeypatch.setattr(media.common, "finish_on_sigterm", lambda: None)
    facts = tmp_path / "gpu-media-lora.facts.json"
    assert media.main(["--facts", str(facts), "--out", str(tmp_path / "gpu-media-lora")]) == 0
    assert json.loads(facts.read_text())["status"] == "passed"
    assert media.vd.read_trial(tmp_path, media.TRIAL)[0]["verdict"] == "adopt"
    assert (tmp_path / "gpu-media-lora" / "switch_verdicts.jsonl").is_file()


def test_the_spec_and_its_preconditions(tmp_path, monkeypatch):
    spec = next(trial for trial in plan_cpu_extra.gpu_trials() if trial.id == "gpu-media-lora")
    assert spec.lane == trial_plan.GPU and spec.cap_min <= 15 and spec.estimate_min <= spec.cap_min
    assert spec.switches == ("mlresearch.training_image_transformer", "mlresearch.training_video")
    assert spec.quiet and not spec.staging and set(spec.needs) <= set(plan_cpu_extra.SKIP_TEXT)
    ctx = trial_plan.Ctx(out=Path("/r"), work=Path("/w"), python="py", training_python="/tp")
    command = spec.command(ctx)
    assert Path(command[1]).name == "trial_media_lora.py" and command[command.index("--training-python") + 1] == "/tp"
    assert command[command.index("--out") + 1] == "/r/gpu-media-lora"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(media, "MODELS", {"zimage": _zimage_folder(tmp_path / "Z"), "wan22": tmp_path / "none"})
    found = plan_cpu_extra.preconditions(present=lambda image: True, which=lambda name: "/usr/bin/podman",
                                         probe=lambda python: python == "/tp", ctx=ctx)
    assert found["media_python"]["ok"] is False                      # /tp is not a file here
    assert not found["media_models"]["ok"] and "none" in found["media_models"]["detail"]
    assert "media_python" not in plan_cpu_extra.preconditions(present=lambda image: True, which=lambda name: None)
    estimate = plan_cpu_extra.estimate()
    assert estimate["gpu_max_min"] <= 40 and estimate["gpu_expected_min"] <= 25
