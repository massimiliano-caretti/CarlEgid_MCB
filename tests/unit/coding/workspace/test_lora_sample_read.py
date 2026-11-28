"""
I213 F1: train_lora.py trains only on an export whose sample the owner read. The export writes sample.md; the owner
confirms it (--sample-read records its sha256); --train refuses before that, and again when a new export wrote a new
sample; the dry run says what is missing. A folder no export wrote is refused too.
"""

from __future__ import annotations

import importlib
import json

import pytest

from tests.support.script_folders import add_script_folders
from tests.support.trajectory_fixture import Fixture
from tests.unit.coding.workspace.test_lora_training import FULL_ENV, distinct_text, gpu, make_model_folder

add_script_folders("training")
exporter = importlib.import_module("export_trajectories")
trainer = importlib.import_module("train_lora")
dataset = importlib.import_module("trajectory_dataset")

pytestmark = pytest.mark.single_file_db


@pytest.fixture()
def exported(tmp_path):
    built = Fixture(tmp_path)
    for index in range(6):
        built.turn(tool_output=distinct_text(index))
    out = tmp_path / "export"
    database = str(built.data_dir / "chat_history.sqlite3")

    def export(sample: int | None = None) -> None:
        extra = ["--sample", str(sample)] if sample is not None else []
        assert exporter.main(["--opt-in", "--database", database, "--data-dir", str(built.data_dir),
                              "--out", str(out), *extra]) == 0
    export()
    yield out, export
    built.db.close()


def _train(tmp_path, data, monkeypatch) -> tuple[int, list]:
    started = []
    monkeypatch.setattr(trainer, "supervise_run", lambda run_dir, job: started.append(run_dir) or 0)
    base = tmp_path / "base" if (tmp_path / "base").exists() else make_model_folder(tmp_path / "base")
    code = trainer.main(["--base-model", str(base), "--data", str(data), "--out", str(tmp_path / "run"), "--train"],
                        hardware=gpu(20000), env=FULL_ENV)
    return code, started


def test_training_waits_until_the_sample_is_confirmed_read(exported, tmp_path, monkeypatch, capsys):
    out, _ = exported
    assert (out / dataset.SAMPLE).is_file() and "never confirmed" in dataset.sample_unread(out)
    code, started = _train(tmp_path, out, monkeypatch)
    assert code == 2 and started == [] and "Not trained" in capsys.readouterr().err

    assert trainer.main(["--data", str(out), "--sample-read"]) == 0
    record = json.loads((out / dataset.SAMPLE_READ).read_text())
    assert record["sample_sha256"] == dataset.file_sha256(out / dataset.SAMPLE)
    assert dataset.sample_unread(out) == ""
    code, started = _train(tmp_path, out, monkeypatch)
    assert code == 0 and len(started) == 1


def test_a_new_sample_must_be_read_again_and_no_sample_keeps_the_confirmation(exported):
    out, export = exported
    trainer.main(["--data", str(out), "--sample-read"])
    export(sample=0)                                   # a later export without a sample: the earlier one was read
    assert dataset.sample_unread(out) == ""
    (out / dataset.SAMPLE).write_text("other examples")
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["files"][dataset.SAMPLE] = dataset.file_sha256(out / dataset.SAMPLE)
    (out / "manifest.json").write_text(json.dumps(manifest))
    assert "new sample" in dataset.sample_unread(out)


def test_the_dry_run_says_what_is_missing_and_a_folder_no_export_wrote_is_refused(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    data.mkdir()
    (data / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "x" * 400}]}) + "\n")
    assert trainer.main(["--base-model", str(make_model_folder(tmp_path / "base")), "--data", str(data)],
                        hardware=gpu(20000), env=FULL_ENV) == 0
    assert "Before --train" in capsys.readouterr().out
    code, started = _train(tmp_path, data, monkeypatch)
    assert code == 2 and started == [] and "no manifest.json" in capsys.readouterr().err
    assert trainer.main(["--data", str(data), "--sample-read"]) == 2   # nothing to confirm
