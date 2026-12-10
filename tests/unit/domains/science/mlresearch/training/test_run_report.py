"""
I213 M4: the loss chart and the comparison report of a run (training/run_report.py), the files run_results.py links.
The loss points from metrics/history.jsonl (damaged lines and non-numbers left out, a long run thinned with its last
step kept); without matplotlib an SVG drawn by hand (valid XML, one line per series), the training Python asked to
draw the PNG when it can (a fake runner here; the real one with matplotlib when present), the run's end in the
supervisor writes the chart; a finished gate record gives comparison.json and comparison.md, a stopped one nothing,
and both are offered as the run's results.
"""

from __future__ import annotations

import json
import subprocess
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_report, run_results
from engine.domains.science.mlresearch.training.supervisor import Probes, Supervisor


def _history(run_dir: Path, steps: int = 6) -> Path:
    lines = [json.dumps({"step": step, "t": 1.0, "train/loss": 2.0 / step}) for step in range(1, steps + 1)]
    lines += [json.dumps({"step": 3, "eval/loss": 1.1}), json.dumps({"step": 6, "eval/loss": 0.9}), "{broken",
              json.dumps({"step": 7, "train/loss": float("nan")}), json.dumps({"step": "x", "train/loss": 1})]
    (run_dir / "metrics").mkdir(parents=True, exist_ok=True)
    (run_dir / "metrics" / "history.jsonl").write_text("\n".join(lines) + "\n")
    return run_dir


def test_the_loss_points_and_their_thinning(tmp_path, monkeypatch):
    train, evals = run_report.loss_points(_history(tmp_path / "run"))
    assert [step for step, _ in train] == [1, 2, 3, 4, 5, 6] and evals == [(3, 1.1), (6, 0.9)]
    assert run_report.loss_points(tmp_path / "none") == ([], [])
    monkeypatch.setattr(run_report, "MAX_POINTS", 4)
    thinned, _ = run_report.loss_points(_history(tmp_path / "long", steps=11))
    assert len(thinned) <= 5 and thinned[0][0] == 1 and thinned[-1][0] == 11


def test_without_matplotlib_the_chart_is_an_svg_and_a_result(tmp_path):
    run_dir = _history(tmp_path / "run")
    assert run_report.write_loss_chart(tmp_path / "empty") is None
    path = run_report.write_loss_chart(run_dir, in_process=False)
    assert path == run_dir / "metrics" / "loss.svg"
    root = ElementTree.fromstring(path.read_text())
    assert len(root.findall("{http://www.w3.org/2000/svg}polyline")) == 2
    assert "validation loss" in path.read_text() and "Loss of run" in path.read_text()
    links = {item["kind"]: item for item in run_results.results(run_dir)}
    assert links["loss_chart"]["mimeType"] == "image/svg+xml" and links["loss_chart"]["name"] == "loss.svg"


def test_the_training_python_draws_the_png_when_it_can(tmp_path):
    run_dir = _history(tmp_path / "run")
    (run_dir / "metrics" / "loss.svg").write_text("<svg/>")
    python = tmp_path / "python"
    python.write_text("")
    calls = []

    def runner(command, **_):
        calls.append(command)
        (run_dir / "metrics" / "loss.png").write_bytes(b"\x89PNG")
        return subprocess.CompletedProcess(command, 0)

    path = run_report.write_loss_chart(run_dir, python=str(python), runner=runner, in_process=False)
    assert path.name == "loss.png" and not (run_dir / "metrics" / "loss.svg").exists()
    assert calls[0][0] == str(python) and calls[0][2:] == ["loss", str(run_dir)]
    path = run_report.write_loss_chart(run_dir, python=str(python), runner=lambda *a, **k: None, in_process=False)
    assert path.name == "loss.svg" and not (run_dir / "metrics" / "loss.png").exists()     # it could not: the SVG


def test_the_real_png_with_matplotlib(tmp_path):
    python = Path.home() / "miniforge3" / "envs" / "mcb-dev" / "bin" / "python"
    if not python.is_file() or subprocess.run([str(python), "-c", "import matplotlib"], capture_output=True).returncode:
        pytest.skip("no Python with matplotlib")
    run_dir = _history(tmp_path / "run")
    path = run_report.write_loss_chart(run_dir, python=str(python), in_process=False)
    assert path.name == "loss.png" and path.read_bytes()[:4] == b"\x89PNG"


def test_the_end_of_a_run_draws_the_chart(tmp_path):
    run_dir = _history(tmp_path / "training" / "lora" / "toy-1")
    job = {"plan": {"estimated_disk_mb": 1, "device": "cpu"}, "limits": {}, "python": ""}
    files.write_json(run_dir / files.PLAN, job)
    supervisor = Supervisor(run_dir, job, lambda checkpoint: None,
                            Probes(heat=lambda: None, vram_free_mb=lambda: None, sleep=time.sleep))
    supervisor._end(files.FINISHED, "")
    assert any((run_dir / "metrics" / name).is_file() for name in ("loss.png", "loss.svg"))


RECORD = {"status": "finished", "verdict": "better", "code": "better", "why": "arena better (12 won, 1 lost)",
          "run": "toy-1", "models": {"base": "base:1b", "tuned": "tuned:1b", "judge": "judge:8b"},
          "arena": {"won": 12, "lost": 1, "ties": 2, "unjudged": 0, "judged": 15, "win_rate": 0.8667,
                    "share_lo": 0.66, "share_hi": 0.98, "sign_p": 0.0034, "status": "better"},
          "benchmark": {"name": "smoke", "chosen": True, "status": "no significant difference", "base_rate": 0.5,
                        "tuned_rate": 0.75, "delta_points": 25.0, "cases": 4},
          "samples": [{"id": "q1", "prompt": "What is | 2+2?", "base": "5", "tuned": "4" * 900, "winner": "tuned",
                       "votes": []}], "rule": {"alpha": 0.05}, "seconds": 31.2}


def test_a_finished_gate_gives_the_comparison(tmp_path):
    run_dir = _history(tmp_path / "toy-1")
    comparison = run_report.write_comparison(run_dir, RECORD)
    saved = json.loads((run_dir / "comparison.json").read_text())
    assert saved["verdict"] == comparison["verdict"] == "better" and saved["arena"]["won"] == 12
    assert saved["training"] == {"steps": 6, "first_loss": 2.0, "last_loss": pytest.approx(2 / 6),
                                 "best_validation_loss": 0.9}
    assert len(saved["samples"][0]["tuned"]) == run_report.SAMPLE_CHARS
    text = (run_dir / "comparison.md").read_text()
    assert "**Verdict: better**" in text and "| 12 | 1 | 2 | 0 |" in text and "Benchmark `smoke`" in text
    assert "What is \\| 2+2?" in text and "`tuned:1b`" in text
    links = {item["kind"]: item for item in run_results.results(run_dir, embed=True)}
    assert links["comparison"]["name"] == "comparison.json" and '"verdict": "better"' in links["comparison"]["text"]


def test_a_stopped_or_unreadable_gate_writes_nothing(tmp_path):
    run_dir = tmp_path / "toy-2"
    run_dir.mkdir()
    assert run_report.write_comparison(run_dir, {"status": "stopped", "verdict": None}) is None
    assert run_report.write_comparison(run_dir) is None                         # no eval_gate.json
    (run_dir / "eval_gate.json").write_text(json.dumps({**RECORD, "benchmark": {"chosen": False}}))
    assert run_report.write_comparison(run_dir)["benchmark"]["chosen"] is False
    assert "No benchmark was chosen." in (run_dir / "comparison.md").read_text()
