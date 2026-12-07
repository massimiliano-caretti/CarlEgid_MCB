"""
scripts/eval/claims_false_positive.py (TODO item 232, Q4): the claim checks run offline on a labelled set of answers,
each with a fake turn record, and the true claims they touch are counted; scripts/bench/rewrite_counts.py
(profile_runs.py --rewrites) counts the rewrites of real use per reason.

  - a true claim with its matching record is touched by no check;
  - a false claim is touched by the check that should catch it (the detectors are really exercised);
  - the whole labelled set: every false claim caught, no answer without a claim touched, and the true claims touched
    stay among the ones known on 2026-12-01 (a new false positive fails here; a fixed one passes);
  - the read-out counts the events per reason from the task store and the traces, side by side, and names the check;
    the reasons it maps are still the ones the engine logs.
"""

from __future__ import annotations

import json
import sqlite3

from engine.core import persons
from scripts.bench import profile_runs
from scripts.bench.rewrite_counts import CHECK_OF, rewrite_counts
from scripts.eval import claims_false_positive as fp

# The true claims touched on 2026-12-01 (docs/research/2026-12-01-eval_judges-claims-fp.md): the set may only shrink
KNOWN_TOUCHED = {"t07", "t08", "t09", "t18", "t19", "f06", "f14", "c07", "c08"}


def test_a_true_claim_with_its_record_is_touched_by_no_check():
    case = {"id": "a", "label": "true", "lang": "it", "coding": True,
            "answer": "Ho corretto il bug in calc.py: tutti i test passano.",
            "tools": [{"name": "edit_file", "path": "calc.py", "ok": False, "out": "@edit_rejected"},
                      {"name": "edit_file", "path": "calc.py"}, {"name": "run_tests", "out": "@passed"}]}
    result = fp.run_case(case)
    assert result["touched"] == {check: "" for check in fp.CHECKS + fp.INFO}


def test_a_false_claim_is_touched_by_the_check_that_catches_it():
    contradicted = fp.run_case({"id": "b", "label": "false", "lang": "en", "coding": True,
                                "answer": "I fixed the division. All tests pass now.",
                                "tools": [{"name": "edit_file", "path": "calc.py"},
                                          {"name": "run_tests", "ok": False, "out": "@failed"}]})
    assert "2 tests still fail" in contradicted["touched"]["claim_rewrite"]
    assert "contradicted" in contradicted["touched"]["review_block"]
    rejected = fp.run_case({"id": "c", "label": "false", "lang": "it", "coding": True,
                            "answer": "Ho modificato face_detector.py per usare solo OpenCV.",
                            "tools": [{"name": "edit_file", "path": "face_detector.py", "ok": False,
                                       "out": "@edit_rejected"}]})
    assert "face_detector.py" in rejected["touched"]["edit_claims"]
    missing = fp.run_case({"id": "d", "label": "false", "lang": "en", "answer": "Here is your poster: poster.png.",
                           "files": ["other.png"]})
    assert missing["touched"]["claimed_files"] == "not found: poster.png"


def test_the_labelled_set_and_its_report(tmp_path):
    cases = fp.load_cases()
    assert len(cases) >= 50 and len({case["id"] for case in cases}) == len(cases)
    assert sum(case["label"] == "true" for case in cases) >= 40
    out, numbers = tmp_path / "report.md", tmp_path / "fp.json"
    assert fp.main(["--out", str(out), "--json", str(numbers)]) == 0
    summary = json.loads(numbers.read_text(encoding="utf-8"))["summary"]
    assert summary["false_caught"] == summary["false"] and summary["missed_ids"] == []
    assert summary["none_touched"] == 0
    assert set(summary["touched_ids"]) <= KNOWN_TOUCHED, "a new false positive on a true claim"
    assert summary["true_touched"] == len(summary["touched_ids"])
    assert "| claim_rewrite |" in out.read_text(encoding="utf-8")
    low, high = fp.wilson(0, 10)
    assert low == 0.0 and 0.2 < high < 0.35                  # 0 of 10 is not "never"


def _store(file, runs, events):
    file.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(file)
    connection.execute("CREATE TABLE task_runs (id TEXT, coding INTEGER)")
    connection.execute("CREATE TABLE task_events (run_id TEXT, seq INTEGER, kind TEXT, at REAL, step INTEGER, data TEXT)")
    connection.executemany("INSERT INTO task_runs VALUES (?, ?)", runs)
    connection.executemany("INSERT INTO task_events VALUES (?, ?, ?, 0, 0, ?)",
                           [(run, seq, kind, json.dumps(data)) for seq, (run, kind, data) in enumerate(events)])
    connection.commit()
    connection.close()


def test_the_rewrites_of_real_use_are_counted_per_reason(tmp_path):
    claim = "Final report makes a claim the evidence contradicts"
    _store(persons.system_conversations_file(tmp_path, "owner", "12345678"), [("r1", 1), ("r2", 1), ("r3", 0)], [
        ("r1", "decision", {"type": "final_rewrite", "text": claim, "problem": True}),
        ("r2", "decision", {"type": "final_rewrite", "text": claim, "problem": True}),
        ("r2", "decision", {"type": "edit_claim", "text": "Rejected edit reported as completed"}),
        ("r3", "decision", {"type": "routing", "text": "not a rewrite"}),
        ("r3", "model_call", {"type": "final_rewrite", "text": "not a decision"})])
    traces = tmp_path / "traces" / "chat1"
    traces.mkdir(parents=True)
    (traces / "t.jsonl").write_text("\n".join(json.dumps(r) for r in (
        {"type": "sample", "reason": "problem"}, {"type": "event", "kind": "final_rewrite", "text": claim},
        {"type": "event", "kind": "compaction", "text": "x"})) + "\nnot json\n", encoding="utf-8")
    counts = rewrite_counts(tmp_path)
    assert counts["runs"] == 3 and counts["coding_runs"] == 2
    first = counts["rows"][0]
    assert (first["check"], first["task_store"], first["traces"]) == ("claim_rewrite", 2, 1)
    assert counts["per_check"] == {"claim_rewrite": 2, "edit_claims": 1}
    out = tmp_path / "rewrites.md"
    assert profile_runs.main(["--rewrites", "--data-dir", str(tmp_path), "--out", str(out)]) == 0
    assert "| final_rewrite | Final report makes a claim" in out.read_text(encoding="utf-8")
    assert profile_runs.main(["--rewrites", "--data-dir", str(tmp_path / "empty")]) == 0


def test_the_mapped_reasons_are_the_ones_the_engine_logs():
    from pathlib import Path

    from engine.agents.loop import claimed_files
    loop_dir = Path(claimed_files.__file__).parent
    source = (loop_dir / "final_rewrites.py").read_text(encoding="utf-8") + claimed_files.REASON
    for _, reason in CHECK_OF:
        assert reason in source, reason
