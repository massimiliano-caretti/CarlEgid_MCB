"""
Cheaper ablation nights (BEAT-OPENHANDS, docs/BENCH_OPENHANDS.md "Reusing an arm"), with fakes only (no GPU, no model,
no Docker, no staging copy):
  - an arm's rows are reused from a recorded run ONLY when every frozen identity matches; each difference is named
    (image, model, task folder, order, cap, context, grading files, Ollama's version, the machine; for CarlEgid the
    commit, clean, and every setting: never across different CarlEgid settings);
  - the reused arm is recorded with its source, date and "not paired in time"; McNemar pairs it by task;
  - several CarlEgid arms in one run (frozen.carlegid_arms): the staging copy is started again with each arm's
    settings; a fake rematch run, then a fake ablation run reusing its two reference arms, end to end.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.maintenance.evaluation import plans
from tests.support.script_folders import add_script_folders

add_script_folders("bench")
campaign = importlib.import_module("coding_vs_openhands")
reuse = importlib.import_module("coding_vs_openhands_reuse")

FACTS = {"ollama_version": "0.13.0", "hardware": "a1b2c3d4e5f6"}


def _digest(path) -> str:
    return f"d-{Path(path).name}"                     # the task folders are never read by these tests


def _identity(plan: dict, arm: str, commit: str = "abc123def456", facts: dict | None = FACTS, **kw) -> dict:
    return reuse.arm_identity(plan, arm, commit=commit, local_config="cfg", task_digest=_digest, live=facts, **kw)


def _cut(plan_id: str, count: int = 2) -> dict:
    return campaign.first_tasks(plans.load(plan_id), count)


def _record(tmp_path, plan: dict, arms: dict[str, dict], name: str = "rematch-r1", **data) -> Path:
    """A private record as ledger.record writes it: identities and rows of each arm."""
    order = plan["stopping"]["task_order"]
    body = {"arm_identity": arms, "rows": {arm: {task: {"passed": n == 0, "seconds": 100.0 + n,
                                                        "final_answer": "Done: all tests pass."}
                                                 for n, task in enumerate(order)} for arm in arms}, **data}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps({"provenance": {"plan": plan["id"], "commit": "abc123def456", "plan_digest": "x",
                                               "recorded_at": "2026-12-23T03:00:00+0100"}, "data": body}),
                    encoding="utf-8")
    return path


def test_an_arm_is_reused_only_when_every_identity_matches(tmp_path):
    rematch = _cut("ca0-rematch")
    source = _identity(rematch, "openhands")
    path = _record(tmp_path, rematch, {"openhands": source})
    rows, identity, note = reuse.reused_arm(rematch, "openhands", path, _identity(rematch, "openhands"))
    assert list(rows) == rematch["stopping"]["task_order"] and identity == source
    assert note["source_run"] == "rematch-r1" and note["source_recorded_at"].startswith("2026-12-23")
    assert note["paired_in_time"] is False and note["statement"].startswith("not paired in time")
    cases = {"image": {"openhands_image": "sha256:other"}, "model_digest": {"digests": {"model": "000000000000"}},
             "budget_s": {"budget_s": 240}, "num_ctx": {"num_ctx": 16384}, "setup": {"openhands_setup": "changed"}}
    for field, change in cases.items():
        other = {**rematch, "frozen": {**rematch["frozen"], **change}}
        with pytest.raises(reuse.ReuseRefused, match=rf"\b{field}: this run"):
            reuse.reused_arm(other, "openhands", path, _identity(other, "openhands"))
    for field, mine in (("ollama_version", {**FACTS, "ollama_version": "0.14.0"}),
                        ("hardware", {**FACTS, "hardware": "ffffffffffff"})):
        with pytest.raises(reuse.ReuseRefused, match=field):
            reuse.reused_arm(rematch, "openhands", path, _identity(rematch, "openhands", facts=mine))
    changed = {**_identity(rematch, "openhands"), "grader_digest": "0" * 16}
    with pytest.raises(reuse.ReuseRefused, match="grader_digest"):
        reuse.reused_arm(rematch, "openhands", path, changed)
    task = rematch["stopping"]["task_order"][1]
    moved = {**_identity(rematch, "openhands"), "task_digests": {**source["task_digests"], task: "d-edited"}}
    with pytest.raises(reuse.ReuseRefused, match=rf"task_digests\[{task}\]"):
        reuse.reused_arm(rematch, "openhands", path, moved)
    swapped = {**rematch, "stopping": {**rematch["stopping"], "task_order": rematch["stopping"]["task_order"][::-1]}}
    with pytest.raises(reuse.ReuseRefused, match="task_order"):
        reuse.reused_arm(swapped, "openhands", path, _identity(swapped, "openhands"))


def test_fewer_tasks_reuse_the_first_rows_and_missing_rows_are_refused(tmp_path):
    rematch = _cut("ca0-rematch", 3)
    path = _record(tmp_path, rematch, {"openhands": _identity(rematch, "openhands")})
    first = campaign.first_tasks(rematch, 2)                        # --max-tasks 2: a prefix of the source's order
    rows, _identity_, _note = reuse.reused_arm(first, "openhands", path, _identity(first, "openhands"))
    assert list(rows) == first["stopping"]["task_order"]
    record = json.loads(path.read_text(encoding="utf-8"))
    del record["data"]["rows"]["openhands"][rematch["stopping"]["task_order"][2]]
    path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(reuse.ReuseRefused, match="has no row for"):
        reuse.reused_arm(rematch, "openhands", path, _identity(rematch, "openhands"))


def test_a_record_without_identity_a_reused_source_or_another_plan_is_refused(tmp_path):
    rematch = _cut("ca0-rematch")
    old = _record(tmp_path, rematch, {}, name="old")                  # recorded before reuse existed
    with pytest.raises(reuse.ReuseRefused, match="no identity"):
        reuse.reused_arm(rematch, "openhands", old, _identity(rematch, "openhands"))
    chained = _record(tmp_path, rematch, {"openhands": _identity(rematch, "openhands")}, name="chained",
                      reused_arms={"openhands": {"source_run": "earlier"}})
    with pytest.raises(reuse.ReuseRefused, match="reused this arm itself"):
        reuse.reused_arm(rematch, "openhands", chained, _identity(rematch, "openhands"))
    ablations = _cut("ca0-ablations")
    other = {**rematch, "id": "ca0-nbest"}
    wrong = _record(tmp_path, other, {"openhands": _identity(ablations, "openhands")}, name="wrong")
    with pytest.raises(reuse.ReuseRefused, match="reuses a run of ca0-rematch"):
        reuse.reused_arm(ablations, "openhands", wrong, _identity(ablations, "openhands"))
    with pytest.raises(reuse.ReuseRefused, match="not a run's record"):
        (tmp_path / "x.json").write_text("[]", encoding="utf-8")
        reuse.load_record(tmp_path / "x.json")


def test_a_carlegid_arm_is_never_reused_across_settings_or_commits(tmp_path):
    ablations = _cut("ca0-ablations")
    rematch = _cut("ca0-rematch")
    source = _identity(rematch, "carlegid")
    path = _record(tmp_path, rematch, {"carlegid": source})
    rows, _identity_, _note = reuse.reused_arm(ablations, "carlegid", path, _identity(ablations, "carlegid"))
    assert len(rows) == 2                                            # same settings, same clean commit: reused
    nbest = _identity(ablations, "carlegid_nbest")
    assert reuse.differences(nbest, source) == [
        f"sets: this run {nbest['sets']!r}, the source {source['sets']!r}"]        # never across settings
    assert 'agent.candidate_fixes="auto"' in nbest["sets"] and 'agent.decode_diet="auto"' not in nbest["sets"]
    for commit, match in (("fedcba987654", "commit: this run"), ("abc123def456-dirty", "not a clean commit")):
        with pytest.raises(reuse.ReuseRefused, match=match):
            reuse.reused_arm(ablations, "carlegid", path, _identity(ablations, "carlegid", commit=commit))
    other = {**source, "local_config": "edited"}
    assert reuse.differences(_identity(ablations, "carlegid"), other) == [
        "local_config: this run 'cfg', the source 'edited'"]
    assert reuse.differences(_identity(ablations, "carlegid", facts=None), source, live=False) == []
    assert any("not measured" in item for item in reuse.differences(_identity(ablations, "carlegid", facts=None),
                                                                    source))


def test_the_arms_a_run_reuses(tmp_path):
    ablations = plans.load("ca0-ablations")
    record = tmp_path / "r.json"
    with pytest.raises(reuse.ReuseRefused, match="give --reuse"):
        reuse.chosen(ablations, {"openhands": record}, [])           # the plan reuses carlegid too: no record
    assert reuse.chosen(ablations, {"openhands": record}, ["carlegid"]) == {"openhands": record}
    assert reuse.chosen(ablations, {}, [], dry_run=True) == {"openhands": None, "carlegid": None}
    assert reuse.chosen(ablations, {}, ["openhands", "carlegid"]) == {}
    rematch = plans.load("ca0-rematch")
    assert reuse.chosen(rematch, {}, []) == {}                       # existing plans: nothing reused
    assert reuse.chosen(rematch, {"openhands": record}, []) == {"openhands": record}
    for records, live, match in (({"nobody": record}, [], "not conditions"), ({}, ["nobody"], "not conditions"),
                                 ({"openhands": record, "carlegid": record}, [], "every arm")):
        with pytest.raises(reuse.ReuseRefused, match=match):
            reuse.chosen(rematch, records, live)
    assert reuse.parse_reuse(["openhands=/r/x.json"]) == {"openhands": Path("/r/x.json")}
    with pytest.raises(reuse.ReuseRefused):
        reuse.parse_reuse(["openhands"])


def test_several_carlegid_arms_are_checked():
    good = {"conditions": ["carlegid_a", "carlegid", "openhands"], "frozen": {
        "carlegid_sets": ["agent.x=1"], "carlegid_arms": {"carlegid_a": ["agent.y=2"]}}}
    assert campaign.plan_arm_sets(good) == {"carlegid_a": ("agent.x=1", "agent.y=2"), "carlegid": ("agent.x=1",)}
    for arms in ({}, {"carlegid_a": []}, {"carlegid_a": ["agent.x=3"]}, {"carlegid_a": ["agent.y=2"], "carlegid_b":
                                                                         ["agent.z=1"]},
                 {"carlegid_a": ["y=2"]}, {"carlegid_lean": ["agent.y=2"]}):
        bad = {**good, "frozen": {**good["frozen"], "carlegid_arms": arms}}
        with pytest.raises(ValueError):
            campaign.plan_arm_sets(bad)
    assert campaign.plan_arm_sets(plans.load("ca0-lean3")) == {"carlegid_lean": (), "carlegid": ()}
    for bad in ({"openhands": "ca0-rematch", "carlegid": "ca0-rematch"}, {"nobody": "ca0-rematch"},
                {"openhands": "../x"}):
        with pytest.raises(ValueError):
            campaign.plan_reuse({"conditions": ["carlegid", "openhands"], "reuse_arms": bad})


# --------------------------------------------------------------------------- #
# A fake rematch, then a fake ablation run reusing its two reference arms
# --------------------------------------------------------------------------- #

class FakeServices:
    def __init__(self):
        self.calls, self.sets, self.engine, self.env, self.config_digest, self.key = [], None, "http://e", {}, "", "k"

    def start_staging(self, extra_sets=()):
        self.calls.append(("start", tuple(extra_sets)))
        self.sets, self.config_digest = tuple(extra_sets), f"cfg{len(self.calls)}"

    def restage(self, extra_sets, num_ctx):
        if self.sets != tuple(extra_sets):
            self.calls.append(("restart", tuple(extra_sets)))
            self.sets, self.config_digest = tuple(extra_sets), f"cfg{len(self.calls)}"

    def set_context(self, num_ctx):
        self.calls.append(("context", num_ctx))

    def start_proxy(self, num_ctx):
        self.calls.append(("proxy", num_ctx))

    def start_container(self, projects):
        self.calls.append(("container",))

    def ensure_alive(self, projects):
        pass


def _fake_world(monkeypatch, tmp_path, outcomes: dict[str, list[bool]]) -> dict:
    """Every outside effect replaced: the bench writes rows with the given outcomes, OpenHands writes its meta."""
    seen: dict = {"benches": [], "openhands": 0, "records": {}}

    def write_rows(command):
        label, root = command[command.index("--label") + 1], Path(command[command.index("--results-dir") + 1])
        tasks = command[command.index("--suite") + 2:command.index("--results-dir")]
        arm = next(name for name in outcomes if name != "order" and label.endswith(f"-{name}"))
        root.mkdir(parents=True, exist_ok=True)
        with (root / "results.jsonl").open("a", encoding="utf-8") as out:
            for task in tasks:
                index = outcomes["order"].index(task)
                out.write(json.dumps({"label": label, "id": task, "passed": outcomes[arm][index], "seconds": 90,
                                      "final_text": "Done: the tests pass."}) + "\n")
        seen["benches"].append(label)

    def run_bench(command, *args, **kwargs):
        write_rows(command)
        return 0

    def run_tasks(tasks, *, meta_dir, **kwargs):
        meta_dir.mkdir(parents=True, exist_ok=True)
        metas = [{"id": task.id, "seconds": 120, "stop_reason": "finished", "task": task.key, "final_answer": "Done."}
                 for task in tasks]
        for meta in metas:
            (meta_dir / f"{meta['id']}.json").write_text(json.dumps(meta))
        seen["openhands"] += len(tasks)
        return metas

    def record(plan_id, run, results, summary, models):
        seen["records"][run] = {"results": results, "summary": summary, "models": models}
        path = tmp_path / "records" / plan_id / f"{run}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"provenance": {"plan": plan_id, "commit": "abc123def456", "plan_digest": "x",
                                                   "recorded_at": "2026-12-23T03:00:00+0100"}, "data": results}))
        return {"commit": "abc123def456"}

    monkeypatch.setattr(campaign.staging, "LiveChats", lambda: SimpleNamespace(wait_free=lambda *a: True))
    monkeypatch.setattr(campaign, "ollama_quiet", lambda *a: True)
    monkeypatch.setattr(campaign, "ollama_digest", lambda name, *a: "56671c2ab938")
    monkeypatch.setattr(campaign, "image_id", lambda *a: "sha256:ef5889233a19f026657d40206d36b2d3b337755601463cf1f5a29"
                                                         "a4baa784554")
    monkeypatch.setattr(campaign, "live_facts", lambda: dict(FACTS))
    monkeypatch.setattr(campaign.ledger, "commit", lambda: "abc123def456")
    monkeypatch.setattr(campaign.ledger, "record", record)
    monkeypatch.setattr(campaign.reuse, "folder_digest", _digest)
    monkeypatch.setattr(campaign, "LIVE_LOCAL_CONFIG", tmp_path / "no_live_settings.yaml")
    monkeypatch.setattr(campaign.staging, "run_bench", run_bench)
    monkeypatch.setattr(campaign.oh, "run_tasks", run_tasks)
    monkeypatch.setattr(campaign.subprocess, "run", lambda command, **kw: (write_rows(command),
                                                                           SimpleNamespace(returncode=0))[1])
    return seen


def test_one_night_runs_the_ablations_against_the_rematchs_recorded_arms(tmp_path, monkeypatch):
    rematch, ablations = _cut("ca0-rematch"), _cut("ca0-ablations")
    order = rematch["stopping"]["task_order"]
    outcomes = {"order": order, "carlegid": [True, False], "openhands": [False, False],
                "carlegid_nbest": [True, True], "carlegid_diet": [False, False]}
    seen = _fake_world(monkeypatch, tmp_path, outcomes)
    first = SimpleNamespace(root=tmp_path / "night1", run="rematch-r1", smoke="", budget_s=None, reuse=[], live=[])
    first.root.mkdir()
    assert campaign.run_campaign(first, rematch, FakeServices(), lambda line: None) == 0
    recorded = seen["records"]["rematch-r1"]["results"]
    assert set(recorded["arm_identity"]) == {"carlegid", "openhands"} and "reused_arms" not in recorded
    assert recorded["rows"]["openhands"][order[0]]["final_answer"] == "Done."          # kept for a reuse's claims
    source = tmp_path / "records" / "ca0-rematch" / "rematch-r1.json"
    services, lines = FakeServices(), []
    second = SimpleNamespace(root=tmp_path / "night2", run="ablations-r1", smoke="", budget_s=None, live=[],
                             reuse=[f"openhands={source}", f"carlegid={source}"])
    second.root.mkdir()
    assert campaign.run_campaign(second, ablations, services, lines.append) == 0
    assert seen["openhands"] == len(order)                     # OpenHands ran on the first night only
    assert seen["benches"][-2:] == ["ablations-r1-carlegid_nbest", "ablations-r1-carlegid_diet"]
    base = campaign.plan_sets(ablations)
    assert services.calls == [("start", (*base, 'agent.candidate_fixes="auto"')), ("context", 32768),
                              ("restart", (*base, 'agent.decode_diet="auto"'))]          # no proxy, no container
    summary = seen["records"]["ablations-r1"]["summary"]
    for arm in ("openhands", "carlegid"):
        note = summary["reused_arms"][arm]
        assert note["source_plan"] == "ca0-rematch" and note["source_run"] == "rematch-r1"
        assert note["paired_in_time"] is False and "not paired in time" in note["statement"]
        assert summary["arm_identity"][arm] == recorded["arm_identity"][arm]
    assert summary["_run"]["paired_in_time"] == ["carlegid_nbest", "carlegid_diet"]
    assert summary["per_task"][order[1]] == {"carlegid_nbest": True, "carlegid_diet": False, "carlegid": False,
                                             "openhands": False}
    resolved = summary["comparisons"]["resolved"]                  # nbest - carlegid, paired by task
    assert resolved["n"] == 2 and resolved["carlegid_nbest"] == 1.0 and resolved["carlegid"] == 0.5
    assert set(summary["comparisons"]["pairs"]) >= {"carlegid_diet_vs_carlegid", "carlegid_nbest_vs_openhands"}
    assert summary["descriptive"]["openhands"]["claims_unknown"] == 0       # the final answers came along
    assert set(summary["staging_config_digests"]) == {"carlegid_nbest", "carlegid_diet"}
    assert any("NOT RUN" in line and "not paired in time" in line for line in lines)


def test_a_mismatching_source_starts_nothing(tmp_path, monkeypatch):
    rematch, ablations = _cut("ca0-rematch"), _cut("ca0-ablations")
    _fake_world(monkeypatch, tmp_path, {})
    source = _record(tmp_path, rematch, {"openhands": _identity({**rematch, "frozen": {**rematch["frozen"],
                                                                                         "budget_s": 240}},
                                                                "openhands"),
                                         "carlegid": _identity(rematch, "carlegid")})
    services, lines = FakeServices(), []
    args = SimpleNamespace(root=tmp_path, run="r", smoke="", budget_s=None, live=[],
                           reuse=[f"openhands={source}", f"carlegid={source}"])
    assert campaign.run_campaign(args, ablations, services, lines.append) == 2
    assert services.calls == [] and any("budget_s: this run 300, the source 240" in line for line in lines)


def test_the_dry_run_names_the_reused_arms_and_checks_a_given_record(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(campaign.reuse, "folder_digest", _digest)
    monkeypatch.setattr(campaign.ledger, "commit", lambda: "abc123def456")
    monkeypatch.setattr(campaign, "LIVE_LOCAL_CONFIG", tmp_path / "no_live_settings.yaml")
    assert campaign.main(["--plan", "ca0-ablations", "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "4.5 h" in text and "give --reuse openhands=RECORD" in text and "give --reuse carlegid=RECORD" in text
    rematch = plans.load("ca0-rematch")
    source = _record(tmp_path, rematch, {"openhands": _identity(rematch, "openhands", facts=None),
                                         "carlegid": _identity(rematch, "carlegid", commit="fedcba987654")})
    assert campaign.main(["--plan", "ca0-ablations", "--dry-run", "--reuse", f"openhands={source}", "--reuse",
                          f"carlegid={source}"]) == 0
    text = capsys.readouterr().out
    assert f"openhands: {source}: every identity matches" in text
    assert "carlegid: REFUSED: carlegid: the source's identity differs: commit: this run 'abc123def456'" in text
    assert campaign.main(["--plan", "ca0-ablations", "--dry-run", "--live", "carlegid"]) == 0
    assert "what fits: the first 13 tasks (--max-tasks 13)" in capsys.readouterr().out
    assert campaign.main(["--plan", "ca0-ablations", "--dry-run", "--reuse", "nobody=x"]) == 2
