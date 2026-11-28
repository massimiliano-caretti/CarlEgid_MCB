"""Blueprints: the parts, their store, the steps' graph and the audit (engine/coding/blueprint)."""

from __future__ import annotations

import time

import pytest

from engine.coding.blueprint import audit as auditing, graph, store
from engine.coding.blueprint.charter import parse
from engine.coding.blueprint.model import SCHEMAS, Blueprint, Measure, Need, Question, Scenario, Step


def _need(number: int, text: str = "", then: str = "it works", priority: int = 1) -> Need:
    return Need(f"N-{number:02d}", text or f"the person gets result number {number}", priority,
                [Scenario("a project", "the person asks", then)], [Measure("time", "< 200 ms")])


def _step(number: int, serves: list[str], after: list[str] = (), files: list[str] = ()) -> Step:
    return Step(f"S-{number:02d}", f"step {number}", list(serves), list(after), list(files) or [f"src/f{number}.py"])


def _whole(needs: int = 3) -> Blueprint:
    return Blueprint("export-pdf", "Export", "", [_need(i) for i in range(1, needs + 1)],
                     [_step(i, [f"N-{i:02d}"]) for i in range(1, needs + 1)])


def codes(report) -> list[str]:
    return [item.code for item in report.findings]


# -- model and store ----------------------------------------------------------------------------------------------

def test_a_blueprint_round_trips_byte_identical(tmp_path):
    blueprint = _whole()
    blueprint.questions = [Question("A4 or Letter?", ["A4", "Letter"], "A4", "A4")]
    blueprint.assumptions = ["one page size per report"]
    path = store.save(tmp_path, blueprint)
    first = path.read_text()
    again = store.load(tmp_path, "export-pdf")
    assert again.to_dict() == blueprint.to_dict()
    mtime = path.stat().st_mtime_ns
    store.save(tmp_path, again)
    assert path.read_text() == first and path.stat().st_mtime_ns == mtime        # unchanged: not rewritten


def test_a_needs_digest_follows_what_it_asks_not_its_id_or_priority():
    need = _need(1)
    same = Need("N-07", need.text, 3, list(need.scenarios), list(need.measures))
    assert need.digest() == same.digest()
    other = Need(need.id, need.text, 1, [Scenario("a project", "the person asks", "it fails")], need.measures)
    assert need.digest() != other.digest()


def test_slugs_drafts_and_bad_names(tmp_path):
    assert store.slugify("Esporta il report in PDF!") == "esporta-il-report-in-pdf"
    store.draft(tmp_path, "Esporta il report in PDF!")
    with pytest.raises(store.BlueprintError):
        store.draft(tmp_path, "Esporta il report in PDF!")                     # never overwritten
    with pytest.raises(store.BlueprintError):
        store.path_of(tmp_path, "../escape")
    (store.folder(tmp_path) / "broken.yaml").write_text("needs: [unclosed")
    with pytest.raises(store.BlueprintError):
        store.load(tmp_path, "broken")
    assert store.slugs(tmp_path) == ["broken", "esporta-il-report-in-pdf"]


def test_ids_continue_and_schemas_are_strict():
    blueprint = _whole(2)
    assert blueprint.next_need_id() == "N-03" and blueprint.next_step_id() == "S-03"
    assert SCHEMAS["need"]["additionalProperties"] is False
    assert SCHEMAS["blueprint"]["properties"]["questions"]["maxItems"] == 3


# -- the steps' graph ---------------------------------------------------------------------------------------------

def test_waves_follow_the_dependencies():
    steps = [_step(1, ["N-01"]), _step(2, ["N-01"], ["S-01"]), _step(3, ["N-01"], ["S-01"]),
             _step(4, ["N-01"], ["S-02", "S-03"])]
    assert graph.layers(graph.build(steps)) == [["S-01"], ["S-02", "S-03"], ["S-04"]]


def test_a_cycle_is_found_and_stops_everything():
    steps = [_step(1, ["N-01"], ["S-03"]), _step(2, ["N-01"], ["S-01"]), _step(3, ["N-01"], ["S-02"])]
    built = graph.build(steps)
    assert set(built.cycle) == {"S-01", "S-02", "S-03"} and graph.layers(built) == []
    blueprint = _whole(1)
    blueprint.steps = steps
    assert "steps.cycle" in codes(auditing.audit(blueprint))


def test_parallel_steps_sharing_a_file_clash_ordered_ones_do_not():
    steps = [_step(1, ["N-01"], files=["src/a.py"]), _step(2, ["N-01"], files=["src/a.py", "src/b.py"]),
             _step(3, ["N-01"], ["S-02"], files=["src/b.py"])]
    assert graph.shared_files(graph.build(steps), steps) == [("S-01", "S-02", ["src/a.py"])]


def test_a_long_chain_has_no_recursion_limit():
    steps = [_step(1, ["N-01"])] + [_step(i, ["N-01"], [f"S-{i - 1:02d}"]) for i in range(2, 900)]
    built = graph.build(steps)
    assert not built.cycle and len(graph.layers(built)) == 899


# -- the audit ----------------------------------------------------------------------------------------------------

def test_a_whole_blueprint_has_nothing_but_the_missing_proofs():
    assert codes(auditing.audit(_whole())) == []


def test_each_gap_has_its_finding():
    blueprint = _whole(2)
    blueprint.needs.append(Need("N-03", "", 2))                                  # no text, no scenario, no step
    blueprint.needs.append(Need("N-04", "The person gets result number 1!", 2, [Scenario("x", "y", "")]))
    blueprint.needs[0].measures = [Measure("export time", "fast")]
    blueprint.needs[1].text = "a robust and intuitive export, etc."
    blueprint.steps.append(Step("S-03", "", [], ["S-09"], []))
    blueprint.steps.append(Step("S-03", "again", ["N-08"], ["S-03"], ["x.py"]))
    blueprint.questions = [Question(f"q{i}?") for i in range(4)]
    found = codes(auditing.audit(blueprint))
    for code in ("need.no_text", "need.no_scenario", "need.no_step", "need.no_outcome", "need.twice", "need.vague",
                 "need.unmeasured", "step.no_text", "step.no_need", "step.unknown_step", "step.unknown_need",
                 "step.self", "step.no_files", "ids.twice", "questions.too_many", "question.open",
                 "question.no_suggestion"):
        assert code in found, code
    assert auditing.audit(blueprint).blocked


def test_vague_words_in_both_languages():
    blueprint = _whole(1)
    blueprint.needs[0].text = "Un export veloce e robusto, ecc. ???"
    message = next(item.message for item in auditing.audit(blueprint).findings if item.code == "need.vague")
    assert all(word in message for word in ("veloce", "robusto", "ecc.", "???"))


def test_proof_per_need_raises_a_missing_proof():
    from engine.coding.blueprint.trace import TraceIndex

    charter, problems = parse({"rules": [{"id": "proved", "kind": "proof_per_need"}, {"kind": "nonsense"}]})
    report = auditing.audit(_whole(1), charter, problems, TraceIndex())
    assert [(item.severity, item.code) for item in report.findings] == [("high", "charter.unknown_rule"),
                                                                         ("high", "need.no_proof")]


def test_the_audit_is_deterministic_and_fast():
    blueprint = _whole(50)
    blueprint.needs[3].text = "robust"
    for i in range(2, 50):
        blueprint.steps[i].after = [f"S-{i - 1:02d}"]
        blueprint.steps[i].files.append("src/shared.py")
    first = auditing.audit(blueprint)
    assert [item.to_dict() for item in first.findings] == [item.to_dict() for item in auditing.audit(blueprint).findings]
    started = time.perf_counter()
    for _ in range(20):
        auditing.audit(blueprint)
    per_audit_ms = (time.perf_counter() - started) * 1000 / 20
    assert per_audit_ms < 50, per_audit_ms                                       # measured ~1 ms
    assert first.coverage == {"needs": 50, "with_steps": 50, "with_proofs": None, "settled": 0}
