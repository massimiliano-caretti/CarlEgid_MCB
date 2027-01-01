"""
CA-6: LlamaFactory's dataset_info.json read as an import (engine/domains/science/mlresearch/dataset_import/
llamafactory.py, the importer's sharegpt tags and alpaca history). Its alpaca layout (defaults, renamed columns,
history), its sharegpt layout with other turn keys, speaker names and a system column, and its OpenAI layout (role /
content tags) become the same chat examples as any other import; the CLI takes --dataset-info and --dataset and
lists the names without --dataset. Remote sources, ranking pairs, KTO labels, images and a file_name leaving the
folder are refused by name; options keep the import key of before when no tag is given.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.dataset_import import ImportOptions, ImportOptionsError, import_dataset
from engine.domains.science.mlresearch.dataset_import import llamafactory

ROOT = Path(__file__).resolve().parents[5]


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows), encoding="utf-8")


def _examples(folder: Path) -> list[list[dict]]:
    rows = [json.loads(line) for name in ("train.jsonl", "validation.jsonl")
            for line in (folder / name).read_text(encoding="utf-8").splitlines()]
    return [row["messages"] for row in sorted(rows, key=lambda r: int(r["id"].split(":")[1]))]


@pytest.fixture
def data(tmp_path) -> Path:
    folder = tmp_path / "data"
    _write(folder / "alpaca_demo.json", [{"instruction": f"Add {i} and 1", "input": "", "output": str(i + 1),
                                          "history": [["Hi", "Hello"]] if i == 0 else []} for i in range(6)])
    _write(folder / "renamed.json", [{"q": f"Question {i}", "a": f"Answer {i}", "sys": "Be brief."} for i in range(4)])
    _write(folder / "glaive.json", [{"chat": [{"speaker": "person", "text": f"Weather {i}?"},
                                               {"speaker": "bot", "text": f"Sunny {i}."}], "prompt": "You forecast."}
                                     for i in range(4)])
    _write(folder / "openai.json", [{"messages": [{"role": "user", "content": f"Ping {i}"},
                                                  {"role": "assistant", "content": f"Pong {i}"}]} for i in range(4)])
    (folder / "dataset_info.json").write_text(json.dumps({
        "alpaca_demo": {"file_name": "alpaca_demo.json"},
        "renamed": {"file_name": "renamed.json", "columns": {"prompt": "q", "response": "a", "system": "sys"}},
        "glaive": {"file_name": "glaive.json", "formatting": "sharegpt",
                   "columns": {"messages": "chat", "system": "prompt"},
                   "tags": {"role_tag": "speaker", "content_tag": "text", "user_tag": "person", "assistant_tag": "bot"}},
        "openai": {"file_name": "openai.json", "formatting": "sharegpt", "columns": {"messages": "messages"},
                   "tags": {"role_tag": "role", "content_tag": "content", "user_tag": "user",
                            "assistant_tag": "assistant", "system_tag": "system"}},
        "remote": {"hf_hub_url": "someone/some-dataset"},
        "pairs": {"file_name": "alpaca_demo.json", "ranking": True,
                  "columns": {"prompt": "instruction", "chosen": "c", "rejected": "r"}},
        "pictures": {"file_name": "alpaca_demo.json", "formatting": "sharegpt", "columns": {"images": "images"}},
        "outside": {"file_name": "../secret.json"},
    }), encoding="utf-8")
    _write(tmp_path / "secret.json", [{"instruction": "x", "output": "y"}])
    return folder


def _import(folder: Path, name: str, root: Path):
    files, fields = llamafactory.read_entry(folder, name)
    return import_dataset(files[0], ImportOptions(validation_ratio=0, **fields), root=root)


def test_alpaca_entries_with_defaults_renamed_columns_and_history(data, tmp_path):
    examples = _examples(_import(data, "alpaca_demo", tmp_path / "out").folder)
    assert examples[0] == [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"},
                           {"role": "user", "content": "Add 0 and 1"}, {"role": "assistant", "content": "1"}]
    assert examples[1] == [{"role": "user", "content": "Add 1 and 1"}, {"role": "assistant", "content": "2"}]
    renamed = _examples(_import(data, "renamed", tmp_path / "out").folder)
    assert renamed[0] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Question 0"},
                          {"role": "assistant", "content": "Answer 0"}]


def test_sharegpt_entries_with_their_tags_and_the_openai_layout(data, tmp_path):
    glaive = _examples(_import(data, "glaive", tmp_path / "out").folder)
    assert glaive[0] == [{"role": "system", "content": "You forecast."}, {"role": "user", "content": "Weather 0?"},
                         {"role": "assistant", "content": "Sunny 0."}]
    openai = _examples(_import(data, "openai", tmp_path / "out").folder)
    assert openai[2] == [{"role": "user", "content": "Ping 2"}, {"role": "assistant", "content": "Pong 2"}]


def test_what_is_not_imported_is_named(data):
    problems = {row["name"]: row["problem"] for row in llamafactory.entries(data / "dataset_info.json")}
    assert problems["alpaca_demo"] == problems["glaive"] == ""
    assert "remote source" in problems["remote"] and "ranking" in problems["pairs"]
    assert "images" in problems["pictures"]
    for name, words in (("remote", "nothing is downloaded"), ("outside", "leaves the folder"), ("nope", "no dataset")):
        with pytest.raises(ValueError, match=words):
            llamafactory.read_entry(data, name)


def test_tags_are_checked_and_keep_the_old_import_key():
    assert "tags" not in ImportOptions().to_dict()                       # the same cache key as before CA-6
    with pytest.raises(ImportOptionsError, match="sharegpt"):
        ImportOptions(format="alpaca", tags={"role_tag": "from"}).check()
    with pytest.raises(ImportOptionsError, match="unknown: speaker"):
        ImportOptions(format="sharegpt", tags={"speaker": "x"}).check()


def test_the_cli_lists_and_imports(data, tmp_path, capsys):
    sys.path.insert(0, str(ROOT / "scripts" / "training"))
    import import_dataset as cli

    assert cli.main(["--dataset-info", str(data)]) == 0
    listed = capsys.readouterr().out
    assert "alpaca_demo: alpaca alpaca_demo.json" in listed and "pairs: alpaca" in listed and "not imported" in listed
    out = tmp_path / "glaive-folder"
    assert cli.main(["--dataset-info", str(data), "--dataset", "glaive", "--out", str(out), "--root",
                     str(tmp_path / "root"), "--validation-ratio", "0"]) == 0
    assert _examples(out)[0][1] == {"role": "user", "content": "Weather 0?"}
