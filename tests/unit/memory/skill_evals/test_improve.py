"""
SKC-2, Improve, the blind comparison and the .skill archive (engine/memory/skill_evals/improve.py; the archive is SKC-1's export, skill_editor/creator.py):

  - the draft reads the owner's notes, the failed statements with the grader's evidence and the benchmark, writes
    improve.json and changes nothing in the skill; a draft that would not parse is refused;
  - applying goes through the skills editor's save: 428 until confirmed, the previous text kept among the skill's
    versions, 409 when the file changed meanwhile; then a new iteration holds the new SKILL.md and the one before;
  - the judge never learns which output is which (the order is random, the prompt names no configuration), the
    analysis does; comparison-N.json and analysis-N.json are written; the same output twice is refused;
  - the archive holds the folder at its root, without evals/, caches, hidden files or links, secrets redacted.
"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile

import pytest

from engine.memory.skill_editor import editor, versions
from engine.memory.skill_evals import improve, target, workspace

NEW_BODY = "# CSV summary\n\nRead the CSV with pandas, sum revenue, list negative quantities, write summary.md.\n"


def run(coroutine):
    return asyncio.run(coroutine)


def iteration_with_results(world):
    found = target.locate(world.services, world.path, None)
    root = found.root(world.services.settings)
    number = workspace.new_iteration(root, found.text)
    folder = workspace.iteration_dir(root, number)
    workspace.write_json(folder / "plan.json", {"cases": ["sum-orders"]})
    for config, passed, text in (("with_skill", False, "total 2"), ("without_skill", True, "the total is 2")):
        run_dir = folder / "sum-orders" / config
        (run_dir / "outputs").mkdir(parents=True)
        (run_dir / "outputs" / "summary.md").write_text(text)
        (run_dir / "response.md").write_text("done")
        workspace.write_json(run_dir / "grading.json", {"expectations": [
            {"text": "flags the negative quantity", "passed": passed, "evidence": "no flag in summary.md"}]})
    workspace.write_json(folder / "benchmark.json", {"run_summary": {"with_skill": {"pass_rate": {"mean": 0.0}},
                                                                     "delta": {"pass_rate": "-1.00"}}})
    workspace.save_feedback(folder, "sum-orders", "it forgot the negative rows")
    return found, root, number


def test_the_draft_reads_notes_failures_and_benchmark_and_writes_nothing_to_the_skill(world):
    found, root, number = iteration_with_results(world)
    seen = []

    async def ask(model, messages, schema):
        seen.append(messages[1]["content"])
        return {"description": "summarise <b>CSV</b> orders\nand flag negative rows", "body": NEW_BODY,
                "changes": ["flag the negative rows"]}

    result = run(improve.draft(found, root, number, ask, "m"))
    material = seen[0]
    assert "it forgot the negative rows" in material and "flags the negative quantity" in material
    assert "no flag in summary.md" in material and "-1.00" in material
    assert result["description"] == "summarise bCSV/b orders and flag negative rows"
    assert "with pandas" in result["text"] and result["base_hash"] == found.base_hash
    assert json.loads((workspace.iteration_dir(root, number) / "improve.json").read_text())["body"] == NEW_BODY.strip()
    assert open(world.path).read() == found.text                                  # the skill is untouched

    async def empty(model, messages, schema):
        return {"description": "x", "body": "", "changes": []}

    with pytest.raises(ValueError, match="no usable body"):
        run(improve.draft(found, root, number, empty, "m"))


def test_apply_saves_through_the_editor_and_starts_an_iteration_with_both_versions(world):
    found, root, number = iteration_with_results(world)
    fields = {"description": "summarise CSV orders and flag negative rows", "body": NEW_BODY}
    with pytest.raises(editor.EditorError) as refused:
        improve.apply(world.services, found, root, fields, base_hash=found.base_hash, confirm=False, user_id=None,
                      actor="owner")
    assert refused.value.status == 428
    saved = improve.apply(world.services, found, root, fields, base_hash=found.base_hash, confirm=True, user_id=None,
                          actor="owner")
    assert saved["iteration"] == number + 1
    folder = workspace.iteration_dir(root, saved["iteration"])
    assert "with pandas" in workspace.skill_text(folder) and workspace.skill_text(folder, previous=True) == found.text
    kept = versions.SkillVersions(world.services.database).list(versions.file_key(str(found.path.resolve())))
    assert len(kept) == 1
    with pytest.raises(editor.EditorError) as stale:                              # the file changed since opened
        improve.apply(world.services, found, root, {"description": "other"}, base_hash=found.base_hash, confirm=True,
                      user_id=None, actor="owner")
    assert stale.value.status == 409


def test_the_judge_is_blind_and_the_analysis_explains_the_winner(world, monkeypatch):
    found, root, number = iteration_with_results(world)
    case = {"name": "sum-orders", "prompt": "Summarise orders.csv", "expected_outcome": "the total and the flags"}
    calls = []

    async def ask(model, messages, schema):
        calls.append(messages[1]["content"])
        if schema is improve.JUDGE_SCHEMA:
            winner = "A" if "the total is 2" in messages[1]["content"].split("OUTPUT B:")[0] else "B"
            return {"winner": winner, "reasoning": "states the total in words", "rubric": {"A": {}, "B": {}}}
        return {"winner_strengths": ["plain words"], "loser_weaknesses": ["terse"], "improvement_suggestions": []}

    for swap in (0, 1):
        monkeypatch.setattr(improve.secrets, "randbelow", lambda n, swap=swap: swap)
        result = run(improve.compare(root, case, {"iteration": number, "config": "with_skill"},
                                     {"iteration": number, "config": "without_skill"}, ask, "judge"))
        judged = calls[-2]
        assert "with_skill" not in judged and "without_skill" not in judged and "SKILL" not in judged
        assert result["comparison"]["winner_side"] == {"iteration": number, "config": "without_skill"}
        assert result["analysis"]["comparison_summary"]["loser"]["config"] == "with_skill"
        assert "Read the CSV, sum the revenue" in calls[-1]                    # the analysis sees the versions
    folder = workspace.iteration_dir(root, number) / "sum-orders"
    assert sorted(p.name for p in folder.glob("*-*.json")) == ["analysis-1.json", "analysis-2.json",
                                                              "comparison-1.json", "comparison-2.json"]
    with pytest.raises(ValueError, match="two different"):
        run(improve.compare(root, case, {"iteration": number, "config": "with_skill"},
                            {"iteration": number, "config": "with_skill"}, ask, "judge"))


def test_a_tie_has_no_analysis(world):
    found, root, number = iteration_with_results(world)

    async def ask(model, messages, schema):
        return {"winner": "maybe", "reasoning": "same", "rubric": {}}

    result = run(improve.compare(root, {"name": "sum-orders", "prompt": "p"}, {"iteration": number, "config": "with_skill"},
                                 {"iteration": number, "config": "without_skill"}, ask, "judge"))
    assert result["comparison"]["winner"] == "TIE" and result["analysis"] == {}


def test_the_archive_holds_the_folder_without_tests_caches_or_secrets(world):
    from engine.memory.skill_editor import creator, editor

    folder = target.locate(world.services, world.path, None).folder
    (folder / "scripts").mkdir()
    (folder / "scripts" / "run.py").write_text("KEY = 'sk-ant-api03-" + "a" * 90 + "'\n")
    (folder / "scripts" / "__pycache__").mkdir()
    (folder / "scripts" / "__pycache__" / "run.cpython-312.pyc").write_bytes(b"\0")
    (folder / "evals" / "one").mkdir(parents=True)
    (folder / "evals" / "one" / "prompt.md").write_text("p")
    (folder / ".env").write_text("SECRET=1")
    (folder / "assets").mkdir()
    (folder / "assets" / "logo.png").write_bytes(b"\x89PNG")
    name, data = creator.export_archive(str(folder / "SKILL.md"))
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert name == "csv-summary"
    assert sorted(names) == ["csv-summary/SKILL.md", "csv-summary/assets/logo.png", "csv-summary/scripts/run.py"]
    assert b"sk-ant-api03" not in zipfile.ZipFile(io.BytesIO(data)).read("csv-summary/scripts/run.py")
    (folder / "link.md").symlink_to(folder / "SKILL.md")                 # a link inside: refused, never followed
    with pytest.raises(editor.EditorError):
        creator.export_archive(str(folder / "SKILL.md"))
