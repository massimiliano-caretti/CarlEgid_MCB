"""
The release gate of the evaluation lab (LAB-1, engine/agents/lab/gate.py): scripted cases through the real ChatRunner
with the scripted model (no model, no GPU), compared with their baselines by code; a lost case blocks, a pinned SG-4
case (model-dependent) is listed "needs a live run", never blocking.
"""

from __future__ import annotations

from engine.agents.lab import gate
from engine.agents.lab import scripted as sc
from engine.agents.replay.records import ReplayFiles, append_line
from tests.unit.agents.lab.lab_cases import TEXT_CASE, WRITE_CASE, case, recorded, run_gate


def test_a_scripted_case_records_its_baseline_and_passes_again(services):
    text, write = recorded(services, TEXT_CASE, WRITE_CASE)
    assert text["baseline"]["answer"] == "Paris is the capital of France."
    assert write["baseline"]["status"] == "finished"
    assert [t["name"] for t in write["baseline"]["tools"]] == ["write_file", "read_file"]
    assert all(t["ok"] for t in write["baseline"]["tools"]) and write["baseline"][gate.OVERRUN_KEY] == 0
    assert not set(gate.VOLATILE) & set(text["baseline"])
    results = run_gate(services, [text, write])
    assert [r["passed"] for r in results] == [True, True], results
    assert all(r["verified"] and r["verdict"] == "same" and not r["skipped"] for r in results)
    report = gate.report(results, [], [], run_id="g1", started_at="now", seconds=1.0)
    assert report["ok"] and report["lost"] == [] and report["deterministic"]["verified"] == 2


def test_a_lost_case_blocks_and_says_which_dimension(services):
    (write,) = recorded(services, WRITE_CASE)
    # The same replies now meet a refused write: the code path changed, the result is worse
    broken = case(write, deny=["write_file"])
    services.permissions.set_policy("write_file", "ask")
    results = run_gate(services, [broken], previous={"write-and-read": {"passed": True}})
    (row,) = results
    assert not row["passed"] and row["regression"] and row["verdict"] == "worse"
    assert "tools" in row["worse_dimensions"] or "problems" in row["worse_dimensions"]
    report = gate.report(results, [], [], run_id="g2", started_at="now", seconds=1.0)
    assert not report["ok"] and report["lost"][0]["case_id"] == "write-and-read" and report["lost"][0]["regression"]


def test_a_script_the_engine_outgrows_is_lost(services):
    (text,) = recorded(services, TEXT_CASE)
    shorter = case(text, script=[])                     # the engine asks once, the script foresaw no reply
    shorter["script"] = [{"content": "Paris is the capital of France."}]
    shorter["baseline"] = {**text["baseline"], gate.OVERRUN_KEY: 1}
    (row,) = run_gate(services, [shorter])
    assert not row["passed"] and "times compared with the script" in row["error"]


def test_model_dependent_cases_are_listed_not_blocking_and_missing_tools_skip(services):
    (text,) = recorded(services, TEXT_CASE)
    files = ReplayFiles(services.settings.paths.data_dir, None)
    append_line(files.cases_file, {"format": 1, "id": "live1", "user_id": None, "title": "Draw a goldfish",
                                   "expect": "not_worse", "source": {"request": "Draw a goldfish", "model": "qwen3.5:9b"},
                                   "baseline": {}})
    append_line(files.results_file, {"case_id": "live1", "passed": True, "verified": False, "started_at": "yesterday"})
    odd = case(TEXT_CASE, id="odd-tool", script=[{"tool_calls": [{"name": "no_such_tool", "arguments": {}}]}],
               baseline={"status": "finished"})
    unrecorded = case(TEXT_CASE, id="unrecorded")
    results = run_gate(services, [text, odd, unrecorded])
    live = gate.live_cases(files)
    report = gate.report(results, live, [], run_id="g3", started_at="now", seconds=1.0)
    assert report["ok"], report["lost"]
    assert {s["case_id"]: s["reason"] for s in report["skipped"]} == {"odd-tool": gate.SKIP_TOOL,
                                                                      "unrecorded": gate.SKIP_BASELINE}
    assert report["needs_live_run"] == [{"case_id": "live1", "kind": sc.KIND_REPLAY, "title": "Draw a goldfish",
                                         "model": "qwen3.5:9b", "last_passed": True, "last_verified": False,
                                         "last_at": "yesterday", "set": "regression"}]


def test_previous_results_are_the_latest_run_of_each_case():
    gates = [{"per_case": [{"case_id": "a", "passed": True}, {"case_id": "b", "passed": True}]},
             {"per_case": [{"case_id": "a", "passed": False}, {"case_id": "b", "skipped": "no_baseline"}]}]
    assert gate.previous_results(gates) == {"a": {"case_id": "a", "passed": False}, "b": {"case_id": "b", "passed": True}}


def test_case_files_are_validated_and_loaded_with_their_origin(tmp_path):
    repo, mine = tmp_path / "repo", tmp_path / "mine"
    repo.mkdir(), mine.mkdir()
    sc.write_case(repo / "a.json", TEXT_CASE)
    sc.write_case(mine / "a.json", case(TEXT_CASE, title="mine wins"))
    (mine / "bad.json").write_text('{"id": "x", "script": []}', encoding="utf-8")
    (mine / "junk.json").write_text("{", encoding="utf-8")
    cases, broken = sc.load([(repo, "repository"), (mine, "yours")])
    assert [(c["id"], c["origin"], c["title"]) for c in cases] == [("text-answer", "yours", "mine wins")]
    assert sorted(b["file"].rsplit("/", 1)[1] for b in broken) == ["bad.json", "junk.json"]
    assert "no script" in next(b for b in broken if b["file"].endswith("bad.json"))["problem"]
    source = sc.source_of(WRITE_CASE)
    assert source["model"] == sc.SCRIPTED_MODEL and len(source["allowed"]) == 2
    assert len(sc.source_of(case(WRITE_CASE, deny=["write_file"]))["allowed"]) == 1


def test_the_repository_cases_pass_the_gate_script_in_an_isolated_engine(tmp_path):
    """scripts/ci/check_lab_gate.py as CI runs it: its own process, versioned settings, the scripted model."""
    import json
    import os
    import subprocess
    import sys

    from engine.core.settings.config_files import PROJECT_ROOT

    env = dict(os.environ)                                    # the session's settings: nothing real is read before
    done = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "ci" / "check_lab_gate.py"), "--json", "--save",
                           "--data-dir", str(tmp_path)], capture_output=True, text=True, timeout=300, cwd=PROJECT_ROOT,
                          env=env)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    report = json.loads(done.stdout.strip().splitlines()[-1])
    cases = {path.stem for path in sc.REPOSITORY_CASES.glob("*.json")}
    assert report["ok"] and {r["case_id"] for r in report["per_case"]} == cases and len(cases) >= 4
    assert report["deterministic"]["verified"] == len(cases) and report["skipped"] == []
    saved = (tmp_path / "lab" / "guest" / "gates.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(saved[-1])["id"] == report["id"]
    assert not (tmp_path / "replay").exists()                 # the live data folder is only read and given the report
