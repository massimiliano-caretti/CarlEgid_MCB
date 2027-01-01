"""
SKC-2, the test cases of a skill (engine/memory/skill_evals/cases.py) in the portable on-disk format:

  - a case written by CarlEgid reads back unchanged: prompt.md with its settings block, case.yaml with the version
    quoted and the expected outcome as an indented block, one numbered grader file per statement, the input files;
  - a case is validated strictly: an unknown prompt setting, a name that differs from the folder, an unquoted version,
    no grader, a broken regex fail it (listed with the reason, never run); a grader file without its block is ignored
    with a warning; the other tools' grader types are graded by the model (a warning, not an error);
  - the older evals.json is read with the naming rules (slug of skill_name + eval_name / name / id / position, -2 on
    a repeat), never rewritten, and a case folder of the same name wins;
  - rewriting a case replaces the graders it had, keeps a scaffold block and other input files; removing deletes it.
"""

from __future__ import annotations

import json

import pytest

from engine.memory.skill_evals import cases

CASE = {"name": "flags-negative-quantity", "prompt": "Summarise orders.csv and flag odd rows.",
        "expected_outcome": "A summary with the total.\nThe negative row is flagged: row 4.",
        "graders": [{"statement": "summary.md states a total revenue of 693.5"},
                    {"type": "contains", "text": "row 4", "file": "summary.md", "statement": "names row 4"},
                    {"type": "regex", "pattern": r"total[^\n]*693\.5", "statement": "a total line"}],
        "files": [{"name": "orders.csv", "text": "id,qty\n1,2\n"}]}


def test_a_written_case_reads_back_in_the_portable_layout(tmp_path):
    written = cases.write_case(tmp_path, CASE, "csv-summary")
    folder = tmp_path / "evals" / "flags-negative-quantity"
    assert written["errors"] == [] and written["warnings"] == []
    prompt = (folder / "prompt.md").read_text(encoding="utf-8")
    assert prompt.startswith("---\ntags: [csv-summary]\nmax_turns: 20\ntimeout_seconds: 600\n")
    assert prompt.endswith("---\n\nSummarise orders.csv and flag odd rows.\n")
    assert (folder / "case.yaml").read_text(encoding="utf-8") == (
        'schema_version: "1.1"\nname: flags-negative-quantity\nexpected_outcome: |\n  A summary with the total.\n'
        "  The negative row is flagged: row 4.\n")
    names = sorted(p.name for p in (folder / "graders").iterdir())
    assert names == ["01-summary-md-states-a-total-revenue-of-693.md", "02-names-row-4.md", "03-a-total-line.md"]
    assert (folder / "graders" / names[0]).read_text(encoding="utf-8") == (
        "---\ntype: llm\nfocus: trace\nweight: 1\n---\n\nsummary.md states a total revenue of 693.5\n")
    assert [g["type"] for g in written["graders"]] == ["llm", "contains", "regex"]
    assert written["graders"][1]["id"] == "02-names-row-4.md" and written["graders"][1]["text"] == "row 4"
    assert written["graders"][1]["file"] == "summary.md" and "file" not in written["graders"][2]
    assert cases.write_case(tmp_path, {**CASE, "graders": written["graders"]}, "csv-summary")["graders"] == \
        written["graders"]                                     # opened in the page and saved again
    assert written["files"] == ["orders.csv"] and written["expected_outcome"].endswith("row 4.")
    assert cases.deterministic(written["graders"][1]) and not cases.deterministic(written["graders"][0])


def test_rewriting_replaces_the_graders_and_keeps_the_scaffold_and_other_files(tmp_path):
    cases.write_case(tmp_path, CASE, "csv-summary")
    folder = tmp_path / "evals" / CASE["name"]
    (folder / "case.yaml").write_text((folder / "case.yaml").read_text() + "context:\n  scaffold_script: place-files.sh\n")
    (folder / "files" / "notes.txt").write_text("kept", encoding="utf-8")
    (folder / "graders" / "README.md").write_text("no block: not a grader", encoding="utf-8")
    again = cases.write_case(tmp_path, {**CASE, "graders": [{"statement": "only one now"}]}, "csv-summary")
    assert [g["statement"] for g in again["graders"]] == ["only one now"]
    assert sorted(p.name for p in (folder / "graders").iterdir()) == ["01-only-one-now.md", "README.md"]
    assert again["scaffold_script"] == "place-files.sh" and again["files"] == ["notes.txt", "orders.csv"]
    assert again["warnings"] == ["graders/README.md: no settings block, ignored"]
    assert cases.remove_case(tmp_path, CASE["name"]) and not folder.exists()
    assert not cases.remove_case(tmp_path, "../evals") and not cases.remove_case(tmp_path, "missing")


@pytest.mark.parametrize("change, error", [
    (lambda f: (f / "prompt.md").write_text("---\nmodel: x\n---\n\nhi\n"), "prompt.md: unknown setting 'model'"),
    (lambda f: (f / "prompt.md").write_text("---\nmax_turns: zero\n---\n\nhi\n"), "max_turns is a positive"),
    (lambda f: (f / "case.yaml").write_text("schema_version: 1.1\nname: flags-negative-quantity\n"), "quoted text"),
    (lambda f: (f / "case.yaml").write_text('schema_version: "1.1"\nname: other\n'), "name differs"),
    (lambda f: [p.unlink() for p in (f / "graders").iterdir()], "no grader"),
    (lambda f: (f / "graders" / "09-x.md").write_text("---\ntype: regex\npattern: '(['\n---\n\nbad\n"), "regex:"),
    (lambda f: (f / "graders" / "09-x.md").write_text("---\ntype: magic\n---\n\nwhat\n"), "unknown type 'magic'"),
    (lambda f: (f / "graders" / "09-x.md").write_text("---\ntype: contains\ntext: a\nfoo: 1\n---\n\nx\n"),
     "unknown key 'foo'"),
    (lambda f: (f / "graders" / "09-x.md").write_text("---\ntype: file_exists\npath: ../x\n---\n\nx\n"),
     "relative path"),
])
def test_a_broken_case_is_listed_with_its_reason(tmp_path, change, error):
    cases.write_case(tmp_path, CASE, "csv-summary")
    change(tmp_path / "evals" / CASE["name"])
    found = cases.load_cases(tmp_path, "csv-summary")["cases"]
    assert len(found) == 1 and any(error in item for item in found[0]["errors"]), found[0]["errors"]
    assert cases.runnable(found) == []


def test_other_tools_grader_types_are_graded_by_the_model(tmp_path):
    cases.write_case(tmp_path, CASE, "csv-summary")
    graders = tmp_path / "evals" / CASE["name"] / "graders"
    (graders / "04-used-read.md").write_text("---\ntype: tool_used\ntool: Read\n---\n\nIt read the file\n")
    (graders / "05-file.md").write_text("---\ntype: file_exists\n---\n\nsummary.md exists\n")
    found = cases.load_cases(tmp_path, "csv-summary")["cases"][0]
    assert found["errors"] == []
    kinds = {g["id"]: (g["type"], cases.deterministic(g)) for g in found["graders"]}
    assert kinds["04-used-read.md"] == ("tool_used", False) and kinds["05-file.md"] == ("file_exists", False)
    assert len(found["warnings"]) == 2


def test_invalid_new_cases_are_refused_before_anything_is_written(tmp_path):
    for bad in ({**CASE, "name": "Files"}, {**CASE, "name": "files"}, {**CASE, "prompt": " "},
                {**CASE, "prompt": "---\nx"}, {**CASE, "graders": []},
                {**CASE, "graders": [{"type": "regex", "pattern": "(", "statement": "x"}]},
                {**CASE, "graders": [{"type": "json_field", "file": "a.json", "statement": "x"}]},
                {**CASE, "files": [{"name": "../escape.txt", "text": "x"}]},
                {**CASE, "settings": {"max_turns": -1}}):
        with pytest.raises(cases.CaseError):
            cases.write_case(tmp_path, bad, "csv-summary")
    assert not (tmp_path / "evals").exists()


def test_the_older_evals_json_is_read_with_its_naming_rules_and_a_folder_wins(tmp_path):
    (tmp_path / "evals" / "files").mkdir(parents=True)
    (tmp_path / "evals" / "files" / "sample.csv").write_text("a,b\n", encoding="utf-8")
    legacy = {"skill_name": "csv-summary", "evals": [
        {"id": 2, "prompt": "p2", "expected_output": "a table", "files": ["evals/files/sample.csv", "/etc/passwd"]},
        {"id": 3, "eval_name": "Empty input!", "prompt": "p3", "expectations": ["says it is empty"]},
        {"id": 4, "name": "Odd rows are mentioned", "prompt": "p4", "assertions": ["mentions odd rows"]},
        {"prompt": "p5", "expectations": ["x"]},
        {"id": 3, "eval_name": "empty input", "prompt": "p6", "expectations": ["y"]}]}
    path = tmp_path / "evals" / "evals.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    before = path.read_bytes()
    found = cases.load_cases(tmp_path, "ignored")["cases"]
    assert [c["name"] for c in found] == ["csv-summary-2", "csv-summary-empty-input", "csv-summary-odd-rows-are-mentioned",
                                          "csv-summary-004", "csv-summary-empty-input-2"]
    first = found[0]
    assert first["source"] == "legacy" and first["files"] == ["evals/files/sample.csv"]
    assert first["graders"][0]["statement"] == "The result matches this description: a table"
    assert found[2]["graders"][0]["statement"] == "mentions odd rows"
    cases.write_case(tmp_path, {**CASE, "name": "csv-summary-2"}, "csv-summary")
    merged = cases.load_cases(tmp_path, "ignored")["cases"]
    assert [c["source"] for c in merged if c["name"] == "csv-summary-2"] == ["folder"]
    assert path.read_bytes() == before
    assert cases.legacy_file_path(tmp_path, "evals/files/sample.csv").name == "sample.csv"
    assert cases.legacy_file_path(tmp_path, "../outside.txt") is None


def test_slug_rules():
    assert cases.slug("Empty input!") == "empty-input"
    assert cases.slug("one two three four five six seven eight nine ten") == "one-two-three-four-five-six-seven-eight"
    assert cases.slug("x" * 60) == "x" * 48 and cases.slug("  --  ") == "" and cases.slug(None) == ""
