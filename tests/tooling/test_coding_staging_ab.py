"""scripts/bench/coding_coding_staging_ab.py and coding_staging_ab_report.py: settings A/B arms of the coding bench on a staging copy."""

import io
import json
import sys
import tarfile
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "bench"))

from scripts.bench import coding_staging_ab as staging_ab, coding_staging_ab_report as staging_ab_report  # noqa: E402


def test_every_arm_names_real_tasks_and_baselines():
    from coding_bench_tasks import load_tasks

    for name, arm in staging_ab.ARMS.items():
        assert not arm.baseline or arm.baseline in staging_ab.ARMS, name
        assert arm.minutes > 0 and arm.items
        for run in arm.runs:
            tasks = list(run[2:run.index("--repeat")] if "--repeat" in run else run[2:])
            assert len(load_tasks(run[1], tasks)) == len(tasks), (name, run)
        for item in arm.sets:                                   # every switch a real setting of the agent
            from engine.core.settings.agent import AgentSettings

            key = item.split("=", 1)[0]
            assert key.startswith("agent.") and hasattr(AgentSettings(), key.split(".", 1)[1]), item


def test_the_ab_pairs_differ_only_in_their_switch():
    arms = staging_ab.ARMS
    for name, arm in arms.items():
        if not arm.baseline:
            continue
        base = arms[arm.baseline]
        assert arm.model == base.model, name
        mine = {t for run in arm.runs for t in run[2:] if not t.startswith("--") and t != "2"}
        theirs = {t for run in base.runs for t in run[2:] if not t.startswith("--") and t != "2"}
        assert mine <= theirs, (name, mine - theirs)               # the baseline measured every task of the arm
        assert bool(arm.sets) or bool(arm.replace), name


def test_commands(tmp_path):
    arm = staging_ab.ARMS["f110b-gate-on"]
    commands = staging_ab.bench_commands("f110b-gate-on", arm, "py", tmp_path / "src", "http://127.0.0.1:8783",
                                         tmp_path / "bench", dry_run=True)
    assert [label for label, _ in commands] == ["f110b-gate-on-1", "f110b-gate-on-2"]
    first = commands[0][1]
    assert first[:2] == ["py", str(tmp_path / "src" / "scripts" / "bench" / "run_coding_bench.py")]
    assert first[2:6] == ["--suite", "micro", "m01", "m07"] and first[-1] == "--list"
    assert first[first.index("--engine") + 1] == "http://127.0.0.1:8783"
    assert first[first.index("--model") + 1] == "qwen3.5:9b" and "--harness-profile" in first
    start = staging_ab.staging_command("py", tmp_path / "src", tmp_path / "stages", "ab-x", tmp_path / "empty", None, arm)
    assert start[2:4] == ["start", "--root"] and "--no-interface" in start
    assert start[start.index("--source-data") + 1] == str(tmp_path / "empty")
    assert start[start.index("--set") + 1] == "agent.repro_finish_gate=true"


def test_missing_sets_reads_yaml_values():
    config = {"agent": {"failing_test_prefetch": "off", "repro_finish_gate": True, "editor_model": "qwen3.5:4b"}}
    assert staging_ab.missing_sets(config, ('agent.failing_test_prefetch="off"', "agent.repro_finish_gate=true",
                                            "agent.editor_model=qwen3.5:4b")) == []
    assert staging_ab.missing_sets(config, ("agent.failing_test_prefetch=off",)) == ["agent.failing_test_prefetch=off"]
    assert staging_ab.missing_sets({}, ("agent.probe_nudge=on",)) == ["agent.probe_nudge=on"]


def test_root_inside_live_data_is_refused(tmp_path):
    args = staging_ab.argparse.Namespace(arm="t37-nudge-off", root=str(staging_ab.PROJECT_DIR / "data" / "ab"),
                                         live_data="", python=None)
    with pytest.raises(staging_ab.Refused):
        staging_ab.run_arm(args, log=lambda _: None)
    args.root, args.live_data = str(tmp_path / "live" / "x"), str(tmp_path / "live")
    with pytest.raises(staging_ab.Refused):
        staging_ab.run_arm(args, log=lambda _: None)


def test_export_replaces_files_and_brings_the_staging_tool(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, text in (("engine/coding/analysis/localization/ranking.py", b"new\n"), ("README.md", b"r\n")):
            info = tarfile.TarInfo(name)
            info.size = len(text)
            archive.addfile(info, io.BytesIO(text))

    def git(*args, project=None, text=True):
        if args[0] == "rev-parse":
            return "abcdef1234567890\n"
        if args[0] == "archive":
            return buffer.getvalue()
        assert args == ("show", f"{staging_ab.PRE_CA1}:{staging_ab.RANKING}")
        return b"old\n"

    monkeypatch.setattr(staging_ab, "git", git)
    arm = staging_ab.ARMS["ca8-baseline-ranking"]
    with pytest.raises(staging_ab.Refused):
        staging_ab.export_source(tmp_path, "HEAD", "ca8-baseline-ranking", arm, None)
    tool = tmp_path / "staging.py"
    tool.write_text("# tool\n")
    src, sha = staging_ab.export_source(tmp_path, "HEAD", "ca8-baseline-ranking", arm, tool)
    assert sha.startswith("abcdef") and src.name == "src-abcdef1234-ca8-baseline-ranking"
    assert (src / staging_ab.RANKING).read_text() == "old\n" and (src / "README.md").read_text() == "r\n"
    assert (src / staging_ab.STAGING_TOOL).read_text() == "# tool\n"
    plain, _ = staging_ab.export_source(tmp_path, "HEAD", "t37-nudge-off", staging_ab.ARMS["t37-nudge-off"], tool)
    assert plain.name == "src-abcdef1234" and (plain / staging_ab.RANKING).read_text() == "new\n"


def test_live_chats_https_then_http_and_wait():
    answers = {"https://127.0.0.1:8780": OSError("tls"), "http://127.0.0.1:8780": {"conversation_ids": ["c1"]}}

    def fetch(url):
        answer = answers[url]
        if isinstance(answer, Exception):
            raise answer
        return answer

    chats = staging_ab.LiveChats(8780, fetch)
    assert chats.active() == 1
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            answers["http://127.0.0.1:8780"] = {"conversation_ids": []}

    assert chats.wait_free(600, lambda _: None, poll_s=10, sleep=sleep) is True and sleeps == [10, 10]
    answers["http://127.0.0.1:8780"] = {"conversation_ids": ["c2"]}
    assert chats.wait_free(15, lambda _: None, poll_s=10, sleep=lambda _: None) is False
    assert staging_ab.LiveChats(8780, lambda url: (_ for _ in ()).throw(OSError("down"))).active() == 0


def test_bench_paused_before_a_task_while_a_live_chat_runs(tmp_path):
    states = iter([1, 0, 0])
    chats = staging_ab.LiveChats(8780, lambda url: {"conversation_ids": ["x"] * next(states)})
    script = "print('--> micro/m01', flush=True); print('done', flush=True)"
    lines: list[str] = []
    code = staging_ab.run_bench([sys.executable, "-c", script], tmp_path, None, chats, 60, tmp_path / "bench.log",
                                lines.append)
    assert code == 0
    assert lines[0] == "--> micro/m01" and any("paused" in line for line in lines) and lines[-1] == "done"
    assert "done" in (tmp_path / "bench.log").read_text()


def _artifacts(folder: Path, begun: float, *, step_start: float, localization: str, events=(), calls=(), view=None):
    (folder / "traces").mkdir(parents=True)
    (folder / "events.jsonl").write_text(json.dumps({"t": begun, "type": "bench_start"}) + "\n")
    records = [{"type": "sample", "reason": "always"},
               {"type": "event", "kind": "localization", "time": begun + 1, "text": localization},
               {"type": "call", "kind": "side", "time": begun + 3, "wall_s": 1.0},
               {"type": "call", "kind": "step", "time": step_start + 4.0, "wall_s": 4.0, "tool_calls": list(calls)},
               *[{"type": "event", "kind": kind, "time": begun + 9, "text": ""} for kind in events]]
    (folder / "traces" / "t1.jsonl").write_text("\n".join(json.dumps(r) for r in records))
    (folder / "run.json").write_text(json.dumps(view or {}))


def test_report_metrics_and_comparison(tmp_path):
    bench = tmp_path / "bench"
    probe = {"name": "run_python", "arguments": {"code": "print(1)\nprint(2)\nprint(3)\n"}}
    shell = {"name": "run_shell", "arguments": json.dumps({"command": "python -c 'print(1)'"})}
    begun = datetime(2026, 12, 1, 10, 0, 0).timestamp()
    rows, arms = [], []
    for arm, label, passed, seconds, picks in (("shared-a", "shared-a-1", True, 200.0, True),
                                               ("f114b-no-picks", "f114b-no-picks-1", False, 150.0, False)):
        folder = bench / "runs" / label / "micro" / "m01"
        proof = {"red_green": {"proven": ["t1"], "unproven": ["t2"], "ineffective": []}}   # proof.py build()
        view = {"proof": proof,                       # run_view: the same block also in state "proof" / "report"
                "state": {"proof": proof, "report": {"proof": proof},
                          "debug": {"reproduction_test": {"notes_given": ["end_no_red"] if not picks else []}}}}
        _artifacts(folder, begun, step_start=begun + 12, calls=[probe, shell, {"name": "read_file"}],
                   localization=f"3 files, 1 ranges in 2.5 s (ranking, {'model' if picks else 'grep'})",
                   events=("probe_nudge", "failing_test_prefetch") if picks else ("architect_editor",), view=view)
        rows.append({"task": "micro/m01", "label": label, "passed": passed, "seconds": seconds, "repeat": 1,
                     "artifacts": str(folder.relative_to(bench)), "env": {"time": "2026-12-01T10:00:00"}})
        arms.append({"arm": arm, "labels": [label], "dry_run": False, "commit": "abc", "sets": []})
    arms.insert(0, {"arm": "shared-a", "labels": ["old"], "dry_run": False})          # an older record: ignored
    arms.append({"arm": "f114b-no-picks", "labels": ["dry"], "dry_run": True})          # a dry run: ignored
    bench.mkdir(exist_ok=True)
    (bench / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    (bench / "arms.jsonl").write_text("\n".join(json.dumps(a) for a in arms))
    (bench / "live_chats.jsonl").write_text(json.dumps({"t": begun + 100, "active": 1}))   # during both turns
    data = staging_ab_report.report(tmp_path, ["shared-a", "f114b-no-picks"])
    a, b = data["arms"]["shared-a"], data["arms"]["f114b-no-picks"]
    assert (a["tasks"], a["passed"], b["passed"]) == (1, 1, 0)
    assert a["first_step_s"] is None and a["live_overlap"] == 1                    # overlapped: no time compared
    assert (a["picks"], b["picks"], a["prefetch"], a["nudges"], b["architect"]) == (1, 0, 1, 1, 1)
    assert a["probes"] == 2 and a["localization_s"] == 2.5
    assert a["proofs"] == {"effective": 1, "unproven": 1, "ineffective": 0} and b["no_red_notes"] == 1
    comparison = data["comparisons"]["f114b-no-picks vs shared-a"]
    assert comparison["pairs"] == 1 and comparison["only_baseline"] == ["micro/m01"]
    assert comparison["median_delta_s"] is None
    (bench / "live_chats.jsonl").write_text("")
    data = staging_ab_report.report(tmp_path, ["shared-a", "f114b-no-picks"])
    assert data["arms"]["shared-a"]["first_step_s"] == 12.0
    assert data["comparisons"]["f114b-no-picks vs shared-a"]["median_delta_s"] == -50.0
    assert "| shared-a | 1 | 1 |" in staging_ab_report.format_report(data)
