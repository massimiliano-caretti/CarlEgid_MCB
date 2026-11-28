"""
The cache cleanup frees ONLY into the Trash and ONLY inside its allowed places
(engine/maintenance/cache_cleanup/targets.py, cleanup.py, measure.py):

  - check_target refuses a path outside the item's place, another store, a link (and a linked place), anything in or
    holding a models folder, the data folder, the home folder;
  - free() never deletes: with every unlink / rmtree made to fail the moves still happen (renames into data/trash),
    each one restorable; a forged plan naming a path outside the allowed set moves nothing;
  - the children mode leaves what is in use, the training mode takes only checkpoints / merged / gguf;
  - the plan's token works once and expires; free stops as soon as a turn starts;
  - the measurement counts a hard link once and never follows a link.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.maintenance.cache_cleanup import catalog, cleanup, measure
from engine.maintenance.cache_cleanup.cleanup import Plan
from engine.maintenance.cache_cleanup.targets import check_target, targets
from engine.storage.trash import Trash


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    data = tmp_path / "data"
    for folder in ("cache/summaries", "logs", "files", "training/run1/checkpoints/step-10", "training/run1/adapter",
                   "training/run1/merged"):
        (data / folder).mkdir(parents=True)
    (data / "cache" / "summaries" / "a.json").write_text("cached")
    (data / "files" / "mine.txt").write_text("the user's own")
    (data / "training" / "run1" / "adapter" / "adapter.safetensors").write_text("keep")
    (data / "training" / "run1" / "model-q4.gguf").write_text("gguf")
    (data / "training" / "run1" / "checkpoints" / "step-10" / "w.bin").write_text("ckpt")
    old = time.time() - 7200
    for name in ("old.log", "older.log"):
        (data / "logs" / name).write_text(name)
        os.utime(data / "logs" / name, (old, old))
    for path in (data / "training").rglob("*"):
        os.utime(path, (old, old))
    (data / "logs" / "live.log").write_text("being written")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=data, models_dir=tmp_path / "models"),
                               comfyui=SimpleNamespace(root_dir=tmp_path / "comfy"))
    return settings, data, Trash(data / "trash")


def _place(item_id, settings):
    return catalog.place_of(item_id, settings)


def test_check_target_refuses_everything_outside_the_allowed_set(setup, tmp_path):
    settings, data, _ = setup
    cache = _place("data:cache", settings)
    assert check_target(data / "cache", cache, settings) == ""
    assert check_target(data / "cache" / "summaries", cache, settings) == ""
    assert check_target(data / "files" / "mine.txt", cache, settings)          # another store
    assert check_target(data, cache, settings)                                 # the data folder itself
    assert check_target(Path("/etc/hosts"), cache, settings)
    assert check_target(Path("relative/cache"), cache, settings)
    assert check_target(data / "cache" / "missing", cache, settings)
    (data / "cache" / "escape").symlink_to(data / "files")                    # a link inside a cache
    assert check_target(data / "cache" / "escape", cache, settings)
    assert check_target(Path.home(), _place("comfyui:output", settings), settings)
    assert check_target(data / "cache", _place("hf:hub", settings), settings)  # protected: shown only


def test_a_linked_place_or_a_models_folder_is_refused(setup, tmp_path):
    settings, data, _ = setup
    models = tmp_path / "models"
    (models / "comfy" / "output").mkdir(parents=True)
    (models / "comfy" / "output" / "weights.safetensors").write_text("model")
    settings.comfyui.root_dir = models / "comfy"                              # ComfyUI living in the models folder
    output = _place("comfyui:output", settings)
    assert "models folder" in check_target(output.root, output, settings)
    real = tmp_path / "elsewhere"
    real.mkdir()
    shutil.rmtree(data / "cache")
    (data / "cache").symlink_to(real)                                          # data/cache is a link
    cache = _place("data:cache", settings)
    assert check_target(data / "cache", cache, settings) and targets(cache) == ([], 0)


def test_free_only_moves_into_the_trash(setup, monkeypatch):
    settings, data, trash = setup

    def never(*args, **kwargs):
        raise AssertionError("cache cleanup must never delete")

    monkeypatch.setattr(os, "unlink", never)
    monkeypatch.setattr(os, "remove", never)
    monkeypatch.setattr(shutil, "rmtree", never)
    plan = cleanup.make_plan(["data:cache", "data:logs"], settings)
    assert {path for _, path in plan.moves} == {str(data / "cache"), str(data / "logs" / "old.log"),
                                                str(data / "logs" / "older.log")}
    assert plan.kept == {"data:logs": 1}                                       # live.log is in use
    result = cleanup.free(plan, settings, trash)
    assert len(result["moved"]) == 3 and result["failed"] == [] and result["stopped"] == ""
    assert (data / "cache").is_dir() and not any((data / "cache").iterdir())
    assert (data / "logs" / "live.log").exists() and (data / "files" / "mine.txt").exists()
    entries = trash.list()
    assert {entry["original"] for entry in entries} == {str(data / "cache"), str(data / "logs" / "old.log"),
                                                        str(data / "logs" / "older.log")}
    assert all(entry["source"] == cleanup.SOURCE for entry in entries)
    monkeypatch.undo()
    entry = next(entry for entry in entries if entry["original"].endswith("old.log"))
    trash.restore(entry["id"])
    assert (data / "logs" / "old.log").read_text() == "old.log"


def test_a_forged_plan_outside_the_allowed_set_moves_nothing(setup):
    settings, data, trash = setup
    forged = Plan("t", time.time(), moves=[("data:cache", str(data / "files" / "mine.txt")), ("data:cache", "/etc/hosts"),
                                           ("data:files", str(data / "files")), ("hf:hub", str(data / "cache"))])
    result = cleanup.free(forged, settings, trash)
    assert result["moved"] == [] and len(result["failed"]) == 4
    assert (data / "files" / "mine.txt").exists() and trash.list() == []
    with pytest.raises(ValueError):
        cleanup.make_plan(["data:files"], settings)


def test_training_frees_only_the_regenerable_parts(setup):
    settings, data, _ = setup
    found, kept = targets(_place("data:training", settings))
    run = data / "training" / "run1"
    assert found == sorted([run / "checkpoints", run / "merged", run / "model-q4.gguf"]) and kept == 0
    assert measure.measure_place(_place("data:training", settings)).files == 2


def test_the_token_works_once_and_expires(setup):
    settings, _, _ = setup
    plan = cleanup.make_plan(["data:cache"], settings)
    assert cleanup.take_plan(plan.token) is plan and cleanup.take_plan(plan.token) is None
    late = cleanup.make_plan(["data:cache"], settings)
    assert cleanup.take_plan(late.token, now=time.time() + cleanup.PLAN_TTL_S + 1) is None


def test_free_stops_when_a_turn_starts(setup):
    settings, data, trash = setup
    plan = cleanup.make_plan(["data:logs", "data:cache"], settings)
    answers = iter(["", "A chat turn is running"])
    result = cleanup.free(plan, settings, trash, busy=lambda: next(answers, "busy"))
    assert len(result["moved"]) == 1 and result["stopped"] and result["left"] == 2


def test_busy_reason_sees_turns_and_free_time():
    class Runner:
        def __init__(self, active):
            self.active = active

        def active_conversations(self):
            return self.active

    resting = SimpleNamespace(leisure=SimpleNamespace(running=False))
    playing = SimpleNamespace(leisure=SimpleNamespace(running=True))
    household = SimpleNamespace(selves=lambda: [resting, playing])
    assert cleanup.busy_reason(Runner(["c1"]), SimpleNamespace(household=None, personality=None))
    assert cleanup.busy_reason(Runner([]), SimpleNamespace(household=household))
    assert cleanup.busy_reason(Runner([]), SimpleNamespace(household=None, personality=resting)) == ""


def test_the_measurement_counts_hard_links_once_and_follows_no_link(tmp_path):
    folder = tmp_path / "m"
    folder.mkdir()
    (folder / "a.bin").write_bytes(b"x" * 10000)
    os.link(folder / "a.bin", folder / "b.bin")
    outside = tmp_path / "big"
    outside.mkdir()
    (outside / "huge.bin").write_bytes(b"y" * 200000)
    (folder / "link").symlink_to(outside)
    size = measure.size_of(folder)
    assert size.files == 3 and size.bytes < 200000                             # the link is not walked
    single = measure.size_of(folder / "a.bin")
    assert single.files == 1 and size.bytes < 2 * single.bytes + 8192
    assert measure.size_of(tmp_path / "missing").exists is False
