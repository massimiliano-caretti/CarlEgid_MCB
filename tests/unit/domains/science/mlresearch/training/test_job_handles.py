"""
I213 M3 / M4: the opaque job handle (job_handles.py), the job's status (job_status.py) and its results as resource
links (run_results.py). Files only: nothing starts, no GPU.
"""

from __future__ import annotations

import json

from engine.domains.science.mlresearch.training import job_handles, job_status, run_results
from engine.domains.science.mlresearch.training import run_files as files
from tests.support.finetune_fakes import write_results


def _run(root, name="toy-1", status=files.RUNNING):
    run_dir = root / name
    files.write_json(run_dir / files.RUN, {"status": status, "energy_wh": 2.5, "temperatures": {"GPU": 66.0}})
    files.write_json(run_dir / files.PLAN, {"plan": {"estimated_mb": 4800}})
    files.write_json(run_dir / files.PROGRESS, {"step": 10, "loss": 0.25, "tokens": 5000, "train_wall_s": 20.0})
    return run_dir


def test_a_handle_is_opaque_high_entropy_and_never_written(tmp_path):
    run_dir = _run(tmp_path)
    first, second = (job_handles.issue(run_dir, "start", now=1000.0) for _ in range(2))
    assert first["job"] != second["job"] and first["job"].startswith("ftj_") and len(first["job"]) >= 4 + 43
    assert first["ttl_s"] == 30 * 86400 and first["expires_at"] == job_handles.iso(1000.0 + 30 * 86400)
    stored = (run_dir / job_handles.JOB).read_text()
    assert first["job"] not in stored and second["job"] not in stored            # only the digests
    assert len(json.loads(stored)["handles"]) == 2


def test_resolve_by_handle_or_name_unknown_and_expired(tmp_path):
    run_dir = _run(tmp_path)
    job = job_handles.issue(run_dir, "start", now=1000.0)["job"]
    assert job_handles.resolve(tmp_path, job, now=2000.0) == (run_dir, "")
    assert job_handles.resolve(tmp_path, "toy-1") == (run_dir, "")
    assert job_handles.resolve(tmp_path, job, now=1000.0 + 31 * 86400) == (None, job_handles.EXPIRED)
    assert job_handles.resolve(tmp_path, "ftj_" + "a" * 43) == (None, job_handles.UNKNOWN)
    for value in ("..", "../toy-1", "nope", ""):
        assert job_handles.resolve(tmp_path, value) == (None, job_handles.UNKNOWN)
    assert "expired" in job_handles.refusal(job, job_handles.EXPIRED)
    assert job not in job_handles.refusal(job, job_handles.UNKNOWN)                # never echoed whole
    assert job_handles.times(run_dir, job)["job_issued_at"] == job_handles.iso(1000.0)
    assert job_handles.times(run_dir, "toy-1") is None


def test_status_gives_progress_speed_memory_heat_eta_energy(tmp_path):
    run_dir = _run(tmp_path)
    job_handles.issue(run_dir, "start", total_steps=50, estimated_mb=4800)
    row = job_status.run_status(run_dir)
    assert row["tokens_per_s"] == 250.0 and row["eta_s"] == 80.0 and row["total_steps"] == 50
    assert row["memory_mb"] == {"estimated": 4800, "peak_vram": None, "peak_rss": None}
    assert row["temperature_c"] == {"GPU": 66.0} and row["energy_wh"] == 2.5 and row["stop_requested"] is False
    assert row["progress"].startswith("running, step 10/50, loss 0.25, 250 tok/s") and row["results"] == [
        run_results.link("plan", "Plan and job", run_dir / files.PLAN)]
    assert job_status.total_steps(400, 4, 4, 2) == 50 and job_status.total_steps(0, 4, 4, 2) is None


def test_results_are_links_with_sizes_and_only_small_texts_embedded(tmp_path):
    run_dir = _run(tmp_path, status=files.STOPPED)
    write_results(run_dir)
    links = {item["kind"]: item for item in run_results.results(run_dir, embed=True)}
    assert set(links) == {"adapter", "merged_gguf", "metrics", "loss_chart", "plan"}
    assert links["adapter"]["mimeType"] == "inode/directory" and links["adapter"]["size"] > 0
    assert links["loss_chart"]["mimeType"] == "image/png" and "text" not in links["loss_chart"]
    assert "text" not in links["merged_gguf"] and links["merged_gguf"]["size"] == 64     # a model: a link only
    assert json.loads(links["metrics"]["text"])["tokens_per_s"] == 1200.0
    assert all("text" not in item for item in run_results.results(run_dir))
    assert job_status.run_status(run_dir)["memory_mb"]["peak_vram"] == 5100.0
    assert run_results.result_paths(run_dir) == {(run_dir / path).resolve() for path in (
        "adapter", "merged.Q4_K_M.gguf", "metrics/run_metrics.json", "metrics/loss.png", "plan.json")}
