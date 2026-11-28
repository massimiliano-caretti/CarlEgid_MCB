"""
Data, consent and privacy of the trajectory export (scripts/training/export_trajectories.py with trajectory_filters,
trajectory_dataset, frozen_holdout; decision D110) on a fixture database: planted personal data masked and counted,
sensitive / security / bench turns left out, near duplicates across the split removed, the consent recorded per
export, the frozen evaluation set written once and never trained on, the dataset version tied to the data.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path

import pytest

from tests.support.script_folders import add_script_folders
from tests.support.trajectory_fixture import Fixture

add_script_folders("training")
exporter = importlib.import_module("export_trajectories")
frozen_holdout = importlib.import_module("frozen_holdout")
dataset = importlib.import_module("trajectory_dataset")
filters = importlib.import_module("trajectory_filters")

BENCH_PROMPT = "The tests in test_mathutils.py fail. Find the bug in mathutils.py, fix it and check the tests pass."
IBAN_OK = "IT60 X054 2811 1010 0000 0123 456"
FISCAL = "RSSMRA85T10A562S"


@pytest.fixture()
def fixture(tmp_path):
    built = Fixture(tmp_path)
    yield built
    built.db.close()


@pytest.fixture()
def bench_dir(tmp_path):
    task = tmp_path / "bench" / "tasks" / "01_off_by_one"
    task.mkdir(parents=True)
    (task / "task.yaml").write_text(f"title: Off by one\nprompt: {BENCH_PROMPT}\ncheck: pytest\n", encoding="utf-8")
    return tmp_path / "bench"


def distinct(index: int) -> str:
    return " ".join(hashlib.sha256(f"{index}-{part}".encode()).hexdigest() for part in range(8))


def collect(fixture, bench_dir=None, **options):
    return exporter.collect(fixture.data_dir / "chat_history.sqlite3", fixture.data_dir,
                            exporter.ExportOptions(bench_dir=str(bench_dir) if bench_dir else None, **options))


def run_cli(fixture, out: Path, *extra: str) -> int:
    return exporter.main(["--opt-in", "--database", str(fixture.data_dir / "chat_history.sqlite3"),
                          "--data-dir", str(fixture.data_dir), "--out", str(out), *extra])


def exported_text(out: Path) -> str:
    return (out / "train.jsonl").read_text(encoding="utf-8") + (out / "validation.jsonl").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Personal data (c)
# --------------------------------------------------------------------------- #

def test_planted_personal_data_is_masked_and_counted_in_the_manifest(fixture, tmp_path):
    with fixture.db.transaction() as conn:
        conn.execute("INSERT INTO contacts (id, name, email, created_at) VALUES ('c1', 'Giulia Verdi', 'g@x.it', '2026')")
        conn.execute("INSERT INTO memories (id, name, type, description, content, created_at, updated_at) VALUES "
                     "('m1', 'user-name', 'user', 'who the user is', 'The user''s name is Massimo Neri.', '2026', '2026')")
    fixture.turn(request=f"Mail giulia.verdi@studio.it or call +39 333 123 4567; pay {IBAN_OK}, CF {FISCAL}. "
                         "Massimo Neri and Giulia Verdi review it.")
    out = tmp_path / "out"
    assert run_cli(fixture, out) == 0
    text = exported_text(out)
    for planted in ("giulia.verdi@studio.it", "333 123 4567", "IT60 X054", FISCAL, "Massimo", "Giulia", "Verdi"):
        assert planted not in text
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["pii_masked"] == {"e-mail": 1, "phone": 1, "IBAN": 1, "fiscal code": 1, "name": 2}
    assert manifest["consent"]["counts"]["pii_masked"] == manifest["pii_masked"]


def test_the_sample_is_written_on_the_first_export_and_on_request(fixture, tmp_path, capsys):
    fixture.turn()
    out = tmp_path / "out"
    assert run_cli(fixture, out) == 0
    assert (out / "sample.md").is_file() and "Read it before the first training" in (out / "sample.md").read_text()
    (out / "sample.md").unlink()
    assert run_cli(fixture, out) == 0 and not (out / "sample.md").exists()      # not the first export any more
    assert run_cli(fixture, out, "--sample", "1") == 0 and (out / "sample.md").is_file()
    assert run_cli(fixture, tmp_path / "dry", "--dry-run", "--sample", "1") == 0
    assert not (tmp_path / "dry").exists() and "# Sample of the export" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# Exclusions (b)
# --------------------------------------------------------------------------- #

def test_sensitive_chats_and_security_findings_are_left_out(fixture):
    marked = fixture.turn(request="fix the parser")
    with fixture.db.transaction() as conn:
        conn.execute("INSERT INTO sensitive_chats (conversation_id, categories, sources, updated_at) VALUES "
                     "(?, '[\"health\"]', '[]', '2026')", (marked["chat"]["id"],))
    psych = fixture.turn(request="fix the scale importer")
    fixture.chats.add_message(psych["chat"]["id"], "tool", "PHQ-9: 12", tool_call_id="p1", tool_name="psych_scale",
                              tool_ok=True)
    fixture.turn(request="fix the login", verification={"summary": {"tests_status": "passed"},
                                                         "findings": [{"kind": "insecure_code", "blocking": False}]})
    fixture.turn(request="fix the average", tool_output=distinct(1))
    result = collect(fixture)
    assert result.excluded == {"sensitive_chat": 2, "security_findings": 1} and len(result.examples) == 1


def test_the_sensitive_agents_tools_are_found_without_importing_them():
    names = filters.sensitive_tool_names()
    assert names["psych_scale"] == "psychology" and names["health_labs"] == "health"
    assert names["fin_tax"] == "financial" and names["legal_letter"] == "legal" and names["sec_audit"] == "security"


@pytest.mark.parametrize("request_text", [
    BENCH_PROMPT,                                                          # the prompt itself (hash)
    "  " + BENCH_PROMPT.upper().replace(" ", "   ") + " ",                 # normalised: same hash
    f"Please: {BENCH_PROMPT} Thanks",                                      # the prompt inside the request
    "Run the bench task 01_off_by_one again",                              # the task id
])
def test_bench_tasks_are_left_out_by_id_and_by_content(fixture, bench_dir, request_text):
    fixture.turn(request=request_text)
    result = collect(fixture, bench_dir)
    assert result.examples == [] and result.excluded == {"bench_task": 1}


def test_the_bench_reference_lists_the_tasks_with_their_hash(bench_dir):
    index = filters.BenchIndex.load(bench_dir)
    spec = (bench_dir / "tasks" / "01_off_by_one" / "task.yaml").read_bytes()
    assert index.reference() == [{"key": "01_off_by_one", "task_yaml_sha256": hashlib.sha256(spec).hexdigest()}]


# --------------------------------------------------------------------------- #
# Near duplicates across the split (d)
# --------------------------------------------------------------------------- #

def test_a_near_duplicate_across_the_split_is_removed_and_counted(fixture, tmp_path, monkeypatch):
    first = fixture.turn(request="fix the median", tool_output=distinct(1))
    copy = fixture.turn(request="fix the median please", tool_output=distinct(1))       # near-identical chat
    fixture.turn(request="fix the mode", tool_output=distinct(2))
    validation = {copy["chat"]["id"]}
    monkeypatch.setattr(exporter, "is_validation", lambda chat, share, seed: chat in validation)
    result = collect(fixture)
    assert result.leaks_removed["train / validation"] == {"exact": 0, "near": 1}
    assert [e["meta"]["validation"] for e in result.examples] == [False, False]
    out = tmp_path / "out"
    manifest = exporter.write_export(result, out, exporter.ExportOptions(), fixture.data_dir / "db")
    assert manifest["leaks_removed"]["train / validation"]["near"] == 1 and manifest["validation"] == 0
    original = hashlib.sha256(first["chat"]["id"].encode()).hexdigest()[:12]
    assert original in {e["meta"]["conversation"] for e in result.examples}    # the train side keeps the original


def test_drop_leaks_removes_every_leaking_candidate_beyond_the_reported_examples():
    def example(text):
        return {"messages": [{"role": "user", "content": text}]}

    reference = [example(distinct(index)) for index in range(15)]
    candidates = [example(distinct(index) + " x") for index in range(15)] + [example(distinct(99))]
    kept, removed = dataset.drop_leaks(reference, candidates)
    assert removed == {"exact": 0, "near": 15} and kept == [candidates[-1]]


# --------------------------------------------------------------------------- #
# Consent, card and version (a, e)
# --------------------------------------------------------------------------- #

def test_without_opt_in_nothing_is_written(fixture, tmp_path):
    fixture.turn()
    out = tmp_path / "out"
    assert exporter.main(["--database", str(fixture.data_dir / "chat_history.sqlite3"), "--data-dir",
                          str(fixture.data_dir), "--out", str(out)]) == 2
    assert not out.exists() and not (fixture.data_dir / "training").exists()


def test_the_consent_is_recorded_per_export_with_date_what_and_counts(fixture, tmp_path):
    fixture.turn()
    out = tmp_path / "out"
    assert run_cli(fixture, out) == 0 and run_cli(fixture, out) == 0
    records = [json.loads(line) for line in (out / "consents.jsonl").read_text().splitlines()]
    assert len(records) == 2 and all(r["opt_in"] and r["at"] and "coding turns" in r["what"] for r in records)
    assert records[0]["counts"]["train"] + records[0]["counts"]["validation"] == 1
    assert (out / "consents.jsonl").stat().st_mode & 0o077 == 0


def test_the_card_lists_sources_filters_counts_licence_and_file_hashes(fixture, tmp_path):
    fixture.turn()
    out = tmp_path / "out"
    assert run_cli(fixture, out) == 0
    card = (out / "DATASET_CARD.md").read_text()
    manifest = json.loads((out / "manifest.json").read_text())
    assert "The owner's own data" in card and "## Sources" in card and "## Filters" in card and "## Counts" in card
    for name in ("train.jsonl", "validation.jsonl", "sample.md"):
        assert dataset.file_sha256(out / name) == manifest["files"][name] and manifest["files"][name] in card
    assert manifest["dataset_version"] in card


def test_the_dataset_version_changes_with_the_data_and_only_with_it(fixture, tmp_path):
    fixture.turn(tool_output=distinct(1))
    out = tmp_path / "out"
    assert run_cli(fixture, out) == 0
    first = json.loads((out / "manifest.json").read_text())["dataset_version"]
    assert run_cli(fixture, out) == 0
    assert json.loads((out / "manifest.json").read_text())["dataset_version"] == first
    fixture.turn(request="another fix", tool_output=distinct(2))
    assert run_cli(fixture, out) == 0
    second = json.loads((out / "manifest.json").read_text())["dataset_version"]
    assert second != first and second == dataset.dataset_version(out)


# --------------------------------------------------------------------------- #
# Frozen evaluation set (f)
# --------------------------------------------------------------------------- #

def test_the_frozen_set_is_written_once_never_overwritten_and_never_trained_on(fixture, tmp_path, bench_dir):
    for index in range(24):
        fixture.turn(request=f"fix number {index}", tool_output=distinct(index))
    out, frozen = tmp_path / "out", tmp_path / "frozen"
    assert run_cli(fixture, out, "--frozen-dir", str(frozen), "--holdout-share", "0.5", "--bench-dir", str(bench_dir)) == 0
    held = frozen_holdout.FrozenSet.load(frozen)
    assert held is not None and 0 < len(held.examples) < 24 and held.manifest["bench"][0]["key"] == "01_off_by_one"
    before = {name: (frozen / name).read_bytes() for name in ("holdout.jsonl", "frozen.json")}
    trained = [json.loads(line) for line in exported_text(out).splitlines()]
    assert len(trained) + len(held.examples) == 24
    assert not {e["meta"]["conversation"] for e in trained} & held.chats
    assert not {e["meta"]["sha256"] for e in trained} & held.digests

    assert run_cli(fixture, out, "--frozen-dir", str(frozen), "--holdout-share", "0.5", "--bench-dir", str(bench_dir)) == 0
    assert {name: (frozen / name).read_bytes() for name in before} == before          # untouched
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["excluded"]["frozen_evaluation"] == len(held.examples)
    assert manifest["frozen_evaluation"]["status"].startswith("kept")
    assert len(exported_text(out).splitlines()) == len(trained)
    with pytest.raises(frozen_holdout.FrozenSetExists):
        frozen_holdout.write_frozen_set(frozen, trained, [])
    assert {name: (frozen / name).read_bytes() for name in before} == before


def test_no_frozen_set_while_there_are_few_chats(fixture, tmp_path):
    fixture.turn()
    assert run_cli(fixture, tmp_path / "out", "--frozen-dir", str(tmp_path / "frozen")) == 0
    assert not (tmp_path / "frozen").exists()
    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text())
    assert manifest["frozen_evaluation"]["status"] == "not written yet"
