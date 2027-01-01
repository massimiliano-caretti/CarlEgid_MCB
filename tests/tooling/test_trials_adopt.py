"""
scripts/trials/adopt.py with fake verdict files and small copies of config/settings.yaml and eval/off_status.yaml:
a dry run writes nothing; --apply edits only the value of a switch's line (its comment and column kept, the file never
re-dumped), rewrites the status entries in place, refuses opt-in / owner's / dependency switches and dependants whose
prerequisite stays off, and writes the plain-words summary.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from tests.support.script_folders import add_script_folders

add_script_folders("trials")
import adopt  # noqa: E402

SETTINGS = """\
# CarlEgid settings
server:
  lan_access: false                    # the network
  chat_messaging_tools: false          # tools between chats
  chat_messaging_wake: false           # wake a chat
agent:
  verified_results_retry_exec: false   # one more run of a flaky test
                                       # second comment line
  permission_guardian: "off"           # off | advise | auto
  list:
    - a
interface:
  notify_interrupted_turns: false      # notify after a stop
python:
  drop_elsewhere: false                # drop python tools elsewhere
llm_wiki:
  enabled: false                       # the wiki
  user_wikis: false                    # a wiki per user
"""
STATUS = """\
# header comment
server.lan_access: {status: opt-in by design, item: privacy}
server.chat_messaging_wake: {status: waiting for its live check, item: wake}
agent.verified_results_retry_exec:
  status: waiting for its live check
  item: "Q9: one re-run"
  on_when: "flaky tests recovered"
agent.permission_guardian: {status: waiting for its A/B, item: guardian}
python.drop_elsewhere: {status: waiting for its live check, item: drop, on_when: no loss}
llm_wiki.user_wikis: {status: waiting for its live check, item: per user}
legacy.thing: {status: off by the owner's decision, item: owner}

# trailing block
memory.x: {status: research only}
"""


def _files(tmp_path: Path) -> tuple[Path, Path, Path]:
    settings, status, run = tmp_path / "settings.yaml", tmp_path / "off_status.yaml", tmp_path / "run"
    settings.write_text(SETTINGS)
    status.write_text(STATUS)
    run.mkdir()
    return settings, status, run


def _verdicts(folder: Path, trial: str, rows: list[dict]) -> None:
    (folder / trial).mkdir(parents=True, exist_ok=True)
    (folder / trial / adopt.VERDICTS).write_text(
        "".join(json.dumps({"trial": trial, "reason": f"{row['verdict']} because", "evidence": "", **row}) + "\n"
                for row in rows))


def _run(tmp_path, rows_by_trial: dict[str, list[dict]], apply: bool):
    settings, status, run = _files(tmp_path)
    for trial, rows in rows_by_trial.items():
        _verdicts(run, trial, rows)
    regenerated = []
    result, text = adopt.run(run, apply=apply, settings=settings, status=status,
                             regenerate=lambda: regenerated.append(1), today="2026-12-12")
    return result, text, settings, status, run, regenerated


def test_a_dry_run_writes_nothing(tmp_path):
    result, text, settings, status, run, regenerated = _run(tmp_path, {"cpu-switch-checks": [
        {"switch": "interface.notify_interrupted_turns", "verdict": "adopt"}]}, apply=False)
    assert settings.read_text() == SETTINGS and status.read_text() == STATUS and not regenerated
    assert not (run / "ADOPTION.md").exists() and "Dry run" in text
    assert [item["switch"] for item in result.adopted] == ["interface.notify_interrupted_turns"]


def test_apply_switches_on_keeps_comments_and_rewrites_statuses(tmp_path):
    result, text, settings, status, run, regenerated = _run(tmp_path, {"cpu-switch-checks": [
        {"switch": "interface.notify_interrupted_turns", "verdict": "adopt"},
        {"switch": "agent.verified_results_retry_exec", "verdict": "adopt"},
        {"switch": "python.drop_elsewhere", "verdict": "keep_off"},
        {"switch": "sandbox.session_container", "verdict": "not_measured"}]}, apply=True)
    new = settings.read_text()
    old_lines, new_lines = SETTINGS.splitlines(), new.splitlines()
    changed = [(a, b) for a, b in zip(old_lines, new_lines) if a != b]
    assert len(old_lines) == len(new_lines) and len(changed) == 2
    for before, after in changed:
        assert after.replace("true ", "false") == before                    # the comment's column kept
    assert yaml.safe_load(new)["agent"]["verified_results_retry_exec"] is True
    statuses = yaml.safe_load(status.read_text())
    assert statuses["agent.verified_results_retry_exec"]["status"] == "measured, adopted"
    assert statuses["agent.verified_results_retry_exec"]["on_when"] == "flaky tests recovered"   # kept
    assert statuses["agent.verified_results_retry_exec"]["result"].startswith("cpu-switch-checks (2026-12-12)")
    assert statuses["python.drop_elsewhere"]["status"] == "measured, not adopted"
    assert statuses["interface.notify_interrupted_turns"]["status"] == "measured, adopted"        # appended
    assert "sandbox.session_container" not in statuses
    text_after = status.read_text()
    assert text_after.startswith("# header comment") and "# trailing block" in text_after
    assert "memory.x: {status: research only}" in text_after
    assert regenerated == [1] and (run / "ADOPTION.md").read_text() == text
    assert "## Switched on (2)" in text and "## Not measured (nothing changed) (1)" in text
    assert "- interface.notify_interrupted_turns is now on by default" in text


def test_refusals_opt_in_owner_prerequisites_and_modes(tmp_path):
    result, text, settings, status, run, _ = _run(tmp_path, {"t": [
        {"switch": "server.lan_access", "verdict": "adopt"},
        {"switch": "legacy.thing", "verdict": "adopt"},
        {"switch": "server.chat_messaging_wake", "verdict": "adopt"},
        {"switch": "llm_wiki.user_wikis", "verdict": "adopt"},
        {"switch": "agent.permission_guardian", "verdict": "adopt"},
        {"switch": "nowhere.at_all", "verdict": "adopt"}]}, apply=True)
    refused = {item["switch"]: item["why"] for item in result.refused}
    assert "opt-in by design" in refused["server.lan_access"]
    assert "owner's decision" in refused["legacy.thing"]
    assert refused["server.chat_messaging_wake"] == "its prerequisite server.chat_messaging_tools stays off"
    assert refused["llm_wiki.user_wikis"] == "its prerequisite llm_wiki.enabled stays off"
    assert "names no \"value\"" in refused["agent.permission_guardian"]
    assert "no line" in refused["nowhere.at_all"]
    assert settings.read_text() == SETTINGS and result.adopted == []


def test_a_prerequisite_adopted_in_the_same_run_lets_its_dependant_on(tmp_path):
    result, _, settings, _, _, _ = _run(tmp_path, {"t": [
        {"switch": "llm_wiki.user_wikis", "verdict": "adopt"},
        {"switch": "llm_wiki.enabled", "verdict": "adopt"},
        {"switch": "agent.permission_guardian", "verdict": "adopt", "value": "advise"}]}, apply=True)
    data = yaml.safe_load(settings.read_text())
    assert data["llm_wiki"] == {"enabled": True, "user_wikis": True}
    assert data["agent"]["permission_guardian"] == "advise"
    assert '  permission_guardian: advise          # off | advise | auto' in settings.read_text().splitlines()


def test_opt_in_keep_off_writes_the_result_and_keeps_the_status(tmp_path):
    _, text, _, status, _, _ = _run(tmp_path, {"cpu-opt-in-checks": [
        {"switch": "server.lan_access", "verdict": "keep_off", "reason": "opt-in by design; live check passed"}]},
        apply=True)
    entry = yaml.safe_load(status.read_text())["server.lan_access"]
    assert entry["status"] == "opt-in by design" and entry["item"] == "privacy"
    assert "live check passed" in entry["result"]
    assert "## Opt-in or the owner's: result written, status kept (1)" in text


def test_keep_off_wins_when_trials_disagree_and_bad_lines_are_listed(tmp_path):
    settings, status, run = _files(tmp_path)
    _verdicts(run, "a", [{"switch": "python.drop_elsewhere", "verdict": "adopt"}])
    _verdicts(run, "b", [{"switch": "python.drop_elsewhere", "verdict": "keep_off"}])
    (run / "b" / adopt.VERDICTS).write_text((run / "b" / adopt.VERDICTS).read_text() + "not json\n{\"x\": 1}\n")
    result, text = adopt.run(run, apply=False, settings=settings, status=status, regenerate=lambda: None)
    assert [item["switch"] for item in result.kept_off] == ["python.drop_elsewhere"]
    assert "trials disagreed" in yaml.safe_load(result.status_text)["python.drop_elsewhere"]["result"]
    assert len(result.problems) == 2 and "## Lines not read" in text


def test_line_helpers():
    assert adopt.set_line("  a: false   # x # y", "true") == "  a: true    # x # y"
    assert adopt.set_line('  b: "off"  # m', "advise") == "  b: advise # m"
    assert adopt.set_line("  c: false", "true") == "  c: true"
    assert adopt.split_value(' "a # b"  # c') == ('"a # b"', "# c", 10)
    assert adopt.yaml_value_text("on") == '"on"' and adopt.yaml_value_text("auto") == "auto"
    paths = adopt.yaml_paths(SETTINGS.splitlines())
    assert paths["agent.permission_guardian"] == 8 and "agent.list" in paths and "a" not in paths
