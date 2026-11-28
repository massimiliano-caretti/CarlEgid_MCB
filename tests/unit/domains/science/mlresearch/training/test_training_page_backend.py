"""
UNS-1: what the Training page stands on. The queue starts its runs one at a time and only while no run holds the GPU
(a passing refusal is held and tried again, any other one refused, never blocking the ones behind); the catalogue
finds the local model folders and datasets with their rows (bounded, counted once per file version); the page chat is
the owner's, hidden from Recents, made again when deleted; the runs list re-reads only what changed.
"""

from __future__ import annotations

import asyncio
import json
import os

from engine.domains.science.mlresearch.training import page_bridge, page_catalog, run_queue, run_record
from engine.domains.science.mlresearch.training import run_files as files


# --------------------------------------------------------------------------- #
# The queue
# --------------------------------------------------------------------------- #

class Done(Exception):
    """Every planned start happened while a held entry still waits for its later try: the test stops the worker."""


def _drain(root, busy_answers, outcomes):
    """Runs the queue's worker with fakes; returns the starts it asked for and the sleeps it took."""
    started, slept, busy = [], [], list(busy_answers)

    async def is_busy():
        return busy.pop(0) if busy else False

    async def start(entry):
        started.append(entry["args"]["name"])
        return outcomes.pop(0)

    async def sleep(seconds):
        slept.append(seconds)
        if not outcomes and len(slept) > 3:
            raise Done
        if len(slept) > 20:                                # a broken loop fails the test instead of hanging
            raise RuntimeError("the worker does not stop")

    try:
        asyncio.run(run_queue.drain(root, is_busy, start, sleep))
    except Done:
        pass
    return started, slept


def test_queued_runs_start_one_after_another_only_when_the_gpu_is_free(tmp_path):
    for name in ("a", "b"):
        run_queue.add(tmp_path, {"name": name}, "owner")
    started, slept = _drain(tmp_path, [True, False, False], [(True, ""), (True, "")])
    assert started == ["a", "b"] and run_queue.entries(tmp_path) == []
    assert slept[0] == run_queue.POLL_S                       # the GPU was busy: it waited first


def test_a_passing_refusal_is_held_and_any_other_refused_without_blocking(tmp_path):
    for name in ("vram", "broken", "next"):
        run_queue.add(tmp_path, {"name": name}, "owner")
    outcomes = [(False, "not started: the run needs about 9000 MB, 6000 MB of VRAM are usable now"),
                (False, "LoRA not started: base model: config.json not found"), (True, "")]
    started, _ = _drain(tmp_path, [], outcomes)
    assert started == ["vram", "broken", "next"]
    left = {entry["args"]["name"]: entry for entry in run_queue.entries(tmp_path)}
    assert left["vram"]["state"] == run_queue.HELD and left["vram"]["next_try"] > 0
    assert left["broken"]["state"] == run_queue.REFUSED and "config.json" in left["broken"]["reason"]
    assert "next" not in left
    assert run_queue.remove(tmp_path, left["broken"]["id"]) and not run_queue.remove(tmp_path, "q_nope")
    shown = run_queue.public(run_queue.entries(tmp_path))
    assert shown[0]["name"] == "vram" and shown[0]["attempts"] == 1


def test_a_held_entry_is_refused_after_its_last_attempt(tmp_path):
    entry = run_queue.add(tmp_path, {"name": "x"}, None)
    entry["attempts"] = run_queue.MAX_ATTEMPTS - 1
    assert run_queue.settle(tmp_path, entry, False, "one GPU job at a time", 0.0) == run_queue.REFUSED


def test_the_worker_starts_only_when_something_waits(tmp_path):
    async def scenario():
        async def busy():
            return True

        async def start(entry):
            return True, ""

        idle = run_queue.ensure_worker(tmp_path, busy, start)
        run_queue.add(tmp_path, {"name": "a"}, None)
        running = run_queue.ensure_worker(tmp_path, busy, start)
        again = run_queue.ensure_worker(tmp_path, busy, start)            # one worker at a time
        run_queue._worker.cancel()
        return idle, running, again

    assert asyncio.run(scenario()) == (False, True, True)


# --------------------------------------------------------------------------- #
# The catalogue
# --------------------------------------------------------------------------- #

def _model(folder, model_type="qwen2"):
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"model_type": model_type}))
    (folder / "model.safetensors").write_bytes(b"0" * 1000)


def test_local_model_folders_are_found_in_the_models_folder_and_the_hf_cache(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("HF_HUB_CACHE", "HF_HOME"):                 # the cache's default place under HOME
        monkeypatch.delenv(name, raising=False)
    models = tmp_path / "models"
    monkeypatch.setattr(isolated_settings.paths, "models_dir", models)
    _model(models / "family" / "Qwen2.5-0.5B")
    (models / "only.gguf").write_bytes(b"x")
    (models / "no-weights").mkdir()
    (models / "no-weights" / "config.json").write_text("{}")
    _model(tmp_path / "home" / ".cache" / "huggingface" / "hub" / "models--Org--Tiny" / "snapshots" / "abc123", "llama")
    found = page_catalog.models(isolated_settings)
    assert [(row["name"], row["model_type"]) for row in found] == [("Org/Tiny", "llama"), ("Qwen2.5-0.5B", "qwen2")]
    assert found[1]["path"].endswith("family/Qwen2.5-0.5B")


def test_datasets_carry_their_rows_and_are_counted_once_per_version(isolated_settings):
    root = run_record.training_root(isolated_settings)
    data = root / "trajectories"
    data.mkdir(parents=True)
    (data / "train.jsonl").write_text('{"a": 1}\n{"a": 2}\n{"a": 3}')
    (data / "validation.jsonl").write_text('{"a": 1}\n')
    (run_record.runs_root(isolated_settings) / "run-1").mkdir(parents=True)
    (run_record.runs_root(isolated_settings) / "run-1" / "train.jsonl").write_text("{}\n")   # never a dataset
    assert page_catalog.datasets(isolated_settings) == [{"path": str(data), "name": "trajectories", "train": 3,
                                                         "validation": 1}]
    with (data / "train.jsonl").open("a") as handle:
        handle.write("\n{}\n")
    assert page_catalog.datasets(isolated_settings)[0]["train"] == 4


# --------------------------------------------------------------------------- #
# The page chat and the runs list
# --------------------------------------------------------------------------- #

def test_the_page_chat_is_the_owners_hidden_and_made_again_when_deleted(services):
    first = page_bridge.page_conversation(services, None)
    assert page_bridge.page_conversation(services, None)["id"] == first["id"]
    assert first["id"] not in [chat["id"] for chat in services.conversations.list_conversations(user_id=None)]
    services.conversations.delete_conversation(first["id"])
    assert page_bridge.page_conversation(services, None)["id"] != first["id"]


def test_the_runs_list_has_status_step_loss_and_rereads_only_what_changed(services, monkeypatch):
    root = run_record.runs_root(services.settings)
    for handle, status in (("old-1", files.FINISHED), ("now-2", files.RUNNING)):
        files.write_json(root / handle / files.RUN, {"status": status, "supervisor_pid": os.getpid()})
        files.write_json(root / handle / files.PROGRESS, {"step": 4, "loss": 1.25, "tokens": 400, "train_wall_s": 8.0})
    (root / "old-1" / files.CHECKPOINTS / "checkpoint-4").mkdir(parents=True)
    rows = page_bridge.run_rows(services)
    assert [row["handle"] for row in rows] == ["old-1", "now-2"]           # newest first: the folder names, reversed
    old = next(row for row in rows if row["handle"] == "old-1")
    assert old["step"] == 4 and old["loss"] == 1.25 and old["checkpoints"] == ["checkpoint-4"] and "results" not in old
    read = []
    from engine.domains.science.mlresearch.training import job_status

    original = job_status.run_status
    monkeypatch.setattr(job_status, "run_status", lambda run_dir, links=True: read.append(run_dir.name) or
                        original(run_dir, links))
    page_bridge.run_rows(services)
    assert read == ["now-2"]                                  # the finished run's files did not change
    assert page_bridge.active_handle(services) == "now-2"
