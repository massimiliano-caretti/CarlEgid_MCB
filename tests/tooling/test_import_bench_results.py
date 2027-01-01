"""scripts/bench/import_bench_results.py: coding-bench rows measured in another copy brought into data/bench (only the
chosen labels / runs, appended once: a second run adds nothing; run folders copied only where none exists; --dry-run
writes nothing)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "bench"))

from scripts.bench import import_bench_results as importer  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "coding_bench" / "results.jsonl"


def source(tmp_path: Path, name: str, label: str) -> Path:
    folder = tmp_path / name
    (folder / "runs").mkdir(parents=True)
    rows = [line for line in FIXTURE.read_text(encoding="utf-8").splitlines() if json.loads(line)["label"] == label]
    (folder / "results.jsonl").write_text("\n".join(rows) + "\n" + json.dumps({"label": "other", "run": "x"}) + "\n",
                                          encoding="utf-8")
    run = json.loads(rows[0])["run"]
    (folder / "runs" / run).mkdir()
    (folder / "runs" / run / "summary.md").write_text(f"run {run}\n", encoding="utf-8")
    return folder / "results.jsonl"


def test_the_chosen_runs_are_appended_once_with_their_folders(tmp_path, capsys):
    first, second = source(tmp_path, "a", "baseline-0621m"), source(tmp_path, "b", "moe35b-gm")
    live = tmp_path / "data" / "bench"
    live.mkdir(parents=True)
    (live / "results.jsonl").write_text(json.dumps({"label": "mine", "run": "20261101_000000"}) + "\n")
    (live / "runs" / "20261208_111516").mkdir(parents=True)                       # already there: never touched
    arguments = [str(first), str(second), "--label", "baseline-0621m", "--label", "moe35b-gm", "--to", str(live),
                 "--with-run-folders"]
    assert importer.main([*arguments, "--dry-run"]) == 0
    assert len((live / "results.jsonl").read_text().splitlines()) == 1 and not (live / "runs" / "20261207_130516").exists()
    assert "Would add 64 row(s)" in capsys.readouterr().out
    assert importer.main(arguments) == 0
    out = capsys.readouterr().out
    lines = (live / "results.jsonl").read_text().splitlines()
    assert len(lines) == 65 and json.loads(lines[0])["label"] == "mine"                 # appended after its own rows
    assert {json.loads(line)["label"] for line in lines[1:]} == {"baseline-0621m", "moe35b-gm"}
    assert "qwen3.5:9b: 11/28 passed, 7 false done, median 550 s" in out
    assert "qwen3.6-35b-a3b: 25/28 passed, 2 false done, median 294 s" in out
    assert (live / "runs" / "20261207_130516" / "summary.md").is_file()
    assert not any((live / "runs" / "20261208_111516").iterdir())
    assert importer.main(arguments) == 0                                                # twice: nothing new
    assert len((live / "results.jsonl").read_text().splitlines()) == 65
    assert "nothing new" in capsys.readouterr().out


def test_a_missing_source_changes_nothing(tmp_path, capsys):
    assert importer.main([str(tmp_path / "none.jsonl"), "--to", str(tmp_path / "bench")]) == 2
    assert not (tmp_path / "bench").exists()
