"""
PC-5.4: the Data step of the guided path (engine/domains/science/mlresearch/training/guided_data.py) with the real
dataset importer on small files (no model, no GPU): a ready folder is checked through its own split files (its
sample and card never read as data), the problems come back as codes with their numbers and the fix the page offers,
a raw file or a dropped upload is prepared into a NEW folder of the training datasets (the source untouched, the
upload's staging copy gone), and the sample read is recorded the way train_lora.py --sample-read does, after which
the folder may train.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.dataset_import import default_root
from engine.domains.science.mlresearch.training import guided_data


def _chat(index: int) -> dict:
    return {"messages": [{"role": "user", "content": f"question number {index} about the weather"},
                         {"role": "assistant", "content": f"answer number {index}: it is sunny"}]}


def _jsonl(path: Path, rows: list, tail: str = "") -> Path:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows) + tail, encoding="utf-8")
    return path


def _codes(result: dict) -> dict[str, dict]:
    return {problem["code"]: problem for problem in result["problems"]}


def test_facts_of_a_missing_path_a_raw_file_and_a_ready_folder(tmp_path):
    assert guided_data.facts("") == {"path": ".", "name": "", "exists": False, "ready": False}
    assert guided_data.facts(tmp_path / "nothing")["exists"] is False
    raw = _jsonl(tmp_path / "raw.jsonl", [_chat(1)])
    assert guided_data.facts(raw) == {"path": str(raw), "name": "raw.jsonl", "exists": True, "kind": "file",
                                      "ready": False}
    folder = tmp_path / "set"
    folder.mkdir()
    _jsonl(folder / "train.jsonl", [_chat(i) for i in range(5)])
    _jsonl(folder / "validation.jsonl", [_chat(9)])
    known = guided_data.facts(folder)
    assert known["ready"] is True and known["train"] == 5 and known["validation"] == 1
    assert known["manifest"] is False and known["has_sample"] is False and known["sample_read"] is False
    assert "manifest.json" in known["unread"]                          # train_lora.py's own refusal, word for word


def test_a_ready_folder_is_checked_through_its_split_files_only(tmp_path):
    folder = tmp_path / "set"
    folder.mkdir()
    rows = [_chat(i) for i in range(30)]
    _jsonl(folder / "train.jsonl", [*rows, rows[0], {"messages": [{"role": "assistant", "content": "alone"}]}],
           tail="not json\n")
    (folder / "sample.md").write_text("# a sample that must never be read as data\n" * 50, encoding="utf-8")
    (folder / "DATASET_CARD.md").write_text("# card\n", encoding="utf-8")
    result = guided_data.check(folder)
    codes = _codes(result)
    assert result["ready"] is True and result["format"] == {"detected": "messages", "kind": "chat"}
    assert result["rows"]["read"] == 32 and result["rows"]["kept"] == 31          # sample.md and the card not read
    assert codes["no_manifest"] == {"code": "no_manifest", "level": "block", "fix": "prepare"}
    assert codes["dropped"]["count"] == 2 and codes["dropped"]["fix"] == "prepare"
    assert {reason["reason"] for reason in codes["dropped"]["reasons"]} == {
        "malformed line: invalid JSON", "role order: the first turn is not the user's"}
    assert codes["duplicates"]["count"] == 1
    assert codes["no_validation"]["level"] == "warn"                    # the folder's own split has none
    assert codes["few_rows"] == {"code": "few_rows", "level": "warn", "fix": "more_data", "count": 31, "wanted": 100}
    assert "not_ready" not in codes and "sample_unread" not in codes
    assert sorted(path.name for path in folder.iterdir()) == ["DATASET_CARD.md", "sample.md", "train.jsonl"]


def test_a_raw_file_needs_preparing_and_text_rows_point_to_the_full_form(tmp_path):
    raw = _jsonl(tmp_path / "alpaca.jsonl", [{"instruction": f"i{i}", "output": f"o{i}"} for i in range(120)])
    result = guided_data.check(raw)
    assert result["ready"] is False and result["format"]["detected"] == "alpaca"
    assert [problem["code"] for problem in result["problems"]] == ["not_ready"]
    text = _jsonl(tmp_path / "text.jsonl", [{"text": f"plain text number {i}"} for i in range(150)])
    assert "text_only" in _codes(guided_data.check(text))
    with pytest.raises(ValueError, match="no such file"):
        guided_data.check(tmp_path / "missing")


def test_problems_of_reads_leakage_and_long_rows_from_the_report():
    report = {"rows": {"kept": 500, "dropped": 0}, "dedupe": {"exact_kept_across_splits": 3},
              "leakage_verdict": "LEAKAGE: records of one split appear in another",
              "tokens": {"over_max_seq_total": 7, "max_seq": 2048}, "format": {"kind": "chat"}}
    known = {"manifest": True, "sample_read": True, "validation": 50}
    codes = _codes({"problems": guided_data.problems_of(report, True, known)})
    assert set(codes) == {"leakage", "long_rows"}
    assert codes["leakage"]["count"] == 3 and codes["long_rows"] == {"code": "long_rows", "level": "info", "fix": "",
                                                                     "count": 7, "max_seq": 2048}
    unread = guided_data.problems_of({"rows": {"kept": 0}}, True, {"manifest": True, "sample_read": False})
    assert [(p["code"], p["fix"]) for p in unread] == [("sample_unread", "read_sample"), ("no_rows", "format")]


def test_prepare_makes_a_new_folder_then_the_sample_read_lets_it_train(isolated_settings, tmp_path):
    raw = _jsonl(tmp_path / "mine.jsonl", [_chat(i) for i in range(40)] + [_chat(0)])
    before = raw.read_bytes()
    made = guided_data.prepare(isolated_settings, raw, "my set")
    folder = Path(made["folder"])
    assert folder.parent == default_root(isolated_settings) and folder.name.startswith("my_set-")
    assert made["cached"] is False and made["summary"]["duplicates_dropped"] == 1
    assert made["summary"]["splits"]["train"] + made["summary"]["splits"]["validation"] == 40
    assert raw.read_bytes() == before                                  # the source is never touched
    known = made["facts"]
    assert known["ready"] and known["manifest"] and known["has_sample"] and known["sample"].strip()
    assert known["sample_read"] is False
    assert "sample_unread" in _codes(guided_data.check(folder))
    confirmed = guided_data.confirm_sample(folder)
    assert len(confirmed["sha256"]) == 64 and confirmed["facts"]["sample_read"] is True
    assert json.loads((folder / "sample_read.json").read_text(encoding="utf-8"))["sample_sha256"] == confirmed["sha256"]
    assert not {"no_manifest", "sample_unread", "not_ready"} & set(_codes(guided_data.check(folder)))
    again = guided_data.prepare(isolated_settings, raw, "my set")
    assert again["cached"] is True and again["folder"] == made["folder"]     # the same import is not redone


def test_a_ready_folder_without_a_manifest_cannot_confirm_and_an_upload_leaves_no_copy(isolated_settings, tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    _jsonl(folder / "train.jsonl", [_chat(i) for i in range(10)])
    with pytest.raises(ValueError, match="prepare the dataset first"):
        guided_data.confirm_sample(folder)
    with pytest.raises(ValueError, match="not a training folder"):
        guided_data.confirm_sample(tmp_path)
    data = "".join(json.dumps(_chat(i)) + "\n" for i in range(12)).encode()
    made = guided_data.prepare_upload(isolated_settings, "../dropped.jsonl", data)
    root = default_root(isolated_settings)
    assert Path(made["folder"]).parent == root and Path(made["folder"]).name.startswith("dropped-")
    assert not [path for path in root.iterdir() if path.name.startswith(".upload-")]
    with pytest.raises(ValueError, match="not a dataset"):
        guided_data.prepare_upload(isolated_settings, "model.safetensors", b"x")
