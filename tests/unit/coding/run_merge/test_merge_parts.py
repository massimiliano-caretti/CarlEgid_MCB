"""
SG-7, the parts of the merge of isolated runs: the 3-way text merge and its conflict blocks (text_merge.py), the data
rules of generated files (generated.py), the model's reply and its checks (resolver.py), which records are runs to
merge (runs.py) and the report (report.py).
"""

from __future__ import annotations

import asyncio
import subprocess

import pytest

from engine.coding.run_merge import generated as G
from engine.coding.run_merge import resolver
from engine.coding.run_merge import text_merge as T
from engine.coding.run_merge.report import LEFT, MergeReport, RunOutcome
from engine.coding.run_merge.runs import MergeRun, mergeable, picked_attempt, plan_order
from engine.coding.strategies.arena import ArenaRecord, AttemptResult
from engine.coding.workspace.worktrees import FileChange
from engine.core.i18n import msg

BASE = "a\nb\nc\nd\ne\nf\ng\n"


# --------------------------------------------------------------------------- #
# 3-way text merge
# --------------------------------------------------------------------------- #

def test_python_merge_combines_changes_on_different_lines():
    merged = T.merge_python(BASE, BASE.replace("b\n", "B\n"), BASE.replace("f\n", "F\n"))
    assert merged.clean and merged.text == "a\nB\nc\nd\ne\nF\ng\n"


def test_python_merge_marks_a_true_conflict_and_splice_resolves_it():
    merged = T.merge_python(BASE, BASE.replace("c\n", "mine\n"), BASE.replace("c\n", "theirs\n"))
    assert not merged.clean and len(merged.blocks) == 1
    block = merged.blocks[0]
    assert (block.ours, block.base, block.theirs) == (["mine\n"], ["c\n"], ["theirs\n"]) and block.line == 3
    assert block.before == ["a\n", "b\n"] and block.after[:2] == ["d\n", "e\n"]
    assert T.has_markers(merged.text) and T.splice(merged.text, ["mine and theirs"]) == BASE.replace("c\n", "mine and theirs\n")


def test_python_merge_keeps_one_copy_of_the_same_change():
    same = BASE.replace("d\n", "D\n")
    assert T.merge_python(BASE, same, same).text == same


@pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="no git")
def test_git_merge_file_gives_the_same_blocks(tmp_path):
    merged = T.merge_text(BASE, BASE.replace("c\n", "mine\n"), BASE.replace("c\n", "theirs\n"), tmp_path)
    assert merged.engine == T.GIT and [(b.ours, b.base, b.theirs) for b in merged.blocks] == [
        (["mine\n"], ["c\n"], ["theirs\n"])]
    clean = T.merge_text(BASE, BASE.replace("a\n", "A\n"), BASE.replace("g\n", "G\n"), tmp_path)
    assert clean.clean and clean.text == "A\nb\nc\nd\ne\nf\nG\n"


def test_a_file_without_final_newline_still_gets_whole_marker_lines():
    merged = T.merge_python("x\ny", "x\nmine", "x\ntheirs")
    assert [b.ours for b in merged.blocks] == [["mine\n"]] and "\n=======\n" in merged.text


# --------------------------------------------------------------------------- #
# Generated files
# --------------------------------------------------------------------------- #

def test_json_union_keeps_both_additions_and_refuses_a_real_clash():
    base = '{\n    "a": 1,\n    "nested": {"x": 1}\n}\n'
    ours = '{\n    "a": 1,\n    "b": 2,\n    "nested": {"x": 1, "y": 2}\n}\n'
    theirs = '{\n    "a": 1,\n    "c": 3,\n    "nested": {"x": 1, "z": 3}\n}\n'
    merged = G.json_union(base, ours, theirs)
    assert merged.endswith("\n") and '\n    "b": 2' in merged
    assert __import__("json").loads(merged) == {"a": 1, "b": 2, "nested": {"x": 1, "y": 2, "z": 3}, "c": 3}
    with pytest.raises(G.UnionConflict):
        G.json_union('{"a": 1}', '{"a": 2}', '{"a": 3}')
    with pytest.raises(G.UnionConflict):
        G.json_union('{"a": 1}', '{}', '{"a": 3}')                     # removed by one, changed by the other
    assert G.json_union('{"a": 1, "b": 1}', '{"b": 1}', '{"a": 1, "b": 1, "c": 1}') == '{\n  "b": 1,\n  "c": 1\n}'


def test_line_union_and_the_rules_table():
    assert G.line_union("a\nb\n", "a\nb\nours\n", "b\ntheirs\n") == "b\nours\ntheirs\n"
    rules = G.parse_rules("---\nmerge:\n  union: [docs/*.txt]\n  regenerate:\n    yarn.lock: yarn install\n---\n")
    assert rules.rule_for("docs/list.txt") == G.Rule(G.LINE_UNION, "", True)
    assert rules.rule_for("yarn.lock") == G.Rule(G.REGENERATE, "yarn install", True)
    assert rules.rule_for("sub/package-lock.json") == G.Rule(G.REGENERATE)          # built in: no command
    assert rules.rule_for("i18n/it.json") == G.Rule(G.JSON_UNION) and rules.rule_for("app.py") is None
    assert G.parse_rules("no front matter") == G.MergeRules()


# --------------------------------------------------------------------------- #
# The model's reply
# --------------------------------------------------------------------------- #

def test_the_reply_must_resolve_every_block():
    assert resolver.parse_reply("<<<RESOLVED 1>>>\nx = 1\n<<<END>>>\n<<<RESOLVED 2>>>\ny\n<<<END>>>", 2) == ["x = 1\n", "y\n"]
    assert resolver.parse_reply("<<<RESOLVED 1>>>\n```python\nx = 1\n```\n<<<END>>>", 1) == ["x = 1\n"]
    assert resolver.parse_reply("<<<RESOLVED 1>>>\nx\n<<<END>>>", 2) is None
    assert resolver.parse_reply("sure, here it is", 1) is None


def test_a_large_conflict_or_a_failing_model_is_no_resolution():
    merged = T.merge_python(BASE, BASE.replace("c\n", "m\n"), BASE.replace("c\n", "t\n"))

    async def boom(prompt: str) -> str:
        raise RuntimeError("offline")

    async def ok(prompt: str) -> str:
        return "<<<RESOLVED 1>>>\nm and t\n<<<END>>>"

    failed = asyncio.run(resolver.resolve("notes.txt", merged, BASE, "", "task", boom))
    assert failed.text is None and failed.reason.key == "{path}: the model could not answer: {error}"
    assert asyncio.run(resolver.resolve("notes.txt", merged, BASE, "", "task", ok)).text == BASE.replace("c\n", "m and t\n")
    huge = T.merge_python("c\n", "m" * 30000 + "\n", "t\n")
    assert "too large" in str(asyncio.run(resolver.resolve("notes.txt", huge, "c\n", "", "task", ok)).reason)


# --------------------------------------------------------------------------- #
# Runs and report
# --------------------------------------------------------------------------- #

def _record(kind: str, attempts: list[AttemptResult], **fields) -> ArenaRecord:
    return ArenaRecord("r1", "c1", "/p", "task", kind=kind, status="ready", attempts=attempts, **fields)


def _attempt(number: int, changed: bool = True) -> AttemptResult:
    attempt = AttemptResult(number, status="done")
    if changed:
        attempt.set_changes([FileChange("a.py", "x = 1\n", "x = 2\n", "h")], [])
    return attempt


def test_which_records_are_runs_to_merge():
    assert picked_attempt(_record("delegate", [_attempt(1)])).number == 1
    assert picked_attempt(_record("arena", [_attempt(1), _attempt(2)])) is None            # alternatives
    assert picked_attempt(_record("arena", [_attempt(1), _attempt(2)], auto_pick=2)).number == 2
    assert mergeable(_record("team", [_attempt(1)]), "/p")
    assert not mergeable(_record("team", [_attempt(1)], agent="project"), "/p")            # a project's own patch
    assert not mergeable(_record("delegate", [_attempt(1)]), "/other")
    assert not mergeable(_record("best_of_n", [_attempt(1)]), "/p")


def test_order_and_report_text():
    def run(run_id: str, paths: list[str], size: int) -> MergeRun:
        return MergeRun(run_id, run_id, [FileChange(p, "", "x", "") for p in paths], size=size)

    runs = [run("big", ["a.py", "b.py"], 50), run("small", ["a.py"], 5), run("alone", ["c.py"], 90)]
    assert [r.id for r in plan_order(runs)] == ["alone", "small", "big"]
    assert [r.id for r in plan_order(runs, ["big", "nope", "big"])] == ["big"]
    report = MergeReport("/p", outcomes=[RunOutcome("x", "task", LEFT, reason=msg("{path}: not a text file", path="a"))])
    data = report.to_dict()["outcomes"][0]
    assert data["reason"] == "a: not a text file" and data["reason_key"] == "{path}: not a text file"
    assert "LEFT FOR THE USER: run x" in report.text() and "Restore point" not in report.text()
